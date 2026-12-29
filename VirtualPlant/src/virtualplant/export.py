"""把当前整定结果导出为文本，并写明移植到固件时必须处理的换算。"""

from __future__ import annotations

import time

from .engine.simulator import Simulator

HEADER = """\
# VirtualPlant 参数导出（虚拟仿真整定值，非硬件实测）
# 预设：{title}（{name}）    导出时间：{now}
#
# 提醒：
# 1. 这些数值只在简化模型上整定过，不能直接用于真实硬件。首次上电请限流、降低输入电压，
#    从更小的增益开始，并先确认过流 / 过压保护有效。
# 2. ki、kd 是连续域增益（误差按秒积分 / 微分）。固件若每次中断直接累加误差，请用下方的 ki*Ts、kd/Ts。
# 3. 增益按实际物理量计算（V、A、rpm），输出范围见 min / max。固件若直接使用 ADC 码值、标幺值或
#    定时器计数，需要另乘换算系数。
# 4. 仿真没有计算延时、死区和采样滤波，真实环路的相位裕度会更小。
"""


def export_params(sim: Simulator) -> str:
    preset, values = sim.preset, sim.values
    lines = [HEADER.format(title=preset.title, name=preset.name, now=time.strftime("%Y-%m-%d %H:%M:%S"))]
    if sim.trip:
        lines.append(f"# 注意：导出时保护处于锁存状态（{sim.trip['label']}），这组参数可能不可用。")
    active = [sim.faults.faults[i].label for i in sim.faults.active()]
    if active:
        lines.append(f"# 注意：导出时有故障生效：{'、'.join(active)}。下列为设定值，不含故障造成的漂移。")

    def value_of(ref: float | str) -> float:
        return values[ref] if isinstance(ref, str) else ref

    for c in sim.controllers:
        ts = 1 / value_of(c.sync) if c.sync is not None else value_of(c.period)
        lines += ["", f"[controller.{c.id}]", f"Ts = {ts:.6g}    # 秒，控制周期"]
        for name, ref in c.gains.items():
            value = value_of(ref)
            note = [f"参数 {ref}"] if isinstance(ref, str) else []
            if name == "ki":
                note.append(f"ki*Ts = {value * ts:.6g}")
            elif name == "kd":
                note.append(f"kd/Ts = {value / ts:.6g}")
            lines.append(f"{name} = {value:.6g}" + (f"    # {'；'.join(note)}" if note else ""))

    lines += ["", "[params]"]
    for name, spec in preset.params.items():
        changed = "" if values[name] == spec.value else f"（默认 {spec.value:.6g}）"
        lines.append(f"{name} = {values[name]:.6g}    # {spec.label} {spec.unit}".rstrip() + changed)
    return "\n".join(lines) + "\n"
