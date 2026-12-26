import { editText, formatValue, parseValue } from './format.js';

const STEPS = 1000;

export function element(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

/** 按预设描述生成参数控件；send(name, value) 返回 Promise。 */
export class ParamPanel {
  constructor(root, send) {
    this.root = root;
    this.send = send;
    this.rows = new Map();
  }

  build(params) {
    this.rows.clear();
    const groups = Map.groupBy ? Map.groupBy(params, (p) => p.group)
      : params.reduce((m, p) => m.set(p.group, [...(m.get(p.group) ?? []), p]), new Map());
    this.root.replaceChildren(...[...groups].flatMap(([name, items]) =>
      [element('h2', { textContent: name }), ...items.map((p) => this.#row(p))]));
  }

  update(values) {
    for (const [name, row] of this.rows) {
      if (name in values && performance.now() > row.holdUntil) row.show(values[name]);
    }
  }

  #row(p) {
    const row = { holdUntil: 0, timer: 0, value: p.value };
    this.rows.set(p.name, row);
    const name = element('span', { className: 'name', textContent: p.label,
      title: `${p.name}\n默认 ${p.type === 'bool' ? (p.default ? '开' : '关') : formatValue(p.default, p.unit)}（双击恢复）` });
    const submit = (value) => {
      // 本地修改后短暂忽略服务端回传，避免拖动时滑块回跳。
      row.holdUntil = performance.now() + 400;
      row.show(value);
      clearTimeout(row.timer);
      row.timer = setTimeout(() => {
        this.send(p.name, value).catch(() => { row.holdUntil = 0; });
      }, 40);
    };
    name.addEventListener('dblclick', () => submit(p.default));

    if (p.type === 'bool') {
      const box = element('input', { type: 'checkbox', ariaLabel: p.label });
      box.addEventListener('change', () => submit(box.checked ? 1 : 0));
      row.show = (v) => { box.checked = v !== 0; name.classList.toggle('changed', v !== p.default); };
      row.show(p.value);
      return element('div', { className: 'param' }, element('div', { className: 'row' }, name, box));
    }

    const toSlider = (v) => STEPS * (p.log ? Math.log(v / p.min) / Math.log(p.max / p.min) : (v - p.min) / (p.max - p.min));
    const fromSlider = (s) => {
      let v = p.log ? p.min * (p.max / p.min) ** (s / STEPS) : p.min + (p.max - p.min) * s / STEPS;
      if (p.log) v = Number(v.toPrecision(3));
      if (p.type === 'int') v = Math.round(v);
      else if (p.step) v = Number((Math.round((v - p.min) / p.step) * p.step + p.min).toPrecision(10));
      return Math.max(p.min, Math.min(p.max, v));
    };
    const text = element('input', { type: 'text', ariaLabel: p.label });
    const slider = element('input', { type: 'range', min: 0, max: STEPS, step: 1, ariaLabel: `${p.label} 滑块` });
    slider.addEventListener('input', () => submit(fromSlider(Number(slider.value))));
    text.addEventListener('change', () => {
      const v = parseValue(text.value);
      if (Number.isNaN(v)) row.show(row.value); else submit(v);
    });
    text.addEventListener('keydown', (e) => { if (e.key === 'Enter') text.blur(); });
    row.show = (v) => {
      row.value = v;
      if (document.activeElement !== text) text.value = editText(v, p.unit);
      slider.value = toSlider(v);
      name.classList.toggle('changed', Math.abs(v - p.default) > 1e-9 * Math.abs(p.default));
    };
    row.show(p.value);
    return element('div', { className: 'param' },
      element('div', { className: 'row' }, name, text, element('span', { className: 'unit', textContent: p.unit })), slider);
  }
}

export class FaultPanel {
  constructor(root, toggle) {
    this.root = root;
    this.toggle = toggle;
    this.buttons = new Map();
  }

  build(faults) {
    this.buttons.clear();
    this.root.replaceChildren(...faults.map((f) => {
      const state = element('span', { className: 'state' });
      const button = element('button', { className: 'fault', title: `${f.description ? f.description + '\n' : ''}${f.type} → ${f.target}` },
        element('span', { textContent: f.label }), state);
      button.addEventListener('click', () => this.toggle(f.id, button.ariaPressed !== 'true'));
      this.buttons.set(f.id, { button, state, auto: f.auto });
      return button;
    }));
    this.update([]);
  }

  update(active) {
    for (const [id, { button, state, auto }] of this.buttons) {
      const on = active.includes(id);
      button.ariaPressed = String(on);
      state.textContent = on ? '生效中' : auto ? '自动触发' : '注入';
    }
  }
}
