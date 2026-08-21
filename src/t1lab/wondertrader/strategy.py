"""WonderTrader SEL bridge driven only by already frozen T1Lab rankings."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Optional, Protocol

from .contracts import FrozenSignalBook, sid_to_wt_code, wt_code_to_sid


class SelContextLike(Protocol):
    def stra_get_date(self) -> int:
        ...

    def stra_get_time(self) -> int:
        ...

    def stra_get_fund_data(self, flag: int) -> float:
        ...

    def stra_get_all_position(self) -> Mapping[str, float]:
        ...

    def stra_get_bars(self, stdCode: str, period: str, count: int) -> Any:
        ...

    def stra_prepare_bars(self, stdCode: str, period: str, count: int) -> None:
        ...

    def stra_set_position(self, stdCode: str, qty: float, usertag: str = "") -> None:
        ...


class FrozenRankSelStrategy:
    """Submit frozen D rankings at D+1 open for WT's next m5-event fill."""

    def __init__(
        self,
        name: str,
        signals: FrozenSignalBook,
        close_prices: Mapping[tuple[str, date], Decimal],
        lot_sizes: Mapping[str, int],
        initial_cash: Decimal,
        top_k: int,
        cash_reserve_ratio: Decimal,
        max_single_weight: Decimal,
    ) -> None:
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        self._name = name
        self.signals = signals
        self.close_prices = close_prices
        self.lot_sizes = lot_sizes
        self.initial_cash = initial_cash
        self.top_k = top_k
        self.cash_reserve_ratio = cash_reserve_ratio
        self.max_single_weight = max_single_weight
        self.target_events: list[dict[str, Any]] = []
        self.calculation_dates: list[str] = []
        self.calculation_diagnostics: list[dict[str, Any]] = []
        self.callback_trace: list[dict[str, Any]] = []
        self._by_order_date = {
            ranks[0].order_date: ranks for ranks in signals.by_signal_date.values()
        }
        self._commands_by_order_date: dict[date, dict[str, tuple[int, str]]] = {}

    def name(self) -> str:
        """Return the identifier required by WonderTrader's strategy ABI."""
        return self._name

    def on_init(self, context: SelContextLike) -> None:
        for sid in self.signals.sids:
            context.stra_prepare_bars(sid_to_wt_code(sid), "m5", 1)

    def on_session_begin(self, context: SelContextLike, curTDate: int) -> None:
        return None

    def on_session_end(self, context: SelContextLike, curTDate: int) -> None:
        return None

    def on_calculate_done(self, context: SelContextLike) -> None:
        return None

    def on_backtest_end(self, context: SelContextLike) -> None:
        return None

    def on_tick(self, context: SelContextLike, stdCode: str, newTick: Any) -> None:
        return None

    def on_bar(self, context: SelContextLike, stdCode: str, period: str, newBar: Any) -> None:
        return None

    def on_calculate(self, context: SelContextLike) -> None:
        value = str(context.stra_get_date())
        calculation_date = date(int(value[0:4]), int(value[4:6]), int(value[6:8]))
        rankings = self._by_order_date.get(calculation_date)
        if len(self.callback_trace) < 100:
            self.callback_trace.append(
                {
                    "calculation_date": calculation_date.isoformat(),
                    "calculation_time": context.stra_get_time(),
                    "has_rankings": rankings is not None,
                    "cached": calculation_date in self._commands_by_order_date,
                }
            )
        if rankings is None:
            return
        cached_commands = self._commands_by_order_date.get(calculation_date)
        if cached_commands is not None:
            for sid, (quantity, tag) in cached_commands.items():
                wt_code = sid_to_wt_code(sid)
                context.stra_get_bars(wt_code, "m5", 1)
                context.stra_set_position(wt_code, quantity, tag)
            return
        self.calculation_dates.append(calculation_date.isoformat())
        signal_date = rankings[0].signal_date
        order_date = calculation_date
        diagnostic: dict[str, Any] = {
            "calculation_date": calculation_date.isoformat(),
            "ranking_count": len(rankings),
            "dynamic_pnl": "",
            "equity": "",
            "desired_count": "",
            "current_count": "",
        }
        self.calculation_diagnostics.append(diagnostic)

        dynamic_pnl = Decimal(str(context.stra_get_fund_data(0)))
        if not dynamic_pnl.is_finite():
            dynamic_pnl = Decimal(0)
        equity = max(Decimal(0), self.initial_cash + dynamic_pnl)
        diagnostic["dynamic_pnl"] = str(dynamic_pnl)
        diagnostic["equity"] = str(equity)
        weight = min(
            (Decimal(1) - self.cash_reserve_ratio) / Decimal(self.top_k),
            self.max_single_weight,
        )
        selected = rankings[: self.top_k]
        desired: dict[str, tuple[int, int, Decimal]] = {}
        for item in selected:
            close = self.close_prices.get((item.sid, signal_date))
            if close is None or close <= 0:
                continue
            lot_size = self.lot_sizes[item.sid]
            lots = (equity * weight / close / Decimal(lot_size)).to_integral_value(
                rounding=ROUND_FLOOR
            )
            quantity = int(lots) * lot_size
            if quantity > 0:
                desired[item.sid] = (quantity, item.rank, close)
        diagnostic["desired_count"] = len(desired)

        current = {
            wt_code_to_sid(code): int(quantity)
            for code, quantity in context.stra_get_all_position().items()
            if int(quantity) != 0
        }
        diagnostic["current_count"] = len(current)
        commands: dict[str, tuple[int, str]] = {}
        for sid in sorted(set(current) - set(desired)):
            wt_code = sid_to_wt_code(sid)
            context.stra_get_bars(wt_code, "m5", 1)
            context.stra_set_position(wt_code, 0, "t1lab_exit")
            commands[sid] = (0, "t1lab_exit")
            self.target_events.append(
                self._event(signal_date, order_date, sid, current[sid], 0, 0, None)
            )
        for sid, (quantity, rank, close) in desired.items():
            old_quantity = current.get(sid, 0)
            wt_code = sid_to_wt_code(sid)
            tag = f"t1lab_rank_{rank}"
            context.stra_get_bars(wt_code, "m5", 1)
            context.stra_set_position(wt_code, quantity, tag)
            commands[sid] = (quantity, tag)
            if old_quantity != quantity:
                self.target_events.append(
                    self._event(signal_date, order_date, sid, old_quantity, quantity, rank, close)
                )
        self._commands_by_order_date[calculation_date] = commands

    @staticmethod
    def _event(
        signal_date: date,
        order_date: date,
        sid: str,
        old_quantity: int,
        target_quantity: int,
        rank: int,
        close: Optional[Decimal],
    ) -> dict[str, Any]:
        return {
            "signal_date": signal_date.isoformat(),
            "scheduled_order_date": order_date.isoformat(),
            "sid": sid,
            "old_quantity": old_quantity,
            "target_quantity": target_quantity,
            "signal_rank": rank,
            "decision_close": "" if close is None else str(close),
        }
