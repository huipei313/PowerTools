"""协议插件口。新增协议 = 继承 ProtocolAdapter + 在 server.yaml 的 protocols 中登记。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import ConfigError
from ..hub import Hub
from .rpc import RpcDispatcher


FLOAT32_MAX = 3.4028234663852886e38


def to_float32(x: float) -> float:
    """限制到 float32 可表示的有限值，供二进制帧编码使用。"""
    if x != x:
        return 0.0
    return max(-FLOAT32_MAX, min(FLOAT32_MAX, x))


@dataclass(slots=True)
class AdapterContext:
    hub: Hub
    rpc: RpcDispatcher
    base_dir: Path
    host: str
    web_dir: Path


class ProtocolAdapter(ABC):
    """协议适配器：只通过 self.hub 访问引擎，可用 self.rpc.register 增加 JSON-RPC 方法。"""

    OPTIONS: dict[str, Any] = {}

    def __init__(self, name: str, ctx: AdapterContext, options: dict[str, Any]):
        unknown = options.keys() - self.OPTIONS.keys()
        if unknown:
            raise ConfigError(f"协议 {name} 含未知选项：{'、'.join(sorted(unknown))}")
        self.name, self.ctx, self.hub, self.rpc = name, ctx, ctx.hub, ctx.rpc
        self.opt = {**self.OPTIONS, **options}
        self.host = self.opt.get("host") or ctx.host

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    def endpoint(self) -> str:
        """启动日志与 system.info 中显示的地址。"""
        return ""
