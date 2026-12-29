/* 通用数值内核：复数、多项式求根、实矩阵特征值、矩阵指数、SISO 状态空间。 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};

  // ---------- 复数 [re, im] ----------
  const C = {
    add: (a, b) => [a[0] + b[0], a[1] + b[1]],
    sub: (a, b) => [a[0] - b[0], a[1] - b[1]],
    mul: (a, b) => [a[0] * b[0] - a[1] * b[1], a[0] * b[1] + a[1] * b[0]],
    div: (a, b) => {
      const d = b[0] * b[0] + b[1] * b[1];
      return [(a[0] * b[0] + a[1] * b[1]) / d, (a[1] * b[0] - a[0] * b[1]) / d];
    },
    abs: (a) => Math.hypot(a[0], a[1]),
    arg: (a) => Math.atan2(a[1], a[0]),
    polar: (lnMag, ph) => {
      const m = Math.exp(lnMag);
      return [m * Math.cos(ph), m * Math.sin(ph)];
    },
  };

  // ---------- 多项式（升幂系数） ----------
  function polyMul(a, b) {
    const r = new Array(a.length + b.length - 1).fill(0);
    for (let i = 0; i < a.length; i++) for (let j = 0; j < b.length; j++) r[i + j] += a[i] * b[j];
    return r;
  }

  function polyTrim(p, relTol) {
    let max = 0;
    for (const v of p) max = Math.max(max, Math.abs(v));
    const q = p.slice();
    while (q.length > 1 && Math.abs(q[q.length - 1]) <= max * (relTol || 0)) q.pop();
    return q;
  }

  function polyEval(p, z) {
    let r = [0, 0];
    for (let i = p.length - 1; i >= 0; i--) r = [r[0] * z[0] - r[1] * z[1] + p[i], r[0] * z[1] + r[1] * z[0]];
    return r;
  }

  function polyFromRoots(roots, gain) {
    let re = [1], im = [0];
    for (const r of roots) {
      const n = re.length, nr = new Array(n + 1).fill(0), ni = new Array(n + 1).fill(0);
      for (let i = 0; i < n; i++) {
        nr[i + 1] += re[i]; ni[i + 1] += im[i];
        nr[i] -= re[i] * r[0] - im[i] * r[1];
        ni[i] -= re[i] * r[1] + im[i] * r[0];
      }
      re = nr; im = ni;
    }
    const g = gain === undefined ? 1 : gain;
    return re.map((v) => v * g);
  }

  // Aberth–Ehrlich 迭代，初值由 Newton 多边形给出，可处理跨多个数量级的根。
  function polyRoots(input) {
    let p = polyTrim(input, 0);
    const roots = [];
    while (p.length > 1 && p[0] === 0) { roots.push([0, 0]); p = p.slice(1); }
    const n = p.length - 1;
    if (n < 1) return roots;
    if (n === 1) { roots.push([-p[0] / p[1], 0]); return roots; }
    if (n === 2) {
      const [c, b, a] = p, disc = b * b - 4 * a * c;
      if (disc >= 0) {
        const q = -0.5 * (b + (b >= 0 ? 1 : -1) * Math.sqrt(disc));
        roots.push([q / a, 0], [c / q, 0]);
      } else {
        const re = -b / (2 * a), im = Math.sqrt(-disc) / (2 * Math.abs(a));
        roots.push([re, im], [re, -im]);
      }
      return roots;
    }
    const hull = [];
    for (let i = 0; i <= n; i++) {
      if (p[i] === 0) continue;
      const pt = [i, Math.log(Math.abs(p[i]))];
      while (hull.length >= 2) {
        const a = hull[hull.length - 2], b = hull[hull.length - 1];
        if ((b[1] - a[1]) * (pt[0] - a[0]) <= (pt[1] - a[1]) * (b[0] - a[0])) hull.pop(); else break;
      }
      hull.push(pt);
    }
    const z = [];
    for (let h = 0; h < hull.length - 1; h++) {
      const [i, li] = hull[h], [j, lj] = hull[h + 1], m = j - i, rad = Math.exp((li - lj) / m);
      for (let k = 0; k < m; k++) {
        const th = 2 * Math.PI * k / m + 0.7 + h;
        z.push([rad * Math.cos(th), rad * Math.sin(th)]);
      }
    }
    const dp = p.slice(1).map((v, i) => v * (i + 1));
    for (let it = 0; it < 300; it++) {
      let done = true;
      for (let i = 0; i < n; i++) {
        const f = polyEval(p, z[i]);
        if (f[0] === 0 && f[1] === 0) continue;
        const N = C.div(f, polyEval(dp, z[i]));
        let S = [0, 0];
        for (let j = 0; j < n; j++) if (j !== i) S = C.add(S, C.div([1, 0], C.sub(z[i], z[j])));
        const dz = C.div(N, C.sub([1, 0], C.mul(N, S)));
        if (!isFinite(dz[0]) || !isFinite(dz[1])) { z[i] = [z[i][0] * 1.01, z[i][1] * 0.99]; done = false; continue; }
        z[i] = C.sub(z[i], dz);
        if (C.abs(dz) > 1e-14 * C.abs(z[i])) done = false;
      }
      if (done) break;
    }
    for (const r of z) roots.push(Math.abs(r[1]) < 1e-9 * C.abs(r) ? [r[0], 0] : r);
    return roots;
  }

  // ---------- 实矩阵 ----------
  /** 列主元高斯消元解 A x = b；A 奇异时结果含非有限值。 */
  function solve(A, b) {
    const n = A.length, m = A.map((r, i) => r.concat(b[i]));
    for (let k = 0; k < n; k++) {
      let q = k;
      for (let i = k + 1; i < n; i++) if (Math.abs(m[i][k]) > Math.abs(m[q][k])) q = i;
      const t = m[k]; m[k] = m[q]; m[q] = t;
      for (let i = k + 1; i < n; i++) {
        const f = m[i][k] / m[k][k];
        for (let j = k; j <= n; j++) m[i][j] -= f * m[k][j];
      }
    }
    const x = new Array(n);
    for (let i = n - 1; i >= 0; i--) {
      let s = m[i][n];
      for (let j = i + 1; j < n; j++) s -= m[i][j] * x[j];
      x[i] = s / m[i][i];
    }
    return x;
  }

  const zeros = (r, c) => Array.from({ length: r }, () => new Array(c).fill(0));

  function matMul(A, B) {
    const n = A.length, m = B[0].length, k = B.length, R = zeros(n, m);
    for (let i = 0; i < n; i++) for (let l = 0; l < k; l++) {
      const a = A[i][l];
      if (a !== 0) for (let j = 0; j < m; j++) R[i][j] += a * B[l][j];
    }
    return R;
  }

  function matVec(A, x) {
    const n = A.length, y = new Array(n);
    for (let i = 0; i < n; i++) {
      let s = 0;
      const row = A[i];
      for (let j = 0; j < x.length; j++) s += row[j] * x[j];
      y[i] = s;
    }
    return y;
  }

  function expm(A) {
    const n = A.length;
    let norm = 0;
    for (const row of A) norm = Math.max(norm, row.reduce((s, v) => s + Math.abs(v), 0));
    const sq = norm > 0.5 ? Math.ceil(Math.log2(norm / 0.5)) : 0, sc = Math.pow(2, -sq);
    const X = A.map((r) => r.map((v) => v * sc));
    let R = zeros(n, n), T = zeros(n, n);
    for (let i = 0; i < n; i++) { R[i][i] = 1; T[i][i] = 1; }
    for (let k = 1; k <= 13; k++) {
      T = matMul(T, X);
      for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) { T[i][j] /= k; R[i][j] += T[i][j]; }
    }
    for (let s = 0; s < sq; s++) R = matMul(R, R);
    return R;
  }

  /** x' = A x + B u（u 恒定）经时间 h 的精确离散化；B 为 n×m。 */
  function discretize(A, B, h) {
    const n = A.length, m = B.length ? B[0].length : 0, M = zeros(n + m, n + m);
    for (let i = 0; i < n; i++) {
      for (let j = 0; j < n; j++) M[i][j] = A[i][j] * h;
      for (let j = 0; j < m; j++) M[i][n + j] = B[i][j] * h;
    }
    const E = expm(M);
    return { Phi: E.slice(0, n).map((r) => r.slice(0, n)), Gam: E.slice(0, n).map((r) => r.slice(n)) };
  }

  function balance(a) {
    const n = a.length;
    let done = false;
    while (!done) {
      done = true;
      for (let i = 0; i < n; i++) {
        let r = 0, c = 0;
        for (let j = 0; j < n; j++) if (j !== i) { c += Math.abs(a[j][i]); r += Math.abs(a[i][j]); }
        if (c === 0 || r === 0) continue;
        const s = c + r;
        let f = 1;
        while (c < r / 2) { f *= 2; c *= 4; }
        while (c >= r * 2) { f /= 2; c /= 4; }
        if ((c + r) / f < 0.95 * s) {
          done = false;
          for (let j = 0; j < n; j++) a[i][j] /= f;
          for (let j = 0; j < n; j++) a[j][i] *= f;
        }
      }
    }
  }

  function hessenberg(a) {
    const n = a.length;
    for (let m = 1; m < n - 1; m++) {
      let piv = m;
      for (let i = m; i < n; i++) if (Math.abs(a[i][m - 1]) > Math.abs(a[piv][m - 1])) piv = i;
      if (a[piv][m - 1] === 0) continue;
      if (piv !== m) {
        const t = a[piv]; a[piv] = a[m]; a[m] = t;
        for (let i = 0; i < n; i++) { const v = a[i][piv]; a[i][piv] = a[i][m]; a[i][m] = v; }
      }
      for (let i = m + 1; i < n; i++) {
        const y = a[i][m - 1] / a[m][m - 1];
        if (y === 0) continue;
        for (let j = m - 1; j < n; j++) a[i][j] -= y * a[m][j];
        for (let j = 0; j < n; j++) a[j][m] += y * a[j][i];
      }
    }
    for (let i = 2; i < n; i++) for (let j = 0; j < i - 1; j++) a[i][j] = 0;
  }

  /** 实矩阵特征值：平衡 + Hessenberg + Francis 双步移位 QR。 */
  function eigenvalues(M) {
    const n = M.length, out = new Array(n);
    if (!n) return [];
    const a = M.map((r) => r.slice());
    for (const row of a) for (const v of row) if (!isFinite(v)) throw new Error('矩阵含非有限值');
    // 极低采样率下离散矩阵元素会衰减到下溢区，使 QR 无法收敛；对特征值而言等同于 0。
    const tiny = norm1(a) * 1e-60;
    for (const row of a) for (let j = 0; j < n; j++) if (Math.abs(row[j]) < tiny) row[j] = 0;
    balance(a);
    hessenberg(a);
    let anorm = 0;
    for (let i = 0; i < n; i++) for (let j = Math.max(i - 1, 0); j < n; j++) anorm += Math.abs(a[i][j]);
    const sign = (x, y) => (y >= 0 ? Math.abs(x) : -Math.abs(x));
    let hi = n - 1, shift = 0, its = 0;
    while (hi >= 0) {
      let l = hi;
      for (; l > 0; l--) {
        const s = Math.abs(a[l - 1][l - 1]) + Math.abs(a[l][l]) || anorm;
        if (Math.abs(a[l][l - 1]) + s === s) { a[l][l - 1] = 0; break; }
      }
      let x = a[hi][hi];
      if (l === hi) { out[hi] = [x + shift, 0]; hi--; its = 0; continue; }
      let y = a[hi - 1][hi - 1], w = a[hi][hi - 1] * a[hi - 1][hi];
      if (l === hi - 1) {
        const p = 0.5 * (y - x), q = p * p + w, z = Math.sqrt(Math.abs(q));
        x += shift;
        if (q >= 0) {
          const zz = p + sign(z, p);
          out[hi - 1] = [x + zz, 0];
          out[hi] = [zz !== 0 ? x - w / zz : x + zz, 0];
        } else {
          out[hi - 1] = [x + p, z];
          out[hi] = [x + p, -z];
        }
        hi -= 2; its = 0; continue;
      }
      if (its >= 90) throw new Error('特征值迭代未收敛');
      if (its > 0 && its % 10 === 0) {
        shift += x;
        for (let i = 0; i <= hi; i++) a[i][i] -= x;
        const s = Math.abs(a[hi][hi - 1]) + Math.abs(a[hi - 1][hi - 2]);
        x = y = 0.75 * s; w = -0.4375 * s * s;
      }
      its++;
      let m = hi - 2, p = 0, q = 0, r = 0;
      for (; m >= l; m--) {
        const z = a[m][m], rr = x - z, ss = y - z;
        p = (rr * ss - w) / a[m + 1][m] + a[m][m + 1];
        q = a[m + 1][m + 1] - z - rr - ss;
        r = a[m + 2][m + 1];
        const s = Math.abs(p) + Math.abs(q) + Math.abs(r);
        p /= s; q /= s; r /= s;
        if (m === l) break;
        const u = Math.abs(a[m][m - 1]) * (Math.abs(q) + Math.abs(r));
        const v = Math.abs(p) * (Math.abs(a[m - 1][m - 1]) + Math.abs(z) + Math.abs(a[m + 1][m + 1]));
        if (u + v === v) break;
      }
      for (let i = m + 2; i <= hi; i++) { a[i][i - 2] = 0; if (i !== m + 2) a[i][i - 3] = 0; }
      for (let k = m; k < hi; k++) {
        const last = k === hi - 1;
        let sc = 0;
        if (k !== m) {
          p = a[k][k - 1]; q = a[k + 1][k - 1]; r = last ? 0 : a[k + 2][k - 1];
          sc = Math.abs(p) + Math.abs(q) + Math.abs(r);
          if (sc === 0) continue;
          p /= sc; q /= sc; r /= sc;
        }
        const s = sign(Math.sqrt(p * p + q * q + r * r), p);
        if (s === 0) continue;
        if (k === m) { if (l !== m) a[k][k - 1] = -a[k][k - 1]; } else a[k][k - 1] = -s * sc;
        p += s;
        const hx = p / s, hy = q / s, hz = r / s;
        q /= p; r /= p;
        for (let j = k; j <= hi; j++) {
          let t = a[k][j] + q * a[k + 1][j];
          if (!last) { t += r * a[k + 2][j]; a[k + 2][j] -= t * hz; }
          a[k + 1][j] -= t * hy; a[k][j] -= t * hx;
        }
        const top = Math.min(hi, k + 3);
        for (let i = l; i <= top; i++) {
          let t = hx * a[i][k] + hy * a[i][k + 1];
          if (!last) { t += hz * a[i][k + 2]; a[i][k + 2] -= t * r; }
          a[i][k + 1] -= t * q; a[i][k] -= t;
        }
      }
    }
    return out;
  }

  // ---------- 状态空间 → 零极点 ----------
  function norm1(A) {
    let m = 0;
    for (const r of A) for (const v of r) m = Math.max(m, Math.abs(v));
    return m || 1;
  }

  /** SISO (A,B,C,D) 的零点与首项系数；用 Faddeev–LeVerrier 在归一化频率下求分子。 */
  function ssZeros(A, B, Cc, D) {
    const n = A.length;
    if (!n) return { zeros: [], k: D };
    const eig = eigenvalues(A);
    let lw = 0, cnt = 0;
    for (const e of eig) { const m = C.abs(e); if (m > 0) { lw += Math.log(m); cnt++; } }
    const w0 = cnt ? Math.exp(lw / cnt) : norm1(A);
    const S = A.map((r) => r.map((v) => v / w0));
    const den = new Array(n + 1).fill(0), num = new Array(n + 1).fill(0);
    den[n] = 1;
    let M = zeros(n, n);
    for (let i = 0; i < n; i++) M[i][i] = 1;
    for (let k = 1; k <= n; k++) {
      const MB = matVec(M, B);
      let s = 0;
      for (let i = 0; i < n; i++) s += Cc[i] * MB[i];
      num[n - k] += s / w0;
      const AM = matMul(S, M);
      let tr = 0;
      for (let i = 0; i < n; i++) tr += AM[i][i];
      den[n - k] = -tr / k;
      M = AM;
      for (let i = 0; i < n; i++) M[i][i] += den[n - k];
    }
    for (let i = 0; i <= n; i++) num[i] += D * den[i];
    const q = polyTrim(num, 1e-13);
    if (q.every((v) => v === 0)) return { zeros: [], k: 0 };
    const deg = q.length - 1;
    return {
      zeros: polyRoots(q).map((r) => [r[0] * w0, r[1] * w0]),
      k: q[deg] * Math.pow(w0, n - deg),
    };
  }

  /** 传函（升幂）→ 可控标准型；连续域按 w0 归一化以改善条件数。 */
  function tfToSS(num, den, discrete) {
    const d = polyTrim(den, 0), n = d.length - 1, b = polyTrim(num, 0);
    if (b.length > d.length) throw new Error('传递函数非正则：分子阶次高于分母');
    if (n === 0) return { A: [], B: [], C: [], D: b[0] / d[0] };
    let w0 = 1;
    if (!discrete) {
      let lo = 0;
      while (lo < n && d[lo] === 0) lo++;
      if (lo < n) w0 = Math.pow(Math.abs(d[lo] / d[n]), 1 / (n - lo));
    }
    const lead = d[n] * Math.pow(w0, n);
    const a = d.map((v, i) => v * Math.pow(w0, i) / lead);
    const c = a.map((_, i) => (b[i] || 0) * Math.pow(w0, i) / lead);
    const A = zeros(n, n), B = new Array(n).fill(0), Cc = [];
    for (let i = 0; i < n - 1; i++) A[i][i + 1] = w0;
    for (let j = 0; j < n; j++) { A[n - 1][j] = -a[j] * w0; Cc.push(c[j] - c[n] * a[j]); }
    B[n - 1] = w0;
    return { A, B, C: Cc, D: c[n] };
  }

  function ssSeries(g1, g2) {
    const n1 = g1.A.length, n2 = g2.A.length, A = zeros(n1 + n2, n1 + n2);
    for (let i = 0; i < n1; i++) for (let j = 0; j < n1; j++) A[i][j] = g1.A[i][j];
    for (let i = 0; i < n2; i++) {
      for (let j = 0; j < n1; j++) A[n1 + i][j] = g2.B[i] * g1.C[j];
      for (let j = 0; j < n2; j++) A[n1 + i][n1 + j] = g2.A[i][j];
    }
    return {
      A,
      B: g1.B.concat(g2.B.map((v) => v * g1.D)),
      C: g1.C.map((v) => v * g2.D).concat(g2.C),
      D: g1.D * g2.D,
    };
  }

  LP.math = {
    C, polyMul, polyTrim, polyEval, polyFromRoots, polyRoots,
    zeros, solve, matMul, matVec, expm, discretize, eigenvalues, ssZeros, tfToSS, ssSeries,
  };
})(typeof window !== 'undefined' ? window : globalThis);
