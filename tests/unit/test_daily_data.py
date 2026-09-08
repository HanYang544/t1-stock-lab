import unittest
from datetime import date, datetime, time
from decimal import Decimal

from t1lab.baostock_adapter import result_rows
from t1lab.daily_data import (
    SHANGHAI, DailyDataError, DailyPriceRecord, DailySyncConfig, parse_daily, symbol_code,
)


def daily_row(day="2026-08-31", code="sh.600000", **changes):
    result = {"date": day, "code": code, "open": "10.0000", "high": "11.0000",
              "low": "9.0000", "close": "10.5000", "preclose": "10.0000",
              "volume": "1234567", "amount": "12654321.1234", "adjustflag": "3",
              "turn": "0.123400", "tradestatus": "1", "pctChg": "5.000000", "isST": "0"}
    result.update(changes)
    return result


class DailyContractTests(unittest.TestCase):
    def setUp(self):
        self.config = DailySyncConfig(("sh.600000",), date(2026, 8, 31))
        self.observed = datetime(2026, 9, 8, 20, tzinfo=SHANGHAI)

    def parse(self, **changes):
        return parse_daily(daily_row(**changes), self.config, self.observed, "test-run")

    def test_exact_units_and_round_trip_without_execution_limits(self):
        record = self.parse()
        self.assertEqual(record.sid, "SH600000")
        self.assertEqual(record.volume, 1234567)
        self.assertEqual(record.amount, Decimal("12654321.1234"))
        self.assertEqual(record.close, Decimal("10.5000"))
        self.assertIsNone(record.upper_limit)
        self.assertIsNone(record.lower_limit)
        self.assertEqual(DailyPriceRecord.from_dict(record.to_dict()), record)

    def test_suspension_preserves_missing_prices_and_never_forward_fills(self):
        record = self.parse(tradestatus="0", open="", high="", low="", close="", volume="0", amount="0")
        self.assertTrue(record.is_suspended)
        self.assertIsNone(record.close)

    def test_bad_rows_rejected(self):
        bad = [{"adjustflag": "2"}, {"tradestatus": ""}, {"isST": ""}, {"close": "NaN"},
               {"amount": "Infinity"}, {"open": "0"}, {"volume": "1.5"},
               {"volume": "-1"}, {"high": "9.5"}, {"tradestatus": "0"},
               {"volume": "12345"}, {"volume": "0", "amount": "10"}]
        for changes in bad:
            with self.subTest(changes=changes), self.assertRaises(DailyDataError):
                self.parse(**changes)

    def test_observed_and_assumed_availability_are_explicit(self):
        record = self.parse()
        past = datetime(2026, 8, 31, 18, tzinfo=SHANGHAI)
        self.assertFalse(record.visible_at(past))
        self.assertTrue(record.visible_at(past, "historical_assumption"))
        self.assertFalse(record.visible_at(past.replace(hour=17), "historical_assumption"))
        self.assertTrue(record.visible_at(self.observed))
        with self.assertRaises(DailyDataError):
            record.visible_at(datetime(2026, 9, 9))

    def test_daily_window_and_symbol_validation(self):
        self.assertEqual(self.config.completed_through(datetime(2026, 9, 8, 17, tzinfo=SHANGHAI)),
                         date(2026, 9, 7))
        self.assertEqual(self.config.completed_through(datetime(2026, 9, 8, 18, tzinfo=SHANGHAI)),
                         date(2026, 9, 8))
        self.assertEqual(symbol_code("SH600000"), "sh.600000")
        for symbol in ("../600000", "600000", "bj.920001", "sh.000001", "sz.200001"):
            with self.subTest(symbol=symbol), self.assertRaises(DailyDataError):
                symbol_code(symbol)
        with self.assertRaises(DailyDataError):
            DailySyncConfig(("sh.600000",), date(2026, 8, 31), available_time=time(14))

    def test_pagination_error_after_rows_is_not_accepted_as_eof(self):
        class Result:
            fields = ["code"]
            error_code = "0"
            error_msg = "disconnected"
            count = 0

            def next(self):
                self.count += 1
                if self.count == 1:
                    return True
                self.error_code = "10002007"
                return False

            def get_row_data(self):
                return ["sh.600000"]

        with self.assertRaisesRegex(DailyDataError, "pagination"):
            result_rows(Result())
