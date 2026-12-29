import json
import re

import make_mock_inputs
import pytest
import run_demo

from benchlog.cli import main
from benchlog.plan import load_plan
from benchlog.records import load_records, save_record
from benchlog.report import SCRIPT_HASH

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


def test_shipped_sample_is_current_and_labelled():
    sample, readme = DEMO / "sample", DEMO.parents[1] / "README.md"
    records, problems = load_records(load_plan(DEMO / "test_plan.yaml"), sample)
    submitted = json.loads((DEMO / "mock_inputs" / "submissions.json").read_text(encoding="utf-8"))["records"]
    assert problems == [] and {r["source_type"] for r in records} == {"mock_demo"}
    assert sorted(r["condition"]["id"] for r in records) == sorted(s["condition"] for s in submitted)
    texts = [p for p in (sample / "report").rglob("*") if p.suffix in (".md", ".html", ".svg")]
    assert len(texts) > 10 and all("MOCK DEMO" in p.read_text(encoding="utf-8") for p in texts)
    assert SCRIPT_HASH in (sample / "report" / "report.html").read_text(encoding="utf-8")
    for page in (readme, sample / "report" / "report.md"):
        links = re.findall(r"\]\(([^)#]+)\)", page.read_text(encoding="utf-8"))
        assert links and [link for link in links if "://" not in link and not (page.parent / link).exists()] == []


def test_demo_theory_csv_matches_its_formula():
    lines = (DEMO / "baseline" / "theory.csv").read_text(encoding="utf-8").splitlines()
    keys = [re.sub(r" \[.*", "", cell) for cell in lines[0].split(",")]
    for line in lines[1:]:
        row = dict(zip(keys, map(float, line.split(","))))
        expected = make_mock_inputs.theory(row["Vin_set"], row["Io_set"])
        assert {k: row[k] for k in expected} == pytest.approx(expected, rel=1e-5)


def test_demo_plan_rejects_real_data():
    assert load_plan(DEMO / "test_plan.yaml").source_types == ("mock_demo",)


def test_cli_rejects_repeated_field(plan_dir, workspace, capsys):
    assert main(["add", str(plan_dir / "test_plan.yaml"), "--workspace", str(workspace), "--condition", "hot",
                 "--source-type", "measured", "--set", "ref=1", "--set", "ref=2"]) == 1
    assert "重复" in capsys.readouterr().err and not workspace.exists()


def test_cli_file_problems_are_messages_not_tracebacks(plan_dir, workspace, capsys):
    plan, common = str(plan_dir / "test_plan.yaml"), ["--workspace", str(workspace)]
    main(["add", plan, *common, "--condition", "hot", "--source-type", "measured", "--set", "ref=1"])
    (plan_dir / "taken").write_text("x", encoding="utf-8")
    assert main(["report", plan, *common, "--out", str(plan_dir / "taken")]) == 1
    assert main(["serve", plan, *common, "--port", "99999"]) == 1
    batch = plan_dir / "batch.json"
    item = {"condition": "hot", "source_type": "measured", "readings": {"ref": 1}}
    batch.write_text(json.dumps({"records": [item, {**item, "images": [{"path": "calc.csv", "kind": [5]}]}]}))
    assert main(["import", plan, str(batch), *common]) == 1
    errors = capsys.readouterr().err
    assert errors.count("错误：") == 3 and "第 2 条" in errors


def test_cli_prompt_file_is_utf8_and_not_overwritten(plan_dir, workspace, capsys):
    plan, common = str(plan_dir / "test_plan.yaml"), ["--workspace", str(workspace)]
    main(["add", plan, *common, "--condition", "hot", "--source-type", "measured", "--set", "ref=1", "--notes", "50 µV²"])
    out = plan_dir / "prompt.md"
    assert main(["prompt", plan, *common, "--out", str(out)]) == 0
    assert "50 µV²" in out.read_text(encoding="utf-8")
    assert main(["prompt", plan, *common, "--out", str(out)]) == 1
    assert "未覆盖" in capsys.readouterr().err


def test_import_failing_midway_leaves_nothing(plan_dir, workspace, png, capsys, monkeypatch):
    (plan_dir / "a.png").write_bytes(png)
    item = {"condition": "hot", "source_type": "measured", "readings": {"ref": 85}, "images": [{"path": "a.png"}]}
    batch = plan_dir / "batch.json"
    batch.write_text(json.dumps({"records": [item] * 3}), encoding="utf-8")
    command = ["import", str(plan_dir / "test_plan.yaml"), str(batch), "--workspace", str(workspace)]
    main(command)
    before = sorted(p.name for p in (workspace / "archive").iterdir())
    calls = []

    def disk_full(*args):
        calls.append(1)
        if len(calls) == 3:
            raise OSError(28, "No space left on device")
        return save_record(*args)

    monkeypatch.setattr("benchlog.cli.save_record", disk_full)
    capsys.readouterr()
    assert main(command) == 1
    output = capsys.readouterr()
    assert "全部撤销" in output.err and "已归档" not in output.out
    assert sorted(p.name for p in (workspace / "archive").iterdir()) == before
