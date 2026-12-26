"""指标判定与带缓存的批量求值，供四种实验模式共用。"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from .config import ExperimentConfig, Metric
from .runner import Point, Runner, RunResult

SAFE, MARGINAL, FAIL, ERROR = "safe", "marginal", "fail", "error"
_SEVERITY = {SAFE: 0, MARGINAL: 1, FAIL: 2, ERROR: 3}


def classify(metric: Metric, value: float | None) -> str:
    """safe=安全区，marginal=距限值不足裕量的临界区，fail=越限，error=没有有效数据。"""
    if value is None:
        return ERROR
    low, high = metric.minimum, metric.maximum
    if (low is not None and value < low) or (high is not None and value > high):
        return FAIL
    span = high - low if low is not None and high is not None else None
    for limit in (low, high):
        if limit is not None:
            band = metric.margin_abs
            if band is None:
                band = metric.margin * (span if span is not None else abs(limit))
            if abs(value - limit) < band:
                return MARGINAL
    return SAFE


def violation(metric: Metric, value: float) -> float:
    """归一化越限量；满足限值时为 0。"""
    low, high = metric.minimum, metric.maximum
    excess = max(low - value if low is not None else 0.0, value - high if high is not None else 0.0, 0.0)
    if not excess:
        return 0.0
    if low is not None and high is not None:
        return excess / (high - low)
    return excess / (abs(low if low is not None else high) or 1.0)


@dataclass(frozen=True)
class Record:
    index: int
    tag: str
    params: dict[str, float | str]
    temperature: float | None
    removed: tuple[str, ...]
    metrics: dict[str, float | None]
    statuses: dict[str, str]
    overall: str
    run_status: str
    message: str
    duration_s: float

    @property
    def passed(self) -> bool:
        return self.overall in (SAFE, MARGINAL)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class Experiment:
    def __init__(self, config: ExperimentConfig, runner: Runner, *, quiet: bool = False):
        self.config = config
        self.runner = runner
        self.quiet = quiet
        self.records: list[Record] = []
        self.version = ""
        self._cache: dict[tuple, Record] = {}

    @property
    def netlist(self):
        return self.runner.netlist

    def nominal(self, param: str) -> float | None:
        fixed = {k.lower(): v for k, v in self.config.params.items()}
        value = fixed.get(param.lower(), self.netlist.nominal(param))
        return value if isinstance(value, float) else None

    def evaluate(self, points: Sequence[Point]) -> list[Record]:
        """按输入顺序返回结果；同一工作点只仿真一次。"""
        keys = [self._key(p) for p in points]
        pending: dict[tuple, Point] = {}
        for key, point in zip(keys, points):
            if key not in self._cache:
                pending.setdefault(key, point)
        if pending:
            todo = [
                replace(p, params={**self.config.params, **p.params}) for p in pending.values()
            ]
            results = self.runner.run(todo, self._progress(len(todo)))
            for key, point, result in zip(pending, todo, results):
                record = self._record(point, result)
                self.records.append(record)
                self._cache[key] = record
        return [replace(self._cache[k], tag=p.tag) for k, p in zip(keys, points)]

    @staticmethod
    def _key(point: Point) -> tuple:
        params = tuple(
            sorted(
                (k.lower(), f"{v:.12g}" if isinstance(v, float) else str(v)) for k, v in point.params.items()
            )
        )
        return params, point.temperature, tuple(sorted(r.lower() for r in point.remove))

    def _record(self, point: Point, result: RunResult) -> Record:
        self.version = self.version or result.version
        values: dict[str, float | None] = {}
        for metric in self.config.metrics:
            measured = result.measurements.get(metric.name.lower())
            value = measured.component(metric.component) if measured else None
            values[metric.name] = None if value is None else value * metric.scale
        statuses = {m.name: classify(m, values[m.name]) for m in self.config.metrics}
        overall = max(statuses.values(), key=_SEVERITY.__getitem__)
        message = result.message
        if result.status == "ok" and (missing := [n for n, v in values.items() if v is None]):
            message = "; ".join(filter(None, [f"测量失败: {', '.join(missing)}", message]))
        index = len(self.records) + 1
        if overall == ERROR and self.config.keep_failed_logs:
            self.runner.save_failed_log(index, result)
        return Record(
            index,
            point.tag,
            dict(point.params),
            point.temperature,
            point.remove,
            values,
            statuses,
            overall,
            result.status if result.status != "ok" or overall != ERROR else "meas_failed",
            message,
            round(result.duration_s, 3),
        )

    def _progress(self, total: int) -> Callable[[], None]:
        done = 0

        def step() -> None:
            nonlocal done
            done += 1
            if not self.quiet and total > 1:
                end = "\n" if done == total else ""
                print(f"\r  仿真 {done}/{total}", end=end, file=sys.stderr, flush=True)

        return step
