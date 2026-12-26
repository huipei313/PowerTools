"""控制变量消融：逐一关闭（leave-one-out）与逐一开启（add-one-in）非理想项。"""

from __future__ import annotations

from typing import Any

from ..config import Factor
from ..experiment import Experiment
from ..runner import Point


def _point(factors: tuple[Factor, ...], enabled: set[str], tag: str) -> Point:
    params: dict[str, float | str] = {}
    removed: list[str] = []
    for factor in factors:
        if factor.name in enabled:
            params.update(factor.on)
        else:
            params.update(factor.off)
            removed += factor.remove
    return Point(params, remove=tuple(removed), tag=tag)


def _diff(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else a - b


def run(experiment: Experiment) -> dict[str, Any]:
    factors = experiment.config.ablation.factors
    names = [f.name for f in factors]
    everything = set(names)
    points = [
        _point(factors, everything, "full"),
        _point(factors, set(), "ideal"),
        *(_point(factors, everything - {n}, f"without:{n}") for n in names),
        *(_point(factors, {n}, f"only:{n}") for n in names),
    ]
    records = experiment.evaluate(points)
    full, ideal = records[0], records[1]
    without = dict(zip(names, records[2 : 2 + len(names)]))
    only = dict(zip(names, records[2 + len(names) :]))

    metrics: dict[str, Any] = {}
    for metric in experiment.config.metrics:
        key = metric.name
        rows = [
            {
                "factor": name,
                # 正值表示该因素使指标升高。
                "leave_one_out": _diff(full.metrics[key], without[name].metrics[key]),
                "add_one_in": _diff(only[name].metrics[key], ideal.metrics[key]),
                "without": without[name].metrics[key],
                "only": only[name].metrics[key],
            }
            for name in names
        ]
        total = sum(abs(r["leave_one_out"] or 0.0) for r in rows)
        for row in rows:
            effect = row["leave_one_out"]
            row["share"] = abs(effect) / total if effect is not None and total else None
        rows.sort(key=lambda r: -1.0 if r["leave_one_out"] is None else abs(r["leave_one_out"]), reverse=True)
        gap = _diff(full.metrics[key], ideal.metrics[key])
        singles = [r["add_one_in"] for r in rows]
        metrics[key] = {
            "full": full.metrics[key],
            "ideal": ideal.metrics[key],
            "gap": gap,
            # 总差距中无法由单因素效应相加解释的部分。
            "interaction": None if gap is None or None in singles else gap - sum(singles),
            "factors": rows,
        }
    return {"metrics": metrics}
