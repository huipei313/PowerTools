import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from benchlog.plan import load_plan
from benchlog.records import ImageUpload, RecordError, Submission, load_records, parse_reading, save_record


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
    (archive / "broken.json").write_text("{", encoding="utf-8")

    records, problems = load_records(plan, workspace)
    assert [r["record_id"] for r in records] == [kept["record_id"]]
    text = "\n".join(problems)
    assert "不一致" in text and "缺失" in text and "broken.json" in text and "source_type 无效" in text


def test_changed_formula_is_reported(plan, plan_dir, workspace):
    save_record(plan, workspace, submission())
    path = plan_dir / "test_plan.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace('"raw - ref"', '"ref - raw"'), encoding="utf-8")
    records, problems = load_records(load_plan(path), workspace)
    assert records[0]["derived"]["err"]["value"] == pytest.approx(0.7)
    assert any("旧公式" in p for p in problems)
