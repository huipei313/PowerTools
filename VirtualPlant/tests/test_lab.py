"""贴近实验室使用的回归：PWM 同步采样、平均测量、台架脚本、参数导出与存档健壮性。"""

import asyncio
import json
import locale
import os
import statistics
import subprocess
import sys

import pytest
import yaml
from conftest import PRESETS, ROOT, Rpc, run_app, ws_connect
from websockets.asyncio.client import connect

from virtualplant.errors import ConfigError
from virtualplant.export import export_params
from virtualplant.hub import Hub
from virtualplant.plants.base import decay_to_zero
from virtualplant.protocols.scpi import ScpiInterpreter
from virtualplant.protocols.web import host_allowed
from virtualplant.records import RecordStore, build_record


def scpi_for(preset):
    hub = Hub(PRESETS, preset)
    return hub, ScpiInterpreter(hub, ROOT / "config/scpi_map.yaml")


# ---- PWM 同步 ----

def cycle_averages(sim, steps, fsw):
    """每 10 个开关周期取一次平均，去掉纹波后只剩低频波动。"""
    sim.set_output(True)
    sim.run(12000)
    signal = sim.preset.channels[0].signal
    column = [c.signal for c in sim.preset.channels].index(signal)
    values = [row[column] for row in sim.run(steps)]
    width = round(10 / fsw / sim.dt)
    return [statistics.fmean(values[i:i + width]) for i in range(0, len(values) - width, width)]


@pytest.mark.parametrize("name", ["buck_sync", "four_switch_buckboost"])
@pytest.mark.parametrize("fsw", [99e3, 101e3, 143e3])
def test_no_beat_between_control_and_switching(make_sim, name, fsw):
    averages = cycle_averages(make_sim(name, fsw=fsw), 12000, fsw)
    assert max(averages) - min(averages) < 0.04


@pytest.mark.parametrize("fsw", [50e3, 99e3, 100e3, 143e3, 200e3])
def test_synced_controller_runs_once_per_cycle(make_sim, fsw):
    sim = make_sim("buck_sync", fsw=fsw)
    calls, update = [], sim.controllers[0].update
    sim.controllers[0].update = lambda sig, ts: (calls.append(ts), update(sig, ts))
    sim.set_output(True)
    sim.run(10000)
    assert len(calls) == pytest.approx(fsw * 0.01, abs=1)
    assert calls[0] == pytest.approx(1 / fsw)


def test_default_gains_need_retuning_at_50k(make_sim):
    """预设说明中的提醒必须属实：50 kHz 默认增益振荡，减小电流环 Kp 后稳定。"""
    spread = {}
    for kp in (0.08, 0.05):
        averages = cycle_averages(make_sim("buck_sync", fsw=50e3, kp_i=kp), 10000, 50e3)
        spread[kp] = max(averages) - min(averages)
    assert spread[0.08] > 0.1 and spread[0.05] < 0.02


@pytest.mark.parametrize("extra", [{}, {"period": 1e-5, "sync": "fsw"}, {"sync": "ghost"}])
def test_controller_needs_exactly_one_timing(tmp_path, make_sim, extra):
    data = yaml.safe_load((PRESETS / "buck_sync.yaml").read_text(encoding="utf-8"))
    del data["controllers"][0]["sync"]
    data["controllers"][0].update(extra)
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match="period / sync|ghost"):
        make_sim(path)


# ---- SCPI 台架行为 ----

def test_measurements_are_averaged_like_a_dmm():
    hub, scpi = scpi_for("buck_sync")
    scpi.execute("OUTP ON")
    hub.advance(12000)
    readings, instant = [], []
    for _ in range(20):
        hub.advance(7)
        readings.append(float(scpi.execute("MEAS:CURR?")))
        instant.append(hub.sim.sig["il"])
    assert max(instant) - min(instant) > 1
    assert max(readings) - min(readings) < 0.02
    assert statistics.fmean(readings) == pytest.approx(2, abs=0.02)


def test_average_window_follows_time_scale_and_preset():
    hub, scpi = scpi_for("buck_sync")
    window = lambda: {n: w.maxlen * hub.sim.dt for n, w in hub.sim._averages.items()}
    assert window()["vout_meas"] == pytest.approx(0.02 * 0.02)
    hub.set_time_scale(0.01)
    assert window()["vout_meas"] == pytest.approx(0.02 * 0.01)
    hub.load_preset("dc_motor_pid")
    assert window()["speed_meas"] == pytest.approx(0.02)
    assert float(scpi.execute("MEAS:SPE?")) == 0


def test_common_bench_commands():
    hub, scpi = scpi_for("buck_sync")
    scpi.execute("*WAI")
    assert scpi.execute("*TST?") == "0" and scpi.execute("SYST:VERS?") == "1999.0"
    assert scpi.execute("SYST:TIME:SCAL?") == "0.02"
    scpi.execute("CURR 1.5;:LOAD:RES 2.5")
    assert scpi.execute("CURR?") == "1.5"
    scpi.execute("OUTP ON")
    hub.advance(20000)
    assert float(scpi.execute("MEAS:CURR?")) == pytest.approx(1.5, abs=0.03)
    assert float(scpi.execute("MEAS:VOLT?")) == pytest.approx(3.75, abs=0.08)
    assert not scpi.errors


@pytest.mark.parametrize("preset, line", [
    ("rlc_second_order", "LOAD:CURR 5"), ("dc_motor_pid", "LOAD:CURR 0.1"), ("four_switch_buckboost", "CURR 3"),
])
def test_commands_without_physical_meaning_are_rejected(preset, line):
    hub, scpi = scpi_for(preset)
    before = dict(hub.sim.values)
    scpi.execute(line)
    assert scpi.execute("SYST:ERR?").startswith("-241") and hub.sim.values == before


def test_boost_current_reading_is_output_current():
    hub, scpi = scpi_for("four_switch_buckboost")
    scpi.execute("OUTP ON")
    hub.advance(20000)
    assert float(scpi.execute("MEAS:CURR?")) == pytest.approx(1, abs=0.02)
    assert hub.sim.sig["il"] > 1.2


def test_load_regulation_script(server_config, tmp_path):
    out = tmp_path / "new" / "reg.csv"

    async def scenario(app):
        def run():
            return subprocess.run(
                [sys.executable, str(ROOT / "examples/scripts/load_regulation.py"), "--port",
                 str(app.adapter("scpi").port), "--loads", "0,2", "--out", str(out)],
                capture_output=True, timeout=25, env=os.environ | {"PYTHONIOENCODING": "utf-8"})
        done = await asyncio.to_thread(run)
        assert done.returncode == 0, done.stderr.decode("utf-8")
        assert "非硬件实测" in done.stdout.decode("utf-8")
        assert not app.hub.sim.output

    run_app(server_config(), scenario)
    rows = [line.split(",") for line in out.read_text(encoding="utf-8-sig").splitlines()]
    assert "虚拟仿真" in rows[0][0] and len(rows) == 4
    assert all(float(r[1]) == pytest.approx(5, abs=0.02) for r in rows[2:])
    assert float(rows[3][2]) - float(rows[2][2]) == pytest.approx(2, abs=0.02)


# ---- 提醒与导出 ----

def test_export_states_caveats_and_conversions(make_sim):
    sim = make_sim("buck_sync", kp_v=4)
    text = export_params(sim)
    for part in ("非硬件实测", "不能直接用于真实硬件", "kp = 4", "Ts = 1e-05", "ki*Ts = 0.15", "kp_v = 4", "（默认 5）"):
        assert part in text, part
    assert "注意" not in text
    sim.faults.inject("vin_dip", sim.t)
    sim.force_trip("x", "测试保护", "")
    text = export_params(sim)
    assert "故障生效：输入跌落" in text and "锁存状态（测试保护）" in text


def test_export_over_rpc(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            result = await Rpc(ws).call("param.export")
            assert result["name"].startswith("virtualplant_sim_buck_sync") and "[controller.v_loop]" in result["text"]

    run_app(server_config(), scenario)


def test_cli_output_uses_console_encoding(tmp_path):
    """PowerShell 5.1 按本地代码页解码管道，强制 UTF-8 会乱码。"""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    done = subprocess.run([sys.executable, "-m", "virtualplant", "list"], capture_output=True, env=env)
    text = done.stdout.decode(locale.getencoding())
    assert done.returncode == 0 and "buck_sync" in text
    if locale.getencoding().lower() in ("cp936", "gbk", "utf-8"):
        assert "通用同步 Buck 变换器" in text


# ---- 存档与网页服务 ----

@pytest.fixture
def store(tmp_path, make_sim):
    sim = make_sim("buck_sync")
    t = [i * 1e-6 for i in range(200)]
    meta, wave = build_record(sim.preset, sim.values, t, [(5.0,) * 5] * 200, 2e-5,
                              {"kind": "output", "detail": "x"}, faults=[], trip=None)
    store = RecordStore(tmp_path)
    return store, lambda: store.save(dict(meta), wave, "n")["id"]


def test_failed_save_leaves_no_orphan(store, monkeypatch):
    store, save = store

    def fail(meta):
        raise OSError("磁盘已满")

    monkeypatch.setattr(store, "_write", fail)
    with pytest.raises(OSError):
        save()
    assert not list(store.dir.iterdir())


def test_record_list_reuses_unchanged_and_sees_changes(store, monkeypatch):
    store, save = store
    first, second = save(), save()
    assert [r["id"] for r in store.list()] == [second, first]
    reads, get = [], store.get
    monkeypatch.setattr(store, "get", lambda rid: (reads.append(rid), get(rid))[1])
    store.list()
    assert reads == []
    store.keep(first, "新的备注")
    store.delete(second)
    assert [r["label"] for r in store.list()] == ["新的备注"]
    broken = store.dir / "20260101-000000-000.json"
    broken.write_text(json.dumps({"format": 1, "id": broken.stem}), encoding="utf-8")
    assert len(store.list()) == 1


def test_host_and_origin_ignore_case(server_config):
    assert host_allowed("bench.example:80", ["Bench.Example"]) and not host_allowed("evil.example", ["Bench.Example"])

    async def scenario(app):
        port = app.adapter("web").port
        async with connect(f"ws://localhost:{port}/ws", proxy=None, origin=f"http://LOCALHOST:{port}") as ws:
            assert (await Rpc(ws).call("system.info"))["simulated"]

    run_app(server_config(), scenario)


def test_reverse_current_decays_instead_of_vanishing():
    i, seen = -2.0, []
    while i and len(seen) < 100:
        i = decay_to_zero(i, 1e-6, 6.4, 0.01, 10e-6)
        seen.append(i)
    assert len(seen) == 4 and seen == sorted(seen) and seen[0] == pytest.approx(-1.36, abs=0.01)

