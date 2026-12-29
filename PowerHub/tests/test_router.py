from __future__ import annotations

from pathlib import Path

from aiohttp import web

from powerhub.config import DEFAULT_CONFIG, HubConfig, load_config
from powerhub.router import HostRouter, effective_scheme, parse_host_header


def _cfg(domain: str = "example.com", extra: list[str] | None = None) -> HubConfig:
    return load_config(DEFAULT_CONFIG, domain=domain, extra_domains=extra)


def test_parse_host_header():
    assert parse_host_header("bom.example.com:8000") == ("bom.example.com", 8000)
    assert parse_host_header("BOM.Example.COM.") == ("bom.example.com", None)
    assert parse_host_header("[::1]:8000") == ("::1", 8000)
    assert parse_host_header("127.0.0.1:8000") == ("127.0.0.1", 8000)
    assert parse_host_header("") == ("", None)


def test_resolve_subdomains_and_aliases():
    router = HostRouter(_cfg("example.com", ["home.lan"]))
    assert router.resolve("example.com") == "portal"
    assert router.resolve("tools.example.com") == "portal"
    assert router.resolve("hub.example.com") == "portal"
    assert router.resolve("loop.example.com:8000") == "loopplay"
    assert router.resolve("loopplay.localhost:8000") == "loopplay"
    assert router.resolve("debug.example.com") == "debuger"
    assert router.resolve("bom.example.com") == "bomguard"
    assert router.resolve("bench.home.lan:8000") == "benchlog"
    assert router.resolve("plant.localhost:8000") == "virtualplant"
    assert router.resolve("radar.example.com") == "radarflow"
    assert router.resolve("spice.example.com") == "spicelab"


def test_ip_and_tailscale_fallback_to_portal():
    router = HostRouter(_cfg("example.com"))
    assert router.resolve("127.0.0.1:8000") == "portal"
    assert router.resolve("192.168.1.50:8000") == "portal"
    assert router.resolve("100.64.0.1:8000") == "portal"
    assert router.resolve("[::1]:8000") == "portal"
    assert router.resolve("my-pc.tailnet-abc.ts.net:8000") == "portal"


def test_unknown_subdomain_returns_none():
    router = HostRouter(_cfg("example.com"))
    assert router.resolve("nope.example.com") is None
    assert router.resolve("a.b.example.com") is None
    assert router.resolve("unknown.localhost:8000") is None


def test_longest_base_domain_wins():
    router = HostRouter(_cfg("tools.example.com", ["example.com"]))
    assert router.resolve("tools.example.com") == "portal"
    assert router.resolve("bom.tools.example.com") == "bomguard"
    assert router.resolve("bom.example.com") == "bomguard"


def test_service_url_and_forwarded_proto():
    router = HostRouter(_cfg("example.com"))
    assert effective_scheme("http", "https", "") == "https"
    assert effective_scheme("http", None, "https") == "https"
    assert effective_scheme("http", None, "") == "http"

    assert router.service_url("benchlog", scheme="https", request_host="tools.example.com") == "https://bench.example.com/"
    assert router.service_url("benchlog", scheme="http", request_host="localhost:8000") == "http://bench.localhost:8000/"
    assert router.service_url("benchlog", scheme="https", request_host="tools.example.com:443") == "https://bench.example.com/"
    assert router.service_url("virtualplant", scheme="http", request_host="100.64.0.1:8000") == "http://plant.example.com:8000/"


def test_allowed_hosts_includes_localhost_and_custom():
    cfg = _cfg("example.com")
    hosts = cfg.allowed_hosts_for("benchlog")
    assert "bench.localhost" in hosts
    assert "benchlog.localhost" in hosts
    assert "bench.example.com" in hosts
    assert "benchlog.example.com" in hosts
