"""Интерпретация одной декларации v1 на готовых фактах без запросов к БД."""

import operator
from collections.abc import Iterable
from datetime import timedelta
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


def _resolve(rows: list[Fact], quality_only: bool) -> tuple[str, Scalar | None]:
    """Различить пропуск, несовместимые свидетельства и известное значение."""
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


def _test(
    node: Condition, inputs: dict[str, list[Fact]], params: dict[str, Scalar],
) -> tuple[str, set[str]]:
    """Вернуть исход и только те входы, которые обосновывают решение."""
    op = node.operator
    if op in ('all', 'any'):
        decisive = 'unmatched' if op == 'all' else 'matched'
        states, names = set(), set()
        for child in node.children:
            state, used = _test(child, inputs, params)
            if state == decisive:
                return state, used
            states.add(state)
            names.update(used)
        for state in ('conflict', 'insufficient'):
            if state in states:
                return state, names
        return ('matched' if op == 'all' else 'unmatched'), names
    if op == 'not':
        state, used = _test(node.children[0], inputs, params)
        return {'matched': 'unmatched', 'unmatched': 'matched'}.get(state, state), used
    if op == 'quality':
        state, value = _resolve(inputs[node.name], True)
        if state == 'matched' and value != node.children[0].name:
            state = 'unmatched'
        return state, {node.name}
    names = {child.name for child in node.children if child.operator == 'fact'}
    resolved = [_resolve(inputs[c.name], False) if c.operator == 'fact'
                else ('matched', params[c.name]) for c in node.children]
    for outcome in ('conflict', 'insufficient'):
        if any(state == outcome for state, _ in resolved):
            return outcome, names
    matches = COMPARE[op](resolved[0][1], resolved[1][1])
    return ('matched' if matches else 'unmatched'), names


def evaluate_production(
    production: Production, check: Check, facts: Iterable[Fact], *, object_class: str,
    ancestors: tuple[str, ...] = (),
) -> Evaluation:
    """Оценить одну проверку для объекта и точного временного окна."""
    program = production.program
    rule = production.rule
    if not program or production.operation != 'conditions.v1' or rule.goal != check.goal:
        raise ContractError('Правило не подходит для проверки')
    if program.owner not in (object_class, *ancestors):
        raise ContractError('Неприменимый класс объекта')
    period = check.scope.period
    if any(t.tzinfo is None or t.utcoffset() != timedelta(0) for t in (period.start, period.end)):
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
    outcome, used = _test(program.condition, inputs, {p.key: p.value for p in rule.parameters})
    evidence = tuple(dict.fromkeys(
        fact.id for name in sorted(used) for fact in inputs[name]
    ))
    decision_id = uuid4().hex
    outputs, findings, testimony, checks = [], [], [], []
    for action in program.actions:
        if action.outcome != outcome:
            continue
        if action.kind == 'emit':
            outputs.append(Fact(uuid4().hex, check.scope, action.target, action.value,
                                None, Quality.VALID, None, (rule.source,), decision_id))
        elif action.kind == 'finding':
            findings.append(Finding(check.scope, action.target, action.value, (decision_id,)))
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
    """Проверка применимости правила к объекту каталога."""

    def evaluate(
        self, check: Check, rule: Rule, memory: Memory, catalog: Catalog,
    ) -> Evaluation:
        """Проверить класс и его предков, затем применить продукцию каталога."""
        production = catalog.production(rule)
        if production.rule != rule:
            raise ContractError('Версия правила не совпадает с каталогом')
        current = check.scope.object_id
        classes = []
        while True:
            links = catalog.relations(current, 'IS_A' if classes else 'INSTANCE_OF')
            if not links and classes:
                break
            if len(links) != 1 or links[0].target in classes:
                raise ContractError('Неоднозначная или циклическая цепочка классов')
            current = links[0].target
            classes.append(current)
        return evaluate_production(production, check, memory.facts,
                                   object_class=classes[0], ancestors=tuple(classes[1:]))
