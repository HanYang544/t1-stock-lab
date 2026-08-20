# 真实数据适配与回测假设

## 可证明的数据

本地 provider 来自 `chenditc/investment_data` 的 2026-08-18 发布包，并通过同发布 manifest 的大小和 SHA-256 验证。它包含 2000-01-04 至 2026-08-18 的交易日历、历史 `csi500.txt` 成分区间和 Qlib 二进制日频字段。

研究使用复权 `open/close`；执行原始价使用 Qlib 文档口径 `adjusted_price / factor`。每个 signal_date 调用历史有效成分，不用 2026 年当前 500 只回填历史。

## 可用时间策略

发布包没有逐记录 `available_at`。当前版本明确假设日频价格、成交量和当日有效成分在 feature_date 的 `15:30 Asia/Shanghai` 可用，策略决策也固定在 15:30。这个假设被写入 PIT CSV、质量报告和 manifest；任何 15:30 前决策都会被 `FutureDataError` 拒绝。

该策略避免 D+1 行情进入 D 日分数，但无法还原指数调整公告的真实发布时间。生产研究需要单独的公告时间数据。

## 执行快照策略

- `reference_price`：当日原始开盘价；`close_price`：当日原始收盘价。
- 行情缺失、factor 无效、价格无效或 volume 为零：`can_buy=False, can_sell=False`。
- 最大成交股数：`volume_lots × volume_share_multiplier × participation_rate`，再按 lot_size 向下取整。
- 默认 `volume_share_multiplier=100`、`participation_rate=5%`，二者都是配置而非隐藏常数。
- 没有可靠涨跌停字段，因此不推断封板状态。manifest 明确记录 `price_limit_model=unavailable-not-inferred`。

默认 2026 区间的卖出印花税配置为 `0.05%`：财政部、税务总局公告自 2023-08-28 起在原 `0.1%` 基础上减半（https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm）。佣金 `0.03%` 和最低 5 元仍是演示假设；过户费尚未单列。因此更换历史区间时必须同时选择相应费用版本，不能把当前配置外推到全部历史。

最后一条会高估某些订单的可成交性，因此结果不是生产级执行回测。若未来取得逐日上/下限价和停牌状态，应通过新的执行快照策略注入并保留版本。

## 基线策略

对每个 D 日历史中证 500 成分计算 `adjusted_close[D] / adjusted_close[D-5] - 1`，按降序固化排名。D+1 等权买入 Top-K，原始 Top-K 不可买时只按冻结排名向后递补；D+1 新批次当天锁定，从下一交易日 D+2 起计划退出。每天重复这一流程。

这是为了穿透数据、信号、组合、执行、账户和产物全链路的简单规则，不是收益策略。默认配置只有 20 个交易日，年化收益、波动和 Sharpe 极不稳定。

## 尚缺的数据

- 历史成分调整公告原始时间；
- 逐日停牌原因、上限价、下限价和封单可成交信息；
- 精确的历史费用制度和过户费变化；
- 公司行为现金流与退市处理；
- 财务数据 `event_time/available_at/ingested_at`；
- 分钟级盘口、成交量曲线和冲击成本。

这些字段缺失时必须出现在 `data_quality.csv`，不能用回测结果反推或静默填充。
