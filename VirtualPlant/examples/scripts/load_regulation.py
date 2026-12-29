"""负载调整率自动测试：只用标准库，通过 SCPI over TCP 控制仪器。

先运行 `uv run virtualplant serve`，再运行：
    uv run python examples/scripts/load_regulation.py --out out/load_regulation.csv

命令名对应 config/scpi_map.yaml。换成真实仪器前，请先核对它的 SCPI 手册、量程和限流设置。
"""

from __future__ import annotations

import argparse
import csv
import socket
import sys
import time
from pathlib import Path


class Instrument:
    def __init__(self, host: str, port: int):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.reader = self.sock.makefile("r", encoding="utf-8", newline="\n")

    def write(self, command: str) -> None:
        self.sock.sendall(command.encode() + b"\n")

    def query(self, command: str) -> str:
        self.write(command)
        return self.reader.readline().strip()

    def check(self, step: str) -> None:
        error = self.query("SYST:ERR?")
        if not error.startswith(("0,", "+0,")):
            raise RuntimeError(f"{step}：{error}")

    def wait(self, seconds: float) -> None:
        """分段等待并持续查询，避免触发 3 s 通信心跳关断。"""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            time.sleep(min(left, 1.0))
            self.query("*OPC?")


def main() -> int:
    parser = argparse.ArgumentParser(description="负载调整率测试")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5025)
    parser.add_argument("--voltage", type=float, default=5.0, help="输出电压设定（V）")
    parser.add_argument("--loads", default="0,1,2,3,4", help="恒流负载测试点（A），逗号分隔")
    parser.add_argument("--settle", type=float, default=0.005, help="每点稳定时间（对象自身的时间，秒）")
    parser.add_argument("--out", type=Path, help="CSV 输出路径")
    args = parser.parse_args()
    loads = [float(x) for x in args.loads.split(",")]

    try:
        inst = Instrument(args.host, args.port)
    except OSError as exc:
        print(f"连接失败：{exc}。请先运行 uv run virtualplant serve", file=sys.stderr)
        return 2
    identity = inst.query("*IDN?")
    source = "虚拟仿真，非硬件实测" if "SIMULATED" in identity else "来源见 IDN，请自行核对"
    # 虚拟靶机会慢放，等待时间要除以时间倍率；真实仪器没有这条命令时按 1 处理。
    scale = float(inst.query("SYST:TIME:SCAL?")) if "SIMULATED" in identity else 1.0
    settle = args.settle / scale
    print(f"{identity}\n数据来源：{source}\n每点等待 {settle:.2f} s（时间倍率 {scale:g}）")

    rows = []
    try:
        inst.write("*CLS;*RST")
        inst.write(f"VOLT {args.voltage};:LOAD:CURR 0;:OUTP ON")
        inst.check("初始化")
        inst.wait(3 * settle)
        for load in loads:
            inst.write(f"LOAD:CURR {load}")
            inst.check(f"设置负载 {load:g} A")
            inst.wait(settle)
            volts, amps = float(inst.query("MEAS:VOLT?")), float(inst.query("MEAS:CURR?"))
            if inst.query("OUTP?") != "1":
                raise RuntimeError(f"负载 {load:g} A 时输出已关断，保护：{inst.query('OUTP:PROT:TRIP?')}")
            rows.append((load, volts, amps))
            print(f"恒流负载 {load:5.2f} A   输出 {volts:.4f} V   输出电流 {amps:.3f} A")
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"测试中止：{exc}", file=sys.stderr)
        return 1
    finally:
        try:
            inst.write("OUTP OFF")
            inst.query("*OPC?")
        except OSError:
            print("注意：连接已断开，无法确认输出是否关断，请人工检查。", file=sys.stderr)

    volts = [v for _, v, _ in rows]
    regulation = (max(volts) - min(volts)) / args.voltage
    print(f"负载调整率 {regulation:.3%}（{source}）")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([f"# {source}", identity])
            writer.writerow(["load_set_A", "vout_V", "iout_A"])
            writer.writerows(rows)
        print(f"已写出 {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
