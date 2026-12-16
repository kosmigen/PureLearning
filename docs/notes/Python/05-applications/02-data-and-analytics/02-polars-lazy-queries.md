# Polars 表达式与惰性查询

本文介绍 Polars 的列式内存架构、表达式与计算上下文、窗口函数、惰性查询优化（`explain()`）、Hive 分区裁剪以及流式执行（Out-of-Core）。语法以 Python 3.12–3.14 为基准，第三方库示例基于 Polars 1.x（可通过 `uv add polars` 安装）。

## 从一次惰性查询看列裁剪与过滤

表达式描述列的变换规则，惰性查询把多步操作组合成逻辑计划，直到最终需要结果时才交给优化器重写并执行。下面先用内存表观察执行计划与输出：

```python
import polars as pl

rows = pl.DataFrame(
    {
        "site": ["B", "A", "A", "B"],
        "count": [8, 10, 5, -1],
        "note": ["", "", "", "设备异常"],
    }
)
query = (
    rows.lazy()
    .filter(pl.col("count") >= 0)
    .group_by("site")
    .agg(pl.col("count").sum().alias("total"))
    .sort("site")
)
print(query.explain())
print(query.collect().rows())
```

末行输出：

```text
[('A', 15), ('B', 8)]
```

过滤条件 `count >= 0` 在分组求和之前生效，因此 `B` 的负值异常读数没有抵消正常值；`note` 列未出现在后续计算中，优化后的计划会跳过该列（计划节点文字随 Polars 版本略有差异）。内存表在 `.lazy()` 之前已经进入内存；把输入换成 `pl.scan_parquet("counts.parquet")` 即可在执行计划中观察磁盘层面的列裁剪与过滤下推。

## 什么时候值得用惰性查询 { #polars_1 }

### Apache Arrow 列式内存布局

传统按行存储适合单条记录的整行读写，而分析查询通常只需从几十上百列中取出少数几列做过滤和聚合。Polars 原生基于 **Apache Arrow 列式内存格式**：

1. **同列数值紧密连续存放**：CPU 缓存行装入的几乎全部是有效列数据，配合 AVX2 / AVX-512 / NEON 等 SIMD 指令，单条指令可并行处理多个元素；
2. **独立空值位图（Validity Bitmap）**：每行用 1 bit 单独标记是否缺失，整型列不会因为混入 `null` 而被静默升格为 `float64`；
3. **跨引擎零拷贝互操作（Arrow C Data Interface）**：Polars、DuckDB、PyArrow 以及启用 Arrow 后端的 pandas 共享同一套内存规范，彼此交换大表只需传递指针而无需反序列化。

### Rust 原生多线程与无隐式 `Index`

- **绕开 Python GIL**：过滤、哈希分组、排序、连接以及同一上下文内的多个表达式全部在 Rust 线程池（Rayon）中并行执行，自动利用多核 CPU；
- **不设隐式行 `Index`**：Polars 没有 pandas 的 `Index` / `MultiIndex` 概念，表就是纯粹的列集合，省去索引对齐开销和频繁的 `reset_index()`；
- **明确区分 `null` 与 `NaN`**：`null` 表示任意数据类型的缺失值，`NaN` 仅表示 IEEE-754 浮点运算产生的非数字结果（如 `0.0 / 0.0`），两者处理函数独立（`fill_null` vs `fill_nan`）。

| 维度 | pandas（2.x 常见用法） | Polars（1.x） |
| :--- | :--- | :--- |
| 底层实现 | C / Cython + NumPy（可选 Arrow 后端） | Rust + 原生 Apache Arrow 列式内存 |
| 并行能力 | 大多数算子受 GIL 限制以单线程为主 | 原生多线程并行，自动利用全部核心 |
| 执行模式 | Eager（每步立即求值并分配结果） | Eager + Lazy 惰性计划 + 流式执行 |
| 查询优化 | 无全局查询优化器，依赖手工调整步骤顺序 | 自动投影下推、谓词下推、CSE、切片下推 |
| 行索引模型 | 依赖 `Index` / `MultiIndex` 对齐 | 无 `Index`，仅按列值与行序操作 |
| 缺失值语义 | `np.nan`、`None`、`pd.NA` 并存 | 严格区分 `null`（缺失）与 `NaN`（浮点非法值） |

当流程包含多步过滤、宽表裁剪少数列或扫描多个 Parquet/CSV 文件时，使用惰性查询能让优化器看到全局边界并显著降低 I/O 与内存占用；若只是交互式检查一张小表并逐行确认中间值，直接 Eager 执行更直观。

## 表达式在什么上下文里计算 { #polars-expression }

Polars 表达式本身只是抽象计算描述，必须放入**上下文（Context）**才会真正求值。绝大多数表格变换都收敛在四个上下文中：

| 上下文 | 职责 | 行数变化 | 常见用途 |
| :--- | :--- | :--- | :--- |
| `select(...)` | 只保留并计算指定的列与表达式 | 不变，或折叠为聚合标量 | 字段裁剪、派生汇总视图 |
| `with_columns(...)` | 保留原有所有列，新增或替换指定列 | 保持原行数不变 | 特征衍生、清洗覆盖列 |
| `filter(...)` | 按布尔表达式保留满足条件的行 | 减少或不变 | 多条件过滤（`&`、`|`、`~`） |
| `group_by(...).agg(...)` | 按分组键聚合，每组并行求值 | 折叠为分组数量 | 多维汇总、组内列表收集与排序 |

把多个彼此独立的派生列放进**同一次** `.with_columns(...)` 或 `.select(...)` 调用中，Rust 引擎会并行计算它们；拆成多次串联调用会增加阶段同步屏障。只有当后面的表达式依赖前面刚生成的新列时，才需要拆分成下一次 `.with_columns(...)`。

### 多列选择、命名空间与条件分支

Polars 支持在单个表达式中同时匹配多列（列名列表、正则或 `polars.selectors`），并通过 `.name` 命名空间批量改名，用 `pl.when().then().otherwise()` 表达向量化分支：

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

result = df.with_columns(
    (pl.col("price_cny", "cost_cny") / pl.lit(fx_rate)).round(2).name.suffix("_usd"),
    margin_pct=(
        (pl.col("price_cny") - pl.col("cost_cny")) / pl.col("price_cny") * 100.0
    ),
    tier=pl.when(pl.col("price_cny") >= 150.0)
    .then(pl.lit("high"))
    .when(pl.col("price_cny") >= 100.0)
    .then(pl.lit("mid"))
    .otherwise(pl.lit("low")),
).with_columns(
    cs.ends_with("_usd").fill_null(0.0)
)
print(result)
```

### 窗口表达式 `.over(...)`

任意 Polars 表达式末尾接上 `.over("group_col")` 即可变为窗口表达式：保留原表所有行，在每个分组内部并行求值，省去 `group_by` 后再 `join` 回原表的开销。涉及顺序敏感的累计计算时，通过 `order_by` 显式指定组内排序键：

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
    region_total=pl.col("amount").sum().over("region"),
    share_in_region=pl.col("amount") / pl.col("amount").sum().over("region"),
    rank_in_region=pl.col("amount").rank(method="dense", descending=True).over("region"),
    cum_amount=pl.col("amount").cum_sum().over("region", order_by="day"),
)
print(enriched)
```

### 避免 `map_elements`（Python 逐元素回调）

从 pandas 迁入 Polars 时常见的性能退化，是用 `.map_elements(lambda x: ...)` 替代原生表达式：

- `map_elements` 需要对每一行切回 Python 解释器并争抢 GIL，吞吐量可能下降一到两个数量级；
- 优化器无法分析 Python 回调内部读写了哪些状态，会阻断下推优化。

字符串处理优先用 `.str`，日期时间用 `.dt`，列表用 `.list`，结构体用 `.struct`，条件判断用 `pl.when().then().otherwise()`。确实必须调用外部库（如分词器或特殊解析器）时，优先评估按批次操作的 `map_batches`，并放在过滤和列裁剪之后执行。

```python
import polars as pl

df = pl.DataFrame({"raw_code": ["  ab-102 ", "cd-009", None]})

# 反模式（逐行回调 Python，单线程且需要自行处理 None）：
# df.select(
#     pl.col("raw_code").map_elements(
#         lambda s: s.strip().upper().split("-")[0], return_dtype=pl.String
#     )
# )

# 原生表达式：Rust 多线程向量化执行，自动传播并安全填充 null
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
print(clean["prefix"].to_list())  # ['AB', 'CD', 'UNKNOWN']
```

## 立即执行和延后执行 { #eagerdataframevs-lazylazyframe }

Polars 提供两套对应的对象与入口：

- **Eager 模式（`pl.read_parquet` → `DataFrame`）**：每调用一次方法就立刻读取或分配中间结果。如果文件有 80 列，先 `read_parquet` 再 `.select(...)` 只取 3 列，另外 77 列的磁盘读取与解压开销早已发生；
- **Lazy 模式（`pl.scan_parquet` / `df.lazy()` → `LazyFrame`）**：`.filter()`、`.with_columns()`、`.join()`、`.group_by()` 都不触碰数据，只构建逻辑查询计划；直到调用 `.collect()` 物化结果或 `.sink_parquet()` 流式写盘时，查询优化器才统一改写并执行计划。

> 编写数据处理脚本时，建议默认从 Lazy 入口起手：读文件优先用 `pl.scan_parquet`、`pl.scan_csv`、`pl.scan_ndjson`；手里已有内存 `DataFrame` 时，多步复杂转换前先 `.lazy()`，只在流程末端执行一次 `.collect()` 或 `.sink_*()`。过早调用 `.collect()` 再重新 `.lazy()` 会切断优化范围。

## 阅读查询计划 { #explain }

运行大型查询前，调用 `lf.explain()` 可以查看优化后的逻辑执行计划，调用 `lf.explain(optimized=False)` 可对照优化前的原始计划（Notebook 中还可用 `lf.show_graph()` 渲染 DAG）。

Polars 优化器的四类常见重写规则：

1. **投影下推（Projection Pushdown / 列裁剪）**：把最终真正需要的列集合推到最底层的 `SCAN` 算子。面对 80 列的 Parquet 宽表，如果查询只依赖 4 列，扫描器直接跳过其余 76 列的磁盘读取与解压（计划中显示 `PROJECT 4/80 COLUMNS`）。
2. **谓词下推（Predicate Pushdown）**：只要过滤条件不依赖后续派生列，即使 `.filter(...)` 写在 `.with_columns(...)` 之后，优化器也会将其推至扫描层。读取 Parquet 时还能结合每个 **Row Group（行组）** 的 `min / max` 统计信息（Zone Maps），跳过整块不可能命中的行组甚至整个文件。
3. **公共子表达式消除（Common Subexpression Elimination, CSE）**：同一计划内多次复用相同子表达式时，自动合并为单次计算。
4. **切片下推（Slice Pushdown）**：将 `.head(n)` 等截取操作尽量前移，满足所需行数即提前结束扫描。

```python
from datetime import date
import polars as pl

lf = (
    pl.scan_parquet("data/orders/*.parquet")
    .with_columns(net_amount=pl.col("amount") - pl.col("discount"))
    # 虽然写在 with_columns 之后，针对原始列的过滤条件仍会下推至扫描层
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

# 重点核查最底层 Parquet SCAN 节点：
#   PROJECT 4/80 COLUMNS  -> 确认仅读取必要列
#   SELECTION: [...]      -> 确认过滤条件下推生效
print(lf.explain())
# report = lf.collect()
```

有两类写法容易打断下推优化：

- 在过滤或列选择之前插入不透明的 Python UDF（`map_elements` / `map_batches`），优化器无法证明回调依赖哪些列或是否改写过滤列，只能放弃下推；
- 中途过早调用 `.collect()` 物化中间表，把完整逻辑计划截成两段，后半段的筛选与列裁剪无法传递到前半段的文件扫描。

## 分区数据和大结果 { #hive-out-of-core }

### Hive 分区目录与分区裁剪

大规模 Parquet 数据常按时间或业务维度分目录组织为 **Hive 风格分区（Hive Partitioning）**：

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

调用 `pl.scan_parquet("data/events/**/*.parquet", hive_partitioning=True)` 时，Polars 会把路径里的 `year` 和 `month` 自动识别为分区列。配合 `.filter((pl.col("year") == 2026) & (pl.col("month") == 11))` 即可触发**分区裁剪（Partition Pruning）**——不匹配的目录连文件尾部的元数据都不会打开。

### 流式引擎（Streaming Engine）与大结果写盘

即使经过分区裁剪、列裁剪和谓词下推，某些任务要处理的数据仍可能大于单机物理内存（Out-of-Core）。Polars 1.x 提供**流式执行引擎**，将数据切分为小批次（Chunks）在算子流水线中逐批流过，从而显著压低峰值内存：

- **输入很大、但最终聚合结果较小**：调用 `.collect(engine="streaming")`（Polars 1.x 使用 `engine="streaming"` 取代旧版已弃用的 `streaming=True`）；
- **输入和输出都很大（ETL 清洗转换）**：直接调用 `.sink_parquet("out.parquet", compression="zstd")`（或 `.sink_ipc` / `.sink_csv`），边读、边算、边写盘，不把整张结果表装入内存。

```python
import polars as pl

# 场景 1：扫描大量分区日志，聚合成小汇总表 -> 流式 collect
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
print(summary_lf.explain(engine="streaming"))
# summary_df = summary_lf.collect(engine="streaming")

# 场景 2：过滤海量原始日志并直接输出压缩 Parquet -> 流式写盘
etl_lf = (
    pl.scan_parquet("data/raw_logs/**/*.parquet")
    .filter(pl.col("status_code") >= 400)
    .select("ts", "service", "status_code", "latency_ms", "trace_id")
)
# etl_lf.sink_parquet("data/error_logs_2026_11.parquet", compression="zstd")
```

高频算子（过滤、投影、流式分组聚合、连接、外部归并排序等）均已支持流式执行，但少数需要全局随机访问或包含 Python UDF 的算子仍可能回退到内存引擎。处理超大数据集前，建议先通过 `lf.explain(engine="streaming")` 确认计划是否按预期进入流式路径。

## 习题 { #_2 }

??? question "习题 1：改写 Eager + `map_elements` + `join` 为纯惰性表达式流水线"

    下面函数存在全量读盘、使用 `map_elements` 逐行回调以及冗余 `group_by` + `join` 三处问题。请改写为基于 `LazyFrame`、原生表达式、`.over()` 窗口函数和流式执行引擎的实现：

    ```python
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

    ??? note "参考解答"

        改写要点：

        1. 用 `pl.scan_parquet(path)` 进入惰性计划，自动只读取 `order_id`、`email`、`amount` 三列并下推 `amount > 0`；
        2. 用原生 `.str.split("@").list.last().str.to_lowercase()` 替换 `map_elements`，避免 Python 回调；
        3. 用 `pl.col("amount").sum().over("domain")` 直接算同组总额占比，省去一次分组与连接；
        4. 使用 `.collect(engine="streaming")`（若结果极大，也可直接返回 `LazyFrame` 由调用方调用 `.sink_parquet()`）。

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

??? question "习题 2：通过 `explain()` 诊断下推优化失效"

    扫描 120 列、总计 40 GB 的 Parquet 日志时，`lf.explain()` 输出如下片段：

    ```text
    FILTER [(col("country")) == (String(CN))]
    FROM
      PYTHON UDF / MAP_BATCHES
        Parquet SCAN [data/events/*.parquet]
        PROJECT */120 COLUMNS
    ```

    请回答：

    1. 这段计划暴露了哪两个性能退化？
    2. 造成退化的原因是什么？应如何调整代码并验证修复效果？

    ??? note "参考解答"

        1. **两个性能退化**：
           - `PROJECT */120 COLUMNS`：投影下推失效，全部 120 列都被从磁盘读取并解压；
           - `FILTER` 停留在 `PYTHON UDF / MAP_BATCHES` 之上：谓词下推被截断，所有非 `CN` 地区的数据也被全量送进 Python UDF 计算后再被丢弃。
        2. **原因与修复**：
           - 原因是在过滤和列裁剪之前调用了不透明的 Python UDF（`map_batches` / `map_elements`），优化器无法证明该 UDF 只依赖哪些列或不会修改 `country` 列，出于正确性保底只能停止下推。
           - 修复方式：优先把 UDF 改写为原生 Polars 表达式；若确需保留局部 UDF，先调用 `.filter(pl.col("country") == "CN")` 过滤原始列，再用 `.select(...)` 裁剪出必要列，最后在最小子集上执行 UDF。调整后重新打印 `lf.explain()`，确认底层节点变为 `PROJECT k/120 COLUMNS` 且 `SELECTION` 已下推到 `Parquet SCAN`。

??? question "习题 3：用标准库模拟列式存储的投影下推与 Row Group 跳块"

    用纯标准库 Python 实现迷你列式扫描器 `optimized_pushdown_scan(row_groups, needed_cols, min_ts)`：

    1. 每个 `RowGroup` 包含各列的 `(min, max)` 统计信息（Zone Maps）和按列存储的数据字典；
    2. 若某 `RowGroup` 的 `ts` 最大值小于 `min_ts`，直接跳过整块；
    3. 扫描命中的 `RowGroup` 时，仅读取 `needed_cols` 中的列并累计实际读取的单元格数 `cells_read`；
    4. 对比无优化全表扫描的结果和读取量，验证汇总值一致且扫描量显著下降。

    ??? note "参考解答"

        ```python
        from dataclasses import dataclass
        from typing import Any


        @dataclass(frozen=True)
        class RowGroup:
            rg_id: int
            stats: dict[str, tuple[Any, Any]]  # col -> (min_val, max_val)
            columns: dict[str, list[Any]]      # 按列独立存储


        def build_sample_parquet() -> list[RowGroup]:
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
                stats = {
                    "ts": (min(ts_col), max(ts_col)),
                    "amount": (min(amt_col), max(amt_col)),
                }
                groups.append(RowGroup(rg_id=rg_id, stats=stats, columns=cols))
            return groups


        def naive_full_scan(row_groups: list[RowGroup], min_ts: int) -> tuple[float, int]:
            cells_read = 0
            total = 0.0
            for rg in row_groups:
                loaded = {}
                for col_name, col_vals in rg.columns.items():
                    cells_read += len(col_vals)
                    loaded[col_name] = col_vals
                for ts_val, amt_val in zip(loaded["ts"], loaded["amount"], strict=True):
                    if ts_val >= min_ts:
                        total += amt_val
            return total, cells_read


        def optimized_pushdown_scan(
            row_groups: list[RowGroup],
            needed_cols: tuple[str, ...],
            min_ts: int,
        ) -> tuple[float, int, list[int]]:
            cells_read = 0
            total = 0.0
            scanned_rg_ids: list[int] = []

            for rg in row_groups:
                _, ts_max = rg.stats["ts"]
                # 谓词下推：整块最大时间戳低于阈值时直接跳过
                if ts_max < min_ts:
                    continue

                scanned_rg_ids.append(rg.rg_id)
                # 投影下推：仅解码所需列，忽略未使用的宽表列
                projected = {}
                for col_name in needed_cols:
                    vals = rg.columns[col_name]
                    cells_read += len(vals)
                    projected[col_name] = vals

                for ts_val, amt_val in zip(
                    projected["ts"], projected["amount"], strict=True
                ):
                    if ts_val >= min_ts:
                        total += amt_val

            return total, cells_read, scanned_rg_ids


        table = build_sample_parquet()
        naive_sum, naive_cells = naive_full_scan(table, min_ts=25)
        opt_sum, opt_cells, scanned_rgs = optimized_pushdown_scan(
            table, needed_cols=("ts", "amount"), min_ts=25
        )
        reduction = (naive_cells - opt_cells) / naive_cells * 100

        print(f"全量扫描 -> total={naive_sum}, cells_read={naive_cells}")
        print(
            f"下推扫描 -> total={opt_sum}, cells_read={opt_cells}, "
            f"scanned_rgs={scanned_rgs}, 减少读取={reduction:.1f}%"
        )
        ```

        输出：

        ```text
        全量扫描 -> total=2100.0, cells_read=45
        下推扫描 -> total=2100.0, cells_read=6, scanned_rgs=[2], 减少读取=86.7%
        ```

## 参考资料

- [Polars 官方文档](https://docs.pola.rs/)
- [Polars 官方文档：Expressions and Contexts](https://docs.pola.rs/user-guide/concepts/expressions-and-contexts/)
- [Polars 官方文档：Lazy API Optimizations](https://docs.pola.rs/user-guide/lazy/optimizations/)
- [Polars 官方文档：Streaming Engine](https://docs.pola.rs/user-guide/concepts/streaming/)
- [Apache Arrow 官方规范：Columnar Format](https://arrow.apache.org/docs/format/Columnar.html)
