"""Transactional, immutable daily snapshots and an offline point-in-time reader."""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

from .calendar import InMemoryTradingCalendar
from .daily_data import DailyDataError, DailyPriceRecord, canonical_json, digest, symbol_code


def dataset_hash(identity: Dict[str, Any], records: Sequence[DailyPriceRecord],
                 calendar: List[Dict[str, str]], securities: List[Dict[str, str]]) -> str:
    return digest({"identity": identity, "bars": [r.to_dict() for r in records],
                   "calendar": calendar, "securities": securities})


class DailyStore:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()

    def _connect(self, write: bool = False) -> sqlite3.Connection:
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.path), timeout=30)
        else:
            connection = sqlite3.connect("file:" + quote(str(self.path)) + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        with closing(self._connect(write=True)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, report TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS raw_responses (
                    attempt_id TEXT NOT NULL REFERENCES attempts(id), sequence INTEGER NOT NULL,
                    payload TEXT NOT NULL, sha256 TEXT NOT NULL,
                    PRIMARY KEY (attempt_id, sequence)
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                    manifest TEXT NOT NULL, calendar TEXT NOT NULL, securities TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bars (
                    snapshot_id TEXT NOT NULL REFERENCES snapshots(id), sid TEXT NOT NULL,
                    trade_date TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (snapshot_id, sid, trade_date)
                );
            """)

    def latest_id(self) -> Optional[str]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT id FROM snapshots ORDER BY sequence DESC LIMIT 1").fetchone()
            return None if row is None else str(row["id"])

    def latest_attempt(self) -> Optional[Dict[str, Any]]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT status, report FROM attempts ORDER BY rowid DESC LIMIT 1").fetchone()
            return None if row is None else {"status": row["status"], "report": json.loads(row["report"])}

    def _snapshot(self, snapshot_id: Optional[str]) -> Dict[str, Any]:
        selected = snapshot_id or self.latest_id()
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM snapshots WHERE id = ?", (selected,)).fetchone()
            if row is None:
                raise DailyDataError("no published snapshot: " + str(selected))
            return dict(row)

    def manifest(self, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        result: Dict[str, Any] = json.loads(self._snapshot(snapshot_id)["manifest"])
        return result

    def records(self, snapshot_id: str) -> List[DailyPriceRecord]:
        self._snapshot(snapshot_id)
        with closing(self._connect()) as db:
            return [DailyPriceRecord.from_dict(json.loads(row["payload"])) for row in db.execute(
                "SELECT payload FROM bars WHERE snapshot_id = ? ORDER BY sid, trade_date",
                (snapshot_id,),
            )]

    def read_bars(self, snapshot_id: str, decision_time: datetime,
                  availability: str = "observed", symbols: Optional[Sequence[str]] = None,
                  start_date: Optional[date] = None,
                  end_date: Optional[date] = None) -> List[DailyPriceRecord]:
        # Validate the cutoff even for an empty dataset/filter.
        from .daily_data import aware

        aware(decision_time)
        if availability not in ("observed", "historical_assumption"):
            raise DailyDataError("invalid availability mode")
        manifest = self.manifest(snapshot_id)
        if (availability == "observed" and
                datetime.fromisoformat(manifest["completed_at"]) > decision_time):
            # A snapshot under construction was not yet available to a strategy.
            # Choose an older snapshot explicitly rather than rolling back silently.
            return []
        selected = None if symbols is None else {
            symbol_code(s).replace(".", "").upper() for s in symbols
        }
        return [r for r in self.records(snapshot_id)
                if (selected is None or r.sid in selected)
                and (start_date is None or r.trade_date >= start_date)
                and (end_date is None or r.trade_date <= end_date)
                and r.visible_at(decision_time, availability)]

    def calendar(self, snapshot_id: str) -> InMemoryTradingCalendar:
        rows = json.loads(self._snapshot(snapshot_id)["calendar"])
        return InMemoryTradingCalendar(
            tuple(date.fromisoformat(r["calendar_date"]) for r in rows if r["is_trading_day"] == "1")
        )

    def record_attempt(self, run_id: str, status: str, report: Dict[str, Any],
                       raw: List[Dict[str, Any]]) -> None:
        with closing(self._connect(write=True)) as db, db:
            self._insert_attempt(db, run_id, status, report, raw)

    @staticmethod
    def _insert_attempt(db: sqlite3.Connection, run_id: str, status: str,
                        report: Dict[str, Any], raw: List[Dict[str, Any]]) -> None:
        db.execute("INSERT INTO attempts VALUES (?, ?, ?)", (run_id, status, canonical_json(report)))
        db.executemany("INSERT INTO raw_responses VALUES (?, ?, ?, ?)",
                       [(run_id, i, canonical_json(response), digest(response))
                        for i, response in enumerate(raw)])

    def publish(self, manifest: Dict[str, Any], records: List[DailyPriceRecord],
                calendar: List[Dict[str, str]], securities: List[Dict[str, str]],
                raw: List[Dict[str, Any]]) -> None:
        with closing(self._connect(write=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("SELECT id FROM snapshots ORDER BY sequence DESC LIMIT 1").fetchone()
            if (None if latest is None else latest["id"]) != manifest["parent_snapshot"]:
                raise DailyDataError("another sync published first; retry from the new snapshot")
            run_id = manifest["snapshot_id"]
            self._insert_attempt(db, run_id, "published", manifest, raw)
            db.execute("INSERT INTO snapshots(id, manifest, calendar, securities) VALUES (?, ?, ?, ?)",
                       (run_id, canonical_json(manifest), canonical_json(calendar),
                        canonical_json(securities)))
            db.executemany("INSERT INTO bars VALUES (?, ?, ?, ?)",
                           [(run_id, r.sid, r.trade_date.isoformat(), canonical_json(r.to_dict()))
                            for r in records])

    def audit(self, snapshot_id: Optional[str] = None) -> Dict[str, Any]:
        snapshot = self._snapshot(snapshot_id)
        manifest = json.loads(snapshot["manifest"])
        records = self.records(snapshot["id"])
        errors = []
        actual_hash = dataset_hash(manifest["identity"], records,
                                   json.loads(snapshot["calendar"]), json.loads(snapshot["securities"]))
        if actual_hash != manifest["data_sha256"]:
            errors.append("normalized dataset hash mismatch")
        if len(records) != manifest["row_count"]:
            errors.append("row count mismatch")
        # Inherited rows continue to point at the original successful raw response.
        origins = sorted({snapshot["id"]} | {r.source_run for r in records})
        with closing(self._connect()) as db:
            integrity = [row[0] for row in db.execute("PRAGMA integrity_check")]
            if integrity != ["ok"]:
                errors.append("SQLite integrity: " + str(integrity))
            if list(db.execute("PRAGMA foreign_key_check")):
                errors.append("SQLite foreign key violation")
            for origin in origins:
                attempt = db.execute("SELECT status, report FROM attempts WHERE id = ?", (origin,)).fetchone()
                if attempt is None or attempt["status"] != "published":
                    errors.append("missing published source attempt: " + origin)
                    continue
                raw = list(db.execute("SELECT payload, sha256 FROM raw_responses WHERE attempt_id = ? "
                                      "ORDER BY sequence", (origin,)))
                expected = json.loads(attempt["report"])["raw_sha256"]
                actual = [digest(json.loads(row["payload"])) for row in raw]
                if actual != expected or actual != [row["sha256"] for row in raw]:
                    errors.append("raw response hash mismatch: " + origin)
        return {"snapshot_id": snapshot["id"], "ok": not errors, "errors": errors,
                "row_count": len(records), "data_sha256": actual_hash, "manifest": manifest}
