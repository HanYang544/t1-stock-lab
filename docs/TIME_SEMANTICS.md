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

## WonderTrader 回放时间线

WonderTrader 桥不在 D+1 生成信号，而是先读取已固化的 T1Lab `signals.csv`。它逐批检查 `order_date == next_session(signal_date)`；SEL 策略在 D+1 根据 D 日 `decision_close` 和冻结排名提交目标仓位。D+1 原生数据只触发目标执行，不能进入评分或排名。

当前日频适配使用每个交易日唯一的 09:35 合成 m5 事件。目标在 D+1 回调中提交后由该事件成交，当日没有第二个成交事件，因此不能用日线数据伪造同日退出；股票品种同时配置 `trademode=2`。运行完成后还会审计原生 `OPEN/CLOSE`，任何同证券同日开平仓都会使回放失败。最后一个 order date 后额外提供一个交易日的数据哨兵，只用于让原生引擎完成生命周期，不生成新排名。

## 期货 CTA 的 T+0 语义

期货 CTA 不使用 A 股的 D/D+1 排名和 `sellable_from`。每个 m5 bar 完全闭合后，双移动平均才在 `decision_date/decision_time` 计算目标；WonderTrader 在后续事件成交。目标手数可为正（多头）、负（空头）或零，同一交易日允许平仓和反向，因此 `cta_trades.csv` 可以合法出现当日 `OPEN` 后的 `CLOSE`。

`CFFEX.IF.HOT` 在 `hots.json` 指定的交易日切换分月映射，策略通过 `stra_get_rawcode` 记录观察到的 IF2401→IF2402。当前原生产物把仓位和成交记在连续代码上，没有把换月拆成显式平旧开新成交；真实换月滑点与双边费用仍属于后续数据/执行阶段。
