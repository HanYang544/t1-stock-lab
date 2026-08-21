"""Command-line entry point."""

import argparse
from decimal import Decimal
from pathlib import Path
from typing import Optional, Sequence

from .comparison import compare_backtests
from .demo import run_demo
from .qlib_runner import run_qlib_backtest
from .strategies import build_builtin_registry
from .wondertrader import run_cta_demo, run_wondertrader_replay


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
    qlib_backtest.add_argument(
        "--strategy",
        help="override the registered strategy type selected by the config",
    )
    wondertrader = subparsers.add_parser(
        "wondertrader-replay",
        help="replay frozen T1Lab rankings with WonderTrader's native SEL engine",
    )
    wondertrader.add_argument("--config", type=Path, required=True)
    wondertrader.add_argument("--signals", type=Path, required=True)
    wondertrader.add_argument("--output", type=Path, required=True)
    wondertrader.add_argument(
        "--provider-uri", type=Path, help="override provider_uri from config"
    )
    cta_demo = subparsers.add_parser(
        "cta-demo",
        help="run a synthetic long/short futures CTA with WonderTrader ET_CTA",
    )
    cta_demo.add_argument("--config", type=Path, required=True)
    cta_demo.add_argument("--output", type=Path, required=True)
    subparsers.add_parser("strategies", help="list registered strategy choices")
    compare = subparsers.add_parser(
        "compare", help="compare two completed backtest artifact directories"
    )
    compare.add_argument("--left", type=Path, required=True)
    compare.add_argument("--right", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--left-label", required=True)
    compare.add_argument("--right-label", required=True)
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
            args.config,
            args.output,
            args.provider_uri,
            strategy_override=args.strategy,
        )
        print("run_id={}".format(manifest["run_id"]))
        print("output={}".format(args.output.resolve()))
        print("final_total_asset={}".format(result.account.total_asset))
        return 0
    if args.command == "strategies":
        for descriptor in build_builtin_registry().descriptors():
            aliases = (
                " aliases={}".format(",".join(descriptor.aliases))
                if descriptor.aliases
                else ""
            )
            print(
                "{}\t{}\t{}{}".format(
                    descriptor.strategy_id,
                    descriptor.display_name,
                    descriptor.description,
                    aliases,
                )
            )
        return 0
    if args.command == "wondertrader-replay":
        wt_result, wt_manifest = run_wondertrader_replay(
            args.config,
            args.signals,
            args.output,
            args.provider_uri,
        )
        print("run_id={}".format(wt_manifest["run_id"]))
        print("output={}".format(args.output.resolve()))
        print("final_total_asset={}".format(wt_result.final_total_asset))
        print("native_trade_count={}".format(wt_result.trade_count))
        return 0
    if args.command == "cta-demo":
        cta_result, cta_manifest = run_cta_demo(args.config, args.output)
        print("run_id={}".format(cta_manifest["run_id"]))
        print("output={}".format(args.output.resolve()))
        print("final_total_asset={}".format(cta_result.final_total_asset))
        print("native_trade_count={}".format(cta_result.trade_count))
        print("same_day_close_count={}".format(cta_result.same_day_close_count))
        print("roll_count={}".format(cta_result.roll_count))
        return 0
    if args.command == "compare":
        performance, daily = compare_backtests(
            args.left,
            args.right,
            args.output,
            args.left_label,
            args.right_label,
        )
        print("output={}".format(args.output.resolve()))
        print("sessions={}".format(len(daily)))
        print(
            "total_return_difference={}".format(
                Decimal(str(performance[0]["total_return"]))
                - Decimal(str(performance[1]["total_return"]))
            )
        )
        return 0
    raise AssertionError("unreachable command")


if __name__ == "__main__":
    raise SystemExit(main())
