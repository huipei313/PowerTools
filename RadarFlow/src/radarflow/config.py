"""Topic (YAML) loading and strict validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from radarflow import RadarError
from radarflow.secrets import contains_secret
from radarflow.urls import UrlError, safe_url

MODES = ("entity_audit", "daily_radar")
FORMATS = ("markdown", "html", "feishu_card", "feishu_bitable")
FIELD_TYPES = ("text", "url", "number", "date")
_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_DOMAIN = re.compile(r"(?:[a-z0-9_-]+\.)+[a-z0-9-]+")
_MISSING = object()


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    type: str
    required: bool
    hint: str
    min_sources: int
    tolerance_pct: float


@dataclass(frozen=True)
class Entity:
    id: str
    name: str
    priority: str
    tags: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class Verification:
    require_audit: bool
    require_quote: bool
    allowed_domains: tuple[str, ...]
    blocked_domains: tuple[str, ...]


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    domains: tuple[str, ...]


@dataclass(frozen=True)
class KeywordRule:
    tag: str
    any: tuple[str, ...]
    weight: int


@dataclass(frozen=True)
class RadarRules:
    require_audit: bool
    exclude_keywords: tuple[str, ...]
    exclude_domains: tuple[str, ...]
    exclude_title_regex: tuple[re.Pattern, ...]
    history_days: int
    title_similarity: float
    max_items: int
    max_per_source: int
    max_age_days: int
    summary_max_chars: int


@dataclass(frozen=True)
class Topic:
    mode: str
    id: str
    title: str
    description: str
    formats: tuple[str, ...]
    bitable_columns: dict[str, str]
    priorities: tuple[str, ...] = ()
    fields: tuple[Field, ...] = ()
    entities: tuple[Entity, ...] = ()
    verification: Verification | None = None
    sources: tuple[Source, ...] = ()
    keywords: tuple[KeywordRule, ...] = ()
    rules: RadarRules | None = None


class _Loader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys and keeps dates as plain strings."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key = self.construct_object(key_node, deep=True)
            try:
                duplicate = key in seen
                seen.add(key)
            except TypeError:
                raise yaml.constructor.ConstructorError(
                    None, None, "键必须是标量", key_node.start_mark) from None
            if duplicate:
                raise yaml.constructor.ConstructorError(None, None, "重复的键", key_node.start_mark)
        return super().construct_mapping(node, deep)


_Loader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in rules if tag != "tag:yaml.org,2002:timestamp"]
    for first, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


class _Node:
    """A mapping being validated; records errors in a shared list instead of raising."""

    def __init__(self, data: Any, path: str, errors: list[str]):
        self.path, self.errors = path, errors
        self.used: set[str] = set()
        if not isinstance(data, dict):
            errors.append(f"{path or '根节点'}: 应为映射（key: value）")
            data = None
        self.data = data

    def _at(self, key: str) -> str:
        return f"{self.path}.{key}" if self.path else key

    def error(self, key: str, message: str) -> None:
        self.errors.append(f"{self._at(key)}: {message}")

    def _take(self, key: str, default: Any) -> Any:
        self.used.add(key)
        if self.data is None:
            return None if default is _MISSING else default
        value = self.data.get(key)
        if value is None:
            if default is _MISSING:
                self.error(key, "必填")
                return None
            return default
        return value

    def text(self, key: str, default: Any = _MISSING) -> str:
        value = self._take(key, default)
        if value is None:
            return ""
        if not isinstance(value, str) or (default is _MISSING and not value.strip()):
            self.error(key, "应为非空字符串（必要时加引号）")
            return ""
        return " ".join(value.split())

    def slug(self, key: str) -> str:
        before = len(self.errors)
        value = self.text(key)
        if len(self.errors) == before and value and not _SLUG.fullmatch(value):
            self.error(key, "只能用小写字母、数字、- 和 _，且以字母或数字开头，最长 64 字符")
        return value

    def choice(self, key: str, options, default: Any = _MISSING) -> str:
        value = self._take(key, default)
        if value is not None and value not in options:
            self.error(key, f"应为以下之一：{', '.join(options)}")
            return ""
        return value or ""

    def boolean(self, key: str, default: bool) -> bool:
        value = self._take(key, default)
        if not isinstance(value, bool):
            self.error(key, "应为 true 或 false")
            return default
        return value

    def number(self, key: str, default, low, high, *, integer: bool = True):
        value = self._take(key, default)
        kinds = int if integer else (int, float)
        if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
            self.error(key, f"应为 {low}~{high} 的{'整数' if integer else '数值'}")
            return default
        return value

    def strings(self, key: str, *, required: bool = False) -> tuple[str, ...]:
        value = self._take(key, _MISSING if required else [])
        if value is None:
            return ()
        if (not isinstance(value, list) or (required and not value)
                or not all(isinstance(v, str) and v.strip() for v in value)):
            self.error(key, "应为非空字符串列表（数字或 yes/no 等请加引号）")
            return ()
        return tuple(v.strip() for v in value)

    def domains(self, key: str) -> tuple[str, ...]:
        values = tuple(v.lower().removeprefix("www.") for v in self.strings(key))
        if not all(_DOMAIN.fullmatch(v) for v in values):
            self.error(key, "只写域名，例如 docs.vendor.com（不含 https:// 和路径）")
        return values

    def child(self, key: str) -> "_Node":
        return _Node(self._take(key, {}), self._at(key), self.errors)

    def children(self, key: str) -> list["_Node"]:
        value = self._take(key, _MISSING)
        if value is None:
            return []
        if not isinstance(value, list) or not value:
            self.error(key, "应为非空列表")
            return []
        return [_Node(v, f"{self._at(key)}[{i}]", self.errors) for i, v in enumerate(value)]

    def done(self) -> None:
        for key in self.data or {}:
            if key not in self.used:
                self.error(str(key), "未知配置项")


def _unique(items, attr: str, path: str, errors: list[str]) -> None:
    seen = set()
    for item in items:
        value = getattr(item, attr)
        if value and value in seen:
            errors.append(f"{path}: {attr} 重复：{value}")
        seen.add(value)


def _entity_audit(root: _Node, errors: list[str]) -> dict[str, Any]:
    priorities = root.strings("priorities") or ("高", "中", "低")
    check = root.child("verification")
    default_min = check.number("min_sources", 1, 1, 10)
    verification = Verification(
        require_audit=check.boolean("require_audit", True),
        require_quote=check.boolean("require_quote", False),
        allowed_domains=check.domains("allowed_domains"),
        blocked_domains=check.domains("blocked_domains"),
    )
    check.done()

    fields = []
    for node in root.children("fields"):
        kind = node.choice("type", FIELD_TYPES, "text")
        fields.append(Field(
            key=node.slug("key"),
            label=node.text("label"),
            type=kind,
            required=node.boolean("required", True),
            hint=node.text("hint", ""),
            min_sources=node.number("min_sources", default_min, 1, 10),
            tolerance_pct=node.number("tolerance_pct", 0, 0, 50, integer=False),
        ))
        if fields[-1].tolerance_pct and kind != "number":
            node.error("tolerance_pct", "仅适用于 type: number")
        node.done()

    entities = []
    for node in root.children("entities"):
        entities.append(Entity(
            id=node.slug("id"),
            name=node.text("name"),
            priority=node.choice("priority", priorities, priorities[len(priorities) // 2]),
            tags=node.strings("tags"),
            note=node.text("note", ""),
        ))
        node.done()
    _unique(fields, "key", "fields", errors)
    _unique(entities, "id", "entities", errors)
    return dict(priorities=priorities, fields=tuple(fields), entities=tuple(entities),
                verification=verification)


def _daily_radar(root: _Node, errors: list[str]) -> dict[str, Any]:
    sources = []
    for node in root.children("sources"):
        url = node.text("url")
        try:
            url = safe_url(url, allow_reserved=True) if url else ""
        except UrlError as exc:
            node.error("url", str(exc))
        sources.append(Source(node.slug("id"), node.text("name"), url, node.domains("domains")))
        node.done()
    _unique(sources, "id", "sources", errors)

    keywords = []
    for node in root.children("keywords"):
        keywords.append(KeywordRule(
            node.text("tag"), node.strings("any", required=True), node.number("weight", 1, 1, 100)))
        node.done()
    _unique(keywords, "tag", "keywords", errors)

    exclude, dedup, limits = root.child("exclude"), root.child("dedup"), root.child("limits")
    check = root.child("verification")
    patterns = []
    for i, raw in enumerate(exclude.strings("title_regex")):
        try:
            patterns.append(re.compile(raw, re.IGNORECASE))
        except re.error:
            exclude.error(f"title_regex[{i}]", "正则表达式无效")
    rules = RadarRules(
        require_audit=check.boolean("require_audit", False),
        exclude_keywords=exclude.strings("keywords"),
        exclude_domains=exclude.domains("domains"),
        exclude_title_regex=tuple(patterns),
        history_days=dedup.number("history_days", 30, 1, 3650),
        title_similarity=dedup.number("title_similarity", 0.9, 0.5, 1, integer=False),
        max_items=limits.number("max_items", 10, 1, 100),
        max_per_source=limits.number("max_per_source", 100, 1, 100),
        max_age_days=limits.number("max_age_days", 7, 1, 3650),
        summary_max_chars=limits.number("summary_max_chars", 80, 20, 500),
    )
    for node in (exclude, dedup, limits, check):
        node.done()
    return dict(sources=tuple(sources), keywords=tuple(keywords), rules=rules)


def _has_secret(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_has_secret(k) or _has_secret(v) for k, v in value.items())
    if isinstance(value, list):
        return any(map(_has_secret, value))
    return isinstance(value, str) and contains_secret(value)


def parse_topic(data: Any) -> Topic:
    errors: list[str] = []
    if _has_secret(data):
        raise RadarError("配置中检测到疑似凭据（Webhook / Token / Key）。请移除：主题配置不得包含任何密钥。")
    root = _Node(data, "", errors)
    root.number("schema_version", 1, 1, 1)
    mode = root.choice("mode", MODES)
    head = root.child("topic")
    topic_id, title, description = head.slug("id"), head.text("title"), head.text("description", "")
    head.done()

    output = root.child("output")
    formats = output.strings("formats") or FORMATS
    if any(f not in FORMATS for f in formats):
        output.error("formats", f"只支持：{', '.join(FORMATS)}")
    columns = output._take("bitable_columns", {})
    if not isinstance(columns, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in columns.items()):
        output.error("bitable_columns", "应为 内部列名: 多维表格列名 的映射")
        columns = {}
    output.done()

    specific: dict[str, Any] = {}
    if mode:
        specific = (_entity_audit if mode == "entity_audit" else _daily_radar)(root, errors)
        root.done()
    if not errors:
        from radarflow.render.feishu import bitable_keys

        topic = Topic(mode, topic_id, title, description, tuple(dict.fromkeys(formats)), columns, **specific)
        known = bitable_keys(topic)
        errors += [f"output.bitable_columns.{k}: 未知内部列名，可用：{', '.join(known)}"
                   for k in columns if k not in known]
        names = [columns.get(k, v) for k, v in known.items()]
        if len(set(names)) != len(names):
            errors.append("output.bitable_columns: 多维表格列名重复（含字段 label 与内置列重名）")
        if not errors:
            return topic
    raise RadarError(*errors)


def load_topic(path: Path) -> Topic:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise RadarError(f"{path}: 无法读取（{type(exc).__name__}）") from None
    try:
        data = yaml.load(text, Loader=_Loader)
    except yaml.YAMLError as exc:
        # str(exc) quotes the offending line, which could contain a credential.
        mark = getattr(exc, "problem_mark", None)
        where = f"第 {mark.line + 1} 行第 {mark.column + 1} 列" if mark else "位置未知"
        raise RadarError(f"{path}: YAML 语法错误，{where}") from None
    try:
        return parse_topic(data)
    except RadarError as exc:
        raise RadarError(*(f"{path.name}: {m}" for m in exc.messages)) from None
