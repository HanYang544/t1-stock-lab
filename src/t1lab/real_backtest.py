"""Real Qlib-data backtest orchestration with causal momentum signals."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from .artifacts import load_config, make_manifest, write_artifacts
from .backtest import BacktestResult, EventDrivenBacktester
from .calendar import InMemoryTradingCalendar
from .domain import AccountState, Signal
from .execution import ConfigurableFeeModel, ExecutionSimulator
from .evaluation import PERFORMANCE_SCHEMA, performance_summary
from .pit import assert_available
from .portfolio import TopKEqualWeightBuilder
from .reporting import write_cumulative_returns_svg
from .qlib_adapter import (
    QlibDailyAdapter,
    ResearchPriceRecord,
    build_execution_snapshots,
)


QUALITY_SCHEMA = ["issue_type", "feature_date", "sid", "severity", "detail"]
PIT_SCHEMA = [
    "feature_date", "available_at", "sid", "adjusted_open", "adjusted_close",
    "factor", "raw_open", "raw_close", "volume_lots", "amount", "source", "version",
]
SNAPSHOT_SCHEMA = [
    "trade_date", "sid", "reference_price", "close_price", "can_buy", "can_sell",
    "maximum_fill_quantity", "reject_reason", "is_suspended",
]
MEMBERSHIP_SCHEMA = ["signal_date", "available_at", "sid", "source", "version"]
BENCHMARK_SCHEMA = [
    "position_date", "sid", "adjusted_close", "benchmark_nav", "daily_return",
]


def build_momentum_signals(
    run_sessions: Sequence[date],
    all_sessions: Sequence[date],
    members_by_date: Mapping[date, Sequence[str]],
    records: Mapping[Tuple[str, date], ResearchPriceRecord],
    lookback_sessions: int,
    timezone_name: str,
    skip_recent_sessions: int = 0,
    rebalance_every_sessions: int = 1,
    model_version: str = "rule-momentum-v1",
    feature_set_version: str = "qlib-adjusted-close-pit-v1",
) -> Dict[date, List[Signal]]:
    """Freeze each D close momentum ranking for use on the next session."""
    if lookback_sessions <= 0:
        raise ValueError("lookback_sessions must be positive")
    if skip_recent_sessions < 0 or skip_recent_sessions >= lookback_sessions:
        raise ValueError(
            "skip_recent_sessions must be non-negative and less than lookback_sessions"
        )
    if rebalance_every_sessions <= 0:
        raise ValueError("rebalance_every_sessions must be positive")
    timezone = ZoneInfo(timezone_name)
    session_index = {value: index for index, value in enumerate(all_sessions)}
    result: Dict[date, List[Signal]] = {}
    for run_index, order_date in enumerate(run_sessions):
        if run_index % rebalance_every_sessions != 0:
            continue
        order_index = session_index[order_date]
        if order_index == 0:
            continue
        signal_date = all_sessions[order_index - 1]
        current_index = order_index - 1 - skip_recent_sessions
        lookback_index = order_index - 1 - lookback_sessions
        if lookback_index < 0:
            continue
        current_date = all_sessions[current_index]
        comparison_date = all_sessions[lookback_index]
        decision_time = datetime.combine(
            signal_date, time(15, 30), tzinfo=timezone
        )
        scores: List[Tuple[str, Decimal]] = []
        for sid in members_by_date[signal_date]:
            current = records.get((sid, current_date))
            previous = records.get((sid, comparison_date))
            if current is None or previous is None:
                continue
            assert_available(current, decision_time)
            assert_available(previous, decision_time)
            if (
                current.adjusted_close is None
                or previous.adjusted_close is None
                or previous.adjusted_close <= 0
            ):
                continue
            score = current.adjusted_close / previous.adjusted_close - Decimal("1")
            scores.append((sid, score))
        scores.sort(key=lambda item: (-item[1], item[0]))
        count = Decimal(len(scores))
        result[order_date] = [
            Signal(
                signal_date=signal_date,
                decision_time=decision_time,
                sid=sid,
                raw_score=score,
                normalized_score=(count - Decimal(rank) + Decimal("1")) / count,
                rank=rank,
                model_name="causal_momentum_{}_skip_{}".format(
                    lookback_sessions, skip_recent_sessions
                ),
                model_version=model_version,
                feature_set_version=feature_set_version,
            )
            for rank, (sid, score) in enumerate(scores, start=1)
        ]
    return result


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
) -> Tuple[BacktestResult, Dict[str, Any]]:
    config = load_config(config_path)
    project_root = Path(__file__).resolve().parents[2]
    provider_uri = _resolve_provider(project_root, config, provider_override)
    start = date.fromisoformat(str(config["start_date"]))
    end = date.fromisoformat(str(config["end_date"]))
    lookback = int(config["lookback_sessions"])
    skip_recent = int(config.get("skip_recent_sessions", 0))
    rebalance_every = int(config.get("rebalance_every_sessions", 1))
    holding_sessions = int(config.get("holding_sessions", 1))
    benchmark_sid = str(config.get("benchmark_sid", "SH000905")).upper()
    timezone_name = str(config["timezone"])
    adapter = QlibDailyAdapter(
        provider_uri,
        str(config["market"]),
        str(config["data_version"]),
        timezone_name=timezone_name,
    )

    retrieval_start = start - timedelta(days=lookback * 4 + 20)
    retrieval_end = end + timedelta(days=max(20, holding_sessions * 3 + 20))
    all_sessions = adapter.calendar(retrieval_start, retrieval_end)
    run_sessions = [value for value in all_sessions if start <= value <= end]
    if not run_sessions:
        raise ValueError("no trading sessions in requested backtest range")
    end_index = all_sessions.index(run_sessions[-1])
    if end_index + 1 >= len(all_sessions):
        raise ValueError("provider needs at least one session after end_date for T+1 lots")

    session_index = {value: index for index, value in enumerate(all_sessions)}
    rebalance_order_dates = list(run_sessions[::rebalance_every])
    signal_dates = [
        all_sessions[session_index[value] - 1] for value in rebalance_order_dates
    ]
    members_by_date = {value: adapter.members(value) for value in signal_dates}
    all_sids = sorted({sid for values in members_by_date.values() for sid in values})
    records = adapter.load_records(
        all_sids,
        all_sessions[max(0, session_index[run_sessions[0]] - lookback - 1)],
        run_sessions[-1],
    )
    securities = adapter.security_metadata(all_sids)
    signals_by_order_date = build_momentum_signals(
        run_sessions,
        all_sessions,
        members_by_date,
        records,
        lookback,
        timezone_name,
        skip_recent_sessions=skip_recent,
        rebalance_every_sessions=rebalance_every,
        model_version=str(config["model_version"]),
        feature_set_version=str(config["feature_set_version"]),
    )
    snapshots, quality = build_execution_snapshots(
        run_sessions,
        securities,
        records,
        Decimal(str(config["participation_rate"])),
        int(config["volume_share_multiplier"]),
    )
    for order_date, signals in sorted(signals_by_order_date.items()):
        signal_date = all_sessions[session_index[order_date] - 1]
        excluded = len(members_by_date[signal_date]) - len(signals)
        if excluded > 0:
            quality.append(
                {
                    "issue_type": "SIGNAL_INPUT_EXCLUDED",
                    "feature_date": signal_date.isoformat(),
                    "sid": "",
                    "severity": "WARNING",
                    "detail": (
                        "{} members lacked a causal {}-session price window "
                        "with {} skipped sessions"
                    ).format(excluded, lookback, skip_recent),
                }
            )
    quality.extend(
        [
            {
                "issue_type": "PRICE_LIMIT_STATUS_UNAVAILABLE",
                "feature_date": "",
                "sid": "",
                "severity": "WARNING",
                "detail": "can_buy/can_sell models suspension and liquidity only; price limits are not inferred",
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
                "detail": "effective-date membership is used; original index announcement timestamps are absent",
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
    backtester = EventDrivenBacktester(
        calendar,
        securities,
        portfolio,
        execution,
        account,
        timezone_name=timezone_name,
        holding_sessions=holding_sessions,
    )
    result = backtester.run(run_sessions, signals_by_order_date, snapshots)
    result.tables["data_quality.csv"] = quality
    result.schemas["data_quality.csv"] = QUALITY_SCHEMA
    result.tables["pit_records.csv"] = [
        {
            "feature_date": feature_date.isoformat(),
            "available_at": record.available_at.isoformat(),
            "sid": sid,
            "adjusted_open": "" if record.adjusted_open is None else str(record.adjusted_open),
            "adjusted_close": "" if record.adjusted_close is None else str(record.adjusted_close),
            "factor": "" if record.factor is None else str(record.factor),
            "raw_open": "" if record.raw_open is None else str(record.raw_open),
            "raw_close": "" if record.raw_close is None else str(record.raw_close),
            "volume_lots": "" if record.volume_lots is None else str(record.volume_lots),
            "amount": "" if record.amount is None else str(record.amount),
            "source": record.source,
            "version": record.version,
        }
        for (sid, feature_date), record in sorted(
            records.items(), key=lambda item: (item[0][1], item[0][0])
        )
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
    benchmark_base_date = all_sessions[session_index[run_sessions[0]] - 1]
    benchmark_records = adapter.load_records(
        [benchmark_sid], benchmark_base_date, run_sessions[-1]
    )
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
                if rebalance_every == 1 and holding_sessions == 1 and skip_recent == 0
                else "qlib-csi500-classic-momentum"
            ),
            "strategy_name": str(config.get("strategy_name", "cross_sectional_momentum")),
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
