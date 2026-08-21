"""Generate an isolated WonderTrader CSV backtest workspace."""

import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..domain import Security
from ..qlib_adapter import ResearchPriceRecord
from .contracts import security_to_wt_code


@dataclass(frozen=True)
class WonderTraderWorkspace:
    root: Path
    config_path: Path
    commodity_path: Path
    contract_path: Path
    holiday_path: Path
    session_path: Path
    fee_path: Path
    storage_path: Path


def _write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _commodity_config() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for exchange, name in (("SSE", "上证股票"), ("SZSE", "深证股票")):
        result[exchange] = {
            "STK": {
                "category": 0,
                "covermode": 0,
                "exchg": exchange,
                "holiday": "CHINA",
                "name": name,
                "precision": 2,
                "pricemode": 1,
                "pricetick": 0.01,
                "session": "SD0930",
                "volscale": 1,
                "trademode": 2,
            }
        }
    return result


def _holidays(sessions: Sequence[date]) -> dict[str, Any]:
    session_set = set(sessions)
    cursor = sessions[0]
    end = sessions[-1]
    values = []
    while cursor <= end:
        if cursor.weekday() < 5 and cursor not in session_set:
            values.append(cursor.strftime("%Y%m%d"))
        cursor += timedelta(days=1)
    return {"CHINA": values}


def _write_daily_csv(
    path: Path,
    sid: str,
    sessions: Sequence[date],
    records: Mapping[tuple[str, date], ResearchPriceRecord],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["date", "open", "high", "low", "close", "volume", "turnover"],
        )
        writer.writeheader()
        for trade_date in sessions:
            record = records.get((sid, trade_date))
            if record is None:
                continue
            prices = (record.raw_open, record.raw_high, record.raw_low, record.raw_close)
            if any(value is None or value <= 0 for value in prices):
                continue
            volume = Decimal(0) if record.volume_lots is None else record.volume_lots * 100
            turnover = Decimal(0) if record.amount is None else record.amount
            writer.writerow(
                {
                    "date": trade_date.strftime("%Y/%m/%d"),
                    "open": str(prices[0]),
                    "high": str(prices[1]),
                    "low": str(prices[2]),
                    "close": str(prices[3]),
                    "volume": str(volume),
                    "turnover": str(turnover),
                }
            )


def _write_open_minute_csv(
    path: Path,
    sid: str,
    sessions: Sequence[date],
    records: Mapping[tuple[str, date], ResearchPriceRecord],
) -> None:
    """Write one 09:35 open-price event per session for strict daily replay."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["<Date>", "<Time>", "<Open>", "<High>", "<Low>", "<Close>", "<Volume>"])
        for trade_date in sessions:
            record = records.get((sid, trade_date))
            if record is None or record.raw_open is None or record.raw_open <= 0:
                continue
            if record.volume_lots is None or record.volume_lots <= 0:
                continue
            price = str(record.raw_open)
            event_times = ["09:35:00"]
            for event_time in event_times:
                writer.writerow(
                    [
                        trade_date.strftime("%Y/%m/%d"),
                        event_time,
                        price,
                        price,
                        price,
                        price,
                        str(record.volume_lots * 100 / Decimal(len(event_times))),
                    ]
                )


def prepare_workspace(
    root: Path,
    securities: Mapping[str, Security],
    sessions: Sequence[date],
    records: Mapping[tuple[str, date], ResearchPriceRecord],
    commission_rate: Decimal,
    sell_tax_rate: Decimal,
) -> WonderTraderWorkspace:
    if not sessions:
        raise ValueError("WonderTrader workspace requires at least one session")
    common = root / "common"
    storage = root / "storage"
    csv_storage = storage / "csv"
    common.mkdir(parents=True, exist_ok=True)
    csv_storage.mkdir(parents=True, exist_ok=True)

    commodity_path = common / "stk_comms.json"
    contract_path = common / "stocks.json"
    holiday_path = common / "holidays.json"
    session_path = common / "stk_sessions.json"
    fee_path = common / "fees_stk.json"
    config_path = root / "configbt.json"

    _write_json(commodity_path, _commodity_config())
    contracts: dict[str, dict[str, Any]] = {"SSE": {}, "SZSE": {}}
    for security in securities.values():
        code = security_to_wt_code(security)
        exchange = code.split(".")[0]
        contracts[exchange][security.ticker] = {
            "code": security.ticker,
            "exchg": exchange,
            "name": security.sid,
            "product": "STK",
        }
        _write_daily_csv(csv_storage / f"{code}_d.csv", security.sid, sessions, records)
        _write_open_minute_csv(
            csv_storage / f"{code}_m5.csv", security.sid, sessions, records
        )
        _write_daily_csv(
            csv_storage / f"{exchange}.{security.ticker}_d.csv",
            security.sid,
            sessions,
            records,
        )
    _write_json(contract_path, contracts)
    _write_json(holiday_path, _holidays(sessions))
    stock_session = {
        "name": "股票白盘0930",
        "offset": 0,
        "auction": {"from": 929, "to": 930},
        "sections": [{"from": 930, "to": 1130}, {"from": 1300, "to": 1500}],
    }
    trading_session = {
        "name": "全市场回测",
        "offset": 300,
        "auction": {"from": 2059, "to": 2100},
        "sections": [
            {"from": 2100, "to": 230},
            {"from": 900, "to": 1130},
            {"from": 1300, "to": 1515},
        ],
    }
    _write_json(
        session_path, {"SD0930": stock_session, "TRADING": trading_session}
    )
    fee = float(commission_rate)
    sell_fee = float(commission_rate + sell_tax_rate)
    _write_json(
        fee_path,
        {
            "SSE.STK": {"open": fee, "close": sell_fee, "closetoday": 0.0, "byvolume": False},
            "SZSE.STK": {"open": fee, "close": sell_fee, "closetoday": 0.0, "byvolume": False},
        },
    )
    _write_json(
        config_path,
        {
            "env": {"mocker": "sel"},
            "replayer": {
                "basefiles": {
                    "commodity": str(commodity_path.resolve()),
                    "contract": str(contract_path.resolve()),
                    "holiday": str(holiday_path.resolve()),
                    "session": str(session_path.resolve()),
                },
                "fees": str(fee_path.resolve()),
                "mode": "csv",
                "path": str(storage.resolve()) + "/",
            },
        },
    )
    return WonderTraderWorkspace(
        root=root,
        config_path=config_path,
        commodity_path=commodity_path,
        contract_path=contract_path,
        holiday_path=holiday_path,
        session_path=session_path,
        fee_path=fee_path,
        storage_path=storage,
    )
