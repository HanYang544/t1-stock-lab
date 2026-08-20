"""Minimal event-driven loop with fixed ordering and auditable state transitions."""

from dataclasses import dataclass
from datetime import date, datetime, time
from itertools import count
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence
from zoneinfo import ZoneInfo

from .calendar import TradingCalendar
from .domain import (
    AccountState,
    ExecutionSnapshot,
    Fill,
    Order,
    OrderStatus,
    Security,
    Side,
    Signal,
)
from .execution import ExecutionResult, ExecutionSimulator
from .portfolio import PortfolioBuilder, RebalanceOrderIntent, RebalancePlanner


class CorporateActionHandler(Protocol):
    def apply(self, trade_date: date, account: AccountState) -> None: ...


class NoCorporateActions:
    def apply(self, trade_date: date, account: AccountState) -> None:
        del trade_date, account


@dataclass
class BacktestResult:
    account: AccountState
    tables: Dict[str, List[Dict[str, Any]]]
    schemas: Dict[str, List[str]]


class EventDrivenBacktester:
    """Daily event order follows docs/TIME_SEMANTICS.md and never bypasses T+1."""

    def __init__(
        self,
        calendar: TradingCalendar,
        securities: Mapping[str, Security],
        portfolio_builder: PortfolioBuilder,
        execution: ExecutionSimulator,
        account: AccountState,
        timezone_name: str = "Asia/Shanghai",
        corporate_actions: Optional[CorporateActionHandler] = None,
        probe_same_day_sell: bool = False,
        holding_sessions: int = 1,
        rebalance_planner: Optional[RebalancePlanner] = None,
    ) -> None:
        if holding_sessions <= 0:
            raise ValueError("holding_sessions must be positive")
        self.calendar = calendar
        self.securities = securities
        self.portfolio_builder = portfolio_builder
        self.execution = execution
        self.account = account
        self.timezone = ZoneInfo(timezone_name)
        self.corporate_actions = corporate_actions or NoCorporateActions()
        self.probe_same_day_sell = probe_same_day_sell
        self.holding_sessions = holding_sessions
        self.rebalance_planner = rebalance_planner
        self._order_ids = count(1)
        self.orders: List[Order] = []
        self.fills: List[Fill] = []
        self.order_metadata: Dict[str, Dict[str, str]] = {}
        self.rejections: List[Dict[str, Any]] = []
        self.daily_positions: List[Dict[str, Any]] = []
        self.daily_nav: List[Dict[str, Any]] = []
        self.lot_schedule: Dict[str, date] = {}
        self._probed = False

    def _scheduled_exit(self, buy_date: date) -> date:
        scheduled = buy_date
        for _ in range(self.holding_sessions):
            scheduled = self.calendar.next_session(scheduled)
        return scheduled

    def _at(self, trade_date: date, hour: int, minute: int = 0) -> datetime:
        return datetime.combine(trade_date, time(hour, minute), tzinfo=self.timezone)

    def _new_order(
        self,
        trade_date: date,
        sid: str,
        side: Side,
        quantity: int,
        reason: str,
        signal_date: str = "",
        scheduled_exit_date: str = "",
        original_sid: str = "",
    ) -> Order:
        order = Order(
            order_id="order-{:04d}".format(next(self._order_ids)),
            trade_date=trade_date,
            sid=sid,
            side=side,
            requested_quantity=quantity,
            remaining_quantity=quantity,
            status=OrderStatus.CREATED,
            reason=reason,
            created_at=self._at(trade_date, 9, 25),
        )
        self.orders.append(order)
        self.order_metadata[order.order_id] = {
            "signal_date": signal_date,
            "scheduled_exit_date": scheduled_exit_date,
            "actual_exit_date": "",
            "original_sid": original_sid,
            "target_reason": reason,
            "last_attempt_date": trade_date.isoformat(),
        }
        return order

    def _record_result(
        self,
        order: Order,
        result: ExecutionResult,
        attempt_date: date,
    ) -> None:
        metadata = self.order_metadata[order.order_id]
        metadata["last_attempt_date"] = attempt_date.isoformat()
        if result.fill is not None:
            self.fills.append(result.fill)
            if result.fill.side is Side.SELL and order.status is OrderStatus.FILLED:
                metadata["actual_exit_date"] = attempt_date.isoformat()
        if result.fill is None or order.status in {
            OrderStatus.REJECTED,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.SUBMITTED,
        }:
            self.rejections.append(
                {
                    "order_id": order.order_id,
                    "sid": order.sid,
                    "side": order.side.value,
                    "order_date": order.trade_date.isoformat(),
                    "attempt_date": attempt_date.isoformat(),
                    "status": order.status.value,
                    "reason": result.event_reason,
                    "remaining_quantity": order.remaining_quantity,
                }
            )

    def _execute_order(
        self,
        order: Order,
        snapshot: ExecutionSnapshot,
        attempt_date: date,
    ) -> ExecutionResult:
        result = self.execution.execute(
            order,
            snapshot,
            self.securities[order.sid],
            self.account,
            self._at(attempt_date, 10),
        )
        self._record_result(order, result, attempt_date)
        if (
            result.fill is not None
            and result.fill.side is Side.BUY
            and self.rebalance_planner is None
        ):
            scheduled = self._scheduled_exit(attempt_date)
            lot_id = "lot-{}".format(result.fill.fill_id)
            self.lot_schedule[lot_id] = scheduled
        return result

    def _process_pending_sells(
        self,
        trade_date: date,
        snapshots: Mapping[str, ExecutionSnapshot],
    ) -> None:
        pending = list(self.account.pending_orders.values())
        for order in pending:
            if order.side is Side.SELL:
                self._execute_order(order, snapshots[order.sid], trade_date)

    def _create_scheduled_exits(
        self,
        trade_date: date,
        snapshots: Mapping[str, ExecutionSnapshot],
    ) -> None:
        pending_by_sid: Dict[str, int] = {}
        for order in self.account.pending_orders.values():
            if order.side is Side.SELL:
                pending_by_sid[order.sid] = (
                    pending_by_sid.get(order.sid, 0) + order.remaining_quantity
                )
        due_by_sid: Dict[str, int] = {}
        scheduled_by_sid: Dict[str, date] = {}
        for lot in self.account.positions:
            scheduled_exit = self.lot_schedule.get(lot.lot_id, lot.sellable_from)
            if (
                lot.remaining_quantity > 0
                and scheduled_exit <= trade_date
                and lot.sellable_from <= trade_date
            ):
                due_by_sid[lot.sid] = due_by_sid.get(lot.sid, 0) + lot.remaining_quantity
                scheduled_by_sid[lot.sid] = min(
                    scheduled_by_sid.get(lot.sid, scheduled_exit), scheduled_exit
                )
        for sid, due_quantity in sorted(due_by_sid.items()):
            quantity = due_quantity - pending_by_sid.get(sid, 0)
            if quantity <= 0:
                continue
            order = self._new_order(
                trade_date,
                sid,
                Side.SELL,
                quantity,
                "scheduled_t1_exit",
                scheduled_exit_date=scheduled_by_sid[sid].isoformat(),
            )
            self._execute_order(order, snapshots[sid], trade_date)

    def _process_buys(
        self,
        trade_date: date,
        signals: Sequence[Signal],
        snapshots: Mapping[str, ExecutionSnapshot],
    ) -> List[str]:
        bought: List[str] = []
        targets = self.portfolio_builder.build(signals, self.account, snapshots)
        for target in targets:
            order = self._new_order(
                trade_date,
                target.sid,
                Side.BUY,
                target.requested_quantity,
                target.reason,
                signal_date=signals[0].signal_date.isoformat(),
                original_sid=target.original_sid or target.sid,
            )
            result = self._execute_order(order, snapshots[target.sid], trade_date)
            if result.fill is not None:
                bought.append(target.sid)
        return bought

    def _process_rebalance_intents(
        self,
        trade_date: date,
        signals: Sequence[Signal],
        snapshots: Mapping[str, ExecutionSnapshot],
    ) -> List[str]:
        if self.rebalance_planner is None:
            return []
        plan = self.rebalance_planner.build(signals, self.account, trade_date)
        signal_date = signals[0].signal_date.isoformat()
        bought: List[str] = []
        intents: Sequence[RebalanceOrderIntent] = (
            tuple(plan.sell_intents) + tuple(plan.buy_intents)
        )
        for intent in intents:
            if intent.requested_quantity <= 0:
                continue
            order = self._new_order(
                trade_date,
                intent.sid,
                intent.side,
                intent.requested_quantity,
                intent.reason,
                signal_date=signal_date,
                original_sid=intent.sid,
            )
            result = self._execute_order(order, snapshots[intent.sid], trade_date)
            if result.fill is not None and result.fill.side is Side.BUY:
                bought.append(intent.sid)
        return bought

    def _probe_t1_lock(
        self,
        trade_date: date,
        bought: Sequence[str],
        snapshots: Mapping[str, ExecutionSnapshot],
    ) -> None:
        if not self.probe_same_day_sell or self._probed or not bought:
            return
        sid = bought[0]
        quantity = min(100, self.account.total_quantity(sid))
        order = self._new_order(
            trade_date,
            sid,
            Side.SELL,
            quantity,
            "demo_same_day_sell_probe",
            scheduled_exit_date=self.calendar.next_session(trade_date).isoformat(),
        )
        self._execute_order(order, snapshots[sid], trade_date)
        self._probed = True

    def _close_day(
        self,
        trade_date: date,
        snapshots: Mapping[str, ExecutionSnapshot],
    ) -> None:
        prices = {sid: snapshot.close_price for sid, snapshot in snapshots.items()}
        self.account.mark_to_market(prices)
        self.account.reconcile(trade_date)
        for lot in self.account.positions:
            if lot.remaining_quantity <= 0:
                continue
            self.daily_positions.append(
                {
                    "position_date": trade_date.isoformat(),
                    "lot_id": lot.lot_id,
                    "sid": lot.sid,
                    "buy_date": lot.buy_date.isoformat(),
                    "sellable_from": lot.sellable_from.isoformat(),
                    "total_quantity": lot.remaining_quantity,
                    "sellable_quantity": (
                        lot.remaining_quantity if lot.sellable_from <= trade_date else 0
                    ),
                    "locked_quantity": (
                        lot.remaining_quantity if lot.sellable_from > trade_date else 0
                    ),
                    "close_price": str(prices.get(lot.sid, lot.cost_price)),
                    "market_value": str(
                        prices.get(lot.sid, lot.cost_price) * lot.remaining_quantity
                    ),
                }
            )
        self.daily_nav.append(
            {
                "position_date": trade_date.isoformat(),
                "cash": str(self.account.cash),
                "frozen_cash": str(self.account.frozen_cash),
                "receivables": str(self.account.receivables),
                "market_value": str(self.account.market_value),
                "total_asset": str(self.account.total_asset),
            }
        )

    def run(
        self,
        sessions: Sequence[date],
        signals_by_order_date: Mapping[date, Sequence[Signal]],
        snapshots_by_date: Mapping[date, Mapping[str, ExecutionSnapshot]],
    ) -> BacktestResult:
        for trade_date in sessions:
            self.corporate_actions.apply(trade_date, self.account)
            snapshots = snapshots_by_date[trade_date]
            self._process_pending_sells(trade_date, snapshots)
            if self.rebalance_planner is None:
                self._create_scheduled_exits(trade_date, snapshots)
            signals = signals_by_order_date.get(trade_date, ())
            if signals:
                if self.rebalance_planner is None:
                    bought = self._process_buys(trade_date, signals, snapshots)
                else:
                    bought = self._process_rebalance_intents(
                        trade_date, signals, snapshots
                    )
                self._probe_t1_lock(trade_date, bought, snapshots)
            self._close_day(trade_date, snapshots)
        return BacktestResult(self.account, self._tables(signals_by_order_date), SCHEMAS)

    def _tables(
        self, signals_by_order_date: Mapping[date, Sequence[Signal]]
    ) -> Dict[str, List[Dict[str, Any]]]:
        signal_rows: List[Dict[str, Any]] = []
        for order_date, signals in sorted(signals_by_order_date.items()):
            for signal in signals:
                signal_rows.append(
                    {
                        "feature_date": signal.signal_date.isoformat(),
                        "decision_time": signal.decision_time.isoformat(),
                        "signal_date": signal.signal_date.isoformat(),
                        "order_date": order_date.isoformat(),
                        "sid": signal.sid,
                        "raw_score": str(signal.raw_score),
                        "normalized_score": str(signal.normalized_score),
                        "rank": signal.rank,
                        "model_name": signal.model_name,
                        "model_version": signal.model_version,
                        "feature_set_version": signal.feature_set_version,
                    }
                )
        order_rows: List[Dict[str, Any]] = []
        for order in self.orders:
            metadata = self.order_metadata[order.order_id]
            order_rows.append(
                {
                    "order_id": order.order_id,
                    "signal_date": metadata["signal_date"],
                    "order_date": order.trade_date.isoformat(),
                    "last_attempt_date": metadata["last_attempt_date"],
                    "sid": order.sid,
                    "side": order.side.value,
                    "requested_quantity": order.requested_quantity,
                    "remaining_quantity": order.remaining_quantity,
                    "status": order.status.value,
                    "reason": order.reason,
                    "created_at": order.created_at.isoformat(),
                    "scheduled_exit_date": metadata["scheduled_exit_date"],
                    "actual_exit_date": metadata["actual_exit_date"],
                    "original_sid": metadata["original_sid"],
                    "target_reason": metadata["target_reason"],
                }
            )
        fill_rows = [
            {
                "fill_id": fill.fill_id,
                "order_id": fill.order_id,
                "sid": fill.sid,
                "side": fill.side.value,
                "fill_date": fill.fill_time.date().isoformat(),
                "fill_time": fill.fill_time.isoformat(),
                "quantity": fill.quantity,
                "price": str(fill.price),
                "commission": str(fill.commission),
                "tax": str(fill.tax),
                "slippage": str(fill.slippage),
            }
            for fill in self.fills
        ]
        lot_rows = [
            {
                "lot_id": lot.lot_id,
                "sid": lot.sid,
                "buy_date": lot.buy_date.isoformat(),
                "sellable_from": lot.sellable_from.isoformat(),
                "scheduled_exit_date": (
                    self.lot_schedule[lot.lot_id].isoformat()
                    if lot.lot_id in self.lot_schedule
                    else ""
                ),
                "actual_exit_date": self.execution.ledger.actual_exit_dates.get(
                    lot.lot_id, ""
                ),
                "initial_quantity": lot.initial_quantity,
                "remaining_quantity": lot.remaining_quantity,
                "cost_price": str(lot.cost_price),
            }
            for lot in self.account.positions
        ]
        return {
            "signals.csv": signal_rows,
            "orders.csv": order_rows,
            "fills.csv": fill_rows,
            "position_lots.csv": lot_rows,
            "daily_positions.csv": self.daily_positions,
            "daily_nav.csv": self.daily_nav,
            "rejections.csv": self.rejections,
        }


SCHEMAS: Dict[str, List[str]] = {
    "signals.csv": [
        "feature_date", "decision_time", "signal_date", "order_date", "sid",
        "raw_score", "normalized_score", "rank", "model_name", "model_version",
        "feature_set_version",
    ],
    "orders.csv": [
        "order_id", "signal_date", "order_date", "last_attempt_date", "sid", "side",
        "requested_quantity", "remaining_quantity", "status", "reason", "created_at",
        "scheduled_exit_date", "actual_exit_date", "original_sid", "target_reason",
    ],
    "fills.csv": [
        "fill_id", "order_id", "sid", "side", "fill_date", "fill_time", "quantity",
        "price", "commission", "tax", "slippage",
    ],
    "position_lots.csv": [
        "lot_id", "sid", "buy_date", "sellable_from", "scheduled_exit_date",
        "actual_exit_date", "initial_quantity", "remaining_quantity", "cost_price",
    ],
    "daily_positions.csv": [
        "position_date", "lot_id", "sid", "buy_date", "sellable_from",
        "total_quantity", "sellable_quantity", "locked_quantity", "close_price",
        "market_value",
    ],
    "daily_nav.csv": [
        "position_date", "cash", "frozen_cash", "receivables", "market_value",
        "total_asset",
    ],
    "rejections.csv": [
        "order_id", "sid", "side", "order_date", "attempt_date", "status", "reason",
        "remaining_quantity",
    ],
}
