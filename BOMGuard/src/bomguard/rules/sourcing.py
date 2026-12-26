"""R2：采购信息与 BOM 完整性。"""

from __future__ import annotations

import re
from collections import defaultdict

from ..model import Component, Finding, Severity
from . import Context, check_rule, severity_of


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

    for component in context.board.components:
        refdes = component.refdes
        if not refdes:
            report("missing_refdes", "", "器件行没有位号", 位置=component.source, 标称值=component.value)
            continue
        if component.dnp or context.ignored(component):
            continue
        before = len(findings)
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
        if len(findings) == before and len(grouped[refdes.upper()]) == 1:
            findings.append(Finding("R2", "complete", Severity.GREEN, refdes, "采购信息完整"))
    return findings
