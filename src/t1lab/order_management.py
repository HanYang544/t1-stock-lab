"""Atomic order/account transitions with resource reservation and durable replay."""

import copy
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .account import AccountLedger
from .calendar import InMemoryTradingCalendar
from .daily_data import SHANGHAI, canonical_json, digest
from .domain import AccountState, Fill, OrderStatus, PositionLot, Side
from .order_contracts import (
    ACTIVE, ZERO, ExitIntent, ManagedOrder, OrderFeePolicy, OrderRequest, SessionOrderRules,
    json_value, local, positive_price, positive_quantity,
)


def account_view(account: AccountState) -> Dict[str, Any]:
    return {
        "cash": str(account.cash), "frozen_cash": str(account.frozen_cash),
        "receivables": str(account.receivables),
        "positions": [json_value(asdict(lot)) for lot in
                      sorted(account.positions, key=lambda lot: lot.lot_id)],
    }


def account_from_view(data: Mapping[str, Any]) -> AccountState:
    lots = []
    for row in data["positions"]:
        values = dict(row)
        values["buy_date"] = date.fromisoformat(values["buy_date"])
        values["sellable_from"] = date.fromisoformat(values["sellable_from"])
        values["cost_price"] = Decimal(values["cost_price"])
        lots.append(PositionLot(**values))
    return AccountState(cash=Decimal(data["cash"]), frozen_cash=Decimal(data["frozen_cash"]),
                        receivables=Decimal(data["receivables"]), positions=lots)


def atomic_journal(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".journal-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(canonical_json(document) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass
class _State:
    account: AccountState
    orders: Dict[str, ManagedOrder] = field(default_factory=dict)
    intents: Dict[str, ExitIntent] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)
    fingerprints: Dict[str, str] = field(default_factory=dict)
    last_time: Optional[datetime] = None


class OrderManager:
    """Single-account, serial event owner; public state is returned as a copy.

    Quotes and fills are explicit external inputs. This class does not infer
    execution from daily OHLC or silently supply missing exchange rules.
    """

    def __init__(self, account: AccountState, sessions: Sequence[date],
                 rules: Sequence[SessionOrderRules], fees: Sequence[OrderFeePolicy],
                 journal_path: Optional[Path] = None) -> None:
        if account.frozen_cash != 0 or account.pending_orders or account.applied_fills:
            raise ValueError("start from an unfrozen opening account, or restore the journal")
        if not account.cash.is_finite() or account.cash < 0 or not account.receivables.is_finite():
            raise ValueError("invalid opening cash/receivables")
        lot_ids = set()
        for lot in account.positions:
            if (lot.lot_id in lot_ids or not lot.lot_id or not lot.sid
                    or type(lot.initial_quantity) is not int or type(lot.remaining_quantity) is not int
                    or not 0 <= lot.remaining_quantity <= lot.initial_quantity
                    or lot.buy_date >= lot.sellable_from):
                raise ValueError("invalid opening position lot")
            positive_price(lot.cost_price)
            lot_ids.add(lot.lot_id)
        self.sessions = tuple(sorted(set(sessions)))
        self.calendar = InMemoryTradingCalendar(self.sessions)
        if any(lot.buy_date >= self.sessions[0] for lot in account.positions):
            raise ValueError("opening lots must predate the first replay session")
        self.rules: Mapping[Tuple[str, date], SessionOrderRules] = MappingProxyType(
            {(rule.sid, rule.trade_date): rule for rule in rules}
        )
        self.fees: Mapping[str, OrderFeePolicy] = MappingProxyType(
            {policy.version: policy for policy in fees}
        )
        if len(self.rules) != len(rules) or len(self.fees) != len(fees):
            raise ValueError("ambiguous rule/fee versions")
        for rule in rules:
            if rule.fee_version not in self.fees or not self.calendar.is_session(rule.trade_date):
                raise ValueError("rule missing fee policy or valid session")
        self._genesis = {
            "schema": "order-journal-v1", "account": account_view(account),
            "sessions": [day.isoformat() for day in self.sessions],
            "rules": [rule.to_dict() for _, rule in sorted(self.rules.items())],
            "fees": [policy.to_dict() for _, policy in sorted(self.fees.items())],
        }
        self._state = _State(copy.deepcopy(account), last_time=datetime.combine(self.sessions[0], time(), SHANGHAI))
        self.journal_path = journal_path
        if journal_path is not None:
            if journal_path.exists():
                raise FileExistsError("journal already exists; use OrderManager.restore")
            atomic_journal(journal_path, self.document())

    @property
    def account(self) -> AccountState:
        return copy.deepcopy(self._state.account)

    @property
    def orders(self) -> Dict[str, ManagedOrder]:
        return copy.deepcopy(self._state.orders)

    @property
    def intents(self) -> Dict[str, ExitIntent]:
        return copy.deepcopy(self._state.intents)

    @property
    def events(self) -> List[Dict[str, Any]]:
        return copy.deepcopy(self._state.events)

    def document(self) -> Dict[str, Any]:
        return copy.deepcopy({"genesis": self._genesis, "events": self._state.events})

    def state_view(self) -> Dict[str, Any]:
        return {"account": account_view(self._state.account),
                "orders": {key: order.to_dict() for key, order in sorted(self._state.orders.items())},
                "intents": {key: json_value(asdict(intent))
                            for key, intent in sorted(self._state.intents.items())}}

    def save(self, path: Path) -> None:
        atomic_journal(path, self.document())

    def _transact(self, event_id: str, kind: str, at: datetime, inputs: Dict[str, Any],
                  action: Callable[[_State], Dict[str, Any]]) -> None:
        if not event_id:
            raise ValueError("event_id is required")
        local(at)
        command = {"kind": kind, "at": at.isoformat(), "input": json_value(inputs)}
        fingerprint = digest(command)
        previous = self._state.fingerprints.get(event_id)
        if previous is not None:
            if previous != fingerprint:
                raise ValueError("conflicting duplicate event_id: " + event_id)
            return
        if self._state.last_time is not None and at < self._state.last_time:
            raise ValueError("events must be processed in timestamp/sequence order")
        candidate = copy.deepcopy(self._state)
        outcome = action(candidate)
        self._check(candidate)
        event = {"sequence": len(candidate.events) + 1, "event_id": event_id, **command,
                 "outcome": json_value(outcome),
                 "account_after": account_view(candidate.account),
                 "previous_hash": (candidate.events[-1]["sha256"] if candidate.events
                                   else digest(self._genesis))}
        event["sha256"] = digest(event)
        candidate.events.append(event)
        candidate.fingerprints[event_id] = fingerprint
        candidate.last_time = at
        if self.journal_path is not None:
            # Do not acknowledge/mutate live state if durable publication fails.
            atomic_journal(self.journal_path, {"genesis": self._genesis, "events": candidate.events})
        self._state = candidate

    @staticmethod
    def _check(state: _State) -> None:
        account = state.account
        if account.cash < 0 or account.frozen_cash < 0:
            raise ValueError("negative available/frozen cash")
        if sum((order.reserved_cash for order in state.orders.values()), ZERO) != account.frozen_cash:
            raise ValueError("cash reservations disagree with account")
        lots = {lot.lot_id: lot for lot in account.positions}
        reserved: Dict[str, int] = {}
        for order in state.orders.values():
            if not 0 <= order.filled_quantity <= order.request.quantity:
                raise ValueError("invalid filled quantity")
            if order.status not in ACTIVE and (order.reserved_cash or order.reserved_lots):
                raise ValueError("terminal order retains a reservation")
            if order.request.side is Side.SELL and order.status in ACTIVE:
                if sum(order.reserved_lots.values()) != order.remaining_quantity:
                    raise ValueError("sell reservation does not cover remaining quantity")
            for lot_id, quantity in order.reserved_lots.items():
                if quantity <= 0:
                    raise ValueError("nonpositive lot reservation")
                reserved[lot_id] = reserved.get(lot_id, 0) + quantity
        if any(lot.remaining_quantity < 0 for lot in lots.values()):
            raise ValueError("negative position")
        if any(lot_id not in lots or quantity > lots[lot_id].remaining_quantity
               for lot_id, quantity in reserved.items()):
            raise ValueError("positions are reserved more than once")

    def create_exit_intent(self, intent_id: str, sid: str, quantity: int, at: datetime) -> ExitIntent:
        positive_quantity(quantity)
        if not intent_id or not sid:
            raise ValueError("exit intent requires identifiers")

        def action(state: _State) -> Dict[str, Any]:
            if intent_id in state.intents:
                raise ValueError("duplicate exit intent")
            outstanding = sum(i.remaining_quantity for i in state.intents.values() if i.sid == sid)
            if outstanding + quantity > state.account.total_quantity(sid):
                raise ValueError("exit intents exceed current holdings")
            state.intents[intent_id] = ExitIntent(intent_id, sid, quantity, at)
            return {"remaining_quantity": quantity}

        self._transact("intent:" + intent_id, "EXIT_INTENT", at,
                       {"intent_id": intent_id, "sid": sid, "quantity": quantity}, action)
        return copy.deepcopy(self._state.intents[intent_id])

    @staticmethod
    def _active(state: _State, order_id: str) -> ManagedOrder:
        order = state.orders[order_id]
        if order.status not in ACTIVE:
            raise ValueError("order is terminal: " + order_id)
        return order

    @staticmethod
    def _available_lots(state: _State, sid: str, day: date) -> List[Tuple[str, int]]:
        reserved: Dict[str, int] = {}
        for order in state.orders.values():
            for lot_id, quantity in order.reserved_lots.items():
                reserved[lot_id] = reserved.get(lot_id, 0) + quantity
        return [(lot.lot_id, lot.remaining_quantity - reserved.get(lot.lot_id, 0))
                for lot in sorted(state.account.positions, key=lambda lot: (lot.buy_date, lot.lot_id))
                if lot.sid == sid and lot.sellable_from <= day
                and lot.remaining_quantity > reserved.get(lot.lot_id, 0)]

    @staticmethod
    def _take(lots: Sequence[Tuple[str, int]], quantity: int) -> Dict[str, int]:
        selected = {}
        for lot_id, available in lots:
            used = min(available, quantity)
            if used:
                selected[lot_id] = used
                quantity -= used
            if quantity == 0:
                break
        if quantity:
            raise ValueError("insufficient unreserved sellable shares")
        return selected

    def _reserve_cash(self, order: ManagedOrder) -> Decimal:
        if order.remaining_quantity == 0:
            return ZERO
        notional = order.request.limit_price * order.remaining_quantity
        policy = self.fees[order.fee_version]
        estimated = sum(policy.cumulative(order.request.side, order.notional + notional), ZERO)
        paid = order.commission + order.tax + order.transfer_fee
        return notional + max(ZERO, estimated - paid)

    def submit(self, request: OrderRequest) -> ManagedOrder:
        day = local(request.submitted_at).date()
        rule = self.rules.get((request.sid, day))
        if rule is None:
            raise ValueError("missing explicit historical session rules")
        fee = self.fees[rule.fee_version]
        if rule.available_at > request.submitted_at or fee.available_at > request.submitted_at:
            raise ValueError("rules/fees were unavailable at submission")
        if not fee.effective_from <= day <= fee.effective_until:
            raise ValueError("fee policy is not effective for this order")
        if (not rule.allows(request.submitted_at) or not rule.allows(request.eligible_at)
                or local(request.expires_at).date() != day
                or local(request.expires_at).time() > rule.windows[-1][1]):
            raise ValueError("DAY order is outside explicit session windows")
        if (request.limit_price % rule.price_tick != 0
                or not rule.lower_limit <= request.limit_price <= rule.upper_limit):
            raise ValueError("limit price violates tick or daily price boundaries")
        if request.side is Side.BUY:
            if request.quantity < rule.buy_minimum or (request.quantity - rule.buy_minimum) % rule.buy_step:
                raise ValueError("buy quantity violates submission rule")

        def action(state: _State) -> Dict[str, Any]:
            if request.client_order_id in state.orders:
                raise ValueError("duplicate client_order_id")
            order = ManagedOrder(request, rule.version, fee.version)
            if request.side is Side.BUY:
                reserved = self._reserve_cash(order)
                if reserved > state.account.cash:
                    order.status, order.reason = OrderStatus.REJECTED, "INSUFFICIENT_CASH"
                else:
                    state.account.cash -= reserved
                    state.account.frozen_cash += reserved
                    order.reserved_cash = reserved
            else:
                intent = state.intents.get(request.intent_id)
                if (intent is None or intent.sid != request.sid
                        or request.quantity > intent.remaining_quantity):
                    raise ValueError("sell order requires a matching remaining exit intent")
                if any(o.status in ACTIVE and o.request.intent_id == request.intent_id
                       for o in state.orders.values()):
                    raise ValueError("exit intent already has an active order")
                available = self._available_lots(state, request.sid, day)
                shares = sum(q for _, q in available)
                odd_allowed = (rule.allow_sell_all_odd_lot and request.quantity == shares
                               and shares == state.account.total_quantity(request.sid))
                if request.quantity % rule.sell_step and not odd_allowed:
                    raise ValueError("sell quantity violates submission rule")
                if request.quantity > shares:
                    order.status = OrderStatus.REJECTED
                    order.reason = ("T1_LOCKED" if state.account.sellable_quantity(request.sid, day)
                                    < request.quantity else "SHARES_ALREADY_RESERVED")
                else:
                    order.reserved_lots = self._take(available, request.quantity)
            state.orders[request.client_order_id] = order
            return order.to_dict()

        self._transact("submit:" + request.client_order_id, "SUBMIT", request.submitted_at,
                       {"request": request.to_dict()}, action)
        return copy.deepcopy(self._state.orders[request.client_order_id])

    def apply_fill(self, fill_id: str, order_id: str, quantity: int,
                   price: Decimal, at: datetime) -> ManagedOrder:
        positive_quantity(quantity)
        positive_price(price)
        if not fill_id:
            raise ValueError("fill_id is required")

        def action(state: _State) -> Dict[str, Any]:
            order = self._active(state, order_id)
            request = order.request
            rule = self.rules[(request.sid, local(request.submitted_at).date())]
            if not request.eligible_at <= at <= request.expires_at or not rule.allows(at, interval_end=True):
                raise ValueError("fill outside eligible order/session interval")
            if quantity > order.remaining_quantity:
                raise ValueError("fill exceeds remaining order quantity")
            if price % rule.price_tick or not rule.lower_limit <= price <= rule.upper_limit:
                raise ValueError("fill violates tick or price boundary")
            if ((request.side is Side.BUY and price > request.limit_price)
                    or (request.side is Side.SELL and price < request.limit_price)):
                raise ValueError("fill violates limit price")
            notional = order.notional + price * quantity
            commission, tax, transfer = self.fees[order.fee_version].cumulative(request.side, notional)
            fill = Fill(fill_id, order_id, request.sid, request.side, at, quantity, price,
                        commission - order.commission, tax - order.tax, ZERO,
                        transfer - order.transfer_fee)
            ledger = AccountLedger()
            old_reservation = order.reserved_cash
            allocations: Optional[Dict[str, int]] = None
            unlock = None
            if request.side is Side.BUY:
                unlock = self.calendar.next_session(local(at).date())
                state.account.cash += old_reservation
                state.account.frozen_cash -= old_reservation
            else:
                allocations = self._take(list(order.reserved_lots.items()), quantity)
            ledger.apply_fill(state.account, fill, unlock, allocations)
            order.filled_quantity += quantity
            order.notional, order.commission, order.tax, order.transfer_fee = notional, commission, tax, transfer
            order.status = OrderStatus.FILLED if order.remaining_quantity == 0 else OrderStatus.PARTIALLY_FILLED
            if request.side is Side.BUY:
                order.reserved_cash = self._reserve_cash(order)
                state.account.cash -= order.reserved_cash
                state.account.frozen_cash += order.reserved_cash
            else:
                assert allocations is not None
                for lot_id, used in allocations.items():
                    remaining = order.reserved_lots[lot_id] - used
                    if remaining:
                        order.reserved_lots[lot_id] = remaining
                    else:
                        del order.reserved_lots[lot_id]
                state.intents[request.intent_id].filled_quantity += quantity
            return {"fill": json_value(asdict(fill)), "sellable_from": json_value(unlock),
                    "lot_allocations": allocations, "order": order.to_dict()}

        self._transact("fill:" + fill_id, "FILL", at,
                       {"fill_id": fill_id, "order_id": order_id, "quantity": quantity,
                        "price": str(price)}, action)
        return copy.deepcopy(self._state.orders[order_id])

    def request_cancel(self, event_id: str, order_id: str, at: datetime) -> ManagedOrder:
        def action(state: _State) -> Dict[str, Any]:
            order = self._active(state, order_id)
            if at > order.request.expires_at or order.cancel_requested_at is not None:
                raise ValueError("cancel request is late or already pending")
            order.cancel_requested_at = at
            return {"status": order.status.value}

        self._transact(event_id, "CANCEL_REQUEST", at, {"order_id": order_id}, action)
        return copy.deepcopy(self._state.orders[order_id])

    def _terminate(self, event_id: str, order_id: str, at: datetime, expired: bool) -> ManagedOrder:
        def action(state: _State) -> Dict[str, Any]:
            order = self._active(state, order_id)
            if expired:
                if at < order.request.expires_at:
                    raise ValueError("cannot expire before the order deadline")
            elif order.cancel_requested_at is None or at < order.cancel_requested_at:
                raise ValueError("cancel acknowledgement requires a preceding request")
            state.account.cash += order.reserved_cash
            state.account.frozen_cash -= order.reserved_cash
            order.reserved_cash = ZERO
            order.reserved_lots.clear()
            order.status = OrderStatus.EXPIRED if expired else OrderStatus.CANCELLED
            return order.to_dict()

        self._transact(event_id, "EXPIRE" if expired else "CANCEL_ACK", at,
                       {"order_id": order_id}, action)
        return copy.deepcopy(self._state.orders[order_id])

    def acknowledge_cancel(self, event_id: str, order_id: str, at: datetime) -> ManagedOrder:
        return self._terminate(event_id, order_id, at, False)

    def expire(self, event_id: str, order_id: str, at: datetime) -> ManagedOrder:
        return self._terminate(event_id, order_id, at, True)

    def mark_to_market(self, prices: Mapping[str, Decimal], at: datetime) -> Dict[str, Any]:
        # Valuation is read-only and must not precede the last processed event.
        timestamp = local(at)
        if self._state.last_time is not None and timestamp < self._state.last_time:
            raise ValueError("valuation precedes current account state")
        market_value = ZERO
        for lot in self._state.account.positions:
            if lot.remaining_quantity:
                if lot.sid not in prices:
                    raise ValueError("missing valuation price: " + lot.sid)
                positive_price(prices[lot.sid])
                market_value += prices[lot.sid] * lot.remaining_quantity
        account = self._state.account
        return {"at": at.isoformat(), "cash": str(account.cash),
                "frozen_cash": str(account.frozen_cash), "receivables": str(account.receivables),
                "market_value": str(market_value),
                "total_asset": str(account.cash + account.frozen_cash + account.receivables + market_value)}

    @classmethod
    def from_document(cls, document: Dict[str, Any]) -> "OrderManager":
        genesis = document["genesis"]
        if genesis["schema"] != "order-journal-v1":
            raise ValueError("unsupported journal schema")
        manager = cls(account_from_view(genesis["account"]),
                      [date.fromisoformat(day) for day in genesis["sessions"]],
                      [SessionOrderRules.from_dict(rule) for rule in genesis["rules"]],
                      [OrderFeePolicy.from_dict(fee) for fee in genesis["fees"]])
        if manager._genesis != genesis:
            raise ValueError("noncanonical journal genesis")
        for event in document["events"]:
            inputs, at, kind = event["input"], datetime.fromisoformat(event["at"]), event["kind"]
            if kind == "EXIT_INTENT":
                manager.create_exit_intent(inputs["intent_id"], inputs["sid"], inputs["quantity"], at)
            elif kind == "SUBMIT":
                manager.submit(OrderRequest.from_dict(inputs["request"]))
            elif kind == "FILL":
                manager.apply_fill(inputs["fill_id"], inputs["order_id"], inputs["quantity"],
                                   Decimal(inputs["price"]), at)
            elif kind == "CANCEL_REQUEST":
                manager.request_cancel(event["event_id"], inputs["order_id"], at)
            elif kind == "CANCEL_ACK":
                manager.acknowledge_cancel(event["event_id"], inputs["order_id"], at)
            elif kind == "EXPIRE":
                manager.expire(event["event_id"], inputs["order_id"], at)
            else:
                raise ValueError("unknown journal event kind")
            if len(manager._state.events) != event["sequence"] or manager._state.events[-1] != event:
                raise ValueError("journal replay differs from persisted event")
        return manager

    @classmethod
    def restore(cls, path: Path) -> "OrderManager":
        manager = cls.from_document(json.loads(path.read_text(encoding="utf-8")))
        manager.journal_path = path
        return manager
