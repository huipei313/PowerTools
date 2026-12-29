/*
 * 拓扑模型：每个拓扑返回统一的平均小信号状态空间
 *   x' = A x + Bd·d + Bo·io + Bg·vg
 *   vo  = C x + Dd·d + Do·io + Dg·vg
 *   iin = Ci x + Did·d + Dio·io + Dig·vg
 * 新增拓扑只需调用 LP.topologies.register(id, fn)。
 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};
  const { C } = LP.math;
  const registry = {};

  function requirePositive(p, keys) {
    for (const k of keys) if (!(p[k] > 0)) throw new Error('参数 ' + k + ' 必须大于 0');
  }

  /**
   * 统一开关单元（CCM 电压模平均模型，含电感回路电阻 rL 与电容 ESR rC）
   *   L·diL/dt = μ1·vg − rL·iL − μ2·n·voff
   *   C·dvC/dt = μ2·n·iL − io − vo/R
   * s1/s2 为 μ1/μ2 对占空比的导数（1/0、0/−1、1/−1）。
   */
  function switchingCell(p, s1, s2, n) {
    requirePositive(p, ['Vin', 'Vout', 'Iout', 'L', 'Co', 'fsw', 'Vm']);
    const Vg = p.Vin, Vo = p.Vout, Io = p.Iout, L = p.L, Co = p.Co;
    const rL = Math.max(0, p.rL || 0), rC = Math.max(0, p.rC || 0);
    const R = Vo / Io, kap = R / (R + rC);
    let D;
    if (s2 === 0) {
      D = (Vo + Io * rL) / Vg;
      if (D >= 1) throw new Error('输入电压不足：Buck 需要 Vin > Vout');
    } else {
      const a = (s1 ? Vg : 0) + n * kap * Vo, b = Vg - n * kap * rC * Io, c = rL * Io / n;
      const disc = b * b - 4 * a * c;
      if (disc < 0) throw new Error('寄生电阻过大，无法建立该输出电压');
      const q = (b + Math.sqrt(disc)) / (2 * a);
      // ESR 压降超过输入电压时方程只剩 D ≥ 1 的非物理解（电感电流为负或无穷）。
      if (!(q > 0)) throw new Error('寄生电阻过大，占空比将达到 100%');
      D = 1 - q;
      if (!(D > 0)) throw new Error('该升压拓扑需要 Vout > Vin');
    }
    const m1 = s1 ? D : 1, m2 = s2 ? 1 - D : 1;
    const IL = Io / (m2 * n), Voff = kap * (Vo + rC * n * IL);
    const Dd = kap * rC * s2 * n * IL;
    const dIL = (s2 === 0 ? (Vg - Vo) : Vg) * D / (L * p.fsw);
    return {
      A: [[-(rL + m2 * n * n * kap * rC) / L, -m2 * n * kap / L], [m2 * n * kap / Co, -1 / ((R + rC) * Co)]],
      Bd: [(s1 * Vg - s2 * n * Voff) / L, s2 * n * IL * kap / Co],
      Bo: [m2 * n * kap * rC / L, -kap / Co],
      Bg: [m1 / L, 0],
      C: [kap * rC * m2 * n, kap], Dd, Do: -kap * rC, Dg: 0,
      Ci: [m1, 0], Did: s1 * IL, Dio: 0, Dig: 0,
      Fm: 1 / p.Vm,
      op: { D, IL, R, Vo, Io, Vg, Iin: m1 * IL, dIL, ccm: IL > dIL / 2, fsw: p.fsw },
      warnings: IL > dIL / 2 ? [] : ['电感电流已进入 DCM，CCM 平均模型在此工况不成立'],
    };
  }

  function register(id, fn) { registry[id] = fn; }

  register('buck', (p) => switchingCell(p, 1, 0, 1));
  register('boost', (p) => switchingCell(p, 0, -1, 1));

  function fsbbMode(p) {
    if (p.mode && p.mode !== 'auto') return p.mode;
    const r = p.Vin / p.Vout, band = p.band === undefined ? 0.1 : p.band;
    return r > 1 + band ? 'buck' : r < 1 - band ? 'boost' : 'buckboost';
  }
  register('fsbb', (p) => {
    const mode = fsbbMode(p);
    const m = mode === 'buck' ? switchingCell(p, 1, 0, 1)
      : mode === 'boost' ? switchingCell(p, 0, -1, 1) : switchingCell(p, 1, -1, 1);
    m.op.mode = mode;
    return m;
  });

  register('flyback', (p) => {
    requirePositive(p, ['n']);
    const m = switchingCell(p, 1, -1, p.n);
    if (p.opto) m.outputPole = { w: 2 * Math.PI * p.fOpto, gain: p.optoGain === undefined ? 1 : p.optoGain };
    return m;
  });

  // ---------- LLC（基波近似 FHA） ----------
  const llc = {
    /** 归一化增益 M(fn, Q, Ln)，Ln = Lm/Lr，fn = f/fr。 */
    gain(fn, Q, Ln) {
      const a = (Ln + 1) * fn * fn - 1, b = (fn * fn - 1) * fn * Q * Ln;
      return Ln * fn * fn / Math.hypot(a, b);
    },
    /** 输入阻抗（以 Z0 归一化）。 */
    zin(fn, Q, Ln) {
      const x = Ln * fn * Q, d = 1 + x * x;
      return [Ln * fn * x / d, fn - 1 / fn + Ln * fn / d];
    },
    /** 感性/容性分界处的 Q；fn ≥ 1 恒感性返回 Infinity，返回 NaN 表示任意负载均为容性。 */
    boundaryQ(fn, Ln) {
      if (fn >= 1) return Infinity;
      const v = Ln * fn * fn / (1 - fn * fn) - 1;
      return v > 0 ? Math.sqrt(v) / (Ln * fn) : NaN;
    },
    tank(p, R) {
      const Rac = 8 * p.n * p.n * R / (Math.PI * Math.PI), Z0 = Math.sqrt(p.Lr / p.Cr);
      return { fr: 1 / (2 * Math.PI * Math.sqrt(p.Lr * p.Cr)), Z0, Rac, Q: Z0 / Rac, Ln: p.Lm / p.Lr };
    },
    /** 在增益峰值右侧求满足 Mreq 的归一化频率，无解返回 null。 */
    solve(Mreq, Q, Ln) {
      let best = 0, fp = 1;
      for (let f = 0.9 / Math.sqrt(1 + Ln); f < 1.3; f *= 1.002) {
        const m = llc.gain(f, Q, Ln);
        if (m > best) { best = m; fp = f; }
      }
      let lo = fp, hi = 6;
      if (Mreq > best || Mreq < llc.gain(hi, Q, Ln)) return null;
      for (let i = 0; i < 80; i++) {
        const mid = 0.5 * (lo + hi);
        if (llc.gain(mid, Q, Ln) > Mreq) lo = mid; else hi = mid;
      }
      return 0.5 * (lo + hi);
    },
  };

  register('llc', (p) => {
    requirePositive(p, ['Vin', 'Vout', 'Iout', 'n', 'Lr', 'Cr', 'Lm', 'Co', 'Kvco', 'fsw']);
    const kb = p.bridge === 'full' ? 1 : 0.5, R = p.Vout / p.Iout, g = kb * p.Vin / p.n;
    const t = llc.tank(p, R), warnings = [];
    let f = p.fsw;
    if (p.fsMode !== 'manual') {
      const fn = llc.solve(p.Vout / g, t.Q, t.Ln);
      if (fn === null) throw new Error('LLC 增益不足或过高：在感性区内找不到满足 Vout 的开关频率');
      f = fn * t.fr;
    }
    const V = (ff, RR) => g * llc.gain(ff / t.fr, llc.tank(p, RR).Q, t.Ln);
    const Vo = V(f, R), Ir = Vo / R, hf = f * 1e-5, hR = R * 1e-5;
    const dVdf = (V(f + hf, R) - V(f - hf, R)) / (2 * hf);
    const dVdR = (V(f, R + hR) - V(f, R - hR)) / (2 * hR);
    // 输出电压对负载的相对灵敏度，理论上在 [0, 1)；恰在 fr/√(1+Ln) 时趋于 1（恒流源），须防差分噪声越过 1 而变号。
    const sens = Math.min(1 - 1e-9, Math.max(0, dVdR * R / Vo)), ro = R * sens / (1 - sens);
    const af = dVdf * (R + ro) / R, rs = ro + Math.max(1e-6, p.rW || 0);
    const rC = Math.max(0, p.rC || 0), Co = p.Co, Vg = p.Vin;
    // ir = (af·f + (Vo/Vg)·vg − vo)/rs；vo = vC + rC·(ir − io − vo/R)
    const den = 1 + rC / rs + rC / R, av = Vo / Vg;
    const c = 1 / den, dd = rC * af / rs / den, dg = rC * av / rs / den, dOut = -rC / den;
    const ic = (x, u) => (u - x) / rs - x / R;
    const Iin = Vo * Ir / Vg;
    const zi = llc.zin(f / t.fr, t.Q, t.Ln), inductive = zi[1] > 0;
    const Imag = p.n * Vo / (4 * p.Lm * f), qAvail = Imag * (p.tDead || 0), qNeed = 2 * (p.Coss || 0) * Vg;
    if (!inductive) warnings.push('工作点位于容性区：失去 ZVS，且频率-增益斜率可能反号');
    else if (qAvail < qNeed) warnings.push('感性区但励磁电流不足以在死区内完成 ZVS');
    return {
      A: [[ic(c, 0) / Co]],
      Bd: [ic(dd, af) / Co], Bo: [(ic(dOut, 0) - 1) / Co], Bg: [ic(dg, av) / Co],
      C: [c], Dd: dd, Do: dOut, Dg: dg,
      Ci: [(Ir * c - Vo * c / rs) / Vg],
      Did: (Ir * dd + Vo * (af - dd) / rs) / Vg,
      Dio: (Ir * dOut - Vo * dOut / rs) / Vg,
      Dig: (Ir * dg + Vo * (av - dg) / rs - Iin) / Vg,
      Fm: -p.Kvco,
      op: {
        R, Vo, Io: Ir, Vg, Iin, fsw: f, ccm: true,
        fr: t.fr, fn: f / t.fr, Q: t.Q, Ln: t.Ln, M: Vo / g, g, Mreq: p.Vout / g,
        inductive, zinPhase: C.arg(zi) * 180 / Math.PI, Imag, zvs: inductive && qAvail >= qNeed, ro, dVdf,
      },
      warnings,
    };
  });

  function build(type, params) {
    const fn = registry[type];
    if (!fn) throw new Error('未知拓扑：' + type);
    return fn(params);
  }

  /** 忽略寄生时的教科书 RHPZ（Hz），无 RHPZ 返回 null。 */
  function idealRhpz(type, p, op) {
    const mode = type === 'fsbb' ? op.mode : type;
    const d1 = 1 - op.D;
    if (mode === 'boost') return d1 * d1 * op.R / (2 * Math.PI * p.L);
    if (mode === 'buckboost') return d1 * d1 * op.R / (2 * Math.PI * p.L * op.D);
    if (mode === 'flyback') return d1 * d1 * op.R * p.n * p.n / (2 * Math.PI * p.L * op.D);
    return null;
  }

  LP.topologies = { register, build, llc, idealRhpz, ids: () => Object.keys(registry) };
})(typeof window !== 'undefined' ? window : globalThis);
