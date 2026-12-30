/* 由声明式字段生成控件；滑块与带 SI 前缀的数值框双向同步。另含本地存储与下载工具。 */
(function (root) {
  'use strict';
  const LP = root.LP, { si, parseSI } = LP.ui;
  const STEPS = 1000;

  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === 'class') e.className = v;
      else if (k === 'onclick') e.addEventListener('click', v);
      else e.setAttribute(k, v);
    }
    e.append(...kids);
    return e;
  }

  function toPos(f, v) {
    const t = f.scale === 'log' ? Math.log(Math.max(v, f.min) / f.min) / Math.log(f.max / f.min) : (v - f.min) / (f.max - f.min);
    return Math.round(Math.min(1, Math.max(0, t)) * STEPS);
  }

  function fromPos(f, p) {
    const t = p / STEPS, v = f.scale === 'log' ? f.min * Math.pow(f.max / f.min, t) : f.min + (f.max - f.min) * t;
    return Number(v.toPrecision(4));
  }

  /** 无量纲或倍率类字段直接显示数值，其余用 SI 前缀。 */
  function format(f, v) {
    if (f.unit && !['×', '拍'].includes(f.unit)) return si(v, 4, f.unit);
    const n = v !== 0 && Math.abs(v) < 1e-3 ? v.toExponential(3) : String(Number(v.toPrecision(4)));
    return f.unit ? n + ' ' + f.unit : n;
  }

  /** 渲染字段组，返回 {refresh, visibility, lock}；params 会被就地修改，cfg 为整份方案，供 when 判断跨组条件。 */
  function fields(box, list, params, onChange, cfg) {
    const items = [];
    box.textContent = '';
    const visibility = () => { for (const i of items) i.node.hidden = !!(i.f.when && !i.f.when(params, cfg)); };
    const put = (f, v) => { params[f.key] = v; visibility(); onChange(f.key); };
    for (const f of list) {
      let node, set, inputs;
      if (f.kind === 'num') {
        const txt = el('input', { type: 'text', 'aria-label': f.label, 'data-key': f.key });
        const rng = el('input', { type: 'range', min: 0, max: STEPS, 'aria-label': f.label + ' 滑块', 'data-slider': f.key });
        const err = el('small', { class: 'field-err', hidden: '' });
        const rangeHint = f.bounds ? '允许范围 ' + f.bounds.map((v) => format(f, v)).join(' – ') : (f.scale === 'log' ? '请输入大于 0 的数值' : '请输入非负数值');
        if (f.bounds) txt.title = rangeHint;
        const show = () => { txt.value = format(f, params[f.key]); txt.classList.remove('bad'); err.hidden = true; };
        set = () => { show(); rng.value = toPos(f, params[f.key]); };
        rng.addEventListener('input', () => { put(f, fromPos(f, Number(rng.value))); show(); });
        txt.addEventListener('change', () => {
          const v = parseSI(txt.value), ok = isFinite(v) && (f.scale === 'log' ? v > 0 : v >= 0) && (!f.bounds || (v >= f.bounds[0] && v <= f.bounds[1]));
          txt.classList.toggle('bad', !ok);
          err.textContent = ok ? '' : '数值无效（' + rangeHint + '）';
          err.hidden = ok;
          if (ok) { put(f, v); set(); }
        });
        node = el('div', { class: 'field' }, el('span', {}, f.label), txt, rng, err);
        inputs = [txt, rng];
      } else if (f.kind === 'select') {
        const s = el('select', { 'data-key': f.key }, ...f.options.map((o) => el('option', { value: o[0] }, o[1])));
        set = () => { s.value = params[f.key]; };
        s.addEventListener('change', () => put(f, s.value));
        node = el('label', { class: 'field wide' }, el('span', {}, f.label), s); inputs = [s];
      } else if (f.kind === 'bool') {
        const c = el('input', { type: 'checkbox', 'data-key': f.key });
        set = () => { c.checked = params[f.key]; };
        c.addEventListener('change', () => put(f, c.checked));
        node = el('label', { class: 'field check' }, el('span', {}, f.label), c); inputs = [c];
      } else {
        const t = el('input', { type: 'text', 'data-key': f.key, spellcheck: 'false' });
        set = () => { t.value = params[f.key]; };
        t.addEventListener('input', () => put(f, t.value));
        node = el('label', { class: 'field wide' }, el('span', {}, f.label), t); inputs = [t];
      }
      box.append(node);
      items.push({ f, node, set, inputs });
    }
    const api = {
      refresh() { for (const i of items) i.set(); visibility(); },
      visibility,
      lock(v) { for (const i of items) for (const x of i.inputs) x.disabled = v; },
    };
    api.refresh();
    return api;
  }

  function metric(label, value, note, cls) {
    return el('div', { class: 'metric ' + (cls || '') }, el('span', {}, label), el('b', {}, value), el('small', { title: note || '' }, note || '\u00a0'));
  }

  /** 单选按钮组。items: [[id, 文本]]，返回 select(id) 仅更新外观。 */
  function segment(box, items, onPick) {
    const btns = items.map(([id, label]) => el('button', { 'data-id': id, 'aria-pressed': 'false', onclick: () => { select(id); onPick(id); } }, label));
    const select = (id) => { for (const b of btns) b.setAttribute('aria-pressed', String(b.dataset.id === id)); };
    box.replaceChildren(...btns);
    return select;
  }

  // localStorage 可能被浏览器策略禁用，此时退化为会话内存储。
  const mem = {};
  const store = {
    get(k, def) {
      try { const v = localStorage.getItem(k); if (v !== null) return JSON.parse(v); } catch (_) { /* 见上 */ }
      return k in mem ? mem[k] : def;
    },
    set(k, v) {
      mem[k] = v;
      try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch (_) { return false; }
    },
  };

  function download(name, blob) {
    const url = URL.createObjectURL(blob), a = el('a', { href: url, download: name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  Object.assign(LP.ui, { el, fields, metric, segment, store, download });
})(window);
