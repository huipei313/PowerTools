"""LTspice `.log` 解析：`.meas` 数值、复数、失败标记与致命错误。"""

from __future__ import annotations

import cmath
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

COMPONENTS = ("auto", "mag", "db", "deg", "re", "im")

_NUM = r"[+-]?(?:\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?|inf(?:inity)?|nan(?:\(\w+\))?|1\.#\w+)"
_VALUE = rf"(?:\(\s*{_NUM}\s*(?:dB)?\s*,\s*{_NUM}\s*[^\d\s)]?\s*\)|{_NUM})"
_LONG = re.compile(
    rf"^([A-Za-z_]\w*):\s*(.*)=\s*({_VALUE})\s*(?:(?:at|from)\s+{_NUM}.*)?$", re.IGNORECASE
)
_SHORT = re.compile(rf"^([A-Za-z_]\w*)\s*=\s*({_VALUE})\s+from\s+.*$", re.IGNORECASE)
# WHEN 的右侧原样回显表达式（V(b)、300m、vth/2），不能要求它是数值。
_POSITION = re.compile(rf"^([A-Za-z_]\w*):\s.*\s(at)\s+({_NUM})$", re.IGNORECASE)
_COMPLEX = re.compile(rf"^\(\s*({_NUM})\s*(dB)?\s*,\s*({_NUM})\s*([^\d\s)]?)\s*\)$", re.IGNORECASE)
_FAILED = re.compile(r"^\s*Measurement\s+\"?([A-Za-z_]\w*)\"?\s+FAIL", re.IGNORECASE)
_FATAL = re.compile(
    r"fatal error|time ?step too small|analysis failed|simulation (?:failed|aborted)", re.IGNORECASE
)
# 可能致命也可能只影响个别元件或测量，需结合是否进入测量阶段判断。
_SUSPECT = re.compile(
    r"singular matrix|undefined symbol|unknown (?:subcircuit|parameter)|no such file|could(?:n't| not) open"
    r"|reserved constant name",
    re.IGNORECASE,
)
# 这些行回显用户文本（标题、.meas 原文），其中的字样不代表出错。
_ECHO = re.compile(r"^(?:circuit:|\.|questionable use)", re.IGNORECASE)
_VERSION = re.compile(r"^\s*(LTspice\S*\s+\S+)", re.MULTILINE)
_NOT_MEASURES = {"circuit", "error", "warning", "note", "date"}


@dataclass(frozen=True)
class Measurement:
    value: complex | None  # None 表示 LTspice 报告测量失败
    expression: str = ""

    def component(self, which: str = "auto") -> float | None:
        """取实数分量；失败或非有限值返回 None。"""
        if self.value is None:
            return None
        z = self.value
        if which == "auto":
            # AC 日志把实数也写成 (dB,deg)。db() 的虚部只是换算后的相位，应丢弃；
            # 相位为 0/180° 的是带符号实数；其余才是真正的复数，取幅值。
            is_real = abs(z.imag) <= 1e-6 * abs(z) or "db(" in self.expression.lower()
            result = z.real if is_real else abs(z)
        elif which == "mag":
            result = abs(z)
        elif which == "db":
            result = 20 * math.log10(abs(z)) if abs(z) > 0 else -math.inf
        elif which == "deg":
            result = math.degrees(cmath.phase(z))
        elif which == "re":
            result = z.real
        elif which == "im":
            result = z.imag
        else:
            raise ValueError(f"未知分量 {which!r}")
        return result if math.isfinite(result) else None


@dataclass
class LogResult:
    measurements: dict[str, Measurement] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    fatal: bool = False
    version: str = ""


def _to_float(text: str) -> float:
    lowered = text.lower()
    if "nan" in lowered or "#" in lowered:
        return math.nan
    return float(lowered)


def _to_complex(text: str) -> complex:
    match = _COMPLEX.match(text)
    if not match:
        return complex(_to_float(text))
    first, is_db, second, unit = match.groups()
    a, b = _to_float(first), _to_float(second)
    if is_db:
        magnitude = 0.0 if a == -math.inf else math.inf if a > 6000 else 10 ** (a / 20)
        return cmath.rect(magnitude, math.radians(b)) if magnitude else 0j
    if unit:
        return cmath.rect(a, math.radians(b))
    return complex(a, b)


def parse_log(text: str, returns_position: Mapping[str, bool] | None = None) -> LogResult:
    """解析日志。``returns_position`` 来自网表：对应 `.meas x WHEN ...` 时取 AT 后的位置。"""
    kinds = {k.lower(): v for k, v in (returns_position or {}).items()}
    result = LogResult()
    if version := _VERSION.search(text):
        result.version = version.group(1)

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if match := _FAILED.match(line):
            result.measurements[match.group(1).lower()] = Measurement(None)
        elif _ECHO.match(line):
            continue
        elif (
            (match := _POSITION.match(line))
            and (key := match.group(1).lower()) not in _NOT_MEASURES
            # 网表信息缺失时靠大小写区分：LTspice 对 WHEN 写 "AT"，对 FIND 写 "at"。
            and kinds.get(key, match.group(2) == "AT")
        ):
            result.measurements[key] = Measurement(complex(_to_float(match.group(3))))
        elif (match := _LONG.match(line)) and match.group(1).lower() not in _NOT_MEASURES:
            name, expression, value = match.groups()
            result.measurements[name.lower()] = Measurement(_to_complex(value), expression.strip())
        elif match := _SHORT.match(line):
            result.measurements[match.group(1).lower()] = Measurement(_to_complex(match.group(2)))
        elif _FATAL.search(line):
            result.errors.append(line)
            result.fatal = True
        elif _SUSPECT.search(line):
            result.errors.append(line)
    return result
