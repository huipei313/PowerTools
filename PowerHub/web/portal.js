let updatedAt = '';

function statusPill(tool) {
  const st = tool.status || {};
  if (!st.enabled) return el('span', { className: 'badge', textContent: '已禁用' });
  if (st.ready) return el('span', { className: 'badge ok', textContent: '在线' });
  return el('span', { className: 'badge err', textContent: '未就绪', title: st.error || '' });
}

function detailText(tool) {
  const st = tool.status || {};
  if (!st.ready) return st.error || '';
  switch (tool.key) {
    case 'bomguard':
      return `历史报告 ${st.report_count ?? 0} 份`;
    case 'benchlog':
      return `${st.project_name || '默认计划'} · 归档 ${st.record_count ?? 0} 条${st.mock_demo ? '（MOCK）' : ''}`;
    case 'virtualplant':
      return `预设 ${st.preset_title || st.preset || ''} · 在线客户端 ${st.clients ?? 0}`;
    case 'radarflow':
      return `可浏览主题 ${st.topic_count ?? 0} 个`;
    case 'spicelab':
      return `报告 ${st.report_count ?? 0} 份 · 实验 ${st.experiment_count ?? 0} 个 · LTspice ${st.ltspice_available ? '可用' : '未检测到'}`;
    default:
      return '纯浏览器端运行';
  }
}

function renderCard(tool) {
  const st = tool.status || {};
  const openBtn = st.ready
    ? el('a', { className: 'btn primary', href: tool.url, target: '_blank', rel: 'noopener', textContent: `打开 ${tool.title}` })
    : el('button', { className: 'btn', disabled: true, textContent: '暂不可用' });
  const hostText = tool.url.replace(/^https?:\/\//, '').replace(/\/$/, '');
  return el(
    'article',
    { className: 'card' },
    el(
      'div',
      { className: 'card-head' },
      el('div', {}, el('h2', { className: 'card-title', textContent: tool.title }), el('p', { className: 'card-sub', textContent: tool.subtitle })),
      statusPill(tool),
    ),
    el('div', { className: 'badges' }, el('span', { className: 'badge accent', textContent: tool.badge })),
    el('p', { className: 'card-desc', textContent: tool.description }),
    el('div', { className: 'card-meta' }, el('code', { textContent: hostText }), el('span', { textContent: detailText(tool) })),
    el('div', { className: 'card-actions' }, openBtn),
  );
}

let loadingStatus = false;

async function loadStatus() {
  if (loadingStatus) return;
  loadingStatus = true;
  const errBox = $('error');
  const btn = $('refresh');
  const ts = $('updated-at');
  errBox.hidden = true;
  if (btn) {
    btn.disabled = true;
    btn.textContent = '刷新中…';
  }
  try {
    const data = await api('/api/status');
    $('host-badge').textContent = `${data.scheme}://${data.host}`;
    $('remote-hint').hidden = !data.remote_hint;
    $('tools').replaceChildren(...data.tools.map(renderCard));
    updatedAt = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    if (ts) ts.textContent = `已更新 ${updatedAt}`;
  } catch (err) {
    const stale = updatedAt ? `。下方是 ${updatedAt} 获取的状态，可能已过时` : '';
    errBox.textContent = `无法获取服务状态：${err.message}${stale}`;
    errBox.hidden = false;
  } finally {
    loadingStatus = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = '刷新状态';
    }
  }
}

const guide = $('onboarding-guide');
if (guide) {
  try {
    const saved = localStorage.getItem('powerhub.onboardingOpen');
    guide.open = saved === null ? true : saved === '1';
    guide.addEventListener('toggle', () => {
      try { localStorage.setItem('powerhub.onboardingOpen', guide.open ? '1' : '0'); } catch (_) {}
    });
  } catch (_) {
    guide.open = true;
  }
}

$('refresh').addEventListener('click', loadStatus);
loadStatus();
