"""预设 YAML 的读取与校验。"""

from __future__ import annotations

import math
import operator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..errors import ConfigError, ParamRangeError, ParamValueError

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


def number(value: Any, where: str) -> float:
    # PyYAML 按 YAML 1.1 会把 1e-6（无小数点）读成字符串，这里统一转换。
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            raise ConfigError(f"{where} 应为数字，实际为 {value!r}") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ConfigError(f"{where} 应为有限数字，实际为 {value!r}")
    return float(value)


def number_or_name(value: Any, where: str) -> float | str:
    if isinstance(value, str):
        try:
            return number(value, where)
        except ConfigError:
            return value
    return number(value, where)


def check_keys(data: Any, where: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    if not isinstance(data, dict):
        raise ConfigError(f"{where} 应为映射")
    missing = required - data.keys()
    unknown = data.keys() - required - optional
    if missing:
        raise ConfigError(f"{where} 缺少字段：{'、'.join(sorted(missing))}")
    if unknown:
        raise ConfigError(f"{where} 含未知字段：{'、'.join(sorted(map(str, unknown)))}")
    return data


def load_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"文件不存在：{path}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{path.name} 不是 UTF-8 编码，请另存为 UTF-8") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name} 不是合法 YAML：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} 顶层应为映射")
    return data


@dataclass(slots=True)
class ParamSpec:
    name: str
    label: str
    value: float
    min: float
    max: float
    step: float | None
    unit: str
    group: str
    kind: str
    log: bool

    @classmethod
    def parse(cls, name: str, raw: Any) -> "ParamSpec":
        where = f"params.{name}"
        check_keys(raw, where, {"value"}, {"label", "min", "max", "step", "unit", "group", "type", "log"})
        kind = raw.get("type", "bool" if isinstance(raw["value"], bool) else "float")
        if kind not in ("float", "int", "bool"):
            raise ConfigError(f"{where}.type 只能是 float / int / bool")
        if kind == "bool":
            if not isinstance(raw["value"], bool):
                raise ConfigError(f"{where}.value 应为 true / false")
            value, low, high = float(raw["value"]), 0.0, 1.0
        else:
            if "min" not in raw or "max" not in raw:
                raise ConfigError(f"{where} 需要 min 与 max")
            value = number(raw["value"], f"{where}.value")
            low, high = number(raw["min"], f"{where}.min"), number(raw["max"], f"{where}.max")
            if not low <= value <= high or low == high:
                raise ConfigError(f"{where} 需满足 min <= value <= max 且 min < max")
        log = bool(raw.get("log", False))
        if log and low <= 0:
            raise ConfigError(f"{where} 使用 log 时 min 必须大于 0")
        step = number(raw["step"], f"{where}.step") if "step" in raw else None
        return cls(name, str(raw.get("label", name)), value, low, high, step,
                   str(raw.get("unit", "")), str(raw.get("group", "参数")), kind, log)

    def coerce(self, value: Any) -> float:
        if isinstance(value, bool):
            if self.kind != "bool":
                raise ParamValueError(f"{self.name} 需要数字")
            return float(value)
        # 过大的整数会让 isfinite 溢出，先按范围拒绝。
        if isinstance(value, int) and abs(value) > 1e300:
            raise ParamRangeError(f"{self.name} 超出范围 [{self.min:g}, {self.max:g}]")
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ParamValueError(f"{self.name} 需要有限数字，收到 {value!r}")
        if self.kind == "bool" and value not in (0, 1):
            raise ParamValueError(f"{self.name} 只能是 0 或 1")
        if self.kind == "int" and value != int(value):
            raise ParamValueError(f"{self.name} 需要整数")
        if not self.min <= value <= self.max:
            raise ParamRangeError(f"{self.name}={value:g} 超出范围 [{self.min:g}, {self.max:g}]")
        return float(value)

    def describe(self) -> dict:
        return {"name": self.name, "label": self.label, "default": self.value, "min": self.min,
                "max": self.max, "step": self.step, "unit": self.unit, "group": self.group,
                "type": self.kind, "log": self.log}


@dataclass(slots=True)
class SensorSpec:
    name: str
    source: str
    gain: float
    offset: float
    noise: float


@dataclass(slots=True)
class ProtectionSpec:
    id: str
    label: str
    signal: str
    op: str
    threshold: float | str
    delay: float
    blanking: float
    action: str
    retry_delay: float


@dataclass(slots=True)
class ChannelSpec:
    signal: str
    label: str
    unit: str
    per_div: float
    position: float
    visible: bool


@dataclass(slots=True)
class Preset:
    name: str
    title: str
    description: str
    base_dir: Path
    plant_type: str
    plant_options: dict
    dt: float
    time_scale: float
    sample_every: int
    seed: int
    params: dict[str, ParamSpec]
    inputs: dict[str, str]
    controllers: list[dict]
    sensors: dict[str, SensorSpec]
    protections: list[ProtectionSpec]
    faults: list[dict]
    channels: list[ChannelSpec]
    roles: dict[str, str] = field(default_factory=dict)


def _list(data: dict, key: str) -> list:
    value = data.get(key) or []
    if not isinstance(value, list):
        raise ConfigError(f"{key} 应为列表")
    return value


def _unique(items: list[str], where: str) -> None:
    dup = {x for x in items if items.count(x) > 1}
    if dup:
        raise ConfigError(f"{where} 重复：{'、'.join(sorted(dup))}")


def _protection(raw: Any, i: int) -> ProtectionSpec:
    where = f"protections[{i}]"
    check_keys(raw, where, {"id", "signal", "op", "threshold"},
               {"label", "delay", "blanking", "action", "retry_delay"})
    if raw["op"] not in OPS:
        raise ConfigError(f"{where}.op 只能是 {' '.join(OPS)}")
    action = raw.get("action", "latch")
    if action not in ("latch", "retry"):
        raise ConfigError(f"{where}.action 只能是 latch / retry")
    return ProtectionSpec(
        str(raw["id"]), str(raw.get("label", raw["id"])), str(raw["signal"]), raw["op"],
        number_or_name(raw["threshold"], f"{where}.threshold"),
        number(raw.get("delay", 0), f"{where}.delay"),
        number(raw.get("blanking", 0), f"{where}.blanking"),
        action, number(raw.get("retry_delay", 0.1), f"{where}.retry_delay"))


def _channel(raw: Any, i: int) -> ChannelSpec:
    where = f"channels[{i}]"
    check_keys(raw, where, {"signal"}, {"label", "unit", "per_div", "position", "visible"})
    per_div = number(raw.get("per_div", 1), f"{where}.per_div")
    if per_div <= 0:
        raise ConfigError(f"{where}.per_div 必须大于 0")
    return ChannelSpec(str(raw["signal"]), str(raw.get("label", raw["signal"])), str(raw.get("unit", "")),
                       per_div, number(raw.get("position", 0), f"{where}.position"),
                       bool(raw.get("visible", True)))


def load_preset(path: Path) -> Preset:
    data = load_yaml(path)
    try:
        return parse_preset(data, path)
    except ConfigError as exc:
        raise ConfigError(f"{path.name}：{exc}") from exc
    except (TypeError, ValueError, AttributeError, KeyError) as exc:
        raise ConfigError(f"{path.name} 结构有误：{exc}") from exc


def parse_preset(data: dict, path: Path) -> Preset:
    check_keys(data, "预设", {"title", "plant", "sim", "params", "channels"},
               {"description", "inputs", "controllers", "sensors", "protections", "faults", "roles"})
    plant = check_keys(data["plant"], "plant", {"type"}, {"options"})
    sim = check_keys(data["sim"], "sim", {"dt"}, {"time_scale", "sample_every", "seed"})
    dt = number(sim["dt"], "sim.dt")
    time_scale = number(sim.get("time_scale", 1), "sim.time_scale")
    sample_every = int(number(sim.get("sample_every", 1), "sim.sample_every"))
    if dt <= 0 or time_scale <= 0 or sample_every < 1:
        raise ConfigError("sim 需满足 dt > 0、time_scale > 0、sample_every >= 1")

    if not isinstance(data["params"], dict):
        raise ConfigError("params 应为映射")
    params = {str(k): ParamSpec.parse(str(k), v) for k, v in data["params"].items()}

    sensors = {}
    for name, raw in (data.get("sensors") or {}).items():
        where = f"sensors.{name}"
        check_keys(raw, where, {"source"}, {"gain", "offset", "noise"})
        sensors[str(name)] = SensorSpec(str(name), str(raw["source"]),
                                        number(raw.get("gain", 1), f"{where}.gain"),
                                        number(raw.get("offset", 0), f"{where}.offset"),
                                        number(raw.get("noise", 0), f"{where}.noise"))

    protections = [_protection(p, i) for i, p in enumerate(_list(data, "protections"))]
    _unique([p.id for p in protections], "protections.id")
    channels = [_channel(c, i) for i, c in enumerate(_list(data, "channels"))]
    if not 1 <= len(channels) <= 8:
        raise ConfigError("channels 需要 1 到 8 个通道")
    _unique([c.signal for c in channels], "channels.signal")

    return Preset(
        name=path.stem, title=str(data["title"]), description=str(data.get("description", "")).strip(),
        base_dir=path.parent, plant_type=str(plant["type"]), plant_options=dict(plant.get("options") or {}),
        dt=dt, time_scale=time_scale, sample_every=sample_every,
        seed=int(number(sim.get("seed", 1), "sim.seed")), params=params,
        inputs={str(k): str(v) for k, v in (data.get("inputs") or {}).items()},
        controllers=_list(data, "controllers"), sensors=sensors, protections=protections,
        faults=_list(data, "faults"), channels=channels,
        roles={str(k): str(v) for k, v in (data.get("roles") or {}).items()})
