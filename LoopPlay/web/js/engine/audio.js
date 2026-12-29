/* 波形听觉实验室的纯计算部分：波形方程、限带合成、峰值电流迭代映射、WAV 编码。不依赖 AudioContext。 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};
  const TWO_PI = 2 * Math.PI;
  const NYQ = 0.46;
  const MAX_HARM = 200;

  /** 开区间校验：越界参数会产生 NaN 或失控的计算量。 */
  function within(name, v, lo, hi) {
    if (!(v > lo && v < hi)) throw new Error('音频参数 ' + name + ' 超出范围');
  }

  /** 分段线性周期波形（周期归一化为 1）的复傅里叶系数；pts 为 [t, y]，首点 t=0。 */
  function fourierPWL(pts, K) {
    const n = pts.length, slopes = [];
    for (let i = 0; i < n; i++) {
      const a = pts[i], b = i + 1 < n ? pts[i + 1] : [1, pts[0][1]];
      slopes.push((b[1] - a[1]) / (b[0] - a[0]));
    }
    const out = [];
    for (let k = 1; k <= K; k++) {
      let re = 0, im = 0;
      for (let i = 0; i < n; i++) {
        const ds = slopes[i] - slopes[(i + n - 1) % n], a = TWO_PI * k * pts[i][0];
        re += ds * Math.cos(a); im -= ds * Math.sin(a);
      }
      const g = -1 / (TWO_PI * TWO_PI * k * k);
      out.push([re * g, im * g]);
    }
    return out;
  }

  /** 循环缓冲内取整周期，保证无缝循环。 */
  function snap(f, sr, seconds) {
    const N = Math.round(sr * seconds), cyc = Math.max(1, Math.round(f * N / sr));
    return { N, cyc, f: cyc * sr / N };
  }

  /** 由谐波系数合成；gainAt(f) 可选，返回复增益 [re, im]。 */
  function synthHarmonics(coef, f0, sr, N, gainAt) {
    const y = new Float32Array(N);
    for (let k = 1; k <= coef.length; k++) {
      const f = k * f0;
      if (f > NYQ * sr) break;
      let [a, b] = coef[k - 1];
      if (gainAt) { const g = gainAt(f); [a, b] = [a * g[0] - b * g[1], a * g[1] + b * g[0]]; }
      const w = TWO_PI * f / sr, cw = Math.cos(w), sw = Math.sin(w);
      let c = 1, s = 0;
      for (let i = 0; i < N; i++) {
        y[i] += 2 * (a * c - b * s);
        const t = c * cw - s * sw; s = s * cw + c * sw; c = t;
        if ((i & 1023) === 1023) { const p = w * (i + 1); c = Math.cos(p); s = Math.sin(p); }
      }
    }
    return y;
  }

  function normalize(y, level) {
    let m = 0, mean = 0;
    for (const v of y) mean += v;
    mean /= y.length || 1;
    for (let i = 0; i < y.length; i++) { y[i] -= mean; m = Math.max(m, Math.abs(y[i])); }
    if (m > 0) for (let i = 0; i < y.length; i++) y[i] *= level / m;
    return y;
  }

  /**
   * Buck 型电感电流（归一化）：M=Vo/Vin，load=Iout/Icrit。load≥1 为 CCM，<1 为 DCM。
   * 电流以临界连续时的纹波峰峰值为 1。
   */
  function inductorShape(Mv, load) {
    if (load >= 1) {
      const dc = load * 0.5;
      return { mode: 'CCM', d1: Mv, d2: 1 - Mv, pts: [[0, dc - 0.5], [Mv, dc + 0.5]], avg: dc };
    }
    const d1 = Mv * Math.sqrt(load), d2 = Math.sqrt(load) * (1 - Mv), pk = Math.sqrt(load);
    return { mode: 'DCM', d1, d2, pts: [[0, 0], [d1, pk], [d1 + d2, 0]], avg: load * 0.5 };
  }

  function checkLength(o) { within('sr', o.sr, 0, 1e6); within('seconds', o.seconds, 0, 60); }

  function inductorTone(o) {
    checkLength(o);
    within('f0', o.f0, 0, o.sr / 2); within('M', o.M, 0, 1); within('load', o.load, 0, Infinity);
    const sh = inductorShape(o.M, o.load), s = snap(o.f0, o.sr, o.seconds);
    const coef = fourierPWL(sh.pts, Math.min(MAX_HARM, Math.floor(NYQ * o.sr / s.f)));
    return { samples: normalize(synthHarmonics(coef, s.f, o.sr, s.N), 0.8), coef, shape: sh, f0: s.f };
  }

  /** 二阶谐振体（模拟 MLCC+PCB 或变压器磁芯的机械放大，唯象模型）。 */
  function resonator(f0, Q, mix) {
    return (f) => {
      const x = f / f0, re = 1 - x * x, im = x / Q, d = re * re + im * im;
      return [1 - mix + mix * re / d, -mix * im / d];
    };
  }

  /** Burst 包络：占空 duty 的梯形包络，rise 为上升/下降沿占比。 */
  function burstShape(duty, rise) {
    const r = Math.min(rise, duty * 0.45, (1 - duty) * 0.45);
    return [[0, 0], [r, 1], [duty, 1], [duty + r, 0]];
  }

  function burstTone(o) {
    checkLength(o);
    within('duty', o.duty, 0, 1); within('fRes', o.fRes, 0, Infinity); within('Q', o.Q, 0, Infinity);
    for (const k of o.sweep ? ['fStart', 'fStop'] : ['fBurst']) within(k, o[k], 0, o.sr / 2);
    const res = resonator(o.fRes, o.Q, o.mix);
    if (!o.sweep) {
      const s = snap(o.fBurst, o.sr, o.seconds), coef = fourierPWL(burstShape(o.duty, 0.06), Math.min(MAX_HARM, Math.floor(NYQ * o.sr / s.f)));
      return { samples: normalize(synthHarmonics(coef, s.f, o.sr, s.N, res), 0.7), f0: s.f, coef, gainAt: res };
    }
    const N = Math.round(o.sr * o.seconds), y = new Float32Array(N), K = Math.min(MAX_HARM, Math.floor(NYQ * o.sr / Math.min(o.fStart, o.fStop)));
    const coef = fourierPWL(burstShape(o.duty, 0.06), K), lr = Math.log(o.fStop / o.fStart);
    let ph = 0;
    for (let i = 0; i < N; i++) {
      const f = o.fStart * Math.exp(lr * i / N), kmax = Math.min(K, Math.floor(NYQ * o.sr / f));
      let v = 0;
      for (let k = 1; k <= Math.min(kmax, 24); k++) {
        const g = res(k * f), c = coef[k - 1], a = c[0] * g[0] - c[1] * g[1], b = c[0] * g[1] + c[1] * g[0];
        v += 2 * (a * Math.cos(k * ph) - b * Math.sin(k * ph));
      }
      y[i] = v;
      ph = (ph + TWO_PI * f / o.sr) % TWO_PI;
    }
    const out = normalize(y, 0.7), fade = Math.min(N >> 1, Math.round(o.sr * 0.01));
    for (let i = 0; i < fade; i++) { out[i] *= i / fade; out[N - 1 - i] *= i / fade; }
    return { samples: out, coef, gainAt: res };
  }

  /**
   * 峰值电流模式 Boost 的逐周期精确映射（状态：电感电流 i、输出电压 v，参考电流恒定）。
   * 归一化：T=1、L=1、关断斜率 m2=1、导通斜率 m1=(1−D)/D，故 vin=m1、vo=1/D。
   * 输出电容动态（T/RC）提供分岔所需的非线性；mc=ma/m2 为斜坡补偿比。
   * 电流环近似判据：|(m2−ma)/(m1+ma)| < 1，即 mc > (1 − m1/m2)/2。
   */
  const VALLEY = 1.2, T_RC = 0.06;
  const pcm = {
    slopes: (D) => ({ m1: (1 - D) / D, m2: 1 }),
    criticalMc: (D) => Math.max(0, (1 - pcm.slopes(D).m1) / 2),

    /** 建立对象并求使平衡占空比恰为 D 的参考电流 ic。 */
    system(D, mc) {
      within('D', D, 0, 1); within('mc', mc, -Number.MIN_VALUE, Infinity);
      const { m1 } = pcm.slopes(D), R = 1 / (D * (1 - D) * (VALLEY + (1 - D) / 2)), Cap = 1 / (R * T_RC);
      const sg = -T_RC / 2, w2 = 1 / Cap - sg * sg, w = Math.sqrt(Math.abs(w2)), ie = m1 / R;
      const off = (i, v, t) => {
        const c = w2 >= 0 ? Math.cos(w * t) : Math.cosh(w * t), s = w === 0 ? t : (w2 >= 0 ? Math.sin(w * t) : Math.sinh(w * t)) / w;
        const e = Math.exp(sg * t), x = i - ie, y = v - m1;
        return [ie + e * (c * x + s * (-sg * x - y)), m1 + e * (c * y + s * (x / Cap + sg * y))];
      };
      const run = (i, v, ton) => off(i + m1 * ton, v * Math.exp(-T_RC * ton), 1 - ton);
      const b = run(0, 0, D), p = run(1, 0, D), q = run(0, 1, D);
      const a11 = 1 - (p[0] - b[0]), a12 = -(q[0] - b[0]), a21 = -(p[1] - b[1]), a22 = 1 - (q[1] - b[1]), det = a11 * a22 - a12 * a21;
      const fixed = [(b[0] * a22 - a12 * b[1]) / det, (a11 * b[1] - a21 * b[0]) / det];
      const ic = fixed[0] + (m1 + mc) * D;
      const next = (i, v) => {
        const ton = Math.min(1, Math.max(0, (ic - i) / (m1 + mc))), peak = i + m1 * ton, vp = v * Math.exp(-T_RC * ton);
        const e = off(peak, vp, 1 - ton);
        return { i0: i, v0: v, ton, peak, vp, valley: Math.max(0, e[0]), v1: e[1] };
      };
      return { m1, ic, fixed, off, next };
    },
    /** 平衡点处映射雅可比矩阵的谱半径；<1 即周期 1 轨道稳定。 */
    spectralRadius(D, mc) {
      const s = pcm.system(D, mc), h = 1e-6, [i, v] = s.fixed;
      const d = (di, dv) => { const a = s.next(i + di, v + dv), b = s.next(i - di, v - dv); return [(a.valley - b.valley) / (2 * h), (a.v1 - b.v1) / (2 * h)]; };
      const [a, c] = d(h, 0), [b, e] = d(0, h), tr = a + e, det = a * e - b * c, disc = tr * tr / 4 - det;
      return disc < 0 ? Math.sqrt(det) : Math.abs(tr / 2) + Math.sqrt(disc);
    },
    iterate(D, mc, cycles, warm) {
      const s = pcm.system(D, mc), seq = [];
      let i = s.fixed[0] * 1.01, v = s.fixed[1];
      for (let k = 0; k < cycles + (warm || 0); k++) {
        const c = s.next(i, v);
        if (k >= (warm || 0)) seq.push(c);
        i = c.valley; v = c.v1;
      }
      return seq;
    },
    /** 稳态轨道周期数（1、2、4…），0 表示未识别到 ≤16 的周期（混沌或长周期）。 */
    period(D, mc) {
      const s = pcm.iterate(D, mc, 64, 4000);
      for (let p = 1; p <= 16; p++) {
        let ok = true;
        for (let k = 0; ok && k + p < s.length; k++) ok = Math.abs(s[k].i0 - s[k + p].i0) < 1e-6;
        if (ok) return p;
      }
      return 0;
    },
    /** 分岔图：扫描 D，返回 [D, 谷值] 点列。 */
    bifurcation(mc, d0, d1, columns, keep) {
      const pts = [];
      for (let c = 0; c < columns; c++) {
        const D = d0 + (d1 - d0) * c / Math.max(1, columns - 1);
        for (const s of pcm.iterate(D, mc, keep, 400)) pts.push([D, s.i0]);
      }
      return pts;
    },
  };

  function firLowpass(taps, fc) {
    const h = new Float64Array(taps), m = (taps - 1) / 2;
    let sum = 0;
    for (let i = 0; i < taps; i++) {
      const x = i - m, s = x === 0 ? 2 * fc : Math.sin(TWO_PI * fc * x) / (Math.PI * x);
      h[i] = s * (0.42 - 0.5 * Math.cos(TWO_PI * i / (taps - 1)) + 0.08 * Math.cos(2 * TWO_PI * i / (taps - 1)));
      sum += h[i];
    }
    return h.map((v) => v / sum);
  }

  function pcmTone(o) {
    checkLength(o);
    within('fsw', o.fsw, 0, o.sr / 2);
    const OS = 4, s = snap(o.fsw / 2, o.sr, o.seconds), cycles = s.cyc * 2, f = s.f * 2;
    const seq = pcm.iterate(o.D, o.mc, cycles, 4000), sys = pcm.system(o.D, o.mc);
    const raw = new Float64Array(s.N * OS);
    for (let i = 0; i < raw.length; i++) {
      const x = i / raw.length * cycles, k = Math.min(cycles - 1, Math.floor(x)), t = x - k, c = seq[k];
      raw[i] = t < c.ton ? c.i0 + sys.m1 * t : Math.max(0, sys.off(c.peak, c.vp, t - c.ton)[0]);
    }
    const h = firLowpass(63, 0.42 / OS), y = new Float32Array(s.N), L = raw.length;
    for (let i = 0; i < s.N; i++) {
      let v = 0;
      for (let j = 0; j < 63; j++) v += h[j] * raw[(i * OS + j - 31 + L) % L];
      y[i] = v;
    }
    const fade = Math.round(o.sr * 0.004), P = pcm.period(o.D, o.mc);
    normalize(y, 0.8);
    if (P === 0 || (s.cyc * 2) % P) for (let i = 0; i < fade; i++) { y[i] *= i / fade; y[s.N - 1 - i] *= i / fade; }
    return { samples: y, f0: f, seq: seq.slice(0, 64), period: P, ic: sys.ic };
  }

  /** 单频点幅值（Goertzel 等价的直接相关）。 */
  function toneAmp(y, f, sr) {
    let re = 0, im = 0;
    for (let i = 0; i < y.length; i++) { const a = TWO_PI * f * i / sr; re += y[i] * Math.cos(a); im += y[i] * Math.sin(a); }
    return 2 * Math.hypot(re, im) / y.length;
  }

  /** 加 Blackman 窗的幅度谱（dBFS，正弦满幅为 0 dB）；n 为 2 的幂，循环缓冲可环绕取样。 */
  function spectrum(y, sr, n) {
    const re = new Float64Array(n), im = new Float64Array(n), bits = Math.log2(n);
    for (let i = 0; i < n; i++) {
      const w = 0.42 - 0.5 * Math.cos(TWO_PI * i / n) + 0.08 * Math.cos(2 * TWO_PI * i / n);
      let r = 0;
      for (let b = 0; b < bits; b++) if (i & (1 << b)) r |= 1 << (bits - 1 - b);
      re[r] = y[i % y.length] * w;
    }
    for (let len = 2; len <= n; len <<= 1) {
      const h = len >> 1;
      for (let k = 0; k < h; k++) {
        const a = -TWO_PI * k / len, c = Math.cos(a), s = Math.sin(a);
        for (let i = k; i < n; i += len) {
          const j = i + h, tr = re[j] * c - im[j] * s, ti = re[j] * s + im[j] * c;
          re[j] = re[i] - tr; im[j] = im[i] - ti; re[i] += tr; im[i] += ti;
        }
      }
    }
    const f = [], db = [];
    for (let i = 1; i < n / 2; i++) { f.push(i * sr / n); db.push(20 * Math.log10(Math.hypot(re[i], im[i]) * 2 / (0.42 * n) + 1e-9)); }
    return { f, db };
  }

  function encodeWav(samples, sr) {
    const n = samples.length, buf = new ArrayBuffer(44 + 2 * n), v = new DataView(buf);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    str(0, 'RIFF'); v.setUint32(4, 36 + 2 * n, true); str(8, 'WAVEfmt ');
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, sr, true); v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    str(36, 'data'); v.setUint32(40, 2 * n, true);
    for (let i = 0; i < n; i++) v.setInt16(44 + 2 * i, Math.round(Math.max(-1, Math.min(1, samples[i])) * 32767), true);
    return buf;
  }

  LP.audio = { fourierPWL, inductorShape, inductorTone, burstShape, burstTone, resonator, pcm, pcmTone, toneAmp, spectrum, encodeWav, snap };
})(typeof window !== 'undefined' ? window : globalThis);
