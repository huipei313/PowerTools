"""封装名归一化与贴片尺寸识别。"""

from __future__ import annotations

import re

_CHIP = re.compile(r"(?<!\d)(01005|0201|0402|0603|0805|1206|1210|1806|1808|1812|2010|2220|2512)(?!\d)")
_LOST_ZERO = {"201": "0201", "402": "0402", "603": "0603", "805": "0805"}


def package_key(text: str) -> str:
    text = text.rsplit(":", 1)[-1].strip().upper()
    return re.sub(r"[^\w.]+|_", "", _LOST_ZERO.get(text, text))


def size_in_text(text: str) -> str:
    """文本中唯一的英制贴片尺寸；阵列器件、没有尺寸或有多个尺寸时返回空串。"""
    if re.search(r"array|排阻|排容|\dx\d{4}", text, re.I):
        return ""
    # KiCad 的 0603_1608Metric 只取英制部分；裸公制名称无法与英制可靠区分，不做换算。
    sizes = set(_CHIP.findall(re.sub(r"_\d{4,5}Metric", "", text)))
    return sizes.pop() if len(sizes) == 1 else ""


def chip_size(package: str) -> str:
    package = package.rsplit(":", 1)[-1].strip()
    return size_in_text(_LOST_ZERO.get(package, package))
