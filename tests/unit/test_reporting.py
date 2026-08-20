from decimal import Decimal
import unittest

from t1lab.reporting import cumulative_returns_svg


class CumulativeReturnsChartTest(unittest.TestCase):
    def test_svg_contains_aligned_strategy_and_benchmark_curves(self) -> None:
        svg = cumulative_returns_svg(
            [
                {"position_date": "2024-01-02", "total_asset": "110"},
                {"position_date": "2024-01-03", "total_asset": "90"},
            ],
            [
                {"position_date": "2024-01-02", "benchmark_nav": "105"},
                {"position_date": "2024-01-03", "benchmark_nav": "120"},
            ],
            Decimal("100"),
            "测试策略",
            "测试基准",
        )
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("累计收益曲线", svg)
        self.assertIn('class="strategy"', svg)
        self.assertIn('class="benchmark"', svg)
        self.assertIn("测试策略 -10.0%", svg)
        self.assertIn("测试基准 +20.0%", svg)

    def test_misaligned_dates_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "dates differ"):
            cumulative_returns_svg(
                [{"position_date": "2024-01-02", "total_asset": "100"}],
                [{"position_date": "2024-01-03", "benchmark_nav": "100"}],
                Decimal("100"),
            )
