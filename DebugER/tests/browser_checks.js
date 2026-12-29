// 在真实页面中运行的检查，由 tests/test_browser.py 注入。
(async function () {
  "use strict";
  const { Yaml, Rules, Waves, Seal, Engine, Store } = DebugER;
  const decode = (text) => JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(text), (c) => c.charCodeAt(0))));
  const payload = decode(window.PAYLOAD);
  const report = { passed: 0, failures: [], yaml: {}, validation: {}, errors: window.pageErrors };
  const ok = (condition, name) => (condition ? report.passed++ : report.failures.push(name));
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];

  function conformance() {
    for (const [name, text] of Object.entries(payload.yaml)) {
      try {
        report.yaml[name] = { value: Yaml.parse(text) };
      } catch (error) {
        report.yaml[name] = { error: error.message };
      }
    }
    for (const [name, data] of Object.entries(payload.cases)) {
      report.validation[name] = Rules.validate(data).map((i) => [i.path, i.message]);
    }
  }

  function waves() {
    const samples = {
      dc: { level: 5 },
      ripple: { level: 5, pp: 0.1, freq: 1e5, spike: 1 },
      sine: { offset: 0, amp: 1, freq: 100, clip_high: 0.5 },
      oscillation: { level: 1, amp: 0.5, freq: 1e6, envelope_freq: 1e4 },
      pwm: { low: 0, high: 12, freq: 1e5, duty: 0.4, edge_ns: 5, ring_freq: 2e7, ring_amp: 3, ring_tau: 1e-7 },
      miller: { low: 0, high: 12, plateau: 4, freq: 1e5, duty: 0.5, t_rise: 5e-8, t_plateau: 1e-7 },
      gate_bump: { low: 0, high: 12, freq: 1e5, duty: 0.4, phase: 0.5, tau: 5e-8, bump: 3, bump_phase: 0.1, bump_tau: 5e-8 },
      hiccup: { level: 5, period: 0.4, on_time: 0.05, rise: 0.01, fall_tau: 0.03 },
      ramp: { freq: 1e5, duty: 0.4, start: 0, peak: 1, knee: 0.7, sat_peak: 3, lead_spike: 0.2 },
      pwl: { points: [[0, 0], [1e-5, 3]], period: 2e-5 },
      i2c: { line: "sda", bytes: [0x90, 0x01], freq: 1e5, high: 3.3, low: 0, rise_tau: 3e-7, ack: true },
      uart: { bytes: [0x55], baud: 115200, high: 3.3, low: 0, bad_stop: true },
    };
    ok(Waves.TYPES.join() === Object.keys(samples).join(), "每种波形都有样例");
    ok(Waves.TYPES.join() === Object.keys(DebugER.SCHEMA.defs.wave.cases).join(), "波形类型与 schema 一致");
    const spans = { hiccup: 1, sine: 0.03 };
    const shot = (type, probe, extra = {}) =>
      Waves.capture({ type, ...samples[type], ...extra }, probe, 0, spans[type] || 5e-5, 400);
    for (const type of Waves.TYPES) {
      for (const probe of Object.keys(Waves.PROBES)) {
        const { min, max, stats } = shot(type, probe);
        const finite = [...min, ...max, ...Object.values(stats)].every(Number.isFinite);
        ok(finite, `${type}/${probe} 全部为有限值`);
      }
    }
    const quiet = { ring_amp: 0 };
    const peak = (probe) => shot("pwm", probe, quiet).stats.max;
    ok(peak("long_clip") > 13, "长地线夹在快沿上产生明显振铃");
    ok(peak("spring") < 12.6, "短地弹簧几乎没有振铃");
    ok(Math.abs(peak("diff") - 12) < 0.01, "差分探头没有地线振铃");
    ok(shot("pwm", "long_clip", { ...quiet, edge_ns: 2000 }).stats.max < 12.1, "慢沿不激起振铃");
    for (const probe of Object.keys(Waves.PROBES)) ok(shot("ripple", probe).stats.max > 5.9, `${probe} 能看到开关尖峰`);
    ok(shot("ripple", "diff").stats.min < 4.1, "开关尖峰正负成对");
    ok(Math.abs(shot("sine", "diff").stats.max - 0.5) < 0.01, "正弦削顶");
    ok(shot("ramp", "diff").stats.max > 2.8, "磁饱和电流上翘");
    ok(Math.abs(shot("hiccup", "diff").stats.max - 5) < 0.01, "打嗝平台");
    ok(Math.abs(Waves.build({ type: "miller", ...samples.miller }).f(1e-7) - 4) < 1e-9, "米勒平台");
    ok(Waves.build({ type: "uart", ...samples.uart }).f(9.5 / 115200 + 1 / 115200) < 0.01, "UART 停止位错误");
    const slowClock = { type: "i2c", line: "scl", bytes: [0x90], freq: 4e5, high: 3.3, low: 0.05, rise_tau: 3.3e-6, ack: false };
    ok(Waves.capture(slowClock, "diff", 8e-6, 1.5e-5, 400).stats.max < 1.3, "I2C 上拉过弱时高电平达不到门限");
  }

  function manyEdges() {
    const flat = (span, columns) => {
      const { max } = Waves.capture({ type: "pwm", freq: 5e5, duty: 0.5, low: 0, high: 12 }, "long_clip", 0, span, columns);
      return Math.min(...max);
    };
    ok(flat(10e-3, 800) > 13, "长窗口内每一列都有沿上的振铃峰值");
    ok(flat(10, 400) > 13, "极长窗口同样完整");
    const edge = Waves.biggestEdge({ type: "pwm", freq: 5e5, duty: 0.5, low: 0, high: 12 }, 10e-3);
    ok(edge >= 2e-4 && edge < 2.02e-4, "跳到边沿取窗口左侧第一个最大沿");
  }

  function symbols() {
    for (const [kind, pins] of Object.entries(DebugER.SCHEMA.symbols)) {
      if (kind === "ic") continue;
      const drawn = Object.keys(DebugER.Schematic.PINS[kind] || {});
      ok(drawn.sort().join() === [...pins].sort().join(), `${kind} 的引脚与 schema 一致`);
    }
  }

  function engine() {
    for (const c of DebugER.BUILTIN_CASES) {
      const answer = Seal.open(c.sealed);
      const all = { cause: answer.cause, fixes: answer.fixes };
      const blind = new Engine.Session(c).submit(all);
      ok(blind.causeOk && !blind.passed, `${c.id} 不测量直接猜中不能结案`);
      const wrong = new Engine.Session(c).submit({ ...all, cause: c.options.causes.find((o) => o.id !== answer.cause).id });
      ok(!wrong.passed && wrong.grade === "D", `${c.id} 根因错误为 D`);
      const everything = new Engine.Session(c).submit({ cause: answer.cause, fixes: c.options.fixes.map((o) => o.id) });
      ok(everything.parts[1].got < everything.parts[1].max, `${c.id} 全选整改措施拿不到满分`);

      for (const hazard of c.hazards) {
        const { instrument, probes, grounds } = hazard.when;
        for (const probe of probes) {
          for (const ref of grounds) {
            const session = new Engine.Session(c);
            const node = c.topology.nodes.find((n) => n.id !== ref).id;
            const out = session.measure({ instrument, probe, node, ref });
            ok(out.status === "hazard" && session.penalty === hazard.score, `${c.id} ${probe} 夹 ${ref} 触发危险`);
            ok(session.used === Math.min(c.budget, 1 + hazard.steps), `${c.id} 危险操作扣步`);
          }
        }
      }
      const { scope, dmm, thermal, psu } = c.instruments;
      ok(scope && dmm && thermal && psu, `${c.id} 四种仪器都有数据`);
      for (const w of scope.waves) {
        const session = new Engine.Session(c);
        const results = scope.probes.map((probe) => session.measure({ instrument: "scope", probe, node: w.node, ref: w.ground }).status);
        ok(results.includes("ok"), `${c.id} 能测到 ${w.node}/${w.ground}`);
      }
      const defined = (a, b) => scope.waves.some((w) => w.node === a && w.ground === b);
      const dynamic = (id) => scope.waves.some((w) => w.node === id);
      const guessed = c.topology.nodes.flatMap(({ id: node }) => c.topology.nodes.filter(({ id: ref }) => {
        if (node === ref || defined(node, ref) || !(dynamic(node) || dynamic(ref))) return false;
        return new Engine.Session(c).read({ instrument: "scope", probe: "diff", node, ref }) !== null;
      }));
      ok(guessed.length === 0, `${c.id} 不会给动态节点编造直线波形`);

      const session = new Engine.Session(c);
      for (let i = 0; i < c.budget; i++) session.spend(1);
      ok(session.measure({ instrument: "thermal" }).status === "exhausted", `${c.id} 步数用完后不能再测`);
    }
    const c = DebugER.BUILTIN_CASES[1];
    const session = new Engine.Session(c);
    const volts = (node, ref) => session.measure({ instrument: "dmm", mode: "dcv", node, ref });
    ok(Math.abs(volts("INP", "INN").view.value - 0.6) < 1e-9, "任意两点电压由电位差得出");
    const back = volts("INN", "INP");
    ok(back.status === "cached" && back.view.value < 0 && session.used === 1, "交换表笔读数反号且不重复计步");
    ok(volts("INP", "INP").status === "invalid", "两支表笔同点被拒绝");
    const primary = new Engine.Session(DebugER.BUILTIN_CASES[0]);
    const crossed = primary.measure({ instrument: "dmm", mode: "dcv", node: "VOUT", ref: "HGND" });
    ok(crossed.status === "nodata" && primary.used === 0, "跨隔离域测量无读数且不计步");
  }

  const click = (target) => target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  const open = (id) => click($(`[data-case="${id}"]`));
  const home = () => click($("#home-button"));

  function measure(e, probe) {
    click($(`[data-instrument="${e.instrument}"]`));
    if (e.mode) click($(`#rack [data-value="${e.mode}"]`));
    if (probe) click($(`#rack [data-value="${probe}"]`));
    if (e.node) {
      for (const [key, id] of [["tip", e.node], ["ref", e.ref]]) {
        click($(`.probe-row.${key} button`));
        click($(`[data-node="${id}"]`));
      }
    }
    if (e.instrument === "psu") click($(`#rack [data-value="${e.limit}"]`));
    click($("#measure"));
  }

  function safeProbe(c, e) {
    if (e.instrument !== "scope") return null;
    const usable = (probe) => new Engine.Session(c).measure({ instrument: "scope", probe, node: e.node, ref: e.ref }).status === "ok";
    return (e.probes || c.instruments.scope.probes).find(usable);
  }

  function submit(cause, fixes) {
    for (const input of $$('[name="cause"], [name="fix"]')) input.checked = input.value === cause || fixes.includes(input.value);
    click($("#submit-diagnosis"));
  }

  function leaks(c) {
    const answer = Seal.open(c.sealed);
    const secrets = [
      ...answer.mechanism.trim().split("\n"), ...answer.lessons,
      ...Object.values(answer.why_not), ...answer.evidence.map((e) => e.why),
    ];
    const page = document.documentElement.outerHTML.replace(/<script[\s\S]*?<\/script>/g, "") + document.body.innerText;
    return secrets.filter((s) => page.includes(s.trim()));
  }

  function playThrough() {
    for (const c of DebugER.BUILTIN_CASES) {
      const answer = Seal.open(c.sealed);
      home();
      open(c.id);
      ok($$("[data-node]").length === c.topology.nodes.length, `${c.id} 画出全部测试点`);
      ok($$("[data-component]").length === c.topology.components.length, `${c.id} 画出全部元件`);
      const broken = $$(".schematic *").some((n) => [...n.attributes].some((a) => /NaN|undefined/.test(a.value)));
      ok(!broken, `${c.id} 原理图坐标有效`);

      click($("#submit-diagnosis"));
      ok($(".form-error").textContent !== "" && !$("#grade"), `${c.id} 未选答案不能提交`);
      for (const e of answer.evidence) measure(e, safeProbe(c, e));
      ok($$(".log li").length === answer.evidence.length, `${c.id} 测量记录完整`);
      measure({ instrument: "thermal" });
      ok(!$(".heat").hidden && $$(".heat-list li").length > 1, `${c.id} 热像叠加显示`);
      for (const step of c.instruments.psu.limits.slice(0, 1)) measure({ instrument: "psu", limit: step.amps });
      ok($(".psu-display") !== null, `${c.id} 限流电源显示`);
      ok(leaks(c).length === 0, `${c.id} 提交前界面不含答案`);

      submit(answer.cause, answer.fixes);
      ok(["S", "A"].includes($("#grade").textContent), `${c.id} 正确诊断得到 S/A`);
      ok(leaks(c).length > 5, `${c.id} 提交后揭晓解析`);
      ok($("#measure").disabled, `${c.id} 提交后不能继续测量`);
      ok(Store.get(c.id).passed, `${c.id} 记录为已结案`);
    }
  }

  function wrongbook() {
    const c = DebugER.BUILTIN_CASES[0];
    const answer = Seal.open(c.sealed);
    const wrongId = c.options.causes.find((o) => o.id !== answer.cause).id;
    home();
    open(c.id);
    measure({ instrument: "scope", node: "DRAIN", ref: "HGND" }, "long_clip");
    ok($("#hazard-dialog").open && $("#hazard-title").textContent === c.hazards[0].title, "误接热地弹出跳闸提示");
    $("#hazard-dialog").close();
    ok($(".log .danger") !== null, "危险操作写入测量记录");
    submit(wrongId, answer.fixes);
    ok($("#grade").textContent === "D", "误诊为 D");
    home();
    ok($("#wrongbook").textContent.includes("待订正"), "误诊进入错题本");
    const saved = JSON.parse(localStorage.getItem("debuger.progress.v1"));
    ok(saved.cases[c.id].wrong.count === 1 && saved.cases[c.id].passed, "错题与历史最佳写入 localStorage");
    open(c.id);
    submit(answer.cause, answer.fixes);
    home();
    ok($("#wrongbook").textContent.includes("已订正"), "重做正确后标记已订正");
  }

  function scopeControls() {
    home();
    open("case-04");
    measure({ instrument: "scope", node: "GATE_L", ref: "GND" }, "spring");
    const canvas = $(".screen");
    const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    let bright = 0;
    for (let i = 0; i < pixels.length; i += 4) if (pixels[i] > 200 && pixels[i + 1] > 170) bright++;
    ok(bright > 300, "示波器屏幕画出波形");
    const before = $(".readouts").textContent;
    click($('#rack [data-value="25"]'));
    ok($(".readouts").textContent !== before, "时基放大生效");
    ok(DebugER.Scope.engineering(-3.4e-25, "V") === "0 V", "浮点残差显示为 0");
    ok(DebugER.Scope.engineering(-0.0345, "V") === "-34.5 mV", "工程单位换算");
    click($('#rack [data-value="AC"]'));
    ok($('#rack [data-value="AC"]').getAttribute("aria-pressed") === "true", "耦合切换生效");
    ok($("#steps").textContent.includes("剩余 8 / 9"), "调整显示不计步");
  }

  async function importing() {
    home();
    const transfer = new DataTransfer();
    transfer.items.add(new File([payload.importText], "mine.yaml"));
    transfer.items.add(new File(["a: [1"], "broken.yaml"));
    transfer.items.add(new File(['{"schema": 1}'], "partial.json"));
    const input = $('input[type="file"]');
    input.files = transfer.files;
    input.dispatchEvent(new Event("change"));
    await new Promise((resolve) => setTimeout(resolve, 500));
    const lines = $$(".import-report li").map((li) => li.textContent);
    ok(lines[0].includes("已导入"), "导入合法 YAML 病例");
    ok(lines[1].includes("无法解析"), "损坏的 YAML 给出原因");
    ok(lines.some((l) => l.startsWith("partial.json") && l.includes("缺少必填字段")), "不完整的 JSON 给出字段路径");
    ok($$(".ticket").length === 7, "导入的病例出现在病例架");
    open("my-case");
    ok($("#rack") !== null, "导入的病例可以打开");
  }

  try {
    conformance();
    waves();
    manyEdges();
    symbols();
    engine();
    playThrough();
    wrongbook();
    scopeControls();
    await importing();
  } catch (error) {
    report.failures.push(`检查中断：${error.stack}`);
  }
  const pre = document.createElement("pre");
  pre.id = "report";
  pre.textContent = btoa(Array.from(new TextEncoder().encode(JSON.stringify(report)), (b) => String.fromCharCode(b)).join(""));
  document.body.append(pre);
})();
