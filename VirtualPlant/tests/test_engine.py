import math
import re

import pytest
from conftest import PRESET_NAMES, PRESETS, ROOT

from virtualplant.engine.preset import load_preset, parse_preset
from virtualplant.errors import ConfigError, OutputLockedError, ParamRangeError, ParamValueError, UnknownNameError
from virtualplant.plants.base import pwm_fraction
from virtualplant.plugins import BUILTIN


def column(sim, rows, signal):
    i = [c.signal for c in sim.preset.channels].index(signal)
    return [r[i] for r in rows]


def mean(values):
    return sum(values) / len(values)


SETTLED = {
    "buck_sync": ("vout", "vref", 0.01, 0.02),
    "four_switch_buckboost": ("vout", "vref", 0.03, 0.02),
    "dc_motor_pid": ("speed_rpm", "speed_ref", 1.0, 0.01),
    "rlc_second_order": ("v_c", "vset", 0.03, 0.01),
}


def test_every_preset_is_covered():
    assert set(SETTLED) == set(PRESET_NAMES)


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_preset_runs_and_reaches_setpoint(make_sim, name):
    signal, ref, duration, tolerance = SETTLED[name]
    sim = make_sim(name)
    idle = sim.run(200)
    assert all(math.isfinite(v) for row in idle for v in row)
    sim.set_output(True)
    rows = sim.run(round(duration / sim.dt))
    assert len(rows) == round(duration / sim.dt) // sim.preset.sample_every
    tail = column(sim, rows, signal)[-len(rows) // 10:]
    assert mean(tail) == pytest.approx(sim.values[ref], rel=tolerance)
    assert sim.trip is None


def test_engine_and_protocols_do_not_name_any_plant():
    names = [n for n in BUILTIN["plant"] if n != "c_shared"] + ["buck", "motor", "rlc", "vout", "vref"]
    pattern = re.compile("|".join(names), re.I)
    sources = [*(ROOT / "src/virtualplant/engine").glob("*.py"), *(ROOT / "src/virtualplant/protocols").glob("*.py"),
               ROOT / "src/virtualplant/hub.py", ROOT / "src/virtualplant/app.py"]
    assert len(sources) > 8
    for path in sources:
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name


def test_pwm_fraction_is_volt_second_exact():
    for duty in (0.0, 0.1, 0.37, 0.5, 0.93, 1.0):
        assert sum(pwm_fraction(k * 0.07, 0.07, duty) * 0.07 for k in range(100)) == pytest.approx(7 * duty, abs=0.07)
        assert pwm_fraction(0.3, 3.0, duty) == pytest.approx(duty)
        assert sum(pwm_fraction(k / 10, 0.1, duty) for k in range(10)) == pytest.approx(10 * duty)


def test_buck_ripple_matches_theory(make_sim):
    sim = make_sim("buck_sync", rds_on=0.001, dcr=0.001)
    sim.set_output(True)
    sim.run(10_000)
    il = column(sim, sim.run(1000), "il")
    v = sim.values
    duty = v["vref"] / v["vin"]
    theory = (v["vin"] - v["vref"]) * duty / (v["l"] * v["fsw"])
    assert max(il) - min(il) == pytest.approx(theory, rel=0.08)

    sim.set_params({"ripple": False})
    sim.run(5000)
    il = column(sim, sim.run(1000), "il")
    assert max(il) - min(il) < 0.1 * theory
    assert mean(il) == pytest.approx(v["vref"] / v["r_load"], rel=0.03)


def test_rlc_overshoot_matches_second_order_theory(make_sim):
    sim = make_sim("rlc_second_order", r_load=100000)
    sim.set_output(True)
    peak = max(column(sim, sim.run(4000), "v_c"))
    v = sim.values
    zeta = v["r"] / 2 * math.sqrt(v["c"] / v["l"])
    theory = math.exp(-math.pi * zeta / math.sqrt(1 - zeta**2))
    assert peak / v["vset"] - 1 == pytest.approx(theory, abs=0.03)


def test_rlc_pid_removes_overshoot(make_sim):
    sim = make_sim("rlc_second_order", closed_loop=True)
    sim.set_output(True)
    v_c = column(sim, sim.run(4000), "v_c")
    assert max(v_c) < 1.05 * sim.values["vset"]
    assert v_c[-1] == pytest.approx(sim.values["vset"], rel=0.01)


def test_motor_steady_state_matches_theory(make_sim):
    sim = make_sim("dc_motor_pid")
    sim.set_output(True)
    sim.run(20_000)
    ia = mean(column(sim, sim.run(5000), "ia"))
    v = sim.values
    w = v["speed_ref"] * 2 * math.pi / 60
    assert ia == pytest.approx((v["t_load"] + v["b"] * w) / v["ke"], rel=0.02)


@pytest.mark.parametrize("vin", [12, 20, 36])
def test_four_switch_regulates_across_regions(make_sim, vin):
    sim = make_sim("four_switch_buckboost", vin=vin)
    sim.set_output(True)
    sim.run(30_000)
    assert mean(column(sim, sim.run(2000), "vout")) == pytest.approx(20, rel=0.02)
    mod = mean([sim.sig["mod_cmd"]])
    assert mod > 1.2 if vin == 12 else mod < 0.8 if vin == 36 else 0.9 < mod < 1.2


def test_output_off_is_safe(make_sim):
    sim = make_sim("buck_sync")
    sim.set_output(True)
    sim.run(8000)
    sim.set_output(False)
    sim.run(200)
    assert sim.sig["duty_cmd"] == 0
    assert sim.sig["il"] == 0
    sim.run(10_000)
    assert sim.sig["vout"] < 0.01


def test_params_are_validated_atomically(make_sim):
    sim = make_sim("buck_sync")
    before = dict(sim.values)
    with pytest.raises(ParamRangeError):
        sim.set_params({"vref": 6, "vin": 1e9})
    with pytest.raises(UnknownNameError):
        sim.set_params({"vref": 6, "nope": 1})
    with pytest.raises(ParamRangeError):
        sim.set_params({"vref": 10**400})
    for bad in (float("nan"), "5", None, True):
        with pytest.raises(ParamValueError):
            sim.set_params({"vref": bad})
    assert sim.values == before


def test_same_seed_is_reproducible(make_sim):
    runs = []
    for _ in range(2):
        sim = make_sim("dc_motor_pid")
        sim.set_output(True)
        runs.append(sim.run(2000))
    assert runs[0] == runs[1]


def test_retry_protection_and_manual_off_cancels_retry(make_sim):
    sim = make_sim("four_switch_buckboost")
    sim.set_output(True)
    sim.run(5000)
    sim.faults.inject("oc_latch", sim.t)
    sim.run(10)
    assert sim.trip["id"] == "ocp" and not sim.output
    sim.faults.clear("oc_latch")
    sim.run(12_000)
    assert sim.output and sim.trip is None

    sim.faults.inject("oc_latch", sim.t)
    sim.run(10)
    sim.faults.clear()
    sim.set_output(False)
    sim.run(20_000)
    assert not sim.output


def test_diverging_plant_trips_instead_of_emitting_nan(make_sim):
    sim = make_sim("rlc_second_order")
    sim.set_output(True)
    sim.plant.v = float("inf")
    rows = sim.run(10)
    assert sim.trip["id"] == "numeric" and not sim.output
    assert all(math.isfinite(v) for row in rows for v in row)
    with pytest.raises(OutputLockedError):
        sim.set_output(True)


def base_preset():
    import yaml
    return yaml.safe_load((PRESETS / "buck_sync.yaml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(typo=1), "未知字段"),
    (lambda d: d["params"]["vin"].update(value=1e9), "min <= value <= max"),
    (lambda d: d["params"].pop("esr"), "esr"),
    (lambda d: d["controllers"][0].update(feedback="ghost"), "ghost"),
    (lambda d: d["protections"][0].update(op="=="), "op"),
    (lambda d: d["faults"][0].update(target="ghost"), "ghost"),
    (lambda d: d["faults"][0].update(type="ghost"), "ghost"),
    (lambda d: d["channels"][0].update(signal="ghost"), "ghost"),
    (lambda d: d["plant"].update(type="ghost"), "ghost"),
])
def test_bad_presets_are_rejected_with_reason(tmp_path, mutate, message):
    from virtualplant.engine.simulator import Simulator
    data = base_preset()
    mutate(data)
    with pytest.raises(ConfigError, match=message):
        Simulator(parse_preset(data, tmp_path / "bad.yaml"))


def test_scientific_notation_without_dot_is_accepted(tmp_path):
    text = (PRESETS / "buck_sync.yaml").read_text(encoding="utf-8").replace("22.0e-6, min", "22e-6, min", 1)
    path = tmp_path / "x.yaml"
    path.write_text(text, encoding="utf-8")
    assert load_preset(path).params["l"].value == pytest.approx(22e-6)


def test_custom_python_plant_from_file(tmp_path, make_sim):
    (tmp_path / "gain.py").write_text(
        "from virtualplant.plants.base import Plant\n"
        "class Gain(Plant):\n"
        "    PARAMS = ('k',); INPUTS = ('u',); OUTPUTS = ('y',)\n"
        "    def reset(self): pass\n"
        "    def step(self, dt, inputs, params, faults):\n"
        "        return {'y': params['k'] * inputs['u'] * inputs['enable']}\n", encoding="utf-8")
    (tmp_path / "gain.yaml").write_text(
        "title: t\nplant: {type: 'gain.py:Gain'}\nsim: {dt: 0.001}\n"
        "params: {k: {value: 3, min: 0, max: 9}, u: {value: 2, min: 0, max: 9}}\n"
        "inputs: {u: u}\nchannels: [{signal: y}]\n", encoding="utf-8")
    sim = make_sim(tmp_path / "gain.yaml")
    sim.set_output(True)
    assert sim.run(1) == [(6.0,)]
