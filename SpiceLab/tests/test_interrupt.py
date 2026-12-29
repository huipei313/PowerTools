"""向独立控制台中的 CLI 发送真正的 CTRL_C_EVENT，检查响应速度、进程终止与目录清理。"""

import os
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 控制台信号测试")

SEND = """
import ctypes, sys
k = ctypes.windll.kernel32
k.FreeConsole()
assert k.AttachConsole(int(sys.argv[1]))
k.SetConsoleCtrlHandler(None, True)
assert k.GenerateConsoleCtrlEvent(0, 0)
"""
# 测试进程可能继承了“忽略 Ctrl+C”标志，先恢复默认处理。
RUN = """
import ctypes
ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
from spicelab.cli import main
raise SystemExit(main())
"""
# 同时是合法网表和合法 Python：以 python.exe 充当仿真器时会写下 PID 并一直挂起。
HANG = '''import os, time; open(os.environ["PID_DIR"] + "/" + str(os.getpid()), "w").close(); time.sleep(120); """
.param R=1
%s
.meas m FIND V(a) AT 1
.end
* """
'''
YAML = "netlist: n.cir\nworkers: 3\ntimeout_s: 90\nmetrics: [{name: m}]\ngrid: {x: {param: R, start: 1k, stop: 9k, num: 9}}\n"


def alive(pid: int) -> bool:
    listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True)
    return f'"{pid}"'.encode() in listing.stdout


def wait_for(condition, timeout=30):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "等待仿真启动超时"
        time.sleep(0.1)


def interrupt(tmp_path, exe, ready):
    (tmp_path / "e.yaml").write_text(YAML, encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-c", RUN, "run", "e.yaml", "--ltspice", exe],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "PID_DIR": str(tmp_path / "pids")}, creationflags=subprocess.CREATE_NO_WINDOW,
    )  # fmt: skip
    try:
        wait_for(ready)
        started = time.perf_counter()
        subprocess.run(
            [sys.executable, "-c", SEND, str(process.pid)], check=True, creationflags=subprocess.CREATE_NO_WINDOW
        )
        output = process.communicate(timeout=30)[0].decode("utf-8")
        elapsed = time.perf_counter() - started
    finally:
        process.kill()
    assert process.returncode == 130 and "已中断" in output and "Traceback" not in output
    assert elapsed < 8
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("analysis", "running"), [(".tran 1m", 1), (".ac dec 1 1 10", 3)])
def test_ctrl_c_kills_simulators(tmp_path, work_root, analysis, running):
    pids = tmp_path / "pids"
    pids.mkdir()
    (tmp_path / "n.cir").write_text(HANG % analysis, encoding="utf-8")
    interrupt(tmp_path, sys.executable, lambda: len(list(pids.iterdir())) >= running)
    started = [int(p.name) for p in pids.iterdir()]
    assert len(started) == running  # 中断后不再启动排队中的仿真
    assert not any(alive(pid) for pid in started)
    assert list(work_root.iterdir()) == []


@pytest.mark.ltspice
def test_ctrl_c_with_real_ltspice(tmp_path, work_root, ltspice_exe):
    (tmp_path / "n.cir").write_text(
        "* slow\n.param R=1k\nV1 in 0 SIN(0 1 1k)\nR1 in out {R}\nC1 out 0 100n\n"
        ".tran 0 1000 0 1u\n.meas TRAN m MAX V(out)\n.end\n"
    )
    interrupt(tmp_path, ltspice_exe, lambda: work_root.exists() and any(work_root.glob("*/run.raw")))
    assert list(work_root.iterdir()) == []
