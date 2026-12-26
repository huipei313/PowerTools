"""Credential detection and redaction."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[已脱敏]"

_CREDENTIAL_NAMES = (
    r"(?:app_secret|client_secret|api_?key|access_token|tenant_access_token|"
    r"refresh_token|webhook_secret|private_token|auth_token)"
)

_PATTERNS = [
    re.compile(p)
    for p in (
        r"(?i)https?://[\w.-]*(?:feishu\.cn|larksuite\.com|larkoffice\.com)/open-apis/bot/[^\s\"'<>]+",
        r"(?i)https?://hooks\.slack\.com/[^\s\"'<>]+",
        r"(?i)https?://(?:oapi\.dingtalk\.com/robot|qyapi\.weixin\.qq\.com/cgi-bin/webhook)/[^\s\"'<>]+",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
        # The digit lookahead keeps ordinary slugs such as "sk-learn-tutorial" out.
        r"\bsk-(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{20,}",
        r"\bgh[pousr]_[A-Za-z0-9]{20,}",
        r"\bgithub_pat_[A-Za-z0-9_]{20,}",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
        r"\bt-(?=[A-Za-z]*\d)[A-Za-z0-9]{24,}",
        r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}",
        r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}",
        r"(?i)\b" + _CREDENTIAL_NAMES + r"[\"']?\s*[:=]\s*[\"']?[^\s\"',;&#\[]{8,}",
        r"(?i)(?<=[?&])(?:token|secret|password|sign|signature)=[^&#\s\"'<>\[]+",
    )
]


def redact(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def contains_secret(text: str) -> bool:
    return any(p.search(text) for p in _PATTERNS)


def redact_tree(value: Any) -> tuple[Any, int]:
    """Redact every string in a JSON-like tree; returns the copy and the hit count."""
    if isinstance(value, str):
        clean = redact(value)
        return clean, int(clean != value)
    if isinstance(value, list):
        pairs = [redact_tree(v) for v in value]
        return [p[0] for p in pairs], sum(p[1] for p in pairs)
    if isinstance(value, dict):
        out, hits = {}, 0
        for key, item in value.items():
            clean_key, key_hits = redact_tree(key)
            out[clean_key], item_hits = redact_tree(item)
            hits += key_hits + item_hits
        return out, hits
    return value, 0
