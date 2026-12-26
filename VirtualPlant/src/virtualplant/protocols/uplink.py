"""VOFA+ 上行调参解码器插件口。

解码器只负责“字节流 -> (参数名, 数值)”，与传输方式和引擎无关；
在 server.yaml 中写 `uplink: 文件.py:类` 即可替换为别的调参协议。
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class UplinkDecoder(ABC):
    @abstractmethod
    def feed(self, data: bytes) -> list[tuple[str, float]]:
        """喂入任意切分的字节，返回本次解析出的完整调参命令。"""


class KeyValueUplink(UplinkDecoder):
    """每行一条 `参数=数值` 或 `参数:数值`。"""

    MAX_LINE = 256

    def __init__(self) -> None:
        self.buffer = b""

    def feed(self, data: bytes) -> list[tuple[str, float]]:
        *lines, self.buffer = (self.buffer + data).split(b"\n")
        if len(self.buffer) > self.MAX_LINE:
            self.buffer = b""
        commands = []
        for line in lines:
            name, sep, value = line.decode("utf-8", "replace").replace(":", "=", 1).partition("=")
            try:
                if sep:
                    commands.append((name.strip(), float(value)))
            except ValueError:
                continue
        return commands
