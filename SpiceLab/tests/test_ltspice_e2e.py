"""调用本机 LTspice 的端到端测试；与理论值对照，并检查临时目录与源目录未被污染。"""

import json
import math
import subprocess
import tempfile
from pathlib import Path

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


def test_default_temp_root_is_used_and_left_clean(tmp_path, ltspice_exe, monkeypatch):
    monkeypatch.delenv("SPICELAB_WORK_ROOT")
    created, original = [], tempfile.mkdtemp

    def record(*args, **kwargs):
        created.append(Path(original(*args, **kwargs)))
        return str(created[-1])

    monkeypatch.setattr(tempfile, "mkdtemp", record)
    body = "metrics: [{name: fc}]\ngrid: {x: {param: R, values: [1k, 2k]}}\n"
    code, _ = run(tmp_path, ltspice_exe, RC % AC, body)
    assert code == 0 and len(created) == 2
    assert all(d.parent == Path(tempfile.gettempdir()) and not d.exists() for d in created)


def test_non_ascii_work_root_and_nested_models(tmp_path, ltspice_exe):
    models = tmp_path / "proj" / "模型 库"
    models.mkdir(parents=True)
    (models / "外层.lib").write_text('.include "内 层.lib"\n', encoding="utf-8")
    (models / "内 层.lib").write_text(".param C=200n\n", encoding="utf-8")
    netlist = (RC % AC).replace(".param R=1k C=100n", '* 中文 µ\n.param R=1k\n.include "模型 库/外层.lib"')
    (tmp_path / "proj" / "n.cir").write_text(netlist, encoding="utf-8")
    config = tmp_path / "proj" / "experiment.yaml"
    config.write_text("netlist: n.cir\nmetrics: [{name: fc}]\ngrid: {x: {param: R, values: [1k, 2k]}}\n")
    root = tmp_path / "临时 root"
    options = ["--out", str(tmp_path / "out"), "--ltspice", ltspice_exe, "--work-root", str(root)]
    assert cli.main(["run", str(config), *options]) == 0
    records = json.loads((tmp_path / "out/proj/grid/results.json").read_text(encoding="utf-8"))["records"]
    assert records[0]["metrics"]["fc"] == pytest.approx(1 / (2 * math.pi * 1e3 * 200e-9), rel=2e-3)
    assert list(root.iterdir()) == []


def test_failed_logs_do_not_accumulate(tmp_path, ltspice_exe):
    netlist = RC % (AC + "\n.meas AC never WHEN mag(V(out))=5")
    body = "metrics: [{name: never}]\ngrid: {x: {param: R, values: [%s]}}\n"
    run(tmp_path, ltspice_exe, netlist, body % "1k, 2k, 3k")
    run(tmp_path, ltspice_exe, netlist, body % "1k, 2k")
    assert len(list((tmp_path / "out").rglob("run_*.log"))) == 2


def test_transient_is_reproducible(ltspice_exe, examples):
    from spicelab.config import load_experiment
    from spicelab.runner import LTspiceExecutor, Point, Runner

    config, netlist = load_experiment(examples / "buck_tran" / "experiment.yaml")
    runner = Runner(netlist, LTspiceExecutor(ltspice_exe), threads=config.threads)
    results = runner.run([Point({"L": 4.7e-6})] * 3)
    assert results[0].measurements["vripple"].value is not None
    assert results[0].measurements == results[1].measurements == results[2].measurements


SYNTAX = """* singular matrix / fatal error (title text only)
.params A 1k
* comment between continuations
+ B=2k

+ C=3k
.param vth 0.4
.temp 27 127
V1 a 0 PWL(file=ramp.txt)
V2 b 0 0.5
R1 a 0 {A+B+C} tc=0.01
R2 b 0 1k
C1 a 0 1p
* comment
+ Rser=1m
.transient 1m
.measurement TRAN rtot FIND V(a)/I(R1) AT 0.5m
.meas TRAN cross WHEN V(a)=V(b)
.meas TRAN suffix WHEN V(a)=300m
.meas TRAN expr WHEN V(a)=vth/2
.meas TRAN implicit V(a) WHEN V(a)=0.25
.meas TRAN level FIND V(b) WHEN V(a)=V(b)
%s.end
"""


def test_syntax_accepted_by_ltspice_is_understood(tmp_path, ltspice_exe):
    names = ("rtot", "cross", "suffix", "expr", "implicit", "level")
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "ramp.txt").write_text("0 0\n1m 1\n")
    (tmp_path / "proj" / "n.cir").write_text(SYNTAX % "")
    config = tmp_path / "proj" / "experiment.yaml"
    config.write_text(
        "netlist: n.cir\nmetrics: [%s]\n" % ", ".join(f"{{name: {n}}}" for n in names)
        + "ablation: {factors: [{name: b, off: {params: {B: 1k}}}, {name: c1, off: {remove: [C1]}}]}\n"
    )
    assert cli.main(["run", str(config), "--out", str(tmp_path / "out"), "--ltspice", ltspice_exe]) == 0
    records = json.loads((tmp_path / "out/proj/ablation/results.json").read_text(encoding="utf-8"))["records"]
    expected = {"cross": 5e-4, "suffix": 3e-4, "expr": 2e-4, "implicit": 2.5e-4, "level": 0.5}
    for r in records:
        total = 5000 if r["params"] else 6000
        assert r["metrics"] == pytest.approx({"rtot": total, **expected}, rel=1e-3), r


def test_title_text_does_not_turn_failed_measure_into_fatal(tmp_path, ltspice_exe):
    netlist = (SYNTAX % ".meas TRAN never WHEN V(a)=5\n").replace("PWL(file=ramp.txt)", "PWL(0 0 1m 1)")
    body = "metrics: [{name: never}]\ngrid: {x: {param: A, values: [1k, 2k]}}\n"
    _, results = run(tmp_path, ltspice_exe, netlist, body)
    assert {r["run_status"] for r in results["grid"]["records"]} == {"meas_failed"}


def test_schematic_export_with_micro_units(tmp_path, ltspice_exe):
    """中文 Windows 上 LTspice 导出的 .net 会把 u 写成 GBK 的 μ，它自己回读时会当成 0.1 F。"""
    project = tmp_path / "proj"
    project.mkdir()
    (project / "rc.asc").write_text(
        "Version 4\nSHEET 1 880 680\nWIRE 128 96 48 96\nWIRE 288 96 208 96\nWIRE 48 112 48 96\n"
        "WIRE 288 112 288 96\nWIRE 48 208 48 192\nWIRE 288 208 288 176\nFLAG 48 208 0\nFLAG 288 208 0\n"
        "FLAG 288 96 out\nSYMBOL voltage 48 96 R0\nSYMATTR InstName V1\nSYMATTR Value AC 1\n"
        "SYMBOL res 224 80 R90\nSYMATTR InstName R1\nSYMATTR Value {R}\nSYMBOL cap 272 112 R0\n"
        "SYMATTR InstName C1\nSYMATTR Value 0.1u\n"
        "TEXT 48 260 Left 2 !.param R=1k\\n.ac dec 100 10 100k\\n"
        ".meas AC fc WHEN mag(V(out))=0.70710678 FALL=1\n",
        encoding="ascii",
    )
    subprocess.run([ltspice_exe, "-netlist", "rc.asc"], cwd=project, timeout=60, check=True)
    config = project / "experiment.yaml"
    config.write_text("netlist: rc.net\nmetrics: [{name: fc}]\ngrid: {x: {param: R, values: [1k, 2k]}}\n")
    assert cli.main(["run", str(config), "--out", str(tmp_path / "out"), "--ltspice", ltspice_exe]) == 0
    records = json.loads((tmp_path / "out/proj/grid/results.json").read_text(encoding="utf-8"))["records"]
    for r in records:
        assert r["metrics"]["fc"] == pytest.approx(1 / (2 * math.pi * r["params"]["R"] * 1e-7), rel=2e-3)


def test_lib_section_and_temperature_options(tmp_path, ltspice_exe):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "s.lib").write_text(".lib TT\n.param Z=1k\n.endl TT\n.lib FF\n.param Z=2k\n.endl FF\n")
    (project / "n.cir").write_text(
        "* t\n.param A=1k\n.lib 's.lib' FF\n.options temp={25 + 2}\nV1 a 0 1\nR1 a 0 {A+Z} tc=0.01\n"
        ".tran 1m\n.meas TRAN r FIND V(a)/I(R1) AT 0.5m\n.end\n"
    )
    config = project / "experiment.yaml"
    config.write_text(
        "netlist: n.cir\nmetrics: [{name: r}]\n"
        "mc: {samples: 3, params: [{param: A, tol: 1%}], temperature: {min: 0, max: 100}}\n"
    )
    assert cli.main(["run", str(config), "--out", str(tmp_path / "out"), "--ltspice", ltspice_exe]) == 0
    records = json.loads((tmp_path / "out/proj/mc/results.json").read_text(encoding="utf-8"))["records"]
    for r in records:
        expected = (r["params"]["A"] + 2000) * (1 + 0.01 * (r["temperature"] - 27))
        assert r["metrics"]["r"] == pytest.approx(expected, rel=1e-3)
