"""Exchange trade dates for US equity prints, independent of cash-index and futures clocks."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from .config import load_holiday_years, load_universe

NY = ZoneInfo("America/New_York")
BEIJING = ZoneInfo("Asia/Shanghai")
FIRST_OVERNIGHT = date(2026, 12, 7)
EXTENDED_MAX_AGE = timedelta(minutes=20)
_STAMP = re.compile(r"([A-Za-z]{3}) (\d{1,2}) (\d{1,2}):(\d{2})(AM|PM) (EDT|EST)")
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


@lru_cache(maxsize=1)
def _index_symbols() -> frozenset[str]:
    universe = load_universe()
    return frozenset(item["sinaSymbol"] for key in ("indices", "rankingIndices") for item in universe[key])


def is_us_equity(symbol: str) -> bool:
    return symbol.startswith("gb_") and symbol not in _index_symbols()


def source_time(raw: str, anchor: datetime) -> datetime | None:
    match = _STAMP.fullmatch(raw.strip())
    if not match:
        return None
    month, day, hour, minute, half, zone = match.groups()
    if month not in _MONTHS or not 1 <= int(hour) <= 12 or int(minute) >= 60:
        return None
    local = anchor.astimezone(NY)
    options = []
    for year in (local.year - 1, local.year, local.year + 1):
        try:
            stamp = datetime(year, _MONTHS.index(month) + 1, int(day), int(hour) % 12 + 12 * (half == "PM"), int(minute), tzinfo=NY)
        except ValueError:
            continue
        options.append(stamp)
    nearest = min(options, key=lambda stamp: abs(stamp - local), default=None)
    return nearest if nearest and nearest.tzname() == zone else None


def beijing_stamp(raw: str) -> datetime | None:
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING)
    except ValueError:
        return None


def _regular_close(day: date) -> int | None:
    calendar = load_holiday_years().get(str(day.year), {}).get("us", {})
    if day.weekday() >= 5 or day.isoformat() in calendar.get("holidays", []):
        return None
    half_day = calendar.get("halfDays", {}).get(day.isoformat())
    if half_day:
        hour, minute = map(int, half_day[-1][1].split(":"))
        return hour * 60 + minute
    return 16 * 60


@lru_cache(maxsize=32)
def prior_session_date(trade_day: str) -> str | None:
    prior = date.fromisoformat(trade_day)
    for _ in range(14):
        prior -= timedelta(days=1)
        if _regular_close(prior) is not None:
            return prior.isoformat()
    return None


def is_core_print(stamp: datetime) -> bool:
    local = stamp.astimezone(NY)
    close = _regular_close(local.date())
    return close is not None and 570 <= local.hour * 60 + local.minute <= close


def is_close_print(stamp: datetime) -> bool:
    local = stamp.astimezone(NY)
    return local.hour * 60 + local.minute == _regular_close(local.date())


def regular_print(raw: str, package: datetime | None, anchor: datetime, *,
                  price: float | None = None, previous: float | None = None,
                  change: float | None = None) -> datetime | None:
    regular = source_time(raw, anchor)
    if regular and is_core_print(regular) and regular <= anchor:
        return regular
    # Only Sina's dedicated regular field [25] can report the closing print
    # a minute or two late. Never extend the session or apply this to [24].
    if (regular and package and regular <= package <= anchor and price and price > 0
            and previous and previous > 0 and change is not None
            and abs((price / previous - 1) * 100 - change) <= 0.015):
        close = _regular_close(regular.date())
        if close and 0 < regular.hour * 60 + regular.minute - close <= 2:
            return regular.replace(hour=close // 60, minute=close % 60)
    return package if not raw and package and is_core_print(package) else None


def overnight_until(stamp: datetime, trade_day: str) -> int:
    handoff = datetime.fromisoformat(trade_day).replace(hour=4, tzinfo=NY)
    return int(min(stamp + EXTENDED_MAX_AGE, handoff).timestamp() * 1000)


def extended_session(stamp: datetime) -> tuple[str, str] | None:
    local = stamp.astimezone(NY)
    minute = local.hour * 60 + local.minute
    day = local.date() + timedelta(days=minute >= 21 * 60)
    close = _regular_close(day)
    if close is None:
        return None
    if minute >= 21 * 60 or minute < 4 * 60:
        # A holiday eve is not rolled forward to the next open day.
        if day >= FIRST_OVERNIGHT and load_holiday_years().get(str(day.year), {}).get("us"):
            return "overnight", day.isoformat()
    elif minute < 570:
        return "pre", day.isoformat()
    elif close <= minute < (17 if close < 960 else 20) * 60:
        return "post", day.isoformat()
    return None
