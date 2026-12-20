"""Контроль деклараций и решений F02 на изолированных фактах."""

import shutil
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import yaml

from backend.domain import Check, ContractError, Fact, Memory, Period, Quality, Scope, Source
from backend.evaluator import RuleEvaluator, evaluate_production
from knowledge.productions import load_rules
from knowledge.search import ROOT

START = datetime(2022, 1, 1, tzinfo=UTC)
SCOPE = Scope('3', Period(START, START + timedelta(minutes=10)))
CHECK = Check('F02', SCOPE)


def fact(key: str, value: float | None, unit: str = 'kWh') -> Fact:
    """Создать одно измерение с известной областью."""
    quality = Quality.MISSING if value is None else Quality.VALID
    return Fact(key, SCOPE, 'turbine_measurements.' + key, value, unit, quality,
                None, (Source('test', '1', key),), None)


class ProductionTests(unittest.TestCase):
    """Проверить логические исходы, действия и ошибки загрузки."""

    def setUp(self) -> None:
        """Подготовить независимую поставку для изменения условий."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'knowledge'
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT.parent / 'database/mappings', self.root.parent / 'database/mappings')
        self.path = self.root / 'rules/loss.yaml'
        self.doc = yaml.safe_load(self.path.read_text())
        self.first, self.second = self.doc['rules'][:2]
        self.inputs = [fact('lost_kwh', -1), fact('power_kw', 12, 'kW'),
                       fact('potential_kw', 6, 'kW')]

    def reload(self) -> dict:
        """Прочитать изменённую декларацию тем же загрузчиком."""
        self.path.write_text(yaml.safe_dump(self.doc))
        return {p.rule.id: p for p in load_rules(self.root)}

    def test_outcomes(self) -> None:
        """Проверить точную границу, пропуск и противоречивые данные."""
        production = self.reload()['LOSS.R01']
        cases = [
            (self.inputs, 'matched'), ([fact('lost_kwh', 0)], 'insufficient'),
            (self.inputs[:1], 'insufficient'),
            (self.inputs + [replace(self.inputs[1], id='other', value=1)], 'conflict'),
            ([self.inputs[0], replace(self.inputs[1], quality=Quality.SUSPECT),
              self.inputs[2]], 'insufficient'),
        ]
        for facts, expected in cases:
            with self.subTest(expected=expected):
                result = evaluate_production(production, CHECK, facts, object_class='Turbine')
                self.assertEqual(result.decision.outcome, expected)
                self.assertEqual(bool(result.facts), expected == 'matched')
                if result.facts:
                    self.assertEqual(result.facts[0].derived_by, result.decision.id)
                if expected == 'conflict':
                    self.assertIn('other', result.decision.evidence)

    def test_evidence(self) -> None:
        """Применить обработчик по контракту к экземпляру подкласса."""
        production = self.reload()['LOSS.R02']
        catalog = Mock()
        catalog.production.return_value = production
        catalog.classes.return_value = ('MM92', 'Turbine')
        memory = Memory((fact('downtime_kwh', 3),), (), (), ())
        result = RuleEvaluator().evaluate(CHECK, production.rule, memory, catalog)
        catalog.classes.assert_called_once_with(CHECK.scope.object_id)
        self.assertEqual(result.testimony[0].hypothesis, 'H_STOP')
        self.assertEqual(result.testimony[0].decision_id, result.decision.id)
        self.assertEqual(result.findings[0].decision_ids, (result.decision.id,))
        self.assertEqual(result.decision.follow_up, ())

    def test_curtailment(self) -> None:
        """Различать учтённое ограничение, ноль и пропуск при простое."""
        rules = self.reload()
        for value, expected in ((1, 'matched'), (0, 'unmatched'), (None, 'insufficient')):
            facts = [fact('downtime_kwh', 1), fact('curtailment_kwh', value)]
            result = evaluate_production(
                rules['LOSS.R03'], CHECK, facts, object_class='Turbine',
            )
            self.assertEqual(result.decision.outcome, expected)
            if value:
                self.assertEqual(result.testimony[0].hypothesis, 'H_LIMIT')
                stop = evaluate_production(
                    rules['LOSS.R02'], CHECK, facts, object_class='Turbine',
                )
                self.assertEqual(stop.testimony[0].hypothesis, 'H_STOP')
            else:
                self.assertFalse(result.testimony)

    def test_quality_and_alternatives(self) -> None:
        """Явный пропуск отличим от отсутствия входа, NOT сохраняет неизвестность."""
        self.first['inputs']['total'] = 'turbine_measurements.lost_kwh'
        self.first['condition'] = {'any': [
            {'not': self.first['condition']},
            {'quality': {'fact': 'total', 'is': 'missing'}},
        ]}
        self.first['outcomes']['matched'].append({'follow_up': 'F14'})
        production = self.reload()['LOSS.R01']
        result = evaluate_production(production, CHECK, [fact('lost_kwh', None)],
                                     object_class='Turbine')
        self.assertEqual(result.decision.follow_up, (Check('F14', SCOPE),))
        self.assertEqual(evaluate_production(
            production, CHECK, [], object_class='Turbine',
        ).decision.outcome, 'insufficient')

    def test_above_model(self) -> None:
        """Проверить сравнение мощностей независимо от Total."""
        rules = self.reload()
        self.assertNotIn('LOSS.R07', rules)
        production = rules['LOSS.R01']
        for total in ([], [fact('lost_kwh', 0)], [fact('lost_kwh', -1)],
                      [fact('lost_kwh', None)], [fact('lost_kwh', 1)]):
            result = evaluate_production(
                production, CHECK, self.inputs[1:] + total, object_class='Turbine',
            )
            self.assertEqual(result.facts[0].key, 'F02.above_model')
            self.assertIs(result.facts[0].value, True)
            self.assertEqual(set(result.decision.evidence), {'power_kw', 'potential_kw'})
            self.assertEqual(result.findings[0].decision_ids, (result.decision.id,))
        for power in (6, 5):
            result = evaluate_production(
                production, CHECK, [fact('power_kw', power, 'kW'), self.inputs[2]],
                object_class='Turbine',
            )
            self.assertEqual(result.decision.outcome, 'unmatched')

    def test_ready_calculation(self) -> None:
        """Проверить чтение готового расчёта в изолированной декларации."""
        key = 'F02.calculated_loss_kwh'
        self.first['inputs'] = {'estimate': key, 'total': 'turbine_measurements.lost_kwh'}
        self.first['condition'] = {'lt': [{'fact': 'estimate'}, {'fact': 'total'}]}
        production = self.reload()['LOSS.R01']
        for value, expected in ((-1, 'matched'), (0, 'unmatched'), (None, 'insufficient')):
            calculated = replace(fact('estimate', value), key=key)
            result = evaluate_production(
                production, CHECK, [fact('lost_kwh', 0), calculated], object_class='Turbine',
            )
            self.assertEqual(result.decision.outcome, expected)

    def test_cycle(self) -> None:
        """Вход из собственного результата создаёт цикл зависимостей."""
        self.first['inputs']['flag'] = 'F02.above_model'
        self.first['condition'] = {'quality': {'fact': 'flag', 'is': 'valid'}}
        with self.assertRaises(ContractError):
            self.reload()

    def test_reject_invalid(self) -> None:
        """Не допускать арифметику, произвольный код и несовместимые типы."""
        self.first['inputs']['energy'] = 'turbine_measurements.lost_kwh'
        for condition in (
            {'subtract': [1, 2]}, {'all': []}, {'eval': 'True'},
            {'gt': [{'subtract': []}, {'fact': 'actual'}]},
            {'gt': [{'fact': 'actual'}, {'fact': 'energy'}]},
            {'eq': [{'fact': 'unknown'}, {'fact': 'actual'}]},
        ):
            self.first['condition'] = condition
            with self.subTest(condition=condition), self.assertRaises(ContractError):
                self.reload()

    def test_invalid_actions(self) -> None:
        """Нехватка данных не позволяет создать положительный факт."""
        self.second['outcomes']['insufficient'] = self.second['outcomes']['matched']
        with self.assertRaises(ContractError):
            self.reload()

    def test_scope(self) -> None:
        """Исключить чужую машину, неверный тип и неверную длительность."""
        production = self.reload()['LOSS.R02']
        source = fact('downtime_kwh', 3)
        other = replace(source, scope=replace(SCOPE, object_id='4'))
        result = evaluate_production(production, CHECK, [other], object_class='Turbine')
        self.assertEqual(result.decision.outcome, 'insufficient')
        with self.assertRaises(ContractError):
            evaluate_production(production, CHECK, [source], object_class='Farm')
        with self.assertRaises(ContractError):
            evaluate_production(production, CHECK, [replace(source, unit='kW')],
                                object_class='Turbine')
        with self.assertRaises(ContractError):
            short = Check('F02', Scope('3', Period(START, START + timedelta(minutes=1))))
            evaluate_production(production, short, [], object_class='Turbine')
