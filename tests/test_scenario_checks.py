"""Сквозные проверки версий на дополнительных каналах и границах периода."""

import unittest
from dataclasses import replace

from backend.answer_data import prepare_verdict
from backend.answers import compose_verdict
from backend.domain import Check, Fact, Metric, Quality, Scope, Source
from backend.engine import infer
from backend.scenario_checks import sustained_output, wind_pair
from backend.features import STEP, Event
from test_answers import PERIOD, START, TURBINE, event, read, render_answer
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
                         {'H_OUTPUT_WIND': 'supported', 'H_OUTPUT_IDLE': 'against',
                          'H_SUSTAINED': 'insufficient'})

    def test_priorities_attribute_leader_on_common_windows(self) -> None:
        """Stop вне общей выборки остаётся в F02, но не становится объяснением F03."""
        park = Scope('farm/kelmarsh', PERIOD)

        def measurements(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            facts = []
            for fact in read(metrics):
                index = (fact.scope.period.start - START) // STEP
                leader = fact.scope.object_id == '1'
                stopped = leader and index == 4
                absent = not complete and fact.scope.object_id == '2' and index == 4
                total = 100 if stopped else 10 if leader and index == 1 else 0
                values = {
                    'lost_kwh': None if absent else total,
                    'power_kw': 0 if stopped else 60,
                    'potential_kw': 120,
                    'setpoint_kw': 130,
                    'downtime_kwh': total if stopped else 0,
                    'curtailment_kwh': 0,
                    'performance_kwh': 0 if stopped else total,
                }
                column = fact.key.split('.')[-1]
                value = values.get(column, fact.value)
                quality = Quality.MISSING if value is None else fact.quality
                facts.append(replace(fact, value=value, quality=quality))
            return tuple(facts)

        def journal(scope: Scope) -> tuple[tuple[Event, Source], ...]:
            return (event(3, 5),) if scope.object_id == '1' else ()

        for complete, status, stop_kwh in ((False, 'against', 0), (True, 'supported', 100)):
            with self.subTest(complete=complete):
                memory = infer((Check('F03', park),), catalog(), measurements, events=journal)
                outcome, = memory.outcomes
                leader = next(item for item in outcome.verifications
                              if item.hypothesis == 'H_LEADER_STOP')
                self.assertEqual(leader.status, status)
                groups = {fact.context: fact.value for fact in memory.facts
                          if fact.key == 'F03.leader_group_kwh'}
                self.assertEqual(groups, {'stop': stop_kwh, 'lagging': 10,
                                          'limit': 0, 'unexplained': 0})
                own_stop, = [fact.value for fact in memory.facts
                             if fact.key == 'F02.stop_kwh' and fact.scope == TURBINE]
                self.assertEqual(own_stop, 100)
                self.assertNotIn('F06', {check.goal for check in memory.completed})

    def test_priorities_do_not_choose_a_leader_in_a_tie(self) -> None:
        """При равных потерях обе машины занимают первое место."""
        park = Scope('farm/kelmarsh', PERIOD)
        memory = infer((Check('F03', park),), catalog(), read)
        outcome, = memory.outcomes
        ranks = {fact.context: fact.value for fact in memory.facts
                 if fact.key == 'F03.common_rank'}
        self.assertEqual(ranks, {'1': 1, '2': 1})
        self.assertIn('одинаковая наибольшая недовыработка', render_answer(outcome, memory)[0])
        self.assertFalse(any(fact.key == 'F03.leader_group_kwh' for fact in memory.facts))

    def test_low_setpoint_is_a_reason_to_check(self) -> None:
        """Далеко ниже уставки срабатывает правило сверки, а версия не получает поддержки."""
        def measurements(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            values = {'power_kw': 50, 'potential_kw': 600, 'setpoint_kw': 400,
                      'downtime_kwh': 0, 'curtailment_kwh': 0}
            return tuple(replace(fact, value=values.get(fact.key.split('.')[-1], fact.value))
                         for fact in read(metrics))

        memory = infer((Check('F07', TURBINE),), catalog(), measurements)
        outcome, = memory.outcomes
        limit, = [item for item in outcome.verifications if item.hypothesis == 'H_LIMIT']
        self.assertEqual(limit.status, 'against')
        matches = {decision.id for decision in memory.decisions
                   if decision.rule.id == 'POWER.01' and decision.outcome == 'matched'}
        self.assertTrue(any('проверьте журнал ограничений' in finding.text
                            for finding in memory.findings if matches.intersection(finding.decision_ids)))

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
        statuses = {item.hypothesis: item.status for item in review.verifications}
        for name in ('H_CHANNEL', 'H_ARCHIVE', 'H_COMMON_GAP'):
            self.assertEqual(statuses[name], 'supported')
        self.assertNotIn('supported', [status for name, status in statuses.items()
                                       if name.startswith('H_WIND_')])

    def test_sustained_output(self) -> None:
        """Разовый спад и пропуск не доказывают устойчивое снижение."""
        wind = [5.0] * 12
        power = [100.0] * 6 + [90.0] * 6
        self.assertEqual(sustained_output(power, wind).value, (0.1,) * 3)
        self.assertEqual(sustained_output(power[:6] + [80.0] * 6, wind).value, (0.2,) * 3)
        self.assertIsNone(sustained_output(power, [6.0] + wind[1:]).value)
        self.assertIsNone(sustained_output([None] + power[1:], wind).value)

    def test_wind_pair(self) -> None:
        """При простое или разрыве заново отсчитывать неизменные показания."""
        second = [5., 6., 7., 8., 9., 10., 6.]
        rows = list(wind_pair([5.] * 7, second, [10.] * 7))
        self.assertEqual([row.value for row in rows], [5., 4., 6])
        for gap in (None, 0):
            rows = list(wind_pair([5.] * 7, second, [10.] * 3 + [gap] + [10.] * 3))
            self.assertEqual(rows[-1].value, 2)
        self.assertFalse(list(wind_pair([None], [3.], [20.])))

    def test_recovery(self) -> None:
        """При одинаковом ветре сравнить мощность до и после завершённой остановки."""
        def measurements(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=0.75) if fact.key.endswith('.power_kw')
                         and fact.scope.period.start >= START + 4 * STEP else fact
                         for fact in read(metrics))

        for end, expected in ((3, 'supported'), (None, 'unchecked'), (6, 'insufficient')):
            outcome, = infer((Check('F05', TURBINE),), catalog(), measurements,
                             events=lambda scope: (event(2, end),)).outcomes
            recovery = next(row for row in outcome.verifications if row.hypothesis == 'H_RECOVERY')
            self.assertEqual(recovery.status, expected)

    def test_precursor(self) -> None:
        """Сравнить повторяющееся сообщение с переходами без остановки."""
        rows = (event(0, 1, 'Warning'), event(1, 2), event(2, 3, 'Warning'), event(3, 4),
                event(4, 5, 'Informational'), event(5, 6, 'Warning'))
        outcome, = infer((Check('F04', TURBINE),), catalog(), read,
                         events=lambda scope: rows).outcomes
        self.assertEqual(next(row.status for row in outcome.verifications
                              if row.hypothesis == 'H_PRECURSOR'), 'supported')
