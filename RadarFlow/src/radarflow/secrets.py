"""Credential detection and redaction."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[已脱敏]"

_CREDENTIAL_NAMES = (
    r"(?i:(?:app|api|client|webhook|signing)[_-]?secret|api[_-]?key|secret[_-]?(?:access[_-]?)?key|"
    r"(?:access|refresh|private|auth|bot|client|session)[_-]?token)"
)
# These also occur in ordinary prose, so placeholders are skipped and "name: value" needs a digit.
_PASSWORD_NAMES = r"(?i:password|passwd|passphrase|pwd|secret|密码|口令|密钥)"
# Must stay outside (?i): U+212A folds to "k", so the excluded range would swallow that letter.
_VALUE = r"[^\s\"',;&#\[\u0080-\uffff]"

_PATTERNS = [
    re.compile(p)
    for p in (
        r"(?i)https?://[\w.-]*(?:feishu\.cn|larksuite\.com|larkoffice\.com)/open-apis/bot/[^\s\"'<>]+",
        r"(?i)https?://hooks\.slack\.com/[^\s\"'<>]+",
        r"(?i)https?://(?:oapi\.dingtalk\.com/robot|qyapi\.weixin\.qq\.com/cgi-bin/webhook)/[^\s\"'<>]+",
        r"(?i)https?://[\w.-]*(?:feishu\.cn|larksuite\.com|larkoffice\.com)/flow/api/trigger-webhook/[^\s\"'<>]+",
        r"(?i)https?://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/[^\s\"'<>]+",
        r"(?i)(?<=://)[^/\s:@\"'<>]+:[^/\s@\"'<>]+@",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
        # Hyphens only after a known key prefix, so slugs such as "sk-hynix-2026-q4-report" pass.
        r"\bsk-(?:(?:proj|svcacct|admin|ant|or)-[A-Za-z0-9_-]{20,}|[A-Za-z0-9]{20,})",
        r"\bgh[pousr]_[A-Za-z0-9]{20,}",
        r"\bgithub_pat_[A-Za-z0-9_]{20,}",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"\bAIza[A-Za-z0-9_-]{35}",
        r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}",
        r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
        r"\bt-(?=[A-Za-z]*\d)[A-Za-z0-9]{24,}",
        r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}",
        r"(?i)\bbearer\s+(?=[A-Za-z._~+/=-]*\d)[A-Za-z0-9._~+/=-]{16,}",
        r"(?<![A-Za-z0-9])" + _CREDENTIAL_NAMES + r"[\"']?\s*[:=：]\s*[\"']?" + _VALUE + "{8,}",
        r"(?<![A-Za-z0-9])" + _PASSWORD_NAMES + r"\s*(?:=|[:：](?=\s*[\"']?" + _VALUE + r"*\d))\s*[\"']?"
        r"(?!(?i:your|placeholder|example|xxx)|[*<{$])" + _VALUE + "{6,}",
        r"(?i)(?<=[?&])(?:token|secret|password|sign|signature)=[^&#\s\"'<>\[]+",
    )
]


# Control characters, lone surrogates, zero-width and bidi marks: they crash UTF-8 output,
# split credentials so patterns miss them, or visually reorder text.
_UNSAFE = re.compile(
    "[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u00ad\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff\ud800-\udfff]")


def redact(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def contains_secret(text: str) -> bool:
    return any(p.search(text) for p in _PATTERNS)


def redact_tree(value: Any) -> tuple[Any, int]:
    """Strip unsafe characters and redact every string; returns the copy and the redaction count."""
    if isinstance(value, str):
        value = _UNSAFE.sub("", value)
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
