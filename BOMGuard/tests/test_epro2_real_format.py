"""按真实立创 EDA Pro 导出的结构手工构造的合成工程（MOCK），不含任何真实工程内容。"""

import io
import json
import struct
import tracemalloc
import zipfile

import pytest
from epro2_fixture import attrs, device, head, row

from bomguard.adapters import epro2, load_board
from bomguard.adapters.tabular import split_designators
from bomguard.cli import main
from bomguard.config import load_rules
from bomguard.model import BomGuardError

OPTIONS = load_rules()["input"]
DEV = "a" * 32


def pad(owner, number, net, ticket=1):
    return row("PAD_NET", json.dumps(["PAD_NET", owner, number, "e1"]), {"partitionId": "", "padNet": net, "padLen": 0}, ticket)


def board_rows(index, title, refdes, extra=()):
    board, sch, page, pcb = (f"{index}{kind}" * 8 for kind in ("a00", "b00", "c00", "d00"))
    return [
        head("BOARD", board), row("META", "META", {"title": title}),
        head("SCH", sch), row("META", "META", {"title": f"SCH {title}", "board": board}),
        head("SCH_PAGE", page), row("META", "META", {"title": "P1", "schematic": sch}),
        row("COMPONENT", "e1", {"partId": "CAP.1", "attrs": {}}), *attrs("e1", {"Designator": refdes, "Device": DEV}),
        *extra,
        head("PCB", pcb), row("META", "META", {"title": "PCB", "board": board}),
        row("COMPONENT", "e5", {"attrs": {"Unique ID": "x"}}), *attrs("e5", {"Designator": refdes, "Device": DEV}),
        pad("e5", "1", "OLD"), pad("e5", "1", f"VIN{index}", 2), pad("e5", "2", "GND"),
    ]


LIBRARY = device(DEV, "CAP", {"Value": "1uF", "Supplier Footprint": "C0805", "Manufacturer Part": "CL21B105KBFNNNE"})


def project(tmp_path, *boards):
    path = tmp_path / "mock.epro2"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project2.json", json.dumps({"title": "MOCK"}))
        archive.writestr("MOCK/mock.epru", "\n".join([*LIBRARY, *(line for rows in boards for line in rows)]))
    return path


def test_pad_nets_are_matched_through_the_encoded_id(tmp_path):
    board = load_board(project(tmp_path, board_rows(1, "主板", "C1")), OPTIONS)
    assert [(c.refdes, c.nets) for c in board.components] == [("C1", ["VIN1", "GND"])]
    assert not any("焊盘网络" in warning for warning in board.warnings)


def test_inline_attrs_are_read_and_attr_rows_win(tmp_path):
    rows = [
        head("PCB", "9" * 32),
        row("COMPONENT", "e5", {"attrs": {"Designator": "C9", "额定电压": "50V", "Value": "2.2uF", "Device": DEV}}),
        *attrs("e5", {"Designator": "C1"}),
    ]
    component = load_board(project(tmp_path, rows), OPTIONS).components[0]
    assert (component.refdes, component.value, component.voltage_rating) == ("C1", "2.2uF", "50V")


def test_several_boards_must_be_chosen(tmp_path, capsys):
    path = project(tmp_path, board_rows(1, "主板", "C1"), board_rows(2, "面板", "C1"))
    assert main(["check", str(path)]) == 2
    message = capsys.readouterr().err
    assert "主板" in message and "面板" in message and "--board" in message
    assert main(["check", str(path), "--board", "面板"]) in (0, 1)
    output = capsys.readouterr().out
    assert "位号重复" not in output and "面板" in output
    board = load_board(path, OPTIONS | {"board": "2A002A00"})
    assert board.components[0].nets == ["VIN2", "GND"]
    with pytest.raises(BomGuardError, match="没有名为"):
        load_board(path, OPTIONS | {"board": "不存在"})


def test_board_option_is_only_for_projects(tmp_path, capsys):
    path = tmp_path / "bom.csv"
    path.write_text("Designator,Value\nR1,1k\n", encoding="utf-8")
    assert main(["check", str(path), "--board", "x"]) == 2
    assert "--board" in capsys.readouterr().err


def test_forged_zip_size_does_not_exhaust_memory(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.epru", b"0" * (64 * 1024 * 1024))
    data = bytearray(buffer.getvalue())
    central = data.index(b"PK\x01\x02")
    data[central + 24:central + 28] = data[22:26] = struct.pack("<I", 10)
    path = tmp_path / "forged.epro2"
    path.write_bytes(data)
    tracemalloc.start()
    with pytest.raises(BomGuardError):
        load_board(path, OPTIONS)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 16 * 1024 * 1024
    monkeypatch.setattr(epro2, "_MAX_BYTES", 100)
    with pytest.raises(BomGuardError, match="已拒绝"):
        load_board(project(tmp_path, board_rows(1, "主板", "C1")), OPTIONS)


@pytest.mark.parametrize(
    ("text", "quantity", "expected"),
    [
        ("R1-4", 4, ["R1", "R2", "R3", "R4"]), ("C01~03, C7", 4, ["C01", "C02", "C03", "C7"]),
        ("J1-2", 1, ["J1-2"]), ("R1-4", None, ["R1-4"]), ("R4-1", 4, ["R4-1"]),
    ],
)
def test_short_range_is_expanded_only_when_quantity_agrees(text, quantity, expected):
    assert split_designators(text, quantity) == expected


def test_cleared_supplier_part_is_not_refilled_from_the_library(tmp_path):
    library = device("b" * 32, "RES", {
        "Value": "68kΩ", "Supplier Part": "C900001", "Manufacturer Part": "0805W8F6802T5E", "LCSC Part Name": "68kΩ ±1% 125mW 厚膜电阻",
    })
    rows = [
        *library, head("SCH_PAGE", "9" * 32),
        row("COMPONENT", "e1", {"partId": "R.1"}), *attrs("e1", {"Designator": "R1", "Device": "b" * 32}),
        row("COMPONENT", "e2", {"partId": "R.1"}),
        *attrs("e2", {"Designator": "R2", "Device": "b" * 32, "Value": "75kΩ", "Supplier Part": ""}),
    ]
    first, second = load_board(project(tmp_path, rows), OPTIONS).components
    assert (first.supplier_part, first.description) == ("C900001", "68kΩ ±1% 125mW 厚膜电阻")
    assert (second.supplier_part, second.value, second.mpn) == ("", "75kΩ", "0805W8F6802T5E")
