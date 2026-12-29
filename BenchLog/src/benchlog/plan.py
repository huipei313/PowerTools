"""Load and validate test_plan.yaml."""

from __future__ import annotations

import keyword
import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import yaml

from . import BenchLogError
from .formula import RESERVED_NAMES, Formula, FormulaError

SOURCE_LABELS = {
    "measured": "硬件实测",
    "simulation": "仿真结果",
    "calculation": "理论计算",
    "mock_demo": "MOCK DEMO（虚构演示数据，非实测）",
}
BASELINE_SOURCE_TYPES = ("simulation", "calculation", "mock_demo")
FIELD_TYPES = ("number", "text", "choice")
MAX_BASELINES = 4

_ID = re.compile(r"[\w-]{1,48}")
_SCIENTIFIC = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)[eE][+-]?\d+")


class PlanError(BenchLogError):
    pass


@dataclass(frozen=True)
class Field:
    digits: ClassVar[int] = 12  # show readings as entered

    key: str
    label: str
    type: str = "number"
    unit: str = ""
    required: bool = False
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()
    hint: str = ""
    compare: bool = True
    keep: bool = False


@dataclass(frozen=True)
class Derived:
    digits: ClassVar[int] = 6

    key: str
    label: str
    formula: Formula
    unit: str = ""
    low: float | None = None
    high: float | None = None
    compare: bool = True


@dataclass(frozen=True)
class Condition:
    id: str
    label: str
    params: dict[str, float]


@dataclass(frozen=True)
class BaselineSpec:
    id: str
    label: str
    source_type: str
    path: Path
    display_path: str
    key: tuple[str, ...]
    columns: dict[str, str]
    note: str = ""


@dataclass(frozen=True)
class Plan:
    path: Path
    project_id: str
    project_name: str
    description: str
    mock_demo: bool
    fields: tuple[Field, ...]
    derived: tuple[Derived, ...]
    conditions: tuple[Condition, ...]
    baselines: tuple[BaselineSpec, ...]
    tags: tuple[str, ...]

    @property
    def source_types(self) -> tuple[str, ...]:
        return ("mock_demo",) if self.mock_demo else tuple(SOURCE_LABELS)

    @property
    def metrics(self) -> tuple[Field | Derived, ...]:
        """Numeric quantities in display order: number fields, then derived values."""
        return tuple(f for f in self.fields if f.type == "number") + self.derived

    def condition(self, condition_id: str) -> Condition | None:
        return next((c for c in self.conditions if c.id == condition_id), None)

    def compute_derived(self, values: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        known = {k: v for k, v in values.items() if isinstance(v, (int, float))}
        results: dict[str, dict[str, Any]] = {}
        for item in evaluation_order(self.derived):
            try:
                value, error = item.formula.evaluate(known), None
                known[item.key] = value
            except FormulaError as exc:
                value, error = None, exc.message
            results[item.key] = {"value": value, "unit": item.unit, "formula": item.formula.text, "error": error}
        return {item.key: results[item.key] for item in self.derived}

    def range_warnings(self, values: Mapping[str, Any]) -> list[str]:
        warnings = []
        for metric in self.metrics:
            value = values.get(metric.key)
            if value is None:
                continue
            if (metric.low is not None and value < metric.low) or (metric.high is not None and value > metric.high):
                warnings.append(
                    f"{metric.label} = {value:.{metric.digits}g} {metric.unit}".rstrip()
                    + f" 超出合理范围 {range_text(metric)}"
                )
        return warnings


def normal_unit(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace(" ", "")


def range_text(metric: Field | Derived) -> str:
    if metric.low is None and metric.high is None:
        return ""
    if metric.low is None:
        return f"≤ {metric.high:g} {metric.unit}".rstrip()
    if metric.high is None:
        return f"≥ {metric.low:g} {metric.unit}".rstrip()
    return f"{metric.low:g} ~ {metric.high:g} {metric.unit}".rstrip()


def evaluation_order(derived: tuple[Derived, ...]) -> list[Derived]:
    keys = {item.key for item in derived}
    done: set[str] = set()
    ordered: list[Derived] = []
    pending = list(derived)
    while pending:
        ready = [item for item in pending if not (item.formula.names & keys) - done]
        if not ready:
            raise PlanError("派生公式存在循环依赖：" + ", ".join(item.key for item in pending))
        ordered += ready
        done |= {item.key for item in ready}
        pending = [item for item in pending if item.key not in done]
    return ordered


class _Reader:
    """Typed access to one YAML mapping, rejecting misspelled keys."""

    def __init__(self, data: Any, where: str, allowed: set[str]):
        if not isinstance(data, dict):
            raise PlanError(f"{where} 必须是键值映射")
        unknown = [str(k) for k in data if k not in allowed]
        if unknown:
            raise PlanError(f"{where} 含未知配置项：{', '.join(unknown)}")
        self.data = data
        self.where = where

    def text(self, key: str, default: str | None = None) -> str:
        value = self.data.get(key, default)
        if value is None:
            raise PlanError(f"{self.where} 缺少 {key}")
        if not isinstance(value, str):
            raise PlanError(f"{self.where}.{key} 必须是字符串（必要时请加引号），当前为 {value!r}")
        return value.strip()

    def identifier(self, key: str) -> str:
        value = self.text(key)
        if not _ID.fullmatch(value):
            raise PlanError(f"{self.where}.{key} 只能包含文字、数字、下划线、连字符，且不超过 48 字符：{value!r}")
        return value

    def flag(self, key: str, default: bool = False) -> bool:
        value = self.data.get(key, default)
        if not isinstance(value, bool):
            raise PlanError(f"{self.where}.{key} 必须是 true 或 false")
        return value

    def items(self, key: str) -> list[Any]:
        value = self.data.get(key) or []
        if not isinstance(value, list):
            raise PlanError(f"{self.where}.{key} 必须是列表")
        return value

    def texts(self, key: str) -> tuple[str, ...]:
        values = self.items(key)
        if not all(isinstance(v, str) for v in values):
            raise PlanError(f"{self.where}.{key} 的每一项都必须是字符串（必要时请加引号）")
        return tuple(values)

    def bounds(self) -> tuple[float | None, float | None]:
        value = self.data.get("range")
        if value is None:
            return None, None
        if not isinstance(value, list) or len(value) != 2:
            raise PlanError(f"{self.where}.range 必须是 [最小值, 最大值]，单侧不限时用 null")
        low, high = (None if v is None else _number(v, f"{self.where}.range") for v in value)
        if low is not None and high is not None and low > high:
            raise PlanError(f"{self.where}.range 的最小值大于最大值")
        return low, high


def _number(value: Any, where: str) -> float:
    # PyYAML reads 10e-6 (no decimal point) as a string.
    scientific = isinstance(value, str) and _SCIENTIFIC.fullmatch(value)
    try:
        number = float(value) if scientific or type(value) in (int, float) else math.nan
    except OverflowError:
        number = math.nan
    if not math.isfinite(number):
        raise PlanError(f"{where} 必须是有限数值，当前为 {str(value)[:40]!r}")
    return number


def _field(data: Any, index: int) -> Field:
    r = _Reader(data, f"fields[{index}]", {"key", "label", "type", "unit", "required", "range", "choices", "hint", "compare", "keep"})
    key = r.text("key")
    kind = r.text("type", "number")
    if kind not in FIELD_TYPES:
        raise PlanError(f"{r.where}.type 必须是 {' / '.join(FIELD_TYPES)}")
    low, high = r.bounds()
    choices = r.texts("choices")
    if (kind == "choice") != bool(choices):
        raise PlanError(f"{r.where}：type: choice 与 choices 必须同时使用")
    if kind != "number" and (low is not None or high is not None):
        raise PlanError(f"{r.where}：只有 number 字段可以设置 range")
    if kind == "number" and r.flag("keep"):
        raise PlanError(f"{r.where}：读数不能设置 keep，否则上一条的数值会混入下一条记录")
    return Field(key, r.text("label", key), kind, r.text("unit", ""), r.flag("required"), low, high, choices,
                 r.text("hint", ""), r.flag("compare", True), r.flag("keep"))


def _derived(data: Any, index: int) -> Derived:
    r = _Reader(data, f"derived[{index}]", {"key", "label", "unit", "formula", "range", "compare"})
    key = r.text("key")
    try:
        formula = Formula(r.text("formula"))
    except FormulaError as exc:
        raise PlanError(f"{r.where}（{key}）{exc.message}") from exc
    low, high = r.bounds()
    return Derived(key, r.text("label", key), formula, r.text("unit", ""), low, high, r.flag("compare", True))


def _condition(data: Any, index: int) -> Condition:
    r = _Reader(data, f"conditions[{index}]", {"id", "label", "params"})
    params = data.get("params") or {}
    if not isinstance(params, dict):
        raise PlanError(f"{r.where}.params 必须是键值映射")
    condition_id = r.identifier("id")
    return Condition(
        condition_id,
        r.text("label", condition_id),
        {str(k): _number(v, f"{r.where}.params.{k}") for k, v in params.items()},
    )


def _baseline(data: Any, index: int, folder: Path) -> BaselineSpec:
    r = _Reader(data, f"baselines[{index}]", {"id", "label", "source_type", "path", "key", "columns", "note"})
    baseline_id = r.identifier("id")
    source_type = r.text("source_type")
    if source_type not in BASELINE_SOURCE_TYPES:
        raise PlanError(f"{r.where}.source_type 必须是 {' / '.join(BASELINE_SOURCE_TYPES)}（实测数据不能充当理论/仿真基准）")
    columns = data.get("columns") or {}
    if not isinstance(columns, dict) or not all(isinstance(v, str) for v in columns.values()):
        raise PlanError(f"{r.where}.columns 必须是 字段名: CSV列名 的映射")
    path = r.text("path")
    return BaselineSpec(
        baseline_id, r.text("label", baseline_id), source_type, (folder / path).resolve(), Path(path).name,
        r.texts("key") or ("condition",), {str(k): v for k, v in columns.items()}, r.text("note", ""),
    )


def _unique(values: list[str], what: str) -> None:
    seen: set[str] = set()
    for value in values:
        # Case-insensitive because ids become Windows file names.
        if value.casefold() in seen:
            raise PlanError(f"{what} 重复：{value}")
        seen.add(value.casefold())


def load_plan(path: str | Path) -> Plan:
    path = Path(path).resolve()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise PlanError(f"无法读取测试计划：{path.name}（{exc.strerror}）") from exc
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise PlanError(f"测试计划不是有效的 UTF-8 YAML：{exc}") from exc

    root = _Reader(data, "test_plan", {"project", "fields", "derived", "conditions", "baselines", "tags"})
    project = _Reader(data.get("project"), "project", {"id", "name", "description", "mock_demo"})
    project_id = project.identifier("id")
    plan = Plan(
        path=path,
        project_id=project_id,
        project_name=project.text("name", project_id),
        description=project.text("description", ""),
        mock_demo=project.flag("mock_demo"),
        fields=tuple(_field(d, i) for i, d in enumerate(root.items("fields"))),
        derived=tuple(_derived(d, i) for i, d in enumerate(root.items("derived"))),
        conditions=tuple(_condition(d, i) for i, d in enumerate(root.items("conditions"))),
        baselines=tuple(_baseline(d, i, path.parent) for i, d in enumerate(root.items("baselines"))),
        tags=root.texts("tags"),
    )
    _check(plan)
    return plan


def _check(plan: Plan) -> None:
    if not plan.fields:
        raise PlanError("fields 至少需要一个测试字段")
    if not plan.conditions:
        raise PlanError("conditions 至少需要一个工况")
    if len(plan.baselines) > MAX_BASELINES:
        raise PlanError(f"baselines 最多 {MAX_BASELINES} 个（再多则图中无法可靠区分）")

    keys = [item.key for item in (*plan.fields, *plan.derived)]
    for key in keys:
        if not key.isidentifier() or keyword.iskeyword(key) or key in RESERVED_NAMES:
            raise PlanError(f"字段 key 不可用作公式变量名：{key!r}")
        # Python normalizes identifiers inside formulas, so the micro sign would never match itself.
        if unicodedata.normalize("NFKC", key) != key:
            raise PlanError(f"字段 key {key!r} 含兼容字符，请改用 {unicodedata.normalize('NFKC', key)!r}")
    if len(set(keys)) != len(keys):
        raise PlanError("fields 与 derived 的 key 不能重复")
    _unique([c.id for c in plan.conditions], "工况 id")
    _unique([b.id for b in plan.baselines], "基准 id")

    metric_keys = {m.key for m in plan.metrics}
    for item in plan.derived:
        unknown = sorted(item.formula.names - metric_keys)
        if unknown:
            raise PlanError(f"派生量 {item.key} 引用了未定义的数值字段：{', '.join(unknown)}")
    evaluation_order(plan.derived)

    for spec in plan.baselines:
        unknown = sorted(spec.columns.keys() - metric_keys)
        if unknown:
            raise PlanError(f"基准 {spec.id} 的 columns 引用了未定义的数值字段：{', '.join(unknown)}")
        if spec.key != ("condition",):
            for condition in plan.conditions:
                absent = [k for k in spec.key if k not in condition.params]
                if absent:
                    raise PlanError(f"基准 {spec.id} 的工况键 {', '.join(absent)} 在工况 {condition.id} 的 params 中不存在")
