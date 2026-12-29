"""Markdown reports. All agent-supplied text is escaped before it reaches the document."""

from __future__ import annotations

import re

from radarflow.render import DATA_LABELS, STATE_LABELS, STATUS_LABELS


def esc(text: str) -> str:
    text = " ".join(str(text).split())
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"([\\`*_\[\]|~#])", r"\\\1", text)
    return re.sub(r"^([-+=]|\d+(?=[.)]))", lambda m: "\\" + m[0] if m[0] in "-+=" else m[0] + "\\", text)


def link(url: str, label: str | None = None) -> str:
    # URLs were already percent-encoded by safe_url; parentheses and pipes still end links or cells.
    target = url.replace("(", "%28").replace(")", "%29").replace("|", "%7C")
    return f"[{esc(label)}]({target})" if label else f"<{target}>"


def _head(result: dict, suffix: str) -> list[str]:
    topic = result["topic"]
    lines = [f"# {esc(topic['title'])} — {suffix}", "",
             f"> 数据性质：**{DATA_LABELS[result['data_kind']]}**  ",
             f"> 生成时间：{esc(result['generated_at'])}"]
    if topic["description"]:
        lines += ["", esc(topic["description"])]
    return lines + [""]


def _entry(entry: dict) -> str:
    where = " / ".join(esc(x) for x in (entry["entity_name"], entry["field_label"]) if x)
    agent = f"（{esc(entry['agent'])}）" if entry["agent"] else ""
    return "- " + (f"**{where}**：" if where else "") + esc(entry["message"]) + agent


def render_entity(result: dict) -> str:
    s, fields = result["summary"], result["fields"]
    out = _head(result, "差异报告")
    out += [f"共 {s['entities']} 个实体、{s['cells']} 个字段：已核验 {s['verified']}，"
            f"待核对 {s['pending']}，取值冲突 {s['conflicts']}。", ""]

    out += ["## 核验结果", "",
            "| 实体 | 优先级 | 状态 | " + " | ".join(esc(f["label"]) for f in fields) + " |",
            "|" + "---|" * (3 + len(fields))]
    for entity in result["entities"]:
        cells = [link(c["value"]) if f["type"] == "url" and c["status"] == "verified" else esc(c["value"])
                 for f in fields for c in [entity["fields"][f["key"]]]]
        out.append(f"| {esc(entity['name'])} | {esc(entity['priority'])} | "
                   f"{STATUS_LABELS[entity['status']]} | " + " | ".join(cells) + " |")

    out += ["", "## 待核对清单", ""]
    pending = []
    for entity in result["entities"]:
        for f in fields:
            cell = entity["fields"][f["key"]]
            if cell["status"] == "verified":
                continue
            pending.append(f"- **{esc(entity['name'])} / {esc(f['label'])}**：{'；'.join(cell['reasons'])}")
            for c in cell["candidates"]:
                refs = "、".join(link(src["url"]) for src in c["sources"]) or "无可靠来源"
                pending.append(f"  - 候选（未核验）「{esc(c['value'])}」，{STATE_LABELS[c['state']]}，"
                               f"提交者 {esc('、'.join(c['agents']))}，来源：{refs}")
    out += pending or ["无。"]

    differences = ("conflict", "variation")
    conflicts = [e for e in result["log"] if e["kind"] in differences]
    others = [e for e in result["log"] if e["kind"] not in differences]
    out += ["", "## 冲突与差异记录", ""] + ([_entry(e) for e in conflicts] or ["无。"])
    out += ["", "## 审核与剔除日志", ""] + ([_entry(e) for e in others] or ["无。"])

    out += ["", "## 已核验字段的来源", ""]
    sourced = []
    for entity in result["entities"]:
        for f in fields:
            cell = entity["fields"][f["key"]]
            if cell["status"] == "verified":
                refs = "、".join(link(src["url"], src["title"] or None) for src in cell["sources"])
                sourced.append(f"- **{esc(entity['name'])} / {esc(f['label'])}**：{refs}")
    return "\n".join(out + (sourced or ["无。"])) + "\n"


def render_radar(result: dict) -> str:
    s = result["summary"]
    out = _head(result, "资讯雷达")
    out += [f"候选 {s['candidates']} 条，入选 {s['cards']} 条，过滤 {s['dropped']} 条。", ""]
    for card in result["cards"]:
        title, summary, url = card["lines"]
        # Two trailing spaces are Markdown hard breaks: each card renders as exactly three lines.
        out += [f"**{esc(title)}**  ", f"{esc(summary)}  ", link(url), ""]
    if not result["cards"]:
        out += ["本期没有符合条件的新条目。", ""]
    if s["redactions"]:
        out += [f"> 输入中有 {s['redactions']} 处疑似凭据已脱敏。", ""]
    out += ["## 过滤日志", ""]
    out += [f"- {d['reason']}：{esc(d['title'])}" + (f"（{esc(d['detail'])}）" if d["detail"] else "")
            for d in result["dropped"]] or ["无。"]
    if result["ignored_audits"]:
        out += ["", "## 被忽略的审核记录", ""] + [f"- {esc(m)}" for m in result["ignored_audits"]]
    return "\n".join(out) + "\n"
