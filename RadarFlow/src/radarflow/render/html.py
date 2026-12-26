"""Single-file offline dashboard."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from importlib.resources import files

from radarflow.render import DATA_LABELS, STATE_LABELS, STATUS_LABELS


def _asset(name: str) -> str:
    return (files("radarflow") / "templates" / name).read_text(encoding="utf-8")


def _hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


def embed_json(data: object) -> str:
    """JSON that cannot terminate or alter the surrounding <script> element."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    for char in "<>&\u2028\u2029":
        text = text.replace(char, f"\\u{ord(char):04x}")
    return text


def render(result: dict) -> str:
    css, js = _asset("dashboard.css"), _asset("dashboard.js")
    labels = {"data": DATA_LABELS[result["data_kind"]], "status": STATUS_LABELS, "state": STATE_LABELS}
    values = {
        "TITLE": html.escape(result["topic"]["title"]),
        "CSP": f"default-src 'none'; script-src {_hash(js)}; style-src {_hash(css)}; "
               "base-uri 'none'; form-action 'none'",
        "CSS": css,
        "JS": js,
        "DATA": embed_json({"result": result, "labels": labels}),
    }
    # A single pass, so placeholder-like text inside the data is never expanded.
    return re.sub(r"\{\{(TITLE|CSP|CSS|JS|DATA)\}\}", lambda m: values[m[1]], _asset("dashboard.html"))
