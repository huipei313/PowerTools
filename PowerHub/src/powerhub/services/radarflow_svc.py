"""RadarFlow online dashboard hub: browse existing dashboards and render uploaded JSON batches."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from aiohttp import web

from radarflow import RadarError, audit, radar
from radarflow.config import load_topic
from radarflow.inputs import load_documents
from radarflow.render import DATA_LABELS, feishu, html as rf_html, markdown
from radarflow.secrets import contains_secret, redact

from ..archive import current_report, directories, listed_segment, local_file, staged_report, valid_segment
from ..config import RadarFlowConfig
from ..http_util import (
    CSP_DATA, CSP_RADAR, READ_METHODS, RequestError, as_dict, as_text, file_response, hide_dirs,
    load_json_object, read_form, read_view_file, source_label, upload_dir, view_dirs,
)
from .static_app import serve_hub_page

_ALLOWED_VIEW_FILES = {
    "dashboard.html": "text/html; charset=utf-8",
    "result.json": "application/json; charset=utf-8",
    "radar.md": "text/plain; charset=utf-8",
    "diff_report.md": "text/plain; charset=utf-8",
}

# The bundled examples are dated around this moment; the README renders them with the same --now.
DEMO_NOW = datetime(2026, 1, 10, 8, 0)


def _render_sync(
    topic_path: Path,
    input_paths: list[Path],
    history_path: Path | None,
    out_root: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    topic = load_topic(topic_path)
    documents = load_documents(topic, input_paths)
    now = (now or datetime.now()).astimezone()
    generated_at = now.isoformat(sep=" ", timespec="minutes")
    history = radar.History(topic.id, history_path)
    if topic.mode == "entity_audit":
        result = audit.merge(topic, documents, generated_at)
        report_name, report_fn = "diff_report.md", markdown.render_entity
    else:
        result = radar.build(topic, documents, generated_at, now.date(), history)
        report_name, report_fn = "radar.md", markdown.render_radar

    outputs: dict[str, str] = {
        "result.json": json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        report_name: report_fn(result),
        "dashboard.html": rf_html.render(result),
        "feishu_card.dryrun.json": json.dumps(feishu.card(result), ensure_ascii=False, indent=2) + "\n",
        "feishu_bitable.dryrun.json": json.dumps(feishu.bitable(result, topic), ensure_ascii=False, indent=2) + "\n",
    }
    leaking = [name for name, text in outputs.items() if contains_secret(text)]
    if leaking:
        raise RadarError(f"输出中检测到疑似凭据，已中止且未写入任何文件：{', '.join(leaking)}")

    if not valid_segment(topic.id):
        raise RadarError("主题编号不能使用系统保留名称")
    try:
        with staged_report(out_root, topic.id) as stage:
            for name, text in outputs.items():
                (stage / name).write_text(text, encoding="utf-8", newline="\n")
    except ValueError as exc:
        raise RadarError("主题输出目录无效") from exc
    return {
        "topic_id": topic.id,
        "title": result["topic"]["title"],
        "mode": topic.mode,
        "data_kind": result["data_kind"],
        "data_label": DATA_LABELS.get(result["data_kind"], result["data_kind"]),
        "generated_at": result["generated_at"],
        "summary": result["summary"],
    }


class RadarFlowService:
    """Serves RadarFlow dashboards and accepts uploaded topic/input JSON batches."""

    def __init__(self, config: RadarFlowConfig) -> None:
        self.config = config
        self.enabled = config.enabled
        self.output_dirs = view_dirs(config.output_dirs, config.render_out_dir)
        self._render_lock = asyncio.Lock()

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "ready": False}
        topics = self._discover_topics()
        return {
            "enabled": True,
            "ready": True,
            "topic_count": len(topics),
            "demo_available": (self.config.topics_dir / "template_daily_radar.yaml").is_file(),
        }

    def _discover_topics(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for idx, base in enumerate(self.output_dirs):
            for entry in directories(base):
                try:
                    folder = current_report(entry)
                except (OSError, ValueError):
                    continue
                raw = load_json_object(folder / "result.json")
                files = [name for name in _ALLOWED_VIEW_FILES if local_file(folder, name)]
                stale = "radar.md" if raw.get("mode") == "entity_audit" else "diff_report.md"
                if raw.get("mode") in ("entity_audit", "daily_radar") and stale in files:
                    files.remove(stale)
                if not files:
                    continue
                kind = as_text(raw.get("data_kind"), "unknown")
                meta: dict[str, Any] = {
                    "topic_id": entry.name,
                    "title": as_text(as_dict(raw.get("topic")).get("title"), entry.name),
                    "mode": as_text(raw.get("mode")),
                    "data_kind": kind,
                    "data_label": "未标注来源" if kind == "unknown" else DATA_LABELS.get(kind, kind),
                    "generated_at": as_text(raw.get("generated_at")),
                    "summary": as_dict(raw.get("summary")),
                }
                tid_enc = quote(entry.name, safe="")
                meta["source_index"] = idx
                meta["source_label"] = source_label(base, self.config.render_out_dir, idx)
                meta["files"] = files
                meta["view_url"] = (
                    f"/view/{idx}/{tid_enc}/dashboard.html"
                    if "dashboard.html" in files
                    else f"/view/{idx}/{tid_enc}/{files[0]}"
                )
                meta["markdown_url"] = next(
                    (f"/view/{idx}/{tid_enc}/{n}" for n in ("radar.md", "diff_report.md") if n in files),
                    None,
                )
                meta["json_url"] = f"/view/{idx}/{tid_enc}/result.json" if "result.json" in files else None
                found.append(meta)
        found.sort(key=lambda item: str(item.get("generated_at", "")), reverse=True)
        return found

    async def handle(self, request: web.Request) -> web.Response:
        path = request.path
        if page := serve_hub_page(request, "radarflow.html"):
            return page
        if request.method in READ_METHODS:
            if path == "/api/topics":
                return web.json_response({"topics": await asyncio.to_thread(self._discover_topics)})
            if path.startswith("/view/"):
                return await self._handle_view(request, path.removeprefix("/view/"))
        elif request.method == "POST" and path in ("/api/render", "/api/demo"):
            action = self._handle_render if path == "/api/render" else self._handle_demo
            try:
                return web.json_response(await action(request), status=201)
            except RadarError as exc:
                raise RequestError(400, redact(hide_dirs("; ".join(exc.messages)))) from exc
        raise RequestError(404, "未找到")

    async def _handle_view(self, request: web.Request, tail: str) -> web.Response:
        parts = tail.split("/")
        if len(parts) != 3:
            raise RequestError(404, "未找到")
        idx_raw, topic_id, filename = parts
        if not re.fullmatch(r"[0-9]{1,9}", idx_raw) or not listed_segment(topic_id):
            raise RequestError(400, "非法路径")
        mime = _ALLOWED_VIEW_FILES.get(filename)
        if mime is None or int(idx_raw) >= len(self.output_dirs):
            raise RequestError(404, "未找到")
        body = await asyncio.to_thread(read_view_file, self.output_dirs[int(idx_raw)], topic_id, filename)
        return file_response(
            body, mime, CSP_RADAR if filename.endswith(".html") else CSP_DATA,
            back_url=f"{request.scheme}://{request.host}/",
        )

    async def _render(
        self, topic: Path, inputs: list[Path], history: Path | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        # One render at a time, so the files of a topic always belong to the same run.
        async with self._render_lock:
            meta = await asyncio.to_thread(_render_sync, topic, inputs, history, self.config.render_out_dir, now)
        index = self.output_dirs.index(self.config.render_out_dir.resolve())
        return {**meta, "view_url": f"/view/{index}/{quote(meta['topic_id'], safe='')}/dashboard.html"}

    async def _handle_render(self, request: web.Request) -> dict[str, Any]:
        async with upload_dir() as tmp:
            files = [part for part in await read_form(request, tmp) if part.filename]
            if any(part.name not in ("input", "inputs", "topic", "history") for part in files):
                raise RequestError(400, "上传包含未知文件项")
            topics = [f for f in files if f.name == "topic"]
            inputs = [f for f in files if f.name in ("inputs", "input")]
            histories = [f for f in files if f.name == "history"]
            if len(topics) != 1 or len(histories) > 1:
                raise RequestError(400, "请上传一份主题配置文件，历史文件最多一份")
            if not inputs:
                raise RequestError(400, "请至少上传一个采集/审核 JSON 文件（inputs）")
            topic = topics[0].file({".yaml", ".yml"})
            paths = [part.file({".json"}) for part in inputs]
            history = histories[0].file({".json"}) if histories else None
            return await self._render(topic, paths, history)

    async def _handle_demo(self, _request: web.Request) -> dict[str, Any]:
        examples = self.config.examples_dir
        jobs = (
            ("template_daily_radar.yaml", "daily_radar/input", "daily_radar/history.json"),
            ("template_entity_audit.yaml", "entity_audit", None),
        )
        rendered = [
            await self._render(self.config.topics_dir / name, [examples / inputs], history and examples / history, DEMO_NOW)
            for name, inputs, history in jobs
            if (self.config.topics_dir / name).is_file() and (examples / inputs).is_dir()
        ]
        if not rendered:
            raise RequestError(404, "未找到 RadarFlow 示例主题或数据")
        return {"rendered": rendered}
