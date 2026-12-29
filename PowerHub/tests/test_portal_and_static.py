from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import aiohttp

from powerhub.config import DEFAULT_CONFIG, load_config
from powerhub.server import PowerHubServer


def _make_config(tmp_path: Path):
    base = load_config(DEFAULT_CONFIG, host="127.0.0.1", port=0, domain="example.com")
    return replace(
        base,
        bomguard=replace(base.bomguard, reports_dir=tmp_path / "bom"),
        benchlog=replace(base.benchlog, enabled=False, workspace=tmp_path / "bench"),
        virtualplant=replace(base.virtualplant, enabled=False, records_dir=tmp_path / "vp"),
        radarflow=replace(base.radarflow, render_out_dir=tmp_path / "rf"),
        spicelab=replace(base.spicelab, run_out_dir=tmp_path / "sl", allow_run=False),
    )


def test_portal_static_and_unknown_subdomain(tmp_path: Path):
    async def scenario():
        hub = PowerHubServer(_make_config(tmp_path))
        port = await hub.start()
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"http://127.0.0.1:{port}/", headers={"Host": f"localhost:{port}"}) as resp:
                    assert resp.status == 200
                    text = await resp.text()
                    assert "PowerHub" in text

                async with client.get(
                    f"http://127.0.0.1:{port}/api/status",
                    headers={"Host": f"tools.example.com", "X-Forwarded-Proto": "https"},
                ) as resp:
                    assert resp.status == 200
                    data = await resp.json()
                    assert data["scheme"] == "https"
                    keys = [t["key"] for t in data["tools"]]
                    assert keys == ["loopplay", "debuger", "bomguard", "benchlog", "virtualplant", "radarflow", "spicelab"]
                    lp = next(t for t in data["tools"] if t["key"] == "loopplay")
                    assert lp["status"]["ready"] is True
                    assert lp["url"].startswith("https://loop.")

                async with client.get(f"http://127.0.0.1:{port}/", headers={"Host": f"loop.localhost:{port}"}) as resp:
                    assert resp.status == 200
                    assert "LoopPlay" in await resp.text()

                async with client.get(f"http://127.0.0.1:{port}/", headers={"Host": f"debug.localhost:{port}"}) as resp:
                    assert resp.status == 200
                    assert "DebugER" in await resp.text()

                async with client.get(
                    f"http://127.0.0.1:{port}/..%2fpyproject.toml",
                    headers={"Host": f"loop.localhost:{port}"},
                ) as resp:
                    assert resp.status in (400, 404)

                async with client.get(
                    f"http://127.0.0.1:{port}/",
                    headers={"Host": f"unknown.localhost:{port}"},
                ) as resp:
                    assert resp.status == 404
                    assert "未知子域名" in await resp.text()
        finally:
            await hub.stop()

    asyncio.run(scenario())
