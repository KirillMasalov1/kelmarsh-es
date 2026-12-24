"""Приёмка полной поставки знаний без БД и рабочих экземпляров."""

import shutil
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import yaml

from backend.domain import ContractError, Source
from knowledge.definitions import KnowledgeLoader
from knowledge.loader import YamlKnowledgeLoader, load_bundle
from knowledge.productions import load_rules
from knowledge.search import ROOT


class LoaderTests(unittest.TestCase):
    """Проверить комплект, шаблоны и ошибки независимых разделов."""

    def test_version(self) -> None:
        """Протокол загрузки проверяет источник до выдачи поставки."""
        loader: KnowledgeLoader = YamlKnowledgeLoader()
        source = Source('Kelmarsh ES', '1', str(ROOT))
        self.assertEqual(loader.load(source), load_bundle())
        for name, version in [('Kelmarsh ES', '0'), ('other', '1')]:
            with self.assertRaises(ContractError):
                loader.load(Source(name, version, str(ROOT)))

    def test_graph(self) -> None:
        """Все статические концы связей разрешены, паспортов турбин ещё нет."""
        bundle = load_bundle()
        frames = {f.id: f for f in bundle.frames}
        self.assertEqual(len(frames), len(bundle.frames))
        channels = {s.key: s for s in bundle.signals}
        self.assertEqual(Counter(k.split('.')[0] for k in channels), {
            'turbine_measurements': 71, 'meter_measurements': 3, 'pmu_measurements': 5,
        })
        parents = {}
        for edge in bundle.relations:
            self.assertIn(edge.subject, frames)
            self.assertEqual(frames[edge.target].kind, 'class')
            self.assertNotIn(edge.subject, parents)
            parents[edge.subject] = edge.target
        self.assertEqual(parents['farm/kelmarsh'], 'Farm')
        self.assertEqual(parents['MM92'], 'Turbine')
        self.assertEqual({f.id for f in bundle.frames if f.kind == 'instance'},
                         {*channels, 'farm/kelmarsh'})
        power = channels['turbine_measurements.power_kw']
        self.assertEqual((power.header, power.unit, power.statistic), ('Power (kW)', 'kW', 'mean'))
        self.assertEqual(parents[power.key], 'Signal')
        self.assertIn('turbine_measurements.lost_kwh', bundle.schema.provider_estimates)
        self.assertEqual(len(bundle.schema.pilots), 8)
        self.assertEqual(len(bundle.productions), 27)
        self.assertEqual(len(bundle.goals), 14)
        linked = {branch.hypothesis for goal in bundle.goals for branch in goal.alternatives}
        self.assertEqual({item.id for item in bundle.hypotheses}, linked)
        self.assertTrue(all(item.verification and item.next_step for item in bundle.hypotheses))

    def test_templates(self) -> None:
        """Позиции, родительские пути и источники сохраняются после чтения."""
        bundle = load_bundle()
        model, = bundle.schema.models
        nodes = {part.path: part for part in model.parts}
        self.assertEqual(len(nodes), 20)
        self.assertEqual(nodes['drivetrain/gearbox/lubrication'].owner_path,
                         'drivetrain/gearbox')
        self.assertEqual(nodes['rotor/blade/B'].bindings[0].signal,
                         'turbine_measurements.pitch_b_deg')
        self.assertEqual({edge.target for edge in model.links},
                         {f'rotor/blade/{pos}' for pos in 'ABC'})
        self.assertEqual({s.key for s in nodes['axis/2'].bindings}, {'temperature_c', 'current_a'})
        formulas = {item.name: item for item in bundle.schema.calculations}
        self.assertEqual(len(formulas['backend.losses.calculate_losses'].columns), 7)
        self.assertIsNone(formulas['turbine_monthly_facts'].step_seconds)
        self.assertEqual(formulas['F02.features.v1'].step_seconds, 600)
        self.assertEqual(formulas['F14.features.v1'].owner, 'Device')

    def test_rule_input_scope(self) -> None:
        """Оба входа загрузчика отклоняют чужой канал и чужой шаг расчёта."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'knowledge'
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(ROOT.parent / 'database/mappings', root.parent / 'database/mappings')
            bundle = load_bundle(root)
            self.assertEqual(load_rules(root), bundle.productions)
            cases = (
                ('loss', 'LOSS.R02', 'turbine_measurements.downtime_kwh',
                 'meter_measurements.export_kwh'),
                ('loss', 'LOSS.R02', 'turbine_measurements.downtime_kwh',
                 'pmu_measurements.export_kwh'),
                ('scenarios', 'LOSS.R05', 'step_seconds: 600', 'step_seconds: 300'),
            )
            for filename, rule_id, original, invalid in cases:
                path = root / 'rules' / (filename + '.yaml')
                content = path.read_text()
                start = content.index('  - id: ' + rule_id)
                path.write_text(content[:start] + content[start:].replace(original, invalid, 1))
                try:
                    for loader in (load_bundle, load_rules):
                        with self.subTest(rule=rule_id, loader=loader.__name__, invalid=invalid):
                            with self.assertRaisesRegex(ContractError, rule_id):
                                loader(root)
                finally:
                    path.write_text(content)

    def test_channel_ownership(self) -> None:
        """Допускать свой канал счётчика, наследование и узлы своей турбины."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'knowledge'
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(ROOT.parent / 'database/mappings', root.parent / 'database/mappings')
            path = root / 'rules/scenarios.yaml'
            document = yaml.safe_load(path.read_text())
            rules = {rule['id']: rule for rule in document['rules']}
            rules['POWER.01']['scope']['class'] = 'MM92'
            meter_rule = rules['Q01']
            meter_rule['scope'] = {'class': 'GridMeter', 'window': 'interval', 'step_seconds': 600}
            meter_rule['inputs'] = {'energy': 'meter_measurements.export_kwh'}
            meter_rule['parameters'] = {}
            meter_rule['condition'] = {'quality': {'fact': 'energy', 'is': 'missing'}}
            path.write_text(yaml.safe_dump(document, allow_unicode=True))
            self.assertEqual(len(load_rules(root)), 27)
            meter_rule['inputs']['energy'] = 'turbine_measurements.export_kwh'
            path.write_text(yaml.safe_dump(document, allow_unicode=True))
            with self.assertRaisesRegex(ContractError, 'Q01'):
                load_bundle(root)

    def test_invalid(self) -> None:
        """Любая несогласованная часть отклоняет всю версию."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'knowledge'
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(ROOT.parent / 'database/mappings', root.parent / 'database/mappings')
            cases = (
                ('goals/presentation', '{energy}', '{unknown}'),
                ('goals/presentation', '{value}', '{value.__class__}'),
                ('goals/presentation', '{channels}', '{channels:04}'),
                ('goals/presentation', 'missing total machines months',
                 'missing total machines machines'),
                ('goals/presentation', 'display.limit: "5"', 'display.limit: "0"'),
                ('goals/execution', 'selection_rule: LINK.01', 'selection_rule: POWER.01'),
                ('goals/execution', 'minimum_peers: 3', 'minimum_peers: 0'),
                ('goals/execution', 'goal: F10, when: hot_runs', 'goal: F07, when: hot_runs'),
                ('goals/verdicts', '{action}', '{action.__class__}'),
                ('manifest', 'WIND.01', 'UNKNOWN'),
                ('manifest', 'scenarios.yaml', 'missing.yaml'),
                ('frames/classes', 'Device: null', 'Device: MM92'),
                ('frames/classes', 'shaft: Shaft', 'shaft: Drivetrain'),
                ('frames/classes', 'hub: Hub', 'hub: Unknown'),
                ('frames/classes', 'farm/kelmarsh', 'MM92'),
                ('frames/classes', 'A, B, C', 'A, A, C'),
                ('frames/slots', 'B: pitch_b_deg', 'B: pitch_a_deg'),
                ('frames/slots', 'B: pitch_b_deg, ', ''),
                ('frames/slots', 'turbines.rated_kw, unit: kW', 'turbines.rated_kw, unit: W'),
                ('frames/slots', 'turbines.country', 'turbines.unknown'),
                ('frames/slots', 'columns: [power_kw', 'columns: [missing'),
                ('frames/slots', 'version: F01.monthly', 'version: F99.monthly'),
                ('frames/slots', 'step_seconds: 600', 'step_seconds: 60'),
                ('signals/catalog', 'mean: [turbine_measurements.power_kw]', 'mean: [unknown]'),
                ('relations/types', 'subject: pitch', 'subject: yaw'),
                ('relations/types', 'count: "1..*"', 'count: "1"'),
                ('relations/types', 'rotor/blade/{position}', 'axis/{position}'),
                ('goals/presentation', '{usable} из {expected}', '{usable} из {value}'),
                ('rules/loss', 'related_goal: F05', 'related_goal: F99'),
                ('rules/scenarios', 'id: ENERGY.01', 'id: LOSS.R01'),
                ('rules/scenarios', 'F01.present', 'F01.unknown'),
                ('rules/scenarios', 'goal: F01', 'goal: F14'),
                ('../database/mappings/turbine', 'Power (kW)', 'Power (W)'),
            )
            for filename, old, new in cases:
                path = root / (filename + '.yaml')
                original = path.read_text()
                self.assertIn(old, original)
                with self.subTest(filename=filename, field=old):
                    path.write_text(original.replace(old, new, 1))
                    try:
                        with self.assertRaises(ContractError):
                            load_bundle(root)
                    finally:
                        path.write_text(original)
            (root / 'signals/catalog.yaml').unlink()
            with self.assertRaises(ContractError):
                load_bundle(root)


class AdviceTests(unittest.TestCase):
    """Отчёт должен подсказывать действие по каждому вопросу."""

    def test_every_goal_has_recommendation(self) -> None:
        """У каждой цели есть правило с проверяемым следующим шагом."""
        bundle = load_bundle()
        advised = {
            production.rule.goal for production in bundle.productions
            if any(action.kind == 'finding' and action.target == 'recommendation'
                   for action in production.program.actions)
        }
        self.assertEqual({goal.id for goal in bundle.goals} - advised, set())

    def test_quoted_questions_exist(self) -> None:
        """Вопрос в кавычках должен существовать: клиент делает из него кнопку."""
        bundle = load_bundle()
        titles = {goal.title for goal in bundle.goals}
        for production in bundle.productions:
            for action in production.program.actions:
                if action.kind == 'finding' and action.target == 'recommendation':
                    quoted = {part.partition('»')[0] for part in action.value.split('«')[1:]}
                    self.assertLessEqual(quoted, titles, production.rule.id)
