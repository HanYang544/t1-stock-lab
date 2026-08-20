import csv
from pathlib import Path
import tempfile
import unittest

from t1lab.comparison import compare_backtests


class BacktestComparisonTest(unittest.TestCase):
    @staticmethod
    def _write(path: Path, name: str, rows: list) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def test_comparison_writes_aligned_table_and_svg(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            left, right, output = root / "left", root / "right", root / "out"
            left.mkdir()
            right.mkdir()
            performance = {
                "initial_asset": "100", "final_asset": "110", "total_return": "0.1",
                "annualized_return": "0.1", "annualized_volatility": "0.2",
                "sharpe_zero_rate": "0.5", "max_drawdown": "-0.1", "fill_count": "2",
                "gross_traded_value": "100", "commission": "1", "tax": "0",
                "slippage": "1", "benchmark_total_return": "0.05",
                "excess_total_return": "0.05",
            }
            self._write(left / "performance.csv", "performance.csv", [performance])
            self._write(right / "performance.csv", "performance.csv", [performance])
            nav = [{"position_date": "2024-01-02", "total_asset": "110"}]
            self._write(left / "daily_nav.csv", "daily_nav.csv", nav)
            self._write(right / "daily_nav.csv", "daily_nav.csv", nav)
            comparison, daily = compare_backtests(left, right, output, "A", "B")
            self.assertEqual(len(comparison), 2)
            self.assertEqual(daily[0]["cumulative_return_difference"], "0.0")
            self.assertTrue((output / "performance_comparison.csv").is_file())
            self.assertIn("<svg", (output / "cumulative_returns_comparison.svg").read_text())


if __name__ == "__main__":
    unittest.main()
