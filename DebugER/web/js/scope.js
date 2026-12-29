// 示波器屏幕绘制。
window.DebugER = window.DebugER || {};

DebugER.Scope = (function () {
  "use strict";

  const DIV_X = 10;
  const DIV_Y = 8;

  function niceStep(value) {
    const base = 10 ** Math.floor(Math.log10(value));
    return [1, 2, 5, 10].map((k) => k * base).find((s) => s >= value * 0.999999);
  }

  function engineering(value, unit, digits = 3) {
    if (!Number.isFinite(value) || Math.abs(value) < 1e-10) return `0 ${unit}`;
    const scales = [[1e6, "M"], [1e3, "k"], [1, ""], [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"]];
    const [scale, prefix] = scales.find(([s]) => Math.abs(value) >= s * 0.9995) || scales[scales.length - 1];
    return `${Number((value / scale).toPrecision(digits))} ${prefix}${unit}`;
  }

  // control: {zoom, center(0..1), coupling: "DC"|"AC"}
  function draw(canvas, view, control) {
    const width = Math.max(280, Math.round(canvas.clientWidth || 440));
    const height = Math.min(420, Math.round(width * 0.66));
    const ratio = window.devicePixelRatio || 1;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    canvas.style.height = `${height}px`;
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);

    const span = view.window / control.zoom;
    const t0 = Math.min(view.window - span, Math.max(0, control.center * view.window - span / 2));
    const trace = DebugER.Waves.capture(view.wave, view.probe, t0, span, width);
    const ac = control.coupling === "AC";
    // 隔直电容去掉的是整段信号的平均值，不随时基放大而变
    const offset = ac ? DebugER.Waves.capture(view.wave, view.probe, 0, view.window, width).stats.avg : 0;
    const { min, max, avg, pp } = trace.stats;
    const stats = { min: min - offset, max: max - offset, avg: avg - offset, pp };
    const lo = Math.min(0, stats.min);
    const hi = Math.max(0, stats.max);
    const perDiv = niceStep(Math.max((hi - lo) / 6, 0.005));
    const middle = Math.round((hi + lo) / 2 / perDiv) * perDiv;
    const y = (v) => height / 2 - ((v - middle) / perDiv) * (height / DIV_Y);

    ctx.fillStyle = "#0b1613";
    ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = "rgba(140, 200, 180, .17)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = 1; i < DIV_X; i++) {
      const x = Math.round((i * width) / DIV_X) + 0.5;
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
    }
    for (let i = 1; i < DIV_Y; i++) {
      const yy = Math.round((i * height) / DIV_Y) + 0.5;
      ctx.moveTo(0, yy);
      ctx.lineTo(width, yy);
    }
    ctx.stroke();

    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = "rgba(255, 216, 74, .45)";
    ctx.beginPath();
    ctx.moveTo(0, y(0));
    ctx.lineTo(width, y(0));
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#ffd84a";
    ctx.font = "11px Consolas, monospace";
    ctx.fillText("0", 4, y(0) - 4);

    ctx.strokeStyle = "#ffd84a";
    ctx.lineWidth = 1.4;
    ctx.lineJoin = "round";
    ctx.beginPath();
    for (let x = 0; x < width; x++) {
      const [first, second] = x % 2 ? [trace.min[x], trace.max[x]] : [trace.max[x], trace.min[x]];
      if (x === 0) ctx.moveTo(x, y(first - offset));
      else ctx.lineTo(x, y(first - offset));
      ctx.lineTo(x, y(second - offset));
    }
    ctx.stroke();
    return { stats, perDiv, timeDiv: span / DIV_X };
  }

  return { draw, engineering };
})();
