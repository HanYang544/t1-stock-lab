"""Deterministic P2 contract scenario; explicit synthetic fills, no market matching."""

import json
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Optional

from .artifacts import write_csv
from .daily_data import SHANGHAI, digest
from .daily_store import DailyStore
from .domain import AccountState, Side
from .journal_audit import reconstruct_journal
from .order_contracts import OrderFeePolicy, OrderRequest, SessionOrderRules, json_value
from .order_management import OrderManager


def run_order_demo(output: Path, calendar_store: Optional[Path] = None,
                   calendar_snapshot: Optional[str] = None) -> Dict[str, Any]:
    friday, monday, tuesday = date(2026, 9, 4), date(2026, 9, 7), date(2026, 9, 8)
    sessions = [friday, monday, tuesday, date(2026, 9, 9)]
    calendar_metadata: Dict[str, Any] = {"source": "synthetic"}
    if calendar_snapshot is not None and calendar_store is None:
        raise ValueError("calendar snapshot requires a daily store")
    if calendar_store is not None:
        store = DailyStore(calendar_store)
        snapshot = calendar_snapshot or store.manifest()["snapshot_id"]
        audit = store.audit(snapshot)
        if not audit["ok"]:
            raise ValueError("calendar source snapshot failed audit")
        calendar = store.calendar(snapshot)
        if any(not calendar.is_session(day) for day in sessions):
            raise ValueError("calendar source does not cover the contract scenario")
        if calendar.next_session(friday) != monday:
            raise ValueError("calendar source disagrees with the fixture's next session")
        sessions = calendar.sessions_between(friday, sessions[-1])
        calendar_metadata = {"source": "baostock", "store": str(calendar_store.resolve()),
                             "snapshot_id": snapshot, "data_sha256": audit["data_sha256"],
                             "historical_availability": "assumed; calendar fetched retrospectively"}

    def at(day: date, hour: int = 9, minute: int = 30) -> datetime:
        return datetime.combine(day, time(hour, minute), SHANGHAI)

    policy = OrderFeePolicy("synthetic-fees-v1", friday, tuesday, at(friday, 0, 0),
                            Decimal("0.0003"), Decimal("5"), Decimal("0.0005"), Decimal("0.00001"))
    rules = [SessionOrderRules(
        "SH600000", day, "synthetic-main-" + day.isoformat(), "synthetic-not-exchange-verified",
        at(day, 0, 0), Decimal("8"), Decimal("12"), Decimal("0.01"), 100, 100, 100, True,
        policy.version, ((time(9, 30), time(11, 30)), (time(13), time(15))),
    ) for day in (friday, monday, tuesday)]
    manager = OrderManager(AccountState(Decimal("10000")), sessions, rules, [policy])

    def order(order_id: str, day: date, side: Side, quantity: int,
              limit: str = "10", minute: int = 30, intent: str = "entry") -> OrderRequest:
        submitted = at(day, minute=minute)
        return OrderRequest(order_id, intent, "SH600000", side, quantity, Decimal(limit),
                            submitted, submitted + timedelta(seconds=1), at(day, 15, 0))

    # Friday: competing cash demand, partial buy, duplicate report, cancel/fill race,
    # rejected same-day sale and expiry of another unfilled buy.
    manager.submit(order("buy", friday, Side.BUY, 600))
    manager.submit(order("cash-rejected", friday, Side.BUY, 500))
    manager.apply_fill("buy-1", "buy", 200, Decimal("9.98"), at(friday, minute=31))
    manager.apply_fill("buy-1", "buy", 200, Decimal("9.98"), at(friday, minute=31))
    manager.request_cancel("cancel-request", "buy", at(friday, minute=32))
    manager.apply_fill("buy-2", "buy", 100, Decimal("9.99"), at(friday, minute=33))
    manager.acknowledge_cancel("cancel-ack", "buy", at(friday, minute=34))
    manager.create_exit_intent("exit", "SH600000", 300, at(friday, minute=35))
    manager.submit(order("t1-rejected", friday, Side.SELL, 300, "9.80", 36, "exit"))
    manager.submit(order("buy-expiry", friday, Side.BUY, 100, "9.90", 37))
    manager.expire("friday-close", "buy-expiry", at(friday, 15, 0))

    # Monday: only part of the exit fills. Restart with a live stock reservation.
    manager.submit(order("sell-monday", monday, Side.SELL, 300, "9.80", intent="exit"))
    manager.apply_fill("sell-1", "sell-monday", 100, Decimal("10.10"), at(monday, minute=31))
    reference = OrderManager.from_document(manager.document())
    output.mkdir(parents=True, exist_ok=True)
    journal_path = output / "order_journal.json"
    manager.save(journal_path)
    manager = OrderManager.restore(journal_path)
    for engine in (manager, reference):
        engine.expire("monday-close", "sell-monday", at(monday, 15, 0))
        engine.submit(order("sell-tuesday", tuesday, Side.SELL, 200, "9.80", intent="exit"))
        engine.apply_fill("sell-2", "sell-tuesday", 200, Decimal("10.20"), at(tuesday, minute=31))
    if manager.document() != reference.document() or manager.state_view() != reference.state_view():
        raise ValueError("restart differs from uninterrupted replay")

    # Compare every prefix against the independent accountant, not just final NAV.
    checkpoints = []
    full_document = manager.document()
    for count, event in enumerate(full_document["events"], 1):
        prefix = {"genesis": full_document["genesis"], "events": full_document["events"][:count]}
        online = OrderManager.from_document(prefix)
        day = datetime.fromisoformat(event["at"]).astimezone(SHANGHAI).date()
        audit = reconstruct_journal(prefix, day, online.state_view())
        checkpoints.append({"sequence": count, "event_id": event["event_id"], "ok": audit["ok"],
                            "errors": audit["errors"]})
        if not audit["ok"]:
            raise ValueError("independent prefix reconciliation failed")
    report = reconstruct_journal(manager.document(), tuesday, manager.state_view())
    nav = manager.mark_to_market({}, at(tuesday, 15, 0))
    if Decimal(nav["total_asset"]) != Decimal("10038.41"):
        raise ValueError("contract scenario differs from hand-calculated cash")

    orders = []
    for value in manager.orders.values():
        row = value.to_dict()
        request_fields = row.pop("request")
        row.update(request_fields)
        row["remaining_quantity"] = value.remaining_quantity
        row["reserved_lots"] = json.dumps(row["reserved_lots"], sort_keys=True)
        orders.append(row)
    fills = [event["outcome"]["fill"] for event in manager.events if event["kind"] == "FILL"]
    intents = [json_value(asdict(value)) for value in manager.intents.values()]
    tables = {"orders.csv": orders, "fills.csv": fills, "exit_intents.csv": intents,
              "cash_ledger.csv": report["cash_ledger"], "position_events.csv": report["position_events"]}
    for name, rows in tables.items():
        write_csv(output / name, rows, list(rows[0]))
    with (output / "order_events.jsonl").open("w", encoding="utf-8") as handle:
        for event in manager.events:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
    reconciliation = {key: value for key, value in report.items()
                      if key not in ("cash_ledger", "position_events")}
    reconciliation["checkpoints"] = checkpoints
    reconciliation["restart_matches_uninterrupted"] = True
    (output / "reconciliation.json").write_text(
        json.dumps(reconciliation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "run_id": "orders-contract-demo-v1", "created_at": datetime.now(SHANGHAI).isoformat(),
        "scope": "P2 synthetic order/account acceptance; no minute matching or strategy performance",
        "calendar": calendar_metadata, "rules_hash": digest(full_document["genesis"]["rules"]),
        "fees_hash": digest(full_document["genesis"]["fees"]), "journal_hash": report["journal_hash"],
        "state_hash": digest(manager.state_view()), "orders": len(orders), "fills": len(fills),
        "events": len(manager.events), "reconciliation_ok": report["ok"],
        "restart_matches_uninterrupted": True, "final_account": nav,
        "limitations": ["synthetic prices, daily limits and fee policy; not a broker fee quote",
                        "corporate actions/payables/unlisted equity rights not implemented",
                        "existing daily strategy loop still uses ExecutionSimulator",
                        "no external platform comparison"],
    }
    (output / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    return manifest
