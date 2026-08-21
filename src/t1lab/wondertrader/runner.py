"""Run frozen T1Lab rankings through WonderTrader's native SEL engine."""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from ..artifacts import load_config, make_manifest, write_csv
from ..qlib_adapter import QlibDailyAdapter
from ..strategies import resolve_strategy_selection
from .contracts import FrozenSignalBook, WonderTraderContractError
from .strategy import FrozenRankSelStrategy
from .workspace import WonderTraderWorkspace, prepare_workspace

TARGET_SCHEMA = [
    "signal_date", "scheduled_order_date", "sid", "old_quantity",
    "target_quantity", "signal_rank", "decision_close",
]
NAV_SCHEMA = [
    "position_date", "dynamic_pnl", "total_asset", "fee", "close_profit", "position_profit",
]
TRADE_SCHEMA = ["code", "time", "direction", "action", "price", "quantity", "tag", "fee"]
PERFORMANCE_SCHEMA = [
    "initial_asset", "final_asset", "total_return", "max_drawdown", "trade_count", "total_fee",
]


class WonderTraderDependencyError(RuntimeError):
    """Raised when the optional native WonderTrader package is unavailable."""


@dataclass(frozen=True)
class WonderTraderRunResult:
    output_dir: Path
    native_output_dir: Path
    final_total_asset: Decimal
    trade_count: int


def _resolve_provider(
    project_root: Path,
    config: Mapping[str, Any],
    provider_override: Optional[Path],
) -> Path:
    value = provider_override or Path(str(config["provider_uri"]))
    return value.resolve() if value.is_absolute() else (project_root / value).resolve()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _int_time(value: date, hhmm: int) -> int:
    return int("{}{:04d}".format(value.strftime("%Y%m%d"), hhmm))


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _first(row: Mapping[str, str], names: Sequence[str], default: str = "") -> str:
    for name in names:
        if name in row:
            return row[name]
    return default


def _date_string(value: str) -> str:
    digits = "".join(character for character in value if character.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return value


def _normalize_native_outputs(
    output_dir: Path,
    native_strategy_dir: Path,
    initial_cash: Decimal,
) -> tuple[Decimal, int]:
    funds = _read_csv(native_strategy_dir / "funds.csv")
    trades = _read_csv(native_strategy_dir / "trades.csv")
    nav_rows: list[dict[str, Any]] = []
    assets: list[Decimal] = []
    total_fee = Decimal(0)
    for row in funds:
        dynamic_pnl = Decimal(_first(row, ("dynbalance", "dynamic_pnl"), "0") or "0")
        fee = Decimal(_first(row, ("fee",), "0") or "0")
        total_asset = initial_cash + dynamic_pnl
        assets.append(total_asset)
        total_fee = max(total_fee, fee)
        nav_rows.append(
            {
                "position_date": _date_string(_first(row, ("date", "time"))),
                "dynamic_pnl": str(dynamic_pnl),
                "total_asset": str(total_asset),
                "fee": str(fee),
                "close_profit": _first(row, ("closeprofit", "close_profit"), "0"),
                "position_profit": _first(row, ("positionprofit", "position_profit"), "0"),
            }
        )
    trade_rows = [
        {
            "code": _first(row, ("code",)),
            "time": _first(row, ("time",)),
            "direction": _first(row, ("direct", "direction")),
            "action": _first(row, ("action",)),
            "price": _first(row, ("price",)),
            "quantity": _first(row, ("qty", "quantity")),
            "tag": _first(row, ("tag",)),
            "fee": _first(row, ("fee",)),
        }
        for row in trades
    ]
    open_dates: dict[str, str] = {}
    same_day_exits = []
    for row in trade_rows:
        trade_date = "".join(character for character in str(row["time"]) if character.isdigit())[:8]
        code = str(row["code"])
        action = str(row["action"]).upper()
        if action == "OPEN":
            open_dates[code] = trade_date
        elif action == "CLOSE" and open_dates.get(code) == trade_date:
            same_day_exits.append(f"{code}@{trade_date}")
    if same_day_exits:
        raise WonderTraderContractError(
            "WonderTrader produced same-session exits under strict T+1: {}".format(
                ", ".join(same_day_exits)
            )
        )
    write_csv(output_dir / "wondertrader_nav.csv", nav_rows, NAV_SCHEMA)
    write_csv(output_dir / "wondertrader_trades.csv", trade_rows, TRADE_SCHEMA)

    final_asset = assets[-1] if assets else initial_cash
    peak = assets[0] if assets else initial_cash
    max_drawdown = Decimal(0)
    for asset in assets:
        peak = max(peak, asset)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - asset) / peak)
    write_csv(
        output_dir / "wondertrader_performance.csv",
        [
            {
                "initial_asset": str(initial_cash),
                "final_asset": str(final_asset),
                "total_return": str(final_asset / initial_cash - Decimal(1)),
                "max_drawdown": str(max_drawdown),
                "trade_count": len(trade_rows),
                "total_fee": str(total_fee),
            }
        ],
        PERFORMANCE_SCHEMA,
    )
    for name in ("funds.csv", "positions.csv", "signals.csv", "trades.csv", "closes.csv"):
        source = native_strategy_dir / name
        if source.is_file():
            shutil.copyfile(source, output_dir / f"wondertrader_native_{name}")
    return final_asset, len(trade_rows)


def _run_native_engine(
    workspace: WonderTraderWorkspace,
    strategy: FrozenRankSelStrategy,
    native_output_dir: Path,
    start: date,
    end: date,
    slippage_bps: Decimal,
) -> str:
    try:
        import wtpy  # type: ignore[import-untyped]
        from wtpy import EngineType, WtBtEngine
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
        EngineType.ET_SEL,
        logCfg=json.dumps(log_config),
        isFile=False,
        bDumpCfg=False,
        outDir=str(native_output_dir.resolve()),
    )
    try:
        engine.init(str(workspace.root.resolve()), str(workspace.config_path.resolve()))
        engine.configBacktest(_int_time(start, 900), _int_time(end, 1500))
        engine.configBTStorage(
            mode="csv", path=str(workspace.storage_path.resolve()) + "/"
        )
        engine.set_sel_strategy(
            strategy,
            date=0,
            time=5,
            period="min",
            trdtpl="CHINA",
            session="TRADING",
            slippage=int(slippage_bps),
            isRatioSlp=True,
        )
        engine.run_backtest()
    finally:
        engine.release_backtest()
    return str(getattr(wtpy, "__version__", "0.9.9.3"))


def run_wondertrader_replay(
    config_path: Path,
    signals_path: Path,
    output_dir: Path,
    provider_override: Optional[Path] = None,
) -> tuple[WonderTraderRunResult, dict[str, Any]]:
    """Replay immutable D-close rankings with the native WonderTrader SEL engine."""
    config = load_config(config_path)
    signal_book = FrozenSignalBook.from_csv(signals_path)
    project_root = Path(__file__).resolve().parents[3]
    provider_uri = _resolve_provider(project_root, config, provider_override)
    adapter = QlibDailyAdapter(
        provider_uri,
        str(config["market"]),
        str(config["data_version"]),
        timezone_name=str(config["timezone"]),
    )
    first_signal = signal_book.signal_dates[0]
    first_order = min(values[0].order_date for values in signal_book.by_signal_date.values())
    last_order = max(values[0].order_date for values in signal_book.by_signal_date.values())
    sessions = adapter.calendar(first_signal - timedelta(days=10), last_order + timedelta(days=10))
    signal_book.validate_calendar(sessions)
    last_order_index = sessions.index(last_order)
    if last_order_index + 1 >= len(sessions):
        raise ValueError("provider needs one session after the last order date")
    data_end = sessions[last_order_index + 1]
    run_sessions = [value for value in sessions if first_signal <= value <= data_end]
    securities = adapter.security_metadata(signal_book.sids)
    records = adapter.load_records(signal_book.sids, first_signal, data_end)
    close_prices: dict[tuple[str, date], Decimal] = {}
    for key, record in records.items():
        if record.raw_close is not None and record.raw_close > 0:
            close_prices[key] = record.raw_close

    output_dir.mkdir(parents=True, exist_ok=True)
    workspace = prepare_workspace(
        output_dir / "wondertrader_workspace",
        securities,
        run_sessions,
        records,
        Decimal(str(config["commission_rate"])),
        Decimal(str(config["sell_tax_rate"])),
    )
    selection = resolve_strategy_selection(config, None)
    strategy_id = "".join(
        character if character.isalnum() or character == "_" else "_"
        for character in selection.requested_id
    )
    strategy_name = f"t1lab_{strategy_id}_wt"
    strategy = FrozenRankSelStrategy(
        name=strategy_name,
        signals=signal_book,
        close_prices=close_prices,
        lot_sizes={sid: security.lot_size for sid, security in securities.items()},
        initial_cash=Decimal(str(config["initial_cash"])),
        top_k=int(config["top_k"]),
        cash_reserve_ratio=Decimal(str(config["cash_reserve_ratio"])),
        max_single_weight=Decimal(str(config["single_stock_weight_cap"])),
    )
    native_output_dir = output_dir / "wondertrader_native"
    wtpy_version = _run_native_engine(
        workspace,
        strategy,
        native_output_dir,
        first_order,
        last_order,
        Decimal(str(config["slippage_bps"])),
    )
    native_strategy_dir = native_output_dir / strategy_name
    final_asset, trade_count = _normalize_native_outputs(
        output_dir, native_strategy_dir, Decimal(str(config["initial_cash"]))
    )
    if strategy.target_events and trade_count == 0:
        raise WonderTraderContractError(
            "WonderTrader generated targets but no native trades; inspect native logs"
        )
    write_csv(output_dir / "wondertrader_targets.csv", strategy.target_events, TARGET_SCHEMA)
    write_csv(
        output_dir / "wondertrader_calculations.csv",
        [{"calculation_date": value} for value in strategy.calculation_dates],
        ["calculation_date"],
    )
    write_csv(
        output_dir / "wondertrader_calculation_diagnostics.csv",
        strategy.calculation_diagnostics,
        [
            "calculation_date", "ranking_count", "dynamic_pnl", "equity",
            "desired_count", "current_count",
        ],
    )
    write_csv(
        output_dir / "wondertrader_callback_trace.csv",
        strategy.callback_trace,
        ["calculation_date", "calculation_time", "has_rankings", "cached"],
    )
    shutil.copyfile(signals_path, output_dir / "signals.csv")

    manifest = make_manifest(
        project_root,
        config_path,
        config,
        first_signal.isoformat(),
        last_order.isoformat(),
        run_prefix="wondertrader",
    )
    manifest.update(
        {
            "run_type": "wondertrader-frozen-signal-replay",
            "backtest_backend": "wondertrader-sel",
            "wondertrader_version": wtpy_version,
            "strategy_id": selection.requested_id,
            "source_signals_path": str(signals_path.resolve()),
            "source_signals_hash": _sha256(signals_path),
            "signal_contract": "D-close frozen ranking; next-session order_date validated",
            "native_event_start_date": first_order.isoformat(),
            "native_data_sentinel_date": data_end.isoformat(),
            "t1_contract": "WonderTrader stock commodity trademode=2",
            "strict_t1_same_day_exit_count": 0,
            "execution_event_model": (
                "one synthetic 09:35 m5 event per trading session using the raw daily open"
            ),
            "account_reconciliation": "WonderTrader native funds/trades only",
            "fee_model_note": (
                "proportional buy commission and sell commission+tax are mapped; "
                "minimum commission is not representable by the native WT fee schema"
            ),
            "final_total_asset": str(final_asset),
            "trade_count": trade_count,
        }
    )
    with (output_dir / "run_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    result = WonderTraderRunResult(
        output_dir=output_dir,
        native_output_dir=native_strategy_dir,
        final_total_asset=final_asset,
        trade_count=trade_count,
    )
    return result, manifest
