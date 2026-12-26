"""Validate submissions and archive them as uniquely named JSON + image files."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import BenchLogError
from .plan import SOURCE_LABELS, Field, Plan

SCHEMA_VERSION = 1
MAX_IMAGES = 12
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_TEXT = 4000
IMAGE_KINDS = {"scope": "示波器/仪器截图", "photo": "实物照片", "other": "其他"}

_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


class RecordError(BenchLogError):
    pass


@dataclass(frozen=True)
class ImageUpload:
    name: str
    data: bytes
    kind: str = "other"


@dataclass(frozen=True)
class Submission:
    condition: str
    source_type: str
    readings: Mapping[str, Any]
    images: list[ImageUpload] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    notes: str = ""
    test_date: str = ""


def default_workspace(plan: Plan) -> Path:
    return plan.path.parent / "output"


def archive_dir(workspace: Path) -> Path:
    return workspace / "archive"


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """Return (extension, media type) from magic bytes; the client's name and type are not trusted."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data[:2] == b"BM" and data[6:10] == b"\0\0\0\0":
        return "bmp", "image/bmp"
    return None


def parse_reading(spec: Field, raw: Any) -> float | str | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if spec.type == "number":
        if isinstance(raw, str):
            text = unicodedata.normalize("NFKC", raw).strip().replace("−", "-")
            value = float(text) if _NUMBER.fullmatch(text) else math.nan
        elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = float(raw)
        else:
            value = math.nan
        if not math.isfinite(value):
            raise RecordError(f"{spec.label} 不是有效数值：{str(raw)[:40]!r}（只填数字，单位为 {spec.unit or '无'}）")
        return value
    if not isinstance(raw, str) or len(raw) > MAX_TEXT:
        raise RecordError(f"{spec.label} 必须是不超过 {MAX_TEXT} 字符的文本")
    text = raw.strip()
    if spec.type == "choice" and text not in spec.choices:
        raise RecordError(f"{spec.label} 必须是：{' / '.join(spec.choices)}")
    return text


def values_of(record: Mapping[str, Any]) -> dict[str, Any]:
    return {**record["readings"], **{k: d["value"] for k, d in record["derived"].items()}}


def build_record(plan: Plan, sub: Submission, now: datetime) -> dict[str, Any]:
    problems: list[str] = []
    condition = plan.condition(sub.condition)
    if condition is None:
        problems.append(f"未知工况：{sub.condition!r}")
    if sub.source_type not in SOURCE_LABELS:
        problems.append("必须明确选择数据来源 source_type：" + " / ".join(plan.source_types))
    elif sub.source_type not in plan.source_types:
        problems.append("此计划标记为 mock_demo，只能归档 mock_demo 数据")

    specs = {f.key: f for f in plan.fields}
    problems += [f"未定义的字段：{key}" for key in sub.readings if key not in specs]
    readings: dict[str, Any] = {}
    for key, spec in specs.items():
        try:
            value = parse_reading(spec, sub.readings.get(key))
        except RecordError as exc:
            problems.append(exc.message)
            continue
        if value is not None:
            readings[key] = value
        elif spec.required:
            problems.append(f"缺少必填项：{spec.label}")

    try:
        test_date = date.fromisoformat(sub.test_date) if sub.test_date else now.date()
    except ValueError:
        problems.append(f"日期格式应为 YYYY-MM-DD：{sub.test_date[:40]!r}")
        test_date = now.date()
    if len(sub.notes) > MAX_TEXT:
        problems.append(f"备注超过 {MAX_TEXT} 字符")
    tags = list(dict.fromkeys(t.strip() for t in sub.tags if t.strip()))
    if any(len(t) > 40 for t in tags) or len(tags) > 20:
        problems.append("标签最多 20 个，每个不超过 40 字符")
    problems += _image_problems(sub.images)
    if problems:
        raise RecordError("记录未保存，请修正以下问题", problems)

    derived = plan.compute_derived(readings)
    values = {**readings, **{k: d["value"] for k, d in derived.items()}}
    return {
        "schema_version": SCHEMA_VERSION,
        "record_id": "",
        "source_type": sub.source_type,
        "source_label": SOURCE_LABELS[sub.source_type],
        "project": {"id": plan.project_id, "name": plan.project_name},
        "condition": {"id": condition.id, "label": condition.label, "params": condition.params},
        "test_date": test_date.isoformat(),
        "recorded_at": now.isoformat(timespec="seconds"),
        "readings": readings,
        "units": {k: specs[k].unit for k in readings if specs[k].type == "number"},
        "derived": derived,
        "warnings": plan.range_warnings(values),
        "tags": tags,
        "notes": sub.notes.strip(),
        "images": [],
    }


def _image_problems(images: list[ImageUpload]) -> list[str]:
    problems = []
    if len(images) > MAX_IMAGES:
        problems.append(f"每条记录最多 {MAX_IMAGES} 张图片")
    for image in images:
        name = image.name[:80]
        if image.kind not in IMAGE_KINDS:
            problems.append(f"图片类型无效：{image.kind[:40]!r}")
        if len(image.data) > MAX_IMAGE_BYTES:
            problems.append(f"图片过大（上限 {MAX_IMAGE_BYTES // 1024 // 1024} MB）：{name}")
        elif sniff_image(image.data) is None:
            problems.append(f"不支持的图片格式（仅 PNG/JPEG/WebP/GIF/BMP，HEIC 请先转为 JPEG）：{name}")
    return problems


@contextmanager
def _claim_stem(folder: Path, prefix: str) -> Iterator[str]:
    """Reserve the first unused prefix_NNN. The lock file makes this safe across processes."""
    folder.mkdir(parents=True, exist_ok=True)
    number = 0
    while True:
        number += 1
        stem = f"{prefix}_{number:03d}"
        if (folder / f"{stem}.json").exists():
            continue
        lock = folder / f"{stem}.lock"
        try:
            lock.open("x").close()
        except (FileExistsError, PermissionError):
            if not lock.exists() and not (folder / f"{stem}.json").exists():
                raise
            continue
        try:
            if any(p != lock for p in folder.glob(f"{stem}*")):
                continue
            yield stem
            return
        finally:
            lock.unlink()


def save_record(plan: Plan, workspace: Path, sub: Submission, now: datetime | None = None) -> dict[str, Any]:
    record = build_record(plan, sub, now or datetime.now().astimezone())
    folder = archive_dir(workspace)
    prefix = f"{record['test_date']}_{plan.project_id}_{sub.condition}"
    with _claim_stem(folder, prefix) as stem:
        record["record_id"] = stem
        written: list[Path] = []
        try:
            for number, image in enumerate(sub.images, start=1):
                extension, media_type = sniff_image(image.data)
                target = folder / f"{stem}_img{number:02d}.{extension}"
                with target.open("xb") as handle:
                    written.append(target)
                    handle.write(image.data)
                record["images"].append({
                    "file": target.name,
                    "kind": image.kind,
                    "media_type": media_type,
                    "bytes": len(image.data),
                    "sha256": hashlib.sha256(image.data).hexdigest(),
                })
            target = folder / f"{stem}.json"
            text = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False)
            with target.open("x", encoding="utf-8", newline="\n") as handle:
                written.append(target)
                handle.write(text + "\n")
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
    return record


def load_records(plan: Plan, workspace: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Return this project's records plus a list of integrity problems found on disk."""
    folder = archive_dir(workspace)
    records, problems = [], []
    for path in sorted(folder.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["project"]["id"] != plan.project_id:
                continue
            _check_loaded(plan, record, path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            problems.append(f"{path.name} 无法作为有效记录读取，已排除（{type(exc).__name__}: {exc}）")
            continue
        for image in record["images"]:
            target = folder / image["file"]
            if not target.is_file():
                problems.append(f"{path.stem} 的图片缺失：{image['file']}")
            elif hashlib.sha256(target.read_bytes()).hexdigest() != image["sha256"]:
                problems.append(f"{path.stem} 的图片与归档时不一致：{image['file']}")
        for item in plan.derived:
            stored = record["derived"].get(item.key)
            if stored and stored["formula"] != item.formula.text:
                problems.append(f"{path.stem} 的 {item.key} 按旧公式计算（{stored['formula']}），报告沿用归档值")
        records.append(record)
    order = {c.id: i for i, c in enumerate(plan.conditions)}
    records.sort(key=lambda r: (order.get(r["condition"]["id"], len(order)), r["record_id"]))
    return records, problems


def _check_loaded(plan: Plan, record: dict[str, Any], path: Path) -> None:
    if record["schema_version"] != SCHEMA_VERSION:
        raise ValueError("schema_version 不受支持")
    if record["source_type"] not in SOURCE_LABELS:
        raise ValueError("source_type 无效")
    if plan.mock_demo and record["source_type"] != "mock_demo":
        raise ValueError("mock_demo 计划中出现了非 mock_demo 记录")
    if record["record_id"] != path.stem:
        raise ValueError("record_id 与文件名不一致")
    for key in ("condition", "test_date", "recorded_at", "readings", "derived", "warnings", "tags", "notes", "images"):
        record[key]
    record["source_label"] = SOURCE_LABELS[record["source_type"]]
    metrics = {m.key for m in plan.metrics}
    for key, value in values_of(record).items():
        if key in metrics and value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise ValueError(f"{key} 不是数值")
    for image in record["images"]:
        if Path(image["file"]).name != image["file"] or image["kind"] not in IMAGE_KINDS or not image["sha256"]:
            raise ValueError("图片条目无效")
