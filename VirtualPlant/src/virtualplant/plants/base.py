"""Plant 插件接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class Plant(ABC):
    """被控对象。

    引擎每步调用一次 step；inputs 除 INPUTS 外始终含 `enable`（0/1，输出开关）。
    params 是叠加了故障漂移后的有效参数；faults 是当前生效的对象级故障标志。
    """

    PARAMS: tuple[str, ...] = ()
    INPUTS: tuple[str, ...] = ()
    OUTPUTS: tuple[str, ...] = ()
    FAULTS: tuple[str, ...] = ()

    def __init__(self, options: dict, base_dir: Path):
        self.options = options
        self.reset()

    @abstractmethod
    def reset(self) -> None: ...

    @abstractmethod
    def step(self, dt: float, inputs: dict[str, float], params: dict[str, float],
             faults: dict[str, float]) -> dict[str, float]: ...

    def close(self) -> None:
        """释放外部资源（例如共享库）。"""


def pwm_fraction(phase: float, span: float, duty: float) -> float:
    """中心对齐 PWM 在 [phase, phase+span]（单位：开关周期）内的导通占比。

    按伏秒积精确积分：步长远小于周期时得到开关纹波，步长为整数个周期时自动退化为平均模型。
    """

    def on_time(x: float) -> float:
        whole = x // 1
        return whole * duty + min(duty, max(0.0, x - whole - 0.5 + duty / 2))

    return (on_time(phase + span) - on_time(phase)) / span


def advance_inductor(i: float, dt: float, volts: float, r: float, l: float) -> float:
    """L di/dt = volts - r*i 的隐式一步。"""
    return (i + dt * volts / l) / (1 + dt * r / l)


def decay_to_zero(i: float, dt: float, back_volts: float, r: float, l: float) -> float:
    """开关全关后经二极管续流：电流单调衰减，过零后截止。"""
    if i == 0:
        return 0.0
    sign = 1.0 if i > 0 else -1.0
    after = advance_inductor(i, dt, -sign * back_volts, r, l)
    return after if after * sign > 0 else 0.0


def output_voltage(vc: float, i_in: float, r_load: float, esr: float) -> float:
    """带 ESR 的输出电容与负载电阻并联时的端电压，i_in 为扣除恒流负载后的注入电流。"""
    return r_load * (vc + esr * i_in) / (r_load + esr)


def advance_output_cap(vc: float, dt: float, i_in: float, r_load: float, esr: float, c: float) -> float:
    """输出电容隐式一步（负载短路时仍稳定），反向由体二极管钳位到 0。"""
    r = r_load + esr
    return max(0.0, (vc + dt * r_load * i_in / (r * c)) / (1 + dt / (r * c)))
