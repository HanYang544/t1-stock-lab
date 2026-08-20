from datetime import date, datetime
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.calendar import InMemoryTradingCalendar
from t1lab.domain import (
    AccountState, Exchange, ExecutionSnapshot, Order, OrderStatus, PositionLot,
    Security, Side,
)
from t1lab.execution import ConfigurableFeeModel, ExecutionSimulator


class SuspensionTest(unittest.TestCase):
    def test_suspension_has_no_fake_fill_and_position_is_marked(self) -> None:
        trade_date = date(2024, 1, 8)
        calendar = InMemoryTradingCalendar([trade_date, date(2024, 1, 9)])
        engine = ExecutionSimulator(
            ConfigurableFeeModel(Decimal("0"), Decimal("0"), Decimal("0")),
            Decimal("0"), calendar,
        )
        security = Security(
            "AAA", "600001", Exchange.SSE, "MAIN", date(2020, 1, 1)
        )
        account = AccountState(
            cash=Decimal("1000"),
            positions=[
                PositionLot(
                    "lot", "AAA", date(2024, 1, 5), trade_date,
                    100, 100, Decimal("10")
                )
            ],
        )
        order = Order(
            "sell", trade_date, "AAA", Side.SELL, 100, 100,
            OrderStatus.CREATED, "scheduled",
            datetime(2024, 1, 8, 9, 25, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        snapshot = ExecutionSnapshot(
            "AAA", trade_date, Decimal("10"), Decimal("10.5"), False, False,
            0, "SUSPENDED", True,
        )
        result = engine.execute(
            order, snapshot, security, account,
            datetime(2024, 1, 8, 10, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        self.assertIsNone(result.fill)
        self.assertIs(order.status, OrderStatus.SUBMITTED)
        self.assertEqual(account.total_quantity("AAA"), 100)
        self.assertEqual(account.cash, Decimal("1000"))
        account.mark_to_market({"AAA": snapshot.close_price})
        account.reconcile(trade_date)
        self.assertEqual(account.market_value, Decimal("1050.0"))
