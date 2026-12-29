import json
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from benchlog.plan import load_plan
from benchlog.records import (
    ImageUpload, RecordError, Submission, load_records, matches_plan_condition, parse_reading, save_record,
)
from benchlog.report import ai_prompt, build_charts, collect, generate_report, html_report, markdown


def submission(**changes):
    base = dict(condition="hot", source_type="measured", readings={"ref": "85", "raw": "85.7"}, test_date="2026-03-05")
    return Submission(**{**base, **changes})


def test_archive_names_and_content(plan, workspace, png):
    images = [ImageUpload("..\\..\\evil name.exe", png, "scope"), ImageUpload("b.png", b"\xff\xd8\xff\xe0data", "photo")]
    record = save_record(plan, workspace, submission(images=images, tags=["首测", " 首测 "], notes=" 备注 "))
    stem = "2026-03-05_temp-probe_hot_001"
    names = sorted(p.name for p in (workspace / "archive").iterdir())
    assert names == [f"{stem}.json", f"{stem}_img01.png", f"{stem}_img02.jpg"]
    assert (workspace / "archive" / f"{stem}_img01.png").read_bytes() == png
    stored = json.loads((workspace / "archive" / f"{stem}.json").read_text(encoding="utf-8"))
    assert stored == record
    assert stored["source_type"] == "measured" and stored["source_label"] == "硬件实测"
    assert stored["readings"] == {"ref": 85.0, "raw": 85.7}
    assert stored["derived"]["err"]["value"] == pytest.approx(0.7)
    assert any("误差" in w for w in stored["warnings"])
    assert stored["tags"] == ["首测"] and stored["notes"] == "备注"


def test_repeats_never_overwrite(plan, workspace):
    first = save_record(plan, workspace, submission())
    content = (workspace / "archive" / f"{first['record_id']}.json").read_bytes()
    second = save_record(plan, workspace, submission())
    assert second["record_id"].endswith("_002")
    assert (workspace / "archive" / f"{first['record_id']}.json").read_bytes() == content


def test_concurrent_saves_get_unique_names(plan, workspace, png):
    images = [ImageUpload("a.png", png)]
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda _: save_record(plan, workspace, submission(images=images))["record_id"], range(40)))
    assert len(set(ids)) == 40
    files = list((workspace / "archive").iterdir())
    assert len(files) == 80 and not [f for f in files if f.suffix == ".lock"]


def test_failed_write_leaves_nothing_behind(plan, workspace, png, monkeypatch):
    real = json.dumps
    monkeypatch.setattr("benchlog.records.json.dumps", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        save_record(plan, workspace, submission(images=[ImageUpload("a.png", png)]))
    monkeypatch.setattr("benchlog.records.json.dumps", real)
    assert list((workspace / "archive").iterdir()) == []


@pytest.mark.parametrize("changes, message", [
    ({"source_type": ""}, "数据来源"),
    ({"source_type": "real"}, "数据来源"),
    ({"condition": "warm"}, "未知工况"),
    ({"readings": {"raw": "1"}}, "缺少必填项"),
    ({"readings": {"ref": "1", "bogus": "2"}}, "未定义的字段"),
    ({"readings": {"ref": "1", "mount": "焊接"}}, "必须是"),
    ({"test_date": "03/05/2026"}, "日期格式"),
    ({"images": [ImageUpload("x.svg", b"<svg onload=alert(1)>")]}, "不支持的图片格式"),
    ({"images": [ImageUpload("x.png", b"\x89PNG\r\n\x1a\n", "bad")]}, "图片类型无效"),
])
def test_invalid_submissions_write_nothing(plan, workspace, changes, message):
    with pytest.raises(RecordError) as caught:
        save_record(plan, workspace, submission(**changes))
    assert message in str(caught.value)
    assert not workspace.exists()


@pytest.mark.parametrize("raw, expected", [("-1.5", -1.5), ("１２．５", 12.5), ("1e-3", 0.001), (3, 3.0), (" ", None), (None, None)])
def test_reading_values(plan, raw, expected):
    assert parse_reading(plan.fields[0], raw) == expected


@pytest.mark.parametrize("raw", ["1,234", "12V", "nan", "inf", "1_000", "1e999", True, [1], float("nan")])
def test_bad_readings(plan, raw):
    with pytest.raises(RecordError):
        parse_reading(plan.fields[0], raw)


def test_mock_plan_accepts_only_mock_records(plan_dir, workspace):
    path = plan_dir / "test_plan.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("id: temp-probe,", "id: temp-probe, mock_demo: true,"),
                    encoding="utf-8")
    mock_plan = load_plan(path)
    with pytest.raises(RecordError, match="mock_demo"):
        save_record(mock_plan, workspace, submission())
    assert save_record(mock_plan, workspace, submission(source_type="mock_demo"))["source_label"].startswith("MOCK DEMO")


def test_loading_reports_damage(plan, workspace, png):
    kept = save_record(plan, workspace, submission(images=[ImageUpload("a.png", png), ImageUpload("b.png", png)]))
    archive: Path = workspace / "archive"
    (archive / kept["images"][0]["file"]).write_bytes(png + b"x")
    (archive / kept["images"][1]["file"]).unlink()
    relabelled = save_record(plan, workspace, submission())
    path = archive / f"{relabelled['record_id']}.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"measured"', '"real"'), encoding="utf-8")
    (archive / "2026-03-05_temp-probe_hot_009.json").write_text("{", encoding="utf-8")

    records, problems = load_records(plan, workspace)
    assert [r["record_id"] for r in records] == [kept["record_id"]]
    text = "\n".join(problems)
    assert "不一致" in text and "缺失" in text and "hot_009 未计入报告" in text and "source_type 无效" in text


def test_changed_formula_is_reported(plan, plan_dir, workspace):
    save_record(plan, workspace, submission())
    path = plan_dir / "test_plan.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace('"raw - ref"', '"ref - raw"'), encoding="utf-8")
    records, problems = load_records(load_plan(path), workspace)
    assert records[0]["derived"]["err"]["value"] == pytest.approx(0.7)
    assert any("旧公式" in p for p in problems)


def edited(plan_dir, old, new):
    path = plan_dir / "test_plan.yaml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return load_plan(path)


def test_changed_unit_never_relabels_old_values(plan, plan_dir, workspace):
    save_record(plan, workspace, submission())
    records, problems = load_records(edited(plan_dir, "label: 读出温度, unit: °C", "label: 读出温度, unit: K"), workspace)
    assert records[0]["readings"] == {"ref": 85.0} and records[0]["derived"] == {}
    assert any("raw 由 °C 改为 K" in p and "err_sq" in p for p in problems)


def test_equivalent_unit_spelling_is_not_a_change(plan, plan_dir, workspace):
    save_record(plan, workspace, submission())
    records, problems = load_records(edited(plan_dir, "label: 读出温度, unit: °C", "label: 读出温度, unit: ℃"), workspace)
    assert records[0]["readings"]["raw"] == 85.7 and problems == []


@pytest.mark.parametrize("old, new", [("id: hot,", "id: hotter,"), ("params: {T: 85}", "params: {T: 60}")])
def test_changed_condition_is_reported(plan, plan_dir, workspace, old, new):
    record = save_record(plan, workspace, submission())
    changed = edited(plan_dir, old, new)
    assert matches_plan_condition(plan, record) and not matches_plan_condition(changed, record)
    assert any("不参与基准对比" in p for p in load_records(changed, workspace)[1])


def test_added_condition_param_stops_comparison(plan, plan_dir, workspace):
    record = save_record(plan, workspace, submission())
    changed = edited(plan_dir, "params: {T: 85}", "params: {T: 85, RH: 40}")
    assert not matches_plan_condition(changed, record)
    assert any("RH 归档时未记录，计划现为 40" in p for p in load_records(changed, workspace)[1])


def test_removed_field_is_reported(plan, plan_dir, workspace):
    save_record(plan, workspace, submission(readings={"ref": 85, "serial": "A1"}))
    changed = edited(plan_dir, "  - {key: serial, label: 批次, type: text}\n", "")
    assert any("已删除的字段" in p and "serial" in p for p in load_records(changed, workspace)[1])


@pytest.mark.parametrize("old, new", [
    ('"ref": 85.0', '"ref": NaN'), ('"ref": 85.0', '"ref": 1e999'), ('"tags": []', '"tags": "x"'),
    ('"error": null', '"mistake": null'), ('"notes": ""', '"notes": 5'),
])
def test_one_damaged_record_does_not_block_the_rest(plan, workspace, old, new):
    good, bad = save_record(plan, workspace, submission()), save_record(plan, workspace, submission())
    path = workspace / "archive" / f"{bad['record_id']}.json"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    records, problems = load_records(plan, workspace)
    assert [r["record_id"] for r in records] == [good["record_id"]]
    assert len(problems) == 1 and "其他记录不受影响" in problems[0]
    generate_report(plan, workspace)


def test_huge_integer_reading_is_rejected(plan):
    with pytest.raises(RecordError):
        parse_reading(plan.fields[0], 10**400)


BAD_VALUES = [None, 5, 10**400, "x", [], [1], {}, {"a": 1}, True, "\ud800"]


def every_path(node, prefix=()):
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        yield (*prefix, key)
        yield from every_path(value, (*prefix, key))


def test_no_corrupted_value_can_break_the_report(plan, workspace, png):
    sub = submission(readings={"ref": 85, "raw": 85.2, "mount": "胶粘", "serial": "A"}, tags=["x"], notes="n",
                     images=[ImageUpload("a.png", png, "scope")])
    good, bad = save_record(plan, workspace, sub), save_record(plan, workspace, sub)
    path = workspace / "archive" / f"{bad['record_id']}.json"
    paths = list(every_path(bad))
    assert len(paths) > 40
    for keys in paths:
        for value in BAD_VALUES:
            record = deepcopy(bad)
            node = record
            for key in keys[:-1]:
                node = node[key]
            node[keys[-1]] = value
            path.write_text(json.dumps(record), encoding="utf-8")
            data = collect(plan, workspace)
            assert good["record_id"] in {r["record_id"] for g in data.groups for r in g.records}, (keys, value)
            charts, _ = build_charts(data)
            for text in (markdown(data, charts, "a"), html_report(data, charts, "a"), ai_prompt(data)):
                text.encode("utf-8")


@pytest.mark.parametrize("content", [
    b"", b"null", b"[]", b"\xff\xfe\x00", b"[" * 100_000, b'{"a":' + b"1" * 5000 + b"}",
])
def test_unparseable_file_is_isolated(plan, workspace, content):
    save_record(plan, workspace, submission())
    (workspace / "archive" / "2026-03-05_temp-probe_hot_002.json").write_bytes(content)
    records, problems = load_records(plan, workspace)
    assert len(records) == 1 and len(problems) == 1 and "hot_002 未计入报告" in problems[0]
    generate_report(plan, workspace)


def test_unreadable_files_are_isolated_without_leaking_paths(plan, workspace, png, monkeypatch):
    save_record(plan, workspace, submission(images=[ImageUpload("a.png", png)]))
    (workspace / "archive" / "folder.json").mkdir()

    def locked(self):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_bytes", locked)
    records, problems = load_records(plan, workspace)
    assert len(records) == 1 and len(problems) == 2
    assert any("图片无法读取" in p for p in problems) and str(workspace) not in "".join(problems)


def test_plan_changes_never_call_a_good_record_damaged(plan, plan_dir, workspace):
    save_record(plan, workspace, submission(readings={"ref": 85, "serial": "A1"}))
    records, problems = load_records(edited(plan_dir, "label: 批次, type: text", "label: 批次"), workspace)
    assert records[0]["readings"] == {"ref": 85.0}
    assert any("serial 归档时是文本" in p for p in problems)
    records, problems = load_records(edited(plan_dir, "id: temp-probe,", "id: temp-probe, mock_demo: true,"), workspace)
    assert records == [] and "记录本身没有损坏" in problems[0] and "请勿直接删除" in problems[0]


@pytest.mark.parametrize("content", ['{"foo": "bar"}', '{"project": {"name": "x"}}', "[]", "not json"])
def test_unrelated_json_is_ignored_not_called_damaged(plan, workspace, content):
    save_record(plan, workspace, submission())
    (workspace / "archive" / "settings.json").write_text(content, encoding="utf-8")
    records, problems = load_records(plan, workspace)
    assert len(records) == 1 and problems == ["settings.json 不是 BenchLog 记录，已忽略"]


def test_renamed_record_is_still_reported(plan, workspace):
    record = save_record(plan, workspace, submission())
    archive = workspace / "archive"
    (archive / f"{record['record_id']}.json").rename(archive / "copy.json")
    assert "record_id 与文件名不一致" in load_records(plan, workspace)[1][0]


def test_lock_removed_by_someone_else_does_not_fail_the_save(plan, workspace, monkeypatch):
    real = json.dumps

    def remove_lock_first(*args, **kwargs):
        for lock in (workspace / "archive").glob("*.lock"):
            lock.unlink()
        return real(*args, **kwargs)

    monkeypatch.setattr("benchlog.records.json.dumps", remove_lock_first)
    assert save_record(plan, workspace, submission())["record_id"].endswith("_001")


def test_record_json_appears_only_when_complete(plan, workspace, png, monkeypatch):
    visible = []

    def failing_sync(_):
        visible.extend((workspace / "archive").glob("*.json"))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("benchlog.records.os.fsync", failing_sync)
    with pytest.raises(OSError):
        save_record(plan, workspace, submission(images=[ImageUpload("a.png", png)]))
    assert visible == [] and list((workspace / "archive").iterdir()) == []
