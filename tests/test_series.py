"""Ряды для графиков и группировка вопросов по ролям без PostgreSQL."""

import unittest
from datetime import UTC, datetime, timedelta

from httpx import ASGITransport, AsyncClient

from backend.catalog import Catalog, build_catalog
from backend.domain import Period, Point, Quality, Scope, Series
from backend.main import create_app
from backend.postgres_facts import series_points, series_step
from backend.tasks import AnalysisQueue, CatalogCache
from knowledge.loader import load_bundle
from test_backend import synthetic_report
from test_catalog import turbine

START = datetime(2022, 1, 1, tzinfo=UTC)
STEP = timedelta(minutes=10)
POWER = 'turbine_measurements.power_kw'


def catalog_with_nodes() -> Catalog:
    """Каталог с турбиной MM92, у которой есть узлы."""
    return build_catalog(load_bundle(), (turbine('1'),))


class SeriesTests(unittest.TestCase):
    """Шаг графика и пропуски."""

    def test_step(self) -> None:
        """Сутки идут по десять минут, год укладывается в 360 отрезков."""
        self.assertEqual(series_step(Period(START, START + timedelta(days=1))), STEP)
        year = Period(START, START.replace(year=2023))
        step = series_step(year)
        self.assertEqual(step % STEP, timedelta())
        self.assertLessEqual(len(series_points(year, step, {}, [2022])), 360)

    def test_gaps(self) -> None:
        """Ноль остаётся значением, пропуск и незагруженный год различаются."""
        period = Period(START - timedelta(hours=1), START + timedelta(hours=3))
        hour = timedelta(hours=1)
        rows = {START: (0.0, 0.0, 0.0, 6), START + hour: (5.0, 4.0, 6.0, 2)}
        points = series_points(period, hour, rows, [2022])
        self.assertEqual([point.quality for point in points],
                         [Quality.NOT_LOADED, Quality.VALID, Quality.PARTIAL, Quality.MISSING])
        self.assertEqual([point.value for point in points], [None, 0.0, 5.0, None])

    def test_instrument_range(self) -> None:
        """Пустые окна внутри и за границей импорта имеют разное качество."""
        period = Period(START, START + 3 * STEP)
        loaded = Period(START + STEP, START + 2 * STEP)
        points = series_points(period, STEP, {}, (2022,), loaded)
        self.assertEqual([point.quality for point in points],
                         [Quality.NOT_LOADED, Quality.MISSING, Quality.NOT_LOADED])

    def test_audience(self) -> None:
        """Каждый вопрос отнесён хотя бы к одной роли."""
        goals = load_bundle().goals
        self.assertEqual({role for goal in goals for role in goal.audience}, {'mechanic', 'analyst'})
        self.assertTrue(all(goal.audience for goal in goals))


class SeriesApiTests(unittest.IsolatedAsyncioTestCase):
    """Маршруты каналов и рядов."""

    async def asyncSetUp(self) -> None:
        """Подставить чтение рядов вместо БД."""
        self.asked: list[tuple[Scope, tuple[str, ...]]] = []

        def series(scope: Scope, keys: tuple[str, ...]) -> tuple[Series, ...]:
            self.asked.append((scope, keys))
            point = Point(scope.period.start, 1.0, 1.0, 1.0, 1, Quality.VALID)
            return tuple(Series(key, 'kW', 600, (point,)) for key in keys)

        app = create_app(AnalysisQueue(synthetic_report), CatalogCache(catalog_with_nodes), series)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.client = await self.enterAsyncContext(AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test',
        ))

    async def ask(self, object_id: str, *channels: str):
        """Запросить ряды за час."""
        return await self.client.get('/v1/series', params={
            'object_id': object_id, 'start': '2022-01-01T00:00:00Z',
            'end': '2022-01-01T01:00:00Z', 'channel': list(channels),
        })

    async def test_channels(self) -> None:
        """У турбины есть каналы, у парка нет."""
        listed = (await self.client.get('/v1/channels', params={'object_id': '1'})).json()
        self.assertIn(POWER, [item['id'] for item in listed])
        farm = (await self.client.get('/v1/objects')).json()[0]['id']
        self.assertEqual((await self.client.get('/v1/channels', params={'object_id': farm})).json(), [])

    async def test_series(self) -> None:
        """Узел читает измерения своей турбины, чужой канал и объект отклоняются."""
        assets = (await self.client.get('/v1/objects')).json()
        for asset in assets:
            if asset['parent'] != '1':
                continue
            keys = (await self.client.get('/v1/channels', params={'object_id': asset['id']})).json()
            if keys:
                self.assertEqual((await self.ask(asset['id'], keys[0]['id'])).status_code, 200)
                self.assertEqual(self.asked[-1][0].object_id, '1')
                break
        else:
            self.fail('Нет узла турбины с каналами')
        self.assertEqual((await self.ask('1', POWER)).json()[0]['key'], POWER)
        self.assertEqual((await self.ask('1', 'meter_measurements.export_kwh')).status_code, 422)
        self.assertEqual((await self.ask('1', POWER, POWER)).status_code, 422)
        self.assertEqual((await self.ask('99', POWER)).status_code, 404)
