from __future__ import annotations

import asyncio
import json
import struct
import zlib
from dataclasses import replace
from pathlib import Path

import aiohttp
from aiohttp import WSMsgType

from powerhub.config import DEFAULT_CONFIG, load_config
from powerhub.server import PowerHubServer


def _tiny_png() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack("!IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\xff\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _make_config(tmp_path: Path):
    base = load_config(DEFAULT_CONFIG, host="127.0.0.1", port=0, domain="localhost")
    return replace(
        base,
        bomguard=replace(base.bomguard, enabled=False),
        radarflow=replace(base.radarflow, enabled=False),
        spicelab=replace(base.spicelab, enabled=False),
        benchlog=replace(base.benchlog, workspace=tmp_path / "bench_ws"),
        virtualplant=replace(base.virtualplant, records_dir=tmp_path / "vp_records"),
    )


def test_live_proxy_benchlog_and_virtualplant(tmp_path: Path):
    async def scenario():
        hub = PowerHubServer(_make_config(tmp_path))
        port = await hub.start()
        base_url = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                # --- BenchLog ---
                bench_host = f"bench.localhost:{port}"
                bench_headers = {"Host": bench_host}
                async with client.get(f"{base_url}/", headers=bench_headers) as resp:
                    assert resp.status == 200
                    assert "BenchLog" in await resp.text()

                async with client.get(f"{base_url}/api/plan", headers=bench_headers) as resp:
                    assert resp.status == 200
                    plan = await resp.json()
                    assert plan["project"]["id"] == "demo-buck"

                # Preview with matching Origin (must pass CSRF guard)
                preview_headers = {"Host": bench_host, "Origin": f"http://{bench_host}"}
                async with client.post(
                    f"{base_url}/api/preview",
                    json={"condition": "vin12-io1p5", "readings": {"Vin": "12", "Iin": "0.68", "Vout": "5.01", "Iout": "1.5"}},
                    headers=preview_headers,
                ) as resp:
                    assert resp.status == 200
                    prev = await resp.json()
                    assert prev["derived"]["efficiency"]["value"] is not None

                # Cross-site Origin must still be rejected by BenchLog
                async with client.post(
                    f"{base_url}/api/preview",
                    json={"condition": "vin12-io1p5", "readings": {}},
                    headers={"Host": bench_host, "Origin": "https://evil.example.com"},
                ) as resp:
                    assert resp.status == 403

                # Multipart record submission with PNG image
                form = aiohttp.FormData()
                form.add_field(
                    "payload",
                    json.dumps({
                        "condition": "vin12-io1p5",
                        "source_type": "mock_demo",
                        "readings": {"Vin": "12", "Iin": "0.68", "Vout": "5.01", "Iout": "1.5"},
                        "tags": [],
                        "notes": "PowerHub proxy test",
                        "test_date": "2026-12-27",
                    }),
                )
                form.add_field("image", _tiny_png(), filename="scope.png", content_type="image/png")
                form.add_field("image_kind", "scope")
                async with client.post(f"{base_url}/api/records", data=form, headers=preview_headers) as resp:
                    assert resp.status == 201
                    rec = (await resp.json())["record"]
                    assert len(rec["images"]) == 1

                # Generate report & fetch generated report HTML through /files/...
                async with client.post(f"{base_url}/api/report", headers=preview_headers) as resp:
                    assert resp.status == 201
                    rep = await resp.json()
                    assert rep["records"] == 1
                async with client.get(f"{base_url}{rep['html']}", headers=bench_headers) as resp:
                    assert resp.status == 200
                    assert "<!doctype html>" in (await resp.text()).lower()

                # --- VirtualPlant ---
                vp_host = f"plant.localhost:{port}"
                vp_headers = {"Host": vp_host}
                async with client.get(f"{base_url}/", headers=vp_headers) as resp:
                    assert resp.status == 200
                    assert "VirtualPlant" in await resp.text()

                async with client.ws_connect(
                    f"ws://127.0.0.1:{port}/ws",
                    headers={"Host": vp_host, "Origin": f"http://{vp_host}"},
                ) as ws:
                    async def rpc_call(rid: int, method: str, params: dict | None = None):
                        await ws.send_json({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
                        while True:
                            msg = await asyncio.wait_for(ws.receive(), timeout=5)
                            if msg.type == WSMsgType.TEXT:
                                data = json.loads(msg.data)
                                if data.get("id") == rid:
                                    assert "error" not in data, data
                                    return data["result"]

                    presets = await rpc_call(1, "preset.list")
                    assert any(p["name"] == "buck_sync" for p in presets)
                    desc = await rpc_call(2, "system.describe")
                    assert desc["name"] == "buck_sync"
                    sub = await rpc_call(3, "wave.subscribe", {"format": "binary"})
                    assert len(sub["channels"]) > 0
                    await rpc_call(4, "output.set", {"on": True})

                    got_vpw1 = False
                    for _ in range(40):
                        msg = await asyncio.wait_for(ws.receive(), timeout=5)
                        if msg.type == WSMsgType.BINARY and msg.data[:4] == b"VPW1":
                            got_vpw1 = True
                            break
                    assert got_vpw1, "did not receive VPW1 binary wave frame over proxied /ws"
                    saved = await rpc_call(5, "record.save", {"label": "MOCK"})
                    records = await rpc_call(6, "record.list")
                    assert any(item["id"] == saved["id"] for item in records)
                    assert (hub.config.virtualplant.records_dir / f"{saved['id']}.json").is_file()
        finally:
            await hub.stop()

    asyncio.run(scenario())
