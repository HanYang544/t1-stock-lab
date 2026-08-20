"""Strategy-side contracts isolated from execution and account state."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional, Protocol, Sequence, Tuple

from ..domain import Signal
from ..pit import assert_available


class DailyResearchRecord(Protocol):
    """Minimum causal daily record exposed to a selection strategy."""

    sid: str
    feature_date: date
    available_at: datetime
    adjusted_open: Optional[Decimal]
    adjusted_high: Optional[Decimal]
    adjusted_low: Optional[Decimal]
    adjusted_close: Optional[Decimal]
    factor: Optional[Decimal]
    volume_lots: Optional[Decimal]
    amount: Optional[Decimal]
    source: str
    version: str


class PointInTimeResearchView:
    """Read-only record access that always enforces availability at decision time."""

    def __init__(
        self,
        records: Mapping[Tuple[str, date], DailyResearchRecord],
    ) -> None:
        self._records = records

    def get(
        self,
        sid: str,
        feature_date: date,
        decision_time: datetime,
    ) -> Optional[DailyResearchRecord]:
        record = self._records.get((sid, feature_date))
        if record is not None:
            assert_available(record, decision_time)
        return record


@dataclass(frozen=True)
class StrategyRequirements:
    """Data history and fields required before a strategy can score securities."""

    history_sessions: int
    required_fields: Tuple[str, ...]

    def __post_init__(self) -> None:
        if self.history_sessions <= 0:
            raise ValueError("strategy history_sessions must be positive")
        if not self.required_fields:
            raise ValueError("strategy required_fields cannot be empty")


@dataclass(frozen=True)
class StrategyContext:
    """PIT research inputs; deliberately excludes D+1 execution information."""

    order_dates: Sequence[date]
    all_sessions: Sequence[date]
    order_to_signal_date: Mapping[date, date]
    members_by_signal_date: Mapping[date, Sequence[str]]
    data: PointInTimeResearchView
    timezone_name: str
    model_version: str
    feature_set_version: str


@dataclass(frozen=True)
class StrategyQualityIssue:
    issue_type: str
    feature_date: Optional[date]
    sid: str
    severity: str
    detail: str

    def as_row(self) -> Dict[str, Any]:
        return {
            "issue_type": self.issue_type,
            "feature_date": (
                "" if self.feature_date is None else self.feature_date.isoformat()
            ),
            "sid": self.sid,
            "severity": self.severity,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class StrategyResult:
    signals_by_order_date: Mapping[date, Sequence[Signal]]
    quality_issues: Sequence[StrategyQualityIssue] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    portfolio_payload: Any = None
    artifact_tables: Mapping[str, Sequence[Mapping[str, Any]]] = field(
        default_factory=dict
    )
    artifact_schemas: Mapping[str, Sequence[str]] = field(default_factory=dict)


class SelectionStrategy(Protocol):
    """A strategy scores and freezes signals; it never creates orders or fills."""

    strategy_id: str
    display_name: str
    description: str

    def requirements(self, parameters: Mapping[str, Any]) -> StrategyRequirements: ...

    def generate(
        self,
        context: StrategyContext,
        parameters: Mapping[str, Any],
    ) -> StrategyResult: ...


def validate_strategy_result(
    result: StrategyResult,
    order_to_signal_date: Mapping[date, date],
) -> None:
    """Enforce D/D+1 and frozen-ranking invariants at the runner boundary."""

    for order_date, signals in result.signals_by_order_date.items():
        if order_date not in order_to_signal_date:
            raise ValueError(
                "strategy returned an unscheduled order_date: {}".format(order_date)
            )
        expected_signal_date = order_to_signal_date[order_date]
        ranks = [signal.rank for signal in signals]
        sids = [signal.sid for signal in signals]
        if len(ranks) != len(set(ranks)):
            raise ValueError(
                "strategy ranks must be unique for order_date {}".format(order_date)
            )
        if sorted(ranks) != list(range(1, len(ranks) + 1)):
            raise ValueError(
                "strategy ranks must be contiguous from 1 for order_date {}".format(
                    order_date
                )
            )
        if len(sids) != len(set(sids)):
            raise ValueError(
                "strategy sids must be unique for order_date {}".format(order_date)
            )
        for signal in signals:
            if signal.signal_date != expected_signal_date:
                raise ValueError(
                    "strategy signal_date {} does not match D date {} for order_date {}".format(
                        signal.signal_date, expected_signal_date, order_date
                    )
                )
            if signal.signal_date >= order_date:
                raise ValueError("strategy signal_date must be before order_date")
            if signal.decision_time.tzinfo is None:
                raise ValueError("strategy decision_time must be timezone-aware")
            if signal.decision_time.date() != signal.signal_date:
                raise ValueError("strategy decision_time must fall on signal_date")
