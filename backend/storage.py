from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import os
import zlib
from typing import Any


ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("FUND_VALUATION_DATA_DIR", ROOT_DIR / "data"))
DB_PATH = DATA_DIR / "fund_valuation.db"
RAW_DIR = DATA_DIR / "raw"
SCHEMA_VERSION = 19
CACHE_BODY_COMPRESSION_MAGIC = b"\x00FVCZ1"
CACHE_BODY_COMPRESSION_MIN_BYTES = 16 * 1024


MIGRATIONS: dict[int, str] = {
    1: """
        CREATE TABLE IF NOT EXISTS response_cache (
          cache_key TEXT PRIMARY KEY, url TEXT NOT NULL, status INTEGER NOT NULL,
          content_type TEXT NOT NULL, body BLOB NOT NULL, fetched_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS fund_nav_history (
          code TEXT NOT NULL, date TEXT NOT NULL, nav REAL NOT NULL,
          change_percent REAL NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (code, date)
        );
        CREATE TABLE IF NOT EXISTS fund_purchase_status (
          code TEXT PRIMARY KEY, name TEXT NOT NULL, fund_type TEXT NOT NULL,
          nav_date TEXT NOT NULL, purchase_status TEXT NOT NULL, redeem_status TEXT NOT NULL,
          next_open_date TEXT NOT NULL, min_purchase TEXT NOT NULL, daily_limit TEXT NOT NULL,
          fee_rate TEXT NOT NULL, fetched_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS fund_holdings (
          code TEXT NOT NULL, report_date TEXT NOT NULL, rank INTEGER NOT NULL,
          stock_code TEXT NOT NULL, stock_name TEXT NOT NULL, weight REAL NOT NULL,
          market TEXT NOT NULL, sina_symbol TEXT NOT NULL, currency TEXT NOT NULL,
          fetched_at INTEGER NOT NULL, PRIMARY KEY (code, report_date, rank)
        );
        CREATE TABLE IF NOT EXISTS market_history (
          source TEXT NOT NULL, symbol TEXT NOT NULL, date TEXT NOT NULL,
          close REAL NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (source, symbol, date)
        );
        CREATE TABLE IF NOT EXISTS stock_daily_history (
          sina_symbol TEXT NOT NULL, date TEXT NOT NULL, close REAL NOT NULL,
          change_percent REAL NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (sina_symbol, date)
        );
        CREATE TABLE IF NOT EXISTS fx_daily_history (
          currency TEXT NOT NULL, date TEXT NOT NULL, rate REAL NOT NULL,
          change_percent REAL NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (currency, date)
        );
        CREATE TABLE IF NOT EXISTS market_calendar (
          market TEXT NOT NULL, date TEXT NOT NULL, status TEXT NOT NULL,
          sessions TEXT NOT NULL, timezone TEXT NOT NULL, source TEXT NOT NULL,
          fetched_at INTEGER NOT NULL, PRIMARY KEY (market, date)
        );
        CREATE TABLE IF NOT EXISTS background_jobs (
          name TEXT PRIMARY KEY, owner TEXT NOT NULL, lease_until INTEGER NOT NULL,
          last_run_at INTEGER NOT NULL, last_success_at INTEGER NOT NULL,
          last_error_at INTEGER NOT NULL, last_error TEXT NOT NULL, run_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS market_quote_snapshots (
          symbol TEXT NOT NULL, bucket_at INTEGER NOT NULL, captured_at INTEGER NOT NULL,
          quote_time TEXT NOT NULL, market_state TEXT NOT NULL, source TEXT NOT NULL,
          price REAL, previous_close REAL, change_percent REAL,
          validation_status TEXT NOT NULL, validation_message TEXT NOT NULL,
          raw_line TEXT NOT NULL, sanitized_line TEXT NOT NULL,
          PRIMARY KEY (symbol, bucket_at)
        );
        CREATE INDEX IF NOT EXISTS idx_market_quote_snapshots_captured
          ON market_quote_snapshots(captured_at);
    """,
    2: """
        CREATE INDEX IF NOT EXISTS idx_response_cache_fetched
          ON response_cache(fetched_at);
        CREATE INDEX IF NOT EXISTS idx_fund_nav_history_fetched
          ON fund_nav_history(fetched_at);
        CREATE INDEX IF NOT EXISTS idx_market_history_fetched
          ON market_history(fetched_at);
        CREATE INDEX IF NOT EXISTS idx_stock_daily_history_fetched
          ON stock_daily_history(fetched_at);
        CREATE INDEX IF NOT EXISTS idx_fx_daily_history_fetched
          ON fx_daily_history(fetched_at);
    """,
    3: """
        CREATE TABLE IF NOT EXISTS dashboard_snapshots (
          name TEXT PRIMARY KEY,
          payload TEXT NOT NULL,
          generated_at INTEGER NOT NULL
        );
    """,
    4: """
        SELECT 1;
    """,
    5: """
        CREATE TABLE IF NOT EXISTS fund_profiles (
          code TEXT PRIMARY KEY,
          inception_date TEXT NOT NULL,
          asset_scale TEXT NOT NULL,
          scale_date TEXT NOT NULL,
          management_fee TEXT NOT NULL,
          custodian_fee TEXT NOT NULL,
          sales_service_fee TEXT NOT NULL,
          fetched_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fund_profiles_fetched
          ON fund_profiles(fetched_at);
    """,
    6: """
        CREATE TABLE IF NOT EXISTS fund_estimate_snapshots (
          code TEXT NOT NULL,
          target_date TEXT NOT NULL,
          estimate_kind TEXT NOT NULL,
          model_version TEXT NOT NULL,
          base_nav_date TEXT NOT NULL,
          base_nav REAL NOT NULL,
          estimated_nav REAL NOT NULL,
          raw_change REAL NOT NULL,
          estimated_change REAL NOT NULL,
          cumulative_change REAL NOT NULL,
          coverage REAL NOT NULL,
          benchmark_source TEXT NOT NULL,
          benchmark_symbol TEXT NOT NULL,
          phase TEXT NOT NULL,
          complete INTEGER NOT NULL,
          as_of INTEGER NOT NULL,
          actual_nav REAL,
          actual_change REAL,
          error REAL,
          PRIMARY KEY (code, target_date, estimate_kind, model_version)
        );
        CREATE INDEX IF NOT EXISTS idx_fund_estimate_snapshots_actual
          ON fund_estimate_snapshots(code, actual_nav, target_date);
        CREATE INDEX IF NOT EXISTS idx_fund_estimate_snapshots_as_of
          ON fund_estimate_snapshots(as_of);
    """,
    7: """
        SELECT 1;
    """,
    8: """
        DROP INDEX IF EXISTS idx_fund_nav_history_fetched;
        DROP INDEX IF EXISTS idx_market_history_fetched;
        DROP INDEX IF EXISTS idx_stock_daily_history_fetched;
        DROP INDEX IF EXISTS idx_fx_daily_history_fetched;
    """,
    9: """
        DROP TABLE IF EXISTS fund_estimate_backtest;
        DROP TABLE IF EXISTS fund_backtest_summaries;
    """,
    10: """
        SELECT 1;
    """,
    11: """
        SELECT 1;
    """,
    12: """
        CREATE TABLE IF NOT EXISTS fund_nav_history (
          code TEXT NOT NULL, date TEXT NOT NULL, nav REAL NOT NULL,
          change_percent REAL, fetched_at INTEGER NOT NULL, PRIMARY KEY (code, date)
        );
        ALTER TABLE fund_nav_history RENAME TO fund_nav_history_v11;
        CREATE TABLE fund_nav_history (
          code TEXT NOT NULL, date TEXT NOT NULL, nav REAL NOT NULL,
          change_percent REAL, fetched_at INTEGER NOT NULL, PRIMARY KEY (code, date)
        );
        INSERT INTO fund_nav_history SELECT * FROM fund_nav_history_v11;
        DROP TABLE fund_nav_history_v11;
        UPDATE fund_nav_history AS current SET change_percent = NULL
        WHERE change_percent = 0 AND ABS(nav / (
          SELECT previous.nav FROM fund_nav_history AS previous
          WHERE previous.code = current.code AND previous.date < current.date
          ORDER BY previous.date DESC LIMIT 1
        ) - 1) > 0.0002;
        CREATE TABLE IF NOT EXISTS fund_nav_details (
          code TEXT NOT NULL, date TEXT NOT NULL, accumulated_nav REAL,
          change_source TEXT NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (code, date)
        );
        CREATE TABLE IF NOT EXISTS market_adjustment_factors (
          symbol TEXT NOT NULL, date TEXT NOT NULL, factor REAL NOT NULL,
          shares REAL NOT NULL, cash REAL NOT NULL, source TEXT NOT NULL,
          fetched_at INTEGER NOT NULL, PRIMARY KEY (symbol, date)
        );
        CREATE TABLE IF NOT EXISTS fund_disclosure_metadata (
          code TEXT NOT NULL, report_date TEXT NOT NULL,
          equity_weight REAL, holdings_count INTEGER, holdings_weight REAL,
          source_url TEXT NOT NULL DEFAULT '', revision TEXT NOT NULL DEFAULT '',
          checked_at INTEGER NOT NULL, PRIMARY KEY (code, report_date)
        );
    """,
    13: """
        CREATE TABLE IF NOT EXISTS stock_price_basis (
          sina_symbol TEXT NOT NULL, date TEXT NOT NULL, basis TEXT NOT NULL,
          source TEXT NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (sina_symbol, date)
        );
        CREATE TABLE IF NOT EXISTS worker_task_status (
          name TEXT PRIMARY KEY, started_at INTEGER NOT NULL DEFAULT 0,
          finished_at INTEGER NOT NULL DEFAULT 0, success_at INTEGER NOT NULL DEFAULT 0,
          error_at INTEGER NOT NULL DEFAULT 0, duration_ms REAL NOT NULL DEFAULT 0,
          run_count INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
        );
    """,
    14: """
        CREATE TABLE IF NOT EXISTS long_market_history (
          asset_id TEXT NOT NULL, period TEXT NOT NULL, date TEXT NOT NULL,
          close REAL NOT NULL, source TEXT NOT NULL, source_url TEXT NOT NULL,
          fetched_at INTEGER NOT NULL, month_complete INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(asset_id, period)
        );
        CREATE TABLE IF NOT EXISTS long_history_sync (
          asset_id TEXT PRIMARY KEY, checked_at INTEGER NOT NULL,
          success_at INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
        );
    """,
    15: """
        CREATE TABLE IF NOT EXISTS market_history_backfill (
          source TEXT NOT NULL, symbol TEXT NOT NULL,
          oldest_date TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,
          source_url TEXT NOT NULL DEFAULT '', checked_at INTEGER NOT NULL,
          next_check_at INTEGER NOT NULL, error TEXT NOT NULL DEFAULT '',
          PRIMARY KEY(source, symbol)
        );
    """,
    16: """
        CREATE TABLE IF NOT EXISTS market_history_sync (
          source TEXT NOT NULL, symbol TEXT NOT NULL,
          checked_at INTEGER NOT NULL, success_at INTEGER NOT NULL DEFAULT 0,
          next_check_at INTEGER NOT NULL, failures INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL, latest_date TEXT NOT NULL, expected_date TEXT NOT NULL,
          rows_written INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
          PRIMARY KEY (source, symbol)
        );
        CREATE TABLE IF NOT EXISTS index_history_provenance (
          symbol TEXT NOT NULL, date TEXT NOT NULL, provider TEXT NOT NULL, source_url TEXT NOT NULL,
          PRIMARY KEY (symbol, date)
        );
    """,
    17: """
        CREATE TABLE IF NOT EXISTS fund_nav_details (
          code TEXT NOT NULL, date TEXT NOT NULL, accumulated_nav REAL,
          change_source TEXT NOT NULL, fetched_at INTEGER NOT NULL,
          PRIMARY KEY (code, date)
        );
        CREATE TABLE IF NOT EXISTS market_adjustment_factors (
          symbol TEXT NOT NULL, date TEXT NOT NULL, factor REAL NOT NULL,
          shares REAL NOT NULL, cash REAL NOT NULL, source TEXT NOT NULL,
          fetched_at INTEGER NOT NULL, PRIMARY KEY (symbol, date)
        );
        CREATE TABLE IF NOT EXISTS fund_disclosure_metadata (
          code TEXT NOT NULL, report_date TEXT NOT NULL,
          equity_weight REAL, holdings_count INTEGER, holdings_weight REAL,
          source_url TEXT NOT NULL DEFAULT '', revision TEXT NOT NULL DEFAULT '',
          checked_at INTEGER NOT NULL, PRIMARY KEY (code, report_date)
        );
    """,
    18: """
        CREATE TABLE IF NOT EXISTS return_summary_versions (
          kind TEXT NOT NULL, item TEXT NOT NULL, revision INTEGER NOT NULL,
          PRIMARY KEY(kind,item)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS return_summaries (
          kind TEXT NOT NULL, item TEXT NOT NULL, source_revision INTEGER NOT NULL,
          model_version INTEGER NOT NULL, payload BLOB NOT NULL, published_at INTEGER NOT NULL,
          PRIMARY KEY(kind,item)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS market_quote_latest (
          symbol TEXT PRIMARY KEY, bucket_at INTEGER NOT NULL, captured_at INTEGER NOT NULL,
          quote_time TEXT NOT NULL, market_state TEXT NOT NULL, source TEXT NOT NULL,
          price REAL, previous_close REAL, change_percent REAL,
          validation_status TEXT NOT NULL, validation_message TEXT NOT NULL,
          raw_line TEXT NOT NULL, sanitized_line TEXT NOT NULL
        );
    """,
    19: "",  # Add the optional allocation series below if not already present.
}


def encode_cache_body(body: bytes) -> bytes:
    if len(body) < CACHE_BODY_COMPRESSION_MIN_BYTES or body.startswith(CACHE_BODY_COMPRESSION_MAGIC):
        return body
    compressed = zlib.compress(body, level=6)
    encoded = CACHE_BODY_COMPRESSION_MAGIC + compressed
    return encoded if len(encoded) < len(body) else body


def decode_cache_body(body: bytes) -> bytes:
    if not body.startswith(CACHE_BODY_COMPRESSION_MAGIC):
        return body
    try:
        return zlib.decompress(body[len(CACHE_BODY_COMPRESSION_MAGIC):])
    except zlib.error as exc:
        raise ValueError("Invalid compressed response cache body") from exc


@contextmanager
def get_conn(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path or DB_PATH, timeout=5.0)) as conn, conn:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        yield conn


def execute_migration(conn: sqlite3.Connection, script: str) -> None:
    # executescript implicitly commits an open transaction. Keep trigger bodies
    # intact and let SQLite decide which semicolons terminate a statement.
    start = 0
    for end, char in enumerate(script, 1):
        if char == ";" and sqlite3.complete_statement(script[start:end]):
            conn.execute(script[start:end])
            start = end
    if script[start:].strip():
        conn.execute(script[start:])


def schema_version(path: Path | None = None) -> int:
    target = path or DB_PATH
    if not target.exists():
        return 0
    with sqlite3.connect(target) as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate_database(path: Path | None = None) -> int:
    target = path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target, timeout=10.0)) as conn, conn:
        conn.execute("PRAGMA busy_timeout = 10000")
        deadline = time.monotonic() + 10
        while True:
            try:
                conn.execute("PRAGMA journal_mode = WAL").fetchone()
                break
            except sqlite3.OperationalError as exc:
                if getattr(exc, 'sqlite_errorcode', 0) & 255 != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        if int(conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION:
            return SCHEMA_VERSION
        conn.execute("BEGIN IMMEDIATE")
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_VERSION:
            raise RuntimeError(f"Database schema {current} is newer than supported version {SCHEMA_VERSION}")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            script = MIGRATIONS.get(version)
            if script is None:
                raise RuntimeError(f"Missing database migration {version}")
            if version == 7:
                columns = {
                    str(row[1])
                    for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)").fetchall()
                }
                if "raw_change" not in columns:
                    script += "\nALTER TABLE fund_estimate_snapshots ADD COLUMN raw_change REAL NOT NULL DEFAULT 0;"
            if version == 10:
                columns = {
                    str(row[1])
                    for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)").fetchall()
                }
                audit_columns = {
                    "comparison_date": "TEXT NOT NULL DEFAULT ''",
                    "holding_report_date": "TEXT NOT NULL DEFAULT ''",
                    "estimate_model": "TEXT NOT NULL DEFAULT ''",
                    "holding_contribution": "REAL NOT NULL DEFAULT 0",
                    "residual_contribution": "REAL NOT NULL DEFAULT 0",
                    "calibration_contribution": "REAL NOT NULL DEFAULT 0",
                    "residual_weight": "REAL NOT NULL DEFAULT 0",
                    "priced_holding_count": "INTEGER NOT NULL DEFAULT 0",
                }
                for column, declaration in audit_columns.items():
                    if column not in columns:
                        script += f"\nALTER TABLE fund_estimate_snapshots ADD COLUMN {column} {declaration};"
            if version == 11:
                columns = {
                    str(row[1])
                    for row in conn.execute("PRAGMA table_info(fund_estimate_snapshots)").fetchall()
                }
                audit_columns = {
                    "input_signature": "TEXT NOT NULL DEFAULT ''",
                    "details_json": "TEXT NOT NULL DEFAULT '{}'",
                }
                for column, declaration in audit_columns.items():
                    if column not in columns:
                        script += f"\nALTER TABLE fund_estimate_snapshots ADD COLUMN {column} {declaration};"
            if version == 12 and conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'response_cache'").fetchone():
                script += "\nDELETE FROM response_cache WHERE cache_key LIKE 'api:fundreturns:%' OR cache_key LIKE 'api:marketreturns:%' OR cache_key LIKE 'api:overview:%';"
            if version == 17:
                # Some legacy development DBs report v12+ without its NAV schema.
                # Repair that variant without rewriting any deployed migration.
                columns = conn.execute('PRAGMA table_info(fund_nav_history)').fetchall()
                if any(row[1] == 'change_percent' and row[3] for row in columns):
                    script += """
                        ALTER TABLE fund_nav_history RENAME TO fund_nav_history_v16;
                        CREATE TABLE fund_nav_history (
                          code TEXT NOT NULL, date TEXT NOT NULL, nav REAL NOT NULL,
                          change_percent REAL, fetched_at INTEGER NOT NULL, PRIMARY KEY (code, date)
                        );
                        INSERT INTO fund_nav_history SELECT code,date,nav,change_percent,fetched_at FROM fund_nav_history_v16;
                        DROP TABLE fund_nav_history_v16;
                        UPDATE fund_nav_history AS current SET change_percent=NULL
                        WHERE change_percent=0 AND ABS(nav / (
                          SELECT previous.nav FROM fund_nav_history AS previous
                          WHERE previous.code=current.code AND previous.date<current.date
                          ORDER BY previous.date DESC LIMIT 1
                        ) - 1) > 0.0002;
                    """
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='response_cache'").fetchone():
                        script += "\nDELETE FROM response_cache WHERE cache_key LIKE 'api:fundreturns:%' OR cache_key LIKE 'api:marketreturns:%' OR cache_key LIKE 'api:overview:%';"
            if version == 18:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table, kind, key, columns in (
                    ('fund_nav_history', 'fund', 'code', ['nav', 'change_percent']),
                    ('fund_nav_details', 'fund', 'code', ['accumulated_nav']),
                    ('market_history', 'market', "source || ':' || {row}.symbol", ['close']),
                ):
                    if table not in tables:
                        continue
                    for event, row in [('INSERT', 'NEW'), ('UPDATE', 'NEW'), ('DELETE', 'OLD')]:
                        expression = f'{row}.{key}'.format(row=row)
                        when = ' WHEN ' + ' OR '.join(f'OLD.{column} IS NOT NEW.{column}' for column in columns) if event == 'UPDATE' else ''
                        script += f'''\nCREATE TRIGGER IF NOT EXISTS summary_{table}_{event.lower()} AFTER {event} ON {table}{when} BEGIN
                            INSERT INTO return_summary_versions VALUES ('{kind}',{expression},1)
                            ON CONFLICT(kind,item) DO UPDATE SET revision=revision+1; END;'''
                    expression = key.format(row=table)
                    script += f"\nINSERT OR IGNORE INTO return_summary_versions SELECT '{kind}',{expression},1 FROM {table} GROUP BY {expression};"
                if 'market_adjustment_factors' in tables:
                    for event, row in [('INSERT', 'NEW'), ('UPDATE', 'NEW'), ('DELETE', 'OLD')]:
                        when = ' WHEN OLD.factor IS NOT NEW.factor OR OLD.shares IS NOT NEW.shares OR OLD.cash IS NOT NEW.cash' if event == 'UPDATE' else ''
                        script += f'''\nCREATE TRIGGER IF NOT EXISTS summary_adjustments_{event.lower()} AFTER {event} ON market_adjustment_factors{when} BEGIN
                            UPDATE return_summary_versions SET revision=revision+1 WHERE kind='market'
                              AND substr(item,instr(item,':')+1)={row}.symbol; END;'''
                if 'market_quote_snapshots' in tables:
                    script += '''\nINSERT OR REPLACE INTO market_quote_latest
                        SELECT s.* FROM market_quote_snapshots s JOIN
                        (SELECT symbol,MAX(bucket_at) bucket_at FROM market_quote_snapshots GROUP BY symbol) latest
                        ON s.symbol=latest.symbol AND s.bucket_at=latest.bucket_at;'''
                    for event in ('INSERT', 'UPDATE'):
                        fields = ['symbol', 'bucket_at', 'captured_at', 'quote_time', 'market_state', 'source',
                                  'price', 'previous_close', 'change_percent', 'validation_status',
                                  'validation_message', 'raw_line', 'sanitized_line']
                        script += f'''\nCREATE TRIGGER IF NOT EXISTS latest_quotes_{event.lower()} AFTER {event} ON market_quote_snapshots BEGIN
                            INSERT INTO market_quote_latest VALUES ({','.join('NEW.' + field for field in fields)})
                            ON CONFLICT(symbol) DO UPDATE SET {','.join(field + '=excluded.' + field for field in fields[1:])}
                            WHERE excluded.bucket_at>=market_quote_latest.bucket_at; END;'''
            if version == 19:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(fund_disclosure_metadata)")}
                if "depositary_receipt_weight" not in columns:
                    script = "ALTER TABLE fund_disclosure_metadata ADD COLUMN depositary_receipt_weight REAL;"
            execute_migration(conn, script)
            conn.execute(f"PRAGMA user_version = {version}")
    return SCHEMA_VERSION


def ensure_storage() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    migrate_database()


def database_status(path: Path | None = None) -> dict[str, Any]:
    target = path or DB_PATH
    if not target.exists():
        return {"path": str(target), "exists": False, "schemaVersion": 0, "integrity": "missing", "sizeBytes": 0}
    with sqlite3.connect(target) as conn:
        integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        tables = int(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0])
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    return {
        "path": str(target),
        "exists": True,
        "schemaVersion": version,
        "supportedSchemaVersion": SCHEMA_VERSION,
        "integrity": integrity,
        "tableCount": tables,
        "sizeBytes": target.stat().st_size,
    }
