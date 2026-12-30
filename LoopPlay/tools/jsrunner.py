"""用本机 Chrome/Edge 的 headless 模式在 file:// 下执行 LoopPlay 的真实 JS，并把 JSON 结果取回 Python。

临时文件与浏览器配置目录都放在项目内的 .tmp/，运行结束即删除。
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
TMP = ROOT / ".tmp"
ENGINE = [
    "js/engine/math.js", "js/engine/topologies.js", "js/engine/compensator.js", "js/engine/loop.js",
    "js/engine/audio.js", "js/engine/challenge.js", "js/config/schema.js", "js/config/levels.js",
    "js/config/presets-data.js",
]


def find_browser() -> str:
    override = os.environ.get("LOOPPLAY_BROWSER")
    if override:
        return override
    for base in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        for rel in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
            p = Path(os.environ.get(base, "")) / rel
            if p.is_file():
                return str(p)
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError("未找到 Chrome/Edge，可用环境变量 LOOPPLAY_BROWSER 指定浏览器路径")


def run_page(page_html: str, *, virtual_ms: int | None = None, timeout: int = 180,
             screenshot: Path | None = None, size: str = "1600,1000") -> str:
    """把 HTML 写入临时目录并用 headless 浏览器打开，返回最终 DOM。"""
    TMP.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="run-", dir=TMP))
    try:
        page = work / "page.html"
        page.write_text(page_html, encoding="utf-8")
        args = [find_browser(), "--headless=new", "--disable-gpu", "--no-first-run", "--mute-audio",
                "--disable-extensions", "--autoplay-policy=no-user-gesture-required",
                f"--window-size={size}", f"--user-data-dir={work / 'profile'}"]
        if sys.platform == "linux" and os.environ.get("CI"):
            args.append("--no-sandbox")
        if virtual_ms:
            args.append(f"--virtual-time-budget={virtual_ms}")
        args += [f"--screenshot={screenshot}"] if screenshot else ["--dump-dom"]
        env = dict(os.environ, TEMP=str(work), TMP=str(work))
        res = subprocess.run(args + [page.as_uri()], capture_output=True, timeout=timeout, env=env)
        return res.stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            TMP.rmdir()
        except OSError:
            pass


def extract(dom: str) -> object:
    m = re.search(r'<pre id="lp-out">(.*?)</pre>', dom, re.S)
    if not m or not m.group(1).strip():
        raise RuntimeError("页面没有输出结果，DOM 片段：" + dom[-1500:])
    data = json.loads(html.unescape(m.group(1)))
    if isinstance(data, dict) and "__error" in data:
        raise RuntimeError("JS 异常：" + data["__error"])
    return data


def run_js(body: str, payload: object = None, **kw) -> object:
    """在加载全部引擎脚本后执行函数体 body（可用变量 LP、input），返回其 return 值。"""
    scripts = "\n".join(f'<script src="{(WEB / s).as_uri()}"></script>' for s in ENGINE)
    data = json.dumps(payload).replace("</", "<\\/")
    page = f"""<!doctype html><meta charset="utf-8"><pre id="lp-out"></pre>
<script>window.__err=[];window.onerror=(m,s,l)=>window.__err.push(m+' @'+s+':'+l);</script>
{scripts}
<script>
(() => {{
  let out;
  try {{
    if (window.__err.length) throw new Error(window.__err.join('; '));
    const input = {data};
    out = (function () {{ {body}
    }})();
  }} catch (e) {{ out = {{ __error: String(e && e.stack || e) }}; }}
  document.getElementById('lp-out').textContent = JSON.stringify(out);
}})();
</script>"""
    return extract(run_page(page, **kw))


if __name__ == "__main__":
    result = run_js(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.reconfigure(errors="replace")
    print(json.dumps(result, ensure_ascii=False, indent=1))
