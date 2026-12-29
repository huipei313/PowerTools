from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import aiohttp

from powerhub.config import DEFAULT_CONFIG, load_config
from powerhub.server import PowerHubServer


def _make_config(tmp_path: Path):
    base = load_config(DEFAULT_CONFIG, host="127.0.0.1", port=0, domain="localhost")
    return replace(
        base,
        bomguard=replace(base.bomguard, reports_dir=tmp_path / "bom_reports"),
        benchlog=replace(base.benchlog, enabled=False),
        virtualplant=replace(base.virtualplant, enabled=False),
        radarflow=replace(base.radarflow, render_out_dir=tmp_path / "rf"),
        spicelab=replace(base.spicelab, run_out_dir=tmp_path / "sl", allow_run=False),
    )


def test_bomguard_check_diff_demo_and_errors(tmp_path: Path):
    async def scenario():
        cfg = _make_config(tmp_path)
        hub = PowerHubServer(cfg)
        port = await hub.start()
        headers = {"Host": f"bom.localhost:{port}"}
        base_url = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{base_url}/", headers=headers) as resp:
                    assert resp.status == 200
                    assert "BOMGuard" in await resp.text()

                async with client.post(f"{base_url}/api/demo", headers=headers) as resp:
                    assert resp.status == 201
                    demo = await resp.json()
                    assert len(demo["reports"]) == 2
                    for rep in demo["reports"]:
                        async with client.get(f"{base_url}{rep['report_url']}", headers=headers) as rhtml:
                            assert rhtml.status == 200
                            assert "MOCK 演示数据" in await rhtml.text()

                v1 = (cfg.bomguard.examples_dir / "mock_v1.csv").read_bytes()
                v2 = (cfg.bomguard.examples_dir / "mock_v2.csv").read_bytes()
                rails = (cfg.bomguard.examples_dir / "mock_rails.yaml").read_bytes()

                form = aiohttp.FormData()
                form.add_field("file", v1, filename="mock_v1.csv", content_type="text/csv")
                form.add_field("rails", rails, filename="mock_rails.yaml", content_type="application/x-yaml")
                form.add_field("note", "单元测试")
                async with client.post(f"{base_url}/api/check", data=form, headers=headers) as resp:
                    assert resp.status == 201
                    checked = await resp.json()
                    assert checked["mode"] == "check"
                    assert checked["components"] > 0

                dform = aiohttp.FormData()
                dform.add_field("v1", v1, filename="mock_v1.csv", content_type="text/csv")
                dform.add_field("v2", v2, filename="mock_v2.csv", content_type="text/csv")
                async with client.post(f"{base_url}/api/diff", data=dform, headers=headers) as resp:
                    assert resp.status == 201
                    diffed = await resp.json()
                    assert diffed["mode"] == "diff"

                async with client.get(f"{base_url}/api/reports", headers=headers) as resp:
                    assert resp.status == 200
                    assert len((await resp.json())["reports"]) == 4

                bad = aiohttp.FormData()
                bad.add_field("file", b"abc", filename="bad.txt", content_type="text/plain")
                async with client.post(f"{base_url}/api/check", data=bad, headers=headers) as resp:
                    assert resp.status == 400
                    assert "不支持" in (await resp.json())["error"]

                async with client.get(f"{base_url}/reports/..%2fsecret/report.html", headers=headers) as resp:
                    assert resp.status == 404
        finally:
            await hub.stop()

    asyncio.run(scenario())
