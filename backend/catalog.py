"""Каталог знаний и доступ к применимым правилам."""

from collections import defaultdict
from dataclasses import dataclass, field, fields
from datetime import date, datetime

from knowledge.definitions import Bundle, Goal, Model, Production, Schema

from .domain import (
    Asset, Check, ContractError, Frame, Mode, Option, Property, Relation, Rule, Scope, Slot,
    Source, TurbinePassport,
)

_VALUE_TYPES = {
    'text': str, 'number': (int, float), 'boolean': bool, 'timestamp': datetime,
}


@dataclass(frozen=True, slots=True)
class Catalog:
    """Согласованная версия модели объектов и знаний на время запуска.

    bundle задаёт классы, сигналы, цели и правила. assets содержит экземпляры
    устройств с паспортами и узлы их моделей, links — прямые связи этих
    экземпляров. Индексы строятся при создании и отклоняют повтор ID и связи
    с неизвестными концами. Каталог неизменяем и не обращается к БД.
    """

    bundle: Bundle
    assets: tuple[Frame, ...]
    links: tuple[Relation, ...] = ()
    scada_years: tuple[int, ...] = ()
    _frames: dict[str, Frame] = field(init=False, repr=False, compare=False)
    _outgoing: dict[tuple[str, str], tuple[Relation, ...]] = field(
        init=False, repr=False, compare=False)
    _incoming: dict[tuple[str, str], tuple[Relation, ...]] = field(
        init=False, repr=False, compare=False)
    _goals: dict[str, Goal] = field(init=False, repr=False, compare=False)
    _productions: dict[tuple[str, str], Production] = field(
        init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Проверить уникальность фреймов и правил, построить индексы связей.

        Raises:
            ContractError: Повторяется идентификатор фрейма или версия правила либо
                связь ведёт к неизвестному объекту.
        """
        frames: dict[str, Frame] = {}
        for frame in (*self.bundle.frames, *self.assets):
            if frame.id in frames:
                raise ContractError(f'Повтор ID фрейма {frame.id}')
            frames[frame.id] = frame
        outgoing: defaultdict[tuple[str, str], list[Relation]] = defaultdict(list)
        incoming: defaultdict[tuple[str, str], list[Relation]] = defaultdict(list)
        for edge in (*self.bundle.relations, *self.links):
            if edge.subject not in frames or edge.target not in frames:
                raise ContractError(f'Связь {edge.predicate} ведёт к неизвестному объекту: '
                                    f'{edge.subject} → {edge.target}')
            outgoing[edge.subject, edge.predicate].append(edge)
            incoming[edge.target, edge.predicate].append(edge)
        productions = {}
        for production in self.bundle.productions:
            key = production.rule.id, production.rule.version
            if key in productions:
                raise ContractError(f'Повтор правила {key[0]} версии {key[1]}')
            productions[key] = production
        for name, value in (
            ('_frames', frames),
            ('_outgoing', {key: tuple(edges) for key, edges in outgoing.items()}),
            ('_incoming', {key: tuple(edges) for key, edges in incoming.items()}),
            ('_goals', {goal.id: goal for goal in self.bundle.goals}),
            ('_productions', productions),
        ):
            object.__setattr__(self, name, value)

    def version(self) -> Source:
        """Вернуть идентификатор и версию загруженного набора знаний."""
        return self.bundle.version

    def frame(self, object_id: str) -> Frame:
        """Получить фрейм по ID или вызвать ContractError для неизвестного ID.

        Raises:
            ContractError: Объект не найден в каталоге.
        """
        try:
            return self._frames[object_id]
        except KeyError:
            raise ContractError(f'Неизвестный объект {object_id}') from None

    def relations(self, object_id: str, predicate: str) -> tuple[Relation, ...]:
        """Вернуть исходящие связи заданного типа без транзитивного замыкания."""
        self.frame(object_id)
        return self._outgoing.get((object_id, predicate), ())

    def incoming(self, object_id: str, predicate: str) -> tuple[Relation, ...]:
        """Вернуть прямые связи с указанной целью без изменения их направления."""
        self.frame(object_id)
        return self._incoming.get((object_id, predicate), ())

    def classes(self, object_id: str) -> tuple[str, ...]:
        """Вернуть класс экземпляра и его предков от конкретного к общему.

        Raises:
            ContractError: Класс объекта не определён однозначно или цепочка содержит
                цикл.
        """
        links = self.relations(object_id, 'INSTANCE_OF')
        if len(links) != 1:
            raise ContractError(f'Объект {object_id} должен иметь ровно один класс')
        chain = [links[0].target]
        while parents := self.relations(chain[-1], 'IS_A'):
            if len(parents) != 1 or parents[0].target in chain:
                raise ContractError(f'Неоднозначная или циклическая цепочка {chain[-1]}')
            chain.append(parents[0].target)
        return tuple(chain)

    def checks(
        self, scope: Scope, mode: Mode, workspace: str | None = None,
    ) -> tuple[Check, ...]:
        """Выбрать корни по классу объекта и режиму в порядке каталога.

        Без рабочего пространства обзор объединяет оба набора. Для прямого
        запроса доступны все публичные цели независимо от окна интерфейса.

        Args:
            scope: Объект и полуоткрытый период [start, end) в UTC.
            mode: Режим выбора вопросов.
            workspace: Рабочее пространство для обзора, если оно выбрано.

        Returns:
            Корневые проверки в порядке каталога.
        """
        classes = set(self.classes(scope.object_id))
        checks = []
        for goal in self.bundle.goals:
            if goal.entry == 'internal' or classes.isdisjoint(goal.classes):
                continue
            if mode == Mode.COMPREHENSIVE:
                if goal.entry != 'both' or (workspace and workspace not in goal.audience):
                    continue
            checks.append(Check(goal.id, scope))
        return tuple(checks)

    def goal(self, goal_id: str) -> Goal:
        """Получить описание цели из общего индекса планировщика и отбора правил.

        Raises:
            ContractError: Цель отсутствует в каталоге.
        """
        try:
            return self._goals[goal_id]
        except KeyError:
            raise ContractError(f'Неизвестная цель {goal_id}') from None

    def objects(self) -> tuple[Asset, ...]:
        """Перечислить парк, устройства и их узлы для выбора пользователем.

        Парк идёт первым, затем устройства в порядке паспортов, за каждым —
        его узлы. Родитель всегда стоит раньше своих частей.

        Returns:
            Парк, устройства и узлы в порядке показа.
        """
        farm = self.frame(self.incoming('Farm', 'INSTANCE_OF')[0].subject)
        titles = dict(self.bundle.schema.titles)
        options = [Asset(farm.id, _frame_title(farm, 'name'), None, self.classes(farm.id)[0],
                         scada_years=self.scada_years)]
        for frame in self.assets:
            parent = self.relations(frame.id, 'PART_OF')[0].target
            class_id = self.classes(frame.id)[0]
            title = _frame_title(frame, 'title')
            if class_id in titles:
                position = _frame_title(frame, 'position')
                title = titles[class_id] + ('' if position == frame.id else f' {position}')
            passport = None
            if 'Turbine' in self.classes(frame.id):
                properties = {item.key: item.value for item in frame.properties}
                passport = TurbinePassport(**{
                    item.name: properties.get(item.name) for item in fields(TurbinePassport)
                })
            options.append(Asset(frame.id, title, parent, class_id, passport))
        return tuple(options)

    def goals(self, scope: Scope) -> tuple[Option, ...]:
        """Перечислить цели, доступные пользователю для объекта в целевом режиме.

        Args:
            scope: Объект и полуоткрытый период [start, end) в UTC.

        Returns:
            Вопросы, доступные для выбранного объекта.

        Raises:
            ContractError: объект отсутствует в каталоге.
        """
        available = {check.goal: self.goal(check.goal)
                     for check in self.checks(scope, Mode.TARGETED)}
        return tuple(
            Option(goal.id, goal.title, goal.audience, goal.direction, goal.question, goal.tool,
                   tuple(name for name in goal.companions if name in available), goal.entry == 'both')
            for goal in available.values()
        )

    def measured(self, object_id: str) -> tuple[str, tuple[Option, ...]]:
        """Найти устройство с измерениями и каналы объекта для графиков.

        Узел читает измерения устройства, в состав которого входит. У парка
        своих измерений нет, поэтому для него каналов нет.

        Args:
            object_id: Идентификатор объекта в каталоге.

        Returns:
            ID устройства и каналы в порядке связей БЗ.

        Raises:
            ContractError: объект отсутствует в каталоге.
        """
        self.classes(object_id)
        headers = {signal.key: signal.header for signal in self.bundle.signals}
        device = object_id
        farm = self.incoming('Farm', 'INSTANCE_OF')[0].subject
        # Свои каналы идут первыми, затем каналы частей: у турбины видны и её узлы.
        parts = [object_id] if object_id != farm else []
        for part in parts:
            parts.extend(edge.subject for edge in self.incoming(part, 'PART_OF'))
        keys = tuple(dict.fromkeys(
            link.target for part in parts for link in self.relations(part, 'CHARACTERIZED_BY')
            if link.target in headers and link.target.partition('.')[0].endswith('_measurements')
        ))
        while parents := self.relations(device, 'PART_OF'):
            if parents[0].target == farm:
                break
            device = parents[0].target
        return device, tuple(Option(key, headers[key]) for key in keys)

    def production(self, rule: Rule) -> Production:
        """Найти операцию и разрешённые выходы по ID и версии правила.

        Raises:
            ContractError: Правило отсутствует в каталоге.
        """
        try:
            return self._productions[rule.id, rule.version]
        except KeyError:
            raise ContractError(f'Неизвестное правило {rule.id} версии {rule.version}') from None

    def rules(self, check: Check) -> tuple[Rule, ...]:
        """Вернуть применимые правила в порядке зависимостей без циклов.

        Порядок поставки Bundle уже учитывает зависимости между правилами,
        поэтому он сохраняется. Правила других классов объекта пропускаются.

        Args:
            check: Цель проверки с объектом и периодом.

        Returns:
            Применимые правила в порядке зависимостей.
        """
        self.goal(check.goal)
        chain = self.classes(check.scope.object_id)
        return tuple(
            production.rule for production in self.bundle.productions
            if production.rule.goal == check.goal
            and (production.program is None or production.program.owner in chain)
        )


def _frame_title(frame: Frame, key: str) -> str:
    """Взять отображаемое название из паспорта или вернуть ID фрейма."""
    return next((str(prop.value) for prop in frame.properties if prop.key == key), frame.id)


def _validate_passport_properties(device: Frame, chain: tuple[str, ...], schema: Schema,
                      slots: dict[tuple[str, str], Slot]) -> None:
    """Сверить паспорт устройства с объявленными статическими слотами.

    Args:
        device: Паспорт устройства с характеристиками.
        chain: Цепочка классов объекта.
        schema: Схема классов и свойств базы знаний.
        slots: Допустимые свойства классов.

    Raises:
        ContractError: Свойства паспорта повторяются или нарушают схему.
    """
    attributes = {attribute.key: attribute for attribute in schema.attributes
                  if attribute.owner in chain}
    keys = [prop.key for prop in device.properties]
    if len(set(keys)) != len(keys):
        raise ContractError(f'{device.id}: повтор паспортного свойства')
    for prop in device.properties:
        attribute = attributes.get(prop.key)
        if attribute is None:
            raise ContractError(f'{device.id}: неизвестное паспортное свойство {prop.key}')
        slot = slots[attribute.owner, attribute.key]
        if (not isinstance(prop.value, _VALUE_TYPES[slot.value_type])
                or (isinstance(prop.value, bool) and slot.value_type != 'boolean')
                or prop.unit != slot.unit):
            raise ContractError(f'{device.id}: неверный тип или единица {prop.key}')
        if attribute.format == 'YYYY-MM-DD' and not _is_iso_date(prop.value):
            raise ContractError(f'{device.id}: неверная дата {prop.key}')
    for attribute in attributes.values():
        if attribute.required and attribute.key not in keys:
            raise ContractError(f'{device.id}: нет обязательного свойства {attribute.key}')


def _is_iso_date(value: str) -> bool:
    """Принять только календарную дату в точном формате YYYY-MM-DD."""
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _resolve_device_class(device: Frame, schema: Schema) -> tuple[str, Model | None, Property]:
    """Выбрать класс по виду устройства, а при известной модели по изготовителю и модели.

    Args:
        device: Паспорт устройства с характеристиками.
        schema: Схема классов и свойств базы знаний.

    Returns:
        Класс экземпляра, шаблон модели или None и свойство, на котором основан класс.

    Raises:
        ContractError: Не удалось определить класс по паспорту устройства.
    """
    props = {prop.key: prop for prop in device.properties}
    kind = props.get('kind')
    base = dict(schema.devices).get(kind.value) if kind else None
    if base is None:
        raise ContractError(f'{device.id}: неизвестный вид устройства')
    manufacturer, model_name = (props.get(key) for key in ('manufacturer', 'model'))
    identity = (manufacturer and manufacturer.value, model_name and model_name.value)
    model = next((template for template in schema.models
                  if (template.manufacturer, template.model) == identity), None)
    if model and model.base != base:
        raise ContractError(f'{device.id}: модель {model.class_id} несовместима с видом')
    return (model.class_id, model, props['model']) if model else (base, None, kind)


def build_catalog(
    bundle: Bundle, assets: tuple[Frame, ...], scada_years: tuple[int, ...] = (),
) -> Catalog:
    """Связать паспорта с классами и проверить уникальность ID и привязки слотов.

    Для каждого устройства добавляются INSTANCE_OF, PART_OF к парку и
    CHARACTERIZED_BY к его каналам. Для известной модели разворачиваются узлы
    с ID вида «устройство/путь» и связи шаблона. Неизвестная модель остаётся
    базовым классом без узлов. Паспортные свойства сверяются со слотами.

    Args:
        bundle: Проверенная поставка базы знаний.
        assets: Паспорта оборудования из базы данных.
        scada_years: Годы с загруженными архивами SCADA.

    Returns:
        Каталог с привязками объектов, каналов и целей.

    Raises:
        ContractError: Bundle без схемы, повтор ID, неизвестный вид устройства,
            несовместимое или недостающее паспортное свойство, неизвестный канал.
    """
    schema = bundle.schema
    if schema is None:
        raise ContractError('Для каталога нужна схема физической модели')
    farms = [edge.subject for edge in bundle.relations
             if edge.predicate == 'INSTANCE_OF' and edge.target == 'Farm']
    if len(farms) != 1:
        raise ContractError('В поставке должен быть ровно один парк')
    parents = {edge.subject: edge.target for edge in bundle.relations if edge.predicate == 'IS_A'}
    class_slots = {frame.id: frame.slots for frame in bundle.frames if frame.kind == 'class'}
    slots = {(owner, slot.key): slot for owner, items in class_slots.items() for slot in items}
    signals = {signal.key: signal for signal in bundle.signals}
    origin = Source(bundle.version.name, bundle.version.version, 'frames/classes.yaml')

    def ancestors(class_id: str) -> tuple[str, ...]:
        """Развернуть проверенную иерархию от класса до корня для привязки слотов.

        Args:
            class_id: Идентификатор класса.

        Returns:
            Цепочка классов от исходного до корневого.
        """
        chain = [class_id]
        while chain[-1] in parents:
            chain.append(parents[chain[-1]])
        return tuple(chain)

    def bind_channel_relations(owner_id: str, class_id: str, bound: tuple[Slot, ...]) -> list[Relation]:
        """Связать владельца с каналами слотов его классов и привязок позиции.

        Args:
            owner_id: Идентификатор владельца характеристик.
            class_id: Идентификатор класса.
            bound: Привязки характеристик объекта.

        Returns:
            Связи объекта с характеристиками.

        Raises:
            ContractError: Привязка канала несовместима с классом объекта.
        """
        declared = [slot for owner in ancestors(class_id) for slot in class_slots[owner]]
        declared.extend(bound)
        keys = [slot.signal for slot in declared if slot.signal]
        unknown = set(keys) - signals.keys()
        if unknown or len(set(keys)) != len(keys):
            raise ContractError(f'{owner_id}: повторная или неизвестная привязка канала')
        return [Relation(owner_id, 'CHARACTERIZED_BY', key, signals[key].source) for key in keys]

    instances: list[Frame] = []
    links: list[Relation] = []
    for device in assets:
        class_id, model, evidence = _resolve_device_class(device, schema)
        _validate_passport_properties(device, ancestors(class_id), schema, slots)
        instances.append(device)
        links += [Relation(device.id, 'INSTANCE_OF', class_id, evidence.source),
                  Relation(device.id, 'PART_OF', farms[0], evidence.source),
                  *bind_channel_relations(device.id, class_id, ())]
        for part in model.parts if model else ():
            node = f'{device.id}/{part.path}'
            owner = f'{device.id}/{part.owner_path}' if part.owner_path else device.id
            position = () if part.position is None else (Property(
                'position', part.position, None,
                Source(origin.name, origin.version, f'{origin.locator}#positions.{part.class_id}'),
            ),)
            instances.append(Frame(node, 'instance', part.bindings, position))
            links += [Relation(node, 'INSTANCE_OF', part.class_id, origin),
                      Relation(node, 'PART_OF', owner, origin),
                      *bind_channel_relations(node, part.class_id, part.bindings)]
        links += [Relation(f'{device.id}/{edge.subject}', edge.predicate,
                           f'{device.id}/{edge.target}', edge.source)
                  for edge in (model.links if model else ())]
    return Catalog(bundle, tuple(instances), tuple(links), scada_years)
