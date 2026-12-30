const LEVEL_LABELS = { red: '红', yellow: '黄', green: '绿', info: '未核查' };

function countBadges(counts = {}) {
  return el(
    'span',
    { className: 'badges' },
    ...['red', 'yellow', 'green', 'info'].map((lv) =>
      el('span', { className: `badge ${lv}`, textContent: `${LEVEL_LABELS[lv]} ${counts[lv] ?? 0}` }),
    ),
  );
}

function showResult(kind, title, children = []) {
  const box = $('result');
  box.className = `notice ${kind}`;
  box.replaceChildren(el('strong', { textContent: title }), ...children);
  box.hidden = false;
}

function renderHistory(reports, total) {
  const box = $('history');
  if (!reports.length) {
    box.replaceChildren(el('p', { className: 'muted', textContent: '还没有历史报告，可上传文件或点击“一键运行 MOCK 演示”。' }));
    return;
  }
  const head = el(
    'tr',
    {},
    el('th', { textContent: '时间' }),
    el('th', { textContent: '类型' }),
    el('th', { textContent: '对象' }),
    el('th', { textContent: '结论' }),
    el('th', { textContent: '统计' }),
    el('th', { textContent: '操作' }),
  );
  const rows = reports.map((r) => {
    const modeLabel = r.mode === 'diff' ? 'Diff 对比' : 'Check 体检';
    const note = r.note ? el('div', { className: 'muted', textContent: r.note }) : '';
    return el(
      'tr',
      {},
      el('td', { className: 'nowrap', textContent: (r.created_at || '').replace('T', ' ') }),
      el('td', { className: 'nowrap', textContent: modeLabel }),
      el('td', {}, el('div', { textContent: r.input || r.title }), note),
      el('td', {}, el('span', { className: `badge ${r.verdict_level || 'info'}`, textContent: LEVEL_LABELS[r.verdict_level] || '—' }), ' ', r.verdict_text || ''),
      el('td', {}, countBadges(r.counts)),
      el('td', { className: 'nowrap' }, el('a', { className: 'btn', href: r.report_url, target: '_blank', rel: 'noopener', textContent: '打开报告' })),
    );
  });
  box.replaceChildren(el('table', {}, el('thead', {}, head), el('tbody', {}, ...rows)));
  if (total > reports.length) {
    box.prepend(el('p', { className: 'muted', textContent: `共 ${total} 份报告，仅显示最近 ${reports.length} 份，其余仍保存在报告目录中。` }));
  }
}

async function loadReports() {
  try {
    const data = await api('/api/reports');
    renderHistory(data.reports || [], data.total);
  } catch (err) {
    $('history').replaceChildren(el('p', { className: 'muted', textContent: `加载失败：${err.message}` }));
  }
}

function setTab(tab) {
  document.querySelectorAll('[data-tab]').forEach((btn) => {
    btn.setAttribute('aria-selected', String(btn.dataset.tab === tab));
  });
  $('check-form').hidden = tab !== 'check';
  $('diff-form').hidden = tab !== 'diff';
  $('result').hidden = true;
}

async function submitForm(form, url) {
  const missing = [...form.querySelectorAll('input[type="file"][required]')].filter((inp) => !inp.files || !inp.files.length);
  if (missing.length) {
    const names = missing.map((inp) => form.querySelector(`label[for="${inp.id}"]`)?.textContent?.replace(/（必填）$/, '') || inp.name);
    showResult('err', `请先选择必填文件：${names.join('、')}`);
    missing[0].focus();
    return;
  }
  const btn = form.querySelector('button[type="submit"]');
  btn.disabled = true;
  showResult('info', '正在解析与检查，请稍候…');
  try {
    const data = await api(url, { method: 'POST', body: new FormData(form) });
    const cls = data.verdict_level === 'red' ? 'err' : data.verdict_level === 'green' ? 'ok' : 'warn';
    showResult(cls, data.verdict_text || '完成', [
      el('div', { style: 'margin-top:0.5rem' }, countBadges(data.counts)),
      el('div', { style: 'margin-top:0.6rem' }, el('a', { className: 'btn primary', href: data.report_url, target: '_blank', rel: 'noopener', textContent: '打开完整交互报告' })),
    ]);
    await loadReports();
  } catch (err) {
    showResult('err', `处理失败：${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

async function runDemo() {
  const btn = $('demo-btn');
  btn.disabled = true;
  showResult('info', '正在生成 MOCK 演示报告…');
  try {
    const data = await api('/api/demo', { method: 'POST' });
    const links = (data.reports || []).map((r) =>
      el('a', { className: 'btn', href: r.report_url, target: '_blank', rel: 'noopener', textContent: r.mode === 'diff' ? '查看 MOCK Diff 报告' : '查看 MOCK Check 报告' }),
    );
    showResult('ok', '已生成 2 份 MOCK 演示报告（非真实板卡）', [el('div', { className: 'row', style: 'margin-top:0.6rem' }, ...links)]);
    await loadReports();
  } catch (err) {
    showResult('err', `演示失败：${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

document.querySelectorAll('[data-tab]').forEach((btn) => {
  btn.addEventListener('click', () => setTab(btn.dataset.tab));
});
$('check-form').addEventListener('submit', (e) => {
  e.preventDefault();
  submitForm(e.currentTarget, '/api/check');
});
$('diff-form').addEventListener('submit', (e) => {
  e.preventDefault();
  submitForm(e.currentTarget, '/api/diff');
});
$('demo-btn').addEventListener('click', runDemo);
$('refresh').addEventListener('click', loadReports);
loadReports();
