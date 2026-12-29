"""立创 EDA Pro ``.epro2`` 工程适配器（实验性）。

ZIP 内含 ``project2.json`` 与若干 ``.epru`` 日志流，每行是 ``{"type","id","ticket"}||{载荷}|``，
``DOCHEAD`` 行开始一个新文档；归属关系为 ``SCH_PAGE → SCH → BOARD ← PCB``，写在各自的 META 中。
结构按公开资料和少量真实导出文件归纳，没有官方规范原文可对照，因此凡是拿不准的内容都写入
``Board.warnings``，不静默丢弃。
"""

from __future__ import annotations

import io
import json
import re
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..model import BomGuardError, Board, Component, natural_key, summarize
from .tabular import flag_warnings, is_dnp

_MAX_BYTES = 512 * 1024 * 1024
_DECODER = json.JSONDecoder()
_UUID = re.compile(r"[0-9a-f]{16,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


@dataclass
class _Document:
    kind: str
    uuid: str
    rows: dict[tuple, tuple[float, Any]] = field(default_factory=dict)

    def of(self, row_type: str) -> list[tuple[str, dict[str, Any]]]:
        return [
            (key[1], payload) for key, (_, payload) in self.rows.items()
            if key[0] == row_type and isinstance(payload, dict)
        ]


@dataclass
class _Library:
    titles: dict[str, str] = field(default_factory=dict)
    attributes: dict[str, dict[str, str]] = field(default_factory=dict)

    def add(self, uuid: str, entry: dict[str, Any]) -> None:
        for key in ("display_title", "displayTitle", "title", "name"):
            if isinstance(entry.get(key), str) and entry[key]:
                self.titles.setdefault(uuid, entry[key])
                break
        if isinstance(entry.get("attributes"), dict):
            self.attributes.setdefault(uuid, {}).update({str(k): _text(v) for k, v in entry["attributes"].items()})

    def scan(self, node: Any, key: str = "") -> None:
        if isinstance(node, dict):
            uuid = node.get("uuid") if isinstance(node.get("uuid"), str) else key
            if uuid and _UUID.fullmatch(uuid):
                self.add(uuid, node)
            for child_key, child in node.items():
                self.scan(child, str(child_key))
        elif isinstance(node, list):
            for child in node:
                self.scan(child)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).strip()


def _parse_row(line: str) -> tuple[dict[str, Any], Any] | None:
    try:
        header, end = _DECODER.raw_decode(line)
        rest = line[end:].lstrip()
        if not isinstance(header, dict) or not isinstance(header.get("type"), str) or not rest.startswith("||"):
            return None
        rest = rest[2:].strip()
        return header, _DECODER.raw_decode(rest)[0] if rest not in ("", "|") else None
    except (json.JSONDecodeError, RecursionError):
        return None


class _Reader:
    def __init__(self) -> None:
        self.documents: list[_Document] = []
        self.issues: Counter[str] = Counter()
        self.unknown_flags: set[str] = set()

    def read(self, text: str) -> None:
        current: _Document | None = None
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            parsed = _parse_row(line)
            if parsed is None:
                self.issues["行无法解析，已跳过"] += 1
                continue
            header, payload = parsed
            if header["type"] == "DOCHEAD":
                head = payload if isinstance(payload, dict) else {}
                current = _Document(_text(head.get("docType")).upper(), _text(head.get("uuid")))
                self.documents.append(current)
            elif header["type"] == "DELETE_DOC":
                if current and (not isinstance(payload, dict) or payload.get("isDelete", True)):
                    self.issues["个文档带删除标记，已忽略其内容"] += 1
                    current.kind = "DELETED"
            elif current is None:
                self.issues["行出现在文档头之前，已跳过"] += 1
            else:
                self._store(current, header, payload)

    def _store(self, document: _Document, header: dict[str, Any], payload: Any) -> None:
        key: tuple = (header["type"], _text(header.get("id")))
        if header["type"] == "PAD_NET" and isinstance(payload, dict):
            # 同一器件的各焊盘共用一个 id，需要连同焊盘号区分。
            key += (_text(payload.get("padNum")), _text(payload.get("padId")))
            # 真实导出把归属写在 id 里：["PAD_NET", 器件 id, 焊盘号, 焊盘 id]
            try:
                encoded = json.loads(key[1])
            except (json.JSONDecodeError, RecursionError):
                encoded = None
            if isinstance(encoded, list) and len(encoded) >= 3:
                key = (key[0], *map(_text, encoded[1:]))
        ticket = header.get("ticket")
        ticket = float(ticket) if isinstance(ticket, (int, float)) else 0.0
        previous = document.rows.get(key)
        if previous and previous[0] > ticket:
            return
        if previous and previous[0] == ticket and previous[1] != payload:
            self.issues["处记录的 ticket 相同但内容不同，采用了靠后的一条"] += 1
        document.rows[key] = (ticket, payload)

    def count_deleted(self) -> None:
        for document in self.documents:
            for key, (_, payload) in document.rows.items():
                if key[0] in ("COMPONENT", "ATTR") and not isinstance(payload, dict):
                    self.issues["条器件/属性记录载荷为空，按已删除处理"] += 1


def _resolve(value: str, attributes: dict[str, str], depth: int = 0) -> str:
    """展开 ``={属性名}`` 形式的引用。"""
    if not value.startswith("=") or depth > 5:
        return value
    return re.sub(
        r"\{([^{}]+)\}", lambda m: _resolve(attributes.get(m.group(1).strip(), ""), attributes, depth + 1), value[1:]
    ).strip()


def _pick(attributes: dict[str, str], names: list[str]) -> str:
    folded = {key.casefold(): value for key, value in attributes.items()}
    for name in names:
        value = _resolve(folded.get(name.casefold(), ""), attributes)
        if value:
            return value
    return ""


def _instances(document: _Document) -> list[tuple[str, dict[str, Any], dict[str, str]]]:
    """返回 (记录 id, 载荷, 属性)；独立的 ATTR 记录优先于器件内嵌的属性。"""
    attributes: dict[str, dict[str, str]] = {}
    for _, payload in document.of("ATTR"):
        attributes.setdefault(_text(payload.get("parentId")), {})[_text(payload.get("key"))] = _text(payload.get("value"))

    result = []
    for row_id, payload in document.of("COMPONENT"):
        own: dict[str, str] = {}
        for name in ("attributes", "attrs"):
            if isinstance(payload.get(name), dict):
                own.update({str(k): _text(v) for k, v in payload[name].items()})
        result.append((row_id, payload, own | attributes.get(row_id, {})))
    return result


def _components(document: _Document, library: _Library, options: dict[str, Any], reader: _Reader) -> list[tuple]:
    """返回 (记录 id, 器件, 合并依据) 列表。"""
    names = options["epro2_attributes"]
    result = []
    for row_id, payload, own in _instances(document):
        refdes = _pick(own, names["refdes"])
        if not refdes:
            reader.issues["个图元没有位号（图框、电源符号等），未计入器件"] += 1
            continue
        device = _pick(own, names["device"])
        inherited = library.attributes.get(device, {})
        order_names = {name.casefold() for name in names["supplier_part"]}
        if any(key.casefold() in order_names and not value for key, value in own.items()):
            # 改值后在图上清空商城编号是有意为之，不能再用器件库里的旧编号填回去。
            inherited = {key: value for key, value in inherited.items() if key.casefold() not in order_names}
        merged = inherited | {key: value for key, value in own.items() if value}
        footprint = _pick(merged, names["footprint"])
        package = library.titles.get(footprint, footprint)
        if _UUID.fullmatch(package):
            fallback = _pick(merged, names["package_fallback"])
            reader.issues["个器件的封装 UUID 找不到名称" + ("，改用供应商封装字段" if fallback else "")] += 1
            package = fallback or f"未解析封装 {package}"
        cells = {name: _pick(merged, names[name]) for name in (
            "value", "mpn", "supplier_part", "manufacturer", "description",
            "voltage_rating", "current_rating", "dnp", "populate",
        )}
        dnp = is_dnp(refdes, cells["value"], [cells.pop("dnp")], [cells.pop("populate")], options, reader.unknown_flags)
        component = Component(
            refdes=refdes, package=package or _pick(merged, names["package_fallback"]), dnp=dnp,
            source=f"{document.kind} {document.uuid[:8]} 图元 {row_id}", **cells,
        )
        result.append((row_id, component, (device, _text(payload.get("partId")))))
    return result


def _merge_units(items: list[tuple]) -> list[Component]:
    """同一器件的多个子部件（同 Device、不同 partId）合并；其余重复保留给 R2 报告。"""
    result: list[Component] = []
    seen: dict[tuple[str, str], tuple[Component, set[str]]] = {}
    for _, component, (device, part) in items:
        key = (component.refdes.upper(), device)
        if device and part and key in seen and part not in seen[key][1]:
            seen[key][1].add(part)
            continue
        seen.setdefault(key, (component, {part}))
        result.append(component)
    return result


def _select_board(path: Path, documents: list[_Document], options: dict[str, Any]) -> tuple[str, list[_Document]]:
    """一个工程可含多块板，各板位号互相独立，混在一起检查会得到错误结论。"""
    by_uuid = {document.uuid: document for document in documents if document.uuid}

    def meta(document: _Document | None, key: str) -> str:
        return next((_text(p[key]) for _, p in document.of("META") if p.get(key)), "") if document else ""

    groups: dict[str, list[_Document]] = {}
    for document in documents:
        if document.kind == "SCH_PAGE":
            groups.setdefault(meta(by_uuid.get(meta(document, "schematic")), "board"), []).append(document)
        elif document.kind == "PCB":
            groups.setdefault(meta(document, "board"), []).append(document)

    names = options["epro2_attributes"]["refdes"]
    boards = []
    for uuid, members in groups.items():
        count = len({_pick(own, names).upper() for d in members for _, _, own in _instances(d)} - {""})
        if count:
            boards.append((uuid, meta(by_uuid.get(uuid), "title") or "未归属板卡", count, members))
    listing = "、".join(f"{title}（{count} 个位号，编号 {uuid[:8] or '无'}）" for uuid, title, count, _ in boards)
    wanted = (options["board"] or "").strip().casefold()
    if wanted:
        found = [b for b in boards if b[1].casefold() == wanted or (len(wanted) >= 8 and b[0].casefold().startswith(wanted))]
        if len(found) != 1:
            problem = "没有名为" if not found else "有多块板名为"
            raise BomGuardError(f"{path.name}：{problem} {options['board']!r} 的板卡，可选：{listing or '无'}")
        return found[0][1], found[0][3]
    if len(boards) > 1:
        raise BomGuardError(f"{path.name} 含 {len(boards)} 块板，请用 --board 指定名称或编号，逐块检查：{listing}")
    return (boards[0][1], boards[0][3]) if boards and boards[0][0] else ("", [d for g in groups.values() for d in g])


def _read_limited(path: Path, archive: zipfile.ZipFile, info: zipfile.ZipInfo, budget: int) -> bytes:
    """分块解压：ZIP 头里声明的大小可以伪造，不能据此判断是否安全。"""
    data = bytearray()
    with archive.open(info) as stream:
        while chunk := stream.read(1 << 20):
            data += chunk
            if len(data) > budget:
                raise BomGuardError(f"{path.name}：解压后超过 {_MAX_BYTES // 1024 ** 2} MB，已拒绝读取")
    return bytes(data)


def _read_archive(path: Path, data: bytes) -> tuple[_Reader, _Library]:
    reader, library = _Reader(), _Library()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = [info for info in archive.infolist() if not info.is_dir()]
        streams = [info for info in entries if info.filename.lower().endswith(".epru")]
        if not streams:
            old = any(info.filename.rsplit("/", 1)[-1] == "project.json" for info in entries)
            hint = "这像是旧版 .epro 工程，内部格式不同；" if old else ""
            raise BomGuardError(f"{path.name}：压缩包内没有 .epru 文档流。{hint}请在立创 EDA 中导出 BOM（CSV/XLSX）后检查")
        manifests = [info for info in entries if info.filename.rsplit("/", 1)[-1] == "project2.json"]
        budget = _MAX_BYTES
        try:
            for info in manifests + streams:
                data = _read_limited(path, archive, info, budget)
                budget -= len(data)
                text = data.decode("utf-8-sig")
                if info in manifests:
                    library.scan(json.loads(text))
                else:
                    reader.read(text)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise BomGuardError(f"{path.name}：{info.filename} 不是可识别的文本格式：{exc}") from exc
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError) as exc:
            raise BomGuardError(f"{path.name}：无法解压 {info.filename}：{exc}") from exc
    return reader, library


def load_epro2(path: Path, data: bytes, options: dict[str, Any]) -> Board:
    reader, library = _read_archive(path, data)
    if not reader.documents:
        raise BomGuardError(f"{path.name}：.epru 中没有 DOCHEAD 文档头，格式无法识别；请改用导出的 BOM")
    reader.count_deleted()
    for document in reader.documents:
        if document.uuid:
            for _, meta in document.of("META"):
                library.add(document.uuid, meta)
            if document.kind == "DEVICE":
                own = {_text(p.get("key")): _text(p.get("value")) for _, p in document.of("ATTR")}
                library.attributes.setdefault(document.uuid, {}).update(own)

    board_name, documents = _select_board(path, reader.documents, options)
    schematic, layout = [], []
    nets: dict[str, list[str]] = {}
    for document in documents:
        if document.kind == "SCH_PAGE":
            schematic += _components(document, library, options, reader)
        elif document.kind == "PCB":
            placed = _components(document, library, options, reader)
            layout += placed
            by_id = {row_id: component for row_id, component, _ in placed}
            for row_id, payload in document.of("PAD_NET"):
                name = _text(payload.get("padNet"))
                if row_id not in by_id:
                    reader.issues["条焊盘网络找不到所属器件"] += 1
                elif name and name not in nets.setdefault(by_id[row_id].refdes.upper(), []):
                    nets[by_id[row_id].refdes.upper()].append(name)

    components = _merge_units(schematic or layout)
    if not components:
        kinds = "、".join(sorted({d.kind or "（空）" for d in reader.documents}))
        raise BomGuardError(f"{path.name}：没有读到任何带位号的器件（文档类型：{kinds}）；请改用导出的 BOM")
    for component in components:
        component.nets = nets.get(component.refdes.upper(), [])

    warnings = ["立创 EDA Pro 工程读取为实验性功能；请与官方导出的 BOM 核对器件数量"]
    if not schematic:
        warnings.append("没有读到原理图器件，改用 PCB 中的器件信息")
    if schematic and layout:
        drawn, placed = ({c.refdes.upper(): c.refdes for _, c, _ in items} for items in (schematic, layout))
        for label, names in (("只在 PCB 中存在，未检查", placed.keys() - drawn.keys()),
                             ("只在原理图中存在", drawn.keys() - placed.keys())):
            if names:
                warnings.append(f"{len(names)} 个位号{label}：{summarize(sorted(names, key=natural_key))}")
    warnings += flag_warnings(reader.unknown_flags)
    if not nets:
        warnings.append("没有读到焊盘网络（PAD_NET），R3 只能使用 rails.yaml 中按位号声明的数据")
    warnings += [f"{count} {text}" for text, count in reader.issues.items()]
    return Board(str(path), "立创 EDA Pro 工程" + (f"，板卡 {board_name}" if board_name else ""), components, warnings)
