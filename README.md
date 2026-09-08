# t1-stock-lab

`t1-stock-lab` 是一个面向中国 A 股的日频选股与严格 T+1 回测基础设施。第一阶段强调时间语义、逐笔追溯和账户对账，而不是策略收益。项目完全独立于同级的 AlphaCFG 仓库，不复用或修改其业务代码。

## 当前范围

已经实现：timezone-aware 时间、PIT 可用性守卫、交易日历、因果日频示例特征、研究/信号/可交易股票池边界、不可变信号、Top-K 等权与按冻结排名递补、订单/成交、可配置费用和滑点、持仓批次、严格 T+1 账户、pending 卖单、事件循环、CSV 产物、manifest、合成演示、Qlib 历史中证 500 适配器、因果动量基线、BaoStock 免费日线历史/增量采集、SQLite 版本缓存、质量核验与离线读取，以及自动化测试。

没有实现：可信的历史涨跌停/停牌原因、原始成分公告时点、财务 PIT 数据、公司行为现金流、生产数据库、机器学习模型、优化器、5 分钟成交、真实券商、实时或分布式系统。公开数据回测结果不构成投资建议。

## 时间语义

- D 日收盘后，在 `decision_time` 只使用 `available_at <= decision_time` 的记录，生成并固化 `signal_date=D` 的分数和排名。
- D+1 只用执行快照判断是否停牌、能否买卖、成交价、数量、费用和滑点；不得重算 D 日排名。
- D+1 买入形成独立批次，`sellable_from` 是交易日历的下一交易日（D+2），不是自然日加一。周五买入到下周一才可卖。
- 卖出受限时订单进入 pending，持仓与现金保持真实状态，后续交易日继续尝试。

完整定义见 [时间语义](docs/TIME_SEMANTICS.md) 和 [ADR 0001](docs/adr/0001-strict-t1-time-model.md)。

## 订单与账户核心验收

新增独立订单管理器，支持现金/可售批次预占、部分成交累计费用、撤单/失效、跨日退出意图、原子幂等账务、日志恢复和独立账户重建：

```bash
PYTHONPATH=src python3 -m t1lab orders-demo --output outputs/orders-demo
```

演示输出 6 个订单、4 个成交、15 个事件的流水和逐事件对账报告。它使用合成成交输入验收账户过程；旧日频回测尚未迁移到新订单层，分钟撮合也未实现。接口和重放方法见 [订单与账户说明](docs/ORDER_ACCOUNT.md)，距离总体目标的缺口见 [实施进度与剩余验收](docs/20260908_实施进度与剩余验收.md)。

## 目录

```text
t1-stock-lab/
├── configs/                 # JSON 子集 YAML 配置（标准库可读取）
├── docs/                    # 架构、时间、数据契约、路线图和状态
├── outputs/                 # 演示与回测产物（除 .gitkeep 外不提交）
├── src/t1lab/               # 领域、PIT、组合、成交、账户和回测代码
├── tests/unit/              # 因果性、日历、锁仓和对账测试
├── tests/integration/       # pending、停牌、排名和端到端测试
├── AGENTS.md
└── pyproject.toml
```

## 环境与安装

项目兼容 Python 3.9+，核心运行无第三方依赖。

```bash
cd /home/haodong/Projects/t1-stock-lab
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

需要 pytest、Ruff、Mypy 时安装开发组（需要可用的软件源）：

```bash
python -m pip install -e '.[dev]'
```

真实 Qlib 数据回测需要可选组：

```bash
python -m pip install -e '.[qlib]'
```

`data` 与 `model` 可选组用于后续 Parquet/DuckDB 和模型阶段。

## BaoStock 免费日线

安装可选依赖后，一条命令完成初次下载或每日增量更新：

```bash
.venv/bin/python -m pip install -e '.[baostock]'
PYTHONPATH=src .venv/bin/python -m t1lab baostock-sync \
  --config configs/baostock_daily.json --store data/baostock/daily.sqlite3
```

示例配置读取 20 只 A 股，自 2026-07-20 起的未复权日线、交易日历和基础信息。每次更新回查末尾 5 个交易日，整批质量通过后才发布新快照。`daily-inspect` 核验本地数据，`daily-export` 按截止时间导出 CSV；联网只在 `baostock-sync` 发生。

完整命令、每日更新时点、快照/PIT 合同与后续回测边界见 [BaoStock 数据说明](docs/BAOSTOCK_DAILY.md)。日线读取已落地，分钟撮合、公司行为和外部模拟盘一致性仍待实现。

## 测试

零额外依赖的完整测试：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

安装开发组后也可运行：

```bash
python -m pytest -q
ruff check .
mypy src
```

## 合成演示

源码模式：

```bash
PYTHONPATH=src python3 -m t1lab demo \
  --config configs/demo.yaml \
  --output outputs/demo
```

可编辑安装后可省略 `PYTHONPATH=src`。演示覆盖 D 日信号、D+1 买入受限与停牌、冻结排名递补、同日卖出拒绝、D+2 卖出受限和部分成交、D+3 延迟退出。它输出：

- `run_manifest.json`
- `signals.csv`
- `orders.csv`
- `fills.csv`
- `position_lots.csv`
- `daily_positions.csv`
- `daily_nav.csv`
- `rejections.csv`

字段见 [数据契约](docs/DATA_CONTRACTS.md)。下一阶段范围见 [路线图](docs/ROADMAP.md)，当前验证状态见 [状态](docs/STATUS.md)。

## 公开中证 500 回测

下载数据的来源、哈希和覆盖检查见 [data/README.md](data/README.md)，回测假设见 [真实数据说明](docs/REAL_DATA.md)。运行：

```bash
PYTHONPATH=src python3 -m t1lab qlib-backtest \
  --config configs/qlib_csi500.yaml \
  --output outputs/qlib-csi500-smoke
```

默认基线在每个 D 日 15:30 使用当日及过去 5 个交易日的复权收盘价计算动量并固化历史成分排名；D+1 按原始开盘价尝试买入；批次从下一交易日 D+2 起退出。Qlib 原始价按 `adjusted_price / factor` 还原。

除基础逐笔产物外，真实回测额外输出：

- `pit_records.csv`：带假设 `available_at` 的研究记录和原始价格还原结果；
- `universe_membership.csv`：每个 signal_date 实际使用的历史成分；
- `execution_snapshots.csv`：当日明确可交易性、参考价和最大成交量；
- `data_quality.csv`：未能补齐或只能假设的字段；
- `performance.csv`：收益、回撤、波动、费用和成交额摘要。

涨跌停状态没有可靠字段，因此当前版本明确标记 `price_limit_model=unavailable-not-inferred`，不会从单根日线猜测真实封板成交。该限制使结果只能作为研究基础设施验证，不能作为生产级回测。
