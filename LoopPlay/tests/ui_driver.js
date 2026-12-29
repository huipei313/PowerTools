/* 由 tests/test_ui.py 注入真实 index.html 的副本，模拟用户操作并输出断言结果。 */
(async () => {
  const UI = LP.ui, $ = (id) => document.getElementById(id), q = (s) => document.querySelector(s), log = [];
  const check = (name, ok, info) => log.push({ name, ok: !!ok, info: info === undefined ? null : info });
  const wait = (ms) => new Promise((r) => setTimeout(r, ms || 60));
  const until = async (fn) => { for (let k = 0; k < 40 && !fn(); k++) await wait(50); return fn(); };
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

    // 条件稳定环路：同时给出升、降两个方向的裕量
    const cond = LP.schema.normalize(LP.presets[1].data), rc = LP.challenge.rng(9); let hit = null;
    for (let k = 0; k < 4000 && !hit; k++) {
      const c = JSON.parse(JSON.stringify(cond)); c.sensor.H = Math.pow(10, -1.5 + 3 * rc()); for (const p of Object.keys(c.compensator.params)) c.compensator.params[p] *= Math.pow(10, rc() - 0.5);
      const x = LP.loop.analyze(c); if (x.stable && isFinite(x.margins.gmLow)) hit = c;
    }
    if (hit) UI.loopView.setConfig(hit); await wait();
    check('条件稳定提示', hit && $('metrics').textContent.includes('条件稳定：降'));
    await set($('preset'), 'b:01_buck_type3'); await set('#misc-fields [data-key=timeScale]', '0.2'); await set('#comp-fields [data-key=fz1]', '60'); await set('#comp-fields [data-key=fi]', '60');
    check('未恢复时不谎报时间', $('metrics').textContent.includes('窗口内未进入'));

    // 对比基准
    const same = (id) => { const c = $(id), b = c.getBoundingClientRect(); return Math.abs(c.width - Math.round(b.width * devicePixelRatio)) <= 1 && Math.abs(c.height - Math.round(b.height * devicePixelRatio)) <= 1; };
    await set($('preset'), 'b:01_buck_type3'); const plain = hash('cv-step'); $('pin').click(); await wait(150);
    check('固定对比', !$('compare').hidden && $('pin').textContent === '取消对比');
    await set($('preset'), 'b:06_buck_digital'); await wait(100);
    check('对比显示前后数值', /PM 66\.0° → 44\.4°/.test($('compare').textContent), $('compare').textContent);
    check('出现对比行后画布不变形', await until(() => ['cv-bode', 'cv-pz', 'cv-step'].every(same)));
    check('Z 平面含采样零点', A().pz.sampled.zeros.length === 1);
    await set('[data-key=Vin]', '2'); check('无法计算时隐藏对比', $('compare').hidden); await set('[data-key=Vin]', '12');
    $('pin').click(); await set($('preset'), 'b:01_buck_type3'); await wait(100);
    check('取消对比后复原', await until(() => $('compare').hidden && hash('cv-step') === plain));

    // 不起作用的控件应隐藏
    const vis = (s) => !q(s).closest('.field').hidden;
    check('模拟环显示模拟延迟', vis('#misc-fields [data-key=analogDelay]')); q('#digital-fields [data-key=enabled]').click(); await wait();
    check('数字环隐藏模拟延迟', !vis('#misc-fields [data-key=analogDelay]') && vis('#digital-fields [data-key=fs]'));
    await set($('preset'), 'b:09_custom_z'); check('Z 域对象隐藏重复的采样频率', !vis('#digital-fields [data-key=fs]') && vis('#digital-fields [data-key=delay]'));
    await set('#topo-fields [data-key=domain]', 's'); check('切回 S 域后恢复', vis('#digital-fields [data-key=fs]'));
    await set($('comp'), 'none'); await set('#topo-fields [data-key=domain]', 'z'); await set('#topo-fields [data-key=zeros]', '', 'input'); await set('#topo-fields [data-key=poles]', '0.9', 'input'); await set('#topo-fields [data-key=gain]', '0.1', 'input');
    q('#digital-fields [data-key=enabled]').click(); await wait();
    check('失稳点在 fs/2 时标注', $('metrics').textContent.includes('（fs/2）') && $('metrics').textContent.includes('25.6 dB'), $('metrics').textContent);

    // 自定义方案
    await set($('preset'), 'b:01_buck_type3');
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
    q('[data-tab=challenge]').click(); await wait(); $('seed').value = '3'; $('ch-new').click();
    check('关卡锁定工况、只放开补偿器', q('#topo-fields input').disabled && $('comp').disabled && !q('#comp-fields input').disabled);
    check('闯关时补偿器在最前且清除对比', q('#comp-box').getBoundingClientRect().top < q('#topo').getBoundingClientRect().top && $('compare').hidden);
    check('提交前不揭示达标情况', !$('goals').querySelector('.ok-t,.alarm-t') && $('goals').children.length >= 4);
    // 生成后同一帧内立即提交：必须按本关参数判分，而不是上一方案的旧结果
    $('ch-submit').click();
    const now = LP.challenge.judge(LP.loop.analyze(UI.loopView.config()), LP.challenge.generate(LP.levels[0], 3).goals);
    check('立即提交按当前参数判分', !now.pass && $('ch-status').textContent.includes('未达标') && $('goals').querySelectorAll('.alarm-t').length === now.items.filter((i) => !i.ok).length);
    await wait();
    const g = LP.challenge.generate(LP.levels[0], 3).goals, rnd = LP.challenge.rng(1); let won = false;
    for (let k = 0; k < 3000 && !won; k++) {
      const c = UI.loopView.config(), fT = Math.sqrt(g.fcMin * g.fcMax), lg = (u, v) => Number((u * Math.pow(v / u, rnd())).toPrecision(4));
      Object.assign(c.compensator.params, { fi: 1, fz1: lg(fT / 40, fT), fz2: lg(fT / 20, fT), fp1: lg(fT * 3, fT * 20), fp2: lg(fT * 3, fT * 20) });
      c.compensator.params.fi = Number(Math.exp(-LP.loop.evalLoop(LP.loop.assemble(c), fT)[0]).toPrecision(4));
      if (LP.challenge.judge(LP.loop.analyze(c), g).pass) { for (const [key, v] of Object.entries(c.compensator.params)) await set('#comp-fields [data-key=' + key + ']', String(v)); won = true; }
    }
    q('#levels [data-id=expert]').click();
    $('ch-submit').click(); await wait();
    const st = JSON.parse(localStorage.getItem('loopplay.stats.v1'));
    check('通关并写入 localStorage', won && $('ch-status').textContent.includes('通关') && st.wins === 1 && st.submits === 2 && $('ch-submit').disabled, [$('ch-status').textContent, st]);
    check('中途切换难度不影响本关计分', st.levels.easy.wins === 1 && !st.levels.expert && st.total <= 110, st);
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
    const field = (k) => q('#au-fields [data-key=' + k + ']');
    for (const [m, k, v] of [['ccm', 'M', '1'], ['burst', 'duty', '1'], ['burst', 'fBurst', '1'], ['pcm', 'D', '1'], ['pcm', 'fsw', '1G']]) {
      q('#au-mode [data-id=' + m + ']').click(); await set(field(k), v); await wait(100);
      check('听觉越界输入被拒 ' + k + '=' + v, field(k).classList.contains('bad') && field(k).title.includes('允许范围') && UI.audioView.state.tone.samples.every(isFinite));
    }
    q('#au-mode [data-id=pcm]').click(); await wait(100);
    $('au-play').click(); await wait(100); const s = UI.audioView.state, n0 = s.node;
    check('开始播放', s.playing && n0 && n0.src.loop && $('au-play').textContent === '停止');
    await set('#au-fields [data-slider=D]', 700, 'input'); await wait(150);
    check('播放中调参切换缓冲', s.node !== n0 && s.playing);
    q('[data-tab=bench]').click(); await wait(); check('离开时停止播放', !s.playing && !s.node);
    check('全程无未捕获异常', !window.__err.length, window.__err);
  } catch (e) { check('驱动异常', false, String(e.stack || e)); }
  $('lp-out').textContent = JSON.stringify(log);
})();
