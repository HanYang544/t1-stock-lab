# 策略接入指南

## 模块边界

策略是回测软件的输入，不是账户或成交引擎的一部分。策略只能：

- 声明所需历史交易日和研究字段；
- 通过 `PointInTimeResearchView` 读取 `available_at <= decision_time` 的数据；
- 为每个D日生成带分数和连续排名的冻结 `Signal`；
- 返回数据过滤问题与策略审计元数据。

策略不能读取D+1执行快照、账户现金、持仓、订单状态或成交结果，也不能创建订单、修改费用、绕过T+1或根据买不到的结果重排D日信号。

## 当前可选策略

```bash
PYTHONPATH=src python3 -m t1lab strategies
```

当前内置：

- `cross_sectional_momentum`，别名 `momentum`、`classic_momentum`；
- `csi500_pv5`，别名 `pv5`，实现纯量价五因子和缓冲调仓。

## 配置契约

```json
{
  "strategy": {
    "type": "cross_sectional_momentum",
    "parameters": {
      "lookback_sessions": 120,
      "skip_recent_sessions": 20
    }
  },
  "rebalance_every_sessions": 20,
  "holding_sessions": 20
}
```

`strategy.type` 只能是显式注册的ID或别名，不支持配置任意Python导入路径。`parameters` 完全交给所选策略验证。资金、费用和执行设置属于回测软件配置。简单策略使用 Top-K 与固定持有期；声明调仓规划器的策略可把冻结 D 日排名转为买卖意图，但仍不能访问 D+1 执行快照或直接成交。

优先级是：CLI `--strategy` 覆盖 > `strategy.type` > 旧扁平配置默认 `cross_sectional_momentum`。旧配置仅用于兼容，新策略应使用独立段。

## 新增策略

1. 在 `src/t1lab/strategies/` 新增实际实现。
2. 实现 `SelectionStrategy.requirements()` 和 `generate()`。
3. 在 `build_builtin_registry()` 中显式注册稳定ID；不要使用 `eval` 或任意动态导入。
4. 新建策略配置，只把评分参数放入 `strategy.parameters`。
5. 测试PIT拒绝、D/D+1日期、唯一连续排名、参数错误和确定性信号。
6. 用真实provider执行一次端到端回归，确认策略选择记录在manifest。

最小结构如下：

```python
class MyStrategy:
    strategy_id = "my_strategy"
    display_name = "我的策略"
    description = "策略用途"

    def requirements(self, parameters):
        return StrategyRequirements(
            history_sessions=int(parameters["lookback_sessions"]),
            required_fields=("adjusted_close", "available_at"),
        )

    def generate(self, context, parameters):
        # 只能通过 context.data.get(sid, feature_date, decision_time) 读取数据
        # 返回 {D+1 order_date: [D日冻结Signal, ...]}
        return StrategyResult(signals_by_order_date=signals)
```

程序化实验可以复制内置注册表、注册策略后注入运行器：

```python
registry = build_builtin_registry()
registry.register(MyStrategy)
run_qlib_backtest(config_path, output_dir, strategy_registry=registry)
```

如需让CLI直接识别，则必须把策略加入内置注册表并配套测试、文档和版本号。

## 调仓规划器边界

`RebalancePlanner` 只接收冻结信号、D+1开盘前的账户批次状态和交易日，生成 `RebalanceOrderIntent`。它没有执行快照，因此无法利用D+1涨跌、开盘价、可买性或成交量改写选择。引擎先处理历史pending卖单，再执行本期卖出意图和买入意图；买入仍形成T+1锁定批次。

`CSI500_PV5` 的规划器使用D日冻结的原始收盘价、流动性分位、负向量能冲击和残差相关性，执行保留排名80、买入排名50、相关性分级、最多新增6只、不交易带与换手限制。D+1不可买只造成拒单和现金保留。

动态止损、盘中择时、空头、多账户和需要D+1行情参与选股的逻辑仍不在该边界内。
