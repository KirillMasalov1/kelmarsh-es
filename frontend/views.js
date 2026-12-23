/* Отрисовка отчёта и состояний экрана. Тексты из API вставляются только как текст. */
import { GUIDE, STATUS, KIND, QUALITY, LABEL, UNIT, CHANNEL } from './labels.js';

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
function measure(fact) {                           // пропуск не равен нулю
  if (fact.value === null) return ['—', ''];
  if (typeof fact.value === 'boolean') return [fact.value ? 'да' : 'нет', ''];
  if (fact.unit === 'UTC') return [String(fact.value).slice(0, 16).replace('T', ' '), 'UTC'];
  if (fact.unit === 'kWh' && Math.abs(fact.value) >= 10000) return [number(fact.value / 1000), 'МВт·ч'];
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

const causeLabels = {
  confirmed: 'Причина подтверждена по критерию проверки.',
  supported: 'Для части измерений есть свидетельства в пользу остановки. Подробности ниже.',
  unconfirmed: 'Причину установить не удалось.',
  conflict: 'Свидетельства о причине расходятся.',
  no_deviation: 'В выбранном периоде отклонений вниз нет.',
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
  const value = fact.key === 'F01.capacity_factor' ? number(fact.value * 100) + ' %'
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

function questionResult(outcome, heading, report, index, name) {
  const goal = outcome.check.goal;
  const [fields, meaning, next] = GUIDE[goal] || ['', '', ''];
  const keys = fields.split(' ').map(field => goal + '.' + field);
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
  // Итоги по машинам должны идти перед разбивкой по кодам, местам и сериям.
  const primary = row => row.facts.some(fact => fact.key === keys[0]);
  const lines = [...rows.values()].sort((left, right) => Number(primary(right)) - Number(primary(left)));
  const visible = ['F03', 'F08', 'F09'].includes(goal)
    ? Math.max(4, lines.filter(primary).length) : 4;
  function line({ caption, facts }) {
    return el('div', { class: 'answer-line' },
      caption && el('strong', { class: 'answer-caption' }, caption),
      ...facts.sort((left, right) => keys.indexOf(left.key) - keys.indexOf(right.key))
        .map(fact => el('span', {}, label(fact.key) + ' ', el('b', {}, reading(fact)),
          fact.key === 'F14.present' && fact.coverage ? ' · пригодно ' + number(fact.coverage.usable) : null)));
  }
  const bars = goal === 'F01' ? monthly(report, name) : null;
  const related = report.findings.filter(item => item.decision_ids.some(id =>
    index.decisions.get(id)?.check.goal === goal));
  // Вывод за весь период важнее совета по отдельному десятиминутному интервалу.
  const span = (item) => Date.parse(item.scope.period.end) - Date.parse(item.scope.period.start);
  const ranked = [...related].sort((left, right) => span(right) - span(left));
  const status = outcome.cause && outcome.status === 'exhausted'
    ? 'расчёт выполнен' : STATUS[outcome.status] || outcome.status;
  const cause = causeLabels[outcome.cause];
  const noEpisodes = goal === 'F09' && lines.length && lines.every(row =>
    row.facts.some(fact => fact.key === 'F09.episode_count' && fact.value === 0));
  let advice = next;
  if (noEpisodes) advice = 'В сопоставимых интервалах серии не найдены. Проверьте другой период для сравнения.';
  if (goal === 'F09' && !lines.some(row => row.facts.some(fact =>
    fact.key === 'F09.comparable_hours' && fact.value > 0))) {
    advice = 'Проверьте доступность температуры, оборотов и мощности у соседних машин за тот же период.';
  }
  // Наблюдение и ограничение — первый пример, объяснения и действия — все разные тексты.
  const notes = [];
  let recommended = false;
  for (const [kind, limit] of [['observation', 1], ['hypothesis', 3], ['recommendation', 3], ['limitation', 1]]) {
    const unique = new Map();
    for (const item of ranked) {
      if (item.kind !== kind) continue;
      const text = plain(item.text);
      if (!unique.has(text)) unique.set(text, { item, devices: new Set() });
      unique.get(text).devices.add(item.scope.object_id);
    }
    for (const [text, { item, devices }] of [...unique].slice(0, limit)) {
      const others = [...devices].filter((device) => device !== scope.object_id).map(name);
      const title = kind === 'recommendation' ? 'что сделать' : kind === 'hypothesis' ? 'почему так может быть' : KIND[kind];
      recommended ||= kind === 'recommendation';
      notes.push(el('div', { class: kind === 'recommendation' ? 'advice' : '' }, el('p', {}, el('strong', {}, title + ' · '),
        others.length ? others.join(', ') + ' · ' : '', text),
        grounds(item, report.explanations[report.findings.indexOf(item)], index)));
    }
  }
  return el('article', { class: 'question-result', 'data-goal': goal },
    el('div', { class: 'answer-title' }, el('h3', {}, heading), el('span', {}, status)),
    cause && el('p', {}, cause),
    ...(bars ? [bars, lazy('Цифрами · строк ' + lines.length, '', () => lines.map(line))] : [
      ...lines.slice(0, visible).map(line),
      lines.length > visible && lazy('Ещё строк · ' + (lines.length - visible), '', () => lines.slice(visible).map(line))]),
    !lines.length && el('p', {}, 'Для этого вопроса нет числового итога за выбранный период.'),
    meaning && el('p', { class: 'meaning' }, meaning),
    ...notes,
    related.length > notes.length && el('p', { class: 'meaning' }, 'Здесь показана часть выводов. Все выводы и основания приведены ниже.'),
    advice && !recommended && el('p', { class: 'advice' }, el('strong', {}, 'Что проверить дальше · '), advice));
}

function reportView(report, state, { demo, more }) {
  const index = { facts: new Map(report.metrics.map((f) => [f.id, f])), decisions: new Map(report.decisions.map((d) => [d.id, d])) };
  const s = report.request.scope;
  const goalTitle = (id) => (state.options.find((o) => o.id === id) || { title: id }).title;
  const name = (id) => title(state.assets, id);
  const heading = 'Экспертное заключение · ' + name(s.object_id);
  // Одинаковое действие повторяется для каждого эпизода — в списке оставляем его один раз.
  const advised = new Set();
  const list = report.findings.map((finding, i) => ({ finding, text: report.explanations[i] })).filter(({ finding }) => {
    if (finding.kind !== 'recommendation') return true;
    const key = plain(finding.text);
    return !advised.has(key) && advised.add(key);
  });
  return [el('div', { class: 'rise report' },
    el('section', {}, el('h2', { class: 'head' }, heading), el('p', { style: 'color:var(--mute)' }, interval(s.period) + ' · конец периода не включён'),
      ...report.outcomes.map((o) => questionResult(o, goalTitle(o.check.goal), report, index, name))),
    lazy('Все показатели и покрытие данных', '', () => [metricsView(report, state.assets, demo)]),
    el('section', {}, el('h2', { class: 'sub' }, 'Все выводы и основания'),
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

export function renderResult(state, actions) {
  const v = state.view;
  const line = (text, role) => el('p', { role, style: 'font-size:20px' }, text);
  document.getElementById('result').replaceChildren(...(
    v.status === 'ready' ? reportView(v.report, state, actions)
    : v.status === 'loading' ? [line('Поднялся ветер, считаем…', 'status')]
    : v.status === 'failed' ? [line(v.error.message, 'alert')]
    : [line('Выберите турбину и нажмите «Рассчитать».')]));
}

export function setTheme(theme) {
  document.getElementById('app').classList.toggle('light', theme === 'light');
  document.getElementById('theme').textContent = theme === 'light' ? 'Тёмная тема' : 'Светлая тема';
  try { localStorage.setItem('theme', theme); } catch {}
}
