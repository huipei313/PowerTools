import json
import re

import make_mock_inputs
import pytest
import run_demo

from benchlog.cli import main
from benchlog.plan import load_plan

DEMO = run_demo.HERE


def test_cli_add_list_report_prompt(plan_dir, workspace, png, capsys):
    plan = str(plan_dir / "test_plan.yaml")
    (plan_dir / "wave=1.png").write_bytes(png)
    common = [plan, "--workspace", str(workspace)]
    assert main(["validate", *common]) == 0
    assert main(["add", *common, "--condition", "hot", "--source-type", "measured", "--set", "ref=85", "--set",
                 "raw=85.2", "--image", f"scope={plan_dir / 'wave=1.png'}", "--date", "2026-03-05"]) == 0
    assert "2026-03-05_temp-probe_hot_001" in capsys.readouterr().out
    assert main(["list", *common]) == 0
    assert "共 1 条" in capsys.readouterr().out
    assert main(["report", *common, "--out", str(plan_dir / "r")]) == 0
    assert (plan_dir / "r" / "report.html").is_file()
    capsys.readouterr()
    assert main(["prompt", *common, "--record", "2026-03-05_temp-probe_hot_001"]) == 0
    assert "无法辨认" in capsys.readouterr().out


def test_cli_requires_source_type(plan_dir, workspace):
    with pytest.raises(SystemExit):
        main(["add", str(plan_dir / "test_plan.yaml"), "--condition", "hot", "--set", "ref=1"])


def test_cli_import_is_all_or_nothing(plan_dir, workspace, capsys):
    good = {"condition": "hot", "source_type": "measured", "readings": {"ref": 85}}
    path = plan_dir / "batch.json"
    path.write_text(json.dumps({"records": [good, {**good, "condition": "x"}]}), encoding="utf-8")
    command = ["import", str(plan_dir / "test_plan.yaml"), str(path), "--workspace", str(workspace)]
    assert main(command) == 1
    assert "第 2 条" in capsys.readouterr().err and not workspace.exists()
    path.write_text(json.dumps({"records": [good, good]}), encoding="utf-8")
    assert main(command) == 0
    assert len(list((workspace / "archive").glob("*.json"))) == 2


def test_cli_reports_errors_cleanly(tmp_path, capsys):
    assert main(["validate", str(tmp_path / "missing.yaml")]) == 1
    assert "错误" in capsys.readouterr().err


def test_demo_end_to_end(tmp_path):
    baselines = {p: p.read_bytes() for p in (DEMO / "baseline").iterdir()}
    result = run_demo.run(tmp_path)
    assert len(result["records"]) == 7
    assert {r["source_type"] for r in result["records"]} == {"mock_demo"}
    assert result["records"][-1]["record_id"] == "2026-01-15_demo-buck_vin24-io3p0_002"
    folder = result["report_dir"]
    for name in ("report.md", "report.html", "ai_prompt.md"):
        assert "MOCK DEMO" in (folder / name).read_text(encoding="utf-8")
    charts = list((folder / "charts").iterdir())
    assert {"mock_demo_efficiency_deviation.svg", "mock_demo_Vpp_values.svg"} <= {p.name for p in charts}
    assert all("MOCK DEMO" in p.read_text(encoding="utf-8") for p in charts)
    assert baselines == {p: p.read_bytes() for p in (DEMO / "baseline").iterdir()}


def test_demo_theory_csv_matches_its_formula():
    lines = (DEMO / "baseline" / "theory.csv").read_text(encoding="utf-8").splitlines()
    keys = [re.sub(r" \[.*", "", cell) for cell in lines[0].split(",")]
    for line in lines[1:]:
        row = dict(zip(keys, map(float, line.split(","))))
        expected = make_mock_inputs.theory(row["Vin_set"], row["Io_set"])
        assert {k: row[k] for k in expected} == pytest.approx(expected, rel=1e-5)


def test_demo_plan_rejects_real_data():
    assert load_plan(DEMO / "test_plan.yaml").source_types == ("mock_demo",)
