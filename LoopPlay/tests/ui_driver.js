/* 由 tests/test_ui.py 注入真实 index.html 的副本，模拟用户操作并输出断言结果。 */
(async () => {
  const UI = LP.ui, $ = (id) => document.getElementById(id), q = (s) => document.querySelector(s), log = [];
  const check = (name, ok, info) => log.push({ name, ok: !!ok, info: info === undefined ? null : info });
  const wait = (ms) => new Promise((r) => setTimeout(r, ms || 60));
  const fire = (e, t) => e.dispatchEvent(new Event(t, { bubbles: true }));
  const set = async (sel, v, type) => { const e = typeof sel === 'string' ? q(sel) : sel; e.value = v; fire(e, type || 'change'); await wait(); };
  const ink = (id) => { const c = $(id), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; };
  const hash = (id) => { const c = $(id), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let h = 0; for (let i = 0; i < d.length; i += 4) h = (h * 31 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) | 0; return h; };
  const saved = [], origCreate = URL.createObjectURL;
  URL.createObjectURL = (b) => { saved.push(b); return origCreate.call(URL, b); };
  HTMLAnchorElement.prototype.click = function () { saved.names = (saved.names || []).concat(this.download); };
  const A = () => UI.loopView.analysis();

  try {
    await wait(200);
    check('首屏无错误', !window.__err.length && $('error').hidden, window.__err);
    for (const id of ['cv-bode', 'cv-pz', 'cv-step']) check('画布有内容 ' + id, ink(id) > 2000);

    // 滑块联动
    const h0 = ['cv-bode', 'cv-pz', 'cv-step'].map(hash), fc0 = A().margins.fc;
    await set('[data-slider=L]', 700, 'input');
    check('拖动滑块三图同时刷新', ['cv-bode', 'cv-pz', 'cv-step'].every((id, i) => hash(id) !== h0[i]) && A().margins.fc !== fc0);
    await set('[data-key=L]', '10u');
    check('数值框解析 SI 前缀', Math.abs(UI.loopView.config().topology.params.L - 1e-5) < 1e-12);
    await set('[data-key=L]', '垃圾');
    check('非法输入被标红且不生效', q('[data-key=L]').classList.contains('bad') && UI.loopView.config().topology.params.L === 1e-5);

    // Bode 手柄拖动
    const cv = $('cv-bode'), r = cv.getBoundingClientRect(), z0 = UI.loopView.config().compensator.params.fz1, a = A();
    const X = (f) => r.left + 46 + Math.log(f / a.f[0]) / Math.log(a.f[a.f.length - 1] / a.f[0]) * (r.width - 58);
    const pe = (t, x, y) => cv.dispatchEvent(new PointerEvent(t, { clientX: x, clientY: y, pointerId: 1, bubbles: true }));
    pe('pointerdown', X(z0), r.top + 21); pe('pointermove', X(z0 / 3), r.top + 21); pe('pointerup', X(z0 / 3), r.top + 21); await wait();
    const z1 = UI.loopView.config().compensator.params.fz1;
    check('Bode 上拖动零点生效', Math.abs(z1 / (z0 / 3) - 1) < 0.02, [z0, z1]);

    // 形式互换保持环路
    const pm = A().margins.pm; await set($('comp-form'), 'rc');
    check('零极点→阻容后环路不变', Math.abs(A().margins.pm - pm) < 0.05, [pm, A().margins.pm]);

    // 每个预设、拓扑、补偿器组合均可绘制
    for (const o of [...$('preset').options].map((x) => x.value)) { await set($('preset'), o); check('预设可用 ' + o, A() && $('error').hidden, $('error').textContent); }
    for (const t of [...$('topo').options].map((x) => x.value)) for (const c of [...$('comp').options].map((x) => x.value)) {
      await set($('topo'), t); await set($('comp'), c); check('组合 ' + t + '/' + c, A() && $('error').hidden, $('error').textContent);
    }

    // 数字控制、滤波器、错误恢复
    await set($('preset'), 'b:01_buck_type3');
    const pmA = A().margins.pm; q('#digital-fields [data-key=enabled]').click(); await wait();
    check('启用数字控制后 PM 下降', A().sys.digital && A().margins.pm < pmA);
    q('#pz-mode [data-id=s]').click(); await wait(); const hs = hash('cv-pz'); q('#pz-mode [data-id=z]').click(); await wait();
    check('S/Z 平面切换', hash('cv-pz') !== hs); q('#pz-mode [data-id=auto]').click();
    q('#filter-fields [data-key=enabled]').click(); await wait();
    check('启用滤波器后显示阻抗比', $('metrics').textContent.includes('Zout,f') && !$('cv-aux').hidden);
    await set('[data-key=Vin]', '2'); check('不可行工况给出提示', !$('error').hidden && $('error').textContent.includes('Vin'));
    await set('[data-key=Vin]', '12'); check('修正后恢复', $('error').hidden && !!A());
    await set($('preset'), 'b:07_buck_input_filter'); check('Middlebrook 告警', $('warnings').textContent.includes('失稳风险'));

    // 自定义方案
    $('preset-name').value = '<b>测试</b>'; $('preset-save').click(); await wait();
    check('保存自定义方案（文本转义）', $('preset').value === 'c:0' && !$('preset').querySelector('b') && JSON.parse(localStorage.getItem('loopplay.presets.v1')).length === 1);
    $('preset-export').click(); const text = await saved[saved.length - 1].text();
    check('导出 JSON', JSON.parse(text).schema === 'loopplay/1' && /\.json$/.test(saved.names[saved.names.length - 1]));
    check('导入自身导出', UI.app.importText(text.replace(/"Vout": [\d.]+/, '"Vout": 5'))); await wait();
    check('导入内容生效', UI.loopView.config().topology.params.Vout === 5);
    check('拒绝坏文件', !UI.app.importText('{"schema":"x"}') && !UI.app.importText('{oops') && $('preset-desc').textContent.includes('导入失败'));
    $('preset-delete').click(); await wait(); check('删除自定义方案', JSON.parse(localStorage.getItem('loopplay.presets.v1')).length === 0 || $('preset').value.startsWith('b:'));

    // 闯关
    await set($('preset'), 'b:01_buck_type3'); const bench = JSON.stringify(UI.loopView.config());
    q('[data-tab=challenge]').click(); await wait(); $('seed').value = '3'; $('ch-new').click(); await wait();
    check('关卡锁定工况、只放开补偿器', q('#topo-fields input').disabled && $('comp').disabled && !q('#comp-fields input').disabled);
    check('提交前不揭示达标情况', !$('goals').querySelector('.ok-t,.alarm-t') && $('goals').children.length >= 4);
    $('ch-submit').click(); await wait();
    check('未达标提交', $('ch-status').textContent.includes('未达标') && !!$('goals').querySelector('.alarm-t'));
    const g = LP.challenge.generate(LP.levels[0], 3).goals, rnd = LP.challenge.rng(1); let won = false;
    for (let k = 0; k < 3000 && !won; k++) {
      const c = UI.loopView.config(), fT = Math.sqrt(g.fcMin * g.fcMax), lg = (u, v) => Number((u * Math.pow(v / u, rnd())).toPrecision(4));
      Object.assign(c.compensator.params, { fi: 1, fz1: lg(fT / 40, fT), fz2: lg(fT / 20, fT), fp1: lg(fT * 3, fT * 20), fp2: lg(fT * 3, fT * 20) });
      c.compensator.params.fi = Number(Math.exp(-LP.loop.evalLoop(LP.loop.assemble(c), fT)[0]).toPrecision(4));
      if (LP.challenge.judge(LP.loop.analyze(c), g).pass) { for (const [key, v] of Object.entries(c.compensator.params)) await set('#comp-fields [data-key=' + key + ']', String(v)); won = true; }
    }
    $('ch-submit').click(); await wait();
    const st = JSON.parse(localStorage.getItem('loopplay.stats.v1'));
    check('通关并写入 localStorage', won && $('ch-status').textContent.includes('通关') && st.wins === 1 && st.submits === 2 && $('ch-submit').disabled, [$('ch-status').textContent, st]);
    q('[data-tab=bench]').click(); await wait();
    check('返回工作台恢复原方案', JSON.stringify(UI.loopView.config()) === bench && !q('#topo-fields input').disabled);

    // 听觉
    q('[data-tab=audio]').click(); await wait(200);
    for (const m of ['ccm', 'burst', 'pcm']) {
      q('#au-mode [data-id=' + m + ']').click(); await wait(100);
      check('听觉画布 ' + m, ['cv-wave', 'cv-spec', 'cv-auaux'].every((id) => ink(id) > 1500));
      $('au-wav').click(); const b = saved[saved.length - 1], v = new DataView(await b.arrayBuffer());
      check('WAV 导出 ' + m, b.type === 'audio/wav' && v.getUint32(0) === 0x52494646 && v.getUint32(4, true) === b.size - 8 && b.size > 90000);
    }
    $('au-play').click(); await wait(100); const s = UI.audioView.state, n0 = s.node;
    check('开始播放', s.playing && n0 && n0.src.loop && $('au-play').textContent === '停止');
    await set('#au-fields [data-slider=D]', 700, 'input'); await wait(150);
    check('播放中调参切换缓冲', s.node !== n0 && s.playing);
    q('[data-tab=bench]').click(); await wait(); check('离开时停止播放', !s.playing && !s.node);
    check('全程无未捕获异常', !window.__err.length, window.__err);
  } catch (e) { check('驱动异常', false, String(e.stack || e)); }
  $('lp-out').textContent = JSON.stringify(log);
})();
