# 数据质量、时间序列与可视化

本文整理分析流水线中的数据契约与脏行隔离门禁、时间序列的时区统一与因果重采样、抗极端值污染的异常检测方法（IQR 与 MAD），以及面向沟通的面向对象 Matplotlib 绘图与图表诚信检查。Python 语法以 3.12–3.14 为基准，第三方库示例基于 `polars>=1.0`、`pandera[polars]`、`matplotlib` 与 `numpy`（按需通过 `uv add polars "pandera[polars]" matplotlib numpy` 安装）；质量门禁、时间窗与异常检测均提供纯标准库可运行示例。

## 缺测、重复与真实零值如何改变口径

时间序列里的缺测、重复上报与真实零值会直接改变统计口径。绘制趋势线或计算均值之前，先列出理论上应出现的观测槽位，再核对每个槽位实际收到了几条记录：

```python
from collections import Counter
from statistics import mean

rows = [(0, 10), (5, 0), (5, 0), (15, 14)]
counts = Counter(t for t, _ in rows)
slots = range(0, 20, 5)
print("缺测:", [t for t in slots if counts[t] == 0])
print("重复:", [t for t in slots if counts[t] > 1])

unique = dict(rows)
print("覆盖率与均值:", len(unique) / len(slots), mean(unique.values()))
```

输出：

```text
缺测: [10]
重复: [5]
覆盖率与均值: 0.75 8
```

这段数据记录了某小时前 20 分钟、每 5 分钟一次的采样。第 5 分钟两条记录完全一致，确认是重发后才去重合并；最终 3 个有效观测的均值为 `8`，覆盖率为 `75%`。如果把缺测的第 10 分钟错填为 `0`，均值会被拉低到 `6`。

画折线图时应保留第 10 分钟的横轴位置并让线段自然断开；如果必须展示插值结果，要明确区分实测段与估计段。如果同一时间戳出现两个不同的数值，必须依据修订时间或来源优先级裁决，不能靠 `dict(rows)` 覆盖保留最后一条。

## 检查样本粒度 { #garbage-in-garbage-out }

校验数据集之前，先明确记录的联合主键粒度（如 `station_id + event_ts + channel`），再分别核对重复、值域和缺失原因。仅检查“总行数是否等于理论槽位数”不可靠：缺测 5 条与重复 5 条会恰好抵消，使总行数看似正常。

### 六类常见脏数据与防线

| 脏数据类型 | 典型现场 | 隐蔽危害 | 工程防线 |
| :--- | :--- | :--- | :--- |
| **重复主键** | 埋点重试、上游补数未幂等写入同一 `event_id` | 聚合总额翻倍、`JOIN` 产生行数膨胀 | 入库或读取阶段校验 `unique=True`，按明确版本时间戳去重 |
| **隐式类型漂移** | 百万行数值列混入 `"N/A"`、`"--"` 或 `"¥120"` | 整列退化为字符串或 `object`，数值比较变成字典序比较 | 声明显式 `schema` / `dtypes`，清洗后再强转 |
| **缺失值混用魔数** | 同一列同时出现 `-999`、`0`、`""`、`"NULL"`、`NaN` | `-999` 作为真实温度或金额参与 `mean()`，拉偏指标 | 读取阶段用 `null_values` / `nullstr` 统一归一化为真缺失值 |
| **单位与口径混杂** | 历史表存 `cm`、新表存 `m`；部分渠道含税、部分不含税 | 同比环比跳变百倍，跨区汇总失去物理意义 | 列名强制带单位或口径后缀（如 `height_m`、`latency_ms`、`amount_usd_ex_tax`） |
| **时区混杂与 DST** | 部分记录带 `+08:00`、部分为无时区本地时间、跨夏令时跳变 | 跨天聚合错位 8 小时，夏令时切换日出现 23 小时或 25 小时 | 入口统一解析并转换为 UTC 带时区时间戳，展示层再转本地时区 |
| **截断与编码损坏** | UTF-8 BOM、GBK 乱码、Excel 将 18 位订单号转为科学计数法 | 主键前导零丢失（`"00123"` 变为 `123`），关联匹配率暴跌 | ID、邮编、手机号显式声明为字符串列；CSV 读取注意 `utf-8-sig` |

### 声明式 Schema 契约校验

把清洗逻辑散落在大量 `if` 分支里难以复用和审计。现代数据流水线通常在入口声明一份表格 Schema（类似 Web API 中的 Pydantic 模型），集中约束列类型、空值策略、值域边界、唯一性与跨列不变量。

Python 生态中 `Pandera` 同时支持 `pandas` 与 `Polars`（`pandera.polars`）：

```python
import pandera.polars as pa
import polars as pl


class SensorReadingSchema(pa.DataFrameModel):
    """传感器观测表的声明式数据契约。"""

    reading_id: str = pa.Field(unique=True, nullable=False)
    station_id: str = pa.Field(isin=["BJ", "SH", "GZ"], nullable=False)
    # 物理边界校验：拦截魔数 -999 或传感器漂移爆表值
    temp_c: float = pa.Field(ge=-60.0, le=70.0, nullable=True)
    humidity_pct: float = pa.Field(ge=0.0, le=100.0, nullable=True)

    @pa.dataframe_check
    def not_both_missing(cls, data: pa.PolarsData) -> pl.LazyFrame:
        # 跨列不变量：温度与湿度不能同时为空
        return data.lazyframe.select(
            pl.col("temp_c").is_not_null() | pl.col("humidity_pct").is_not_null()
        )


# lazy=True 一次收集全部违约规则，避免修完一处才暴露下一处
# valid_df = SensorReadingSchema.validate(raw_df, lazy=True)
```

### Fail-Fast 与 Quarantine 隔离门禁

面对校验失败的记录，生产流水线常用两种策略：

- **Fail-Fast（快速熔断）**：适合财务结算、核心维表更新——只要有一条主键重复或金额越界，拒绝整批写入并触发告警；
- **Quarantine（脏行隔离）**：适合高吞吐日志与 IoT 采集——合法行正常进入主表，脏行连同完整错误原因列表写入 `quarantine` 隔离表供排查，同时对脏行率设监控阈值（如超过 `1%` 触发告警）。

下面的纯标准库代码实现了一个轻量契约校验与隔离门禁（注意 Python 中 `bool` 是 `int` 的子类，`float(True) == 1.0`，校验数值字段时需单独排除布尔值）：

```python
import math
from typing import Any

MISSING_TOKENS = frozenset({"", "N/A", "NA", "NULL", "null", "--", "-999"})


def quarantine_gate(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """将输入记录拆分为 (clean_rows, quarantined_rows)，脏行附带全部错误原因。"""
    clean: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for row in rows:
        reasons: list[str] = []
        rec_id = str(row.get("reading_id", "")).strip()
        if not rec_id:
            reasons.append("reading_id 缺失")
        elif rec_id in seen_ids:
            reasons.append(f"reading_id 重复: {rec_id}")

        raw_temp = row.get("temp_c")
        temp_val: float | None = None
        if raw_temp is None or str(raw_temp).strip() in MISSING_TOKENS:
            temp_val = None
        elif isinstance(raw_temp, bool):
            reasons.append(f"temp_c 不能为布尔值: {raw_temp!r}")
        else:
            try:
                parsed = float(raw_temp)
                if not math.isfinite(parsed) or not (-60.0 <= parsed <= 70.0):
                    reasons.append(f"temp_c 超出物理范围: {raw_temp!r}")
                else:
                    temp_val = parsed
            except (TypeError, ValueError):
                reasons.append(f"temp_c 类型漂移: {raw_temp!r}")

        if reasons:
            quarantined.append({**row, "_errors": reasons})
        else:
            seen_ids.add(rec_id)
            clean.append({"reading_id": rec_id, "temp_c": temp_val})

    return clean, quarantined


raw_batch = [
    {"reading_id": "R001", "temp_c": "23.5"},
    {"reading_id": "R002", "temp_c": "-999"},     # 魔数归一化为 None（合法缺测）
    {"reading_id": "R001", "temp_c": "24.0"},     # 重复主键 -> 隔离
    {"reading_id": "R003", "temp_c": "bad_str"},  # 类型漂移 -> 隔离
    {"reading_id": "R004", "temp_c": 999.0},      # 超物理范围 -> 隔离
]

good, bad = quarantine_gate(raw_batch)
print("合法行:", good)
for item in bad:
    print("隔离行:", item["reading_id"], "->", item["_errors"])
```

输出：

```text
合法行: [{'reading_id': 'R001', 'temp_c': 23.5}, {'reading_id': 'R002', 'temp_c': None}]
隔离行: R001 -> ['reading_id 重复: R001']
隔离行: R003 -> ["temp_c 类型漂移: 'bad_str'"]
隔离行: R004 -> ['temp_c 超出物理范围: 999.0']
```

## 对齐时间轴 { #_3 }

处理时间序列前，需统一时区并明确每条记录表示区间起点还是终点；重采样时区分计数求和、速率平均和状态取末值，并保留有效样本数或覆盖率。

### 时区统一与夏令时（DST）边界

入口层使用标准库 `zoneinfo.ZoneInfo` 将带地区信息的本地时间转换为 **UTC** 存储与计算，仅在报表与前端展示阶段转回目标本地时区（详细用法见[日期、时间与时区](../../02-general-programming/03-datetime-and-timezone.md)）。这样做能避开夏令时切换日带来的两类边界问题：春季拨快时钟导致本地时间“凭空消失 1 小时”，秋季拨慢时钟导致同一本地时间重复出现两次（Python `datetime` 通过 `fold=0/1` 区分）。

### 显式补齐时间网格，避免按物理行数滑窗

假设传感器按小时上报，但因断网缺失了 `10:00` 到 `15:00` 共 6 个小时的数据。如果直接调用按行数滑窗的 `df["val"].rolling(3).mean()`，`16:00` 处的“3 行均值”会把 `08:00`、`09:00` 和 `16:00` 混在一起，物理跨度变成 8 小时。

正确做法有两种：

1. 按目标步长**显式补齐完整时间网格**（Reindex / `upsample`），让缺测槽位以 `null` / `NaN` 显式存在；
2. 直接使用**基于真实时间长度的窗口**（如 `"3h"`、`"6h"`、`"7d"`）。

### 降采样、升采样与因果边界

- **降采样（Downsampling，如分钟级聚合到小时级）**：
  - 区分聚合语义：请求数/订单量用 `sum`，温度/延迟等观测值用 `mean` 或分位数，库存/开关状态用 `last`；
  - 显式指定区间开闭性（推荐左闭右开 `[10:00, 11:00)`，即 `closed="left"`）与时间戳标签归属（`label="left"` 记作 `10:00`，`label="right"` 记作 `11:00`）。在预测特征与实时监控场景中，`label="right"` 标明该桶直到 `11:00` 才观测完整，可防止在 `10:05` 误用尚未结束的 `[10:00, 11:00)` 聚合结果；
  - 随聚合值一并输出桶内有效观测数 `obs_count`，便于下游过滤覆盖率过低的时段。
- **升采样（Upsampling，如小时级补齐到 15 分钟级）与填充策略**：
  - **因果安全**：前向填充 `ffill`（LOCF，Last Observation Carried Forward）只延展过去的最近已知值，并且通常要加 **`limit`**（例如最多连续填补 2 个步长），防止设备彻底离线数天却一直沿用旧读数；
  - **禁止用于预测、回测与在线风控**：后向填充 `bfill`、双向线性插值（`interpolate()`）以及基于全量序列计算的均值/中位数填充。这些操作都会使用 `t` 时刻之后的未来观测来修补过去，引入**未来信息泄露（Look-ahead Bias）**。

下面的 Polars 1.x 示例（更多表达式用法见[Polars 表达式与惰性查询](02-polars-lazy-queries.md)）展示了排序、因果降采样、真实时间窗滚动均值与受限前向填充的组合：

```python
import polars as pl


def build_causal_hourly_features(lf: pl.LazyFrame) -> pl.LazyFrame:
    return (
        lf.sort("ts_utc")
        # 1. 降采样为 1 小时桶：[t, t+1h)，label="right" 表示桶结束时刻才可见
        .group_by_dynamic(
            "ts_utc",
            every="1h",
            closed="left",
            label="right",
            group_by="station_id",
        )
        .agg(
            obs_count=pl.len(),
            hourly_mean=pl.col("temp_c").mean(),
        )
        # 2. 基于真实时间长度（"6h"）计算严格因果滚动均值，不使用居中窗口
        .with_columns(
            rolling_6h_mean=pl.col("hourly_mean")
            .rolling_mean_by("ts_utc", window_size="6h")
            .over("station_id"),
            # 3. 因果前向填充，限制最多连续填补 2 个缺测小时
            hourly_mean_ffill=pl.col("hourly_mean")
            .forward_fill(limit=2)
            .over("station_id"),
        )
    )
```

### 真实时间窗口与在线 EWMA

除等权滑动平均（SMA）外，流式监控与在线平滑中常用**指数加权移动平均（EWMA）**。其递推形式只需 `O(1)` 状态内存，且对近期变化响应更快：

$$S_t = \alpha \cdot x_t + (1 - \alpha) \cdot S_{t-1}, \quad \alpha \in (0, 1]$$

衰减系数 `alpha` 越大，新观测权重越高、响应越灵敏但抖动越大；`alpha` 越小，曲线越平滑但滞后越大。下面的纯标准库代码演示了真实时间窗滚动均值与支持缺测透传的在线 EWMA：

```python
from collections import deque
from datetime import datetime, timedelta, timezone


def causal_time_window_mean(
    points: list[tuple[datetime, float | None]],
    window: timedelta,
) -> list[float | None]:
    """按真实时间间隔计算因果滚动均值，仅回看 [t - window, t] 内的有效观测。"""
    buf: deque[tuple[datetime, float]] = deque()
    running_sum = 0.0
    out: list[float | None] = []

    for ts, val in points:
        cutoff = ts - window
        while buf and buf[0][0] < cutoff:
            _, old_val = buf.popleft()
            running_sum -= old_val
        if val is not None:
            buf.append((ts, val))
            running_sum += val
        out.append(running_sum / len(buf) if buf else None)
    return out


def causal_ewma(values: list[float | None], alpha: float) -> list[float | None]:
    """O(1) 状态的因果 EWMA；遇缺测 None 时保持上一状态而不污染平滑值。"""
    if not (0.0 < alpha <= 1.0):
        raise ValueError("alpha 必须在 (0, 1] 区间内")
    state: float | None = None
    out: list[float | None] = []
    for x in values:
        if x is not None:
            state = x if state is None else alpha * x + (1.0 - alpha) * state
        out.append(state)
    return out


t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
series = [
    (t0 + timedelta(hours=0), 10.0),
    (t0 + timedelta(hours=1), 20.0),
    # 缺测 5 小时后在 +6h 恢复上报
    (t0 + timedelta(hours=6), 40.0),
]

# +6h 处的 2 小时真实时间窗只包含 +6h 本身，不会混入 5 小时前的旧观测
print("2h 真实时间窗均值:", causal_time_window_mean(series, window=timedelta(hours=2)))
print("在线 EWMA(alpha=0.5):", causal_ewma([10.0, None, 20.0], alpha=0.5))
```

输出：

```text
2h 真实时间窗均值: [10.0, 15.0, 40.0]
在线 EWMA(alpha=0.5): [10.0, 10.0, 15.0]
```

## 异常标记与复核 { #_4 }

筛查异常值时，先依据物理范围、业务边界和邻近观测排查明显坏值，再使用分位数或稳健统计量标记离群点。节假日或大促高峰可能是真实业务变化，原始值与异常标记应当并存以便复核。

### 经典 3-Sigma 的掩蔽效应

经典 Z-score 用算术均值与标准差衡量偏离程度：

$$z_i = \frac{x_i - \mu}{\sigma}$$

算术均值与标准差的崩溃点（Breakdown Point）均为 **0%**：只要数据里混入哪怕 1 个极端故障值（如传感器上报 `100000.0`），均值和标准差都会被同时拉大，进而把其他中等异常点的 Z-score 压低到阈值以下——这种现象称为**掩蔽效应（Masking Effect）**。在样本量较小时，甚至极端值本身也可能因为拉高了总体标准差而低于 `3.0`。

### 稳健统计方法：IQR 与 MAD

**1. IQR（四分位距法，Tukey Fences）**

使用第 25 百分位 `Q1` 和第 75 百分位 `Q3`（崩溃点 `25%`）构造围栏：

$$\text{IQR} = Q_3 - Q_1, \quad \text{正常区间} = [Q_1 - 1.5 \cdot \text{IQR},\; Q_3 + 1.5 \cdot \text{IQR}]$$

对单侧偏态分布（请求延迟、订单金额）明显比对称的 3-Sigma 更合理；系数 `1.5` 对应温和离群，`3.0` 对应极端离群。

**2. MAD（中位数绝对偏差 / Modified Z-score）**

用中位数 $\tilde{x}$ 替代均值，用中位数绝对偏差替代标准差（崩溃点高达 `50%`）：

$$\text{MAD} = \text{median}(|x_i - \tilde{x}|), \quad M_i = \frac{0.6745 \cdot (x_i - \tilde{x})}{\text{MAD}}$$

常数 `0.6745` 是标准正态分布的四分位校准系数（使正态样本下 `MAD / 0.6745` 渐近等于标准差），实践中常以 `|M_i| > 3.5` 作为异常阈值。

> 工程实现 MAD 时必须检查 `MAD == 0` 的退化边界：当超过一半样本取相同常量（例如绝大多数时段错误数为 `0`）时，直接除法会触发 `ZeroDivisionError`。此时应退化为业务硬阈值、IQR 或高分位数（如 `p99`）判定。

| 检测方法 | 中心与尺度统计量 | 崩溃点 | 适用分布与场景 | 注意事项 |
| :--- | :--- | :---: | :--- | :--- |
| **3-Sigma（Z-score）** | 均值 + 标准差 | `0%` | 近似正态且已先剔除极端坏值的测量 | 单点极端值即可引发掩蔽效应 |
| **IQR（四分位距）** | `Q1`、`Q3` | `25%` | 通用探索、偏态分布、箱线图离群标注 | 系数 `1.5` 或 `3.0` 按业务误报容忍度调节 |
| **MAD（Modified Z-score）** | 中位数 + 中位绝对偏差 | `50%` | 传感器监控、延迟毛刺、含批量污染样本 | 必须显式处理 `MAD == 0` 退化情况 |

### 区分真实业务尖峰与采集故障

统计检测只能指出“该观测偏离常规分布”，不能自动决定该删掉还是该告警。处理异常点前按以下五步核查：

1. **物理与业务范围**：确认读数是否属于故障编码（如 `-999`）或跨机器时钟偏差（负延迟），核对单位和采集链路后再决定修正、置空还是保留；
2. **多维度交叉印证**：单指标飙升时，对照关联指标是否同步波动（如 PV 翻倍但支付订单与 CDN 带宽无变化，更可能是爬虫或埋点重复上报）；
3. **时间戳与批量特征**：核查是否伴随重复 `event_id`、断网重连后的整点批量补传堆叠，或设备固件升级时间点；
4. **上游变更溯源**：排查异常前后是否有 SDK 发版、汇率或单位切换、调度重跑或外部营销活动；
5. **标记而非物理删除**：在主表新增 `is_anomaly`、`anomaly_reason` 标记列或写入隔离表，保留原始数据可追溯性，不在原始数据湖中静默覆盖历史记录。

## 用图表达不确定性 { #_6 }

折线图表达变化趋势，直方图与箱线图展示分布离散度；多组对比应保持一致的单位与坐标范围，并对缺测区间和小样本分组给出明确视觉提示。

### Matplotlib 面向对象（OO）模型

Matplotlib 同时提供隐式全局状态机接口（`plt.plot` / `plt.title`）和面向对象接口（`fig, ax = plt.subplots(...)`）。在脚本、分析报告和自动化出图服务中，建议统一使用面向对象模型：

- `Figure`（`fig`）：管理画布尺寸、DPI、全局标题、自动排版（`layout="constrained"`）与文件导出；
- `Axes`（`ax`）：管理单个坐标系的数据曲线、轴标签、刻度、网格与注释；
- 绘图逻辑可封装为接收 `ax` 的纯函数（`def plot_metric(ax, data): ...`），自由复用在单图或多子图网格中，避免隐式全局状态互相干扰；
- 在批处理循环或 Web 服务中出图后，务必调用 `plt.close(fig)` 释放图形对象，防止内存持续增长。

### 用小倍数图替代重叠折线

当需要横向对比 6～12 个站点或业务线时，将所有折线叠在同一坐标系里容易形成难以分辨的重叠线条。更清晰的做法是使用**小倍数图（Small Multiples）**：每个分组占一个独立子图，强制 `sharex=True, sharey=True` 保持尺度一致，在底层用淡灰画出其余分组作为参照，前景高亮当前分组，并保留 `NaN` 断线与缺测底纹：

```python
import matplotlib.pyplot as plt
import numpy as np


def plot_small_multiples(
    dates: list[str],
    series_by_station: dict[str, list[float]],
    output_path: str,
) -> None:
    """面向对象 Matplotlib 小倍数图：共享坐标轴 + 淡灰背景对照 + 缺测断线保留。"""
    stations = list(series_by_station.keys())
    n = len(stations)
    ncols = 2
    nrows = (n + ncols - 1) // ncols

    fig, axes = plt.subplots(
        nrows=nrows,
        ncols=ncols,
        figsize=(10, 3.2 * nrows),
        sharex=True,
        sharey=True,
        layout="constrained",
    )
    axes_flat = np.atleast_1d(axes).ravel()
    x = np.arange(len(dates))

    for idx, station in enumerate(stations):
        ax = axes_flat[idx]
        # 1. 背景绘制其他站点（淡灰），提供横向参照
        for other_name, other_vals in series_by_station.items():
            if other_name != station:
                ax.plot(x, other_vals, color="#D1D5DB", linewidth=1.0, alpha=0.7)

        # 2. 前景高亮当前站点；NaN 位置自动断开，不连直线伪造连续性
        vals = np.asarray(series_by_station[station], dtype=float)
        ax.plot(x, vals, color="#2563EB", linewidth=2.2, marker="o", markersize=4)

        # 3. 显式底纹标出缺测槽位，并在标题标明有效样本量 n
        missing_idx = np.where(np.isnan(vals))[0]
        for m in missing_idx:
            ax.axvspan(m - 0.35, m + 0.35, color="#FEE2E2", alpha=0.5, zorder=0)

        ax.set_title(f"站点 {station}（n={int(np.sum(~np.isnan(vals)))}）", loc="left")
        ax.grid(axis="y", linestyle="--", alpha=0.35)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    for extra_ax in axes_flat[n:]:
        extra_ax.set_visible(False)

    fig.supxlabel("日期（UTC）")
    fig.supylabel("日均气温 (°C)")
    fig.suptitle("多站点日均气温趋势对比（红底为缺测时段）", fontsize=13)
    fig.savefig(output_path, dpi=200)
    plt.close(fig)
```

### Python 可视化库选型对照

| 库 | 核心范式 | 强项场景 | 适用阶段 |
| :--- | :--- | :--- | :--- |
| **Matplotlib** | 面向对象底层绘图引擎 | 出版级排版、精细注释、复杂子图与服务端批量静默出图 | 正式报告、自动化告警图、论文图表 |
| **Seaborn** | 基于 Matplotlib 的统计高层封装 | 分布直方图/核密度（`displot`）、箱线/小提琴图、关系分面（`relplot`） | 快速统计探索（EDA） |
| **Plotly** | 浏览器交互式图表（JS 渲染） | 悬停查看精确数值、框选缩放时间轴、Web 仪表盘嵌入 | 交互探索、业务大屏、HTML 分享 |
| **Altair** | 声明式图形语法（Vega-Lite） | 简洁表达多维映射、联动刷选（Linked Brushing）、强规范声明 | 中等规模交互分析、数据叙事 |

### 图表完整性与视觉诚信检查

交付图表前逐项核对以下五点：

1. **柱状图保持零基线（`y = 0`）**：柱状图通过柱体长度编码数值，截断 Y 轴会把微小差异放大为视觉暴涨（折线图主要编码斜率，可按需缩放 Y 轴，但需保持刻度醒目）；
2. **写清上下文元数据**：标题或坐标轴标明物理单位（`°C`、`ms`、`USD`）、时间粒度（`1h`、`1d`）、时区（`UTC`、`Asia/Shanghai`）以及有效样本量 `n`；
3. **显式标出缺测区间**：保留完整时间网格并在缺测处填入 `NaN` 让曲线自然断开，配合浅色底纹注明无观测，不跳过缺测点连直线；
4. **慎用双 Y 轴**：调节左右轴比例容易让毫无关系的曲线看似同步，优先改用上下对齐、共享 X 轴的两张子图；
5. **选择感知均匀且色盲友好的配色**：避免默认彩虹色表（`jet` 会制造虚假视觉边界），连续值优先用 `viridis` / `cividis`，分类值优先用 Okabe-Ito 色板，用中性灰弱化辅助线、用单一高饱和色突出重点。

## 习题 { #_7 }

??? question "习题 1：实现支持 UTC 归一化与多错聚合的订单质量门禁"

    用纯 Python 标准库编写函数 `validate_orders_batch(rows)`，返回 `(clean_rows, quarantined_rows, summary)`，要求实现以下规则：

    1. `order_id` 必须为非空字符串且批次内唯一；
    2. `amount_usd` 必须可解析为有限浮点数且满足 `0.0 < amount_usd <= 100_000.0`（拒绝 `"N/A"`、`"-999"`、`NaN`、布尔值与非正数）；
    3. `event_ts` 必须为带时区的合法 ISO-8601 字符串（拒绝无时区 naive 时间），并归一化为 **UTC**；
    4. 每条被隔离的记录附带完整的 `_errors` 列表（一次收集该行全部违规项，不短路）；
    5. `summary` 返回 `total`、`clean`、`quarantined` 与 `quarantine_rate`。

    ??? note "参考解答"

        ```python
        import math
        from datetime import datetime, timezone
        from typing import Any

        BAD_STRINGS = frozenset({"", "N/A", "NA", "NULL", "null", "--", "-999"})


        def validate_orders_batch(
            rows: list[dict[str, Any]],
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
            clean: list[dict[str, Any]] = []
            quarantined: list[dict[str, Any]] = []
            seen_ids: set[str] = set()

            for row in rows:
                errors: list[str] = []

                raw_id = row.get("order_id")
                order_id = raw_id.strip() if isinstance(raw_id, str) else ""
                if not order_id:
                    errors.append("order_id 必须为非空字符串")
                elif order_id in seen_ids:
                    errors.append(f"order_id 重复: {order_id}")

                raw_amt = row.get("amount_usd")
                amount_val: float | None = None
                if isinstance(raw_amt, bool) or raw_amt is None or str(raw_amt).strip() in BAD_STRINGS:
                    errors.append(f"amount_usd 缺失或为非法标记: {raw_amt!r}")
                else:
                    try:
                        parsed = float(raw_amt)
                        if not math.isfinite(parsed) or not (0.0 < parsed <= 100_000.0):
                            errors.append(f"amount_usd 超出合法区间 (0, 100000]: {raw_amt!r}")
                        else:
                            amount_val = parsed
                    except (TypeError, ValueError):
                        errors.append(f"amount_usd 类型漂移: {raw_amt!r}")

                raw_ts = row.get("event_ts")
                utc_ts: datetime | None = None
                if not isinstance(raw_ts, str):
                    errors.append("event_ts 必须为 ISO-8601 字符串")
                else:
                    try:
                        dt = datetime.fromisoformat(raw_ts)
                        if dt.tzinfo is None or dt.utcoffset() is None:
                            errors.append(f"event_ts 缺少时区信息(naive): {raw_ts!r}")
                        else:
                            utc_ts = dt.astimezone(timezone.utc)
                    except ValueError:
                        errors.append(f"event_ts 无法解析: {raw_ts!r}")

                if errors:
                    quarantined.append({**row, "_errors": errors})
                else:
                    seen_ids.add(order_id)
                    clean.append(
                        {
                            "order_id": order_id,
                            "amount_usd": amount_val,
                            "event_ts_utc": utc_ts,
                        }
                    )

            total = len(rows)
            summary = {
                "total": total,
                "clean": len(clean),
                "quarantined": len(quarantined),
                "quarantine_rate": round(len(quarantined) / total, 4) if total else 0.0,
            }
            return clean, quarantined, summary


        sample = [
            {"order_id": "O-01", "amount_usd": "120.5", "event_ts": "2026-11-01T10:00:00+08:00"},
            {"order_id": "O-01", "amount_usd": 50.0, "event_ts": "2026-11-01T02:05:00+00:00"},
            {"order_id": "O-02", "amount_usd": "-999", "event_ts": "2026-11-01T10:00:00"},
            {"order_id": "O-03", "amount_usd": True, "event_ts": "2026-11-01T03:00:00Z"},
            {"order_id": "O-04", "amount_usd": 88.0, "event_ts": "2026-11-01T03:00:00Z"},
        ]

        clean_rows, bad_rows, report = validate_orders_batch(sample)
        print("摘要:", report)
        print("首条 UTC 时间:", clean_rows[0]["event_ts_utc"].isoformat())
        for item in bad_rows:
            print("隔离:", item["order_id"], "->", item["_errors"])
        ```

        输出：

        ```text
        摘要: {'total': 5, 'clean': 2, 'quarantined': 3, 'quarantine_rate': 0.6}
        首条 UTC 时间: 2026-11-01T02:00:00+00:00
        隔离: O-01 -> ['order_id 重复: O-01']
        隔离: O-02 -> ["amount_usd 缺失或为非法标记: '-999'", "event_ts 缺少时区信息(naive): '2026-11-01T10:00:00'"]
        隔离: O-03 -> ['amount_usd 缺失或为非法标记: True']
        ```

??? question "习题 2：量化对比忽略网格补齐、`bfill` 与因果填充在缺测日上的误差"

    某设备按天采样，Day 3 缺测，Day 4 发生故障飙升，观测为 `[(1, 10.0), (2, 12.0), (4, 100.0)]`。用纯标准库 Python 对比四种处理方式在 Day 3 和 Day 4 产生的数值差异：

    1. 不补齐网格，直接对最近 2 行求平均（观察 Day 4 的值）；
    2. 补齐网格后使用 `bfill` 后向填充（观察 Day 3 是否泄露 Day 4 的故障值）；
    3. 补齐网格并保留 `None`，仅对真实 2 日窗 `[Day 3, Day 4]` 内的有效点求平均；
    4. 补齐网格后使用因果前向填充 `ffill`。

    ??? note "参考解答"

        ```python
        raw_obs = [(1, 10.0), (2, 12.0), (4, 100.0)]

        # 1. 不补齐网格直接按最近 2 行求平均：Day 4 错误混入了两天前的 Day 2 (12.0)
        naive_row_2d_day4 = (raw_obs[1][1] + raw_obs[2][1]) / 2.0

        # 2. 显式补齐逐日网格 Day 1..4
        obs_map = dict(raw_obs)
        grid_vals: list[float | None] = [obs_map.get(d) for d in (1, 2, 3, 4)]

        # 3. 后向填充 bfill：Day 3 提前读到了 Day 4 的 100.0（未来信息泄露）
        bfilled = list(grid_vals)
        for i in range(len(bfilled) - 2, -1, -1):
            if bfilled[i] is None:
                bfilled[i] = bfilled[i + 1]

        # 4. 因果安全 1：保留 None，真实 2 日窗 [Day 3, Day 4] 仅含 Day 4 有效值
        causal_window_day4 = [v for v in grid_vals[2:4] if v is not None]
        causal_2d_day4 = sum(causal_window_day4) / len(causal_window_day4)

        # 5. 因果安全 2：前向填充 ffill，Day 3 只使用过去最近的 Day 2 (12.0)
        ffilled = list(grid_vals)
        for i in range(1, len(ffilled)):
            if ffilled[i] is None:
                ffilled[i] = ffilled[i - 1]

        print("完整网格:", grid_vals)
        print("不补齐按2行滑窗 Day4:", naive_row_2d_day4)
        print("bfill 序列 (Day3 泄露未来):", bfilled)
        print("真实2日窗 Day4:", causal_2d_day4)
        print("ffill 序列 (严格因果):", ffilled)
        ```

        输出：

        ```text
        完整网格: [10.0, 12.0, None, 100.0]
        不补齐按2行滑窗 Day4: 56.0
        bfill 序列 (Day3 泄露未来): [10.0, 12.0, 100.0, 100.0]
        真实2日窗 Day4: 100.0
        ffill 序列 (严格因果): [10.0, 12.0, 12.0, 100.0]
        ```

??? question "习题 3：在极端值污染数据集上对比 Z-score、IQR 与 MAD"

    给定响应延迟样本 `[20.0, 21.0, 19.0, 22.0, 20.0, 21.0, 19.0, 20.0, 22.0, 21.0, 85.0, 5000.0]`（包含中等异常 `85.0` 与极端故障值 `5000.0`），用纯标准库 Python 实现 `detect_zscore`、`detect_iqr` 与 `detect_mad`（含 `MAD == 0` 退化保护），对比三者的检出下标，并验证全常量样本 `[5.0, 5.0, 5.0, 5.0, 5.0]` 与单点脉冲样本 `[0.0, 0.0, 0.0, 0.0, 99.0]` 上的行为。

    ??? note "参考解答"

        ```python
        import math
        import statistics


        def detect_zscore(xs: list[float], thresh: float = 3.0) -> list[int]:
            if len(xs) < 2:
                return []
            mean = statistics.fmean(xs)
            stdev = statistics.pstdev(xs)
            if stdev == 0.0:
                return []
            return [i for i, x in enumerate(xs) if abs((x - mean) / stdev) > thresh]


        def _percentile(sorted_xs: list[float], p: float) -> float:
            pos = (len(sorted_xs) - 1) * p
            lo = math.floor(pos)
            hi = math.ceil(pos)
            if lo == hi:
                return sorted_xs[lo]
            return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


        def detect_iqr(xs: list[float], k: float = 1.5) -> list[int]:
            if len(xs) < 4:
                return []
            s = sorted(xs)
            q1 = _percentile(s, 0.25)
            q3 = _percentile(s, 0.75)
            iqr = q3 - q1
            low = q1 - k * iqr
            high = q3 + k * iqr
            return [i for i, x in enumerate(xs) if x < low or x > high]


        def detect_mad(xs: list[float], thresh: float = 3.5) -> list[int]:
            if not xs:
                return []
            med = statistics.median(xs)
            mad = statistics.median(abs(x - med) for x in xs)
            if mad == 0.0:
                # 超过半数样本相同：退化为检出偏离中位数的非零点，避免除零
                return [i for i, x in enumerate(xs) if x != med]
            return [i for i, x in enumerate(xs) if abs(0.6745 * (x - med) / mad) > thresh]


        latencies = [20.0, 21.0, 19.0, 22.0, 20.0, 21.0, 19.0, 20.0, 22.0, 21.0, 85.0, 5000.0]

        print("Z-score 检出下标:", detect_zscore(latencies, thresh=3.0))
        print("IQR 检出下标:", detect_iqr(latencies, k=1.5))
        print("MAD 检出下标:", detect_mad(latencies, thresh=3.5))
        print("MAD 全常量:", detect_mad([5.0, 5.0, 5.0, 5.0, 5.0]))
        print("MAD 零底脉冲:", detect_mad([0.0, 0.0, 0.0, 0.0, 99.0]))
        ```

        输出：

        ```text
        Z-score 检出下标: [11]
        IQR 检出下标: [10, 11]
        MAD 检出下标: [10, 11]
        MAD 全常量: []
        MAD 零底脉冲: [4]
        ```

        在 `5000.0` 的拉扯下，总体均值和标准差大幅膨胀，Z-score 漏掉了下标 `10`（`85.0`）；IQR 与 MAD 未受极端点掩蔽影响，同时检出了下标 `10` 和 `11`，且对全常量与零底脉冲样本均未触发除零错误。

## 参考资料

- [Pandera 官方文档：Data Validation for Polars](https://pandera.readthedocs.io/en/stable/polars.html)
- [Polars 官方文档：Resampling 与时间序列窗口](https://docs.pola.rs/user-guide/transformations/time-series/resampling/)
- [Python 官方文档：`zoneinfo` 与 `statistics` 模块](https://docs.python.org/3/library/zoneinfo.html)
- [NIST Engineering Statistics Handbook：Modified Z-Score（MAD 离群检测）](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35h.htm)
- [Matplotlib 官方文档：Quick Start（面向对象 Figure / Axes 模型）](https://matplotlib.org/stable/users/explain/quick_start.html)
