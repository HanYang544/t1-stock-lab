"""Explicit inputs for protected DAY orders and per-order fee settlement."""

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Any, Dict, Optional, Tuple

from .daily_data import SHANGHAI
from .domain import OrderStatus, Side

ZERO = Decimal("0")
CENT = Decimal("0.01")
ACTIVE = (OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED)


def local(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("order timestamps must be timezone-aware")
    return value.astimezone(SHANGHAI)


def positive_quantity(value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError("quantity must be a positive integer")


def positive_price(value: Decimal) -> None:
    if not value.is_finite() or value <= 0:
        raise ValueError("price must be finite and positive")


def json_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    return value


@dataclass(frozen=True)
class OrderFeePolicy:
    version: str
    effective_from: date
    effective_until: date
    available_at: datetime
    commission_rate: Decimal
    minimum_commission: Decimal
    sell_tax_rate: Decimal
    transfer_rate: Decimal = ZERO

    def __post_init__(self) -> None:
        local(self.available_at)
        if not self.version or self.effective_from > self.effective_until:
            raise ValueError("invalid fee policy version/interval")
        for value in (self.commission_rate, self.minimum_commission,
                      self.sell_tax_rate, self.transfer_rate):
            if not value.is_finite() or value < 0:
                raise ValueError("fee policy values must be finite and nonnegative")

    def cumulative(self, side: Side, notional: Decimal) -> Tuple[Decimal, Decimal, Decimal]:
        if not notional.is_finite() or notional < 0:
            raise ValueError("invalid cumulative notional")
        if notional == 0:
            return ZERO, ZERO, ZERO
        commission = max(notional * self.commission_rate, self.minimum_commission)
        tax = notional * self.sell_tax_rate if side is Side.SELL else ZERO
        transfer = notional * self.transfer_rate
        return (commission.quantize(CENT, rounding=ROUND_HALF_UP),
                tax.quantize(CENT, rounding=ROUND_HALF_UP),
                transfer.quantize(CENT, rounding=ROUND_HALF_UP))

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = json_value(asdict(self))
        return result

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "OrderFeePolicy":
        data = dict(value)
        for key in ("effective_from", "effective_until"):
            data[key] = date.fromisoformat(data[key])
        data["available_at"] = datetime.fromisoformat(data["available_at"])
        for key in ("commission_rate", "minimum_commission", "sell_tax_rate", "transfer_rate"):
            data[key] = Decimal(data[key])
        return cls(**data)


@dataclass(frozen=True)
class SessionOrderRules:
    sid: str
    trade_date: date
    version: str
    source: str
    available_at: datetime
    lower_limit: Decimal
    upper_limit: Decimal
    price_tick: Decimal
    buy_minimum: int
    buy_step: int
    sell_step: int
    allow_sell_all_odd_lot: bool
    fee_version: str
    windows: Tuple[Tuple[time, time], ...]

    def __post_init__(self) -> None:
        local(self.available_at)
        if not all((self.sid, self.version, self.source, self.fee_version)):
            raise ValueError("rule identifiers/source must be explicit")
        for value in (self.lower_limit, self.upper_limit, self.price_tick):
            positive_price(value)
        if self.lower_limit > self.upper_limit:
            raise ValueError("invalid price limits")
        for quantity in (self.buy_minimum, self.buy_step, self.sell_step):
            positive_quantity(quantity)
        if not self.windows:
            raise ValueError("explicit trading windows required")
        previous_end = None
        for start, end in self.windows:
            if (start.tzinfo is not None or end.tzinfo is not None or start >= end
                    or (previous_end is not None and start < previous_end)):
                raise ValueError("invalid or overlapping trading windows")
            previous_end = end

    def allows(self, at: datetime, interval_end: bool = False) -> bool:
        value = local(at)
        return value.date() == self.trade_date and any(
            start <= value.time() <= end if interval_end else start <= value.time() < end
            for start, end in self.windows
        )

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = json_value(asdict(self))
        return result

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "SessionOrderRules":
        data = dict(value)
        data["trade_date"] = date.fromisoformat(data["trade_date"])
        data["available_at"] = datetime.fromisoformat(data["available_at"])
        for key in ("lower_limit", "upper_limit", "price_tick"):
            data[key] = Decimal(data[key])
        data["windows"] = tuple((time.fromisoformat(a), time.fromisoformat(b))
                                for a, b in data["windows"])
        return cls(**data)


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    intent_id: str
    sid: str
    side: Side
    quantity: int
    limit_price: Decimal
    submitted_at: datetime
    eligible_at: datetime
    expires_at: datetime
    order_type: str = "LIMIT"
    time_in_force: str = "DAY"

    def __post_init__(self) -> None:
        if not all((self.client_order_id, self.intent_id, self.sid)):
            raise ValueError("order/intent/security identifiers must be nonempty")
        if not isinstance(self.side, Side):
            raise ValueError("invalid order side")
        if self.order_type != "LIMIT" or self.time_in_force != "DAY":
            raise ValueError("only protected LIMIT / DAY orders are supported")
        positive_quantity(self.quantity)
        positive_price(self.limit_price)
        if not local(self.submitted_at) <= local(self.eligible_at) < local(self.expires_at):
            raise ValueError("require submitted_at <= eligible_at < expires_at")

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = json_value(asdict(self))
        return result

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "OrderRequest":
        data = dict(value)
        data["side"] = Side(data["side"])
        data["limit_price"] = Decimal(data["limit_price"])
        for key in ("submitted_at", "eligible_at", "expires_at"):
            data[key] = datetime.fromisoformat(data[key])
        return cls(**data)


@dataclass
class ManagedOrder:
    request: OrderRequest
    rule_version: str
    fee_version: str
    status: OrderStatus = OrderStatus.SUBMITTED
    reason: str = ""
    filled_quantity: int = 0
    notional: Decimal = ZERO
    commission: Decimal = ZERO
    tax: Decimal = ZERO
    transfer_fee: Decimal = ZERO
    reserved_cash: Decimal = ZERO
    reserved_lots: Dict[str, int] = field(default_factory=dict)
    cancel_requested_at: Optional[datetime] = None

    @property
    def remaining_quantity(self) -> int:
        return self.request.quantity - self.filled_quantity

    def to_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = json_value(asdict(self))
        return result


@dataclass
class ExitIntent:
    intent_id: str
    sid: str
    quantity: int
    created_at: datetime
    filled_quantity: int = 0

    @property
    def remaining_quantity(self) -> int:
        return self.quantity - self.filled_quantity
