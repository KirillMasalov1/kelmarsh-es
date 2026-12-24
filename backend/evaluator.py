"""Интерпретация одной декларации v1 на готовых фактах без запросов к БД."""

import operator
from collections.abc import Iterable
from datetime import timedelta
from itertools import count
from uuid import uuid4

from knowledge.definitions import Condition, Production
from knowledge.productions import scalar_type
from .domain import (
    Check, ContractError, Decision, Evaluation, Fact, Finding, HypothesisEvidence,
    Memory, Quality, Rule, Scalar,
)
from .catalog import Catalog

COMPARE = {
    'gt': operator.gt, 'ge': operator.ge, 'lt': operator.lt,
    'le': operator.le, 'eq': operator.eq, 'ne': operator.ne,
}


def _resolve_input_value(rows: list[Fact], quality_only: bool) -> tuple[str, Scalar | None]:
    """Различить пропуск, несовместимые свидетельства и известное значение.

    Args:
        rows: Факты одного входа для разрешения пропусков и противоречий.
        quality_only: Использовать признак качества вместо числового значения.

    Returns:
        Статус входа и значение, если его удалось определить.
    """
    if not rows:
        return 'insufficient', None
    values = {row.quality if quality_only else (row.quality, row.value) for row in rows}
    if len(values) > 1:
        return 'conflict', None
    if quality_only:
        return 'matched', rows[0].quality
    if rows[0].quality != Quality.VALID or rows[0].value is None:
        return 'insufficient', None
    return 'matched', rows[0].value


def _evaluate_condition(
    node: Condition, inputs: dict[str, list[Fact]], params: dict[str, Scalar],
) -> tuple[str, set[str]]:
    """Вернуть исход и только те входы, которые обосновывают решение.

    Args:
        node: Узел условия правила.
        inputs: Значения входов правила по имени.
        params: Параметры сравнения из базы знаний.

    Returns:
        Результат условия и имена использованных входов.
    """
    operator = node.operator
    if operator in ('all', 'any'):
        decisive = 'unmatched' if operator == 'all' else 'matched'
        states, names = set(), set()
        for child in node.children:
            state, used = _evaluate_condition(child, inputs, params)
            if state == decisive:
                return state, used
            states.add(state)
            names.update(used)
        for state in ('conflict', 'insufficient'):
            if state in states:
                return state, names
        return ('matched' if operator == 'all' else 'unmatched'), names
    if operator == 'not':
        state, used = _evaluate_condition(node.children[0], inputs, params)
        return {'matched': 'unmatched', 'unmatched': 'matched'}.get(state, state), used
    if operator == 'quality':
        state, value = _resolve_input_value(inputs[node.name], True)
        if state == 'matched' and value != node.children[0].name:
            state = 'unmatched'
        return state, {node.name}
    names = {child.name for child in node.children if child.operator == 'fact'}
    resolved = []
    for operand in node.children:
        if operand.operator == 'fact':
            resolved.append(_resolve_input_value(inputs[operand.name], False))
        else:
            resolved.append(('matched', params[operand.name]))
    for outcome in ('conflict', 'insufficient'):
        if any(state == outcome for state, _ in resolved):
            return outcome, names
    matches = COMPARE[operator](resolved[0][1], resolved[1][1])
    return ('matched' if matches else 'unmatched'), names


def evaluate_production(
    production: Production, check: Check, facts: Iterable[Fact], *, object_class: str,
    ancestors: tuple[str, ...] = (), decision_id: str | None = None,
) -> Evaluation:
    """Оценить правило в одном окне и привязать его выходы к решению.

    Учитываются факты только запрошенного объекта и периода. Внутри
    экспертизы идентификатор задаёт исполнитель. При отдельном вызове
    для аудита создаётся UUID.

    Args:
        production: Исполняемое описание правила.
        check: Цель проверки с объектом и периодом.
        facts: Входные факты одной области проверки.
        object_class: Класс исследуемого объекта.
        ancestors: Классы предков для проверки применимости правила.
        decision_id: Идентификатор решения. При отсутствии создаётся UUID.

    Returns:
        Решение, выходные факты и выводы правила.

    Raises:
        ContractError: Не подходят класс, период, тип данных или единицы.
    """
    program = production.program
    rule = production.rule
    if not program or production.operation != 'conditions.v1' or rule.goal != check.goal:
        raise ContractError('Правило не подходит для проверки')
    if program.owner not in (object_class, *ancestors):
        raise ContractError('Неприменимый класс объекта')
    period = check.scope.period
    if any(bound.utcoffset() != timedelta(0) for bound in (period.start, period.end)):
        raise ContractError('Требуются метки UTC')
    duration = period.end - period.start
    if duration <= timedelta(0) or (
        program.step_seconds and duration != timedelta(seconds=program.step_seconds)
    ):
        raise ContractError('Неверное окно проверки')
    by_key: dict[str, list[Fact]] = {}
    for fact in facts:
        if fact.scope == check.scope:
            by_key.setdefault(fact.key, []).append(fact)
    inputs = {}
    for slot in program.inputs:
        rows = by_key.get(slot.signal, [])
        for fact in rows:
            if fact.unit != slot.unit or (
                fact.value is not None and scalar_type(fact.value) != slot.value_type
            ):
                raise ContractError(f'Неверный тип или единица {fact.key}')
        inputs[slot.key] = rows
    parameters = {parameter.key: parameter.value for parameter in rule.parameters}
    outcome, used = _evaluate_condition(program.condition, inputs, parameters)
    evidence = tuple(dict.fromkeys(
        fact.id for name in sorted(used) for fact in inputs[name]
    ))
    if decision_id is None:
        decision_id = uuid4().hex
    outputs, findings, testimony, checks = [], [], [], []
    for action in program.actions:
        if action.outcome != outcome:
            continue
        if action.kind == 'emit':
            fact_id = f'{decision_id}:{action.target}'
            outputs.append(Fact(fact_id, check.scope, action.target, action.value,
                                None, Quality.VALID, None, (rule.source,), decision_id))
        elif action.kind == 'finding':
            findings.append(Finding(
                check.scope, action.target, action.value, (decision_id,), action.related_goal,
            ))
        elif action.kind == 'evidence':
            testimony.append(HypothesisEvidence(action.target, action.value, decision_id))
        elif action.kind == 'follow_up':
            checks.append(Check(action.target, check.scope))
    labels = {
        'matched': 'условие выполнено', 'unmatched': 'условие не выполнено',
        'insufficient': 'недостаточно пригодных данных', 'conflict': 'входы противоречат',
    }
    reason = f'{program.description} — {labels[outcome]} ({", ".join(sorted(used))})'
    decision = Decision(decision_id, check, rule, outcome, evidence, reason, tuple(checks))
    return Evaluation(decision, tuple(outputs), tuple(findings), tuple(testimony))


class RuleEvaluator:
    """Исполнитель одного запуска с локальной нумерацией решений."""

    def __init__(self) -> None:
        """Начать независимую последовательность ссылок для новой экспертизы."""
        self.sequence = count()

    def evaluate(
        self, check: Check, rule: Rule, memory: Memory, catalog: Catalog,
    ) -> Evaluation:
        """Получить класс объекта и его предков из каталога, затем применить продукцию.

        Args:
            check: Цель проверки с объектом и периодом.
            rule: Описание правила с идентификатором и версией.
            memory: Факты и решения текущего запуска.
            catalog: Проверенный каталог оборудования и знаний.

        Returns:
            Результат проверки с основаниями и выходными фактами.

        Raises:
            ContractError: Версия правила не совпадает с каталогом или входы
                несовместимы с правилом.
        """
        production = catalog.production(rule)
        if production.rule != rule:
            raise ContractError('Версия правила не совпадает с каталогом')
        classes = catalog.classes(check.scope.object_id)
        return evaluate_production(
            production, check, memory.facts, object_class=classes[0],
            ancestors=classes[1:], decision_id=f'rule:{next(self.sequence)}',
        )
