from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import aiohttp

from powerhub.config import DEFAULT_CONFIG, load_config
from powerhub.server import PowerHubServer


def _make_config(tmp_path: Path, *, allow_run: bool = False):
    base = load_config(DEFAULT_CONFIG, host="127.0.0.1", port=0, domain="localhost")
    return replace(
        base,
        bomguard=replace(base.bomguard, enabled=False),
        benchlog=replace(base.benchlog, enabled=False),
        virtualplant=replace(base.virtualplant, enabled=False),
        radarflow=replace(base.radarflow, enabled=False),
        spicelab=replace(base.spicelab, run_out_dir=tmp_path / "sl_out", allow_run=allow_run),
    )


def test_spicelab_reports_check_and_guards(tmp_path: Path):
    async def scenario():
        hub = PowerHubServer(_make_config(tmp_path, allow_run=False))
        port = await hub.start()
        headers = {"Host": f"spice.localhost:{port}"}
        base_url = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{base_url}/", headers=headers) as resp:
                    assert resp.status == 200
                    assert "SpiceLab" in await resp.text()

                async with client.get(f"{base_url}/api/experiments", headers=headers) as resp:
                    assert resp.status == 200
                    data = await resp.json()
                    assert data["allow_run"] is False
                    exp_ids = {e["id"] for e in data["experiments"]}
                    assert "filter_ac" in exp_ids

                async with client.get(f"{base_url}/api/reports", headers=headers) as resp:
                    assert resp.status == 200
                    reports = (await resp.json())["reports"]
                    if reports:
                        async with client.get(f"{base_url}{reports[0]['view_url']}", headers=headers) as rhtml:
                            assert rhtml.status == 200
                            assert "<!doctype html>" in (await rhtml.text()).lower()

                async with client.post(
                    f"{base_url}/api/check",
                    json={"experiment_id": "filter_ac"},
                    headers=headers,
                ) as resp:
                    assert resp.status == 200
                    assert (await resp.json())["valid"] is True

                async with client.post(
                    f"{base_url}/api/run",
                    json={"experiment_id": "filter_ac", "mode": "grid"},
                    headers=headers,
                ) as resp:
                    assert resp.status == 403

                async with client.post(
                    f"{base_url}/api/check",
                    json={"experiment_id": "../evil"},
                    headers=headers,
                ) as resp:
                    assert resp.status == 404

                async with client.get(f"{base_url}/view/0/..%2fx/grid/report.html", headers=headers) as resp:
                    assert resp.status in (400, 404)
        finally:
            await hub.stop()

    asyncio.run(scenario())
