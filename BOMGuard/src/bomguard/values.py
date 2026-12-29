"""阻值、容值及电压/电流额定值的文本解析。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

RESISTOR = "resistor"
CAPACITOR = "capacitor"

_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}
_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_NOT_TOLERANCE = r"(?<![A-Za-z0-9_.±+\-])"

_UNIT = r"(?:[pnumkKMGR]?(?:Ω|ohms?|F|V|A|W)|[pnukKMR])"
_DECIMAL_COMMA = re.compile(
    rf"(?<![A-Za-z0-9_.,])(?:(0),(\d+)|(\d{{1,3}}),(\d{{1,2}}))(?=\s*{_UNIT}(?![A-Za-z0-9]))", re.I
)
_THOUSANDS = re.compile(r"(?<![A-Za-z0-9_.,±])[1-9]\d{0,2}(?:,\d{3})+(?!\d|,\d)")
_THIN_GROUPS = re.compile(r"(?<![A-Za-z0-9_.,±])[1-9]\d{0,2}(?:[\u00a0\u2009\u202f'’]\d{3})+(?!\d)")
_SPACED_ZEROS = re.compile(rf"(?<![A-Za-z0-9_.,±])[1-9]\d{{0,2}}(?: 000)+(?=\s*{_UNIT}(?![A-Za-z0-9]))", re.I)
# 10K1%、4K71%：公差紧跟在数值后面，先拆开。
_GLUED_TOLERANCE = re.compile(
    rf"(?<![A-Za-z0-9_.±])({_NUM}(?:[KMRpnu]|[pnumkKMG]?(?:Ω|F|ohm))\d*?)(0\.1|0\.25|0\.5|1|2|5|10|20)%", re.I
)
_POWER_FRACTION = re.compile(r"(?<![A-Za-z0-9_.])\d+/\d+\s*W(?![A-Za-z])", re.I)
_CHIP_SIZE = re.compile(r"01005|0\d{3}|1206|1210|1806|1808|1812|2010|2220|2512")
# 全大写时分不清词头：MOHM 可能是兆欧或毫欧，MF 可能是毫法或微法。值为另一种读法的倍率。
_AMBIGUOUS_UNITS = {
    RESISTOR: (re.compile(r"\d\s*MOHMS?(?![A-Za-z])"), 1e-9),
    CAPACITOR: (re.compile(r"\d\s*MF(?![A-Za-z0-9])"), 1e-3),
}

_OHM_UNIT = r"(?:Ω|ohms?|欧姆?|R(?![A-Za-z0-9]))"
_R_WITH_UNIT = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s*([mkKMG]?)\s*{_OHM_UNIT}", re.I)
_R_BARE_SUFFIX = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s?([kKMmG])(?![A-Za-z0-9.Ω])")
# 省略整数位只接受 R010 这种三位写法，避免把封装名 R0603 当成阻值。
_R_INFIX = re.compile(r"(?<![A-Za-z0-9_.±])(?:(\d+)([RrkKMm])(\d+)|([Rr])(\d{3}))(?![A-Za-z0-9_.])")

_C_WITH_UNIT = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s*([pnum]?)F(?![A-Za-z0-9])", re.I)
_C_BARE_SUFFIX = re.compile(rf"{_NOT_TOLERANCE}({_NUM})\s?([pnuPNU])(?![A-Za-z0-9.])")
_C_INFIX = re.compile(r"(?<![A-Za-z0-9_.±])(\d+)([pnuPNU])(\d+)F?(?![A-Za-z0-9_.])")

_AFTER_AC_DC = r"(?:(?<![A-Za-z0-9_.±])|(?<=AC)|(?<=DC))"
_VOLT = re.compile(rf"{_AFTER_AC_DC}({_NUM})\s*(k?)V(?:DC|AC)?(?![A-Za-z0-9])", re.I)
_VOLT_INFIX = re.compile(r"(?<![A-Za-z0-9_.±])(\d+)V(\d)(?![A-Za-z0-9_.])", re.I)
_WATT = re.compile(rf"(?<![A-Za-z0-9_.±/])(?:(\d+)/(\d+)|({_NUM}))\s*([mk]?)W(?:atts?)?(?![A-Za-z0-9])", re.I)
_AMP = re.compile(rf"{_AFTER_AC_DC}({_NUM})\s*([num]?)A(?![A-Za-z0-9])", re.I)


@dataclass(frozen=True)
class Nominal:
    """图面标称值的候选解释；``primary`` 为最常规的一种。"""

    primary: float
    alternatives: tuple[float, ...] = ()


def normalize(text: str) -> str:
    text = _THIN_GROUPS.sub(lambda m: re.sub(r"\D", "", m[0]), text or "")
    text = unicodedata.normalize("NFKC", text).replace("μ", "u")
    for source, target in (("千欧", "kΩ"), ("兆欧", "MΩ"), ("毫欧", "mΩ"), ("微法", "uF"), ("皮法", "pF"), ("纳法", "nF")):
        text = text.replace(source, target)
    text = _THOUSANDS.sub(lambda m: m[0].replace(",", ""), text)
    text = _SPACED_ZEROS.sub(lambda m: m[0].replace(" ", ""), text)
    text = _DECIMAL_COMMA.sub(lambda m: f"{m[1] or m[3]}.{m[2] or m[4]}", text)
    return _GLUED_TOLERANCE.sub(r"\1 \2%", text).strip()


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
    text = _POWER_FRACTION.sub(" ", normalize(text))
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
        found = [value for value in found if value > 0]
    return _unique(found)


def parse_nominal(text: str, kind: str) -> Nominal | None:
    """解析原理图标称值；无单位的数字按该器件类别的惯例解释。"""
    # 1,000 通常是千分位，但在部分地区表示 1.000，保留为次选。
    grouped = _THOUSANDS.search(text or "")
    text = _POWER_FRACTION.sub(" ", normalize(text)).strip()
    text = re.sub(r"^(\d{1,3}),(\d{1,2})(?=$|\s)", r"\1.\2", text)
    found = find_values(text, kind)
    if found:
        others = found[1:]
        if kind == RESISTOR and re.match(rf"{_NUM}\s?m(?![A-Za-z0-9Ω])", text):
            others.append(found[0] * 1e9)
        elif factor := second_reading(text, kind):
            others.append(found[0] * factor)
        if grouped:
            others.append(found[0] * 1e-3)
        return Nominal(found[0], tuple(others))
    bare = re.match(rf"({_NUM})(?=$|[\s/,;±(])", text)
    if not bare or _CHIP_SIZE.fullmatch(bare.group(1)):
        return None
    token = bare.group(1)
    literal = float(token)
    digits = r"[1-9]\d{2,3}" if kind == RESISTOR else r"[1-9]\d{2}"
    code = decode_digits(token, kind) if re.fullmatch(digits, token) else None
    if kind == RESISTOR:
        others = [code] if code is not None else []
        return Nominal(literal, tuple(others + ([literal * 1e-3] if grouped else [])))
    if code is not None:
        return Nominal(code, (literal * 1e-12,))
    return None


def second_reading(text: str, kind: str) -> float | None:
    """单位大小写有歧义时，返回另一种读法相对于默认读法的倍率。"""
    pattern, factor = _AMBIGUOUS_UNITS[kind]
    return factor if pattern.search(normalize(text)) else None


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
    text = normalize(text)
    plain = [float(n) * (1e3 if p else 1.0) for n, p in _VOLT.findall(text)]
    return plain + [float(f"{whole}.{frac}") for whole, frac in _VOLT_INFIX.findall(text)]


def find_currents(text: str) -> list[float]:
    return [float(n) * _SI[p.lower()] for n, p in _AMP.findall(normalize(text))]


def find_powers(text: str) -> list[float]:
    # 器件额定功率没有兆瓦级，100MW 按 100mW 读。
    scale = {"": 1.0, "m": 1e-3, "k": 1e3}
    return [
        (float(top) / float(bottom) if top and float(bottom) else float(number or 0)) * scale[prefix.lower()]
        for top, bottom, number, prefix in _WATT.findall(normalize(text))
    ]


def bare_number(text: str) -> list[float]:
    """额定值列中不带单位的数字。"""
    text = re.sub(r"^(\d{1,3}),(\d{1,2})$", r"\1.\2", normalize(text))
    return [float(text)] if re.fullmatch(r"\d+(?:\.\d+)?", text) else []


def format_value(value: float, kind: str) -> str:
    unit = "F" if kind == CAPACITOR else "Ω"
    if value == 0:
        return f"0{unit}"
    if kind == CAPACITOR:
        steps = [("uF", 1e-6), ("nF", 1e-9), ("pF", 1e-12)]
    else:
        steps = [("GΩ", 1e9), ("MΩ", 1e6), ("kΩ", 1e3), ("Ω", 1.0), ("mΩ", 1e-3)]
    for suffix, scale in steps:
        if value >= scale * 0.999999:
            return f"{value / scale:.6g}{suffix}"
    return f"{value / steps[-1][1]:.6g}{steps[-1][0]}"
