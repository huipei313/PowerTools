"""用无头 Edge 以 file:// 打开报告，确认脚本真正执行；含全部仿真失败的极端数据。"""

import os
import re
import subprocess
from pathlib import Path

import pytest

from spicelab.modes import RUNNERS
from spicelab.report import build_payload, write_report

EDGE = next(
    (
        path
        for root in ("ProgramFiles(x86)", "ProgramFiles")
        if (path := Path(os.environ.get(root, "")) / "Microsoft/Edge/Application/msedge.exe").is_file()
    ),
    None,
)
pytestmark = pytest.mark.skipif(EDGE is None, reason="未安装 Edge")

METRICS = "metrics: [{name: fc, unit: Hz, min: 1000, max: 2000}, {name: loss, component: db}]\n"
SECTIONS = {
    "grid": "grid: {x: {param: R, values: [500, 1k, 2k]}, y: {param: C, values: [100n, 200n]}}\n",
    "grid1d": "grid: {x: {param: R, values: [500, 1k, 2k]}}\n",
    "mc": "mc: {samples: 8, params: [{param: R, tol: 5%}], temperature: {min: 0, max: 50}}\n",
    "ablation": "ablation: {factors: [{name: a, off: {params: {Rpar: 1}}}, {name: b, off: {remove: [Rx]}}]}\n",
    "optimize": "optimize:\n  variables: [{param: R, min: 100, max: 10k, snap: E24}]\n"
    "  objectives: [{metric: fc, goal: target, target: 1500}]\n  init_samples: 4\n  max_evals: 6\n",
}


def fail(work_dir, _):
    (work_dir / "run.log").write_text("Fatal Error: diverged\n")
    return 1


@pytest.mark.parametrize("broken", [False, True], ids=["ok", "all-failed"])
@pytest.mark.parametrize("name", list(SECTIONS))
def test_report_renders(mock_project, tmp_path, name, broken):
    mode = name.removesuffix("1d")
    exp, executor = mock_project(METRICS + SECTIONS[name], behavior=fail if broken else None)
    report = write_report(tmp_path / "out", build_payload(exp, mode, RUNNERS[mode](exp)))
    dom = subprocess.run(
        [str(EDGE), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp_path / 'edge'}",
         "--virtual-time-budget=3000", "--dump-dom", report.as_uri()],
        capture_output=True, timeout=60,
    ).stdout.decode("utf-8")  # fmt: skip
    body = dom.split('id="data"')[0]
    assert "<h1>mock</h1>" in body and "MOCK 演示" in body and "全部仿真记录" in body
    assert 'class="tiles"' in body  # 图表区在最后绘制，存在即说明脚本没有中途报错
    assert body.count("<svg") == (0 if broken else 1)
    assert ("没有有效数据" in body) == broken
    if mode == "mc":
        bad = [r for r in exp.records if r.tag == "corner" and r.statuses["fc"] in ("fail", "error")]
        assert f"4 个角，{len(bad)} 个越限或无效" in body
        assert broken or re.search(r"<b>[\d.]+ k?Hz ~ [\d.]+ k?Hz</b>", body)  # 两端都带单位
    if broken and mode == "optimize":
        assert len(executor.netlists) == 5  # 初始值 + 4 个全局采样，全部失败后不再精修
