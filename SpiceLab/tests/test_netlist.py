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


def test_threads_option_is_added_unless_present():
    assert Netlist(TEXT).render(threads=1).splitlines()[1] == ".options threads=1"
    assert "threads" not in Netlist(TEXT).render()
    own = "t\n.options reltol=1e-4 threads=4\n.tran 1m\n"
    assert Netlist(own).render(threads=1) == own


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


@pytest.mark.parametrize("encoding", ["utf-8", "gbk"])
def test_materialize_non_ascii_names_and_data_files(tmp_path, encoding):
    source, work = tmp_path / "源 目录", tmp_path / "work"
    source.mkdir()
    work.mkdir()
    (source / "模型 a.lib").write_bytes('.include "嵌套.lib"\n'.encode(encoding))
    (source / "嵌套.lib").write_text(".param x=1\n")
    (source / "drive.txt").write_text("0 0\n1 1\n")
    text = 't\n.include "模型 a.lib"\nV1 a 0 PWL file=drive.txt\nV2 b 0 PWL file="missing.txt"\n'
    lines = materialize(text, source, work, "run.cir").read_text().splitlines()
    names = sorted(p.name for p in work.iterdir())
    assert len(names) == 4 and all(n.isascii() for n in names)
    assert '.include "dep1_' in (work / lines[1].split('"')[1]).read_text()
    assert lines[2] == 'V1 a 0 PWL file="dep2_drive.txt"' and lines[3].endswith('file="missing.txt"')


def test_asc_schematic_hint(tmp_path):
    path = tmp_path / "x.asc"
    path.write_text("Version 4\nTEXT 0 0 Left 2 !.tran 1m\n")
    with pytest.raises(NetlistError, match="-netlist x.asc"):
        Netlist.load(path)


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


def test_comments_and_blank_lines_between_continuations():
    text = "t\n.param A=1k\n* note\n+ B=2k\n\n+ C=3k\nC1 a 0 1n\n* note\n+ Rser=1m\nR1 a 0 {A}\n.tran 1m\n"
    n = Netlist(text)
    assert [n.nominal(k) for k in "ABC"] == [1000, 2000, 3000]
    assert Netlist(n.render({"B": 5.0})).nominal("B") == 5
    # 续行必须随元件一起移除，否则会接到上一个元件后面
    assert "Rser" not in "".join(x for x in n.render(remove=["C1"]).splitlines() if not x.startswith("*"))


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (".params A=1k B=2k", {"a": "1k", "b": "2k"}),
        (".param A 1k", {"a": "1k"}),
        (".param A 1k B=2k", {"a": "1k", "b": "2k"}),
        (".param A   =  1k", {"a": "1k"}),
        (".param A {B * 2}", {"a": "{B * 2}"}),
        (".parameter A\t=\t1k", {"a": "1k"}),
    ],
)
def test_param_forms(line, expected):
    assert {k: v[1] for k, v in Netlist(f"t\n{line}\n.op\n").parameters.items()} == expected


def test_directive_prefixes():
    n = Netlist("t\n.transient 1m\n.measurement TRAN m MAX V(a)\n.opt threads=2 temp=5\n.temperature 85\n")
    assert n.analyses == {"tran"} and not n.parallel_safe
    assert "m" in n.measures and n.sets_threads
    out = n.render(temperature=0.0)
    assert "\n.temperature" not in out and "temp=5" not in out


def test_temperature_list_keeps_first():
    n = Netlist("t\n.temp 27, 85\n.ac dec 1 1 10\n")
    assert n.warnings and "\n.temp 27\n" in n.render()
    assert not Netlist("t\n.temp {a + b}\n.ac dec 1 1 10\n").warnings


def test_position_measures():
    kinds = Netlist(
        "t\n.tran 1m\n.meas a V(x) WHEN V(x)=1\n.meas TRAN b FIND V(x) WHEN V(x)=1\n"
        ".meas TRAN c DERIV V(x) WHEN V(x)=1\n.meas TRAN d when V(x)=1\n.meas TRAN e MAX V(x)\n"
    ).measures
    assert {k: m.returns_position for k, m in kinds.items()} == {"a": True, "b": False, "c": False, "d": True, "e": False}


def test_materialize_pwl_in_parentheses(tmp_path):
    (tmp_path / "d.txt").write_text("0 0\n")
    (tmp_path / "e(1).txt").write_text("0 0\n")
    work = tmp_path / "work"
    work.mkdir()
    text = 't\nV1 a 0 PWL(file=d.txt)\nV2 b 0 PWL(file="d.txt")\nV3 c 0 PWL file=e(1).txt\n.library d.txt\n'
    lines = materialize(text, tmp_path, work, "run.cir").read_text().splitlines()
    assert lines[1:] == [
        'V1 a 0 PWL(file="dep0_d.txt")',
        'V2 b 0 PWL(file="dep0_d.txt")',
        'V3 c 0 PWL file="dep1_e_1_.txt"',
        '.library "dep0_d.txt"',
    ]


def test_lib_section_keeps_single_quotes(tmp_path):
    """AUDIT SL-P1-01：LTspice 24 只识别 .lib '文件' 节名 这一种写法。"""
    (tmp_path / "my sec.lib").write_text(".lib TT\n.param Z=1k\n.endl TT\n")
    work = tmp_path / "work"
    work.mkdir()
    out = materialize("t\n.lib 'my sec.lib' TT ; note\n", tmp_path, work, "run.cir").read_text()
    assert ".lib 'dep0_my_sec.lib' TT ; note" in out
    assert (work / "dep0_my_sec.lib").read_text().startswith(".lib TT")


@pytest.mark.parametrize(
    ("line", "warned"),
    [(".lib s.lib TT", True), ('.lib "s.lib" TT', True), (".lib 's.lib' TT", False), (".lib s.lib", False)],
)
def test_lib_section_syntax_hint(tmp_path, line, warned):
    (tmp_path / "s.lib").write_text("* lib\n")
    (tmp_path / "n.cir").write_text(f"t\n{line}\n.tran 1m\n")
    assert any("单引号" in w for w in Netlist.load(tmp_path / "n.cir").warnings) is warned


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (".options temp={25 + 5}", None),
        (".options temp='25 + 5' reltol=1e-4", "reltol=1e-4"),
        (".options reltol=1e-4 temp = 50 abstol=1p", "abstol=1p"),
        (".options temp=25", None),
    ],
)
def test_options_temp_expression_is_removed_whole(options, expected):
    """AUDIT SL-P1-02"""
    out = Netlist(f"t\n{options}\n.op\n").render(temperature=85.0).splitlines()
    left = [line for line in out if line.startswith(".options")]
    assert out[1] == ".temp 85" and not any("temp" in x or "+ 5" in x for x in left)
    assert (expected in left[0]) if expected else left == []


@pytest.mark.parametrize("micro", [b"\xa6\xcc", b"?\xa6\xcc", b"\xc2\xb5", b"\xce\xbc", b"\xb5"])
def test_every_micro_encoding_becomes_u(tmp_path, micro):
    (tmp_path / "m.lib").write_bytes(b".param Cx=0.1" + micro + b"\r\n")
    (tmp_path / "n.net").write_bytes(b"t\r\n.include m.lib\r\n.param C=0.1" + micro + b"\r\nC1 a 0 0.1" + micro + b"\r\n.tran 1m\r\n")
    netlist = Netlist.load(tmp_path / "n.net")
    assert netlist.nominal("C") == pytest.approx(1e-7) and netlist.warnings == []
    work = tmp_path / "work"
    work.mkdir()
    assert "C1 a 0 0.1u" in materialize(netlist.render(), tmp_path, work, "run.cir").read_text()
    # 依赖文件：多字节写法要纠正，cp1252 的 µ LTspice 本来就能识别
    assert (work / "dep0_m.lib").read_bytes().strip() in (b".param Cx=0.1u", b".param Cx=0.1\xb5")


def test_unrecoverable_unit_is_reported(tmp_path):
    (tmp_path / "n.net").write_text("t\nC1 a 0 0.1??\nR1 a 0 {if(1>2,3,4)}\n.tran 1m\n")
    warnings = Netlist.load(tmp_path / "n.net").warnings
    assert len(warnings) == 1 and "C1 a 0 0.1??" in warnings[0]
