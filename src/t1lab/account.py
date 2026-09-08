"""Cash and position-lot mutation rules."""

from datetime import date, timedelta, timezone
from decimal import Decimal
from typing import Dict, Mapping, Optional, Tuple

from .domain import AccountState, Fill, PositionLot, Side


class AccountLedger:
    def __init__(self) -> None:
        self.actual_exit_dates: Dict[str, str] = {}

    @staticmethod
    def _validate(fill: Fill) -> date:
        if not fill.fill_id or not fill.order_id or not fill.sid:
            raise ValueError("fill identifiers must be nonempty")
        if not isinstance(fill.side, Side):
            raise ValueError("invalid fill side")
        if type(fill.quantity) is not int or fill.quantity <= 0:
            raise ValueError("fill quantity must be a positive integer")
        if fill.fill_time.utcoffset() is None:
            raise ValueError("fill_time must be timezone-aware")
        if not fill.price.is_finite() or fill.price <= 0:
            raise ValueError("fill price must be finite and positive")
        for fee in (fill.commission, fill.tax, fill.transfer_fee, fill.slippage):
            if not fee.is_finite() or fee < 0:
                raise ValueError("fill costs must be finite and nonnegative")
        return fill.fill_time.astimezone(timezone(timedelta(hours=8))).date()

    @staticmethod
    def _duplicate(
        account: AccountState, fill: Fill, sellable_from: Optional[date],
        allocations: Optional[Tuple[Tuple[str, int], ...]],
    ) -> bool:
        previous = account.applied_fills.get(fill.fill_id)
        if previous is None:
            return False
        if previous != (fill, sellable_from, allocations):
            raise ValueError("conflicting duplicate fill_id: " + fill.fill_id)
        return True

    def apply_buy(
        self, account: AccountState, fill: Fill, sellable_from: date
    ) -> None:
        trade_date = self._validate(fill)
        if fill.side is not Side.BUY or sellable_from <= trade_date:
            raise ValueError("buy requires a later sellable session")
        if self._duplicate(account, fill, sellable_from, None):
            return
        if any(lot.lot_id == "lot-" + fill.fill_id for lot in account.positions):
            raise ValueError("duplicate position lot_id")
        total_cost = fill.price * fill.quantity + fill.commission + fill.tax + fill.transfer_fee
        if total_cost > account.cash:
            raise ValueError("buy fill cost exceeds available cash")
        cost_price = total_cost / Decimal(fill.quantity)
        account.cash -= total_cost
        account.positions.append(
            PositionLot(
                lot_id="lot-{}".format(fill.fill_id),
                sid=fill.sid,
                buy_date=trade_date,
                sellable_from=sellable_from,
                initial_quantity=fill.quantity,
                remaining_quantity=fill.quantity,
                cost_price=cost_price,
            )
        )
        account.applied_fills[fill.fill_id] = (fill, sellable_from, None)

    def apply_sell(
        self, account: AccountState, fill: Fill,
        allocations: Optional[Mapping[str, int]] = None,
    ) -> None:
        trade_date = self._validate(fill)
        if fill.side is not Side.SELL:
            raise ValueError("sell ledger received a buy fill")
        allocation_key = None if allocations is None else tuple(sorted(allocations.items()))
        if self._duplicate(account, fill, None, allocation_key):
            return
        remaining = fill.quantity
        lots = sorted(
            (
                lot
                for lot in account.positions
                if lot.sid == fill.sid
                and lot.remaining_quantity > 0
                and lot.sellable_from <= trade_date
            ),
            key=lambda lot: (lot.buy_date, lot.lot_id),
        )
        if sum(lot.remaining_quantity for lot in lots) < fill.quantity:
            raise ValueError("sell fill exceeds sellable position")
        if allocations is not None:
            by_id = {lot.lot_id: lot for lot in lots}
            if sum(allocations.values()) != fill.quantity or any(
                lot_id not in by_id or type(quantity) is not int or quantity <= 0
                or quantity > by_id[lot_id].remaining_quantity
                for lot_id, quantity in allocations.items()
            ):
                raise ValueError("invalid sell lot allocations")
        proceeds = fill.price * fill.quantity - fill.commission - fill.tax - fill.transfer_fee
        if account.cash + proceeds < 0:
            raise ValueError("sell fees exceed available cash and proceeds")
        # Every precondition is checked before the first cash/position mutation.
        for lot in lots:
            consumed = (min(lot.remaining_quantity, remaining) if allocations is None
                        else allocations.get(lot.lot_id, 0))
            lot.remaining_quantity -= consumed
            remaining -= consumed
            if lot.remaining_quantity == 0:
                self.actual_exit_dates[lot.lot_id] = trade_date.isoformat()
            if remaining == 0:
                break
        account.cash += proceeds
        account.applied_fills[fill.fill_id] = (fill, None, allocation_key)

    def apply_fill(
        self, account: AccountState, fill: Fill, sellable_from: Optional[date] = None,
        allocations: Optional[Mapping[str, int]] = None,
    ) -> None:
        if fill.side is Side.BUY:
            if sellable_from is None or allocations is not None:
                raise ValueError("buy fill requires sellable_from session")
            self.apply_buy(account, fill, sellable_from)
        else:
            self.apply_sell(account, fill, allocations)
