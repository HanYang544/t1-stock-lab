"""CSI500 pure price-volume five-factor strategy and buffered rebalance planner."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
import math
from statistics import NormalDist, median, pstdev
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from ..domain import AccountState, Security, Side, Signal
from ..portfolio import RebalanceOrderIntent, RebalancePlan
from .base import (
    DailyResearchRecord,
    StrategyContext,
    StrategyQualityIssue,
    StrategyRequirements,
    StrategyResult,
)


FACTOR_SCHEMA = [
    "feature_date", "order_date", "sid", "beta", "adv20", "liquidity_percentile",
    "momentum", "participation", "reversal", "low_risk", "quality",
    "base_score", "divergence_penalty", "final_score", "rank", "valid_factor_count",
    "negative_volume_shock", "regime_g", "weight_m", "weight_f", "weight_r",
    "weight_l", "weight_q",
]
SELECTION_SCHEMA = [
    "signal_date", "order_date", "sid", "action", "rank", "reason",
    "current_weight", "target_weight", "requested_quantity", "correlation_limit",
]
FACTOR_EVALUATION_SCHEMA = [
    "feature_date", "horizon_sessions", "factor", "observation_count",
    "rank_ic", "top_minus_bottom",
]


def _number(parameters: Mapping[str, Any], key: str, default: float) -> float:
    return float(parameters.get(key, default))


def _integer(parameters: Mapping[str, Any], key: str, default: int) -> int:
    return int(parameters.get(key, default))


def _finite(value: Optional[Decimal]) -> Optional[float]:
    if value is None:
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _std(values: Sequence[float]) -> Optional[float]:
    return pstdev(values) if len(values) >= 2 else None


def _average_ranks(values: Mapping[str, float]) -> Dict[str, float]:
    ordered = sorted(values.items(), key=lambda item: (item[1], item[0]))
    result: Dict[str, float] = {}
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][1] == ordered[index][1]:
            end += 1
        average = (index + 1 + end) / 2.0
        for position in range(index, end):
            result[ordered[position][0]] = average
        index = end
    return result


def _rank_gaussian(values: Mapping[str, float]) -> Dict[str, float]:
    if not values:
        return {}
    ranks = _average_ranks(values)
    count = float(len(values))
    normal = NormalDist()
    return {
        sid: max(-3.0, min(3.0, normal.inv_cdf((rank - 0.5) / count)))
        for sid, rank in ranks.items()
    }


def _mad_winsor(values: Mapping[str, float], scale: float) -> Dict[str, float]:
    if not values:
        return {}
    center = median(values.values())
    mad = median(abs(value - center) for value in values.values())
    if mad <= 0:
        return dict(values)
    width = scale * 1.4826 * mad
    return {
        sid: max(center - width, min(center + width, value))
        for sid, value in values.items()
    }


def _solve(matrix: List[List[float]], vector: List[float]) -> Optional[List[float]]:
    size = len(vector)
    augmented = [matrix[row][:] + [vector[row]] for row in range(size)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            return None
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            multiplier = augmented[row][column]
            augmented[row] = [
                augmented[row][item] - multiplier * augmented[column][item]
                for item in range(size + 1)
            ]
    return [augmented[row][-1] for row in range(size)]


def _residualize(
    values: Mapping[str, float],
    exposures: Mapping[str, Sequence[float]],
) -> Dict[str, float]:
    common = [sid for sid in values if sid in exposures]
    if not common:
        return {}
    columns = 1 + len(exposures[common[0]])
    matrix = [[0.0 for _ in range(columns)] for _ in range(columns)]
    vector = [0.0 for _ in range(columns)]
    rows: Dict[str, List[float]] = {}
    for sid in common:
        row = [1.0] + list(exposures[sid])
        rows[sid] = row
        for left in range(columns):
            vector[left] += row[left] * values[sid]
            for right in range(columns):
                matrix[left][right] += row[left] * row[right]
    coefficients = _solve(matrix, vector)
    if coefficients is None:
        center = sum(values[sid] for sid in common) / len(common)
        return {sid: values[sid] - center for sid in common}
    return {
        sid: values[sid]
        - sum(coefficients[index] * row[index] for index in range(columns))
        for sid, row in rows.items()
    }


def _transform(
    values: Mapping[str, float],
    exposures: Optional[Mapping[str, Sequence[float]]],
    mad_scale: float,
) -> Dict[str, float]:
    cleaned = _mad_winsor(values, mad_scale)
    if exposures is not None:
        cleaned = _residualize(cleaned, exposures)
    return _rank_gaussian(cleaned)


def _weighted(values: Sequence[Optional[float]], weights: Sequence[float]) -> Optional[float]:
    pairs = [(value, weight) for value, weight in zip(values, weights) if value is not None]
    if not pairs:
        return None
    total = sum(weight for _, weight in pairs)
    return sum(value * weight for value, weight in pairs) / total


def _correlation(left: Sequence[float], right: Sequence[float]) -> Optional[float]:
    if len(left) != len(right) or len(left) < 20:
        return None
    left_mean = sum(left) / len(left)
    right_mean = sum(right) / len(right)
    covariance = sum(
        (a - left_mean) * (b - right_mean) for a, b in zip(left, right)
    )
    left_scale = math.sqrt(sum((value - left_mean) ** 2 for value in left))
    right_scale = math.sqrt(sum((value - right_mean) ** 2 for value in right))
    if left_scale <= 0 or right_scale <= 0:
        return None
    return covariance / (left_scale * right_scale)


@dataclass(frozen=True)
class _Candidate:
    sid: str
    rank: int
    raw_close: float
    liquidity_percentile: float
    negative_volume_shock: bool
    residual_returns_60: Tuple[float, ...]


class PV5RebalancePlanner:
    """Apply buffers, turnover limits and diversification to frozen D rankings."""

    def __init__(
        self,
        payload: Mapping[date, Mapping[str, _Candidate]],
        securities: Mapping[str, Security],
        parameters: Mapping[str, Any],
    ) -> None:
        self.payload = payload
        self.securities = securities
        self.target_count = _integer(parameters, "target_holdings", 40)
        self.buy_rank = _integer(parameters, "new_buy_rank", 50)
        self.keep_rank = _integer(parameters, "retain_rank", 80)
        self.max_new = _integer(parameters, "max_new_positions", 6)
        self.target_weight = _number(parameters, "target_weight", 0.025)
        self.max_weight = _number(parameters, "single_stock_weight_cap", 0.035)
        self.band_low = _number(parameters, "no_trade_band_low", 0.02)
        self.band_high = _number(parameters, "no_trade_band_high", 0.03)
        self.turnover_cap = _number(parameters, "max_one_way_turnover", 0.15)
        self.buy_liquidity = _number(parameters, "new_buy_liquidity_percentile", 0.15)
        self.exit_liquidity = _number(parameters, "forced_exit_liquidity_percentile", 0.05)
        self.correlation_limits = (
            _number(parameters, "correlation_limit", 0.80),
            _number(parameters, "correlation_relaxed_limit", 0.90),
            1.01,
        )
        self.events: List[Dict[str, Any]] = []

    @staticmethod
    def _pending_sell(account: AccountState, sid: str) -> int:
        return sum(
            order.remaining_quantity
            for order in account.pending_orders.values()
            if order.sid == sid and order.side is Side.SELL
        )

    def _passes_correlation(
        self,
        candidate: _Candidate,
        chosen: Sequence[_Candidate],
        limit: float,
    ) -> bool:
        for existing in chosen:
            correlation = _correlation(
                candidate.residual_returns_60, existing.residual_returns_60
            )
            if correlation is not None and correlation > limit:
                return False
        return True

    def build(
        self,
        signals: Sequence[Signal],
        account: AccountState,
        trade_date: date,
    ) -> RebalancePlan:
        if not signals:
            return RebalancePlan()
        signal_date = signals[0].signal_date
        candidates = self.payload.get(trade_date, {})
        held_sids = sorted(
            {lot.sid for lot in account.positions if lot.remaining_quantity > 0}
        )
        forced = {
            sid
            for sid in held_sids
            if sid not in candidates
            or candidates[sid].liquidity_percentile < self.exit_liquidity
            or candidates[sid].negative_volume_shock
        }
        retained = sorted(
            (
                candidates[sid]
                for sid in held_sids
                if sid in candidates
                and sid not in forced
                and candidates[sid].rank <= self.keep_rank
            ),
            key=lambda item: (item.rank, item.sid),
        )[: self.target_count]
        chosen: List[_Candidate] = list(retained)
        chosen_sids = {item.sid for item in chosen}
        new_count = 0

        for rank_limit in (self.buy_rank, self.keep_rank):
            pool = sorted(candidates.values(), key=lambda item: (item.rank, item.sid))
            for limit in self.correlation_limits:
                for candidate in pool:
                    if len(chosen) >= self.target_count or new_count >= self.max_new:
                        break
                    if (
                        candidate.sid in chosen_sids
                        or candidate.sid in held_sids
                        or candidate.rank > rank_limit
                        or candidate.liquidity_percentile < self.buy_liquidity
                        or candidate.negative_volume_shock
                        or not self._passes_correlation(candidate, chosen, limit)
                    ):
                        continue
                    chosen.append(candidate)
                    chosen_sids.add(candidate.sid)
                    new_count += 1
                    self.events.append(
                        {
                            "signal_date": signal_date.isoformat(),
                            "order_date": trade_date.isoformat(),
                            "sid": candidate.sid,
                            "action": "SELECT_NEW",
                            "rank": candidate.rank,
                            "reason": "frozen_rank_and_residual_correlation",
                            "current_weight": "0",
                            "target_weight": str(self.target_weight),
                            "requested_quantity": 0,
                            "correlation_limit": "NONE" if limit > 1 else str(limit),
                        }
                    )
                if len(chosen) >= self.target_count or new_count >= self.max_new:
                    break
            if len(chosen) >= self.target_count or new_count >= self.max_new:
                break

        base_asset = float(account.total_asset if account.total_asset > 0 else account.cash)
        normal_sell_budget = base_asset * self.turnover_cap
        buy_budget = base_asset * self.turnover_cap
        normal_sold = 0.0
        bought = 0.0
        sell_intents: List[RebalanceOrderIntent] = []
        buy_intents: List[RebalanceOrderIntent] = []

        for sid in held_sids:
            candidate = candidates.get(sid)
            price = candidate.raw_close if candidate is not None else 0.0
            quantity = account.total_quantity(sid) - self._pending_sell(account, sid)
            if quantity <= 0:
                continue
            if candidate is None and sid in forced:
                sell_intents.append(
                    RebalanceOrderIntent(
                        sid=sid,
                        side=Side.SELL,
                        requested_quantity=quantity,
                        reason="pv5_forced_exit",
                        signal_rank=0,
                    )
                )
                continue
            if price <= 0:
                continue
            current_value = quantity * price
            current_weight = current_value / base_asset if base_asset > 0 else 0.0
            if sid not in chosen_sids:
                forced_exit = sid in forced
                sell_value = current_value
                if not forced_exit:
                    sell_value = min(sell_value, max(0.0, normal_sell_budget - normal_sold))
                sell_quantity = min(quantity, int(sell_value / price))
                if sell_quantity > 0:
                    sell_intents.append(
                        RebalanceOrderIntent(
                            sid=sid,
                            side=Side.SELL,
                            requested_quantity=sell_quantity,
                            reason="pv5_forced_exit" if forced_exit else "pv5_buffer_exit",
                            signal_rank=candidate.rank if candidate else 0,
                        )
                    )
                    if not forced_exit:
                        normal_sold += sell_quantity * price
                continue
            if current_weight <= self.band_high:
                continue
            target_value = base_asset * min(self.target_weight, self.max_weight)
            sell_quantity = int(max(0.0, current_value - target_value) / price)
            sell_value = min(sell_quantity * price, max(0.0, normal_sell_budget - normal_sold))
            sell_quantity = int(sell_value / price)
            if sell_quantity > 0:
                sell_intents.append(
                    RebalanceOrderIntent(
                        sid=sid,
                        side=Side.SELL,
                        requested_quantity=sell_quantity,
                        reason="pv5_trim_above_band",
                        signal_rank=candidate.rank,
                    )
                )
                normal_sold += sell_quantity * price

        for candidate in chosen:
            sid = candidate.sid
            price = candidate.raw_close
            current_quantity = account.total_quantity(sid)
            current_value = current_quantity * price
            current_weight = current_value / base_asset if base_asset > 0 else 0.0
            if current_quantity > 0 and current_weight >= self.band_low:
                continue
            target_value = base_asset * min(self.target_weight, self.max_weight)
            buy_value = min(
                max(0.0, target_value - current_value), max(0.0, buy_budget - bought)
            )
            lot_size = self.securities[sid].lot_size
            quantity = int(buy_value / price) // lot_size * lot_size
            if quantity <= 0:
                continue
            buy_intents.append(
                RebalanceOrderIntent(
                    sid=sid,
                    side=Side.BUY,
                    requested_quantity=quantity,
                    reason="pv5_new_rank" if current_quantity == 0 else "pv5_topup_below_band",
                    signal_rank=candidate.rank,
                )
            )
            bought += quantity * price

        for intent in tuple(sell_intents) + tuple(buy_intents):
            candidate = candidates.get(intent.sid)
            price = candidate.raw_close if candidate else 0.0
            current_value = account.total_quantity(intent.sid) * price
            self.events.append(
                {
                    "signal_date": signal_date.isoformat(),
                    "order_date": trade_date.isoformat(),
                    "sid": intent.sid,
                    "action": intent.side.value,
                    "rank": intent.signal_rank,
                    "reason": intent.reason,
                    "current_weight": str(current_value / base_asset if base_asset else 0.0),
                    "target_weight": str(self.target_weight if intent.sid in chosen_sids else 0.0),
                    "requested_quantity": intent.requested_quantity,
                    "correlation_limit": "",
                }
            )
        return RebalancePlan(tuple(sell_intents), tuple(buy_intents))


class CSI500PV5Strategy:
    strategy_id = "csi500_pv5"
    display_name = "中证500纯量价五因子"
    description = "残差动量、量价参与、条件反转、低风险和交易质量五因子"

    def requirements(self, parameters: Mapping[str, Any]) -> StrategyRequirements:
        minimum = _integer(parameters, "minimum_history_sessions", 260)
        regime = _integer(parameters, "regime_percentile_sessions", 252) + 21
        history = max(minimum + 2, regime)
        return StrategyRequirements(
            history,
            (
                "adjusted_open", "adjusted_high", "adjusted_low", "adjusted_close",
                "factor", "volume_lots", "amount", "available_at",
            ),
        )

    @staticmethod
    def _records(
        context: StrategyContext,
        sid: str,
        sessions: Sequence[date],
        decision_time: datetime,
    ) -> List[Optional[DailyResearchRecord]]:
        return [context.data.get(sid, value, decision_time) for value in sessions]

    @staticmethod
    def _returns(closes: Sequence[Optional[float]]) -> List[Optional[float]]:
        result: List[Optional[float]] = [None]
        for previous, current in zip(closes, closes[1:]):
            if previous is None or current is None or previous <= 0 or current <= 0:
                result.append(None)
            else:
                result.append(math.log(current / previous))
        return result

    def _regime(
        self,
        records: Sequence[Optional[DailyResearchRecord]],
        parameters: Mapping[str, Any],
    ) -> float:
        closes = [_finite(record.adjusted_close) if record else None for record in records]
        if len(closes) < 273 or any(value is None for value in closes[-273:]):
            return 0.0
        values = [float(value) for value in closes]
        ma20 = sum(values[-20:]) / 20.0
        ma60 = sum(values[-60:]) / 60.0
        ma120 = sum(values[-120:]) / 120.0
        returns = self._returns(values)
        rv_values: List[float] = []
        for endpoint in range(len(values) - 252, len(values)):
            window = [value for value in returns[endpoint - 19 : endpoint + 1] if value is not None]
            if len(window) == 20:
                rv_values.append(pstdev(window) * math.sqrt(252.0))
        if not rv_values:
            return 0.0
        current_rv = rv_values[-1]
        percentile = sum(value <= current_rv for value in rv_values) / len(rv_values)
        indicators = (
            1.0 if values[-1] > ma120 else 0.0,
            1.0 if ma20 > ma60 else 0.0,
            1.0 if percentile < _number(parameters, "regime_vol_percentile", 0.70) else 0.0,
        )
        return sum(indicators) / 3.0

    def generate(
        self,
        context: StrategyContext,
        parameters: Mapping[str, Any],
    ) -> StrategyResult:
        requirements = self.requirements(parameters)
        timezone = ZoneInfo(context.timezone_name)
        session_index = {value: index for index, value in enumerate(context.all_sessions)}
        benchmark_sid = str(parameters.get("benchmark_sid", "SH000905")).upper()
        mad_scale = _number(parameters, "mad_scale", 3.5)
        epsilon = _number(parameters, "epsilon", 1e-12)
        minimum_history = _integer(parameters, "minimum_history_sessions", 260)
        minimum_valid_60 = _integer(parameters, "minimum_valid_last_60", 50)
        beta_sessions = _integer(parameters, "beta_sessions", 252)
        beta_minimum = _integer(parameters, "beta_minimum_observations", 160)
        beta_clip_low = _number(parameters, "beta_clip_low", -0.5)
        beta_clip_high = _number(parameters, "beta_clip_high", 3.0)
        minimum_factors = _integer(parameters, "minimum_valid_factors", 4)

        generated: Dict[date, Sequence[Signal]] = {}
        payload: Dict[date, Mapping[str, _Candidate]] = {}
        factor_rows: List[Dict[str, Any]] = []
        issues: List[StrategyQualityIssue] = []

        for order_date in context.order_dates:
            signal_date = context.order_to_signal_date[order_date]
            signal_index = session_index[signal_date]
            if signal_index + 1 < requirements.history_sessions:
                continue
            start_index = max(0, signal_index - requirements.history_sessions + 1)
            history_dates = context.all_sessions[start_index : signal_index + 1]
            decision_time = datetime.combine(signal_date, time(15, 30), tzinfo=timezone)
            benchmark_records = self._records(
                context, benchmark_sid, history_dates, decision_time
            )
            benchmark_closes = [
                _finite(record.adjusted_close) if record else None
                for record in benchmark_records
            ]
            benchmark_returns = self._returns(benchmark_closes)
            regime_g = self._regime(benchmark_records, parameters)
            weights = (
                0.20 + 0.15 * regime_g,
                0.15 + 0.05 * regime_g,
                0.10,
                0.45 - 0.20 * regime_g,
                0.10,
            )

            raw: Dict[str, Dict[str, Any]] = {}
            members = context.members_by_signal_date[signal_date]
            for sid in members:
                records = self._records(context, sid, history_dates, decision_time)
                closes = [_finite(record.adjusted_close) if record else None for record in records]
                amounts = [_finite(record.amount) if record else None for record in records]
                valid_history = sum(value is not None and value > 0 for value in closes)
                valid_last60 = sum(
                    value is not None and value > 0 for value in closes[-60:]
                )
                if valid_history < minimum_history or valid_last60 < minimum_valid_60:
                    continue
                stock_returns = self._returns(closes)
                paired = [
                    (stock_returns[index], benchmark_returns[index])
                    for index in range(max(1, len(records) - beta_sessions - 1), len(records) - 1)
                    if stock_returns[index] is not None and benchmark_returns[index] is not None
                ]
                if len(paired) < beta_minimum:
                    continue
                stock_mean = sum(float(pair[0]) for pair in paired) / len(paired)
                market_mean = sum(float(pair[1]) for pair in paired) / len(paired)
                covariance = sum(
                    (float(stock) - stock_mean) * (float(market) - market_mean)
                    for stock, market in paired
                )
                variance = sum((float(market) - market_mean) ** 2 for _, market in paired)
                if variance <= 0:
                    continue
                beta = max(beta_clip_low, min(beta_clip_high, covariance / variance))
                residuals: List[Optional[float]] = [
                    None
                    if stock is None or market is None
                    else float(stock) - beta * float(market)
                    for stock, market in zip(stock_returns, benchmark_returns)
                ]
                residual60 = residuals[-60:]
                if any(value is None for value in residual60):
                    continue
                residual60_values = [float(value) for value in residual60]
                residual_sigma60 = pstdev(residual60_values)

                momentum_window = residuals[-120:-20]
                trend_window = residuals[-60:-5]
                if any(value is None for value in momentum_window + trend_window):
                    continue
                momentum_values = [float(value) for value in momentum_window]
                trend_values = [float(value) for value in trend_window]
                momentum_raw = sum(momentum_values) / (
                    pstdev(momentum_values) * math.sqrt(len(momentum_values)) + epsilon
                )
                trend_raw = sum(trend_values) / (
                    sum(abs(value) for value in trend_values) + epsilon
                )

                q_values: List[Optional[float]] = []
                for index in range(len(amounts)):
                    amount = amounts[index]
                    window = [
                        value for value in amounts[max(0, index - 59) : index + 1]
                        if value is not None and value > 0
                    ]
                    if amount is None or amount <= 0 or not window:
                        q_values.append(None)
                    else:
                        q_values.append(max(0.1, min(3.0, amount / median(window))))
                signed_values: List[float] = []
                close_pressure_values: List[float] = []
                q_sum = 0.0
                for index in range(len(records) - 20, len(records)):
                    record = records[index]
                    residual = residuals[index]
                    q_value = q_values[index]
                    if record is None or residual is None or q_value is None:
                        continue
                    high = _finite(record.adjusted_high)
                    low = _finite(record.adjusted_low)
                    close = _finite(record.adjusted_close)
                    signed_values.append((1.0 if residual > 0 else -1.0 if residual < 0 else 0.0) * q_value)
                    q_sum += q_value
                    if high is not None and low is not None and close is not None and high > low:
                        clv = (2.0 * close - high - low) / (high - low)
                        close_pressure_values.append(clv * q_value)
                signed_raw = sum(signed_values) / (q_sum + epsilon) if q_sum else None
                pressure_raw = (
                    sum(close_pressure_values) / (q_sum + epsilon)
                    if q_sum and close_pressure_values
                    else None
                )

                reversal_values = residuals[-5:]
                reversal_raw = (
                    -sum(float(value) for value in reversal_values)
                    if all(value is not None for value in reversal_values)
                    else None
                )
                downside = math.sqrt(
                    sum(min(value, 0.0) ** 2 for value in residual60_values)
                    / len(residual60_values)
                ) * math.sqrt(252.0)
                idio = residual_sigma60 * math.sqrt(252.0)
                close60 = [float(value) for value in closes[-60:] if value is not None]
                peak = close60[0]
                mdd = 0.0
                for value in close60:
                    peak = max(peak, value)
                    mdd = min(mdd, value / peak - 1.0)
                impact_values = [
                    abs(float(residuals[index])) / (float(q_values[index]) + 0.1)
                    for index in range(len(records) - 20, len(records))
                    if residuals[index] is not None and q_values[index] is not None
                ]
                amount60 = [value for value in amounts[-60:] if value is not None and value > 0]
                if len(impact_values) < 15 or len(amount60) < minimum_valid_60:
                    continue
                impact = median(impact_values)
                volume_stability = -pstdev([math.log(value + 1.0) for value in amount60])
                adv20 = median([value for value in amounts[-20:] if value is not None and value > 0])
                current = records[-1]
                if current is None or current.factor is None or current.factor <= 0:
                    continue
                adjusted_close = _finite(current.adjusted_close)
                factor = _finite(current.factor)
                if adjusted_close is None or factor is None:
                    continue
                raw_close = adjusted_close / factor
                current_q = q_values[-1]
                high = _finite(current.adjusted_high)
                low = _finite(current.adjusted_low)
                close = _finite(current.adjusted_close)
                current_clv = (
                    (2.0 * close - high - low) / (high - low)
                    if high is not None and low is not None and close is not None and high > low
                    else 0.0
                )
                negative_shock = bool(
                    residuals[-1] is not None
                    and residual_sigma60 > 0
                    and float(residuals[-1]) < -2.5 * residual_sigma60
                    and current_q is not None
                    and current_q > 2.0
                    and current_clv < -0.5
                )
                raw[sid] = {
                    "beta": beta, "adv20": adv20, "logadv": math.log(adv20 + 1.0),
                    "momentum_raw": momentum_raw, "trend_raw": trend_raw,
                    "signed_raw": signed_raw, "pressure_raw": pressure_raw,
                    "reversal_raw": reversal_raw, "idio": idio, "downside": downside,
                    "mdd": mdd, "impact": impact, "stability": volume_stability,
                    "raw_close": raw_close, "negative_shock": negative_shock,
                    "residual60": tuple(residual60_values),
                }

            adv_exposure = {sid: (values["logadv"],) for sid, values in raw.items()}
            liquidity_ranks = _average_ranks({sid: values["adv20"] for sid, values in raw.items()})
            liquidity = {
                sid: (rank - 0.5) / len(liquidity_ranks)
                for sid, rank in liquidity_ranks.items()
            } if liquidity_ranks else {}
            momentum_z = _transform({sid: value["momentum_raw"] for sid, value in raw.items()}, adv_exposure, mad_scale)
            trend_z = _transform({sid: value["trend_raw"] for sid, value in raw.items()}, adv_exposure, mad_scale)
            signed_z = _transform({sid: value["signed_raw"] for sid, value in raw.items() if value["signed_raw"] is not None}, adv_exposure, mad_scale)
            pressure_z = _transform({sid: value["pressure_raw"] for sid, value in raw.items() if value["pressure_raw"] is not None}, adv_exposure, mad_scale)
            reversal_z = _transform({sid: value["reversal_raw"] for sid, value in raw.items() if value["reversal_raw"] is not None}, adv_exposure, mad_scale)
            idio_z = _transform({sid: -value["idio"] for sid, value in raw.items()}, None, mad_scale)
            downside_z = _transform({sid: -value["downside"] for sid, value in raw.items()}, None, mad_scale)
            mdd_z = _transform({sid: value["mdd"] for sid, value in raw.items()}, None, mad_scale)
            impact_z = _transform({sid: -value["impact"] for sid, value in raw.items()}, adv_exposure, mad_scale)
            stability_z = _transform({sid: value["stability"] for sid, value in raw.items()}, adv_exposure, mad_scale)

            primary: Dict[str, Dict[str, Optional[float]]] = {}
            q_base: Dict[str, float] = {}
            for sid, values in raw.items():
                momentum = _weighted((momentum_z.get(sid), trend_z.get(sid)), (0.7, 0.3))
                participation = _weighted((signed_z.get(sid), pressure_z.get(sid)), (0.6, 0.4))
                gate = max(0.0, min(1.0, ((momentum or 0.0) + 0.5) / 1.5))
                reversal = reversal_z.get(sid)
                reversal = None if reversal is None else reversal * gate
                low_risk = _weighted((idio_z.get(sid), downside_z.get(sid), mdd_z.get(sid)), (0.45, 0.30, 0.25))
                quality_base = _weighted((impact_z.get(sid), stability_z.get(sid)), (0.7, 0.3))
                if quality_base is not None:
                    q_base[sid] = quality_base
                primary[sid] = {
                    "momentum": momentum,
                    "participation": participation,
                    "reversal_pre": reversal,
                    "low_risk": low_risk,
                }
            reversal_final = _transform(
                {sid: values["reversal_pre"] for sid, values in primary.items() if values["reversal_pre"] is not None},
                adv_exposure, mad_scale,
            )
            q_exposure = {
                sid: (raw[sid]["logadv"], raw[sid]["idio"])
                for sid in q_base
            }
            quality_final = _transform(q_base, q_exposure, mad_scale)
            base_scores: Dict[str, float] = {}
            factor_values: Dict[str, Tuple[Optional[float], ...]] = {}
            penalties: Dict[str, float] = {}
            for sid, values in primary.items():
                factors = (
                    values["momentum"], values["participation"], reversal_final.get(sid),
                    values["low_risk"], quality_final.get(sid),
                )
                factor_values[sid] = factors
                if sum(value is not None for value in factors) < minimum_factors:
                    continue
                base = _weighted(factors, weights)
                assert base is not None
                momentum = factors[0] or 0.0
                participation = factors[1] or 0.0
                penalty = min(max(momentum, 0.0) * max(-participation, 0.0), 4.0) * 0.08
                base_scores[sid] = base - penalty
                penalties[sid] = penalty
            final_scores = _transform(base_scores, adv_exposure, mad_scale)
            ordered = sorted(final_scores.items(), key=lambda item: (-item[1], item[0]))
            signals: List[Signal] = []
            candidate_map: Dict[str, _Candidate] = {}
            for rank, (sid, score) in enumerate(ordered, start=1):
                signals.append(
                    Signal(
                        signal_date=signal_date,
                        decision_time=decision_time,
                        sid=sid,
                        raw_score=Decimal(str(base_scores[sid])),
                        normalized_score=Decimal(str(score)),
                        rank=rank,
                        model_name="CSI500_PV5",
                        model_version=context.model_version,
                        feature_set_version=context.feature_set_version,
                    )
                )
                values = raw[sid]
                candidate_map[sid] = _Candidate(
                    sid, rank, values["raw_close"], liquidity[sid],
                    values["negative_shock"], values["residual60"],
                )
                factors = factor_values[sid]
                factor_rows.append(
                    {
                        "feature_date": signal_date.isoformat(), "order_date": order_date.isoformat(),
                        "sid": sid, "beta": values["beta"], "adv20": values["adv20"],
                        "liquidity_percentile": liquidity[sid], "momentum": factors[0],
                        "participation": factors[1], "reversal": factors[2],
                        "low_risk": factors[3], "quality": factors[4],
                        "base_score": base_scores[sid], "divergence_penalty": penalties[sid],
                        "final_score": score, "rank": rank,
                        "valid_factor_count": sum(value is not None for value in factors),
                        "negative_volume_shock": values["negative_shock"],
                        "regime_g": regime_g, "weight_m": weights[0], "weight_f": weights[1],
                        "weight_r": weights[2], "weight_l": weights[3], "weight_q": weights[4],
                    }
                )
            generated[order_date] = tuple(signals)
            payload[order_date] = candidate_map
            excluded = len(members) - len(signals)
            if excluded:
                issues.append(
                    StrategyQualityIssue(
                        "PV5_HISTORY_OR_FACTOR_EXCLUDED", signal_date, "", "WARNING",
                        "{} members failed minimum history or four-of-five factor coverage".format(excluded),
                    )
                )

        return StrategyResult(
            signals_by_order_date=generated,
            quality_issues=tuple(issues),
            metadata={
                "history_sessions": requirements.history_sessions,
                "factor_names": ["M", "F", "R", "L", "Q"],
                "rebalance_mode": "buffered_target_positions",
            },
            portfolio_payload=payload,
            artifact_tables={"factor_scores.csv": factor_rows},
            artifact_schemas={"factor_scores.csv": FACTOR_SCHEMA},
        )

    def create_rebalance_planner(
        self,
        result: StrategyResult,
        securities: Mapping[str, Security],
        parameters: Mapping[str, Any],
    ) -> PV5RebalancePlanner:
        return PV5RebalancePlanner(result.portfolio_payload, securities, parameters)

    def build_evaluation_artifacts(
        self,
        result: StrategyResult,
        records: Mapping[Tuple[str, date], DailyResearchRecord],
        all_sessions: Sequence[date],
        benchmark_sid: str,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Evaluate frozen factors with future labels after signal generation."""
        by_date: Dict[date, List[Mapping[str, Any]]] = {}
        for row in result.artifact_tables.get("factor_scores.csv", ()):
            feature_date = date.fromisoformat(str(row["feature_date"]))
            by_date.setdefault(feature_date, []).append(row)
        session_index = {value: index for index, value in enumerate(all_sessions)}
        factor_names = ("momentum", "participation", "reversal", "low_risk", "quality", "final_score")
        rows: List[Dict[str, Any]] = []
        for feature_date, factor_rows in sorted(by_date.items()):
            index = session_index[feature_date]
            for horizon in (5, 10, 20):
                if index + horizon >= len(all_sessions) or index + 1 >= len(all_sessions):
                    continue
                start_date = all_sessions[index + 1]
                end_date = all_sessions[index + horizon]
                benchmark_start = records.get((benchmark_sid, start_date))
                benchmark_end = records.get((benchmark_sid, end_date))
                if benchmark_start is None or benchmark_end is None:
                    continue
                benchmark_open = _finite(benchmark_start.adjusted_open)
                benchmark_end_open = _finite(benchmark_end.adjusted_open)
                if (
                    benchmark_open is None or benchmark_end_open is None
                    or benchmark_open <= 0 or benchmark_end_open <= 0
                ):
                    continue
                benchmark_return = math.log(benchmark_end_open / benchmark_open)
                labels: Dict[str, float] = {}
                for factor_row in factor_rows:
                    sid = str(factor_row["sid"])
                    start = records.get((sid, start_date))
                    end = records.get((sid, end_date))
                    if start is None or end is None:
                        continue
                    start_open = _finite(start.adjusted_open)
                    end_open = _finite(end.adjusted_open)
                    if start_open is None or end_open is None or start_open <= 0 or end_open <= 0:
                        continue
                    labels[sid] = (
                        math.log(end_open / start_open)
                        - float(factor_row["beta"]) * benchmark_return
                    )
                for factor_name in factor_names:
                    values = {
                        str(row["sid"]): float(row[factor_name])
                        for row in factor_rows
                        if row[factor_name] is not None and str(row["sid"]) in labels
                    }
                    if len(values) < 20:
                        continue
                    factor_rank = _average_ranks(values)
                    label_rank = _average_ranks({sid: labels[sid] for sid in values})
                    ordered_sids = sorted(values)
                    rank_ic = _correlation(
                        [factor_rank[sid] for sid in ordered_sids],
                        [label_rank[sid] for sid in ordered_sids],
                    )
                    ordered = sorted(values, key=lambda sid: (values[sid], sid))
                    group_size = max(1, len(ordered) // 10)
                    bottom = ordered[:group_size]
                    top = ordered[-group_size:]
                    spread = (
                        sum(labels[sid] for sid in top) / len(top)
                        - sum(labels[sid] for sid in bottom) / len(bottom)
                    )
                    rows.append(
                        {
                            "feature_date": feature_date.isoformat(),
                            "horizon_sessions": horizon,
                            "factor": factor_name,
                            "observation_count": len(values),
                            "rank_ic": "" if rank_ic is None else rank_ic,
                            "top_minus_bottom": spread,
                        }
                    )
        return rows, FACTOR_EVALUATION_SCHEMA
