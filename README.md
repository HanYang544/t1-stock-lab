# t1-stock-lab

`t1-stock-lab` 是一个面向中国 A 股的日频选股与严格 T+1 回测基础设施。第一阶段强调时间语义、逐笔追溯和账户对账，而不是策略收益。项目完全独立于同级的 AlphaCFG 仓库，不复用或修改其业务代码。

## 当前范围

已经实现：timezone-aware 时间、PIT 可用性守卫、交易日历、因果日频示例特征、研究/信号/可交易股票池边界、不可变信号、Top-K 等权与按冻结排名递补、订单/成交、可配置费用和滑点、持仓批次、严格 T+1 账户、pending 卖单、事件循环、CSV 产物、manifest、合成演示、Qlib 历史中证 500 适配器、因果动量基线和自动化测试。

`0.3.0` 增加按交易日持有、定期调仓、跳过近期收益窗口以及中证 500 基准输出，可运行经典 6–1 月截面动量策略。它是研究基线，不代表有效投资建议。

没有实现：可信的历史涨跌停/停牌原因、原始成分公告时点、财务 PIT 数据、公司行为现金流、生产数据库、机器学习模型、优化器、5 分钟成交、真实券商、实时或分布式系统。公开数据回测结果不构成投资建议。

## 时间语义

- D 日收盘后，在 `decision_time` 只使用 `available_at <= decision_time` 的记录，生成并固化 `signal_date=D` 的分数和排名。
- D+1 只用执行快照判断是否停牌、能否买卖、成交价、数量、费用和滑点；不得重算 D 日排名。
- D+1 买入形成独立批次，`sellable_from` 是交易日历的下一交易日（D+2），不是自然日加一。周五买入到下周一才可卖。
- 卖出受限时订单进入 pending，持仓与现金保持真实状态，后续交易日继续尝试。

完整定义见 [时间语义](docs/TIME_SEMANTICS.md) 和 [ADR 0001](docs/adr/0001-strict-t1-time-model.md)。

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
cd /home/yanghan/t1-stock-lab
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
- `cumulative_returns.svg`：策略与中证 500 的累计收益曲线，可直接用浏览器或 IDE 打开。

涨跌停状态没有可靠字段，因此当前版本明确标记 `price_limit_model=unavailable-not-inferred`，不会从单根日线猜测真实封板成交。该限制使结果只能作为研究基础设施验证，不能作为生产级回测。

## 经典 6–1 月动量示例

`configs/classic_momentum.yaml` 在每个 D 日只使用约 D-120 至 D-20 的复权收盘收益，对当时有效的中证 500 成分进行排名；每 20 个交易日选择 Top 20，D+1 开盘等权买入并持有 20 个交易日。卖出仍需满足严格 T+1，受限订单继续 pending。

```bash
PYTHONPATH=src python3 -m t1lab qlib-backtest \
  --config configs/classic_momentum.yaml \
  --output outputs/classic-momentum
```

除其他审计产物外，`benchmark.csv` 保存 `SH000905` 的同期复权收盘基准净值；`performance.csv` 同时给出策略、基准、算术超额和相对收益；`cumulative_returns.svg` 给出可缩放的累计收益曲线。默认区间为 2023-08-28 至 2026-07-17，以匹配配置中的 `0.05%` 卖出印花税生效区间，而不是按回测收益选择起点。
