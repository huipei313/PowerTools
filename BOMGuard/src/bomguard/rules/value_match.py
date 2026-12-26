"""R1：图面阻容值与厂家料号、商品描述的语义一致性。"""

from __future__ import annotations

from dataclasses import dataclass

from ..model import Component, Finding, Severity
from ..partnumber import decode_from_description, decode_part
from ..values import CAPACITOR, RESISTOR, Nominal, find_values, format_value, parse_nominal, same_value
from . import Context, check_rule, severity_of


@dataclass
class _Evidence:
    source: str
    kind: str
    values: list[float]
    confident: bool = True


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
        evidence.append(_Evidence("商品描述", kind, described, len(described) == 1))
    return evidence


def _compare(nominal: Nominal, kind: str, item: _Evidence, tolerance: float) -> str:
    if item.kind != kind:
        return "kind_mismatch"
    if any(same_value(nominal.primary, v, tolerance) for v in item.values):
        return "match"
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
    enabled = [(severity_of(options, o), o, i) for o, i in outcomes if o != "match" and severity_of(options, o)]
    if enabled:
        _, outcome, item = min(enabled, key=lambda entry: entry[0].rank)
        actual = "、".join(format_value(v, item.kind) for v in item.values)
        message = f"图面 {format_value(nominal.primary, kind)} 与{item.source}的 {actual} {_TEXT[outcome]}"
        return finding(outcome, message, details)
    if any(o == "match" for o, _ in outcomes):
        checked = "、".join("商品描述" if i.source == "商品描述" else "料号" for o, i in outcomes if o == "match")
        return Finding("R1", "match", Severity.GREEN, component.refdes,
                       f"图面 {format_value(nominal.primary, kind)} 与{checked}一致", details)
    return None


@check_rule("R1")
def check_value_match(context: Context) -> list[Finding]:
    findings = []
    for component in context.board.components:
        kind = context.kind_of(component)
        if kind not in (RESISTOR, CAPACITOR) or component.dnp:
            continue
        finding = _check(component, kind, context)
        if finding:
            findings.append(finding)
    return findings
