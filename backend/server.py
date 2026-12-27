from __future__ import annotations

import argparse
import ast
import hashlib
import gzip
import hmac
import html
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import sqlite3
import threading
import time
import uuid
import weakref
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import requests
from flask import Flask, Response, g, jsonify, request
from werkzeug.exceptions import Forbidden, HTTPException, TooManyRequests

from .config import (
    HOLIDAYS_FILE,
    load_holiday_years as _load_holidays_json,
    archived_market_return_items,
    configured_fund_codes as universe_fund_codes,
    configured_market_quote_symbols,
    configured_market_return_items as universe_market_return_items,
    configured_sina_symbols as universe_sina_symbols,
    configured_unsupported_quote_symbols as universe_unsupported_quote_symbols,
    default_fund_holdings as universe_fund_holdings,
    fund_benchmark as universe_fund_benchmark,
    fund_estimate_enabled as universe_fund_estimate_enabled,
    quote_supported_symbol as universe_quote_supported_symbol,
)
from .estimation import compounded_return, eligible_daily_sample, estimate_aligned_returns, select_calibration
from .fund_disclosures import depositary_receipt_weights, disclosure_history, disclosure_allocations
from .holding_identity import classify_holding_symbol
from .holding_prices import history_basis, holding_price_return
from .performance import (
    adjusted_market_rows, finite_number, fund_performance_rows,
    history_risk_metrics, parse_sina_adjustments, history_cutoff, daily_range_covered,
)
from .quotes import normalize_quote_text
from .us_equities import (
    BEIJING, EXTENDED_MAX_AGE, beijing_stamp, extended_session, is_close_print, is_core_print,
    is_us_equity, overnight_until, regular_print,
)
from .contracts import API_SCHEMA_VERSION, DASHBOARD_SCHEMA_VERSION, validate_dashboard_payload
from .observability import REQUEST_METRICS, log_event, task_run, worker_task_snapshot
from .security import configured_token, validate_security_configuration
from .snapshots import encode_payload, read_snapshot, read_fund_detail, publish_fund_details
from .return_summaries import read_return_summaries, publish_return_summaries
from .fx_history import fx_history_summary, latest_fx_history_date, store_ecb_reference_rates
from .data_coverage import historical_data_coverage, missing_holding_requests
from .storage import (
    DATA_DIR,
    DB_PATH,
    RAW_DIR,
    ROOT_DIR,
    SCHEMA_VERSION,
    decode_cache_body,
    encode_cache_body,
    ensure_storage as ensure_database_storage,
    get_conn,
)


DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
SLOW_REQUEST_LOG_MS = int(os.environ.get("FUND_VALUATION_SLOW_REQUEST_MS", "500"))

app = Flask(__name__)
_UPSTREAM_LOCKS: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
_UPSTREAM_LOCKS_GUARD = threading.Lock()
_RATE_LIMIT_BUCKETS: dict[str, deque[float]] = {}
_RATE_LIMIT_GUARD = threading.Lock()
_RESPONSE_CACHE: OrderedDict[str, tuple[float, int, str, bytes]] = OrderedDict()
_RESPONSE_CACHE_GUARD = threading.Lock()
RESPONSE_CACHE_MAX_ENTRIES = 512
RESPONSE_CACHE_MAX_BYTES = 16 * 1024 * 1024
RATE_LIMIT_MAX_BUCKETS = 4096
_FUND_HISTORY_REFRESHING: set[str] = set()
_FUND_HISTORY_REFRESH_GUARD = threading.Lock()
_FUND_PURCHASE_REFRESHING = False
_FUND_PURCHASE_REFRESH_GUARD = threading.Lock()
_FUND_PROFILE_REFRESHING: set[str] = set()
_FUND_PROFILE_REFRESH_GUARD = threading.Lock()
_UPSTREAM_HEALTH: dict[str, dict[str, Any]] = {}
_UPSTREAM_HEALTH_GUARD = threading.Lock()
_BACKGROUND_REFRESH_STATE: dict[str, Any] = {
    "started": False,
    "lastRunAt": 0,
    "lastSuccessAt": 0,
    "lastErrorAt": 0,
    "lastError": "",
    "runCount": 0,
}
_BACKGROUND_REFRESH_GUARD = threading.Lock()
_EASTMONEY_SESSION = requests.Session()
_EASTMONEY_SESSION.trust_env = False

FUND_CODE_RE = re.compile(r"^\d{6}$")
SINA_SYMBOL_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
MARKET_HISTORY_SYMBOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
CN_ETF_HISTORY_SYMBOL_RE = re.compile(r"^(?:sh5\d{5}|sz159\d{3})$")
MARKET_HISTORY_CORPORATE_ACTION_LOW_RATIO = 0.65
MARKET_HISTORY_CORPORATE_ACTION_HIGH_RATIO = 1 / MARKET_HISTORY_CORPORATE_ACTION_LOW_RATIO
MARKET_HISTORY_SOURCES = {
    "nikkei-index",
    "yahoo-index",
    "sina-cn",
    "sina-us",
    "sina-futures",
    "tencent-hk",
    "twse-official",
    "naver-korea",
    "coinmetrics-crypto",
}
MAX_FUND_CODES_PER_REQUEST = 50
MAX_SINA_SYMBOLS_PER_REQUEST = 160
MAX_MARKET_STATE_SYMBOLS_PER_REQUEST = 160
MAX_FUND_HISTORY_REFRESH_ROWS = 3000
FUND_HISTORY_AUTO_REFRESH_ROWS = 80
FUND_HISTORY_UPSTREAM_PAGE_SIZE = 80
HISTORY_AUTO_REFRESH_TTL_MS = 30 * 60 * 1000
FUND_PROFILE_REFRESH_TTL_SECONDS = 7 * 24 * 60 * 60
FUND_HOLDINGS_REFRESH_INTERVAL_SECONDS = 24 * 60 * 60
FUND_HOLDINGS_REFRESH_TTL_SECONDS = FUND_HOLDINGS_REFRESH_INTERVAL_SECONDS
FUND_HOLDINGS_REQUEST_DELAY_SECONDS = 0.25
FUND_HOLDINGS_MAX_AGE_DAYS = 200
MARKET_RETURNS_CACHE_TTL_SECONDS = 30 * 60
FUND_NAV_CACHE_TTL_SECONDS = 60
UPSTREAM_HEALTH_ISSUE_TTL_MS = int(os.environ.get("FUND_VALUATION_HEALTH_ISSUE_TTL_SECONDS", "3600")) * 1000
FX_HISTORY_COVERAGE_YEARS = int(os.environ.get("FUND_VALUATION_FX_HISTORY_YEARS", "6"))
BACKGROUND_REFRESH_INTERVAL_SECONDS = int(os.environ.get("FUND_VALUATION_REFRESH_INTERVAL", "900"))
QUOTE_SNAPSHOT_RETENTION_DAYS = int(os.environ.get("FUND_VALUATION_SNAPSHOT_RETENTION_DAYS", "30"))
BACKGROUND_JOB_NAME = "data-refresh"
FUND_HISTORY_SYNC_SNAPSHOT_NAME = "fund-history-sync-status"

FUND_HOLDINGS_TARGET_ETFS: dict[str, str] = {
    "017091": "159509",
}
CONFIGURED_FUND_PORTFOLIO_CODES = {"501312"}


def fund_management_enabled() -> bool:
    value = os.environ.get("FUND_VALUATION_ENABLE_FUND_MANAGEMENT", "0").strip().lower()
    return value not in {"0", "false", "no", "off"}


def fund_management_mode() -> str:
    if not fund_management_enabled():
        return "disabled"
    if configured_token("FUND_VALUATION_FUND_MANAGEMENT_TOKEN"):
        return "token"
    return "disabled"


def require_fund_management_access() -> None:
    mode = fund_management_mode()
    if mode == "disabled":
        raise Forbidden("Fund management is disabled; only configured funds are available")
    expected_token = configured_token("FUND_VALUATION_FUND_MANAGEMENT_TOKEN")
    provided_token = request.headers.get("X-Fund-Management-Token", "").strip()
    if not expected_token or not hmac.compare_digest(provided_token, expected_token):
        raise Forbidden("Fund management token is invalid")


RATE_LIMIT_RULES: dict[str, tuple[int, int]] = {
    "maintenance": (20, 60),
    "sina": (240, 60),
    "dashboard": (180, 60),
    "overview": (180, 60),
    "status": (120, 60),
    "meta": (120, 60),
    "datahealth": (120, 60),
    "diagnostics": (30, 60),
    "fund_management_auth": (10, 60),
    "marketstates": (240, 60),
    "fundnav": (120, 60),
    "fundholdings": (80, 60),
    "fundholdings_refresh": (10, 60),
    "fundvaluationbasis": (120, 60),
    "fundestimates": (120, 60),
    "fundhistory": (120, 60),
    "fundhistory_refresh": (10, 60),
    "fundreturns": (120, 60),
    "fundprofiles": (80, 60),
    "fundprofiles_refresh": (10, 60),
    "fundpurchase": (80, 60),
    "fundpurchase_refresh": (10, 60),
    "markethistory": (120, 60),
    "markethistory_refresh": (20, 60),
    "marketreturns": (120, 60),
}

FUND_ESTIMATE_MODEL_VERSION = "date_aligned_benchmark_v3"
FUND_ESTIMATE_SNAPSHOT_NAME = "fund-estimates"
FUND_ESTIMATE_CALIBRATION_MAX_SAMPLES = 120
EASTMONEY_GLOBAL_QUOTES: dict[str, tuple[str, str]] = {
    "int_nikkei": ("100.N225", "日经指数"),
}
EASTMONEY_SPOT_REPLACEMENT_SYMBOLS = {"int_nikkei"}
SINA_GLOBAL_FALLBACK_QUOTES: dict[str, tuple[str, str]] = {
    "int_nikkei": ("znb_NKY", "日经225"),
    "b_TWSE": ("znb_TWJQ", "台湾加权"),
}
FORCED_GLOBAL_REPLACEMENT_SYMBOLS = EASTMONEY_SPOT_REPLACEMENT_SYMBOLS | set(SINA_GLOBAL_FALLBACK_QUOTES)


def now_ms() -> int:
    return int(time.time() * 1000)


def beijing_today() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def ensure_storage() -> None:
    validate_security_configuration()
    ensure_database_storage()
    ensure_market_calendar_seeded()


def _holidays_for(market: str, year: int) -> set[str]:
    raw = _load_holidays_json().get(str(year), {}).get(market, {})
    if not isinstance(raw, dict):
        return set()
    holidays = raw.get("holidays")
    return set(holidays) if isinstance(holidays, list) else set()


def _half_days_for(market: str, year: int, field: str = "halfDays") -> dict[str, list[tuple[str, str]]]:
    raw = _load_holidays_json().get(str(year), {}).get(market, {})
    if not isinstance(raw, dict):
        return {}
    half_days = raw.get(field)
    if not isinstance(half_days, dict):
        return {}
    result: dict[str, list[tuple[str, str]]] = {}
    for date, sessions in half_days.items():
        if not isinstance(sessions, list):
            continue
        parsed: list[tuple[str, str]] = []
        for session in sessions:
            if isinstance(session, list) and len(session) == 2:
                parsed.append((str(session[0]), str(session[1])))
        if parsed:
            result[date] = parsed
    return result


MARKET_CALENDARS: dict[str, dict[str, Any]] = {
    "cn": {
        "timezone": "Asia/Shanghai",
        "sessions": [("09:30", "11:30"), ("13:00", "15:00")],
        "holidays": lambda year, m="cn": _holidays_for(m, year),
        "half_days": lambda year, m="cn": _half_days_for(m, year),
        "source": "SSE/SZSE holiday calendar",
    },
    "hk": {
        "timezone": "Asia/Hong_Kong",
        "sessions": [("09:30", "12:00"), ("13:00", "16:10")],
        "holidays": lambda year, m="hk": _holidays_for(m, year),
        "half_days": lambda year, m="hk": _half_days_for(m, year),
        "source": "HKEX calendar",
    },
    "us": {
        "timezone": "America/New_York",
        "sessions": [("09:30", "16:00")],
        "holidays": lambda year, m="us": _holidays_for(m, year),
        "half_days": lambda year, m="us": _half_days_for(m, year),
        "source": "NYSE/Nasdaq holiday calendar",
    },
    "jp": {
        "timezone": "Asia/Tokyo",
        "sessions": [("09:00", "11:30"), ("12:30", "15:30")],
        "holidays": lambda year, m="jp": _holidays_for(m, year),
        "half_days": lambda year, m="jp": _half_days_for(m, year),
        "source": "JPX market holidays",
    },
    "kr": {
        "timezone": "Asia/Seoul",
        "sessions": [("09:00", "15:30")],
        "holidays": lambda year, m="kr": _holidays_for(m, year),
        "half_days": lambda year, m="kr": _half_days_for(m, year),
        "source": "KRX trading days and holidays",
    },
    "tw": {
        "timezone": "Asia/Taipei",
        "sessions": [("09:00", "13:30")],
        "holidays": lambda year, m="tw": _holidays_for(m, year),
        "half_days": lambda year, m="tw": _half_days_for(m, year),
        "source": "TWSE/TAIFEX trading calendar",
    },
    "hk_futures": {
        "timezone": "Asia/Hong_Kong",
        "sessions": [("09:15", "12:00"), ("13:00", "16:30"), ("17:15", "03:00")],
        "holidays": lambda year, m="hk": _holidays_for(m, year),
        "half_days": lambda year: _half_days_for("hk_futures", year),
        "source": "HKEX derivatives sessions; HK equity holiday reference",
    },
    "jp_futures": {
        "timezone": "Asia/Tokyo",
        "sessions": [("07:30", "14:25"), ("14:55", "05:15")],
        "holidays": lambda year, m="jp": _holidays_for(m, year),
        "half_days": lambda year: {},
        "source": "JPX/OSE derivatives sessions; JP equity holiday reference",
    },
}


def is_weekend(dt: datetime) -> bool:
    return dt.weekday() >= 5


def calendar_coverage(year: int | None = None, *, today: date | None = None) -> dict:
    today = today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    current = year or today.year
    markets = ('cn', 'hk', 'us', 'jp', 'kr', 'tw')
    config = _load_holidays_json()
    result = {}
    for y in (current, current + 1):
        entries = config.get(str(y), {})
        verified = [m for m in markets if m in entries and entries[m].get('coverage') != 'partial']
        pending = [m for m in markets if m not in verified]
        futures_pending = [m for m in ('hk_futures', 'us_futures', 'jp_futures')
                           if m not in entries or entries[m].get('coverage') == 'partial']
        result[str(y)] = {'verified': verified, 'pending': pending, 'futuresPending': futures_pending,
                          'reviewDue': (y == current or today.month >= 10) and bool(pending or futures_pending)}
    return result


def ensure_market_calendar_seeded(year: int | None = None) -> None:
    # Seed both the current year and the next year so the calendar does not
    # expire on Jan 1. Unknown years degrade to weekend-only (empty holiday set).
    if year is None:
        current_year = datetime.now(ZoneInfo("Asia/Shanghai")).year
        years = [current_year, current_year + 1]
        if str(current_year - 1) in _load_holidays_json():
            years.insert(0, current_year - 1)
        for y in years:
            ensure_market_calendar_seeded(y)
        return

    start = datetime(year, 1, 1)
    end = datetime(year, 12, 31)
    fetched_at = now_ms()
    rows: list[tuple[str, str, str, str, str, str, int]] = []
    with get_conn() as conn:
        # Always upsert the inexpensive yearly calendar. Holiday corrections
        # must take effect for existing databases, not only fresh installs.
        for market, calendar in MARKET_CALENDARS.items():
            holidays = calendar["holidays"](year)
            half_days = calendar["half_days"](year)
            special = _half_days_for(market, year, 'specialSessions')
            entries = _load_holidays_json().get(str(year), {})
            entry = entries.get(market.removesuffix('_futures'), {})
            session_entry = entries.get(market, {})
            current = start
            while current <= end:
                day = current.strftime("%Y-%m-%d")
                sessions = special.get(day) or half_days.get(day) or calendar["sessions"]
                if is_weekend(current):
                    status = "weekend"
                elif day in holidays:
                    status = "holiday"
                elif half_days.get(day):
                    status = "half_day"
                else:
                    status = "open"
                source = str(calendar["source"])
                if day in special:
                    source = str(session_entry.get("sessionSourceUrl") or source)
                elif status == 'half_day' and market.endswith('_futures'):
                    source = str(session_entry.get('sourceUrl') or source)
                elif not entry or entry.get("coverage") == "partial":
                    source = (entry.get("holidaySource", source) if status == "holiday"
                              else "weekday fallback; holiday calendar unverified")
                rows.append((
                    market,
                    day,
                    status,
                    json.dumps(sessions, ensure_ascii=False),
                    str(calendar["timezone"]),
                    source,
                    fetched_at,
                ))
                current += timedelta(days=1)

        conn.executemany(
            """
            INSERT INTO market_calendar(market, date, status, sessions, timezone, source, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(market, date) DO UPDATE SET
              status = excluded.status,
              sessions = excluded.sessions,
              timezone = excluded.timezone,
              source = excluded.source,
              fetched_at = excluded.fetched_at
            WHERE market_calendar.status IS NOT excluded.status
               OR market_calendar.sessions IS NOT excluded.sessions
               OR market_calendar.timezone IS NOT excluded.timezone
               OR market_calendar.source IS NOT excluded.source
            """,
            rows,
        )


def market_calendar_row(market: str, day: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT market, date, status, sessions, timezone, source, fetched_at
            FROM market_calendar
            WHERE market = ? AND date = ?
            """,
            (market, day),
        ).fetchone()
    if not row:
        return None
    sessions = json.loads(str(row[3]))
    return {
        "market": str(row[0]),
        "date": str(row[1]),
        "status": str(row[2]),
        "sessions": sessions if isinstance(sessions, list) else [],
        "timezone": str(row[4]),
        "source": str(row[5]),
        "fetchedAt": int(row[6]),
    }


def parse_hhmm(value: str) -> int:
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def in_sessions(sessions: list[list[str]] | list[tuple[str, str]], minutes: int) -> bool:
    for start_raw, end_raw in sessions:
        start = parse_hhmm(str(start_raw))
        end = parse_hhmm(str(end_raw))
        if start <= minutes < end:
            return True
    return False


def between_sessions(sessions: list[list[str]] | list[tuple[str, str]], minutes: int) -> bool:
    day_sessions: list[tuple[int, int]] = []
    for start_raw, end_raw in sessions:
        start = parse_hhmm(str(start_raw))
        end = parse_hhmm(str(end_raw))
        if start < end:
            day_sessions.append((start, end))
    day_sessions.sort()
    for (_, end), (next_start, _) in zip(day_sessions, day_sessions[1:]):
        if end <= minutes < next_start:
            return True
    return False


def in_futures_sessions(market: str, local: datetime) -> bool:
    row = market_calendar_row(market, local.strftime("%Y-%m-%d"))
    if not row:
        return False
    minutes = local.hour * 60 + local.minute
    if row["status"] in {"open", "half_day"}:
        for start_raw, end_raw in row["sessions"]:
            start, end = parse_hhmm(start_raw), parse_hhmm(end_raw)
            if start <= minutes and (start > end or minutes < end):
                return True
    # The overnight leg belongs to the session that opened on the previous date.
    prev = market_calendar_row(market, (local - timedelta(days=1)).date().isoformat())
    return bool(prev and prev["status"] in {"open", "half_day"} and any(
        minutes < parse_hhmm(end) < parse_hhmm(start) for start, end in prev["sessions"]
    ))


def market_key_for_symbol(symbol: str) -> str | None:
    if symbol in {"hf_NQ", "hf_ES", "hf_YM", "hf_GC", "hf_SI", "hf_CL"}:
        return "us_futures"
    if symbol == "hf_HSI":
        return "hk_futures"
    if symbol == "hf_NK":
        return "jp_futures"
    if symbol.startswith("gb_"):
        return "us"
    if symbol.startswith("hk"):
        return "hk"
    if symbol.startswith("jp"):
        return "jp"
    if symbol.startswith("kr"):
        return "kr"
    if symbol.startswith("s_") or re.match(r"^(sz|sh)\d", symbol):
        return "cn"
    if symbol == "int_nikkei":
        return "jp"
    if symbol == "b_KOSPI":
        return "kr"
    if symbol == "b_TWSE":
        return "tw"
    if symbol == "fx_sbtcusd":
        return "crypto"
    return None


def parse_market_now(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(ZoneInfo("Asia/Shanghai"))
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    return parsed


def first_session_start_minutes(sessions: list[list[str]] | list[tuple[str, str]]) -> int | None:
    starts: list[int] = []
    for start_raw, _end_raw in sessions:
        try:
            starts.append(parse_hhmm(str(start_raw)))
        except (TypeError, ValueError):
            continue
    return min(starts) if starts else None


def previous_trading_day(market: str, local: datetime) -> str | None:
    for days_back in range(1, 15):
        candidate = local - timedelta(days=days_back)
        row = market_calendar_row(market, candidate.strftime("%Y-%m-%d"))
        if row and row["status"] in {"open", "half_day"}:
            return str(row["date"])
    return None


def expected_quote_date_for_symbol(symbol: str, now: datetime | None = None) -> str | None:
    market = market_key_for_symbol(symbol)
    if not market or market not in MARKET_CALENDARS:
        return None
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    calendar = MARKET_CALENDARS[market]
    local = current.astimezone(ZoneInfo(str(calendar["timezone"])))
    day = local.strftime("%Y-%m-%d")
    row = market_calendar_row(market, day)
    if row and row["status"] in {"open", "half_day"}:
        first_start = first_session_start_minutes(row["sessions"])
        minutes = local.hour * 60 + local.minute
        if first_start is not None and minutes >= first_start:
            return day
    return previous_trading_day(market, local)


def quote_date_is_usable(symbol: str, quote_date: str, now: datetime | None = None) -> bool:
    """Accept the expected session date or its latest official previous close."""
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    expected_date = expected_quote_date_for_symbol(symbol, current)
    if not expected_date or quote_date >= expected_date:
        return True
    market = market_key_for_symbol(symbol)
    if not market or market not in MARKET_CALENDARS:
        return False
    calendar = MARKET_CALENDARS[market]
    local = current.astimezone(ZoneInfo(str(calendar["timezone"])))
    return quote_date == previous_trading_day(market, local)


def cme_close_minutes(local: datetime, symbol: str) -> int | None:
    entry = _load_holidays_json().get(str(local.year), {}).get("us_futures", {})
    close = entry.get("closeWithoutReopenCT", {}).get(local.date().isoformat(), {})
    time = close.get("commodity" if symbol in {"hf_GC", "hf_SI", "hf_CL"} else "equity")
    return parse_hhmm(time) if time else None


def us_futures_state(now: datetime, symbol: str = "hf_NQ") -> str:
    local = now.astimezone(ZoneInfo("America/Chicago"))
    minutes = local.hour * 60 + local.minute
    if local.date().isoformat() in _holidays_for("us_futures", local.year):
        return "holiday"
    close = cme_close_minutes(local, symbol)
    if close is not None and minutes >= close:
        return "closed"
    maintenance_start = 16 * 60
    maintenance_end = 17 * 60
    if local.weekday() == 5:
        return "weekend"
    if local.weekday() == 6:
        return "live" if minutes >= maintenance_end else "closed"
    if local.weekday() == 4:
        return "live" if minutes < maintenance_start else "closed"
    if maintenance_start <= minutes < maintenance_end:
        return "closed"
    return "live"


def market_state_for_symbol(symbol: str, now: datetime) -> dict[str, Any]:
    market = market_key_for_symbol(symbol)
    if not market:
        return {"symbol": symbol, "market": "", "state": "closed", "source": "unknown", "lastTradingDay": None}
    if market == "crypto":
        return {"symbol": symbol, "market": market, "state": "live", "source": "continuous crypto market", "lastTradingDay": None}
    if market == "us_futures":
        return {"symbol": symbol, "market": market, "state": us_futures_state(now, symbol), "source": "CME Globex session rule", "lastTradingDay": None}

    calendar = MARKET_CALENDARS[market]
    local = now.astimezone(ZoneInfo(str(calendar["timezone"])))
    local_day = local.strftime("%Y-%m-%d")
    beijing_day = now.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    # The UI uses Beijing time throughout. During the one-hour KR/JP rollover
    # window, keep the Beijing calendar day's close/holiday status instead of
    # prematurely labeling the market as next-day weekend.
    day = beijing_day if local_day > beijing_day else local_day
    # The most recent trading day the symbol's quote could reflect: today if
    # the market is open/half-day (and past the first session start), else the
    # previous trading day. Frontends use this to date quotes from sources that
    # omit the date (e.g. Sina int_nikkei) instead of stamping them "today".
    last_trading_day = expected_quote_date_for_symbol(symbol, local)

    if market in {"hk_futures", "jp_futures"}:
        if in_futures_sessions(market, local):
            state = "live"
        else:
            row = market_calendar_row(market, day)
            state = str(row["status"]) if row and row["status"] in {"holiday", "weekend"} else "closed"
        row = market_calendar_row(market, day)
        return {
            "symbol": symbol,
            "market": market,
            "date": day,
            "state": state,
            "source": row["source"] if row else str(calendar["source"]),
            "lastTradingDay": last_trading_day,
        }

    row = market_calendar_row(market, day)
    if not row:
        return {"symbol": symbol, "market": market, "date": day, "state": "closed", "source": str(calendar["source"]), "lastTradingDay": last_trading_day}
    if row["status"] in {"holiday", "weekend"}:
        state = row["status"]
    else:
        minutes = local.hour * 60 + local.minute
        if in_sessions(row["sessions"], minutes):
            state = "live"
        elif between_sessions(row["sessions"], minutes):
            state = "break"
        else:
            state = "closed"
    return {
        "symbol": symbol,
        "market": market,
        "date": day,
        "state": state,
        "source": row["source"],
        "lastTradingDay": last_trading_day,
    }


def cache_get(cache_key: str, max_age_seconds: int, *, read_only: bool = False) -> tuple[int, str, bytes] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT status, content_type, body, fetched_at FROM response_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    if not row:
        return None
    status, content_type, body, fetched_at = row
    if max_age_seconds > 0 and now_ms() - int(fetched_at) > max_age_seconds * 1000:
        return None
    try:
        decoded_body = decode_cache_body(bytes(body))
    except ValueError:
        if not read_only:
            with get_conn() as conn:
                conn.execute("DELETE FROM response_cache WHERE cache_key = ? AND body = ?", (cache_key, body))
        return None
    return int(status), str(content_type), decoded_body


def cache_put(cache_key: str, url: str, status: int, content_type: str, body: bytes) -> None:
    fetched_at = now_ms()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO response_cache(cache_key, url, status, content_type, body, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
              url = excluded.url,
              status = excluded.status,
              content_type = excluded.content_type,
              body = excluded.body,
              fetched_at = excluded.fetched_at
            """,
            (cache_key, url, status, content_type, encode_cache_body(body), fetched_at),
        )


def cache_any(cache_key: str) -> tuple[int, str, bytes] | None:
    return cache_get(cache_key, 0)


def record_upstream_health(
    *,
    cache_key: str,
    kind: str,
    url: str,
    source: str,
    status: int | None = None,
    error: str = "",
) -> None:
    now = now_ms()
    key = cache_key
    with _UPSTREAM_HEALTH_GUARD:
        previous = _UPSTREAM_HEALTH.get(key, {})
        failure_count = int(previous.get("failureCount", 0) or 0)
        if error or source == "error":
            failure_count += 1
        elif source in {"network", "cache"}:
            failure_count = 0

        _UPSTREAM_HEALTH[key] = {
            "key": key,
            "kind": kind,
            "cacheKey": cache_key,
            "url": url,
            "source": source,
            "status": status,
            "error": error[:240],
            "failureCount": failure_count,
            "lastSeenAt": now,
            "lastSuccessAt": now if source in {"network", "cache"} and not error else previous.get("lastSuccessAt", 0),
            "lastStaleAt": now if source == "stale" else previous.get("lastStaleAt", 0),
            "lastFallbackAt": now if source == "fallback" else previous.get("lastFallbackAt", 0),
            "lastErrorAt": now if error or source == "error" else previous.get("lastErrorAt", 0),
        }

        if len(_UPSTREAM_HEALTH) > 240:
            oldest = sorted(_UPSTREAM_HEALTH.items(), key=lambda item: int(item[1].get("lastSeenAt", 0)))[:40]
            for old_key, _ in oldest:
                _UPSTREAM_HEALTH.pop(old_key, None)


def record_quote_health(symbol: str, source: str, message: str = "") -> None:
    record_upstream_health(
        cache_key=f"quote:{symbol}",
        kind="quote",
        url=f"sina:{symbol}",
        source=source,
        status=200 if source == "fallback" else None,
        error=message,
    )


def upstream_lock(cache_key: str) -> threading.Lock:
    with _UPSTREAM_LOCKS_GUARD:
        lock = _UPSTREAM_LOCKS.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _UPSTREAM_LOCKS[cache_key] = lock
        return lock


def write_raw(kind: str, cache_key: str, body: bytes) -> None:
    day = datetime.now().strftime("%Y%m%d")
    digest = hashlib.sha1(cache_key.encode("utf-8")).hexdigest()[:16]
    folder = RAW_DIR / day
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{kind}-{digest}.txt.gz").write_bytes(gzip.compress(body, compresslevel=6, mtime=0))
    (folder / f"{kind}-{digest}.txt").unlink(missing_ok=True)


def fetch_upstream(
    url: str,
    *,
    referer: str,
    content_type: str,
    cache_key: str,
    kind: str,
    ttl_seconds: int,
    force_refresh: bool = False,
    use_requests: bool = False,
) -> tuple[int, str, bytes]:
    if not force_refresh:
        cached = cache_get(cache_key, ttl_seconds)
        if cached:
            record_upstream_health(cache_key=cache_key, kind=kind, url=url, source="cache", status=cached[0])
            return cached

    lock = upstream_lock(cache_key)
    with lock:
        if not force_refresh:
            cached = cache_get(cache_key, ttl_seconds)
            if cached:
                record_upstream_health(cache_key=cache_key, kind=kind, url=url, source="cache", status=cached[0])
                return cached

        headers = {**DEFAULT_HEADERS, "Referer": referer}
        req = Request(url, headers=headers)
        try:
            if use_requests:
                with requests.get(url, headers=headers, timeout=(5, 12)) as response:
                    response.raise_for_status()
                    body = response.content
                    status = response.status_code
                    upstream_content_type = response.headers.get("Content-Type") or content_type
            else:
                with urlopen(req, timeout=12) as response:
                    body = response.read()
                    status = int(response.status)
                    upstream_content_type = response.headers.get("Content-Type") or content_type
            resolved_content_type = content_type or upstream_content_type
            cache_put(cache_key, url, status, resolved_content_type, body)
            write_raw(kind, cache_key, body)
            record_upstream_health(cache_key=cache_key, kind=kind, url=url, source="network", status=status)
            return status, resolved_content_type, body
        except (URLError, OSError, socket.timeout, http.client.IncompleteRead, http.client.HTTPException, requests.RequestException) as exc:
            # Broaden beyond URLError so mid-body read timeouts / truncations
            # also fall back to stale cache instead of escaping as a 502.
            stale = cache_any(cache_key)
            if stale:
                record_upstream_health(
                    cache_key=cache_key,
                    kind=kind,
                    url=url,
                    source="stale",
                    status=stale[0],
                    error=str(exc),
                )
                return stale
            record_upstream_health(cache_key=cache_key, kind=kind, url=url, source="error", error=str(exc))
            raise


def decode_body(body: bytes) -> str:
    for encoding in ("utf-8", "gb18030"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


def beijing_datetime_from_timestamp(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, tz=ZoneInfo("Asia/Shanghai"))


def scaled_eastmoney_value(raw: Any, scale: int = 100) -> float | None:
    value = finite_number(raw)
    if value is None or value <= -1_000_000_000:
        return None
    return value / scale


def fetch_eastmoney_json(
    url: str,
    *,
    cache_key: str,
    kind: str,
    ttl_seconds: int,
    allow_stale_cache: bool = True,
) -> dict[str, Any] | None:
    def validated(body: bytes) -> dict[str, Any]:
        payload = json.loads(decode_body(body))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not data:
            raise ValueError("missing Eastmoney quote data")
        if kind == "eastmoney-global":
            if (scaled_eastmoney_value(data.get("f43")) or 0) <= 0 or any(
                scaled_eastmoney_value(data.get(key)) is None for key in ("f169", "f170")
            ) or (finite_number(data.get("f86")) or 0) <= 0:
                raise ValueError("invalid Eastmoney spot quote")
            beijing_datetime_from_timestamp(int(data["f86"]))
        elif kind in {"eastmoney-global-kline", "markethistory-fallback"}:
            lines = data.get("klines")
            fields = lines[-1].split(",") if isinstance(lines, list) and lines and isinstance(lines[-1], str) else []
            if len(fields) < (10 if kind == "eastmoney-global-kline" else 3) or (finite_number(fields[2]) or 0) <= 0:
                raise ValueError("invalid Eastmoney daily close")
            if kind == "eastmoney-global-kline" and any(finite_number(fields[i]) is None for i in (8, 9)):
                raise ValueError("invalid Eastmoney daily change")
            date.fromisoformat(fields[0])
        return payload

    def from_cache(age: int, source: str, error: str = "") -> dict[str, Any] | None:
        cached = cache_get(cache_key, age)
        if not cached or not 200 <= cached[0] < 300:
            return None
        try:
            payload = validated(cached[2])
        except (ValueError, TypeError, OverflowError, OSError):
            return None
        record_upstream_health(cache_key=cache_key, kind=kind, url=url, source=source, status=cached[0], error=error)
        return payload

    if ttl_seconds > 0 and (payload := from_cache(ttl_seconds, "cache")) is not None:
        return payload
    lock = upstream_lock(cache_key)
    with lock:
        if ttl_seconds > 0 and (payload := from_cache(ttl_seconds, "cache")) is not None:
            return payload

        headers = {
            **DEFAULT_HEADERS,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Connection": "close",
            "Referer": "https://quote.eastmoney.com/",
        }
        status = 599
        try:
            body, status, content_type = fetch_eastmoney_body(url, headers)
            if not 200 <= status < 300:
                raise ValueError(f"HTTP {status}")
            payload = validated(body)
            cache_put(cache_key, url, status, content_type, body)
            write_raw(kind, cache_key, body)
            record_upstream_health(cache_key=cache_key, kind=kind, url=url, source="network", status=status)
            return payload
        except (requests.RequestException, ValueError, TypeError, OverflowError, OSError) as exc:
            if allow_stale_cache and (stale := from_cache(0, "stale", str(exc))) is not None:
                return stale
            record_upstream_health(cache_key=cache_key, kind=kind, url=url, source="error", status=status, error=str(exc))
            return None


def fetch_eastmoney_body(url: str, headers: dict[str, str]) -> tuple[bytes, int, str]:
    response = _EASTMONEY_SESSION.get(url, headers=headers, timeout=4)
    return response.content, response.status_code, response.headers.get("Content-Type") or "application/json; charset=utf-8"


def sina_global_fallback_quote_line(symbol: str) -> str | None:
    config = SINA_GLOBAL_FALLBACK_QUOTES.get(symbol)
    if not config:
        return None
    fallback_symbol, fallback_name = config
    status, _content_type, body = fetch_upstream(
        f"https://hq.sinajs.cn/list={fallback_symbol}",
        referer="https://finance.sina.com.cn/",
        content_type="text/plain; charset=gb18030",
        cache_key=f"sina-global-fallback:{fallback_symbol}",
        kind="sina-global-fallback",
        ttl_seconds=30,
    )
    if status >= 400:
        return None
    match = re.search(rf'var\s+hq_str_{re.escape(fallback_symbol)}="([^"]*)"', decode_body(body))
    if not match:
        return None
    fields = match.group(1).split(",")
    if len(fields) < 8:
        return None
    try:
        price = float(fields[1])
        change = float(fields[2])
        change_percent = float(fields[3])
    except (TypeError, ValueError):
        return None
    date_index = next(
        (index for index in range(4, len(fields)) if re.match(r"^\d{4}-\d{2}-\d{2}$", fields[index])),
        -1,
    )
    date = fields[date_index] if date_index >= 0 else ""
    if not date:
        return None
    if not quote_date_is_usable(symbol, date):
        return None
    time_text = fields[date_index + 1] if date_index + 1 < len(fields) and re.match(r"^\d{1,2}:\d{2}(?::\d{2})?$", fields[date_index + 1]) else ""
    timestamp = f",{date},{time_text}" if time_text else f",{date}"
    return f'var hq_str_{symbol}="{fallback_name},{price:.2f},{change:.2f},{change_percent:.2f}{timestamp}";'


def eastmoney_global_quote_line(symbol: str) -> str | None:
    config = EASTMONEY_GLOBAL_QUOTES.get(symbol)
    if not config:
        return None
    secid, fallback_name = config
    fields = "f43,f57,f58,f60,f86,f169,f170"
    url = f"https://push2.eastmoney.com/api/qt/stock/get?secid={quote(secid)}&fields={fields}"
    payload = fetch_eastmoney_json(
        url,
        cache_key=f"eastmoney-global:{secid}",
        kind="eastmoney-global",
        ttl_seconds=30,
        allow_stale_cache=False,
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        price = scaled_eastmoney_value(data.get("f43"))
        change = scaled_eastmoney_value(data.get("f169"))
        change_percent = scaled_eastmoney_value(data.get("f170"))
        timestamp = data.get("f86")
        if price is not None and change is not None and change_percent is not None:
            try:
                updated_at = beijing_datetime_from_timestamp(int(timestamp))
            except (TypeError, ValueError, OSError, OverflowError):
                return eastmoney_global_kline_quote_line(symbol, secid, fallback_name)
            date = updated_at.date().isoformat()
            time_text = updated_at.strftime("%H:%M:%S")
            expected_date = expected_quote_date_for_symbol(symbol)
            if expected_date and quote_date_is_usable(symbol, date):
                name = str(data.get("f58") or fallback_name)
                return f'var hq_str_{symbol}="{name},{price:.2f},{change:.2f},{change_percent:.2f},{date},{time_text}";'
            if not expected_date and abs((datetime.now(ZoneInfo("Asia/Shanghai")) - updated_at).days) <= 7:
                name = str(data.get("f58") or fallback_name)
                return f'var hq_str_{symbol}="{name},{price:.2f},{change:.2f},{change_percent:.2f},{date},{time_text}";'

    return eastmoney_global_kline_quote_line(symbol, secid, fallback_name)


def eastmoney_global_kline_quote_line(symbol: str, secid: str, fallback_name: str) -> str | None:
    query = urlencode({
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101",
        "fqt": "0",
        "end": "20500101",
        "lmt": "2",
    })
    url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get?{query}"
    payload = fetch_eastmoney_json(
        url,
        cache_key=f"eastmoney-global-kline:{secid}",
        kind="eastmoney-global-kline",
        ttl_seconds=30,
        allow_stale_cache=False,
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    klines = data.get("klines") if isinstance(data, dict) else None
    if not isinstance(klines, list) or not klines:
        return None
    fields = str(klines[-1]).split(",")
    if len(fields) < 10:
        return None
    try:
        date = fields[0]
        price = float(fields[2])
        change_percent = float(fields[8])
        change = float(fields[9])
    except (TypeError, ValueError):
        return None
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        return None
    expected_date = expected_quote_date_for_symbol(symbol)
    if expected_date and not quote_date_is_usable(symbol, date):
        return None
    if not expected_date and abs((datetime.now(ZoneInfo("Asia/Shanghai")).date() - datetime.fromisoformat(date).date()).days) > 7:
        return None
    name = str(data.get("name") or fallback_name) if isinstance(data, dict) else fallback_name
    return f'var hq_str_{symbol}="{name},{price:.2f},{change:.2f},{change_percent:.2f},{date}";'


def append_eastmoney_global_quotes(text: str, symbols: list[str]) -> str:
    requested = set(symbols)
    replacements: dict[str, str] = {}
    for symbol in sorted(set(symbols)):
        line = None
        if symbol in EASTMONEY_SPOT_REPLACEMENT_SYMBOLS:
            try:
                line = eastmoney_global_quote_line(symbol)
            except Exception:
                line = None
        if not line:
            try:
                line = sina_global_fallback_quote_line(symbol)
            except Exception:
                line = None
        if line:
            replacements[symbol] = line
            record_quote_health(symbol, "fallback", "replaced unreliable global spot quote")

    dropped_bad_spot_symbols = requested & FORCED_GLOBAL_REPLACEMENT_SYMBOLS
    lines: list[str] = []
    for line in text.rstrip().splitlines():
        match = re.match(r'^var\s+hq_str_(\w+)="', line.strip())
        existing_symbol = match.group(1) if match else ""
        if existing_symbol in replacements or existing_symbol in dropped_bad_spot_symbols:
            continue
        if line.strip():
            lines.append(line.rstrip())

    for symbol in sorted(replacements):
        lines.append(replacements[symbol])
    for symbol in sorted(dropped_bad_spot_symbols - set(replacements)):
        record_quote_health(symbol, "error", "unreliable global spot quote dropped without fallback")
    return "\n".join(line for line in lines if line) + ("\n" if lines else "")


def sina_cn_history_symbol(symbol: str) -> str | None:
    if re.match(r"^s_(sh|sz)\d{6}$", symbol):
        return symbol[2:]
    if re.match(r"^(sh|sz)\d{6}$", symbol):
        return symbol
    return None


def latest_cn_history_quote_line(
    symbol: str,
    name: str,
    *,
    stock_style: bool,
    as_of: str | None = None,
) -> str | None:
    history_symbol = sina_cn_history_symbol(symbol)
    if not history_symbol:
        return None
    rows = read_market_history_from_db("sina-cn", history_symbol)
    points = [
        (str(row["date"]), float(row["close"]))
        for row in rows
        if float(row["close"]) > 0 and (as_of is None or str(row["date"]) <= as_of)
    ]
    if not points:
        return None
    end_date, end_close = points[-1]
    start_close = points[-2][1] if len(points) >= 2 else end_close
    change = end_close - start_close if start_close > 0 else 0.0
    return_percent = change / start_close * 100 if start_close > 0 else 0.0
    if not stock_style:
        return f'var hq_str_{symbol}="{name},{end_close:.4f},{change:.4f},{return_percent:.2f},0,0,{end_date}";'

    fields = [
        name,
        f"{end_close:.4f}",
        f"{start_close if start_close > 0 else end_close:.4f}",
        f"{end_close:.4f}",
        f"{end_close:.4f}",
        f"{end_close:.4f}",
        f"{end_close:.4f}",
        f"{end_close:.4f}",
        "0",
        "0.000",
    ]
    while len(fields) < 30:
        fields.extend(["0", f"{end_close:.4f}"])
    fields = fields[:30]
    fields.extend([end_date, "15:00:00", "00"])
    return f'var hq_str_{symbol}="{",".join(fields)}";'


safe_float = finite_number


def parse_localized_number(value: Any) -> float | None:
    return safe_float(str(value or "").replace(",", "").strip())


def naver_market_url(symbol: str, endpoint: str) -> str | None:
    if symbol == "b_KOSPI":
        return f"https://m.stock.naver.com/api/index/KOSPI/{endpoint}"
    if re.fullmatch(r"kr\d{6}", symbol):
        return f"https://m.stock.naver.com/api/stock/{symbol[2:]}/{endpoint}"
    if re.fullmatch(r"jp[A-Za-z0-9]{4}", symbol):
        return f"https://api.stock.naver.com/stock/{symbol[2:]}.T/{endpoint}"
    return None


def naver_market_quote_line(symbol: str) -> str | None:
    url = naver_market_url(symbol, "basic")
    if not url:
        return None
    status, _, body = fetch_upstream(
        url,
        referer="https://m.stock.naver.com/",
        content_type="application/json; charset=utf-8",
        cache_key=f"naver-market:{symbol}",
        kind="naver-market",
        ttl_seconds=30,
    )
    if status >= 400:
        record_quote_health(symbol, "error", f"Naver market quote HTTP {status}")
        return None
    try:
        payload = json.loads(decode_body(body))
    except json.JSONDecodeError as exc:
        record_quote_health(symbol, "error", f"invalid Naver market quote: {exc}")
        return None
    if not isinstance(payload, dict):
        record_quote_health(symbol, "error", "invalid Naver market quote payload")
        return None

    price = parse_localized_number(payload.get("closePrice"))
    change = parse_localized_number(payload.get("compareToPreviousClosePrice"))
    change_percent = parse_localized_number(payload.get("fluctuationsRatio"))
    direction = payload.get("compareToPreviousPrice")
    direction_name = str(direction.get("name") or "") if isinstance(direction, dict) else ""
    if change is not None:
        change = abs(change)
        if direction_name in {"FALLING", "LOWER_LIMIT"} or (change_percent is not None and change_percent < 0):
            change = -change
    if change_percent is not None:
        change_percent = abs(change_percent)
        if direction_name in {"FALLING", "LOWER_LIMIT"}:
            change_percent = -change_percent
    if not price or price <= 0 or change is None:
        record_quote_health(symbol, "error", "Naver market quote missing price or change")
        return None
    previous_close = price - change
    if previous_close <= 0:
        record_quote_health(symbol, "error", "Naver market quote has invalid previous close")
        return None
    if change_percent is None:
        change_percent = change / previous_close * 100

    raw_time = str(payload.get("localTradedAt") or "")
    try:
        updated_at = datetime.fromisoformat(raw_time)
        if updated_at.tzinfo is None:
            market_timezone = "Asia/Seoul" if symbol.startswith("kr") or symbol == "b_KOSPI" else "Asia/Tokyo"
            updated_at = updated_at.replace(tzinfo=ZoneInfo(market_timezone))
        updated_at = updated_at.astimezone(ZoneInfo("Asia/Shanghai"))
    except ValueError:
        record_quote_health(symbol, "error", "Naver market quote missing exchange timestamp")
        return None
    name = str(payload.get("stockNameEng") or payload.get("stockName") or symbol)
    name = name.replace(",", " ").replace('"', "'")
    return (
        f'var hq_str_{symbol}="{name},{price:.4f},{change:.4f},{change_percent:.4f},'
        f'{updated_at.date().isoformat()},{updated_at.strftime("%H:%M:%S")}";'
    )


def parse_binance_bitcoin_quote_line(text: str, captured_at: int) -> str | None:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, list) or not payload:
        return None
    row = payload[-1]
    if not isinstance(row, list) or len(row) < 7:
        return None
    try:
        opened_at = int(row[0])
        open_price = float(row[1])
        high = float(row[2])
        low = float(row[3])
        price = float(row[4])
        volume = float(row[5])
        closed_at = int(row[6])
    except (TypeError, ValueError):
        return None
    if (
        not all(math.isfinite(value) for value in (open_price, high, low, price, volume))
        or min(open_price, high, low, price) <= 0
        or volume < 0
        or opened_at >= closed_at
        or opened_at > captured_at
        or captured_at > closed_at + 60_000
        or high < max(open_price, price)
        or low > min(open_price, price)
    ):
        return None
    change = price - open_price
    change_percent = change / open_price * 100
    updated_at = datetime.fromtimestamp(captured_at / 1000, ZoneInfo("Asia/Shanghai"))
    fields = [
        updated_at.strftime("%H:%M:%S"),
        f"{price:.8f}",
        f"{open_price:.8f}",
        f"{low:.8f}",
        f"{volume:.8f}",
        f"{open_price:.8f}",
        f"{high:.8f}",
        f"{low:.8f}",
        f"{price:.8f}",
        "比特币兑美元",
        f"{change_percent:.4f}",
        f"{change:.8f}",
        f"{volume:.8f}",
        "Binance BTCUSDT",
        "0.0000",
        "0.0000",
        "",
        updated_at.date().isoformat(),
    ]
    return f'var hq_str_fx_sbtcusd="{",".join(fields)}";'


def binance_bitcoin_quote_line() -> str | None:
    url = "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=2"
    status, _, body = fetch_upstream(
        url,
        referer="https://data.binance.vision/",
        content_type="application/json; charset=utf-8",
        cache_key="binance-market:BTCUSDT:1d",
        kind="binance-market",
        ttl_seconds=30,
    )
    if status >= 400:
        return None
    return parse_binance_bitcoin_quote_line(decode_body(body), now_ms())


def fetch_market_quote_text(symbols: list[str]) -> tuple[int, str]:
    normalized = sorted(dict.fromkeys(symbols))
    adapted = [
        symbol for symbol in normalized
        if symbol.startswith(("jp", "kr")) or symbol == "b_KOSPI"
    ]
    bitcoin_requested = "fx_sbtcusd" in normalized
    # Naver publishes an exchange timestamp and is preferred because Sina can
    # retain the previous close for several minutes after the Korean market
    # opens. Binance provides direct BTCUSDT trades; Sina remains the fallback
    # for Bitcoin and KOSPI when either preferred adapter is unavailable.
    sina_symbols = [
        symbol for symbol in normalized
        if symbol not in adapted and symbol != "fx_sbtcusd"
    ]
    lines: list[str] = []
    adapted_lines: dict[str, str] = {}
    status = 200

    if sina_symbols:
        joined = ",".join(sina_symbols)
        status, _, body = fetch_upstream(
            f"https://hq.sinajs.cn/list={joined}",
            referer="https://finance.sina.com.cn/",
            content_type="text/plain; charset=utf-8",
            cache_key=f"sina:{joined}",
            kind="sina",
            ttl_seconds=30,
        )
        if status < 400:
            lines.extend(line for line in decode_body(body).splitlines() if line.strip())

    if adapted:
        with ThreadPoolExecutor(max_workers=min(6, len(adapted))) as executor:
            futures = {executor.submit(naver_market_quote_line, symbol): symbol for symbol in adapted}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    line = future.result()
                except Exception as exc:
                    record_quote_health(symbol, "error", f"Naver market quote failed: {exc}")
                    line = None
                if line:
                    adapted_lines[symbol] = line

    if bitcoin_requested:
        try:
            bitcoin_line = binance_bitcoin_quote_line()
        except Exception as exc:
            record_quote_health("fx_sbtcusd", "error", f"Binance Bitcoin quote failed: {exc}")
            bitcoin_line = None
        if bitcoin_line:
            adapted_lines["fx_sbtcusd"] = bitcoin_line

    if adapted_lines:
        lines = [
            line for line in lines
            if not (
                (match := re.match(r'^var\s+hq_str_(\w+)="', line.strip()))
                and match.group(1) in adapted_lines
            )
        ]
        lines.extend(adapted_lines[symbol] for symbol in sorted(adapted_lines))

    if "b_KOSPI" in adapted and "b_KOSPI" not in adapted_lines:
        fallback_status, _, fallback_body = fetch_upstream(
            "https://hq.sinajs.cn/list=b_KOSPI",
            referer="https://finance.sina.com.cn/",
            content_type="text/plain; charset=utf-8",
            cache_key="sina:b_KOSPI",
            kind="sina",
            ttl_seconds=30,
        )
        status = fallback_status
        if fallback_status < 400:
            lines.extend(line for line in decode_body(fallback_body).splitlines() if line.strip())

    if bitcoin_requested and "fx_sbtcusd" not in adapted_lines:
        fallback_status, _, fallback_body = fetch_upstream(
            "https://hq.sinajs.cn/list=fx_sbtcusd",
            referer="https://finance.sina.com.cn/",
            content_type="text/plain; charset=utf-8",
            cache_key="sina:fx_sbtcusd",
            kind="sina",
            ttl_seconds=30,
        )
        status = fallback_status
        if fallback_status < 400:
            record_quote_health("fx_sbtcusd", "fallback", "Binance unavailable; Sina Bitcoin quote used")
            lines.extend(line for line in decode_body(fallback_body).splitlines() if line.strip())

    text = "\n".join(lines)
    return (200 if text else status), text + ("\n" if text else "")


def raw_sina_cn_price(symbol: str, fields: list[str]) -> float | None:
    if symbol.startswith("s_"):
        if len(fields) < 4:
            return None
        return safe_float(fields[1])
    if re.match(r"^(sh|sz)\d{6}$", symbol):
        if len(fields) < 10:
            return None
        return safe_float(fields[3])
    return None


def is_cn_index_quote_symbol(symbol: str) -> bool:
    return re.match(r"^(?:s_)?(?:sh000|sz399)\d{3}$", symbol) is not None


def cn_index_preopen_phase(now: datetime) -> str | None:
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    row = market_calendar_row("cn", local.strftime("%Y-%m-%d"))
    if not row or row["status"] not in {"open", "half_day"}:
        return None
    minutes = local.hour * 60 + local.minute
    if minutes < 9 * 60 + 15:
        return "before_auction"
    if minutes < 9 * 60 + 30:
        return "auction"
    return None


def is_current_cn_index_auction_quote(symbol: str, fields: list[str], now: datetime) -> bool:
    # Compact s_ index quotes have no timestamp or independent previous-close
    # field, so they cannot be proven to represent today's call auction.
    if symbol.startswith("s_") or len(fields) < 10:
        return False
    previous_close = safe_float(fields[2])
    price = safe_float(fields[3])
    if not previous_close or previous_close <= 0 or not price or price <= 0:
        return False
    if abs((price - previous_close) / previous_close * 100) > 25:
        return False
    quote_date = ""
    quote_time = ""
    for index in range(len(fields) - 1, max(19, len(fields) - 12), -1):
        if re.match(r"^\d{4}-\d{2}-\d{2}$", fields[index]):
            quote_date = fields[index]
            quote_time = fields[index + 1] if index + 1 < len(fields) else ""
            break
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    if quote_date != local.strftime("%Y-%m-%d"):
        return False
    try:
        quote_minutes = parse_hhmm(quote_time[:5])
    except (TypeError, ValueError):
        return False
    return 9 * 60 + 15 <= quote_minutes < 9 * 60 + 30


def sanitize_cn_quote_line(
    line: str,
    now: datetime,
    preopen_phase: str | None = None,
    previous_date: str | None = None,
) -> str | None:
    match = re.match(r'^var\s+hq_str_(\w+)="([^"]*)"', line.strip())
    if not match:
        return line if line.strip() else None
    symbol = match.group(1)
    fields = match.group(2).split(",")
    name = fields[0] if fields and fields[0] else symbol
    stock_style = re.match(r"^(sh|sz)\d{6}$", symbol) is not None

    if is_cn_index_quote_symbol(symbol):
        if preopen_phase == "before_auction" or (
            preopen_phase == "auction" and not is_current_cn_index_auction_quote(symbol, fields, now)
        ):
            replacement = latest_cn_history_quote_line(
                symbol,
                name,
                stock_style=stock_style,
                as_of=previous_date,
            )
            if replacement:
                return replacement

    price = raw_sina_cn_price(symbol, fields)
    if price is None or price > 0:
        return line.rstrip()

    replacement = latest_cn_history_quote_line(symbol, name, stock_style=stock_style)
    if replacement:
        record_quote_health(symbol, "fallback", "zero-price quote replaced with latest historical close")
        return replacement

    if stock_style and len(fields) >= 3:
        previous_close = safe_float(fields[2])
        if previous_close and previous_close > 0:
            fallback_fields = fields[:]
            fallback_fields[1] = f"{previous_close:.4f}"
            fallback_fields[3] = f"{previous_close:.4f}"
            if len(fallback_fields) > 4:
                fallback_fields[4] = f"{previous_close:.4f}"
            if len(fallback_fields) > 5:
                fallback_fields[5] = f"{previous_close:.4f}"
            record_quote_health(symbol, "fallback", "zero-price quote replaced with previous close")
            return f'var hq_str_{symbol}="{",".join(fallback_fields)}";'
    record_quote_health(symbol, "error", "zero-price quote without fallback")
    return line.rstrip()


def sanitize_sina_quote_text(text: str, symbols: list[str], now: datetime | None = None) -> str:
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    preopen_phase = None
    previous_date = None
    if any(is_cn_index_quote_symbol(symbol) for symbol in symbols):
        preopen_phase = cn_index_preopen_phase(current)
        if preopen_phase:
            previous_date = previous_trading_day("cn", current.astimezone(ZoneInfo("Asia/Shanghai")))
    seen_symbols: set[str] = set()
    lines = [
        sanitized
        for line in text.rstrip().splitlines()
        if (sanitized := sanitize_cn_quote_line(line, current, preopen_phase, previous_date))
    ]
    for line in lines:
        if match := re.match(r'^var\s+hq_str_(\w+)="', line.strip()):
            seen_symbols.add(match.group(1))
    for symbol in sorted(set(symbols) - seen_symbols):
        record_quote_health(symbol, "error", "missing quote line from upstream response")
    return "\n".join(lines) + ("\n" if lines else "")


def quote_lines_by_symbol(text: str) -> dict[str, str]:
    lines: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r'^var\s+hq_str_(\w+)="', line.strip())
        if match:
            lines[match.group(1)] = line.strip()
    return lines


def quote_snapshot_bucket(now: datetime) -> int:
    local = now.astimezone(ZoneInfo("Asia/Shanghai"))
    minutes = local.hour * 60 + local.minute
    key_window = (
        9 * 60 <= minutes <= 9 * 60 + 35
        or 11 * 60 + 25 <= minutes <= 13 * 60 + 5
        or 14 * 60 + 50 <= minutes <= 15 * 60 + 10
    )
    bucket_seconds = 5 * 60 if key_window else 15 * 60
    timestamp = int(now.timestamp())
    return timestamp - timestamp % bucket_seconds


def parse_quote_snapshot_line(symbol: str, line: str, captured: datetime) -> tuple[float | None, float | None, float | None, str]:
    match = re.match(r'^var\s+hq_str_\w+="([^"]*)"', line)
    if not match:
        return None, None, None, ""
    fields = match.group(1).split(",")
    price: float | None = None
    previous_close: float | None = None
    change_percent: float | None = None
    if symbol.startswith("s_") and len(fields) >= 4:
        price = safe_float(fields[1])
        change = safe_float(fields[2])
        change_percent = safe_float(fields[3])
        previous_close = price - change if price is not None and change is not None else None
    elif re.match(r"^(sh|sz)\d{6}$", symbol) and len(fields) >= 4:
        previous_close = safe_float(fields[2])
        price = safe_float(fields[3])
    elif symbol.startswith("gb_") and len(fields) >= 3:
        price = safe_float(fields[1])
        change_percent = safe_float(fields[2])
        previous_close = safe_float(fields[26]) if len(fields) > 26 else None
    elif symbol.startswith("hk") and len(fields) >= 9:
        previous_close = safe_float(fields[3])
        price = safe_float(fields[6])
        change_percent = safe_float(fields[8])
    elif symbol.startswith(("jp", "kr")) and len(fields) >= 6:
        price = safe_float(fields[1])
        change = safe_float(fields[2])
        change_percent = safe_float(fields[3])
        previous_close = price - change if price is not None and change is not None else None
    elif symbol.startswith("hf_") and len(fields) >= 9:
        price = safe_float(fields[0])
        previous_close = safe_float(fields[7]) or safe_float(fields[8])
    elif (symbol.startswith("int_") or symbol.startswith("b_")) and len(fields) >= 4:
        price = safe_float(fields[1])
        change = safe_float(fields[2])
        change_percent = safe_float(fields[3])
        previous_close = price - change if price is not None and change is not None else None
    elif symbol == "fx_sbtcusd" and len(fields) >= 12:
        price = safe_float(fields[1])
        change = safe_float(fields[11])
        change_percent = safe_float(fields[10])
        previous_close = price - change if price is not None and change is not None else None

    if change_percent is None and price is not None and previous_close and previous_close > 0:
        change_percent = (price - previous_close) / previous_close * 100

    quote_date = next((field for field in reversed(fields) if re.match(r"^\d{4}[-/]\d{2}[-/]\d{2}$", field)), "")
    quote_time = ""
    if quote_date:
        index = fields.index(quote_date)
        candidate = fields[index + 1] if index + 1 < len(fields) else ""
        quote_time = f"{quote_date.replace('/', '-')} {candidate}".strip()
    elif symbol.startswith("gb_") and len(fields) > 3:
        quote_time = fields[3]
        if is_us_equity(symbol) and len(fields) > 25:
            package = beijing_stamp(quote_time)
            regular = regular_print(fields[25], package, package or captured, price=price,
                                    previous=previous_close, change=safe_float(fields[2]))
            quote_time = regular.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S") if regular else ""
    return price, previous_close, change_percent, quote_time


def snapshot_validation(
    symbol: str,
    price: float | None,
    previous_close: float | None,
    change_percent: float | None,
    quote_time: str,
    state: dict[str, Any],
) -> tuple[str, str]:
    if price is None or not math.isfinite(price) or price <= 0:
        return "error", "missing or non-positive price"
    if previous_close is None or not math.isfinite(previous_close) or previous_close <= 0:
        return "error", "missing or non-positive previous close"
    if change_percent is None or not math.isfinite(change_percent) or abs(change_percent) > 120:
        return "error", "invalid change percent"
    quote_date = quote_time[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", quote_time) else ""
    last_trading_day = str(state.get("lastTradingDay") or "")
    if quote_date and last_trading_day and quote_date < last_trading_day:
        return "stale", f"quote date {quote_date} before {last_trading_day}"
    return "ok", ""


def store_quote_snapshots(
    raw_text: str,
    sanitized_text: str,
    symbols: list[str],
    states: dict[str, dict[str, Any]],
    now: datetime,
) -> int:
    raw_lines = quote_lines_by_symbol(raw_text)
    sanitized_lines = quote_lines_by_symbol(sanitized_text)
    bucket_at = quote_snapshot_bucket(now) * 1000
    captured_at = int(now.timestamp() * 1000)
    rows: list[tuple[Any, ...]] = []
    for symbol in symbols:
        raw_line = raw_lines.get(symbol, "")
        sanitized_line = sanitized_lines.get(symbol, "")
        price, previous_close, change_percent, quote_time = parse_quote_snapshot_line(symbol, sanitized_line, now)
        state = states.get(symbol, {})
        validation_status, validation_message = snapshot_validation(
            symbol, price, previous_close, change_percent, quote_time, state,
        )
        source = "upstream"
        if not raw_line and sanitized_line:
            source = "fallback"
        elif raw_line and raw_line != sanitized_line:
            source = "normalized"
        stored_raw_line = "" if raw_line == sanitized_line else raw_line
        rows.append((
            symbol, bucket_at, captured_at, quote_time, str(state.get("state") or "unknown"), source,
            price, previous_close, change_percent, validation_status, validation_message,
            stored_raw_line, sanitized_line,
        ))
    if not rows:
        return 0
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO market_quote_snapshots(
              symbol, bucket_at, captured_at, quote_time, market_state, source,
              price, previous_close, change_percent, validation_status,
              validation_message, raw_line, sanitized_line
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, bucket_at) DO UPDATE SET
              captured_at = excluded.captured_at,
              quote_time = excluded.quote_time,
              market_state = excluded.market_state,
              source = excluded.source,
              price = excluded.price,
              previous_close = excluded.previous_close,
              change_percent = excluded.change_percent,
              validation_status = excluded.validation_status,
              validation_message = excluded.validation_message,
              raw_line = excluded.raw_line,
              sanitized_line = excluded.sanitized_line
            WHERE excluded.validation_status <> 'error' OR market_quote_snapshots.validation_status = 'error'
            """,
            rows,
        )
    return len(rows)


def prune_quote_snapshots(retention_days: int = QUOTE_SNAPSHOT_RETENTION_DAYS) -> int:
    cutoff = now_ms() - max(retention_days, 1) * 24 * 60 * 60 * 1000
    with get_conn() as conn:
        cursor = conn.execute("DELETE FROM market_quote_snapshots WHERE captured_at < ?", (cutoff,))
    return max(int(cursor.rowcount), 0)


def read_latest_quote_snapshot_text(
    symbols: list[str],
    max_age_seconds: int | None = None,
    max_age_by_symbol: dict[str, int] | None = None,
    captured_times: dict[str, int] | None = None,
) -> tuple[str, list[str]]:
    normalized = sorted(dict.fromkeys(symbols))
    if not normalized:
        return "", []
    placeholders = ",".join("?" for _ in normalized)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT snapshot.symbol, snapshot.sanitized_line, snapshot.captured_at, snapshot.validation_status
            FROM market_quote_latest AS snapshot
            WHERE symbol IN ({placeholders})
            """,
            normalized,
        ).fetchall()
        usable = []
        for symbol, line, stamp, status in rows:
            if status != 'error':
                usable.append((symbol, line, stamp))
                continue
            previous = conn.execute("""SELECT symbol, sanitized_line, captured_at FROM market_quote_snapshots
                WHERE symbol=? AND validation_status IN ('ok','stale') ORDER BY bucket_at DESC LIMIT 1""",
                (symbol,)).fetchone()
            if previous:
                usable.append(previous)
    current_ms = now_ms()
    lines: dict[str, str] = {}
    for symbol, line, captured_at in usable:
        normalized_symbol = str(symbol)
        age_limit = (max_age_by_symbol or {}).get(normalized_symbol, max_age_seconds or 0)
        cutoff = current_ms - age_limit * 1000 if age_limit else 0
        if str(line) and (not cutoff or int(captured_at) >= cutoff):
            lines[normalized_symbol] = str(line)
            if captured_times is not None:
                captured_times[normalized_symbol] = int(captured_at)
    text = "\n".join(lines[symbol] for symbol in normalized if symbol in lines)
    return text + ("\n" if text else ""), [symbol for symbol in normalized if symbol not in lines]


def quote_snapshot_max_age_seconds(symbol: str, state: dict[str, Any]) -> int:
    market = market_key_for_symbol(symbol)
    current_state = str(state.get("state") or "closed")
    if current_state == "live":
        if market in {"us_futures", "hk_futures", "jp_futures"}:
            return 3 * 60
        if market == "crypto":
            return 6 * 60
        return 2 * 60
    if current_state == "break":
        return 6 * 60
    return 20 * 60


def parse_jsonp_call(text: str, name: str) -> Any | None:
    match = re.search(rf"{re.escape(name)}\((.+)\)\s*;?\s*$", text, re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def parse_sina_array_jsonp(text: str) -> list[dict[str, Any]]:
    match = re.search(r"=\((.*)\);?\s*$", text, re.S)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(1))
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def store_fund_history(code: str, rows: list[dict[str, Any]]) -> None:
    points = []
    details = []
    fetched_at = now_ms()
    for row in rows:
        date = str(row.get("FSRQ") or "")
        nav = finite_number(row.get("DWJZ"))
        change_percent = finite_number(row.get("JZZZL"))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and nav is not None and nav > 0:
            points.append((code, date, nav, change_percent, fetched_at))
            details.append((code, date, finite_number(row.get("LJJZ")), "official" if change_percent is not None else "missing", fetched_at))
    if not points:
        return
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO fund_nav_history(code, date, nav, change_percent, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(code, date) DO UPDATE SET
              nav = excluded.nav,
              change_percent = COALESCE(excluded.change_percent, fund_nav_history.change_percent),
              fetched_at = excluded.fetched_at
            """,
            points,
        )
        conn.executemany(
            """
            INSERT INTO fund_nav_details VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(code, date) DO UPDATE SET
              accumulated_nav = COALESCE(excluded.accumulated_nav, fund_nav_details.accumulated_nav),
              change_source = CASE WHEN excluded.change_source = 'official' THEN 'official'
                ELSE fund_nav_details.change_source END,
              fetched_at = excluded.fetched_at
            """, details,
        )


def parse_fund_history_api(text: str) -> tuple[list[dict[str, Any]], int | None]:
    parsed = parse_jsonp_call(text, "jQuery")
    data = parsed.get("Data") if isinstance(parsed, dict) else None
    rows = data.get("LSJZList") if isinstance(data, dict) else None
    raw_total = data.get("TotalCount") if isinstance(data, dict) else None
    if raw_total is None and isinstance(parsed, dict):
        raw_total = parsed.get("TotalCount")
    try:
        total_count = int(raw_total) if raw_total is not None else None
    except (TypeError, ValueError):
        total_count = None
    return (rows if isinstance(rows, list) else []), total_count


def parse_fund_history_legacy(text: str) -> tuple[list[dict[str, Any]], int | None]:
    content_match = re.search(r'content:"(.*?)",records:(\d+)', text, re.S)
    if not content_match:
        return [], None

    content = js_string_unescape(content_match.group(1))
    try:
        total_count = int(content_match.group(2))
    except ValueError:
        total_count = None

    rows: list[dict[str, Any]] = []
    for row_html in re.findall(r"<tr>(.*?)</tr>", content, re.S):
        cells = [strip_tags(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)]
        if len(cells) < 6 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[0]):
            continue
        rows.append(
            {
                "FSRQ": cells[0],
                "DWJZ": cells[1],
                "LJJZ": cells[2] if len(cells) > 2 else "",
                "JZZZL": cells[3].replace("%", ""),
                "SGZT": cells[4],
                "SHZT": cells[5],
                "FHFCZ": cells[6] if len(cells) > 6 else "",
            }
        )
    return rows, total_count


def normalize_cn_date(value: str) -> str:
    value = strip_tags(value)
    match = re.search(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})", value)
    if not match:
        return value
    year, month, day = match.groups()
    return f"{year}-{int(month):02d}-{int(day):02d}"


def normalize_fee(value: str) -> str:
    value = strip_tags(value)
    if not value or value.startswith("---"):
        return "0.00%"
    match = re.search(r"[\d.]+%", value)
    return match.group(0) if match else value


def parse_fund_profile(text: str) -> dict[str, str] | None:
    table_match = re.search(r"<table[^>]*class=\"info w790\"[^>]*>(.*?)</table>", text, re.S)
    if not table_match:
        return None

    fields: dict[str, str] = {}
    rows = re.findall(r"<tr>(.*?)</tr>", table_match.group(1), re.S)
    for row in rows:
        cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)
        for index in range(0, len(cells) - 1, 2):
            key = strip_tags(cells[index])
            value = strip_tags(cells[index + 1])
            if key:
                fields[key] = value

    inception_text = fields.get("成立日期/规模", "")
    asset_text = fields.get("净资产规模", "")
    scale_match = re.search(r"(.+?)（截止至：(.+?)）", asset_text)
    return {
        "inceptionDate": normalize_cn_date(inception_text),
        "assetScale": strip_tags(scale_match.group(1)) if scale_match else asset_text,
        "scaleDate": normalize_cn_date(scale_match.group(2)) if scale_match else "",
        "managementFee": normalize_fee(fields.get("管理费率", "")),
        "custodianFee": normalize_fee(fields.get("托管费率", "")),
        "salesServiceFee": normalize_fee(fields.get("销售服务费率", "")),
    }


def store_fund_profile(code: str, profile: dict[str, str]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO fund_profiles(
              code, inception_date, asset_scale, scale_date,
              management_fee, custodian_fee, sales_service_fee, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
              inception_date = excluded.inception_date,
              asset_scale = excluded.asset_scale,
              scale_date = excluded.scale_date,
              management_fee = excluded.management_fee,
              custodian_fee = excluded.custodian_fee,
              sales_service_fee = excluded.sales_service_fee,
              fetched_at = excluded.fetched_at
            """,
            (
                code,
                profile.get("inceptionDate", ""),
                profile.get("assetScale", ""),
                profile.get("scaleDate", ""),
                profile.get("managementFee", ""),
                profile.get("custodianFee", ""),
                profile.get("salesServiceFee", ""),
                now_ms(),
            ),
        )


def read_fund_profiles_from_db(
    codes: list[str],
    max_age_seconds: int | None = None,
) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT code, inception_date, asset_scale, scale_date,
                   management_fee, custodian_fee, sales_service_fee, fetched_at
            FROM fund_profiles
            WHERE code IN ({placeholders})
            """,
            tuple(codes),
        ).fetchall()
    min_fetched_at = now_ms() - max_age_seconds * 1000 if max_age_seconds is not None else None
    results: dict[str, dict[str, Any]] = {}
    for row in rows:
        code, inception_date, asset_scale, scale_date, management_fee, custodian_fee, sales_service_fee, fetched_at = row
        if min_fetched_at is not None and int(fetched_at) < min_fetched_at:
            continue
        results[str(code)] = {
            "inceptionDate": str(inception_date),
            "assetScale": str(asset_scale),
            "scaleDate": str(scale_date),
            "managementFee": str(management_fee),
            "custodianFee": str(custodian_fee),
            "salesServiceFee": str(sales_service_fee),
            "fetchedAt": int(fetched_at),
        }
    return results


def fetch_and_store_fund_profile(code: str, *, force_refresh: bool = False) -> dict[str, Any] | None:
    status, _, body = fetch_upstream(
        f"https://fundf10.eastmoney.com/jbgk_{quote(code)}.html",
        referer="https://fundf10.eastmoney.com/",
        content_type="text/html; charset=utf-8",
        cache_key=f"fundprofile:{code}",
        kind="fundprofile",
        ttl_seconds=FUND_PROFILE_REFRESH_TTL_SECONDS,
        force_refresh=force_refresh,
    )
    if status >= 400:
        return None
    profile = parse_fund_profile(decode_body(body))
    if not profile or not profile.get("inceptionDate"):
        return None
    store_fund_profile(code, profile)
    return read_fund_profiles_from_db([code]).get(code)


def refresh_fund_profiles(
    codes: list[str] | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    fund_codes = sorted(dict.fromkeys(codes or configured_fund_codes_from_constants()))
    fresh = {} if force_refresh else read_fund_profiles_from_db(fund_codes, FUND_PROFILE_REFRESH_TTL_SECONDS)
    pending = [code for code in fund_codes if code not in fresh]
    updated = 0
    errors: list[str] = []
    for code in pending:
        try:
            updated += int(fetch_and_store_fund_profile(code, force_refresh=force_refresh) is not None)
        except Exception as exc:
            errors.append(f"{code}: {exc}")
    return {"checked": len(fund_codes), "updated": updated, "errors": errors}


def schedule_fund_profile_refresh(codes: list[str], *, force_refresh: bool = False) -> None:
    normalized_codes = sorted(dict.fromkeys(codes))
    with _FUND_PROFILE_REFRESH_GUARD:
        pending = [code for code in normalized_codes if code not in _FUND_PROFILE_REFRESHING]
        _FUND_PROFILE_REFRESHING.update(pending)
    if not pending:
        return

    def refresh() -> None:
        try:
            with app.app_context():
                result = refresh_fund_profiles(pending, force_refresh=force_refresh)
                if result["errors"]:
                    print(f"[fundprofile-refresh] {'; '.join(result['errors'][:5])}", flush=True)
        finally:
            with _FUND_PROFILE_REFRESH_GUARD:
                _FUND_PROFILE_REFRESHING.difference_update(pending)

    threading.Thread(target=refresh, name="fundprofile-refresh", daemon=True).start()


def fetch_fund_history_page(code: str, page_index: int, page_size: int, *, refresh: bool) -> tuple[list[dict[str, Any]], int | None]:
    upstream_page_size = min(max(page_size, 2), FUND_HISTORY_UPSTREAM_PAGE_SIZE)
    query = urlencode(
        {
            "callback": "jQuery",
            "fundCode": code,
            "pageIndex": page_index,
            "pageSize": upstream_page_size,
            "_": int(time.time() * 1000),
        }
    )
    url = f"https://api.fund.eastmoney.com/f10/lsjz?{query}"
    status, _, body = fetch_upstream(
        url,
        referer="https://fund.eastmoney.com/",
        content_type="text/plain; charset=utf-8",
        cache_key=f"fundhistory:{code}:{page_index}:{upstream_page_size}",
        kind="fundhistory",
        ttl_seconds=120,
        force_refresh=refresh,
    )
    if status < 400:
        rows, total_count = parse_fund_history_api(decode_body(body))
        if rows:
            return rows, total_count

    legacy_query = urlencode({"type": "lsjz", "code": code, "page": page_index, "per": upstream_page_size})
    legacy_url = f"https://fundf10.eastmoney.com/F10DataApi.aspx?{legacy_query}"
    status, _, body = fetch_upstream(
        legacy_url,
        referer=f"https://fundf10.eastmoney.com/jjjz_{quote(code)}.html",
        content_type="text/plain; charset=utf-8",
        cache_key=f"fundhistory-legacy:{code}:{page_index}:{upstream_page_size}",
        kind="fundhistory",
        ttl_seconds=120,
        force_refresh=refresh,
    )
    if status >= 400:
        return [], None
    return parse_fund_history_legacy(decode_body(body))


def fetch_and_store_fund_history(code: str, target_count: int, *, refresh: bool) -> None:
    fetched_rows = 0
    total_count: int | None = None
    # East Money may cap a page to 20 rows even when pageSize is larger.
    # Continue paging until SQLite has enough rows for the requested view.
    max_pages = min(max((target_count // 20) + 5, 1), 260)
    for page_index in range(1, max_pages + 1):
        rows, total_count = fetch_fund_history_page(code, page_index, target_count, refresh=refresh)
        if not rows:
            break
        store_fund_history(code, rows)
        fetched_rows += len(rows)
        if fetched_rows >= target_count:
            break
        if total_count is not None and fetched_rows >= total_count:
            break
        if total_count is None and len(rows) >= target_count:
            break


def latest_fund_history_point(code: str) -> tuple[str, float, float | None] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT date, nav, change_percent
            FROM fund_nav_history
            WHERE code = ?
            ORDER BY date DESC
            LIMIT 1
            """,
            (code,),
        ).fetchone()
    if not row:
        return None
    return str(row[0]), float(row[1]), finite_number(row[2])


def invalidate_fund_history_response_caches() -> None:
    for prefix in (
        "api:overview:",
        "api:fundnav:",
        "api:fundreturns:",
        "api:fundestimates:",
    ):
        response_cache_clear_prefix(prefix)


def refresh_latest_fund_history(
    codes: list[str] | None = None,
    *,
    max_workers: int = 4,
) -> dict[str, Any]:
    normalized_codes = sorted(dict.fromkeys(codes or configured_fund_codes_from_constants()))
    updated_codes: list[str] = []
    errors: list[str] = []

    def refresh_one(code: str) -> bool:
        before = latest_fund_history_point(code)
        rows, _total_count = fetch_fund_history_page(code, 1, 2, refresh=True)
        if not rows:
            raise RuntimeError("latest NAV response was empty")
        store_fund_history(code, rows)
        return latest_fund_history_point(code) != before

    if normalized_codes:
        with ThreadPoolExecutor(max_workers=min(max(max_workers, 1), len(normalized_codes))) as executor:
            futures = {executor.submit(refresh_one, code): code for code in normalized_codes}
            for future in as_completed(futures):
                code = futures[future]
                try:
                    if future.result():
                        updated_codes.append(code)
                except Exception as exc:
                    errors.append(f"{code}: {exc}")

    latest_dates = [
        point[0]
        for code in normalized_codes
        if (point := latest_fund_history_point(code)) is not None
    ]
    result = {
        "checked": len(normalized_codes),
        "updated": len(updated_codes),
        "unchanged": max(len(normalized_codes) - len(updated_codes) - len(errors), 0),
        "failed": len(errors),
        "updatedCodes": sorted(updated_codes),
        "latestDate": max(latest_dates) if latest_dates else "",
        "errors": errors,
    }
    store_dashboard_snapshot(result, FUND_HISTORY_SYNC_SNAPSHOT_NAME)
    if updated_codes:
        reconcile_fund_estimate_snapshots(updated_codes)
        invalidate_fund_history_response_caches()
    response_cache_clear_prefix("api:datahealth")
    return result


def latest_fund_history_meta(code: str) -> tuple[str | None, int]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT MAX(date), MAX(fetched_at)
            FROM fund_nav_history
            WHERE code = ?
            """,
            (code,),
        ).fetchone()
    return (str(row[0]) if row and row[0] else None, int(row[1] if row and row[1] else 0))


def history_needs_auto_refresh(latest_date: str | None, fetched_at: int) -> bool:
    if not latest_date:
        return False
    if latest_date >= beijing_today():
        return False
    return now_ms() - fetched_at > HISTORY_AUTO_REFRESH_TTL_MS


def recent_trading_days(market: str, *, before: datetime, count: int) -> list[str]:
    days: list[str] = []
    candidate = before
    for _ in range(21):
        candidate -= timedelta(days=1)
        row = market_calendar_row(market, candidate.strftime("%Y-%m-%d"))
        if row and row["status"] in {"open", "half_day"}:
            days.append(str(row["date"]))
            if len(days) >= count:
                break
    return days


def fund_history_is_stale(latest_date: str | None, now: datetime | None = None) -> bool:
    if not latest_date:
        return True
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    # QDII NAV disclosure commonly trails the valuation day by one session.
    # Treat the second previous mainland session as the oldest healthy date.
    recent = recent_trading_days("cn", before=current, count=2)
    return bool(recent) and latest_date < recent[-1]


def market_history_quote_symbol(source: str, symbol: str) -> str | None:
    if source == "nikkei-index" and symbol == "N225":
        return "int_nikkei"
    if source == "sina-cn":
        return symbol
    if source in {"sina-us", "yahoo-index"}:
        return f"gb_{symbol.lstrip('.').lower()}"
    if source == "tencent-hk":
        return symbol
    if source == "naver-korea":
        return "b_KOSPI"
    if source == "twse-official":
        return "b_TWSE"
    if source == "sina-futures":
        if symbol == "NK":
            return "int_nikkei"
        return f"hf_{symbol}"
    if source == "coinmetrics-crypto" and symbol == "BTC":
        return "fx_sbtcusd"
    return None


def latest_completed_trading_day(symbol: str, now: datetime | None = None) -> str | None:
    market = market_key_for_symbol(symbol)
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    if market == "us_futures":
        local = current.astimezone(ZoneInfo("America/Chicago"))
        day = local.strftime("%Y-%m-%d")
        row = market_calendar_row("us", day)
        close = cme_close_minutes(local, symbol) or 16 * 60
        if (day not in _holidays_for("us_futures", local.year) and row and row["status"] in {"open", "half_day"}
                and local.hour * 60 + local.minute >= close):
            return day
        return previous_trading_day("us", local)
    if not market or market not in MARKET_CALENDARS:
        return None
    calendar = MARKET_CALENDARS[market]
    local = current.astimezone(ZoneInfo(str(calendar["timezone"])))
    day = local.strftime("%Y-%m-%d")
    row = market_calendar_row(market, day)
    if row and row["status"] in {"open", "half_day"}:
        regular_ends = [
            parse_hhmm(str(end))
            for start, end in row["sessions"]
            if parse_hhmm(str(start)) < parse_hhmm(str(end))
        ]
        if regular_ends and local.hour * 60 + local.minute >= max(regular_ends):
            return day
    return previous_trading_day(market, local)


def market_history_is_stale(source: str, symbol: str, latest_date: str | None, now: datetime | None = None) -> bool:
    if not latest_date:
        return True
    if source == "coinmetrics-crypto" and symbol == "BTC":
        current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
        expected = (current.astimezone(ZoneInfo("UTC")).date() - timedelta(days=1)).isoformat()
        return latest_date < expected
    quote_symbol = market_history_quote_symbol(source, symbol)
    expected = latest_completed_trading_day(quote_symbol, now) if quote_symbol else None
    return bool(expected) and latest_date < expected


def auto_refresh_fund_history_if_stale(code: str, target_count: int) -> None:
    latest_date, fetched_at = latest_fund_history_meta(code)
    if not history_needs_auto_refresh(latest_date, fetched_at):
        return
    fetch_and_store_fund_history(
        code,
        min(max(target_count, 2), FUND_HISTORY_AUTO_REFRESH_ROWS),
        refresh=True,
    )


def fund_history_should_refresh_for_overview(code: str) -> bool:
    latest_date, fetched_at = latest_fund_history_meta(code)
    return not latest_date or history_needs_auto_refresh(latest_date, fetched_at)


def schedule_fund_history_refresh(codes: list[str], target_count: int) -> None:
    normalized_codes = sorted(dict.fromkeys(codes))
    if not normalized_codes:
        return
    refresh_key = ",".join(normalized_codes)
    with _FUND_HISTORY_REFRESH_GUARD:
        if refresh_key in _FUND_HISTORY_REFRESHING:
            return
        _FUND_HISTORY_REFRESHING.add(refresh_key)

    def refresh() -> None:
        try:
            with app.app_context():
                for code in normalized_codes:
                    try:
                        latest_date, _fetched_at = latest_fund_history_meta(code)
                        if latest_date:
                            auto_refresh_fund_history_if_stale(code, target_count)
                        else:
                            fetch_and_store_fund_history(code, target_count, refresh=True)
                    except Exception as exc:
                        print(f"[fundhistory-refresh] failed for {code}: {exc}", flush=True)
                invalidate_fund_history_response_caches()
        finally:
            with _FUND_HISTORY_REFRESH_GUARD:
                _FUND_HISTORY_REFRESHING.discard(refresh_key)

    thread = threading.Thread(
        target=refresh,
        name=f"fundhistory-refresh-{hashlib.sha1(refresh_key.encode()).hexdigest()[:8]}",
        daemon=True,
    )
    thread.start()


def count_fund_history_rows(code: str) -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) FROM fund_nav_history WHERE code = ?", (code,)).fetchone()
    return int(row[0] if row else 0)


def strip_tags(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def js_string_unescape(value: str) -> str:
    return (
        value
        .replace(r"\/", "/")
        .replace(r"\"" , '"')
        .replace(r"\r", "")
        .replace(r"\n", "")
        .replace(r"\t", "")
    )


def parse_fund_holdings(code: str, text: str) -> list[dict[str, Any]]:
    content_match = re.search(r'content:"(.*?)",arryear:', text, re.S)
    if not content_match:
        return []

    content = js_string_unescape(content_match.group(1))
    report_match = re.search(r"截止至：\s*<font[^>]*>(\d{4}-\d{2}-\d{2})</font>", content)
    report_date = report_match.group(1) if report_match else ""
    tbody_match = re.search(r"<tbody>(.*?)</tbody>", content, re.S)
    if not tbody_match or not report_date:
        return []

    holdings: list[dict[str, Any]] = []
    for row_html in re.findall(r"<tr>(.*?)</tr>", tbody_match.group(1), re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)
        if len(cells) < 7:
            continue
        try:
            rank = int(strip_tags(cells[0]))
        except ValueError:
            continue
        href_match = re.search(r"href=['\"]([^'\"]+)['\"]", cells[1])
        href = href_match.group(1) if href_match else ""
        stock_code = strip_tags(cells[1]).upper()
        stock_name = strip_tags(cells[2])
        weight_text = strip_tags(cells[6]).replace("%", "").replace(",", "")
        try:
            weight = float(weight_text) / 100
        except ValueError:
            continue
        if not stock_code or not stock_name or weight <= 0:
            continue
        market, sina_symbol, currency = classify_holding_symbol(stock_code, href, stock_name)
        holdings.append({
            "code": code,
            "reportDate": report_date,
            "rank": rank,
            "stockCode": stock_code,
            "symbol": stock_code,
            "name": stock_name,
            "weight": weight,
            "market": market,
            "sinaSymbol": sina_symbol,
            "currency": currency,
            "quoteSupported": universe_quote_supported_symbol(sina_symbol),
        })
    return holdings


def store_fund_holdings(code: str, holdings: list[dict[str, Any]]) -> bool:
    if not holdings:
        return False
    report_date = str(holdings[0].get("reportDate") or "")
    if not valid_fund_holding_report_date(report_date):
        return False
    fetched_at = now_ms()
    points = []
    for item in holdings:
        try:
            rank = int(item.get("rank") or 0)
            weight = float(item.get("weight") or 0)
        except (TypeError, ValueError):
            return False
        if rank <= 0 or not math.isfinite(weight) or not 0 < weight <= 1 or item.get("reportDate") != report_date:
            return False
        points.append((
            code,
            report_date,
            rank,
            str(item.get("stockCode") or item.get("symbol") or ""),
            str(item.get("name") or ""),
            weight,
            str(item.get("market") or "unknown"),
            str(item.get("sinaSymbol") or ""),
            str(item.get("currency") or ""),
            fetched_at,
        ))
    if not points or len(points) > 1000 or sum(point[5] for point in points) > 1.05 or len({point[2] for point in points}) != len(points):
        return False
    with get_conn() as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM fund_holdings WHERE code = ? AND report_date = ?", (code, report_date)).fetchone()[0]
        if existing_count > len(points):
            return False
        conn.execute("DELETE FROM fund_holdings WHERE code = ? AND report_date = ?", (code, report_date))
        conn.executemany(
            """
            INSERT INTO fund_holdings(
              code, report_date, rank, stock_code, stock_name, weight, market, sina_symbol, currency, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            points,
        )
        source_code = fund_holdings_source_code(code)
        source_url = (str(holdings[0].get('sourceUrl') or '') if code in CONFIGURED_FUND_PORTFOLIO_CODES
                      else f"https://fundf10.eastmoney.com/ccmx_{source_code}.html")
        revision = hashlib.sha256(json.dumps(fund_holdings_signature(holdings)).encode()).hexdigest()[:16]
        conn.execute("""
            INSERT INTO fund_disclosure_metadata(code, report_date, holdings_count, holdings_weight, source_url, revision, checked_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, report_date) DO UPDATE SET holdings_count=excluded.holdings_count,
              holdings_weight=excluded.holdings_weight, source_url=excluded.source_url,
              revision=excluded.revision, checked_at=excluded.checked_at
        """, (code, report_date, len(points), sum(point[5] for point in points), source_url, revision, fetched_at))
    return True


def uses_disclosed_equity(code: str) -> bool:
    # Composite benchmarks already include non-equity assets in their own weights.
    return (universe_fund_estimate_enabled(code) and code not in CONFIGURED_FUND_PORTFOLIO_CODES
            and code not in FUND_HOLDINGS_TARGET_ETFS and not (universe_fund_benchmark(code) or {}).get("components"))


def refresh_fund_disclosure_metadata(code: str) -> None:
    status, _, body = fetch_upstream(
        f"https://fund.eastmoney.com/pingzhongdata/{code}.js",
        referer=f"https://fund.eastmoney.com/{code}.html",
        content_type="text/plain; charset=utf-8", cache_key=f"fund-disclosure:{code}",
        kind="fundhistory", ttl_seconds=24 * 60 * 60,
    )
    if status >= 400:
        raise ValueError(f"fund disclosure HTTP {status}")
    text = decode_body(body)
    store_fund_history(code, disclosure_history(text))
    stocks = disclosure_allocations(text)
    receipts = {}
    if stocks and uses_disclosed_equity(code):
        try:
            status, _, body = fetch_upstream(
                f"https://fundf10.eastmoney.com/zcpz_{code}.html",
                referer=f"https://fund.eastmoney.com/{code}.html",
                content_type="text/html; charset=utf-8", cache_key=f"fund-allocation:{code}",
                kind="fundhistory", ttl_seconds=24 * 60 * 60,
            )
            if status == 200:
                receipts = depositary_receipt_weights(decode_body(body), code, stocks)
        except (OSError, http.client.HTTPException, requests.RequestException):
            # fetch_upstream records the outage. Keep a verified match for an unchanged base.
            pass
    with get_conn() as conn:
        conn.executemany("""
            INSERT INTO fund_disclosure_metadata(code, report_date, equity_weight, depositary_receipt_weight, checked_at)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT(code, report_date) DO UPDATE SET
              depositary_receipt_weight=CASE
                WHEN excluded.depositary_receipt_weight IS NOT NULL THEN excluded.depositary_receipt_weight
                WHEN fund_disclosure_metadata.equity_weight=excluded.equity_weight
                  THEN fund_disclosure_metadata.depositary_receipt_weight END,
              equity_weight=excluded.equity_weight, checked_at=excluded.checked_at
        """, [(code, day, weight, receipts.get(day), now_ms()) for day, weight in stocks])


def fund_holding_disclosure(code: str, holdings: list[dict[str, Any]]) -> dict[str, Any]:
    report_date = str(holdings[0].get("reportDate") or "") if holdings else ""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT equity_weight, source_url, revision, checked_at, depositary_receipt_weight
            FROM fund_disclosure_metadata WHERE code=? AND report_date=?
        """, (code, report_date)).fetchone()
    weight = round(sum(float(item.get("weight") or 0) for item in holdings), 8)
    equity = row[0] if row else None
    receipts = row[4] if row else None
    # Keep the model's stock-only limit separate from the observed equity total.
    combined = round(equity + receipts, 8) if equity is not None and receipts is not None else None
    # A different portfolio date/denominator must not silently suppress exposure.
    applied = equity is not None and weight <= round(equity, 8) <= 1 and uses_disclosed_equity(code)
    return {"reportDate": report_date, "count": len(holdings), "weight": weight,
            "equityWeight": equity, "depositaryReceiptWeight": receipts, "disclosedEquityWeight": combined,
            "allocationApplied": applied,
            "sourceUrl": row[1] if row else "", "revision": row[2] if row else "",
            "checkedAt": row[3] if row else None,
            "kind": "configured" if code in CONFIGURED_FUND_PORTFOLIO_CODES else "proxy" if code in FUND_HOLDINGS_TARGET_ETFS else "expanded" if len(holdings) > 10 else "topHoldings"}


def valid_fund_holding_report_date(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value).date()
    except ValueError:
        return False
    return (parsed.month, parsed.day) in {(3, 31), (6, 30), (9, 30), (12, 31)}


def current_fund_holding_report_date(value: str, *, as_of: date | None = None) -> bool:
    if not valid_fund_holding_report_date(value):
        return False
    report_date = datetime.fromisoformat(value).date()
    current_date = as_of or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    age_days = (current_date - report_date).days
    return 0 <= age_days <= FUND_HOLDINGS_MAX_AGE_DAYS


def configured_portfolio_holdings(code: str) -> list[dict[str, Any]]:
    if code not in CONFIGURED_FUND_PORTFOLIO_CODES:
        return []
    rows = parse_default_fund_holdings_from_constants(code)
    report_date = str(rows[0].get("reportDate") or "") if rows else ""
    return rows if rows and current_fund_holding_report_date(report_date) else []


def fund_holdings_source_code(code: str) -> str:
    return FUND_HOLDINGS_TARGET_ETFS.get(code, code)


def refresh_missing_fund_holdings(
    *,
    max_requests: int = 4,
    years: int = 3,
    start_offset: int | None = None,
) -> dict[str, Any]:
    gaps = missing_holding_requests(years=years)
    if gaps:
        offset = start_offset if start_offset is not None else (int(time.time() // 3600) * max(max_requests, 1))
        offset %= len(gaps)
        gaps_to_fetch = (gaps[offset:] + gaps[:offset])[:max(max_requests, 0)]
    else:
        gaps_to_fetch = []
    attempted = 0
    stored = 0
    unavailable = 0
    errors: list[str] = []
    for gap in gaps_to_fetch:
        code = str(gap["code"])
        year = int(gap["year"])
        quarter = int(gap["quarter"])
        expected_report_date = str(gap["reportDate"])
        attempted += 1
        configured_rows = configured_portfolio_holdings(code)
        if configured_rows:
            if str(configured_rows[0].get("reportDate") or "") == expected_report_date:
                store_fund_holdings(code, configured_rows)
                stored += 1
            else:
                unavailable += 1
            continue
        source_code = fund_holdings_source_code(code)
        query = urlencode({"type": "jjcc", "code": source_code, "topline": 1000, "year": year, "month": quarter * 3})
        status, _, body = fetch_upstream(
            f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?{query}",
            referer=f"https://fundf10.eastmoney.com/ccmx_{quote(source_code)}.html",
            content_type="text/plain; charset=utf-8",
            cache_key=f"fundholdings:expanded:{source_code}:{year}:{quarter}",
            kind="fundholdings",
            ttl_seconds=30 * 24 * 60 * 60,
        )
        if status >= 400:
            errors.append(f"{code}:{expected_report_date}: HTTP {status}")
            continue
        rows = parse_fund_holdings(code, decode_body(body))
        if not rows or str(rows[0].get("reportDate") or "") != expected_report_date:
            unavailable += 1
            continue
        store_fund_holdings(code, rows)
        stored += 1
    return {
        "pending": len(gaps),
        "attempted": attempted,
        "stored": stored,
        "unavailable": unavailable,
        "errors": errors,
    }


def read_fund_holdings_from_db(code: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        report_dates = conn.execute(
            "SELECT DISTINCT report_date FROM fund_holdings WHERE code = ? ORDER BY report_date DESC",
            (code,),
        ).fetchall()
        latest = next((row[0] for row in report_dates if current_fund_holding_report_date(str(row[0]))), "")
        if not latest:
            return []
        rows = conn.execute(
            """
            SELECT report_date, rank, stock_code, stock_name, weight, market, sina_symbol, currency, fetched_at
            FROM fund_holdings
            WHERE code = ? AND report_date = ?
            ORDER BY rank ASC
            """,
            (code, latest),
        ).fetchall()
    return [
        {
            "code": code,
            "reportDate": str(report_date),
            "rank": int(rank),
            "stockCode": str(stock_code),
            "symbol": str(stock_code),
            "name": str(stock_name),
            "weight": float(weight),
            "market": str(market),
            "sinaSymbol": str(sina_symbol),
            "currency": str(currency),
            "quoteSupported": universe_quote_supported_symbol(str(sina_symbol)),
            "fetchedAt": int(fetched_at),
        }
        for report_date, rank, stock_code, stock_name, weight, market, sina_symbol, currency, fetched_at in rows
    ]


def fund_holdings_signature(rows: list[dict[str, Any]]) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        (str(item.get("stockCode") or item.get("symbol") or ""), round(float(item.get("weight") or 0), 8),
         str(item.get("market") or ""), str(item.get("sinaSymbol") or ""), str(item.get("currency") or ""))
        for item in rows
    )


def repair_stored_holding_identities() -> int:
    """Worker-only, idempotent repair; do not overwrite explicit quote mappings."""
    repaired = 0
    periods: set[tuple[str, str]] = set()
    with get_conn() as conn:
        rows = conn.execute("SELECT code, report_date, rank, stock_code, stock_name, market, currency FROM fund_holdings WHERE sina_symbol = ''").fetchall()
        for code, day, rank, ticker, name, market, currency in rows:
            identity = classify_holding_symbol(ticker, "", name)
            if identity != (market, "", currency):
                conn.execute("UPDATE fund_holdings SET market=?, sina_symbol=?, currency=? WHERE code=? AND report_date=? AND rank=?", (*identity, code, day, rank))
                repaired += 1
                periods.add((code, day))
        for code, day in periods:
            holdings = [dict(zip(('stockCode', 'weight', 'market', 'sinaSymbol', 'currency'), row)) for row in conn.execute(
                'SELECT stock_code,weight,market,sina_symbol,currency FROM fund_holdings WHERE code=? AND report_date=? ORDER BY rank', (code, day))]
            revision = hashlib.sha256(json.dumps(fund_holdings_signature(holdings)).encode()).hexdigest()[:16]
            conn.execute('UPDATE fund_disclosure_metadata SET revision=? WHERE code=? AND report_date=?', (revision, code, day))
        if repaired:
            conn.execute("DELETE FROM dashboard_snapshots WHERE name = ?", (FUND_ESTIMATE_SNAPSHOT_NAME,))
            conn.execute("DELETE FROM response_cache WHERE cache_key LIKE 'api:fundholdings%' OR cache_key LIKE 'api:fundestimates%'")
    if repaired:
        response_cache_clear_prefix("api:fundholdings")
        response_cache_clear_prefix("api:fundestimates")
    return repaired


def refresh_latest_fund_holdings(
    codes: list[str] | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    fund_codes = [
        code for code in sorted(dict.fromkeys(codes or configured_fund_codes_from_constants()))
        if configured_fund_estimate_enabled(code)
    ]
    if not fund_codes:
        return {"checked": 0, "stored": 0, "updated": 0, "unavailable": 0, "errors": []}

    def fetch_one(code: str) -> tuple[str, list[dict[str, Any]], str]:
        configured_rows = configured_portfolio_holdings(code)
        if configured_rows:
            return code, configured_rows, ""
        source_code = fund_holdings_source_code(code)
        query = urlencode({"type": "jjcc", "code": source_code, "topline": 1000, "year": "", "month": ""})
        for attempt in range(2):
            try:
                status, _, body = fetch_upstream(
                    f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?{query}",
                    referer=f"https://fundf10.eastmoney.com/ccmx_{quote(source_code)}.html",
                    content_type="text/plain; charset=utf-8",
                    cache_key=f"fundholdings:expanded:{source_code}",
                    kind="fundholdings",
                    ttl_seconds=FUND_HOLDINGS_REFRESH_TTL_SECONDS,
                    force_refresh=force_refresh,
                )
                break
            except Exception as exc:
                if attempt == 0 and "514" in str(exc):
                    time.sleep(2)
                    continue
                return code, [], str(exc)
            finally:
                time.sleep(FUND_HOLDINGS_REQUEST_DELAY_SECONDS)
        if status >= 400:
            return code, [], f"HTTP {status}"
        rows = parse_fund_holdings(code, decode_body(body))
        report_date = str(rows[0].get("reportDate") or "") if rows else ""
        if report_date.endswith(("06-30", "12-31")) and len(rows) <= 10:
            query = urlencode({"type": "jjcc", "code": source_code, "topline": 1000,
                               "year": report_date[:4], "month": int(report_date[5:7])})
            try:
                expanded_status, _, expanded_body = fetch_upstream(
                    f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?{query}",
                    referer=f"https://fundf10.eastmoney.com/ccmx_{quote(source_code)}.html",
                    content_type="text/plain; charset=utf-8",
                    cache_key=f"fundholdings:expanded:{source_code}:{report_date}", kind="fundholdings",
                    ttl_seconds=FUND_HOLDINGS_REFRESH_TTL_SECONDS, force_refresh=force_refresh,
                )
                expanded = parse_fund_holdings(code, decode_body(expanded_body)) if expanded_status < 400 else []
                if expanded and expanded[0]['reportDate'] == report_date and len(expanded) > len(rows):
                    rows = expanded
            except Exception:
                pass
            finally:
                time.sleep(FUND_HOLDINGS_REQUEST_DELAY_SECONDS)
        return code, rows, ""

    fetched: dict[str, tuple[list[dict[str, Any]], str]] = {}
    for code in fund_codes:
        fetched_code, rows, error = fetch_one(code)
        fetched[fetched_code] = (rows, error)

    stored = 0
    updated = 0
    unavailable = 0
    errors: list[str] = []
    latest_reports: dict[str, str] = {}
    changed_codes: list[str] = []
    for code in fund_codes:
        rows, error = fetched.get(code, ([], "missing result"))
        if error:
            errors.append(f"{code}: {error}")
            continue
        report_date = str(rows[0].get("reportDate") or "") if rows else ""
        if not rows or not current_fund_holding_report_date(report_date):
            unavailable += 1
            continue
        existing = read_fund_holdings_from_db(code)
        existing_date = str(existing[0].get("reportDate") or "") if existing else ""
        if existing_date and report_date < existing_date:
            unavailable += 1
            continue
        changed = report_date != existing_date or fund_holdings_signature(rows) != fund_holdings_signature(existing)
        if not store_fund_holdings(code, rows):
            unavailable += 1
            continue
        stored += 1
        updated += int(changed)
        if changed:
            changed_codes.append(code)
        latest_reports[code] = report_date

    return {
        "checked": len(fund_codes),
        "stored": stored,
        "updated": updated,
        "unavailable": unavailable,
        "errors": errors,
        "latestReports": latest_reports,
        "changedCodes": changed_codes,
    }


def store_fx_daily_history(text: str) -> int:
    fetched_at = now_ms()
    points: list[tuple[str, str, float, float, int]] = []
    for line in text.splitlines():
        match = re.match(r'^var\s+hq_str_fx_s([a-z]{3})cny="([^"]*)"', line.strip(), re.I)
        if not match:
            continue
        currency = match.group(1).upper()
        fields = match.group(2).split(",")
        date = next((field for field in reversed(fields) if re.match(r"^\d{4}-\d{2}-\d{2}$", field)), "")
        rate = safe_float(fields[1]) if len(fields) > 1 else None
        change_percent = safe_float(fields[10]) if len(fields) > 10 else None
        if date and rate and rate > 0:
            points.append((currency, date, rate, change_percent or 0.0, fetched_at))
    if not points:
        return 0
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO fx_daily_history(currency, date, rate, change_percent, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(currency, date) DO UPDATE SET
              rate = excluded.rate,
              change_percent = excluded.change_percent,
              fetched_at = excluded.fetched_at
            """,
            points,
        )
    return len(points)


def read_fund_valuation_basis(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Read the latest persisted holding closes and FX rates on/before each NAV date."""
    results: dict[str, Any] = {}
    with get_conn() as conn:
        for item in items:
            code = str(item["code"])
            nav_date = str(item["navDate"])
            symbols = sorted(dict.fromkeys(str(value) for value in item["symbols"]))
            currencies = sorted(dict.fromkeys(
                str(value) for value in item["currencies"] if str(value) != "CNY"
            ))
            holding_prices: dict[str, Any] = {}
            fx_rates: dict[str, Any] = {}
            for symbol in symbols:
                row = conn.execute(
                    """
                    SELECT date, close FROM stock_daily_history
                    WHERE sina_symbol = ? AND date <= ?
                    ORDER BY date DESC LIMIT 1
                    """,
                    (symbol, nav_date),
                ).fetchone()
                if row:
                    holding_prices[symbol] = {"date": str(row[0]), "close": float(row[1])}
            for currency in currencies:
                row = conn.execute(
                    """
                    SELECT date, rate FROM fx_daily_history
                    WHERE currency = ? AND date <= ?
                    ORDER BY date DESC LIMIT 1
                    """,
                    (currency, nav_date),
                ).fetchone()
                if row:
                    fx_rates[currency] = {"date": str(row[0]), "rate": float(row[1])}
            results[code] = {
                "navDate": nav_date,
                "holdingPrices": holding_prices,
                "fxRates": fx_rates,
            }
    return results


def cn_valuation_day_on_or_before(current: datetime) -> str | None:
    local = current.astimezone(ZoneInfo("Asia/Shanghai"))
    day = local.strftime("%Y-%m-%d")
    row = market_calendar_row("cn", day)
    # Beijing midnight is still the previous US trading session. Roll the
    # valuation cycle after that session has closed in both daylight-saving and
    # standard time, but before the first Asian cash market opens.
    if row and row["status"] in {"open", "half_day"}:
        if local.hour >= 6:
            return day
        return previous_trading_day("cn", local)
    return previous_trading_day("cn", local + timedelta(days=1))


def previous_cn_valuation_day(day: str) -> str | None:
    parsed = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    return previous_trading_day("cn", parsed)


def market_value_date_on_or_before(market: str, day: str) -> str | None:
    if market not in MARKET_CALENDARS:
        return None
    candidate = datetime.fromisoformat(day)
    for days_back in range(15):
        value = (candidate - timedelta(days=days_back)).strftime("%Y-%m-%d")
        row = market_calendar_row(market, value)
        if row and row["status"] in {"open", "half_day"}:
            return value
    return None


def market_completed_valuation_date(market: str, target_date: str, current: datetime) -> bool:
    if market not in MARKET_CALENDARS:
        return False
    row = market_calendar_row(market, target_date)
    if row and row["status"] in {"holiday", "weekend"}:
        return True
    if not row or row["status"] not in {"open", "half_day"}:
        return False
    calendar = MARKET_CALENDARS[market]
    local = current.astimezone(ZoneInfo(str(calendar["timezone"])))
    local_date = local.strftime("%Y-%m-%d")
    if target_date < local_date:
        return True
    if target_date > local_date:
        return False
    closes = [
        parse_hhmm(str(end))
        for start, end in row["sessions"]
        if parse_hhmm(str(start)) < parse_hhmm(str(end))
    ]
    return bool(closes) and local.hour * 60 + local.minute >= max(closes)


def valuation_close_timestamp(markets: list[str], target_date: str) -> int:
    timestamps: list[int] = []
    for market in markets:
        day = market_value_date_on_or_before(market, target_date)
        row = market_calendar_row(market, day) if day else None
        if not row:
            continue
        closes = [parse_hhmm(str(end)) for start, end in row["sessions"] if parse_hhmm(str(start)) < parse_hhmm(str(end))]
        if closes:
            local = datetime.fromisoformat(str(day)).replace(tzinfo=ZoneInfo(str(MARKET_CALENDARS[market]["timezone"])))
            timestamps.append(int((local + timedelta(minutes=max(closes))).timestamp() * 1000))
    return max(timestamps, default=0)


def quote_market_date(symbol: str, quote_time: str) -> str | None:
    market = market_key_for_symbol(symbol)
    if not market or market not in MARKET_CALENDARS or not quote_time:
        return None
    normalized = quote_time.strip().replace(" ", "T")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", normalized):
        normalized += ":00"
    if not re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", normalized):
        normalized += "+08:00"
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return None
    timezone = str(MARKET_CALENDARS[market]["timezone"])
    return parsed.astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%d")


def parse_dashboard_fx_rates(text: str) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        match = re.match(r'^var\s+hq_str_fx_s([a-z]{3})cny="([^"]*)"', line.strip(), re.I)
        if not match:
            continue
        fields = match.group(2).split(",")
        rate = safe_float(fields[1]) if len(fields) > 1 else None
        day = next((field for field in reversed(fields) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", field)), "")
        if rate and rate > 0:
            results[match.group(1).upper()] = {"rate": rate, "date": day}
    return results


def fund_estimate_input_signature(holding_report_date: str, cumulative: dict[str, Any]) -> str:
    components = sorted(
        (
            str(component.get("sinaSymbol") or ""),
            round(float(component.get("weight") or 0), 8),
            str(component.get("currency") or "CNY"),
        )
        for component in cumulative.get("components", [])
        if isinstance(component, dict)
    )
    benchmark_component = cumulative.get("benchmarkComponent")
    benchmark_components = sorted(
        (
            str(component.get("kind") or "market"),
            str(component.get("source") or ""),
            str(component.get("symbol") or ""),
            round(float(component.get("weight") or 0), 8),
            str(component.get("currency") or "CNY"),
        )
        for component in (
            benchmark_component.get("components", [])
            if isinstance(benchmark_component, dict)
            else []
        )
        if isinstance(component, dict)
    )
    payload = {
        "holdingReportDate": holding_report_date,
        "pricePolicy": FUND_ESTIMATE_MODEL_VERSION,
        "model": str(cumulative.get("model") or ""),
        "benchmarkSource": str(cumulative.get("benchmarkSource") or ""),
        "benchmarkSymbol": str(cumulative.get("benchmarkSymbol") or ""),
        "benchmarkComponents": benchmark_components,
        "components": components,
        "equityWeight": cumulative.get("equityWeight", 1.0),
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:24]


def fund_estimate_calibration(
    code: str,
    *,
    benchmark_source: str,
    benchmark_symbol: str,
    estimate_model: str,
    holding_report_date: str,
    input_signature: str,
    before_date: str | None = None,
) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.raw_change, s.actual_change, s.complete, s.input_signature,
              s.comparison_date, s.details_json, (SELECT MAX(h.date) FROM fund_nav_history h
                WHERE h.code=s.code AND h.date<s.target_date) AS previous_nav_date
              FROM fund_estimate_snapshots s
              WHERE code = ? AND estimate_kind = 'pending'
                AND model_version = ?
                AND benchmark_source = ? AND benchmark_symbol = ?
                AND estimate_model = ? AND holding_report_date = ?
                AND input_signature = ?
                AND complete = 1 AND actual_change IS NOT NULL
                AND (? IS NULL OR target_date < ?)
              ORDER BY target_date DESC
            """,
            (
                code,
                FUND_ESTIMATE_MODEL_VERSION,
                benchmark_source,
                benchmark_symbol,
                estimate_model,
                holding_report_date,
                input_signature,
                before_date,
                before_date,
            ),
        ).fetchall()
    names = ('raw_change', 'actual_change', 'complete', 'input_signature', 'comparison_date', 'details_json', 'previous_nav_date')
    samples = [dict(zip(names, row)) for row in rows]
    eligible = [row for row in samples if eligible_daily_sample(row)][:FUND_ESTIMATE_CALIBRATION_MAX_SAMPLES]
    pairs = [(float(row['raw_change']) / 100, float(row['actual_change']) / 100) for row in reversed(eligible)]
    return select_calibration(pairs)


def reconcile_fund_estimate_snapshots(codes: list[str] | None = None) -> int:
    normalized = sorted(dict.fromkeys(codes or configured_fund_codes_from_constants()))
    if not normalized:
        return 0
    placeholders = ",".join("?" for _ in normalized)
    with get_conn() as conn:
        cursor = conn.execute(
            f"""
            UPDATE fund_estimate_snapshots
            SET actual_nav = (
                  SELECT history.nav FROM fund_nav_history AS history
                  WHERE history.code = fund_estimate_snapshots.code
                    AND history.date = fund_estimate_snapshots.target_date
                ),
                actual_change = (
                  SELECT history.change_percent FROM fund_nav_history AS history
                  WHERE history.code = fund_estimate_snapshots.code
                    AND history.date = fund_estimate_snapshots.target_date
                ),
                error = NULL
            WHERE code IN ({placeholders})
              AND EXISTS (
                SELECT 1 FROM fund_nav_history AS history
                WHERE history.code = fund_estimate_snapshots.code
                  AND history.date = fund_estimate_snapshots.target_date
                  AND (history.nav IS NOT fund_estimate_snapshots.actual_nav
                       OR history.change_percent IS NOT fund_estimate_snapshots.actual_change)
              )
            """,
            tuple(normalized),
        )
        updated = max(int(cursor.rowcount), 0)
        conn.row_factory = sqlite3.Row
        samples = conn.execute(f"""
            SELECT s.rowid, s.*, (SELECT MAX(h.date) FROM fund_nav_history h
              WHERE h.code=s.code AND h.date<s.target_date) AS previous_nav_date
            FROM fund_estimate_snapshots s WHERE s.code IN ({placeholders})
        """, tuple(normalized)).fetchall()
        error_updates = []
        for row in samples:
            error = row['estimated_change'] - row['actual_change'] if eligible_daily_sample(row) else None
            error_updates.append((error, row['rowid'], error))
        conn.executemany('UPDATE fund_estimate_snapshots SET error=? WHERE rowid=? AND error IS NOT ?', error_updates)
    return updated


def store_fund_estimate_snapshots(payload: dict[str, Any]) -> int:
    rows: list[tuple[Any, ...]] = []
    for code, result in payload.items():
        if not isinstance(result, dict):
            continue
        disclosure = result.get("holdingDisclosure") or {}
        combined = disclosure.get("disclosedEquityWeight")
        for kind in ("pending", "preview"):
            projection = result.get(kind)
            if not isinstance(projection, dict):
                continue
            rows.append((
                code,
                str(projection.get("targetDate") or ""),
                kind,
                FUND_ESTIMATE_MODEL_VERSION,
                str(result.get("officialNavDate") or ""),
                float(result.get("officialNav") or 0),
                float(projection.get("estimatedNav") or 0),
                float(projection["rawChangePercent"] if projection.get("rawChangePercent") is not None
                      else projection.get("changePercent") or 0),
                float(projection.get("changePercent") or 0),
                float(projection.get("cumulativeChangePercent") or 0),
                float(projection.get("coverage") or 0),
                str(projection.get("benchmarkSource") or ""),
                str(projection.get("benchmarkSymbol") or ""),
                str(projection.get("phase") or "CLOSED"),
                int(bool(projection.get("complete"))),
                int(projection.get("asOf") or now_ms()),
                str(projection.get("comparisonDate") or ""),
                str(result.get("holdingReportDate") or ""),
                str(projection.get("model") or ""),
                float(projection.get("holdingContributionPercent") or 0),
                float(projection.get("residualContributionPercent") or 0),
                float(projection.get("calibrationContributionPercent") or 0),
                float(projection.get("residualWeight") or 0),
                int(projection.get("pricedHoldingCount") or 0),
                str(projection.get("inputSignature") or ""),
                json.dumps({
                    "disclosedWeight": disclosure.get("weight"),
                    **({"disclosedEquityWeight": combined} if combined is not None else {}),
                    "benchmarkChangePercent": float(projection.get("benchmarkChangePercent") or 0),
                    "benchmarkFxChangePercent": float(projection.get("benchmarkFxChangePercent") or 0),
                    "benchmarkLabel": str(projection.get("benchmarkLabel") or ""),
                    "benchmarkInput": projection.get("benchmarkInput"),
                    "benchmarkFxInput": projection.get("benchmarkFxInput"),
                    "quality": projection.get("quality"),
                }, ensure_ascii=False, separators=(",", ":")),
            ))
    if not rows:
        return 0
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO fund_estimate_snapshots(
              code, target_date, estimate_kind, model_version,
              base_nav_date, base_nav, estimated_nav, raw_change, estimated_change,
              cumulative_change, coverage, benchmark_source, benchmark_symbol,
              phase, complete, as_of, comparison_date, holding_report_date,
              estimate_model, holding_contribution, residual_contribution,
              calibration_contribution, residual_weight, priced_holding_count,
              input_signature, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, target_date, estimate_kind, model_version) DO UPDATE SET
              base_nav_date = excluded.base_nav_date,
              base_nav = excluded.base_nav,
              estimated_nav = excluded.estimated_nav,
              raw_change = excluded.raw_change,
              estimated_change = excluded.estimated_change,
              cumulative_change = excluded.cumulative_change,
              coverage = excluded.coverage,
              benchmark_source = excluded.benchmark_source,
              benchmark_symbol = excluded.benchmark_symbol,
              phase = excluded.phase,
              complete = excluded.complete,
              as_of = excluded.as_of,
              comparison_date = excluded.comparison_date,
              holding_report_date = excluded.holding_report_date,
              estimate_model = excluded.estimate_model,
              holding_contribution = excluded.holding_contribution,
              residual_contribution = excluded.residual_contribution,
              calibration_contribution = excluded.calibration_contribution,
              residual_weight = excluded.residual_weight,
              priced_holding_count = excluded.priced_holding_count,
              input_signature = excluded.input_signature,
              details_json = excluded.details_json
            WHERE fund_estimate_snapshots.actual_nav IS NULL
              AND (fund_estimate_snapshots.as_of IS NOT excluded.as_of
                OR fund_estimate_snapshots.estimated_nav IS NOT excluded.estimated_nav
                OR fund_estimate_snapshots.raw_change IS NOT excluded.raw_change
                OR fund_estimate_snapshots.estimated_change IS NOT excluded.estimated_change
                OR fund_estimate_snapshots.cumulative_change IS NOT excluded.cumulative_change
                OR fund_estimate_snapshots.base_nav IS NOT excluded.base_nav
                OR fund_estimate_snapshots.base_nav_date IS NOT excluded.base_nav_date
                OR fund_estimate_snapshots.phase IS NOT excluded.phase
                OR fund_estimate_snapshots.complete IS NOT excluded.complete
                OR fund_estimate_snapshots.coverage IS NOT excluded.coverage
                OR fund_estimate_snapshots.comparison_date IS NOT excluded.comparison_date
                OR fund_estimate_snapshots.holding_report_date IS NOT excluded.holding_report_date
                OR fund_estimate_snapshots.estimate_model IS NOT excluded.estimate_model
                OR fund_estimate_snapshots.benchmark_source IS NOT excluded.benchmark_source
                OR fund_estimate_snapshots.benchmark_symbol IS NOT excluded.benchmark_symbol
                OR fund_estimate_snapshots.holding_contribution IS NOT excluded.holding_contribution
                OR fund_estimate_snapshots.residual_contribution IS NOT excluded.residual_contribution
                OR fund_estimate_snapshots.calibration_contribution IS NOT excluded.calibration_contribution
                OR fund_estimate_snapshots.residual_weight IS NOT excluded.residual_weight
                OR fund_estimate_snapshots.priced_holding_count IS NOT excluded.priced_holding_count
                OR fund_estimate_snapshots.input_signature IS NOT excluded.input_signature
                OR fund_estimate_snapshots.details_json IS NOT excluded.details_json)
            """,
            rows,
        )
    reconcile_fund_estimate_snapshots(sorted(payload))
    return len(rows)


def build_fund_estimates(
    codes: list[str] | None = None,
    *,
    current: datetime | None = None,
    dashboard_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = current or datetime.now(ZoneInfo("Asia/Shanghai"))
    normalized_codes = [
        code for code in sorted(dict.fromkeys(codes or configured_fund_codes_from_constants()))
        if universe_fund_estimate_enabled(code)
    ]
    dashboard = dashboard_payload or read_dashboard_snapshot() or {}
    quotes = dashboard.get("quotes") if isinstance(dashboard.get("quotes"), dict) else {}
    states = dashboard.get("marketStates") if isinstance(dashboard.get("marketStates"), dict) else {}
    current_fx = parse_dashboard_fx_rates(str(dashboard.get("fxText") or ""))
    as_of = int(dashboard.get("generatedAt") or now_ms())
    preview_target = cn_valuation_day_on_or_before(now)
    us_session_now = extended_session(now)
    if not preview_target:
        return {}

    with get_conn() as conn:
        stock_cache: dict[tuple[str, str], float | None] = {}
        carried_stock_cache: dict[tuple[str, str], float | None] = {}
        fx_cache: dict[tuple[str, str], float | None] = {}
        benchmark_cache: dict[tuple[str, str, str], float | None] = {}
        input_meta: dict[tuple[str, str, str, float], dict[str, Any]] = {}

        def remember_input(kind: str, symbol: str, requested: str, value: float | None,
                           observed: str, source: str, *, market: str = "", quote_time: str = "",
                           fetched_at: int = 0, session: str = "closed") -> None:
            if value is None:
                return
            if not quote_time and market and observed:
                timestamp = valuation_close_timestamp([market], observed)
                if timestamp:
                    quote_time = datetime.fromtimestamp(timestamp / 1000, ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
            input_meta[(kind, symbol, requested, value)] = {
                "date": observed, "time": quote_time or observed, "source": source,
                "fetchedAt": fetched_at, "session": session,
            }

        def input_metadata(kind: str, symbol: str, day: str, value: float) -> dict[str, Any]:
            return dict(input_meta.get((kind, symbol, day, value), {}))

        def historical_stock(symbol: str, day: str) -> float | None:
            key = (symbol, day)
            if key in stock_cache:
                return stock_cache[key]
            market = market_key_for_symbol(symbol)
            expected = market_value_date_on_or_before(market, day) if market else None
            row = conn.execute(
                """
                SELECT h.date, h.close, b.basis, h.fetched_at FROM stock_daily_history h
                LEFT JOIN stock_price_basis b ON b.sina_symbol=h.sina_symbol AND b.date=h.date
                WHERE h.sina_symbol = ? AND h.date <= ?
                ORDER BY h.date DESC LIMIT 1
                """,
                (symbol, day),
            ).fetchone()
            value = float(row[1]) if row and history_basis(symbol, row[2]) == "raw" and (not expected or str(row[0]) == expected) else None
            stock_cache[key] = value
            if value is not None:
                remember_input('stock', symbol, day, value, str(row[0]), 'stock-history',
                               market=market or '', fetched_at=int(row[3]))
            return value

        def carried_stock(symbol: str, day: str) -> float | None:
            key = (symbol, day)
            if key not in carried_stock_cache:
                row = conn.execute(
                    """
                    SELECT h.close, b.basis, h.date, h.fetched_at FROM stock_daily_history h
                    LEFT JOIN stock_price_basis b ON b.sina_symbol=h.sina_symbol AND b.date=h.date
                    WHERE h.sina_symbol = ? AND h.date <= ? AND h.date >= date(?, '-10 days')
                    ORDER BY h.date DESC LIMIT 1
                    """,
                    (symbol, day, day),
                ).fetchone()
                carried_stock_cache[key] = float(row[0]) if row and history_basis(symbol, row[1]) == "raw" else None
                if carried_stock_cache[key] is not None:
                    remember_input('stock', symbol, day, carried_stock_cache[key], str(row[2]), 'stock-history',
                                   market=market_key_for_symbol(symbol) or '', fetched_at=int(row[3]))
            return carried_stock_cache[key]

        price_return_cache: dict[tuple[Any, ...], float | None] = {}

        def checked_price_return(symbol: str, base: str, target: str, first: float, last: float) -> float | None:
            market = market_key_for_symbol(symbol) or ""
            base_day = market_value_date_on_or_before(market, base) or base
            target_day = market_value_date_on_or_before(market, target) or target
            key = (symbol, base_day, target_day, first, last)
            if key not in price_return_cache:
                price_return_cache[key] = holding_price_return(conn, symbol, base_day, target_day, first, last)
            return price_return_cache[key]

        def historical_fx(currency: str, day: str) -> float | None:
            if currency == "CNY":
                return 1.0
            key = (currency, day)
            if key not in fx_cache:
                row = conn.execute(
                    """
                    SELECT rate, date, fetched_at FROM fx_daily_history
                    WHERE currency = ? AND date <= ? AND date >= date(?, '-10 days')
                    ORDER BY date DESC LIMIT 1
                    """,
                    (currency, day, day),
                ).fetchone()
                fx_cache[key] = float(row[0]) if row else None
                if row:
                    remember_input('fx', currency, day, fx_cache[key], str(row[1]), 'fx-history', fetched_at=int(row[2]))
            return fx_cache[key]

        def historical_benchmark(source: str, symbol: str, day: str) -> float | None:
            key = (source, symbol, day)
            if key not in benchmark_cache:
                quote_symbol = market_history_quote_symbol(source, symbol)
                market = market_key_for_symbol(quote_symbol or "")
                expected = market_value_date_on_or_before(market, day) if market else None
                row = conn.execute(
                    """
                    SELECT date, close, fetched_at FROM market_history
                    WHERE source = ? AND symbol = ? AND date <= ?
                    ORDER BY date DESC LIMIT 1
                    """,
                    (source, symbol, day),
                ).fetchone()
                benchmark_cache[key] = float(row[1]) if row and (not expected or str(row[0]) == expected) else None
                if benchmark_cache[key] is not None:
                    remember_input('benchmark', f'{source}:{symbol}', day, benchmark_cache[key], str(row[0]),
                                   source, market=market or '', fetched_at=int(row[2]))
            return benchmark_cache[key]

        def carried_benchmark(source: str, symbol: str, day: str) -> float | None:
            row = conn.execute(
                """
                SELECT close, date, fetched_at FROM market_history
                WHERE source = ? AND symbol = ? AND date <= ? AND date >= date(?, '-10 days')
                ORDER BY date DESC LIMIT 1
                """,
                (source, symbol, day, day),
            ).fetchone()
            if row:
                value = float(row[0])
                remember_input('benchmark', f'{source}:{symbol}', day, value, str(row[1]), source,
                               market=market_key_for_symbol(market_history_quote_symbol(source, symbol) or '') or '',
                               fetched_at=int(row[2]))
                return value
            return None

        def quote_value(symbol: str, target: str, *, include_extended: bool) -> float | None:
            raw = quotes.get(symbol)
            if not isinstance(raw, dict) or raw.get("dateReliable") is False:
                return None
            session = str(raw.get("session") or "regular")
            use_extended = False
            trade = None
            if session in {"overnight", "pre", "post"} and include_extended and is_us_equity(symbol):
                stamp = beijing_stamp(str(raw.get("time") or ""))
                trade = extended_session(stamp) if stamp else None
                use_extended = bool(
                    stamp and trade and trade == us_session_now and trade[0] == session
                    and raw.get("tradeDate", trade[1]) == trade[1]
                    and timedelta(0) <= now - stamp < EXTENDED_MAX_AGE
                    and (session != "overnight" or trade[1] == target)
                )
            if session != "regular" and not use_extended:
                # Extended previousClose is the regular price, not its previous close.
                value = safe_float(raw.get("regularPrice"))
                quote_time = str(raw.get("regularTime") or "")
                regular = beijing_stamp(quote_time)
                if not regular or not is_core_print(regular):
                    return None
            else:
                value = safe_float(raw.get("price"))
                quote_time = str(raw.get("time") or "")
            if not include_extended and is_us_equity(symbol):
                close = beijing_stamp(quote_time)
                if not close or not is_close_print(close):
                    return None
            quote_day = trade[1] if use_extended and trade else quote_market_date(symbol, quote_time)
            market = market_key_for_symbol(symbol) or ""
            expected_dates: set[str] = set()
            if include_extended:
                if expected := expected_quote_date_for_symbol(symbol, now):
                    expected_dates.add(expected)
                state = states.get(symbol)
                if isinstance(state, dict) and state.get("lastTradingDay"):
                    expected_dates.add(str(state["lastTradingDay"]))
                if use_extended and trade:
                    expected_dates.add(trade[1])
            elif expected := market_value_date_on_or_before(market, target):
                expected_dates.add(expected)
            if not expected_dates:
                if expected := market_value_date_on_or_before(market, target):
                    expected_dates.add(expected)
            if not value or value <= 0 or quote_day not in expected_dates:
                return None
            state = states.get(symbol) or {}
            observed_session = session if use_extended else (
                'live' if state.get('state') == 'live' and quote_day == now.astimezone(ZoneInfo(str(MARKET_CALENDARS[market]['timezone']))).date().isoformat()
                else 'closed'
            )
            remember_input('stock', symbol, target, value, quote_day, str(raw.get('source') or 'quote'),
                           quote_time=quote_time, fetched_at=int(raw.get('fetchedAt') or as_of), session=observed_session)
            if observed_session == "overnight":
                input_meta[('stock', symbol, target, value)]["overnightUntil"] = overnight_until(stamp, quote_day)
            return value

        def quote_previous_close(symbol: str, target: str) -> float | None:
            raw = quotes.get(symbol)
            if not isinstance(raw, dict) or raw.get("dateReliable") is False:
                return None
            extended = raw.get("session") in {"overnight", "pre", "post"}
            quote_time = str((raw.get("regularTime") if extended else raw.get("time")) or "")
            quote_day = quote_market_date(symbol, quote_time)
            market = market_key_for_symbol(symbol)
            if not quote_day or not market:
                return None
            previous_day = market_value_date_on_or_before(
                market,
                (datetime.fromisoformat(quote_day) - timedelta(days=1)).strftime("%Y-%m-%d"),
            )
            expected_day = market_value_date_on_or_before(market, target)
            value = safe_float(raw.get("regularPreviousClose") if extended else raw.get("previousClose"))
            if previous_day != expected_day or not value or value <= 0:
                return None
            remember_input('stock', symbol, target, value, previous_day, 'quote-previous-close',
                           market=market, fetched_at=int(raw.get('fetchedAt') or as_of))
            return value

        def settled_stock(symbol: str, day: str) -> float | None:
            return (
                historical_stock(symbol, day)
                or quote_value(symbol, day, include_extended=False)
                or quote_previous_close(symbol, day)
            )

        def preview_stock(symbol: str, day: str) -> float | None:
            if day != preview_target:
                return settled_stock(symbol, day)
            return (
                quote_value(symbol, day, include_extended=True)
                or settled_stock(symbol, day)
                or carried_stock(symbol, day)
            )

        def preview_fx(currency: str, day: str) -> float | None:
            if currency == "CNY":
                return 1.0
            if day == preview_target:
                raw = current_fx.get(currency)
                if raw and str(raw.get("date")) == day:
                    value = float(raw['rate'])
                    remember_input('fx', currency, day, value, day, 'sina-fx', fetched_at=as_of, session='live')
                    return value
            return historical_fx(currency, day)

        def settled_benchmark(source: str, symbol: str, day: str) -> float | None:
            value = historical_benchmark(source, symbol, day)
            if value is not None:
                return value
            quote_symbol = market_history_quote_symbol(source, symbol)
            value = quote_value(quote_symbol, day, include_extended=False) if quote_symbol else None
            if value is not None:
                input_meta[('benchmark', f'{source}:{symbol}', day, value)] = input_metadata('stock', quote_symbol, day, value)
            return value

        def preview_benchmark(source: str, symbol: str, day: str) -> float | None:
            if day == preview_target:
                quote_symbol = market_history_quote_symbol(source, symbol)
                if quote_symbol:
                    current_value = quote_value(quote_symbol, day, include_extended=True)
                    if current_value is not None:
                        input_meta[('benchmark', f'{source}:{symbol}', day, current_value)] = input_metadata('stock', quote_symbol, day, current_value)
                        return current_value
            return settled_benchmark(source, symbol, day) or carried_benchmark(source, symbol, day)

        results: dict[str, Any] = {}
        for code in normalized_codes:
            official = read_fund_overview_summary_from_db(code)
            if not official:
                continue
            base_date = str(official["navDate"])
            base_nav = float(official["nav"])
            holdings = read_fund_holdings_from_db(code) or parse_default_fund_holdings_from_constants(code)
            if not holdings or not current_fund_holding_report_date(str(holdings[0].get("reportDate") or "")):
                continue
            disclosure = fund_holding_disclosure(code, holdings)
            supported = [
                holding for holding in holdings
                if universe_quote_supported_symbol(
                    str(holding.get("sinaSymbol") or ""),
                    holding.get("quoteSupported"),
                )
            ]
            if not supported:
                continue
            benchmark = universe_fund_benchmark(code)
            equity_weight = float(disclosure["equityWeight"]) if disclosure["allocationApplied"] else 1.0
            required_markets = {
                market
                for holding in supported
                if (market := market_key_for_symbol(str(holding.get("sinaSymbol") or ""))) in MARKET_CALENDARS
            }
            if benchmark:
                benchmark_components = benchmark.get("components")
                benchmark_items = benchmark_components if isinstance(benchmark_components, list) else [benchmark]
                for benchmark_item in benchmark_items:
                    if not isinstance(benchmark_item, dict) or benchmark_item.get("kind") == "stable":
                        continue
                    benchmark_quote_symbol = market_history_quote_symbol(
                        str(benchmark_item.get("source") or ""),
                        str(benchmark_item.get("symbol") or ""),
                    )
                    benchmark_market = market_key_for_symbol(benchmark_quote_symbol or "")
                    if benchmark_market in MARKET_CALENDARS:
                        required_markets.add(str(benchmark_market))

            pending_target: str | None = None
            candidate = preview_target
            for _ in range(15):
                if candidate <= base_date:
                    break
                if all(market_completed_valuation_date(market, candidate, now) for market in required_markets):
                    pending_target = candidate
                    break
                candidate = previous_cn_valuation_day(candidate) or ""
                if not candidate:
                    break

            def projection(target: str, kind: str) -> dict[str, Any] | None:
                is_preview = kind == "preview"
                price_lookup = preview_stock if is_preview else settled_stock
                fx_lookup = preview_fx if is_preview else historical_fx
                benchmark_lookup = preview_benchmark if is_preview else settled_benchmark
                previous_target = previous_cn_valuation_day(target)
                cumulative, previous_result = estimate_aligned_returns(
                    supported,
                    base_date=base_date,
                    target_date=target,
                    previous_date=previous_target if previous_target and previous_target > base_date else None,
                    price_lookup=price_lookup,
                    fx_lookup=fx_lookup,
                    benchmark=benchmark,
                    benchmark_lookup=benchmark_lookup,
                    equity_weight=equity_weight,
                    price_return_lookup=checked_price_return,
                )
                if cumulative is None:
                    return None
                holding_report_date = str(supported[0].get("reportDate") or "")
                input_signature = fund_estimate_input_signature(holding_report_date, cumulative)
                calibration = fund_estimate_calibration(
                    code,
                    benchmark_source=str(cumulative["benchmarkSource"]),
                    benchmark_symbol=str(cumulative["benchmarkSymbol"]),
                    estimate_model=str(cumulative["model"]),
                    holding_report_date=holding_report_date,
                    input_signature=input_signature,
                    before_date=target,
                )
                previous_return = float(previous_result["return"]) if previous_result else 0.0
                raw_cumulative_return = float(cumulative["return"])
                previous_nav = base_nav * (1 + previous_return)
                raw_nav = base_nav * (1 + raw_cumulative_return)
                raw_daily_return = raw_nav / previous_nav - 1 if previous_nav > 0 else raw_cumulative_return
                calibrated_return = raw_daily_return
                if calibration.get("applied"):
                    calibrated_return = float(calibration["alpha"]) + float(calibration["beta"]) * raw_daily_return
                estimated_nav = previous_nav * (1 + calibrated_return)
                calibrated_cumulative = estimated_nav / base_nav - 1
                contribution_denominator = 1 + previous_return
                previous_components = {
                    str(component.get("sinaSymbol") or ""): component
                    for component in (previous_result or {}).get("components", [])
                    if isinstance(component, dict)
                }
                holding_contributions: list[dict[str, Any]] = []
                comparison_day = previous_target if previous_result is not None else base_date
                for component in cumulative.get("components", []):
                    if not isinstance(component, dict):
                        continue
                    symbol = str(component.get("sinaSymbol") or "")
                    previous_component = previous_components.get(symbol)
                    comparison_price = safe_float(
                        previous_component.get("targetPrice") if previous_component else component.get("basePrice")
                    )
                    target_price = safe_float(component.get("targetPrice"))
                    comparison_fx = safe_float(
                        previous_component.get("targetFxRate") if previous_component else component.get("baseFxRate")
                    )
                    target_fx = safe_float(component.get("targetFxRate"))
                    price_change = ((1 + float(component["priceReturn"])) /
                                    (1 + float(previous_component["priceReturn"]) if previous_component else 1) - 1)
                    fx_change = (
                        target_fx / comparison_fx - 1
                        if target_fx and comparison_fx and comparison_fx > 0
                        else 0.0
                    )
                    previous_contribution = float(previous_component.get("contribution") or 0) if previous_component else 0.0
                    target_contribution = float(component.get("contribution") or 0)
                    daily_contribution = (
                        (target_contribution - previous_contribution) / contribution_denominator
                        if contribution_denominator > 0
                        else target_contribution
                    )
                    holding_contributions.append({
                        "sinaSymbol": symbol,
                        "symbol": str(component.get("symbol") or ""),
                        "name": str(component.get("name") or ""),
                        "weight": round(float(component.get("weight") or 0), 6),
                        "currency": str(component.get("currency") or "CNY"),
                        "basePrice": round(float(comparison_price or 0), 6),
                        "targetPrice": round(float(target_price or 0), 6),
                        "priceChangePercent": round(price_change * 100, 4),
                        "baseFxRate": round(float(comparison_fx or 0), 10),
                        "targetFxRate": round(float(target_fx or 0), 10),
                        "fxChangePercent": round(fx_change * 100, 4),
                        "combinedChangePercent": round(compounded_return(price_change, fx_change) * 100, 4),
                        "contributionPercent": round(daily_contribution * 100, 4),
                        "priceInput": input_metadata('stock', symbol, target, float(target_price or 0)),
                        "comparisonPriceInput": input_metadata('stock', symbol, comparison_day, float(comparison_price or 0)),
                        "fxInput": input_metadata('fx', str(component.get('currency') or 'CNY'), target, float(target_fx or 0)),
                        "comparisonFxInput": input_metadata('fx', str(component.get('currency') or 'CNY'), comparison_day, float(comparison_fx or 0)),
                    })
                previous_benchmark = (previous_result or {}).get("benchmarkComponent")
                target_benchmark = cumulative.get("benchmarkComponent")
                if isinstance(target_benchmark, dict):
                    benchmark_inputs = target_benchmark.get('components') or [target_benchmark]
                    for item in benchmark_inputs:
                        if item.get('kind') == 'stable':
                            continue
                        item['priceInput'] = input_metadata('benchmark', f"{item['source']}:{item['symbol']}", target, item['targetValue'])
                        item['fxInput'] = input_metadata('fx', item.get('currency', 'CNY'), target, item['targetFxRate'])
                residual_contribution = 0.0
                benchmark_change = 0.0
                benchmark_fx_change = 0.0
                if isinstance(target_benchmark, dict):
                    previous_benchmark_contribution = (
                        float(previous_benchmark.get("contribution") or 0)
                        if isinstance(previous_benchmark, dict)
                        else 0.0
                    )
                    residual_contribution = (
                        (float(target_benchmark.get("contribution") or 0) - previous_benchmark_contribution)
                        / contribution_denominator
                        if contribution_denominator > 0
                        else float(target_benchmark.get("contribution") or 0)
                    )
                    comparison_benchmark = safe_float(
                        previous_benchmark.get("targetValue")
                        if isinstance(previous_benchmark, dict)
                        else target_benchmark.get("baseValue")
                    )
                    target_benchmark_value = safe_float(target_benchmark.get("targetValue"))
                    if comparison_benchmark and target_benchmark_value and comparison_benchmark > 0:
                        benchmark_change = target_benchmark_value / comparison_benchmark - 1
                    comparison_benchmark_fx = safe_float(
                        previous_benchmark.get("targetFxRate")
                        if isinstance(previous_benchmark, dict)
                        else target_benchmark.get("baseFxRate")
                    )
                    target_benchmark_fx = safe_float(target_benchmark.get("targetFxRate"))
                    if comparison_benchmark_fx and target_benchmark_fx and comparison_benchmark_fx > 0:
                        benchmark_fx_change = target_benchmark_fx / comparison_benchmark_fx - 1
                holding_contribution = sum(
                    float(component["contributionPercent"]) for component in holding_contributions
                )
                calibration_contribution = (calibrated_return - raw_daily_return) * 100
                complete = all(market_completed_valuation_date(market, target, now) for market in required_markets)
                sessions = {item["priceInput"].get("session") for item in holding_contributions}
                phase = "CLOSED" if complete else next(
                    (session.upper() for session in ("live", "overnight", "pre", "post") if session in sessions), "CLOSED"
                )
                quality_reasons: list[str] = []
                if cumulative['model'] == 'coverageNormalizedFallback':
                    quality_reasons.append('coverageFallback')
                if float(cumulative['coveredWeight']) + 0.000001 < float(disclosure.get('weight') or 0):
                    quality_reasons.append('missingHoldings')
                for item in holding_contributions:
                    price_input = item['priceInput']
                    market = market_key_for_symbol(item['sinaSymbol']) or ''
                    expected = (expected_quote_date_for_symbol(item['sinaSymbol'], now) if is_preview
                                else market_value_date_on_or_before(market, target))
                    price_input['stale'] = bool(expected and price_input.get('date', '') < expected)
                    if price_input['stale']:
                        quality_reasons.append('stalePrice')
                benchmark_inputs = (target_benchmark.get('components') or [target_benchmark]) if isinstance(target_benchmark, dict) else []
                for item in benchmark_inputs:
                    if item.get('kind') == 'stable':
                        continue
                    symbol = market_history_quote_symbol(item['source'], item['symbol']) or ''
                    expected = (expected_quote_date_for_symbol(symbol, now) if is_preview else
                                market_value_date_on_or_before(market_key_for_symbol(symbol) or '', target))
                    if expected and item.get('priceInput', {}).get('date', '') < expected:
                        quality_reasons.append('staleBenchmark')
                fx_dates = [item['fxInput']['date'] for item in [*holding_contributions, *benchmark_inputs]
                            if item.get('fxInput', {}).get('date')]
                # Carry is disclosed separately: a weekend/holiday is not a failed quote.
                fx_carried = any(day < target for day in fx_dates)
                price_times = [item['priceInput']['time'] for item in holding_contributions
                               if re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?', item['priceInput'].get('time', ''))]
                quote_timestamps = [int(datetime.fromisoformat(value).replace(tzinfo=ZoneInfo('Asia/Shanghai')).timestamp() * 1000)
                                    for value in price_times]
                quality = {
                    'status': 'limited' if quality_reasons else 'ok',
                    'reasons': sorted(set(quality_reasons)),
                    'oldestPriceTime': min(price_times, default=''),
                    'oldestFxDate': min(fx_dates, default=''),
                    'fxCarried': fx_carried,
                }
                return {
                    "kind": kind,
                    "targetDate": target,
                    "comparisonDate": previous_target if previous_result is not None else base_date,
                    "estimatedNav": round(estimated_nav, 4),
                    "changePercent": round(calibrated_return * 100, 4),
                    "rawChangePercent": round(raw_daily_return * 100, 4),
                    "cumulativeChangePercent": round(calibrated_cumulative * 100, 4),
                    "localChangePercent": round(float(cumulative["localReturn"]) * 100, 4),
                    "coverage": round(float(cumulative["coveredWeight"]), 6),
                    "residualWeight": round(float(cumulative["residualWeight"]), 6),
                    "pricedHoldingCount": int(cumulative["pricedHoldingCount"]),
                    "missingQuoteCount": max(len(holdings) - int(cumulative["pricedHoldingCount"]), 0),
                    "benchmarkSource": str(cumulative["benchmarkSource"]),
                    "benchmarkSymbol": str(cumulative["benchmarkSymbol"]),
                    "benchmarkLabel": str(cumulative.get("benchmarkName") or cumulative["benchmarkSymbol"]),
                    "benchmarkInput": target_benchmark.get('priceInput') if isinstance(target_benchmark, dict) else None,
                    "benchmarkFxInput": target_benchmark.get('fxInput') if isinstance(target_benchmark, dict) else None,
                    "benchmarkComponents": (
                        target_benchmark.get("components", [])
                        if isinstance(target_benchmark, dict)
                        else []
                    ),
                    "holdingContributions": holding_contributions,
                    "holdingContributionPercent": round(holding_contribution, 4),
                    "residualContributionPercent": round(residual_contribution * 100, 4),
                    "benchmarkChangePercent": round(benchmark_change * 100, 4),
                    "benchmarkFxChangePercent": round(benchmark_fx_change * 100, 4),
                    "calibrationContributionPercent": round(calibration_contribution, 4),
                    "model": str(cumulative["model"]),
                    "inputSignature": input_signature,
                    "calibration": calibration,
                    "phase": phase,
                    **({"overnightUntil": max(item["priceInput"].get("overnightUntil", 0) for item in holding_contributions)}
                       if phase == "OVERNIGHT" else {}),
                    "complete": complete,
                    "asOf": as_of,
                    "quoteAsOf": max(quote_timestamps, default=0),
                    "quality": quality,
                }

            pending = projection(pending_target, "pending") if pending_target else None
            # Never switch to carried prices or live FX for an already settled target.
            if pending_target == preview_target:
                preview = {**pending, "kind": "preview"} if pending else None
            else:
                preview = projection(preview_target, "preview") if preview_target > base_date else None
            if not pending and not preview:
                continue
            results[code] = {
                "code": code,
                "modelVersion": FUND_ESTIMATE_MODEL_VERSION,
                "officialNavDate": base_date,
                "officialNav": base_nav,
                "officialChange": official["officialChange"],
                "holdingReportDate": str(supported[0].get("reportDate") or ""),
                "holdingDisclosure": disclosure,
                "holdings": [{
                    **holding,
                    "symbol": holding.get("stockCode", holding.get("symbol", "")),
                    "name": holding.get("stockName", holding.get("name", "")),
                } for holding in holdings],
                "holdingQuotes": {
                    holding["sinaSymbol"]: quotes[holding["sinaSymbol"]]
                    for holding in supported if holding.get("sinaSymbol") in quotes
                },
                "holdingMarketStates": {holding['sinaSymbol']: states[holding['sinaSymbol']]
                                        for holding in supported if holding.get('sinaSymbol') in states},
                "pending": pending,
                "preview": preview,
            }
    return results


def refresh_fund_estimate_snapshots(dashboard_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = build_fund_estimates(dashboard_payload=dashboard_payload)
    publish_fund_details(payload, now_ms())
    stored = store_fund_estimate_snapshots(payload)
    response_cache_clear_prefix("api:fundestimates")
    return {"funds": len(payload), "stored": stored}


def available_fund_estimates(codes: list[str], *, officials: dict[str, Any] | None = None, compact: bool = False) -> dict[str, Any]:
    codes = [code for code in codes if universe_fund_estimate_enabled(code)]
    snapshot = read_dashboard_snapshot(FUND_ESTIMATE_SNAPSHOT_NAME) or {}
    results = {
        code: snapshot[code]
        for code in codes
        if isinstance(snapshot.get(code), dict) and estimate_matches_official(
            snapshot[code], officials.get(code) if officials is not None else read_fund_overview_summary_from_db(code))
    }
    if compact:
        return {code: {key: value for key, value in result.items() if key != '_detailRef'} for code, result in results.items()}
    return {code: detail for code, result in results.items()
            if (detail := read_fund_detail(result['_detailRef']) if result.get('_detailRef') else result) is not None}


def estimate_matches_official(estimate: dict[str, Any], official: dict[str, Any] | None) -> bool:
    nav = finite_number(estimate.get("officialNav"))
    return bool(official and nav is not None and nav > 0
                and estimate.get('modelVersion', FUND_ESTIMATE_MODEL_VERSION) == FUND_ESTIMATE_MODEL_VERSION
                and estimate.get("officialNavDate") == official["navDate"]
                and math.isclose(nav, float(official["nav"]), rel_tol=0, abs_tol=0.0000001))


def fund_card_snapshot(codes: list[str]) -> dict[str, Any]:
    officials = {code: read_fund_overview_summary_from_db(code) for code in codes}
    estimates = available_fund_estimates(codes, officials=officials, compact=True)
    dashboard = read_dashboard_snapshot() or {}
    cards = {}
    card_symbols: set[str] = set()
    for code in codes:
        official = officials[code]
        estimate = estimates.get(code)
        card_holdings = parse_default_fund_holdings_from_constants(code) or (estimate or {}).get('holdings', [])[:10]
        card_symbols.update(str(holding.get('sinaSymbol') or '') for holding in card_holdings)
        card_symbols.update((estimate or {}).get('holdingSymbols', []))
        if estimate and not estimate_matches_official(estimate, official):
            estimate = None
        if estimate:
            estimate = {key: value for key, value in estimate.items() if key not in {"holdings", "holdingQuotes", "holdingMarketStates"}}
            for kind in ("pending", "preview"):
                if isinstance(estimate.get(kind), dict):
                    estimate[kind] = {key: value for key, value in estimate[kind].items()
                                      if key not in {"holdingContributions", "benchmarkComponents"}}
            estimate["officialChange"] = official["officialChange"]
        cards[code] = {"official": official, "estimate": estimate}
    return {
        "schemaVersion": 1, "generatedAt": dashboard.get("generatedAt", 0),
        "fxText": dashboard.get("fxText", ""), "cards": cards,
        "marketStates": {symbol: state for symbol, state in dashboard.get("marketStates", {}).items() if symbol in card_symbols},
    }


def refresh_ecb_fx_history(*, start_date: str | None = None, force_refresh: bool = False) -> int:
    if not start_date:
        latest_date = latest_fx_history_date()
        if latest_date:
            start_date = (datetime.fromisoformat(latest_date).date() - timedelta(days=7)).isoformat()
        else:
            start_date = (datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=6 * 366)).isoformat()
    series = "D.CNY+USD+JPY+KRW+HKD.EUR.SP00.A"
    query = urlencode({"startPeriod": start_date, "format": "csvdata"})
    url = f"https://data-api.ecb.europa.eu/service/data/EXR/{series}?{query}"
    status, _, body = fetch_upstream(
        url,
        referer="https://data.ecb.europa.eu/",
        content_type="text/csv; charset=utf-8",
        cache_key=f"fxhistory:ecb:{start_date}",
        kind="fxhistory",
        ttl_seconds=6 * 60 * 60,
        force_refresh=force_refresh,
    )
    if status >= 400:
        return 0
    return store_ecb_reference_rates(decode_body(body), now_ms())


def refresh_configured_fx_history(*, years: int | None = None) -> int:
    coverage_years = max(years if years is not None else FX_HISTORY_COVERAGE_YEARS, 1)
    target_start = (
        datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=coverage_years * 366)
    ).isoformat()
    summary = fx_history_summary()
    coverage_slack = (datetime.fromisoformat(target_start).date() + timedelta(days=14)).isoformat()
    needs_backfill = any(
        currency not in summary or str(summary[currency].get("startDate") or "") > coverage_slack
        for currency in ("USD", "EUR", "JPY", "KRW", "HKD")
    )
    rows = refresh_ecb_fx_history(
        start_date=target_start if needs_backfill else None,
        force_refresh=True,
    )
    response_cache_clear_prefix("api:datahealth")
    return rows


def parse_default_fund_holdings_from_constants(code: str) -> list[dict[str, Any]]:
    return universe_fund_holdings(code)


def configured_fund_codes_from_constants() -> list[str]:
    return universe_fund_codes()


def configured_sina_symbols_from_constants() -> list[str]:
    return universe_sina_symbols()


def configured_fund_estimate_enabled(code: str) -> bool:
    return universe_fund_estimate_enabled(code)


def configured_quote_symbols() -> list[str]:
    symbols = configured_sina_symbols_from_constants()
    for code in configured_fund_codes_from_constants():
        if not configured_fund_estimate_enabled(code):
            continue
        for holding in read_fund_holdings_from_db(code):
            symbol = str(holding.get("sinaSymbol") or "")
            if universe_quote_supported_symbol(symbol, holding.get("quoteSupported")):
                symbols.append(symbol)
    return sorted(dict.fromkeys(symbols))


def configured_unsupported_quote_symbols() -> list[str]:
    symbols = universe_unsupported_quote_symbols()
    for code in configured_fund_codes_from_constants():
        if not configured_fund_estimate_enabled(code):
            continue
        for holding in read_fund_holdings_from_db(code):
            symbol = str(holding.get("sinaSymbol") or "")
            if SINA_SYMBOL_RE.fullmatch(symbol) and not universe_quote_supported_symbol(
                symbol,
                holding.get("quoteSupported"),
            ):
                symbols.append(symbol)
    return sorted(dict.fromkeys(symbols))


def quote_symbol_groups(symbols: list[str] | None = None) -> tuple[list[str], list[str]]:
    cash: list[str] = []
    continuous: list[str] = []
    for symbol in symbols or configured_quote_symbols():
        market = market_key_for_symbol(symbol)
        if market in {"us_futures", "hk_futures", "jp_futures", "crypto"}:
            continuous.append(symbol)
        else:
            cash.append(symbol)
    return sorted(dict.fromkeys(cash)), sorted(dict.fromkeys(continuous))


def quote_group_refresh_interval(symbols: list[str], now: datetime | None = None) -> int:
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    states = [
        (symbol, market_key_for_symbol(symbol), market_state_for_symbol(symbol, current).get("state"))
        for symbol in symbols
    ]
    continuous_markets = {"us_futures", "hk_futures", "jp_futures", "crypto"}
    if any(state == "live" and market not in continuous_markets for _symbol, market, state in states):
        return 60
    if any(
        state == "live" and market in {"us_futures", "hk_futures", "jp_futures"}
        for _symbol, market, state in states
    ):
        return 2 * 60
    if any(state == "live" and market == "crypto" for _symbol, market, state in states):
        return 5 * 60
    if any(state == "break" for _symbol, _market, state in states):
        return 5 * 60
    for _symbol, market, _state in states:
        if not market or market not in MARKET_CALENDARS:
            continue
        calendar = MARKET_CALENDARS[market]
        local = current.astimezone(ZoneInfo(str(calendar["timezone"])))
        row = market_calendar_row(market, local.strftime("%Y-%m-%d"))
        if not row or row["status"] not in {"open", "half_day"}:
            continue
        minutes = local.hour * 60 + local.minute
        for start_raw, _end_raw in row["sessions"]:
            try:
                starts_in = parse_hhmm(str(start_raw)) - minutes
            except (TypeError, ValueError):
                continue
            if 0 < starts_in <= 30:
                return 60
    return 15 * 60


def configured_market_return_items_from_constants() -> list[str]:
    return universe_market_return_items()


def prewarm_response_cache() -> None:
    result = publish_return_summaries(limit=200)
    print(f"Published return summaries: {result['published']}, failures: {len(result['errors'])}", flush=True)


def fund_nav_upstream_cache_key(code: str) -> str:
    return f"fundnav:{code}"


def fund_nav_api_cache_key(codes: list[str]) -> str:
    return f"api:fundnav:{','.join(sorted(codes))}"


def parse_cached_fund_nav(code: str, max_age_seconds: int) -> Any | None:
    cached = cache_get(fund_nav_upstream_cache_key(code), max_age_seconds)
    if not cached:
        return None
    status, _content_type, body = cached
    if status >= 400:
        return None
    return parse_jsonp_call(decode_body(body), "jsonpgz")


def read_cached_fund_nav_payload(codes: list[str], max_age_seconds: int) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for code in codes:
        parsed = parse_cached_fund_nav(code, max_age_seconds)
        if parsed:
            results[code] = parsed
    return results


def read_fund_nav_fallback_payload(codes: list[str]) -> dict[str, Any]:
    """Represent the latest persisted official NAV in the fundnav wire format."""
    from .config import load_universe
    if not codes:
        return {}
    names = {fund['code']: fund.get('name', '') for fund in load_universe()['funds']}
    with get_conn() as conn:
        names.update({code: name for code, name in conn.execute(
            f"SELECT code,name FROM fund_purchase_status WHERE code IN ({','.join('?' for _ in codes)})",
            codes,
        ) if name})
    results: dict[str, Any] = {}
    for code in codes:
        summary = read_fund_overview_summary_from_db(code)
        if not summary:
            continue
        results[code] = {
            "fundcode": code,
            "name": names.get(code, ""),
            "jzrq": str(summary["navDate"]),
            "dwjz": f'{float(summary["nav"]):.4f}',
            "gsz": "",
            "gszzl": "",
        }
    return results


def available_fund_nav_payload(codes: list[str]) -> tuple[dict[str, Any], list[str]]:
    fallback = read_fund_nav_fallback_payload(codes)
    missing = [code for code in codes if code not in fallback]
    fresh = read_cached_fund_nav_payload(missing, FUND_NAV_CACHE_TTL_SECONDS)
    stale = read_cached_fund_nav_payload(missing, 0)
    payload = {
        code: fallback.get(code) or fresh.get(code) or stale.get(code)
        for code in codes
        if fresh.get(code) or stale.get(code) or fallback.get(code)
    }
    # This is a cache-status hint only. Ordinary reads never schedule fundgz requests.
    needs_refresh = [
        code
        for code in codes
        if code not in fallback and code not in fresh
        and (code in stale or cache_get(fund_nav_upstream_cache_key(code), 15 * 60) is None)
    ]
    return payload, needs_refresh


def fetch_fund_nav_one(code: str, *, force_refresh: bool = False) -> tuple[str, Any | None]:
    try:
        url = f"https://fundgz.1234567.com.cn/js/{quote(code)}.js"
        status, _, body = fetch_upstream(
            url,
            referer="https://fund.eastmoney.com/",
            content_type="text/plain; charset=utf-8",
            cache_key=fund_nav_upstream_cache_key(code),
            kind="fundnav",
            ttl_seconds=FUND_NAV_CACHE_TTL_SECONDS,
            force_refresh=force_refresh,
        )
        if status >= 400:
            return code, None
        return code, parse_jsonp_call(decode_body(body), "jsonpgz")
    except Exception as exc:
        # Never let a single fund's upstream failure escape — it would abort the
        # whole batch in fetch_fund_nav_payload via future.result().
        print(f"[fundnav] failed for {code}: {exc}", flush=True)
        return code, None


def fetch_fund_nav_payload(codes: list[str], *, force_refresh: bool = False) -> dict[str, Any]:
    results: dict[str, Any] = {}
    if not codes:
        return results
    max_workers = min(8, len(codes))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(fetch_fund_nav_one, code, force_refresh=force_refresh) for code in codes]
        for future in as_completed(futures):
            try:
                code, parsed = future.result()
            except Exception as exc:
                # Defensive: fetch_fund_nav_one already swallows errors, but keep
                # the batch resilient against any unexpected worker failure.
                print(f"[fundnav] worker error: {exc}", flush=True)
                continue
            if parsed:
                results[code] = parsed
    return results


def prewarm_fund_nav_cache() -> None:
    """Warm the compatibility API from official NAV storage, without fundgz polling."""
    fund_codes = configured_fund_codes_from_constants()
    if not fund_codes:
        return
    with app.app_context(), task_run("fund_nav") as task:
        payload = read_fund_nav_fallback_payload(fund_codes)
        missing = [code for code in fund_codes if code not in payload]
        if missing:
            task["error"] = f"official NAV missing: {','.join(missing)}"
        response_cache_set(fund_nav_api_cache_key(fund_codes), json_response(payload), FUND_NAV_CACHE_TTL_SECONDS)


def fetch_and_store_purchase_status(*, force_refresh: bool = False) -> None:
    ttl_seconds = 6 * 60 * 60
    query = urlencode(
        {
            "t": "8",
            "page": "1,30000",
            "js": "reData",
            "sort": "fcode,asc",
            "_": int(time.time() * 1000),
        }
    )
    url = f"https://fund.eastmoney.com/Data/Fund_JJJZ_Data.aspx?{query}"
    status, _, body = fetch_upstream(
        url,
        referer="https://fund.eastmoney.com/Fund_sgzt.html",
        content_type="text/plain; charset=utf-8",
        cache_key="fundpurchase:all",
        kind="fundpurchase",
        ttl_seconds=ttl_seconds,
        force_refresh=force_refresh,
    )
    if status < 400:
        store_purchase_status(decode_body(body))


def schedule_purchase_status_refresh() -> None:
    global _FUND_PURCHASE_REFRESHING
    with _FUND_PURCHASE_REFRESH_GUARD:
        if _FUND_PURCHASE_REFRESHING:
            return
        _FUND_PURCHASE_REFRESHING = True

    def refresh() -> None:
        global _FUND_PURCHASE_REFRESHING
        try:
            with app.app_context():
                fetch_and_store_purchase_status(force_refresh=True)
        except Exception as exc:
            print(f"[fundpurchase-refresh] failed: {exc}", flush=True)
        finally:
            with _FUND_PURCHASE_REFRESH_GUARD:
                _FUND_PURCHASE_REFRESHING = False

    threading.Thread(target=refresh, name="fundpurchase-refresh", daemon=True).start()


def prewarm_purchase_status_cache() -> None:
    codes = configured_fund_codes_from_constants()
    if not codes or len(read_purchase_status_from_db(codes, 6 * 60 * 60)) == len(codes):
        return
    fetch_and_store_purchase_status()


def purchase_status_date(raw_date: str, show_days: list[Any]) -> str:
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_date):
        return raw_date
    match = re.match(r"^(\d{2})-(\d{2})$", raw_date)
    if not match:
        return raw_date
    for day in show_days:
        day_text = str(day)
        if day_text.endswith(raw_date):
            return day_text
    year = datetime.now(ZoneInfo("Asia/Shanghai")).year
    return f"{year}-{match.group(1)}-{match.group(2)}"


def parse_purchase_status_text(text: str) -> tuple[list[list[Any]], list[Any]]:
    match = re.search(r"var\s+\w+\s*=\s*(\{.*\})\s*;?\s*$", text, re.S)
    if not match:
        return [], []
    object_text = re.sub(r"(\{|,)\s*([A-Za-z_]\w*)\s*:", r'\1"\2":', match.group(1))
    try:
        parsed = json.loads(object_text)
    except json.JSONDecodeError:
        return [], []
    datas = parsed.get("datas") if isinstance(parsed, dict) else None
    show_days = parsed.get("showday") if isinstance(parsed, dict) else None
    return (datas if isinstance(datas, list) else [], show_days if isinstance(show_days, list) else [])


def store_purchase_status(text: str) -> None:
    rows, show_days = parse_purchase_status_text(text)
    points = []
    fetched_at = now_ms()
    for row in rows:
        if not isinstance(row, list) or len(row) < 13:
            continue
        code = str(row[0] or "")
        if not re.match(r"^\d{6}$", code):
            continue
        points.append(
            (
                code,
                str(row[1] or ""),
                str(row[2] or ""),
                purchase_status_date(str(row[4] or ""), show_days),
                str(row[5] or ""),
                str(row[6] or ""),
                str(row[7] or ""),
                str(row[8] or ""),
                str(row[9] or ""),
                str(row[12] or ""),
                fetched_at,
            )
        )
    if not points:
        return
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO fund_purchase_status(
              code, name, fund_type, nav_date, purchase_status, redeem_status,
              next_open_date, min_purchase, daily_limit, fee_rate, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
              name = excluded.name,
              fund_type = excluded.fund_type,
              nav_date = excluded.nav_date,
              purchase_status = excluded.purchase_status,
              redeem_status = excluded.redeem_status,
              next_open_date = excluded.next_open_date,
              min_purchase = excluded.min_purchase,
              daily_limit = excluded.daily_limit,
              fee_rate = excluded.fee_rate,
              fetched_at = excluded.fetched_at
            """,
            points,
        )


def parse_coinmetrics_bitcoin_history(text: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    data = parsed.get("data") if isinstance(parsed, dict) else None
    if not isinstance(data, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        day = str(item.get("time") or "")[:10]
        try:
            close = float(item.get("PriceUSD") or 0)
        except (TypeError, ValueError):
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and close > 0:
            rows.append({"date": day, "close": close})
    return rows


def parse_binance_bitcoin_history(text: str, *, current_ms: int | None = None) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    cutoff = current_ms if current_ms is not None else now_ms()
    rows: list[dict[str, Any]] = []
    for item in parsed:
        if not isinstance(item, list) or len(item) < 7:
            continue
        try:
            opened_at = int(item[0])
            close = float(item[4])
            closed_at = int(item[6])
        except (TypeError, ValueError):
            continue
        if close <= 0 or closed_at > cutoff:
            continue
        day = datetime.fromtimestamp(opened_at / 1000, ZoneInfo("UTC")).strftime("%Y-%m-%d")
        rows.append({"date": day, "close": close})
    return rows


def store_market_history(source: str, symbol: str, text: str) -> int:
    rows: list[dict[str, Any]] = []
    if source == "nikkei-index":
        from .nikkei_daily import parse_daily
        if symbol != "N225":
            raise ValueError("Unsupported Nikkei index")
        cutoff = latest_completed_trading_day("int_nikkei")
        if not cutoff:
            raise ValueError("Missing completed Japan trading day")
        rows = parse_daily(text, cutoff)
    elif source == "yahoo-index":
        from .index_archives import parse_index_history
        cutoff = latest_completed_trading_day(f"gb_{symbol.lower()}")
        if not cutoff:
            raise ValueError("Missing completed US trading day")
        rows = parse_index_history(text, symbol, cutoff)
    elif source == "sina-cn":
        parsed = json.loads(text)
        rows = parsed if isinstance(parsed, list) else []
    elif source == "sina-us":
        rows = parse_sina_array_jsonp(text)
    elif source == "sina-futures":
        parsed = json.loads(text)
        rows = parsed if isinstance(parsed, list) else []
    elif source == "tencent-hk":
        parsed = json.loads(text)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        symbol_data = data.get(symbol) if isinstance(data, dict) else None
        day_rows = symbol_data.get("day") if isinstance(symbol_data, dict) else None
        if isinstance(day_rows, list):
            for row in day_rows:
                if not isinstance(row, list) or len(row) < 3:
                    continue
                rows.append({"date": row[0], "close": row[2]})
    elif source == "twse-official":
        parsed = json.loads(text)
        data_rows = parsed.get("data") if isinstance(parsed, dict) else None
        if isinstance(data_rows, list):
            for row in data_rows:
                if not isinstance(row, list) or len(row) < 5:
                    continue
                rows.append({
                    "date": str(row[0]).replace("/", "-"),
                    "close": str(row[4]).replace(",", ""),
                })
    elif source == "naver-korea":
        rows = parse_naver_korea_history(text)
    elif source == "coinmetrics-crypto" and symbol == "BTC":
        rows = parse_coinmetrics_bitcoin_history(text)
        if not rows:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            rows = parsed if isinstance(parsed, list) else []

    points = []
    fetched_at = now_ms()
    for row in rows:
        date = str(row.get("day") or row.get("d") or row.get("date") or "")
        try:
            close = float(row.get("close") or row.get("c") or 0)
        except (TypeError, ValueError):
            continue
        if re.match(r"^\d{4}-\d{2}-\d{2}$", date) and close > 0:
            points.append((source, symbol, date, close, fetched_at))
    if not points:
        return 0
    with get_conn() as conn:
        if source == "yahoo-index":
            existing = dict(conn.execute("SELECT date,close FROM market_history WHERE source=? AND symbol=?", (source, symbol)))
            alternate = json.loads(text).get("provider") == "sina"
            if alternate:
                overlap = [point for point in points if point[2] in existing][-10:]
                if len(overlap) < 5:
                    raise ValueError("At least five overlapping sessions are required for an alternate index source")
            for _, _, day, close, _ in (overlap if alternate else points):
                if day in existing and (existing[day] <= 0 or abs(close / existing[day] - 1) > .001):
                    raise ValueError(f"Index closing-price revision requires review: {symbol} {day}")
            if alternate:
                # Only extend the verified series; do not rewrite its original archive or provenance.
                points = [point for point in points if point[2] > max(existing)]
            provider = "sina" if alternate else "yahoo"
            from .index_archives import SOX_SINA_URL, index_history_url
            source_url = SOX_SINA_URL if alternate else index_history_url(symbol)
            conn.executemany(
                """INSERT INTO index_history_provenance(symbol,date,provider,source_url) VALUES (?,?,?,?)
                   ON CONFLICT(symbol,date) DO UPDATE SET provider=excluded.provider,source_url=excluded.source_url""",
                [(symbol, point[2], provider, source_url) for point in points],
            )
        conn.executemany(
            """
            INSERT INTO market_history(source, symbol, date, close, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source, symbol, date) DO UPDATE SET
              close = excluded.close,
              fetched_at = excluded.fetched_at
            """,
            points,
        )
    return len(points)


def parse_naver_korea_history(text: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        try:
            parsed = ast.literal_eval(text.strip())
        except (SyntaxError, ValueError):
            return []
    if not isinstance(parsed, list):
        return []

    rows: list[dict[str, Any]] = []
    for row in parsed:
        if isinstance(row, dict):
            date = str(row.get("date") or "")
            close = row.get("close")
        elif isinstance(row, list) and len(row) >= 5:
            date = str(row[0] or "")
            close = row[4]
        else:
            continue
        if re.fullmatch(r"\d{8}", date):
            date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
        try:
            close_value = float(close)
        except (TypeError, ValueError):
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and close_value > 0:
            rows.append({"date": date, "close": close_value})
    return rows


def stock_history_url(sina_symbol: str) -> tuple[str, str] | None:
    if sina_symbol.startswith("gb_"):
        symbol = sina_symbol[3:].upper()
        return (
            f"https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var%20_=/US_MinKService.getDailyK?symbol={quote(symbol)}",
            "https://finance.sina.com.cn/stock/usstock/",
        )
    if re.match(r"^(sh|sz)\d{6}$", sina_symbol):
        return (
            f"https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketData.getKLineData?symbol={quote(sina_symbol)}&scale=240&ma=no&datalen=1023",
            "https://finance.sina.com.cn/",
        )
    if re.match(r"^hk\d{5}$", sina_symbol):
        symbol = sina_symbol[2:]
        return (
            f"https://quotes.sina.cn/hk/api/jsonp.php/var%20_=/HK_MarketData.getKLine?symbol={quote(symbol)}&scale=240&ma=no&datalen=1023",
            "https://finance.sina.com.cn/stock/hkstock/",
        )
    if re.fullmatch(r"kr\d{6}", sina_symbol):
        return (
            f"https://m.stock.naver.com/api/stock/{sina_symbol[2:]}/price?pageSize=60&page=1",
            "https://m.stock.naver.com/",
        )
    if re.fullmatch(r"jp[A-Za-z0-9]{4}", sina_symbol):
        return (
            f"https://api.stock.naver.com/stock/{sina_symbol[2:]}.T/price?pageSize=60&page=1",
            "https://m.stock.naver.com/",
        )
    return None


def parse_naver_equity_history(text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        date = str(item.get("localTradedAt") or "")[:10]
        close = parse_localized_number(item.get("closePrice"))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and close and close > 0:
            rows.append({"date": date, "close": close})
    return rows


def parse_tencent_hk_equity_history(sina_symbol: str, text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return []
    data = payload.get("data") if isinstance(payload, dict) else None
    symbol_data = data.get(sina_symbol) if isinstance(data, dict) else None
    if not isinstance(symbol_data, dict):
        return []
    raw_rows = symbol_data.get("day")
    basis = "raw"
    if not isinstance(raw_rows, list) or not raw_rows:
        raw_rows = symbol_data.get("qfqday")
        basis = "qfq"
    if not isinstance(raw_rows, list):
        return []
    rows: list[dict[str, Any]] = []
    for row in raw_rows:
        if not isinstance(row, list) or len(row) < 3:
            continue
        date = str(row[0] or "")
        close = safe_float(row[2])
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and close and close > 0:
            rows.append({"date": date, "close": close, "basis": basis, "source": "tencent"})
    return rows


def parse_stock_history_rows(sina_symbol: str, text: str) -> list[dict[str, Any]]:
    if sina_symbol.startswith("gb_"):
        return parse_sina_array_jsonp(text)
    if sina_symbol.startswith("hk"):
        return parse_sina_array_jsonp(text) or parse_tencent_hk_equity_history(sina_symbol, text)
    if re.match(r"^(sh|sz)\d{6}$", sina_symbol):
        parsed = json.loads(text)
        return parsed if isinstance(parsed, list) else []
    if sina_symbol.startswith(("jp", "kr")):
        return parse_naver_equity_history(text)
    return []


def store_stock_history(sina_symbol: str, text: str) -> int:
    rows = parse_stock_history_rows(sina_symbol, text)
    default_source = "naver" if sina_symbol.startswith(("jp", "kr")) else "sina"
    basis_by_date = {str(row.get("day") or row.get("d") or row.get("date") or ""):
                     (str(row.get("basis") or "raw"), str(row.get("source") or default_source)) for row in rows}
    raw_points: list[tuple[str, float]] = []
    for row in rows:
        date = str(row.get("day") or row.get("d") or row.get("date") or "")
        try:
            close = float(row.get("close") or row.get("c") or 0)
        except (TypeError, ValueError):
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and math.isfinite(close) and close > 0 and basis_by_date[date][0] == 'raw':
            raw_points.append((date, close))

    deduped = sorted(dict(raw_points).items())
    if not deduped:
        return 0

    existing: dict[str, float] = {}
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT date, close
            FROM stock_daily_history
            WHERE sina_symbol = ?
            ORDER BY date ASC
            """,
            (sina_symbol,),
        ).fetchall()
    existing = {str(date): float(close) for date, close in rows}

    merged = sorted({**existing, **dict(deduped)}.items())
    previous_close_by_date: dict[str, float] = {}
    previous_close: float | None = None
    for date, close in merged:
        if previous_close is not None and previous_close > 0:
            previous_close_by_date[date] = previous_close
        previous_close = close

    fetched_at = now_ms()
    # Recompute change_percent for each newly upserted date AND for the date
    # immediately following it: backfilling a mid-history day changes the
    # following day's previous close, so its change_percent must be refreshed
    # too, otherwise it keeps a stale value.
    merged_dates = [date for date, _ in merged]
    merged_index = {date: idx for idx, date in enumerate(merged_dates)}
    recompute_dates: set[str] = set()
    for date, _ in deduped:
        recompute_dates.add(date)
        idx = merged_index.get(date)
        if idx is not None and idx + 1 < len(merged_dates):
            recompute_dates.add(merged_dates[idx + 1])

    merged_close = dict(merged)
    points: list[tuple[str, str, float, float, int]] = []
    for date in recompute_dates:
        close = merged_close[date]
        previous = previous_close_by_date.get(date)
        change_percent = ((close - previous) / previous) * 100 if previous and previous > 0 else 0.0
        points.append((sina_symbol, date, close, change_percent, fetched_at))
    # Sort for deterministic ordering.
    points.sort(key=lambda p: p[1])

    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO stock_daily_history(sina_symbol, date, close, change_percent, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(sina_symbol, date) DO UPDATE SET
              close = excluded.close,
              change_percent = excluded.change_percent,
              fetched_at = excluded.fetched_at
            """,
            points,
        )
        conn.executemany("""
            INSERT INTO stock_price_basis VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(sina_symbol,date) DO UPDATE SET basis=excluded.basis,
              source=excluded.source, fetched_at=excluded.fetched_at
        """, [(sina_symbol, day, *basis_by_date[day], fetched_at) for day, _ in deduped])
    return len(deduped)


def fetch_and_store_stock_history(sina_symbol: str, *, refresh: bool = False) -> bool:
    target = stock_history_url(sina_symbol)
    if target is None:
        return False
    url, referer = target
    primary_error = ""
    try:
        status, _, body = fetch_upstream(
            url,
            referer=referer,
            content_type="application/json; charset=utf-8",
            cache_key=f"stockhistory:{sina_symbol}",
            kind="stockhistory",
            ttl_seconds=300,
            force_refresh=refresh,
        )
    except Exception as exc:
        if not sina_symbol.startswith("hk"):
            raise
        primary_error = str(exc)
    else:
        if status < 400:
            try:
                if store_stock_history(sina_symbol, decode_body(body)) > 0:
                    return True
                primary_error = "no valid daily rows"
            except Exception as exc:
                primary_error = str(exc)
        else:
            primary_error = f"HTTP {status}"

    if not sina_symbol.startswith("hk"):
        return False

    fallback_url = (
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        f"?param={quote(sina_symbol)},day,,,1023,"
    )
    try:
        fallback_status, _, fallback_body = fetch_upstream(
            fallback_url,
            referer="https://gu.qq.com/",
            content_type="application/json; charset=utf-8",
            cache_key=f"stockhistory-fallback:tencent-raw:{sina_symbol}",
            kind="stockhistory-fallback",
            ttl_seconds=300,
            force_refresh=refresh,
        )
        if fallback_status >= 400:
            return False
        stored = store_stock_history(sina_symbol, decode_body(fallback_body))
        if stored <= 0:
            return False
        record_upstream_health(
            cache_key=f"stockhistory:{sina_symbol}",
            kind="stockhistory",
            url=fallback_url,
            source="fallback",
            status=fallback_status,
            error=f"Sina HK history unavailable ({primary_error}); used Tencent daily history",
        )
        return True
    except Exception:
        return False


def refresh_fund_valuation_histories() -> dict[str, Any]:
    symbols: list[str] = []
    for code in configured_fund_codes_from_constants():
        if not configured_fund_estimate_enabled(code):
            continue
        holdings = read_fund_holdings_from_db(code) or parse_default_fund_holdings_from_constants(code)
        symbols.extend(
            str(item.get("sinaSymbol") or "")
            for item in holdings
            if stock_history_url(str(item.get("sinaSymbol") or "")) is not None
        )
    normalized_symbols = sorted(dict.fromkeys(symbol for symbol in symbols if symbol))
    updated = 0
    failed: list[str] = []
    errors: list[str] = []

    def refresh_one(symbol: str) -> bool:
        stored = fetch_and_store_stock_history(symbol, refresh=True)
        if stored and re.fullmatch(r"(?:sh|sz)\d{6}", symbol):
            refresh_market_adjustment_factors(symbol)
        return stored

    if normalized_symbols:
        with ThreadPoolExecutor(max_workers=min(8, len(normalized_symbols))) as executor:
            futures = {executor.submit(refresh_one, symbol): symbol for symbol in normalized_symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    if future.result():
                        updated += 1
                    else:
                        failed.append(symbol)
                except Exception as exc:
                    errors.append(f"{symbol}: {exc}")
    try:
        fx_rows = refresh_ecb_fx_history(force_refresh=True)
    except Exception as exc:
        fx_rows = 0
        errors.append(f"fx: {exc}")
    return {
        "checked": len(normalized_symbols),
        "updated": updated,
        "failed": len(failed),
        "sampleFailed": failed[:10],
        "fxRows": fx_rows,
        "errors": errors,
    }


def read_fund_history_from_db(code: str, page_size: int, page_index: int) -> list[dict[str, str]]:
    offset = (page_index - 1) * page_size
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT date, nav, change_percent
            FROM fund_nav_history
            WHERE code = ?
            ORDER BY date DESC
            LIMIT ? OFFSET ?
            """,
            (code, page_size, offset),
        ).fetchall()
    return [
        {
            "FSRQ": str(date),
            "DWJZ": f"{float(nav):.4f}",
            "JZZZL": f"{float(change_percent):.2f}" if change_percent is not None else "",
        }
        for date, nav, change_percent in rows
    ]


def read_fund_overview_summary_from_db(code: str) -> dict[str, Any] | None:
    rows = read_fund_history_from_db(code, 2, 1)
    if not rows:
        return None
    try:
        nav = float(rows[0]["DWJZ"])
    except (KeyError, TypeError, ValueError):
        return None
    official_change = finite_number(rows[0]["JZZZL"])
    return {
        "code": code,
        "navDate": rows[0]["FSRQ"],
        "nav": nav,
        "officialChange": round(official_change, 2) if official_change is not None else None,
    }


FUND_RETURN_RANGES: dict[str, tuple[str, int | None]] = {
    "1w": ("近1周", 7),
    "1m": ("近1月", 30),
    "3m": ("近3月", 90),
    "6m": ("近半年", 182),
    "1y": ("近1年", 365),
    "3y": ("近3年", 365 * 3),
    "5y": ("近5年", 365 * 5),
    "ytd": ("今年", None),
}

MARKET_RETURN_RANGES: dict[str, tuple[str, int | None]] = {
    "1w": ("近1周", 7),
    "1m": ("近1月", 30),
    "3m": ("近3月", 90),
    "6m": ("近半年", 182),
    "1y": ("近1年", 365),
    "3y": ("近3年", 365 * 3),
    "5y": ("近5年", 365 * 5),
    "ytd": ("今年", None),
}


def read_fund_performance_from_db(code: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT h.date, h.nav, h.change_percent, d.accumulated_nav
            FROM fund_nav_history h LEFT JOIN fund_nav_details d
              ON h.code = d.code AND h.date = d.date
            WHERE h.code = ? ORDER BY h.date ASC
            """,
            (code,),
        ).fetchall()
    return fund_performance_rows(rows)


def read_fund_return_summary_from_db(code: str) -> dict[str, Any] | None:
    rows = read_fund_performance_from_db(code)
    by_date = {row["date"]: row for row in rows}
    points = [(row["date"], row["returnValue"]) for row in rows]
    if len(points) < 2:
        return None

    latest_date, latest_nav = points[-1]
    try:
        latest_day = datetime.fromisoformat(latest_date).date()
    except ValueError:
        return None

    def point_on_or_before(target: str) -> tuple[str, float] | None:
        candidate = None
        for item in points:
            if item[0] <= target:
                candidate = item
            else:
                break
        return candidate

    def first_point_on_or_after(target: str) -> tuple[str, float] | None:
        for item in points:
            if item[0] >= target:
                return item
        return None

    ranges: dict[str, Any] = {}
    for key, (label, days) in FUND_RETURN_RANGES.items():
        if days is None:
            year_start = f"{latest_day.year}-01-01"
            start = point_on_or_before(f"{latest_day.year - 1}-12-31")
            if start is None or start[0] == latest_date:
                start = first_point_on_or_after(year_start)
        else:
            target = history_cutoff(latest_day, days).isoformat()
            start = point_on_or_before(target)

        if start is None:
            continue
        start_date, start_nav = start
        if key == '5y' and not daily_range_covered(points, start_date, target):
            continue
        if start_date == latest_date or start_nav <= 0:
            continue
        if by_date[start_date]["returnSegment"] != by_date[latest_date]["returnSegment"]:
            continue
        return_percent = ((latest_nav - start_nav) / start_nav) * 100
        ranges[key] = {
            "key": key,
            "label": label,
            "returnPercent": round(return_percent, 2),
            **history_risk_metrics(points, start_date, latest_date),
            "startDate": start_date,
            "endDate": latest_date,
            "startNav": round(by_date[start_date]["nav"], 4),
            "endNav": round(by_date[latest_date]["nav"], 4),
            "returnBasis": "distributionAdjusted",
        }

    return {
        "code": code,
        "asOf": latest_date,
        "ranges": ranges,
    }


def read_purchase_status_from_db(codes: list[str], max_age_seconds: int | None) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT code, name, fund_type, nav_date, purchase_status, redeem_status,
                   next_open_date, min_purchase, daily_limit, fee_rate, fetched_at
            FROM fund_purchase_status
            WHERE code IN ({placeholders})
            """,
            tuple(codes),
        ).fetchall()
    min_fetched_at = now_ms() - max_age_seconds * 1000 if max_age_seconds is not None else None
    results: dict[str, dict[str, Any]] = {}
    for row in rows:
        (
            code,
            name,
            fund_type,
            nav_date,
            purchase_status,
            redeem_status,
            next_open_date,
            min_purchase,
            daily_limit,
            fee_rate,
            fetched_at,
        ) = row
        if min_fetched_at is not None and int(fetched_at) < min_fetched_at:
            continue
        results[str(code)] = {
            "code": str(code),
            "name": str(name),
            "fundType": str(fund_type),
            "navDate": str(nav_date),
            "purchaseStatus": str(purchase_status),
            "redeemStatus": str(redeem_status),
            "nextOpenDate": str(next_open_date),
            "minPurchase": str(min_purchase),
            "dailyLimit": str(daily_limit),
            "feeRate": str(fee_rate),
            "fetchedAt": int(fetched_at),
        }
    return results


def cn_etf_history_needs_adjustment(source: str, symbol: str) -> bool:
    return source == "sina-cn" and CN_ETF_HISTORY_SYMBOL_RE.fullmatch(symbol) is not None


def refresh_market_adjustment_factors(symbol: str) -> int:
    url = f"https://finance.sina.com.cn/realstock/company/{quote(symbol)}/hfq.js"
    status, _, body = fetch_upstream(
        url, referer="https://finance.sina.com.cn/", content_type="text/plain",
        cache_key=f"market-adjustments:{symbol}", kind="market-adjustments", ttl_seconds=24 * 3600,
    )
    factors = parse_sina_adjustments(decode_body(body)) if status < 400 else []
    if not factors:
        return 0
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO market_adjustment_factors VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, date) DO UPDATE SET factor=excluded.factor,
              shares=excluded.shares, cash=excluded.cash, source=excluded.source,
              fetched_at=excluded.fetched_at
            """,
            [(symbol, row["date"], row["factor"], row["shares"], row["cash"], url, now_ms()) for row in factors],
        )
    response_cache_clear_prefix("api:marketreturns:")
    return len(factors)


def read_market_history_from_db(source: str, symbol: str, *, adjust_corporate_actions: bool = False) -> list[dict[str, float | str]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT date, close
            FROM market_history
            WHERE source = ? AND symbol = ?
            ORDER BY date ASC
            """,
            (source, symbol),
        ).fetchall()
    history_rows = [{"date": str(date), "close": float(close)} for date, close in rows]
    if adjust_corporate_actions and cn_etf_history_needs_adjustment(source, symbol):
        with get_conn() as conn:
            factors = conn.execute(
                "SELECT date, factor, shares, cash FROM market_adjustment_factors WHERE symbol=? ORDER BY date",
                (symbol,),
            ).fetchall()
        return adjusted_market_rows(history_rows, [
            {"date": day, "factor": factor, "shares": shares, "cash": cash}
            for day, factor, shares, cash in factors
        ])
    return history_rows


def latest_market_history_meta(source: str, symbol: str) -> tuple[str | None, int]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT MAX(date), MAX(fetched_at)
            FROM market_history
            WHERE source = ? AND symbol = ?
            """,
            (source, symbol),
        ).fetchone()
    return (str(row[0]) if row and row[0] else None, int(row[1] if row and row[1] else 0))


def ensure_market_history_for_returns(source: str, symbol: str, *, current: datetime | None = None) -> None:
    from .history_refresh import refresh_history_item
    if market_history_should_refresh_for_returns(source, symbol, current=current):
        refresh_history_item(source, symbol, current=current)


def market_history_should_refresh_for_returns(
    source: str,
    symbol: str,
    *,
    current: datetime | None = None,
) -> bool:
    from .history_refresh import retry_is_due
    if not retry_is_due(source, symbol, now_ms()):
        return False
    latest_date, fetched_at = latest_market_history_meta(source, symbol)
    if not latest_date:
        return not fetched_at or now_ms() - fetched_at > HISTORY_AUTO_REFRESH_TTL_MS
    return (
        market_history_is_stale(source, symbol, latest_date, current)
        and now_ms() - fetched_at > HISTORY_AUTO_REFRESH_TTL_MS
    )


def read_market_return_summary_from_db(source: str, symbol: str) -> dict[str, Any] | None:
    from .history_refresh import history_freshness

    rows = read_market_history_from_db(source, symbol, adjust_corporate_actions=True)
    raw_rows = [{"date": row["date"], "close": row.get("rawClose", row["close"])} for row in rows]
    segments = {str(row["date"]): row.get("returnSegment", 0) for row in rows}
    points = [
        (str(row["date"]), float(row["close"]))
        for row in rows
        if float(row["close"]) > 0
    ]
    if len(points) < 2:
        return None

    previous_date, previous_close = points[-2]
    latest_date, latest_close = points[-1]
    raw_by_date = {str(row["date"]): float(row["close"]) for row in raw_rows if float(row["close"]) > 0}
    raw_previous_close = raw_by_date.get(previous_date, previous_close)
    raw_latest_close = raw_by_date.get(latest_date, latest_close)
    try:
        latest_day = datetime.fromisoformat(latest_date).date()
    except ValueError:
        return None

    def point_on_or_before(target: str) -> tuple[str, float] | None:
        candidate = None
        for point in points:
            if point[0] <= target:
                candidate = point
            else:
                break
        return candidate

    def first_point_on_or_after(target: str) -> tuple[str, float] | None:
        for point in points:
            if point[0] >= target:
                return point
        return None

    ranges: dict[str, Any] = {}
    for key, (label, days) in MARKET_RETURN_RANGES.items():
        if days is None:
            year_start = f"{latest_day.year}-01-01"
            start = point_on_or_before(f"{latest_day.year - 1}-12-31")
            if start is None or start[0] == latest_date:
                start = first_point_on_or_after(year_start)
        else:
            target = history_cutoff(latest_day, days).isoformat()
            start = point_on_or_before(target)

        if start is None:
            continue
        start_date, start_close = start
        if key == '5y' and not daily_range_covered(points, start_date, target):
            continue
        if start_date == latest_date or start_close <= 0:
            continue
        if segments[start_date] != segments[latest_date]:
            continue
        return_percent = ((latest_close - start_close) / start_close) * 100
        ranges[key] = {
            "key": key,
            "label": label,
            "returnPercent": round(return_percent, 2),
            **history_risk_metrics(points, start_date, latest_date),
            "startDate": start_date,
            "endDate": latest_date,
            "startClose": round(raw_by_date.get(start_date, start_close), 4),
            "endClose": round(raw_latest_close, 4),
            "startAdjustedClose": round(start_close, 4),
            "endAdjustedClose": round(latest_close, 4),
        }

    latest_return_percent = ((latest_close - previous_close) / previous_close) * 100
    latest_return = {
        "key": "latest",
        "label": "最新",
        "returnPercent": round(latest_return_percent, 2) if segments[previous_date] == segments[latest_date] else None,
        "startDate": previous_date,
        "endDate": latest_date,
        "startClose": round(raw_previous_close, 4),
        "endClose": round(raw_latest_close, 4),
        "startAdjustedClose": round(previous_close, 4),
        "endAdjustedClose": round(latest_close, 4),
    }
    ytd = ranges.get("ytd")
    return {
        "source": source,
        "symbol": symbol,
        "asOf": latest_date,
        "freshness": history_freshness(source, symbol, latest_date),
        "latest": latest_return,
        "ranges": ranges,
        "label": ytd["label"] if ytd else "",
        "returnPercent": ytd["returnPercent"] if ytd else None,
        "startDate": ytd["startDate"] if ytd else "",
        "endDate": latest_date,
        "startClose": ytd["startClose"] if ytd else 0,
        "endClose": round(raw_latest_close, 4),
    }


def clamp_int(raw: str, low: int, high: int, default: int) -> int:
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return default
    return min(max(value, low), high)


def require_arg(name: str) -> str:
    value = request.args.get(name, "")
    if not value:
        raise ValueError(f"Missing {name} parameter")
    return value


def unique_csv_values(raw: str) -> list[str]:
    return list(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))


def require_fund_codes(name: str = "codes", *, max_codes: int = MAX_FUND_CODES_PER_REQUEST) -> list[str]:
    codes = unique_csv_values(require_arg(name))
    if not codes:
        raise ValueError(f"Missing {name} parameter")
    invalid = [code for code in codes if not FUND_CODE_RE.fullmatch(code)]
    if invalid:
        preview = ", ".join(invalid[:3])
        raise ValueError(f"Invalid fund code: {preview}; fund codes must be 6 digits")
    if len(codes) > max_codes:
        raise ValueError(f"Too many fund codes; maximum is {max_codes}")
    configured_codes = set(configured_fund_codes_from_constants())
    if any(code not in configured_codes for code in codes):
        require_fund_management_access()
    return codes


def require_fund_symbol_access(symbols: list[str]) -> None:
    configured_codes = set(configured_fund_codes_from_constants())
    invalid_fund_symbols = [
        symbol for symbol in symbols
        if symbol.startswith("f_") and not FUND_CODE_RE.fullmatch(symbol[2:])
    ]
    if invalid_fund_symbols:
        raise ValueError("Invalid fund quote symbol")
    requested_codes = {
        symbol[2:]
        for symbol in symbols
        if symbol.startswith("f_") and FUND_CODE_RE.fullmatch(symbol[2:])
    }
    if any(code not in configured_codes for code in requested_codes):
        require_fund_management_access()


def require_symbol_list(name: str, *, pattern: re.Pattern[str], max_symbols: int) -> list[str]:
    symbols = unique_csv_values(require_arg(name))
    if not symbols:
        raise ValueError(f"Missing {name} parameter")
    invalid = [symbol for symbol in symbols if not pattern.fullmatch(symbol)]
    if invalid:
        preview = ", ".join(invalid[:3])
        raise ValueError(f"Invalid symbol: {preview}")
    if len(symbols) > max_symbols:
        raise ValueError(f"Too many symbols; maximum is {max_symbols}")
    return symbols


def should_refresh() -> bool:
    return request.args.get("refresh", "").lower() in {"1", "true", "yes"}


def client_rate_key() -> str:
    remote = request.remote_addr or "unknown"
    try:
        trusted = [ipaddress.ip_network(value.strip()) for value in os.environ.get(
            'FUND_VALUATION_TRUSTED_PROXIES', '127.0.0.1/32,::1/128').split(',') if value.strip()]
        address = ipaddress.ip_address(remote)
        # Walk from the connected peer, never accept the unverified leftmost hop.
        forwarded = request.headers.get('X-Forwarded-For', '').split(',')
        if len(forwarded) > 16:
            return remote
        for hop in reversed(forwarded):
            if not any(address in network for network in trusted):
                break
            address = ipaddress.ip_address(hop.strip())
        return str(address)
    except ValueError:
        return remote


def enforce_rate_limit(rule: str) -> None:
    limit, window_seconds = RATE_LIMIT_RULES.get(rule, (0, 0))
    if limit <= 0 or window_seconds <= 0:
        return

    now = time.monotonic()
    bucket_key = f"{rule}:{client_rate_key()}"
    with _RATE_LIMIT_GUARD:
        if bucket_key not in _RATE_LIMIT_BUCKETS and len(_RATE_LIMIT_BUCKETS) >= RATE_LIMIT_MAX_BUCKETS:
            for key in list(_RATE_LIMIT_BUCKETS):
                times = _RATE_LIMIT_BUCKETS[key]
                if not times or now - times[-1] >= 600:
                    _RATE_LIMIT_BUCKETS.pop(key, None)
            if len(_RATE_LIMIT_BUCKETS) >= RATE_LIMIT_MAX_BUCKETS:
                raise TooManyRequests(description='Rate limiter is busy; please retry later')
        bucket = _RATE_LIMIT_BUCKETS.setdefault(bucket_key, deque())
        while bucket and now - bucket[0] >= window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            raise TooManyRequests(description=f"Rate limit exceeded for {rule}; please retry later")
        bucket.append(now)


def bytes_response(body: bytes, *, status: int = 200, content_type: str = "application/json") -> Response:
    response = Response(body, status=status, content_type=content_type)
    response.headers["Cache-Control"] = "public, max-age=30"
    return response


def text_response(text: str, *, status: int = 200, content_type: str = "text/plain; charset=utf-8") -> Response:
    response = Response(text, status=status, content_type=content_type)
    response.headers["Cache-Control"] = "public, max-age=30"
    return response


def json_response(payload: Any, *, status: int = 200) -> Response:
    return app.response_class(
        json.dumps(payload, ensure_ascii=False),
        status=status,
        mimetype="application/json",
    )


def published_json_response(payload: Any) -> Response:
    response = json_response(payload)
    response.headers['X-Cache'] = 'SNAPSHOT'
    response.headers['Cache-Control'] = 'public, max-age=15, stale-if-error=86400'
    response.add_etag()
    return response.make_conditional(request)


def response_cache_get(cache_key: str, ttl_seconds: int) -> Response | None:
    if should_refresh() or ttl_seconds <= 0:
        return None
    now = time.monotonic()
    with _RESPONSE_CACHE_GUARD:
        cached = _RESPONSE_CACHE.get(cache_key)
        if not cached:
            return None
        expires_at, status, content_type, body = cached
        if now >= expires_at:
            _RESPONSE_CACHE.pop(cache_key, None)
            return None
        _RESPONSE_CACHE.move_to_end(cache_key)
    response = bytes_response(body, status=status, content_type=content_type)
    response.headers["X-Cache"] = "HIT"
    return response


def response_cache_set(cache_key: str, response: Response, ttl_seconds: int) -> Response:
    if ttl_seconds <= 0 or response.status_code != 200:
        return response
    body = response.get_data()
    if len(body) > RESPONSE_CACHE_MAX_BYTES:
        with _RESPONSE_CACHE_GUARD:
            _RESPONSE_CACHE.pop(cache_key, None)
        return response
    content_type = response.content_type or "application/json"
    with _RESPONSE_CACHE_GUARD:
        now = time.monotonic()
        for key in list(_RESPONSE_CACHE):
            if _RESPONSE_CACHE[key][0] <= now:
                _RESPONSE_CACHE.pop(key)
        _RESPONSE_CACHE[cache_key] = (
            now + ttl_seconds,
            response.status_code,
            content_type,
            body,
        )
        _RESPONSE_CACHE.move_to_end(cache_key)
        total_bytes = sum(len(entry[3]) for entry in _RESPONSE_CACHE.values())
        while len(_RESPONSE_CACHE) > RESPONSE_CACHE_MAX_ENTRIES or total_bytes > RESPONSE_CACHE_MAX_BYTES:
            _, entry = _RESPONSE_CACHE.popitem(last=False)
            total_bytes -= len(entry[3])
    response.headers["X-Cache"] = "MISS"
    response.headers["Cache-Control"] = (
        f"public, max-age={min(ttl_seconds, 30)}, "
        "stale-while-revalidate=120, stale-if-error=86400"
    )
    return response


def response_cache_clear_prefix(prefix: str) -> None:
    with _RESPONSE_CACHE_GUARD:
        for key in list(_RESPONSE_CACHE):
            if key.startswith(prefix):
                _RESPONSE_CACHE.pop(key, None)


def response_cache_clear_marketreturns_item(item: str) -> None:
    """Invalidate only marketreturns cache entries that include the refreshed item.

    A marketreturns cache key is `api:marketreturns:<comma-joined items>`. Clearing
    the whole prefix would drop entries for every other symbol too; instead drop
    only entries whose item list contains the refreshed `source:symbol`.
    """
    with _RESPONSE_CACHE_GUARD:
        for key in list(_RESPONSE_CACHE):
            if not key.startswith("api:marketreturns:"):
                continue
            items_part = key[len("api:marketreturns:"):]
            if item in items_part.split(","):
                _RESPONSE_CACHE.pop(key, None)


def cached_json_response(cache_key: str, ttl_seconds: int, payload_factory: Any) -> Response:
    cached = response_cache_get(cache_key, ttl_seconds)
    if cached is not None:
        return cached
    lock = upstream_lock(f"response:{cache_key}")
    with lock:
        cached = response_cache_get(cache_key, ttl_seconds)
        if cached is not None:
            return cached
        return response_cache_set(cache_key, json_response(payload_factory()), ttl_seconds)


def cached_text_response(cache_key: str, ttl_seconds: int, text_factory: Any) -> Response:
    cached = response_cache_get(cache_key, ttl_seconds)
    if cached is not None:
        return cached
    lock = upstream_lock(f"response:{cache_key}")
    with lock:
        cached = response_cache_get(cache_key, ttl_seconds)
        if cached is not None:
            return cached
        text, status = text_factory()
        return response_cache_set(cache_key, text_response(text, status=status), ttl_seconds)


def upstream_cache_stats() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT cache_key, fetched_at FROM response_cache").fetchall()
    by_kind: dict[str, int] = {}
    latest_at = 0
    for cache_key, fetched_at in rows:
        kind = str(cache_key).split(":", 1)[0] or "unknown"
        by_kind[kind] = by_kind.get(kind, 0) + 1
        latest_at = max(latest_at, int(fetched_at or 0))
    return {"total": len(rows), "byKind": by_kind, "latestAt": latest_at}


def fund_history_health() -> dict[str, Any]:
    codes = configured_fund_codes_from_constants()
    missing: list[str] = []
    stale: list[str] = []
    latest_dates: list[str] = []
    for code in codes:
        latest_date, fetched_at = latest_fund_history_meta(code)
        if not latest_date:
            missing.append(code)
            continue
        latest_dates.append(latest_date)
        if fund_history_is_stale(latest_date):
            stale.append(code)
    sync = read_dashboard_snapshot(FUND_HISTORY_SYNC_SNAPSHOT_NAME) or {}
    return {
        "total": len(codes),
        "missing": len(missing),
        "stale": len(stale),
        "sampleMissing": missing[:5],
        "sampleStale": stale[:5],
        "latestDate": max(latest_dates) if latest_dates else "",
        "lastSyncAt": int(sync.get("generatedAt") or 0),
        "lastSyncUpdated": int(sync.get("updated") or 0),
        "lastSyncFailed": int(sync.get("failed") or 0),
    }


def market_history_health() -> dict[str, Any]:
    items = configured_market_return_items_from_constants()
    missing: list[str] = []
    stale: list[str] = []
    latest_dates: list[str] = []
    for item in items:
        source, symbol = item.split(":", 1)
        latest_date, fetched_at = latest_market_history_meta(source, symbol)
        if not latest_date:
            missing.append(item)
            continue
        latest_dates.append(latest_date)
        if market_history_is_stale(source, symbol, latest_date):
            stale.append(item)
    return {
        "total": len(items),
        "missing": len(missing),
        "stale": len(stale),
        "sampleMissing": missing[:5],
        "sampleStale": stale[:5],
        "latestDate": max(latest_dates) if latest_dates else "",
    }


def upstream_health_snapshot() -> dict[str, Any]:
    with _UPSTREAM_HEALTH_GUARD:
        rows = sorted(_UPSTREAM_HEALTH.values(), key=lambda item: int(item.get("lastSeenAt", 0)), reverse=True)
    current = now_ms()
    issue_rows = [
        item for item in rows
        if item.get("source") in {"stale", "error", "fallback"}
        and current - int(item.get("lastSeenAt", 0) or 0) <= UPSTREAM_HEALTH_ISSUE_TTL_MS
    ]
    stale_count = sum(1 for item in issue_rows if item.get("source") == "stale")
    fallback_count = sum(1 for item in issue_rows if item.get("source") == "fallback")
    error_count = sum(
        1 for item in issue_rows
        if item.get("source") == "error" or (item.get("source") == "stale" and item.get("error"))
    )
    expired_issue_count = sum(
        1 for item in rows
        if item.get("source") in {"stale", "error", "fallback"} and item not in issue_rows
    )
    return {
        "total": len(rows),
        "staleCount": stale_count,
        "fallbackCount": fallback_count,
        "errorCount": error_count,
        "issueCount": len(issue_rows),
        "expiredIssueCount": expired_issue_count,
        "issues": issue_rows[:8],
        "recent": rows[:12],
    }


def background_refresh_state_snapshot() -> dict[str, Any]:
    with _BACKGROUND_REFRESH_GUARD:
        state = dict(_BACKGROUND_REFRESH_STATE)
    try:
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT owner, lease_until, last_run_at, last_success_at,
                       last_error_at, last_error, run_count
                FROM background_jobs WHERE name = ?
                """,
                (BACKGROUND_JOB_NAME,),
            ).fetchone()
    except sqlite3.Error:
        row = None
    if row:
        state.update({
            "owner": str(row[0]),
            "leaseUntil": int(row[1]),
            "lastRunAt": int(row[2]),
            "lastSuccessAt": int(row[3]),
            "lastErrorAt": int(row[4]),
            "lastError": str(row[5]),
            "runCount": int(row[6]),
        })
    return state


def claim_background_job(
    owner: str,
    *,
    lease_seconds: int | None = None,
    current_ms: int | None = None,
) -> bool:
    current = current_ms if current_ms is not None else now_ms()
    lease_ms = max(lease_seconds or BACKGROUND_REFRESH_INTERVAL_SECONDS * 2, 120) * 1000
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT owner, lease_until FROM background_jobs WHERE name = ?",
            (BACKGROUND_JOB_NAME,),
        ).fetchone()
        if row and str(row[0]) != owner and int(row[1]) > current:
            return False
        conn.execute(
            """
            INSERT INTO background_jobs(
              name, owner, lease_until, last_run_at, last_success_at,
              last_error_at, last_error, run_count
            ) VALUES (?, ?, ?, 0, 0, 0, '', 0)
            ON CONFLICT(name) DO UPDATE SET
              owner = excluded.owner,
              lease_until = excluded.lease_until
            """,
            (BACKGROUND_JOB_NAME, owner, current + lease_ms),
        )
    return True


def release_background_job(owner: str) -> bool:
    with get_conn() as conn:
        cursor = conn.execute(
            "UPDATE background_jobs SET lease_until = 0 WHERE name = ? AND owner = ?",
            (BACKGROUND_JOB_NAME, owner),
        )
    return int(cursor.rowcount) > 0


def build_data_health_payload() -> dict[str, Any]:
    upstream = upstream_health_snapshot()
    fund_history_state = fund_history_health()
    market_history_state = market_history_health()
    degraded = (
        upstream["errorCount"] > 0
        or upstream["staleCount"] > 0
        or upstream["fallbackCount"] > 0
        or fund_history_state["missing"] > 0
        or fund_history_state["stale"] > 0
        or market_history_state["missing"] > 0
        or market_history_state["stale"] > 0
    )
    return {
        "status": "degraded" if degraded else "ok",
        "updatedAt": now_ms(),
        "upstream": upstream,
        "cache": upstream_cache_stats(),
        "fundHistory": fund_history_state,
        "marketHistory": market_history_state,
        "backgroundRefresh": background_refresh_state_snapshot(),
    }


def quote_snapshot_health(now: datetime | None = None) -> dict[str, Any]:
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    current_ms = int(current.timestamp() * 1000)
    symbols = configured_quote_symbols()
    market_symbols = set(configured_market_quote_symbols())
    unsupported_symbols = configured_unsupported_quote_symbols()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT snapshot.symbol, snapshot.captured_at, snapshot.quote_time,
                   snapshot.market_state, snapshot.source, snapshot.price,
                   snapshot.previous_close, snapshot.change_percent,
                   snapshot.validation_status, snapshot.validation_message
            FROM market_quote_latest AS snapshot
            """
        ).fetchall()
    latest_by_symbol = {str(row[0]): row for row in rows}
    issues: list[dict[str, Any]] = []
    fallbacks: list[dict[str, Any]] = []
    healthy = 0
    fallback_count = 0
    for symbol in symbols:
        row = latest_by_symbol.get(symbol)
        current_state = market_state_for_symbol(symbol, current)
        scope = "market" if symbol in market_symbols else "holding"
        if not row:
            issues.append({"symbol": symbol, "scope": scope, "reason": "missing snapshot", "state": current_state["state"]})
            continue
        captured_at = int(row[1])
        age_seconds = max((current_ms - captured_at) // 1000, 0)
        max_age = quote_snapshot_max_age_seconds(symbol, current_state) + 60
        source = str(row[4])
        validation_status = str(row[8])
        if source in {"fallback", "normalized"}:
            fallback_count += 1
            fallbacks.append({
                "symbol": symbol,
                "source": source,
                "quoteTime": str(row[2]),
                "state": current_state["state"],
            })
        reason = ""
        if age_seconds > max_age:
            reason = f"snapshot age {age_seconds}s exceeds {max_age}s"
        elif validation_status != "ok":
            reason = str(row[9]) or validation_status
        if reason:
            issues.append({
                "symbol": symbol,
                "scope": scope,
                "reason": reason,
                "state": current_state["state"],
                "ageSeconds": age_seconds,
                "quoteTime": str(row[2]),
                "source": source,
            })
        else:
            healthy += 1
    market_total = len(market_symbols.intersection(symbols))
    market_issues = sum(issue["scope"] == "market" for issue in issues)
    return {
        "status": "degraded" if issues else "ok",
        "updatedAt": current_ms,
        "total": len(symbols),
        "healthy": healthy,
        "fallbackCount": fallback_count,
        "fallbacks": fallbacks[:20],
        "issueCount": len(issues),
        "marketQuoteTotal": market_total,
        "marketQuoteIssueCount": market_issues,
        "holdingQuoteTotal": len(symbols) - market_total,
        "holdingQuoteIssueCount": len(issues) - market_issues,
        "issues": issues[:20],
        "unsupportedCount": len(unsupported_symbols),
        "unsupported": [
            {"symbol": symbol, "reason": "quote source unavailable"}
            for symbol in unsupported_symbols
        ],
        "retentionDays": QUOTE_SNAPSHOT_RETENTION_DAYS,
    }


def build_public_status_payload(
    quote_state: dict[str, Any] | None = None,
    worker: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if quote_state is None:
        quote_state = quote_snapshot_health()
    if worker is None:
        worker = background_refresh_state_snapshot()
    current_ms = now_ms()
    last_success = int(worker.get("lastSuccessAt", 0) or 0)
    reasons: list[str] = []
    if not last_success or not 0 <= current_ms - last_success <= 20 * 60 * 1000:
        reasons.append("worker-stale")
    if not quote_state["marketQuoteTotal"] or quote_state["marketQuoteIssueCount"]:
        reasons.append("market-quotes")
    # Isolated holding failures remain diagnostic; broad provider failures alert.
    holding_issues = quote_state["holdingQuoteIssueCount"]
    holding_total = quote_state["holdingQuoteTotal"]
    if holding_issues > 0 and holding_issues >= min(3, holding_total) and holding_issues * 10 >= holding_total:
        reasons.append("holding-quotes")
    return {
        "status": "degraded" if reasons else "ok",
        "reasons": reasons,
        "updatedAt": current_ms,
        "quoteIssueCount": quote_state["issueCount"],
        "quoteTotal": quote_state["total"],
        "marketQuoteTotal": quote_state["marketQuoteTotal"],
        "marketQuoteIssueCount": quote_state["marketQuoteIssueCount"],
        "holdingQuoteTotal": quote_state["holdingQuoteTotal"],
        "holdingQuoteIssueCount": holding_issues,
        "workerLastSuccessAt": last_success,
    }


def publish_public_status_snapshot() -> dict[str, Any]:
    payload = build_public_status_payload()
    store_dashboard_snapshot(payload, 'public-status')
    return payload


def read_public_status_payload() -> dict[str, Any]:
    snapshot = read_dashboard_snapshot('public-status')
    worker = background_refresh_state_snapshot()
    if snapshot:
        payload = build_public_status_payload({**snapshot, 'total': snapshot['quoteTotal'],
                                              'issueCount': snapshot['quoteIssueCount']}, worker)
        # Recompute heartbeat freshness even when the persisted quote check is old.
        if not 0 <= now_ms() - int(snapshot.get('generatedAt', 0)) <= 20 * 60_000:
            payload['reasons'].append('status-stale')
            payload['status'] = 'degraded'
        payload['updatedAt'] = snapshot.get('updatedAt', snapshot['generatedAt'])
        return payload
    return {
        'status': 'degraded', 'reasons': ['status-stale'], 'updatedAt': 0,
        'quoteIssueCount': 0, 'quoteTotal': 0,
        'workerLastSuccessAt': int(worker.get('lastSuccessAt', 0) or 0),
    }


def mark_background_refresh(owner: str, *, increment: bool = False, **updates: Any) -> bool:
    column_map = {
        "lastRunAt": "last_run_at",
        "lastSuccessAt": "last_success_at",
        "lastErrorAt": "last_error_at",
        "lastError": "last_error",
    }
    assignments: list[str] = ["run_count = run_count + 1"] if increment else []
    values: list[Any] = []
    for key, value in updates.items():
        column = column_map.get(key)
        if column:
            assignments.append(f"{column} = ?")
            values.append(value)
    if not assignments:
        return False
    with get_conn() as conn:
        cursor = conn.execute(f"UPDATE background_jobs SET {', '.join(assignments)} WHERE name = ? AND owner = ? AND lease_until > ?",
                              [*values, BACKGROUND_JOB_NAME, owner, now_ms()])
    return bool(cursor.rowcount)


def refresh_configured_fund_history() -> list[str]:
    errors: list[str] = []
    full_backfill_started = False
    for code in configured_fund_codes_from_constants():
        try:
            refresh_fund_disclosure_metadata(code)
        except Exception as exc:
            errors.append(f"fund disclosure {code}: {exc}")
        try:
            latest_date, _fetched_at = latest_fund_history_meta(code)
            row_count = count_fund_history_rows(code)
            if row_count <= FUND_HISTORY_AUTO_REFRESH_ROWS + 20 and not full_backfill_started:
                fetch_and_store_fund_history(code, MAX_FUND_HISTORY_REFRESH_ROWS, refresh=True)
                full_backfill_started = True
            elif latest_date:
                fetch_and_store_fund_history(code, FUND_HISTORY_AUTO_REFRESH_ROWS, refresh=True)
            else:
                fetch_and_store_fund_history(code, FUND_HISTORY_AUTO_REFRESH_ROWS, refresh=True)
        except Exception as exc:
            errors.append(f"fund {code}: {exc}")
    invalidate_fund_history_response_caches()
    return errors


def refresh_configured_market_history() -> list[str]:
    from .history_refresh import read_sync_states
    errors: list[str] = []
    items = configured_market_return_items_from_constants()
    # Retain existing archives with low-frequency checks, without fetching them on page reads.
    archived = [item for item in sorted(archived_market_return_items())
                if latest_market_history_meta(*item.split(':', 1))[0]]
    failed_items: set[str] = set()
    for item in [*items, *archived]:
        try:
            source, symbol = item.split(":", 1)
            if cn_etf_history_needs_adjustment(source, symbol):
                try:
                    refresh_market_adjustment_factors(symbol)
                except Exception as exc:
                    errors.append(f"adjustment {symbol}: {exc}")
            ensure_market_history_for_returns(source, symbol)
        except Exception as exc:
            failed_items.add(item)
            errors.append(f"market {item}: {exc}")
    # Backoff is not recovery. Keep unresolved failures visible on skipped cycles.
    states = read_sync_states()
    for item in items:
        state = states.get(item)
        if item in failed_items or not state or not state['error']:
            continue
        source, symbol = item.split(':', 1)
        latest, _ = latest_market_history_meta(source, symbol)
        if market_history_is_stale(source, symbol, latest):
            errors.append(f"market {item}: {state['error']}")
    return errors


def run_background_refresh_once(owner: str = "manual") -> bool:
    if not claim_background_job(owner):
        return False
    now = now_ms()
    mark_background_refresh(owner, lastRunAt=now, increment=True)

    errors: list[str] = []
    try:
        history_result = refresh_latest_fund_history()
        errors.extend(f"fund-history-latest: {error}" for error in history_result["errors"])
    except Exception as exc:
        errors.append(f"fund-history-latest: {exc}")
    errors.extend(refresh_configured_market_history())
    try:
        prewarm_response_cache()
    except Exception as exc:
        errors.append(f"prewarm: {exc}")
    try:
        prewarm_fund_nav_cache()
    except Exception as exc:
        errors.append(f"fundnav: {exc}")
    try:
        holdings_result = refresh_latest_fund_holdings()
        errors.extend(f"fund-holdings: {error}" for error in holdings_result["errors"])
    except Exception as exc:
        errors.append(f"fund-holdings: {exc}")
    try:
        symbols = configured_quote_symbols()
        if symbols:
            build_dashboard_payload(symbols, [], "")
            snapshot_health = quote_snapshot_health()
            if snapshot_health["issueCount"]:
                print(
                    f"[quote-diagnostics] {snapshot_health['issueCount']}/{snapshot_health['total']} issues",
                    flush=True,
                )
    except Exception as exc:
        errors.append(f"quotes: {exc}")
    try:
        prune_quote_snapshots()
    except Exception as exc:
        errors.append(f"snapshot-prune: {exc}")

    response_cache_clear_prefix("api:datahealth")
    if errors:
        mark_background_refresh(owner, lastErrorAt=now_ms(), lastError="; ".join(errors[:5])[:480])
    else:
        mark_background_refresh(owner, lastSuccessAt=now_ms(), lastError="")
    return True


def prune_in_memory_caches() -> None:
    """Evict idle/expired entries from the unbounded in-memory dicts.

    Long-running processes otherwise leak per-cache-key locks, rate-limit
    buckets, and response-cache entries that are never revisited.
    """
    now = time.monotonic()
    # Rate-limit buckets: drop buckets with no entries in the last 10 min.
    with _RATE_LIMIT_GUARD:
        for key in list(_RATE_LIMIT_BUCKETS):
            bucket = _RATE_LIMIT_BUCKETS[key]
            if not bucket or now - bucket[-1] > 600:
                _RATE_LIMIT_BUCKETS.pop(key, None)
    # Response cache: drop expired entries (lazy TTL check on access misses
    # unrevisited keys, so proactively drop anything past its deadline).
    with _RESPONSE_CACHE_GUARD:
        for key in list(_RESPONSE_CACHE):
            entry = _RESPONSE_CACHE.get(key)
            if entry and entry[0] <= now:
                _RESPONSE_CACHE.pop(key, None)
    health_cutoff = now_ms() - max(UPSTREAM_HEALTH_ISSUE_TTL_MS * 4, 24 * 60 * 60 * 1000)
    with _UPSTREAM_HEALTH_GUARD:
        for key in list(_UPSTREAM_HEALTH):
            if int(_UPSTREAM_HEALTH[key].get("lastSeenAt", 0) or 0) < health_cutoff:
                _UPSTREAM_HEALTH.pop(key, None)
    # Locks live while a caller holds or awaits them; weak entries disappear
    # only after the last strong reference, preserving single-flight safety.


def background_refresh_loop(owner: str | None = None) -> None:
    worker_owner = owner or f"embedded:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    with app.app_context():
        while True:
            run_background_refresh_once(worker_owner)
            prune_in_memory_caches()
            time.sleep(max(BACKGROUND_REFRESH_INTERVAL_SECONDS, 60))


def start_background_refresh_scheduler() -> None:
    if os.environ.get("FUND_VALUATION_BACKGROUND_REFRESH", "0") != "1":
        return
    with _BACKGROUND_REFRESH_GUARD:
        if _BACKGROUND_REFRESH_STATE.get("started"):
            return
        _BACKGROUND_REFRESH_STATE["started"] = True
    worker = threading.Thread(target=background_refresh_loop, daemon=True, name="fund-valuation-refresh")
    worker.start()


@app.before_request
def mark_request_start() -> None:
    g.request_started_at = time.perf_counter()
    incoming_request_id = request.headers.get("X-Request-ID", "")
    g.request_id = incoming_request_id if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", incoming_request_id) else uuid.uuid4().hex
    if request.method != 'OPTIONS' and (should_refresh() or request.args.get('now')):
        require_maintenance_access()
        enforce_rate_limit('maintenance')


def require_maintenance_access() -> None:
    expected = configured_token('FUND_VALUATION_DIAGNOSTICS_TOKEN')
    supplied = request.headers.get('X-Diagnostics-Token', '').strip()
    if expected and hmac.compare_digest(expected, supplied):
        return
    fund_route = request.path in {'/api/fundnav', '/api/fundhistory', '/api/fundholdings', '/api/fundprofiles', '/api/fundpurchase'}
    fund_quotes = request.path == '/api/sina' and all(
        symbol.startswith('f_') for symbol in unique_csv_values(request.args.get('list', ''))
    ) and bool(request.args.get('list'))
    if (fund_route or fund_quotes) and not request.args.get('now') and fund_management_enabled():
        token = configured_token('FUND_VALUATION_FUND_MANAGEMENT_TOKEN')
        supplied = request.headers.get('X-Fund-Management-Token', '').strip()
        if token and hmac.compare_digest(token, supplied):
            return
    raise Forbidden('Maintenance authorization required')


@app.after_request
def add_response_headers(response: Response) -> Response:
    started_at = getattr(g, "request_started_at", None)
    if isinstance(started_at, float):
        elapsed_ms = (time.perf_counter() - started_at) * 1000
        response.headers["X-Elapsed-ms"] = f"{elapsed_ms:.1f}"
        route = request.url_rule.rule if request.url_rule else '<unmatched>'
        cache_status = response.headers.get("X-Cache", "")
        REQUEST_METRICS.record(route, response.status_code, elapsed_ms, cache_status)
        if elapsed_ms >= SLOW_REQUEST_LOG_MS:
            log_event(
                "slow_request",
                requestId=getattr(g, "request_id", ""),
                method=request.method,
                route=route,
                status=response.status_code,
                durationMs=round(elapsed_ms, 1),
                cache=cache_status or "NONE",
            )
    response.headers["X-Request-ID"] = getattr(g, "request_id", "")
    response.headers["X-API-Schema-Version"] = str(API_SCHEMA_VERSION)
    origins = {value.strip() for value in os.environ.get('FUND_VALUATION_CORS_ORIGINS', '').split(',') if value.strip()}
    origin = request.headers.get('Origin', '')
    if origin and origin in origins:
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type, X-Diagnostics-Token, X-Fund-Management-Token'
        response.headers['Access-Control-Expose-Headers'] = 'X-Request-ID, X-Elapsed-ms, X-API-Schema-Version, X-Cache'
    if origin or origins:
        response.vary.add('Origin')
    if should_refresh() or request.args.get('now') or response.status_code >= 400:
        response.headers['Cache-Control'] = 'no-store'
    if (request.headers.get('X-Diagnostics-Token') or request.headers.get('X-Fund-Management-Token')
            or request.path.startswith(('/api/diagnostics/', '/api/fund-management/'))):
        response.headers['Cache-Control'] = 'private, no-store'
        response.vary.update(('X-Diagnostics-Token', 'X-Fund-Management-Token'))
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    if (request.method == 'GET' and response.status_code == 200
            and request.path in {'/api/dashboard', '/api/overview', '/api/status', '/api/fundnav',
                                 '/api/fundestimates', '/api/marketstates', '/api/datahealth'}
            and 'no-store' not in response.headers.get('Cache-Control', '')):
        response.add_etag()
        response.make_conditional(request)
    if response.status_code == 429:
        response.headers['Retry-After'] = '60'
    return response


@app.errorhandler(Exception)
def handle_error(exc: Exception) -> Response:
    if isinstance(exc, HTTPException):
        return json_response({"error": exc.description}, status=exc.code or 500)
    if isinstance(exc, ValueError):
        return json_response({"error": str(exc) or "Invalid request"}, status=400)
    # Do not echo str(exc) for unexpected errors — it may leak upstream URLs/paths.
    log_event(
        "request_error",
        requestId=getattr(g, "request_id", ""),
        route=request.path,
        exception=type(exc).__name__,
        message=str(exc)[:300],
    )
    return json_response({"error": "Upstream data error"}, status=502)


@app.get("/api/health")
def health() -> Response:
    return jsonify({"ok": True})


@app.get("/api/meta")
def api_meta() -> Response:
    enforce_rate_limit("meta")
    return jsonify({
        "apiSchemaVersion": API_SCHEMA_VERSION,
        "dashboardSchemaVersion": DASHBOARD_SCHEMA_VERSION,
        "fundManagementMode": fund_management_mode(),
    })


@app.post("/api/fund-management/verify")
def verify_fund_management() -> Response:
    enforce_rate_limit("fund_management_auth")
    require_fund_management_access()
    return jsonify({"ok": True, "mode": fund_management_mode()})


@app.get("/api/ready")
def readiness() -> Response:
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1").fetchone()
            database_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.Error:
        return jsonify({"ready": False, "database": "unavailable"}), 503
    if database_version != SCHEMA_VERSION:
        return jsonify({"ready": False, "database": "migration-required", "schemaVersion": database_version}), 503
    worker = background_refresh_state_snapshot()
    return jsonify({
        "ready": True,
        "database": "ok",
        "schemaVersion": database_version,
        "workerLastSuccessAt": int(worker.get("lastSuccessAt", 0) or 0),
    })


@app.get("/api/datahealth")
def data_health() -> Response:
    enforce_rate_limit("datahealth")
    payload = read_dashboard_snapshot('data-health-public')
    return json_response(payload or {'status': 'pending', 'updatedAt': 0})


@app.get("/api/status")
def public_status() -> Response:
    enforce_rate_limit("status")
    return cached_json_response("api:status:snapshot", 30, read_public_status_payload)


@app.get("/api/diagnostics/quotes")
def quote_diagnostics() -> Response:
    enforce_rate_limit("diagnostics")
    expected_token = configured_token("FUND_VALUATION_DIAGNOSTICS_TOKEN")
    provided_token = request.headers.get("X-Diagnostics-Token", "")
    if not expected_token or not hmac.compare_digest(provided_token, expected_token):
        return json_response({"error": "Forbidden"}, status=403)
    payload = quote_snapshot_health()
    payload["backgroundRefresh"] = background_refresh_state_snapshot()
    payload["publicStatus"] = build_public_status_payload(payload, payload["backgroundRefresh"])
    payload["requestMetrics"] = REQUEST_METRICS.snapshot()
    payload["workerTasks"] = worker_task_snapshot()
    payload["valuationQuality"] = read_dashboard_snapshot("valuation-quality")
    payload["fxHistory"] = fx_history_summary()
    payload["historyCoverage"] = historical_data_coverage()
    payload['dataHealth'] = read_dashboard_snapshot('data-health-worker') or {'status': 'pending', 'updatedAt': 0}
    payload['calendarCoverage'] = calendar_coverage()
    return json_response(payload)


@app.get("/api/sina")
def sina() -> Response:
    enforce_rate_limit("sina")
    refresh = should_refresh()
    symbol_list = sorted(require_symbol_list(
        "list",
        pattern=SINA_SYMBOL_RE,
        max_symbols=MAX_SINA_SYMBOLS_PER_REQUEST,
    ))
    require_fund_symbol_access(symbol_list)
    symbols = ",".join(symbol_list)
    now_arg = request.args.get("now", "")
    def build() -> tuple[str, int]:
        now = parse_market_now(now_arg)
        states = {symbol: market_state_for_symbol(symbol, now) for symbol in symbol_list}
        max_ages = {
            symbol: quote_snapshot_max_age_seconds(symbol, states[symbol])
            for symbol in symbol_list
        }
        snapshot_text, missing = read_latest_quote_snapshot_text(
            symbol_list,
            max_age_seconds=20 * 60,
            max_age_by_symbol=max_ages,
        )
        fx_lines = quote_lines_by_symbol(str((read_dashboard_snapshot() or {}).get("fxText") or ""))
        snapshot_text += "".join(fx_lines[symbol] + "\n" for symbol in missing if symbol in fx_lines)
        missing = [symbol for symbol in missing if symbol not in fx_lines]
        fetched_text = ""
        status = 200
        if missing and refresh:
            missing_key = ",".join(missing)
            cached_fx = cache_get(f"sina:{missing_key}", 30 * 60) if all(symbol.startswith("fx_") for symbol in missing) else None
            if cached_fx:
                fetched_text = decode_body(cached_fx[2])
            else:
                status, fetched_text = fetch_market_quote_text(missing)
        sanitized_fresh = snapshot_text
        if missing and refresh:
            sanitized_fresh += sanitize_sina_quote_text(append_eastmoney_global_quotes(fetched_text, missing), missing, now)
        resolved_symbols = set(quote_lines_by_symbol(sanitized_fresh))
        snapshot_symbols = [
            symbol for symbol in missing
            if market_key_for_symbol(symbol) and symbol in resolved_symbols
        ]
        if snapshot_symbols and refresh:
            store_quote_snapshots(fetched_text, sanitized_fresh, snapshot_symbols, states, now)
        unresolved = [symbol for symbol in symbol_list if symbol not in resolved_symbols]
        stale_text, _ = read_latest_quote_snapshot_text(unresolved)
        if stale_text and refresh:
            for symbol in quote_lines_by_symbol(stale_text):
                record_quote_health(symbol, "stale", "latest valid snapshot used after upstream miss")
        sanitized = sanitized_fresh + stale_text
        return sanitized, status
    return cached_text_response(f"api:sina:{int(refresh)}:{now_arg}:{symbols}", 15, build)


@app.get("/api/marketstates")
def market_states() -> Response:
    enforce_rate_limit("marketstates")
    symbols = sorted(require_symbol_list(
        "symbols",
        pattern=SINA_SYMBOL_RE,
        max_symbols=MAX_MARKET_STATE_SYMBOLS_PER_REQUEST,
    ))
    now_arg = request.args.get("now", "")
    cache_key = f"api:marketstates:{now_arg}:{','.join(symbols)}"

    def build() -> dict[str, Any]:
        now = parse_market_now(now_arg)
        return {symbol: market_state_for_symbol(symbol, now) for symbol in symbols}

    return cached_json_response(cache_key, 15, build)


def build_dashboard_payload(
    symbols: list[str],
    currencies: list[str],
    now_arg: str,
    *,
    allow_upstream: bool = True,
) -> dict[str, Any]:
    now = parse_market_now(now_arg)
    market_states = {symbol: market_state_for_symbol(symbol, now) for symbol in symbols}
    sina_text = ""
    captured_times: dict[str, int] = {}
    if symbols:
        if allow_upstream:
            missing_symbols = symbols
        else:
            max_ages = {
                symbol: quote_snapshot_max_age_seconds(symbol, market_states[symbol])
                for symbol in symbols
            }
            sina_text, missing_symbols = read_latest_quote_snapshot_text(
                symbols,
                max_age_seconds=20 * 60,
                max_age_by_symbol=max_ages,
                captured_times=captured_times,
            )
        if missing_symbols and allow_upstream:
            status, fetched_text = fetch_market_quote_text(missing_symbols)
            if status < 400:
                sina_text += fetched_text
    raw_sina_text = sina_text
    fresh_sina_text = (sanitize_sina_quote_text(append_eastmoney_global_quotes(sina_text, symbols), symbols, now)
                       if allow_upstream else sina_text)
    resolved_symbols = set(quote_lines_by_symbol(fresh_sina_text))
    stale_symbols = [symbol for symbol in symbols if symbol not in resolved_symbols]
    stale_text, _ = read_latest_quote_snapshot_text(stale_symbols, captured_times=captured_times)
    if stale_text and allow_upstream:
        for symbol in quote_lines_by_symbol(stale_text):
            record_quote_health(symbol, "stale", "latest valid snapshot used after upstream miss")
    sina_text = fresh_sina_text + stale_text

    fx_text = ""
    fx_symbols = {
        "USD": "fx_susdcny",
        "EUR": "fx_seurcny",
        "JPY": "fx_sjpycny",
        "KRW": "fx_skrwcny",
        "HKD": "fx_shkdcny",
    }
    requested_fx_symbols = [fx_symbols[currency] for currency in currencies if currency in fx_symbols]
    if requested_fx_symbols:
        joined_fx_symbols = ",".join(requested_fx_symbols)
        cached_fx = None if allow_upstream else cache_get(f"sina:{joined_fx_symbols}", 0, read_only=True)
        if cached_fx:
            fx_text = decode_body(cached_fx[2])
        elif allow_upstream:
            status, _, body = fetch_upstream(
                f"https://hq.sinajs.cn/list={joined_fx_symbols}",
                referer="https://finance.sina.com.cn/",
                content_type="text/plain; charset=utf-8",
                cache_key=f"sina:{joined_fx_symbols}",
                kind="sina",
                ttl_seconds=30,
            )
            if status < 400:
                fx_text = decode_body(body)
        if fx_text and allow_upstream:
            store_fx_daily_history(fx_text)

    try:
        captured_symbols = [symbol for symbol in symbols if allow_upstream and symbol in resolved_symbols]
        if captured_symbols:
            store_quote_snapshots(raw_sina_text, fresh_sina_text, captured_symbols, market_states, now)
    except Exception as exc:
        print(f"[quote-snapshot] failed: {exc}", flush=True)
    return validate_dashboard_payload({
        "schemaVersion": DASHBOARD_SCHEMA_VERSION,
        "quotesText": sina_text,
        "quotes": normalize_quote_text(sina_text, int(now.timestamp() * 1000), captured_times),
        "fxText": fx_text,
        "marketStates": market_states,
    })


DASHBOARD_SNAPSHOT_NAME = "configured"
DISPLAY_FX_CURRENCIES = ["EUR", "HKD", "JPY", "KRW", "USD"]


def store_dashboard_snapshot(payload: dict[str, Any], name: str = DASHBOARD_SNAPSHOT_NAME) -> None:
    generated_at = now_ms()
    stored = dict(payload)
    stored.pop('generatedAt', None)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO dashboard_snapshots(name, payload, generated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
              payload = excluded.payload,
              generated_at = excluded.generated_at
            """,
            (name, encode_payload(stored), generated_at),
        )


def read_dashboard_snapshot(name: str = DASHBOARD_SNAPSHOT_NAME) -> dict[str, Any] | None:
    return read_snapshot(name)


def filter_dashboard_snapshot(
    payload: dict[str, Any],
    symbols: list[str],
    currencies: list[str],
) -> dict[str, Any]:
    requested_symbols = set(symbols)
    quote_lines = quote_lines_by_symbol(str(payload.get("quotesText") or ""))
    quotes = payload.get("quotes") if isinstance(payload.get("quotes"), dict) else {}
    states = payload.get("marketStates") if isinstance(payload.get("marketStates"), dict) else {}
    fx_symbols = {
        "USD": "fx_susdcny",
        "EUR": "fx_seurcny",
        "JPY": "fx_sjpycny",
        "KRW": "fx_skrwcny",
        "HKD": "fx_shkdcny",
    }
    requested_fx = {fx_symbols[currency] for currency in currencies if currency in fx_symbols}
    fx_lines = quote_lines_by_symbol(str(payload.get("fxText") or ""))
    filtered_quote_text = "\n".join(
        quote_lines[symbol] for symbol in symbols if symbol in quote_lines
    )
    filtered_fx_text = "\n".join(
        fx_lines[symbol] for symbol in requested_fx if symbol in fx_lines
    )
    return validate_dashboard_payload({
        "schemaVersion": DASHBOARD_SCHEMA_VERSION,
        "generatedAt": int(payload.get("generatedAt") or 0),
        "quotesText": filtered_quote_text + ("\n" if filtered_quote_text else ""),
        "quotes": {symbol: value for symbol, value in quotes.items() if symbol in requested_symbols},
        "fxText": filtered_fx_text + ("\n" if filtered_fx_text else ""),
        "marketStates": {symbol: value for symbol, value in states.items() if symbol in requested_symbols},
    })


def publish_dashboard_snapshot() -> dict[str, Any]:
    symbols = configured_quote_symbols()
    payload = build_dashboard_payload(
        symbols,
        DISPLAY_FX_CURRENCIES,
        "",
        allow_upstream=False,
    )
    store_dashboard_snapshot(payload)
    return payload


@app.get("/api/dashboard")
def dashboard() -> Response:
    enforce_rate_limit("dashboard")
    currencies = sorted(dict.fromkeys(
        currency
        for currency in request.args.get("currencies", "").split(",")
        if currency in {"USD", "EUR", "JPY", "KRW", "HKD"}
    ))
    symbols = sorted(require_symbol_list(
        "symbols", pattern=SINA_SYMBOL_RE, max_symbols=MAX_SINA_SYMBOLS_PER_REQUEST,
    )) if request.args.get("symbols") or not currencies else []
    now_arg = request.args.get("now", "")
    cache_key = f"api:dashboard:{now_arg}:{','.join(currencies)}:{','.join(symbols)}"

    def build() -> dict[str, Any]:
        snapshot = read_dashboard_snapshot() if not now_arg else None
        if snapshot:
            return filter_dashboard_snapshot(snapshot, symbols, currencies)
        return build_dashboard_payload(symbols, currencies, now_arg, allow_upstream=False)

    if should_refresh():
        response = json_response(build())
        response.headers["Cache-Control"] = "no-store"
        return response
    return cached_json_response(cache_key, 30, build)


@app.get("/api/overview")
def overview() -> Response:
    enforce_rate_limit("overview")
    symbols = sorted(require_symbol_list(
        "symbols",
        pattern=SINA_SYMBOL_RE,
        max_symbols=MAX_SINA_SYMBOLS_PER_REQUEST,
    ))
    currencies = sorted(dict.fromkeys(
        currency
        for currency in request.args.get("currencies", "").split(",")
        if currency in {"USD", "EUR", "JPY", "KRW", "HKD"}
    ))
    fund_codes = require_fund_codes("fundCodes")
    now_arg = request.args.get("now", "")
    cache_key = f"api:overview:{now_arg}:{','.join(currencies)}:{','.join(fund_codes)}:{','.join(symbols)}"

    def build() -> dict[str, Any]:
        snapshot = read_dashboard_snapshot() if not now_arg else None
        payload = filter_dashboard_snapshot(snapshot, symbols, currencies) if snapshot else build_dashboard_payload(
            symbols,
            currencies,
            now_arg,
            allow_upstream=False,
        )
        payload["fundSummaries"] = {
            code: summary
            for code in fund_codes
            if (summary := read_fund_overview_summary_from_db(code))
        }
        return payload

    if should_refresh():
        response = json_response(build())
        response.headers["Cache-Control"] = "no-store"
        return response
    return cached_json_response(cache_key, 30, build)


@app.get("/api/fundnav")
def fund_nav() -> Response:
    enforce_rate_limit("fundnav")
    codes = require_fund_codes()
    refresh = should_refresh()
    if refresh:
        payload = read_fund_nav_fallback_payload(codes)
        missing = [code for code in codes if code not in payload]
        if missing:
            payload.update(fetch_fund_nav_payload(missing))
        return response_cache_set(
            fund_nav_api_cache_key(codes),
            json_response(payload),
            FUND_NAV_CACHE_TTL_SECONDS,
        )
    cache_key = fund_nav_api_cache_key(codes)
    cached = response_cache_get(cache_key, FUND_NAV_CACHE_TTL_SECONDS)
    if cached is not None:
        return cached

    lock = upstream_lock(f"response:{cache_key}")
    with lock:
        cached = response_cache_get(cache_key, FUND_NAV_CACHE_TTL_SECONDS)
        if cached is not None:
            return cached

        payload, needs_refresh = available_fund_nav_payload(codes)
        if payload:
            response = response_cache_set(cache_key, json_response(payload), FUND_NAV_CACHE_TTL_SECONDS)
            response.headers["X-Cache"] = "STALE" if needs_refresh else "HIT"
            response.headers["Cache-Control"] = "public, max-age=5"
            return response

        return response_cache_set(cache_key, json_response({}), FUND_NAV_CACHE_TTL_SECONDS)


@app.get("/api/fundholdings")
def fund_holdings() -> Response:
    enforce_rate_limit("fundholdings")
    codes = require_fund_codes()
    refresh = should_refresh()
    if refresh:
        enforce_rate_limit("fundholdings_refresh")
    results: dict[str, Any] = {}
    for code in codes:
        cached_rows = read_fund_holdings_from_db(code)
        if not refresh:
            if cached_rows:
                results[code] = cached_rows
            continue

        configured_rows = configured_portfolio_holdings(code)
        if configured_rows:
            store_fund_holdings(code, configured_rows)
            results[code] = read_fund_holdings_from_db(code)
            continue
        source_code = fund_holdings_source_code(code)
        query = urlencode({
            "type": "jjcc",
            "code": source_code,
            "topline": 1000,
            "year": "",
            "month": "",
        })
        url = f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?{query}"
        status, _, body = fetch_upstream(
            url,
            referer=f"https://fundf10.eastmoney.com/ccmx_{quote(source_code)}.html",
            content_type="text/plain; charset=utf-8",
            cache_key=f"fundholdings:expanded:{source_code}",
            kind="fundholdings",
            ttl_seconds=86400,
            force_refresh=refresh,
        )
        if status >= 400:
            if cached_rows:
                results[code] = cached_rows
            continue

        parsed_rows = parse_fund_holdings(code, decode_body(body))
        report_date = str(parsed_rows[0].get("reportDate") or "") if parsed_rows else ""
        if parsed_rows and current_fund_holding_report_date(report_date):
            store_fund_holdings(code, parsed_rows)
            persisted_rows = read_fund_holdings_from_db(code)
            if persisted_rows:
                results[code] = persisted_rows
        elif cached_rows:
            results[code] = cached_rows
    return json_response(results)


@app.post("/api/fundvaluationbasis")
def fund_valuation_basis() -> Response:
    enforce_rate_limit("fundvaluationbasis")
    if request.content_length is not None and request.content_length > 64 * 1024:
        return json_response({"error": "Request body too large"}, status=413)
    payload = request.get_json(silent=True)
    raw_items = payload.get("funds") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list) or len(raw_items) > MAX_FUND_CODES_PER_REQUEST:
        return json_response({"error": "Invalid funds"}, status=400)

    items: list[dict[str, Any]] = []
    total_symbols = 0
    for raw in raw_items:
        if not isinstance(raw, dict):
            return json_response({"error": "Invalid fund item"}, status=400)
        code = str(raw.get("code") or "")
        nav_date = str(raw.get("navDate") or "")
        symbols = raw.get("symbols")
        currencies = raw.get("currencies")
        if not FUND_CODE_RE.fullmatch(code) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", nav_date):
            return json_response({"error": "Invalid fund code or NAV date"}, status=400)
        if not isinstance(symbols, list) or not isinstance(currencies, list):
            return json_response({"error": "Invalid valuation symbols"}, status=400)
        normalized_symbols = sorted(dict.fromkeys(str(value) for value in symbols))
        normalized_currencies = sorted(dict.fromkeys(str(value) for value in currencies))
        total_symbols += len(normalized_symbols)
        if (
            len(normalized_symbols) > 30
            or total_symbols > 1000
            or any(not SINA_SYMBOL_RE.fullmatch(symbol) for symbol in normalized_symbols)
            or any(currency not in {"CNY", "USD", "EUR", "JPY", "KRW", "HKD"} for currency in normalized_currencies)
        ):
            return json_response({"error": "Invalid valuation symbols"}, status=400)
        items.append({
            "code": code,
            "navDate": nav_date,
            "symbols": normalized_symbols,
            "currencies": normalized_currencies,
        })
    configured_codes = set(configured_fund_codes_from_constants())
    if any(item["code"] not in configured_codes for item in items):
        require_fund_management_access()
    return json_response(read_fund_valuation_basis(items))


@app.get("/api/fundestimates")
def fund_estimates() -> Response:
    enforce_rate_limit("fundestimates")
    codes = require_fund_codes()
    if snapshot_id := request.args.get("snapshot"):
        if len(codes) != 1 or not re.fullmatch(r"[a-f0-9]{24}", snapshot_id):
            return json_response({"error": "Invalid snapshot identifier"}, status=400)
        snapshot = read_fund_detail(f"fund-detail:{codes[0]}:{snapshot_id}")
        if not snapshot:
            return json_response({"error": "Snapshot expired; refresh the fund card"}, status=409)
        return json_response({codes[0]: snapshot})
    if request.args.get("view") == "cards":
        return cached_json_response(f"api:fundestimates:cards:{','.join(sorted(codes))}", 15, lambda: fund_card_snapshot(codes))
    cache_key = f"api:fundestimates:{','.join(sorted(codes))}"
    return cached_json_response(cache_key, 15, lambda: available_fund_estimates(codes))


@app.get("/api/fundhistory")
def fund_history() -> Response:
    enforce_rate_limit("fundhistory")
    codes = require_fund_codes()
    page_size = clamp_int(request.args.get("pageSize", "2"), 2, 5000, 2)
    page_index = max(clamp_int(request.args.get("pageIndex", "1"), 1, 100000, 1), 1)
    refresh = should_refresh()
    if refresh:
        enforce_rate_limit("fundhistory_refresh")
    results: dict[str, Any] = {}
    for code in codes:
        cached_rows = read_fund_history_from_db(code, page_size, page_index)
        if not refresh:
            if cached_rows:
                results[code] = cached_rows
            continue

        target_count = min(page_size * page_index, MAX_FUND_HISTORY_REFRESH_ROWS)
        fetch_and_store_fund_history(code, target_count, refresh=refresh)
        merged_rows = read_fund_history_from_db(code, page_size, page_index)
        if merged_rows:
            results[code] = merged_rows
        elif cached_rows:
            results[code] = cached_rows
    if request.args.get("performance") == "1":
        for code, rows in results.items():
            performance = {row["date"]: row for row in read_fund_performance_from_db(code)}
            for row in rows:
                point = performance.get(row["FSRQ"])
                if point:
                    row.update({key: point[key] for key in ("returnValue", "returnSegment", "adjusted")})
    return json_response(results)


@app.get("/api/fundreturns")
def fund_returns() -> Response:
    enforce_rate_limit("fundreturns")
    codes = require_fund_codes()
    return published_json_response(read_return_summaries('fund', codes))


@app.get("/api/fundprofiles")
def fund_profiles() -> Response:
    enforce_rate_limit("fundprofiles")
    codes = require_fund_codes()
    refresh = should_refresh()
    if refresh:
        enforce_rate_limit("fundprofiles_refresh")
        refresh_fund_profiles(codes, force_refresh=True)
    results = read_fund_profiles_from_db(codes)
    return json_response(results)


@app.get("/api/fundpurchase")
def fund_purchase() -> Response:
    enforce_rate_limit("fundpurchase")
    codes = require_fund_codes()
    ttl_seconds = 6 * 60 * 60
    refresh = should_refresh()
    if refresh:
        enforce_rate_limit("fundpurchase_refresh")

    cached_results = read_purchase_status_from_db(codes, ttl_seconds)
    if not refresh and len(cached_results) >= len(set(codes)):
        return json_response(cached_results)

    if refresh:
        fetch_and_store_purchase_status(force_refresh=True)
        return json_response(read_purchase_status_from_db(codes, ttl_seconds))

    stale_results = read_purchase_status_from_db(codes, None)
    if stale_results:
        response = json_response(stale_results)
        response.headers["X-Cache"] = "STALE"
        response.headers["Cache-Control"] = "public, max-age=60"
        return response

    return json_response({})


def market_history_url(source: str, symbol: str) -> tuple[str, str]:
    if source == "nikkei-index":
        from .nikkei_daily import DAILY_URL
        if symbol != "N225":
            raise ValueError("Unsupported Nikkei index")
        return DAILY_URL, "https://indexes.nikkei.co.jp/"
    if source == "yahoo-index":
        from .index_archives import index_history_url
        latest, _ = latest_market_history_meta(source, symbol)
        return index_history_url(symbol, latest), "https://finance.yahoo.com/"
    if source == "sina-cn":
        return (
            f"https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketData.getKLineData?symbol={quote(symbol)}&scale=240&ma=no&datalen=1023",
            "https://finance.sina.com.cn/",
        )
    if source == "sina-us":
        return (
            f"https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var%20_=/US_MinKService.getDailyK?symbol={quote(symbol)}",
            "https://finance.sina.com.cn/stock/usstock/",
        )
    if source == "sina-futures":
        return (
            f"https://stock2.finance.sina.com.cn/futures/api/json.php/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={quote(symbol)}",
            "https://finance.sina.com.cn/futures/",
        )
    if source == "tencent-hk":
        return (
            f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={quote(symbol)},day,,,1023",
            "https://gu.qq.com/",
        )
    if source == "twse-official" and symbol == "TWII":
        month = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m01")
        return (
            f"https://www.twse.com.tw/rwd/en/TAIEX/MI_5MINS_HIST?date={month}&response=json",
            "https://www.twse.com.tw/en/indices/taiex/mi-5min-hist.html",
        )
    if source == "naver-korea" and symbol == "KOSPI":
        current = datetime.now(ZoneInfo("Asia/Shanghai"))
        start = f"{current.year - 10}0101"
        end = current.strftime("%Y%m%d")
        query = urlencode({
            "symbol": symbol,
            "requestType": 1,
            "startTime": start,
            "endTime": end,
            "timeframe": "day",
        })
        return (
            f"https://api.finance.naver.com/siseJson.naver?{query}",
            "https://finance.naver.com/sise/sise_index.naver?code=KOSPI",
        )
    if source == "coinmetrics-crypto" and symbol == "BTC":
        query = urlencode({
            "assets": "btc",
            "metrics": "PriceUSD",
            "frequency": "1d",
            "start_time": "2010-01-01",
            "end_time": datetime.now(ZoneInfo("UTC")).date().isoformat(),
            "page_size": 10000,
        })
        return (
            f"https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?{query}",
            "https://docs.coinmetrics.io/",
        )
    raise ValueError("Unsupported source")


def binance_bitcoin_history_text(ttl_seconds: int, *, force_refresh: bool) -> str | None:
    start = datetime(2010, 1, 1, tzinfo=ZoneInfo("UTC"))
    current_ms = now_ms()
    by_date: dict[str, dict[str, Any]] = {}
    for _page in range(8):
        start_ms = int(start.timestamp() * 1000)
        query = urlencode({
            "symbol": "BTCUSDT",
            "interval": "1d",
            "limit": 1000,
            "startTime": start_ms,
        })
        status, _, body = fetch_upstream(
            f"https://data-api.binance.vision/api/v3/klines?{query}",
            referer="https://data.binance.vision/",
            content_type="application/json; charset=utf-8",
            cache_key=f"markethistory-fallback:binance:BTC:{start.strftime('%Y-%m-%d')}",
            kind="markethistory-fallback",
            ttl_seconds=ttl_seconds,
            force_refresh=force_refresh,
        )
        if status >= 400:
            break
        try:
            raw_rows = json.loads(decode_body(body))
        except json.JSONDecodeError:
            break
        if not isinstance(raw_rows, list) or not raw_rows:
            break
        for row in parse_binance_bitcoin_history(decode_body(body), current_ms=current_ms):
            by_date[str(row["date"])] = row
        try:
            next_open_ms = int(raw_rows[-1][0]) + 24 * 60 * 60 * 1000
        except (IndexError, TypeError, ValueError):
            break
        if len(raw_rows) < 1000 or next_open_ms > current_ms:
            break
        start = datetime.fromtimestamp(next_open_ms / 1000, ZoneInfo("UTC"))
    return json.dumps(list(by_date.values()), ensure_ascii=False) if by_date else None


def eastmoney_kospi_history_text(ttl_seconds: int, *, force_refresh: bool) -> str | None:
    query = urlencode({
        "secid": "100.KS11",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56",
        "klt": "101",
        "fqt": "0",
        "end": "20500101",
        "lmt": "3000",
    })
    payload = fetch_eastmoney_json(
        f"https://push2his.eastmoney.com/api/qt/stock/kline/get?{query}",
        cache_key="markethistory-fallback:eastmoney:100.KS11",
        kind="markethistory-fallback",
        ttl_seconds=0 if force_refresh else ttl_seconds,
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    klines = data.get("klines") if isinstance(data, dict) else None
    if not isinstance(klines, list):
        return None
    rows: list[dict[str, Any]] = []
    for raw in klines:
        fields = str(raw).split(",")
        if len(fields) < 3 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields[0]):
            continue
        try:
            close = float(fields[2])
        except (TypeError, ValueError):
            continue
        if close > 0:
            rows.append({"date": fields[0], "close": close})
    return json.dumps(rows, ensure_ascii=False) if rows else None


def fetch_market_history_payload(
    source: str,
    symbol: str,
    *,
    ttl_seconds: int,
    force_refresh: bool = False,
) -> tuple[int, str, bytes]:
    if source == "yahoo-index" and symbol == "SOX":
        from .index_archives import fetch_sina_sox
        # The full Yahoo archive remains the identity anchor; Sina extends it after overlap validation.
        with get_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM market_history WHERE source=? AND symbol=?", (source, symbol),
            ).fetchone()[0]
        if count >= 5:
            try:
                return fetch_sina_sox(ttl_seconds=ttl_seconds, force_refresh=force_refresh)
            except Exception:
                pass  # Retain the original source when Sina cannot be reached or parsed.
    url, referer = market_history_url(source, symbol)
    try:
        status, content_type, body = fetch_upstream(
            url,
            referer=referer,
            content_type="application/json; charset=utf-8",
            cache_key=f"markethistory:{source}:{symbol}",
            kind="markethistory",
            ttl_seconds=ttl_seconds,
            force_refresh=force_refresh,
        )
    except Exception:
        if source not in {"naver-korea", "coinmetrics-crypto"}:
            raise
        status, content_type, body = 599, "application/json; charset=utf-8", b""

    if source == "nikkei-index" and status < 400:
        return status, "text/csv; charset=utf-8", body.decode("cp932").encode("utf-8")

    if source == "coinmetrics-crypto":
        primary_rows = parse_coinmetrics_bitcoin_history(decode_body(body)) if status < 400 else []
        if primary_rows:
            return status, content_type, body
        record_upstream_health(
            cache_key=f"markethistory:{source}:{symbol}",
            kind="markethistory",
            url=url,
            source="error",
            status=status,
            error="Coin Metrics returned no valid Bitcoin daily history",
        )
        if read_market_history_from_db(source, symbol):
            return 599, content_type, body
        fallback = binance_bitcoin_history_text(ttl_seconds, force_refresh=force_refresh)
        if not fallback:
            return 599, content_type, body
        fallback_body = fallback.encode("utf-8")
        cache_put(
            f"markethistory:{source}:{symbol}",
            "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d",
            200,
            "application/json; charset=utf-8",
            fallback_body,
        )
        record_upstream_health(
            cache_key=f"markethistory:{source}:{symbol}",
            kind="markethistory",
            url="https://data-api.binance.vision/api/v3/klines",
            source="fallback",
            status=200,
            error="Coin Metrics unavailable; initialized Bitcoin history from Binance BTCUSDT",
        )
        return 200, "application/json; charset=utf-8", fallback_body

    if source != "naver-korea" or (status < 400 and parse_naver_korea_history(decode_body(body))):
        return status, content_type, body

    fallback = eastmoney_kospi_history_text(ttl_seconds, force_refresh=force_refresh)
    if not fallback:
        return status, content_type, body
    fallback_body = fallback.encode("utf-8")
    cache_put(
        f"markethistory:{source}:{symbol}",
        "https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=100.KS11",
        200,
        "application/json; charset=utf-8",
        fallback_body,
    )
    return 200, "application/json; charset=utf-8", fallback_body


def refresh_twse_history(months: int = 1, *, force_refresh: bool = False) -> int:
    current = datetime.now(ZoneInfo("Asia/Shanghai"))
    stored = 0
    for months_back in range(max(1, months)):
        month_index = current.year * 12 + current.month - 1 - months_back
        year, zero_based_month = divmod(month_index, 12)
        month_key = f"{year:04d}{zero_based_month + 1:02d}01"
        status, _, body = fetch_upstream(
            f"https://www.twse.com.tw/rwd/en/TAIEX/MI_5MINS_HIST?date={month_key}&response=json",
            referer="https://www.twse.com.tw/en/indices/taiex/mi-5min-hist.html",
            content_type="application/json; charset=utf-8",
            cache_key=f"markethistory:twse-official:TWII:{month_key}",
            kind="markethistory",
            ttl_seconds=300,
            force_refresh=force_refresh,
        )
        if status < 400:
            stored += store_market_history("twse-official", "TWII", decode_body(body))
        if months > 1:
            time.sleep(0.1)
    return stored


@app.get("/api/longhistory")
def long_history_snapshot() -> Response:
    from .long_history import SNAPSHOT_PREFIX, assets
    symbol = request.args.get("symbol", "catalog")
    if symbol != "catalog" and symbol not in {item["id"] for item in assets()}:
        return json_response({"error": "Unsupported historical asset"}, status=400)
    with get_conn() as conn:
        row = conn.execute("SELECT payload FROM dashboard_snapshots WHERE name=?", (SNAPSHOT_PREFIX + symbol,)).fetchone()
    if not row:
        response = json_response({"schemaVersion": 1, "status": "preparing"}, status=202)
        response.headers["Cache-Control"] = "no-store"
        return response
    response = app.response_class(row[0], mimetype="application/json")
    response.headers["Cache-Control"] = "public, max-age=300"
    response.add_etag()
    return response.make_conditional(request)


@app.get("/api/markethistory")
def market_history() -> Response:
    enforce_rate_limit("markethistory")
    source = require_arg("source")
    symbol = require_arg("symbol")
    if source not in MARKET_HISTORY_SOURCES:
        raise ValueError("Unsupported source")
    if not MARKET_HISTORY_SYMBOL_RE.fullmatch(symbol):
        raise ValueError("Invalid symbol")
    refresh = should_refresh()
    if refresh:
        enforce_rate_limit("markethistory_refresh")
    if not refresh:
        return json_response(read_market_history_from_db(source, symbol, adjust_corporate_actions=True))
    cached_rows = read_market_history_from_db(source, symbol)

    status, content_type, body = fetch_market_history_payload(
        source,
        symbol,
        ttl_seconds=300,
        force_refresh=refresh,
    )
    if status >= 400:
        if cached_rows:
            return json_response(cached_rows)
        return bytes_response(body, status=status, content_type=content_type)

    try:
        stored_count = store_market_history(source, symbol, decode_body(body))
    except Exception:
        if cached_rows:
            return json_response(read_market_history_from_db(source, symbol, adjust_corporate_actions=True) or cached_rows)
    else:
        if stored_count == 0 and cached_rows:
            return json_response(read_market_history_from_db(source, symbol, adjust_corporate_actions=True) or cached_rows)
        if source in {"naver-korea", "coinmetrics-crypto", "yahoo-index", "nikkei-index"}:
            return json_response(read_market_history_from_db(source, symbol))
        if cn_etf_history_needs_adjustment(source, symbol):
            return json_response(read_market_history_from_db(source, symbol, adjust_corporate_actions=True))
    return bytes_response(body, status=status, content_type=content_type)


@app.get("/api/marketreturns")
def market_returns() -> Response:
    enforce_rate_limit("marketreturns")
    items = request.args.get("items", "")
    normalized_items: list[str] = []
    for item in [part for part in items.split(",") if part]:
        pieces = item.split(":", 1)
        if len(pieces) != 2:
            continue
        source, symbol = pieces
        if source not in MARKET_HISTORY_SOURCES:
            continue
        if not MARKET_HISTORY_SYMBOL_RE.fullmatch(symbol):
            continue
        normalized_items.append(f"{source}:{symbol}")
    normalized_items = sorted(dict.fromkeys(normalized_items))
    if len(normalized_items) > 160:
        raise ValueError('Too many market items')
    return published_json_response(read_return_summaries('market', normalized_items))


def main() -> None:
    parser = argparse.ArgumentParser(description="Fund valuation Flask data backend")
    parser.add_argument("--host", default=os.environ.get("FUND_VALUATION_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("FUND_VALUATION_PORT", "8000")))
    parser.add_argument("--debug", action="store_true", default=os.environ.get("FLASK_DEBUG") == "1")
    args = parser.parse_args()

    ensure_storage()
    if os.environ.get("FUND_VALUATION_PREWARM", "1") != "0":
        with app.app_context():
            prewarm_response_cache()
            prewarm_fund_nav_cache()
    if not args.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        start_background_refresh_scheduler()
    print(f"Flask backend listening on http://{args.host}:{args.port}")
    print(f"SQLite database: {DB_PATH}")
    app.run(host=args.host, port=args.port, debug=args.debug, threaded=True)


if __name__ == "__main__":
    main()
