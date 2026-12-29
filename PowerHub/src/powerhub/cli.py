"""Command-line interface for PowerHub: serve / check / routes."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import ipaddress
import os
import signal
import sys
import tempfile
import threading
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from benchlog.plan import load_plan
from bomguard.config import load_rules
from spicelab.runner import WORK_PREFIX, WORK_ROOT_ENV, find_ltspice

from . import __version__
from .archive import directories, old_versions, tree_size
from .config import DEFAULT_CONFIG, PowerHubError, load_config
from .http_util import UPLOAD_PREFIX
from .server import PowerHubServer
from .services.virtualplant_svc import build_app


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="powerhub", description="PowerTools 统一子域名在线平台网关")
    parser.add_argument("--version", action="version", version=f"powerhub {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动统一子域名 Web 网关")
    check = sub.add_parser("check", help="校验配置及七大子项目路径/环境")
    routes = sub.add_parser("routes", help="打印子域名路由表及 Cloudflare Tunnel 示例配置")

    for cmd in (serve, check, routes):
        cmd.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="powerhub.yaml 路径")
        cmd.add_argument("--domain", help="覆盖 server.base_domain（例如 example.com）")
        cmd.add_argument("--extra-domain", action="append", default=[], help="额外允许的主域名，可重复")

    serve.add_argument("--host", help="监听地址（默认 127.0.0.1；局域网/Tailscale 可用 0.0.0.0）")
    serve.add_argument("--port", type=int, help="监听端口（默认 8000）")
    return parser


def _print_routes(config) -> None:
    bind = config.server.host
    upstream = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(bind, bind)
    if ":" in upstream:
        upstream = f"[{upstream}]"
    hostnames: list[str] = []
    for base in (config.server.base_domain, *config.server.extra_domains):
        scheme = config.server.public_scheme or ("http" if base == "localhost" else "https")
        port_suffix = f":{config.server.port}" if base == "localhost" and scheme == "http" else ""
        role = "主域名" if base == config.server.base_domain else "额外域名"
        print(f"子域名路由表（{role}：{base}，监听：{bind}，端口：{config.server.port}）")
        for key, labels in config.subdomains.items():
            hosts = [f"{label}.{base}" if label else base for label in labels]
            print(f"  {key:<13} {scheme}://{hosts[0]}{port_suffix}/   （别名：{', '.join(hosts)}）")
            hostnames += hosts
        print()

    if config.server.base_domain == "localhost" and not config.server.extra_domains:
        print("Cloudflare Tunnel ingress 示例（~/.cloudflared/config.yml；当前为本地 localhost，配置真实域名请用 powerhub routes --domain 你的域名）：")
    else:
        print("Cloudflare Tunnel ingress 示例（~/.cloudflared/config.yml）：")
    print("ingress:")
    for h in dict.fromkeys(hostnames):
        print(f"  - hostname: {h}")
        print(f"    service: http://{upstream}:{config.server.port}")
    print("  - service: http_status:404")


def _mib(size: int) -> str:
    return f"{size / 2**20:.1f} MiB"


def _print_storage(config) -> bool:
    """PowerHub never deletes reports, and a killed process cannot tidy up, so show what is there.

    Returns False when an archive cannot be read.
    """
    bom, radar, spice = config.bomguard.reports_dir, config.radarflow.render_out_dir, config.spicelab.run_out_dir
    archives = (
        ("BOMGuard", bom, lambda folders: []),
        ("BenchLog", config.benchlog.workspace, lambda folders: []),
        ("VirtualPlant", config.virtualplant.records_dir, lambda folders: []),
        ("RadarFlow", radar, lambda folders: folders),
        ("SpiceLab", spice, lambda folders: [mode for experiment in folders for mode in directories(experiment)]),
    )
    readable = True
    print("归档占用（不会自动清理）")
    for name, root, versioned in archives:
        try:
            old = [old_versions(report) for report in versioned(directories(root))]
        except OSError as exc:
            print(f"  {name:<13} 无法读取：{exc.strerror or exc}  {exc.filename or root}")
            readable = False
            continue
        count, size = sum(n for n, _ in old), sum(s for _, s in old)
        note = f"，其中被替换的旧版本 {count} 个、{_mib(size)}" if count else ""
        print(f"  {name:<13} {_mib(tree_size(root))}{note}  {root}")

    temp = Path(tempfile.gettempdir())
    work = Path(os.environ.get(WORK_ROOT_ENV) or temp)
    left = [*temp.glob(f"{UPLOAD_PREFIX}*"), *work.glob(f"{WORK_PREFIX}*")]
    for root in dict.fromkeys((bom, radar, spice)):
        left += root.glob(".phb-*")
    if left:
        print(f"临时目录 {len(left)} 个，{_mib(sum(map(tree_size, left)))}。"
              "PowerHub 和 SpiceLab 都没有运行时，它们是异常退出的残留，可手动删除：")
        for path in left:
            print(f"  {path}")
    return readable


def _cmd_check(config) -> int:
    print(f"配置有效：{config.config_path}")
    print(f"  监听：{config.server.host}:{config.server.port}  主域名：{config.server.base_domain}")
    print(f"  所有生效域：{', '.join(config.all_base_domains())}")

    vp = config.virtualplant
    web_config = vp.server_config if vp.enable_extra_protocols else vp.web_only_config
    preset = vp.presets_dir / f"{vp.preset}.yaml"
    bom, radar, spice = config.bomguard, config.radarflow, config.spicelab
    # Each loader is the one serve uses, so a file that would stop a service is reported here.
    checks = [
        ("LoopPlay", config.loopplay.enabled, (config.loopplay.web_dir / "index.html").is_file(), None, str(config.loopplay.web_dir)),
        ("DebugER", config.debuger.enabled, (config.debuger.web_dir / "index.html").is_file(), None, str(config.debuger.web_dir)),
        ("BOMGuard", bom.enabled, bom.examples_dir.is_dir() and bom.default_rules.is_file(),
         lambda: load_rules(bom.default_rules), f"{bom.examples_dir}, {bom.default_rules}"),
        ("BenchLog", config.benchlog.enabled, config.benchlog.plan.is_file(),
         lambda: load_plan(config.benchlog.plan), str(config.benchlog.plan)),
        ("VirtualPlant", vp.enabled, (vp.web_dir / "index.html").is_file() and preset.is_file() and web_config.is_file(),
         lambda: build_app(vp).hub.sim.close(), f"{preset}, {web_config}"),
        ("RadarFlow", radar.enabled, radar.topics_dir.is_dir() and radar.examples_dir.is_dir(), None,
         f"{radar.topics_dir}, {radar.examples_dir}"),
        ("SpiceLab", spice.enabled, spice.experiments_dir.is_dir(), None, str(spice.experiments_dir)),
    ]
    failed = 0
    for name, enabled, found, load, detail in checks:
        state = "禁用" if not enabled else ("就绪" if found else "缺失")
        if enabled and found and load:
            try:
                load()
            except Exception as exc:
                state, detail = "无效", f"{detail}\n    {str(exc) or type(exc).__name__}"
        failed += state in ("缺失", "无效")
        print(f"  {name:<13} [{state}]  {detail}")

    try:
        lt_path = find_ltspice(config.spicelab.ltspice or None)
        print(f"  LTspice       [已检测到]  {lt_path}")
    except FileNotFoundError as exc:
        print(f"  LTspice       [未检测到，仅影响在线运行]  {exc}")

    print()
    readable = _print_storage(config)
    print()
    _print_routes(config)
    return 1 if failed or not readable else 0


@contextmanager
def _on_console_close(request_stop, stopped: threading.Event):
    """Ctrl+Break and closing the window would otherwise end the process without any cleanup."""
    if sys.platform != "win32":
        yield
        return

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def handler(event):
        if event == signal.CTRL_C_EVENT:
            return False
        request_stop()
        if event != signal.CTRL_BREAK_EVENT:
            stopped.wait(10)  # Windows ends the process as soon as a close handler returns.
        return True

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.SetConsoleCtrlHandler(handler, True)
    try:
        yield
    finally:
        kernel32.SetConsoleCtrlHandler(handler, False)


async def _run_serve(config) -> None:
    loop, stop_event, stopped = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
    with _on_console_close(lambda: loop.call_soon_threadsafe(stop_event.set), stopped):
        try:
            await _serve_until(stop_event, config)
        finally:
            stopped.set()


async def _serve_until(stop_event: asyncio.Event, config) -> None:
    hub = PowerHubServer(config)
    port = await hub.start()
    bind = config.server.host
    display = f"[{bind}]" if ":" in bind else bind
    print(f"PowerHub v{__version__} 已启动：http://{display}:{port}/  （Ctrl+C 停止）")
    if not _is_loopback(config.server.host):
        print("提醒：当前已绑定非回环地址，且 PowerHub 本身无登录鉴权，请仅在 Tailscale 或 Cloudflare Access 保护下使用。")
    if bind in ("localhost", "127.0.0.1", "0.0.0.0", "::", "::1"):
        print(f"门户入口（本地测试）：http://localhost:{port}/")
        for key, labels in config.subdomains.items():
            if key != "portal":
                print(f"  {key:<13} http://{labels[0]}.localhost:{port}/")
    if config.server.base_domain != "localhost":
        print(f"已配置主域名 {config.server.base_domain}，外部入口请用 powerhub routes 核对。")
    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await hub.stop()
        print("PowerHub 已停止。")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace", line_buffering=True)
    args = _parser().parse_args(argv)
    try:
        config = load_config(
            args.config,
            host=getattr(args, "host", None),
            port=getattr(args, "port", None),
            domain=args.domain,
            extra_domains=args.extra_domain,
        )
        if args.command == "check":
            return _cmd_check(config)
        if args.command == "routes":
            _print_routes(config)
            return 0
        asyncio.run(_run_serve(config))
        return 0
    except PowerHubError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
