"""结果落盘：单文件离线 HTML、CSV 与 JSON。"""

from __future__ import annotations

import csv
import html
import json
import re
import sys
from dataclasses import asdict
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .experiment import Experiment

MODE_TITLES = {
    "grid": "参数网格扫描",
    "mc": "蒙特卡洛与最坏角",
    "ablation": "控制变量消融",
    "optimize": "参数寻优与标准值吸附",
}


def build_payload(experiment: Experiment, mode: str, result: dict[str, Any]) -> dict[str, Any]:
    config = experiment.config
    netlist = experiment.netlist
    return {
        "meta": {
            "name": config.name,
            "mode": mode,
            "mode_title": MODE_TITLES[mode],
            "source": experiment.runner.executor.source,
            "simulator": experiment.version,
            "generated": datetime.now().astimezone().isoformat(timespec="seconds"),
            "netlist": config.netlist.name,
            "analyses": sorted(f".{a}" for a in netlist.analyses),
            "schedule": f"并发 {experiment.runner.workers}" if experiment.runner.workers > 1 else "串行",
            "fixed_params": config.params,
            "warnings": netlist.warnings,
        },
        "metrics": [asdict(m) for m in config.metrics],
        "records": [r.as_dict() for r in experiment.records],
        "result": result,
    }


def render_html(payload: dict[str, Any]) -> str:
    assets = files("spicelab") / "assets"

    def asset(name: str) -> str:
        return (assets / name).read_text(encoding="utf-8")

    data = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    # 防止数据中的 </script> 或 <!-- 提前结束内联脚本。
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    meta = payload["meta"]
    parts = {
        "{{TITLE}}": html.escape(f"{meta['name']} · {meta['mode_title']} · {meta['source']}"),
        "{{CSS}}": asset("report.css"),
        "{{DATA}}": data,
        "{{JS}}": asset("report.js"),
    }
    return re.sub(r"\{\{(?:TITLE|CSS|DATA|JS)\}\}", lambda m: parts[m.group(0)], asset("report.html"))


def _csv_text(value: Any) -> Any:
    """文本以公式起始符开头时加单引号，避免 Excel 当公式执行；数值（含负数）原样输出。"""
    return f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _write_csv(path: Path, payload: dict[str, Any]) -> None:
    records, metrics = payload["records"], payload["metrics"]
    params = list(dict.fromkeys(p for r in records for p in r["params"]))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["run", "tag", *params, "temperature", "removed", *(m["name"] for m in metrics)]
            + ["overall", "run_status", "message", "data_source"]
        )
        for r in records:
            row = (
                [r["index"], r["tag"], *(r["params"].get(p, "") for p in params)]
                + ["" if r["temperature"] is None else r["temperature"], " ".join(r["removed"])]
                + ["" if r["metrics"][m["name"]] is None else r["metrics"][m["name"]] for m in metrics]
                + [r["overall"], r["run_status"], r["message"], payload["meta"]["source"]]
            )
            writer.writerow(map(_csv_text, row))


def write_report(out_dir: Path, payload: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8"
    )
    report = out_dir / "report.html"
    report.write_text(render_html(payload), encoding="utf-8")
    try:
        _write_csv(out_dir / "results.csv", payload)
    except PermissionError:
        # Excel 打开 CSV 时会独占文件；换名保存，避免长时间仿真的结果丢失。
        fallback = out_dir / f"results_{datetime.now():%Y%m%d_%H%M%S}.csv"
        _write_csv(fallback, payload)
        print(f"[警告] results.csv 被占用，已另存为 {fallback.name}", file=sys.stderr)
    return report


def write_index(out_root: Path) -> Path:
    """汇总输出目录下的全部报告，便于从一个页面进入。"""
    rows = []
    for path in sorted(out_root.glob("*/*/results.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            meta, records = payload["meta"], payload["records"]
            failed = sum(r["overall"] == "error" for r in records)
            cells = [meta["mode_title"], meta["source"], str(len(records)), str(failed), meta["generated"]]
            link = f"{path.parent.parent.name}/{path.parent.name}/report.html"
        except (ValueError, KeyError, TypeError):
            continue  # 不是本工具生成的结果文件
        rows.append(
            f'<tr><td class="text"><a href="{html.escape(quote(link))}">{html.escape(meta["name"])}</a></td>'
            + "".join(f'<td class="text">{html.escape(str(c))}</td>' for c in cells)
            + "</tr>"
        )
    heads = ("实验", "模式", "数据来源", "仿真次数", "无有效结果", "生成时间")
    css = (files("spicelab") / "assets" / "report.css").read_text(encoding="utf-8")
    index = out_root / "index.html"
    index.write_text(
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>SpiceLab 报告索引</title><style>{css}</style></head><body><main><h1>SpiceLab 报告索引</h1>"
        '<section class="card"><div class="scroll"><table class="index"><thead><tr>'
        + "".join(f'<th class="text">{h}</th>' for h in heads)
        + f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section></main></body></html>\n",
        encoding="utf-8",
    )
    return index
