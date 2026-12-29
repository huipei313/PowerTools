"""R2：采购信息与 BOM 完整性。"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable

from ..model import Component, Finding, Severity, summarize
from ..packages import chip_size
from ..values import CAPACITOR, RESISTOR, format_value, parse_nominal, same_value
from . import Context, check_rule, severity_of


def _conflicts(items: list[Component], context: Context, blank: Callable[[str], bool]) -> dict[str, str]:
    """共用一个商城编号的器件之间互相矛盾的字段。"""
    result = {}
    parts: dict[str, str] = {}
    for item in items:
        if not blank(item.mpn):
            parts.setdefault(re.sub(r"[\W_]", "", item.mpn).casefold(), item.mpn)
    longest = max(parts, key=len, default="")
    if any(not longest.startswith(key) for key in parts):  # 只差结尾的包装后缀不算冲突
        result["厂家料号"] = " / ".join(parts.values())

    tolerance = context.config["rules"]["R1"]["tolerance"]
    readings: list[tuple[str, tuple[float, ...], str]] = []
    for item in items:
        kind = context.kind_of(item)
        nominal = parse_nominal(item.value, kind) if kind in (RESISTOR, CAPACITOR) else None
        if nominal:
            values = (nominal.primary, *nominal.alternatives)
            if not any(kind == k and any(same_value(a, b, tolerance) for a in values for b in seen)
                       for k, seen, _ in readings):
                readings.append((kind, values, format_value(nominal.primary, kind)))
    if len(readings) > 1:
        result["标称值"] = " / ".join(text for _, _, text in readings)

    sizes = sorted({chip_size(item.package) for item in items} - {""})
    if len(sizes) > 1:
        result["封装尺寸"] = " / ".join(sizes)
    return result


@check_rule("R2")
def check_sourcing(context: Context) -> list[Finding]:
    options = context.config["rules"]["R2"]
    findings: list[Finding] = []

    def report(check: str, refdes: str, message: str, **details: str) -> None:
        severity = severity_of(options, check)
        if severity:
            findings.append(Finding("R2", check, severity, refdes, message, details))

    placeholders = {text.casefold() for text in options["placeholder_values"]}

    def blank(text: str) -> bool:
        return text.strip().casefold() in placeholders | {""}

    grouped: dict[str, list[Component]] = defaultdict(list)
    for component in context.board.components:
        if component.refdes:
            grouped[component.refdes.upper()].append(component)
    for items in grouped.values():
        if len(items) > 1:
            report("duplicate_refdes", items[0].refdes, f"位号重复出现 {len(items)} 次",
                   出现位置="；".join(item.source for item in items))

    ordered: dict[str, list[Component]] = defaultdict(list)
    for component in context.board.components:
        # “自备”“库存”这类没有数字的备注不是编号，允许重复。
        if component.refdes and not (component.dnp or context.ignored(component)) and re.search(r"\d", component.supplier_part):
            ordered[component.supplier_part.strip().upper()].append(component)
    conflicting: set[str] = set()
    for items in ordered.values():
        differences = _conflicts(items, context, blank)
        if differences:
            names = [item.refdes for item in items]
            conflicting.update(names)
            report("supplier_part_conflict", names[0],
                   f"同一商城编号 {items[0].supplier_part} 用在不同器件上（{summarize(names)}）："
                   + "；".join(f"{name} {text}" for name, text in differences.items()), 涉及位号="、".join(names), **differences)

    for component in context.board.components:
        refdes = component.refdes
        if not refdes:
            report("missing_refdes", "", "器件行没有位号", 位置=component.source, 标称值=component.value)
            continue
        if component.dnp or context.ignored(component):
            continue
        before = len(findings)
        if re.search(r"\d(?:[-~/:+&|]|\.\.)[A-Za-z]*\d", refdes) or not re.search(r"[A-Za-z]", refdes):
            report("unclear_refdes", refdes, f"位号 {refdes!r} 可能包含多个器件，未能拆分，按单个器件处理", 位置=component.source)
        no_mpn, no_supplier = blank(component.mpn), blank(component.supplier_part)
        if no_mpn and no_supplier:
            report("missing_sourcing", refdes, "缺少厂家料号和商城编号，无法采购", 位置=component.source)
        elif no_mpn:
            report("missing_mpn", refdes, "缺少厂家料号（MPN）", 商城编号=component.supplier_part)
        elif no_supplier:
            report("missing_supplier_part", refdes, "缺少商城编号", 厂家料号=component.mpn)
        if not no_supplier and not re.fullmatch(options["supplier_part_regex"], component.supplier_part.strip()):
            report("invalid_supplier_part", refdes, f"商城编号 {component.supplier_part!r} 格式异常",
                   期望格式=options["supplier_part_regex"])
        if blank(component.package):
            report("missing_package", refdes, "缺少封装", 位置=component.source)
        if blank(component.value):
            report("missing_value", refdes, "标称值为空", 位置=component.source)
        if len(findings) == before and len(grouped[refdes.upper()]) == 1 and refdes not in conflicting:
            findings.append(Finding("R2", "complete", Severity.GREEN, refdes, "采购信息完整"))
    return findings
