"""Hub：把仿真核心接到墙钟，并作为所有协议适配器访问引擎的唯一入口。"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .engine.faults import loss_probability
from .engine.preset import load_preset
from .engine.simulator import Simulator
from .errors import ConfigError, ParamRangeError, UnknownNameError

log = logging.getLogger(__name__)

TIME_SCALE_RANGE = (1e-4, 10.0)


@dataclass(slots=True)
class SampleBlock:
    """一段等间隔采样。epoch 在切换预设或复位时递增，用于丢弃旧数据。"""

    epoch: int
    t0: float
    dt: float
    rows: list[tuple[float, ...]]


class Hub:
    TICK = 0.01
    BUDGET = 0.012

    def __init__(self, preset_dir: Path, preset: str):
        self.preset_dir = preset_dir
        self._block_subs: list[Callable[[SampleBlock], None]] = []
        self._event_subs: list[Callable[[dict], None]] = []
        self.history: deque[dict] = deque(maxlen=200)
        self._comm_rng = random.Random(0)
        self._averages: dict[str, float] = {}
        self.epoch = 0
        self.paused = False
        self.lagging = False
        self.speed = 0.0
        self.sim: Simulator | None = None
        self.load_preset(preset)

    # ---- 预设 ----

    def presets(self) -> list[dict]:
        items = []
        for path in sorted(self.preset_dir.glob("*.yaml")):
            try:
                preset = load_preset(path)
                items.append({"name": path.stem, "title": preset.title, "description": preset.description})
            except ConfigError as exc:
                items.append({"name": path.stem, "title": path.stem, "error": str(exc)})
        return items

    def load_preset(self, name: str) -> None:
        # 只接受目录内已有的名字，不把外部输入拼成路径。
        paths = {p.stem: p for p in self.preset_dir.glob("*.yaml")}
        if not isinstance(name, str) or name not in paths:
            raise UnknownNameError(f"未知预设：{name}")
        new = Simulator(load_preset(paths[name]))
        old, self.sim = self.sim, new
        self.time_scale = new.preset.time_scale
        self._arm_averages()
        self.epoch += 1
        self.paused = False
        if old:
            old.close()
        self.emit("preset", f"已加载预设：{new.preset.title}")

    # ---- 操作 ----

    def set_params(self, updates: dict[str, Any], source: str = "") -> dict[str, float]:
        applied = self.sim.set_params(updates)
        if not applied:
            return applied
        text = "、".join(f"{k}={v:g}" for k, v in applied.items())
        self.emit("param", f"调参：{text}" + (f"（{source}）" if source else ""), params=applied)
        return applied

    def reset_params(self) -> None:
        self.sim.reset_params()
        self.emit("param", "参数恢复默认值", params=dict(self.sim.values))

    def set_output(self, on: bool, source: str = "") -> None:
        self.sim.set_output(on, source)
        self._drain_events()

    def clear_trip(self) -> None:
        self.sim.clear_trip()
        self._drain_events()

    def inject_fault(self, fault_id: str) -> None:
        self.sim.faults.inject(fault_id, self.sim.t)

    def clear_fault(self, fault_id: str | None = None) -> None:
        self.sim.faults.clear(fault_id)

    def reset(self) -> None:
        self.sim.reset()
        self.epoch += 1
        self.emit("reset", "仿真复位")

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.emit("run", "仿真暂停" if paused else "仿真继续")

    def set_time_scale(self, value: float) -> None:
        low, high = TIME_SCALE_RANGE
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ParamRangeError(f"时间倍率需在 {low:g}~{high:g} 之间")
        self.time_scale = float(value)
        self._arm_averages()
        self.emit("run", f"时间倍率：{value:g}")

    def resolve_role(self, ref: str) -> str:
        """`@角色` 映射为当前预设中的信号 / 参数名；普通名字原样返回。"""
        name = self.sim.preset.roles.get(ref[1:]) if ref.startswith("@") else ref
        if name is None or name not in self.sim.sig:
            raise UnknownNameError(f"当前预设没有 {ref}")
        return name

    def watch_average(self, ref: str, seconds: float) -> None:
        """登记平均测量。窗口按真实秒数给出，与台式万用表的积分时间一致；重复登记取较长者。"""
        self._averages[ref] = max(seconds, self._averages.get(ref, 0.0))
        self._arm_averages()

    def average(self, ref: str) -> float:
        return self.sim.average(self.resolve_role(ref))

    def _arm_averages(self) -> None:
        windows: dict[str, float] = {}
        for ref, seconds in self._averages.items():
            try:
                name = self.resolve_role(ref)
            except UnknownNameError:
                continue
            windows[name] = max(seconds * self.time_scale, windows.get(name, 0.0))
        self.sim.watch_averages(windows)

    def link_ok(self, link: str) -> bool:
        """通信丢包故障：返回 False 时适配器应丢弃这一帧 / 这条命令。"""
        effects = self.sim.faults.effects
        return not effects.comm_loss or self._comm_rng.random() >= loss_probability(effects, link)

    # ---- 描述与状态 ----

    def describe(self) -> dict:
        p, sim = self.sim.preset, self.sim
        return {
            "simulated": True, "notice": "虚拟仿真数据，非硬件实测",
            "name": p.name, "title": p.title, "description": p.description, "plant": p.plant_type,
            "epoch": self.epoch, "dt": p.dt, "sample_dt": p.dt * p.sample_every,
            "params": [s.describe() | {"value": sim.values[n]} for n, s in p.params.items()],
            "faults": [f.describe() for f in sim.faults.faults.values()],
            "protections": [{"id": x.id, "label": x.label, "signal": x.signal, "op": x.op,
                             "threshold": x.threshold, "action": x.action} for x in p.protections],
            "channels": [{"signal": c.signal, "label": c.label, "unit": c.unit, "per_div": c.per_div,
                          "position": c.position, "visible": c.visible} for c in p.channels],
            "roles": p.roles, "signals": sorted(sim.sig), "state": self.state(),
        }

    def state(self) -> dict:
        sim = self.sim
        return {"epoch": self.epoch, "t": sim.t, "output": sim.output, "trip": sim.trip,
                "paused": self.paused, "time_scale": self.time_scale, "speed": self.speed,
                "lagging": self.lagging, "faults": sim.faults.active(), "params": dict(sim.values)}

    # ---- 发布 / 订阅 ----

    def subscribe(self, fn: Callable[[SampleBlock], None]) -> Callable[[], None]:
        self._block_subs.append(fn)
        return lambda: self._block_subs.remove(fn)

    def on_event(self, fn: Callable[[dict], None]) -> Callable[[], None]:
        self._event_subs.append(fn)
        return lambda: self._event_subs.remove(fn)

    def emit(self, kind: str, message: str, t: float | None = None, **data: Any) -> None:
        event = {"t": self.sim.t if t is None else t, "wall": time.time(), "kind": kind, "message": message, **data}
        self.history.append(event)
        self._notify(self._event_subs, event)

    @staticmethod
    def _notify(subscribers: list[Callable], payload: Any) -> None:
        for fn in list(subscribers):
            try:
                fn(payload)
            except Exception:
                # 单个协议或插件出错不能终止仿真循环，否则 SCPI 心跳关断等安全逻辑也会失去意义。
                log.exception("订阅回调异常：%s", getattr(fn, "__qualname__", fn))

    def _drain_events(self) -> None:
        events, self.sim.events = self.sim.events, []
        for t, kind, message in events:
            self.emit(kind, message, t)

    # ---- 运行 ----

    def advance(self, steps: int, budget: float | None = None) -> int:
        """推进并发布采样；超过墙钟预算时提前返回，返回实际步数。"""
        sim, chunk, done = self.sim, 32, 0
        start = time.perf_counter()
        every = sim.preset.sample_every
        first = (sim.k // every + 1) * every
        rows: list[tuple[float, ...]] = []
        try:
            while done < steps and (budget is None or time.perf_counter() - start < budget):
                n = min(chunk, steps - done)
                rows += sim.run(n)
                done += n
        except Exception as exc:
            log.exception("对象或控制器插件异常")
            self.paused = True
            sim.force_trip("plugin", "插件异常", f"{type(exc).__name__}: {exc}")
        if rows:
            block = SampleBlock(self.epoch, first * sim.dt, every * sim.dt, rows)
            self._notify(self._block_subs, block)
        self._drain_events()
        return done

    async def run(self) -> None:
        last = mark = time.perf_counter()
        debt = simulated = 0.0
        while True:
            await asyncio.sleep(self.TICK)
            now = time.perf_counter()
            wall, last = now - last, now
            if self.paused:
                debt, self.speed = 0.0, 0.0
                self._drain_events()
                continue
            debt += min(wall, 0.25) * self.time_scale / self.sim.dt
            want = int(debt)
            done = self.advance(want, self.BUDGET)
            simulated += done * self.sim.dt
            # 算力不足时放弃积压而不是越追越慢；实际倍率由 speed 如实上报。
            debt = debt - want if done == want else 0.0
            if now - mark >= 1.0:
                self.speed = simulated / (now - mark)
                self.lagging = self.speed < 0.9 * self.time_scale
                mark, simulated = now, 0.0
