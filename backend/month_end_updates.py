"""Append verified Yahoo month ends without replacing an established price series."""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from .config import ROOT_DIR
from .index_archives import INDEX_SYMBOLS, parse_index_history
from .long_history import OFFLINE_METALS, completed_cutoff, completed_months, missing_months
from .long_history_sources import parse_yahoo
from .storage import get_conn

SYMBOLS = {**OFFLINE_METALS, **{key: INDEX_SYMBOLS[key] for key in ('RUT', 'OEX')}}
NY = ZoneInfo('America/New_York')


def chart_url(symbol: str, start: date, end: date) -> str:
    def stamp(day):
        return int(datetime.combine(day, time.min, NY).timestamp())
    return 'https://query1.finance.yahoo.com/v8/finance/chart/' + quote(symbol, safe='') + '?' + urlencode({
        'interval': '1d', 'period1': stamp(start), 'period2': stamp(end + timedelta(days=1)),
    })


def append_verified(asset, rows, url, now):
    """First two rows must be existing, identical observations; inserts are atomic per instrument."""
    cutoff = completed_cutoff(asset, now)
    if len(rows) < 3 or asset['id'] not in SYMBOLS:
        raise ValueError('Missing month-end anchors or unsupported instrument')
    points = []
    for day, close in rows:
        trading_day = date.fromisoformat(day)
        if (trading_day.isoformat() != day or trading_day.weekday() > 4 or isinstance(close, bool)
                or not isinstance(close, (int, float)) or not math.isfinite(close) or close <= 0):
            raise ValueError('Invalid month-end observation')
        points.append({'period': day[:7], 'date': day, 'source': 'yahoo', 'close': close})
    periods = [point['period'] for point in points]
    if (periods != sorted(set(periods)) or missing_months(points, rows[-1][0])
            or len(completed_months(points, asset, now)) != len(rows)):
        raise ValueError(f'Nonconsecutive or incomplete month ends (cutoff {cutoff})')
    pending = []
    key = asset['id']
    with get_conn() as conn:
        conn.execute('BEGIN IMMEDIATE')
        existing = {p: (day, close, source, complete) for p, day, close, source, complete in conn.execute(
            'SELECT period,date,close,source,month_complete FROM long_market_history '
            'WHERE asset_id=? AND period BETWEEN ? AND ?', (key, periods[0], periods[-1]))}
        if any(period not in existing for period in periods[:2]):
            return 0  # Never bootstrap a short archive without its original history.
        for (day, close), period in zip(rows, periods):
            old = existing.get(period)
            if old:
                if old[0] != day or old[2:] != ('yahoo', 1) or not math.isclose(old[1], close, rel_tol=1e-10):
                    raise ValueError(f'Conflicting {key} month end {period}; existing history retained')
            else:
                pending.append((key, period, day, close, 'yahoo', url, int(now.timestamp() * 1000), 1))
        conn.executemany('INSERT INTO long_market_history '
                         '(asset_id,period,date,close,source,source_url,fetched_at,month_complete) '
                         'VALUES (?,?,?,?,?,?,?,?)', pending)
    return len(pending)


def apply_reviewed(asset, now):
    entry = json.loads((ROOT_DIR / 'config/reviewed_month_ends.json').read_text())[asset['id']]
    rows = entry['rows']
    if entry['symbol'] != SYMBOLS[asset['id']]:
        raise ValueError('Reviewed symbol does not match the archive')
    end = date.fromisoformat(rows[-1][0])
    if rows[-1][0][:7] > completed_cutoff(asset, now)[:7]:
        return 0
    return append_verified(asset, rows, chart_url(entry['symbol'], date.fromisoformat(rows[0][0]).replace(day=1), end), now)


def sync_tail(asset, points, cutoff, now):
    """Use two small daily windows for a verified contiguous archive. None means a full import is needed."""
    from .server import fetch_upstream
    gaps = missing_months(points, cutoff)
    if (len(points) < 2 or not gaps or len(gaps) > 12 or gaps[0] <= points[-1]['period']
            or any(p['source'] != 'yahoo' or not p['monthComplete'] for p in points[-2:])):
        return None
    key = asset['id']
    symbol = SYMBOLS[key]
    end = date.fromisoformat(cutoff)
    start = date.fromisoformat(points[-2]['period'] + '-01')
    expected = [p['period'] for p in points[-2:]] + gaps
    windows = []
    for day in (1, 15):
        url = chart_url(symbol, start.replace(day=day), end)
        status, _, body = fetch_upstream(url, referer='https://finance.yahoo.com/', content_type='application/json',
            cache_key=f'longhistory-tail:{key}:{start:%Y-%m}:{end:%Y-%m}:{day}', kind='longhistory',
            ttl_seconds=86400, use_requests=True)
        if status != 200:
            raise ValueError(f'{key} daily archive HTTP {status}')
        if key in OFFLINE_METALS:
            daily = parse_yahoo(body.decode(), symbol, url, interval='1d')
        else:
            daily = [dict(p, period=p['date'][:7], source='yahoo')
                     for p in parse_index_history(body.decode(), key, cutoff)]
        if len({p['date'] for p in daily}) != len(daily):
            raise ValueError(f'Duplicate {key} daily dates')
        monthly = completed_months(daily, asset, now)
        if [p['period'] for p in monthly] != expected:
            raise ValueError(f'Missing completed {key} month ends')
        windows.append([(p['date'], p['close']) for p in monthly])
    if windows[0] != windows[1]:
        raise ValueError(f'{key} archive windows disagree')
    return append_verified(asset, windows[0], chart_url(symbol, start, end), now)
