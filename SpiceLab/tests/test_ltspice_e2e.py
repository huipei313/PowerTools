"""调用本机 LTspice 的端到端测试；与理论值对照，并检查临时目录与源目录未被污染。"""

import json
import math

import pytest

from spicelab import cli

pytestmark = pytest.mark.ltspice

RC = """* rc
.param R=1k C=100n
V1 in 0 AC 1 SIN(0 1 1k)
R1 in out {R}
C1 out 0 {C}
Rx out 0 1G
%s
.end
"""
AC = """.ac dec 100 10 100k
.meas AC fc WHEN mag(V(out))=0.70710678 FALL=1
.meas AC g FIND V(out) AT 1k
.meas AC gdb FIND db(V(out)) AT 1k"""
MODES = """
grid: {x: {param: R, values: [500, 1k]}, y: {param: C, values: [100n, 200n]}}
mc: {samples: 4, params: [{param: R, tol: 5%}], temperature: {min: 0, max: 50}}
ablation: {factors: [{name: load, off: {remove: [Rx]}}, {name: c, off: {params: {C: 50n}}}]}
optimize:
  variables: [{param: R, min: 100, max: 10k, snap: E96}]
  objectives: [{metric: fc, goal: target, target: 1k}]
  init_samples: 4
  max_evals: 12
"""


def run(tmp_path, ltspice_exe, netlist, body, *options):
    project = tmp_path / "proj"
    project.mkdir(exist_ok=True)
    (project / "n.cir").write_text(netlist, encoding="utf-8")
    config = project / "experiment.yaml"
    config.write_text("name: e2e\nnetlist: n.cir\n" + body, encoding="utf-8")
    code = cli.main(["run", str(config), "--out", str(tmp_path / "out"), "--ltspice", ltspice_exe, *options])
    assert sorted(p.name for p in project.iterdir()) == ["experiment.yaml", "n.cir"]
    results = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "out").rglob("results.json")}
    return code, results


def test_all_four_modes_match_theory(tmp_path, ltspice_exe, work_root):
    body = "metrics: [{name: fc, min: 100, max: 1Meg}, {name: g, component: deg}, {name: gdb}]\n" + MODES
    code, results = run(tmp_path, ltspice_exe, RC % AC, body)
    assert code == 0 and set(results) == {"grid", "mc", "ablation", "optimize"}
    assert list(work_root.iterdir()) == []
    assert not [p for p in (tmp_path / "out").rglob("*") if p.suffix in (".raw", ".db", ".log")]
    for r in results["grid"]["records"]:
        fc = 1 / (2 * math.pi * r["params"]["R"] * r["params"]["C"])
        assert r["metrics"]["fc"] == pytest.approx(fc, rel=2e-3)
        assert r["metrics"]["g"] == pytest.approx(-math.degrees(math.atan(1000 / fc)), abs=0.1)
        assert r["metrics"]["gdb"] == pytest.approx(-10 * math.log10(1 + (1000 / fc) ** 2), abs=0.01)
    assert results["grid"]["meta"]["source"] == "仿真结果"
    assert results["grid"]["meta"]["simulator"].startswith("LTspice")
    final = results["optimize"]["result"]["solutions"][-1]
    record = next(r for r in results["optimize"]["records"] if r["index"] == final["run"])
    assert record["metrics"]["fc"] == pytest.approx(1000, rel=0.012)


def test_tran_failure_and_timeout(tmp_path, ltspice_exe, work_root):
    tran = ".tran 2m\n.meas TRAN fc MAX V(out)\n.meas TRAN never WHEN V(out)=5"
    body = "metrics: [{name: fc}, {name: never}]\ngrid: {x: {param: R, values: [1k, 2k]}}\n"
    code, results = run(tmp_path, ltspice_exe, RC % tran, body)
    assert code == 3
    assert {r["run_status"] for r in results["grid"]["records"]} == {"meas_failed"}
    assert all(r["metrics"]["fc"] is not None and r["metrics"]["never"] is None for r in results["grid"]["records"])
    assert len(list((tmp_path / "out").rglob("run_*.log"))) == 2

    slow = ".tran 0 1000 0 1u\n.meas TRAN fc MAX V(out)"
    body = "metrics: [{name: fc}]\ngrid: {x: {param: R, values: [1k, 2k]}}\n"
    code, results = run(tmp_path, ltspice_exe, RC % slow, body, "--timeout", "2")
    assert code == 3 and {r["run_status"] for r in results["grid"]["records"]} == {"timeout"}
    assert list(work_root.iterdir()) == []


def test_fatal_error_is_reported(tmp_path, ltspice_exe):
    broken = "R9 out 0 {undefined_symbol}\n" + AC
    body = "metrics: [{name: fc}]\ngrid: {x: {param: R, values: [1k, 2k]}}\n"
    code, results = run(tmp_path, ltspice_exe, RC % broken, body)
    record = results["grid"]["records"][0]
    assert code == 3 and record["run_status"] == "sim_error" and "undefined_symbol" in record["message"]
