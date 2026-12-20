"""Сборка проверенной версии БЗ из локального каталога."""

from pathlib import Path

import yaml

from backend.domain import ContractError, Frame, Property, Relation, Source
from knowledge import schema
from knowledge.definitions import Bundle, Schema
from knowledge.productions import FactSpec, compile_rules
from knowledge.search import load_search
from knowledge.validation import (
    ROOT, check_fields, nonempty_text, positive_integer, read_mapping, require, unique_names,
)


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
                    estimates, step, pilots)
    return Bundle(source, (*frames, park, *instances), tuple(edges), channels, search.goals,
                  productions, search.hypotheses, layout)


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
