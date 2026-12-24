"""Проверка деклараций v1 без выполнения выражений из YAML."""

import math
from graphlib import TopologicalSorter
from pathlib import Path
from typing import NamedTuple

from backend.domain import ContractError, Property, Quality, Rule, Slot, Source
from knowledge.definitions import Action, Condition, Goal, Production, Program
from knowledge.search import SearchCatalog
from knowledge.validation import (
    ROOT, check_fields, nonempty_text, positive_integer, read_mapping, require, yaml_list,
)

OUTCOMES = {'matched', 'unmatched', 'insufficient', 'conflict'}
COMPARISONS = {'eq', 'ne', 'gt', 'ge', 'lt', 'le'}


class FactSpec(NamedTuple):
    """Тип и область, где правило может получить значение факта."""

    value_type: str
    unit: str | None
    owners: tuple[str, ...]
    window: str
    step_seconds: int | None
    goal: str | None = None


def single_operator(row: dict) -> tuple[str, object]:
    """Прочитать ровно один оператор."""
    if not isinstance(row, dict) or len(row) != 1:
        raise ContractError('Требуется один оператор')
    return next(iter(row.items()))


def parse_source(row: dict) -> Source:
    """Проверить происхождение правила или порога."""
    check_fields(row, 'name version locator')
    return Source(**{key: nonempty_text(value) for key, value in row.items()})


def scalar_type(value: object) -> str:
    """Определить тип значения без смешивания bool с числами."""
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, str):
        return 'text'
    if isinstance(value, (float, int)) and math.isfinite(value):
        return 'number'
    raise ContractError('Ожидается конечное число, текст или логическое значение')


def parse_condition(row: dict, operand_types: dict, depth: int = 0) -> Condition:
    """Скомпилировать сравнения и логические связки, сверив типы и единицы."""
    if depth > 32:
        raise ContractError('Превышена глубина условий')
    operator, arguments = single_operator(row)
    if operator in ('all', 'any', 'not'):
        nodes = [arguments] if operator == 'not' else yaml_list(arguments)
        if not nodes:
            raise ContractError(f'Пустое условие {operator}')
        children = tuple(parse_condition(child, operand_types, depth + 1) for child in nodes)
        return Condition(operator, children=children)
    if operator == 'quality':
        check_fields(arguments, 'fact is')
        name = nonempty_text(arguments['fact'])
        if ('fact', name) not in operand_types:
            raise ContractError(f'Неизвестный вход {name}')
        return Condition(operator, name, (Condition('status', Quality(arguments['is']).value),))
    if operator not in COMPARISONS or len(yaml_list(arguments)) != 2:
        raise ContractError(f'Недопустимая операция {operator}')
    operands = []
    signatures = []
    for operand in arguments:
        kind, key = single_operator(operand)
        signature = operand_types.get((kind, nonempty_text(key)))
        if signature is None:
            raise ContractError(f'Неизвестная ссылка {kind}.{key}')
        signatures.append(signature)
        operands.append(Condition(kind, key))
    left, right = signatures
    if left != right or (operator not in ('eq', 'ne') and left[0] != 'number'):
        raise ContractError(f'Несовместимые операнды {signatures}')
    return Condition(operator, children=tuple(operands))


def parse_actions(row: dict, goals: dict[str, Goal]) -> tuple[Action, ...]:
    """Проверить четыре ветви и разрешённые побочные результаты."""
    outcomes = row['outcomes']
    check_fields(outcomes, ' '.join(OUTCOMES))
    hypotheses = {branch.hypothesis for branch in goals[row['goal']].alternatives}
    actions = []
    for outcome, branch in outcomes.items():
        restricted = outcome in ('conflict', 'insufficient')
        for entry in yaml_list(branch):
            operator, arguments = single_operator(entry)
            related_goal = None
            if operator == 'emit' and not restricted:
                check_fields(arguments, 'key value')
                target, value = nonempty_text(arguments['key']), arguments['value']
                if not target.startswith(row['goal'] + '.') or scalar_type(value) != 'boolean':
                    raise ContractError('В v1 выводится логический факт своей цели')
            elif operator == 'evidence' and not restricted:
                check_fields(arguments, 'hypothesis direction')
                target, value = arguments['hypothesis'], arguments['direction']
                if target not in hypotheses or value not in ('support', 'against'):
                    raise ContractError('Некорректная ссылка на гипотезу')
            elif operator == 'finding':
                if isinstance(arguments, dict) and 'related_goal' in arguments:
                    check_fields(arguments, 'kind text related_goal')
                    related_goal = nonempty_text(arguments['related_goal'])
                    if arguments['kind'] != 'recommendation' or related_goal not in goals:
                        raise ContractError(f'Недопустимая ссылка рекомендации {related_goal}')
                else:
                    check_fields(arguments, 'kind text')
                target, value = arguments['kind'], nonempty_text(arguments['text'])
                if target not in ('observation', 'limitation', 'recommendation', 'hypothesis'):
                    raise ContractError('Неизвестный вид заключения')
                if restricted and target != 'limitation':
                    raise ContractError('Можно сообщить только ограничение')
            elif operator == 'follow_up':
                target, value = nonempty_text(arguments), None
                if target == row['goal'] or target not in goals:
                    raise ContractError(f'Недопустимая следующая цель {target}')
            else:
                raise ContractError(f'Действие {operator} запрещено для {outcome}')
            actions.append(Action(outcome, operator, target, value, related_goal))
    return tuple(actions)


def compile_production(
    row: dict, actions: tuple[Action, ...], registry: dict[str, FactSpec],
    ancestors: tuple[str, ...],
) -> Production:
    """Связать локальные имена с контрактами фактов и параметров."""
    scope = row['scope']
    window = scope['window']
    if window not in ('interval', 'episode', 'period'):
        raise ContractError('Неизвестное окно')
    check_fields(scope, 'class window step_seconds' if window == 'interval' else 'class window')
    step = positive_integer(scope['step_seconds']) if window == 'interval' else None
    inputs, parameters, operand_types = [], [], {}
    for name, key in row['inputs'].items():
        fact = registry.get(nonempty_text(key))
        if fact is None:
            raise ContractError(f"{row['id']}: неизвестный вход {key}")
        require(any(owner in ancestors for owner in fact.owners),
                f"{row['id']}: канал {key} недоступен классу {scope['class']}")
        require(fact.window == window and fact.step_seconds == step,
                f"{row['id']}: несовместимое окно или шаг входа {key}")
        require(fact.goal is None or fact.goal == row['goal'],
                f"{row['id']}: результат {key} относится к другой цели")
        operand_types['fact', nonempty_text(name)] = (fact.value_type, fact.unit)
        inputs.append(Slot(name, fact.value_type, fact.unit, key))
    for name, parameter in row['parameters'].items():
        check_fields(parameter, 'value unit source')
        unit = parameter['unit']
        kind = scalar_type(parameter['value'])
        if unit is not None and (kind != 'number' or not nonempty_text(unit)):
            raise ContractError('Недопустимая единица параметра')
        operand_types['param', nonempty_text(name)] = (kind, unit)
        parameters.append(Property(name, parameter['value'], unit, parse_source(parameter['source'])))
    tree = parse_condition(row['condition'], operand_types)
    program = Program(nonempty_text(row['description']), scope['class'], window, step,
                      tuple(inputs), tree, actions)
    rule = Rule(nonempty_text(row['id']), nonempty_text(row['version']), row['goal'],
                tuple(row['inputs'].values()), tuple(parameters), parse_source(row['source']))
    outputs = tuple(dict.fromkeys(action.target for action in actions if action.kind == 'emit'))
    goals = tuple(dict.fromkeys(action.target for action in actions if action.kind == 'follow_up'))
    return Production(rule, 'conditions.v1', outputs, goals, program)


def load_rules(root: Path = ROOT) -> tuple[Production, ...]:
    """Вернуть правила полной поставки после проверки всех её разделов."""
    # Отложенный импорт сохраняет прежнюю точку входа для инструментов аудита.
    from knowledge.loader import load_bundle

    return load_bundle(root).productions


def compile_rules(
    root: Path, search: SearchCatalog, ancestors_by_class: dict[str, tuple[str, ...]],
    registry: dict[str, FactSpec],
) -> tuple[Production, ...]:
    """Зарегистрировать выходы, проверить входы и упорядочить зависимости."""
    goals = {goal.id: goal for goal in search.goals}
    records, producers = {}, {}
    for path in sorted((root / 'rules').glob('*.yaml')):
        document = read_mapping(path)
        check_fields(document, 'schema rules')
        require(positive_integer(document['schema']) == 1 and bool(yaml_list(document['rules'])),
                f'{path.name}: ожидается непустой набор правил v1')
        for row in document['rules']:
            check_fields(row, 'id version goal description source scope inputs parameters '
                         'condition outcomes')
            rule_id = nonempty_text(row['id'])
            require(rule_id not in records, f'Повтор ID {rule_id}')
            goal = goals[row['goal']]
            scope = row['scope']
            owner = nonempty_text(scope['class'])
            ancestors = ancestors_by_class[owner]
            require(not set(ancestors).isdisjoint(goal.classes),
                    f'{rule_id}: класс не подходит для {goal.id}')
            actions = parse_actions(row, goals)
            records[rule_id] = (row, actions, ancestors)
            for action in actions:
                if action.kind != 'emit':
                    continue
                if action.target in registry and producers.get(action.target) != rule_id:
                    raise ContractError(f'Повтор производителя {action.target}')
                registry[action.target] = FactSpec(
                    'boolean', None, (owner,), scope['window'], scope.get('step_seconds'), goal.id,
                )
                producers[action.target] = rule_id

    compiled = {}
    dependencies = {}
    for rule_id, (row, actions, ancestors) in records.items():
        production = compile_production(row, actions, registry, ancestors)
        compiled[rule_id] = production
        dependencies[rule_id] = [producers[key] for key in production.rule.requires
                                 if key in producers]
    order = TopologicalSorter(dependencies).static_order()
    return tuple(compiled[rule_id] for rule_id in order)
