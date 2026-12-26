"""用户在 rules.yaml 的 custom_rules 中声明的“字段 + 正则”规则。"""

from __future__ import annotations

import re

from ..model import Finding, Severity
from . import Context, check_rule


@check_rule("CUSTOM")
def check_custom(context: Context) -> list[Finding]:
    findings = []
    for rule in context.config["custom_rules"]:
        def hits(component, section: str) -> list[bool]:
            conditions = (rule.get(section) or {}).items()
            return [bool(re.search(pattern, getattr(component, name), re.I)) for name, pattern in conditions]

        for component in context.board.components:
            if component.dnp or not all(hits(component, "when")):
                continue
            if not all(hits(component, "require")) or any(hits(component, "forbid")):
                fields = {**(rule.get("require") or {}), **(rule.get("forbid") or {})}
                findings.append(
                    Finding(
                        rule["id"], "custom", Severity(rule.get("severity", "yellow")), component.refdes,
                        rule["message"], {name: getattr(component, name) or "（空）" for name in fields},
                    )
                )
    return findings
