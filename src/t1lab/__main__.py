"""Command-line entry point."""

import argparse
import csv
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Sequence

from .demo import run_demo
from .real_backtest import run_qlib_backtest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="t1lab")
    subparsers = parser.add_subparsers(dest="command", required=True)
    demo = subparsers.add_parser("demo", help="run the deterministic synthetic demo")
    demo.add_argument("--config", type=Path, required=True)
    demo.add_argument("--output", type=Path, required=True)
    qlib_backtest = subparsers.add_parser(
        "qlib-backtest", help="run a strict T+1 backtest on a Qlib China provider"
    )
    qlib_backtest.add_argument("--config", type=Path, required=True)
    qlib_backtest.add_argument("--output", type=Path, required=True)
    qlib_backtest.add_argument(
        "--provider-uri", type=Path, help="override provider_uri from config"
    )
    sync = subparsers.add_parser("baostock-sync", help="download/update a validated daily snapshot")
    sync.add_argument("--config", type=Path, required=True)
    sync.add_argument("--store", type=Path, required=True)
    sync.add_argument("--end", type=date.fromisoformat, help="default: latest completed daily window")
    sync.add_argument("--full-refresh", action="store_true", help="recheck all historical rows")
    sync.add_argument("--report", type=Path, help="also write successful manifest as JSON")
    inspect = subparsers.add_parser("daily-inspect", help="audit local data and show coverage")
    inspect.add_argument("--store", type=Path, required=True)
    inspect.add_argument("--snapshot", help="default: latest published snapshot")
    export = subparsers.add_parser("daily-export", help="read local daily data with a PIT cutoff")
    export.add_argument("--store", type=Path, required=True)
    export.add_argument("--snapshot", help="default: latest published snapshot; pin for reproducibility")
    export.add_argument("--as-of", type=datetime.fromisoformat, required=True)
    export.add_argument("--availability", choices=("observed", "historical_assumption"), default="observed")
    export.add_argument("--symbols", nargs="+")
    export.add_argument("--start", type=date.fromisoformat)
    export.add_argument("--end", type=date.fromisoformat)
    export.add_argument("--output", type=Path, required=True)
    orders_demo = subparsers.add_parser("orders-demo", help="validate order reservation and independent account replay")
    orders_demo.add_argument("--output", type=Path, required=True)
    orders_demo.add_argument("--calendar-store", type=Path)
    orders_demo.add_argument("--calendar-snapshot")
    journal_audit = subparsers.add_parser("account-audit", help="independently reconstruct an order journal")
    journal_audit.add_argument("--journal", type=Path, required=True)
    journal_audit.add_argument("--as-of", type=date.fromisoformat, required=True)
    journal_audit.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in ("orders-demo", "account-audit"):
        try:
            if args.command == "orders-demo":
                from .order_demo import run_order_demo

                report = run_order_demo(args.output, args.calendar_store, args.calendar_snapshot)
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0
            from .journal_audit import reconstruct_journal

            report = reconstruct_journal(json.loads(args.journal.read_text(encoding="utf-8")), args.as_of)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"ok": report["ok"], "events": report["event_count"],
                              "output": str(args.output.resolve())}, ensure_ascii=False))
            return 0 if report["ok"] else 1
        except (ValueError, OSError, KeyError, sqlite3.Error) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
    if args.command in ("baostock-sync", "daily-inspect", "daily-export"):
        try:
            return _daily_command(args)
        except (ValueError, OSError, sqlite3.Error, KeyError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
    if args.command == "demo":
        result, manifest = run_demo(args.config, args.output)
        print("run_id={}".format(manifest["run_id"]))
        print("output={}".format(args.output.resolve()))
        print("final_total_asset={}".format(result.account.total_asset))
        return 0
    if args.command == "qlib-backtest":
        result, manifest = run_qlib_backtest(
            args.config, args.output, args.provider_uri
        )
        print("run_id={}".format(manifest["run_id"]))
        print("output={}".format(args.output.resolve()))
        print("final_total_asset={}".format(result.account.total_asset))
        return 0
    raise AssertionError("unreachable command")


def _daily_command(args: argparse.Namespace) -> int:
    from dataclasses import fields

    from .artifacts import load_config
    from .baostock_adapter import BaoStockSource
    from .daily_data import DailyDataError, DailyPriceRecord, DailySyncConfig
    from .daily_store import DailyStore
    from .daily_sync import sync_daily

    store = DailyStore(args.store)
    if args.command == "baostock-sync":
        config = DailySyncConfig.from_dict(load_config(args.config))
        with BaoStockSource(config.timeout_seconds, config.retries) as source:
            result = sync_daily(source, store, config, args.end, args.full_refresh,
                                progress=lambda message: print(message, file=sys.stderr, flush=True))
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif args.command == "daily-inspect":
        result = (store.audit(args.snapshot) if args.snapshot or store.latest_id() else
                  {"ok": False, "errors": ["no published snapshot"]})
        result["latest_attempt"] = store.latest_attempt()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1
    else:
        snapshot_id = args.snapshot or store.latest_id()
        if snapshot_id is None:
            raise DailyDataError("no published snapshot")
        if not store.audit(snapshot_id)["ok"]:
            raise DailyDataError("snapshot integrity check failed")
        records = store.read_bars(snapshot_id, args.as_of, args.availability,
                                  args.symbols, args.start, args.end)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=[field.name for field in fields(DailyPriceRecord)])
            writer.writeheader()
            writer.writerows(record.to_dict() for record in records)
        result = {"snapshot_id": snapshot_id, "row_count": len(records),
                  "availability": args.availability, "as_of": args.as_of.isoformat(),
                  "output": str(args.output.resolve())}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
