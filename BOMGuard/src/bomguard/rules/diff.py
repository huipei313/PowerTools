"""R4：两版工程/BOM 的改版审计。"""

from __future__ import annotations

import re
from typing import Any

from ..model import Board, Component, Finding, Severity
from ..packages import chip_size, package_key
from ..values import CAPACITOR, RESISTOR, find_currents, find_voltages, normalize, parse_nominal, same_value
from . import Context, severity_of

_SPACE_BEFORE_UNIT = re.compile(r"(?<=\d)\s+(?=(?:[pnumkKMGR]?(?:Ω|ohms?|F|V|A|W)|[pnukKMR])(?![A-Za-z0-9]))", re.I)


def _same_text(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def _value_parts(text: str, kind: str) -> tuple[list[float], list[str]]:
    """拆成数值与其余文字，使 ``4k7`` 等于 ``4.7 kΩ``，又不忽略耐压、精度、功率、介质的变化。"""
    text = _SPACE_BEFORE_UNIT.sub("", normalize(text).replace("±", ""))
    numbers, words = [], []
    for token in filter(None, re.split(r"[\s/,;()_]+", text)):
        nominal, volts = parse_nominal(token, kind), find_voltages(token)
        if nominal:
            numbers.append(nominal.primary)
        else:
            words.append(f"{volts[0]:g}v" if volts else token.casefold())
    return sorted(numbers), sorted(words)


def _same_nominal(a: str, b: str, kind: str, tolerance: float) -> bool:
    if _same_text(a, b):
        return True
    if kind not in (RESISTOR, CAPACITOR):
        return False
    (left, left_words), (right, right_words) = _value_parts(a, kind), _value_parts(b, kind)
    return (
        left_words == right_words and len(left) == len(right)
        and all(same_value(x, y, tolerance) for x, y in zip(left, right))
    )


def _rating_changed(a: str, b: str) -> bool:
    for find in (find_voltages, find_currents):
        if find(a) and find(b):
            left, right = sorted(find(a)), sorted(find(b))
            return len(left) != len(right) or not all(same_value(x, y, 1e-6) for x, y in zip(left, right))
    left, right = (re.sub(r"\s+|[va]$", "", text.casefold()) for text in (a, b))
    return bool(left and right) and left != right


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

    changed: set[str] = set()

    def report(check: str, refdes: str, message: str, **details: str) -> None:
        changed.add(refdes)
        severity = severity_of(options, check)
        if severity:
            findings.append(Finding("R4", check, severity, refdes, message, details))

    for label, board in (("V1", old), ("V2", new)):
        for component in board.components:
            if not component.refdes:
                report("missing_refdes", "", f"{label} 有器件行没有位号，无法对比：{_describe(component)}", 位置=component.source)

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
        if package_key(a.package) != package_key(b.package):
            size = chip_size(a.package)
            renamed = bool(size) and size == chip_size(b.package)
            text = f"封装库名变化但尺寸同为 {size}" if renamed else "封装被改动（高危）"
            report("package_renamed" if renamed else "package_changed", refdes,
                   f"{text}：{a.package or '（空）'} → {b.package or '（空）'}", V1=a.package, V2=b.package)
        same_value_text = _same_nominal(a.value, b.value, context.kind_of(b), config["rules"]["R1"]["tolerance"])
        if not same_value_text:
            report("value_changed", refdes, f"标称值变化：{a.value or '（空）'} → {b.value or '（空）'}",
                   V1=a.value, V2=b.value)
        if not _same_text(a.mpn, b.mpn):
            report("mpn_changed", refdes, f"厂家料号变更：{a.mpn or '（空）'} → {b.mpn or '（空）'}", V1=a.mpn, V2=b.mpn)
        if not _same_text(a.supplier_part, b.supplier_part):
            report("supplier_part_changed", refdes,
                   f"商城编号变更：{a.supplier_part or '（空）'} → {b.supplier_part or '（空）'}",
                   V1=a.supplier_part, V2=b.supplier_part)
        for name, x, y in (("额定电压", a.voltage_rating, b.voltage_rating), ("额定电流", a.current_rating, b.current_rating)):
            if _rating_changed(x, y):
                report("rating_changed", refdes, f"{name}变化：{x} → {y}", V1=x, V2=y)
        # 值或料号已经变化时，描述随之变化是必然的，不再重复报告。
        if (a.description and b.description and same_value_text and _same_text(a.mpn, b.mpn)
                and not _same_text(a.description, b.description)):
            report("description_changed", refdes, "值与料号未变，但商品描述变化", V1=a.description, V2=b.description)
        if a.dnp != b.dnp:
            report("dnp_changed", refdes, "由贴装改为不贴" if b.dnp else "由不贴改为贴装",
                   V1="不贴" if a.dnp else "贴装", V2="不贴" if b.dnp else "贴装")
        if refdes not in changed:
            findings.append(Finding("R4", "unchanged", Severity.GREEN, refdes, "已比较的字段一致", {"器件": _describe(b)}))
    return findings
