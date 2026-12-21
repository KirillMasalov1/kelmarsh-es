"""Представление сохранённых оснований без обращения к текущей БЗ или БД."""

from .domain import Analysis, ContractError, Fact, Report


def _value(fact: Fact) -> str:
    """Отличить пропуск от нулевого показателя и сохранить единицу."""
    if fact.value is None:
        return fact.quality.value
    value = f'{fact.value:.6f}'.rstrip('0').rstrip('.') if isinstance(fact.value, float) else fact.value
    return f'{value} {fact.unit or ""}'.strip()


def explain(analysis: Analysis) -> Report:
    """Проверить ссылки и собрать одно объяснение для каждого заключения."""
    memory = analysis.memory
    facts = {fact.id: fact for fact in memory.facts}
    decisions = {decision.id: decision for decision in memory.decisions}
    if len(facts) != len(memory.facts) or len(decisions) != len(memory.decisions):
        raise ContractError('Повтор идентификатора основания')
    for decision in memory.decisions:
        if not facts.keys() >= set(decision.evidence):
            raise ContractError('Нет исходного факта для решения')
    explanations = []
    for finding in memory.findings:
        reasons = []
        for identity in finding.decision_ids:
            if identity not in decisions:
                raise ContractError('Нет решения для заключения')
            decision = decisions[identity]
            rule = decision.rule
            values = [f'{facts[key].key} = {_value(facts[key])}' for key in decision.evidence]
            reasons.append(f'{rule.id} v{rule.version}. {decision.reason}. ' + ', '.join(values))
        scope = finding.scope
        period = scope.period
        explanations.append(
            f'{scope.object_id}, [{period.start.isoformat()}, {period.end.isoformat()}). '
            + ' '.join(reasons) + ' ' + finding.text
        )
    request = analysis.request
    period = request.scope.period
    lines = [f'[{period.start.isoformat()}, {period.end.isoformat()})',
             f'{request.scope.object_id} · {", ".join(request.goals) or "Комплексная проверка"}']
    for fact in memory.facts:
        if fact.key == 'F02.positive_kwh':
            lines.append(f'{fact.scope.object_id} — недовыработка {_value(fact)}')
        elif fact.key == 'F02.negative_kwh':
            lines.append(f'{fact.scope.object_id} — превышение со знаком {_value(fact)}')
        elif fact.key == 'F02.balance_kwh':
            lines.append(f'{fact.scope.object_id} — баланс {_value(fact)}, '
                         f'покрытие {fact.coverage.usable}/{fact.coverage.expected}')
        elif fact.key == 'F05.union_seconds':
            lines.append(f'{fact.scope.object_id} — закрытые Stop {_value(fact)}')
        elif fact.key == 'F04.unknown_ends':
            lines.append(f'{fact.scope.object_id} — события без окончания {fact.value}')
    channels = [fact.coverage for fact in memory.facts if fact.key == 'F14.present']
    if channels:
        usable = sum(item.usable for item in channels)
        expected = sum(item.expected for item in channels)
        lines.append(f'F14 · каналов {len(channels)}, пригодных значений {usable}/{expected}')
    if any(finding.kind == 'limitation' for finding in memory.findings):
        lines.append('Есть ограничения. См. основания выводов.')
    elif not memory.findings and not channels:
        lines.append('Проверки завершены без заключений. Исправность не подтверждена.')
    return Report(request, analysis.versions, memory.facts, memory.findings, memory.decisions,
                  '\n'.join(lines), tuple(explanations))
