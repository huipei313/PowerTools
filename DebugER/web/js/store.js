// 闯关进度与错题本，保存在 localStorage；浏览器禁用存储时退回到内存。
window.DebugER = window.DebugER || {};

DebugER.Store = (function () {
  "use strict";

  const KEY = "debuger.progress.v1";
  const empty = () => ({ cases: {}, muted: false });
  let persistent = true;
  let data = load();

  function load() {
    try {
      const saved = JSON.parse(localStorage.getItem(KEY));
      if (saved && typeof saved.cases === "object" && saved.cases) return { ...empty(), ...saved };
    } catch {
      persistent = false;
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
    get persistent() {
      return persistent;
    },
    get muted() {
      return data.muted;
    },
    set muted(value) {
      data.muted = value;
      save();
    },
    get: (id) => data.cases[id] || null,
    record(caseData, result) {
      const old = data.cases[caseData.id] || { attempts: 0, best: 0, passed: false, wrong: null };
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
          date: new Date().toISOString().slice(0, 10),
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
