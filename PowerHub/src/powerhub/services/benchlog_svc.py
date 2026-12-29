"""BenchLog managed subprocess-free threaded HTTP service wrapper."""

from __future__ import annotations

import logging
import threading
from typing import Any

import aiohttp
from aiohttp import web

from benchlog.plan import Plan, load_plan
from benchlog.records import load_records
from benchlog.server import MAX_BODY, BenchServer

from ..config import BenchLogConfig
from ..http_util import hide_dirs
from ..proxy import proxy_http

log = logging.getLogger(__name__)


class BenchLogService:
    """Hosts BenchLog's native BenchServer on 127.0.0.1:0 and proxies requests preserving Host/Origin."""

    def __init__(self, config: BenchLogConfig, allowed_hosts: list[str]) -> None:
        self.config = config
        self.allowed_hosts = list(allowed_hosts)
        self._plan: Plan | None = None
        self._server: BenchServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._error: str | None = None

    @property
    def upstream_url(self) -> str | None:
        return f"http://127.0.0.1:{self._port}" if self._port is not None else None

    def start(self) -> None:
        if not self.config.enabled:
            return
        try:
            self.config.workspace.mkdir(parents=True, exist_ok=True)
            plan = load_plan(self.config.plan)
            server = BenchServer(
                ("127.0.0.1", 0),
                plan,
                self.config.workspace,
                access_code=None,
                allowed_hosts=self.allowed_hosts,
                quiet=True,
            )
            port = int(server.server_address[1])
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.2},
                name="powerhub-benchlog",
                daemon=True,
            )
            thread.start()
            self._plan = plan
            self._server = server
            self._thread = thread
            self._port = port
            self._error = None
        except Exception as exc:
            log.warning("BenchLog 启动失败：%s", exc)
            self._error = hide_dirs(str(exc))

    def stop(self) -> None:
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        self._port = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=3)

    def status(self) -> dict[str, Any]:
        if not self.config.enabled:
            return {"enabled": False, "ready": False}
        if self._server is None or self._plan is None:
            return {"enabled": True, "ready": False, "error": self._error or "未启动"}
        try:
            records, problems = load_records(self._plan, self.config.workspace, verify_images=False)
        except Exception as exc:
            log.warning("BenchLog 记录读取失败：%s", exc)
            return {"enabled": True, "ready": False, "error": f"记录读取失败：{hide_dirs(str(exc))}"}
        return {
            "enabled": True,
            "ready": True,
            "project_name": self._plan.project_name,
            "project_id": self._plan.project_id,
            "mock_demo": bool(self._plan.mock_demo),
            "record_count": len(records),
            "problem_count": len(problems),
        }

    async def handle(self, request: web.Request, client: aiohttp.ClientSession) -> web.StreamResponse:
        if not self.upstream_url:
            return web.json_response(
                {"error": f"BenchLog 服务未就绪：{self._error or '未启动'}"},
                status=503,
            )
        return await proxy_http(request, self.upstream_url, client, body_limit=MAX_BODY)
