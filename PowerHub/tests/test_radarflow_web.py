from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import aiohttp
import yaml

from powerhub.archive import current_report
from powerhub.config import DEFAULT_CONFIG, load_config
from powerhub.server import PowerHubServer


def _make_config(tmp_path: Path):
    base = load_config(DEFAULT_CONFIG, host="127.0.0.1", port=0, domain="localhost")
    render_out = tmp_path / "radar_out"
    return replace(
        base,
        bomguard=replace(base.bomguard, enabled=False),
        benchlog=replace(base.benchlog, enabled=False),
        virtualplant=replace(base.virtualplant, enabled=False),
        radarflow=replace(base.radarflow, output_dirs=(render_out,), render_out_dir=render_out),
        spicelab=replace(base.spicelab, enabled=False),
    )


def test_concurrent_topic_uploads_publish_complete_versions(tmp_path: Path):
    from test_regressions import call, form, running

    cfg = _make_config(tmp_path)
    radar = cfg.radarflow
    template = yaml.safe_load((radar.topics_dir / "template_entity_audit.yaml").read_text(encoding="utf-8"))
    inputs = [("inputs", p.read_bytes(), p.name) for p in (radar.examples_dir / "entity_audit").glob("*.json")]
    titles = {f"MOCK sample {i}" for i in range(4)}

    async def scenario():
        async with running(cfg) as (_, client, _):
            async def submit(title):
                topic = {**template, "topic": {**template["topic"], "title": title}}
                upload = form(("topic", yaml.safe_dump(topic).encode(), "topic.yaml"), *inputs)
                status, result, _ = await call(client, "POST", "radar.localhost", "/api/render", data=upload)
                assert status == 201 and result["title"] == title
            await asyncio.gather(*(submit(title) for title in titles))
            _, data, _ = await call(client, "GET", "radar.localhost", "/api/topics")
            [item] = data["topics"]
            folder = radar.render_out_dir / template["topic"]["id"]
            active = current_report(folder)
            for key, name in (("view_url", "dashboard.html"), ("markdown_url", "diff_report.md"), ("json_url", "result.json")):
                async with client.get(item[key], headers={"Host": "radar.localhost"}) as resp:
                    body = await resp.read()
                    expected = (active / name).read_bytes()
                    if name.endswith(".html"):
                        assert resp.status == 200 and b"ph-back-bar" in body and item["title"].encode("utf-8") in body
                    else:
                        assert resp.status == 200 and body == expected
            assert item["title"] in titles
            versions = [folder, *(folder / ".powerhub-versions").iterdir()]
            assert len(versions) == len(titles)
            for version in versions:
                title = json.loads((version / "result.json").read_text(encoding="utf-8"))["topic"]["title"]
                titles.remove(title)
                for name in ("dashboard.html", "diff_report.md"):
                    assert title in (version / name).read_text(encoding="utf-8")
            assert not titles and not list(radar.render_out_dir.glob(".phb-*"))
    asyncio.run(scenario())


def test_radarflow_demo_upload_secret_and_traversal(tmp_path: Path):
    async def scenario():
        cfg = _make_config(tmp_path)
        hub = PowerHubServer(cfg)
        port = await hub.start()
        headers = {"Host": f"radar.localhost:{port}"}
        base_url = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                async with client.post(f"{base_url}/api/demo", headers=headers) as resp:
                    assert resp.status == 201
                    data = await resp.json()
                    assert len(data["rendered"]) == 2
                    for item in data["rendered"]:
                        async with client.get(f"{base_url}{item['view_url']}", headers=headers) as dash:
                            assert dash.status == 200
                            assert "<!doctype html>" in (await dash.text()).lower()

                async with client.get(f"{base_url}/api/topics", headers=headers) as resp:
                    assert resp.status == 200
                    topics = (await resp.json())["topics"]
                    assert len(topics) == 2

                # Direct upload render
                topic_bytes = (cfg.radarflow.topics_dir / "template_entity_audit.yaml").read_bytes()
                in_dir = cfg.radarflow.examples_dir / "entity_audit"
                form = aiohttp.FormData()
                form.add_field("topic", topic_bytes, filename="template_entity_audit.yaml", content_type="application/x-yaml")
                for fp in sorted(in_dir.glob("*.json")):
                    form.add_field("inputs", fp.read_bytes(), filename=fp.name, content_type="application/json")
                async with client.post(f"{base_url}/api/render", data=form, headers=headers) as resp:
                    assert resp.status == 201
                    assert (await resp.json())["mode"] == "entity_audit"

                # Secret detection must redact or reject cleanly without leaking raw key
                fake_secret = "sk-" + "A" * 32
                bad_form = aiohttp.FormData()
                bad_form.add_field("topic", topic_bytes, filename="template_entity_audit.yaml", content_type="application/x-yaml")
                first_json = sorted(in_dir.glob("*.json"))[0].read_text(encoding="utf-8")
                bad_form.add_field(
                    "inputs",
                    first_json.encode("utf-8").replace(b"}", f' ,"extra": "{fake_secret}"}}'.encode("utf-8"), 1),
                    filename="leak.json",
                    content_type="application/json",
                )
                async with client.post(f"{base_url}/api/render", data=bad_form, headers=headers) as resp:
                    # Either redacted during parse or rejected; raw secret must never appear in response
                    assert resp.status in (201, 400)
                    body = await resp.text()
                    assert fake_secret not in body
                    assert all(fake_secret.encode() not in p.read_bytes() for p in cfg.radarflow.render_out_dir.rglob("*") if p.is_file())

                # Disallowed file & path traversal
                async with client.get(f"{base_url}/view/0/template-entity-audit/feishu_card.dryrun.json", headers=headers) as resp:
                    assert resp.status == 404
                async with client.get(f"{base_url}/view/0/..%2fetc/dashboard.html", headers=headers) as resp:
                    assert resp.status in (400, 404)
        finally:
            await hub.stop()

    asyncio.run(scenario())
