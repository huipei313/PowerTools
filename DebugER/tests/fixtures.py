"""测试共用的合法病例、非法变体与 YAML 片段。"""

import copy
import json

from case_rules import ROOT
from validate_cases import load_case

CASE_FILES = sorted((ROOT / "cases").glob("*.yaml"))


def load(number):
    return load_case(ROOT / "cases" / f"case-{number:02d}.yaml")


def _set(*path_and_value):
    *path, last, value = path_and_value

    def change(case):
        target = case
        for key in path:
            target = target[key]
        target[last] = value

    return change


def _drop(*path):
    def change(case):
        target = case
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return change


def _trip_on_power(case):
    when = {"instrument": "psu", "limit_min": 0.1}
    case["hazards"].append({"id": "surge", "when": when, "effect": "trip", "steps": 0, "score": 5, "title": "t", "message": "m"})
    case["answer"]["evidence"][0] = {"instrument": "psu", "limit": 0.5, "why": "x"}


def _psu_rule(limit_min):
    when = {"instrument": "psu", "limit_min": limit_min}
    return {"id": "zero", "when": when, "effect": "trip", "steps": 0, "score": 1, "title": "t", "message": "m"}


# 名称: (病例编号, 修改函数, 期望出错的路径)
NEGATIVE = {
    "missing_field": (1, _drop("symptom"), "symptom"),
    "unknown_field": (1, _set("colour", "red"), "colour"),
    "not_marked_synthetic": (1, _set("synthetic", False), "synthetic"),
    "text_where_number_expected": (1, _set("budget", "9"), "budget"),
    "bool_is_not_a_number": (1, _set("difficulty", True), "difficulty"),
    "bad_wave_type": (1, _set("instruments", "scope", "waves", 0, "wave", "type", "magic"), "instruments.scope.waves[0].wave.type"),
    "wave_param_out_of_range": (1, _set("instruments", "scope", "waves", 0, "wave", "period", 0), "instruments.scope.waves[0].wave.period"),
    "pin_to_missing_node": (2, _set("topology", "components", 1, "pins", "a", "NOPE"), "topology.components[1].pins.a"),
    "unknown_pin": (2, _set("topology", "components", 1, "pins", "z", "GND"), "topology.components[1].pins.z"),
    "unconnected_pin": (2, _drop("topology", "components", 1, "pins", "b"), "topology.components[1].pins.b"),
    "test_point_off_wire": (2, _set("topology", "nodes", 0, "at", [500, 300]), "topology.nodes[0].at"),
    "reading_on_missing_node": (2, _set("instruments", "dmm", "dcv", 0, "values", "NOPE", 1.0), "instruments.dmm.dcv[0].values.NOPE"),
    "duplicate_ohm_pair": (2, lambda c: c["instruments"]["dmm"]["ohm"].append({"a": "INP", "b": "SENS", "ohms": 1}), "instruments.dmm.ohm[10]"),
    "scope_on_missing_node": (3, _set("instruments", "scope", "waves", 0, "node", "NOPE"), "instruments.scope.waves[0].node"),
    "hot_spot_on_missing_part": (3, _set("instruments", "thermal", "spots", 0, "component", "Z9"), "instruments.thermal.spots[0].component"),
    "psu_limits_not_increasing": (3, _set("instruments", "psu", "limits", 1, "amps", 0.1), "instruments.psu.limits"),
    "hot_ground_without_hazard": (1, _drop("hazards", 0), "topology.nodes[1].ground"),
    "hot_wave_without_diff_probe": (1, _set("instruments", "scope", "probes", ["long_clip", "spring"]), "instruments.scope.waves[5]"),
    "hazard_on_missing_node": (4, _set("hazards", 0, "when", "grounds", ["NOPE"]), "hazards[0].when.grounds[0]"),
    "answer_not_in_options": (5, _set("answer", "cause", "nope"), "answer.cause"),
    "fix_not_in_options": (5, _set("answer", "fixes", 0, "nope"), "answer.fixes[0]"),
    "wrong_option_unexplained": (5, _drop("answer", "why_not", "addr-wrong"), "answer.why_not.addr-wrong"),
    "weights_do_not_sum": (5, _set("scoring", "cause", 50), "scoring"),
    "evidence_not_measurable": (5, _set("answer", "evidence", 1, "ref", "SDA_R"), "answer.evidence[1]"),
    "zero_hazard_limit": (2, _set("hazards", [_psu_rule(0)]), "hazards[0].when.limit_min"),
    "zero_evidence_limit": (2, _set("answer", "evidence", 0, {"instrument": "psu", "limit": 0, "why": "x"}), "answer.evidence[0].limit"),
    "zero_psu_step": (2, _set("instruments", "psu", "limits", 0, "amps", 0), "instruments.psu.limits[0].amps"),
    "proto_field": (2, _set("__proto__", {"id": "x"}), "__proto__"),
    "proto_reading": (2, _set("instruments", "dmm", "dcv", 0, "values", "__proto__", 1.0), "instruments.dmm.dcv[0].values.__proto__"),
    "inherited_name_as_node": (2, _set("topology", "components", 1, "pins", "a", "toString"), "topology.components[1].pins.a"),
    "infinite_number": (1, _set("budget", float("inf")), "budget"),
    "huge_integer": (1, _set("budget", 10**400), "budget"),
    "empty_canvas": (2, _set("topology", "size", [0, 500]), "topology.size"),
    "negative_ic_size": (3, _set("topology", "components", 2, "size", [-100, 60]), "topology.components[2].size"),
    "psu_evidence_always_trips": (2, _trip_on_power, "answer.evidence[0]"),
    "evidence_triggers_hazard": (6, _set("answer", "evidence", 2, {"instrument": "scope", "node": "TXD", "ref": "PGND", "probes": ["spring"], "why": "x"}), "answer.evidence[2]"),
    "answer_leaked_in_symptom": (5, lambda c: c.update(symptom="其实是" + c["options"]["causes"][0]["text"]), "options.causes"),
}


def negative(name):
    number, change, path = NEGATIVE[name]
    case = copy.deepcopy(load(number))
    change(case)
    return case, path


GOOD_YAML = {
    "nested": "a:\n  b:\n    - 1\n    - x: 2\n      y: [3, {z: null}]\n  c: ~\n",
    "same_indent_list": "a:\n- 1\n- 2\nb: 3\n",
    "comments": "# top\na: 1 # tail\nb: 'x # y'\nc: a#b\n",
    "quotes": "a: 'it''s'\nb: \"tab\\t\\u4e2d\"\n\"k 1\": 2\n",
    "literal": "a: |\n  one\n\n    two\nb: |-\n  x\n",
    "folded": "a: >\n  one\n  two\n\n  three\n",
    "numbers": "a: [1, -2, 3.5, 1.0e-6, 0x90, .5, 1.]\n",
    "flow_multiline": "a: {b: 1,\n    c: [2,\n      3]}\nd: true\n",
    "strings": "a: 12V 输出\nb: 10k\nc: a:b\nd: {e: x y, f: 1%}\n",
    "inherited_names": "constructor: 1\ntoString: {valueOf: 2, hasOwnProperty: [3]}\n",
    "flow_quotes": "a: [x\"y, 'p]q', \"r}s\"]\nb: {k: 'it''s', \"m n\": 1}\n",
    "nesting_within_limit": "a: " + "[" * 40 + "1" + "]" * 40 + "\n",
    "list_of_lists": "- - 1\n  - 2\n- [3]\n-\n  a: 1\n",
}
BAD_YAML = {
    "tab_indent": "a:\n\tb: 1\n",
    "duplicate_key": "a: 1\na: 2\n",
    "ambiguous_bool": "a: yes\n",
    "octal": "a: 012\n",
    "sexagesimal": "a: 12:30\n",
    "anchor": "a: &x 1\n",
    "unclosed_flow": "a: [1, 2\n",
    "mismatched_flow": "a: [1, 2}\n",
    "comma_in_flow_text": "a: {b: x, y}\n",
    "bad_indent": "a: 1\n  b: 2\n",
    "colon_in_plain": "a: b: c\n",
    "two_documents": "a: 1\n---\nb: 2\n",
    "empty": "# nothing\n",
    "letter_before_quote": "a: [x\"y]z\"]\n",
    "quote_hides_bracket": "a: [a ', [b' ],\n",
    "text_runs_past_the_end": "a: [a ', [b' ], c\n",
    "quote_opens_at_the_end": "a: [a ', [' ],\n",
    "quote_spans_lines_in_flow": "a: ['one\n  # two', 3]\n",
    "flow_too_deep": "a: " + "[" * 5000 + "]" * 5000 + "\n",
    "block_too_deep": "- " * 5000 + "1\n",
    "unclosed_flow_over_many_lines": "a: [" + "1, 2, 3, 4,\n  " * 20000,
}


def dumps(value):
    return json.dumps(value, ensure_ascii=False)
