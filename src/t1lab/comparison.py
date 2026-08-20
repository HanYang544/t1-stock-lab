"""Reproducible comparison of two completed backtest artifact directories."""

import csv
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

from .artifacts import write_csv
from .reporting import write_cumulative_returns_svg


COMPARISON_SCHEMA = [
    "strategy", "initial_asset", "final_asset", "total_return", "annualized_return",
    "annualized_volatility", "sharpe_zero_rate", "max_drawdown", "fill_count",
    "gross_traded_value", "commission", "tax", "slippage", "benchmark_total_return",
    "excess_total_return",
]
DAILY_COMPARISON_SCHEMA = [
    "position_date", "left_total_asset", "right_total_asset", "left_cumulative_return",
    "right_cumulative_return", "cumulative_return_difference",
]


def _read_rows(path: Path) -> List[Dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def compare_backtests(
    left_dir: Path,
    right_dir: Path,
    output_dir: Path,
    left_label: str,
    right_label: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    left_performance = _read_rows(left_dir / "performance.csv")[0]
    right_performance = _read_rows(right_dir / "performance.csv")[0]
    performance_rows: List[Dict[str, Any]] = []
    for label, row in ((left_label, left_performance), (right_label, right_performance)):
        performance_rows.append({"strategy": label, **row})

    left_nav = _read_rows(left_dir / "daily_nav.csv")
    right_nav = _read_rows(right_dir / "daily_nav.csv")
    if len(left_nav) != len(right_nav):
        raise ValueError("daily_nav lengths differ")
    left_initial = Decimal(left_performance["initial_asset"])
    right_initial = Decimal(right_performance["initial_asset"])
    daily_rows: List[Dict[str, Any]] = []
    right_as_benchmark: List[Mapping[str, Any]] = []
    for left, right in zip(left_nav, right_nav):
        if left["position_date"] != right["position_date"]:
            raise ValueError("daily_nav dates differ")
        left_asset = Decimal(left["total_asset"])
        right_asset = Decimal(right["total_asset"])
        left_return = left_asset / left_initial - Decimal("1")
        right_return = right_asset / right_initial - Decimal("1")
        daily_rows.append(
            {
                "position_date": left["position_date"],
                "left_total_asset": str(left_asset),
                "right_total_asset": str(right_asset),
                "left_cumulative_return": str(left_return),
                "right_cumulative_return": str(right_return),
                "cumulative_return_difference": str(left_return - right_return),
            }
        )
        right_as_benchmark.append(
            {
                "position_date": right["position_date"],
                "benchmark_nav": str(left_initial * right_asset / right_initial),
            }
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(output_dir / "performance_comparison.csv", performance_rows, COMPARISON_SCHEMA)
    write_csv(output_dir / "daily_comparison.csv", daily_rows, DAILY_COMPARISON_SCHEMA)
    write_cumulative_returns_svg(
        output_dir / "cumulative_returns_comparison.svg",
        left_nav,
        right_as_benchmark,
        left_initial,
        left_label,
        right_label,
    )
    return performance_rows, daily_rows
