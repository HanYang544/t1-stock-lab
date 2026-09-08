# BaoStock 免费日线读取与每日更新

本阶段已经实现沪深 A 股未复权日线、交易日历、证券基础信息的下载和离线读取。数据流程是：官方 SDK → 原始返回行 → 校验与标准化 → SQLite 不可变快照 → 指定截止时间的研究读取。下一阶段的分钟撮合和独立账户账本通过这层数据合同接入。

接口使用 `query_history_k_data_plus(frequency="d", adjustflag="3")`、`query_trade_dates` 和 `query_stock_basic`，不需要填写账号或 Token。SDK 锁定为 `baostock==0.9.3`；接口示例见 [BaoStock 官方发布页](https://pypi.org/project/baostock/)。本次实际连接与覆盖结果见 [STATUS.md](STATUS.md)。

## 安装和运行

在项目目录运行。BaoStock 是可选依赖，离线读取和原有演示不依赖其安装。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[baostock]'
```

本机已在项目 `.venv` 安装 SDK，复用系统已有 pandas；未修改系统 Python 包。受执行环境限制，联网命令可能需要允许访问行情服务器。

初次下载，配置文件中的 20 只股票是固定的数据验收样本，不代表任何历史指数成分或无生存者偏差的选股池：

```bash
PYTHONPATH=src .venv/bin/python -m t1lab baostock-sync \
  --config configs/baostock_daily.json \
  --store data/baostock/daily.sqlite3 \
  --end 2026-08-31 \
  --report outputs/baostock/initial_manifest.json
```

此历史命令用于新建缓存。已有缓存的结束日期不能缩短，想独立重做旧样本时换一个 `--store` 路径。

以后每天运行以下同一条命令，省略 `--end`，即可补齐最新已完成窗口内的日线：

```bash
PYTHONPATH=src .venv/bin/python -m t1lab baostock-sync \
  --config configs/baostock_daily.json \
  --store data/baostock/daily.sqlite3 \
  --report outputs/baostock/latest_manifest.json
```

默认以北京时间 18:00 为日线可用时间假设：之前最多请求昨日，之后允许请求当日，再由官方日历选择交易日。**18:00 是本项目配置，不是供应商到账保证。** 当日数据尚未齐备时整批失败，保留上一成功快照；任务应稍后重新运行，不能将旧快照误当作今日已更新。程序对连接、请求超时和 SDK 错误自动重试；覆盖不齐不会在一次任务中无限等待。当前没有安装 cron 或常驻定时服务，命令已经可以供后续调度器调用。

默认回取上个快照末尾 **5 个交易日**，覆盖该区间后合并新增日期。重复执行不会生成重复主键，未变化的行保留原始首次观察时间；每次成功执行仍留下一份快照和原始响应审计记录。5 日窗口之外的源端修订不会自动发现，使用全量复核：

```bash
PYTHONPATH=src .venv/bin/python -m t1lab baostock-sync \
  --config configs/baostock_daily.json \
  --store data/baostock/daily.sqlite3 --full-refresh
```

可以按月全量复核，或在发现异常后执行。修改股票列表、初始日期或历史可用时间假设时必须新建缓存，避免偷偷改变同一数据集的研究口径。沪深主板、创业板、科创板股票代码可读取；这不表示相应板块的交易规则已实现。北交所、指数、基金、B 股不在此适配器范围内。

## 离线核验和读取

核验标准化数据哈希、原始返回哈希、来源版本、SQLite 完整性，以及查看覆盖和最近失败原因：

```bash
PYTHONPATH=src python3 -m t1lab daily-inspect --store data/baostock/daily.sqlite3
```

添加 `--snapshot <snapshot_id>` 可以检查旧版本。失败任务也保留已收到的响应和质量问题，但不会出现在可供研究的成功快照列表中。

按历史可用时间假设导出日线，价格和金额保持十进制字符串：

```bash
PYTHONPATH=src python3 -m t1lab daily-export \
  --store data/baostock/daily.sqlite3 \
  --as-of '2026-09-08T18:00:00+08:00' \
  --availability historical_assumption \
  --output outputs/baostock/daily.csv
```

研究复现实验必须另加 `--snapshot <snapshot_id>` 固定版本。可用 `--symbols SH600000 SZ000001`、`--start`、`--end` 过滤。未指定 `--availability` 时采用更严格的 `observed`，历史截止时间早于本次采集时返回空数据属于预期行为。

Python 读取合同：

```python
from datetime import datetime
from pathlib import Path
from t1lab.daily_store import DailyStore

store = DailyStore(Path("data/baostock/daily.sqlite3"))
snapshot_id = store.manifest()["snapshot_id"]  # 实验配置应持久化这个具体 ID
assert store.audit(snapshot_id)["ok"]
bars = store.read_bars(
    snapshot_id=snapshot_id,
    decision_time=datetime.fromisoformat("2026-09-08T18:00:00+08:00"),
    availability="historical_assumption",
    symbols=["SH600000"],
)
calendar = store.calendar(snapshot_id)  # 复用现有 TradingCalendar / T+1 接口
```

`records()` 是采集、核验所用的低层完整快照读取，不实施截止时间过滤；信号路径必须调用 `read_bars()`。没有自动向旧快照回退：`observed` 下指定的快照在决策时尚未发布则返回空列表，需要显式选择当时已发布的快照。

## 字段与时间合同

| 字段 | 口径 |
|---|---|
| `sid` / `trade_date` | `SH600000` 等稳定代码 / 交易所自然日期；快照内唯一 |
| `open/high/low/close/previous_close` | 未复权，元/股，Decimal；保留源端 `preclose`，不强行等同于上一条 close |
| `volume` / `amount` | 股 / 元；整数股数、Decimal 金额；不乘 100 |
| `turnover_pct` / `change_pct` | 百分数原值，不转换为 0–1 小数 |
| `is_suspended` / `is_st` | 当日日线的 `tradestatus` / `isST`；空值或未知值拒绝发布 |
| `upper_limit/lower_limit` | 固定为空，未接入权威历史涨跌停价；不能推算成已知交易约束 |
| `event_time` | 当日北京时间 15:00，表示日线区间结束 |
| `available_at` | 当日配置时间，**历史研究假设**，源接口不提供原生发布时间 |
| `ingested_at` | 本机首次观察到该行内容版本的真实时间；修订后赋新时间 |
| `source/source_run` | `baostock` / 首次引入该行内容的采集任务 ID，可追溯原始响应 |

`observed` 同时约束 `available_at`、`ingested_at` 和快照完成时间；`historical_assumption` 仅按假定的 `available_at` 截止。后者支持历史研究，但不能恢复采集之前的数据修订历史，也不能声称是供应商原生 PIT。后续回测必须在运行 manifest 固定快照和 availability 模式。

`query_stock_basic` 是本次查询时的证券基础信息快照。仅上市日期及退市日期用于日线应覆盖区间校验，`outDate` 按不再上市的首日处理；异常边界会拒绝发布并留原始响应供复核。当前 `status`、名称不能回填历史 ST 状态或历史股票池。没有使用今天的指数成分生成过去的选股池。

## 质量和存储

- 校验字段、代码、日期、复权口径、有限 Decimal、价格区间、非负整数成交量；`amount/volume` 须在日内高低价附近，容许 0.01 元舍入差，以发现单位错误。
- 根据官方交易日历和上市区间逐证券检查预期行。缺口不能填成停牌；明确停牌行可以保留空价格，但不能出现非零成交量/金额。重复行、异常价格、缺口均阻止整批发布。
- 交易状态正常但零量的行保留并产生警告，数据读取层不据此断言可成交。涨跌停、停牌原因、公司行为、历史成分缺失作为明确能力限制写入 manifest。
- `attempts` 存成功/失败及报告，`raw_responses` 存调用参数、接收时间、源返回行和 SHA-256，`snapshots` 存元数据/日历/基础信息，`bars` 存标准化数据。哈希针对保存的规范 JSON 内容，不声称是网络原始字节包。
- 一次 SQLite 事务提交完整快照。发布时检查父版本，拒绝覆盖另一个更新任务刚发布的结果；失败不覆盖既有数据。SDK 在独立进程串行调用，超时终止并重连，避免进程全局会话相互干扰。
- 本期采用标准库 SQLite，先满足小样本原子提交、版本复现和离线读取。每个成功快照保存完整行集，尚未做存储压缩、版本清理或全市场多年性能优化；未来可在同一读取合同下增加 Parquet 分区与 DuckDB。

不混合前复权增量：本期只存 `adjustflag=3`。跨除权日的原始价格收益不等同于经济收益；复权因子和公司行为权益尚未接入，不能直接拿这批原始价格运行收益策略并宣称已处理分红。

## 后续回测接入边界

| 模块 | 本期情况 | 下一步 |
|---|---|---|
| 日频研究数据、日历 | 已可下载、增量、离线读取、版本核验 | 补复权因子、历史股票池和事件样本，再接入既有固化信号 |
| 分钟行情和历史交易约束 | 未实现 | 独立 `MinuteBar` 与证券规则合同，不从本期日线伪造分钟轨迹或涨跌停价 |
| 订单与冻结 | 新订单核心已通过合成验收，见 [ORDER_ACCOUNT.md](ORDER_ACCOUNT.md) | 接入主回放、真实规则和退出/目标策略 |
| 分钟撮合 | 未实现 | 分钟结束交付成交、同证券共享容量、残余仓位联动 |
| 独立账本、公司行为、外部对照 | 独立账户重建已通过合成验收；公司行为与外部对照未实现 | 补权益科目、真实事件和平台对照 |

本次完成数据读取入口和日频采集框架。`DailyPriceRecord` 不直接转换为要求完整涨跌停约束的旧 `DailyBar` / `ExecutionSnapshot`，因此现有 `qlib-backtest` 仍使用其原 Qlib 数据源。后续撮合质量须通过订单和账户事件对照验证，不能用日线下载成功代替模拟盘一致性验收。
