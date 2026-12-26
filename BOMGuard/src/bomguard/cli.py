"""命令行入口：``bomguard check`` 与 ``bomguard diff``。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .adapters import load_board
from .config import load_rails, load_rules
from .model import BomGuardError, Finding, Severity
from .report import render_html, render_text
from .rules import Context, run_checks
from .rules.diff import run_diff

EXIT_OK, EXIT_RED, EXIT_ERROR = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bomguard", description="通用硬件 BOM 与工程静态检查工具")
    parser.add_argument("--version", action="version", version=f"bomguard {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="检查一份工程或 BOM（R1–R3 与自定义规则）")
    check.add_argument("file", type=Path, help=".epro2 / .csv / .tsv / .xlsx")
    check.add_argument("--rails", type=Path, help="电源轨与器件应力配置；提供后启用 R3")

    diff = commands.add_parser("diff", help="对比两版工程或 BOM（R4）")
    diff.add_argument("v1", type=Path)
    diff.add_argument("v2", type=Path)

    for command in (check, diff):
        command.add_argument("--rules", type=Path, help="覆盖内置默认值的 rules.yaml")
        command.add_argument("--html", type=Path, help="输出单文件离线 HTML 报告")
        command.add_argument("--all", action="store_true", help="终端同时列出绿色与未核查项")
    return parser


def _write_html(path: Path, html: str, inputs: list[Path]) -> None:
    if any(path.resolve() == source.resolve() for source in inputs):
        raise BomGuardError(f"--html 不能覆盖输入文件 {path}")
    try:
        path.write_text(html, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise BomGuardError(f"无法写入报告 {path}：{exc}") from exc


def _run(args: argparse.Namespace) -> list[Finding]:
    config = load_rules(args.rules)
    if args.command == "check":
        rails = load_rails(args.rails) if args.rails else None
        board = load_board(args.file, config["input"])
        findings = run_checks(Context(board, config, rails))
        title = f"BOMGuard 检查报告 — {args.file.name}"
        meta = [f"输入：{args.file.name}（{board.format}，{len(board.components)} 个器件）"]
        warnings = list(board.warnings)
        if rails is None:
            warnings.append("未提供 --rails，未执行 R3 降额核查")
        notice = "数据来源：BOM/工程文件静态解析；料号按编码规则解码，R3 为理论计算。均不是仿真结果或硬件实测，结论需人工复核。"
        inputs = [args.file, args.rules, args.rails]
    else:
        old, new = load_board(args.v1, config["input"]), load_board(args.v2, config["input"])
        findings = run_diff(old, new, config)
        title = f"BOMGuard 改版对比 — {args.v1.name} → {args.v2.name}"
        meta = [
            f"V1：{args.v1.name}（{old.format}，{len(old.components)} 个器件）",
            f"V2：{args.v2.name}（{new.format}，{len(new.components)} 个器件）",
        ]
        warnings = [f"V1 {w}" for w in old.warnings] + [f"V2 {w}" for w in new.warnings]
        notice = "数据来源：两份 BOM/工程文件的静态对比，不是仿真结果或硬件实测，结论需人工复核。"
        inputs = [args.v1, args.v2, args.rules]
    print(render_text(findings, warnings, args.all))
    if args.html:
        _write_html(args.html, render_html(title, meta, notice, warnings, findings), [p for p in inputs if p])
        print(f"HTML 报告：{args.html}")
    return findings


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # 重定向到 GBK 管道时，Ω、µ 等字符不应导致崩溃。
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        findings = _run(args)
    except BomGuardError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_RED if any(f.severity is Severity.RED for f in findings) else EXIT_OK
