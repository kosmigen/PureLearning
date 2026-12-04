# Polars 表达式与惰性查询引擎

当单机数据量从几十 MB 迈向几 GB 甚至数十 GB 时，传统 pandas 往往会撞上三堵高墙：**单线程受制于 GIL 只能跑满 1 个核**、**Eager 逐句执行产生大量中间拷贝引发内存 OOM**，以及**隐式行索引与历史对象列带来的额外开销**。

**Polars** 是用 **Rust** 编写、基于 **Apache Arrow** 列式内存模型构建的现代 DataFrame 引擎。它把数据库领域的**声明式表达式、逻辑查询优化器（列裁剪 / 谓词下推 / 公共子表达式消除）**与**多线程流式执行引擎**直接带进了 Python，使一台普通笔记本就能以极低内存秒级处理数千万行 Parquet 数据。

```mermaid
flowchart LR
    Src["多文件 Parquet / Hive 分区\npl.scan_parquet(...)"] --> Plan["逻辑查询计划 (LazyFrame)\nfilter -> with_columns -> group_by"]
    Plan --> Opt["查询优化器 (Query Optimizer)\n投影下推 / 谓词下推 / CSE / 切片下推"]
    Opt --> Exec["Rust 多线程执行引擎\nArrow 列式 SIMD + 无 GIL 并行\n或 engine='streaming' 流式算子"]
    Exec --> Out["物化结果\n.collect() -> DataFrame\n或 .sink_parquet() 直接落盘"]
```

---

## 为什么现代单机数据处理转向 Polars？

### 底座一：Apache Arrow 列式内存布局

传统按行存储（Row-major）适合一次读取一整条记录，但数据分析查询（如“求华东区过去 30 天订单金额总和”）通常只关心 80 列中的 2～3 列。**Apache Arrow** 采用严格的**列式内存格式（Columnar In-Memory Format）**：

1. **同列值紧密连续排列**：CPU 缓存行（Cache Line）装入的每一个字节都是有用数据，配合 AVX2 / AVX-512 / NEON 等 SIMD 向量指令，单条 CPU 指令可同时对 4～16 个数值做过滤或累加；
2. **独立空值位图（Validity Bitmap）**：空值用 1 bit/行 的紧凑位图单独表示，整型列不再因为一个 `null` 而升格为 `float64`；
3. **跨引擎零拷贝互操作（Arrow C Data Interface）**：Polars、DuckDB、PyArrow、pandas（Arrow 后端）共享同一份内存规范，引擎之间传递千万行表只需交换内存指针，无需反序列化拷贝。

### 底座二：Rust 原生多线程与无隐式 `Index` 设计

- **彻底绕开 Python GIL**：Polars 的核心算子全部在 Rust 线程池（Rayon）中并行执行——过滤、哈希分组、排序、连接以及同一上下文里的多个表达式，默认自动打满全部 CPU 核心；
- **抛弃隐式行 `Index`**：Polars 刻意没有 pandas 的 `Index` / `MultiIndex` 概念，每张表就是干净的关系集合。这不仅省掉了维护索引对齐的内存与算力，也让链式管道彻底告别 `reset_index()` 与莫名其妙的索引对齐错位。

| 维度 | pandas（2.x 经典用法） | Polars（1.x 现代用法） |
| :--- | :--- | :--- |
| **底层实现** | C / Cython + NumPy（可选 Arrow 后端） | 纯 Rust + 原生 Apache Arrow 列式内存 |
| **并行能力** | 大多数操作单线程（受 GIL 制约） | 原生多线程并行，自动利用全部 CPU 核心 |
| **执行模式** | 仅 Eager（每一步立刻算完并分配内存） | **Eager + Lazy 惰性查询计划 + 流式执行** |
| **查询优化** | 无全局优化器（依赖开发者手工调优顺序） | 自动投影下推、谓词下推、CSE、切片下推 |
| **行索引模型** | 强依赖显式/隐式 `Index`、`MultiIndex` | **无 `Index`**（每行仅靠列值与位置标识） |
| **缺失值语义** | `np.nan`、`None`、`pd.NA` 历史并存 | 严格区分 **`null`（缺失）** 与 **`NaN`（浮点非法值）** |

---

## Polars 表达式（Expression）核心哲学

在 Polars 里，**表达式（`pl.Expr`）** 不是具体的数据数组，而是一棵**可组合、可优化、延迟求值的计算描述树**——你可以把它理解为“针对列的一段纯函数配方”。只有当表达式被放入某个**执行上下文（Context）**时，Polars 才会编译并并行执行它。

### 四大核心上下文（Contexts）

Polars 的绝大部分数据变换都收敛到这 4 个清晰统一的上下文中：

| 上下文 | 职责 | 行数变化 | 典型用途 |
| :--- | :--- | :--- | :--- |
| **`select(...)`** | 仅保留并计算指定的列/表达式 | 可不变或折叠为聚合标量 | 字段裁剪、派生报表视图 |
| **`with_columns(...)`** | 保留原有所有列，新增或覆写指定列 | 保持原行数不变 | 特征工程、新增派生指标 |
| **`filter(...)`** | 按布尔表达式筛选满足条件的行 | 减少或不变 | 条件过滤（可组合 `&`、`|`、`~`） |
| **`group_by(...).agg(...)`** | 按分组键聚合并对每组并行求值 | 折叠为分组数量 | 多维统计、组内列表收集与排序 |

!!! tip "同一上下文内的表达式自动并行！"
    把 5 个派生列放进**一次** `.with_columns([expr1, expr2, expr3, expr4, expr5])` 中，Rust 引擎会并行同时计算它们；如果写成 5 次串联的 `.with_columns(expr1).with_columns(expr2)...`，不仅丧失部分并行机会，还会增加不必要的阶段屏障（注：若 `expr2` 依赖刚创建的 `expr1`，才必须拆分到下一个 `.with_columns()`）。

### 表达式组合、多列批量变换与命名规范

Polars 支持在单个表达式里同时选中多列（通过列名列表、正则或 `polars.selectors`），再通过 `.name` 命名空间批量改名：

```python
import polars as pl
import polars.selectors as cs

df = pl.DataFrame(
    {
        "station": ["BJ", "BJ", "SH", "SH", "GZ"],
        "ts": ["2026-11-01", "2026-11-02", "2026-11-01", "2026-11-02", "2026-11-01"],
        "price_cny": [72.0, 144.0, 108.0, 216.0, 36.0],
        "cost_cny": [36.0, 72.0, 54.0, 108.0, 18.0],
    }
)

fx_rate = 7.2

# 1. 多列批量变换 + .name.suffix() / .name.replace()
# 2. pl.when().then().otherwise() 向量化条件分支
# 3. cs.numeric() 选择器按类型批量处理列
result = df.with_columns(
    (pl.col("price_cny", "cost_cny") / pl.lit(fx_rate)).round(2).name.suffix("_usd"),
    margin_pct=((pl.col("price_cny") - pl.col("cost_cny")) / pl.col("price_cny") * 100.0),
    tier=pl.when(pl.col("price_cny") >= 150.0)
    .then(pl.lit("high"))
    .when(pl.col("price_cny") >= 100.0)
    .then(pl.lit("mid"))
    .otherwise(pl.lit("low")),
).with_columns(
    cs.ends_with("_usd").fill_null(0.0)
)
```

### 窗口表达式 `.over(...)`：媲美 SQL 窗口函数

在 pandas 中，计算“组内排名”、“占本组总额比例”或“组内按时间排序的累计和”常常要在 `.transform()`、`.rank()` 和手工排序之间反复横跳。在 Polars 里，**任何表达式加上 `.over("group_col")` 就立刻升级为窗口表达式**，保留原表所有行，并在底层按分组多线程并行计算！

```python
import polars as pl

sales = pl.DataFrame(
    {
        "region": ["East", "East", "East", "West", "West"],
        "day": [1, 2, 3, 1, 2],
        "amount": [100.0, 250.0, 150.0, 80.0, 120.0],
    }
)

enriched = sales.with_columns(
    # 1. 组内总额与占比（保留 5 行）
    region_total=pl.col("amount").sum().over("region"),
    share_in_region=pl.col("amount") / pl.col("amount").sum().over("region"),
    # 2. 组内降序排名（dense 排名无跳号）
    rank_in_region=pl.col("amount").rank(method="dense", descending=True).over("region"),
    # 3. 组内按 day 排序后的累计求和（order_by 确保时序确定性）
    cum_amount=pl.col("amount").cum_sum().over("region", order_by="day"),
)
```

### 性能铁律：避免 `map_elements`（Python UDF 回调）

新手从 pandas 迁移到 Polars 时最常犯的性能杀手错误，就是习惯性调用 `.map_elements(lambda x: ...)`（相当于旧版的 `apply`）：

- **为什么它会毁掉性能？** `map_elements` 必须把 Arrow 列式缓冲区的每个值逐个拆箱成 Python 对象、抢占 GIL、在单线程 Python 解释器里调用你的回调函数，再把结果逐个装箱回 Arrow 内存——速度瞬间退化 **20x ~ 200x**，并且**彻底阻断查询优化器的表达式分析**！
- **正确做法**：99% 的业务变换都能用 Polars 原生命名空间拼出来——字符串用 `.str.*`、日期时间用 `.dt.*`、列表用 `.list.*`、结构体用 `.struct.*`、条件分支用 `pl.when().then().otherwise()`。只有在确实需要调用外部专用 Python 库且别无选择时，才退而使用 `map_batches`（按整块 Arrow/NumPy 批处理）或编写 Rust 插件。

```python
import polars as pl

df = pl.DataFrame({"raw_code": ["  ab-102 ", "cd-009", None]})

# 反模式（慢且单线程）：
# df.select(pl.col("raw_code").map_elements(lambda s: s.strip().upper().split("-")[0], return_dtype=pl.String))

# 正解（全向量化 + Rust 多线程 + 自动安全处理 null）：
clean = df.select(
    prefix=(
        pl.col("raw_code")
        .str.strip_chars()
        .str.to_uppercase()
        .str.split("-")
        .list.first()
        .fill_null("UNKNOWN")
    )
)
```

---

## Eager（`DataFrame`）vs Lazy（`LazyFrame`）惰性执行架构

Polars 同时提供两套 API：

- **Eager 模式（`pl.read_parquet` → `DataFrame`）**：像 pandas 一样，你写一行 `.filter(...)`，它就立刻把整张大表全量读进内存并生成中间表，再写 `.select(...)` 丢掉不需要的 78 列——**磁盘 I/O 与峰值内存早已浪费掉了**；
- **Lazy 模式（`pl.scan_parquet` / `.lazy()` → `LazyFrame`）**：所有的 `.filter()`、`.with_columns()`、`.join()`、`.group_by()` 都**不读取任何数据、不执行任何计算**，只是向逻辑查询计划（Logical Plan）里追加节点；直到最后一步调用 **`.collect()`**（物化为内存 `DataFrame`）或 **`.sink_parquet()`**（直接流式写盘）时，查询优化器才全局重写计划并一次性高效执行！

!!! tip "Polars 工程黄金准则"
    **默认总是从 Lazy 入口开始！**
    - 读文件永远优先用 `pl.scan_parquet(...)`、`pl.scan_csv(...)`、`pl.scan_ndjson(...)`，而不是 `pl.read_*`；
    - 即使手里已有内存中的 `DataFrame`，多步复杂转换前也先调用 `.lazy()`，让优化器帮你合并裁剪，最后一步再 `.collect()`。

---

## 查询优化器揭秘：读懂 `.explain()`

把一段惰性查询交给优化器前后，Polars 到底偷偷帮你做了哪些价值千金的加速？调用 **`lf.explain()`** 就能直接看到优化后的逻辑执行计划（调用 `lf.explain(optimized=False)` 可对比优化前的原始计划；在 Notebook 中还可以用 `lf.show_graph()` 渲染可视化 DAG）。

四大核心优化规则：

1. **投影下推（Projection Pushdown / 列裁剪）**：
   假设 Parquet 文件有 80 列、体积 10 GB，但你的最终查询只用到了 `region`、`ts`、`amount` 这 3 列。优化器会把所需列集合一路下推到最底层的 `Parquet SCAN` 算子，**磁盘上直接跳过其余 77 列的 I/O 与解压**（从 `80/80` 缩减为 `3/80`）！
2. **谓词下推（Predicate Pushdown）**：
   哪怕你把 `.filter(pl.col("ts") >= date(2026, 11, 1))` 写在了 `.with_columns(...)` 之后，只要过滤条件不依赖后面才算出的新列，优化器会自动把它**提前推到扫描阶段**，并利用 Parquet 文件中每个 **Row Group（行组）头部记录的 `min / max` 统计信息（Zone Maps）**，把整块不可能命中的 Row Group 乃至整个文件直接跳过！
3. **公共子表达式消除（Common Subexpression Elimination, CSE）**：
   如果在多个派生指标里重复写了相同的重计算子表达式（例如两次引用同一段复杂的聚合或字符串解析），优化器会只算一次并复用结果。
4. **切片下推（Slice Pushdown）**：
   像 `.head(100)` 这样的截取操作会被尽可能推近数据源，读够所需行数就提前停止扫描。

```python
from datetime import date
import polars as pl

# 典型生产级 Lazy 查询：先构建逻辑计划，不触碰磁盘
lf = (
    pl.scan_parquet("data/orders/*.parquet")
    .with_columns(net_amount=pl.col("amount") - pl.col("discount"))
    # 即便 filter 写在 with_columns 之后，针对原始列 order_date 的过滤依然会被下推！
    .filter(
        (pl.col("order_date") >= date(2026, 11, 1))
        & (pl.col("status") == "paid")
    )
    .group_by("region")
    .agg(
        order_cnt=pl.len(),
        total_net=pl.col("net_amount").sum(),
        p95_net=pl.col("net_amount").quantile(0.95),
    )
    .sort("total_net", descending=True)
)

# 1. 上线或调试大查询前，先打印优化后的执行计划！
# 重点检查最底部 Parquet SCAN 节点上的两行关键信息：
#   PROJECT 4/80 COLUMNS   <-- 确认列裁剪生效，只读了 4 列！
#   SELECTION: [...]       <-- 确认谓词下推到了磁盘扫描层！
print(lf.explain())

# 2. 确认计划无误后再真正触发执行
# report = lf.collect()
```

!!! warning "什么操作会悄悄阻断优化下推？"
    - 在过滤前插入了 **`map_elements`** 或不透明的自定义 Python 回调：优化器无法推断回调是否依赖其它列或是否有副作用，会直接截断投影/谓词下推；
    - 过早调用 **`.collect()`** 把中间结果物化，再重新 `.lazy()`：人为把逻辑计划切成了两段，后段的列裁剪和过滤再也传不到最前面的磁盘扫描。

---

## 多文件 Hive 分区扫描与流式引擎（Out-of-Core）

### Hive 分区目录扫描与分区裁剪

生产数据湖中，大规模 Parquet 通常按时间或业务维度分目录存储为 **Hive 风格分区（Hive Partitioning）**：

```text
data/events/
├── year=2026/
│   ├── month=10/
│   │   ├── part-000.parquet
│   │   └── part-001.parquet
│   └── month=11/
│       ├── part-000.parquet
│       └── part-001.parquet
```

使用 `pl.scan_parquet("data/events/**/*.parquet", hive_partitioning=True)` 时，Polars 会自动把目录路径中的 `year` 和 `month` 识别为虚拟列；当你加上 `.filter((pl.col("year") == 2026) & (pl.col("month") == 11))`，引擎会触发**分区裁剪（Partition Pruning）**——连 `month=10` 目录下的文件元信息都根本不会打开！

### 流式引擎处理大于物理 RAM 的超大规模数据

即便经过列裁剪与谓词下推，如果中间数据仍有 30 GB，而你的机器只有 16 GB 内存怎么办？

Polars 1.x 内置了全新的 **流式执行引擎（Streaming Engine）**，将数据切成小批次（Chunks）在流水线中流过各个算子，**无需把整张大表同时装进物理内存**（Out-of-Core）：

- **物化较小的聚合结果到内存**：调用 **`.collect(engine="streaming")`**（注意：现代 Polars 1.x 使用 `engine="streaming"` 替代旧版已废弃的 `streaming=True` 参数）；
- **大表 ETL 直接清洗写盘（结果依然很大时）**：直接调用 **`.sink_parquet("out.parquet")`**（或 `.sink_ipc(...)` / `.sink_csv(...)`），全程流式读、流式算、流式写盘，峰值内存常年稳定在几百 MB！

```python
import polars as pl

# 场景 1：扫描数十 GB Hive 分区事件日志，聚合为几十行的汇总表 -> 流式 collect
summary_lf = (
    pl.scan_parquet("data/events/**/*.parquet", hive_partitioning=True)
    .filter((pl.col("year") == 2026) & (pl.col("month") == 11))
    .filter(pl.col("event_type") == "purchase")
    .group_by("country", "device")
    .agg(
        events=pl.len(),
        gmv=pl.col("amount_usd").sum(),
    )
)

# 确认流式计划（查看算子是否进入 streaming 流水线）
print(summary_lf.explain(engine="streaming"))
# summary_df = summary_lf.collect(engine="streaming")

# 场景 2：清洗过滤 50 GB 原始日志并直接输出为压缩 Parquet -> 全程不将全表拉入内存
etl_lf = (
    pl.scan_parquet("data/raw_logs/**/*.parquet")
    .filter(pl.col("status_code") >= 400)
    .select("ts", "service", "status_code", "latency_ms", "trace_id")
)
# etl_lf.sink_parquet("data/error_logs_2026_11.parquet", compression="zstd")
```

!!! note "流式引擎的算子边界"
    大多数高频算子（过滤、投影、流式分组聚合、连接、外部归并排序等）均已支持流式执行，但极少数需要全局随机访问或自定义 Python UDF 的操作可能会回退到内存引擎。处理超大数据前，养成先运行 `lf.explain(engine="streaming")` 核查计划的习惯。

---

## 练习与实战

### 练习 1：消除 `map_elements` 与多余 `join`，改写为纯 Polars 表达式流水线

下面是一段低效的 Polars Eager 代码，既把全表立即读入了内存，又滥用了 `map_elements` 和二次 `join`。请用 **LazyFrame + 原生表达式 + `.over()` 窗口函数** 彻底重写它，使其全程无 Python 回调且触发列裁剪与谓词下推：

```python
# 低效写法（反模式）
import polars as pl


def slow_pipeline(path: str) -> pl.DataFrame:
    df = pl.read_parquet(path)
    df = df.filter(pl.col("amount") > 0)
    df = df.with_columns(
        domain=pl.col("email").map_elements(
            lambda s: s.split("@")[-1].lower(), return_dtype=pl.String
        )
    )
    totals = df.group_by("domain").agg(domain_total=pl.col("amount").sum())
    df = df.join(totals, on="domain", how="left")
    return df.select(
        "order_id",
        "domain",
        "amount",
        (pl.col("amount") / pl.col("domain_total")).alias("domain_share"),
    )
```

??? success "点击查看答案与解析"

    **改进要点**：
    1. 将 `pl.read_parquet(path)` 替换为 **`pl.scan_parquet(path)`**，进入 Lazy 计划自动只读 `order_id`、`email`、`amount` 三列，并下推 `amount > 0` 过滤条件；
    2. 用原生向量化字符串表达式 `.str.split("@").list.last().str.to_lowercase()` 替换 `map_elements`，重获 Rust 多线程加速；
    3. 用 **`.over("domain")`** 窗口表达式直接计算组内总和与占比，省去一次 `group_by` + `join`；
    4. 末尾使用 `.collect(engine="streaming")`（或直接返回 `LazyFrame` 交给上游决定物化还是 `.sink_parquet()`）。

    ```python
    import polars as pl


    def fast_pipeline(path: str) -> pl.DataFrame:
        return (
            pl.scan_parquet(path)
            .filter(pl.col("amount") > 0)
            .with_columns(
                domain=(
                    pl.col("email")
                    .str.split("@")
                    .list.last()
                    .str.to_lowercase()
                )
            )
            .select(
                "order_id",
                "domain",
                "amount",
                (pl.col("amount") / pl.col("amount").sum().over("domain")).alias(
                    "domain_share"
                ),
            )
            .collect(engine="streaming")
        )
    ```

### 练习 2：读懂执行计划，诊断为何优化器没能跳过 90% 的数据

假设某团队扫描 120 列、总大小 40 GB 的 Parquet 日志文件，执行计划如下片段所示：

```text
FILTER [(col("country")) == (String(CN))]
FROM
  PYTHON UDF / MAP_BATCHES
    Parquet SCAN [data/events/*.parquet]
    PROJECT */120 COLUMNS
```

请分析：
1. 从 `PROJECT */120 COLUMNS` 和 `FILTER` 所在的位置，可以断定发生了哪两个严重的性能退化？
2. 根因是什么？如何调整逻辑顺序使磁盘读取量下降 95% 以上？

??? success "点击查看答案与解析"

    1. **两个严重性能退化**：
       - **投影下推完全失效（`PROJECT */120 COLUMNS`）**：全部 120 列都被从磁盘解压并加载进了内存；
       - **谓词下推被截断（`FILTER` 停留在 `PYTHON UDF` 之上）**：`country == "CN"` 过滤条件没能下推到 `Parquet SCAN`，导致非中国区的行也被全部读出并送进了昂贵的 Python UDF 回调里白算一通，最后才扔掉。
    2. **根因与修复方案**：
       - 根因是在过滤与列裁剪之前，调用了不透明的 `map_batches` / `map_elements`（或 `.pipe(...)` 里的不透明 Python 函数），优化器无法证明该 UDF 只用到了哪几列、也不会修改 `country` 列，出于正确性保底只能放弃下推。
       - **修复步骤**：
         1. 首先尽可能把 Python UDF 改写为 Polars 原生表达式；
         2. 若确实必须保留局部 UDF，务必**先 `.filter(...)` 过滤原始列，再 `.select(...)` 显式裁剪出必需的少量列**，最后才在最小数据子集上调用 UDF，并再次运行 `.explain()` 确认底部变为 `PROJECT k/120 COLUMNS` 且 `SELECTION` 下推成功。

### 练习 3：手写迷你列式扫描与 Row Group 下推模拟器（纯 Python 可运行）

为了直觉化掌握 Polars / Parquet 的**投影下推（列裁剪）**与**谓词下推（基于 Row Group `min`/`max` 统计跳过整块数据）**，请用纯标准库 Python 实现一个 `scan_columnar_table(row_groups, needed_cols, min_ts)`：
- 每个 Row Group 包含 `meta`（每列的 `min`/`max` 统计）和按列存放的 `columns` 字典；
- 扫描器只读取满足 `meta["ts"]["max"] >= min_ts` 的 Row Group，且只触碰 `needed_cols` 里的列（记录实际读取的列单元总数 `cells_read`）；
- 用断言验证：对比全表无优化扫描，启用下推后实际读取的数据量大幅减少且查询结果完全一致。

??? success "点击查看答案与解析"

    真实的 Parquet 文件正是将大表横向切成多个 Row Group，每个 Row Group 内部按列独立压缩存储，并在文件尾（Footer）保存每个列块的 `min` / `max` 统计值（Zone Maps）。下面的纯 Python 模拟器完整再现了列裁剪与行组跳过机制：

    ```python
    from dataclasses import dataclass
    from typing import Any


    @dataclass(frozen=True)
    class RowGroup:
        rg_id: int
        stats: dict[str, tuple[Any, Any]]  # col -> (min_val, max_val)
        columns: dict[str, list[Any]]      # 列式存储：每列独立数组


    def build_sample_parquet() -> list[RowGroup]:
        # 构造 3 个按时间递增的 Row Group，每个包含 5 列（模拟宽表）
        groups: list[RowGroup] = []
        raw_specs = [
            (0, [10, 11, 12], [100.0, 200.0, 150.0]),
            (1, [20, 21, 22], [300.0, 400.0, 500.0]),
            (2, [30, 31, 32], [600.0, 700.0, 800.0]),
        ]
        for rg_id, ts_col, amt_col in raw_specs:
            n = len(ts_col)
            cols = {
                "ts": ts_col,
                "amount": amt_col,
                "unused_a": [f"a{i}" for i in range(n)],
                "unused_b": [f"b{i}" for i in range(n)],
                "unused_c": [f"c{i}" for i in range(n)],
            }
            stats = {"ts": (min(ts_col), max(ts_col)), "amount": (min(amt_col), max(amt_col))}
            groups.append(RowGroup(rg_id=rg_id, stats=stats, columns=cols))
        return groups


    def naive_full_scan(row_groups: list[RowGroup], min_ts: int) -> tuple[float, int]:
        """无下推：读取所有 Row Group 的所有列，最后再过滤求 amount 总和。"""
        cells_read = 0
        total = 0.0
        for rg in row_groups:
            n = len(rg.columns["ts"])
            # 模拟全量加载所有列
            loaded = {}
            for col_name, col_vals in rg.columns.items():
                cells_read += len(col_vals)
                loaded[col_name] = col_vals
            for i in range(n):
                if loaded["ts"][i] >= min_ts:
                    total += loaded["amount"][i]
        return total, cells_read


    def optimized_pushdown_scan(
        row_groups: list[RowGroup],
        needed_cols: tuple[str, ...],
        min_ts: int,
    ) -> tuple[float, int, list[int]]:
        """启用谓词下推（Zone Map 跳块）+ 投影下推（列裁剪）。"""
        cells_read = 0
        total = 0.0
        scanned_rg_ids: list[int] = []

        for rg in row_groups:
            _, ts_max = rg.stats["ts"]
            # 1. 谓词下推：整块最大时间戳都小于阈值 -> 直接跳过该 Row Group！
            if ts_max < min_ts:
                continue

            scanned_rg_ids.append(rg.rg_id)
            # 2. 投影下推：仅解码 needed_cols 中列出的列，完全不碰 unused_* 列！
            projected = {}
            for col_name in needed_cols:
                vals = rg.columns[col_name]
                cells_read += len(vals)
                projected[col_name] = vals

            for ts_val, amt_val in zip(projected["ts"], projected["amount"], strict=True):
                if ts_val >= min_ts:
                    total += amt_val

        return total, cells_read, scanned_rg_ids


    table = build_sample_parquet()
    naive_sum, naive_cells = naive_full_scan(table, min_ts=25)
    opt_sum, opt_cells, scanned_rgs = optimized_pushdown_scan(
        table, needed_cols=("ts", "amount"), min_ts=25
    )

    # 结果完全一致，但跳过了 RG 0 和 RG 1，且只读了 2/5 列：45 格骤降至 6 格（减少 86.7%）！
    assert naive_sum == opt_sum == 2100.0
    assert scanned_rgs == [2]
    assert naive_cells == 45 and opt_cells == 6
    ```
