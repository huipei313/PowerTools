/* 听觉实验室：参数 → 合成缓冲 → Web Audio 循环播放（交叉淡化切换）→ 波形/频谱/分岔图 → WAV。 */
(function (root) {
  'use strict';
  const LP = root.LP, UI = LP.ui, { el, si, COL, metric } = UI, A = LP.audio;
  const $ = (id) => document.getElementById(id), SR = 48000;
  const num = (key, label, unit, min, max, def, scale) => ({ key, label, unit, min, max, def, scale: scale || 'log', kind: 'num', bounds: [min, max] });

  const MODES = {
    ccm: {
      name: 'CCM / DCM 电感电流', desc: '负载降到临界值以下时，电流出现归零平台，谐波结构与音色随之改变。',
      fields: [num('f0', '可听基频', 'Hz', 60, 2000, 220), num('M', '变比 Vo/Vin', '', 0.05, 0.95, 0.3, 'lin'), num('load', '负载 / 临界负载', '×', 0.02, 3, 1.6)],
      quick: [['CCM', { load: 1.6 }], ['临界', { load: 1 }], ['DCM', { load: 0.25 }], ['深度 DCM', { load: 0.05 }]],
      render: (p) => A.inductorTone({ f0: p.f0, M: p.M, load: p.load, sr: SR, seconds: 1 }), aux: '谐波幅度对比',
    },
    burst: {
      name: '轻载 Burst / 跳周期啸叫', desc: '开关频率本身听不见，听到的是 Burst 重复频率激励陶瓷电容或变压器的机械谐振（唯象模型）。',
      fields: [
        num('fBurst', 'Burst 频率', 'Hz', 200, 18000, 1200), num('duty', 'Burst 占空', '', 0.05, 0.9, 0.3, 'lin'),
        num('fRes', '机械谐振频率', 'Hz', 500, 18000, 4200), num('Q', '谐振 Q', '', 1, 40, 10), num('mix', '谐振占比', '', 0, 1, 0.7, 'lin'),
      ],
      quick: [['扫频 200 Hz–18 kHz', { sweep: true }], ['定频', { sweep: false }]],
      render: (p) => A.burstTone(Object.assign({}, p, { sr: SR, seconds: p.sweep ? 8 : 1, fStart: 200, fStop: 18000 })), aux: '机械谐振响应',
    },
    pcm: {
      name: '峰值电流模式次谐波', desc: '恒定峰值参考的 Boost 精确逐周期映射。占空比越过约 0.5 且斜坡补偿不足时，电流先倍周期、再进入长周期或混沌；增大斜坡补偿即可拉回稳定。输出电容纹波使实际起点略早于 0.5。',
      fields: [num('fsw', '可听开关频率', 'Hz', 100, 4000, 880), num('D', '占空比 D', '', 0.1, 0.9, 0.42, 'lin'), num('mc', '斜坡补偿 ma/m2', '', 0, 1.2, 0, 'lin')],
      quick: [['D=0.42 稳定', { D: 0.42, mc: 0 }], ['D=0.52 倍周期', { D: 0.52, mc: 0 }], ['D=0.70 混沌', { D: 0.7, mc: 0 }], ['加斜坡 0.5', { mc: 0.5 }]],
      render: (p) => A.pcmTone({ fsw: p.fsw, D: p.D, mc: p.mc, sr: SR, seconds: 1 }), aux: '分岔图：谷值电流随占空比 D',
    },
  };

  const params = {};
  for (const k of Object.keys(MODES)) params[k] = LP.schema.defaults(MODES[k].fields);
  params.burst.sweep = false;
  const st = { mode: 'ccm', tone: null, ctx: null, master: null, node: null, timer: 0, playing: false, active: false };
  let plots, panel;

  // ---------- 播放 ----------
  function ensureContext() {
    if (st.ctx) return;
    st.ctx = new (root.AudioContext || root.webkitAudioContext)();
    st.master = st.ctx.createGain();
    st.master.connect(st.ctx.destination);
    volume();
  }
  function volume() { if (st.master) { const v = Number($('au-vol').value) / 100; st.master.gain.setTargetAtTime(v * v, st.ctx.currentTime, 0.02); } }

  function fadeOut(n) {
    const t = st.ctx.currentTime;
    n.g.gain.cancelScheduledValues(t); n.g.gain.setTargetAtTime(0, t, 0.012); n.src.stop(t + 0.1);
  }

  function playBuffer() {
    const y = st.tone.samples, buf = st.ctx.createBuffer(1, y.length, SR), src = st.ctx.createBufferSource(), g = st.ctx.createGain();
    buf.copyToChannel(y, 0);
    src.buffer = buf; src.loop = true; src.connect(g); g.connect(st.master);
    g.gain.value = 0; g.gain.setTargetAtTime(1, st.ctx.currentTime, 0.012);
    src.start();
    if (st.node) fadeOut(st.node);
    st.node = { src, g };
  }

  function toggle(force) {
    const on = force === undefined ? !st.playing : force;
    if (on) { ensureContext(); st.ctx.resume(); if (!st.tone) render(); playBuffer(); } else if (st.node) { fadeOut(st.node); st.node = null; }
    st.playing = on;
    $('au-play').textContent = on ? '停止' : '播放';
  }

  // ---------- 渲染 ----------
  function render() {
    const p = params[st.mode];
    st.tone = MODES[st.mode].render(p);
    st.spec = A.spectrum(st.tone.samples, SR, 16384);
    if (st.playing) playBuffer();
    draw();
  }
  function changed() { clearTimeout(st.timer); st.timer = setTimeout(render, 40); }

  function periodic(pts, n) {
    const xs = [], ys = [];
    for (let k = 0; k < n; k++) for (const [t, y] of pts) { xs.push(k + t); ys.push(y); }
    xs.push(n); ys.push(pts[0][1]);
    return [xs, ys];
  }

  function draw() {
    if (!st.active || !st.tone) return;
    const p = params[st.mode], w = plots.wave.begin(), rect = [46, 8, w.w - 58, w.h - 28], out = [];
    if (st.mode === 'ccm') {
      const s = st.tone.shape, [xs, ys] = periodic(s.pts, 4), hi = Math.max(...ys) * 1.15;
      const m = w.axes({ rect, x: [0, 4], y: [0, hi], plain: true, unitX: 't / T', unitY: 'iL（归一化）' });
      w.line(m, xs, ys, s.mode === 'CCM' ? COL.c1 : COL.c2, 2.2); w.hline(m, s.avg, COL.text);
      w.text('平均值 ' + s.avg.toFixed(3), rect[0] + 10, m.Y(s.avg) - 10, COL.text);
      out.push(metric('导通模式', s.mode, s.mode === 'DCM' ? '电流归零，断续' : '电流连续'), metric('导通占比 D1', (s.d1 * 100).toFixed(1) + '%', '续流 ' + (s.d2 * 100).toFixed(1) + '%'), metric('播放基频', si(st.tone.f0, 4, 'Hz'), '按比例降频映射至可听范围（非真实开关频率）'));
    } else if (st.mode === 'burst') {
      const y = st.tone.samples, f = p.sweep ? 200 : p.fBurst, n = Math.min(y.length, Math.round(SR * 6 / f)), xs = [], ys = [];
      for (let i = 0; i < n; i++) { xs.push(i / SR); ys.push(y[i]); }
      const m = w.axes({ rect, x: [0, n / SR], y: [-1, 1], yTicks: [-1, -0.5, 0, 0.5, 1], yFmt: String, unitX: 't / s', unitY: '声压（归一化）' });
      w.line(m, xs, ys, COL.c1, 1.8);
      out.push(metric('Burst 频率', p.sweep ? '200 Hz–18 kHz' : si(st.tone.f0, 4, 'Hz'), p.sweep ? '8 s 对数扫频' : '单频循环'), metric('机械谐振', si(p.fRes, 3, 'Hz'), 'Q = ' + p.Q.toFixed(1)), metric('激励落在谐振', p.sweep ? '扫过' : Math.abs(p.fBurst / p.fRes - 1) < 1 / p.Q ? '是' : '否', '基波与谐振频率之比 ' + (p.sweep ? '–' : (p.fBurst / p.fRes).toFixed(2))));
    } else {
      const { pcm } = A, sys = pcm.system(p.D, p.mc), { m1, ic } = sys, seq = st.tone.seq.slice(0, 16), xs = [], ys = [], rx = [], ry = [];
      seq.forEach((c, k) => {
        xs.push(k, k + c.ton); ys.push(c.i0, c.peak);
        for (let j = 1; j < 8; j++) { const t = (1 - c.ton) * j / 8; xs.push(k + c.ton + t); ys.push(Math.max(0, sys.off(c.peak, c.vp, t)[0])); }
        rx.push(k, k + 1, NaN); ry.push(ic, ic - p.mc, NaN);
      });
      xs.push(16); ys.push(seq[15].valley);
      const m = w.axes({ rect, x: [0, 16], y: [0, Math.max(ic, ...ys) * 1.12], plain: true, unitX: 't / T', unitY: 'iL 与控制量' });
      w.line(m, rx, ry, COL.c3, 1.2, [4, 3]); w.line(m, xs, ys, COL.c1, 2.2);
      const rho = pcm.spectralRadius(p.D, p.mc), ok = rho < 1, P = st.tone.period;
      out.push(metric('电流环', ok ? '稳定' : '次谐波振荡', '逐周期映射谱半径 ' + rho.toFixed(3), ok ? 'ok' : 'alarm'), metric('轨道周期', P ? P + ' T' : '混沌/长周期', P === 2 ? '出现 fsw/2 分量' : ''), metric('临界斜坡 ma/m2', pcm.criticalMc(p.D).toFixed(3), '电流环近似公式，当前 ' + p.mc.toFixed(3)), metric('m1 / m2', m1.toFixed(3), '导通/关断斜率比'));
    }
    $('au-metrics').replaceChildren(...out);
    drawSpectrum(); drawAuxPlot(p);
  }

  function drawSpectrum() {
    const p = plots.spec.begin(), m = p.axes({ rect: [46, 8, p.w - 58, p.h - 28], x: [40, 22000], y: [-100, 0], logX: true, unitX: 'Hz', unitY: 'dBFS' });
    p.line(m, st.spec.f, st.spec.db, COL.c2, 1.3);
    if (st.mode === 'pcm') { p.vline(m, st.tone.f0, COL.text, 'fsw', 1); p.vline(m, st.tone.f0 / 2, COL.alarm, 'fsw/2', 2); }
    if (st.mode === 'burst') p.vline(m, params.burst.fRes, COL.warn, '机械谐振', 1);
  }

  let bif = { mc: null, pts: null };
  function drawAuxPlot(p) {
    const q = plots.aux.begin(), rect = [46, 8, q.w - 58, q.h - 28];
    $('au-aux-title').textContent = MODES[st.mode].aux;
    if (st.mode === 'ccm') {
      const m = q.axes({ rect, x: [0, 20.5], y: [-80, 0], xTicks: [1, 5, 10, 15, 20], unitX: '谐波次数', unitY: 'dB（相对各自基波）' });
      [[1.5, COL.c1, -3], [Math.min(p.load, 0.999), COL.c2, 3]].forEach(([ld, c, dx]) => {
        const co = A.fourierPWL(A.inductorShape(p.M, ld).pts, 20), h1 = Math.hypot(...co[0]);
        q.g.fillStyle = c;
        co.forEach((v, i) => { const y = m.Y(Math.max(-80, 20 * Math.log10(Math.hypot(...v) / h1 + 1e-9))); q.g.fillRect(m.X(i + 1) + dx - 2, y, 4, rect[1] + rect[3] - y); });
      });
      q.text('CCM', rect[0] + rect[2] - 110, rect[1] + 12, COL.c1); q.text(p.load < 1 ? 'DCM（当前）' : '临界', rect[0] + rect[2] - 78, rect[1] + 12, COL.c2);
    } else if (st.mode === 'burst') {
      const r = A.resonator(p.fRes, p.Q, p.mix), f = [], y = [];
      for (let i = 0; i <= 300; i++) { const v = 200 * Math.pow(100, i / 300); f.push(v); y.push(20 * Math.log10(Math.hypot(...r(v)) + 1e-9)); }
      const m = q.axes({ rect, x: [200, 20000], y: [-60, 40], logX: true, unitX: 'Hz', unitY: 'dB' });
      q.line(m, f, y, COL.warn, 2);
      if (!p.sweep) for (let k = 1; k * p.fBurst < 20000 && k < 30; k++) q.vline(m, k * p.fBurst, k === 1 ? COL.c1 : '#5b7079', k === 1 ? '基波' : '', 0);
    } else {
      if (bif.mc !== p.mc) bif = { mc: p.mc, pts: A.pcm.bifurcation(p.mc, 0.3, 0.9, 300, 48) };
      let hi = 1.5;
      for (const v of bif.pts) hi = Math.max(hi, v[1]);
      const m = q.axes({ rect, x: [0.3, 0.9], y: [0, hi * 1.08], plain: true, unitX: 'D', unitY: '谷值' });
      q.g.fillStyle = COL.c2;
      for (const [d, v] of bif.pts) q.g.fillRect(m.X(d), m.Y(v), 1.3, 1.3);
      q.vline(m, p.D, COL.c1, '当前 D', 0); q.vline(m, 0.5, COL.text, '0.5', 1);
    }
  }

  function wav() {
    if (!st.tone) render();
    const p = params[st.mode], tag = st.mode === 'burst' && p.sweep ? 'sweep' : Math.round(st.tone.f0) + 'Hz';
    UI.download('loopplay_' + st.mode + '_' + tag + '.wav', new Blob([A.encodeWav(st.tone.samples, SR)], { type: 'audio/wav' }));
  }

  function setMode(id) {
    st.mode = id;
    const m = MODES[id];
    $('au-desc').textContent = m.desc;
    panel = UI.fields($('au-fields'), m.fields, params[id], changed);
    $('au-quick').replaceChildren(...m.quick.map(([t, v]) => el('button', { onclick: () => { Object.assign(params[id], v); panel.refresh(); render(); } }, t)));
    render();
  }

  function init() {
    plots = { wave: new UI.Plot($('cv-wave')), spec: new UI.Plot($('cv-spec')), aux: new UI.Plot($('cv-auaux')) };
    UI.segment($('au-mode'), Object.keys(MODES).map((k) => [k, MODES[k].name]), setMode)(st.mode);
    $('au-play').addEventListener('click', () => toggle());
    $('au-wav').addEventListener('click', wav);
    $('au-vol').addEventListener('input', volume);
    const ro = new ResizeObserver(() => requestAnimationFrame(draw));
    for (const c of document.querySelectorAll('#audio-view canvas')) ro.observe(c);
  }

  UI.audioView = {
    init,
    enter() { st.active = true; if (!panel) setMode(st.mode); else draw(); },
    leave() { st.active = false; if (st.playing) toggle(false); },
    state: st,
  };
})(window);
