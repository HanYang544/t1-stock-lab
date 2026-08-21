import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from t1lab.__main__ import build_parser
from t1lab.artifacts import load_config
from t1lab.wondertrader.cta_strategy import DualMovingAverageCtaStrategy
from t1lab.wondertrader.cta_workspace import prepare_cta_workspace

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class _Bars:
    def __init__(self, closes: list[float]) -> None:
        self.closes = closes


class _CtaContext:
    def __init__(self, closes: list[float], raw_code: str = "CFFEX.IF.2401") -> None:
        self.closes = closes
        self.raw_code = raw_code
        self.position = 0
        self.targets: list[int] = []

    def stra_get_date(self) -> int:
        return 20240108

    def stra_get_time(self) -> int:
        return 955

    def stra_get_bars(
        self, stdCode: str, period: str, count: int, isMain: bool = False
    ) -> Any:
        return _Bars(self.closes[-count:])

    def stra_prepare_bars(
        self, stdCode: str, period: str, count: int, isMain: bool = False
    ) -> None:
        self.prepared = (stdCode, period, count, isMain)

    def stra_get_position(self, stdCode: str, bonlyvalid: bool = False) -> float:
        return float(self.position)

    def stra_set_position(
        self, stdCode: str, qty: float, usertag: str = "", limitprice: float = 0.0,
        stopprice: float = 0.0,
    ) -> None:
        self.targets.append(int(qty))
        self.position = int(qty)

    def stra_get_fund_data(self, flag: int) -> float:
        return 0.0

    def stra_get_rawcode(self, stdCode: str) -> str:
        return self.raw_code


class WonderTraderCtaTest(unittest.TestCase):
    def test_workspace_has_hot_roll_and_contract_margin(self) -> None:
        config = load_config(PROJECT_ROOT / "configs/cta_if_demo.yaml")
        with TemporaryDirectory() as temporary:
            workspace = prepare_cta_workspace(Path(temporary), config)
            common = workspace.root / "common"
            contracts = json.loads((common / "contracts.json").read_text(encoding="utf-8"))
            hots = json.loads((common / "hots.json").read_text(encoding="utf-8"))
            front = contracts["CFFEX"]["IF2401"]

            self.assertEqual(front["longmarginratio"], 0.12)
            self.assertEqual(front["shortmarginratio"], 0.12)
            self.assertEqual(hots["CFFEX"]["IF"][1]["from"], "IF2401")
            self.assertEqual(hots["CFFEX"]["IF"][1]["to"], "IF2402")
            self.assertEqual(len(workspace.bars), 96)
            self.assertTrue(
                (workspace.storage_path / "csv" / "CFFEX.IF.HOT_m5.csv").is_file()
            )

    def test_strategy_can_target_long_short_and_caps_margin(self) -> None:
        strategy = DualMovingAverageCtaStrategy(
            "test_cta",
            "CFFEX.IF.HOT",
            fast_window=2,
            slow_window=5,
            target_contracts=10,
            initial_cash=Decimal(1000000),
            multiplier=300,
            long_margin_ratio=Decimal("0.12"),
            short_margin_ratio=Decimal("0.12"),
            maximum_margin_utilization=Decimal("0.50"),
            flatten_date=date(2024, 1, 9),
            flatten_time=1025,
        )
        rising = _CtaContext([3500, 3502, 3504, 3506, 3508])
        strategy.on_init(rising)
        strategy.on_calculate(rising)

        self.assertEqual(rising.prepared, ("CFFEX.IF.HOT", "m5", 6, True))
        self.assertEqual(rising.targets, [3])
        self.assertLessEqual(
            Decimal(strategy.margin_events[-1]["margin_utilization"]), Decimal("0.50")
        )

        falling_strategy = DualMovingAverageCtaStrategy(
            "test_cta_short",
            "CFFEX.IF.HOT",
            2,
            5,
            10,
            Decimal(1000000),
            300,
            Decimal("0.12"),
            Decimal("0.12"),
            Decimal("0.50"),
            date(2024, 1, 9),
            1025,
        )
        falling = _CtaContext([3508, 3506, 3504, 3502, 3500])
        falling_strategy.on_calculate(falling)
        self.assertEqual(falling.targets, [-3])

    def test_cli_exposes_cta_demo(self) -> None:
        args = build_parser().parse_args(
            ["cta-demo", "--config", "cta.json", "--output", "out"]
        )
        self.assertEqual(args.command, "cta-demo")


if __name__ == "__main__":
    unittest.main()
