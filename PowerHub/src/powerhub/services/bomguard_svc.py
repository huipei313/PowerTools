"""BOMGuard online workbench: upload BOM/.epro2, run check/diff, persist and serve HTML reports."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import web

from bomguard import __version__ as bomguard_version
from bomguard.adapters import load_board
from bomguard.cli import _CHECK_REMINDERS, _DIFF_REMINDERS
from bomguard.config import load_rails, load_rules
from bomguard.model import BomGuardError, Severity, summarize
from bomguard.report import render_html, verdict
from bomguard.rules import Context, run_checks
from bomguard.rules.diff import run_diff

from ..archive import directories, local_file, staged_report
from ..config import BOMGuardConfig
from ..http_util import (
    CSP_BOM, READ_METHODS, FormPart, RequestError, as_dict, as_text, file_response, hide_dirs, load_json_object, read_form,
    read_view_file, upload_dir,
)
from .static_app import serve_hub_page

_REPORT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_BOARD_EXTS = {".epro2", ".csv", ".tsv", ".xlsx"}
_YAML_EXTS = {".yaml", ".yml"}
_LIST_LIMIT = 100


def _split_form(parts: list[FormPart]) -> tuple[dict[str, FormPart], dict[str, str]]:
    # An untouched file input is submitted as an empty part without a file name.
    files = {p.name: p for p in parts if p.filename}
    if len(files) != sum(bool(p.filename) for p in parts) or files.keys() - {"file", "v1", "v2", "rails", "rules"}:
        raise RequestError(400, "重复或未知的文件项")
    return files, {p.name: p.text() for p in parts if p.filename is None}


def _fingerprint(label: str, path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return f"{label} SHA-256：{digest[:16]}…"


def _counts(findings) -> dict[str, int]:
    counter = Counter(f.severity for f in findings)
    return {s.value: counter[s] for s in (Severity.RED, Severity.YELLOW, Severity.GREEN, Severity.INFO)}


def _run_check_sync(
    board_path: Path,
    board_label: str,
    rails_path: Path | None,
    rails_label: str | None,
    rules_path: Path,
    rules_label: str,
    board_name: str,
    note: str,
) -> tuple[str, dict[str, Any]]:
    config = load_rules(rules_path)
    if board_name:
        config["input"]["board"] = board_name
    rails = load_rails(rails_path) if rails_path else None
    board = load_board(board_path, config["input"])
    findings = run_checks(Context(board, config, rails))
    title = f"BOMGuard 检查报告 — {board_label}"
    meta = [
        f"输入：{board_label}（{board.format}，{len(board.components)} 个器件）",
        _fingerprint("输入", board_path),
    ]
    warnings = list(board.warnings)
    skipped = [c.refdes for c in board.components if c.dnp]
    if skipped:
        warnings.append(f"{len(skipped)} 个器件按不贴处理，未检查：{summarize(skipped)}")
    order_only = [
        c.refdes
        for c in board.components
        if Context(board, config).kind_of(c) in ("resistor", "capacitor")
        and c.supplier_part
        and not (c.dnp or c.mpn or c.description)
    ]
    if order_only:
        warnings.append(
            f"{len(order_only)} 个阻容只有商城编号，没有厂家料号或描述，R1 无法核对值：{summarize(order_only)}"
        )
    if rails is None:
        warnings.append("未提供 rails 配置，未执行 R3 降额核查")
    else:
        meta.append(f"电源轨配置：{rails_label or rails_path.name}，{_fingerprint('文件', rails_path)}")
    meta.append(f"规则：{rules_label}，{_fingerprint('文件', rules_path)}")
    now = datetime.now().astimezone()
    meta.append(f"生成时间：{now:%Y-%m-%d %H:%M:%S %z}，BOMGuard {bomguard_version}")
    notice = "数据来源：BOM/工程文件静态解析；料号按编码规则解码，R3 为理论计算。均不是仿真结果或硬件实测，结论需人工复核。"
    conclusion = verdict(findings, is_diff=False)
    html_text = render_html(title, meta, notice, warnings, findings, conclusion, _CHECK_REMINDERS, note)
    summary = {
        "mode": "check",
        "title": title,
        "input": board_label,
        "format": board.format,
        "components": len(board.components),
        "verdict_level": conclusion[0].value,
        "verdict_text": conclusion[1],
        "counts": _counts(findings),
        "warnings": warnings,
        "note": note,
        "created_at": now.isoformat(timespec="seconds"),
    }
    return html_text, summary


def _run_diff_sync(
    v1_path: Path,
    v1_label: str,
    v2_path: Path,
    v2_label: str,
    rules_path: Path,
    rules_label: str,
    board_name: str,
    note: str,
) -> tuple[str, dict[str, Any]]:
    config = load_rules(rules_path)
    if board_name:
        config["input"]["board"] = board_name
    old = load_board(v1_path, config["input"])
    new = load_board(v2_path, config["input"])
    findings = run_diff(old, new, config)
    title = f"BOMGuard 改版对比 — {v1_label} → {v2_label}"
    now = datetime.now().astimezone()
    meta = [
        f"V1：{v1_label}（{old.format}，{len(old.components)} 个器件）",
        f"V2：{v2_label}（{new.format}，{len(new.components)} 个器件）",
        _fingerprint("V1", v1_path),
        _fingerprint("V2", v2_path),
        f"规则：{rules_label}，{_fingerprint('文件', rules_path)}",
        f"生成时间：{now:%Y-%m-%d %H:%M:%S %z}，BOMGuard {bomguard_version}",
    ]
    warnings = [f"V1 {w}" for w in old.warnings] + [f"V2 {w}" for w in new.warnings]
    notice = "数据来源：两份 BOM/工程文件的静态对比，不是仿真结果或硬件实测，结论需人工复核。"
    conclusion = verdict(findings, is_diff=True)
    html_text = render_html(title, meta, notice, warnings, findings, conclusion, _DIFF_REMINDERS, note)
    summary = {
        "mode": "diff",
        "title": title,
        "input": f"{v1_label} → {v2_label}",
        "verdict_level": conclusion[0].value,
        "verdict_text": conclusion[1],
        "counts": _counts(findings),
        "warnings": warnings,
        "note": note,
        "created_at": now.isoformat(timespec="seconds"),
    }
    return html_text, summary


class BOMGuardService:
    """Provides BOMGuard online check/diff UI and report archive endpoints."""

    def __init__(self, config: BOMGuardConfig) -> None:
        self.config = config
        self.enabled = config.enabled

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "ready": False}
        return {
            "enabled": True,
            "ready": True,
            "version": bomguard_version,
            "report_count": len(self._list_reports()),
            "demo_available": (self.config.examples_dir / "mock_v1.csv").is_file(),
        }

    def _save_report(self, html_text: str, meta: dict[str, Any]) -> dict[str, Any]:
        self.config.reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_id = f"{stamp}_{uuid.uuid4().hex}"
        saved = {**meta, "id": report_id, "report_url": f"/reports/{report_id}/report.html"}
        with staged_report(self.config.reports_dir, report_id) as out_dir:
            (out_dir / "report.html").write_text(html_text, encoding="utf-8", newline="\n")
            (out_dir / "meta.json").write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        return saved

    def _list_reports(self) -> list[dict[str, Any]]:
        root = self.config.reports_dir
        if not root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for entry in directories(root):
            if not _REPORT_ID_RE.fullmatch(entry.name) or not local_file(entry, "report.html"):
                continue
            if data := load_json_object(entry / "meta.json"):
                data["created_at"] = as_text(data.get("created_at"))
                data["counts"] = as_dict(data.get("counts"))
                items.append({**data, "id": entry.name, "report_url": f"/reports/{entry.name}/report.html"})
        items.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        return items

    async def handle(self, request: web.Request) -> web.Response:
        path = request.path
        if page := serve_hub_page(request, "bomguard.html"):
            return page
        if request.method in READ_METHODS:
            if path == "/api/reports":
                reports = await asyncio.to_thread(self._list_reports)
                return web.json_response({"reports": reports[:_LIST_LIMIT], "total": len(reports)})
            if path.startswith("/reports/"):
                return await self._handle_report_file(request, path.removeprefix("/reports/"))
        elif request.method == "POST" and path in ("/api/check", "/api/diff", "/api/demo"):
            action = {"/api/check": self._handle_check, "/api/diff": self._handle_diff, "/api/demo": self._handle_demo}
            try:
                return web.json_response(await action[path](request), status=201)
            except BomGuardError as exc:
                raise RequestError(400, hide_dirs(str(exc))) from exc
        raise RequestError(404, "未找到")

    async def _handle_report_file(self, request: web.Request, tail: str) -> web.Response:
        parts = tail.split("/")
        if len(parts) != 2 or parts[1] != "report.html" or not _REPORT_ID_RE.fullmatch(parts[0]):
            raise RequestError(404, "未找到报告")
        body = await asyncio.to_thread(read_view_file, self.config.reports_dir, *parts)
        return file_response(body, "text/html; charset=utf-8", CSP_BOM, back_url=f"{request.scheme}://{request.host}/")

    def _rules(self, files: dict[str, FormPart]) -> tuple[Path, str]:
        if "rules" in files:
            path = files["rules"].file(_YAML_EXTS)
            return path, path.name
        return self.config.default_rules, f"默认规则 {self.config.default_rules.name}"

    async def _handle_check(self, request: web.Request) -> dict[str, Any]:
        async with upload_dir() as tmp:
            files, fields = _split_form(await read_form(request, tmp))
            if "file" not in files:
                raise RequestError(400, "请上传要检查的 BOM / 工程文件（.epro2 / .csv / .tsv / .xlsx）")
            board = files["file"].file(_BOARD_EXTS)
            rails = files["rails"].file(_YAML_EXTS) if "rails" in files else None
            html_text, meta = await asyncio.to_thread(
                _run_check_sync, board, board.name, rails, rails and rails.name, *self._rules(files),
                fields.get("board", ""), fields.get("note", ""),
            )
        return await asyncio.to_thread(self._save_report, html_text, meta)

    async def _handle_diff(self, request: web.Request) -> dict[str, Any]:
        async with upload_dir() as tmp:
            files, fields = _split_form(await read_form(request, tmp))
            if "v1" not in files or "v2" not in files:
                raise RequestError(400, "请同时上传 V1 和 V2 两份文件")
            v1 = files["v1"].file(_BOARD_EXTS)
            v2 = files["v2"].file(_BOARD_EXTS)
            html_text, meta = await asyncio.to_thread(
                _run_diff_sync, v1, v1.name, v2, v2.name, *self._rules(files),
                fields.get("board", ""), fields.get("note", ""),
            )
        return await asyncio.to_thread(self._save_report, html_text, meta)

    async def _handle_demo(self, _request: web.Request) -> dict[str, Any]:
        ex = self.config.examples_dir
        v1, v2, rails = ex / "mock_v1.csv", ex / "mock_v2.csv", ex / "mock_rails.yaml"
        if not (v1.is_file() and v2.is_file() and rails.is_file()):
            raise RequestError(404, "未找到 BOMGuard 示例文件")
        note = "MOCK 演示数据（非真实板卡）"
        rules = self._rules({})
        check = await asyncio.to_thread(_run_check_sync, v1, v1.name, rails, rails.name, *rules, "", note)
        diff = await asyncio.to_thread(_run_diff_sync, v1, v1.name, v2, v2.name, *rules, "", note)
        return {"reports": [await asyncio.to_thread(self._save_report, *result) for result in (check, diff)]}
