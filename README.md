# t1-stock-lab

`t1-stock-lab` 是一个面向中国 A 股的日频选股与严格 T+1 回测基础设施。第一阶段强调时间语义、逐笔追溯和账户对账，而不是策略收益。项目完全独立于同级的 AlphaCFG 仓库，不复用或修改其业务代码。

## 当前范围

已经实现：timezone-aware 时间、PIT 可用性守卫、交易日历、因果日频示例特征、研究/信号/可交易股票池边界、不可变信号、Top-K 等权与按冻结排名递补、订单/成交、可配置费用和滑点、持仓批次、严格 T+1 账户、pending 卖单、事件循环、CSV 产物、manifest、合成演示、Qlib 历史中证 500 适配器、因果动量基线和自动化测试。

`0.7.0` 在可选 WonderTrader 后端中新增独立期货 CTA 演示：原生 `ET_CTA`、多空、T+0、合约乘数、保证金容量约束和 `CFFEX.IF.HOT` 主力映射。当前期货行情是确定性合成 m5 数据，用于验证闭环而不是评估收益。`0.6.0` 的 A 股 SEL 回放、`0.5.0` 的 `CSI500_PV5` 和经典动量均保持兼容；所有结果都只是研究回测，不代表投资建议。

没有实现：可信的历史涨跌停/停牌原因、原始成分公告时点、财务 PIT 数据、公司行为现金流、生产数据库、机器学习模型、优化器、真实 5 分钟行情成交、真实期货数据适配器、显式换月交易成本、真实券商、实时或分布式系统。公开数据回测结果不构成投资建议。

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
├── src/t1lab/               # 领域、PIT、组合、成交、账户和回测引擎
│   ├── strategies/          # 策略协议、注册表与独立策略实现
│   └── wondertrader/        # 可选 SEL/CTA 原生回放、策略桥和工作区生成器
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

WonderTrader 原生回放需要可选组；当前锁定 `wtpy==0.9.9.3`，并约束 NumPy 1.x 以兼容其二进制扩展：

```bash
python -m pip install -e '.[qlib,wondertrader]'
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

## WonderTrader 可选执行后端

先由任一 T1Lab 策略生成并固化 `signals.csv`，再把同一份不可变排名交给 WonderTrader 的 SEL 引擎：

```bash
PYTHONPATH=src python3 -m t1lab wondertrader-replay \
  --config configs/qlib_csi500.yaml \
  --signals outputs/qlib-csi500-smoke/signals.csv \
  --output outputs/wondertrader-replay
```

桥接层验证每批 `signal_date=D` 的 `order_date` 必须恰为交易日历中的 D+1，且 `decision_time` 必须有时区并属于 D 日。SEL 策略只读取固化排名和 D 日收盘价计算目标数量，不接触 D+1 行情重新打分。股票品种配置使用 `trademode=2`（多头 T+1），并在原生成交后额外检查同一证券是否出现同日开平仓。

当前适配器把每个交易日的原始日线开盘价映射为一个 09:35 合成 m5 事件，因此它适合验证 WonderTrader 生命周期、持仓目标和 T+1 边界，不是基于真实分钟盘口的成交还原。通用回放目前按冻结排名执行 Top-K 等权，不重现 PV5 的缓冲区、相关性和换手规划；如需完整比较，仍以原生 T1Lab 引擎产物为准。

除原生 `funds/trades/positions/signals/closes` 的副本外，输出包括：

- `wondertrader_targets.csv`：SEL 提交的目标仓位及其来源信号；
- `wondertrader_trades.csv`：规范化原生成交；
- `wondertrader_nav.csv`：原生资金曲线；
- `wondertrader_performance.csv`：基础收益、回撤、费用和成交数；
- `wondertrader_callback_trace.csv` 与诊断 CSV：回调和目标计算审计；
- `run_manifest.json`：源 signals 哈希、WonderTrader 版本、事件模型和限制。

## 商品/股指期货 CTA 演示

CTA 与 A 股 T+1 是两个独立时间模型。`cta-demo` 使用 WonderTrader 原生 `ET_CTA`，以合成 `CFFEX.IF.HOT` 五分钟数据运行双移动平均策略：快线高于慢线持有正仓，低于慢线持有负仓，信号只使用已经闭合的 bar。

```bash
PYTHONPATH=src .venv/bin/python -m t1lab cta-demo \
  --config configs/cta_if_demo.yaml \
  --output outputs/cta-if-demo
```

演示配置包含 IF2401/IF2402、每点300元、12%多空保证金率、50%最高保证金占用、开平今费率和一个tick滑点。`hots.json` 在2024-01-12把 `CFFEX.IF.HOT` 从 IF2401 映射到 IF2402；策略审计文件记录实际观察到的分月代码变化。

当前确定性结果为12笔原生成交、3次开多、3次开空、2次当日平仓和1次主力映射变化；初始100万元、最终 `1094606.10`。高收益来自人为构造的趋势段，不能作为实盘或策略有效性证据。

输出包括 `cta_synthetic_bars.csv`、`cta_signals.csv`、`cta_trades.csv`、`cta_margin.csv`、`cta_rolls.csv`、`cta_nav.csv`、`cta_performance.csv`、原生 CSV 副本和 manifest。原生成交仍显示连续代码 `CFFEX.IF.HOT`；当前仅审计主力映射变化，尚未单独生成平旧合约、开新合约及其双边成本。

## 策略作为可选输入

列出当前显式注册的策略：

```bash
PYTHONPATH=src python3 -m t1lab strategies
```

Qlib 配置中的策略部分独立于组合、账户和执行参数：

```json
"strategy": {
  "type": "cross_sectional_momentum",
  "parameters": {
    "lookback_sessions": 120,
    "skip_recent_sessions": 20
  }
}
```

也可以在命令行覆盖配置中的注册策略ID：

```bash
PYTHONPATH=src python3 -m t1lab qlib-backtest \
  --config configs/classic_momentum.yaml \
  --strategy cross_sectional_momentum \
  --output outputs/classic-momentum
```

策略只接收经过 `available_at` 校验的D日研究数据并生成不可变排名；Top-K、订单、费用、T+1、pending、估值和产物仍由回测软件负责。新增策略的接口、注册步骤与边界见 [策略接入指南](docs/STRATEGIES.md)。旧的扁平 `lookback_sessions/skip_recent_sessions` 配置仍可读取，但新配置应使用独立 `strategy` 段。

## 经典 6–1 月动量示例

`configs/classic_momentum.yaml` 选择已注册的 `cross_sectional_momentum` 策略，在每个 D 日只使用约 D-120 至 D-20 的复权收盘收益，对当时有效的中证 500 成分进行排名；每 20 个交易日选择 Top 20，D+1 开盘等权买入并持有 20 个交易日。卖出仍需满足严格 T+1，受限订单继续 pending。

```bash
PYTHONPATH=src python3 -m t1lab qlib-backtest \
  --config configs/classic_momentum.yaml \
  --output outputs/classic-momentum
```

除其他审计产物外，`benchmark.csv` 保存 `SH000905` 的同期复权收盘基准净值；`performance.csv` 同时给出策略、基准、算术超额和相对收益；`cumulative_returns.svg` 给出可缩放的累计收益曲线。默认区间为 2023-08-28 至 2026-07-17，以匹配配置中的 `0.05%` 卖出印花税生效区间，而不是按回测收益选择起点。

## 中证500纯量价五因子

`configs/csi500_pv5.yaml` 实现残差动量 M、量价参与 F、条件反转 R、低风险 L 和交易质量 Q。它使用历史中证500成分和 D 日及以前的 open/high/low/close/volume/amount；个股收益先对 `SH000905` 做滚动 beta 残差化，截面执行 MAD 缩尾、ADV 中性化和秩正态化。市场状态只改变五因子权重，不做指数择时。

组合侧每5个交易日调仓：目标40只、新买前50、持有缓冲到80、每次最多新增6只、2%–3%不交易带、单边常规换手上限15%，并按60日残差相关性依次使用0.80/0.90/无约束三级选择。D+1不能买时保留现金，不根据D+1行情替补或重排。

```bash
PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m t1lab qlib-backtest \
  --config configs/csi500_pv5.yaml \
  --output outputs/csi500-pv5
```

额外产物 `factor_scores.csv` 保存逐期五因子、beta、ADV、市场状态权重和最终排名，`selection_events.csv` 保存相关性放宽和买卖意图，`factor_evaluation.csv` 保存5/10/20日未来残差收益的逐期RankIC与十分位多空差。标签只在事后评估路径生成。用同一区间产物比较两套策略：

```bash
PYTHONPATH=src python3 -m t1lab compare \
  --left outputs/csi500-pv5 --right outputs/classic-momentum \
  --left-label 纯量价五因子 --right-label 经典6-1月动量 \
  --output outputs/strategy-comparison
```

比较命令输出 `performance_comparison.csv`、`daily_comparison.csv` 和 `cumulative_returns_comparison.svg`。
