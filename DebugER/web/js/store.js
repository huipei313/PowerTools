// 闯关进度与错题本，保存在 localStorage；浏览器禁用存储时退回到内存。
window.DebugER = window.DebugER || {};

DebugER.Store = (function () {
  "use strict";

  const KEY = "debuger.progress.v1";
  const empty = () => ({ cases: {}, muted: false });
  let persistent = true;
  let data = load();

  function isRecord(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
  }

  function isEntry(e) {
    const are = (type, ...values) => values.every((v) => typeof v === type);
    if (!isRecord(e) || !are("string", e.title, e.grade) || !are("number", e.attempts, e.best) || !are("boolean", e.passed)) return false;
    const w = e.wrong;
    return w === null || (isRecord(w) && are("string", w.picked, w.date) && are("number", w.count) && are("boolean", w.fixed, w.causeOk));
  }

  function today() {
    const now = new Date();
    return [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
  }

  // 另一个标签页可能刚写过存档，改动前先读回，否则会覆盖它的进度
  function refresh() {
    if (persistent) data = load();
  }

  function load() {
    let text = null;
    try {
      text = localStorage.getItem(KEY);
    } catch {
      persistent = false;
    }
    try {
      const saved = JSON.parse(text);
      if (isRecord(saved) && isRecord(saved.cases)) {
        const cases = Object.fromEntries(Object.entries(saved.cases).filter(([, entry]) => isEntry(entry)));
        return { cases, muted: saved.muted === true };
      }
    } catch {
      // 存档损坏时从空进度开始，下次保存会覆盖它
    }
    return empty();
  }

  function save() {
    try {
      localStorage.setItem(KEY, JSON.stringify(data));
    } catch {
      persistent = false;
    }
  }

  return {
    refresh,
    today,
    get persistent() {
      return persistent;
    },
    get muted() {
      return data.muted;
    },
    set muted(value) {
      refresh();
      data.muted = value;
      save();
    },
    get: (id) => (Object.hasOwn(data.cases, id) ? data.cases[id] : null),
    record(caseData, result) {
      refresh();
      const old = this.get(caseData.id) || { attempts: 0, best: 0, passed: false, wrong: null };
      const better = result.score > old.best || !old.grade;
      const entry = {
        title: caseData.title,
        attempts: old.attempts + 1,
        best: better ? result.score : old.best,
        grade: better ? result.grade : old.grade,
        passed: old.passed || result.passed,
        wrong: old.wrong,
      };
      if (!result.flawless) {
        const picked = caseData.options.causes.find((o) => o.id === result.cause);
        entry.wrong = {
          count: (old.wrong ? old.wrong.count : 0) + 1,
          date: today(),
          picked: picked.text,
          causeOk: result.causeOk,
          fixed: false,
        };
      } else if (old.wrong) {
        entry.wrong = { ...old.wrong, fixed: true };
      }
      data.cases[caseData.id] = entry;
      save();
    },
    wrongbook: () =>
      Object.entries(data.cases)
        .filter(([, e]) => e.wrong)
        .map(([id, e]) => ({ id, title: e.title, ...e.wrong }))
        .sort((a, b) => a.fixed - b.fixed),
    reset() {
      data = { ...empty(), muted: data.muted };
      save();
    },
  };
})();
