'use strict';

const $ = selector => document.querySelector(selector);
const providersEl = $('#providers');
const expectedEl = $('#expected-calls');
const workflowEl = $('#workflow');
const questionEl = $('#question');
const countEl = $('#char-count');
const runEl = $('#run');
const progressEl = $('#progress');
const progressTextEl = $('#progress-text');
const progressStepsEl = $('#progress-steps');
const globalErrorEl = $('#global-error');
const resultsEl = $('#results');
const noticesEl = $('#result-notices');
const finalEl = $('#final-answer');
const finalModelEl = $('#final-model');
const finalTruncatedEl = $('#final-truncated');
const analysisGridEl = $('#analysis-grid');
const setupEl = $('#setup');

const TRUNCATED_TEXT = '⚠ 출력 한도(MAX_OUTPUT_TOKENS)에 도달해 답변 끝부분이 잘렸을 수 있습니다.';

let status = null;
let running = false;
let lastRun = null; // {question, data, finishedAt} for copy/export
let setupOpenedByUser = false;

// ---------- helpers ----------

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    throw { message: `서버 응답을 해석하지 못했습니다. (HTTP ${response.status})` };
  }
}

function errorText(error) {
  if (!error) return '알 수 없는 오류';
  return [
    error.message,
    error.hint,
    error.status_code ? `HTTP ${error.status_code}` : '',
    error.error_type ? `유형: ${error.error_type}` : '',
    error.request_id ? `요청 ID: ${error.request_id}` : '',
    error.response_excerpt ? `응답: ${error.response_excerpt}` : '',
  ].filter(Boolean).join('\n');
}

function providerIds() {
  return status ? status.providers.map(p => p.id) : [];
}

function labelOf(id) {
  if (id === 'synthesis') return '최종 종합';
  const provider = status?.providers.find(p => p.id === id);
  return provider ? provider.label : id;
}

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function showGlobal(text) {
  globalErrorEl.textContent = text;
  globalErrorEl.hidden = false;
}

function hideGlobal() {
  globalErrorEl.hidden = true;
}

function maxChars() {
  return status?.max_question_chars || 12000;
}

function updateRunButton() {
  runEl.disabled = running || !status?.council_ready;
  runEl.textContent = running ? '검토 중…' : `${status?.expected_calls || 4}단계 검토 시작`;
}

function updateCharCount() {
  countEl.textContent = `${questionEl.value.length.toLocaleString()} / ${maxChars().toLocaleString()}자`;
}

// ---------- status & setup ----------

function renderProviders(items) {
  providersEl.replaceChildren(...items.map(p => {
    const card = make('article', 'provider');
    const top = make('div', 'provider-top');
    const badge = make('span', `badge ${p.ready ? 'ready' : ''}`, p.ready ? '준비됨' : p.enabled ? '키 필요' : '비활성');
    top.append(make('h3', '', p.label), badge);
    const model = make('p', 'model', p.model);
    const button = make('button', 'test-btn', '연결 테스트');
    button.type = 'button';
    button.disabled = !p.ready;
    const detail = make('p', 'test-detail');
    if (!p.configured && p.enabled) detail.textContent = `${p.key_env}를 설정 파일에 입력하세요.`;
    button.addEventListener('click', () => testProvider(p.id, button, badge, detail));
    card.append(top, model, button, detail);
    return card;
  }));
}

function renderSetup() {
  const problems = status?.problems || [];
  const warnings = status?.warnings || [];
  const needed = problems.length > 0 || warnings.length > 0;
  // Always shown while something is wrong; otherwise only when the user opened it.
  setupEl.hidden = !(needed || setupOpenedByUser);
  setupEl.classList.toggle('setup-ok', !needed);
  $('#setup-title').textContent = problems.length ? '설정이 필요합니다' : warnings.length ? '설정 확인이 필요합니다' : '설정 파일';
  $('#setup-list').replaceChildren(...[...problems, ...warnings].map(text => make('li', '', text)));
  $('#config-path').textContent = status ? `${status.config_path}${status.config_exists ? '' : ' (아직 없음 — 열면 새로 만듭니다)'}` : '';
}

function applyStatus(data) {
  status = data;
  renderProviders(data.providers);
  expectedEl.textContent = data.council_ready ? `${data.expected_calls}회` : '—';
  workflowEl.textContent = data.workflow;
  questionEl.maxLength = maxChars();
  updateCharCount();
  renderSetup();
  updateRunButton();
}

async function loadStatus() {
  try {
    const response = await fetch('/api/status');
    const data = await readJson(response);
    if (!response.ok) throw data.error || { message: `HTTP ${response.status}` };
    applyStatus(data);
  } catch (error) {
    showGlobal(`상태를 불러오지 못했습니다.\n${errorText(error)}`);
  }
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await readJson(response);
  if (!response.ok || data.ok === false) throw data.error || { message: `HTTP ${response.status}` };
  return data;
}

async function openConfig() {
  try {
    await postJson('/api/config/open');
    await loadStatus();
  } catch (error) {
    showGlobal(`설정 파일을 열지 못했습니다.\n${errorText(error)}`);
  }
}

async function reloadConfig(button) {
  button.disabled = true;
  try {
    const data = await postJson('/api/config/reload');
    hideGlobal();
    applyStatus(data);
    button.textContent = '다시 불러왔습니다';
    setTimeout(() => { button.textContent = '설정 다시 불러오기'; }, 1600);
  } catch (error) {
    showGlobal(`설정을 다시 불러오지 못했습니다.\n${errorText(error)}`);
  } finally {
    button.disabled = false;
  }
}

async function testProvider(id, button, badge, detail) {
  button.disabled = true;
  button.textContent = '테스트 중…';
  detail.textContent = '';
  try {
    const data = await postJson(`/api/test/${encodeURIComponent(id)}`);
    badge.className = 'badge ready';
    badge.textContent = '연결 성공';
    const actual = data.actual_model && data.actual_model !== data.model ? ` · 응답 모델: ${data.actual_model}` : '';
    detail.textContent = `${data.latency_ms}ms${actual} · ${data.preview}`;
  } catch (error) {
    badge.className = 'badge fail';
    badge.textContent = '연결 실패';
    detail.textContent = errorText(error);
  } finally {
    button.disabled = false;
    button.textContent = '다시 테스트';
  }
}

// ---------- progress ----------

function renderProgress(event) {
  const ids = providerIds();
  const done = new Set(event.done || []);
  const failed = new Set(event.failed || []);
  const inSynthesis = event.stage === 'synthesis';
  const steps = ids.map(id => {
    const state = done.has(id) ? 'done' : failed.has(id) ? 'failed' : inSynthesis ? 'skipped' : 'running';
    const mark = { done: '✓', failed: '✕', running: '…', skipped: '–' }[state];
    return make('li', `step ${state}`, `${mark} ${labelOf(id)} 독립 분석`);
  });
  const finalState = inSynthesis ? 'running' : 'waiting';
  steps.push(make('li', `step ${finalState}`, `${inSynthesis ? '…' : '·'} 최종 종합 (${labelOf(status?.final_provider)})`));
  progressStepsEl.replaceChildren(...steps);
  progressStepsEl.hidden = false;
  if (inSynthesis) {
    progressTextEl.textContent = `${labelOf(event.provider)}가 최종 종합을 작성 중입니다…`;
  } else {
    const finished = done.size + failed.size;
    progressTextEl.textContent = `독립 분석 진행 중… (${finished}/${event.total || ids.length} 완료)`;
  }
}

// Keep the last progress snapshot so synthesis keeps showing per-provider results.
let lastAnalysisEvent = null;

function handleEvent(event) {
  if (event.type !== 'stage') return;
  if (event.stage === 'analysis') lastAnalysisEvent = event;
  renderProgress(event.stage === 'synthesis' ? { ...lastAnalysisEvent, ...event } : event);
}

async function streamReview(question) {
  const response = await fetch('/api/review/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  });
  if (!response.ok) {
    const data = await readJson(response);
    throw data.error || { message: `HTTP ${response.status}` };
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    let newline;
    while ((newline = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (!line) continue;
      const event = JSON.parse(line);
      if (event.type === 'result') return event.data;
      handleEvent(event);
    }
    if (done) throw { message: '서버 연결이 결과 전에 끊어졌습니다.' };
  }
}

// ---------- results ----------

function renderNotices(data) {
  const notices = [];
  const failedAnalyses = Object.keys(data.errors || {}).filter(id => id !== 'synthesis');
  if (data.final && failedAnalyses.length) {
    const used = Object.keys(data.analyses || {}).length;
    notices.push(`${failedAnalyses.map(labelOf).join(', ')} 분석이 실패해 ${used}개 분석만으로 종합했습니다. 관점이 부족할 수 있습니다.`);
  }
  for (const group of data.same_model || []) {
    notices.push(`${group.providers.map(labelOf).join('와(과) ')}가 같은 모델(${group.model})로 응답했습니다. 관점이 겹칠 수 있으니 .env에서 서로 다른 모델을 지정해 보세요.`);
  }
  noticesEl.replaceChildren(...notices.map(text => make('p', 'result-notice', text)));
}

function renderResults(data) {
  const truncated = new Set(data.truncated || []);
  const models = data.models || {};
  resultsEl.hidden = false;
  renderNotices(data);

  if (data.final) {
    window.renderMarkdown(finalEl, data.final);
  } else {
    finalEl.replaceChildren(make('p', 'muted', '최종 종합이 생성되지 않았습니다.'));
  }
  finalModelEl.textContent = data.final_provider ? `${labelOf(data.final_provider)}${models.synthesis ? ` · ${models.synthesis}` : ''}` : '';
  finalTruncatedEl.textContent = TRUNCATED_TEXT;
  finalTruncatedEl.hidden = !(data.final && truncated.has('synthesis'));
  $('#copy-final').disabled = !data.final;

  analysisGridEl.replaceChildren(...providerIds().map(id => {
    const error = data.errors?.[id];
    const card = make('article', `panel analysis-card ${error ? 'error' : ''}`);
    card.append(make('h3', '', `${labelOf(id)} 독립 분석`));
    if (models[id]) card.append(make('p', 'card-model', models[id]));
    if (!error && truncated.has(id)) card.append(make('p', 'truncated-note', TRUNCATED_TEXT));
    const body = make('div', 'answer');
    if (error) {
      body.textContent = errorText(error);
    } else if (data.analyses?.[id]) {
      body.classList.add('markdown');
      window.renderMarkdown(body, data.analyses[id]);
    } else {
      body.textContent = '결과 없음';
    }
    card.append(body);
    return card;
  }));

  if (data.errors?.synthesis) {
    showGlobal(`최종 종합 오류\n${errorText(data.errors.synthesis)}`);
  } else if (!data.ok) {
    showGlobal(`분석 결과가 부족해 최종 종합을 하지 못했습니다. 실제 완료 호출: ${data.calls_completed}회`);
  }
  resultsEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = make('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.append(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    return ok;
  }
}

async function copyFinal(button) {
  if (!lastRun?.data.final) return;
  const ok = await copyText(lastRun.data.final);
  button.textContent = ok ? '복사됨' : '복사 실패';
  setTimeout(() => { button.textContent = '복사'; }, 1400);
}

function buildMarkdownReport(run) {
  const { question, data, finishedAt } = run;
  const models = data.models || {};
  const section = (title, body) => `## ${title}\n\n${body}\n`;
  const parts = [
    '# AI Review Lab 검토 결과\n',
    `- 일시: ${finishedAt.toLocaleString()}`,
    `- 최종 종합: ${labelOf(data.final_provider)}${models.synthesis ? ` (${models.synthesis})` : ''}`,
    (data.truncated || []).length ? `- 잘림 가능: ${data.truncated.map(labelOf).join(', ')}` : '',
    '',
    section('질문', question),
    section('최종 종합', data.final || '_최종 종합이 생성되지 않았습니다._'),
  ];
  for (const id of providerIds()) {
    const title = `${labelOf(id)} 독립 분석${models[id] ? ` (${models[id]})` : ''}`;
    const error = data.errors?.[id];
    parts.push(section(title, error ? `> 오류: ${errorText(error).replace(/\n/g, '\n> ')}` : data.analyses?.[id] || '_결과 없음_'));
  }
  return parts.filter(part => part !== '').join('\n');
}

function exportMarkdown() {
  if (!lastRun) return;
  const blob = new Blob([buildMarkdownReport(lastRun)], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const stamp = lastRun.finishedAt.toISOString().slice(0, 16).replace(/[-:T]/g, '');
  const link = make('a');
  link.href = url;
  link.download = `ai-review-${stamp}.md`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------- run ----------

async function runReview() {
  if (runEl.disabled) return;
  const question = questionEl.value.trim();
  if (!question) {
    showGlobal('질문을 입력하세요.');
    questionEl.focus();
    return;
  }
  running = true;
  updateRunButton();
  hideGlobal();
  resultsEl.hidden = true;
  progressEl.hidden = false;
  lastAnalysisEvent = null;
  renderProgress({ stage: 'analysis', done: [], failed: [], total: providerIds().length });
  try {
    const data = await streamReview(question);
    if (data.error) throw data.error;
    lastRun = { question, data, finishedAt: new Date() };
    renderResults(data);
  } catch (error) {
    showGlobal(error instanceof Error ? `요청 처리 중 오류가 발생했습니다.\n${error.message}` : errorText(error));
  } finally {
    running = false;
    progressEl.hidden = true;
    progressStepsEl.hidden = true;
    updateRunButton();
  }
}

// ---------- wiring ----------

questionEl.addEventListener('input', updateCharCount);
questionEl.addEventListener('keydown', event => {
  if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    runReview();
  }
});
runEl.addEventListener('click', runReview);
$('#open-config').addEventListener('click', openConfig);
$('#reload-config').addEventListener('click', event => reloadConfig(event.currentTarget));
$('#show-setup').addEventListener('click', () => {
  setupOpenedByUser = setupEl.hidden;
  renderSetup();
});
$('#copy-final').addEventListener('click', event => copyFinal(event.currentTarget));
$('#export-md').addEventListener('click', exportMarkdown);

loadStatus();
