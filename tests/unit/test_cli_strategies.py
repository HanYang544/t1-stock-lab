from contextlib import redirect_stdout
from io import StringIO
import unittest

from t1lab.__main__ import build_parser, main


class StrategyCliTest(unittest.TestCase):
    def test_qlib_backtest_accepts_optional_strategy_override(self) -> None:
        args = build_parser().parse_args(
            [
                "qlib-backtest",
                "--config", "configs/classic_momentum.yaml",
                "--output", "outputs/test",
                "--strategy", "momentum",
            ]
        )

        self.assertEqual(args.strategy, "momentum")

    def test_strategies_command_lists_builtin_choice(self) -> None:
        output = StringIO()
        with redirect_stdout(output):
            exit_code = main(["strategies"])

        self.assertEqual(exit_code, 0)
        self.assertIn("cross_sectional_momentum", output.getvalue())
        self.assertIn("classic_momentum", output.getvalue())
