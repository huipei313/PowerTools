"""按打样下单、实验室焊接、演示三个使用场景组织的测试。"""

import hashlib
import importlib.util
from pathlib import Path

import pytest

from bomguard.cli import main
from bomguard.config import ComponentLimit, Rails, load_rails, load_rules
from bomguard.model import Board, BomGuardError, Component
from bomguard.partnumber import decode_part
from bomguard.rules import Context, run_checks
import bomguard.values as values

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_rules()
PATTERNS = CONFIG["rules"]["R1"]["part_number_patterns"]


def part(refdes, value="", mpn="", **kwargs):
    return Component(refdes, value, kwargs.pop("package", "0603"), mpn, kwargs.pop("supplier_part", ""), **kwargs)


def check(*components, rule="R1", rails=None):
    findings = run_checks(Context(Board("m", "t", list(components)), CONFIG, rails))
    return {(f.refdes, f.check): f.severity.value for f in findings if f.rule == rule}


# ---------------------------------------------------------------- 打样：买错料、焊不上

@pytest.mark.parametrize(
    ("mpn", "size"),
    [
        ("0805W8F4701T5E", "0805"), ("25121WF100LT4E", "2512"), ("RC0402FR-074K7L", "0402"), ("RC-02W1001FT", "0402"),
        ("RS-05K103JT", "0805"), ("WR06X1002FTL", "0603"), ("ERJ-3EKF1002V", "0603"), ("ERJ-6GEYJ103V", "0805"),
        ("CRCW060310K0FKEA", "0603"), ("CL21B105KBFNNNE", "0805"), ("CC0603KRX7R9BB104", "0603"),
        ("0603B104K500NT", "0603"), ("GRM155R71C104KA88D", "0402"), ("C1608X7R1H104K080AA", "0603"),
        ("C0603C104K5RACTU", "0603"), ("06035C104KAT2A", "0603"), ("MS061WF100MT5E", ""), ("4D03WGJ0103T5E", ""),
    ],
)
def test_part_number_size(mpn, size):
    assert decode_part(mpn, PATTERNS).size == size


@pytest.mark.parametrize("package", ["R0603", "Resistor_SMD:R_0603_1608Metric", "603"])
def test_part_that_does_not_fit_the_footprint_is_red(package):
    result = check(part("R1", "4.7k", "0805W8F4701T5E", package=package))
    assert result == {("R1", "match"): "green", ("R1", "package_mismatch"): "red"}


@pytest.mark.parametrize("package", ["R0805", "R_0805_2012Metric", "AXIAL-0.4", "CAP-SMD_L3.5-W2.8", ""])
def test_fitting_or_unknown_footprint_is_not_flagged(package):
    assert check(part("R1", "4.7k", "0805W8F4701T5E", package=package)) == {("R1", "match"): "green"}


def test_size_known_only_from_description_is_yellow():
    result = check(part("R1", "4.7k", "UNKNOWN", description="厚膜电阻 4.7kΩ 0805"))
    assert result == {("R1", "match"): "green", ("R1", "package_doubtful"): "yellow"}


@pytest.mark.parametrize(
    ("component", "expected"),
    [
        (part("C1", "100nF/50V", "CL10B104KO8NNNC"), "red"),
        (part("C1", "100nF", "CL10B104KO8NNNC", voltage_rating="50V"), "red"),
        (part("C1", "100nF 50V", "UNKNOWN", description="100nF 25V X7R"), "red"),
        (part("C1", "100nF/16V", "CC0603KRX7R9BB104"), None),
        (part("C1", "100nF/50V", "CC0603KRX7R9BB104"), None),
        (part("C1", "100nF", "CL10B104KO8NNNC"), None),
    ],
)
def test_part_voltage_below_drawing(component, expected):
    assert check(component).get(("C1", "voltage_below_nominal")) == expected


@pytest.mark.parametrize(
    ("first", "second", "conflict"),
    [
        (part("R1", "10k", supplier_part="C1"), part("R2", "4.7k", supplier_part="C1"), True),
        (part("U1", "A", "LDO-A", supplier_part="C1"), part("U2", "B", "MCU-B", supplier_part="C1"), True),
        (part("R1", "10k", supplier_part="C1"), part("R2", "10k", supplier_part="C1", package="0805"), True),
        (part("R1", "10k", supplier_part="C1"), part("R2", "10K 1%", supplier_part="C1"), False),
        (part("U1", "A", "AB-1", supplier_part="C1"), part("U2", "A", "ab1", supplier_part="C1"), False),
        (part("R1", "10k", supplier_part="-"), part("R2", "4.7k", supplier_part="-"), False),
    ],
)
def test_one_order_number_for_different_parts(first, second, conflict):
    result = check(first, second, rule="R2")
    assert (result.get((first.refdes, "supplier_part_conflict")) == "red") is conflict
    if conflict:
        assert "green" not in result.values()


def test_jlc_template_without_mpn_explains_why_r1_is_grey(tmp_path, capsys):
    path = tmp_path / "bom.csv"
    path.write_text("Comment,Designator,Footprint,JLCPCB Part #\n10k,R1,R0603,C25804\n", encoding="utf-8")
    main(["check", str(path)])
    output = capsys.readouterr().out
    assert "只有商城编号" in output and "厂家料号" in output


# ---------------------------------------------------------------- 实验室：器件会不会烧

def test_power_text():
    assert values.find_powers("厚膜电阻 1% 100mW") == [0.1]
    assert values.find_powers("1/4W 5%") == [0.25]
    assert values.find_powers("RES 1W 2512, 0.5 W") == [1, 0.5]


@pytest.mark.parametrize(
    ("value", "limit", "expected"),
    [
        ("100Ω", {"voltage_max": 24}, ("over_limit", "red")),
        ("1kΩ", {"voltage_max": 8}, ("low_margin", "yellow")),
        ("10kΩ", {"voltage_max": 5}, ("margin_ok", "green")),
        ("0.1Ω", {"current_max": 2}, ("over_limit", "red")),
        ("0.1Ω", {"current_max": 0.2}, ("margin_ok", "green")),
    ],
)
def test_resistor_power(value, limit, expected):
    rails = Rails(components={"R1": ComponentLimit(**limit)})
    component = part("R1", value, description=f"厚膜电阻 {value} 100mW")
    assert check(component, rule="R3", rails=rails) == {("R1", expected[0]): expected[1]}


def test_resistor_without_power_rating_never_passes():
    rails = Rails(components={"R1": ComponentLimit(voltage_max=24)})
    result = check(part("R1", "100Ω", description="电阻 100Ω 75V"), rule="R3", rails=rails)
    assert result == {("R1", "unverified"): "info", ("R1", "margin_ok"): "green"}
    rails = Rails(components={"R1": ComponentLimit(voltage_max=24, rated_power=10)})
    assert check(part("R1", "100Ω"), rule="R3", rails=rails) == {("R1", "low_margin"): "yellow"}


def test_rated_power_in_rails_file(tmp_path):
    path = tmp_path / "rails.yaml"
    path.write_text("components: {R1: {voltage_max: 5, rated_power: 0.1}}", encoding="utf-8")
    assert load_rails(path).components["R1"].rated_power == 0.1
    path.write_text("components: {R1: {rated_power: 0}}", encoding="utf-8")
    with pytest.raises(BomGuardError, match="大于 0"):
        load_rails(path)


# ---------------------------------------------------------------- 报告：结论、追溯、提醒

def report(tmp_path, *arguments):
    html = tmp_path / "r.html"
    code = main([*arguments, "--html", str(html)])
    return code, html.read_text(encoding="utf-8")


def test_report_can_be_traced_to_its_input(tmp_path):
    source = ROOT / "tests" / "fixtures" / "faulty_bom.csv"
    _, text = report(tmp_path, "check", str(source), "--note", "MOCK 演示 <b>")
    assert hashlib.sha256(source.read_bytes()).hexdigest()[:12] in text
    assert "生成时间" in text and "BOMGuard 0." in text and "内置默认规则" in text
    assert "MOCK 演示 &lt;b&gt;" in text


@pytest.mark.parametrize(
    ("rows", "verdict"),
    [
        ("R1,10k,R0603,0603WAF4701T5E,C1", "处理前不要下单"),
        ("R1,10k,R0603,UNKNOWN,C1", "不等于通过"),
        ("R1,10k,R0603,0603WAF1002T5E,C1", "已执行的检查没有发现问题"),
        ("R1,DNP,R0603,,", "没有产生任何检查结果"),
    ],
)
def test_verdict(tmp_path, capsys, rows, verdict):
    path = tmp_path / "bom.csv"
    path.write_text(f"Designator,Value,Footprint,MPN,Supplier Part\n{rows}\n", encoding="utf-8")
    _, text = report(tmp_path, "check", str(path))
    assert verdict in text and verdict in capsys.readouterr().out


def test_reminders_are_in_every_report(tmp_path):
    fixtures = ROOT / "tests" / "fixtures"
    _, text = report(tmp_path, "check", str(fixtures / "clean_bom.csv"))
    assert "下单前仍需人工确认" in text and "极性" in text and "库存" in text
    _, text = report(tmp_path, "diff", str(fixtures / "clean_bom.csv"), str(fixtures / "v2_bom.csv"))
    assert "再对 V2 运行 check" in text


# ---------------------------------------------------------------- 演示

def test_demo_runs_and_shows_every_planted_fault(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("run_demo", ROOT / "examples" / "run_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    assert demo.run(tmp_path) == [0, 1, 1]
    pages = {path.name: path.read_text(encoding="utf-8") for path in tmp_path.glob("*.html")}
    assert len(pages) == 3 and all("MOCK" in page for page in pages.values())
    output = capsys.readouterr().out
    for planted in ("R1 R2：图面 4.7kΩ", "R1 R3：", "R1 C1：", "R3 C1：", "R2 C5：", "同一商城编号", "R4 U1：封装被改动"):
        assert planted in output
