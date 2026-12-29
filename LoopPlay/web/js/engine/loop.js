/*
 * 环路装配与分析：拓扑 + 可选输入滤波器 + 补偿器（模拟/数字）→ Bode、裕量、零极点、阶跃响应、Middlebrook。
 * 稳定性结论一律取自闭环极点，PM/GM 仅作为裕量显示。
 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};
  const M = LP.math, { C } = M, Comp = LP.compensator;
  const TWO_PI = 2 * Math.PI, DEG = 180 / Math.PI;

  // ---------- 频响：每个因子返回 [ln|G|, 连续相位(rad)] ----------
  function evalS(g, w) {
    if (g.k === 0) return [-Infinity, 0];
    let ln = Math.log(Math.abs(g.k)), ph = 0, flips = g.k < 0 ? 1 : 0;
    const acc = (r, s) => {
      ln += s * Math.log(Math.hypot(r[0], w - r[1]) || 1e-300);
      if (r[0] > 0) { flips++; ph += s * Math.atan2(r[1] - w, r[0]); } else ph += s * Math.atan2(w - r[1], -r[0]);
    };
    for (const z of g.zeros) acc(z, 1);
    for (const p of g.poles) acc(p, -1);
    return [ln, ph - (flips % 2 ? Math.PI : 0)];
  }

  function evalZ(g, w, Ts) {
    if (g.k === 0) return [-Infinity, 0];
    const th = w * Ts, c = Math.cos(th), s = Math.sin(th);
    let ln = Math.log(Math.abs(g.k)), ph = 0, flips = g.k < 0 ? 1 : 0;
    const acc = (r, sg) => {
      ln += sg * Math.log(Math.hypot(c - r[0], s - r[1]) || 1e-300);
      const m2 = r[0] * r[0] + r[1] * r[1];
      if (m2 <= 1 + 1e-12) {
        ph += sg * (th + Math.atan2(r[0] * s - r[1] * c, 1 - (r[0] * c + r[1] * s)));
      } else {
        ph += sg * Math.atan2(-(s * r[0] - c * r[1]) / m2, 1 - (c * r[0] + s * r[1]) / m2);
        if (r[1] === 0) { if (r[0] > 0) flips++; } else ph += sg * Math.atan2(-r[1], -r[0]);
      }
    };
    for (const z of g.zeros) acc(z, 1);
    for (const p of g.poles) acc(p, -1);
    return [ln, ph - (flips % 2 ? Math.PI : 0)];
  }

  /** 零阶保持的连续等效，仅用于估算闭环输入阻抗。 */
  function evalZoh(w, Ts) {
    const x = w * Ts / 2;
    return [Math.log(Math.abs(Math.sin(x) / x) || 1e-300), -x];
  }

  // ---------- 输入滤波器（1 级 = 二阶 LC，2 级 = 四阶 LC，末级可选 Rd-Cd 并联阻尼） ----------
  function buildFilter(f) {
    const secs = [[f.L1, f.C1, f.r1 || 0]];
    if (Number(f.stages) === 2) secs.push([f.L2, f.C2, f.r2 || 0]);
    for (const s of secs) if (!(s[0] > 0 && s[1] > 0)) throw new Error('输入滤波器 L/C 必须大于 0');
    const N = secs.length, damp = !!f.damping, n = 2 * N + (damp ? 1 : 0);
    const A = M.zeros(n, n), B = new Array(n).fill(0), S = new Array(n).fill(0);
    secs.forEach(([L, Cf, r], i) => {
      const il = 2 * i, vc = il + 1;
      A[il][il] = -r / L; A[il][vc] = -1 / L;
      if (i > 0) A[il][vc - 2] = 1 / L;
      A[vc][il] = 1 / Cf;
      if (i < N - 1) A[vc][il + 2] = -1 / Cf;
    });
    const out = 2 * N - 1, Cl = secs[N - 1][1];
    B[out] = -1 / Cl; S[out] = 1;
    if (damp) {
      if (!(f.Rd > 0 && f.Cd > 0)) throw new Error('阻尼支路 Rd/Cd 必须大于 0');
      A[out][out] -= 1 / (f.Rd * Cl); A[out][n - 1] = 1 / (f.Rd * Cl);
      A[n - 1][out] = 1 / (f.Rd * f.Cd); A[n - 1][n - 1] = -1 / (f.Rd * f.Cd);
    }
    return { A, B, S, n };
  }

  /** 把滤波器并入变换器状态空间，消去 vg / iin 端口。 */
  function attachFilter(p, f) {
    const nc = p.A.length, n = nc + f.n, A = M.zeros(n, n), Bd = [], Bo = [];
    for (let i = 0; i < nc; i++) {
      for (let j = 0; j < nc; j++) A[i][j] = p.A[i][j];
      for (let j = 0; j < f.n; j++) A[i][nc + j] = p.Bg[i] * f.S[j];
      Bd.push(p.Bd[i]); Bo.push(p.Bo[i]);
    }
    for (let i = 0; i < f.n; i++) {
      for (let j = 0; j < nc; j++) A[nc + i][j] = f.B[i] * p.Ci[j];
      for (let j = 0; j < f.n; j++) A[nc + i][nc + j] = f.A[i][j] + f.B[i] * p.Dig * f.S[j];
      Bd.push(f.B[i] * p.Did); Bo.push(f.B[i] * p.Dio);
    }
    return { A, Bd, Bo, C: p.C.concat(f.S.map((v) => v * p.Dg)), Dd: p.Dd, Do: p.Do };
  }

  // ---------- 自定义对象 ----------
  function parseRoots(text) {
    const src = String(text || '').replace(/\s*(±|\+\/-)\s*/g, '±').trim();
    if (!src) return [];
    const num = '(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][+-]?\\d+)?', out = [];
    const re = new RegExp('^([+-]?' + num + ')?(?:([+\\-±])(' + num + ')?[ij])?$');
    for (const tok of src.split(/[\s,;，；]+/)) {
      const m = re.exec(tok);
      if (!tok) continue;
      if (!m || (m[1] === undefined && !m[2])) throw new Error('无法解析零极点：' + tok);
      const a = m[1] === undefined ? 0 : Number(m[1]);
      if (!m[2]) { out.push([a, 0]); continue; }
      const b = m[3] === undefined ? 1 : Number(m[3]);
      if (m[2] === '±') out.push([a, b], [a, -b]); else out.push([a, m[2] === '-' ? -b : b]);
    }
    const left = out.filter((r) => r[1] !== 0);
    while (left.length) {
      const r = left.pop(), i = left.findIndex((q) => Math.abs(q[0] - r[0]) + Math.abs(q[1] + r[1]) <= 1e-9 * C.abs(r));
      if (i < 0) throw new Error('复数零极点必须成共轭对出现（可写作 a±bj）');
      left.splice(i, 1);
    }
    return out;
  }

  function parseCoeffs(text) {
    const v = String(text || '').split(/[\s,;，；]+/).filter(Boolean).map(Number);
    if (!v.length || v.some((x) => !isFinite(x))) throw new Error('多项式系数需为以逗号或空格分隔的数字（降幂）');
    return v.reverse();
  }

  const MAX_ORDER = 10, ORDER_ERROR = '阶次上限为 ' + MAX_ORDER;
  function buildCustom(p) {
    const discrete = p.domain === 'z';
    let zpk;
    if (p.input === 'zpk') {
      zpk = { k: Number(p.gain), zeros: parseRoots(p.zeros), poles: parseRoots(p.poles) };
      if (zpk.poles.length > MAX_ORDER) throw new Error(ORDER_ERROR);
    } else {
      const num = M.polyTrim(parseCoeffs(p.num), 0), den = M.polyTrim(parseCoeffs(p.den), 0);
      if (den.every((v) => v === 0)) throw new Error('分母不能为 0');
      if (Math.max(num.length, den.length) > MAX_ORDER + 1) throw new Error(ORDER_ERROR);
      zpk = { k: num[num.length - 1] / den[den.length - 1], zeros: M.polyRoots(num), poles: M.polyRoots(den) };
    }
    if (!isFinite(zpk.k) || zpk.k === 0) throw new Error('传递函数增益必须为非零有限值');
    if (zpk.zeros.length > zpk.poles.length) throw new Error('传递函数非正则：零点数多于极点数');
    if (discrete && !(p.fs > 0)) throw new Error('Z 域对象需要采样频率 fs');
    const ss = M.tfToSS(M.polyFromRoots(zpk.zeros, zpk.k), M.polyFromRoots(zpk.poles), discrete);
    return { zpk, ss, discrete, fs: p.fs };
  }

  // ---------- 采样对象 ----------
  /**
   * 连续对象 + ZOH + 分数拍延迟的精确离散化：x⁺ = Φx + Gold·u[旧] + Gnew·u[新]，采样时刻看到的是旧 u。
   * 零极点在 δ = (z−1)/Ts 域求解，避免高采样率下全部挤在 z = 1 附近而丢失精度。
   */
  function samplePlant(sys) {
    const p = sys.plant, n = p.A.length, Ts = sys.Ts, total = sys.Td / Ts;
    const d = Math.floor(total + 1e-9), frac = Math.max(0, total - d);
    const B = p.Bd.map((v, i) => [v, p.Bo[i]]);
    const seg1 = frac > 1e-9 ? M.discretize(p.A, B, frac * Ts) : null, seg2 = M.discretize(p.A, B, (1 - (seg1 ? frac : 0)) * Ts);
    const Phi = seg1 ? M.matMul(seg2.Phi, seg1.Phi) : seg2.Phi;
    const Gold = seg1 ? M.matVec(seg2.Phi, seg1.Gam.map((r) => r[0])) : p.Bd.map(() => 0), Gnew = seg2.Gam.map((r) => r[0]);
    let A = Phi.map((r, i) => r.map((v, j) => (v - (i === j ? 1 : 0)) / Ts)), b = Gnew.map((v) => v / Ts), c = p.Cy;
    if (seg1 || p.Dyu !== 0) {
      A = A.map((r, i) => r.concat(Gold[i] / Ts)).concat([new Array(n).fill(0).concat(-1 / Ts)]);
      b = b.concat(1 / Ts); c = c.concat(p.Dyu);
    }
    const g = M.ssZeros(A, b, c, 0), poles = M.eigenvalues(A), toZ = (r) => [1 + r[0] * Ts, r[1] * Ts];
    return { d, frac, seg1, seg2, Phi, Gold, Gnew, G: { k: g.k * Math.pow(Ts, poles.length - g.zeros.length), zeros: g.zeros.map(toZ), poles: poles.map(toZ) } };
  }

  // ---------- 装配 ----------
  function assemble(cfg) {
    const comp = Comp.build(cfg.compensator), warnings = [];
    const dig = cfg.digital || {}, H = cfg.sensor && cfg.sensor.H !== undefined ? cfg.sensor.H : 1;
    const sys = { cfg, comp, H, warnings, op: null, conv: null };
    let pl;
    if (cfg.topology.type === 'custom') {
      const cu = buildCustom(cfg.topology.params), n = cu.ss.A.length;
      pl = { A: cu.ss.A, Bd: cu.ss.B, Bo: new Array(n).fill(0), C: cu.ss.C, Dd: cu.ss.D, Do: 1 };
      sys.custom = cu;
      sys.digital = cu.discrete || !!dig.enabled;
      sys.fs = cu.discrete ? cu.fs : dig.fs;
    } else {
      const conv = LP.topologies.build(cfg.topology.type, cfg.topology.params);
      sys.conv = conv; sys.op = conv.op; warnings.push(...conv.warnings);
      sys.digital = !!dig.enabled; sys.fs = dig.fs;
      if (cfg.filter && cfg.filter.enabled) {
        sys.filter = buildFilter(cfg.filter);
        pl = attachFilter(conv, sys.filter);
      } else pl = conv;
      pl = Object.assign({}, pl, { Bd: pl.Bd.map((v) => v * conv.Fm), Dd: pl.Dd * conv.Fm });
    }
    if (sys.digital && !(sys.fs > 0)) throw new Error('采样频率必须大于 0');
    sys.Ts = sys.digital ? 1 / sys.fs : 0;
    const delayS = Math.max(0, dig.delay || 0);
    sys.Td = sys.digital ? delayS * sys.Ts : Math.max(0, cfg.analogDelay || 0);
    if (sys.custom && sys.custom.discrete) {
      sys.Td = dig.enabled ? Math.round(delayS) * sys.Ts : 0;
      if (dig.enabled && Math.abs(delayS - Math.round(delayS)) > 1e-9) warnings.push('Z 域对象只支持整拍延迟，已按 ' + Math.round(delayS) + ' 拍计算');
    }
    if (sys.digital && sys.op && sys.fs > 2.001 * sys.op.fsw) warnings.push('采样频率超过开关频率的 2 倍：实际 PWM 每周期最多更新两次占空比，结果偏乐观');

    // 测量输出 y = H·vo，可再经过一阶输出极点（例如光耦）
    let A = pl.A.map((r) => r.slice()), Bd = pl.Bd.slice(), Bo = pl.Bo.slice(), Cv = pl.C.slice();
    let Cy = pl.C.map((v) => v * H), Dyu = pl.Dd * H, Dyo = pl.Do * H;
    const op = sys.conv && sys.conv.outputPole;
    if (op) {
      if (!(op.w > 0)) throw new Error('光耦极点频率必须大于 0');
      A = A.map((r) => r.concat(0));
      A.push(Cy.map((v) => v * op.w).concat(-op.w));
      Bd.push(Dyu * op.w); Bo.push(Dyo * op.w); Cv.push(0);
      Cy = new Array(A.length - 1).fill(0).concat(op.gain); Dyu = 0; Dyo = 0;
    }
    sys.plant = { A, Bd, Bo, Cv, Dvu: pl.Dd, Dvo: pl.Do, Cy, Dyu, Dyo };

    if (sys.custom) sys.G = { k: sys.custom.zpk.k * H, zeros: sys.custom.zpk.zeros, poles: sys.custom.zpk.poles };
    else {
      const z = M.ssZeros(A, Bd, Cy, Dyu);
      sys.G = { k: z.k, zeros: z.zeros, poles: M.eigenvalues(A) };
    }
    sys.ctrl = sys.digital ? Comp.digitize(comp, sys.Ts) : comp;
    sys.K = Comp.toZpk(sys.ctrl);
    sys.Kanalog = Comp.toZpk(comp);
    if (sys.digital && !discretePlant(sys)) sys.sampled = samplePlant(sys);
    return sys;
  }

  const discretePlant = (sys) => !!(sys.custom && sys.custom.discrete);
  /** 恰在直流（s = 0 或 z = 1）处的根数。 */
  const countDc = (roots, z) => roots.filter((r) => r[0] === (z ? 1 : 0) && r[1] === 0).length;

  /** 控制器的连续等效频响（数字控制含 ZOH 与延迟，不含混叠）。 */
  function evalControl(sys, w) {
    const a = sys.digital ? evalZ(sys.K, w, sys.Ts) : evalS(sys.K, w);
    let ln = a[0], ph = a[1] - w * sys.Td;
    if (sys.digital && !discretePlant(sys)) { const h = evalZoh(w, sys.Ts); ln += h[0]; ph += h[1]; }
    return [ln, ph];
  }

  /** 开环频响。数字环为采样时刻看到的 L(e^jωTs)，已含混叠，与闭环极点出自同一模型。 */
  function evalLoop(sys, f) {
    const w = TWO_PI * f, q = sys.sampled;
    const k = q ? evalZ(sys.K, w, sys.Ts) : evalControl(sys, w);
    const g = q ? evalZ(q.G, w, sys.Ts) : discretePlant(sys) ? evalZ(sys.G, w, sys.Ts) : evalS(sys.G, w);
    return [k[0] + g[0], k[1] + g[1] - (q ? w * q.d * sys.Ts : 0)];
  }

  // ---------- 频率网格 ----------
  function freqRange(sys) {
    let lo = 10, hi;
    if (sys.custom) {
      const s2f = (r) => C.abs(r) / TWO_PI;
      const z2f = (r) => { const m = C.abs(r); return m > 0 ? Math.hypot(Math.log(m), C.arg(r)) * sys.fs / TWO_PI : 0; };
      const roots = sys.G.poles.concat(sys.G.zeros).map(discretePlant(sys) ? z2f : s2f)
        .concat(sys.Kanalog.poles.concat(sys.Kanalog.zeros).map(s2f)).filter((v) => v > 1e-9);
      lo = roots.length ? Math.min(...roots) / 100 : 0.01;
      hi = roots.length ? Math.max(...roots) * 100 : 1000;
    } else hi = sys.op.fsw;
    if (sys.digital) hi = sys.fs / 2 * 0.9999;
    if (lo > hi / 100) lo = hi / 1000;
    return [lo, hi];
  }

  function makeGrid(sys, N) {
    const [lo, hi] = freqRange(sys), g = [], r = Math.log(hi / lo) / (N - 1);
    for (let i = 0; i < N; i++) g.push(lo * Math.exp(r * i));
    if (!discretePlant(sys)) {
      for (const p of sys.G.poles.concat(sys.G.zeros)) {
        const m = C.abs(p), z = Math.abs(p[0]) / m;
        if (p[1] > 0 && z < 0.3) for (const k of [-3, -1, -0.3, 0, 0.3, 1, 3]) {
          const f = p[1] / TWO_PI * (1 + k * Math.max(z, 1e-4));
          if (f > lo && f < hi) g.push(f);
        }
      }
      g.sort((a, b) => a - b);
    }
    return g;
  }

  // ---------- 裕量 ----------
  /**
   * 稳定环路的 GM 有两个方向：gm 为增益还能升高多少，gmLow 为还能降低多少（仅条件稳定时有限）。
   * 稳定环路的 PM 是各穿越点到最近一条 −180°（±360° 等价）的最小距离；不稳定环路为 180° + 相位的最小值。
   * 频带端点（直流、fs/2，以及分子分母同阶自定义对象的无穷远频率）处环路为实数，恰为负时同样是失稳边界。
   * 不稳定环路的 gm 取最接近 0 的负值（需要降低的增益）；没有负值时取最小正值（需要升高的增益）。
   */
  function margins(sys, f, ln, ph, stable) {
    const refine = (i, val) => {
      let a = Math.log(f[i]), b = Math.log(f[i + 1]);
      const sa = val(evalLoop(sys, f[i])) > 0;
      for (let k = 0; k < 48; k++) { const m = 0.5 * (a + b); if ((val(evalLoop(sys, Math.exp(m))) > 0) === sa) a = m; else b = m; }
      return Math.exp(0.5 * (a + b));
    };
    const crossings = [], phaseCross = [];
    const turn = (p) => Math.floor((p + Math.PI) / TWO_PI);
    for (let i = 0; i < f.length - 1; i++) {
      if ((ln[i] > 0) !== (ln[i + 1] > 0)) {
        const fc = refine(i, (v) => v[0]);
        const phase = evalLoop(sys, fc)[1] * DEG;
        crossings.push({ f: fc, phase, pm: stable ? Math.abs(phase + 180 - 360 * Math.round((phase + 180) / 360)) : phase + 180 });
      }
      const t0 = turn(ph[i]), t1 = turn(ph[i + 1]);
      if (t0 !== t1) {
        const target = TWO_PI * Math.max(t0, t1) - Math.PI, fp = refine(i, (v) => v[1] - target);
        phaseCross.push({ f: fp, gm: -evalLoop(sys, fp)[0] * 20 / Math.LN10 });
      }
    }
    const edge = (fe, v) => { if (Math.abs(v[0]) < 40 && Math.abs(Math.round(v[1] / Math.PI) % 2) === 1) phaseCross.push({ f: fe, gm: -v[0] * 20 / Math.LN10 }); };
    edge(0, evalLoop(sys, 0));
    if (sys.digital) edge(sys.fs / 2, evalLoop(sys, sys.fs / 2));
    else if (sys.custom && sys.Td === 0 && sys.G.zeros.length + sys.K.zeros.length === sys.G.poles.length + sys.K.poles.length) {
      const k = sys.G.k * sys.K.k;
      edge(Infinity, [Math.log(Math.abs(k)), k < 0 ? Math.PI : 0]);
    }
    const worst = crossings.reduce((a, b) => (!a || b.pm < a.pm ? b : a), null);
    const nearest = (list) => list.reduce((a, b) => (!a || Math.abs(b.gm) < Math.abs(a.gm) ? b : a), null);
    const up = nearest(phaseCross.filter((c) => c.gm >= 0)), down = nearest(phaseCross.filter((c) => c.gm < 0));
    const gm = stable ? up : down || up, low = stable ? down : null;
    return {
      crossings, phaseCross,
      fc: crossings.length ? crossings[crossings.length - 1].f : null,
      pm: worst ? worst.pm : null, fPm: worst ? worst.f : null,
      phasePm: worst ? [stable ? 360 * Math.round((worst.phase + 180) / 360) - 180 : -180, worst.phase] : null,
      gm: gm ? gm.gm : Infinity, fGm: gm ? gm.f : null, gmLow: low ? -low.gm : Infinity,
    };
  }

  // ---------- 闭环 ----------
  function padeSS(T) {
    return M.tfToSS([120, -60 * T, 12 * T * T, -T * T * T], [120, 60 * T, 12 * T * T, T * T * T]);
  }

  function closedAnalog(sys) {
    const p = sys.plant, n = p.A.length;
    let K = Comp.toSS(sys.comp);
    if (sys.Td > 0) K = M.ssSeries(K, padeSS(sys.Td));
    const m = K.A.length, den = 1 + p.Dyu * K.D;
    if (Math.abs(den) < 1e-12) throw new Error('代数环奇异：1 + D·K(∞) = 0');
    const yx = p.Cy.map((v) => v / den).concat(K.C.map((v) => -p.Dyu * v / den)), yo = p.Dyo / den;
    const ux = yx.map((v, i) => -K.D * v - (i >= n ? K.C[i - n] : 0)), uo = -K.D * yo;
    const A = M.zeros(n + m, n + m), B = [];
    for (let i = 0; i < n; i++) {
      for (let j = 0; j < n + m; j++) A[i][j] = (j < n ? p.A[i][j] : 0) + p.Bd[i] * ux[j];
      B.push([p.Bo[i] + p.Bd[i] * uo]);
    }
    for (let i = 0; i < m; i++) {
      for (let j = 0; j < n + m; j++) A[n + i][j] = (j >= n ? K.A[i][j - n] : 0) + K.B[i] * yx[j];
      B.push([K.B[i] * yo]);
    }
    return {
      A, B,
      C: ux.map((v, i) => p.Dvu * v + (i < n ? p.Cv[i] : 0)), D: p.Dvo + p.Dvu * uo,
      poles: M.eigenvalues(A),
    };
  }

  /** 采样系统一个周期的精确映射。状态：[对象 x, 控制器 xk, 已算出未生效的 u(最旧在前)]。 */
  function closedDigital(sys) {
    const p = sys.plant, n = p.A.length, K = Comp.toSS(sys.ctrl), m = K.A.length;
    const { d, frac, seg1, seg2, Phi, Gold, Gnew } = sys.sampled
      || { d: Math.round(sys.Td / sys.Ts), frac: 0, seg1: null, seg2: null, Phi: p.A, Gold: p.Bd.map(() => 0), Gnew: p.Bd };
    // Z 域对象的直通项作用于同一拍，需先消去代数环；连续对象采样发生在更新之前，看到的是旧 u。
    const q = d + 1, N = n + m + q, Z = M.zeros(N, N);
    const algebraic = discretePlant(sys) && d === 0;
    const den = algebraic ? 1 + p.Dyu * K.D : 1;
    if (Math.abs(den) < 1e-12) throw new Error('代数环奇异：1 + D·K(∞) = 0');
    const yx = new Array(N).fill(0);
    for (let j = 0; j < n; j++) yx[j] = p.Cy[j] / den;
    if (algebraic) for (let j = 0; j < m; j++) yx[n + j] = -p.Dyu * K.C[j] / den;
    else yx[n + m + (discretePlant(sys) ? 1 : 0)] = p.Dyu;
    const ux = yx.map((v) => -K.D * v);
    for (let j = 0; j < m; j++) ux[n + j] -= K.C[j];
    const act = (k) => { const r = new Array(N).fill(0); r[n + m + k] = 1; return r; };
    const uOld = act(0), uNew = d === 0 ? ux : act(1);
    for (let j = 0; j < N; j++) {
      for (let i = 0; i < n; i++) Z[i][j] = (j < n ? Phi[i][j] : 0) + Gold[i] * uOld[j] + Gnew[i] * uNew[j];
      for (let i = 0; i < m; i++) Z[n + i][j] = (j >= n && j < n + m ? K.A[i][j - n] : 0) + K.B[i] * yx[j];
      for (let i = 0; i < q - 1; i++) Z[n + m + i][j] = j === n + m + i + 1 ? 1 : 0;
      Z[N - 1][j] = ux[j];
    }
    return { poles: M.eigenvalues(Z), Phi, Gold, Gnew, seg1, seg2, K, d, frac, den, algebraic };
  }

  function dominant(sys, cl) {
    let slow = Infinity, unstable = false;
    for (const p of cl.poles) {
      const sg = sys.digital ? -Math.log(C.abs(p) || 1e-300) / sys.Ts : -p[0];
      const ref = sys.digital ? sys.fs : C.abs(p);
      if (sg <= 1e-9 * ref) unstable = true; else slow = Math.min(slow, sg);
    }
    return { slow, unstable };
  }

  function stepAnalog(sys, cl, amp, tEnd, N) {
    const h = tEnd / N, d = M.discretize(cl.A, cl.B, h), t = [0], y = [cl.D * amp];
    let x = new Array(cl.A.length).fill(0);
    for (let k = 1; k <= N; k++) {
      x = M.matVec(d.Phi, x).map((v, i) => v + d.Gam[i][0] * amp);
      let v = cl.D * amp;
      for (let i = 0; i < x.length; i++) v += cl.C[i] * x[i];
      t.push(k * h); y.push(v);
    }
    return { t, y };
  }

  const MAX_CYCLES = 6000;
  function stepDigital(sys, cl, amp, tEnd) {
    const p = sys.plant, { K, d } = cl, t = [], y = [], dp = discretePlant(sys);
    const cycles = Math.min(MAX_CYCLES, Math.max(10, Math.ceil(tEnd / sys.Ts)));
    const dot = (c, x) => { let s = 0; for (let i = 0; i < x.length; i++) s += c[i] * x[i]; return s; };
    let x = new Array(p.A.length).fill(0), xk = new Array(K.A.length).fill(0);
    const q = new Array(d + 1).fill(0);
    const out = (tm, u) => { t.push(tm); y.push(dot(p.Cv, x) + p.Dvu * u + p.Dvo * amp); };
    const adv = (s, u) => { x = M.matVec(s.Phi, x).map((v, i) => v + s.Gam[i][0] * u + s.Gam[i][1] * amp); };
    for (let k = 0; k < cycles; k++) {
      const t0 = k * sys.Ts, seen = dp ? (d > 0 ? q[1] : 0) : q[0];
      const e = (dot(p.Cy, x) + p.Dyu * (cl.algebraic ? -dot(K.C, xk) : seen) + p.Dyo * amp) / cl.den;
      const u = -(dot(K.C, xk) + K.D * e);
      xk = M.matVec(K.A, xk).map((v, i) => v + K.B[i] * e);
      const uNew = d === 0 ? u : q[1];
      if (dp) { out(t0, uNew); x = M.matVec(p.A, x).map((v, i) => v + p.Bd[i] * uNew); } else {
        out(t0, q[0]);
        if (cl.seg1) { adv(cl.seg1, q[0]); out(t0 + cl.frac * sys.Ts, uNew); }
        adv(cl.seg2, uNew);
      }
      q.shift(); q.push(u);
    }
    return { t, y };
  }

  /** 单位扰动下输出偏差的精确稳态值；补偿器含积分器时测量偏差必为 0。 */
  function steadyState(sys) {
    let K0 = sys.comp.gain;
    for (const s of sys.comp.sections) K0 *= s.b0 / s.a0;
    if (sys.custom) {
      // 先按直流处的净积分阶次定性，避免零极点相消时出现 0/0
      const at = sys.custom.discrete ? 1 : 0, dist = (r) => Math.hypot(at - r[0], r[1]);
      const order = countDc(sys.G.poles, at) + countDc(sys.K.poles, sys.digital) - countDc(sys.G.zeros, at);
      if (order !== 0) return order > 0 ? 0 : 1;
      let L0 = sys.G.k * sys.comp.gain;
      for (const s of sys.comp.sections) L0 *= s.a0 === 0 ? s.b0 : s.b0 / s.a0;
      for (const [list, e] of [[sys.G.zeros, 1], [sys.G.poles, -1]]) for (const r of list) if (dist(r) > 0) L0 *= Math.pow(dist(r), e) * (r[1] === 0 && r[0] > at ? -1 : 1);
      return 1 / (1 + L0);
    }
    const p = sys.plant, dot = (c, x) => c.reduce((s, v, i) => s - v * x[i], 0);
    const xu = M.solve(p.A, p.Bd), xo = M.solve(p.A, p.Bo);
    const yu = dot(p.Cy, xu) + p.Dyu, yo = dot(p.Cy, xo) + p.Dyo;
    const u = isFinite(K0) ? -K0 * yo / (1 + K0 * yu) : -yo / yu;
    return (dot(p.Cv, xu) + p.Dvu) * u + dot(p.Cv, xo) + p.Dvo;
  }

  /** end 为稳态值；窗口内未进入 ±5% 带时 settle 为 null。 */
  function stepMetrics(t, y, end) {
    let pk = 0, ip = 0;
    for (let i = 0; i < y.length; i++) if (Math.abs(y[i]) > Math.abs(pk)) { pk = y[i]; ip = i; }
    let is = -1;
    for (let i = y.length - 1; i >= 0; i--) if (Math.abs(y[i] - end) > 0.05 * Math.abs(pk)) { is = i; break; }
    return { peak: pk, tPeak: t[ip], settle: is + 1 < t.length ? t[is + 1] : null, final: end };
  }

  // ---------- Middlebrook ----------
  function middlebrook(sys, f) {
    const c = sys.conv, fl = sys.filter, tf = (A, B, Cc, D) => {
      const z = M.ssZeros(A, B, Cc, D);
      return { k: z.k, zeros: z.zeros, poles: M.eigenvalues(A) };
    };
    const Zo = tf(fl.A, fl.B.map((v) => -v), fl.S, 0);
    const Gig = tf(c.A, c.Bg, c.Ci, c.Dig), Gid = tf(c.A, c.Bd, c.Ci, c.Did);
    const Gvg = tf(c.A, c.Bg, c.C, c.Dg), Gvd = tf(c.A, c.Bd, c.C, c.Dd);
    const ev = (g, w) => { const v = evalS(g, w); return C.polar(v[0], v[1]); };
    const at = (fr) => {
      const w = TWO_PI * fr, k = evalControl(sys, w);
      let L = C.mul(C.polar(k[0], k[1]), [sys.H * c.Fm, 0]);
      if (c.outputPole) L = C.mul(L, C.div([c.outputPole.gain, 0], [1, w / c.outputPole.w]));
      const num = C.mul(C.mul(ev(Gid, w), L), ev(Gvg, w)), den = C.add([1, 0], C.mul(L, ev(Gvd, w)));
      const Yin = C.sub(ev(Gig, w), C.div(num, den));
      const zo = C.abs(ev(Zo, w)), zin = 1 / Math.max(C.abs(Yin), 1e-300);
      return { zo, zin, ratio: zo / zin };
    };
    const zo = [], zin = [];
    let worst = { ratio: 0, f: f[0] };
    const grid = f.slice();
    for (const p of Zo.poles) if (p[1] > 0) grid.push(p[1] / TWO_PI);
    for (const fr of f) { const r = at(fr); zo.push(r.zo); zin.push(r.zin); if (r.ratio > worst.ratio) worst = { ratio: r.ratio, f: fr }; }
    for (const fr of grid.slice(f.length)) if (fr < f[f.length - 1]) { const r = at(fr); if (r.ratio > worst.ratio) worst = { ratio: r.ratio, f: fr }; }
    return {
      zo, zin, ratio: worst.ratio, f: worst.f, dcZin: -c.op.Vg / c.op.Iin,
      level: worst.ratio < 0.5 ? 'ok' : worst.ratio < 1 ? 'warn' : 'alarm',
    };
  }

  // ---------- 总入口 ----------
  function analyze(cfg, opt) {
    const o = opt || {}, sys = assemble(cfg), f = makeGrid(sys, o.points || 420);
    const magDb = [], phase = [], clDb = [], ln = [], ph = [], k = 20 / Math.LN10;
    for (const fr of f) {
      const v = evalLoop(sys, fr), T = C.polar(Math.min(v[0], 300), v[1]);
      ln.push(v[0]); ph.push(v[1]);
      magDb.push(v[0] * k); phase.push(v[1] * DEG);
      clDb.push(20 * Math.log10(C.abs(C.div(T, C.add([1, 0], T)))));
    }
    const cl = sys.digital ? closedDigital(sys) : closedAnalog(sys), dom = dominant(sys, cl);
    const mar = margins(sys, f, ln, ph, !dom.unstable);
    let tEnd;
    if (dom.unstable) tEnd = 15 / (mar.fc || f[Math.floor(f.length / 2)]);
    else {
      tEnd = 5 / dom.slow;
      if (mar.fc) tEnd = Math.min(Math.max(tEnd, 4 / mar.fc), 40 / mar.fc);
    }
    tEnd *= cfg.timeScale || 1;
    const amp = sys.custom ? 1 : (cfg.load ? cfg.load.step : 0.5) * sys.op.Io;
    const st = sys.digital ? stepDigital(sys, cl, amp, tEnd) : stepAnalog(sys, cl, amp, tEnd, 500);
    if (sys.custom) st.y = st.y.map((v) => 1 - v);
    const rhpz = sys.G.zeros.filter((z) => z[1] >= 0 && (discretePlant(sys) ? C.abs(z) > 1 + 1e-9 : z[0] > 1e-9 * C.abs(z)))
      .map((z) => (discretePlant(sys) ? null : C.abs(z) / TWO_PI));
    if (sys.digital && tEnd > MAX_CYCLES * sys.Ts) sys.warnings.push('阶跃仿真只计算前 ' + MAX_CYCLES + ' 个采样周期，时间窗已截短');
    if (sys.custom && countDc(sys.G.zeros, discretePlant(sys)) && countDc(sys.G.poles, discretePlant(sys)) + countDc(sys.K.poles, sys.digital)) {
      sys.warnings.push('零点与积分器在直流处相消：被抵消的模态不衰减，因此判为不稳定');
    }
    if (mar.crossings.length > 1) sys.warnings.push('存在多个增益穿越点，PM 取离 −180° 最近的一个');
    if (!mar.fc) sys.warnings.push('显示频段内没有 0 dB 穿越');
    return {
      sys, f, magDb, phase, clDb, margins: mar, stable: !dom.unstable, warnings: sys.warnings,
      op: sys.op, rhpz: rhpz.filter((v) => v !== null), nmp: rhpz.length > 0,
      idealRhpz: sys.conv && cfg.topology.type !== 'llc' ? LP.topologies.idealRhpz(cfg.topology.type, cfg.topology.params, sys.op) : null,
      step: Object.assign(st, { amp, kind: sys.custom ? 'reference' : 'load' }, stepMetrics(st.t, sys.custom ? st.y.map((v) => v - 1) : st.y, (sys.custom ? -1 : amp) * steadyState(sys))),
      pz: {
        digital: sys.digital, closed: cl.poles,
        sampled: sys.sampled ? sys.sampled.G : null, plantPoles: sys.G.poles, plantZeros: sys.G.zeros, plantDomain: discretePlant(sys) ? 'z' : 's',
        ctrlPoles: sys.K.poles, ctrlZeros: sys.K.zeros,
        ctrlPolesS: sys.Kanalog.poles, ctrlZerosS: sys.Kanalog.zeros,
      },
      filter: sys.filter ? middlebrook(sys, f) : null,
    };
  }

  LP.loop = { analyze, assemble, evalLoop, evalS, evalZ, buildFilter, attachFilter, parseRoots, parseCoeffs, closedAnalog, closedDigital };
})(typeof window !== 'undefined' ? window : globalThis);
