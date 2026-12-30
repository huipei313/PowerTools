// 界面层：病例架、推理台、复盘。病例文本一律以文本节点插入，不拼接 HTML。
(function () {
  "use strict";

  const { Rules, Yaml, Seal, Engine, Store, Schematic, Scope, Waves } = DebugER;
  const app = document.getElementById("app");
  const cases = new Map(DebugER.BUILTIN_CASES.map((c) => [c.id, c]));
  const imported = new Set();

  const INSTRUMENTS = { dmm: "万用表", scope: "示波器", thermal: "热像仪", psu: "限流电源" };
  const MODES = { dcv: "直流电压", ohm: "电阻", cont: "通断" };
  const ZOOMS = [1, 5, 25, 125];
  const MAX_IMPORT_BYTES = 512 * 1024;
  const MAX_ISSUES_SHOWN = 20;

  function h(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (k === "class") node.className = v;
      else if (typeof v === "boolean" && k in node) node[k] = v;
      else node.setAttribute(k, v);
    }
    node.append(...children.flat().filter((c) => c !== null && c !== undefined));
    return node;
  }
  const paragraphs = (text) => text.trim().split(/\n+/).map((line) => h("p", {}, line));

  function shuffle(list) {
    const out = [...list];
    for (let i = out.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [out[i], out[j]] = [out[j], out[i]];
    }
    return out;
  }

  // ---- 声音 ----
  let audio = null;
  function tone(freq, seconds, type = "sine") {
    if (Store.muted || !window.AudioContext) return;
    try {
      audio = audio || new AudioContext();
      if (audio.state !== "running") audio.resume().catch(() => {});
      const osc = audio.createOscillator();
      const gain = audio.createGain();
      osc.type = type;
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.08, audio.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0005, audio.currentTime + seconds);
      osc.connect(gain).connect(audio.destination);
      osc.start();
      osc.stop(audio.currentTime + seconds);
    } catch {
      // 没有音频设备或被浏览器策略拒绝时静音继续，不能影响测量
    }
  }
  const muteButton = document.getElementById("mute-button");
  function showMute() {
    muteButton.textContent = Store.muted ? "声音：关" : "声音：开";
    muteButton.setAttribute("aria-pressed", String(Store.muted));
  }
  muteButton.addEventListener("click", () => {
    Store.muted = !Store.muted;
    showMute();
  });
  showMute();
  if (/^(debug|debuger)\./i.test(location.hostname)) {
    const portalLink = document.getElementById("portal-link");
    if (portalLink) {
      portalLink.href = `${location.protocol}//${location.hostname.replace(/^[^.]+\./, "")}${location.port ? `:${location.port}` : ""}/`;
      portalLink.hidden = false;
    }
  }

  // ---- 病例架 ----
  function showHome() {
    Store.refresh();
    const list = [...cases.values()].sort((a, b) => a.difficulty - b.difficulty || a.id.localeCompare(b.id));
    const passed = list.filter((c) => Store.get(c.id)?.passed).length;
    document.title = "DebugER 硬件故障推理台";
    app.replaceChildren(
      h("section", { class: "intro" },
        h("h1", {}, "接一张维修单，用最少的测量找出根因"),
        h("p", {}, `已结案 ${passed} / ${list.length}。每次测量消耗一步，危险接法会跳闸扣分。`),
        Store.persistent ? null : h("p", {}, "当前浏览器禁用了本地存储，关闭页面后进度会丢失。")
      ),
      h("ul", { class: "shelf" }, list.map(ticket)),
      wrongbookSection(),
      importSection(),
      resetSection()
    );
    window.scrollTo(0, 0);
  }

  function ticket(c) {
    const p = Store.get(c.id);
    const status = !p ? "未开始" : p.passed ? `已结案，最佳 ${p.grade}（${p.best} 分）` : `未通过，最佳 ${p.grade}（${p.best} 分）`;
    return h("li", {},
      h("button", { class: "ticket", type: "button", "data-case": c.id, onclick: () => openCase(c.id) },
        h("span", { class: "ticket-title" }, c.title),
        h("span", { class: "ticket-meta" },
          h("span", {}, c.domain),
          h("span", {}, `难度 ${"★".repeat(c.difficulty)}${"☆".repeat(5 - c.difficulty)}`),
          h("span", {}, `${c.budget} 步`),
          imported.has(c.id) ? h("span", {}, "本地导入") : null
        ),
        h("span", { class: `ticket-status ${p ? (p.passed ? "passed" : "failed") : ""}` }, status)
      )
    );
  }

  function wrongbookSection() {
    const entries = Store.wrongbook();
    return h("section", { class: "section", id: "wrongbook" },
      h("h2", {}, "错题本"),
      entries.length
        ? h("ul", { class: "wrong-list" }, entries.map((e) =>
            h("li", {},
              h("strong", {}, e.title),
              h("span", {}, e.fixed ? "已订正" : `待订正，错 ${e.count} 次`),
              h("span", { class: "picked" }, `${e.date} 选择了：${e.picked}${e.causeOk ? "（根因正确，整改措施有误）" : ""}`),
              cases.has(e.id) ? h("button", { class: "ghost", type: "button", onclick: () => openCase(e.id) }, "重做") : null
            )))
        : h("p", {}, "还没有错题。根因或整改措施选错的病例会记在这里。")
    );
  }

  function importSection() {
    const report = h("ul", { class: "import-report", role: "status" });
    const input = h("input", { type: "file", multiple: true, accept: ".yaml,.yml,.json", "aria-label": "选择病例文件" });
    const load = async (files) => {
      if (!files.length) return;
      const lines = [];
      for (const file of files) {
        if (file.size > MAX_IMPORT_BYTES) {
          lines.push({ ok: false, text: `${file.name}：超过 ${MAX_IMPORT_BYTES / 1024} KB，不像病例文件，已跳过` });
          continue;
        }
        try {
          lines.push(...importCase(file.name, await file.text()));
        } catch {
          lines.push({ ok: false, text: `${file.name}：无法读取，请拖入文件而不是文件夹` });
        }
      }
      showHome();
      document.querySelector(".import-report").replaceChildren(
        ...lines.map((l) => h("li", { class: l.ok ? "" : "bad" }, l.text))
      );
      document.getElementById("import").scrollIntoView();
    };
    input.addEventListener("change", () => load([...input.files]));
    const drop = h("div", { class: "drop" }, h("span", {}, "把 .yaml 或 .json 病例拖到这里，或选择文件："), input);
    drop.addEventListener("dragover", (event) => {
      event.preventDefault();
      drop.classList.add("over");
    });
    drop.addEventListener("dragleave", (event) => {
      if (!drop.contains(event.relatedTarget)) drop.classList.remove("over");
    });
    drop.addEventListener("drop", (event) => {
      event.preventDefault();
      drop.classList.remove("over");
      load([...event.dataTransfer.files]);
    });
    return h("section", { class: "section", id: "import" },
      h("h2", {}, "导入自己的病例"),
      h("p", {}, "文件只在本页读取，不会上传；刷新后需要重新导入。格式见仓库中的 cases/SCHEMA.md。"),
      h("details", { style: "margin-top:8px" },
        h("summary", { style: "cursor:pointer;font-size:14px" }, "查看病例 YAML 顶层必填字段"),
        h("p", { style: "font-size:13px;margin-top:6px" }, "需包含 id、title、domain、difficulty(1–5)、budget、symptom、facts、schematic、instruments、options、answer 等字段，建议直接复制 cases/case-01.yaml 修改。")),
      drop, report);
  }

  function importCase(name, text) {
    let data;
    try {
      data = /\.json$/i.test(name) ? JSON.parse(text) : Yaml.parse(text);
    } catch (error) {
      return [{ ok: false, text: `${name}：无法解析，${error.message}` }];
    }
    const issues = Rules.validate(data);
    if (issues.length) {
      const shown = issues.slice(0, MAX_ISSUES_SHOWN).map((i) => ({ ok: false, text: `${name}：${i.path || "(文件)"} ${i.message}` }));
      const rest = issues.length - shown.length;
      return rest ? [...shown, { ok: false, text: `${name}：另有 ${rest} 个问题未列出` }] : shown;
    }
    const replaced = cases.has(data.id);
    cases.set(data.id, Seal.sealCase(data));
    imported.add(data.id);
    return [{ ok: true, text: `${name}：已${replaced ? "替换" : "导入"}《${data.title}》` }];
  }

  function resetSection() {
    const button = h("button", { class: "ghost", type: "button" }, "清空进度与错题本");
    let armed = false;
    button.addEventListener("click", () => {
      if (!armed) {
        armed = true;
        button.textContent = "确认清空？再点一次";
        return;
      }
      Store.reset();
      showHome();
    });
    return h("section", { class: "section" }, button);
  }

  // ---- 推理台 ----
  let play = null;

  function openCase(id) {
    const c = cases.get(id);
    const available = Object.keys(INSTRUMENTS).filter((k) => c.instruments[k]);
    play = {
      case: c,
      session: new Engine.Session(c),
      instrument: available[0],
      mode: "dcv",
      probe: c.instruments.scope?.probes[0],
      limit: c.instruments.psu?.limits[0].amps,
      tip: "",
      ref: "",
      active: "tip",
      message: "",
      hintLevel: 0,
      views: {},
      scopeControl: null,
      causes: shuffle(c.options.causes),
      fixes: shuffle(c.options.fixes),
    };
    play.board = Schematic.render(c, { onNode: placeProbe, onInspect: inspect });
    play.heat = h("canvas", { class: "heat", hidden: true });
    document.title = `${c.title} · DebugER`;

    app.replaceChildren(
      h("div", { class: "case-head" },
        h("button", { class: "ghost", type: "button", onclick: showHome }, "返回病例架"),
        h("h1", {}, c.title),
        h("div", { class: "steps", id: "steps" })
      ),
      h("div", { class: "bench" },
        h("div", { class: "col" },
          h("section", { class: "sheet symptom" },
            h("h2", {}, "故障现象"),
            paragraphs(c.symptom),
            h("details", { class: "facts", open: true }, h("summary", {}, "已知条件"), h("ul", {}, c.facts.map((f) => h("li", {}, f))))
          ),
          h("section", { class: "sheet board" },
            h("div", { class: "board-scroll" }, h("div", { class: "board-inner" }, play.board.svg, play.heat)),
            h("p", { class: "board-note", id: "board-note" }, "点圆形测试点放置表笔，点元件查看设计标称信息（不计步）。")
          ),
          h("section", { class: "sheet" }, h("h2", {}, "测量记录"), h("div", { id: "log" }))
        ),
        h("div", { class: "col" },
          h("section", { class: "rack", id: "rack", "aria-label": "虚拟仪器" }),
          h("section", { class: "sheet", id: "diagnosis" })
        )
      )
    );
    renderRack();
    renderProgress();
    renderDiagnosis();
    window.scrollTo(0, 0);
  }

  function inspect(comp) {
    const parts = [comp.id, comp.value && `设计标称：${comp.value}`, comp.info].filter(Boolean);
    document.getElementById("board-note").replaceChildren(...parts.map((p, i) => h(i ? "span" : "strong", {}, p)));
  }

  const usesProbes = () => play.instrument === "dmm" || play.instrument === "scope";

  function placeProbe(id) {
    if (!usesProbes() || play.session.result) return;
    play[play.active] = id;
    play.active = play.active === "tip" ? "ref" : "tip";
    play.message = "";
    renderRack();
  }

  function currentAction() {
    const { instrument } = play;
    if (instrument === "dmm") return { instrument, mode: play.mode, node: play.tip, ref: play.ref };
    if (instrument === "scope") return { instrument, probe: play.probe, node: play.tip, ref: play.ref };
    if (instrument === "psu") return { instrument, limit: play.limit };
    return { instrument };
  }

  function takeMeasurement() {
    const out = play.session.measure(currentAction());
    play.message = out.message || "";
    if (out.view) showView(out.view);
    else delete play.views[play.instrument];
    if (out.view?.beep && out.view.mode === "cont") tone(2400, 0.35);
    renderRack();
    renderProgress();
    if (out.status === "hazard") showHazard(out.hazard);
  }

  // 读数与取得它的接法绑定：接法一变就不再显示，避免旧读数被当成新测试点的结果
  function showView(view) {
    play.views[view.kind] = { view, setup: JSON.stringify(currentAction()) };
    if (view.kind === "scope") play.scopeControl = { zoom: 1, center: 0.5, coupling: "DC" };
  }

  function replay(entry) {
    const a = entry.action;
    play.instrument = a.instrument;
    if (a.node) [play.tip, play.ref] = [a.node, a.ref];
    if (a.mode) play.mode = a.mode;
    if (a.probe) play.probe = a.probe;
    if (a.limit) play.limit = a.limit;
    play.message = "";
    showView(entry.view);
    renderRack();
    document.getElementById("rack").scrollIntoView({ block: "nearest" });
  }

  function showHazard(hazard) {
    const trip = hazard.effect === "trip";
    const dialog = document.getElementById("hazard-dialog");
    dialog.className = hazard.effect;
    document.getElementById("hazard-kind").textContent = trip ? "跳闸保护" : "危险报警";
    document.getElementById("hazard-title").textContent = hazard.title;
    document.getElementById("hazard-message").textContent = hazard.message;
    document.getElementById("hazard-cost").textContent = `消耗 ${1 + hazard.steps} 步，扣 ${hazard.score} 分。`;
    dialog.showModal();
    tone(trip ? 90 : 520, trip ? 0.7 : 0.4, "sawtooth");
  }

  const nodeLabel = (id) => play.session.nodes.get(id)?.label || id;

  function segmented(label, options, current, pick) {
    return h("div", { class: "segmented", role: "group", "aria-label": label },
      options.map(([value, text]) =>
        h("button", { type: "button", "data-value": String(value), "aria-pressed": String(value === current), onclick: () => pick(value) }, text)));
  }

  function currentView() {
    const shown = play.views[play.instrument];
    return shown && shown.setup === JSON.stringify(currentAction()) ? shown.view : null;
  }

  function set(key, value) {
    play[key] = value;
    play.message = "";
    renderRack();
  }

  function probeRow(key, label) {
    const select = h("select", { "aria-label": label, "data-probe": key },
      h("option", { value: "" }, "未连接"),
      play.case.topology.nodes.map((n) => h("option", { value: n.id }, n.label || n.id)));
    select.value = play[key];
    select.addEventListener("change", () => set(key, select.value));
    return h("div", { class: `probe-row ${key}` },
      h("button", { type: "button", "aria-pressed": String(play.active === key), onclick: () => { play.active = key; renderRack(); } }, label),
      select);
  }

  const controlKey = (el) =>
    [el.tagName, el.id || Object.values(el.dataset).join() || el.getAttribute("aria-label") || el.textContent].join("|");

  function renderRack() {
    const { session, instrument } = play;
    const inst = play.case.instruments;
    const controls = h("div", { class: "controls" });
    let verb = "测量";

    if (instrument === "dmm") {
      controls.append(
        segmented("档位", Object.entries(MODES), play.mode, (v) => set("mode", v)),
        probeRow("tip", "红表笔"), probeRow("ref", "黑表笔"),
        h("p", { class: "hint" }, play.mode === "dcv"
          ? "带电测量，显示平均值。"
          : "自动断电并放电后测量。在线读数包含所有并联支路。"));
    } else if (instrument === "scope") {
      controls.append(
        segmented("探头", inst.scope.probes.map((p) => [p, Waves.PROBES[p].label]), play.probe, (v) => set("probe", v)),
        probeRow("tip", "探头尖"), probeRow("ref", play.probe === "diff" ? "参考端" : "接地端"),
        h("p", { class: "hint" }, play.probe === "diff"
          ? "两端都与大地隔离，可以跨接任意两点，但噪声略大。"
          : "普通探头的接地端经示波器机壳直接连着大地，请想清楚再夹。"));
    } else if (instrument === "thermal") {
      verb = "拍摄热像";
      controls.append(h("p", { class: "hint" }, "拍一张整板热像，温升会叠加显示在原理图上。"));
    } else {
      verb = "上电观察";
      controls.append(
        h("p", { class: "hint" }, `从 ${nodeLabel(inst.psu.node)} 供电，设定 ${inst.psu.voltage} V。选择限流值：`),
        segmented("限流值", inst.psu.limits.map((s) => [s.amps, `${s.amps} A`]), play.limit, (v) => set("limit", v)));
    }

    const ready = !usesProbes() || (play.tip && play.ref);
    const repeat = ready && session.isRepeat(currentAction());
    const actionRow = h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;align-items:center" },
      h("button", {
        class: "primary", type: "button", id: "measure", onclick: () => { play.hintLevel = 0; takeMeasurement(); },
        disabled: Boolean(session.result) || !ready || (session.left === 0 && !repeat),
      }, repeat ? `${verb}（已测过，不计步）` : `${verb}（用 1 步）`),
      !session.result ? h("button", {
        class: "ghost", type: "button", id: "hint-button",
        onclick: () => {
          const nextEv = play.case.answer.evidence.find((e) => !session.collected(e));
          if (!nextEv) {
            play.message = "提示：已收集完本病例的全部关键证据，请结合测量记录与元件标称值提交诊断。";
          } else {
            play.hintLevel = Math.min(2, (play.hintLevel || 0) + 1);
            const instName = INSTRUMENTS[nextEv.instrument] || nextEv.instrument;
            play.message = play.hintLevel === 1
              ? `提示（1/2）：建议优先使用「${instName}」进行下一项关键测量（点原理图元件可免费查看标称值）。`
              : (nextEv.node
                ? `提示（2/2）：用「${instName}」重点检查测试点「${nodeLabel(nextEv.node)}」附近。`
                : `提示（2/2）：建议执行一次「${instName}」测量观察现象。`);
          }
          renderRack();
        },
      }, "排查提示") : null);
    controls.append(actionRow);
    if (play.message) controls.append(h("p", { class: "message", role: "status" }, play.message));
    else if (session.result) controls.append(h("p", { class: "message" }, "本病例已提交诊断；如需继续测量：", h("button", { class: "ghost", type: "button", style: "margin-left:8px", onclick: () => openCase(play.case.id) }, "重做本例")));
    else if (session.left === 0 && !session.result) controls.append(h("p", { class: "message" }, "测量步数已用完，请提交诊断。"));

    const rack = document.getElementById("rack");
    const focused = rack.contains(document.activeElement) ? controlKey(document.activeElement) : null;
    rack.replaceChildren(
      h("div", { class: "tabs", role: "tablist" }, Object.entries(INSTRUMENTS).map(([k, name]) =>
        h("button", {
          type: "button", role: "tab", "aria-selected": String(k === instrument), "data-instrument": k, disabled: !inst[k],
          onclick: () => { play.instrument = k; play.message = ""; renderRack(); },
        }, name))),
      controls);
    const view = currentView();
    if (instrument === "dmm") rack.append(lcd(view));
    if (instrument === "scope" && view) scopeScreen(rack, view);
    if (instrument === "thermal" && view) rack.append(heatList(view));
    if (instrument === "psu" && view) rack.append(psuDisplay(view));

    // 面板整体重绘后把焦点还给同一个控件，否则键盘用户每按一次都会丢失位置
    if (focused) [...rack.querySelectorAll("button, select, input")].find((el) => controlKey(el) === focused)?.focus();

    play.heat.hidden = !(instrument === "thermal" && view);
    if (!play.heat.hidden) Schematic.drawHeat(play.heat, play.case, view);
    play.board.setMarks(usesProbes() ? play.tip : "", usesProbes() ? play.ref : "");
  }

  function dmmText(view) {
    if (view.mode === "dcv") return `${view.value.toFixed(Math.abs(view.value) >= 100 ? 1 : 2).replace(/^-(0\.?0*)$/, "$1")} V`;
    if (view.value === null) return "OL";
    return Scope.engineering(view.value, "Ω", 4);
  }

  function lcd(view) {
    if (!view) {
      return h("div", { class: "lcd idle" }, h("div", { class: "small" }, h("span", {}, MODES[play.mode])), h("div", { class: "big" }, "----"));
    }
    let note = view.mode === "dcv" ? "DC" : "已断电";
    if (view.jitter) note = `读数跳动 ±${view.jitter} V`;
    if (view.mode === "cont") note = view.beep ? "蜂鸣：导通" : "不导通";
    return h("div", { class: "lcd", role: "status" },
      h("div", { class: "small" }, h("span", {}, MODES[view.mode]), h("span", {}, note)),
      h("div", { class: "big" }, dmmText(view)));
  }

  function scopeScreen(rack, view) {
    const control = play.scopeControl;
    const unit = view.wave.unit || "V";
    const canvas = h("canvas", { class: "screen", role: "img", "aria-label": "示波器波形" });
    const readouts = h("div", { class: "readouts" });
    const slider = h("input", { type: "range", min: 0, max: 1, step: 0.001, value: control.center, "aria-label": "水平位置" });
    const redraw = () => {
      const { stats, perDiv, timeDiv } = Scope.draw(canvas, view, control);
      const show = (name, value) => h("span", {}, `${name} `, h("b", {}, value));
      readouts.replaceChildren(
        show("最大", Scope.engineering(stats.max, unit)), show("最小", Scope.engineering(stats.min, unit)),
        show("峰峰", Scope.engineering(stats.pp, unit)), show("平均", Scope.engineering(stats.avg, unit)),
        show("垂直", `${Scope.engineering(perDiv, unit)}/格`), show("水平", `${Scope.engineering(timeDiv, "s")}/格`));
    };
    slider.addEventListener("input", () => {
      control.center = Number(slider.value);
      redraw();
    });
    const update = (key, value) => {
      control[key] = value;
      renderRack();
    };
    const edge = Waves.biggestEdge(view.wave, view.window);
    rack.append(canvas, readouts,
      h("div", { class: "zoom" }, h("span", {}, "水平位置"), slider,
        h("button", {
          class: "ghost", type: "button", disabled: edge === null,
          onclick: () => update("center", edge / view.window),
        }, "跳到边沿")),
      h("div", { class: "controls", style: "margin-top:10px" },
        segmented("时基放大", ZOOMS.map((z) => [z, z === 1 ? "全窗口" : `放大 ${z}×`]), control.zoom, (v) => update("zoom", v)),
        segmented("耦合", [["DC", "DC 耦合"], ["AC", "AC 耦合（只看纹波）"]], control.coupling, (v) => update("coupling", v)),
        h("p", { class: "hint" }, `${view.trigger ? `触发：${view.trigger}。` : ""}调整显示不计步。波形为合成模拟。`)));
    redraw();
  }

  function heatList(view) {
    const top = Math.max(20, ...view.spots.map((s) => s.temp - view.ambient));
    return h("ul", { class: "heat-list" },
      [...view.spots].sort((a, b) => b.temp - a.temp).map((s) => {
        const k = Math.max(0, (s.temp - view.ambient) / top);
        const color = Schematic.heatColor(Math.max(0.3, k)).map(Math.round).join(",");
        return h("li", {}, h("span", {}, s.component),
          h("span", { class: "bar", style: `width:${4 + 96 * k}%;background:rgb(${color})` }), h("span", {}, `${s.temp} °C`));
      }),
      h("li", {}, h("span", {}, "环境"), h("span", {}), h("span", {}, `${view.ambient} °C`)));
  }

  function psuDisplay(view) {
    return h("div", {},
      h("div", { class: `psu-display ${view.mode === "CC" ? "cc" : ""}` },
        h("span", {}, "输出电压", h("b", {}, `${view.volts} V`)),
        h("span", {}, "输出电流", h("b", {}, `${view.current} A`)),
        h("span", {}, "状态", h("b", {}, view.mode))),
      h("p", { class: "message", style: "margin-top:10px" }, view.observe));
  }

  function describe(a) {
    if (a.instrument === "dmm") return `万用表 ${MODES[a.mode]}：${nodeLabel(a.node)} → ${nodeLabel(a.ref)}`;
    if (a.instrument === "scope") return `示波器 ${Waves.PROBES[a.probe].label}：${nodeLabel(a.node)}，参考 ${nodeLabel(a.ref)}`;
    if (a.instrument === "psu") return `限流 ${a.limit} A 上电`;
    return "整板热像";
  }

  function summary(entry) {
    if (entry.status === "hazard") return entry.hazard.effect === "trip" ? "跳闸" : "报警";
    if (entry.status === "shorted") return "信号被短接";
    const v = entry.view;
    if (v.kind === "dmm") return v.mode === "cont" ? (v.beep ? "导通" : "不导通") : dmmText(v);
    if (v.kind === "psu") return `${v.volts} V / ${v.current} A ${v.mode}`;
    if (v.kind === "thermal") return `最高 ${Math.max(v.ambient, ...v.spots.map((s) => s.temp))} °C`;
    return "查看波形";
  }

  function renderProgress() {
    const { session } = play;
    document.getElementById("steps").replaceChildren(
      h("span", {}, `剩余 ${session.left} / ${session.case.budget} 步`),
      h("span", { class: "steps-cells", "aria-hidden": "true" },
        Array.from({ length: session.case.budget }, (_, i) => h("i", { class: i < session.left ? "" : "spent" }))));
    document.getElementById("log").replaceChildren(
      session.log.length
        ? h("ol", { class: "log" }, session.log.map((entry, i) =>
            h("li", {}, h("button", { type: "button", disabled: !entry.view, onclick: () => replay(entry) },
              h("span", {}, String(i + 1)), h("span", {}, describe(entry.action)),
              h("span", { class: `value ${entry.view ? "" : "danger"}` }, summary(entry))))))
        : h("p", { class: "empty" }, "还没有测量。测过的结果会列在这里，点击可以免费回看。"));
  }

  // ---- 诊断与复盘 ----
  function renderDiagnosis() {
    const error = h("p", { class: "form-error", role: "alert" });
    const options = (name, type, list) => list.map((o) =>
      h("label", { class: "option" }, h("input", { type, name, value: o.id }), h("span", {}, o.text)));
    const form = h("form", {},
      h("fieldset", {}, h("legend", {}, "根因（单选）"), options("cause", "radio", play.causes)),
      h("fieldset", {}, h("legend", {}, "整改措施（可多选，选错会抵扣）"), options("fix", "checkbox", play.fixes)),
      error,
      h("button", { class: "primary", type: "submit", id: "submit-diagnosis" }, "提交诊断"));
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const values = new FormData(form);
      const cause = values.get("cause");
      const fixes = values.getAll("fix");
      if (!cause || !fixes.length) {
        error.setAttribute("role", "alert");
        error.textContent = cause ? "请至少选择一项整改措施。" : "请先选择一个根因。";
        error.scrollIntoView({ block: "nearest" });
        return;
      }
      const result = play.session.submit({ cause, fixes });
      Store.record(play.case, result);
      renderRack();
      renderReview(result);
    });
    document.getElementById("diagnosis").replaceChildren(h("h2", {}, "提交诊断"), form);
  }

  const textOf = (list, id) => list.find((o) => o.id === id).text;
  const verdictOf = (r) => (r.passed ? "结案" : r.causeOk ? "根因找到了，但证据或操作还不过关" : "误诊，返修");

  function waveText(view) {
    const { max, min, avg } = Waves.capture(view.wave, view.probe, 0, view.window, 400).stats;
    const show = (v) => Scope.engineering(v, view.wave.unit || "V");
    return `最大 ${show(max)}，最小 ${show(min)}，平均 ${show(avg)}（窗口 ${Scope.engineering(view.window, "s")}）`;
  }

  // 供课堂交作业或实验留档。数据性质写在最前面，避免脱离页面后被当成实测记录
  function recordText(r) {
    const { case: c, session } = play;
    const list = (items) => (items.length ? items.map((text) => `- ${text}`) : ["- 无"]);
    const steps = session.log.map((entry, i) => {
      const danger = entry.status === "hazard" ? `（${entry.hazard.title}，扣 ${entry.hazard.score} 分）` : "";
      const reading = entry.view?.kind === "scope" ? waveText(entry.view) : summary(entry);
      return `${i + 1}. ${describe(entry.action)}：${reading}${danger}`;
    });
    const fixes = (ids) => list(ids.map((id) => textOf(c.options.fixes, id)));
    return [
      `# 诊断记录：${c.title}`, "",
      "> 教学模拟病例，全部读数为合成数据，非硬件实测。", "",
      "- 学员：", `- 日期：${Store.today()}`, `- 病例：${c.id}（${c.domain}，难度 ${c.difficulty} / 5）`,
      `- 结果：${r.grade}，${r.score} 分，${verdictOf(r)}`, `- 步数：用去 ${session.used} / ${c.budget}`, "",
      "## 得分", "", ...list(r.parts.map((p) => `${p.label}：${Math.round(p.got)} / ${p.max}`)),
      ...(r.penalty ? [`- 危险操作：−${r.penalty}`] : []), "",
      "## 测量过程", "", ...(steps.length ? steps : ["没有测量。"]), "",
      "## 我的诊断", "", `根因：${textOf(c.options.causes, r.cause)}`, "", "整改措施：", "", ...fixes(r.fixes), "",
      "## 参考答案", "", `根因：${textOf(c.options.causes, r.answer.cause)}`, "", "整改措施：", "", ...fixes(r.answer.fixes), "",
      "关键证据：", "", ...list(r.evidence.map((e) => `[${e.hit ? "已取得" : "未取得"}] ${evidenceName(e)}：${e.why}`)), "",
      "## 物理机制", "", r.answer.mechanism.trim().split(/\n+/).join("\n\n"), "",
      "## 带走的经验", "", ...list(r.answer.lessons), "",
    ].join("\n");
  }

  function saveRecord(r) {
    const url = URL.createObjectURL(new Blob([recordText(r)], { type: "text/markdown;charset=utf-8" }));
    h("a", { href: url, download: `${play.case.id}-诊断记录.md` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function renderReview(r) {
    const { case: c } = play;
    const ids = [...cases.keys()];
    const next = ids[ids.indexOf(c.id) + 1];
    const row = (name, value) => h("tr", {}, h("td", {}, name), h("td", {}, value));
    const item = (ok, words, ...body) =>
      h("li", { class: ok ? "right" : "wrong" }, h("span", { class: "tag" }, ok ? words[0] : words[1]), ...body);

    const fixItems = c.options.fixes
      .filter((o) => r.fixes.includes(o.id) || r.answer.fixes.includes(o.id))
      .map((o) => {
        const should = r.answer.fixes.includes(o.id);
        const chosen = r.fixes.includes(o.id);
        return item(should && chosen, ["选对", should ? "漏选" : "误选"], o.text);
      });

    const panel = document.getElementById("diagnosis");
    panel.replaceChildren(
      h("div", { class: "verdict" },
        h("div", { class: `stamp ${r.passed ? "passed" : ""}`, id: "grade" }, r.grade),
        h("div", {}, h("h2", { tabindex: "-1" }, verdictOf(r)), h("p", {}, `总分 ${r.score}，${Engine.PASS_SCORE} 分且根因正确即可结案。`))),
      h("table", { class: "score-table" }, h("tbody", {},
        r.parts.map((p) => row(p.label, `${Math.round(p.got)} / ${p.max}`)),
        r.penalty ? row("危险操作", `−${r.penalty}`) : null)),
      h("div", { class: "review", id: "review" },
        h("h3", {}, "真正的根因"),
        h("p", {}, textOf(c.options.causes, r.answer.cause)),
        r.causeOk ? null : h("ul", {}, item(false, ["", "你的判断"], `${textOf(c.options.causes, r.cause)}。${r.answer.why_not[r.cause]}`))),
      h("div", { class: "review" }, h("h3", {}, "物理机制"), paragraphs(r.answer.mechanism)),
      h("div", { class: "review" }, h("h3", {}, "关键证据"),
        h("ul", {}, r.evidence.map((e) =>
          h("li", { class: e.hit ? "hit" : "miss" },
            h("span", { class: "tag" }, e.hit ? "已取得" : "未取得"),
            h("strong", {}, evidenceName(e)), h("br"), e.why)))),
      h("div", { class: "review" }, h("h3", {}, "整改措施"), h("ul", {}, fixItems)),
      h("div", { class: "review" }, h("h3", {}, "为什么不是其他原因"),
        h("ul", {}, c.options.causes.filter((o) => o.id !== r.answer.cause && o.id !== r.cause)
          .map((o) => h("li", {}, h("strong", {}, o.text), h("br"), r.answer.why_not[o.id])))),
      h("div", { class: "review" }, h("h3", {}, "带走的经验"), h("ul", {}, r.answer.lessons.map((l) => h("li", {}, l)))),
      h("div", { class: "actions" },
        next ? h("button", { class: "primary", type: "button", onclick: () => openCase(next) }, "下一个病例") : null,
        h("button", { class: "ghost", type: "button", id: "save-record", onclick: () => saveRecord(r) }, "导出诊断记录"),
        h("button", { class: "ghost", type: "button", onclick: () => openCase(c.id) }, "重做本例"),
        h("button", { class: "ghost", type: "button", onclick: showHome }, "返回病例架")));
    panel.scrollIntoView({ block: "start" });
    panel.querySelector("h2").focus({ preventScroll: true });
  }

  function evidenceName(e) {
    if (e.instrument === "thermal") return "整板热像";
    if (e.instrument === "psu") return e.limit ? `限流 ${e.limit} A 上电` : "限流上电";
    const pair = `${nodeLabel(e.node)} 对 ${nodeLabel(e.ref)}`;
    if (e.instrument === "dmm") return `万用表 ${MODES[e.mode]}：${pair}`;
    const probes = e.probes ? `（${e.probes.map((p) => Waves.PROBES[p].label).join("或")}）` : "";
    return `示波器${probes}：${pair}`;
  }

  document.getElementById("home-button").addEventListener("click", showHome);
  let lastWidth = window.innerWidth;
  window.addEventListener("resize", () => {
    // 手机浏览器收放地址栏只改变高度，不需要重绘
    if (window.innerWidth === lastWidth) return;
    lastWidth = window.innerWidth;
    if (play && play.instrument === "scope" && document.getElementById("rack")) renderRack();
  });
  // 拖拽落在投放区之外时，避免浏览器直接打开文件而丢失当前进度
  for (const type of ["dragover", "drop"]) window.addEventListener(type, (event) => event.preventDefault());

  showHome();
})();
