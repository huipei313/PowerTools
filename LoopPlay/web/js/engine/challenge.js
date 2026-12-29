/*
 * 闯关引擎：按关卡声明随机生成工况与目标，并判分。
 * 生成时仅用一个内部试探补偿器确认“目标可达”，随后丢弃，不返回、不记录，也不提供任何自动求解入口。
 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};

  function rng(seed) {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  const sig = (v, n) => Number(v.toPrecision(n));
  const pick = (r, list) => list[Math.floor(r() * list.length)];

  function draw(r, spec) {
    if (!Array.isArray(spec)) return spec;
    const [lo, hi, mode] = spec;
    return sig(mode === 'lin' ? lo + (hi - lo) * r() : lo * Math.pow(hi / lo, r()), 3);
  }

  function probe(r, level, cfg, base) {
    const op = base.op, rh = base.rhpz.length ? Math.min(...base.rhpz) : Infinity;
    const fs = cfg.digital.enabled ? cfg.digital.fs : op.fsw;
    const cplx = base.pz.plantPoles.filter((p) => p[1] > 0).map((p) => Math.hypot(p[0], p[1]) / (2 * Math.PI));
    const f0 = cplx.length ? cplx[0] : Math.abs(base.pz.plantPoles[0][0]) / (2 * Math.PI);
    const hi = Math.min(fs / 8, rh / 4), fc = hi * (0.45 + 0.5 * r());
    const type = cfg.compensator.type;
    const pz = type === 'type3'
      ? { fi: 1, fz1: f0 * (0.4 + 0.4 * r()), fz2: f0 * (0.7 + 0.4 * r()), fp1: Math.max(fc * 4, fs / 2), fp2: Math.max(fc * 3, Math.min(rh, fs / 2)) }
      : { fi: 1, fz1: Math.min(fc / 4, f0 * (0.6 + 0.6 * r())), fp1: Math.max(fc * 4, fs / 2) };
    const c = JSON.parse(JSON.stringify(cfg));
    c.compensator = { type, form: 'pz', params: pz };
    const sys = LP.loop.assemble(c);
    pz.fi = Math.exp(-LP.loop.evalLoop(sys, fc)[0]);
    const a = LP.loop.analyze(c, { points: 200 });
    if (!a.stable || a.margins.crossings.length !== 1 || !(a.margins.pm >= level.pmFloor + 3) || !(a.margins.gm > level.gmFloor + 1) || a.margins.gmLow < a.margins.gm) return null;
    LP.compensator.pzToRc(type, pz, level.R1);
    return { fc: a.margins.fc, pm: a.margins.pm, gm: a.margins.gm, peak: Math.abs(a.step.peak), rh };
  }

  /** @returns {{seed, levelId, title, config, goals}} */
  function generate(level, seed) {
    const r = rng(seed);
    for (let attempt = 0; attempt < 400; attempt++) {
      const plant = pick(r, level.plants), params = {};
      for (const k of Object.keys(plant.params)) params[k] = draw(r, plant.params[k]);
      const ctype = pick(r, plant.compensators), cfg = {
        schema: 'loopplay/1', name: '闯关 #' + seed,
        topology: { type: plant.type, params },
        compensator: { type: ctype, form: level.form, params: {} },
        sensor: { H: 1 },
        digital: { enabled: !!level.digital, fs: params.fsw, delay: level.digital ? pick(r, level.digital.delays) : 0 },
        filter: { enabled: false }, load: { step: 0.5 }, timeScale: 1,
      };
      let ref = null;
      try {
        const probeCfg = JSON.parse(JSON.stringify(cfg));
        probeCfg.compensator = { type: 'none', params: { K: 1 } };
        const base = LP.loop.analyze(probeCfg, { points: 120 });
        if (base.op.ccm === false) continue;
        ref = probe(r, level, cfg, base);
      } catch (e) { continue; }
      if (!ref) continue;
      const w = level.fcWindow, goals = {
        fcMin: sig(ref.fc / w, 2), fcMax: sig(ref.fc * w, 2),
        pmMin: Math.max(level.pmFloor, Math.min(level.pmCeil, Math.floor(ref.pm - level.pmSlack))),
        gmMin: level.gmFloor,
      };
      if (isFinite(ref.rh)) goals.rhpzRatio = Math.max(level.rhpzRatio, Math.ceil(ref.fc * 1.05 / ref.rh * 100) / 100);
      if (level.peakSlack) goals.peakMax = sig(ref.peak * level.peakSlack, 2);
      const st = level.start[level.form][ctype], start = {};
      for (const k of Object.keys(st)) start[k] = draw(r, st[k]);
      if (level.form === 'rc') start.R1 = level.R1;
      cfg.compensator.params = start;
      const first = judge(LP.loop.analyze(cfg), goals);
      if (first.pass) continue;
      return { seed, levelId: level.id, title: plant.title, config: cfg, goals };
    }
    throw new Error('该种子未能生成可达关卡，请换一个');
  }

  function judge(a, g) {
    const m = a.margins, items = [], fc = m.fc;
    const add = (id, label, ok, value, target, unit) => items.push({ id, label, ok: !!ok, value, target, unit });
    add('stable', '闭环稳定', a.stable, a.stable ? '稳定' : '不稳定', '全部闭环极点稳定', '');
    add('fc', '穿越频率', fc !== null && fc >= g.fcMin && fc <= g.fcMax, fc, [g.fcMin, g.fcMax], 'Hz');
    add('pm', '相位裕量', m.pm !== null && m.pm >= g.pmMin, m.pm, g.pmMin, '°');
    if (g.gmMin) { const gm = Math.min(m.gm, m.gmLow); add('gm', '增益裕量（升/降）', gm >= g.gmMin, gm, g.gmMin, 'dB'); }
    if (g.rhpzRatio && a.rhpz.length) {
      const q = fc / Math.min(...a.rhpz);
      add('rhpz', '抗 RHPZ：fc/fRHPZ', fc !== null && q <= g.rhpzRatio, q, g.rhpzRatio, '');
    }
    if (g.peakMax) add('peak', '负载阶跃峰值偏差', a.stable && Math.abs(a.step.peak) <= g.peakMax, Math.abs(a.step.peak), g.peakMax, 'V');
    return { items, pass: items.every((i) => i.ok) };
  }

  /** 首次提交满分，每多提交一次扣 10%（下限 40%），PM 每超出目标 1° 加 1%（上限 10%）。 */
  function score(level, attempts, analysis, goals) {
    const base = level.points * Math.max(0.4, 1 - 0.1 * (attempts - 1));
    const bonus = Math.min(10, Math.max(0, analysis.margins.pm - goals.pmMin)) / 100;
    return Math.round(base * (1 + bonus));
  }

  function emptyStats() { return { played: 0, submits: 0, wins: 0, streak: 0, bestStreak: 0, total: 0, levels: {} }; }

  /** 校正来自本地存储的统计，损坏或缺失的字段归零。 */
  function restoreStats(raw) {
    const s = emptyStats(), src = raw && typeof raw === 'object' ? raw : {}, count = (v) => (Number.isFinite(v) && v >= 0 ? v : 0);
    for (const k of Object.keys(s)) if (k !== 'levels') s[k] = count(src[k]);
    for (const [id, l] of Object.entries(src.levels || {})) {
      if (id !== '__proto__' && l && typeof l === 'object') s.levels[id] = { played: count(l.played), wins: count(l.wins), best: count(l.best), bestTime: Number.isFinite(l.bestTime) ? l.bestTime : null };
    }
    return s;
  }

  function record(stats, ev) {
    const s = JSON.parse(JSON.stringify(stats)), l = s.levels[ev.level] = s.levels[ev.level] || { played: 0, wins: 0, best: 0, bestTime: null };
    if (ev.type === 'start') { s.played++; l.played++; }
    if (ev.type === 'submit') s.submits++;
    if (ev.type === 'giveup') s.streak = 0;
    if (ev.type === 'win') {
      s.wins++; l.wins++; s.streak++; s.total += ev.score;
      s.bestStreak = Math.max(s.bestStreak, s.streak);
      l.best = Math.max(l.best, ev.score);
      l.bestTime = l.bestTime === null ? ev.seconds : Math.min(l.bestTime, ev.seconds);
    }
    return s;
  }

  LP.challenge = { generate, judge, score, rng, emptyStats, restoreStats, record };
})(typeof window !== 'undefined' ? window : globalThis);
