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
