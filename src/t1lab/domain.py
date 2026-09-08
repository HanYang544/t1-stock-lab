"""Core domain objects with explicit time and money semantics."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Dict, List, Optional, Tuple


class Exchange(str, Enum):
    SSE = "SSE"
    SZSE = "SZSE"
    BSE = "BSE"


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(str, Enum):
    CREATED = "CREATED"
    SUBMITTED = "SUBMITTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True)
class Security:
    sid: str
    ticker: str
    exchange: Exchange
    board: str
    list_date: date
    delist_date: Optional[date] = None
    lot_size: int = 100

    def exists_on(self, trade_date: date) -> bool:
        return self.list_date <= trade_date and (
            self.delist_date is None or trade_date <= self.delist_date
        )


@dataclass(frozen=True)
class PointInTimeRecord:
    event_time: datetime
    available_at: datetime
    ingested_at: datetime
    source: str
    version: str


@dataclass(frozen=True)
class DailyBar:
    sid: str
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    previous_close: Decimal
    volume: int
    amount: Decimal
    upper_limit: Decimal
    lower_limit: Decimal
    is_suspended: bool
    available_at: datetime


@dataclass(frozen=True)
class FeatureDefinition:
    name: str
    version: str
    required_fields: Tuple[str, ...]
    lookback_sessions: int
    frequency: str
    category: str
    description: str


@dataclass(frozen=True)
class Signal:
    signal_date: date
    decision_time: datetime
    sid: str
    raw_score: Decimal
    normalized_score: Decimal
    rank: int
    model_name: str
    model_version: str
    feature_set_version: str


@dataclass(frozen=True)
class TargetPosition:
    sid: str
    target_weight: Decimal
    target_value: Decimal
    signal_rank: int
    reason: str
    requested_quantity: int
    original_sid: Optional[str] = None


@dataclass
class Order:
    order_id: str
    trade_date: date
    sid: str
    side: Side
    requested_quantity: int
    remaining_quantity: int
    status: OrderStatus
    reason: str
    created_at: datetime


@dataclass(frozen=True)
class Fill:
    fill_id: str
    order_id: str
    sid: str
    side: Side
    fill_time: datetime
    quantity: int
    price: Decimal
    commission: Decimal
    tax: Decimal
    slippage: Decimal
    transfer_fee: Decimal = Decimal("0")


@dataclass
class PositionLot:
    lot_id: str
    sid: str
    buy_date: date
    sellable_from: date
    initial_quantity: int
    remaining_quantity: int
    cost_price: Decimal


@dataclass(frozen=True)
class ExecutionSnapshot:
    sid: str
    trade_date: date
    reference_price: Decimal
    close_price: Decimal
    can_buy: bool
    can_sell: bool
    maximum_fill_quantity: int
    reject_reason: str = ""
    is_suspended: bool = False


@dataclass
class AccountState:
    cash: Decimal
    frozen_cash: Decimal = Decimal("0")
    receivables: Decimal = Decimal("0")
    positions: List[PositionLot] = field(default_factory=list)
    pending_orders: Dict[str, Order] = field(default_factory=dict)
    market_value: Decimal = Decimal("0")
    total_asset: Decimal = Decimal("0")
    applied_fills: Dict[str, Tuple[Fill, Optional[date], Optional[Tuple[Tuple[str, int], ...]]]] = field(
        default_factory=dict, repr=False
    )

    def total_quantity(self, sid: str) -> int:
        return sum(lot.remaining_quantity for lot in self.positions if lot.sid == sid)

    def sellable_quantity(self, sid: str, trade_date: date) -> int:
        return sum(
            lot.remaining_quantity
            for lot in self.positions
            if lot.sid == sid and lot.sellable_from <= trade_date
        )

    def locked_quantity(self, sid: str, trade_date: date) -> int:
        return sum(
            lot.remaining_quantity
            for lot in self.positions
            if lot.sid == sid and lot.sellable_from > trade_date
        )

    def mark_to_market(self, close_prices: Dict[str, Decimal]) -> Decimal:
        self.market_value = sum(
            (
                close_prices.get(lot.sid, lot.cost_price) * lot.remaining_quantity
                for lot in self.positions
            ),
            Decimal("0"),
        )
        self.total_asset = self.cash + self.frozen_cash + self.receivables + self.market_value
        return self.total_asset

    def reconcile(self, trade_date: date) -> None:
        expected = self.cash + self.frozen_cash + self.receivables + self.market_value
        if self.total_asset != expected:
            raise ValueError(
                "account reconciliation failed: total_asset={} expected={}".format(
                    self.total_asset, expected
                )
            )
        for sid in {lot.sid for lot in self.positions}:
            total = self.total_quantity(sid)
            partitioned = self.sellable_quantity(sid, trade_date) + self.locked_quantity(
                sid, trade_date
            )
            if total != partitioned:
                raise ValueError(
                    "position reconciliation failed for {}: total={} partitioned={}".format(
                        sid, total, partitioned
                    )
                )
