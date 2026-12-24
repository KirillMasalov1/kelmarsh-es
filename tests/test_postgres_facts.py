"""Контракт запроса и фактов F02 без подключения к серверу."""

import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import psycopg
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql

from backend.domain import (
    ContractError, Fact, Metric, Period, Quality, Scope, Source, StorageError,
)
from backend.postgres_facts import (
    _channel_metadata, read_facts, read_snapshot, turbine_query, window_facts, worker_database,
)

START = datetime(2022, 1, 1, tzinfo=UTC)
SCOPE = Scope("KWF1' OR TRUE", Period(START, START + timedelta(hours=1)))
POWER = Metric('turbine_measurements.power_kw', SCOPE, 600)
STEP = timedelta(minutes=10)
POWER_KEY, LOST_KEY = 'turbine_measurements.power_kw', 'turbine_measurements.lost_kwh'
ARCHIVE = Source('Kelmarsh_SCADA_2022_4457.zip', 'md5', 'locator')


class QueryTests(unittest.TestCase):
    """Проверить состав пакета и параметризацию."""

    def test_batch(self) -> None:
        """Объединить повторные поля и передать ID параметром."""
        loss = replace(POWER, key='turbine_measurements.lost_kwh')
        query = turbine_query([POWER, loss, POWER])
        self.assertEqual(list(query.selected_columns.keys()), [
            'device_id', 'measured_at', 'power_kw', 'lost_kwh',
        ])
        compiled = query.compile(dialect=postgresql.dialect())
        self.assertNotIn(SCOPE.object_id, str(compiled))
        self.assertIn(SCOPE.object_id, compiled.params.values())

    def test_invalid(self) -> None:
        """Отклонить неизвестные поля и несовместимые окна до чтения."""
        other = replace(SCOPE, object_id='KWF2')
        short = replace(SCOPE, period=Period(START, START + timedelta(minutes=1)))
        for batch in (
            [], [replace(POWER, key='unknown')], [replace(POWER, step_seconds=60)],
            [POWER, replace(POWER, scope=other)], [replace(POWER, scope=short)],
        ):
            with self.subTest(batch=batch), self.assertRaises(ContractError):
                turbine_query(batch)


def refused_connection() -> psycopg.Connection:
    """Подключиться к порту, где нет сервера, и получить отказ."""
    return psycopg.connect(host='127.0.0.1', port=1, connect_timeout=2)


class FactTests(unittest.TestCase):
    """Различие нуля, пропуска, незагруженного источника и подозрительного окна."""

    def facts(
        self, rows: Sequence[Sequence], minutes: int = 50, years: Sequence[int] = (2022,),
        start: datetime = START,
    ) -> tuple[Fact, ...]:
        """Собрать факты по мощности и потерям для окна заданной длины."""
        scope = Scope('1', Period(start, start + timedelta(minutes=minutes)))
        sources = {key: {year: ARCHIVE for year in years} for key in (POWER_KEY, LOST_KEY)}
        return window_facts(scope, (POWER_KEY, LOST_KEY), rows, sources)

    def test_quality(self) -> None:
        """Ноль измерен, NULL и отсутствующая строка пропущены, две строки сомнительны."""
        rows = [
            ('1', START, 0.0, None),
            ('1', START + 2 * STEP, 1.0, 2.0), ('1', START + 2 * STEP, 3.0, 4.0),
            ('1', START + 3 * STEP + timedelta(minutes=5), 1.0, 1.0),
            ('1', START + 4 * STEP, 5.5, 1.0),
        ]
        facts = self.facts(rows)
        power, lost = facts[:5], facts[5:]
        self.assertEqual([fact.key for fact in facts], [POWER_KEY] * 5 + [LOST_KEY] * 5)
        self.assertEqual([fact.quality for fact in power], [
            Quality.VALID, Quality.MISSING, Quality.SUSPECT, Quality.SUSPECT, Quality.VALID])
        self.assertEqual([fact.value for fact in power], [0.0, None, None, None, 5.5])
        self.assertEqual([fact.quality for fact in lost], [
            Quality.MISSING, Quality.MISSING, Quality.SUSPECT, Quality.SUSPECT, Quality.VALID])
        self.assertEqual([power[0].unit, lost[0].unit], ['kW', 'kWh'])
        self.assertEqual([(fact.coverage.expected, fact.coverage.present, fact.coverage.usable)
                          for fact in power], [(1, 1, 1), (1, 0, 0), (1, 1, 0), (1, 1, 0), (1, 1, 1)])
        self.assertEqual(lost[2].coverage.present, 1)
        self.assertEqual(lost[0].coverage.present, 0)
        self.assertEqual(power[0].sources, (ARCHIVE,))
        self.assertEqual(power[1].sources, (ARCHIVE,))

    def test_windows(self) -> None:
        """Окна идут подряд по сетке, ID уникальны, ссылок на производителя нет."""
        facts = self.facts([], minutes=30)
        scopes = [fact.scope.period for fact in facts[:3]]
        self.assertEqual([period.start for period in scopes], [START, START + STEP, START + 2 * STEP])
        self.assertTrue(all(period.end - period.start == STEP for period in scopes))
        self.assertEqual(len({fact.id for fact in facts}), 6)
        self.assertTrue(all(fact.derived_by is None and fact.value is None for fact in facts))
        self.assertEqual(self.facts([], minutes=10)[0].scope.object_id, '1')

    def test_not_loaded(self) -> None:
        """Год без архива даёт not_loaded без источника, соседний загруженный год остаётся."""
        start = datetime(2021, 12, 31, 23, 50, tzinfo=UTC)
        rows = [('1', start + STEP, 2.0, 3.0)]
        facts = self.facts(rows, minutes=30, start=start)[:3]
        self.assertEqual([fact.quality for fact in facts],
                         [Quality.NOT_LOADED, Quality.VALID, Quality.MISSING])
        self.assertEqual((facts[0].value, facts[0].sources), (None, ()))
        self.assertEqual(facts[0].coverage.present, 0)
        self.assertEqual(facts[1].value, 2.0)
        loaded = self.facts(rows, minutes=30, years=(2021, 2022), start=start)[:3]
        self.assertEqual(loaded[0].quality, Quality.MISSING)
        self.assertEqual(self.facts([], minutes=10, years=())[0].quality, Quality.NOT_LOADED)

    def test_instrument_range(self) -> None:
        """Окно за пределами данных прибора не наследует источник целого года."""
        scope = Scope('Grid_Meter', Period(START, START + 3 * STEP))
        key = 'meter_measurements.export_kwh'
        loaded = Period(START + STEP, START + 2 * STEP)
        source = Source('meter', '1', 'test')
        facts = window_facts(scope, [key], [], {key: {2022: source}}, loaded)
        self.assertEqual([fact.quality for fact in facts],
                         [Quality.NOT_LOADED, Quality.MISSING, Quality.NOT_LOADED])
        self.assertEqual(facts[0].sources, ())

    def test_units(self) -> None:
        """Единицы и карты импорта берутся из исходных заголовков."""
        channels = _channel_metadata()
        self.assertEqual(channels[POWER_KEY], ('turbine', 'kW'))
        self.assertEqual(channels[LOST_KEY], ('turbine', 'kWh'))
        self.assertEqual(channels['turbine_measurements.potential_kw'], ('turbine_potential', 'kW'))
        self.assertEqual(channels['turbine_measurements.oil_inlet_c'][0], 'turbine_equipment')

    def test_contract_before_query(self) -> None:
        """Нарушение контракта пакета обнаруживается до обращения к БД."""
        with self.assertRaises(ContractError):
            read_facts(None, ())
        with self.assertRaises(ContractError):
            read_facts(None, (replace(POWER, key='unknown'),))


class StorageTests(unittest.TestCase):
    """Недоступная БД и неполные настройки приводят к StorageError."""

    def test_unreachable(self) -> None:
        """Отказ соединения не раскрывает драйвер и настройки."""
        engine = create_engine('postgresql+psycopg://', creator=refused_connection)
        with self.assertRaises(StorageError), read_snapshot(engine):
            self.fail('снимок не должен открыться')

    def test_missing_settings(self) -> None:
        """Нет файла .env или его параметров."""
        for error in (FileNotFoundError, KeyError):
            with self.subTest(error=error), patch('backend.postgres_facts.connect',
                                                  side_effect=error('DB_PORT')):
                engine = worker_database()
                with self.assertRaises(StorageError) as caught, read_snapshot(engine):
                    pass
                self.assertNotIn('DB_PORT', str(caught.exception))
