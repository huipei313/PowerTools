"""隔离调度：每次仿真使用独立临时目录，提取结果后立即删除。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .logparse import LogResult, Measurement, parse_log
from .netlist import Netlist, decode_text, materialize

DEFAULT_LTSPICE = r"D:\LTspice\LTspice.exe"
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


class LTspiceExecutor:
    """在 cwd 中执行 `LTspice.exe -b <file>`；超时抛出 subprocess.TimeoutExpired。"""

    source = "仿真结果"

    def __init__(self, exe: str | Path):
        self.exe = Path(exe)
        if not self.exe.is_file():
            raise FileNotFoundError(f"找不到 LTspice: {self.exe}（用 --ltspice 或配置项 ltspice 指定）")

    def __call__(self, work_dir: Path, filename: str, timeout_s: float) -> int:
        completed = subprocess.run(
            [str(self.exe), "-b", filename],
            cwd=work_dir,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return completed.returncode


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
        work_root: Path | None = None,
        failed_log_dir: Path | None = None,
    ):
        self.netlist = netlist
        self.executor = executor
        self.timeout_s = timeout_s
        self.workers = max(1, workers) if netlist.parallel_safe else 1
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
            try:
                return list(pool.map(task, points))
            except BaseException:
                pool.shutdown(cancel_futures=True)
                raise

    def _run_one(self, point: Point) -> RunResult:
        text = self.netlist.render(point.params, point.temperature, point.remove)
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
        has_values = any(m.value is not None for m in parsed.measurements.values())
        if not log_text:
            status, message = "sim_error", f"LTspice 未生成日志（退出码 {code}）"
        elif code != 0 or (parsed.errors and not has_values):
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
