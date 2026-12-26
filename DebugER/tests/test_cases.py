"""病例、校验器、YAML 子集解析器与数据打包的测试。"""

import base64
import json
import math
import re
import shutil
import subprocess
import sys

import build_cases
import miniyaml
import pytest
from case_rules import ROOT, validate
from fixtures import BAD_YAML, CASE_FILES, GOOD_YAML, NEGATIVE, dumps, load, negative
from validate_cases import load_case


def run_tool(name, *args):
    command = [sys.executable, str(ROOT / "tools" / name), *map(str, args)]
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8")


def test_six_builtin_cases_pass_cli():
    out = run_tool("validate_cases.py")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "通过 6，失败 0" in out.stdout


@pytest.mark.parametrize("name", NEGATIVE)
def test_invalid_case_is_rejected_at_expected_path(name):
    case, path = negative(name)
    assert path in [where for where, _ in validate(case)]


def test_cli_rejects_temporary_bad_case(tmp_path):
    text = CASE_FILES[0].read_text(encoding="utf-8")
    bad = tmp_path / "bad.yaml"
    bad.write_text(text.replace("cause: fb-top-low", "cause: not-an-option"), encoding="utf-8")
    out = run_tool("validate_cases.py", bad)
    assert out.returncode == 1
    assert "answer.cause" in out.stdout


def test_cli_rejects_duplicate_ids_and_broken_yaml(tmp_path):
    shutil.copy(CASE_FILES[0], tmp_path / "a.yaml")
    shutil.copy(CASE_FILES[0], tmp_path / "b.yaml")
    (tmp_path / "c.yaml").write_text("a: [1", encoding="utf-8")
    out = run_tool("validate_cases.py", tmp_path)
    assert out.returncode == 1
    assert "id 重复" in out.stdout and "无法读取或解析" in out.stdout


def test_json_case_is_accepted(tmp_path):
    path = tmp_path / "case.json"
    path.write_text(dumps(load(2)), encoding="utf-8")
    assert run_tool("validate_cases.py", path).returncode == 0


@pytest.mark.parametrize("name", GOOD_YAML)
def test_yaml_subset_matches_pyyaml(name):
    yaml = pytest.importorskip("yaml")
    assert miniyaml.parse(GOOD_YAML[name]) == yaml.safe_load(GOOD_YAML[name])


@pytest.mark.parametrize("path", CASE_FILES, ids=lambda p: p.stem)
def test_case_files_match_pyyaml(path):
    yaml = pytest.importorskip("yaml")
    assert load_case(path) == yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", BAD_YAML)
def test_yaml_outside_subset_is_an_error(name):
    with pytest.raises(miniyaml.YamlError):
        miniyaml.parse(BAD_YAML[name])


def test_bundle_is_in_sync_and_answers_are_sealed():
    assert run_tool("build_cases.py", "--check").returncode == 0
    text = build_cases.OUTPUT.read_text(encoding="utf-8")
    for path in CASE_FILES:
        answer = load_case(path)["answer"]
        for secret in [answer["mechanism"][:30], answer["lessons"][0], answer["evidence"][0]["why"]]:
            assert json.dumps(secret, ensure_ascii=False)[1:-1] not in text
        sealed = build_cases.seal(load_case(path))
        assert "answer" not in sealed
        assert json.loads(base64.b64decode(sealed["sealed"])) == answer


def test_build_refuses_invalid_cases(tmp_path):
    case, _ = negative("answer_not_in_options")
    (tmp_path / "bad.json").write_text(dumps(case), encoding="utf-8")
    output = tmp_path / "out.js"
    assert run_tool("build_cases.py", "--cases", tmp_path, "--output", output).returncode == 1
    assert not output.exists()


def test_page_has_no_network_or_module_dependency():
    sources = [ROOT / "web" / "index.html", *(ROOT / "web" / "js").glob("*.js"), *(ROOT / "web" / "css").glob("*.css")]
    for path in sources:
        text = path.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        assert not re.search(r"https?://|@import|\bfetch\(|XMLHttpRequest|<script type=\"module\"", text), path.name


def _wave(case, node, ground):
    waves = case["instruments"]["scope"]["waves"]
    return next(w["wave"] for w in waves if (w["node"], w["ground"]) == (node, ground))


def _ohms(case, a, b):
    return next(p["ohms"] for p in case["instruments"]["dmm"]["ohm"] if {p["a"], p["b"]} == {a, b})


def test_synthetic_readings_agree_with_circuit_theory():
    flyback = load(1)
    top, bottom = _ohms(flyback, "VOUT", "REF"), _ohms(flyback, "REF", "SGND")
    assert _wave(flyback, "VOUT", "SGND")["level"] == pytest.approx(2.5 * (1 + top / bottom), rel=0.01)
    assert _ohms(flyback, "VOUT", "SGND") == top + bottom

    bridge = load(4)
    loop_ohms, gate_farads, edge = _ohms(bridge, "DRV_L", "GATE_L") + 1, 1.95e-9, 10e-9
    tau = loop_ohms * gate_farads
    bump = 150e-12 * 48 / edge * loop_ohms * (1 - math.exp(-edge / tau))
    gate = _wave(bridge, "GATE_L", "GND")
    assert gate["bump"] == pytest.approx(bump, rel=0.05)
    assert gate["bump_tau"] == pytest.approx(tau, rel=0.05)

    bus = load(5)
    assert _wave(bus, "SCL", "GND")["rise_tau"] == pytest.approx(_ohms(bus, "VCC", "SCL") * 330e-12)

    motor = load(6)
    shift = motor["instruments"]["dmm"]["dcv"][0]["values"]["PGND"]
    assert _wave(motor, "RXD", "BATN")["low"] == pytest.approx(shift + _wave(motor, "TXD", "PGND")["low"])
