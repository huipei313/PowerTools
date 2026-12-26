"""用本机 Chrome / Edge 无头模式在 file:// 下实跑页面与 JS 引擎。"""

import base64
import json
import os
import re
import subprocess
from pathlib import Path

import miniyaml
import pytest
from case_rules import ROOT, validate
from fixtures import BAD_YAML, CASE_FILES, GOOD_YAML, NEGATIVE, dumps, load, negative

WEB = ROOT / "web"
CANDIDATES = [
    os.environ.get("DEBUGER_BROWSER", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
BROWSER = next((c for c in CANDIDATES if c and Path(c).is_file()), None)
pytestmark = pytest.mark.skipif(BROWSER is None, reason="未找到 Chrome / Edge，可用 DEBUGER_BROWSER 指定")


def dump_dom(url, profile):
    command = [
        BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--mute-audio",
        f"--user-data-dir={profile}", "--window-size=1400,1000", "--virtual-time-budget=30000", "--dump-dom", url,
    ]
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=180).stdout


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    work = tmp_path_factory.mktemp("browser")
    payload = {
        "yaml": {**GOOD_YAML, **BAD_YAML, **{p.stem: p.read_text(encoding="utf-8") for p in CASE_FILES}},
        "cases": {**{name: negative(name)[0] for name in NEGATIVE}, **{f"ok{n}": load(n) for n in range(1, 7)}},
        "importText": CASE_FILES[1].read_text(encoding="utf-8").replace("id: case-02", "id: my-case"),
    }
    encoded = base64.b64encode(dumps(payload).encode("utf-8")).decode("ascii")
    driver = (Path(__file__).parent / "browser_checks.js").read_text(encoding="utf-8")
    page = (WEB / "index.html").read_text(encoding="utf-8")
    head = (
        f'<head><base href="{WEB.as_uri()}/"><script>window.pageErrors = [];'
        "addEventListener('error', (e) => pageErrors.push(e.message || 'resource'), true);"
        "addEventListener('unhandledrejection', (e) => pageErrors.push(String(e.reason)));</script>"
    )
    page = page.replace("<head>", head, 1)
    page = page.replace("</body>", f"<script>window.PAYLOAD = '{encoded}';\n{driver}</script></body>")
    path = work / "driver.html"
    path.write_text(page, encoding="utf-8")
    dom = dump_dom(path.as_uri(), work / "profile")
    found = re.search(r'<pre id="report">([A-Za-z0-9+/=]+)</pre>', dom)
    assert found, "页面没有产出报告：" + dom[-800:]
    return json.loads(base64.b64decode(found[1]))


def test_shipped_page_opens_from_disk(tmp_path):
    dom = dump_dom((WEB / "index.html").as_uri(), tmp_path / "profile")
    assert dom.count('class="ticket"') == 6
    assert "教学模拟病例" in dom


def test_no_runtime_errors_and_all_ui_checks_pass(report):
    assert report["errors"] == []
    assert report["failures"] == []
    assert report["passed"] > 150


def test_js_yaml_parser_matches_python(report):
    for name, text in {**GOOD_YAML, **{p.stem: p.read_text(encoding="utf-8") for p in CASE_FILES}}.items():
        assert report["yaml"][name] == {"value": miniyaml.parse(text)}, name
    for name in BAD_YAML:
        assert "error" in report["yaml"][name], name


def test_js_validator_matches_python(report):
    cases = {**{name: negative(name)[0] for name in NEGATIVE}, **{f"ok{n}": load(n) for n in range(1, 7)}}
    for name, case in cases.items():
        assert sorted(report["validation"][name]) == sorted([p, m] for p, m in validate(case)), name
