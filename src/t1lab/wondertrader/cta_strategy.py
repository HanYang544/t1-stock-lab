"""A small causal dual-moving-average CTA strategy for WonderTrader."""

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Protocol


class CtaContextLike(Protocol):
    def stra_get_date(self) -> int:
        ...

    def stra_get_time(self) -> int:
        ...

    def stra_get_bars(
        self, stdCode: str, period: str, count: int, isMain: bool = False
    ) -> Any:
        ...

    def stra_prepare_bars(
        self, stdCode: str, period: str, count: int, isMain: bool = False
    ) -> None:
        ...

    def stra_get_position(self, stdCode: str, bonlyvalid: bool = False) -> float:
        ...

    def stra_set_position(
        self, stdCode: str, qty: float, usertag: str = "", limitprice: float = 0.0,
        stopprice: float = 0.0,
    ) -> None:
        ...

    def stra_get_fund_data(self, flag: int) -> float:
        ...

    def stra_get_rawcode(self, stdCode: str) -> str:
        ...


class DualMovingAverageCtaStrategy:
    """Trade +N/-N contracts from closed m5 bars; never reads future bars."""

    def __init__(
        self,
        name: str,
        code: str,
        fast_window: int,
        slow_window: int,
        target_contracts: int,
        initial_cash: Decimal,
        multiplier: int,
        long_margin_ratio: Decimal,
        short_margin_ratio: Decimal,
        maximum_margin_utilization: Decimal,
        flatten_date: date,
        flatten_time: int,
    ) -> None:
        if fast_window <= 0 or slow_window <= fast_window:
            raise ValueError("CTA windows require 0 < fast_window < slow_window")
        if target_contracts <= 0:
            raise ValueError("target_contracts must be positive")
        if not Decimal(0) < maximum_margin_utilization <= Decimal(1):
            raise ValueError("maximum_margin_utilization must be in (0, 1]")
        self._name = name
        self.code = code
        self.fast_window = fast_window
        self.slow_window = slow_window
        self.target_contracts = target_contracts
        self.initial_cash = initial_cash
        self.multiplier = multiplier
        self.long_margin_ratio = long_margin_ratio
        self.short_margin_ratio = short_margin_ratio
        self.maximum_margin_utilization = maximum_margin_utilization
        self.flatten_date = flatten_date
        self.flatten_time = flatten_time
        self.signal_events: list[dict[str, Any]] = []
        self.margin_events: list[dict[str, Any]] = []
        self.roll_events: list[dict[str, Any]] = []
        self._processed: set[int] = set()
        self._last_raw_code = ""

    def name(self) -> str:
        return self._name

    def on_init(self, context: CtaContextLike) -> None:
        context.stra_prepare_bars(self.code, "m5", self.slow_window + 1, isMain=True)

    def on_session_begin(self, context: CtaContextLike, curTDate: int) -> None:
        return None

    def on_session_end(self, context: CtaContextLike, curTDate: int) -> None:
        return None

    def on_calculate_done(self, context: CtaContextLike) -> None:
        return None

    def on_backtest_end(self, context: CtaContextLike) -> None:
        return None

    def on_tick(self, context: CtaContextLike, stdCode: str, newTick: Any) -> None:
        return None

    def on_bar(
        self, context: CtaContextLike, stdCode: str, period: str, newBar: Any
    ) -> None:
        return None

    def on_calculate(self, context: CtaContextLike) -> None:
        current_date_value = context.stra_get_date()
        current_time = context.stra_get_time()
        timestamp = current_date_value * 10000 + current_time
        if timestamp in self._processed:
            return
        self._processed.add(timestamp)
        current_date = date(
            current_date_value // 10000,
            current_date_value // 100 % 100,
            current_date_value % 100,
        )
        raw_code = str(context.stra_get_rawcode(self.code) or "")
        if raw_code and raw_code != self._last_raw_code:
            self.roll_events.append(
                {
                    "roll_date": current_date.isoformat(),
                    "calculation_time": current_time,
                    "continuous_code": self.code,
                    "from_contract": self._last_raw_code,
                    "to_contract": raw_code,
                }
            )
            self._last_raw_code = raw_code

        bars = context.stra_get_bars(
            self.code, "m5", self.slow_window + 1, isMain=True
        )
        if bars is None:
            return
        closes: Sequence[float] = bars.closes
        if len(closes) < self.slow_window:
            return
        values = [Decimal(str(value)) for value in closes]
        close = values[-1]
        fast = sum(values[-self.fast_window :], Decimal(0)) / self.fast_window
        slow = sum(values[-self.slow_window :], Decimal(0)) / self.slow_window
        signal = 1 if fast > slow else -1 if fast < slow else 0
        forced_flatten = current_date == self.flatten_date and current_time >= self.flatten_time
        if forced_flatten:
            signal = 0

        dynamic_pnl = Decimal(str(context.stra_get_fund_data(0)))
        if not dynamic_pnl.is_finite():
            dynamic_pnl = Decimal(0)
        equity = max(Decimal(0), self.initial_cash + dynamic_pnl)
        margin_ratio = self.long_margin_ratio if signal >= 0 else self.short_margin_ratio
        margin_per_contract = close * self.multiplier * margin_ratio
        capacity = 0
        if margin_per_contract > 0:
            capacity = int(
                (equity * self.maximum_margin_utilization / margin_per_contract).to_integral_value(
                    rounding=ROUND_FLOOR
                )
            )
        quantity = signal * min(self.target_contracts, capacity)
        current_position = int(context.stra_get_position(self.code))
        action = "HOLD"
        if quantity != current_position:
            if quantity == 0:
                action = "FLATTEN"
            elif quantity > 0:
                action = "TARGET_LONG"
            else:
                action = "TARGET_SHORT"
            context.stra_set_position(
                self.code, quantity, f"dual_ma_{action.lower()}"
            )
        required_margin = abs(quantity) * margin_per_contract
        self.signal_events.append(
            {
                "decision_date": current_date.isoformat(),
                "decision_time": current_time,
                "continuous_code": self.code,
                "raw_contract": raw_code,
                "close": str(close),
                "fast_average": str(fast),
                "slow_average": str(slow),
                "signal": signal,
                "current_position": current_position,
                "target_position": quantity,
                "action": action,
                "forced_flatten": forced_flatten,
            }
        )
        self.margin_events.append(
            {
                "decision_date": current_date.isoformat(),
                "decision_time": current_time,
                "raw_contract": raw_code,
                "equity": str(equity),
                "target_position": quantity,
                "margin_ratio": str(margin_ratio),
                "margin_per_contract": str(margin_per_contract),
                "required_margin": str(required_margin),
                "margin_utilization": (
                    "0" if equity == 0 else str(required_margin / equity)
                ),
                "capacity_contracts": capacity,
            }
        )
