"""Independent account reconstruction from business inputs, not engine cash deltas.

This module intentionally does not import OrderManager, AccountLedger, or their
fee/reservation methods. It recomputes money, FIFO allocations and next sessions.
"""

import copy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from .daily_data import digest


def _fees(policy: Dict[str, Any], side: str, turnover: Decimal) -> List[Decimal]:
    if turnover == 0:
        return [Decimal(0), Decimal(0), Decimal(0)]
    commission = turnover * Decimal(policy["commission_rate"])
    if commission < Decimal(policy["minimum_commission"]):
        commission = Decimal(policy["minimum_commission"])
    tax = turnover * Decimal(policy["sell_tax_rate"]) if side == "SELL" else Decimal(0)
    return [value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) for value in
            (commission, tax, turnover * Decimal(policy["transfer_rate"]))]


def _reserve(order: Dict[str, Any], policies: Dict[str, Any]) -> Decimal:
    remaining: int = order["request"]["quantity"] - order["filled_quantity"]
    if remaining == 0:
        return Decimal(0)
    protected = Decimal(order["request"]["limit_price"]) * remaining
    projected = _fees(policies[order["fee_version"]], "BUY", order["notional"] + protected)
    paid: Decimal = order["commission"] + order["tax"] + order["transfer_fee"]
    return protected + max(Decimal(0), sum(projected) - paid)


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json(item) for item in value]
    return value


def reconstruct_journal(document: Dict[str, Any], as_of: date,
                        expected: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    genesis = document["genesis"]
    if genesis["schema"] != "order-journal-v1":
        raise ValueError("unsupported journal schema")
    opening = genesis["account"]
    if Decimal(opening["frozen_cash"]) != 0:
        raise ValueError("opening reservations are not represented by the journal")
    money = Decimal(opening["cash"])
    receivables = Decimal(opening["receivables"])
    lots = {lot["lot_id"]: copy.deepcopy(lot) for lot in opening["positions"]}
    if len(lots) != len(opening["positions"]):
        raise ValueError("duplicate opening lot")
    orders: Dict[str, Any] = {}
    intents: Dict[str, Any] = {}
    policies = {row["version"]: row for row in genesis["fees"]}
    rules = {(row["sid"], row["trade_date"]): row for row in genesis["rules"]}
    sessions = sorted(genesis["sessions"])
    previous_hash = digest(genesis)
    event_ids = set()
    previous_time = None
    cash_rows = []
    position_rows = []

    def frozen() -> Decimal:
        return sum((order["reserved_cash"] for order in orders.values()), Decimal(0))

    def active(order_id: str) -> Dict[str, Any]:
        order: Dict[str, Any] = orders[order_id]
        if order["status"] not in ("SUBMITTED", "PARTIALLY_FILLED"):
            raise ValueError("journal changes a terminal order")
        return order

    for sequence, event in enumerate(document["events"], 1):
        payload = {key: value for key, value in event.items() if key != "sha256"}
        if (event["sequence"] != sequence or event["previous_hash"] != previous_hash
                or digest(payload) != event["sha256"] or event["event_id"] in event_ids):
            raise ValueError("journal hash/sequence/unique-ID check failed")
        timestamp = datetime.fromisoformat(event["at"])
        if timestamp.utcoffset() is None or (previous_time is not None and timestamp < previous_time):
            raise ValueError("journal time order violation")
        day = timestamp.astimezone(timezone(timedelta(hours=8))).date().isoformat()
        if day < sessions[0]:
            raise ValueError("journal event precedes opening session")
        if day > as_of.isoformat():
            raise ValueError("audit date precedes journal events")
        event_ids.add(event["event_id"])
        previous_hash, previous_time = event["sha256"], timestamp
        before_frozen, before_money = frozen(), money
        inputs, kind = event["input"], event["kind"]
        charge = [Decimal(0), Decimal(0), Decimal(0)]
        if kind == "EXIT_INTENT":
            intent_id = inputs["intent_id"]
            if intent_id in intents:
                raise ValueError("duplicate exit intent")
            intents[intent_id] = {**inputs, "created_at": event["at"], "filled_quantity": 0}
        elif kind == "SUBMIT":
            request = copy.deepcopy(inputs["request"])
            order_id = request["client_order_id"]
            if order_id in orders:
                raise ValueError("duplicate order")
            rule = rules[(request["sid"], day)]
            order = {"request": request, "rule_version": rule["version"],
                     "fee_version": rule["fee_version"], "status": "SUBMITTED", "reason": "",
                     "filled_quantity": 0, "notional": Decimal(0), "commission": Decimal(0),
                     "tax": Decimal(0), "transfer_fee": Decimal(0), "reserved_cash": Decimal(0),
                     "reserved_lots": {}, "cancel_requested_at": None}
            if request["side"] == "BUY":
                required = _reserve(order, policies)
                if required > money - frozen():
                    order["status"], order["reason"] = "REJECTED", "INSUFFICIENT_CASH"
                else:
                    order["reserved_cash"] = required
            else:
                reserved_shares: Dict[str, int] = {}
                for existing in orders.values():
                    for lot_id, quantity in existing["reserved_lots"].items():
                        reserved_shares[lot_id] = reserved_shares.get(lot_id, 0) + quantity
                eligible = sorted((lot for lot in lots.values() if lot["sid"] == request["sid"]
                                   and lot["sellable_from"] <= day),
                                  key=lambda lot: (lot["buy_date"], lot["lot_id"]))
                available = sum(lot["remaining_quantity"] - reserved_shares.get(lot["lot_id"], 0)
                                for lot in eligible)
                if available < request["quantity"]:
                    order["status"] = "REJECTED"
                    order["reason"] = ("T1_LOCKED" if sum(lot["remaining_quantity"] for lot in eligible)
                                       < request["quantity"] else "SHARES_ALREADY_RESERVED")
                else:
                    remaining = request["quantity"]
                    for lot in eligible:
                        used = min(remaining, lot["remaining_quantity"] - reserved_shares.get(lot["lot_id"], 0))
                        if used:
                            order["reserved_lots"][lot["lot_id"]] = used
                            remaining -= used
                        if remaining == 0:
                            break
            orders[order_id] = order
            if _json(order) != event["outcome"]:
                raise ValueError("independent submission/reservation differs at " + event["event_id"])
        elif kind == "FILL":
            order = active(inputs["order_id"])
            request = order["request"]
            quantity, price = inputs["quantity"], Decimal(inputs["price"])
            if (type(quantity) is not int or not 0 < quantity <= request["quantity"] - order["filled_quantity"]
                    or not price.is_finite() or price <= 0
                    or not datetime.fromisoformat(request["eligible_at"]) <= timestamp
                    <= datetime.fromisoformat(request["expires_at"])):
                raise ValueError("invalid fill quantity/price/time")
            if ((request["side"] == "BUY" and price > Decimal(request["limit_price"]))
                    or (request["side"] == "SELL" and price < Decimal(request["limit_price"]))):
                raise ValueError("fill exceeds order limit")
            gross = quantity * price
            new_notional = order["notional"] + gross
            cumulative = _fees(policies[order["fee_version"]], request["side"], new_notional)
            charge = [cumulative[i] - order[key]
                      for i, key in enumerate(("commission", "tax", "transfer_fee"))]
            unlock = None
            allocations = None
            if request["side"] == "BUY":
                money -= gross + sum(charge)
                later = [session for session in sessions if session > day]
                if not later:
                    raise ValueError("missing next trading session for buy")
                unlock = later[0]
                lot_id = "lot-" + inputs["fill_id"]
                if lot_id in lots:
                    raise ValueError("duplicate bought lot")
                lots[lot_id] = {"lot_id": lot_id, "sid": request["sid"], "buy_date": day,
                                "sellable_from": unlock, "initial_quantity": quantity,
                                "remaining_quantity": quantity, "cost_price": str((gross + sum(charge)) / quantity)}
                position_rows.append({"event_id": event["event_id"], "lot_id": lot_id,
                                      "sid": request["sid"], "quantity_delta": quantity,
                                      "remaining_quantity": quantity, "sellable_from": unlock})
            else:
                money += gross - sum(charge)
                needed = quantity
                allocations = {}
                for lot_id, reserved in list(order["reserved_lots"].items()):
                    taken = min(needed, reserved)
                    if lots[lot_id]["sellable_from"] > day or taken > lots[lot_id]["remaining_quantity"]:
                        raise ValueError("T+1 or oversell violation")
                    allocations[lot_id] = taken
                    lots[lot_id]["remaining_quantity"] -= taken
                    order["reserved_lots"][lot_id] -= taken
                    if order["reserved_lots"][lot_id] == 0:
                        del order["reserved_lots"][lot_id]
                    needed -= taken
                    position_rows.append({"event_id": event["event_id"], "lot_id": lot_id,
                                          "sid": request["sid"], "quantity_delta": -taken,
                                          "remaining_quantity": lots[lot_id]["remaining_quantity"],
                                          "sellable_from": lots[lot_id]["sellable_from"]})
                    if needed == 0:
                        break
                if needed:
                    raise ValueError("fill consumes unreserved shares")
                intents[request["intent_id"]]["filled_quantity"] += quantity
            order["notional"] = new_notional
            order["filled_quantity"] += quantity
            order["commission"], order["tax"], order["transfer_fee"] = cumulative
            order["status"] = "FILLED" if order["filled_quantity"] == request["quantity"] else "PARTIALLY_FILLED"
            if request["side"] == "BUY":
                order["reserved_cash"] = _reserve(order, policies)
            result = event["outcome"]
            if (_json(order) != result["order"] or result["sellable_from"] != unlock
                    or result["lot_allocations"] != allocations):
                raise ValueError("independent fill/reservation differs at " + event["event_id"])
            for i, fee_name in enumerate(("commission", "tax", "transfer_fee")):
                if charge[i] != Decimal(result["fill"][fee_name]):
                    raise ValueError("independent fee differs at " + event["event_id"])
            fill = result["fill"]
            if (fill["fill_id"] != inputs["fill_id"] or fill["order_id"] != inputs["order_id"]
                    or fill["sid"] != request["sid"] or fill["side"] != request["side"]
                    or fill["fill_time"] != event["at"] or fill["quantity"] != quantity
                    or Decimal(fill["price"]) != price or Decimal(fill["slippage"]) != 0):
                raise ValueError("fill report differs from business inputs")
        elif kind == "CANCEL_REQUEST":
            order = active(inputs["order_id"])
            if order["cancel_requested_at"] is not None:
                raise ValueError("duplicate pending cancel request")
            order["cancel_requested_at"] = event["at"]
        elif kind in ("CANCEL_ACK", "EXPIRE"):
            order = active(inputs["order_id"])
            if kind == "CANCEL_ACK" and order["cancel_requested_at"] is None:
                raise ValueError("cancel acknowledgement without request")
            if kind == "EXPIRE" and timestamp < datetime.fromisoformat(order["request"]["expires_at"]):
                raise ValueError("early expiry")
            order["reserved_cash"] = Decimal(0)
            order["reserved_lots"] = {}
            order["status"] = "CANCELLED" if kind == "CANCEL_ACK" else "EXPIRED"
            if _json(order) != event["outcome"]:
                raise ValueError("independent terminal state differs")
        else:
            raise ValueError("unknown business event")
        after_frozen = frozen()
        if money - after_frozen < 0 or after_frozen < 0:
            raise ValueError("negative reconstructed available/frozen cash")
        recorded_account = event["account_after"]
        if (Decimal(recorded_account["cash"]) != money - after_frozen
                or Decimal(recorded_account["frozen_cash"]) != after_frozen
                or Decimal(recorded_account["receivables"]) != receivables
                or recorded_account["positions"] != [lots[key] for key in sorted(lots)]):
            raise ValueError("independent account differs at " + event["event_id"])
        cash_rows.append({"sequence": sequence, "event_id": event["event_id"], "at": event["at"],
                          "kind": kind, "available_delta": str(money - after_frozen - before_money + before_frozen),
                          "frozen_delta": str(after_frozen - before_frozen),
                          "cash": str(money - after_frozen), "frozen_cash": str(after_frozen),
                          "commission": str(charge[0]), "tax": str(charge[1]), "transfer_fee": str(charge[2])})
    state = {"account": {"cash": str(money - frozen()), "frozen_cash": str(frozen()),
                         "receivables": str(receivables),
                         "positions": [lots[key] for key in sorted(lots)]},
             "orders": _json(orders), "intents": intents}
    errors = []
    if expected is not None:
        for name in ("account", "orders", "intents"):
            # Decimal scale is formatting, not a money mismatch. Normalize numeric values
            # via Decimal for the account totals, but retain exact quantities and lot costs.
            if name == "account":
                if any(Decimal(state[name][key]) != Decimal(expected[name][key])
                       for key in ("cash", "frozen_cash", "receivables")):
                    errors.append("account money mismatch")
                if state[name]["positions"] != expected[name]["positions"]:
                    errors.append("position lots mismatch")
            elif state[name] != expected[name]:
                errors.append(name + " mismatch")
    quantities: Dict[str, Dict[str, int]] = {}
    for lot in lots.values():
        bucket = quantities.setdefault(lot["sid"], {"total": 0, "sellable": 0, "locked": 0})
        bucket["total"] += lot["remaining_quantity"]
        bucket["sellable" if lot["sellable_from"] <= as_of.isoformat() else "locked"] += lot["remaining_quantity"]
    return {"ok": not errors, "errors": errors, "event_count": len(event_ids), "as_of": as_of.isoformat(),
            "journal_hash": previous_hash, "state": state, "quantities": quantities,
            "cash_ledger": cash_rows, "position_events": position_rows}
