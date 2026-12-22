/* Отрисовка отчёта и состояний экрана. Тексты из API вставляются только как текст. */

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}
const STATUS = { resolved: 'ответ получен', insufficient: 'данных недостаточно', conflict: 'основания противоречат', exhausted: 'причина не доказана' };
const KIND = { observation: 'наблюдение', hypothesis: 'гипотеза', recommendation: 'рекомендация', limitation: 'ограничение' };
const QUALITY = { valid: 'пригодно', partial: 'частично', missing: 'пропуск', not_loaded: 'не загружено', suspect: 'сомнительно' };
const LABEL = {
  'F01.capacity_factor': 'КИУМ', 'F01.expected': 'Ожидалось интервалов', 'F01.observed_mwh': 'Выработка', 'F01.present': 'Интервалов с данными',
  'F02.positive_kwh': 'Недовыработка', 'F02.negative_kwh': 'Превышение', 'F02.balance_kwh': 'Баланс',
  'F02.largest_signed_residual_kwh': 'Наибольшее расхождение составляющих',
  'F03.common': 'Общих окон', 'F03.common_rank': 'Место на общих окнах', 'F03.loss_rank': 'Место по потерям',
  'F03.rank_changes': 'Изменили позицию', 'F03.shared_leaders': 'Общих лидеров',
  'F04.first': 'Первое событие', 'F04.last': 'Последнее событие', 'F04.records': 'Записей журнала', 'F04.unknown_ends': 'Событий без окончания',
  'F05.intervals': 'Отрезков остановки', 'F05.union_seconds': 'Время остановок',
  'F06.group_count': 'Групповых эпизодов связи', 'F07.deficit_kw': 'Максимальное отставание', 'F07.intervals': 'Интервалов с отставанием',
  'F08.closed_starts': 'Закрытых остановок', 'F08.peak_stops': 'Максимум остановок в окне', 'F08.repeated_types': 'Повторяющихся типов',
  'F09.comparable_hours': 'Сопоставимые наблюдения',
  'F11.count': 'Наблюдений в диапазоне', 'F11.days': 'Дней в диапазоне', 'F11.median_delta': 'Медианная разность',
  'F12.control_delta': 'Разность в контроле', 'F12.sector_delta': 'Разность в секторе',
  'F13.common': 'Общих интервалов', 'F13.difference_kwh': 'Разность экспорта', 'F13.farm_kwh': 'Экспорт турбин', 'F13.meter_kwh': 'Экспорт по счётчику',
  'F14.expected': 'Ожидалось значений', 'F14.journal_records': 'Записей в проверке данных', 'F14.longest_gap': 'Самый длинный разрыв', 'F14.present': 'Значений с данными',
};
const UNIT = { kWh: 'кВт·ч', kW: 'кВт', MWh: 'МВт·ч', count: '', s: 'с', h: 'ч', UTC: 'UTC' };
const number = (v) => (typeof v === 'number' ? v.toLocaleString('ru-RU', { maximumFractionDigits: 2 }) : String(v));
function measure(fact) {                           // пропуск не равен нулю
  if (fact.value === null) return ['—', ''];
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
const when = (p) => `${p.start.slice(0, 10)} — ${p.end.slice(0, 10)}, UTC`;

/* Основания строятся при первом раскрытии: в отчёте за год их слишком много для одной отрисовки. */
function lazyEvidence(finding, text, index) {
  const body = el('div', { class: 'mono' });
  const details = el('details', {}, el('summary', { class: 'link' }, 'Основания'), body);
  details.addEventListener('toggle', () => {
    if (details.open && !body.childElementCount) {
      body.append(el('p', {}, text || ''), ...finding.decision_ids.map((id) => evidence(id, index)).filter(Boolean));
    }
  });
  return details;
}

/* Основания: решение → факты → (derived_by) → решение, до исходных измерений. */
function evidence(decisionId, index, seen = new Set()) {
  const d = index.decisions.get(decisionId);
  if (!d || seen.has(decisionId)) return null;
  seen.add(decisionId);
  return el('div', {}, el('div', {}, `${d.rule.id} v${d.rule.version} · ${d.reason}`),
    ...d.evidence.map((id) => index.facts.get(id)).filter(Boolean).map((f) => el('div', { style: 'padding-left:14px' },
      el('div', {}, `${f.key} = ${measure(f).join(' ')} · ${QUALITY[f.quality] || f.quality}`),
      el('div', { style: 'color:var(--mute)' }, [f.coverage && `покрытие ${f.coverage.usable}/${f.coverage.expected}`,
        ...f.sources.map((s) => `${s.name} ${s.version}, ${s.locator}`)].filter(Boolean).join(' · ')),
      f.derived_by ? evidence(f.derived_by, index, seen) : null)));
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

function reportView(report, state, { demo, more }) {
  const index = { facts: new Map(report.metrics.map((f) => [f.id, f])), decisions: new Map(report.decisions.map((d) => [d.id, d])) };
  const s = report.request.scope;
  const goalTitle = (id) => (state.options.find((o) => o.id === id) || { title: id }).title;
  const name = (id) => title(state.assets, id);
  const short = report.metrics.find((f) => f.key === 'F02.positive_kwh' && f.scope.object_id === s.object_id && f.value !== null);
  const heading = short ? `${name(s.object_id)}: недовыработка ${number(Math.round(short.value / 1000))} МВт·ч` : name(s.object_id);
  const list = report.findings.map((finding, i) => ({ finding, text: report.explanations[i] }));
  return [el('div', { class: 'rise report' },
    el('section', {}, el('h2', { class: 'head' }, heading), el('p', { style: 'color:var(--mute)' }, when(s.period)),
      ...report.outcomes.map((o) => el('p', {}, `${goalTitle(o.check.goal)}: ${STATUS[o.status] || o.status}.`))),
    metricsView(report, state.assets, demo),
    el('section', {}, el('h2', { class: 'sub' }, 'Что нашлось'),
      list.length ? null : el('p', { class: 'line' }, 'Проверки завершены без заключений. Это не подтверждает исправность.'),
      ...list.slice(0, state.limit).map(({ finding, text }) => el('article', { class: 'finding' },
        el('div', { class: 'who' }, el('div', {}, name(finding.scope.object_id)), el('div', {}, KIND[finding.kind] || finding.kind)),
        el('div', { class: 'body' }, el('p', { style: 'font-size:18px' }, finding.text),
          lazyEvidence(finding, text, index)))),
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
