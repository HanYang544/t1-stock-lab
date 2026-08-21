# 当前状态

更新日期：2026-08-21

## 已完成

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
- 可配置的交易日持有期；计划退出日与 T+1 `sellable_from` 分离
- 可配置的动量跳过窗口和调仓间隔，经典 6–1 月截面动量配置
- `SH000905` 同期基准净值、基准收益、算术超额和相对收益
- 每次 Qlib 回测自动生成策略与基准的 `cumulative_returns.svg` 累计收益曲线
- `0.4.0` 将 `EventDrivenBacktester`、Qlib运行编排和具体策略拆分：`backtest.py` 只消费冻结信号，`qlib_runner.py` 负责基础设施装配，`real_backtest.py` 保留旧导入兼容
- 新增 `SelectionStrategy`、PIT研究数据视图、策略结果契约和显式注册表；配置与CLI均可选择注册策略
- 截面动量迁移到 `strategies/momentum.py`，旧 `build_momentum_signals` 导入路径和经典结果保持兼容
- 运行器统一校验D/D+1日期、timezone-aware决策时间、证券唯一性和从1开始的连续排名
- manifest 新增 `strategy_id`、`strategy_parameters` 和 `strategy_metadata`，可追溯实际策略输入
- 新增策略列表命令、注入式策略真实provider测试和 `docs/STRATEGIES.md` 接入指南

## 验证结果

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
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m unittest discover -s tests -v`：经典策略与累计收益图扩展后通过 23 个测试，0 跳过。
- `PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m t1lab qlib-backtest --config configs/classic_momentum.yaml --provider-uri /home/yanghan/t1-stock-lab/data/qlib_cn_public --output outputs/classic-momentum`：通过，覆盖 2023-08-28 至 2026-07-17 共 698 个交易日。
- 经典 6–1 月动量：初始资产 `1000000.00`，最终资产 `936735.9298389119417849711760`，总收益 `-6.3264%`，年化 `-2.3319%`，最大回撤 `-27.2792%`，零利率 Sharpe `0.0625`。
- 同期 `SH000905` 基准总收益 `+34.6260%`；策略算术超额 `-40.9524%`、相对收益 `-30.4194%`。共 1,372 笔成交，佣金、税费和滑点合计约 `56087.10`。结果不支持该参数下策略具有超额收益。
- `PYTHONPYCACHEPREFIX=/tmp/t1lab-pycache-final python3 -m compileall src`：模块化重构后通过。
- `PYTHONPATH=src python3 -m pytest -q`：失败，系统Python缺少pytest（`No module named pytest`），属于环境问题；未宣称pytest通过。
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m unittest discover -s tests -v`：通过32个测试，0跳过；包含自定义注册策略注入真实Qlib运行器的端到端测试。
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m t1lab strategies`：通过，列出 `cross_sectional_momentum` 及两个显式别名。
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，最终资产 `112841.0600`。
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m t1lab qlib-backtest --config configs/qlib_csi500.yaml --provider-uri /home/yanghan/t1-stock-lab/data/qlib_cn_public --output outputs/qlib-csi500-smoke`：通过，最终资产仍为 `877701.1319308934532731935991`。
- 经典策略使用 `--strategy cross_sectional_momentum` 输出到临时目录：通过，最终资产仍为 `936735.9298389119417849711760`；除预期变化的manifest外，14项CSV/SVG产物与重构前逐字节一致。

## 尚未完成

真实成分公告时间、可靠历史涨跌停/停牌原因、完整历史费用制度、公司行为现金流、财务 PIT、Parquet/DuckDB 仓库、标签/模型训练、优化器、分钟级成交、容量/基准归因/压力测试、模拟盘和券商接口均未实现。

## 已知限制

- `configs/*.yaml` 当前使用 JSON 语法（它是合法 YAML 子集），由标准库读取；尚不接受 YAML 特有语法。
- Qlib 日频字段的 `available_at=15:30` 是显式策略假设，不是上游原生字段。
- 历史成分有效区间存在，但原始调整公告时间缺失。
- 涨跌停状态不可得；当前快照只对缺失行情、无效价格/factor 和零量做保守限制，不从日线猜测封板。
- `volume_share_multiplier=100` 和参与率是可配置口径，仍需用供应商字段定义复核。
- 费用配置是固定演示版本，不代表任意历史日期的真实规则。
- 公司行为当前为空实现；没有复权、分红、拆并股或退市现金处理。
- 经典策略用复权价计算信号、原始价成交和估值；由于公司行为现金流仍为空实现，跨除权除息日的持有期收益可能有偏差。
- 绩效已有基础指标，但没有官方中证 500 基准收益和风险归因。
- 20 日真实回测仅用于系统回归；年化收益、波动和 Sharpe 没有策略解释力。
- 当前策略插件面向日频长仓截面评分；Top-K等权和固定交易日退出仍是运行配置。动态止损、择时空仓、卖出信号和可选组合/退出策略协议尚未实现。

## 下一步

下一阶段最小任务：对 `CSI500_PV5` 做更长历史、滚动样本外与参数敏感性检验，并优先补逐日涨跌停价、停牌状态、公司行为和历史费用表；不要据当前单一区间回测擅自进入模拟盘。

## 0.5.0 纯量价五因子更新

已完成：

- 新增 `csi500_pv5`/`pv5` 注册策略，完整使用 Qlib open/high/low/close/volume/amount；
- 实现滚动 beta 残差、M/F/R/L/Q、MAD缩尾、ADV中性化、秩正态化、动态市场状态权重和背离惩罚；
- 新增无D+1行情输入的 `RebalancePlanner`，实现40只目标、50/80排名缓冲、最多新增6只、不交易带、15%常规单边换手和残差相关性三级约束；
- high/low 进入PIT数据契约，ClosePressure与负向量能冲击按方案完整计算；
- 新增 `factor_scores.csv`、`selection_events.csv` 和5/10/20日事后 `factor_evaluation.csv`；
- 新增 `t1lab compare`，输出两策略绩效表、逐日差异和累计收益对比SVG；
- 最终真实回测覆盖2023-08-28至2026-07-17共698个交易日。PV5最终资产 `1136459.198526273644992645589`、总收益 `+13.6459%`、最大回撤 `-21.0986%`、Sharpe `0.3356`；经典动量最终资产 `936735.9298389119417849711760`、总收益 `-6.3264%`。PV5累计收益高 `19.9723` 个百分点，但仍落后同期中证500的 `+34.6260%`。

本轮已执行验证：

- `PYTHONPYCACHEPREFIX=/tmp/t1lab-pycache-pv5 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m compileall -q src`：通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m unittest discover -s tests -v`：38项中35项通过，3项因未设置provider变量跳过，0失败；
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m unittest tests.integration.test_qlib_provider_contract tests.integration.test_qlib_backtest_end_to_end -v`：3项全部通过；
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m unittest discover -s tests -v`：最终全量38项通过，0跳过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m t1lab qlib-backtest --config configs/csi500_pv5.yaml --output outputs/csi500-pv5`：通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /home/yanghan/AlphaCFG/.venv/bin/python -m t1lab compare --left outputs/csi500-pv5 --right outputs/classic-momentum --left-label 纯量价五因子 --right-label 经典6-1月动量 --output outputs/strategy-comparison`：通过。
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，最终资产 `112841.0600`；
- `python3 -m pytest -q`：未执行测试，系统Python缺少pytest（`No module named pytest`），属于环境问题；
- `ruff check .` 与 `mypy src`：未运行，环境中没有对应命令。

新增已知限制：

- 当前因子评估是同一历史区间的事后诊断，不是walk-forward样本外证据；
- 行业/风格暴露数据未引入，方案按纯量价边界只做ADV和beta处理；
- 历史涨跌停仍不可得，D+1封板成交偏差仍是实盘误差的主要来源；
- 每次最多新增6只严格应用于初始建仓，因此策略从6只逐步建立目标组合；强制退出较多时会持有显著现金；
- 常规换手上限可能让待退出旧仓短期与新仓并存，实际持仓数可暂时超过40；最终组合并非任何时点都机械保持40只。

## 0.6.0 WonderTrader 可选后端更新

已完成：

- 新增 `t1lab wondertrader-replay`，将已有不可变 `signals.csv` 交给 WonderTrader `ET_SEL` 原生引擎回放；原生 T1Lab 引擎和既有 CLI 保持不变；
- 新增冻结信号边界，校验 timezone-aware `decision_time`、D/D+1 交易日关系、排名唯一性和沪深证券代码映射，明确拒绝本阶段未适配的北交所代码；
- 生成隔离的 WonderTrader commodity、contract、holiday、session、fee 与 CSV storage 工作区；股票 `trademode=2`，费用采用配置中的比例佣金和卖出税；
- SEL 策略只用 D 日冻结排名、D 日收盘价和开盘前资金计算 Top-K 等权目标，不读取 D+1 bar 重新评分；
- 日频数据映射为每交易日唯一 09:35 合成 m5 事件，并在原生成交输出上硬校验同证券同日开平仓；
- 新增规范化 targets、trades、nav、performance、回调诊断、原生 CSV 副本和带源 signals 哈希的 manifest；
- 新增 5 项桥接单元测试和 1 项原生连续时间线集成测试，覆盖 D+1 两笔开仓、D+2 一笔平仓及零同日退出。

本轮实际验证：

- `PYTHONPYCACHEPREFIX=/tmp/t1lab-pycache-wt PYTHONPATH=src python3 -m compileall -q src`：通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest tests.unit.test_wondertrader_bridge -v`：5 项通过；
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:/home/yanghan/AlphaCFG/.venv/lib/python3.9/site-packages .venv/bin/python -m unittest discover -s tests -v`：44 项全部通过，0 跳过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：通过，最终资产 `112841.0600`；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:/home/yanghan/AlphaCFG/.venv/lib/python3.9/site-packages .venv/bin/python -m t1lab wondertrader-replay --config configs/qlib_csi500.yaml --signals tests/fixtures/wondertrader_smoke_signals.csv --provider-uri data/qlib_cn_public --output outputs/wondertrader-final-smoke`：通过；D+1 两笔开仓、D+2 一笔平仓，3 笔原生成交，最终资产 `1001769.07`，同日退出 0；
- `PYTHONPATH=src python3 -m pytest -q`：首次失败，系统 Python 缺少 pytest（`No module named pytest`）；随后 `.venv/bin/python -m pip install -e '.[dev]'` 在项目虚拟环境安装成功；
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:/home/yanghan/AlphaCFG/.venv/lib/python3.9/site-packages .venv/bin/python -m pytest -q`：最终 44 项全部通过；
- `.venv/bin/ruff check --select E,F,I src/t1lab/wondertrader src/t1lab/__main__.py tests/unit/test_wondertrader_bridge.py tests/integration/test_wondertrader_replay.py`：本轮文件核心错误、未使用导入和导入排序检查通过；
- `.venv/bin/ruff check . --statistics`：失败，报告 551 项全仓既有风格/现代化规则债务，本轮未大规模重写无关文件；
- `.venv/bin/mypy src --no-pretty`：失败，剩余 25 项均位于既有 `universe.py/features.py/qlib_adapter.py/strategies/pv5.py/qlib_runner.py`，WonderTrader 新模块不在错误清单中。

WonderTrader 后端已知限制：

- 当前是可选执行回放后端，不是对原有逐笔账户引擎的删除式替换；后者仍负责批次级对账、pending、停牌和部分成交等完整审计场景；
- 输入是 Qlib 日线，09:35 m5 是合成执行事件，不包含盘口、真实分钟路径、排队、涨跌停封单或逐笔成交量；
- 通用 SEL 桥只复现冻结排名的 Top-K 等权目标，不复现 PV5 特有的持有缓冲、相关性和换手规划；
- WonderTrader 原生费用表能映射比例费率，但不能表达当前配置中的最低佣金；
- `wondertrader_nav.csv` 来自原生 funds，不提供 T1Lab `PositionLot` 级账户恒等式对账；
- 第一阶段仅映射沪深 A 股代码，未启用北交所；
- `wtpy==0.9.9.3` 的原生回测引擎适合每个 CLI 进程执行一次回放；测试和批量任务应使用独立进程隔离生命周期。

## 0.7.0 WonderTrader 期货 CTA 更新

已完成：

- 新增 `t1lab cta-demo` 和 `configs/cta_if_demo.yaml`，通过 WonderTrader 原生 `ET_CTA` 运行 `CFFEX.IF.HOT` 双移动平均策略；
- 新增确定性合成 m5 数据，单日内包含上涨和下跌趋势段，确保能够审计多头、空头和 T+0；
- 期货品种配置包含每点300元、0.2点最小变动，IF2401/IF2402 分月合约包含12%多空保证金率；
- 策略按动态权益、合约乘数、价格、保证金率和50%最高保证金占用计算可开手数；
- `hots.json` 在2024-01-12将连续合约从 IF2401 切换到 IF2402，策略通过 `stra_get_rawcode` 记录观察到的映射变化；
- 新增 signals、trades、margin、rolls、NAV、performance、合成 bars、原生副本和 manifest；
- 集成测试在子进程执行 CTA，避免 `wtpy==0.9.9.3` 同一进程重复释放原生引擎的生命周期问题。

确定性结果：

- 2024-01-08至2024-01-17，共96根合成 m5 bar；
- 12笔原生成交，包含3次开多、3次开空、2次当日平仓和1次 IF2401→IF2402 主力映射变化；
- 最大所需保证金 `130320.000`，最大资金占用率约 `12.6755%`，低于配置上限50%；
- 初始资产 `1000000.00`，最终资产 `1094606.10`，总收益 `9.46061%`，累计费用 `973.90`；该收益来自人为构造的趋势段，不是策略业绩证据。

本轮实际验证：

- `PYTHONPYCACHEPREFIX=/tmp/t1lab-cta-final-pycache PYTHONPATH=src python3 -m compileall -q src tests`：通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest tests.unit.test_wondertrader_cta -v`：3项通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m unittest tests.integration.test_wondertrader_cta_demo -v`：1项原生 CTA 集成测试通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m t1lab cta-demo --config configs/cta_if_demo.yaml --output outputs/cta-if-demo-final`：通过，结果如上；
- `T1LAB_QLIB_PROVIDER=/home/yanghan/t1-stock-lab/data/qlib_cn_public PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:/home/yanghan/AlphaCFG/.venv/lib/python3.9/site-packages .venv/bin/python -m pytest -q`：48项全部通过；
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m t1lab demo --config configs/demo.yaml --output outputs/demo`：原有 A 股 T+1 演示通过，最终资产仍为 `112841.0600`；
- `.venv/bin/ruff check --select E,F,I ...`：本轮 WonderTrader/CTA 文件核心检查通过；
- `.venv/bin/ruff check . --statistics`：失败，仍有556项全仓风格/现代化规则债务；
- `.venv/bin/mypy src --no-pretty`：失败，剩余25项均在既有模块，CTA 新模块不在错误清单中。

CTA 已知限制：

- 没有发现可直接确认口径的本地期货数据，本轮明确使用合成 IF m5 行情；
- 原生资金与成交记录使用连续代码 `CFFEX.IF.HOT`，分月切换有映射审计，但尚未拆成显式平旧开新成交，也未收取换月双边费用和滑点；
- 保证金率和费用是演示配置，不代表2024年或任意历史日期的交易所/期货公司真实标准；
- 没有涨跌停、夜盘、集合竞价、成交量容量、追加保证金、强平、结算价盯市和交割处理；
- 尚未实现基于成交量/持仓量且满足 PIT 的主力合约选择，当前换月日期由配置显式注入。

下一阶段最小任务：接入一个有明确许可和字段口径的真实期货分钟数据源，先支持单一品种的分月合约、交易日历、结算价、历史保证金/费率和显式换月，再扩展多品种组合。
