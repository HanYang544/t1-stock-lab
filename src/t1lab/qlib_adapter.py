"""Audited adapter from a Qlib provider to PIT research and execution records."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from .domain import Exchange, ExecutionSnapshot, Security


class QlibDependencyError(RuntimeError):
    """Raised when the optional pyqlib dependency is unavailable."""


class QlibDataError(RuntimeError):
    """Raised when the provider violates the expected data contract."""


@dataclass(frozen=True)
class ResearchPriceRecord:
    sid: str
    feature_date: date
    adjusted_open: Optional[Decimal]
    adjusted_close: Optional[Decimal]
    factor: Optional[Decimal]
    volume_lots: Optional[Decimal]
    amount: Optional[Decimal]
    available_at: datetime
    source: str
    version: str
    adjusted_high: Optional[Decimal] = None
    adjusted_low: Optional[Decimal] = None

    @property
    def raw_open(self) -> Optional[Decimal]:
        return restore_raw_price(self.adjusted_open, self.factor)

    @property
    def raw_close(self) -> Optional[Decimal]:
        return restore_raw_price(self.adjusted_close, self.factor)

    @property
    def raw_high(self) -> Optional[Decimal]:
        return restore_raw_price(self.adjusted_high, self.factor)

    @property
    def raw_low(self) -> Optional[Decimal]:
        return restore_raw_price(self.adjusted_low, self.factor)


def decimal_or_none(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    try:
        return Decimal(str(numeric))
    except InvalidOperation:
        return None


def restore_raw_price(
    adjusted_price: Optional[Decimal], factor: Optional[Decimal]
) -> Optional[Decimal]:
    """Restore an unadjusted price using Qlib's adjusted_price / factor contract."""
    if adjusted_price is None or factor is None or factor <= 0:
        return None
    return adjusted_price / factor


def infer_security(sid: str, list_date: date, delist_date: Optional[date]) -> Security:
    normalized = sid.upper()
    if normalized.startswith("SH"):
        exchange = Exchange.SSE
        ticker = normalized[2:]
        board = "STAR" if ticker.startswith("688") else "MAIN"
    elif normalized.startswith("SZ"):
        exchange = Exchange.SZSE
        ticker = normalized[2:]
        board = "CHINEXT" if ticker.startswith(("300", "301")) else "MAIN"
    elif normalized.startswith("BJ"):
        exchange = Exchange.BSE
        ticker = normalized[2:]
        board = "BSE"
    else:
        raise QlibDataError("unsupported China security identifier: {}".format(sid))
    return Security(
        sid=normalized,
        ticker=ticker,
        exchange=exchange,
        board=board,
        list_date=list_date,
        delist_date=delist_date,
        lot_size=100,
    )


def execution_snapshot_from_record(
    sid: str,
    trade_date: date,
    record: Optional[ResearchPriceRecord],
    last_close: Optional[Decimal],
    lot_size: int,
    participation_rate: Decimal,
    volume_share_multiplier: int,
) -> Tuple[ExecutionSnapshot, Optional[Decimal], Optional[str]]:
    """Build a conservative snapshot without guessing historical price limits."""
    raw_open = record.raw_open if record is not None else None
    raw_close = record.raw_close if record is not None else None
    volume = record.volume_lots if record is not None else None
    mark_price = raw_close if raw_close is not None and raw_close > 0 else last_close
    reference = raw_open if raw_open is not None and raw_open > 0 else mark_price

    issue: Optional[str] = None
    if record is None:
        issue = "MISSING_DAILY_BAR"
    elif record.factor is None or record.factor <= 0:
        issue = "MISSING_OR_INVALID_FACTOR"
    elif raw_open is None or raw_close is None or raw_open <= 0 or raw_close <= 0:
        issue = "MISSING_OR_INVALID_PRICE"
    elif volume is None or volume <= 0:
        issue = "ZERO_VOLUME_OR_SUSPENDED"

    if reference is None or reference <= 0:
        reference = Decimal("1")
    if mark_price is None or mark_price <= 0:
        mark_price = reference

    if issue is None and volume is not None:
        maximum = int(volume * volume_share_multiplier * participation_rate)
        maximum = maximum // lot_size * lot_size
        if maximum <= 0:
            issue = "PARTICIPATION_LIMIT_BELOW_ONE_LOT"
    else:
        maximum = 0

    suspended = issue is not None
    snapshot = ExecutionSnapshot(
        sid=sid,
        trade_date=trade_date,
        reference_price=reference,
        close_price=mark_price,
        can_buy=not suspended,
        can_sell=not suspended,
        maximum_fill_quantity=maximum,
        reject_reason=issue or "",
        is_suspended=suspended,
    )
    next_close = raw_close if raw_close is not None and raw_close > 0 else last_close
    return snapshot, next_close, issue


class QlibDailyAdapter:
    """Read historical members and daily fields from an initialized Qlib provider."""

    FIELDS = ("$open", "$high", "$low", "$close", "$volume", "$amount", "$factor")

    def __init__(
        self,
        provider_uri: Path,
        market: str,
        data_version: str,
        timezone_name: str = "Asia/Shanghai",
        available_time: time = time(15, 30),
    ) -> None:
        self.provider_uri = provider_uri.resolve()
        self.market = market
        self.data_version = data_version
        self.timezone = ZoneInfo(timezone_name)
        self.available_time = available_time
        if not (self.provider_uri / "calendars/day.txt").is_file():
            raise QlibDataError(
                "not a Qlib daily provider: {}".format(self.provider_uri)
            )
        try:
            import qlib
            from qlib.constant import REG_CN
            from qlib.data import D
        except ImportError as error:
            raise QlibDependencyError(
                "pyqlib is required for qlib-backtest; install the 'qlib' optional group"
            ) from error
        qlib.init(
            provider_uri=str(self.provider_uri),
            region=REG_CN,
            expression_cache=None,
            dataset_cache=None,
        )
        self._data = D

    def calendar(self, start: date, end: date) -> List[date]:
        values = self._data.calendar(
            start_time=start.isoformat(), end_time=end.isoformat(), freq="day"
        )
        return [value.date() for value in values]

    def members(self, trade_date: date) -> List[str]:
        instruments = self._data.instruments(self.market)
        values = self._data.list_instruments(
            instruments,
            start_time=trade_date.isoformat(),
            end_time=trade_date.isoformat(),
            as_list=True,
        )
        return sorted(str(value).upper() for value in values)

    def security_metadata(self, sids: Iterable[str]) -> Dict[str, Security]:
        requested = {sid.upper() for sid in sids}
        bounds: Dict[str, Tuple[date, date]] = {}
        all_path = self.provider_uri / "instruments/all.txt"
        with all_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                parts = line.strip().split()
                if len(parts) != 3 or parts[0].upper() not in requested:
                    continue
                sid = parts[0].upper()
                start = date.fromisoformat(parts[1])
                end = date.fromisoformat(parts[2])
                if sid in bounds:
                    old_start, old_end = bounds[sid]
                    bounds[sid] = (min(old_start, start), max(old_end, end))
                else:
                    bounds[sid] = (start, end)
        result: Dict[str, Security] = {}
        for sid in sorted(requested):
            if sid not in bounds:
                raise QlibDataError("missing instruments/all.txt metadata for {}".format(sid))
            start, end = bounds[sid]
            result[sid] = infer_security(sid, start, end)
        return result

    def load_records(
        self,
        instruments: Sequence[str],
        start: date,
        end: date,
    ) -> Dict[Tuple[str, date], ResearchPriceRecord]:
        if not instruments:
            return {}
        frame = self._data.features(
            list(instruments),
            list(self.FIELDS),
            start_time=start.isoformat(),
            end_time=end.isoformat(),
            freq="day",
            disk_cache=0,
        )
        records: Dict[Tuple[str, date], ResearchPriceRecord] = {}
        for (sid_value, timestamp), row in frame.iterrows():
            feature_date = timestamp.date()
            sid = str(sid_value).upper()
            records[(sid, feature_date)] = ResearchPriceRecord(
                sid=sid,
                feature_date=feature_date,
                adjusted_open=decimal_or_none(row["$open"]),
                adjusted_high=decimal_or_none(row["$high"]),
                adjusted_low=decimal_or_none(row["$low"]),
                adjusted_close=decimal_or_none(row["$close"]),
                volume_lots=decimal_or_none(row["$volume"]),
                amount=decimal_or_none(row["$amount"]),
                factor=decimal_or_none(row["$factor"]),
                available_at=datetime.combine(
                    feature_date, self.available_time, tzinfo=self.timezone
                ),
                source="qlib-community-daily",
                version=self.data_version,
            )
        return records


def build_execution_snapshots(
    sessions: Sequence[date],
    securities: Mapping[str, Security],
    records: Mapping[Tuple[str, date], ResearchPriceRecord],
    participation_rate: Decimal,
    volume_share_multiplier: int,
) -> Tuple[
    Dict[date, Dict[str, ExecutionSnapshot]],
    List[Dict[str, Any]],
]:
    snapshots: Dict[date, Dict[str, ExecutionSnapshot]] = {}
    quality: List[Dict[str, Any]] = []
    last_closes: Dict[str, Decimal] = {}
    for trade_date in sessions:
        snapshots[trade_date] = {}
        for sid, security in securities.items():
            snapshot, next_close, issue = execution_snapshot_from_record(
                sid,
                trade_date,
                records.get((sid, trade_date)),
                last_closes.get(sid),
                security.lot_size,
                participation_rate,
                volume_share_multiplier,
            )
            snapshots[trade_date][sid] = snapshot
            if next_close is not None:
                last_closes[sid] = next_close
            if issue is not None:
                quality.append(
                    {
                        "issue_type": issue,
                        "feature_date": trade_date.isoformat(),
                        "sid": sid,
                        "severity": "WARNING",
                        "detail": "execution disabled; last valid close used only for valuation",
                    }
                )
    return snapshots, quality
