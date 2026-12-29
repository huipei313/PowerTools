"""Regression tests for the findings recorded in AUDIT.md (test names carry the finding number)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import aiohttp
import pytest
import yaml
from aiohttp import WSMsgType, web

import powerhub.proxy as proxy
import powerhub.services.radarflow_svc as radar_svc
import powerhub.services.spicelab_svc as spice_svc
from powerhub.config import DEFAULT_CONFIG, PowerHubError, load_config
from powerhub.router import HostRouter, effective_scheme
from powerhub.server import PowerHubServer

ROOT = Path(__file__).resolve().parents[1]
JOB_STATS = {"total": 4, "errors": 0, "source": "MOCK", "simulator": ""}


def make_config(tmp: Path, *enabled: str, domain: str = "localhost", **overrides):
    c = load_config(DEFAULT_CONFIG, host="127.0.0.1", port=0, domain=domain)
    c = replace(
        c,
        bomguard=replace(c.bomguard, enabled="bom" in enabled, reports_dir=tmp / "bom"),
        benchlog=replace(c.benchlog, enabled="bench" in enabled, workspace=tmp / "bench"),
        virtualplant=replace(c.virtualplant, enabled="plant" in enabled, records_dir=tmp / "vp"),
        radarflow=replace(c.radarflow, enabled="radar" in enabled, output_dirs=(tmp / "rf",), render_out_dir=tmp / "rf"),
        spicelab=replace(c.spicelab, enabled="spice" in enabled, output_dirs=(tmp / "sl",), run_out_dir=tmp / "sl"),
    )
    for key, values in overrides.items():
        c = replace(c, **{key: replace(getattr(c, key), **values) if isinstance(values, dict) else values})
    return c


@asynccontextmanager
async def running(config):
    hub = PowerHubServer(config)
    port = await hub.start()
    async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as client:
        try:
            yield hub, client, port
        finally:
            await hub.stop()


async def call(client, method, host, path, **kwargs):
    headers = {"Host": host, **kwargs.pop("headers", {})}
    async with client.request(method, path, headers=headers, **kwargs) as resp:
        body = await resp.read()
        data = json.loads(body) if resp.content_type == "application/json" and body else body
        return resp.status, data, resp.headers


def form(*parts):
    data = aiohttp.FormData()
    for name, content, filename in parts:
        data.add_field(name, content, filename=filename)
    return data


def test_p0_01_cross_site_posts_are_rejected(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom", "radar", "spice")) as (hub, client, _):
            for host in ("bom.localhost", "radar.localhost", "spice.localhost"):
                for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                                {"Origin": "http://loop.localhost"}, {"Sec-Fetch-Site": "cross-site"}):
                    route = "/api/run" if host == "spice.localhost" else "/api/demo"
                    status, _, _ = await call(client, "POST", host, route, headers=headers)
                    assert status == 403, (host, headers)
            assert not hub.spicelab._jobs
            assert (await call(client, "POST", "bom.localhost", "/api/demo", headers={"Origin": "http://bom.localhost"}))[0] == 201
            assert (await call(client, "POST", "bom.localhost", "/api/demo"))[0] == 201

    asyncio.run(scenario())


def test_https_tunnel_headers_reach_upstreams(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bench", "plant", domain="example.com")) as (_, client, _p):
            headers = {"Origin": "https://bench.example.com", "X-Forwarded-Proto": "https"}
            status, _, _ = await call(client, "POST", "bench.example.com", "/api/preview", headers=headers,
                                      json={"condition": "vin12-io1p5", "readings": {}})
            assert status == 200
            ws_headers = {"Host": "plant.example.com", "Origin": "https://plant.example.com", "X-Forwarded-Proto": "https"}
            assert (await call(client, "GET", "plant.example.com", "/", headers=ws_headers))[0] == 200
            async with client.ws_connect("/ws", headers=ws_headers) as ws:
                assert (await ws.receive(timeout=5)).type == WSMsgType.TEXT
            with pytest.raises(aiohttp.WSServerHandshakeError) as err:
                await client.ws_connect("/ws", headers={"Host": "plant.example.com", "Origin": "https://evil.example"})
            assert err.value.status == 403

    asyncio.run(scenario())


def test_p0_02_report_policies(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom", "radar", "spice")) as (_, client, _p):
            _, demo, _ = await call(client, "POST", "bom.localhost", "/api/demo")
            _, _, headers = await call(client, "GET", "bom.localhost", demo["reports"][0]["report_url"])
            policy = headers["Content-Security-Policy"]
            assert policy.startswith("sandbox allow-scripts allow-downloads;")
            assert "script-src 'sha256-" in policy and "allow-same-origin" not in policy
            folder = tmp_path / "sl/e/grid"
            folder.mkdir(parents=True)
            (folder / "report.html").write_text("x")
            _, _, headers = await call(client, "GET", "spice.localhost", "/view/0/e/grid/report.html")
            assert "allow-same-origin" not in headers["Content-Security-Policy"]
            assert headers["Content-Security-Policy"].startswith("sandbox")
            _, demo, _ = await call(client, "POST", "radar.localhost", "/api/demo")
            _, _, headers = await call(client, "GET", "radar.localhost", demo["rendered"][0]["view_url"])
            assert re.search(r"script-src 'sha256-[^']+';", headers["Content-Security-Policy"])
            assert demo["rendered"][0]["summary"]["cards"] == 3  # P2-11
            for host in ("localhost", "bom.localhost", "radar.localhost", "spice.localhost"):
                status, _, headers = await call(client, "HEAD", host, "/")  # P2-12
                assert status == 200 and "script-src 'self';" in headers["Content-Security-Policy"]

    asyncio.run(scenario())


def test_p1_01_total_upload_size_is_limited(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom", "radar", max_body_bytes=1024 * 1024)) as (_, client, _p):
            async def chunked():
                yield b'--X\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
                for _ in range(20):
                    yield b"a" * 100_000

            for host, path in (("bom.localhost", "/api/check"), ("radar.localhost", "/api/render")):
                many = form(*((f"x{i}", b"a" * 300_000, "a.csv") for i in range(8)))
                status, data, _ = await call(client, "POST", host, path, data=many)
                assert status == 413 and "MB" in data["error"]
                status, data, _ = await call(client, "POST", host, path, data=chunked(),
                                             headers={"Content-Type": "multipart/form-data; boundary=X"})
                assert status == 413 and "MB" in data["error"]

    asyncio.run(scenario())


def test_p1_02_queue_is_deduplicated_and_bounded(tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(spice_svc, "_run_job_sync", lambda *a: release.wait(10) and JOB_STATS)
    monkeypatch.setattr(spice_svc.SpiceLabService, "_ltspice_name", lambda self: "LTspice.exe")
    monkeypatch.setattr(spice_svc, "MAX_WAITING_JOBS", 1)

    async def scenario():
        async with running(make_config(tmp_path, "spice")) as (hub, client, _):
            async def submit(mode):
                return await call(client, "POST", "spice.localhost", "/api/run", json={"experiment_id": "filter_ac", "mode": mode})

            first = await submit("grid")
            await asyncio.sleep(0.1)
            again = await submit("grid")
            assert (first[0], again[0], again[1]["duplicate"]) == (202, 200, True)
            assert again[1]["job"]["id"] == first[1]["job"]["id"]
            assert (await submit("mc"))[0] == 202
            assert (await submit("optimize"))[0] == 429
            release.set()
            async with asyncio.timeout(5):
                while any(j["status"] != "done" for j in hub.spicelab._jobs):
                    await asyncio.sleep(0.02)

    asyncio.run(scenario())


def test_p1_03_stop_kills_the_running_simulation(tmp_path, monkeypatch):
    marker = tmp_path / "pids"
    script = f"import os,time;open({str(marker)!r},'a').write(str(os.getpid())+' ');time.sleep(60)"
    real_popen = subprocess.Popen
    monkeypatch.setattr("spicelab.runner.subprocess.Popen", lambda args, **kw: real_popen([sys.executable, "-c", script], **kw))
    monkeypatch.setattr(spice_svc, "find_ltspice", lambda hint=None: Path(sys.executable))

    async def scenario():
        hub = PowerHubServer(make_config(tmp_path, "spice"))
        port = await hub.start()
        async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as client:
            for mode in ("grid", "ablation"):
                await call(client, "POST", "spice.localhost", "/api/run", json={"experiment_id": "buck_tran", "mode": mode})
            async with asyncio.timeout(10):
                while not marker.exists():
                    await asyncio.sleep(0.05)
        started = time.monotonic()
        await hub.stop()
        assert time.monotonic() - started < 8
        assert [j["status"] for j in hub.spicelab._jobs] == ["cancelled", "cancelled"]
        assert len(marker.read_text().split()) == 1

    asyncio.run(scenario())


def test_p1_04_and_14_websocket_shutdown_close_code_and_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(proxy, "WS_HEARTBEAT", 0.5)

    async def scenario():
        hub = PowerHubServer(make_config(tmp_path, "plant"))
        port = await hub.start()
        async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as client:
            async def closed(ws):
                while (await ws.receive(timeout=8)).type in (WSMsgType.TEXT, WSMsgType.BINARY):
                    pass
                return ws.close_code

            ws = await client.ws_connect("/ws", headers={"Host": "plant.localhost"})
            await ws.send_str("x" * (300 * 1024))
            assert await closed(ws) == 1009

            silent = await client.ws_connect("/ws", headers={"Host": "plant.localhost"}, autoping=False)
            async with asyncio.timeout(8):
                while hub.virtualplant._sockets:
                    await asyncio.sleep(0.05)
            await silent.close()

            ws = await client.ws_connect("/ws", headers={"Host": "plant.localhost"})
            waiter = asyncio.create_task(closed(ws))
            await asyncio.sleep(0.2)
            started = time.monotonic()
            await hub.stop()
            assert time.monotonic() - started < 8
            assert await waiter == 1001

    asyncio.run(scenario())


def test_p1_05_and_15_proxy_streams_bodies(tmp_path, monkeypatch):
    async def scenario():
        async with running(make_config(tmp_path, "bench")) as (_, client, port):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            body = b'{"condition":"vin12-io1p5","readings":{}}'
            writer.write(b"POST /api/preview HTTP/1.1\r\nHost: bench.localhost\r\nConnection: close\r\n"
                         b"Expect: 100-continue\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            assert b"HTTP/1.1 200" in await asyncio.wait_for(reader.read(), 5)
            writer.close()

            async def forbidden(self):
                raise AssertionError("body must not be buffered")

            monkeypatch.setattr(web.Request, "read", forbidden)
            padded = body[:-1] + b" " * (20 * 1024 * 1024) + b"}"
            assert (await call(client, "POST", "bench.localhost", "/api/preview", data=io.BytesIO(padded)))[0] == 200
            monkeypatch.setattr("powerhub.services.benchlog_svc.MAX_BODY", 1024 * 1024)
            status, data, _ = await call(client, "POST", "bench.localhost", "/api/preview", data=io.BytesIO(padded))
            assert status == 413 and "MB" in data["error"]

    asyncio.run(scenario())


def test_p1_06_broken_upstream_drops_the_connection():
    async def scenario():
        async def upstream(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n" + b"A" * 1000)
            await writer.drain()
            await asyncio.sleep(0.1)
            writer.close()

        server = await asyncio.start_server(upstream, "127.0.0.1", 0)
        target = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with aiohttp.ClientSession() as session:
            app = web.Application()
            async def forward(request):
                return await proxy.proxy_http(request, target, session)

            app.router.add_get("/", forward)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            with pytest.raises(aiohttp.ClientError):
                async with session.get(f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/") as resp:
                    await asyncio.wait_for(resp.read(), 5)
            await runner.cleanup()
        server.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("content", ["[]", "{", '{"topic": null, "meta": 1, "records": {}, "data_kind": []}', '{"records": [1]}'])
def test_p1_07_damaged_results_only_affect_themselves(tmp_path, content):
    for folder, page, data in (("sl/e/grid", "report.html", "results.json"), ("rf/t", "dashboard.html", "result.json")):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / page).write_text("x")
        (tmp_path / folder / data).write_text(content)

    async def scenario():
        async with running(make_config(tmp_path, "spice", "radar")) as (hub, client, _):
            assert len((await call(client, "GET", "spice.localhost", "/api/reports"))[1]["reports"]) == 1
            assert len((await call(client, "GET", "radar.localhost", "/api/topics"))[1]["topics"]) == 1
            hub.radarflow.status = lambda: 1 / 0
            status, data, _ = await call(client, "GET", "localhost", "/api/status")
            ready = {t["key"]: t["status"]["ready"] for t in data["tools"]}
            assert status == 200 and ready["spicelab"] and not ready["radarflow"]
            assert not re.search(r"[A-Za-z]:\\\\", json.dumps(data))  # P2-07

    asyncio.run(scenario())


def test_p1_08_unlisted_render_folder_is_browsable(tmp_path):
    dirs = {"output_dirs": (tmp_path / "x/out", tmp_path / "x/out"), "render_out_dir": tmp_path / "y/out"}

    async def scenario():
        async with running(make_config(tmp_path, "radar", radarflow=dirs)) as (_, client, _p):
            _, demo, _ = await call(client, "POST", "radar.localhost", "/api/demo")
            assert (await call(client, "GET", "radar.localhost", demo["rendered"][0]["view_url"]))[0] == 200
            _, listed, _ = await call(client, "GET", "radar.localhost", "/api/topics")
            assert {t["source_label"] for t in listed["topics"]} == {"在线生成"}

    asyncio.run(scenario())


def test_p1_09_readers_never_see_partial_files(tmp_path):
    config = make_config(tmp_path, "radar").radarflow
    args = (config.topics_dir / "template_entity_audit.yaml", [config.examples_dir / "entity_audit"], None, tmp_path)
    radar_svc._render_sync(*args)
    folder = tmp_path / "template-entity-audit"
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(lambda: [radar_svc._render_sync(*args) for _ in range(15)])
        while not writer.done():
            assert radar_svc.read_view_file(folder, "dashboard.html").rstrip().endswith(b"</html>")
            time.sleep(0.001)
        writer.result()
    assert not list(tmp_path.glob(".phb-*"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_p1_10_power_throttling_is_disabled(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr("powerhub.services.virtualplant_svc._disable_power_throttling", lambda: calls.append(1))

    async def scenario():
        async with running(make_config(tmp_path, "plant")):
            assert calls

    asyncio.run(scenario())


def test_p1_11_status_does_not_block_the_event_loop(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom")) as (hub, client, _):
            hub.bomguard.status = lambda: time.sleep(0.6) or {"enabled": True, "ready": True}
            request = asyncio.create_task(call(client, "GET", "localhost", "/api/status"))
            longest, last = 0.0, time.perf_counter()
            while not request.done():
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                longest, last = max(longest, now - last), now
            assert longest < 0.3

    asyncio.run(scenario())


def test_p1_12_malformed_input_gets_json_errors(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom", "radar", "spice")) as (hub, client, _):
            async def expect_400(host, path, **kwargs):
                status, data, _ = await call(client, "POST", host, path, **kwargs)
                assert status == 400 and data["error"], (path, status, data)
                assert not re.search(r"[A-Za-z]:\\", data["error"])

            multipart = {"Content-Type": "multipart/form-data; boundary=X"}
            for host, path in (("bom.localhost", "/api/check"), ("radar.localhost", "/api/render")):
                await expect_400(host, path, data=b"garbage", headers=multipart)
                await expect_400(host, path, data=b"x", headers={"Content-Type": "multipart/form-data"})
            await expect_400("bom.localhost", "/api/check", headers=multipart,
                             data=b'--X\r\nContent-Disposition: form-data; name="note"\r\n\r\n\xff\r\n--X--\r\n')
            for body in (b"[]", b"null", b"[" * 100_000):
                await expect_400("spice.localhost", "/api/check", data=body)
            csv = (hub.config.bomguard.examples_dir / "mock_v1.csv").read_bytes()
            await expect_400("bom.localhost", "/api/check", data=form(("file", csv, "a.csv"), ("rails", b"[1]", "r.yaml")))
            for name in ("x" * 300 + ".csv", "CON.csv"):
                assert (await call(client, "POST", "bom.localhost", "/api/check", data=form(("file", csv, name))))[0] == 201

            radar = hub.config.radarflow
            topic = (radar.topics_dir / "template_daily_radar.yaml").read_bytes()
            inputs = [("inputs", p.read_bytes(), "same.json") for p in (radar.examples_dir / "daily_radar/input").glob("*.json")]
            history = (radar.examples_dir / "daily_radar/history.json").read_bytes()
            upload = form(("topic", topic, "history.yaml"), *inputs, ("history", history, "inputs.json"))
            assert (await call(client, "POST", "radar.localhost", "/api/render", data=upload))[0] == 201

    asyncio.run(scenario())


def write_config(tmp_path, section, **values):
    raw = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    raw = json.loads(json.dumps(raw), object_hook=lambda d: {
        k: [str((DEFAULT_CONFIG.parent / x).resolve()) if str(x).startswith("..") else x for x in v] if isinstance(v, list)
        else str((DEFAULT_CONFIG.parent / v).resolve()) if isinstance(v, str) and v.startswith("..") else v
        for k, v in d.items()})
    raw[section].update(values)
    path = tmp_path / "hub.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    return path


@pytest.mark.parametrize("values", [{"allow_run": "false"}, {"allow_runs": False}])
def test_p1_13_unsafe_config_mistakes_are_rejected(tmp_path, values):
    with pytest.raises(PowerHubError, match=next(iter(values))):
        load_config(write_config(tmp_path, "spicelab", **values))


def cli(*args):
    return subprocess.run([sys.executable, "-m", "powerhub", *map(str, args)], capture_output=True, timeout=60)


def test_p2_01_default_rules_are_used(tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_text("nonsense: 1\n", encoding="utf-8")

    async def scenario():
        async with running(make_config(tmp_path, "bom", bomguard={"default_rules": rules})) as (_, client, _p):
            assert (await call(client, "POST", "bom.localhost", "/api/demo"))[0] == 400

    asyncio.run(scenario())


def test_p2_02_and_03_cli_exit_codes(tmp_path):
    missing = str(tmp_path / "none")
    assert cli("check", "--config", write_config(tmp_path, "radarflow", output_dirs=[missing], render_out_dir=missing)).returncode == 0
    assert cli("check", "--config", write_config(tmp_path, "radarflow", topics_dir=missing)).returncode == 1
    assert cli("routes", "--domain", "example.com").returncode == 0
    with socket.create_server(("127.0.0.1", 0)) as busy:
        result = cli("serve", "--port", busy.getsockname()[1])
    assert result.returncode == 2 and b"Traceback" not in result.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_p2_04_start_script_only_passes_given_values(tmp_path):
    (tmp_path / "uv.cmd").write_text("@echo ARGS %*\r\n@exit /b 3\r\n")

    def run(*args):
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-File", ROOT / "deploy/start_powerhub.ps1", *args],
            capture_output=True, text=True, timeout=60, env={**os.environ, "PATH": f"{tmp_path};{os.environ['PATH']}"},
        )
        assert done.returncode == 3
        return next(line for line in done.stdout.splitlines() if line.startswith("ARGS")).strip()

    assert run() == "ARGS run powerhub serve"
    assert run("-Domain", "a.example", "-ExtraDomain", "b.example,c.example").endswith(
        "--domain a.example --extra-domain b.example --extra-domain c.example")
    assert run("-BindHost", "127.0.0.1", "-Port", "0").endswith("--host 127.0.0.1 --port 0")


def test_p2_05_06_and_12_routing(tmp_path):
    router = HostRouter(load_config(DEFAULT_CONFIG, domain="tools.example.com"))
    hosts = re.findall(r"^([\w.]+\.example\.com)", (ROOT / "deploy/Caddyfile.example").read_text(encoding="utf-8"), re.M)
    assert len({router.resolve(h) for h in hosts}) == 8
    assert effective_scheme("http", "http", "https") == "https"

    async def scenario():
        async with running(make_config(tmp_path)) as (_, client, _p):
            for host in ("u@bom.localhost", "bom.localhost/x", "[::1"):
                assert (await call(client, "GET", host, "/"))[0] == 400

    asyncio.run(scenario())


def test_p2_10_failures_are_not_shown_as_success(tmp_path, monkeypatch):
    monkeypatch.setattr(spice_svc, "_run_job_sync", lambda *a: {**JOB_STATS, "errors": 4})
    monkeypatch.setattr(spice_svc.SpiceLabService, "_ltspice_name", lambda self: "LTspice.exe")

    def broken(*args, **kwargs):
        raise OSError("disk")

    async def scenario():
        async with running(make_config(tmp_path, "spice", "bench")) as (hub, client, _):
            await call(client, "POST", "spice.localhost", "/api/run", json={"experiment_id": "filter_ac", "mode": "grid"})
            await asyncio.sleep(0.3)
            assert hub.spicelab._jobs[0]["status"] == "no_result"
            monkeypatch.setattr("powerhub.services.benchlog_svc.load_records", broken)
            assert not hub.benchlog.status()["ready"]

    asyncio.run(scenario())
