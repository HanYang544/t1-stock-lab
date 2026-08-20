from datetime import date, datetime, time
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.qlib_adapter import ResearchPriceRecord
from t1lab.real_backtest import build_momentum_signals


class RealSignalCausalityTest(unittest.TestCase):
    @staticmethod
    def _record(sid: str, feature_date: date, close: str) -> ResearchPriceRecord:
        return ResearchPriceRecord(
            sid=sid,
            feature_date=feature_date,
            adjusted_open=Decimal(close),
            adjusted_close=Decimal(close),
            factor=Decimal("1"),
            volume_lots=Decimal("1000"),
            amount=Decimal("100000"),
            available_at=datetime.combine(
                feature_date, time(15, 30), tzinfo=ZoneInfo("Asia/Shanghai")
            ),
            source="test",
            version="v1",
        )

    def test_order_date_price_cannot_change_previous_close_ranking(self) -> None:
        d1, d2, d3, d4 = (
            date(2026, 8, 11), date(2026, 8, 12),
            date(2026, 8, 13), date(2026, 8, 14),
        )
        records = {
            ("AAA", d1): self._record("AAA", d1, "10"),
            ("AAA", d3): self._record("AAA", d3, "12"),
            ("AAA", d4): self._record("AAA", d4, "1"),
            ("BBB", d1): self._record("BBB", d1, "10"),
            ("BBB", d3): self._record("BBB", d3, "11"),
            ("BBB", d4): self._record("BBB", d4, "100"),
        }
        signals = build_momentum_signals(
            [d4], [d1, d2, d3, d4], {d3: ["AAA", "BBB"]},
            records, 2, "Asia/Shanghai",
        )[d4]
        self.assertEqual([(signal.sid, signal.rank) for signal in signals], [("AAA", 1), ("BBB", 2)])
        self.assertEqual({signal.signal_date for signal in signals}, {d3})
