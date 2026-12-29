import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest
from epro2_fixture import write_epro2

from bomguard.cli import main

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CLEAN, FAULTY, V2 = (str(FIXTURES / name) for name in ("clean_bom.csv", "faulty_bom.csv", "v2_bom.csv"))


class Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.attributes, self.rows = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes += attrs
        if tag == "tr" and dict(attrs).get("data-level"):
            self.rows.append(dict(attrs))


def parse(path):
    text = path.read_text(encoding="utf-8")
    collector = Collector()
    collector.feed(text)
    return text, collector


def test_check_exit_codes(capsys):
    assert main(["check", CLEAN]) == 0
    assert main(["check", FAULTY]) == 1
    assert "[红] R1 R1：图面 4.7kΩ" in capsys.readouterr().out


def test_check_with_rules_rails_and_html(tmp_path, capsys):
    html = tmp_path / "report.html"
    code = main(["check", CLEAN, "--rules", str(ROOT / "rules" / "rules.yaml"),
                 "--rails", str(ROOT / "rules" / "rails.example.yaml"), "--html", str(html)])
    text, page = parse(html)
    assert code == 0
    assert "理论计算" in text and "硬件实测" in text
    assert {row["data-rule"] for row in page.rows} == {"R1", "R2", "R3"}


def test_diff_with_html(tmp_path):
    html = tmp_path / "diff.html"
    assert main(["diff", CLEAN, V2, "--html", str(html)]) == 1
    _, page = parse(html)
    levels = [row["data-level"] for row in page.rows]
    assert (levels.count("red"), levels.count("yellow")) == (2, 8)


def test_epro2_check_and_diff(tmp_path, capsys):
    project = str(write_epro2(tmp_path / "mock.epro2"))
    assert main(["check", project, "--rails", str(ROOT / "rules" / "rails.example.yaml"), "--all"]) == 1
    output = capsys.readouterr().out
    assert "R1 R2：图面 10kΩ" in output and "[绿] R3 C1" in output
    assert main(["diff", project, project]) == 0


def test_html_is_self_contained(tmp_path):
    html = tmp_path / "report.html"
    main(["check", FAULTY, "--html", str(html)])
    text, page = parse(html)
    assert not {"link", "img", "iframe", "object", "embed"} & set(page.tags)
    assert not {"src", "href", "srcset"} & {name for name, _ in page.attributes}
    assert not re.search(r"https?://|@import|url\(|fetch\(|XMLHttpRequest|\{\{", text)
    assert "default-src 'none'" in text
    assert {"search", "rule", "reset", "rows"} <= {value for name, value in page.attributes if name == "id"}


def test_html_escapes_hostile_cells(tmp_path):
    bom = tmp_path / "x.csv"
    bom.write_text('Designator,Value,Footprint,MPN\nR1,"<script>alert(1)</script>","""><img src=x>",{{ROWS}}\n', "utf-8")
    html = tmp_path / "x.html"
    main(["check", str(bom), "--html", str(html)])
    text, page = parse(html)
    assert page.tags.count("script") == 1 and "img" not in page.tags
    assert "{{ROWS}}" in text


@pytest.mark.parametrize("arguments", [["check", "missing.csv"], ["check", CLEAN, "--rules", "missing.yaml"],
                                       ["check", CLEAN, "--html", CLEAN], ["check", CLEAN, "--html", str(FIXTURES / "clean_bom.csv" / "a.html")]])
def test_errors_exit_with_two(arguments, capsys):
    before = Path(CLEAN).read_bytes()
    assert main(arguments) == 2
    assert "错误：" in capsys.readouterr().err
    assert Path(CLEAN).read_bytes() == before


def test_module_entry_point_survives_gbk_pipe():
    result = subprocess.run([sys.executable, "-m", "bomguard", "check", FAULTY], capture_output=True,
                            env={**os.environ, "PYTHONIOENCODING": "cp936", "PYTHONUTF8": "0"})
    assert result.returncode == 1
    assert "汇总" in result.stdout.decode("cp936")
