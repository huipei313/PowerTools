"""Validate submissions and archive them as uniquely named JSON + image files."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import unicodedata
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import BenchLogError
from .plan import SOURCE_LABELS, Field, Plan, evaluation_order, normal_unit

SCHEMA_VERSION = 1
MAX_IMAGES = 12
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_TEXT = 4000
IMAGE_KINDS = {"scope": "示波器/仪器截图", "photo": "实物照片", "other": "其他"}

_RECORD_TYPES = {
    "record_id": str, "source_type": str,
    "condition": dict, "test_date": str, "recorded_at": str, "readings": dict, "units": dict, "derived": dict,
    "warnings": list, "tags": list, "notes": str, "images": list,
}
_RECORD_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_.+_\d{3,}")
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
            try:
                value = float(raw)
            except OverflowError:
                value = math.nan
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
        problems.append("请先选择一个测试工况" if not sub.condition else f"未知工况：{sub.condition!r}")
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
            lock.unlink(missing_ok=True)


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
            # The JSON appears last and in one step, so an interrupted save never leaves half a record.
            partial = folder / f"{stem}.json.tmp"
            with partial.open("x", encoding="utf-8", newline="\n") as handle:
                written.append(partial)
                handle.write(text + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            partial.rename(target)
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
    return record


def discard_record(workspace: Path, record: Mapping[str, Any]) -> None:
    """Undo a save_record from the same batch."""
    folder = archive_dir(workspace)
    for name in (f"{record['record_id']}.json", *(image["file"] for image in record["images"])):
        (folder / name).unlink(missing_ok=True)


def load_records(
    plan: Plan, workspace: Path, verify_images: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return this project's records plus the integrity problems and plan drift found.

    `verify_images=False` skips re-hashing every archived image.
    """
    folder = archive_dir(workspace)
    records, problems = [], []
    for path in sorted(folder.glob("*.json")):
        record = None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(record["project"]["id"], str):
                raise RecordError("project.id 无效")
            if record["project"]["id"] != plan.project_id:
                continue
            _check_loaded(plan, record, path)
        except (RecordError, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            claims_record = isinstance(record, dict) and "record_id" in record
            if not claims_record and not _RECORD_NAME.fullmatch(path.stem):
                problems.append(f"{path.name} 不是 BenchLog 记录，已忽略")
                continue
            problems.append(f"{path.stem} 未计入报告，其他记录不受影响。原因：{_damage_reason(exc)}。"
                            "请勿直接删除，先备份该 JSON 再修正")
            continue
        for image in record["images"]:
            target = folder / image["file"]
            try:
                if not target.is_file():
                    problems.append(f"{path.stem} 的图片缺失：{image['file']}")
                elif verify_images and hashlib.sha256(target.read_bytes()).hexdigest() != image["sha256"]:
                    problems.append(f"{path.stem} 的图片与归档时不一致：{image['file']}")
            except OSError as exc:
                problems.append(f"{path.stem} 的图片无法读取，未能核对：{image['file']}（{exc.strerror}）")
        problems += _plan_drift(plan, record)
        for item in plan.derived:
            stored = record["derived"].get(item.key)
            if stored and stored["formula"] != item.formula.text:
                problems.append(f"{path.stem} 的 {item.key} 按旧公式计算（{stored['formula']}），报告沿用归档值")
        records.append(record)
    order = {c.id: i for i, c in enumerate(plan.conditions)}
    records.sort(key=lambda r: (order.get(r["condition"]["id"], len(order)), r["record_id"]))
    return records, problems


def _damage_reason(exc: Exception) -> str:
    # str(OSError) contains the full local path, which must not end up in a shared report.
    if isinstance(exc, OSError):
        return f"文件无法读取（{exc.strerror}）"
    if isinstance(exc, RecordError):
        return exc.message
    if isinstance(exc, UnicodeError):
        return "含无效字符，不是有效的 UTF-8"
    if isinstance(exc, KeyError):
        return f"缺少 {exc}"
    if isinstance(exc, (ValueError, RecursionError)):
        return "不是有效的 JSON"
    return "结构不正确"


def _finite(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def matches_plan_condition(plan: Plan, record: Mapping[str, Any]) -> bool:
    """False when the condition was removed or redefined, so baselines no longer apply to the record."""
    return not _condition_changes(plan, record)


def _condition_changes(plan: Plan, record: Mapping[str, Any]) -> list[str]:
    current = plan.condition(record["condition"]["id"])
    if current is None:
        return ["该工况已从计划中删除"]
    old, new = record["condition"]["params"], current.params
    changes = []
    for key in dict.fromkeys((*old, *new)):
        if key not in old:
            changes.append(f"{key} 归档时未记录，计划现为 {new[key]:g}")
        elif key not in new:
            changes.append(f"{key} 归档时为 {old[key]:g}，计划已删除")
        elif not math.isclose(old[key], new[key], rel_tol=1e-9, abs_tol=1e-12):
            changes.append(f"{key} 归档时为 {old[key]:g}，计划现为 {new[key]:g}")
    return changes


def _plan_drift(plan: Plan, record: dict[str, Any]) -> list[str]:
    """Describe plan edits made after archiving; values whose unit changed are dropped from `record`."""
    name = record["record_id"]
    problems = []
    changes = _condition_changes(plan, record)
    if changes:
        problems.append(f"{name} 的工况 {record['condition']['id']} 与计划不一致（{'；'.join(changes)}），不参与基准对比和图表")
    units = {m.key: m.unit for m in plan.metrics}
    stored = {**record["units"], **{k: d["unit"] for k, d in record["derived"].items()}}
    changed = {k for k, unit in stored.items() if k in units and normal_unit(unit) != normal_unit(units[k])}
    if changed:
        detail = "，".join(f"{k} 由 {stored[k] or '无'} 改为 {units[k] or '无'}" for k in stored if k in changed)
        for item in evaluation_order(plan.derived):
            if item.formula.names & changed:
                changed.add(item.key)
        for key in changed:
            record["readings"].pop(key, None)
            record["derived"].pop(key, None)
        problems.append(f"{name} 归档后计划单位有变（{detail}），已略去：{', '.join(k for k in units if k in changed)}")
    retyped = [k for k, v in record["readings"].items() if k in units and isinstance(v, str)]
    if retyped:
        for key in retyped:
            del record["readings"][key]
        problems.append(f"{name} 的 {', '.join(retyped)} 归档时是文本，计划已改为数值，已略去")
    known = {f.key for f in plan.fields} | units.keys()
    removed = [key for key in (*record["readings"], *record["derived"]) if key not in known]
    if removed:
        problems.append(f"{name} 含计划中已删除的字段，报告未显示：{', '.join(removed)}")
    return problems


def _check_loaded(plan: Plan, record: dict[str, Any], path: Path) -> None:
    """Reject anything the report code could trip over, so one bad file never affects the others."""

    def need(ok: bool, message: str) -> None:
        if not ok:
            raise RecordError(message)

    need(record["schema_version"] == SCHEMA_VERSION, "schema_version 不受支持")
    for key, kind in _RECORD_TYPES.items():
        need(isinstance(record[key], kind), f"{key} 类型错误")
    json.dumps(record, ensure_ascii=False).encode("utf-8")
    need(record["source_type"] in SOURCE_LABELS, "source_type 无效")
    need(not plan.mock_demo or record["source_type"] == "mock_demo",
         f"计划标记为 mock_demo，而该记录来源是 {record['source_type']}；记录本身没有损坏，请检查计划设置或换用其他 workspace")
    need(record["record_id"] == path.stem, "record_id 与文件名不一致")
    record["source_label"] = SOURCE_LABELS[record["source_type"]]

    condition = record["condition"]
    need(isinstance(condition["id"], str) and isinstance(condition["label"], str), "condition 无效")
    need(isinstance(condition["params"], dict) and all(map(_finite, condition["params"].values())), "工况参数无效")
    for key in ("warnings", "tags"):
        need(all(isinstance(text, str) for text in record[key]), f"{key} 只能包含字符串")
    need(all(isinstance(unit, str) for unit in record["units"].values()), "units 只能包含字符串")

    for key, value in record["readings"].items():
        need(_finite(value) if key in record["units"] else isinstance(value, str), f"读数 {key} 无效")
    for key, item in record["derived"].items():
        need(
            isinstance(item["unit"], str) and isinstance(item["formula"], str)
            and (item["value"] is None or _finite(item["value"])) and isinstance(item["error"], str | None),
            f"派生量 {key} 无效",
        )
    for image in record["images"]:
        need(all(isinstance(image[key], str) for key in ("file", "kind", "sha256")), "图片条目无效")
        need(Path(image["file"]).name == image["file"] and image["kind"] in IMAGE_KINDS, "图片条目无效")
