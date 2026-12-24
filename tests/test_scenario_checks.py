"""Сквозные проверки версий на дополнительных каналах и границах периода."""

import unittest
from dataclasses import replace

from backend.answer_data import prepare_verdict
from backend.answers import compose_verdict
from backend.domain import Check, Fact, Metric, Quality, Scope, Source
from backend.engine import infer
from backend.features import STEP, Event
from test_answers import PERIOD, START, TURBINE, event, read
from test_catalog import catalog


class ScenarioTests(unittest.TestCase):
    """Проверить смысл измерений и область применения каждого вывода."""

    def test_halves(self) -> None:
        """Снижение отдачи и ветра определяется на тех же парах меток."""
        def declining(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=2 if fact.scope.period.start < START + 3 * STEP else 1)
                         for fact in read(metrics))

        outcome, = infer((Check('F01', TURBINE),), catalog(), declining).outcomes
        self.assertEqual({row.hypothesis: row.status for row in outcome.verifications},
                         {'H_OUTPUT_WIND': 'supported', 'H_OUTPUT_IDLE': 'against'})

    def test_stops(self) -> None:
        """Различить краткую запись, открытую запись и конфликт с генерацией."""
        for end, expected in ((None, 'unchecked'), (1, 'insufficient'), (2, 'conflict')):
            def journal(scope: Scope) -> tuple[tuple[Event, Source], ...]:
                return (event(0, end, message='Icing (stop)'),)

            memory = infer((Check('F05', TURBINE),), catalog(), read, events=journal)
            outcome, = memory.outcomes
            statuses = {row.hypothesis: row.status for row in outcome.verifications}
            self.assertEqual(statuses['H_STOP_POWER'], expected)
            self.assertEqual(statuses['H_ICING'], 'supported' if end else 'unchecked')
            if expected == 'conflict':
                self.assertIn('противоречия',
                              compose_verdict(prepare_verdict(outcome), dict(memory.templates))[0])

    def test_sequence(self) -> None:
        """Повтор пары перед остановкой требует строгого порядка событий."""
        rows = (event(0, 1, 'Warning'), event(1, 2), event(2, 3, 'Warning'), event(3, 4))
        for events, status in ((rows, 'supported'), ((*rows, event(2, 3)), 'against')):
            outcome, = infer((Check('F04', TURBINE),), catalog(), read,
                             events=lambda scope: events).outcomes
            pair = next(row for row in outcome.verifications if row.hypothesis == 'H_SEQUENCE')
            self.assertEqual(pair.status, status)

    def test_meter_shift(self) -> None:
        """Подстановка соседней метки не меняет исходный баланс."""
        def shifted(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            facts = []
            for fact in read(metrics):
                index = (fact.scope.period.start - START) // STEP
                value = 2 * (index + 1) if fact.scope.object_id == 'Grid_Meter' else index
                facts.append(replace(fact, value=value))
            return tuple(facts)

        check = Check('F13', Scope('farm/kelmarsh', PERIOD))
        memory = infer((check,), catalog(), shifted)
        statuses = {row.hypothesis: row.status for row in memory.outcomes[0].verifications}
        self.assertEqual(statuses, {'H_EXPORT_GAPS': 'against', 'H_SHIFT': 'supported'})
        difference, = [fact.value for fact in memory.facts if fact.key == 'F13.difference_kwh']
        self.assertEqual(difference, -12)

    def test_quality(self) -> None:
        """Пропуск одного датчика отличим от общего пропуска и от незагруженного канала."""
        def gaps(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            facts = []
            for fact in read(metrics):
                if fact.key == metrics[0].key:
                    fact = replace(fact, value=None, quality=Quality.NOT_LOADED)
                elif fact.scope.period.start == START or fact.key == metrics[1].key:
                    fact = replace(fact, value=None, quality=Quality.MISSING)
                facts.append(fact)
            return tuple(facts)

        review, = infer((Check('F14', TURBINE),), catalog(), gaps).outcomes
        self.assertEqual(len(review.verifications), 3)
        self.assertTrue(all(item.status == 'supported' for item in review.verifications))
