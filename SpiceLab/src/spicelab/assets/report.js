const DATA = JSON.parse(document.getElementById("data").textContent);
const { meta, metrics, records, result } = DATA;
const byIndex = new Map(records.map((r) => [r.index, r]));
const app = document.getElementById("app");
const tip = document.getElementById("tooltip");

const STATUS = {
  safe: { label: "安全", glyph: "✓", color: "var(--good)" },
  marginal: { label: "临界", glyph: "!", color: "var(--warning)" },
  fail: { label: "失效", glyph: "✕", color: "var(--critical)" },
  error: { label: "仿真失败", glyph: "?", color: "var(--none)" },
};
const state = { metric: metrics[0].name, view: "status" };
const metricOf = (name) => metrics.find((m) => m.name === name);

/* ---------- 基础工具 ---------- */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}
function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined) node.setAttribute(k, v);
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}
const PREFIX = [[1e12, "T"], [1e9, "G"], [1e6, "M"], [1e3, "k"], [1, ""], [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"], [1e-12, "p"], [1e-15, "f"]];
const SI_UNITS = new Set(["", "Hz", "V", "A", "W", "Ω", "F", "H", "s", "J"]);
function fmt(value, unit = "", digits = 4) {
  if (value === null || value === undefined) return "—";
  if (typeof value !== "number") return String(value);
  if (value === 0) return unit ? `0 ${unit}` : "0";
  if (!SI_UNITS.has(unit)) return `${Number(value.toPrecision(digits))} ${unit}`;
  const size = Math.abs(Number(value.toPrecision(digits)));
  const [scale, prefix] = PREFIX.find(([s]) => size >= s) ?? PREFIX.at(-1);
  const text = String(Number((value / scale).toPrecision(digits)));
  return prefix || unit ? `${text} ${prefix}${unit}` : text;
}
const pct = (v) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);
const signed = (v, unit) => (v === null ? "—" : `${v > 0 ? "+" : ""}${fmt(v, unit)}`);
const paramLabel = (p) => (p === "temperature" ? "温度" : p);

function limitsText(m) {
  const parts = [];
  if (m.minimum !== null) parts.push(`≥ ${fmt(m.minimum, m.unit)}`);
  if (m.maximum !== null) parts.push(`≤ ${fmt(m.maximum, m.unit)}`);
  return parts.length ? parts.join(" 且 ") : "无限值";
}
function statusChip(key) {
  const s = STATUS[key];
  const ink = key === "marginal" ? "#0b0b0b" : "#fff";
  return el("span", { class: "status" }, el("i", { style: `background:${s.color};color:${ink}`, "aria-hidden": "true" }, s.glyph), s.label);
}

function hover(node, rows) {
  const show = (x, y) => {
    tip.replaceChildren(...rows().map(([value, label, color]) => el("div", {},
      color ? el("span", { class: "key line", style: `background:${color}` }) : null,
      el("b", {}, value), el("span", { class: "muted" }, label))));
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(4, Math.min(x + 14, innerWidth - box.width - 8))}px`;
    tip.style.top = `${y + 14 + box.height > innerHeight ? Math.max(4, y - box.height - 12) : y + 14}px`;
  };
  node.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  node.addEventListener("pointerleave", () => { tip.hidden = true; });
  node.addEventListener("focus", () => { const b = node.getBoundingClientRect(); show(b.right, b.top); });
  node.addEventListener("blur", () => { tip.hidden = true; });
  return node;
}
function recordRows(r) {
  return [
    ...metrics.map((m) => [fmt(r.metrics[m.name], m.unit), `${m.label} · ${STATUS[r.statuses[m.name]].label}`]),
    ...Object.entries(r.params).map(([k, v]) => [fmt(v), k]),
    ...(r.temperature !== null ? [[fmt(r.temperature, "°C"), "温度"]] : []),
    [`#${r.index}`, r.message || "仿真序号"],
  ];
}

/* ---------- 坐标 ---------- */
function ticks(low, high, count = 5) {
  if (low === high) return [low];
  const raw = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * power).find((s) => s >= raw);
  const out = [];
  for (let i = Math.ceil(low / step - 1e-9); i * step <= high + step * 1e-9; i += 1) out.push(Number((i * step).toPrecision(12)));
  return out;
}
function logTicks(low, high) {
  const out = [];
  for (let e = Math.floor(Math.log10(low)); e <= Math.ceil(Math.log10(high)); e += 1) out.push(10 ** e);
  const inside = out.filter((t) => t >= low * 0.999 && t <= high * 1.001);
  if (inside.length >= 3) return inside.filter((_, i) => i % Math.ceil(inside.length / 8) === 0);
  return ticks(low, high).filter((t) => t > 0);
}
function scale(low, high, from, to, log = false) {
  const f = log ? Math.log10 : (v) => v;
  const [a, b] = [f(low), f(high)];
  return (v) => from + ((f(v) - a) / (b - a || 1)) * (to - from);
}
function padded(values) {
  let low = Math.min(...values), high = Math.max(...values);
  const pad = (high - low) * 0.06 || Math.abs(high) * 0.05 || 1;
  return [low - pad, high + pad];
}
const W = 1060;

/* ---------- 表格与 CSV ---------- */
function csvCell(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return String(value);
  let text = String(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`; // 防止电子表格把文本当公式执行
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}
function download(name, columns, rows) {
  const lines = [[...columns.map((c) => c.label), "数据来源"], ...rows.map((r) => [...columns.map((c) => c.get(r)), meta.source])];
  const blob = new Blob(["\ufeff" + lines.map((l) => l.map(csvCell).join(",")).join("\r\n")], { type: "text/csv" });
  const link = el("a", { href: URL.createObjectURL(blob), download: `${name}.csv` });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
/** columns: {label, get(row) → 原始值, show?(row) → 节点/文本, text?: 左对齐, long?: 可换行} */
function tableCard(title, note, columns, rows, csvName) {
  let sort = { column: -1, dir: 1 };
  let current = rows;
  const body = el("tbody");
  const heads = columns.map((c, i) => el("th", { class: c.text ? "text" : null, scope: "col" }, el("button", {
    type: "button",
    onclick: () => { sort = { column: i, dir: sort.column === i ? -sort.dir : 1 }; draw(); },
  }, c.label)));
  function draw() {
    if (sort.column >= 0) {
      const { get } = columns[sort.column];
      current = [...rows].sort((a, b) => {
        const [x, y] = [get(a), get(b)];
        const [ex, ey] = [x === null || x === undefined, y === null || y === undefined];
        if (ex || ey) return ex - ey; // 缺失值始终排在最后
        const order = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "zh");
        return order * sort.dir;
      });
    }
    heads.forEach((h, i) => {
      const active = i === sort.column;
      h.setAttribute("aria-sort", active ? (sort.dir > 0 ? "ascending" : "descending") : "none");
      h.firstChild.textContent = columns[i].label + (active ? (sort.dir > 0 ? " ▲" : " ▼") : "");
    });
    body.replaceChildren(...current.map((r) => el("tr", {}, columns.map((c) => {
      const shown = c.show ? c.show(r) : c.get(r);
      return el("td", { class: [c.text && "text", c.long && "long"].filter(Boolean).join(" ") || null }, shown ?? "—");
    }))));
  }
  draw();
  return el("section", { class: "card" },
    el("div", { class: "tablebar" },
      el("div", {}, el("h2", {}, title), note ? el("p", { class: "muted" }, note) : null),
      el("button", { type: "button", onclick: () => download(csvName, columns, current) }, "导出 CSV")),
    el("div", { class: "scroll", tabindex: "0" }, el("table", {}, el("thead", {}, el("tr", {}, heads)), body)));
}
const metricColumns = () => metrics.map((m) => ({
  label: m.unit ? `${m.label} (${m.unit})` : m.label,
  get: (r) => r.metrics[m.name],
  show: (r) => {
    const bad = STATUS[r.statuses[m.name]];
    const flagged = r.statuses[m.name] !== "safe";
    return el("span", { title: bad.label }, flagged ? `${bad.glyph} ` : "", fmt(r.metrics[m.name], m.unit));
  },
}));
function recordsTable() {
  const params = [...new Set(records.flatMap((r) => Object.keys(r.params)))];
  const optional = [
    records.some((r) => r.temperature !== null) && { label: "温度 (°C)", get: (r) => r.temperature, show: (r) => fmt(r.temperature, "°C") },
    records.some((r) => r.removed.length) && { label: "移除元件", text: true, get: (r) => r.removed.join(" ") },
    records.some((r) => r.message) && { label: "信息", text: true, long: true, get: (r) => r.message },
  ];
  return tableCard("全部仿真记录", `${records.length} 次仿真，点击表头排序`, [
    { label: "#", get: (r) => r.index },
    { label: "阶段", text: true, get: (r) => r.tag },
    ...params.map((p) => ({ label: p, get: (r) => r.params[p] ?? null, show: (r) => fmt(r.params[p] ?? null) })),
    ...metricColumns(),
    { label: "判定", text: true, get: (r) => STATUS[r.overall].label, show: (r) => statusChip(r.overall) },
    { label: "耗时 (s)", get: (r) => r.duration_s },
    ...optional.filter(Boolean),
  ], records, `${meta.name}_${meta.mode}_records`);
}

/* ---------- 通用版块 ---------- */
const tile = (label, value, note) => el("div", { class: "card tile" }, el("span", { class: "muted" }, label), el("b", {}, value), note ? el("span", { class: "muted" }, note) : null);
const chartCard = (title, note, ...content) => el("section", { class: "card" }, el("h2", {}, title), note ? el("p", { class: "muted" }, note) : null,
  ...content.map((c) => (c instanceof SVGElement ? el("div", { class: "plot" }, c) : c)));
const legend = (items) => el("div", { class: "legend" }, items.map(([label, color, line]) => el("span", {}, el("i", { class: line ? "key line" : "key", style: `background:${color}` }), label)));
function limitLines(m, make) {
  return [["下限", m.minimum], ["上限", m.maximum]].filter(([, v]) => v !== null).map(([name, v]) => make(`${name} ${fmt(v, m.unit)}`, v, name));
}

/* ---------- grid ---------- */
function heatmap(m) {
  const [ax, ay] = result.axes;
  const nx = ax.values.length, ny = ay.values.length;
  const left = 84, top = 8, bottom = 48;
  const cw = (W - left - 8) / nx, ch = Math.max(16, Math.min(48, 520 / ny));
  const H = top + ch * ny + bottom;
  const values = result.cells.map((i) => byIndex.get(i).metrics[m.name]).filter((v) => v !== null);
  const low = Math.min(...values), high = Math.max(...values);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${m.label} 热力图，数值见下方表格` });
  result.cells.forEach((index, i) => {
    const r = byIndex.get(index), ix = i % nx, iy = Math.floor(i / nx);
    const x = left + ix * cw, y = top + (ny - 1 - iy) * ch;
    const value = r.metrics[m.name], status = state.view === "overall" ? r.overall : r.statuses[m.name];
    const g = svg("g");
    const rect = svg("rect", { x: x + 1, y: y + 1, width: Math.max(1, cw - 2), height: ch - 2, rx: 2, class: "mark" });
    let ink = "var(--ink)";
    if (state.view === "value" && value !== null) {
      const q = high > low ? Math.round(((value - low) / (high - low)) * 12) : 6;
      rect.setAttribute("fill", `var(--q${q})`);
      ink = q < 6 ? "var(--q-low-ink)" : "var(--q-high-ink)";
    } else {
      rect.setAttribute("fill", STATUS[status].color);
      rect.setAttribute("fill-opacity", status === "safe" ? 0.28 : 0.4);
    }
    g.append(rect);
    const number = value === null || value === undefined ? "—"
      : SI_UNITS.has(m.unit) ? fmt(value, "", 3)
      : Math.abs(value) < 5e-5 ? "0"
      : Math.abs(value) < 0.001 ? value.toFixed(4).replace(/0+$/, "").replace(/\.$/, "")
      : String(Number(value.toPrecision(3)));
    const glyph = state.view === "value" && status === "safe" ? "" : STATUS[status].glyph;
    const label = cw > (number.length + 2) * 7.5 ? `${glyph} ${number}`.trim() : cw > 13 ? glyph : "";
    if (label && ch >= 16) g.append(svg("text", { x: x + cw / 2, y: y + ch / 2 + 4, "text-anchor": "middle", style: `fill:${ink};pointer-events:none` }, label));
    root.append(hover(g, () => recordRows(r)));
  });
  const every = Math.ceil(52 / cw), everyY = Math.ceil(16 / ch);
  ax.values.forEach((v, i) => { if (i % every === 0) root.append(svg("text", { x: left + (i + 0.5) * cw, y: H - 28, "text-anchor": "middle" }, fmt(v, ax.unit, 3))); });
  ay.values.forEach((v, i) => { if (i % everyY === 0) root.append(svg("text", { x: left - 8, y: top + (ny - i - 0.5) * ch + 4, "text-anchor": "end" }, fmt(v, ay.unit, 3))); });
  root.append(svg("text", { x: left + (nx * cw) / 2, y: H - 6, "text-anchor": "middle", class: "value" }, ax.param));
  root.append(svg("text", { x: 14, y: top + (ny * ch) / 2, "text-anchor": "middle", transform: `rotate(-90 14 ${top + (ny * ch) / 2})`, class: "value" }, ay.param));
  const key = state.view === "value"
    ? el("div", { class: "legend" }, el("span", {}, fmt(low, m.unit), el("i", { class: "ramp" }), fmt(high, m.unit)), el("span", {}, "! 临界"), el("span", {}, "✕ 失效"))
    : el("div", { class: "legend" }, Object.keys(STATUS).map(statusChip));
  return [key, root];
}
function sweepLine(m) {
  const axis = result.axes[0];
  const points = result.cells.map((i) => byIndex.get(i)).map((r, i) => ({ r, x: axis.values[i], y: r.metrics[m.name] }));
  const valid = points.filter((p) => p.y !== null);
  if (!valid.length) return [el("p", {}, "没有有效数据")];
  const H = 360, left = 84, right = 20, top = 16, bottom = 48;
  const limits = [m.minimum, m.maximum].filter((v) => v !== null);
  const [y0, y1] = padded([...valid.map((p) => p.y), ...limits]);
  const log = axis.values[0] > 0 && axis.values.at(-1) / axis.values[0] >= 20;
  const sx = scale(axis.values[0], axis.values.at(-1), left, W - right, log), sy = scale(y0, y1, H - bottom, top);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${m.label} 随 ${axis.param} 变化` });
  for (const t of ticks(y0, y1)) root.append(svg("line", { x1: left, x2: W - right, y1: sy(t), y2: sy(t), class: "gridline" }), svg("text", { x: left - 8, y: sy(t) + 4, "text-anchor": "end" }, fmt(t, m.unit, 3)));
  for (const t of log ? logTicks(axis.values[0], axis.values.at(-1)) : ticks(axis.values[0], axis.values.at(-1), 8)) root.append(svg("text", { x: sx(t), y: H - 28, "text-anchor": "middle" }, fmt(t, axis.unit, 3)));
  root.append(svg("line", { x1: left, x2: W - right, y1: H - bottom, y2: H - bottom, class: "axis" }), svg("text", { x: (left + W - right) / 2, y: H - 6, "text-anchor": "middle", class: "value" }, axis.param));
  limitLines(m, (label, v, name) => root.append(svg("line", { x1: left, x2: W - right, y1: sy(v), y2: sy(v), class: "limit" }), svg("text", { x: W - right, y: sy(v) + (name === "下限" ? 14 : -5), "text-anchor": "end" }, label)));
  let path = "", pen = "M";
  for (const p of points) { if (p.y === null) { pen = "M"; } else { path += `${pen}${sx(p.x)},${sy(p.y)}`; pen = "L"; } }
  root.append(svg("path", { d: path, fill: "none", stroke: "var(--s1)", "stroke-width": 2, "stroke-linejoin": "round" }));
  for (const p of valid) {
    const status = p.r.statuses[m.name];
    const cx = sx(p.x), cy = sy(p.y);
    if (status === "safe") root.append(svg("circle", { cx, cy, r: 4.5, fill: "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }));
    else if (status === "marginal") root.append(svg("path", { d: `M${cx},${cy - 7}L${cx + 7},${cy + 5}H${cx - 7}Z`, fill: STATUS.marginal.color, stroke: "var(--surface)", "stroke-width": 1.5 }));
    else root.append(svg("path", { d: `M${cx - 5},${cy - 5}l10,10m0,-10l-10,10`, stroke: STATUS.fail.color, "stroke-width": 3, "stroke-linecap": "round" }));
  }
  const cross = svg("line", { y1: top, y2: H - bottom, class: "axis", visibility: "hidden" });
  const area = svg("rect", { x: left, y: top, width: W - left - right, height: H - top - bottom, fill: "transparent" });
  let nearest = points[0];
  area.addEventListener("pointermove", (e) => {
    const box = root.getBoundingClientRect(), px = ((e.clientX - box.left) / box.width) * W;
    nearest = points.reduce((a, b) => (Math.abs(sx(b.x) - px) < Math.abs(sx(a.x) - px) ? b : a));
    cross.setAttribute("x1", sx(nearest.x)); cross.setAttribute("x2", sx(nearest.x)); cross.setAttribute("visibility", "visible");
  });
  area.addEventListener("pointerleave", () => cross.setAttribute("visibility", "hidden"));
  root.append(cross, hover(area, () => recordRows(nearest.r)));
  return [legend([["安全（圆点）", "var(--s1)"], ["临界（三角）", "var(--warning)"], ["失效（叉号）", "var(--critical)"]]), root];
}
function gridView(m) {
  const total = result.cells.length, count = (k) => result.counts[k] ?? 0;
  const twoD = result.axes.length === 2;
  const chart = twoD && !result.cells.some((i) => byIndex.get(i).metrics[m.name] !== null) ? [el("p", {}, "没有有效数据")] : twoD ? heatmap(m) : sweepLine(m);
  const title = twoD && state.view === "overall" ? "全部指标综合判定（格内数值为所选指标）" : `${m.label}（${limitsText(m)}）`;
  return [
    el("div", { class: "tiles" },
      tile("安全", `${count("safe")} / ${total}`, "全部指标留有裕量"),
      tile("临界", String(count("marginal")), "满足限值但裕量不足"),
      tile("失效", String(count("fail")), "至少一项越限"),
      tile("仿真失败", String(count("error")), "无有效测量")),
    chartCard(title, `${result.axes.map((a) => a.param).join(" × ")} · ${meta.source}`, ...chart),
  ];
}

/* ---------- mc ---------- */
function histogram(m) {
  const samples = result.samples.map((i) => byIndex.get(i));
  const values = samples.map((r) => r.metrics[m.name]).filter((v) => v !== null);
  if (!values.length) return [el("p", {}, "没有有效数据")];
  const low = Math.min(...values), high = Math.max(...values), spread = high - low || Math.abs(high) * 0.01 || 1;
  const n = Math.max(6, Math.min(40, Math.ceil(2 * Math.cbrt(values.length))));
  const width = spread / n, bins = Array.from({ length: n }, (_, i) => ({ from: low + i * width, to: low + (i + 1) * width, count: 0 }));
  for (const v of values) bins[Math.min(n - 1, Math.floor((v - low) / width))].count += 1;
  const near = [m.minimum, m.maximum].filter((v) => v !== null && v > low - spread && v < high + spread);
  const [x0, x1] = padded([low, high, ...near]);
  const H = 340, left = 56, right = 20, top = 34, bottom = 48, peak = Math.max(...bins.map((b) => b.count));
  const sx = scale(x0, x1, left, W - right), sy = scale(0, peak * 1.05, H - bottom, top);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${m.label} 分布直方图` });
  for (const t of ticks(0, peak, 4).filter(Number.isInteger)) root.append(svg("line", { x1: left, x2: W - right, y1: sy(t), y2: sy(t), class: "gridline" }), svg("text", { x: left - 8, y: sy(t) + 4, "text-anchor": "end" }, String(t)));
  for (const b of bins) {
    if (!b.count) continue;
    const x = sx(b.from) + 1, w = Math.max(1, sx(b.to) - sx(b.from) - 2), y = sy(b.count), h = H - bottom - y, r = Math.min(4, w / 2, h);
    const bar = svg("path", { d: `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`, fill: "var(--s1)", class: "mark", tabindex: 0 });
    root.append(hover(bar, () => [[`${b.count} 个样本`, pct(b.count / values.length)], [`${fmt(b.from, m.unit)} ~ ${fmt(b.to, m.unit)}`, m.label]]));
  }
  root.append(svg("line", { x1: left, x2: W - right, y1: H - bottom, y2: H - bottom, class: "axis" }));
  for (const t of ticks(x0, x1, 8)) root.append(svg("text", { x: sx(t), y: H - 28, "text-anchor": "middle" }, fmt(t, m.unit)));
  root.append(svg("text", { x: (left + W - right) / 2, y: H - 6, "text-anchor": "middle", class: "value" }, m.label));
  const hidden = [];
  limitLines(m, (label, v, name) => {
    if (!near.includes(v)) { hidden.push(label); return; }
    const flip = name === "上限" ? sx(v) > W - 140 : sx(v) > 160;
    root.append(svg("line", { x1: sx(v), x2: sx(v), y1: top - 12, y2: H - bottom, class: "limit" }), svg("text", { x: sx(v) + (flip ? -6 : 6), y: top - 16, "text-anchor": flip ? "end" : "start" }, label));
  });
  return [root, hidden.length ? el("p", { class: "muted" }, `远离分布、未画出的限值：${hidden.join("，")}`) : null];
}
function mcView(m) {
  const s = result.metrics[m.name];
  const cornerRows = [["最小角", s.corner_min], ["最大角", s.corner_max]].filter(([, i]) => i !== null).map(([name, i]) => ({ name, r: byIndex.get(i) }));
  const corners = result.corners.map((i) => byIndex.get(i));
  const badCorners = corners.filter((r) => ["fail", "error"].includes(r.statuses[m.name])).length;
  const [lo, hi] = result.yield_ci95;
  const stats = [["标称值", s.nominal], ["均值", s.mean], ["标准差", s.stdev], ["最小值", s.min], ...Object.entries(s.quantiles), ["最大值", s.max]].map(([label, value]) => ({ label, value }));
  const params = result.spreads.map((p) => p.param);
  return [
    el("div", { class: "tiles" },
      tile("总良率", pct(result.yield), `95% 置信区间 ${pct(lo)} ~ ${pct(hi)}`),
      tile(`${m.label} 良率`, pct(s.yield), limitsText(m)),
      tile("样本数", String(result.samples.length), `随机种子 ${result.seed}，无效 ${s.failed_runs}`),
      tile("最坏角范围", cornerRows.length ? cornerRows.map(({ r }) => fmt(r.metrics[m.name], m.unit, 3)).join(" ~ ") : corners.length ? "无有效数据" : "未启用",
        corners.length ? `${{ full: "全组合", sensitivity: "灵敏度法" }[result.corner_method]} ${corners.length} 个角，${badCorners} 个越限或无效` : "")),
    chartCard(`${m.label} 分布`, `${s.count} 个有效样本 · ${meta.source}`, ...histogram(m).filter(Boolean)),
    tableCard("统计与分位值", m.label, [
      { label: "统计量", text: true, get: (r) => r.label },
      { label: m.unit ? `数值 (${m.unit})` : "数值", get: (r) => r.value, show: (r) => fmt(r.value, m.unit, 5) },
    ], stats, `${meta.name}_mc_stats_${m.name}`),
    cornerRows.length ? tableCard("最坏角", `${m.label} 达到极值时的参数组合`, [
      { label: "角", text: true, get: (r) => r.name },
      ...params.map((p) => ({ label: paramLabel(p), get: ({ r }) => (p === "temperature" ? r.temperature : r.params[p]), show: ({ r }) => (p === "temperature" ? fmt(r.temperature, "°C") : fmt(r.params[p])) })),
      ...metricColumns().map((c) => ({ ...c, get: ({ r }) => c.get(r), show: ({ r }) => c.show(r) })),
      { label: "判定", text: true, get: ({ r }) => STATUS[r.overall].label, show: ({ r }) => statusChip(r.overall) },
    ], cornerRows, `${meta.name}_corners_${m.name}`) : null,
  ];
}

/* ---------- ablation ---------- */
function contributionBars(m, data) {
  const rows = data.factors, left = 190, right = 90, band = 56, top = 8, bottom = 34, H = top + rows.length * band + bottom;
  const effects = rows.flatMap((r) => [r.leave_one_out, r.add_one_in]).filter((v) => v !== null);
  if (!effects.length) return [el("p", {}, "没有有效数据")];
  let low = Math.min(0, ...effects), high = Math.max(0, ...effects);
  if (low === high) high = 1;
  const pad = low < 0 ? 90 : 0;
  const sx = scale(low, high, left + pad, W - right);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `各因素对 ${m.label} 的影响` });
  for (const t of ticks(low, high, 6)) root.append(svg("line", { x1: sx(t), x2: sx(t), y1: top, y2: H - bottom, class: "gridline" }), svg("text", { x: sx(t), y: H - 12, "text-anchor": "middle" }, fmt(t, m.unit, 3)));
  rows.forEach((row, i) => {
    const y = top + i * band;
    root.append(svg("text", { x: left - 12, y: y + band / 2 + 4, "text-anchor": "end", class: "value" }, row.factor));
    [["leave_one_out", "var(--s1)", "关闭后的变化量"], ["add_one_in", "var(--s2)", "单独开启的变化量"]].forEach(([key, color, label], k) => {
      const v = row[key], by = y + 10 + k * 19, h = 17;
      if (v === null) { root.append(svg("text", { x: sx(0) + 6, y: by + 13 }, "仿真失败")); return; }
      const a = sx(0), b = sx(v), dir = v < 0 ? -1 : 1, r = Math.min(4, Math.abs(b - a));
      const bar = svg("path", { d: `M${a},${by}H${b - dir * r}Q${b},${by} ${b},${by + r}V${by + h - r}Q${b},${by + h} ${b - dir * r},${by + h}H${a}Z`, fill: color });
      const hit = svg("rect", { x: Math.min(a, b) - 4, y: by - 1, width: Math.abs(b - a) + 8, height: h + 2, fill: "transparent", tabindex: 0 });
      root.append(bar, svg("text", { x: b + dir * 6, y: by + 13, "text-anchor": v < 0 ? "end" : "start", class: "value" }, signed(v, m.unit)),
        hover(hit, () => [[signed(v, m.unit), label, color], [pct(row.share), "占全部关闭影响的比例"], [row.factor, m.label]]));
    });
  });
  root.append(svg("line", { x1: sx(0), x2: sx(0), y1: top, y2: H - bottom, class: "axis" }));
  return [legend([["逐一关闭：完整模型 − 关闭该项", "var(--s1)"], ["逐一开启：仅开启该项 − 理想模型", "var(--s2)"]]), root];
}
function ablationView(m) {
  const data = result.metrics[m.name], top = data.factors[0];
  const zero = !top.leave_one_out;
  return [
    el("div", { class: "tiles" },
      tile("完整模型", fmt(data.full, m.unit), "全部非理想项开启"),
      tile("理想模型", fmt(data.ideal, m.unit), "全部非理想项关闭"),
      tile("影响最大", zero ? "无" : top.factor, zero ? "" : `占 ${pct(top.share)}`),
      tile("交互作用", data.interaction === null ? "—" : signed(data.interaction, m.unit), "总差距中不能由单因素相加解释的部分")),
    chartCard(`各因素对 ${m.label} 的影响`, `按逐一关闭的影响绝对值排序，正值表示该因素使指标升高；远小于指标本身的影响可能只是数值误差，请减小步长复核 · ${meta.source}`, ...contributionBars(m, data)),
    tableCard("贡献明细", m.label, [
      { label: "因素", text: true, get: (r) => r.factor },
      { label: "逐一关闭影响", get: (r) => r.leave_one_out, show: (r) => signed(r.leave_one_out, m.unit) },
      { label: "占比", get: (r) => r.share, show: (r) => pct(r.share) },
      { label: "逐一开启影响", get: (r) => r.add_one_in, show: (r) => signed(r.add_one_in, m.unit) },
      { label: "关闭后指标", get: (r) => r.without, show: (r) => fmt(r.without, m.unit) },
      { label: "仅开启时指标", get: (r) => r.only, show: (r) => fmt(r.only, m.unit) },
    ], data.factors, `${meta.name}_ablation_${m.name}`),
  ];
}

/* ---------- optimize ---------- */
const PHASES = { global: ["全局采样", "var(--s1)"], local: ["局部精修", "var(--s2)"], snap: ["标准值复跑", "var(--s3)"] };
function convergence() {
  const points = result.trace.map((t, i) => ({ ...t, n: i + 1 })).filter((t) => t.cost !== null);
  if (!points.length) return [el("p", {}, "没有有效数据")];
  const H = 360, left = 84, right = 20, top = 16, bottom = 48;
  // 代价可能为负，且惩罚项会让不可行点高出几个数量级，因此画“与最低代价之差”的对数。
  const low = Math.min(...points.map((p) => p.cost)), high = Math.max(...points.map((p) => p.cost));
  const floor = Math.max((high - low) * 1e-6, Math.min(...points.map((p) => p.cost - low).filter((d) => d > 0), 1)) || 1e-6;
  const gap = (cost) => Math.max(cost - low, floor);
  const y0 = floor / 1.5, y1 = Math.max(gap(high), floor * 10) * 1.5;
  const sx = scale(1, Math.max(2, result.trace.length), left + 8, W - right), sy = scale(y0, y1, H - bottom, top, true);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "寻优收敛过程" });
  const number = (t) => (t < 1e-2 || t >= 1e4 ? t.toExponential(0) : String(Number(t.toPrecision(3))));
  for (const t of logTicks(y0, y1)) root.append(svg("line", { x1: left, x2: W - right, y1: sy(t), y2: sy(t), class: "gridline" }), svg("text", { x: left - 8, y: sy(t) + 4, "text-anchor": "end" }, number(t)));
  for (const t of ticks(1, result.trace.length, 8).filter(Number.isInteger)) root.append(svg("text", { x: sx(t), y: H - 28, "text-anchor": "middle" }, String(t)));
  root.append(svg("line", { x1: left, x2: W - right, y1: H - bottom, y2: H - bottom, class: "axis" }), svg("text", { x: (left + W - right) / 2, y: H - 6, "text-anchor": "middle", class: "value" }, "求值次序"));
  let best = Infinity, path = "";
  for (const p of points) { const next = Math.min(best, p.cost); path += path ? `H${sx(p.n)}V${sy(gap(next))}` : `M${sx(p.n)},${sy(gap(next))}`; best = next; }
  root.append(svg("path", { d: path, fill: "none", stroke: "var(--ink-2)", "stroke-width": 2 }));
  for (const p of points) {
    const color = PHASES[p.phase][1], g = svg("g"), cx = sx(p.n), cy = sy(gap(p.cost));
    g.append(svg("circle", { cx, cy, r: 12, fill: "transparent" }), svg("circle", { cx, cy, r: 4, fill: p.feasible ? color : "var(--surface)", stroke: p.feasible ? "var(--surface)" : color, "stroke-width": 2 }));
    root.append(hover(g, () => [[p.cost.toPrecision(5), `代价 · ${PHASES[p.phase][0]} · ${p.feasible ? "满足约束" : "违反约束"}`, color], ...recordRows(byIndex.get(p.run))]));
  }
  const used = Object.keys(PHASES).filter((k) => points.some((p) => p.phase === k));
  return [legend([...used.map((k) => PHASES[k]), ["当前最优", "var(--ink-2)", true]]), root,
    el("p", { class: "muted" }, "纵轴为各点代价与全程最低代价之差（对数刻度），落在底部即最优；空心点表示违反约束。悬停可看实际代价。")];
}
function optimizeView() {
  const final = result.solutions.at(-1), r = byIndex.get(final.run);
  const goal = (o) => ({ minimize: "最小化", maximize: "最大化", target: `目标 ${fmt(o.target, metricOf(o.metric).unit)}` })[o.goal];
  const rows = result.solutions.map((s) => ({ s, r: byIndex.get(s.run) }));
  const wrapped = metricColumns().map((c) => ({ ...c, get: (x) => c.get(x.r), show: (x) => c.show(x.r) }));
  return [
    el("div", { class: "tiles" },
      ...result.objectives.map((o) => tile(metricOf(o.metric).label, fmt(r.metrics[o.metric], metricOf(o.metric).unit), goal(o))),
      ...result.variables.map((v) => tile(v.param, fmt(final.values[v.param]), v.snap ? `${v.snap} 标准值` : "连续值")),
      tile("约束", final.feasible ? "✓ 满足" : "✕ 违反", final.label)),
    tableCard("方案对比", "每个方案的指标均来自对应参数的实际仿真", [
      { label: "方案", text: true, get: (x) => x.s.label },
      ...result.variables.map((v) => ({ label: v.param, get: (x) => x.s.values[v.param], show: (x) => fmt(x.s.values[v.param], "", 5) })),
      ...wrapped,
      { label: "代价", get: (x) => x.s.cost, show: (x) => (x.s.cost === null ? "—" : x.s.cost.toPrecision(4)) },
      { label: "判定", text: true, get: (x) => STATUS[x.r.overall].label, show: (x) => statusChip(x.r.overall) },
    ], rows, `${meta.name}_solutions`),
    chartCard("收敛过程", `代价 = 加权目标 + 约束惩罚，越低越好 · 随机种子 ${result.seed} · ${meta.source}`, ...convergence()),
  ];
}

/* ---------- 页面 ---------- */
function filters() {
  if (meta.mode === "optimize") return null;
  const metricSelect = el("select", { onchange: (e) => { state.metric = e.target.value; draw(); } },
    metrics.map((m) => el("option", { value: m.name, selected: m.name === state.metric }, m.label)));
  const views = meta.mode === "grid" && result.axes.length === 2
    ? el("label", {}, "显示 ", el("select", { onchange: (e) => { state.view = e.target.value; draw(); } },
      [["status", "所选指标的判定"], ["value", "所选指标的数值"], ["overall", "全部指标综合判定"]].map(([v, t]) => el("option", { value: v, selected: v === state.view }, t))))
    : null;
  return el("div", { class: "filters" }, el("label", {}, "指标 ", metricSelect), views);
}
const fixed = Object.entries(meta.fixed_params).map(([k, v]) => `${k}=${fmt(v)}`).join("，");
const content = el("div", { class: "stack" });
function draw() {
  const m = metricOf(state.metric);
  const views = { grid: gridView, mc: mcView, ablation: ablationView, optimize: optimizeView };
  content.replaceChildren(...views[meta.mode](m).filter(Boolean));
}
app.append(...[
  el("header", { class: "head" },
    el("div", {}, el("h1", {}, meta.name), el("p", { class: "muted" }, `${meta.mode_title} · 网表 ${meta.netlist} · ${meta.analyses.join(" ")} · ${meta.schedule}`),
      el("p", { class: "muted" }, `${meta.simulator || "仿真器版本未知"} · 生成于 ${meta.generated}${fixed ? ` · 固定参数 ${fixed}` : ""}`)),
    el("span", { class: "badge" }, meta.source)),
  ...meta.warnings.map((w) => el("div", { class: "card notice" }, `⚠ ${w}`)),
  filters(), content, recordsTable(),
].filter(Boolean));
draw();
