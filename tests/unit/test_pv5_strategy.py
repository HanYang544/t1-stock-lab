from datetime import date, datetime, time, timedelta
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.domain import AccountState, Exchange, PositionLot, Security, Side, Signal
from t1lab.pit import FutureDataError
from t1lab.qlib_adapter import ResearchPriceRecord
from t1lab.strategies.base import PointInTimeResearchView, StrategyContext
from t1lab.strategies.pv5 import CSI500PV5Strategy, PV5RebalancePlanner, _Candidate


class PV5StrategyTest(unittest.TestCase):
    @staticmethod
    def _security(sid: str) -> Security:
        return Security(sid, sid, Exchange.SSE, "MAIN", date(2000, 1, 1), lot_size=100)

    @staticmethod
    def _signal(sid: str, rank: int) -> Signal:
        return Signal(
            signal_date=date(2024, 1, 5),
            decision_time=datetime(2024, 1, 5, 15, 30, tzinfo=ZoneInfo("Asia/Shanghai")),
            sid=sid,
            raw_score=Decimal(str(100 - rank)),
            normalized_score=Decimal(str(100 - rank)),
            rank=rank,
            model_name="CSI500_PV5",
            model_version="v1",
            feature_set_version="v1",
        )

    def test_pit_guard_is_applied_to_benchmark_inputs(self) -> None:
        sessions = [date(2023, 1, 1) + timedelta(days=index) for index in range(273)]
        signal_date = sessions[-1]
        order_date = signal_date + timedelta(days=1)
        future = ResearchPriceRecord(
            sid="SH000905",
            feature_date=signal_date,
            adjusted_open=Decimal("1"),
            adjusted_close=Decimal("1"),
            factor=Decimal("1"),
            volume_lots=Decimal("1"),
            amount=Decimal("1"),
            available_at=datetime.combine(
                signal_date, time(15, 31), tzinfo=ZoneInfo("Asia/Shanghai")
            ),
            source="test",
            version="v1",
            adjusted_high=Decimal("1"),
            adjusted_low=Decimal("1"),
        )
        context = StrategyContext(
            order_dates=(order_date,),
            all_sessions=sessions + [order_date],
            order_to_signal_date={order_date: signal_date},
            members_by_signal_date={signal_date: ()},
            data=PointInTimeResearchView({("SH000905", signal_date): future}),
            timezone_name="Asia/Shanghai",
            model_version="v1",
            feature_set_version="v1",
        )
        with self.assertRaises(FutureDataError):
            CSI500PV5Strategy().generate(context, {})

    def test_planner_caps_new_names_and_rounds_buy_lots(self) -> None:
        order_date = date(2024, 1, 8)
        candidates = {
            "S{:02d}".format(index): _Candidate(
                "S{:02d}".format(index), index, 10.0, 0.8, False,
                tuple(value * (1.0 + index / 100.0) for value in range(1, 61)),
            )
            for index in range(1, 11)
        }
        securities = {sid: self._security(sid) for sid in candidates}
        planner = PV5RebalancePlanner({order_date: candidates}, securities, {})
        account = AccountState(cash=Decimal("1000000"), total_asset=Decimal("1000000"))
        plan = planner.build(
            [self._signal(sid, candidate.rank) for sid, candidate in candidates.items()],
            account,
            order_date,
        )
        self.assertEqual(len(plan.buy_intents), 6)
        self.assertTrue(all(intent.side is Side.BUY for intent in plan.buy_intents))
        self.assertTrue(all(intent.requested_quantity % 100 == 0 for intent in plan.buy_intents))

    def test_missing_candidate_is_a_forced_full_exit(self) -> None:
        order_date = date(2024, 1, 8)
        security = self._security("OLD")
        planner = PV5RebalancePlanner({order_date: {}}, {"OLD": security}, {})
        account = AccountState(
            cash=Decimal("900000"),
            total_asset=Decimal("1000000"),
            positions=[
                PositionLot(
                    "lot-1", "OLD", date(2024, 1, 2), date(2024, 1, 3),
                    1000, 1000, Decimal("10"),
                )
            ],
        )
        plan = planner.build([self._signal("NEW", 1)], account, order_date)
        self.assertEqual(len(plan.sell_intents), 1)
        self.assertEqual(plan.sell_intents[0].sid, "OLD")
        self.assertEqual(plan.sell_intents[0].requested_quantity, 1000)
        self.assertEqual(plan.sell_intents[0].reason, "pv5_forced_exit")

    def test_requirements_include_full_ohlcv_and_long_regime_history(self) -> None:
        requirements = CSI500PV5Strategy().requirements({})
        self.assertGreaterEqual(requirements.history_sessions, 273)
        self.assertIn("adjusted_high", requirements.required_fields)
        self.assertIn("adjusted_low", requirements.required_fields)


if __name__ == "__main__":
    unittest.main()
