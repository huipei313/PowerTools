"""隔离调度：每次仿真使用独立临时目录，提取结果后立即删除。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

from .logparse import LogResult, Measurement, parse_log
from .netlist import Netlist, decode_text, materialize

DEFAULT_LTSPICE = r"D:\LTspice\LTspice.exe"
LTSPICE_ENV = "SPICELAB_LTSPICE"
_EXE_NAMES = ("LTspice.exe", "XVIIx64.exe", "XVIIx86.exe")
WORK_ROOT_ENV = "SPICELAB_WORK_ROOT"
WORK_PREFIX = "spicelab_"

_SERIAL_LOCK = threading.Lock()


@dataclass(frozen=True)
class Point:
    params: dict[str, float | str] = field(default_factory=dict)
    temperature: float | None = None
    remove: tuple[str, ...] = ()
    tag: str = ""


@dataclass
class RunResult:
    status: str  # ok | sim_error | timeout
    measurements: dict[str, Measurement] = field(default_factory=dict)
    message: str = ""
    duration_s: float = 0.0
    log_text: str = ""
    version: str = ""


def _registry_dirs() -> list[Path]:
    """安装程序登记的 LTspice 安装目录。"""
    if sys.platform != "win32":
        return []
    import winreg

    found = []
    uninstall = r"Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for branch in ("SOFTWARE", r"SOFTWARE\WOW6432Node"):
            try:
                root = winreg.OpenKey(hive, rf"{branch}\{uninstall}")
            except OSError:
                continue
            with root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as entry:
                            if "ltspice" in str(winreg.QueryValueEx(entry, "DisplayName")[0]).lower():
                                found.append(Path(winreg.QueryValueEx(entry, "InstallLocation")[0]))
                    except OSError:
                        continue
    return found


def _standard_dirs() -> list[Path]:
    places = [
        ("LOCALAPPDATA", r"Programs\ADI\LTspice"),
        ("ProgramFiles", r"ADI\LTspice"),
        ("ProgramFiles", r"LTC\LTspiceXVII"),
        ("ProgramFiles(x86)", r"LTC\LTspiceXVII"),
    ]
    return [Path(os.environ[var]) / tail for var, tail in places if os.environ.get(var)]


def find_ltspice(explicit: str | None = None) -> Path:
    """显式路径（参数或环境变量）必须有效，不会悄悄换用别的版本；未指定时才自动探测。"""
    if explicit := explicit or os.environ.get(LTSPICE_ENV):
        path = Path(explicit)
        if path.is_dir():
            path = next((path / n for n in _EXE_NAMES if (path / n).is_file()), path / _EXE_NAMES[0])
        if not path.is_file():
            raise FileNotFoundError(f"找不到指定的 LTspice: {path}")
        return path
    if Path(DEFAULT_LTSPICE).is_file():
        return Path(DEFAULT_LTSPICE)
    for name in _EXE_NAMES:
        if found := shutil.which(name):
            return Path(found)
    for directory in (*_registry_dirs(), *_standard_dirs()):
        for name in _EXE_NAMES:
            if directory.is_absolute() and (directory / name).is_file():
                return directory / name
    raise FileNotFoundError(
        f"未找到 LTspice（已查找 {DEFAULT_LTSPICE}、PATH、注册表和常见安装目录），"
        f"请用 --ltspice、配置项 ltspice 或环境变量 {LTSPICE_ENV} 指定"
    )


class LTspiceExecutor:
    """在 cwd 中执行 `LTspice.exe -b <file>`；超时抛出 subprocess.TimeoutExpired。"""

    source = "仿真结果"

    def __init__(self, exe: str | Path):
        self.exe = Path(exe)
        if not self.exe.is_file():
            raise FileNotFoundError(f"找不到 LTspice: {self.exe}（用 --ltspice 或配置项 ltspice 指定）")
        self.stop = threading.Event()

    def __call__(self, work_dir: Path, filename: str, timeout_s: float) -> int:
        process = subprocess.Popen(
            [str(self.exe), "-b", filename],
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.monotonic() + timeout_s
        try:
            # Windows 上一次长 wait 会挡住 Ctrl+C，因此分成短时间片轮询。
            while True:
                try:
                    return process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    if self.stop.is_set() or time.monotonic() >= deadline:
                        raise
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def _remove_tree(path: Path) -> None:
    # 进程刚退出时 Windows 可能仍短暂占用 .raw/.db，重试数次再放弃。
    for attempt in range(10):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.1 * (attempt + 1))
    raise OSError(f"临时目录无法清理: {path}")


class Runner:
    def __init__(
        self,
        netlist: Netlist,
        executor: Callable[[Path, str, float], int],
        *,
        timeout_s: float = 60.0,
        workers: int = 4,
        threads: int = 1,  # LTspice 多线程求解会让同一瞬态网表的结果逐次波动；0 表示不干预
        work_root: Path | None = None,
        failed_log_dir: Path | None = None,
    ):
        self.netlist = netlist
        self.executor = executor
        self.timeout_s = timeout_s
        self.workers = max(1, workers) if netlist.parallel_safe else 1
        self.threads = threads
        self.work_root = Path(work_root or os.environ.get(WORK_ROOT_ENV) or tempfile.gettempdir())
        self.failed_log_dir = failed_log_dir
        self.source_dir = netlist.path.parent if netlist.path else Path.cwd()
        self._kinds = {k: m.returns_position for k, m in netlist.measures.items()}

    def run(self, points: Sequence[Point], on_done: Callable[[], None] = lambda: None) -> list[RunResult]:
        def task(point: Point) -> RunResult:
            if self.netlist.parallel_safe:
                result = self._run_one(point)
            else:
                with _SERIAL_LOCK:
                    result = self._run_one(point)
            on_done()
            return result

        if self.workers == 1 or len(points) <= 1:
            return [task(point) for point in points]
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = [pool.submit(task, point) for point in points]
            stop = getattr(self.executor, "stop", None)
            try:
                pending = set(futures)
                while pending:
                    done, pending = wait(pending, timeout=0.2)
                    for future in done:
                        future.result()
            except BaseException:
                if stop is not None:
                    stop.set()
                pool.shutdown(cancel_futures=True)
                if stop is not None:
                    stop.clear()
                raise
            return [future.result() for future in futures]

    def _run_one(self, point: Point) -> RunResult:
        text = self.netlist.render(point.params, point.temperature, point.remove, self.threads)
        self.work_root.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=self.work_root))
        started = time.perf_counter()
        try:
            materialize(text, self.source_dir, work_dir, "run.cir")
            try:
                code = self.executor(work_dir, "run.cir", self.timeout_s)
                timed_out = False
            except subprocess.TimeoutExpired:
                code, timed_out = -1, True
            log_path = work_dir / "run.log"
            log_text = decode_text(log_path.read_bytes()) if log_path.is_file() else ""
        finally:
            _remove_tree(work_dir)
        duration = time.perf_counter() - started
        parsed = parse_log(log_text, self._kinds)
        if timed_out:
            return RunResult(
                "timeout", {}, f"超过 {self.timeout_s:g} s 未完成，已终止", duration, log_text, parsed.version
            )
        return self._classify(parsed, code, duration, log_text)

    @staticmethod
    def _classify(parsed: LogResult, code: int, duration: float, log_text: str) -> RunResult:
        if not log_text:
            status, message = "sim_error", f"LTspice 未生成日志（退出码 {code}）"
        elif code != 0 or parsed.fatal or (parsed.errors and not parsed.measurements):
            # 致命错误前的部分数据也可能算出 .meas，不能因此当作有效结果。
            status = "sim_error"
            message = "; ".join(parsed.errors[-3:]) or f"LTspice 退出码 {code}"
        else:
            status, message = "ok", "; ".join(parsed.errors[:3])
        measurements = parsed.measurements if status == "ok" else {}
        return RunResult(status, measurements, message, duration, log_text, parsed.version)

    def save_failed_log(self, index: int, result: RunResult) -> Path | None:
        if self.failed_log_dir is None or not result.log_text:
            return None
        self.failed_log_dir.mkdir(parents=True, exist_ok=True)
        path = self.failed_log_dir / f"run_{index:04d}.log"
        path.write_text(result.log_text, encoding="utf-8")
        return path
