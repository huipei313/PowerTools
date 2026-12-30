"""用本机 Edge / Chrome 无头模式驱动真实控制台页面；没有浏览器时跳过。"""

import asyncio
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ROOT

from virtualplant.app import App


def find_browser():
    names = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
    roots = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for path in (Path(r) / n for n in names for r in roots if r):
        if path.is_file():
            return str(path)
    return next((p for n in ("chromium", "google-chrome", "msedge") if (p := shutil.which(n))), None)


BROWSER = find_browser()


def test_web_assets_are_offline_and_unbuilt():
    files = [p for p in (ROOT / "web").rglob("*") if p.is_file() and p.name != ".gitkeep"]
    assert files and {p.suffix for p in files} <= {".html", ".css", ".js", ".svg"}
    for path in files:
        text = path.read_text(encoding="utf-8")
        urls = set(re.findall(r"https?://[^\s\"'`<)]+", text))
        assert not {u for u in urls if not u.startswith(("http://127.0.0.1", "http://www.w3.org/"))}, path.name
        for target in re.findall(r"from '([^']+)'", text):
            assert (path.parent / target).is_file(), f"{path.name} -> {target}"


@pytest.mark.skipif(BROWSER is None, reason="未找到 Edge / Chrome")
def test_console_end_to_end(server_config, tmp_path):
    web = tmp_path / "web"
    shutil.copytree(ROOT / "web", web)
    shutil.copy(ROOT / "tests/selftest.js", web / "js/selftest.js")
    index = web / "index.html"
    index.write_text(index.read_text(encoding="utf-8").replace(
        "</head>", '<script type="module" src="js/selftest.js"></script></head>'), encoding="utf-8")

    async def go():
        async with App(server_config(), web_dir=web) as app:
            report = asyncio.get_running_loop().create_future()
            app.rpc.register("test.report", lambda results, problems: report.set_result((results, problems)))
            extra = ["--no-sandbox"] if sys.platform == "linux" and os.environ.get("CI") else []
            browser = subprocess.Popen(
                [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--window-size=1500,950",
                 *extra, f"--user-data-dir={tmp_path / 'profile'}", f"http://127.0.0.1:{app.adapter('web').port}/"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                return await asyncio.wait_for(report, 90)
            finally:
                browser.terminate()
                await asyncio.to_thread(browser.wait, 15)

    results, problems = asyncio.run(go())
    failed = [f"{r['name']}：{r['detail']}" for r in results if not r["ok"]]
    assert not failed and not problems, "\n".join(failed + problems)
    assert len(results) > 30
