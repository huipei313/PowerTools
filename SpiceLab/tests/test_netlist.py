import pytest

from spicelab.netlist import Netlist, NetlistError, decode_text, encode_netlist, materialize

TEXT = """.tran title line is never a directive
* comment .param R1=1
.param R1=1k C1 = 100n ; inline R1=5
.PARAM Rk={R1*2} f(x)={x} k='a==b'
+ L1=10u
.param mode = if(R1 >= 2, 1, 0)
.subckt cell a b
.param R1=77
R9 a b {R1}
.ends
R1 in out {R1}
Cpar out 0 1p
+ Rser=1m
.options temp=50 reltol=1e-4
.temp 85
.step param R1 list 1 2
.ac dec 10 1 1k
.meas AC fc WHEN mag(V(out))=0.7 FALL=1
.meas AC g FIND V(out) WHEN V(in)=1
.meas total PARAM g*2
.end
.param after=1
"""


def test_structure():
    n = Netlist(TEXT)
    assert n.analyses == {"ac"} and n.parallel_safe
    assert {"r1", "c1", "rk", "l1", "mode"} <= n.parameters.keys()
    assert "after" not in n.parameters
    assert n.parameters["mode"][1] == "if(R1 >= 2, 1, 0)"
    assert n.nominal("c1") == pytest.approx(1e-7)
    assert n.nominal("Rk") is None and n.nominal("missing") is None
    assert {k: m.returns_position for k, m in n.measures.items()} == {"fc": True, "g": False, "total": False}
    assert any(".step" in w for w in n.warnings)


def test_rewrite_params():
    out = Netlist(TEXT).render({"r1": 4700.0, "L1": 2.2e-05, "Rk": "R1*3"})
    assert ".param R1=4700 C1=100n" in out
    assert "L1=2.2e-05" in out and "Rk={R1*3}" in out and "k='a==b'" in out
    assert ".param R1=77" in out  # 子电路内部参数不受影响
    assert "R1 in out {R1}" in out
    reparsed = Netlist(out)
    assert reparsed.nominal("R1") == 4700
    assert reparsed.nominal("C1") == pytest.approx(1e-7)
    assert "\n.step" not in out


def test_rewrite_temperature_replaces_existing():
    out = Netlist(TEXT).render(temperature=-40.0)
    assert out.splitlines()[1] == ".temp -40"
    assert "\n.temp 85" not in out and "temp=50" not in out and "reltol=1e-4" in out


def test_remove_element_with_continuation():
    out = Netlist(TEXT).render(remove=["cpar"])
    active = [line for line in out.splitlines() if not line.startswith("*")]
    assert not any("Cpar" in line or "Rser" in line for line in active)


def test_rewrite_errors():
    n = Netlist(TEXT)
    with pytest.raises(NetlistError):
        n.render({"nope": 1.0})
    with pytest.raises(NetlistError):
        n.render(remove=["R9"])
    with pytest.raises(NetlistError):
        n.render({"R1": "1\n.include evil"})


def test_mixed_or_tran_is_serial():
    assert not Netlist("t\n.tran 1m\n").parallel_safe
    assert not Netlist("t\n.ac dec 1 1 10\n.tran 1m\n").parallel_safe


def test_warns_about_db_extreme():
    assert Netlist("t\n.ac dec 1 1 10\n.meas AC pk MAX db(V(out))\n").warnings
    assert not Netlist("t\n.ac dec 1 1 10\n.meas AC pk MAX mag(V(out))\n").warnings


def test_encodings():
    assert encode_netlist("C1 a 0 1µ") == b"C1 a 0 1u"
    for raw in ("Ω µ".encode(), "Ω µ".encode("utf-8-sig"), "Ω µ".encode("utf-16")):
        assert decode_text(raw) == "Ω µ"
    assert decode_text("Fatal Error: x".encode("utf-16-le")) == "Fatal Error: x"
    assert decode_text(b"-32\xb0") == "-32°"


def test_materialize_copies_nested_dependencies(tmp_path):
    source, work = tmp_path / "src", tmp_path / "work"
    (source / "models").mkdir(parents=True)
    work.mkdir()
    (source / "models" / "a.lib").write_text('.include "b.lib"\n.param x=1\n')
    (source / "models" / "b.lib").write_bytes(b"* \xb5 model\n")
    text = "t\n.include models/a.lib ; note\n.lib missing.lib\n.tran 1m\n"
    target = materialize(text, source, work, "run.cir")
    content = target.read_text()
    assert '.include "dep0_a.lib"' in content and ".lib missing.lib" in content
    assert '.include "dep1_b.lib"' in (work / "dep0_a.lib").read_text()
    assert (work / "dep1_b.lib").read_bytes() == b"* \xb5 model\n"
