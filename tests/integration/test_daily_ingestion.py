import copy
import csv
import io
import sqlite3
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from t1lab.__main__ import main
from t1lab.baostock_adapter import BaoStockSource
from t1lab.daily_data import SHANGHAI, DailyDataError, DailySyncConfig
from t1lab.daily_store import DailyStore
from t1lab.daily_sync import sync_daily
from tests.unit.test_daily_data import daily_row


def hanging_worker(connection):
    time.sleep(10)


class FixtureSource:
    version = "fixture-v1"

    def __init__(self):
        self.calls = []
        self.omit = set()
        self.changes = {}
        self.listed = {}
        self.removed = {}
        self.duplicate = False
        self.calendar_gap = False

    def query(self, method, **params):
        self.calls.append((method, params))
        if method == "query_stock_basic":
            return [{"code": params["code"], "code_name": "Fixture", "type": "1", "status": "0",
                     "ipoDate": self.listed.get(params["code"], "2000-01-01"),
                     "outDate": self.removed.get(params["code"], "")}]
        start = date.fromisoformat(params["start_date"])
        end = date.fromisoformat(params["end_date"])
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        if method == "query_trade_dates":
            rows = [{"calendar_date": d.isoformat(), "is_trading_day": str(int(d.weekday() < 5))}
                    for d in days]
            return rows[1:] if self.calendar_gap else rows
        assert method == "query_history_k_data_plus"
        assert params["frequency"] == "d" and params["adjustflag"] == "3"
        code = params["code"]
        rows = []
        for day in days:
            text = day.isoformat()
            if day.weekday() >= 5 or (code, text) in self.omit:
                continue
            if text < self.listed.get(code, "2000-01-01") or text >= self.removed.get(code, "9999-12-31"):
                continue
            rows.append(daily_row(text, code, **self.changes.get((code, text), {})))
        return copy.deepcopy(rows + rows[:1] if self.duplicate else rows)


class DailyIngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = DailyStore(Path(self.temp.name) / "daily.sqlite3")
        self.source = FixtureSource()
        self.config = DailySyncConfig(("sh.600000", "sz.000001"), date(2026, 8, 31), overlap_sessions=2)
        self.now = datetime(2026, 9, 8, 20, tzinfo=SHANGHAI)

    def sync(self, end=date(2026, 9, 2), full=False):
        return sync_daily(self.source, self.store, self.config, end, full, clock=lambda: self.now)

    def test_history_incremental_revision_and_frozen_old_snapshot(self):
        first = self.sync()
        first_records = self.store.records(first["snapshot_id"])
        self.assertEqual(first["row_count"], 6)
        self.source.changes[("sh.600000", "2026-09-02")] = {"close": "10.6000"}
        self.now += timedelta(hours=1)
        second = self.sync(date(2026, 9, 4))
        self.assertEqual(second["refresh_start"], "2026-09-01")
        self.assertEqual(second["new_rows"], 4)
        self.assertEqual(second["revised_rows"], 1)
        self.assertEqual(second["row_count"], 10)
        self.assertEqual(self.store.records(first["snapshot_id"]), first_records)
        self.assertTrue(self.store.audit(first["snapshot_id"])["ok"])
        self.assertTrue(self.store.audit(second["snapshot_id"])["ok"])
        before_revision = self.store.read_bars(second["snapshot_id"], self.now - timedelta(minutes=1))
        self.assertEqual(before_revision, [])  # this snapshot had not yet been published
        self.assertEqual(len(self.store.read_bars(first["snapshot_id"], self.now - timedelta(minutes=1))), 6)
        repeat = self.sync(date(2026, 9, 4))
        self.assertEqual(repeat["new_rows"], 0)
        self.assertEqual(repeat["revised_rows"], 0)
        self.assertEqual(repeat["data_sha256"], second["data_sha256"])

    def test_partial_batch_failure_keeps_active_snapshot_and_raw_evidence(self):
        first = self.sync()
        self.source.omit.add(("sz.000001", "2026-09-03"))
        with self.assertRaisesRegex(DailyDataError, "coverage"):
            self.sync(date(2026, 9, 3))
        self.assertEqual(self.store.latest_id(), first["snapshot_id"])
        self.assertEqual(len(self.store.records(first["snapshot_id"])), 6)
        attempt = self.store.latest_attempt()
        self.assertEqual(attempt["status"], "failed")
        self.assertEqual(attempt["report"]["issues"][0]["missing_dates"], ["2026-09-03"])
        with sqlite3.connect(self.store.path) as db:
            raw_count = db.execute("SELECT COUNT(*) FROM raw_responses WHERE attempt_id = ?",
                                   (attempt["report"]["snapshot_id"],)).fetchone()[0]
        self.assertEqual(raw_count, 5)

    def test_missing_existing_overlap_row_cannot_hide_behind_old_cache(self):
        first = self.sync()
        self.source.omit.add(("sh.600000", "2026-09-01"))
        with self.assertRaises(DailyDataError):
            self.sync()
        self.assertEqual(self.store.latest_id(), first["snapshot_id"])

    def test_listing_dates_suspension_and_current_status_not_backfilled(self):
        self.source.listed["sz.000001"] = "2026-09-01"
        self.source.removed["sz.000001"] = "2026-09-03"
        self.source.changes[("sh.600000", "2026-09-02")] = {
            "tradestatus": "0", "volume": "0", "amount": "0", "close": "", "open": "", "high": "", "low": "",
        }
        report = self.sync(date(2026, 9, 4))
        self.assertEqual(report["row_count"], 7)
        self.assertEqual(report["suspended_rows"], 1)
        self.assertEqual(self.store.calendar(report["snapshot_id"]).next_session(date(2026, 9, 4)),
                         date(2026, 9, 7))

    def test_duplicate_and_incomplete_calendar_fail_closed(self):
        self.source.duplicate = True
        with self.assertRaisesRegex(DailyDataError, "duplicate"):
            self.sync()
        self.assertIsNone(self.store.latest_id())
        self.source.duplicate = False
        self.source.calendar_gap = True
        with self.assertRaisesRegex(DailyDataError, "calendar"):
            self.sync()
        self.assertIsNone(self.store.latest_id())

    def test_latest_incomplete_day_does_not_publish_partial_stock_batch(self):
        first = self.sync()
        self.now = datetime(2026, 9, 3, 18, tzinfo=SHANGHAI)
        self.source.omit.add(("sz.000001", "2026-09-03"))
        with self.assertRaises(DailyDataError):
            sync_daily(self.source, self.store, self.config, clock=lambda: self.now)
        self.assertEqual(self.store.latest_id(), first["snapshot_id"])
        with self.assertRaisesRegex(DailyDataError, "completed"):
            self.sync(date(2026, 9, 4))

    def test_old_corrections_require_explicit_full_refresh(self):
        self.sync(date(2026, 9, 4))
        self.source.changes[("sh.600000", "2026-08-31")] = {"close": "10.6000"}
        overlap = self.sync(date(2026, 9, 4))
        self.assertEqual(overlap["revised_rows"], 0)
        full = self.sync(date(2026, 9, 4), full=True)
        self.assertEqual(full["revised_rows"], 1)

    def test_offline_cli_exports_only_visible_rows_with_exact_decimal_strings(self):
        report = self.sync()
        output = Path(self.temp.name) / "bars.csv"
        args = ["daily-export", "--store", str(self.store.path), "--snapshot", report["snapshot_id"],
                "--as-of", "2026-09-01T18:00:00+08:00", "--availability", "historical_assumption",
                "--symbols", "SH600000", "--output", str(output)]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(args), 0)
        with output.open() as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["trade_date"] for row in rows], ["2026-08-31", "2026-09-01"])
        self.assertEqual(rows[0]["amount"], "12654321.1234")
        self.assertEqual(rows[0]["upper_limit"], "")

    def test_raw_and_normalized_corruption_are_detected(self):
        report = self.sync()
        with sqlite3.connect(self.store.path) as db:
            db.execute("UPDATE bars SET payload = replace(payload, '10.5000', '10.6000')")
            db.execute("DELETE FROM raw_responses WHERE sequence = 1")
        audit = self.store.audit(report["snapshot_id"])
        self.assertFalse(audit["ok"])
        self.assertTrue(any("normalized" in error for error in audit["errors"]))
        self.assertTrue(any("raw response" in error for error in audit["errors"]))
        with self.assertRaisesRegex(DailyDataError, "integrity"):
            self.sync()

    def test_worker_hang_is_bounded_and_process_is_cleaned_up(self):
        source = BaoStockSource(timeout_seconds=0.05, retries=0)
        started = time.monotonic()
        with patch("t1lab.baostock_adapter._worker", hanging_worker):
            with source, self.assertRaisesRegex(DailyDataError, "timed out"):
                source.query("query_trade_dates", start_date="2026-08-31", end_date="2026-09-01")
        self.assertLess(time.monotonic() - started, 3)
        self.assertIsNone(source._process)
