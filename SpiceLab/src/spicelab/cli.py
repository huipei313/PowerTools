"""命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import MODES, ConfigError, load_experiment
from .experiment import Experiment
from .modes import RUNNERS
from .netlist import NetlistError
from .report import MODE_TITLES, build_payload, write_index, write_report
from .runner import LTSPICE_ENV, WORK_ROOT_ENV, LTspiceExecutor, Runner, find_ltspice


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spicelab", description="通用 LTspice 自动化实验与参数寻优")
    parser.add_argument("--version", action="version", version=f"spicelab {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="运行实验并生成离线报告")
    run.add_argument("experiment", type=Path, help="experiment.yaml 路径")
    run.add_argument("--mode", choices=[*MODES, "all"], default="all", help="默认运行配置中的全部模式")
    run.add_argument("--out", type=Path, default=Path("out"), help="输出根目录（默认 ./out）")
    run.add_argument("--ltspice", help=f"LTspice 程序或安装目录（优先于配置和 {LTSPICE_ENV}；默认自动探测）")
    run.add_argument("--workers", type=int, help="AC 并发数（瞬态网表始终串行）")
    run.add_argument("--timeout", type=float, help="单次仿真超时秒数")
    run.add_argument("--work-root", type=Path, help=f"仿真临时目录的上级（默认 %%TEMP%%，或 {WORK_ROOT_ENV}）")

    check = commands.add_parser("check", help="只校验配置与网表，不启动仿真")
    check.add_argument("experiment", type=Path)
    return parser


def _output_name(path: Path) -> str:
    """experiment.yaml 用目录名；其他文件名附加在后，避免同目录多份配置互相覆盖。"""
    path = path.resolve()
    return path.parent.name if path.stem == "experiment" else f"{path.parent.name}_{path.stem}"


def _run(args: argparse.Namespace) -> int:
    config, netlist = load_experiment(args.experiment)
    modes = config.modes if args.mode == "all" else (args.mode,)
    if missing := set(modes) - set(config.modes):
        raise ConfigError(f"{args.experiment.name} 未配置模式: {', '.join(missing)}")
    if args.timeout is not None and args.timeout <= 0:
        raise ConfigError("--timeout 必须为正")
    executor = LTspiceExecutor(find_ltspice(args.ltspice or config.ltspice))
    print(f"LTspice: {executor.exe}")
    for warning in netlist.warnings:
        print(f"[警告] {warning}", file=sys.stderr)

    all_failed = False
    for mode in modes:
        out_dir = args.out / _output_name(args.experiment) / mode
        for stale in (out_dir / "failed_logs").glob("run_*.log"):
            stale.unlink()
        runner = Runner(
            netlist,
            executor,
            timeout_s=args.timeout or config.timeout_s,
            workers=args.workers or config.workers,
            threads=config.threads,
            work_root=args.work_root,
            failed_log_dir=out_dir / "failed_logs",
        )
        print(f"[{mode}] {MODE_TITLES[mode]}（{'并发 ' + str(runner.workers) if runner.workers > 1 else '串行'}）")
        experiment = Experiment(config, runner)
        result = RUNNERS[mode](experiment)
        report = write_report(out_dir, build_payload(experiment, mode, result))
        total = len(experiment.records)
        errors = sum(r.overall == "error" for r in experiment.records)
        all_failed |= errors == total
        print(f"  {executor.source}: {total} 次仿真，{errors} 次无有效结果")
        print(f"  报告: {report.resolve()}")
    print(f"索引: {write_index(args.out).resolve()}")
    return 3 if all_failed else 0


def _check(args: argparse.Namespace) -> int:
    config, netlist = load_experiment(args.experiment)
    print(f"配置有效: {config.name}")
    print(f"  网表: {config.netlist}（{', '.join('.' + a for a in sorted(netlist.analyses))}）")
    print(f"  调度: {'受控并发' if netlist.parallel_safe else '串行'}")
    print(f"  模式: {', '.join(config.modes)}")
    print(f"  指标: {', '.join(m.name for m in config.metrics)}")
    try:
        print(f"  LTspice: {find_ltspice(config.ltspice)}")
    except FileNotFoundError as exc:
        print(f"  LTspice: {exc}")
    for warning in netlist.warnings:
        print(f"  警告: {warning}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        return _run(args) if args.command == "run" else _check(args)
    except (ConfigError, NetlistError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已中断：LTspice 已终止，临时目录已清理，本模式未生成报告", file=sys.stderr)
        return 130
