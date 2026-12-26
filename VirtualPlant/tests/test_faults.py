import pytest
from conftest import PRESET_NAMES, PRESETS

from virtualplant.engine.faults import loss_probability
from virtualplant.engine.preset import parse_preset
from virtualplant.engine.simulator import Simulator
from virtualplant.hub import Hub

SETTLE = {"buck_sync": 8000, "four_switch_buckboost": 20_000, "dc_motor_pid": 10_000, "rlc_second_order": 4000}


def running(make_sim, name):
    sim = make_sim(name)
    sim.set_output(True)
    sim.run(SETTLE[name])
    assert sim.output
    return sim


def inject(sim, fault_id, steps):
    sim.faults.inject(fault_id, sim.t)
    return sim.run(steps)


def average(sim, signal, steps=1000):
    total = 0.0
    for _ in range(steps):
        sim.step()
        total += sim.sig[signal]
    return total / steps


def test_param_drift_ramps_and_restores(make_sim):
    sim = running(make_sim, "buck_sync")
    nominal = sim.values["c"]
    inject(sim, "c_aging", 2500)
    assert sim.effective["c"] == pytest.approx(nominal * 0.7, rel=0.01)
    sim.run(3000)
    assert sim.effective["c"] == pytest.approx(nominal * 0.4)
    assert sim.values["c"] == nominal
    sim.faults.clear("c_aging")
    sim.run(1)
    assert sim.effective["c"] == nominal


def test_load_step_pulses_and_disturbs_output(make_sim):
    sim = running(make_sim, "buck_sync")
    rows = inject(sim, "load_step", 8000)
    vout, iout = [r[0] for r in rows], [r[2] for r in rows]
    assert min(vout) < 4.7 and max(vout) > 5.3
    assert max(iout) == pytest.approx(5, rel=0.03)
    crossings = sum(a < 3.5 <= b for a, b in zip(iout, iout[1:]))
    assert crossings == 1 and iout[0] > 4
    assert sim.output


def test_overload_expires_and_trips_ocp(make_sim):
    sim = running(make_sim, "buck_sync")
    inject(sim, "overload", 1000)
    assert sim.trip["id"] == "ocp" and not sim.output
    sim.run(5000)
    assert sim.faults.active() == []


def test_output_short_trips_without_divergence(make_sim):
    sim = running(make_sim, "buck_sync")
    inject(sim, "output_short", 2000)
    assert sim.trip["id"] == "ocp"


def test_sensor_bias_shifts_regulated_output(make_sim):
    sim = running(make_sim, "buck_sync")
    inject(sim, "fb_bias", 5000)
    assert average(sim, "vout") == pytest.approx(5.3, abs=0.03)


def test_sensor_open_reads_zero_and_is_caught(make_sim):
    sim = running(make_sim, "four_switch_buckboost")
    inject(sim, "fb_open", 10)
    assert sim.sig["vout_meas"] == 0
    sim.run(5000)
    assert sim.trip["id"] == "ovp"


def test_sensor_stuck_holds_last_reading(make_sim):
    sim = running(make_sim, "dc_motor_pid")
    held = sim.sig["speed_meas"]
    inject(sim, "enc_stuck", 500)
    assert sim.sig["speed_meas"] == held


def test_sensor_noise_increases_spread(make_sim):
    sim = running(make_sim, "dc_motor_pid")

    def spread():
        errors = []
        for _ in range(1000):
            sim.step()
            errors.append((sim.sig["speed_meas"] - sim.sig["speed_rpm"]) ** 2)
        return (sum(errors) / len(errors)) ** 0.5

    quiet = spread()
    sim.faults.inject("enc_noise", sim.t)
    assert quiet == pytest.approx(1, rel=0.15)
    assert spread() == pytest.approx(60, rel=0.15)


def test_plant_flag_reaches_plant(make_sim):
    sim = running(make_sim, "dc_motor_pid")
    inject(sim, "rotor_lock", 1)
    assert sim.sig["speed_rpm"] == 0
    sim.run(10_000)
    assert sim.trip and not sim.output


@pytest.mark.parametrize("fault_id, protection", [("uv_latch", "uvp"), ("oc_latch", "ocp")])
def test_latch_fault_holds_until_removed(make_sim, fault_id, protection):
    sim = running(make_sim, "buck_sync")
    inject(sim, fault_id, 1)
    assert sim.trip["id"] == protection and not sim.output
    sim.clear_trip()
    sim.run(1)
    assert sim.trip, "故障未消除时清除锁存应立即再次保护"
    sim.faults.clear(fault_id)
    sim.run(1)
    sim.clear_trip()
    sim.set_output(True)
    sim.run(8000)
    assert sim.output and sim.sig["vout"] == pytest.approx(5, rel=0.02)


def test_input_dip_with_undervoltage_trips(make_sim):
    sim = running(make_sim, "buck_sync")
    sim.set_params({"vin": 6})
    sim.run(2000)
    inject(sim, "vin_dip", 4000)
    sim.set_params({"uvp": 4})
    sim.faults.inject("vin_dip", sim.t)
    sim.run(4000)
    assert sim.trip["id"] == "uvp"


def test_comm_loss_matches_wildcards_and_rate(monkeypatch):
    hub = Hub(PRESETS, "dc_motor_pid")
    assert hub.link_ok("vofa_tcp")
    hub.inject_fault("vofa_loss")
    hub.advance(1)
    assert loss_probability(hub.sim.faults.effects, "scpi") == 0
    kept = sum(hub.link_ok("vofa_tcp") for _ in range(5000)) / 5000
    assert kept == pytest.approx(0.7, abs=0.03)
    assert all(hub.link_ok("scpi") for _ in range(100))


def with_trigger(trigger, tmp_path):
    import yaml
    data = yaml.safe_load((PRESETS / "buck_sync.yaml").read_text(encoding="utf-8"))
    data["faults"] = [{"id": "f", "type": "param_drift", "target": "vin", "value": 0.9, "duration": 1e-3,
                       "trigger": trigger}]
    return Simulator(parse_preset(data, tmp_path / "x.yaml"))


@pytest.mark.parametrize("trigger, expected", [
    ({"at": 0.002}, 0.002),
    ({"after_enable": 0.001}, 0.0015),
    ({"when": {"signal": "vout", "op": ">", "value": 1.0}}, None),
])
def test_automatic_triggers_fire_once(tmp_path, trigger, expected):
    sim = with_trigger(trigger, tmp_path)
    sim.run(500)
    sim.set_output(True)
    fired = None
    vout_at_fire = 0.0
    for _ in range(6000):
        sim.step()
        if fired is None and sim.faults.active():
            fired, vout_at_fire = sim.t, sim.sig["vout"]
    if expected is None:
        assert vout_at_fire == pytest.approx(1.0, abs=0.05)
    else:
        assert fired == pytest.approx(expected, abs=2e-6)
    assert sim.faults.active() == []
    assert sum("注入故障" in m for _, _, m in sim.events) == 1


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_every_declared_fault_can_run_and_clear(make_sim, name):
    sim = running(make_sim, name)
    for fault_id in sim.faults.faults:
        sim.reset()
        sim.set_output(True)
        sim.run(SETTLE[name] // 2)
        inject(sim, fault_id, 500)
        sim.faults.clear()
        sim.run(10)
        assert sim.faults.active() == []
        assert sim.effective == sim.values
        assert sim.trip is None or sim.trip["id"] != "numeric"
