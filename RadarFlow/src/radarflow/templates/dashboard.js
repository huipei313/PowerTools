"use strict";
(() => {
  const { result, labels } = JSON.parse(document.getElementById("data").textContent);
  const byId = (id) => document.getElementById(id);
  const isEntity = result.mode === "entity_audit";
  const storageKey = `radarflow:v1:${result.data_kind}:${result.topic.id}`;

  // Every string reaches the page as a text node, never as markup.
  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(props)) {
      if (name === "class") node.className = value;
      else node.setAttribute(name, value);
    }
    node.append(...children.filter((c) => c !== null && c !== ""));
    return node;
  }

  function link(url, text) {
    if (!/^https?:\/\//i.test(url)) return document.createTextNode(text || url);
    return el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text || url);
  }

  function readFollowed() {
    const saved = JSON.parse(localStorage.getItem(storageKey) || "{}");
    return saved && typeof saved === "object" && !Array.isArray(saved) ? saved : {};
  }

  let followed = {};
  function notify(message) {
    byId("notice").textContent = message;
    byId("notice").hidden = !message;
  }
  try {
    followed = readFollowed();
  } catch {
    notify("无法读取已保存的跟进状态，本次勾选可能不会保留。");
  }

  function setFollowed(id, on) {
    try {
      followed = readFollowed();
    } catch { /* keep the in-memory state */ }
    if (on) followed[id] = true;
    else delete followed[id];
    try {
      localStorage.setItem(storageKey, JSON.stringify(followed));
      notify("");
    } catch {
      notify("浏览器禁止本地存储，跟进状态不会在关闭页面后保留。");
    }
  }

  const isFollowed = (id) => Object.hasOwn(followed, id);

  function followBox(id, name) {
    const box = el("input", { type: "checkbox", "aria-label": `已跟进：${name}` });
    box.checked = isFollowed(id);
    box.addEventListener("change", () => {
      setFollowed(id, box.checked);
      apply();
    });
    return el("label", { class: "follow" }, box, "已跟进");
  }

  function sourceItem(source) {
    return el("li", {}, link(source.url, source.title || source.url),
      source.quote ? el("span", {}, " ", el("q", {}, source.quote)) : null,
      source.accessed_at ? el("span", { class: "meta" }, ` 访问于 ${source.accessed_at}`) : null);
  }

  function evidence(field, cell) {
    const node = el("li", {}, el("strong", {}, field.label));
    for (const c of cell.candidates) {
      const list = el("ul", {}, ...c.sources.map(sourceItem));
      if (!c.sources.length) list.append(el("li", {}, "无可靠来源"));
      list.append(...c.notes.map((n) => el("li", { class: "meta" }, n)));
      node.append(el("div", {}, `「${c.value}」 `,
        el("span", { class: "meta" }, `${labels.state[c.state]} · 提交者 ${c.agents.join("、")}`), list));
    }
    if (!cell.candidates.length) node.append(el("div", { class: "meta" }, "没有采集到候选值"));
    return node;
  }

  function entityItem(entity) {
    const cells = result.fields.map((f) => [f, entity.fields[f.key]]);
    const done = cells.filter(([, c]) => c.status === "verified").length;
    const gauge = el("div", { class: "gauge", role: "img", "aria-label": `已核验 ${done} / ${cells.length} 个字段` },
      ...cells.map(([f, c]) => el("span", {
        class: c.status, title: `${f.label}：${c.status === "verified" ? "已核验" : "待核对"}`,
      })));
    const fields = el("dl", { class: "fields" }, ...cells.map(([f, c]) => {
      const ok = c.status === "verified";
      return el("div", {}, el("dt", {}, f.label),
        el("dd", { class: c.status }, ok && f.type === "url" ? link(c.value) : c.value,
          ok ? null : el("span", { class: "why" }, c.reasons.join("；"))));
    }));
    const node = el("article", { class: "item" },
      el("div", { class: "item-head" }, el("h2", {}, entity.name),
        el("span", { class: `status ${entity.status}` }, labels.status[entity.status]),
        el("span", { class: "meta" }, [`优先级 ${entity.priority}`, ...entity.tags].join(" · ")),
        followBox(entity.id, entity.name)),
      entity.note ? el("p", { class: "meta" }, entity.note) : null,
      gauge, fields,
      el("details", {}, el("summary", {}, "来源与候选值"),
        el("ul", { class: "evidence" }, ...cells.map(([f, c]) => evidence(f, c)))));
    const text = [entity.name, entity.note, ...entity.tags,
      ...cells.flatMap(([f, c]) => [f.label, c.value, ...c.candidates.map((x) => x.value)])];
    return { id: entity.id, node, text, status: entity.status, priority: entity.priority };
  }

  function cardItem(card) {
    const [title, summary] = card.lines;
    const node = el("article", { class: "item card" },
      el("div", { class: "item-head" }, el("h2", {}, title),
        el("span", { class: "meta" }, `${card.source} · ${card.published_at}`), followBox(card.key, card.title)),
      el("p", {}, summary), el("p", {}, link(card.url)));
    return { id: card.key, node, text: [title, summary, card.source, ...card.tags], tag: card.tags, source: card.source };
  }

  const items = isEntity ? result.entities.map(entityItem) : result.cards.map(cardItem);

  function select(label, options) {
    const node = el("select", { "aria-label": label }, el("option", { value: "" }, `${label}：全部`),
      ...options.map(([value, text]) => el("option", { value }, text)));
    node.addEventListener("change", apply);
    return node;
  }
  const same = (values) => [...new Set(values)].map((v) => [v, v]);
  const search = el("input", { type: "search", placeholder: "搜索名称、标签或内容", "aria-label": "关键词" });
  search.addEventListener("input", apply);
  const selects = isEntity
    ? { status: select("核验状态", Object.entries(labels.status)), priority: select("优先级", same(result.priorities)) }
    : { tag: select("标签", same(result.cards.flatMap((c) => c.tags))),
        source: select("关注源", same(result.cards.map((c) => c.source))) };
  const follow = select("跟进状态", [["no", "未跟进"], ["yes", "已跟进"]]);
  const reset = el("button", { type: "button" }, "清除筛选");
  reset.addEventListener("click", () => {
    for (const control of [search, follow, ...Object.values(selects)]) control.value = "";
    apply();
  });
  const count = el("output");
  const empty = el("p", { class: "empty" },
    items.length ? "没有符合筛选条件的条目，可点“清除筛选”恢复。" : "本期没有符合条件的新条目。");

  function apply() {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const item of items) {
      const text = item.text.join("\n").toLowerCase();
      const on = isFollowed(item.id);
      const visible = words.every((w) => text.includes(w))
        && Object.entries(selects).every(([key, s]) => !s.value || [item[key]].flat().includes(s.value))
        && (!follow.value || (follow.value === "yes") === on);
      item.node.hidden = !visible;
      item.node.classList.toggle("followed", on);
      if (visible) shown += 1;
    }
    count.textContent = `显示 ${shown} / ${items.length}`;
    empty.hidden = shown > 0;
  }

  byId("title").textContent = result.topic.title;
  byId("description").textContent = result.topic.description;
  byId("provenance").append(el("strong", {}, labels.data), ` · 生成于 ${result.generated_at}`);
  byId("provenance").classList.toggle("mock", result.data_kind === "mock");
  const s = result.summary;
  const tally = isEntity
    ? [["实体", s.entities], ["已核验字段", s.verified], ["待核对字段", s.pending], ["取值冲突", s.conflicts]]
    : [["候选", s.candidates], ["入选", s.cards], ["过滤", s.dropped]];
  byId("tally").append(...tally.map(([k, v]) => el("div", {}, el("dt", {}, k), el("dd", {}, String(v)))));
  byId("filters").append(search, ...Object.values(selects), follow, reset, count);
  byId("list").append(...items.map((i) => i.node), empty);

  const entries = isEntity
    ? result.log.map((e) => [[e.entity_name, e.field_label].filter(Boolean).join(" / "), e.message, e.agent])
    : [...result.dropped.map((d) => [d.reason, d.title, d.detail]),
        ...result.ignored_audits.map((m) => ["审核无效", m, ""])];
  const log = byId("log");
  log.querySelector("summary").textContent = `${isEntity ? "冲突与差异日志" : "过滤日志"}（${entries.length}）`;
  log.querySelector("ul").append(...entries.map(([head, body, tail]) =>
    el("li", {}, head ? `${head}：` : "", body, tail ? el("span", { class: "meta" }, `（${tail}）`) : null)));
  apply();
})();
