"""终端文本与单文件离线 HTML 报告。"""

from __future__ import annotations

import re
from collections import Counter
from html import escape
from importlib import resources

from .model import Finding, Severity, natural_key

RULE_NAMES = {
    "R1": "R1 阻容值-料号一致性",
    "R2": "R2 采购信息完整性",
    "R3": "R3 降额核查（理论计算）",
    "R4": "R4 改版 Diff 审计",
}
_ICONS = {Severity.RED: "✕", Severity.YELLOW: "!", Severity.GREEN: "✓", Severity.INFO: "?"}
_ORDER = [Severity.RED, Severity.YELLOW, Severity.GREEN, Severity.INFO]


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (f.severity.rank, f.rule, natural_key(f.refdes), f.check))


def verdict(findings: list[Finding], is_diff: bool = False) -> tuple[Severity, str]:
    """一句话结论。没有红色不等于可以下单，未核查和黄色必须同时说出来。"""
    counts = Counter(f.severity for f in findings)
    red, yellow, info = (counts[s] for s in (Severity.RED, Severity.YELLOW, Severity.INFO))
    if not findings:
        return Severity.INFO, "没有产生任何检查结果，不能作为下单依据"
    if is_diff:
        if red:
            return Severity.RED, f"有 {red} 项高危改动，确认前不要投板；另有 {yellow} 项其他改动待确认"
        if yellow:
            return Severity.YELLOW, f"有 {yellow} 项改动待逐项确认"
        return Severity.GREEN, "已比较的字段没有发现改动"
    rest = f"另有 {yellow} 项黄色待确认、{info} 项未核查"
    if red:
        return Severity.RED, f"有 {red} 项红色问题，处理前不要下单；{rest}"
    if info:
        return Severity.INFO, f"没有红色问题，但有 {info} 项未核查，不等于通过；{yellow} 项黄色待确认"
    if yellow:
        return Severity.YELLOW, f"没有红色问题，{yellow} 项黄色待确认"
    return Severity.GREEN, "已执行的检查没有发现问题；未覆盖的内容仍需人工确认"


def _rule_name(rule: str) -> str:
    return RULE_NAMES.get(rule, f"{rule}（自定义）")


def _badge(severity: Severity) -> str:
    return f'<span class="badge {severity}" data-icon="{_ICONS[severity]}">{severity.label}</span>'


def _row(finding: Finding) -> str:
    details = "".join(f"<dt>{escape(k)}</dt><dd>{escape(v) or '（空）'}</dd>" for k, v in finding.details.items())
    if details:
        details = f"<details><summary>依据</summary><dl>{details}</dl></details>"
    return (
        f'<tr data-level="{finding.severity}" data-rule="{escape(finding.rule)}"><td>{_badge(finding.severity)}</td>'
        f'<td class="ref">{escape(finding.refdes) or "—"}</td><td>{escape(finding.rule)}</td>'
        f'<td class="message">{escape(finding.message)}{details}</td></tr>'
    )


def _rule_bars(findings: list[Finding]) -> str:
    counts: dict[str, Counter] = {}
    for finding in findings:
        counts.setdefault(finding.rule, Counter())[finding.severity] += 1
    if not counts:
        return '<p class="meta">没有检查结果</p>'
    longest = max(sum(c.values()) for c in counts.values())
    lines = []
    for rule in sorted(counts):
        total = sum(counts[rule].values())
        present = [s for s in _ORDER if counts[rule][s]]
        summary = "，".join(f"{s.label} {counts[rule][s]}" for s in present)
        bars = "".join(
            f'<i class="{s}" style="flex:{counts[rule][s]}" title="{s.label} {counts[rule][s]}"></i>' for s in present
        )
        lines.append(
            f'<div class="rule"><span>{escape(_rule_name(rule))}</span>'
            f'<div class="bar" role="img" aria-label="{summary}" style="width:{total / longest:.2%}">{bars}</div>'
            f"<span>{total}</span></div>"
        )
    return "".join(lines)


def render_html(
    title: str, meta: list[str], notice: str, warnings: list[str], findings: list[Finding],
    conclusion: tuple[Severity, str], reminders: list[str], note: str = "",
) -> str:
    counts = Counter(f.severity for f in findings)
    parts = {
        "TITLE": escape(title),
        "META": "".join(f'<p class="meta">{escape(line)}</p>' for line in meta),
        "NOTICE": escape(notice),
        "NOTE": f'<p class="note">{escape(note)}</p>' if note else "",
        "VERDICT": f'<p class="panel verdict">{_badge(conclusion[0])}<strong>{escape(conclusion[1])}</strong></p>',
        "REMINDERS": "".join(f"<li>{escape(line)}</li>" for line in reminders),
        "TILES": "".join(
            f'<button type="button" class="tile" data-level="{s}" aria-pressed="true"><b>{counts[s]}</b>{_badge(s)}</button>'
            for s in _ORDER
        ),
        "RULES": _rule_bars(findings),
        "WARNINGS": (
            f'<section class="panel"><h2>输入提示（{len(warnings)}）</h2><ul>'
            + "".join(f"<li>{escape(w)}</li>" for w in warnings) + "</ul></section>"
        ) if warnings else "",
        "RULE_OPTIONS": "".join(
            f'<option value="{escape(r)}">{escape(_rule_name(r))}</option>' for r in sorted({f.rule for f in findings})
        ),
        "ROWS": "".join(_row(f) for f in sort_findings(findings)),
    }
    template = (resources.files("bomguard") / "report_template.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda match: parts[match.group(1)], template)


def render_text(
    findings: list[Finding], warnings: list[str], conclusion: tuple[Severity, str], show_all: bool = False
) -> str:
    counts = Counter(f.severity for f in findings)
    lines = [f"提示：{warning}" for warning in warnings]
    for finding in sort_findings(findings):
        if show_all or finding.severity in (Severity.RED, Severity.YELLOW):
            lines.append(f"[{finding.severity.label}] {finding.rule} {finding.refdes or '—'}：{finding.message}")
    lines.append("汇总：" + "，".join(f"{s.label} {counts[s]}" for s in _ORDER))
    lines.append(f"结论：{conclusion[1]}")
    return "\n".join(lines)
