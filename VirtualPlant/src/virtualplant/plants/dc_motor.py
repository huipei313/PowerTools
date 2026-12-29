from __future__ import annotations

import math

from .base import Plant, decay_to_zero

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
        ke, vbus, la, j = params["ke"], params["vbus"], params["la"], params["j"]
        # 负载转矩始终阻碍转动；低速用 tanh 平滑，并折算成等效粘滞系数以便隐式求解。
        drag = params["b"] + params["t_load"] * (math.tanh(self.w / 2.0) / self.w if self.w else 0.5)
        damping = 1 + dt * drag / j
        locked = bool(faults.get("rotor_locked"))
        if inputs["enable"]:
            va = max(-vbus, min(vbus, inputs["v_cmd"]))
            # 电流与转速联立隐式求解：小惯量、小电感时显式耦合会产生虚假振荡。
            back_emf, coupling = (0.0, 0.0) if locked else (ke * self.w / damping, dt * dt * ke * ke / (la * j * damping))
            self.i = (self.i + dt * (va - back_emf) / la) / (1 + dt * params["ra"] / la + coupling)
        else:
            va = 0.0
            self.i = decay_to_zero(self.i, dt, vbus, params["ra"], la)
        torque = ke * self.i
        self.w = 0.0 if locked else (self.w + dt * torque / j) / damping
        return {"speed_rpm": self.w * RAD_S_TO_RPM, "ia": self.i, "va": va, "torque": torque}
