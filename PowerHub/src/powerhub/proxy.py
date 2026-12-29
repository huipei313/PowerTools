"""HTTP and WebSocket reverse-proxy helpers preserving Host and Origin headers."""

from __future__ import annotations

import asyncio
import tempfile
from contextlib import asynccontextmanager, suppress

import aiohttp
from aiohttp import WSMsgType, web
from multidict import CIMultiDict

from .http_util import RequestError, json_error, too_large

_HOP_BY_HOP = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "trailers",
    "proxy-connection",
    "transfer-encoding",
    "upgrade",
})

# aiohttp already answered "Expect: 100-continue"; BenchLog speaks HTTP/1.0 and never would.
_REQUEST_SKIP = _HOP_BY_HOP | frozenset({
    "content-length", "expect", "host", "forwarded", "x-forwarded-host", "x-forwarded-port", "x-forwarded-proto",
})
_RESPONSE_SKIP = _HOP_BY_HOP | frozenset({"content-length"})
_AUTO_HEADERS = ("Accept", "Accept-Encoding", "Content-Type", "User-Agent")

WS_MAX_MSG_SIZE = 4 * 1024 * 1024
WS_HEARTBEAT = 20.0
WS_CLOSE_TIMEOUT = 3.0
# No total limit: a phone may need several minutes to upload photos.
_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=300)


def _forwardable(headers, skip: frozenset[str]) -> CIMultiDict[str]:
    named = {token.strip().lower() for value in headers.getall("Connection", ()) for token in value.split(",")}
    return CIMultiDict((k, v) for k, v in headers.items() if k.lower() not in skip and k.lower() not in named)


@asynccontextmanager
async def _request_body(request: web.Request, headers: CIMultiDict[str], limit: int):
    length = request.content_length
    if length is not None and length > limit:
        raise too_large(limit)
    if length is None and request.can_read_body:
        # BenchLog needs a length even when the browser uses chunked encoding.
        with tempfile.TemporaryFile() as data:
            size = 0
            async for chunk in request.content.iter_chunked(65536):
                size += len(chunk)
                if size > limit:
                    raise too_large(limit)
                await asyncio.to_thread(data.write, chunk)
            data.seek(0)
            headers["Content-Length"] = str(size)

            async def chunks():
                while chunk := await asyncio.to_thread(data.read, 65536):
                    yield chunk

            yield chunks() if size else None
        return
    if length or request.method not in ("GET", "HEAD", "OPTIONS"):
        headers["Content-Length"] = str(length or 0)
    yield request.content if length else None


async def proxy_http(
    request: web.Request,
    upstream_base: str,
    client: aiohttp.ClientSession,
    *,
    body_limit: int | None = None,
) -> web.StreamResponse:
    headers = _forwardable(request.headers, _REQUEST_SKIP)
    headers["Host"] = request.host
    headers["X-Forwarded-Proto"] = request.scheme
    limit = min(request.client_max_size, body_limit or request.client_max_size)
    # BenchLog and VirtualPlant implement only GET, so HEAD reads the page and drops the body.
    head = request.method == "HEAD"
    resp: web.StreamResponse | None = None
    try:
        async with _request_body(request, headers, limit) as data, client.request(
            "GET" if head else request.method,
            f"{upstream_base.rstrip('/')}{request.raw_path}",
            headers=headers,
            data=data,
            allow_redirects=False,
            auto_decompress=False,
            skip_auto_headers=_AUTO_HEADERS,
            timeout=_HTTP_TIMEOUT,
        ) as upstream:
            resp = web.StreamResponse(
                status=upstream.status,
                reason=upstream.reason,
                headers=_forwardable(upstream.headers, _RESPONSE_SKIP),
            )
            if upstream.content_length is not None:
                resp.content_length = upstream.content_length
            await resp.prepare(request)
            async for chunk in upstream.content.iter_chunked(65536):
                if not head:
                    await resp.write(chunk)
            await resp.write_eof()
            return resp
    except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionResetError):
        if resp is None or not resp.prepared:
            return json_error(502, "上游服务暂不可用")
        # Headers are out, so a dropped connection is the only honest way to report the failure.
        if request.transport is not None:
            request.transport.abort()
        return resp


def _sendable_close_code(code: int | None) -> int:
    """Codes such as 1006 only describe a lost connection and must not be sent."""
    if not code:
        return 1000
    valid = 1000 <= code <= 1014 and code not in (1004, 1005, 1006) or 3000 <= code <= 4999
    return code if valid else 1001


async def _pump(source, sink) -> tuple[int, bytes]:
    """Copy messages until source ends; return the close code and reason to pass on."""
    while True:
        msg = await source.receive()
        if msg.type == WSMsgType.TEXT:
            await sink.send_str(msg.data)
        elif msg.type == WSMsgType.BINARY:
            await sink.send_bytes(msg.data)
        elif msg.type == WSMsgType.CLOSE:
            return _sendable_close_code(msg.data), (msg.extra or "").encode("utf-8")[:123]
        else:
            return _sendable_close_code(source.close_code or 1001), b""


async def proxy_ws(
    request: web.Request,
    upstream_ws_url: str,
    client: aiohttp.ClientSession,
    open_sockets: set[web.WebSocketResponse],
) -> web.WebSocketResponse:
    """Bidirectionally proxy a WebSocket; open_sockets lets the owner close clients on shutdown."""
    ws_headers: dict[str, str] = {}
    if request.host:
        ws_headers["Host"] = request.host
    origin = request.headers.get("Origin")
    if origin:
        ws_headers["Origin"] = origin
    ws_headers["X-Forwarded-Proto"] = request.scheme
    subprotocols = tuple(
        p.strip()
        for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",")
        if p.strip()
    )

    try:
        upstream = await client.ws_connect(
            upstream_ws_url,
            headers=ws_headers,
            protocols=subprotocols,
            max_msg_size=WS_MAX_MSG_SIZE,
            timeout=aiohttp.ClientWSTimeout(ws_close=WS_CLOSE_TIMEOUT),
        )
    except aiohttp.WSServerHandshakeError as exc:
        status = exc.status if 400 <= exc.status < 500 else 502
        raise RequestError(status, f"上游拒绝 WebSocket 连接（HTTP {exc.status}）") from exc
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise RequestError(502, f"WebSocket 上游连接失败：{exc}") from exc

    # The gateway answers upstream pings itself, so only this heartbeat notices a vanished browser.
    downstream = web.WebSocketResponse(
        protocols=(upstream.protocol,) if upstream.protocol else (),
        max_msg_size=WS_MAX_MSG_SIZE,
        heartbeat=WS_HEARTBEAT,
        timeout=WS_CLOSE_TIMEOUT,
    )
    tasks: list[asyncio.Task[tuple[int, bytes]]] = []
    code, reason = 1001, b""
    try:
        await downstream.prepare(request)
        open_sockets.add(downstream)
        tasks = [asyncio.create_task(_pump(downstream, upstream)), asyncio.create_task(_pump(upstream, downstream))]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task.exception() is None:
                code, reason = task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        open_sockets.discard(downstream)
        for side in (upstream, downstream):
            with suppress(ConnectionResetError, RuntimeError):
                await side.close(code=code, message=reason)
    return downstream
