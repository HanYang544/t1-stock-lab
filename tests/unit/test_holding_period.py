from datetime import date, datetime
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.backtest import EventDrivenBacktester
from t1lab.calendar import InMemoryTradingCalendar
from t1lab.domain import (
    AccountState,
    Exchange,
    ExecutionSnapshot,
    Security,
    Side,
    Signal,
)
from t1lab.execution import ConfigurableFeeModel, ExecutionSimulator
from t1lab.portfolio import TopKEqualWeightBuilder


class HoldingPeriodTest(unittest.TestCase):
    def test_two_session_holding_exits_after_t1_unlock_not_on_unlock_day(self) -> None:
        d1, d2, d3, d4 = (
            date(2024, 1, 5),
            date(2024, 1, 8),
            date(2024, 1, 9),
            date(2024, 1, 10),
        )
        calendar = InMemoryTradingCalendar([d1, d2, d3, d4])
        security = Security("AAA", "600001", Exchange.SSE, "MAIN", date(2020, 1, 1))
        securities = {security.sid: security}
        account = AccountState(cash=Decimal("10000"))
        execution = ExecutionSimulator(
            ConfigurableFeeModel(Decimal("0"), Decimal("0"), Decimal("0")),
            Decimal("0"),
            calendar,
        )
        backtester = EventDrivenBacktester(
            calendar,
            securities,
            TopKEqualWeightBuilder(securities, 1, Decimal("0"), Decimal("1")),
            execution,
            account,
            holding_sessions=2,
        )
        signal = Signal(
            signal_date=date(2024, 1, 4),
            decision_time=datetime(
                2024, 1, 4, 15, 30, tzinfo=ZoneInfo("Asia/Shanghai")
            ),
            sid="AAA",
            raw_score=Decimal("0.1"),
            normalized_score=Decimal("1"),
            rank=1,
            model_name="test",
            model_version="v1",
            feature_set_version="v1",
        )
        snapshots = {
            value: {
                "AAA": ExecutionSnapshot(
                    "AAA", value, Decimal("10"), Decimal("10"), True, True, 10000
                )
            }
            for value in (d1, d2, d3)
        }
        result = backtester.run([d1, d2, d3], {d1: [signal]}, snapshots)

        fills = result.tables["fills.csv"]
        self.assertEqual([row["side"] for row in fills], [Side.BUY.value, Side.SELL.value])
        self.assertEqual(fills[0]["fill_date"], d1.isoformat())
        self.assertEqual(fills[1]["fill_date"], d3.isoformat())
        self.assertEqual(result.tables["position_lots.csv"][0]["sellable_from"], d2.isoformat())
        self.assertEqual(
            result.tables["position_lots.csv"][0]["scheduled_exit_date"],
            d3.isoformat(),
        )
        self.assertEqual(account.total_quantity("AAA"), 0)
