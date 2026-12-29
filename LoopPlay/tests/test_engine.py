"""引擎测试：在 headless 浏览器中执行真实 JS。运行：python -m unittest discover -s tests -v（亦兼容 pytest）。"""
import contextlib
import io
import re
import sys
import unittest
import wave
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import sync_presets  # noqa: E402
import validate_models  # noqa: E402
from jsrunner import WEB, run_js  # noqa: E402


class Validation(unittest.TestCase):
    def test_python_vs_js_below_0_1_percent(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = validate_models.main([])
        self.assertEqual(code, 0, buf.getvalue())


class Offline(unittest.TestCase):
    def test_no_modules_or_remote_resources(self):
        for f in WEB.rglob("*"):
            if f.suffix not in {".html", ".js", ".css"}:
                continue
            text = f.read_text(encoding="utf-8")
            with self.subTest(f.name):
                self.assertNotRegex(text, r"https?://|//cdn|@import|\bfetch\(|XMLHttpRequest|type=\"module\"|^\s*(import|export)\s")

    def test_index_references_exist(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        refs = re.findall(r'(?:src|href)="([^"]+)"', html)
        for r in refs:
            if not r.startswith("data:"):
                self.assertTrue((WEB / r).is_file(), r)

    def test_presets_in_sync(self):
        self.assertEqual(sync_presets.TARGET.read_text(encoding="utf-8"), sync_presets.render())


class MathKernel(unittest.TestCase):
    def test_roots_eigen_and_expm(self):
        r = run_js("""
const M = LP.math, C = M.C, rnd = LP.challenge.rng(5);
const match = (a, b) => { const l = b.slice(); let w = 0; for (const x of a) { let bi = 0, bd = Infinity; l.forEach((y, i) => { const d = C.abs(C.sub(x, y)); if (d < bd) { bd = d; bi = i; } }); w = Math.max(w, bd / Math.max(C.abs(x), 1e-12)); l.splice(bi, 1); } return w; };
let roots = 0, eig = 0;
for (let k = 0; k < 200; k++) {
  const rs = [], n = 1 + Math.floor(rnd() * 4);
  for (let i = 0; i < n; i++) { const m = Math.pow(10, 1 + 6 * rnd()), th = 0.2 + 1.2 * rnd(); rs.push([-m * Math.cos(th), m * Math.sin(th)], [-m * Math.cos(th), -m * Math.sin(th)]); }
  rs.push([-Math.pow(10, 1 + 5 * rnd()), 0]);
  const p = M.polyFromRoots(rs); roots = Math.max(roots, match(rs, M.polyRoots(p)));
  const near = []; for (let i = 0; i < n; i++) { const a = -(1 + 20 * rnd()), b = 1 + 20 * rnd(); near.push([a, b], [a, -b]); }
  eig = Math.max(eig, match(near, M.eigenvalues(M.tfToSS([1], M.polyFromRoots(near)).A)));
}
const E = M.expm([[0, 300], [-300, 0]]);
return { roots, eig, rot: Math.abs(E[0][0] - Math.cos(300)) + Math.abs(E[0][1] - Math.sin(300)), quad: M.polyRoots([1e-20, 1, 1]).map((z) => z[0]) };
""")
        self.assertLess(r["roots"], 1e-6)
        self.assertLess(r["eig"], 1e-6)
        self.assertLess(r["rot"], 1e-9)
        self.assertAlmostEqual(min(r["quad"], key=abs) / -1e-20, 1, places=9)


class LoopBehaviour(unittest.TestCase):
    def test_zpk_matches_direct_state_space_with_filter(self):
        worst = run_js("""
const M = LP.math, C = M.C; let w = 0;
for (const pr of LP.presets) {
  const cfg = LP.schema.normalize(pr.data); if (cfg.topology.type === 'custom') continue;
  Object.assign(cfg.filter, { enabled: true, stages: '2', damping: true });
  const s = LP.loop.assemble(cfg), p = s.plant, n = p.A.length;
  for (const f of [30, 700, 9e3, 4e4]) {
    const om = 2 * Math.PI * f, A = p.A.map((r, i) => r.map((v, j) => [-v, i === j ? om : 0]).concat([[p.Bd[i], 0]]));
    for (let k = 0; k < n; k++) { let q = k; for (let i = k; i < n; i++) if (C.abs(A[i][k]) > C.abs(A[q][k])) q = i; [A[k], A[q]] = [A[q], A[k]];
      for (let i = 0; i < n; i++) if (i !== k) { const m = C.div(A[i][k], A[k][k]); for (let j = k; j <= n; j++) A[i][j] = C.sub(A[i][j], C.mul(m, A[k][j])); } }
    let y = [p.Dyu, 0]; for (let i = 0; i < n; i++) y = C.add(y, C.mul([p.Cy[i], 0], C.div(A[i][n], A[i][i])));
    const v = LP.loop.evalS(s.G, om), g = C.polar(v[0], v[1]); w = Math.max(w, C.abs(C.sub(g, y)) / C.abs(y));
  }
}
return w;""")
        self.assertLess(worst, 1e-6)

    def test_poles_agree_with_time_domain(self):
        """随机扫增益与延迟：闭环极点的稳定结论必须与时域是否发散一致。"""
        r = run_js("""
const rnd = LP.challenge.rng(11); let n = 0, bad = [], st = 0;
for (const pr of LP.presets) for (let k = 0; k < 24; k++) {
  const c = LP.schema.normalize(pr.data), g = Math.pow(10, -1 + 3 * rnd());
  c.sensor.H = g; c.timeScale = 5;
  if (k % 2 && c.topology.type !== 'custom') c.digital = { enabled: true, fs: c.topology.params.fsw, delay: 3 * rnd() };
  const a = LP.loop.analyze(c), y = a.step.y.map((v) => (a.step.kind === 'load' ? v : v - 1)), N = y.length;
  const top = (i, j) => Math.max(...y.slice(i, j).map(Math.abs)), e = top(0, N >> 2), l = top(N - (N >> 2), N);
  n++; if (a.stable) st++;
  const grow = !(l < e * 1.02);
  if (grow === a.stable) bad.push([pr.id, g, c.digital, a.stable, e, l]);
}
return { n, st, bad };""")
        self.assertGreater(r["st"], 40)
        self.assertGreater(r["n"] - r["st"], 40)
        self.assertLessEqual(len(r["bad"]), r["n"] * 0.02, r["bad"])

    def test_digital_converges_to_analog(self):
        r = run_js("""
const c = LP.schema.normalize(LP.presets[0].data), a = LP.loop.analyze(c);
c.digital = { enabled: true, fs: 5e7, delay: 0 }; const d = LP.loop.analyze(c);
c.digital = { enabled: true, fs: 5e5, delay: 0 }; const d0 = LP.loop.analyze(c);
c.digital.delay = 1; const d1 = LP.loop.analyze(c);
return { pa: a.margins.pm, pd: d.margins.pm, ka: a.step.peak, kd: d.step.peak, lag: d0.margins.pm - d1.margins.pm, want: 360 * d1.margins.fc / 5e5 };""")
        self.assertAlmostEqual(r["pa"], r["pd"], delta=0.2)
        self.assertAlmostEqual(r["ka"] / r["kd"], 1, delta=0.01)
        self.assertAlmostEqual(r["lag"], r["want"], places=6)

    def test_fsbb_modes_filter_damping_llc_regions(self):
        r = run_js("""
const by = (id) => LP.schema.normalize(LP.presets.find((p) => p.id === id).data), A = LP.loop.analyze, o = {};
const f = by('03_fsbb_auto'); o.modes = [24, 12, 8].map((v) => { f.topology.params.Vin = v; const a = A(f); return [a.op.mode, a.rhpz.length]; });
const b = by('07_buck_input_filter'), x = A(b); b.filter.damping = true; const y = A(b);
o.filter = [x.stable, x.filter.level, y.stable, y.filter.level];
const l = by('05_llc_fha'), z = A(l); o.llc = [z.op.inductive, z.op.zvs, z.op.Vo];
l.topology.params.fsMode = 'manual'; l.topology.params.fsw = 4e4; const q = A(l); o.cap = [q.op.inductive, q.stable, q.op.dVdf > 0];
o.boundary = [0.5, 0.7, 0.9].map((fn) => LP.topologies.llc.zin(fn, LP.topologies.llc.boundaryQ(fn, 5), 5)[1]);
const g = by('04_flyback_opto'), p0 = A(g).margins; g.topology.params.opto = false; o.opto = A(g).margins.pm - p0.pm;
return o;""")
        self.assertEqual(r["modes"], [["buck", 0], ["buckboost", 1], ["boost", 1]])
        self.assertEqual(r["filter"][:2], [False, "alarm"])
        self.assertTrue(r["filter"][2])
        self.assertNotEqual(r["filter"][3], "alarm")
        self.assertTrue(r["llc"][0] and r["llc"][1])
        self.assertAlmostEqual(r["llc"][2], 24, places=6)
        self.assertEqual(r["cap"], [False, False, True])
        for v in r["boundary"]:
            self.assertAlmostEqual(v, 0, places=9)
        self.assertGreater(r["opto"], 10)

    def test_custom_input_forms_agree_and_reject(self):
        r = run_js("""
const mk = (p, dig) => LP.schema.normalize({ schema: 'loopplay/1', topology: { type: 'custom', params: p }, compensator: { type: 'pi', params: { Kp: 0.5, Ki: 300 } }, digital: dig });
const a = LP.loop.analyze(mk({ input: 'poly', num: '1e10', den: '1, 2e4, 1.01e10' }));
const b = LP.loop.analyze(mk({ input: 'zpk', zeros: '', poles: '-1e4±1e5j', gain: '1e10' }));
const z = LP.loop.analyze(mk({ domain: 'z', input: 'poly', num: '0.1', den: '1 -0.9', fs: 1e4 }, { enabled: true, delay: 2 }));
const fail = [{ input: 'poly', num: '1 0 0', den: '1 1' }, { input: 'zpk', poles: '-1+2j', gain: '1' }, { input: 'poly', num: 'abc', den: '1' }, { input: 'zpk', poles: '-1', gain: 'x' }].map((p) => { try { LP.loop.analyze(mk(p)); return 'no error'; } catch (e) { return e.message; } });
return { d: Math.abs(a.margins.fc / b.margins.fc - 1), z: [z.stable, z.step.y[0], z.step.y[2], z.step.y[3], z.step.y[z.step.y.length - 1]], fail, roots: LP.loop.parseRoots('0.5+0.2j, 0.5-0.2j; -3 2e-1±j') };""")
        self.assertLess(r["d"], 1e-9)
        stable, *y = r["z"]
        self.assertTrue(stable)
        self.assertEqual(y[:2], [0, 0])
        self.assertGreater(y[2], 0)
        self.assertAlmostEqual(y[3], 1, delta=0.02)
        self.assertNotIn("no error", r["fail"])
        self.assertEqual(r["roots"], [[0.5, 0.2], [0.5, -0.2], [-3, 0], [0.2, 1], [0.2, -1]])

    def test_presets_normalize_roundtrip_and_reject_bad(self):
        r = run_js("""
const N = LP.schema.normalize, good = LP.presets.map((p) => { const a = N(p.data), b = N(JSON.parse(JSON.stringify(a))), s = LP.loop.analyze(a); return [p.id, JSON.stringify(a) === JSON.stringify(b), s.stable, s.margins.pm]; });
const base = LP.presets[0].data, mut = (f) => { const c = JSON.parse(JSON.stringify(base)); f(c); try { N(c); return false; } catch (e) { return true; } };
return { good, bad: [mut((c) => { c.schema = 'x'; }), mut((c) => { c.topology.type = '__proto__'; }), mut((c) => { c.topology.params.L = 'abc'; }), mut((c) => { c.topology.params.L = -1; }), mut((c) => { c.compensator.form = 'zz'; }), mut((c) => { c.filter = []; })] };""")
        for pid, same, stable, pm in r["good"]:
            with self.subTest(pid):
                self.assertTrue(same)
                self.assertEqual(stable, pid != "07_buck_input_filter")
                if stable:
                    self.assertGreater(pm, 40)
        self.assertTrue(all(r["bad"]), r["bad"])

    def test_fuzz_full_slider_range(self):
        """全量程随机参数：只允许明确的工况提示，不得出现 NaN、求解器失败或超过一帧的计算。"""
        r = run_js("""
const S = LP.schema, rnd = LP.challenge.rng(20261), out = { ok: 0, errors: {}, bad: [], ms: [] };
const pick = (l) => l[Math.floor(rnd() * l.length)];
const draw = (fs) => { const p = {}; for (const f of fs) { if (f.kind === 'num') p[f.key] = f.scale === 'log' ? f.min * Math.pow(f.max / f.min, rnd()) : f.min + (f.max - f.min) * rnd(); else if (f.kind === 'bool') p[f.key] = rnd() < 0.5; else if (f.kind === 'select') p[f.key] = pick(f.options)[0]; } return p; };
const types = Object.keys(S.topologies);
for (let k = 0; k < 3000; k++) {
  const type = types[k % types.length], ct = pick(Object.keys(S.compensators)), form = pick(Object.keys(S.compensators[ct].forms));
  const raw = { schema: 'loopplay/1', topology: { type, params: draw(S.topologies[type].fields) }, compensator: { type: ct, form, params: draw(S.compensators[ct].forms[form]) }, digital: draw(S.digital), filter: draw(S.filter), sensor: draw(S.sensor), load: draw(S.load), analogDelay: 5e-6 * rnd() };
  const t0 = performance.now();
  try {
    const a = LP.loop.analyze(S.normalize(raw)); out.ok++; out.ms.push(performance.now() - t0);
    if ([...a.magDb, ...a.phase, ...a.clDb].some(Number.isNaN) || (a.stable && !a.step.y.every(isFinite)) || (a.filter && !isFinite(a.filter.ratio))) out.bad.push(raw);
  } catch (e) { out.errors[e.message] = (out.errors[e.message] || 0) + 1; }
}
out.ms.sort((a, b) => a - b); out.p99 = out.ms[Math.floor(out.ms.length * 0.99)]; delete out.ms; return out;""")
        allowed = ("输入电压不足", "该升压拓扑需要", "寄生电阻过大", "LLC 增益不足或过高")
        self.assertEqual([m for m in r["errors"] if not m.startswith(allowed)], [])
        self.assertEqual(r["bad"], [])
        self.assertGreater(r["ok"], 1500)
        self.assertLess(r["p99"], 16.7)

    def test_nonphysical_duty_rejected(self):
        """ESR 压降超过输入电压时不得返回 D ≥ 1、负电流或无穷电流。"""
        r = run_js("""
const S = LP.schema, rnd = LP.challenge.rng(3), out = { n: 0, bad: 0 };
const b = Object.assign(S.defaults(S.topologies.boost.fields), { Vin: 5, Vout: 12, Iout: 10, rC: 1, rL: 0 });
const msg = (t, p) => { try { LP.topologies.build(t, p); return ''; } catch (e) { return e.message; } };
out.msgs = [msg('boost', b), msg('fsbb', Object.assign({ mode: 'boost' }, b)), msg('boost', Object.assign({}, b, { rL: 1e-4 }))];
for (const type of ['boost', 'fsbb', 'flyback']) for (let k = 0; k < 8000; k++) {
  const p = S.defaults(S.topologies[type].fields);
  for (const f of S.topologies[type].fields) if (f.kind === 'num') p[f.key] = f.scale === 'log' ? f.min * Math.pow(f.max / f.min, rnd()) : f.min + (f.max - f.min) * rnd();
  try { const o = LP.topologies.build(type, p).op; out.n++; if (!(o.D > 0 && o.D < 1 && o.IL > 0 && isFinite(o.IL))) out.bad++; } catch (e) { /* 明确拒绝即可 */ }
}
return out;""")
        self.assertTrue(all("寄生电阻过大" in m for m in r["msgs"]), r["msgs"])
        self.assertGreater(r["n"], 5000)
        self.assertEqual(r["bad"], 0)

    def test_gain_margins_match_actual_stability_flip(self):
        """把环路增益推到 GM 两侧 0.05 dB，闭环极点的稳定性必须恰好翻转。"""
        r = run_js("""
const rnd = LP.challenge.rng(77), o = { up: 0, low: 0, bad: [], signs: 0 }, clone = (c) => JSON.parse(JSON.stringify(c));
for (let k = 0; k < 4000; k++) {
  const id = [0, 1, 2, 3, 6, 8][k % 6], c = LP.schema.normalize(LP.presets[id].data); c.filter.damping = true;
  c.sensor.H = Math.pow(10, -1.5 + 3 * rnd()); for (const q of Object.keys(c.compensator.params)) c.compensator.params[q] *= Math.pow(10, rnd() - 0.5);
  const a = LP.loop.analyze(c), m = a.margins, st = (db) => { const d = clone(c); d.sensor.H *= Math.pow(10, db / 20); return LP.loop.analyze(d).stable; };
  if (!a.stable) { if (m.gmLow !== Infinity) o.signs++; continue; }
  if (m.gm < 0 || m.gmLow < 0) o.signs++;
  if (m.gm > 0.1 && m.gm < 60) { o.up++; if (!st(m.gm - 0.05) || st(m.gm + 0.05)) o.bad.push(['up', id, m.gm, m.fGm]); }
  if (m.gmLow > 0.1 && isFinite(m.gmLow)) { o.low++; if (!st(0.05 - m.gmLow) || st(-0.05 - m.gmLow)) o.bad.push(['low', id, m.gmLow]); }
}
return o;""")
        self.assertGreater(r["up"], 300)
        self.assertGreater(r["low"], 5)
        self.assertEqual(r["signs"], 0)
        self.assertEqual(r["bad"], [])

    def test_sampled_loop_margins_match_real_flip(self):
        """数字环（各种采样率、延迟、滤波器、补偿器）的 GM 须与闭环极点翻转点相差不超过 0.02 dB，且不得漏报。"""
        r = run_js("""
const rnd = LP.challenge.rng(42), S = LP.schema, o = { up: 0, edge: 0, bad: [] }, clone = (c) => JSON.parse(JSON.stringify(c)), pick = (l) => l[Math.floor(rnd() * l.length)];
for (let k = 0; k < 2700; k++) {
  const c = S.normalize(LP.presets[k % 9].data), ct = pick(['none', 'pi', 'type2', 'type3']);
  if (k % 9 < 8) c.digital = { enabled: true, fs: (c.topology.params.fsw || 1e5) * Math.pow(10, -1 + 2 * rnd()), delay: pick([0, 1, 2, 3 * rnd()]) };
  if (k % 3 === 0 && k % 9 < 7) Object.assign(c.filter, { enabled: true, stages: '2', damping: rnd() < 0.7 });
  if (ct !== c.compensator.type) { const f = S.compensators[ct].forms, id = Object.keys(f)[0]; c.compensator = { type: ct, form: id, params: S.defaults(f[id]) }; }
  for (const q of Object.keys(c.compensator.params)) c.compensator.params[q] *= Math.pow(10, 1.4 * (rnd() - 0.5));
  c.sensor.H = Math.pow(10, -2 + 3 * rnd());
  const a = LP.loop.analyze(c), m = a.margins; if (!a.stable) continue;
  const st = (db) => { const d = clone(c); d.sensor.H *= Math.pow(10, db / 20); return LP.loop.analyze(d, { points: 20 }).stable; };
  if (m.gm > 60) { if ([3, 10, 25, 50].some((g) => !st(g))) o.bad.push(['漏报', k, ct]); continue; }
  o.up++; if (m.fGm === a.sys.fs / 2) o.edge++;
  if (m.gm > 0.05 && (!st(m.gm - 0.02) || st(m.gm + 0.02))) o.bad.push([k, ct, m.gm]);
}
return o;""")
        self.assertGreater(r["up"], 1000)
        self.assertGreater(r["edge"], 5)
        self.assertEqual(r["bad"], [])

    def test_margins_at_band_edges(self):
        """失稳点恰在直流、fs/2 或无穷远频率时，GM 不得显示为 ∞。"""
        r = run_js("""
const mk = (p, dig) => LP.loop.analyze(LP.schema.normalize({ schema: 'loopplay/1', topology: { type: 'custom', params: Object.assign({ input: 'zpk', zeros: '' }, p) }, compensator: { type: 'none', params: { K: 1 } }, digital: dig })).margins;
const e = Math.exp(-0.1), z = mk({ domain: 'z', poles: '0.9', gain: '0.1', fs: 1e4 }), d = mk({ poles: '-1000', gain: '1000' }, { enabled: true, fs: 1e4, delay: 0 });
const dc = mk({ zeros: '1', poles: '-1, -2', gain: '1' }), low = mk({ poles: '1', gain: '3' }), inf = mk({ zeros: '3', poles: '-4', gain: '-0.5' });
return { gm: [z.gm, d.gm, dc.gm, low.gmLow, inf.gm], want: [19, (1 + e) / (1 - e), 2, 3, 2].map((v) => 20 * Math.log10(v)), f: [z.fGm, d.fGm, dc.fGm, inf.fGm === Infinity] };""")
        for got, want in zip(r["gm"], r["want"]):
            self.assertAlmostEqual(got, want, places=9)
        self.assertEqual(r["f"], [5000, 5000, 0, True])

    def test_phase_margin_is_distance_to_minus_180(self):
        """稳定环路的 PM 恒为正，且等于各穿越点 |1+L| 对应的最小夹角（多次穿越、相位低于 −360° 时亦然）。"""
        r = run_js("""
const rnd = LP.challenge.rng(9), o = { n: 0, multi: 0, worst: 0, neg: 0 }, C = LP.math.C;
for (let k = 0; k < 3000; k++) {
  const c = LP.schema.normalize(LP.presets[k % 2 ? 6 : k % 9].data); c.sensor.H = Math.pow(10, -2 + 3 * rnd());
  if (k % 4 === 0) c.digital = { enabled: true, fs: 3e5, delay: 2 * rnd() };
  for (const q of Object.keys(c.compensator.params)) c.compensator.params[q] *= Math.pow(10, 1.4 * (rnd() - 0.5));
  const a = LP.loop.analyze(c), m = a.margins; if (!a.stable || m.pm === null) continue;
  o.n++; if (m.crossings.length > 1) o.multi++; if (!(m.pm > 0)) o.neg++;
  const want = Math.min(...m.crossings.map((x) => { const v = LP.loop.evalLoop(a.sys, x.f); return 2 * Math.asin(Math.min(1, C.abs(C.add([1, 0], C.polar(v[0], v[1]))) / 2)) * 180 / Math.PI; }));
  o.worst = Math.max(o.worst, Math.abs(want - m.pm));
}
return o;""")
        self.assertGreater(r["multi"], 50)
        self.assertEqual(r["neg"], 0)
        self.assertLess(r["worst"], 1e-4)

    def test_digital_defaults_and_ignored_settings_are_reported(self):
        r = run_js("""
const S = LP.schema, N = S.normalize, warn = (i, d) => { const c = N(LP.presets[i].data); Object.assign(c.digital, d); return LP.loop.analyze(c).warnings.join(); };
const shown = (list, key, p, c) => list.find((f) => f.key === key).when(p, c), z = N(LP.presets[8].data), b = N(LP.presets[5].data), a = N(LP.presets[0].data);
return { fs: [N(LP.presets[1].data).digital.fs, N(LP.presets[5].data).digital.fs, N(LP.presets[7].data).digital.fs],
  delay: [warn(8, { delay: 1.4 }), warn(8, { delay: 2 })], fast: [warn(5, { fs: 2e6 }), warn(5, { fs: 1e6 })],
  shown: [shown(S.digital, 'fs', z.digital, z), shown(S.digital, 'fs', b.digital, b), shown(S.top, 'analogDelay', b, b), shown(S.top, 'analogDelay', z, z), shown(S.top, 'analogDelay', a, a)] };""")
        self.assertEqual(r["fs"], [300000, 500000, 500000])
        self.assertIn("已按 1 拍计算", r["delay"][0])
        self.assertNotIn("拍计算", r["delay"][1])
        self.assertIn("结果偏乐观", r["fast"][0])
        self.assertNotIn("结果偏乐观", r["fast"][1])
        self.assertEqual(r["shown"], [False, True, False, False, True])

    def test_dc_cancellation_and_truncation_are_reported(self):
        r = run_js("""
const run = (p, comp) => { const a = LP.loop.analyze(LP.schema.normalize({ schema: 'loopplay/1', topology: { type: 'custom', params: Object.assign({ input: 'zpk' }, p) }, compensator: comp || { type: 'none', params: { K: 1 } } })); return [a.stable, 1 + a.step.final, a.step.y[a.step.y.length - 1], a.warnings.join()]; };
const pi = { type: 'pi', params: { Kp: 1, Ki: 5 } }, c = LP.schema.normalize(LP.presets[5].data); c.digital.fs = 1e6; c.compensator.params.fi = 5; c.timeScale = 5;
return { cancel: [run({ zeros: '0', poles: '0, -1', gain: '1' }), run({ domain: 'z', zeros: '1', poles: '1, 0.5', gain: '0.1', fs: 1e4 }), run({ zeros: '0', poles: '-1, -2', gain: '1' }, pi)], integ: run({ zeros: '', poles: '0, -3', gain: '2' }), cut: LP.loop.analyze(c).warnings.join() };""")
        for stable, final, last, warn in r["cancel"]:
            self.assertFalse(stable)
            self.assertAlmostEqual(final, last, places=6)
            self.assertIn("直流处相消", warn)
        self.assertEqual(r["integ"][1], 1)
        self.assertNotIn("相消", r["integ"][3])
        self.assertIn("时间窗已截短", r["cut"])

    def test_llc_output_resistance_at_current_source_point(self):
        """手动频率恰为 fr/√(1+Ln) 时输出近似恒流源，差分噪声不得让等效输出电阻归零。"""
        r = run_js("""
const S = LP.schema, base = S.defaults(S.topologies.llc.fields), rnd = LP.challenge.rng(8); let worst = 0;
for (let k = 0; k < 2000; k++) {
  const p = Object.assign({}, base, { fsMode: 'manual', Lr: 6e-5 * (0.5 + rnd()), Lm: 3e-4 * (0.5 + rnd()), Cr: 4.2e-8 * (0.5 + rnd()), Iout: 1 + 20 * rnd() });
  p.fsw = 1 / (2 * Math.PI * Math.sqrt(p.Lr * p.Cr)) / Math.sqrt(1 + p.Lm / p.Lr); const at = (f) => LP.topologies.build('llc', Object.assign({}, p, { fsw: p.fsw * f })).A[0][0];
  worst = Math.max(worst, Math.abs(at(1) / at(1.001) - 1));
}
return worst;""")
        self.assertLess(r, 0.05)

    def test_readme_demo_figures(self):
        """README 演示脚本中的数字必须与引擎当前结果一致。"""
        r = run_js("""
const g = (i, f) => { const c = LP.schema.normalize(LP.presets[i].data); if (f) f(c); const a = LP.loop.analyze(c), m = a.margins; return [a.stable, (m.fc / 1e3).toFixed(1), m.pm.toFixed(1), isFinite(m.gm) ? m.gm.toFixed(1) : '∞', a.filter ? a.filter.ratio.toFixed(2) : '']; };
const dig = (delay) => (c) => Object.assign(c.digital, { enabled: true, delay });
return [g(0), g(0, dig(1)), g(0, dig(2)), g(1), g(1, (c) => { c.compensator.params.fi = 300; }), g(6), g(6, (c) => { c.filter.damping = true; })];""")
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        analog, dig1, dig2, boost, boost_hot, undamped, damped = r
        self.assertIn(f"PM {analog[2]}° → {dig1[2]}°，GM {analog[3]} → {dig1[3]} dB", text)
        self.assertIn(f"PM 降到 {dig2[2]}°、GM {dig2[3]} dB", text)
        self.assertIn(f"fc {boost[1]} kHz、PM {boost[2]}°、GM {boost[3]} dB", text)
        self.assertEqual((boost[0], boost_hot[0], undamped[0], damped[0]), (True, False, False, True))
        self.assertIn(f"阻抗比 {undamped[4]} → {damped[4]}", text)

    def test_steady_state_and_settling(self):
        """稳态值须等于长时间仿真的终值；窗口截断的慢响应不得谎报已恢复。"""
        r = run_js("""
const rnd = LP.challenge.rng(5), o = { n: 0, worst: 0 };
for (let k = 0; k < 900; k++) {
  const c = LP.schema.normalize(LP.presets[k % 9].data); c.filter.damping = true; c.sensor.H = Math.pow(10, 1.5 * rnd() - 1);
  if (k % 3 === 0) c.compensator = { type: 'none', form: 'gain', params: { K: 0.3 * rnd() } };
  if (k % 4 === 0 && c.topology.type !== 'custom') c.digital = { enabled: true, fs: c.topology.params.fsw, delay: 2 * rnd() };
  c.timeScale = 400;
  const s = LP.loop.analyze(c); if (!s.stable) continue;
  const y = s.step.y, N = y.length, off = s.step.kind === 'load' ? 0 : 1, pk = Math.abs(s.step.peak);
  if (Math.abs(y[N - 1] - y[(N * 3) >> 2]) > 1e-9 * pk) continue;
  o.n++; o.worst = Math.max(o.worst, Math.abs(y[N - 1] - off - s.step.final) / pk);
}
const c = LP.schema.normalize(LP.presets[7].data); c.compensator.params = { Kp: 20, Ki: 30 };
const a = LP.loop.analyze(c); o.slow = [a.stable, a.step.y[a.step.y.length - 1], a.step.final];
const b = LP.schema.normalize(LP.presets[0].data); b.compensator.params.fz1 = 60; b.compensator.params.fi = 60; b.timeScale = 0.2;
o.truncated = LP.loop.analyze(b).step.settle; return o;""")
        self.assertGreater(r["n"], 400)
        self.assertLess(r["worst"], 1e-5)
        stable, last, final = r["slow"]
        self.assertTrue(stable)
        self.assertLess(last, 0.99)
        self.assertEqual(final, 0)
        self.assertIsNone(r["truncated"])

    def test_oversized_inputs_rejected_quickly(self):
        r = run_js("""
const den = Array.from({ length: 900 }, (_, i) => 1 + i % 3).join(' ');
const custom = (p) => ({ schema: 'loopplay/1', topology: { type: 'custom', params: p }, compensator: { type: 'none' } });
const digital = (delay) => Object.assign({}, LP.presets[5].data, { digital: { enabled: true, fs: 5e5, delay } });
return [custom({ input: 'poly', num: '1', den }), custom({ input: 'zpk', poles: '-1 '.repeat(300), gain: '1' }), digital(1e6), digital(20)].map((raw) => {
  const t = performance.now(); let msg = ''; try { LP.loop.analyze(LP.schema.normalize(raw)); } catch (e) { msg = e.message; } return [msg, performance.now() - t]; });""")
        self.assertIn("阶次上限", r[0][0])
        self.assertIn("阶次上限", r[1][0])
        self.assertIn("digital.delay", r[2][0])
        self.assertEqual(r[3][0], "")
        for _, ms in r:
            self.assertLess(ms, 100)

    def test_component_conversion_roundtrip(self):
        self.assertLess(run_js("""
const p = { fi: 1200, fz1: 4e3, fz2: 6e3, fp1: 2.5e5, fp2: 2e5 }, c = LP.compensator, q = c.rcToPz('type3', c.pzToRc('type3', p, 1e4));
return Math.max(...Object.keys(p).map((k) => Math.abs(q[k] / p[k] - 1)));"""), 1e-12)


class Challenge(unittest.TestCase):
    def test_levels_are_random_reachable_and_do_not_leak(self):
        r = run_js("""
const out = {};
for (const lv of LP.levels) {
  const o = out[lv.id] = { types: {}, unsolved: [], startsSolved: 0, keys: null, same: true, targets: {} };
  for (let seed = 1; seed <= 25; seed++) {
    const g = LP.challenge.generate(lv, seed);
    if (seed < 4) o.same = o.same && JSON.stringify(g) === JSON.stringify(LP.challenge.generate(lv, seed));
    o.types[g.config.topology.type] = 1; o.keys = [Object.keys(g), Object.keys(g.goals)]; o.targets[g.goals.fcMin] = 1;
    if (LP.challenge.judge(LP.loop.analyze(g.config), g.goals).pass) o.startsSolved++;
    // 仅测试用的随机搜索：在控件量程内证明确有解
    const rnd = LP.challenge.rng(seed + 999), c = LP.schema.normalize(g.config), type = c.compensator.type, forms = LP.schema.compensators[type].forms;
    const fcT = Math.sqrt(g.goals.fcMin * g.goals.fcMax), lg = (a, b) => a * Math.pow(b / a, rnd()); let ok = false;
    for (let k = 0; k < 4000 && !ok; k++) {
      const p = { fi: 1, fz1: lg(fcT / 60, fcT), fz2: lg(fcT / 40, fcT * 1.5), fp1: lg(fcT * 2, fcT * 40), fp2: lg(fcT * 2, fcT * 40) };
      c.compensator = { type, form: 'pz', params: p };
      p.fi = Math.exp(-LP.loop.evalLoop(LP.loop.assemble(c), lg(g.goals.fcMin, g.goals.fcMax))[0]);
      if (!LP.challenge.judge(LP.loop.analyze(c, { points: 120 }), g.goals).pass) continue;
      const v = lv.form === 'rc' ? LP.compensator.pzToRc(type, p, lv.R1) : p;
      ok = forms[lv.form].every((f) => v[f.key] >= f.min && v[f.key] <= f.max);
    }
    if (!ok) o.unsolved.push(seed);
  }
}
return out;""", timeout=600)
        for lid, o in r.items():
            with self.subTest(lid):
                self.assertEqual(o["unsolved"], [])
                self.assertEqual(o["startsSolved"], 0)
                self.assertTrue(o["same"])
                self.assertGreater(len(o["targets"]), 10)
                self.assertEqual(set(o["keys"][0]), {"seed", "levelId", "title", "config", "goals"})

    def test_restore_stats_ignores_prototype_key(self):
        r = run_js("""
const s = LP.challenge.restoreStats(JSON.parse('{"levels":{"__proto__":{"played":99},"easy":{"played":2}}}'));
return [Object.getPrototypeOf(s.levels) === Object.prototype, s.levels.played === undefined, s.levels.easy.played];""")
        self.assertEqual(r, [True, True, 2])

    def test_judge_score_and_stats(self):
        r = run_js("""
const Ch = LP.challenge, a = LP.loop.analyze(LP.schema.normalize(LP.presets[0].data)), lv = LP.levels[0];
const ok = { fcMin: 2e4, fcMax: 3e4, pmMin: 50, gmMin: 6 }, no = Object.assign({}, ok, { pmMin: 80 });
let s = Ch.emptyStats(); for (const e of [{ type: 'start' }, { type: 'submit' }, { type: 'win', score: 110, seconds: 30 }, { type: 'start' }, { type: 'giveup' }]) s = Ch.record(s, Object.assign({ level: 'easy' }, e));
return { ok: Ch.judge(a, ok).pass, no: Ch.judge(a, no).items.filter((i) => !i.ok).map((i) => i.id), s1: Ch.score(lv, 1, a, ok), s3: Ch.score(lv, 3, a, ok), s99: Ch.score(lv, 99, a, ok), s };""")
        self.assertTrue(r["ok"])
        self.assertEqual(r["no"], ["pm"])
        self.assertEqual([r["s1"], r["s3"], r["s99"]], [110, 88, 44])
        self.assertEqual((r["s"]["played"], r["s"]["wins"], r["s"]["streak"], r["s"]["bestStreak"], r["s"]["total"]), (2, 1, 0, 1, 110))


class Audio(unittest.TestCase):
    def test_out_of_domain_rejected_and_edges_finite(self):
        r = run_js("""
const A = LP.audio, b = { sr: 48000, seconds: 0.1 }, I = { f0: 220, M: 0.3, load: 1.6 }, B = { fBurst: 1200, duty: 0.3, fRes: 4200, Q: 10, mix: 0.7 }, P = { fsw: 880, D: 0.42, mc: 0 };
const run = (fn, base, o) => { try { return A[fn](Object.assign({}, b, base, o)).samples.every(isFinite) ? 'ok' : 'NaN'; } catch (e) { return e.message.includes('超出范围') ? 'rejected' : e.message; } };
const bad = [], good = [];
for (const M of [0, 1, 1.5, NaN]) bad.push(run('inductorTone', I, { M }));
for (const o of [{ load: 0 }, { f0: 0 }, { f0: 1e9 }]) bad.push(run('inductorTone', I, o));
for (const o of [{ duty: 0 }, { duty: 1 }, { fRes: 0 }, { Q: 0 }, { fBurst: 1e9 }]) bad.push(run('burstTone', B, o));
for (const o of [{ D: 0 }, { D: 1 }, { D: 1.2 }, { mc: -1 }, { mc: NaN }, { fsw: 1e9 }]) bad.push(run('pcmTone', P, o));
const W = Object.assign({}, B, { sweep: true, fStart: 200, fStop: 5000 });
for (const o of [{ fStart: 0 }, { fStop: 0 }, { fStop: -5 }, { fStop: 1e6 }, { seconds: 0 }, { seconds: NaN }, { sr: 0 }]) bad.push(run('burstTone', W, o));
for (const [f, x] of [['inductorTone', I], ['pcmTone', P]]) for (const seconds of [0, -1, NaN, 1e9]) bad.push(run(f, x, { seconds }));
good.push(run('burstTone', W, { fStart: 1 }), A.pcm.bifurcation(0.5, 0.2, 0.8, 1, 8).flat().every(isFinite) ? 'ok' : 'NaN');
for (const M of [0.05, 0.95]) for (const load of [0.02, 1 - 1e-16, 1, 3]) good.push(run('inductorTone', I, { M, load }));
for (const duty of [0.05, 0.9]) for (const fBurst of [200, 18000]) good.push(run('burstTone', B, { duty, fBurst, fRes: fBurst, Q: 40, mix: 1 }));
for (const D of [0.1, 0.9]) for (const mc of [0, 1.2]) good.push(run('pcmTone', P, { D, mc }));
return { bad, good, harmonics: A.burstTone(Object.assign({}, b, B, { fBurst: 1, seconds: 1 })).coef.length };""")
        self.assertEqual(set(r["bad"]), {"rejected"}, r["bad"])
        self.assertEqual(set(r["good"]), {"ok"}, r["good"])
        self.assertLessEqual(r["harmonics"], 200)

    def test_inductor_tones_match_theory(self):
        r = run_js("""
const A = LP.audio, sr = 48000, o = {};
for (const [k, load] of [['ccm', 1.6], ['dcm', 0.25]]) {
  const t = A.inductorTone({ f0: 220, M: 0.3, load, sr, seconds: 1 }), h = [1, 2, 3, 4].map((n) => A.toneAmp(t.samples, n * t.f0, sr));
  const c = t.coef.slice(0, 4).map((v) => Math.hypot(...v)), s = t.shape;
  // 梯形积分直接求傅里叶系数，核对解析式
  const N = 20000, y = (x) => { const p = s.pts.concat([[1, s.pts[0][1]]]); let i = 0; while (x > p[i + 1][0]) i++; return p[i][1] + (p[i + 1][1] - p[i][1]) * (x - p[i][0]) / (p[i + 1][0] - p[i][0]); };
  const num = [1, 2, 3, 4].map((n) => { let a = 0, b = 0; for (let i = 0; i < N; i++) { const v = y(i / N); a += v * Math.cos(2 * Math.PI * n * i / N); b += v * Math.sin(2 * Math.PI * n * i / N); } return Math.hypot(a, b) / N; });
  o[k] = { mode: s.mode, ratio: h.map((v, i) => v / h[0] / (c[i] / c[0])), num: num.map((v, i) => v / c[i]), peak: Math.max(...t.samples.map(Math.abs)), r2: h[1] / h[0], sum: s.d1 + s.d2, seam: Math.abs(t.samples[0] - t.samples[t.samples.length - 1]) };
}
return o;""")
        self.assertEqual((r["ccm"]["mode"], r["dcm"]["mode"]), ("CCM", "DCM"))
        for m in r.values():
            for v in m["ratio"] + m["num"]:
                self.assertAlmostEqual(v, 1, delta=1e-3)
            self.assertAlmostEqual(m["peak"], 0.8, places=4)
            self.assertLess(m["seam"], 0.05)
        self.assertAlmostEqual(r["dcm"]["sum"], 0.5, places=9)
        self.assertGreater(r["dcm"]["r2"], r["ccm"]["r2"])

    def test_burst_covers_200_to_18k(self):
        r = run_js("""
const A = LP.audio, sr = 48000, base = { duty: 0.3, fRes: 4200, Q: 10, mix: 0.7, sr };
const peak = (y) => { const s = A.spectrum(y, sr, 4096); let b = 0; s.db.forEach((v, i) => { if (v > s.db[b]) b = i; }); return s.f[b]; };
const fixed = [200, 1000, 18000].map((f) => { const t = A.burstTone(Object.assign({ fBurst: f, seconds: 1 }, base)); return [t.f0, A.toneAmp(t.samples, t.f0, sr) > 1e-3]; });
const near = A.burstTone(Object.assign({ fBurst: 1050, seconds: 1 }, base));
const sw = A.burstTone(Object.assign({}, base, { mix: 0, sweep: true, seconds: 8, fStart: 200, fStop: 18000 })).samples;
return { fixed, near: peak(near.samples), a: peak(sw.slice(2000, 6096)), b: peak(sw.slice(sw.length - 6096, sw.length - 2000)), finite: sw.every(isFinite) };""")
        self.assertEqual([f for f, _ in r["fixed"]], [200, 1000, 18000])
        self.assertTrue(all(a for _, a in r["fixed"]) and r["finite"])
        self.assertAlmostEqual(r["near"], 4200, delta=60)
        self.assertLess(r["a"], 300)
        self.assertGreater(r["b"], 15000)

    def test_subharmonic_bifurcation_and_slope_compensation(self):
        r = run_js("""
const A = LP.audio, P = A.pcm, sr = 48000, o = {};
o.period = [0.3, 0.42, 0.48, 0.52, 0.7].map((D) => P.period(D, 0)); o.rho = [0.48, 0.5].map((D) => P.spectralRadius(D, 0));
o.fixed = [0.52, 0.7, 0.8].map((D) => P.period(D, 0.5)); o.crit = [0.4, 0.6, 0.75].map(P.criticalMc);
o.border = [0.6, 0.7, 0.8].map((D) => { let a = 0, b = 1; for (let i = 0; i < 40; i++) { const m = (a + b) / 2; if (P.spectralRadius(D, m) > 1) a = m; else b = m; } return b - P.criticalMc(D); });
const half = (D, mc) => { const t = A.pcmTone({ fsw: 880, D, mc, sr, seconds: 1 }); return A.toneAmp(t.samples, t.f0 / 2, sr) / A.toneAmp(t.samples, t.f0, sr); };
o.half = [half(0.42, 0), half(0.52, 0), half(0.52, 0.5)];
// 精确映射对照：小步长数值积分一个周期
const s = P.system(0.52, 0.1), n = s.next(1.1, 1.9), R = 1 / (0.52 * 0.48 * (1.2 + 0.24)), C = 1 / (R * 0.06); let i = 1.1, v = 1.9, t = 0, N = 400000, on = true;
for (let k = 0; k < N; k++) { const h = 1 / N; if (on && i >= s.ic - 0.1 * t) on = false; const di = on ? s.m1 : s.m1 - v, dv = (on ? 0 : i / C) - v / (R * C); i += h * di; v += h * dv; t += h; }
o.map = [n.valley - i, n.v1 - v]; return o;""")
        self.assertEqual(r["period"][:4], [1, 1, 1, 2])
        self.assertEqual(r["period"][4], 0)
        self.assertTrue(r["rho"][0] < 1 < r["rho"][1])
        self.assertEqual(r["fixed"], [1, 1, 1])
        for a, b in zip(r["crit"], [0, 1 / 6, 1 / 3]):
            self.assertAlmostEqual(a, b, places=12)
        for d in r["border"]:
            self.assertLess(abs(d), 0.05)
        self.assertLess(r["half"][0], 1e-3)
        self.assertGreater(r["half"][1], 1)
        self.assertLess(r["half"][2], 1e-3)
        for d in r["map"]:
            self.assertLess(abs(d), 1e-4)

    def test_wav_is_valid(self):
        r = run_js("const t = LP.audio.inductorTone({ f0: 440, M: 0.3, load: 0.2, sr: 48000, seconds: 0.1 }); return [Array.from(new Uint8Array(LP.audio.encodeWav(t.samples, 48000))), Array.from(t.samples)];")
        with wave.open(io.BytesIO(bytes(r[0]))) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()), (1, 2, 48000, 4800))
            raw = w.readframes(4800)
        for i in range(0, 4800, 97):
            self.assertAlmostEqual(int.from_bytes(raw[2 * i:2 * i + 2], "little", signed=True) / 32767, r[1][i], delta=1e-4)


if __name__ == "__main__":
    unittest.main()
