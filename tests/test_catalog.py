"""Сборка каталога из БЗ и паспортов без подключения к БД."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import cache

from backend.catalog import Catalog, build_catalog
from backend.domain import (
    Asset, Check, ContractError, Coverage, Fact, Frame, Memory, Mode, Period, Property, Quality,
    Relation, Scope, Source,
)
from backend.evaluator import RuleEvaluator
from knowledge.definitions import Bundle
from knowledge.loader import load_bundle

START = datetime(2022, 1, 1, tzinfo=UTC)
PASSPORT = Source('Kelmarsh_WT_static.csv', 'md5', 'turbines')


@cache
def bundle() -> Bundle:
    """Загрузить настоящую поставку один раз для всех проверок."""
    return load_bundle()


def device(device_id: str, kind: str | None = 'turbine', **extra: object) -> Frame:
    """Создать паспорт с названием и видом. Значение None удаляет свойство."""
    values = {'title': f'Устройство {device_id}', 'kind': kind} | extra
    units = {'rated_kw': 'kW', 'height_m': 'm', 'latitude': 'deg', 'longitude': 'deg'}
    return Frame(device_id, 'instance', (), tuple(
        Property(key, value, units.get(key), PASSPORT)
        for key, value in values.items() if value is not None
    ))


def turbine(device_id: str, **extra: object) -> Frame:
    """Создать паспорт турбины Senvion MM92."""
    return device(device_id, **{
        'manufacturer': 'Senvion', 'model': 'MM92', 'rated_kw': 2050.0, 'height_m': 78.5,
        'commissioned': '2016-04-15',
    } | extra)


def catalog() -> Catalog:
    """Собрать каталог из двух турбин, счётчика и PMU."""
    return build_catalog(bundle(), (
        turbine('1'), turbine('2'), device('Grid_Meter', 'meter'), device('PMU', 'pmu'),
    ))


def channels(cat: Catalog, object_id: str) -> set[str]:
    """Собрать каналы устройства и всех его узлов."""
    nodes = [frame.id for frame in cat.assets if frame.id.startswith(object_id + '/')]
    ids = [object_id, *nodes]
    return {edge.target for item in ids for edge in cat.relations(item, 'CHARACTERIZED_BY')}


class CatalogTests(unittest.TestCase):
    """Связи экземпляров, классы, каналы и применимые проверки."""

    def test_workspace_questions(self) -> None:
        """Проверить обе роли и состав связанных вопросов на четырёх типах объектов."""
        registry = catalog()
        expected = {
            'farm/kelmarsh': (4, 5), '1': (5, 3),
            '1/drivetrain/gearbox': (1, 0), 'Grid_Meter': (0, 0),
        }
        for device_id, counts in expected.items():
            options = registry.goals(Scope(device_id, Period(START, START + timedelta(days=1))))
            ids = {item.id for item in options}
            self.assertTrue(all(set(item.companions) <= ids - {item.id} for item in options))
            self.assertEqual(tuple(sum(bool(item.question) and role in item.audience
                                       for item in options)
                                   for role in ('mechanic', 'analyst')), counts)
            self.assertIn('quality', {item.tool for item in options})

    def test_device_links(self) -> None:
        """Турбина связана с классом модели, предками и парком."""
        cat = catalog()
        self.assertEqual(cat.classes('1'), ('MM92', 'Turbine', 'Device'))
        self.assertEqual(cat.classes('Grid_Meter'), ('GridMeter', 'Device'))
        self.assertEqual(cat.classes('PMU'), ('PMUDevice', 'Device'))
        self.assertEqual(cat.relations('1', 'PART_OF')[0].target, 'farm/kelmarsh')
        self.assertEqual(cat.relations('1', 'INSTANCE_OF')[0].source, PASSPORT)
        self.assertEqual(
            {edge.subject for edge in cat.incoming('farm/kelmarsh', 'PART_OF')},
            {'1', '2', 'Grid_Meter', 'PMU'},
        )
        self.assertEqual(cat.frame('1').properties[0].value, 'Устройство 1')

    def test_class_chain_errors(self) -> None:
        """Цепочка классов отвергает цикл, двух родителей и два класса экземпляра."""
        base = catalog()
        without_parent = tuple(
            edge for edge in bundle().relations
            if (edge.subject, edge.predicate) != ('Turbine', 'IS_A')
        )
        extra = {
            'цикл': (without_parent, Relation('Turbine', 'IS_A', 'MM92', PASSPORT)),
            'два родителя': (bundle().relations, Relation('Turbine', 'IS_A', 'GridMeter', PASSPORT)),
            'два класса': (bundle().relations, Relation('1', 'INSTANCE_OF', 'Turbine', PASSPORT)),
        }
        for name, (relations, edge) in extra.items():
            broken = Catalog(replace(bundle(), relations=(*relations, edge)), base.assets, base.links)
            with self.subTest(name), self.assertRaises(ContractError):
                broken.classes('1')
        for name in ('1/rotor', '1/rotor/blade/A'):
            self.assertEqual(base.classes(name)[-1], 'Component')

    def test_nodes(self) -> None:
        """Каждая машина получает собственное дерево узлов и позиции."""
        cat = catalog()
        for number in ('1', '2'):
            nodes = [frame.id for frame in cat.assets if frame.id.startswith(number + '/')]
            self.assertEqual(len(nodes), 20)
        first, second = (f'{number}/drivetrain/gearbox/lubrication' for number in '12')
        self.assertEqual(cat.classes(first), cat.classes(second))
        self.assertEqual(cat.relations(first, 'PART_OF')[0].target, '1/drivetrain/gearbox')
        self.assertEqual(cat.relations(second, 'PART_OF')[0].target, '2/drivetrain/gearbox')
        blade = cat.frame('1/rotor/blade/B')
        self.assertEqual([(prop.key, prop.value) for prop in blade.properties], [('position', 'B')])
        self.assertEqual(
            [edge.subject for edge in cat.incoming('1/rotor/blade/A', 'ACTS_ON')], ['1/pitch'],
        )

    def test_channels(self) -> None:
        """Каналы устройства различны, лопасть получает только свой угол."""
        cat = catalog()
        self.assertEqual(len(channels(cat, '1')), 71)
        self.assertEqual(len(channels(cat, 'Grid_Meter')), 3)
        self.assertEqual(len(channels(cat, 'PMU')), 5)
        self.assertEqual(
            [edge.target for edge in cat.relations('1/rotor/blade/A', 'CHARACTERIZED_BY')],
            ['turbine_measurements.pitch_a_deg'],
        )
        self.assertEqual(
            {edge.target for edge in cat.relations('1/axis/2', 'CHARACTERIZED_BY')},
            {'turbine_measurements.motor_axis_2_c', 'turbine_measurements.motor_axis_2_a'},
        )
        power = cat.relations('1', 'CHARACTERIZED_BY')[0]
        self.assertIn('database/mappings/', power.source.locator)

    def test_unknown_model(self) -> None:
        """Неизвестная модель остаётся базовым классом без узлов."""
        cat = build_catalog(bundle(), (device('9', manufacturer='Acme', model='X1'),))
        self.assertEqual(cat.classes('9'), ('Turbine', 'Device'))
        self.assertEqual([frame.id for frame in cat.assets], ['9'])

    def test_unknown_ids(self) -> None:
        """Неизвестный объект отвергается во всех запросах."""
        cat = catalog()
        for method in (cat.frame, cat.classes):
            with self.subTest(method=method.__name__), self.assertRaises(ContractError):
                method('7')
        with self.assertRaises(ContractError):
            cat.relations('7', 'IS_A')
        with self.assertRaises(ContractError):
            cat.incoming('7', 'IS_A')
        self.assertEqual(cat.relations('1', 'NO_SUCH'), ())
        with self.assertRaises(ContractError):
            cat.classes('Turbine')

    def test_invalid_assets(self) -> None:
        """Повторы, неверные виды и несовместимые паспорта отвергаются."""
        valid = turbine('1')
        bad_unit = replace(valid, properties=tuple(
            replace(prop, unit='MW') if prop.key == 'rated_kw' else prop
            for prop in valid.properties
        ))
        cases = {
            'повтор ID': (valid, valid),
            'вид': (device('1', 'solar'),),
            'нет вида': (turbine('1', kind=None),),
            'нет названия': (turbine('1', title=None),),
            'неизвестное свойство': (device('1', color='red'),),
            'единица': (bad_unit,),
            'формат даты': (turbine('1', commissioned='2016-4-5'),),
            'тип значения': (turbine('1', alias=5),),
            'число вместо текста': (turbine('1', rated_kw=True),),
            'повтор свойства': (replace(valid, properties=valid.properties * 2),),
            'модель вне вида': (device('1', 'meter', manufacturer='Senvion', model='MM92'),),
        }
        for name, assets in cases.items():
            with self.subTest(name), self.assertRaises(ContractError):
                build_catalog(bundle(), assets)
        with self.assertRaises(ContractError):
            build_catalog(replace(bundle(), schema=None), (valid,))

    def test_checks(self) -> None:
        """Режим выбирает цели по классу объекта и способу входа."""
        cat = catalog()
        scope = Scope('1', Period(START, START + timedelta(minutes=10)))

        def goals(mode: Mode) -> list[str]:
            return [check.goal for check in cat.checks(scope, mode)]

        self.assertEqual(goals(Mode.COMPREHENSIVE),
                         ['F01', 'F02', 'F04', 'F05', 'F06', 'F07', 'F08', 'F09', 'F11', 'F14'])
        for workspace, expected in (
            ('mechanic', ['F04', 'F05', 'F06', 'F07', 'F08', 'F09', 'F14']),
            ('analyst', ['F01', 'F02', 'F11', 'F14']),
        ):
            checks = cat.checks(scope, Mode.COMPREHENSIVE, workspace)
            self.assertEqual([check.goal for check in checks], expected)
            self.assertEqual([option.id for option in cat.goals(scope)
                              if option.overview and workspace in option.audience], expected)
        self.assertEqual(goals(Mode.TARGETED),
                         ['F01', 'F02', 'F04', 'F05', 'F06', 'F07', 'F08', 'F09',
                          'F10', 'F11', 'F12', 'F14'])
        self.assertTrue(all(check.scope == scope for check in cat.checks(scope, Mode.TARGETED)))
        farm = replace(scope, object_id='farm/kelmarsh')
        for workspace, expected in (
            ('analyst', ['F01', 'F02', 'F03', 'F11', 'F13', 'F14']),
            ('mechanic', ['F04', 'F05', 'F06', 'F08', 'F09', 'F14']),
        ):
            checks = cat.checks(farm, Mode.COMPREHENSIVE, workspace)
            self.assertEqual([check.goal for check in checks], expected)
            self.assertEqual(cat.checks(scope, Mode.TARGETED, workspace),
                             cat.checks(scope, Mode.TARGETED))
        self.assertNotIn('F07', [check.goal for check in cat.checks(farm, Mode.TARGETED)])
        node = replace(scope, object_id='1/drivetrain/gearbox/lubrication')
        self.assertEqual([check.goal for check in cat.checks(node, Mode.COMPREHENSIVE)],
                         ['F09', 'F14'])
        with self.assertRaises(ContractError):
            cat.checks(replace(scope, object_id='7'), Mode.TARGETED)

    def test_options(self) -> None:
        """Список объектов начинается с парка, цели соответствуют классу объекта."""
        cat = catalog()
        options = cat.objects()
        by_id = {option.id: option for option in options}
        self.assertEqual(options[0], Asset('farm/kelmarsh', 'Kelmarsh', None, 'Farm'))
        self.assertEqual([option.id for option in options if option.parent == 'farm/kelmarsh'],
                         ['1', '2', 'Grid_Meter', 'PMU'])
        machine = by_id['1']
        self.assertEqual(machine.passport.rated_kw, 2050)
        self.assertEqual(machine.passport.commissioned, '2016-04-15')
        self.assertIsNone(machine.passport.elevation_m)
        self.assertIsNone(by_id['1/drivetrain/gearbox'].passport)
        self.assertEqual(by_id['1/drivetrain/gearbox'],
                         Asset('1/drivetrain/gearbox', 'Редуктор', '1/drivetrain', 'Gearbox'))
        self.assertEqual(by_id['2/rotor/blade/B'].title, 'Лопасть B')
        seen = set()
        for option in options:
            self.assertTrue(option.parent is None or option.parent in seen, option.id)
            seen.add(option.id)
        self.assertEqual(len(seen), len(cat.assets) + 1)
        window = Period(START, START + timedelta(minutes=10))
        turbine_goals = {option.id: option.title for option in cat.goals(Scope('1', window))}
        self.assertEqual(turbine_goals['F02'], 'Недовыработка и возможные объяснения')
        self.assertTrue({'F11', 'F12'} <= turbine_goals.keys())
        self.assertFalse({'F03', 'F13'} & turbine_goals.keys())
        farm_goals = {option.id for option in cat.goals(Scope('farm/kelmarsh', window))}
        self.assertTrue({'F03', 'F13'} <= farm_goals)
        with self.assertRaises(ContractError):
            cat.goals(Scope('7', window))

    def test_rules(self) -> None:
        """Правила фильтруются по цели и классу и сохраняют порядок поставки."""
        cat = catalog()
        scope = Scope('1', Period(START, START + timedelta(minutes=10)))
        rules = cat.rules(Check('F02', scope))
        ids = [rule.id for rule in rules]
        self.assertEqual(sorted(ids), [f'LOSS.P0{n}' for n in range(1, 5)]
                         + [f'LOSS.R0{n}' for n in range(1, 7)])
        self.assertEqual(cat.production(rules[0]).rule, rules[0])
        self.assertEqual(cat.rules(Check('F02', replace(scope, object_id='farm/kelmarsh'))), ())
        self.assertEqual([rule.id for rule in cat.rules(Check('F14', scope))], ['Q01', 'Q02'])
        with self.assertRaises(ContractError):
            cat.rules(Check('F99', scope))
        with self.assertRaises(ContractError):
            cat.production(replace(rules[0], version='99'))

    def test_evaluator_resolves_class(self) -> None:
        """Исполнитель находит класс турбины через связи каталога."""
        cat = catalog()
        window = Scope('1', Period(START, START + timedelta(minutes=10)))
        check = Check('F02', window)
        rule = cat.rules(check)[0]

        def fact(key: str, value: float) -> Fact:
            return Fact(key, window, f'turbine_measurements.{key}', value, 'kW',
                        Quality.VALID, Coverage(1, 1, 1), (), None)

        memory = Memory((fact('power_kw', 5.0), fact('potential_kw', 3.0)), (), (), ())
        evaluation = RuleEvaluator().evaluate(check, rule, memory, cat)
        self.assertEqual(evaluation.decision.outcome, 'matched')
        self.assertEqual(evaluation.decision.evidence, ('power_kw', 'potential_kw'))
        with self.assertRaises(ContractError):
            RuleEvaluator().evaluate(
                Check('F02', replace(window, object_id='farm/kelmarsh')), rule, memory, cat,
            )


if __name__ == '__main__':
    unittest.main()
