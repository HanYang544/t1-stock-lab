# 公开中国日频数据

## BaoStock 本地日线缓存

新增 `data/baostock/daily.sqlite3`，由 `baostock-sync` 下载并管理，已加入 Git 忽略。首次历史下载、每日增量、旧版本读取与质量核验见 [BaoStock 使用说明](../docs/BAOSTOCK_DAILY.md)。以下保留已有 Qlib 数据说明；两套数据源独立，历史 Qlib 下载记录不代表当前本机存在对应 provider。

## Qlib 历史数据说明

本目录保存用于研究验证的公开 Qlib 格式中国日频数据。`t1lab` 已提供保守的 PIT/执行适配器，但它仍不是生产交易数据源。

## 来源与版本

- 来源项目：`chenditc/investment_data`
- 项目地址：https://github.com/chenditc/investment_data
- 发布页：https://github.com/chenditc/investment_data/releases/tag/2026-08-18
- 发布标签及目标交易日：`2026-08-18`
- 下载时间：`2026-08-19`（Asia/Shanghai）
- 上游代码版本：`763d89573f21b04259652818b25930e32319ee33`
- 上游项目许可证：Apache-2.0；行情及各上游数据源仍受其自身条款约束。

Qlib 官方目前说明其官方离线包暂时停用，并推荐这个社区数据源用于研究试验。社区项目说明数据由 Tushare、AKShare、Yahoo、Baostock 等来源合并和校验。公开数据可能存在错误、缺失、复权口径差异和幸存者偏差，不能直接视为交易级数据。

## 本地路径

- 原始归档：`data/downloads/qlib_bin_2026-08-18.tar.gz`
- 上游 manifest：`data/downloads/qlib_bin_2026-08-18.manifest.json`
- 解压后的 provider：`data/qlib_cn_public`
- 中证 500 历史成分：`data/qlib_cn_public/instruments/csi500.txt`

归档大小为 `561629823` 字节，本地及上游 manifest 的 SHA-256 一致：

```text
2b0060092c31ea567ce6d9b0c9ba3ad8a7c7e502f44d0623b00e12d7e5b64db4
```

## 已执行验证

- 归档成员数：67,519；绝对路径/`..` 路径穿越：0。
- 交易日历：2000-01-04 至 2026-08-18，共 6,452 个交易日。
- `csi500.txt`：22,503 个成分有效期段，1,802 只历史证券。
- 2026-08-18 有效成分：500 只。
- 历史中证 500 成分缺失特征目录：0。
- `open/high/low/close/volume/amount/vwap/factor` 必需文件缺失：0。
- 成分起始日期晚于结束日期：0。
- 使用 Qlib 0.9.7 初始化成功，并读取 2026-08-14 至 2026-08-18 的三只股票样本，得到 9 行 × 6 字段。

## Qlib 读取示例

```python
import qlib
from qlib.constant import REG_CN
from qlib.data import D

qlib.init(provider_uri="data/qlib_cn_public", region=REG_CN)
members = D.list_instruments(
    D.instruments("csi500"),
    start_time="2026-08-18",
    end_time="2026-08-18",
    as_list=True,
)
bars = D.features(
    members[:3],
    ["$open", "$high", "$low", "$close", "$volume", "$factor"],
    start_time="2026-08-14",
    end_time="2026-08-18",
    freq="day",
)
```

## 与严格 T+1 项目的边界

该 provider 提供研究用价格、成交量、金额、复权因子和历史指数成分，但没有 `available_at`、明确的逐日 `can_buy/can_sell`、停牌原因及可信的历史涨跌停执行快照。当前 `qlib-backtest` 已提供可运行的 availability 策略和保守执行快照；生产化仍需：

1. 用真实数据发布时间替换当前 15:30 availability 策略；
2. 继续审计价格复权、成分公布时间和退市证券覆盖；
3. 注入可靠的逐日涨跌停、停牌原因和历史费用数据；
4. 保持不能从单根日线事后猜测真实可成交性的约束。
