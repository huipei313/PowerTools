function showStatus(cls, text, extra = [], targetId = 'status-box') {
  const box = $(targetId);
  if (!box) return;
  box.className = `notice ${cls}`;
  box.replaceChildren(el('span', { textContent: text }), ...extra);
  box.hidden = false;
}

function summaryText(topic) {
  const s = topic.summary || {};
  if (topic.mode === 'entity_audit') {
    return `实体 ${s.entities ?? 0} · 已核验 ${s.verified ?? 0} · 待核对 ${s.pending ?? 0} · 冲突 ${s.conflicts ?? 0}`;
  }
  if (topic.mode === 'daily_radar') {
    return `候选 ${s.candidates ?? 0} · 入选 ${s.cards ?? 0} · 过滤 ${s.dropped ?? 0}`;
  }
  return '';
}

function renderTopics(topics) {
  if (!topics.length) {
    $('topics').replaceChildren(el('p', { className: 'muted', textContent: '暂无已生成的看板，可点击右上角“渲染示例主题”或上传 JSON。' }));
    return;
  }
  const cards = topics.map((t) => {
    const isMock = t.data_kind === 'mock';
    const actions = [
      el('a', { className: 'btn primary', href: t.view_url, target: '_blank', rel: 'noopener', textContent: '打开交互看板' }),
    ];
    if (t.markdown_url) {
      actions.push(el('a', { className: 'btn', href: t.markdown_url, target: '_blank', rel: 'noopener', textContent: 'Markdown' }));
    }
    if (t.json_url) {
      actions.push(el('a', { className: 'btn', href: t.json_url, target: '_blank', rel: 'noopener', textContent: 'JSON' }));
    }
    return el(
      'article',
      { className: 'card' },
      el('div', { className: 'card-head' }, el('h3', { className: 'card-title', textContent: t.title || t.topic_id })),
      el('div', { className: 'badges' }, el('span', { className: `badge ${isMock ? 'warn' : 'accent'}`, textContent: t.data_label || t.data_kind })),
      el('div', { className: 'card-meta' }, el('code', { textContent: t.topic_id }), el('span', { textContent: t.generated_at || '—' }), el('span', { textContent: `来源：${t.source_label || '—'}` })),
      el('p', { className: 'card-desc', textContent: summaryText(t) }),
      el('div', { className: 'card-actions' }, ...actions),
    );
  });
  $('topics').replaceChildren(...cards);
}

async function loadTopics() {
  try {
    const data = await api('/api/topics');
    renderTopics(data.topics || []);
  } catch (err) {
    $('topics').replaceChildren(el('p', { className: 'muted', textContent: `加载失败：${err.message}` }));
  }
}

$('render-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const missing = [...form.querySelectorAll('input[type="file"][required]')].filter((inp) => !inp.files || !inp.files.length);
  if (missing.length) {
    const names = missing.map((inp) => form.querySelector(`label[for="${inp.id}"]`)?.textContent?.replace(/（.*?）$/, '') || inp.name);
    showStatus('err', `请先选择必填文件：${names.join('、')}`, [], 'form-status');
    missing[0].focus();
    return;
  }
  const btn = form.querySelector('button[type="submit"]');
  btn.disabled = true;
  showStatus('info', '正在校验并渲染看板…', [], 'form-status');
  try {
    const data = await api('/api/render', { method: 'POST', body: new FormData(form) });
    showStatus('ok', `已生成看板：${data.title}（${data.data_label}）`, [
      el('div', { style: 'margin-top:0.5rem' }, el('a', { className: 'btn primary', href: data.view_url, target: '_blank', rel: 'noopener', textContent: '立即打开' })),
    ], 'form-status');
    await loadTopics();
  } catch (err) {
    showStatus('err', `渲染失败：${err.message}`, [], 'form-status');
  } finally {
    btn.disabled = false;
  }
});

$('demo-btn').addEventListener('click', async () => {
  const btn = $('demo-btn');
  btn.disabled = true;
  showStatus('info', '正在渲染示例主题（合成数据）…');
  try {
    const data = await api('/api/demo', { method: 'POST' });
    showStatus('ok', `已渲染 ${(data.rendered || []).length} 个示例看板（合成数据，非联网真实采集；按示例固定时间 2026-01-10 08:00 渲染）`);
    await loadTopics();
  } catch (err) {
    showStatus('err', `渲染示例失败：${err.message}`);
  } finally {
    btn.disabled = false;
  }
});

$('refresh').addEventListener('click', loadTopics);
loadTopics();
