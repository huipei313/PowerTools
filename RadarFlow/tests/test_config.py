import pytest
from conftest import ROOT, template

from radarflow import RadarError
from radarflow.config import load_topic, parse_topic

SECRET_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/" + "0" * 8 + "-fake"


def errors(config) -> str:
    with pytest.raises(RadarError) as info:
        parse_topic(config)
    return str(info.value)


@pytest.mark.parametrize("name,mode", [
    ("template_entity_audit.yaml", "entity_audit"), ("template_daily_radar.yaml", "daily_radar")])
def test_templates_are_valid(name, mode):
    assert load_topic(ROOT / "topics" / name).mode == mode


def test_unknown_mode():
    assert "mode" in errors({**template("template_daily_radar.yaml"), "mode": "other"})


@pytest.mark.parametrize("data", [None, [], "text", {}])
def test_garbage_root(data):
    assert errors(data)


def test_all_errors_reported_together(entity_config):
    entity_config["fields"][0]["type"] = "picture"
    entity_config["entities"][0]["id"] = "../escape"
    entity_config["typo"] = 1
    message = errors(entity_config)
    assert "fields[0].type" in message and "entities[0].id" in message and "typo: 未知配置项" in message


def test_duplicate_ids(entity_config, radar_config):
    entity_config["entities"] *= 2
    radar_config["sources"].append(dict(radar_config["sources"][0]))
    assert "重复" in errors(entity_config) and "重复" in errors(radar_config)


@pytest.mark.parametrize("section,key,value", [
    ("limits", "max_items", 0), ("limits", "max_items", True), ("dedup", "title_similarity", 2),
    ("exclude", "title_regex", ["("]), ("exclude", "domains", ["https://a.com/x"]), ("exclude", "keywords", "招聘")])
def test_radar_bad_values(radar_config, section, key, value):
    radar_config[section] = {key: value}
    assert f"{section}.{key}" in errors(radar_config)


def test_unquoted_yaml_scalars_are_explained(radar_config):
    radar_config["keywords"][0]["any"] = [True]
    assert "引号" in errors(radar_config)


def test_tolerance_needs_number(entity_config):
    entity_config["fields"][1]["tolerance_pct"] = 3
    assert "tolerance_pct" in errors(entity_config)


def test_bitable_columns(entity_config):
    entity_config["output"] = {"bitable_columns": {"nope": "列"}}
    assert "nope" in errors(entity_config)
    entity_config["output"] = {"bitable_columns": {"rule": "官网"}}
    assert "重复" in errors(entity_config)


def test_secret_in_topic_is_rejected_without_echo(radar_config):
    radar_config["topic"]["description"] = SECRET_URL
    message = errors(radar_config)
    assert "凭据" in message and "feishu.cn" not in message


def test_yaml_errors_do_not_quote_the_line(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(f"a: 1\nb: [ {SECRET_URL}\n", encoding="utf-8")
    with pytest.raises(RadarError) as info:
        load_topic(path)
    assert "YAML 语法错误" in str(info.value) and "feishu.cn" not in str(info.value)


def test_duplicate_yaml_key(tmp_path):
    path = tmp_path / "dup.yaml"
    path.write_text("mode: daily_radar\nmode: entity_audit\n", encoding="utf-8")
    with pytest.raises(RadarError, match="第 2 行"):
        load_topic(path)


def test_recursive_yaml_is_a_clean_error(tmp_path):
    path = tmp_path / "loop.yaml"
    path.write_text("mode: &a [*a]\n", encoding="utf-8")
    with pytest.raises(RadarError, match="循环引用"):
        load_topic(path)


@pytest.mark.parametrize("domain", ["127.0.0.1", "10.0.0.1", "a.com-", "localhost"])
def test_unusable_domains_are_rejected_early(entity_config, radar_config, domain):
    entity_config["verification"] = {"allowed_domains": [domain]}
    assert "allowed_domains" in errors(entity_config)
    radar_config["sources"][0]["domains"] = [domain]
    assert "sources[0].domains" in errors(radar_config)


def test_chinese_domain_matches_its_url_form(entity_config):
    entity_config["verification"] = {"allowed_domains": ["www.例子.中国"]}
    assert parse_topic(entity_config).verification.allowed_domains == ("xn--fsqu00a.xn--fiqs8s",)
