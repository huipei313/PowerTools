import asyncio
import json
import sys
from pathlib import Path

import pytest
import yaml
from websockets.asyncio.client import connect

from virtualplant.app import App
from virtualplant.engine.preset import load_preset
from virtualplant.engine.simulator import Simulator

ROOT = Path(__file__).resolve().parents[1]
PRESETS = ROOT / "presets"
PRESET_NAMES = sorted(p.stem for p in PRESETS.glob("*.yaml"))


@pytest.fixture
def make_sim():
    opened = []

    def make(name_or_path, **params):
        path = name_or_path if isinstance(name_or_path, Path) else PRESETS / f"{name_or_path}.yaml"
        sim = Simulator(load_preset(path))
        opened.append(sim)
        if params:
            sim.set_params(params)
        return sim

    yield make
    for sim in opened:
        sim.close()


@pytest.fixture
def server_config(tmp_path):
    """全部端口为 0（由系统分配）的服务配置，可追加协议。"""

    def make(extra=(), vofa_frame="justfloat", preset="buck_sync"):
        (tmp_path / "scpi_map.yaml").write_text((ROOT / "config/scpi_map.yaml").read_text(encoding="utf-8"),
                                                encoding="utf-8")
        path = tmp_path / "server.yaml"
        path.write_text(yaml.safe_dump({
            "host": "127.0.0.1", "default_preset": preset, "presets": str(PRESETS),
            "protocols": [
                {"name": "web", "type": "web", "options": {"port": 0}},
                {"name": "vofa_tcp", "type": "vofa",
                 "options": {"port": 0, "frame": vofa_frame, "uplink": "key_value"}},
                {"name": "vofa_udp", "type": "vofa",
                 "options": {"port": 0, "transport": "udp", "frame": "firewater"}},
                {"name": "scpi", "type": "scpi", "options": {"port": 0}},
                {"name": "recorder", "type": "recorder", "options": {"dir": "records"}},
                *extra,
            ]}), encoding="utf-8")
        return path

    return make


def run_app(config, scenario, timeout=30):
    async def go():
        async with App(config) as app:
            await asyncio.wait_for(scenario(app), timeout)

    asyncio.run(go())


class Rpc:
    """最小 JSON-RPC 客户端：应答与通知分流。"""

    def __init__(self, ws):
        self.ws, self.next_id, self.notes, self.waves = ws, 0, [], []

    async def pump(self):
        message = await self.ws.recv()
        if isinstance(message, bytes):
            self.waves.append(message)
            return None
        data = json.loads(message)
        if "method" in data:
            self.notes.append(data)
            return None
        return data

    async def raw(self, method, params=None):
        self.next_id += 1
        await self.ws.send(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                                       "params": params or {}}))
        while True:
            data = await self.pump()
            if data and data["id"] == self.next_id:
                return data

    async def call(self, method, **params):
        data = await self.raw(method, params)
        assert "error" not in data, data
        return data["result"]

    async def until(self, predicate):
        while not (found := predicate()):
            await self.pump()
        return found


def ws_connect(app, **kwargs):
    return connect(f"ws://127.0.0.1:{app.adapter('web').port}/ws", proxy=None, **kwargs)
