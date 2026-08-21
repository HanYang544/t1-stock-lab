# 架构

## 原则与数据流

系统按单向职责链工作：PIT 数据 → 股票池/特征 → 固化信号 → 目标组合 → 订单 → 执行快照/成交 → 分批账户 → 每日估值/产物。执行层不能向前反向修改特征、股票池或信号。

## 分层职责

### 数据层与 PIT

`domain.py` 定义 `DailyBar`、`PointInTimeRecord`，`pit.py` 统一执行 `available_at <= decision_time`。数据层不生成组合，不猜测成交；行情快照直接携带涨跌停价格或明确可交易结果。

`qlib_adapter.py` 是可选真实数据适配层：读取历史成分和日频字段，使用版本化策略赋予 `available_at`，将复权价还原为执行原始价，并把缺失价格、无效 factor、零成交量转换为明确不可交易状态。它不把未知涨跌停状态伪装成已知字段。

### 股票池层

`universe.py` 区分 `ResearchUniverse`、`SignalUniverse`、`TradableUniverse`。前两者以 feature/decision 时间构造；后者只服务订单执行。D+1 可交易性不能进入 D 日选股。

### 特征层

`features.py` 保存 `FeatureDefinition` 和 `ret_1`、`ret_5`、`volatility_5`、`amount_mean_5` 的因果计算。它只按交易日排序并向后取窗口，不做填充未来值。

### 标签层与模型层

第一阶段未实现标签生成和训练模型。边界是：未来收益只属于标签，不能进入同一时点特征；模型只能接收已通过 PIT 守卫的数据。演示使用预计算规则分数，不声称已实现机器学习。

### 信号层

`Signal` 是 frozen dataclass，明确 `signal_date`、`decision_time`、模型和特征版本。信号层不读取 D+1 行情，不决定成交。

### 策略层

`strategies/base.py` 定义 `SelectionStrategy`、`StrategyContext` 和 `StrategyResult`；`strategies/registry.py` 只允许显式注册的稳定策略ID。策略通过 `PointInTimeResearchView` 读取研究记录，每次读取都必须携带 `decision_time` 并执行 `available_at <= decision_time`，上下文不暴露执行快照、账户、订单或成交。

策略输出仍要经过运行器的统一契约校验：`signal_date` 必须是 `order_date` 的上一交易日、`decision_time` 必须有时区并落在信号日、同批证券和从1开始的排名不得重复。当前 `strategies/momentum.py` 是独立的截面动量实现，`strategies/pv5.py` 实现纯量价五因子和只消费冻结D日数据的调仓规划器。

### 组合层

`TopKEqualWeightBuilder` 为简单策略生成 `TargetPosition`。`RebalancePlanner` 为缓冲型策略生成分方向 `RebalanceOrderIntent`。两者都不能生成 `Fill`、直接扣款或读取D+1执行快照；后者只能使用冻结信号和开盘前账户状态。

### 执行层

`ExecutionSnapshot` 明确给出 `reference_price`、`can_buy`、`can_sell`、最大数量和原因。`ExecutionSimulator` 处理停牌、限制、部分成交、滑点和注入的 `FeeModel`。它不推断历史涨跌停比例，也不修改信号。

`wondertrader/` 是可选的外部执行后端，不取代上述审计引擎。`contracts.py` 校验并冻结已有 `signals.csv`；`workspace.py` 把证券、交易日、费用和行情转换成隔离的 WonderTrader CSV 工作区；`FrozenRankSelStrategy` 通过 SEL 的目标持仓接口提交 D+1 目标；`runner.py` 驱动原生引擎并规范化产物。这个后端不得导入具体选股算法，也不得把 D+1 原生 bar 回传给策略用于重排。

期货 CTA 是同一可选后端下的独立边界：`cta_workspace.py` 生成期货品种、分月合约、保证金率、主力映射和合成 m5 数据；`cta_strategy.py` 只消费已闭合 bar，按资金与保证金上限生成正/负目标手数；`cta_runner.py` 驱动 `ET_CTA`、审计 T+0/多空/换月映射并规范化产物。CTA 不导入 `AccountState/PositionLot`，也不复用股票的 `sellable_from`。

### 账户层

`AccountState` 用 `Decimal` 记录现金/费用，以整数记录股数；`PositionLot` 保存买入日和按交易所日历计算的 `sellable_from`。`AccountLedger` FIFO 消耗可卖批次。账户不构建排名或目标组合。

### 回测层

`EventDrivenBacktester` 固定执行公司行为空接口、pending 卖出、计划退出/本期调仓意图、上一交易日信号买入、估值、对账和记录。简单策略走固定持有期；规划器策略在调仓日先卖后买。批次是否可卖由日期派生，不能通过事件重排解锁。`holding_sessions` 只对固定持有期模式生效，不改变下一交易日才可卖的 `sellable_from`。

`qlib_runner.py` 是外层应用编排器：解析策略选择、准备PIT研究数据、调用策略、装配组合/执行/账户、运行通用引擎并生成评估产物。`wondertrader/runner.py` 是只消费已固化股票信号的外层回放路径，`wondertrader/cta_runner.py` 是独立期货路径。`real_backtest.py` 仅保留旧导入路径的兼容门面，不再包含策略算法。

### 评估层

`evaluation.py` 从只读 NAV 和成交记录计算收益、回撤、波动、零利率 Sharpe、成交额与费用，并可接收独立的基准净值计算同期基准、算术超额与相对收益。评估层不得回写交易状态；因子暴露和归因尚未实现。

### 实验追踪层

`artifacts.py` 写 CSV 与 `run_manifest.json`，记录配置哈希、代码/数据/模型/组合/执行版本及 Git 状态。它只观察运行，不改变业务决策。

## 依赖方向

`domain/calendar/pit` 是底层；`features/universe/strategies/signals` 依赖领域对象；`portfolio` 依赖信号与账户只读状态；`execution` 依赖账户账本；`backtest` 消费冻结信号并编排交易事件；`qlib_runner/wondertrader/demo/artifacts/CLI` 位于最外层。领域层和引擎层不导入具体策略或 CLI，避免循环依赖。WonderTrader 是可选依赖，导入核心包和运行原有后端均不要求安装 `wtpy`。
