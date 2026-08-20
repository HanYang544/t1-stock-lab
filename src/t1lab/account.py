"""Cash and position-lot mutation rules."""

from datetime import date
from decimal import Decimal
from typing import Dict, Optional

from .domain import AccountState, Fill, PositionLot, Side


class AccountLedger:
    def __init__(self) -> None:
        self.actual_exit_dates: Dict[str, str] = {}

    def apply_buy(
        self, account: AccountState, fill: Fill, sellable_from: date
    ) -> None:
        total_cost = fill.price * fill.quantity + fill.commission + fill.tax
        if total_cost > account.cash:
            raise ValueError("buy fill cost exceeds available cash")
        account.cash -= total_cost
        cost_price = total_cost / Decimal(fill.quantity)
        account.positions.append(
            PositionLot(
                lot_id="lot-{}".format(fill.fill_id),
                sid=fill.sid,
                buy_date=fill.fill_time.date(),
                sellable_from=sellable_from,
                initial_quantity=fill.quantity,
                remaining_quantity=fill.quantity,
                cost_price=cost_price,
            )
        )

    def apply_sell(self, account: AccountState, fill: Fill) -> None:
        remaining = fill.quantity
        lots = sorted(
            (
                lot
                for lot in account.positions
                if lot.sid == fill.sid
                and lot.remaining_quantity > 0
                and lot.sellable_from <= fill.fill_time.date()
            ),
            key=lambda lot: (lot.buy_date, lot.lot_id),
        )
        for lot in lots:
            consumed = min(lot.remaining_quantity, remaining)
            lot.remaining_quantity -= consumed
            remaining -= consumed
            if lot.remaining_quantity == 0:
                self.actual_exit_dates[lot.lot_id] = fill.fill_time.date().isoformat()
            if remaining == 0:
                break
        if remaining:
            raise ValueError("sell fill exceeds sellable position by {} shares".format(remaining))
        proceeds = fill.price * fill.quantity - fill.commission - fill.tax
        account.cash += proceeds

    def apply_fill(
        self, account: AccountState, fill: Fill, sellable_from: Optional[date] = None
    ) -> None:
        if fill.side is Side.BUY:
            if sellable_from is None:
                raise ValueError("buy fill requires sellable_from session")
            self.apply_buy(account, fill, sellable_from)
        else:
            self.apply_sell(account, fill)
