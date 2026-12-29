"""Drive the real entry page in a headless Chrome / Edge."""

import html
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
import run_demo

from benchlog import server as server_module
from benchlog.plan import load_plan

CANDIDATES = [
    os.environ.get("BENCHLOG_BROWSER", ""),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]
BROWSER = next((c for c in CANDIDATES if c and Path(c).is_file()), None)

DRIVER = """
;(async () => {
  const seen = {};
  try {
    while ($('form').hidden) await new Promise(done => setTimeout(done, 50));
    const fill = values => { for (const [key, value] of Object.entries(values)) $(`field-${key}`).value = value; };
    const item = %s;
    document.querySelector(`input[name="condition"][value="${item.condition}"]`).checked = true;
    fill({dut: item.readings.dut});
    await preview();
    seen.hiddenWithTextOnly = $('preview').hidden;
    fill({...item.readings, Iin: '0', Vpp: ''});
    await preview();
    seen.previewShown = !$('preview').hidden;
    seen.derived = $('derived').textContent;
    fill(item.readings);
    await preview();
    seen.goodDerived = $('derived').textContent;
    await submit(new Event('submit'));
    seen.message = $('message').textContent;
    seen.kept = $('field-dut').value;
    seen.cleared = $('field-Vin').value;
  } catch (error) {
    seen.failure = String(error);
  }
  document.body.append(el('pre', {id: 'seen', textContent: JSON.stringify(seen)}));
})();
"""


@pytest.mark.skipif(BROWSER is None, reason="未找到 Edge / Chrome，可用 BENCHLOG_BROWSER 指定")
def test_entry_page_explains_failed_formulas_and_keeps_session_fields(tmp_path, monkeypatch):
    item = json.loads((run_demo.HERE / "mock_inputs" / "submissions.json").read_text(encoding="utf-8"))["records"][0]
    web = tmp_path / "web"
    shutil.copytree(server_module.WEB_DIR, web)
    with (web / "app.js").open("a", encoding="utf-8") as script:
        script.write(DRIVER % json.dumps(item))
    monkeypatch.setattr(server_module, "WEB_DIR", web)
    plan = load_plan(run_demo.HERE / "test_plan.yaml")
    server = server_module.BenchServer(("127.0.0.1", 0), plan, tmp_path / "ws", quiet=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        dom = subprocess.run(
            [BROWSER, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--no-proxy-server",
             f"--user-data-dir={tmp_path / 'profile'}", "--virtual-time-budget=20000", "--dump-dom",
             f"http://127.0.0.1:{server.server_address[1]}/"],
            capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    finally:
        server.shutdown()
        server.server_close()
    found = re.search(r'<pre id="seen">(.*?)</pre>', dom, re.S)
    assert found, "页面没有产出结果：" + dom[-800:]
    seen = json.loads(html.unescape(found[1]))
    assert "failure" not in seen, seen
    assert seen["hiddenWithTextOnly"] and seen["previewShown"]
    assert "未能计算：除数为 0" in seen["derived"] and "缺少输入：Vpp" in seen["derived"]
    assert "未能计算" not in seen["goodDerived"]
    assert "已归档" in seen["message"]
    assert seen["kept"] == item["readings"]["dut"] and seen["cleared"] == ""
