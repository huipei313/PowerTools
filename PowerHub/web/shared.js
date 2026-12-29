// Loaded before each page script: DOM helpers and one request function that explains failures.
const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function portalUrl() {
  const host = window.location.hostname;
  const port = window.location.port ? `:${window.location.port}` : '';
  const parent = host.includes('.') ? host.replace(/^[^.]+\./, '') : host;
  return `${window.location.protocol}//${parent}${port}/`;
}

function initHeaderChrome() {
  const link = $('portal-link');
  if (link) link.href = portalUrl();

  const toggle = $('theme-toggle');
  if (!toggle) return;
  const root = document.documentElement;
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  const apply = (mode) => {
    if (mode === 'dark' || mode === 'light') {
      root.dataset.theme = mode;
    } else {
      delete root.dataset.theme;
    }
    const isDark = mode === 'dark' || (mode !== 'light' && media.matches);
    toggle.textContent = isDark ? '浅色模式' : '暗色模式';
    toggle.setAttribute('aria-pressed', String(isDark));
  };
  let saved = '';
  try {
    saved = localStorage.getItem('powerhub_theme') || '';
  } catch {
    saved = '';
  }
  apply(saved);
  toggle.addEventListener('click', () => {
    const isDark = root.dataset.theme === 'dark' || (!root.dataset.theme && media.matches);
    const next = isDark ? 'light' : 'dark';
    try {
      localStorage.setItem('powerhub_theme', next);
    } catch {
      // Ignore storage errors in private browsing.
    }
    apply(next);
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initHeaderChrome);
} else {
  initHeaderChrome();
}

// Browsers refuse to upload a file that was saved again after it was chosen.
async function changedFile(body) {
  if (!(body instanceof FormData)) return '';
  for (const value of body.values()) {
    if (!(value instanceof File) || !value.name) continue;
    try {
      await value.slice(0, 1).arrayBuffer();
    } catch {
      return value.name;
    }
  }
  return '';
}

async function api(url, options = {}) {
  let resp;
  try {
    resp = await fetch(url, { cache: 'no-store', ...options });
  } catch {
    const name = await changedFile(options.body);
    throw new Error(name
      ? `“${name}”在选择后被修改、移动或删除，请重新选择该文件再提交`
      : '无法连接 PowerHub，请确认服务仍在运行。如果外部登录已过期，请刷新页面重新登录');
  }
  // A tunnel or login page answers with HTML instead of JSON.
  const data = await resp.json().catch(() => null);
  if (resp.ok && data) return data;
  if (data?.error) throw new Error(data.error);
  if (resp.ok) throw new Error('收到的不是数据，登录可能已过期，请刷新页面');
  throw new Error(`HTTP ${resp.status}${resp.status >= 500 ? '，服务或隧道暂时不可用，请稍后重试' : ''}`);
}
