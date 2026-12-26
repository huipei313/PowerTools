import hashlib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest

from benchlog.records import ImageUpload, Submission, save_record
from benchlog.report import ReportError, ai_prompt, collect, generate_report


@pytest.fixture
def filled(plan, workspace, png):
    def add(condition, source_type, raw, **extra):
        return save_record(plan, workspace, Submission(
            condition, source_type, {"ref": {"cold": -20, "zero": 0, "hot": 85}[condition], "raw": raw},
            test_date="2026-03-05", **extra))

    add("hot", "measured", 85.6, images=[ImageUpload("a.png", png, "scope")],
        notes="</script><script>alert(1)</script> | 管道\n第二行", tags=["<b>"])
    add("cold", "measured", -20.0)
    add("hot", "simulation", 85.3)
    return plan


def local_links(folder, text, pattern):
    return [(folder / unquote(link)).resolve() for link in re.findall(pattern, text)]


def test_markdown_report(filled, workspace):
    result = generate_report(filled, workspace)
    folder = result["directory"]
    text = (folder / "report.md").read_text(encoding="utf-8")
    links = local_links(folder, text, r"!\[.*\]\((\S+)\)")
    assert links and all(path.is_file() for path in links)
    assert any(path.parent == (workspace / "archive").resolve() for path in links)
    assert not re.search(r"\]\((?:[A-Za-z]:|/|file:)", text)
    assert "## 硬件实测" in text and "## 仿真结果" in text
    assert "<script>" not in text and "\\| 管道<br>第二行" in text
    assert "MOCK DEMO" not in text
    row = next(line for line in text.splitlines() if "hot_001" in line and "读出温度" in line and "理论计算" in line)
    assert "+0.5" in row and "+0.5875%" in row


def test_html_report_is_offline_and_escaped(filled, workspace):
    folder = generate_report(filled, workspace)["directory"]
    text = (folder / "report.html").read_text(encoding="utf-8")
    assert "<script>alert" not in text and "&lt;script&gt;alert(1)" in text
    assert not re.search(r"""(?:src|href)=["'](?:https?:)?//""", text)
    assert "@import" not in text and "url(" not in text
    images = local_links(folder, text, r'<img src="([^"]+)"')
    assert images and all(path.is_file() for path in images)

    class Sections(HTMLParser):
        found: list = []

        def handle_starttag(self, tag, attrs):
            if tag == "section":
                self.found.append(dict(attrs)["data-source"])

    parser = Sections()
    parser.feed(text)
    assert parser.found == ["measured", "simulation"]


def test_svg_charts_are_valid_and_labelled(filled, workspace):
    folder = generate_report(filled, workspace)["directory"]
    charts = {p.stem: p.read_text(encoding="utf-8") for p in (folder / "charts").iterdir()}
    assert "measured_raw_deviation" in charts and "simulation_raw_values" in charts
    for name, text in charts.items():
        ET.fromstring(text)
        assert ("数据来源：硬件实测" in text) == name.startswith("measured")
        assert "nan" not in text.lower()


def test_prompt_has_required_instructions(filled, workspace):
    text = ai_prompt(collect(filled, workspace, record_id="2026-03-05_temp-probe_hot_001"))
    for phrase in ("先读图", "刻度", "标号", "无法辨认", "按可能性从高到低", "archive/2026-03-05_temp-probe_hot_001_img01.png",
                   "T = 85", "硬件实测", "〔理论计算〕", "〔仿真结果〕", "+0.5"):
        assert phrase in text
    assert "cold_001" not in text and str(workspace) not in text


def test_mock_is_flagged_everywhere(filled, workspace):
    save_record(filled, workspace, Submission("zero", "mock_demo", {"ref": 0, "raw": 0.1}))
    folder = generate_report(filled, workspace)["directory"]
    for name in ("report.md", "report.html", "ai_prompt.md"):
        assert "MOCK DEMO" in (folder / name).read_text(encoding="utf-8")
    real_only = generate_report(filled, workspace, source_types=["measured"])["directory"]
    assert "MOCK DEMO" not in (real_only / "report.md").read_text(encoding="utf-8")


def test_reports_do_not_touch_inputs_or_older_reports(filled, plan_dir, workspace):
    def snapshot():
        files = [plan_dir / "calc.csv", plan_dir / "sim.csv", *(workspace / "archive").iterdir()]
        return {f: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}

    before = snapshot()
    first = generate_report(filled, workspace)["directory"]
    second = generate_report(filled, workspace)["directory"]
    assert first != second and snapshot() == before

    out = plan_dir / "custom"
    generate_report(filled, workspace, out)
    with pytest.raises(ReportError, match="--force"):
        generate_report(filled, workspace, out)
    generate_report(filled, workspace, out, force=True)


def test_empty_archive_is_an_error(plan, workspace):
    with pytest.raises(ReportError, match="没有符合条件"):
        generate_report(plan, workspace)


def test_flat_and_single_point_data_still_draws(plan, workspace):
    save_record(plan, workspace, Submission("zero", "measured", {"ref": 0, "raw": 0}))
    folder = generate_report(plan, workspace)["directory"]
    for path in (folder / "charts").iterdir():
        assert "nan" not in path.read_text(encoding="utf-8").lower()
