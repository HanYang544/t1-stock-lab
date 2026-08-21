"""Run a deterministic futures CTA demo with WonderTrader's native CTA engine."""

import csv
import json
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from ..artifacts import load_config, make_manifest, write_csv
from .cta_strategy import DualMovingAverageCtaStrategy
from .cta_workspace import BAR_SCHEMA, CtaWorkspace, prepare_cta_workspace
from .runner import WonderTraderDependencyError

CTA_SIGNAL_SCHEMA = [
    "decision_date", "decision_time", "continuous_code", "raw_contract", "close",
    "fast_average", "slow_average", "signal", "current_position", "target_position",
    "action", "forced_flatten",
]
CTA_MARGIN_SCHEMA = [
    "decision_date", "decision_time", "raw_contract", "equity", "target_position",
    "margin_ratio", "margin_per_contract", "required_margin", "margin_utilization",
    "capacity_contracts",
]
CTA_ROLL_SCHEMA = [
    "roll_date", "calculation_time", "continuous_code", "from_contract", "to_contract",
]
CTA_TRADE_SCHEMA = ["code", "time", "direction", "action", "price", "quantity", "tag", "fee"]
CTA_NAV_SCHEMA = [
    "position_date", "dynamic_pnl", "total_asset", "fee", "close_profit",
    "position_profit",
]
CTA_PERFORMANCE_SCHEMA = [
    "initial_asset", "final_asset", "total_return", "max_drawdown", "trade_count",
    "long_open_count", "short_open_count", "same_day_close_count", "roll_count",
    "total_fee", "maximum_required_margin", "maximum_margin_utilization",
]


class CtaReplayError(RuntimeError):
    """Raised when the native CTA demo misses an audited capability."""


@dataclass(frozen=True)
class CtaRunResult:
    output_dir: Path
    native_output_dir: Path
    final_total_asset: Decimal
    trade_count: int
    same_day_close_count: int
    roll_count: int


def _int_time(value: date, hhmm: int) -> int:
    return int("{}{:04d}".format(value.strftime("%Y%m%d"), hhmm))


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _first(row: Mapping[str, str], names: tuple[str, ...], default: str = "") -> str:
    for name in names:
        if name in row:
            return row[name]
    return default


def _run_native(
    workspace: CtaWorkspace,
    strategy: DualMovingAverageCtaStrategy,
    native_output_dir: Path,
    slippage_ticks: int,
) -> str:
    try:
        from wtpy import EngineType, WtBtEngine  # type: ignore[import-untyped]
    except ImportError as error:
        raise WonderTraderDependencyError(
            "wtpy is required; install the 'wondertrader' optional dependency group"
        ) from error
    native_output_dir.mkdir(parents=True, exist_ok=True)
    logs = native_output_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_config = {
        "root": {
            "async": False,
            "level": "info",
            "sinks": [
                {
                    "type": "basic_file_sink",
                    "filename": str((logs / "runner.log").resolve()),
                    "pattern": "[%Y.%m.%d %H:%M:%S - %-5l] %v",
                    "truncate": True,
                }
            ],
        },
        "dyn_pattern": {
            "strategy": {
                "async": False,
                "level": "info",
                "sinks": [
                    {
                        "type": "basic_file_sink",
                        "filename": str((logs / "strategy_%s.log").resolve()),
                        "pattern": "[%Y.%m.%d %H:%M:%S - %-5l] %v",
                        "truncate": True,
                    }
                ],
            }
        },
    }
    engine = WtBtEngine(
        EngineType.ET_CTA,
        logCfg=json.dumps(log_config),
        isFile=False,
        bDumpCfg=False,
        outDir=str(native_output_dir.resolve()),
    )
    try:
        engine.init(str(workspace.root.resolve()), str(workspace.config_path.resolve()))
        engine.configBacktest(
            _int_time(workspace.sessions[0], 930),
            _int_time(workspace.sessions[-1], 1500),
        )
        engine.configBTStorage(mode="csv", path=str(workspace.storage_path.resolve()) + "/")
        engine.set_cta_strategy(
            strategy,
            slippage=slippage_ticks,
            isRatioSlp=False,
            incremental=False,
        )
        engine.run_backtest()
    finally:
        engine.release_backtest()
    try:
        return version("wtpy")
    except PackageNotFoundError:
        return "unknown"


def _normalize(
    output_dir: Path,
    native_strategy_dir: Path,
    initial_cash: Decimal,
    margin_events: list[dict[str, Any]],
    roll_count: int,
) -> tuple[Decimal, int, int, dict[str, Any]]:
    funds = _read_csv(native_strategy_dir / "funds.csv")
    trades = _read_csv(native_strategy_dir / "trades.csv")
    nav_rows: list[dict[str, Any]] = []
    assets: list[Decimal] = []
    total_fee = Decimal(0)
    for row in funds:
        pnl = Decimal(_first(row, ("dynbalance",), "0") or "0")
        fee = Decimal(_first(row, ("fee",), "0") or "0")
        asset = initial_cash + pnl
        assets.append(asset)
        total_fee = max(total_fee, fee)
        raw_date = _first(row, ("date",))
        nav_rows.append(
            {
                "position_date": f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}",
                "dynamic_pnl": str(pnl),
                "total_asset": str(asset),
                "fee": str(fee),
                "close_profit": _first(row, ("closeprofit",), "0"),
                "position_profit": _first(row, ("positionprofit",), "0"),
            }
        )
    trade_rows: list[dict[str, Any]] = []
    opened: dict[tuple[str, str, str], bool] = {}
    same_day_close_count = 0
    long_open_count = 0
    short_open_count = 0
    for row in trades:
        item = {
            "code": _first(row, ("code",)),
            "time": _first(row, ("time",)),
            "direction": _first(row, ("direct", "direction")),
            "action": _first(row, ("action",)),
            "price": _first(row, ("price",)),
            "quantity": _first(row, ("qty", "quantity")),
            "tag": _first(row, ("tag",)),
            "fee": _first(row, ("fee",)),
        }
        trade_rows.append(item)
        action = str(item["action"]).upper()
        direction = str(item["direction"]).upper()
        trade_date = "".join(ch for ch in str(item["time"]) if ch.isdigit())[:8]
        key = (str(item["code"]), direction, trade_date)
        if action == "OPEN":
            opened[key] = True
            if direction == "LONG":
                long_open_count += 1
            elif direction == "SHORT":
                short_open_count += 1
        elif action == "CLOSE" and opened.get(key):
            same_day_close_count += 1

    write_csv(output_dir / "cta_nav.csv", nav_rows, CTA_NAV_SCHEMA)
    write_csv(output_dir / "cta_trades.csv", trade_rows, CTA_TRADE_SCHEMA)
    final_asset = assets[-1] if assets else initial_cash
    peak = assets[0] if assets else initial_cash
    max_drawdown = Decimal(0)
    for asset in assets:
        peak = max(peak, asset)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - asset) / peak)
    max_required_margin = max(
        (Decimal(str(row["required_margin"])) for row in margin_events),
        default=Decimal(0),
    )
    max_margin_utilization = max(
        (Decimal(str(row["margin_utilization"])) for row in margin_events),
        default=Decimal(0),
    )
    performance = {
        "initial_asset": str(initial_cash),
        "final_asset": str(final_asset),
        "total_return": str(final_asset / initial_cash - Decimal(1)),
        "max_drawdown": str(max_drawdown),
        "trade_count": len(trade_rows),
        "long_open_count": long_open_count,
        "short_open_count": short_open_count,
        "same_day_close_count": same_day_close_count,
        "roll_count": roll_count,
        "total_fee": str(total_fee),
        "maximum_required_margin": str(max_required_margin),
        "maximum_margin_utilization": str(max_margin_utilization),
    }
    write_csv(output_dir / "cta_performance.csv", [performance], CTA_PERFORMANCE_SCHEMA)
    for name in ("funds.csv", "positions.csv", "signals.csv", "trades.csv", "closes.csv"):
        source = native_strategy_dir / name
        if source.is_file():
            shutil.copyfile(source, output_dir / f"cta_native_{name}")
    return final_asset, len(trade_rows), same_day_close_count, performance


def run_cta_demo(
    config_path: Path, output_dir: Path
) -> tuple[CtaRunResult, dict[str, Any]]:
    config = load_config(config_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    workspace = prepare_cta_workspace(output_dir / "cta_workspace", config)
    strategy_name = "t1lab_cta_dual_ma"
    strategy = DualMovingAverageCtaStrategy(
        name=strategy_name,
        code=str(config["instrument"]),
        fast_window=int(config["fast_window"]),
        slow_window=int(config["slow_window"]),
        target_contracts=int(config["target_contracts"]),
        initial_cash=Decimal(str(config["initial_cash"])),
        multiplier=int(config["contract_multiplier"]),
        long_margin_ratio=Decimal(str(config["long_margin_ratio"])),
        short_margin_ratio=Decimal(str(config["short_margin_ratio"])),
        maximum_margin_utilization=Decimal(str(config["maximum_margin_utilization"])),
        flatten_date=workspace.sessions[-1],
        flatten_time=int(config["flatten_time"]),
    )
    native_output_dir = output_dir / "cta_native"
    wtpy_version = _run_native(
        workspace, strategy, native_output_dir, int(config["slippage_ticks"])
    )
    native_strategy_dir = native_output_dir / strategy_name
    roll_count = max(0, len(strategy.roll_events) - 1)
    final_asset, trade_count, same_day_close_count, performance = _normalize(
        output_dir,
        native_strategy_dir,
        Decimal(str(config["initial_cash"])),
        strategy.margin_events,
        roll_count,
    )
    write_csv(output_dir / "cta_signals.csv", strategy.signal_events, CTA_SIGNAL_SCHEMA)
    write_csv(output_dir / "cta_margin.csv", strategy.margin_events, CTA_MARGIN_SCHEMA)
    write_csv(output_dir / "cta_rolls.csv", strategy.roll_events, CTA_ROLL_SCHEMA)
    bar_rows = [
        {
            **row,
            "date": row["date"].isoformat(),
            "open": str(row["open"]),
            "high": str(row["high"]),
            "low": str(row["low"]),
            "close": str(row["close"]),
        }
        for row in workspace.bars
    ]
    write_csv(output_dir / "cta_synthetic_bars.csv", bar_rows, BAR_SCHEMA)

    if int(performance["long_open_count"]) == 0 or int(performance["short_open_count"]) == 0:
        raise CtaReplayError("CTA demo did not exercise both long and short entries")
    if same_day_close_count == 0:
        raise CtaReplayError("CTA demo did not exercise a T+0 same-session close")
    if roll_count == 0:
        raise CtaReplayError("CTA demo did not observe the configured HOT contract roll")
    if Decimal(str(performance["maximum_margin_utilization"])) > Decimal(
        str(config["maximum_margin_utilization"])
    ):
        raise CtaReplayError("CTA target exceeded configured margin utilization")

    project_root = Path(__file__).resolve().parents[3]
    manifest = make_manifest(
        project_root,
        config_path,
        config,
        workspace.sessions[0].isoformat(),
        workspace.sessions[-1].isoformat(),
        run_prefix="cta",
    )
    manifest.update(
        {
            "run_type": "wondertrader-synthetic-futures-cta",
            "backtest_backend": "wondertrader-cta",
            "wondertrader_version": wtpy_version,
            "instrument": config["instrument"],
            "data_source": "deterministic synthetic m5 bars; not real market data",
            "strategy_type": "dual_moving_average",
            "supports_long_short": True,
            "t_plus_zero_observed": True,
            "same_day_close_count": same_day_close_count,
            "front_contract": config["front_contract"],
            "next_contract": config["next_contract"],
            "configured_roll_date": config["roll_date"],
            "observed_roll_count": roll_count,
            "contract_multiplier": config["contract_multiplier"],
            "long_margin_ratio": config["long_margin_ratio"],
            "short_margin_ratio": config["short_margin_ratio"],
            "maximum_margin_utilization": config["maximum_margin_utilization"],
            "final_total_asset": str(final_asset),
            "trade_count": trade_count,
        }
    )
    with (output_dir / "run_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return (
        CtaRunResult(
            output_dir,
            native_strategy_dir,
            final_asset,
            trade_count,
            same_day_close_count,
            roll_count,
        ),
        manifest,
    )
