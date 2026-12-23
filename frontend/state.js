/* Состояние одного экрана и порядок запросов. Точка входа интерфейса.
   Выводы в интерфейсе не вычисляются: показывается то, что вернул API. */
import { httpClient } from './client.js';
import { mountScene, showCamera, showSeason, PARK } from './scene.js';
import { el, renderResult, setTheme } from './views.js';
import { renderWorkspace } from './monitor.js';

const DEMO = new URLSearchParams(location.search).has('demo');
const client = DEMO ? (await import('./demo.js')).demoClient() : httpClient;

const roleFromAddress = () => (location.hash === '#mechanic' ? 'mechanic' : 'analyst');
const state = { role: roleFromAddress(), assets: new Map(), options: [], object: null, goal: null, view: { status: 'idle' }, ticket: 0, goalTicket: 0, limit: 20 };
const $ = (id) => document.getElementById(id);
const isProblem = (x) => x && !Array.isArray(x) && typeof x.code === 'string' && 'message' in x;
const scope = () => ({ object_id: state.object, period: { start: $('start').value + 'T00:00:00Z', end: $('end').value + 'T00:00:00Z' } });
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const offline = { code: 'unavailable', message: 'Сервер недоступен. Проверьте, запущен ли backend, и повторите.' };

/* Турбина на пейзаже, которой принадлежит объект: сама или владелец выбранного узла. */
function turbine() {
  let asset = state.assets.get(state.object);
  while (asset && !PARK[asset.id]) asset = state.assets.get(asset.parent);
  return asset ? asset.id : null;
}

function render() {
  const loading = state.view.status === 'loading';
  $('run').disabled = loading;
  $('run').textContent = loading ? 'Считаем…' : 'Рассчитать';
  $('result').setAttribute('aria-busy', String(loading));
  $('sceneBox').classList.toggle('gust', loading);
  renderResult(state, { demo: DEMO, more: () => { state.limit += 20; render(); }, ask: openQuestion });
}

const periodError = () => (!$('start').value || !$('end').value ? 'Укажите обе даты.' : $('start').value < $('end').value ? '' : 'Начало должно быть раньше конца.');
function showError(text) { $('formError').textContent = text; $('formError').hidden = !text; }
function uuid() {                                  // randomUUID нет вне HTTPS и localhost
  if (crypto.randomUUID) return crypto.randomUUID();
  return '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, (c) => (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16));
}

/* Вопросы своей роли. Роли записаны в БЗ, без пометки вопрос виден всем. */
const questions = () => state.options.filter((o) => !o.audience?.length || o.audience.includes(state.role));
function fillQuestions() {
  const own = questions();
  if (state.goal !== 'all' && !own.some((o) => o.id === state.goal)) state.goal = own[0] ? own[0].id : null;
  if (!own.length) { $('goal').replaceChildren(); showError('Для этого объекта вопросов нет.'); return; }
  $('goal').replaceChildren(...own.map((o) => el('option', { value: o.id }, o.title.toLowerCase())), el('option', { value: 'all' }, 'все вопросы этой группы'));
  $('goal').value = state.goal;
}
function workspace() {
  renderWorkspace(state.role, periodError() ? null : {
    client, object: state.object, assets: state.assets, period: scope().period, select: selectObject,
  });
}
function chooseRole() {
  state.role = roleFromAddress();
  for (const b of document.querySelectorAll('[data-role]')) b.setAttribute('aria-pressed', String(b.dataset.role === state.role));
  state.ticket += 1; state.view = { status: 'idle' }; render();
  showError(periodError());
  if (state.options.length) fillQuestions();
  workspace();
}

/* Смена объекта или периода отменяет ожидание прежнего отчёта и обновляет вопросы. */
async function contextChanged() {
  state.ticket += 1; state.view = { status: 'idle' }; render();
  const ticket = ++state.goalTicket;
  state.options = []; $('goal').replaceChildren();   // прежние вопросы могут не подходить объекту
  const error = periodError(); showError(error);
  workspace();
  if (error || !state.object) return;
  let options;
  try { options = await client.goals(scope()); } catch { options = offline; }
  if (ticket !== state.goalTicket) return;
  if (isProblem(options)) { showError(options.message); return; }
  state.options = options;
  fillQuestions();
}
async function selectObject(id) {
  state.object = id; $('object').value = id; showCamera(turbine()); await contextChanged();
}

/* Переход из совета: тот же объект и период, при необходимости окно другой роли. */
function openQuestion(goal) {
  if (!questions().some((o) => o.id === goal)) {
    const audience = state.options.find((o) => o.id === goal)?.audience || [];
    if (audience[0]) { history.replaceState(null, '', '#' + audience[0]); chooseRole(); }
  }
  state.goal = goal; $('goal').value = goal;
  submit(new Event('submit'));
}

async function submit(event) {
  if (event) event.preventDefault();
  const error = periodError() || (!state.object && 'Выберите оборудование.') || (!$('goal').value && 'Вопросы ещё не загружены.') || '';
  showError(error); if (error) return;
  const ticket = ++state.ticket;
  const goal = $('goal').value;
  const request = { run_id: uuid(), scope: scope(), mode: 'targeted', goals: goal === 'all' ? questions().map((o) => o.id) : [goal] };
  state.view = { status: 'loading' }; state.limit = 20; render();
  // Форма встаёт наверх экрана, индикатор и ответ — сразу под ней. Автозапуск демо страницу не двигает.
  if (event) $('ask').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' });
  const began = Date.now();
  const clock = setInterval(() => {
    if (ticket !== state.ticket || state.view.status !== 'loading') clearInterval(clock);
    else $('elapsed').textContent = Math.round((Date.now() - began) / 1000);
  }, 1000);
  let task;
  try {
    try { task = await client.submit(request); }
    catch { task = await client.retrieve(request.run_id); }   // обрыв связи: сначала спросить по тому же ID
    while (ticket === state.ticket && !isProblem(task) && (task.status === 'pending' || task.status === 'running')) {
      await sleep(500);
      task = await client.retrieve(request.run_id);
    }
  } catch { task = offline; }
  await sleep(Math.max(0, 500 - (Date.now() - began)));       // индикатор не должен мелькать
  if (ticket !== state.ticket) return;                        // ответ устарел
  if (isProblem(task)) state.view = { status: 'failed', error: task };
  else if (task.status === 'failed') state.view = { status: 'failed', error: task.error };
  else state.view = { status: 'ready', report: task.report };
  render();
}

async function start() {
  mountScene(turbine); showSeason(); render();
  let assets;
  try { assets = await client.objects(); } catch { assets = offline; }
  if (isProblem(assets)) { state.view = { status: 'failed', error: assets }; return render(); }
  state.assets = new Map(assets.map((a) => [a.id, a]));
  const depth = (a) => (state.assets.has(a.parent) ? 1 + depth(state.assets.get(a.parent)) : 0);
  $('object').replaceChildren(...assets.map((a) => el('option', { value: a.id }, '\u00a0\u00a0'.repeat(depth(a)) + a.title)));
  const root = assets.find((a) => a.parent === null).id;
  for (const b of [$('farm'), $('back')]) b.addEventListener('click', () => selectObject(root));
  await selectObject(root);
  if (DEMO) submit();                                         // демо сразу показывает отчёт, как в макете
}

let saved = null; try { saved = localStorage.getItem('theme'); } catch {}
setTheme(saved || 'dark');
$('theme').addEventListener('click', () => setTheme($('app').classList.contains('light') ? 'dark' : 'light'));
$('form').addEventListener('submit', submit);
$('start').addEventListener('change', contextChanged);
$('end').addEventListener('change', contextChanged);
$('object').addEventListener('change', () => selectObject($('object').value));
$('goal').addEventListener('change', () => { state.goal = $('goal').value; });
$('day').addEventListener('input', showSeason);
for (const b of document.querySelectorAll('[data-role]')) b.addEventListener('click', () => { location.hash = b.dataset.role; });
addEventListener('hashchange', chooseRole);
chooseRole();
for (const b of document.querySelectorAll('[data-tag]')) b.addEventListener('click', () => selectObject(b.dataset.tag));
start();
