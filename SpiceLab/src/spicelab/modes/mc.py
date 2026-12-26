"""蒙特卡洛与最坏角分析。"""

from __future__ import annotations

import itertools
import math
import random
import statistics
from collections.abc import Sequence
from typing import Any

from ..config import Spread
from ..experiment import Experiment, Record
from ..runner import Point

QUANTILES = (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)


def quantile(ordered: Sequence[float], q: float) -> float:
    position = q * (len(ordered) - 1)
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def wilson(passed: int, total: int, z: float = 1.959964) -> tuple[float, float]:
    """良率的 95% Wilson 置信区间，小样本或良率接近 100% 时仍然合理。"""
    p = passed / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, center - half), min(1.0, center + half)


def _point(spreads: Sequence[Spread], values: Sequence[float], tag: str) -> Point:
    assigned = {s.param: v for s, v in zip(spreads, values)}
    temperature = assigned.pop("temperature", None)
    return Point(assigned, temperature, tag=tag)


def sample(spreads: Sequence[Spread], count: int, seed: int) -> list[Point]:
    rng = random.Random(seed)

    def draw(s: Spread) -> float:
        value = rng.uniform(s.low, s.high) if s.dist == "uniform" else rng.gauss(s.nominal, s.sigma)
        return float(f"{value:.9g}")

    return [_point(spreads, [draw(s) for s in spreads], "mc") for _ in range(count)]


def _full_corners(experiment: Experiment, spreads: Sequence[Spread]) -> list[Record]:
    combos = itertools.product(*((s.low, s.high) for s in spreads))
    return experiment.evaluate([_point(spreads, combo, "corner") for combo in combos])


def _sensitivity_corners(experiment: Experiment, spreads: Sequence[Spread]) -> list[Record]:
    """参数过多时，先逐一扰动求灵敏度符号，再为每个指标构造最大/最小两个角。"""
    nominal = [s.nominal for s in spreads]
    probes = []
    for i, s in enumerate(spreads):
        for value in (s.low, s.high):
            probes.append(_point(spreads, [*nominal[:i], value, *nominal[i + 1 :]], "sensitivity"))
    records = experiment.evaluate(probes)
    corners = []
    for metric in experiment.config.metrics:
        rising = []
        for i in range(len(spreads)):
            low, high = (records[2 * i + k].metrics[metric.name] for k in (0, 1))
            rising.append(low is None or high is None or high >= low)
        for upward in (True, False):
            values = [s.high if up == upward else s.low for s, up in zip(spreads, rising)]
            corners.append(_point(spreads, values, "corner"))
    return experiment.evaluate(corners)


def run(experiment: Experiment) -> dict[str, Any]:
    config = experiment.config.mc
    metrics = experiment.config.metrics
    nominal = experiment.evaluate([_point(config.spreads, [s.nominal for s in config.spreads], "nominal")])[0]
    samples = experiment.evaluate(sample(config.spreads, config.samples, config.seed))

    method = config.corners
    if method == "auto":
        method = "full" if 2 ** len(config.spreads) <= config.max_full_corners else "sensitivity"
    corners: list[Record] = []
    if method != "off":
        finder = _full_corners if method == "full" else _sensitivity_corners
        corners = finder(experiment, config.spreads)

    summary: dict[str, Any] = {}
    for metric in metrics:
        values = sorted(r.metrics[metric.name] for r in samples if r.metrics[metric.name] is not None)
        passed = sum(r.statuses[metric.name] in ("safe", "marginal") for r in samples)
        valid_corners = [r for r in corners if r.metrics[metric.name] is not None]
        summary[metric.name] = {
            "count": len(values),
            "failed_runs": len(samples) - len(values),
            "mean": statistics.fmean(values) if values else None,
            "stdev": statistics.stdev(values) if len(values) > 1 else None,
            "min": values[0] if values else None,
            "max": values[-1] if values else None,
            "quantiles": {f"P{q * 100:g}": quantile(values, q) for q in QUANTILES} if values else {},
            "yield": passed / len(samples),
            "nominal": nominal.metrics[metric.name],
            "corner_min": min(valid_corners, key=lambda r: r.metrics[metric.name]).index if valid_corners else None,
            "corner_max": max(valid_corners, key=lambda r: r.metrics[metric.name]).index if valid_corners else None,
        }
    passed = sum(r.passed for r in samples)
    return {
        "samples": [r.index for r in samples],
        "corners": sorted({r.index for r in corners}),
        "corner_method": method,
        "nominal": nominal.index,
        "seed": config.seed,
        "passed": passed,
        "yield": passed / len(samples),
        "yield_ci95": wilson(passed, len(samples)),
        "spreads": [
            {"param": s.param, "dist": s.dist, "nominal": s.nominal, "low": s.low, "high": s.high, "sigma": s.sigma}
            for s in config.spreads
        ],
        "metrics": summary,
    }
