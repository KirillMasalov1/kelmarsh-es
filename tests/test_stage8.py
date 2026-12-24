"""Приёмка правил этапа 8 и расчётов, не зависящих от PostgreSQL."""

import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from backend.domain import Check, Fact, Period, Quality, Scope, Source
from backend.evaluator import evaluate_production
from backend.features import (
    STEP, Event, Sample, angle_gap, bearing, communication, merge_stops,
    oil_delta, pressure_delta, repeated_stops, series,
)
from knowledge.productions import load_rules
from tools.audit_stage8 import Audit

START = datetime(2022, 1, 1, tzinfo=UTC)
WINDOW = Period(START, START + STEP)
SOURCE = Source('test', '1', 'stage8')
CASES = {
    'ENERGY.01': ((100, 105), (105, 105)),
    'LOSS.P01': ((0.51,), (0.5,)),
    'LOSS.P02': ((0.51,), (0.5,)),
    'LOSS.P03': ((0.51,), (0.5,)),
    'LOSS.P04': ((0.51,), (0.5,)),
    'LOSS.R04': ((1, 0, 0), (1, 0, 1)),
    'LOSS.R05': ((0.101,), (0.1,)),
    'LOSS.R06': ((0, None, 1), (0, 0, 1)),
    'PRIORITY.01': ((1,), (0,)),
    'PRIORITY.02': ((0,), (1,)),
    'EVENT.01': ((1,), (0,)),
    'STOP.01': ((1,), (0,)),
    'LINK.01': ((2,), (1,)),
    'LINK.02': ((2, 1), (2, 0)),
    'POWER.01': ((1, 3, 2), (1, 3, 3)),
    'REPEAT.01': ((3,), (2,)),
    'OIL.SERIES': ((3,), (2,)),
    'OIL.01': ((-0.16,), (-0.15,)),
    'WIND.01': ((-21, 30), (-20, 30)),
    'SECTOR.01': ((-1, -21, 30), (-1, -21, 29)),
    'BAL.01': ((0,), (1,)),
    'BAL.02': ((1,), (0,)),
    'Q01': ((0,), (1,)),
    'Q02': ((1, 2), (0, 2)),
}


class StageEightTests(unittest.TestCase):
    """Проверить утверждённые границы каждого нового правила."""

    def test_rules(self) -> None:
        """Проверить четыре исхода, происхождение и полноту покрытия целей."""
        rules = {p.rule.id: p for p in load_rules()}
        self.assertEqual({p.rule.goal for p in rules.values()}, {f'F{i:02}' for i in range(1, 15)})
        self.assertEqual(set(CASES), set(rules) - {'LOSS.R01', 'LOSS.R02', 'LOSS.R03'})
        for code, (yes, no) in CASES.items():
            prod = rules[code]
            check = Check(prod.rule.goal, Scope('test', WINDOW))
            for expected, values in (
                ('matched', yes), ('unmatched', no), ('insufficient', ()), ('conflict', yes),
            ):
                with self.subTest(rule=code, expected=expected):
                    facts = [
                        Fact(slot.key, check.scope, slot.signal, value, slot.unit,
                             Quality.MISSING if value is None else Quality.VALID,
                             None, (SOURCE,), None)
                        for slot, value in zip(prod.program.inputs, values)
                    ]
                    if expected == 'conflict':
                        first = facts[0]
                        facts.append(Fact('other', check.scope, first.key, None, first.unit,
                                          Quality.MISSING, None, (SOURCE,), None))
                    result = evaluate_production(
                        prod, check, facts, object_class=prod.program.owner,
                    )
                    self.assertEqual(result.decision.outcome, expected)
                    if expected == 'unmatched':
                        self.assertFalse(result.findings)
                    else:
                        self.assertEqual(result.findings[0].decision_ids, (result.decision.id,))
                    if expected == 'matched':
                        self.assertTrue(result.decision.evidence)
                    if expected in {'insufficient', 'conflict'}:
                        self.assertEqual(result.findings[0].kind, 'limitation')

    def test_stops(self) -> None:
        """Обрезать Stop, не суммировать пересечения, исключить правую границу."""
        event = Event('1', START - STEP, START + STEP, 'Stop', '1', 'test')
        duplicate = event._replace(start=START)
        missing = event._replace(end=None)
        self.assertEqual(merge_stops([event, duplicate, missing], WINDOW), [WINDOW])
        week = timedelta(days=7)
        later = event._replace(start=event.start + week, end=event.end + week)
        self.assertEqual(repeated_stops([event, duplicate, later]), [1])
        self.assertEqual(repeated_stops([event, later._replace(start=later.start - STEP)]), [2])

    def test_link(self) -> None:
        """Две записи одной машины не создают групповой эпизод."""
        e = Event('1', START, START + STEP, 'Communication', None, None)
        self.assertEqual(communication([e, e, e._replace(device='2', end=None)]),
                         [(START, 1, 0)])
        self.assertEqual(communication([e, e._replace(device='2', end=START + 2 * STEP)]),
                         [(START, 2, 600)])

    def test_oil(self) -> None:
        """Учитывать только сопоставимые машины и непрерывную историю."""
        s = Sample('1', 500, 8, 10, 50, 4, 0, 7, 7, 10, 550, 2050, 85, 1)
        peers = [s._replace(device=str(i), power=705, ambient=13, oil=44) for i in (2, 3, 4)]
        self.assertEqual(oil_delta(s, peers, 205, minimum_peers=3, ambient_band_c=3), 6)
        self.assertIsNone(oil_delta(s, peers, 204, minimum_peers=3, ambient_band_c=3))
        self.assertIsNone(oil_delta(s, [s, *peers[:2]], 205, minimum_peers=3, ambient_band_c=3))
        self.assertIsNone(oil_delta(s, peers, 205, minimum_peers=3, ambient_band_c=2))
        self.assertEqual(oil_delta(s, peers[:2], 205, minimum_peers=2, ambient_band_c=3), 6)
        self.assertEqual(series([START, START + 2 * STEP]), [[START], [START + 2 * STEP]])
        history = {START - i * STEP: s for i in range(7)}
        history[START] = s._replace(pressure=3)
        self.assertEqual(pressure_delta(history, [START], prior_steps=6, rotor_band_rpm=1), -1)
        history[START - 6 * STEP] = s._replace(rotor=10)
        self.assertIsNone(pressure_delta(history, [START], prior_steps=6, rotor_band_rpm=1))
        self.assertEqual(pressure_delta(history, [START], prior_steps=5, rotor_band_rpm=1), -1)
        self.assertEqual(pressure_delta(history, [START], prior_steps=6, rotor_band_rpm=2), -1)
        del history[START - STEP]
        self.assertIsNone(pressure_delta(history, [START], prior_steps=6, rotor_band_rpm=1))

    def test_sector_audit_matches_rule(self) -> None:
        """Не включать малые выборки и не считать пороговое равенство успехом."""
        database = Mock()
        database.execute.return_value = []
        audit = Audit(database, 2022)
        for speed, count, gap in ((5, 29, -21), (6, 30, -20), (7, 30, -21)):
            bucket = (('1', '2'), speed)
            audit.pairs[bucket, 'sensor'] = [gap] * count
            audit.sectors[bucket, 15, 'sector'] = [gap] * count
            audit.sectors[bucket, 15, 'control'] = [0] * count

        audit.summaries()
        self.assertEqual(audit.comparisons, {(('1', '2'), 6), (('1', '2'), 7)})
        self.assertEqual(audit.hits, {(('1', '2'), 7)})

    def test_angles(self) -> None:
        """Проверить север, восток и переход через нулевой азимут."""
        self.assertEqual(angle_gap(359, 1), 2)
        self.assertEqual(bearing((52, 0), (53, 0)), 0)
        self.assertEqual(bearing((52, 0), (52, 1)), 90)
