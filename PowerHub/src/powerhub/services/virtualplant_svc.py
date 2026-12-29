"""VirtualPlant managed async web & WebSocket service wrapper."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp
from aiohttp import web

from virtualplant.app import App
from virtualplant.cli import _disable_power_throttling
from virtualplant.records import RecordStore

from ..config import VirtualPlantConfig
from ..http_util import hide_dirs
from ..proxy import proxy_http, proxy_ws

log = logging.getLogger(__name__)


def build_app(config: VirtualPlantConfig) -> App:
    """Load the configured protocols and preset without opening any port."""
    app = App(
        config.server_config if config.enable_extra_protocols else config.web_only_config,
        preset=config.preset,
        host="127.0.0.1",
        preset_dir=config.presets_dir,
        web_dir=config.web_dir,
    )
    if not any(adapter.name == "web" for adapter in app.adapters):
        app.hub.sim.close()
        raise ValueError("VirtualPlant 配置缺少 web 适配器")
    return app


class VirtualPlantService:
    """Embeds VirtualPlant's App on 127.0.0.1:0 (web + recorder by default) and proxies HTTP + /ws."""

    def __init__(self, config: VirtualPlantConfig, allowed_hosts: list[str]) -> None:
        self.config = config
        self.allowed_hosts = list(allowed_hosts)
        self._app: App | None = None
        self._port: int | None = None
        self._error: str | None = None
        self._sockets: set[web.WebSocketResponse] = set()

    @property
    def upstream_http(self) -> str | None:
        return f"http://127.0.0.1:{self._port}" if self._port is not None else None

    @property
    def upstream_ws(self) -> str | None:
        return f"ws://127.0.0.1:{self._port}/ws" if self._port is not None else None

    async def start(self) -> None:
        if not self.config.enabled:
            return
        try:
            _disable_power_throttling()
            self.config.records_dir.mkdir(parents=True, exist_ok=True)
            app = build_app(self.config)
            web_adapter = app.adapter("web")
            web_adapter.host = "127.0.0.1"
            web_adapter.opt["port"] = 0
            web_adapter.opt["allowed_hosts"] = list(self.allowed_hosts)
            # Ensure records_dir from powerhub.yaml is honored even when overridden or in tests.
            try:
                rec_adapter = app.adapter("recorder")
            except StopIteration:
                rec_adapter = None
            if rec_adapter is not None:
                rec_adapter.store = RecordStore(self.config.records_dir)

            await app.start()
            self._app = app
            self._port = int(web_adapter.port)
            self._error = None
        except Exception as exc:
            self._app = None
            self._port = None
            log.warning("VirtualPlant 启动失败：%s", exc)
            self._error = hide_dirs(str(exc)) or type(exc).__name__

    async def close_clients(self) -> None:
        """Proxied sockets run until closed, and aiohttp waits for them before it cleans up."""
        await asyncio.gather(
            *(ws.close(code=1001, message="PowerHub 正在停止".encode()) for ws in list(self._sockets)),
            return_exceptions=True,
        )

    async def stop(self) -> None:
        app = self._app
        self._app = None
        self._port = None
        if app is not None:
            await app.stop()

    def status(self) -> dict[str, Any]:
        if not self.config.enabled:
            return {"enabled": False, "ready": False}
        if self._app is None or self._port is None:
            return {"enabled": True, "ready": False, "error": self._error or "未启动"}
        state = self._app.hub.state()
        try:
            sessions = len(self._app.adapter("web").sessions)
        except StopIteration:
            sessions = 0
        return {
            "enabled": True,
            "ready": True,
            "preset": self._app.hub.sim.preset.name,
            "preset_title": self._app.hub.sim.preset.title,
            "running": bool(state.get("output", False)),
            "clients": sessions,
            "source_note": "虚拟仿真，非硬件实测",
        }

    async def handle(self, request: web.Request, client: aiohttp.ClientSession) -> web.StreamResponse:
        if not self.upstream_http or not self.upstream_ws:
            return web.json_response(
                {"error": f"VirtualPlant 服务未就绪：{self._error or '未启动'}"},
                status=503,
            )
        is_ws = (
            request.path == "/ws"
            and request.headers.get("Upgrade", "").lower() == "websocket"
        )
        if is_ws:
            return await proxy_ws(request, self.upstream_ws, client, self._sockets)
        return await proxy_http(request, self.upstream_http, client)
