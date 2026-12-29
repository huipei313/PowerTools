import base64
import http.client
import json
import socket
import threading
from pathlib import Path

import pytest
from run_demo import encode_form

from benchlog.server import HttpError, BenchServer, parse_multipart


class Client:
    def __init__(self, server):
        self.port = server.server_address[1]

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def upload(self, payload, images=(), headers=None):
        parts = [("payload", None, json.dumps(payload).encode())]
        for name, data, kind in images:
            parts += [("image", name, data), ("image_kind", None, kind.encode())]
        content_type, body = encode_form(parts)
        status, _, data = self.request("POST", "/api/records", body, {"Content-Type": content_type, **(headers or {})})
        return status, json.loads(data)


@pytest.fixture
def start(plan, workspace):
    servers = []

    def launch(**options):
        server = BenchServer(("127.0.0.1", 0), plan, workspace, quiet=True, **options)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return Client(server)

    yield launch
    for server in servers:
        server.shutdown()
        server.server_close()


PAYLOAD = {"condition": "hot", "source_type": "measured", "readings": {"ref": "85", "raw": "85.5"},
           "tags": ["首测"], "notes": "n", "test_date": "2026-03-05"}


def test_upload_archives_record_and_image(start, workspace, png):
    client = start()
    status, data = client.upload(PAYLOAD, [("示波器.png", png, "scope")])
    assert status == 201
    record = data["record"]
    assert record["record_id"] == "2026-03-05_temp-probe_hot_001"
    assert record["derived"]["err"]["value"] == pytest.approx(0.5)
    assert {row["baseline"] for row in data["comparison"]} == {"calc", "spice"}
    image = record["images"][0]["file"]
    assert (workspace / "archive" / image).read_bytes() == png
    status, headers, body = client.request("GET", f"/files/archive/{image}")
    assert (status, headers["Content-Type"], body) == (200, "image/png", png)
    assert headers["X-Content-Type-Options"] == "nosniff"
    listing = json.loads(client.request("GET", "/api/records")[2])
    assert listing["total"] == 1


def test_binary_content_survives_multipart():
    data = bytes(range(256)) + b"\r\n--other\r\n\r\n\r\n"
    content_type, body = encode_form([("image", "a.png", data), ("image_kind", None, b"scope")])
    assert parse_multipart(content_type, body) == [("image", "a.png", data), ("image_kind", None, b"scope")]
    with pytest.raises(HttpError):
        parse_multipart(content_type, body[:-10])


def test_web_page_and_report_flow(start):
    client = start()
    for path in ("/", "/app.js", "/style.css"):
        status, _, body = client.request("GET", path)
        assert status == 200 and b"http://" not in body and b"https://" not in body
    plan = json.loads(client.request("GET", "/api/plan")[2])
    assert [s["id"] for s in plan["source_types"]] == ["measured", "simulation", "calculation", "mock_demo"]
    client.upload(PAYLOAD)
    status, _, body = client.request("POST", "/api/report", b"")
    links = json.loads(body)
    assert status == 201
    for key in ("html", "markdown", "prompt"):
        assert client.request("GET", links[key])[0] == 200
    status, _, prompt = client.request("GET", "/api/prompt?record=2026-03-05_temp-probe_hot_001")
    assert status == 200 and "无法辨认" in prompt.decode("utf-8")


def test_preview_does_not_save(start, workspace):
    client = start()
    body = json.dumps({"condition": "hot", "readings": {"ref": "85", "raw": "x"}}).encode()
    status, _, data = client.request("POST", "/api/preview", body)
    data = json.loads(data)
    assert status == 200 and "raw" in data["errors"] and data["derived"]["err"]["value"] is None
    assert not workspace.exists()


@pytest.mark.parametrize("change", [
    {"source_type": ""}, {"source_type": None}, {"readings": []}, {"tags": "a"}, {"record_id": "x"}, {"condition": "x"},
])
def test_invalid_payloads(start, workspace, change):
    status, data = start().upload({**PAYLOAD, **change})
    assert status == 400 and data["error"]
    assert not workspace.exists()


def test_rejects_non_images_and_malformed_bodies(start, workspace):
    client = start()
    assert client.upload(PAYLOAD, [("a.png", b"<html><script>", "scope")])[0] == 400
    assert client.request("POST", "/api/records", b"{}", {"Content-Type": "application/json"})[0] == 415
    assert client.request("POST", "/api/records", b"x", {"Content-Type": "multipart/form-data; boundary=q"})[0] == 400
    assert client.request("POST", "/api/records", None, {"Content-Length": str(10**12)})[0] == 413
    assert not workspace.exists()


@pytest.mark.parametrize("path", [
    "/files/archive/../../test_plan.yaml", "/files/archive/%2e%2e/%2e%2e/calc.csv", "/files/..%5c..%5ctest_plan.yaml",
    "/files/C:/Windows/win.ini", "/files/archive", "/files/", "/../pyproject.toml", "/api/unknown",
])
def test_paths_outside_archive_are_hidden(start, path):
    client = start()
    client.upload(PAYLOAD)
    assert client.request("GET", path)[0] == 404


def test_cross_site_and_rebinding_requests_are_refused(start, workspace):
    client = start()
    assert client.upload(PAYLOAD, headers={"Origin": "http://evil.example"})[0] == 403
    assert client.upload(PAYLOAD, headers={"Origin": "null"})[0] == 403
    assert client.request("GET", "/api/records", headers={"Host": "evil.example"})[0] == 403
    assert not workspace.exists()
    for host in ("192.168.1.5:8765", "100.64.0.1:8765", "bench-pc:8765", "bench-pc.tail1234.ts.net", "[::1]:8765"):
        assert client.request("GET", "/api/plan", headers={"Host": host})[0] == 200
    same = f"127.0.0.1:{client.port}"
    assert client.upload(PAYLOAD, headers={"Origin": f"http://{same}"})[0] == 201


def test_access_code(start, workspace):
    client = start(access_code="口令 demo")
    status, headers, _ = client.request("GET", "/")
    assert status == 401 and headers["WWW-Authenticate"].startswith("Basic")
    bad = base64.b64encode(b"user:wrong").decode()
    assert client.upload(PAYLOAD, headers={"Authorization": f"Basic {bad}"})[0] == 401
    assert not workspace.exists()
    good = base64.b64encode("user:口令 demo".encode()).decode()
    assert client.upload(PAYLOAD, headers={"Authorization": f"Basic {good}"})[0] == 201


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_port_in_use_is_refused(start, plan, workspace, host):
    with pytest.raises(OSError):
        BenchServer((host, start().port), plan, workspace, quiet=True)


@pytest.mark.parametrize("path", [
    "/files///evil/share/x.png", "/files/%5c%5cevil%5cshare%5cx.png", "/files/archive/%5c%5cevil%5cshare%5cx.png",
    "/files/archive/%00.png", "/files/archive/a.png:s.png",
])
def test_network_paths_never_reach_the_file_system(start, monkeypatch, path):
    client = start()
    touched = []
    real = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: touched.append(self) or real(self, *a, **k))
    assert client.request("GET", path)[0] == 404
    assert touched == []


@pytest.mark.parametrize("change", [{"notes": "\ud83d"}, {"readings": {"\ud83d": "1"}}, {"readings": {"ref": 10**400}}])
def test_unusable_values_are_client_errors(start, workspace, change):
    status, data = start().upload({**PAYLOAD, **change})
    assert status == 400 and data["error"]
    assert not workspace.exists()


def test_extreme_values_return_valid_json(start, plan_dir):
    (plan_dir / "calc.csv").write_text("T,raw\n85,-1.7e308\n", encoding="utf-8")
    client = start()
    payload = {**PAYLOAD, "readings": {"ref": "85", "raw": "1.7e308"}}
    status, data = client.upload(payload)
    assert status == 201
    preview = client.request("POST", "/api/preview", json.dumps(payload).encode())[2]
    for text in (json.dumps(data), preview.decode("utf-8")):
        assert "Infinity" not in text and "NaN" not in text
    assert client.request("POST", "/api/report", b"")[0] == 201


def test_listing_reports_missing_images(start, workspace, png):
    client = start()
    record = client.upload(PAYLOAD, [("a.png", png, "scope")])[1]["record"]
    (workspace / "archive" / record["images"][0]["file"]).unlink()
    assert any("缺失" in p for p in json.loads(client.request("GET", "/api/records")[2])["problems"])


def test_content_security_policy_per_file_type(start, workspace, png):
    client = start()
    client.upload(PAYLOAD, [("a.png", png, "scope")])
    report = json.loads(client.request("POST", "/api/report", b"")[2])["html"]
    chart = report.replace("report.html", "charts/measured_raw_values.svg")

    def policy(path):
        status, headers, _ = client.request("GET", path)
        assert status == 200
        return dict(part.strip().partition(" ")[::2] for part in headers["Content-Security-Policy"].split(";"))

    assert policy("/")["script-src"] == "'self'" and policy("/")["style-src"] == "'self'"
    assert policy(report)["script-src"].startswith("'sha256-") and "connect-src" not in policy(report)
    assert policy(report)["default-src"] == "'none'"
    for path in (chart, "/files/archive/2026-03-05_temp-probe_hot_001_img01.png"):
        assert "script-src" not in policy(path) and "sandbox" in policy(path) and policy(path)["default-src"] == "'none'"


@pytest.mark.parametrize("disposition, filename", [
    ("name=\"image\"; filename*=UTF-8''%E6%B3%A2%E5%BD%A2.png", "波形.png"),
    ("name=\"image\"; filename=\"x.png\"; filename*=utf-8'zh'%E6%B3%A2.png", "波.png"),
    (r'name="image"; filename="a\"b.png"', 'a"b.png'),
    ("name=\"image\"; filename=\"end\\\"", "end\\"),
    ("name=\"image\"; filename=\"波形.png\"", "波形.png"),
])
def test_file_name_encodings(disposition, filename):
    body = f"--q\r\nContent-Disposition: form-data; {disposition}\r\n\r\nX\r\n--q--\r\n".encode()
    assert parse_multipart("multipart/form-data; boundary=q", body) == [("image", filename, b"X")]


def test_oversized_part_header_is_refused():
    body = b'--q\r\nContent-Disposition: form-data; name="' + b"a" * 10_000 + b'"\r\n\r\nX\r\n--q--\r\n'
    with pytest.raises(HttpError):
        parse_multipart("multipart/form-data; boundary=q", body)


@pytest.mark.parametrize("extra", [b"", b"Expect: 100-continue\r\n", b"Origin: http://evil.example\r\n"])
def test_refusal_does_not_wait_for_the_body(start, extra):
    client = start(access_code="x")
    with socket.create_connection(("127.0.0.1", client.port), timeout=3) as connection:
        connection.sendall(b"POST /api/records HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 500000\r\n" + extra + b"\r\n")
        status = connection.recv(100).split()[1]
    assert status == (b"403" if b"Origin" in extra else b"401")


def test_refusal_reaches_a_client_that_sends_a_large_body(start, workspace):
    client = start(access_code="x")
    for _ in range(5):
        assert client.request("POST", "/api/records", b"x" * 8_000_000)[0] == 401
    assert not workspace.exists()
