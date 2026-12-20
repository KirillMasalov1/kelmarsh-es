"""Проверки HTTP и изолированного процесса без доступа к PostgreSQL."""

import asyncio
import os
import unittest
from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from backend.catalog import build_catalog
from backend.domain import Frame, Property, Report, Request, Source, StorageError
from backend.engine import run_analysis
from backend.main import create_app
from backend.tasks import AnalysisQueue
from knowledge.loader import load_bundle


def synthetic_report(request: Request) -> Report:
    """Вернуть PID для проверки фактической границы процессов."""
    return Report(request, (), (), (), (), str(os.getpid()), ())


def unfinished_engine(request: Request) -> Report:
    """Запустить настоящий движок на каталоге из паспорта без обращения к БД."""
    origin = Source('test', '1', 'passport')
    turbine = Frame('1', 'instance', (), (
        Property('title', 'Kelmarsh 1', None, origin), Property('kind', 'turbine', None, origin),
    ))
    return run_analysis(request, build_catalog(load_bundle(), (turbine,)), None)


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

    async def test_unfinished_stage(self) -> None:
        """Настоящий движок явно обозначает незавершённую экспертизу."""
        queue = AnalysisQueue(unfinished_engine)
        client = await self.client(queue)
        await client.post(self.path, json=self.payload)
        await asyncio.wait_for(queue.pending.join(), 15)
        result = (await client.get(self.url)).json()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error']['code'], 'not_implemented')
        self.assertIsNone(result['report'])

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

    async def test_validation(self) -> None:
        """Некорректный запрос не занимает место в очереди."""
        queue = AnalysisQueue()
        client = await self.client(queue)
        for changes in ({'run_id': '1'}, {'goals': []}, {'mode': 'unknown'},
                        {'goals': ['F02', 'F02']}, {'mode': 'comprehensive'}):
            response = await client.post(self.path, json=dict(self.payload, **changes))
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()['code'], 'invalid')
        self.assertFalse(queue.statuses)
