"""Проверки расчёта F02 без PostgreSQL."""

import unittest

import yaml

from backend.losses import FORMULA_VERSION, LossFacts, LossInputs, calculate_losses
from database.importer.files import ROOT


class LossTests(unittest.TestCase):
    """Контракт и границы интервала F02."""

    row = LossInputs(12, 6, None, 6, 3, 1, -1)

    def test_negative(self) -> None:
        """Превышение модели сохраняет отрицательный знак."""
        self.assertEqual(calculate_losses(self.row), LossFacts(6, 1, -1, 0, 0, 0, 0, -1))

    def test_missing(self) -> None:
        """Пропуск мощности не влияет на проверку теоретической энергии."""
        facts = calculate_losses(self.row._replace(
            power_kw=None, lost_kwh=None, primary_reference_kw=None,
        ))
        self.assertEqual(facts, LossFacts(3, 1, None, 3, 0, None, None, None))
        empty = calculate_losses(LossInputs(*([None] * 7)))
        self.assertEqual(empty[:-1], (None,) * 8)

    def test_zero(self) -> None:
        """Нулевая оценка имеет приоритет, отрицательная мощность ограничена."""
        row = self.row._replace(learned_pc_kw=0, power_kw=-2, lost_kwh=2)
        self.assertEqual(calculate_losses(row), LossFacts(0, 1, 1, 6, 0, 1, 2, 0))

    def test_no_substitution(self) -> None:
        """Кандидат не подменяет отсутствующую потенциальную мощность."""
        facts = calculate_losses(self.row._replace(potential_kw=None))
        self.assertEqual(facts, LossFacts(6, None, None, None, None, None, 0, -1))

    def test_slot_contract(self) -> None:
        """Проверить согласованность модели БЗ с функцией backend."""
        spec = yaml.safe_load((ROOT / 'knowledge/frames/slots.yaml').read_text())
        key = 'backend.losses.calculate_losses'
        self.assertEqual(spec['calculations'][key]['version'], FORMULA_VERSION)
        self.assertCountEqual(spec['calculations'][key]['slots'], LossFacts._fields[:-1])
        self.assertEqual(tuple(spec['lineage'][key]['columns']), LossInputs._fields)
