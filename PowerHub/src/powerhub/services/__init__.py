"""Static file service for zero-build web apps (LoopPlay, DebugER) and shared UI assets."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from aiohttp import web

from ..config import WEB_DIR
from ..archive import local_path, valid_segment
from ..http_util import CSP_PAGE, READ_METHODS

MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
}


def content_type_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in MIME_MAP:
        return MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def serve_safe_file(root_dir: Path, relative_path: str, *, cache_control: str = "no-cache") -> web.Response:
    """Resolve and serve a file strictly inside root_dir, rejecting traversal and bad paths."""
    root = root_dir.resolve()
    rel = relative_path.lstrip("/")
    if not rel:
        rel = "index.html"
    if not all(valid_segment(p) for p in rel.split("/")):
        return web.json_response({"error": "非法路径"}, status=400)
    target = local_path(root, *rel.split("/"))
    if not target or not target.is_file():
        return web.json_response({"error": "未找到文件"}, status=404)
    return web.Response(
        body=target.read_bytes(),
        headers={
            "Content-Type": content_type_for(target),
            "Cache-Control": cache_control,
            "X-Content-Type-Options": "nosniff",
        },
    )


def serve_hub_page(request: web.Request, page: str) -> web.Response | None:
    """Serve PowerHub's own page or shared assets, or None when the path belongs to the API."""
    if request.method not in READ_METHODS:
        return None
    if request.path in ("/", "/index.html"):
        resp = serve_safe_file(WEB_DIR, page)
    elif request.path.startswith("/assets/"):
        resp = serve_safe_file(WEB_DIR, request.path.removeprefix("/assets/"))
    else:
        return None
    resp.headers["Content-Security-Policy"] = CSP_PAGE
    return resp


class StaticAppService:
    """Serves an offline static web application directly from its web/ directory."""

    def __init__(self, key: str, title: str, root_dir: Path, *, enabled: bool = True) -> None:
        self.key = key
        self.title = title
        self.root_dir = root_dir.resolve()
        self.enabled = enabled

    def status(self) -> dict[str, object]:
        ready = self.enabled and (self.root_dir / "index.html").is_file()
        return {
            "enabled": self.enabled,
            "ready": ready,
        }

    async def handle(self, request: web.Request) -> web.Response:
        if request.method not in READ_METHODS:
            return web.json_response({"error": "仅支持 GET/HEAD"}, status=405)
        return serve_safe_file(self.root_dir, request.path)
