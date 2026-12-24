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

    def analyse(
        self, object_id: str, start: str, end: str, goal: str | tuple[str, ...] | None = 'F02',
        workspace: str | None = None,
    ) -> dict:
        """Поставить задачу и дождаться конечного статуса."""
        run_id = str(uuid4())
        response = self.http.post('/v1/analyses', json={
            'workspace': workspace,
            'run_id': run_id, 'mode': 'comprehensive' if goal is None else 'targeted',
            'goals': [goal] if isinstance(goal, str) else list(goal or ()),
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
        self.assertIn(2022, objects[0]['scada_years'])
        goals = self.http.get('/v1/goals', params={
            'object_id': '1', 'start': '2022-01-01T00:00:00Z', 'end': '2022-01-02T00:00:00Z',
        }).json()
        self.assertIn('F02', [goal['id'] for goal in goals])

    def test_verification_reports(self) -> None:
        """Проверить все цели на турбине и парке по одному реальному месяцу."""
        period = {'start': '2022-01-01T00:00:00Z', 'end': '2022-02-01T00:00:00Z'}
        expected = {f'F{index:02}' for index in range(1, 15)}
        checked = set()
        for object_id in ('1', 'farm/kelmarsh'):
            with self.subTest(object_id=object_id):
                options = self.http.get('/v1/goals', params={'object_id': object_id, **period})
                self.assertEqual(options.status_code, 200)
                goals = tuple(item['id'] for item in options.json() if item['id'] in expected)
                status = self.analyse(object_id, period['start'], period['end'], goals)
                self.assertEqual(status['status'], 'completed', status['error'])
                report = status['report']
                decisions = {item['id'] for item in report['decisions']}
                self.assertEqual(tuple(item['check']['goal'] for item in report['outcomes']), goals)
                for outcome in report['outcomes']:
                    self.assertTrue(outcome['verdict'])
                    self.assertNotEqual(outcome['cause'], 'confirmed')
                    self.assertLessEqual(
                        {item['decision_id'] for item in outcome['verifications']}, decisions,
                    )
                checked.update(goals)
        self.assertEqual(checked, expected)

    def test_comprehensive_analysis(self) -> None:
        """Комплексный режим выполняет направления БЗ и сохраняет проверки качества."""
        start = '2022-01-01T00:00:00Z'
        end = '2022-01-02T00:00:00Z'
        status = self.analyse('1', start, end, None)
        self.assertEqual(status['status'], 'completed', status['error'])
        report = status['report']
        self.assertEqual({item['check']['goal'] for item in report['outcomes']},
                         {'F01', 'F02', 'F04', 'F05', 'F06', 'F07', 'F08', 'F09', 'F11', 'F14'})
        self.assertIn('F14', {item['check']['goal'] for item in report['decisions']})
        decisions = {item['id']: item for item in report['decisions']}
        for goal in ('F02', 'F07'):
            outcome = next(item for item in report['outcomes'] if item['check']['goal'] == goal)
            diagnostic = [item for item in outcome['verifications'] if item['role'] == 'diagnostic']
            self.assertTrue(diagnostic)
            for item in diagnostic:
                self.assertEqual(decisions[item['decision_id']]['rule']['id'], item['hypothesis'])
            self.assertTrue(any(child['goal'] == 'F14' for item in report['decisions']
                                if item['check']['goal'] == goal for child in item['follow_up']))


    def test_gearbox_refinement(self) -> None:
        """Проверка давления уточняет результат F09 для реального эпизода нагрева."""
        status = self.analyse('1', '2022-12-17T00:00:00Z', '2022-12-18T00:00:00Z', 'F09')
        self.assertEqual(status['status'], 'completed', status['error'])
        report = status['report']
        reviews = report['outcomes'][0]['verifications']
        refinement, = [item for item in reviews if item['hypothesis'] == 'H_LUBRICATION_PRESSURE'
                       and item['status'] == 'supported']
        self.assertEqual(refinement['example']['period']['start'], '2022-12-17T10:20:00Z')
        pressure, = [item for item in reviews if item['hypothesis'] == 'H_PRESSURE'
                     and item['example'] == refinement['example']]
        decisions = {item['id']: item for item in report['decisions']}
        decision = decisions[refinement['decision_id']]
        self.assertEqual(decision['evidence'], decisions[pressure['decision_id']]['evidence'])
        self.assertEqual([child['goal'] for child in decision['follow_up']], ['F10'])

    def test_fleet_power(self) -> None:
        """Сопоставить групповую выборку с рядом турбины на тех же метках."""
        objects = self.http.get('/v1/objects').json()
        machines = {item['id']: item['passport'] for item in objects if item['passport']}
        self.assertEqual(machines['1']['rated_kw'], 2050)
        params = {'start': '2022-01-01T00:00:00Z', 'end': '2022-01-01T01:00:00Z'}
        rows = self.http.get('/v1/fleet-power', params=params).json()
        self.assertEqual(set(machines), {row['device_id'] for row in rows})
        first = next(row for row in rows if row['device_id'] == '1')
        series = self.http.get('/v1/series', params={
            **params, 'object_id': '1', 'channel': 'turbine_measurements.power_kw',
        }).json()
        values = [point['value'] for point in series[0]['points'] if point['value'] is not None]
        self.assertEqual(series[0]['summary']['count'], len(values))
        self.assertAlmostEqual(series[0]['summary']['mean'], first['mean_kw'])
        self.assertEqual(first['expected'], 6)
        self.assertEqual(first['count'], len(values))
        self.assertAlmostEqual(first['mean_kw'], sum(values) / len(values))
        empty = self.http.get('/v1/fleet-power', params={
            'start': '2000-01-01T00:00:00Z', 'end': '2000-01-02T00:00:00Z',
        }).json()
        self.assertEqual(len(empty), len(machines))
        invalid = self.http.get('/v1/fleet-power', params={**params, 'end': params['start']})
        self.assertEqual(invalid.status_code, 422)
        empty_series = self.http.get('/v1/series', params={
            'start': '2000-01-01T00:00:00Z', 'end': '2000-01-02T00:00:00Z',
            'object_id': 'Grid_Meter', 'channel': 'meter_measurements.export_kwh',
        }).json()[0]
        self.assertEqual(empty_series['summary']['count'], 0)
        self.assertIsNone(empty_series['summary']['mean'])
        self.assertTrue(all(point['quality'] == 'not_loaded' for point in empty_series['points']))
        self.assertTrue(all(row['mean_kw'] is None and not row['count'] for row in empty))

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

    def test_workspace(self) -> None:
        """Проверить все карточки, их совместный запуск и области результатов."""
        period = {'start': '2022-01-01T00:00:00Z', 'end': '2022-01-08T00:00:00Z'}
        visited = set()
        for device in ('1', 'farm/kelmarsh'):
            options = self.http.get('/v1/goals', params=dict(period, object_id=device)).json()
            for option in options:
                if not option['question'] or option['id'] in visited:
                    continue
                goals = (option['id'], *option['companions'])
                with self.subTest(device=device, goals=goals):
                    response = self.analyse(device, **period, goal=goals)
                    self.assertEqual(response['status'], 'completed', response['error'])
                    outcomes = response['report']['outcomes']
                    self.assertEqual(tuple(item['check']['goal'] for item in outcomes), goals)
                    self.assertTrue(all(item['check']['scope']['object_id'] == device for item in outcomes))
                    visited.add(option['id'])
        self.assertEqual(len(visited), 10)

    def test_period_workspaces(self) -> None:
        """Сравнить наблюдения обзора с целевыми ответами на тех же данных."""
        start = '2022-01-01T00:00:00Z'
        end = '2022-02-01T00:00:00Z'
        for workspace, goals, selected in (
            ('mechanic', ['F04', 'F05', 'F06', 'F07', 'F08', 'F09', 'F14'], 'F09'),
            ('analyst', ['F01', 'F02', 'F11', 'F14'], 'F02'),
        ):
            report = self.analyse('1', start, end, None, workspace)['report']
            outcomes = {item['check']['goal']: item for item in report['outcomes']}
            self.assertEqual(list(outcomes), goals)
            self.assertTrue(outcomes[selected]['highlighted'])
            self.assertFalse(outcomes['F14']['highlighted'])
            self.assertTrue(any(item['highlighted'] for item in outcomes['F14']['verifications']))
            direct = self.analyse('1', start, end, selected)['report']['outcomes'][0]
            self.assertEqual(outcomes[selected]['answer'], direct['answer'])
            for outcome in outcomes.values():
                for review in outcome['verifications']:
                    if review['highlighted']:
                        self.assertIn(review['status'], ('confirmed', 'supported'))
                        self.assertNotEqual(review['hypothesis'], 'H_STOP_POWER')

        empty = self.analyse('1', '1990-01-01T00:00:00Z', '1990-01-02T00:00:00Z',
                             None, 'mechanic')['report']
        for outcome in empty['outcomes']:
            self.assertFalse(outcome['highlighted'])
            self.assertFalse(any(review['highlighted'] for review in outcome['verifications']))

    def test_tools(self) -> None:
        """Проверить фильтр журнала, ошибку, применимость и пустой период."""
        params = {'object_id': '1', 'start': '2022-01-01T00:00:00Z', 'end': '2022-02-01T00:00:00Z'}
        page = self.http.get('/v1/journal', params=dict(params, search='Stop')).raise_for_status().json()
        self.assertTrue(page['entries'])
        self.assertLessEqual(len(page['entries']), 30)
        for entry in page['entries']:
            self.assertEqual(entry['device'], '1')
            self.assertIn('stop', ' '.join(str(entry[key]) for key in ('status', 'code', 'message')).lower())
        self.assertEqual(self.http.get('/v1/journal', params=dict(params, page=-1)).status_code, 422)
        self.assertEqual(self.http.get('/v1/suggestions', params=params).status_code, 404)
        empty = dict(params, start='1990-01-01T00:00:00Z', end='1990-02-01T00:00:00Z')
        self.assertEqual(self.http.get('/v1/journal', params=empty).json()['entries'], [])
