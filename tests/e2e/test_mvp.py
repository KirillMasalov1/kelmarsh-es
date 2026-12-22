"""Сквозная проверка: HTTP → очередь → вывод → PostgreSQL → отчёт.

Требует загруженной базы (make setup). Запуск: make test-e2e. Сервер поднимается
настоящим uvicorn на свободном порту, двойников нет.
"""

import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    """Получить свободный локальный порт."""
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        return server.getsockname()[1]


class MvpTests(unittest.TestCase):
    """Критерии приёмки F02 на данных профиля base."""

    server: subprocess.Popen
    http: httpx.Client

    @classmethod
    def setUpClass(cls) -> None:
        port = free_port()
        cls.server = subprocess.Popen(
            [sys.executable, '-m', 'uvicorn', 'backend.main:create_app', '--factory',
             '--port', str(port), '--log-level', 'warning'], cwd=ROOT,
        )
        cls.addClassCleanup(cls.stop)
        cls.http = httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=30)
        deadline = time.monotonic() + 30
        while True:
            try:
                response = cls.http.get('/v1/objects')
                break
            except httpx.TransportError:
                if time.monotonic() > deadline or cls.server.poll() is not None:
                    raise
                time.sleep(0.2)
        if response.status_code != 200:
            raise RuntimeError('База данных недоступна, выполните make setup')

    @classmethod
    def stop(cls) -> None:
        """Остановить только тот сервер, который запустил тест."""
        cls.server.terminate()
        cls.server.wait(timeout=30)

    def analyse(self, object_id: str, start: str, end: str, goal: str = 'F02') -> dict:
        """Поставить задачу и дождаться конечного статуса."""
        run_id = str(uuid4())
        response = self.http.post('/v1/analyses', json={
            'run_id': run_id, 'mode': 'targeted', 'goals': [goal],
            'scope': {'object_id': object_id, 'period': {'start': start, 'end': end}},
        })
        self.assertEqual(response.status_code, 202, response.text)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            status = self.http.get(f'/v1/analyses/{run_id}').json()
            if status['status'] in ('completed', 'failed'):
                return status
            time.sleep(0.2)
        self.fail('Задача не завершилась за 180 секунд')

    def report(self, object_id: str, start: str, end: str) -> dict:
        """Получить отчёт F02 и проверить ссылки на основания и версии."""
        status = self.analyse(object_id, start, end)
        self.assertEqual(status['status'], 'completed', status['error'])
        report = status['report']
        facts = {fact['id'] for fact in report['metrics']}
        decisions = {decision['id']: decision for decision in report['decisions']}
        self.assertTrue(report['findings'])
        self.assertEqual(len(report['findings']), len(report['explanations']))
        for finding in report['findings']:
            self.assertTrue(finding['decision_ids'])
            for decision_id in finding['decision_ids']:
                self.assertLessEqual(set(decisions[decision_id]['evidence']), facts)
        names = {source['name'] for source in report['versions']}
        self.assertIn('Kelmarsh ES', names)
        self.assertTrue(any(name.startswith('Kelmarsh_SCADA_2022') for name in names))
        self.assertEqual([item['check']['goal'] for item in report['outcomes']], ['F02'])
        return report

    def values(self, report: dict, object_id: str) -> dict:
        """Значения фактов выбранного объекта по ключам."""
        return {fact['key']: fact['value'] for fact in report['metrics']
                if fact['scope']['object_id'] == object_id}

    def test_interface(self) -> None:
        """Интерфейс и списки выбора отдаёт тот же сервер."""
        self.assertIn('Kelmarsh ES', self.http.get('/').text)
        objects = self.http.get('/v1/objects').json()
        self.assertEqual(objects[0]['class_id'], 'Farm')
        goals = self.http.get('/v1/goals', params={
            'object_id': '1', 'start': '2022-01-01T00:00:00Z', 'end': '2022-01-02T00:00:00Z',
        }).json()
        self.assertIn('F02', [goal['id'] for goal in goals])

    def test_above_model(self) -> None:
        """Турбина 1: превышение ориентира объясняется сравнением мощностей."""
        report = self.report('1', '2022-01-01T00:10:00Z', '2022-01-01T00:20:00Z')
        values = self.values(report, '1')
        self.assertGreater(values['turbine_measurements.power_kw'],
                           values['turbine_measurements.potential_kw'])
        self.assertLess(values['F02.balance_kwh'], 0)
        self.assertEqual(values['F02.positive_kwh'], 0)
        decisions = {decision['id']: decision for decision in report['decisions']}
        rules = [decisions[finding['decision_ids'][0]]['rule']['id']
                 for finding in report['findings'] if finding['kind'] == 'observation']
        self.assertEqual(rules, ['LOSS.R01'])

    def test_no_double_count(self) -> None:
        """Турбина 6: пересекающиеся компоненты не удваивают энергию."""
        report = self.report('6', '2022-10-04T12:00:00Z', '2022-10-04T12:10:00Z')
        values = self.values(report, '6')
        total = values['turbine_measurements.lost_kwh']
        overlap = (values['turbine_measurements.downtime_kwh']
                   + values['turbine_measurements.curtailment_kwh'])
        self.assertGreater(overlap, total)
        self.assertAlmostEqual(values['F02.positive_kwh'], total)
        self.assertAlmostEqual(values['F02.balance_kwh'], total)

    def test_object_changes_result(self) -> None:
        """Смена объекта меняет значения без изменения кода."""
        day = ('2022-10-04T00:00:00Z', '2022-10-05T00:00:00Z')
        first = self.values(self.report('1', *day), '1')['F02.balance_kwh']
        sixth = self.values(self.report('6', *day), '6')['F02.balance_kwh']
        self.assertNotAlmostEqual(first, sixth)

    def test_missing_data(self) -> None:
        """Период без загруженных данных даёт insufficient, а не нули."""
        status = self.analyse('1', '2010-01-01T00:00:00Z', '2010-01-02T00:00:00Z')
        self.assertEqual(status['status'], 'completed', status['error'])
        report = status['report']
        self.assertEqual(report['outcomes'][0]['status'], 'insufficient')
        self.assertIsNone(self.values(report, '1').get('F02.balance_kwh'))

    def test_unknown_object(self) -> None:
        """Неизвестный объект завершает задачу ошибкой invalid."""
        status = self.analyse('7', '2022-01-01T00:00:00Z', '2022-01-02T00:00:00Z')
        self.assertEqual((status['status'], status['error']['code']), ('failed', 'invalid'))
