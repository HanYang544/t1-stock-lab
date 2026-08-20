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

### 组合层

`TopKEqualWeightBuilder` 只生成 `TargetPosition`。它使用冻结排名；原 Top-K 不可买时仍生成失败尝试，并只按下一冻结排名递补，记录 `original_sid` 和依据。组合层不产生 `Fill` 或直接扣款。

### 执行层

`ExecutionSnapshot` 明确给出 `reference_price`、`can_buy`、`can_sell`、最大数量和原因。`ExecutionSimulator` 处理停牌、限制、部分成交、滑点和注入的 `FeeModel`。它不推断历史涨跌停比例，也不修改信号。

### 账户层

`AccountState` 用 `Decimal` 记录现金/费用，以整数记录股数；`PositionLot` 保存买入日和按交易所日历计算的 `sellable_from`。`AccountLedger` FIFO 消耗可卖批次。账户不构建排名或目标组合。

### 回测层

`EventDrivenBacktester` 固定执行公司行为空接口、pending 卖出、计划退出、上一交易日信号买入、估值、对账和记录。批次是否可卖由日期派生，不能通过事件重排解锁。`holding_sessions` 只决定计划退出日，不改变下一交易日才可卖的 `sellable_from`；计划日与解锁日分别保存。

### 评估层

`evaluation.py` 从只读 NAV 和成交记录计算收益、回撤、波动、零利率 Sharpe、成交额与费用，并可接收独立的基准净值计算同期基准、算术超额与相对收益。评估层不得回写交易状态；因子暴露和归因尚未实现。

### 实验追踪层

`artifacts.py` 写 CSV 与 `run_manifest.json`，记录配置哈希、代码/数据/模型/组合/执行版本及 Git 状态。它只观察运行，不改变业务决策。

## 依赖方向

`domain/calendar/pit` 是底层；`features/universe/signals` 依赖领域对象；`portfolio` 依赖信号与账户只读状态；`execution` 依赖账户账本；`backtest` 负责编排；`demo/artifacts/CLI` 位于最外层。领域层不导入回测或 CLI，避免循环依赖。
