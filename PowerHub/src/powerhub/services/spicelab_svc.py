"""SpiceLab online report center and serialized LTspice job runner."""

from __future__ import annotations

import asyncio
import html
import logging
import re
import subprocess
import tempfile
import threading
import uuid
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import quote

from aiohttp import web

from spicelab.config import ConfigError, load_experiment
from spicelab.experiment import Experiment
from spicelab.modes import RUNNERS
from spicelab.netlist import NetlistError
from spicelab.report import MODE_TITLES, build_payload, write_report
from spicelab.runner import LTspiceExecutor, Runner, find_ltspice

from ..archive import current_report, directories, listed_segment, local_file, local_path, staged_report
from ..config import SpiceLabConfig
from ..http_util import (
    CSP_DATA, CSP_SPICE, READ_METHODS, RequestError, as_dict, as_text, file_response, hide_dirs, load_json_object,
    read_json_body, read_view_file, source_label, view_dirs,
)
from .static_app import serve_hub_page

_ALLOWED_VIEW_FILES = {
    "report.html": "text/html; charset=utf-8",
    "results.csv": "text/csv; charset=utf-8",
    "results.json": "application/json; charset=utf-8",
}
MAX_WAITING_JOBS = 20
MAX_FINISHED_JOBS = 30
_LTSPICE_MISSING = "未检测到 LTspice；请在运行 PowerHub 的电脑上执行 powerhub check 查看原因"


def _refresh_index(root: Path) -> None:
    rows = []
    for experiment in directories(root):
        for mode in directories(experiment):
            try:
                folder = current_report(mode)
            except (ValueError, OSError):
                continue
            if not local_file(folder, "report.html"):
                continue
            data = load_json_object(folder / "results.json")
            meta = as_dict(data.get("meta"))
            records = data.get("records")
            records = [as_dict(r) for r in records] if isinstance(records, list) else []
            name = html.escape(as_text(meta.get("name"), experiment.name))
            link = quote((folder / "report.html").relative_to(root.resolve()).as_posix())
            values = [meta.get("mode_title", mode.name), meta.get("source", "未标注来源"), len(records),
                      sum(r.get("overall") == "error" for r in records), meta.get("generated", "")]
            cells = "".join(f"<td>{html.escape(str(value))}</td>" for value in values)
            rows.append(f'<tr><td><a href="{link}">{name}</a></td>{cells}</tr>')
    css = (files("spicelab") / "assets" / "report.css").read_text(encoding="utf-8")
    page = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>SpiceLab 报告索引</title><style>{css}</style></head><body><main>'
            '<h1>SpiceLab 报告索引</h1><section class="card"><div class="scroll"><table class="index">'
            '<thead><tr><th>实验</th><th>模式</th><th>数据来源</th><th>仿真次数</th><th>无有效结果</th>'
            '<th>生成时间</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div></section></main></body></html>')
    with tempfile.TemporaryDirectory(dir=root, prefix=".phb-") as tmp:
        index = Path(tmp) / "index.html"
        index.write_text(page, encoding="utf-8")
        index.replace(root / "index.html")


class JobCancelled(Exception):
    """PowerHub is stopping, so the remaining simulation points are abandoned."""


class _StopSignal(threading.Event):
    """SpiceLab's Runner clears its stop event after a failure; shutdown or job cancel must survive that."""

    def __init__(self, *events: threading.Event) -> None:
        super().__init__()
        self._events = events

    def is_set(self) -> bool:
        return super().is_set() or any(ev.is_set() for ev in self._events)


class _JobExecutor(LTspiceExecutor):
    def __init__(self, exe: Path, shutdown: threading.Event, cancel: threading.Event) -> None:
        super().__init__(exe)
        self._shutdown = shutdown
        self._cancel = cancel
        self.stop = _StopSignal(shutdown, cancel)

    def _aborted(self) -> bool:
        return self._shutdown.is_set() or self._cancel.is_set()

    def __call__(self, work_dir: Path, filename: str, timeout_s: float) -> int:
        if self._aborted():
            raise JobCancelled
        try:
            return super().__call__(work_dir, filename, timeout_s)
        except subprocess.TimeoutExpired:
            if self._aborted():
                raise JobCancelled from None
            raise


def _run_job_sync(
    exp_id: str,
    exp_yaml: Path,
    mode: str,
    run_out_dir: Path,
    ltspice_hint: str,
    shutdown: threading.Event,
    cancel: threading.Event,
    experiments_dir: Path,
) -> dict[str, Any]:
    if local_path(experiments_dir, exp_id, "experiment.yaml") != exp_yaml:
        raise ConfigError("实验路径已变更，请刷新后重试")
    config, netlist = load_experiment(exp_yaml)
    if not config.netlist.is_relative_to(experiments_dir.resolve()):
        raise ConfigError("实验网表必须位于实验根目录内")
    if mode not in config.modes:
        raise ConfigError(f"{exp_yaml.name} 未配置模式：{mode}")
    executor = _JobExecutor(find_ltspice(ltspice_hint or config.ltspice), shutdown, cancel)
    with staged_report(run_out_dir, exp_id, mode) as out_dir:
        runner = Runner(
            netlist, executor, timeout_s=config.timeout_s, workers=config.workers, threads=config.threads,
            failed_log_dir=out_dir / "failed_logs" if config.keep_failed_logs else None,
        )
        experiment = Experiment(config, runner)
        result = RUNNERS[mode](experiment)
        if shutdown.is_set() or cancel.is_set():
            raise JobCancelled
        write_report(out_dir, build_payload(experiment, mode, result))
        if shutdown.is_set() or cancel.is_set():
            raise JobCancelled
    try:
        _refresh_index(run_out_dir)
    except OSError:
        logging.getLogger(__name__).warning("报告已生成，离线索引更新失败", exc_info=True)
    total = len(experiment.records)
    errors = sum(r.overall == "error" for r in experiment.records)
    return {
        "total": total,
        "errors": errors,
        "source": executor.source,
        "simulator": experiment.version,
    }


class SpiceLabService:
    """Serves SpiceLab reports and runs LTspice experiments strictly serially."""

    def __init__(self, config: SpiceLabConfig) -> None:
        self.config = config
        self.enabled = config.enabled
        self.output_dirs = view_dirs(config.output_dirs, config.run_out_dir)
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._jobs: list[dict[str, Any]] = []
        self._worker: asyncio.Task[None] | None = None
        self._shutdown = threading.Event()

    async def start(self) -> None:
        if not self.enabled or not self.config.allow_run or self._worker is not None:
            return
        self._shutdown.clear()
        self._worker = asyncio.create_task(self._worker_loop(), name="powerhub-spicelab-runner")

    def _trim_history(self) -> None:
        active = ("running", "queued")
        finished = [job for job in self._jobs if job["status"] not in active]
        for job in finished[:-MAX_FINISHED_JOBS]:
            self._jobs.remove(job)

    async def stop(self) -> None:
        worker = self._worker
        if worker is None:
            return
        self._shutdown.set()
        while not self._queue.empty():
            job = self._queue.get_nowait()
            job["status"] = "cancelled"
            job["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            self._queue.task_done()
        # Cancelling to_thread would orphan the executor and allow the next start to overlap it.
        if not any(job["status"] == "running" for job in self._jobs):
            worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self._trim_history()
        self._worker = None

    def _ltspice_name(self) -> str:
        """Program name, or an empty string when LTspice is not available."""
        try:
            return find_ltspice(self.config.ltspice or None).name
        except FileNotFoundError:
            return ""

    def _discover_experiments(self) -> dict[str, tuple[Path, dict[str, Any]]]:
        result: dict[str, tuple[Path, dict[str, Any]]] = {}
        root = self.config.experiments_dir
        if not root.is_dir():
            return result
        for entry in directories(root):
            yaml_path = local_path(entry, "experiment.yaml")
            if not yaml_path or not yaml_path.is_file():
                continue
            try:
                cfg, netlist = load_experiment(yaml_path)
                if not cfg.netlist.is_relative_to(root.resolve()):
                    raise ConfigError("实验网表必须位于实验根目录内")
                result[entry.name] = (
                    yaml_path,
                    {
                        "id": entry.name,
                        "name": cfg.name,
                        "modes": list(cfg.modes),
                        "mode_labels": {m: MODE_TITLES.get(m, m) for m in cfg.modes},
                        "netlist": cfg.netlist.name,
                        "analyses": sorted(f".{a}" for a in netlist.analyses),
                        "parallel_safe": bool(netlist.parallel_safe),
                        "warnings": list(netlist.warnings),
                    },
                )
            except (ConfigError, NetlistError, OSError) as exc:
                result[entry.name] = (
                    yaml_path,
                    {"id": entry.name, "name": entry.name, "modes": [], "error": hide_dirs(str(exc))},
                )
        return result

    def _discover_reports(self) -> list[dict[str, Any]]:
        reports: list[dict[str, Any]] = []
        for idx, base in enumerate(self.output_dirs):
            for exp_dir in directories(base):
                for mode_dir in directories(exp_dir):
                    try:
                        folder = current_report(mode_dir)
                    except (OSError, ValueError):
                        continue
                    if not local_file(folder, "report.html"):
                        continue
                    exp_enc = quote(exp_dir.name, safe="")
                    mode_enc = quote(mode_dir.name, safe="")
                    raw = load_json_object(folder / "results.json")
                    meta = as_dict(raw.get("meta"))
                    records = raw.get("records")
                    records = [r for r in records if isinstance(r, dict)] if isinstance(records, list) else []
                    reports.append({
                        "experiment": exp_dir.name,
                        "name": as_text(meta.get("name"), exp_dir.name),
                        "mode": mode_dir.name,
                        "mode_title": as_text(meta.get("mode_title"), MODE_TITLES.get(mode_dir.name, mode_dir.name)),
                        "source": as_text(meta.get("source"), "未标注来源"),
                        "simulator": as_text(meta.get("simulator")),
                        "generated": as_text(meta.get("generated")),
                        "total": len(records),
                        "pass_count": sum(r.get("overall") in ("safe", "marginal", "pass") for r in records),
                        "error_count": sum(r.get("overall") == "error" for r in records),
                        "source_index": idx,
                        "source_label": source_label(base, self.config.run_out_dir, idx),
                        "view_url": f"/view/{idx}/{exp_enc}/{mode_enc}/report.html",
                        "csv_url": (f"/view/{idx}/{exp_enc}/{mode_enc}/results.csv"
                                    if local_file(folder, "results.csv") else None),
                        "json_url": (f"/view/{idx}/{exp_enc}/{mode_enc}/results.json"
                                     if local_file(folder, "results.json") else None),
                    })
        reports.sort(key=lambda r: str(r.get("generated", "")), reverse=True)
        return reports

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "ready": False}
        return {
            "enabled": True,
            "ready": True,
            "report_count": len(self._discover_reports()),
            "experiment_count": len(self._discover_experiments()),
            "allow_run": self.config.allow_run,
            "ltspice_available": bool(self._ltspice_name()),
        }

    async def _worker_loop(self) -> None:
        while not self._shutdown.is_set():
            job = await self._queue.get()
            cancel_ev: threading.Event = job["_cancel"]
            if job["status"] == "cancelled" or cancel_ev.is_set():
                job["status"] = "cancelled"
                job.setdefault("finished_at", datetime.now().astimezone().isoformat(timespec="seconds"))
                self._queue.task_done()
                self._trim_history()
                continue
            job["status"] = "running"
            job["started_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            try:
                stats = await asyncio.to_thread(
                    _run_job_sync,
                    job["experiment_id"],
                    Path(job["_yaml_path"]),
                    job["mode"],
                    self.config.run_out_dir,
                    self.config.ltspice,
                    self._shutdown,
                    cancel_ev,
                    self.config.experiments_dir,
                )
                src_idx = self.output_dirs.index(self.config.run_out_dir.resolve())
                exp_enc = quote(job["experiment_id"], safe="")
                mode_enc = quote(job["mode"], safe="")
                failed = stats["total"] > 0 and stats["errors"] == stats["total"]
                job["status"] = "no_result" if failed else "done"
                job["stats"] = stats
                job["report_url"] = f"/view/{src_idx}/{exp_enc}/{mode_enc}/report.html"
            except JobCancelled:
                job["status"] = "cancelled"
            except Exception as exc:
                job["status"] = "error"
                job["error"] = hide_dirs(str(exc)) or type(exc).__name__
            finally:
                job["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
                self._queue.task_done()
                self._trim_history()

    def _public_job(self, job: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    async def handle(self, request: web.Request) -> web.Response:
        path = request.path
        if page := serve_hub_page(request, "spicelab.html"):
            return page
        if request.method in READ_METHODS:
            if path == "/api/reports":
                return web.json_response({"reports": await asyncio.to_thread(self._discover_reports)})
            if path == "/api/experiments":
                experiments = await asyncio.to_thread(self._discover_experiments)
                ltspice = await asyncio.to_thread(self._ltspice_name)
                return web.json_response({
                    "experiments": [info for _, info in experiments.values()],
                    "allow_run": self.config.allow_run,
                    "ltspice_available": bool(ltspice),
                    "ltspice_note": ltspice or _LTSPICE_MISSING,
                })
            if path == "/api/jobs":
                return web.json_response({"jobs": [self._public_job(j) for j in reversed(self._jobs)]})
            if path.startswith("/view/"):
                return await self._handle_view(request, path.removeprefix("/view/"))
        elif request.method == "POST" and path == "/api/check":
            return await self._handle_check(request)
        elif request.method == "POST" and path == "/api/run":
            return await self._handle_run(request)
        elif request.method == "POST" and path == "/api/cancel":
            return await self._handle_cancel(request)
        raise RequestError(404, "未找到")

    async def _find_experiment(self, body: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
        exp_id = str(body.get("experiment_id", ""))  # Folder names may start with a space.
        experiments = await asyncio.to_thread(self._discover_experiments)
        if exp_id not in experiments:
            raise RequestError(404, f"未找到实验：{exp_id[:80]}")
        yaml_path, info = experiments[exp_id]
        if "error" in info:
            raise RequestError(400, info["error"])
        return yaml_path, info

    async def _handle_check(self, request: web.Request) -> web.Response:
        yaml_path, info = await self._find_experiment(await read_json_body(request))
        ltspice = await asyncio.to_thread(self._ltspice_name)
        return web.json_response({
            "valid": True,
            "experiment": info,
            "path": yaml_path.name,
            "ltspice_available": bool(ltspice),
            "ltspice_info": ltspice or _LTSPICE_MISSING,
        })

    async def _handle_run(self, request: web.Request) -> web.Response:
        if not self.config.allow_run:
            raise RequestError(403, "当前配置已禁用在线运行仿真（allow_run: false）")
        body = await read_json_body(request)
        yaml_path, info = await self._find_experiment(body)
        mode = str(body.get("mode", "")).strip()
        if mode not in info["modes"]:
            raise RequestError(400, f"实验 {info['id']} 不支持模式 {mode[:40]}")
        if not await asyncio.to_thread(self._ltspice_name):
            raise RequestError(400, _LTSPICE_MISSING)

        # No await below: checking and queueing must not interleave with another request.
        active = [j for j in self._jobs if j["status"] in ("queued", "running")]
        for job in active:
            if (job["experiment_id"], job["mode"]) == (info["id"], mode):
                return web.json_response({"job": self._public_job(job), "duplicate": True})
        if sum(j["status"] == "queued" for j in active) >= MAX_WAITING_JOBS:
            raise RequestError(429, f"排队任务已达 {MAX_WAITING_JOBS} 个，请等待完成后再提交")
        job = {
            "id": uuid.uuid4().hex[:10],
            "experiment_id": info["id"],
            "name": info["name"],
            "mode": mode,
            "mode_title": MODE_TITLES.get(mode, mode),
            "status": "queued",
            "queued_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "_yaml_path": str(yaml_path),
            "_cancel": threading.Event(),
        }
        if self._shutdown.is_set() or not self._worker or self._worker.done():
            raise RequestError(503, "仿真队列未启动或正在停止")
        self._jobs.append(job)
        self._queue.put_nowait(job)
        return web.json_response({"job": self._public_job(job), "duplicate": False}, status=202)

    async def _handle_cancel(self, request: web.Request) -> web.Response:
        body = await read_json_body(request)
        job_id = str(body.get("job_id", "")).strip()
        job = next((j for j in self._jobs if j["id"] == job_id), None)
        if job is None:
            raise RequestError(404, "未找到对应任务")
        if job["status"] not in ("queued", "running"):
            return web.json_response({"job": self._public_job(job), "cancelled": False})
        job["_cancel"].set()
        if job["status"] == "queued":
            job["status"] = "cancelled"
            job["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        else:
            job["cancelling"] = True
        return web.json_response({"job": self._public_job(job), "cancelled": True})

    async def _handle_view(self, request: web.Request, tail: str) -> web.Response:
        parts = tail.split("/")
        if len(parts) != 4:
            raise RequestError(404, "未找到")
        idx_raw, exp_id, mode, filename = parts
        if not re.fullmatch(r"[0-9]{1,9}", idx_raw) or not all(map(listed_segment, (exp_id, mode))):
            raise RequestError(400, "非法路径")
        mime = _ALLOWED_VIEW_FILES.get(filename)
        if mime is None or int(idx_raw) >= len(self.output_dirs):
            raise RequestError(404, "未找到")
        body = await asyncio.to_thread(read_view_file, self.output_dirs[int(idx_raw)], exp_id, mode, filename)
        return file_response(
            body, mime, CSP_SPICE if filename.endswith(".html") else CSP_DATA,
            back_url=f"{request.scheme}://{request.host}/",
        )
