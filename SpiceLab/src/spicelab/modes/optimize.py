"""全局采样 + Nelder-Mead 精修 + 标准值吸附复跑。"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Callable
from typing import Any

from ..config import Variable
from ..experiment import Experiment, Record, violation
from ..runner import Point
from ..units import neighbors, snap

FAILED_COST = 1e12


def latin_hypercube(count: int, dims: int, rng: random.Random) -> list[list[float]]:
    columns = []
    for _ in range(dims):
        column = [(i + rng.random()) / count for i in range(count)]
        rng.shuffle(column)
        columns.append(column)
    return [list(row) for row in zip(*columns)]


def nelder_mead(
    func: Callable[[list[float]], float],
    start: list[float],
    max_evals: int,
    step: float = 0.12,
    tolerance: float = 1e-4,
) -> tuple[list[float], float]:
    """单位超立方体内的 Nelder-Mead；越界点截断到边界。"""
    dims, used = len(start), 0

    def evaluate(x: list[float]) -> tuple[float, list[float]]:
        nonlocal used
        used += 1
        clipped = [min(1.0, max(0.0, v)) for v in x]
        return func(clipped), clipped

    simplex = [evaluate(start)]
    for i in range(dims):
        if used >= max_evals:
            break
        vertex = list(start)
        vertex[i] += step if vertex[i] + step <= 1 else -step
        simplex.append(evaluate(vertex))
    simplex.sort(key=lambda item: item[0])

    # 每轮最多求值 2 次（收缩除外），先留出余量以保证不超过 max_evals。
    while len(simplex) == dims + 1 and used + 2 <= max_evals:
        size = max(abs(a - b) for _, x in simplex[1:] for a, b in zip(x, simplex[0][1]))
        if size < tolerance:
            break
        worst = simplex[-1]
        centroid = [sum(x[i] for _, x in simplex[:-1]) / dims for i in range(dims)]

        def along(factor: float) -> list[float]:
            return [c + factor * (w - c) for c, w in zip(centroid, worst[1])]

        reflected = evaluate(along(-1.0))
        if reflected[0] < simplex[0][0]:
            simplex[-1] = min(evaluate(along(-2.0)), reflected, key=lambda item: item[0])
        elif reflected[0] < simplex[-2][0]:
            simplex[-1] = reflected
        else:
            contracted = evaluate(along(-0.5 if reflected[0] < worst[0] else 0.5))
            if contracted[0] < min(reflected[0], worst[0]):
                simplex[-1] = contracted
            elif used + dims <= max_evals:
                best = simplex[0]
                simplex = [best] + [
                    evaluate([b + 0.5 * (v - b) for b, v in zip(best[1], x)]) for _, x in simplex[1:]
                ]
            else:
                break
        simplex.sort(key=lambda item: item[0])
    return simplex[0][1], simplex[0][0]


def _decode(variable: Variable, u: float) -> float:
    if variable.log:
        value = variable.low * (variable.high / variable.low) ** u
    else:
        value = variable.low + (variable.high - variable.low) * u
    return min(variable.high, max(variable.low, float(f"{value:.9g}")))


def snap_candidates(
    variables: tuple[Variable, ...], values: dict[str, float], count: int, limit: int
) -> list[dict[str, float]]:
    """标准值组合，按总对数距离从近到远排序；首项即逐一就近取整。"""
    options = []
    for v in variables:
        value = values[v.param]
        if v.snap is None:
            options.append([(0.0, value)])
            continue
        choices = neighbors(value, v.snap, count, v.low, v.high) or [snap(value, v.snap)]
        options.append([(abs(math.log(c / value)), c) for c in choices])
    combos = sorted(itertools.product(*options), key=lambda combo: sum(d for d, _ in combo))
    return [{v.param: c for v, (_, c) in zip(variables, combo)} for combo in combos[:limit]]


def run(experiment: Experiment) -> dict[str, Any]:
    config = experiment.config.optimize
    variables = config.variables
    metrics = {m.name: m for m in experiment.config.metrics}
    trace: list[dict[str, Any]] = []

    nominal_params = {v.param: experiment.nominal(v.param) for v in variables}
    nominal = None
    if None not in nominal_params.values():
        nominal = experiment.evaluate([Point(nominal_params, tag="nominal")])[0]

    scales = {}
    for objective in config.objectives:
        reference = objective.target if objective.goal == "target" else None
        if not reference and nominal is not None:
            reference = nominal.metrics[objective.metric]
        scales[objective] = objective.scale or abs(reference or 0.0) or 1.0

    def cost(record: Record) -> float:
        if None in record.metrics.values():
            return FAILED_COST
        total = 0.0
        for objective in config.objectives:
            value, scale = record.metrics[objective.metric], scales[objective]
            if objective.goal == "target":
                term = ((value - objective.target) / scale) ** 2
            else:
                term = value / scale if objective.goal == "minimize" else -value / scale
            total += objective.weight * term
        return total + config.penalty * sum(
            violation(m, record.metrics[m.name], config.use_margin) for m in metrics.values()
        )

    def evaluate(batch: list[dict[str, float]], phase: str) -> list[Record]:
        records = experiment.evaluate([Point(p, tag=phase) for p in batch])
        for record in records:
            value = cost(record)
            trace.append(
                {
                    "run": record.index,
                    "phase": phase,
                    "cost": None if value >= FAILED_COST else value,
                    "feasible": record.passed,
                }
            )
        return records

    def decode(u: list[float]) -> dict[str, float]:
        return {v.param: _decode(v, x) for v, x in zip(variables, u)}

    rng = random.Random(config.seed)
    if config.init == "lhs":
        cloud = latin_hypercube(config.init_samples, len(variables), rng)
    else:
        cloud = [[rng.random() for _ in variables] for _ in range(config.init_samples)]
    first = evaluate([decode(u) for u in cloud], "global")
    ranked = sorted(zip(map(cost, first), cloud), key=lambda item: item[0])
    best_u = ranked[0][1]
    if config.max_evals and ranked[0][0] < FAILED_COST:  # 全部失败时没有可用起点，不再空跑
        best_u, _ = nelder_mead(
            lambda u: cost(evaluate([decode(u)], "local")[0]), best_u, config.max_evals
        )

    continuous = experiment.evaluate([Point(decode(best_u), tag="continuous")])[0]
    solutions = [("continuous", "连续最优解", continuous)]
    if nominal is not None:
        solutions.insert(0, ("nominal", "网表初始值", nominal))
    if any(v.snap for v in variables) and cost(continuous) < FAILED_COST:
        batch = snap_candidates(variables, decode(best_u), config.snap_neighbors, config.max_snap_combos)
        snapped = evaluate(batch, "snap")
        solutions.append(("nearest", "逐一就近取整", snapped[0]))
        solutions.append(("snapped", "标准值组合最优（复跑验证）", min(snapped, key=cost)))

    def describe(key: str, label: str, record: Record) -> dict[str, Any]:
        value = cost(record)
        return {
            "key": key,
            "label": label,
            "run": record.index,
            "values": {v.param: record.params[v.param] for v in variables},
            "cost": None if value >= FAILED_COST else value,
            "feasible": record.passed,
        }

    return {
        "variables": [
            {"param": v.param, "low": v.low, "high": v.high, "log": v.log, "snap": v.snap} for v in variables
        ],
        "objectives": [
            {"metric": o.metric, "goal": o.goal, "target": o.target, "weight": o.weight, "scale": scales[o]}
            for o in config.objectives
        ],
        "trace": trace,
        "solutions": [describe(*s) for s in solutions],
        "seed": config.seed,
    }
