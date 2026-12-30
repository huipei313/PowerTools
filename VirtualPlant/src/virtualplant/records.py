"""调参存档：一次记录 = 参数 + 波形 + 指标，可两两对比。全部为虚拟仿真数据。"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .engine.preset import Preset
from .errors import ConfigError, UnknownNameError

FORMAT = 1
MAX_ROWS = 20_000
NOTICE = "虚拟仿真数据，非硬件实测"

PRE = 0.1  # 触发前保留的比例

# 指标函数：(时间, 数值, 触发时刻) -> {指标名: 数值或 None}
Metric = Callable[[Sequence[float], Sequence[float], float], dict[str, float | None]]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def basic_metrics(t: Sequence[float], v: Sequence[float], t0: float) -> dict[str, float | None]:
    """通用时域指标；过冲口径与网页测量表一致，起始值取触发前的平均。"""
    low, high = min(v), max(v)
    tail_from = len(v) - max(1, len(v) // 10)
    tail = v[tail_from:]
    end = _mean(tail)
    start = _mean([x for ti, x in zip(t, v) if ti < t0] or v[:1])
    step = end - start
    is_step = abs(step) > 0.1 * max(abs(end), abs(start)) and abs(step) > 0.3 * (high - low)
    if is_step:
        over = max(0.0, high - end if step > 0 else end - low) / abs(step)
        under = max(0.0, start - low if step > 0 else high - start) / abs(step)
    else:
        over = (high - end) / abs(end) if end else None
        under = (end - low) / abs(end) if end else None

    band = max(0.02 * abs(end), 0.05 * abs(step) if is_step else 0.0)
    last_out = next((i for i in range(len(v) - 1, -1, -1) if abs(v[i] - end) > band), -1)
    # 末段仍在误差带外说明窗口内没有稳定，不给出误导性的时间。
    settle = None if last_out >= tail_from else max(0.0, t[last_out + 1] - t0)
    return {"mean": _mean(v), "min": low, "max": high, "final": end, "ripple": max(tail) - min(tail),
            "over": over, "under": under, "settle": settle}


def build_record(preset: Preset, values: dict[str, float], t: Sequence[float], rows: Sequence[Sequence[float]],
                 t0: float, trigger: dict[str, str], metrics: Sequence[Metric] = (basic_metrics,),
                 **extra: Any) -> tuple[dict, list[list[float]]]:
    """返回（元数据, CSV 行）。时间以触发时刻为零点，便于多次记录对齐。"""
    if len(rows) < 10:
        raise UnknownNameError("可存档的采样不足，请先让仿真运行一会儿")
    channels = []
    for i, c in enumerate(preset.channels):
        column = [r[i] for r in rows]
        merged: dict[str, float | None] = {}
        for metric in metrics:
            # 非有限值写进 JSON 后浏览器无法解析，统一记为空。
            merged |= {k: v if v is not None and math.isfinite(v) else None for k, v in metric(t, column, t0).items()}
        channels.append({"signal": c.signal, "label": c.label, "unit": c.unit, "metrics": merged})
    every = -(-len(rows) // MAX_ROWS)
    meta = {
        "format": FORMAT, "simulated": True, "notice": NOTICE,
        "preset": preset.name, "title": preset.title, "trigger": trigger,
        "window": [t[0] - t0, t[-1] - t0], "decimation": every,
        "params": [{"name": n, "label": s.label, "unit": s.unit, "type": s.kind, "value": values[n]}
                   for n, s in preset.params.items()],
        "channels": channels, **extra,
    }
    return meta, [[ti - t0, *r] for ti, r in zip(t[::every], rows[::every])]


class RecordStore:
    """每次记录两个文件：<id>.json（参数与指标）、<id>.csv（波形，可直接用 Excel 打开）。"""

    def __init__(self, directory: Path):
        self.dir = directory
        self._cache: dict[str, tuple[tuple[int, int], dict]] = {}

    def save(self, meta: dict, wave: list[list[float]], label: str = "", auto: bool = False) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        base = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
        rid, n = base, 1
        while (self.dir / f"{rid}.json").exists():
            n += 1
            rid = f"{base}-{n}"
        meta = {"id": rid, "created": now, "label": clean_label(label), "auto": auto, **meta}
        path = self.dir / f"{rid}.csv"
        try:
            with path.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow([f"# {NOTICE}", meta["title"], meta["trigger"]["detail"]])
                writer.writerow(["t_s", *(c["signal"] for c in meta["channels"])])
                writer.writerows([[f"{r[0]:.9g}", *(f"{v:.7g}" for v in r[1:])] for r in wave])
            self._write(meta)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return meta

    def _write(self, meta: dict) -> None:
        # json 最后写且原子替换：列表只认 json，中途失败不会出现半条记录。
        target = self.dir / f"{meta['id']}.json"
        temp = target.with_suffix(".json.tmp")
        temp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, target)

    def _path(self, rid: Any) -> Path:
        if not isinstance(rid, str) or not re.fullmatch(r"[0-9-]{1,40}", rid) \
                or not (self.dir / f"{rid}.json").is_file():
            raise UnknownNameError(f"未知存档：{rid}")
        return self.dir / f"{rid}.json"

    def get(self, rid: str) -> dict:
        path = self._path(rid)
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ConfigError(f"存档 {rid} 已损坏：{exc}") from exc
        if not isinstance(meta, dict) or meta.get("format") != FORMAT or meta.get("id") != rid:
            raise ConfigError(f"存档 {rid} 的格式不受支持")
        return meta

    def list(self) -> list[dict]:
        """从新到旧的摘要；跳过损坏的文件。"""
        # 每次自动存档后页面都会刷新列表；未变化的文件用缓存，避免反复解析卡住仿真循环。
        cache = {}
        def _sort_key(p: Path) -> tuple[str, int]:
            parts = p.stem.split("-")
            return ("-".join(parts[:3]), int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0)

        for path in sorted(self.dir.glob("*.json"), key=_sort_key, reverse=True):
            try:
                stat = path.stat()
                key = (stat.st_mtime_ns, stat.st_size)
                old = self._cache.get(path.stem)
                cache[path.stem] = old if old and old[0] == key else (key, summary(self.get(path.stem)))
            except (ConfigError, UnknownNameError, KeyError, OSError):
                continue
        self._cache = cache
        return [dict(item) for _, item in cache.values()]

    def keep(self, rid: str, label: str) -> dict:
        """写备注并转为手动存档，不再被自动清理。"""
        meta = self.get(rid) | {"label": clean_label(label), "auto": False}
        self._write(meta)
        return summary(meta)

    def delete(self, rid: str) -> None:
        path = self._path(rid)
        path.unlink()
        path.with_suffix(".csv").unlink(missing_ok=True)

    def prune(self, keep: int) -> None:
        """只清理自动存档中最旧的部分。"""
        for item in [r for r in self.list() if r["auto"]][keep:]:
            self.delete(item["id"])

    def wave(self, rid: str, signal: str, points: int = 1000) -> dict:
        """单通道波形，按桶取最小 / 最大值，缩小后仍保留尖峰。"""
        path = self._path(rid).with_suffix(".csv")
        try:
            with path.open(newline="", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                next(reader)
                column = next(reader).index(signal)
                data = [(float(r[0]), float(r[column])) for r in reader]
        except (OSError, StopIteration, ValueError, IndexError) as exc:
            raise ConfigError(f"存档 {rid} 没有可用的 {signal} 波形") from exc
        size = -(-len(data) // points) if points else 1
        if size <= 2:
            return {"t": [d[0] for d in data], "v": [d[1] for d in data]}
        picked = []
        for i in range(0, len(data), size):
            bucket = data[i:i + size]
            picked += sorted({min(bucket, key=lambda d: d[1]), max(bucket, key=lambda d: d[1])})
        return {"t": [d[0] for d in picked], "v": [d[1] for d in picked]}


def clean_label(label: Any) -> str:
    return " ".join(str(label).split())[:80]


def summary(meta: dict) -> dict:
    return {k: meta[k] for k in ("id", "created", "label", "auto", "preset", "title", "trigger", "faults", "trip")}


def compare(a: dict, b: dict) -> dict:
    """对比两条记录；工况不一致时给出提示而不是默默比较。"""
    warnings = []
    if a["preset"] != b["preset"]:
        warnings.append(f"预设不同（{a['title']} / {b['title']}），只比较同名参数与通道")
    ta, tb = a["trigger"], b["trigger"]
    if ta["kind"] != tb["kind"] or (ta["kind"] == "fault" and ta["detail"] != tb["detail"]):
        warnings.append(f"触发事件不同（{ta['detail']} / {tb['detail']}），过冲与稳定时间不可直接比较")
    if set(a["faults"]) != set(b["faults"]):
        names = [" ".join(r["faults"]) or "无" for r in (a, b)]
        warnings.append(f"生效故障不同（{names[0]} / {names[1]}）")
    for name, r in (("A", a), ("B", b)):
        if r["trip"]:
            warnings.append(f"{name} 在记录窗口内触发了{r['trip']}，指标包含关断过程")
    wa, wb = (r["window"][1] - r["window"][0] for r in (a, b))
    if abs(wa - wb) > 0.05 * max(wa, wb):
        warnings.append("记录时长不同，平均值与终值的统计范围不一致")

    pb = {p["name"]: p for p in b["params"]}
    params = [{"name": p["name"], "label": p["label"], "unit": p["unit"], "type": p["type"],
               "a": p["value"], "b": pb[p["name"]]["value"]}
              for p in a["params"] if p["name"] in pb and p["value"] != pb[p["name"]]["value"]]
    cb = {c["signal"]: c for c in b["channels"]}
    channels = []
    for c in a["channels"]:
        if c["signal"] in cb:
            other = cb[c["signal"]]["metrics"]
            channels.append({"signal": c["signal"], "label": c["label"], "unit": c["unit"],
                             "metrics": {k: [v, other.get(k)] for k, v in c["metrics"].items()}})
    return {"notice": NOTICE, "a": summary(a), "b": summary(b), "warnings": warnings,
            "params": params, "channels": channels}
