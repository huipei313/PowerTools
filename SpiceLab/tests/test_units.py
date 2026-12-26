import math

import pytest

from spicelab.units import E_SERIES, neighbors, parse_fraction, parse_number, snap


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10k", 1e4), ("4k7", 4700), ("1Meg", 1e6), ("1M", 1e-3), ("100n", 1e-7), ("0.1µ", 1e-7),
        ("2.2uF", 2.2e-6), ("1e-6", 1e-6), ("-3.3", -3.3), ("1mil", 25.4e-6), (5, 5.0), ("10pF", 1e-11),
    ],
)  # fmt: skip
def test_parse_number(text, expected):
    assert parse_number(text) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize("bad", ["", "abc", "1..2", True, None, float("nan"), "{R*2}"])
def test_parse_number_rejects(bad):
    with pytest.raises(ValueError):
        parse_number(bad)


def test_parse_number_has_no_float_tail():
    assert repr(parse_number("3.3u")) == "3.3e-06"


def test_parse_fraction():
    assert parse_fraction("5%") == pytest.approx(0.05)
    assert parse_fraction(0.05) == 0.05


def test_series_tables():
    assert [len(E_SERIES[k]) for k in ("E6", "E12", "E24", "E48", "E96")] == [6, 12, 24, 48, 96]
    assert E_SERIES["E12"] == (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2)
    # E96 标准表抽查（IEC 60063）
    assert {1.02, 1.47, 2.49, 4.99, 6.04, 8.06, 9.76} <= set(E_SERIES["E96"])


@pytest.mark.parametrize(
    ("value", "series", "expected"),
    [
        (4900, "E24", 5100), (4900, "E96", 4870), (9.7e3, "E24", 1e4), (9.9e-9, "E96", 1e-8),
        (1.04e-7, "E24", 1e-7), (3.2e-6, "E24", 3.3e-6), (1000, "E96", 1000),
    ],
)  # fmt: skip
def test_snap(value, series, expected):
    assert snap(value, series) == pytest.approx(expected, rel=1e-9)


def test_snap_is_nearest_everywhere():
    for i in range(400):
        value = 10 ** (-9 + i * 0.037)
        got = snap(value, "E24")
        candidates = [b * 10.0**e for b in E_SERIES["E24"] for e in range(-11, 9)]
        best = min(candidates, key=lambda c: abs(math.log(c / value)))
        assert got == pytest.approx(best, rel=1e-9)


def test_neighbors_respect_bounds():
    assert neighbors(4900, "E24", 2) == [5100, 4700]
    assert neighbors(4900, "E24", 2, high=5000) == [4700, 4300]
    assert neighbors(4900, "E24", 2, low=4800, high=5000) == []


def test_snap_rejects_bad_input():
    with pytest.raises(ValueError):
        snap(0, "E24")
    with pytest.raises(ValueError):
        snap(1, "E7")
