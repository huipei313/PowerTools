import { WaveBuffer } from './buffer.js';
import { ceil125, formatValue, step125, trim } from './format.js';
import { findTrigger, measure } from './measure.js';

const COLS = 10, ROWS = 8;
const PAD = { left: 10, right: 10, top: 10, bottom: 22 };
const PRE_TRIGGER = 0.2;

/** 多通道示波器：每通道独立的每格量程与位置，与台式示波器一致。 */
export class Scope {
  constructor(canvas, readout) {
    this.canvas = canvas;
    this.readout = readout;
    this.ctx = canvas.getContext('2d');
    this.colors = Array.from({ length: 8 }, (_, i) =>
      getComputedStyle(document.documentElement).getPropertyValue(`--s${i + 1}`).trim());
    this.channels = [];
    this.buffer = new WaveBuffer(0, 2);
    this.trigger = { mode: 'off', source: 0, rising: true, level: 0 };
    this.cursors = { on: false, x: [0.35, 0.65] };
    this.running = true;
    this.single = false;
    this.view = { start: 0, span: 1 };
    this.ref = null;
    this.onChange = () => {};
    this.#bindPointer();
    new ResizeObserver(() => this.#resize()).observe(canvas);
    this.#resize();
    const loop = () => { this.frame(); requestAnimationFrame(loop); };
    requestAnimationFrame(loop);
  }

  configure(channels, sampleDt, timeScale) {
    this.channels = channels.map((c, i) => ({
      ...c, perDiv: c.per_div, defaultPerDiv: c.per_div, defaultPosition: c.position, color: this.colors[i],
    }));
    this.buffer = new WaveBuffer(channels.length);
    this.sampleDt = sampleDt;
    this.tdiv = ceil125(timeScale / COLS);
    this.trigger.source = 0;
    this.trigger.level = 0;
    this.trigger.mode = 'off';
    this.clear();
  }

  clear() {
    if (this.channels.length) this.buffer = new WaveBuffer(this.channels.length);
    this.view = { start: 0, span: this.tdiv * COLS };
    this.ref = null;
    this.running = true;
    this.single = false;
    this.onChange();
  }

  push(wave) {
    if (this.running && wave.channels === this.channels.length) this.buffer.push(wave);
  }

  setRunning(running) {
    this.running = running;
    this.single = false;
    // 继续采集时丢弃停住期间的旧数据，避免把两段不连续的波形画在一起。
    if (running) { this.clear(); } else this.onChange();
  }

  armSingle() {
    if (this.trigger.mode === 'off') this.trigger.mode = 'normal';
    this.clear();
    this.single = true;
    this.onChange();
  }

  zoomTime(direction, anchor = 0.5) {
    const next = step125(this.tdiv, direction);
    if (next * COLS < this.sampleDt * 5 || next * COLS > this.sampleDt * this.buffer.capacity) return;
    const at = this.view.start + anchor * this.view.span;
    this.tdiv = next;
    this.view.span = next * COLS;
    if (!this.running) this.view.start = at - anchor * this.view.span;
    this.onChange();
  }

  autoScale() {
    const [from, to] = this.range();
    this.channels.forEach((c, i) => {
      const m = c.visible && measure(this.buffer, i, from, to);
      if (!m) return;
      if (m.pp < 1e-6 && Math.abs(m.mean) < 1e-6) {
        c.perDiv = c.defaultPerDiv ?? c.perDiv;
        c.position = c.defaultPosition ?? 0;
        return;
      }
      const steadyDc = Math.abs(m.mean) > 1e-6 && m.pp < 0.05 * Math.abs(m.mean);
      const minScale = steadyDc ? Math.abs(m.mean) * 0.1 : Math.abs(m.mean) * 1e-3;
      const floor = Math.max(1e-6, (c.defaultPerDiv ?? 1) * 1e-3);
      c.perDiv = ceil125(Math.max(m.pp / (ROWS - 2), minScale, floor));
      c.position = -Math.round((m.max + m.min) / 2 / c.perDiv * 10) / 10;
    });
    this.onChange();
  }

  /** 当前屏幕（或光标之间）的采样下标范围。 */
  range(useCursors = false) {
    let { start, span } = this.view;
    if (useCursors && this.cursors.on) {
      const [a, b] = [...this.cursors.x].sort((x, y) => x - y);
      [start, span] = [start + a * span, (b - a) * span];
    }
    return [this.buffer.indexAt(start), this.buffer.indexAt(start + span + this.sampleDt / 2)];
  }

  measurements() {
    // 页面在后台时 requestAnimationFrame 会暂停，这里单独刷新视窗。
    if (this.running && this.buffer.length) this.#follow();
    const [from, to] = this.range(true);
    return this.channels.map((_, i) => measure(this.buffer, i, from, to));
  }

  cursorValues() {
    return this.cursors.x.map((x) => {
      const t = this.view.start + x * this.view.span;
      return { t, values: this.valuesAt(t) };
    });
  }

  valuesAt(t) {
    const i = Math.min(this.buffer.indexAt(t), this.buffer.length - 1);
    const inside = i >= 0 && Math.abs(this.buffer.t(i) - t) <= Math.max(this.sampleDt, this.view.span / 500);
    return this.channels.map((_, c) => (inside ? this.buffer.value(c, i) : NaN));
  }

  csv(title) {
    const [from, to] = this.range();
    const lines = [`# 虚拟仿真数据（非硬件实测）,${title.replaceAll(',', ' ')}`,
      ['t_s', ...this.channels.map((c) => c.signal)].join(',')];
    for (let i = from; i < to; i++) {
      const row = this.channels.map((_, c) => this.buffer.value(c, i));
      if (row.some(Number.isNaN)) continue;
      lines.push([Number(this.buffer.t(i).toPrecision(12)), ...row.map((v) => Number(v.toPrecision(7)))].join(','));
    }
    return { text: '\ufeff' + lines.join('\r\n') + '\r\n', count: lines.length - 2 };
  }

  frame() {
    if (!this.channels.length || !this.width) return;
    if (this.running && this.buffer.length) this.#follow();
    this.#draw();
  }

  #follow() {
    const { buffer, trigger } = this;
    const span = this.view.span = this.tdiv * COLS;
    if (trigger.mode !== 'off') {
      const channel = this.channels[trigger.source];
      const newest = buffer.last - (1 - PRE_TRIGGER) * span;
      const oldest = Math.max(buffer.first, newest - 5 * span);
      const at = findTrigger(buffer, trigger.source,
        { level: trigger.level, rising: trigger.rising, hysteresis: 0.1 * channel.perDiv }, newest, oldest);
      if (at !== null) {
        this.view.start = at - PRE_TRIGGER * span;
        this.ref = at;
        if (this.single) { this.running = this.single = false; this.onChange(); }
        return;
      }
      if (trigger.mode === 'normal') return;
    }
    this.view.start = buffer.last - span;
    this.ref = null;
  }

  #resize() {
    const ratio = window.devicePixelRatio || 1;
    this.width = this.canvas.clientWidth;
    this.height = this.canvas.clientHeight;
    this.canvas.width = Math.round(this.width * ratio);
    this.canvas.height = Math.round(this.height * ratio);
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  get plot() {
    return { x: PAD.left, y: PAD.top, w: this.width - PAD.left - PAD.right, h: this.height - PAD.top - PAD.bottom };
  }

  #draw() {
    const { ctx } = this, p = this.plot;
    ctx.clearRect(0, 0, this.width, this.height);
    ctx.fillStyle = '#0d0e0f';
    ctx.fillRect(p.x, p.y, p.w, p.h);
    this.#grid(p);
    ctx.save();
    ctx.beginPath();
    ctx.rect(p.x, p.y, p.w, p.h);
    ctx.clip();
    const [from, to] = this.range();
    this.channels.forEach((c, i) => { if (c.visible) this.#trace(p, c, i, Math.max(0, from - 1), Math.min(this.buffer.length, to + 1)); });
    this.#markers(p);
    if (this.cursors.on) this.#cursorLines(p);
    ctx.restore();
    ctx.fillStyle = '#9c9c9c';
    ctx.font = '12px "Microsoft YaHei", sans-serif';
    ctx.textAlign = 'right';
    ctx.fillText('虚拟仿真', p.x + p.w - 8, p.y + 17);
    if (!this.running) { ctx.textAlign = 'left'; ctx.fillText('已停止采集 · 可拖动平移', p.x + 8, p.y + 17); }
  }

  #grid(p) {
    const { ctx } = this;
    ctx.lineWidth = 1;
    ctx.font = '11px Consolas, monospace';
    ctx.textAlign = 'center';
    for (let i = 0; i <= COLS; i++) {
      const x = Math.round(p.x + i * p.w / COLS) + 0.5;
      ctx.strokeStyle = i === COLS / 2 ? '#3c3f43' : '#242628';
      ctx.beginPath(); ctx.moveTo(x, p.y); ctx.lineTo(x, p.y + p.h); ctx.stroke();
      if (i === 0 || i % (p.w < 500 ? 4 : 2)) continue;
      const t = this.view.start + i * this.view.span / COLS - (this.ref ?? 0);
      ctx.fillStyle = '#9c9c9c';
      ctx.fillText(formatValue(Math.abs(t) < this.view.span * 1e-6 ? 0 : t, 's', 5), i === COLS ? x - 24 : x, p.y + p.h + 15);
    }
    for (let i = 0; i <= ROWS; i++) {
      const y = Math.round(p.y + i * p.h / ROWS) + 0.5;
      ctx.strokeStyle = i === ROWS / 2 ? '#3c3f43' : '#242628';
      ctx.beginPath(); ctx.moveTo(p.x, y); ctx.lineTo(p.x + p.w, y); ctx.stroke();
    }
  }

  y(channel, value, p = this.plot) {
    return p.y + p.h / 2 - (value / channel.perDiv + channel.position) * p.h / ROWS;
  }

  #trace(p, channel, c, from, to) {
    const { ctx, buffer, view } = this;
    ctx.strokeStyle = channel.color;
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    let pen = false, column = -1, low = 0, high = 0, last = 0;
    const kx = p.w / view.span;
    // 采样远多于像素时按列画最小 / 最大包络，保证窄脉冲不丢失。
    const dense = (to - from) > 2 * p.w;
    const flush = () => {
      if (column < 0) return;
      const x = p.x + column;
      if (pen) ctx.lineTo(x, this.y(channel, low, p)); else ctx.moveTo(x, this.y(channel, low, p));
      ctx.lineTo(x, this.y(channel, high, p));
      ctx.lineTo(x, this.y(channel, last, p));
      pen = true;
    };
    for (let i = from; i < to; i++) {
      const v = buffer.value(c, i);
      if (v !== v) { if (dense) flush(); pen = false; column = -1; continue; }
      const x = (buffer.t(i) - view.start) * kx;
      if (!dense) {
        const y = this.y(channel, v, p);
        if (pen) ctx.lineTo(p.x + x, y); else ctx.moveTo(p.x + x, y);
        pen = true;
        continue;
      }
      const col = Math.floor(x);
      if (col !== column) { flush(); column = col; low = high = v; }
      low = Math.min(low, v); high = Math.max(high, v); last = v;
    }
    if (dense) flush();
    ctx.stroke();
  }

  #markers(p) {
    const { ctx, trigger } = this;
    this.channels.forEach((c) => {
      if (!c.visible) return;
      const y = Math.max(p.y + 4, Math.min(p.y + p.h - 4, this.y(c, 0, p)));
      ctx.fillStyle = c.color;
      ctx.beginPath(); ctx.moveTo(p.x, y - 5); ctx.lineTo(p.x + 8, y); ctx.lineTo(p.x, y + 5); ctx.fill();
    });
    if (trigger.mode === 'off') return;
    const y = Math.round(this.y(this.channels[trigger.source], trigger.level, p)) + 0.5;
    ctx.strokeStyle = '#9c9c9c';
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 5]);
    ctx.beginPath(); ctx.moveTo(p.x, y); ctx.lineTo(p.x + p.w, y); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = '#efefef';
    ctx.font = '11px Consolas, monospace';
    ctx.textAlign = 'right';
    ctx.fillText('T ' + trim(trigger.level), p.x + p.w - 6, y - 4);
  }

  #cursorLines(p) {
    const { ctx } = this;
    this.cursors.x.forEach((f, i) => {
      const x = Math.round(p.x + f * p.w) + 0.5;
      ctx.strokeStyle = '#efefef';
      ctx.lineWidth = 1;
      ctx.setLineDash([6, 4]);
      ctx.beginPath(); ctx.moveTo(x, p.y); ctx.lineTo(x, p.y + p.h); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = '#efefef';
      ctx.font = '12px Consolas, monospace';
      ctx.textAlign = 'left';
      ctx.fillText(i ? 'B' : 'A', x + 4, p.y + p.h - 8);
    });
  }

  #bindPointer() {
    const { canvas } = this;
    let drag = null;
    const fraction = (e) => {
      const p = this.plot;
      return (e.clientX - canvas.getBoundingClientRect().left - p.x) / p.w;
    };
    canvas.addEventListener('pointerdown', (e) => {
      const x = fraction(e);
      if (this.cursors.on) {
        const distance = this.cursors.x.map((c) => Math.abs(c - x));
        const near = distance[0] <= distance[1] ? 0 : 1;
        if (distance[near] * this.plot.w < 12) drag = { cursor: near };
      }
      if (!drag && !this.running) drag = { x, start: this.view.start };
      if (drag) canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener('pointermove', (e) => {
      const x = fraction(e);
      if (drag?.cursor !== undefined) this.cursors.x[drag.cursor] = Math.max(0, Math.min(1, x));
      else if (drag) this.view.start = drag.start - (x - drag.x) * this.view.span;
      this.#hover(e, x);
    });
    canvas.addEventListener('pointerup', () => { drag = null; });
    canvas.addEventListener('pointercancel', () => { drag = null; });
    canvas.addEventListener('pointerleave', () => { this.readout.hidden = true; });
    canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      this.zoomTime(e.deltaY > 0 ? 1 : -1, Math.max(0, Math.min(1, fraction(e))));
    }, { passive: false });
  }

  #hover(e, x) {
    if (x < 0 || x > 1 || !this.buffer.length) { this.readout.hidden = true; return; }
    const t = this.view.start + x * this.view.span;
    const values = this.valuesAt(t);
    this.readout.replaceChildren(
      document.createTextNode('t ' + formatValue(t - (this.ref ?? 0), 's', 5)),
      ...this.channels.flatMap((c, i) => {
        if (!c.visible) return [];
        const row = document.createElement('div'), key = document.createElement('span');
        key.className = 'key';
        key.style.background = c.color;
        row.append(key, `${c.label} ${formatValue(values[i], c.unit)}`);
        return [row];
      }));
    this.readout.hidden = false;
    const box = this.canvas.getBoundingClientRect();
    const px = e.clientX - box.left, py = e.clientY - box.top;
    const { offsetWidth: w, offsetHeight: h } = this.readout;
    this.readout.style.left = `${px + 14 + w > this.width ? px - w - 14 : px + 14}px`;
    this.readout.style.top = `${Math.min(py + 14, this.height - h - 4)}px`;
  }
}
