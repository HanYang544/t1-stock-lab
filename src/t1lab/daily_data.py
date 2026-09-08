"""Daily research data contracts; deliberately not an execution snapshot."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Mapping, Optional, Tuple

SHANGHAI = timezone(timedelta(hours=8))
DAILY_FIELDS = (
    "date,code,open,high,low,close,preclose,volume,amount,adjustflag,"
    "turn,tradestatus,pctChg,isST"
)
SCHEMA_VERSION = "baostock-daily-v1"


class DailyDataError(ValueError):
    """An incomplete or invalid dataset must not become the active snapshot."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def symbol_code(symbol: str) -> str:
    match = re.fullmatch(r"(sh|sz)\.?([0-9]{6})", symbol.lower())
    if match is None:
        raise DailyDataError("use Shanghai/Shenzhen codes, e.g. sh.600000 or SH600000")
    exchange, code = match.groups()
    if not ((exchange == "sh" and code.startswith(("60", "68"))) or
            (exchange == "sz" and code.startswith(("00", "30")))):
        raise DailyDataError("only Shanghai/Shenzhen A shares are supported: " + symbol)
    return exchange + "." + code


def aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise DailyDataError("timestamps must include a timezone")
    return value.astimezone(SHANGHAI)


@dataclass(frozen=True)
class DailySyncConfig:
    symbols: Tuple[str, ...]
    start_date: date
    available_time: time = time(18)
    overlap_sessions: int = 5
    timeout_seconds: float = 30
    retries: int = 2

    def __post_init__(self) -> None:
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise DailyDataError("symbols must be nonempty and unique")
        if any(symbol_code(s) != s for s in self.symbols):
            raise DailyDataError("config symbols must be canonical")
        if self.available_time.tzinfo is not None or self.available_time < time(15):
            raise DailyDataError("available_time must be a local time at/after 15:00")
        if self.overlap_sessions < 1 or not 0 < self.timeout_seconds <= 300:
            raise DailyDataError("invalid overlap_sessions or timeout_seconds")
        if not 0 <= self.retries <= 5:
            raise DailyDataError("retries must be between 0 and 5")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DailySyncConfig":
        allowed = {"symbols", "start_date", "available_time", "overlap_sessions",
                   "timeout_seconds", "retries"}
        if set(data) - allowed:
            raise DailyDataError("unknown config keys: " + str(sorted(set(data) - allowed)))
        return cls(
            symbols=tuple(sorted(symbol_code(s) for s in data["symbols"])),
            start_date=date.fromisoformat(data["start_date"]),
            available_time=time.fromisoformat(data.get("available_time", "18:00:00")),
            overlap_sessions=int(data.get("overlap_sessions", 5)),
            timeout_seconds=float(data.get("timeout_seconds", 30)),
            retries=int(data.get("retries", 2)),
        )

    def identity(self) -> Dict[str, Any]:
        return {"schema": SCHEMA_VERSION, "symbols": list(self.symbols),
                "start_date": self.start_date.isoformat(),
                "available_time": self.available_time.isoformat(), "adjustflag": "3"}

    def completed_through(self, now: datetime) -> date:
        local = aware(now)
        return local.date() if local.time() >= self.available_time else (
            local.date() - timedelta(days=1)
        )


def number(value: str, field: str) -> Optional[Decimal]:
    if value == "":
        return None
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise DailyDataError("invalid decimal for " + field) from exc
    if not result.is_finite():
        raise DailyDataError("non-finite decimal for " + field)
    return result


@dataclass(frozen=True)
class DailyPriceRecord:
    sid: str
    trade_date: date
    open: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    close: Optional[Decimal]
    previous_close: Optional[Decimal]
    volume: Optional[int]
    amount: Optional[Decimal]
    turnover_pct: Optional[Decimal]
    change_pct: Optional[Decimal]
    is_suspended: bool
    is_st: bool
    event_time: datetime
    available_at: datetime
    ingested_at: datetime
    source: str
    source_run: str
    # Unknown execution constraints are never inferred from OHLC or ST alone.
    upper_limit: Optional[Decimal] = None
    lower_limit: Optional[Decimal] = None

    def to_dict(self) -> Dict[str, Any]:
        return {key: (str(value) if isinstance(value, Decimal) else
                      value.isoformat() if isinstance(value, (date, datetime)) else value)
                for key, value in asdict(self).items()}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DailyPriceRecord":
        values = dict(data)
        for name in ("open", "high", "low", "close", "previous_close", "amount",
                     "turnover_pct", "change_pct", "upper_limit", "lower_limit"):
            values[name] = None if values[name] is None else Decimal(values[name])
        values["trade_date"] = date.fromisoformat(values["trade_date"])
        for name in ("event_time", "available_at", "ingested_at"):
            values[name] = datetime.fromisoformat(values[name])
        return cls(**values)

    def visible_at(self, decision_time: datetime, availability: str = "observed") -> bool:
        decision = aware(decision_time)
        if availability not in ("observed", "historical_assumption"):
            raise DailyDataError("availability must be observed or historical_assumption")
        cutoff = (max(self.available_at, self.ingested_at) if availability == "observed"
                  else self.available_at)
        return cutoff <= decision


def parse_daily(row: Mapping[str, str], config: DailySyncConfig,
                ingested_at: datetime, source_run: str) -> DailyPriceRecord:
    missing = set(DAILY_FIELDS.split(",")) - set(row)
    if missing:
        raise DailyDataError("missing daily fields: " + str(sorted(missing)))
    code = symbol_code(row["code"])
    if row["adjustflag"] != "3":
        raise DailyDataError("only unadjusted daily prices (adjustflag=3) are accepted")
    if row["tradestatus"] not in ("0", "1") or row["isST"] not in ("0", "1"):
        raise DailyDataError("unknown tradestatus/isST: " + code + " " + row["date"])
    day = date.fromisoformat(row["date"])
    values = {f: number(row[f], f) for f in
              ("open", "high", "low", "close", "preclose", "volume", "amount", "turn", "pctChg")}
    for key in ("open", "high", "low", "close", "preclose", "volume", "amount", "turn"):
        value = values[key]
        if value is not None and value < 0:
            raise DailyDataError("negative " + key)
    volume = values["volume"]
    if volume is not None and volume != volume.to_integral_value():
        raise DailyDataError("volume must be integer shares")
    suspended = row["tradestatus"] == "0"
    if not suspended:
        prices = [values[k] for k in ("open", "high", "low", "close", "preclose")]
        if any(value is None or value <= 0 for value in prices):
            raise DailyDataError("trading row requires positive prices")
        if volume is None or values["amount"] is None:
            raise DailyDataError("trading row requires volume and amount")
    elif (volume or 0) != 0 or (values["amount"] or 0) != 0:
        raise DailyDataError("suspended row has nonzero volume/amount")
    o, h, low, c = (values[k] for k in ("open", "high", "low", "close"))
    if all(v is not None and v > 0 for v in (o, h, low, c)):
        assert o is not None and h is not None and low is not None and c is not None
        if not low <= min(o, c) <= max(o, c) <= h:
            raise DailyDataError("inconsistent OHLC range")
        amount = values["amount"]
        if volume is not None and volume > 0 and amount is not None:
            vwap = amount / volume
            if not low - Decimal("0.01") <= vwap <= h + Decimal("0.01"):
                raise DailyDataError("amount/volume outside OHLC; check source values and units")
    if volume == 0 and values["amount"] not in (None, Decimal(0)):
        raise DailyDataError("zero volume with nonzero amount")
    return DailyPriceRecord(
        sid=code.replace(".", "").upper(), trade_date=day,
        open=o, high=h, low=low, close=c, previous_close=values["preclose"],
        volume=None if volume is None else int(volume), amount=values["amount"],
        turnover_pct=values["turn"], change_pct=values["pctChg"],
        is_suspended=suspended, is_st=row["isST"] == "1",
        event_time=datetime.combine(day, time(15), SHANGHAI),
        available_at=datetime.combine(day, config.available_time, SHANGHAI),
        ingested_at=aware(ingested_at), source="baostock", source_run=source_run,
    )
