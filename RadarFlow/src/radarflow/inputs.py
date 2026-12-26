"""Loading of agent-produced JSON documents."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from radarflow import RadarError
from radarflow.config import Topic
from radarflow.secrets import redact_tree

KINDS = {"entity_audit": ("collect", "audit"), "daily_radar": ("radar", "audit")}
DATA_KINDS = ("mock", "web")


@dataclass(frozen=True)
class Document:
    name: str
    kind: str
    agent: str
    data_kind: str
    records: list[Any]
    redactions: int


def _reject_constant(name: str):
    raise ValueError(f"不支持 {name}")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise RadarError(f"{path}: JSON 语法错误，第 {exc.lineno} 行第 {exc.colno} 列") from None
    except (OSError, ValueError, RecursionError) as exc:
        raise RadarError(f"{path}: 无法读取（{type(exc).__name__}）") from None


def expand(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = sorted(path.glob("*.json"))
            if not found:
                raise RadarError(f"{path}: 目录中没有 .json 文件")
            files += found
        else:
            files.append(path)
    return list(dict.fromkeys(p.resolve() for p in files))


def load_documents(topic: Topic, paths: list[Path]) -> list[Document]:
    documents, errors = [], []
    for path in expand(paths):
        try:
            documents.append(parse_document(topic, read_json(path), path.name))
        except RadarError as exc:
            errors += exc.messages
    if errors:
        raise RadarError(*errors)
    primary = KINDS[topic.mode][0]
    if not any(d.kind == primary for d in documents):
        raise RadarError(f"输入中没有 kind={primary} 的采集结果")
    return documents


def parse_document(topic: Topic, raw: Any, name: str) -> Document:
    if not isinstance(raw, dict):
        raise RadarError(f"{name}: 顶层应为 JSON 对象")
    raw, hits = redact_tree(raw)
    errors = []
    if raw.get("schema_version") != 1:
        errors.append(f"{name}: schema_version 应为 1")
    kinds = KINDS[topic.mode]
    if raw.get("kind") not in kinds:
        errors.append(f"{name}: kind 应为 {' 或 '.join(kinds)}（主题模式 {topic.mode}）")
    if raw.get("topic") != topic.id:
        errors.append(f"{name}: topic 与主题 id「{topic.id}」不一致")
    agent = raw.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        errors.append(f"{name}: agent 必填，用于区分采集者与审核者")
    if raw.get("data_kind") not in DATA_KINDS:
        errors.append(f"{name}: data_kind 必填，应为 mock（合成演示）或 web（联网采集）")
    if not isinstance(raw.get("records"), list):
        errors.append(f"{name}: records 应为列表")
    if errors:
        raise RadarError(*errors)
    return Document(name, raw["kind"], agent.strip(), raw["data_kind"], raw["records"], hits)


def data_kind(documents: list[Document]) -> str:
    """One mock document taints the whole report, so demo data can never pass as real."""
    return "mock" if any(d.data_kind == "mock" for d in documents) else "web"
