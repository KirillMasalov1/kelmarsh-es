"""Загрузка описаний целей и гипотез без запуска проверок."""

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from math import isfinite
from pathlib import Path

import yaml

from backend.domain import ContractError
from knowledge.definitions import Alternative, EvidenceCriterion, Goal, Hypothesis
from knowledge.validation import (
    ROOT, UniqueKeyLoader, nonempty_text, positive_integer, read_mapping, unique_names, yaml_list,
)


# Признаки, которые backend обязуется вычислить для каждого способа проверки.
COMPARISON_INPUTS = set('stop_present recorded_limit no_generation lower_setpoint missing'.split())
INTERVAL_SIGNS = {
    'stop': set('power_missing covered generating aligned rotor_stopped edge rotating'.split()),
    'limit': set('inputs_missing recorded not_lower stop_present above below'.split()),
    'performance': COMPARISON_INPUTS | {'second_available', 'second_lag'},
    'wind': COMPARISON_INPUTS | {'incomplete_pair', 'both_available', 'second_lag', 'changed'},
}


def read_catalog(path: Path) -> list[dict]:
    """Загрузить список записей с уникальными идентификаторами."""
    records = yaml_list(yaml.load(path.read_text(encoding='utf-8'), Loader=UniqueKeyLoader))
    unique_names([record['id'] for record in records])
    return records


@dataclass(frozen=True, slots=True)
class SearchCatalog:
    """Проверенный граф определений без пользовательских данных."""

    goals: tuple[Goal, ...]
    hypotheses: tuple[Hypothesis, ...]

    def branches(self, goal_id: str) -> tuple[Hypothesis, ...]:
        """Вернуть общие определения в порядке проверки для выбранной цели."""
        goal = next((goal for goal in self.goals if goal.id == goal_id), None)
        if goal is None:
            raise ContractError(f'Неизвестная цель {goal_id}')
        by_id = {hypothesis.id: hypothesis for hypothesis in self.hypotheses}
        return tuple(by_id[alternative.hypothesis] for alternative in goal.alternatives)


def parse_goal(record: dict, classes: set[str]) -> Goal:
    """Разобрать обязательные зависимости и упорядочить альтернативы."""
    nonempty_text(record['title'])
    if 'direction' in record:
        nonempty_text(record['direction'])
    if 'question' in record:
        nonempty_text(record['question'])
    if 'tool' in record and record['tool'] not in ('overview', 'journal', 'quality'):
        raise ContractError('Неизвестный инструмент рабочего пространства')
    audience = unique_names(record['audience']) if record.get('audience') else ()
    if not set(audience) <= {'mechanic', 'analyst'} or (record['entry'] == 'both' and not audience):
        raise ContractError(f'Неверное рабочее пространство {record["id"]}')
    owners = unique_names(record['classes'])
    if not set(owners) <= classes or record['entry'] not in ('both', 'targeted', 'internal'):
        raise ContractError(f'Неизвестный класс или режим: {record["id"]}')
    alternatives = []
    for alternative in yaml_list(record.get('alternatives', [])):
        if set(alternative) != {'hypothesis', 'priority'}:
            raise ContractError(f'Неверные поля альтернативы: {alternative}')
        alternatives.append(Alternative(
            nonempty_text(alternative['hypothesis']), positive_integer(alternative['priority']),
        ))
    if alternatives:
        unique_names([alternative.hypothesis for alternative in alternatives])
    alternatives.sort(key=lambda branch: (branch.priority, branch.hypothesis))
    required = yaml_list(record.get('required', []))
    return Goal(**{
        **record, 'classes': owners, 'outputs': unique_names(record['outputs']),
        'required': unique_names(required) if required else (),
        'alternatives': tuple(alternatives),
        'companions': unique_names(record['companions']) if 'companions' in record else (),
        'audience': audience,
        'version': positive_integer(record.get('version', 1)),
    })


def load_search(root: Path = ROOT, *, classes: set[str] | None = None) -> SearchCatalog:
    """Загрузить раздел БЗ и отклонить неизвестные зависимости или циклы."""
    try:
        if classes is None:
            classes = set(read_mapping(root / 'frames/classes.yaml')['parents'])
        goals = tuple(parse_goal(row, classes) for row in read_catalog(root / 'goals/catalog.yaml'))
        public = {goal.id for goal in goals if goal.entry != 'internal'}
        for goal in goals:
            if not set(goal.companions) <= public - {goal.id}:
                raise ContractError(f'Недоступный связанный вопрос для {goal.id}')
        hypotheses = []
        for row in read_catalog(root / 'hypotheses/catalog.yaml'):
            for key in ('statement', 'support', 'against', 'limitation'):
                nonempty_text(row[key])
            if 'verification' in row:
                nonempty_text(row['next_step'])
                if row['verification'] not in (
                    'stop', 'limit', 'performance', 'wind', 'OIL.01', 'SECTOR.01', 'WIND.01',
                    'monthly_energy', 'timeline', 'priorities', 'stops', 'communication',
                    'repeats', 'temperature', 'balance', 'coverage', 'refinement',
                ):
                    raise ContractError('Неизвестный способ проверки гипотезы')
            if 'messages' in row and row.get('verification') != 'stops':
                raise ContractError('Сообщения задаются для проверки остановок')
            if row.get('verification') == 'refinement':
                nonempty_text(row['from_review'])
                if row['checks']:
                    raise ContractError('Уточняющая версия использует результат дополнительной цели')
            elif 'from_review' in row:
                raise ContractError('Источник оценки допустим только для уточняющей версии')
            if row.get('mismatch', 'against') not in ('against', 'conflict'):
                raise ContractError(f'Неверный исход сравнения {row["id"]}')
            if 'missing_step' in row:
                nonempty_text(row['missing_step'])
            comparison = row.get('comparison')
            method = row.get('verification', '')
            scenario = method in ('monthly_energy', 'priorities', 'timeline', 'stops',
                                  'communication', 'repeats', 'temperature', 'balance', 'coverage')
            if 'comparison_unit' in row and (not scenario or row['comparison_unit'] not in (
                    '1', 'm/s', 'rpm', 'steps')):
                raise ContractError(f'Неизвестная единица сравнения {row["id"]}')
            if scenario:
                comparison = yaml_list(comparison)
                if (len(comparison) != 2 or comparison[0] not in ('eq', 'gt')
                        or type(comparison[1]) not in (int, float)
                        or not isfinite(comparison[1])):
                    raise ContractError(f'Неверный критерий сравнения {row["id"]}')
            elif comparison is not None:
                raise ContractError(f'Сравнение неприменимо к {row["id"]}')
            if not isinstance(row.get('highlight', False), bool):
                raise ContractError(f'Неверная отметка для обзора {row["id"]}')
            role = row.get('role', 'observation')
            if role not in ('diagnostic', 'observation', 'quality'):
                raise ContractError(f'Неизвестная роль гипотезы {row["id"]}')
            criteria = []
            for criterion in yaml_list(row.get('criteria', [])):
                signs = criterion['when']
                if (not isinstance(signs, dict) or any(
                    not isinstance(key, str) or type(value) is not bool for key, value in signs.items()
                ) or criterion['status'] not in (
                    'confirmed', 'supported', 'against', 'refuted', 'conflict', 'insufficient', 'unchecked',
                )):
                    raise ContractError(f'Недопустимый критерий гипотезы {row["id"]}')
                criteria.append(EvidenceCriterion(tuple(signs.items()), criterion['status'],
                                                  nonempty_text(criterion['reason'])))
            available = INTERVAL_SIGNS.get(row.get('verification'))
            if available is not None and (not criteria or any(
                name not in available for item in criteria for name, _ in item.signs
            )):
                raise ContractError(f'Отсутствуют критерии или неизвестен признак {row["id"]}')
            if available is None and criteria:
                raise ContractError(f'Критерии метки неприменимы к {row["id"]}')
            if criteria and (criteria[-1].signs or any(not item.signs for item in criteria[:-1])):
                raise ContractError(f'Нужен единственный заключительный критерий {row["id"]}')
            hypotheses.append(Hypothesis(**{
                **row, 'criteria': tuple(criteria),
                'comparison': tuple(comparison) if comparison is not None else None, 'checks': (() if row.get('verification') and row['checks'] == []
                                  else unique_names(row['checks'])),
                'messages': unique_names(row['messages']) if 'messages' in row else (),
                'version': positive_integer(row.get('version', 1)),
            }))
        graph = {}
        for goal in goals:
            dependencies = ['goal/' + name for name in goal.required]
            dependencies.extend('hyp/' + branch.hypothesis for branch in goal.alternatives)
            graph['goal/' + goal.id] = dependencies
        for hypothesis in hypotheses:
            graph['hyp/' + hypothesis.id] = ['goal/' + key for key in hypothesis.checks]
        for node, dependencies in graph.items():
            missing = set(dependencies) - graph.keys()
            if missing:
                raise ContractError(f'{node}: неизвестные зависимости {sorted(missing)}')
        TopologicalSorter(graph).prepare()
    except (OSError, CycleError, KeyError, TypeError, yaml.YAMLError) as error:
        raise ContractError(f'Ошибка графа поиска: {error}') from error
    return SearchCatalog(goals, tuple(hypotheses))
