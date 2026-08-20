from datetime import date, datetime, time
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.domain import Exchange, Security
from t1lab.pit import FutureDataError, assert_available
from t1lab.qlib_adapter import (
    ResearchPriceRecord,
    execution_snapshot_from_record,
    restore_raw_price,
)


class QlibAdapterTest(unittest.TestCase):
    def _record(
        self,
        feature_date: date,
        close: str = "2.36",
        factor: str = "0.318",
        volume: str = "1000",
    ) -> ResearchPriceRecord:
        return ResearchPriceRecord(
            sid="SH600004",
            feature_date=feature_date,
            adjusted_open=Decimal(close),
            adjusted_close=Decimal(close),
            factor=Decimal(factor),
            volume_lots=Decimal(volume),
            amount=Decimal("1000000"),
            available_at=datetime.combine(
                feature_date, time(15, 30), tzinfo=ZoneInfo("Asia/Shanghai")
            ),
            source="test",
            version="v1",
        )

    def test_raw_price_is_adjusted_price_divided_by_factor(self) -> None:
        raw = restore_raw_price(Decimal("2.36"), Decimal("0.318"))
        self.assertIsNotNone(raw)
        self.assertEqual(raw.quantize(Decimal("0.0001")), Decimal("7.4214"))
        self.assertIsNone(restore_raw_price(Decimal("2.36"), Decimal("0")))

    def test_provider_contract_includes_high_and_low_for_pv5(self) -> None:
        from t1lab.qlib_adapter import QlibDailyAdapter

        self.assertIn("$high", QlibDailyAdapter.FIELDS)
        self.assertIn("$low", QlibDailyAdapter.FIELDS)

    def test_available_at_policy_is_enforced(self) -> None:
        record = self._record(date(2026, 8, 14))
        with self.assertRaises(FutureDataError):
            assert_available(
                record,
                datetime(2026, 8, 14, 15, 29, tzinfo=ZoneInfo("Asia/Shanghai")),
            )
        assert_available(
            record,
            datetime(2026, 8, 14, 15, 30, tzinfo=ZoneInfo("Asia/Shanghai")),
        )

    def test_snapshot_uses_configured_volume_participation(self) -> None:
        record = self._record(date(2026, 8, 14))
        snapshot, close, issue = execution_snapshot_from_record(
            record.sid,
            record.feature_date,
            record,
            None,
            100,
            Decimal("0.05"),
            100,
        )
        self.assertIsNone(issue)
        self.assertTrue(snapshot.can_buy)
        self.assertEqual(snapshot.maximum_fill_quantity, 5000)
        self.assertEqual(close, record.raw_close)

    def test_zero_volume_is_conservatively_non_tradable(self) -> None:
        record = self._record(date(2026, 8, 14), volume="0")
        snapshot, _, issue = execution_snapshot_from_record(
            record.sid,
            record.feature_date,
            record,
            Decimal("7.40"),
            100,
            Decimal("0.05"),
            100,
        )
        self.assertEqual(issue, "ZERO_VOLUME_OR_SUSPENDED")
        self.assertTrue(snapshot.is_suspended)
        self.assertFalse(snapshot.can_buy)
        self.assertFalse(snapshot.can_sell)
        self.assertEqual(snapshot.maximum_fill_quantity, 0)
