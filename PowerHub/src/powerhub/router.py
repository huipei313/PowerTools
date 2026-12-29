"""Subdomain-based Host header router and dynamic link builder."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from .config import HubConfig, valid_dns_name

_AUTHORITY = re.compile(r"(?:\[[a-fA-F0-9:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]{1,5})?")


def parse_host_header(host_header: str) -> tuple[str, int | None]:
    """Parse an HTTP Host header into (lowercase_hostname_without_trailing_dot, port_or_None)."""
    raw = host_header or ""
    if not _AUTHORITY.fullmatch(raw):
        return "", None
    try:
        parsed = urlsplit(f"//{raw}")
        hostname = (parsed.hostname or "").lower().removesuffix(".")
        if not (is_ip_address(hostname) or valid_dns_name(hostname)):
            return "", None
        port = parsed.port
        if port == 0:
            return "", None
    except ValueError:
        return "", None
    return hostname, port


def is_ip_address(hostname: str) -> bool:
    if not hostname:
        return False
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def effective_scheme(request_scheme: str, forwarded_proto: str | None, configured_scheme: str) -> str:
    """Resolve the client-facing URL scheme (supports Cloudflare Tunnel X-Forwarded-Proto)."""
    if configured_scheme in ("http", "https"):
        return configured_scheme
    if forwarded_proto:
        first = forwarded_proto.split(",", 1)[0].strip().lower()
        if first in ("http", "https"):
            return first
    return "https" if (request_scheme or "").lower() == "https" else "http"


class HostRouter:
    """Maps incoming Host headers to a PowerHub service key."""

    def __init__(self, config: HubConfig) -> None:
        self.config = config
        self._label_to_service: dict[str, str] = {}
        for service_key, labels in config.subdomains.items():
            for label in labels:
                self._label_to_service[label] = service_key
        # Longest base domain first so e.g. tools.example.com beats example.com.
        self._base_domains = tuple(sorted(config.all_base_domains(), key=len, reverse=True))

    def match_base_domain(self, hostname: str) -> tuple[str | None, str]:
        """Return (matched_base_domain, subdomain_label) or (None, '')."""
        if not hostname or is_ip_address(hostname) or hostname.endswith(".ts.net"):
            return None, ""
        for base in self._base_domains:
            if hostname == base:
                return base, ""
            suffix = "." + base
            if hostname.endswith(suffix):
                sub = hostname[: -len(suffix)]
                return base, sub
        return None, ""

    def resolve(self, host_header: str) -> str | None:
        """Resolve Host header to a service key, or None for an unknown subdomain of a known domain."""
        hostname, _ = parse_host_header(host_header)
        if not hostname:
            return None
        if is_ip_address(hostname) or hostname.endswith(".ts.net"):
            return "portal"
        base, sub = self.match_base_domain(hostname)
        if base is None:
            return "portal" if "." not in hostname else None
        if "." in sub:
            return None
        return self._label_to_service.get(sub)

    def link_base(self, request_host: str) -> tuple[str, int | None, bool]:
        """Return (target_base_domain, port_or_None, used_fallback_domain)."""
        hostname, port = parse_host_header(request_host)
        base, _ = self.match_base_domain(hostname)
        if base is not None:
            return base, port, False
        fallback = self.config.server.base_domain or "localhost"
        return fallback, port, True

    def service_url(self, service_key: str, *, scheme: str, request_host: str) -> str:
        """Build a clickable absolute URL for a service using the current request context."""
        base, port, _ = self.link_base(request_host)
        label = self.config.primary_subdomain(service_key)
        target_host = f"{label}.{base}" if label else base
        default_port = 443 if scheme == "https" else 80
        # When behind Cloudflare Tunnel (https), never leak an internal port unless explicitly non-default.
        if port is None or port == default_port:
            return f"{scheme}://{target_host}/"
        return f"{scheme}://{target_host}:{port}/"

    def valid_subdomains_for_host(self, host_header: str, *, scheme: str) -> list[dict[str, str]]:
        """List valid service links for rendering a helpful 404 page on unknown subdomains."""
        base, port, _ = self.link_base(host_header)
        default_port = 443 if scheme == "https" else 80
        suffix = "" if (port is None or port == default_port) else f":{port}"
        entries = []
        for service_key, labels in self.config.subdomains.items():
            primary = labels[0]
            host = f"{primary}.{base}" if primary else base
            entries.append({
                "service": service_key,
                "url": f"{scheme}://{host}{suffix}/",
                "aliases": ", ".join((f"{lbl}.{base}" if lbl else base) for lbl in labels),
            })
        return entries
