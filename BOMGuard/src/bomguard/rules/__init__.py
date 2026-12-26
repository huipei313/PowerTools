"""规则注册表：每条规则是 ``(Context) -> list[Finding]``，新增规则只需注册一个函数。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..config import Rails
from ..model import Board, Component, Finding, Severity


@dataclass
class Context:
    board: Board
    config: dict[str, Any]
    rails: Rails | None = None

    def kind_of(self, component: Component) -> str:
        for kind, prefixes in self.config["component_kinds"].items():
            if component.prefix in {p.upper() for p in prefixes}:
                return kind
        return ""

    def ignored(self, component: Component) -> bool:
        return component.prefix in {p.upper() for p in self.config["ignore_prefixes"]}


CheckRule = Callable[[Context], list[Finding]]
CHECK_RULES: dict[str, CheckRule] = {}


def check_rule(rule_id: str) -> Callable[[CheckRule], CheckRule]:
    def register(function: CheckRule) -> CheckRule:
        CHECK_RULES[rule_id] = function
        return function

    return register


def severity_of(options: dict[str, Any], check: str) -> Severity | None:
    level = options["severity"][check]
    return None if level == "off" else Severity(level)


from . import custom, derating, sourcing, value_match  # noqa: E402,F401  注册内置规则


def run_checks(context: Context) -> list[Finding]:
    findings: list[Finding] = []
    for rule_id, rule in CHECK_RULES.items():
        if rule_id not in context.config["rules"] or context.config["rules"][rule_id]["enabled"]:
            findings.extend(rule(context))
    return findings
