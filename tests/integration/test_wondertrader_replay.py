import csv
import importlib.util
import os
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from t1lab.wondertrader.runner import run_wondertrader_replay

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROVIDER = os.environ.get("T1LAB_QLIB_PROVIDER")
HAS_NATIVE_DEPS = (
    importlib.util.find_spec("qlib") is not None
    and importlib.util.find_spec("wtpy") is not None
)


@unittest.skipUnless(PROVIDER and HAS_NATIVE_DEPS, "requires Qlib provider and wtpy")
class WonderTraderReplayIntegrationTest(unittest.TestCase):
    def test_frozen_rank_buys_on_d1_and_exits_on_following_session(self) -> None:
        with TemporaryDirectory() as temporary:
            result, manifest = run_wondertrader_replay(
                PROJECT_ROOT / "configs/qlib_csi500.yaml",
                PROJECT_ROOT / "tests/fixtures/wondertrader_smoke_signals.csv",
                Path(temporary),
                Path(str(PROVIDER)),
            )
            with (Path(temporary) / "wondertrader_trades.csv").open(
                "r", encoding="utf-8", newline=""
            ) as handle:
                trades = list(csv.DictReader(handle))

            self.assertEqual(result.trade_count, 3)
            opens = [row for row in trades if row["action"] == "OPEN"]
            closes = [row for row in trades if row["action"] == "CLOSE"]
            self.assertEqual(len(opens), 2)
            self.assertEqual({row["time"][:8] for row in opens}, {"20190911"})
            self.assertEqual(len(closes), 1)
            self.assertEqual({row["time"][:8] for row in closes}, {"20190912"})
            self.assertEqual(manifest["strict_t1_same_day_exit_count"], 0)
            self.assertEqual(result.final_total_asset, Decimal("1001769.07"))


if __name__ == "__main__":
    unittest.main()
