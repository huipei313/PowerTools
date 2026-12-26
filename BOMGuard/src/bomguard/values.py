"""阻值、容值及电压/电流额定值的文本解析。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

RESISTOR = "resistor"
CAPACITOR = "capacitor"

_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}
_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_NOT_TOLERANCE = r"(?<![\w.±+\-/])"

_OHM_UNIT = r"(?:Ω|ohms?|欧姆?|R(?![A-Za-z0-9]))"
_R_WITH_UNIT = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s*([mkKMG]?)\s*{_OHM_UNIT}", re.I)
_R_BARE_SUFFIX = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s?([kKMmG])(?![A-Za-z0-9.Ω])")
# 省略整数位只接受 R010 这种三位写法，避免把封装名 R0603 当成阻值。
_R_INFIX = re.compile(r"(?<![\w.±])(?:(\d+)([RrkKMm])(\d+)|([Rr])(\d{3}))(?![\w.])")

_C_WITH_UNIT = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s*([pnum]?)F(?![A-Za-z0-9])", re.I)
_C_BARE_SUFFIX = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s?([pnuPNU])(?![A-Za-z0-9.])")
_C_INFIX = re.compile(r"(?<![\w.±])(\d+)([pnuPNU])(\d+)F?(?![\w.])")

_VOLT = re.compile(rf"(?<![\w.±])({_NUM})\s*(k?)V(?:DC|AC)?(?![A-Za-z0-9])", re.I)
_AMP = re.compile(rf"(?<![\w.±])({_NUM})\s*([mu]?)A(?![A-Za-z0-9])", re.I)


@dataclass(frozen=True)
class Nominal:
    """图面标称值的候选解释；``primary`` 为最常规的一种。"""

    primary: float
    alternatives: tuple[float, ...] = ()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").replace("μ", "u")
    for source, target in (("千欧", "kΩ"), ("兆欧", "MΩ"), ("毫欧", "mΩ"), ("微法", "uF"), ("皮法", "pF"), ("纳法", "nF")):
        text = text.replace(source, target)
    return text.strip()


def _resistor_scale(prefix: str) -> float:
    # 只有 m/M（毫/兆）区分大小写。
    return _SI[{"K": "k", "g": "G"}.get(prefix, prefix)]


def _unique(values: list[float]) -> list[float]:
    result: list[float] = []
    for value in values:
        if not any(same_value(value, seen, 1e-9) for seen in result):
            result.append(value)
    return result


def find_values(text: str, kind: str) -> list[float]:
    """提取文本中带单位的全部阻值（Ω）或容值（F），忽略 ± 公差。"""
    text = normalize(text)
    found: list[float] = []
    if kind == RESISTOR:
        for number, prefix in _R_WITH_UNIT.findall(text):
            found.append(float(number) * _resistor_scale(prefix))
        for number, prefix in _R_BARE_SUFFIX.findall(text):
            found.append(float(number) * _resistor_scale(prefix))
        for whole, mark, frac, _, milli in _R_INFIX.findall(text):
            if milli:
                found.append(float(f"0.{milli}"))
            else:
                found.append(float(f"{whole}.{frac}") * (1.0 if mark in "Rr" else _resistor_scale(mark)))
    else:
        for number, prefix in _C_WITH_UNIT.findall(text):
            found.append(float(number) * _SI[prefix.lower()])
        for number, prefix in _C_BARE_SUFFIX.findall(text):
            found.append(float(number) * _SI[prefix.lower()])
        for whole, prefix, frac in _C_INFIX.findall(text):
            found.append(float(f"{whole}.{frac}") * _SI[prefix.lower()])
    return _unique(found)


def parse_nominal(text: str, kind: str) -> Nominal | None:
    """解析原理图标称值；无单位的数字按该器件类别的惯例解释。"""
    text = normalize(text)
    found = find_values(text, kind)
    if found:
        return Nominal(found[0], tuple(found[1:]))
    bare = re.match(rf"({_NUM})(?=$|[\s/,;±(])", text)
    if not bare:
        return None
    token = bare.group(1)
    literal = float(token)
    code = decode_digits(token, kind) if re.fullmatch(r"[1-9]\d{2}", token) else None
    if kind == RESISTOR:
        return Nominal(literal, (code,) if code is not None else ())
    if code is not None:
        return Nominal(code, (literal * 1e-12,))
    return None


def decode_digits(code: str, kind: str, multipliers: dict[str, float] | None = None) -> float | None:
    """解码 EIA 数字码：``472``、``4701``、``100J``（末位可为倍率字母）。"""
    if not re.fullmatch(r"\d{1,3}[0-9A-Z]", code):
        return None
    last = code[-1]
    if last.isdigit():
        factor = 10.0 ** int(last)
        if kind == CAPACITOR and last in "89":
            factor = {"8": 1e-2, "9": 1e-1}[last]
    elif multipliers and last in multipliers:
        factor = float(multipliers[last])
    else:
        return None
    return int(code[:-1]) * factor * (1e-12 if kind == CAPACITOR else 1.0)


def decode_marked(code: str, kind: str) -> float | None:
    """解码以字母代小数点的写法：``4R7``、``R010``、``4K7``、``10K``、``1M``。"""
    match = re.fullmatch(r"(\d*)([RKMLUNP])(\d*)", code)
    if not match or not (match.group(1) or match.group(3)):
        return None
    whole, mark, frac = match.groups()
    number = float(f"{whole or 0}.{frac or 0}")
    if kind == CAPACITOR:
        scale = {"R": 1e-12, "P": 1e-12, "N": 1e-9, "U": 1e-6}.get(mark)
    else:
        scale = {"R": 1.0, "K": 1e3, "M": 1e6, "L": 1e-3}.get(mark)
    return None if scale is None else number * scale


def same_value(a: float, b: float, tolerance: float) -> bool:
    return abs(a - b) <= tolerance * max(abs(a), abs(b)) + 1e-18


def find_voltages(text: str) -> list[float]:
    return [float(n) * (1e3 if p else 1.0) for n, p in _VOLT.findall(normalize(text))]


def find_currents(text: str) -> list[float]:
    return [float(n) * _SI[p.lower()] for n, p in _AMP.findall(normalize(text))]


def format_value(value: float, kind: str) -> str:
    unit = "F" if kind == CAPACITOR else "Ω"
    if value == 0:
        return f"0{unit}"
    if kind == CAPACITOR:
        steps = [("mF", 1e-3), ("uF", 1e-6), ("nF", 1e-9), ("pF", 1e-12)]
        if 1e-3 > value >= 1e-6 * 0.999999:
            steps = steps[1:]
    else:
        steps = [("GΩ", 1e9), ("MΩ", 1e6), ("kΩ", 1e3), ("Ω", 1.0), ("mΩ", 1e-3)]
    for suffix, scale in steps:
        if value >= scale * 0.999999:
            return f"{value / scale:.6g}{suffix}"
    return f"{value / steps[-1][1]:.6g}{steps[-1][0]}"
