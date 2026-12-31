"""Command line entry point: validate / plan / render."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from radarflow import RadarError, __version__, audit, radar
from radarflow.config import FORMATS, Topic, load_topic
from radarflow.inputs import load_documents
from radarflow.render import DATA_LABELS, feishu, html, markdown
from radarflow.secrets import contains_secret, redact
from radarflow.urls import host_of, is_reserved_host


def _now(text: str | None) -> datetime:
    if text is None:
        return datetime.now().astimezone()
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise RadarError("--now 应为 ISO 格式，例如 2026-01-31T08:00:00") from None


def _dump(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def cmd_validate(args: argparse.Namespace) -> None:
    topic = load_topic(args.topic)
    size = (f"{len(topic.entities)} 个实体 × {len(topic.fields)} 个字段" if topic.mode == "entity_audit"
            else f"{len(topic.sources)} 个关注源、{len(topic.keywords)} 组关键词")
    print(f"主题有效：{topic.id}（{topic.mode}，{size}）")
    if args.input:
        documents = load_documents(topic, args.input)
        print(f"输入有效：{len(documents)} 个文件，{sum(len(d.records) for d in documents)} 条记录")


def make_plan(topic: Topic, topic_path: Path, now: datetime, run_dir: Path | None) -> dict:
    run_dir = run_dir or Path("out") / topic.id / "runs" / f"{now:%Y%m%d-%H%M%S}"
    plan = {
        "topic_path": topic_path.resolve().as_posix(), "run_dir": run_dir.resolve().as_posix(),
        "date": now.date().isoformat(), "mode": topic.mode,
        "topic": {"id": topic.id, "title": topic.title, "description": topic.description},
    }
    if topic.mode == "entity_audit":
        policy = topic.verification
        plan["entities"] = [{"id": e.id, "name": e.name, "note": e.note} for e in topic.entities]
        plan["fields"] = [{"key": f.key, "label": f.label, "type": f.type, "hint": f.hint,
                           "min_sources": f.min_sources} for f in topic.fields]
        plan["verification"] = {"require_quote": policy.require_quote,
                                "allowed_domains": list(policy.allowed_domains),
                                "blocked_domains": list(policy.blocked_domains)}
    else:
        plan["sources"] = [{"id": s.id, "name": s.name, "url": s.url, "domains": list(s.domains)}
                           for s in topic.sources]
        plan["keywords"] = [{"tag": k.tag, "any": list(k.any)} for k in topic.keywords]
        plan["max_age_days"] = topic.rules.max_age_days
        plan["summary_max_chars"] = topic.rules.summary_max_chars
    return plan


def cmd_plan(args: argparse.Namespace) -> None:
    topic = load_topic(args.topic)
    placeholders = [s.id for s in topic.sources if is_reserved_host(host_of(s.url))]
    if placeholders:
        raise RadarError(f"关注源仍是模板占位网址，请先替换：{', '.join(placeholders)}")
    text = _dump(make_plan(topic, args.topic, _now(args.now), args.run_dir))
    if args.output:
        _write(args.output, text)
        print(f"已写入 {args.output}")
        print("提醒：计划文件含本机绝对路径，仅供本机的 Workflow 使用，请勿外发或提交。")
    else:
        print(text, end="")


def cmd_render(args: argparse.Namespace) -> None:
    topic = load_topic(args.topic)
    is_entity = topic.mode == "entity_audit"
    if is_entity and (args.history or args.commit_history):
        raise RadarError("--history / --commit-history 仅用于 daily_radar 主题")
    if args.commit_history and not args.history:
        raise RadarError("--commit-history 需要同时指定 --history")
    documents = load_documents(topic, args.input)
    now = _now(args.now)
    generated_at = now.isoformat(sep=" ", timespec="minutes")
    formats = args.formats or topic.formats
    out = args.out or Path("out") / topic.id

    history = radar.History(topic.id, args.history)
    if is_entity:
        result = audit.merge(topic, documents, generated_at)
        report_name, report = "diff_report.md", markdown.render_entity
    else:
        result = radar.build(topic, documents, generated_at, now.date(), history)
        report_name, report = "radar.md", markdown.render_radar

    outputs = {"result.json": _dump(result)}
    if "markdown" in formats:
        outputs[report_name] = report(result)
    if "html" in formats:
        outputs["dashboard.html"] = html.render(result)
    if "feishu_card" in formats:
        outputs["feishu_card.dryrun.json"] = _dump(feishu.card(result))
    if "feishu_bitable" in formats:
        outputs["feishu_bitable.dryrun.json"] = _dump(feishu.bitable(result, topic))
    leaking = [name for name, text in outputs.items() if contains_secret(text)]
    if leaking:
        raise RadarError(f"输出中检测到疑似凭据，已中止且未写入任何文件：{', '.join(leaking)}")

    for name, text in outputs.items():
        _write(out / name, text)
    if args.commit_history:
        history.commit(result["cards"], now.date(), topic.rules.history_days, result["data_kind"])

    print(f"数据性质：{DATA_LABELS[result['data_kind']]}")
    s = result["summary"]
    print(f"已核验 {s['verified']} / {s['cells']} 个字段，待核对 {s['pending']}，冲突 {s['conflicts']}" if is_entity
          else f"候选 {s['candidates']} 条，入选 {s['cards']} 条，过滤 {s['dropped']} 条")
    if result.get("ignored_audits"):
        print(f"注意：{len(result['ignored_audits'])} 条审核记录无效，已忽略，详见 {report_name} 或 result.json")
    for name in outputs:
        print(f"  {out / name}")
    known = (report_name, "dashboard.html", "feishu_card.dryrun.json", "feishu_bitable.dryrun.json")
    stale = [name for name in known if name not in outputs and (out / name).exists()]
    if stale:
        print(f"提醒：输出目录中的 {'、'.join(stale)} 是以前生成的，本次没有更新。")
    if any(f.startswith("feishu") for f in formats):
        print("飞书文件仅为 dry-run 预览，未发送任何内容。")
    if args.history:
        print("去重历史已更新。" if args.commit_history else "去重历史未改动（加 --commit-history 才会写入）。")
        if args.commit_history and result["data_kind"] == "mock":
            print("提醒：写入的是 MOCK 条目，只影响以后的 MOCK 运行，不会过滤联网数据。")
        legacy = sum("data_kind" not in e for e in history.active(now.date(), topic.rules.history_days))
        if legacy:
            print(f"提醒：历史中有 {legacy} 条旧条目没有 data_kind，对 MOCK 和联网数据都会去重。")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="radarflow", description="配置驱动的多 Agent 信息核验与情报雷达")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("topic", type=Path, help="主题 YAML 文件")
        sub.set_defaults(handler=handler)
        return sub

    sub = add("validate", cmd_validate, "校验主题配置，可同时校验 Agent 输出的 JSON")
    sub.add_argument("--input", type=Path, nargs="+", default=[], help="JSON 文件或目录")

    sub = add("plan", cmd_plan, "导出 Workflow 的 args（含本机绝对路径，请勿外发）")
    sub.add_argument("--run-dir", type=Path, help="子 Agent 写入 JSON 的目录")
    sub.add_argument("--output", type=Path, help="写入文件而非标准输出")
    sub.add_argument("--now", help=argparse.SUPPRESS)

    sub = add("render", cmd_render, "合并核验 / 去重过滤并生成全部输出")
    sub.add_argument("--input", type=Path, nargs="+", required=True, help="JSON 文件或目录")
    sub.add_argument("--out", type=Path, help="最终写入目录（直接写在此目录内，不附加主题 id）；默认 out/<主题 id>")
    sub.add_argument("--formats", nargs="+", choices=FORMATS, help="覆盖主题中的 output.formats")
    sub.add_argument("--history", type=Path, help="去重历史 JSON（daily_radar）")
    sub.add_argument("--commit-history", action="store_true", help="把本次入选条目写入去重历史")
    sub.add_argument("--now", help="覆盖当前时间（ISO 格式），便于复现")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    try:
        args.handler(args)
    except RadarError as exc:
        for message in exc.messages:
            print(f"错误：{redact(message)}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"错误：文件读写失败（{type(exc).__name__}）：{redact(str(exc.filename or ''))}", file=sys.stderr)
        return 2
    return 0
