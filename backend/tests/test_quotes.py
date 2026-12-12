from __future__ import annotations

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from backend.quotes import normalize_quote_line
from backend.us_equities import NY, extended_session, source_time


def captured_at(value: str) -> int:
    return int(datetime.fromisoformat(value).replace(tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000)


def overnight_line(symbol="gb_nvda", *, package="2026-12-07 10:14:19", ext="Dec 06 09:14PM EST", regular="Dec 04 04:00PM EST"):
    fields = [""] * 30
    for i, value in {0: symbol, 1: "138.81", 2: "-7.81", 3: package, 21: "138.16", 22: "17",
                     24: ext, 25: regular, 26: "150.57", 29: "2026"}.items():
        fields[i] = value
    return f'var hq_str_{symbol}="{",".join(fields)}";'


class QuoteNormalizationTests(unittest.TestCase):
    def test_late_regular_field_is_not_an_extended_print(self):
        for raw, expected in [('Dec 04 04:02PM EST', '2026-12-05 05:00:00'),
                              ('Nov 27 01:02PM EST', '2026-11-28 02:00:00')]:
            line = overnight_line(regular=raw, ext='')
            quote = normalize_quote_line('gb_nvda', line, captured_at('2026-12-07T10:15:00'))
            self.assertEqual(quote['regularTime'], expected)
            self.assertEqual(quote['regularReportedTime'], expected[:-5] + '02:00')
            self.assertEqual(quote['price'], 138.81)
        for line in [overnight_line(regular='Dec 04 04:03PM EST'),
                     overnight_line(regular='Dec 04 04:02PM EST').replace('-7.81', '2.00'),
                     overnight_line(regular='Dec 05 04:02PM EST')]:
            self.assertFalse(normalize_quote_line('gb_nvda', line, captured_at('2026-12-07T10:15:00'))['dateReliable'])

    def test_sunday_overnight_keeps_friday_close_and_monday_trade_date(self):
        record = normalize_quote_line("gb_nvda", overnight_line(), captured_at("2026-12-07T10:15:00"))
        self.assertEqual((record["price"], record["time"], record["session"], record["tradeDate"]),
                         (138.16, "2026-12-07 10:14:00", "overnight", "2026-12-07"))
        self.assertEqual((record["regularPrice"], record["regularTime"], record["regularTradeDate"], record["regularPreviousClose"]),
                         (138.81, "2026-12-05 05:00:00", "2026-12-04", 150.57))
        self.assertEqual(record["overnightUntil"], captured_at("2026-12-07T10:34:00"))
        self.assertAlmostEqual(record["changePercent"], (138.16 / 138.81 - 1) * 100, places=4)
        late = normalize_quote_line("gb_nvda", overnight_line(package="2026-12-07 16:55:31", ext="Dec 07 03:55AM EST"),
                                    captured_at("2026-12-07T16:56:00"))
        self.assertEqual(late["overnightUntil"], captured_at("2026-12-07T17:00:00"))

    def test_extended_print_cannot_replace_newer_regular_or_invent_a_regular_close(self):
        now = captured_at("2026-12-07T23:01:00")
        for ext in ("Dec 07 09:15AM EST", "Dec 07 04:15PM EST"):
            record = normalize_quote_line("gb_nvda", overnight_line(package="2026-12-07 23:00:00", ext=ext, regular="Dec 07 10:00AM EST"), now)
            self.assertEqual((record["price"], record["session"], record["time"]), (138.81, "regular", "2026-12-07 23:00:00"))
        record = normalize_quote_line("gb_nvda", overnight_line(regular=""), now)
        self.assertFalse(record["dateReliable"])
        self.assertNotIn("regularTime", record)
        for regular in ("Dec 03 04:00PM EST", "Dec 04 11:15AM EST"):
            record = normalize_quote_line("gb_nvda", overnight_line(regular=regular), now)
            self.assertEqual((record["price"], record["session"]), (138.81, "regular"))
        for symbol in ("gb_ndx", "gb_dji", "gb_inx", "gb_ixic", "gb_sox", "gb_rut", "gb_oex"):
            record = normalize_quote_line(symbol, overnight_line(symbol), now)
            self.assertEqual((record["price"], record["session"]), (138.81, "regular"))

    def test_session_boundaries_holidays_and_daylight_saving(self):
        cases = {
            "2026-12-03 21:30": None, "2026-12-06 20:59": None,
            "2026-12-06 21:00": ("overnight", "2026-12-07"), "2026-12-07 00:00": ("overnight", "2026-12-07"),
            "2026-12-07 03:59": ("overnight", "2026-12-07"), "2026-12-07 04:00": ("pre", "2026-12-07"),
            "2026-12-07 09:30": None, "2026-12-07 16:00": ("post", "2026-12-07"), "2026-12-07 20:00": None,
            "2026-12-11 21:00": None, "2026-12-12 02:00": None, "2026-12-12 21:15": None,
            "2026-12-24 13:15": ("post", "2026-12-24"), "2026-12-24 17:00": None, "2026-12-24 21:00": None,
            "2027-01-17 21:00": None, "2027-01-18 21:00": ("overnight", "2027-01-19"),
            "2027-03-14 21:00": ("overnight", "2027-03-15"),
        }
        for stamp, expected in cases.items():
            with self.subTest(stamp=stamp):
                self.assertEqual(extended_session(datetime.fromisoformat(stamp).replace(tzinfo=NY)), expected)
        self.assertEqual(source_time("Dec 31 04:00PM EST", datetime(2027, 1, 4, tzinfo=NY)).year, 2026)
        summer = source_time("Mar 14 09:00PM EDT", datetime(2027, 3, 15, tzinfo=NY))
        self.assertEqual(summer.astimezone(ZoneInfo("Asia/Shanghai")).isoformat(), "2027-03-15T09:00:00+08:00")
        self.assertIsNone(source_time("Mar 14 09:00PM EST", summer))

    def test_invalid_extended_dates_and_non_finite_prices_are_not_quotes(self) -> None:
        for raw in ('Feb 30 2:15PM EST', 'Nov 25 9:99AM EST', 'Nov 25 25:00AM EST'):
            self.assertIsNone(source_time(raw, datetime(2026, 11, 25, tzinfo=NY)))
        for price in ('NaN', 'Infinity', '-Infinity'):
            self.assertIsNone(normalize_quote_line('int_nikkei', f'var hq_str_int_nikkei="Nikkei,{price},1,0.1,2026-11-25";', 1000))

    def test_full_cn_quote_keeps_current_exchange_time(self) -> None:
        fields = ["测试", "10", "10", "10.2", *(["0"] * 26), "2026-07-01", "10:15:00", "00"]
        record = normalize_quote_line(
            "sz159326",
            f'var hq_str_sz159326="{",".join(fields)}";',
            captured_at("2026-07-01T10:16:00"),
        )

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["time"], "2026-07-01 10:15:00")
        self.assertTrue(record["dateReliable"])
        self.assertAlmostEqual(record["changePercent"], 2.0)

    def test_old_cn_quote_keeps_source_date_instead_of_fabricating_a_new_trade(self) -> None:
        fields = ["测试", "10", "10", "10.2", *(["0"] * 26), "2026-06-20", "15:00:00", "00"]
        record = normalize_quote_line(
            "sz159326",
            f'var hq_str_sz159326="{",".join(fields)}";',
            captured_at("2026-07-01T09:00:00"),
        )

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["time"], "2026-06-20 15:00:00")
        self.assertTrue(record["dateReliable"])

    def test_undated_nikkei_short_quote_is_not_promoted_to_structured_data(self) -> None:
        record = normalize_quote_line(
            "int_nikkei",
            'var hq_str_int_nikkei="日经225,44946.64,10.00,0.02";',
            captured_at("2026-07-01T09:00:00"),
        )

        self.assertIsNone(record)

    def test_dated_nikkei_previous_close_survives_long_weekend(self) -> None:
        record = normalize_quote_line(
            "int_nikkei",
            'var hq_str_int_nikkei="日经225,64140.90,-2694.64,-4.03,2026-07-17,14:30:01";',
            captured_at("2026-07-20T09:30:00"),
        )

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["price"], 64140.9)
        self.assertEqual(record["time"], "2026-07-17 14:30:01")
        self.assertTrue(record["dateReliable"])

    def test_implausible_index_change_is_rejected(self) -> None:
        record = normalize_quote_line(
            "s_sh000001",
            'var hq_str_s_sh000001="上证指数,3200,1600,50.00,2026-07-01,10:00:00";',
            captured_at("2026-07-01T10:00:00"),
        )

        self.assertIsNone(record)

    def test_kospi_timestamp_is_already_beijing_time(self) -> None:
        record = normalize_quote_line(
            "b_KOSPI",
            'var hq_str_b_KOSPI="韩国KOSPI指数,7648.09,-655.32,-7.89,2:27 AM,14:27:00,2026-07-02,14:33:00,7933.10,8303.41";',
            captured_at("2026-07-02T14:34:00"),
        )

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["time"], "2026-07-02 14:33:00")

    def test_us_post_market_change_uses_regular_close_as_its_basis(self) -> None:
        record = normalize_quote_line(
            "gb_amd",
            'var hq_str_gb_amd="AMD,518.5800,7.00,2026-08-05 08:14:57,33.9400,504.0000,'
            '530.1300,502.2000,584.7300,149.2200,48463564,29657103,845596879891,3.08,'
            '168.370000,0.00,0.00,0.00,0.00,1630600640,73,472.8504,-8.82,-45.73,'
            'Aug 04 07:59PM EDT,Aug 04 04:00PM EDT,484.6400,11354303,1,2026,0,0,0,0,0,0";',
            captured_at("2026-08-05T08:15:00"),
        )

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["session"], "post")
        self.assertAlmostEqual(record["price"], 472.8504)
        self.assertAlmostEqual(record["previousClose"], 518.58)
        self.assertAlmostEqual(record["changePercent"], -8.82)
        self.assertAlmostEqual(record["regularPrice"], 518.58)

    def test_us_post_market_change_is_computed_when_upstream_percent_is_missing(self) -> None:
        line = (
            'var hq_str_gb_amd="AMD,518.5800,7.00,2026-08-05 08:14:57,33.9400,504.0000,'
            '530.1300,502.2000,584.7300,149.2200,48463564,29657103,845596879891,3.08,'
            '168.370000,0.00,0.00,0.00,0.00,1630600640,73,472.8504,,-45.73,'
            'Aug 04 07:59PM EDT,Aug 04 04:00PM EDT,484.6400,11354303,1,2026,0,0,0,0,0,0";'
        )
        record = normalize_quote_line("gb_amd", line, captured_at("2026-08-05T08:15:00"))

        self.assertIsNotNone(record)
        assert record is not None
        self.assertAlmostEqual(record["changePercent"], (472.8504 / 518.58 - 1) * 100, places=4)

    def test_backend_adapted_equity_quote_uses_compact_fields(self) -> None:
        record = normalize_quote_line(
            "jp6857",
            'var hq_str_jp6857="Advantest,19320.0000,-250.0000,-1.2775,2026-07-31,14:30:00";',
            captured_at("2026-07-31T14:31:00"),
        )

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record["price"], 19320)
        self.assertEqual(record["previousClose"], 19570)
        self.assertEqual(record["changePercent"], -1.2775)
        self.assertEqual(record["time"], "2026-07-31 14:30:00")


if __name__ == "__main__":
    unittest.main()
