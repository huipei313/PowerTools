"""数字控制器：按 YAML 声明的信号名连接，可多级串联。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..errors import ConfigError
from .preset import check_keys, number_or_name


class Controller(ABC):
    """控制器插件接口。

    outputs：写入信号表的信号名；gains：数值或参数名，参数变化时由引擎刷新到 self.g。
    reads：运行时读取的信号名。
    period：固定执行周期（秒）；sync：改为与该频率（Hz）的 PWM 载波同步，每周期执行一次，此时忽略 period。
    """

    id: str
    outputs: list[str]
    reads: list[str]
    gains: dict[str, float | str]
    period: float | str
    sync: float | str | None = None

    def __init__(self) -> None:
        self.g: dict[str, float] = {}

    @abstractmethod
    def reset(self) -> None: ...

    @abstractmethod
    def update(self, sig: dict[str, float], ts: float) -> None: ...

    def off(self, sig: dict[str, float]) -> None:
        """输出关断时写入安全值。"""
        for name in self.outputs:
            sig[name] = 0.0


class PID(Controller):
    """位置式 PID：微分先行、条件积分抗饱和、可选设定值斜坡与开环旁路。"""

    GAINS = {"kp": 0.0, "ki": 0.0, "kd": 0.0, "tf": 0.0, "slew": 0.0, "bias": 0.0}

    def __init__(self, raw: dict[str, Any], where: str):
        super().__init__()
        check_keys(raw, where, {"id", "setpoint", "feedback", "output", "min", "max"},
                   {"type", "closed_loop", "period", "sync", *self.GAINS})
        if ("period" in raw) == ("sync" in raw):
            raise ConfigError(f"{where} 需要且只能有 period / sync 之一")
        self.id = str(raw["id"])
        self.setpoint, self.feedback, self.output = (str(raw[k]) for k in ("setpoint", "feedback", "output"))
        self.closed_loop = raw.get("closed_loop")
        self.sp_signal = f"{self.id}_sp"
        self.outputs = [self.output, self.sp_signal]
        self.reads = [self.setpoint, self.feedback]
        if self.closed_loop:
            self.reads.append(self.closed_loop)
        self.gains = {k: number_or_name(raw.get(k, d), f"{where}.{k}") for k, d in self.GAINS.items()}
        self.gains["min"] = number_or_name(raw["min"], f"{where}.min")
        self.gains["max"] = number_or_name(raw["max"], f"{where}.max")
        if "sync" in raw:
            self.sync, self.period = number_or_name(raw["sync"], f"{where}.sync"), 0.0
        else:
            self.period = number_or_name(raw["period"], f"{where}.period")
        self.reset()

    def reset(self) -> None:
        self.first = True
        self.integral = 0.0
        self.derivative = 0.0
        self.prev_fb = 0.0
        self.sp = 0.0

    def update(self, sig: dict[str, float], ts: float) -> None:
        g = self.g
        fb, target = sig[self.feedback], sig[self.setpoint]
        if self.first:
            self.first = False
            self.prev_fb = fb
            self.sp = fb if g["slew"] > 0 else target
        if g["slew"] > 0:
            limit = g["slew"] * ts
            self.sp += max(-limit, min(limit, target - self.sp))
        else:
            self.sp = target

        if self.closed_loop and not sig[self.closed_loop]:
            u = max(g["min"], min(g["max"], self.sp))
            self.integral = u - g["bias"]
            self.prev_fb = fb
            self.derivative = 0.0
        else:
            err = self.sp - fb
            raw_d = (self.prev_fb - fb) / ts
            self.derivative += (raw_d - self.derivative) * ts / (g["tf"] + ts)
            self.prev_fb = fb
            integral = self.integral + g["ki"] * err * ts
            unsat = g["kp"] * err + integral + g["kd"] * self.derivative + g["bias"]
            u = max(g["min"], min(g["max"], unsat))
            if u == unsat or (unsat > u) != (err > 0):
                self.integral = integral
        sig[self.output] = u
        sig[self.sp_signal] = self.sp
