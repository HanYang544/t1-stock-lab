# 严格时间语义

## 一个跨周末示例

假设 D 是 2024-01-04（周四）：

1. D 日 15:30（`decision_time`）使用 D 日及以前、且 `available_at <= 15:30` 的数据。`feature_date=signal_date=2024-01-04`，分数和排名随即固化。
2. D+1 是 2024-01-05（周五）。`order_date=fill_date=buy_date=2024-01-05`。当日执行快照可以拒绝停牌/涨停标的并确定价格和股数，但不能改写 1 月 4 日的排名。
3. 买入批次的 `sellable_from` 是 `next_session(2024-01-05)=2024-01-08`（下周一），不是 1 月 6 日周六。
4. D+2（下一交易所交易日）`scheduled_exit_date=2024-01-08`。若 `can_sell=False`，订单 pending，`actual_exit_date` 为空，持仓不消失、现金不增加。
5. D+3 2024-01-09 再尝试成功，`actual_exit_date=2024-01-09`。每日持仓记录自己的 `position_date`。

## 字段定义

- `feature_date`：特征截面所属交易日。
- `decision_time`：策略可见信息的精确、有时区决策时点。
- `signal_date`：分数和排名固化的交易日。
- `order_date`：订单首次创建交易日。
- `fill_date` / `fill_time`：实际成交日期/时点，可能晚于订单日。
- `buy_date`：持仓批次形成日期。
- `sellable_from`：批次首次允许卖出的交易所交易日。
- `scheduled_exit_date`：策略计划退出日。
- `actual_exit_date`：批次或订单实际完全退出日。
- `position_date`：账户快照归属交易日。
- `available_at`：一条记录对策略真实可用的最早时点。

所有 datetime 必须 timezone-aware，国内市场使用 `Asia/Shanghai`。`event_time` 表示事实发生时点，`ingested_at` 表示系统摄入时点，它们不能替代 `available_at`。

## 可用性不变量

任何特征、股票池、模型或信号输入必须满足：

```text
record.available_at <= decision_time
```

否则抛出 `FutureDataError`。D+1 行情只允许参与停牌、可买/可卖、参考价、数量、费用和滑点，不得用于重排、重新打分或删除历史信号。

## T+1 批次不变量

买入总是新建批次。某日可卖数量是所有 `sellable_from <= trade_date` 批次剩余数量之和；锁定数量来自其余批次。因此同一股票的旧批次可以卖、新批次仍锁定，账户不能只保存一个聚合数量。
