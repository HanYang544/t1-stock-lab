# 当前状态

更新日期：2026-09-08

## 2026-09-08 继续完善：P2 订单/账户核心

- 根据用户要求核对总体方案，并实现下一块订单/账户核心。当前是 P0/P1 日频部分完成、P2 核心合成验收通过；主回测整合、完整历史数据/规则、P3 分钟撮合、P4 公司行为与 P5 外部对照仍未完成。完整矩阵见 [实施进度与剩余验收](20260908_实施进度与剩余验收.md)。
- 新增 `order_contracts.py`、`order_management.py`、`journal_audit.py`、`order_demo.py`，以及 `orders-demo`、`account-audit` 命令。支持 LIMIT/DAY 委托、逐证券逐日规则和生效费用输入、现金/可售批次预占、部分成交累计费用、撤单请求与确认分离、收盘失效、跨日退出意图、幂等、原子状态提交、持久化和重启重放。说明见 [ORDER_ACCOUNT.md](ORDER_ACCOUNT.md)。
- 修复原 `AccountLedger` 超量卖出可能先扣持仓再报错的问题；补上非正股数/非有限价格/负费用/无时区拒绝、重复成交幂等、指定批次及分列过户费。原 `ExecutionSimulator` 增加终态保护及证券一致性检查。
- 独立重建模块不调用新订单管理器、原账本或其费用函数，从初始账户和业务输入重新计算资金、费用、冻结、批次及可售日期；与每个事件保存的实际账户快照比较，并检查事件 ID、序号和哈希。测试已验证篡改费用后即使重算哈希仍能发现账务差异。

### 本次实际验证

- `PYTHONPATH=src python3 -m pytest -q`：**54 passed、2 skipped**；比上一阶段新增 23 项验收。覆盖竞争买单、分批费用、撤单/成交相邻、幂等冲突、超卖原子失败、批次预占顺序、周末/合成长假解锁、跨日退出、新旧规则可用时点、未来事件不改前缀、缺失估值阻断、损坏/保存失败与重启等。2 个真实 Qlib provider 测试仍跳过。
- `PYTHONPATH=src python3 -m t1lab orders-demo --output outputs/orders-demo --calendar-store data/baostock/daily.sqlite3 --calendar-snapshot baostock-20260908T192929-b93a963dd17e`：通过。只复用本地真实日历；价格、边界和费用均为明确合成输入。6 个订单、4 个成交、15 个唯一事件，15 个事件前缀对账通过，重启与连续运行一致。最终现金 `10038.41`、冻结和持仓为零；此数为手算合同检查，不是策略收益。
- 新演示日志哈希：`a71267da9bae36553504c6b8f045e3d40b8e7d95920569484d222f1902b4d730`；状态哈希：`8277d400ffb4971f316ee883001efee3dcbaa8e95e1d7d81eeab8f37d17c0380`。
- `PYTHONPATH=src python3 -m t1lab account-audit --journal outputs/orders-demo/order_journal.json --as-of 2026-09-08 --output outputs/orders-demo/independent_audit.json`：通过，15 个事件，`ok=true`。
- `PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，run_id=`demo-20260908T195626+0800`，最终资产仍为 `112841.0600`。
- `python3 -m mypy --follow-imports=silent` 对本次 8 个新增/修改源文件（account/domain/execution/order_contracts/order_management/journal_audit/order_demo/CLI）检查通过。原 Qlib 依赖/类型问题不在这次范围内，没有声称全项目 Mypy 通过。
- `git diff --check`：通过。

新演示产物在 `outputs/orders-demo/`：委托/成交表、退出意图、业务事件与可重放日志、独立现金/持仓流水、`reconciliation.json`、`independent_audit.json` 和 manifest。详细 API 与限制见 [ORDER_ACCOUNT.md](ORDER_ACCOUNT.md)。单账户串行使用，尚无多写进程控制、分钟容量、现金应付/待上市权益事件或外部交易适配。旧日频策略仍使用原执行循环，没有将全天量成交包装为分钟模拟。

## 2026-09-08 19:29 本地下载再次实测

- 按用户要求再次实际连接 BaoStock，将项目 `data/baostock/daily.sqlite3` 更新至快照 `baostock-20260908T192929-b93a963dd17e`；回取 2026-09-02 至 2026-09-08 的 100 条记录，新增 0、修订 0，数据哈希与前次全量复核一致。
- 本地共 20 只股票、37 个交易日、740 条未复权日线，区间为 2026-07-20 至 2026-09-08；核验通过、覆盖无缺口、740 个唯一证券/日期键。当前 SQLite 文件 2,572,288 字节，包含历次快照与原始返回。
- 新增便于直接查看的 `data/baostock/daily.csv`（184,474 字节、740 行数据），固定上述快照，以 `observed` 模式、截止时间 `2026-09-08T19:29:48.717609+08:00` 导出。更新报告为 `outputs/baostock/latest_manifest.json`，本次完整核验为 `outputs/baostock/download_audit.json`，`ok=true`。
- 本次仅重新读取行情、保存快照/CSV 并记录验证，没有修改业务代码或安装定时任务。

## 2026-09-08 BaoStock 免费日频读取落地

- 按用户最新选择实现日频数据入口：`daily_data.py`、`baostock_adapter.py`、`daily_sync.py`、`daily_store.py`，并增加 `baostock-sync`、`daily-inspect`、`daily-export` 三个命令和 20 只股票的样本配置。使用方式及后续框架边界见 [BAOSTOCK_DAILY.md](BAOSTOCK_DAILY.md)。
- 已实现未复权日线、交易日历、证券基础信息读取；5 个交易日重叠增量和显式全量纠错；SQLite 事务发布、不可变旧快照、原始返回与哈希追溯；代码/日期/状态/价格/单位/覆盖质量校验；显式历史可用时间假设与真实观察时间区分；SDK 子进程超时与重试。失败批次留报告并保留上一个成功快照。
- 本机项目 `.venv` 已安装 `baostock==0.9.3`。最初包安装被沙箱网络及失效代理阻断，允许联网并绕过失效代理后成功；真实 SDK 行情读取已成功。没有修改系统 Python 包或安装常驻调度任务。

### 真实接口结果

| 验证 | 区间 / 结果 |
|---|---|
| 首次历史下载 | 2026-07-20 至 2026-08-31；20 只股票、31 个交易日、620 条；覆盖无缺口 |
| 省略 `--end` 的每日增量 | 自动补至 2026-09-08；回查起点 2026-08-25；新增 120 条、重取未变 100 条、修订 0 条；合计 740 条、37 个交易日 |
| `--full-refresh` | 再取 740 条，新增 0、修订 0；与增量快照的数据 SHA-256 完全一致 |
| 离线 `daily-inspect` | 标准化数据、来源原始返回哈希及 SQLite 完整性核验通过，`ok=true` |
| 离线 `daily-export` | 按 `2026-09-08T18:00:00+08:00` / `historical_assumption` 导出 740 条 CSV |

缓存为 `data/baostock/daily.sqlite3`，最新已核验快照为 `baostock-20260908T181840-e9bc34196a46`。数据 SHA-256：`1232c0adaeba77605a0740ba3d85da8a26e222f45f33a659b90c56192856038d`。报告及导出位于 `outputs/baostock/initial_manifest.json`、`incremental_manifest.json`、`full_refresh_manifest.json`、`audit.json`、`daily.csv`；缓存和产物未纳入 Git。

这 20 只股票是固定数据验收样本，不是历史指数成分；本次真实样本中停牌行数为 0，没有完成真实停复牌、退市、除权等事件窗口验收。相关失败路径与空值处理目前通过合成测试验证。未从本次原始日线生成新策略收益，也未接入分钟撮合或外部平台。

### 代码验证

- `PYTHONPATH=src python3 -m pytest -q`：**31 passed、2 skipped**。新增 16 项测试覆盖精确单位、无效数据、时间截止、历史/增量/修订、保留旧快照、缺口拒绝、上市区间、停牌空价、失败批次原始证据、离线 CLI、哈希损坏与 SDK 挂起清理。两个真实 Qlib provider 测试因本机没有 provider 跳过。
- `PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，最终资产 `112841.0600`，run_id=`demo-20260908T181901+0800`。
- `python3 -m mypy --follow-imports=silent src/t1lab/daily_data.py src/t1lab/daily_store.py src/t1lab/daily_sync.py src/t1lab/baostock_adapter.py src/t1lab/__main__.py`：5 个新增/修改源文件通过。没有声称全项目 Mypy 通过：初次连带检查旧模块时仍报告缺少 Qlib 类型/模块，以及既有 `ResearchPriceRecord` 与可写 `AvailableRecord` 协议的兼容问题。
- `git diff --check`：通过。

## 同日较早：方案设计与本机验证

- 完成 [历史回测贴近模拟盘实施方案](20260908_历史回测贴近模拟盘实施方案.md)，覆盖数据合同、历史规则、订单与冻结、分钟撮合、公司行为、独立对账、外部对照及分阶段验收；同步调整路线图优先顺序。
- 本次只修改方案和状态等文档，没有实现分钟引擎、修改业务代码或接通外部交易接口。
- `PYTHONPATH=src python3 -m pytest -q`：通过，15 passed、2 skipped；两个真实 Qlib provider 相关测试跳过。这是现有代码基线，不是新方案验收结果。
- `PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，最终资产 `112841.0600`；产物在 `outputs/demo`，run_id 为 `demo-20260908T141846+0800`。
- 检查时本地 `data/` 只有 README，没有默认 Qlib provider 或分钟数据；本次未运行真实 Qlib 回测、下载新行情、登录外部平台或执行平台对照。
- 后续从方案 P0 的基线与数据试取开始；数据权限、历史覆盖和参考平台可导出内容尚待核实。

以下已完成事项与历史验证保留自 2026-08-19 的项目记录；其中旧路径、依赖安装和真实数据运行记录不代表本次本机执行结果。

## 已完成

- 新订单/账户核心：现金与批次预占、累计分项费用、撤单/失效、退出意图、原子幂等、日志重放和独立重建；已通过合成验收，待接入主策略循环（2026-09-08 新增）
- BaoStock 免费未复权日线采集、增量/全量更新、交易日历、SQLite 快照与离线研究读取（2026-09-08 新增）
- 第一阶段领域对象、PIT 守卫、因果特征、不可变信号、严格 T+1 分批账户和合成演示
- Qlib 2026-08-18 中国日频 provider 的历史中证 500 成分与行情适配
- 复权研究价格和 `adjusted_price / factor` 原始执行价格双口径
- 15:30 availability 策略、PIT 导出和未来数据拒绝
- 缺失行情/无效 factor/零量的保守不可交易快照
- 5 日因果动量、每日冻结排名、Top-K 等权与冻结排名递补
- D+1 开盘成交、交易日历 D+2 解锁、部分成交和 pending 延迟退出
- 参与率、成交量单位、费用、税费和滑点的配置注入
- 跨日 overdue 批次恢复，避免 pending 覆盖后遗漏退出需求
- 真实数据 PIT、历史成分、执行快照、信号、订单、成交、批次、NAV、质量和绩效产物
- 收益、回撤、波动、零利率 Sharpe、成交额和费用摘要

## 历史验证结果（2026-08-19）

- `python3 -m compileall src`：通过。
- `PYTHONPATH=src python3 -m unittest discover -s tests -v`：通过 15 个并跳过 2 个需要真实 provider 的测试；没有断言失败。
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m unittest discover -s tests -v`：通过，实际执行 17 个测试，0 跳过。
- `PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，最终资产 `112841.0600`。
- `PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m t1lab qlib-backtest --config configs/qlib_csi500.yaml --provider-uri /home/yanghan/t1-stock-lab/data/qlib_cn_public --output outputs/qlib-csi500-smoke`：通过。
- 真实回测执行 20 个交易日、9,996 条信号、389 笔订单、388 笔成交；初始资产 `1000000.00`，最终资产 `877701.1319308934532731935991`。
- `.venv/bin/python -m pip install --no-build-isolation -e .`：初次失败；全新 venv 只有 setuptools 53 且缺少 `wheel`，错误为 `invalid command 'bdist_wheel'`，属于构建环境问题。
- `PYTHONPATH=../AlphaCFG/.venv/lib/python3.9/site-packages .venv/bin/python -m pip install --no-build-isolation -e .`：通过；复用了服务器已有的本地 setuptools/wheel，没有系统安装或网络下载。安装后的 `t1lab demo` 通过。
- `python3 -m pytest -q`：未执行测试，环境缺少 pytest（`No module named pytest`）。同一套测试已由 unittest 全量执行。
- `ruff check .`：未运行，环境中无 `ruff` 命令。
- `mypy src`：未运行，环境中无 `mypy` 命令。

## 尚未完成

真实成分公告时间、可靠历史涨跌停/停牌原因、完整历史费用制度、公司行为现金流、财务 PIT、Parquet/DuckDB 仓库、标签/模型训练、优化器、分钟级成交、容量/基准归因/压力测试、模拟盘和券商接口均未实现。

## 已知限制

- BaoStock `available_at=18:00` 是配置假设，不是供应商原生发布时间；`observed` 必须等本机采集及快照完成，历史研究需显式使用假设模式并固定版本。
- BaoStock 目前只有未复权日线和基础元数据；复权因子、历史成分、历史涨跌停价和公司行为权益尚未接入，不能以原始价跨除权收益替代经济收益。每个快照完整存行，尚未优化全市场多年存储规模。
- `configs/*.yaml` 当前使用 JSON 语法（它是合法 YAML 子集），由标准库读取；尚不接受 YAML 特有语法。
- Qlib 日频字段的 `available_at=15:30` 是显式策略假设，不是上游原生字段。
- 历史成分有效区间存在，但原始调整公告时间缺失。
- 涨跌停状态不可得；当前快照只对缺失行情、无效价格/factor 和零量做保守限制，不从日线猜测封板。
- `volume_share_multiplier=100` 和参与率是可配置口径，仍需用供应商字段定义复核。
- 费用配置是固定演示版本，不代表任意历史日期的真实规则。
- 公司行为当前为空实现；没有复权、分红、拆并股或退市现金处理。
- 绩效已有基础指标，但没有官方中证 500 基准收益和风险归因。
- 20 日真实回测仅用于系统回归；年化收益、波动和 Sharpe 没有策略解释力。

## 下一步

下一批将新订单核心接入回放编排，完成分钟合同、区间结束成交回报、共享容量和残余仓位联动的本地验收；同时补齐研究复权、历史股票池和真实规则/事件样本。公司行为的应收/应付/待上市权益及外部对照仍需独立实施与真实数据验收，模型训练不与这次执行改造绑定。
