from datetime import date
from decimal import Decimal
import unittest

from t1lab.backtest import EventDrivenBacktester
from t1lab.calendar import InMemoryTradingCalendar
from t1lab.domain import (
    AccountState, Exchange, ExecutionSnapshot, PositionLot, Security,
)
from t1lab.execution import ConfigurableFeeModel, ExecutionSimulator
from t1lab.portfolio import TopKEqualWeightBuilder


class OverdueExitRecoveryTest(unittest.TestCase):
    def test_missed_due_date_is_still_scheduled_later(self) -> None:
        d2, d3, d4 = date(2024, 1, 8), date(2024, 1, 9), date(2024, 1, 10)
        calendar = InMemoryTradingCalendar([d2, d3, d4])
        security = Security("AAA", "600001", Exchange.SSE, "MAIN", date(2020, 1, 1))
        securities = {security.sid: security}
        account = AccountState(
            cash=Decimal("1000"),
            positions=[PositionLot("lot", "AAA", date(2024, 1, 5), d2, 100, 100, Decimal("10"))],
        )
        execution = ExecutionSimulator(
            ConfigurableFeeModel(Decimal("0"), Decimal("0"), Decimal("0")),
            Decimal("0"), calendar,
        )
        builder = TopKEqualWeightBuilder(
            securities, 1, Decimal("0"), Decimal("1")
        )
        backtester = EventDrivenBacktester(
            calendar, securities, builder, execution, account
        )
        snapshot = ExecutionSnapshot(
            "AAA", d3, Decimal("11"), Decimal("11"), True, True, 1000
        )
        backtester._create_scheduled_exits(d3, {"AAA": snapshot})
        self.assertEqual(account.total_quantity("AAA"), 0)
        self.assertEqual(len(backtester.orders), 1)
        metadata = backtester.order_metadata[backtester.orders[0].order_id]
        self.assertEqual(metadata["scheduled_exit_date"], d2.isoformat())
        self.assertEqual(metadata["actual_exit_date"], d3.isoformat())
