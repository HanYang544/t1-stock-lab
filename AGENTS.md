# t1-stock-lab 开发约束

目标：构建可运行、可测试、可扩展、可逐笔追溯的中国 A 股日频选股与严格 T+1 回测基础设施。

- D 日收盘后只用 `available_at <= decision_time` 的数据固化信号；D+1 按固化排名交易；D+1 买入批次从 D+2（下一交易日）起可卖。
- 策略只能通过 `strategies` 的 PIT 研究上下文生成冻结 `Signal`；不得读取执行快照、账户或直接创建订单/成交。
- 禁止未来数据。D+1 行情只能判断可交易性、成交价、数量、费用和滑点，不得改写 D 日分数或排名。
- 持仓必须按批次记录；当天买入当天不可卖，T+1 按交易日历而非自然日计算。
- 修改后至少运行：`PYTHONPATH=src python3 -m pytest -q` 和 `PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`。
- 修改 Qlib 适配器后还要设置 `T1LAB_QLIB_PROVIDER` 运行真实 provider 契约测试，并执行一次 `qlib-backtest` 冒烟。
- 修改 WonderTrader 桥接层后还要运行 `tests.unit.test_wondertrader_bridge`；具备 Qlib provider 与 `wtpy` 时，必须执行 `tests.integration.test_wondertrader_replay` 和一次 `wondertrader-replay` 冒烟。
- 修改期货 CTA 后还要运行 `tests.unit.test_wondertrader_cta` 和隔离进程的 `tests.integration.test_wondertrader_cta_demo`；合成数据不得描述为真实行情，T+0 规则不得混入 A 股 T+1 引擎。
- 不得破坏已有代码或覆盖未提交改动。
- 禁止 `git reset --hard`、`git clean`、强制推送；不要自动提交或推送。
- 完成任务后更新 `docs/STATUS.md`，只记录实际执行的验证结果。
