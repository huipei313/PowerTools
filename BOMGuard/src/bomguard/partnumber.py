"""按声明式规则把厂家料号解码为阻值/容值与耐压。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .packages import size_in_text
from .values import decode_digits, decode_marked


@dataclass(frozen=True)
class DecodedPart:
    kind: str
    value: float
    voltage: float | None
    pattern: str
    code: str
    confident: bool
    size: str = ""  # 英制贴片尺寸，未知为空


def _decode_code(code: str, pattern: dict[str, Any]) -> float | None:
    mode, kind = pattern.get("code", "auto"), pattern["kind"]
    value = None
    if mode in ("auto", "digits"):
        value = decode_digits(code, kind, pattern.get("multipliers"))
    if value is None and mode in ("auto", "marked"):
        value = decode_marked(code, kind)
    return value


def decode_part(
    text: str, patterns: list[dict[str, Any]], kind: str = "", confident_only: bool = False
) -> DecodedPart | None:
    """``kind`` 是位号所属类别；带 ``same_kind`` 的规则只在类别相同时参与匹配。"""
    text = unicodedata.normalize("NFKC", text or "").strip().upper()
    if not text:
        return None
    for pattern in patterns:
        confident = pattern.get("confidence", "high") == "high"
        if (confident_only and not confident) or (pattern.get("same_kind") and pattern["kind"] != kind):
            continue
        match = re.fullmatch(pattern["regex"], text)
        if not match:
            continue
        code = match.group("code")
        if not code:
            continue
        value = _decode_code(code, pattern)
        if value is None:
            continue
        volt_code = match.groupdict().get("volt")
        voltage = pattern.get("voltages", {}).get(volt_code) if volt_code else None
        size = match.groupdict().get("size") or ""
        size = pattern["sizes"].get(size, "") if "sizes" in pattern else size_in_text(size)
        return DecodedPart(pattern["kind"], value, voltage, pattern["id"], code, confident, size)
    return None


def decode_from_description(text: str, patterns: list[dict[str, Any]]) -> DecodedPart | None:
    for token in re.split(r"[\s,;，；、()（）\[\]]+", text or ""):
        if len(token) >= 8:
            decoded = decode_part(token, patterns, confident_only=True)
            if decoded:
                return decoded
    return None
