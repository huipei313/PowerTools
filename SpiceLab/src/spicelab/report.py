"""结果落盘：单文件离线 HTML、CSV 与 JSON。"""

from __future__ import annotations

import csv
import html
import json
import re
from dataclasses import asdict
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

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
            writer.writerow(
                [r["index"], r["tag"], *(r["params"].get(p, "") for p in params)]
                + ["" if r["temperature"] is None else r["temperature"], " ".join(r["removed"])]
                + ["" if r["metrics"][m["name"]] is None else r["metrics"][m["name"]] for m in metrics]
                + [r["overall"], r["run_status"], r["message"], payload["meta"]["source"]]
            )


def write_report(out_dir: Path, payload: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8"
    )
    _write_csv(out_dir / "results.csv", payload)
    report = out_dir / "report.html"
    report.write_text(render_html(payload), encoding="utf-8")
    return report
