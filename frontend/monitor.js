/* Окна ролей: графики и сводка для ремонтника, мощность турбин для аналитика.
   Сводка парка приходит из /v1/fleet-power, графики из /v1/series. */
import { isProblem } from './client.js';
import { CHANNEL, UNIT } from './labels.js';
import { el } from './views.js';

const POWER = 'turbine_measurements.power_kw';
// Что открыть первым, если такие каналы есть у объекта. Остальные выбираются из списка.
const FIRST = [POWER, 'turbine_measurements.wind_speed_ms', 'turbine_measurements.oil_c', 'turbine_measurements.rotor_rpm'];
const LIMIT = 4;
const TEN_MINUTES = 600000;

const unit = (u) => UNIT[u] ?? u ?? '';
const number = (v) => (v === null ? '—' : v.toLocaleString('ru-RU', { maximumFractionDigits: 1 }));
const stamp = (ms) => new Date(ms).toISOString().slice(0, 16).replace('T', ' ');
const iso = (ms) => new Date(ms).toISOString().replace('.000Z', 'Z');
const svg = (name, props = {}, ...children) => {
  const node = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const [key, value] of Object.entries(props)) node.setAttribute(key, value);
  node.append(...children);
  return node;
};

/* Линия среднего и полоса от минимума до максимума. Пропуск разрывает линию. */
function plot(series, width, height, range, domain) {
  const [from, to] = range, [low, high] = domain;
  const x = (ms) => (ms - from) / (to - from) * width;
  const y = (v) => height - (v - low) / (high - low || 1) * height;
  const runs = [[]];
  for (const point of series.points) {
    if (point.value === null) runs.push([]);
    else runs.at(-1).push({ ...point, at: x(Date.parse(point.start) + series.step_seconds * 500) });
  }
  return runs.filter((run) => run.length).flatMap((run) => (run.length === 1
    ? [svg('circle', { cx: run[0].at, cy: y(run[0].value), r: 2.5, class: 'dot' })]
    : [svg('path', { class: 'band', d: 'M' + run.map((p) => `${p.at},${y(p.maximum)}`).join('L')
        + 'L' + [...run].reverse().map((p) => `${p.at},${y(p.minimum)}`).join('L') + 'Z' }),
      svg('path', { class: 'trace', d: 'M' + run.map((p) => `${p.at},${y(p.value)}`).join('L') })]));
}

function bounds(list) {
  const values = list.flatMap((s) => s.points).filter((p) => p.value !== null).flatMap((p) => [p.minimum, p.maximum]);
  if (!values.length) return [0, 1];
  return [Math.min(0, ...values), Math.max(...values) || 1];
}

/* Один график на канал: перекрестие с подсказкой, выделение мышью увеличивает отрезок. */
function chart(series, title, range, zoom = null) {
  const width = Math.max(280, Math.min(1070, document.documentElement.clientWidth - 60)), height = 150, left = 54;
  const inner = width - left;
  const domain = bounds([series]);
  const cross = svg('line', { class: 'cross', y1: 0, y2: height, x1: -9, x2: -9 });
  const selection = svg('rect', { class: 'selection', y: 0, height, width: 0 });
  const tip = el('div', { class: 'tip', hidden: '' });
  const area = svg('rect', { width: inner, height, fill: 'transparent' });
  const grid = [0, .5, 1].flatMap((share) => {
    const y = height * (1 - share);
    const text = svg('text', { x: -8, y: y + 4, 'text-anchor': 'end' });
    text.textContent = number(domain[0] + (domain[1] - domain[0]) * share);
    return [svg('line', { class: 'gridline', x1: 0, x2: inner, y1: y, y2: y }), text];
  });
  const marks = [0, .25, .5, .75, 1].map((share) => {
    const text = svg('text', { x: inner * share, y: height + 18, 'text-anchor': share === 0 ? 'start' : share === 1 ? 'end' : 'middle' });
    const at = range[0] + (range[1] - range[0]) * share;
    text.textContent = range[1] - range[0] > 3 * 864e5 ? stamp(at).slice(0, 10) : stamp(at).slice(5);
    return text;
  });
  const node = svg('svg', { width, height: height + 24, role: 'img', 'aria-label': title },
    svg('g', { transform: `translate(${left},6)` }, ...grid, ...marks, selection,
      ...plot(series, inner, height, range, domain), cross, area));
  const position = (event) => Math.max(0, Math.min(inner, event.clientX - area.getBoundingClientRect().left));
  const time = (px) => range[0] + px / inner * (range[1] - range[0]);
  let anchor = null;
  area.addEventListener('pointerdown', (event) => { if (zoom) anchor = position(event); area.setPointerCapture(event.pointerId); });
  area.addEventListener('pointermove', (event) => {
    const px = position(event);
    cross.setAttribute('x1', px); cross.setAttribute('x2', px);
    if (anchor !== null) { selection.setAttribute('x', Math.min(anchor, px)); selection.setAttribute('width', Math.abs(px - anchor)); }
    const index = Math.min(series.points.length - 1, Math.floor((time(px) - range[0]) / (series.step_seconds * 1000)));
    const point = series.points[index];
    if (!point) return;
    tip.hidden = false;
    tip.style.left = Math.min(left + px + 12, width - 190) + 'px';
    tip.replaceChildren(el('div', {}, stamp(Date.parse(point.start)) + ' UTC'),
      point.value === null ? el('b', {}, point.quality === 'not_loaded' ? 'не загружено' : 'пропуск')
        : el('b', {}, `${number(point.value)} ${unit(series.unit)}`),
      point.value !== null && series.step_seconds > 600 ? el('div', {}, `от ${number(point.minimum)} до ${number(point.maximum)}`) : '');
  });
  area.addEventListener('pointerleave', () => { tip.hidden = true; cross.setAttribute('x1', -9); cross.setAttribute('x2', -9); });
  area.addEventListener('pointerup', (event) => {
    const px = position(event), begin = anchor;
    anchor = null; selection.setAttribute('width', 0);
    if (begin !== null && Math.abs(px - begin) > 8) zoom(time(Math.min(begin, px)), time(Math.max(begin, px)));
  });
  return el('figure', { class: 'chart' }, el('figcaption', {}, [title, unit(series.unit)].filter(Boolean).join(', ')), node, tip);
}

let ticket = 0;
let shown = { object: null, chosen: [], zoom: null, redraw: () => {} };
addEventListener('resize', () => shown.redraw());

/* Окно ремонтника: каналы выбранного узла, графики, сводка за показанный отрезок. */
async function monitoring(root, context, own) {
  const { client, object, assets, period, select } = context;
  const channels = await client.channels(object);
  if (own !== ticket) return;
  if (isProblem(channels)) { root.replaceChildren(el('p', { role: 'alert' }, channels.message)); return; }
  const head = el('h2', { class: 'sub' }, 'Мониторинг · ' + (assets.get(object)?.title ?? object));
  if (!channels.length) {
    const turbines = [...assets.values()].filter((asset) => asset.passport);
    root.replaceChildren(head, el('p', {}, 'Нет доступных каналов.'),
      el('div', { class: 'chips' }, ...turbines.map((a) => el('button', { type: 'button', class: 'chip', onclick: () => select(a.id) }, a.title))));
    return;
  }
  const name = (id) => CHANNEL[id] || channels.find((c) => c.id === id)?.title || id;
  if (shown.object !== object) {
    const preferred = FIRST.filter((id) => channels.some((c) => c.id === id));
    shown = { ...shown, object, zoom: null, chosen: (preferred.length ? preferred : channels.map((c) => c.id)).slice(0, LIMIT) };
  }
  const start = Date.parse(period.start);
  const end = Date.parse(period.end);
  if (shown.start !== start || shown.end !== end) {
    shown = { ...shown, start, end, zoom: null };
  }
  const range = shown.zoom ?? [start, end];
  const data = shown.chosen.length
    ? await client.series({ object_id: object, period: { start: iso(range[0]), end: iso(range[1]) } }, shown.chosen) : [];
  if (own !== ticket) return;
  if (isProblem(data)) { root.replaceChildren(head, el('p', { role: 'alert' }, data.message)); return; }
  const again = () => renderWorkspace('mechanic', context);
  const zoom = (from, to) => {
    const round = (ms) => Math.round(ms / TEN_MINUTES) * TEN_MINUTES;
    const left = Math.max(start, Math.min(round(from), end - 6 * TEN_MINUTES));
    const right = Math.min(end, Math.max(round(to), left + 6 * TEN_MINUTES));
    shown.zoom = [left, right];
    again();
  };
  const add = el('select', { class: 'f', 'aria-label': 'Добавить показатель' }, el('option', { value: '' }, 'добавить показатель…'),
    ...channels.filter((c) => !shown.chosen.includes(c.id)).map((c) => el('option', { value: c.id }, name(c.id))));
  add.addEventListener('change', () => { if (add.value) { shown.chosen = [...shown.chosen, add.value].slice(-LIMIT); again(); } });
  const draw = () => {
    const step = data[0] ? data[0].step_seconds / 60 : 0;
    root.replaceChildren(head,
      el('p', { class: 'hint' }, `${stamp(range[0])} — ${stamp(range[1])} UTC`
        + (step ? ` · точка = ${step < 120 ? step + ' мин' : number(step / 60) + ' ч'}` : '')),
      el('div', { class: 'chips' }, ...shown.chosen.map((id) => el('button', { type: 'button', class: 'chip', title: 'Убрать график',
        onclick: () => { shown.chosen = shown.chosen.filter((c) => c !== id); again(); } }, name(id) + ' ×')), add,
        shown.zoom && el('button', { type: 'button', class: 'link', onclick: () => { shown.zoom = null; again(); } }, 'Весь период')),
      ...data.map((series) => chart(series, name(series.key), range, zoom)),
      data.length ? el('div', { class: 'scroll' }, el('table', {},
        el('thead', {}, el('tr', {}, ...['Показатель', 'Последний интервал', 'Среднее', 'Минимум', 'Максимум', 'Значений'].map((t) => el('th', {}, t)))),
        el('tbody', {}, ...data.map((series) => {
          const { mean, minimum, maximum, count } = series.summary;
          const last = series.points.findLast((point) => point.count > 0);
          return el('tr', {}, el('td', {}, [name(series.key), unit(series.unit)].filter(Boolean).join(', ')),
            el('td', { title: last ? stamp(Date.parse(last.start)) + ' UTC' : '' }, number(last?.value ?? null)),
            el('td', {}, number(mean)), el('td', {}, number(minimum)), el('td', {}, number(maximum)), el('td', {}, number(count)));
        })))) : '');
  };
  shown.redraw = draw;
  draw();
}

/* Окно аналитика: средняя мощность каждой турбины за период в общем масштабе. */
async function fleet(root, context, own) {
  const { client, object, assets, period, select } = context;
  const rows = await client.fleetPower(period);
  if (own !== ticket) return;
  const head = el('h2', { class: 'sub glow' }, 'Как работают турбины');
  if (isProblem(rows)) {
    root.replaceChildren(head, el('p', { role: 'alert' }, rows.message));
    return;
  }
  const tiles = rows.map(({ device_id, mean_kw, count, expected }) =>
    el('button', { type: 'button', class: 'tile', onclick: () => select(device_id),
      'aria-pressed': String(device_id === object) },
    el('span', {}, assets.get(device_id)?.title ?? device_id),
    el('strong', {}, number(mean_kw)),
    el('span', { class: 'hint' }, 'кВт в среднем · ' + count + ' из ' + expected)));
  root.replaceChildren(head, el('div', { class: 'tiles' }, ...tiles));

  let selected = assets.get(object);
  while (selected && !selected.passport) selected = assets.get(selected.parent);
  const focus = rows.find((row) => row.device_id === selected?.id)
    ?? rows.find((row) => row.count > 0);
  if (!focus?.count) {
    root.append(el('p', {}, 'За выбранный период нет показаний мощности.'));
    return;
  }

  const device = focus.device_id;
  let data;
  try {
    data = await client.series({ object_id: device, period }, [POWER]);
  } catch {
    if (own === ticket) root.append(el('p', { role: 'alert' }, 'Не удалось загрузить график.'));
    return;
  }
  if (own !== ticket) return;
  if (isProblem(data) || !data.length) {
    root.append(el('p', { role: 'alert' }, data.message ?? 'Нет ряда мощности.'));
    return;
  }
  const range = [Date.parse(period.start), Date.parse(period.end)];
  root.append(chart(data[0], 'Мощность по времени · ' + (assets.get(device)?.title ?? device), range));
}

let rain = null;
/* Купюры сыплются над пейзажем, пока открыто окно аналитика, и не уходят ниже мельниц. */
function money(on) {
  clearInterval(rain); rain = null;
  document.querySelector('.rain')?.remove();
  if (!on || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const layer = el('div', { class: 'rain', 'aria-hidden': 'true' });
  const scene = document.getElementById('sceneBox');
  scene.append(layer);
  rain = setInterval(() => {
    if (document.hidden || layer.childElementCount >= 24) return;
    const note = el('span', { class: 'banknote' }, '£');
    note.style.left = 2 + Math.random() * 94 + '%';
    note.style.top = '-30px';
    layer.append(note);
    const tilt = Math.random() * 60 - 30;
    note.animate([{ transform: `rotate(${tilt}deg)`, opacity: .9 },
      { transform: `translate(${Math.random() * 120 - 60}px, ${scene.clientHeight + 60}px) rotate(${-tilt * 3}deg)`, opacity: .5 }],
    { duration: 4000 + Math.random() * 3000 }).onfinish = () => note.remove();
  }, 260);
}

let showing = null;
/* Показать окно роли. context = null очищает окно, например при неверном периоде. */
export function renderWorkspace(role, context) {
  const root = document.getElementById('panel');
  if (role !== showing) { showing = role; money(role === 'analyst'); }
  root.className = 'in workspace ' + role;
  const own = ++ticket;
  shown.redraw = () => {};
  if (!context?.object) { root.replaceChildren(); return; }
  root.replaceChildren(el('p', { class: 'hint', role: 'status' }, 'Загружаем показания…'));
  (role === 'analyst' ? fleet : monitoring)(root, context, own)
    .catch(() => {
      if (own === ticket) root.replaceChildren(el('p', { role: 'alert' }, 'Не удалось получить показания.'));
    });
}
