"""生成最小的合成 .epro2 压缩包（MOCK，按公开资料描述手工构造，不是立创 EDA 的真实导出）。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

DEV_R, DEV_C, DEV_U = "a" * 32, "b" * 32, "c" * 32
FP_R, FP_C, FP_U = "1" * 32, "2" * 32, "3" * 32


def row(kind: str, row_id: str | None, payload, ticket: int = 1) -> str:
    header = {"type": kind}
    if row_id is not None:
        header |= {"id": row_id, "ticket": ticket}
    return f"{json.dumps(header)}||{json.dumps(payload, ensure_ascii=False)}|"


def head(kind: str, uuid: str) -> str:
    return row("DOCHEAD", None, {"docType": kind, "uuid": uuid, "client": "mock"})


def attrs(parent: str, values: dict[str, str], ticket: int = 1) -> list[str]:
    return [
        row("ATTR", f"{parent}-{key}", {"parentId": parent, "key": key, "value": value}, ticket)
        for key, value in values.items()
    ]


def device(uuid: str, title: str, values: dict[str, str]) -> list[str]:
    return [head("DEVICE", uuid), row("META", "META", {"title": title}), *attrs("", values)]


def default_rows() -> list[str]:
    rows = [
        *device(DEV_R, "RES", {
            "Value": "4.7kΩ", "Footprint": FP_R, "Manufacturer Part": "0805W8F4701T5E", "Supplier Part": "C300001",
        }),
        *device(DEV_C, "CAP", {
            "Value": "1uF", "Footprint": FP_C, "Manufacturer Part": "CL21B105KBFNNNE", "Supplier Part": "C300002",
        }),
        *device(DEV_U, "DUAL", {
            "Name": "={Manufacturer Part}", "Footprint": FP_U, "Manufacturer Part": "SYNTH-DUAL", "Supplier Part": "C300003",
        }),
        head("FOOTPRINT", FP_R), row("META", "META", {"title": "R0805"}),
        head("FOOTPRINT", FP_C), row("META", "META", {"title": "C0805"}),
        head("SCH_PAGE", "d" * 32),
        row("COMPONENT", "e1", {"partId": "RES.1"}), *attrs("e1", {"Designator": "R1", "Device": DEV_R}),
        row("COMPONENT", "e2", {"partId": "RES.1"}),
        *attrs("e2", {"Designator": "R2", "Device": DEV_R, "Value": "10kΩ || 备用"}),
        row("COMPONENT", "e3", {"partId": "CAP.1"}), *attrs("e3", {"Designator": "C9", "Device": DEV_C}),
        row("ATTR", "e3-Designator", {"parentId": "e3", "key": "Designator", "value": "C1"}, ticket=5),
        row("ATTR", "e3-Designator", {"parentId": "e3", "key": "Designator", "value": "C8"}, ticket=3),
        row("COMPONENT", "e4", {"partId": "DUAL.1"}), *attrs("e4", {"Designator": "U1", "Device": DEV_U}),
        row("COMPONENT", "e5", {"partId": "DUAL.2"}), *attrs("e5", {"Designator": "U1", "Device": DEV_U}),
        row("COMPONENT", "e6", {"partId": "FRAME"}),
        row("COMPONENT", "e7", {"partId": "RES.1"}), *attrs("e7", {"Designator": "R7", "Device": DEV_R}),
        row("COMPONENT", "e7", "", ticket=2),
        row("ATTR", "pin", {"parentId": "e1p1", "key": "Designator", "value": "NOT-A-PART"}),
        head("PCB", "f" * 32),
        row("COMPONENT", "p1", {}), *attrs("p1", {"Designator": "C1", "Device": DEV_C}),
        row("PAD_NET", "p1", {"padNum": "1", "padNet": "VIN_24V"}),
        row("PAD_NET", "p1", {"padNum": "2", "padNet": "GND"}),
        row("COMPONENT", "p2", {}), *attrs("p2", {"Designator": "R1", "Device": DEV_R}),
        row("PAD_NET", "p2", {"padNum": "1", "padNet": "+5V"}),
        row("PAD_NET", "p2", {"padNum": "2", "padNet": ""}),
    ]
    return rows


def write_epro2(path: Path, rows: list[str] | None = None, newline: str = "\n") -> Path:
    project = {"title": "MOCK", "footprints": {FP_U: {"title": "SOIC-8"}}}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project2.json", json.dumps(project))
        archive.writestr("MOCK/mock.epru", newline.join(default_rows() if rows is None else rows))
    return path
