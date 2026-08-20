import csv
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from t1lab.demo import run_demo


class DemoEndToEndTest(unittest.TestCase):
    def test_demo_outputs_and_expected_event_path(self) -> None:
        project_root = Path(__file__).resolve().parents[2]
        expected_files = {
            "run_manifest.json", "signals.csv", "orders.csv", "fills.csv",
            "position_lots.csv", "daily_positions.csv", "daily_nav.csv",
            "rejections.csv",
        }
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            result, _ = run_demo(project_root / "configs/demo.yaml", output)
            self.assertTrue(expected_files.issubset({path.name for path in output.iterdir()}))

            with (output / "signals.csv").open(newline="", encoding="utf-8") as handle:
                signals = list(csv.DictReader(handle))
            self.assertEqual(
                [(row["sid"], row["rank"]) for row in signals],
                [("AAA", "1"), ("DDD", "2"), ("BBB", "3"), ("CCC", "4")],
            )

            with (output / "orders.csv").open(newline="", encoding="utf-8") as handle:
                orders = list(csv.DictReader(handle))
            with (output / "fills.csv").open(newline="", encoding="utf-8") as handle:
                fills = list(csv.DictReader(handle))
            with (output / "rejections.csv").open(newline="", encoding="utf-8") as handle:
                rejections = list(csv.DictReader(handle))
            self.assertEqual(len(orders), 7)
            self.assertEqual(len(fills), 5)
            reasons = {row["reason"] for row in rejections}
            self.assertTrue(
                {"BUY_LIMIT_REACHED", "SUSPENDED", "T1_LOCKED", "SELL_LIMIT_REACHED"}
                .issubset(reasons)
            )
            delayed = next(
                row for row in orders
                if row["sid"] == "BBB" and row["side"] == "SELL"
                and row["target_reason"] == "scheduled_t1_exit"
            )
            self.assertEqual(delayed["scheduled_exit_date"], "2024-01-08")
            self.assertEqual(delayed["actual_exit_date"], "2024-01-09")

            with (output / "daily_nav.csv").open(newline="", encoding="utf-8") as handle:
                nav = list(csv.DictReader(handle))
            for row in nav:
                expected = (
                    Decimal(row["cash"]) + Decimal(row["frozen_cash"])
                    + Decimal(row["receivables"]) + Decimal(row["market_value"])
                )
                self.assertEqual(Decimal(row["total_asset"]), expected)
            self.assertEqual(result.account.total_quantity("BBB"), 0)
            self.assertEqual(result.account.total_quantity("CCC"), 0)
            self.assertEqual(result.account.total_asset, Decimal("112841.0600"))

            with (output / "run_manifest.json").open(encoding="utf-8") as handle:
                manifest = json.load(handle)
            for key in (
                "run_id", "created_at", "project_version", "git_commit", "git_dirty",
                "config_path", "config_hash", "data_version", "feature_set_version",
                "model_version", "portfolio_version", "execution_version", "initial_cash",
                "start_date", "end_date",
            ):
                self.assertIn(key, manifest)
