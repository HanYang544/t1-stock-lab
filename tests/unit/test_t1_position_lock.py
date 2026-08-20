from datetime import date, datetime
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from t1lab.calendar import InMemoryTradingCalendar
from t1lab.domain import (
    AccountState, Exchange, ExecutionSnapshot, Order, OrderStatus, Security, Side,
)
from t1lab.execution import ConfigurableFeeModel, ExecutionSimulator


def _engine():
    sessions = [date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 9)]
    calendar = InMemoryTradingCalendar(sessions)
    engine = ExecutionSimulator(
        ConfigurableFeeModel(Decimal("0"), Decimal("0"), Decimal("0")),
        Decimal("0"), calendar,
    )
    security = Security("AAA", "600001", Exchange.SSE, "MAIN", date(2020, 1, 1))
    return sessions, engine, security


class T1PositionLockTest(unittest.TestCase):
    def test_same_day_buy_is_locked_and_weekend_uses_next_session(self) -> None:
        sessions, engine, security = _engine()
        account = AccountState(cash=Decimal("20000"))
        friday = sessions[0]
        snapshot = ExecutionSnapshot(
            "AAA", friday, Decimal("10"), Decimal("10"), True, True, 10000
        )
        buy = Order(
            "buy", friday, "AAA", Side.BUY, 1000, 1000, OrderStatus.CREATED,
            "test", datetime(2024, 1, 5, 9, 25, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        engine.execute(
            buy, snapshot, security, account,
            datetime(2024, 1, 5, 10, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        self.assertEqual(account.positions[0].sellable_from, date(2024, 1, 8))
        self.assertEqual(account.sellable_quantity("AAA", friday), 0)
        self.assertEqual(account.locked_quantity("AAA", friday), 1000)

        sell = Order(
            "sell", friday, "AAA", Side.SELL, 1000, 1000, OrderStatus.CREATED,
            "test", datetime(2024, 1, 5, 10, 1, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        result = engine.execute(
            sell, snapshot, security, account,
            datetime(2024, 1, 5, 10, 2, tzinfo=ZoneInfo("Asia/Shanghai")),
        )
        self.assertIsNone(result.fill)
        self.assertIs(sell.status, OrderStatus.REJECTED)
        self.assertEqual(sell.reason, "T1_LOCKED")
        self.assertEqual(account.sellable_quantity("AAA", date(2024, 1, 8)), 1000)
