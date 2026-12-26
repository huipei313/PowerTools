"""一维 / 二维参数网格扫描。"""

from __future__ import annotations

from collections import Counter
from typing import Any

from ..experiment import Experiment
from ..runner import Point


def run(experiment: Experiment) -> dict[str, Any]:
    axes = experiment.config.grid.axes
    x = axes[0]
    y = axes[1] if len(axes) == 2 else None
    points = [
        Point({x.param: xv} if y is None else {x.param: xv, y.param: yv}, tag="grid")
        for yv in (y.values if y else (None,))
        for xv in x.values
    ]
    records = experiment.evaluate(points)
    counts = Counter(r.overall for r in records)
    return {
        "axes": [{"param": a.param, "unit": a.unit, "values": list(a.values)} for a in axes],
        # 行优先：cells[iy * len(x) + ix]
        "cells": [r.index for r in records],
        "counts": dict(counts),
    }
