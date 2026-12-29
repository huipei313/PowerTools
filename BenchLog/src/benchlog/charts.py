"""Dependency-free SVG point/line charts over ordered categories."""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from html import escape

LIGHT_VARS = (
    "--surface:#ffffff;--ink:#191919;--ink2:#666666;--grid:#e7e7e7;--axis:#c2c2c2;"
    "--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#6a4ce2;--s5:#008a17"
)
DARK_VARS = (
    "--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;"
    "--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#9887ef;--s5:#0aac23"
)
CHART_CSS = (
    "svg.chart{font-family:system-ui,-apple-system,'Segoe UI','Microsoft YaHei',sans-serif}"
    "svg.chart .bg{fill:var(--surface)}"
    "svg.chart text{fill:var(--ink2);font-size:12px}"
    "svg.chart text.title{fill:var(--ink);font-size:15px;font-weight:600}"
    "svg.chart .grid{stroke:var(--grid);stroke-width:1}"
    "svg.chart .axis{stroke:var(--axis);stroke-width:1}"
    "svg.chart .line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}"
    "svg.chart .mark{stroke:var(--surface);stroke-width:2}"
    "svg.chart .band{fill:transparent}"
    "svg.chart .band:hover,svg.chart .band:focus{fill:var(--ink);fill-opacity:.06;outline:none}"
    + "".join(f"svg.chart .f{i}{{fill:var(--s{i})}}svg.chart .l{i}{{stroke:var(--s{i})}}" for i in range(1, 6))
)

RECORD_SLOT = 2
BASELINE_SLOTS = (1, 3, 4, 5)
_SHAPES = {1: "square", 2: "circle", 3: "diamond", 4: "triangle", 5: "square"}

_LEFT, _RIGHT, _PLOT_HEIGHT, _LINE_HEIGHT = 72, 24, 220, 18


def plottable(value: float) -> bool:
    """Axis arithmetic overflows or underflows near the float limits; such values are typing errors anyway."""
    return value == 0 or 1e-100 <= abs(value) <= 1e100


@dataclass(frozen=True)
class Series:
    name: str
    slot: int
    points: list[tuple[int, float]]  # (category index, value); repeats per category are allowed


def _text_width(text: str) -> float:
    return sum(12.5 if unicodedata.east_asian_width(c) in "WF" else 7 for c in text)


def _wrap(text: str, width: float, max_lines: int = 2) -> list[str]:
    lines = [""]
    for char in text:
        if _text_width(lines[-1] + char) > width:
            if len(lines) == max_lines:
                lines[-1] = lines[-1][:-1] + "…"
                break
            lines.append("")
        lines[-1] += char
    return [line.strip() for line in lines]


def _ticks(low: float, high: float) -> list[float]:
    if high - low <= max(abs(low), abs(high)) * 1e-9:
        pad = abs(high) * 0.05 or 1.0
        low, high = low - pad, high + pad
    raw = (high - low) / 4
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw * 0.999)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [i * step for i in range(first, last + 1)]


def _marker(x: float, y: float, slot: int) -> str:
    css = f'class="mark f{slot}"'
    shape = _SHAPES[slot]
    if shape == "circle":
        return f'<circle {css} cx="{x:.1f}" cy="{y:.1f}" r="5.5"/>'
    if shape == "square":
        return f'<rect {css} x="{x - 5:.1f}" y="{y - 5:.1f}" width="10" height="10" rx="1"/>'
    offsets = [(0, -7), (7, 0), (0, 7), (-7, 0)] if shape == "diamond" else [(0, -7), (6.5, 5), (-6.5, 5)]
    points = " ".join(f"{x + dx:.1f},{y + dy:.1f}" for dx, dy in offsets)
    return f'<polygon {css} points="{points}"/>'


def render(
    title: str, subtitle: str, unit: str, categories: list[str], series: list[Series],
    *, include_zero: bool = False, digits: int = 6, standalone: bool = True,
) -> str:
    """Draw every point; lines join per-category means and break where a category has no data."""
    series = [s for s in series if s.points]
    values = [v for s in series for _, v in s.points] + ([0.0] if include_zero else [])
    if not values:
        raise ValueError(f"图表没有任何数据点：{title}")
    ticks = _ticks(min(values), max(values))
    low, high = ticks[0], ticks[-1]

    width = max(720, _LEFT + _RIGHT + 96 * len(categories))
    legend, x, row = [], 20.0, 0
    for s in series:
        entry = 28 + _text_width(s.name)
        if x > 20 and x + entry > width - 20:
            x, row = 20.0, row + 1
        legend.append((x, row, s))
        x += entry + 18
    subtitle_lines = _wrap(subtitle, width - 40, 3)
    legend_top = 34 + _LINE_HEIGHT * len(subtitle_lines) + 12
    top = legend_top + _LINE_HEIGHT * (row + 1) + 26
    bottom = top + _PLOT_HEIGHT
    height = bottom + 52
    slot_width = (width - _LEFT - _RIGHT) / len(categories)

    def px(index: int) -> float:
        return _LEFT + slot_width * (index + 0.5)

    def py(value: float) -> float:
        return bottom - (value - low) / (high - low) * _PLOT_HEIGHT

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" class="chart" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" style="min-width:{width}px" role="group" aria-label="{escape(title)}">'
    ]
    if standalone:
        out.append(f"<style>svg.chart{{{LIGHT_VARS}}}{CHART_CSS}</style>")
    out.append(f'<rect class="bg" width="{width}" height="{height}"/>')
    out.append(f'<text class="title" x="20" y="28">{escape(title)}</text>')
    for i, line in enumerate(subtitle_lines):
        out.append(f'<text x="20" y="{28 + _LINE_HEIGHT * (i + 1)}">{escape(line)}</text>')
    for x, row, s in legend:
        y = legend_top + _LINE_HEIGHT * row
        out.append(_marker(x + 7, y, s.slot))
        out.append(f'<text x="{x + 20:.1f}" y="{y + 4}">{escape(s.name)}</text>')

    out.append(f'<text x="{_LEFT - 10}" y="{top - 12}" text-anchor="end">{escape(unit)}</text>')
    for tick in ticks:
        y = py(tick)
        css = "axis" if tick == 0 or tick == low else "grid"
        out.append(f'<line class="{css}" x1="{_LEFT}" x2="{width - _RIGHT}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(f'<text x="{_LEFT - 10}" y="{y + 4:.1f}" text-anchor="end">{tick:.10g}</text>')
    for index, category in enumerate(categories):
        for i, line in enumerate(_wrap(category, slot_width - 8)):
            out.append(
                f'<text x="{px(index):.1f}" y="{bottom + 20 + i * 16}" text-anchor="middle">{escape(line)}</text>'
            )

    for s in series:
        out += _polylines(s, px, py)
    for s in series:
        out += [_marker(px(i), py(v), s.slot) for i, v in s.points]

    for index, category in enumerate(categories):
        lines = [category]
        for s in series:
            found = [f"{v:.{digits}g}" for i, v in s.points if i == index]
            lines.append(f"{s.name}：{'、'.join(found) + ' ' + unit if found else '无数据'}".rstrip())
        tip = escape("\n".join(lines))
        band = (
            f'<rect class="band" x="{_LEFT + slot_width * index:.1f}" y="{top}" '
            f'width="{slot_width:.1f}" height="{_PLOT_HEIGHT}"'
        )
        if standalone:
            out.append(f"{band}><title>{tip}</title></rect>")
        else:
            out.append(f'{band} tabindex="0" role="img" aria-label="{tip}" data-tip="{tip}"/>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _polylines(s: Series, px, py) -> list[str]:
    grouped: dict[int, list[float]] = {}
    for index, value in s.points:
        grouped.setdefault(index, []).append(value)
    segments: list[list[int]] = []
    for index in sorted(grouped):
        if segments and segments[-1][-1] == index - 1:
            segments[-1].append(index)
        else:
            segments.append([index])
    lines = []
    for segment in segments:
        if len(segment) > 1:
            points = " ".join(f"{px(i):.1f},{py(sum(grouped[i]) / len(grouped[i])):.1f}" for i in segment)
            lines.append(f'<polyline class="line l{s.slot}" points="{points}"/>')
    return lines
