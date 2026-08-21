import csv
import json
import unittest
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from t1lab.__main__ import build_parser
from t1lab.domain import Exchange, Security
from t1lab.qlib_adapter import ResearchPriceRecord
from t1lab.wondertrader.contracts import (
    FrozenSignalBook,
    WonderTraderContractError,
    sid_to_wt_code,
    wt_code_to_sid,
)
from t1lab.wondertrader.strategy import FrozenRankSelStrategy
from t1lab.wondertrader.workspace import prepare_workspace


class _FakeSelContext:
    def __init__(self, positions: Mapping[str, float]) -> None:
        self.positions = dict(positions)
        self.calls: list[tuple[str, float, str]] = []

    def stra_get_date(self) -> int:
        return 20240108

    def stra_get_fund_data(self, flag: int) -> float:
        if flag != 0:
            raise AssertionError("bridge may only request dynamic equity")
        return 0.0

    def stra_get_time(self) -> int:
        return 930

    def stra_get_all_position(self) -> Mapping[str, float]:
        return self.positions

    def stra_get_bars(self, stdCode: str, period: str, count: int) -> object:
        self.assert_bar_request = (stdCode, period, count)
        return object()

    def stra_prepare_bars(self, stdCode: str, period: str, count: int) -> None:
        self.prepared = (stdCode, period, count)

    def stra_set_position(self, stdCode: str, qty: float, usertag: str = "") -> None:
        self.calls.append((stdCode, qty, usertag))


def _write_signals(path: Path, order_date: str = "2024-01-08") -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "signal_date", "decision_time", "order_date", "sid", "raw_score",
                "normalized_score", "rank",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "signal_date": "2024-01-05",
                "decision_time": "2024-01-05T15:30:00+08:00",
                "order_date": order_date,
                "sid": "SH600000",
                "raw_score": "1",
                "normalized_score": "1",
                "rank": "1",
            }
        )


class WonderTraderBridgeTest(unittest.TestCase):
    def test_code_mapping_is_explicit(self) -> None:
        self.assertEqual(sid_to_wt_code("SH600000"), "SSE.STK.600000")
        self.assertEqual(sid_to_wt_code("SZ000001"), "SZSE.STK.000001")
        self.assertEqual(wt_code_to_sid("SSE.STK.600000"), "SH600000")
        with self.assertRaisesRegex(WonderTraderContractError, "BSE"):
            sid_to_wt_code("BJ430001")

    def test_frozen_signal_requires_next_trading_session(self) -> None:
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "signals.csv"
            _write_signals(path)
            book = FrozenSignalBook.from_csv(path)
            book.validate_calendar([date(2024, 1, 5), date(2024, 1, 8)])
            with self.assertRaisesRegex(WonderTraderContractError, "next session"):
                book.validate_calendar([date(2024, 1, 5), date(2024, 1, 9)])

    def test_sel_bridge_uses_frozen_rank_and_lot_rounding(self) -> None:
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "signals.csv"
            _write_signals(path)
            strategy = FrozenRankSelStrategy(
                "test_wt",
                FrozenSignalBook.from_csv(path),
                {("SH600000", date(2024, 1, 5)): Decimal("10.01")},
                {"SH600000": 100},
                Decimal(100000),
                1,
                Decimal(0),
                Decimal(1),
            )
            context = _FakeSelContext({"SZSE.STK.000001": 100})

            strategy.on_init(context)
            strategy.on_calculate(context)

            self.assertEqual(context.prepared, ("SSE.STK.600000", "m5", 1))
            self.assertEqual(context.calls[0], ("SZSE.STK.000001", 0, "t1lab_exit"))
            self.assertEqual(context.calls[1], ("SSE.STK.600000", 9900, "t1lab_rank_1"))
            self.assertEqual(context.assert_bar_request, ("SSE.STK.600000", "m5", 1))
            self.assertEqual(strategy.target_events[1]["scheduled_order_date"], "2024-01-08")

    def test_workspace_enables_stock_t1_and_maps_proportional_fees(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            security = Security(
                "SH600000", "600000", Exchange.SSE, "MAIN", date(2000, 1, 1), lot_size=100
            )
            record = ResearchPriceRecord(
                sid="SH600000",
                feature_date=date(2024, 1, 5),
                adjusted_open=Decimal(10),
                adjusted_high=Decimal(11),
                adjusted_low=Decimal(9),
                adjusted_close=Decimal("10.5"),
                factor=Decimal(1),
                volume_lots=Decimal(1000),
                amount=Decimal(1050000),
                available_at=datetime(2024, 1, 5, 15, 30, tzinfo=ZoneInfo("Asia/Shanghai")),
                source="test",
                version="v1",
            )
            workspace = prepare_workspace(
                root,
                {"SH600000": security},
                [date(2024, 1, 5)],
                {("SH600000", date(2024, 1, 5)): record},
                Decimal("0.0003"),
                Decimal("0.0005"),
            )

            commodities = json.loads(workspace.commodity_path.read_text(encoding="utf-8"))
            fees = json.loads(workspace.fee_path.read_text(encoding="utf-8"))
            self.assertEqual(commodities["SSE"]["STK"]["trademode"], 2)
            self.assertAlmostEqual(fees["SSE.STK"]["open"], 0.0003)
            self.assertAlmostEqual(fees["SSE.STK"]["close"], 0.0008)
            self.assertTrue((workspace.storage_path / "csv" / "SSE.STK.600000_d.csv").is_file())
            self.assertTrue((workspace.storage_path / "csv" / "SSE.STK.600000_m5.csv").is_file())
            self.assertTrue((workspace.storage_path / "csv" / "SSE.600000_d.csv").is_file())

    def test_cli_accepts_frozen_signal_replay(self) -> None:
        args = build_parser().parse_args(
            [
                "wondertrader-replay", "--config", "config.json", "--signals",
                "signals.csv", "--output", "out",
            ]
        )
        self.assertEqual(args.command, "wondertrader-replay")


if __name__ == "__main__":
    unittest.main()
