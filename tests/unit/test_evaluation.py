from decimal import Decimal
import unittest

from t1lab.evaluation import performance_summary


class EvaluationTest(unittest.TestCase):
    def test_performance_summary_has_exact_return_drawdown_and_costs(self) -> None:
        summary = performance_summary(
            Decimal("100"),
            [
                {"total_asset": "110"},
                {"total_asset": "99"},
                {"total_asset": "120"},
            ],
            [
                {
                    "price": "10", "quantity": 10, "commission": "1",
                    "tax": "0.5", "slippage": "0.2",
                }
            ],
        )
        self.assertEqual(summary["final_asset"], "120")
        self.assertEqual(summary["total_return"], "0.2")
        self.assertEqual(summary["max_drawdown"], "-0.1")
        self.assertEqual(summary["gross_traded_value"], "100")
        self.assertEqual(summary["commission"], "1")
        self.assertEqual(summary["tax"], "0.5")

    def test_benchmark_and_excess_returns_are_reported(self) -> None:
        summary = performance_summary(
            Decimal("100"),
            [{"total_asset": "110"}],
            [],
            [{"benchmark_nav": "105"}],
        )
        self.assertEqual(summary["benchmark_total_return"], "0.05")
        self.assertEqual(summary["excess_total_return"], "0.05")
        self.assertEqual(
            Decimal(summary["relative_total_return"]).quantize(Decimal("0.000001")),
            Decimal("0.047619"),
        )
