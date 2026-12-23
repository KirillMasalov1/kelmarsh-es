"""Повторяемость и привязка синтетических сумм к меткам SCADA."""

import unittest
from datetime import UTC, datetime, timedelta

from tools.finance_scenario import generate


class ScenarioTests(unittest.TestCase):
    """Проверить эталон v1 и отказ от неоднозначных входов."""

    def setUp(self) -> None:
        self.start = datetime(2022, 4, 1, tzinfo=UTC)
        self.keys = [("1", self.start), ("2", self.start + timedelta(minutes=10))]

    def test_reference(self) -> None:
        plan = generate(self.keys, 9, "test-v1")
        self.assertTrue(plan.synthetic)
        self.assertEqual(plan.price_pence_per_mwh, 4575)
        self.assertEqual([row.amount_pence for row in plan.charges],
                         [305755, 30643, 330764, 32245])
        self.assertEqual(plan, generate(reversed(self.keys), 9, "test-v1"))
        self.assertEqual(len({row.cost_id for row in plan.charges}), 4)
        for row in plan.charges:
            self.assertIn((row.device_id, datetime.fromisoformat(row.measured_at)), self.keys)

    def test_seed_and_source(self) -> None:
        plan = generate(self.keys, 9, "test-v1")
        other = generate(self.keys, 10, "test-v1")
        self.assertNotEqual(plan.charges, other.charges)
        self.assertEqual(plan.keys_sha256, other.keys_sha256)
        self.assertNotEqual(plan.scenario_id, generate(self.keys, 9, "v2").scenario_id)

    def test_utc_boundary(self) -> None:
        stamp = datetime.fromisoformat("2023-01-01T00:50:00+01:00")
        plan = generate([("1", stamp)], 0, "test")
        self.assertEqual(plan.end, "2023-01-01T00:00:00+00:00")
        self.assertEqual(plan.start, "2022-12-01T00:00:00+00:00")

    def test_invalid_input(self) -> None:
        for keys in ([], self.keys * 2, [("Grid_Meter", self.start)],
                     [("1", self.start.replace(tzinfo=None))],
                     [("1", self.start.replace(minute=1))],
                     self.keys + [("1", self.start.replace(month=5))]):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                generate(keys, 9, "test")
