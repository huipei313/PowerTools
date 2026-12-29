"""Second-pass regression checks with isolated archives and local upstreams."""

import asyncio
import ctypes
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from aiohttp.test_utils import make_mocked_request
from multidict import CIMultiDict

from powerhub import proxy
from powerhub.archive import current_report, local_path, staged_report, valid_segment
from powerhub.cli import _cmd_check, _print_routes
from powerhub.config import PowerHubError, load_config
from powerhub.http_util import read_view_file
from powerhub.router import HostRouter, parse_host_header
from powerhub.server import PowerHubServer
from powerhub.services import radarflow_svc as rf, spicelab_svc as sl
from powerhub.services.bomguard_svc import BOMGuardService
from test_regressions import JOB_STATS, call, form, make_config, running, write_config


def test_origin_scheme_ports_and_proxy_trust(tmp_path):
    async def scenario():
        cfg = make_config(tmp_path, "bom", domain="example.com")
        async with running(cfg) as (_, client, _port):
            for origin in ("http://[", "http://bom.example.com", "https://bom.example.com:8080", "https://bom.example.com/path"):
                headers = {"Origin": origin, "X-Forwarded-Proto": "https"}
                assert (await call(client, "POST", "bom.example.com", "/api/demo", headers=headers))[0] == 403
            assert (await call(client, "POST", "bom.example.com", "/api/demo", headers={
                "Origin": "https://bom.example.com", "X-Forwarded-Proto": "https"}))[0] == 201
            assert (await call(client, "GET", "elsewhere.example", "/api/status"))[0] == 404
        hub = PowerHubServer(cfg)
        req = make_mocked_request("GET", "/api/status", headers={"Host": "example.com", "X-Forwarded-Proto": "https"})
        response = await hub._dispatch(req.clone(remote="192.0.2.12"))
        assert json.loads(response.body)["scheme"] == "http"
        for host in ("bom.example.com:", "bom.example.com..", "[::1]suffix", "bad_label.example.com"):
            assert parse_host_header(host) == ("", None)
    asyncio.run(scenario())


def test_hop_headers_and_chunked_benchlog(tmp_path, monkeypatch):
    headers = CIMultiDict([("Connection", "keep-alive, X-Test"), ("X-Test", "drop"), ("Trailer", "Digest"),
                           ("Set-Cookie", "a"), ("Set-Cookie", "b")])
    assert list(proxy._forwardable(headers, proxy._RESPONSE_SKIP).items()) == [("Set-Cookie", "a"), ("Set-Cookie", "b")]

    async def chunks(size):
        yield b'{"condition":"vin12-io1p5",'
        yield b'"readings":{}}' + b' ' * size

    async def scenario():
        async with running(make_config(tmp_path, "bench", max_body_bytes=65536)) as (_, client, _port):
            async def forbidden(self):
                raise AssertionError("chunked upload was buffered")
            monkeypatch.setattr(proxy.web.Request, "read", forbidden)
            status, info, _ = await call(client, "POST", "bench.localhost", "/api/preview", data=chunks(4096))
            assert status == 200 and "derived" in info
            assert (await call(client, "POST", "bench.localhost", "/api/preview", data=chunks(70000)))[0] == 413
    asyncio.run(scenario())


def test_multipart_file_stream_and_cleanup(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(uploads))
    async def scenario():
        async with running(make_config(tmp_path, "bom", "radar")) as (_, client, _):
            for content, name in ((b"", "empty.csv"), (b"PK", "bad.epro2"), (b"MOCK", "invalid.txt")):
                status, data, _ = await call(client, "POST", "bom.localhost", "/api/check", data=form(("file", content, name)))
                assert status == 400 and data["error"]
                assert not list(uploads.iterdir())
            csv = b"Designator,Value,Footprint\nR1,1k,R0805\n"
            good = form(("v1", csv, "mock.csv"), ("v2", csv, "mock.csv"))
            assert (await call(client, "POST", "bom.localhost", "/api/diff", data=good))[0] == 201
            assert not list(uploads.iterdir())
            upload = form(("file", csv, "mock.csv"))
            upload.add_field("note", "x" * 65537)
            assert (await call(client, "POST", "bom.localhost", "/api/check", data=upload))[0] == 413
            assert not list(uploads.iterdir())
            bad = form(("topic", b"MOCK", "topic.yaml"), ("inputs", b"x", "a.json"), ("history", b"x", "topic.yaml"))
            assert (await call(client, "POST", "radar.localhost", "/api/render", data=bad))[0] == 400
            assert not list(uploads.iterdir())
    asyncio.run(scenario())


def test_multipart_writes_before_last_chunk(tmp_path, monkeypatch):
    uploads = tmp_path / "incoming"
    uploads.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(uploads))

    async def body():
        yield b'--form\r\nContent-Disposition: form-data; name="file"; filename="mock.csv"\r\n\r\n'
        yield b"Designator,Value\nR1,1k\n" + b"\n" * (256 * 1024)
        async with asyncio.timeout(5):
            while not any(p.is_file() and p.stat().st_size >= 65536 for p in uploads.rglob("*")):
                await asyncio.sleep(0.01)
        yield b'\r\n--form--\r\n'

    async def scenario():
        async with running(make_config(tmp_path, "bom")) as (_, client, _):
            status, data, _ = await call(client, "POST", "bom.localhost", "/api/check", data=body(),
                                         headers={"Content-Type": "multipart/form-data; boundary=form"})
            assert status == 201 and data["components"] == 1
            assert not list(uploads.iterdir())
    asyncio.run(scenario())


def test_windows_segments_and_linked_directories(tmp_path):
    for part in ("..", "C:", "aux.txt", "COM1", "NUL", "name ", "log.", "file:stream", "folder\\file"):
        assert not valid_segment(part)
    cfg = make_config(tmp_path, "spice", "radar", "bom")
    outside = tmp_path / "other"
    shutil.copytree(cfg.spicelab.experiments_dir / "filter_ac", outside)
    for name in ("result.json", "meta.json", "report.html"):
        (outside / name).write_text('{"title":"MOCK"}')
    for root in (cfg.radarflow.render_out_dir, cfg.bomguard.reports_dir, cfg.spicelab.run_out_dir):
        root.mkdir()
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(outside), str(root / "linked"))
        else:
            (root / "linked").symlink_to(outside, target_is_directory=True)
        assert local_path(root, "linked") is None
        with pytest.raises(ValueError), staged_report(root, "linked"):
            pytest.fail("unexpected write through link")
    assert not rf.RadarFlowService(cfg.radarflow)._discover_topics()
    assert not BOMGuardService(cfg.bomguard)._list_reports()
    service = sl.SpiceLabService(replace(cfg.spicelab, experiments_dir=cfg.spicelab.run_out_dir))
    assert not service._discover_experiments() and not service._discover_reports()
    assert (outside / "report.html").read_text() == '{"title":"MOCK"}'


def test_report_publish_isolation_and_recovery(tmp_path):
    root = tmp_path / "reports"
    folder = root / "sample" / "grid"
    def publish(text, fail=False):
        with staged_report(root, "sample", "grid") as stage:
            (stage / "results.json").write_text(json.dumps({"sample": text}))
            if fail:
                assert read_view_file(root, "sample", "grid", "report.html") == b"first"
                raise OSError("MOCK write failure")
            (stage / "report.html").write_text(text)
    publish("first")
    with pytest.raises(OSError):
        publish("bad", True)
    assert json.loads((current_report(folder) / "results.json").read_text())["sample"] == "first"
    publish("second")
    assert read_view_file(root, "sample", "grid", "report.html") == b"second"
    assert (folder / "report.html").read_text() == "first"
    sl._refresh_index(root)
    assert (current_report(folder).relative_to(root) / "report.html").as_posix() in (root / "index.html").read_text(encoding="utf-8")
    assert not list(root.glob(".phb-*"))


def test_readers_follow_version_switches_without_regression(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    def publish(n):
        with staged_report(tmp_path, "sample") as stage:
            (stage / "dashboard.html").write_text(str(n), encoding="ascii")

    def republish():
        for n in range(1, 201):
            publish(n)

    publish(0)
    last = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(republish)
        while not writer.done():
            current = int(read_view_file(tmp_path, "sample", "dashboard.html"))
            assert current >= last
            last = current
        writer.result()
    assert read_view_file(tmp_path, "sample", "dashboard.html") == b"200"


def test_radar_mode_switch_and_same_name_sources(tmp_path):
    one, two, dest = (tmp_path / key / "project/out" for key in ("one", "two", "dest"))
    config = make_config(tmp_path, "radar", radarflow={"output_dirs": (one, two, one), "render_out_dir": dest}).radarflow
    for folder in (one, two, dest):
        sample = folder / "template-entity-audit"
        sample.mkdir(parents=True)
        (sample / "radar.md").write_text("old")
    rf._render_sync(config.topics_dir / "template_entity_audit.yaml", [config.examples_dir / "entity_audit"], None, dest)
    topics = rf.RadarFlowService(config)._discover_topics()
    assert len(topics) == len({t["source_label"] for t in topics}) == 3
    latest = next(t for t in topics if t["source_index"] == 2)
    assert latest["markdown_url"].endswith("/diff_report.md") and "radar.md" not in latest["files"]
    assert (dest / latest["topic_id"] / "radar.md").read_text() == "old"


def test_bom_archive_failure_concurrency_and_count(tmp_path):
    cfg = make_config(tmp_path, "bom")
    service = BOMGuardService(cfg.bomguard)
    with patch.object(Path, "write_text", side_effect=OSError("MOCK")), pytest.raises(OSError):
        service._save_report("MOCK", {})
    assert not list(cfg.bomguard.reports_dir.iterdir())
    for i in range(99):
        service._save_report("MOCK", {"title": str(i)})

    async def scenario():
        async with running(cfg) as (hub, client, _):
            async def submit(i):
                upload = form(("file", b"Designator,Value\nR1,1k\n", f"mock{i}.csv"))
                status, data, _ = await call(client, "POST", "bom.localhost", "/api/check", data=upload)
                assert status == 201
                return data["id"]
            ids = await asyncio.gather(*(submit(i) for i in range(5)))
            assert len(set(ids)) == 5
            _, data, _ = await call(client, "GET", "bom.localhost", "/api/reports")
            assert len(data["reports"]) == 100 and data["total"] == hub.bomguard.status()["report_count"] == 104
    asyncio.run(scenario())


def test_spice_mixed_verdicts_and_unlisted_run_dir(tmp_path):
    roots = (tmp_path / "a/out", tmp_path / "b/out")
    cfg = make_config(tmp_path, "spice", spicelab={"output_dirs": roots})
    for root in (*roots, cfg.spicelab.run_out_dir):
        folder = root / "sample/grid"
        folder.mkdir(parents=True)
        (folder / "report.html").write_text("MOCK")
        data = {"records": [{"overall": status} for status in ("safe", "marginal", "fail", "error")]}
        (folder / "results.json").write_text(json.dumps(data))
    async def scenario():
        async with running(cfg) as (_, client, _port):
            _, data, _ = await call(client, "GET", "spice.localhost", "/api/reports")
            assert len({r["source_label"] for r in data["reports"]}) == 3
            for report in data["reports"]:
                assert (report["pass_count"], report["total"], report["error_count"]) == (2, 4, 1)
                assert (await call(client, "GET", "spice.localhost", report["view_url"]))[1] == b"MOCK"
    asyncio.run(scenario())


def test_spice_restart_retention_and_error_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "MAX_FINISHED_JOBS", 1)
    monkeypatch.setattr(sl.SpiceLabService, "_ltspice_name", lambda self: "MOCK")
    runs = []
    def work(*args):
        runs.append(args[2])
        if len(runs) == 1:
            raise OSError("MOCK")
        return JOB_STATS
    monkeypatch.setattr(sl, "_run_job_sync", work)

    async def scenario():
        async with running(make_config(tmp_path, "spice")) as (hub, client, _):
            svc = hub.spicelab
            for mode, expected in [("grid", "error"), ("mc", "done")]:
                await svc.start()
                status, _, _ = await call(client, "POST", "spice.localhost", "/api/run",
                                           json={"experiment_id": "filter_ac", "mode": mode})
                assert status == 202
                await asyncio.wait_for(svc._queue.join(), 5)
                assert [j["status"] for j in svc._jobs] == [expected]
                await svc.stop()
            assert runs == ["grid", "mc"]
    asyncio.run(scenario())


def test_config_check_routes_and_deploy(tmp_path, capsys):
    for key, value in (("port", 1.5), ("port", True), ("base_domain", "bad.example:9"), ("host", " ")):
        with pytest.raises(PowerHubError):
            load_config(write_config(tmp_path, "server", **{key: value}))
    duplicate = tmp_path / "duplicate.yaml"
    duplicate.write_text("spicelab:\n  allow_run: false\n  allow_run: true\n", encoding="utf-8")
    with pytest.raises(PowerHubError, match="allow_run"):
        load_config(duplicate)
    cfg = load_config(domain="example.com")
    assert _cmd_check(replace(cfg, virtualplant=replace(cfg.virtualplant, preset="missing-mock"))) == 1
    capsys.readouterr()
    _print_routes(replace(cfg, server=replace(cfg.server, public_scheme="http")))
    result = capsys.readouterr().out
    assert "http://bench.example.com/" in result
    ingress = yaml.safe_load("ingress:\n" + result.split("\ningress:\n")[1])["ingress"]
    assert len(ingress) == 19 and ingress[-1] == {"service": "http_status:404"}
    deployed = yaml.safe_load((cfg.config_path.parents[1] / "deploy/cloudflared-config.example.yml").read_text(encoding="utf-8"))
    hosts = [row["hostname"] for row in deployed["ingress"][:-1]]
    assert {HostRouter(cfg).resolve(host) for host in hosts} == set(cfg.subdomains)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_virtualplant_process_policy_and_speed(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "plant")) as (hub, client, _):
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.GetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
            state = (ctypes.c_ulong * 3)(1, 0, 0)
            assert kernel.GetProcessInformation(kernel.GetCurrentProcess(), 4, state, ctypes.sizeof(state))
            assert state[1] & 1 and not state[2] & 1
            async with client.ws_connect("/ws", headers={"Host": "plant.localhost"}) as ws:
                await ws.send_json({"id": 1, "jsonrpc": "2.0", "method": "output.set", "params": {"on": True}})
                async with asyncio.timeout(8):
                    while True:
                        msg = await ws.receive_json()
                        if msg.get("method") == "state" and msg["params"]["speed"] > 0:
                            data = msg["params"]
                            print("VirtualPlant speed/target", data["speed"], data["time_scale"], "lagging", data["lagging"])
                            assert data["t"] > 0 and hub.virtualplant.status()["clients"] == 1
                            break
    asyncio.run(scenario())


def test_real_ltspice_complete_then_shutdown(tmp_path, monkeypatch):
    try:
        exe = sl.find_ltspice()
    except FileNotFoundError:
        pytest.skip("LTspice unavailable")
    if sys.platform != "win32":
        pytest.skip("Windows LTspice only")
    cfg = make_config(tmp_path, "spice")
    exps = tmp_path / "experiments"
    for name in ("filter_ac", "buck_tran"):
        shutil.copytree(cfg.spicelab.experiments_dir / name, exps / name)
    plan = exps / "filter_ac/experiment.yaml"
    data = yaml.safe_load(plan.read_text(encoding="utf-8"))
    data["grid"] = {"x": {"param": "R2", "values": [9000, 10000]}}
    plan.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    cfg = replace(cfg, spicelab=replace(cfg.spicelab, output_dirs=(), experiments_dir=exps, ltspice=str(exe)))
    launched = threading.Event()
    children = []
    real = subprocess.Popen
    def track(args, **kwargs):
        proc = real(args, **kwargs)
        if Path(args[0]) == exe:
            children.append(proc)
            launched.set()
        return proc

    async def scenario(work):
        monkeypatch.setenv("SPICELAB_WORK_ROOT", str(work))
        monkeypatch.setattr(subprocess, "Popen", track)
        async with running(cfg) as (hub, client, _):
            async def submit(exp, mode):
                status, _, _ = await call(client, "POST", "spice.localhost", "/api/run", json={"experiment_id": exp, "mode": mode})
                assert status == 202
            await submit("filter_ac", "grid")
            await asyncio.wait_for(hub.spicelab._queue.join(), 80)
            job = hub.spicelab._jobs[0]
            assert job["status"] == "done" and job["stats"]["errors"] == 0, job
            assert job["stats"]["total"] == 2 and len(children) == 2
            print("LTspice", job["stats"])
            report_base = job["report_url"].removesuffix("report.html")
            for name in ("report.html", "results.json", "results.csv"):
                status, content, _ = await call(client, "GET", "spice.localhost", report_base + name)
                assert status == 200 and content
                if name == "results.json":
                    assert len(content["records"]) == 2
            launched.clear()
            await submit("buck_tran", "grid")
            assert await asyncio.to_thread(launched.wait, 10)
            await submit("buck_tran", "ablation")
            assert children[-1].poll() is None
            start = time.monotonic()
            await hub.stop()
            elapsed = time.monotonic() - start
            print("LTspice shutdown seconds", round(elapsed, 3), "children", len(children))
            assert elapsed < 8 and all(p.poll() is not None for p in children)
            assert [j["status"] for j in hub.spicelab._jobs] == ["done", "cancelled", "cancelled"]
            await asyncio.wait_for(hub.spicelab._queue.join(), 1)
            assert not list(work.iterdir())
    with tempfile.TemporaryDirectory(prefix="phb_lt_") as tmp:
        asyncio.run(scenario(Path(tmp)))
