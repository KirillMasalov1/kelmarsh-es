"""Сквозные проверки целей F02 и F14 на контролируемых порциях."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime

from backend.domain import (
    Analysis, Check, ContractError, Fact, Metric, Mode, Period, Quality, Request, Scope, Source,
)
from backend.engine import infer, plan_checks
from backend.explanation import explain
from backend.features import STEP, Event
from backend.postgres_facts import window_facts
from test_catalog import catalog

START = datetime(2022, 1, 1, tzinfo=UTC)
PERIOD = Period(START, START + 3 * STEP)
SOURCE = Source('archive', '1', 'test')


class EngineTests(unittest.TestCase):
    """Проверить применимость, расчёты, уточнения и ссылки отчёта."""

    def setUp(self) -> None:
        self.catalog = catalog()
        self.request = Request('run', Scope('1', PERIOD), Mode.TARGETED, ('F02',))
        self.reads: list[tuple[Metric, ...]] = []

    def read(self, metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
        """Передать превышение, пересечение компонент и пропуск мощности."""
        self.reads.append(metrics)
        scope = metrics[0].scope
        keys = [metric.key for metric in metrics]
        columns = {
            'power_kw': (160, 20, None), 'potential_kw': (100, 80, 30),
            'lost_kwh': (-10, 10, 3), 'downtime_kwh': (0, 10, 0),
            'curtailment_kwh': (0, 10, 0), 'performance_kwh': (-10, 0, 3),
        }
        rows = []
        for index in range(3):
            time = START + index * STEP
            if scope.period.start <= time < scope.period.end:
                values = [columns.get(key.split('.')[1], (1, 1, 1))[index] for key in keys]
                rows.append((scope.object_id, time, *values))
        return window_facts(scope, keys, rows, {key: {2022: SOURCE} for key in keys})

    def test_portions(self) -> None:
        """Суммы, основания и решения одинаковы при разбиении периода."""
        checks = plan_checks(self.request, self.catalog)
        expected = None
        for size in (3, 1, 2):
            memory = infer(checks, self.catalog, self.read, chunk_steps=size)
            report = explain(Analysis(self.request, (SOURCE,), memory))
            actual = report.metrics, report.explanations
            if expected is None:
                expected = actual
            self.assertEqual(actual, expected)
            values = {fact.key: fact.value for fact in report.metrics}
            self.assertEqual(values['F02.positive_kwh'], 13)
            self.assertEqual(values['F02.negative_kwh'], -10)
            self.assertEqual(values['F02.balance_kwh'], 3)
            rules = {decision.rule.id for decision in report.decisions}
            self.assertTrue({'LOSS.R05', 'LOSS.R06', 'Q02'} <= rules)
            self.assertEqual(len(report.findings), len(report.explanations))
            self.assertTrue(any('missing' in text for text in report.explanations))

    def test_farm(self) -> None:
        """Один пакет на турбину даже при явном запросе обязательной F14."""
        scope = Scope('farm/kelmarsh', PERIOD)
        checks = (Check('F02', scope), Check('F14', scope))
        memory = infer(checks, self.catalog, self.read)
        self.assertEqual(len(self.reads), 2)
        total, = [fact for fact in memory.facts
                  if fact.scope == scope and fact.key == 'F02.balance_kwh']
        self.assertEqual(total.value, 6)
        self.assertEqual(total.coverage.usable, 6)

    def test_node(self) -> None:
        """У редуктора только его собственный канал на машине-владельце."""
        check = Check('F14', Scope('1/drivetrain/gearbox', PERIOD))
        memory = infer((check,), self.catalog, self.read)
        self.assertEqual(self.reads, [(Metric('turbine_measurements.gearbox_rpm',
                                              self.request.scope, 600),)])
        self.assertEqual(memory.decisions[0].follow_up, (Check('F14', self.request.scope),))
        request = replace(self.request, scope=check.scope, goals=('F14',))
        report = explain(Analysis(request, (SOURCE,), memory))
        self.assertIn('каналов 1, пригодных значений 3/3', report.summary)

    def test_stop(self) -> None:
        """Пересекающиеся Stop объединяются, открытая запись не продлевается."""
        rows = tuple((Event('1', start, end, 'Stop', None, None), SOURCE)
                     for start, end in [(START, START + 2 * STEP), (START + STEP, PERIOD.end),
                                        (START, None)])
        memory = infer((Check('F02', self.request.scope),), self.catalog, self.read,
                       events=lambda scope: rows)
        values = {fact.key: fact.value for fact in memory.facts}
        self.assertEqual(values['F05.union_seconds'], 1800)
        self.assertEqual(values['F04.unknown_ends'], 1)

    def test_cycle_and_missing_route(self) -> None:
        """Остановить повторную зависимость и продолжить независимую ветвь."""
        bundle = self.catalog.bundle
        goals = tuple(replace(goal, required=('F02',)) if goal.id == 'F14' else goal
                      for goal in bundle.goals)
        cyclic = replace(self.catalog, bundle=replace(bundle, goals=goals))
        checks = tuple(Check(goal, self.request.scope) for goal in ('F02', 'F06'))
        memory = infer(checks, cyclic, self.read)
        self.assertEqual(len(self.reads), 1)
        self.assertTrue(any('Цикл' in item.text for item in memory.findings))
        self.assertTrue(any('F06' in item.text for item in memory.findings))

    def test_limit(self) -> None:
        """Повтор не исчерпывает лимит, новая проверка сверх лимита отклоняется."""
        quality = Check('F14', self.request.scope)
        infer((quality, quality), self.catalog, self.read, max_checks=1)
        self.assertEqual(len(self.reads), 1)
        with self.assertRaises(ContractError):
            infer((Check('F02', self.request.scope),), self.catalog, self.read, max_checks=1)

    def test_conflicting_inputs(self) -> None:
        """Сохранить обе мощности при конфликте и не потерять независимый Total."""
        def conflicting(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            batch = self.read(metrics)
            extra = replace(batch[0], id='second-source', value=0.0)
            return (*batch, extra)

        memory = infer((Check('F02', self.request.scope),), self.catalog, conflicting)
        decision = next(item for item in memory.decisions if item.outcome == 'conflict')
        self.assertIn('second-source', decision.evidence)
        self.assertTrue(set(decision.evidence) <= {fact.id for fact in memory.facts})
        self.assertIn(('F02.balance_kwh', 3), [(fact.key, fact.value) for fact in memory.facts])

    def test_unloaded(self) -> None:
        """Отсутствие исходника не даёт нулевой баланс."""
        def absent(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            keys = [metric.key for metric in metrics]
            return window_facts(metrics[0].scope, keys, [], {key: {} for key in keys})

        memory = infer((Check('F02', self.request.scope),), self.catalog, absent)
        total, = [fact for fact in memory.facts if fact.key == 'F02.balance_kwh']
        self.assertEqual((total.value, total.quality), (None, Quality.NOT_LOADED))
        self.assertTrue(any('not_loaded' in item.text for item in memory.findings))
        with self.assertRaises(ContractError):
            plan_checks(replace(self.request, goals=('F99',)), self.catalog)
