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


class PendingSellCarryTest(unittest.TestCase):
    def test_restricted_sell_carries_without_cash_then_fills_next_session(self) -> None:
        d2, d3 = date(2024, 1, 8), date(2024, 1, 9)
        calendar = InMemoryTradingCalendar([date(2024, 1, 5), d2, d3])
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
                PositionLot("lot", "AAA", date(2024, 1, 5), d2, 1000, 1000, Decimal("10"))
            ],
        )
        order = Order(
            "sell", d2, "AAA", Side.SELL, 1000, 1000, OrderStatus.CREATED,
            "scheduled", datetime(2024, 1, 8, 9, 25, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        restricted = ExecutionSnapshot(
            "AAA", d2, Decimal("11"), Decimal("11"), True, False, 1000,
            "SELL_LIMIT_REACHED",
        )
        before_cash = account.cash
        first = engine.execute(
            order, restricted, security, account,
            datetime(2024, 1, 8, 10, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        self.assertIsNone(first.fill)
        self.assertEqual(account.cash, before_cash)
        self.assertEqual(account.total_quantity("AAA"), 1000)
        self.assertIn(order.order_id, account.pending_orders)

        tradable = ExecutionSnapshot(
            "AAA", d3, Decimal("12"), Decimal("12"), True, True, 1000
        )
        second = engine.execute(
            order, tradable, security, account,
            datetime(2024, 1, 9, 10, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        self.assertIsNotNone(second.fill)
        self.assertIs(order.status, OrderStatus.FILLED)
        self.assertEqual(account.total_quantity("AAA"), 0)
        self.assertEqual(account.cash, Decimal("13000"))
        self.assertNotIn(order.order_id, account.pending_orders)
