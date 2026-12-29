"""URL safety checks and canonicalisation. Purely structural: nothing is fetched."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from radarflow.secrets import REDACTED, contains_secret

_RESERVED_TLDS = {"example", "invalid", "test", "localhost", "local", "internal"}
_RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
_TRACKING = re.compile(r"(?i)^(utm_.+|spm|from|fbclid|gclid|share_token|ref|ref_src|mc_cid|mc_eid)$")


class UrlError(ValueError):
    pass


def domain_name(raw: str) -> str:
    """Lower-case ASCII form of a public domain name; raises UrlError for IP addresses and bad names."""
    try:
        host = raw.rstrip(".").lower().encode("idna").decode("ascii")
    except UnicodeError:
        raise UrlError("URL 域名无效") from None
    if not re.fullmatch(r"(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", host):
        raise UrlError("URL 域名无效")
    return host


def host_matches(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".").removeprefix("www.")


def is_reserved_host(host: str) -> bool:
    return host.rsplit(".", 1)[-1] in _RESERVED_TLDS or host_matches(host, _RESERVED_DOMAINS)


def safe_url(raw: object, *, allow_reserved: bool = False) -> str:
    """Return a normalised, safely quoted http(s) URL or raise UrlError."""
    if not isinstance(raw, str) or not raw.strip():
        raise UrlError("缺少 URL")
    raw = raw.strip()
    if REDACTED in raw or contains_secret(raw):
        raise UrlError("URL 含疑似凭据")
    if re.search(r"[\s\x00-\x1f\x7f\\]", raw):
        raise UrlError("URL 含非法字符")
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError:
        raise UrlError("URL 格式无效") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise UrlError("仅接受 http/https URL")
    if parts.username is not None or parts.password is not None:
        raise UrlError("URL 不得包含用户名或密码")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UrlError("IP 地址不作为公开来源")
    host = domain_name(host)
    if is_reserved_host(host) and not allow_reserved:
        raise UrlError("保留/示例域名不能作为真实来源")
    keep = "/:@!$&'()*+,;=%~-._"
    return urlunsplit((
        parts.scheme.lower(),
        host if port is None else f"{host}:{port}",
        quote(parts.path, safe=keep),
        quote(parts.query, safe=keep + "?[]"),
        quote(parts.fragment, safe=keep + "?"),
    ))


def canonical_key(url: str) -> str:
    """Identity key for deduplication; ignores scheme, www, tracking parameters and anchors."""
    parts = urlsplit(url)
    host = host_of(url) + (f":{parts.port}" if parts.port not in (None, 80, 443) else "")
    query = urlencode(sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)
    ))
    # Fragments starting with "/" or "!" are client-side routes, i.e. different pages.
    fragment = "#" + parts.fragment if parts.fragment[:1] in ("/", "!") else ""
    return host + parts.path.rstrip("/") + ("?" + query if query else "") + fragment
