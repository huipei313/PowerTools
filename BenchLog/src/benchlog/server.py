"""Small local HTTP server for phone/desktop entry, built on the standard library."""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import re
import socket
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import BenchLogError
from .baseline import compare, load_baselines
from .plan import SOURCE_LABELS, Plan, range_text
from .records import (
    IMAGE_KINDS, MAX_IMAGE_BYTES, MAX_IMAGES, ImageUpload, RecordError, Submission, load_records, parse_reading,
    save_record, values_of,
)
from .report import SCRIPT_HASH, ai_prompt, collect, generate_report

MAX_BODY = 80 * 1024 * 1024
WEB_DIR = Path(__file__).resolve().parents[2] / "web"

_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
_FILE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
    ".svg": "image/svg+xml", ".html": "text/html; charset=utf-8",
    ".md": "text/plain; charset=utf-8", ".json": "application/json; charset=utf-8",
}
_CSP_LOCKED = "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
_CSP_APP = (
    "default-src 'none'; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
    + _CSP_LOCKED
)
# Files share the origin of the API, so only the script shipped in our own report template may run.
_CSP_REPORT = (
    f"default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; script-src '{SCRIPT_HASH}'; {_CSP_LOCKED}"
)
_CSP_FILE = f"default-src 'none'; style-src 'unsafe-inline'; sandbox; {_CSP_LOCKED}"
_MAX_PART_HEAD = 8192
_DISCARD_SECONDS = 5


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _disposition_params(head: bytes) -> dict[str, str]:
    match = re.search(rb"content-disposition:\s*form-data\s*;([^\r\n]*)", head, re.I)
    if not match:
        return {}
    text = match[1].decode("utf-8", "replace")
    params = {k: v.replace('\\"', '"') for k, v in re.findall(r'(\w+)="((?:\\"|[^"])*)"', text)}
    # Browsers never send filename*, but some HTTP libraries do for non-ASCII names.
    extended = re.search(r"filename\*=utf-8'[^']*'([^;\s]+)", text, re.I)
    if extended:
        params["filename"] = unquote(extended[1], errors="replace")
    return params


def parse_multipart(content_type: str, body: bytes) -> list[tuple[str, str | None, bytes]]:
    """Return (field name, file name or None, content) for each part of a browser-style form body."""
    match = re.search(r'multipart/form-data\s*;.*?boundary=(?:"([^"]{1,200})"|([^\s;]{1,200}))', content_type, re.I)
    if not match:
        raise HttpError(415, "需要 multipart/form-data")
    delimiter = b"\r\n--" + (match[1] or match[2]).encode("latin-1")
    sections = (b"\r\n" + body).split(delimiter)
    if len(sections) < 2 or not sections[-1].startswith(b"--"):
        raise HttpError(400, "上传内容不完整")
    parts = []
    for section in sections[1:-1]:
        head, separator, content = section.partition(b"\r\n\r\n")
        params = _disposition_params(head) if len(head) <= _MAX_PART_HEAD else {}
        if not separator or "name" not in params:
            raise HttpError(400, "上传内容格式错误")
        parts.append((params["name"], params.get("filename"), content))
    return parts


def submission_from_parts(parts: list[tuple[str, str | None, bytes]]) -> Submission:
    """`payload` is a JSON object; files are `image`, paired in order with `image_kind`."""
    payload: Any = None
    files: list[tuple[str, bytes]] = []
    kinds: list[str] = []
    for name, filename, content in parts:
        if name == "image" and filename is not None:
            files.append((filename, content))
        elif name in ("payload", "image_kind"):
            try:
                text = content.decode("utf-8")
                if name == "payload":
                    payload = json.loads(text)
                else:
                    kinds.append(text)
            except (ValueError, RecursionError) as exc:
                raise HttpError(400, f"{name} 不是有效内容") from exc
        else:
            raise HttpError(400, f"未知表单项：{name[:40]}")
    if len(kinds) != len(files):
        raise HttpError(400, "image 与 image_kind 数量不一致")
    images = [ImageUpload(filename, content, kind) for (filename, content), kind in zip(files, kinds)]
    return submission_from_json(payload, images)


def submission_from_json(payload: Any, images: list[ImageUpload]) -> Submission:
    if not isinstance(payload, dict):
        raise RecordError("记录必须是 JSON 对象")
    try:
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except RecursionError as exc:
        raise RecordError("记录嵌套过深") from exc
    except UnicodeEncodeError as exc:
        raise RecordError("记录含不完整的字符（可能是被截断的表情符号），请删除后重试") from exc
    unknown = payload.keys() - {"condition", "source_type", "readings", "tags", "notes", "test_date"}
    if unknown:
        raise RecordError("记录含未知项：" + ", ".join(sorted(unknown)))
    texts = {key: payload.get(key, "") for key in ("condition", "source_type", "notes", "test_date")}
    readings, tags = payload.get("readings", {}), payload.get("tags", [])
    if not all(isinstance(v, str) for v in texts.values()):
        raise RecordError("condition / source_type / notes / test_date 必须是字符串")
    if not isinstance(readings, dict) or not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise RecordError("readings 必须是对象，tags 必须是字符串列表")
    return Submission(readings=readings, tags=tags, images=images, **texts)


def plan_json(plan: Plan) -> dict[str, Any]:
    return {
        "project": {"id": plan.project_id, "name": plan.project_name, "description": plan.description,
                    "mock_demo": plan.mock_demo},
        "source_types": [{"id": s, "label": SOURCE_LABELS[s]} for s in plan.source_types],
        "conditions": [{"id": c.id, "label": c.label} for c in plan.conditions],
        "fields": [{
            "key": f.key, "label": f.label, "type": f.type, "unit": f.unit, "required": f.required,
            "range": range_text(f), "choices": f.choices, "hint": f.hint, "keep": f.keep,
            "may_be_negative": f.low is None or f.low < 0,
        } for f in plan.fields],
        "derived": [{"key": d.key, "label": d.label, "unit": d.unit, "formula": d.formula.text} for d in plan.derived],
        "tags": plan.tags,
        "image_kinds": IMAGE_KINDS,
        "limits": {"images": MAX_IMAGES, "image_bytes": MAX_IMAGE_BYTES, "body_bytes": MAX_BODY},
    }


def _host_allowed(host: str, extra: frozenset[str]) -> bool:
    """Reject arbitrary DNS names so a hostile site cannot reach us through DNS rebinding."""
    try:
        name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
    except ValueError:
        return False
    if name in extra or (name and "." not in name and ":" not in name) or name.endswith((".ts.net", ".local")):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


class BenchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], plan: Plan, workspace: Path, access_code: str | None = None,
                 allowed_hosts: list[str] | None = None, quiet: bool = False):
        if not (WEB_DIR / "index.html").is_file():
            raise BenchLogError("找不到 web/ 录入页面，请从 BenchLog 源码目录运行（uv run benchlog ...）")
        self.plan = plan
        self.workspace = workspace.resolve()
        self.baselines = load_baselines(plan)
        self.access_code = access_code
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts or [])
        self.quiet = quiet
        super().__init__(address, Handler)

    def server_bind(self) -> None:
        # Windows SO_REUSEADDR lets two programs share a port, so uploads could reach the wrong one.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server: BenchServer
    server_version = "BenchLog"
    sys_version = ""
    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:
        if not self.server.quiet:
            super().log_message(format, *args)

    def do_GET(self) -> None:
        self._dispatch(self._get)

    def do_POST(self) -> None:
        self._dispatch(self._post)

    def _dispatch(self, action) -> None:
        self._unread = int(self.headers["Content-Length"]) if self.headers.get("Content-Length", "").isdecimal() else 0
        try:
            self._guard()
            action(unquote(urlsplit(self.path).path))
        except HttpError as exc:
            self._json(exc.status, {"error": exc.message, "details": []})
        except BenchLogError as exc:
            self._json(400, {"error": exc.message, "details": exc.details})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self._json(500, {"error": "服务器内部错误，详见终端日志", "details": []})

    def _guard(self) -> None:
        host = self.headers.get("Host", "")
        if not _host_allowed(host.lower(), self.server.allowed_hosts):
            raise HttpError(403, "不允许的 Host；如需使用自定义域名，请用 --allow-host 添加")
        if self.command == "POST":
            origin = self.headers.get("Origin")
            if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
                raise HttpError(403, "拒绝跨站请求")
        if self.server.access_code and not self._authorized():
            raise HttpError(401, "需要访问码")

    def _authorized(self) -> bool:
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            supplied = base64.b64decode(token, validate=True).partition(b":")[2]
        except ValueError:
            return False
        return hmac.compare_digest(supplied, self.server.access_code.encode("utf-8"))

    def _get(self, path: str) -> None:
        server = self.server
        if path in _STATIC:
            name, content_type = _STATIC[path]
            self._send(200, content_type, (WEB_DIR / name).read_bytes())
        elif path == "/api/plan":
            self._json(200, plan_json(server.plan))
        elif path == "/api/records":
            records, problems = load_records(server.plan, server.workspace, verify_images=False)
            records.sort(key=lambda r: r["recorded_at"], reverse=True)
            self._json(200, {"records": records[:20], "total": len(records), "problems": problems})
        elif path == "/api/prompt":
            record = parse_qs(urlsplit(self.path).query).get("record", [None])[0]
            text = ai_prompt(collect(server.plan, server.workspace, record_id=record))
            self._send(200, "text/plain; charset=utf-8", text.encode("utf-8"))
        elif path.startswith("/files/"):
            self._file(path.removeprefix("/files/"))
        else:
            raise HttpError(404, "未找到")

    def _file(self, relative: str) -> None:
        # Checked before touching the file system: resolving //host/share would send credentials to that host.
        if not all(re.fullmatch(r'[^\\:*?"<>|\x00-\x1f]+', part) and part.strip(".") for part in relative.split("/")):
            raise HttpError(404, "未找到")
        target = (self.server.workspace / relative).resolve()
        roots = (self.server.workspace / "archive", self.server.workspace / "reports")
        content_type = _FILE_TYPES.get(target.suffix.lower())
        if content_type is None or not any(target.is_relative_to(r) for r in roots) or not target.is_file():
            raise HttpError(404, "未找到")
        csp = _CSP_REPORT if target.suffix.lower() == ".html" else _CSP_FILE
        self._send(200, content_type, target.read_bytes(), csp)

    def _post(self, path: str) -> None:
        server = self.server
        body = self._body()
        if path == "/api/records":
            parts = parse_multipart(self.headers.get("Content-Type", ""), body)
            record = save_record(server.plan, server.workspace, submission_from_parts(parts))
            rows = compare(server.plan, server.baselines, record["condition"]["id"], values_of(record))
            self._json(201, {"record": record, "comparison": rows})
        elif path == "/api/preview":
            self._json(200, self._preview(body))
        elif path == "/api/report":
            result = generate_report(server.plan, server.workspace)
            base = "/files/" + quote(result["directory"].relative_to(server.workspace).as_posix())
            self._json(201, {"html": f"{base}/report.html", "markdown": f"{base}/report.md",
                             "prompt": f"{base}/ai_prompt.md", "records": result["records"],
                             "problems": result["problems"]})
        else:
            raise HttpError(404, "未找到")

    def _preview(self, body: bytes) -> dict[str, Any]:
        """Derived values for a half-filled form; unusable readings are reported per field."""
        plan = self.server.plan
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise HttpError(400, "需要 JSON") from exc
        sub = submission_from_json(payload, [])
        values, errors = {}, {}
        for spec in plan.fields:
            try:
                value = parse_reading(spec, sub.readings.get(spec.key))
            except RecordError as exc:
                errors[spec.key] = exc.message
                continue
            if value is not None:
                values[spec.key] = value
        derived = plan.compute_derived(values)
        values.update({k: d["value"] for k, d in derived.items()})
        return {"derived": derived, "warnings": plan.range_warnings(values), "errors": errors,
                "comparison": compare(plan, self.server.baselines, sub.condition, values)}

    def _body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HttpError(411, "缺少 Content-Length") from None
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            raise HttpError(413, f"上传总量超过 {MAX_BODY // 1024 // 1024} MB")
        self._unread = 0
        body = self.rfile.read(length)
        if len(body) != length:
            raise HttpError(400, "上传中断")
        return body

    def _json(self, status: int, data: dict[str, Any]) -> None:
        self._send(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _send(self, status: int, content_type: str, body: bytes, csp: str = _CSP_APP) -> None:
        try:
            self._write(status, content_type, body, csp)
            if self._unread:
                self._discard_upload()
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def _discard_upload(self) -> None:
        # The reply is already out. Closing with unread input would make Windows reset the connection and lose it,
        # so swallow the rest of the upload, but only briefly: the client may never send it.
        remaining, self._unread = self._unread, 0
        self.close_connection = True
        self.connection.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + _DISCARD_SECONDS
        while remaining > 0 and (left := deadline - time.monotonic()) > 0:
            self.connection.settimeout(left)
            chunk = self.rfile.read1(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _write(self, status: int, content_type: str, body: bytes, csp: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", csp)
        if status == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="BenchLog", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(body)
