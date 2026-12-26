/* 环路工作台：参数面板 → 分析 → 指标与四张联动图。每帧最多重算一次。 */
(function (root) {
  'use strict';
  const LP = root.LP, UI = LP.ui, S = LP.schema, { COL, si, el, metric } = UI;
  const $ = (id) => document.getElementById(id);
  const TWO_PI = 2 * Math.PI;
  const state = { cfg: null, a: null, dirty: false, active: true, goals: null, pzMode: 'auto', aux: '', handles: {}, panels: [], locked: false };
  const listeners = [];
  let plots;

  const clone = (o) => JSON.parse(JSON.stringify(o));
  const deg = (v) => (v === null ? '–' : v.toFixed(1) + '°');

  function schedule() {
    if (state.dirty) return;
    state.dirty = true;
    requestAnimationFrame(() => { state.dirty = false; if (state.active) update(); });
  }

  function update() {
    const t0 = performance.now(), err = $('error');
    try {
      state.a = LP.loop.analyze(state.cfg);
      err.hidden = true;
      document.querySelector('#loop-view .plots').classList.remove('stale');
    } catch (e) {
      state.a = null;
      err.textContent = '无法计算：' + e.message;
      err.hidden = false;
      document.querySelector('#loop-view .plots').classList.add('stale');
      $('metrics').replaceChildren(); $('warnings').textContent = '';
      for (const fn of listeners) fn(null);
      return;
    }
    drawMetrics(state.a);
    drawBode(state.a); drawPz(state.a); drawStep(state.a); drawAux(state.a);
    for (const fn of listeners) fn(state.a);
    $('frame').textContent = (performance.now() - t0).toFixed(1) + ' ms';
  }

  // ---------- 指标 ----------
  const MODE = { buck: 'Buck 模式', boost: 'Boost 模式', buckboost: '四管过渡模式' };
  function drawMetrics(a) {
    const m = a.margins, out = [];
    out.push(metric('闭环', a.stable ? '稳定' : '不稳定', '由闭环极点判定', a.stable ? 'ok' : 'alarm'));
    out.push(metric('穿越频率 fc', si(m.fc, 3, 'Hz'), m.crossings.length > 1 ? m.crossings.length + ' 个穿越点' : ''));
    out.push(metric('相位裕量 PM', deg(m.pm), m.fPm ? '@ ' + si(m.fPm, 3, 'Hz') : '', m.pm === null ? '' : m.pm >= 45 ? 'ok' : m.pm > 20 ? 'warn' : 'alarm'));
    out.push(metric('增益裕量 GM', isFinite(m.gm) ? m.gm.toFixed(1) + ' dB' : '∞', m.fGm ? '@ ' + si(m.fGm, 3, 'Hz') : '频段内无 −180° 穿越', m.gm >= 6 ? 'ok' : m.gm > 0 ? 'warn' : 'alarm'));
    if (a.rhpz.length) out.push(metric('RHPZ', si(Math.min(...a.rhpz), 3, 'Hz'), a.idealRhpz ? '无寄生公式 ' + si(a.idealRhpz, 3, 'Hz') : '来自滤波器耦合', 'alarm'));
    const o = a.op;
    if (o && o.fr) {
      out.push(metric('开关频率', si(o.fsw, 4, 'Hz'), 'fr ' + si(o.fr, 3, 'Hz') + '，fn ' + o.fn.toFixed(3)));
      out.push(metric('输出 / 增益', si(o.Vo, 4, 'V'), 'M ' + o.M.toFixed(3) + '，Q ' + o.Q.toFixed(3)));
      out.push(metric('谐振腔', o.inductive ? '感性' : '容性', o.zvs ? '满足 ZVS（死区电荷估算）' : '不满足 ZVS', o.zvs ? 'ok' : o.inductive ? 'warn' : 'alarm'));
    } else if (o) {
      out.push(metric('占空比 D', (o.D * 100).toFixed(1) + '%', o.mode ? MODE[o.mode] : 'IL ' + si(o.IL, 3, 'A') + '，ΔIL ' + si(o.dIL, 3, 'A')));
    }
    out.push(a.step.kind === 'load'
      ? metric('阶跃峰值偏差', a.stable ? si(a.step.peak, 3, 'V') : '发散', a.stable ? '±5% 恢复 ' + si(a.step.settle, 3, 's') : '')
      : metric('阶跃超调', a.stable ? (Math.max(0, Math.max(...a.step.y) - 1) * 100).toFixed(1) + '%' : '发散', a.stable ? '调节时间 ' + si(a.step.settle, 3, 's') : ''));
    if (a.filter) {
      const f = a.filter, t = { ok: ['ok', '裕量 ≥ 6 dB'], warn: ['warn', '裕量不足 6 dB'], alarm: ['alarm', '不满足 Middlebrook 判据'] }[f.level];
      out.push(metric('|Zout,f| / |Zin,c|', f.ratio.toPrecision(3), t[1] + ' @ ' + si(f.f, 3, 'Hz'), t[0]));
    }
    $('metrics').replaceChildren(...out);
    const w = a.warnings.slice();
    if (a.filter && a.filter.level !== 'ok') w.unshift('输入滤波器阻抗比 ' + (a.filter.level === 'alarm' ? '超过 1，存在失稳风险' : '超过 0.5，裕量偏小'));
    if (state.cfg.topology.type === 'llc') w.push('LLC 环路为准静态近似，仅在远低于开关频率及拍频处可信');
    $('warnings').textContent = w.join('；');
  }

  // ---------- Bode ----------
  function drawBode(a) {
    const p = plots.bode.begin(), L = 46, R = 12, top = 8, gap = 10, bottom = 20;
    const H = p.h - top - gap - bottom, hm = Math.round(H * 0.56), W = p.w - L - R, x = [a.f[0], a.f[a.f.length - 1]];
    let hi = -Infinity, lo = Infinity;
    for (const v of a.magDb) { hi = Math.max(hi, v); lo = Math.min(lo, v); }
    hi = Math.min(120, Math.max(20, Math.ceil(hi / 20) * 20)); lo = Math.max(-100, Math.min(-20, Math.floor(lo / 20) * 20));
    const m = p.axes({ rect: [L, top, W, hm], x, y: [lo, hi], logX: true, hideX: true, unitY: 'dB' });
    let pl = Math.floor(Math.min(...a.phase, -180) / 90 - 0.02) * 90, ph = Math.ceil(Math.max(...a.phase, -90) / 90 + 0.02) * 90;
    pl = Math.max(pl, -720); ph = Math.min(Math.max(ph, pl + 180), 360);
    const st = ph - pl > 540 ? 180 : 90, ticks = [];
    for (let v = Math.ceil(pl / st) * st; v <= ph; v += st) ticks.push(v);
    const q = p.axes({ rect: [L, top + hm + gap, W, H - hm], x, y: [pl, ph], logX: true, yTicks: ticks, yFmt: String, unitX: 'Hz', unitY: '相位 °' });
    if (state.goals) {
      const x0 = Math.max(L, m.X(state.goals.fcMin)), x1 = Math.min(L + W, m.X(state.goals.fcMax));
      if (x1 > x0) { p.g.fillStyle = 'rgba(99,214,139,.13)'; p.g.fillRect(x0, top, x1 - x0, hm); }
      p.hline(q, -180 + state.goals.pmMin, COL.c4, [2, 5]);
    }
    p.hline(m, 0, '#5b7079', []); p.hline(q, -180, '#5b7079', []);
    p.line(m, a.f, a.clDb, COL.c2, 1.2);
    p.line(m, a.f, a.magDb, COL.c1, 2);
    p.line(q, a.f, a.phase, COL.c3, 2);
    const mar = a.margins;
    for (const f of a.rhpz) { p.vline(m, f, COL.alarm, 'RHPZ ' + si(f, 3, 'Hz'), 1); p.vline(q, f, COL.alarm); }
    if (a.sys.digital) p.vline(m, a.sys.fs / 2, COL.text, 'fs/2', 3);
    if (mar.fGm) {
      p.vline(q, mar.fGm, COL.text); p.vline(m, mar.fGm, COL.text, 'GM ' + mar.gm.toFixed(1) + ' dB', 2);
      p.rule(m.X(mar.fGm), m.Y(0), m.X(mar.fGm), Math.max(top, Math.min(top + hm, m.Y(-mar.gm))), COL.bright, []);
    }
    if (mar.fc) { p.vline(m, mar.fc, COL.c1, 'fc ' + si(mar.fc, 3, 'Hz'), 0); p.vline(q, mar.fc, COL.c1); p.dot(m.X(mar.fc), m.Y(0), COL.c1); }
    if (mar.fPm) {
      const px = q.X(mar.fPm), y1 = q.Y(Math.max(pl, mar.pm - 180));
      p.rule(px, q.Y(-180), px, y1, COL.bright, []); p.dot(px, y1, COL.c3);
      p.text('PM ' + deg(mar.pm), px + 6, (q.Y(-180) + y1) / 2, COL.bright, L + W);
    }
    let row = 0;
    for (const h of compHandles().sort((u, v) => u.f - v.f)) {
      const px = m.X(h.f), y = top + 13 + 17 * (row++ % 2);
      if (px < L || px > L + W) continue;
      (h.zero ? p.zero : p.pole).call(p, px, y, COL.c4, true);
      p.text(h.key, px + 9, y, COL.c4, L + W);
      p.handles.push({ x: px, y, key: h.key, toF: (xx) => m.invX(xx) });
    }
  }

  function compHandles() {
    const c = state.cfg.compensator;
    if (c.form !== 'pz') return [];
    return Object.keys(c.params).filter((k) => /^f[zp]/.test(k)).map((k) => ({ key: k, f: c.params[k], zero: k[1] === 'z' }));
  }

  function dragHandle(h, x) {
    const f = h.toF(x);
    if (!(f > 0) || !isFinite(f)) return;
    state.cfg.compensator.params[h.key] = Number(Math.min(5e6, Math.max(1, f)).toPrecision(4));
    state.panels.comp.refresh();
    schedule();
  }

  // ---------- 零极点 ----------
  function drawPz(a) {
    const p = plots.pz.begin(), pz = a.pz, Ts = a.sys.Ts;
    const mode = !pz.digital ? 's' : state.pzMode === 'auto' ? 'z' : state.pzMode;
    for (const b of $('pz-mode').children) b.disabled = !pz.digital && b.dataset.id === 'z';
    const ln = (z) => { const r = Math.hypot(z[0], z[1]); return r > 1e-12 ? [Math.log(r) / Ts, Math.atan2(z[1], z[0]) / Ts] : null; };
    const ez = (s) => { const r = Math.exp(s[0] * Ts); return [r * Math.cos(s[1] * Ts), r * Math.sin(s[1] * Ts)]; };
    const toS = (list) => list.map(ln).filter(Boolean);
    const set = mode === 's' ? {
      pp: pz.plantDomain === 's' ? pz.plantPoles : toS(pz.plantPoles), pzz: pz.plantDomain === 's' ? pz.plantZeros : toS(pz.plantZeros),
      cp: pz.ctrlPolesS, cz: pz.ctrlZerosS, cl: pz.digital ? toS(pz.closed) : pz.closed,
    } : {
      pp: pz.plantDomain === 'z' ? pz.plantPoles : pz.plantPoles.map(ez), pzz: pz.plantDomain === 'z' ? pz.plantZeros : [],
      cp: pz.ctrlPoles, cz: pz.ctrlZeros, cl: pz.closed,
    };
    let X, Y;
    const L = 46, rect = [L, 8, p.w - L - 12, p.h - 28];
    if (mode === 's') {
      const mags = [].concat(...Object.values(set)).map((r) => Math.hypot(r[0], r[1])).filter((v) => v > 1e-9);
      const x0 = (mags.length ? Math.min(...mags) : 1) / 2, big = (mags.length ? Math.max(...mags) : 10) * 2;
      const fwd = (v) => Math.sign(v) * Math.log10(1 + Math.abs(v) / x0), inv = (t) => Math.sign(t) * (Math.pow(10, Math.abs(t)) - 1) * x0;
      const lim = fwd(big), ticks = [0], e0 = Math.ceil(Math.log10(x0 * 2)), e1 = Math.floor(Math.log10(big)), step = Math.max(1, Math.ceil((e1 - e0 + 1) / 3));
      for (let e = e1; e >= e0; e -= step) ticks.push(fwd(Math.pow(10, e)), -fwd(Math.pow(10, e)));
      const fmt = (t) => (t === 0 ? '0' : si(inv(t), 2));
      const m = p.axes({ rect, x: [-lim, lim], y: [-lim, lim], xTicks: ticks, yTicks: ticks, xFmt: fmt, yFmt: fmt, unitX: 'σ rad/s（对称对数）', unitY: 'jω' });
      X = (r) => m.X(fwd(r[0])); Y = (r) => m.Y(fwd(r[1]));
      p.g.fillStyle = 'rgba(255,107,87,.07)'; p.g.fillRect(m.X(0), rect[1], rect[0] + rect[2] - m.X(0), rect[3]);
      p.hline(m, 0, '#4a5e67', []); p.vline(m, 0, '#4a5e67', '', 0, []);
      for (const h of compHandles()) {
        const r = [-TWO_PI * h.f, 0];
        p.handles.push({ x: X(r), y: Y(r), key: h.key, toF: (x) => -inv(m.invX(x)) / TWO_PI });
      }
    } else {
      const s = Math.min(rect[2], rect[3]), k = 1.25, ax = k * rect[2] / s, ay = k * rect[3] / s;
      const m = p.axes({ rect, x: [-ax, ax], y: [-ay, ay], plain: true, unitX: 'Re z', unitY: 'Im z' });
      const lim = (v, w) => Math.max(-w * 0.98, Math.min(w * 0.98, v));
      X = (r) => m.X(lim(r[0], ax)); Y = (r) => m.Y(lim(r[1], ay));
      p.hline(m, 0, '#4a5e67', []); p.vline(m, 0, '#4a5e67', '', 0, []);
      p.g.strokeStyle = COL.text; p.g.beginPath(); p.g.arc(m.X(0), m.Y(0), m.X(1) - m.X(0), 0, 7); p.g.stroke();
    }
    for (const r of set.pzz) p.zero(X(r), Y(r), r[0] > 0 && mode === 's' ? COL.alarm : COL.c1);
    for (const r of set.pp) p.pole(X(r), Y(r), COL.c1);
    for (const r of set.cz) p.zero(X(r), Y(r), COL.c4, true);
    for (const r of set.cp) p.pole(X(r), Y(r), COL.c4, true);
    for (const r of set.cl) {
      const bad = mode === 's' ? r[0] > 0 : Math.hypot(r[0], r[1]) > 1;
      p.g.fillStyle = bad ? COL.alarm : COL.c2; p.g.fillRect(X(r) - 3, Y(r) - 3, 6, 6);
    }
    let lx = L + 8;
    for (const [s, c] of [['对象', COL.c1], ['补偿器', COL.c4], ['■ 闭环极点', COL.c2]]) { p.text(s, lx, rect[1] + rect[3] - 24, c); lx += p.g.measureText(s).width + 14; }
  }

  // ---------- 阶跃 ----------
  function drawStep(a) {
    const s = a.step, p = plots.step.begin(), L = 56, rect = [L, 8, p.w - L - 12, p.h - 28];
    $('step-title').textContent = s.kind === 'load' ? '负载阶跃响应 ΔVo（+' + si(s.amp, 3, 'A') + '，小信号模型）' : '单位参考阶跃响应（闭环）';
    const n = a.stable ? s.y.length : Math.ceil(s.y.length * 0.5);
    let lo = Math.min(0, ...s.y.slice(0, n)), hi = Math.max(s.kind === 'load' ? 0 : 1, ...s.y.slice(0, n));
    if (!isFinite(lo) || !isFinite(hi)) { lo = -1; hi = 1; }
    const pad = (hi - lo) * 0.12 || 1;
    const m = p.axes({ rect, x: [0, s.t[s.t.length - 1]], y: [lo - pad, hi + pad], unitX: 't / s', unitY: s.kind === 'load' ? 'V' : '' });
    p.hline(m, s.kind === 'load' ? 0 : 1, '#5b7079', []);
    p.line(m, s.t, s.y, a.stable ? COL.c1 : COL.alarm, 2);
    if (a.stable) {
      const base = s.kind === 'load' ? 0 : 1;
      p.dot(m.X(s.tPeak), m.Y(base + s.peak), COL.bright, 3);
      if (s.kind === 'load') p.text(si(s.peak, 3, 'V'), m.X(s.tPeak) + 8, m.Y(s.peak), COL.bright, L + rect[2]);
      p.vline(m, s.settle, COL.text, '±5% ' + si(s.settle, 3, 's'), 0);
    } else p.text('闭环不稳定，响应发散', L + 12, rect[1] + 26, COL.alarm);
  }

  // ---------- 辅助面板 ----------
  const AUX = { gain: ['LLC 增益', 'LLC 增益曲线（FHA）'], imp: ['阻抗', '输入滤波器阻抗比'], comp: ['实现', '补偿器实现'] };
  let auxKey = '', auxSelect = null;
  function drawAux(a) {
    const avail = [];
    if (a.op && a.op.fr) avail.push('gain');
    if (a.filter) avail.push('imp');
    avail.push('comp');
    const cur = avail.includes(state.aux) ? state.aux : avail[0], key = avail.join();
    if (key !== auxKey) { auxKey = key; auxSelect = UI.segment($('aux-mode'), avail.map((k) => [k, AUX[k][0]]), (id) => { state.aux = id; schedule(); }); }
    auxSelect(cur);
    $('aux-title').textContent = AUX[cur][1];
    $('cv-aux').hidden = cur === 'comp'; $('aux-text').hidden = cur !== 'comp';
    if (cur === 'gain') drawLlc(a); else if (cur === 'imp') drawImpedance(a); else drawComp(a);
  }

  function drawLlc(a) {
    const p = plots.aux.begin(), o = a.op, { gain, boundaryQ } = LP.topologies.llc, Ln = o.Ln;
    const rect = [40, 8, p.w - 52, p.h - 28], x = [0.3, 2.5], top = Math.min(4, Math.max(2, Math.ceil(o.M * 1.4 * 2) / 2));
    const m = p.axes({ rect, x, y: [0, top], plain: true, unitX: 'fn = fs/fr', unitY: 'M' });
    const bx = [], by = [];
    p.clip(m, (g) => {
      for (let px = 0; px < rect[2]; px += 2) {
        const fn = m.invX(rect[0] + px), qb = boundaryQ(fn, Ln);
        const mb = qb === Infinity ? 0 : Number.isNaN(qb) ? top : Math.min(top, gain(fn, qb, Ln));
        const y = m.Y(mb), y0 = rect[1] + rect[3];
        g.fillStyle = 'rgba(255,107,87,.16)'; g.fillRect(rect[0] + px, y, 2, y0 - y);
        g.fillStyle = 'rgba(99,214,139,.10)'; g.fillRect(rect[0] + px, rect[1], 2, y - rect[1]);
        if (isFinite(qb)) { bx.push(fn); by.push(gain(fn, qb, Ln)); }
      }
    });
    const xs = [];
    for (let i = 0; i <= 260; i++) xs.push(x[0] + (x[1] - x[0]) * i / 260);
    for (const q of [0.1, 0.2, 0.4, 0.7, 1, 1.5]) p.line(m, xs, xs.map((f) => gain(f, q, Ln)), '#4d646e', 1);
    p.line(m, bx, by, COL.alarm, 1.6, [5, 4]);
    p.line(m, xs, xs.map((f) => gain(f, o.Q, Ln)), COL.c1, 2.2);
    p.hline(m, o.Mreq, COL.c2); p.vline(m, 1, COL.text, 'fr', 0);
    p.dot(m.X(o.fn), m.Y(o.M), o.zvs ? COL.c4 : COL.alarm, 5);
    p.text('工作点 Q=' + o.Q.toFixed(2) + ' M=' + o.M.toFixed(2), m.X(o.fn) + 9, m.Y(o.M) - 13, COL.bright, rect[0] + rect[2]);
    p.text('容性区（失去 ZVS）', rect[0] + 8, rect[1] + rect[3] - 26, COL.alarm);
    p.text('感性区（可 ZVS）', rect[0] + rect[2] - 116, rect[1] + 12, COL.c4);
  }

  function drawImpedance(a) {
    const p = plots.aux.begin(), z = a.filter, rect = [50, 8, p.w - 62, p.h - 28];
    const all = z.zo.concat(z.zin).filter((v) => v > 0 && isFinite(v));
    const lo = Math.pow(10, Math.max(-5, Math.floor(Math.log10(Math.min(...all))))), hi = Math.pow(10, Math.min(5, Math.ceil(Math.log10(Math.max(...all)))));
    const m = p.axes({ rect, x: [a.f[0], a.f[a.f.length - 1]], y: [lo, Math.max(hi, lo * 10)], logX: true, logY: true, unitX: 'Hz', unitY: 'Ω' });
    p.line(m, a.f, z.zin, COL.c2, 2); p.line(m, a.f, z.zo, z.level === 'ok' ? COL.c4 : z.level === 'warn' ? COL.warn : COL.alarm, 2);
    p.vline(m, z.f, COL.text, '最差比 ' + z.ratio.toPrecision(3), 0);
    p.text('|Zin,c| 闭环输入阻抗', rect[0] + 8, rect[1] + 26, COL.c2); p.text('|Zout,f| 滤波器输出阻抗', rect[0] + 8, rect[1] + 42, COL.c4);
  }

  let compSig = '';
  function drawComp(a) {
    const c = state.cfg.compensator, sig = JSON.stringify([c, a.sys.digital, a.sys.Ts]);
    if (sig === compSig) return;
    compSig = sig;
    const rows = [], add = (k, v) => rows.push(el('tr', {}, el('td', {}, k), el('td', {}, v)));
    let note = '';
    if (a.sys.digital) {
      const d = LP.compensator.difference(a.sys.ctrl);
      d.b.forEach((v, i) => add('b' + i, v.toPrecision(8)));
      d.a.forEach((v, i) => { if (i) add('a' + i, v.toPrecision(8)); });
      note = 'Tustin 离散化，Ts = ' + si(a.sys.Ts, 4, 's') + '。差分方程 u[k] = Σ bᵢ·e[k−i] − Σ aᵢ·u[k−i]。';
    } else if (c.type === 'type2' || c.type === 'type3') {
      try {
        if (c.form === 'pz') {
          const r = LP.compensator.pzToRc(c.type, c.params, 1e4);
          for (const k of Object.keys(r)) add(k, si(r[k], 4, k[0] === 'R' ? 'Ω' : 'F'));
          note = '由零极点换算的等效元件值（取 R1 = 10 kΩ，理想运放，理论计算）。';
        } else {
          const r = LP.compensator.rcToPz(c.type, c.params);
          for (const k of ['fi', 'fz1', 'fz2', 'fp1', 'fp2']) if (r[k]) add(k, si(r[k], 4, 'Hz'));
          note = '由元件值换算的零极点（理想运放，理论计算）。';
        }
      } catch (e) { note = e.message; }
    } else for (const k of Object.keys(c.params)) add(k, si(c.params[k], 4));
    $('aux-text').replaceChildren(el('table', {}, el('tbody', {}, ...rows)), el('p', {}, note));
  }

  // ---------- 面板装配 ----------
  function rebuild() {
    const c = state.cfg, topo = S.topologies[c.topology.type], comp = S.compensators[c.compensator.type], P = state.panels = {};
    $('topo').value = c.topology.type; $('comp').value = c.compensator.type;
    const forms = Object.keys(comp.forms), names = { pz: '零极点', rc: '阻容', gain: '增益' };
    $('comp-form').replaceChildren(...forms.map((f) => el('option', { value: f }, names[f])));
    $('comp-form').value = c.compensator.form; $('comp-form').hidden = forms.length < 2;
    P.topo = UI.fields($('topo-fields'), topo.fields, c.topology.params, schedule);
    P.comp = UI.fields($('comp-fields'), comp.forms[c.compensator.form], c.compensator.params, schedule);
    P.digital = UI.fields($('digital-fields'), S.digital, c.digital, schedule);
    P.filter = UI.fields($('filter-fields'), S.filter, c.filter, schedule);
    const misc = $('misc-fields'), boxes = [el('div'), el('div'), el('div')];
    misc.replaceChildren(...boxes);
    P.sensor = UI.fields(boxes[0], S.sensor, c.sensor, schedule);
    P.load = UI.fields(boxes[1], S.load, c.load, schedule);
    P.top = UI.fields(boxes[2], S.top, c, schedule);
    document.querySelector('[data-power]').hidden = c.topology.type === 'custom';
    applyLock();
    schedule();
  }

  function applyLock() {
    for (const k of Object.keys(state.panels)) if (k !== 'comp') state.panels[k].lock(state.locked);
    for (const id of ['topo', 'comp', 'comp-form']) $(id).disabled = state.locked;
  }

  function setConfig(cfg) { state.cfg = S.normalize(cfg); rebuild(); }

  function changeTopology(type) {
    const match = LP.presets.find((p) => p.data.topology.type === type), c = state.cfg;
    const next = clone(match ? match.data : { compensator: c.compensator });
    setConfig({
      schema: 'loopplay/1', name: S.topologies[type].name, topology: { type, params: match ? next.topology.params : {} },
      compensator: next.compensator, load: c.load, digital: match ? next.digital : c.digital,
    });
  }

  function changeForm(form) {
    const c = state.cfg.compensator;
    try {
      c.params = form === 'rc' ? LP.compensator.pzToRc(c.type, c.params, 1e4) : LP.compensator.rcToPz(c.type, c.params);
      for (const k of Object.keys(c.params)) c.params[k] = Number(c.params[k].toPrecision(5));
    } catch (_) { c.params = S.defaults(S.compensators[c.type].forms[form]); }
    c.form = form;
    rebuild();
  }

  function init() {
    plots = { bode: new UI.Plot($('cv-bode')), pz: new UI.Plot($('cv-pz')), step: new UI.Plot($('cv-step')), aux: new UI.Plot($('cv-aux')) };
    plots.bode.enableDrag(dragHandle); plots.pz.enableDrag(dragHandle);
    for (const [id, map] of [['topo', S.topologies], ['comp', S.compensators]]) $(id).append(...Object.keys(map).map((k) => el('option', { value: k }, map[k].name)));
    $('topo').addEventListener('change', (e) => changeTopology(e.target.value));
    $('comp').addEventListener('change', (e) => { state.cfg.compensator = { type: e.target.value }; setConfig(state.cfg); });
    $('comp-form').addEventListener('change', (e) => changeForm(e.target.value));
    UI.segment($('pz-mode'), [['auto', '自动'], ['s', 'S 域'], ['z', 'Z 域']], (id) => { state.pzMode = id; schedule(); })('auto');
    new ResizeObserver(schedule).observe(document.querySelector('#loop-view .plots'));
  }

  LP.ui.loopView = {
    init, setConfig, schedule,
    config: () => clone(state.cfg), analysis: () => state.a,
    onUpdate: (fn) => listeners.push(fn),
    setActive(v) { state.active = v; if (v) schedule(); },
    setLocked(v) { state.locked = v; applyLock(); },
    setGoals(g) { state.goals = g; schedule(); },
  };
})(window);
