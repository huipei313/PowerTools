// 与界面无关的推理规则：测量、危险判定、计分。不含任何具体病例的参数。
window.DebugER = window.DebugER || {};

DebugER.Seal = {
  close(value) {
    const bytes = new TextEncoder().encode(JSON.stringify(value));
    return btoa(Array.from(bytes, (b) => String.fromCharCode(b)).join(""));
  },
  open(text) {
    return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(text), (c) => c.charCodeAt(0))));
  },
  sealCase(full) {
    const { answer, ...rest } = full;
    return { ...rest, sealed: DebugER.Seal.close(answer) };
  },
};

DebugER.Engine = (function () {
  "use strict";

  const { firstHazard, pairKey } = DebugER.Rules;
  const PASS_SCORE = 65;
  const GRADES = [[90, "S"], [78, "A"], [PASS_SCORE, "B"], [50, "C"], [0, "D"]];
  const CONTINUITY_OHMS = 40;

  class Session {
    constructor(caseData) {
      this.case = caseData;
      this.used = 0;
      this.penalty = 0;
      this.log = [];
      this.hazards = [];
      this.result = null;
      this.nodes = new Map(caseData.topology.nodes.map((n) => [n.id, n]));
      this.seen = new Map();
    }

    get left() {
      return Math.max(0, this.case.budget - this.used);
    }

    static key(a) {
      if (a.instrument === "dmm") return `dmm|${a.mode}|${pairKey(a.node, a.ref)}`;
      if (a.instrument === "scope") return `scope|${a.probe}|${a.node}|${a.ref}`;
      if (a.instrument === "psu") return `psu|${a.limit}`;
      return "thermal";
    }

    isRepeat(action) {
      return this.seen.has(Session.key(action));
    }

    // status: ok | cached | hazard | shorted | nodata | invalid | exhausted
    measure(action) {
      if (this.result) return { status: "invalid", message: "诊断已提交，不能继续测量。" };
      const twoPoint = action.instrument === "dmm" || action.instrument === "scope";
      if (twoPoint && (!this.nodes.has(action.node) || !this.nodes.has(action.ref))) {
        return { status: "invalid", message: "请先选好两个测试点。" };
      }
      if (twoPoint && action.node === action.ref) return { status: "invalid", message: "两支表笔接在同一个节点上了。" };

      if (this.isRepeat(action)) return { status: "cached", view: this.read(action) };
      if (this.left <= 0) return { status: "exhausted", message: "测量步数已用完，请根据现有证据提交诊断。" };

      const hazard = firstHazard(this.case, action);
      if (hazard) {
        this.spend(1 + hazard.steps);
        this.penalty += hazard.score;
        this.hazards.push(hazard);
        this.log.push({ action, status: "hazard", hazard });
        return { status: "hazard", hazard };
      }
      if (action.instrument === "scope" && this.isEarthed(action.probe) && !this.nodes.get(action.ref).ground) {
        this.spend(1);
        this.log.push({ action, status: "shorted" });
        return { status: "shorted", message: "普通探头的地线就是大地。这个节点不是地，信号被短接，波形没有意义。" };
      }
      const view = this.read(action);
      if (!view) {
        const advice = action.instrument === "scope" ? "波形，请换参考点，或对调两端再试" : "读数，请换测试点或档位";
        return { status: "nodata", message: `本病例没有提供这两点之间的${advice}。本次不计步。` };
      }
      this.spend(1);
      this.seen.set(Session.key(action), action);
      this.log.push({ action, status: "ok", view });
      return { status: "ok", view };
    }

    spend(steps) {
      this.used = Math.min(this.case.budget, this.used + steps);
    }

    isEarthed(probe) {
      return DebugER.SCHEMA.earthed_probes.includes(probe);
    }

    read(a) {
      const inst = this.case.instruments;
      if (!inst[a.instrument]) return null;
      if (a.instrument === "thermal") return { kind: "thermal", ...inst.thermal };
      if (a.instrument === "psu") {
        const step = inst.psu.limits.find((s) => s.amps === a.limit);
        return step ? { kind: "psu", set: inst.psu.voltage, ...step } : null;
      }
      if (a.instrument === "scope") return this.readScope(a);
      if (a.mode === "dcv") {
        const v = this.potential(a.node, a.ref);
        return v && { kind: "dmm", mode: "dcv", ...v };
      }
      const pair = (inst.dmm.ohm || []).find((p) => pairKey(p.a, p.b) === pairKey(a.node, a.ref));
      if (!pair) return null;
      return { kind: "dmm", mode: a.mode, value: pair.ohms, beep: pair.ohms !== null && pair.ohms < CONTINUITY_OHMS };
    }

    potential(node, ref) {
      const groups = (this.case.instruments.dmm || {}).dcv || [];
      const inGroup = (g, id) => g.ref === id || Object.hasOwn(g.values, id);
      const g = groups.find((x) => inGroup(x, node) && inGroup(x, ref));
      if (!g) return null;
      const level = (id) => (id === g.ref ? 0 : g.values[id]);
      const jitter = (id) => (g.jitter && Object.hasOwn(g.jitter, id) ? g.jitter[id] : 0);
      return { value: level(node) - level(ref), jitter: Math.max(jitter(node), jitter(ref)) };
    }

    readScope(a) {
      const waves = this.case.instruments.scope.waves;
      const view = { kind: "scope", probe: a.probe };
      const found = waves.find((w) => w.node === a.node && w.ground === a.ref);
      if (found) return { ...view, wave: found.wave, window: found.window, trigger: found.trigger };
      // 只有两端都是静态节点才能用直流电位代替波形，否则会把动态节点误显示成平线
      if (waves.some((w) => [w.node, w.ground].includes(a.node) || w.node === a.ref)) return null;
      const v = this.potential(a.node, a.ref);
      if (!v || v.jitter) return null;
      return { ...view, wave: { type: "dc", level: v.value, noise: 0.004 }, window: 1e-3 };
    }

    collected(e) {
      return this.log.some(({ status, action: a }) => {
        if (status !== "ok" || a.instrument !== e.instrument) return false;
        if (e.instrument === "thermal") return true;
        if (e.instrument === "psu") return !e.limit || e.limit === a.limit;
        if (e.instrument === "dmm") return a.mode === e.mode && pairKey(a.node, a.ref) === pairKey(e.node, e.ref);
        return a.node === e.node && a.ref === e.ref && (!e.probes || e.probes.includes(a.probe));
      });
    }

    nextHintEvidence() {
      const answer = DebugER.Seal.open(this.case.sealed);
      return (answer.evidence || []).find((e) => !this.collected(e)) || null;
    }

    submit({ cause, fixes }) {
      if (this.result) return this.result;
      const answer = DebugER.Seal.open(this.case.sealed);
      const w = this.case.scoring;
      const causeOk = cause === answer.cause;
      const right = fixes.filter((id) => answer.fixes.includes(id)).length;
      const fixRatio = Math.max(0, (2 * right - fixes.length) / answer.fixes.length);
      const evidence = answer.evidence.map((e) => ({ ...e, hit: this.collected(e) }));
      const evidenceRatio = evidence.filter((e) => e.hit).length / evidence.length;
      const spare = this.case.budget - evidence.length;
      const thrift = spare > 0 ? Math.min(1, this.left / spare) : 1;
      const parts = [
        { label: "根因判断", got: causeOk ? w.cause : 0, max: w.cause },
        { label: "整改措施", got: w.fix * fixRatio, max: w.fix },
        { label: "关键证据", got: w.evidence * evidenceRatio, max: w.evidence },
        // 没有证据的“省步数”只是猜测，所以效率分随证据比例折算
        { label: "测量效率", got: causeOk ? w.efficiency * thrift * evidenceRatio : 0, max: w.efficiency },
      ];
      const raw = parts.reduce((sum, p) => sum + p.got, 0) - this.penalty;
      const score = Math.round(Math.min(100, Math.max(0, raw)));
      this.result = {
        cause, fixes, causeOk, parts, evidence, answer, score,
        penalty: this.penalty,
        grade: GRADES.find(([floor]) => score >= floor)[1],
        passed: causeOk && score >= PASS_SCORE,
        flawless: causeOk && fixRatio === 1,
      };
      return this.result;
    }
  }

  return { Session, PASS_SCORE };
})();
