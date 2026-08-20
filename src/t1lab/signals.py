"""Signal contracts; a frozen Signal cannot be rewritten by execution data."""

from datetime import date
from typing import Protocol, Sequence

from .domain import Signal


class SignalProvider(Protocol):
    def signals_for_order_date(self, order_date: date) -> Sequence[Signal]: ...


def ranked(signals: Sequence[Signal]) -> Sequence[Signal]:
    ranks = [signal.rank for signal in signals]
    if len(ranks) != len(set(ranks)):
        raise ValueError("signal ranks must be unique within a signal date")
    return tuple(sorted(signals, key=lambda signal: signal.rank))
