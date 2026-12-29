"""对抗式复查中发现的缺陷；重点是“漏检却显示绿色”与静默丢失器件。"""

import io
import zipfile

import openpyxl
import pytest
from epro2_fixture import attrs, default_rows, head, row, write_epro2

from bomguard.adapters import load_board
from bomguard.cli import main
from bomguard.config import ComponentLimit, NetLimit, Rails, load_rails, load_rules
from bomguard.model import Board, BomGuardError, Component
from bomguard.rules import Context, run_checks
from bomguard.rules.diff import run_diff
from bomguard.values import CAPACITOR, RESISTOR, find_currents, find_values, find_voltages, format_value, parse_nominal

CONFIG = load_rules()
HEADER = "Designator,Value,Footprint,MPN,Supplier Part"


def part(refdes, value="", mpn="", **kwargs):
    return Component(refdes, value, kwargs.pop("package", "0603"), mpn, kwargs.pop("supplier_part", "C1000"), **kwargs)


def levels(findings, rule):
    return {(f.refdes, f.check): f.severity.value for f in findings if f.rule == rule}


def check(*components, rule="R1", rails=None):
    return levels(run_checks(Context(Board("m", "t", list(components)), CONFIG, rails)), rule)


def diff(old, new, config=CONFIG):
    return levels(run_diff(Board("m", "t", [old]), Board("m", "t", [new]), config), "R4")


def load(tmp_path, text, name="bom.csv"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return load_board(path, CONFIG["input"])


def rules(tmp_path, text):
    path = tmp_path / "rules.yaml"
    path.write_text(text, encoding="utf-8")
    return load_rules(path)


# ---------------------------------------------------------------- 静默丢失

@pytest.mark.parametrize(
    ("old", "new"),
    [("插件", "贴片"), ("电解-立式", "电解-卧式"), ("插件", ""), ("R_0603_1608Metric", "R_Array_Convex_4x0603")],
)
def test_diff_package_changes_are_red(old, new):
    assert diff(part("J1", "X", "M", package=old), part("J1", "X", "M", package=new)) == {("J1", "package_changed"): "red"}


def test_other_bom_sheets_are_reported(tmp_path):
    book = openpyxl.Workbook()
    book.active.title = "Top"
    for sheet, refdes in ((book.active, "R1"), (book.create_sheet("Bottom"), "R2")):
        sheet.append(["Designator", "Value", "Footprint"])
        sheet.append([refdes, "10k", "R0603"])
    book.save(tmp_path / "two.xlsx")
    board = load_board(tmp_path / "two.xlsx", CONFIG["input"])
    assert any("Bottom" in warning and "未读取" in warning for warning in board.warnings)


def test_unclosed_quote_is_an_error(tmp_path):
    with pytest.raises(BomGuardError, match="引号"):
        load(tmp_path, f'{HEADER},Description\nJ1,HDR,X,M1,C2,"5 way header\nR2,10k,R0603,M2,C3,x\n')


def test_quoted_groups_still_work_with_semicolons(tmp_path):
    board = load(tmp_path, 'Designator;Value;Footprint\n"R1,R2";"10k";"R0603"\nJ1;0.1" HDR;HDR\n')
    assert [c.refdes for c in board.components] == ["R1", "R2", "J1"]


@pytest.mark.parametrize(
    ("cell", "expected"),
    [("R1 - R4", ["R1", "R2", "R3", "R4"]), ("R1–R3", ["R1", "R2", "R3"]), ("R1/R2", ["R1", "R2"]),
     ("R01-R03", ["R01", "R02", "R03"]), ("R1 ~ R2", ["R1", "R2"]), ("R1-4", ["R1-4"])],
)
def test_designator_ranges(tmp_path, cell, expected):
    assert [c.refdes for c in load(tmp_path, f"Designator,Value\n{cell},10k\n").components] == expected


def test_unexpanded_range_is_not_green():
    assert check(part("R1-4", "10k", "M"), rule="R2") == {("R1-4", "unclear_refdes"): "yellow"}


def test_normally_closed_parts_are_not_dnp(tmp_path):
    board = load(tmp_path, f"{HEADER}\nSW1,Reed Switch NC,,,\nK1,RELAY (NC),,,\nR1,10k/NC,,,\nU1,NC,,,\n")
    assert [c.dnp for c in board.components] == [False, False, True, True]


def test_unknown_fitted_text_is_checked_and_warned(tmp_path):
    board = load(tmp_path, "Reference,Value,Fitted\nR1,10k,√\nR2,10k,贴\nR3,10k,maybe\nR4,10k,Not Fitted\n")
    assert [c.dnp for c in board.components] == [False, False, False, True]
    assert any("maybe" in warning for warning in board.warnings)


def test_skipped_dnp_parts_are_listed(tmp_path, capsys):
    path = tmp_path / "bom.csv"
    path.write_text(f"{HEADER}\nR1,10k,R0603,M,C1\nR9,DNP,R0603,,\n", encoding="utf-8")
    main(["check", str(path)])
    assert "1 个器件按不贴处理，未检查：R9" in capsys.readouterr().out


def test_diff_reports_rows_without_designator():
    result = levels(run_diff(Board("m", "t", [part("R1", "1k")]), Board("m", "t", [part("R1", "1k"), part("", "10k")]),
                             CONFIG), "R4")
    assert result[("", "missing_refdes")] == "yellow"


def test_epro2_reports_schematic_pcb_difference(tmp_path):
    rows = [*default_rows(), row("COMPONENT", "p9", {}), *attrs("p9", {"Designator": "R99"})]
    board = load_board(write_epro2(tmp_path / "x.epro2", rows), CONFIG["input"])
    assert any("只在 PCB" in warning and "R99" in warning for warning in board.warnings)
    assert any("只在原理图" in warning and "R2" in warning for warning in board.warnings)


# ---------------------------------------------------------------- R1

@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        ("10K1%", RESISTOR, 1e4), ("1K5%", RESISTOR, 1e3), ("4K71%", RESISTOR, 4700), ("4,7k", RESISTOR, 4700),
        ("0603/10k", RESISTOR, 1e4), ("1/4W/10k", RESISTOR, 1e4), ("2,2uF", CAPACITOR, 2.2e-6),
        ("50V/100nF", CAPACITOR, 1e-7), ("100nF10%", CAPACITOR, 1e-7),
    ],
)
def test_value_spellings(text, kind, expected):
    assert parse_nominal(text, kind).primary == pytest.approx(expected)


def test_size_alone_is_not_a_value():
    assert parse_nominal("0603", RESISTOR) is None


def test_decimal_comma_does_not_join_separate_fields():
    assert parse_nominal("0603,10kΩ", RESISTOR).primary == 1e4
    assert find_voltages("10uF 6,3V") == [6.3]
    assert find_voltages("100nF 6V3") == [6.3]


@pytest.mark.parametrize(
    ("value", "mpn", "description", "expected"),
    [
        ("1002", "0603WAF1002T5E", "", ("ambiguous_value", "yellow")),
        ("1m", "0603WAF1004T5E", "", ("ambiguous_value", "yellow")),
        ("10mΩ", "", "RES 10 MOHM 1% 2W", ("match", "green")),
        ("1.5M", "", "RES 1.5 MOHM 1%", ("match", "green")),
        ("1K5%", "RC0603FR-071K5L", "", ("value_mismatch", "red")),
        ("5k", "UNK", "厚膜电阻 47kΩ 1% 0603 5K/卷", ("unverified", "info")),
        ("10k", "UNK", "4.7kΩ 1% (可替代 10kΩ)", ("unverified", "info")),
        ("10k", "0603WAF1002T5E", "10kΩ 5K/卷", ("match", "green")),
    ],
)
def test_r1_outcomes(value, mpn, description, expected):
    assert check(part("R1", value, mpn, description=description)) == {("R1", expected[0]): expected[1]}


def test_unclassified_prefix_is_visible():
    assert check(part("PR101", "10k", "0603WAF4701T5E")) == {("PR101", "unverified"): "info"}
    assert check(part("RS1", "10k", "0603WAF4701T5E")) == {("RS1", "value_mismatch"): "red"}
    assert check(part("CB1", "100nF")) == {("CB1", "unverified"): "info"}
    assert check(part("1R1", "10k")) == {("1R1", "unverified"): "info"}
    assert check(part("FB1", "600R"), part("CN1", "10P"), part("Y1", "12MHz 20pF")) == {}


def test_large_capacitors_are_shown_in_microfarads():
    assert format_value(2.2e-3, CAPACITOR) == "2200uF"


# ---------------------------------------------------------------- 列识别

def test_blank_preferred_column_falls_back(tmp_path):
    board = load(tmp_path, "Designator,Comment,Value,Manufacturer Part,MPN\nR1,4.7k,,,0603WAF1002T5E\n")
    assert (board.components[0].value, board.components[0].mpn) == ("4.7k", "0603WAF1002T5E")


def test_any_exclusion_column_counts(tmp_path):
    board = load(tmp_path, "Reference,Value,DNP,Exclude from BOM\nH1,HOLE,,Excluded from BOM\nR1,1k,Y,\nR2,1k,No,\n")
    assert [c.dnp for c in board.components] == [True, True, False]


@pytest.mark.parametrize("header", ["Mfr. #", "Mfr. Part #", "Manufacturer Part #", "MPN（必填）"])
def test_mpn_header_variants(tmp_path, header):
    component = load(tmp_path, f"Designator,Value,Mfr,{header}\nR1,1k,BRAND,ABC\n").components[0]
    assert (component.mpn, component.manufacturer) == ("ABC", "BRAND")


@pytest.mark.parametrize("header", ["LCSC #", "LCSC Part #", "JLCPCB Part #（optional）"])
def test_supplier_header_variants(tmp_path, header):
    assert load(tmp_path, f"Designator,Value,{header}\nR1,1k,C25\n").components[0].supplier_part == "C25"


def test_kicad_empty_marker_is_missing():
    result = check(part("U1", "X", "~", package="~", supplier_part="C1"), rule="R2")
    assert result == {("U1", "missing_mpn"): "yellow", ("U1", "missing_package"): "red"}


# ---------------------------------------------------------------- R3

@pytest.mark.parametrize(
    ("component", "limit", "expected"),
    [
        (part("F1", "3A", description="保险丝 1A 32V"), {"current_max": 1.5}, ("over_limit", "red")),
        (part("F1", "1A", current_rating="3A"), {"current_max": 1.5}, ("over_limit", "red")),
        (part("F1", "PTC", description="PTC 8V ITRIP 2.2A IHOLD 1.1A"), {"current_max": 1.5}, ("over_limit", "red")),
        (part("C1", "1uF", description="耐压测试 50V 额定 25V 1uF"), {"voltage_max": 20}, ("low_margin", "yellow")),
        (part("C1", "10uF", description="CAP TANT 10UF 25V"), {"voltage_max": 15}, ("low_margin", "yellow")),
        (part("D1", "SS", description="肖特基 VF 0.55V 40V"), {"voltage_max": 24}, ("unverified", "info")),
    ],
)
def test_r3_conflicting_ratings_never_pass(component, limit, expected):
    rails = Rails(components={component.refdes: ComponentLimit(**limit)})
    assert check(component, rule="R3", rails=rails) == {(component.refdes, expected[0]): expected[1]}


# ---------------------------------------------------------------- R4

@pytest.mark.parametrize(
    ("old", "new", "changed"),
    [("10k 1W", "10k 0.1W", True), ("1uF X7R", "1uF Y5V", True), ("10k 0603", "10k 0402", True),
     ("4.7 kΩ", "4k7", False), ("100nF/50V", "100nF 50 V", False), ("10k ±1%", "10k 1%", False)],
)
def test_diff_compares_the_whole_value(old, new, changed):
    prefix = "C1" if "F" in old else "R1"
    assert ((prefix, "value_changed") in diff(part(prefix, old, "M"), part(prefix, new, "M"))) is changed


def test_diff_compares_ratings_and_description():
    old = part("C1", "1uF", "M", voltage_rating="50V", description="1uF X7R")
    new = part("C1", "1uF", "M", voltage_rating="6.3V", description="1uF Y5V")
    assert diff(old, new) == {("C1", "rating_changed"): "yellow", ("C1", "description_changed"): "yellow"}
    assert diff(old, part("C1", "1uF", "M")) == {("C1", "unchanged"): "green"}


def test_disabled_diff_check_does_not_claim_unchanged(tmp_path):
    config = rules(tmp_path, "rules: {R4: {severity: {mpn_changed: off}}}")
    assert diff(part("U1", "X", "A"), part("U1", "X", "B"), config) == {}


# ---------------------------------------------------------------- 损坏的输入与配置

def _xlsx(tmp_path, change):
    book = openpyxl.Workbook()
    book.active.append(["Designator", "Value"])
    buffer = io.BytesIO()
    book.save(buffer)
    path = tmp_path / "bad.xlsx"
    with zipfile.ZipFile(buffer) as source, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            data = source.read(name)
            target.writestr(name, data[: len(data) // 2] if name.endswith(change) else data)
    return path


def _corrupt_deflate(path, member):
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(member)
    data = bytearray(path.read_bytes())
    start = info.header_offset + 30 + len(info.filename)
    data[start : start + 20] = b"\xff" * 20
    path.write_bytes(data)
    return path


def test_damaged_files_exit_with_two(tmp_path, capsys):
    paths = [_xlsx(tmp_path, "sheet1.xml"), _corrupt_deflate(write_epro2(tmp_path / "bad.epro2"), "MOCK/mock.epru")]
    for path in paths:
        assert main(["check", str(path)]) == 2
        assert "错误：" in capsys.readouterr().err
    assert main(["check", str(_corrupt_deflate(_xlsx(tmp_path, "none"), "xl/workbook.xml"))]) == 2


def test_truncated_utf16_does_not_crash(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_bytes("Designator,Value\nR1,10k\n".encode("utf-16") + b"\x41")
    assert load_board(path, CONFIG["input"]).components[0].refdes == "R1"


def test_lone_surrogate_can_be_written_to_html(tmp_path):
    rows = [head("SCH_PAGE", "9" * 32), row("COMPONENT", "s1", {}), *attrs("s1", {"Designator": "U9", "Value": "BAD"})]
    rows = [line.replace("BAD", "\\ud800") for line in rows]
    html = tmp_path / "x.html"
    assert main(["check", str(write_epro2(tmp_path / "s.epro2", rows)), "--html", str(html)]) in (0, 1)
    assert html.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("rules: {R1: {severity: {value_mismatch: [red]}}}", "只能是"),
        ("custom_rules: [{id: a, message: m, severity: [red], require: {value: x}}]", "severity"),
        ("rules: {R3: {capacitor_classes: [{name: x, yellow_above: 0.5, red_above: 1}]}}", "match"),
        ("rules: {R3: {capacitor_classes: [{name: x, match: x, yelow: 1, yellow_above: 0.5, red_above: 1}]}}", "yelow"),
        ('input: {delimiter: "\\n"}', "delimiter"),
        ("version: 2026-13-45", "YAML"),
        ("rules: {R1: {tolerance: 1}}", "tolerance"),
        ("rules: {R1: {extra_part_number_patterns: [{id: a, kind: resistor, regex: '(?P<code>x)', confidance: low}]}}",
         "confidance"),
    ],
)
def test_more_bad_rules_are_rejected(tmp_path, text, message):
    with pytest.raises(BomGuardError, match=message):
        rules(tmp_path, text)


def test_optional_code_group_is_skipped(tmp_path):
    config = rules(tmp_path, r"""rules: {R1: {extra_part_number_patterns: [
        {id: a, kind: resistor, regex: '0603WAF4701T5E|X(?P<code>\d{3})'}]}}""")
    findings = run_checks(Context(Board("m", "t", [part("R1", "4.7k", "0603WAF4701T5E")]), config))
    assert levels(findings, "R1") == {("R1", "match"): "green"}


def test_huge_rail_number_is_rejected(tmp_path):
    path = tmp_path / "rails.yaml"
    path.write_text(f"nets: {{A: {{voltage_max: {'9' * 401}}}}}", encoding="utf-8")
    with pytest.raises(BomGuardError, match="应为数字"):
        load_rails(path)


# ---------------------------------------------------------------- 第二轮排查：千分位、单位、位号前缀

@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        ("1,000uF", CAPACITOR, 1e-3), ("10,000uF 25V", CAPACITOR, 1e-2), ("4,700pF", CAPACITOR, 4.7e-9),
        ("1,000 pF", CAPACITOR, 1e-9), ("0,001uF", CAPACITOR, 1e-9), ("0,1uF", CAPACITOR, 1e-7),
        ("1 000uF", CAPACITOR, 1e-3), ("4\u00a0700uF", CAPACITOR, 4.7e-3), ("1'000uF", CAPACITOR, 1e-3),
        ("1,000Ω", RESISTOR, 1e3), ("1,000,000Ω", RESISTOR, 1e6), ("1,000", RESISTOR, 1e3),
        ("4,7", RESISTOR, 4.7), ("4,7 1%", RESISTOR, 4.7), ("4,75k", RESISTOR, 4750),
    ],
)
def test_digit_grouping(text, kind, expected):
    assert parse_nominal(text, kind).primary == pytest.approx(expected)


def test_digit_grouping_in_ratings_and_lists():
    assert find_voltages("CAP 1,000V") == [1000]
    assert find_currents("1,000mA") == [1]
    assert find_values("0805 100nF", CAPACITOR) == pytest.approx([1e-7])
    assert find_values("0805\u00a0100nF", CAPACITOR) == pytest.approx([1e-7])
    assert find_values("50V,100nF,X7R", CAPACITOR) == pytest.approx([1e-7])


def test_zero_farads_is_never_a_capacitance():
    assert find_values("000uF", CAPACITOR) == []


def test_grouping_that_may_be_a_decimal_comma_is_yellow_not_red():
    assert check(part("R1", "4,700k", "0603WAF4701T5E")) == {("R1", "ambiguous_value"): "yellow"}
    assert check(part("C1", "1,000uF", description="CAP ALUM 1000UF 20% 25V")) == {("C1", "match"): "green"}


def test_upper_case_mf_may_mean_microfarad():
    assert check(part("C1", "10MF", "CL10A106KP8NNNC")) == {("C1", "ambiguous_value"): "yellow"}
    assert check(part("C1", "10uF", description="CAP CER 10MF 10V")) == {("C1", "match"): "green"}


def test_numbers_touching_chinese_text_are_read():
    assert find_values("阻值10kΩ精度1%", RESISTOR) == [1e4]
    assert find_values("4K7电阻", RESISTOR) == [4700]
    assert find_values("贴片电容100nF", CAPACITOR) == pytest.approx([1e-7])
    assert (find_voltages("耐压50V"), find_currents("保险丝2A")) == ([50], [2])
    assert (find_voltages("安规电容AC275V"), find_voltages("DC50V")) == ([275], [50])
    assert check(part("R1", "10k", description="贴片电阻阻值1kΩ")) == {("R1", "value_mismatch"): "red"}


def test_chinese_rating_conflict_is_not_green():
    rails = Rails(components={"C1": ComponentLimit(voltage_max=20)})
    component = part("C1", "1uF", "CL21B105KBFNNNE", description="电容耐压16V")
    assert check(component, rule="R3", rails=rails) == {("C1", "over_limit"): "red"}


@pytest.mark.parametrize(
    ("header", "cell", "expected"),
    [
        ("额定电流(µA)", "500", 5e-4), ("额定电流（μA）", "500", 5e-4), ("额定电流(uA)", "500", 5e-4),
        ("额定电流(mA)", "500", 0.5), ("额定电流(MA)", "500", 0.5), ("额定电流(nA)", "500", 5e-7),
        ("额定电流(毫安)", "500", 0.5), ("额定电流[mA]", "500", 0.5), ("额定电流 mA", "500", 0.5), ("额定电流mA", "500", 0.5),
        ("Current Rating (A)", "2", 2), ("额定电流", "2", 2), ("额定电流(mA)", "2A", 2), ("额定电流(最大)", "2", 2),
        ("Rated Current (mA)", "1,500", 1.5),
    ],
)
def test_current_header_units(tmp_path, header, cell, expected):
    component = load(tmp_path, f'Designator,Value,{header}\nF1,F,"{cell}"\n').components[0]
    rails = Rails(components={"F1": ComponentLimit(current_max=expected)})
    finding = next(f for f in run_checks(Context(Board("m", "t", [component]), CONFIG, rails)) if f.rule == "R3")
    assert finding.details["使用率"] == "100.0%"


@pytest.mark.parametrize(("header", "cell", "expected"), [("额定电压(kV)", "2", 2000), ("额定电压(KV)", "2", 2000),
                                                          ("耐压(V)", "50", 50), ("Rated Voltage (VDC)", "50", 50)])
def test_voltage_header_units(tmp_path, header, cell, expected):
    component = load(tmp_path, f"Designator,Value,{header}\nC1,1uF,{cell}\n").components[0]
    rails = Rails(components={"C1": ComponentLimit(voltage_max=expected)})
    finding = next(f for f in run_checks(Context(Board("m", "t", [component]), CONFIG, rails)) if f.rule == "R3")
    assert finding.details["使用率"] == "100.0%"


@pytest.mark.parametrize("header", ["额定电流(MV)", "额定电压(MV)", "额定电流(A/mA)", "额定电压(mA)"])
def test_contradictory_header_unit_is_not_used(tmp_path, header):
    component = load(tmp_path, f"Designator,Value,{header}\nF1,F,500\n").components[0]
    assert (component.current_rating, component.voltage_rating) == ("", "")


@pytest.mark.parametrize(("header", "cell", "expected"), [("Value (kΩ)", "4.7", 4700), ("阻值(KΩ)", "4.7", 4700),
                                                          ("Value (Ω)", "4.7k", 4700), ("Value (MΩ)", "1", 1e6)])
def test_value_header_units(tmp_path, header, cell, expected):
    options = {**CONFIG["input"], "columns": {**CONFIG["input"]["columns"], "value": ["Value", "阻值"]}}
    path = tmp_path / "bom.csv"
    path.write_text(f"Designator,{header}\nR1,{cell}\n", encoding="utf-8")
    assert parse_nominal(load_board(path, options).components[0].value, RESISTOR).primary == expected


@pytest.mark.parametrize("refdes", ["LED1", "RL1", "RLY1", "CN1", "CON1", "LS1", "RV1", "CB1", "LD1", "K1"])
def test_nc_does_not_skip_non_passives(tmp_path, refdes):
    assert load(tmp_path, f"Designator,Value\n{refdes},RELAY NC\n").components[0].dnp is False


@pytest.mark.parametrize("refdes", ["R1", "RN1", "C1", "CX1", "L1", "FB1"])
def test_nc_still_marks_passives(tmp_path, refdes):
    assert load(tmp_path, f"Designator,Value\n{refdes},10k/NC\n").components[0].dnp is True


@pytest.mark.parametrize("refdes", ["CX1", "CY1", "CP1", "CBB1", "EC1"])
def test_capacitor_prefixes_are_checked(refdes):
    rails = Rails(nets={"HV": NetLimit("HV", 0, 400), "GND": NetLimit("GND", 0, 0)})
    component = part(refdes, "100nF", "CC0603KRX7R9BB105", nets=["HV", "GND"])
    assert check(component) == {(refdes, "value_mismatch"): "red"}
    assert check(component, rule="R3", rails=rails) == {(refdes, "over_limit"): "red"}


@pytest.mark.parametrize("cell", ["R1 to R4", "R1:R4", "R1..R4", "R1至R4"])
def test_worded_ranges_are_expanded(tmp_path, cell):
    assert [c.refdes for c in load(tmp_path, f"Designator,Value\n{cell},1k\n").components] == ["R1", "R2", "R3", "R4"]


@pytest.mark.parametrize("cell", ["R1+R2", "R1&R2", "R1|R2"])
def test_other_separators_are_split(tmp_path, cell):
    assert [c.refdes for c in load(tmp_path, f'Designator,Value\n"{cell}",1k\n').components] == ["R1", "R2"]


def test_same_rating_in_other_units_is_not_a_change():
    assert diff(part("F1", "F", "M", current_rating="500mA"), part("F1", "F", "M", current_rating="0.5A")) == {
        ("F1", "unchanged"): "green"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("nets:\n  VIN: {voltage_max: 60}\n  VIN: {voltage_max: 5}\n", "重复"),
        ("nets:\n  VIN: {voltage_max: 60}\n  vin: {voltage_max: 5}\n", "重复"),
        ("ground_nets: [VIN]\nnets: {VIN: {voltage_max: 60}}", "重复"),
        ("components: {C1: {voltage_max: 60}, c1: {voltage_max: 5}}", "重复"),
        ("nets: false", "映射"), ("components: 0", "映射"), ("version: 99", "version"), ("version: [1]", "version"),
    ],
)
def test_ambiguous_rails_are_rejected(tmp_path, text, message):
    path = tmp_path / "rails.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(BomGuardError, match=message):
        load_rails(path)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("input: {sheet: {a: 1}}", "input.sheet"), ("input: {sheet: {}}", "input.sheet"),
        ("input: {encoding: [a]}", "input.encoding"),
        ("custom_rules: [{id: a, message: m, require: {value: !!binary eA==}}]", "正则"),
        ("custom_rules: [{id: a, message: m, when: false, require: {value: x}}]", "when"),
        ("version: 2", "version"), ("rules: {R1: {enabled: true, enabled: false}}", "重复"),
    ],
)
def test_config_types_never_crash(tmp_path, text, message):
    with pytest.raises(BomGuardError, match=message):
        rules(tmp_path, text)
