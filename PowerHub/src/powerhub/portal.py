"""Unified Portal page and /api/status aggregator."""

from __future__ import annotations

from typing import Any

from aiohttp import web

from .config import HubConfig
from .http_util import READ_METHODS
from .router import HostRouter, is_ip_address, parse_host_header
from .services.static_app import serve_hub_page

TOOL_CATALOG: tuple[dict[str, str], ...] = (
    {
        "key": "loopplay",
        "title": "LoopPlay",
        "subtitle": "电力电子环路与波形交互游乐场",
        "description": "Bode 图、零极点、负载阶跃响应、调参闯关与听觉实验室，浏览器端实时计算。",
        "badge": "计算模型 / 仿真",
    },
    {
        "key": "debuger",
        "title": "DebugER",
        "subtitle": "通用硬件 Debug 病例引擎",
        "description": "虚拟示波器与故障排查破案训练台，内置教学模拟病例。",
        "badge": "教学模拟 / 合成数据",
    },
    {
        "key": "bomguard",
        "title": "BOMGuard",
        "subtitle": "原理图 & BOM 在线防呆体检",
        "description": "上传 .epro2 / CSV / TSV / XLSX 执行 R1–R3 检查或 V1/V2 改版对比，保留历史报告。",
        "badge": "静态解析 / 理论降额",
    },
    {
        "key": "benchlog",
        "title": "BenchLog",
        "subtitle": "实验台测试记录与报告",
        "description": "手机拍照录入读数、自动计算派生量与基准偏差，一键生成交互报告。",
        "badge": "实验记录服务",
    },
    {
        "key": "virtualplant",
        "title": "VirtualPlant",
        "subtitle": "在线虚拟示波器与数字靶机",
        "description": "实时 WebSocket 波形流、参数调节、故障注入与调参存档对比。",
        "badge": "虚拟仿真",
    },
    {
        "key": "radarflow",
        "title": "RadarFlow",
        "subtitle": "情报核验看板与每日雷达",
        "description": "集中浏览多主题核验看板，也可上传主题 YAML 与采集 JSON 在线渲染。",
        "badge": "多源核验看板",
    },
    {
        "key": "spicelab",
        "title": "SpiceLab",
        "subtitle": "LTspice 报告中心与串行排队",
        "description": "在线查看扫参、蒙特卡洛、消融与寻优报告；本机有 LTspice 时支持串行排队运行。",
        "badge": "LTspice 仿真",
    },
)


class PortalService:
    """Renders the unified hub homepage with live status and subdomain launch links."""

    def __init__(self, config: HubConfig, router: HostRouter, status_provider) -> None:
        self.config = config
        self.router = router
        self._status_provider = status_provider

    async def _build_status(self, request: web.Request) -> dict[str, Any]:
        scheme = request.scheme
        host_header = request.host or f"{self.config.server.base_domain}:{self.config.server.port}"
        hostname, _ = parse_host_header(host_header)
        base, _, used_fallback = self.router.link_base(host_header)
        raw_statuses = await self._status_provider()

        tools = []
        for meta in TOOL_CATALOG:
            key = meta["key"]
            st = raw_statuses.get(key, {"enabled": False, "ready": False})
            labels = self.config.subdomains.get(key, ())
            tools.append({
                **meta,
                "url": self.router.service_url(key, scheme=scheme, request_host=host_header),
                "aliases": [f"{lbl}.{base}" if lbl else base for lbl in labels],
                "status": st,
            })

        remote_hint = bool(is_ip_address(hostname) or hostname.endswith(".ts.net") or used_fallback)
        return {
            "host": host_header,
            "scheme": scheme,
            "base_domain": base,
            "remote_hint": remote_hint,
            "tools": tools,
        }

    async def handle(self, request: web.Request) -> web.Response:
        if page := serve_hub_page(request, "portal.html"):
            return page
        if request.method in READ_METHODS and request.path == "/api/status":
            return web.json_response(await self._build_status(request))
        return web.json_response({"error": "未找到"}, status=404)
