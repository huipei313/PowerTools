import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from spicelab import runner as runner_module
from spicelab.netlist import Netlist
from spicelab.runner import LTspiceExecutor, Point, Runner, find_ltspice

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


@pytest.mark.parametrize(
    ("log", "code", "status"),
    [
        # 致命错误前已有部分测量值，也不能算成功
        ("m: v(a)=1 at 1\nFatal Error: Analysis:  Time step too small\n", 0, "sim_error"),
        ("m: v(a)=1 at 1\n", 1, "sim_error"),
        ('Error: undefined symbol in: "[x]"\n', 0, "sim_error"),
        # 已进入测量阶段：由测量结果说明问题，而不是报仿真失败
        ("Circuit: * singular matrix demo\nMeasurement \"m\" FAIL'ed\n", 0, "ok"),
        ("Error: undefined symbol in: \"[x]\"\nMeasurement \"m\" FAIL'ed\n", 0, "ok"),
        ('Error: undefined symbol in: "[x]"\nm: v(a)=1 at 1\n', 0, "ok"),
    ],
)
def test_classification(log, code, status):
    def action(work_dir):
        (work_dir / "run.log").write_text(log)
        return code

    result = Runner(Netlist(TRAN), Probe(action)).run([Point()])[0]
    assert result.status == status
    assert status == "ok" or not result.measurements


@pytest.fixture
def no_ltspice(tmp_path, monkeypatch):
    monkeypatch.delenv(runner_module.LTSPICE_ENV, raising=False)
    monkeypatch.setattr(runner_module, "DEFAULT_LTSPICE", str(tmp_path / "none.exe"))
    monkeypatch.setattr(runner_module, "_registry_dirs", list)
    monkeypatch.setattr(runner_module, "_standard_dirs", list)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))


def fake_exe(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_find_ltspice_order(no_ltspice, tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError, match="--ltspice"):
        find_ltspice()
    standard = fake_exe(tmp_path / "std" / "XVIIx64.exe")
    monkeypatch.setattr(runner_module, "_standard_dirs", lambda: [standard.parent])
    assert find_ltspice() == standard
    registered = fake_exe(tmp_path / "reg" / "LTspice.exe")
    monkeypatch.setattr(runner_module, "_registry_dirs", lambda: [Path(""), tmp_path / "gone", registered.parent])
    assert find_ltspice() == registered
    if sys.platform == "win32":
        assert find_ltspice() != (on_path := fake_exe(tmp_path / "bin" / "LTspice.exe"))
        assert find_ltspice() == on_path
    default = fake_exe(tmp_path / "none.exe")
    assert find_ltspice() == default
    from_env = fake_exe(tmp_path / "env" / "LTspice.exe")
    monkeypatch.setenv(runner_module.LTSPICE_ENV, str(from_env))
    assert find_ltspice() == from_env
    assert find_ltspice(str(standard)) == standard
    assert find_ltspice(str(standard.parent)) == standard  # 也接受安装目录


def test_explicit_path_never_falls_back(tmp_path):
    with pytest.raises(FileNotFoundError, match="指定的"):
        find_ltspice(str(tmp_path / "typo.exe"))


@pytest.mark.ltspice
def test_registry_detection_on_this_machine(ltspice_exe, monkeypatch):
    if not runner_module._registry_dirs():
        pytest.skip("LTspice 未在注册表登记")
    monkeypatch.delenv(runner_module.LTSPICE_ENV, raising=False)
    monkeypatch.setattr(runner_module, "DEFAULT_LTSPICE", "Z:/none.exe")
    assert find_ltspice().is_file()
