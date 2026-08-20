"""Small causal daily-feature registry and calculator."""

from datetime import datetime
from decimal import Decimal, localcontext
from typing import Dict, Sequence

from .domain import DailyBar, FeatureDefinition
from .pit import assert_available


FEATURES: Dict[str, FeatureDefinition] = {
    "ret_1": FeatureDefinition("ret_1", "v1", ("close",), 2, "daily", "return", "1-session close return"),
    "ret_5": FeatureDefinition("ret_5", "v1", ("close",), 6, "daily", "return", "5-session close return"),
    "volatility_5": FeatureDefinition("volatility_5", "v1", ("close",), 6, "daily", "risk", "population std of five causal returns"),
    "amount_mean_5": FeatureDefinition("amount_mean_5", "v1", ("amount",), 5, "daily", "liquidity", "mean amount over current and four prior sessions"),
}


def calculate_features(
    bars: Sequence[DailyBar], decision_time: datetime
) -> Dict[str, Decimal]:
    if not bars:
        raise ValueError("at least one bar is required")
    ordered = sorted(bars, key=lambda bar: bar.trade_date)
    for bar in ordered:
        assert_available(bar, decision_time)
    result: Dict[str, Decimal] = {}
    if len(ordered) >= 2:
        result["ret_1"] = ordered[-1].close / ordered[-2].close - Decimal("1")
    if len(ordered) >= 6:
        result["ret_5"] = ordered[-1].close / ordered[-6].close - Decimal("1")
        returns = [
            ordered[index].close / ordered[index - 1].close - Decimal("1")
            for index in range(len(ordered) - 5, len(ordered))
        ]
        mean = sum(returns, Decimal("0")) / Decimal(len(returns))
        variance = sum(
            ((value - mean) ** 2 for value in returns), Decimal("0")
        ) / Decimal(len(returns))
        with localcontext() as context:
            context.prec = 28
            result["volatility_5"] = variance.sqrt()
    if len(ordered) >= 5:
        result["amount_mean_5"] = sum(
            (bar.amount for bar in ordered[-5:]), Decimal("0")
        ) / Decimal("5")
    return result
