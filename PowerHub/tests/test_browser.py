"""Drive an isolated Chrome or Edge against the real loopback gateway."""

import asyncio
import base64
import json
import os
import shutil
import sys
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import pytest
from spicelab.experiment import Experiment
from spicelab.logparse import Measurement
from spicelab.runner import Runner, RunResult

from powerhub.services import spicelab_svc as sl
from test_regressions import JOB_STATS, call, make_config, running


BROWSER = next((path for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
                for name in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")
                if os.getenv(key) and (path := Path(os.environ[key]) / name).is_file()), None) or shutil.which("chromium")
pytestmark = pytest.mark.skipif(not BROWSER, reason="Chrome or Edge unavailable")


class Page:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0
        self.errors = []

    async def send(self, method, **params):
        self.seq += 1
        await self.ws.send_json({"id": self.seq, "method": method, "params": params})
        while True:
            msg = await self.ws.receive_json(timeout=15)
            if msg.get("method") == "Runtime.exceptionThrown":
                self.errors.append(msg["params"]["exceptionDetails"]["text"])
            if msg.get("id") == self.seq:
                assert "error" not in msg, msg
                return msg["result"]

    async def js(self, expression):
        reply = await self.send("Runtime.evaluate", expression=expression, returnByValue=True,
                                awaitPromise=True, userGesture=True)
        assert "exceptionDetails" not in reply, reply
        return reply["result"].get("value")

    async def wait(self, condition):
        async with asyncio.timeout(12):
            while not await self.js(f"Boolean({condition})"):
                await asyncio.sleep(0.05)

    async def open(self, url):
        await self.js("window.preNavigation = true")
        await self.send("Page.navigate", url=url)
        await self.wait("!window.preNavigation && document.readyState === 'complete'")
        assert await self.js("location.href") == url


@asynccontextmanager
async def browser(folder):
    profile = folder / "profile"
    extra = ("--no-sandbox",) if sys.platform == "linux" and os.environ.get("CI") else ()
    proc = await asyncio.create_subprocess_exec(
        str(BROWSER), "--headless=new", "--no-first-run", "--disable-extensions", "--disable-background-networking",
        *extra, "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        portfile = profile / "DevToolsActivePort"
        async with asyncio.timeout(20):
            while not (portfile.is_file() and "\n" in portfile.read_text()):
                assert proc.returncode is None
                await asyncio.sleep(0.05)
        port = int(portfile.read_text().splitlines()[0])
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/json/list") as response:
                tab = next(t for t in await response.json() if t["type"] == "page")
            async with session.ws_connect(tab["webSocketDebuggerUrl"]) as ws:
                page = Page(ws)
                await page.send("Runtime.enable")
                try:
                    yield page
                    assert not page.errors
                finally:
                    await ws.send_json({"id": page.seq + 1, "method": "Browser.close"})
        await asyncio.wait_for(proc.wait(), 10)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


# Lists visible text whose contrast is below 4.5:1 (WCAG AA), blending translucent backgrounds.
LOW_CONTRAST = r"""(() => {
  const parse = (c) => { const v = c.match(/[\d.]+/g).map(Number); return [v[0], v[1], v[2], v[3] ?? 1]; };
  const over = (top, base) => [0, 1, 2].map((i) => top[i] * top[3] + base[i] * (1 - top[3])).concat(1);
  const lum = (c) => c.slice(0, 3).map((v) => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const background = (node) => over(parse(getComputedStyle(node).backgroundColor),
    node.parentElement ? background(node.parentElement) : [255, 255, 255, 1]);
  return [...document.querySelectorAll('body *')].filter((node) => node.checkVisibility() && !node.disabled
    && (node.placeholder || [...node.childNodes].some((child) => child.nodeType === 3 && child.data.trim()))).map((node) => {
    const back = background(node), style = getComputedStyle(node, node.placeholder ? '::placeholder' : null);
    const [light, dark] = [lum(over(parse(style.color), back)), lum(back)].sort((a, b) => b - a);
    return [`${node.tagName}.${node.className}`, (light + 0.05) / (dark + 0.05)];
  }).filter(([, ratio]) => ratio < 4.5);
})()"""


def make_boards(path, value):
    lines = []
    def row(kind, key, payload):
        header = {"type": kind}
        if key:
            header.update(id=key, ticket=1)
        lines.append(f"{json.dumps(header)}||{json.dumps(payload)}|")
    for n, title in enumerate(("MOCK-A", "MOCK-B"), 1):
        uid = str(n) * 32
        row("DOCHEAD", None, {"docType": "BOARD", "uuid": uid})
        row("META", "META", {"title": title})
        row("DOCHEAD", None, {"docType": "PCB", "uuid": str(n + 2) * 32})
        row("META", "META", {"board": uid})
        row("COMPONENT", "e1", {"attrs": {"Designator": f"R{n}", "Value": value, "Footprint": "R0805"}})
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mock.epru", "\n".join(lines))


def test_mobile_workbenches_and_portal(tmp_path):
    async def scenario():
        cfg = make_config(tmp_path, "bom", "radar", "spice")
        mock_spice_report(cfg.spicelab)
        async with running(cfg) as (_, client, port), browser(tmp_path) as page:
            await call(client, "POST", "radar.localhost", "/api/demo")
            await page.send("Emulation.setDeviceMetricsOverride", width=375, height=812, deviceScaleFactor=1, mobile=True)
            for host, selector in (("", "#tools .card"), ("spice.", "#reports .card"), ("radar.", "#topics .card")):
                await page.open(f"http://{host}localhost:{port}/")
                await page.wait(f"document.querySelector('{selector}')")
                assert await page.js("document.documentElement.scrollWidth <= innerWidth"), host
                if not host:
                    assert await page.js("document.querySelectorAll('#tools .card').length") == 7
                if host == "spice.":
                    await page.js("document.querySelector('#experiments .btn').click()")
                    await page.wait("document.querySelector('#status-box').textContent.includes('配置有效')")
                    image = await page.send("Page.captureScreenshot", format="png")
                    shot = tmp_path / "mobile.png"
                    shot.write_bytes(base64.b64decode(image["data"]))
    asyncio.run(scenario())


def test_p2_20_text_contrast_in_both_color_schemes(tmp_path):
    cfg = make_config(tmp_path, "bom", "radar", "spice")
    mock_spice_report(cfg.spicelab)

    async def scenario():
        async with running(cfg) as (_, client, port), browser(tmp_path) as page:
            for host in ("bom", "radar"):
                await call(client, "POST", f"{host}.localhost", "/api/demo")
            await page.send("DOM.enable")
            await page.send("CSS.enable")
            for scheme in ("light", "dark"):
                await page.send("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": scheme}])
                for host, ready in (("", "#tools .card"), ("bom.", "#history tbody tr"), ("radar.", "#topics .card"),
                                    ("spice.", "#reports .card")):
                    await page.open(f"http://{host}localhost:{port}/")
                    await page.wait(f"document.querySelector('{ready}')")
                    await page.js("""document.head.append(Object.assign(document.createElement('style'), {textContent: '* { transition: none !important }'}));
                        document.querySelectorAll('[hidden]').forEach((node) => { node.hidden = false; });
                        document.querySelectorAll('details').forEach((node) => { node.open = true; });
                        for (const kind of ['info', 'ok', 'warn', 'err'])
                          document.querySelector('main').append(Object.assign(document.createElement('p'), {className: `notice ${kind}`, textContent: 'MOCK'}))""")
                    assert await page.js(LOW_CONTRAST) == [], (scheme, host)
                    root = (await page.send("DOM.getDocument"))["root"]["nodeId"]
                    button = await page.send("DOM.querySelector", nodeId=root, selector=".btn.primary:not(:disabled)")
                    before = await page.js("getComputedStyle(document.querySelector('.btn.primary:not(:disabled)')).backgroundColor")
                    await page.send("CSS.forcePseudoState", nodeId=button["nodeId"], forcedPseudoClasses=["hover"])
                    assert before != await page.js("getComputedStyle(document.querySelector('.btn.primary:not(:disabled)')).backgroundColor")
                    assert await page.js(LOW_CONTRAST) == [], (scheme, host, "hover")
    asyncio.run(scenario())


def test_p2_21_failures_say_what_to_do(tmp_path):
    board = tmp_path / "board.csv"
    board.write_text("Designator,Value\nR1,1k\n", encoding="utf-8")

    async def scenario():
        async with running(make_config(tmp_path, "bom", "radar", "spice")) as (_, _client, port), browser(tmp_path) as page:
            async def text_of(selector, expected):
                await page.wait(f"document.querySelector('{selector}').textContent.includes('{expected}')")
                return await page.js(f"document.querySelector('{selector}').textContent")

            await page.open(f"http://bom.localhost:{port}/")
            root = (await page.send("DOM.getDocument"))["root"]["nodeId"]
            field = await page.send("DOM.querySelector", nodeId=root, selector="#check-form input[type=file]")
            submit = "document.querySelector('#check-form').requestSubmit()"
            await page.send("DOM.setFileInputFiles", nodeId=field["nodeId"], files=[str(board)])
            await page.js(submit)
            await page.wait("document.querySelector('#result a')")
            later = board.stat().st_mtime + 10
            os.utime(board, (later, later))  # Saved again after it was chosen.
            await page.js(submit)
            assert "重新选择" in await text_of("#result", "board.csv")
            await page.send("DOM.setFileInputFiles", nodeId=field["nodeId"], files=[str(board)])
            await page.js(submit)
            await page.wait("document.querySelector('#result a')")

            bad_gateway = "window.fetch = async () => new Response('<html>MOCK</html>', {status: 502});"
            for host, button, box in (("bom", "#demo-btn", "#result"), ("bom", "#refresh", "#history"),
                                      ("radar", "#demo-btn", "#status-box"), ("radar", "#refresh", "#topics"),
                                      ("spice", "#experiments .btn", "#status-box"), ("spice", "#refresh", "#sync-warning")):
                await page.open(f"http://{host}.localhost:{port}/")
                await page.wait(f"document.querySelector('{button}')")
                await page.js(f"{bad_gateway}document.querySelector('{button}').click()")
                assert "JSON" not in await text_of(box, "HTTP 502"), (host, button)
            await page.js("window.fetch = async () => Response.json({error: 'MOCK 说明'}, {status: 500})")
            await text_of("#sync-warning", "MOCK 说明")
            await page.js("window.fetch = async () => new Response('<html>MOCK login</html>')")
            await text_of("#sync-warning", "登录可能已过期")

            await page.open(f"http://localhost:{port}/")
            await page.wait("document.querySelectorAll('#tools .card').length === 7")
            await page.js("window.fetch = async () => { throw new TypeError('Failed to fetch') }; document.querySelector('#refresh').click()")
            text = await text_of("#error", "无法连接")
            assert "可能已过时" in text and "Failed" not in text
    asyncio.run(scenario())


def test_p2_09_mobile_board_diff_and_bom_filters(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "bom")) as (_, client, port), browser(tmp_path) as page:
            await page.send("Emulation.setDeviceMetricsOverride", width=375, height=812, deviceScaleFactor=1, mobile=True)
            base = f"http://bom.localhost:{port}"
            await page.open(base + "/")
            await page.js("document.querySelector('[data-tab=diff]').click()")
            assert await page.js("document.documentElement.scrollWidth <= innerWidth && !document.querySelector('#diff-form').hidden")
            doc = await page.send("DOM.getDocument")
            for name, value in [("v1", "1k"), ("v2", "2k")]:
                path = tmp_path / f"{name}.epro2"
                make_boards(path, value)
                node = await page.send("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=f"#diff-{name}")
                await page.send("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(path)])
            await page.js("document.querySelector('#diff-form').requestSubmit()")
            await page.wait("document.querySelector('#result').textContent.includes('MOCK-B')")
            await page.js("document.querySelector('#diff-board').value='MOCK-B';document.querySelector('#diff-form').requestSubmit()")
            await page.wait("document.querySelector('#result a')")
            await page.open(await page.js("document.querySelector('#result a').href"))
            assert await page.js("document.body.innerText.includes('MOCK-B') && !document.body.innerText.includes('MOCK-A')")
            _, demo, _ = await call(client, "POST", "bom.localhost", "/api/demo")
            await page.open(base + demo["reports"][0]["report_url"])
            assert await page.js("window.origin === 'null' && document.querySelectorAll('#rows tr').length > 0")
            await page.js("const field=document.querySelector('#search'); field.value='NO-MATCH-MOCK';field.dispatchEvent(new Event('input'))")
            assert await page.js("!document.querySelector('#empty').hidden")
            await page.js("document.querySelector('#reset').click();document.querySelector('.tile').click()")
            assert await page.js("document.querySelector('.tile').getAttribute('aria-pressed')==='false' && document.querySelector('#rows tr:not([hidden])') !== null")
    asyncio.run(scenario())


def test_p2_10_history_tells_when_older_reports_are_not_listed(tmp_path):
    cfg = make_config(tmp_path, "bom")
    def add_reports(numbers):
        for n in numbers:
            folder = cfg.bomguard.reports_dir / f"mock_{n:03}"
            folder.mkdir(parents=True)
            (folder / "report.html").write_text("MOCK")
            (folder / "meta.json").write_text(json.dumps({"input": "MOCK", "created_at": f"2026-01-01T00:{n // 60:02}:{n % 60:02}"}))
    async def scenario():
        async with running(cfg) as (_, _client, port), browser(tmp_path) as page:
            add_reports(range(100))
            await page.open(f"http://bom.localhost:{port}/")
            await page.wait("document.querySelectorAll('#history tbody tr').length === 100")
            assert not await page.js("document.querySelector('#history').textContent.includes('仅显示')")
            add_reports([100])
            await page.js("document.querySelector('#refresh').click()")
            await page.wait("document.querySelector('#history').textContent.includes('共 101 份报告，仅显示最近 100 份')")
    asyncio.run(scenario())


def test_radar_follow_flag_persists_and_other_scripts_are_blocked(tmp_path):
    async def scenario():
        async with running(make_config(tmp_path, "radar")) as (_, client, port), browser(tmp_path) as page:
            base = f"http://radar.localhost:{port}"
            await page.open(base + "/")
            await page.js("document.querySelector('#demo-btn').click()")
            await page.wait("document.querySelectorAll('#topics article').length === 2")
            _, data, _ = await call(client, "GET", "radar.localhost", "/api/topics")
            url = next(t["view_url"] for t in data["topics"] if t["mode"] == "daily_radar")
            await page.open(base + url)
            box = "document.querySelector('input[aria-label^=已跟进]')"
            await page.wait(box)
            await page.js(box + ".click()")
            await page.open(base + url)
            assert await page.js(box + ".checked")
            other = tmp_path / "rf/other"
            other.mkdir()
            (other / "dashboard.html").write_text("<title>MOCK</title><script>document.title='changed'</script>")
            await page.open(base + "/view/0/other/dashboard.html")
            assert await page.js("document.title") == "MOCK"
    asyncio.run(scenario())


def mock_spice_report(cfg):
    config, netlist = sl.load_experiment(cfg.experiments_dir / "filter_ac/experiment.yaml")
    runner = Runner(netlist, type("MockExecutor", (), {"source": "MOCK 演示"})())
    def samples(points, _progress):
        return [RunResult("ok", {"f3db": Measurement(1000), "peak": Measurement(1), "stop": Measurement(0.001)})
                for _ in points]
    runner.run = samples
    experiment = Experiment(config, runner, quiet=True)
    result = sl.RUNNERS["grid"](experiment)
    sl.write_report(cfg.run_out_dir / "sample/grid", sl.build_payload(experiment, "grid", result))


def test_spice_sandbox_sort_and_csv_download(tmp_path):
    cfg = make_config(tmp_path, "spice")
    mock_spice_report(cfg.spicelab)
    async def scenario():
        async with running(cfg) as (_, client, port), browser(tmp_path) as page:
            _, data, _ = await call(client, "GET", "spice.localhost", "/api/reports")
            item = data["reports"][0]
            assert item["pass_count"] == item["total"] == 143
            await page.send("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(tmp_path))
            await page.open(f"http://spice.localhost:{port}" + item["view_url"])
            await page.wait("document.querySelector('.tablebar button')")
            assert await page.js("window.origin==='null' && document.body.innerText.includes('MOCK')")
            await page.js("document.querySelector('thead button').click()")
            assert await page.js("document.querySelector('th[aria-sort=ascending]')!==null")
            await page.js("document.querySelector('.tablebar button').click()")
            async with asyncio.timeout(10):
                while not list(tmp_path.glob("*.csv")):
                    await asyncio.sleep(0.05)
            csv = next(tmp_path.glob("*.csv")).read_text(encoding="utf-8-sig")
            assert "数据来源" in csv and "MOCK" in csv
    asyncio.run(scenario())


def test_p2_08_poll_recovers_from_first_failure_and_visibility(tmp_path, monkeypatch):
    monkeypatch.setattr(sl.SpiceLabService, "_ltspice_name", lambda self: "MOCK")
    monkeypatch.setattr(sl, "_run_job_sync", lambda *args: JOB_STATS)
    async def scenario():
        async with running(make_config(tmp_path, "spice")) as (hub, _, port), browser(tmp_path) as page:
            await page.open(f"http://spice.localhost:{port}/")
            await page.wait("document.querySelector('#experiments .primary') && !refreshing")
            await page.js('''window.calls = {jobs:0,run:0};const realFetch=window.fetch;
                window.fetch=(url,...rest)=>{
                  if(url==='/api/run') calls.run++;
                  if(url==='/api/jobs' && ++calls.jobs===1) return Promise.reject(new TypeError('MOCK offline'));
                  return realFetch(url,...rest);
                };
                const run=document.querySelector('#experiments .primary');run.click();run.click();run.click()''')
            await page.wait("!document.querySelector('#sync-warning').hidden")
            assert await page.js("calls.run === 1 && document.querySelector('#status-box').textContent.includes('已入队')")
            assert len(hub.spicelab._jobs) == 1
            await page.wait("calls.jobs >= 2 && document.querySelector('#sync-warning').hidden && document.querySelector('#jobs').textContent.includes('已完成')")
            await page.js("calls.jobs=0;document.querySelector('#refresh').click()")
            await page.wait("!document.querySelector('#sync-warning').hidden")
            await page.js("Object.defineProperty(document,'hidden',{value:true,configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
            await asyncio.sleep(2.2)
            assert await page.js("calls.jobs") == 1
            await page.js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
            await page.wait("calls.jobs >= 2 && document.querySelector('#sync-warning').hidden")
    asyncio.run(scenario())
