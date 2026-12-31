"""Shared request validation, response policies and file helpers for PowerHub's own services."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import os
import re
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from aiohttp import BodyPartReader, web

from .archive import LOCK_WAIT, current_report, local_file, local_path, valid_segment
from .router import parse_host_header

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
READ_METHODS = frozenset({"GET", "HEAD"})
MAX_FORM_PARTS = 200
UPLOAD_PREFIX = "powerhub_upload_"

_LOCKED = "base-uri 'none'; frame-ancestors 'none'"
CSP_PAGE = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    f"connect-src 'self'; form-action 'self'; {_LOCKED}"
)
CSP_DATA = f"default-src 'none'; form-action 'none'; {_LOCKED}"


def _report_policy(script: str, *, sandbox: bool = True) -> str:
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode("ascii")
    prefix = "sandbox allow-scripts allow-downloads allow-top-navigation-by-user-activation; " if sandbox else ""
    return (f"{prefix}default-src 'none'; script-src 'sha256-{digest}'; connect-src 'none'; "
            f"style-src 'unsafe-inline'; img-src data: blob:; form-action 'none'; {_LOCKED}")


# Hash only installed template code. HTML parsers normalize CRLF and include script boundary newlines.
_bom_template = (files("bomguard") / "report_template.html").read_text(encoding="utf-8")
CSP_BOM = _report_policy(_bom_template.split("<script>", 1)[1].split("</script>", 1)[0])
_spice_script = (files("spicelab") / "assets" / "report.js").read_text(encoding="utf-8")
CSP_SPICE = _report_policy(f"\n{_spice_script}\n")
_radar_script = (files("radarflow") / "templates" / "dashboard.js").read_text(encoding="utf-8")
CSP_RADAR = _report_policy(_radar_script, sandbox=False)

_DRIVE_DIRS = re.compile(r'[A-Za-z]:\\+(?:[^\\/:*?"<>|\r\n]+\\+)*')


class RequestError(Exception):
    """A client-facing failure, returned as a JSON body with the given status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class FormPart:
    name: str
    filename: str | None
    path: Path

    def file(self, extensions: set[str]) -> Path:
        if self.path.suffix.lower() not in extensions:
            raise RequestError(400, f"文件格式不支持（{self.path.name}），支持：{' / '.join(sorted(extensions))}")
        if not self.path.stat().st_size:
            raise RequestError(400, f"文件为空：{self.path.name}")
        return self.path

    def text(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8").strip()
        except UnicodeDecodeError as exc:
            raise RequestError(400, f"表单项 {self.name} 不是有效的 UTF-8 文本") from exc


def json_error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def too_large(limit: int) -> RequestError:
    return RequestError(413, f"上传总量超过 {limit / (1024 * 1024):g} MB")


def check_same_origin(request: web.Request, scheme: str) -> None:
    if request.method in SAFE_METHODS and request.headers.get("Upgrade", "").lower() != "websocket":
        return
    origins = request.headers.getall("Origin", ())
    if len(origins) > 1 or any(site.lower() in ("cross-site", "same-site")
                               for site in request.headers.getall("Sec-Fetch-Site", ())):
        raise RequestError(403, "拒绝跨站请求")
    if origins:
        prefix = scheme + "://"
        origin = origins[0].lower()
        host, port = parse_host_header(request.host)
        other, other_port = parse_host_header(origin.removeprefix(prefix))
        default = 443 if scheme == "https" else 80
        if not origin.startswith(prefix) or host != other or (port or default) != (other_port or default):
            raise RequestError(403, "拒绝跨站请求")


def _remove_uploads(tmp: tempfile.TemporaryDirectory) -> None:
    """Uploads can be private, so wait for a scanner to let go instead of leaving them behind."""
    deadline = time.monotonic() + LOCK_WAIT
    tmp.cleanup()
    while os.path.exists(tmp.name) and time.monotonic() < deadline:
        time.sleep(0.05)
        tmp.cleanup()


@asynccontextmanager
async def upload_dir():
    tmp = tempfile.TemporaryDirectory(prefix=UPLOAD_PREFIX, ignore_cleanup_errors=True)
    try:
        yield Path(tmp.name)
    finally:
        await asyncio.to_thread(_remove_uploads, tmp)


async def read_form(request: web.Request, tmp_dir: Path) -> list[FormPart]:
    """Stream each part to a separate folder and enforce a shared size limit."""
    if request.content_type != "multipart/form-data":
        raise RequestError(400, "需要 multipart/form-data 上传表单")
    limit = request.client_max_size
    if (request.content_length or 0) > limit:
        raise too_large(limit)
    parts: list[FormPart] = []
    total = 0
    try:
        reader = await request.multipart()
        while (part := await reader.next()) is not None:
            if not isinstance(part, BodyPartReader) or len(parts) >= MAX_FORM_PARTS:
                raise RequestError(400, f"上传表单含嵌套内容，或超过 {MAX_FORM_PARTS} 项")
            filename = part.filename
            target = tmp_dir / str(len(parts)) / safe_filename(filename or "", "upload")
            target.parent.mkdir()
            size = 0
            with target.open("xb") as out:
                while not part.at_eof():
                    chunk = await part.read_chunk(65536)
                    total += len(chunk)
                    size += len(chunk)
                    if total > limit:
                        raise too_large(limit)
                    if not filename and size > 65536:
                        raise RequestError(413, "单个文本表单项不能超过 64 KiB")
                    await asyncio.to_thread(out.write, chunk)
            parts.append(FormPart(part.name or "", filename, target))
    except (ValueError, LookupError, AssertionError) as exc:
        raise RequestError(400, "上传内容不完整或格式错误") from exc
    return parts


async def read_json_body(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except (ValueError, LookupError, RecursionError) as exc:
        raise RequestError(400, "需要 JSON 请求体") from exc
    if not isinstance(body, dict):
        raise RequestError(400, "请求体必须是 JSON 对象")
    return body


def safe_filename(name: str, fallback: str) -> str:
    """Keep the user's file name for messages while making it valid on Windows."""
    # Bytes that are not UTF-8 arrive as lone surrogates, which cannot be written to a report.
    name = name.encode("utf-8", "replace").decode("utf-8")
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", re.split(r"[\\/]", name)[-1]).strip(". ")
    path = Path(clean or fallback)
    stem = path.stem[:80].rstrip(". ")
    if not valid_segment(stem):
        stem = f"_{stem}"
    return f"{stem}{path.suffix[:10]}"


def hide_dirs(text: str) -> str:
    """Reduce absolute Windows paths to file names before showing a message to remote users."""
    return _DRIVE_DIRS.sub("", text)


def load_json_object(path: Path) -> dict[str, Any]:
    """Best-effort read of a result file written by another tool; anything unusable becomes {}."""
    if not local_file(path.parent, path.name):
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        json.dumps(data, allow_nan=False)
    except (OSError, ValueError, RecursionError):
        return {}
    return as_dict(data)


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_text(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) and value else default


def read_view_file(root: Path, *parts: str) -> bytes:
    folder = local_path(root, *parts[:-1])
    if folder is not None:
        try:
            target = local_path(current_report(folder), parts[-1])
            if target and target.is_file():
                return target.read_bytes()
        except (OSError, ValueError):
            pass
    raise RequestError(404, "未找到文件")


_SCRIPT_HASH_RE = re.compile(r"script-src 'sha256-([^']+)'")
_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
_DATA_SCRIPT_TYPE_RE = re.compile(
    r"""type\s*=\s*['"]?(?:application/(?:ld\+)?json|text/plain)['"]?""",
    re.I,
)
_META_STYLE_SRC_RE = re.compile(
    r'(<meta\b[^>]*http-equiv=["\']Content-Security-Policy["\'][^>]*\bstyle-src\s+)([^;"]+)',
    re.I,
)


def _allow_meta_style(html_text: str, css: str) -> str:
    digest = base64.b64encode(hashlib.sha256(css.encode("utf-8")).digest()).decode("ascii")
    token = f"'sha256-{digest}'"
    return _META_STYLE_SRC_RE.sub(lambda m: f"{m.group(1)}{m.group(2)} {token}", html_text, count=1)


def _inject_html_banner(html_text: str, css: str, markup: str) -> bytes:
    updated = _allow_meta_style(html_text, css)
    snippet = f"<style>{css}</style>{markup}"
    body_match = re.search(r"<body\b[^>]*>", updated, re.I)
    if body_match:
        pos = body_match.end()
        return (updated[:pos] + snippet + updated[pos:]).encode("utf-8")
    return (snippet + updated).encode("utf-8")


def _inject_stale_notice(html_text: str, back_url: str = "/") -> bytes:
    css = (
        '.ph-stale-notice{font-family:system-ui,"Microsoft YaHei",sans-serif;max-width:640px;'
        'margin:1.5rem auto;padding:1.25rem 1.5rem;background:#fff4df;border:1px solid #d99b26;'
        'border-radius:12px;color:#18212f;line-height:1.6}.ph-stale-notice strong{display:block;'
        'font-size:1.05rem;margin-bottom:.4rem}.ph-stale-notice p{margin:.35rem 0;color:#4b5a70}'
        '.ph-stale-notice a{display:inline-block;margin-top:.6rem;padding:.45rem .9rem;border-radius:8px;'
        'background:#1d63dc;color:#fff;text-decoration:none;font-weight:600}'
    )
    href = html.escape(back_url, quote=True)
    markup = (
        '<div class="ph-stale-notice" role="alert">'
        '<strong>该历史报告由旧版模板生成，交互脚本已被安全策略拦截</strong>'
        '<p>PowerHub 仅允许执行与当前安装模板哈希一致的报告脚本。'
        '请返回工作台点击“渲染示例主题”或重新运行对应实验，以生成最新交互报告。</p>'
        f'<a href="{href}" target="_top">← 返回工作台</a></div>'
    )
    return _inject_html_banner(html_text, css, markup)


def _inject_back_bar(html_text: str, back_url: str = "/") -> bytes:
    css = (
        '.ph-back-bar{display:flex;align-items:center;gap:12px;padding:8px 16px;'
        'background:#18212f;color:#e7edf7;font:13px/1.4 system-ui,"Microsoft YaHei",sans-serif;'
        'border-bottom:1px solid #2b394f}.ph-back-bar a{color:#7db3ff;text-decoration:none;font-weight:600}'
        '.ph-back-bar a:hover{text-decoration:underline}.ph-back-bar span{opacity:.7}'
        '@media print{.ph-back-bar{display:none}}'
    )
    href = html.escape(back_url, quote=True)
    markup = (
        '<nav class="ph-back-bar" aria-label="PowerHub 导航">'
        f'<a href="{href}" target="_top">← 返回工作台</a>'
        '<span>PowerHub 在线报告视图</span></nav>'
    )
    return _inject_html_banner(html_text, css, markup)


def file_response(body: bytes, content_type: str, csp: str, *, back_url: str = "/") -> web.Response:
    if content_type.startswith("text/html") and (m_csp := _SCRIPT_HASH_RE.search(csp)):
        text = body.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        scripts = [
            content
            for attrs, content in _SCRIPT_TAG_RE.findall(text)
            if not _DATA_SCRIPT_TYPE_RE.search(attrs)
        ]
        if scripts:
            expected = m_csp.group(1)
            matched = any(
                base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode("ascii") == expected
                for s in scripts
            )
            if not matched:
                body = _inject_stale_notice(text, back_url)
            else:
                body = _inject_back_bar(text, back_url)
    return web.Response(
        body=body,
        headers={
            "Content-Type": content_type,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": csp,
        },
    )


def view_dirs(output_dirs: tuple[Path, ...], generated_dir: Path) -> tuple[Path, ...]:
    """Folders to browse, without duplicates and always including the one PowerHub writes to."""
    return tuple(dict.fromkeys(p.resolve() for p in (*output_dirs, generated_dir)))


def source_label(base: Path, generated_dir: Path, index: int) -> str:
    return "在线生成" if base == generated_dir.resolve() else f"目录 {index + 1} · {base.name}"
