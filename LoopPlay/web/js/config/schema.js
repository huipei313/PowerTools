/* 声明式参数表：界面控件、默认值与导入校验均由此生成。字段：[键, 名称, 单位, 最小, 最大, 默认, 刻度]。
 * 最小/最大只是滑块量程，数值框可以超出；bounds 才是硬性范围，越界的输入与导入会被拒绝。 */
(function (root) {
  'use strict';
  const LP = root.LP = root.LP || {};
  const num = (key, label, unit, min, max, def, scale) => ({ key, label, unit, min, max, def, scale: scale || 'log', kind: 'num' });
  const sel = (key, label, options, def) => ({ key, label, options, def, kind: 'select' });
  const bool = (key, label, def) => ({ key, label, def, kind: 'bool' });
  const text = (key, label, def, when) => ({ key, label, def, kind: 'text', when });
  const on = (f, key, val) => Object.assign(f, { when: (p) => (Array.isArray(val) ? val.includes(p[key]) : p[key] === val) });

  const power = (vin, vout, iout) => [
    num('Vin', '输入电压 Vin', 'V', 1, 1000, vin), num('Vout', '输出电压 Vout', 'V', 0.5, 800, vout), num('Iout', '负载电流 Iout', 'A', 0.01, 200, iout),
  ];
  const stage = (L, Co, rL, rC, fsw, Vm, Lname) => [
    num('L', Lname || '电感 L', 'H', 5e-8, 1e-2, L), num('Co', '输出电容 Co', 'F', 1e-7, 2e-2, Co),
    num('rL', '回路电阻 rL', 'Ω', 1e-4, 2, rL), num('rC', '电容 ESR', 'Ω', 1e-5, 1, rC),
    num('fsw', '开关频率 fsw', 'Hz', 1e4, 3e6, fsw), num('Vm', 'PWM 锯齿幅值 Vm', 'V', 0.1, 10, Vm, 'lin'),
  ];

  const topologies = {
    buck: { name: '同步 Buck（CCM 电压模）', fields: [...power(12, 3.3, 5), ...stage(4.7e-6, 1.5e-4, 0.012, 0.004, 5e5, 1)] },
    boost: { name: 'Boost（含 RHPZ）', fields: [...power(12, 24, 2), ...stage(2.2e-5, 2.2e-4, 0.03, 0.01, 3e5, 1)] },
    fsbb: {
      name: '四开关 Buck-Boost',
      fields: [
        sel('mode', '工作模式', [['auto', '自动切换'], ['buck', '强制 Buck'], ['boost', '强制 Boost'], ['buckboost', '四管 Buck-Boost']], 'auto'),
        on(num('band', '过渡带宽度', '', 0.01, 0.3, 0.1, 'lin'), 'mode', 'auto'),
        ...power(24, 12, 4), ...stage(1e-5, 2.2e-4, 0.015, 0.005, 3e5, 1),
      ],
    },
    flyback: {
      name: '隔离反激 Flyback（含 RHPZ）',
      fields: [
        ...power(48, 12, 2), num('n', '匝比 Np:Ns', '', 0.05, 20, 3),
        ...stage(1.2e-4, 4.7e-4, 0.08, 0.02, 1.2e5, 1, '原边励磁电感 Lp'),
        bool('opto', '光耦极点', true),
        on(num('fOpto', '光耦极点频率', 'Hz', 500, 2e5, 1e4), 'opto', true), on(num('optoGain', '光耦增益', '', 0.05, 5, 1), 'opto', true),
      ],
    },
    llc: {
      name: 'LLC 谐振（FHA）',
      fields: [
        sel('bridge', '桥式结构', [['half', '半桥'], ['full', '全桥']], 'half'),
        sel('fsMode', '开关频率', [['solve', '由 Vout 求解'], ['manual', '手动设定']], 'solve'),
        on(num('fsw', '手动频率 fs', 'Hz', 2e4, 1e6, 1e5), 'fsMode', 'manual'),
        ...power(400, 24, 10), num('n', '匝比 Np:Ns', '', 0.5, 40, 8.5),
        num('Lr', '谐振电感 Lr', 'H', 1e-6, 1e-3, 6e-5), num('Cr', '谐振电容 Cr', 'F', 1e-9, 1e-6, 4.2e-8), num('Lm', '励磁电感 Lm', 'H', 5e-6, 5e-3, 3e-4),
        num('Co', '输出电容 Co', 'F', 1e-6, 2e-2, 1e-3), num('rC', '电容 ESR', 'Ω', 1e-5, 1, 0.005), num('rW', '等效绕组电阻（副边）', 'Ω', 1e-4, 1, 0.01),
        num('Kvco', 'VCO 增益', 'Hz/V', 1e3, 1e6, 5e4), num('Coss', '开关管 Coss', 'F', 1e-11, 1e-8, 2e-10), num('tDead', '死区时间', 's', 1e-8, 2e-6, 3e-7),
      ],
    },
    custom: {
      name: '自定义传递函数',
      fields: [
        sel('domain', '变量域', [['s', 'S 域'], ['z', 'Z 域']], 's'),
        sel('input', '输入方式', [['poly', '多项式系数（降幂）'], ['zpk', '零极点列表']], 'poly'),
        text('num', '分子系数', '1', (p) => p.input === 'poly'),
        text('den', '分母系数', '1e-10, 2e-6, 1', (p) => p.input === 'poly'),
        text('zeros', '零点（rad/s 或 z，如 -1e5, -10±20j）', '', (p) => p.input === 'zpk'),
        text('poles', '极点', '-1e4±9.9e4j', (p) => p.input === 'zpk'),
        text('gain', '增益 k（k·Π(x−z)/Π(x−p)）', '1e10', (p) => p.input === 'zpk'),
        on(num('fs', '采样频率 fs', 'Hz', 1, 3e6, 1e5), 'domain', 'z'),
      ],
    },
  };

  const rc = [
    num('R1', 'R1（上分压）', 'Ω', 100, 1e6, 1e4), num('R2', 'R2', 'Ω', 10, 1e6, 8.2e3), num('C1', 'C1', 'F', 1e-11, 1e-6, 1.2e-8), num('C2', 'C2', 'F', 1e-13, 1e-7, 6.8e-11),
  ];
  const f = (key, label, def) => num(key, label, 'Hz', 1, 5e6, def);
  const compensators = {
    none: { name: '纯增益', forms: { gain: [num('K', '增益 K', '', 1e-5, 1e4, 1)] } },
    pi: { name: 'PI', forms: { gain: [num('Kp', 'Kp', '', 1e-5, 1e3, 0.05), num('Ki', 'Ki', 'rad/s', 1e-2, 1e7, 500)] } },
    type2: { name: 'Type II', forms: { pz: [f('fi', '积分单位增益频率 fi', 1e3), f('fz1', '零点 fz1', 2e3), f('fp1', '极点 fp1', 2e5)], rc } },
    type3: {
      name: 'Type III',
      forms: {
        pz: [f('fi', '积分单位增益频率 fi', 2e3), f('fz1', '零点 fz1', 4e3), f('fz2', '零点 fz2', 6e3), f('fp1', '极点 fp1', 2.5e5), f('fp2', '极点 fp2', 2e5)],
        rc: [...rc, num('R3', 'R3', 'Ω', 1, 1e6, 330), num('C3', 'C3', 'F', 1e-12, 1e-6, 2.7e-9)],
      },
    },
  };

  /** 方案的对象是否为 Z 域：此时采样频率属于对象参数，模拟延迟与数字控制的采样频率不起作用。 */
  const isZ = (c) => !!c && c.topology.type === 'custom' && c.topology.params.domain === 'z';
  const digital = [
    bool('enabled', '数字控制（Tustin）', false),
    Object.assign(num('fs', '采样频率', 'Hz', 1, 3e6, 5e5), { when: (p, cfg) => p.enabled && !isZ(cfg) }),
    Object.assign(on(num('delay', '采样/计算延迟', '拍', 0, 3, 1, 'lin'), 'enabled', true), { bounds: [0, 20] }),
  ];
  const filter = [
    bool('enabled', '叠加输入滤波器', false),
    on(sel('stages', '级数', [['1', '一级 LC（二阶）'], ['2', '两级 LC（四阶）']], '1'), 'enabled', true),
    ...[num('L1', 'L1', 'H', 1e-8, 1e-3, 2.2e-6), num('C1', 'C1', 'F', 1e-7, 1e-2, 2.2e-5), num('r1', 'L1 直流电阻', 'Ω', 1e-4, 1, 0.01)].map((x) => on(x, 'enabled', true)),
    ...[num('L2', 'L2', 'H', 1e-8, 1e-3, 1e-6), num('C2', 'C2', 'F', 1e-7, 1e-2, 2.2e-5), num('r2', 'L2 直流电阻', 'Ω', 1e-4, 1, 0.01)]
      .map((x) => Object.assign(x, { when: (p) => p.enabled && String(p.stages) === '2' })),
    on(bool('damping', 'Rd-Cd 并联阻尼', false), 'enabled', true),
    ...[num('Rd', '阻尼 Rd', 'Ω', 1e-3, 100, 0.5), num('Cd', '阻尼 Cd', 'F', 1e-7, 2e-2, 1e-4)]
      .map((x) => Object.assign(x, { when: (p) => p.enabled && p.damping })),
  ];
  const sensor = [num('H', '反馈系数 H', '', 1e-3, 10, 1)];
  const load = [num('step', '负载阶跃（×Iout）', '', 0.05, 1, 0.5, 'lin')];
  const top = [
    num('timeScale', '时间窗倍率', '×', 0.2, 5, 1),
    Object.assign(num('analogDelay', '模拟环路延迟', 's', 0, 5e-6, 0, 'lin'), { when: (p, cfg) => !cfg.digital.enabled && !isZ(cfg) }),
  ];

  const defaults = (fields) => Object.fromEntries(fields.map((x) => [x.key, x.def]));

  function clean(fields, src, where) {
    const out = defaults(fields);
    if (src === undefined) return out;
    if (src === null || typeof src !== 'object' || Array.isArray(src)) throw new Error(where + ' 必须是对象');
    for (const x of fields) {
      if (!Object.prototype.hasOwnProperty.call(src, x.key)) continue;
      const v = src[x.key], at = where + '.' + x.key;
      if (x.kind === 'num') {
        if (typeof v !== 'number' || !isFinite(v) || v < 0) throw new Error(at + ' 需为非负有限数值');
        if (x.bounds && (v < x.bounds[0] || v > x.bounds[1])) throw new Error(at + ' 需在 ' + x.bounds.join(' – ') + ' 之间');
        out[x.key] = v;
      } else if (x.kind === 'bool') {
        if (typeof v !== 'boolean') throw new Error(at + ' 需为 true/false');
        out[x.key] = v;
      } else if (x.kind === 'select') {
        if (!x.options.some((o) => o[0] === String(v))) throw new Error(at + ' 取值无效：' + v);
        out[x.key] = String(v);
      } else {
        const s = Array.isArray(v) ? v.join(', ') : String(v);
        if (s.length > 2000) throw new Error(at + ' 过长');
        out[x.key] = s;
      }
    }
    return out;
  }

  /** 校验并补全方案 JSON；未知字段忽略，非法值抛错。 */
  function normalize(raw) {
    if (!raw || typeof raw !== 'object') throw new Error('方案必须是 JSON 对象');
    if (raw.schema !== 'loopplay/1') throw new Error('schema 必须为 "loopplay/1"');
    const t = raw.topology || {}, c = raw.compensator || {}, own = Object.prototype.hasOwnProperty;
    if (!own.call(topologies, t.type)) throw new Error('未知拓扑：' + t.type);
    if (!own.call(compensators, c.type)) throw new Error('未知补偿器：' + c.type);
    const forms = compensators[c.type].forms, form = c.form || Object.keys(forms)[0];
    if (!own.call(forms, form)) throw new Error('补偿器 ' + c.type + ' 不支持形式：' + form);
    const params = clean(topologies[t.type].fields, t.params, 'topology.params'), dig = clean(digital, raw.digital, 'digital');
    // 未指定采样频率时与开关频率同步
    if (params.fsw > 0 && !(raw.digital && own.call(raw.digital, 'fs'))) dig.fs = params.fsw;
    return Object.assign({
      schema: 'loopplay/1', name: String(raw.name || '未命名方案').slice(0, 80), description: String(raw.description || '').slice(0, 500),
      dataSource: '理论计算',
      topology: { type: t.type, params },
      compensator: { type: c.type, form, params: clean(forms[form], c.params, 'compensator.params') },
      sensor: clean(sensor, raw.sensor, 'sensor'), digital: dig,
      filter: clean(filter, raw.filter, 'filter'), load: clean(load, raw.load, 'load'),
    }, clean(top, { timeScale: raw.timeScale === undefined ? 1 : raw.timeScale, analogDelay: raw.analogDelay || 0 }, '方案'));
  }

  LP.schema = { topologies, compensators, digital, filter, sensor, load, top, defaults, normalize };
})(typeof window !== 'undefined' ? window : globalThis);
