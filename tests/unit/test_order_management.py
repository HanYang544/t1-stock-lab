import copy
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from t1lab.account import AccountLedger
from t1lab.daily_data import SHANGHAI, digest
from t1lab.domain import AccountState, Fill, OrderStatus, PositionLot, Side
from t1lab.journal_audit import reconstruct_journal
from t1lab.order_contracts import OrderFeePolicy, OrderRequest, SessionOrderRules
from t1lab.order_management import OrderManager

FRIDAY, MONDAY, TUESDAY = date(2026, 9, 4), date(2026, 9, 7), date(2026, 9, 8)
SESSIONS = [FRIDAY, MONDAY, TUESDAY, date(2026, 9, 9)]


def at(day=FRIDAY, hour=9, minute=None, second=0):
    resolved_minute = (30 if hour == 9 else 0) if minute is None else minute
    return datetime.combine(day, time(hour, resolved_minute, second), SHANGHAI)


def fixtures(cash="10000", positions=(), fees=None, rules=None, path=None):
    policy = OrderFeePolicy("test-fees-v1", FRIDAY, TUESDAY, at(FRIDAY, 0),
                            Decimal("0.0003"), Decimal("5"), Decimal("0.0005"), Decimal("0.00001"))
    fee_list = fees or [policy]
    rule_list = rules or [SessionOrderRules(
        "SH600000", day, "test-rule-" + day.isoformat(), "synthetic", at(day, 0),
        Decimal("8"), Decimal("12"), Decimal("0.01"), 100, 100, 100, True,
        fee_list[0].version, ((time(9, 30), time(11, 30)), (time(13), time(15))),
    ) for day in SESSIONS[:3]]
    return OrderManager(AccountState(Decimal(cash), positions=list(positions)), SESSIONS,
                        rule_list, fee_list, path)


def request(order_id="buy", quantity=200, side=Side.BUY, day=FRIDAY,
            limit="10", minute=30, intent_id=None):
    return OrderRequest(order_id, intent_id or "intent-" + order_id, "SH600000", side,
                        quantity, Decimal(limit), at(day, minute=minute),
                        at(day, minute=minute, second=1), at(day, 15))


def lot(lot_id="opening", quantity=300, buy=date(2026, 9, 3), sellable=FRIDAY):
    return PositionLot(lot_id, "SH600000", buy, sellable, quantity, quantity, Decimal("9"))


class LegacyLedgerAtomicityTests(unittest.TestCase):
    def fill(self, quantity=100, side=Side.SELL):
        return Fill("f", "o", "SH600000", side, at(), quantity, Decimal("10"),
                    Decimal("5"), Decimal("0"), Decimal("0"))

    def test_oversell_does_not_modify_lots_cash_or_exit_dates(self):
        account = AccountState(Decimal("100"), positions=[lot(quantity=100)])
        before = copy.deepcopy(account)
        ledger = AccountLedger()
        with self.assertRaisesRegex(ValueError, "exceeds sellable"):
            ledger.apply_fill(account, self.fill(200))
        self.assertEqual(account, before)
        self.assertEqual(ledger.actual_exit_dates, {})

    def test_duplicate_fill_is_idempotent_across_ledger_instances(self):
        account = AccountState(Decimal("10000"))
        fill = self.fill(side=Side.BUY)
        AccountLedger().apply_fill(account, fill, MONDAY)
        expected = copy.deepcopy(account)
        AccountLedger().apply_fill(account, fill, MONDAY)
        self.assertEqual(account, expected)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            AccountLedger().apply_fill(account, replace(fill, price=Decimal("11")), MONDAY)
        self.assertEqual(account, expected)

    def test_invalid_fills_are_atomic(self):
        account = AccountState(Decimal("10000"))
        for changes in ({"quantity": 0}, {"quantity": -1}, {"price": Decimal("NaN")},
                        {"commission": Decimal("-1")}, {"fill_time": datetime(2026, 9, 4)}):
            before = copy.deepcopy(account)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                AccountLedger().apply_fill(account, replace(self.fill(side=Side.BUY), **changes), MONDAY)
            self.assertEqual(account, before)


class OrderManagementTests(unittest.TestCase):
    def audit(self, manager, day=FRIDAY):
        result = reconstruct_journal(manager.document(), day, manager.state_view())
        self.assertTrue(result["ok"], result["errors"])
        return result

    def test_buy_reservation_blocks_competing_orders_and_releases_on_expiry(self):
        manager = fixtures(cash="3000")
        manager.submit(request())
        self.assertEqual(manager.account.cash, Decimal("994.98"))
        before = manager.account
        rejected = manager.submit(request("second", minute=31))
        self.assertEqual(rejected.status, OrderStatus.REJECTED)
        self.assertEqual(manager.account, before)
        manager.expire("expire-buy", "buy", at(FRIDAY, 15))
        self.assertEqual(manager.account.cash, Decimal("3000"))
        self.assertEqual(manager.account.frozen_cash, Decimal("0"))
        self.audit(manager)

    def test_partial_fills_share_minimum_commission_and_allow_odd_fill_sizes(self):
        split, whole = fixtures(cash="20000"), fixtures(cash="20000")
        for manager in (split, whole):
            manager.submit(request(quantity=1000))
        for index, quantity in enumerate((1, 199, 300, 500)):
            split.apply_fill("f" + str(index), "buy", quantity, Decimal("9.99"), at(minute=31 + index))
            self.audit(split)
        whole.apply_fill("whole", "buy", 1000, Decimal("9.99"), at(minute=34))
        self.assertEqual(split.account.cash, whole.account.cash)
        self.assertEqual(split.orders["buy"].commission, Decimal("5.00"))
        self.assertEqual(split.orders["buy"].transfer_fee, Decimal("0.10"))
        self.assertEqual(split.account.frozen_cash, 0)
        self.assertEqual(split.account.sellable_quantity("SH600000", FRIDAY), 0)
        self.assertEqual(split.account.sellable_quantity("SH600000", MONDAY), 1000)

    def test_cancel_request_can_be_followed_by_fill_until_ack_then_never_revives(self):
        manager = fixtures()
        manager.submit(request(quantity=300))
        manager.apply_fill("first", "buy", 100, Decimal("9.99"), at(minute=31))
        manager.request_cancel("cancel-req", "buy", at(minute=32))
        manager.apply_fill("race", "buy", 50, Decimal("9.99"), at(minute=33))
        manager.acknowledge_cancel("cancel-ack", "buy", at(minute=34))
        self.assertEqual(manager.orders["buy"].status, OrderStatus.CANCELLED)
        self.assertEqual(manager.account.total_quantity("SH600000"), 150)
        self.assertEqual(manager.account.frozen_cash, 0)
        before = manager.document()
        with self.assertRaisesRegex(ValueError, "terminal"):
            manager.apply_fill("late", "buy", 1, Decimal("9.99"), at(minute=35))
        self.assertEqual(manager.document(), before)
        self.audit(manager)

    def test_repeated_reports_do_not_book_again_and_conflicts_fail_atomically(self):
        manager = fixtures()
        order = request()
        manager.submit(order)
        manager.apply_fill("f", "buy", 100, Decimal("10"), at(minute=31))
        before_state, before_events = manager.state_view(), manager.events
        manager.submit(order)
        manager.apply_fill("f", "buy", 100, Decimal("10"), at(minute=31))
        self.assertEqual(manager.state_view(), before_state)
        self.assertEqual(manager.events, before_events)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            manager.apply_fill("f", "buy", 200, Decimal("10"), at(minute=31))
        self.assertEqual(manager.state_view(), before_state)

    def test_sell_orders_consume_their_own_reserved_lots(self):
        manager = fixtures(positions=[lot("older", 100, date(2026, 9, 2)), lot("newer", 100)])
        manager.create_exit_intent("one", "SH600000", 100, at(minute=30))
        manager.create_exit_intent("two", "SH600000", 100, at(minute=30))
        manager.submit(request("s1", 100, Side.SELL, intent_id="one"))
        manager.submit(request("s2", 100, Side.SELL, intent_id="two"))
        manager.apply_fill("second-first", "s2", 100, Decimal("10"), at(minute=31))
        quantities = {p.lot_id: p.remaining_quantity for p in manager.account.positions}
        self.assertEqual(quantities, {"older": 100, "newer": 0})
        self.assertEqual(manager.orders["s1"].reserved_lots, {"older": 100})
        manager.apply_fill("first-second", "s1", 100, Decimal("10"), at(minute=32))
        self.assertEqual(manager.account.total_quantity("SH600000"), 0)
        self.audit(manager)

    def test_t1_and_partial_exit_carry_as_new_order_next_session(self):
        manager = fixtures()
        manager.submit(request())
        manager.apply_fill("b", "buy", 200, Decimal("10"), at(minute=31))
        manager.create_exit_intent("exit", "SH600000", 200, at(minute=32))
        rejected = manager.submit(request("locked", 200, Side.SELL, minute=33, intent_id="exit"))
        self.assertEqual(rejected.reason, "T1_LOCKED")
        manager.submit(request("monday", 200, Side.SELL, MONDAY, intent_id="exit"))
        manager.apply_fill("s1", "monday", 100, Decimal("10"), at(MONDAY, minute=31))
        manager.expire("close-monday", "monday", at(MONDAY, 15))
        self.assertEqual(manager.intents["exit"].remaining_quantity, 100)
        manager.submit(request("tuesday", 100, Side.SELL, TUESDAY, intent_id="exit"))
        manager.apply_fill("s2", "tuesday", 100, Decimal("10"), at(TUESDAY, minute=31))
        self.assertEqual(manager.intents["exit"].remaining_quantity, 0)
        self.assertEqual(manager.orders["monday"].commission, Decimal("5"))
        self.assertEqual(manager.orders["tuesday"].commission, Decimal("5"))
        self.audit(manager, TUESDAY)

    def test_invalid_or_early_fill_and_early_expiry_leave_state_unchanged(self):
        for quantity, price, timestamp in ((201, "10", at(minute=31)), (100, "10.01", at(minute=31)),
                                           (100, "10", at()), (100, "10", at(FRIDAY, 12))):
            manager = fixtures()
            manager.submit(request())
            before = manager.document(), manager.state_view()
            with self.subTest(quantity=quantity, price=price, at=timestamp), self.assertRaises(ValueError):
                manager.apply_fill("bad", "buy", quantity, Decimal(price), timestamp)
            self.assertEqual((manager.document(), manager.state_view()), before)
        with self.assertRaisesRegex(ValueError, "before"):
            manager.expire("too-early", "buy", at(minute=31))

    def test_rules_are_required_and_future_versions_are_rejected(self):
        manager = fixtures()
        before = manager.document()
        with self.assertRaisesRegex(ValueError, "historical"):
            manager.submit(replace(request(), sid="SH600009"))
        with self.assertRaisesRegex(ValueError, "tick"):
            manager.submit(replace(request(), limit_price=Decimal("10.001")))
        original = list(manager.rules.values())
        future = replace(original[0], available_at=at(minute=31))
        future_manager = fixtures(rules=[future] + original[1:])
        with self.assertRaisesRegex(ValueError, "unavailable"):
            future_manager.submit(request())
        self.assertEqual(manager.document(), before)

    def test_missing_valuation_cannot_fall_back_to_cost(self):
        manager = fixtures(positions=[lot()])
        with self.assertRaisesRegex(ValueError, "missing valuation"):
            manager.mark_to_market({}, at())
        nav = manager.mark_to_market({"SH600000": Decimal("10")}, at())
        self.assertEqual(Decimal(nav["total_asset"]), Decimal("13000"))

    def test_independent_audit_detects_live_account_corruption(self):
        manager = fixtures()
        manager.submit(request())
        manager.apply_fill("f", "buy", 100, Decimal("10"), at(minute=31))
        corrupted = manager.state_view()
        corrupted["account"]["cash"] = str(Decimal(corrupted["account"]["cash"]) + 1)
        report = reconstruct_journal(manager.document(), FRIDAY, corrupted)
        self.assertFalse(report["ok"])
        self.assertIn("account money mismatch", report["errors"])

    def test_independent_audit_catches_wrong_fees_even_if_hash_is_recomputed(self):
        manager = fixtures()
        manager.submit(request())
        manager.apply_fill("f", "buy", 100, Decimal("10"), at(minute=31))
        tampered = manager.document()
        event = tampered["events"][-1]
        event["outcome"]["fill"]["commission"] = "0"
        event["sha256"] = digest({k: v for k, v in event.items() if k != "sha256"})
        with self.assertRaisesRegex(ValueError, "fee"):
            reconstruct_journal(tampered, FRIDAY)

    def test_durable_restart_preserves_reservations_and_deduplication(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            manager = fixtures(path=path)
            manager.submit(request())
            manager.apply_fill("f", "buy", 100, Decimal("10"), at(minute=31))
            restored = OrderManager.restore(path)
            self.assertEqual(restored.state_view(), manager.state_view())
            restored.apply_fill("f", "buy", 100, Decimal("10"), at(minute=31))
            self.assertEqual(restored.events, manager.events)
            for engine in (manager, restored):
                engine.apply_fill("g", "buy", 100, Decimal("10"), at(minute=32))
            self.assertEqual(restored.document(), manager.document())
            self.audit(restored)

    def test_persistence_failure_does_not_mutate_live_state_or_journal(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "journal.json"
            manager = fixtures(path=path)
            before = manager.state_view(), path.read_bytes(), manager.events
            with patch("t1lab.order_management.atomic_journal", side_effect=OSError("disk error")):
                with self.assertRaises(OSError):
                    manager.submit(request())
            self.assertEqual((manager.state_view(), path.read_bytes(), manager.events), before)

    def test_public_account_and_orders_are_read_only_copies(self):
        manager = fixtures()
        manager.submit(request())
        before = manager.state_view()
        manager.account.cash = Decimal("999999")
        manager.orders["buy"].reserved_cash = Decimal(0)
        self.assertEqual(manager.state_view(), before)

    def test_sell_split_fees_match_whole_order_above_minimum(self):
        split = fixtures(cash="0", positions=[lot(quantity=4000)])
        whole = fixtures(cash="0", positions=[lot(quantity=4000)])
        for manager in (split, whole):
            manager.create_exit_intent("exit", "SH600000", 4000, at())
            manager.submit(request("sell", 4000, Side.SELL, intent_id="exit"))
        for index, quantity in enumerate((1, 99, 900, 3000)):
            split.apply_fill("split" + str(index), "sell", quantity, Decimal("10"), at(minute=31 + index))
        whole.apply_fill("whole", "sell", 4000, Decimal("10"), at(minute=34))
        self.assertEqual(split.account.cash, whole.account.cash)
        self.assertEqual(split.account.cash, Decimal("39967.60"))
        self.audit(split)

    def test_long_calendar_closure_does_not_unlock_using_natural_days(self):
        base = fixtures()
        reopening = date(2026, 9, 14)  # deliberately synthetic extended closure
        manager = OrderManager(AccountState(Decimal("10000")), [FRIDAY, reopening],
                               [base.rules[("SH600000", FRIDAY)]], list(base.fees.values()))
        manager.submit(request())
        manager.apply_fill("f", "buy", 200, Decimal("10"), at(minute=31))
        self.assertEqual(manager.account.sellable_quantity("SH600000", MONDAY), 0)
        self.assertEqual(manager.account.sellable_quantity("SH600000", reopening), 200)
        self.assertEqual(self.audit(manager, MONDAY)["quantities"]["SH600000"]["locked"], 200)

    def test_future_fill_change_preserves_prior_event_prefix(self):
        left, right = fixtures(), fixtures()
        for manager in (left, right):
            manager.submit(request())
            manager.apply_fill("first", "buy", 100, Decimal("10"), at(minute=31))
        prefix = left.events
        left.apply_fill("second", "buy", 100, Decimal("9.99"), at(minute=32))
        right.apply_fill("second", "buy", 100, Decimal("9.50"), at(minute=32))
        self.assertEqual(left.events[:2], prefix)
        self.assertEqual(right.events[:2], prefix)
        self.assertNotEqual(left.account.cash, right.account.cash)
