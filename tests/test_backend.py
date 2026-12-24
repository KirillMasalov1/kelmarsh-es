"""Проверки HTTP и изолированного процесса без доступа к PostgreSQL."""

import asyncio
import os
import time
import unittest
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from backend.catalog import Catalog, build_catalog
from backend.domain import ContractError, Frame, Property, Report, Request, Source, StorageError
from backend.main import create_app
from backend.tasks import AnalysisQueue, CatalogBuildError, CatalogCache, process_request
from knowledge.loader import load_bundle


def synthetic_report(request: Request) -> Report:
    """Вернуть PID для проверки фактической границы процессов."""
    return Report(request, (), (), (), (), str(os.getpid()), ())


ORIGIN = Source('test', '1', 'passport')


def device(device_id: str, kind: str | None = 'turbine') -> Frame:
    """Создать паспорт устройства. Без вида паспорт считается повреждённым."""
    properties = [Property('title', f'Kelmarsh {device_id}', None, ORIGIN)]
    if kind:
        properties.append(Property('kind', kind, None, ORIGIN))
    return Frame(device_id, 'instance', (), tuple(properties))


def synthetic_catalog() -> Catalog:
    """Собрать каталог из двух турбин и счётчика без обращения к БД."""
    return build_catalog(load_bundle(), (device('1'), device('2'), device('Grid_Meter', 'meter')))


def synthetic_resources() -> tuple[Catalog, None]:
    """Подставить готовые ресурсы процесса вместо чтения из БД."""
    return synthetic_catalog(), None


def corrupted_resources() -> tuple[Catalog, None]:
    """Собрать каталог из паспорта без вида устройства, как при повреждённых данных."""
    return build_catalog(load_bundle(), (device('1', None),)), None


def corrupted_passport(request: Request) -> Report:
    """Выполнить подготовку ресурсов процесса с повреждённым паспортом."""
    return process_request(request, corrupted_resources)


def unknown_object(request: Request) -> Report:
    """Спросить у настоящего каталога объект, которого в нём нет."""
    return process_request(request, synthetic_resources)


def slow_report(request: Request) -> Report:
    """Занять рабочий процесс, чтобы проверить доступность API во время расчёта."""
    time.sleep(3)
    return Report(request, (), (), (), (), 'done', ())


def unavailable_database(request: Request) -> Report:
    """Имитировать недоступную БД в рабочем процессе."""
    raise StorageError('нет соединения')


class BackendTests(unittest.IsolatedAsyncioTestCase):
    """Контракт очереди, включая отказ и освобождение места."""

    async def asyncSetUp(self) -> None:
        self.path = '/v1/analyses'
        self.payload = {
            'run_id': str(uuid4()), 'mode': 'targeted', 'goals': ['F02'],
            'scope': {'object_id': '1', 'period': {
                'start': '2022-01-01T00:00:00Z', 'end': '2022-01-01T00:10:00Z',
            }},
        }
        self.url = self.path + '/' + self.payload['run_id']

    async def client(self, queue: AnalysisQueue) -> AsyncClient:
        """Запустить реальный lifespan на время одного теста."""
        app = create_app(queue)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        return await self.enterAsyncContext(AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test',
        ))

    async def test_process(self) -> None:
        """Проверить UUID, лимит, завершение в другом процессе и удаление."""
        queue = AnalysisQueue(synthetic_report, capacity=1, ttl_seconds=0.3)
        client = await self.client(queue)
        response = await client.post(self.path, json=self.payload)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()['status'], 'pending')
        self.assertEqual((await client.post(self.path, json=self.payload)).status_code, 409)
        other = dict(self.payload, run_id=str(uuid4()))
        self.assertEqual((await client.post(self.path, json=other)).status_code, 503)
        await asyncio.wait_for(queue.pending.join(), 15)
        result = (await client.get(self.url)).json()
        self.assertEqual(result['status'], 'completed')
        self.assertNotEqual(int(result['report']['summary']), os.getpid())
        await asyncio.sleep(0.4)
        self.assertEqual((await client.get(self.url)).status_code, 404)

    async def test_storage_failure(self) -> None:
        """Недоступная БД даёт публичную ошибку unavailable без внутренних подробностей."""
        queue = AnalysisQueue(unavailable_database)
        client = await self.client(queue)
        await client.post(self.path, json=self.payload)
        with self.assertLogs(level='ERROR'):
            await asyncio.wait_for(queue.pending.join(), 15)
        result = (await client.get(self.url)).json()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error'], {'code': 'unavailable', 'message': 'База данных недоступна'})

    async def test_catalog_error_is_server_error(self) -> None:
        """Повреждённый паспорт не выдаётся за ошибку запроса, причина остаётся в журнале."""
        queue = AnalysisQueue(corrupted_passport)
        client = await self.client(queue)
        await client.post(self.path, json=self.payload)
        with self.assertLogs(level='ERROR') as logs:
            await asyncio.wait_for(queue.pending.join(), 15)
        result = (await client.get(self.url)).json()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error'], {'code': 'failed', 'message': 'Каталог объектов не собран'})
        self.assertNotIn('паспорт', str(result))
        cause = logs.records[0].exc_info[1].__cause__
        self.assertIn('неизвестный вид устройства', str(cause))

    async def test_unknown_object_is_invalid_request(self) -> None:
        """Неверный объект запроса остаётся ошибкой запроса."""
        queue = AnalysisQueue(unknown_object)
        client = await self.client(queue)
        payload = dict(self.payload, scope=dict(self.payload['scope'], object_id='7'))
        await client.post(self.path, json=payload)
        await asyncio.wait_for(queue.pending.join(), 15)
        result = (await client.get(self.url)).json()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error']['code'], 'invalid')

    def test_process_request_boundary(self) -> None:
        """Только подготовка ресурсов заменяет ContractError, остальные ошибки проходят."""
        request = Request('id', None, None, ())

        def storage_down() -> tuple[Catalog, None]:
            raise StorageError('нет соединения')

        with self.assertRaises(CatalogBuildError) as caught:
            process_request(request, corrupted_resources)
        self.assertIsInstance(caught.exception.__cause__, ContractError)
        with self.assertRaises(StorageError):
            process_request(request, storage_down)

    async def test_validation(self) -> None:
        """Некорректный запрос не занимает место в очереди."""
        queue = AnalysisQueue()
        client = await self.client(queue)
        for changes in ({'workspace': 'unknown'}, {'run_id': '1'}, {'goals': []}, {'mode': 'unknown'},
                        {'goals': ['F02', 'F02']}, {'mode': 'comprehensive'}):
            response = await client.post(self.path, json=dict(self.payload, **changes))
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()['code'], 'invalid')
        self.assertFalse(queue.statuses)


class OptionsApiTests(unittest.IsolatedAsyncioTestCase):
    """Списки объектов и целей читаются из каталога процесса HTTP."""

    GOALS = '/v1/goals'

    async def client(self, cache: CatalogCache, queue: AnalysisQueue | None = None) -> AsyncClient:
        """Запустить приложение с подставленным каталогом на время одного теста."""
        app = create_app(queue or AnalysisQueue(synthetic_report), cache)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        return await self.enterAsyncContext(AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test',
        ))

    def params(self, **changes: str) -> dict[str, str]:
        """Допустимые параметры запроса целей с точечными изменениями."""
        return {'object_id': '1', 'start': '2022-01-01T00:00:00Z',
                'end': '2022-01-01T00:10:00Z'} | changes

    async def test_objects(self) -> None:
        """Парк идёт первым, затем устройства с названиями из паспорта."""
        client = await self.client(CatalogCache(synthetic_catalog))
        response = await client.get('/v1/objects')
        self.assertEqual(response.status_code, 200)
        items = response.json()
        self.assertIsNone(items[0]['passport'])
        self.assertIsNone(items[1]['passport']['rated_kw'])
        for item in items:
            item.pop('passport')
            self.assertEqual(item.pop('scada_years'), [])
        self.assertEqual(items[:3], [
            {'id': 'farm/kelmarsh', 'title': 'Kelmarsh', 'parent': None, 'class_id': 'Farm'},
            {'id': '1', 'title': 'Kelmarsh 1', 'parent': 'farm/kelmarsh', 'class_id': 'Turbine'},
            {'id': '2', 'title': 'Kelmarsh 2', 'parent': 'farm/kelmarsh', 'class_id': 'Turbine'},
        ])
        self.assertEqual(items[3]['id'], 'Grid_Meter')

    async def test_goals(self) -> None:
        """Цели зависят от класса объекта, внутренние и чужие цели не предлагаются."""
        client = await self.client(CatalogCache(synthetic_catalog))
        turbine = await client.get(self.GOALS, params=self.params())
        self.assertEqual(turbine.status_code, 200)
        by_id = {item['id']: item['title'] for item in turbine.json()}
        self.assertEqual(by_id['F02'], 'Недовыработка и возможные объяснения')
        self.assertIn('F11', by_id)
        self.assertNotIn('F13', by_id)
        farm = await client.get(self.GOALS, params=self.params(object_id='farm/kelmarsh'))
        self.assertIn('F13', {item['id'] for item in farm.json()})

    async def test_goal_errors(self) -> None:
        """Неизвестный объект даёт not_found, плохой период и параметры — invalid."""
        client = await self.client(CatalogCache(synthetic_catalog))
        missing = await client.get(self.GOALS, params=self.params(object_id='7'))
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()['code'], 'not_found')
        for name, params in {
            'без пояса': self.params(start='2022-01-01T00:00:00', end='2022-01-01T00:10:00'),
            'смесь поясов': self.params(start='2022-01-01T00:00:00'),
            'не на сетке': self.params(end='2022-01-01T00:05:00Z'),
            'пустой период': self.params(end='2022-01-01T00:00:00Z'),
            'обратный период': self.params(start='2022-01-01T01:00:00Z'),
            'пустой объект': self.params(object_id=' '),
            'нет конца': {'object_id': '1', 'start': '2022-01-01T00:00:00Z'},
            'не дата': self.params(start='вчера'),
        }.items():
            with self.subTest(name):
                response = await client.get(self.GOALS, params=params)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()['code'], 'invalid')

    async def test_storage_failure_is_not_cached(self) -> None:
        """Недоступная БД даёт unavailable, после восстановления каталог читается заново."""
        attempts = []

        def load():
            attempts.append(1)
            if len(attempts) == 1:
                raise StorageError('нет соединения')
            return synthetic_catalog()

        client = await self.client(CatalogCache(load))
        with self.assertLogs(level='ERROR'):
            failed = await client.get('/v1/objects')
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json(), {'code': 'unavailable',
                                         'message': 'Каталог объектов недоступен'})
        self.assertEqual((await client.get('/v1/objects')).status_code, 200)
        self.assertEqual((await client.get(self.GOALS, params=self.params())).status_code, 200)
        self.assertEqual(len(attempts), 2)

    async def test_available_during_analysis(self) -> None:
        """Списки отвечают, пока рабочий процесс занят расчётом."""
        queue = AnalysisQueue(slow_report)
        client = await self.client(CatalogCache(synthetic_catalog), queue)
        payload = {
            'run_id': str(uuid4()), 'mode': 'targeted', 'goals': ['F02'],
            'scope': {'object_id': '1', 'period': {
                'start': '2022-01-01T00:00:00Z', 'end': '2022-01-01T00:10:00Z',
            }},
        }
        url = '/v1/analyses/' + payload['run_id']
        self.assertEqual((await client.post('/v1/analyses', json=payload)).status_code, 202)
        for _ in range(100):
            if (await client.get(url)).json()['status'] == 'running':
                break
            await asyncio.sleep(0.05)
        else:
            self.fail('задача не перешла в running')
        began = time.monotonic()
        self.assertEqual((await client.get('/v1/objects')).status_code, 200)
        self.assertEqual((await client.get(self.GOALS, params=self.params())).status_code, 200)
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual((await client.get(url)).json()['status'], 'running')
        await asyncio.wait_for(queue.pending.join(), 20)
        self.assertEqual((await client.get(url)).json()['status'], 'completed')


class FrontendTests(unittest.IsolatedAsyncioTestCase):
    """Раздача интерфейса не перекрывает API и документацию."""

    async def test_static(self) -> None:
        """Страница и модули открываются, /v1 и /docs отвечают как раньше."""
        app = create_app(AnalysisQueue(synthetic_report), CatalogCache(synthetic_catalog))
        await self.enterAsyncContext(app.router.lifespan_context(app))
        client = await self.enterAsyncContext(AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test',
        ))
        page = await client.get('/')
        self.assertEqual((await client.get('/?demo')).content, page.content)
        self.assertEqual((await client.get('/demo.js')).status_code, 404)
        self.assertIn('text/html', page.headers['content-type'])
        self.assertIn('Проанализировать период', page.text)
        for fixed_text in ('suggestions', 'только вид', '2022-01-01', '2050 кВт', '15.04.2016', 'Шесть турбин'):
            self.assertNotIn(fixed_text, page.text)
        for name in ('styles.css', 'state.js', 'views.js', 'scene.js', 'client.js', 'labels.js', 'monitor.js'):
            response = await client.get('/' + name)
            self.assertEqual(response.status_code, 200, name)
        self.assertIn('javascript', response.headers['content-type'])
        self.assertEqual((await client.get('/v1/objects')).headers['content-type'],
                         'application/json')
        self.assertEqual((await client.get('/docs')).status_code, 200)
