"""审查中复现过的缺陷，每条先复现、后修复。"""

import asyncio
import json
import random
import shutil
import socket
import tempfile
from pathlib import Path

import pytest
import yaml
from conftest import PRESET_NAMES, PRESETS, ROOT, Rpc, run_app, ws_connect

from virtualplant.app import App
from virtualplant.cli import main
from virtualplant.engine.preset import parse_preset
from virtualplant.engine.simulator import Simulator
from virtualplant.errors import ConfigError
from virtualplant.hub import Hub, SampleBlock
from virtualplant.protocols.scpi import ScpiInterpreter
from virtualplant.protocols.web import encode_wave
from virtualplant.records import build_record


async def open_scpi(app):
    return await asyncio.open_connection("127.0.0.1", app.adapter("scpi").port)


async def ask(streams, line):
    reader, writer = streams
    writer.write(line.encode() + b"\n")
    return (await asyncio.wait_for(reader.readline(), 5)).decode().strip()


# ---- 心跳：主控掉线不能被其他客户端掩盖 ----

@pytest.mark.parametrize("bystander", ["tcp", "web"])
def test_bystander_traffic_does_not_mask_lost_controller(server_config, bystander):
    async def scenario(app):
        owner = await open_scpi(app)
        assert await ask(owner, "SYST:HEAR:TIM 0.5;:OUTP ON;:OUTP?") == "1"
        owner[1].close()
        other = await open_scpi(app)
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            for _ in range(14):
                await asyncio.sleep(0.1)
                if bystander == "tcp":
                    await ask(other, "MEAS:VOLT?")
                else:
                    reply = await rpc.call("scpi.execute", line="SYST:HEAR")
                    assert reply["controls"] is False
        assert not app.hub.sim.output

    run_app(server_config(), scenario)


def test_control_is_taken_over_only_by_output_on():
    now = [0.0]
    hub = Hub(PRESETS, "buck_sync")
    scpi = ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml", lambda: now[0])
    scpi.execute("OUTP ON", "a")
    assert scpi.controls("a") and not scpi.controls("b")
    scpi.execute("SYST:HEAR", "b")
    assert scpi.execute("SYST:ERR?", "b").startswith("-221")
    now[0] = 2.0
    scpi.execute("OUTP ON", "b")
    now[0] = 4.0
    scpi.execute("*IDN?", "a")
    assert scpi.controls("b") and not scpi.poll_watchdog()
    now[0] = 5.1
    assert scpi.poll_watchdog() and not hub.sim.output


def test_heartbeat_works_while_simulation_is_paused(server_config):
    async def scenario(app):
        streams = await open_scpi(app)
        assert await ask(streams, "SYST:HEAR:TIM 0.3;:OUTP ON;:OUTP?") == "1"
        app.hub.set_paused(True)
        await asyncio.sleep(0.8)
        assert not app.hub.sim.output

    run_app(server_config(), scenario)


# ---- UDP：对端离开后仍能服务新对端 ----

async def udp_hello(port, receive=True):
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.bind(("127.0.0.1", 0))
        await loop.sock_sendto(sock, b"hello", ("127.0.0.1", port))
        return await asyncio.wait_for(loop.sock_recv(sock, 2048), 3) if receive else None


def test_udp_survives_departed_peers(server_config):
    async def scenario(app):
        port = app.adapter("vofa_udp").port
        for _ in range(3):
            assert (await udp_hello(port)).startswith(b"vp:")
            await asyncio.sleep(0.3)

    run_app(server_config(), scenario)


def test_udp_new_peer_replaces_oldest_when_full(server_config):
    async def scenario(app):
        stream = app.adapter("vofa_udp")
        for _ in range(stream.MAX_CLIENTS + 1):
            await udp_hello(stream.port, receive=False)
            await asyncio.sleep(0.02)
        assert (await udp_hello(stream.port)).startswith(b"vp:")
        assert len(stream.peers) == stream.MAX_CLIENTS

    run_app(server_config(), scenario)


# ---- 坏预设不能拖垮整个页面 ----

def rlc_text():
    return (PRESETS / "rlc_second_order.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("content", [
    "title: 中文\n".encode("gbk"),
    rlc_text().replace("  v_meas: {source: v_c, noise: 0.002}", "  [1]").encode(),
    rlc_text().replace("{type: rlc_series}", "{type: rlc_series, options: 5}").encode(),
])
def test_one_bad_preset_does_not_break_listing_or_scpi(tmp_path, content):
    presets = tmp_path / "presets"
    presets.mkdir()
    shutil.copy(PRESETS / "buck_sync.yaml", presets)
    (presets / "bad.yaml").write_bytes(content)
    hub = Hub(presets, "buck_sync")
    listed = {p["name"]: p.get("error") for p in hub.presets()}
    assert listed["buck_sync"] is None and "bad.yaml" in listed["bad"]
    with pytest.raises(ConfigError):
        hub.load_preset("bad")
    scpi = ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml")
    scpi.execute("SYST:PRES bad")
    assert scpi.execute("SYST:ERR?").startswith("-200")
    assert hub.sim.preset.name == "buck_sync"


def test_scpi_survives_unexpected_handler_error():
    hub = Hub(PRESETS, "buck_sync")
    scpi = ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml")
    hub.load_preset = lambda name: 1 / 0
    scpi.execute("SYST:PRES x")
    assert scpi.execute("SYST:ERR?").startswith("-200")


# ---- 数值 ----

def test_motor_does_not_chatter_with_small_inertia(make_sim):
    sim = make_sim("dc_motor_pid", j=1e-5, t_load=0.6)
    sim.set_output(True)
    sim.run(3000)
    sim.set_output(False)
    sim.run(5000)
    assert abs(sim.sig["speed_rpm"]) < 1e-3


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_plant_parameters_at_limits_do_not_diverge(make_sim, name):
    rnd = random.Random(7)
    for _ in range(12):
        sim = make_sim(name)
        for spec in sim.preset.params.values():
            if spec.group == "保护":
                sim.set_params({spec.name: spec.max})
            elif spec.kind == "float" and spec.group != "环路":
                sim.set_params({spec.name: rnd.choice([spec.min, spec.max, spec.value])})
        sim.set_output(True)
        rows = sim.run(3000)
        assert sim.trip is None or sim.trip["id"] != "numeric"
        assert max(abs(v) for row in rows for v in row) < 1e5


def test_huge_finite_values_are_encodable():
    assert len(encode_wave(SampleBlock(1, 0.0, 1.0, [(1e200, -1e200)]), [0, 1])) == 28 + 8


def test_ramped_set_fault_starts_from_user_value(tmp_path):
    data = yaml.safe_load((PRESETS / "buck_sync.yaml").read_text(encoding="utf-8"))
    data["faults"] = [{"id": "f", "type": "param_drift", "target": "r_load", "mode": "set", "value": 5, "ramp": 0.01}]
    sim = Simulator(parse_preset(data, tmp_path / "x.yaml"))
    sim.set_params({"r_load": 50})
    sim.faults.inject("f", 0.0)
    sim.run(2)
    assert sim.effective["r_load"] == pytest.approx(50, rel=1e-3)
    sim.run(12_000)
    assert sim.effective["r_load"] == pytest.approx(5)


# ---- 其他 ----

def test_reset_drops_undelivered_fault_events():
    hub = Hub(PRESETS, "buck_sync")
    hub.inject_fault("fb_open")
    hub.reset()
    hub.advance(5)
    assert not any("注入故障" in e["message"] for e in hub.history)


def test_empty_param_update_is_silent():
    hub = Hub(PRESETS, "buck_sync")
    before = len(hub.history)
    assert hub.set_params({}) == {} and len(hub.history) == before


def test_scpi_accepts_tab_after_header():
    hub = Hub(PRESETS, "buck_sync")
    ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml").execute("VOLT\t6")
    assert hub.sim.values["vref"] == 6


def test_non_finite_metrics_become_null():
    from virtualplant.engine.preset import load_preset
    preset = load_preset(PRESETS / "rlc_second_order.yaml")
    meta, _ = build_record(preset, {n: s.value for n, s in preset.params.items()}, [float(i) for i in range(20)],
                           [(1.0,) * 4] * 20, 0.0, {"kind": "manual", "detail": ""},
                           [lambda t, v, t0: {"bad": float("nan"), "good": 1.0}])
    assert meta["channels"][0]["metrics"] == {"bad": None, "good": 1.0}
    json.dumps(meta, allow_nan=False)


@pytest.mark.skipif(shutil.which("gcc") is None, reason="未安装 gcc")
def test_failed_startup_removes_c_build_dir(tmp_path):
    (tmp_path / "scpi_map.yaml").write_text("commands: 3\n", encoding="utf-8")
    (tmp_path / "server.yaml").write_text(yaml.safe_dump({
        "default_preset": "thermal_c", "presets": str(ROOT / "examples/c_plugin"),
        "protocols": [{"name": "scpi", "type": "scpi"}]}), encoding="utf-8")

    def builds():
        return set(Path(tempfile.gettempdir()).glob("virtualplant_c_*"))

    before = builds()
    with pytest.raises(ConfigError):
        App(tmp_path / "server.yaml")
    assert builds() == before


@pytest.mark.parametrize("args", [
    ["--time", "0", "--record", "x"], ["--time", "nan", "--record", "x"], ["--time", "-1", "--record", "x"],
    ["--time", "0.001", "--out", "no/such/dir/x.csv"],
])
def test_cli_reports_bad_input_without_traceback(tmp_path, monkeypatch, capsys, args):
    monkeypatch.chdir(tmp_path)
    assert main(["run", "buck_sync", *args, "--records", str(tmp_path / "r")]) == 2
    assert "错误" in capsys.readouterr().err
