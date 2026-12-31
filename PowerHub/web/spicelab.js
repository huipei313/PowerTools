let pollTimer = 0;
let trackedJobId = '';

function showStatus(cls, text) {
  const box = $('status-box');
  box.className = `notice ${cls}`;
  box.textContent = text;
  box.hidden = false;
}

const JOB_LABELS = { queued: '排队中', running: '运行中', done: '已完成', no_result: '无有效结果', cancelled: '已取消', error: '失败' };
const JOB_CLASS = { queued: 'warn', running: 'accent', done: 'ok', no_result: 'err', cancelled: 'warn', error: 'err' };

function formatTime(iso) {
  if (!iso) return '—';
  return String(iso).replace('T', ' ').replace(/\+\d{2}:\d{2}$/, '');
}

async function cancelJob(button, jobId, label) {
  button.disabled = true;
  showStatus('info', `正在取消：${label}…`);
  try {
    await api('/api/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_id: jobId }),
    });
    showStatus('ok', `已请求取消：${label}`);
    await refreshJobs();
  } catch (err) {
    showStatus('err', `取消失败：${err.message}`);
    button.disabled = false;
  }
}

async function runAction(button, url, payload, label) {
  button.disabled = true;
  showStatus('info', `正在${label}…`);
  try {
    const data = await api(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (url === '/api/check') {
      const w = (data.experiment.warnings || []).length;
      showStatus('ok', `配置有效：${data.experiment.name}（${data.experiment.analyses.join(', ')}${w ? `，${w} 条警告` : ''}）`);
    } else {
      trackedJobId = data.job.id || '';
      showStatus('ok', `${data.duplicate ? '相同任务已在队列中' : '已入队'}：${data.job.name} · ${data.job.mode_title}`);
      await refreshJobs();
    }
  } catch (err) {
    showStatus('err', `${label}失败：${err.message}`);
  } finally {
    button.disabled = false;
  }
}

function renderExperiments(data) {
  const badge = $('lt-badge');
  if (data.ltspice_available) {
    badge.className = 'badge ok';
    badge.textContent = 'LTspice 可用';
    badge.title = data.ltspice_note || '';
  } else {
    badge.className = 'badge warn';
    badge.textContent = '未检测到 LTspice（仅浏览报告）';
    badge.title = data.ltspice_note || '';
  }

  const exps = data.experiments || [];
  if (!exps.length) {
    $('experiments').replaceChildren(el('p', { className: 'muted', textContent: '未发现可运行的实验目录。' }));
    return;
  }
  const canRun = data.allow_run && data.ltspice_available;
  const cards = exps.map((exp) => {
    const buttons = [
      el('button', { className: 'btn', type: 'button', textContent: '校验配置', onclick: (e) => runAction(e.currentTarget, '/api/check', { experiment_id: exp.id }, '校验配置') }),
    ];
    for (const mode of exp.modes || []) {
      const modeTitle = exp.mode_labels?.[mode] || mode;
      buttons.push(
        el('button', {
          className: 'btn primary',
          type: 'button',
          disabled: !canRun || Boolean(exp.error),
          textContent: `运行 ${modeTitle}`,
          title: canRun ? `串行排队运行 ${modeTitle}（${mode}）` : '当前不可在线运行（需要 allow_run 与本机 LTspice）',
          onclick: (e) => runAction(e.currentTarget, '/api/run', { experiment_id: exp.id, mode }, `排队运行 ${modeTitle}`),
        }),
      );
    }
    return el(
      'article',
      { className: 'card' },
      el('div', { className: 'card-head' }, el('h3', { className: 'card-title', textContent: exp.name }), el('code', { textContent: exp.id })),
      exp.error
        ? el('p', { className: 'notice err', textContent: exp.error })
        : el('div', { className: 'card-meta' }, el('span', { textContent: `网表：${exp.netlist}` }), el('span', { textContent: (exp.analyses || []).join(' ') }), el('span', { textContent: exp.parallel_safe ? '单任务内 AC 可并发' : '瞬态串行' })),
      el('div', { className: 'card-actions' }, ...buttons),
    );
  });
  $('experiments').replaceChildren(...cards);
}

function renderReports(reports) {
  if (!reports.length) {
    $('reports').replaceChildren(el('p', { className: 'muted', textContent: '暂无已生成的 SpiceLab 报告。' }));
    return;
  }
  const cards = reports.map((r) => {
    const actions = [
      el('a', { className: 'btn primary', href: r.view_url, target: '_blank', rel: 'noopener', textContent: '打开交互报告' }),
    ];
    if (r.csv_url) actions.push(el('a', { className: 'btn', href: r.csv_url, textContent: 'CSV' }));
    if (r.json_url) actions.push(el('a', { className: 'btn', href: r.json_url, target: '_blank', rel: 'noopener', textContent: 'JSON' }));
    return el(
      'article',
      { className: 'card' },
      el('div', { className: 'card-head' }, el('div', {}, el('h3', { className: 'card-title', textContent: r.name }), el('p', { className: 'card-sub', textContent: r.mode_title })), el('span', { className: 'badge accent', textContent: r.source })),
      el('div', { className: 'card-meta' }, el('span', { textContent: `仿真 ${r.total} 次 · 通过 ${r.pass_count} · 异常 ${r.error_count}` }), el('span', { textContent: formatTime(r.generated) }), el('span', { textContent: `来源：${r.source_label || '—'}` })),
      el('div', { className: 'card-actions' }, ...actions),
    );
  });
  $('reports').replaceChildren(...cards);
}

async function loadJobs() {
  const data = await api('/api/jobs');
  const jobs = data.jobs || [];
  $('jobs-panel').hidden = jobs.length === 0;
  if (!jobs.length) return false;
  const head = el('tr', {}, el('th', { textContent: '实验 / 模式' }), el('th', { textContent: '状态' }), el('th', { textContent: '说明' }), el('th', { textContent: '操作' }));
  const rows = jobs.map((j) => {
    let detail = j.error || '';
    if (!detail) {
      if (j.stats) detail = `${j.stats.source}：${j.stats.total} 次，异常 ${j.stats.errors}`;
      else if (j.status === 'running') detail = `${j.cancelling ? '正在中止当前仿真…' : '运行中'}（入队时间 ${formatTime(j.queued_at)}，每 2 秒自动刷新）`;
      else detail = `入队时间 ${formatTime(j.queued_at)}`;
    }
    let actionCell = '—';
    if (j.report_url) {
      actionCell = el('a', { className: 'btn', href: j.report_url, target: '_blank', rel: 'noopener', textContent: '查看报告' });
    } else if (j.status === 'queued' || j.status === 'running') {
      actionCell = el('button', {
        className: 'btn',
        type: 'button',
        disabled: Boolean(j.cancelling),
        textContent: j.cancelling ? '取消中…' : '取消',
        onclick: (e) => cancelJob(e.currentTarget, j.id, `${j.name} · ${j.mode_title}`),
      });
    }
    return el(
      'tr',
      {},
      el('td', { textContent: `${j.name} · ${j.mode_title}` }),
      el('td', { className: 'nowrap' }, el('span', { className: `badge ${JOB_CLASS[j.status] || ''}`, textContent: JOB_LABELS[j.status] || j.status })),
      el('td', { textContent: detail }),
      el('td', { className: 'nowrap' }, actionCell),
    );
  });
  $('jobs').replaceChildren(el('table', {}, el('thead', {}, head), el('tbody', {}, ...rows)));
  if (trackedJobId) {
    const tracked = jobs.find((j) => j.id === trackedJobId);
    if (tracked && tracked.status !== 'queued' && tracked.status !== 'running') {
      if (tracked.status === 'done') {
        showStatus('ok', `仿真已完成：${tracked.name} · ${tracked.mode_title}（共 ${tracked.stats?.total ?? 0} 次，可在下方打开报告）`);
      } else {
        showStatus('err', `仿真结束（${JOB_LABELS[tracked.status] || tracked.status}）：${tracked.name} · ${tracked.mode_title}${tracked.error ? ` — ${tracked.error}` : ''}`);
      }
      trackedJobId = '';
    }
  }
  return jobs.some((j) => j.status === 'queued' || j.status === 'running');
}

let refreshing = false;
let refreshRequested = false;
let needCatalog = true;

async function refreshJobs() {
  clearTimeout(pollTimer);
  if (document.hidden) return;
  if (refreshing) {
    refreshRequested = true;
    return;
  }
  refreshing = true;
  let retry = false;
  try {
    const catalog = needCatalog;
    needCatalog = false;
    if (catalog) renderExperiments(await api('/api/experiments'));
    retry = await loadJobs();
    if (catalog || !retry) renderReports((await api('/api/reports')).reports || []);
    $('sync-warning').hidden = true;
  } catch (err) {
    $('sync-warning').textContent = `状态更新失败，将自动重试：${err.message}`;
    $('sync-warning').hidden = false;
    retry = needCatalog = true;
  } finally {
    refreshing = false;
    if (!document.hidden && (retry || refreshRequested)) {
      pollTimer = setTimeout(refreshJobs, refreshRequested ? 0 : 2000);
    }
    refreshRequested = false;
  }
}

function refreshAll() {
  needCatalog = true;
  refreshJobs();
}

$('refresh').addEventListener('click', refreshAll);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearTimeout(pollTimer);
  else refreshAll();
});
refreshAll();
