"""R3：依据 rails.yaml 的耐压、电流与电阻功率降额核查（理论计算）。"""

from __future__ import annotations

import re
from typing import Any

from ..config import ComponentLimit, NetLimit
from ..model import Component, Finding, Severity
from ..partnumber import decode_from_description, decode_part
from ..values import RESISTOR, bare_number, find_currents, find_powers, find_voltages, parse_nominal
from . import Context, check_rule, severity_of


_QUANTITIES = {"V": "电压", "A": "电流", "W": "功率"}


def _choose(candidates: list[tuple[str, list[float]]], unit: str, conservative: bool) -> tuple[float | None, str]:
    """多个来源或多个数值不一致时取最小值；无法判断哪个是额定值的器件则不核查。"""
    found = [(value, source) for source, values in candidates for value in values if value > 0]
    if not found:
        return None, f"找不到额定{_QUANTITIES[unit]}"
    rating, source = min(found, key=lambda item: item[0])
    if len({value for value, _ in found}) == 1:
        return rating, source
    listing = "、".join(f"{s} {v:g}{unit}" for v, s in found)
    if not conservative:
        return None, f"BOM 中有多个候选额定值（{listing}），请在 rails.yaml 中用 rated_ 字段指定"
    return rating, f"存在多个数值，取最小值：{listing}"


def _voltage_rating(component: Component, limit: ComponentLimit, context: Context,
                    conservative: bool) -> tuple[float | None, str]:
    if limit.rated_voltage is not None:
        return limit.rated_voltage, "rails.yaml 指定"
    options = context.config["rules"]["R1"]
    patterns = options["extra_part_number_patterns"] + options["part_number_patterns"]
    decoded = decode_part(component.mpn, patterns, "capacitor") or decode_from_description(
        component.description, patterns
    )
    return _choose([
        ("耐压列", find_voltages(component.voltage_rating) or bare_number(component.voltage_rating)),
        ("标称值", find_voltages(component.value)),
        ("商品描述", find_voltages(component.description)),
        ("厂家料号", [decoded.voltage] if decoded and decoded.voltage else []),
    ], "V", conservative)


def _current_rating(component: Component, limit: ComponentLimit, conservative: bool) -> tuple[float | None, str]:
    if limit.rated_current is not None:
        return limit.rated_current, "rails.yaml 指定"
    return _choose([
        ("额定电流列", find_currents(component.current_rating) or bare_number(component.current_rating)),
        ("标称值", find_currents(component.value)),
        ("商品描述", find_currents(component.description)),
    ], "A", conservative)


def _resistance(component: Component, context: Context) -> tuple[float | None, str]:
    options = context.config["rules"]["R1"]
    decoded = decode_part(
        component.mpn, options["extra_part_number_patterns"] + options["part_number_patterns"], RESISTOR, True
    )
    if decoded and decoded.kind == RESISTOR:
        return decoded.value, "厂家料号"
    nominal = parse_nominal(component.value, RESISTOR)
    if nominal is None:
        return None, "阻值无法解析"
    return (None, "阻值有多种读法") if nominal.alternatives else (nominal.primary, "标称值")


def _net_voltage(nets: list[NetLimit | None]) -> tuple[float, str, bool] | None:
    known = [net for net in nets if net and net.voltage_max is not None]
    if not known:
        return None
    text = "、".join(f"{n.name} [{n.voltage_min:g}, {n.voltage_max:g}] V" for n in known)
    if len(known) == 1:
        return max(abs(known[0].voltage_min), abs(known[0].voltage_max)), text + "，另一端按 0V 估算", False
    stress = max(n.voltage_max for n in known) - min(n.voltage_min for n in known)
    if len(known) == 2:
        a, b = known
        stress = max(abs(a.voltage_max - b.voltage_min), abs(b.voltage_max - a.voltage_min))
    return stress, text, len(known) == len(nets)


class _Checker:
    def __init__(self, context: Context) -> None:
        self.context = context
        self.options = context.config["rules"]["R3"]
        self.findings: list[Finding] = []

    def add(self, check: str, severity: Severity | None, refdes: str, message: str, details: dict[str, str]) -> None:
        if severity:
            self.findings.append(Finding("R3", check, severity, refdes, message, {"数据来源": "理论计算", **details}))

    def compare(self, refdes: str, quantity: str, unit: str, stress: float, origin: str,
                rating: tuple[float | None, str], limits: dict[str, Any], exact: bool = True) -> None:
        details = {f"最大工作{quantity}": f"{stress:g}{unit}（{origin}）"}
        if rating[0] is None:
            self.unverified(refdes, f"{rating[1]}，未核查", details)
            return
        ratio = stress / rating[0]
        details |= {
            f"额定{quantity}": f"{rating[0]:g}{unit}（{rating[1]}）",
            "使用率": f"{ratio:.1%}",
            "阈值": f"黄 > {limits['yellow_above']:.0%}，红 > {limits['red_above']:.0%}",
        }
        message = f"{quantity}使用率 {ratio:.0%}（{stress:.3g}{unit} / {rating[0]:g}{unit}）"
        if ratio > limits["red_above"] and exact:
            self.add("over_limit", severity_of(self.options, "over_limit"), refdes, f"{message}，超过红线", details)
        elif ratio > limits["yellow_above"]:
            suffix = "，余量不足" if exact else "，因另一端网络未定义，仅为估算"
            self.add("low_margin", severity_of(self.options, "low_margin"), refdes, message + suffix, details)
        elif exact:
            self.add("margin_ok", Severity.GREEN, refdes, f"{message}，余量充足", details)
        else:
            self.unverified(refdes, f"{message}，但另一端网络未在 rails.yaml 定义", details)

    def unverified(self, refdes: str, message: str, details: dict[str, str] | None = None) -> None:
        self.add("unverified", severity_of(self.options, "unverified"), refdes, message, details or {})

    def capacitor_limits(self, component: Component) -> dict[str, Any]:
        text = " ".join((component.description, component.mpn, component.package, component.value))
        for item in self.options["capacitor_classes"]:
            if re.search(item["match"], text, re.I):
                return item
        return self.options["capacitor"]

    def run(self) -> list[Finding]:
        rails = self.context.rails
        assert rails is not None
        seen = {component.refdes.upper() for component in self.context.board.components}
        for name in rails.components:
            if name not in seen:
                self.unverified(name, "rails.yaml 中声明的位号在 BOM 里不存在")
        for component in self.context.board.components:
            kind = self.context.kind_of(component)
            limit = rails.components.get(component.refdes.upper(), ComponentLimit())
            declared = limit.voltage_max is not None or limit.current_max is not None
            if component.dnp or not (kind in ("capacitor", "fuse") or declared):
                continue
            self.check(component, kind, limit)
        return self.findings

    def check_power(self, component: Component, limit: ComponentLimit) -> bool:
        resistance, origin = _resistance(component, self.context)
        if resistance is None:
            self.unverified(component.refdes, f"{origin}，无法计算电阻功率，未核查")
            return True
        if resistance == 0:
            if limit.current_max is None:
                self.unverified(component.refdes, "0Ω 电阻不能按电压计算功率，请声明 current_max 和 rated_current")
            return limit.current_max is None
        powers = []
        if limit.voltage_max is not None:
            powers.append((limit.voltage_max**2 / resistance, f"U²/R，U={limit.voltage_max:g}V"))
        if limit.current_max is not None:
            powers.append((limit.current_max**2 * resistance, f"I²R，I={limit.current_max:g}A"))
        power, formula = max(powers)
        rating = (limit.rated_power, "rails.yaml 指定") if limit.rated_power is not None else _choose([
            ("标称值", find_powers(component.value)),
            ("商品描述", find_powers(component.description)),
        ], "W", True)
        self.compare(component.refdes, "功率", "W", power, f"{formula}，R={resistance:g}Ω 取自{origin}；未计高温降额",
                     rating, self.options["resistor_power"])
        return True

    def check(self, component: Component, kind: str, limit: ComponentLimit) -> None:
        rails = self.context.rails
        conservative = kind in ("capacitor", "fuse", RESISTOR)
        names = list(dict.fromkeys(name.strip().upper() for name in component.nets))
        nets = [rails.nets.get(name) for name in names]
        if kind == "capacitor":
            voltage_limits, current_limits = self.capacitor_limits(component), self.options["other"]
        elif kind == "fuse":
            voltage_limits, current_limits = self.options["fuse_voltage"], self.options["fuse_current"]
        else:
            voltage_limits = current_limits = self.options["other"]

        voltage: tuple[float, str, bool] | None = None
        if limit.voltage_max is not None:
            voltage = (limit.voltage_max, "按位号指定", True)
        elif kind == "capacitor" and len(names) > 1:
            voltage = _net_voltage(nets)
        elif kind == "capacitor" and names:
            single = _net_voltage(nets)
            voltage = (*single[:2], False) if single else None
        elif kind == "fuse":
            # 熔断后断口可能承受整条母线电压，因此按对地电压而不是两端压差核查。
            levels = [max(abs(n.voltage_min), abs(n.voltage_max)) for n in nets if n and n.voltage_max is not None]
            voltage = (max(levels), "所接网络的最高对地电压", True) if levels else None

        current: tuple[float, str] | None = None
        if limit.current_max is not None:
            current = (limit.current_max, "按位号指定")
        elif kind == "fuse":
            loads = [n.current_max for n in nets if n and n.current_max is not None]
            current = (max(loads), "所接网络的最大电流") if loads else None

        # 电阻的主要约束是功率，BOM 里没有额定电压/电流时不另外报未核查。
        by_power = kind == RESISTOR and self.check_power(component, limit)
        if voltage:
            rating = _voltage_rating(component, limit, self.context, conservative)
            if rating[0] is not None or not by_power:
                self.compare(component.refdes, "电压", "V", voltage[0], voltage[1], rating, voltage_limits, voltage[2])
        if current:
            rating = _current_rating(component, limit, conservative)
            if rating[0] is not None or not by_power:
                self.compare(component.refdes, "电流", "A", current[0], current[1], rating, current_limits)
        elif kind == "fuse":
            self.unverified(component.refdes, "没有该保险丝的最大电流数据，未核查")
        if kind == "capacitor" and not voltage:
            reason = "所接网络均未在 rails.yaml 定义" if names else "输入中没有网络信息，也未按位号声明工作电压"
            self.unverified(component.refdes, f"{reason}，未核查")


@check_rule("R3")
def check_derating(context: Context) -> list[Finding]:
    return _Checker(context).run() if context.rails is not None else []
