from datetime import date, datetime, time
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.domain import DailyBar, Exchange, PointInTimeRecord, Security
from t1lab.features import calculate_features
from t1lab.pit import FutureDataError, assert_available
from t1lab.universe import PointInTimeUniverse


TZ = ZoneInfo("Asia/Shanghai")


class PointInTimeGuardTest(unittest.TestCase):
    def test_future_record_is_rejected_by_guard(self) -> None:
        decision = datetime(2024, 1, 2, 15, 30, tzinfo=TZ)
        record = PointInTimeRecord(
            event_time=decision,
            available_at=datetime(2024, 1, 3, 9, 0, tzinfo=TZ),
            ingested_at=datetime(2024, 1, 3, 9, 1, tzinfo=TZ),
            source="test",
            version="v1",
        )
        with self.assertRaisesRegex(FutureDataError, "future data"):
            assert_available(record, decision)

    def test_feature_and_universe_paths_apply_pit_guard(self) -> None:
        decision = datetime(2024, 1, 2, 15, 30, tzinfo=TZ)
        bar = DailyBar(
            sid="AAA", trade_date=date(2024, 1, 2), open=Decimal("10"),
            high=Decimal("11"), low=Decimal("9"), close=Decimal("10"),
            previous_close=Decimal("9.8"), volume=1000, amount=Decimal("10000"),
            upper_limit=Decimal("10.78"), lower_limit=Decimal("8.82"),
            is_suspended=False,
            available_at=datetime(2024, 1, 2, 16, 0, tzinfo=TZ),
        )
        with self.assertRaises(FutureDataError):
            calculate_features([bar], decision)

        security = Security(
            "AAA", "600001", Exchange.SSE, "MAIN", date(2020, 1, 1)
        )
        record = PointInTimeRecord(
            event_time=decision,
            available_at=datetime(2024, 1, 2, 16, 0, tzinfo=TZ),
            ingested_at=datetime(2024, 1, 2, 16, 1, tzinfo=TZ),
            source="test",
            version="v1",
        )
        universe = PointInTimeUniverse([security], {"AAA": record})
        with self.assertRaises(FutureDataError):
            universe.members(date(2024, 1, 2), decision)
