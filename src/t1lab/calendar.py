"""Exchange-session calendars; T+1 never uses natural-day arithmetic."""

from bisect import bisect_left, bisect_right
from datetime import date
from typing import Iterable, List, Protocol


class TradingCalendar(Protocol):
    def is_session(self, value: date) -> bool: ...

    def next_session(self, value: date) -> date: ...

    def previous_session(self, value: date) -> date: ...

    def sessions_between(self, start: date, end: date) -> List[date]: ...


class InMemoryTradingCalendar:
    def __init__(self, sessions: Iterable[date]) -> None:
        self._sessions = sorted(set(sessions))
        if not self._sessions:
            raise ValueError("trading calendar must contain at least one session")

    def is_session(self, value: date) -> bool:
        index = bisect_left(self._sessions, value)
        return index < len(self._sessions) and self._sessions[index] == value

    def next_session(self, value: date) -> date:
        index = bisect_right(self._sessions, value)
        if index >= len(self._sessions):
            raise IndexError("no trading session after {}".format(value.isoformat()))
        return self._sessions[index]

    def previous_session(self, value: date) -> date:
        index = bisect_left(self._sessions, value) - 1
        if index < 0:
            raise IndexError("no trading session before {}".format(value.isoformat()))
        return self._sessions[index]

    def sessions_between(self, start: date, end: date) -> List[date]:
        left = bisect_left(self._sessions, start)
        right = bisect_right(self._sessions, end)
        return list(self._sessions[left:right])
