"""Deterministic synthetic end-to-end scenario; no external data is used."""

from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple
from zoneinfo import ZoneInfo

from .artifacts import load_config, make_manifest, write_artifacts
from .backtest import BacktestResult, EventDrivenBacktester
from .calendar import InMemoryTradingCalendar
from .domain import (
    AccountState,
    Exchange,
    ExecutionSnapshot,
    Security,
    Signal,
)
from .execution import ConfigurableFeeModel, ExecutionSimulator
from .portfolio import TopKEqualWeightBuilder


def _sessions() -> List[date]:
    return [
        date(2024, 1, 4),
        date(2024, 1, 5),
        date(2024, 1, 8),
        date(2024, 1, 9),
        date(2024, 1, 10),
        date(2024, 1, 11),
    ]


def _securities() -> Dict[str, Security]:
    return {
        sid: Security(
            sid=sid,
            ticker="{}001".format(index),
            exchange=Exchange.SSE if index % 2 else Exchange.SZSE,
            board="MAIN",
            list_date=date(2020, 1, 1),
            lot_size=100,
        )
        for index, sid in enumerate(("AAA", "BBB", "CCC", "DDD"), start=1)
    }


def _signals(timezone_name: str) -> List[Signal]:
    timezone = ZoneInfo(timezone_name)
    signal_date = date(2024, 1, 4)
    decision_time = datetime.combine(signal_date, time(15, 30), tzinfo=timezone)
    ranked_sids = ("AAA", "DDD", "BBB", "CCC")
    return [
        Signal(
            signal_date=signal_date,
            decision_time=decision_time,
            sid=sid,
            raw_score=Decimal(str(5 - rank)),
            normalized_score=Decimal(str(1)) / Decimal(rank),
            rank=rank,
            model_name="causal_rule_score",
            model_version="rule-demo-v1",
            feature_set_version="causal-demo-v1",
        )
        for rank, sid in enumerate(ranked_sids, start=1)
    ]


def _snapshots() -> Dict[date, Dict[str, ExecutionSnapshot]]:
    close_by_date: Dict[date, Dict[str, Decimal]] = {
        date(2024, 1, 4): {
            "AAA": Decimal("10"), "BBB": Decimal("20"),
            "CCC": Decimal("10"), "DDD": Decimal("5"),
        },
        date(2024, 1, 5): {
            "AAA": Decimal("10"), "BBB": Decimal("20"),
            "CCC": Decimal("10"), "DDD": Decimal("5"),
        },
        date(2024, 1, 8): {
            "AAA": Decimal("10.5"), "BBB": Decimal("21"),
            "CCC": Decimal("11"), "DDD": Decimal("5"),
        },
        date(2024, 1, 9): {
            "AAA": Decimal("10.6"), "BBB": Decimal("22"),
            "CCC": Decimal("12"), "DDD": Decimal("5.1"),
        },
        date(2024, 1, 10): {
            "AAA": Decimal("10.4"), "BBB": Decimal("22.2"),
            "CCC": Decimal("12.1"), "DDD": Decimal("5.2"),
        },
        date(2024, 1, 11): {
            "AAA": Decimal("10.7"), "BBB": Decimal("22.3"),
            "CCC": Decimal("12.2"), "DDD": Decimal("5.2"),
        },
    }
    result: Dict[date, Dict[str, ExecutionSnapshot]] = {}
    for trade_date, prices in close_by_date.items():
        result[trade_date] = {}
        for sid, price in prices.items():
            can_buy = True
            can_sell = True
            suspended = False
            reason = ""
            maximum = 100_000
            if trade_date == date(2024, 1, 5) and sid == "AAA":
                can_buy = False
                reason = "BUY_LIMIT_REACHED"
            if trade_date == date(2024, 1, 5) and sid == "DDD":
                can_buy = False
                can_sell = False
                suspended = True
                reason = "SUSPENDED"
            if trade_date == date(2024, 1, 8) and sid == "BBB":
                can_sell = False
                reason = "SELL_LIMIT_REACHED"
            if trade_date == date(2024, 1, 8) and sid == "CCC":
                maximum = 300
            result[trade_date][sid] = ExecutionSnapshot(
                sid=sid,
                trade_date=trade_date,
                reference_price=price,
                close_price=price,
                can_buy=can_buy,
                can_sell=can_sell,
                maximum_fill_quantity=maximum,
                reject_reason=reason,
                is_suspended=suspended,
            )
    return result


def build_demo(config: Mapping[str, Any]) -> BacktestResult:
    sessions = _sessions()
    securities = _securities()
    calendar = InMemoryTradingCalendar(sessions)
    account = AccountState(cash=Decimal(config["initial_cash"]))
    fee_model = ConfigurableFeeModel(
        Decimal(config["commission_rate"]),
        Decimal(config["minimum_commission"]),
        Decimal(config["sell_tax_rate"]),
    )
    execution = ExecutionSimulator(
        fee_model, Decimal(config["slippage_bps"]), calendar
    )
    portfolio = TopKEqualWeightBuilder(
        securities,
        int(config["top_k"]),
        Decimal(config["cash_reserve_ratio"]),
        Decimal(config["single_stock_weight_cap"]),
    )
    backtester = EventDrivenBacktester(
        calendar,
        securities,
        portfolio,
        execution,
        account,
        timezone_name=str(config["timezone"]),
        probe_same_day_sell=True,
    )
    signals_by_order_date = {date(2024, 1, 5): _signals(str(config["timezone"]))}
    return backtester.run(sessions, signals_by_order_date, _snapshots())


def run_demo(config_path: Path, output_dir: Path) -> Tuple[BacktestResult, Dict[str, Any]]:
    config = load_config(config_path)
    result = build_demo(config)
    project_root = Path(__file__).resolve().parents[2]
    manifest = make_manifest(
        project_root,
        config_path.resolve(),
        config,
        _sessions()[0].isoformat(),
        _sessions()[-1].isoformat(),
    )
    write_artifacts(output_dir, manifest, result.tables, result.schemas)
    return result, manifest
