/* 应用入口：标签页切换与方案（内置 / 自定义 / 导入导出）管理。 */
(function (root) {
  'use strict';
  const LP = root.LP, UI = LP.ui, { el, store } = UI, $ = (id) => document.getElementById(id);
  const KEY = 'loopplay.presets.v1';
  let custom = store.get(KEY, []), view = 'bench';
  custom = Array.isArray(custom) ? custom.filter((p) => p && typeof p === 'object' && typeof p.name === 'string') : [];

  function listPresets(selected) {
    const group = (label, items) => el('optgroup', { label }, ...items);
    const kids = [group('内置示例', LP.presets.map((p) => el('option', { value: 'b:' + p.id }, p.data.name)))];
    if (custom.length) kids.push(group('自定义', custom.map((p, i) => el('option', { value: 'c:' + i }, p.name))));
    $('preset').replaceChildren(...kids);
    if (selected) $('preset').value = selected;
    $('preset-delete').disabled = !$('preset').value.startsWith('c:');
  }

  function find(id) { return id.startsWith('c:') ? custom[Number(id.slice(2))] : LP.presets.find((p) => 'b:' + p.id === id).data; }

  function note(text, cls) { $('preset-desc').textContent = text; $('preset-desc').className = 'hint ' + (cls || ''); }

  function load(id) {
    const p = find(id);
    try { UI.loopView.setConfig(p); note(p.description || ''); } catch (e) { note('方案无效：' + e.message, 'alarm-t'); }
    $('preset-delete').disabled = !id.startsWith('c:');
  }

  function current(name) { return Object.assign(UI.loopView.config(), { name }); }

  function addCustom(cfg, verb) {
    const i = custom.findIndex((p) => p.name === cfg.name);
    if (i >= 0) custom[i] = cfg; else custom.push(cfg);
    const ok = store.set(KEY, custom);
    listPresets('c:' + (i >= 0 ? i : custom.length - 1));
    note(verb + '“' + cfg.name + '”' + (ok ? '' : '（浏览器禁止本地存储，仅本次会话有效）'));
  }

  function save() {
    const name = $('preset-name').value.trim();
    if (!name) { note('请先填写方案名称', 'warn-t'); $('preset-name').focus(); return; }
    addCustom(current(name), '已保存');
    $('preset-name').value = '';
  }

  function importText(text) {
    try {
      const cfg = LP.schema.normalize(JSON.parse(text));
      UI.loopView.setConfig(cfg);
      addCustom(cfg, '已导入');
      return true;
    } catch (e) { note('导入失败：' + e.message, 'alarm-t'); return false; }
  }

  function exportJson() {
    const cfg = UI.loopView.config(), name = $('preset-name').value.trim() || cfg.name;
    cfg.name = name;
    UI.download('loopplay_' + name.replace(/[^\w\u4e00-\u9fff-]+/g, '_') + '.json', new Blob([JSON.stringify(cfg, null, 2)], { type: 'application/json' }));
  }

  function show(tab) {
    if (tab === view) return;
    if (view === 'challenge') UI.challengeView.leave();
    if (view === 'audio') UI.audioView.leave();
    view = tab;
    document.body.dataset.view = tab;
    for (const b of document.querySelectorAll('[data-tab]')) b.setAttribute('aria-selected', String(b.dataset.tab === tab));
    $('loop-view').hidden = tab === 'audio'; $('audio-view').hidden = tab !== 'audio'; $('frame').hidden = tab === 'audio';
    UI.loopView.setActive(tab !== 'audio');
    if (tab === 'challenge') UI.challengeView.enter();
    if (tab === 'audio') UI.audioView.enter();
  }

  UI.loopView.init(); UI.challengeView.init(); UI.audioView.init();
  if (/^(loop|loopplay)\./i.test(location.hostname)) {
    const link = $('portal-link');
    if (link) {
      link.href = `${location.protocol}//${location.hostname.replace(/^[^.]+\./, '')}${location.port ? `:${location.port}` : ''}/`;
      link.hidden = false;
    }
  }
  for (const b of document.querySelectorAll('[data-tab]')) b.addEventListener('click', () => show(b.dataset.tab));
  $('preset').addEventListener('change', (e) => load(e.target.value));
  $('preset-save').addEventListener('click', save);
  $('preset-export').addEventListener('click', exportJson);
  $('preset-import').addEventListener('click', () => $('preset-file').click());
  $('preset-file').addEventListener('change', async (e) => { const f = e.target.files[0]; if (f) importText(await f.text()); e.target.value = ''; });
  $('preset-delete').addEventListener('click', () => {
    custom.splice(Number($('preset').value.slice(2)), 1);
    store.set(KEY, custom); listPresets(); load($('preset').value);
  });
  listPresets(); load($('preset').value);

  UI.app = { show, importText };
})(window);
