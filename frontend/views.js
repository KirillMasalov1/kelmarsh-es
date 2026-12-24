/* Отрисовка отчёта и состояний экрана. Тексты из API вставляются только как текст. */
import { STATUS, KIND, QUALITY, LABEL, UNIT, CHANNEL } from './labels.js';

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
export function duration(seconds) {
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
  return el('div', {}, el('div', {}, technical ? `${d.rule.id} v${d.rule.version} · ${d.reason}` : d.reason),
    ...facts.map((f) => el('div', { style: 'padding-left:14px' },
      el('div', {}, technical
        ? `${f.key} = ${measure(f).join(' ')} · ${f.quality}`
        : `${label(f.key)}: ${measure(f).join(' ')}${f.quality === 'valid' ? '' : ' · ' + QUALITY[f.quality]}`),
      technical && el('div', { style: 'color:var(--mute)' }, [f.coverage && `покрытие ${f.coverage.usable}/${f.coverage.expected}`,
        ...f.sources.map((s) => `${s.name} ${s.version}, ${s.locator}`)].filter(Boolean).join(' · ')),
      f.derived_by ? evidence(f.derived_by, index, technical, seen) : null)));
}

/* Служебные переходы и параметры правил остаются в протоколе.
   Оценку версии и относящиеся к ней наблюдения возвращает сервер. */
function decisionExplanation(decision, index) {
  const review = index.verifications.get(decision.id);
  const findings = index.findingsByDecision.get(decision.id) || [];
  const scope = review?.example || decision.check.scope;
  const example = review?.count > 1 ? 'Один пример из группы · ' : '';
  const sections = [el('p', { class: 'meaning' },
    example + index.name(scope.object_id) + ' · ' + interval(scope.period))];

  function section(heading, ...lines) {
    const unique = [...new Set(lines.filter(Boolean))];
    if (unique.length) sections.push(el('div', { class: 'tree-explanation' },
      el('strong', {}, heading), ...unique.map(line => el('p', {}, line))));
  }

  if (review) {
    section('Почему так оценили версию', review.reason);
    section('Что зафиксировали', review.measurements);
    section('Что проверить дальше', review.next_step);
  } else {
    const facts = decision.evidence.map(id => index.facts.get(id))
      .filter(fact => fact && (LABEL[fact.key] || CHANNEL[fact.key]) && typeof fact.value !== 'string');
    const readings = facts.map(fact => label(fact.key) + ' — ' + reading(fact));
    section('Наблюдения', ...readings);
    section('Что это означает', ...findings.slice(1)
      .filter(item => item.kind !== 'recommendation').map(item => item.text));
    section('Что проверить дальше', ...findings.filter(item => item.kind === 'recommendation')
      .map(item => item.text));
  }
  section('Связанные вопросы', ...decision.follow_up.map(child => index.goalTitle(child.goal)));
  return sections;
}

/* Граф строится по зарегистрированным решениям. Дочерние шаги добавляются при раскрытии. */
function decisionTree(outcome, heading, index) {
  const panel = el('section', { class: 'tree-inspector', 'aria-live': 'polite' });
  const graph = el('div', { class: 'tree-graph' });
  const viewport = el('div', { class: 'tree-viewport', tabindex: '0',
    role: 'region', 'aria-label': 'Полотно дерева решений' }, graph);
  const marks = { matched: '✓', unmatched: '−', insufficient: '?', conflict: '!' };
  let selected;
  let scale = 1;

  function node({ id, title, status, outcome, children, inspect }, expanded = false) {
    const badge = el('span', { class: 'tree-badge', 'data-outcome': outcome || 'branch',
      'aria-hidden': 'true' }, marks[outcome] || id);
    const button = el('button', { type: 'button', class: 'tree-node-button',
      'aria-pressed': 'false', title: [title, status].filter(Boolean).join(' · ') }, badge,
      el('span', { class: 'tree-node-title' }, title),
      status ? el('small', {}, status) : null,
      children ? el('span', { class: 'tree-toggle', 'aria-hidden': 'true' }, expanded ? '−' : '+') : null);
    const branch = children ? el('div', { class: 'tree-children' }) : null;
    function setExpanded(open) {
      branch.hidden = !open;
      button.setAttribute('aria-expanded', String(open));
      button.querySelector('.tree-toggle').textContent = open ? '−' : '+';
      if (open && !branch.childElementCount) branch.append(...children());
    }
    function select() {
      const wasSelected = selected === button;
      if (selected) selected.setAttribute('aria-pressed', 'false');
      button.setAttribute('aria-pressed', 'true');
      selected = button;
      panel.replaceChildren(el('h4', {}, title));
      if (status) panel.append(el('p', {}, status));
      panel.append(...inspect());
      if (branch && (branch.hidden || wasSelected)) setExpanded(branch.hidden);
    }
    button.addEventListener('click', select);
    if (branch) setExpanded(expanded);
    return el('div', { class: 'tree-node' }, button, branch);
  }

  function checkNode(check, title, ancestors, status, expanded = false) {
    const key = checkKey(check);
    const repeated = ancestors.has(key);
    const path = new Set(ancestors).add(key);
    const decisions = repeated ? [] : index.byCheck.get(key) || [];
    return node({
      id: '？', title, status,
      children: decisions.length ? () => decisions.map(decision => decisionNode(decision, path)) : null,
      inspect: () => [
        el('p', {}, index.name(check.scope.object_id) + ' · ' + interval(check.scope.period)),
        ...(expanded ? (outcome.verdict || []).map(text => el('p', {}, text)) : []),
        ...(repeated ? [el('p', {}, 'Этот вопрос уже рассмотрен выше в той же ветви.')] : []),
        ...(!repeated && !decisions.length ? [el('p', {}, 'Для этого вопроса нет отдельных заключений.')] : []),
      ],
    }, expanded);
  }

  function decisionNode(decision, path) {
    const review = index.verifications.get(decision.id);
    const finding = index.findingsByDecision.get(decision.id)?.[0];
    const caption = review?.statement || finding?.text
      || (decision.follow_up.length === 1 ? 'Уточняющий вопрос' : 'Связанные проверки');
    const count = review?.count > 1 ? ' · ' + REVIEW_UNITS[review.unit] + ' ' + number(review.count) : '';
    return node({
      id: '↳',
      title: caption,
      status: review ? REVIEW_STATUS[review.status] + count : KIND[finding?.kind],
      outcome: review ? decision.outcome : null,
      children: decision.follow_up.length ? () => decision.follow_up.map(child =>
        checkNode(child, index.goalTitle(child.goal), path)) : null,
      inspect: () => decisionExplanation(decision, index),
    });
  }

  graph.append(checkNode(outcome.check, heading, new Set(), STATUS[outcome.status], true));
  requestAnimationFrame(() => {
    viewport.scrollLeft = (viewport.scrollWidth - viewport.clientWidth) / 2;
  });
  panel.append(el('p', { class: 'meaning' }, 'Выберите узел, чтобы увидеть основания и открыть следующую ветвь.'));
  const zoomLevel = el('output', { 'aria-live': 'polite' }, '100 %');
  function zoom(next) {
    const center = (viewport.scrollLeft + viewport.clientWidth / 2) / scale;
    scale = Math.max(0.5, Math.min(1.5, next));
    graph.style.zoom = String(scale);
    zoomLevel.textContent = Math.round(scale * 100) + ' %';
    viewport.scrollLeft = center * scale - viewport.clientWidth / 2;
  }
  return el('section', { class: 'decision-tree' },
    el('div', { class: 'tree-controls', 'aria-label': 'Масштаб дерева' },
      el('button', { type: 'button', class: 'link', 'aria-label': 'Уменьшить', onclick: () => zoom(scale - 0.1) }, '−'),
      zoomLevel,
      el('button', { type: 'button', class: 'link', 'aria-label': 'Увеличить', onclick: () => zoom(scale + 0.1) }, '+'),
      el('button', { type: 'button', class: 'link', onclick: () => zoom(1) }, '100 %')),
    viewport, panel);
}

function checkKey(check) {
  return JSON.stringify([check.goal, check.scope.object_id, check.scope.period.start, check.scope.period.end]);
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
function metricsView(report, assets) {
  const { scope: s } = report.request;
  const visible = new Set(report.outcomes.flatMap((outcome) => outcome.fields));
  const headline = report.metrics.filter((f) => visible.has(f.key) && typeof f.value !== 'boolean'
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
    if (count > 1) rows.push(el('p', { class: 'line' }, `${LABEL[key] || key}: значений — ${count}`));
  }
  if (!rows.length) rows.push(el('p', { class: 'line' }, 'Числовых итогов в отчёте нет.'));
  return el('section', {}, ...rows);
}

const stamp = (value) => value.slice(0, 16).replace('T', ' ');
function interval(period) {
  const end = period.end.slice(0, 10) === period.start.slice(0, 10)
    ? period.end.slice(11, 16) : stamp(period.end);
  return `${stamp(period.start)} — ${end} UTC`;
}

function reading(fact) {
  const quality = fact.quality === 'valid' ? '' : QUALITY[fact.quality];
  if (fact.value === null) return quality || 'нет данных';
  const value = fact.unit === '1' && typeof fact.value === 'number' ? number(fact.value * 100) + ' %'
    : measure(fact).join(' ').trim();
  return [value, quality].filter(Boolean).join(' · ');
}

/* Выработка по месяцам: по ряду столбиков на устройство в общем масштабе. */
function monthly(report, name, key) {
  const facts = report.metrics.filter((f) => f.key === key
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

/* Цель рекомендации задана правилом. Для проверки внутри отчёта показываем
   уже полученные оценки, сохраняя устройство и интервал каждого примера. */
function nextChecks(related, outcome, report, index, ask) {
  const actions = new Map();
  for (const item of related) {
    if (item.kind !== 'recommendation') continue;
    const key = item.related_goal || item.text;
    if (!actions.has(key)) actions.set(key, item);
  }
  if (!actions.size) return null;

  const scope = outcome.check.scope;
  const rows = [];
  for (const item of actions.values()) {
    const target = item.related_goal;
    const label = index.goalTitle(target);
    const existing = report.outcomes.some(result => result.check.goal === target);
    const reviews = (outcome.verifications || []).filter(review =>
      index.decisions.get(review.decision_id)?.check.goal === target);
    let action = null;
    if (reviews.length && !existing) {
      action = verificationPanel(reviews, index.name, label);
    } else if (target && target !== outcome.check.goal && index.available.has(target)) {
      const completed = index.byCheck.get(checkKey({ goal: target, scope }));
      if (!existing && completed?.length) {
        action = lazy('Посмотреть проверку · ' + label, 'grounds', () =>
          completed.map(decision => el('div', {},
            el('strong', {}, index.findingsByDecision.get(decision.id)?.[0]?.text || label),
            ...decisionExplanation(decision, index))));
      } else {
        action = el('button', { type: 'button', class: 'link', onclick: () => ask(target) },
          (existing ? 'К результату · ' : 'Проверить · ') + label);
      }
    }
    rows.push(el('div', { class: 'advice' }, el('p', {}, item.text), action));
  }
  return el('section', { class: 'next-checks' }, el('h4', {}, 'Продолжить диагностику'),
    el('small', {}, index.name(scope.object_id) + ' · ' + interval(scope.period)), ...rows);
}

/* Показатели вопроса построчно: по машине, периоду и контексту сравнения. */
function figures(keys, report, name) {
  const scope = report.request.scope;
  const rows = new Map();
  for (const fact of report.metrics) {
    if (!keys.includes(fact.key)) continue;
    const { object_id: device, period } = fact.scope;
    const context = fact.context || '';
    const id = JSON.stringify([device, period.start, period.end, context]);
    const caption = [device !== scope.object_id && name(device),
      (period.start !== scope.period.start || period.end !== scope.period.end) && interval(period),
      context && (label(context) === context ? name(context) : label(context))].filter(Boolean).join(' · ');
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
          fact.coverage && fact.unit === 'count' && fact.coverage.usable !== fact.coverage.expected ? ' · пригодно ' + number(fact.coverage.usable) : null))));
}

const REVIEW_STATUS = {
  conflict: 'Противоречие', confirmed: 'Остановка подтверждена', supported: 'Данные в пользу версии',
  refuted: 'Уставка исключена', against: 'Есть доводы против',
  insufficient: 'Не хватает данных', unchecked: 'Сравнение исключено',
};
const REVIEW_UNITS = { interval: 'интервалов', episode: 'эпизодов', comparison: 'сравнений', period: 'объектов за период' };

/* Группы и статусы определяет сервер. У каждой машины свой набор примеров. */
function verificationPanel(verifications, name, heading) {
  if (!verifications.length) return null;
  const devices = new Map();
  for (const item of verifications) {
    const device = item.example.object_id;
    if (!devices.has(device)) devices.set(device, new Map());
    const groups = devices.get(device);
    const key = item.unit + '/' + item.hypothesis;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  function review(items) {
    const first = items[0];
    const totals = new Map();
    for (const item of items) totals.set(item.status, (totals.get(item.status) || 0) + item.count);
    const order = Object.keys(REVIEW_STATUS).filter(status => totals.has(status));
    const summary = el('span', { class: 'review-title' },
      first.rank != null && el('span', { class: 'review-rank' }, first.rank + ' место '),
      el('strong', {}, first.statement),
      first.rank_reason && el('span', { class: 'review-reason' }, first.rank_reason),
      el('span', { class: 'review-counts' }, ...order.map(status =>
        el('span', { class: 'review-count', 'data-status': status },
          REVIEW_STATUS[status] + (first.unit === 'period' ? '' : ' · ' + number(totals.get(status)))))));
    return lazy(summary, 'review-body', () => [
      ...order.flatMap(status => items.filter(item => item.status === status).map(item =>
        el('div', { class: 'review-row' },
          el('b', {}, REVIEW_STATUS[status] + (item.unit === 'period' ? '' : ' · ' + REVIEW_UNITS[item.unit] + ' ' + number(item.count))),
          el('p', {}, item.reason),
          el('p', { class: 'meaning' }, (item.count > 1 ? 'Первый пример · ' : '') + interval(item.example.period)),
          item.measurements && el('p', {}, item.measurements)))),
      ...[...new Set(items.map(item => item.next_step))].map(action =>
        el('p', { class: 'advice' }, action)),
    ]);
  }
  return el('section', { class: 'verification' }, el('h4', {}, heading),
    verifications.some(item => item.rank != null) && el('p', { class: 'meaning' },
      'Выше версии с большей долей поддержки за период. При равной доле учитываем ',
      'долю прямых подтверждений, полноту проверки и число оценённых наблюдений. ',
      'Равные версии делят место. Место не означает вероятность неисправности.'),
    el('p', { class: 'meaning' }, verifications[0].unit === 'interval'
      ? 'Числа показывают количество десятиминутных интервалов. Один интервал проверяем по разным версиям. Складывать их между версиями нельзя.'
      : 'Проверено по версиям · ' + [...new Set(verifications.map(item =>
        ({ period: 'объекты за период', comparison: 'пары машин по диапазонам ветра',
           episode: 'эпизоды нагрева' })[item.unit]))].join(', ')),
    ...Array.from(devices, ([device, groups]) => {
      const render = () => {
        const rows = [...groups.values()];
        const byUnit = new Map();
        for (const items of rows) {
          const unit = items[0].unit;
          if (!byUnit.has(unit)) byUnit.set(unit, []);
          byUnit.get(unit).push(items);
        }
        return [...byUnit.values()].flatMap(list => list
          .sort(([a], [b]) => (a.rank ?? Infinity) - (b.rank ?? Infinity))
          .map(review));
      };
      return devices.size === 1 ? el('div', {}, ...render()) : lazy(name(device), 'device-reviews', render);
    }));
}

/* Ответ словами приходит с сервера. Ниже — график, совет и свёрнутые цифры с основаниями. */
function questionResult(outcome, heading, report, index, name, ask) {
  const goal = outcome.check.goal;
  const [lead, ...details] = outcome.answer || [];
  const lines = figures(outcome.fields, report, name);
  const related = report.findings.filter((item) => item.decision_ids.some((id) =>
    index.decisions.get(id)?.check.goal === goal));
  const seen = new Set();
  const proofs = related.filter((item) => {
    const text = item.scope.object_id + item.text;
    return item.kind !== 'recommendation' && !seen.has(text) && seen.add(text);
  });
  const status = ['partial', 'insufficient', 'conflict'].includes(outcome.status) && STATUS[outcome.status];
  const tree = lazy('Ход анализа', 'grounds', () => [
    decisionTree(outcome, heading, index),
    verificationPanel((outcome.verifications || []).filter(item => item.role !== 'diagnostic'),
      name, 'Промежуточные проверки'),
  ]);
  const showTree = el('button', { type: 'button', class: 'link', onclick: () => {
    tree.open = true;
    tree.querySelector('summary').focus();
  } }, 'Показать ход анализа');
  return el('article', { class: 'question-result', 'data-goal': goal, tabindex: '-1' },
    el('div', { class: 'answer-title' }, el('h3', {}, heading), status && el('span', {}, status), showTree),
    related.filter(item => item.kind === 'limitation').length
      ? el('p', { class: 'meaning' }, [...new Set(related.filter(item => item.kind === 'limitation')
        .map(item => item.text))].slice(0, 3).join(' ')) : null,
    outcome.verdict?.length ? el('section', { class: 'verdict' },
      el('h4', {}, 'Заключение'),
      el('strong', {}, outcome.verdict[0])) : null,
    lead ? el('p', { class: 'answer-lead' }, lead) : !lines.length && el('p', {}, 'Ответа за выбранный период нет.'),
    details.length ? el('ul', { class: 'answer-details' }, ...details.map((text) => el('li', {}, text))) : null,
    outcome.monthly ? monthly(report, name, outcome.monthly) : null,
    ...(lead ? [] : lines),
    verificationPanel((outcome.verifications || []).filter(item => item.role === 'diagnostic'),
      name, 'Возможные объяснения'),
    ...((outcome.verdict || []).slice(1).map(text => el('p', {}, text))),
    nextChecks(related, outcome, report, index, ask),
    tree,
    lead && lines.length ? lazy('Показатели', '', () => lines) : null,
    proofs.length ? lazy('Почему такой вывод', '', () => proofs.slice(0, 20).map((item) => el('div', { class: 'proof' },
      el('p', {}, item.scope.object_id === report.request.scope.object_id ? '' : name(item.scope.object_id) + ': ', item.text),
      ...item.decision_ids.flatMap(id => {
        const decision = index.decisions.get(id);
        return decision ? decisionExplanation(decision, index) : [];
      })))) : null);
}

/* В описании пропусков сервер указывает канал и виды непригодных показаний. */
function findingText(text) {
  return text.replace(/\b\w+_measurements\.\w+/g, key => CHANNEL[key] || 'Измеряемый показатель')
    .replace(/\b(missing|not_loaded|partial|suspect)(?= — )/g, code => QUALITY[code]);
}

/* Сводка использует отметки из отчёта. Один переход открывает полный
   результат цели со всеми оценками, включая противоречащие свидетельства. */
function periodSummary(report, index, ask) {
  const deviations = [];
  const limits = [];
  const checks = [];
  const limitations = new Map();
  const advice = new Map();
  for (const finding of report.findings) {
    if (!['limitation', 'recommendation'].includes(finding.kind)) continue;
    const messages = finding.kind === 'limitation' ? limitations : advice;
    for (const id of finding.decision_ids) {
      const goal = index.decisions.get(id)?.check.goal;
      if (!messages.has(goal)) messages.set(goal, finding.text);
    }
  }
  for (const outcome of report.outcomes) {
    const goal = outcome.check.goal;
    const heading = index.goalTitle(goal);
    const open = label => el('button', {
      type: 'button', class: 'link', onclick: () => ask(goal),
    }, label);
    const reviews = outcome.verifications;
    const observations = new Map();
    for (const review of reviews) {
      if (!review.highlighted || observations.has(review.hypothesis)) continue;
      observations.set(review.hypothesis, review);
    }
    if (outcome.highlighted || observations.size) {
      const step = observations.values().next().value?.next_step || advice.get(goal);
      deviations.push(el('article', { class: 'period-card' },
        el('h4', {}, heading),
        outcome.answer.length ? el('p', {}, outcome.answer[0]) : null,
        ...Array.from(observations.values(), review => el('div', {},
          el('p', {}, review.statement),
          el('small', {}, 'Пример · ' + index.name(review.example.object_id) + ' · ' + interval(review.example.period)),
          el('p', {}, review.reason))),
        step && el('p', { class: 'period-step' }, step),
        open('Подробнее и ход анализа')));
    }
    const conflict = reviews.find(item => item.status === 'conflict');
    const missing = reviews.find(item => item.status === 'insufficient');
    const limited = ['partial', 'insufficient', 'conflict', 'exhausted'].includes(outcome.status);
    const reason = conflict?.reason || limitations.get(goal) || missing?.reason ||
      (limited && STATUS[outcome.status]);
    if (reason) limits.push(el('div', { class: 'period-limit' }, open(heading), el('p', {}, reason)));
    checks.push(el('div', { class: 'period-check' }, open(heading),
      el('small', {}, STATUS[outcome.status])));
  }
  return el('section', { class: 'period-summary' },
    el('h3', {}, 'Обнаруженные отклонения'),
    deviations.length ? el('div', { class: 'period-grid' }, ...deviations)
      : el('p', {}, 'По доступным данным отклонений для сводки не выявлено.'),
    el('h3', {}, 'Ограничения анализа'),
    ...(limits.length ? limits : [el('p', {}, 'По выполненным проверкам ограничений не отмечено.')]),
    el('details', {}, el('summary', { class: 'link' }, 'Выполненные проверки · ' + checks.length), ...checks));
}

function reportView(report, state, { more, ask, overview }) {
  report = { ...report, findings: report.findings.map(finding => ({
    ...finding, text: findingText(finding.text),
  })) };
  const index = { facts: new Map(report.metrics.map((f) => [f.id, f])), decisions: new Map(report.decisions.map((d) => [d.id, d])) };
  const s = report.request.scope;
  const goalTitle = id => state.options.find(option => option.id === id)?.title || 'Дополнительная проверка';
  const name = (id) => title(state.assets, id);
  index.available = new Set(state.options.map(option => option.id));
  index.name = name;
  index.goalTitle = goalTitle;
  index.verifications = new Map(report.outcomes.flatMap(outcome =>
    (outcome.verifications || []).map(item => [item.decision_id, item])));
  index.findingsByDecision = new Map();
  for (const finding of report.findings) {
    for (const id of finding.decision_ids) {
      if (!index.findingsByDecision.has(id)) index.findingsByDecision.set(id, []);
      index.findingsByDecision.get(id).push(finding);
    }
  }
  index.byCheck = new Map();
  for (const decision of report.decisions) {
    if (!decision.follow_up.length && !index.verifications.has(decision.id)
        && !index.findingsByDecision.has(decision.id)) continue;
    const key = checkKey(decision.check);
    if (!index.byCheck.has(key)) index.byCheck.set(key, []);
    index.byCheck.get(key).push(decision);
  }
  const heading = name(s.object_id);
  const comprehensive = report.request.mode === 'comprehensive';
  const detail = state.view.detail;
  const outcomes = comprehensive
    ? report.outcomes.filter(outcome => outcome.check.goal === detail)
    : report.outcomes;
  const companions = state.options.find(option => option.id === detail)?.companions || [];
  const related = companions.filter(goal => report.outcomes.some(item => item.check.goal === goal));
  // Одинаковое действие повторяется для каждого эпизода — в списке оставляем его один раз.
  const advised = new Set();
  const list = report.findings.map((finding, i) => ({ finding, text: report.explanations[i] })).filter(({ finding }) => {
    if (finding.kind !== 'recommendation') return true;
    const key = finding.text;
    return !advised.has(key) && advised.add(key);
  });
  return [el('div', { class: 'rise report' },
    el('section', {}, el('h2', { class: 'head' }, heading), el('p', { style: 'color:var(--mute)' }, interval(s.period)),
      comprehensive && (detail
        ? el('button', { type: 'button', class: 'link period-back', onclick: overview }, '← К сводке за период')
        : periodSummary(report, index, ask)),
      ...outcomes.map(outcome => questionResult(outcome, goalTitle(outcome.check.goal), report, index, name, ask)),
      related.length ? el('div', { class: 'work-tools' }, 'Связанные результаты',
        ...related.map(goal => el('button', {
          type: 'button', class: 'link', onclick: () => ask(goal),
        }, goalTitle(goal)))) : null),
    el('details', state.limit > 20 ? { class: 'audit', open: '' } : { class: 'audit' },
      el('summary', { class: 'link' }, 'Полный протокол проверки'),
      lazy('Все показатели и покрытие данных', '', () => [metricsView(report, state.assets)]),
      list.length ? null : el('p', { class: 'line' }, 'Проверки завершены без заключений. Это не подтверждает исправность.'),
      ...list.slice(0, state.limit).map(({ finding, text }) => el('article', { class: 'finding' },
        el('div', { class: 'who' }, el('div', {}, name(finding.scope.object_id)), el('div', {}, KIND[finding.kind] || finding.kind),
          el('div', {}, interval(finding.scope.period))),
        el('div', { class: 'body' }, el('p', { style: 'font-size:18px' }, finding.text),
          grounds(finding, text, index)))),
      list.length > state.limit ? el('button', { type: 'button', class: 'link', onclick: more }, `Показать ещё (${list.length - state.limit})`) : null,
      el('details', {}, el('summary', { class: 'link' }, 'Сводка расчёта и версии знаний'),
        el('p', { class: 'mono pre' }, report.summary + '\n\n' + report.versions.map((v) => `${v.name} ${v.version} · ${v.locator}`).join('\n')))))];
}

/* Вращающийся ротор и счётчик секунд. Секунды скрыты от экранного диктора, чтобы он не читал каждую. */
function loadingView() {
  return el('div', { class: 'loading' }, el('div', { class: 'loader', 'aria-hidden': 'true' }, el('i'), el('i'), el('i')),
    el('div', {}, el('p', { role: 'status', class: 'answer-lead' }, 'Считаем ответ…'),
      el('p', { class: 'meaning', 'aria-hidden': 'true' }, 'Прошло ', el('span', { id: 'elapsed' }, '0'), ' с')));
}

export function renderResult(state, actions) {
  const v = state.view;
  document.getElementById('result').replaceChildren(...(
    v.status === 'ready' ? reportView(v.report, state, actions)
    : v.status === 'loading' ? [loadingView()]
    : v.status === 'failed' ? [el('p', { role: 'alert' }, v.error.message)]
    : []));
}

export function setTheme(theme) {
  document.documentElement.classList.toggle('light', theme === 'light');
  document.getElementById('theme').textContent = theme === 'light' ? 'Тёмная тема' : 'Светлая тема';
  try { localStorage.setItem('theme', theme); } catch {}
}
