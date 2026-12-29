import base64
import hashlib
import json
import re
from html.parser import HTMLParser

import pytest
from conftest import claim, item, merge, run_radar, verdict

from radarflow.config import parse_topic
from radarflow.render import feishu, html, markdown

XSS = "</script><img src=x onerror=alert(1)><!-- {{CSS}} \u2028 & \"'"


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags, self.attrs, self.blocks, self._open = [], [], [], None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += [(tag, k, v) for k, v in attrs]
        if tag in ("script", "style", "title"):
            self._open = tag
            self.blocks.append([tag, ""])

    def handle_endtag(self, tag):
        self._open = None

    def handle_data(self, data):
        if self._open:
            self.blocks[-1][1] += data


@pytest.fixture
def hostile_entity(entity_config):
    entity_config["topic"]["title"] = XSS
    entity_config["entities"][0].update(name=XSS, tags=[XSS], note=XSS)
    entity_config["fields"][1]["label"] = XSS
    return merge(entity_config, {"c1": [claim(XSS, note=XSS) | {"sources": [
        {"url": "https://a.example/<script>", "title": XSS, "quote": XSS}]}]}, [verdict(XSS, "confirmed", reason=XSS)])


@pytest.fixture
def hostile_radar(radar_config):
    return run_radar(radar_config, [item("发布 " + XSS, 'https://s1.example/"onclick=x', summary=XSS)])


@pytest.mark.parametrize("name", ["hostile_entity", "hostile_radar"])
def test_html_neutralises_markup(request, name):
    result = request.getfixturevalue(name)
    text = html.render(result)
    page = Page(text)
    assert page.tags.count("script") == 2 and "img" not in page.tags
    assert not any(k.startswith("on") for _, k, _ in page.attrs)
    data = next(body for tag, body in page.blocks if tag == "script")
    assert "<" not in data and "\u2028" not in data
    assert json.loads(data)["result"] == result


def test_html_is_offline_and_csp_hashes_match(hostile_entity):
    text = html.render(hostile_entity)
    page = Page(text)
    assert not [a for a in page.attrs if a[1] in ("src", "href", "srcset", "style")]
    csp = next(v for t, k, v in page.attrs if k == "content" and "default-src" in v)
    assert csp.startswith("default-src 'none'") and "unsafe" not in csp
    style = next(b for t, b in page.blocks if t == "style")
    script = [b for t, b in page.blocks if t == "script"][1]
    for body in (style, script):
        assert base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() in csp
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|fetch\(|XMLHttp|@import|url\(",
                         script + style)
    assert "localStorage" in script


@pytest.mark.parametrize("name,render", [
    ("hostile_entity", markdown.render_entity), ("hostile_radar", markdown.render_radar)])
def test_markdown_escapes_markup(request, name, render):
    text = render(request.getfixturevalue(name))
    assert "<img" not in text and "</script" not in text and "<!--" not in text


def test_markdown_table_and_links_cannot_be_broken(entity_config):
    result = merge(entity_config, {"c1": [claim("a|b [x](http://evil.example)", "https://a.example/x_(1)")]},
                   [verdict("a|b [x](http://evil.example)", "confirmed")])
    text = markdown.render_entity(result)
    assert r"a\|b \[x\](http" in text and "https://a.example/x_%281%29" in text


def test_markdown_card_has_three_lines(radar_config):
    text = markdown.render_radar(run_radar(radar_config, [item()]))
    assert "**【发布】示例发布**  \n要点  \n<https://s1.example/a>\n\n" in text


@pytest.mark.parametrize("render", [
    markdown.render_entity, html.render, lambda r: json.dumps(feishu.card(r), ensure_ascii=False)])
def test_mock_label_everywhere(hostile_entity, render):
    assert "MOCK" in render(hostile_entity)


def test_feishu_card_uses_plain_text_only(radar_config):
    preview = feishu.card(run_radar(radar_config, [item("发布 <at id=all></at>")]))
    text = json.dumps(preview, ensure_ascii=False)
    assert preview["dry_run"] is True and preview["payload"]["msg_type"] == "interactive"
    assert "lark_md" not in text and "markdown" not in text
    button = preview["payload"]["card"]["elements"][3]["actions"][0]
    assert button["url"] == "https://s1.example/a"


def test_feishu_card_size_limit_is_announced(radar_config):
    radar_config["limits"] = {"max_items": 100, "summary_max_chars": 500}
    items = [item(f"第 {i} 号发布", f"https://s1.example/{i}", summary="长" * 500) for i in range(60)]
    preview = feishu.card(run_radar(radar_config, items))
    text = json.dumps(preview["payload"], ensure_ascii=False)
    assert len(text.encode()) <= feishu.CARD_MAX_BYTES and "条未显示" in text


def test_bitable_columns_and_batches(entity_config, monkeypatch):
    entity_config["output"] = {"bitable_columns": {"_name": "对象"}}
    entity_config["entities"].append({"id": "e2", "name": "实体二"})
    monkeypatch.setattr(feishu, "BITABLE_BATCH", 1)
    result = merge(entity_config, {"c1": [claim("两人", "https://a.example/")]}, [verdict("两人", "confirmed")])
    preview = feishu.bitable(result, parse_topic(entity_config))
    assert preview["dry_run"] is True and len(preview["payloads"]) == 2
    fields = preview["payloads"][0]["records"][0]["fields"]
    assert fields["对象"] == "实体一" and fields["门槛"] == "两人" and fields["官网"] == "待核对"
    assert all(isinstance(v, str) for v in fields.values())


def test_markdown_summary_cannot_turn_the_title_into_a_heading(radar_config):
    assert "\n\\===  \n" in markdown.render_radar(run_radar(radar_config, [item(summary="===")]))


def test_feishu_card_title_marks_mock_data_only(radar_config):
    def title(kind, url):
        preview = feishu.card(run_radar(radar_config, [item(url=url)], data_kind=kind))
        return preview["payload"]["card"]["header"]["title"]["content"]
    assert title("mock", "https://s1.example/a") == "【MOCK】测试雷达"
    assert title("web", "https://real-site.com/a") == "测试雷达"


def test_feishu_card_explains_pending_fields(entity_config):
    preview = feishu.card(merge(entity_config, {"c1": [claim("两人", "https://a.example/")]}))
    assert "门槛：待核对（尚未经过交叉审核）" in json.dumps(preview, ensure_ascii=False)
