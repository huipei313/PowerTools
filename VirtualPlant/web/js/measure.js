function meanOf(buffer, c, from, to) {
  let sum = 0, n = 0;
  for (let i = from; i < to; i++) {
    const v = buffer.value(c, i);
    if (v === v) { sum += v; n++; }
  }
  return n ? sum / n : NaN;
}

/** 对下标 [from, to) 做测量。阶跃幅度足够大时过冲相对阶跃幅度，否则相对终值。 */
export function measure(buffer, c, from, to) {
  const n = to - from;
  if (n < 2) return null;
  let min = Infinity, max = -Infinity;
  for (let i = from; i < to; i++) {
    const v = buffer.value(c, i);
    if (v < min) min = v;
    if (v > max) max = v;
  }
  if (min > max) return null;
  const start = meanOf(buffer, c, from, from + Math.max(1, Math.floor(n * 0.02)));
  const end = meanOf(buffer, c, to - Math.max(1, Math.floor(n * 0.1)), to);
  const step = end - start;
  const isStep = Math.abs(step) > 0.1 * Math.max(Math.abs(end), Math.abs(start)) && Math.abs(step) > 0.3 * (max - min);
  let over, under;
  if (isStep) {
    over = Math.max(0, step > 0 ? max - end : end - min) / Math.abs(step);
    under = Math.max(0, step > 0 ? start - min : max - start) / Math.abs(step);
  } else if (Math.abs(end) < 1e-6 || Math.abs(end) < 1e-3 * (max - min)) {
    over = NaN;
    under = NaN;
  } else {
    over = (max - end) / Math.abs(end);
    under = (end - min) / Math.abs(end);
  }
  return { mean: meanOf(buffer, c, from, to), min, max, pp: max - min, start, end, isStep, over, under };
}

/**
 * 从新到旧查找触发点，返回插值后的触发时刻；找不到返回 null。
 * 迟滞：越过电平之前信号必须先到达 level ∓ hysteresis，避免噪声误触发。
 */
export function findTrigger(buffer, c, { level, rising, hysteresis }, before, after) {
  const sign = rising ? 1 : -1;
  const start = Math.min(buffer.indexAt(before), buffer.length - 1);
  const stop = Math.max(1, buffer.indexAt(after));
  for (let i = start; i >= stop; i--) {
    const now = sign * (buffer.value(c, i) - level);
    const prev = sign * (buffer.value(c, i - 1) - level);
    if (!(prev < 0 && now >= 0)) continue;
    for (let j = i - 1; j >= 0; j--) {
      const v = sign * (buffer.value(c, j) - level);
      if (v <= -hysteresis) {
        return buffer.t(i - 1) + (buffer.t(i) - buffer.t(i - 1)) * (-prev / (now - prev));
      }
      if (v >= hysteresis || v !== v) break;
    }
  }
  return null;
}
