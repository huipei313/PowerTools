"""R1：图面阻容值、封装尺寸、耐压与厂家料号、商品描述的语义一致性。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..model import Component, Finding, Severity
from ..packages import chip_size, size_in_text
from ..partnumber import decode_from_description, decode_part
from ..values import (
    CAPACITOR, RESISTOR, Nominal, bare_number, find_values, find_voltages, format_value, parse_nominal, same_value,
    second_reading,
)
from . import Context, check_rule, severity_of


@dataclass
class _Evidence:
    source: str
    kind: str
    values: list[float]
    confident: bool = True
    either: bool = False  # values 是同一写法的几种读法，命中任一即可


def _collect(component: Component, kind: str, patterns: list[dict]) -> list[_Evidence]:
    evidence = []
    decoded = decode_part(component.mpn, patterns, kind)
    if decoded:
        evidence.append(
            _Evidence(
                f"厂家料号 {component.mpn}（规则 {decoded.pattern}，编码 {decoded.code}）",
                decoded.kind, [decoded.value], decoded.confident,
            )
        )
    else:
        decoded = decode_from_description(component.description, patterns)
        if decoded:
            evidence.append(
                _Evidence(f"描述中的料号（规则 {decoded.pattern}，编码 {decoded.code}）", decoded.kind, [decoded.value])
            )
    described = find_values(component.description, kind)
    if described:
        factor = second_reading(component.description, kind) if len(described) == 1 else None
        if factor:
            described.append(described[0] * factor)
        evidence.append(_Evidence("商品描述", kind, described, bool(factor) or len(described) == 1, bool(factor)))
    return evidence


def _compare(nominal: Nominal, kind: str, item: _Evidence, tolerance: float) -> str:
    if item.kind != kind:
        return "kind_mismatch"
    matched = sum(same_value(nominal.primary, v, tolerance) for v in item.values)
    if matched == len(item.values) or (matched and item.either):
        return "match"
    if matched:
        return "partial"
    if any(same_value(alt, v, tolerance) for alt in nominal.alternatives for v in item.values):
        return "ambiguous_value"
    return "value_mismatch" if item.confident else "low_confidence_mismatch"


_TEXT = {
    "kind_mismatch": "类别不符",
    "match": "一致",
    "ambiguous_value": "仅按另一种读法一致",
    "value_mismatch": "不一致",
    "low_confidence_mismatch": "疑似不一致",
}


def _check(component: Component, kind: str, context: Context) -> Finding | None:
    options = context.config["rules"]["R1"]
    patterns = options["extra_part_number_patterns"] + options["part_number_patterns"]
    label = "电阻" if kind == RESISTOR else "电容"
    other = CAPACITOR if kind == RESISTOR else RESISTOR

    def finding(check: str, message: str, details: dict[str, str]) -> Finding | None:
        severity = severity_of(options, check)
        return Finding("R1", check, severity, component.refdes, message, details) if severity else None

    evidence = _collect(component, kind, patterns)
    details = {
        item.source: "、".join(format_value(v, item.kind) for v in item.values) for item in evidence
    }
    wrong_kind = [item for item in evidence if item.kind != kind]
    if wrong_kind:
        found = "电容" if kind == RESISTOR else "电阻"
        return finding("kind_mismatch", f"位号是{label}，但{wrong_kind[0].source}是{found}料号", details)

    nominal = None if decode_part(component.value, patterns, confident_only=True) else parse_nominal(component.value, kind)
    if nominal is None:
        if component.value and find_values(component.value, other):
            return finding("kind_mismatch", f"位号是{label}，但标称值 {component.value!r} 的单位属于另一类器件", details)
        reason = f"标称值 {component.value!r} 无法解析为{label}数值" if component.value else "标称值为空"
        return finding("unverified", f"{reason}，未核对", details)
    details = {"图面标称值": f"{component.value} → {format_value(nominal.primary, kind)}", **details}
    if not evidence:
        reason = "料号编码规则未收录，且描述中没有数值" if component.mpn else "没有可用于核对的料号或描述"
        return finding("unverified", f"{reason}，未核对", details)

    outcomes = [(_compare(nominal, kind, item, options["tolerance"]), item) for item in evidence]
    enabled = [(severity_of(options, o), o, i) for o, i in outcomes
               if o not in ("match", "partial") and severity_of(options, o)]
    if enabled:
        _, outcome, item = min(enabled, key=lambda entry: entry[0].rank)
        actual = "、".join(format_value(v, item.kind) for v in item.values)
        message = f"图面 {format_value(nominal.primary, kind)} 与{item.source}的 {actual} {_TEXT[outcome]}"
        return finding(outcome, message, details)
    if any(o == "match" for o, _ in outcomes):
        checked = "、".join("商品描述" if i.source == "商品描述" else "料号" for o, i in outcomes if o == "match")
        return Finding("R1", "match", Severity.GREEN, component.refdes,
                       f"图面 {format_value(nominal.primary, kind)} 与{checked}一致", details)
    if any(o == "partial" for o, _ in outcomes):
        return finding("unverified", "商品描述含多个数值，只有部分与图面一致，未核对", details)
    return None


def _check_fit(component: Component, kind: str, context: Context) -> list[Finding]:
    """值对得上但焊不上、或耐压不够的器件。"""
    options = context.config["rules"]["R1"]
    patterns = options["extra_part_number_patterns"] + options["part_number_patterns"]
    decoded = decode_part(component.mpn, patterns, kind) or decode_from_description(component.description, patterns)
    if decoded and decoded.kind != kind:
        return []
    findings = []

    def report(check: str, message: str, details: dict[str, str]) -> None:
        severity = severity_of(options, check)
        if severity:
            findings.append(Finding("R1", check, severity, component.refdes, message, details))

    footprint = chip_size(component.package)
    size, source = (decoded.size, "料号") if decoded and decoded.size else (size_in_text(component.description), "商品描述")
    if footprint and size and footprint != size:
        report("package_mismatch" if source == "料号" else "package_doubtful",
               f"封装是 {footprint}，但{source}对应 {size}，{'焊盘不匹配' if source == '料号' else '请确认焊盘是否匹配'}",
               {"封装": component.package, source: component.mpn if source == "料号" and component.mpn else component.description})

    texts = (component.value, component.voltage_rating, component.description)
    if kind == CAPACITOR and not any(re.search(r"AC\s*\d|V\s*AC", text, re.I) for text in texts):  # 交直流额定值不可直接比
        column = find_voltages(component.voltage_rating) or bare_number(component.voltage_rating)
        described = find_voltages(component.description)
        drawn = find_voltages(component.value)
        actual = [("料号", decoded.voltage)] if decoded and decoded.voltage else []
        actual += [("商品描述", described[0])] if len(described) == 1 else []
        actual += [("耐压列", column[0])] if drawn and len(column) == 1 else []
        required = max(drawn or column, default=0)
        if actual:
            origin, lowest = min(actual, key=lambda item: item[1])
            if lowest < required * (1 - options["tolerance"]):
                report("voltage_below_nominal", f"图面要求耐压 {required:g}V，但{origin}只有 {lowest:g}V",
                       {"图面要求": f"{required:g}V", **{name: f"{volts:g}V" for name, volts in actual}})
    return findings


def _unclassified(component: Component, context: Context) -> Finding | None:
    """前缀没有归类、但标称值明显是阻容值的器件，不能悄悄跳过。"""
    prefix, severity = component.prefix, severity_of(context.config["rules"]["R1"], "unverified")
    if re.search(r"Hz", component.value, re.I):  # 晶振的负载电容、磁珠的阻抗
        return None
    looks_like = (
        (prefix[:1] in ("", "R") or prefix[-1:] == "R") and find_values(component.value, RESISTOR)
        or re.search(r"\d\s*[pnuμµ]F(?![A-Za-z])", component.value, re.I)
    )
    if not looks_like or not severity or context.ignored(component):
        return None
    return Finding("R1", "unverified", severity, component.refdes,
                   f"位号前缀 {prefix or '（无）'} 未在 component_kinds 中归类，未核对", {"图面标称值": component.value})


@check_rule("R1")
def check_value_match(context: Context) -> list[Finding]:
    findings = []
    for component in context.board.components:
        kind = context.kind_of(component)
        if component.dnp or kind not in (RESISTOR, CAPACITOR, ""):
            continue
        finding = _check(component, kind, context) if kind else _unclassified(component, context)
        if finding:
            findings.append(finding)
        if kind:
            findings.extend(_check_fit(component, kind, context))
    return findings
