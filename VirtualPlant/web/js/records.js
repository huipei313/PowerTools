import { element } from './controls.js';
import { ceil125, formatValue, trim } from './format.js';

const METRICS = {
  mean: '平均', min: '最小', max: '最大', final: '终值', ripple: '末段峰峰值（纹波）',
  over: '过冲', under: '下冲', settle: '稳定时间',
};
const PERCENT = new Set(['over', 'under']);

const nameOf = (r) => r.label || r.trigger.cause || r.trigger.detail;
const clock = (r) => {
  const date = new Date(r.created * 1000), time = date.toLocaleTimeString('zh-CN', { hour12: false });
  return date.toDateString() === new Date().toDateString() ? time : `${date.getMonth() + 1}-${date.getDate()} ${time}`;
};

export function metricText(key, value, unit) {
  if (value === null || value === undefined) return '—';
  if (PERCENT.has(key)) return `${(value * 100).toFixed(2)} %`;
  if (key === 'settle') return formatValue(value, 's');
  return key in METRICS ? formatValue(value, unit) : trim(value);
}

/** 百分比类指标给出百分点差，其余给出相对 A 的变化。 */
export function changeText(key, a, b) {
  if (a === null || b === null || a === b) return '—';
  const sign = b > a ? '+' : '';
  if (PERCENT.has(key)) return `${sign}${((b - a) * 100).toFixed(2)} 个百分点`;
  return a ? `${sign}${((b - a) / Math.abs(a) * 100).toFixed(1)} %` : '—';
}

/** 调参存档列表与 A/B 对比窗口。 */
export class RecordPanel {
  constructor(rpc, $, toast) {
    Object.assign(this, { rpc, $, toast, picked: { a: null, b: null }, items: [], preset: null });
    this.dialog = $('compare');
    $('record-save').addEventListener('click', () => this.#run('record.save'));
    $('record-auto').addEventListener('change', (e) => this.#run('record.auto', { enabled: e.target.checked }));
    $('record-compare').addEventListener('click', () => this.open());
    $('compare-close').addEventListener('click', () => this.dialog.close());
    $('compare-channel').addEventListener('change', () => this.#showChannel());
  }

  #run(method, params) {
    return this.rpc.call(method, params).catch((e) => { this.toast(e.message); return null; });
  }

  setPreset(preset) {
    if (this.preset !== preset) {
      this.preset = preset;
      if (this.dialog.open) this.dialog.close();
      this.picked = { a: null, b: null };
      this.#render();
    }
  }

  #visibleItems() {
    return this.preset ? this.items.filter((r) => !r.preset || r.preset === this.preset) : this.items;
  }

  async refresh() {
    const status = await this.rpc.call('record.status').catch(() => null);
    this.$('records').hidden = !status;
    if (!status) return;
    this.$('record-auto').checked = status.auto;
    this.items = await this.#run('record.list') ?? [];
    const visible = this.#visibleItems();
    for (const side of ['a', 'b']) {
      if (!visible.some((r) => r.id === this.picked[side])) this.picked[side] = null;
    }
    this.#render();
  }

  #render() {
    const visible = this.#visibleItems();
    this.$('record-list').replaceChildren(...visible.map((r) => {
      const pick = (side) => {
        const input = element('input', { type: 'radio', name: `record-${side}`, checked: this.picked[side] === r.id,
          ariaLabel: `选为 ${side.toUpperCase()}：${nameOf(r)}` });
        input.addEventListener('change', () => { this.picked[side] = r.id; this.#syncButton(); });
        return element('label', { className: `pick ${side}` }, input, side.toUpperCase());
      };
      const button = (text, title, fn) => {
        const b = element('button', { className: 'small', textContent: text, title });
        b.addEventListener('click', fn);
        return b;
      };
      return element('div', { className: 'record' },
        element('div', { className: 'record-name', textContent: nameOf(r), title: `${r.title}\n${r.trigger.detail}` }),
        element('div', { className: 'record-row' }, pick('a'), pick('b'),
          element('span', { className: 'muted grow', textContent: `${clock(r)}${r.trip ? ' ⚠' : ''}${r.auto ? '' : ' ★'}` }),
          button('恢复', '把参数恢复为这条存档', () => this.#run('record.apply', { id: r.id })),
          button('保留', '写备注并保留，不再被自动清理', async () => {
            const label = prompt('备注', nameOf(r));
            if (label !== null) { await this.#run('record.keep', { id: r.id, label }); this.refresh(); }
          }),
          button('删除', '删除这条存档', async () => {
            if (confirm(`删除存档“${nameOf(r)}”？`)) { await this.#run('record.delete', { id: r.id }); this.refresh(); }
          })));
    }));
    if (!visible.length) {
      this.$('record-list').append(element('p', { className: 'muted', textContent: '当前预设暂无存档，开启输出、注入故障或改参数后会自动保存。' }));
    }
    this.#syncButton();
  }

  #syncButton() {
    const { a, b } = this.picked;
    this.$('record-compare').disabled = !a || !b || a === b;
  }

  async open() {
    this.result = await this.#run('record.compare', { a: this.picked.a, b: this.picked.b });
    if (!this.result) return;
    const { a, b, warnings, params, channels } = this.result;
    this.$('compare-names').replaceChildren(...[['a', a], ['b', b]].map(([side, r]) =>
      element('div', { className: `side ${side}`, textContent: `${side.toUpperCase()}　${clock(r)}　${nameOf(r)}` })));
    this.$('compare-warnings').replaceChildren(...warnings.map((w) => element('div', { textContent: `⚠ ${w}` })));
    const text = (p, v) => (p.type === 'bool' ? (v ? '开' : '关') : formatValue(v, p.unit));
    this.$('compare-params').replaceChildren(...(params.length
      ? params.map((p) => element('tr', {}, ...[p.label, text(p, p.a), text(p, p.b)].map((t) => element('td', { textContent: t }))))
      : [element('tr', {}, element('td', { colSpan: 3, textContent: '参数完全相同' }))]));
    const select = this.$('compare-channel'), previous = select.value;
    select.replaceChildren(...channels.map((c) => element('option', { value: c.signal, textContent: c.label })));
    if (channels.some((c) => c.signal === previous)) select.value = previous;
    if (!this.dialog.open) this.dialog.showModal();
    await this.#showChannel();
  }

  async #showChannel() {
    const channel = this.result.channels.find((c) => c.signal === this.$('compare-channel').value);
    if (!channel) return;
    this.$('compare-metrics').replaceChildren(...Object.entries(channel.metrics).map(([key, [a, b]]) => {
      return element('tr', {}, ...[METRICS[key] ?? key, metricText(key, a, channel.unit), metricText(key, b, channel.unit), changeText(key, a, b)]
        .map((t) => element('td', { textContent: t })));
    }));
    const { a, b } = this.result;
    const waves = await Promise.all([a.id, b.id].map((id) => this.#run('record.wave', { id, signal: channel.signal })));
    if (waves.every(Boolean)) drawOverlay(this.$('compare-canvas'), waves, channel.unit);
  }
}

/** 两条波形共用同一坐标轴叠加，0 时刻为触发事件。 */
export function drawOverlay(canvas, waves, unit) {
  const ratio = window.devicePixelRatio || 1, width = canvas.clientWidth, height = canvas.clientHeight;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  const css = getComputedStyle(document.documentElement);
  const box = { x: 74, y: 10, w: width - 88, h: height - 36 };
  const extent = (key) => waves.reduce(([lo, hi], w) => w[key].reduce(([l, h], v) => [Math.min(l, v), Math.max(h, v)], [lo, hi]), [Infinity, -Infinity]);
  const [t0, t1] = extent('t');
  let [v0, v1] = extent('v');
  const margin = Math.max((v1 - v0) * 0.06, Math.abs(v1) * 1e-3, 1e-9);
  v0 -= margin; v1 += margin;
  const x = (t) => box.x + (t - t0) / (t1 - t0) * box.w, y = (v) => box.y + (v1 - v) / (v1 - v0) * box.h;

  ctx.fillStyle = '#0d0e0f';
  ctx.fillRect(box.x, box.y, box.w, box.h);
  ctx.font = '11px Consolas, monospace';
  ctx.lineWidth = 1;
  const ticks = (lo, hi, n) => {
    const step = ceil125((hi - lo) / n), out = [];
    for (let k = Math.ceil(lo / step); k * step <= hi; k++) out.push(k * step);
    return out;
  };
  ctx.fillStyle = '#9c9c9c';
  ctx.textAlign = 'center';
  for (const t of ticks(t0, t1, Math.max(3, Math.floor(box.w / 110)))) {
    ctx.strokeStyle = t === 0 ? '#9c9c9c' : '#242628';
    ctx.beginPath(); ctx.moveTo(x(t), box.y); ctx.lineTo(x(t), box.y + box.h); ctx.stroke();
    ctx.fillText(formatValue(t, 's'), x(t), box.y + box.h + 16);
  }
  ctx.textAlign = 'right';
  for (const v of ticks(v0, v1, 6)) {
    ctx.strokeStyle = '#242628';
    ctx.beginPath(); ctx.moveTo(box.x, y(v)); ctx.lineTo(box.x + box.w, y(v)); ctx.stroke();
    ctx.fillText(formatValue(v, unit), box.x - 6, y(v) + 4);
  }
  ctx.save();
  ctx.beginPath();
  ctx.rect(box.x, box.y, box.w, box.h);
  ctx.clip();
  waves.forEach((w, i) => {
    ctx.strokeStyle = css.getPropertyValue(`--s${i + 1}`).trim();
    ctx.globalAlpha = i ? 0.8 : 1;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    w.t.forEach((t, k) => (k ? ctx.lineTo(x(t), y(w.v[k])) : ctx.moveTo(x(t), y(w.v[k]))));
    ctx.stroke();
  });
  ctx.restore();
  ctx.fillStyle = '#9c9c9c';
  ctx.font = '12px "Microsoft YaHei", sans-serif';
  ctx.fillText('虚拟仿真', box.x + box.w - 8, box.y + 17);
}
