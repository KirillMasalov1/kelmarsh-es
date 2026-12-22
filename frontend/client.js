/* Транспорт по контракту client.d.ts. Ошибки API приходят как Problem {code, message},
   транспортные сбои отклоняют Promise. */

async function call(path, options) {
  const response = await fetch('/v1' + path, options);
  return response.json();
}

export const httpClient = {
  objects: () => call('/objects'),
  goals: (s) => call('/goals?' + new URLSearchParams({ object_id: s.object_id, start: s.period.start, end: s.period.end })),
  submit: (request) => call('/analyses', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request) }),
  retrieve: (id) => call('/analyses/' + encodeURIComponent(id)),
};
