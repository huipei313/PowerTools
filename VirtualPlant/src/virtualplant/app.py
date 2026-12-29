"""按 server.yaml 装配 Hub 与全部协议适配器。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from .engine.preset import check_keys, load_yaml
from .errors import ConfigError
from .hub import Hub
from .plugins import resolve
from .protocols.base import AdapterContext, ProtocolAdapter
from .protocols.rpc import RpcDispatcher, register_core

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class App:
    def __init__(self, config_path: Path, *, preset: str | None = None, host: str | None = None,
                 preset_dir: Path | None = None, web_dir: Path | None = None):
        config = check_keys(load_yaml(config_path), config_path.name, {"protocols"},
                            {"host", "default_preset", "presets"})
        base = config_path.resolve().parent
        preset_dir = preset_dir or (base / config.get("presets", "../presets")).resolve()
        name = preset or config.get("default_preset")
        if not name:
            raise ConfigError("未指定预设：请在 server.yaml 写 default_preset，或使用 --preset")
        self.hub = Hub(preset_dir, name)
        self.rpc = RpcDispatcher()
        self.ctx = AdapterContext(self.hub, self.rpc, base, host or str(config.get("host", "127.0.0.1")),
                                  web_dir or PROJECT_ROOT / "web")
        self.adapters: list[ProtocolAdapter] = []
        try:
            self._assemble(config)
        except BaseException:
            self.hub.sim.close()
            raise

    def _assemble(self, config: dict) -> None:
        register_core(self.rpc, self.hub, lambda: self.adapters)
        if not isinstance(config["protocols"], list):
            raise ConfigError("protocols 应为列表")
        for i, raw in enumerate(config["protocols"]):
            self._add(raw, f"protocols[{i}]")

    def _add(self, raw: Any, where: str) -> None:
        check_keys(raw, where, {"name", "type"}, {"enabled", "options"})
        if not raw.get("enabled", True):
            return
        name = str(raw["name"])
        if any(a.name == name for a in self.adapters):
            raise ConfigError(f"协议名重复：{name}")
        cls = resolve("protocol", str(raw["type"]), self.ctx.base_dir)
        self.adapters.append(cls(name, self.ctx, dict(raw.get("options") or {})))

    def adapter(self, name: str) -> ProtocolAdapter:
        return next(a for a in self.adapters if a.name == name)

    async def start(self) -> None:
        self._started: list[ProtocolAdapter] = []
        try:
            for adapter in self.adapters:
                try:
                    await adapter.start()
                except OSError as exc:
                    raise ConfigError(f"协议 {adapter.name} 启动失败（端口被占用或地址不可用）：{exc}") from exc
                self._started.append(adapter)
        except BaseException:
            await self.stop()
            raise
        self._loop_task = asyncio.create_task(self.hub.run())

    async def wait(self) -> None:
        await self._loop_task

    async def stop(self) -> None:
        task = getattr(self, "_loop_task", None)
        if task:
            task.cancel()
        for adapter in reversed(self._started):
            await adapter.stop()
        self._started = []
        self.hub.sim.close()

    async def __aenter__(self) -> "App":
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()
