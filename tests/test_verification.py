"""Проверки версий по меткам, границам и независимым группам измерений."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime

from backend.answer_data import prepare_answer, prepare_verdict
from backend.answers import compose_answer, compose_verdict
from backend.catalog import build_catalog
from backend.domain import Check, Fact, Metric, Period, Scope, Source
from backend.engine import infer
from backend.features import STEP
from backend.postgres_facts import window_facts
from backend.verification import OperatingPoint, match_hypothesis_criterion, limit_signs, stop_signs
from test_catalog import bundle, turbine

START = datetime(2022, 1, 1, tzinfo=UTC)
SOURCE = Source('test', '1', 'readings')


class VerificationTests(unittest.TestCase):
    """Проверить смысл отрицательных результатов независимо от наличия пилотного признака."""

    def test_limit(self) -> None:
        version = next(item for item in bundle().hypotheses if item.id == 'H_LIMIT')
        point = OperatingPoint(100, 120, 100, 12, 1, 0, 'outside', False)
        for actual, status in [(94, 'against'), (95, 'supported'), (105, 'supported'),
                               (106, 'conflict'), (None, 'insufficient')]:
            self.assertEqual(
                match_hypothesis_criterion(version, limit_signs(replace(point, power=actual), 0.05))[0], status)
        self.assertEqual(
            match_hypothesis_criterion(version, limit_signs(replace(point, stop='closed'), 0.05))[0], 'unchecked')
        self.assertEqual(
            match_hypothesis_criterion(version, limit_signs(replace(point, setpoint=None), 0.05))[0], 'insufficient')
        self.assertEqual(
            match_hypothesis_criterion(version, limit_signs(replace(point, setpoint=120), 0.05))[0], 'conflict')
        self.assertEqual(
            match_hypothesis_criterion(version, limit_signs(replace(point, setpoint=120, curtailed=0), 0.05))[0], 'refuted')
        self.assertEqual(
            match_hypothesis_criterion(version, limit_signs(replace(point, curtailed=None), 0.05))[0], 'insufficient')

    def test_stop(self) -> None:
        version = next(item for item in bundle().hypotheses if item.id == 'H_STOP')
        point = OperatingPoint(0, 100, 100, 0, 0, 10, 'aligned', False)
        self.assertEqual(match_hypothesis_criterion(version, stop_signs(point))[0], 'confirmed')
        self.assertEqual(match_hypothesis_criterion(version, stop_signs(replace(point, rotor=None)))[0], 'supported')
        self.assertEqual(
            match_hypothesis_criterion(version, stop_signs(replace(point, stop='edge')))[0], 'insufficient')
        self.assertEqual(match_hypothesis_criterion(version, stop_signs(replace(point, power=10)))[0], 'conflict')

    def test_pressure(self) -> None:
        """Порог снижения строгий, пропуск при нагреве не равен стабильности."""
        catalog = build_catalog(bundle(), tuple(turbine(str(i)) for i in range(1, 5)))
        check = Check('F10', Scope('1', Period(START, START + 9 * STEP)))

        def read(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            scope = metrics[0].scope
            keys = [metric.key for metric in metrics]
            rows = []
            for index in range(9):
                hot = index >= 6 and scope.object_id == '1'
                values = {'oil_c': 70 if hot else 60, 'oil_pressure_bar': after if hot else 100}
                rows.append((scope.object_id, START + index * STEP,
                             *(values.get(key.split('.')[-1], 1) for key in keys)))
            return window_facts(scope, keys, rows, {key: {2022: SOURCE} for key in keys})

        for after, expected in ((84, 'supported'), (85, 'against'), (None, 'insufficient')):
            memory = infer((check,), catalog, read)
            root = Check('F09', check.scope)
            combined = infer((root, check), catalog, read)
            self.assertEqual([outcome.check for outcome in combined.outcomes], [root, check])
            self.assertEqual(sum(item.rule.id == 'OIL.01' for item in combined.decisions), 1)
            linked = [item for item in combined.outcomes[0].verifications
                      if item.hypothesis == 'H_PRESSURE']
            self.assertEqual(tuple(linked), combined.outcomes[1].verifications)
            refinement, = [item for item in combined.outcomes[0].verifications
                           if item.hypothesis == 'H_LUBRICATION_PRESSURE']
            self.assertEqual(refinement.status, expected)
            self.assertNotIn('OIL.01', refinement.reason)
            if after is not None:
                self.assertIn('15.0%', refinement.measurements)
            self.assertEqual(refinement.example, linked[0].example)
            decisions = {item.id: item for item in combined.decisions}
            self.assertEqual(decisions[refinement.decision_id].evidence,
                             decisions[linked[0].decision_id].evidence)
            self.assertEqual(decisions[refinement.decision_id].follow_up, (check,))

            review, = memory.outcomes[0].verifications
            self.assertEqual(review.status, expected)
            self.assertEqual(review.example.period.start, START + 6 * STEP)
            self.assertEqual(review.unit, 'episode')
            rows = prepare_verdict(memory.outcomes[0], association_summary=True)
            lead = compose_verdict(rows, dict(memory.templates))[0]
            self.assertIn({'supported': 'свидетельства', 'against': 'не получила',
                           'insufficient': 'недостаточно'}[expected], lead)

    def test_sector(self) -> None:
        """При равной мощности решающее условие правила не читает размер выборки."""
        catalog = build_catalog(bundle(), (
            turbine('1', latitude=52, longitude=0), turbine('2', latitude=53, longitude=0),
        ))

        def read(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            scope = metrics[0].scope
            keys = [metric.key for metric in metrics]
            rows = []
            for index in range(size * 2):
                values = {'wind_direction_deg': 0 if index < size else 90,
                          'power_kw': 100, 'wind_sensor_2_ms': 6}
                rows.append((scope.object_id, START + index * STEP,
                             *(values.get(key.split('.')[-1], 1) for key in keys)))
            return window_facts(scope, keys, rows, {key: {2022: SOURCE} for key in keys})

        for size, status in ((29, 'insufficient'), (30, 'against')):
            check = Check('F12', Scope('1', Period(START, START + size * 2 * STEP)))
            memory = infer((check,), catalog, read)
            parent, = infer((Check('F11', check.scope),), catalog, read).outcomes
            self.assertEqual({item.hypothesis for item in parent.verifications},
                             {'H_BIN', 'H_SECTOR'})
            sector = next(row for row in parent.verifications if row.hypothesis == 'H_SECTOR')
            self.assertEqual(sector.status, status)
            outcome, = memory.outcomes
            review, = outcome.verifications
            self.assertEqual(review.status, status)
            answer = compose_answer(outcome, prepare_answer(outcome, memory, 'sectors'),
                                    dict(memory.templates))
            self.assertEqual('Недостаточно' in answer[0], size < 30)

    def test_wind(self) -> None:
        """Смена датчика меняет набор аналогов, пропуск не создаёт поддержки."""
        catalog = build_catalog(bundle(), tuple(turbine(str(i)) for i in range(1, 4)))

        def read(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            scope = metrics[0].scope
            keys = [metric.key for metric in metrics]
            device = scope.object_id
            rows = []
            for index in range(2):
                values = {'power_kw': {'1': 90, '2': 80, '3': 100}[device],
                          'wind_sensor_1_ms': None if index and device == '1' else 6 if device == '3' else 5,
                          'wind_sensor_2_ms': 6 if device == '2' else 5, 'potential_kw': 120,
                          'setpoint_kw': 200, 'lost_kwh': 5, 'downtime_kwh': 0, 'curtailment_kwh': 0}
                rows.append((device, START + index * STEP,
                             *(values.get(key.split('.')[-1], 1) for key in keys)))
            return window_facts(scope, keys, rows, {key: {2022: SOURCE} for key in keys})

        check = Check('F02', Scope('1', Period(START, START + 2 * STEP)))
        outcome, = infer((check,), catalog, read).outcomes
        for hypothesis in ('H_STOP', 'H_LIMIT', 'H_PERFORMANCE', 'H_WIND'):
            self.assertEqual(sum(row.count for row in outcome.verifications
                                 if row.hypothesis == hypothesis), 2)
        wind = [row for row in outcome.verifications if row.hypothesis == 'H_WIND']
        self.assertEqual([row.status for row in wind], ['supported', 'insufficient'])
        self.assertIn('на 10 кВт ниже', wind[0].measurements)
        self.assertIn("Датчик 1", wind[0].measurements)
        self.assertNotIn("допуск", wind[0].measurements)
        self.assertIn("нет показания", wind[1].measurements)
        stop = next(row for row in outcome.verifications if row.hypothesis == "H_STOP")
        self.assertNotIn("уставка", stop.measurements)
        self.assertIn("об/мин", stop.measurements)

        # Границы отдельного сценария F11 не меняют общую ветровую проверку F02.
        knowledge = bundle()
        execution = tuple(replace(plan, parameters=(('min_speed', 7), ('max_speed', 15)))
                          if plan.goal == 'F11' else plan for plan in knowledge.execution)
        changed = replace(knowledge, execution=execution)
        revised = build_catalog(changed, tuple(turbine(str(i)) for i in range(1, 4)))
        revised_outcome, = infer((check,), revised, read).outcomes
        self.assertEqual([row.status for row in revised_outcome.verifications
                          if row.hypothesis == 'H_WIND'], ['supported', 'insufficient'])
