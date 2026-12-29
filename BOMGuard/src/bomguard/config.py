"""rules.yaml / rails.yaml 的加载、合并与校验。"""

from __future__ import annotations

import copy
import difflib
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from .model import BomGuardError, Severity
from .packages import size_in_text

# 这些节点的子键由用户自由命名，不按默认配置校验键名。
_OPEN_PATHS = {"component_kinds"}
_SEVERITIES = {s.value for s in Severity if s is not Severity.GREEN} | {"off"}
_CUSTOM_FIELDS = {
    "refdes", "value", "package", "mpn", "supplier_part", "manufacturer",
    "description", "voltage_rating", "current_rating",
}


@dataclass
class NetLimit:
    name: str
    voltage_min: float | None = None
    voltage_max: float | None = None
    current_max: float | None = None


@dataclass
class ComponentLimit:
    voltage_max: float | None = None
    current_max: float | None = None
    rated_voltage: float | None = None
    rated_current: float | None = None
    rated_power: float | None = None


@dataclass
class Rails:
    nets: dict[str, NetLimit] = field(default_factory=dict)
    components: dict[str, ComponentLimit] = field(default_factory=dict)


class _Loader(yaml.SafeLoader):
    """拒绝重复键：默认行为是静默保留最后一个，电压上限可能因此被悄悄改小。"""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if isinstance(key_node, yaml.ScalarNode) and key_node.tag != "tag:yaml.org,2002:merge":
                if key_node.value in seen:
                    raise yaml.constructor.ConstructorError(
                        None, None, f"键 {key_node.value!r} 重复", key_node.start_mark
                    )
                seen.add(key_node.value)
        return super().construct_mapping(node, deep)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise BomGuardError(f"无法读取配置 {path}：{exc}") from exc
    try:
        data = yaml.load(text, Loader=_Loader)  # noqa: S506  _Loader 继承自 SafeLoader
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise BomGuardError(f"配置 {path} 不是合法的 YAML：{exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise BomGuardError(f"配置 {path} 的顶层必须是键值映射")
    if data.get("version", 1) != 1:
        raise BomGuardError(f"配置 {path} 的 version 为 {data['version']!r}，当前只支持 1")
    return data


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e15


def _type_name(value: Any) -> str:
    return {dict: "映射", list: "列表", str: "文本", bool: "布尔值", int: "数字", float: "数字"}.get(type(value), "空值")


def _compatible(default: Any, value: Any) -> bool:
    if default is None or value is None:
        return default is None
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return _is_number(value)
    return isinstance(value, type(default))


def _merge(default: dict[str, Any], user: dict[str, Any], path: str) -> dict[str, Any]:
    result = copy.deepcopy(default)
    for key, value in user.items():
        where = f"{path}.{key}" if path else str(key)
        if path in _OPEN_PATHS:
            result[str(key)] = value
            continue
        if key not in default:
            hint = difflib.get_close_matches(str(key), [str(k) for k in default], n=1)
            raise BomGuardError(f"未知配置项 {where}" + (f"，是否想写 {hint[0]}？" if hint else ""))
        if path.endswith(".severity"):
            # YAML 1.1 会把不带引号的 off 解析成 False。
            value = "off" if value is False else value
            if not isinstance(value, str) or value not in _SEVERITIES:
                raise BomGuardError(f"{where} 只能是 {' / '.join(sorted(_SEVERITIES))}，当前为 {value!r}")
        if not _compatible(default[key], value):
            raise BomGuardError(f"{where} 应为{_type_name(default[key])}，当前为 {value!r}")
        both = isinstance(value, dict) and isinstance(default[key], dict)
        result[key] = _merge(default[key], value, where) if both else value
    return result


def _string_list(value: Any, where: str) -> None:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise BomGuardError(f"{where} 应为文本列表")


def _regex(pattern: Any, where: str) -> None:
    if not isinstance(pattern, str):
        raise BomGuardError(f"{where} 应为文本形式的正则表达式")
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError) as exc:
        raise BomGuardError(f"{where} 不是合法的正则表达式：{exc}") from exc


def _known_keys(item: dict[Any, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(str(key) for key in item if key not in allowed)
    if unknown:
        raise BomGuardError(f"{where} 含未知字段：{', '.join(unknown)}")


def _check_patterns(patterns: list[Any], where: str) -> None:
    for index, item in enumerate(patterns):
        here = f"{where}[{index}]"
        if not isinstance(item, dict):
            raise BomGuardError(f"{here} 应为映射")
        _known_keys(item, {"id", "kind", "regex", "code", "multipliers", "voltages", "sizes", "confidence", "same_kind"}, here)
        for key in ("id", "kind", "regex"):
            if not isinstance(item.get(key), str):
                raise BomGuardError(f"{here} 缺少文本字段 {key}")
        if item["kind"] not in ("resistor", "capacitor"):
            raise BomGuardError(f"{here}.kind 只能是 resistor 或 capacitor")
        if str(item.get("code", "auto")) not in ("auto", "digits", "marked"):
            raise BomGuardError(f"{here}.code 只能是 auto / digits / marked")
        if str(item.get("confidence", "high")) not in ("high", "low"):
            raise BomGuardError(f"{here}.confidence 只能是 high 或 low")
        if not isinstance(item.get("same_kind", False), bool):
            raise BomGuardError(f"{here}.same_kind 应为布尔值")
        _regex(item["regex"], f"{here}.regex")
        if "code" not in re.compile(item["regex"]).groupindex:
            raise BomGuardError(f"{here}.regex 必须包含命名分组 (?P<code>...)")
        if "sizes" in item:
            sizes = item["sizes"]
            # 不加引号的 06 会被 YAML 读成数字 6，规则就再也匹配不上。
            if not isinstance(sizes, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and size_in_text(v) == v for k, v in sizes.items()
            ):
                raise BomGuardError(f"{here}.sizes 应为“代码: 英制贴片尺寸”映射，两边都加引号，例如 '10': '0603'")
            if "size" not in re.compile(item["regex"]).groupindex:
                raise BomGuardError(f"{here} 写了 sizes，但 regex 没有命名分组 (?P<size>...)")
        for key in ("multipliers", "voltages"):
            table = item.get(key, {})
            if not isinstance(table, dict) or not all(_is_number(v) for v in table.values()):
                raise BomGuardError(f"{here}.{key} 应为“代码: 数字”映射")
            item[key] = {str(k): float(v) for k, v in table.items()}


def _check_custom(rules: list[Any]) -> None:
    for index, item in enumerate(rules):
        here = f"custom_rules[{index}]"
        if not isinstance(item, dict):
            raise BomGuardError(f"{here} 应为映射")
        _known_keys(item, {"id", "message", "severity", "when", "require", "forbid"}, here)
        for key in ("id", "message"):
            if not isinstance(item.get(key), str):
                raise BomGuardError(f"{here} 缺少文本字段 {key}")
        if str(item.get("severity", "yellow")) not in _SEVERITIES - {"off"}:
            raise BomGuardError(f"{here}.severity 只能是 red / yellow / info")
        if not item.get("require") and not item.get("forbid"):
            raise BomGuardError(f"{here} 至少需要 require 或 forbid")
        for section in ("when", "require", "forbid"):
            conditions = {} if item.get(section) is None else item[section]
            if not isinstance(conditions, dict):
                raise BomGuardError(f"{here}.{section} 应为“字段: 正则”映射")
            for name, pattern in conditions.items():
                if name not in _CUSTOM_FIELDS:
                    raise BomGuardError(f"{here}.{section} 含未知字段 {name}")
                _regex(pattern, f"{here}.{section}.{name}")


def _validate(config: dict[str, Any]) -> None:
    for name in ("sheet", "board", "encoding", "delimiter"):
        if not isinstance(config["input"][name], (str, type(None))):
            raise BomGuardError(f"input.{name} 应为文本或 null，数字请加引号")
    delimiter = config["input"]["delimiter"]
    if delimiter is not None and (len(delimiter) != 1 or delimiter in '\r\n" '):
        raise BomGuardError("input.delimiter 必须是单个字符，Tab 请写成 \"\\t\"")
    for name, aliases in config["input"]["columns"].items():
        _string_list(aliases, f"input.columns.{name}")
    for name, aliases in config["input"]["epro2_attributes"].items():
        _string_list(aliases, f"input.epro2_attributes.{name}")
    for name in ("dnp_values", "not_dnp_values", "populate_values", "not_populate_values",
                 "dnp_markers", "dnp_ambiguous_markers", "dnp_ambiguous_prefixes"):
        _string_list(config["input"][name], f"input.{name}")
    for name, prefixes in config["component_kinds"].items():
        _string_list(prefixes, f"component_kinds.{name}")
    _string_list(config["ignore_prefixes"], "ignore_prefixes")
    _string_list(config["rules"]["R2"]["placeholder_values"], "rules.R2.placeholder_values")
    _regex(config["rules"]["R2"]["supplier_part_regex"], "rules.R2.supplier_part_regex")
    r1, r3 = config["rules"]["R1"], config["rules"]["R3"]
    if not 0 <= r1["tolerance"] <= 0.1:
        raise BomGuardError("rules.R1.tolerance 是相对比例，应在 0 到 0.1 之间（1% 写作 0.01）")
    for key in ("part_number_patterns", "extra_part_number_patterns"):
        _check_patterns(r1[key], f"rules.R1.{key}")
    for index, item in enumerate(r3["capacitor_classes"]):
        here = f"rules.R3.capacitor_classes[{index}]"
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("name", "match")):
            raise BomGuardError(f"{here} 应为含 name 和 match 的映射")
        _known_keys(item, {"name", "match", "yellow_above", "red_above"}, here)
        _regex(item["match"], f"{here}.match")
        _thresholds(item, here)
    for name in ("capacitor", "resistor_power", "fuse_current", "fuse_voltage", "other"):
        _thresholds(r3[name], f"rules.R3.{name}")
    _check_custom(config["custom_rules"])


def _thresholds(item: dict[str, Any], where: str) -> None:
    yellow, red = item.get("yellow_above"), item.get("red_above")
    valid = all(_is_number(v) and v > 0 for v in (yellow, red))
    if not valid or yellow > red:
        raise BomGuardError(f"{where} 需要满足 0 < yellow_above <= red_above")


def default_rules_text() -> str:
    return (resources.files("bomguard") / "default_rules.yaml").read_text(encoding="utf-8")


def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    """读取内置默认规则，并把用户文件中的项目覆盖上去。"""
    config = yaml.safe_load(default_rules_text())
    if path is not None:
        config = _merge(config, _read_yaml(Path(path)), "")
    _validate(config)
    return config


def _numbers(raw: Any, allowed: tuple[str, ...], where: str) -> dict[str, float]:
    if not isinstance(raw, dict):
        raise BomGuardError(f"{where} 应为映射，例如 {{ {allowed[0]}: 5.0 }}")
    result = {}
    for key, value in raw.items():
        if key not in allowed:
            raise BomGuardError(f"{where} 含未知字段 {key}，可用：{', '.join(allowed)}")
        if not _is_number(value):
            raise BomGuardError(f"{where}.{key} 应为数字（单位 V、A 或 W，不写单位），当前为 {str(value)[:40]}")
        if key not in ("voltage_min", "voltage_max") and value < 0:
            raise BomGuardError(f"{where}.{key} 不能为负数")
        if key.startswith("rated_") and value == 0:
            raise BomGuardError(f"{where}.{key} 必须大于 0")
        result[key] = float(value)
    return result


def _name(key: Any, where: str) -> str:
    if not isinstance(key, str):
        raise BomGuardError(f"{where} 中的名称 {key!r} 被 YAML 解析成了非文本，请加引号")
    return key.strip().upper()


def _add(table: dict[str, Any], name: str, value: Any, where: str) -> None:
    if name in table:
        raise BomGuardError(f"{where} 中的 {name} 重复定义（名称不区分大小写）")
    table[name] = value


def load_rails(path: str | Path) -> Rails:
    data = _read_yaml(Path(path))
    unknown = set(data) - {"version", "ground_nets", "nets", "components"}
    if unknown:
        raise BomGuardError(f"rails 配置含未知字段：{', '.join(map(str, sorted(unknown, key=str)))}")
    rails = Rails()
    grounds = [] if data.get("ground_nets") is None else data["ground_nets"]
    _string_list(grounds, "ground_nets")
    for name in grounds:
        _add(rails.nets, _name(name, "ground_nets"), NetLimit(name, 0.0, 0.0), "ground_nets")
    for section in ("nets", "components"):
        if not isinstance(data.get(section), (dict, type(None))):
            raise BomGuardError(f"rails 配置的 {section} 应为映射")
    for key, raw in (data.get("nets") or {}).items():
        values = _numbers(raw, ("voltage_max", "voltage_min", "current_max"), f"nets.{key}")
        low, high = values.get("voltage_min"), values.get("voltage_max")
        if low is not None or high is not None:
            # 未写的一端按 0V 计，覆盖上电与掉电状态。
            low = min(0.0, high) if low is None else low
            high = max(0.0, low) if high is None else high
            if low > high:
                raise BomGuardError(f"nets.{key} 的 voltage_min 大于 voltage_max")
        _add(rails.nets, _name(key, "nets"), NetLimit(str(key), low, high, values.get("current_max")), "nets")
    for key, raw in (data.get("components") or {}).items():
        allowed = ("voltage_max", "current_max", "rated_voltage", "rated_current", "rated_power")
        values = _numbers(raw, allowed, f"components.{key}")
        if "voltage_max" in values:
            values["voltage_max"] = abs(values["voltage_max"])
        _add(rails.components, _name(key, "components"), ComponentLimit(**values), "components")
    return rails
