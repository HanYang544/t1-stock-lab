"""Causal cross-sectional momentum strategy implementation."""

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Sequence, Tuple
from zoneinfo import ZoneInfo

from ..domain import Signal
from .base import (
    DailyResearchRecord,
    PointInTimeResearchView,
    StrategyContext,
    StrategyQualityIssue,
    StrategyRequirements,
    StrategyResult,
)


class CrossSectionalMomentumStrategy:
    strategy_id = "cross_sectional_momentum"
    display_name = "截面动量"
    description = "按历史复权收盘收益降序生成冻结排名"

    def requirements(self, parameters: Mapping[str, Any]) -> StrategyRequirements:
        if "lookback_sessions" not in parameters:
            raise ValueError(
                "cross_sectional_momentum requires lookback_sessions"
            )
        lookback = int(parameters["lookback_sessions"])
        skip_recent = int(parameters.get("skip_recent_sessions", 0))
        if lookback <= 0:
            raise ValueError("lookback_sessions must be positive")
        if skip_recent < 0 or skip_recent >= lookback:
            raise ValueError(
                "skip_recent_sessions must be non-negative and less than lookback_sessions"
            )
        return StrategyRequirements(lookback, ("adjusted_close", "available_at"))

    def generate(
        self,
        context: StrategyContext,
        parameters: Mapping[str, Any],
    ) -> StrategyResult:
        requirements = self.requirements(parameters)
        lookback = requirements.history_sessions
        skip_recent = int(parameters.get("skip_recent_sessions", 0))
        timezone = ZoneInfo(context.timezone_name)
        session_index = {
            value: index for index, value in enumerate(context.all_sessions)
        }
        generated: Dict[date, Sequence[Signal]] = {}
        issues: List[StrategyQualityIssue] = []

        for order_date in context.order_dates:
            signal_date = context.order_to_signal_date[order_date]
            order_index = session_index[order_date]
            current_index = order_index - 1 - skip_recent
            lookback_index = order_index - 1 - lookback
            if lookback_index < 0:
                continue
            current_date = context.all_sessions[current_index]
            comparison_date = context.all_sessions[lookback_index]
            decision_time = datetime.combine(
                signal_date, time(15, 30), tzinfo=timezone
            )
            scores: List[Tuple[str, Decimal]] = []
            members = context.members_by_signal_date[signal_date]
            for sid in members:
                current = context.data.get(sid, current_date, decision_time)
                previous = context.data.get(sid, comparison_date, decision_time)
                if current is None or previous is None:
                    continue
                if (
                    current.adjusted_close is None
                    or previous.adjusted_close is None
                    or previous.adjusted_close <= 0
                ):
                    continue
                score = (
                    current.adjusted_close / previous.adjusted_close - Decimal("1")
                )
                scores.append((sid, score))

            scores.sort(key=lambda item: (-item[1], item[0]))
            count = Decimal(len(scores))
            generated[order_date] = tuple(
                Signal(
                    signal_date=signal_date,
                    decision_time=decision_time,
                    sid=sid,
                    raw_score=score,
                    normalized_score=(
                        count - Decimal(rank) + Decimal("1")
                    ) / count,
                    rank=rank,
                    model_name="causal_momentum_{}_skip_{}".format(
                        lookback, skip_recent
                    ),
                    model_version=context.model_version,
                    feature_set_version=context.feature_set_version,
                )
                for rank, (sid, score) in enumerate(scores, start=1)
            )
            excluded = len(members) - len(scores)
            if excluded > 0:
                issues.append(
                    StrategyQualityIssue(
                        issue_type="SIGNAL_INPUT_EXCLUDED",
                        feature_date=signal_date,
                        sid="",
                        severity="WARNING",
                        detail=(
                            "{} members lacked a causal {}-session price window "
                            "with {} skipped sessions"
                        ).format(excluded, lookback, skip_recent),
                    )
                )

        return StrategyResult(
            signals_by_order_date=generated,
            quality_issues=tuple(issues),
            metadata={
                "lookback_sessions": lookback,
                "skip_recent_sessions": skip_recent,
            },
        )


def build_momentum_signals(
    run_sessions: Sequence[date],
    all_sessions: Sequence[date],
    members_by_date: Mapping[date, Sequence[str]],
    records: Mapping[Tuple[str, date], DailyResearchRecord],
    lookback_sessions: int,
    timezone_name: str,
    skip_recent_sessions: int = 0,
    rebalance_every_sessions: int = 1,
    model_version: str = "rule-momentum-v1",
    feature_set_version: str = "qlib-adjusted-close-pit-v1",
) -> Dict[date, List[Signal]]:
    """Compatibility wrapper for callers of the original signal function."""

    if rebalance_every_sessions <= 0:
        raise ValueError("rebalance_every_sessions must be positive")
    order_dates = tuple(run_sessions[::rebalance_every_sessions])
    session_index = {value: index for index, value in enumerate(all_sessions)}
    order_to_signal_date = {
        order_date: all_sessions[session_index[order_date] - 1]
        for order_date in order_dates
        if session_index[order_date] > 0
    }
    context = StrategyContext(
        order_dates=tuple(order_to_signal_date),
        all_sessions=all_sessions,
        order_to_signal_date=order_to_signal_date,
        members_by_signal_date=members_by_date,
        data=PointInTimeResearchView(records),
        timezone_name=timezone_name,
        model_version=model_version,
        feature_set_version=feature_set_version,
    )
    generated = CrossSectionalMomentumStrategy().generate(
        context,
        {
            "lookback_sessions": lookback_sessions,
            "skip_recent_sessions": skip_recent_sessions,
        },
    )
    return {
        order_date: list(signals)
        for order_date, signals in generated.signals_by_order_date.items()
    }
