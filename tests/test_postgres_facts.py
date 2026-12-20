"""Контракт запроса F02 без подключения к серверу."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects import postgresql

from backend.domain import ContractError, Metric, Period, Scope
from backend.postgres_facts import turbine_query

START = datetime(2022, 1, 1, tzinfo=UTC)
SCOPE = Scope("KWF1' OR TRUE", Period(START, START + timedelta(hours=1)))
POWER = Metric('turbine_measurements.power_kw', SCOPE, 600)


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
