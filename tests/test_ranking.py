"""Места версий, сравнимость выборок и влияние на рекомендацию."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from backend.answer_data import prepare_verdict
from backend.domain import Check, Outcome, Period, Scope, Verification
from backend.ranking import rank_hypotheses

START = datetime(2022, 1, 1, tzinfo=UTC)
SCOPE = Scope('1', Period(START, START + timedelta(days=1)))


def review(name: str, status: str, count: int) -> Verification:
    """Создать группу эпизодов с различимой рекомендацией."""
    return Verification(name, name, status, count, SCOPE, name, '', name,
                        name + status, 'episode')


class RankingTests(unittest.TestCase):
    """Проверить приоритеты без обращения к базе и изменения исходных решений."""

    def test_partial(self) -> None:
        rows = (review('pressure', 'supported', 1), review('pressure', 'insufficient', 5),
                review('load', 'supported', 3), review('load', 'against', 3),
                review('inlet', 'supported', 4), review('inlet', 'against', 2))
        ranked = rank_hypotheses(rows)
        self.assertEqual([row.rank for row in ranked], [3, 3, 2, 2, 1, 1])
        self.assertIn('1 из 6', ranked[0].rank_reason)
        self.assertIn('поровну', ranked[2].rank_reason)
        self.assertEqual(tuple(reversed(rank_hypotheses(tuple(reversed(rows))))), ranked)
        self.assertEqual([row.decision_id for row in ranked], [row.decision_id for row in rows])
        verdict = prepare_verdict(Outcome(Check('F09', SCOPE), 'partial', verifications=ranked))
        self.assertIn(('action', 'inlet'), verdict[-1].values)
        self.assertIn(('total', 6), verdict[0].values)

    def test_ties_and_boundaries(self) -> None:
        rows = (review('a', 'supported', 2), review('b', 'supported', 2),
                review('c', 'supported', 1), review('d', 'confirmed', 1),
                review('d', 'unchecked', 9), review('e', 'supported', 1),
                review('e', 'against', 1), review('f', 'supported', 1),
                review('f', 'insufficient', 1))
        self.assertEqual([row.rank for row in rank_hypotheses(rows)],
                         [1, 1, 2, 5, 5, 3, 3, 4, 4])

    def test_confirmation(self) -> None:
        rows = (review('load', 'supported', 4), review('stop', 'confirmed', 1),
                review('stop', 'against', 9), review('pressure', 'confirmed', 2))
        self.assertEqual([row.rank for row in rank_hypotheses(rows)], [2, 3, 3, 1])

    def test_separate(self) -> None:
        base = review('a', 'supported', 3)
        rows = (base, replace(base, role='quality'), replace(base, role='observation'),
                replace(base, unit='comparison', count=1),
                replace(base, example=replace(SCOPE, object_id='2'), count=1))
        ranked = rank_hypotheses(rows)
        self.assertEqual([item.rank for item in ranked], [1, None, None, 1, 1])
        self.assertIn('3 из 3', ranked[0].rank_reason)
        self.assertIn('1 из 1', ranked[-1].rank_reason)

    def test_no_leader(self) -> None:
        self.assertEqual(rank_hypotheses(()), ())
        rows = (review('a', 'supported', 8), review('a', 'conflict', 1),
                review('b', 'unchecked', 2), review('c', 'refuted', 3),
                review('d', 'insufficient', 1))
        ranked = rank_hypotheses(rows)
        self.assertTrue(all(item.rank is None and item.rank_reason for item in ranked))
        self.assertIn('противоречия', ranked[0].rank_reason)
