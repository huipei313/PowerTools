from __future__ import annotations

from .base import (Plant, advance_inductor, advance_output_cap, decay_to_zero, output_voltage,
                   pwm_fraction)


class FourSwitchBuckBoost(Plant):
    """四开关 Buck-Boost 功率级。

    单一调制量 mod：0~1 为 Buck 区（降压桥臂占空比），1~2 为 Boost 区（升压桥臂占空比 mod-1）。
    """

    PARAMS = ("vin", "l", "c", "esr", "rds_on", "dcr", "fsw", "r_load", "i_load", "d_boost_max", "ripple")
    INPUTS = ("mod",)
    OUTPUTS = ("vout", "il", "iout", "iin", "d_buck", "d_boost")
    FAULTS = ("boost_low_side_open",)
    DIODE_DROP = 0.7

    def reset(self) -> None:
        self.il = self.vc = self.phase = 0.0

    def step(self, dt, inputs, params, faults):
        mod = inputs["mod"]
        d_buck = min(1.0, max(0.0, mod))
        d_boost = min(params["d_boost_max"], max(0.0, mod - 1.0))
        if not inputs["enable"]:
            d_buck = d_boost = 0.0
        if faults.get("boost_low_side_open"):
            d_boost = 0.0
        span = dt * params["fsw"]
        if params["ripple"]:
            buck_on = pwm_fraction(self.phase, span, d_buck)
            boost_on = pwm_fraction(self.phase, span, d_boost)
        else:
            buck_on, boost_on = d_buck, d_boost
        self.phase = (self.phase + span) % 1.0

        l, c, esr, r_load = params["l"], params["c"], params["esr"], params["r_load"]
        i_sink = params["i_load"] if self.vc > 0 else 0.0
        to_output = 1.0 - boost_on
        vout = output_voltage(self.vc, to_output * self.il - i_sink, r_load, esr)
        if inputs["enable"]:
            self.il = advance_inductor(self.il, dt, buck_on * params["vin"] - to_output * vout,
                                       2 * params["rds_on"] + params["dcr"], l)
        else:
            self.il = decay_to_zero(self.il, dt, vout + 2 * self.DIODE_DROP, params["dcr"], l)

        i_net = to_output * self.il - i_sink
        self.vc = advance_output_cap(self.vc, dt, i_net, r_load, esr, c)
        vout = output_voltage(self.vc, i_net, r_load, esr)
        return {"vout": vout, "il": self.il, "iout": vout / r_load + i_sink, "iin": buck_on * self.il,
                "d_buck": d_buck, "d_boost": d_boost}
