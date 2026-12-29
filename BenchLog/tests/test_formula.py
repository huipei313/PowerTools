import math
import time

import pytest

from benchlog.formula import Formula, FormulaError


@pytest.mark.parametrize("text, values, expected", [
    ("(Vout * Iout) / (Vin * Iin)", {"Vout": 5, "Iout": 2, "Vin": 12, "Iin": 1}, 10 / 12),
    ("Vpp / Vout * 100", {"Vpp": 0.05, "Vout": 5}, 1.0),
    ("-a + +b ** 2", {"a": 1, "b": 3}, 8.0),
    ("max(a, b, 3) - min(a, b)", {"a": 1, "b": 2}, 2.0),
    ("sqrt(abs(a)) + log10(100) + ln(exp(1)) + pi", {"a": -4}, 5 + math.pi),
])
def test_valid_formulas(text, values, expected):
    assert Formula(text).evaluate(values) == pytest.approx(expected)


@pytest.mark.parametrize("text", [
    "__import__('os').system('echo x')",
    "().__class__.__bases__",
    "Vin.real",
    "Vin[0]",
    "[x for x in (1, 2)]",
    "(lambda: 1)()",
    "a if b else c",
    "a and b",
    "a < b",
    "a // b",
    "a % b",
    "a | b",
    "(x := 1)",
    "f'{a}'",
    "'text'",
    "True",
    "1j",
    "open(a)",
    "eval(a)",
    "sqrt",
    "sqrt(a, b)",
    "max(*a)",
    "max(a, b, key=a)",
    "sqrt(abs)(a)",
    "a = 1",
    "a; b",
    "",
    "1e999",
    "9" * 400,
    "a" * 501,
    "(" * 150 + "a" + ")" * 150 + "+",
    "-" * 100 + "a",
])
def test_rejected_at_parse_time(text):
    with pytest.raises(FormulaError):
        Formula(text)


@pytest.mark.parametrize("text, values, message", [
    ("a / b", {"a": 1, "b": 0}, "除数为 0"),
    ("a / b", {"a": 1}, "缺少输入：b"),
    ("sqrt(a)", {"a": -1}, "定义域"),
    ("a ** 0.5", {"a": -1}, "有限实数"),
    ("abs(a ** 0.5)", {"a": -4}, "有限实数"),
    ("1 / (a * a)", {"a": 1e300}, "有限实数"),
    ("max(1, a * a - a * a)", {"a": 1e300}, "有限实数"),
    ("exp(a)", {"a": 1e6}, "溢出"),
    ("a * a", {"a": 1e300}, "有限实数"),
])
def test_runtime_errors(text, values, message):
    with pytest.raises(FormulaError, match=message):
        Formula(text).evaluate(values)


def test_power_tower_cannot_hang():
    start = time.perf_counter()
    with pytest.raises(FormulaError, match="溢出"):
        Formula("9 ** 9 ** 9 ** 9").evaluate({})
    assert time.perf_counter() - start < 1
