from __future__ import annotations

from .base import Plant, advance_inductor


class SeriesRLC(Plant):
    """串联 RLC 二阶对象，电容端输出，可并联负载电阻。enable=0 时驱动端接地。"""

    PARAMS = ("r", "l", "c", "r_load")
    INPUTS = ("v_in",)
    OUTPUTS = ("v_drive", "v_c", "i_l")

    def reset(self) -> None:
        self.i = self.v = 0.0

    def step(self, dt, inputs, params, faults):
        v_in = inputs["v_in"] if inputs["enable"] else 0.0
        self.i = advance_inductor(self.i, dt, v_in - self.v, params["r"], params["l"])
        c = params["c"]
        self.v = (self.v + dt * self.i / c) / (1 + dt / (params["r_load"] * c))
        return {"v_drive": v_in, "v_c": self.v, "i_l": self.i}
