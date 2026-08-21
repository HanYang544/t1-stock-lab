"""Build a deterministic WonderTrader futures CTA workspace."""

import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

BAR_SCHEMA = ["date", "time", "open", "high", "low", "close", "volume"]


@dataclass(frozen=True)
class CtaWorkspace:
    root: Path
    config_path: Path
    storage_path: Path
    bars: Sequence[Mapping[str, Any]]
    sessions: Sequence[date]


def business_sessions(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError("CTA end_date must not precede start_date")
    sessions: list[date] = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < 5:
            sessions.append(cursor)
        cursor += timedelta(days=1)
    if len(sessions) < 2:
        raise ValueError("CTA demo requires at least two business sessions")
    return sessions


def _write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _quantize(value: Decimal, tick: Decimal) -> Decimal:
    return (value / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick


def synthetic_hot_bars(
    sessions: Sequence[date], price_tick: Decimal
) -> list[dict[str, Any]]:
    """Create trend reversals within sessions so long, short and T+0 are testable."""
    times = [935, 940, 945, 950, 955, 1000, 1005, 1010, 1015, 1020, 1025, 1030]
    slopes = (
        [Decimal(4)] * 6
        + [Decimal(-8)] * 6
        + [Decimal(6)] * 12
        + [Decimal(3)] * 24
        + [Decimal(-7)] * 12
        + [Decimal(-3)] * 12
        + [Decimal(8)] * 12
        + [Decimal(-5)] * 12
    )
    rows: list[dict[str, Any]] = []
    previous = Decimal(3500)
    for index, (trade_date, bar_time) in enumerate(
        item for session in sessions for item in ((session, value) for value in times)
    ):
        slope = slopes[index % len(slopes)]
        opened = previous
        closed = _quantize(opened + slope, price_tick)
        high = _quantize(max(opened, closed) + Decimal("0.4"), price_tick)
        low = _quantize(min(opened, closed) - Decimal("0.4"), price_tick)
        rows.append(
            {
                "date": trade_date,
                "time": bar_time,
                "open": opened,
                "high": high,
                "low": low,
                "close": closed,
                "volume": 1000 + index,
            }
        )
        previous = closed
    return rows


def _holiday_config(sessions: Sequence[date]) -> dict[str, list[str]]:
    values: list[str] = []
    session_set = set(sessions)
    cursor = sessions[0]
    while cursor <= sessions[-1]:
        if cursor.weekday() < 5 and cursor not in session_set:
            values.append(cursor.strftime("%Y%m%d"))
        cursor += timedelta(days=1)
    return {"CHINA": values}


def _write_bars(path: Path, bars: Sequence[Mapping[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["<Date>", "<Time>", "<Open>", "<High>", "<Low>", "<Close>", "<Volume>"])
        for row in bars:
            writer.writerow(
                [
                    row["date"].strftime("%Y/%m/%d"),
                    "{:02d}:{:02d}:00".format(int(row["time"]) // 100, int(row["time"]) % 100),
                    row["open"],
                    row["high"],
                    row["low"],
                    row["close"],
                    row["volume"],
                ]
            )


def prepare_cta_workspace(root: Path, config: Mapping[str, Any]) -> CtaWorkspace:
    start = date.fromisoformat(str(config["start_date"]))
    end = date.fromisoformat(str(config["end_date"]))
    roll_date = date.fromisoformat(str(config["roll_date"]))
    sessions = business_sessions(start, end)
    if roll_date not in sessions[1:]:
        raise ValueError("roll_date must be a non-first CTA business session")

    price_tick = Decimal(str(config["price_tick"]))
    if price_tick <= 0:
        raise ValueError("price_tick must be positive")
    bars = synthetic_hot_bars(sessions, price_tick)
    common = root / "common"
    storage = root / "storage"
    csv_storage = storage / "csv"
    common.mkdir(parents=True, exist_ok=True)
    csv_storage.mkdir(parents=True, exist_ok=True)

    front = str(config["front_contract"])
    next_contract = str(config["next_contract"])
    multiplier = int(config["contract_multiplier"])
    long_margin = float(Decimal(str(config["long_margin_ratio"])))
    short_margin = float(Decimal(str(config["short_margin_ratio"])))
    commodity = {
        "CFFEX": {
            "IF": {
                "category": 1,
                "covermode": 0,
                "exchg": "CFFEX",
                "holiday": "CHINA",
                "name": "synthetic CSI 300 index future",
                "precision": 1,
                "pricemode": 0,
                "pricetick": float(price_tick),
                "session": "SD0930",
                "volscale": multiplier,
            }
        }
    }
    contracts = {
        "CFFEX": {
            front: {
                "code": front,
                "exchg": "CFFEX",
                "expiredate": str(config["front_expire_date"]).replace("-", ""),
                "longmarginratio": long_margin,
                "maxlimitqty": 20,
                "maxmarketqty": 10,
                "name": "synthetic front IF",
                "opendate": sessions[0].strftime("%Y%m%d"),
                "product": "IF",
                "shortmarginratio": short_margin,
            },
            next_contract: {
                "code": next_contract,
                "exchg": "CFFEX",
                "expiredate": str(config["next_expire_date"]).replace("-", ""),
                "longmarginratio": long_margin,
                "maxlimitqty": 20,
                "maxmarketqty": 10,
                "name": "synthetic next IF",
                "opendate": sessions[0].strftime("%Y%m%d"),
                "product": "IF",
                "shortmarginratio": short_margin,
            },
        }
    }
    first_close = float(bars[0]["close"])
    prior_roll_close = float(
        [row for row in bars if row["date"] < roll_date][-1]["close"]
    )
    hots = {
        "CFFEX": {
            "IF": [
                {
                    "date": int(sessions[0].strftime("%Y%m%d")),
                    "from": "",
                    "newclose": first_close,
                    "oldclose": 0.0,
                    "to": front,
                },
                {
                    "date": int(roll_date.strftime("%Y%m%d")),
                    "from": front,
                    "newclose": prior_roll_close + 6.0,
                    "oldclose": prior_roll_close,
                    "to": next_contract,
                },
            ]
        }
    }
    sessions_json = {
        "SD0930": {
            "auction": {"from": 929, "to": 930},
            "name": "CFFEX day session",
            "offset": 0,
            "sections": [{"from": 930, "to": 1130}, {"from": 1300, "to": 1500}],
        }
    }
    fees = {
        "CFFEX.IF": {
            "byvolume": False,
            "close": float(Decimal(str(config["commission_close"]))),
            "closetoday": float(Decimal(str(config["commission_close_today"]))),
            "open": float(Decimal(str(config["commission_open"]))),
        }
    }

    paths = {
        "commodity": common / "commodities.json",
        "contract": common / "contracts.json",
        "holiday": common / "holidays.json",
        "hot": common / "hots.json",
        "session": common / "sessions.json",
        "fees": common / "fees.json",
    }
    _write_json(paths["commodity"], commodity)
    _write_json(paths["contract"], contracts)
    _write_json(paths["holiday"], _holiday_config(sessions))
    _write_json(paths["hot"], hots)
    _write_json(paths["session"], sessions_json)
    _write_json(paths["fees"], fees)
    _write_bars(csv_storage / "CFFEX.IF.HOT_m5.csv", bars)

    config_path = root / "configbt.json"
    _write_json(
        config_path,
        {
            "env": {"mocker": "cta"},
            "replayer": {
                "basefiles": {
                    "commodity": str(paths["commodity"].resolve()),
                    "contract": str(paths["contract"].resolve()),
                    "holiday": str(paths["holiday"].resolve()),
                    "hot": str(paths["hot"].resolve()),
                    "session": str(paths["session"].resolve()),
                },
                "fees": str(paths["fees"].resolve()),
                "mode": "csv",
                "path": str(storage.resolve()) + "/",
            },
        },
    )
    return CtaWorkspace(root, config_path, storage, bars, sessions)
