from decimal import Decimal
import os
from pathlib import Path
import tempfile
import unittest

from t1lab.real_backtest import run_qlib_backtest
from t1lab.strategies import (
    CrossSectionalMomentumStrategy,
    build_builtin_registry,
)


class _InjectedMomentumStrategy(CrossSectionalMomentumStrategy):
    strategy_id = "injected_momentum"
    display_name = "注入式动量测试"


class QlibBacktestEndToEndTest(unittest.TestCase):
    def test_real_csi500_backtest_is_reproducible(self) -> None:
        value = os.environ.get("T1LAB_QLIB_PROVIDER")
        if not value:
            self.skipTest("T1LAB_QLIB_PROVIDER is not configured")
        project_root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as temporary:
            result, manifest = run_qlib_backtest(
                project_root / "configs/qlib_csi500.yaml",
                Path(temporary),
                Path(value),
            )
            self.assertEqual(manifest["run_type"], "qlib-csi500-daily")
            self.assertEqual(
                manifest["strategy_id"], "cross_sectional_momentum"
            )
            self.assertEqual(
                manifest["strategy_parameters"],
                {"lookback_sessions": 5, "skip_recent_sessions": 0},
            )
            self.assertEqual(manifest["holding_sessions"], 1)
            self.assertEqual(manifest["rebalance_every_sessions"], 1)
            self.assertEqual(manifest["signal_count"], 9996)
            self.assertEqual(manifest["order_count"], 389)
            self.assertEqual(manifest["fill_count"], 388)
            self.assertEqual(len(result.tables["daily_nav.csv"]), 20)
            self.assertEqual(
                result.account.total_asset,
                Decimal("877701.1319308934532731935991"),
            )
            self.assertTrue(
                {
                    "PRICE_LIMIT_STATUS_UNAVAILABLE",
                    "AVAILABLE_AT_POLICY_ASSUMPTION",
                    "MEMBERSHIP_ANNOUNCEMENT_TIME_UNAVAILABLE",
                    "SIGNAL_INPUT_EXCLUDED",
                }.issubset(
                    {row["issue_type"] for row in result.tables["data_quality.csv"]}
                )
            )
            expected = {
                "run_manifest.json", "signals.csv", "orders.csv", "fills.csv",
                "position_lots.csv", "daily_positions.csv", "daily_nav.csv",
                "rejections.csv", "pit_records.csv", "universe_membership.csv",
                "execution_snapshots.csv", "data_quality.csv", "performance.csv",
                "benchmark.csv",
                "cumulative_returns.svg",
            }
            self.assertTrue(expected.issubset({path.name for path in Path(temporary).iterdir()}))
            chart = (Path(temporary) / "cumulative_returns.svg").read_text(
                encoding="utf-8"
            )
            self.assertIn("累计收益曲线", chart)
            self.assertIn('class="strategy"', chart)
            self.assertIn('class="benchmark"', chart)

    def test_registered_strategy_can_be_injected_without_engine_changes(self) -> None:
        value = os.environ.get("T1LAB_QLIB_PROVIDER")
        if not value:
            self.skipTest("T1LAB_QLIB_PROVIDER is not configured")
        registry = build_builtin_registry()
        registry.register(_InjectedMomentumStrategy)
        project_root = Path(__file__).resolve().parents[2]

        with tempfile.TemporaryDirectory() as temporary:
            result, manifest = run_qlib_backtest(
                project_root / "configs/qlib_csi500.yaml",
                Path(temporary),
                Path(value),
                strategy_override="injected_momentum",
                strategy_registry=registry,
            )

        self.assertEqual(manifest["strategy_id"], "injected_momentum")
        self.assertEqual(manifest["run_type"], "qlib-csi500-strategy")
        self.assertEqual(manifest["fill_count"], 388)
        self.assertEqual(
            result.account.total_asset,
            Decimal("877701.1319308934532731935991"),
        )
