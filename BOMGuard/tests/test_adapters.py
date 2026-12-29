import json
import zipfile

import openpyxl
import pytest
from epro2_fixture import DEV_R, attrs, default_rows, head, row, write_epro2

from bomguard.adapters import load_board
from bomguard.adapters.tabular import split_designators
from bomguard.config import load_rules
from bomguard.model import BomGuardError

OPTIONS = load_rules()["input"]


def load_text(tmp_path, text, encoding="utf-8", options=OPTIONS):
    path = tmp_path / "bom.csv"
    path.write_bytes(text.encode(encoding))
    return load_board(path, options)


def test_split_designators():
    assert split_designators("R1, R2;R5-R7 C1、C2") == ["R1", "R2", "R5", "R6", "R7", "C1", "C2"]
    assert split_designators("J1-2, R9-R3, R1-C4") == ["J1-2", "R9-R3", "R1-C4"]


@pytest.mark.parametrize(
    ("header", "row_text"),
    [
        ("Comment,Description,Designator,Footprint,LibRef,Quantity,Manufacturer Part Number 1,Supplier Part Number 1",
         "10k,RES,R1,R0603,RES,1,M1,C1000"),
        ("Reference,Qty,Value,DNP,Footprint,MPN,LCSC Part #", "R1,1,10k,,Resistor_SMD:R0603,M1,C1000"),
        ("ID\tName\tDesignator\tFootprint\tQuantity\tManufacturer Part\tManufacturer\tSupplier\tSupplier Part",
         "1\t10k\tR1\tR0603\t1\tM1\tX\tLCSC\tC1000"),
        ("序号;位号;标称值;封装;数量;厂家料号;商城编号", "1;R1;10k;R0603;1;M1;C1000"),
    ],
    ids=["altium", "kicad", "easyeda", "chinese"],
)
def test_common_headers(tmp_path, header, row_text):
    component = load_text(tmp_path, f"{header}\n{row_text}\n").components[0]
    assert (component.refdes, component.value, component.mpn, component.supplier_part) == ("R1", "10k", "M1", "C1000")
    assert component.package.endswith("R0603")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "gb18030"])
def test_encodings(tmp_path, encoding):
    board = load_text(tmp_path, "位号\t标称值\t封装\nR1\t4.7kΩ\tR0805\n", encoding)
    assert board.components[0].value == "4.7kΩ"


def test_cp1252_micro_sign(tmp_path):
    board = load_text(tmp_path, "Designator,Comment,Footprint\nC1,1µF,C0805\n", "cp1252")
    assert board.components[0].value == "1µF"


def test_preamble_rows_quoted_groups_and_quantity_warning(tmp_path):
    board = load_text(tmp_path, 'Report,,\n,,\nReference,Value,Footprint,Qty\n"R1, R2",10k,R0603,3\n')
    assert [c.refdes for c in board.components] == ["R1", "R2"]
    assert any("数量 3" in warning for warning in board.warnings)


def test_not_fitted_quantity_zero_is_not_a_mismatch(tmp_path):
    board = load_text(tmp_path, "Designator,Comment,MPN,Quantity,Fitted\nR1,10k,M,0,Not Fitted\n")
    assert board.components[0].dnp and not board.warnings


def test_column_override(tmp_path):
    from bomguard.config import _merge

    text = "Tag,Nominal,Case\nR1,10k,R0603\n"
    with pytest.raises(BomGuardError, match="表头"):
        load_text(tmp_path, text)
    options = _merge(OPTIONS, {"columns": {"refdes": ["Tag"], "value": ["Nominal"], "package": ["Case"]}}, "input")
    component = load_text(tmp_path, text, options=options).components[0]
    assert (component.refdes, component.value, component.package) == ("R1", "10k", "R0603")


@pytest.mark.parametrize(
    ("header", "cell", "expected"),
    [("DNP", "DNP", True), ("DNP", "", False), ("DNP", "0", False), ("Exclude from BOM", "Excluded from BOM", True),
     ("Fitted", "0", True), ("Fitted", "Yes", False), ("Fitted", "", False), ("Datasheet", "NC", False)],
)
def test_dnp_columns(tmp_path, header, cell, expected):
    board = load_text(tmp_path, f"Reference,Value,{header}\nR1,10k,{cell}\n")
    assert board.components[0].dnp is expected


def test_dnp_marker_in_value(tmp_path):
    board = load_text(tmp_path, "Reference,Value,Footprint\nR1,DNP_10k,R0603\nR2,10k/NC,R0603\nU1,NCP1117,SOT\n")
    assert [c.dnp for c in board.components] == [True, True, False]


def test_xlsx_picks_the_bom_sheet(tmp_path):
    book = openpyxl.Workbook()
    book.active.append(["说明"])
    sheet = book.create_sheet("BOM")
    sheet.append(["Designator", "Value", "Footprint", "Quantity"])
    sheet.append(["R1", 100, "R0603", 1])
    path = tmp_path / "bom.xlsx"
    book.save(path)
    board = load_board(path, OPTIONS)
    assert board.format == "Excel BOM"
    assert board.components[0].value == "100"


@pytest.mark.parametrize(
    ("data", "message"),
    [(b"", "空文件"), (b"PK\x03\x04broken", "压缩包"), (b"\xd0\xcf\x11\xe0rest", "xls"),
     (b"a,b\n1,2\n", "表头"), (b"Designator,Value\n", "没有任何器件")],
)
def test_bad_files_are_reported(tmp_path, data, message):
    path = tmp_path / "bad.bin"
    path.write_bytes(data)
    with pytest.raises(BomGuardError, match=message):
        load_board(path, OPTIONS)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_epro2_components(tmp_path, newline):
    board = load_board(write_epro2(tmp_path / "mock.epro2", newline=newline), OPTIONS)
    parts = {c.refdes: c for c in board.components}
    assert sorted(parts) == ["C1", "R1", "R2", "U1"]
    assert len(board.components) == 4
    assert (parts["R1"].value, parts["R1"].package) == ("4.7kΩ", "R0805")
    assert (parts["R1"].mpn, parts["R1"].supplier_part) == ("0805W8F4701T5E", "C300001")
    assert parts["R2"].value == "10kΩ || 备用"
    assert (parts["U1"].value, parts["U1"].package) == ("SYNTH-DUAL", "SOIC-8")
    assert parts["C1"].nets == ["VIN_24V", "GND"]
    assert parts["R1"].nets == ["+5V"]
    text = "\n".join(board.warnings)
    assert "实验性" in text and "已删除" in text and "没有位号" in text


def test_epro2_duplicate_part_is_kept_for_r2(tmp_path):
    rows = [*default_rows(), head("SCH_PAGE", "9" * 32), row("COMPONENT", "x1", {"partId": "RES.1"}),
            *attrs("x1", {"Designator": "R1", "Device": DEV_R})]
    board = load_board(write_epro2(tmp_path / "dup.epro2", rows), OPTIONS)
    assert [c.refdes for c in board.components].count("R1") == 2


def test_epro2_reports_what_it_cannot_read(tmp_path):
    rows = [head("SCH_PAGE", "9" * 32), "not json", row("COMPONENT", "x1", {}),
            *attrs("x1", {"Designator": "R1", "Footprint": "7" * 32, "Add into BOM": "no"})]
    board = load_board(write_epro2(tmp_path / "odd.epro2", rows), OPTIONS)
    assert board.components[0].package.startswith("未解析封装")
    assert board.components[0].dnp is True
    assert any("无法解析" in warning for warning in board.warnings)


def test_epro2_without_components_is_an_error(tmp_path):
    with pytest.raises(BomGuardError, match="没有读到任何带位号的器件"):
        load_board(write_epro2(tmp_path / "none.epro2", [head("SCH_PAGE", "9" * 32)]), OPTIONS)
    with pytest.raises(BomGuardError, match="DOCHEAD"):
        load_board(write_epro2(tmp_path / "nohead.epro2", ["garbage"]), OPTIONS)


def test_old_epro_gets_a_clear_message(tmp_path):
    path = tmp_path / "old.epro"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps({}))
    with pytest.raises(BomGuardError, match="旧版 .epro"):
        load_board(path, OPTIONS)
