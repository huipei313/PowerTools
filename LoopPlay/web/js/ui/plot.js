/* Canvas 绘图：高分屏适配、线性/对数坐标轴、曲线、标注与可拖动手柄。 */
(function (root) {
  'use strict';
  const LP = root.LP;
  const COL = {
    grid: '#18242a', minor: '#10181c', axis: '#3a4d55', text: '#8fa1a7', bright: '#d9e3e5',
    c1: '#f2cf45', c2: '#45c8dc', c3: '#ec7fb4', c4: '#63d68b', alarm: '#ff6b57', warn: '#ffb347',
  };
  const FONT = '11px "Cascadia Mono", Consolas, monospace';
  const PREFIX = [[1e9, 'G'], [1e6, 'M'], [1e3, 'k'], [1, ''], [1e-3, 'm'], [1e-6, 'µ'], [1e-9, 'n'], [1e-12, 'p']];

  function si(v, digits, unit) {
    const u = unit || '';
    if (v === null || v === undefined || Number.isNaN(v)) return '–';
    if (!isFinite(v)) return v > 0 ? '∞' : '−∞';
    if (v === 0) return '0' + (u ? ' ' + u : '');
    const a = Math.abs(v) * (1 + 1e-9), p = PREFIX.find((x) => a >= x[0]) || PREFIX[PREFIX.length - 1];
    const s = String(Number((v / p[0]).toPrecision(digits || 3)));
    return s + (p[1] || u ? ' ' : '') + p[1] + u;
  }

  const SCALE = { G: 1e9, M: 1e6, k: 1e3, K: 1e3, m: 1e-3, u: 1e-6, 'µ': 1e-6, 'μ': 1e-6, n: 1e-9, p: 1e-12 };
  function parseSI(text) {
    const m = /^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([GMkKmuµμnp]?)[A-Za-zΩ/·×°拍]*\s*$/.exec(text);
    return m ? Number((Number(m[1]) * (m[2] ? SCALE[m[2]] : 1)).toPrecision(12)) : NaN;
  }

  function niceTicks(lo, hi, n) {
    const raw = (hi - lo) / n, e = Math.pow(10, Math.floor(Math.log10(raw))), r = raw / e;
    const s = (r < 1.5 ? 1 : r < 3.5 ? 2 : r < 7.5 ? 5 : 10) * e, out = [];
    for (let k = Math.ceil(lo / s - 1e-9); k * s <= hi + s * 1e-9; k++) out.push(k * s);
    return out;
  }

  function logTicks(lo, hi) {
    const major = [], minor = [];
    for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) {
      for (let k = 1; k < 10; k++) {
        const v = k * Math.pow(10, e);
        if (v >= lo * 0.9999 && v <= hi * 1.0001) (k === 1 ? major : minor).push(v);
      }
    }
    return { major, minor };
  }

  class Plot {
    constructor(canvas) { this.cv = canvas; this.g = canvas.getContext('2d'); this.handles = []; }

    begin() {
      const r = this.cv.getBoundingClientRect(), d = root.devicePixelRatio || 1;
      this.w = Math.max(10, r.width); this.h = Math.max(10, r.height);
      const W = Math.round(this.w * d), H = Math.round(this.h * d);
      if (this.cv.width !== W || this.cv.height !== H) { this.cv.width = W; this.cv.height = H; }
      this.g.setTransform(d, 0, 0, d, 0, 0);
      this.g.clearRect(0, 0, this.w, this.h);
      this.g.font = FONT;
      this.handles = [];
      return this;
    }

    /** o: {rect:[x,y,w,h], x:[lo,hi], y:[lo,hi], logX, logY, xTicks, yTicks, xFmt, yFmt, unitX, unitY, hideX, plain} */
    axes(o) {
      const g = this.g, [rx, ry, rw, rh] = o.rect;
      const lx = o.logX ? Math.log : (v) => v, ly = o.logY ? Math.log : (v) => v;
      const x0 = lx(o.x[0]), x1 = lx(o.x[1]), y0 = ly(o.y[0]), y1 = ly(o.y[1]);
      const m = {
        rect: o.rect, x: o.x, y: o.y,
        X: (v) => rx + (lx(v) - x0) / (x1 - x0) * rw,
        Y: (v) => ry + rh - (ly(v) - y0) / (y1 - y0) * rh,
        invX: (px) => { const v = x0 + (px - rx) / rw * (x1 - x0); return o.logX ? Math.exp(v) : v; },
      };
      const tx = o.logX ? logTicks(...o.x) : { major: o.xTicks || niceTicks(o.x[0], o.x[1], Math.max(3, rw / 90)), minor: [] };
      const ty = o.logY ? logTicks(...o.y) : { major: o.yTicks || niceTicks(o.y[0], o.y[1], Math.max(2, rh / 38)), minor: [] };
      const plain = (v) => String(Number(v.toPrecision(3)));
      const fx = o.xFmt || (o.plain ? plain : (v) => si(v, 2)), fy = o.yFmt || (o.plain ? plain : (v) => si(v, 3));
      g.lineWidth = 1;
      const rules = (list, color, vertical) => {
        g.strokeStyle = color; g.beginPath();
        for (const v of list) {
          const p = Math.round(vertical ? m.X(v) : m.Y(v)) + 0.5;
          if (vertical) { g.moveTo(p, ry); g.lineTo(p, ry + rh); } else { g.moveTo(rx, p); g.lineTo(rx + rw, p); }
        }
        g.stroke();
      };
      rules(tx.minor, COL.minor, true); rules(ty.minor, COL.minor, false);
      rules(tx.major, COL.grid, true); rules(ty.major, COL.grid, false);
      g.strokeStyle = COL.axis; g.strokeRect(rx + 0.5, ry + 0.5, rw, rh);
      g.fillStyle = COL.text; g.textBaseline = 'top'; g.textAlign = 'center';
      if (!o.hideX) for (const v of tx.major) g.fillText(fx(v), Math.min(rx + rw - 10, Math.max(rx + 8, m.X(v))), ry + rh + 4);
      g.textAlign = 'right'; g.textBaseline = 'middle';
      for (const v of ty.major) g.fillText(fy(v), rx - 5, Math.min(ry + rh - 4, Math.max(ry + 5, m.Y(v))));
      if (o.unitX) { g.textBaseline = 'bottom'; g.fillText(o.unitX, rx + rw - 5, ry + rh - 4); }
      if (o.unitY) {
        const w = g.measureText(o.unitY).width + 8;
        g.fillStyle = 'rgba(6,9,10,.82)';
        g.fillRect(rx + 4, ry + 3, w, 15);
        g.fillStyle = COL.text; g.textAlign = 'left'; g.textBaseline = 'top';
        g.fillText(o.unitY, rx + 8, ry + 5);
      }
      return m;
    }

    clip(m, fn) {
      const g = this.g;
      g.save(); g.beginPath(); g.rect(...m.rect); g.clip(); fn(g); g.restore();
    }

    line(m, xs, ys, color, width, dash) {
      this.clip(m, (g) => {
        const top = m.rect[1] - 50, bot = m.rect[1] + m.rect[3] + 50;
        g.strokeStyle = color; g.lineWidth = width || 1.6; g.setLineDash(dash || []); g.lineJoin = 'round'; g.beginPath();
        let pen = false;
        for (let i = 0; i < xs.length; i++) {
          let y = m.Y(ys[i]);
          if (Number.isNaN(y)) { pen = false; continue; }
          y = Math.max(top, Math.min(bot, y));
          if (pen) g.lineTo(m.X(xs[i]), y); else { g.moveTo(m.X(xs[i]), y); pen = true; }
        }
        g.stroke();
      });
    }

    rule(x0, y0, x1, y1, color, dash) {
      const g = this.g;
      g.strokeStyle = color; g.lineWidth = 1; g.setLineDash(dash || [4, 4]);
      g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke(); g.setLineDash([]);
    }

    vline(m, x, color, label, row, dash) {
      const px = m.X(x), [rx, ry, rw, rh] = m.rect;
      if (!(px >= rx && px <= rx + rw)) return;
      this.rule(px, ry, px, ry + rh, color, dash);
      if (label) this.text(label, px + 4, ry + rh - 9 - 15 * (row || 0), color, rx + rw);
    }

    hline(m, y, color, dash) {
      const py = m.Y(y), [rx, ry, rw, rh] = m.rect;
      if (py >= ry && py <= ry + rh) this.rule(rx, py, rx + rw, py, color, dash);
    }

    /** 右侧放不下时翻到左侧；gap 为 x 与锚点的间距。 */
    text(s, x, y, color, maxX, gap) {
      const g = this.g, w = g.measureText(s).width;
      g.textBaseline = 'middle'; g.textAlign = 'left';
      const px = maxX && x + w > maxX - 2 ? x - w - 2 * (gap || 4) : x;
      g.fillStyle = 'rgba(6,9,10,.78)'; g.fillRect(px - 2, y - 7, w + 4, 14);
      g.fillStyle = color || COL.text; g.fillText(s, px, y);
    }

    dot(x, y, color, r) { const g = this.g; g.fillStyle = color; g.beginPath(); g.arc(x, y, r || 3.5, 0, 7); g.fill(); }

    zero(x, y, color, big) {
      const g = this.g;
      g.strokeStyle = color; g.lineWidth = big ? 2 : 1.6; g.beginPath(); g.arc(x, y, big ? 6 : 4.5, 0, 7); g.stroke();
    }

    pole(x, y, color, big) {
      const g = this.g, s = big ? 5.5 : 4.2;
      g.strokeStyle = color; g.lineWidth = big ? 2 : 1.6; g.beginPath();
      g.moveTo(x - s, y - s); g.lineTo(x + s, y + s); g.moveTo(x + s, y - s); g.lineTo(x - s, y + s); g.stroke();
    }

    /** 让 this.handles（{x, y, ...}）可拖动；onDrag(handle, x, y)。 */
    enableDrag(onDrag) {
      let active = null;
      const pos = (e) => { const r = this.cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
      const hit = (x, y, touch) => {
        let best = null, bd = touch ? 24 : 14;
        for (const h of this.handles) { const d = Math.hypot(h.x - x, h.y - y); if (d < bd) { bd = d; best = h; } }
        return best;
      };
      this.cv.addEventListener('pointerdown', (e) => {
        active = hit(...pos(e), e.pointerType === 'touch');
        if (!active) return;
        e.preventDefault();
        try { this.cv.setPointerCapture(e.pointerId); } catch (_) { /* 合成事件没有可捕获的指针 */ }
      });
      this.cv.addEventListener('pointermove', (e) => {
        const [x, y] = pos(e);
        if (active) onDrag(active, x, y); else this.cv.style.cursor = hit(x, y) ? 'grab' : '';
      });
      for (const n of ['pointerup', 'pointercancel']) this.cv.addEventListener(n, () => { active = null; });
    }
  }

  LP.ui = { Plot, COL, si, parseSI };
})(window);
