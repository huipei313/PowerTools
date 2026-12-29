"""Checks for file locks, folder names, command line output, process shutdown and proxied HEAD."""

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from powerhub.archive import current_report, staged_report
from powerhub.cli import _cmd_check, _print_routes, _print_storage
from powerhub.config import load_config
from powerhub.services import bomguard_svc, spicelab_svc as sl
from test_regressions import JOB_STATS, ROOT, call, form, make_config, running, write_config

CSV = b"Designator,Value\nR1,1k\n"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


# Runs detached, joins the console of the given process and closes its window.
CLOSE_WINDOW = """
import ctypes, sys
from ctypes import wintypes
kernel, user = ctypes.WinDLL("kernel32"), ctypes.WinDLL("user32")
kernel.GetConsoleWindow.restype = wintypes.HWND
user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel.FreeConsole()
assert kernel.AttachConsole(int(sys.argv[1]))
window = kernel.GetConsoleWindow()
kernel.FreeConsole()
assert window and user.PostMessageW(window, 0x0010, 0, 0)
"""


def hold_open(path, seconds=0.4):
    """Keep a file open for a moment, as an indexer or virus scanner does."""
    handle = open(path, "rb")
    threading.Timer(seconds, handle.close).start()


@pytest.mark.parametrize("existing", [False, True])
def test_p1_21_publish_waits_for_a_briefly_locked_file(tmp_path, existing):
    if existing:
        with staged_report(tmp_path, "t") as stage:
            (stage / "report.html").write_text("old")
    with staged_report(tmp_path, "t") as stage:
        (stage / "report.html").write_text("new")
        hold_open(stage / "report.html")
    assert (current_report(tmp_path / "t") / "report.html").read_text() == "new"
    assert not list(tmp_path.glob(".phb-*"))


def test_p1_21_locked_upload_does_not_fail_the_request(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(uploads))
    check = bomguard_svc._run_check_sync

    def check_then_hold(board, *args):
        result = check(board, *args)
        hold_open(board)
        return result

    monkeypatch.setattr(bomguard_svc, "_run_check_sync", check_then_hold)

    async def scenario():
        async with running(make_config(tmp_path, "bom")) as (_, client, _p):
            status, data, _ = await call(client, "POST", "bom.localhost", "/api/check", data=form(("file", CSV, "a.csv")))
            assert status == 201, data
            assert not list(uploads.iterdir())
    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["滤波器 #2 100%", " 前空格"])
def test_p1_22_and_p2_24_folder_names_allowed_by_spicelab_work(tmp_path, monkeypatch, name):
    monkeypatch.setattr(sl, "_run_job_sync", lambda *a: JOB_STATS)
    monkeypatch.setattr(sl.SpiceLabService, "_ltspice_name", lambda self: "MOCK")
    cfg = make_config(tmp_path, "spice")
    shutil.copytree(cfg.spicelab.experiments_dir / "filter_ac", tmp_path / "exp" / name)
    (tmp_path / "exp" / ".hidden").mkdir()
    folder = cfg.spicelab.run_out_dir / name / "grid"
    folder.mkdir(parents=True)
    (folder / "report.html").write_text("MOCK")
    cfg = replace(cfg, spicelab=replace(cfg.spicelab, experiments_dir=tmp_path / "exp"))

    async def scenario():
        async with running(cfg) as (hub, client, _):
            _, data, _ = await call(client, "GET", "spice.localhost", "/api/experiments")
            assert [e["id"] for e in data["experiments"]] == [name]
            assert (await call(client, "POST", "spice.localhost", "/api/check", json={"experiment_id": name}))[0] == 200
            status, _, _ = await call(client, "POST", "spice.localhost", "/api/run", json={"experiment_id": name, "mode": "grid"})
            assert status == 202
            await asyncio.wait_for(hub.spicelab._queue.join(), 5)
            _, data, _ = await call(client, "GET", "spice.localhost", "/api/reports")
            for url in (data["reports"][0]["view_url"], hub.spicelab._jobs[0]["report_url"]):
                assert (await call(client, "GET", "spice.localhost", url))[:2] == (200, b"MOCK")
            for bad in ("/view/0/.hidden/grid/report.html", "/view/0/CON/grid/report.html", "/view/0/a%5Cb/grid/report.html",
                        "/view/0/..%5C..%5Cexp/grid/report.html", "/view/0/a%00b/grid/report.html"):
                assert (await call(client, "GET", "spice.localhost", bad))[0] == 400
    asyncio.run(scenario())


def test_p1_12_undecodable_file_name_is_accepted(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom")) as (_, client, _p):
            body = (b'--X\r\nContent-Disposition: form-data; name="file"; filename="' + "板卡.csv".encode("gbk")
                    + b'"\r\n\r\n' + CSV + b"\r\n--X--\r\n")
            status, data, _ = await call(client, "POST", "bom.localhost", "/api/check", data=body,
                                         headers={"Content-Type": "multipart/form-data; boundary=X"})
            assert status == 201 and data["input"].endswith(".csv")
            data["input"].encode("utf-8")
    asyncio.run(scenario())


def test_p2_14_check_reads_the_files_that_serve_needs(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("nonsense: 1\n", encoding="utf-8")
    cfg = load_config()
    assert _cmd_check(cfg) == 0
    for broken in (
        replace(cfg, benchlog=replace(cfg.benchlog, plan=bad)),
        replace(cfg, bomguard=replace(cfg.bomguard, default_rules=bad)),
        replace(cfg, virtualplant=replace(cfg.virtualplant, presets_dir=tmp_path, preset="bad")),
        replace(cfg, virtualplant=replace(cfg.virtualplant, web_only_config=bad)),
    ):
        capsys.readouterr()
        assert _cmd_check(broken) == 1
        assert "[无效]" in capsys.readouterr().out


def test_p2_14_routes_cover_every_configured_domain(capsys):
    _print_routes(load_config(domain="a.example", extra_domains=["b.example"]))
    text = capsys.readouterr().out
    ingress = yaml.safe_load("ingress:\n" + text.split("\ningress:\n")[1])["ingress"]
    hosts = [row.get("hostname") for row in ingress]
    assert len(hosts) == 37 and {"bench.a.example", "bench.b.example"} < set(hosts) and hosts[-1] is None
    assert "https://bench.b.example/" in text


@windows_only
def test_p2_15_start_script_survives_redirected_output(tmp_path):
    (tmp_path / "uv.cmd").write_text("@echo progress 1>&2\r\n@echo ARGS %*\r\n@exit /b 3\r\n")
    script, log = ROOT / "deploy/start_powerhub.ps1", tmp_path / "hub.log"

    def run(command, path):
        return subprocess.run(["powershell.exe", "-NoProfile", "-Command", command + "; exit $LASTEXITCODE"],
                              capture_output=True, timeout=60, env={**os.environ, "PATH": path}).returncode

    assert run(f"& '{script}' *> '{log}'", f"{tmp_path};{os.environ['PATH']}") == 3
    assert "ARGS run powerhub serve" in log.read_text(encoding="utf-16")
    system = Path(os.environ["SystemRoot"], "System32")
    assert run(f"& '{script}'", f"{system};{system / 'WindowsPowerShell/v1.0'}") != 0


@windows_only
@pytest.mark.parametrize("how", ["ctrl_break", "window"])
def test_p2_16_and_17_serve_logs_at_once_and_cleans_up_when_closed(tmp_path, how):
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    path = write_config(tmp_path, "server", port=port)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    out, work = tmp_path / "out", tmp_path / "work"
    work.mkdir()
    raw["spicelab"].update(run_out_dir=str(out), output_dirs=[])
    raw["benchlog"]["workspace"], raw["virtualplant"]["records_dir"] = str(tmp_path / "bench"), str(tmp_path / "vp")
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    log = tmp_path / "hub.log"

    def wait_for(condition):
        deadline = time.monotonic() + 20
        while not condition():
            assert proc.poll() is None and time.monotonic() < deadline, log.read_text(encoding="utf-8")
            time.sleep(0.05)

    hidden = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=subprocess.SW_HIDE)
    with log.open("wb") as stream:
        proc = subprocess.Popen(
            [sys.executable, "-m", "powerhub", "serve", "--config", str(path)], stdout=stream, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, startupinfo=hidden,
            creationflags=subprocess.CREATE_NEW_CONSOLE if how == "window" else subprocess.CREATE_NEW_PROCESS_GROUP,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "SPICELAB_WORK_ROOT": str(work)})
        try:
            wait_for(lambda: "已启动" in log.read_text(encoding="utf-8"))
            try:
                sl.find_ltspice()
            except FileNotFoundError:
                pass
            else:
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/run", data=json.dumps({"experiment_id": "buck_tran", "mode": "grid"}).encode(),
                    headers={"Host": "spice.localhost"})
                assert urllib.request.urlopen(request, timeout=20).status == 202
                wait_for(lambda: list(work.iterdir()))
            if how == "window":
                subprocess.run([sys.executable, "-c", CLOSE_WINDOW, str(proc.pid)], check=True, timeout=20,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                proc.wait(15)  # Windows sets the exit code itself.
            else:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
                assert proc.wait(15) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    assert "已停止" in log.read_text(encoding="utf-8")
    assert not list(work.iterdir()) and not list(out.glob(".phb-*"))


def test_p2_16_interrupted_upload_is_not_logged_as_an_error(tmp_path, caplog):
    async def scenario():
        async with running(make_config(tmp_path, "bom", "bench")) as (_, client, port):
            for host, path in (("bom.localhost", "/api/check"), ("bench.localhost", "/api/records")):
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(f"POST {path} HTTP/1.1\r\nHost: {host}\r\nContent-Type: multipart/form-data; boundary=X\r\n"
                             "Content-Length: 500000\r\n\r\n--X\r\nContent-Disposition: form-data; name=\"file\"; "
                             "filename=\"a.csv\"\r\n\r\n".encode() + b"a" * 100_000)
                await writer.drain()
                await asyncio.sleep(0.2)
                writer.close()
                await asyncio.sleep(0.4)
            assert (await call(client, "GET", "bom.localhost", "/api/reports"))[0] == 200
    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR], caplog.text
    assert not re.search("Traceback", caplog.text)


def test_p2_18_listing_does_not_resolve_every_report(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, "bom").bomguard
    for n in range(200):
        folder = cfg.reports_dir / f"mock_{n:03}"
        folder.mkdir(parents=True)
        (folder / "report.html").write_text("MOCK")
        (folder / "meta.json").write_text('{"input": "MOCK"}')
    calls = []
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *args, **kwargs: calls.append(self) or resolve(self, *args, **kwargs))
    assert len(bomguard_svc.BOMGuardService(cfg)._list_reports()) == 200
    assert len(calls) < 10


def test_p2_19_check_shows_old_versions_and_leftovers(tmp_path, monkeypatch, capsys):
    temp = tmp_path / "temp"
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.delenv("SPICELAB_WORK_ROOT", raising=False)
    cfg = make_config(tmp_path, "radar", "spice")
    temp.mkdir()
    _print_storage(cfg)
    assert "旧版本" not in (text := capsys.readouterr().out) and "临时目录" not in text
    for root, parts in ((cfg.radarflow.render_out_dir, ["topic"]), (cfg.spicelab.run_out_dir, ["滤波器", "grid"])):
        for _ in range(3):
            with staged_report(root, *parts) as stage:
                (stage / "report.html").write_bytes(b"x" * 2**20)
    left = [temp / "powerhub_upload_mock", temp / "spicelab_mock", cfg.spicelab.run_out_dir / ".phb-mock"]
    for folder in left:
        folder.mkdir()
        (folder / "MOCK.csv").write_text("MOCK")
    _print_storage(cfg)
    text = capsys.readouterr().out
    assert text.count("旧版本 2 个、2.0 MiB") == 2 and text.count("3.0 MiB，") == 2
    assert "临时目录 3 个" in text and all(str(folder) in text for folder in left)
    assert all((folder / "MOCK.csv").is_file() for folder in left)


def test_p2_22_head_matches_get_for_proxied_tools(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bench", "plant")) as (_, client, port):
            for host in ("bench.localhost", "plant.localhost"):
                for path in ("/", "/missing"):
                    status, body, headers = await call(client, "GET", host, path)
                    assert status == (200 if path == "/" else 404) and body
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    writer.write(f"HEAD {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
                    head, _, rest = (await asyncio.wait_for(reader.read(), 10)).partition(b"\r\n\r\n")
                    writer.close()
                    assert head.startswith(f"HTTP/1.1 {status} ".encode()) and not rest, (host, path, head)
                    assert f"Content-Length: {headers['Content-Length']}".encode() in head
    asyncio.run(scenario())


def test_p2_23_check_continues_past_an_unreadable_archive(tmp_path, monkeypatch, capsys):
    cfg = make_config(tmp_path, "radar", "spice")
    locked = cfg.radarflow.render_out_dir
    locked.mkdir()
    assert _cmd_check(cfg) == 0
    capsys.readouterr()
    scandir = os.scandir

    def guarded(path="."):
        if Path(path) == locked.resolve():
            raise PermissionError(13, "MOCK 拒绝访问", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", guarded)
    assert _cmd_check(cfg) == 1
    text = capsys.readouterr().out
    assert re.search(r"RadarFlow +无法读取：MOCK 拒绝访问", text)
    assert re.search(r"SpiceLab +0\.0 MiB", text) and "ingress:" in text
