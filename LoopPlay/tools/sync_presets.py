"""把 presets/*.json 同步为 web/js/config/presets-data.js。

file:// 页面无法 fetch 本地 JSON，因此以内嵌脚本形式提供；JSON 始终是唯一数据源。
用法：python tools/sync_presets.py [--check]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "web" / "js" / "config" / "presets-data.js"


def render() -> str:
    items = []
    for path in sorted((ROOT / "presets").glob("*.json")):
        items.append({"id": path.stem, "data": json.loads(path.read_text(encoding="utf-8"))})
    body = json.dumps(items, ensure_ascii=False, indent=1)
    return ("/* 由 tools/sync_presets.py 从 presets/*.json 生成，请勿手改。 */\n"
            f"(function (root) {{ (root.LP = root.LP || {{}}).presets = {body}; }})"
            "(typeof window !== 'undefined' ? window : globalThis);\n")


def main() -> int:
    text = render()
    if "--check" in sys.argv[1:]:
        ok = TARGET.is_file() and TARGET.read_text(encoding="utf-8") == text
        print("预设已同步" if ok else "预设未同步，请运行 python tools/sync_presets.py")
        return 0 if ok else 1
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"已写入 {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
