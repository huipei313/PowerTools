const $ = id => document.getElementById(id);

let plan;
let images = [];
let previewTimer;
let previewSequence = 0;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function today() {
  const now = new Date();
  return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function format(value) {
  return value === null || value === undefined ? '—' : String(Number(value.toPrecision(6)));
}

function signed(value, suffix = '') {
  return value === null ? '—' : (value > 0 ? '+' : '') + Number(value.toPrecision(4)) + suffix;
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw Object.assign(new Error('连接中断'), {network: true});
  }
  const data = await response.json().catch(() => ({error: `服务器返回 ${response.status}`}));
  if (!response.ok) throw Object.assign(new Error(data.error), {details: data.details});
  return data;
}

function showMessage(target, isError, ...children) {
  target.className = isError ? 'message error' : 'message';
  target.replaceChildren(...children);
  target.hidden = false;
}

function showError(target, error) {
  const details = (error.details || []).map(text => el('li', {textContent: text}));
  showMessage(target, true, el('p', {textContent: error.message}), el('ul', {}, ...details));
}

function choice(type, name, value, label, checked = false) {
  return el('label', {}, el('input', {type, name, value, checked}), el('span', {textContent: label}));
}

function selected(name) {
  return [...document.querySelectorAll(`input[name="${name}"]:checked`)].map(input => input.value);
}

function fieldRow(field) {
  const id = `field-${field.key}`;
  let input;
  if (field.type === 'choice') {
    input = el('select', {id}, el('option', {value: '', textContent: '未选择'}),
      ...field.choices.map(value => el('option', {value, textContent: value})));
  } else {
    input = el('input', {id, type: 'text', autocomplete: 'off', inputMode: field.type === 'number' ? 'decimal' : 'text'});
  }
  input.dataset.key = field.key;
  const control = el('div', {className: 'control'}, input);
  if (field.type === 'number' && field.may_be_negative) {
    // iOS decimal keypads have no minus key.
    const sign = el('button', {type: 'button', className: 'sign', textContent: '±', ariaLabel: `切换${field.label}的正负号`});
    sign.addEventListener('click', () => {
      input.value = input.value.startsWith('-') ? input.value.slice(1) : '-' + input.value;
      schedulePreview();
    });
    control.append(sign);
  }
  if (field.unit) control.append(el('span', {className: 'unit', textContent: field.unit}));
  const hint = [field.range && `合理范围 ${field.range}`, field.hint].filter(Boolean).join('；');
  return el('div', {className: 'field'},
    el('label', {htmlFor: id, textContent: field.label + (field.required ? '（必填）' : '')}),
    control,
    el('p', {className: 'hint', textContent: hint, hidden: !hint}),
    el('p', {className: 'field-error', id: `error-${field.key}`, hidden: true}));
}

function readings() {
  return Object.fromEntries([...document.querySelectorAll('[data-key]')]
    .filter(input => input.value.trim()).map(input => [input.dataset.key, input.value]));
}

function payload() {
  const extra = $('extra-tags').value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean);
  return {
    condition: selected('condition')[0] || '',
    source_type: selected('source_type')[0] || '',
    readings: readings(),
    tags: [...selected('tag'), ...extra],
    notes: $('notes').value,
    test_date: $('date').value,
  };
}

function comparisonTable(rows) {
  const head = el('tr', {}, el('th', {textContent: '量'}), el('th', {textContent: '基准'}),
    el('th', {className: 'num', textContent: '基准值'}), el('th', {className: 'num', textContent: '偏差'}));
  const label = type => ({simulation: '仿真', calculation: '理论', mock_demo: 'MOCK'})[type];
  return el('table', {}, el('thead', {}, head), el('tbody', {}, ...rows.map(row => el('tr', {},
    el('td', {textContent: row.label}),
    el('td', {textContent: `${row.baseline_label}〔${label(row.baseline_source_type)}〕`}),
    el('td', {className: 'num', textContent: `${format(row.reference)} ${row.unit}`}),
    el('td', {className: 'num', textContent: row.pct === null ? signed(row.diff, ` ${row.unit}`) : signed(row.pct, '%')})))));
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(preview, 300);
}

async function preview() {
  const sequence = ++previewSequence;
  const data = {condition: selected('condition')[0] || '', readings: readings()};
  let result;
  try {
    result = await api('/api/preview', {method: 'POST', body: JSON.stringify(data)});
  } catch {
    return;
  }
  if (sequence !== previewSequence) return;
  for (const field of plan.fields) {
    const message = result.errors[field.key];
    $(`error-${field.key}`).textContent = message || '';
    $(`error-${field.key}`).hidden = !message;
    $(`field-${field.key}`).setAttribute('aria-invalid', String(Boolean(message)));
  }
  $('derived').replaceChildren(...plan.derived.flatMap(item => [
    el('dt', {textContent: item.label, title: item.formula}),
    el('dd', {textContent: `${format(result.derived[item.key].value)} ${item.unit}`}),
  ]));
  $('warnings').replaceChildren(...result.warnings.map(text => el('li', {textContent: `注意：${text}`})));
  const rows = result.comparison.filter(row => row.reference !== null);
  $('comparison').replaceChildren(...(rows.length ? [comparisonTable(rows)] : []));
  $('preview').hidden = !Object.keys(data.readings).length;
}

function renderImages() {
  $('images').replaceChildren(...images.map((image, index) => {
    const kind = el('select', {ariaLabel: `图片 ${index + 1} 的类型`},
      ...Object.entries(plan.image_kinds).map(([value, text]) => el('option', {value, textContent: text})));
    kind.value = image.kind;
    kind.addEventListener('change', () => { image.kind = kind.value; });
    const remove = el('button', {type: 'button', textContent: '移除'});
    remove.addEventListener('click', () => {
      URL.revokeObjectURL(image.url);
      images = images.filter(item => item !== image);
      renderImages();
    });
    return el('li', {}, el('img', {src: image.url, alt: `待上传图片 ${index + 1}`}), kind, remove);
  }));
}

function addImages(event) {
  const problems = [];
  for (const file of event.target.files) {
    if (images.length >= plan.limits.images) problems.push(`每条记录最多 ${plan.limits.images} 张图片`);
    else if (file.size > plan.limits.image_bytes) problems.push(`图片过大：${file.name}`);
    else images.push({file, kind: 'scope', url: URL.createObjectURL(file)});
  }
  event.target.value = '';
  renderImages();
  $('message').hidden = true;
  if (problems.length) showError($('message'), {message: '部分图片未添加', details: [...new Set(problems)]});
}

function clearForm() {
  for (const input of document.querySelectorAll('[data-key]')) input.value = '';
  $('notes').value = '';
  images.forEach(image => URL.revokeObjectURL(image.url));
  images = [];
  renderImages();
  preview();
}

async function submit(event) {
  event.preventDefault();
  const total = images.reduce((sum, image) => sum + image.file.size, 0);
  if (total > plan.limits.body_bytes * 0.98) {
    showError($('message'), {message: '图片总大小超过上限，请减少图片后再提交'});
    return;
  }
  const form = new FormData();
  form.append('payload', JSON.stringify(payload()));
  for (const image of images) {
    form.append('image', image.file, image.file.name || 'photo.jpg');
    form.append('image_kind', image.kind);
  }
  $('submit').disabled = true;
  $('submit').textContent = '正在提交…';
  try {
    const {record} = await api('/api/records', {method: 'POST', body: form});
    const warnings = record.warnings.map(text => el('li', {textContent: `注意：${text}`}));
    showMessage($('message'), false,
      el('p', {textContent: `已归档：${record.record_id}（图片 ${record.images.length} 张）`}), el('ul', {}, ...warnings));
    clearForm();
  } catch (error) {
    if (error.network) {
      error.message = '连接中断，无法确认是否已保存。填写内容仍保留，请先查看“最近归档”，没有这条记录再重新提交。';
    }
    showError($('message'), error);
  } finally {
    $('submit').disabled = false;
    $('submit').textContent = '提交归档';
    $('message').scrollIntoView({block: 'center'});
    loadRecords();
  }
}

async function loadRecords() {
  let data;
  try {
    data = await api('/api/records');
  } catch {
    return;
  }
  $('history').hidden = false;
  $('report').disabled = !data.total;
  $('records').replaceChildren(...(data.records.length ? data.records.map(record => el('li', {},
    el('div', {textContent: record.record_id}),
    el('div', {className: 'hint', textContent: `${record.source_label}，图片 ${record.images.length} 张`}),
    el('a', {href: `/api/prompt?record=${encodeURIComponent(record.record_id)}`, target: '_blank', textContent: '查看 AI 排错提示词'})))
    : [el('li', {className: 'hint', textContent: '还没有归档记录'})]));
}

async function makeReport() {
  $('report').disabled = true;
  try {
    const result = await api('/api/report', {method: 'POST'});
    const link = (href, textContent) => el('a', {href, textContent, target: '_blank'});
    showMessage($('report-result'), false, el('p', {textContent: `报告已生成，共 ${result.records} 条记录`}),
      el('div', {className: 'links'}, link(result.html, '交互报告'), link(result.markdown, 'Markdown'), link(result.prompt, 'AI 排错提示词')));
  } catch (error) {
    showError($('report-result'), error);
  } finally {
    $('report').disabled = false;
  }
}

async function start() {
  plan = await api('/api/plan');
  document.title = `${plan.project.name} · BenchLog`;
  $('project').textContent = plan.project.name;
  $('description').textContent = plan.project.description;
  $('mock').hidden = !plan.project.mock_demo;
  $('conditions').append(...plan.conditions.map(c => choice('radio', 'condition', c.id, c.label)));
  // Never preselect a source when there is a real choice: a wrong default would mislabel data.
  const only = plan.source_types.length === 1;
  $('sources').append(...plan.source_types.map(s => choice('radio', 'source_type', s.id, s.label, only)));
  $('fields').append(...plan.fields.map(fieldRow));
  $('tags').append(...plan.tags.map(tag => choice('checkbox', 'tag', tag, tag)));
  $('date').value = today();
  $('camera').addEventListener('change', addImages);
  $('gallery').addEventListener('change', addImages);
  $('fields').addEventListener('input', schedulePreview);
  $('conditions').addEventListener('change', schedulePreview);
  $('form').addEventListener('submit', submit);
  $('report').addEventListener('click', makeReport);
  $('offline').hidden = true;
  $('form').hidden = false;
  await loadRecords();
}

start().catch(error => showError($('offline'), error));
