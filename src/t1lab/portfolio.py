"""Portfolio construction produces targets or order intents, never fills."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import List, Mapping, Protocol, Sequence, Tuple

from .domain import (
    AccountState,
    ExecutionSnapshot,
    Security,
    Signal,
    TargetPosition,
    Side,
)
from .signals import ranked


class PortfolioBuilder(Protocol):
    def build(
        self,
        signals: Sequence[Signal],
        account: AccountState,
        market_snapshot: Mapping[str, ExecutionSnapshot],
    ) -> List[TargetPosition]: ...


@dataclass(frozen=True)
class RebalanceOrderIntent:
    """A D-close portfolio decision; execution prices are deliberately absent."""

    sid: str
    side: Side
    requested_quantity: int
    reason: str
    signal_rank: int


@dataclass(frozen=True)
class RebalancePlan:
    sell_intents: Tuple[RebalanceOrderIntent, ...] = ()
    buy_intents: Tuple[RebalanceOrderIntent, ...] = ()


class RebalancePlanner(Protocol):
    """Turn frozen D signals and existing positions into D+1 order intents."""

    def build(
        self,
        signals: Sequence[Signal],
        account: AccountState,
        trade_date: date,
    ) -> RebalancePlan: ...


class TopKEqualWeightBuilder:
    """Top-K equal weight with auditable rank-based replacement.

    Unavailable original Top-K names remain in the returned attempts. Replacements
    are drawn strictly from the already-frozen next ranks; signals are never edited.
    """

    def __init__(
        self,
        securities: Mapping[str, Security],
        top_k: int,
        cash_reserve_ratio: Decimal,
        single_stock_weight_cap: Decimal,
    ) -> None:
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        self._securities = securities
        self._top_k = top_k
        self._reserve = cash_reserve_ratio
        self._cap = single_stock_weight_cap

    def _target(
        self,
        signal: Signal,
        account: AccountState,
        snapshot: ExecutionSnapshot,
        reason: str,
        original_sid: str,
        force_zero: bool = False,
    ) -> TargetPosition:
        weight = min((Decimal("1") - self._reserve) / self._top_k, self._cap)
        base_asset = account.total_asset if account.total_asset > 0 else account.cash
        target_value = base_asset * weight
        lot_size = self._securities[signal.sid].lot_size
        quantity = 0 if force_zero else int(target_value / snapshot.reference_price)
        quantity = quantity // lot_size * lot_size
        return TargetPosition(
            sid=signal.sid,
            target_weight=weight,
            target_value=target_value,
            signal_rank=signal.rank,
            reason=reason,
            requested_quantity=quantity,
            original_sid=original_sid,
        )

    @staticmethod
    def _buyable(
        sid: str, snapshot: ExecutionSnapshot, account: AccountState
    ) -> bool:
        return (
            snapshot.can_buy
            and not snapshot.is_suspended
            and account.total_quantity(sid) == 0
        )

    def build(
        self,
        signals: Sequence[Signal],
        account: AccountState,
        market_snapshot: Mapping[str, ExecutionSnapshot],
    ) -> List[TargetPosition]:
        ordered = list(ranked(signals))
        attempts: List[TargetPosition] = []
        unavailable_originals: List[str] = []
        filled_slots = 0

        for signal in ordered[: self._top_k]:
            snapshot = market_snapshot[signal.sid]
            held = account.total_quantity(signal.sid) > 0
            if self._buyable(signal.sid, snapshot, account):
                reason = "original_top_k_rank={}".format(signal.rank)
                filled_slots += 1
            else:
                reason = "original_unavailable_rank={}; reason={}".format(
                    signal.rank,
                    "ALREADY_HELD" if held else snapshot.reject_reason or "BUY_NOT_ALLOWED",
                )
                unavailable_originals.append(signal.sid)
            attempts.append(
                self._target(
                    signal,
                    account,
                    snapshot,
                    reason,
                    signal.sid,
                    force_zero=held,
                )
            )

        replacement_index = 0
        for signal in ordered[self._top_k :]:
            if filled_slots >= self._top_k:
                break
            snapshot = market_snapshot[signal.sid]
            if not self._buyable(signal.sid, snapshot, account):
                continue
            original_sid = unavailable_originals[replacement_index]
            reason = "replacement_for={}; basis=next_frozen_rank_{}".format(
                original_sid, signal.rank
            )
            attempts.append(
                self._target(signal, account, snapshot, reason, original_sid)
            )
            replacement_index += 1
            filled_slots += 1
        return attempts
