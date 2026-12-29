// 波形合成与探头模型。所有波形都是数学合成的教学模拟，不含任何实测数据。
window.DebugER = window.DebugER || {};

DebugER.Waves = (function () {
  "use strict";

  const TAU = 2 * Math.PI;
  const NS = 1e-9;
  const mod = (x, m) => ((x % m) + m) % m;

  // 地线电感 L 与探头输入电容 C 构成串联谐振；数值为典型估算。
  const PROBES = {
    long_clip: { label: "普通长地线夹", L: 150e-9, C: 10e-12, Q: 8 },
    spring: { label: "短地弹簧", L: 12e-9, C: 10e-12, Q: 8 },
    diff: { label: "高压差分探头", L: 0, C: 0, Q: 0 },
  };
  const SCOPE_BANDWIDTH = 200e6;

  // edges：单个周期内的快沿 {t, dv, tr}，供地线振铃模型与峰值采样使用。
  const model = (f, edges = [], period = Infinity) => ({
    f,
    period,
    edges: edges.filter((e) => e.dv).sort((a, b) => a.t - b.t),
  });

  function fromSegments(segments, period) {
    const segs = [...segments].sort((a, b) => a.t - b.t);
    if (segs[0].t > 0) segs.unshift({ ...segs[segs.length - 1], t: 0 });
    const at = (s, t) => s.target + (s.v0 - s.target) * Math.exp(-(t - s.t) / s.tau);
    let v = segs[segs.length - 1].target;
    for (let pass = 0; pass < 2; pass++) {
      segs.forEach((s, i) => {
        s.v0 = v;
        v = at(s, i + 1 < segs.length ? segs[i + 1].t : period);
      });
    }
    const f = (t) => {
      const tm = mod(t, period);
      let lo = 0;
      let hi = segs.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (segs[mid].t <= tm) lo = mid;
        else hi = mid - 1;
      }
      return at(segs[lo], tm);
    };
    return model(f, segs.map((s) => ({ t: s.t, dv: s.target - s.v0, tr: 2.2 * s.tau })), period);
  }

  const BUILDERS = {
    dc: (w) => model(() => w.level),

    ripple(w) {
      const T = 1 / w.freq;
      const start = (w.phase || 0) * T;
      const spike = w.spike || 0;
      const tr = (w.edge_ns || 10) * NS;
      const needle = (dt) => spike * (dt < tr ? dt / tr : Math.exp(-(dt - tr) / (2 * tr)));
      const f = (t) => {
        const x = mod(t - start, T);
        const p = x / T;
        const triangle = p < 0.5 ? 2 * p - 0.5 : 1.5 - 2 * p;
        return w.level + w.pp * triangle + (p < 0.5 ? needle(x) : -needle(x - T / 2));
      };
      return model(f, [{ t: start, dv: spike, tr }, { t: mod(start + T / 2, T), dv: -spike, tr }], T);
    },

    sine(w) {
      const { clip_high: hi = Infinity, clip_low: lo = -Infinity } = w;
      return model((t) => Math.min(hi, Math.max(lo, w.offset + w.amp * Math.sin(TAU * w.freq * t))));
    },

    oscillation(w) {
      const envelope = (t) => (w.envelope_freq ? 0.5 - 0.5 * Math.cos(TAU * w.envelope_freq * t) : 1);
      return model((t) => w.level + w.amp * envelope(t) * Math.sin(TAU * w.freq * t));
    },

    pwm(w) {
      const T = 1 / w.freq;
      const tr = (w.edge_ns || 10) * NS;
      const rise = (w.phase || 0) * T;
      const step = w.high - w.low;
      const ring = (dt) =>
        w.ring_freq && dt > 0
          ? (w.ring_amp || 0) * Math.exp(-dt / (w.ring_tau || 3 / w.ring_freq)) * Math.sin(TAU * w.ring_freq * dt)
          : 0;
      const f = (t) => {
        const on = mod(t - rise, T);
        const off = on - w.duty * T;
        if (off < 0) return w.low + step * Math.min(1, on / tr) + ring(on - tr);
        return w.high - step * Math.min(1, off / tr) - 0.4 * ring(off - tr);
      };
      return model(f, [{ t: rise, dv: step, tr }, { t: mod(rise + w.duty * T, T), dv: -step, tr }], T);
    },

    miller(w) {
      const T = 1 / w.freq;
      const start = (w.phase || 0) * T;
      const { t_rise: tr, t_plateau: tp, low, high, plateau } = w;
      const turnOn = (x) => {
        if (x < tr) return low + ((plateau - low) * x) / tr;
        if (x < tr + tp) return plateau;
        return high - (high - plateau) * Math.exp(-(x - tr - tp) / tr);
      };
      const turnOff = (x) => {
        if (x < tr) return high - ((high - plateau) * x) / tr;
        if (x < tr + tp) return plateau;
        return low + (plateau - low) * Math.exp(-(x - tr - tp) / tr);
      };
      const f = (t) => {
        const on = mod(t - start, T);
        return on < w.duty * T ? turnOn(on) : turnOff(on - w.duty * T);
      };
      const end = mod(start + w.duty * T, T);
      return model(f, [{ t: start, dv: plateau - low, tr }, { t: end, dv: plateau - high, tr }], T);
    },

    gate_bump(w) {
      const T = 1 / w.freq;
      const on = (w.phase || 0) * T;
      const off = mod(on + w.duty * T, T);
      const base = fromSegments([{ t: on, target: w.high, tau: w.tau }, { t: off, target: w.low, tau: w.tau }], T);
      const bumpAt = w.bump_phase * T;
      const tr = 10 * NS;
      const f = (t) => {
        const dt = mod(t - bumpAt, T);
        return base.f(t) + w.bump * (dt < tr ? dt / tr : Math.exp(-(dt - tr) / w.bump_tau));
      };
      return model(f, [...base.edges, { t: bumpAt, dv: w.bump, tr }], T);
    },

    hiccup(w) {
      const f = (t) => {
        const x = mod(t, w.period);
        if (x < w.rise) return (w.level * x) / w.rise;
        if (x < w.rise + w.on_time) return w.level;
        return w.level * Math.exp(-(x - w.rise - w.on_time) / w.fall_tau);
      };
      return model(f, [], w.period);
    },

    ramp(w) {
      const T = 1 / w.freq;
      const start = (w.phase || 0) * T;
      const tr = 20 * NS;
      const current = (x) => {
        const bend = w.knee && x > w.knee ? (w.sat_peak - w.peak) * ((x - w.knee) / (1 - w.knee)) ** 2 : 0;
        return w.start + (w.peak - w.start) * x + bend;
      };
      const f = (t) => {
        const on = mod(t - start, T);
        const x = on / (w.duty * T);
        if (x < 1) return current(x) + (w.lead_spike || 0) * Math.exp(-on / (40 * NS));
        return current(1) * Math.max(0, 1 - (on - w.duty * T) / tr);
      };
      const end = mod(start + w.duty * T, T);
      return model(f, [{ t: start, dv: w.start + (w.lead_spike || 0), tr }, { t: end, dv: -current(1), tr }], T);
    },

    pwl(w) {
      const pts = w.points;
      const last = pts[pts.length - 1];
      const f = (t) => {
        const x = w.period ? mod(t, w.period) : t;
        if (x <= pts[0][0]) return pts[0][1];
        if (x >= last[0]) return last[1];
        const i = pts.findIndex((p) => p[0] > x);
        const [t0, v0] = pts[i - 1];
        const [t1, v1] = pts[i];
        return v0 + ((v1 - v0) * (x - t0)) / (t1 - t0);
      };
      return model(f, [], w.period);
    },

    i2c(w) {
      const Tb = 1 / w.freq;
      const start = 2 * Tb;
      const scl = [[0, 1], [start + Tb / 2, 0]];
      const sda = [[0, 1], [start, 0]];
      let t = start + Tb / 2;
      const clock = (level) => {
        sda.push([t + 0.1 * Tb, level]);
        scl.push([t + 0.5 * Tb, 1], [t + Tb, 0]);
        t += Tb;
      };
      for (const byte of w.bytes) {
        for (let bit = 7; bit >= 0; bit--) clock((byte >> bit) & 1);
        clock(w.ack ? 0 : 1);
        if (!w.ack) break;
      }
      sda.push([t + 0.1 * Tb, 0], [t + 0.9 * Tb, 1]);
      scl.push([t + 0.5 * Tb, 1]);
      const events = w.line === "scl" ? scl : sda;
      const segs = events.map(([time, level]) => ({
        t: time,
        target: level ? w.high : w.low,
        tau: level ? w.rise_tau : 15 * NS,
      }));
      return fromSegments(segs, t + 4 * Tb);
    },

    uart(w) {
      const Tb = 1 / w.baud;
      const tau = ((w.edge_ns || 50) * NS) / 2.2;
      const levels = [1];
      for (const byte of w.bytes) {
        levels.push(0);
        for (let bit = 0; bit < 8; bit++) levels.push((byte >> bit) & 1);
        levels.push(w.bad_stop ? 0 : 1);
      }
      const segs = [];
      [...levels, 1].forEach((level, i, all) => {
        if (i === 0 || level !== all[i - 1]) segs.push({ t: i * Tb, target: level ? w.high : w.low, tau });
      });
      return fromSegments(segs, (levels.length + 3) * Tb);
    },
  };

  const build = (wave) => BUILDERS[wave.type](wave);

  function probeRing(probeId) {
    const p = PROBES[probeId];
    if (!p.L) return null;
    const freq = 1 / (TAU * Math.sqrt(p.L * p.C));
    const omega = TAU * freq;
    const rolloff = 1 / (1 + (freq / SCOPE_BANDWIDTH) ** 2);
    return {
      freq,
      tau: p.Q / (Math.PI * freq),
      // 斜坡沿激励二阶谐振的包络上限：沿越慢，激起的振铃越小
      gain: (tr) => Math.min(1, 2 / (omega * tr)) * rolloff,
    };
  }

  function lastEdge(m, t) {
    if (!m.edges.length) return null;
    const periodic = Number.isFinite(m.period);
    const base = periodic ? Math.floor(t / m.period) * m.period : 0;
    const x = t - base;
    for (let i = m.edges.length - 1; i >= 0; i--) {
      if (m.edges[i].t <= x) return { edge: m.edges[i], dt: x - m.edges[i].t };
    }
    if (!periodic) return null;
    const edge = m.edges[m.edges.length - 1];
    return { edge, dt: x + m.period - edge.t };
  }

  // 一列屏幕容纳多个周期时，每列只取一个周期的沿：各周期相同，峰值不变，总量有上限
  function edgeTimes(m, t0, t1, columns) {
    const out = [];
    if (!m.edges.length) return out;
    const periodic = Number.isFinite(m.period);
    const stride = periodic ? Math.max(1, Math.floor((t1 - t0) / columns / m.period)) : 1;
    for (let k = periodic ? Math.floor(t0 / m.period) : 0; ; k += stride) {
      const base = periodic ? k * m.period : 0;
      if (base > t1) break;
      for (const e of m.edges) if (base + e.t >= t0 && base + e.t <= t1) out.push({ t: base + e.t, edge: e });
      if (!periodic) break;
    }
    return out;
  }

  const hash = (n) => {
    const s = Math.sin(n * 12.9898) * 43758.5453;
    return s - Math.floor(s);
  };

  // 返回每列的 min/max（峰值检测）与窗口统计。
  function capture(wave, probeId, t0, span, columns) {
    const m = build(wave);
    const ring = probeRing(probeId);
    const rms = (wave.noise || 0) * (probeId === "diff" ? 1.5 : 1);
    const clean = (t) => {
      let v = m.f(t);
      const last = ring && lastEdge(m, t);
      if (last && last.dt < 12 * ring.tau) {
        v += last.edge.dv * ring.gain(last.edge.tr) * Math.exp(-last.dt / ring.tau) * Math.sin(TAU * ring.freq * last.dt);
      }
      return v;
    };
    const min = new Float64Array(columns).fill(Infinity);
    const max = new Float64Array(columns).fill(-Infinity);
    let sum = 0;
    let seed = 1;
    const put = (col, v) => {
      if (v < min[col]) min[col] = v;
      if (v > max[col]) max[col] = v;
    };
    const per = 8;
    for (let col = 0; col < columns; col++) {
      for (let k = 0; k < per; k++) {
        const v = clean(t0 + ((col + k / per) / columns) * span);
        sum += v;
        put(col, v + rms * 2 * (hash(seed++) + hash(seed++) - 1));
      }
    }
    for (const { t, edge } of edgeTimes(m, t0, t0 + span, columns)) {
      const offsets = [edge.tr];
      if (ring) for (let k = 1; k <= 6; k++) offsets.push((k - 0.5) / (2 * ring.freq));
      for (const dt of offsets) {
        const col = Math.floor(((t + dt - t0) / span) * columns);
        if (col >= 0 && col < columns) put(col, clean(t + dt));
      }
    }
    let lo = Infinity;
    let hi = -Infinity;
    for (let col = 0; col < columns; col++) {
      lo = Math.min(lo, min[col]);
      hi = Math.max(hi, max[col]);
    }
    return { min, max, stats: { min: lo, max: hi, pp: hi - lo, avg: sum / (columns * per) } };
  }

  function biggestEdge(wave, window) {
    const m = build(wave);
    const from = window * 0.02;
    const list = edgeTimes(m, from, Math.min(window, from + m.period), 1);
    return list.reduce((best, e) => (!best || Math.abs(e.edge.dv) > Math.abs(best.edge.dv) ? e : best), null)?.t ?? null;
  }

  return { PROBES, TYPES: Object.keys(BUILDERS), build, capture, probeRing, biggestEdge };
})();
