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
from cdp import Browser
from fixtures import BAD_YAML, CASE_FILES, GOOD_YAML, NEGATIVE, dumps, load, negative

WEB = ROOT / "web"
FRACTIONAL = {**load(1), "scoring": {"cause": 40.1, "fix": 20.2, "evidence": 24.9, "efficiency": 14.8}}
CONFORMANCE = {
    # JSON 无法表示无穷大，超大整数在 JS 侧会变成无穷大，这两项只在 Python 侧测试
    **{name: negative(name)[0] for name in NEGATIVE if name not in ("infinite_number", "huge_integer")},
    **{f"ok{n}": load(n) for n in range(1, 7)},
    "fractional_weights": FRACTIONAL,
}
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
        BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--mute-audio",
        f"--user-data-dir={profile}", "--window-size=1400,1000", "--virtual-time-budget=30000", "--dump-dom", url,
    ]
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=180).stdout


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    work = tmp_path_factory.mktemp("browser")
    payload = {
        "yaml": {**GOOD_YAML, **BAD_YAML, **{p.stem: p.read_text(encoding="utf-8") for p in CASE_FILES}},
        "cases": CONFORMANCE,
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
    for name, text in BAD_YAML.items():
        with pytest.raises(miniyaml.YamlError) as error:
            miniyaml.parse(text)
        assert report["yaml"][name] == {"error": str(error.value)}, name


def test_js_validator_matches_python(report):
    for name, case in CONFORMANCE.items():
        assert sorted(report["validation"][name]) == sorted([p, m] for p, m in validate(case)), name
    assert report["validation"]["fractional_weights"] == []


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    with Browser(BROWSER, tmp_path_factory.mktemp("cdp") / "profile") as browser:
        yield browser


@pytest.fixture
def home(page):
    page.open((WEB / "index.html").as_uri())
    page.js("localStorage.clear()")
    page.open((WEB / "index.html").as_uri())
    return page


def report_lines(page):
    page.wait("document.querySelectorAll('.import-report li').length > 0")
    return page.js("[...document.querySelectorAll('.import-report li')].map((li) => li.textContent)")


def test_drop_real_files_from_disk(home, tmp_path):
    good = tmp_path / "relay.yaml"
    good.write_text((Path(__file__).parent / "relay_case.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    broken = tmp_path / "broken.yaml"
    broken.write_text("a: [1", encoding="utf-8")
    second = tmp_path / "second.json"
    second.write_text(dumps({**load(2), "id": "constructor"}), encoding="utf-8")
    home.drop(".drop", [good, broken, second])
    lines = report_lines(home)
    assert "已导入" in lines[0] and "无法解析" in lines[1] and "已导入" in lines[2]
    assert home.js("document.querySelectorAll('.ticket').length") == 8
    assert home.js("document.querySelector('[data-case=constructor] .ticket-status').textContent") == "未开始"
    assert home.js("document.querySelector('.drop').classList.contains('over')") is False


def test_drop_folder_is_reported(home, tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    home.drop(".drop", [folder])
    assert "无法读取" in report_lines(home)[0]
    assert home.errors == []


def test_drop_outside_zone_keeps_the_game(home):
    home.js("document.querySelector('[data-case=case-01]').click()")
    home.js("addEventListener('drop', (event) => (window.dropBlocked = event.defaultPrevented))")
    home.drop(".symptom", [CASE_FILES[1]])
    assert home.js("window.dropBlocked") is True
    assert home.js("location.pathname.endsWith('/index.html') && document.querySelector('#rack') !== null")


def test_imported_case_with_other_instruments_and_hazards(home):
    home.drop(".drop", [Path(__file__).parent / "relay_case.yaml"])
    report_lines(home)
    home.js("document.querySelector('[data-case=relay]').click()")
    disabled = "[...document.querySelectorAll('.tabs button')].filter((b) => b.disabled).map((b) => b.dataset.instrument)"
    assert home.js(disabled) == ["scope", "thermal"]
    home.js("document.querySelector('[data-instrument=psu]').click()")
    home.js("document.querySelector('#rack [data-value=\"3\"]').click(); document.querySelector('#measure').click()")
    assert home.js("document.querySelector('#hazard-title').textContent") == "线圈冒烟"
    assert home.js("document.querySelector('#steps').textContent").startswith("剩余 2 / 4")


def test_keyboard_only_measurement_keeps_focus(home):
    home.js("document.querySelector('[data-case=case-02]').click()")
    for node in ("INP", "INN"):
        home.js(f"document.querySelector('[data-node={node}]').focus()")
        home.key("Enter")
    home.js("document.querySelector('#measure').focus()")
    home.key("Enter")
    assert home.js("document.querySelector('.lcd .big').textContent") == "0.60 V"
    assert home.js("document.activeElement.id") == "measure"
    home.js("document.querySelector('[data-value=ohm]').focus()")
    home.key("Enter")
    assert home.js("document.activeElement.dataset.value") == "ohm"


def test_progress_survives_reload_and_corrupt_storage_recovers(home):
    url = (WEB / "index.html").as_uri()
    home.js(
        "document.querySelector('[data-case=case-01]').click();"
        "document.querySelector('[value=out-short]').click(); document.querySelector('[value=lower-rcs]').click();"
        "document.querySelector('#submit-diagnosis').click()"
    )
    home.open(url)
    assert "待订正" in home.js("document.querySelector('#wrongbook').textContent")
    home.js("localStorage.setItem('debuger.progress.v1', '{broken')")
    home.open(url)
    assert home.js("document.querySelectorAll('.ticket').length") == 6
    assert home.js("DebugER.Store.persistent") is True
    assert "禁用了本地存储" not in home.js("document.body.innerText")


def connect(page, tip, ref):
    for key, node in (("tip", tip), ("ref", ref)):
        page.js(
            f"(() => {{ const el = document.querySelector('[data-probe={key}]'); el.value = '{node}';"
            "el.dispatchEvent(new Event('change')); })()"
        )


def press(page, selector):
    page.js(f"document.querySelector({json.dumps(selector)}).click()")


def test_diff_probe_never_draws_a_switching_node_as_a_flat_line(home):
    press(home, "[data-case=case-04]")
    press(home, "[data-instrument=scope]")
    press(home, "#rack [data-value=diff]")
    connect(home, "V12", "SW")
    press(home, "#measure")
    assert home.js("document.querySelector('.screen')") is None
    assert "没有提供这两点之间的波形" in home.js("document.querySelector('#rack .message').textContent")
    assert home.js("document.querySelector('#steps').textContent").startswith("剩余 9 / 9")
    connect(home, "V12", "GND")
    press(home, "#measure")
    assert "平均 12 V" in home.js("document.querySelector('.readouts').innerText")


def test_reading_disappears_when_the_probes_move(home):
    lcd = "document.querySelector('.lcd .big').textContent"
    press(home, "[data-case=case-04]")
    for node in ("V12", "GND"):
        home.js(f"document.querySelector('[data-node={node}]').dispatchEvent(new MouseEvent('click'))")
    press(home, "#measure")
    assert home.js(lcd) == "12.00 V"
    home.js("document.querySelector('[data-node=VBUS]').dispatchEvent(new MouseEvent('click'))")
    assert home.js(lcd) == "----"
    connect(home, "V12", "GND")
    assert home.js(lcd) == "12.00 V"
    press(home, "[data-instrument=scope]")
    connect(home, "VBUS", "GND")
    press(home, "[data-instrument=dmm]")
    assert home.js(lcd) == "----"


def test_ac_coupling_removes_the_dc_level(home):
    press(home, "[data-case=case-04]")
    press(home, "[data-instrument=scope]")
    connect(home, "VOUT", "GND")
    press(home, "#measure")
    average = "document.querySelector('.readouts').innerText.match(/平均 (.+)/)[1]"
    assert home.js(average) == "24 V"
    press(home, "#rack [data-value=AC]")
    assert home.js(average) == "0 V"


def test_two_tabs_do_not_overwrite_each_other(home):
    saved = home.js(
        "(() => { const [first, second] = DebugER.BUILTIN_CASES; const S = DebugER.Store;"
        "const result = (c) => ({ score: 90, grade: 'S', passed: true, flawless: true, cause: c.options.causes[0].id });"
        "S.record(first, result(first)); const key = Object.keys(localStorage)[0];"
        "const other = JSON.parse(localStorage.getItem(key)); other.cases[second.id] = other.cases[first.id];"
        "localStorage.setItem(key, JSON.stringify(other)); S.record(first, result(first)); S.muted = true;"
        "return Object.keys(JSON.parse(localStorage.getItem(key)).cases); })()"
    )
    assert sorted(saved) == ["case-01", "case-02"]


ENTRY = {"title": "T", "grade": "C", "attempts": 1, "best": 40, "passed": False}
WRONG = {"picked": "p", "count": 1, "date": "2026-01-01", "fixed": False, "causeOk": False}


def damaged(**wrong):
    return dumps({"case-01": {**ENTRY, "wrong": {k: v for k, v in {**WRONG, **wrong}.items() if v is not None}}})


@pytest.mark.parametrize("cases", [
    '{"case-01": null}', "[]", '{"case-01": {"wrong": 5, "passed": true}}',
    damaged(date=None), damaged(fixed=None), damaged(date=5), damaged(fixed="no"),
    dumps({"case-01": {**ENTRY, "passed": "yes", "wrong": None}}),
])
def test_damaged_progress_entries_are_ignored(home, cases):
    home.js(
        "DebugER.Store.muted = false;"
        f"localStorage.setItem(Object.keys(localStorage)[0], JSON.stringify({{cases: {cases}}}))"
    )
    home.open((WEB / "index.html").as_uri())
    assert home.js("document.querySelectorAll('.ticket').length") == 6
    assert home.js("document.querySelector('.ticket-status').textContent") == "未开始"
    assert "undefined" not in home.js("document.body.innerText")
    assert home.js("DebugER.Store.wrongbook().length") == 0


def test_undamaged_progress_entry_is_kept(home):
    home.js("DebugER.Store.muted = false;"
            f"localStorage.setItem(Object.keys(localStorage)[0], JSON.stringify({{cases: {damaged()}}}))")
    home.open((WEB / "index.html").as_uri())
    assert "2026-01-01 选择了：p" in home.js("document.querySelector('#wrongbook').textContent")


@pytest.mark.parametrize("stub", [
    "class { constructor() { throw new DOMException('x', 'NotAllowedError'); } }",
    "class { state = 'suspended'; resume() { return Promise.reject(new Error('x')); } createOscillator() { throw new Error('x'); } }",
])
def test_audio_failure_does_not_break_a_measurement(home, stub):
    home.js(f"window.AudioContext = {stub}")
    press(home, "[data-case=case-01]")
    press(home, "#rack [data-value=cont]")
    connect(home, "HV", "DRAIN")
    press(home, "#measure")
    assert "导通" in home.js("document.querySelector('.lcd').innerText")
    assert home.js("document.querySelector('#steps').textContent").startswith("剩余 8 / 9")
    press(home, "[data-instrument=scope]")
    press(home, "#rack [data-value=long_clip]")
    connect(home, "DRAIN", "HGND")
    press(home, "#measure")
    assert home.js("document.querySelector('#hazard-dialog').open") is True
    home.js("new Promise((resolve) => setTimeout(resolve, 50))")
    assert home.errors == []


def test_suspended_audio_is_resumed(home):
    home.js(
        "window.resumed = 0; window.AudioContext = class { state = 'suspended'; currentTime = 0;"
        "resume() { window.resumed++; return Promise.resolve(); } createOscillator() { throw new Error('x'); } }"
    )
    press(home, "[data-case=case-01]")
    press(home, "#rack [data-value=cont]")
    connect(home, "HV", "DRAIN")
    press(home, "#measure")
    assert home.js("window.resumed") == 1


def test_oversized_and_hopeless_files_are_reported_briefly(home, tmp_path):
    huge = tmp_path / "huge.yaml"
    huge.write_text("a: [" + "1, 2, 3, 4,\n  " * 100_000, encoding="utf-8")
    messy = tmp_path / "messy.json"
    messy.write_text(dumps({f"field{i}": i for i in range(500)}), encoding="utf-8")
    home.drop(".drop", [huge, messy, CASE_FILES[0]])
    lines = report_lines(home)
    assert "超过 512 KB" in lines[0]
    assert len(lines) == 1 + 20 + 1 + 1 and "个问题未列出" in lines[-2]
    assert "已替换" in lines[-1]


def test_inherited_property_names_work_as_ids(home, tmp_path):
    case = load(2)
    case["instruments"]["dmm"]["dcv"][0]["jitter"] = {"INN": 0.2}
    text = dumps({**case, "id": "toString"})
    wrong = next(o["id"] for o in case["options"]["causes"] if o["id"] != case["answer"]["cause"])
    for old, new in (("INP", "constructor"), ("INN", "valueOf"), (wrong, "hasOwnProperty")):
        text = text.replace(f'"{old}"', f'"{new}"')
    assert validate(json.loads(text)) == []
    path = tmp_path / "names.json"
    path.write_text(text, encoding="utf-8")
    home.drop(".drop", [path])
    assert "已导入" in report_lines(home)[0]
    press(home, "[data-case=toString]")
    connect(home, "constructor", "valueOf")
    press(home, "#measure")
    assert home.js("document.querySelector('.lcd .big').textContent") == "0.60 V"
    assert "±0.2 V" in home.js("document.querySelector('.lcd').innerText")
    press(home, "[value=hasOwnProperty]")
    press(home, "[name=fix]")
    press(home, "#submit-diagnosis")
    assert "undefined" not in home.js("document.querySelector('#diagnosis').innerText")
    press(home, "#home-button")
    assert "待订正" in home.js("document.querySelector('#wrongbook').textContent")


def test_phone_width_never_scrolls_sideways(home):
    overflow = "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    home.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
    try:
        assert home.js(overflow) <= 0
        for number in range(1, 7):
            press(home, "#home-button")
            press(home, f"[data-case=case-0{number}]")
            for instrument in ("dmm", "scope", "psu", "thermal"):
                press(home, f"[data-instrument={instrument}]")
                assert home.js(overflow) <= 0, (number, instrument)
            press(home, "#measure")
            press(home, "[name=cause]")
            press(home, "[name=fix]")
            press(home, "#submit-diagnosis")
            assert home.js(overflow) <= 0, (number, "review")
    finally:
        home.send("Emulation.clearDeviceMetricsOverride")


def test_demo_steps_in_readme_hold(home):
    press(home, "[data-case=case-04]")
    press(home, "[data-instrument=scope]")
    connect(home, "SW", "GND")
    peaks = []
    for probe in ("long_clip", "spring"):
        press(home, f"#rack [data-value={probe}]")
        press(home, "#measure")
        peaks.append(float(home.js("document.querySelector('.readouts').innerText.match(/最大 ([0-9.]+) V/)[1]")))
    assert peaks == pytest.approx([59, 56], abs=0.6)
    assert peaks[0] - peaks[1] > 2
    press(home, "#home-button")
    press(home, "[data-case=case-01]")
    press(home, "[data-instrument=scope]")
    connect(home, "VOUT", "HGND")
    press(home, "#measure")
    assert home.js("document.querySelector('#hazard-kind').textContent") == "跳闸保护"


def test_exported_record_is_complete_and_marked_synthetic(home):
    home.js(
        "URL.createObjectURL = (blob) => { window.saved = blob; return 'blob:x'; };"
        "HTMLAnchorElement.prototype.click = function () { window.savedName = this.download; }"
    )
    press(home, "[data-case=case-02]")
    connect(home, "INP", "INN")
    press(home, "#measure")
    press(home, "[data-instrument=scope]")
    connect(home, "INP", "GND")
    press(home, "#measure")
    assert home.js("document.querySelector('#save-record')") is None
    press(home, "[name=cause]")
    press(home, "[name=fix]")
    press(home, "#submit-diagnosis")
    press(home, "#save-record")
    text = home.js("window.saved.text()")
    case = load(2)
    assert home.js("window.savedName") == "case-02-诊断记录.md"
    assert "非硬件实测" in text.split("\n## ")[0]
    assert "1. 万用表 直流电压：" in text and "0.60 V" in text and "用去 2 / " in text
    assert "2. 示波器 " in text and "最大 " in text and "查看波形" not in text
    assert next(o["text"] for o in case["options"]["causes"] if o["id"] == case["answer"]["cause"]) in text
    for expected in [*case["answer"]["lessons"], *(e["why"] for e in case["answer"]["evidence"])]:
        assert expected in text
    assert "undefined" not in text and "NaN" not in text


def test_wrongbook_uses_the_local_date(home):
    home.send("Emulation.setTimezoneOverride", timezoneId="Asia/Shanghai")
    try:
        date = home.js(
            "(() => { const Real = Date; window.Date = class extends Real {"
            "constructor(...a) { super(...(a.length ? a : ['2026-12-26T17:30:00Z'])); } };"
            "const c = DebugER.BUILTIN_CASES[0];"
            "DebugER.Store.record(c, { score: 0, grade: 'D', cause: c.options.causes[0].id, flawless: false });"
            "window.Date = Real; return DebugER.Store.wrongbook()[0].date; })()"
        )
    finally:
        home.send("Emulation.setTimezoneOverride", timezoneId="")
    assert date == "2026-12-27"
