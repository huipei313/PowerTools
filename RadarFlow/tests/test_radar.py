import json
from datetime import timedelta

import pytest
from conftest import TODAY, document, dropped, item, run_radar

from radarflow import PENDING, RadarError
from radarflow.config import parse_topic
from radarflow.radar import History, build, matches_keyword, similar_titles
from radarflow.render import markdown
from radarflow.urls import canonical_key, safe_url


def test_card_is_exactly_three_lines(radar_config):
    card = run_radar(radar_config, [item("示例\n发布", summary="第一行\n第二行")])["cards"][0]
    assert card["lines"] == ["【发布】示例 发布", "第一行 第二行", "https://s1.example/a"]


@pytest.mark.parametrize("change,code", [
    (dict(source="ghost"), "unknown_source"), (dict(source=["s1"]), "unknown_source"),
    (dict(url=""), "bad_url"), (dict(url="javascript:alert(1)"), "bad_url"),
    (dict(title="无关内容"), "no_keyword"), (dict(title=""), "bad_record"),
    (dict(published_at="2025-12-01"), "too_old"), (dict(published_at="2026-02-01"), "future_date")])
def test_basic_filters(radar_config, change, code):
    assert dropped(run_radar(radar_config, [item(**change)])) == [code]


@pytest.mark.parametrize("exclude,url", [
    ({"keywords": ["示例"]}, "https://s1.example/a"), ({"domains": ["s1.example"]}, "https://news.s1.example/a"),
    ({"title_regex": ["^示例"]}, "https://s1.example/a")])
def test_exclusion_rules(radar_config, exclude, url):
    radar_config["exclude"] = exclude
    assert dropped(run_radar(radar_config, [item(url=url)])) == ["excluded"]


def test_source_domains(radar_config):
    radar_config["sources"][0]["domains"] = ["s1.example"]
    assert dropped(run_radar(radar_config, [item(url="https://evils1.example/a")])) == ["off_domain"]


def test_batch_dedup_by_url_and_title(radar_config):
    result = run_radar(radar_config, [
        item("示例框架正式发布", "https://s1.example/a?utm_source=x#top"),
        item("完全不同的发布标题", "http://www.s1.example/a/"),
        item("示例框架正式发布！", "https://s2.example/b", "s2")])
    assert len(result["cards"]) == 1 and dropped(result) == ["duplicate", "duplicate"]


def test_version_numbers_are_not_duplicates(radar_config):
    items = [item("示例工具 1.2 发布", "https://s1.example/a"), item("示例工具 1.3 发布", "https://s1.example/b")]
    assert len(run_radar(radar_config, items)["cards"]) == 2
    assert not similar_titles("v1.2 released", "v1.3 released", 0.5)


def test_limits_and_ranking(radar_config):
    radar_config["keywords"].append({"tag": "安全", "any": ["漏洞"], "weight": 9})
    radar_config["limits"] = {"max_items": 2, "max_per_source": 1}
    items = [item("甲产品发布", "https://s1.example/1"), item("乙系统漏洞", "https://s1.example/2"),
             item("丙服务发布", "https://s2.example/3", "s2"), item("丁平台发布", "https://s2.example/4", "s2")]
    result = run_radar(radar_config, items)
    assert [c["tag"] for c in result["cards"]] == ["安全", "发布"]
    assert dropped(result) == ["over_limit", "over_limit"]


def test_history_roundtrip_window_and_dry_run(radar_config, tmp_path):
    path = tmp_path / "h.json"
    history = History("t", path)
    first = run_radar(radar_config, [item()], history=history)
    assert not path.exists()
    history.commit(first["cards"], TODAY, 30, "mock")
    assert dropped(run_radar(radar_config, [item()], history=History("t", path))) == ["seen_before"]
    renamed = item(url="https://s2.example/z", source="s2")
    assert dropped(run_radar(radar_config, [renamed], history=History("t", path))) == ["seen_before"]

    History("t", path).commit([], TODAY + timedelta(days=31), 30, "mock")
    assert json.loads(path.read_text(encoding="utf-8"))["entries"] == []


@pytest.mark.parametrize("content", [
    "{", "[]", '{"topic":"other","entries":[]}', '{"topic":"t","entries":[{"key":"k","title":"x","date":"?"}]}'])
def test_damaged_history_is_an_error(tmp_path, content):
    path = tmp_path / "h.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(RadarError):
        History("t", path)
    assert path.read_text(encoding="utf-8") == content


def test_unknown_facts_become_pending(radar_config):
    card = run_radar(radar_config, [item(published_at="昨天", summary="")])["cards"][0]
    assert card["lines"][1] == f"{PENDING}（发布日期{PENDING}）" and len(card["lines"]) == 3


def test_audit_verdicts(radar_config):
    def with_verdict(name):
        return run_radar(radar_config, [item()], [{"url": "https://s1.example/a", "verdict": name}])
    assert dropped(with_verdict("rejected")) == ["audit_rejected"]
    assert with_verdict("uncertain")["cards"][0]["summary"] == PENDING
    radar_config["verification"] = {"require_audit": True}
    assert run_radar(radar_config, [item()])["cards"][0]["summary"] == PENDING
    assert with_verdict("confirmed")["cards"][0]["summary"] == "要点"


def test_placeholder_links_are_not_real_sources(radar_config):
    assert dropped(run_radar(radar_config, [item()], data_kind="web")) == ["bad_url"]


@pytest.mark.parametrize("text,keyword,hit", [
    ("New AI tool", "ai", True), ("maintain", "AI", False), ("ＡＩ工具", "AI", True), ("新版发布了", "发布", True),
    ("C++ 指南", "C++", True), ("发布AI模型", "AI", True),
    ("STM32H7 新品", "STM32", True), ("GPT5 发布", "GPT", True), ("15G 流量", "5G", False), ("GPT45", "GPT4", False)])
def test_keyword_matching(text, keyword, hit):
    assert matches_keyword(text, keyword) is hit


def test_canonical_key():
    assert canonical_key("https://www.A.com/x/?b=2&a=1&utm_medium=m#s") == canonical_key("http://a.com/x?a=1&b=2")
    assert canonical_key("https://a.com/#/one") != canonical_key("https://a.com/#/two")
    assert canonical_key("https://a.com/x?id=1") != canonical_key("https://a.com/x?id=2")


def test_safe_url_quotes_markup():
    assert safe_url('https://a.com/"><b>') == "https://a.com/%22%3E%3Cb%3E"


def test_collector_cannot_audit_its_own_item(radar_config):
    radar_config["verification"] = {"require_audit": True}
    topic = parse_topic(radar_config)
    docs = [document(topic, "radar", "same", [item()]),
            document(topic, "audit", "same", [{"url": "https://s1.example/a", "verdict": "confirmed"}])]
    result = build(topic, docs, "now", TODAY, History("t", None))
    assert result["cards"][0]["summary"] == PENDING and "自己提交" in result["ignored_audits"][0]


def test_ignored_audits_are_reported(radar_config):
    url = "https://s1.example/a"
    result = run_radar(radar_config, [item()], [
        {"url": url, "verdict": "reject"}, {"url": url + "-typo", "verdict": "rejected"}, {"verdict": "rejected"}, 7])
    assert len(result["ignored_audits"]) == 4 and len(result["cards"]) == 1
    text = markdown.render_radar(result)
    assert "被忽略的审核记录" in text and "verdict 无效" in text and "不在采集结果中" in text


@pytest.mark.parametrize("value,code", [
    ("2025年6月1日", "too_old"), ("2025/06/01", "too_old"), ("2026年1月9日", None), ("2026-01", None)])
def test_common_date_formats(radar_config, value, code):
    result = run_radar(radar_config, [item(published_at=value)])
    assert dropped(result) == ([code] if code else [])
    if code is None:
        assert result["cards"][0]["published_at"] == ("2026-01-09" if "9" in value else PENDING)


def test_chinese_ordinals_are_not_duplicates():
    assert not similar_titles("示例开源大会线上分享活动第一期报名", "示例开源大会线上分享活动第二期报名", 0.5)
    assert similar_titles("示例工具 ２.0 发布", "示例工具 2.0 发布！", 0.9)


def test_mock_history_never_hides_real_items(radar_config, tmp_path):
    path = tmp_path / "h.json"
    History("t", path).commit(run_radar(radar_config, [item()])["cards"], TODAY, 30, "mock")
    real = run_radar(radar_config, [item(url="https://real-site.com/a")], history=History("t", path), data_kind="web")
    assert len(real["cards"]) == 1


def test_duplicate_with_a_summary_wins(radar_config):
    result = run_radar(radar_config, [
        item("示例框架正式发布", summary=""),
        item("示例框架正式发布！", "https://s2.example/b", "s2", published_at="2026-01-08", summary="有内容的要点")])
    assert [c["summary"] for c in result["cards"]] == ["有内容的要点"] and dropped(result) == ["duplicate"]


def test_split_audit_is_dropped_with_both_reasons(radar_config):
    topic, url = parse_topic(radar_config), "https://s1.example/a"
    docs = [document(topic, "radar", "c", [item()]),
            document(topic, "audit", "x1", [{"url": url, "verdict": "confirmed", "reason": "属实"}]),
            document(topic, "audit", "x2", [{"url": url, "verdict": "rejected", "reason": "过期"}])]
    entry = build(topic, docs, "now", TODAY, History("t", None))["dropped"][0]
    assert (entry["code"], entry["detail"]) == ("audit_split", "x1 确认：属实；x2 否决：过期")


@pytest.mark.parametrize("value,code", [
    ("Sun, 01 Jun 2025 08:00:00 GMT", "too_old"), ("Fri, 09 Jan 2026 08:00:00 +0800", None)])
def test_rss_dates(radar_config, value, code):
    result = run_radar(radar_config, [item(published_at=value)])
    assert dropped(result) == ([code] if code else [])
    assert code or result["cards"][0]["published_at"] == "2026-01-09"


def test_story_cut_by_source_limit_survives_through_another_source(radar_config):
    radar_config["limits"] = {"max_per_source": 1}
    radar_config["keywords"].append({"tag": "重", "any": ["重磅"], "weight": 9})
    result = run_radar(radar_config, [
        item("重磅消息发布", "https://s1.example/1"), item("示例框架正式发布", "https://s1.example/2"),
        item("示例框架正式发布！", "https://s2.example/3", "s2", published_at="2026-01-08")])
    assert [c["source"] for c in result["cards"]] == ["来源一", "来源二"] and dropped(result) == ["over_limit"]
