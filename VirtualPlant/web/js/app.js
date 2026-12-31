import { FaultPanel, ParamPanel, element } from './controls.js';
import { formatValue, parseValue, step125, trim } from './format.js';
import { RecordPanel } from './records.js';
import { RpcClient } from './rpc.js';
import { Scope } from './scope.js';
import { ScpiTerminal, appendLine } from './terminal.js';

const $ = (id) => document.getElementById(id);
let current = null, state = null, toastTimer = 0;

function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4000);
}

function call(method, params) {
  return rpc.call(method, params).catch((e) => { toast(e.message); throw e; });
}
const run = (method, params) => call(method, params).then((s) => s?.epoch !== undefined && !s.channels && showState(s), () => {});

const isPowerHub = /^(plant|virtualplant)\./i.test(location.hostname);
if (isPowerHub) {
  const link = $('portal-link');
  if (link) {
    link.href = `${location.protocol}//${location.hostname.replace(/^[^.]+\./, '')}${location.port ? `:${location.port}` : ''}/`;
    link.hidden = false;
  }
  const tip = $('boot-tip');
  if (tip) tip.textContent = '正在通过 PowerHub 网关连接内嵌仿真引擎，若长时间停留请确认 PowerHub 服务正在运行。';
}
const scope = new Scope($('scope'), $('readout'));
const rpc = new RpcClient(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`, {
  onNotify(method, params) {
    if (method === 'state') showState(params);
    else if (method === 'event') {
      showEvent(params);
      if (params.kind === 'record') records.refresh();
    }
  },
  onWave(wave) {
    if (current && wave.epoch === (current.epoch & 0xffff)) scope.push(wave);
  },
  async onStatus(up) {
    $('link').textContent = up ? '已连接' : '连接断开，正在重试';
    $('link').classList.toggle('up', up);
    if (!up) return;
    try {
      const presets = await rpc.call('preset.list');
      $('preset').replaceChildren(...presets.map((p) =>
        element('option', { value: p.name, textContent: p.title, disabled: !!p.error, title: p.error ?? p.description })));
      load(await rpc.call('system.describe'));
      await rpc.call('wave.subscribe', { format: 'binary' });
      $('events').replaceChildren();
      (await rpc.call('event.history')).forEach(showEvent);
      await terminal.refresh();
      await records.refresh();
      $('boot').hidden = true;
      $('app').hidden = false;
    } catch (e) { toast(e.message); }
  },
});
const terminal = new ScpiTerminal(rpc, $);
const records = new RecordPanel(rpc, $, toast);
const params = new ParamPanel($('params'), (name, value) => call('param.set', { name, value }));
const faults = new FaultPanel($('faults'), (id, on) => run(on ? 'fault.inject' : 'fault.clear', { id }));

function load(description) {
  current = description;
  $('preset').value = description.name;
  document.title = `${description.title} · VirtualPlant 虚拟仿真`;
  scope.configure(description.channels, description.sample_dt, description.state.time_scale);
  $('description').textContent = description.description;
  params.build(description.params);
  faults.build(description.faults);
  $('trig-source').replaceChildren(...description.channels.map((c, i) => element('option', { value: i, textContent: c.label })));
  buildTable();
  records.setPreset(description.name);
  showState(description.state);
  syncScope();
}

function showState(s) {
  if (!current) return;
  if (s.epoch !== current.epoch) {
    // 其他客户端切换了预设或复位：重新拉取描述，避免界面与引擎不一致。
    current.epoch = s.epoch;
    rpc.call('system.describe').then((d) => { if (d.name === current.name) { current = d; scope.clear(); } else load(d); }, () => {});
    return;
  }
  state = s;
  const out = $('output');
  out.ariaPressed = String(s.output);
  out.textContent = s.output ? '输出：开' : '输出：关';
  $('sim-pause').textContent = s.paused ? '继续仿真' : '暂停仿真';
  $('trip').hidden = !s.trip;
  if (s.trip) {
    $('trip').querySelector('strong').textContent = `⚠ ${s.trip.label}`;
    $('trip').querySelector('span').textContent = s.trip.detail + (s.trip.retry_at !== null ? '，即将自动重试' : '，输出已锁存关断');
  }
  if (document.activeElement !== $('speed')) $('speed').value = trim(s.time_scale);
  $('speed-actual').textContent = s.paused ? '已暂停' : s.lagging && s.speed ? `算力不足，实际 ${trim(s.speed, 2)}（可调小倍率）` : '';
  params.update(s.params);
  faults.update(s.faults);
  showHints(s);
}

const LOCAL = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname) || location.hostname.endsWith('.localhost');

/** 把容易误读波形或丢失结果的状态直接写在页面上。 */
function showHints(s) {
  const hints = [];
  if (!s.output && !s.trip) hints.push('输出未开启，波形为 0 属正常。点右上角“输出：关”开启');
  if (s.faults.length) {
    const names = current.faults.filter((f) => s.faults.includes(f.id)).map((f) => f.label);
    hints.push(`故障生效中（${names.join('、')}），读数含故障影响`);
  }
  if (s.time_scale < 1) {
    const factor = trim(1 / s.time_scale, 3);
    const extra = $('scpi').hidden ? '' : `（SCPI 等外部脚本等待时间需放大 ${factor} 倍）`;
    hints.push(`慢放 1/${factor}，屏幕时间为仿真时间${extra}`);
  }
  const changed = current.params.filter((p) => Math.abs(s.params[p.name] - p.default) > 1e-9 * Math.abs(p.default)).length;
  if (changed) hints.push(`${changed} 个参数已改动，切换预设或重启服务后会丢失，需要时请“立即存档”或“导出参数”`);
  if (!LOCAL) hints.push('正在远程访问，各协议均无密码，请只在可信网络内使用');
  const list = $('hints');
  if (list.dataset.text === hints.join('\n')) return;
  list.dataset.text = hints.join('\n');
  list.replaceChildren(...hints.map((textContent) => element('li', { textContent })));
}

function showEvent(e) {
  appendLine($('events'), `${formatValue(e.t, 's', 5).padStart(9)}  ${e.message}`, e.kind === 'trip' || e.kind === 'error' ? 'trip-line' : '');
}

// ---- 测量表 ----

let cells = [];
function buildTable() {
  cells = scope.channels.map((c, i) => {
    const row = element('tr');
    const key = element('span', { className: 'key' });
    key.style.background = c.color;
    const box = element('input', { type: 'checkbox', checked: c.visible, ariaLabel: `显示 ${c.label}` });
    box.addEventListener('change', () => { c.visible = box.checked; syncScope(); });
    const scale = element('span'), position = element('span');
    const button = (text, label, fn) => {
      const b = element('button', { textContent: text, ariaLabel: `${c.label} ${label}` });
      b.addEventListener('click', () => { fn(); syncScope(); });
      return b;
    };
    row.append(
      element('td', {}, element('label', {}, box, key, c.label)),
      element('td', {}, button('−', '每格减小', () => { c.perDiv = step125(c.perDiv, -1); }), ' ', scale, ' ',
        button('+', '每格增大', () => { c.perDiv = step125(c.perDiv, 1); })),
      element('td', {}, button('↓', '下移', () => { c.position = Number((c.position - 0.5).toFixed(2)); }), ' ', position, ' ',
        button('↑', '上移', () => { c.position = Number((c.position + 0.5).toFixed(2)); })));
    const values = Array.from({ length: 6 }, () => row.appendChild(element('td', { textContent: '—' })));
    return { row, scale, position, values, index: i };
  });
  $('measure').tBodies[0].replaceChildren(...cells.map((c) => c.row));
}

const percent = (x) => (Number.isFinite(x) && Math.abs(x) < 100 ? `${(x * 100).toFixed(1)} %` : '—');

function refreshMeasurements() {
  if (!current) return;
  const outputOn = !state || state.output;
  scope.measurements().forEach((m, i) => {
    const { unit } = scope.channels[i];
    const text = m
      ? [m.mean, m.min, m.max, m.pp].map((v) => formatValue(v, unit)).concat(outputOn ? percent(m.over) : '—', outputOn ? percent(m.under) : '—')
      : Array(6).fill('—');
    cells[i].values.forEach((cell, k) => { cell.textContent = text[k]; });
  });
  $('cursor-info').hidden = !scope.cursors.on;
  if (!scope.cursors.on) return;
  const [a, b] = scope.cursorValues();
  const delta = b.t - a.t;
  $('cursor-info').replaceChildren(
    element('div', { textContent: `Δt = ${formatValue(delta, 's')}    1/Δt = ${formatValue(Math.abs(1 / delta), 'Hz')}    测量表只统计光标 A、B 之间` }),
    ...scope.channels.flatMap((c, i) => (c.visible ? [element('div', {
      textContent: `${c.label}：A ${formatValue(a.values[i], c.unit)}    B ${formatValue(b.values[i], c.unit)}    Δ ${formatValue(b.values[i] - a.values[i], c.unit)}`,
    })] : [])));
}
setInterval(refreshMeasurements, 200);

// ---- 工具栏 ----

function syncScope() {
  $('run').textContent = scope.running ? '停止采集' : '继续采集';
  $('single').ariaPressed = String(scope.single);
  $('single').textContent = scope.single ? '等待触发…' : '单次';
  $('tdiv').textContent = `${formatValue(scope.tdiv, 's')}/格`;
  const t = scope.trigger;
  $('trig-mode').value = t.mode;
  $('trig-source').value = t.source;
  $('trig-edge').value = t.rising ? 'rise' : 'fall';
  if (document.activeElement !== $('trig-level')) $('trig-level').value = trim(t.level);
  for (const id of ['trig-source', 'trig-edge', 'trig-level']) $(id).disabled = t.mode === 'off';
  $('cursors').ariaPressed = String(scope.cursors.on);
  scope.channels.forEach((c, i) => {
    if (!cells[i]) return;
    cells[i].row.classList.toggle('off', !c.visible);
    cells[i].scale.textContent = formatValue(c.perDiv, c.unit);
    cells[i].position.textContent = trim(c.position);
  });
}
scope.onChange = syncScope;

/** 切换触发源或打开触发时，把电平放到该通道当前波形的中点。 */
function centerLevel() {
  const m = scope.measurements()[scope.trigger.source];
  if (m) scope.trigger.level = Number(((m.max + m.min) / 2).toPrecision(3));
}

$('run').addEventListener('click', () => scope.setRunning(!scope.running));
$('single').addEventListener('click', () => {
  if (scope.trigger.mode === 'off') centerLevel();
  scope.armSingle();
  toast('已进入单次等待触发；若为稳态直流，请调整触发“电平”或注入负载阶跃');
});
$('auto').addEventListener('click', () => scope.autoScale());
$('tdiv-down').addEventListener('click', () => scope.zoomTime(-1));
$('tdiv-up').addEventListener('click', () => scope.zoomTime(1));
$('trig-mode').addEventListener('change', (e) => {
  if (scope.trigger.mode === 'off') centerLevel();
  scope.trigger.mode = e.target.value;
  syncScope();
});
$('trig-source').addEventListener('change', (e) => { scope.trigger.source = Number(e.target.value); centerLevel(); syncScope(); });
$('trig-edge').addEventListener('change', (e) => { scope.trigger.rising = e.target.value === 'rise'; });
$('trig-level').addEventListener('change', (e) => {
  const v = parseValue(e.target.value);
  if (Number.isFinite(v)) scope.trigger.level = v;
  e.target.value = trim(scope.trigger.level);
});
$('cursors').addEventListener('click', () => { scope.cursors.on = !scope.cursors.on; syncScope(); refreshMeasurements(); });
function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type: `${type};charset=utf-8` }));
  element('a', { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
$('csv').addEventListener('click', () => {
  const { text, count } = scope.csv(current.title);
  if (!count) return toast('当前屏幕没有可导出的采样（若处于“等待触发”，请先切回滚动或触发波形）');
  download(`virtualplant_sim_${current.name}.csv`, text, 'text/csv');
});
$('params-export').addEventListener('click', () => call('param.export').then(({ name, text }) => download(name, text, 'text/plain'), () => {}));
$('params-reset').addEventListener('click', () => run('param.reset'));

// ---- 仿真控制 ----

$('output').addEventListener('click', () => run('output.set', { on: !state.output }));
$('trip-clear').addEventListener('click', () => run('protection.clear'));
$('sim-pause').addEventListener('click', () => run('sim.pause', { paused: !state.paused }));
$('sim-reset').addEventListener('click', () => run('sim.reset'));
$('fault-clear').addEventListener('click', () => run('fault.clear'));
$('preset').addEventListener('change', (e) => call('preset.load', { name: e.target.value }).then(load, () => { $('preset').value = current.name; }));
$('speed').addEventListener('change', (e) => {
  const v = parseValue(e.target.value);
  e.target.blur();
  run('sim.speed', { time_scale: v });
});
document.addEventListener('keydown', (e) => {
  if (e.code === 'Space' && !e.target.closest('input, select, button, textarea, summary')) { e.preventDefault(); scope.setRunning(!scope.running); }
});

globalThis.virtualplant = { scope, rpc };
