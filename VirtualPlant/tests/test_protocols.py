import asyncio
import json
import math
import socket
import struct

import pytest
import yaml
from conftest import PRESET_NAMES, PRESETS, ROOT, Rpc, run_app, ws_connect
from websockets.exceptions import InvalidStatus

from virtualplant.app import App
from virtualplant.errors import ConfigError
from virtualplant.protocols.uplink import KeyValueUplink
from virtualplant.protocols.vofa import JUSTFLOAT_TAIL, encode_firewater, encode_justfloat
from virtualplant.protocols.web import WAVE_HEADER, host_allowed


def test_justfloat_bytes():
    assert encode_justfloat([1.0, -2.5]) == bytes.fromhex("0000803f 000020c0 0000807f")


def test_justfloat_never_emits_tail_inside_payload():
    frame = encode_justfloat([math.inf, -math.inf, math.nan, 1e300])
    assert frame.endswith(JUSTFLOAT_TAIL) and frame.count(JUSTFLOAT_TAIL) == 1
    assert all(math.isfinite(v) for v in struct.unpack("<4f", frame[:-4]))


def test_firewater_text():
    assert encode_firewater([1.5, -2, 0]) == b"vp:1.5,-2,0\n"


def test_key_value_uplink_handles_fragments_and_garbage():
    decoder = KeyValueUplink()
    assert decoder.feed(b"kp=0.") == []
    assert decoder.feed(b"5\r\nki: 12\nnoise\nx=abc\n") == [("kp", 0.5), ("ki", 12.0)]
    decoder.feed(b"z" * 1000)
    assert decoder.feed(b"\nkd=1\n") == [("kd", 1.0)]


async def open_line(port):
    return await asyncio.open_connection("127.0.0.1", port)


async def ask(streams, line):
    reader, writer = streams
    writer.write(line.encode() + b"\n")
    return (await asyncio.wait_for(reader.readline(), 5)).decode().strip()


def test_vofa_tcp_stream_and_uplink(server_config):
    async def scenario(app):
        app.hub.set_output(True)
        reader, writer = await open_line(app.adapter("vofa_tcp").port)
        width = 4 * len(app.hub.sim.preset.channels) + 4
        data = await reader.readexactly(width * 300)
        frames = [data[i:i + width] for i in range(0, len(data), width)]
        assert all(f.endswith(JUSTFLOAT_TAIL) for f in frames)
        vout = [struct.unpack("<f", f[:4])[0] for f in frames]
        assert vout[-1] > vout[0]
        writer.write(b"vref=7.5\nvref=1e9\n")
        while app.hub.sim.values["vref"] != 7.5:
            await reader.read(65536)
        writer.close()

    run_app(server_config(), scenario)


def test_vofa_udp_registers_peer(server_config):
    async def scenario(app):
        loop = asyncio.get_running_loop()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.bind(("127.0.0.1", 0))
            await loop.sock_sendto(sock, b"hello", ("127.0.0.1", app.adapter("vofa_udp").port))
            text = (await asyncio.wait_for(loop.sock_recv(sock, 2048), 5)).decode()
        name, _, values = text.strip().partition(":")
        assert name == "vp" and len(values.split(",")) == len(app.hub.sim.preset.channels)

    run_app(server_config(), scenario)


def test_scpi_over_tcp_with_real_heartbeat(server_config):
    async def scenario(app):
        streams = await open_line(app.adapter("scpi").port)
        assert "SIMULATED" in await ask(streams, "*IDN?")
        assert await ask(streams, "SYST:HEAR:TIM 0.4;:OUTP ON;:OUTP?") == "1"
        for _ in range(8):
            await asyncio.sleep(0.1)
            assert await ask(streams, "SYST:HEAR;:OUTP?") == "1"
        await asyncio.sleep(0.8)
        assert not app.hub.sim.output
        assert await ask(streams, "OUTP?") == "0"
        assert (await ask(streams, "SYST:ERR?")).startswith("-365")

    run_app(server_config(), scenario)


def test_scpi_client_disconnect_shuts_down(server_config):
    async def scenario(app):
        streams = await open_line(app.adapter("scpi").port)
        assert await ask(streams, "SYST:HEAR:TIM 0.3;:OUTP ON;:OUTP?") == "1"
        streams[1].close()
        await asyncio.sleep(0.8)
        assert not app.hub.sim.output

    run_app(server_config(), scenario)


def test_rpc_tuning_changes_waveform(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            assert (await rpc.call("system.info"))["simulated"] is True
            sub = await rpc.call("wave.subscribe", channels=["vout"])
            assert sub["channels"] == ["vout"]
            await rpc.call("output.set", on=True)

            def settled(target):
                rows = [r[0] for n in rpc.notes[-6:] if n["method"] == "wave" for r in n["params"]["rows"]]
                return len(rows) > 500 and abs(sum(rows[-500:]) / 500 - target) < 0.05

            await rpc.until(lambda: settled(5))
            assert await rpc.call("param.set", name="vref", value=5.8) == {"vref": 5.8}
            assert await rpc.call("param.get", name="vref") == 5.8
            await rpc.until(lambda: settled(5.8))

    run_app(server_config(), scenario)


def test_rpc_binary_wave_is_contiguous(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            sub = await rpc.call("wave.subscribe", format="binary")
            await rpc.until(lambda: len(rpc.waves) >= 5)
            end = None
            for wave in rpc.waves:
                magic, channels, epoch, count, t0, dt = WAVE_HEADER.unpack_from(wave)
                assert (magic, channels, epoch) == (b"VPW1", len(sub["channels"]), sub["epoch"])
                assert len(wave) == WAVE_HEADER.size + 4 * channels * count
                assert end is None or t0 == pytest.approx(end, abs=dt * 1e-3)
                end = t0 + count * dt

    run_app(server_config(), scenario)


def test_rpc_switches_every_preset_and_streams(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            assert {p["name"] for p in await rpc.call("preset.list")} == set(PRESET_NAMES)
            await rpc.call("wave.subscribe")
            for name in PRESET_NAMES:
                described = await rpc.call("preset.load", name=name)
                assert described["name"] == name and described["state"]["output"] is False
                await rpc.call("output.set", on=True)

                def streaming():
                    waves = [n["params"] for n in rpc.notes if n["method"] == "wave"
                             and n["params"]["epoch"] == described["epoch"]]
                    return waves and waves[-1]["rows"]

                rows = await rpc.until(streaming)
                assert len(rows[0]) == len(described["channels"])

    run_app(server_config(), scenario)


def test_rpc_faults_protection_and_errors(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            await rpc.call("output.set", on=True)
            assert (await rpc.call("fault.inject", id="oc_latch"))["faults"] == ["oc_latch"]
            await rpc.until(lambda: any(n["method"] == "state" and n["params"]["trip"] for n in rpc.notes))
            assert (await rpc.raw("output.set", {"on": True}))["error"]["code"] == -32001
            await rpc.call("fault.clear")
            await asyncio.sleep(0.1)
            assert (await rpc.call("protection.clear"))["trip"] is None
            assert (await rpc.call("output.set", on=True))["output"] is True

            for method, params, code in [
                ("ghost", {}, -32601), ("param.set", {"name": "vref", "value": 1e9}, -32602),
                ("param.set", {"bad": 1}, -32602), ("param.set", {}, -32602), ("output.set", {"on": 1}, -32602),
                ("preset.load", {"name": "../server"}, -32602), ("fault.inject", {"id": "ghost"}, -32602),
                ("sim.speed", {"time_scale": 0}, -32602), ("wave.subscribe", {"channels": ["ghost"]}, -32602),
            ]:
                assert (await rpc.raw(method, params))["error"]["code"] == code, method
            await ws.send("{oops")
            while not (reply := await rpc.pump()):
                pass
            assert reply["error"]["code"] == -32700
            await ws.send(json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "param.get", "params": ["vin"]},
                                      {"jsonrpc": "2.0", "method": "sim.pause"}, 5]))
            while not (reply := await rpc.pump()):
                pass
            assert [r.get("result", r.get("error", {}).get("code")) for r in reply] == [24.0, -32600]
            assert app.hub.paused

    run_app(server_config(), scenario)


def test_rpc_pause_reset_and_scpi_bridge(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            state = await rpc.call("sim.pause")
            await asyncio.sleep(0.1)
            assert (await rpc.call("state.get"))["t"] == state["t"]
            after = await rpc.call("sim.reset")
            assert after["t"] == 0 and after["epoch"] == state["epoch"] + 1
            assert (await rpc.call("scpi.execute", line="VOLT 6;VOLT?")) == {"reply": "6", "error": None, "controls": False}
            assert (await rpc.call("scpi.execute", line="NOPE"))["error"].startswith("-113")

    run_app(server_config(), scenario)


def test_web_rejects_cross_site_and_unknown_hosts(server_config):
    async def scenario(app):
        with pytest.raises(InvalidStatus):
            async with ws_connect(app, origin="http://evil.example.com"):
                pass
        port = app.adapter("web").port
        async with ws_connect(app, origin=f"http://127.0.0.1:{port}"):
            pass

    run_app(server_config(), scenario)
    assert all(host_allowed(h, []) for h in ("127.0.0.1:8765", "localhost", "[::1]:8765", "100.64.0.1", "my-pc",
                                             "my-pc.tail1234.ts.net:8765"))
    assert not any(host_allowed(h, []) for h in ("", "evil.example.com", "127.0.0.1.evil.com", "evilts.net"))


def test_static_files_do_not_leak(server_config):
    async def get(port, path):
        reader, writer = await open_line(port)
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
        data = await reader.read()
        writer.close()
        return data

    async def scenario(app):
        port = app.adapter("web").port
        page = await get(port, "/")
        assert b"200" in page.split(b"\r\n")[0] and "虚拟仿真".encode() in page
        for path in ("/../pyproject.toml", "/%2e%2e/pyproject.toml", "/..%5cpyproject.toml", "/nope.js"):
            assert b"404" in (await get(port, path)).split(b"\r\n")[0], path

    run_app(server_config(), scenario)


def test_protocol_plugin_from_file(server_config):
    plugin = f"{(ROOT / 'examples/protocol_plugin/line_tuner.py').as_posix()}:LineTuner"

    async def scenario(app):
        streams = await open_line(app.adapter("line_tuner").port)
        assert await ask(streams, "SET kp_v 2.5") == "OK"
        assert app.hub.sim.values["kp_v"] == 2.5
        assert await ask(streams, "GET kp_v") == "2.5"
        assert (await ask(streams, "SET kp_v 1e9")).startswith("ERR")
        async with ws_connect(app) as ws:
            assert await Rpc(ws).call("line_tuner.execute", line="GET vin") == "24"

    run_app(server_config([{"name": "line_tuner", "type": plugin, "options": {"port": 0}}]), scenario)


def test_uplink_decoder_plugin(server_config, tmp_path):
    (tmp_path / "bin_uplink.py").write_text(
        "import struct\nfrom virtualplant.protocols.uplink import UplinkDecoder\n"
        "class Binary(UplinkDecoder):\n"
        "    def feed(self, data):\n"
        "        return [('vref', v) for v in struct.unpack(f'<{len(data)//4}f', data)]\n", encoding="utf-8")

    async def scenario(app):
        reader, writer = await open_line(app.adapter("custom").port)
        writer.write(struct.pack("<f", 6.25))
        while app.hub.sim.values["vref"] != 6.25:
            await reader.read(65536)
        writer.close()

    run_app(server_config([{"name": "custom", "type": "vofa",
                            "options": {"port": 0, "uplink": "bin_uplink.py:Binary"}}]), scenario)


def test_port_conflict_is_reported(server_config):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        config = server_config([{"name": "dup", "type": "vofa", "options": {"port": taken.getsockname()[1]}}])

        async def nothing(app):
            pass

        with pytest.raises(ConfigError, match="dup"):
            run_app(config, nothing)


def test_plugin_exception_pauses_instead_of_crashing(server_config):
    async def scenario(app):
        def boom(*args):
            raise RuntimeError("boom")

        app.hub.sim.plant.step = boom
        await asyncio.sleep(0.2)
        assert app.hub.paused and app.hub.sim.trip["id"] == "plugin"
        async with ws_connect(app) as ws:
            assert (await Rpc(ws).call("state.get"))["trip"]["detail"] == "RuntimeError: boom"

    run_app(server_config(), scenario)


def test_broken_subscriber_does_not_stop_simulation(server_config):
    async def scenario(app):
        def boom(_):
            raise RuntimeError("boom")

        app.hub.subscribe(boom)
        app.hub.on_event(boom)
        app.hub.set_output(True)
        before = app.hub.sim.t
        await asyncio.sleep(0.2)
        assert app.hub.sim.t > before and not app._loop_task.done()

    run_app(server_config(), scenario)


def test_shipped_server_config_is_valid():
    config = ROOT / "config/server.yaml"
    app = App(config)
    assert [a.name for a in app.adapters] == ["web", "vofa_tcp", "vofa_udp", "scpi", "recorder"]
    assert app.ctx.host == "127.0.0.1"
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert (PRESETS / f"{data['default_preset']}.yaml").is_file()


def test_host_override_applies_to_every_protocol(server_config):
    async def go():
        async with App(server_config(), host="127.0.0.2") as app:
            for name in ("web", "vofa_tcp", "scpi"):
                _, writer = await asyncio.open_connection("127.0.0.2", app.adapter(name).port)
                writer.close()
                with pytest.raises(OSError):
                    await asyncio.wait_for(asyncio.open_connection("127.0.0.1", app.adapter(name).port), 5)

    asyncio.run(go())
