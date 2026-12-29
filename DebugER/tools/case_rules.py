"""病例校验规则：结构校验由 cases/schema.json 驱动，语义校验在此实现。

web/js/schema.js 是同一套规则的浏览器版本，tests/ 会比对两者对同一批病例给出的错误路径。
"""

import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "cases" / "schema.json").read_text(encoding="utf-8"))

_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def _is_num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _check(spec, value, path, issues):
    kind = spec["t"]
    if kind == "ref":
        return _check(SCHEMA["defs"][spec["n"]], value, path, issues)
    if value is None and spec.get("null"):
        return None

    if kind in ("obj", "variant"):
        if not isinstance(value, dict):
            issues.append((path, "应为键值对象"))
            return None
        fields = spec.get("f")
        if kind == "variant":
            by = spec["by"]
            chosen = value.get(by)
            if not isinstance(chosen, str) or chosen not in spec["cases"]:
                issues.append((f"{path}.{by}", f"应为 {' / '.join(spec['cases'])} 之一"))
                return None
            fields = {by: {"t": "str"}, **spec["common"], **spec["cases"][chosen]}
        known = {}
        for name, sub in fields.items():
            known[name.rstrip("?")] = sub
            if name.endswith("?"):
                continue
            if name not in value:
                issues.append((_join(path, name), "缺少必填字段"))
        for name, item in value.items():
            if name not in known:
                issues.append((_join(path, name), "未知字段"))
            else:
                _check(known[name], item, _join(path, name), issues)
        return None

    if kind == "map":
        if not isinstance(value, dict):
            issues.append((path, "应为键值对象"))
            return None
        for name, item in value.items():
            _check(spec["v"], item, _join(path, name), issues)
        return None

    if kind == "list":
        if not isinstance(value, list):
            issues.append((path, "应为列表"))
            return None
        if len(value) < spec.get("min", 0):
            issues.append((path, f"至少需要 {spec['min']} 项"))
        for i, item in enumerate(value):
            _check(spec["of"], item, f"{path}[{i}]", issues)
        return None

    message = _check_scalar(spec, value)
    if message:
        issues.append((path, message))
    return None


def _check_scalar(spec, value):
    kind = spec["t"]
    if kind == "const":
        ok = value is True if spec["v"] is True else _is_num(value) and value == spec["v"]
        return None if ok else f"必须为 {json.dumps(spec['v'])}"
    if kind == "enum":
        ok = not isinstance(value, bool) and value in spec["v"]
        return None if ok else f"应为 {' / '.join(map(str, spec['v']))} 之一"
    if kind == "str":
        return None if isinstance(value, str) and value.strip() else "应为非空文本"
    if kind == "id":
        ok = isinstance(value, str) and _ID.fullmatch(value)
        return None if ok else "应为标识符（字母开头，仅含字母、数字、_、-）"
    if kind == "bool":
        return None if isinstance(value, bool) else "应为 true / false"
    if kind == "point":
        ok = isinstance(value, list) and len(value) == 2 and all(map(_is_num, value))
        if not ok:
            return "应为 [x, y] 两个数字"
        return "宽和高都必须大于 0" if "gt" in spec and min(value) <= spec["gt"] else None
    if not _is_num(value):
        return "应为数字"
    if kind == "int" and value != int(value):
        return "应为整数"
    if "min" in spec and value < spec["min"]:
        return f"不能小于 {spec['min']}"
    if "max" in spec and value > spec["max"]:
        return f"不能大于 {spec['max']}"
    if "gt" in spec and value <= spec["gt"]:
        return f"必须大于 {spec['gt']}"
    return None


def _join(path, name):
    return f"{path}.{name}" if path else name


def hazard_matches(when, action):
    """action 键：instrument, mode, probe, node, ref, limit（按仪器取用）。"""
    if when["instrument"] != action["instrument"]:
        return False
    if "modes" in when and action.get("mode") not in when["modes"]:
        return False
    if "probes" in when and action.get("probe") not in when["probes"]:
        return False
    if "nodes" in when:
        touched = {action.get("node")}
        if action["instrument"] == "dmm":
            touched.add(action.get("ref"))
        if not touched & set(when["nodes"]):
            return False
    if "grounds" in when and action.get("ref") not in when["grounds"]:
        return False
    return not ("limit_min" in when and action.get("limit", 0) < when["limit_min"])


def _on_path(point, path):
    x, y = point
    if len(path) == 1:
        return list(path[0]) == [x, y]
    for (x1, y1), (x2, y2) in zip(path, path[1:]):
        cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
        if cross == 0 and min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2):
            return True
    return False


class _Semantics:
    def __init__(self, case):
        self.case = case
        self.issues = []
        self.nodes = {n["id"]: n for n in case["topology"]["nodes"]}
        self.components = {c["id"]: c for c in case["topology"]["components"]}
        self.inst = case["instruments"]
        self.dmm = self.inst.get("dmm", {})
        self.scope = self.inst.get("scope")

    def add(self, path, message):
        self.issues.append((path, message))

    def node_ref(self, path, node_id):
        if node_id not in self.nodes:
            self.add(path, f"引用了不存在的节点 {node_id}")
            return False
        return True

    def unique(self, path, ids):
        seen = set()
        for i, value in enumerate(ids):
            if value in seen:
                self.add(f"{path}[{i}]", f"重复的标识 {value}")
            seen.add(value)

    def run(self):
        self.topology()
        self.dmm_rules()
        self.scope_rules()
        self.thermal_psu()
        self.hazards()
        self.answer()
        return self.issues

    def topology(self):
        topo = self.case["topology"]
        width, height = topo["size"]

        def inside(point):
            return 0 <= point[0] <= width and 0 <= point[1] <= height

        self.unique("topology.nodes", [n["id"] for n in topo["nodes"]])
        self.unique("topology.components", [c["id"] for c in topo["components"]])
        used = set()
        for i, comp in enumerate(topo["components"]):
            path = f"topology.components[{i}]"
            if not inside(comp["at"]):
                self.add(f"{path}.at", "超出画布范围")
            if comp["kind"] == "ic":
                sides = comp.get("sides", {})
                expected = [p for side in ("left", "right", "top", "bottom") for p in sides.get(side, [])]
                if not expected or "size" not in comp:
                    self.add(path, "ic 元件必须提供 size 与 sides")
                self.unique(f"{path}.sides", expected)
            else:
                expected = SCHEMA["symbols"][comp["kind"]]
            for pin, node_id in comp["pins"].items():
                if pin not in expected:
                    self.add(f"{path}.pins.{pin}", f"{comp['kind']} 没有引脚 {pin}")
                if self.node_ref(f"{path}.pins.{pin}", node_id):
                    used.add(node_id)
            for pin in expected:
                if pin not in comp["pins"]:
                    self.add(f"{path}.pins.{pin}", "引脚未连接到任何节点")
        for i, node in enumerate(topo["nodes"]):
            path = f"topology.nodes[{i}]"
            if node["id"] not in used:
                self.add(path, f"节点 {node['id']} 没有连接任何元件")
            if not all(map(inside, [node["at"], *node.get("path", [])])):
                self.add(f"{path}.at", "超出画布范围")
            elif "path" in node and not _on_path(node["at"], node["path"]):
                self.add(f"{path}.at", "测试点不在该节点的 path 走线上")

    def dmm_rules(self):
        self.group = {}
        for i, group in enumerate(self.dmm.get("dcv", [])):
            path = f"instruments.dmm.dcv[{i}]"
            self.node_ref(f"{path}.ref", group["ref"])
            for name in [group["ref"], *group["values"]]:
                if name in self.group:
                    self.add(f"{path}.values.{name}", "同一节点只能出现在一个电位组中，且不能重复参考点")
                self.group[name] = i
            for name in group["values"]:
                self.node_ref(f"{path}.values.{name}", name)
            for name in group.get("jitter", {}):
                if name not in group["values"]:
                    self.add(f"{path}.jitter.{name}", "jitter 的节点必须先在 values 中定义")
        self.pairs = set()
        for i, pair in enumerate(self.dmm.get("ohm", [])):
            path = f"instruments.dmm.ohm[{i}]"
            self.node_ref(f"{path}.a", pair["a"])
            self.node_ref(f"{path}.b", pair["b"])
            key = frozenset((pair["a"], pair["b"]))
            if len(key) == 1:
                self.add(path, "a 与 b 不能是同一节点")
            if key in self.pairs:
                self.add(path, "重复的电阻测量对")
            self.pairs.add(key)

    def first_hazard(self, action):
        return next((h for h in self.case["hazards"] if hazard_matches(h["when"], action)), None)

    def usable_probe(self, probe, node_id, ref_id):
        action = {"instrument": "scope", "probe": probe, "node": node_id, "ref": ref_id}
        if self.first_hazard(action):
            return False
        return probe not in SCHEMA["earthed_probes"] or "ground" in self.nodes[ref_id]

    def scope_rules(self):
        self.waves = set()
        if self.scope is None:
            return
        self.unique("instruments.scope.probes", self.scope["probes"])
        for i, wave in enumerate(self.scope["waves"]):
            path = f"instruments.scope.waves[{i}]"
            known = self.node_ref(f"{path}.node", wave["node"])
            known = self.node_ref(f"{path}.ground", wave["ground"]) and known
            key = (wave["node"], wave["ground"])
            if key[0] == key[1]:
                self.add(path, "探头尖与参考点不能是同一节点")
            elif key in self.waves:
                self.add(path, "重复的 node + ground 波形")
            elif known and not any(self.usable_probe(p, *key) for p in self.scope["probes"]):
                self.add(path, "没有任何可用探头能安全测到该波形（热地或非地参考点需要 diff 探头）")
            self.waves.add(key)
            self.wave_params(f"{path}.wave", wave["wave"])
        for i, node in enumerate(self.case["topology"]["nodes"]):
            if node.get("ground") != "hot":
                continue
            for probe in self.scope["probes"]:
                if probe in SCHEMA["earthed_probes"] and not self.hot_covered(node["id"], probe):
                    self.add(f"topology.nodes[{i}].ground", f"热地 {node['id']} 缺少 {probe} 误接的 hazards 规则")

    def hot_covered(self, node_id, probe):
        for hazard in self.case["hazards"]:
            when = hazard["when"]
            if (
                when["instrument"] == "scope"
                and "nodes" not in when
                and node_id in when.get("grounds", [])
                and probe in when.get("probes", [probe])
            ):
                return True
        return False

    def wave_params(self, path, wave):
        if wave["type"] == "pwl":
            times = [p[0] for p in wave["points"]]
            if any(b <= a for a, b in zip(times, times[1:])) or times[0] < 0:
                self.add(f"{path}.points", "时间必须从非负值开始严格递增")
            if "period" in wave and times[-1] > wave["period"]:
                self.add(f"{path}.period", "周期不能短于最后一个时间点")
        if wave["type"] == "ramp" and ("knee" in wave) != ("sat_peak" in wave):
            self.add(path, "knee 与 sat_peak 必须同时提供")
        if wave["type"] == "hiccup" and wave["rise"] + wave["on_time"] > wave["period"]:
            self.add(f"{path}.period", "周期不能短于 rise + on_time")
        if wave["type"] == "miller" and 2 * (wave["t_rise"] + wave["t_plateau"]) * wave["freq"] > wave["duty"]:
            self.add(path, "开关沿总时长超过了导通时间")

    def thermal_psu(self):
        thermal = self.inst.get("thermal")
        if thermal:
            self.unique("instruments.thermal.spots", [s["component"] for s in thermal["spots"]])
            for i, spot in enumerate(thermal["spots"]):
                if spot["component"] not in self.components:
                    self.add(f"instruments.thermal.spots[{i}].component", f"引用了不存在的元件 {spot['component']}")
        psu = self.inst.get("psu")
        if psu:
            self.node_ref("instruments.psu.node", psu["node"])
            amps = [step["amps"] for step in psu["limits"]]
            if any(b <= a for a, b in zip(amps, amps[1:])):
                self.add("instruments.psu.limits", "限流档位必须严格递增")
            for i, step in enumerate(psu["limits"]):
                if step["current"] > step["amps"]:
                    self.add(f"instruments.psu.limits[{i}].current", "实际电流不能大于限流值")
        if not self.inst:
            self.add("instruments", "至少需要提供一种仪器的数据")

    def hazards(self):
        self.unique("hazards", [h["id"] for h in self.case["hazards"]])
        for i, hazard in enumerate(self.case["hazards"]):
            path = f"hazards[{i}].when"
            when = hazard["when"]
            if when["instrument"] not in self.inst:
                self.add(f"{path}.instrument", "该病例没有提供这种仪器，规则永远不会触发")
            allowed = {"dmm": {"modes", "nodes"}, "scope": {"probes", "nodes", "grounds"}, "psu": {"limit_min"}}
            for key in when:
                if key != "instrument" and key not in allowed.get(when["instrument"], set()):
                    self.add(f"{path}.{key}", f"{when['instrument']} 规则不支持该条件")
            for key in ("nodes", "grounds"):
                for j, node_id in enumerate(when.get(key, [])):
                    self.node_ref(f"{path}.{key}[{j}]", node_id)

    def answer(self):
        case = self.case
        answer = case["answer"]
        causes = [o["id"] for o in case["options"]["causes"]]
        fixes = [o["id"] for o in case["options"]["fixes"]]
        self.unique("options.causes", causes)
        self.unique("options.fixes", fixes)
        self.unique("answer.fixes", answer["fixes"])
        if answer["cause"] not in causes:
            self.add("answer.cause", f"答案 {answer['cause']} 不在 options.causes 中")
        for i, fix in enumerate(answer["fixes"]):
            if fix not in fixes:
                self.add(f"answer.fixes[{i}]", f"答案 {fix} 不在 options.fixes 中")
        if set(fixes) <= set(answer["fixes"]):
            self.add("answer.fixes", "至少要有一个错误的整改选项")
        for cause in causes:
            if cause != answer["cause"] and cause not in answer["why_not"]:
                self.add(f"answer.why_not.{cause}", "缺少对该错误选项的解释")
        for cause in answer["why_not"]:
            if cause not in causes or cause == answer["cause"]:
                self.add(f"answer.why_not.{cause}", "只能解释存在的错误选项")
        if abs(sum(case["scoring"].values()) - 100) > 1e-6:
            self.add("scoring", "四项权重之和必须为 100")
        if len(answer["evidence"]) > case["budget"]:
            self.add("answer.evidence", "关键证据数量超过了测量步数预算")
        for i, item in enumerate(answer["evidence"]):
            problem = self.evidence_problem(item)
            if problem:
                self.add(f"answer.evidence[{i}]", problem)
        for option in case["options"]["causes"]:
            if option["id"] == answer["cause"]:
                shown = [case["title"], case["symptom"], *case["facts"]]
                if any(option["text"] in text for text in shown):
                    self.add("options.causes", "正确根因的原文出现在提交前可见的文本中")

    def evidence_problem(self, item):
        kind = item["instrument"]
        if kind not in self.inst:
            return "该病例没有提供这种仪器"
        if kind == "thermal":
            return "该测量会触发危险规则" if self.first_hazard({"instrument": "thermal"}) else None
        if kind == "psu":
            limits = [s["amps"] for s in self.inst["psu"]["limits"]]
            if "limit" in item and item["limit"] not in limits:
                return "limit 不是已定义的限流档位"
            usable = [item["limit"]] if "limit" in item else limits
            if all(self.first_hazard({"instrument": "psu", "limit": amps}) for amps in usable):
                return "该测量会触发危险规则"
            return None
        node, ref = item.get("node"), item.get("ref")
        if node not in self.nodes or ref not in self.nodes or node == ref:
            return "需要提供两个不同且存在的节点 node / ref"
        same_group = self.group.get(node, -1) == self.group.get(ref, -2)
        if kind == "dmm":
            if "mode" not in item:
                return "万用表证据必须指定 mode"
            defined = same_group if item["mode"] == "dcv" else frozenset((node, ref)) in self.pairs
            if not defined:
                return "对应的万用表读数没有定义"
            action = {"instrument": "dmm", "mode": item["mode"], "node": node, "ref": ref}
            return "该测量会触发危险规则" if self.first_hazard(action) else None
        if (node, ref) not in self.waves:
            return "对应的示波器波形没有定义"
        probes = [p for p in item.get("probes", self.scope["probes"]) if p in self.scope["probes"]]
        if not any(self.usable_probe(p, node, ref) for p in probes):
            return "没有可用探头能安全取得该证据"
        return None


def validate(case):
    """返回 [(路径, 说明)]，空列表表示通过。"""
    issues = []
    _check(SCHEMA["root"], case, "", issues)
    return issues or _Semantics(case).run()
