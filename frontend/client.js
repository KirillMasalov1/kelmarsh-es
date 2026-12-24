/* Транспорт по контракту client.d.ts. Ошибки API приходят как Problem {code, message},
   транспортные сбои отклоняют Promise. */

export function isProblem(response) {
  return typeof response?.code === 'string' && typeof response.message === 'string';
}

async function call(path, options) {
  const response = await fetch('/v1' + path, options);
  return response.json();
}

export const httpClient = {
  fleetPower: (period) => call('/fleet-power?' + new URLSearchParams(period)),
  objects: () => call('/objects'),
  goals: (s) => call('/goals?' + new URLSearchParams({ object_id: s.object_id, start: s.period.start, end: s.period.end })),
  journal: (scope, search, page) => call('/journal?' + new URLSearchParams({
    object_id: scope.object_id, ...scope.period, search, page,
  })),
  channels: (id) => call('/channels?' + new URLSearchParams({ object_id: id })),
  series: (s, channels) => call('/series?' + new URLSearchParams([['object_id', s.object_id], ['start', s.period.start],
    ['end', s.period.end], ...channels.map((c) => ['channel', c])])),
  submit: (request) => call('/analyses', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request) }),
  retrieve: (id) => call('/analyses/' + encodeURIComponent(id)),
};
