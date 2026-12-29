import json

import pytest
from conftest import SENSOR_PLAN

from benchlog.baseline import BaselineError, compare, load_baselines
from benchlog.plan import PlanError, load_plan


def edit_plan(plan_dir, old, new):
    assert old in SENSOR_PLAN
    path = plan_dir / "test_plan.yaml"
    path.write_text(SENSOR_PLAN.replace(old, new, 1), encoding="utf-8")
    return path


def test_derived_values_follow_dependencies(plan):
    derived = plan.compute_derived({"ref": 10.0, "raw": 10.5})
    assert list(derived) == ["err_sq", "err"]
    assert derived["err"]["value"] == pytest.approx(0.5)
    assert derived["err_sq"]["value"] == pytest.approx(0.25)
    missing = plan.compute_derived({"ref": 10.0})
    assert missing["err"]["value"] is None and "raw" in missing["err"]["error"]


@pytest.mark.parametrize("old, new, message", [
    ('"raw - ref"', '"raw - ref + err_sq"', "循环依赖"),
    ('"raw - ref"', '"raw - other"', "未定义"),
    ('"raw - ref"', '"raw.real"', "不允许"),
    ('"raw - ref"', '"raw - mount"', "未定义"),
    ("key: raw,", "key: sqrt,", "变量名"),
    ("key: raw,", "key: ref,", "不能重复"),
    ("id: cold", "id: no", "字符串"),
    ("id: cold", "id: ../x", "只能包含"),
    ("id: cold", "id: HOT", "重复"),
    ("required: true", "requird: true", "未知配置项"),
    ("range: [-40, 125]", "range: [125, -40]", "最小值大于"),
    ("range: [-40, 125]", "range: [a, 1]", "有限数值"),
    ("params: {T: 85}", "params: {T: 1" + "0" * 400 + "}", "有限数值"),
    ("key: raw,", "key: \u00b5T,", "兼容字符"),
    ("key: raw,", "key: raw, keep: true,", "混入下一条"),
    ("source_type: calculation", "source_type: measured", "实测数据不能充当"),
    ("key: [T]", "key: [Q]", "params 中不存在"),
])
def test_plan_errors(plan_dir, old, new, message):
    with pytest.raises(PlanError, match=message):
        load_plan(edit_plan(plan_dir, old, new))


def test_yaml_tags_cannot_construct_objects(tmp_path):
    path = tmp_path / "p.yaml"
    path.write_text("project: !!python/object/apply:os.getcwd []", encoding="utf-8")
    with pytest.raises(PlanError):
        load_plan(path)


def test_baseline_alignment(plan):
    calc, sim = load_baselines(plan)
    assert calc.rows["hot"]["raw"] == 85.1
    assert calc.rows["hot"]["err"] == pytest.approx(0.1)
    assert calc.computed == ("err", "err_sq")
    assert sim.rows["cold"] == {"raw": -20.1}
    assert any("zero" in w for w in sim.warnings)


def test_compare_differences(plan):
    baselines = load_baselines(plan)
    rows = {(r["metric"], r["baseline"]): r for r in compare(plan, baselines, "cold", {"ref": -20.0, "raw": -19.8})}
    row = rows["raw", "calc"]
    assert row["diff"] == pytest.approx(0.4)
    assert row["pct"] == pytest.approx(0.4 / 20.2 * 100)
    assert row["baseline_source_type"] == "calculation"
    assert rows["raw", "spice"]["baseline_source_type"] == "simulation"
    assert ("ref", "spice") not in rows


def test_compare_zero_and_missing_baseline(plan):
    baselines = load_baselines(plan)
    rows = {r["baseline"]: r for r in compare(plan, baselines, "zero", {"raw": 0.3})}
    assert rows["calc"]["diff"] == pytest.approx(0.3)
    assert rows["calc"]["pct"] is None and "基准为 0" in rows["calc"]["note"]
    assert rows["spice"]["reference"] is None and rows["spice"]["diff"] is None


def test_compare_flag_excludes_setpoints(plan_dir):
    plan = load_plan(edit_plan(plan_dir, "required: true", "required: true, compare: false"))
    rows = compare(plan, load_baselines(plan), "hot", {"ref": 85.0, "raw": 85.0})
    assert {r["metric"] for r in rows} == {"raw"}


@pytest.mark.parametrize("text, message", [
    ("T,raw [K]\n85,1\n", "单位"),
    ("T,raw (K)\n85,1\n", "单位"),
    ("T,raw\n85,abc\n", "第 2 行"),
    ("T,raw\n85,nan\n", "有限数值"),
    ("T,raw\n85,1\n85.0,2\n", "同一工况"),
    ("T,raw\n85\n", "列数"),
    ("raw\n1\n", "缺少列：T"),
    ("T,raw,raw\n85,1,1\n", "列重复"),
    ("T,other\n85,1\n", "没有任何列"),
    ("", "空文件"),
])
def test_baseline_errors(plan, plan_dir, text, message):
    (plan_dir / "calc.csv").write_text(text, encoding="utf-8")
    with pytest.raises(BaselineError, match=message):
        load_baselines(plan)


def test_unknown_condition_and_column_warn(plan, plan_dir):
    (plan_dir / "calc.csv").write_text("T,raw,extra\n85,1,9\n999,1,9\n", encoding="utf-8")
    warnings = " ".join(load_baselines(plan)[0].warnings)
    assert "extra" in warnings and "第 3 行" in warnings


def test_scientific_notation_without_decimal_point(plan_dir):
    plan = load_plan(edit_plan(plan_dir, "range: [-40, 125]", "range: [-4e1, 10e-6]"))
    assert (plan.fields[0].low, plan.fields[0].high) == (-40.0, 1e-5)


@pytest.mark.parametrize("reference, actual, has_diff, note", [
    ("5e-324", 85.0, True, "百分比超出"),
    ("1e-300", 1e10, True, "百分比超出"),
    ("-1.7e308", 1.7e308, False, "偏差超出"),
])
def test_overflowing_deviation_is_a_note_not_infinity(plan, plan_dir, reference, actual, has_diff, note):
    (plan_dir / "calc.csv").write_text(f"T,raw\n85,{reference}\n", encoding="utf-8")
    row = compare(plan, load_baselines(plan), "hot", {"raw": actual})[0]
    assert (row["diff"] is not None) == has_diff and row["pct"] is None and note in row["note"]
    json.dumps(row, allow_nan=False)
