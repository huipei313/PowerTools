import json
import re
import shutil

import pytest
from conftest import ROOT

from radarflow.cli import main
from radarflow.config import FORMATS
from radarflow.secrets import contains_secret, redact

ENTITY = str(ROOT / "topics" / "template_entity_audit.yaml")
RADAR = str(ROOT / "topics" / "template_daily_radar.yaml")
ENTITY_IN = ROOT / "examples" / "entity_audit"
RADAR_IN = ROOT / "examples" / "daily_radar" / "input"
NOW = ["--now", "2026-01-10T08:00:00"]

# All values are fake; they only match the shape of real credentials.
SECRETS = [
    "https://open.feishu.cn/open-apis/bot/v2/hook/" + "deadbeef-0000-fake",
    "app_secret=" + "fakeFAKEfake1234",
    "Bearer " + "t-" + "g1" * 16,
    "sk-" + "fake0" * 6,
    "sk-proj-" + "fake_0-" * 4 + "end0",
    "ghp_" + "a1" * 18,
    "https://a.com/?access_token=" + "fakefake99",
    "https://www.feishu.cn/flow/api/trigger-webhook/" + "deadbeef00fake",
    "https://discord.com/api/webhooks/1234/" + "fakeFAKE00",
    "https://user:" + "fakepass99@a.com",
    "AIza" + "fake0" * 7,
    "password=" + "fakefakefake", "db_password: " + "fakefake99", "secret_key: " + "fakeFAKEfake",
    "bot_token=" + "fakeFAKEfake", "aws_secret_access_key=" + "fakeFAKEfake", "appSecret=" + "fakeFAKEfake",
    "密码：" + "fakefake99",
    "123456789:AA" + "fake0fake01" * 3,
]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_entity_example_end_to_end(tmp_path, capsys):
    assert main(["validate", ENTITY, "--input", str(ENTITY_IN)]) == 0
    assert main(["render", ENTITY, "--input", str(ENTITY_IN), "--out", str(tmp_path), *NOW]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {
        "result.json", "diff_report.md", "dashboard.html", "feishu_card.dryrun.json", "feishu_bitable.dryrun.json"}
    result = read(tmp_path / "result.json")
    assert [e["status"] for e in result["entities"]] == ["verified", "partial", "pending"]
    assert result["summary"] == {"entities": 3, "cells": 12, "verified": 6, "pending": 6, "conflicts": 2}
    assert "未发送" in capsys.readouterr().out


def test_radar_example_end_to_end(tmp_path):
    history = tmp_path / "history.json"
    shutil.copy(ROOT / "examples" / "daily_radar" / "history.json", history)
    before = history.read_bytes()
    command = ["render", RADAR, "--input", str(RADAR_IN), "--out", str(tmp_path / "out"), "--history", str(history), *NOW]
    assert main(command) == 0
    assert history.read_bytes() == before
    result = read(tmp_path / "out" / "result.json")
    assert [c["tag"] for c in result["cards"]] == ["安全", "发布", "活动"]
    assert {d["code"] for d in result["dropped"]} == {
        "excluded", "too_old", "off_domain", "audit_rejected", "no_keyword", "bad_url", "duplicate", "seen_before"}

    assert main([*command, "--commit-history"]) == 0
    assert main(command) == 0
    assert read(tmp_path / "out" / "result.json")["cards"] == []


def test_formats_override(tmp_path):
    assert main(["render", ENTITY, "--input", str(ENTITY_IN), "--out", str(tmp_path), "--formats", "markdown"]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {"result.json", "diff_report.md"}


def test_outdated_files_in_the_output_directory_are_announced(tmp_path, capsys):
    command = ["render", ENTITY, "--input", str(ENTITY_IN), "--out", str(tmp_path)]
    assert main(command) == 0 and "提醒" not in capsys.readouterr().out
    assert main([*command, "--formats", "markdown"]) == 0
    printed = capsys.readouterr().out
    assert "提醒" in printed and "dashboard.html" in printed.split("提醒")[1]


@pytest.mark.parametrize("secret", SECRETS)
def test_no_secret_reaches_any_output(tmp_path, capsys, monkeypatch, secret):
    monkeypatch.setenv("FEISHU_WEBHOOK", SECRETS[0])
    raw = read(ENTITY_IN / "collector_1.json")
    raw["records"][0]["note"] = raw["records"][2]["value"] = f"说明 {secret}"
    raw["records"][1]["sources"].append({"url": secret, "title": secret, "quote": secret})
    source = tmp_path / "in.json"
    source.write_text(json.dumps(raw), encoding="utf-8")
    out = tmp_path / "out"
    assert main(["render", ENTITY, "--input", str(source), "--out", str(out), *NOW]) == 0
    printed = capsys.readouterr()
    core = re.split(r"[=/ ：]", secret)[-1].split("@")[0]
    texts = [p.read_text(encoding="utf-8") for p in out.iterdir()] + [printed.out, printed.err]
    assert len(texts) == len(FORMATS) + 3
    for text in texts:
        assert core not in text and not contains_secret(text)
    assert "已脱敏" in (out / "diff_report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("text", [
    "https://a.com/sk-learn-tutorial-for-beginners", "token economy 发布", "https://a.com/?id=1&page=2",
    "https://a.com:8080/x", "https://a.com/@user:name", "报名时间 10:30，联系 a@b.com",
    "task-force-2026-annual-report-summary", "https://news.site.com/sk-hynix-2026-q4-earnings-report",
    "Bearer authentication-explained", "password=placeholder", "Password: requirements explained", "secret 一词的由来",
    "密码：如何设置更安全", "api_key: 在控制台申请后填写", "https://a.com/x?share_token=abcdefgh12", "password=<your-password>"])
def test_ordinary_text_is_not_redacted(text):
    assert redact(text) == text


def test_package_has_no_network_or_env_access():
    for path in (ROOT / "src").rglob("*.py"):
        assert not re.search(r"\b(urllib\.request|http\.client|socket|requests|httpx|subprocess|environ|getenv)\b",
                             path.read_text(encoding="utf-8")), path


def test_errors_exit_2_and_write_nothing(tmp_path, capsys):
    out = tmp_path / "out"
    bad = tmp_path / "bad.json"
    bad.write_text('{"a": NaN}', encoding="utf-8")
    for args in (["render", ENTITY, "--input", str(bad)], ["render", ENTITY, "--input", str(tmp_path / "none.json")],
                 ["render", ENTITY, "--input", str(RADAR_IN)],
                 ["render", RADAR, "--input", str(RADAR_IN), "--commit-history"],
                 ["render", ENTITY, "--input", str(ENTITY_IN / "auditor.json")],
                 ["render", str(tmp_path / "none.yaml"), "--input", str(bad)]):
        assert main([*args, "--out", str(out)]) == 2
        assert "错误：" in capsys.readouterr().err
    assert not out.exists()


def test_bom_input_is_accepted(tmp_path):
    source = tmp_path / "bom.json"
    source.write_text((ENTITY_IN / "collector_1.json").read_text(encoding="utf-8"), encoding="utf-8-sig")
    assert main(["validate", ENTITY, "--input", str(source)]) == 0


def test_plan(tmp_path, capsys):
    target = tmp_path / "plan.json"
    assert main(["plan", ENTITY, "--output", str(target), *NOW]) == 0
    plan = read(target)
    assert plan["mode"] == "entity_audit" and len(plan["entities"]) == 3 and plan["date"] == "2026-01-10"
    assert plan["run_dir"].endswith("out/template-entity-audit/runs/20260110-080000")

    assert main(["plan", RADAR]) == 2
    assert "占位网址" in capsys.readouterr().err
    real = tmp_path / "real.yaml"
    real.write_text((ROOT / "topics" / "template_daily_radar.yaml").read_text(encoding="utf-8")
                    .replace(".example", ".vendor-site.com"), encoding="utf-8")
    assert main(["plan", str(real), "--output", str(target)]) == 0
    assert read(target)["sources"][0]["id"] == "source-a"


@pytest.mark.parametrize("name,mode", [
    ("entity_audit.workflow.js", "entity_audit"), ("daily_radar.workflow.js", "daily_radar")])
def test_workflow_templates(name, mode):
    text = (ROOT / "workflows" / name).read_text(encoding="utf-8")
    assert text.startswith("export const meta = {") and f"plan.mode !== '{mode}'" in text
    assert not re.search(r"Date\.now|Math\.random|new Date\(\)|require\(|^import ", text, re.M)
    meta = text[:text.index("\n}\n")]
    assert set(re.findall(r"phase(?:\(|: )'([^']+)'", text)) == set(re.findall(r"title: '([^']+)'", meta))
    assert "radarflow render" in text and '"data_kind":"web"' in text


def test_shipped_files_hold_no_credentials():
    for folder in ("src", "topics", "examples", "workflows"):
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and path.suffix in {".py", ".yaml", ".json", ".js", ".md", ".txt", ".ps1", ".html", ".css"}:
                assert not contains_secret(path.read_text(encoding="utf-8")), path


def test_unsafe_characters_are_stripped_before_output(tmp_path):
    raw = read(ENTITY_IN / "collector_1.json")
    raw["records"][0]["note"] = "前\ud800\x00\u202e后 ghp_" + "a1" * 5 + "\u200b" + "a1" * 13
    source = tmp_path / "in.json"
    source.write_text(json.dumps(raw), encoding="utf-8")
    out = tmp_path / "out"
    assert main(["render", ENTITY, "--input", str(source), "--out", str(out), *NOW]) == 0
    notes = read(out / "result.json")["entities"][0]["fields"]["official_url"]["candidates"][0]["notes"]
    assert notes == ["collector-1：前后 [已脱敏]"]


def test_absolute_paths_stay_in_the_plan_only(tmp_path, capsys):
    plan, out = tmp_path / "plan.json", tmp_path / "out"
    assert main(["plan", ENTITY, "--output", str(plan)]) == 0
    assert "请勿外发" in capsys.readouterr().out and ROOT.as_posix() in plan.read_text(encoding="utf-8")
    assert main(["render", ENTITY, "--input", str(ENTITY_IN), "--out", str(out)]) == 0
    for path in out.iterdir():
        text = path.read_text(encoding="utf-8")
        assert ROOT.as_posix() not in text and json.dumps(str(ROOT))[1:-1] not in text


def test_history_reminders(tmp_path, capsys):
    history = tmp_path / "h.json"
    history.write_text(json.dumps({"topic": "template-daily-radar", "entries": [
        {"key": "k", "title": "旧条目", "date": "2026-01-08"}]}), encoding="utf-8")
    command = ["render", RADAR, "--input", str(RADAR_IN), "--out", str(tmp_path / "out"), "--history", str(history), *NOW]
    assert main(command) == 0
    printed = capsys.readouterr().out
    assert "1 条旧条目没有 data_kind" in printed and "MOCK 条目" not in printed
    assert main([*command, "--commit-history"]) == 0
    assert "写入的是 MOCK 条目" in capsys.readouterr().out
