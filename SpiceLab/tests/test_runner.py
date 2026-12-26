import subprocess
import sys
import threading
import time

import pytest

from spicelab.netlist import Netlist
from spicelab.runner import LTspiceExecutor, Point, Runner

AC = "t\n.param R=1\n.ac dec 1 1 10\n.meas AC m FIND V(a) AT 1\n"
TRAN = "t\n.param R=1\n.tran 1m\n.meas TRAN m FIND V(a) AT 1\n"


def leftovers(root):
    return list(root.iterdir()) if root.exists() else []


class Probe:
    source = "MOCK 演示"

    def __init__(self, action=None):
        self.action, self.active, self.peak, self.lock = action, 0, 0, threading.Lock()

    def __call__(self, work_dir, filename, timeout_s):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            (work_dir / "run.raw").write_bytes(b"0" * 1000)
            (work_dir / "run.op.raw").write_bytes(b"0")
            (work_dir / "run.db").write_bytes(b"0")
            time.sleep(0.03)
            if self.action:
                return self.action(work_dir)
            (work_dir / "run.log").write_text("m: v(a)=1 at 1\n")
            return 0
        finally:
            with self.lock:
                self.active -= 1


def test_tran_is_serial_even_across_runners(work_root):
    probe = Probe()
    runners = [Runner(Netlist(TRAN), probe, workers=8) for _ in range(2)]
    threads = [threading.Thread(target=r.run, args=([Point({"R": float(i)}) for i in range(5)],)) for r in runners]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert probe.peak == 1
    assert leftovers(work_root) == []


def test_ac_is_bounded_concurrent_and_ordered(work_root):
    probe = Probe()
    runner = Runner(Netlist(AC), probe, workers=3)
    results = runner.run([Point({"R": float(i)}) for i in range(12)])
    assert 1 < probe.peak <= 3
    assert [r.status for r in results] == ["ok"] * 12
    assert leftovers(work_root) == []


def test_timeout_and_errors_are_reported_and_cleaned(work_root, tmp_path):
    def timeout(_):
        raise subprocess.TimeoutExpired("ltspice", 1)

    def fatal(work_dir):
        (work_dir / "run.log").write_bytes("Fatal Error: no model".encode("utf-16-le"))
        return 1

    for action, status, text in (
        (timeout, "timeout", "已终止"),
        (fatal, "sim_error", "no model"),
        (lambda _: 0, "sim_error", "未生成日志"),
    ):
        runner = Runner(Netlist(TRAN), Probe(action), failed_log_dir=tmp_path / "logs")
        result = runner.run([Point()])[0]
        assert result.status == status and text in result.message
        assert leftovers(work_root) == []
    assert runner.save_failed_log(1, result) is None  # 没有日志内容时不写空文件


def test_cleanup_when_executor_crashes(work_root):
    def crash(_):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        Runner(Netlist(AC), Probe(crash), workers=2).run([Point({"R": 1.0}), Point({"R": 2.0})])
    assert leftovers(work_root) == []


def test_executor_kills_hung_process(tmp_path):
    # 用 Python 充当挂死的仿真器：`python -b hang.py`。
    (tmp_path / "hang.py").write_text("import time; time.sleep(60)")
    started = time.perf_counter()
    with pytest.raises(subprocess.TimeoutExpired):
        LTspiceExecutor(sys.executable)(tmp_path, "hang.py", 1.0)
    assert time.perf_counter() - started < 15


def test_missing_executable():
    with pytest.raises(FileNotFoundError):
        LTspiceExecutor("Z:/none/LTspice.exe")


def test_default_work_root_is_system_temp(monkeypatch, tmp_path):
    monkeypatch.delenv("SPICELAB_WORK_ROOT")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "systemp"))
    seen = []

    def action(work_dir):
        seen.append(work_dir.parent)
        return 0

    Runner(Netlist(TRAN), Probe(action)).run([Point()])
    assert seen == [tmp_path / "systemp"] and leftovers(seen[0]) == []
