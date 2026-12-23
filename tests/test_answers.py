"""Ответы словами: числа совпадают с фактами, пропуск не выдаётся за ноль."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from backend.answers import compose_answer, duration, energy, number, percent, plural
from backend.domain import (
    Analysis, Check, Coverage, Fact, Memory, Metric, Mode, Outcome, Period, Quality, Request, Scope,
    Source,
)
from backend.engine import infer
from backend.explanation import explain
from backend.features import STEP, Event
from backend.postgres_facts import window_facts
from test_catalog import catalog

START = datetime(2022, 1, 1, tzinfo=UTC)
PERIOD = Period(START, START + 6 * STEP)
SOURCE = Source('archive', '1', 'test')
TURBINE = Scope('1', PERIOD)


def read(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
    """Отдать постоянные значения по всем каналам порции."""
    scope = metrics[0].scope
    keys = [metric.key for metric in metrics]
    rows = [(scope.object_id, START + index * STEP, *[1] * len(keys)) for index in range(6)
            if scope.period.start <= START + index * STEP < scope.period.end]
    return window_facts(scope, keys, rows, {key: {2022: SOURCE} for key in keys})


def event(start: int, end: int | None, status: str = 'Stop', code: str = '1',
          message: str = 'Icing') -> tuple[Event, Source]:
    """Описать запись журнала номерами десятиминутных меток."""
    finish = None if end is None else START + end * STEP
    return Event('1', START + start * STEP, finish, status, code, message), SOURCE


class FormatTests(unittest.TestCase):
    """Границы округления и согласования слов."""

    def test_values(self) -> None:
        """Единицы меняются на пороге, знак и неполнота не теряются."""
        self.assertEqual(number(-1234.56, 1), '−1\u00a0234,6')
        self.assertEqual(number(-0.01, 1), '0')
        self.assertEqual(energy(999), '999\u00a0кВт·ч')
        self.assertEqual(energy(1000), '1\u00a0МВт·ч')
        self.assertEqual(duration(59), '59\u00a0с')
        self.assertEqual(duration(33871), '9\u00a0ч 25\u00a0мин')
        self.assertEqual(duration(90000), '1\u00a0сут 1\u00a0ч')
        self.assertEqual(percent(1), '100\u00a0%')
        self.assertEqual(percent(0.99982), '99,98\u00a0%')
        self.assertEqual([plural(n, 'раз', 'раза', 'раз') for n in (1, 3, 11, 22)],
                         ['1\u00a0раз', '3\u00a0раза', '11\u00a0раз', '22\u00a0раза'])


class AnswerTests(unittest.TestCase):
    """Проверить ответы на данных движка и на заданных фактах."""

    def answer(self, goal: str, journal: tuple = (), scope: Scope = TURBINE) -> str:
        """Выполнить вопрос и вернуть ответ одной строкой."""
        memory = infer((Check(goal, scope),), catalog(), read,
                       events=lambda item: journal if item.object_id == '1' else ())
        request = Request('run', scope, Mode.TARGETED, (goal,))
        report = explain(Analysis(request, (SOURCE,), memory))
        self.assertEqual(report.outcomes[0].answer, compose_answer(memory.outcomes[0], memory))
        self.assertTrue(report.outcomes[0].answer)
        return '\n'.join(report.outcomes[0].answer)

    def test_every_goal(self) -> None:
        """Каждый вопрос получает ответ и с журналом, и без него."""
        bundle = catalog().bundle
        for goal in bundle.goals:
            owner = 'farm/kelmarsh' if 'Farm' in goal.classes else '1'
            for journal in ((), (event(0, 2),)):
                with self.subTest(goal=goal.id, journal=len(journal)):
                    text = self.answer(goal.id, journal, Scope(owner, PERIOD))
                    self.assertNotIn('None', text)

    def test_stops(self) -> None:
        """Пересечения не удваивают время, типы и самая долгая остановка названы."""
        text = self.answer('F05', (event(0, 2), event(1, 3), event(4, 5, code='2', message='Test')))
        self.assertIn('Турбина 1 простояла 40\u00a0мин, 2\u00a0остановки', text)
        self.assertIn('1 Icing — 30\u00a0мин', text)
        self.assertIn('2 Test — 10\u00a0мин', text)
        self.assertIn('Самая долгая началась 1\u00a0января 2022, 00:00', text)
        self.assertIn('Остановок за этот период в журнале нет', self.answer(
            'F05', (event(0, None, 'Informational'),)))
        self.assertIn('длительность остановок неизвестна', self.answer('F05'))

    def test_open_records(self) -> None:
        """Обычная отметка без окончания не ограничивает ответ, незакрытая остановка — да."""
        for status, expected in (('Informational', 'resolved'), ('Stop', 'partial')):
            rows = (event(0, 1), event(2, None, status))
            memory = infer((Check('F05', TURBINE),), catalog(), read, events=lambda scope: rows)
            with self.subTest(status=status):
                matched = [item for item in memory.decisions
                           if item.rule.id == 'EVENT.01' and item.outcome == 'matched']
                self.assertEqual(bool(matched), status == 'Stop')
                self.assertEqual(memory.outcomes[0].status, expected)

    def test_repeats(self) -> None:
        """Повторы отбирает правило: один случай повтором не считается."""
        self.assertIn('Частых повторов', self.answer('F08', (event(0, 1), event(2, 3))))
        text = self.answer('F08', (event(0, 1), event(2, 3), event(4, 5)))
        self.assertIn('«1 Icing»: до 3 за неделю, всего 3 за период', text)
        self.assertIn('сравнить нельзя', text)

    def test_previous_period(self) -> None:
        """Частота сравнивается только с загруженным периодом той же длины."""
        def loaded(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            scope = metrics[0].scope
            keys = [metric.key for metric in metrics]
            steps = (scope.period.end - scope.period.start) // STEP
            rows = [(scope.object_id, scope.period.start + index * STEP, *[1] * len(keys))
                    for index in range(steps)]
            origins = {2021: SOURCE, 2022: SOURCE}
            return window_facts(scope, keys, rows, dict.fromkeys(keys, origins))

        def journal(scope: Scope) -> tuple[tuple[Event, Source], ...]:
            return tuple(row for row in (event(-4, -3), event(0, 1), event(2, 3), event(4, 5))
                         if scope.period.start <= row[0].start < scope.period.end)

        memory = infer((Check('F08', TURBINE),), catalog(), loaded, events=journal)
        text = '\n'.join(compose_answer(memory.outcomes[0], memory))
        self.assertIn('Остановок больше, чем за предыдущий период такой же длины: 3 против 1', text)
        self.assertIn('было 1, стало 3', text)

    def test_translation(self) -> None:
        """Перевод из БЗ стоит рядом с кодом и исходным сообщением."""
        text = self.answer('F05', (event(0, 1, code='6690', message='Icing (stop)'),))
        self.assertIn('Обледенение · 6690 Icing (stop)', text)

    def test_lag_episodes(self) -> None:
        """Мелкое расхождение не считается провалом, остановка внутри провала названа."""
        def lagging(metrics: tuple[Metric, ...]) -> tuple[Fact, ...]:
            values = {'power_kw': 0, 'potential_kw': deficit, 'setpoint_kw': 2050}
            return tuple(replace(fact, value=values.get(fact.key.split('.')[1], 1))
                         if fact.value is not None else fact for fact in read(metrics))

        for deficit, expected in ((205, 'остальные расхождения мелкие'),
                                  (600, 'не выработано 600\u00a0кВт·ч, в это время была остановка')):
            with self.subTest(deficit=deficit):
                memory = infer((Check('F07', TURBINE),), catalog(), lagging,
                               events=lambda scope: (event(-1, 7),))
                self.assertIn(expected, '\n'.join(compose_answer(memory.outcomes[0], memory)))

    def test_every_episode_listed(self) -> None:
        """Память сжимает повторы правил, но в ответе есть каждый групповой обрыв связи."""
        def journal(scope: Scope) -> tuple[tuple[Event, Source], ...]:
            if scope.object_id not in ('1', '2'):
                return ()
            return tuple((Event(scope.object_id, START + start * STEP, START + (start + 1) * STEP,
                                'Communication', None, None), SOURCE) for start in (0, 2, 4))

        scope = Scope('farm/kelmarsh', PERIOD)
        memory = infer((Check('F06', scope),), catalog(), read, events=journal)
        answer = compose_answer(memory.outcomes[0], memory)
        self.assertIn('3\u00a0раза', answer[0])
        self.assertEqual(len(answer), 4)

    def test_foreign_devices(self) -> None:
        """Факты других машин того же запуска не меняют ответ по выбранной."""
        def stop(device: str, seconds: float) -> tuple[Fact, ...]:
            scope = Scope(device, PERIOD)
            return tuple(Fact(f'{device}{key}', scope, f'F05.{key}', value, unit, Quality.VALID,
                              None, (), None)
                         for key, value, unit in (('union_seconds', seconds, 's'),
                                                  ('intervals', 1, 'count')))

        outcome = Outcome(Check('F05', TURBINE), 'resolved')
        memory = Memory((*stop('1', 600), *stop('2', 6000)), (), (), ())
        self.assertEqual(compose_answer(outcome, memory)[0],
                         'Турбина 1 простояла 10\u00a0мин, 1\u00a0остановка.')

    def test_balance_sign(self) -> None:
        """Положительная разность значит, что счётчик показал меньше турбин."""
        scope = Scope('farm/kelmarsh', PERIOD)

        def facts(farm: float, meter: float) -> tuple[Fact, ...]:
            values = {'common': 3, 'farm_kwh': farm, 'meter_kwh': meter,
                      'difference_kwh': farm - meter}
            return tuple(Fact(key, scope, f'F13.{key}', value, 'kWh', Quality.VALID, None, (), None)
                         for key, value in values.items())

        outcome = Outcome(Check('F13', scope), 'resolved')
        less = compose_answer(outcome, Memory(facts(200, 190), (), (), ()))
        self.assertIn('на 10\u00a0кВт·ч меньше, чем отдали турбины, 5\u00a0%', less[0])
        self.assertIn('50\u00a0% периода', less[2])
        self.assertIn('больше', compose_answer(outcome, Memory(facts(190, 200), (), (), ()))[0])

    def test_output_gap(self) -> None:
        """Неполный месяц назван неполным, отсутствие данных не равно нулю."""
        scope = Scope('1', Period(START, START + timedelta(days=31)))
        fact = Fact('f', scope, 'F01.observed_mwh', 5.0, 'MWh', Quality.PARTIAL,
                    Coverage(100, 40, 40), (), None)
        outcome = Outcome(Check('F01', scope), 'resolved')
        text = '\n'.join(compose_answer(outcome, Memory((fact,), (), (), ())))
        self.assertIn('Сумма занижена', text)
        self.assertIn('40\u00a0% значений', text)
        empty = compose_answer(outcome, Memory((replace(fact, value=None),), (), (), ()))
        self.assertEqual(empty, ('Данных о выработке за этот период нет.',))

    def test_unknown_goal(self) -> None:
        """Новая цель из YAML работает без составителя ответа."""
        self.assertEqual(compose_answer(Outcome(Check('F99', TURBINE), 'resolved'),
                                        Memory((), (), (), ())), ())
