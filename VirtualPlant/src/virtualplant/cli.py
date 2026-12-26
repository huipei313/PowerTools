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


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="virtualplant", description="VirtualPlant 虚拟靶机（虚拟仿真，非硬件实测）")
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
    run.add_argument("--out", type=Path, required=True, help="CSV 输出路径")
    run.add_argument("--fault", action="append", default=[], metavar="ID@秒", help="在指定仿真时刻注入故障，可重复")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    try:
        return {"serve": _serve, "list": _list, "run": _run}[args.command](args)
    except VirtualPlantError as exc:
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
        sim.set_output(True, "命令行")
        every, rows, k = sim.preset.sample_every, [], 0
        for at, fault_id in sorted(plan) + [(args.time, None)]:
            steps = max(0, round(min(at, args.time) / sim.dt) - k)
            rows += sim.run(steps)
            k += steps
            if fault_id:
                sim.faults.inject(fault_id, sim.t)
        with args.out.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["# 虚拟仿真数据，非硬件实测", sim.preset.title])
            writer.writerow(["t_s", *(c.signal for c in sim.preset.channels)])
            for i, row in enumerate(rows, 1):
                writer.writerow([f"{i * every * sim.dt:.9g}", *(f"{v:.7g}" for v in row)])
        for t, _, message in sim.events:
            print(f"[{t * 1e3:9.3f} ms] {message}")
        print(f"已写出 {len(rows)} 个采样到 {args.out}（虚拟仿真）")
        return 0
    finally:
        sim.close()
