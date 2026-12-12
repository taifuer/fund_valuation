from __future__ import annotations

import sqlite3
import tempfile
import unittest
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import patch

from backend.db_admin import (
    backup_database,
    ensure_recent_backup,
    optimize_database,
    prune_raw_responses,
    restore_database,
    verify_backup_restore,
)
from backend.storage import (
    CACHE_BODY_COMPRESSION_MAGIC,
    SCHEMA_VERSION,
    database_status,
    decode_cache_body,
    encode_cache_body,
    migrate_database,
)


class StorageMigrationTests(unittest.TestCase):
    def test_schema_nineteen_preserves_original_stock_weight_and_revision(self):
        from backend import storage
        with tempfile.TemporaryDirectory(prefix='fund-schema-test-') as directory:
            path = Path(directory) / 'legacy.db'
            with patch.object(storage, 'SCHEMA_VERSION', 18):
                migrate_database(path)
            with sqlite3.connect(path) as conn:
                conn.execute("""INSERT INTO fund_disclosure_metadata
                    (code,report_date,equity_weight,revision,checked_at)
                    VALUES('539002','2026-09-30',0.5976,'r1',123)""")
            for _ in range(2):
                self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute("""SELECT equity_weight,depositary_receipt_weight,revision
                    FROM fund_disclosure_metadata""").fetchone(), (.5976, None, 'r1'))

    def test_simultaneous_database_startup_and_connection_lifetime(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from backend.storage import get_conn
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'isolated.db'
            barrier = Barrier(3)
            def startup(_):
                barrier.wait(timeout=5)
                return migrate_database(path)
            with ThreadPoolExecutor(max_workers=3) as pool:
                self.assertEqual(list(pool.map(startup, range(3))), [SCHEMA_VERSION] * 3)
            with get_conn(path) as conn:
                self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute('SELECT 1')

    def test_schema_eighteen_seeds_summaries_and_latest_quotes_without_losing_history(self):
        from backend import storage
        with tempfile.TemporaryDirectory(prefix='fund-schema-test-') as directory:
            path = Path(directory) / 'legacy.db'
            with patch.object(storage, 'SCHEMA_VERSION', 17):
                migrate_database(path)
            with sqlite3.connect(path) as conn:
                conn.execute("INSERT INTO fund_nav_history VALUES ('017436','2026-10-16',1.1,1,1)")
                conn.execute("INSERT INTO market_history VALUES ('sina-cn','sh000001','2026-10-16',3200,1)")
                for bucket in (1, 2):
                    conn.execute("INSERT INTO market_quote_snapshots VALUES (?,?,?,'time','closed','test',1,1,0,'ok','','','line')", ('test', bucket, bucket))
            migrate_database(path)
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute('SELECT kind,item,revision FROM return_summary_versions ORDER BY kind').fetchall(),
                                 [('fund', '017436', 1), ('market', 'sina-cn:sh000001', 1)])
                self.assertEqual(conn.execute('SELECT bucket_at FROM market_quote_latest').fetchone()[0], 2)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM market_quote_snapshots').fetchone()[0], 2)
                self.assertEqual(conn.execute('SELECT nav FROM fund_nav_history').fetchone()[0], 1.1)
                conn.execute('UPDATE market_history SET close=3210')
                self.assertEqual(conn.execute("SELECT revision FROM return_summary_versions WHERE kind='market'").fetchone()[0], 2)

    def test_schema_seventeen_repairs_legacy_version_collision_without_losing_history(self):
        with tempfile.TemporaryDirectory(prefix='fund-schema-test-') as directory:
            path = Path(directory) / 'legacy.db'
            self.assertTrue(path.is_relative_to(Path(tempfile.gettempdir())))
            with sqlite3.connect(path) as conn:
                conn.executescript("""
                    CREATE TABLE fund_nav_history(code TEXT,date TEXT,nav REAL,change_percent REAL NOT NULL,fetched_at INTEGER,PRIMARY KEY(code,date));
                    INSERT INTO fund_nav_history VALUES('A','2026-09-28',1,0,1),('A','2026-09-29',1.1,0,2),('A','2026-09-30',1.1,0,3);
                    CREATE TABLE company_fundamentals(payload TEXT);
                    INSERT INTO company_fundamentals VALUES('legacy data');
                    PRAGMA user_version=16;
                """)
            migrate_database(path)
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute('SELECT nav,change_percent FROM fund_nav_history ORDER BY date').fetchall(),
                                 [(1, 0), (1.1, None), (1.1, 0)])
                self.assertEqual(conn.execute('SELECT payload FROM company_fundamentals').fetchone()[0], 'legacy data')
                for table in ('fund_nav_details', 'market_adjustment_factors', 'fund_disclosure_metadata'):
                    self.assertEqual(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)

    def test_schema_sixteen_preserves_history_and_adds_sync_and_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'sync-migration.db'
            self.assertTrue(path.is_relative_to(Path(tempfile.gettempdir())))
            with sqlite3.connect(path) as conn:
                conn.executescript("""
                    CREATE TABLE market_history(source TEXT,symbol TEXT,date TEXT,close REAL,fetched_at INTEGER);
                    INSERT INTO market_history VALUES('yahoo-index','SOX','2026-09-15',11175.55,1);
                    PRAGMA user_version=15;
                """)
            migrate_database(path)
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute('SELECT close FROM market_history').fetchone()[0], 11175.55)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM market_history_sync').fetchone()[0], 0)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM index_history_provenance').fetchone()[0], 0)

    def test_schema_fifteen_preserves_history_and_adds_resumable_archive_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'archive-migration.db'
            with sqlite3.connect(path) as conn:
                conn.executescript("""
                    CREATE TABLE market_history(source TEXT,symbol TEXT,date TEXT,close REAL,fetched_at INTEGER);
                    INSERT INTO market_history VALUES('sina-us','.INX','2025-12-31',6000,1);
                    PRAGMA user_version=14;
                """)
            migrate_database(path)
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute('SELECT close FROM market_history').fetchone()[0], 6000)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM market_history_backfill').fetchone()[0], 0)

    def test_schema_fourteen_adds_monthly_history_without_changing_daily_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'legacy.db'
            with sqlite3.connect(path) as conn:
                conn.executescript("""
                    CREATE TABLE market_history(source TEXT,symbol TEXT,date TEXT,close REAL,fetched_at INTEGER);
                    INSERT INTO market_history VALUES('sina-us','.INX','2025-12-31',6000,1);
                    PRAGMA user_version=13;
                """)
            migrate_database(path)
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute('SELECT close FROM market_history').fetchone()[0], 6000)
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM long_market_history').fetchone()[0], 0)

    def test_schema_twelve_preserves_missing_returns_without_fabricating_zero(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'legacy.db'
            with sqlite3.connect(path) as conn:
                conn.executescript('''
                    CREATE TABLE fund_nav_history(code TEXT, date TEXT, nav REAL, change_percent REAL NOT NULL, fetched_at INTEGER, PRIMARY KEY(code,date));
                    INSERT INTO fund_nav_history VALUES ('A','2026-06-01',1,0,1),('A','2026-06-02',1.01,0,1),('A','2026-06-03',1.01,0,1);
                    PRAGMA user_version = 11;
                ''')
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                rows = conn.execute('SELECT change_percent FROM fund_nav_history ORDER BY date').fetchall()
                conn.execute("UPDATE fund_nav_history SET change_percent=NULL WHERE date='2026-06-03'")
            self.assertEqual(rows, [(0,), (None,), (0,)])

    def test_migration_creates_current_schema_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.db"
            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            status = database_status(path)

            self.assertEqual(status["schemaVersion"], SCHEMA_VERSION)
            self.assertEqual(status["integrity"], "ok")
            with sqlite3.connect(path) as conn:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                estimate_columns = {
                    row[1] for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)")
                }
            self.assertIn("fund_nav_history", tables)
            self.assertIn("market_quote_snapshots", tables)
            self.assertIn("fund_estimate_snapshots", tables)
            self.assertIn("holding_report_date", estimate_columns)
            self.assertIn("holding_contribution", estimate_columns)
            self.assertNotIn("fund_estimate_backtest", tables)
            self.assertNotIn("fund_backtest_summaries", tables)

    def test_backup_and_confirmed_restore_preserve_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database.db"
            backup = root / "backup.db"
            migrate_database(database)
            with sqlite3.connect(database) as conn:
                conn.execute(
                    "INSERT INTO fund_nav_history VALUES (?, ?, ?, ?, ?)",
                    ("000001", "2026-07-01", 1.25, 0.5, 1),
                )
            backup_database(database, backup)
            with sqlite3.connect(database) as conn:
                conn.execute("DELETE FROM fund_nav_history")

            with self.assertRaisesRegex(RuntimeError, "--confirm RESTORE"):
                restore_database(backup, database, confirmed=False)
            safety_backup = restore_database(backup, database, confirmed=True)

            self.assertIsNotNone(safety_backup)
            with sqlite3.connect(database) as conn:
                count = conn.execute("SELECT COUNT(*) FROM fund_nav_history").fetchone()[0]
            self.assertEqual(count, 1)

    def test_newer_database_schema_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "future.db"
            with sqlite3.connect(path) as conn:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
            with self.assertRaisesRegex(RuntimeError, "newer than supported"):
                migrate_database(path)

    def test_isolated_restore_does_not_change_backup_or_live_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.db'
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                conn.execute("INSERT INTO fund_nav_history VALUES ('A','2026-09-01',1.23,0,1)")
                conn.execute("INSERT INTO long_market_history (asset_id,period,date,close,source,source_url,fetched_at) VALUES ('INX','2025-12','2025-12-31',100,'test','https://example.com',1)")
                conn.execute('PRAGMA user_version=12')
            result = verify_backup_restore(path)
            self.assertEqual(result['schemaVersion'], SCHEMA_VERSION)
            self.assertEqual(result['preservedRows']['fund_nav_history'], 1)
            self.assertEqual(result['preservedRows']['long_market_history'], 1)
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 12)
                self.assertEqual(conn.execute('SELECT nav FROM fund_nav_history').fetchone()[0], 1.23)

    def test_schema_six_estimate_table_gains_raw_change_column(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schema-six.db"
            with sqlite3.connect(path) as conn:
                conn.executescript(
                    """
                    CREATE TABLE fund_estimate_snapshots (
                      code TEXT, target_date TEXT, estimate_kind TEXT, model_version TEXT,
                      base_nav_date TEXT, base_nav REAL, estimated_nav REAL,
                      estimated_change REAL, cumulative_change REAL, coverage REAL,
                      benchmark_source TEXT, benchmark_symbol TEXT, phase TEXT,
                      complete INTEGER, as_of INTEGER, actual_nav REAL,
                      actual_change REAL, error REAL
                    );
                    PRAGMA user_version = 6;
                    """
                )

            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            with sqlite3.connect(path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)")}
            self.assertIn("raw_change", columns)

    def test_schema_eight_removes_unused_history_fetched_indexes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schema-seven.db"
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                conn.executescript(
                    """
                    CREATE INDEX IF NOT EXISTS idx_fund_nav_history_fetched
                      ON fund_nav_history(fetched_at);
                    CREATE INDEX IF NOT EXISTS idx_market_history_fetched
                      ON market_history(fetched_at);
                    CREATE INDEX IF NOT EXISTS idx_stock_daily_history_fetched
                      ON stock_daily_history(fetched_at);
                    CREATE INDEX IF NOT EXISTS idx_fx_daily_history_fetched
                      ON fx_daily_history(fetched_at);
                    PRAGMA user_version = 7;
                    """
                )

            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            with sqlite3.connect(path) as conn:
                indexes = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
                }
            self.assertNotIn("idx_fund_nav_history_fetched", indexes)
            self.assertNotIn("idx_market_history_fetched", indexes)
            self.assertNotIn("idx_stock_daily_history_fetched", indexes)
            self.assertNotIn("idx_fx_daily_history_fetched", indexes)

    def test_schema_nine_drops_legacy_backtest_tables(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schema-eight.db"
            migrate_database(path)
            with sqlite3.connect(path) as conn:
                conn.executescript(
                    """
                    CREATE TABLE fund_estimate_backtest(code TEXT);
                    CREATE TABLE fund_backtest_summaries(code TEXT);
                    PRAGMA user_version = 8;
                    """
                )

            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            with sqlite3.connect(path) as conn:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertNotIn("fund_estimate_backtest", tables)
            self.assertNotIn("fund_backtest_summaries", tables)

    def test_schema_eleven_adds_estimate_audit_columns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schema-nine.db"
            with sqlite3.connect(path) as conn:
                conn.executescript(
                    """
                    CREATE TABLE fund_estimate_snapshots(code TEXT);
                    PRAGMA user_version = 9;
                    """
                )

            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            with sqlite3.connect(path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)")}
            self.assertTrue({
                "comparison_date",
                "holding_report_date",
                "estimate_model",
                "holding_contribution",
                "residual_contribution",
                "calibration_contribution",
                "residual_weight",
                "priced_holding_count",
                "input_signature",
                "details_json",
            }.issubset(columns))

    def test_schema_eleven_completes_an_existing_schema_ten_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schema-ten.db"
            with sqlite3.connect(path) as conn:
                conn.executescript(
                    """
                    CREATE TABLE fund_estimate_snapshots(code TEXT);
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN comparison_date TEXT NOT NULL DEFAULT '';
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN holding_report_date TEXT NOT NULL DEFAULT '';
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN estimate_model TEXT NOT NULL DEFAULT '';
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN holding_contribution REAL NOT NULL DEFAULT 0;
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN residual_contribution REAL NOT NULL DEFAULT 0;
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN calibration_contribution REAL NOT NULL DEFAULT 0;
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN residual_weight REAL NOT NULL DEFAULT 0;
                    ALTER TABLE fund_estimate_snapshots ADD COLUMN priced_holding_count INTEGER NOT NULL DEFAULT 0;
                    PRAGMA user_version = 10;
                    """
                )

            self.assertEqual(migrate_database(path), SCHEMA_VERSION)
            with sqlite3.connect(path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)")}
            self.assertTrue({"input_signature", "details_json"}.issubset(columns))

    def test_response_cache_body_compression_is_transparent(self) -> None:
        small = b"small response"
        large = (b'{"prices":[123.45,678.90]}' * 2000)

        self.assertEqual(encode_cache_body(small), small)
        encoded = encode_cache_body(large)
        self.assertTrue(encoded.startswith(CACHE_BODY_COMPRESSION_MAGIC))
        self.assertLess(len(encoded), len(large))
        self.assertEqual(decode_cache_body(encoded), large)
        self.assertEqual(decode_cache_body(large), large)

    def test_scheduled_backup_respects_interval_and_prunes_expired_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database.db"
            backups = root / "backups"
            old_backup = backups / "database-20260601-000000.db"
            migrate_database(database)
            backup_database(database, old_backup)
            current = datetime(2026, 7, 3, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
            old_timestamp = (current - timedelta(days=10)).timestamp()
            os.utime(old_backup, (old_timestamp, old_timestamp))

            created = ensure_recent_backup(database, backup_dir=backups, now=current)
            repeated = ensure_recent_backup(database, backup_dir=backups, now=current + timedelta(hours=1))

            self.assertIsNotNone(created)
            assert created is not None
            self.assertTrue(created.exists())
            self.assertFalse(old_backup.exists())
            self.assertIsNone(repeated)

    def test_scheduled_backup_keeps_only_newest_max_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database.db"
            backups = root / "backups"
            migrate_database(database)
            current = datetime(2026, 7, 17, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
            for age_days in range(1, 5):
                path = backups / f"database-202607{17 - age_days:02d}-090000.db"
                backup_database(database, path)
                timestamp = (current - timedelta(days=age_days)).timestamp()
                os.utime(path, (timestamp, timestamp))

            created = ensure_recent_backup(
                database,
                backup_dir=backups,
                retention_days=30,
                max_files=3,
                now=current,
            )

            self.assertIsNotNone(created)
            retained = sorted(backups.glob("database-*.db"), key=lambda path: path.stat().st_mtime, reverse=True)
            self.assertEqual(len(retained), 3)
            self.assertEqual(retained[0], created)

    def test_optimize_prunes_only_expired_regenerable_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database.db"
            raw = root / "raw"
            migrate_database(database)
            current = datetime(2026, 7, 17, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
            old_ms = int((current - timedelta(days=20)).timestamp() * 1000)
            fresh_ms = int((current - timedelta(days=2)).timestamp() * 1000)
            with sqlite3.connect(database) as conn:
                conn.executemany(
                    "INSERT INTO response_cache VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        ("old", "https://example.com/old", 200, "text/plain", b"old", old_ms),
                        ("fresh", "https://example.com/fresh", 200, "text/plain", b"fresh", fresh_ms),
                    ],
                )
                conn.execute(
                    "INSERT INTO fund_nav_history VALUES (?, ?, ?, ?, ?)",
                    ("000001", "2026-07-01", 1.25, 0.5, old_ms),
                )
                conn.executemany(
                    """
                    INSERT INTO market_quote_snapshots(
                      symbol, bucket_at, captured_at, quote_time, market_state, source,
                      price, previous_close, change_percent, validation_status,
                      validation_message, raw_line, sanitized_line
                    ) VALUES (?, ?, ?, '', 'closed', 'test', 1, 1, 0, 'ok', '', '', '')
                    """,
                    [
                        ("old", old_ms, old_ms),
                        ("fresh", fresh_ms, fresh_ms),
                    ],
                )
            result = optimize_database(database, raw_dir=raw, now=current)
            with sqlite3.connect(database) as conn:
                cache_keys = [row[0] for row in conn.execute("SELECT cache_key FROM response_cache")]
                snapshot_symbols = [row[0] for row in conn.execute("SELECT symbol FROM market_quote_snapshots")]
                nav_count = conn.execute("SELECT COUNT(*) FROM fund_nav_history").fetchone()[0]
            self.assertEqual(result["deletedResponseCacheRows"], 1)
            self.assertEqual(result["deletedQuoteSnapshotRows"], 1)
            self.assertEqual(cache_keys, ["fresh"])
            self.assertEqual(snapshot_symbols, ["fresh"])
            self.assertEqual(nav_count, 1)

    def test_optimize_compresses_cache_and_deduplicates_quote_lines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database.db"
            raw = root / "raw"
            migrate_database(database)
            current = datetime(2026, 7, 17, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
            current_ms = int(current.timestamp() * 1000)
            body = b'{"history":[1,2,3,4,5]}' * 2000
            quote_line = 'var hq_str_test="test,1,1";'
            with sqlite3.connect(database) as conn:
                conn.execute(
                    "INSERT INTO response_cache VALUES (?, ?, ?, ?, ?, ?)",
                    ("large", "https://example.com/large", 200, "application/json", body, current_ms),
                )
                conn.execute(
                    """
                    INSERT INTO market_quote_snapshots(
                      symbol, bucket_at, captured_at, quote_time, market_state, source,
                      price, previous_close, change_percent, validation_status,
                      validation_message, raw_line, sanitized_line
                    ) VALUES (?, ?, ?, '', 'closed', 'upstream', 1, 1, 0, 'ok', '', ?, ?)
                    """,
                    ("test", current_ms, current_ms, quote_line, quote_line),
                )

            result = optimize_database(database, raw_dir=raw, now=current)

            with sqlite3.connect(database) as conn:
                stored_body = bytes(
                    conn.execute("SELECT body FROM response_cache WHERE cache_key = 'large'").fetchone()[0]
                )
                stored_raw_line = conn.execute(
                    "SELECT raw_line FROM market_quote_snapshots WHERE symbol = 'test'"
                ).fetchone()[0]
            self.assertTrue(stored_body.startswith(CACHE_BODY_COMPRESSION_MAGIC))
            self.assertEqual(decode_cache_body(stored_body), body)
            self.assertEqual(stored_raw_line, "")
            self.assertEqual(result["compressedResponseCacheRows"], 1)
            self.assertGreater(result["compressedResponseCacheBytesSaved"], 0)
            self.assertEqual(result["deduplicatedQuoteSnapshotRows"], 1)
            self.assertEqual(result["deduplicatedQuoteSnapshotBytes"], len(quote_line))

    def test_compression_does_not_hold_a_write_lock_or_overwrite_a_concurrent_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'maintenance.db'
            self.assertTrue(database.is_relative_to(Path(tempfile.gettempdir())))
            migrate_database(database)
            now = datetime(2026, 10, 3, tzinfo=ZoneInfo('Asia/Shanghai'))
            body = b'old' * 10000
            with sqlite3.connect(database) as conn:
                conn.execute('INSERT INTO response_cache VALUES (?,?,?,?,?,?)',
                             ('key', 'url', 200, 'text/plain', body, int(now.timestamp() * 1000)))

            def compress(value):
                with sqlite3.connect(database, timeout=0.05) as other:
                    other.execute("UPDATE response_cache SET body=? WHERE cache_key='key'", (b'refreshed',))
                return encode_cache_body(value)

            with patch('backend.db_admin.encode_cache_body', side_effect=compress):
                result = optimize_database(database, raw_dir=Path(directory) / 'raw', now=now)
            with sqlite3.connect(database) as conn:
                self.assertEqual(conn.execute('SELECT body FROM response_cache').fetchone()[0], b'refreshed')
            self.assertEqual(result['compressedResponseCacheRows'], 0)

    def test_raw_response_pruning_preserves_recent_and_unknown_directories(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            raw = Path(directory)
            old = raw / "20260701"
            recent = raw / "20260716"
            unknown = raw / "manual"
            for path in (old, recent, unknown):
                path.mkdir()
                (path / "response.txt").write_text("data", encoding="utf-8")
            result = prune_raw_responses(
                raw,
                retention_days=7,
                now=datetime(2026, 7, 17, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            )
            self.assertEqual(result["removedDirectories"], 1)
            self.assertFalse(old.exists())
            self.assertTrue(recent.exists())
            self.assertTrue(unknown.exists())


if __name__ == "__main__":
    unittest.main()
