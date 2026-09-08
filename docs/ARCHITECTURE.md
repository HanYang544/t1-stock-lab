# 架构

## 原则与数据流

系统按单向职责链工作：PIT 数据 → 股票池/特征 → 固化信号 → 目标组合 → 订单 → 执行快照/成交 → 分批账户 → 每日估值/产物。执行层不能向前反向修改特征、股票池或信号。

## 分层职责

### 数据层与 PIT

`domain.py` 定义 `DailyBar`、`PointInTimeRecord`，`pit.py` 统一执行 `available_at <= decision_time`。数据层不生成组合，不猜测成交；行情快照直接携带涨跌停价格或明确可交易结果。

`qlib_adapter.py` 是可选真实数据适配层：读取历史成分和日频字段，使用版本化策略赋予 `available_at`，将复权价还原为执行原始价，并把缺失价格、无效 factor、零成交量转换为明确不可交易状态。它不把未知涨跌停状态伪装成已知字段。

`daily_data.py` 定义不依赖执行约束的 `DailyPriceRecord`；`baostock_adapter.py` 封装可选 SDK、进程隔离、超时和重试；`daily_sync.py` 负责历史/增量采集、覆盖和单位校验；`daily_store.py` 以事务发布不可变 SQLite 快照，并按截止时间提供离线研究读取。旧快照和原始响应保持可追溯。详情见 [BaoStock 数据说明](BAOSTOCK_DAILY.md)。这条路径目前不生成成交快照，也不接管 Qlib 回测。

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

新增 `OrderManager` 作为新执行路径的串行账户所有者：从明确的订单、历史规则和成交输入进行预占与状态迁移，使用候选状态和事件日志提交；账户和订单对外为读取副本。`journal_audit.py` 不调用原账本、订单管理器或其费用函数，从业务输入独立重建现金/冻结/批次并逐事件检查。新接口已经由 `orders-demo` 验收，主日频回测循环尚待迁移，详见 [ORDER_ACCOUNT.md](ORDER_ACCOUNT.md)。

### 回测层

`EventDrivenBacktester` 固定执行公司行为空接口、pending 卖出、计划退出、上一交易日信号买入、估值、对账和记录。批次是否可卖由日期派生，不能通过事件重排解锁。

### 评估层

`evaluation.py` 从只读 NAV 和成交记录计算收益、回撤、波动、零利率 Sharpe、成交额与费用。短样本年化指标只用于接口验证；评估层不得回写交易状态。基准归因尚未实现。

### 实验追踪层

`artifacts.py` 写 CSV 与 `run_manifest.json`，记录配置哈希、代码/数据/模型/组合/执行版本及 Git 状态。它只观察运行，不改变业务决策。

## 依赖方向

`domain/calendar/pit` 是底层；`features/universe/signals` 依赖领域对象；`portfolio` 依赖信号与账户只读状态；`execution` 依赖账户账本；`backtest` 负责编排；`demo/artifacts/CLI` 位于最外层。领域层不导入回测或 CLI，避免循环依赖。
