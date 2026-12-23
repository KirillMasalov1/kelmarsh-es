"""Сборка проверенной версии БЗ из локального каталога."""

from math import isfinite
from pathlib import Path
from string import Formatter

import yaml

from backend.domain import ContractError, Frame, Property, Relation, Source
from knowledge import schema
from knowledge.definitions import Bundle, Calculation, Execution, Production, Schema
from knowledge.productions import FactSpec, compile_rules
from knowledge.search import load_search
from knowledge.validation import (
    ROOT, check_fields, nonempty_text, positive_integer, read_mapping, require, unique_names,
)


def _templates(records: dict) -> tuple[tuple[str, str], ...]:
    """Разрешить только простые поля, без доступа к атрибутам и форматирования."""
    result = []
    for slot, template in records.items():
        fields = set()
        for _, field, spec, conversion in Formatter().parse(nonempty_text(template)):
            if field is None:
                continue
            require(not spec and not conversion, 'Недопустимый формат сводки')
            fields.add(field)

        allowed = {'goal', 'usable', 'expected'}
        if 'channels' in fields:
            allowed.add('channels')
        else:
            allowed.update({'object', 'value', 'start', 'context'})
        require(fields <= allowed, f'Неизвестное поле сводки {slot}')
        result.append((nonempty_text(slot), template))
    return tuple(result)


def _execution(
    root: Path,
    plans: dict,
    goals: set[str],
    classes: set[str],
    channels: set[str],
    calculations: dict[str, Calculation],
    productions: tuple[Production, ...],
) -> tuple[Execution, ...]:
    """Проверить полноту планов и связать входы правил с картами измерений."""
    criteria = read_mapping(root / 'goals/criteria.yaml')
    presentation = read_mapping(root / 'goals/presentation.yaml')
    require(presentation.keys() <= goals, 'Сводка неизвестной цели')
    require(plans.keys() == criteria.keys() == goals, 'Неполное описание целей')
    rules_by_goal = {goal: {} for goal in goals}
    for production in productions:
        rule = production.rule
        rules_by_goal[rule.goal][rule.id] = rule

    result = []

    for goal, plan in plans.items():
        criterion = criteria[goal]
        require(set(plan) <= {'operation', 'owner', 'calculations', 'inputs', 'parameters',
                              'aggregate', 'projection', 'sum_slots', 'selection_rule'},
                f'Неизвестное поле плана {goal}')
        require(set(criterion) <= {'required', 'explanation', 'confirmations', 'limitations'},
                f'Неизвестное поле критерия {goal}')
        require(plan['owner'] in classes, f'Неизвестный класс {goal}')
        require(plan.get('aggregate') in (None, 'sum') and
                plan.get('projection') in (None, 'channels'), f'Неизвестный маршрут {goal}')

        names = unique_names(plan['calculations']) if plan['calculations'] != [] else ()
        inputs = dict.fromkeys(unique_names(plan['inputs']) if 'inputs' in plan else ())
        for name in names:
            calculation = calculations[name]
            for table in calculation.inputs:
                columns = (f'{table}.{column}' for column in calculation.columns)
                inputs.update(dict.fromkeys(key for key in columns if key in channels))

        rules = rules_by_goal[goal]
        for rule in rules.values():
            inputs.update(dict.fromkeys(key for key in rule.requires if key in channels))
        require(inputs.keys() <= channels, f'Неизвестный канал {goal}')

        parameters = plan.get('parameters', {})
        require(all(type(value) in (int, float) and isfinite(value) and value > 0
                    for value in parameters.values()), f'Некорректные параметры {goal}')
        require(type(criterion.get('explanation', False)) is bool, 'Ожидается логический признак')
        sums = unique_names(plan['sum_slots']) if 'sum_slots' in plan else ()
        require(bool(sums) == bool(plan.get('aggregate')), f'Не указаны слагаемые {goal}')
        selection = plan.get('selection_rule')
        require(selection is None or selection in rules, f'Неизвестное правило отбора {goal}')

        limitations = tuple(
            (nonempty_text(condition), nonempty_text(message))
            for condition, message in criterion.get('limitations', {}).items()
        )
        result.append(Execution(
            goal, nonempty_text(plan['operation']), plan['owner'], names, tuple(inputs),
            unique_names(criterion['required']), criterion.get('explanation', False),
            plan.get('aggregate'), plan.get('projection'), tuple(parameters.items()),
            tuple(criterion.get('confirmations', {}).items()),
            sums, selection, _templates(presentation.get(goal, {})), limitations,
        ))
    return tuple(result)


def _build(root: Path, manifest: dict, source: Source) -> Bundle:
    """Согласовать физическую модель, граф целей и правила одной версии."""
    check_fields(manifest, 'schema name version rules pilots')
    require(positive_integer(manifest['schema']) == 1, 'Неизвестная версия манифеста')
    require(source.name == nonempty_text(manifest['name']) and
            source.version == nonempty_text(manifest['version']),
            'Запрошенная версия не совпадает с манифестом')
    files = {path.name for path in (root / 'rules').glob('*.yaml')}
    require(set(unique_names(manifest['rules'])) == files,
            'Состав файлов правил отличается от манифеста')

    classes = read_mapping(root / 'frames/classes.yaml')
    slots = read_mapping(root / 'frames/slots.yaml')
    relations = read_mapping(root / 'relations/types.yaml')
    check_fields(slots, 'version value_type step_seconds sources provider_estimates '
                        'calculations lineage static')
    versions = tuple(positive_integer(section['version']) for section in (classes, slots, relations))
    require(versions == (1, 2, 1), 'Неизвестная версия фреймов, слотов или отношений')
    step = positive_integer(slots['step_seconds'])
    require(step == 600 and slots['value_type'] == 'number',
            'Контракт измерений Kelmarsh требует чисел с шагом 600 секунд')

    ancestors = schema.class_ancestors(classes)
    channels = schema.load_signals(root, slots)
    channel_keys = {channel.key for channel in channels}
    frames, attributes, positions, owners = schema.bind_slots(slots, classes, channels, ancestors)
    link_source = Source(source.name, source.version, 'relations/types.yaml')
    models = schema.build_models(classes, relations, ancestors, positions, link_source)
    estimates = tuple(f'{table}.{name}' for table, names in slots['provider_estimates'].items()
                      for name in unique_names(names))
    require(set(estimates) <= channel_keys, 'Неизвестная оценка поставщика')

    search = load_search(root, classes=set(ancestors))
    goal_ids = {goal.id for goal in search.goals}
    calculations = schema.load_calculations(slots, ancestors, goal_ids, channel_keys)
    registry = {
        channel.key: FactSpec('number', channel.unit, owners[channel.key], 'interval', step)
        for channel in channels
    }
    for calculation in calculations:
        window = 'period' if calculation.period == 'calendar_month' else calculation.period
        for output in calculation.outputs:
            registry[output.key] = FactSpec(
                output.value_type, output.unit, (calculation.owner,), window, calculation.step_seconds,
            )
    # При повторном использовании формулы правило читает слоты своей цели.
    plans = read_mapping(root / 'goals/execution.yaml')
    by_name = {item.name: item for item in calculations}
    for goal, plan in plans.items():
        for name in plan['calculations']:
            require(name in by_name, f'Неизвестный расчёт {name}')
            for output in by_name[name].outputs:
                local_key = f"{goal}.{output.key.partition('.')[2]}"
                spec = registry[output.key]
                require(registry.setdefault(local_key, spec) == spec,
                        f'Несовместимые определения {local_key}')

    productions = compile_rules(root, search, ancestors, registry)
    pilots = unique_names(manifest['pilots']) if manifest['pilots'] != [] else ()
    require(set(pilots) <= {item.rule.id for item in productions}, 'Неизвестное пилотное правило')
    require(goal_ids == {item.rule.goal for item in productions}, 'Цель без правил')

    farm = classes['farm']
    check_fields(farm, 'id name')
    farm_id = nonempty_text(farm['id'])
    require({'Farm', 'Signal'} <= ancestors.keys(), 'Отсутствует класс Farm или Signal')
    require(farm_id not in ancestors and farm_id not in channel_keys
            and not channel_keys.intersection(ancestors), 'Коллизия ID фреймов')
    origin = Source(source.name, source.version, 'frames/classes.yaml')
    title = Property('name', nonempty_text(farm['name']), None, origin)
    park = Frame(farm_id, 'instance', (), (title,))
    instances = tuple(Frame(channel.key, 'instance', (), ()) for channel in channels)
    edges = [Relation(child, 'IS_A', parent, origin)
             for child, parent in classes['parents'].items() if parent]
    edges.append(Relation(farm_id, 'INSTANCE_OF', 'Farm', origin))
    edges.extend(Relation(channel.key, 'INSTANCE_OF', 'Signal', channel.source)
                 for channel in channels)
    layout = Schema(tuple(classes['devices'].items()), models, attributes, calculations,
                    estimates, step, pilots, tuple(classes['titles'].items()))
    execution = _execution(
        root, plans, goal_ids, set(ancestors), channel_keys, by_name, productions,
    )
    hypotheses_by_goal = {
        goal.id: {item.hypothesis for item in goal.alternatives} for goal in search.goals
    }
    for item in search.hypotheses:
        if not item.verification:
            continue
        owners = [plan for plan in execution if item.id in hypotheses_by_goal[plan.goal]]
        for plan in owners:
            if '.' in item.verification:
                require(not plan.explanation and any(
                    production.rule.id == item.verification and production.rule.goal == plan.goal
                    for production in productions
                ), f'Нет проверяющего правила для {item.id}')
            elif not plan.explanation:
                require(item.verification == plan.operation,
                        f'Метод проверки не соответствует цели {plan.goal}')
            else:
                require(item.verification in ('stop', 'limit', 'performance', 'wind')
                        and plan.operation in ('losses', 'low_power'),
                        f'Нет проверки отклонений для {item.id}')
    emitted = {key for production in productions for key in production.produces}
    for plan in execution:
        for hypothesis, key in plan.confirmations:
            require(hypothesis in hypotheses_by_goal[plan.goal] and key in emitted,
                    f'Неизвестное основание подтверждения {plan.goal}')
    messages = tuple((nonempty_text(message), nonempty_text(title)) for message, title
                     in read_mapping(root / 'events/messages.yaml').items())
    return Bundle(source, (*frames, park, *instances), tuple(edges), channels, search.goals,
                  productions, search.hypotheses, layout, execution, messages)


class YamlKnowledgeLoader:
    """Реализация KnowledgeLoader для каталога с manifest.yaml."""

    def load(self, source: Source) -> Bundle:
        """Проверить имя, версию и содержимое указанного каталога знаний."""
        return load_bundle(Path(nonempty_text(source.locator)), source)


def load_bundle(root: Path = ROOT, source: Source | None = None) -> Bundle:
    """Загрузить локальную поставку или вернуть ContractError с причиной."""
    try:
        manifest = read_mapping(root / 'manifest.yaml')
        actual = source or Source(manifest['name'], manifest['version'], str(root))
        return _build(root, manifest, actual)
    except ContractError:
        raise
    except (OSError, KeyError, AttributeError, ValueError, TypeError, yaml.YAMLError) as error:
        raise ContractError(f'Ошибка поставки БЗ {root}: {error}') from error
