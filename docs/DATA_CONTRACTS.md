# 数据契约

## 新订单与账户合同

`OrderRequest`、`SessionOrderRules`、`OrderFeePolicy`、`ManagedOrder`、`ExitIntent` 及事件日志、独立现金/持仓流水见 [ORDER_ACCOUNT.md](ORDER_ACCOUNT.md)。新路径采用 `LIMIT / DAY`、明确生效/失效时间和逐日规则输入，尚未替换下文的旧日频订单 CSV。领域 `Fill` 新增默认零的 `transfer_fee`，在新订单成交表独立列出。

## BaoStock 日频读取合同

新增独立 `DailyPriceRecord`，包括未复权 OHLC/preclose、股数、成交额、当日停牌/ST、事件/假定可用/真实采集时间及源版本。未知历史涨跌停价保持 `None`，不硬填入旧 `DailyBar`。完整字段、SQLite 快照、覆盖校验和 `observed` / `historical_assumption` 两种读取语义见 [BAOSTOCK_DAILY.md](BAOSTOCK_DAILY.md)。

## 领域对象

- `Security`：`sid, ticker, exchange, board, list_date, delist_date, lot_size`。成员资格必须考虑上市与退市日期。
- `PointInTimeRecord`：`event_time, available_at, ingested_at, source, version`。进入研究路径前执行 PIT 守卫。
- `DailyBar`：`sid, trade_date, open, high, low, close, previous_close, volume, amount, upper_limit, lower_limit, is_suspended, available_at`。价格/金额用 Decimal，股数整数。
- `FeatureDefinition`：`name, version, required_fields, lookback_sessions, frequency, category, description`。
- `Signal`：`signal_date, decision_time, sid, raw_score, normalized_score, rank, model_name, model_version, feature_set_version`，不可变。
- `TargetPosition`：`sid, target_weight, target_value, signal_rank, reason, requested_quantity, original_sid`。
- `Order`：`order_id, trade_date, sid, side, requested_quantity, remaining_quantity, status, reason, created_at`。状态包括 CREATED/SUBMITTED/PARTIALLY_FILLED/FILLED/REJECTED/CANCELLED/EXPIRED。
- `Fill`：`fill_id, order_id, sid, side, fill_time, quantity, price, commission, tax, slippage`。
- `PositionLot`：`lot_id, sid, buy_date, sellable_from, initial_quantity, remaining_quantity, cost_price`。
- `ExecutionSnapshot`：`sid, trade_date, reference_price, close_price, can_buy, can_sell, maximum_fill_quantity, reject_reason, is_suspended`。
- `AccountState`：`cash, frozen_cash, receivables, positions, pending_orders, market_value, total_asset`。

## 输出文件

所有 CSV 使用 UTF-8、首行为字段名。金额与价格以十进制字符串输出，日期为 ISO `YYYY-MM-DD`，datetime 包含时区偏移。

### `run_manifest.json`

`run_id, created_at, project_version, git_commit, git_dirty, config_path, config_hash, data_version, feature_set_version, model_version, portfolio_version, execution_version, initial_cash, start_date, end_date`。`config_hash` 是配置原始字节 SHA-256。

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

`feature_date, available_at, sid, adjusted_open, adjusted_close, factor, raw_open, raw_close, volume_lots, amount, source, version`。`raw_open/raw_close = adjusted_price / factor`；空字段不得前向或后向填充进信号。

### `universe_membership.csv`（Qlib 回测）

`signal_date, available_at, sid, source, version`。表示每个 D 日真正用于排名的历史有效成分，不是当前成分回填。

### `execution_snapshots.csv`（Qlib 回测）

`trade_date, sid, reference_price, close_price, can_buy, can_sell, maximum_fill_quantity, reject_reason, is_suspended`。参考价为当日原始开盘价；最大数量由 Qlib volume、显式单位乘数和参与率产生。涨跌停状态缺失时不能声称该字段已模拟。

### `data_quality.csv`（Qlib 回测）

`issue_type, feature_date, sid, severity, detail`。既记录逐证券数据异常，也记录整个运行的 availability、成分公告时间和涨跌停信息假设。

### `performance.csv`（Qlib 回测）

`initial_asset, final_asset, total_return, annualized_return, annualized_volatility, sharpe_zero_rate, max_drawdown, trading_sessions, fill_count, gross_traded_value, commission, tax, slippage`。年化采用 252 个交易日和零无风险利率；短区间不得据此做投资结论。
