"""Run the whole MOCK DEMO: load plan, upload over HTTP, derive, archive, report, prompt."""

from __future__ import annotations

import json
import secrets
import sys
import threading
import urllib.request
from datetime import datetime
from pathlib import Path

from benchlog.plan import load_plan
from benchlog.server import BenchServer

HERE = Path(__file__).resolve().parent


def encode_form(parts: list[tuple[str, str | None, bytes]]) -> tuple[str, bytes]:
    boundary = secrets.token_hex(16)
    body = b""
    for name, filename, content in parts:
        file_part = f'; filename="{filename}"' if filename else ""
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{file_part}\r\n\r\n'.encode()
        body += content + b"\r\n"
    return f"multipart/form-data; boundary={boundary}", body + f"--{boundary}--\r\n".encode()


def post(url: str, body: bytes = b"", content_type: str = "application/json") -> dict:
    request = urllib.request.Request(url, data=body, headers={"Content-Type": content_type}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        return json.load(response)


def run(workspace: Path) -> dict:
    plan = load_plan(HERE / "test_plan.yaml")
    inputs = HERE / "mock_inputs"
    submissions = json.loads((inputs / "submissions.json").read_text(encoding="utf-8"))["records"]
    server = BenchServer(("127.0.0.1", 0), plan, workspace, quiet=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    saved = []
    try:
        for item in submissions:
            images = item.pop("images")
            parts = [("payload", None, json.dumps(item).encode())]
            for image in images:
                parts.append(("image", image["path"], (inputs / image["path"]).read_bytes()))
                parts.append(("image_kind", None, image["kind"].encode()))
            content_type, body = encode_form(parts)
            saved.append(post(f"{base}/api/records", body, content_type)["record"])
        report = post(f"{base}/api/report")
    finally:
        server.shutdown()
        server.server_close()
    return {"records": saved, "report_dir": workspace / Path(report["html"].removeprefix("/files/")).parent}


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    default = HERE / "output" / datetime.now().strftime("demo_%Y%m%d_%H%M%S")
    target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else default
    result = run(target)
    for record in result["records"]:
        print(f"已归档 [MOCK DEMO] {record['record_id']}  效率 {record['derived']['efficiency']['value']:.2f} %")
    print(f"报告目录：{result['report_dir']}")
    for path in sorted(result["report_dir"].rglob("*.*")):
        print(f"  {path.relative_to(result['report_dir'])}")
