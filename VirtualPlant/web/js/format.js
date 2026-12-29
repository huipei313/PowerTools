const PREFIXED = new Set(['V', 'A', 'W', 'F', 'H', 'Hz', 's', 'Ω']);
const PREFIXES = [[1e9, 'G'], [1e6, 'M'], [1e3, 'k'], [1, ''], [1e-3, 'm'], [1e-6, 'µ'], [1e-9, 'n'], [1e-12, 'p']];
const FACTORS = { G: 1e9, M: 1e6, k: 1e3, K: 1e3, m: 1e-3, u: 1e-6, 'µ': 1e-6, 'μ': 1e-6, n: 1e-9, p: 1e-12 };

export function trim(value, digits = 4) {
  if (!Number.isFinite(value)) return '—';
  if (value === 0) return '0';
  return String(Number(value.toPrecision(digits)));
}

export function formatValue(value, unit = '', digits = 4) {
  if (!Number.isFinite(value)) return '—';
  if (!PREFIXED.has(unit)) return trim(value, digits) + (unit ? ' ' + unit : '');
  const magnitude = Math.abs(value);
  if (magnitude < 1e-12) return '0 ' + unit;
  // 舍入后可能进位到 1000，因此按舍入后的数值选择词头。
  const rounded = Number(magnitude.toPrecision(digits));
  const [scale, prefix] = PREFIXES.find(([s]) => rounded >= s) ?? PREFIXES.at(-1);
  return trim(value / scale, digits) + ' ' + prefix + unit;
}

export function editText(value, unit) {
  return PREFIXED.has(unit) ? formatValue(value, unit, 6).replace(/\s|[VAWFHzsΩ]+$/g, '') : trim(value, 6);
}

export function parseValue(text) {
  const m = /^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\d]*?)\s*$/.exec(text);
  if (!m) return NaN;
  // 词头后只能是可带词头的单位或空，否则 “0.1 kg·m²” 会被当成 0.1k。
  const prefix = /^([GMkKmuµμnp])(?:V|A|W|F|H|Hz|s|Ω)?$/.exec(m[2]);
  return Number(m[1]) * (prefix ? FACTORS[prefix[1]] : 1);
}

export function step125(value, direction) {
  const exp = Math.floor(Math.log10(value) + 1e-9);
  const base = Math.round(value / 10 ** exp);
  const list = [1, 2, 5, 10];
  const nearest = list.reduce((a, b) => (Math.abs(b - base) < Math.abs(a - base) ? b : a));
  const i = list.indexOf(nearest) + direction;
  const next = i < 0 ? 0.5 : i > 3 ? 20 : list[i];
  return Number((next * 10 ** exp).toPrecision(3));
}

export function ceil125(value) {
  if (!(value > 0)) return 1;
  const exp = Math.floor(Math.log10(value));
  const base = value / 10 ** exp;
  return Number(((base <= 1.0001 ? 1 : base <= 2 ? 2 : base <= 5 ? 5 : 10) * 10 ** exp).toPrecision(3));
}
