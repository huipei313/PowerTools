"""Command line entry point."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from . import BenchLogError
from .baseline import load_baselines
from .plan import SOURCE_LABELS, Plan, load_plan
from .records import (
    IMAGE_KINDS, ImageUpload, RecordError, Submission, build_record, default_workspace, discard_record, load_records,
    save_record,
)
from .report import ai_prompt, collect, generate_report
from .server import BenchServer, submission_from_json

ACCESS_CODE_ENV = "BENCHLOG_ACCESS_CODE"


def _read_image(path: Path, kind: str) -> ImageUpload:
    try:
        return ImageUpload(path.name, path.read_bytes(), kind)
    except OSError as exc:
        raise RecordError(f"无法读取图片：{path}（{exc.strerror}）") from exc


def _image_argument(text: str) -> ImageUpload:
    kind, separator, path = text.partition("=")
    if separator and kind in IMAGE_KINDS:
        return _read_image(Path(path), kind)
    return _read_image(Path(text), "other")


def _reading_arguments(texts: list[str]) -> dict[str, str]:
    readings: dict[str, str] = {}
    for text in texts:
        key, separator, value = text.partition("=")
        key = key.strip()
        if not separator:
            raise RecordError(f"--set 的格式应为 字段=数值：{text}")
        if key in readings:
            raise RecordError(f"--set 重复指定了 {key}")
        readings[key] = value
    return readings


def cmd_validate(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    baselines = load_baselines(plan)
    print(f"计划有效：{plan.project_name}（{plan.project_id}）")
    print(f"  字段 {len(plan.fields)}，派生 {len(plan.derived)}，工况 {len(plan.conditions)}，基准 {len(baselines)}")
    for baseline in baselines:
        for warning in baseline.warnings:
            print(f"  提示：{warning}")


def cmd_add(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    sub = Submission(
        condition=args.condition, source_type=args.source_type,
        readings=_reading_arguments(args.set),
        images=[_image_argument(t) for t in args.image],
        tags=args.tag, notes=args.notes, test_date=args.date,
    )
    _print_saved(save_record(plan, workspace, sub))


def cmd_import(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    submissions = load_submissions(args.file)
    now = datetime.now().astimezone()
    for number, sub in enumerate(submissions, start=1):
        try:
            build_record(plan, sub, now)
        except RecordError as exc:
            raise RecordError(f"第 {number} 条记录无效，未导入任何记录", exc.details) from exc
    saved = []
    try:
        for sub in submissions:
            saved.append(save_record(plan, workspace, sub))
    except BaseException:
        for record in saved:
            discard_record(workspace, record)
        print("导入中断，本次已写入的记录已全部撤销，可以直接重试", file=sys.stderr)
        raise
    for record in saved:
        _print_saved(record)


def load_submissions(path: Path) -> list[Submission]:
    """Read {"records": [...]}; image paths are relative to the JSON file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        items = data["records"]
        submissions = []
        for number, item in enumerate(items, start=1):
            try:
                images = [_read_image(path.parent / i["path"], str(i.get("kind", "other"))) for i in item.pop("images", [])]
                submissions.append(submission_from_json(item, images))
            except RecordError as exc:
                raise RecordError(f"第 {number} 条记录无效，未导入任何记录", [exc.message, *exc.details]) from exc
        return submissions
    except OSError as exc:
        raise RecordError(f"无法读取导入文件：{path}（{exc.strerror}）") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise RecordError('导入文件应为 {"records": [{...}]} 格式的 UTF-8 JSON') from exc


def _print_saved(record: dict) -> None:
    print(f"已归档：{record['record_id']}  [{record['source_label']}]  图片 {len(record['images'])} 张")
    for warning in record["warnings"]:
        print(f"  提示：{warning}")


def cmd_list(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    records, problems = load_records(plan, workspace)
    for r in records:
        print(f"{r['record_id']}  [{r['source_label']}]  图片 {len(r['images'])} 张")
    print(f"共 {len(records)} 条")
    for problem in problems:
        print(f"提示：{problem}")


def cmd_report(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    result = generate_report(plan, workspace, args.out, args.source_type, args.force)
    print(f"报告已生成（{result['records']} 条记录）：{result['directory']}")
    for path in result["files"]:
        print(f"  {path.relative_to(result['directory'])}")
    for problem in result["problems"]:
        print(f"提示：{problem}")


def cmd_prompt(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    text = ai_prompt(collect(plan, workspace, args.source_type, args.record))
    if args.out is None:
        print(text, end="")
        return
    try:
        with args.out.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except FileExistsError as exc:
        raise BenchLogError(f"文件已存在，未覆盖：{args.out}") from exc
    print(f"提示词已写入：{args.out}")


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def cmd_serve(plan: Plan, workspace: Path, args: argparse.Namespace) -> None:
    code = os.environ.get(ACCESS_CODE_ENV) or None
    try:
        server = BenchServer((args.host, args.port), plan, workspace, code, args.allow_host)
    except OverflowError as exc:
        raise BenchLogError("端口必须在 0 到 65535 之间") from exc
    except OSError as exc:
        raise BenchLogError(f"无法监听 {args.host}:{args.port}（{exc.strerror}）；端口可能已被占用，可用 --port 更换") from exc
    with server:
        port = server.server_address[1]
        shown = "127.0.0.1" if args.host == "0.0.0.0" else args.host
        print(f"BenchLog 已启动：http://{shown}:{port}/  （Ctrl+C 停止）")
        print(f"归档目录：{workspace / 'archive'}")
        if not _is_loopback(args.host):
            print(f"同一网络的设备请访问 http://<本机局域网或 Tailscale IP>:{port}/")
            if code is None:
                print(f"警告：未设置 {ACCESS_CODE_ENV}，能连到此端口的任何设备都可以查看和提交记录。")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("已停止")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="benchlog", description="硬件测试归档与对比报告工具")
    parser.add_argument("--version", action="version", version="benchlog 0.1.0")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        command.set_defaults(handler=handler)
        command.add_argument("plan", type=Path, help="test_plan.yaml 路径")
        command.add_argument("--workspace", type=Path, help="归档与报告目录（默认：计划文件旁的 output/）")
        return command

    add("validate", cmd_validate, "检查测试计划与基准 CSV")
    add("list", cmd_list, "列出已归档记录")

    command = add("add", cmd_add, "归档一条记录")
    command.add_argument("--condition", required=True, help="工况 id")
    command.add_argument("--source-type", required=True, choices=SOURCE_LABELS, help="数据来源（必须明确指定）")
    command.add_argument("--set", action="append", default=[], metavar="字段=值")
    command.add_argument("--image", action="append", default=[], metavar="[scope=|photo=|other=]路径")
    command.add_argument("--tag", action="append", default=[])
    command.add_argument("--notes", default="")
    command.add_argument("--date", default="", metavar="YYYY-MM-DD")

    command = add("import", cmd_import, "从 JSON 批量归档")
    command.add_argument("file", type=Path)

    command = add("report", cmd_report, "生成 Markdown / HTML / SVG 报告与 AI Prompt")
    command.add_argument("--out", type=Path, help="报告目录（默认：workspace/reports/<时间>）")
    command.add_argument("--source-type", action="append", choices=SOURCE_LABELS)
    command.add_argument("--force", action="store_true", help="允许覆盖 --out 中的旧报告文件")

    command = add("prompt", cmd_prompt, "输出 AI 看图排错 Prompt")
    command.add_argument("--record", help="只包含指定记录")
    command.add_argument("--out", type=Path, help="写入 UTF-8 文件（重定向会丢失 µ、² 等字符）")
    command.add_argument("--source-type", action="append", choices=SOURCE_LABELS)

    command = add("serve", cmd_serve, "启动录入网页")
    command.add_argument("--host", default="127.0.0.1", help="默认仅本机；手机访问用 0.0.0.0 或 Tailscale IP")
    command.add_argument("--port", type=int, default=8780)
    command.add_argument("--allow-host", action="append", default=[], help="额外允许的访问域名")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        plan = load_plan(args.plan)
        workspace = (args.workspace or default_workspace(plan)).resolve()
        args.handler(plan, workspace, args)
    except BenchLogError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"错误：文件操作失败：{exc.filename or ''}（{exc.strerror or exc}）", file=sys.stderr)
        return 1
    return 0
