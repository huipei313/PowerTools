from __future__ import annotations

import math

from .base import Plant, advance_inductor, decay_to_zero

RAD_S_TO_RPM = 60 / (2 * math.pi)


class DCMotor(Plant):
    """有刷直流电机：电枢电路 + 转动惯量 + 粘滞摩擦 + 负载转矩。enable=0 时驱动桥全关滑行。"""

    PARAMS = ("vbus", "ra", "la", "ke", "j", "b", "t_load")
    INPUTS = ("v_cmd",)
    OUTPUTS = ("speed_rpm", "ia", "va", "torque")
    FAULTS = ("rotor_locked",)

    def reset(self) -> None:
        self.i = self.w = 0.0

    def step(self, dt, inputs, params, faults):
        ke, vbus = params["ke"], params["vbus"]
        if inputs["enable"]:
            va = max(-vbus, min(vbus, inputs["v_cmd"]))
            self.i = advance_inductor(self.i, dt, va - ke * self.w, params["ra"], params["la"])
        else:
            va = 0.0
            self.i = decay_to_zero(self.i, dt, vbus, params["ra"], params["la"])
        torque = ke * self.i
        if faults.get("rotor_locked"):
            self.w = 0.0
        else:
            # 负载转矩始终阻碍转动，低速用 tanh 平滑，避免零速附近抖动。
            load = params["t_load"] * math.tanh(self.w / 2.0)
            self.w = (self.w + dt * (torque - load) / params["j"]) / (1 + dt * params["b"] / params["j"])
        return {"speed_rpm": self.w * RAD_S_TO_RPM, "ia": self.i, "va": va, "torque": torque}
