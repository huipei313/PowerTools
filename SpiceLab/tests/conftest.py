from __future__ import annotations

import math
import os
import shutil
from pathlib import Path

import pytest

from spicelab.runner import DEFAULT_LTSPICE, WORK_ROOT_ENV

ROOT = Path(__file__).resolve().parents[1]
LOCAL_TMP = ROOT / ".tmp"


def pytest_configure(config):
    # 测试产物留在项目内已忽略的 .tmp，不写入系统临时目录。
    LOCAL_TMP.mkdir(exist_ok=True)
    if config.option.basetemp is None:
        config.option.basetemp = str(LOCAL_TMP / "pytest")


@pytest.fixture(autouse=True)
def work_root(tmp_path, monkeypatch):
    root = tmp_path / "work"
    monkeypatch.setenv(WORK_ROOT_ENV, str(root))
    return root


@pytest.fixture(scope="session")
def ltspice_exe():
    exe = os.environ.get("SPICELAB_LTSPICE", DEFAULT_LTSPICE)
    if not Path(exe).is_file():
        pytest.skip(f"未安装 LTspice: {exe}")
    return exe


@pytest.fixture
def examples(tmp_path):
    """示例副本，附带源目录快照检查：运行后不得多出或改动任何文件。"""
    target = tmp_path / "examples"
    shutil.copytree(ROOT / "examples", target)

    def snapshot():
        return {p.relative_to(target): p.read_bytes() for p in target.rglob("*") if p.is_file()}

    before = snapshot()
    yield target
    assert snapshot() == before


RC_NETLIST = """* mock rc
.param R=1k C=100n
.param Rpar=10
V1 in 0 AC 1
R1 in out {R}
C1 out 0 {C}
Rx out 0 1Meg
.ac dec 10 10 100k
.meas AC fc WHEN mag(V(out))=0.7071 FALL=1
.meas AC loss FIND V(out) AT 10
.end
"""


class MockExecutor:
    """按解析公式生成 LTspice 风格的日志和大文件，用于不依赖仿真器的逻辑测试。"""

    source = "MOCK 演示"

    def __init__(self, behavior=None):
        self.behavior = behavior
        self.netlists: list[str] = []
        self.dirs: list[Path] = []

    def __call__(self, work_dir: Path, filename: str, timeout_s: float) -> int:
        from spicelab.netlist import Netlist

        text = (work_dir / filename).read_text(encoding="cp1252")
        self.netlists.append(text)
        self.dirs.append(work_dir)
        for name in ("run.raw", "run.op.raw", "run.db"):
            (work_dir / name).write_bytes(b"0" * 4096)
        if self.behavior and (code := self.behavior(work_dir, text)) is not None:
            return code
        netlist = Netlist(text)
        r, c, par = (netlist.nominal(k) for k in ("R", "C", "Rpar"))
        fc = 1 / (2 * math.pi * (r + par) * c)
        log = (
            "LTspice 24.0.12 for Windows\nCircuit: * mock rc\n\n"
            f"fc: mag(v(out))=0.7071 AT {fc:.8g}\n"
            f"loss: v(out)=({-par / 100:.8g}dB,-5\xb0) at 10\n"
        )
        (work_dir / "run.log").write_bytes(log.encode("cp1252"))
        return 0


@pytest.fixture
def mock_project(tmp_path):
    """写入 RC 网表与 YAML，返回 (构造 Experiment 的函数, MockExecutor)。"""
    from spicelab.config import load_experiment
    from spicelab.experiment import Experiment
    from spicelab.runner import Runner

    project = tmp_path / "project"
    project.mkdir()
    (project / "rc.cir").write_text(RC_NETLIST, encoding="utf-8")

    def build(yaml_text: str, behavior=None, **runner_options):
        path = project / "experiment.yaml"
        path.write_text("name: mock\nnetlist: rc.cir\n" + yaml_text, encoding="utf-8")
        config, netlist = load_experiment(path)
        executor = MockExecutor(behavior)
        runner = Runner(netlist, executor, workers=config.workers, **runner_options)
        return Experiment(config, runner, quiet=True), executor

    return build
