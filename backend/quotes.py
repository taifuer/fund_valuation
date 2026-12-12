from __future__ import annotations

import re
import math
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo
from .performance import finite_number as number
from .us_equities import (
    BEIJING, NY, beijing_stamp, extended_session, is_close_print, is_us_equity,
    overnight_until, prior_session_date, regular_print, source_time,
)


LINE_RE = re.compile(r'^var\s+hq_str_(\w+)="([^"]*)"')
DATE_RE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}$")
TIME_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")


def beijing_datetime(captured_at: int) -> str:
    return datetime.fromtimestamp(captured_at / 1000, ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")


def max_reasonable_change(symbol: str) -> float:
    if symbol.startswith(("jp", "kr")):
        return 80
    if symbol.startswith("hf_") or symbol.startswith(("s_", "int_", "b_", "hk")):
        return 25
    if re.match(r"^(sh000|sz399)\d{3}$", symbol):
        return 25
    if re.match(r"^(sh|sz)\d{6}$", symbol):
        return 80
    return 120


def combine_date_time(date: str, time_text: str) -> str:
    normalized_date = date.replace("/", "-")
    if DATE_RE.fullmatch(normalized_date) and TIME_RE.fullmatch(time_text):
        return f"{normalized_date} {time_text if time_text.count(':') == 2 else time_text + ':00'}"
    return normalized_date


def dated_field(fields: list[str]) -> tuple[str, str]:
    for index in range(len(fields) - 1, -1, -1):
        if DATE_RE.fullmatch(fields[index]):
            candidate = fields[index + 1] if index + 1 < len(fields) and TIME_RE.fullmatch(fields[index + 1]) else ""
            return fields[index], candidate
    return "", ""


def normalize_quote_line(symbol: str, line: str, captured_at: int) -> dict[str, Any] | None:
    match = LINE_RE.match(line.strip())
    if not match:
        return None
    fields = match.group(2).split(",")
    price: float | None = None
    previous_close: float | None = None
    change_percent: float | None = None
    quote_time = ""
    session: str | None = None
    regular_price: float | None = None
    regular_change: float | None = None
    regular_time = ""
    equity_fields: dict[str, Any] = {}

    if symbol.startswith("gb_") and len(fields) >= 27:
        price, change_percent, previous_close = number(fields[1]), number(fields[2]), number(fields[26])
        quote_time = fields[3]
        session = "regular"
        regular_price, regular_change, regular_time = price, change_percent, quote_time
        if is_us_equity(symbol):
            # [3] is the package update, [24] the extended print, [25] the regular print.
            package = beijing_stamp(quote_time)
            anchor = package or datetime.fromtimestamp(captured_at / 1000, BEIJING)
            regular = regular_print(fields[25], package, anchor, price=price,
                                    previous=previous_close, change=change_percent)
            regular_time = quote_time = regular.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S") if regular else ""
            if regular:
                reported = source_time(fields[25], anchor)
                if reported and reported != regular:
                    equity_fields['regularReportedTime'] = reported.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S")
                day = regular.astimezone(NY).date().isoformat()
                equity_fields.update(regularTradeDate=day, tradeDate=day, regularPreviousClose=previous_close)
            extended = source_time(fields[24], anchor)
            trade = extended_session(extended) if extended else None
            if trade and trade[0] == "overnight" and (
                    not regular or not is_close_print(regular) or equity_fields["regularTradeDate"] != prior_session_date(trade[1])):
                trade = None
            ext_price = number(fields[21])
            if (trade and extended and regular and regular < extended <= anchor and
                    regular_price and regular_price > 0 and ext_price and ext_price > 0):
                session, equity_fields["tradeDate"] = trade
                if session == "overnight":
                    equity_fields["overnightUntil"] = overnight_until(extended, trade[1])
                price, previous_close = ext_price, regular_price
                quote_time = extended.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S")
                reported = number(fields[22])
                change_percent = reported if session != "overnight" and reported is not None else (price / previous_close - 1) * 100
    elif symbol.startswith("s_") and len(fields) >= 4:
        price = number(fields[1])
        change = number(fields[2])
        change_percent = number(fields[3])
        previous_close = price - change if price is not None and change is not None else None
        date, time_text = dated_field(fields)
        quote_time = combine_date_time(date, time_text)
    elif re.match(r"^(sh|sz)\d{6}$", symbol) and len(fields) >= 10:
        previous_close, price = number(fields[2]), number(fields[3])
        date, time_text = dated_field(fields)
        quote_time = combine_date_time(date, time_text)
    elif symbol.startswith("hk") and len(fields) >= 19:
        previous_close, price, change_percent = number(fields[3]), number(fields[6]), number(fields[8])
        quote_time = combine_date_time(fields[17], fields[18])
    elif symbol.startswith(("jp", "kr")) and len(fields) >= 6:
        price = number(fields[1])
        change = number(fields[2])
        change_percent = number(fields[3])
        previous_close = price - change if price is not None and change is not None else None
        quote_time = combine_date_time(fields[4], fields[5])
    elif symbol.startswith("hf_") and len(fields) >= 13:
        price = number(fields[0])
        previous_close = number(fields[7]) or number(fields[8])
        quote_time = combine_date_time(fields[12], fields[6])
    elif (symbol.startswith("int_") or symbol.startswith("b_")) and len(fields) >= 4:
        price = number(fields[1])
        change = number(fields[2])
        change_percent = number(fields[3])
        previous_close = price - change if price is not None and change is not None else None
        date, time_text = dated_field(fields)
        # Sina's global-index feed already reports Asia-Pacific timestamps in
        # Beijing time, including b_KOSPI. Do not subtract the Korea offset.
        quote_time = combine_date_time(date, time_text)
    elif symbol == "fx_sbtcusd" and len(fields) >= 12:
        price = number(fields[1])
        change = number(fields[11])
        change_percent = number(fields[10])
        previous_close = price - change if price is not None and change is not None else None
        date, _ = dated_field(fields)
        quote_time = combine_date_time(date, fields[0])

    if price is None or price <= 0 or previous_close is None or not math.isfinite(previous_close) or previous_close <= 0:
        return None
    if change_percent is None:
        change_percent = (price - previous_close) / previous_close * 100
    if abs(change_percent) > max_reasonable_change(symbol):
        return None

    # Freshness and timestamp provenance are independent: a holiday close can
    # be several days old without making its exchange-supplied date unreliable.
    date_reliable = bool(quote_time)
    if not quote_time:
        if symbol == "int_nikkei":
            return None
        quote_time = beijing_datetime(captured_at)
        date_reliable = False
    return {
        "symbol": symbol,
        "price": round(price, 4),
        "previousClose": round(previous_close, 4),
        "change": round(price - previous_close, 4),
        "changePercent": round(change_percent, 4),
        "time": quote_time,
        "dateReliable": date_reliable,
        "fetchedAt": captured_at,
        **({"session": session} if session else {}),
        **({"regularPrice": regular_price} if regular_price is not None else {}),
        **({"regularChangePercent": regular_change} if regular_change is not None else {}),
        **({"regularTime": regular_time} if regular_time else {}),
        **equity_fields,
    }


def normalize_quote_text(text: str, captured_at: int, captured_times: dict[str, int] | None = None) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        match = LINE_RE.match(line.strip())
        if not match:
            continue
        symbol = match.group(1)
        record = normalize_quote_line(symbol, line, (captured_times or {}).get(symbol, captured_at))
        if record:
            records[symbol] = record
    return records
