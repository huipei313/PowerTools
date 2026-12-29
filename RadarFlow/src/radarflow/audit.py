"""Mode A: merge collector claims with cross-audit verdicts into verified / pending cells."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from itertools import combinations
from typing import Any

from radarflow import PENDING
from radarflow.config import Field, Topic
from radarflow.inputs import Document, data_kind
from radarflow.secrets import REDACTED
from radarflow.urls import UrlError, canonical_key, host_matches, host_of, safe_url

VERDICTS = ("confirmed", "rejected", "uncertain")
REASONS = {
    "missing": "未采集到有效值",
    "no_source": "无可靠来源 URL",
    "few_sources": "独立来源数量不足",
    "not_audited": "尚未经过交叉审核",
    "audit_rejected": "交叉审核未通过",
    "audit_uncertain": "交叉审核无法确认",
    "audit_split": "审核意见相互矛盾",
    "conflict": "多个有来源的取值相互冲突",
}
_EMPTY = {"", "-", "--", "n/a", "na", "none", "null", "unknown", "tbd", "not found",
          "未知", "暂无", "未找到", "查不到", "无法确认", PENDING}


@dataclass
class Candidate:
    value: str
    key: Any
    agents: set[str] = field(default_factory=set)
    sources: dict[str, dict] = field(default_factory=dict)
    verdicts: dict[str, set[str]] = field(default_factory=lambda: {v: set() for v in VERDICTS})
    notes: list[str] = field(default_factory=list)
    # Distinct collected values merged by tolerance: comparison key -> (display value, agents).
    variants: dict[Any, tuple[str, set[str]]] = field(default_factory=dict)

    @property
    def state(self) -> str:
        if self.verdicts["confirmed"] and self.verdicts["rejected"]:
            return "split"
        for verdict in ("rejected", "uncertain", "confirmed"):
            if self.verdicts[verdict]:
                return verdict
        return "unaudited"

    @property
    def hosts(self) -> set[str]:
        return {host_of(s["url"]) for s in self.sources.values()}


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (str, int, float)):
        return " ".join(str(value).split())
    if isinstance(value, list) and all(isinstance(v, (str, int, float)) for v in value):
        return "、".join(_display(v) for v in value)
    raise ValueError("取值类型不受支持")


_MAGNITUDES = {"万亿": 12, "亿": 8, "千万": 7, "百万": 6, "万": 4}
_SI_PREFIXES = {"p": -12, "n": -9, "u": -6, "μ": -6, "m": -3, "": 0, "k": 3, "K": 3, "M": 6, "G": 9, "T": 12}


def _parse_unit(unit: str) -> tuple[str, int]:
    """Return (comparable unit, power of ten that converts a value to it)."""
    magnitude = re.match("|".join(_MAGNITUDES), unit)
    if magnitude:
        return unit[magnitude.end():].strip().casefold(), _MAGNITUDES[magnitude[0]]
    si = re.fullmatch(r"([pnuμmkKMGT]?)(VA|Wh|Ah|Hz|[VAWFHΩ])|([pnuμm]?)(s)", unit)
    if si:
        return si[2] or si[4], _SI_PREFIXES[si[1] or si[3] or ""]
    # Case carries meaning in short symbols: Mb is not MB.
    if re.fullmatch(r"[A-Za-z]{1,3}(?:/\w+)?|[A-Za-z]i?[Bb]ps", unit):
        return unit, 0
    return unit.casefold(), 0


def _parse_number(text: str) -> tuple[str, Decimal]:
    match = re.fullmatch(
        r"([+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d{1,3})?)\s*(\D.*)?",
        unicodedata.normalize("NFKC", text))
    if not match:
        raise ValueError("不是有效数值")
    unit, power = _parse_unit((match[2] or "").strip())
    return unit, Decimal(match[1].replace(",", "")).scaleb(power)


def parse_date(text: str) -> str:
    match = re.fullmatch(r"(\d{4})[-/.年](\d{1,2})(?:[-/.月](\d{1,2})日?|月)?", text)
    if not match:
        raise ValueError("不是有效日期（YYYY-MM-DD 或 YYYY-MM）")
    year, month, day = int(match[1]), int(match[2]), match[3]
    parsed = date(year, month, int(day or 1))
    return parsed.isoformat() if day else f"{parsed:%Y-%m}"


def parse_value(raw: Any, kind: str, *, mock: bool) -> tuple[str, Any] | None:
    """Return (display value, comparison key), None when empty; raise ValueError when invalid."""
    text = _display(raw)
    if text.casefold() in _EMPTY:
        return None
    if REDACTED in text:
        raise ValueError("取值含疑似凭据")
    if kind == "url":
        url = safe_url(text, allow_reserved=mock)
        return url, canonical_key(url)
    if kind == "number":
        return text, _parse_number(text)
    if kind == "date":
        iso = parse_date(text)
        return iso, iso
    return text, unicodedata.normalize("NFKC", text).casefold().rstrip("。.;；")


def _same(a: Any, b: Any, spec: Field) -> bool:
    if spec.type != "number":
        return a == b
    if a[0] != b[0]:
        return False
    limit = max(abs(a[1]), abs(b[1])) * Decimal(str(spec.tolerance_pct)) / 100
    return abs(a[1] - b[1]) <= limit


class _Merger:
    def __init__(self, topic: Topic, documents: list[Document]):
        self.topic = topic
        self.documents = documents
        self.data_kind = data_kind(documents)
        self.mock = self.data_kind == "mock"
        self.fields = {f.key: f for f in topic.fields}
        self.names = {e.id: e.name for e in topic.entities}
        self.log: list[dict] = []

    def note(self, kind: str, message: str, entity: str = "", spec: Field | None = None,
             agent: str = "") -> None:
        self.log.append({
            "kind": kind, "message": message, "agent": agent, "entity": entity,
            "entity_name": self.names.get(entity, ""), "field": spec.key if spec else "",
            "field_label": spec.label if spec else "",
        })

    def records(self, kind: str):
        for doc in self.documents:
            if doc.kind != kind:
                continue
            for index, record in enumerate(doc.records):
                where = f"{doc.name} records[{index}]"
                if not isinstance(record, dict):
                    self.note("bad_record", f"{where}：不是对象，已忽略", agent=doc.agent)
                    continue
                entity, key = record.get("entity"), record.get("field")
                if not isinstance(entity, str) or entity not in self.names:
                    self.note("bad_record", f"{where}：未在主题中定义的实体，已忽略", agent=doc.agent)
                elif not isinstance(key, str) or key not in self.fields:
                    self.note("bad_record", f"{where}：未在主题中定义的字段，已忽略", entity, agent=doc.agent)
                else:
                    yield doc.agent, entity, self.fields[key], record

    def sources(self, record: dict, entity: str, spec: Field, agent: str) -> dict[str, dict]:
        policy, accepted = self.topic.verification, {}
        raw_sources = record.get("sources") or []
        if not isinstance(raw_sources, list):
            self.note("bad_source", "sources 不是列表，已忽略", entity, spec, agent)
            return accepted
        for raw in raw_sources:
            raw = {"url": raw} if isinstance(raw, str) else raw
            try:
                if not isinstance(raw, dict):
                    raise UrlError("来源不是对象")
                url = safe_url(raw.get("url"), allow_reserved=self.mock)
                host = host_of(url)
                if policy.allowed_domains and not host_matches(host, policy.allowed_domains):
                    raise UrlError(f"域名不在允许列表：{host}")
                if host_matches(host, policy.blocked_domains):
                    raise UrlError(f"域名在屏蔽列表：{host}")
                quote = _text(raw.get("quote"))
                if policy.require_quote and not quote:
                    raise UrlError(f"缺少原文摘录：{host}")
            except UrlError as exc:
                self.note("bad_source", f"来源被剔除：{exc}", entity, spec, agent)
                continue
            accepted.setdefault(canonical_key(url), {
                "url": url, "title": _text(raw.get("title")), "quote": quote,
                "accessed_at": _text(raw.get("accessed_at")), "agent": agent})
        return accepted

    def collect(self) -> dict[tuple[str, str], list[Candidate]]:
        claims: dict[tuple[str, str], list[tuple]] = {}
        for agent, entity, spec, record in self.records("collect"):
            sources = self.sources(record, entity, spec, agent)
            try:
                parsed = parse_value(record.get("value"), spec.type, mock=self.mock)
            except ValueError as exc:
                self.note("bad_value", f"取值无效，已忽略：{exc}", entity, spec, agent)
                continue
            if parsed:
                claims.setdefault((entity, spec.key), []).append(
                    (*parsed, agent, sources, _text(record.get("note"))))

        cells: dict[tuple[str, str], list[Candidate]] = {}
        for (entity, key), rows in claims.items():
            spec, groups = self.fields[key], []
            if spec.type == "number":
                # Sorting makes tolerance grouping independent of agent order.
                rows.sort(key=lambda r: r[1])
            for value, ident, agent, sources, note in rows:
                group = next((g for g in groups if _same(g.key, ident, spec)), None)
                if group is None:
                    group = Candidate(value, ident)
                    groups.append(group)
                group.agents.add(agent)
                group.variants.setdefault(ident, (value, set()))[1].add(agent)
                for source_key, source in sources.items():
                    group.sources.setdefault(source_key, source)
                if note:
                    group.notes.append(f"{agent}：{note}")
            for group in groups:
                if len(group.variants) > 1:
                    values = " / ".join(f"「{v}」（{'、'.join(sorted(a))}）" for v, a in group.variants.values())
                    self.note("variation", f"容差内差异：{values}；按一致处理", entity, spec)
            cells[entity, key] = groups
        return cells

    def apply_audits(self, cells: dict[tuple[str, str], list[Candidate]]) -> None:
        collectors = {cell: set().union(*(g.agents for g in groups)) for cell, groups in cells.items()}
        for agent, entity, spec, record in self.records("audit"):
            verdict, reason = record.get("verdict"), _text(record.get("reason"))
            if verdict not in VERDICTS:
                self.note("bad_record", "verdict 无效，已忽略该审核", entity, spec, agent)
                continue
            if agent in collectors.get((entity, spec.key), ()):
                # Covers rival values too: vetoing them would let a collector promote its own.
                self.note("self_audit", "提交过该字段取值的采集者不能再审核该字段，已忽略", entity, spec, agent)
                continue
            groups = cells.setdefault((entity, spec.key), [])
            sources = self.sources(record, entity, spec, agent)
            try:
                parsed = parse_value(record.get("value"), spec.type, mock=self.mock)
            except ValueError as exc:
                self.note("bad_value", f"审核取值无效，已忽略：{exc}", entity, spec, agent)
                continue
            if parsed is None:
                if groups:
                    self.note("bad_record", "审核未指明所针对的取值，已忽略", entity, spec, agent)
                continue
            matches = [g for g in groups if _same(g.key, parsed[1], spec)]
            if spec.type == "number":
                matches.sort(key=lambda g: (parsed[1] not in g.variants, abs(g.key[1] - parsed[1][1])))
            if not matches:
                if verdict == "confirmed":
                    # An auditor's own new value has not been cross-checked by anyone else.
                    groups.append(Candidate(parsed[0], parsed[1], {agent}, sources,
                                            notes=[f"{agent}：{reason}"] if reason else [],
                                            variants={parsed[1]: (parsed[0], {agent})}))
                    self.note("audit_new_value", f"审核者提出采集结果之外的取值「{parsed[0]}」，需再次交叉审核",
                              entity, spec, agent)
                else:
                    self.note("bad_record", "审核针对的取值不在采集结果中，已忽略", entity, spec, agent)
                continue
            group = matches[0]
            if agent in group.agents:
                self.note("self_audit", "审核者不能确认自己提出的取值，已忽略", entity, spec, agent)
                continue
            if verdict == "confirmed":
                if not group.verdicts["confirmed"] and parsed[1] in group.variants:
                    group.value = group.variants[parsed[1]][0]
                for source_key, source in sources.items():
                    group.sources.setdefault(source_key, source)
            group.verdicts[verdict].add(agent)
            if reason:
                group.notes.append(f"{agent}：{reason}")
            if verdict != "confirmed":
                label = "否决" if verdict == "rejected" else "无法确认"
                self.note(f"audit_{verdict}", f"审核{label}「{group.value}」" + (f"：{reason}" if reason else ""),
                          entity, spec, agent)

    def decide(self, groups: list[Candidate], spec: Field) -> tuple[Candidate | None, list[str]]:
        if not groups:
            return None, ["missing"]
        live = [g for g in groups if g.state != "rejected"]
        if not live:
            return None, ["audit_rejected"]
        sourced = [g for g in live if g.sources]
        if not sourced:
            return None, ["no_source"]
        if len(sourced) > 1:
            return None, ["conflict"]
        best, reasons = sourced[0], []
        if len(best.hosts) < spec.min_sources:
            reasons.append("few_sources")
        if best.state in ("split", "uncertain"):
            reasons.append(f"audit_{best.state}")
        elif best.state == "unaudited" and self.topic.verification.require_audit:
            reasons.append("not_audited")
        return (None, reasons) if reasons else (best, [])

    def run(self, generated_at: str) -> dict:
        for doc in self.documents:
            if doc.redactions:
                self.note("redacted", f"{doc.name}：{doc.redactions} 处疑似凭据已脱敏", agent=doc.agent)
        cells = self.collect()
        self.apply_audits(cells)
        entities, verified_total = [], 0
        for entity in self.topic.entities:
            out_fields = {}
            for spec in self.topic.fields:
                groups = cells.get((entity.id, spec.key), [])
                chosen, reasons = self.decide(groups, spec)
                if len(groups) > 1:
                    values = " / ".join(f"「{g.value}」（{'、'.join(sorted(g.agents))}）" for g in groups)
                    outcome = f"采用「{chosen.value}」" if chosen else f"未解决，标为{PENDING}"
                    if spec.type == "number" and any(
                            _same(a, b, spec) for g, h in combinations(groups, 2)
                            for a in g.variants for b in h.variants):
                        outcome += "（部分取值两两在容差内，但与组内最小值相差超出容差，因此未合并）"
                    self.note("conflict", f"取值不一致：{values}；{outcome}", entity.id, spec)
                out_fields[spec.key] = {
                    "status": "verified" if chosen else "pending",
                    "value": chosen.value if chosen else PENDING,
                    "reasons": [REASONS[r] for r in reasons],
                    "sources": list(chosen.sources.values()) if chosen else [],
                    "candidates": [{
                        "value": g.value, "agents": sorted(g.agents), "state": g.state,
                        "sources": list(g.sources.values()), "notes": g.notes} for g in groups],
                }
            done = {k for k, c in out_fields.items() if c["status"] == "verified"}
            verified_total += len(done)
            required = {f.key for f in self.topic.fields if f.required} or set(out_fields)
            status = "verified" if required <= done else "partial" if done else "pending"
            entities.append({"id": entity.id, "name": entity.name, "priority": entity.priority,
                             "tags": list(entity.tags), "note": entity.note, "status": status,
                             "fields": out_fields})
        total = len(self.topic.entities) * len(self.topic.fields)
        return {
            "schema_version": 1, "mode": "entity_audit", "generated_at": generated_at,
            "data_kind": self.data_kind,
            "topic": {"id": self.topic.id, "title": self.topic.title, "description": self.topic.description},
            "priorities": list(self.topic.priorities),
            "fields": [{"key": f.key, "label": f.label, "type": f.type, "required": f.required}
                       for f in self.topic.fields],
            "summary": {
                "entities": len(entities), "cells": total, "verified": verified_total,
                "pending": total - verified_total,
                "conflicts": sum(e["kind"] == "conflict" for e in self.log)},
            "entities": entities, "log": self.log,
        }


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def merge(topic: Topic, documents: list[Document], generated_at: str) -> dict:
    return _Merger(topic, documents).run(generated_at)
