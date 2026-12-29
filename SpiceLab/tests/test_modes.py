import math

import pytest

from spicelab.config import ConfigError, Metric
from spicelab.experiment import classify, violation
from spicelab.modes import ablation, grid, mc, optimize
from spicelab.modes.optimize import latin_hypercube, nelder_mead

METRICS = """
metrics:
  - {name: fc, unit: Hz, min: 1000, max: 2000, margin: 10%}
  - {name: loss, unit: dB, component: db, min: -1}
"""


def leftovers(root):
    return list(root.iterdir()) if root.exists() else []


def test_classify_and_violation():
    both = Metric("m", "m", minimum=0.0, maximum=10.0, margin=0.1)
    assert [classify(both, v) for v in (5.0, 0.5, 9.5, 10.0, 10.1, None)] == [
        "safe", "marginal", "marginal", "marginal", "fail", "error",
    ]  # fmt: skip
    upper = Metric("m", "m", maximum=100.0, margin=0.1)
    assert [classify(upper, v) for v in (-1e9, 89.0, 91.0, 101.0)] == ["safe", "safe", "marginal", "fail"]
    assert classify(Metric("m", "m", maximum=0.0, margin_abs=1.0), -0.5) == "marginal"
    assert classify(Metric("m", "m"), 1e9) == "safe"
    assert violation(upper, 150.0) == pytest.approx(0.5) and violation(upper, 50.0) == 0


def test_grid_2d(mock_project, work_root):
    exp, executor = mock_project(
        METRICS + "grid:\n  x: {param: R, values: [500, 1k, 2k]}\n  y: {param: C, values: [100n, 200n]}\n"
    )
    result = grid.run(exp)
    assert len(result["cells"]) == 6 == len(executor.netlists)
    by_index = {r.index: r for r in exp.records}
    cell = by_index[result["cells"][1 * 3 + 0]]  # y=200n, x=500
    assert cell.params == {"R": 500.0, "C": 2e-7}
    assert cell.metrics["fc"] == pytest.approx(1 / (2 * math.pi * 510 * 2e-7), rel=1e-6)
    assert result["counts"] == {"fail": 4, "safe": 2}
    assert leftovers(work_root) == []


def test_mc_statistics_and_corners(mock_project):
    exp, executor = mock_project(
        METRICS
        + "mc:\n  samples: 300\n  seed: 7\n  params:\n"
        + "    - {param: R, dist: uniform, tol: 5%}\n    - {param: C, tol: 10%}\n"
        + "  temperature: {min: -40, max: 85}\n"
    )
    result = mc.run(exp)
    by_index = {r.index: r for r in exp.records}
    assert result["corner_method"] == "full" and len(result["corners"]) == 8
    stats = result["metrics"]["fc"]
    worst = by_index[stats["corner_min"]]
    assert worst.params == pytest.approx({"R": 1050.0, "C": 1.1e-7})
    assert by_index[stats["corner_max"]].params == pytest.approx({"R": 950.0, "C": 0.9e-7})
    assert stats["min"] <= stats["quantiles"]["P5"] <= stats["quantiles"]["P50"] <= stats["max"]
    low, high = result["yield_ci95"]
    assert low <= result["yield"] <= high
    samples = [by_index[i] for i in result["samples"]]
    assert all(950 <= r.params["R"] <= 1050 and -40 <= r.temperature <= 85 for r in samples)
    spread = [r.params["C"] for r in samples]
    mean = sum(spread) / len(spread)
    sigma = math.sqrt(sum((v - mean) ** 2 for v in spread) / (len(spread) - 1))
    assert sigma == pytest.approx(1e-7 * 0.1 / 3, rel=0.15)
    assert any(".temp 85" in text for text in executor.netlists)


def test_mc_is_reproducible_and_sensitivity_matches_full(mock_project):
    body = METRICS + "mc:\n  samples: 20\n  corners: METHOD\n  params: [{param: R, tol: 5%}, {param: C, tol: 5%}]\n"
    found = []
    for method in ("full", "sensitivity"):
        exp, _ = mock_project(body.replace("METHOD", method))
        result = mc.run(exp)
        by_index = {r.index: r for r in exp.records}
        stats = result["metrics"]["fc"]
        found.append((result["yield"], stats["mean"], by_index[stats["corner_min"]].params, by_index[stats["corner_max"]].params))
    assert found[0] == found[1]


def test_ablation_ranking_and_removal(mock_project):
    exp, executor = mock_project(
        METRICS
        + "ablation:\n  factors:\n"
        + "    - {name: small, on: {C: 101n}, off: {params: {C: 100n}}}\n"
        + "    - {name: big, off: {params: {Rpar: 1}}, on: {Rpar: 200}}\n"
        + "    - {name: dummy, off: {remove: [Rx]}}\n"
    )
    result = ablation.run(exp)["metrics"]["fc"]
    assert [f["factor"] for f in result["factors"]] == ["big", "small", "dummy"]
    assert result["factors"][0]["leave_one_out"] < 0 and result["factors"][2]["leave_one_out"] == 0
    assert sum(f["share"] for f in result["factors"]) == pytest.approx(1)
    assert result["gap"] == pytest.approx(result["full"] - result["ideal"])
    assert abs(result["interaction"]) < abs(result["gap"]) * 0.05
    assert len(executor.netlists) == 8
    assert sum("\nRx " not in text for text in executor.netlists) == 4


OPTIMIZE = """
optimize:
  variables:
    - {param: R, min: 100, max: 100k, snap: E96}
    - {param: C, min: 1n, max: 1u, snap: E24}
  objectives: [{metric: fc, goal: target, target: 1500}]
  init_samples: 12
  max_evals: 60
"""


def test_optimize_with_snap_and_rerun(mock_project):
    exp, _ = mock_project(METRICS + OPTIMIZE)
    result = optimize.run(exp)
    by_index = {r.index: r for r in exp.records}
    solutions = {s["key"]: s for s in result["solutions"]}
    assert set(solutions) == {"nominal", "continuous", "nearest", "snapped"}
    assert by_index[solutions["continuous"]["run"]].metrics["fc"] == pytest.approx(1500, rel=0.01)
    final = solutions["snapped"]
    from spicelab.units import snap

    assert final["values"]["R"] == pytest.approx(snap(final["values"]["R"], "E96"))
    assert final["values"]["C"] == pytest.approx(snap(final["values"]["C"], "E24"))
    assert final["cost"] <= solutions["nearest"]["cost"]
    record = by_index[final["run"]]  # 指标来自标准值的实际复跑，而非沿用连续解
    assert record.params == final["values"]
    assert record.metrics["fc"] == pytest.approx(
        1 / (2 * math.pi * (final["values"]["R"] + 10) * final["values"]["C"]), rel=1e-6
    )


def test_optimize_respects_constraints(mock_project):
    exp, _ = mock_project(
        "metrics: [{name: fc, min: 1000, max: 2000}, {name: loss, component: db}]\n"
        "optimize:\n  variables: [{param: R, min: 100, max: 100k}]\n"
        "  objectives: [{metric: fc, goal: maximize}]\n  init_samples: 10\n  max_evals: 60\n"
    )
    final = optimize.run(exp)["solutions"][-1]
    record = next(r for r in exp.records if r.index == final["run"])
    assert 1950 < record.metrics["fc"] <= 2002


def test_optimize_survives_failed_simulations(mock_project):
    def flaky(work_dir, text):
        from spicelab.netlist import Netlist

        if Netlist(text).nominal("R") > 5000:
            (work_dir / "run.log").write_text("Fatal Error: diverged\n")
            return 1
        return None

    exp, _ = mock_project(METRICS + OPTIMIZE, behavior=flaky)
    result = optimize.run(exp)
    assert any(t["cost"] is None for t in result["trace"])
    assert result["solutions"][-1]["feasible"]


def test_latin_hypercube_is_stratified():
    import random

    rows = latin_hypercube(10, 3, random.Random(0))
    for column in zip(*rows):
        assert sorted(int(v * 10) for v in column) == list(range(10))


@pytest.mark.parametrize("budget", [1, 3, 10, 200])
def test_nelder_mead_budget_and_convergence(budget):
    calls = []

    def bowl(x):
        calls.append(x)
        return (x[0] - 0.3) ** 2 + 5 * (x[1] - 0.9) ** 2

    best, cost = nelder_mead(bowl, [0.7, 0.2], budget)
    assert len(calls) <= budget and all(0 <= v <= 1 for x in calls for v in x)
    if budget == 200:
        assert best == pytest.approx([0.3, 0.9], abs=1e-3) and cost < 1e-5


def test_cache_and_failed_log(mock_project, tmp_path):
    def missing(work_dir, _):
        (work_dir / "run.log").write_text('Measurement "fc" FAIL\'ed\nloss: v(out)=(0dB,0) at 10\n')
        return 0

    exp, executor = mock_project(
        METRICS + "grid: {x: {param: R, values: [1k, 2k]}}\n", behavior=missing, failed_log_dir=tmp_path / "logs"
    )
    grid.run(exp)
    grid.run(exp)
    assert len(executor.netlists) == 2  # 第二次全部命中缓存
    assert {r.run_status for r in exp.records} == {"meas_failed"}
    assert sorted(p.name for p in (tmp_path / "logs").iterdir()) == ["run_0001.log", "run_0002.log"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (METRICS, "至少需要配置一种"),
        (METRICS + "grid: {x: {param: Q, values: [1, 2]}}", "没有这些 .param"),
        (METRICS + "grid: {x: {param: R, values: [1, 2]}, z: 1}", "未知字段"),
        (METRICS + "grid: {x: {param: R, start: 0, stop: 5, scale: log}}", "为正"),
        ("metrics: [{name: zz}]\ngrid: {x: {param: R, values: [1, 2]}}", "没有对应的 .meas"),
        ("metrics: [{name: fc, min: 5, max: 1}]\ngrid: {x: {param: R, values: [1, 2]}}", "min 必须小于"),
        (METRICS + "ablation: {factors: [{name: a, off: {remove: [Zz]}}]}", "没有这些元件"),
        (METRICS + "mc: {params: [{param: R}]}", "tol"),
        (METRICS + "optimize: {variables: [{param: R, min: 1, max: 2, snap: E7}], objectives: []}", "snap"),
    ],
)
def test_config_errors(mock_project, body, message):
    with pytest.raises(ConfigError, match=message):
        mock_project(body)


@pytest.mark.parametrize("low", ["0", "-1"])
@pytest.mark.parametrize("scale", ["", ", scale: linear"])
def test_snap_requires_positive_range(mock_project, low, scale):
    """AUDIT SL-P1-03：非正范围在读取配置时即被拒绝，寻优中不会出现 log(0)。"""
    body = (
        f"optimize: {{variables: [{{param: R, min: {low}, max: 10, snap: E24{scale}}}],"
        " objectives: [{metric: fc, goal: minimize}]}\n"
    )
    with pytest.raises(ConfigError, match="min > 0"):
        mock_project(METRICS + body)


def test_optimize_use_margin_avoids_marginal_solution(mock_project):
    body = (
        "metrics: [{name: fc, min: 1000, max: 2000, margin: 10%}, {name: loss, component: db}]\n"
        "optimize:\n  variables: [{param: R, min: 100, max: 100k, snap: E96}]\n"
        "  objectives: [{metric: fc, goal: maximize}]\n  init_samples: 10\n  max_evals: 60\n  use_margin: %s\n"
    )
    found = {}
    for flag in ("false", "true"):
        exp, _ = mock_project(body.replace("%s", flag))
        run = optimize.run(exp)["solutions"][-1]["run"]
        found[flag] = next(r for r in exp.records if r.index == run)
    assert found["false"].overall == "marginal" and found["true"].overall == "safe"
    assert 1850 < found["true"].metrics["fc"] <= 1900
