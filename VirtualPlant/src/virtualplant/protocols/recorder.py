"""调参记录器：以“开启输出 / 注入故障 / 改参数”为触发，自动存档参数、波形与指标。"""

from __future__ import annotations

from collections import deque

from ..errors import ConfigError, ParamValueError, UnknownNameError
from ..hub import SampleBlock
from ..plugins import resolve
from ..records import PRE, RecordStore, build_record, compare, summary
from .base import ProtocolAdapter


class Recorder(ProtocolAdapter):
    # window 为真实秒数，乘以预设的默认时间倍率得到仿真窗口，因此同一预设的记录长度一致。
    OPTIONS = {"dir": "../out/records", "auto": True, "window": 1.0, "keep_auto": 50, "metrics": ["basic"]}

    def __init__(self, name, ctx, options):
        super().__init__(name, ctx, options)
        if not self.opt["window"] > 0 or not self.opt["keep_auto"] >= 1:
            raise ConfigError(f"协议 {name} 需满足 window > 0 且 keep_auto >= 1")
        self.metrics = [resolve("metric", m, ctx.base_dir) for m in self.opt["metrics"]]
        self.store = RecordStore((ctx.base_dir / self.opt["dir"]).resolve())
        self.auto = bool(self.opt["auto"])
        self.blocks: deque[SampleBlock] = deque()
        self.pending: dict | None = None
        self.epoch = self.hub.epoch

    async def start(self) -> None:
        self.store.list()  # 仿真开始前先建立摘要缓存，存档多时首次读取较慢
        self._undo = [self.hub.subscribe(self._on_block), self.hub.on_event(self._on_event)]
        for method, fn in {
            "record.status": self._status, "record.auto": self._set_auto, "record.save": self.save_now,
            "record.list": self.store.list, "record.get": lambda id: self.store.get(id),
            "record.wave": lambda id, signal: self.store.wave(id, signal),
            "record.compare": lambda a, b: compare(self.store.get(a), self.store.get(b)),
            "record.apply": self._apply, "record.keep": lambda id, label="": self.store.keep(id, label),
            "record.delete": self._delete,
        }.items():
            self.rpc.register(method, fn)

    async def stop(self) -> None:
        for undo in self._undo:
            undo()

    def endpoint(self) -> str:
        return f"{self.store.dir}（自动存档：{'开' if self.auto else '关'}）"

    @property
    def span(self) -> float:
        return self.opt["window"] * self.hub.sim.preset.time_scale

    # ---- JSON-RPC ----

    def _status(self) -> dict:
        return {"auto": self.auto, "capturing": self.pending is not None, "window": self.span,
                "keep_auto": self.opt["keep_auto"]}

    def _set_auto(self, enabled: bool) -> dict:
        if not isinstance(enabled, bool):
            raise ParamValueError("需要 true / false")
        self.auto = enabled
        if not enabled:
            self.pending = None
        return self._status()

    def save_now(self, label: str = "") -> dict:
        """立即存档最近一个窗口。"""
        self._check_epoch()
        if not self.blocks:
            raise UnknownNameError("还没有可存档的波形")
        last = self.blocks[-1]
        end = last.t0 + (len(last.rows) - 1) * last.dt
        start = max(self.blocks[0].t0, end - self.span)
        return self._save(start, end, start, {"kind": "manual", "detail": "手动存档"}, label, False,
                          set(self.hub.sim.faults.active()), self._trip_label())

    def _apply(self, id: str) -> dict:
        record = self.store.get(id)
        if record["preset"] != self.hub.sim.preset.name:
            raise UnknownNameError(f"该存档属于预设 {record['preset']}，请先切换预设")
        known = self.hub.sim.preset.params
        return self.hub.set_params({p["name"]: bool(p["value"]) if p["type"] == "bool" else p["value"]
                                    for p in record["params"] if p["name"] in known}, "恢复存档")

    def _delete(self, id: str) -> bool:
        self.store.delete(id)
        return True

    # ---- 采集 ----

    def _check_epoch(self) -> None:
        if self.epoch != self.hub.epoch:
            self.epoch, self.pending = self.hub.epoch, None
            self.blocks.clear()

    def _on_event(self, event: dict) -> None:
        self._check_epoch()
        kind, sim = event["kind"], self.hub.sim
        if kind == "trip" and self.pending:
            self.pending["trip"] = self._trip_label()
        if kind == "output" and not sim.output and not sim.trip:
            self.pending = None
        # 事件在一批步进之后才送达：故障可能已经引发跳闸，此时仍应记录。
        was_on = sim.output or (sim.trip is not None and sim.trip["t"] >= event["t"])
        if self.auto and was_on and kind in ("output", "fault", "param"):
            self.pending = self._plan(event)

    def _plan(self, event: dict) -> dict:
        """以最后一次事件为准安排记录；有脉冲故障时对齐到单个脉冲，使历次调参可直接叠加。"""
        t0, kind, cause = event["t"], event["kind"], event["message"]
        trigger, length = {"kind": kind, "detail": cause}, (1 - PRE) * self.span
        faults = [f for f in self.hub.sim.faults.faults.values() if f.active_since is not None]
        for fault in faults:
            pulse = fault.next_pulse(t0)
            if pulse and (kind == "param" or kind == "fault" and pulse[0] - t0 < self.hub.sim.dt / 2):
                trigger = {"kind": "fault", "detail": f"注入故障：{fault.label}"}
                if kind == "param":
                    trigger["cause"] = cause
                t0, length = pulse[0], min(length, pulse[1])
                break
        return {"t0": t0, "start": t0 - PRE * length, "end": t0 + length, "trigger": trigger,
                "faults": {f.id for f in faults}, "trip": None}

    def _on_block(self, block: SampleBlock) -> None:
        self._check_epoch()
        self.blocks.append(block)
        end = block.t0 + (len(block.rows) - 1) * block.dt
        plan = self.pending
        if plan and end >= plan["end"]:
            self.pending = None
            trip = self.hub.sim.trip
            if trip and plan["t0"] <= trip["t"] <= plan["end"]:
                plan["trip"] = trip["label"]
            try:
                self._save(plan["start"], plan["end"], plan["t0"], plan["trigger"], "", True,
                           plan["faults"], plan["trip"])
                self.store.prune(self.opt["keep_auto"])
            except Exception as exc:  # 磁盘或自定义指标插件出错，都只影响这一次存档
                self.hub.emit("error", f"自动存档失败：{exc}")
        keep_from = min(end - 1.2 * self.span, self.pending["start"] if self.pending else end)
        while len(self.blocks) > 1 and self.blocks[1].t0 < keep_from:
            self.blocks.popleft()

    def _trip_label(self) -> str | None:
        trip = self.hub.sim.trip
        return trip["label"] if trip else None

    def _save(self, start: float, end: float, t0: float, trigger: dict, label: str, auto: bool,
              faults: set[str], trip: str | None) -> dict:
        t, rows = [], []
        for block in self.blocks:
            for i, row in enumerate(block.rows):
                ti = block.t0 + i * block.dt
                if start - block.dt / 2 <= ti <= end + block.dt / 2:
                    t.append(ti)
                    rows.append(row)
        sim = self.hub.sim
        meta, wave = build_record(sim.preset, sim.values, t, rows, t0, trigger, self.metrics,
                                  faults=sorted(faults), trip=trip)
        result = summary(self.store.save(meta, wave, label, auto))
        self.hub.emit("record", f"已{'自动' if auto else ''}存档：{result['label'] or trigger.get('cause', trigger['detail'])}",
                      id=result["id"])
        return result
