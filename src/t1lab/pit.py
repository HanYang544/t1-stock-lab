"""Point-in-time availability guards."""

from datetime import datetime
from typing import Protocol


class PointInTimeViolation(RuntimeError):
    """Base exception for causality violations."""


class FutureDataError(PointInTimeViolation):
    """Raised when a record was not public at the decision time."""


class AvailableRecord(Protocol):
    available_at: datetime


def assert_available(record: AvailableRecord, decision_time: datetime) -> None:
    if decision_time.tzinfo is None or record.available_at.tzinfo is None:
        raise PointInTimeViolation("available_at and decision_time must be timezone-aware")
    if record.available_at > decision_time:
        raise FutureDataError(
            "future data: available_at={} is after decision_time={}".format(
                record.available_at.isoformat(), decision_time.isoformat()
            )
        )
