"""适配器、规则引擎与报告共用的数据模型。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum


class BomGuardError(Exception):
    """可直接展示给用户的输入或配置错误。"""


class Severity(StrEnum):
    RED = "red"
    YELLOW = "yellow"
    GREEN = "green"
    INFO = "info"

    @property
    def label(self) -> str:
        return {"red": "红", "yellow": "黄", "green": "绿", "info": "未核查"}[self.value]

    @property
    def rank(self) -> int:
        return ["red", "yellow", "info", "green"].index(self.value)


@dataclass
class Component:
    refdes: str
    value: str = ""
    package: str = ""
    mpn: str = ""
    supplier_part: str = ""
    manufacturer: str = ""
    description: str = ""
    voltage_rating: str = ""
    current_rating: str = ""
    dnp: bool = False
    nets: list[str] = field(default_factory=list)
    source: str = ""

    @property
    def prefix(self) -> str:
        match = re.match(r"[A-Za-z]+", self.refdes)
        return match.group(0).upper() if match else ""


@dataclass
class Board:
    path: str
    format: str
    components: list[Component]
    warnings: list[str] = field(default_factory=list)


@dataclass
class Finding:
    rule: str
    check: str
    severity: Severity
    refdes: str
    message: str
    details: dict[str, str] = field(default_factory=dict)


def summarize(names: list[str], limit: int = 20) -> str:
    text = "、".join(names[:limit])
    return f"{text} 等" if len(names) > limit else text


def natural_key(text: str) -> list[tuple[int, int, str]]:
    return [
        (0, int(part), "") if part.isdecimal() else (1, 0, part.upper())
        for part in re.split(r"(\d+)", text)
        if part
    ]
