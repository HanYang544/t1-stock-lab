from datetime import date, datetime, time, timedelta
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.qlib_adapter import ResearchPriceRecord
from t1lab.real_backtest import build_momentum_signals


class ClassicMomentumSignalTest(unittest.TestCase):
    @staticmethod
    def _record(sid: str, feature_date: date, close: str) -> ResearchPriceRecord:
        value = Decimal(close)
        return ResearchPriceRecord(
            sid=sid,
            feature_date=feature_date,
            adjusted_open=value,
            adjusted_close=value,
            factor=Decimal("1"),
            volume_lots=Decimal("1000"),
            amount=Decimal("100000"),
            available_at=datetime.combine(
                feature_date, time(15, 30), tzinfo=ZoneInfo("Asia/Shanghai")
            ),
            source="test",
            version="v1",
        )

    def test_skip_recent_window_and_rebalance_cadence_are_causal(self) -> None:
        sessions = [date(2024, 1, 2) + timedelta(days=index) for index in range(6)]
        run_sessions = sessions[3:]
        members = {sessions[2]: ["AAA"], sessions[4]: ["AAA"]}
        records = {
            ("AAA", sessions[0]): self._record("AAA", sessions[0], "10"),
            ("AAA", sessions[1]): self._record("AAA", sessions[1], "12"),
            ("AAA", sessions[2]): self._record("AAA", sessions[2], "20"),
            ("AAA", sessions[3]): self._record("AAA", sessions[3], "30"),
            ("AAA", sessions[4]): self._record("AAA", sessions[4], "1000"),
        }
        signals = build_momentum_signals(
            run_sessions,
            sessions,
            members,
            records,
            lookback_sessions=2,
            timezone_name="Asia/Shanghai",
            skip_recent_sessions=1,
            rebalance_every_sessions=2,
        )

        self.assertEqual(list(signals), [sessions[3], sessions[5]])
        self.assertEqual(signals[sessions[3]][0].raw_score, Decimal("0.2"))
        self.assertEqual(signals[sessions[5]][0].raw_score, Decimal("0.5"))
        self.assertEqual(signals[sessions[5]][0].signal_date, sessions[4])

    def test_skip_must_be_shorter_than_lookback(self) -> None:
        with self.assertRaisesRegex(ValueError, "less than lookback"):
            build_momentum_signals(
                [], [], {}, {}, 20, "Asia/Shanghai", skip_recent_sessions=20
            )
