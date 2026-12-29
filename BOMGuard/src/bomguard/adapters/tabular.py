"""CSV / TSV / XLSX BOM 适配器。"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..model import BomGuardError, Board, Component, summarize

_HEADER_SCAN_ROWS = 30
_MAX_RANGE = 500
_RATING_UNITS = {"voltage_rating": "V", "current_rating": "A"}
_UNIT_WORDS = (("毫安", "mA"), ("微安", "uA"), ("安培?", "A"), ("千伏", "kV"), ("毫伏", "mV"), ("伏特?", "V"))
_NOTE_UNIT = re.compile(r"(?<![A-Za-z])([pnumkMGPNUK]?)(A|V|F|H|Ω|[Oo]hms?|OHMS?)(?:DC|AC|dc|ac)?(?![A-Za-z])")
_TAIL_UNIT = re.compile(r"[\s_/\-]*([num]A|[mk]V|[pnu]F|[mkM]?Ω)$")


# 字段 → [(列号, 裸数字应补的单位；None 为不可用)]
_Mapping = dict[str, list[tuple[int, str | None]]]


@dataclass
class _Table:
    label: str
    rows: list[list[str]]
    error: str = ""


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _fold(text: str) -> str:
    return re.sub(r"[\s_\-./*:]+", "", unicodedata.normalize("NFKC", text)).casefold()


def _split_header(text: str) -> tuple[str, set[str]]:
    """列名归一化（``#`` 视作 Number，去掉括号注释），并取出其中的单位，如 ``额定电流(mA)`` → mA。"""
    text = unicodedata.normalize("NFKC", text).replace("#", "number").replace("μ", "u")
    for word, unit in _UNIT_WORDS:
        text = re.sub(rf"(?<=[(\[【]){word}(?=[)\]】])", unit, text)
    notes = re.findall(r"[(\[【]([^)\]】]*)[)\]】]", text)
    text = re.sub(r"[(\[【][^)\]】]*[)\]】]", "", text).strip()
    units = {f"{prefix}{unit}" for note in notes for prefix, unit in _NOTE_UNIT.findall(note)}
    if not units and (tail := _TAIL_UNIT.search(text)):
        units, text = {tail[1]}, text[: tail.start()]
    return _fold(text), units


def _header(text: str) -> str:
    return _split_header(text)[0]


def _column_unit(name: str, units: set[str]) -> str | None:
    """该列裸数字应补上的单位；空串表示没有，None 表示单位矛盾或看不懂、整列不可用。"""
    if name == "value":
        unit = next(iter(units)) if len(units) == 1 else ""
        return unit if re.search(r"(?:F|H|Ω|ohms?)$", unit, re.I) else ""
    if name not in _RATING_UNITS or not units:
        return ""
    unit = next(iter(units))
    # 词头大小写常被写错；电流不可能是兆安，按毫安；MV 则毫伏、兆伏都说得通。
    scale = {"A": {"": "", "m": "m", "M": "m", "u": "u", "U": "u", "n": "n", "N": "n"},
             "V": {"": "", "k": "k", "K": "k"}}[_RATING_UNITS[name]]
    if len(units) > 1 or unit[-1] != _RATING_UNITS[name] or unit[:-1] not in scale:
        return None
    return scale[unit[:-1]] + unit[-1]


def decode_bytes(data: bytes, encoding: str | None) -> str:
    if encoding:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError) as exc:
            raise BomGuardError(f"无法按 input.encoding={encoding} 解码：{exc}") from exc
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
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


def _map_header(row: list[str], columns: dict[str, list[str]]) -> _Mapping:
    headers = [_split_header(cell) for cell in row]
    mapping: _Mapping = {}
    for name, aliases in columns.items():
        keys = dict.fromkeys(_header(alias) for alias in aliases)
        found = [
            (index, _column_unit(name, units))
            for key in keys if key for index, (cell, units) in enumerate(headers) if cell == key
        ]
        if found:
            mapping[name] = found
    return mapping


def _find_header(rows: list[list[str]], columns: dict[str, list[str]]) -> tuple[int, _Mapping] | None:
    best: tuple[int, _Mapping] | None = None
    for index, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        mapping = _map_header(row, columns)
        if "refdes" in mapping and len(mapping) >= 2 and (best is None or len(mapping) > len(best[1])):
            best = (index, mapping)
    return best


def _read_csv(text: str, mark: str, strict: bool) -> tuple[list[list[str]], str]:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=mark, strict=strict)
    rows = []
    try:
        rows.extend([_cell(c) for c in row] for row in reader)
    except csv.Error as exc:
        return rows, f"引号不配对或格式错误（读到第 {reader.line_num} 行时发现：{exc}），继续读取会丢失器件，请修正后重试"
    return rows, ""


def _text_tables(text: str, delimiter: str | None) -> list[_Table]:
    tables = []
    for mark in [delimiter] if delimiter else [",", "\t", ";", "|"]:
        rows, error = _read_csv(text, mark, strict=True)
        if error:
            rows, _ = _read_csv(text, mark, strict=False)
        tables.append(_Table(f"分隔符 {mark!r}", rows, error))
    return tables


def _xlsx_tables(data: bytes, sheet: str | None) -> list[_Table]:
    import openpyxl

    try:
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # openpyxl 对损坏文件会抛出多种内部异常
        raise BomGuardError(f"无法读取 Excel 工作簿：{exc}") from exc
    if sheet and sheet not in book.sheetnames:
        raise BomGuardError(f"工作簿中没有工作表 {sheet!r}，现有：{', '.join(book.sheetnames)}")
    sheets = [book[sheet]] if sheet else book.worksheets
    return [_Table(f"工作表 {ws.title}", [[_cell(c) for c in row] for row in ws.iter_rows(values_only=True)]) for ws in sheets]


def _with_unit(cell: str, unit: str | None) -> str:
    return f"{cell}{unit}" if unit and re.fullmatch(r"\d[\d.,]*", cell) else cell


def _expand(prefix: str, first: str, last: str) -> list[str]:
    if not 0 <= int(last) - int(first) < _MAX_RANGE:
        return []
    return [f"{prefix}{number:0{len(first)}d}" for number in range(int(first), int(last) + 1)]


def split_designators(text: str, quantity: int | None = None) -> list[str]:
    result: list[str] = []
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text).replace("～", "~")
    text = re.sub(r"\s*([-~])\s*(?=[A-Za-z]*\d)", r"\1", text)
    text = re.sub(r"(?<![A-Za-z0-9])([A-Za-z]+)(\d+)\s*(?:to|thru|through|至|到|\.{2,}|:)\s*(?=\1\d)", r"\1\2-", text, flags=re.I)
    for token in re.split(r"[\s,;，；、]+", text.strip()):
        if re.fullmatch(r"[A-Za-z]+\d+(?:[/+&|][A-Za-z]+\d+)+", token):
            result.extend(re.split(r"[/+&|]", token))
            continue
        match = re.fullmatch(r"([A-Za-z]+)(\d+)[-~]([A-Za-z]+)(\d+)", token)
        if match and match[1].upper() == match[3].upper():
            expanded = _expand(match[1], match[2], match[4])
            if expanded:
                result.extend(expanded)
                continue
        if token:
            result.append(token)
    # R1-4 也可能是器件的子单元或引脚写法，只有数量列与区间长度吻合才当作区间。
    full: list[str] = []
    for token in result:
        match = re.fullmatch(r"([A-Za-z]+)(\d+)[-~](\d+)", token)
        full.extend((match and _expand(*match.groups())) or [token])
    return full if len(full) == quantity else result


def split_nets(text: str) -> list[str]:
    return [name for name in (part.strip() for part in re.split(r"[,;，；|\n]+", text)) if name]


def is_dnp(refdes: str, value: str, dnp_cells: list[str], populate_cells: list[str],
           options: dict[str, Any], unknown: set[str]) -> bool:
    """判断是否不贴；看不懂的标记按“贴装”处理并记入 unknown，避免器件被悄悄跳过。"""
    words = {
        name: {_fold(text) for text in options[name]}
        for name in ("dnp_values", "not_dnp_values", "populate_values", "not_populate_values",
                     "dnp_markers", "dnp_ambiguous_markers")
    }
    markers, ambiguous = words["dnp_markers"], words["dnp_ambiguous_markers"]
    for cells, negative, positive in (
        (dnp_cells, words["dnp_values"], words["not_dnp_values"]),
        (populate_cells, words["not_populate_values"], words["populate_values"]),
    ):
        for cell in filter(None, cells):
            if _fold(cell) in negative | markers:
                return True
            if _fold(cell) and _fold(cell) not in positive:
                unknown.add(cell)
    tokens = {_fold(token) for token in re.split(r"[\s/,;，；()（）_]+", value) if token}
    if tokens & markers or _fold(value) in ambiguous:
        return True
    prefix = re.match(r"[A-Za-z]*", refdes)[0].upper()
    return prefix in {p.upper() for p in options["dnp_ambiguous_prefixes"]} and bool(tokens & ambiguous)


def flag_warnings(unknown: set[str]) -> list[str]:
    if not unknown:
        return []
    return [f"无法识别的贴装标记，已按贴装处理：{summarize(sorted(unknown))}；可在 input 的 *_values 中补充"]


def load_tabular(path: Path, data: bytes, options: dict[str, Any]) -> Board:
    is_xlsx = data.startswith(b"PK")
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise BomGuardError("不支持旧版二进制 .xls，请在 Excel 中另存为 .xlsx 或 CSV")
    if is_xlsx:
        tables = _xlsx_tables(data, options["sheet"])
    else:
        tables = _text_tables(decode_bytes(data, options["encoding"]), options["delimiter"])

    candidates = [
        (table, *header) for table in tables if (header := _find_header(table.rows, options["columns"]))
    ]
    if not candidates:
        raise BomGuardError(
            f"{path.name}：前 {_HEADER_SCAN_ROWS} 行没有找到同时含位号列和其他已知列的表头；"
            "可在 rules.yaml 的 input.columns 中补充列名"
        )
    table, header_index, mapping = max(candidates, key=lambda item: len(item[2]))
    if table.error:
        raise BomGuardError(f"{path.name}：{table.error}")

    board = Board(str(path), "Excel BOM" if is_xlsx else "CSV BOM", [])
    if is_xlsx:
        others = [other.label for other, *_ in candidates if other is not table]
        if others:
            board.warnings.append(
                f"只读取了{table.label}；{'、'.join(others)} 也有 BOM 表头但未读取，请用 input.sheet 指定后分别检查"
            )
    if "mpn" not in mapping and "supplier_part" not in mapping:
        board.warnings.append("表头中没有识别到厂家料号或商城编号列；如列名特殊，请配置 input.columns")
    unusable = [table.rows[header_index][i] for found in mapping.values() for i, unit in found if unit is None]
    if unusable:
        board.warnings.append(f"列 {summarize(unusable)} 的单位矛盾或无法识别，未使用该列")
    unknown_flags: set[str] = set()
    for number, row in enumerate(table.rows[header_index + 1 :], start=header_index + 2):
        columns = {
            name: [_with_unit(row[i], unit) for i, unit in found if i < len(row) and unit is not None]
            for name, found in mapping.items()
        }
        cells = {name: next(filter(None, values), "") for name, values in columns.items()}
        if not any(cells.values()):
            continue
        source = f"{table.label} 第 {number} 行"
        match = re.fullmatch(r"\d{1,9}(?:\.0+)?", cells.get("quantity", ""))
        quantity = int(float(match[0])) if match else None
        designators = split_designators(cells.get("refdes", ""), quantity)
        if designators and quantity and quantity != len(designators):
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
                    dnp=is_dnp(refdes, cells.get("value", ""), columns.get("dnp", []), columns.get("populate", []),
                               options, unknown_flags),
                    nets=split_nets(cells.get("nets", "")),
                    source=source,
                )
            )
    board.warnings += flag_warnings(unknown_flags)
    if not board.components:
        raise BomGuardError(f"{path.name}：找到了表头，但没有任何器件行")
    return board
