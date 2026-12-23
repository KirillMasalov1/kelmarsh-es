"""Загрузка описаний целей и гипотез без запуска проверок."""

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import yaml

from backend.domain import ContractError
from knowledge.definitions import Alternative, Goal, Hypothesis
from knowledge.validation import (
    ROOT, UniqueKeyLoader, nonempty_text, positive_integer, read_mapping, unique_names, yaml_list,
)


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
        'audience': unique_names(record['audience']) if record.get('audience') else (),
        'version': positive_integer(record.get('version', 1)),
    })


def load_search(root: Path = ROOT, *, classes: set[str] | None = None) -> SearchCatalog:
    """Загрузить раздел БЗ и отклонить неизвестные зависимости или циклы."""
    try:
        if classes is None:
            classes = set(read_mapping(root / 'frames/classes.yaml')['parents'])
        goals = tuple(parse_goal(row, classes) for row in read_catalog(root / 'goals/catalog.yaml'))
        hypotheses = []
        for row in read_catalog(root / 'hypotheses/catalog.yaml'):
            for key in ('statement', 'support', 'against', 'limitation'):
                nonempty_text(row[key])
            if 'verification' in row:
                nonempty_text(row['next_step'])
                if row['verification'] not in (
                    'stop', 'limit', 'performance', 'wind', 'OIL.01', 'SECTOR.01', 'WIND.01',
                    'monthly_energy', 'timeline', 'priorities', 'stops', 'communication',
                    'repeats', 'temperature', 'balance', 'coverage',
                ):
                    raise ContractError('Неизвестный способ проверки гипотезы')
            if 'messages' in row and row.get('verification') != 'stops':
                raise ContractError('Сообщения задаются для проверки остановок')
            hypotheses.append(Hypothesis(**{
                **row, 'checks': (() if row.get('verification') and row['checks'] == []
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
