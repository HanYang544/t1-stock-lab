# 当前状态

更新日期：2026-08-19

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
- 绩效已有基础指标，但没有官方中证 500 基准收益和风险归因。
- 20 日真实回测仅用于系统回归；年化收益、波动和 Sharpe 没有策略解释力。

## 下一步

下一阶段最小任务：接入可公开验证的逐日涨跌停价、停牌状态和历史费用表，形成版本化执行快照；随后再把当前 CSV PIT 记录迁移到 Parquet/DuckDB。暂不同时引入机器学习与分钟成交。
