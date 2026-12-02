import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from backend import storage
from backend.config import ROOT_DIR
from backend.long_history import assets, read_points, record_sync, refresh_monthly_archives, save_points
from backend.month_end_updates import SYMBOLS, append_verified, apply_reviewed, sync_tail
from backend.tests.test_metal_archives import yahoo_payload

NOW = datetime.fromisoformat('2026-12-02T18:00:00+08:00')
PACKET = json.loads((ROOT_DIR / 'config/reviewed_month_ends.json').read_text())
ASSETS = {a['id']: a for a in assets() if a['id'] in SYMBOLS}


def points(rows):
    return [dict(period=d[:7], date=d, close=v, source='yahoo', sourceUrl='original', monthComplete=True)
            for d, v in rows]


class MonthEndUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'month-ends.db'
        self.assertTrue(path.is_relative_to(Path(tempfile.gettempdir())))
        patcher = patch.object(storage, 'DB_PATH', path)
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.migrate_database(path)

    def test_worker_appends_twelve_month_ends_over_recent_429_without_upstreams(self):
        for key in ASSETS:
            save_points(key, points(PACKET[key]['rows'][:2]), 1)
            record_sync('monthly:' + key, int(NOW.timestamp() * 1000), 'HTTP 429')
        with patch('backend.server.fetch_upstream', side_effect=AssertionError('unexpected network')):
            self.assertEqual(refresh_monthly_archives(NOW), {'checked': 4, 'errors': []})
            self.assertEqual(refresh_monthly_archives(NOW), {'checked': 0, 'errors': []})
        for key in ASSETS:
            rows = read_points(key)
            self.assertEqual([(r['date'], r['close']) for r in rows], [tuple(row) for row in PACKET[key]['rows']])
            self.assertEqual(rows[1]['sourceUrl'], 'original')
            self.assertIn('interval=1d', rows[-1]['sourceUrl'])
        with storage.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM long_history_sync WHERE error<>''").fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM market_history').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM long_market_history WHERE fetched_at=1').fetchone()[0], 8)

    def test_no_seed_without_two_anchors_and_no_overwrite_on_conflict(self):
        rows = PACKET['GC']['rows']
        gold = ASSETS['GC']
        self.assertEqual(apply_reviewed(gold, NOW), 0)
        save_points('GC', points(rows[:1]), 1)
        self.assertEqual(apply_reviewed(gold, NOW), 0)
        save_points('GC', points(rows[1:2]) + points([[rows[-1][0], 2000]]), 1)
        before = read_points('GC')
        with self.assertRaisesRegex(ValueError, 'Conflicting GC'):
            apply_reviewed(gold, NOW)
        self.assertEqual(read_points('GC'), before)
        for bad in [rows[:-2] + [rows[-1]], rows + [['2026-12-01', 1]], rows[:2] + [['2026-09-10', 100]],
                    rows[:2] + [['2026-09-30', True]], rows[:2] + [['2026-09-30', float('nan')]]]:
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                append_verified(gold, bad, 'url', NOW)
        self.assertEqual(read_points('GC'), before)

    def test_bounded_daily_windows_must_agree_and_never_ingest_current_month(self):
        asset = ASSETS['GC']
        rows = points(PACKET['GC']['rows'])
        anchors = rows[:2]
        save_points('GC', anchors, 1)
        payload = yahoo_payload('GC=F', '1d', rows + points([['2026-12-01', 10]]))
        revised = yahoo_payload('GC=F', '1d', rows[:-1] + [{**rows[-1], 'close': 23}])
        with patch('backend.server.fetch_upstream', side_effect=[(200, '', payload), (200, '', revised)]), \
                self.assertRaisesRegex(ValueError, 'windows disagree'):
            sync_tail(asset, anchors, '2026-11-30', NOW)
        self.assertEqual(len(read_points('GC')), 2)
        with patch('backend.server.fetch_upstream', return_value=(200, '', payload)) as fetch:
            self.assertEqual(sync_tail(asset, anchors, '2026-11-30', NOW), 3)
            self.assertEqual(fetch.call_count, 2)
            self.assertNotEqual(fetch.call_args_list[0].args, fetch.call_args_list[1].args)
        self.assertEqual(read_points('GC')[-1]['date'], '2026-11-30')
