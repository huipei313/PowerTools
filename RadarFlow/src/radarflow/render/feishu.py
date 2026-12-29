"""Feishu payload previews. This module only builds JSON; RadarFlow contains no sending code."""

from __future__ import annotations

import json

from radarflow import PENDING
from radarflow.render import DATA_LABELS, STATUS_LABELS

CARD_MAX_BYTES = 20_000
BITABLE_BATCH = 500
_NOTICE = "dry-run 预览：未发送。确认后只取 payload 部分，由你自行发送；请勿把 Webhook 或 Token 写入本文件。"


def bitable_keys(topic) -> dict[str, str]:
    """Internal column key -> default column name. Built-in keys start with "_"."""
    if topic.mode == "entity_audit":
        return {"_name": "名称", "_priority": "优先级", "_status": "核验状态",
                **{f.key: f.label for f in topic.fields},
                "_pending": "待核对字段", "_sources": "来源链接", "_data_kind": "数据性质"}
    return {"_tag": "标签", "_title": "标题", "_summary": "核心要点", "_url": "原文链接",
            "_source": "关注源", "_published_at": "发布日期", "_data_kind": "数据性质"}


def _plain(text: str) -> dict:
    # plain_text only: lark_md would let scraped text inject <at id=all> mentions or links.
    return {"tag": "plain_text", "content": text}


def _entity_blocks(result: dict) -> list[list[dict]]:
    blocks = []
    for entity in result["entities"]:
        lines = [f"{entity['name']}（{entity['priority']}）· {STATUS_LABELS[entity['status']]}"]
        for f in result["fields"]:
            cell = entity["fields"][f["key"]]
            reason = f"（{'；'.join(cell['reasons'])}）" if cell["reasons"] else ""
            lines.append(f"{f['label']}：{cell['value']}{reason}")
        blocks.append([{"tag": "div", "text": _plain("\n".join(lines))}, {"tag": "hr"}])
    return blocks


def _radar_blocks(result: dict) -> list[list[dict]]:
    return [[
        {"tag": "div", "text": _plain("\n".join(card["lines"]))},
        {"tag": "action", "actions": [
            {"tag": "button", "text": _plain("查看原文"), "type": "default", "url": card["url"]}]},
        {"tag": "hr"},
    ] for card in result["cards"]]


def _size(payload: dict) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def card(result: dict) -> dict:
    is_entity = result["mode"] == "entity_audit"
    blocks = _entity_blocks(result) if is_entity else _radar_blocks(result)
    s = result["summary"]
    # Chat lists show only the title, so demo data must be recognisable there too.
    title = ("【MOCK】" if result["data_kind"] == "mock" else "") + result["topic"]["title"]
    intro = (f"已核验 {s['verified']} / {s['cells']} 个字段，{PENDING} {s['pending']}" if is_entity
             else f"候选 {s['candidates']} 条，入选 {s['cards']} 条")

    def build(count: int) -> dict:
        elements = [{"tag": "div", "text": _plain(intro)}, {"tag": "hr"}]
        elements += [element for block in blocks[:count] for element in block]
        if count < len(blocks):
            elements.append({"tag": "div", "text": _plain(f"因卡片大小限制，另有 {len(blocks) - count} 条未显示")})
        elements.append({"tag": "note", "elements": [
            _plain(f"{DATA_LABELS[result['data_kind']]} · {result['generated_at']}")]})
        return {"msg_type": "interactive", "card": {
            "config": {"wide_screen_mode": True},
            "header": {"title": _plain(title),
                       "template": "grey" if result["data_kind"] == "mock" else "blue"},
            "elements": elements}}

    count = len(blocks)
    while count and _size(build(count)) > CARD_MAX_BYTES:
        count -= 1
    return {"dry_run": True, "notice": _NOTICE, "payload": build(count)}


def bitable(result: dict, topic) -> dict:
    columns = {k: topic.bitable_columns.get(k, v) for k, v in bitable_keys(topic).items()}
    rows = []
    if result["mode"] == "entity_audit":
        for entity in result["entities"]:
            cells = entity["fields"]
            urls = dict.fromkeys(s["url"] for c in cells.values() for s in c["sources"])
            rows.append({
                "_name": entity["name"], "_priority": entity["priority"],
                "_status": STATUS_LABELS[entity["status"]],
                **{k: c["value"] for k, c in cells.items()},
                "_pending": "、".join(f["label"] for f in result["fields"]
                                     if cells[f["key"]]["status"] == "pending"),
                "_sources": "\n".join(urls)})
    else:
        rows = [{f"_{k}": card[k] for k in ("tag", "title", "summary", "url", "source", "published_at")}
                for card in result["cards"]]
    records = [{"fields": {columns[k]: v for k, v in
                           {**row, "_data_kind": DATA_LABELS[result["data_kind"]]}.items()}} for row in rows]
    return {"dry_run": True, "notice": _NOTICE + " 所有列均按“文本”类型生成。",
            "payloads": [{"records": records[i:i + BITABLE_BATCH]}
                         for i in range(0, len(records), BITABLE_BATCH)]}
