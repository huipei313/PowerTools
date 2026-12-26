import csv
import json
import re

import pytest

from spicelab import cli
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


def test_cli_errors(tmp_path, capsys):
    assert cli.main(["check", str(tmp_path / "none.yaml")]) == 2
    assert "找不到配置文件" in capsys.readouterr().err


def test_cli_check_examples(examples, capsys):
    for name, schedule in (("filter_ac", "受控并发"), ("buck_tran", "串行")):
        assert cli.main(["check", str(examples / name / "experiment.yaml")]) == 0
        assert schedule in capsys.readouterr().out


def test_cli_rejects_unconfigured_mode(examples):
    assert cli.main(["run", str(examples / "buck_tran" / "experiment.yaml"), "--mode", "mc"]) == 2
