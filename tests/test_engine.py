"""Сквозные проверки маршрутов и объяснений на контролируемых порциях."""

import shutil
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import yaml

from backend.calculations import validate_operations
from backend.catalog import build_catalog
from backend.domain import (
    Analysis, Check, ContractError, Fact, Metric, Mode, Period, Quality, Request, Scope, Source,
)
from backend.engine import infer, plan_checks
from backend.explanation import explain
from backend.features import STEP, Event
from backend.postgres_facts import window_facts
from knowledge.loader import ROOT, load_bundle
from test_catalog import catalog, turbine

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
        """Явная F14 дополняет узкую проекцию без повторного чтения каналов."""
        scope = Scope('farm/kelmarsh', PERIOD)
        checks = (Check('F02', scope), Check('F14', scope))
        memory = infer(checks, self.catalog, self.read)
        requested = [metric for batch in self.reads for metric in batch]
        self.assertEqual(len(requested), len(set(requested)))
        self.assertEqual({metric.scope.object_id for metric in requested}, {'1', '2', 'Grid_Meter', 'PMU'})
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
        report = explain(Analysis(self.request, (SOURCE,), memory))
        self.assertTrue(any('подтверждённый Stop' in line and 'LOSS.R02' in line
                            and 'критерий' in line for line in report.explanations))
        self.assertFalse(any('Причина подтверждена' in item.text for item in report.findings))

    def test_interval_verification(self) -> None:
        """На одной машине остановка, конфликт и пропуск остаются разными исходами."""
        def readings(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            values = {
                'power_kw': (0, 25, None), 'rotor_rpm': (0, 10, 0),
                'potential_kw': (100, 100, 100), 'lost_kwh': (10, 10, 10),
                'downtime_kwh': (10, 10, 10), 'curtailment_kwh': (0, 0, 0),
                'performance_kwh': (0, 0, 0),
            }
            result = []
            for fact in self.read(metrics):
                index = (fact.scope.period.start - START) // STEP
                column = values.get(fact.key.split('.')[-1])
                value = column[index] if column else fact.value
                result.append(replace(fact, value=value,
                                      quality=Quality.VALID if value is not None else Quality.MISSING))
            return tuple(result)

        event = Event('1', START - STEP, PERIOD.end, 'Stop', None, None)
        memory = infer(plan_checks(self.request, self.catalog), self.catalog, readings,
                       events=lambda scope: ((event, SOURCE),))
        report = explain(Analysis(self.request, (SOURCE,), memory))
        outcome, = report.outcomes
        stops = [item for item in outcome.verifications if item.hypothesis == 'H_STOP']
        self.assertEqual({item.status for item in stops}, {'confirmed', 'conflict', 'insufficient'})
        self.assertEqual(sum(item.count for item in stops), 3)
        self.assertEqual(outcome.cause, 'conflict')
        self.assertEqual(outcome.status, 'conflict')
        self.assertIn('противоречия', outcome.verdict[0])
        self.assertTrue(any('1 из 3' in line for line in outcome.verdict))
        self.assertTrue(outcome.verdict[-1].startswith('Следующий шаг'))
        self.assertFalse(any('Причина подтверждена' in item.text for item in report.findings))
        for item in stops:
            self.assertIn(item.decision_id, {decision.id for decision in report.decisions})

    def test_loss_shares(self) -> None:
        """Группы складываются в недовыработку, пилотный вывод требует большинства."""
        memory = infer((Check('F02', self.request.scope),), self.catalog, self.read)
        values = {fact.key: fact.value for fact in memory.facts}
        parts = ('stop', 'limit', 'lagging', 'unexplained')
        self.assertAlmostEqual(sum(values[f'F02.{name}_kwh'] for name in parts),
                               values['F02.positive_kwh'])
        matched = {decision.rule.id for decision in memory.decisions
                   if decision.rule.id.startswith('LOSS.P') and decision.outcome == 'matched'}
        majority = {f'LOSS.P0{number}' for number, name in enumerate(parts, 1)
                    if values[f'F02.{name}_share'] > 0.5}
        self.assertEqual(matched, majority)
        self.assertFalse([item for item in memory.findings if 'Основная часть' in item.text
                          and 'Недостаточно' in item.text])

    def test_rotor_confirmation_is_limited_to_interval(self) -> None:
        """Подтверждённый останов ротора не доказывает причину недовыработки."""
        def readings(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            columns = {'power_kw': (90, 0, 90), 'rotor_rpm': (10, 0, 10),
                       'potential_kw': (100, 100, 100), 'lost_kwh': (0, 10, 0),
                       'downtime_kwh': (0, 10, 0), 'curtailment_kwh': (0, 0, 0),
                       'performance_kwh': (0, 0, 0)}
            return tuple(
                replace(fact,
                        value=columns[fact.key.partition('.')[2]][(fact.scope.period.start - START) // STEP],
                        quality=Quality.VALID)
                if fact.key.partition('.')[2] in columns else fact for fact in self.read(metrics)
            )

        journal = ((Event('1', START, START + 2 * STEP, 'Stop', None, None), SOURCE),)
        checks = plan_checks(self.request, self.catalog)
        memory = infer(checks, self.catalog, readings, events=lambda scope: journal)
        outcome, = explain(Analysis(self.request, (SOURCE,), memory)).outcomes
        self.assertTrue(any(item.unit == 'interval' and item.status == 'confirmed'
                            for item in outcome.verifications))
        self.assertEqual(outcome.cause, 'supported')
        self.assertIn('Причина недовыработки за весь период не установлена', outcome.verdict[0])

    def test_attribution_with_overlapping_components(self) -> None:
        """Противоречивая разбивка не соответствует строгому признаку Stop."""
        def readings(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            facts = self.read(metrics)
            return tuple(
                replace(fact, value=0)
                if fact.key == 'turbine_measurements.power_kw'
                and fact.scope.period.start == START + STEP else fact
                for fact in facts
            )

        def journal(scope: Scope) -> tuple[tuple[Event, Source], ...]:
            """Закрытый Stop с требуемым запасом по обеим сторонам метки."""
            return ((Event('1', START, PERIOD.end, 'Stop', 'long', 'Длинная остановка'),
                     SOURCE),)

        check = Check('F02', self.request.scope)
        def without_curtailment(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=0) if fact.key.endswith('.curtailment_kwh')
                         else fact for fact in readings(metrics))

        for data_reader, expected in ((readings, (0, 10)), (without_curtailment, (10, 0))):
            memory = infer((check,), self.catalog, data_reader, events=journal)
            values = {fact.key: fact.value for fact in memory.facts}
            self.assertEqual((values['F02.stop_kwh'], values['F02.limit_kwh']), expected)
            self.assertEqual(values['F02.positive_kwh'], 13)
            self.assertEqual(values['F02.lagging_kwh'], 3)
            self.assertNotEqual(memory.outcomes[0].cause, 'confirmed')

    def test_journal_only_quality(self) -> None:
        """Проверка одного журнала не требует каналов, которые для неё не запрашивали."""
        rows = ((Event('1', START, START + STEP, 'Stop', None, None), SOURCE),)
        check = Check('F04', self.request.scope)
        # Неизвестная полнота журнала — оговорка, а не нехватка данных для ответа.
        for name, journal, status in (('есть записи', rows, 'resolved'),
                                      ('пустой журнал', (), 'insufficient')):
            with self.subTest(name):
                memory = infer((check,), self.catalog, self.read, events=lambda scope: journal)
                texts = [finding.text for finding in memory.findings]
                self.assertFalse([text for text in texts if 'F14.expected' in text], texts)
                self.assertTrue(texts)
                self.assertEqual(memory.outcomes[0].status, status)

        # Соседний случай: каналы запрошены, но значений нет.
        def absent(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=None, quality=Quality.NOT_LOADED, sources=())
                         for fact in self.read(metrics))

        memory = infer((Check('F14', self.request.scope),), self.catalog, absent)
        self.assertEqual(memory.outcomes[0].status, 'insufficient')

        # Значения есть хотя бы по одному каналу: проверка даёт ответ.
        def single(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return (*self.read(metrics[:1]), *absent(metrics[1:]))

        memory = infer((Check('F14', self.request.scope),), self.catalog, single)
        self.assertNotEqual(memory.outcomes[0].status, 'insufficient')

    def test_cycle_and_missing_route(self) -> None:
        """Остановить повторную зависимость и продолжить независимую ветвь."""
        bundle = self.catalog.bundle
        goals = tuple(replace(goal, required=('F02',)) if goal.id == 'F14' else goal
                      for goal in bundle.goals)
        plans = tuple(replace(plan, owner='Absent') if plan.goal == 'F06' else plan
                      for plan in bundle.execution)
        cyclic = replace(self.catalog, bundle=replace(bundle, goals=goals, execution=plans))
        checks = tuple(Check(goal, self.request.scope) for goal in ('F02', 'F06'))
        memory = infer(checks, cyclic, self.read)
        requested = [metric for batch in self.reads for metric in batch]
        self.assertEqual(len(requested), len(set(requested)))
        self.assertTrue(any('Цикл' in item.text for item in memory.findings))
        self.assertTrue(any(cyclic.goal('F06').title in item.text and 'F06' not in item.text
                            for item in memory.findings))

    def test_outcomes(self) -> None:
        """Итог есть на каждый вопрос в порядке запроса, нехватка данных видна без текста."""
        farm = Scope('farm/kelmarsh', PERIOD)
        complete = Scope('1', Period(START, START + 2 * STEP))
        checks = (Check('F14', complete), Check('F02', farm))
        report = explain(Analysis(self.request, (SOURCE,),
                                  infer(checks, self.catalog, self.read)))
        self.assertEqual(tuple(outcome.check for outcome in report.outcomes), checks)
        self.assertEqual(report.outcomes[0].status, 'resolved')
        gap = infer((Check('F14', self.request.scope),), self.catalog, self.read)
        self.assertEqual(gap.outcomes[0].status, 'partial')

        def absent(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=None, quality=Quality.NOT_LOADED, sources=())
                         for fact in self.read(metrics))

        memory = infer((Check('F02', self.request.scope),), self.catalog, absent)
        self.assertEqual([outcome.status for outcome in memory.outcomes], ['insufficient'])

    def test_journal_answers(self) -> None:
        """Отличить пустой журнал от отсутствия Stop среди записей."""
        checks = tuple(Check(goal, self.request.scope) for goal in ('F04', 'F05', 'F08'))
        empty = infer(checks, self.catalog, self.read, events=lambda scope: ())
        self.assertEqual([item.status for item in empty.outcomes], ['insufficient'] * 3)
        rows = ((Event('1', START, PERIOD.end, 'Info', None, None), SOURCE),)
        memory = infer(checks, self.catalog, self.read, events=lambda scope: rows)
        self.assertEqual(memory.outcomes[0].status, 'resolved')
        values = {fact.key: fact.value for fact in memory.facts}
        self.assertEqual(values['F05.union_seconds'], 0)
        self.assertEqual(values['F08.repeated_types'], 0)
        self.assertFalse(any('Нет данных для F14' in item.text for item in memory.findings))

    def test_zero_deficit(self) -> None:
        """Пропуск мешает исключить отклонения за весь период."""
        def equal_power(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=60, quality=Quality.VALID)
                         if complete or fact.value is not None else fact
                         for fact in self.read(metrics))

        for complete in (True, False):
            check = Check('F07', self.request.scope)
            outcome = infer((check,), self.catalog, equal_power).outcomes[0]
            self.assertEqual(outcome.cause, 'no_deviation' if complete else 'unconfirmed')
            if not complete:
                self.assertEqual(outcome.status, 'partial')

    def test_temperature_report(self) -> None:
        """Отличать принятую серию от короткого нагрева и отсутствия аналогов."""
        fleet = build_catalog(load_bundle(), tuple(turbine(str(i)) for i in range(1, 5)))

        def samples(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            scope = metrics[0].scope
            keys = [metric.key for metric in metrics]
            rows = []
            for index in range(3):
                hot = scope.object_id == '1' and index < length
                values = [10 if hot and key.endswith('.oil_c') else 1 for key in keys]
                rows.append((scope.object_id, START + index * STEP, *values))
            return window_facts(scope, keys, rows, {key: {2022: SOURCE} for key in keys})

        request = replace(self.request, goals=('F09',))
        for assets, length, expected in ((fleet, 3, 1), (fleet, 2, 0), (self.catalog, 3, None)):
            memory = infer((Check('F09', request.scope),), assets, samples)
            report = explain(Analysis(request, (SOURCE,), memory))
            values = {fact.key: fact.value for fact in report.metrics}
            self.assertEqual(values['F09.episode_count'], expected)
            self.assertEqual(values['F09.total_minutes'], None if expected is None else 30 * expected)
            self.assertEqual(values.get('F09.episode_minutes'), 30 if expected else None)
            self.assertTrue(any(fact.context for fact in report.metrics if fact.key == 'F14.present'))

    def test_alignment(self) -> None:
        """Запас в одну метку обязателен, пересечения не удваивают счётчик."""
        def stopped(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            values = {'power_kw': 0, 'potential_kw': 60, 'lost_kwh': 10,
                      'downtime_kwh': 10, 'performance_kwh': 0, 'curtailment_kwh': 0}
            return tuple(replace(fact, value=values.get(fact.key.split('.')[-1], 60),
                                 quality=Quality.VALID) for fact in self.read(metrics))

        for start, expected in [(START - STEP, 3), (START, 2), (PERIOD.end, 0)]:
            event = Event('1', start, PERIOD.end, 'Stop', None, None)
            rows = ((event, SOURCE), (event, SOURCE), (event._replace(end=None), SOURCE))
            checks = tuple(Check(goal, self.request.scope) for goal in ('F02', 'F07'))
            memory = infer(checks, self.catalog, stopped, events=lambda scope: rows)
            values = {fact.key: fact.value for fact in memory.facts}
            for outcome in memory.outcomes:
                self.assertEqual(values[outcome.check.goal + '.stop_intervals'], expected)
                self.assertEqual(outcome.cause, 'supported' if expected else 'unconfirmed')
            explain(Analysis(self.request, (SOURCE,), memory))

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

    def test_all_goals(self) -> None:
        """Каждая цель принимает допустимый объект и возвращает связный отчёт."""
        for goal in self.catalog.bundle.goals:
            with self.subTest(goal=goal.id):
                owner = 'farm/kelmarsh' if 'Farm' in goal.classes else '1'
                scope = Scope(owner, PERIOD)
                request = replace(self.request, goals=(goal.id,), scope=scope)
                checks = plan_checks(request, self.catalog)
                memory = infer(checks, self.catalog, self.read)
                self.assertIn(checks[0], memory.completed)
                report = explain(Analysis(request, (SOURCE,), memory))
                self.assertTrue(report.metrics or report.findings)
                outcome, = report.outcomes
                self.assertTrue(outcome.verdict)
                self.assertTrue(outcome.verifications)
                decisions = {item.id for item in report.decisions}
                for item in outcome.verifications:
                    self.assertIn(item.decision_id, decisions)
                    self.assertTrue(item.reason and item.next_step)

    def test_reuse_operation(self) -> None:
        """Загрузить новый вопрос из YAML и воспроизвести ответ после удаления файлов."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'knowledge'
            shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns('__pycache__'))
            mappings = Path('database/mappings')
            shutil.copytree(ROOT.parent / mappings, root.parent / mappings)
            goals = root / 'goals'
            catalog_file = goals / 'catalog.yaml'
            questions = yaml.safe_load(catalog_file.read_text())
            original = next(item for item in questions if item['id'] == 'F01')
            questions.append(dict(original, id='F99', title='Проверка новой цели'))
            catalog_file.write_text(yaml.safe_dump(questions, allow_unicode=True))

            rules_file = root / 'rules/scenarios.yaml'
            scenarios = yaml.safe_load(rules_file.read_text())
            rules = scenarios['rules']
            original_rule = next(item for item in rules if item['id'] == 'ENERGY.01')
            inputs = {name: key.replace('F01.', 'F99.')
                      for name, key in original_rule['inputs'].items()}
            rules.append(dict(original_rule, goal='F99', id='ENERGY.99', inputs=inputs))
            rules_file.write_text(yaml.safe_dump(scenarios, allow_unicode=True))

            with (goals / 'execution.yaml').open('a') as plans:
                plans.write('F99: {operation: monthly_energy, owner: Turbine, '
                            'calculations: [turbine_monthly_facts, F01.features.v1], '
                            'inputs: [turbine_measurements.export_kwh]}\n')
            with (goals / 'criteria.yaml').open('a') as criteria:
                criteria.write('F99: {required: [F99.observed_mwh]}\n')
            with (goals / 'presentation.yaml').open('a') as templates:
                templates.write('F99: {observed_mwh: "Новый вопрос {goal} — {value}"}\n')

            bundle = load_bundle(root)
            validate_operations(bundle)
            extended = build_catalog(bundle, (turbine('1'),))
            request = replace(self.request, goals=('F99',))

            def incomplete_export(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
                """Пропуск последнего окна должен активировать правило новой цели."""
                return self.read(metrics)[:-1]

            memory = infer(plan_checks(request, extended), extended, incomplete_export)

        report = explain(Analysis(request, (SOURCE,), memory))
        self.assertIn('Новый вопрос F99 — 0.002 MWh', report.summary)
        self.assertIn('Новый вопрос F99 — 0.002 MWh', report.outcomes[0].answer)
        self.assertIn('ENERGY.99', {decision.rule.id for decision in report.decisions})
        self.assertIn('F99.observed_mwh', {fact.key for fact in report.metrics})
        self.assertFalse(any(fact.key.startswith('F01.') for fact in report.metrics))

    def test_invalid_operation_contracts(self) -> None:
        """Ошибки регистрации, ключей и физических параметров выявляются до запроса."""
        bundle = self.catalog.bundle
        plan = next(item for item in bundle.execution if item.goal == 'F09')
        parameters = dict(plan.parameters, minimum_peers=2.5)
        for invalid in (
            replace(plan, operation='typo'),
            replace(plan, templates=(('unknown', '{value}'),)),
            replace(plan, required_facts=('F01.observed_mwh',)),
            replace(plan, parameters=tuple(parameters.items())),
            replace(plan, selection_rule=None),
        ):
            with self.subTest(plan=invalid), self.assertRaises(ContractError):
                validate_operations(replace(bundle, execution=(invalid,)))

    def test_group_recovery(self) -> None:
        """Одинаковое начало у двух турбин даёт один эпизод с разными окончаниями."""
        def journal(scope: Scope) -> tuple[tuple[Event, Source], ...]:
            if scope.object_id not in ('1', '2'):
                return ()
            end = START + int(scope.object_id) * STEP
            return ((Event(scope.object_id, START, end, 'Communication', None, None), SOURCE),)

        memory = infer((Check('F06', self.request.scope),), self.catalog, self.read,
                       events=journal)
        metrics = {fact.key: fact.value for fact in memory.facts}
        self.assertEqual(metrics['F06.devices'], 2)
        self.assertEqual(metrics['F06.spread'], 600)
        self.assertEqual(metrics['F06.group_count'], 1)

    def test_configurable_limit(self) -> None:
        """Удаление ограничения из поставки меняет объяснение, сохраняя измерения."""
        bundle = self.catalog.bundle
        check = Check('F07', self.request.scope)
        plans = tuple(replace(plan, limitations=()) if plan.goal == check.goal else plan
                      for plan in bundle.execution)
        updated = replace(self.catalog, bundle=replace(bundle, execution=plans))
        original = infer((check,), self.catalog, self.read)
        changed = infer((check,), updated, self.read)
        self.assertEqual(original.facts, changed.facts)
        self.assertTrue(any('достаточность ветра' in item.text for item in original.findings))
        self.assertFalse(any('достаточность ветра' in item.text for item in changed.findings))

    def test_stop_on_explicit_confirmation(self) -> None:
        """Только искусственный критерий теста разрешает остановку после истинного факта."""
        bundle = self.catalog.bundle
        plans = tuple(
            replace(plan, confirmations=(('H_STOP', 'F02.downtime_recorded'),))
            if plan.goal == 'F02' else plan for plan in bundle.execution
        )
        modified = replace(self.catalog, bundle=replace(bundle, execution=plans))
        checks = plan_checks(self.request, modified)

        def complete(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            return tuple(replace(fact, value=0.0, quality=Quality.VALID)
                         if fact.value is None else fact for fact in self.read(metrics))

        memory = infer(checks, modified, complete)
        self.assertTrue(any('Пропущены' in decision.reason for decision in memory.decisions))
        self.assertNotIn('F05', {check.goal for check in memory.completed})
        report = explain(Analysis(self.request, (SOURCE,), memory))
        self.assertTrue(any('Причина подтверждена' in line and 'F02.downtime_recorded' in line
                            and 'LOSS.R02' in line for line in report.explanations))
        regular = infer(checks, self.catalog, complete)
        self.assertIn('F05', {check.goal for check in regular.completed})
        self.assertTrue(any('Причина не доказана' in item.text for item in regular.findings))

    def test_saved_facts_have_producers(self) -> None:
        """Повторный вывод одного правила может попасть в первый пример другого."""
        def above_model(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            """Сохранить превышение и в окне с первым зарегистрированным простоем."""
            return tuple(
                replace(fact, value=160.0) if fact.key == 'turbine_measurements.power_kw'
                and fact.value is not None else fact for fact in self.read(metrics)
            )

        memory = infer(plan_checks(self.request, self.catalog), self.catalog, above_model)
        analysis = Analysis(self.request, (SOURCE,), memory)
        report = explain(analysis)
        producer_ids = {fact.derived_by for fact in report.metrics if fact.derived_by}
        self.assertTrue(producer_ids)
        self.assertLessEqual(producer_ids, {decision.id for decision in report.decisions})

        missing_id = next(iter(producer_ids))
        decisions = tuple(item for item in memory.decisions if item.id != missing_id)
        with self.assertRaisesRegex(ContractError, 'создавшего факт'):
            explain(replace(analysis, memory=replace(memory, decisions=decisions)))
