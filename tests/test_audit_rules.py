"""Проверка показателей аудита F02 без PostgreSQL."""

import unittest
from collections import Counter
from datetime import UTC, datetime

from backend.domain import Period, Scope
from backend.losses import LossInputs
from tools.audit_rules import STEP, Interval, audit, finish_run

START = datetime(2022, 1, 1, tzinfo=UTC)
SCOPE = Scope('1', Period(START, START + STEP))


class AuditTests(unittest.TestCase):
    """Проверить различие вклада в сумму и доступности сверки."""

    def test_overlap(self) -> None:
        """При пересечении компонент учесть Total один раз."""
        stats = Counter()
        inputs = LossInputs(0, 60, 60, None, None, 10, 10)
        audit(Interval(SCOPE, inputs, 10, 10, 0), stats)
        self.assertEqual(stats['gross'], 10)
        self.assertEqual(stats['R05_kwh'], 10)
        self.assertEqual(stats['R02'] + stats['R03'], 2)
        self.assertEqual(stats['R02_only'] + stats['R03_only'], 0)

    def test_missing(self) -> None:
        """Сохранить Total без мощности и не подменять пропуск нулём."""
        stats = Counter()
        inputs = LossInputs(None, 60, None, None, None, 10, 10)
        audit(Interval(SCOPE, inputs, None, 0, 0), stats)
        self.assertEqual(stats['gross'], 10)
        self.assertEqual(stats['R06_kwh'], 10)
        self.assertEqual(stats['R08_missing'], 1)
        self.assertEqual(stats['R05_0.1'], 0)
        self.assertEqual(stats['R08_checkable'], 0)

    def test_runs(self) -> None:
        """Считать энергию всей серии при достижении границы."""
        stats = Counter()
        finish_run(stats, 3, 12)
        finish_run(stats, 1, 1)
        self.assertEqual(stats['R04_runs_1'], 2)
        self.assertEqual(stats['R04_kwh_1'], 13)
        self.assertEqual(stats['R04_kwh_3'], 12)
        self.assertEqual(stats['R04_runs_6'], 0)
