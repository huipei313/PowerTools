import pytest

from bomguard.config import load_rules
from bomguard.partnumber import decode_from_description, decode_part
from bomguard.values import CAPACITOR, RESISTOR, find_values, find_voltages, format_value, parse_nominal

R1 = load_rules()["rules"]["R1"]
PATTERNS = R1["part_number_patterns"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("4.7kΩ", 4700), ("4.7K\u2126", 4700), ("4K7", 4700), ("4k7", 4700), ("4.7 kOhms", 4700), ("4.7千欧", 4700),
        ("5.1Ω", 5.1), ("5.1R", 5.1), ("5R1", 5.1), ("330欧", 330), ("0R", 0), ("0Ω", 0), ("10", 10),
        ("1M", 1e6), ("1MΩ", 1e6), ("2mΩ", 0.002), ("R010", 0.01), ("10K 1%", 1e4), ("10k/0805", 1e4),
    ],
)
def test_resistor_nominal(text, expected):
    assert parse_nominal(text, RESISTOR).primary == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1uF", 1e-6), ("1µF", 1e-6), ("1μF", 1e-6), ("100nF", 1e-7), ("100n", 1e-7), ("0.1uF/50V", 1e-7),
        ("4u7", 4.7e-6), ("4n7", 4.7e-9), ("10pF", 1e-11), ("104", 1e-7), ("1000uF 25V", 1e-3),
    ],
)
def test_capacitor_nominal(text, expected):
    assert parse_nominal(text, CAPACITOR).primary == pytest.approx(expected)


@pytest.mark.parametrize("text", ["", "DNP", "0805W8F4701T5E", "R0603", "LM358"])
def test_unparseable_nominal(text):
    assert parse_nominal(text, RESISTOR) is None


def test_bare_code_keeps_both_readings():
    nominal = parse_nominal("472", RESISTOR)
    assert nominal.primary == 472
    assert nominal.alternatives == (4700,)


def test_description_ignores_tolerance_package_power_and_tempco():
    text = "厚膜电阻 4.7kΩ ±1% 125mW R0603 ±100ppm/℃"
    assert find_values(text, RESISTOR) == [4700]
    assert find_values("2.2pF ±0.25pF 50V C0G", CAPACITOR) == pytest.approx([2.2e-12])
    assert find_voltages("2.2pF ±0.25pF 50V C0G") == [50]


@pytest.mark.parametrize(
    ("mpn", "value"),
    [
        ("0805W8F4701T5E", 4700), ("0805W8F4700T5E", 470), ("0603WAF0000T5E", 0), ("0805W8F100JT5E", 10),
        ("0603WAF100KT5E", 1), ("25121WF100LT4E", 0.1), ("25121WF100MT4E", 0.01), ("0603WAJ0103T5E", 1e4),
        ("RC0402FR-074K7L", 4700), ("RC0603FR-0710RL", 10), ("RC0402JR-070RL", 0), ("PA2512FKF070R005E", 0.005),
        ("RC-02W1001FT", 1000), ("RS-03K472JT", 4700), ("RC-02W2R2JT", 2.2), ("MFJ06HR010FT", 0.01),
        ("WR06X1002FTL", 1e4), ("WR06X103 JTL", 1e4), ("CR0603J5K10P05Z", 5100), ("ERJ-3EKF1002V", 1e4),
        ("ERJ-6GEYJ103V", 1e4), ("CRCW060310K0FKEA", 1e4), ("CRCW06030000Z0EA", 0), ("WSL2512R0100FEA", 0.01),
    ],
)
def test_resistor_part_numbers(mpn, value):
    decoded = decode_part(mpn, PATTERNS)
    assert decoded.kind == RESISTOR and decoded.confident
    assert decoded.value == pytest.approx(value)


@pytest.mark.parametrize(
    ("mpn", "value", "voltage"),
    [
        ("CL21B105KBFNNNE", 1e-6, 50), ("CL10B104KO8NNNC", 1e-7, 16), ("CL05A105KQ5NNNC", 1e-6, 6.3),
        ("CC0603KRX7R9BB104", 1e-7, 50), ("CC0805KKX5R5BB106", 1e-5, 6.3), ("0603B104K500NT", 1e-7, 50),
        ("0603X106M6R3NT", 1e-5, 6.3), ("0402CG100J500NT", 1e-11, 50), ("0603B104K500CT", 1e-7, 50),
        ("GRM188R61A106KE69D", 1e-5, 10), ("GRM155R71C104KA88D", 1e-7, 16), ("C1608X7R1H104K080AA", 1e-7, 50),
        ("C0603C104K5RACTU", 1e-7, 50), ("06035C104KAT2A", 1e-7, 50), ("0603YC104KAT2A", 1e-7, 16),
    ],
)
def test_capacitor_part_numbers(mpn, value, voltage):
    decoded = decode_part(mpn, PATTERNS)
    assert decoded.kind == CAPACITOR and decoded.confident
    assert decoded.value == pytest.approx(value)
    assert decoded.voltage == voltage


def test_bare_codes_follow_designator_kind():
    assert decode_part("472", PATTERNS, RESISTOR).value == 4700
    assert decode_part("4R7", PATTERNS, RESISTOR).value == 4.7
    assert decode_part("472", PATTERNS, CAPACITOR).value == pytest.approx(4.7e-9)
    assert decode_part("105", PATTERNS, CAPACITOR).value == pytest.approx(1e-6)
    assert decode_part("105", PATTERNS) is None
    embedded = decode_part("CAP_105K_16V", PATTERNS, CAPACITOR)
    assert embedded.value == pytest.approx(1e-6) and not embedded.confident


@pytest.mark.parametrize("mpn", ["", "STM32F103C8T6", "AMS1117-3.3", "SS34", "SYNTH-UNKNOWN-R"])
def test_unrelated_part_numbers_are_not_decoded(mpn):
    assert decode_part(mpn, PATTERNS, RESISTOR) is None


def test_unknown_voltage_code_is_not_guessed():
    assert decode_part("CL21B105KZFNNNE", PATTERNS).voltage is None


def test_part_number_inside_description():
    assert decode_from_description("贴片电阻 (0805W8F4701T5E) 4.7k", PATTERNS).value == 4700


@pytest.mark.parametrize(
    ("value", "kind", "text"),
    [(4700, RESISTOR, "4.7kΩ"), (0.01, RESISTOR, "10mΩ"), (0, RESISTOR, "0Ω"), (1e-7, CAPACITOR, "100nF"),
     (1e-6, CAPACITOR, "1uF"), (4.7e-4, CAPACITOR, "470uF"), (2.2e-12, CAPACITOR, "2.2pF")],
)
def test_format_value(value, kind, text):
    assert format_value(value, kind) == text
