"""把校验通过的 cases/*.yaml 编译为 web/cases_data.js，使页面可在 file:// 下直接打开。

answer 部分以 base64 单独封存，避免翻看数据文件时意外剧透；这不是加密。
"""

import argparse
import base64
import json
import sys
from pathlib import Path

from case_rules import ROOT, SCHEMA
from validate_cases import check_files, find_files

OUTPUT = ROOT / "web" / "cases_data.js"


def _dump(value):
    # 转义 "<" 使数据即使被内联进 <script> 也不会提前闭合标签
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def seal(case):
    public = {key: value for key, value in case.items() if key != "answer"}
    public["sealed"] = base64.b64encode(_dump(case["answer"]).encode("utf-8")).decode("ascii")
    return public


def render(cases):
    lines = [
        "// 由 tools/build_cases.py 从 cases/ 自动生成，请勿手改。",
        "window.DebugER = window.DebugER || {};",
        f"DebugER.SCHEMA = {_dump(SCHEMA)};",
        "DebugER.BUILTIN_CASES = [",
        *(f"{_dump(seal(case))}," for case in cases),
        "];",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="编译 DebugER 病例数据")
    parser.add_argument("--check", action="store_true", help="只检查 web/cases_data.js 是否与 cases/ 同步")
    parser.add_argument("--cases", type=Path, default=ROOT / "cases")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)

    results = check_files(find_files([args.cases]))
    bad = [path.name for path, _, issues in results if issues]
    if bad or not results:
        print(f"病例未通过校验，已中止：{', '.join(bad) or '没有病例'}（运行 python tools/validate_cases.py 查看详情）")
        return 1
    text = render([case for _, case, _ in results])
    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.exists() else ""
        if current != text:
            print(f"{args.output.name} 已过期，请运行 python tools/build_cases.py")
            return 1
        print(f"{args.output.name} 与病例同步（{len(results)} 个）")
        return 0
    args.output.write_text(text, encoding="utf-8", newline="\n")
    print(f"已写入 {args.output.name}（{len(results)} 个病例）")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
