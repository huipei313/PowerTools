"""网页控制台：同一端口提供静态页面与 /ws 上的 JSON-RPC、实时波形订阅。"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import struct
from http import HTTPStatus
from urllib.parse import unquote, urlsplit

from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

from ..errors import ParamValueError, UnknownNameError
from ..hub import SampleBlock
from .base import ProtocolAdapter, to_float32

MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}

# 魔数、通道数、epoch、采样数、t0、dt，其后为按采样交织的 float32（小端）。
WAVE_HEADER = struct.Struct("<4sHHIdd")
WAVE_MAGIC = b"VPW1"


def encode_wave(block: SampleBlock, columns: list[int]) -> bytes:
    flat = [to_float32(row[c]) for row in block.rows for c in columns]
    head = WAVE_HEADER.pack(WAVE_MAGIC, len(columns), block.epoch & 0xFFFF, len(block.rows), block.t0, block.dt)
    return head + struct.pack(f"<{len(flat)}f", *flat)


def host_allowed(host: str, extra: list[str]) -> bool:
    """只接受 IP、localhost、单段主机名、*.local、*.ts.net，防 DNS 重绑定。"""
    name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
    if name in {h.lower().rstrip(".") for h in extra} or name.endswith((".local", ".ts.net")):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return bool(name) and "." not in name


class Session:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[str | bytes] = asyncio.Queue(maxsize=256)
        self.wave: str | None = None
        self.columns: list[int] | None = None
        self.names: list[str] | None = None

    def push(self, message: str | bytes) -> None:
        # 慢客户端队列满时丢最旧的数据，仿真与其他客户端不受影响。
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(message)


class WebConsole(ProtocolAdapter):
    OPTIONS = {"host": None, "port": 8765, "allowed_hosts": []}

    async def start(self) -> None:
        self.sessions: set[Session] = set()
        self.rpc.register("wave.subscribe", self._subscribe, session=True)
        self.rpc.register("wave.unsubscribe", self._unsubscribe, session=True)
        self._undo = [self.hub.subscribe(self._on_block), self.hub.on_event(self._on_event)]
        self.server = await serve(self._session, self.host, self.opt["port"], process_request=self._http,
                                  max_size=256 * 1024, compression=None)
        self.port = self.server.sockets[0].getsockname()[1]
        self.ticker = asyncio.create_task(self._tick())

    async def stop(self) -> None:
        self.ticker.cancel()
        for undo in self._undo:
            undo()
        self.server.close()
        await self.server.wait_closed()

    def endpoint(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host
        return f"http://{host}:{self.port}/（控制台与 JSON-RPC /ws）"

    # ---- HTTP ----

    def _http(self, connection, request) -> Response | None:
        host = request.headers.get("Host", "")
        if not host_allowed(host, self.opt["allowed_hosts"]):
            return _response(HTTPStatus.FORBIDDEN, "Host 不在允许范围内")
        path = unquote(urlsplit(request.path).path)
        if path == "/ws":
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc.lower() != host.lower():
                return _response(HTTPStatus.FORBIDDEN, "拒绝跨站 WebSocket")
            return None
        root = self.ctx.web_dir.resolve()
        file = (root / (path.lstrip("/") or "index.html")).resolve()
        if not file.is_relative_to(root) or not file.is_file() or file.suffix not in MIME:
            return _response(HTTPStatus.NOT_FOUND, "未找到")
        return _response(HTTPStatus.OK, file.read_bytes(), MIME[file.suffix])

    # ---- WebSocket ----

    async def _session(self, ws) -> None:
        session = Session()
        self.sessions.add(session)
        sender = asyncio.create_task(self._send(ws, session))
        try:
            async for message in ws:
                reply = self.rpc.handle(message, session)
                if reply is not None:
                    await ws.send(reply)
        except ConnectionClosed:
            pass
        finally:
            sender.cancel()
            self.sessions.discard(session)

    @staticmethod
    async def _send(ws, session: Session) -> None:
        try:
            while True:
                await ws.send(await session.queue.get())
        except ConnectionClosed:
            pass

    def _subscribe(self, session: Session, format: str = "json", channels: list | None = None) -> dict:
        if format not in ("json", "binary"):
            raise ParamValueError("format 只能是 json / binary")
        available = [c.signal for c in self.hub.sim.preset.channels]
        if channels is not None and (not channels or not set(map(str, channels)) <= set(available)):
            raise UnknownNameError(f"可订阅通道：{'、'.join(available)}")
        session.names = channels
        self._select(session)
        session.wave = format
        return {"channels": [available[i] for i in session.columns], "epoch": self.hub.epoch}

    def _select(self, session: Session) -> None:
        available = [c.signal for c in self.hub.sim.preset.channels]
        wanted = session.names or available
        # 切换预设后原通道可能不存在，此时退回全部通道。
        if not set(wanted) <= set(available):
            wanted = available
        session.columns = [available.index(n) for n in wanted]

    def _unsubscribe(self, session: Session) -> bool:
        session.wave = None
        return True

    def _on_block(self, block: SampleBlock) -> None:
        targets = [s for s in self.sessions if s.wave]
        if not targets or not self.hub.link_ok(self.name):
            return
        for s in targets:
            if s.wave == "binary":
                s.push(encode_wave(block, s.columns))
            else:
                s.push(_notify("wave", {"epoch": block.epoch, "t0": block.t0, "dt": block.dt,
                                        "rows": [[r[c] for c in s.columns] for r in block.rows]}))

    def _on_event(self, event: dict) -> None:
        if event["kind"] == "preset":
            for s in self.sessions:
                self._select(s)
        for s in self.sessions:
            s.push(_notify("event", event))

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            if self.sessions:
                message = _notify("state", self.hub.state())
                for s in self.sessions:
                    s.push(message)


def _notify(method: str, params: dict) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False,
                      separators=(",", ":"))


def _response(status: HTTPStatus, body: str | bytes, mime: str = "text/plain; charset=utf-8") -> Response:
    data = body.encode("utf-8") if isinstance(body, str) else body
    return Response(status.value, status.phrase, Headers({
        "Content-Type": mime, "Content-Length": str(len(data)), "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff", "Connection": "close",
        "Content-Security-Policy": "default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; "
                                   "style-src 'self'; frame-ancestors 'none'",
    }), data)
