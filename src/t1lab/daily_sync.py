"""BaoStock history/incremental ingestion; publish only complete validated batches."""

from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import uuid4

from .baostock_adapter import DailySource
from .daily_data import (
    DAILY_FIELDS, SHANGHAI, DailyDataError, DailyPriceRecord, DailySyncConfig,
    aware, digest, parse_daily,
)
from .daily_store import DailyStore, dataset_hash


def _day_range(start: date, end: date) -> List[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def sync_daily(source: DailySource, store: DailyStore, config: DailySyncConfig,
               end_date: Optional[date] = None, full_refresh: bool = False,
               clock: Callable[[], datetime] = lambda: datetime.now(SHANGHAI),
               progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    started = aware(clock())
    eligible = config.completed_through(started)
    requested_end = end_date or eligible
    if requested_end > eligible or requested_end < config.start_date:
        raise DailyDataError("end date is outside the configured completed daily window")
    store.initialize()
    parent = store.latest_id()
    old_manifest = {} if parent is None else store.manifest(parent)
    if parent and old_manifest["identity"] != config.identity():
        raise DailyDataError("dataset symbols/start/availability changed; use a separate store")
    if parent and requested_end < date.fromisoformat(old_manifest["end_date"]):
        raise DailyDataError("cannot shrink an existing snapshot; use a separate store")
    if parent and not store.audit(parent)["ok"]:
        raise DailyDataError("existing snapshot failed integrity audit")
    run_id = "baostock-" + started.strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:12]
    raw: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []

    def query(method: str, **params: str) -> Tuple[List[Dict[str, str]], datetime]:
        rows = source.query(method, **params)
        observed = aware(clock())
        raw.append({"method": method, "params": params, "received_at": observed.isoformat(),
                    "rows": rows})
        return rows, observed

    try:
        calendar, _ = query("query_trade_dates", start_date=config.start_date.isoformat(),
                            end_date=(requested_end + timedelta(days=14)).isoformat())
        day_flags: Dict[date, str] = {}
        for row in calendar:
            day = date.fromisoformat(row["calendar_date"])
            if day in day_flags or row["is_trading_day"] not in ("0", "1"):
                raise DailyDataError("duplicate/unknown trading calendar entry")
            if not config.start_date <= day <= requested_end + timedelta(days=14):
                raise DailyDataError("calendar row outside requested interval")
            day_flags[day] = row["is_trading_day"]
        if any(day not in day_flags for day in _day_range(config.start_date, requested_end)):
            raise DailyDataError("source returned an incomplete trading calendar")
        sessions = sorted(day for day, flag in day_flags.items() if flag == "1" and day <= requested_end)
        if not sessions:
            raise DailyDataError("no completed trading sessions in the requested interval")
        effective_end = sessions[-1]
        calendar = sorted(calendar, key=lambda row: row["calendar_date"])
        if not any(day > effective_end and flag == "1" for day, flag in day_flags.items()):
            issues.append({"severity": "warning", "type": "next_session_unavailable"})
        refresh_start = config.start_date
        if parent and not full_refresh:
            old_end = date.fromisoformat(old_manifest["end_date"])
            past_sessions = [day for day in sessions if day <= old_end]
            refresh_start = past_sessions[max(0, len(past_sessions) - config.overlap_sessions)]
        old_records = {} if parent is None else {
            (r.sid, r.trade_date): r for r in store.records(parent)
        }
        merged = {key: record for key, record in old_records.items() if key[1] < refresh_start}
        securities = []
        coverage = []
        new_count = revised_count = unchanged_count = 0
        for index, code in enumerate(config.symbols):
            if progress:
                progress("{}/{} {} {}..{}".format(index + 1, len(config.symbols), code,
                                                refresh_start, effective_end))
            metadata, _ = query("query_stock_basic", code=code)
            if len(metadata) != 1 or metadata[0].get("code") != code or metadata[0].get("type") != "1":
                raise DailyDataError("missing/ambiguous A-share metadata: " + code)
            security = metadata[0]
            listed = date.fromisoformat(security["ipoDate"])
            # outDate is the removal date, exclusive for coverage. Current status is NOT
            # used as historical trade status or historical universe membership.
            removed = date.fromisoformat(security["outDate"]) if security.get("outDate") else None
            securities.append(security)
            expected = {day for day in sessions if day >= listed and (removed is None or day < removed)}
            rows, observed = query(
                "query_history_k_data_plus", code=code, fields=DAILY_FIELDS,
                start_date=refresh_start.isoformat(), end_date=effective_end.isoformat(),
                frequency="d", adjustflag="3",
            )
            seen = set()
            for row in rows:
                record = parse_daily(row, config, observed, run_id)
                key = (record.sid, record.trade_date)
                if row["code"] != code or not refresh_start <= record.trade_date <= effective_end:
                    raise DailyDataError("source returned an unrequested symbol/date")
                if record.trade_date not in expected:
                    raise DailyDataError("bar outside trading calendar/listing interval")
                if key in seen:
                    raise DailyDataError("duplicate daily bar: " + str(key))
                seen.add(key)
                previous = old_records.get(key)
                if previous is not None:
                    before, after = previous.to_dict(), record.to_dict()
                    for field in ("ingested_at", "source_run"):
                        before.pop(field)
                        after.pop(field)
                    if before == after:
                        record = previous
                        unchanged_count += 1
                    else:
                        revised_count += 1
                else:
                    new_count += 1
                merged[key] = record
            sid = code.replace(".", "").upper()
            actual = {day for (record_sid, day) in merged if record_sid == sid}
            missing = sorted(expected - actual)
            unexpected = sorted(actual - expected)
            coverage.append({"sid": sid, "expected_rows": len(expected), "actual_rows": len(actual),
                             "missing_dates": [day.isoformat() for day in missing],
                             "unexpected_dates": [day.isoformat() for day in unexpected]})
            if missing or unexpected:
                issues.append({"severity": "error", "type": "coverage", **coverage[-1]})
        if any(issue["severity"] == "error" for issue in issues):
            raise DailyDataError("daily coverage check failed; see failed attempt " + run_id)
        records: List[DailyPriceRecord] = [merged[key] for key in sorted(merged)]
        if not records:
            raise DailyDataError("dataset contains no daily records")
        for record in records:
            if not record.is_suspended and record.volume == 0:
                issues.append({"severity": "warning", "type": "zero_volume_trading_row",
                               "sid": record.sid, "date": record.trade_date.isoformat()})
        issues.extend([
            {"severity": "limitation", "type": "historical_availability_assumed",
             "detail": "source has no historical publish/revision timestamp"},
            {"severity": "limitation", "type": "execution_data_missing",
             "detail": "no minute bars, price limits, corporate action ledger or historical universe"},
        ])
        manifest = {
            "snapshot_id": run_id, "parent_snapshot": parent, "identity": config.identity(),
            "source": "baostock", "sdk_version": source.version,
            "started_at": started.isoformat(), "completed_at": aware(clock()).isoformat(),
            "requested_end_date": requested_end.isoformat(), "end_date": effective_end.isoformat(),
            "refresh_start": refresh_start.isoformat(), "full_refresh": full_refresh,
            "overlap_sessions": config.overlap_sessions, "row_count": len(records),
            "session_count": len(sessions), "symbol_count": len(config.symbols),
            "new_rows": new_count, "revised_rows": revised_count, "unchanged_fetched_rows": unchanged_count,
            "suspended_rows": sum(r.is_suspended for r in records),
            "units": {"prices": "CNY/share", "volume": "shares", "amount": "CNY",
                      "turnover_pct": "percent", "change_pct": "percent"},
            "coverage": coverage, "issues": issues,
            "data_sha256": dataset_hash(config.identity(), records, calendar, securities),
            "raw_sha256": [digest(response) for response in raw],
        }
        store.publish(manifest, records, calendar, securities, raw)
        return manifest
    except Exception as exc:
        store.record_attempt(run_id, "failed", {
            "snapshot_id": run_id, "parent_snapshot": parent, "started_at": started.isoformat(),
            "error": "{}: {}".format(type(exc).__name__, exc), "issues": issues,
            "identity": config.identity(), "requested_end_date": requested_end.isoformat(),
        }, raw)
        raise
