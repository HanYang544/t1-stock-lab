"""Explicit daily execution snapshots, configurable fees and strict T+1 checks."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from itertools import count
from typing import Optional, Protocol, Tuple

from .account import AccountLedger
from .calendar import TradingCalendar
from .domain import (
    AccountState,
    ExecutionSnapshot,
    Fill,
    Order,
    OrderStatus,
    Security,
    Side,
)

CENT = Decimal("0.01")
PRICE_TICK = Decimal("0.0001")


class FeeModel(Protocol):
    def calculate(self, side: Side, notional: Decimal) -> Tuple[Decimal, Decimal]: ...


class ConfigurableFeeModel:
    def __init__(
        self,
        commission_rate: Decimal,
        minimum_commission: Decimal,
        sell_tax_rate: Decimal,
    ) -> None:
        self.commission_rate = commission_rate
        self.minimum_commission = minimum_commission
        self.sell_tax_rate = sell_tax_rate

    def calculate(self, side: Side, notional: Decimal) -> Tuple[Decimal, Decimal]:
        commission = max(notional * self.commission_rate, self.minimum_commission)
        commission = commission.quantize(CENT, rounding=ROUND_HALF_UP)
        tax = Decimal("0")
        if side is Side.SELL:
            tax = (notional * self.sell_tax_rate).quantize(CENT, rounding=ROUND_HALF_UP)
        return commission, tax


@dataclass(frozen=True)
class ExecutionResult:
    fill: Optional[Fill]
    event_reason: str


class ExecutionSimulator:
    def __init__(
        self,
        fee_model: FeeModel,
        slippage_bps: Decimal,
        calendar: TradingCalendar,
        ledger: Optional[AccountLedger] = None,
    ) -> None:
        self.fee_model = fee_model
        self.slippage_bps = slippage_bps
        self.calendar = calendar
        self.ledger = ledger or AccountLedger()
        self._fill_ids = count(1)

    def _price(self, side: Side, reference: Decimal) -> Tuple[Decimal, Decimal]:
        direction = Decimal("1") if side is Side.BUY else Decimal("-1")
        price = reference * (
            Decimal("1") + direction * self.slippage_bps / Decimal("10000")
        )
        price = price.quantize(PRICE_TICK, rounding=ROUND_HALF_UP)
        return price, abs(price - reference)

    @staticmethod
    def _reject(order: Order, reason: str) -> ExecutionResult:
        order.status = OrderStatus.REJECTED
        order.reason = reason
        return ExecutionResult(None, reason)

    def execute(
        self,
        order: Order,
        snapshot: ExecutionSnapshot,
        security: Security,
        account: AccountState,
        fill_time: datetime,
    ) -> ExecutionResult:
        if order.status in {
            OrderStatus.FILLED, OrderStatus.REJECTED, OrderStatus.CANCELLED, OrderStatus.EXPIRED,
        }:
            return ExecutionResult(None, "ORDER_TERMINAL")
        if order.sid != snapshot.sid or order.sid != security.sid:
            raise ValueError("order, snapshot and security identifiers differ")
        if snapshot.trade_date != fill_time.date():
            raise ValueError("execution snapshot date and fill_time date differ")
        order.status = OrderStatus.SUBMITTED
        if snapshot.is_suspended:
            reason = snapshot.reject_reason or "SUSPENDED"
            if order.side is Side.SELL:
                order.reason = reason
                account.pending_orders[order.order_id] = order
                return ExecutionResult(None, reason)
            return self._reject(order, reason)

        if order.side is Side.BUY and not snapshot.can_buy:
            return self._reject(order, snapshot.reject_reason or "BUY_NOT_ALLOWED")
        if order.side is Side.SELL:
            sellable = account.sellable_quantity(order.sid, snapshot.trade_date)
            total = account.total_quantity(order.sid)
            if sellable == 0:
                return self._reject(order, "T1_LOCKED" if total > 0 else "NO_POSITION")
            if not snapshot.can_sell:
                reason = snapshot.reject_reason or "SELL_NOT_ALLOWED"
                order.reason = reason
                account.pending_orders[order.order_id] = order
                return ExecutionResult(None, reason)
        else:
            sellable = order.remaining_quantity

        quantity = min(
            order.remaining_quantity,
            snapshot.maximum_fill_quantity,
            sellable,
        )
        if order.side is Side.BUY:
            quantity = quantity // security.lot_size * security.lot_size
        if quantity <= 0:
            return self._reject(order, "ZERO_EXECUTABLE_QUANTITY")

        price, per_share_slippage = self._price(order.side, snapshot.reference_price)
        if order.side is Side.BUY:
            while quantity > 0:
                notional = price * quantity
                commission, tax = self.fee_model.calculate(order.side, notional)
                if notional + commission + tax <= account.cash:
                    break
                quantity -= security.lot_size
            if quantity <= 0:
                return self._reject(order, "INSUFFICIENT_CASH")
        notional = price * quantity
        commission, tax = self.fee_model.calculate(order.side, notional)
        fill = Fill(
            fill_id="fill-{:04d}".format(next(self._fill_ids)),
            order_id=order.order_id,
            sid=order.sid,
            side=order.side,
            fill_time=fill_time,
            quantity=quantity,
            price=price,
            commission=commission,
            tax=tax,
            slippage=per_share_slippage * quantity,
        )
        sellable_from = None
        if order.side is Side.BUY:
            sellable_from = self.calendar.next_session(snapshot.trade_date)
        self.ledger.apply_fill(account, fill, sellable_from)

        order.remaining_quantity -= quantity
        if order.remaining_quantity == 0:
            order.status = OrderStatus.FILLED
            account.pending_orders.pop(order.order_id, None)
        else:
            order.status = OrderStatus.PARTIALLY_FILLED
            order.reason = "MAXIMUM_FILL_QUANTITY"
            account.pending_orders[order.order_id] = order
        return ExecutionResult(fill, order.reason)
