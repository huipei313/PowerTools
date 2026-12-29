"""界面端到端测试：打开真实 index.html（file://），注入操作脚本；另测每帧耗时。"""
import html
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from jsrunner import WEB, extract, run_page  # noqa: E402


# headless 虚拟时钟会跑在真实渲染帧之前，因此测试中接管 requestAnimationFrame。
RAF_TIMER = "window.requestAnimationFrame=(f)=>setTimeout(()=>f(performance.now()),4);"
RAF_QUEUE = "window.__q=[];window.requestAnimationFrame=(f)=>__q.push(f);"


def page(script_tag: str, raf: str = RAF_TIMER, setup: str = "") -> str:
    text = (WEB / "index.html").read_text(encoding="utf-8")
    guard = "<script>" + setup + raf + "window.__err=[];addEventListener('error',e=>__err.push(e.message));addEventListener('unhandledrejection',e=>__err.push(String(e.reason)));</script>"
    text = text.replace("<head>", f'<head><base href="{WEB.as_uri()}/">{guard}', 1)
    return text.replace("</body>", f'<pre id="lp-out" hidden></pre>{script_tag}</body>', 1).replace('<pre id="lp-out" hidden>', '<pre id="lp-out">')


class Interface(unittest.TestCase):
    def test_user_flows(self):
        driver = (ROOT / "tests" / "ui_driver.js").as_uri()
        log = extract(run_page(page(f'<script src="{driver}"></script>'), virtual_ms=60000))
        self.assertGreater(len(log), 50)
        for item in log:
            with self.subTest(item["name"]):
                self.assertTrue(item["ok"], item["info"])

    def test_corrupted_local_storage(self):
        """损坏的本地数据不得影响启动、闯关或有效的自定义方案。"""
        script = """<script>(async () => {
  const wait = () => new Promise((r) => setTimeout(r, 150)), $ = (id) => document.getElementById(id);
  await wait(); const out = { analysis: !!LP.ui.loopView.analysis(), custom: [...$('preset').options].filter((o) => o.value.startsWith('c:')).map((o) => o.text) };
  document.querySelector('[data-tab=challenge]').click(); await wait(); $('seed').value = '9'.repeat(400); $('ch-new').click(); await wait();
  out.status = $('ch-status').textContent; out.stats = $('stats').textContent; out.err = window.__err; $('lp-out').textContent = JSON.stringify(out);
})();</script>"""
        for presets, stats in (("[null, 1, {}]", "{}"), ("{}", "null"), ('[null, {"name": "x"}]', '{"played": "a", "levels": {"easy": null}}'), ("oops", "[")):
            setup = f"localStorage.setItem('loopplay.presets.v1',{presets!r});localStorage.setItem('loopplay.stats.v1',{stats!r});"
            r = extract(run_page(page(script, setup=setup), virtual_ms=5000))
            with self.subTest(presets=presets, stats=stats):
                self.assertEqual(r["err"], [])
                self.assertTrue(r["analysis"])
                self.assertEqual(r["custom"], ["x"] if "name" in presets else [])
                self.assertIn("生成 1 关", r["stats"])
                self.assertNotIn("NaN", r["status"] + r["stats"])

    def test_responsive_layout(self):
        """在真实宽度的 iframe 中检查越界与窄屏吸顶（headless 窗口本身最窄约 500px，不能直接缩窗口）。"""
        probe = """<script>(async () => {
  const wait = (ms) => new Promise((r) => setTimeout(r, ms)), out = { over: [] }, q = (s) => document.querySelector(s);
  await wait(200);
  for (const tab of ['bench', 'challenge', 'audio']) {
    q('[data-tab=' + tab + ']').click();
    if (tab === 'challenge') { q('#seed').value = '3'; q('#ch-new').click(); q('#ch-submit').click(); }
    await wait(150);
    for (const e of document.querySelectorAll('body *')) { const r = e.getBoundingClientRect(); if (r.width && (r.right > innerWidth + 0.5 || r.left < -0.5)) out.over.push(tab + ' ' + (e.id || e.className || e.tagName)); }
  }
  q('[data-tab=bench]').click(); await wait(100);
  const s = q('[data-slider=L]'); scrollTo(0, s.getBoundingClientRect().top + scrollY - 400); await wait(100);
  const b = q('#loop-view .bode').getBoundingClientRect(), r = s.getBoundingClientRect();
  out.both = b.top >= -0.5 && b.bottom <= r.top && r.bottom <= innerHeight; out.width = innerWidth;
  parent.postMessage(out, '*');
})();</script>"""
        for width in (320, 375, 768, 1000, 1200):
            doc = html.escape(page(probe), quote=True)
            host = (f'<!doctype html><meta charset="utf-8"><pre id="lp-out"></pre><iframe style="border:0;width:{width}px;height:800px" srcdoc="{doc}"></iframe>'
                    '<script>addEventListener("message",e=>{document.getElementById("lp-out").textContent=JSON.stringify(e.data)})</script>')
            r = extract(run_page(host, virtual_ms=5000, size="1400,1000"))
            with self.subTest(width):
                self.assertEqual(r["width"], width)
                self.assertEqual(r["over"], [])
                if width <= 1000:
                    self.assertTrue(r["both"], "拖动滑块时应能同时看到 Bode 图")

    def test_frame_budget(self):
        """同步测量“重算 + 四图重绘”耗时；不使用虚拟时钟。"""
        script = """<script>(() => {
  const out = {}; let updates = 0;
  LP.ui.loopView.onUpdate(() => updates++);
  const flush = () => { const l = window.__q; window.__q = []; l.forEach((f) => f()); };
  for (const o of document.getElementById('preset').options) {
    const s = document.getElementById('preset'); s.value = o.value; s.dispatchEvent(new Event('change')); flush();
    const el = document.querySelector('#comp-fields input[type=range]'), t = [], u0 = updates;
    for (let i = 0; i < 80; i++) { el.value = 400 + i * 2; const t0 = performance.now(); el.dispatchEvent(new Event('input')); flush(); document.getElementById('cv-bode').getContext('2d').getImageData(0, 0, 1, 1); t.push(performance.now() - t0); }
    t.sort((a, b) => a - b); out[o.value] = [t[40], t[75], updates - u0];
  }
  document.getElementById('lp-out').textContent = JSON.stringify(out);
})();</script>"""
        r = extract(run_page(page(script, RAF_QUEUE)))
        print("\n每帧耗时 ms（中位 / P95）：", {k: [round(v, 1) for v in x] for k, x in r.items()})
        for k, (median, p95, updates) in r.items():
            with self.subTest(k):
                self.assertEqual(updates, 80)
                self.assertLess(median, 16.7)


if __name__ == "__main__":
    unittest.main()
