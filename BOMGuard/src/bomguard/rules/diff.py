"""R4：两版工程/BOM 的改版审计。"""

from __future__ import annotations

import re
from typing import Any

from ..model import Board, Component, Finding, Severity
from ..values import CAPACITOR, RESISTOR, find_voltages, parse_nominal, same_value
from . import Context, severity_of

_CHIP = re.compile(r"(?<!\d)(01005|0201|0402|0603|0805|1206|1210|1806|1808|1812|2010|2220|2512)(?!\d)")
_LOST_ZERO = {"201": "0201", "402": "0402", "603": "0603", "805": "0805"}


def package_key(text: str) -> str:
    text = text.rsplit(":", 1)[-1].strip().upper()
    return re.sub(r"[^A-Z0-9.]+", "", _LOST_ZERO.get(text, text))


def _chip_size(text: str) -> str:
    text = text.rsplit(":", 1)[-1].strip()
    # KiCad 的 0603_1608Metric 只取英制部分；裸公制名称无法与英制可靠区分，不做换算。
    sizes = _CHIP.findall(re.sub(r"_\d{4,5}Metric", "", _LOST_ZERO.get(text, text)))
    return sizes[0] if len(set(sizes)) == 1 else ""


def _same_text(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def _same_nominal(a: str, b: str, kind: str, tolerance: float) -> bool:
    if _same_text(a, b):
        return True
    if kind not in (RESISTOR, CAPACITOR):
        return False
    left, right = parse_nominal(a, kind), parse_nominal(b, kind)
    return bool(
        left and right
        and same_value(left.primary, right.primary, tolerance)
        and set(find_voltages(a)) == set(find_voltages(b))
        and set(re.findall(r"[\d.]+(?=\s*%)", a)) == set(re.findall(r"[\d.]+(?=\s*%)", b))
    )


def _index(board: Board) -> dict[str, list[Component]]:
    result: dict[str, list[Component]] = {}
    for component in board.components:
        if component.refdes:
            result.setdefault(component.refdes.upper(), []).append(component)
    return result


def _describe(component: Component) -> str:
    parts = (component.value, component.package, component.mpn or component.supplier_part)
    return " / ".join(part for part in parts if part) or "（无信息）"


def run_diff(old: Board, new: Board, config: dict[str, Any]) -> list[Finding]:
    options = config["rules"]["R4"]
    if not options["enabled"]:
        return []
    context = Context(new, config)
    findings: list[Finding] = []

    def report(check: str, refdes: str, message: str, **details: str) -> None:
        severity = severity_of(options, check)
        if severity:
            findings.append(Finding("R4", check, severity, refdes, message, details))

    before, after = _index(old), _index(new)
    for key in before.keys() | after.keys():
        olds, news = before.get(key, []), after.get(key, [])
        refdes = (news or olds)[0].refdes
        if len(olds) > 1 or len(news) > 1:
            report("ambiguous_refdes", refdes, f"位号重复（V1 {len(olds)} 个，V2 {len(news)} 个），只比较各自第一个")
        if not olds:
            report("added", refdes, f"新增器件：{_describe(news[0])}", V2=_describe(news[0]))
            continue
        if not news:
            report("removed", refdes, f"删除器件：{_describe(olds[0])}", V1=_describe(olds[0]))
            continue
        a, b = olds[0], news[0]
        count = len(findings)
        if package_key(a.package) != package_key(b.package):
            size = _chip_size(a.package)
            renamed = bool(size) and size == _chip_size(b.package)
            text = f"封装库名变化但尺寸同为 {size}" if renamed else "封装被改动（高危）"
            report("package_renamed" if renamed else "package_changed", refdes,
                   f"{text}：{a.package or '（空）'} → {b.package or '（空）'}", V1=a.package, V2=b.package)
        if not _same_nominal(a.value, b.value, context.kind_of(b), config["rules"]["R1"]["tolerance"]):
            report("value_changed", refdes, f"标称值变化：{a.value or '（空）'} → {b.value or '（空）'}",
                   V1=a.value, V2=b.value)
        if not _same_text(a.mpn, b.mpn):
            report("mpn_changed", refdes, f"厂家料号变更：{a.mpn or '（空）'} → {b.mpn or '（空）'}", V1=a.mpn, V2=b.mpn)
        if not _same_text(a.supplier_part, b.supplier_part):
            report("supplier_part_changed", refdes,
                   f"商城编号变更：{a.supplier_part or '（空）'} → {b.supplier_part or '（空）'}",
                   V1=a.supplier_part, V2=b.supplier_part)
        if a.dnp != b.dnp:
            report("dnp_changed", refdes, "由贴装改为不贴" if b.dnp else "由不贴改为贴装",
                   V1="不贴" if a.dnp else "贴装", V2="不贴" if b.dnp else "贴装")
        if len(findings) == count and len(olds) == len(news) == 1:
            findings.append(Finding("R4", "unchanged", Severity.GREEN, refdes, "两版一致", {"器件": _describe(b)}))
    return findings
