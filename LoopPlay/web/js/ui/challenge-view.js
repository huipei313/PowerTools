/* 闯关界面：生成关卡、提交判定、本地统计。目标达成与否只在提交后揭示，不提供自动求解。 */
(function (root) {
  'use strict';
  const LP = root.LP, UI = LP.ui, { el, si, store } = UI, Ch = LP.challenge;
  const $ = (id) => document.getElementById(id), KEY = 'loopplay.stats.v1';
  const st = { level: LP.levels[0], game: null, attempts: 0, t0: 0, done: false };
  let stats = store.get(KEY, Ch.emptyStats());

  function save(ev) { stats = Ch.record(stats, ev); store.set(KEY, stats); showStats(); }

  function showStats() {
    const rate = stats.submits ? Math.round(100 * stats.wins / stats.submits) : 0;
    const l = stats.levels[st.level.id];
    $('stats').textContent = '本机统计：生成 ' + stats.played + ' 关，通关 ' + stats.wins + '，提交命中率 ' + rate + '%，当前连胜 ' + stats.streak + '，最高连胜 ' + stats.bestStreak + '，总分 ' + stats.total
      + (l && l.wins ? '。' + st.level.name + '最高 ' + l.best + ' 分，最快 ' + Math.round(l.bestTime) + ' s' : '');
  }

  function fmt(i, v) {
    if (v === null || v === undefined) return '无';
    if (typeof v === 'string') return v;
    if (i.unit === 'Hz' || i.unit === 'V') return si(v, 3, i.unit);
    return isFinite(v) ? v.toFixed(i.unit ? 1 : 2) + i.unit : '∞';
  }

  function goalText(i) {
    if (i.id === 'stable') return '稳定';
    if (i.id === 'fc') return si(i.target[0], 3, 'Hz') + ' – ' + si(i.target[1], 3, 'Hz');
    return (i.id === 'rhpz' || i.id === 'peak' ? '≤ ' : '≥ ') + fmt(i, i.target);
  }

  function showGoals(result) {
    const a = UI.loopView.analysis(), r = result || (a && Ch.judge(a, st.game.goals));
    if (!r) return;
    $('goals').replaceChildren(...r.items.map((i) => el('li', result ? { class: i.ok ? 'ok-t' : 'alarm-t' } : {},
      i.label + ' ', el('b', {}, goalText(i)), result ? '（本次 ' + fmt(i, i.value) + (i.ok ? '，达标）' : '，未达标）') : '')));
  }

  function status(text, cls) { $('ch-status').textContent = text; $('ch-status').className = cls || ''; }

  function start() {
    const raw = $('seed').value.trim(), seed = /^\d+$/.test(raw) ? Number(raw) % 4294967296 : Math.floor(Math.random() * 1e9);
    try { st.game = Ch.generate(st.level, seed); } catch (e) { status(e.message, 'alarm-t'); return; }
    st.attempts = 0; st.done = false; st.t0 = Date.now();
    UI.loopView.setConfig(st.game.config);
    UI.loopView.setLocked(true);
    UI.loopView.setGoals(st.game.goals);
    showGoals(); buttons();
    status(st.game.title + '，种子 ' + seed + '。工况已锁定，请手动调节补偿器。');
    save({ type: 'start', level: st.level.id });
  }

  function submit() {
    const a = UI.loopView.analysis();
    if (!a) { status('当前参数无法计算，请先修正', 'alarm-t'); return; }
    st.attempts++;
    const r = Ch.judge(a, st.game.goals), secs = (Date.now() - st.t0) / 1000;
    showGoals(r);
    save({ type: 'submit', level: st.level.id });
    if (r.pass) {
      const pts = Ch.score(st.level, st.attempts, a, st.game.goals);
      st.done = true;
      save({ type: 'win', level: st.level.id, score: pts, seconds: secs });
      status('通关，得 ' + pts + ' 分（提交 ' + st.attempts + ' 次，用时 ' + Math.round(secs) + ' s）', 'ok-t');
    } else status('第 ' + st.attempts + ' 次提交未达标，继续调节', 'warn-t');
    buttons();
  }

  function giveup() { st.done = true; save({ type: 'giveup', level: st.level.id }); status('已放弃本关，连胜清零'); buttons(); }

  function buttons() { const play = !!st.game && !st.done; $('ch-submit').disabled = !play; $('ch-giveup').disabled = !play; }

  let bench = null;
  function enter() {
    bench = UI.loopView.config();
    $('challenge-box').hidden = false; $('preset-box').hidden = true;
    if (st.game) { UI.loopView.setConfig(st.saved || st.game.config); UI.loopView.setLocked(true); UI.loopView.setGoals(st.game.goals); }
    showStats();
  }

  function leave() {
    if (st.game) st.saved = UI.loopView.config();
    $('challenge-box').hidden = true; $('preset-box').hidden = false;
    UI.loopView.setLocked(false); UI.loopView.setGoals(null);
    if (bench) UI.loopView.setConfig(bench);
  }

  function init() {
    UI.segment($('levels'), LP.levels.map((l) => [l.id, l.name]), (id) => {
      st.level = LP.levels.find((l) => l.id === id);
      status(st.level.desc + (st.game && !st.done ? '。点击“生成新关卡”后生效' : '')); showStats();
    })(st.level.id);
    status(st.level.desc);
    $('ch-new').addEventListener('click', () => { st.saved = null; start(); });
    $('ch-submit').addEventListener('click', submit);
    $('ch-giveup').addEventListener('click', giveup);
    buttons();
  }

  UI.challengeView = { init, enter, leave };
})(window);
