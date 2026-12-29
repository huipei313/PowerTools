import json
import math

import pytest
from conftest import PRESETS, ROOT, Rpc, run_app, ws_connect

from virtualplant.app import App
from virtualplant.cli import main
from virtualplant.errors import ConfigError, UnknownNameError
from virtualplant.records import RecordStore, basic_metrics, compare


@pytest.fixture
def bench(server_config):
    """不启动网络与实时循环，直接推进 Hub，结果可复现。"""
    app = App(server_config())
    recorder = app.adapter("recorder")
    recorder._undo = [app.hub.subscribe(recorder._on_block), app.hub.on_event(recorder._on_event)]
    yield app.hub, recorder
    app.hub.sim.close()


def advance(hub, seconds):
    steps = round(seconds / hub.sim.dt)
    while steps > 0:
        hub.advance(min(steps, 300))
        steps -= 300


def metrics(recorder, rid, signal="vout"):
    return next(c for c in recorder.store.get(rid)["channels"] if c["signal"] == signal)["metrics"]


def test_metrics_on_known_step():
    t = [i * 1e-3 for i in range(-100, 1000)]
    wave = [0.0 if x < 0 else 1 - math.exp(-x * 20) * math.cos(60 * x) for x in t]
    m = basic_metrics(t, wave, 0.0)
    peak = max(wave)
    assert m["final"] == pytest.approx(1, abs=1e-3)
    assert m["over"] == pytest.approx(peak - 1, abs=2e-3)
    assert m["under"] == pytest.approx(0, abs=1e-6)
    outside = max(x for x, v in zip(t, wave) if abs(v - m["final"]) > 0.05 * m["final"])
    assert m["settle"] == pytest.approx(outside + 1e-3, abs=2e-3)


def test_metrics_report_unsettled_as_none():
    t = [i * 1e-3 for i in range(1000)]
    assert basic_metrics(t, [math.sin(x * 50) + 2 for x in t], 0.0)["settle"] is None


def test_startup_is_recorded_automatically(bench):
    hub, recorder = bench
    advance(hub, 0.004)
    hub.set_output(True)
    advance(hub, 0.02)
    [item] = recorder.store.list()
    assert item["auto"] and item["trigger"] == {"kind": "output", "detail": "输出开启"}
    assert item["trip"] is None and item["faults"] == []
    record = recorder.store.get(item["id"])
    assert record["simulated"] and record["window"] == pytest.approx([-0.0018, 0.018], abs=3e-6)
    assert {p["name"]: p["value"] for p in record["params"]} == hub.sim.values
    m = metrics(recorder, item["id"])
    assert m["final"] == pytest.approx(5, rel=0.01) and 0.001 < m["settle"] < 0.004
    csv_text = (recorder.store.dir / f"{item['id']}.csv").read_text(encoding="utf-8-sig")
    assert csv_text.startswith("# 虚拟仿真数据，非硬件实测")


def test_tuning_under_pulsed_load_is_aligned_and_comparable(bench):
    hub, recorder = bench
    hub.set_output(True)
    advance(hub, 0.03)
    hub.inject_fault("load_step")
    advance(hub, 0.0127)
    hub.set_params({"kp_v": 2.0})
    advance(hub, 0.01)
    tuned, original = recorder.store.list()[:2]
    assert original["trigger"]["detail"] == tuned["trigger"]["detail"] == "注入故障：负载阶跃 +3 A"
    assert tuned["trigger"]["cause"] == "调参：kp_v=2"
    result = compare(recorder.store.get(original["id"]), recorder.store.get(tuned["id"]))
    assert result["warnings"] == []
    assert [(p["name"], p["a"], p["b"]) for p in result["params"]] == [("kp_v", 5, 2)]
    under = result["channels"][0]["metrics"]["under"]
    assert under[1] > 1.3 * under[0], "降低 Kp 应使负载跌落变大"
    for rid in (original["id"], tuned["id"]):
        wave = recorder.store.wave(rid, "iout", points=0)
        rise = next(t for t, v in zip(wave["t"], wave["v"]) if v > 3.5)
        assert rise == pytest.approx(0, abs=5e-6)


def test_rapid_tuning_yields_one_record(bench):
    hub, recorder = bench
    hub.set_output(True)
    advance(hub, 0.03)
    before = len(recorder.store.list())
    for k in range(10):
        hub.set_params({"kp_v": 3 + k / 10})
        advance(hub, 0.001)
    advance(hub, 0.02)
    items = recorder.store.list()
    assert len(items) == before + 1 and items[0]["trigger"]["detail"] == "调参：kp_v=3.9"


def test_instant_trip_is_still_recorded(bench):
    hub, recorder = bench
    hub.set_output(True)
    advance(hub, 0.03)
    hub.inject_fault("output_short")
    advance(hub, 0.02)
    item = recorder.store.list()[0]
    assert item["faults"] == ["output_short"] and item["trip"] == "过流保护"


def test_no_record_when_idle_disabled_or_retrying(bench):
    hub, recorder = bench
    hub.set_params({"kp_v": 2.0})
    advance(hub, 0.03)
    assert recorder.store.list() == []

    recorder._set_auto(False)
    hub.set_output(True)
    advance(hub, 0.03)
    assert recorder.store.list() == []

    hub.load_preset("four_switch_buckboost")
    recorder._set_auto(True)
    hub.set_output(True)
    advance(hub, 0.03)
    hub.inject_fault("oc_latch")
    advance(hub, 0.03)
    hub.clear_fault()
    count = len(recorder.store.list())
    advance(hub, 0.04)
    assert hub.sim.output and len(recorder.store.list()) == count


def test_switch_reset_and_manual_off_abort_pending(bench):
    hub, recorder = bench
    for abort in (lambda: hub.load_preset("rlc_second_order"), hub.reset, lambda: hub.set_output(False)):
        hub.set_output(True)
        advance(hub, 0.005)
        assert recorder.pending
        abort()
        advance(hub, 0.2 if hub.sim.preset.name != "buck_sync" else 0.03)
        assert recorder.pending is None and recorder.store.list() == []


def test_manual_save_and_restore_params(bench):
    hub, recorder = bench
    with pytest.raises(UnknownNameError):
        recorder.save_now()
    advance(hub, 0.03)
    hub.set_params({"vref": 7, "ripple": False})
    saved = recorder.save_now("  基准\n参数 ")
    assert saved["label"] == "基准 参数" and not saved["auto"]
    hub.reset_params()
    recorder._apply(saved["id"])
    assert hub.sim.values["vref"] == 7 and hub.sim.values["ripple"] == 0
    hub.load_preset("dc_motor_pid")
    with pytest.raises(UnknownNameError, match="buck_sync"):
        recorder._apply(saved["id"])


def test_prune_only_removes_old_automatic_records(bench):
    hub, recorder = bench
    advance(hub, 0.03)
    manual = recorder.save_now("留着")["id"]
    ids = []
    for _ in range(4):
        meta = {k: v for k, v in recorder.store.get(manual).items() if k not in ("id", "created", "label", "auto")}
        ids.append(recorder.store.save(meta, [[0.0] * 6], auto=True)["id"])
    recorder.store.keep(ids[0], "转为保留")
    recorder.store.prune(1)
    assert {r["id"] for r in recorder.store.list()} == {manual, ids[0], ids[-1]}
    assert len(list(recorder.store.dir.glob("*.csv"))) == 3


def test_store_rejects_traversal_and_skips_corrupt(tmp_path):
    outside = tmp_path / "secret.json"
    outside.write_text("{}", encoding="utf-8")
    store = RecordStore(tmp_path / "records")
    assert store.list() == []
    store.dir.mkdir()
    for bad in ("../secret", "..\\secret", "", None, "*", "20260101"):
        with pytest.raises(UnknownNameError):
            store.get(bad)
        with pytest.raises(UnknownNameError):
            store.delete(bad)
    (store.dir / "20260101-000000-000.json").write_text("{oops", encoding="utf-8")
    (store.dir / "20260101-000000-001.json").write_text(json.dumps({"format": 99}), encoding="utf-8")
    assert store.list() == []
    with pytest.raises(ConfigError):
        store.get("20260101-000000-000")
    assert outside.exists()


def test_wave_downsampling_keeps_spikes(bench):
    hub, recorder = bench
    advance(hub, 0.03)
    meta = {k: v for k, v in recorder.store.get(recorder.save_now()["id"]).items()
            if k not in ("id", "created", "label", "auto")}
    rows = [[i * 1e-6, 99.0 if i == 7777 else 0.0, 0, 0, 0, 0] for i in range(20_000)]
    wave = recorder.store.wave(recorder.store.save(meta, rows)["id"], "vout", points=200)
    assert len(wave["t"]) <= 400 and max(wave["v"]) == 99


def test_compare_warns_about_different_conditions(bench):
    hub, recorder = bench
    hub.set_output(True)
    advance(hub, 0.03)
    hub.inject_fault("oc_latch")
    advance(hub, 0.03)
    b, a = (recorder.store.get(r["id"]) for r in recorder.store.list()[:2])
    text = "\n".join(compare(a, b)["warnings"])
    assert "触发事件不同" in text and "生效故障不同" in text and "B 在记录窗口内触发了过流保护" in text


def test_custom_metric_plugin(server_config, tmp_path):
    (tmp_path / "iae.py").write_text(
        "def iae(t, v, t0):\n    return {'iae': sum(abs(x - v[-1]) for x in v) * (t[1] - t[0])}\n", encoding="utf-8")
    config = server_config([{"name": "rec2", "type": "recorder",
                             "options": {"dir": "r2", "metrics": ["basic", "iae.py:iae"]}}])
    app = App(config)
    recorder = app.adapter("rec2")
    app.hub.subscribe(recorder._on_block)
    advance(app.hub, 0.02)
    m = metrics(recorder, recorder.save_now()["id"])
    assert m["iae"] == 0 and "settle" in m


def test_failing_metric_is_reported_and_simulation_continues(bench):
    hub, recorder = bench
    recorder.metrics = [lambda t, v, t0: 1 / 0]
    hub.set_output(True)
    advance(hub, 0.03)
    assert any(e["kind"] == "error" and "自动存档失败" in e["message"] for e in hub.history)
    assert hub.sim.output and recorder.store.list() == []


def test_rpc_record_flow(server_config):
    async def scenario(app):
        async with ws_connect(app) as ws:
            rpc = Rpc(ws)
            assert (await rpc.call("record.status"))["auto"] is True
            await rpc.call("output.set", on=True)
            await rpc.until(lambda: [n for n in rpc.notes if n["method"] == "event"
                                     and n["params"]["kind"] == "record"])
            first = (await rpc.call("record.list"))[0]["id"]
            await rpc.call("param.set", name="vref", value=5.5)
            second = (await rpc.call("record.save", label="手动"))["id"]
            result = await rpc.call("record.compare", a=first, b=second)
            assert result["params"][0]["name"] == "vref"
            wave = await rpc.call("record.wave", id=first, signal="vout")
            assert 100 < len(wave["t"]) == len(wave["v"]) <= 2000
            assert (await rpc.call("record.apply", id=first))["vref"] == 5
            assert (await rpc.call("record.keep", id=first, label="好参数"))["auto"] is False
            assert await rpc.call("record.delete", id=second) is True
            for method, params in [("record.get", {"id": "../x"}), ("record.wave", {"id": first, "signal": "ghost"}),
                                   ("record.auto", {"enabled": 1}), ("record.delete", {"id": second})]:
                assert (await rpc.raw(method, params))["error"]["code"] == -32602, method

    run_app(server_config(), scenario)


def test_cli_record_and_compare(tmp_path, capsys):
    where = ["--records", str(tmp_path)]
    for kp in ("5", "2"):
        assert main(["run", "buck_sync", "--time", "0.012", "--fault", "load_step@0.008", "--set", f"kp_v={kp}",
                     "--record", f"Kp {kp}", *where]) == 0
    capsys.readouterr()
    assert main(["records", *where]) == 0
    listed = capsys.readouterr().out.splitlines()
    assert len(listed) == 2 and "Kp 2" in listed[0]
    b, a = (line.split()[0] for line in listed)
    assert main(["compare", a, b, *where]) == 0
    text = capsys.readouterr().out
    assert "非硬件实测" in text and "kp_v" in text and "注意" not in text
    assert main(["compare", a, "nope", *where]) == 2
    assert main(["run", "buck_sync", "--set", "kp_v=1e9", "--record", "x", *where]) == 2
    with pytest.raises(SystemExit):
        main(["run", "buck_sync"])
