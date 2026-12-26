"""完整协议插件示例：TCP 文本行 `SET 参数 数值` / `GET 参数` / `LIST`。

在 server.yaml 中把 line_tuner 的 enabled 改为 true 即可启用，引擎与内置协议无需改动。
"""

import asyncio

from virtualplant.errors import VirtualPlantError
from virtualplant.protocols.base import ProtocolAdapter


class LineTuner(ProtocolAdapter):
    OPTIONS = {"host": None, "port": 9100}

    async def start(self):
        self.writers = set()
        self.server = await asyncio.start_server(self.serve, self.host, self.opt["port"])
        self.port = self.server.sockets[0].getsockname()[1]
        self.rpc.register("line_tuner.execute", self.execute)

    async def stop(self):
        self.server.close()
        for writer in list(self.writers):
            writer.close()

    def endpoint(self):
        return f"tcp://{self.host}:{self.port}（行文本调参示例）"

    def execute(self, line: str) -> str:
        match line.split():
            case ["LIST"]:
                return " ".join(self.hub.sim.values)
            case ["GET", name] if name in self.hub.sim.values:
                return f"{self.hub.sim.values[name]:g}"
            case ["SET", name, value]:
                try:
                    self.hub.set_params({name: float(value)}, self.name)
                    return "OK"
                except (ValueError, VirtualPlantError) as exc:
                    return f"ERR {exc}"
        return "ERR 用法：SET 参数 数值 | GET 参数 | LIST"

    async def serve(self, reader, writer):
        self.writers.add(writer)
        try:
            while line := await reader.readline():
                if self.hub.link_ok(self.name):
                    writer.write((self.execute(line.decode("utf-8", "replace")) + "\n").encode())
                    await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            self.writers.discard(writer)
            writer.close()
