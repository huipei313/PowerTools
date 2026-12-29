"""故障注入：每个故障声明“何时激活、强度多大、作用在谁身上”。"""

from __future__ import annotations

import fnmatch
import math
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from ..errors import ConfigError, UnknownNameError
from ..plugins import resolve
from .preset import OPS, ParamSpec, check_keys, number


class Effects:
    """当前生效的全部故障作用，由引擎在每次变化时重建。"""

    def __init__(self) -> None:
        self.param_scale: dict[str, float] = {}
        self.param_add: dict[str, float] = {}
        self.param_set: dict[str, tuple[float, float]] = {}  # 目标值、强度
        self.sensor_gain: dict[str, float] = {}
        self.sensor_bias: dict[str, float] = {}
        self.sensor_noise: dict[str, float] = {}
        self.sensor_open: dict[str, float] = {}
        self.sensor_stuck: set[str] = set()
        self.comm_loss: list[tuple[str, float]] = []
        self.flags: dict[str, float] = {}
        self.trips: list[str] = []


class Context:
    """故障声明可引用的名字集合，用于加载期校验。"""

    def __init__(self, params: dict[str, ParamSpec], sensors: set[str], signals: set[str],
                 protections: set[str], flags: set[str]):
        self.params, self.sensors, self.signals = params, sensors, signals
        self.protections, self.flags = protections, flags


class Fault(ABC):
    """故障插件接口：子类实现 configure 与 apply。"""

    OPTIONS: set[str] = set()
    COMMON = {"label", "description", "trigger", "duration", "ramp", "pulse"}

    def __init__(self, raw: dict[str, Any], where: str, ctx: Context):
        check_keys(raw, where, {"id", "type", "target"}, self.COMMON | self.OPTIONS)
        self.id = str(raw["id"])
        self.type = str(raw["type"])
        self.target = str(raw["target"])
        self.label = str(raw.get("label", self.id))
        self.description = str(raw.get("description", ""))
        self.duration = number(raw["duration"], f"{where}.duration") if "duration" in raw else None
        self.ramp = number(raw.get("ramp", 0), f"{where}.ramp")
        self.pulse_period = self.pulse_duty = 0.0
        if "pulse" in raw:
            pulse = check_keys(raw["pulse"], f"{where}.pulse", {"period"}, {"duty"})
            self.pulse_period = number(pulse["period"], f"{where}.pulse.period")
            self.pulse_duty = number(pulse.get("duty", 0.5), f"{where}.pulse.duty")
            if self.pulse_period <= 0 or not 0 < self.pulse_duty < 1:
                raise ConfigError(f"{where}.pulse 需满足 period > 0 且 0 < duty < 1")
        self._parse_trigger(raw.get("trigger", "manual"), f"{where}.trigger", ctx)
        self.raw, self.where = raw, where
        self.configure(raw, where, ctx)
        self.active_since: float | None = None
        self.armed = self.auto
        self.k = 0.0

    def _parse_trigger(self, raw: Any, where: str, ctx: Context) -> None:
        self.at: float | None = None
        self.after_enable: float | None = None
        self.when: tuple | None = None
        self.auto = raw != "manual"
        if not self.auto:
            return
        check_keys(raw, where, set(), {"at", "after_enable", "when"})
        if len(raw) != 1:
            raise ConfigError(f"{where} 只能是 manual、at、after_enable、when 之一")
        if "at" in raw:
            self.at = number(raw["at"], f"{where}.at")
        elif "after_enable" in raw:
            self.after_enable = number(raw["after_enable"], f"{where}.after_enable")
        else:
            cond = check_keys(raw["when"], f"{where}.when", {"signal", "op", "value"})
            if cond["signal"] not in ctx.signals:
                raise ConfigError(f"{where}.when 引用了未知信号 {cond['signal']!r}")
            if cond["op"] not in OPS:
                raise ConfigError(f"{where}.when.op 只能是 {' '.join(OPS)}")
            self.when = (str(cond["signal"]), OPS[cond["op"]], number(cond["value"], f"{where}.when.value"))

    @abstractmethod
    def configure(self, raw: dict[str, Any], where: str, ctx: Context) -> None: ...

    @abstractmethod
    def apply(self, fx: Effects, k: float) -> None:
        """把强度 k（0~1）的作用写入 fx。"""

    def should_fire(self, t: float, sig: dict[str, float], enabled_at: float | None) -> bool:
        if self.at is not None:
            return t >= self.at
        if self.after_enable is not None:
            return enabled_at is not None and t - enabled_at >= self.after_enable
        name, op, value = self.when
        return op(sig[name], value)

    def intensity(self, t: float) -> float:
        age = t - self.active_since
        if self.pulse_period and age % self.pulse_period >= self.pulse_duty * self.pulse_period:
            return 0.0
        return min(1.0, age / self.ramp) if self.ramp > 0 else 1.0

    def next_pulse(self, t: float) -> tuple[float, float] | None:
        """t 时刻起（含）下一个脉冲的开始时刻与持续时间；非脉冲故障返回 None。"""
        if self.active_since is None or not self.pulse_period:
            return None
        k = math.ceil((t - self.active_since) / self.pulse_period - 1e-6)
        return self.active_since + max(0, k) * self.pulse_period, self.pulse_duty * self.pulse_period

    def describe(self) -> dict:
        return {"id": self.id, "label": self.label, "type": self.type, "target": self.target,
                "description": self.description, "auto": self.auto}


class ParamDrift(Fault):
    OPTIONS = {"mode", "value"}
    DEFAULT_MODE = "scale"

    def configure(self, raw, where, ctx):
        if self.target not in ctx.params:
            raise ConfigError(f"{where}.target 不是已声明的参数：{self.target}")
        self.mode = raw.get("mode", self.DEFAULT_MODE)
        if self.mode not in ("scale", "add", "set"):
            raise ConfigError(f"{where}.mode 只能是 scale / add / set")
        if "value" not in raw:
            raise ConfigError(f"{where} 缺少字段：value")
        self.value = number(raw["value"], f"{where}.value")

    def apply(self, fx, k):
        if self.mode == "scale":
            fx.param_scale[self.target] = fx.param_scale.get(self.target, 1.0) * (1 + (self.value - 1) * k)
        elif self.mode == "add":
            fx.param_add[self.target] = fx.param_add.get(self.target, 0.0) + self.value * k
        else:
            fx.param_set[self.target] = (self.value, k)


class Overload(ParamDrift):
    DEFAULT_MODE = "add"


class _SensorFault(Fault):
    def configure(self, raw, where, ctx):
        if self.target not in ctx.sensors:
            raise ConfigError(f"{where}.target 不是已声明的传感器：{self.target}")
        self.value = number(raw.get("value", 0), f"{where}.value")
        self.gain = number(raw.get("gain", 1), f"{where}.gain")


class SensorBias(_SensorFault):
    OPTIONS = {"value", "gain"}

    def apply(self, fx, k):
        fx.sensor_bias[self.target] = fx.sensor_bias.get(self.target, 0.0) + self.value * k
        fx.sensor_gain[self.target] = fx.sensor_gain.get(self.target, 1.0) * (1 + (self.gain - 1) * k)


class SensorOpen(_SensorFault):
    OPTIONS = {"value"}

    def apply(self, fx, k):
        fx.sensor_open[self.target] = self.value


class SensorStuck(_SensorFault):
    def apply(self, fx, k):
        fx.sensor_stuck.add(self.target)


class SensorNoise(_SensorFault):
    OPTIONS = {"value"}

    def apply(self, fx, k):
        fx.sensor_noise[self.target] = fx.sensor_noise.get(self.target, 0.0) + self.value * k


class CommLoss(Fault):
    """target 为协议适配器名，支持通配符。"""

    OPTIONS = {"probability"}

    def configure(self, raw, where, ctx):
        self.probability = number(raw.get("probability", 1), f"{where}.probability")
        if not 0 <= self.probability <= 1:
            raise ConfigError(f"{where}.probability 需在 0~1 之间")

    def apply(self, fx, k):
        fx.comm_loss.append((self.target, self.probability * k))


class ForcedTrip(Fault):
    def configure(self, raw, where, ctx):
        if self.target not in ctx.protections:
            raise ConfigError(f"{where}.target 不是已声明的保护：{self.target}")

    def apply(self, fx, k):
        fx.trips.append(self.target)


class PlantFlag(Fault):
    """直接传给对象 step(..., faults) 的标志，由对象自行解释。"""

    OPTIONS = {"value"}

    def configure(self, raw, where, ctx):
        if self.target not in ctx.flags:
            raise ConfigError(f"{where}.target 不是该对象支持的故障标志：{self.target}")
        self.value = number(raw.get("value", 1), f"{where}.value")

    def apply(self, fx, k):
        fx.flags[self.target] = self.value * k


class FaultEngine:
    def __init__(self, specs: list[Any], ctx: Context, base_dir: Path):
        self.faults: dict[str, Fault] = {}
        for i, raw in enumerate(specs):
            where = f"faults[{i}]"
            if not isinstance(raw, dict) or "type" not in raw:
                raise ConfigError(f"{where} 缺少字段：type")
            fault = resolve("fault", str(raw["type"]), base_dir)(raw, where, ctx)
            if fault.id in self.faults:
                raise ConfigError(f"faults.id 重复：{fault.id}")
            self.faults[fault.id] = fault
        self.effects = Effects()
        self.events: list[tuple[str, Fault]] = []
        self._refresh()

    def _refresh(self) -> None:
        self._live = [f for f in self.faults.values() if f.armed or f.active_since is not None]
        self._idle = False

    def get(self, fault_id: str) -> Fault:
        try:
            return self.faults[fault_id]
        except (KeyError, TypeError):
            raise UnknownNameError(f"未知故障：{fault_id}") from None

    def inject(self, fault_id: str, t: float) -> None:
        fault = self.get(fault_id)
        fault.active_since, fault.armed = t, False
        self.events.append(("inject", fault))
        self._refresh()

    def clear(self, fault_id: str | None = None) -> None:
        for fault in [self.get(fault_id)] if fault_id is not None else self.faults.values():
            if fault.active_since is not None:
                self.events.append(("clear", fault))
            fault.active_since, fault.armed = None, False
        self._refresh()

    def rearm(self) -> None:
        for fault in self.faults.values():
            fault.active_since, fault.armed, fault.k = None, fault.auto, 0.0
        self.effects = Effects()
        self.events.clear()
        self._refresh()

    def active(self) -> list[str]:
        return [f.id for f in self.faults.values() if f.active_since is not None]

    def update(self, t: float, sig: dict[str, float], enabled_at: float | None) -> bool:
        """推进触发与强度；作用发生变化时重建 effects 并返回 True。"""
        if self._idle:
            return False
        for fault in list(self._live):
            if fault.active_since is None and fault.should_fire(t, sig, enabled_at):
                fault.active_since, fault.armed = t, False
                self.events.append(("inject", fault))
            elif fault.active_since is not None and fault.duration is not None \
                    and t - fault.active_since >= fault.duration:
                fault.active_since = None
                self.events.append(("clear", fault))
                self._refresh()

        changed = False
        for fault in self.faults.values():
            k = fault.intensity(t) if fault.active_since is not None else 0.0
            if k != fault.k:
                fault.k = k
                changed = True
        if changed:
            fx = Effects()
            for fault in self.faults.values():
                if fault.k > 0:
                    fault.apply(fx, fault.k)
            self.effects = fx
        self._idle = not self._live
        return changed


def loss_probability(effects: Effects, link: str) -> float:
    keep = 1.0
    for pattern, p in effects.comm_loss:
        if fnmatch.fnmatchcase(link, pattern):
            keep *= 1.0 - p
    return 1.0 - keep
