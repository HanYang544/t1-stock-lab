from datetime import date
from decimal import Decimal
import unittest

from t1lab.domain import AccountState, PositionLot


class AccountReconcileTest(unittest.TestCase):
    def test_account_money_and_quantity_equations(self) -> None:
        account = AccountState(
            cash=Decimal("100"),
            frozen_cash=Decimal("10"),
            receivables=Decimal("5"),
            positions=[
                PositionLot(
                    "lot", "AAA", date(2024, 1, 5), date(2024, 1, 8),
                    100, 100, Decimal("10")
                )
            ],
        )
        account.mark_to_market({"AAA": Decimal("11")})
        account.reconcile(date(2024, 1, 5))
        self.assertEqual(account.total_asset, Decimal("1215"))
        self.assertEqual(account.total_quantity("AAA"), 100)
        self.assertEqual(account.sellable_quantity("AAA", date(2024, 1, 5)), 0)
        self.assertEqual(account.locked_quantity("AAA", date(2024, 1, 5)), 100)

        account.total_asset += Decimal("0.01")
        with self.assertRaisesRegex(ValueError, "account reconciliation failed"):
            account.reconcile(date(2024, 1, 5))
