/* Отрисовка отчёта и состояний экрана. Тексты из API вставляются только как текст. */
import { FIELDS, STATUS, KIND, QUALITY, LABEL, UNIT, CHANNEL } from './labels.js';

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}
const number = (v) => (typeof v === 'number' ? v.toLocaleString('ru-RU', { maximumFractionDigits: 2 }) : String(v));
function duration(seconds) {
  if (seconds < 60) return number(seconds) + ' с';
  const minutes = Math.round(seconds / 60);
  return [[Math.floor(minutes / 1440), 'сут'], [Math.floor(minutes / 60) % 24, 'ч'], [minutes % 60, 'мин']]
    .filter(([value]) => value).map(([value, unit]) => value + ' ' + unit).join(' ');
}
function measure(fact) {                           // пропуск не равен нулю
  if (fact.value === null) return ['—', ''];
  if (typeof fact.value === 'boolean') return [fact.value ? 'да' : 'нет', ''];
  if (fact.unit === 'UTC') return [String(fact.value).slice(0, 16).replace('T', ' '), 'UTC'];
  if (fact.unit === 's') return [duration(fact.value), ''];
  if (fact.unit === 'kWh' && Math.abs(fact.value) >= 1000) return [number(fact.value / 1000), 'МВт·ч'];
  return [number(fact.value), UNIT[fact.unit] ?? fact.unit ?? ''];
}
/* Узел называется вместе с устройством: «Kelmarsh 1 · Редуктор». */
function title(assets, id) {
  const asset = assets.get(id);
  if (!asset) return id;
  const parts = [asset.title];
  for (let owner = assets.get(asset.parent); owner && owner.parent !== null; owner = assets.get(owner.parent)) parts.unshift(owner.title);
  return parts.length > 1 ? `${parts[0]} · ${parts.at(-1)}` : parts[0];
}

const label = (key) => LABEL[key] || CHANNEL[key] || key;

/* В ответе сервер называет каналы ключами, подписи хранит клиент. */
const named = (text) => text.replace(/\b[a-z]+_measurements\.[a-z0-9_]+/g, label);

/* Убрать из текста API служебные обозначения. Полный текст остаётся в технических подробностях. */
function plain(text) {
  return text
    .replace(/\b[a-z]+_measurements\.[a-z0-9_]+|\bF\d\d\.[a-z_]+/g, label)
    .replace(/ \((?:[a-z_]+(?:, )?)+\)/g, '')
    .replace(/\b(?:F\d\d\. |H_[A-Z]+\.? ?)/g, '')
    .replace(/\b(missing|not_loaded|suspect|partial)\b/g, (word) => QUALITY[word])
    .replace(/\b(resolved|partial|insufficient|conflict|exhausted)\b/g, (word) => STATUS[word])
    .replace('PART_OF', 'составу оборудования');
}

/* Основания строятся при первом раскрытии: в отчёте за год их слишком много для одной отрисовки. */
function lazy(summary, className, build) {
  const body = el('div', { class: className });
  const details = el('details', {}, el('summary', { class: 'link' }, summary), body);
  details.addEventListener('toggle', (event) => {
    if (event.target === details && details.open && !body.childElementCount) body.append(...build().filter(Boolean));
  });
  return details;
}

/* Решение → факты → (derived_by) → решение, до исходных измерений. Каждое решение один раз. */
function evidence(decisionId, index, technical, seen = new Set()) {
  const d = index.decisions.get(decisionId);
  if (!d || seen.has(decisionId)) return null;
  seen.add(decisionId);
  const facts = d.evidence.map((id) => index.facts.get(id)).filter(Boolean);
  return el('div', {}, el('div', {}, technical ? `${d.rule.id} v${d.rule.version} · ${d.reason}` : plain(d.reason)),
    ...facts.map((f) => el('div', { style: 'padding-left:14px' },
      el('div', {}, technical
        ? `${f.key} = ${measure(f).join(' ')} · ${f.quality}`
        : `${label(f.key)}: ${measure(f).join(' ')}${f.quality === 'valid' ? '' : ' · ' + QUALITY[f.quality]}`),
      technical && el('div', { style: 'color:var(--mute)' }, [f.coverage && `покрытие ${f.coverage.usable}/${f.coverage.expected}`,
        ...f.sources.map((s) => `${s.name} ${s.version}, ${s.locator}`)].filter(Boolean).join(' · ')),
      f.derived_by ? evidence(f.derived_by, index, technical, seen) : null)));
}

/* Файлы исходных данных, на которые опираются решения заключения. */
function dataFiles(finding, index) {
  const files = new Set();
  for (const id of finding.decision_ids) {
    for (const factId of index.decisions.get(id)?.evidence || []) {
      for (const s of index.facts.get(factId)?.sources || []) if (/\.(zip|csv)$/i.test(s.name)) files.add(s.name);
    }
  }
  return files.size ? el('p', { style: 'color:var(--mute)' }, 'Источник данных: ' + [...files].join(', ')) : null;
}

/* Сначала понятные основания, ниже — коды правил, ключи, версии и пути для проверки. */
function grounds(finding, text, index) {
  const tree = (technical) => { const seen = new Set(); return finding.decision_ids.map((id) => evidence(id, index, technical, seen)); };
  return lazy('Основания', 'grounds', () => [...tree(false), dataFiles(finding, index),
    lazy('Технические подробности', 'mono', () => [el('p', {}, text || ''), ...tree(true)])]);
}

/* Итоги выбранного объекта полосами от общего нуля; части парка отдельной таблицей, без сложения. */
function metricsView(report, assets, demo) {
  const { scope: s } = report.request;
  const headline = report.metrics.filter((f) => /^F\d\d\./.test(f.key) && typeof f.value !== 'boolean'
    && f.scope.period.start === s.period.start && f.scope.period.end === s.period.end);
  const all = headline.filter((f) => f.scope.object_id === s.object_id);
  // Один ключ может повторяться по диапазонам сравнения, а подписи диапазонов есть только в сводке.
  const repeats = new Map();
  for (const f of all) repeats.set(f.key, (repeats.get(f.key) || 0) + 1);
  const own = all.filter((f) => repeats.get(f.key) === 1);
  const energy = own.filter((f) => f.unit === 'kWh' && typeof f.value === 'number');
  const low = Math.min(0, ...energy.map((f) => f.value)), high = Math.max(0, ...energy.map((f) => f.value)), span = high - low || 1;
  const color = (f) => (f.key.endsWith('balance_kwh') ? 'var(--ink)' : f.value < 0 ? 'var(--cold)' : 'var(--gold)');
  const rows = own.map((f) => el('div', { class: 'ledger' },
    el('span', { class: 'name' }, [LABEL[f.key] || f.key, measure(f)[1]].filter(Boolean).join(', ')),
    el('div', { class: 'track' }, energy.includes(f) ? el('div', { style: `left:${(Math.min(f.value, 0) - low) / span * 100}%;width:${Math.abs(f.value) / span * 100}%;background:${color(f)};border-radius:${f.value < 0 ? '11px 0 0 11px' : '0 11px 11px 0'}` }) : null),
    el('strong', {}, measure(f)[0]),
    f.quality === 'valid' && !f.coverage ? null : el('span', { class: 'note' }, [QUALITY[f.quality], f.coverage && `${f.coverage.usable}/${f.coverage.expected}`].filter(Boolean).join(' · '))));
  const parts = headline.filter((f) => f.scope.object_id !== s.object_id);
  if (parts.length) {
    const isEnergy = (key) => parts.some((f) => f.key === key && (f.unit === 'kWh' || f.unit === 'MWh'));
    // Энергия идёт первой: иначе главный ответ уезжает за край широкой таблицы.
    const keys = [...new Set(parts.map((f) => f.key))].sort((a, b) => isEnergy(b) - isEnergy(a)), ids = [...new Set(parts.map((f) => f.scope.object_id))];
    rows.push(el('div', { class: 'scroll' }, el('table', {},
      el('thead', {}, el('tr', {}, el('th', {}, 'Объект'), ...keys.map((k) => el('th', {}, LABEL[k] || k)))),
      el('tbody', {}, ...ids.map((id) => el('tr', {}, el('td', {}, title(assets, id)), ...keys.map((k) => {
        const found = parts.filter((x) => x.key === k && x.scope.object_id === id);
        if (found.length > 1) return el('td', {}, `значений: ${found.length}`);
        return el('td', {}, found.length ? measure(found[0]).join(' ') : '—'); })))))));
  }
  for (const [key, count] of repeats) {
    if (count > 1) rows.push(el('p', { class: 'line' }, `${LABEL[key] || key}: значений — ${count}, по каналам или диапазонам. Подписи в сводке расчёта.`));
  }
  if (!rows.length) rows.push(el('p', { class: 'line' }, demo ? 'В демо числа по энергии есть только для всего парка за 2022 год.' : 'Числовых итогов в отчёте нет.'));
  return el('section', {}, ...rows);
}

/* Оговорка о причине нужна только там, где сервер её искал. */
const CAUSE = {
  confirmed: 'Причина подтверждена по критерию проверки.',
  supported: 'Есть свидетельства по отдельным интервалам. Общая причина за весь период не установлена.',
  unconfirmed: 'Причину по этим данным установить нельзя.',
  conflict: 'Есть противоречивые данные. Перед выводом о причине проверьте спорные интервалы.',
};

const stamp = (value) => value.slice(0, 16).replace('T', ' ');
function interval(period) {
  const end = period.end.slice(0, 10) === period.start.slice(0, 10)
    ? period.end.slice(11, 16) : stamp(period.end);
  return `${stamp(period.start)} — ${end} UTC`;
}

function reading(fact) {
  const quality = fact.quality === 'valid' ? '' : QUALITY[fact.quality];
  if (fact.value === null) return quality || 'нет данных';
  const value = ['F01.capacity_factor', 'F10.pressure_change'].includes(fact.key) ? number(fact.value * 100) + ' %'
    : measure(fact).join(' ').trim();
  return [value, quality].filter(Boolean).join(' · ');
}

/* Выработка по месяцам: по ряду столбиков на устройство в общем масштабе. */
function monthly(report, name) {
  const facts = report.metrics.filter((f) => f.key === 'F01.observed_mwh'
    && Date.parse(f.scope.period.end) - Date.parse(f.scope.period.start) <= 31 * 864e5);
  if (facts.length < 2) return null;
  const top = Math.max(...facts.map((f) => f.value ?? 0)) || 1;
  const devices = [...new Set(facts.map((f) => f.scope.object_id))];
  return el('div', { class: 'months' }, ...devices.map((device) => el('figure', {},
    el('figcaption', {}, name(device) + ', МВт·ч'),
    el('div', { class: 'bars' }, ...facts.filter((f) => f.scope.object_id === device).map((f) => {
      const month = f.scope.period.start.slice(0, 7);
      const value = f.value === null ? '—' : number(Math.round(f.value));
      return el('div', { class: f.quality === 'valid' ? '' : 'gap', title: `${month}: ${reading(f)}` },
        el('span', {}, value), el('i', { style: `height:${Math.max(0, f.value ?? 0) / top * 100}px` }), el('small', {}, month.slice(5)));
    })))));
}

/* Название вопроса в «кавычках» становится кнопкой, если вопрос доступен для этого объекта. */
function linked(text, state, ask) {
  return text.split(/(«[^»]+»)/).map((part) => {
    const option = part.startsWith('«') && state.options.find((o) => o.title === part.slice(1, -1));
    return option ? el('button', { type: 'button', class: 'link inline', onclick: () => ask(option.id) }, option.title) : part;
  });
}

/* Советы сработавших правил без повторов. Совет по всему периоду важнее совета по одному интервалу. */
function advices(related, index) {
  const unique = new Map();
  for (const item of related) {
    if (item.kind !== 'recommendation') continue;
    const context = index.facts.get(index.decisions.get(item.decision_ids[0])?.evidence[0])?.context;
    const text = plain(context && item.text.startsWith(context + '. ') ? item.text.slice(context.length + 2) : item.text);
    const span = Date.parse(item.scope.period.end) - Date.parse(item.scope.period.start);
    const known = unique.get(text) || { text, span: 0, devices: new Set() };
    known.span = Math.max(known.span, span);
    known.devices.add(item.scope.object_id);
    unique.set(text, known);
  }
  const widest = Math.max(0, ...[...unique.values()].map((item) => item.span));
  return [...unique.values()].filter((item) => item.span === widest).slice(0, 3);
}

/* Показатели вопроса построчно: по машине, периоду и контексту сравнения. */
function figures(goal, report, name) {
  const keys = (FIELDS[goal] || '').split(' ').map((field) => goal + '.' + field);
  const scope = report.request.scope;
  const rows = new Map();
  for (const fact of report.metrics) {
    if (!keys.includes(fact.key)) continue;
    const { object_id: device, period } = fact.scope;
    const context = fact.context || '';
    const id = JSON.stringify([device, period.start, period.end, context, fact.key === 'F09.episode_minutes']);
    const caption = [device !== scope.object_id && name(device),
      (period.start !== scope.period.start || period.end !== scope.period.end ||
       fact.key === 'F09.episode_minutes' || goal === 'F10') && interval(period),
      context && (goal === 'F03' ? name(context) : label(context))].filter(Boolean).join(' · ');
    if (!rows.has(id)) rows.set(id, { caption, facts: [] });
    rows.get(id).facts.push(fact);
  }
  // Итоги по машинам идут перед разбивкой по кодам, местам и сериям.
  const primary = (row) => row.facts.some((fact) => fact.key === keys[0]);
  return [...rows.values()].sort((left, right) => Number(primary(right)) - Number(primary(left)))
    .map(({ caption, facts }) => el('div', { class: 'answer-line' },
      caption && el('strong', { class: 'answer-caption' }, caption),
      ...facts.sort((left, right) => keys.indexOf(left.key) - keys.indexOf(right.key))
        .map((fact) => el('span', {}, label(fact.key) + ' ', el('b', {}, reading(fact)),
          fact.key === 'F14.present' && fact.coverage ? ' · пригодно ' + number(fact.coverage.usable) : null))));
}

const REVIEW_STATUS = {
  conflict: 'Противоречие', confirmed: 'Остановка подтверждена', supported: 'Есть поддержка',
  refuted: 'Уставка исключена', against: 'Есть доводы против',
  insufficient: 'Не хватает данных', unchecked: 'Сравнение исключено',
};
const REVIEW_UNITS = { interval: 'меток', episode: 'эпизодов', comparison: 'сравнений', period: 'объектов за период' };

/* Группы и статусы определяет сервер. У каждой машины свой набор примеров. */
function verificationPanel(outcome, index, name, links) {
  if (!outcome.verifications?.length) return null;
  const devices = new Map();
  for (const item of outcome.verifications) {
    const device = item.example.object_id;
    if (!devices.has(device)) devices.set(device, new Map());
    const groups = devices.get(device);
    if (!groups.has(item.hypothesis)) groups.set(item.hypothesis, []);
    groups.get(item.hypothesis).push(item);
  }
  function review(items) {
    const first = items[0];
    const totals = new Map();
    for (const item of items) totals.set(item.status, (totals.get(item.status) || 0) + item.count);
    const order = Object.keys(REVIEW_STATUS).filter(status => totals.has(status));
    const summary = el('span', { class: 'review-title' }, el('strong', {}, 'Версия · ' + first.statement),
      el('span', { class: 'review-counts' }, ...order.map(status =>
        el('span', { class: 'review-count', 'data-status': status },
          REVIEW_STATUS[status] + (first.unit === 'period' ? '' : ' · ' + number(totals.get(status)))))));
    return lazy(summary, 'review-body', () => [
      ...order.flatMap(status => items.filter(item => item.status === status).map(item =>
        el('div', { class: 'review-row' },
          el('b', {}, REVIEW_STATUS[status] + (item.unit === 'period' ? '' : ' · ' + REVIEW_UNITS[item.unit] + ' ' + number(item.count))),
          el('p', {}, named(item.reason)),
          el('p', { class: 'meaning' }, (item.count > 1 ? 'Первый пример · ' : '') + interval(item.example.period)),
          item.measurements && el('p', {}, named(item.measurements)),
          lazy('Данные проверки', 'grounds', () => [evidence(item.decision_id, index, true)])))),
      ...[...new Set(items.map(item => item.next_step))].map(action =>
        el('p', { class: 'advice' }, ...links(action))),
    ]);
  }
  return el('section', { class: 'verification' }, el('h4', {}, 'Проверка гипотез'),
    el('p', { class: 'meaning' }, outcome.verifications[0].unit === 'interval'
      ? 'Числа показывают количество десятиминутных меток. Одну метку проверяем по разным версиям. Складывать их между версиями нельзя.'
      : 'Проверено по версиям · ' + [...new Set(outcome.verifications.map(item =>
        ({ period: 'объекты за период', comparison: 'пары машин по диапазонам ветра',
           episode: 'эпизоды нагрева' })[item.unit]))].join(', ')),
    ...Array.from(devices, ([device, groups]) => {
      const render = () => Array.from(groups.values(), review);
      return devices.size === 1 ? el('div', {}, ...render()) : lazy(name(device), 'device-reviews', render);
    }));
}

/* Ответ словами приходит с сервера. Ниже — график, совет и свёрнутые цифры с основаниями. */
function questionResult(outcome, heading, report, index, name, links) {
  const goal = outcome.check.goal;
  const [lead, ...details] = outcome.answer || [];
  const lines = figures(goal, report, name);
  const related = report.findings.filter((item) => item.decision_ids.some((id) =>
    index.decisions.get(id)?.check.goal === goal));
  const seen = new Set();
  const proofs = related.filter((item) => {
    const text = item.scope.object_id + plain(item.text);
    return item.kind !== 'recommendation' && !seen.has(text) && seen.add(text);
  });
  const status = ['partial', 'insufficient', 'conflict'].includes(outcome.status) && STATUS[outcome.status];
  return el('article', { class: 'question-result', 'data-goal': goal },
    el('div', { class: 'answer-title' }, el('h3', {}, heading), status && el('span', {}, status)),
    lead ? el('p', { class: 'answer-lead' }, named(lead)) : !lines.length && el('p', {}, 'Ответа за выбранный период нет.'),
    details.length ? el('ul', { class: 'answer-details' }, ...details.map((text) => el('li', {}, named(text)))) : null,
    goal === 'F01' ? monthly(report, name) : null,
    ...(lead ? [] : lines),
    !outcome.verdict?.length && CAUSE[outcome.cause] && el('p', { class: 'meaning' }, CAUSE[outcome.cause]),
    verificationPanel(outcome, index, name, links),
    outcome.verdict?.length ? el('section', { class: 'verdict' },
      el('h4', {}, 'Окончательный вердикт'),
      el('strong', {}, named(outcome.verdict[0])),
      ...outcome.verdict.slice(1).map(text => el('p', {}, ...links(text)))) : null,
    ...advices(related, index).map(({ text, devices }) => {
      const others = [...devices].filter((device) => device !== report.request.scope.object_id).map(name);
      return el('p', { class: 'advice' }, el('b', {}, others.length ? `Что сделать (${others.join(', ')}). ` : 'Что сделать. '), ...links(text));
    }),
    lead && lines.length ? lazy('Показатели', '', () => lines) : null,
    proofs.length ? lazy('Почему такой вывод', '', () => proofs.slice(0, 20).map((item) => el('div', { class: 'proof' },
      el('p', {}, item.scope.object_id === report.request.scope.object_id ? '' : name(item.scope.object_id) + ': ', plain(item.text)),
      grounds(item, report.explanations[report.findings.indexOf(item)], index)))) : null);
}

function reportView(report, state, { demo, more, ask }) {
  const index = { facts: new Map(report.metrics.map((f) => [f.id, f])), decisions: new Map(report.decisions.map((d) => [d.id, d])) };
  const s = report.request.scope;
  const goalTitle = (id) => (state.options.find((o) => o.id === id) || { title: id }).title;
  const name = (id) => title(state.assets, id);
  const heading = name(s.object_id);
  // Одинаковое действие повторяется для каждого эпизода — в списке оставляем его один раз.
  const advised = new Set();
  const list = report.findings.map((finding, i) => ({ finding, text: report.explanations[i] })).filter(({ finding }) => {
    if (finding.kind !== 'recommendation') return true;
    const key = plain(finding.text);
    return !advised.has(key) && advised.add(key);
  });
  return [el('div', { class: 'rise report' },
    el('section', {}, el('h2', { class: 'head' }, heading), el('p', { style: 'color:var(--mute)' }, interval(s.period)),
      ...report.outcomes.map((o) => questionResult(o, goalTitle(o.check.goal), report, index, name,
        (text) => linked(text, state, ask)))),
    el('details', state.limit > 20 ? { class: 'audit', open: '' } : { class: 'audit' },
      el('summary', { class: 'link' }, 'Полный протокол проверки'),
      lazy('Все показатели и покрытие данных', '', () => [metricsView(report, state.assets, demo)]),
      list.length ? null : el('p', { class: 'line' }, 'Проверки завершены без заключений. Это не подтверждает исправность.'),
      ...list.slice(0, state.limit).map(({ finding, text }) => el('article', { class: 'finding' },
        el('div', { class: 'who' }, el('div', {}, name(finding.scope.object_id)), el('div', {}, KIND[finding.kind] || finding.kind),
          el('div', {}, interval(finding.scope.period))),
        el('div', { class: 'body' }, el('p', { style: 'font-size:18px' }, plain(finding.text)),
          grounds(finding, text, index)))),
      list.length > state.limit ? el('button', { type: 'button', class: 'link', onclick: more }, `Показать ещё (${list.length - state.limit})`) : null,
      el('details', {}, el('summary', { class: 'link' }, 'Сводка расчёта и версии знаний'),
        el('p', { class: 'mono pre' }, report.summary + '\n\n' + report.versions.map((v) => `${v.name} ${v.version} · ${v.locator}`).join('\n')))))];
}

/* Вращающийся ротор и счётчик секунд. Секунды скрыты от экранного диктора, чтобы он не читал каждую. */
function loadingView() {
  return el('div', { class: 'loading' }, el('div', { class: 'loader', 'aria-hidden': 'true' }, el('i'), el('i'), el('i')),
    el('div', {}, el('p', { role: 'status', class: 'answer-lead' }, 'Считаем ответ…'),
      el('p', { class: 'meaning', 'aria-hidden': 'true' }, 'Прошло ', el('span', { id: 'elapsed' }, '0'), ' с. Месяц считается несколько секунд, год по всему парку может занять больше минуты.')));
}

export function renderResult(state, actions) {
  const v = state.view;
  const line = (text, role) => el('p', { role, style: 'font-size:20px' }, text);
  document.getElementById('result').replaceChildren(...(
    v.status === 'ready' ? reportView(v.report, state, actions)
    : v.status === 'loading' ? [loadingView()]
    : v.status === 'failed' ? [line(v.error.message, 'alert')]
    : [line('Выберите турбину и нажмите «Рассчитать».')]));
}

export function setTheme(theme) {
  document.getElementById('app').classList.toggle('light', theme === 'light');
  document.getElementById('theme').textContent = theme === 'light' ? 'Тёмная тема' : 'Светлая тема';
  try { localStorage.setItem('theme', theme); } catch {}
}
