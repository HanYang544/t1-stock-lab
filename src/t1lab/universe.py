"""Research, signal and execution-universe boundaries."""

from datetime import date, datetime
from typing import Dict, Iterable, List, Protocol, Sequence

from .domain import ExecutionSnapshot, PointInTimeRecord, Security
from .pit import assert_available


class ResearchUniverse(Protocol):
    def members(self, feature_date: date, decision_time: datetime) -> Sequence[str]: ...


class SignalUniverse(Protocol):
    def eligible(self, feature_date: date, decision_time: datetime) -> Sequence[str]: ...


class TradableUniverse(Protocol):
    def snapshot(self, order_date: date) -> Dict[str, ExecutionSnapshot]: ...


class PointInTimeUniverse:
    def __init__(
        self, securities: Iterable[Security], records: Dict[str, PointInTimeRecord]
    ) -> None:
        self._securities = list(securities)
        self._records = records

    def members(self, feature_date: date, decision_time: datetime) -> List[str]:
        result: List[str] = []
        for security in self._securities:
            record = self._records[security.sid]
            assert_available(record, decision_time)
            if security.exists_on(feature_date):
                result.append(security.sid)
        return result

    def eligible(self, feature_date: date, decision_time: datetime) -> List[str]:
        return self.members(feature_date, decision_time)
