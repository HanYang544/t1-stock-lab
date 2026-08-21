import csv
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HAS_WTPY = importlib.util.find_spec("wtpy") is not None


@unittest.skipUnless(HAS_WTPY, "requires wtpy")
class WonderTraderCtaIntegrationTest(unittest.TestCase):
    def test_native_cta_exercises_long_short_t0_margin_and_roll(self) -> None:
        with TemporaryDirectory() as temporary:
            env = dict(os.environ)
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = str(PROJECT_ROOT / "src") + (
                os.pathsep + existing if existing else ""
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "t1lab",
                    "cta-demo",
                    "--config",
                    str(PROJECT_ROOT / "configs/cta_if_demo.yaml"),
                    "--output",
                    temporary,
                ],
                cwd=PROJECT_ROOT,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            output = Path(temporary)
            with (output / "cta_trades.csv").open(
                "r", encoding="utf-8", newline=""
            ) as handle:
                trades = list(csv.DictReader(handle))
            with (output / "cta_performance.csv").open(
                "r", encoding="utf-8", newline=""
            ) as handle:
                performance = next(iter(csv.DictReader(handle)))
            manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
            with (output / "cta_rolls.csv").open(
                "r", encoding="utf-8", newline=""
            ) as handle:
                rolls = list(csv.DictReader(handle))

            self.assertEqual(len(trades), 12)
            self.assertEqual(
                {row["direction"] for row in trades if row["action"] == "OPEN"},
                {"LONG", "SHORT"},
            )
            self.assertEqual(performance["same_day_close_count"], "2")
            self.assertLessEqual(
                Decimal(performance["maximum_margin_utilization"]), Decimal("0.50")
            )
            self.assertEqual(rolls[-1]["from_contract"], "CFFEX.IF.2401")
            self.assertEqual(rolls[-1]["to_contract"], "CFFEX.IF.2402")
            self.assertEqual(
                manifest["data_source"],
                "deterministic synthetic m5 bars; not real market data",
            )
            self.assertEqual(manifest["wondertrader_version"], "0.9.9.3")
            self.assertEqual(manifest["final_total_asset"], "1094606.10")


if __name__ == "__main__":
    unittest.main()
