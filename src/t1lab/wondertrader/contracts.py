"""Boundary contracts between T1Lab artifacts and WonderTrader codes."""

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..domain import Exchange, Security


class WonderTraderContractError(ValueError):
    """Raised when a frozen artifact cannot be replayed without ambiguity."""


def sid_to_wt_code(sid: str) -> str:
    """Translate a Qlib-style A-share sid to WonderTrader's standard code."""
    normalized = sid.upper()
    if normalized.startswith("SH") and len(normalized) == 8:
        return f"SSE.STK.{normalized[2:]}"
    if normalized.startswith("SZ") and len(normalized) == 8:
        return f"SZSE.STK.{normalized[2:]}"
    if normalized.startswith("BJ"):
        raise WonderTraderContractError(
            f"BSE instruments are not enabled in the phase-one WonderTrader bridge: {sid}"
        )
    raise WonderTraderContractError(f"unsupported A-share sid: {sid}")


def security_to_wt_code(security: Security) -> str:
    if security.exchange not in (Exchange.SSE, Exchange.SZSE):
        raise WonderTraderContractError(
            f"unsupported WonderTrader exchange for {security.sid}: {security.exchange.value}"
        )
    return sid_to_wt_code(security.sid)


def wt_code_to_sid(code: str) -> str:
    normalized = code.upper()
    parts = normalized.split(".")
    if len(parts) != 3 or parts[1] != "STK":
        raise WonderTraderContractError(f"unsupported WonderTrader code: {code}")
    prefixes = {"SSE": "SH", "SZSE": "SZ"}
    if parts[0] not in prefixes:
        raise WonderTraderContractError(f"unsupported WonderTrader exchange: {code}")
    return f"{prefixes[parts[0]]}{parts[2]}"


@dataclass(frozen=True)
class FrozenRank:
    signal_date: date
    order_date: date
    decision_time: datetime
    sid: str
    rank: int
    raw_score: Decimal
    normalized_score: Decimal


@dataclass(frozen=True)
class FrozenSignalBook:
    """Immutable, validated rankings grouped by the date they were decided."""

    by_signal_date: Mapping[date, tuple[FrozenRank, ...]]

    @property
    def signal_dates(self) -> tuple[date, ...]:
        return tuple(sorted(self.by_signal_date))

    @property
    def sids(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                {item.sid for values in self.by_signal_date.values() for item in values}
            )
        )

    @classmethod
    def from_csv(cls, path: Path) -> "FrozenSignalBook":
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            required = {
                "signal_date", "order_date", "decision_time", "sid", "rank",
                "raw_score", "normalized_score",
            }
            missing = sorted(required - set(reader.fieldnames or ()))
            if missing:
                raise WonderTraderContractError(
                    "signals file is missing fields: {}".format(", ".join(missing))
                )
            grouped: dict[date, list[FrozenRank]] = {}
            for line_number, row in enumerate(reader, start=2):
                try:
                    signal_date = date.fromisoformat(row["signal_date"])
                    order_date = date.fromisoformat(row["order_date"])
                    decision_time = datetime.fromisoformat(row["decision_time"])
                    item = FrozenRank(
                        signal_date=signal_date,
                        order_date=order_date,
                        decision_time=decision_time,
                        sid=row["sid"].upper(),
                        rank=int(row["rank"]),
                        raw_score=Decimal(row["raw_score"]),
                        normalized_score=Decimal(row["normalized_score"]),
                    )
                except (KeyError, ValueError, InvalidOperation) as error:
                    raise WonderTraderContractError(
                        f"invalid signals row {line_number}: {error}"
                    ) from error
                if decision_time.tzinfo is None or decision_time.utcoffset() is None:
                    raise WonderTraderContractError(
                        f"decision_time must be timezone-aware at row {line_number}"
                    )
                if decision_time.date() != signal_date:
                    raise WonderTraderContractError(
                        f"decision_time and signal_date differ at row {line_number}"
                    )
                if order_date <= signal_date:
                    raise WonderTraderContractError(
                        f"order_date must be after signal_date at row {line_number}"
                    )
                if item.rank <= 0:
                    raise WonderTraderContractError(f"rank must be positive at row {line_number}")
                sid_to_wt_code(item.sid)
                grouped.setdefault(signal_date, []).append(item)

        if not grouped:
            raise WonderTraderContractError("signals file contains no rows")
        result: dict[date, tuple[FrozenRank, ...]] = {}
        for signal_date, values in grouped.items():
            ordered = tuple(sorted(values, key=lambda item: item.rank))
            ranks = [item.rank for item in ordered]
            if len(ranks) != len(set(ranks)):
                raise WonderTraderContractError(f"duplicate ranks for signal_date {signal_date}")
            if len({item.order_date for item in ordered}) != 1:
                raise WonderTraderContractError(
                    f"multiple order dates for signal_date {signal_date}"
                )
            result[signal_date] = ordered
        return cls(by_signal_date=result)

    def validate_calendar(self, sessions: Sequence[date]) -> None:
        indexes = {value: index for index, value in enumerate(sessions)}
        for signal_date, ranks in self.by_signal_date.items():
            if signal_date not in indexes:
                raise WonderTraderContractError(
                    f"signal_date is not a trading session: {signal_date}"
                )
            index = indexes[signal_date]
            if index + 1 >= len(sessions):
                raise WonderTraderContractError(f"calendar has no D+1 session after {signal_date}")
            expected = sessions[index + 1]
            actual = ranks[0].order_date
            if actual != expected:
                raise WonderTraderContractError(
                    f"signal {signal_date} must order on next session {expected}, got {actual}"
                )
