"""LoopPlay 独立数值校验：Python 从电路方程重新推导，与网页 JS 的实际计算结果逐点比对。

独立性：本文件不读取、不翻译 JS 公式。功率级由导通/关断两个子电路平均后数值线性化；补偿器由
运放阻抗网络相量计算；输入滤波器影响用 Middlebrook 附加元件定理；LLC 用谐振腔相量分压；
时域用 RK4 直接积分运放网络与功率级。JS 数值由本机 Chrome/Edge headless 执行 web/js 真实代码得到。

结果均为理论计算之间的互相核对，不代表硬件实测。
用法：python tools/validate_models.py [-v]     全部误差 < 0.1% 时退出码为 0。
"""
from __future__ import annotations

import cmath
import math
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from jsrunner import run_js  # noqa: E402

LIMIT = 1e-3
PI = math.pi


# ---------------------------------------------------------------- 功率级
class PowerStage:
    """由两个开关子区间的 KVL/KCL 直接平均，再用中心差分线性化。"""

    def __init__(self, kind: str, p: dict):
        self.kind, self.p = kind, p
        self.R = p["Vout"] / p["Iout"]
        self.n = p.get("n", 1.0)
        self.d = self._solve_duty()
        self.x = self._steady(self.d)

    def _sub(self, on: bool, x, vg, io):
        p, (i, vc), n = self.p, x, self.n
        conducts = self.kind == "buck" or not on
        isec = n * i if conducts else 0.0
        ic = (isec - io - vc / self.R) / (1 + p["rC"] / self.R)
        vo = vc + p["rC"] * ic
        source = {"buck": vg if on else 0.0, "boost": vg}.get(self.kind, vg if on else 0.0)
        reflected = n * vo if conducts else 0.0
        iin = i if (self.kind == "boost" or on) else 0.0
        return ((source - p["rL"] * i - reflected) / p["L"], ic / p["Co"], vo, iin)

    def avg(self, x, d, vg, io):
        a, b = self._sub(True, x, vg, io), self._sub(False, x, vg, io)
        return [d * u + (1 - d) * v for u, v in zip(a, b)]

    def _steady(self, d):
        vg = self.p["Vin"]
        f0 = self.avg((0, 0), d, vg, 0)
        fi, fv = self.avg((1, 0), d, vg, 0), self.avg((0, 1), d, vg, 0)
        a, b, c, e = fi[0] - f0[0], fv[0] - f0[0], fi[1] - f0[1], fv[1] - f0[1]
        det = a * e - b * c
        return ((-f0[0] * e + b * f0[1]) / det, (-a * f0[1] + c * f0[0]) / det)

    def _solve_duty(self):
        p = self.p
        r = p["Vout"] * self.n / p["Vin"]
        d = {"buck": r, "boost": 1 - 1 / r if r else 0}.get(self.kind, r / (1 + r))
        g = lambda q: self.avg(self._steady(q), q, p["Vin"], 0)[2] - p["Vout"]
        a, b = d, d * 1.01
        for _ in range(60):
            fa, fb = g(a), g(b)
            if fb == fa or abs(b - a) < 1e-15:
                break
            a, b = b, b - fb * (b - a) / (fb - fa)
        return b

    def linear(self):
        """返回 (A, B, C, D)：输入 d/io/vg，输出 vo/iin。"""
        base = [self.x[0], self.x[1], self.d, 0.0, self.p["Vin"]]

        def f(v):
            return self.avg((v[0], v[1]), v[2], v[4], v[3])

        cols = []
        for k in range(5):
            h = 1e-4 * max(1.0, abs(base[k])) if k != 2 else 1e-4
            up, dn = base[:], base[:]
            up[k] += h
            dn[k] -= h
            cols.append([(u - v) / (2 * h) for u, v in zip(f(up), f(dn))])
        A = [[cols[j][i] for j in range(2)] for i in range(2)]
        B = {n: [cols[k][i] for i in range(2)] for n, k in (("d", 2), ("io", 3), ("vg", 4))}
        C = {n: [cols[j][i] for j in range(2)] for n, i in (("vo", 2), ("iin", 3))}
        D = {(o, n): cols[k][i] for o, i in (("vo", 2), ("iin", 3)) for n, k in (("d", 2), ("io", 3), ("vg", 4))}
        return A, B, C, D

    def tf(self, f, out="vo", inp="d"):
        A, B, C, D = self.linear()
        s = 2j * PI * f
        a, b, c, e = s - A[0][0], -A[0][1], -A[1][0], s - A[1][1]
        det = a * e - b * c
        u = B[inp]
        x = ((u[0] * e - b * u[1]) / det, (a * u[1] - c * u[0]) / det)
        return C[out][0] * x[0] + C[out][1] * x[1] + D[(out, inp)]


# ---------------------------------------------------------------- 补偿器与滤波器
def par(*z):
    return 1 / sum(1 / v for v in z)


def opamp(s, c):
    zf = par(c["R2"] + 1 / (s * c["C1"]), 1 / (s * c["C2"]))
    zi = par(c["R1"], c["R3"] + 1 / (s * c["C3"])) if "R3" in c else c["R1"]
    return zf / zi


def ladder_zout(s, f):
    z = f["r1"] + s * f["L1"]
    if f["stages"] == "2":
        z = par(z, 1 / (s * f["C1"])) + f["r2"] + s * f["L2"]
        shunt = [1 / (s * f["C2"])]
    else:
        shunt = [1 / (s * f["C1"])]
    if f["damping"]:
        shunt.append(f["Rd"] + 1 / (s * f["Cd"]))
    return par(z, *shunt)


def crossover(T, lo, hi):
    grid = [lo * (hi / lo) ** (k / 4000) for k in range(4001)]
    last = None
    for a, b in zip(grid, grid[1:]):
        if abs(T(a)) > 1 >= abs(T(b)):
            last = (a, b)
    a, b = last
    for _ in range(80):
        m = math.sqrt(a * b)
        a, b = (m, b) if abs(T(m)) > 1 else (a, m)
    fc = math.sqrt(a * b)
    return fc, math.degrees(cmath.phase(-T(fc)))


# ---------------------------------------------------------------- 时域
def rk4(f, x, h):
    k1 = f(x)
    k2 = f([a + h / 2 * b for a, b in zip(x, k1)])
    k3 = f([a + h / 2 * b for a, b in zip(x, k2)])
    k4 = f([a + h * b for a, b in zip(x, k3)])
    return [a + h / 6 * (p + 2 * q + 2 * r + s) for a, p, q, r, s in zip(x, k1, k2, k3, k4)]


def analog_step(ps, c, vm, amp, times):
    """功率级 + Type III 运放网络（状态为三个电容电压）的负载阶跃，直接积分。"""
    A, B, C, D = ps.linear()

    def output(x):
        return C["vo"][0] * x[0] + C["vo"][1] * x[1] + D[("vo", "d")] * (-x[3] / vm) + D[("vo", "io")] * amp

    def f(x):
        i, v, v1, v2, v3 = x
        vo, d = output(x), -v2 / vm
        i3 = (vo - v3) / c["R3"]
        i1 = (v2 - v1) / c["R2"]
        return [A[0][0] * i + A[0][1] * v + B["d"][0] * d + B["io"][0] * amp,
                A[1][0] * i + A[1][1] * v + B["d"][1] * d + B["io"][1] * amp,
                i1 / c["C1"], (vo / c["R1"] + i3 - i1) / c["C2"], i3 / c["C3"]]

    x, y = [0.0] * 5, [output([0.0] * 5)]
    for a, b in zip(times, times[1:]):
        n = max(1, math.ceil((b - a) / 2e-8))
        for _ in range(n):
            x = rk4(f, x, (b - a) / n)
        y.append(output(x))
    return y


def digital_step(ps, c, vm, amp, ts, delay, cycles):
    """采样控制的负载阶跃：对 H(z) 用多项式代换求差分方程，功率级 RK4 积分；返回各采样时刻的 vo。"""
    A, B, C, D = ps.linear()
    cs = c["C1"] + c["C2"]
    num = [1.0, c["R2"] * c["C1"] + (c["R1"] + c["R3"]) * c["C3"], c["R2"] * c["C1"] * (c["R1"] + c["R3"]) * c["C3"], 0.0]
    p1, p2 = c["R2"] * c["C1"] * c["C2"] / cs, c["R3"] * c["C3"]
    k = c["R1"] * cs
    den = [0.0, k, k * (p1 + p2), k * p1 * p2]

    def mul(a, b):
        r = [0.0] * (len(a) + len(b) - 1)
        for i, u in enumerate(a):
            for j, v in enumerate(b):
                r[i + j] += u * v
        return r

    def bilinear(q):  # s^k → (2/T)^k (1−z⁻¹)^k (1+z⁻¹)^(3−k)
        out = [0.0] * 4
        for i, a in enumerate(q):
            t = [a * (2 / ts) ** i]
            for _ in range(i):
                t = mul(t, [1.0, -1.0])
            for _ in range(3 - i):
                t = mul(t, [1.0, 1.0])
            out = [u + v for u, v in zip(out, t)]
        return out

    b, a = bilinear(num), bilinear(den)
    b, a = [v / a[0] for v in b], [v / a[0] for v in a]
    whole, frac = int(delay), delay - int(delay)
    e_hist, u_hist, active, x, ys = [0.0] * 3, [0.0] * 3, 0.0, [0.0, 0.0], []
    queue = [0.0] * whole

    def advance(x, u, h):
        f = lambda s: [A[r][0] * s[0] + A[r][1] * s[1] + B["d"][r] * u / vm + B["io"][r] * amp for r in range(2)]
        n = 20
        for _ in range(n):
            x = rk4(f, x, h / n)
        return x

    for _ in range(cycles):
        vo = C["vo"][0] * x[0] + C["vo"][1] * x[1] + D[("vo", "d")] * active / vm + D[("vo", "io")] * amp
        ys.append(vo)
        e = -vo
        u = b[0] * e + sum(p * q for p, q in zip(b[1:], e_hist)) - sum(p * q for p, q in zip(a[1:], u_hist))
        e_hist, u_hist = [e] + e_hist[:2], [u] + u_hist[:2]
        queue.append(u)
        if frac:
            x = advance(x, active, frac * ts)
        active = queue.pop(0)
        x = advance(x, active, (1 - frac) * ts)
    return ys


# ---------------------------------------------------------------- 用例
BUCK = dict(Vin=12, Vout=3.3, Iout=5, L=4.7e-6, Co=1.5e-4, rL=0.012, rC=0.004, fsw=5e5, Vm=1.25)
BOOST = dict(Vin=12, Vout=24, Iout=2, L=2.2e-5, Co=4.7e-4, rL=0.03, rC=0.01, fsw=3e5, Vm=1.0)
BB = dict(mode="buckboost", Vin=12, Vout=12, Iout=4, L=1e-5, Co=2.2e-4, rL=0.015, rC=0.005, fsw=3e5, Vm=1.0)
FLY = dict(Vin=48, Vout=12, Iout=4, n=3, L=1.2e-4, Co=1e-3, rL=0.08, rC=0.02, fsw=1.2e5, Vm=1.0, opto=False)
LLC = dict(bridge="half", fsMode="solve", Vin=400, Vout=24, Iout=10, n=8.5, Lr=6e-5, Cr=4.2e-8, Lm=3e-4, Co=1e-3,
           rC=0.005, rW=0.0, Kvco=5e4, fsw=1e5, Coss=2e-10, tDead=3e-7)
RC2 = dict(R1=1e4, R2=8.2e3, C1=1.2e-8, C2=6.8e-11)
RC3 = dict(R1=1e4, R2=3e3, C1=1.3e-8, C2=2.1e-10, R3=250, C3=2.6e-9)
RC3_BOOST = dict(R1=1e4, R2=560, C1=5.6e-7, C2=2.2e-9, R3=160, C3=2e-8)
FILT = dict(enabled=True, stages="2", L1=2.2e-6, C1=2.2e-5, r1=0.01, L2=1e-6, C2=2.2e-5, r2=0.008, damping=True, Rd=0.3, Cd=1e-4)
UNITY = dict(type="none", params=dict(K=1))
FREQS = [10, 100, 1e3, 3e3, 6e3, 1e4, 2e4, 3e4, 5e4, 1e5]
DIGITAL_FREQS = FREQS + [1.5e5, 2e5, 2.4e5]


def cfg(kind, params, comp=UNITY, **kw):
    return dict(schema="loopplay/1", topology=dict(type=kind, params=params), compensator=comp, **kw)


JS = """
return input.map((c) => {
  if (c.op === 'llc') return c.pts.map(([fn, Q, Ln]) => LP.topologies.llc.gain(fn, Q, Ln));
  if (c.op === 'zin') return c.pts.map(([fn, Q, Ln]) => LP.topologies.llc.zin(fn, Q, Ln));
  const k = LP.schema.normalize(c.cfg), sys = LP.loop.assemble(k);
  const T = (c.freqs || []).map((f) => { const v = LP.loop.evalLoop(sys, f); return LP.math.C.polar(v[0], v[1]); });
  const a = LP.loop.analyze(k);
  return { T, fc: a.margins.fc, pm: a.margins.pm, gm: a.margins.gm, rhpz: a.rhpz, ideal: a.idealRhpz, op: a.op, t: a.step.t, y: a.step.y, stable: a.stable, filter: a.filter && { ratio: a.filter.ratio, f: a.filter.f } };
});
"""


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # GBK 控制台无法显示 ² 等字符时以 ? 代替
    verbose = "-v" in (sys.argv[1:] if argv is None else argv)
    cases, checks, results = [], [], []

    def case(check, **c):
        cases.append(c)
        checks.append(check)

    def record(name, js, py, note=""):
        err = abs(js - py) / abs(py)
        results.append((name, js, py, err, note))

    def record_max(name, pairs, scale=None):
        worst = max(pairs, key=lambda p: abs(p[0] - p[1]) / (scale or abs(p[1])))
        err = abs(worst[0] - worst[1]) / (scale or abs(worst[1]))
        results.append((name, worst[0], worst[1], err, f"{len(pairs)} 点最差"))

    def sweep(name, kind, js_kind, params, comp=None, rc=None, **kw):
        ps = PowerStage(kind, params)
        py = lambda f: ps.tf(f) / params["Vm"] * (opamp(2j * PI * f, rc) if rc else 1)

        def check(r):
            record(f"{name}：占空比 D", r["op"]["D"], ps.d)
            record_max(f"{name}：复数频响", [(complex(*a), py(f)) for a, f in zip(r["T"], FREQS)])
            if rc:
                fc, pm = crossover(py, 100, params["fsw"])
                record(f"{name}：穿越频率 fc", r["fc"], fc)
                record(f"{name}：相位裕量 PM", r["pm"], pm)
        case(check, op="cfg", freqs=FREQS, cfg=cfg(js_kind, params, comp or UNITY, **kw))

    t3 = lambda rc: dict(type="type3", form="rc", params=rc)
    sweep("Buck Gvd", "buck", "buck", BUCK)
    sweep("Boost Gvd", "boost", "boost", BOOST)
    sweep("四管 Buck-Boost Gvd", "bb", "fsbb", BB)
    sweep("反激 Gvd", "flyback", "flyback", FLY)
    sweep("Buck + Type II", "buck", "buck", BUCK, dict(type="type2", form="rc", params=RC2), RC2)
    sweep("Buck + Type III", "buck", "buck", BUCK, t3(RC3), RC3)
    sweep("Boost + Type III", "boost", "boost", BOOST, t3(RC3_BOOST), RC3_BOOST)

    # Buck / Boost 教科书闭式（无寄生）
    ideal = dict(BOOST, rL=0.0, rC=0.0)
    R, dp = 12.0, 0.5
    wz, w0 = dp * dp * R / ideal["L"], dp / math.sqrt(ideal["L"] * ideal["Co"])
    q = dp * R * math.sqrt(ideal["Co"] / ideal["L"])

    def boost_book(f):
        s = 2j * PI * f
        return ideal["Vout"] / dp * (1 - s / wz) / (1 + s / (q * w0) + (s / w0) ** 2)

    def check_boost(r):
        record("Boost RHPZ（传函零点对 D'²R/2πL）", r["rhpz"][0], wz / (2 * PI))
        record("Boost RHPZ（界面公式值）", r["ideal"], wz / (2 * PI))
        record_max("Boost 无寄生闭式频响", [(complex(*a), boost_book(f)) for a, f in zip(r["T"], FREQS)])
    case(check_boost, op="cfg", freqs=FREQS, cfg=cfg("boost", ideal))

    fly0 = dict(FLY, rL=0.0, rC=0.0)
    df = 12 * 3 / (48 + 12 * 3)
    case(lambda r: record("反激 RHPZ（D'²·n²R/2πDL）", r["rhpz"][0], (1 - df) ** 2 * 9 * 3 / (2 * PI * df * FLY["L"])),
         op="cfg", cfg=cfg("flyback", fly0))

    # Tustin + ZOH + 分数延迟：采样环路 = 连续环路全部频移混叠项之和（泊松求和）
    ts, delay = 1 / 5e5, 1.3
    pb = PowerStage("buck", BUCK)
    (a11, a12), (a21, a22) = pb.linear()[0]
    (b1, b2), (c1, c2) = pb.linear()[1]["d"], pb.linear()[2]["vo"]

    def digital_loop(f, terms=60):
        z, total = cmath.exp(2j * PI * f * ts), 0
        for k in range(-terms, terms + 1):
            s = 2j * PI * (f + k / ts)
            g = (c1 * ((s - a22) * b1 + a12 * b2) + c2 * ((s - a11) * b2 + a21 * b1)) / ((s - a11) * (s - a22) - a12 * a21)
            total += g * (1 - 1 / z) / (s * ts) * cmath.exp(-s * delay * ts)
        return opamp(2 / ts * (z - 1) / (z + 1), RC3) * total / BUCK["Vm"]

    def check_digital(r):
        record_max("数字 Type III（混叠求和，1.3 拍）频响", [(complex(*a), digital_loop(f, 20000)) for a, f in zip(r["T"], DIGITAL_FREQS)])
        fc, pm = crossover(digital_loop, 100, 2.4e5)
        record("数字环 fc", r["fc"], fc)
        record("数字环 PM", r["pm"], pm)
        lo, hi = fc, 2.4e5  # 相位穿越：-L 的虚部变号
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if cmath.phase(-digital_loop(mid, 2000)) > 0 else (lo, mid)
        record("数字环 GM", r["gm"], -20 * math.log10(abs(digital_loop(lo, 20000))))
        n = min(len(r["t"]) // 2, 150)
        ys = digital_step(pb, RC3, BUCK["Vm"], 2.5, ts, delay, n)
        pk = max(map(abs, ys))
        record_max("数字环负载阶跃波形（RK4，相对峰值）", [(r["y"][2 * i], ys[i]) for i in range(n)], pk)
    case(check_digital, op="cfg", freqs=DIGITAL_FREQS, cfg=cfg("buck", BUCK, t3(RC3), digital=dict(enabled=True, fs=5e5, delay=delay)))

    def check_step(name, ps, rc, vm, amp):
        def check(r):
            ys = analog_step(ps, rc, vm, amp, r["t"])
            record_max(name, list(zip(r["y"], ys)), max(map(abs, ys)))
        return check
    case(check_step("Buck 负载阶跃波形（RK4，相对峰值）", pb, RC3, BUCK["Vm"], 2.5), op="cfg", cfg=cfg("buck", BUCK, t3(RC3)))
    case(check_step("Boost 负载阶跃波形（RK4，相对峰值）", PowerStage("boost", BOOST), RC3_BOOST, 1.0, 1.0), op="cfg", cfg=cfg("boost", BOOST, t3(RC3_BOOST)))

    # 输入滤波器：附加元件定理
    def eet(f):
        s = 2j * PI * f
        zo = ladder_zout(s, FILT)
        yd = pb.tf(f, "iin", "vg")
        yn = yd - pb.tf(f, "iin", "d") * pb.tf(f, "vo", "vg") / pb.tf(f)
        plain = pb.tf(f) * opamp(s, RC3) / BUCK["Vm"]
        yin = plain / (1 + plain) * yn + yd / (1 + plain)
        return plain * (1 + zo * yn) / (1 + zo * yd), abs(zo * yin)

    def check_filter(r):
        record_max("两级输入滤波器 + Buck 环路频响（EET）", [(complex(*a), eet(f)[0]) for a, f in zip(r["T"], FREQS)])
        best = max((eet(10 * (5e4) ** (k / 6000))[1] for k in range(6001)))
        record("Middlebrook 最大阻抗比", r["filter"]["ratio"], best)
    case(check_filter, op="cfg", freqs=FREQS, cfg=cfg("buck", BUCK, t3(RC3), filter=FILT))

    # LLC：谐振腔相量分压
    def tank(fn, Q, ln):
        zs, zm = 1j * fn + 1 / (1j * fn), 1j * fn * ln
        zp = par(zm, 1 / Q)
        return abs(zp / (zs + zp)), zs + zp
    pts = [(fn, Q, ln) for fn in (0.45, 0.6, 0.8, 0.95, 1.0, 1.2, 1.7, 2.4) for Q in (0.1, 0.35, 0.8, 1.5) for ln in (3.0, 5.0, 8.0)]
    case(lambda r: record_max("LLC FHA 增益", [(g, tank(*p)[0]) for g, p in zip(r, pts)]), op="llc", pts=pts)
    case(lambda r: record_max("LLC 谐振腔输入阻抗", [(complex(*g), tank(*p)[1]) for g, p in zip(r, pts)]), op="zin", pts=pts)

    fr = 1 / (2 * PI * math.sqrt(LLC["Lr"] * LLC["Cr"]))
    q0 = math.sqrt(LLC["Lr"] / LLC["Cr"]) / (8 * LLC["n"] ** 2 * 2.4 / PI ** 2)
    vo = lambda f: 200 / LLC["n"] * tank(f / fr, q0, 5.0)[0]
    lo, hi = 0.7 * fr, 3 * fr
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if vo(mid) > 24 else (lo, mid)

    def check_llc(r):
        record("LLC 工作频率求解", r["op"]["fsw"], lo)
        slope = (vo(lo + 1) - vo(lo - 1)) / 2
        record("LLC 低频控制增益（增益曲线斜率）", complex(*r["T"][0]).real, -LLC["Kvco"] * slope)
    case(check_llc, op="cfg", freqs=[0.01], cfg=cfg("llc", LLC))

    out = run_js(JS, cases)
    for check, r in zip(checks, out):
        check(r)

    width = max(len(r[0]) for r in results)
    ok = True
    for name, js, py, err, note in results:
        good = err < LIMIT
        ok &= good
        val = f"  JS={js:.7g}  PY={py:.7g}" if verbose else ""
        print(f"[{'通过' if good else '失败'}] {name.ljust(width, chr(12288))} 误差 {err * 100:.2e}% {note}{val}")
    print(f"\n{sum(r[3] < LIMIT for r in results)}/{len(results)} 项误差 < {LIMIT * 100:g}%，最大 {max(r[3] for r in results) * 100:.2e}%（理论计算互核，非实测）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
