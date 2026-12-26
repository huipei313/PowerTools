"""SPICE 数值解析与 E 系列标准值吸附。"""

from __future__ import annotations

import math
import re

_SUFFIX = {
    "t": 1e12,
    "g": 1e9,
    "meg": 1e6,
    "k": 1e3,
    "mil": 25.4e-6,
    "m": 1e-3,
    "u": 1e-6,
    "µ": 1e-6,
    "μ": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
}
_SUFFIX_RE = "meg|mil|[tgkmuµμnpf]"
_NUMBER = re.compile(
    rf"^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)({_SUFFIX_RE})?[a-zΩ°]*$", re.IGNORECASE
)
_INFIX = re.compile(rf"^([+-]?\d+)({_SUFFIX_RE})(\d+)$", re.IGNORECASE)

_E24 = (
    1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
    3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1,
)  # fmt: skip
_E96 = tuple(round(10 ** (i / 96), 2) for i in range(96))

E_SERIES: dict[str, tuple[float, ...]] = {
    "E6": _E24[::4],
    "E12": _E24[::2],
    "E24": _E24,
    "E48": _E96[::2],
    "E96": _E96,
}


def parse_number(value: object) -> float:
    """解析 ``10k``、``4k7``、``1Meg``、``100n``、``1e-6`` 等写法（遵循 LTspice：M=毫，Meg=兆）。"""
    if isinstance(value, bool):
        raise ValueError(f"不是数值: {value!r}")
    if isinstance(value, (int, float)):
        result = float(value)
    else:
        text = str(value).strip()
        if match := _INFIX.match(text):
            whole, suffix, frac = match.groups()
            result = float(f"{whole}.{frac}") * _SUFFIX[suffix.lower()]
        elif match := _NUMBER.match(text):
            number, suffix = match.groups()
            result = float(number) * (_SUFFIX[suffix.lower()] if suffix else 1.0)
        else:
            raise ValueError(f"无法解析数值: {value!r}")
    if not math.isfinite(result):
        raise ValueError(f"数值必须有限: {value!r}")
    return float(f"{result:.15g}")  # 消除 3.3 * 1e-6 = 3.2999999999999997e-06 之类的尾差


def parse_fraction(value: object) -> float:
    """解析容差：``5%`` 或 ``0.05``。"""
    if isinstance(value, str) and value.strip().endswith("%"):
        return parse_number(value.strip()[:-1]) / 100
    return parse_number(value)


def format_number(value: float) -> str:
    return f"{value:.12g}"


def _around(value: float, series: str) -> list[float]:
    if series not in E_SERIES:
        raise ValueError(f"未知标准系列 {series!r}，可选: {', '.join(E_SERIES)}")
    if not value > 0:
        raise ValueError(f"标准值吸附要求正数，得到 {value!r}")
    decade = math.floor(math.log10(value))
    return [
        float(f"{base * 10.0**exp:.4g}")
        for exp in (decade - 1, decade, decade + 1)
        for base in E_SERIES[series]
    ]


def neighbors(
    value: float, series: str, count: int = 2, low: float = 0.0, high: float = math.inf
) -> list[float]:
    """按对数距离返回 [low, high] 内最近的 ``count`` 个标准值；范围内没有标准值时返回空列表。"""
    allowed = [v for v in _around(value, series) if low * (1 - 1e-9) <= v <= high * (1 + 1e-9)]
    return sorted(allowed, key=lambda v: abs(math.log(v / value)))[:count]


def snap(value: float, series: str) -> float:
    return neighbors(value, series, 1)[0]
