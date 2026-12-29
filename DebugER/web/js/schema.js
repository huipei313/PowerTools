// 病例校验（浏览器版）。结构定义来自 cases/schema.json，语义规则与 tools/case_rules.py 对应。
window.DebugER = window.DebugER || {};

DebugER.Rules = (function () {
  "use strict";

  const ID = /^[A-Za-z][A-Za-z0-9_-]*$/;
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const isMap = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const has = (o, k) => Object.hasOwn(o, k);
  const join = (path, name) => (path ? `${path}.${name}` : name);

  function check(spec, value, path, issues) {
    if (spec.t === "ref") return check(DebugER.SCHEMA.defs[spec.n], value, path, issues);
    if (value === null && spec.null) return;

    if (spec.t === "obj" || spec.t === "variant") {
      if (!isMap(value)) return void issues.push({ path, message: "应为键值对象" });
      let fields = spec.f;
      if (spec.t === "variant") {
        const chosen = value[spec.by];
        if (typeof chosen !== "string" || !has(spec.cases, chosen)) {
          const names = Object.keys(spec.cases).join(" / ");
          return void issues.push({ path: `${path}.${spec.by}`, message: `应为 ${names} 之一` });
        }
        fields = { [spec.by]: { t: "str" }, ...spec.common, ...spec.cases[chosen] };
      }
      const known = {};
      for (const [name, sub] of Object.entries(fields)) {
        const bare = name.replace(/\?$/, "");
        known[bare] = sub;
        if (bare === name && !has(value, name)) issues.push({ path: join(path, name), message: "缺少必填字段" });
      }
      for (const [name, item] of Object.entries(value)) {
        if (!has(known, name)) issues.push({ path: join(path, name), message: "未知字段" });
        else check(known[name], item, join(path, name), issues);
      }
      return;
    }
    if (spec.t === "map") {
      if (!isMap(value)) return void issues.push({ path, message: "应为键值对象" });
      for (const [name, item] of Object.entries(value)) check(spec.v, item, join(path, name), issues);
      return;
    }
    if (spec.t === "list") {
      if (!Array.isArray(value)) return void issues.push({ path, message: "应为列表" });
      if (value.length < (spec.min || 0)) issues.push({ path, message: `至少需要 ${spec.min} 项` });
      value.forEach((item, i) => check(spec.of, item, `${path}[${i}]`, issues));
      return;
    }
    const message = checkScalar(spec, value);
    if (message) issues.push({ path, message });
  }

  function checkScalar(spec, v) {
    switch (spec.t) {
      case "const":
        return v === spec.v ? null : `必须为 ${JSON.stringify(spec.v)}`;
      case "enum":
        return spec.v.includes(v) ? null : `应为 ${spec.v.join(" / ")} 之一`;
      case "str":
        return typeof v === "string" && v.trim() ? null : "应为非空文本";
      case "id":
        return typeof v === "string" && ID.test(v) ? null : "应为标识符（字母开头，仅含字母、数字、_、-）";
      case "bool":
        return typeof v === "boolean" ? null : "应为 true / false";
      case "point":
        if (!Array.isArray(v) || v.length !== 2 || !v.every(isNum)) return "应为 [x, y] 两个数字";
        return "gt" in spec && Math.min(...v) <= spec.gt ? "宽和高都必须大于 0" : null;
    }
    if (!isNum(v)) return "应为数字";
    if (spec.t === "int" && !Number.isInteger(v)) return "应为整数";
    if ("min" in spec && v < spec.min) return `不能小于 ${spec.min}`;
    if ("max" in spec && v > spec.max) return `不能大于 ${spec.max}`;
    if ("gt" in spec && v <= spec.gt) return `必须大于 ${spec.gt}`;
    return null;
  }

  function hazardMatches(when, action) {
    if (when.instrument !== action.instrument) return false;
    if (when.modes && !when.modes.includes(action.mode)) return false;
    if (when.probes && !when.probes.includes(action.probe)) return false;
    if (when.nodes) {
      const touched = action.instrument === "dmm" ? [action.node, action.ref] : [action.node];
      if (!touched.some((n) => when.nodes.includes(n))) return false;
    }
    if (when.grounds && !when.grounds.includes(action.ref)) return false;
    return !(when.limit_min && (action.limit || 0) < when.limit_min);
  }

  const firstHazard = (caseData, action) => caseData.hazards.find((h) => hazardMatches(h.when, action)) || null;

  const pairKey = (a, b) => [a, b].sort().join("|");

  function onPath([x, y], path) {
    if (path.length === 1) return path[0][0] === x && path[0][1] === y;
    return path.slice(1).some(([x2, y2], i) => {
      const [x1, y1] = path[i];
      return (
        (x - x1) * (y2 - y1) === (y - y1) * (x2 - x1) &&
        x >= Math.min(x1, x2) && x <= Math.max(x1, x2) && y >= Math.min(y1, y2) && y <= Math.max(y1, y2)
      );
    });
  }

  function componentPins(comp) {
    if (comp.kind !== "ic") return DebugER.SCHEMA.symbols[comp.kind];
    const sides = comp.sides || {};
    return ["left", "right", "top", "bottom"].flatMap((s) => sides[s] || []);
  }

  function semantics(c) {
    const issues = [];
    const add = (path, message) => issues.push({ path, message });
    const nodes = new Map(c.topology.nodes.map((n) => [n.id, n]));
    const components = new Set(c.topology.components.map((x) => x.id));
    const inst = c.instruments;
    const dmm = inst.dmm || {};
    const scope = inst.scope;
    const group = new Map();
    const pairs = new Set();
    const waves = new Set();
    const earthed = DebugER.SCHEMA.earthed_probes;

    const nodeRef = (path, id) => {
      if (nodes.has(id)) return true;
      add(path, `引用了不存在的节点 ${id}`);
      return false;
    };
    const unique = (path, ids) => {
      const seen = new Set();
      ids.forEach((id, i) => {
        if (seen.has(id)) add(`${path}[${i}]`, `重复的标识 ${id}`);
        seen.add(id);
      });
    };
    const increasing = (list) => list.every((v, i) => i === 0 || v > list[i - 1]);
    const usableProbe = (probe, node, ref) => {
      if (firstHazard(c, { instrument: "scope", probe, node, ref })) return false;
      return !earthed.includes(probe) || Boolean(nodes.get(ref).ground);
    };

    // 拓扑
    const [width, height] = c.topology.size;
    const inside = ([x, y]) => x >= 0 && x <= width && y >= 0 && y <= height;
    unique("topology.nodes", c.topology.nodes.map((n) => n.id));
    unique("topology.components", c.topology.components.map((x) => x.id));
    const used = new Set();
    c.topology.components.forEach((comp, i) => {
      const path = `topology.components[${i}]`;
      if (!inside(comp.at)) add(`${path}.at`, "超出画布范围");
      const expected = componentPins(comp);
      if (comp.kind === "ic") {
        if (!expected.length || !comp.size) add(path, "ic 元件必须提供 size 与 sides");
        unique(`${path}.sides`, expected);
      }
      for (const [pin, id] of Object.entries(comp.pins)) {
        if (!expected.includes(pin)) add(`${path}.pins.${pin}`, `${comp.kind} 没有引脚 ${pin}`);
        if (nodeRef(`${path}.pins.${pin}`, id)) used.add(id);
      }
      for (const pin of expected) if (!has(comp.pins, pin)) add(`${path}.pins.${pin}`, "引脚未连接到任何节点");
    });
    c.topology.nodes.forEach((node, i) => {
      const path = `topology.nodes[${i}]`;
      if (!used.has(node.id)) add(path, `节点 ${node.id} 没有连接任何元件`);
      if (![node.at, ...(node.path || [])].every(inside)) add(`${path}.at`, "超出画布范围");
      else if (node.path && !onPath(node.at, node.path)) add(`${path}.at`, "测试点不在该节点的 path 走线上");
    });

    // 万用表
    (dmm.dcv || []).forEach((g, i) => {
      const path = `instruments.dmm.dcv[${i}]`;
      nodeRef(`${path}.ref`, g.ref);
      for (const name of [g.ref, ...Object.keys(g.values)]) {
        if (group.has(name)) add(`${path}.values.${name}`, "同一节点只能出现在一个电位组中，且不能重复参考点");
        group.set(name, i);
      }
      for (const name of Object.keys(g.values)) nodeRef(`${path}.values.${name}`, name);
      for (const name of Object.keys(g.jitter || {})) {
        if (!has(g.values, name)) add(`${path}.jitter.${name}`, "jitter 的节点必须先在 values 中定义");
      }
    });
    (dmm.ohm || []).forEach((p, i) => {
      const path = `instruments.dmm.ohm[${i}]`;
      nodeRef(`${path}.a`, p.a);
      nodeRef(`${path}.b`, p.b);
      const key = pairKey(p.a, p.b);
      if (p.a === p.b) add(path, "a 与 b 不能是同一节点");
      if (pairs.has(key)) add(path, "重复的电阻测量对");
      pairs.add(key);
    });

    // 示波器
    if (scope) {
      unique("instruments.scope.probes", scope.probes);
      scope.waves.forEach((w, i) => {
        const path = `instruments.scope.waves[${i}]`;
        const nodeOk = nodeRef(`${path}.node`, w.node);
        const groundOk = nodeRef(`${path}.ground`, w.ground);
        const key = `${w.node}|${w.ground}`;
        if (w.node === w.ground) add(path, "探头尖与参考点不能是同一节点");
        else if (waves.has(key)) add(path, "重复的 node + ground 波形");
        else if (nodeOk && groundOk && !scope.probes.some((p) => usableProbe(p, w.node, w.ground))) {
          add(path, "没有任何可用探头能安全测到该波形（热地或非地参考点需要 diff 探头）");
        }
        waves.add(key);
        waveParams(`${path}.wave`, w.wave);
      });
      c.topology.nodes.forEach((node, i) => {
        if (node.ground !== "hot") return;
        for (const probe of scope.probes) {
          const covered = c.hazards.some(
            ({ when }) =>
              when.instrument === "scope" && !when.nodes &&
              (when.grounds || []).includes(node.id) && (when.probes || [probe]).includes(probe)
          );
          if (earthed.includes(probe) && !covered) {
            add(`topology.nodes[${i}].ground`, `热地 ${node.id} 缺少 ${probe} 误接的 hazards 规则`);
          }
        }
      });
    }

    function waveParams(path, w) {
      if (w.type === "pwl") {
        const times = w.points.map((p) => p[0]);
        if (!increasing(times) || times[0] < 0) add(`${path}.points`, "时间必须从非负值开始严格递增");
        if (w.period && times[times.length - 1] > w.period) add(`${path}.period`, "周期不能短于最后一个时间点");
      }
      if (w.type === "ramp" && has(w, "knee") !== has(w, "sat_peak")) add(path, "knee 与 sat_peak 必须同时提供");
      if (w.type === "hiccup" && w.rise + w.on_time > w.period) add(`${path}.period`, "周期不能短于 rise + on_time");
      if (w.type === "miller" && 2 * (w.t_rise + w.t_plateau) * w.freq > w.duty) add(path, "开关沿总时长超过了导通时间");
    }

    // 热像与电源
    if (inst.thermal) {
      unique("instruments.thermal.spots", inst.thermal.spots.map((s) => s.component));
      inst.thermal.spots.forEach((s, i) => {
        if (!components.has(s.component)) {
          add(`instruments.thermal.spots[${i}].component`, `引用了不存在的元件 ${s.component}`);
        }
      });
    }
    if (inst.psu) {
      nodeRef("instruments.psu.node", inst.psu.node);
      if (!increasing(inst.psu.limits.map((s) => s.amps))) add("instruments.psu.limits", "限流档位必须严格递增");
      inst.psu.limits.forEach((s, i) => {
        if (s.current > s.amps) add(`instruments.psu.limits[${i}].current`, "实际电流不能大于限流值");
      });
    }
    if (!Object.keys(inst).length) add("instruments", "至少需要提供一种仪器的数据");

    // 危险规则
    const allowed = { dmm: ["modes", "nodes"], scope: ["probes", "nodes", "grounds"], psu: ["limit_min"], thermal: [] };
    unique("hazards", c.hazards.map((h) => h.id));
    c.hazards.forEach(({ when }, i) => {
      const path = `hazards[${i}].when`;
      if (!has(inst, when.instrument)) add(`${path}.instrument`, "该病例没有提供这种仪器，规则永远不会触发");
      for (const key of Object.keys(when)) {
        if (key !== "instrument" && !allowed[when.instrument].includes(key)) {
          add(`${path}.${key}`, `${when.instrument} 规则不支持该条件`);
        }
      }
      for (const key of ["nodes", "grounds"]) (when[key] || []).forEach((id, j) => nodeRef(`${path}.${key}[${j}]`, id));
    });

    // 答案
    const answer = c.answer;
    const causes = c.options.causes.map((o) => o.id);
    const fixes = c.options.fixes.map((o) => o.id);
    unique("options.causes", causes);
    unique("options.fixes", fixes);
    unique("answer.fixes", answer.fixes);
    if (!causes.includes(answer.cause)) add("answer.cause", `答案 ${answer.cause} 不在 options.causes 中`);
    answer.fixes.forEach((id, i) => {
      if (!fixes.includes(id)) add(`answer.fixes[${i}]`, `答案 ${id} 不在 options.fixes 中`);
    });
    if (fixes.every((id) => answer.fixes.includes(id))) add("answer.fixes", "至少要有一个错误的整改选项");
    for (const id of causes) {
      if (id !== answer.cause && !has(answer.why_not, id)) add(`answer.why_not.${id}`, "缺少对该错误选项的解释");
    }
    for (const id of Object.keys(answer.why_not)) {
      if (!causes.includes(id) || id === answer.cause) add(`answer.why_not.${id}`, "只能解释存在的错误选项");
    }
    if (Math.abs(Object.values(c.scoring).reduce((a, b) => a + b, 0) - 100) > 1e-6) add("scoring", "四项权重之和必须为 100");
    if (answer.evidence.length > c.budget) add("answer.evidence", "关键证据数量超过了测量步数预算");
    answer.evidence.forEach((e, i) => {
      const problem = evidenceProblem(e);
      if (problem) add(`answer.evidence[${i}]`, problem);
    });
    const shown = [c.title, c.symptom, ...c.facts];
    for (const o of c.options.causes) {
      if (o.id === answer.cause && shown.some((text) => text.includes(o.text))) {
        add("options.causes", "正确根因的原文出现在提交前可见的文本中");
      }
    }

    function evidenceProblem(e) {
      if (!has(inst, e.instrument)) return "该病例没有提供这种仪器";
      if (e.instrument === "thermal") {
        return firstHazard(c, { instrument: "thermal" }) ? "该测量会触发危险规则" : null;
      }
      if (e.instrument === "psu") {
        const limits = inst.psu.limits.map((s) => s.amps);
        if (has(e, "limit") && !limits.includes(e.limit)) return "limit 不是已定义的限流档位";
        const usable = has(e, "limit") ? [e.limit] : limits;
        return usable.every((limit) => firstHazard(c, { instrument: "psu", limit })) ? "该测量会触发危险规则" : null;
      }
      const { node, ref } = e;
      if (!nodes.has(node) || !nodes.has(ref) || node === ref) return "需要提供两个不同且存在的节点 node / ref";
      if (e.instrument === "dmm") {
        if (!e.mode) return "万用表证据必须指定 mode";
        const sameGroup = group.has(node) && group.get(node) === group.get(ref);
        if (!(e.mode === "dcv" ? sameGroup : pairs.has(pairKey(node, ref)))) return "对应的万用表读数没有定义";
        return firstHazard(c, { instrument: "dmm", mode: e.mode, node, ref }) ? "该测量会触发危险规则" : null;
      }
      if (!waves.has(`${node}|${ref}`)) return "对应的示波器波形没有定义";
      const probes = (e.probes || scope.probes).filter((p) => scope.probes.includes(p));
      return probes.some((p) => usableProbe(p, node, ref)) ? null : "没有可用探头能安全取得该证据";
    }

    return issues;
  }

  function validate(caseData) {
    const issues = [];
    check(DebugER.SCHEMA.root, caseData, "", issues);
    return issues.length ? issues : semantics(caseData);
  }

  return { validate, firstHazard, pairKey, componentPins };
})();
