"""界面端到端测试：打开真实 index.html（file://），注入操作脚本；另测每帧耗时。"""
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


def page(script_tag: str, raf: str = RAF_TIMER) -> str:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    guard = "<script>" + raf + "window.__err=[];addEventListener('error',e=>__err.push(e.message));addEventListener('unhandledrejection',e=>__err.push(String(e.reason)));</script>"
    html = html.replace("<head>", f'<head><base href="{WEB.as_uri()}/">{guard}', 1)
    return html.replace("</body>", f'<pre id="lp-out" hidden></pre>{script_tag}</body>', 1).replace('<pre id="lp-out" hidden>', '<pre id="lp-out">')


class Interface(unittest.TestCase):
    def test_user_flows(self):
        driver = (ROOT / "tests" / "ui_driver.js").as_uri()
        log = extract(run_page(page(f'<script src="{driver}"></script>'), virtual_ms=60000))
        self.assertGreater(len(log), 50)
        for item in log:
            with self.subTest(item["name"]):
                self.assertTrue(item["ok"], item["info"])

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
