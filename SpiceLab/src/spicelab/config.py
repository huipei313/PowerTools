"""experiment.yaml 的读取与校验。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .logparse import COMPONENTS
from .netlist import Netlist
from .units import E_SERIES, parse_fraction, parse_number

MODES = ("grid", "mc", "ablation", "optimize")
MAX_POINTS = 20000


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Metric:
    name: str
    label: str
    unit: str = ""
    minimum: float | None = None
    maximum: float | None = None
    margin: float = 0.1
    margin_abs: float | None = None
    component: str = "auto"
    scale: float = 1.0

    @property
    def has_limits(self) -> bool:
        return self.minimum is not None or self.maximum is not None


@dataclass(frozen=True)
class Axis:
    param: str
    values: tuple[float, ...]
    unit: str = ""


@dataclass(frozen=True)
class GridConfig:
    axes: tuple[Axis, ...]


@dataclass(frozen=True)
class Spread:
    param: str  # "temperature" 表示温度变量
    dist: str
    nominal: float
    low: float
    high: float
    sigma: float


@dataclass(frozen=True)
class McConfig:
    samples: int
    seed: int
    spreads: tuple[Spread, ...]
    corners: str  # off | auto | full | sensitivity
    max_full_corners: int


@dataclass(frozen=True)
class Factor:
    name: str
    on: dict[str, float | str]
    off: dict[str, float | str]
    remove: tuple[str, ...]


@dataclass(frozen=True)
class AblationConfig:
    factors: tuple[Factor, ...]


@dataclass(frozen=True)
class Variable:
    param: str
    low: float
    high: float
    log: bool
    snap: str | None


@dataclass(frozen=True)
class Objective:
    metric: str
    goal: str  # minimize | maximize | target
    target: float
    weight: float
    scale: float | None


@dataclass(frozen=True)
class OptimizeConfig:
    variables: tuple[Variable, ...]
    objectives: tuple[Objective, ...]
    init: str
    init_samples: int
    max_evals: int
    penalty: float
    seed: int
    snap_neighbors: int
    max_snap_combos: int
    use_margin: bool


@dataclass(frozen=True)
class ExperimentConfig:
    name: str
    path: Path
    netlist: Path
    metrics: tuple[Metric, ...]
    params: dict[str, float | str] = field(default_factory=dict)
    ltspice: str | None = None
    timeout_s: float = 60.0
    workers: int = 4
    threads: int = 1
    keep_failed_logs: bool = True
    grid: GridConfig | None = None
    mc: McConfig | None = None
    ablation: AblationConfig | None = None
    optimize: OptimizeConfig | None = None

    @property
    def modes(self) -> tuple[str, ...]:
        return tuple(mode for mode in MODES if getattr(self, mode) is not None)


class _Section:
    """带路径的字典读取器：缺字段、类型错误、拼错的键都给出可定位的报错。"""

    def __init__(self, data: Any, where: str):
        if not isinstance(data, Mapping):
            raise ConfigError(f"{where} 应为键值映射，得到 {type(data).__name__}")
        # YAML 1.1 会把未加引号的键 on/off 读成 True/False，这里还原。
        self.data = {("on" if k else "off") if isinstance(k, bool) else k: v for k, v in data.items()}
        self.where = where
        self.used: set[str] = set()

    def has(self, key: str) -> bool:
        return self.data.get(key) is not None

    def raw(self, key: str, default: Any = ...) -> Any:
        self.used.add(key)
        value = self.data.get(key)
        if value is None:
            if default is ...:
                raise ConfigError(f"{self.where} 缺少必填项 `{key}`")
            return default
        return value

    def _convert(self, key: str, default: Any, convert: Any) -> Any:
        value = self.raw(key, default)
        if value is default:
            return default
        try:
            return convert(value)
        except (ValueError, TypeError) as exc:
            raise ConfigError(f"{self.where}.{key}: {exc}") from None

    def text(self, key: str, default: Any = ...) -> Any:
        return self._convert(key, default, str)

    def number(self, key: str, default: Any = ...) -> Any:
        return self._convert(key, default, parse_number)

    def fraction(self, key: str, default: Any = ...) -> Any:
        return self._convert(key, default, parse_fraction)

    def integer(self, key: str, default: int, low: int, high: int) -> int:
        value = self._convert(key, float(default), parse_number)
        if value != int(value) or not low <= value <= high:
            raise ConfigError(f"{self.where}.{key} 应为 {low}~{high} 的整数")
        return int(value)

    def flag(self, key: str, default: bool) -> bool:
        value = self.raw(key, default)
        if not isinstance(value, bool):
            raise ConfigError(f"{self.where}.{key} 应为 true 或 false")
        return value

    def choice(self, key: str, default: Any, options: tuple[str, ...]) -> str:
        value = self.text(key, default)
        if value not in options:
            raise ConfigError(f"{self.where}.{key}={value!r} 无效，可选: {', '.join(options)}")
        return value

    def items(self, key: str) -> list[_Section]:
        value = self.raw(key)
        if not isinstance(value, list) or not value:
            raise ConfigError(f"{self.where}.{key} 应为非空列表")
        return [_Section(item, f"{self.where}.{key}[{i}]") for i, item in enumerate(value)]

    def overrides(self, key: str) -> dict[str, float | str]:
        value = self.raw(key, {})
        if not isinstance(value, Mapping):
            raise ConfigError(f"{self.where}.{key} 应为 参数: 值 映射")
        result: dict[str, float | str] = {}
        for name, item in value.items():
            try:
                result[str(name)] = parse_number(item)
            except ValueError:
                result[str(name)] = str(item)
        return result

    def finish(self) -> None:
        if unknown := self.data.keys() - self.used:
            raise ConfigError(f"{self.where} 含未知字段: {', '.join(sorted(map(str, unknown)))}")


def _metric(section: _Section) -> Metric:
    name = section.text("name")
    metric = Metric(
        name=name,
        label=section.text("label", name),
        unit=section.text("unit", ""),
        minimum=section.number("min", None),
        maximum=section.number("max", None),
        margin=section.fraction("margin", 0.1),
        margin_abs=section.number("margin_abs", None),
        component=section.choice("component", "auto", COMPONENTS),
        scale=section.number("scale", 1.0),
    )
    section.finish()
    if None not in (metric.minimum, metric.maximum) and metric.minimum >= metric.maximum:
        raise ConfigError(f"{section.where}: min 必须小于 max")
    if metric.margin < 0 or (metric.margin_abs or 0) < 0:
        raise ConfigError(f"{section.where}: margin 不能为负")
    return metric


def _axis(section: _Section) -> Axis:
    param, unit = section.text("param"), section.text("unit", "")
    if section.has("values"):
        raw = section.raw("values")
        if not isinstance(raw, list):
            raise ConfigError(f"{section.where}.values 应为列表")
        try:
            values = [parse_number(v) for v in raw]
        except ValueError as exc:
            raise ConfigError(f"{section.where}.values: {exc}") from None
    else:
        start, stop = section.number("start"), section.number("stop")
        count = section.integer("num", 11, 2, 1000)
        if section.choice("scale", "linear", ("linear", "log")) == "log":
            if start <= 0 or stop <= 0:
                raise ConfigError(f"{section.where}: log 扫描要求 start/stop 为正")
            ratio = math.log(stop / start)
            values = [start * math.exp(ratio * i / (count - 1)) for i in range(count)]
        else:
            values = [start + (stop - start) * i / (count - 1) for i in range(count)]
        values = [float(f"{v:.6g}") for v in values]
    section.finish()
    unique = sorted(set(values))
    if len(unique) < 2:
        raise ConfigError(f"{section.where} 至少需要 2 个不同的取值")
    return Axis(param, tuple(unique), unit)


def _grid(section: _Section) -> GridConfig:
    axes = [_axis(_Section(section.raw("x"), f"{section.where}.x"))]
    if section.has("y"):
        axes.append(_axis(_Section(section.raw("y"), f"{section.where}.y")))
    section.finish()
    if len(axes) == 2 and axes[0].param.lower() == axes[1].param.lower():
        raise ConfigError(f"{section.where}: x 与 y 不能是同一参数")
    if math.prod(len(a.values) for a in axes) > MAX_POINTS:
        raise ConfigError(f"{section.where}: 网格点数超过 {MAX_POINTS}")
    return GridConfig(tuple(axes))


def _spread(section: _Section, netlist: Netlist, fixed: Mapping[str, Any]) -> Spread:
    param = section.text("param")
    dist = section.choice("dist", "normal", ("normal", "uniform"))
    fallback = {k.lower(): v for k, v in fixed.items()}.get(param.lower(), netlist.nominal(param))
    nominal = section.number("nominal", fallback)
    if not isinstance(nominal, float):
        raise ConfigError(f"{section.where}: {param} 在网表中不是纯数值，请显式给出 nominal")
    if section.has("tol") == section.has("tol_abs"):
        raise ConfigError(f"{section.where}: tol 与 tol_abs 必须且只能给出一个")
    tol = section.number("tol_abs") if section.has("tol_abs") else section.fraction("tol") * abs(nominal)
    if tol <= 0:
        raise ConfigError(f"{section.where}: 容差必须为正")
    sigma = section.number("sigma", tol / 3)
    section.finish()
    if sigma <= 0:
        raise ConfigError(f"{section.where}: sigma 必须为正")
    return Spread(param, dist, nominal, nominal - tol, nominal + tol, sigma)


def _temperature(section: _Section) -> Spread:
    dist = section.choice("dist", "uniform", ("normal", "uniform"))
    low, high = section.number("min"), section.number("max")
    nominal = section.number("nominal", 27.0)
    sigma = section.number("sigma", (high - low) / 6)
    section.finish()
    if not low < high or not low <= nominal <= high or sigma <= 0:
        raise ConfigError(f"{section.where}: 需要 min <= nominal <= max 且 sigma > 0")
    return Spread("temperature", dist, nominal, low, high, sigma)


def _mc(section: _Section, netlist: Netlist, fixed: Mapping[str, Any]) -> McConfig:
    spreads = [_spread(s, netlist, fixed) for s in section.items("params")]
    if section.has("temperature"):
        spreads.append(_temperature(_Section(section.raw("temperature"), f"{section.where}.temperature")))
    config = McConfig(
        samples=section.integer("samples", 200, 1, MAX_POINTS),
        seed=section.integer("seed", 1, 0, 2**31),
        spreads=tuple(spreads),
        corners=section.choice("corners", "auto", ("off", "auto", "full", "sensitivity")),
        max_full_corners=section.integer("max_full_corners", 64, 2, 4096),
    )
    section.finish()
    if config.corners == "full" and 2 ** len(spreads) > 4096:
        raise ConfigError(f"{section.where}: full 角组合过多，请改用 sensitivity")
    return config


def _ablation(section: _Section) -> AblationConfig:
    factors = []
    for item in section.items("factors"):
        off = _Section(item.raw("off"), f"{item.where}.off")
        remove = off.raw("remove", [])
        if not isinstance(remove, list):
            raise ConfigError(f"{off.where}.remove 应为元件名列表")
        factor = Factor(
            item.text("name"), item.overrides("on"), off.overrides("params"), tuple(map(str, remove))
        )
        off.finish()
        item.finish()
        if not factor.off and not factor.remove:
            raise ConfigError(f"{off.where} 需要 params 或 remove")
        factors.append(factor)
    section.finish()
    if len({f.name for f in factors}) != len(factors):
        raise ConfigError(f"{section.where}.factors 名称重复")
    return AblationConfig(tuple(factors))


def _optimize(section: _Section) -> OptimizeConfig:
    variables = []
    for item in section.items("variables"):
        low, high = item.number("min"), item.number("max")
        log = item.choice("scale", "log" if low > 0 else "linear", ("linear", "log")) == "log"
        snap = item.text("snap", None)
        if snap is not None and snap not in E_SERIES:
            raise ConfigError(f"{item.where}.snap={snap!r} 无效，可选: {', '.join(E_SERIES)}")
        variables.append(Variable(item.text("param"), low, high, log, snap))
        item.finish()
        if not low < high or (low <= 0 and (log or snap)):
            raise ConfigError(f"{item.where}: 需要 min < max；log 或 snap 还要求 min > 0")
    if len(variables) > 12:
        raise ConfigError(f"{section.where}: 最多 12 个寻优变量")

    objectives = []
    for item in section.items("objectives"):
        goal = item.choice("goal", ..., ("minimize", "maximize", "target"))
        objectives.append(
            Objective(
                metric=item.text("metric"),
                goal=goal,
                target=item.number("target") if goal == "target" else 0.0,
                weight=item.number("weight", 1.0),
                scale=item.number("scale", None),
            )
        )
        item.finish()
        if objectives[-1].weight <= 0 or (objectives[-1].scale or 1) <= 0:
            raise ConfigError(f"{item.where}: weight 与 scale 必须为正")
    config = OptimizeConfig(
        variables=tuple(variables),
        objectives=tuple(objectives),
        init=section.choice("init", "lhs", ("lhs", "random")),
        init_samples=section.integer("init_samples", 20, 1, 5000),
        max_evals=section.integer("max_evals", 60, 0, 5000),
        penalty=section.number("penalty", 100.0),
        seed=section.integer("seed", 1, 0, 2**31),
        snap_neighbors=section.integer("snap_neighbors", 2, 1, 4),
        max_snap_combos=section.integer("max_snap_combos", 64, 1, 1024),
        use_margin=section.flag("use_margin", False),
    )
    section.finish()
    return config


def _check_references(config: ExperimentConfig, netlist: Netlist) -> None:
    metrics = {m.name for m in config.metrics}
    if len(metrics) != len(config.metrics):
        raise ConfigError("metrics 名称重复")
    if missing := [m for m in metrics if m.lower() not in netlist.measures]:
        raise ConfigError(f"网表中没有对应的 .meas: {', '.join(sorted(missing))}")

    params: list[str] = list(config.params)
    elements: list[str] = []
    if config.grid:
        params += [axis.param for axis in config.grid.axes]
    if config.mc:
        params += [s.param for s in config.mc.spreads if s.param != "temperature"]
    if config.optimize:
        params += [v.param for v in config.optimize.variables]
        if unknown := {o.metric for o in config.optimize.objectives} - metrics:
            raise ConfigError(f"optimize.objectives 引用了未定义的指标: {', '.join(sorted(unknown))}")
    if config.ablation:
        for factor in config.ablation.factors:
            params += [*factor.on, *factor.off]
            elements += factor.remove
    if missing := {p for p in params if p.lower() not in netlist.parameters}:
        raise ConfigError(f"网表顶层没有这些 .param: {', '.join(sorted(missing))}")
    if missing := {e for e in elements if e.lower() not in netlist.elements}:
        raise ConfigError(f"网表顶层没有这些元件: {', '.join(sorted(missing))}")


def load_experiment(path: Path) -> tuple[ExperimentConfig, Netlist]:
    if not path.is_file():
        raise ConfigError(f"找不到配置文件: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError:
        raise ConfigError(f"{path.name} 不是 UTF-8 编码，请另存为 UTF-8") from None
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 语法错误: {exc}") from None
    root = _Section(data, path.name)
    netlist_path = (path.parent / root.text("netlist")).resolve()
    netlist = Netlist.load(netlist_path)
    fixed = root.overrides("params")

    def section(key: str) -> _Section:
        return _Section(root.raw(key), key)

    config = ExperimentConfig(
        name=root.text("name", path.stem),
        path=path,
        netlist=netlist_path,
        metrics=tuple(_metric(s) for s in root.items("metrics")),
        params=fixed,
        ltspice=root.text("ltspice", None),
        timeout_s=root.number("timeout_s", 60.0),
        workers=root.integer("workers", 4, 1, 64),
        threads=root.integer("threads", 1, 0, 64),
        keep_failed_logs=root.flag("keep_failed_logs", True),
        grid=_grid(section("grid")) if root.has("grid") else None,
        mc=_mc(section("mc"), netlist, fixed) if root.has("mc") else None,
        ablation=_ablation(section("ablation")) if root.has("ablation") else None,
        optimize=_optimize(section("optimize")) if root.has("optimize") else None,
    )
    root.finish()
    if config.timeout_s <= 0:
        raise ConfigError("timeout_s 必须为正")
    if not config.modes:
        raise ConfigError(f"至少需要配置一种实验模式: {', '.join(MODES)}")
    _check_references(config, netlist)
    return config, netlist
