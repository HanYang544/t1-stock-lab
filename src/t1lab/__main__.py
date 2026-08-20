"""Command-line entry point."""

import argparse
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
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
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


if __name__ == "__main__":
    raise SystemExit(main())
