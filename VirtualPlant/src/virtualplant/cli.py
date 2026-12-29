from __future__ import annotations

import argparse
import asyncio
import csv
import ctypes
import logging
import sys
from pathlib import Path

from .app import PROJECT_ROOT, App
from .engine.preset import load_preset
from .engine.simulator import Simulator
from .errors import VirtualPlantError
from .records import PRE, RecordStore, build_record, compare


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # 保留系统编码：PowerShell 5.1 按本地代码页解码管道，强制 UTF-8 会让中文变成乱码。
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="virtualplant", description="VirtualPlant 虚拟靶机（虚拟仿真，非硬件实测）")
    parser.add_argument("--version", action="version", version="virtualplant 0.1.0")
    parser.add_argument("--presets", type=Path, help="预设目录，默认使用项目 presets/")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动全部协议与网页控制台")
    serve.add_argument("--config", type=Path, default=PROJECT_ROOT / "config" / "server.yaml")
    serve.add_argument("--preset", help="启动时加载的预设名")
    serve.add_argument("--host", help="监听地址；远程联调可用 0.0.0.0 或本机 Tailscale IP")

    sub.add_parser("list", help="列出并校验预设")

    run = sub.add_parser("run", help="离线运行一段仿真并导出 CSV")
    run.add_argument("preset")
    run.add_argument("--time", type=float, default=0.02, help="仿真时长（秒）")
    run.add_argument("--out", type=Path, help="CSV 输出路径")
    run.add_argument("--set", action="append", default=[], metavar="参数=数值", help="覆盖参数，可重复")
    run.add_argument("--record", metavar="备注", help="存档参数、波形与指标，供 compare 使用")
    run.add_argument("--fault", action="append", default=[], metavar="ID@秒", help="在指定仿真时刻注入故障，可重复")

    records = sub.add_parser("records", help="列出调参存档")
    diff = sub.add_parser("compare", help="对比两条存档")
    diff.add_argument("a", metavar="存档A")
    diff.add_argument("b", metavar="存档B")
    for command in (run, records, diff):
        command.add_argument("--records", type=Path, default=PROJECT_ROOT / "out" / "records", help="存档目录")

    args = parser.parse_args(argv)
    if args.command == "run" and not args.out and args.record is None:
        parser.error("run 需要 --out 或 --record")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    try:
        return {"serve": _serve, "list": _list, "run": _run, "records": _records,
                "compare": _compare}[args.command](args)
    except (VirtualPlantError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


def _preset_dir(args) -> Path:
    return args.presets or PROJECT_ROOT / "presets"


def _disable_power_throttling() -> None:
    """Windows 11 会对后台进程限速（EcoQoS），导致浏览器在前台时仿真跟不上时间倍率。"""
    if sys.platform != "win32":
        return

    class PowerThrottling(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]

    execution_speed, process_power_throttling = 0x1, 4
    state = PowerThrottling(1, execution_speed, 0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    if not kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), process_power_throttling,
                                          ctypes.byref(state), ctypes.sizeof(state)):
        logging.getLogger(__name__).warning("无法关闭后台限速（错误码 %d）", ctypes.get_last_error())


def _serve(args) -> int:
    _disable_power_throttling()

    async def go() -> None:
        async with App(args.config, preset=args.preset, host=args.host, preset_dir=args.presets) as app:
            print(f"VirtualPlant 虚拟靶机已启动：{app.hub.sim.preset.title}（虚拟仿真，非硬件实测）")
            for adapter in app.adapters:
                print(f"  {adapter.name:<10} {adapter.endpoint()}")
            scale = app.hub.time_scale
            if scale < 1:
                print(f"  提醒：当前预设按 1/{1 / scale:g} 慢放，自动化脚本中的等待时间要放大 {1 / scale:g} 倍。")
            print("  提醒：仿真结果只用于联调与比较趋势，不能当作硬件实测数据写进报告或简历。")
            if app.ctx.host not in ("127.0.0.1", "localhost", "::1"):
                print("  注意：当前允许远程访问，且各协议均无密码，请只在可信网络或 Tailscale 内使用。")
            print("按 Ctrl+C 退出。", flush=True)
            await app.wait()

    asyncio.run(go())
    return 0


def _list(args) -> int:
    failed = 0
    for path in sorted(_preset_dir(args).glob("*.yaml")):
        try:
            sim = Simulator(load_preset(path))
            print(f"{path.stem:<24} {sim.preset.title}")
            sim.close()
        except VirtualPlantError as exc:
            failed += 1
            print(f"{path.stem:<24} 无效：{exc}")
    return 1 if failed else 0


def _run(args) -> int:
    if not 0 < args.time < float("inf"):
        print("错误：--time 必须大于 0", file=sys.stderr)
        return 2
    sim = Simulator(load_preset(_preset_dir(args) / f"{args.preset}.yaml"))
    try:
        plan = []
        for item in args.fault:
            fault_id, _, at = item.partition("@")
            sim.faults.get(fault_id)
            try:
                plan.append((float(at or 0), fault_id))
            except ValueError:
                print(f"错误：--fault 应为 ID@秒，实际为 {item!r}", file=sys.stderr)
                return 2
        updates = {}
        for item in args.set:
            name, _, value = item.partition("=")
            try:
                updates[name.strip()] = float(value)
            except ValueError:
                print(f"错误：--set 应为 参数=数值，实际为 {item!r}", file=sys.stderr)
                return 2
        sim.set_params(updates)
        sim.set_output(True, "命令行")
        every, rows, k = sim.preset.sample_every, [], 0
        for at, fault_id in sorted(plan) + [(args.time, None)]:
            steps = max(0, round(min(at, args.time) / sim.dt) - k)
            rows += sim.run(steps)
            k += steps
            if fault_id:
                sim.faults.inject(fault_id, sim.t)
        for t, _, message in sim.events:
            print(f"[{t * 1e3:9.3f} ms] {message}")
        if any(kind == "trip" for _, kind, _ in sim.events):
            print("提醒：运行中发生了保护动作，这段波形和指标不代表正常工作状态。")
        times = [i * every * sim.dt for i in range(1, len(rows) + 1)]
        if args.out:
            with args.out.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["# 虚拟仿真数据，非硬件实测", sim.preset.title])
                writer.writerow(["t_s", *(c.signal for c in sim.preset.channels)])
                for t, row in zip(times, rows):
                    writer.writerow([f"{t:.9g}", *(f"{v:.7g}" for v in row)])
            print(f"已写出 {len(rows)} 个采样到 {args.out}（虚拟仿真）")
        if args.record is not None:
            event = next((e for e in sim.events if e[1] == "fault"), sim.events[0])
            faults = [f.id for f in sim.faults.faults.values() if any(m == f"注入故障：{f.label}" for *_, m in sim.events)]
            # 与网页自动存档相同：脉冲故障只取第一个脉冲，触发前保留 10%。
            pulses = [p[1] for f in sim.faults.faults.values() if f.active_since == event[0]
                      and (p := f.next_pulse(event[0]))]
            end = min([times[-1], *(event[0] + p for p in pulses)])
            start = event[0] - PRE * (end - event[0])
            window = [(t, r) for t, r in zip(times, rows) if start <= t <= end]
            trip = any(kind == "trip" and t <= end for t, kind, _ in sim.events)
            meta, wave = build_record(sim.preset, sim.values, [w[0] for w in window], [w[1] for w in window], event[0],
                                      {"kind": event[1], "detail": event[2]}, faults=faults,
                                      trip=(sim.trip["label"] if sim.trip else "保护") if trip else None)
            print(f"已存档 {RecordStore(args.records).save(meta, wave, args.record)['id']}（虚拟仿真）")
        return 0
    finally:
        sim.close()


def _records(args) -> int:
    for r in RecordStore(args.records).list():
        kind = "自动" if r["auto"] else "手动"
        print(f"{r['id']:<22} {kind}  {r['preset']:<22} {r['label'] or r['trigger'].get('cause', r['trigger']['detail'])}")
    return 0


def _compare(args) -> int:
    store = RecordStore(args.records)
    result = compare(store.get(args.a), store.get(args.b))
    print(f"对比（{result['notice']}）\n  A {args.a} {result['a']['label']}\n  B {args.b} {result['b']['label']}")
    for text in result["warnings"]:
        print(f"  注意：{text}")

    def show(value: float | None) -> str:
        return "—" if value is None else f"{value:.5g}"

    print("参数差异：" + ("" if result["params"] else "无"))
    for p in result["params"]:
        print(f"  {p['name']:<12} {show(p['a']):>12} -> {show(p['b']):>12}  {p['label']} {p['unit']}")
    for c in result["channels"]:
        print(f"{c['label']}（{c['signal']}，{c['unit'] or '无量纲'}）")
        for name, (a, b) in c["metrics"].items():
            print(f"  {name:<12} {show(a):>12} -> {show(b):>12}")
    return 0
