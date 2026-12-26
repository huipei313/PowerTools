// 由病例的 topology 渲染 SVG 原理图，以及热像叠加层。
window.DebugER = window.DebugER || {};

DebugER.Schematic = (function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const STUB = 15;

  function el(tag, attrs = {}, ...children) {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    node.append(...children);
    return node;
  }
  const path = (d, cls = "sym") => el("path", { d, class: cls });
  const text = (x, y, content, cls, anchor = "middle") =>
    el("text", { x, y, class: cls, "text-anchor": anchor }, content);

  const TWO_PIN = { a: [-40, 0], b: [40, 0] };
  const PINS = {
    resistor: TWO_PIN, capacitor: TWO_PIN, inductor: TWO_PIN, fuse: TWO_PIN, switch: TWO_PIN, load: TWO_PIN,
    diode: { a: [-40, 0], k: [40, 0] },
    led: { a: [-40, 0], k: [40, 0] },
    source: { p: [-40, 0], n: [40, 0] },
    nmos: { g: [-40, 0], d: [20, -40], s: [20, 40] },
    pmos: { g: [-40, 0], s: [20, -40], d: [20, 40] },
    opamp: { inp: [-50, 20], inn: [-50, -20], out: [50, 0], vp: [0, -40], vn: [0, 40] },
    transformer: { p1: [-40, -40], p2: [-40, 40], s1: [40, -40], s2: [40, 40] },
  };

  const FET = "M-40 0H-12M-12 -16V16M-5 -18V-8M-5 -5V5M-5 8V18M-5 -13H20V-40M-5 13H20V40M-5 0H20V13M20 -26H33V26H20";
  const SYMBOLS = {
    resistor: () => [path("M-40 0H-20M20 0H40M-20 -8H20V8H-20Z")],
    capacitor: () => [path("M-40 0H-5M5 0H40M-5 -14V14M5 -14V14")],
    inductor: () => [path("M-40 0H-24a6 6 0 0 1 12 0a6 6 0 0 1 12 0a6 6 0 0 1 12 0a6 6 0 0 1 12 0H40")],
    fuse: () => [path("M-40 0H40M-20 -7H20V7H-20Z")],
    switch: () => [path("M-40 0H-16L14 -14M16 0H40")],
    load: () => [path("M-40 0H-22M22 0H40M-22 -12H22V12H-22ZM-22 12L22 -12")],
    diode: () => [path("M-40 0H40M12 -11V11"), path("M-10 -11L12 0L-10 11Z", "sym solid")],
    led: () => [path("M-40 0H40M12 -11V11M2 -14L10 -24M10 -12L18 -22"), path("M-10 -11L12 0L-10 11Z", "sym solid")],
    source: () => [path("M-40 0H-20M20 0H40M-20 0a20 20 0 1 0 40 0a20 20 0 1 0 -40 0M-13 0H-5M-9 -4V4M9 -4V4")],
    nmos: () => [path(FET), path("M27 5L33 -5L39 5Z M27 -5H39", "sym solid"), path("M-5 0L4 -4V4Z", "sym solid")],
    pmos: () => [path(FET), path("M27 5L33 -5L39 5Z M27 -5H39", "sym solid"), path("M8 0L-1 -4V4Z", "sym solid")],
    opamp: () => [path("M-50 20H-35M-50 -20H-35M38 0H50M0 -40V-20M0 40V20M-35 -38V38L38 0ZM-30 20H-22M-26 16V24M-30 -20H-22")],
    transformer: () => [
      path("M-40 -40H-14V-24a6 6 0 0 1 0 12a6 6 0 0 1 0 12a6 6 0 0 1 0 12a6 6 0 0 1 0 12V40H-40"),
      path("M40 -40H14V-24a6 6 0 0 0 0 12a6 6 0 0 0 0 12a6 6 0 0 0 0 12a6 6 0 0 0 0 12V40H40M-3 -28V28M3 -28V28"),
    ],
  };

  function icPins(comp) {
    const [w, h] = comp.size;
    const out = {};
    const spread = (names = [], length, place) =>
      names.forEach((name, i) => (out[name] = place(-length / 2 + (length * (i + 1)) / (names.length + 1))));
    spread(comp.sides.left, h, (y) => ({ at: [-w / 2 - STUB, y], stub: [STUB, 0], label: [-w / 2 + 5, y + 4, "start"] }));
    spread(comp.sides.right, h, (y) => ({ at: [w / 2 + STUB, y], stub: [-STUB, 0], label: [w / 2 - 5, y + 4, "end"] }));
    spread(comp.sides.top, w, (x) => ({ at: [x, -h / 2 - STUB], stub: [0, STUB], label: [x, -h / 2 + 13, "middle"] }));
    spread(comp.sides.bottom, w, (x) => ({ at: [x, h / 2 + STUB], stub: [0, -STUB], label: [x, h / 2 - 5, "middle"] }));
    return out;
  }

  function rotate([x, y], deg) {
    if (deg === 90) return [-y, x];
    if (deg === 180) return [-x, -y];
    if (deg === 270) return [y, -x];
    return [x, y];
  }

  function pinPosition(comp, pin) {
    const local = comp.kind === "ic" ? icPins(comp)[pin].at : PINS[comp.kind][pin];
    const [x, y] = rotate(local, comp.rot || 0);
    return [comp.at[0] + x, comp.at[1] + y];
  }

  function nearestOnPath([px, py], pts) {
    let best = pts[0];
    let bestD = Infinity;
    const consider = (x, y) => {
      const d = (x - px) ** 2 + (y - py) ** 2;
      if (d < bestD) [best, bestD] = [[x, y], d];
    };
    pts.forEach(([x, y]) => consider(x, y));
    pts.slice(1).forEach(([x2, y2], i) => {
      const [x1, y1] = pts[i];
      const len = (x2 - x1) ** 2 + (y2 - y1) ** 2;
      if (!len) return;
      const k = Math.min(1, Math.max(0, ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / len));
      consider(x1 + k * (x2 - x1), y1 + k * (y2 - y1));
    });
    return best;
  }

  function componentLabel(comp) {
    if (comp.kind === "opamp" && !comp.label_side) {
      return el("g", {}, text(22, 34, comp.id, "comp-id", "start"), text(22, 49, comp.value || "", "comp-value", "start"));
    }
    if (comp.kind === "ic") {
      const g = el("g", {}, text(0, -2, comp.id, "comp-id"));
      if (comp.value) g.append(text(0, 13, comp.value, "comp-value"));
      return g;
    }
    const vertical = (comp.rot || 0) % 180 === 90;
    const tall = ["nmos", "pmos", "opamp", "transformer"].includes(comp.kind);
    const side = comp.label_side || (comp.kind === "transformer" ? "bottom" : vertical || tall ? "right" : "top");
    const label = comp.value ? `${comp.id}  ${comp.value}` : comp.id;
    if (side === "top") return text(0, tall ? -52 : -19, label, "comp-line");
    if (side === "bottom") return text(0, tall ? 58 : 28, label, "comp-line");
    const dx = (side === "right" ? 1 : -1) * (tall ? 46 : comp.kind === "source" ? 26 : 19);
    const anchor = side === "right" ? "start" : "end";
    const g = el("g", {}, text(dx, -2, comp.id, "comp-id", anchor));
    if (comp.value) g.append(text(dx, 13, comp.value, "comp-value", anchor));
    return g;
  }

  function drawComponent(comp, onInspect) {
    const [x, y] = comp.at;
    const body = el("g", { transform: `rotate(${comp.rot || 0})` });
    if (comp.kind === "ic") {
      const [w, h] = comp.size;
      body.append(el("rect", { x: -w / 2, y: -h / 2, width: w, height: h, rx: 3, class: "sym ic" }));
      for (const [name, pin] of Object.entries(icPins(comp))) {
        body.append(path(`M${pin.at[0]} ${pin.at[1]}l${pin.stub[0]} ${pin.stub[1]}`));
        body.append(text(pin.label[0], pin.label[1], name, "pin-name", pin.label[2]));
      }
    } else {
      body.append(...SYMBOLS[comp.kind]());
    }
    const [hw, hh] = comp.kind === "ic" ? comp.size.map((v) => v / 2) : (comp.rot || 0) % 180 ? [16, 26] : [26, 18];
    const g = el(
      "g",
      { transform: `translate(${x} ${y})`, class: "component", "data-component": comp.id },
      body,
      componentLabel(comp),
      el("rect", { x: -hw, y: -hh, width: 2 * hw, height: 2 * hh, class: "comp-hit" })
    );
    g.addEventListener("click", () => onInspect(comp));
    return g;
  }

  function groundSymbol(kind, x, y) {
    const g = el("g", { transform: `translate(${x} ${y})`, class: `ground ${kind}` });
    if (kind === "hot") g.append(path("M0 0V12M-12 12H12L0 30Z"), text(0, 23, "!", "hot-mark"));
    else g.append(path("M0 0V12M-12 12H12M-7 17H7M-3 22H3"));
    if (kind === "earth") g.append(path("M-17 16a17 17 0 1 0 34 0a17 17 0 1 0 -34 0"));
    return g;
  }

  function render(caseData, { onNode, onInspect }) {
    const { size, nodes, components } = caseData.topology;
    const svg = el("svg", {
      viewBox: `0 0 ${size[0]} ${size[1]}`, class: "schematic", role: "group", "aria-label": "电路拓扑与测试点",
    });
    const wires = el("g", { class: "wires" });
    const points = el("g", { class: "points" });
    const pathOf = new Map(nodes.map((n) => [n.id, n.path || [n.at]]));
    const hot = new Set(nodes.filter((n) => n.ground === "hot").map((n) => n.id));
    const wireClass = (id) => `wire${hot.has(id) ? " hot" : ""}`;

    for (const n of nodes) {
      if (n.path) wires.append(path(`M${n.path.map((p) => p.join(" ")).join("L")}`, wireClass(n.id)));
      if (n.ground) wires.append(groundSymbol(n.ground, ...n.at));
    }
    for (const comp of components) {
      for (const [pin, id] of Object.entries(comp.pins)) {
        const from = pinPosition(comp, pin);
        const pts = pathOf.get(id);
        const to = nearestOnPath(from, pts);
        if (from[0] !== to[0] || from[1] !== to[1]) {
          wires.append(path(`M${from.join(" ")}H${to[0]}V${to[1]}`, wireClass(id)));
          const isEnd = [pts[0], pts[pts.length - 1]].some((p) => p[0] === to[0] && p[1] === to[1]);
          if (!isEnd) wires.append(el("circle", { cx: to[0], cy: to[1], r: 3, class: "junction" }));
        }
      }
    }

    const marks = new Map();
    for (const n of nodes) {
      const [x, y] = n.at;
      const label = n.label || n.id;
      const g = el(
        "g",
        { transform: `translate(${x} ${y})`, class: "node", tabindex: 0, role: "button", "aria-label": `测试点 ${label}`, "data-node": n.id },
        el("circle", { r: 17, class: "node-hit" }),
        el("circle", { r: 6.5, class: "node-dot" }),
        text(0, -13, label, "node-label")
      );
      g.addEventListener("click", () => onNode(n.id));
      g.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        onNode(n.id);
      });
      marks.set(n.id, g);
      points.append(g);
    }
    svg.append(wires, ...components.map((c) => drawComponent(c, onInspect)), points);

    return {
      svg,
      setMarks(tip, ref) {
        for (const [id, g] of marks) {
          g.classList.toggle("tip", id === tip);
          g.classList.toggle("ref", id === ref);
        }
      },
    };
  }

  const PALETTE = [[0, 12, 8, 60], [0.25, 88, 12, 130], [0.5, 200, 40, 96], [0.75, 248, 140, 30], [1, 255, 246, 190]];
  function heatColor(x) {
    const k = Math.min(1, Math.max(0, x));
    const i = Math.min(PALETTE.length - 2, PALETTE.findIndex((p, j) => j + 1 < PALETTE.length && k <= PALETTE[j + 1][0]));
    const [a, b] = [PALETTE[i], PALETTE[i + 1]];
    const f = (k - a[0]) / (b[0] - a[0]);
    return [1, 2, 3].map((c) => a[c] + (b[c] - a[c]) * f);
  }

  function drawHeat(canvas, caseData, thermal) {
    const [w, h] = caseData.topology.size;
    const step = 8;
    const small = document.createElement("canvas");
    small.width = Math.ceil(w / step);
    small.height = Math.ceil(h / step);
    const at = new Map(caseData.topology.components.map((c) => [c.id, c]));
    const spots = thermal.spots.map((s) => {
      const comp = at.get(s.component);
      const r = comp.kind === "ic" ? Math.max(...comp.size) / 2.2 : 34;
      return { x: comp.at[0], y: comp.at[1], rise: s.temp - thermal.ambient, r2: 2 * r * r };
    });
    const top = Math.max(20, ...spots.map((s) => s.rise));
    const image = small.getContext("2d").createImageData(small.width, small.height);
    for (let j = 0; j < small.height; j++) {
      for (let i = 0; i < small.width; i++) {
        const x = (i + 0.5) * step;
        const y = (j + 0.5) * step;
        let rise = 0;
        for (const s of spots) rise = Math.max(rise, s.rise * Math.exp(-((x - s.x) ** 2 + (y - s.y) ** 2) / s.r2));
        image.data.set([...heatColor(rise / top), 205], (j * small.width + i) * 4);
      }
    }
    small.getContext("2d").putImageData(image, 0, 0);
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(small, 0, 0, w, h);
  }

  return { render, drawHeat, heatColor, PINS };
})();
