from __future__ import annotations

from .base import (Plant, advance_inductor, advance_output_cap, decay_to_zero, output_voltage,
                   pwm_fraction)


class SyncBuck(Plant):
    """同步 Buck 功率级：开关纹波、ESR、导通损耗，关断后体二极管续流。"""

    PARAMS = ("vin", "l", "c", "esr", "rds_on", "dcr", "fsw", "r_load", "i_load", "ripple")
    INPUTS = ("duty",)
    OUTPUTS = ("vout", "il", "iout", "iin")
    FAULTS = ("high_side_open",)
    DIODE_DROP = 0.7

    def reset(self) -> None:
        self.il = self.vc = self.phase = 0.0

    def step(self, dt, inputs, params, faults):
        l, c, esr, r_load = params["l"], params["c"], params["esr"], params["r_load"]
        # 恒流负载在输出电压塌陷后不可能继续抽流。
        i_sink = params["i_load"] if self.vc > 0 else 0.0
        vout = output_voltage(self.vc, self.il - i_sink, r_load, esr)

        span = dt * params["fsw"]
        duty = min(1.0, max(0.0, inputs["duty"]))
        on = pwm_fraction(self.phase, span, duty) if params["ripple"] else duty
        self.phase = (self.phase + span) % 1.0
        if not inputs["enable"] or faults.get("high_side_open"):
            on = 0.0
        if inputs["enable"]:
            self.il = advance_inductor(self.il, dt, on * params["vin"] - vout, params["rds_on"] + params["dcr"], l)
        else:
            self.il = decay_to_zero(self.il, dt, vout + self.DIODE_DROP, params["dcr"], l)

        self.vc = advance_output_cap(self.vc, dt, self.il - i_sink, r_load, esr, c)
        vout = output_voltage(self.vc, self.il - i_sink, r_load, esr)
        return {"vout": vout, "il": self.il, "iout": vout / r_load + i_sink, "iin": on * self.il}
