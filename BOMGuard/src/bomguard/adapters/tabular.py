"""CSV / TSV / XLSX BOM 适配器。"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from pathlib import Path
from typing import Any

from ..model import BomGuardError, Board, Component

_HEADER_SCAN_ROWS = 30
_MAX_RANGE = 500


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _header(text: str) -> str:
    return re.sub(r"[\s_\-./#*:：]+", "", unicodedata.normalize("NFKC", text)).casefold()


def decode_bytes(data: bytes, encoding: str | None) -> str:
    if encoding:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError) as exc:
            raise BomGuardError(f"无法按 input.encoding={encoding} 解码：{exc}") from exc
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    head = data[:2000]
    if b"\0" in head:
        little = head[1::2].count(0) >= head[::2].count(0)
        return data.decode("utf-16-le" if little else "utf-16-be", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # cp1252 的 µ/±/° 后接 ASCII 时常能被误当成 GBK 双字节，先识别这种情况。
    if re.search(rb"\d\s?\xb5[Ff]", data):
        return data.decode("cp1252", errors="replace")
    try:
        return data.decode("gb18030")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _map_header(row: list[str], columns: dict[str, list[str]]) -> dict[str, int]:
    normalized = [_header(cell) for cell in row]
    mapping: dict[str, int] = {}
    for name, aliases in columns.items():
        for alias in aliases:
            key = _header(alias)
            if key and key in normalized:
                mapping[name] = normalized.index(key)
                break
    return mapping


def _find_header(rows: list[list[str]], columns: dict[str, list[str]]) -> tuple[int, dict[str, int]] | None:
    best: tuple[int, dict[str, int]] | None = None
    for index, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        mapping = _map_header(row, columns)
        if "refdes" in mapping and len(mapping) >= 2 and (best is None or len(mapping) > len(best[1])):
            best = (index, mapping)
    return best


def _text_tables(text: str, delimiter: str | None) -> list[tuple[str, list[list[str]]]]:
    tables = []
    for mark in [delimiter] if delimiter else [",", "\t", ";", "|"]:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=mark)
        try:
            tables.append((f"分隔符 {mark!r}", [[_cell(c) for c in row] for row in reader]))
        except csv.Error as exc:
            if delimiter:
                raise BomGuardError(f"CSV 解析失败：{exc}") from exc
    return tables


def _xlsx_tables(data: bytes, sheet: str | None) -> list[tuple[str, list[list[str]]]]:
    import openpyxl

    try:
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise BomGuardError(f"无法读取 Excel 工作簿：{exc}") from exc
    if sheet and sheet not in book.sheetnames:
        raise BomGuardError(f"工作簿中没有工作表 {sheet!r}，现有：{', '.join(book.sheetnames)}")
    sheets = [book[sheet]] if sheet else book.worksheets
    return [(f"工作表 {ws.title}", [[_cell(c) for c in row] for row in ws.iter_rows(values_only=True)]) for ws in sheets]


def split_designators(text: str) -> list[str]:
    result: list[str] = []
    for token in re.split(r"[\s,;，；、]+", text.strip()):
        match = re.fullmatch(r"([A-Za-z]+)(\d+)\s*[-~～]\s*([A-Za-z]+)(\d+)", token)
        if match and match[1].upper() == match[3].upper():
            first, last = int(match[2]), int(match[4])
            if first <= last and last - first < _MAX_RANGE:
                result.extend(f"{match[1]}{number}" for number in range(first, last + 1))
                continue
        if token:
            result.append(token)
    return result


def split_nets(text: str) -> list[str]:
    return [name for name in (part.strip() for part in re.split(r"[,;，；|\n]+", text)) if name]


def is_dnp(cells: dict[str, str], options: dict[str, Any]) -> bool:
    markers = {_header(v) for v in options["dnp_markers"]}
    if cells.get("dnp") and _header(cells["dnp"]) in {_header(v) for v in options["dnp_values"]} | markers:
        return True
    if cells.get("populate") and _header(cells["populate"]) not in {_header(v) for v in options["populate_values"]}:
        return True
    tokens = re.split(r"[\s/,;，；()（）_]+", cells.get("value", ""))
    return any(_header(token) in markers for token in tokens if token)


def load_tabular(path: Path, data: bytes, options: dict[str, Any]) -> Board:
    is_xlsx = data.startswith(b"PK")
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise BomGuardError("不支持旧版二进制 .xls，请在 Excel 中另存为 .xlsx 或 CSV")
    if is_xlsx:
        tables = _xlsx_tables(data, options["sheet"])
    else:
        tables = _text_tables(decode_bytes(data, options["encoding"]), options["delimiter"])

    best = None
    for label, rows in tables:
        header = _find_header(rows, options["columns"])
        if header and (best is None or len(header[1]) > len(best[3])):
            best = (label, rows, header[0], header[1])
    if best is None:
        raise BomGuardError(
            f"{path.name}：前 {_HEADER_SCAN_ROWS} 行没有找到同时含位号列和其他已知列的表头；"
            "可在 rules.yaml 的 input.columns 中补充列名"
        )
    label, rows, header_index, mapping = best

    board = Board(str(path), "Excel BOM" if is_xlsx else "CSV BOM", [])
    if "mpn" not in mapping and "supplier_part" not in mapping:
        board.warnings.append("表头中没有识别到厂家料号或商城编号列；如列名特殊，请配置 input.columns")
    for number, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        cells = {name: row[index] if index < len(row) else "" for name, index in mapping.items()}
        if not any(cells.values()):
            continue
        designators = split_designators(cells.get("refdes", ""))
        source = f"{label} 第 {number} 行"
        quantity = re.fullmatch(r"\d+(?:\.0+)?", cells.get("quantity", ""))
        if designators and quantity and int(float(quantity[0])) != len(designators):
            board.warnings.append(f"{source}：数量 {cells['quantity']} 与位号个数 {len(designators)} 不一致")
        if not designators and not any(cells.get(k) for k in ("value", "package", "mpn", "supplier_part")):
            continue
        for refdes in designators or [""]:
            board.components.append(
                Component(
                    refdes=refdes,
                    **{
                        name: cells.get(name, "")
                        for name in (
                            "value", "package", "mpn", "supplier_part", "manufacturer",
                            "description", "voltage_rating", "current_rating",
                        )
                    },
                    dnp=is_dnp(cells, options),
                    nets=split_nets(cells.get("nets", "")),
                    source=source,
                )
            )
    if not board.components:
        raise BomGuardError(f"{path.name}：找到了表头，但没有任何器件行")
    return board
