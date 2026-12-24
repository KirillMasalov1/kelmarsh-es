/* Состояние одного экрана и порядок запросов. Точка входа интерфейса.
   Выводы в интерфейсе не вычисляются: показывается то, что вернул API. */
import { httpClient as client, isProblem } from './client.js';
import { mountScene, showCamera, showSeason } from './scene.js';
import { duration, el, renderResult, setTheme } from './views.js';
import { renderWorkspace } from './monitor.js';


const roleFromAddress = () => (location.hash === '#mechanic' ? 'mechanic' : 'analyst');
const state = { role: roleFromAddress(), assets: new Map(), options: [], object: null, tab: 'charts', previous: null, view: { status: 'idle' }, ticket: 0, goalTicket: 0, limit: 20 };
const $ = (id) => document.getElementById(id);
const scope = () => ({ object_id: state.object, period: { start: $('start').value + 'T00:00:00Z', end: $('end').value + 'T00:00:00Z' } });
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const offline = { code: 'unavailable', message: 'Сервер недоступен.' };

/* Турбина на пейзаже, которой принадлежит объект: сама или владелец выбранного узла. */
function turbine() {
  let asset = state.assets.get(state.object);
  while (asset && !asset.passport) asset = state.assets.get(asset.parent);
  return asset ? asset.id : null;
}

function canAnalysePeriod() {
  return state.options.some(option => option.overview && option.audience.includes(state.role));
}

function render() {
  const loading = state.view.status === 'loading';
  $('run').disabled = loading || !canAnalysePeriod();
  $('previous').hidden = !state.previous;
  for (const button of $('tools').children) button.disabled = loading;
  for (const button of document.querySelectorAll('#questions button')) {
    button.disabled = loading;
  }
  $('result').setAttribute('aria-busy', String(loading));
  $('sceneBox').classList.toggle('gust', loading);
  renderResult(state, {
    more: () => { state.limit += 20; render(); },
    ask: openQuestion,
    overview: () => {
      state.view.detail = null;
      render();
      $('result').focus();
    },
  });
}

const periodError = () => (!$('start').value || !$('end').value ? 'Укажите обе даты.' : $('start').value < $('end').value ? '' : 'Начало должно быть раньше конца.');
function showError(text) { $('formError').textContent = text; $('formError').hidden = !text; }
function uuid() {                                  // randomUUID нет вне HTTPS и localhost
  if (crypto.randomUUID) return crypto.randomUUID();
  return '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, (c) => (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16));
}

/* Карточки используют названия и состав проверок из одной поставки знаний. */
function fillQuestions() {
  const cards = state.options.filter(option => option.question && option.audience.includes(state.role));
  const buttons = cards.map(option => el('button', {
    type: 'button', class: 'question-card', onclick: () => {
      const goals = [option.id, ...option.companions];
      const report = state.view.report;
      if (report?.request.mode === 'comprehensive' &&
          goals.every(goal => report.outcomes.some(item => item.check.goal === goal))) {
        openQuestion(option.id);
      } else submit(goals);
    },
  }, el('small', {}, option.title), el('strong', {}, option.question)));
  if (!cards.length) {
    const available = state.options.filter(option => option.direction && option.audience.includes(state.role));
    buttons.push(...available.map(option => el('button', {
      type: 'button', class: 'question-card', onclick: () => submit([option.id]),
    }, option.title)));
  }
  $('questions').replaceChildren(...buttons);
  $('diagnosis').hidden = !buttons.length && !canAnalysePeriod();
  if (!state.options.length) showError('Для этого объекта вопросов нет.');
  $('run').disabled = !canAnalysePeriod();
  fillTools();
}

function fillTools() {
  const labels = { overview: 'Обзор', charts: 'Графики', journal: 'Журнал событий', quality: 'Данные' };
  const tools = state.options.filter(option => option.tool);
  const auxiliary = state.tab === 'overview' || state.tab === 'quality';
  if (auxiliary) $('diagnosis').before($('previous').parentElement, $('result'));
  else $('diagnosis').after($('previous').parentElement, $('result'));
  $('panel').hidden = state.tab !== 'charts';
  $('journal').hidden = state.tab !== 'journal';
  $('tools').replaceChildren(...Object.entries(labels).flatMap(([tab, label]) => {
    const option = tools.find(item => item.tool === tab);
    if (!option && tab !== 'charts') return [];
    return [el('button', { type: 'button', 'aria-pressed': String(state.tab === tab), onclick: () => {
      if (state.view.status === 'loading') return;
      state.tab = tab;
      fillTools();
      if (tab === 'journal') showJournal(option);
      else if (tab === 'charts') workspace();
      else openQuestion(option.id);
    } }, label)];
  }));
}

/* Поиск и постраничный просмотр сохраняют выбранный объект и границы запроса. */
function showJournal(option) {
  const filter = el('input', { type: 'search', class: 'f', maxlength: 120,
    placeholder: 'Код, статус или сообщение', 'aria-label': 'Поиск в журнале' });
  const list = el('div', { 'aria-live': 'polite', class: 'events' });
  const pages = el('div', { class: 'event-controls' });
  let current = 0;
  let query = '';
  async function load(page) {
    const ticket = ++current;
    list.replaceChildren('Загружаем события…');
    pages.replaceChildren();
    const response = await client.journal(scope(), query, page).catch(() => offline);
    if (ticket !== current || !list.isConnected) return;
    if (isProblem(response)) { list.replaceChildren(response.message); return; }
    list.replaceChildren(...response.entries.map(entry => {
      const start = entry.start.slice(0, 19).replace('T', ' ');
      const end = entry.end?.slice(0, 19).replace('T', ' ');
      const seconds = (Date.parse(entry.end) - Date.parse(entry.start)) / 1000;
      const span = !end ? 'окончание неизвестно' : end + ' UTC' +
        (seconds >= 0 ? ' · ' + duration(seconds) : ' · Проверьте время');
      return el('article', {}, el('b', {}, state.assets.get(entry.device)?.title || 'Турбина'),
        el('span', {}, [entry.status, entry.code, entry.message].filter(Boolean).join(' · ')),
        el('small', {}, start + ' UTC → ' + span));
    }));
    if (!response.entries.length) list.replaceChildren('По запросу нет записей.');
    list.scrollTop = 0;
    if (page) pages.append(el('button', { type: 'button', class: 'link', onclick: () => load(page - 1) }, 'Назад'));
    pages.append('Страница ' + (page + 1));
    if (response.more) pages.append(el('button', { type: 'button', class: 'link', onclick: () => load(page + 1) }, 'Далее'));
  }
  $('journal').replaceChildren(el('form', { class: 'event-controls', onsubmit: event => {
    event.preventDefault();
    query = filter.value;
    load(0);
  } }, filter, el('button', { type: 'submit', class: 'go' }, 'Найти'),
  el('button', { type: 'button', class: 'link', onclick: () => openQuestion(option.id) }, 'Разобрать события за период')),
  list, pages);
  load(0);
}

/* Переход по готовому результату не создаёт новую задачу. При смене
   области оба отчёта очищаются, поэтому здесь достаточно сравнить цели. */
function openQuestion(goal) {
  if (!state.options.some(option => option.id === goal)) return;
  const contains = view => view?.report?.outcomes.some(item => item.check.goal === goal);
  if (!contains(state.view) && contains(state.previous)) $('previous').click();
  if (contains(state.view)) {
    if (state.view.report.request.mode === 'comprehensive') {
      state.view.detail = goal;
      render();
    }
    const article = Array.from($('result').querySelectorAll('[data-goal]'))
      .find(item => item.dataset.goal === goal);
    article?.focus();
    return;
  }
  submit([goal]);
}

function workspace() {
  renderWorkspace(state.role, periodError() ? null : {
    client, object: state.object, assets: state.assets, period: scope().period, select: selectObject,
  });
}
function chooseRole() {
  state.role = roleFromAddress();
  for (const b of document.querySelectorAll('[data-role]')) b.setAttribute('aria-pressed', String(b.dataset.role === state.role));
  resetReport();
  state.tab = 'charts';
  $('panel').hidden = false;
  $('journal').hidden = true;
  if (state.options.length) fillQuestions();
  workspace();
}

function resetReport() {
  state.ticket += 1;
  state.previous = null;
  state.view = { status: 'idle' };
  render();
}

/* Смена объекта или периода отменяет ожидание прежнего отчёта и обновляет вопросы. */
async function contextChanged() {
  showSeason();
  const ticket = ++state.goalTicket;
  state.options = [];
  resetReport();
  state.tab = 'charts';
  $('tools').replaceChildren();
  $('questions').replaceChildren();
  $('diagnosis').hidden = true;
  $('journal').hidden = true;
  $('panel').hidden = false;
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

/* Запуск всегда явный. Смена области отменяет показ запоздавшего ответа. */
async function submit(goals) {
  const error = periodError() || (!state.object && 'Выберите оборудование.');
  if (error || !state.options.length) { showError(error || 'Дождитесь загрузки вопросов.'); return; }
  if (state.view.status === 'loading') return;
  if (state.tab !== 'charts' && !state.options.some(option => option.tool === state.tab
      && goals.length === 1 && option.id === goals[0])) {
    state.tab = 'charts';
    fillTools();
    workspace();
  }
  const ticket = ++state.ticket;
  const request = {
    run_id: uuid(), scope: scope(), goals,
    mode: goals.length ? 'targeted' : 'comprehensive',
    workspace: goals.length ? null : state.role,
  };
  if (state.view.status === 'ready') state.previous = state.view;
  state.view = { status: 'loading' };
  state.limit = 20;
  render();
  $('result').focus();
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
  else state.view = { status: 'ready', report: task.report, tab: state.tab };
  render();
}

async function start() {
  render();
  let assets;
  try { assets = await client.objects(); } catch { assets = offline; }
  const farm = Array.isArray(assets) ? assets.find((asset) => asset.parent === null) : null;
  if (isProblem(assets) || !Array.isArray(farm?.scada_years)) {
    showError(isProblem(assets) ? assets.message : 'Обновите запущенный сервер Kelmarsh ES.');
    return;
  }
  mountScene(assets, turbine, selectObject);
  state.assets = new Map(assets.map((a) => [a.id, a]));
  const depth = (a) => (state.assets.has(a.parent) ? 1 + depth(state.assets.get(a.parent)) : 0);
  $('object').replaceChildren(...assets.map((a) => el('option', { value: a.id }, '\u00a0\u00a0'.repeat(depth(a)) + a.title)));
  const root = farm.id;
  if (farm.scada_years.length && !$('start').value && !$('end').value) {
    const year = farm.scada_years.at(-1);
    $('start').value = year + '-01-01';
    $('end').value = (year + 1) + '-01-01';
  }
  showSeason();
  for (const b of [$('farm'), $('back')]) b.addEventListener('click', () => selectObject(root));
  await selectObject(root);
}

let saved = null; try { saved = localStorage.getItem('theme'); } catch {}
setTheme(saved || 'dark');
$('theme').addEventListener('click', () => {
  const light = document.documentElement.classList.contains('light');
  setTheme(light ? 'dark' : 'light');
});
$('form').addEventListener('submit', event => event.preventDefault());
$('run').addEventListener('click', () => submit([]));
$('previous').addEventListener('click', () => {
  state.ticket += 1;
  state.view = state.previous;
  state.tab = state.view.tab;
  fillTools();
  if (state.tab === 'charts') workspace();
  if (state.tab === 'journal') showJournal(state.options.find(option => option.tool === 'journal'));
  state.previous = null;
  render();
  $('result').focus();
});
$('start').addEventListener('change', contextChanged);
$('end').addEventListener('change', contextChanged);
$('object').addEventListener('change', () => selectObject($('object').value));
$('day').addEventListener('input', showSeason);
for (const b of document.querySelectorAll('[data-role]')) b.addEventListener('click', () => { location.hash = b.dataset.role; });
addEventListener('hashchange', chooseRole);
chooseRole();
start();
