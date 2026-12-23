"""Проверка классов, физических шаблонов и привязок каналов."""

import re
from collections import defaultdict
from graphlib import TopologicalSorter
from pathlib import Path

from backend.domain import ContractError, Frame, Relation, Slot, Source
from knowledge.definitions import Attribute, Calculation, Model, Part, Signal
from knowledge.validation import (
    check_fields, nonempty_text, positive_integer, read_mapping, require, unique_names, yaml_list,
)

# Паспортные столбцы из 001_devices.sql. Фактические значения читает AssetReader.
PASSPORT = {
    'devices.title': ('Device', 'text', None),
    'devices.kind': ('Device', 'text', None),
    'turbines.farm': ('Farm', 'text', None),
    **{f'turbines.{name}': ('Turbine', 'text', None) for name in (
        'alias', 'serial_number', 'manufacturer', 'model', 'country', 'commissioned',
    )},
    **{f'turbines.{name}': ('Turbine', 'number', unit) for name, unit in (
        ('rated_kw', 'kW'), ('height_m', 'm'), ('diameter_m', 'm'),
        ('elevation_m', 'm'), ('latitude', 'deg'), ('longitude', 'deg'),
    )},
}


def class_ancestors(classes: dict) -> dict[str, tuple[str, ...]]:
    """Построить цепочки наследования от класса до корня включительно."""
    check_fields(classes, 'version parents devices models farm parts positions titles')
    parents = classes['parents']
    graph = {}
    for name, parent in parents.items():
        nonempty_text(name)
        require(parent is None or parent in parents, f'{name}: неизвестный родитель')
        graph[name] = () if parent is None else (parent,)
    ancestors_by_class = {}
    for name in TopologicalSorter(graph).static_order():
        ancestors_by_class[name] = (name,) + ancestors_by_class.get(parents[name], ())
    for kind, owner in classes['devices'].items():
        require('Device' in ancestors_by_class[owner], f'{nonempty_text(kind)}: нужен подкласс Device')
    for owner, positions in classes['positions'].items():
        require('Component' in ancestors_by_class[owner], f'Позиция вне узла {owner}')
        for position in unique_names(positions):
            require('/' not in position, f'Неверная позиция {position}')
    return ancestors_by_class


def header_unit(header: str) -> str | None:
    """Выделить единицу из последних круглых скобок заголовка CSV."""
    match = re.search(r'\(([^()]+)\)$', header)
    return match[1] if match else None


def load_signals(root: Path, slot_spec: dict) -> tuple[Signal, ...]:
    """Связать физические каналы с картами CSV без дублирования заголовков."""
    catalog = read_mapping(root / 'signals/catalog.yaml')
    check_fields(catalog, 'version dataset release tables default statistics')
    require(positive_integer(catalog['version']) == 1, 'Неизвестная версия описания сигналов')
    require(catalog['tables'].keys() == slot_spec['sources'].keys(), 'Разный состав таблиц')
    dataset = nonempty_text(catalog['dataset'])
    release = nonempty_text(catalog['release'])
    statistics = {}
    default_statistic = nonempty_text(catalog['default'])
    for statistic, names in catalog['statistics'].items():
        for key in unique_names(names):
            require(key not in statistics, f'Две статистики у {key}')
            statistics[key] = nonempty_text(statistic)
    result = {}
    for table, mappings in catalog['tables'].items():
        headers = set()
        for name in unique_names(mappings):
            require(name.isidentifier() and table == name.split('_')[0] + '_measurements',
                    f'Чужая карта {name} для {table}')
            path = root.parent / 'database/mappings' / (name + '.yaml')
            for header, column in read_mapping(path).items():
                key = f'{table}.{nonempty_text(column)}'
                require(key not in result and header not in headers, f'Повтор канала {key}')
                headers.add(nonempty_text(header))
                source = Source(dataset, release,
                                f'database/mappings/{path.name}#{column}')
                unit = header_unit(header)
                result[key] = Signal(key, header, unit, statistics.pop(key, default_statistic), source)
    require(not statistics, f'Статистика неизвестных каналов {list(statistics)}')
    return tuple(result.values())


def bind_slots(
    slot_spec: dict, classes: dict, channels: tuple[Signal, ...], ancestors_by_class: dict,
) -> tuple[tuple[Frame, ...], tuple[Attribute, ...], dict, dict[str, tuple[str, ...]]]:
    """Проверить паспортные и динамические слоты, выделить привязки позиций."""
    slots = {name: {} for name in ancestors_by_class}
    attributes = []
    positions = defaultdict(list)
    signal_owners = {}
    remaining = {signal.key: signal for signal in channels}
    positioned_classes = set()
    for owner, fields in slot_spec['static'].items():
        for key, item in fields.items():
            require(set(item) <= {'type', 'source', 'unit', 'required', 'format'},
                    f'Лишние поля у {owner}.{key}')
            kind, column = item['type'], nonempty_text(item['source'])
            required, date_format = item.get('required', False), item.get('format')
            require(kind in ('text', 'number', 'timestamp', 'boolean')
                    and type(required) is bool, f'Неверный тип {owner}.{key}')
            require(date_format is None or (date_format == 'YYYY-MM-DD' and kind == 'text'),
                    f'Неверный формат {owner}.{key}')
            unit = item.get('unit')
            if column == 'positions.' + owner:
                positioned_classes.add(owner)
                require(owner in classes['positions'] and kind == 'text' and required,
                        f'Неверная позиция {owner}')
            else:
                base, expected, declared_unit = PASSPORT[column]
                require(base in ancestors_by_class[owner]
                        and (kind, unit) == (expected, declared_unit),
                        f'Неверная привязка {owner}.{key} к {column}')
            if unit is not None:
                require(kind == 'number', f'Единица у нечислового слота {key}')
                nonempty_text(unit)
            slots[owner][key] = Slot(nonempty_text(key), kind, unit, None)
            attributes.append(Attribute(owner, key, column, required, date_format))
    require(positioned_classes == classes['positions'].keys(), 'Не хватает паспортов позиций')

    for table, owners in slot_spec['sources'].items():
        device_class = classes['devices'][table.split('_')[0]]
        for owner, fields in owners.items():
            ancestors = ancestors_by_class[owner]
            is_component = device_class == 'Turbine' and 'Component' in ancestors
            require(device_class in ancestors or is_component, f'{table}: неверный владелец {owner}')
            # Канал узла доступен самому узлу и его турбине.
            allowed_owners = (owner, device_class) if is_component else (owner,)
            for key, binding in fields.items():
                nonempty_text(key)
                require(key not in slots[owner], f'Повтор слота {owner}.{key}')
                positional = isinstance(binding, dict)
                columns = binding if positional else {None: binding}
                if positional:
                    require(set(columns) == set(classes['positions'][owner]),
                            f'Неверные позиции {owner}.{key}')
                units = set()
                for position, column in columns.items():
                    signal_key = f'{table}.{nonempty_text(column)}'
                    signal = remaining.pop(signal_key, None)
                    require(signal is not None, f'Неизвестный или повторный канал {signal_key}')
                    signal_owners[signal_key] = allowed_owners
                    units.add(signal.unit)
                    binding_slot = Slot(key, 'number', signal.unit, signal_key)
                    if positional:
                        positions[owner, position].append(binding_slot)
                    else:
                        slots[owner][key] = binding_slot
                if positional:
                    require(len(units) == 1, f'Разные единицы {owner}.{key}')
                    slots[owner][key] = Slot(key, 'number', units.pop(), None)
    require(not remaining, f'Нет привязок {list(remaining)}')
    for owner, ancestors in ancestors_by_class.items():
        for parent in ancestors[1:]:
            for key in slots[owner].keys() & slots[parent].keys():
                current, inherited = slots[owner][key], slots[parent][key]
                require((current.unit, current.value_type) == (inherited.unit, inherited.value_type),
                        f'Изменён тип или единица {owner}.{key}')
    frames = tuple(Frame(name, 'class', tuple(items.values()), ()) for name, items in slots.items())
    return frames, tuple(attributes), positions, signal_owners


def load_calculations(
    slot_spec: dict, ancestors_by_class: dict, goals: set[str], channels: set[str],
) -> tuple[Calculation, ...]:
    """Сверить уникальность вычисляемых фактов, периоды и происхождение."""
    require(slot_spec['calculations'].keys() == slot_spec['lineage'].keys(), 'Неполный lineage')
    tables = set(slot_spec['sources']) | {'events', 'turbines', 'turbine_monthly_facts'}
    seen, result = set(), []
    for name, item in slot_spec['calculations'].items():
        check_fields(item, 'owner version slots')
        lineage = slot_spec['lineage'][name]
        require(set(lineage) <= {'period', 'inputs', 'key', 'columns', 'coverage',
                                 'end', 'step_seconds'}, f'Неизвестные поля lineage {name}')
        prefix = nonempty_text(item['version']).split('.')[0]
        require(prefix in goals and item['owner'] in ancestors_by_class, f'Неизвестная область {name}')
        outputs = []
        for key, unit in item['slots'].items():
            label = f'{prefix}.{nonempty_text(key)}'
            require(label not in seen, f'Повтор расчётного факта {label}')
            seen.add(label)
            if unit is not None:
                nonempty_text(unit)
            outputs.append(Slot(label, 'number', unit, None))
        inputs = unique_names(lineage['inputs'])
        require(bool(outputs) and set(inputs) <= tables, f'Неверные источники {name}')
        columns = unique_names(lineage['columns']) if 'columns' in lineage else ()
        for column in columns:
            require(any(f'{table}.{column}' in channels for table in inputs),
                    f'Неизвестное поле {name}.{column}')
        period = lineage['period']
        require(period in ('period', 'episode', 'calendar_month', 'interval'),
                f'Неизвестный период {name}')
        step = lineage.get('step_seconds')
        if period == 'interval':
            step = positive_integer(lineage.get('step_seconds', slot_spec['step_seconds']))
            require(step == slot_spec['step_seconds'], f'Неверный шаг {name}')
        else:
            require('step_seconds' not in lineage, f'Лишний шаг {name}')
        coverage = unique_names(lineage['coverage']) if 'coverage' in lineage else ()
        end = nonempty_text(lineage['end']) if 'end' in lineage else None
        result.append(Calculation(nonempty_text(name), item['owner'], item['version'], tuple(outputs),
                                  inputs, columns, unique_names(lineage['key']), period, step,
                                  end, coverage))
    return tuple(result)


def build_models(
    classes: dict, relations: dict, ancestors_by_class: dict, positions: dict, source: Source,
) -> tuple[Model, ...]:
    """Развернуть состав моделей и проверить концы локальных связей."""
    check_fields(relations, 'version predicates links')
    predicates = relations['predicates']
    expected = {
        'IS_A': ('class', 'class', '0..1'),
        'INSTANCE_OF': ('instance', 'class', '1'),
        'PART_OF': ('physical_child', 'physical_owner', '1'),
        'CHARACTERIZED_BY': ('physical_object', 'Signal', '0..*'),
    }
    for name, predicate in predicates.items():
        check_fields(predicate, 'from to count acyclic')
        require(predicate['acyclic'] is True, f'Циклическая связь {name}')
        if name in expected:
            require((predicate['from'], predicate['to'], predicate['count']) == expected[name],
                    f'Изменена сигнатура {name}')
        else:
            require(predicate['from'] in ancestors_by_class and predicate['to'] in ancestors_by_class
                    and predicate['count'] in ('1', '1..*', '0..1', '0..*'),
                    f'Неверная сигнатура {name}')
    require(expected.keys() <= predicates.keys(), 'Отсутствуют базовые связи')
    parts = classes['parts']
    TopologicalSorter({owner: list(children.values()) for owner, children in parts.items()}).prepare()
    links = yaml_list(relations['links'])
    for row in links:
        check_fields(row, 'model subject predicate target')
        require(row['model'] in classes['models'] and row['predicate'] not in expected,
                f'Неверная связь {row}')
    result = []
    reached, pairs = set(), set()
    for root, model in classes['models'].items():
        check_fields(model, 'manufacturer model base')
        pair = nonempty_text(model['manufacturer']), nonempty_text(model['model'])
        require(pair not in pairs and model['base'] in ancestors_by_class[root][1:]
                and 'Device' in ancestors_by_class[model['base']], f'Неоднозначная модель {root}')
        pairs.add(pair)
        nodes = {}

        def expand_parts(owner: str, path: str) -> None:
            """Создать позиции относительно устройства без чтения паспортов."""
            reached.add(owner)
            for segment, child in parts.get(owner, {}).items():
                require('/' not in nonempty_text(segment) and 'Component' in ancestors_by_class[child],
                        f'Неверная часть {segment}')
                nonempty_text(classes['titles'].get(child))
                for position in classes['positions'].get(child, [None]):
                    key = '/'.join(part for part in (path, segment, position) if part)
                    require(key not in nodes, f'Повтор пути {key}')
                    bindings = tuple(positions.get((child, position), ()))
                    nodes[key] = Part(key, path, child, position, bindings)
                    expand_parts(child, key)

        expand_parts(root, '')
        edges = []
        targets = defaultdict(set)
        for row in links:
            if row['model'] != root:
                continue
            subject, predicate_name = nonempty_text(row['subject']), nonempty_text(row['predicate'])
            contract = predicates[predicate_name]
            require(contract['from'] in ancestors_by_class[nodes[subject].class_id],
                    f'Неверный субъект {subject}')
            pattern = nonempty_text(row['target'])
            labels = (classes['positions'][contract['to']]
                      if '{position}' in pattern else ('',))
            for position in labels:
                target = pattern.replace('{position}', position)
                group = targets[subject, predicate_name]
                target_ancestors = ancestors_by_class[nodes[target].class_id]
                require(contract['to'] in target_ancestors and target not in group,
                        f'Неоднозначная связь {predicate_name} с {target}')
                group.add(target)
                edges.append(Relation(subject, predicate_name, target, source))
        for predicate_name, contract in predicates.items():
            if predicate_name in expected:
                continue
            graph = {}
            for path, node in nodes.items():
                if contract['from'] in ancestors_by_class[node.class_id]:
                    group = targets[path, predicate_name]
                    count = contract['count']
                    require((not count.startswith('1') or bool(group))
                            and (count.endswith('*') or len(group) <= 1),
                            f'Нарушена кратность {path}.{predicate_name}')
                    graph[path] = group
            TopologicalSorter(graph).prepare()
        result.append(Model(root, *pair, model['base'], tuple(nodes.values()), tuple(edges)))
    require((parts.keys() | classes['positions'].keys()) <= reached, 'Недостижимый компонент')
    return tuple(result)
