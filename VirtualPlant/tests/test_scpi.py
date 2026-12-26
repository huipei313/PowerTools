import pytest
from conftest import PRESETS, ROOT

from virtualplant.errors import ConfigError
from virtualplant.hub import Hub
from virtualplant.protocols.scpi import ScpiError, ScpiInterpreter, compile_header, parse_number


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def bench():
    hub, clock = Hub(PRESETS, "buck_sync"), Clock()
    return hub, ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml", clock), clock


@pytest.mark.parametrize("text, ok", [
    (":VOLT", True), (":SOUR:VOLT", True), (":SOURCE:VOLTAGE:LEVEL", True), (":SOUR:VOLT:LEV", True),
    (":VOLTA", False), (":SOUR", False), (":VOLT:VOLT", False),
])
def test_header_long_short_optional(text, ok):
    assert bool(compile_header("[SOURce]:VOLTage[:LEVel]").fullmatch(text)) is ok


def test_header_with_numeric_suffix_and_bad_syntax():
    assert compile_header("CHANnel1:SCALe").fullmatch(":CHAN1:SCAL")
    assert not compile_header("CHANnel1:SCALe").fullmatch(":CHAN2:SCAL")
    for bad in ("[SOURce:VOLT", "voltage", "VOLT??"):
        with pytest.raises(ConfigError):
            compile_header(bad)


@pytest.mark.parametrize("text, value", [
    ("5", 5), ("-.5", -0.5), ("1.5e3", 1500), ("500mV", 0.5), ("100 mA", 0.1), ("22uH", 22e-6),
    ("100kHz", 1e5), ("1MHZ", 1e6), ("2MAHZ", 2e6), ("3 rpm", 3), ("10K", 1e4),
])
def test_number_suffixes(text, value):
    assert parse_number(text) == pytest.approx(value)


def test_bad_number():
    for text in ("abc", "5parsec", "", "1e"):
        with pytest.raises(ScpiError):
            parse_number(text)


def test_identity_says_simulated(bench):
    _, scpi, _ = bench
    assert "SIMULATED" in scpi.execute("*IDN?")


def test_set_query_measure(bench):
    hub, scpi, _ = bench
    assert scpi.execute("volt 6.5") is None
    assert scpi.execute(":SOURce:VOLTage:LEVel?") == "6.5"
    assert scpi.execute("VOLT 7500mV;VOLT?;VOLT? MAX") == "7.5;20"
    assert scpi.execute("VOLT DEF;VOLT?") == "5"
    scpi.execute("OUTP ON")
    hub.advance(8000)
    assert scpi.execute("OUTP?") == "1"
    assert float(scpi.execute("MEAS:VOLT?")) == pytest.approx(5, rel=0.02)
    assert scpi.execute("SYST:ERR?") == '0,"No error"'


def test_compound_path_inheritance(bench):
    hub, scpi, _ = bench
    scpi.execute("VOLT:PROT 8;:CURR:PROT 9")
    assert scpi.execute("OUTP:PROT:TRIP?;CLE;:VOLT:PROT?") == "0;8"
    assert hub.sim.values["ocp"] == 9
    assert not scpi.errors


@pytest.mark.parametrize("line, code", [
    ("NOPE 1", -113), ("MEAS:VOLT 3", -113), ("VOLT", -109), ("VOLT 1,2", -108), ("VOLT 999", -222),
    ("VOLT abc", -104), ("OUTP MAYBE", -224), ("SPE 100", -241), ('FAUL:INJ "ghost"', -241),
    ("MEAS:VOLT? 1", -108), ("*RST 1", -108),
])
def test_errors_are_queued(bench, line, code):
    _, scpi, _ = bench
    assert scpi.execute(line) is None
    assert scpi.execute("SYST:ERR?").startswith(f"{code},")
    assert scpi.execute("SYST:ERR?") == '0,"No error"'


def test_error_queue_overflow_and_clear(bench):
    _, scpi, _ = bench
    for _ in range(30):
        scpi.execute("NOPE")
    assert len(scpi.errors) == 20 and scpi.errors[-1].startswith("-350")
    scpi.execute("*CLS")
    assert not scpi.errors


def test_same_map_works_for_other_presets(bench):
    hub, scpi, _ = bench
    scpi.execute('SYST:PRES "dc_motor_pid"')
    assert scpi.execute("SYST:PRES?") == "dc_motor_pid"
    scpi.execute("SPE 1000;:OUTP ON")
    hub.advance(20_000)
    assert float(scpi.execute("MEAS:SPE?")) == pytest.approx(1000, rel=0.02)
    assert not scpi.errors


def test_param_fault_and_protection_commands(bench):
    hub, scpi, _ = bench
    scpi.execute('PAR "kp_v",3.3')
    assert scpi.execute('PAR? "kp_v"') == "3.3"
    scpi.execute("OUTP ON;:FAUL:INJ oc_latch")
    hub.advance(5)
    assert scpi.execute("OUTP?;:OUTP:PROT:TRIP?;:FAUL:ACT?") == "0;ocp;oc_latch"
    scpi.execute("OUTP ON")
    assert scpi.execute("SYST:ERR?").startswith("-221")
    scpi.execute("FAUL:CLE")
    hub.advance(1)
    scpi.execute("OUTP:PROT:CLE;:OUTP ON")
    assert hub.sim.output


def test_heartbeat_timeout_shuts_down_safely(bench):
    hub, scpi, clock = bench
    scpi.execute("SYST:HEAR:TIM 2;:OUTP ON")
    hub.advance(8000)
    clock.now = 1.9
    assert not scpi.poll_watchdog()
    scpi.execute("SYST:HEAR")
    clock.now = 3.8
    assert not scpi.poll_watchdog() and hub.sim.output
    clock.now = 4.0
    assert scpi.poll_watchdog()
    assert not hub.sim.output and hub.sim.sig["duty_cmd"] == 0
    hub.advance(300)
    assert hub.sim.sig["il"] == 0
    assert scpi.execute("SYST:ERR?").startswith("-365")


def test_heartbeat_ignores_output_enabled_elsewhere(bench):
    hub, scpi, clock = bench
    scpi.execute("*IDN?")
    hub.set_output(True)
    clock.now = 100
    assert not scpi.poll_watchdog() and hub.sim.output


def test_heartbeat_can_be_disabled(bench):
    hub, scpi, clock = bench
    scpi.execute("SYST:HEAR:STAT OFF;:OUTP ON")
    clock.now = 100
    assert not scpi.poll_watchdog() and hub.sim.output


def test_lost_commands_do_not_feed_heartbeat(bench):
    hub, _, clock = bench
    hub.load_preset("four_switch_buckboost")
    scpi = ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml", clock)
    scpi.execute("OUTP ON")
    hub.inject_fault("scpi_loss")
    hub.advance(1)
    clock.now = 2.9
    assert scpi.execute("*IDN?") is None
    clock.now = 3.1
    assert scpi.poll_watchdog() and not hub.sim.output


def test_heartbeat_cancels_pending_auto_retry(bench):
    hub, _, clock = bench
    hub.load_preset("four_switch_buckboost")
    scpi = ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml", clock)
    scpi.execute("OUTP ON")
    hub.advance(3000)
    hub.inject_fault("oc_latch")
    hub.advance(5)
    hub.clear_fault()
    assert not hub.sim.output
    clock.now = 10
    assert scpi.poll_watchdog()
    hub.advance(30_000)
    assert not hub.sim.output


def test_map_is_fully_declarative(tmp_path):
    path = tmp_path / "map.yaml"
    path.write_text('commands:\n  - {header: "FOO:BAR", param: "@voltage_set", scale: 0.001, format: ".1f"}\n'
                    '  - {header: "HELLo", text: "world"}\n', encoding="utf-8")
    hub = Hub(PRESETS, "buck_sync")
    scpi = ScpiInterpreter(hub, path)
    scpi.execute("FOO:BAR 3300")
    assert hub.sim.values["vref"] == pytest.approx(3.3)
    assert scpi.execute("FOO:BAR?;:HELL?") == "3300.0;world"
    assert scpi.execute("*IDN?") is None


@pytest.mark.parametrize("entry", [
    '{header: "A"}', '{header: "A", param: x, text: y}', '{header: "A", action: ghost}',
    '{header: "A", text: y, access: z}', '{header: "A", param: x, scale: 0}',
])
def test_bad_maps_are_rejected(tmp_path, entry):
    path = tmp_path / "map.yaml"
    path.write_text(f"commands:\n  - {entry}\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        ScpiInterpreter(Hub(PRESETS, "buck_sync"), path)
