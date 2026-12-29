"""命令行入口：``bomguard check`` 与 ``bomguard diff``。"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .adapters import load_board
from .config import load_rails, load_rules
from .model import BomGuardError, Finding, Severity, summarize
from .report import render_html, render_text, verdict
from .rules import Context, run_checks
from .rules.diff import run_diff

_CHECK_REMINDERS = [
    "库存、价格、停产状态、最小起订量：本工具不联网，不查询。",
    "二极管、钽/电解电容、芯片的极性与 1 脚方向，以及芯片引脚与封装焊盘的对应关系。",
    "电感、二极管、芯片等的参数是否合适：R1 只核对电阻和电容。",
    "标为“未核查”的器件：缺少依据，请查数据手册或商城页面。",
    "料号解码规则整理自公开说明，未逐条对照数据手册；关键器件请以手册为准。",
]
_DIFF_REMINDERS = [
    "对比只说明两版有何不同，不判断新版是否正确：请再对 V2 运行 check。",
    "走线、铺铜、叠层、丝印和网络连接的改动不在对比范围内，请在 EDA 中检查。",
    "封装被改动的器件，请对照实物或数据手册核对焊盘与引脚顺序。",
]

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
        command.add_argument("--board", help=".epro2 工程含多块板时，要检查的板卡名称或编号")
        command.add_argument("--html", type=Path, help="输出单文件离线 HTML 报告")
        command.add_argument("--note", default="", help="在报告顶部醒目显示的说明，例如 \"MOCK 演示数据\"")
        command.add_argument("--all", action="store_true", help="终端同时列出绿色与未核查项")
    return parser


def _write_html(path: Path, html: str, inputs: list[Path]) -> None:
    if any(path.resolve() == source.resolve() for source in inputs):
        raise BomGuardError(f"--html 不能覆盖输入文件 {path}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8", errors="replace", newline="\n")
    except OSError as exc:
        raise BomGuardError(f"无法写入报告 {path}：{exc}") from exc


def _fingerprint(label: str, path: Path) -> str:
    """文件指纹：以后可确认报告对应的是哪一份文件。"""
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise BomGuardError(f"无法读取 {path}：{exc}") from exc
    return f"{label} SHA-256：{digest[:16]}…"


def _run(args: argparse.Namespace) -> list[Finding]:
    config = load_rules(args.rules)
    if args.board:
        config["input"]["board"] = args.board
    if args.command == "check":
        rails = load_rails(args.rails) if args.rails else None
        board = load_board(args.file, config["input"])
        findings = run_checks(Context(board, config, rails))
        title = f"BOMGuard 检查报告 — {args.file.name}"
        meta = [f"输入：{args.file.name}（{board.format}，{len(board.components)} 个器件）"]
        warnings = list(board.warnings)
        skipped = [component.refdes for component in board.components if component.dnp]
        if skipped:
            warnings.append(f"{len(skipped)} 个器件按不贴处理，未检查：{summarize(skipped)}")
        order_only = [
            c.refdes for c in board.components
            if Context(board, config).kind_of(c) in ("resistor", "capacitor")
            and c.supplier_part and not (c.dnp or c.mpn or c.description)
        ]
        if order_only:
            warnings.append(
                f"{len(order_only)} 个阻容只有商城编号，没有厂家料号或描述，R1 无法核对买的是不是图面上的值：{summarize(order_only)}。"
                "导出 BOM 时请加上厂家料号（Manufacturer Part）和描述（Description）列"
            )
        if rails is None:
            warnings.append("未提供 --rails，未执行 R3 降额核查")
        notice = "数据来源：BOM/工程文件静态解析；料号按编码规则解码，R3 为理论计算。均不是仿真结果或硬件实测，结论需人工复核。"
        inputs = [args.file, args.rules, args.rails]
        meta.append(_fingerprint("输入", args.file))
        if args.rails:
            meta.append(f"电源轨配置：{args.rails.name}，{_fingerprint('文件', args.rails)}")
        reminders = _CHECK_REMINDERS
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
        meta += [_fingerprint("V1", args.v1), _fingerprint("V2", args.v2)]
        reminders = _DIFF_REMINDERS
    meta.append(f"规则：{args.rules.name}，{_fingerprint('文件', args.rules)}" if args.rules else "规则：内置默认规则")
    meta.append(f"生成时间：{datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}，BOMGuard {__version__}")
    conclusion = verdict(findings, is_diff=args.command == "diff")
    if args.note:
        print(f"说明：{args.note}")
    print("\n".join(line for line in meta if "个器件" in line))
    print(render_text(findings, warnings, conclusion, args.all))
    if args.html:
        html = render_html(title, meta, notice, warnings, findings, conclusion, reminders, args.note)
        _write_html(args.html, html, [p for p in inputs if p])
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
