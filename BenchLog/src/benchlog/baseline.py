"""Read-only baseline CSVs, aligned to plan conditions, and deviation math."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from . import BenchLogError
from .plan import BaselineSpec, Plan, normal_unit

# "Vout [V]" and "Vout (V)" carry a unit; simulator names such as "V(out)" do not.
_HEADER = re.compile(r"\s*(?P<name>\S.*?)\s*(?:\[(?P<square>[^\]]*)\]|(?<=\s)\((?P<round>[^)]*)\))?\s*")


class BaselineError(BenchLogError):
    pass


@dataclass(frozen=True)
class Baseline:
    spec: BaselineSpec
    sha256: str
    rows: dict[str, dict[str, float | None]]
    columns: tuple[str, ...]
    computed: tuple[str, ...]
    warnings: tuple[str, ...]


def _parse_number(text: str, where: str) -> float | None:
    if not text.strip():
        return None
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise BaselineError(f"{where} 不是有限数值：{text!r}")
    return value


def _headers(spec: BaselineSpec, header: list[str]) -> dict[str, tuple[int, str | None]]:
    found: dict[str, tuple[int, str | None]] = {}
    for index, cell in enumerate(header):
        match = _HEADER.fullmatch(cell)
        if not match:
            raise BaselineError(f"基准 {spec.id} 第 {index + 1} 列的表头无效：{cell!r}")
        name = match["name"]
        if name in found:
            raise BaselineError(f"基准 {spec.id} 的列重复：{name}")
        found[name] = (index, match["square"] if match["square"] is not None else match["round"])
    return found


def load_baseline(plan: Plan, spec: BaselineSpec) -> Baseline:
    try:
        raw = spec.path.read_bytes()
        lines = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    except OSError as exc:
        raise BaselineError(f"无法读取基准 {spec.id}：{spec.display_path}（{exc.strerror}）") from exc
    except (UnicodeDecodeError, csv.Error) as exc:
        raise BaselineError(f"基准 {spec.id} 不是有效的 UTF-8 CSV") from exc
    if not lines:
        raise BaselineError(f"基准 {spec.id} 是空文件")

    headers = _headers(spec, lines[0])
    absent = [name for name in (*spec.key, *spec.columns.values()) if name not in headers]
    if absent:
        raise BaselineError(f"基准 {spec.id} 缺少列：{', '.join(absent)}")

    used: dict[str, int] = {}
    for metric in plan.metrics:
        name = spec.columns.get(metric.key, metric.key)
        if name not in headers or (name in spec.key and metric.key not in spec.columns):
            continue
        index, unit = headers[name]
        if unit is not None and normal_unit(unit) != normal_unit(metric.unit):
            raise BaselineError(f"基准 {spec.id} 的 {name} 单位为 {unit!r}，与计划中的 {metric.unit!r} 不一致")
        used[metric.key] = index
    if not used:
        raise BaselineError(f"基准 {spec.id} 没有任何列与计划中的数值字段对应")

    warnings = []
    known = set(spec.key) | {spec.columns.get(k, k) for k in used}
    ignored = [name for name in headers if name not in known]
    if ignored:
        warnings.append(f"基准 {spec.id} 忽略了未定义的列：{', '.join(ignored)}")

    computed = _computable(plan, set(used))
    rows: dict[str, dict[str, float | None]] = {}
    for number, line in enumerate(lines[1:], start=2):
        if not any(cell.strip() for cell in line):
            continue
        where = f"基准 {spec.id} 第 {number} 行"
        if len(line) != len(lines[0]):
            raise BaselineError(f"{where} 的列数与表头不一致")
        condition_id = _match_condition(plan, spec, [line[headers[k][0]].strip() for k in spec.key], where)
        if condition_id is None:
            warnings.append(f"{where} 的工况不在测试计划中，已忽略")
            continue
        if condition_id in rows:
            raise BaselineError(f"{where} 与前面的行对应同一工况：{condition_id}")
        values = {key: _parse_number(line[index], f"{where} 的 {key}") for key, index in used.items()}
        derived = plan.compute_derived(values)
        values.update({key: derived[key]["value"] for key in computed})
        rows[condition_id] = values

    missing = [c.id for c in plan.conditions if c.id not in rows]
    if missing:
        warnings.append(f"基准 {spec.id} 缺少工况：{', '.join(missing)}")
    return Baseline(spec, hashlib.sha256(raw).hexdigest(), rows, tuple(used) + computed, computed, tuple(warnings))


def _computable(plan: Plan, available: set[str]) -> tuple[str, ...]:
    computed: list[str] = []
    progress = True
    while progress:
        progress = False
        for item in plan.derived:
            if item.key not in available and item.formula.names <= available:
                available.add(item.key)
                computed.append(item.key)
                progress = True
    return tuple(computed)


def _match_condition(plan: Plan, spec: BaselineSpec, cells: list[str], where: str) -> str | None:
    if spec.key == ("condition",):
        return cells[0] if plan.condition(cells[0]) else None
    wanted = [_parse_number(cell, f"{where} 的工况键") for cell in cells]
    if None in wanted:
        raise BaselineError(f"{where} 的工况键为空")
    matches = [
        c.id for c in plan.conditions
        if all(math.isclose(c.params[k], v, rel_tol=1e-9, abs_tol=1e-12) for k, v in zip(spec.key, wanted))
    ]
    if len(matches) > 1:
        raise BaselineError(f"{where} 的工况键同时匹配多个工况：{', '.join(matches)}")
    return matches[0] if matches else None


def load_baselines(plan: Plan) -> list[Baseline]:
    return [load_baseline(plan, spec) for spec in plan.baselines]


def compare(plan: Plan, baselines: list[Baseline], condition_id: str, values: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Deviation of `values` from every baseline: diff = actual - baseline, pct = diff / |baseline| * 100."""
    result = []
    for metric in plan.metrics:
        actual = values.get(metric.key)
        if actual is None or not metric.compare:
            continue
        for baseline in baselines:
            if metric.key not in baseline.columns:
                continue
            reference = baseline.rows.get(condition_id, {}).get(metric.key)
            diff = pct = None
            note = ""
            if reference is None:
                note = "基准无此工况数据"
            else:
                diff = actual - reference
                if reference == 0:
                    note = "基准为 0，百分比无意义"
                else:
                    pct = diff / abs(reference) * 100
                    if not math.isfinite(pct):
                        pct, note = None, "偏差百分比超出可表示范围，请检查读数与基准"
                if not math.isfinite(diff):
                    diff, note = None, "偏差超出可表示范围，请检查读数与基准"
            result.append({
                "metric": metric.key, "label": metric.label, "unit": metric.unit,
                "baseline": baseline.spec.id, "baseline_label": baseline.spec.label,
                "baseline_source_type": baseline.spec.source_type,
                "actual": actual, "reference": reference, "diff": diff, "pct": pct, "note": note,
            })
    return result
