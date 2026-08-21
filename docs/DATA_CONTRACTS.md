# 数据契约

## 领域对象

- `Security`：`sid, ticker, exchange, board, list_date, delist_date, lot_size`。成员资格必须考虑上市与退市日期。
- `PointInTimeRecord`：`event_time, available_at, ingested_at, source, version`。进入研究路径前执行 PIT 守卫。
- `DailyBar`：`sid, trade_date, open, high, low, close, previous_close, volume, amount, upper_limit, lower_limit, is_suspended, available_at`。价格/金额用 Decimal，股数整数。
- `FeatureDefinition`：`name, version, required_fields, lookback_sessions, frequency, category, description`。
- `Signal`：`signal_date, decision_time, sid, raw_score, normalized_score, rank, model_name, model_version, feature_set_version`，不可变。
- `TargetPosition`：`sid, target_weight, target_value, signal_rank, reason, requested_quantity, original_sid`。
- `RebalanceOrderIntent`：`sid, side, requested_quantity, reason, signal_rank`。它是D日组合决定，不含D+1价格或可交易性。
- `Order`：`order_id, trade_date, sid, side, requested_quantity, remaining_quantity, status, reason, created_at`。状态包括 CREATED/SUBMITTED/PARTIALLY_FILLED/FILLED/REJECTED/CANCELLED/EXPIRED。
- `Fill`：`fill_id, order_id, sid, side, fill_time, quantity, price, commission, tax, slippage`。
- `PositionLot`：`lot_id, sid, buy_date, sellable_from, initial_quantity, remaining_quantity, cost_price`。
- `ExecutionSnapshot`：`sid, trade_date, reference_price, close_price, can_buy, can_sell, maximum_fill_quantity, reject_reason, is_suspended`。
- `AccountState`：`cash, frozen_cash, receivables, positions, pending_orders, market_value, total_asset`。

## 输出文件

所有 CSV 使用 UTF-8、首行为字段名。金额与价格以十进制字符串输出，日期为 ISO `YYYY-MM-DD`，datetime 包含时区偏移。

### `run_manifest.json`

`run_id, created_at, project_version, git_commit, git_dirty, config_path, config_hash, data_version, feature_set_version, model_version, portfolio_version, execution_version, initial_cash, start_date, end_date`。Qlib 策略另含 `strategy_id, strategy_name, strategy_parameters, strategy_metadata, lookback_sessions, skip_recent_sessions, rebalance_every_sessions, holding_sessions, benchmark_sid, visualization_files`。`strategy_id` 是注册表规范ID；`strategy_parameters` 是原始策略输入；`strategy_metadata` 是策略实际采用并回报的审计参数。`config_hash` 是配置原始字节 SHA-256。

### `signals.csv`

`feature_date, decision_time, signal_date, order_date, sid, raw_score, normalized_score, rank, model_name, model_version, feature_set_version`。这是固化原始排名；执行失败不得修改本文件。

### `orders.csv`

`order_id, signal_date, order_date, last_attempt_date, sid, side, requested_quantity, remaining_quantity, status, reason, created_at, scheduled_exit_date, actual_exit_date, original_sid, target_reason`。状态为运行结束时最终状态，重试历史在 rejections 中。

### `fills.csv`

`fill_id, order_id, sid, side, fill_date, fill_time, quantity, price, commission, tax, slippage`。一笔订单可对应多笔成交。

### `position_lots.csv`

`lot_id, sid, buy_date, sellable_from, scheduled_exit_date, actual_exit_date, initial_quantity, remaining_quantity, cost_price`。完全退出批次仍保留以便审计。

### `daily_positions.csv`

`position_date, lot_id, sid, buy_date, sellable_from, total_quantity, sellable_quantity, locked_quantity, close_price, market_value`。只记录当日剩余数量大于零的批次。

### `daily_nav.csv`

`position_date, cash, frozen_cash, receivables, market_value, total_asset`，每日满足 `total_asset = cash + frozen_cash + receivables + market_value`。

### `rejections.csv`

`order_id, sid, side, order_date, attempt_date, status, reason, remaining_quantity`。同时记录硬拒绝、pending 原因和部分成交的剩余需求，因此名称表达“未完全成交事件”而不只限 REJECTED 状态。

### `pit_records.csv`（Qlib 回测）

`feature_date, available_at, sid, adjusted_open, adjusted_high, adjusted_low, adjusted_close, factor, raw_open, raw_high, raw_low, raw_close, volume_lots, amount, source, version`。`raw_* = adjusted_* / factor`；空字段不得前向或后向填充进信号。

### `universe_membership.csv`（Qlib 回测）

`signal_date, available_at, sid, source, version`。表示每个 D 日真正用于排名的历史有效成分，不是当前成分回填。

### `execution_snapshots.csv`（Qlib 回测）

`trade_date, sid, reference_price, close_price, can_buy, can_sell, maximum_fill_quantity, reject_reason, is_suspended`。参考价为当日原始开盘价；最大数量由 Qlib volume、显式单位乘数和参与率产生。涨跌停状态缺失时不能声称该字段已模拟。

### `data_quality.csv`（Qlib 回测）

`issue_type, feature_date, sid, severity, detail`。既记录逐证券数据异常，也记录整个运行的 availability、成分公告时间和涨跌停信息假设。

### `performance.csv`（Qlib 回测）

`initial_asset, final_asset, total_return, annualized_return, annualized_volatility, sharpe_zero_rate, max_drawdown, trading_sessions, fill_count, gross_traded_value, commission, tax, slippage, benchmark_total_return, benchmark_annualized_return, excess_total_return, relative_total_return`。年化采用 252 个交易日和零无风险利率；`excess_total_return` 是策略与基准总收益的算术差，`relative_total_return=(1+策略收益)/(1+基准收益)-1`。

### `benchmark.csv`（Qlib 回测）

`position_date, sid, adjusted_close, benchmark_nav, daily_return`。默认 `sid=SH000905`；基准以回测首日前一交易日复权收盘归一到初始资产，使首日收益与策略 NAV 的计时区间一致。

### `cumulative_returns.svg`（Qlib 回测）

无第三方绘图库依赖的独立 SVG。横轴为交易日期，纵轴为相对初始资产的累计收益率；同时绘制策略、中证 500 和 0% 参考线，并标注两条曲线的最终累计收益。该图完全由 `daily_nav.csv` 与 `benchmark.csv` 生成，不参与交易决策。

### `factor_scores.csv`（PV5）

`feature_date, order_date, sid, beta, adv20, liquidity_percentile, momentum, participation, reversal, low_risk, quality, base_score, divergence_penalty, final_score, rank, valid_factor_count, negative_volume_shock, regime_g, weight_m, weight_f, weight_r, weight_l, weight_q`。全部字段在D日15:30固化；`order_date` 只是D+1计划执行键。

### `selection_events.csv`（调仓规划策略）

`signal_date, order_date, sid, action, rank, reason, current_weight, target_weight, requested_quantity, correlation_limit`。记录新增选择、相关性阈值放宽和最终买卖意图；执行结果仍以 `orders.csv/fills.csv/rejections.csv` 为准。

### `factor_evaluation.csv`（PV5）

`feature_date, horizon_sessions, factor, observation_count, rank_ic, top_minus_bottom`。标签为D+1开盘至D+5/D+10/D+20开盘的个股对中证500 beta 残差收益，只在信号与交易完成后的评估路径构造；不会写回 `factor_scores.csv`、排名或订单。

### 策略比较产物

`performance_comparison.csv` 逐策略并列主要绩效字段；`daily_comparison.csv` 对齐两个回测的每日资产、累计收益和累计收益差；`cumulative_returns_comparison.svg` 绘制两策略同区间累计收益。比较层只读取已完成产物，不参与回测。

## WonderTrader 回放产物

WonderTrader 后端接受 T1Lab 的既有 `signals.csv`，至少读取 `signal_date, decision_time, order_date, sid, raw_score, normalized_score, rank`。输入文件原样复制到输出目录，SHA-256 写入 manifest；回放不得改写排名。

- `wondertrader_targets.csv`：`signal_date, scheduled_order_date, sid, old_quantity, target_quantity, signal_rank, decision_close`，表示 SEL 桥提交的目标仓位。
- `wondertrader_trades.csv`：`code, time, direction, action, price, quantity, tag, fee`，由原生 `trades.csv` 规范化；`action` 为 `OPEN/CLOSE`。
- `wondertrader_nav.csv`：`position_date, dynamic_pnl, total_asset, fee, close_profit, position_profit`；`total_asset=initial_cash+dynamic_pnl`。
- `wondertrader_performance.csv`：`initial_asset, final_asset, total_return, max_drawdown, trade_count, total_fee`。
- `wondertrader_calculations.csv`：`calculation_date`，记录实际消费冻结排名的日期。
- `wondertrader_calculation_diagnostics.csv`：`calculation_date, ranking_count, dynamic_pnl, equity, desired_count, current_count`。
- `wondertrader_callback_trace.csv`：`calculation_date, calculation_time, has_rankings, cached`，限制数量的回调诊断。
- `wondertrader_native_*.csv`：原生 `funds/positions/signals/trades/closes` 的只读副本，字段由所安装的 WonderTrader 版本定义。

该后端的 `run_manifest.json` 另含 `backtest_backend, wondertrader_version, source_signals_path, source_signals_hash, signal_contract, native_event_start_date, native_data_sentinel_date, t1_contract, strict_t1_same_day_exit_count, execution_event_model, account_reconciliation, fee_model_note`。

## WonderTrader 期货 CTA 产物

- `cta_synthetic_bars.csv`：`date, time, open, high, low, close, volume`。当前为确定性合成 m5 bar，不是市场数据。
- `cta_signals.csv`：`decision_date, decision_time, continuous_code, raw_contract, close, fast_average, slow_average, signal, current_position, target_position, action, forced_flatten`。只使用已闭合 bar。
- `cta_trades.csv`：`code, time, direction, action, price, quantity, tag, fee`。规范化的 WonderTrader 原生成交，方向为 `LONG/SHORT`，动作为 `OPEN/CLOSE`。
- `cta_margin.csv`：`decision_date, decision_time, raw_contract, equity, target_position, margin_ratio, margin_per_contract, required_margin, margin_utilization, capacity_contracts`。`required_margin=abs(target_position)*close*contract_multiplier*margin_ratio`。
- `cta_rolls.csv`：`roll_date, calculation_time, continuous_code, from_contract, to_contract`。第一行为初始映射，后续行为观察到的主力变化。
- `cta_nav.csv`：`position_date, dynamic_pnl, total_asset, fee, close_profit, position_profit`。
- `cta_performance.csv`：`initial_asset, final_asset, total_return, max_drawdown, trade_count, long_open_count, short_open_count, same_day_close_count, roll_count, total_fee, maximum_required_margin, maximum_margin_utilization`。
- `cta_native_*.csv`：原生 funds/positions/signals/trades/closes 副本。当前原生记录使用 `CFFEX.IF.HOT` 连续代码，分月映射以 `cta_rolls.csv` 为准。

CTA manifest 明确记录 `data_source=deterministic synthetic m5 bars; not real market data`，以及乘数、保证金率、主力合约、换月日期、多空和 T+0 审计结果。
