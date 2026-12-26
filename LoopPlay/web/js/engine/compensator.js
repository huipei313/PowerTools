/* 补偿器：PI / Type II / Type III / 纯增益；元件值与零极点两种参数化；Tustin 离散化。 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};
  const { ssSeries } = LP.math;
  const TWO_PI = 2 * Math.PI;

  function need(p, keys) {
    for (const k of keys) if (!(p[k] > 0)) throw new Error('补偿器参数 ' + k + ' 必须大于 0');
  }

  /** 元件值 → 零极点参数（Hz）。fi 为积分器单位增益频率。 */
  function rcToPz(type, p) {
    need(p, type === 'type3' ? ['R1', 'R2', 'C1', 'C2', 'R3', 'C3'] : ['R1', 'R2', 'C1', 'C2']);
    const Cs = p.C1 + p.C2;
    const o = {
      fi: 1 / (TWO_PI * p.R1 * Cs),
      fz1: 1 / (TWO_PI * p.R2 * p.C1),
      fp1: Cs / (TWO_PI * p.R2 * p.C1 * p.C2),
    };
    if (type === 'type3') {
      o.fz2 = 1 / (TWO_PI * (p.R1 + p.R3) * p.C3);
      o.fp2 = 1 / (TWO_PI * p.R3 * p.C3);
    }
    return o;
  }

  /** 零极点参数 → 元件值；R1 由用户给定。要求 fp1 > fz1、fp2 > fz2。 */
  function pzToRc(type, p, R1) {
    if (!(p.fp1 > p.fz1)) throw new Error('需要 fp1 > fz1 才能用无源元件实现');
    const Cs = 1 / (TWO_PI * p.fi * R1), C2 = Cs * p.fz1 / p.fp1, C1 = Cs - C2;
    const o = { R1, R2: 1 / (TWO_PI * p.fz1 * C1), C1, C2 };
    if (type === 'type3') {
      if (!(p.fp2 > p.fz2)) throw new Error('需要 fp2 > fz2 才能用无源元件实现');
      o.R3 = R1 * p.fz2 / (p.fp2 - p.fz2);
      o.C3 = 1 / (TWO_PI * p.fp2 * o.R3);
    }
    return o;
  }

  const integ = (K, wz) => ({ b1: K / wz, b0: K, a0: 0 });
  const pole = (wp) => ({ b1: 0, b0: wp, a0: wp });
  const lead = (wz, wp) => ({ b1: wp / wz, b0: wp, a0: wp });

  /** 返回一阶节级联 (b1·s + b0)/(s + a0)，全部零极点均为实数。 */
  function build(comp) {
    const p = comp.params || {};
    let sections, pz = null;
    if (comp.type === 'none') {
      return { gain: p.K === undefined ? 1 : p.K, sections: [], pz: null };
    } else if (comp.type === 'pi') {
      if (!(p.Kp >= 0) || !(p.Ki >= 0) || p.Kp + p.Ki === 0) throw new Error('PI 参数需非负且不全为 0');
      sections = p.Ki > 0 ? [{ b1: p.Kp, b0: p.Ki, a0: 0 }] : [];
      if (!sections.length) return { gain: p.Kp, sections, pz: null };
    } else if (comp.type === 'type2' || comp.type === 'type3') {
      pz = comp.form === 'rc' ? rcToPz(comp.type, p) : p;
      const keys = comp.type === 'type3' ? ['fi', 'fz1', 'fz2', 'fp1', 'fp2'] : ['fi', 'fz1', 'fp1'];
      need(pz, keys);
      const w = {};
      for (const k of keys) w[k] = TWO_PI * pz[k];
      sections = comp.type === 'type2'
        ? [integ(w.fi, w.fz1), pole(w.fp1)]
        : [integ(w.fi, w.fz1), lead(w.fz2, w.fp2), pole(w.fp1)];
    } else throw new Error('未知补偿器：' + comp.type);
    return { gain: 1, sections, pz };
  }

  /** 一阶节 Tustin 变换：s = (2/Ts)(z−1)/(z+1) → (B1·z + B0)/(z + A0)。 */
  function tustin(section, Ts) {
    const c = 2 / Ts, d = c + section.a0;
    return {
      b1: (section.b1 * c + section.b0) / d,
      b0: (section.b0 - section.b1 * c) / d,
      a0: (section.a0 - c) / d,
    };
  }

  function digitize(built, Ts) {
    return { gain: built.gain, sections: built.sections.map((s) => tustin(s, Ts)), pz: built.pz };
  }

  function toZpk(built) {
    let k = built.gain;
    const zeros = [], poles = [];
    for (const s of built.sections) {
      poles.push([-s.a0, 0]);
      if (s.b1 !== 0) { zeros.push([-s.b0 / s.b1, 0]); k *= s.b1; } else k *= s.b0;
    }
    return { k, zeros, poles };
  }

  function toSS(built) {
    let g = { A: [], B: [], C: [], D: built.gain };
    for (const s of built.sections) g = ssSeries(g, { A: [[-s.a0]], B: [1], C: [s.b0 - s.b1 * s.a0], D: s.b1 });
    return g;
  }

  /** 差分方程系数：u[k] = Σ b_i·e[k−i] − Σ a_i·u[k−i]（z^-1 升幂）。 */
  function difference(built) {
    let b = [built.gain], a = [1];
    for (const s of built.sections) {
      b = LP.math.polyMul(b, [s.b1, s.b0]);
      a = LP.math.polyMul(a, [1, s.a0]);
    }
    return { b, a };
  }

  LP.compensator = { build, tustin, digitize, toZpk, toSS, difference, rcToPz, pzToRc };
})(typeof window !== 'undefined' ? window : globalThis);
