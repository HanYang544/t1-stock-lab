import copy
import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path

from t1lab.__main__ import main
from t1lab.domain import AccountState, ExecutionSnapshot, OrderStatus, Side
from t1lab.order_demo import run_order_demo
from tests.unit.test_t1_position_lock import _engine
from tests.unit.test_order_management import at, FRIDAY
from t1lab.domain import Order


class OrderDemoTests(unittest.TestCase):
    def test_complete_scenario_reconciles_every_event_and_is_deterministic(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            first = run_order_demo(output)
            events = (output / "order_events.jsonl").read_bytes()
            second = run_order_demo(output)
            self.assertEqual(first["state_hash"], second["state_hash"])
            self.assertEqual(first["journal_hash"], second["journal_hash"])
            self.assertEqual((output / "order_events.jsonl").read_bytes(), events)
            self.assertEqual(first["orders"], 6)
            self.assertEqual(first["fills"], 4)
            self.assertEqual(first["events"], 15)
            self.assertEqual(first["final_account"]["cash"], "10038.41")
            report = json.loads((output / "reconciliation.json").read_text())
            self.assertTrue(report["restart_matches_uninterrupted"])
            self.assertEqual(len(report["checkpoints"]), 15)
            self.assertTrue(all(row["ok"] for row in report["checkpoints"]))
            with (output / "orders.csv").open() as handle:
                orders = {row["client_order_id"]: row for row in csv.DictReader(handle)}
            self.assertEqual(orders["cash-rejected"]["reason"], "INSUFFICIENT_CASH")
            self.assertEqual(orders["t1-rejected"]["reason"], "T1_LOCKED")
            self.assertEqual(orders["buy"]["status"], "CANCELLED")
            self.assertEqual(orders["sell-monday"]["status"], "EXPIRED")
            self.assertEqual(orders["sell-tuesday"]["intent_id"], "exit")

    def test_independent_cli_can_audit_saved_journal(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            run_order_demo(output)
            audit_path = output / "independent.json"
            with redirect_stdout(io.StringIO()):
                result = main(["account-audit", "--journal", str(output / "order_journal.json"),
                               "--as-of", "2026-09-08", "--output", str(audit_path)])
            self.assertEqual(result, 0)
            report = json.loads(audit_path.read_text())
            self.assertTrue(report["ok"])
            self.assertEqual(Decimal(report["state"]["account"]["cash"]), Decimal("10038.41"))

    def test_legacy_execution_cannot_revive_terminal_orders(self):
        _, engine, security = _engine()
        account = AccountState(Decimal("10000"))
        for status in (OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.EXPIRED, OrderStatus.REJECTED):
            order = Order("terminal", FRIDAY, "AAA", Side.BUY, 100, 100, status, "original", at())
            before = copy.deepcopy(order), copy.deepcopy(account)
            result = engine.execute(order, ExecutionSnapshot("AAA", FRIDAY, Decimal("10"),
                                    Decimal("10"), True, True, 100), security, account, at(minute=31))
            self.assertIsNone(result.fill)
            self.assertEqual(result.event_reason, "ORDER_TERMINAL")
            self.assertEqual((order, account), before)
