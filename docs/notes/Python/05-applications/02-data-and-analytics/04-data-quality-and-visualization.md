# 数据质量、时间序列与可视化

就算你用上了最快的 Polars 和 DuckDB，只要上游混入了重复主键、魔数 `-999`、错位的时区或泄露未来信息的插值，算得越快，得出错误结论的速度也就越快——这就是数据工程永恒的铁律：**Garbage In, Garbage Out（垃圾进，垃圾出）**。

本章聚焦数据处理与分析的最后一道也是最关键的三重护城河：**声明式数据质量校验门禁**、**严格防未来泄露的时间序列处理与稳健异常检测**，以及**面向对象、严守信息诚信的科学数据可视化**。

```mermaid
flowchart LR
    Raw["原始多源数据\nCSV / Parquet / API"] --> DQ["1. 数据质量门禁\nSchema 契约 / Pandera\n脏行隔离 Quarantine"]
    DQ --> TS["2. 时间序列规范\n统一 UTC / 显式补齐网格\n因果重采样与滚动窗口"]
    TS --> AD["3. 稳健异常检测\nIQR / MAD 替代脆弱 3-Sigma\n区分真实业务尖峰 vs 采集故障"]
    AD --> VIZ["4. 诚信科学可视化\nMatplotlib OO / Small Multiples\n零基线 / 单位时区 / 显式缺口"]
```

---

## 数据质量工程防线（Garbage In, Garbage Out）

### 六大高频脏数据陷阱全景

真实生产数据从来不是教材里的干净 CSV。下表汇总了工程中最常导致静默偏差的六类脏数据及精准防线：

| 脏数据类型 | 典型现场 | 隐蔽危害 | 工程防线 |
| :--- | :--- | :--- | :--- |
| **1. 重复主键** | 埋点重试、上游补数未幂等写入同一 `event_id` | 聚合总额翻倍、`JOIN` 引发笛卡尔积爆炸 | 入库/读取即校验 `unique=True`，显式按版本时间戳去重 |
| **2. 隐式类型漂移** | 百万行数值列里混入一格 `"N/A"` / `"--"` / `"¥120"` | 整列退化为字符串或 `object`，数值比较变成字典序比较 | 声明显式 `schema` / `dtypes` 拒绝隐式推断，统一清洗后再强转 |
| **3. 缺失值混用魔数** | 同一列同时出现 `-999`、`0`、`""`、`"NULL"`、`NaN` | `-999` 被当成真实温度或金额参与 `mean()`，严重拉偏指标 | 读取阶段通过 `null_values=["", "N/A", "NULL", "-999"]` 统一归一化为真缺失值 |
| **4. 单位与口径混杂** | 历史表存 `cm` 新表存 `m`；部分渠道含税、部分不含税 | 同比环比骤增 100 倍，或跨地区汇总毫无物理意义 | 列名强制携带单位后缀（`height_m`、`latency_ms`、`amount_usd_ex_tax`） |
| **5. 时区混杂与 DST** | 部分记录带 `+08:00`、部分为无时区本地时间、跨夏令时跳变 | 跨天聚合错位 8 小时，夏令时切换日出现 23 小时或 25 小时 | 入口统一解析为 **UTC** 带时区时间戳，仅在最终展示层转本地时区 |
| **6. 截断与编码损坏** | UTF-8 BOM、GBK 乱码、Excel 把 18 位订单号转科学计数法丢精度 | 主键前导零丢失（`"00123"` → `123`），关联匹配率暴跌 | ID/邮编/手机号一律显式指定为字符串列；显式声明 `utf-8-sig` 编码 |

### 声明式 Schema 数据契约校验思维

把数据清洗散落在几十个 `if` 和临时补丁里极难维护。现代数据工程主张**契约优先（Schema-First）**：在管道入口定义一份声明式 Schema，像 API 的 Pydantic 模型一样，对每一列的**类型、空值策略、值域范围、唯一性与跨列不变量**做集中校验。

在 Python 数据生态中，**`Pandera`**（同时支持 `pandas` 与 `Polars`）是声明式表格契约的代表工具：

```python
import pandera.polars as pa
import polars as pl


class SensorReadingSchema(pa.DataFrameModel):
    """传感器观测表的强类型数据契约。"""

    reading_id: str = pa.Field(unique=True, nullable=False)
    station_id: str = pa.Field(isin=["BJ", "SH", "GZ"], nullable=False)
    # 物理边界校验：过滤魔数 -999 或传感器漂移爆表值
    temp_c: float = pa.Field(ge=-60.0, le=70.0, nullable=True)
    humidity_pct: float = pa.Field(ge=0.0, le=100.0, nullable=True)

    @pa.dataframe_check
    def not_both_missing(cls, data: pa.PolarsData) -> pl.LazyFrame:
        # 跨列不变量：温度与湿度不能同时缺失
        return data.lazyframe.select(
            pl.col("temp_c").is_not_null() | pl.col("humidity_pct").is_not_null()
        )


# 校验模式：lazy=True 一次性收集全部违约规则，而非遇到第一个错就中断
# valid_df = SensorReadingSchema.validate(raw_df, lazy=True)
```

!!! tip "两条处理策略：Fail-Fast vs Quarantine（脏行隔离）"
    - **Fail-Fast（快速熔断）**：适合财务结算、核心维表更新——只要有一条违背主键唯一或金额非法，整批拒绝并告警人工介入；
    - **Quarantine（隔离死信表）**：适合高吞吐日志与 IoT 采集——把合法行送入主表，把脏行连同**具体失败原因列表**路由到 `quarantine` 隔离表供后续排查，同时监控脏行率（如超过 `1%` 触发告警）。

下面的纯标准库 Python 示例实现了一个轻量、可运行的“契约校验 + 脏行隔离门禁”：

```python
import math
from typing import Any

MISSING_TOKENS = {"", "N/A", "NA", "NULL", "null", "--", "-999"}


def quarantine_gate(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """将输入记录拆分为 (clean_rows, quarantined_rows)，每条脏行附带完整错误原因。"""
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
    {"reading_id": "R002", "temp_c": "-999"},       # 魔数归一化为 None（合法缺测）
    {"reading_id": "R001", "temp_c": "24.0"},       # 重复主键 -> 隔离
    {"reading_id": "R003", "temp_c": "bad_str"},    # 类型漂移 -> 隔离
    {"reading_id": "R004", "temp_c": 999.0},        # 超物理范围 -> 隔离
]
good, bad = quarantine_gate(raw_batch)
assert len(good) == 2 and good[1]["temp_c"] is None
assert len(bad) == 3
assert [b["reading_id"] for b in bad] == ["R001", "R003", "R004"]
```

---

## 时间序列分析核心规范

时间序列分析与其他表格数据最大的不同，在于**时间具有不可逆的因果方向（Arrow of Time）**以及**物理间隔可以不均匀**。忽视这两点，几乎必然产出“回测完美、上线崩盘”的伪结论。

### 1. 时区对齐与显式补齐缺失时间网格

- **统一存储与计算时区为 UTC**：入口使用标准库 `zoneinfo.ZoneInfo` 将本地时间显式转换为 UTC，规避夏令时（DST）导致的一年两次“缺失 1 小时 / 重复 1 小时”边界坑；
- **严禁直接对不均匀采样做按行数的窗口平均！**
  设想传感器原计划每小时上报 1 次，但因为断网缺失了 10:00~15:00 共 6 个小时的数据。如果你直接调用 `df["val"].rolling(3).mean()`，16:00 那一行的“3 行均值”其实混合了 `08:00`、`09:00` 和 `16:00`——物理跨度偷偷变成了 8 小时！
  **正确做法**：先按目标步长**显式补齐完整时间网格（Reindex / `upsample`）**，让缺测时刻以 `null` / `NaN` 显式暴露出来；或者直接采用**基于真实时间长度的窗口**（如 `"3h"` / `"7d"`）。

### 2. 重采样（Resampling / `group_by_dynamic`）与防未来信息泄露

重采样分为两个方向，各自有必须恪守的边界契约：

- **降采样（Downsampling，如分钟级 → 小时级聚合）**：
  必须显式明确两件事——**区间开闭性**（默认推荐左闭右开 `[10:00, 11:00)`，即 `closed="left"`）与**时间戳标签归属**（`label="left"` 标成 `10:00` 还是 `label="right"` 标成 `11:00`）。特别在因果监控或预测特征里，用 `label="right"` 标记 `11:00` 表示“截至 11:00 才观测完毕的过去 1 小时聚合值”，能从根源上防止在 `10:05` 误用尚未结束的 `[10:00, 11:00)` 聚合结果！
- **升采样（Upsampling，如小时级 → 15 分钟级）与填充铁律**：
  - **允许（因果安全）**：**前向填充 `ffill`（LOCF）**，仅把过去最新已知观测延展到当前时刻——并且通常必须设置 **`limit`**（如最多连续前向填充 2 个步长），避免传感器彻底离线 3 天却一直用 3 天前的旧温度假装在线；
  - **绝对禁止（预测 / 回测 / 在线风控场景）**：**后向填充 `bfill`、双向线性插值（`interpolate()`）、全局均值/中位数填充**！因为它们全部使用了 `t` 时刻**之后**才发生的未来数据来填补过去，造成严重的**未来信息泄露（Look-ahead Bias / Data Leakage）**。

```python
import polars as pl

# 现代 Polars 1.x 时序处理规范：排序 -> 显式补齐网格 -> 因果重采样与时间窗口
def build_causal_hourly_features(lf: pl.LazyFrame) -> pl.LazyFrame:
    return (
        lf.sort("ts_utc")
        # 1. 降采样到 1 小时桶：左闭右开 [t, t+1h)，label="right" 表明聚合结果在桶结束时刻才可用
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
        # 2. 基于真实时间长度（"6h"）计算严格因果滚动均值（只看当前及过去 6 小时，绝不 center=True）
        .with_columns(
            rolling_6h_mean=pl.col("hourly_mean")
            .rolling_mean_by("ts_utc", window_size="6h")
            .over("station_id"),
            # 3. 因果前向填充，且限制最多连续填补 2 个缺测小时
            hourly_mean_ffill=pl.col("hourly_mean")
            .forward_fill(limit=2)
            .over("station_id"),
        )
    )
```

### 3. 因果滚动窗口与指数加权移动平均（EWMA）

滚动统计除了等权滑动平均（SMA），在流式监控和实时平滑中最常用的是**指数加权移动平均（EWMA）**。其递推形式极其优雅，只需 `O(1)` 状态内存，且对近期变化响应远快于长窗口等权平均：

$$S_t = \alpha \cdot x_t + (1 - \alpha) \cdot S_{t-1}, \quad \alpha \in (0, 1]$$

其中衰减系数 `alpha` 越大，新观测权重越高、响应越灵敏但噪声越大；`alpha` 越小，曲线越平滑但滞后越大。下面的纯标准库 Python 代码演示了“严格因果时间窗口均值”与“支持缺测透传的在线 EWMA”：

```python
from collections import deque
from datetime import datetime, timedelta, timezone


def causal_time_window_mean(
    points: list[tuple[datetime, float | None]],
    window: timedelta,
) -> list[float | None]:
    """按真实时间间隔计算严格因果滚动均值，仅回看 [t - window, t] 内的有效观测。"""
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
    """O(1) 状态的因果 EWMA；遇到缺测 None 时保持上一状态而不污染平滑值。"""
    assert 0.0 < alpha <= 1.0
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
    # 中间缺测 5 小时后在 +6h 恢复上报
    (t0 + timedelta(hours=6), 40.0),
]

# 2 小时真实时间窗在 +6h 处只包含 +6h 自己（+0h 与 +1h 已滑出 2h 窗口），绝不错误混入 5 小时前的数据！
means = causal_time_window_mean(series, window=timedelta(hours=2))
assert means == [10.0, 15.0, 40.0]

ew = causal_ewma([10.0, None, 20.0], alpha=0.5)
assert ew == [10.0, 10.0, 15.0]
```

---

## 异常点检测基础方法对比

发现异常点时，许多工程师的第一反应是套用教科书里的 **3-Sigma 规则（Z-score）**——但在脏数据泛滥的真实世界里，3-Sigma 恰恰是最容易**自我失效**的方法。

### 为什么经典 3-Sigma（Z-score）如此脆弱？

经典 Z-score 定义为样本偏离算术均值的标准差倍数：

$$z_i = \frac{x_i - \mu}{\sigma}$$

它的致命弱点在于**掩蔽效应（Masking Effect）**：均值和标准差的崩溃点（Breakdown Point）都是 **0%**——只要数据里混入哪怕 **1 个**极端故障值（例如传感器故障上报 `100000.0`），均值与标准差本身就会被瞬间撑大，结果不仅其他中等异常点的 Z-score 全被压低成“正常”，甚至当样本量较小时连那个极端故障点自身都未必超过 3-Sigma！

### 两种工业级稳健替代：IQR 与 MAD（Modified Z-score）

#### 1. IQR（四分位距法，Tukey Fences）

利用第 25 百分位 `Q1` 和第 75 百分位 `Q3`（崩溃点 25%），定义四分位距与正常围栏：

$$\text{IQR} = Q_3 - Q_1, \quad \text{正常区间} = [Q_1 - 1.5 \cdot \text{IQR},\; Q_3 + 1.5 \cdot \text{IQR}]$$

对单侧偏态分布（如请求延迟、订单金额）明显比对称的 3-Sigma 更自然。

#### 2. MAD（中位数绝对偏差 / Modified Z-score）

用中位数替代均值，用中位数绝对偏差替代标准差（崩溃点高达 **50%**，即使将近一半数据损坏依然稳健！）：

$$\text{MAD} = \text{median}(|x_i - \tilde{x}|), \quad M_i = \frac{0.6745 \cdot (x_i - \tilde{x})}{\text{MAD}}$$

其中常数 `0.6745` 是标准正态分布的四分位校准系数（使正态样本下 `MAD / 0.6745` 渐近等于标准差），工业经验通常将 `|M_i| > 3.5` 判为异常点。

!!! warning "工程边界防护：`MAD == 0` 退化情况"
    如果超过 50% 的样本恰好取相同常量（例如绝大多数时段错误数都是 `0`），则 `MAD == 0`，直接做除法会触发 `ZeroDivisionError`！此时应先检查 `MAD == 0`，退化为基于业务阈值或 `IQR` / 分位数阈值（如 `p99`）判定。

| 检测方法 | 中心与尺度统计量 | 崩溃点（抗污染能力） | 适用分布与场景 | 核心注意事项 |
| :--- | :--- | :---: | :--- | :--- |
| **3-Sigma（Z-score）** | 均值 + 标准差 | **0%（极脆弱）** | 近似正态且已先剔除极端坏值的理想测量 | 易受单点极端故障值引发掩蔽效应 |
| **IQR（四分位距）** | `Q1`、`Q3` | **25%（稳健）** | 通用探索、偏态分布、箱线图离群标注 | 系数 `1.5`（温和）或 `3.0`（极端）可按业务调节 |
| **MAD（Modified Z-score）** | 中位数 + 中位绝对偏差 | **50%（极稳健）** | 传感器监控、延迟毛刺、含批量污染的数据集 | 必须处理 `MAD == 0` 退化边界 |

### 关键排查清单：区分“真实业务尖峰”与“传感器/采集故障”

统计算法只能告诉你“**这个点很不寻常**”，永远不能自动替你决定“**应该删掉它还是拉响业务警报**”！在动手剔除任何异常点之前，对照这份五步排查清单：

1. **物理与业务硬边界检查**：温度 `-999°C`、人体心率 `0` 或延迟 `-12ms` 是绝对不可能发生的采集故障，可直接标记清洗；而单日 GMV 暴涨 8 倍完全可能是真实大促！
2. **多维度交叉印证**：单站指标飙升时，核对关联指标是否同步变化（如流量飙升时，订单量、CDN 带宽、支付回调是否同步上升？如果只有 PV 翻倍而支付与带宽毫无波澜，极可能是爬虫或埋点重复上报）。
3. **时间戳与批量特征检查**：观察异常点是否伴随**重复 `event_id`、整点突刺（断网重连后的离线缓存批量补传堆叠）、或设备固件版本升级时间点**。
4. **上游变更溯源**：确认异常发生前后是否有 SDK 发版、汇率/单位切换、ETL 调度重跑或外部活动上线。
5. **标记而非物理毁灭**：生产管道中尽量新增布尔标记列（如 `is_anomaly`、`anomaly_reason`）或写入隔离表，保留原始值可追溯性，绝不在原始数据湖里静默原地抹除记录。

---

## 科学数据可视化工程与诚信准则

可视化不仅用于给汇报做装饰，更是数据分析中**最快发现分布偏态、周期断层与脏数据集群的诊断仪器**（著名的 Anscombe 四重奏证明：均值、方差和相关系数完全相同的四组数据，画出来形态截然不同）。

### `Matplotlib` 面向对象（OO）核心模型

`Matplotlib` 提供两套风格：`pyplot` 隐式全局状态机（`plt.plot(...)` / `plt.title(...)`）与**面向对象（OO）模型（`fig, ax = plt.subplots(...)`）**。

**生产与科研铁律：始终使用面向对象模型！**
- `Figure`（`fig`）：代表整张画布，负责尺寸、DPI、全局标题、子图排版（`constrained_layout=True`）与导出保存；
- `Axes`（`ax`）：代表单个坐标系，负责具体曲线、坐标标签、图例、网格与注释；
- 使用 `ax.plot()`、`ax.set_title()`、`ax.set_xlabel()` 可以把任意绘图逻辑封装为干净的纯函数 `def plot_metric(ax, df): ...`，自由组合进单图或多子图网格，彻底告别全局状态串味。

### 多子图小倍数图（Small Multiples）告别“意大利面条图”

当你要对比 6～12 个站点或业务线的趋势时，把所有折线全挤在同一张图里，只会得到一团五颜六色、彻底无法辨认的**“意大利面条图（Spaghetti Chart）”**。

**最佳替代方案：小倍数图（Small Multiples / Facet Grid）**：
- 每个站点占据一个独立子图，**强制共享 `sharex=True, sharey=True`** 保证视觉尺度完全可比；
- 在每个子图底层用极淡的灰色画出其余站点（或全局中位数）作为背景参考线，前景用高亮强调色突出当前站点，同时显式灰底标注缺测区间！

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

    # 显式创建 Figure 与 Axes 数组，开启 layout="constrained" 自动防止标签重叠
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
        # 1. 背景绘制所有其他站点（浅灰低透明度），方便横向参照高低
        for other_name, other_vals in series_by_station.items():
            if other_name != station:
                ax.plot(x, other_vals, color="#D1D5DB", linewidth=1.0, alpha=0.7)

        # 2. 前景高亮当前站点；NaN 位置 Matplotlib 会自然断开折线，不伪造平滑连接
        vals = np.asarray(series_by_station[station], dtype=float)
        ax.plot(x, vals, color="#2563EB", linewidth=2.2, marker="o", markersize=4)

        # 3. 显式灰底标出缺测区间（视觉诚信：明确告知读者该时段无观测）
        missing_idx = np.where(np.isnan(vals))[0]
        for m in missing_idx:
            ax.axvspan(m - 0.35, m + 0.35, color="#FEE2E2", alpha=0.5, zorder=0)

        ax.set_title(f"站点 {station}（n={int(np.sum(~np.isnan(vals)))}）", loc="left")
        ax.grid(axis="y", linestyle="--", alpha=0.35)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    # 隐藏多余空子图
    for extra_ax in axes_flat[n:]:
        extra_ax.set_visible(False)

    fig.supxlabel("日期（UTC）")
    fig.supylabel("日均气温 (°C)")
    fig.suptitle("多站点日均气温趋势对比（红底为缺测时段）", fontsize=13)
    fig.savefig(output_path, dpi=200)
    plt.close(fig)  # 批处理/服务端绘图务必显式释放 Figure 防止内存泄漏！
```

### Python 可视化生态选型速查

| 库 | 核心范式 | 强项场景 | 适用阶段 |
| :--- | :--- | :--- | :--- |
| **`Matplotlib`** | 命令式/面向对象底层绘图引擎 | 论文出版级排版、精细注释、自定义复杂子图与静默批量出图 | 最终报告、自动化告警图、科研论文 |
| **`Seaborn`** | 基于 Matplotlib 的统计高层封装 | 分布直方图/核密度（`displot`）、箱线/小提琴图、关系分面（`relplot`） | 快速统计探索（EDA） |
| **`Plotly`** | 浏览器交互式图表（基于 JS） | 悬停查看精确数值、框选缩放时间轴、Web 仪表盘嵌入 | 交互探索、业务大屏、HTML 分享 |
| **`Altair`** | 声明式图形语法（Vega-Lite） | 用极简代码表达多维映射、联动刷选（Linked Brushing）、强声明规范 | 中等规模交互分析、数据新闻 |

### 信息图表诚信准则（Visual Integrity Checklist）

一张误导性的图表比没有图表更危险。交付任何分析图之前，逐项核对以下五条准则：

1. **柱状图必须从零基线开始（`y = 0`）**：柱状图靠柱体长度（面积）编码数值大小，截断 Y 轴（例如从 95 画到 100）会把 2% 的微小差异夸张成视觉上的“暴涨 5 倍”。（折线图主要编码变化斜率，可按需合理缩放 Y 轴，但刻度必须醒目。）
2. **标注完整上下文**：标题或轴标签必须写清**物理单位（`°C` / `ms` / `USD`）、时间粒度（`1h` / `1d`）、时区（`UTC` / `Asia/Shanghai`）以及有效样本量 `n`**。
3. **显式标出缺测区间，绝不连直线伪造数据**：在绘图数据中把缺测时间网格保留为 `NaN`，让曲线自然断开并用浅色底纹标出缺测段，绝不直接跳过缺测点画一条误导性的斜直线。
4. **慎用双 Y 轴（Dual Axis）**：随意调整左右两侧 Y 轴的比例尺，可以让两条毫无因果关系的曲线看起来完美重合；优先拆成上下共享 X 轴的两张对齐子图！
5. **使用感知均匀且对色盲友好的配色**：避免默认彩虹色表（`jet` 会制造虚假视觉边界），连续值优先选 `viridis` / `cividis`，分类值优先选 **Okabe-Ito** 等色盲友好色板，并用灰阶弱化背景、用高饱和色聚焦结论。

---

## 练习与实战

### 练习 1：扩展数据质量门禁，拦截多维脏数据并输出审计摘要（纯 Python 可运行）

请编写一个纯标准库 Python 函数 `validate_orders_batch(rows)`，对一批原始订单记录执行以下 5 项契约检查，并返回 `(clean_rows, quarantined_rows, summary)`：
1. `order_id` 必须为非空字符串且批次内唯一（重复则隔离）；
2. `amount_usd` 必须可解析为有限浮点数且严格满足 `0.0 < amount_usd <= 100_000.0`（注意拒绝 `"N/A"`、`"-999"`、`NaN`、布尔值与负数）；
3. `event_ts` 必须为合法 ISO-8601 带时区时间戳（拒绝无时区 naive 时间，防止时区混杂），并统一归一化为 **UTC**；
4. 每条被隔离的脏行必须携带完整的 `_errors` 列表（一次收集该行所有错误，而不是遇到第一个错就中断）；
5. `summary` 汇报 `total`、`clean`、`quarantined` 与 `quarantine_rate`。

??? success "点击查看答案与解析"

    在管道入口强制拒绝无时区 naive 时间戳并统一归一化到 UTC，同时一次收集每行的全部违规项，是构建可维护 ETL 门禁的标准实践：

    ```python
    import math
    from datetime import datetime, timezone
    from typing import Any

    BAD_STRINGS = {"", "N/A", "NA", "NULL", "null", "--", "-999"}


    def validate_orders_batch(
        rows: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        clean: list[dict[str, Any]] = []
        quarantined: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for row in rows:
            errors: list[str] = []

            # 1. 主键非空且唯一
            raw_id = row.get("order_id")
            order_id = raw_id.strip() if isinstance(raw_id, str) else ""
            if not order_id:
                errors.append("order_id 必须为非空字符串")
            elif order_id in seen_ids:
                errors.append(f"order_id 重复: {order_id}")

            # 2. 金额合法性校验（拒绝 bool / NaN / 魔数 / 越界）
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

            # 3. 带时区时间戳强制校验并归一化为 UTC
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
        {"order_id": "O-01", "amount_usd": 50.0, "event_ts": "2026-11-01T02:05:00+00:00"},    # 重复 ID
        {"order_id": "O-02", "amount_usd": "-999", "event_ts": "2026-11-01T10:00:00"},        # 魔数 + naive 时区（同时报 2 错）
        {"order_id": "O-03", "amount_usd": True, "event_ts": "2026-11-01T03:00:00Z"},         # bool 伪装数值
        {"order_id": "O-04", "amount_usd": 88.0, "event_ts": "2026-11-01T03:00:00Z"},         # 合法
    ]

    clean_rows, bad_rows, report = validate_orders_batch(sample)
    assert report == {"total": 5, "clean": 2, "quarantined": 3, "quarantine_rate": 0.6}
    assert clean_rows[0]["event_ts_utc"].hour == 2  # +08:00 10:00 正确归一化为 UTC 02:00
    assert len(bad_rows[1]["_errors"]) == 2         # 一次性捕获了魔数金额与无时区两个错误
    ```

### 练习 2：量化演示“忽略网格补齐”与“`bfill` 泄露未来信息”的误差（纯 Python 可运行）

假设某设备按天采集指标，但在 Day 3 缺测，且在 Day 4 突然发生一次业务故障飙升（观测序列为：Day 1 = `10.0`、Day 2 = `12.0`、Day 4 = `100.0`）。
请用纯标准库 Python 编写实验代码对比：
1. **错误做法 A（不补齐网格直接按 2 行滑窗）**：在 Day 4 会把 Day 2 和 Day 4 混在一起算均值；
2. **错误做法 B（补齐网格后用 `bfill` 填补 Day 3）**：在 Day 3 就提前偷看到了 Day 4 的故障值 `100.0`（严重未来泄露！）；
3. **正确做法（显式补齐网格 + `ffill` 因果填充 / 显式保留 `None`）**：在 Day 3 绝不出现任何来自 Day 4 的信息，用断言验证三者差异。

??? success "点击查看答案与解析"

    这个微小却极具冲击力的对照实验直观揭示了为什么特征工程和回测必须严格显式补齐网格并禁用 `bfill`：

    ```python
    # 原始不均匀采样：(day, value)，缺少 Day 3
    raw_obs = [(1, 10.0), (2, 12.0), (4, 100.0)]

    # 1. 反模式 A：不补齐时间网格，直接按最近 2 行求平均
    # 在 Day 4 位置错误地把 2 天前的 Day 2 (12.0) 当成“昨天”参与 2 日滑动均值！
    naive_row_2d_avg_day4 = (raw_obs[1][1] + raw_obs[2][1]) / 2.0
    assert naive_row_2d_avg_day4 == 56.0  # 严重低估了 Day 4 真实情况

    # 2. 先显式构建完整逐日网格 Day 1..4，缺测位置显式标记为 None
    obs_map = dict(raw_obs)
    grid_days = [1, 2, 3, 4]
    grid_vals: list[float | None] = [obs_map.get(d) for d in grid_days]
    assert grid_vals == [10.0, 12.0, None, 100.0]

    # 3. 反模式 B：bfill 后向填充 -> Day 3 竟然提前“预知”了 Day 4 才会发生的 100.0 故障！
    bfilled = list(grid_vals)
    for i in range(len(bfilled) - 2, -1, -1):
        if bfilled[i] is None:
            bfilled[i] = bfilled[i + 1]
    assert bfilled[2] == 100.0  # 致命未来信息泄露！

    # 4. 因果安全策略 1：保留 None（真实时间窗 [d-1, d] 在 Day 4 只看 Day 3(None) 与 Day 4(100.0)）
    causal_2d_window_day4 = [v for v in grid_vals[2:4] if v is not None]
    assert sum(causal_2d_window_day4) / len(causal_2d_window_day4) == 100.0

    # 5. 因果安全策略 2：前向填充 ffill（Day 3 只使用过去最近已知值 Day 2 = 12.0，绝不偷看 Day 4）
    ffilled = list(grid_vals)
    for i in range(1, len(ffilled)):
        if ffilled[i] is None:
            ffilled[i] = ffilled[i - 1]
    assert ffilled == [10.0, 12.0, 12.0, 100.0]
    assert ffilled[2] == 12.0  # 完全因果，无未来泄露
    ```

### 练习 3：构造极端污染数据集，实战对比 Z-score vs IQR vs MAD（纯 Python 可运行）

设一组正常响应延迟（毫秒）为 `[20, 21, 19, 22, 20, 21, 19, 20, 22, 21]`，但其中混入了 **1 个中等异常值 `85`** 和 **1 个极端传感器故障值 `5000`**。
请用纯标准库 Python 实现三种异常检测器：`detect_zscore(xs, thresh=3.0)`、`detect_iqr(xs, k=1.5)` 和 `detect_mad(xs, thresh=3.5)`（包含 `MAD == 0` 退化防护），并验证：
1. 在极端值 `5000` 的掩蔽效应下，经典 3-Sigma **彻底漏检了 `85`**（甚至若仅以 3.0 为阈值还可能漏检 `5000`）；
2. **IQR** 与 **MAD** 都能毫无压力地同时精准捕获 `85` 与 `5000`，且不误伤任何正常点；
3. 当输入全为常量 `[5, 5, 5, 5, 5]` 导致 `MAD == 0` 时，`detect_mad` 不会抛出除零异常。

??? success "点击查看答案与解析"

    通过下面这段零依赖可执行实验，可以清晰验证为什么生产监控与数据清洗应当默认优先选用 **IQR / MAD**，而不是脆弱的 3-Sigma：

    ```python
    import math
    import statistics


    def detect_zscore(xs: list[float], thresh: float = 3.0) -> list[int]:
        """返回触发 |z| > thresh 的样本下标列表。"""
        if len(xs) < 2:
            return []
        mean = statistics.fmean(xs)
        stdev = statistics.pstdev(xs)
        if stdev == 0.0:
            return []
        return [i for i, x in enumerate(xs) if abs((x - mean) / stdev) > thresh]


    def _percentile(sorted_xs: list[float], p: float) -> float:
        """线性插值分位数（等价于 NumPy 默认 linear 方法）。"""
        pos = (len(sorted_xs) - 1) * p
        lo = math.floor(pos)
        hi = math.ceil(pos)
        if lo == hi:
            return sorted_xs[lo]
        return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


    def detect_iqr(xs: list[float], k: float = 1.5) -> list[int]:
        """返回超出 [Q1 - k*IQR, Q3 + k*IQR] 围栏的样本下标列表。"""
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
        """返回触发 Modified Z-score |M_i| > thresh 的样本下标列表，含 MAD==0 防护。"""
        if not xs:
            return []
        med = statistics.median(xs)
        abs_devs = [abs(x - med) for x in xs]
        mad = statistics.median(abs_devs)
        if mad == 0.0:
            # 超过半数样本相同：退化为检测明显偏离中位数的非零点（且绝不抛 ZeroDivisionError）
            return [i for i, x in enumerate(xs) if x != med]
        return [
            i
            for i, x in enumerate(xs)
            if abs(0.6745 * (x - med) / mad) > thresh
        ]


    latencies = [20.0, 21.0, 19.0, 22.0, 20.0, 21.0, 19.0, 20.0, 22.0, 21.0, 85.0, 5000.0]

    z_hits = detect_zscore(latencies, thresh=3.0)
    iqr_hits = detect_iqr(latencies, k=1.5)
    mad_hits = detect_mad(latencies, thresh=3.5)

    # 1. 掩蔽效应：5000 把均值和标准差撑到巨大，导致 Z-score 对 85（下标 10）彻底漏检！
    assert 10 not in z_hits
    assert z_hits == [11]

    # 2. IQR 与 MAD 稳健无惧极端污染，精准捕获下标 10 (85ms) 和下标 11 (5000ms)，零误报！
    assert iqr_hits == [10, 11]
    assert mad_hits == [10, 11]

    # 3. MAD == 0 退化边界保护：全常量不报错，含单点脉冲仍可检出
    assert detect_mad([5.0, 5.0, 5.0, 5.0, 5.0]) == []
    assert detect_mad([0.0, 0.0, 0.0, 0.0, 99.0]) == [4]
    ```
