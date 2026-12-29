import base64
import hashlib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest

from benchlog.charts import Series, render
from benchlog.plan import load_plan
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


def test_keys_differing_only_by_case_get_separate_charts(plan_dir, workspace):
    path = plan_dir / "test_plan.yaml"
    text = path.read_text(encoding="utf-8").replace("key: ref,", "key: Raw,").replace("raw - ref", "raw - Raw")
    path.write_text(text, encoding="utf-8")
    (plan_dir / "calc.csv").write_text("T,Raw,raw\n85,85,85.1\n", encoding="utf-8")
    plan = load_plan(path)
    save_record(plan, workspace, Submission("hot", "measured", {"Raw": 85, "raw": 86}))
    folder = generate_report(plan, workspace)["directory"]
    names = {p.name for p in (folder / "charts").iterdir()}
    assert {"measured_Raw_values.svg", "measured_raw_2_values.svg"} <= names and len(names) == 8
    links = local_links(folder, (folder / "report.md").read_text(encoding="utf-8"), r"!\[.*\]\((\S+)\)")
    assert len(set(links)) == 8 and all(p.is_file() for p in links)


def test_readings_are_shown_with_all_their_digits(plan, workspace):
    save_record(plan, workspace, Submission("hot", "measured", {"ref": 85, "raw": "1000123.4"}))
    folder = generate_report(plan, workspace)["directory"]
    for name in ("report.md", "report.html", "ai_prompt.md", "charts/measured_raw_values.svg"):
        text = (folder / name).read_text(encoding="utf-8")
        assert "1000123.4" in text and "1.00012e+06" not in text


def test_redefined_condition_is_not_compared(filled, plan_dir, workspace):
    path = plan_dir / "test_plan.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("params: {T: 85}", "params: {T: 60}"), encoding="utf-8")
    data = collect(load_plan(path), workspace)
    compared = {rid for g in data.groups for rid, rows in g.comparisons.items() if rows}
    assert compared == {"2026-03-05_temp-probe_cold_001"}
    folder = generate_report(load_plan(path), workspace)["directory"]
    assert "不参与基准对比" in (folder / "report.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("raws", [["1.7e308"], ["1.7e308", "-1.7e308"], ["1.7e308", "1.7e308"], ["5e-324"], ["1e200"]])
def test_extreme_readings_skip_the_chart_with_a_notice(plan, workspace, raws):
    for raw in raws:
        save_record(plan, workspace, Submission("hot", "measured", {"ref": 85, "raw": raw}))
    result = generate_report(plan, workspace)
    names = {p.name for p in (result["directory"] / "charts").iterdir()}
    assert "measured_raw_values.svg" not in names and "measured_ref_values.svg" in names
    for name in ("report.md", "report.html", "ai_prompt.md"):
        text = (result["directory"] / name).read_text(encoding="utf-8")
        assert "未画图" in text and "超出绘图范围" in text
        assert f"{float(raws[0]):.12g}" in text
        assert not re.search(r"(?<![A-Za-z])[+-]?(?:inf|nan)(?![A-Za-z])", text)


def test_prompt_states_missing_images(plan, workspace, png):
    record = save_record(plan, workspace, Submission("hot", "measured", {"ref": 85}, [ImageUpload("a.png", png)]))
    (workspace / "archive" / record["images"][0]["file"]).unlink()
    text = ai_prompt(collect(plan, workspace, record_id=record["record_id"]))
    assert "## 数据完整性提示" in text and "图片缺失" in text


def test_empty_chart_is_refused_with_its_title():
    with pytest.raises(ValueError, match="没有任何数据点：标题"):
        render("标题", "", "V", ["C1"], [Series("a", 1, [])])


def test_summary_states_coverage_warnings_and_largest_deviation(filled, workspace):
    folder = generate_report(filled, workspace)["directory"]
    text = (folder / "report.md").read_text(encoding="utf-8")
    measured = text.split("## 硬件实测")[1].split("## 仿真结果")[0]
    assert "不代表合格判定" in measured and "工况覆盖：2 / 3，未测：冰点" in measured
    assert "超出合理范围：1 项" in measured and "误差 = 0.6 °C 超出合理范围" in measured
    html = (folder / "report.html").read_text(encoding="utf-8")
    assert "工况覆盖：2 / 3，未测：冰点" in html and "工况覆盖：1 / 3" in html


def test_report_allows_only_its_own_script(filled, workspace):
    text = (generate_report(filled, workspace)["directory"] / "report.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", text, re.S)
    assert len(scripts) == 1
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode("utf-8")).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in text and "@media print" in text
