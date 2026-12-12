"""Offline benchmark sensitivity check. Uses settled forecasts, never modifies forecasts or weights."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

from backend.estimation import eligible_daily_sample


def candidate_errors(row, prices):
    """Only compare same-day raw returns whose original residual can be reproduced."""
    if not eligible_daily_sample(row) or row['comparison_date'] != row['base_nav_date']:
        return None
    symbol = row['benchmark_symbol']
    other = '.INX' if symbol == '.NDX' else '.NDX'
    try:
        weight = float(row['residual_weight'])
        fx = 1 + float(json.loads(row['details_json'])['benchmarkFxChangePercent']) / 100
        if not 0 < weight <= 1 or not math.isfinite(fx) or fx <= 0:
            return None

        def contribution(key):
            start = prices[key, row['comparison_date']]
            end = prices[key, row['target_date']]
            return weight * (fx * end / start - 1) * 100

        original, alternative = contribution(symbol), contribution(other)
        if not math.isfinite(alternative) or not abs(original - row['residual_contribution']) <= 0.02:
            return None
        error = row['raw_change'] - row['actual_change']
        delta = alternative - original
        return {'current': abs(error), 'blend': abs(error + delta / 2), 'alternative': abs(error + delta)}
    except (ValueError, TypeError, KeyError, ZeroDivisionError):
        return None


def evaluate(samples):
    """Reserve the latest third. Leave seven days between selection and evaluation for NAV publication."""
    result = {'matched': len(samples), 'holdingPeriods': len({s[1] for s in samples if s[1]})}
    if len(samples) < 30:
        return result
    test = samples[-(len(samples) // 3):]
    cutoff = date.fromisoformat(test[0][0]) - timedelta(days=7)
    train = [errors for day, _, errors in samples if date.fromisoformat(day) < cutoff]
    if len(train) < 15:
        return result
    selected = min(train[0], key=lambda name: mean(errors[name] for errors in train))

    def metrics(name):
        values = sorted(errors[name] for _, _, errors in test)
        return {'maePp': round(mean(values), 4), 'p90Pp': round(values[math.ceil(len(values) * .9) - 1], 4)}

    return {**result, 'training': len(train), 'holdout': len(test), 'holdoutFrom': test[0][0],
            'selected': selected, 'original': metrics('current'), 'candidate': metrics(selected)}


def benchmark_review(path: Path, days: int = 150, as_of: date | None = None):
    end = as_of or date.today()
    start = (end - timedelta(days=max(1, days) - 1)).isoformat()
    groups = defaultdict(list)
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        prices = {(symbol, day): price for symbol, day, price in db.execute("""
            SELECT symbol,date,close FROM market_history
            WHERE source='sina-us' AND symbol IN ('.INX','.NDX') AND date BETWEEN date(?,'-31 days') AND ?
        """, (start, end.isoformat())) if price and price > 0 and math.isfinite(price)}
        for row in db.execute("""
            SELECT s.*, (SELECT MAX(h.date) FROM fund_nav_history h
               WHERE h.code=s.code AND h.date<s.target_date) AS previous_nav_date
            FROM fund_estimate_snapshots s
            WHERE estimate_kind='pending' AND estimate_model='holdingsBenchmark'
              AND benchmark_source='sina-us' AND benchmark_symbol IN ('.INX','.NDX')
              AND actual_change IS NOT NULL AND target_date BETWEEN ? AND ?
            ORDER BY target_date
        """, (start, end.isoformat())):
            group = groups[row['code'], row['model_version'], row['benchmark_symbol']]
            errors = candidate_errors(row, prices)
            if errors:
                group.append((row['target_date'], row['holding_report_date'], errors))
    return [{'code': code, 'model': version, 'benchmark': symbol, **evaluate(samples)}
            for (code, version, symbol), samples in sorted(groups.items())]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--days', type=int, default=150)
    parser.add_argument('--codes', nargs='*', help='Only print these fund codes')
    args = parser.parse_args()
    for result in benchmark_review(args.database, args.days):
        if not args.codes or result['code'] in args.codes:
            print(json.dumps(result))
