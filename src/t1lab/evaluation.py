"""Dependency-free performance summaries for audited backtest outputs."""

from decimal import Decimal
import math
from typing import Any, Dict, Mapping, Sequence


PERFORMANCE_SCHEMA = [
    "initial_asset", "final_asset", "total_return", "annualized_return",
    "annualized_volatility", "sharpe_zero_rate", "max_drawdown", "trading_sessions",
    "fill_count", "gross_traded_value", "commission", "tax", "slippage",
    "benchmark_total_return", "benchmark_annualized_return", "excess_total_return",
    "relative_total_return",
]


def performance_summary(
    initial_asset: Decimal,
    daily_nav: Sequence[Mapping[str, Any]],
    fills: Sequence[Mapping[str, Any]],
    benchmark_nav: Sequence[Mapping[str, Any]] = (),
) -> Dict[str, Any]:
    if not daily_nav:
        raise ValueError("daily_nav cannot be empty")
    assets = [initial_asset] + [Decimal(str(row["total_asset"])) for row in daily_nav]
    returns = [
        float(assets[index] / assets[index - 1] - Decimal("1"))
        for index in range(1, len(assets))
    ]
    peak = assets[0]
    max_drawdown = Decimal("0")
    for asset in assets[1:]:
        peak = max(peak, asset)
        drawdown = asset / peak - Decimal("1")
        max_drawdown = min(max_drawdown, drawdown)

    sessions = len(returns)
    final_asset = assets[-1]
    total_return = final_asset / initial_asset - Decimal("1")
    annualized_return = float(final_asset / initial_asset) ** (252.0 / sessions) - 1.0
    mean_return = sum(returns) / sessions
    variance = sum((value - mean_return) ** 2 for value in returns) / sessions
    daily_volatility = math.sqrt(variance)
    annualized_volatility = daily_volatility * math.sqrt(252.0)
    sharpe = (
        mean_return / daily_volatility * math.sqrt(252.0)
        if daily_volatility > 0
        else 0.0
    )

    gross_value = sum(
        (
            Decimal(str(row["price"])) * int(row["quantity"])
            for row in fills
        ),
        Decimal("0"),
    )
    commission = sum(
        (Decimal(str(row["commission"])) for row in fills), Decimal("0")
    )
    tax = sum((Decimal(str(row["tax"])) for row in fills), Decimal("0"))
    slippage = sum(
        (Decimal(str(row["slippage"])) for row in fills), Decimal("0")
    )
    result: Dict[str, Any] = {
        "initial_asset": str(initial_asset),
        "final_asset": str(final_asset),
        "total_return": str(total_return),
        "annualized_return": str(annualized_return),
        "annualized_volatility": str(annualized_volatility),
        "sharpe_zero_rate": str(sharpe),
        "max_drawdown": str(max_drawdown),
        "trading_sessions": sessions,
        "fill_count": len(fills),
        "gross_traded_value": str(gross_value),
        "commission": str(commission),
        "tax": str(tax),
        "slippage": str(slippage),
        "benchmark_total_return": "",
        "benchmark_annualized_return": "",
        "excess_total_return": "",
        "relative_total_return": "",
    }
    if benchmark_nav:
        benchmark_final = Decimal(str(benchmark_nav[-1]["benchmark_nav"]))
        benchmark_return = benchmark_final / initial_asset - Decimal("1")
        benchmark_annualized = (
            float(benchmark_final / initial_asset) ** (252.0 / sessions) - 1.0
        )
        result.update(
            {
                "benchmark_total_return": str(benchmark_return),
                "benchmark_annualized_return": str(benchmark_annualized),
                "excess_total_return": str(total_return - benchmark_return),
                "relative_total_return": str(
                    (Decimal("1") + total_return)
                    / (Decimal("1") + benchmark_return)
                    - Decimal("1")
                ),
            }
        )
    return result
