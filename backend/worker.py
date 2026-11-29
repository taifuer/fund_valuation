from __future__ import annotations

from .long_history import refresh as refresh_long_history, refresh_monthly_archives
from .daily_archive import refresh as refresh_daily_archive

import argparse
import math
import os
import signal
import socket
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar
from zoneinfo import ZoneInfo

from .db_admin import ensure_recent_backup, optimize_database, positive_int_env
from .storage import DB_PATH
from .observability import run_task
from .valuation_quality import valuation_quality_report
from .return_summaries import publish_return_summaries
from .server import (
    BACKGROUND_REFRESH_INTERVAL_SECONDS,
    FUND_HOLDINGS_REFRESH_INTERVAL_SECONDS,
    MAX_SINA_SYMBOLS_PER_REQUEST,
    app,
    background_refresh_state_snapshot,
    build_dashboard_payload,
    build_data_health_payload,
    claim_background_job,
    ensure_storage,
    ensure_market_calendar_seeded,
    mark_background_refresh,
    now_ms,
    prewarm_fund_nav_cache,
    prewarm_purchase_status_cache,
    prewarm_response_cache,
    publish_dashboard_snapshot,
    publish_public_status_snapshot,
    prune_in_memory_caches,
    quote_group_refresh_interval,
    quote_symbol_groups,
    refresh_configured_fund_history,
    refresh_configured_fx_history,
    refresh_configured_market_history,
    refresh_fund_profiles,
    refresh_fund_estimate_snapshots,
    refresh_fund_valuation_histories,
    refresh_latest_fund_history,
    refresh_latest_fund_holdings,
    repair_stored_holding_identities,
    store_dashboard_snapshot,
    release_background_job,
)

T = TypeVar('T')


def coordinate_worker(action: Callable[[], T], stop_event: threading.Event | None = None) -> T | None:
    """A contended lease/heartbeat must not terminate the refresh process."""
    for attempt in range(3):
        try:
            return action()
        except sqlite3.OperationalError as exc:
            code = getattr(exc, 'sqlite_errorcode', 0) & 0xff
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and str(exc) not in (
                'database is locked', 'database table is locked',
            ):
                raise
            if attempt == 2:
                print(f'Worker coordination deferred after SQLite contention: {exc}', flush=True)
                return None
            delay = 0.1 * (2 ** attempt)
            if stop_event is not None:
                if stop_event.wait(delay):
                    return None
            else:
                time.sleep(delay)


def latest_fund_history_refresh_delay(now: datetime | None = None) -> int:
    current = (now or datetime.now(ZoneInfo("Asia/Shanghai"))).astimezone(ZoneInfo("Asia/Shanghai"))
    window_start = current.replace(hour=16, minute=0, second=0, microsecond=0)
    window_end = current.replace(hour=23, minute=30, second=0, microsecond=0)
    if current < window_start:
        return min(2 * 60 * 60, max(math.ceil((window_start - current).total_seconds()), 1))
    if current < window_end:
        return min(30 * 60, max(math.ceil((window_end - current).total_seconds()), 1))
    return 2 * 60 * 60


def public_data_health(payload: dict) -> dict:
    result = {key: payload[key] for key in ('status', 'updatedAt')}
    for group in ('upstream', 'fundHistory', 'marketHistory', 'backgroundRefresh'):
        result[group] = {key: value for key, value in payload.get(group, {}).items()
                         if key in {'total', 'missing', 'stale', 'errorCount', 'staleCount', 'fallbackCount',
                                    'lastRunAt', 'lastSuccessAt', 'lastErrorAt', 'latestDate'}}
    return result


def publish_data_health() -> None:
    payload = build_data_health_payload()
    store_dashboard_snapshot(payload, 'data-health-worker')
    store_dashboard_snapshot(public_data_health(payload), 'data-health-public')


class CoalescingMaintenanceQueue:
    def __init__(self, handler: Callable[[set[str]], None]) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self._pending: set[str] = set()
        self._thread: threading.Thread | None = None

    def submit(self, flags: set[str]) -> None:
        if not flags:
            return
        with self._lock:
            self._pending.update(flags)
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._drain,
                daemon=True,
                name="fund-maintenance",
            )
            self._thread.start()

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    self._thread = None
                    return
                flags = set(self._pending)
                self._pending.clear()
            try:
                self._handler(flags)
            except Exception as exc:
                print(f"Maintenance queue error: {exc}", flush=True)

    def join(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                thread = self._thread
            if thread is None:
                return True
            thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
            if deadline is not None and thread.is_alive() and time.monotonic() >= deadline:
                return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Fund valuation data refresh worker")
    parser.add_argument("--once", action="store_true", help="Run one refresh cycle and exit")
    parser.add_argument(
        "--interval",
        type=int,
        default=BACKGROUND_REFRESH_INTERVAL_SECONDS,
        help="Seconds between refresh attempts",
    )
    args = parser.parse_args()

    ensure_storage()
    seeded_year = datetime.now(ZoneInfo("Asia/Shanghai")).year
    initialized = False
    owner = f"worker:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    maintenance_interval = max(args.interval, 15 * 60)
    print(f"Refresh worker started: owner={owner}, tick=60s", flush=True)

    due = {
        "cash_quotes": 0.0,
        "continuous_quotes": 0.0,
        "fund_nav": 0.0,
        "fund_history_latest": 0.0,
        "fund_history_full": 0.0,
        "fund_holdings": 0.0,
        "fund_profiles": 0.0,
        "fund_purchase": 0.0,
        "market_history": 0.0,
        "long_history": 0.0,
        "monthly_archives": 0.0,
        "daily_archive": 0.0,
        "fx_history": 0.0,
        "valuation_history": 0.0,
        "backup": 0.0,
        "cleanup": 0.0,
        "valuation_quality": 0.0,
        "public_status": 0.0,
        "fund_estimates": 0.0,
    }

    def refresh_quotes(symbols: list[str], currencies: list[str]) -> None:
        for offset in range(0, len(symbols), MAX_SINA_SYMBOLS_PER_REQUEST):
            chunk = symbols[offset:offset + MAX_SINA_SYMBOLS_PER_REQUEST]
            build_dashboard_payload(chunk, currencies if offset == 0 else [], "", allow_upstream=True)

    stop_event = threading.Event()

    def request_stop(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def run_maintenance(flags: set[str]) -> None:
        tasks: list[str] = []
        errors: list[str] = []
        started = time.monotonic()
        def due_task(name: str) -> bool:
            if name not in flags or stop_event.is_set():
                return False
            state = background_refresh_state_snapshot()
            return state.get('owner') == owner and state.get('leaseUntil', 0) > now_ms()
        with app.app_context():
            if due_task("fund_history_latest"):
                try:
                    result = run_task("fund_history_latest", refresh_latest_fund_history)
                    tasks.append(
                        f"fund-history-latest:{result['updated']}/{result['checked']}"
                        f" failed:{result['failed']}"
                    )
                    errors.extend(f"fund-history-latest: {error}" for error in result["errors"])
                    if result["updated"] and not stop_event.is_set():
                        estimate_result = run_task("fund_estimates", refresh_fund_estimate_snapshots)
                        tasks.append(f"fund-estimates:{estimate_result['funds']}")
                except Exception as exc:
                    errors.append(f"fund-history-latest: {exc}")
            if due_task("fund_nav"):
                try:
                    prewarm_fund_nav_cache()
                    tasks.append("fund-nav")
                except Exception as exc:
                    errors.append(f"fund-nav: {exc}")
            if due_task("market_history"):
                try:
                    errors.extend(run_task("market_history", refresh_configured_market_history))
                    tasks.append("market-history")
                except Exception as exc:
                    errors.append(f"market-history: {exc}")
            if due_task("long_history"):
                try:
                    result = run_task("long_history", refresh_long_history)
                    errors.extend(result["errors"])
                    tasks.append(f"long-history:{result['checked']}")
                except Exception as exc:
                    errors.append(f"long-history: {exc}")
            if due_task("daily_archive"):
                try:
                    result = run_task("daily_archive", refresh_daily_archive)
                    errors.extend(result["errors"])
                    tasks.append(f"daily-archive:{result['inserted']}")
                except Exception as exc:
                    errors.append(f"daily-archive: {exc}")
            if due_task("monthly_archives"):
                try:
                    result = run_task('monthly_archives', refresh_monthly_archives)
                    tasks.append(f"monthly-archives:{result['checked']}")
                    errors.extend(result['errors'])
                except Exception as exc:
                    errors.append(f'monthly-archives: {exc}')
            if due_task("fx_history"):
                try:
                    rows = run_task("fx_history", refresh_configured_fx_history)
                    tasks.append(f"fx-history:{rows}")
                except Exception as exc:
                    errors.append(f"fx-history: {exc}")
            if due_task("fund_purchase"):
                try:
                    run_task("fund_purchase", prewarm_purchase_status_cache)
                    tasks.append("fund-purchase")
                except Exception as exc:
                    errors.append(f"fund-purchase: {exc}")
            if due_task("fund_holdings"):
                try:
                    result = run_task("fund_holdings", refresh_latest_fund_holdings)
                    tasks.append(f"fund-holdings:{result['updated']}/{result['checked']}")
                    errors.extend(f"fund-holdings: {error}" for error in result["errors"])
                    if result.get("changedCodes") and not stop_event.is_set():
                        profile_result = run_task("fund_profiles", refresh_fund_profiles, result["changedCodes"], force_refresh=True)
                        tasks.append(f"fund-profiles:{profile_result['updated']}/{profile_result['checked']}")
                        errors.extend(f"fund-profiles: {error}" for error in profile_result["errors"])
                except Exception as exc:
                    errors.append(f"fund-holdings: {exc}")
            if due_task("fund_profiles"):
                try:
                    result = run_task("fund_profiles", refresh_fund_profiles)
                    tasks.append(f"fund-profiles:{result['updated']}/{result['checked']}")
                    errors.extend(f"fund-profiles: {error}" for error in result["errors"])
                except Exception as exc:
                    errors.append(f"fund-profiles: {exc}")
            if due_task("fund_history_full"):
                try:
                    errors.extend(run_task("fund_history_full", refresh_configured_fund_history))
                    prewarm_response_cache()
                    tasks.append("fund-history-full")
                except Exception as exc:
                    errors.append(f"fund-history-full: {exc}")
            if due_task("valuation_history"):
                try:
                    result = run_task("valuation_history", refresh_fund_valuation_histories)
                    tasks.append(
                        f"valuation-history:{result['updated']}/{result['checked']}"
                        f" failed:{result['failed']}"
                    )
                    errors.extend(f"valuation-history: {error}" for error in result["errors"])
                except Exception as exc:
                    errors.append(f"valuation-history: {exc}")
            if due_task("backup") and os.environ.get("FUND_VALUATION_AUTO_BACKUP", "0") == "1":
                try:
                    configured_backup_dir = os.environ.get("FUND_VALUATION_BACKUP_DIR", "").strip()
                    backup = run_task("backup", ensure_recent_backup,
                        DB_PATH,
                        backup_dir=Path(configured_backup_dir) if configured_backup_dir else None,
                        interval_hours=int(os.environ.get("FUND_VALUATION_BACKUP_INTERVAL_HOURS", "24")),
                        retention_days=int(os.environ.get("FUND_VALUATION_BACKUP_RETENTION_DAYS", "7")),
                        max_files=positive_int_env("FUND_VALUATION_BACKUP_MAX_FILES", 1),
                    )
                    if backup:
                        tasks.append("backup")
                except Exception as exc:
                    errors.append(f"backup: {exc}")
            if due_task("cleanup"):
                try:
                    run_task("cleanup", optimize_database,
                        DB_PATH,
                        response_cache_retention_days=positive_int_env("FUND_VALUATION_RESPONSE_CACHE_RETENTION_DAYS", 14),
                        snapshot_retention_days=positive_int_env("FUND_VALUATION_SNAPSHOT_RETENTION_DAYS", 7),
                        raw_retention_days=positive_int_env("FUND_VALUATION_RAW_RETENTION_DAYS", 7),
                    )
                    tasks.append("cleanup")
                except Exception as exc:
                    errors.append(f"cleanup: {exc}")
            if due_task("valuation_quality"):
                try:
                    report = run_task("valuation_quality", valuation_quality_report, DB_PATH)
                    store_dashboard_snapshot(report, "valuation-quality")
                    tasks.append("valuation-quality")
                except Exception as exc:
                    errors.append(f"valuation-quality: {exc}")
            updates = {
                "lastRunAt": now_ms(),
            }
            if errors:
                updates.update({"lastErrorAt": now_ms(), "lastError": "; ".join(errors[:5])[:480]})
            else:
                updates.update({"lastSuccessAt": now_ms(), "lastError": ""})
            if tasks or errors:
                coordinate_worker(lambda: mark_background_refresh(owner, increment=True, **updates), stop_event)
        elapsed = time.monotonic() - started
        if tasks:
            print(f"Maintenance tasks {','.join(tasks)} completed in {elapsed:.1f}s", flush=True)
        if errors:
            print(f"Maintenance errors: {'; '.join(errors[:5])}", flush=True)

    maintenance_queue = CoalescingMaintenanceQueue(run_maintenance)

    with app.app_context():
        try:
            while not stop_event.is_set():
                started = time.monotonic()
                acquired = coordinate_worker(lambda: claim_background_job(owner, lease_seconds=180), stop_event)
                if acquired and not initialized:
                    repair_stored_holding_identities()
                    run_task('return_summaries', publish_return_summaries, limit=200)
                    initialized = True
                year = datetime.now(ZoneInfo("Asia/Shanghai")).year
                if acquired and seeded_year != year:
                    ensure_market_calendar_seeded()
                    seeded_year = year
                tasks: list[str] = []
                errors: list[str] = []
                current = time.monotonic()
                cash_symbols, continuous_symbols = quote_symbol_groups()
                cash_interval = quote_group_refresh_interval(cash_symbols)
                continuous_interval = quote_group_refresh_interval(continuous_symbols)
                quotes_refreshed = False
                if acquired and current >= due["cash_quotes"]:
                    try:
                        run_task("cash_quotes", refresh_quotes, cash_symbols, [])
                        tasks.append("cash-quotes")
                        quotes_refreshed = True
                    except Exception as exc:
                        errors.append(f"cash-quotes: {exc}")
                    due["cash_quotes"] = current + cash_interval
                if acquired and current >= due["continuous_quotes"]:
                    try:
                        run_task("continuous_quotes", refresh_quotes, continuous_symbols, ["EUR", "HKD", "JPY", "KRW", "USD"])
                        tasks.append("continuous-quotes")
                        quotes_refreshed = True
                    except Exception as exc:
                        errors.append(f"continuous-quotes: {exc}")
                    due["continuous_quotes"] = current + continuous_interval
                if acquired and quotes_refreshed:
                    dashboard_payload = None
                    try:
                        dashboard_payload = run_task("dashboard_snapshot", publish_dashboard_snapshot)
                        tasks.append("dashboard-snapshot")
                    except Exception as exc:
                        errors.append(f"dashboard-snapshot: {exc}")
                    try:
                        if dashboard_payload is None:
                            raise RuntimeError("dashboard snapshot unavailable")
                        if current >= due['fund_estimates']:
                            estimate_result = run_task("fund_estimates", refresh_fund_estimate_snapshots, dashboard_payload)
                            tasks.append(f"fund-estimates:{estimate_result['funds']}")
                            due['fund_estimates'] = current + (60 if cash_interval <= 300 else 300)
                    except Exception as exc:
                        errors.append(f"fund-estimates: {exc}")
                if acquired and current >= due['public_status']:
                    try:
                        run_task('public_status', publish_public_status_snapshot)
                        publish_data_health()
                        tasks.append('public-status')
                    except Exception as exc:
                        errors.append(f'public-status: {exc}')
                    due['public_status'] = current + 5 * 60
                if acquired:
                    try:
                        result = run_task('return_summaries', publish_return_summaries, limit=20)
                        errors.extend(result['errors'])
                    except Exception as exc:
                        errors.append(f'return-summaries: {exc}')
                maintenance_flags: set[str] = set()
                if acquired:
                    maintenance_intervals = {
                        "fund_nav": 15 * 60 if cash_interval <= 5 * 60 else 60 * 60,
                        "fund_history_full": 24 * 60 * 60,
                        "fund_holdings": FUND_HOLDINGS_REFRESH_INTERVAL_SECONDS,
                        "fund_profiles": 7 * 24 * 60 * 60,
                        "fund_purchase": 6 * 60 * 60,
                        "market_history": max(maintenance_interval, 30 * 60),
                        "daily_archive": 30 * 60,
                        "long_history": 30 * 60,
                        "monthly_archives": 24 * 60 * 60,
                        "fx_history": 24 * 60 * 60,
                        "valuation_history": 24 * 60 * 60,
                        "backup": 60 * 60,
                        "cleanup": 24 * 60 * 60,
                        "valuation_quality": 7 * 24 * 60 * 60,
                    }
                    if current >= due["fund_history_latest"]:
                        maintenance_flags.add("fund_history_latest")
                        due["fund_history_latest"] = current + latest_fund_history_refresh_delay()
                    for name, interval in maintenance_intervals.items():
                        if current >= due[name]:
                            maintenance_flags.add(name)
                            due[name] = current + interval
                    maintenance_queue.submit(maintenance_flags)
                prune_in_memory_caches()
                elapsed = time.monotonic() - started
                if acquired and tasks:
                    updates = {"lastRunAt": now_ms()}
                    if errors:
                        updates.update({"lastErrorAt": now_ms(), "lastError": "; ".join(errors[:5])[:480]})
                    else:
                        updates.update({"lastSuccessAt": now_ms(), "lastError": ""})
                    coordinate_worker(lambda: mark_background_refresh(owner, increment=True, **updates), stop_event)
                    print(f"Worker tasks {','.join(tasks)} completed in {elapsed:.1f}s", flush=True)
                    if errors:
                        print(f"Worker errors: {'; '.join(errors[:5])}", flush=True)
                else:
                    if not acquired:
                        print("Refresh tick skipped: another worker owns the lease", flush=True)
                if args.once:
                    maintenance_queue.join()
                    return
                stop_event.wait(max(60 - elapsed, 1))
        except KeyboardInterrupt:
            print("Refresh worker stopped", flush=True)
        finally:
            stop_event.set()
            if maintenance_queue.join(timeout=45):
                coordinate_worker(lambda: release_background_job(owner))
            else:
                print("Maintenance still stopping; retaining lease until expiry", flush=True)


if __name__ == "__main__":
    main()
