"""Strategy-agnostic Qlib data preparation and backtest orchestration."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from .artifacts import load_config, make_manifest, write_artifacts
from .backtest import BacktestResult, EventDrivenBacktester
from .calendar import InMemoryTradingCalendar
from .domain import AccountState
from .execution import ConfigurableFeeModel, ExecutionSimulator
from .evaluation import PERFORMANCE_SCHEMA, performance_summary
from .portfolio import TopKEqualWeightBuilder
from .reporting import write_cumulative_returns_svg
from .qlib_adapter import (
    QlibDailyAdapter,
    ResearchPriceRecord,
    build_execution_snapshots,
)
from .strategies import (
    PointInTimeResearchView,
    StrategyContext,
    StrategyRegistry,
    build_builtin_registry,
    resolve_strategy_selection,
    validate_strategy_result,
)


QUALITY_SCHEMA = ["issue_type", "feature_date", "sid", "severity", "detail"]
PIT_SCHEMA = [
    "feature_date", "available_at", "sid", "adjusted_open", "adjusted_high",
    "adjusted_low", "adjusted_close", "factor", "raw_open", "raw_high", "raw_low",
    "raw_close", "volume_lots", "amount", "source", "version",
]
SNAPSHOT_SCHEMA = [
    "trade_date", "sid", "reference_price", "close_price", "can_buy", "can_sell",
    "maximum_fill_quantity", "reject_reason", "is_suspended",
]
MEMBERSHIP_SCHEMA = ["signal_date", "available_at", "sid", "source", "version"]
BENCHMARK_SCHEMA = [
    "position_date", "sid", "adjusted_close", "benchmark_nav", "daily_return",
]
AVAILABLE_STRATEGY_FIELDS = {
    "adjusted_open",
    "adjusted_high",
    "adjusted_low",
    "adjusted_close",
    "factor",
    "volume_lots",
    "amount",
    "available_at",
}


def build_benchmark_nav(
    run_sessions: Sequence[date],
    benchmark_sid: str,
    records: Mapping[Tuple[str, date], ResearchPriceRecord],
    initial_cash: Decimal,
    base_date: date,
) -> List[Dict[str, Any]]:
    """Create a close-to-close buy-and-hold benchmark aligned to strategy dates."""
    base = records.get((benchmark_sid, base_date))
    if base is None or base.adjusted_close is None or base.adjusted_close <= 0:
        raise ValueError("benchmark lacks a valid adjusted close on {}".format(base_date))
    previous_close = base.adjusted_close
    rows: List[Dict[str, Any]] = []
    for position_date in run_sessions:
        record = records.get((benchmark_sid, position_date))
        if record is None or record.adjusted_close is None or record.adjusted_close <= 0:
            raise ValueError(
                "benchmark lacks a valid adjusted close on {}".format(position_date)
            )
        close = record.adjusted_close
        rows.append(
            {
                "position_date": position_date.isoformat(),
                "sid": benchmark_sid,
                "adjusted_close": str(close),
                "benchmark_nav": str(initial_cash * close / base.adjusted_close),
                "daily_return": str(close / previous_close - Decimal("1")),
            }
        )
        previous_close = close
    return rows


def _resolve_provider(
    project_root: Path,
    config: Mapping[str, Any],
    provider_override: Optional[Path],
) -> Path:
    value = provider_override or Path(str(config["provider_uri"]))
    return value.resolve() if value.is_absolute() else (project_root / value).resolve()


def run_qlib_backtest(
    config_path: Path,
    output_dir: Path,
    provider_override: Optional[Path] = None,
    strategy_override: Optional[str] = None,
    strategy_registry: Optional[StrategyRegistry] = None,
) -> Tuple[BacktestResult, Dict[str, Any]]:
    config = load_config(config_path)
    selection = resolve_strategy_selection(config, strategy_override)
    registry = strategy_registry or build_builtin_registry()
    strategy = registry.create(selection.requested_id)
    strategy_id = registry.canonical_id(selection.requested_id)
    requirements = strategy.requirements(selection.parameters)
    unsupported_fields = sorted(
        set(requirements.required_fields) - AVAILABLE_STRATEGY_FIELDS
    )
    if unsupported_fields:
        raise ValueError(
            "strategy {} requires unsupported research fields: {}".format(
                strategy_id, ", ".join(unsupported_fields)
            )
        )
    project_root = Path(__file__).resolve().parents[2]
    provider_uri = _resolve_provider(project_root, config, provider_override)
    start = date.fromisoformat(str(config["start_date"]))
    end = date.fromisoformat(str(config["end_date"]))
    rebalance_every = int(config.get("rebalance_every_sessions", 1))
    if rebalance_every <= 0:
        raise ValueError("rebalance_every_sessions must be positive")
    holding_sessions = int(config.get("holding_sessions", 1))
    benchmark_sid = str(config.get("benchmark_sid", "SH000905")).upper()
    timezone_name = str(config["timezone"])
    adapter = QlibDailyAdapter(
        provider_uri,
        str(config["market"]),
        str(config["data_version"]),
        timezone_name=timezone_name,
    )

    retrieval_start = start - timedelta(days=requirements.history_sessions * 4 + 20)
    retrieval_end = end + timedelta(days=max(45, holding_sessions * 3 + 20))
    all_sessions = adapter.calendar(retrieval_start, retrieval_end)
    run_sessions = [value for value in all_sessions if start <= value <= end]
    if not run_sessions:
        raise ValueError("no trading sessions in requested backtest range")
    end_index = all_sessions.index(run_sessions[-1])
    if end_index + 1 >= len(all_sessions):
        raise ValueError("provider needs at least one session after end_date for T+1 lots")

    session_index = {value: index for index, value in enumerate(all_sessions)}
    rebalance_order_dates = tuple(run_sessions[::rebalance_every])
    order_to_signal_date = {
        value: all_sessions[session_index[value] - 1]
        for value in rebalance_order_dates
    }
    signal_dates = tuple(order_to_signal_date.values())
    members_by_date = {value: adapter.members(value) for value in signal_dates}
    all_sids = sorted({sid for values in members_by_date.values() for sid in values})
    evaluation_end = all_sessions[min(len(all_sessions) - 1, end_index + 20)]
    records = adapter.load_records(
        all_sids,
        all_sessions[
            max(
                0,
                session_index[run_sessions[0]] - requirements.history_sessions - 1,
            )
        ],
        evaluation_end,
    )
    securities = adapter.security_metadata(all_sids)
    record_start = all_sessions[
        max(0, session_index[run_sessions[0]] - requirements.history_sessions - 1)
    ]
    benchmark_base_date = all_sessions[session_index[run_sessions[0]] - 1]
    benchmark_records = adapter.load_records(
        [benchmark_sid], min(record_start, benchmark_base_date), evaluation_end
    )
    research_records = dict(records)
    research_records.update(benchmark_records)
    strategy_result = strategy.generate(
        StrategyContext(
            order_dates=rebalance_order_dates,
            all_sessions=all_sessions,
            order_to_signal_date=order_to_signal_date,
            members_by_signal_date=members_by_date,
            data=PointInTimeResearchView(research_records),
            timezone_name=timezone_name,
            model_version=str(config["model_version"]),
            feature_set_version=str(config["feature_set_version"]),
        ),
        selection.parameters,
    )
    validate_strategy_result(strategy_result, order_to_signal_date)
    signals_by_order_date = {
        order_date: tuple(sorted(signals, key=lambda signal: signal.rank))
        for order_date, signals in strategy_result.signals_by_order_date.items()
    }
    strategy_metadata = dict(strategy_result.metadata)
    lookback = int(
        strategy_metadata.get("lookback_sessions", requirements.history_sessions)
    )
    skip_recent = int(strategy_metadata.get("skip_recent_sessions", 0))
    snapshots, quality = build_execution_snapshots(
        run_sessions,
        securities,
        records,
        Decimal(str(config["participation_rate"])),
        int(config["volume_share_multiplier"]),
    )
    quality.extend(issue.as_row() for issue in strategy_result.quality_issues)
    quality.extend(
        [
            {
                "issue_type": "PRICE_LIMIT_STATUS_UNAVAILABLE",
                "feature_date": "",
                "sid": "",
                "severity": "WARNING",
                "detail": (
                    "can_buy/can_sell models suspension and liquidity only; "
                    "price limits are not inferred"
                ),
            },
            {
                "issue_type": "AVAILABLE_AT_POLICY_ASSUMPTION",
                "feature_date": "",
                "sid": "",
                "severity": "WARNING",
                "detail": "daily bars are assumed available at 15:30 Asia/Shanghai on feature_date",
            },
            {
                "issue_type": "MEMBERSHIP_ANNOUNCEMENT_TIME_UNAVAILABLE",
                "feature_date": "",
                "sid": "",
                "severity": "WARNING",
                "detail": (
                    "effective-date membership is used; original index announcement "
                    "timestamps are absent"
                ),
            },
        ]
    )

    calendar = InMemoryTradingCalendar(all_sessions)
    account = AccountState(cash=Decimal(str(config["initial_cash"])))
    execution = ExecutionSimulator(
        ConfigurableFeeModel(
            Decimal(str(config["commission_rate"])),
            Decimal(str(config["minimum_commission"])),
            Decimal(str(config["sell_tax_rate"])),
        ),
        Decimal(str(config["slippage_bps"])),
        calendar,
    )
    portfolio = TopKEqualWeightBuilder(
        securities,
        int(config["top_k"]),
        Decimal(str(config["cash_reserve_ratio"])),
        Decimal(str(config["single_stock_weight_cap"])),
    )
    planner_factory = getattr(strategy, "create_rebalance_planner", None)
    rebalance_planner = (
        planner_factory(strategy_result, securities, selection.parameters)
        if planner_factory is not None
        else None
    )
    backtester = EventDrivenBacktester(
        calendar,
        securities,
        portfolio,
        execution,
        account,
        timezone_name=timezone_name,
        holding_sessions=holding_sessions,
        rebalance_planner=rebalance_planner,
    )
    result = backtester.run(run_sessions, signals_by_order_date, snapshots)
    for filename, rows in strategy_result.artifact_tables.items():
        result.tables[filename] = list(rows)
        result.schemas[filename] = list(strategy_result.artifact_schemas[filename])
    evaluation_factory = getattr(strategy, "build_evaluation_artifacts", None)
    if evaluation_factory is not None:
        evaluation_rows, evaluation_schema = evaluation_factory(
            strategy_result, research_records, all_sessions, benchmark_sid
        )
        result.tables["factor_evaluation.csv"] = evaluation_rows
        result.schemas["factor_evaluation.csv"] = evaluation_schema
    if rebalance_planner is not None and hasattr(rebalance_planner, "events"):
        result.tables["selection_events.csv"] = list(rebalance_planner.events)
        result.schemas["selection_events.csv"] = [
            "signal_date", "order_date", "sid", "action", "rank", "reason",
            "current_weight", "target_weight", "requested_quantity",
            "correlation_limit",
        ]
    result.tables["data_quality.csv"] = quality
    result.schemas["data_quality.csv"] = QUALITY_SCHEMA
    result.tables["pit_records.csv"] = [
        {
            "feature_date": feature_date.isoformat(),
            "available_at": record.available_at.isoformat(),
            "sid": sid,
            "adjusted_open": "" if record.adjusted_open is None else str(record.adjusted_open),
            "adjusted_high": "" if record.adjusted_high is None else str(record.adjusted_high),
            "adjusted_low": "" if record.adjusted_low is None else str(record.adjusted_low),
            "adjusted_close": "" if record.adjusted_close is None else str(record.adjusted_close),
            "factor": "" if record.factor is None else str(record.factor),
            "raw_open": "" if record.raw_open is None else str(record.raw_open),
            "raw_high": "" if record.raw_high is None else str(record.raw_high),
            "raw_low": "" if record.raw_low is None else str(record.raw_low),
            "raw_close": "" if record.raw_close is None else str(record.raw_close),
            "volume_lots": "" if record.volume_lots is None else str(record.volume_lots),
            "amount": "" if record.amount is None else str(record.amount),
            "source": record.source,
            "version": record.version,
        }
        for (sid, feature_date), record in sorted(
            research_records.items(), key=lambda item: (item[0][1], item[0][0])
        )
        if feature_date <= run_sessions[-1]
    ]
    result.schemas["pit_records.csv"] = PIT_SCHEMA
    result.tables["execution_snapshots.csv"] = [
        {
            "trade_date": trade_date.isoformat(),
            "sid": sid,
            "reference_price": str(snapshot.reference_price),
            "close_price": str(snapshot.close_price),
            "can_buy": snapshot.can_buy,
            "can_sell": snapshot.can_sell,
            "maximum_fill_quantity": snapshot.maximum_fill_quantity,
            "reject_reason": snapshot.reject_reason,
            "is_suspended": snapshot.is_suspended,
        }
        for trade_date, day_snapshots in sorted(snapshots.items())
        for sid, snapshot in sorted(day_snapshots.items())
    ]
    result.schemas["execution_snapshots.csv"] = SNAPSHOT_SCHEMA
    result.tables["universe_membership.csv"] = [
        {
            "signal_date": signal_date.isoformat(),
            "available_at": datetime.combine(
                signal_date, time(15, 30), tzinfo=ZoneInfo(timezone_name)
            ).isoformat(),
            "sid": sid,
            "source": "qlib-effective-membership",
            "version": config["data_version"],
        }
        for signal_date, members in sorted(members_by_date.items())
        for sid in members
    ]
    result.schemas["universe_membership.csv"] = MEMBERSHIP_SCHEMA
    benchmark_nav = build_benchmark_nav(
        run_sessions,
        benchmark_sid,
        benchmark_records,
        Decimal(str(config["initial_cash"])),
        benchmark_base_date,
    )
    result.tables["benchmark.csv"] = benchmark_nav
    result.schemas["benchmark.csv"] = BENCHMARK_SCHEMA
    result.tables["performance.csv"] = [
        performance_summary(
            Decimal(str(config["initial_cash"])),
            result.tables["daily_nav.csv"],
            result.tables["fills.csv"],
            benchmark_nav,
        )
    ]
    result.schemas["performance.csv"] = PERFORMANCE_SCHEMA

    manifest = make_manifest(
        project_root,
        config_path.resolve(),
        config,
        run_sessions[0].isoformat(),
        run_sessions[-1].isoformat(),
        run_prefix="qlib-csi500",
    )
    manifest.update(
        {
            "run_type": (
                "qlib-csi500-daily"
                if (
                    strategy_id == "cross_sectional_momentum"
                    and rebalance_every == 1
                    and holding_sessions == 1
                    and skip_recent == 0
                )
                else (
                    "qlib-csi500-classic-momentum"
                    if strategy_id == "cross_sectional_momentum"
                    else "qlib-csi500-strategy"
                )
            ),
            "strategy_id": strategy_id,
            "strategy_name": str(config.get("strategy_name", strategy_id)),
            "strategy_parameters": dict(selection.parameters),
            "strategy_metadata": strategy_metadata,
            "provider_uri": str(provider_uri),
            "market": config["market"],
            "lookback_sessions": lookback,
            "skip_recent_sessions": skip_recent,
            "rebalance_every_sessions": rebalance_every,
            "holding_sessions": holding_sessions,
            "benchmark_sid": benchmark_sid,
            "availability_policy": "feature_date 15:30 Asia/Shanghai",
            "price_limit_model": "unavailable-not-inferred",
            "volume_share_multiplier": config["volume_share_multiplier"],
            "participation_rate": config["participation_rate"],
            "signal_count": sum(len(values) for values in signals_by_order_date.values()),
            "order_count": len(result.tables["orders.csv"]),
            "fill_count": len(result.tables["fills.csv"]),
            "quality_issue_count": len(quality),
            "visualization_files": ["cumulative_returns.svg"],
        }
    )
    write_artifacts(output_dir, manifest, result.tables, result.schemas)
    write_cumulative_returns_svg(
        output_dir / "cumulative_returns.svg",
        result.tables["daily_nav.csv"],
        benchmark_nav,
        Decimal(str(config["initial_cash"])),
        str(config.get("strategy_label", "策略")),
        str(config.get("benchmark_label", "中证500")),
    )
    return result, manifest
