/* Демо: те же формы ответов. Настоящие только три итога по парку за 2022 год, остальное пример. */
export function demoClient() {
  const tasks = new Map();
  const asset = (id, title, parent, class_id) => ({ id, title, parent, class_id });
  const assets = [asset('farm/kelmarsh', 'Kelmarsh', null, 'Farm'),
    ...[1, 2, 3, 4, 5, 6].map((n) => asset(String(n), 'Kelmarsh ' + n, 'farm/kelmarsh', 'Turbine'))];
  const report = (request) => {
    const scope = request.scope, period = scope.period, object = scope.object_id;
    const farm = object === 'farm/kelmarsh';
    const year = period.start.startsWith('2022-01-01') && period.end.startsWith('2023-01-01');
    const at = (id) => ({ object_id: id, period });
    const source = { name: 'демо', version: '1', locator: 'значения для примера' };
    const fact = (id, obj, key, value, unit, quality = 'valid') => ({ id, scope: at(obj), key, value, unit, quality, coverage: null, sources: [source], derived_by: null });
    const metrics = [fact('f4', '1', 'turbine_measurements.power_kw', 812, 'kW'), fact('f5', '1', 'turbine_measurements.potential_kw', 774, 'kW'),
      fact('f6', '6', 'turbine_measurements.downtime_kwh', 96, 'kWh')];
    if (farm && year) metrics.push(fact('f1', object, 'F02.positive_kwh', 2991080, 'kWh', 'partial'),
      fact('f2', object, 'F02.negative_kwh', -1129050, 'kWh', 'partial'), fact('f3', object, 'F02.balance_kwh', 1862020, 'kWh', 'partial'));
    const decision = (id, obj, rule, evidence, reason) => ({ id, check: { goal: 'F02', scope: at(obj) },
      rule: { id: rule[0], version: rule[1], goal: 'F02', requires: [], parameters: [], source }, outcome: 'matched', evidence, reason, follow_up: [] });
    const all = [['1', 'observation', 'Турбина выдала больше, чем предсказывала модель.', 'd1'],
      ['6', 'observation', 'Часть потерь в исходных данных отнесена к простою.', 'd2']];
    const findings = all.filter((x) => farm || x[0] === object).map(([obj, kind, text, d]) => ({ scope: at(obj), kind, text, decision_ids: [d] }));
    return { request, versions: [{ name: 'knowledge', version: 'demo', locator: 'demo' }], metrics, findings,
      decisions: [decision('d1', '1', ['LOSS.R01', '2'], ['f4', 'f5'], 'Сравнение фактической мощности с потенциальной'),
        decision('d2', '6', ['LOSS.R02', '1'], ['f6'], 'Компонента простоя больше нуля')],
      summary: 'Демо-отчёт. Настоящий расчёт появится, когда интерфейс раздаёт сервер проекта.',
      explanations: findings.map(() => 'Значения в основаниях придуманы для примера.'),
      outcomes: (request.goals.length ? request.goals : ['F02']).map((goal) => ({ check: { goal, scope }, status: goal === 'F02' ? 'exhausted' : 'insufficient',
        answer: goal === 'F02' && farm && year ? ['Недовыработка за период — 2 991,1 МВт·ч.', 'В остальное время выработка была выше модельной, всего на 1 129,1 МВт·ч. Из недовыработки эта энергия не вычтена.']
          : ['В демо есть только недовыработка всего парка за 2022 год.'] })) };
  };
  return {
    objects: async () => assets,
    goals: async () => [['F02', 'Недовыработка и возможные объяснения'], ['F01', 'Выработка и её изменение'], ['F14', 'Пригодность данных для анализа']].map(([id, title]) => ({ id, title })),
    submit: async (request) => { tasks.set(request.run_id, { request, polls: 0 }); return { run_id: request.run_id, status: 'pending', report: null, error: null }; },
    retrieve: async (id) => { const t = tasks.get(id); t.polls += 1;
      return t.polls < 2 ? { run_id: id, status: 'running', report: null, error: null } : { run_id: id, status: 'completed', report: report(t.request), error: null }; },
  };
}
