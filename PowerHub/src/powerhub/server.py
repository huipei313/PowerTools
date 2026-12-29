"""Main aiohttp gateway server orchestrating all seven PowerTools web apps."""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

import aiohttp
from aiohttp import web

from .config import HubConfig, PowerHubError
from .http_util import CSP_PAGE, RequestError, check_same_origin, json_error, too_large
from .portal import PortalService
from .router import HostRouter, effective_scheme, parse_host_header
from .services.benchlog_svc import BenchLogService
from .services.bomguard_svc import BOMGuardService
from .services.radarflow_svc import RadarFlowService
from .services.spicelab_svc import SpiceLabService
from .services.static_app import StaticAppService
from .services.virtualplant_svc import VirtualPlantService

log = logging.getLogger(__name__)

SHUTDOWN_TIMEOUT = 5.0


class PowerHubServer:
    """Single-port, subdomain-routed gateway running all 7 PowerTools services."""

    def __init__(self, config: HubConfig) -> None:
        self.config = config
        self.router = HostRouter(config)
        self.loopplay = StaticAppService(
            "loopplay", "LoopPlay", config.loopplay.web_dir, enabled=config.loopplay.enabled
        )
        self.debuger = StaticAppService(
            "debuger", "DebugER", config.debuger.web_dir, enabled=config.debuger.enabled
        )
        self.bomguard = BOMGuardService(config.bomguard)
        self.benchlog = BenchLogService(config.benchlog, config.allowed_hosts_for("benchlog"))
        self.virtualplant = VirtualPlantService(
            config.virtualplant, config.allowed_hosts_for("virtualplant")
        )
        self.radarflow = RadarFlowService(config.radarflow)
        self.spicelab = SpiceLabService(config.spicelab)
        self.portal = PortalService(config, self.router, self.collect_statuses)

        self._client: aiohttp.ClientSession | None = None
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.bound_port: int | None = None

        self.app = web.Application(client_max_size=config.max_body_bytes)
        self.app.router.add_route("*", "/{tail:.*}", self._dispatch)
        self.app.on_startup.append(self._on_startup)
        self.app.on_shutdown.append(self._on_shutdown)
        self.app.on_cleanup.append(self._on_cleanup)

    async def collect_statuses(self) -> dict[str, dict[str, Any]]:
        """Collect every status off the event loop (it also drives the simulation), isolating failures."""

        async def collect(key: str) -> dict[str, Any]:
            service = getattr(self, key)
            try:
                if key == "virtualplant":  # in-memory state owned by the event loop
                    return service.status()
                return await asyncio.to_thread(service.status)
            except Exception:
                log.exception("%s 状态读取失败", key)
                return {"enabled": True, "ready": False, "error": "状态读取失败，详见终端日志"}

        keys = ("loopplay", "debuger", "bomguard", "benchlog", "virtualplant", "radarflow", "spicelab")
        return dict(zip(keys, await asyncio.gather(*map(collect, keys))))

    async def _on_startup(self, _app: web.Application) -> None:
        # One session serves every visitor, so it must not remember cookies.
        self._client = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        self.benchlog.start()
        await self.virtualplant.start()
        await self.spicelab.start()

    async def _on_shutdown(self, _app: web.Application) -> None:
        await asyncio.gather(self.virtualplant.close_clients(), self.spicelab.stop())

    async def _on_cleanup(self, _app: web.Application) -> None:
        try:
            await self.virtualplant.stop()
        finally:
            self.benchlog.stop()
            if self._client is not None:
                await self._client.close()
                self._client = None

    async def start(self) -> int:
        host, port = self.config.server.host, self.config.server.port
        self._runner = web.AppRunner(self.app, access_log=None, shutdown_timeout=SHUTDOWN_TIMEOUT, auto_decompress=False)
        try:
            await self._runner.setup()
            self._site = web.TCPSite(self._runner, host, port)
            await self._site.start()
        except BaseException as exc:
            await self.stop()
            if isinstance(exc, OSError):
                raise PowerHubError(f"无法监听 {host}:{port}（端口被占用或地址不可用）：{exc.strerror or exc}") from exc
            raise
        sockets = self._site._server.sockets if self._site._server else ()
        if sockets:
            self.bound_port = int(sockets[0].getsockname()[1])
        else:
            self.bound_port = self.config.server.port
        return self.bound_port

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
            self.bound_port = None

    async def _dispatch(self, request: web.Request) -> web.StreamResponse:
        try:
            hosts = request.headers.getall("Host", ())
            if len(hosts) != 1 or not parse_host_header(hosts[0])[0] or request.host != hosts[0]:
                raise RequestError(400, "Host 请求头无效")
            if not request.raw_path.startswith("/") or request.raw_path.startswith("//"):
                raise RequestError(400, "请求路径无效")
            if request.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise RequestError(415, "不支持压缩请求体")
            forwarded = request.headers.getall("X-Forwarded-Proto", ())
            trusted = request.remote in ("127.0.0.1", "::1") and len(forwarded) == 1
            scheme = effective_scheme(request.scheme, forwarded[0] if trusted else None, self.config.server.public_scheme)
            if scheme != request.scheme:
                request = request.clone(scheme=scheme)
            check_same_origin(request, scheme)
            return await self._route(request)
        except RequestError as exc:
            return json_error(exc.status, exc.message)
        except web.HTTPRequestEntityTooLarge:
            return json_error(413, too_large(request.client_max_size).message)
        except web.HTTPException:
            raise
        except ConnectionError:
            if request.transport is not None and not request.transport.is_closing():
                raise
            log.info("客户端已断开：%s %s", request.method, request.path)
            return json_error(400, "连接已断开")
        except Exception:
            log.exception("处理请求时出错：%s %s", request.method, request.path)
            return json_error(500, "服务器内部错误，详见终端日志")

    async def _route(self, request: web.Request) -> web.StreamResponse:
        service_key = self.router.resolve(request.host)
        if service_key is None:
            return self._unknown_subdomain(request)
        if service_key == "portal":
            return await self.portal.handle(request)
        if service_key == "loopplay":
            if not self.loopplay.enabled:
                return web.json_response({"error": "LoopPlay 已在配置中禁用"}, status=503)
            return await self.loopplay.handle(request)
        if service_key == "debuger":
            if not self.debuger.enabled:
                return web.json_response({"error": "DebugER 已在配置中禁用"}, status=503)
            return await self.debuger.handle(request)
        if service_key == "bomguard":
            if not self.bomguard.enabled:
                return web.json_response({"error": "BOMGuard 已在配置中禁用"}, status=503)
            return await self.bomguard.handle(request)
        if service_key == "benchlog":
            if not self.benchlog.config.enabled:
                return web.json_response({"error": "BenchLog 已在配置中禁用"}, status=503)
            assert self._client is not None
            return await self.benchlog.handle(request, self._client)
        if service_key == "virtualplant":
            if not self.virtualplant.config.enabled:
                return web.json_response({"error": "VirtualPlant 已在配置中禁用"}, status=503)
            assert self._client is not None
            return await self.virtualplant.handle(request, self._client)
        if service_key == "radarflow":
            if not self.radarflow.enabled:
                return web.json_response({"error": "RadarFlow 已在配置中禁用"}, status=503)
            return await self.radarflow.handle(request)
        if service_key == "spicelab":
            if not self.spicelab.enabled:
                return web.json_response({"error": "SpiceLab 已在配置中禁用"}, status=503)
            return await self.spicelab.handle(request)
        return self._unknown_subdomain(request)

    def _unknown_subdomain(self, request: web.Request) -> web.Response:
        scheme = request.scheme
        valid = self.router.valid_subdomains_for_host(request.host, scheme=scheme)
        if "application/json" in request.headers.get("Accept", ""):
            return web.json_response(
                {"error": f"未知子域名：{request.host}", "valid_routes": valid},
                status=404,
            )
        rows = "".join(
            f'<li><a href="{html.escape(item["url"])}">{html.escape(item["service"])}</a>'
            f' <span>({html.escape(item["aliases"])})</span></li>'
            for item in valid
        )
        page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>未知子域名 · PowerHub</title>
<style>body{{font-family:system-ui,-apple-system,sans-serif;max-width:680px;margin:3rem auto;padding:0 1.2rem;line-height:1.6}}
li{{margin:.4rem 0}}span{{color:#666;font-size:.9rem}}</style></head>
<body><h1>未知子域名：{html.escape(request.host)}</h1>
<p>当前 PowerHub 支持以下子域名入口：</p><ul>{rows}</ul></body></html>"""
        resp = web.Response(text=page, content_type="text/html", charset="utf-8", status=404)
        resp.headers["Content-Security-Policy"] = CSP_PAGE
        return resp
