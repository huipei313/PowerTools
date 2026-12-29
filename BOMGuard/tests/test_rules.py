from pathlib import Path

import pytest
import yaml

from bomguard.adapters import load_board
from bomguard.config import default_rules_text, load_rails, load_rules
from bomguard.model import Board, BomGuardError, Component, Severity
from bomguard.rules import Context, run_checks
from bomguard.rules.diff import run_diff

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CONFIG = load_rules()


def rules_file(tmp_path, data):
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return load_rules(path)


def rails_file(tmp_path, data):
    path = tmp_path / "rails.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return load_rails(path)


def check(components, config=CONFIG, rails=None):
    return run_checks(Context(Board("mem", "test", components), config, rails))


def by_check(findings, rule):
    return {(f.refdes, f.check): f.severity.value for f in findings if f.rule == rule}


def part(refdes, value="", mpn="", **kwargs):
    return Component(refdes, value, kwargs.pop("package", "0603"), mpn, kwargs.pop("supplier_part", "C1000"), **kwargs)


def test_repo_rules_file_equals_builtin_defaults():
    assert (ROOT / "rules" / "rules.yaml").read_text(encoding="utf-8") == default_rules_text()


def test_clean_bom_has_only_green():
    findings = run_checks(Context(load_board(FIXTURES / "clean_bom.csv", CONFIG["input"]), CONFIG))
    assert {f.severity for f in findings} == {Severity.GREEN}
    assert len(by_check(findings, "R1")) == 8


def test_faulty_bom_r1():
    findings = run_checks(Context(load_board(FIXTURES / "faulty_bom.csv", CONFIG["input"]), CONFIG))
    r1 = by_check(findings, "R1")
    assert {key for key, level in r1.items() if level == "red"} == {
        ("R1", "value_mismatch"), ("R2", "value_mismatch"), ("R3", "value_mismatch"), ("R5", "value_mismatch"),
        ("R6", "kind_mismatch"), ("C1", "value_mismatch"), ("C2", "value_mismatch"),
        ("C6", "package_mismatch"),
    }
    assert r1["R4", "ambiguous_value"] == "yellow"
    assert r1["R7", "match"] == "green"
    assert r1["C5", "unverified"] == "info"
    assert not any(refdes == "C7" for refdes, _ in r1)


def test_faulty_bom_r2():
    findings = run_checks(Context(load_board(FIXTURES / "faulty_bom.csv", CONFIG["input"]), CONFIG))
    r2 = {key: level for key, level in by_check(findings, "R2").items() if level != "green"}
    assert r2 == {
        ("C3", "missing_sourcing"): "red", ("C4", "missing_package"): "red", ("C6", "duplicate_refdes"): "red",
        ("C5", "missing_supplier_part"): "yellow", ("C5", "missing_value"): "yellow",
    }


def test_r1_unknown_part_is_not_reported_as_pass():
    assert by_check(check([part("R1", "10k", "SYNTH-X")]), "R1") == {("R1", "unverified"): "info"}


def test_r1_description_conflict_is_not_hidden_by_matching_mpn():
    findings = check([part("R1", "4.7k", "0603WAF4701T5E", description="电阻 47kΩ 1%")])
    assert by_check(findings, "R1") == {("R1", "value_mismatch"): "red"}


def test_r1_wrong_unit_and_low_confidence():
    findings = check([part("R1", "100nF"), part("C1", "100nF", "CAP_105K_16V")])
    assert by_check(findings, "R1") == {("R1", "kind_mismatch"): "red", ("C1", "low_confidence_mismatch"): "yellow"}


def test_r2_placeholders_missing_refdes_and_ignored_prefixes():
    findings = check([part("U1", "X", "N/A", supplier_part="-"), Component("", "10k", "0603", "M", "C1"),
                      Component("TP1"), part("U2", "X", "M", supplier_part="缺货 待定")])
    assert by_check(findings, "R2") == {
        ("U1", "missing_sourcing"): "red", ("", "missing_refdes"): "red", ("U2", "invalid_supplier_part"): "yellow",
    }


def test_rules_can_be_disabled_and_customised(tmp_path):
    config = rules_file(tmp_path, {
        "rules": {
            "R1": {"extra_part_number_patterns": [
                {"id": "house", "kind": "resistor", "regex": r"HOUSE-(?P<code>\d{3})", "code": "digits"}]},
            "R2": {"enabled": False},
        },
        "custom_rules": [
            {"id": "NO-0402", "message": "禁用 0402", "severity": "red",
             "when": {"refdes": "^C"}, "forbid": {"package": "0402"}},
            {"id": "NEED-MFR", "message": "缺少厂家", "require": {"manufacturer": r"\S"}},
        ],
    })
    findings = check([part("R1", "10k", "HOUSE-472", manufacturer="X"),
                      part("C1", "1uF", "105", package="C0402", manufacturer="X"), part("U1", "X")], config)
    assert {(f.rule, f.refdes, f.severity.value) for f in findings} == {
        ("R1", "R1", "red"), ("R1", "C1", "green"), ("NO-0402", "C1", "red"), ("NEED-MFR", "U1", "yellow"),
    }


def test_unquoted_off_disables_one_check(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text("rules: {R2: {severity: {missing_supplier_part: off}}}", encoding="utf-8")
    findings = check([part("U1", "X", "M", supplier_part="")], load_rules(path))
    assert not [f for f in findings if f.severity is not Severity.GREEN]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"rulez": {}}, "未知配置项 rulez，是否想写 rules"),
        ({"rules": {"R1": {"tolerence": 1}}}, "tolerance"),
        ({"rules": {"R1": {"enabled": "yes please"}}}, "布尔值"),
        ({"rules": {"R1": {"severity": {"value_mismatch": "blue"}}}}, "只能是"),
        ({"rules": {"R1": {"extra_part_number_patterns": [{"id": "a", "kind": "resistor", "regex": "("}]}}}, "正则"),
        ({"rules": {"R1": {"extra_part_number_patterns": [{"id": "a", "kind": "resistor", "regex": "x"}]}}}, "code"),
        ({"rules": {"R3": {"capacitor": {"yellow_above": 2}}}}, "yellow_above"),
        ({"input": {"encoding": 936}}, "引号"),
        ({"custom_rules": [{"id": "a", "message": "m", "require": {"color": "x"}}]}, "未知字段 color"),
    ],
)
def test_bad_rules_are_rejected(tmp_path, data, message):
    with pytest.raises(BomGuardError, match=message):
        rules_file(tmp_path, data)


CAP = {"description": "电容 100nF 25V X7R"}


@pytest.mark.parametrize(
    ("volts", "expected"),
    [(12, ("margin_ok", "green")), (20, ("low_margin", "yellow")), (30, ("over_limit", "red"))],
)
def test_r3_capacitor_thresholds(tmp_path, volts, expected):
    rails = rails_file(tmp_path, {"components": {"C1": {"voltage_max": volts}}})
    findings = by_check(check([part("C1", "100nF", **CAP)], rails=rails), "R3")
    assert findings == {("C1", expected[0]): expected[1]}


def test_r3_uses_net_difference_including_negative_rail(tmp_path):
    rails = rails_file(tmp_path, {"ground_nets": ["GND"], "nets": {
        "+12V": {"voltage_max": 12}, "-12V": {"voltage_min": -12}}})
    findings = check([part("C1", "100nF", nets=["+12v", "GND"], **CAP),
                      part("C2", "100nF", nets=["+12V", "-12V"], **CAP)], rails=rails)
    assert by_check(findings, "R3") == {("C1", "margin_ok"): "green", ("C2", "low_margin"): "yellow"}
    assert "96%" in next(f.message for f in findings if f.refdes == "C2" and f.rule == "R3")


def test_r3_undefined_net_never_passes(tmp_path):
    rails = rails_file(tmp_path, {"nets": {"VIN": {"voltage_max": 5}, "HV": {"voltage_max": 60}}})
    findings = check([part("C1", "100nF", nets=["VIN", "N1"], **CAP), part("C2", "100nF", nets=["HV", "N1"], **CAP),
                      part("C3", "100nF", nets=["N1", "N2"], **CAP), part("C4", "100nF", **CAP),
                      part("C5", "100nF", nets=["VIN"])], rails=rails)
    assert by_check(findings, "R3") == {
        ("C1", "unverified"): "info", ("C2", "low_margin"): "yellow", ("C3", "unverified"): "info",
        ("C4", "unverified"): "info", ("C5", "unverified"): "info",
    }


def test_r3_uses_lowest_of_conflicting_ratings(tmp_path):
    rails = rails_file(tmp_path, {"components": {"C1": {"voltage_max": 20}}})
    findings = check([part("C1", "100nF", "CL10B104KO8NNNC", description="100nF 50V")], rails=rails)
    assert by_check(findings, "R3") == {("C1", "over_limit"): "red"}


def test_r3_tantalum_class(tmp_path):
    rails = rails_file(tmp_path, {"components": {"C1": {"voltage_max": 15}}})
    findings = check([part("C1", "10uF", description="钽电容 10uF 25V")], rails=rails)
    assert by_check(findings, "R3") == {("C1", "low_margin"): "yellow"}


def test_r3_fuse(tmp_path):
    rails = rails_file(tmp_path, {"nets": {"VIN": {"voltage_max": 24, "current_max": 1.8}}, "components": {
        "F2": {"current_max": 3}}})
    findings = check([part("F1", "2A", nets=["VIN", "OUT"], description="保险丝 2A 32V"),
                      part("F2", "2A"), part("F3", "2A")], rails=rails)
    assert [(f.refdes, f.check) for f in findings if f.rule == "R3"] == [
        ("F1", "margin_ok"), ("F1", "low_margin"), ("F2", "over_limit"), ("F3", "unverified")]


def test_r3_declared_component_missing_from_bom(tmp_path):
    rails = rails_file(tmp_path, {"components": {"C99": {"voltage_max": 5}}})
    assert by_check(check([part("U1", "X", "M")], rails=rails), "R3") == {("C99", "unverified"): "info"}


@pytest.mark.parametrize(
    ("text", "message"),
    [("nets: {ON: {voltage_max: 5}}", "加引号"), ("nets: {A: {voltage_max: 5V}}", "应为数字"),
     ("nets: {A: {volts: 5}}", "未知字段"), ("components: {C1: {rated_voltage: 0}}", "大于 0"),
     ("nets: {A: {voltage_min: 5, voltage_max: 3}}", "大于 voltage_max"), ("net: {}", "未知字段")],
)
def test_bad_rails_are_rejected(tmp_path, text, message):
    path = tmp_path / "rails.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(BomGuardError, match=message):
        load_rails(path)


def test_r4_fixture_diff():
    old, new = (load_board(FIXTURES / name, CONFIG["input"]) for name in ("clean_bom.csv", "v2_bom.csv"))
    findings = by_check(run_diff(old, new, CONFIG), "R4")
    assert {key: level for key, level in findings.items() if level != "green"} == {
        ("R3", "package_changed"): "red", ("D1", "package_changed"): "red", ("C1", "package_renamed"): "yellow",
        ("R2", "value_changed"): "yellow", ("R2", "mpn_changed"): "yellow", ("R2", "supplier_part_changed"): "yellow",
        ("R4", "removed"): "yellow", ("C5", "added"): "yellow",
        ("C4", "dnp_changed"): "yellow", ("C4", "value_changed"): "yellow",
    }
    assert ("R1", "unchanged") in findings


@pytest.mark.parametrize(
    ("old", "new", "changed"),
    [("4.7k", "4K7", False), ("0.1uF", "100nF", False), ("4.7k", "47k", True), ("100nF/50V", "100nF/16V", True),
     ("10k 1%", "10k 5%", True), ("10k", "", True)],
)
def test_r4_value_comparison(old, new, changed):
    prefix = "C" if "F" in old else "R"
    boards = [Board("m", "t", [part(f"{prefix}1", value, "M")]) for value in (old, new)]
    assert (("%s1" % prefix, "value_changed") in by_check(run_diff(*boards, CONFIG), "R4")) is changed


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [("SOT-23", "SOT23", "unchanged"), ("Resistor_SMD:R_0603_1608Metric", "R0603", "package_renamed"),
     ("SOT-23", "SOT-23-5", "package_changed"), ("0603", "603", "unchanged"), ("0603", "", "package_changed")],
)
def test_r4_package_comparison(old, new, expected):
    boards = [Board("m", "t", [part("U1", "X", "M", package=package)]) for package in (old, new)]
    assert ("U1", expected) in by_check(run_diff(*boards, CONFIG), "R4")
