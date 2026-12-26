"""同步、确定性的仿真核心：不涉及网络、墙钟与任何具体对象。"""

from __future__ import annotations

import math
import random
from typing import Any

from ..errors import ConfigError, OutputLockedError, UnknownNameError
from ..plugins import resolve
from .control import Controller
from .faults import Context, FaultEngine
from .preset import OPS, Preset, ProtectionSpec


class Simulator:
    def __init__(self, preset: Preset):
        self.preset = preset
        self.dt = preset.dt
        self.values = {name: spec.value for name, spec in preset.params.items()}
        self.plant = resolve("plant", preset.plant_type, preset.base_dir)(preset.plant_options, preset.base_dir)
        try:
            self._link()
        except BaseException:
            self.plant.close()
            raise
        self.events: list[tuple[float, str, str]] = []
        self.output = False
        self.trip: dict[str, Any] | None = None
        self.reset()

    # ---- 加载期装配与校验 ----

    def _link(self) -> None:
        preset, plant = self.preset, self.plant
        params = set(preset.params)
        self._require(plant.PARAMS, params, "对象所需参数")
        if set(preset.inputs) != set(plant.INPUTS):
            raise ConfigError(f"inputs 应恰好包含：{'、'.join(plant.INPUTS)}")

        self.controllers: list[Controller] = []
        for i, raw in enumerate(preset.controllers):
            if not isinstance(raw, dict):
                raise ConfigError(f"controllers[{i}] 应为映射")
            cls = resolve("controller", str(raw.get("type", "pid")), preset.base_dir)
            self.controllers.append(cls(raw, f"controllers[{i}]"))

        produced = [*plant.OUTPUTS, *preset.sensors, *(n for c in self.controllers for n in c.outputs)]
        dup = {n for n in produced if produced.count(n) > 1} | (set(produced) & params)
        if dup:
            raise ConfigError(f"信号 / 参数重名：{'、'.join(sorted(dup))}")
        names = set(produced) | params

        for sensor in preset.sensors.values():
            self._require([sensor.source], set(plant.OUTPUTS), f"sensors.{sensor.name}.source")
        for c in self.controllers:
            self._require(c.reads, names, f"控制器 {c.id} 的信号")
            self._require([g for g in (*c.gains.values(), c.period) if isinstance(g, str)], params,
                          f"控制器 {c.id} 的增益参数")
        for p in preset.protections:
            self._require([p.signal], names, f"保护 {p.id} 的信号")
            if isinstance(p.threshold, str):
                self._require([p.threshold], params, f"保护 {p.id} 的阈值参数")
        self._require(preset.inputs.values(), names, "inputs")
        self._require([c.signal for c in preset.channels], names, "channels.signal")
        self._require(preset.roles.values(), names, "roles")

        self.sig: dict[str, float] = {n: 0.0 for n in produced} | self.values
        self.faults = FaultEngine(preset.faults, Context(
            preset.params, set(preset.sensors), names, {p.id for p in preset.protections},
            set(plant.FAULTS)), preset.base_dir)
        self._channels = [c.signal for c in preset.channels]
        self._inputs = list(preset.inputs.items())
        self._sensors = list(preset.sensors.values())

    @staticmethod
    def _require(wanted, known: set[str], where: str) -> None:
        missing = [n for n in wanted if n not in known]
        if missing:
            raise ConfigError(f"{where} 引用了未声明的名字：{'、'.join(missing)}")

    # ---- 外部操作 ----

    def reset(self) -> None:
        """时间归零、关断输出、清除故障与锁存；保留用户改过的参数。"""
        self.t = 0.0
        self.k = 0
        self.rng = random.Random(self.preset.seed)
        self.output = False
        self.enabled_at: float | None = None
        self.trip = None
        self.plant.reset()
        self.faults.rearm()
        self._timers = {p.id: 0.0 for p in self.preset.protections}
        for name in self.sig:
            self.sig[name] = 0.0
        self._refresh_params()
        for c in self.controllers:
            c.reset()
            c.off(self.sig)

    def set_params(self, updates: dict[str, Any]) -> dict[str, float]:
        """全部校验通过后才一次性生效。"""
        checked = {}
        for name, value in updates.items():
            spec = self.preset.params.get(name)
            if spec is None:
                raise UnknownNameError(f"未知参数：{name}")
            checked[name] = spec.coerce(value)
        self.values.update(checked)
        self._refresh_params()
        return checked

    def reset_params(self) -> None:
        self.set_params({n: s.value for n, s in self.preset.params.items()})

    def set_output(self, on: bool, reason: str = "") -> None:
        if not on and self.trip:
            # 主动关断必须取消待执行的自动重试，否则输出会自行恢复。
            self.trip["retry_at"] = None
        if on == self.output:
            return
        if on:
            if self.trip:
                raise OutputLockedError(f"保护已锁存（{self.trip['label']}），请先清除保护")
            for c in self.controllers:
                c.reset()
            self._timers = dict.fromkeys(self._timers, 0.0)
            self.enabled_at = self.t
        else:
            self._outputs_off()
        self.output = on
        self._event("output", ("输出开启" if on else "输出关断") + (f"：{reason}" if reason else ""))

    def clear_trip(self) -> None:
        if self.trip:
            self._event("protection", f"清除保护：{self.trip['label']}")
            self.trip = None

    # ---- 步进 ----

    def run(self, steps: int) -> list[tuple[float, ...]]:
        """推进若干步，返回按 sample_every 抽取的通道采样。"""
        rows = []
        every, sig, channels = self.preset.sample_every, self.sig, self._channels
        for _ in range(steps):
            self.step()
            if self.k % every == 0:
                rows.append(tuple([sig[n] for n in channels]))
        return rows

    def step(self) -> None:
        sig, dt = self.sig, self.dt
        if self.faults.update(self.t, sig, self.enabled_at):
            self._refresh_params()
        if self.faults.events:
            for kind, fault in self.faults.events:
                self._event("fault", f"{'注入' if kind == 'inject' else '清除'}故障：{fault.label}")
            self.faults.events.clear()
        fx = self.faults.effects

        if fx.trips and not self.trip:
            self._trip(next(p for p in self.preset.protections if p.id == fx.trips[0]), "故障注入")
        if self.trip and self.trip["retry_at"] is not None and self.t >= self.trip["retry_at"]:
            self.trip = None
            self.set_output(True, "保护自动重试")

        if self.output:
            for c, every in zip(self.controllers, self._every):
                if self.k % every == 0:
                    c.update(sig, every * dt)

        inputs = {name: sig[ref] for name, ref in self._inputs}
        inputs["enable"] = 1.0 if self.output else 0.0
        out = self.plant.step(dt, inputs, self.effective, fx.flags)
        if not math.isfinite(sum(out.values())):
            self._diverged()
            return
        sig.update(out)

        for s in self._sensors:
            sig[s.name] = self._sense(s, fx)
        if self.output:
            self._protect()
        self.k += 1
        self.t = self.k * dt

    # ---- 内部 ----

    def _refresh_params(self) -> None:
        """叠加故障漂移，得到有效参数并刷新控制器缓存。"""
        fx = self.faults.effects
        eff = dict(self.values)
        for name in fx.param_set.keys() | fx.param_scale.keys() | fx.param_add.keys():
            value = fx.param_set.get(name, eff[name]) * fx.param_scale.get(name, 1.0) + fx.param_add.get(name, 0.0)
            low = self.preset.params[name].min
            # 故障允许越过调参范围，但正参数不能到 0，否则电感、电容、电阻会除零。
            eff[name] = max(value, low * 1e-3) if low > 0 else value
        self.effective = eff
        self.sig.update(eff)
        self._every = []
        for c in self.controllers:
            c.g = {k: eff[v] if isinstance(v, str) else v for k, v in c.gains.items()}
            period = eff[c.period] if isinstance(c.period, str) else c.period
            self._every.append(max(1, round(period / self.dt)))
        self._limits = [(p, OPS[p.op], eff[p.threshold] if isinstance(p.threshold, str) else p.threshold)
                        for p in self.preset.protections]

    def _sense(self, s, fx) -> float:
        name = s.name
        if name in fx.sensor_stuck:
            return self.sig[name]
        if name in fx.sensor_open:
            return fx.sensor_open[name]
        value = self.sig[s.source] * s.gain + s.offset
        value = value * fx.sensor_gain.get(name, 1.0) + fx.sensor_bias.get(name, 0.0)
        sigma = math.hypot(s.noise, fx.sensor_noise.get(name, 0.0))
        return value + self.rng.gauss(0.0, sigma) if sigma else value

    def _protect(self) -> None:
        since = self.t - self.enabled_at
        for p, op, limit in self._limits:
            if since >= p.blanking and op(self.sig[p.signal], limit):
                self._timers[p.id] += self.dt
                if self._timers[p.id] > p.delay:
                    self._trip(p, f"{p.signal}={self.sig[p.signal]:.4g} {p.op} {limit:.4g}")
                    return
            else:
                self._timers[p.id] = 0.0

    def _trip(self, p: ProtectionSpec, detail: str) -> None:
        retry_at = self.t + p.retry_delay if p.action == "retry" else None
        self.trip = {"id": p.id, "label": p.label, "t": self.t, "detail": detail, "retry_at": retry_at}
        self._outputs_off()
        self.output = False
        self._event("trip", f"保护动作：{p.label}（{detail}），输出已关断")

    def force_trip(self, trip_id: str, label: str, detail: str) -> None:
        self._trip(ProtectionSpec(trip_id, label, "", ">", 0.0, 0.0, 0.0, "latch", 0.0), detail)

    def _diverged(self) -> None:
        self.plant.reset()
        for name in self.plant.OUTPUTS:
            self.sig[name] = 0.0
        self.force_trip("numeric", "数值发散", "对象输出出现非有限值，状态已复位")
        self.k += 1
        self.t = self.k * self.dt

    def _outputs_off(self) -> None:
        self.enabled_at = None
        for c in self.controllers:
            c.reset()
            c.off(self.sig)

    def _event(self, kind: str, message: str) -> None:
        self.events.append((self.t, kind, message))

    def close(self) -> None:
        self.plant.close()
