import csv
import json
import re

import pytest

from spicelab import cli, report
from spicelab.modes import RUNNERS
from spicelab.report import build_payload, write_report

FULL = """
metrics: [{name: fc, label: "</script><b>x", unit: Hz, min: 1000, max: 2000}, {name: loss, component: db}]
grid: {x: {param: R, values: [1k, 2k]}}
mc: {samples: 5, params: [{param: R, tol: 5%}]}
ablation: {factors: [{name: "{{JS}}", off: {params: {Rpar: 1}}}]}
optimize:
  variables: [{param: R, min: 100, max: 10k, snap: E24}]
  objectives: [{metric: fc, goal: target, target: 1500}]
  init_samples: 4
  max_evals: 5
"""


@pytest.mark.parametrize("mode", list(RUNNERS))
def test_report_is_offline_safe_and_labelled(mock_project, tmp_path, mode):
    exp, _ = mock_project(FULL)
    payload = build_payload(exp, mode, RUNNERS[mode](exp))
    page = write_report(tmp_path / "out", payload).read_text(encoding="utf-8")
    assert not re.search(r"(?:src|href)\s*=\s*[\"']|@import|url\(", page.split('id="data"')[0])
    external = set(re.findall(r"https?://[^\"'\s)]+", page))
    assert external <= {"http://www.w3.org/2000/svg"}  # 仅 SVG 命名空间，不产生网络请求
    embedded = re.search(r'id="data">(.*?)</script>', page, re.S).group(1)
    assert json.loads(embedded) == json.loads(json.dumps(payload))
    assert payload["meta"]["source"] == "MOCK 演示" and "MOCK 演示</title>" in page
    with (tmp_path / "out" / "results.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(exp.records) and {r["data_source"] for r in rows} == {"MOCK 演示"}


def test_locked_csv_does_not_lose_results(mock_project, tmp_path, monkeypatch, capsys):
    exp, _ = mock_project(FULL)
    payload = build_payload(exp, "grid", RUNNERS["grid"](exp))
    original = report._write_csv

    def locked(path, data):
        if path.name == "results.csv":
            raise PermissionError(path)
        original(path, data)

    monkeypatch.setattr(report, "_write_csv", locked)
    assert write_report(tmp_path / "out", payload).is_file()
    assert len(list((tmp_path / "out").glob("results_*.csv"))) == 1
    assert "被占用" in capsys.readouterr().err


def test_output_name_avoids_collisions(tmp_path):
    names = [cli._output_name(tmp_path / "proj" / f) for f in ("experiment.yaml", "a.yaml", "b.yaml")]
    assert names == ["proj", "proj_a", "proj_b"]


def test_cli_rejects_non_utf8_config(tmp_path, capsys):
    path = tmp_path / "gbk.yaml"
    path.write_bytes("name: 中文\n".encode("gbk"))
    assert cli.main(["check", str(path)]) == 2
    assert "UTF-8" in capsys.readouterr().err


def test_cli_errors(tmp_path, capsys):
    assert cli.main(["check", str(tmp_path / "none.yaml")]) == 2
    assert "找不到配置文件" in capsys.readouterr().err


def test_cli_check_examples(examples, capsys):
    for name, schedule in (("filter_ac", "受控并发"), ("buck_tran", "串行")):
        assert cli.main(["check", str(examples / name / "experiment.yaml")]) == 0
        assert schedule in capsys.readouterr().out


def test_cli_rejects_unconfigured_mode(examples):
    assert cli.main(["run", str(examples / "buck_tran" / "experiment.yaml"), "--mode", "mc"]) == 2


def test_csv_neutralizes_formulas(mock_project, tmp_path):
    """AUDIT SL-P1-04"""
    exp, _ = mock_project(FULL)
    payload = build_payload(exp, "grid", RUNNERS["grid"](exp))
    record = payload["records"][0]
    record |= {"tag": "+1+1", "message": "=cmd|' /C calc'!A0"}
    record["params"] = {"R": "@A1", "C": -5.0}
    record["metrics"] = {"fc": -3.5, "loss": None}
    write_report(tmp_path / "out", payload)
    with (tmp_path / "out" / "results.csv").open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert (row["tag"], row["message"], row["R"]) == ("'+1+1", "'=cmd|' /C calc'!A0", "'@A1")
    assert (row["C"], row["fc"], row["loss"]) == ("-5.0", "-3.5", "")


def test_index_lists_reports_and_ignores_foreign_files(mock_project, tmp_path):
    exp, _ = mock_project(FULL)
    payload = build_payload(exp, "grid", RUNNERS["grid"](exp))
    payload["meta"]["name"] = "<b>滤波</b>"
    write_report(tmp_path / "a b" / "grid", payload)
    for name, text in (("x", "not json"), ("y", "[]"), ("z", "{}")):
        (tmp_path / name / "grid").mkdir(parents=True)
        (tmp_path / name / "grid" / "results.json").write_text(text)
    page = report.write_index(tmp_path).read_text(encoding="utf-8")
    assert page.count("<a ") == 1 and 'href="a%20b/grid/report.html"' in page
    assert "&lt;b&gt;滤波" in page and "MOCK 演示" in page and "http" not in page
