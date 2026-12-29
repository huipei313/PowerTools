import pytest

from spicelab.logparse import parse_log

# 以下片段取自 LTspice 24.0.12 的真实输出格式。
AC_LOG = """LTspice 24.0.12 for Windows
Circuit: * probe=1
Start Time: Sat Dec 26 22:43:02 2026
solver = Normal
Maximum thread count: 20
tnom = 27
temp = 27
.OP point found by inspection.

g: v(out)=(-1.44507dB,-32.1419°) at 1000
gdb: db(v(out))=(14.1214dB,-106.519°) at 1000
ph: ph(v(out))=(30.1414dB,180°) at 1000
gp: 20*log10(abs(g))=(3.19778dB,180°)
f3db: mag(v(out))=0.7071 AT 1591.65
w: v(out)=(-3.01057dB,-44.9968°) at 1591.65
bw=1985.97 FROM 770.744 TO 2756.71
cart: v(out)=(0.5,-0.25) at 1000

Measurement "never" FAIL'ed

Total elapsed time: 0.022 seconds.
"""


def value(result, name, component="auto"):
    return result.measurements[name].component(component)


def test_ac_values():
    r = parse_log(AC_LOG)
    assert r.version == "LTspice 24.0.12" and r.errors == []
    assert set(r.measurements) == {"g", "gdb", "ph", "gp", "f3db", "w", "bw", "cart", "never"}
    assert value(r, "g") == pytest.approx(0.84673, rel=1e-4)
    assert value(r, "g", "db") == pytest.approx(-1.44507)
    assert value(r, "g", "deg") == pytest.approx(-32.1419)
    assert value(r, "gdb") == pytest.approx(-1.445, abs=1e-3)  # 还原 db() 的真实值
    assert value(r, "ph") == pytest.approx(-32.142, abs=1e-3)
    assert value(r, "gp") == pytest.approx(-1.445, abs=1e-3)
    assert value(r, "f3db") == 1591.65
    assert value(r, "w", "db") == pytest.approx(-3.01057)
    assert value(r, "bw") == 1985.97
    assert (value(r, "cart", "re"), value(r, "cart", "im")) == (0.5, -0.25)
    assert value(r, "never") is None


def test_tran_values_and_scientific_notation():
    r = parse_log(
        "vavg: AVG(v(out))=0.500484 FROM 0.001 TO 0.005\n"
        "tr=2.196e-04 FROM 1.10303e-05 TO 0.00023063\n"
        "neg: v(a)=-1.5E+03 at 0.001\n"
        "d: v(out)=0.5 AT 1.18504e-04\n"
        "i: g-1=-0.485554\n"
        "h: 1/0=inf\n"
        "q: x=1.#QNAN\n"
        "n: sqrt(-1)=-nan(ind)\n"
    )
    expected = {"vavg": 0.500484, "tr": 2.196e-4, "neg": -1500, "d": 1.18504e-4, "i": -0.485554}
    assert {k: value(r, k) for k in expected} == pytest.approx(expected)
    assert all(value(r, k) is None for k in ("h", "q", "n"))


def test_netlist_kind_overrides_case():
    line = "x: v(out)=0.5 at 0.002\n"
    assert value(parse_log(line), "x") == 0.5
    assert value(parse_log(line, {"X": True}), "x") == 0.002
    assert value(parse_log("x: v(a)=0.5 AT 0.002\n", {"x": False}), "x") == 0.5


def test_zero_magnitude_and_failures():
    r = parse_log('z: v(a)=(-infdB,0°) at 1\nMeasurement "Bad" FAILED\n')
    assert value(r, "z") == 0 and value(r, "z", "db") is None
    assert value(r, "bad") is None


@pytest.mark.parametrize(
    "line",
    [
        'Fatal Error:  Unable to find definition of model "nope"',
        "Fatal Error: r1: Resistance must not be zero.",
        "Analysis failed: Time step too small; time = 1e-6, timestep = 1e-19",
        "Singular matrix: Check node n001",
        'Error: undefined symbol in: "[nope]"',
    ],
)
def test_fatal_errors(line):
    assert parse_log(line).errors == [line]


def test_recovered_convergence_is_not_fatal():
    log = "Direct Newton iteration failed to find .op point.\nStarting Gmin stepping\nGmin stepping succeeded in finding the operating point.\n"
    assert parse_log(log).errors == []


def test_when_echoes_non_numeric_expressions():
    # 取自 LTspice 24.0.12 实际输出
    log = "t1: v(a)=v(b) AT 0.0005\nt2: v(a)=300m AT 0.0003\nt4: v(a)=vth/2 AT 0.0002\nt6: v(b)=0.5 at 0.0005\nt12: v(a)==v(b)=0 at 0.0002\n"
    r = parse_log(log)
    assert {k: value(r, k) for k in r.measurements} == {"t1": 5e-4, "t2": 3e-4, "t4": 2e-4, "t6": 0.5, "t12": 0}


def test_user_text_is_not_an_error():
    log = "Circuit: * singular matrix demo, fatal error study\n.meas tran x max v(fatal error)\n"
    r = parse_log(log)
    assert r.errors == [] and not r.fatal


def test_fatal_and_suspect_are_distinguished():
    assert parse_log("Heightened Def Con from 0.0016 +++Fatal Error: Analysis:  Time step too small").fatal
    r = parse_log('    Error: undefined symbol in: "[nope]"\n  Error: "k" is a reserved constant name.\n')
    assert len(r.errors) == 2 and not r.fatal
