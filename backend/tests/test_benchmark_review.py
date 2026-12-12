import json
import unittest
from datetime import date, timedelta

from backend.benchmark_review import candidate_errors, evaluate


class BenchmarkReviewTests(unittest.TestCase):
    def test_same_currency_move_and_missing_or_inconsistent_prices(self):
        sample = dict(comparison_date='2026-01-02', base_nav_date='2026-01-02',
                      previous_nav_date='2026-01-02', target_date='2026-01-05',
                      benchmark_symbol='.NDX', residual_weight=.5, residual_contribution=1.51,
                      raw_change=2, actual_change=.99, complete=True, input_signature='v3',
                      details_json=json.dumps({'benchmarkFxChangePercent': 1}))
        prices = {('.NDX', '2026-01-02'): 100, ('.NDX', '2026-01-05'): 102,
                  ('.INX', '2026-01-02'): 100, ('.INX', '2026-01-05'): 100}
        errors = candidate_errors(sample, prices)
        self.assertAlmostEqual(errors['current'], 1.01)
        self.assertAlmostEqual(errors['blend'], .505)
        self.assertAlmostEqual(errors['alternative'], 0)
        self.assertIsNone(candidate_errors({**sample, 'base_nav_date': '2025-12-30'}, prices))
        self.assertIsNone(candidate_errors({**sample, 'residual_contribution': 1}, prices))
        del prices['.INX', '2026-01-05']
        self.assertIsNone(candidate_errors(sample, prices))
        self.assertIsNone(candidate_errors(sample, prices, sector=True))
        prices['SOX', '2026-01-02'] = 100
        prices['SOX', '2026-01-05'] = 98
        blended = candidate_errors(sample, prices, sector=True)
        self.assertEqual(set(blended), {'current', 'halfSOX'})
        self.assertAlmostEqual(blended['halfSOX'], 0)
        self.assertIsNone(candidate_errors({**sample, 'residual_contribution': 1}, prices, sector=True))
        self.assertIsNone(candidate_errors({**sample, 'benchmark_symbol': 'EEM'}, prices, sector=True))
        prices['SOX', '2026-01-02'] = -10
        self.assertIsNone(candidate_errors(sample, prices, sector=True))

    def test_sector_holdout_is_reported_even_when_not_selected(self):
        rows = [((date(2026, 1, 1) + timedelta(days=i)).isoformat(), 'q1',
                 {'current': 1, 'halfSOX': 2 if i < 17 else 0}) for i in range(36)]
        result = evaluate(rows)
        self.assertEqual(result['selected'], 'current')
        self.assertEqual(result['candidate'], result['original'])
        self.assertEqual(result['halfSOX'], {'maePp': 0, 'p90Pp': 0})

    def test_does_not_pick_a_benchmark_using_the_holdout_or_embargo(self):
        rows = [((date(2026, 1, 1) + timedelta(days=i)).isoformat(), 'q1' if i < 10 else 'q2',
                 {'current': 1, 'alternative': 0 if i < 17 else 10}) for i in range(36)]
        self.assertNotIn('selected', evaluate(rows[:29]))
        result = evaluate(rows)
        self.assertEqual((result['training'], result['holdout'], result['holdingPeriods']), (17, 12, 2))
        self.assertEqual(result['selected'], 'alternative')
        self.assertEqual(result['candidate']['maePp'], 10)
        self.assertEqual(result['original']['p90Pp'], 1)
