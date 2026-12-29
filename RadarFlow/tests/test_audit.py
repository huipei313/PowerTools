import pytest
from conftest import cell, claim, document, merge, verdict

from radarflow import PENDING, RadarError, audit
from radarflow.config import parse_topic

A, B = "https://a.example/1", "https://b.example/1"


def kinds(result):
    return [e["kind"] for e in result["log"]]


def assert_pending(result, reason, field="rule"):
    c = cell(result, field)
    assert c["status"] == "pending" and c["value"] == PENDING
    assert audit.REASONS[reason] in c["reasons"]


def test_confirmed_with_source_is_verified(entity_config):
    c = cell(merge(entity_config, {"c1": [claim("两人", A)]}, [verdict("两人", "confirmed")]))
    assert (c["status"], c["value"], c["sources"][0]["url"]) == ("verified", "两人", A)


def test_missing_source_is_pending_even_if_confirmed(entity_config):
    result = merge(entity_config, {"c1": [claim("两人")]}, [verdict("两人", "confirmed")])
    assert_pending(result, "no_source")
    assert cell(result)["candidates"][0]["value"] == "两人"


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "ftp://a.com/x", "not a url", "https://", "https://localhost/x", "http://10.0.0.1/x",
    "https://user:pw@a.com/", "https://a.com/?access_token=abcdefgh123", "https://a.com:bad/", None, 5])
def test_unreliable_sources_are_discarded(entity_config, url):
    result = merge(entity_config, {"c1": [claim("两人", url)]}, [verdict("两人", "confirmed")])
    assert_pending(result, "no_source")
    assert "bad_source" in kinds(result)


def test_reserved_domains_only_count_in_mock_data(entity_config):
    result = merge(entity_config, {"c1": [claim("两人", A)]}, [verdict("两人", "confirmed")], data_kind="web")
    assert_pending(result, "no_source")


def test_domain_policy_and_quote(entity_config):
    entity_config["verification"] = {"blocked_domains": ["a.example"]}
    audits = [verdict("两人", "confirmed")]
    assert_pending(merge(entity_config, {"c1": [claim("两人", "https://sub.a.example/")]}, audits), "no_source")
    entity_config["verification"] = {"allowed_domains": ["b.example"]}
    assert_pending(merge(entity_config, {"c1": [claim("两人", "https://notb.example/")]}, audits), "no_source")
    assert cell(merge(entity_config, {"c1": [claim("两人", B)]}, audits))["status"] == "verified"
    entity_config["verification"] = {"require_quote": True}
    assert_pending(merge(entity_config, {"c1": [claim("两人", A)]}, audits), "no_source")


@pytest.mark.parametrize("audits,reason", [
    ([], "not_audited"),
    ([verdict("两人", "rejected")], "audit_rejected"),
    ([verdict("两人", "uncertain")], "audit_uncertain"),
    ([verdict("两人", "confirmed"), verdict("两人", "rejected")], "audit_split"),
    ([verdict("两人", "maybe")], "not_audited"),
    ([verdict(None, "confirmed")], "not_audited")])
def test_audit_outcomes(entity_config, audits, reason):
    assert_pending(merge(entity_config, {"c1": [claim("两人", A)]}, audits), reason)


def test_audit_can_be_optional(entity_config):
    entity_config["verification"] = {"require_audit": False}
    assert cell(merge(entity_config, {"c1": [claim("两人", A)]}))["status"] == "verified"
    assert_pending(merge(entity_config, {"c1": [claim("两人", A)]}, [verdict("两人", "rejected")]), "audit_rejected")


def test_collector_cannot_audit_itself(entity_config):
    result = merge(entity_config, {"aud": [claim("两人", A)]}, [verdict("两人", "confirmed")])
    assert_pending(result, "not_audited")
    assert "self_audit" in kinds(result)


def test_auditor_new_value_needs_another_check(entity_config):
    result = merge(entity_config, {"c1": []}, [verdict("三人", "confirmed", sources=[{"url": A}])])
    assert_pending(result, "not_audited")
    assert "audit_new_value" in kinds(result)


def test_conflict_is_kept_in_log(entity_config):
    collected = {"c1": [claim("两人", A)], "c2": [claim("三人", B)]}
    result = merge(entity_config, collected, [verdict("两人", "confirmed")])
    assert_pending(result, "conflict")
    result = merge(entity_config, collected, [verdict("两人", "confirmed"), verdict("三人", "rejected")])
    assert cell(result)["value"] == "两人"
    assert kinds(result).count("conflict") == 1 and result["summary"]["conflicts"] == 1


def test_min_sources_counts_distinct_domains(entity_config):
    entity_config["fields"][1]["min_sources"] = 2
    audits = [verdict("两人", "confirmed")]
    same_site = claim("两人", A, "https://www.a.example/2")
    assert_pending(merge(entity_config, {"c1": [same_site]}, audits), "few_sources")
    assert cell(merge(entity_config, {"c1": [claim("两人", A, B)]}, audits))["status"] == "verified"


def test_number_tolerance_and_units(entity_config):
    audits = [verdict("1000 人", "confirmed", "size")]

    def sizes(second):
        return merge(entity_config, {"c1": [claim("1,000 人", A, field="size")],
                                     "c2": [claim(second, B, field="size")]}, audits)
    assert cell(sizes("1030人"), "size")["status"] == "verified"
    assert_pending(sizes("1200 人"), "conflict", "size")
    assert_pending(sizes("1000 家"), "conflict", "size")


def test_tolerance_grouping_ignores_agent_order(entity_config):
    rows = {"c1": [claim(100, A, field="size")], "c2": [claim(104, A, field="size")], "c3": [claim(108, A, field="size")]}
    forward = merge(entity_config, rows)
    backward = merge(entity_config, dict(reversed(rows.items())))
    values = [[c["value"] for c in cell(r, "size")["candidates"]] for r in (forward, backward)]
    assert values[0] == values[1] == ["100", "108"]


def test_equivalent_urls_agree(entity_config):
    collected = {"c1": [claim("https://www.a.example/", A, field="site")],
                 "c2": [claim("http://a.example?utm_source=x", B, field="site")]}
    result = merge(entity_config, collected, [verdict("https://a.example", "confirmed", "site")])
    assert cell(result, "site")["status"] == "verified" and "conflict" not in kinds(result)


@pytest.mark.parametrize("value", ["", "未知", "N/A", None, PENDING])
def test_empty_values(entity_config, value):
    assert_pending(merge(entity_config, {"c1": [claim(value, A)]}), "missing")


def test_invalid_values_and_records_are_logged(entity_config):
    result = merge(entity_config, {"c1": [
        claim("javascript:alert(1)", A, field="site"), claim("很多", A, field="size"), claim({"x": 1}, A),
        "text", {"entity": "ghost", "field": "rule"}, {"entity": "e1", "field": ["rule"]}]})
    assert kinds(result).count("bad_value") == 3 and kinds(result).count("bad_record") == 3
    assert result["summary"]["verified"] == 0


@pytest.mark.parametrize("text,expected", [
    ("2026年3月1日", "2026-03-01"), ("2026/3/1", "2026-03-01"), ("2026-03", "2026-03"), ("2026年3月", "2026-03")])
def test_dates(text, expected):
    assert audit.parse_value(text, "date", mock=False)[0] == expected


@pytest.mark.parametrize("text", ["2026-02-30", "下周", "2026"])
def test_bad_dates(text):
    with pytest.raises(ValueError):
        audit.parse_value(text, "date", mock=False)


def test_mock_taints_whole_report(entity_config):
    topic = parse_topic(entity_config)
    docs = [document(topic, "collect", "c1", [], "web"), document(topic, "audit", "aud", [], "mock")]
    assert audit.merge(topic, docs, "now")["data_kind"] == "mock"


def test_envelope_is_checked(entity_config):
    topic = parse_topic(entity_config)
    with pytest.raises(RadarError, match="data_kind"):
        document(topic, "collect", "c1", [], "real")
    with pytest.raises(RadarError, match="kind"):
        document(topic, "radar", "c1", [])


def test_tolerated_difference_is_logged_and_audited_value_is_shown(entity_config):
    collected = {"c1": [claim("1000 人", A, field="size")], "c2": [claim("1030 人", B, field="size")]}
    result = merge(entity_config, collected, [verdict("1030人", "confirmed", "size")])
    assert cell(result, "size")["value"] == "1030 人"
    assert "variation" in kinds(result) and result["summary"]["conflicts"] == 0


def test_verdict_goes_to_the_group_holding_the_exact_value(entity_config):
    # 105 is merged with 100 but numerically closer to 109.
    collected = {f"c{v}": [claim(v, A, field="size")] for v in (100, 105, 109)}
    states = {c["value"]: c["state"] for c in cell(
        merge(entity_config, collected, [verdict(105, "rejected", "size")]), "size")["candidates"]}
    assert states == {"100": "rejected", "109": "unaudited"}


def test_collector_cannot_veto_a_rival_value(entity_config):
    topic = parse_topic(entity_config)
    docs = [document(topic, "collect", "a", [claim("10", A)]), document(topic, "collect", "b", [claim("12", B)]),
            document(topic, "audit", "a", [verdict("12", "rejected")]),
            document(topic, "audit", "x", [verdict("10", "confirmed")])]
    result = audit.merge(topic, docs, "now")
    assert_pending(result, "conflict")
    assert "self_audit" in kinds(result)


@pytest.mark.parametrize("first,second,same", [
    (".5 V", "0.5V", True), ("100 mA", "0.1 A", True), ("2.4 GHz", "2400 MHz", True), ("10 µs", "10 us", True),
    ("4.7 kΩ", "4700 Ω", True), ("1.2万人", "12,000 人", True), ("3 亿元", "30000 万元", True), ("50 Stars", "50 stars", True),
    ("5 mW", "5 MW", False), ("100 Mb/s", "100 MB/s", False), ("10 Mbps", "10 MBps", False), ("5 V", "5 A", False),
    ("5 m", "5 M", False), ("5 kg", "5000 g", False)])
def test_units(entity_config, first, second, same):
    result = merge(entity_config, {"c1": [claim(first, A, field="size")], "c2": [claim(second, B, field="size")]})
    assert (len(cell(result, "size")["candidates"]) == 1) is same


def test_chained_tolerance_split_is_explained(entity_config):
    rows = {f"c{i}": [claim(v, A, field="size")] for i, v in enumerate((10.0, 10.4, 10.8))}
    result = merge(entity_config, rows)
    assert_pending(result, "conflict", "size")
    assert any(e["kind"] == "conflict" and "组内最小值" in e["message"] for e in result["log"])
    apart = merge(entity_config, {"c1": [claim(10, A, field="size")], "c2": [claim(20, A, field="size")]})
    assert not any("组内最小值" in e["message"] for e in apart["log"])


def test_redacted_text_is_never_a_verified_value(entity_config):
    # Two different credentials look identical once redacted.
    result = merge(entity_config, {"c1": [claim("api_key=fakeFAKE1", A)]}, [verdict("api_key=fakeFAKE2", "confirmed")])
    assert_pending(result, "missing")
