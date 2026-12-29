// 由 test_web_ui.py 注入到真实页面中运行，结果经 JSON-RPC 的 test.report 回传。
import { WaveBuffer } from './buffer.js';
import { ceil125, editText, formatValue, parseValue, step125 } from './format.js';
import { findTrigger, measure } from './measure.js';
import { changeText } from './records.js';

const $ = (id) => document.getElementById(id);
const results = [], problems = [];
addEventListener('error', (e) => problems.push(e.message));
addEventListener('unhandledrejection', (e) => problems.push(String(e.reason)));
addEventListener('securitypolicyviolation', (e) => problems.push(`CSP ${e.violatedDirective} ${e.blockedURI}`));

const check = (name, ok, detail = '') => results.push({ name, ok: !!ok, detail: String(detail) });
const near = (a, b, tol) => Math.abs(a - b) <= tol;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(name, fn, timeout = 12000) {
  const end = performance.now() + timeout;
  let value;
  while (!(value = fn()) && performance.now() < end) await sleep(50);
  check(name, value);
  return value;
}
const set = (id, value, type = 'change') => { $(id).value = value; $(id).dispatchEvent(new Event(type, { bubbles: true })); };
const param = (label) => [...document.querySelectorAll('.param')].find((p) => p.querySelector('.name').textContent === label);
const cell = (label, column) => {
  const row = [...$('measure').tBodies[0].rows].find((r) => r.cells[0].textContent.includes(label));
  return row ? parseValue(row.cells[column].textContent) : NaN;
};

function wave(fn, n = 1000, dt = 1e-3, t0 = 0) {
  return { channels: 1, count: n, dt, t0, values: Float32Array.from({ length: n }, (_, i) => fn(t0 + i * dt)) };
}

function units() {
  check('formatValue', formatValue(2.2e-5, 'F') === '22 µF' && formatValue(999.96, 'V', 4) === '1 kV'
    && formatValue(1500, 'rpm') === '1500 rpm', formatValue(999.96, 'V', 4));
  check('parseValue', near(parseValue('22u'), 22e-6, 1e-12) && parseValue('1.5k') === 1500 && Number.isNaN(parseValue('abc'))
    && near(parseValue('-500 mV'), -0.5, 1e-9) && parseValue('0.1 kg·m²') === 0.1 && parseValue('5 mΩ') === 0.005
    && parseValue('1500 rpm') === 1500 && parseValue('100 kHz') === 1e5 && parseValue('2e3') === 2000);
  check('编辑框往返', [2.2e-5, 1e5, 0.015, 5].every((v) => near(parseValue(editText(v, 'H')), v, v * 1e-5)));
  check('对比变化量', changeText('over', 0.02, 0.05) === '+3.00 个百分点' && changeText('settle', 2, 1) === '-50.0 %'
    && changeText('settle', null, 1) === '—');
  check('1-2-5 步进', step125(1, 1) === 2 && step125(5, 1) === 10 && step125(1, -1) === 0.5 && step125(0.002, 1) === 0.005
    && ceil125(0.3) === 0.5 && ceil125(1) === 1);

  const step = new WaveBuffer(1, 4096);
  step.push(wave((t) => (t < 0.1 ? 0 : 1 + 0.4 * Math.exp(-(t - 0.1) * 20) * Math.cos((t - 0.1) * 100)), 1000));
  const m = measure(step, 0, 0, step.length);
  check('过冲测量', m.isStep && near(m.over, 0.4, 0.01) && near(m.under, 0, 1e-6), JSON.stringify(m));
  const at = findTrigger(step, 0, { level: 0.5, rising: true, hysteresis: 0.1 }, 0.9, 0);
  check('触发定位', near(at, 0.0995, 0.0006), at);
  check('触发沿方向', findTrigger(step, 0, { level: 0.5, rising: false, hysteresis: 0.1 }, 0.9, 0) === null);

  const ring = new WaveBuffer(1, 100);
  ring.push(wave((t) => t, 250));
  check('环形缓存回绕', ring.length === 100 && near(ring.first, 0.15, 1e-9) && near(ring.value(0, 99), 0.249, 1e-6));
  ring.push(wave((t) => t, 5, 1e-3, 0.5));
  check('丢包处以 NaN 断开', Number.isNaN(ring.value(0, 94)) && near(ring.value(0, 95), 0.5, 1e-6));
  const m2 = measure(ring, 0, 0, ring.length);
  check('测量忽略缺口', near(m2.max, 0.504, 1e-5));
}

async function page() {
  const { scope } = globalThis.virtualplant;
  await until('页面连接', () => $('boot').hidden && $('link').textContent === '已连接');
  check('标注虚拟仿真', document.title.includes('虚拟仿真') && document.body.textContent.includes('非硬件实测'));
  check('按 YAML 生成控件', param('输出电压设定') && document.querySelectorAll('.fault').length === 12);

  const hints = () => $('hints').textContent;
  check('提醒输出未开启与慢放', hints().includes('输出未开启') && hints().includes('1/50'), hints());
  $('output').click();
  await until('输出开启', () => $('output').ariaPressed === 'true');
  await until('波形稳定到 5 V', () => near(cell('输出电压', 3), 5, 0.05) && cell('输出电压', 8) < 5);
  check('电感纹波读数', near(cell('电感电流', 6), 1.8, 0.3), cell('电感电流', 6));

  const text = param('输出电压设定').querySelector('input[type=text]');
  text.value = '5.8';
  text.dispatchEvent(new Event('change'));
  await until('文本框调参生效', () => near(cell('输出电压', 3), 5.8, 0.05));
  const slider = param('输出电容 C').querySelector('input[type=range]');
  slider.value = 600;
  slider.dispatchEvent(new Event('input'));
  await until('滑块标记已修改', () => param('输出电容 C').querySelector('.name').classList.contains('changed'));

  await until('提醒参数未保存', () => hints().includes('2 个参数已改动') && !hints().includes('输出未开启'));
  $('params-reset').click();
  await until('全部恢复默认', () => !document.querySelector('.name.changed') && !hints().includes('已改动'));

  document.querySelector('.fault').click();
  await until('故障按钮生效', () => document.querySelector('.fault').ariaPressed === 'true');
  await until('提醒故障生效', () => hints().includes('故障生效中（负载阶跃'));
  set('trig-source', '1');
  set('trig-mode', 'normal');
  set('trig-level', '4.5');
  scope.channels[1].perDiv = 5;
  await until('触发锁定', () => scope.ref !== null);
  $('single').click();
  await until('单次触发后停止', () => !scope.running);

  const before = scope.tdiv;
  $('tdiv-down').click();
  check('时基缩放', scope.tdiv < before);
  $('cursors').click();
  await sleep(250);
  check('光标测量', $('cursor-info').textContent.includes('Δt') && !$('cursor-info').textContent.includes('Δ —'),
    $('cursor-info').textContent);
  $('cursors').click();
  const { text: csv, count } = scope.csv('标题');
  check('CSV 导出', csv.startsWith('\ufeff# 虚拟仿真数据') && count > 100 && csv.split('\r\n')[2].split(',').length === 6, count);
  $('auto').click();
  $('run').click();
  check('继续采集', scope.running);

  set('scpi-input', 'OUTP?');
  $('scpi-form').requestSubmit();
  await until('SCPI 终端', () => $('scpi-log').lastElementChild?.textContent === '1');
  [...document.querySelectorAll('.fault')].find((b) => b.textContent.includes('过流锁存')).click();
  await until('保护横幅', () => !$('trip').hidden && $('output').ariaPressed === 'false');
  $('fault-clear').click();
  await sleep(200);
  $('trip-clear').click();
  await until('清除保护', () => $('trip').hidden);

  set('scpi-input', 'SYST:HEAR:TIM 2;:OUTP ON');
  $('scpi-form').requestSubmit();
  await until('SCPI 开启输出', () => $('output').ariaPressed === 'true');
  await sleep(3000);
  check('自动心跳维持输出', $('output').ariaPressed === 'true');
  $('beat').click();
  await until('停止心跳后安全关断', () => $('output').ariaPressed === 'false', 5000);
  $('beat').click();

  $('output').click();
  await until('自动存档出现', () => document.querySelectorAll('.record').length > 0);
  const saved = document.querySelectorAll('.record').length;
  $('record-save').click();
  await until('手动存档', () => document.querySelectorAll('.record').length > saved);
  const radios = (side) => [...document.querySelectorAll(`.pick.${side} input`)];
  check('未选择时不能对比', $('record-compare').disabled);
  radios('a')[1].click();
  radios('b')[0].click();
  $('record-compare').click();
  await until('对比窗口', () => $('compare').open && $('compare-metrics').rows.length === 8);
  await sleep(500);
  const overlay = $('compare-canvas').getContext('2d').getImageData(0, 0, $('compare-canvas').width, $('compare-canvas').height).data;
  check('叠加波形', overlay.some((v, i) => i % 4 === 2 && v > 200));
  check('对比窗口标注仿真', $('compare').textContent.includes('非硬件实测'));
  $('compare-close').click();

  for (const [name, title, count] of [['dc_motor_pid', '电机', 13], ['rlc_second_order', 'RLC', 9],
    ['four_switch_buckboost', '四开关', 20]]) {
    set('preset', name);
    await until(`切换到 ${name}`, () => document.title.includes(title));
    check(`${name} 参数个数`, document.querySelectorAll('.param').length === count, document.querySelectorAll('.param').length);
    await until(`${name} 有波形`, () => scope.buffer.length > 200);
  }
  await sleep(300);
  const pixels = $('scope').getContext('2d').getImageData(0, 0, $('scope').width, $('scope').height).data;
  check('画布有内容', pixels.some((v, i) => i % 4 === 0 && v > 150));
}

const { rpc } = globalThis.virtualplant ?? await new Promise((resolve) => {
  const timer = setInterval(() => globalThis.virtualplant && (clearInterval(timer), resolve(globalThis.virtualplant)), 20);
});
try {
  units();
  await page();
} catch (e) {
  problems.push(e.stack ?? String(e));
}
await rpc.call('test.report', { results, problems });
