"""Представление сохранённых оснований без обращения к текущей БЗ или БД."""

from collections import defaultdict
from dataclasses import replace

from .answer_data import AnswerIndex, prepare_answer, prepare_verdict
from .answers import compose_answer, compose_verdict
from .domain import Analysis, ContractError, Fact, Report


def _format_measurement(fact: Fact) -> str:
    """Отличить пропуск от нулевого показателя и сохранить единицу."""
    if fact.value is None:
        return fact.quality.value

    value = fact.value
    if isinstance(value, float):
        value = f'{value:.6f}'.rstrip('0').rstrip('.')

    return f'{value} {fact.unit or ""}'.strip()


def explain(analysis: Analysis) -> Report:
    """Восстановить основания заключений по сохранённой памяти запуска.

    Для каждого Finding сохранить порядок решений и показать идентификатор
    правила, версию, причину и использованные значения. Округление влияет
    только на текст. В Report остаются исходные числовые значения.

    Args:
        analysis: Снимок завершённого анализа с версиями источников и рабочей памятью.

    Returns:
        Отчёт с пояснениями и ссылками на исходные измерения.

    Raises:
        ContractError: Повторяется ID факта или решения либо отсутствует
            ссылка, необходимая для объяснения.
    """
    memory = analysis.memory
    facts_by_id = {fact.id: fact for fact in memory.facts}
    decisions_by_id = {decision.id: decision for decision in memory.decisions}

    if len(facts_by_id) != len(memory.facts) or len(decisions_by_id) != len(memory.decisions):
        raise ContractError('Повтор идентификатора основания')

    for fact in memory.facts:
        if fact.derived_by is not None and fact.derived_by not in decisions_by_id:
            raise ContractError(f'Нет решения, создавшего факт {fact.key}')

    for decision in memory.decisions:
        if any(fact_id not in facts_by_id for fact_id in decision.evidence):
            raise ContractError('Нет исходного факта для решения')

    explanations = []
    for finding in memory.findings:
        reasons = []
        for decision_id in finding.decision_ids:
            if decision_id not in decisions_by_id:
                raise ContractError('Нет решения для заключения')

            decision = decisions_by_id[decision_id]
            rule = decision.rule
            evidence_facts = (facts_by_id[fact_id] for fact_id in decision.evidence)
            values = [f'{fact.key} = {_format_measurement(fact)}' for fact in evidence_facts]
            reasons.append(f'{rule.id} v{rule.version}. {decision.reason.rstrip(".")}. '
                           + ', '.join(values))

        scope = finding.scope
        period = scope.period
        explanations.append(
            f'{scope.object_id}, [{period.start.isoformat()}, {period.end.isoformat()}). '
            + ' '.join(reasons) + ' ' + finding.text
        )

    request = analysis.request
    period = request.scope.period
    selected_goals = ', '.join(request.goals) or 'Комплексная проверка'
    summary_lines = [
        f'[{period.start.isoformat()}, {period.end.isoformat()})',
        f'{request.scope.object_id} · {selected_goals}',
    ]

    index = AnswerIndex(memory)
    templates = dict(memory.templates)
    contexts = dict(memory.contexts)
    summaries = defaultdict(list)
    grouped_coverage = defaultdict(list)
    for fact in memory.facts:
        template = templates.get(fact.key)
        if template is None:
            continue

        if '{channels}' in template:
            if fact.coverage is None:
                raise ContractError(f'Для сводки {fact.key} требуется покрытие')
            grouped_coverage[fact.key].append(fact.coverage)
            continue

        line = template.format(
            object=fact.scope.object_id, goal=fact.key.partition('.')[0],
            start=fact.scope.period.start.isoformat(), value=_format_measurement(fact),
            context=contexts.get(fact.id, ''),
            usable=fact.coverage.usable if fact.coverage else '—',
            expected=fact.coverage.expected if fact.coverage else '—',
        )
        summary_lines.append(line)
        summaries[fact.key.partition('.')[0]].append(line)

    for key, coverages in grouped_coverage.items():
        summary_lines.append(templates[key].format(
            goal=key.partition('.')[0], channels=len(coverages),
            usable=sum(item.usable for item in coverages),
            expected=sum(item.expected for item in coverages),
        ))

    if any(finding.kind == 'limitation' for finding in memory.findings):
        summary_lines.append('Есть ограничения. См. основания выводов.')
    elif not memory.findings and len(summary_lines) == 2:
        summary_lines.append('Проверки завершены без заключений. Исправность не подтверждена.')

    outcomes = []
    for outcome in memory.outcomes:
        goal = outcome.check.goal
        fields = templates.get(f'{goal}.display.fields', '').split()
        monthly = templates.get(f'{goal}.display.monthly')
        operation = templates.get(f'{goal}.display.formatter', '')
        answer_data = prepare_answer(outcome, memory, operation, index)
        highlighted = templates.get(f'{goal}.display.highlight', '').split()
        answer = compose_answer(outcome, answer_data, templates)
        if not answer:
            answer = tuple(summaries[goal])
        outcomes.append(replace(
            outcome, answer=answer,
            highlighted=any(row.section in highlighted for row in answer_data),
            fields=tuple(f'{goal}.{slot}' for slot in fields),
            monthly=f'{goal}.{monthly}' if monthly else None,
            verdict=compose_verdict(prepare_verdict(
                outcome, association_summary=templates.get(f'{goal}.display.verdict_summary') == 'association',
            ), templates),
        ))
    return Report(request, analysis.versions, memory.facts, memory.findings, memory.decisions,
                  '\n'.join(summary_lines), tuple(explanations), tuple(outcomes))
