"""Mode B: filter, deduplicate, rank and cap candidate items into three-line cards."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from radarflow import PENDING, RadarError
from radarflow.audit import VERDICTS, parse_date
from radarflow.config import KeywordRule, Topic
from radarflow.inputs import Document, data_kind, read_json
from radarflow.urls import UrlError, canonical_key, host_matches, host_of, safe_url

DROP_REASONS = {
    "bad_record": "记录格式无效",
    "unknown_source": "不在关注源列表",
    "bad_url": "缺少有效原文链接",
    "off_domain": "链接不属于该关注源域名",
    "audit_rejected": "交叉审核未通过",
    "audit_split": "审核意见相互矛盾",
    "excluded": "命中排除规则",
    "no_keyword": "未命中关键词",
    "too_old": "超出时间窗口",
    "future_date": "发布日期在未来",
    "seen_before": "历史已推送",
    "duplicate": "本批重复",
    "over_limit": "超出条数上限",
}


_NUMBERS = re.compile(r"\d+|[〇零一二两三四五六七八九十百千]+")


def matches_keyword(text: str, keyword: str) -> bool:
    text, keyword = (unicodedata.normalize("NFKC", s).casefold() for s in (text, keyword))
    # "AI" must not hit "maintain" nor "5G" hit "15G", but "STM32" should hit "STM32H7". CJK has no boundaries.
    def same_class(char: str) -> str:
        return "[a-z]" if re.match("[a-z]", char) else "[0-9]" if re.match("[0-9]", char) else ""
    left, right = same_class(keyword[0]), same_class(keyword[-1])
    left, right = left and f"(?<!{left})", right and f"(?!{right})"
    return re.search(left + re.escape(keyword) + right, text) is not None


def _title_key(title: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", title).casefold() if c.isalnum())


def similar_titles(a: str, b: str, threshold: float) -> bool:
    # "v1.2 released" / "v1.3 released" or 第一期 / 第二期 are near-identical strings but different news.
    a, b = (unicodedata.normalize("NFKC", t) for t in (a, b))
    if _NUMBERS.findall(a) != _NUMBERS.findall(b):
        return False
    key_a, key_b = _title_key(a), _title_key(b)
    if not key_a or not key_b:
        return False
    return key_a == key_b or SequenceMatcher(None, key_a, key_b, autojunk=False).ratio() >= threshold


def _line(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _published(value: Any) -> date | None:
    text = _line(value)
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass
    try:
        # A month without a day stays unknown: parse_date returns YYYY-MM, which fails here.
        return date.fromisoformat(parse_date(text))
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).date()  # RSS pubDate, e.g. "Fri, 09 Jan 2026 08:00:00 GMT"
    except (ValueError, TypeError, IndexError, OverflowError):
        return None


class History:
    def __init__(self, topic_id: str, path: Path | None):
        self.topic_id, self.path = topic_id, path
        self.entries: list[dict] = []
        if path is None or not path.exists():
            return
        raw = read_json(path)
        if not isinstance(raw, dict) or raw.get("topic") != topic_id or not isinstance(raw.get("entries"), list):
            raise RadarError(f"{path}: 不是主题「{topic_id}」的去重历史文件")
        for entry in raw["entries"]:
            if (not isinstance(entry, dict) or not isinstance(entry.get("key"), str)
                    or not isinstance(entry.get("title"), str) or _published(entry.get("date")) is None):
                raise RadarError(f"{path}: 历史条目格式无效，请修复或删除该文件后重试")
            self.entries.append(entry)

    def active(self, today: date, days: int) -> list[dict]:
        oldest = today - timedelta(days=days)
        return [e for e in self.entries if _published(e["date"]) >= oldest]

    def commit(self, cards: list[dict], today: date, days: int, kind: str) -> None:
        entries = self.active(today, days)
        entries += [{"key": c["key"], "title": c["title"], "date": today.isoformat(), "data_kind": kind}
                    for c in cards]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps({"schema_version": 1, "topic": self.topic_id, "entries": entries},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        os.replace(temp, self.path)


def _match(rules: tuple[KeywordRule, ...], text: str) -> list[KeywordRule]:
    hits = [r for r in rules if any(matches_keyword(text, k) for k in r.any)]
    return sorted(hits, key=lambda r: -r.weight)


def _url_key(record: Any) -> str | None:
    try:
        return canonical_key(safe_url(record.get("url"), allow_reserved=True)) if isinstance(record, dict) else None
    except UrlError:
        return None


def _verdicts(documents: list[Document]) -> tuple[dict[str, tuple[set[str], list[str]]], list[str]]:
    """Verdicts and reasons per item, plus a log of the audit records that were ignored."""
    collectors: dict[str | None, set[str]] = {}
    for doc in documents:
        for record in doc.records if doc.kind == "radar" else []:
            collectors.setdefault(_url_key(record), set()).add(doc.agent)
    out: dict[str, tuple[set[str], list[str]]] = {}
    ignored: list[str] = []
    for doc in documents:
        for index, record in enumerate(doc.records if doc.kind == "audit" else []):
            key = _url_key(record)
            if key is None:
                problem = "缺少有效 URL"
            elif record.get("verdict") not in VERDICTS:
                problem = "verdict 无效"
            elif key not in collectors:
                problem = "审核的链接不在采集结果中"
            elif doc.agent in collectors[key]:
                problem = "采集者不能审核自己提交的条目"
            else:
                verdicts, reasons = out.setdefault(key, (set(), []))
                verdicts.add(record["verdict"])
                label = {"confirmed": "确认", "rejected": "否决", "uncertain": "无法确认"}[record["verdict"]]
                reason = _line(record.get("reason"))
                reasons.append(f"{doc.agent} {label}" + (f"：{reason}" if reason else ""))
                continue
            ignored.append(f"{doc.name} records[{index}]（{doc.agent}）：{problem}，已忽略该审核")
    return out, ignored


def build(topic: Topic, documents: list[Document], generated_at: str, today: date, history: History) -> dict:
    rules = topic.rules
    kind = data_kind(documents)
    sources = {s.id: s for s in topic.sources}
    order = {s.id: i for i, s in enumerate(topic.sources)}
    verdicts, ignored_audits = _verdicts(documents)
    candidates, dropped, total = [], [], 0

    def drop(reason: str, title: str = "", url: str = "", source: str = "", detail: str = "") -> None:
        dropped.append({"reason": DROP_REASONS[reason], "code": reason, "title": title or "（无标题）",
                        "url": url, "source": source, "detail": detail})

    for doc in documents:
        for record in doc.records if doc.kind == "radar" else []:
            total += 1
            title = _line(record.get("title")) if isinstance(record, dict) else ""
            if not title:
                drop("bad_record", detail=doc.name)
                continue
            source = sources.get(record["source"]) if isinstance(record.get("source"), str) else None
            if source is None:
                drop("unknown_source", title)
                continue
            try:
                url = safe_url(record.get("url"), allow_reserved=kind == "mock")
            except UrlError as exc:
                drop("bad_url", title, source=source.name, detail=str(exc))
                continue
            host, key = host_of(url), canonical_key(url)
            info = dict(title=title, url=url, source=source.name)
            if source.domains and not host_matches(host, source.domains):
                drop("off_domain", **info, detail=host)
                continue
            audit, reasons = verdicts.get(key, (set(), []))
            if "rejected" in audit:
                drop("audit_split" if "confirmed" in audit else "audit_rejected", **info, detail="；".join(reasons))
                continue
            summary = _line(record.get("summary"))
            text = f"{title}\n{summary}"
            excluded = next((k for k in rules.exclude_keywords if matches_keyword(text, k)), None)
            if excluded is None and host_matches(host, rules.exclude_domains):
                excluded = host
            if excluded is None:
                excluded = next((p.pattern for p in rules.exclude_title_regex if p.search(title)), None)
            if excluded is not None:
                drop("excluded", **info, detail=excluded)
                continue
            hits = _match(topic.keywords, text)
            if not hits:
                drop("no_keyword", **info)
                continue
            published = _published(record.get("published_at"))
            # One day of slack absorbs time-zone differences.
            if published and published > today + timedelta(days=1):
                drop("future_date", **info, detail=published.isoformat())
                continue
            if published and published < today - timedelta(days=rules.max_age_days):
                drop("too_old", **info, detail=published.isoformat())
                continue
            trusted = "uncertain" not in audit and ("confirmed" in audit or not rules.require_audit)
            candidates.append({
                **info, "key": key, "source_id": source.id, "tag": hits[0].tag,
                "tags": [h.tag for h in hits], "score": sum(h.weight for h in hits),
                "published_at": published.isoformat() if published else PENDING,
                "summary": _clip(summary, rules.summary_max_chars) if summary and trusted else PENDING,
            })

    candidates.sort(key=lambda c: (
        -c["score"], c["summary"] == PENDING, -(date.fromisoformat(c["published_at"]).toordinal() if c["published_at"] != PENDING else 0),
        order[c["source_id"]], c["key"]))

    # Entries from mock runs must never hide real news, and vice versa.
    past = [e for e in history.active(today, rules.history_days) if e.get("data_kind", kind) == kind]
    past_keys = {e["key"] for e in past}
    cards: list[dict] = []
    unique: list[dict] = []
    per_source: Counter = Counter()
    for item in candidates:
        info = {k: item[k] for k in ("title", "url", "source")}
        if item["key"] in past_keys or any(
                similar_titles(item["title"], e["title"], rules.title_similarity) for e in past):
            drop("seen_before", **info)
            continue
        twin = next((u for u in unique if u["key"] == item["key"]
                     or similar_titles(item["title"], u["title"], rules.title_similarity)), None)
        if twin:
            drop("duplicate", **info, detail=f"与「{twin['title']}」重复")
            continue
        if len(cards) >= rules.max_items or per_source[item["source_id"]] >= rules.max_per_source:
            drop("over_limit", **info)
            continue
        # Only selected items block their twins; one cut by max_per_source must not hide another source's copy.
        unique.append(item)
        per_source[item["source_id"]] += 1
        date_note = f"（发布日期{PENDING}）" if item["published_at"] == PENDING else ""
        item["lines"] = [f"【{item['tag']}】{item['title']}", item["summary"] + date_note, item["url"]]
        cards.append(item)

    counts = Counter(d["reason"] for d in dropped)
    return {
        "schema_version": 1, "mode": "daily_radar", "generated_at": generated_at, "data_kind": kind,
        "topic": {"id": topic.id, "title": topic.title, "description": topic.description},
        "summary": {"candidates": total, "cards": len(cards), "dropped": len(dropped),
                    "dropped_by_reason": dict(counts),
                    "redactions": sum(d.redactions for d in documents)},
        "cards": cards, "dropped": dropped, "ignored_audits": ignored_audits,
    }
