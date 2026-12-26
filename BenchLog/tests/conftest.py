import struct
import sys
import zlib
from pathlib import Path

import pytest

from benchlog.plan import load_plan

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples" / "buck_demo"))

# A sensor project: shares nothing with the shipped power-supply example.
SENSOR_PLAN = """
project: {id: temp-probe, name: "温度探头 <A|B>"}
fields:
  - {key: ref, label: 参考温度, unit: °C, required: true, range: [-40, 125]}
  - {key: raw, label: 读出温度, unit: °C}
  - {key: mount, label: 安装方式, type: choice, choices: [胶粘, 夹持]}
  - {key: serial, label: 批次, type: text}
derived:
  - {key: err_sq, label: 误差平方, formula: "err ** 2"}
  - {key: err, label: 误差, unit: °C, formula: "raw - ref", range: [-0.5, 0.5]}
conditions:
  - {id: cold, label: 低温, params: {T: -20}}
  - {id: zero, label: 冰点, params: {T: 0}}
  - {id: hot, label: 高温, params: {T: 85}}
baselines:
  - {id: calc, label: 理论, source_type: calculation, path: calc.csv, key: [T]}
  - {id: spice, label: 仿真, source_type: simulation, path: sim.csv, columns: {raw: V(out)}}
tags: [首测]
"""


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if config.option.basetemp is None:
        (ROOT / "output").mkdir(exist_ok=True)
        config.option.basetemp = str(ROOT / "output" / "pytest-tmp")


@pytest.fixture
def plan_dir(tmp_path):
    (tmp_path / "test_plan.yaml").write_text(SENSOR_PLAN, encoding="utf-8")
    (tmp_path / "calc.csv").write_text(
        "\ufeffT,ref (℃),raw [°C]\n85.0,85,85.1\n0,0,0\n-20,-20,-20.2\n", encoding="utf-8")
    (tmp_path / "sim.csv").write_text("condition,V(out)\ncold,-20.1\nhot,85.4\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def plan(plan_dir):
    return load_plan(plan_dir / "test_plan.yaml")


@pytest.fixture
def workspace(tmp_path):
    return tmp_path / "ws"


@pytest.fixture
def png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pixels = zlib.compress(b"\0\xff\0\0\r\n--x\r\n"[:4])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", pixels) + chunk(b"IEND", b""))
