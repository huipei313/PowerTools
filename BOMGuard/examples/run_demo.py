"""一条命令生成三份 MOCK 演示报告：uv run python examples/run_demo.py"""

import sys
from pathlib import Path

from bomguard.cli import main

HERE = Path(__file__).resolve().parent
NOTE = "MOCK 演示数据：虚构板卡，错误为人为植入，不是真实项目或硬件实测"


def run(output: Path) -> list[int]:
    v1, v2 = str(HERE / "mock_v1.csv"), str(HERE / "mock_v2.csv")
    steps = [
        ("V1：没有植入错误", ["check", v1, "--rails", str(HERE / "mock_rails.yaml")], "demo_v1.html"),
        ("V2：植入了错误", ["check", v2, "--rails", str(HERE / "mock_rails_v2.yaml")], "demo_v2.html"),
        ("V1 与 V2 对比", ["diff", v1, v2], "demo_diff.html"),
    ]
    codes = []
    for title, arguments, name in steps:
        print(f"\n===== {title} =====", flush=True)
        codes.append(main([*arguments, "--note", NOTE, "--html", str(output / name)]))
    return codes


if __name__ == "__main__":
    # V2 和对比的退出码为 1 是预期结果，这里只在结果与预期不同时报错。
    sys.exit(0 if run(HERE.parent / "out") == [0, 1, 1] else 1)
