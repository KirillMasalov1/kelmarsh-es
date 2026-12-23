"""Контрольные расчёты экономики и границы доступности показателей."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from backend.domain import Coverage, Fact, Period, Quality, Scope
from backend.finance import (
    CashFlow, Export, Failure, capacity_percent, ebitda_gbp, lcoe_gbp_mwh,
    lost_revenue_gbp, opex_gbp, reliability_hours, revenue_gbp,
)


class FinanceTests(unittest.TestCase):
    """Проверить расчёты в GBP без подключения к БД."""

    def setUp(self) -> None:
        self.start = datetime(2022, 4, 1, tzinfo=UTC)
        self.month = Period(self.start, datetime(2022, 5, 1, tzinfo=UTC))
        self.step = timedelta(minutes=10)
        self.period = Period(self.start, self.start + 2 * self.step)
        self.exports = [
            Export(self.start, Decimal(1000), Decimal(50)),
            Export(self.start + self.step, Decimal(500), Decimal(60)),
        ]
        self.loss = Fact("loss", Scope("1", self.month), "F02.stop_kwh", 1000,
                         "kWh", Quality.VALID, None, (), None)

    def test_income_statement(self) -> None:
        rows = [replace(self.exports[index % 2], measured_at=self.start + index * self.step)
                for index in range(120)]
        rows.extend(Export(self.start + index * self.step, Decimal(0), Decimal(50))
                    for index in range(120, 4320))
        revenue = revenue_gbp(self.month, reversed(rows))
        costs = opex_gbp(((str(number), Decimal(amount)) for number, amount
                          in enumerate([2500, 900, 500, 200, 400])), complete=True)
        self.assertEqual((revenue, costs, ebitda_gbp(revenue, costs)), (4800, 4500, 300))

    def test_missing_and_zero(self) -> None:
        self.assertIsNone(revenue_gbp(self.period, self.exports[:1]))
        self.assertIsNone(revenue_gbp(self.period, [
            self.exports[0], replace(self.exports[1], price_gbp_mwh=None)]))
        self.assertEqual(opex_gbp([], complete=True), 0)
        self.assertIsNone(opex_gbp([], complete=False))
        self.assertIsNone(ebitda_gbp(Decimal(4800), None))

    def test_invalid_inputs(self) -> None:
        for stamp in (self.start, self.period.end, self.start + timedelta(seconds=1)):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                revenue_gbp(self.period, [self.exports[0], replace(self.exports[1],
                                                                  measured_at=stamp)])
        with self.assertRaises(ValueError):
            opex_gbp([("R1", Decimal(5)), ("R1", Decimal(5))], complete=True)
        with self.assertRaises(ValueError):
            opex_gbp([("R1", Decimal("NaN"))], complete=True)

    def test_lifecycle(self) -> None:
        flows = [CashFlow(0, Decimal(1000), Decimal(0)),
                 CashFlow(1, Decimal(100), Decimal(100))]
        self.assertEqual(lcoe_gbp_mwh(flows, Decimal("0.1"), 1), 12)
        self.assertIsNone(lcoe_gbp_mwh(flows, Decimal(0), 2))
        self.assertIsNone(lcoe_gbp_mwh([flows[0], replace(flows[1], export_mwh=Decimal(0))],
                                       Decimal(0), 1))
        with self.assertRaises(ValueError):
            lcoe_gbp_mwh(flows, Decimal(-1), 1)

    def test_loss(self) -> None:
        first = replace(self.loss, scope=Scope("1", self.period))
        second = replace(self.loss, id="later", scope=Scope(
            "1", Period(self.period.end, self.month.end)))
        self.assertEqual(lost_revenue_gbp(first, Decimal(45), coverage_verified=True), 45)
        self.assertEqual(lost_revenue_gbp(second, Decimal(50), coverage_verified=True), 50)
        self.assertEqual(lost_revenue_gbp(first, Decimal(-3), coverage_verified=True), -3)
        self.assertIsNone(lost_revenue_gbp(first, Decimal(45), coverage_verified=False))
        with self.assertRaises(ValueError):
            lost_revenue_gbp(replace(first, unit="kW"), Decimal(45), coverage_verified=True)

    def test_capacity(self) -> None:
        factor = replace(self.loss, key="F01.capacity_factor", value=0.3, unit="1")
        self.assertEqual(capacity_percent(factor), 30)
        self.assertIsNone(capacity_percent(replace(factor, quality=Quality.SUSPECT)))
        self.assertIsNone(capacity_percent(replace(factor, coverage=Coverage(4320, 4319, 4319))))
        self.assertEqual(capacity_percent(replace(factor, value=1.1)), 110)

    def test_reliability(self) -> None:
        hour = timedelta(hours=1)
        records = [Failure("A", self.start, self.start + 3 * hour),
                   Failure("B", self.start + 4 * hour, self.start + 9 * hour),
                   Failure("C", self.start + 10 * hour, None)]
        self.assertEqual(reliability_hours(self.month, records, Decimal(600),
                                           history_complete=True), (200, 4))
        self.assertEqual(reliability_hours(self.month, records, None,
                                           history_complete=True), (None, 4))
        self.assertEqual(reliability_hours(self.month, records, Decimal(600),
                                           history_complete=False), (None, None))
        with self.assertRaises(ValueError):
            reliability_hours(self.month, records * 2, None, history_complete=True)

    def test_recovery_boundary(self) -> None:
        records = [Failure("A", self.start - timedelta(hours=7), self.start),
                   Failure("B", self.month.end, None)]
        self.assertEqual(reliability_hours(self.month, records, Decimal(200),
                                           history_complete=True), (None, 7))
        with self.assertRaises(ValueError):
            reliability_hours(self.month, [Failure("C", self.month.end, self.start)],
                              None, history_complete=True)
