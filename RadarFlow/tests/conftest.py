import copy
from datetime import date
from pathlib import Path

import pytest
import yaml

from radarflow import audit, radar
from radarflow.config import parse_topic
from radarflow.inputs import parse_document

ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-01-10 08:00"
TODAY = date(2026, 1, 10)

ENTITY = {
    "mode": "entity_audit",
    "topic": {"id": "t", "title": "测试主题"},
    "fields": [{"key": "site", "label": "官网", "type": "url"},
               {"key": "rule", "label": "门槛"},
               {"key": "size", "label": "规模", "type": "number", "tolerance_pct": 5}],
    "entities": [{"id": "e1", "name": "实体一"}],
}
RADAR = {
    "mode": "daily_radar",
    "topic": {"id": "t", "title": "测试雷达"},
    "sources": [{"id": "s1", "name": "来源一", "url": "https://s1.example"},
                {"id": "s2", "name": "来源二", "url": "https://s2.example"}],
    "keywords": [{"tag": "发布", "any": ["发布", "AI"]}],
}


@pytest.fixture
def entity_config():
    return copy.deepcopy(ENTITY)


@pytest.fixture
def radar_config():
    return copy.deepcopy(RADAR)


def template(name: str) -> dict:
    return yaml.safe_load((ROOT / "topics" / name).read_text(encoding="utf-8"))


def document(topic, kind, agent, records, data_kind="mock"):
    return parse_document(topic, {"schema_version": 1, "kind": kind, "topic": topic.id, "agent": agent,
                                  "data_kind": data_kind, "records": records}, f"{agent}.json")


def claim(value, *urls, field="rule", **extra):
    return {"entity": "e1", "field": field, "value": value, "sources": [{"url": u} for u in urls], **extra}


def verdict(value, result, field="rule", **extra):
    return {"entity": "e1", "field": field, "value": value, "verdict": result, **extra}


def merge(config, collected, audits=(), data_kind="mock"):
    """collected: {agent: [records]}; audits: records submitted by auditor "aud"."""
    topic = parse_topic(config)
    docs = [document(topic, "collect", a, r, data_kind) for a, r in collected.items()]
    docs.append(document(topic, "audit", "aud", list(audits), data_kind))
    return audit.merge(topic, docs, STAMP)


def cell(result, field="rule"):
    return result["entities"][0]["fields"][field]


def item(title="示例发布", url="https://s1.example/a", source="s1", published_at="2026-01-09", summary="要点"):
    return dict(title=title, url=url, source=source, published_at=published_at, summary=summary)


def run_radar(config, items, audits=(), history=None, data_kind="mock"):
    topic = parse_topic(config)
    docs = [document(topic, "radar", "c", items, data_kind), document(topic, "audit", "aud", list(audits), data_kind)]
    return radar.build(topic, docs, STAMP, TODAY, history or radar.History(topic.id, None))


def dropped(result):
    return [d["code"] for d in result["dropped"]]
