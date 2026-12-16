# DuckDB 与分析型 SQL

本文整理 DuckDB 嵌入式分析引擎的架构定位、零 ETL 文件直查、与 Polars / PyArrow / pandas 的数据交换、窗口函数与现代分析 SQL（`QUALIFY`、`GROUP BY ALL`、`ASOF JOIN`），以及多表关联的行数与金额审计方法。Python 语法以 3.12–3.14 为基准，DuckDB 示例基于 `duckdb>=1.2`（可选 `polars` 与 `pyarrow`，可通过 `uv add duckdb polars pyarrow` 安装）；核心对齐算法与审计逻辑均附纯标准库可运行代码。

## 窗口聚合与行帧边界

`GROUP BY` 将每个分组折叠为一条汇总记录，而窗口函数会在保留原始明细行的同时，为每一行附加组内排名、累计值或滑动统计。安装 `duckdb` 后无需外部数据库或数据文件即可运行下面的查询：

```python
import duckdb

sql = """
WITH counts(site, day_no, n) AS (
    VALUES ('A', 1, 10), ('A', 2, 14), ('B', 1, 8), ('A', 4, 20)
)
SELECT site, day_no, n,
       sum(n) OVER (
           PARTITION BY site
           ORDER BY day_no
           ROWS BETWEEN 1 PRECEDING AND CURRENT ROW
       ) AS recent
FROM counts
ORDER BY site, day_no
"""
with duckdb.connect(":memory:") as db:
    for row in db.execute(sql).fetchall():
        print(row)
```

输出：

```text
('A', 1, 10, 10)
('A', 2, 14, 24)
('A', 4, 20, 34)
('B', 1, 8, 8)
```

`PARTITION BY site` 让站点 `B` 重新开始累计。站点 `A` 第 4 天的 `recent` 为 `34`，由第 2 天（`14`）与第 4 天（`20`）相加得到：`ROWS` 按物理行数向前取 1 行，两行之间实际相隔了 2 天。如果业务口径是“连续两个自然日”，应当使用基于时间区间的 `RANGE` 窗口帧，或先补齐完整日历后再计算。

## 在进程内运行分析查询 { #duckdb-sqlite }

DuckDB 与标准库内置的 `sqlite3`（见[SQLite 与本地缓存](../../02-general-programming/12-sqlite-and-local-caching.md)）同属“零运维、单文件、进程内嵌入”的嵌入式数据库，但两者的存储布局与执行引擎分别面向 OLTP 与 OLAP 两类截然不同的工作负载。

### SQLite 与 DuckDB 的架构差异

| 对比维度 | SQLite（嵌入式 OLTP） | DuckDB（嵌入式 OLAP） |
| :--- | :--- | :--- |
| **设计目标** | 高频单行增删改查、点查事务、应用本地状态库 | 千万行级扫描、复杂聚合、多表分析、窗口与时序计算 |
| **存储布局** | 行存（Row-oriented），配合 B-Tree 索引 | 列存（Column-oriented），按 Row Group 与列块压缩存储 |
| **执行引擎** | 逐行火山模型（一次处理 1 行），以单核执行为主 | 向量化执行引擎（按批处理约 2048 行）+ 多核并行 + SIMD |
| **外部文件直查** | 需先建表并逐行 `INSERT` 导入 | 直接通过 `SELECT` 扫描 CSV / Parquet / JSON / Iceberg |
| **持久化与并发** | 单文件；WAL 模式下支持多读单写并发 | 单文件 `.duckdb`；同一时间仅允许一个进程读写打开，或多进程只读打开 |
| **典型场景** | Web 应用状态库、桌面缓存、轻量事务队列 | 本地数仓、特征工程、日志审计、批量报表与原型验证 |

高频小事务写入（如每秒数百次单行 `INSERT` / `UPDATE`）应继续交给 SQLite 或服务端关系型数据库；批量导入、宽表扫描、多表聚合和即席分析则是 DuckDB 的强项。

### 连接管理与资源边界

在容器或笔记本中执行大规模分析查询时，显式管理连接生命周期与资源上限可以避免占满宿主机内存：

- 临时分析用 `with duckdb.connect(":memory:") as con:`；需要持久化时指定 `.duckdb` 文件路径，只读消费进程传入 `read_only=True`；
- 通过 `SET memory_limit = '4GB'` 与 `SET threads = 4` 约束单次查询的内存与并行度；
- 数据规模超过可用内存时，配置 `SET temp_directory = '/path/to/spill'` 允许排序与哈希聚合自动落盘溢写（Out-of-Core Execution），不必将全部数据装入内存。

### 与 Polars 的定位划分与混编

DuckDB 与 [Polars 表达式与惰性查询](02-polars-lazy-queries.md) 共享相似的向量化列存与 Apache Arrow 生态，两者常按团队习惯和任务形态配合使用：

- **优先用 Polars**：需要将变换拆解为可复用的 Python 表达式函数、配合静态类型检查与单元测试，或以链式 DataFrame API 主导特征工程；
- **优先用 DuckDB**：涉及复杂多表 `JOIN`、`ASOF JOIN`、多层窗口分析，团队更熟悉 SQL，或需要单文件持久化本地分析库（`.duckdb`）；
- **零拷贝混编**：两者均支持 Apache Arrow 内存布局，可以用 DuckDB 一条 SQL 完成多表关联和时间对齐，再调用 `.pl()` 零拷贝交给 Polars 继续编写表达式流水线。

## 直接查询文件 { #etl }

读取原始文件时，SQL 引擎可以在扫描阶段完成过滤与列裁剪，只把聚合后的小结果集传回 Python，显著降低内存占用。

### 零 ETL 扫描 CSV、Parquet 与 JSON

- **`read_csv`**：自动探测分隔符、引号、日期格式与列类型，可用 `filename = true` 保留来源文件路径以便溯源。对含前导零的编号列（如邮编、订单号）或自定义缺失标记，建议显式传入 `types` 与 `nullstr`，避免隐式类型推断漂移；
- **`read_parquet`**：支持通配符匹配多文件、开启 `hive_partitioning = true` 自动解析 `year=2026/month=11` 分区列并做分区裁剪；扫描时自动执行列裁剪（只读查询用到的列）与基于 Row Group 统计信息的块跳过。多文件列集合存在演进差异时，可加 `union_by_name = true` 按列名合并；
- **`read_json_auto`**：将嵌套 JSON / NDJSON 直接映射为强类型 `STRUCT` / `LIST` 列，可用点号访问嵌套字段或用 `UNNEST` 展开数组；
- **`COPY (...) TO ...`**：一步完成清洗、类型转换、列压缩与导出落盘（支持 `ZSTD` 压缩及 `PARTITION_BY` 分区写出）。

```python
import duckdb

with duckdb.connect(":memory:") as con:
    # 在受限容器或本地开发中显式约束内存上限与线程数
    con.execute("SET memory_limit = '4GB'")
    con.execute("SET threads = 4")

    # 1. 直查本地多个 CSV（自动类型探测 + 保留来源文件名 + 统一缺失标记）
    csv_summary = con.execute(
        """
        SELECT
            filename,
            region,
            COUNT(*) AS row_cnt,
            SUM(amount) AS total_amount
        FROM read_csv(
            'data/raw/sales_*.csv',
            auto_detect = true,
            filename = true,
            nullstr = ['', 'N/A', 'NULL']
        )
        WHERE status = 'paid'
        GROUP BY ALL
        """
    ).fetchall()

    # 2. 直查 Hive 分区 Parquet（仅扫描命中的分区与所需列）
    parquet_summary = con.execute(
        """
        SELECT
            year,
            month,
            category,
            SUM(net_amount) AS gmv
        FROM read_parquet(
            'data/lake/year=*/month=*/*.parquet',
            hive_partitioning = true
        )
        WHERE year = 2026 AND month = 11
        GROUP BY ALL
        """
    ).fetchall()

    # 3. 清洗 NDJSON 日志并一步导出为 ZSTD 压缩 Parquet
    con.execute(
        """
        COPY (
            SELECT
                ts::TIMESTAMPTZ AS event_ts,
                service,
                status_code::INTEGER AS status_code,
                latency_ms::DOUBLE AS latency_ms
            FROM read_json_auto('logs/api_*.jsonl')
            WHERE status_code >= 500
        )
        TO 'out/server_errors.parquet'
        (FORMAT PARQUET, COMPRESSION ZSTD)
        """
    )
```

在正式跑全量目录前，可以在任意 `SELECT` 前加上 `EXPLAIN`（查看逻辑与物理执行计划）或 `EXPLAIN ANALYZE`（实跑并输出每个算子的真实行数与耗时），确认过滤条件和分区裁剪已经下推到扫描算子。

## 与表格工具交换数据 { #python }

在 Python 与 DuckDB 之间交换数据时，需要分清两件事：当前对象仍处于惰性查询关系（Relation）阶段，还是已经物化成内存表格；以及转换是否发生数据复制。

### 替换扫描、显式注册与结果物化

DuckDB 支持 **Replacement Scans（作用域对象替换扫描）**：在交互式环境中，若当前作用域存在名为 `orders_df` 的 `pandas.DataFrame`、`polars.DataFrame` / `LazyFrame` 或 `pyarrow.Table`，SQL 中可以直接 `FROM orders_df`，底层借助 **Apache Arrow C Data Interface** 读取列缓冲区。

> 生产服务代码中不建议使用全局默认连接 `duckdb.sql(...)` 搭配隐式局部变量捕获。始终显式创建 `with duckdb.connect(...) as con:` 并通过 `con.register("orders_view", obj)` 绑定输入对象，可以避免跨请求污染默认连接状态，并让输入表的作用域与生命周期清晰可见。

查询结果可按需物化为不同格式：

| 物化方法 | 返回类型 | 数据拷贝与适用场景 |
| :--- | :--- | :--- |
| `.pl()` | `polars.DataFrame` | 基于 Arrow 零拷贝，适合交回 Polars 继续处理 |
| `.arrow()` | `pyarrow.Table` | 零拷贝，适合下游 Arrow 生态或写 Parquet |
| `.fetch_record_batch(rows_per_batch)` | `pyarrow.RecordBatchReader` | 流式分批输出，适合结果集较大、不能一次装入内存的场景 |
| `.df()` | `pandas.DataFrame` | 转换为 pandas 表格；含大量 Python `object` 字符串列时会产生复制与较高内存峰值 |
| `.fetchall()` / `.fetchone()` | `list[tuple]` / `tuple` | 逐行装箱为 Python 对象，仅适合聚合后的小结果集 |

### 参数化查询与 Relation API

在 Web 后端或批处理脚本中构造动态过滤条件时，不要用 f-string 直接拼接外部输入的过滤值：值参数一律使用位置参数 `?` 或命名参数（如 `$region`）绑定；而 SQL 不允许参数化的动态列名或表名，必须经过严格白名单校验。

```python
import duckdb
import polars as pl

orders_lf = pl.DataFrame(
    {
        "order_id": [1, 2, 3, 4],
        "region": ["East", "East", "West", "West"],
        "amount": [120.0, 280.0, 90.0, 410.0],
    }
).lazy()

ALLOWED_METRICS = frozenset({"amount"})


def query_region_stats(
    region: str, min_amount: float, metric_col: str = "amount"
) -> pl.DataFrame:
    if metric_col not in ALLOWED_METRICS:
        raise ValueError(f"非法指标列: {metric_col!r}")

    with duckdb.connect(":memory:") as con:
        # 显式注册输入视图，避免依赖调用栈隐式变量扫描
        con.register("orders_view", orders_lf)

        sql = f"""
            SELECT
                region,
                COUNT(*) AS order_cnt,
                SUM({metric_col}) AS total_val
            FROM orders_view
            WHERE region = $region AND {metric_col} >= $min_amt
            GROUP BY ALL
        """
        return con.execute(sql, {"region": region, "min_amt": min_amount}).pl()


# Relation API：惰性链式构建查询关系，直到调用 .pl() / .df() 才物化执行
with duckdb.connect(":memory:") as con:
    con.register("orders_view", orders_lf)
    rel = (
        con.table("orders_view")
        .filter("amount >= 100")
        .aggregate("region, COUNT(*) AS cnt, AVG(amount) AS avg_amt", "region")
        .order("avg_amt DESC")
    )
    print(rel.explain())
    summary_pl = rel.pl()
    print(summary_pl)
```

在调用 `.pl()` 之前，`rel` 只是一棵未执行的查询计划树，不会消耗结果内存；一旦调用 `.pl()`、`.df()` 或执行 `CREATE TABLE AS`，数据才会被真正物化。

## 分组、排名与窗口 { #sql }

编写分析 SQL 时，窗口子句内的 `ORDER BY` 只规定分区内的计算顺序，最终展示顺序仍由查询最外层的 `ORDER BY` 决定。遇到并列值且要求结果稳定可复现时，应在排序子句末尾追加一个唯一键（如 `order_id`）作为决胜字段。

### `GROUP BY`、窗口函数与三类排名

- **`GROUP BY`**：按分组键把多行折叠为 1 行，明细行不再保留；
- **窗口函数 `OVER (...)`**：保留每一条原始明细，同时基于所属分区（`PARTITION BY`）与排序帧（`ORDER BY ... ROWS/RANGE BETWEEN ...`）为当前行附加计算列。

以同分序列 `[100, 100, 80]` 降序排列为例，三种排名函数的行为对比如下：

| 排名函数 | `[100, 100, 80]` 的输出 | 典型用途 |
| :--- | :--- | :--- |
| `ROW_NUMBER()` | `1, 2, 3` | 严格唯一编号，常用于按最新时间去重保留 1 条 |
| `RANK()` | `1, 1, 3` | 并列同号且后续跳号（竞赛排名） |
| `DENSE_RANK()` | `1, 1, 2` | 并列同号且不跳号，常用于取“前 3 个最高价位” |

### 窗口帧语义：`ROWS` 与 `RANGE` 的区别

当窗口定义了 `ORDER BY` 但未显式写明帧边界时，SQL 默认使用 `RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`（把与当前行排序值相同的并列行一并纳入累计）。显式指定滑动窗口时，必须区分 `ROWS` 与 `RANGE`：

- `ROWS BETWEEN 6 PRECEDING AND CURRENT ROW` 按**物理行数**向前取 6 行。如果某站点缺测了 3 天，这 7 行实际横跨了 10 个自然日；
- `RANGE BETWEEN INTERVAL 6 DAYS PRECEDING AND CURRENT ROW` 按**真实时间戳区间**向前看 6 天。即使采样不均匀或中间断测，时间口径依然严格对应最近 7 天。

### DuckDB 现代分析 SQL 语法

传统 SQL 在过滤窗口结果、调整宽表列和罗列大量分组列时往往需要多层子查询。DuckDB 提供了几项高频分析语法：

1. **`QUALIFY`**：直接按窗口函数结果过滤行（定位类似 `HAVING` 之于 `GROUP BY`），省去外层套娃子查询；
2. **`SELECT * EXCLUDE (col1, col2)`**：保留其余所有列，仅剔除少量中间列；
3. **`SELECT * REPLACE (expr AS col)`**：保持原有列顺序，就地替换指定列的表达式；
4. **`GROUP BY ALL` / `ORDER BY ALL`**：自动按 `SELECT` 中的全部非聚合列分组或排序，新增维度列时不容易改漏；
5. **`COUNT(*) FILTER (WHERE cond)`**：条件聚合，比 `SUM(CASE WHEN cond THEN 1 ELSE 0 END)` 更直接。

```sql
-- 1. 累计销量 + 真实 7 日滑动均值 + QUALIFY 单层筛选每站点 Top-2
SELECT
    station,
    sale_date,
    revenue,
    SUM(revenue) OVER (
        PARTITION BY station
        ORDER BY sale_date
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS cum_revenue,
    AVG(revenue) OVER (
        PARTITION BY station
        ORDER BY sale_date
        RANGE BETWEEN INTERVAL 6 DAYS PRECEDING AND CURRENT ROW
    ) AS rolling_7d_avg,
    DENSE_RANK() OVER (
        PARTITION BY station
        ORDER BY revenue DESC
    ) AS rev_rank
FROM daily_sales
QUALIFY rev_rank <= 2
ORDER BY station, rev_rank, sale_date;

-- 2. 宽表清理：剔除内部调试列，就地四舍五入 price
SELECT
    * EXCLUDE (_ingest_batch, _raw_payload)
    REPLACE (ROUND(price, 2) AS price)
FROM orders_staging;

-- 3. GROUP BY ALL 自动推导维度列
SELECT
    region,
    channel,
    DATE_TRUNC('month', order_ts) AS order_month,
    COUNT(*) AS orders,
    SUM(amount) AS total_amount
FROM orders
GROUP BY ALL;
```

### 用 `ASOF JOIN` 对齐异步时间序列

在金融成交、传感器监测、定价审计和日志归因中，经常需要关联两张时间戳无法精确相等的异步事件表：

- 左表 `trades`：毫秒级成交记录（如 `10:00:05.320`）；
- 右表 `quotes`：仅在价格变动时写入的报价流（如 `10:00:02.000`、`10:00:06.100`）。

普通等值 `JOIN` 几乎无法命中；范围不等式 `trades.ts >= quotes.ts` 配合窗口函数会产生规模达 `O(N * M)` 的中间笛卡尔积；如果错误地按“绝对时间差最小（不区分前后）”匹配，又会把 `10:00:06.100` 的未来报价关联给 `10:00:05.320` 的成交，引入**未来信息泄露（Look-ahead Bias）**。

DuckDB 原生提供 `ASOF JOIN` 与保留未匹配左表行的 `ASOF LEFT JOIN`：内部按分区键分组并按时间戳排序归并，以 `O((N + M) log M)` 的复杂度为每条左表记录匹配满足 `t.trade_ts >= q.quote_ts` 的最近历史记录：

```sql
-- 将每笔成交对齐到成交时刻及之前（<=）的最近一条报价
SELECT
    t.trade_id,
    t.symbol,
    t.trade_ts,
    t.qty,
    q.quote_ts,
    q.mid_price,
    t.qty * q.mid_price AS notional_value
FROM trades AS t
ASOF LEFT JOIN quotes AS q
    ON t.symbol = q.symbol
   AND t.trade_ts >= q.quote_ts
ORDER BY t.trade_ts;
```

当某笔成交早于该标的的第一条历史报价时，`ASOF LEFT JOIN` 会将其右表字段置为 `NULL`，而不会越界匹配未来报价。

### 多表 `JOIN` 的行数与金额审计

即使 SQL 语法完全正确，右表维表键重复导致的**静默行数膨胀**与外键格式不一致导致的大面积 `NULL` 仍是分析脚本中最隐蔽的错误来源。每次引入新的 `LEFT JOIN` 时，可以按两步做量化核对：

```sql
-- 步骤 1：关联前检查右表维表键是否严格唯一
SELECT
    COUNT(*) AS total_rows,
    COUNT(DISTINCT sku_id) AS distinct_keys,
    COUNT(*) - COUNT(DISTINCT sku_id) AS duplicate_key_excess
FROM dim_products;

-- 步骤 2：关联后核对行数守恒、核心金额守恒与右表缺失率
WITH joined AS (
    SELECT
        f.order_id,
        f.amount,
        d.category
    FROM fact_orders AS f
    LEFT JOIN dim_products AS d
        ON f.sku_id = d.sku_id
)
SELECT
    (SELECT COUNT(*) FROM fact_orders) AS before_rows,
    COUNT(*) AS after_rows,
    COUNT(*) - (SELECT COUNT(*) FROM fact_orders) AS row_inflation,
    (SELECT SUM(amount) FROM fact_orders) AS before_amount,
    SUM(amount) AS after_amount,
    ROUND(100.0 * COUNT(*) FILTER (WHERE category IS NULL) / COUNT(*), 2) AS unmatched_pct
FROM joined;
```

核对结果时重点确认三项指标：

1. `row_inflation == 0`：连接前后事实表行数守恒，未因右表重复键产生行膨胀；
2. `after_amount == before_amount`：核心汇总指标未发生虚增；
3. `unmatched_pct` 处于预期业务范围内：异常偏高时，排查外键是否存在大小写、前后空格或前导零截断问题。

## 习题 { #_1 }

??? question "习题 1：用 `RANGE BETWEEN`、`DENSE_RANK()` 与 `QUALIFY` 编写单层窗口查询"

    现有传感器观测表 `readings(station_id VARCHAR, obs_ts TIMESTAMP, pm25 DOUBLE)`，请用一条不含嵌套子查询的 DuckDB SQL 完成以下要求：

    1. 过滤掉 `pm25 IS NULL` 或 `pm25 < 0` 的无效记录；
    2. 保留每条有效明细，计算每个站点按 `obs_ts` 排序的过去 24 小时真实时间窗口平均 `pm25`（保留两位小数）；
    3. 为每个站点筛出 `pm25` 最高的前 3 名（并列同分不跳号，保留所有并列前 3）。

    若需求改为“每个站点严格最多返回 3 行，并列时保留最新观测”，应如何调整排名函数？

    ??? note "参考解答"

        使用 `RANGE BETWEEN INTERVAL 24 HOURS PRECEDING AND CURRENT ROW` 确保窗口按真实时间长度回看，再由 `QUALIFY` 直接过滤窗口排名，整条查询保持单层结构：

        ```sql
        SELECT
            station_id,
            obs_ts,
            pm25,
            ROUND(
                AVG(pm25) OVER (
                    PARTITION BY station_id
                    ORDER BY obs_ts
                    RANGE BETWEEN INTERVAL 24 HOURS PRECEDING AND CURRENT ROW
                ),
                2
            ) AS rolling_24h_pm25,
            DENSE_RANK() OVER (
                PARTITION BY station_id
                ORDER BY pm25 DESC
            ) AS severity_rank
        FROM readings
        WHERE pm25 IS NOT NULL AND pm25 >= 0
        QUALIFY severity_rank <= 3
        ORDER BY station_id, severity_rank, obs_ts;
        ```

        如果要求每站点严格最多返回 3 行且并列时取最新时间，将 `DENSE_RANK()` 替换为：

        ```sql
        ROW_NUMBER() OVER (
            PARTITION BY station_id
            ORDER BY pm25 DESC, obs_ts DESC
        ) AS severity_rank
        ```

??? question "习题 2：用标准库 `bisect_right` 实现防未来泄露的 `ASOF LEFT JOIN`"

    设有订单表 `orders(order_id, currency, order_ts, amount_local)` 与汇率表 `fx_rates(currency, rate_ts, to_usd)`：

    1. 写出将每笔订单对齐到 `rate_ts <= order_ts` 最近汇率的 DuckDB `ASOF LEFT JOIN` SQL；
    2. 用纯 Python 标准库（`bisect.bisect_right`）实现等价函数 `asof_left_join`，验证早于最早汇率返回 `None`、时间戳相等准确命中、中间时刻不泄露未来汇率以及跨币种隔离四种情况。

    ??? note "参考解答"

        DuckDB SQL 写法：

        ```sql
        SELECT
            o.order_id,
            o.currency,
            o.order_ts,
            o.amount_local,
            r.rate_ts,
            r.to_usd,
            o.amount_local * r.to_usd AS amount_usd
        FROM orders AS o
        ASOF LEFT JOIN fx_rates AS r
            ON o.currency = r.currency
           AND o.order_ts >= r.rate_ts
        ORDER BY o.order_id;
        ```

        纯标准库等价实现与验证：

        ```python
        from bisect import bisect_right
        from collections import defaultdict
        from typing import Any


        def asof_left_join(
            left: list[dict[str, Any]],
            right: list[dict[str, Any]],
            *,
            by: str,
            left_on: str,
            right_on: str,
            value_col: str,
        ) -> list[dict[str, Any]]:
            """按分区键 by 对齐，为左表每行匹配右表 right_on <= left_on 的最近历史记录。"""
            buckets: dict[Any, list[tuple[Any, Any]]] = defaultdict(list)
            for row in right:
                buckets[row[by]].append((row[right_on], row[value_col]))

            ts_index: dict[Any, list[Any]] = {}
            val_index: dict[Any, list[Any]] = {}
            for key, pairs in buckets.items():
                pairs.sort(key=lambda item: item[0])
                ts_index[key] = [p[0] for p in pairs]
                val_index[key] = [p[1] for p in pairs]

            out: list[dict[str, Any]] = []
            for lrow in left:
                key = lrow[by]
                l_ts = lrow[left_on]
                merged = dict(lrow)

                r_ts_list = ts_index.get(key)
                if not r_ts_list:
                    merged[right_on] = None
                    merged[value_col] = None
                else:
                    # bisect_right - 1 定位最大满足 r_ts <= l_ts 的下标
                    pos = bisect_right(r_ts_list, l_ts) - 1
                    if pos >= 0:
                        merged[right_on] = r_ts_list[pos]
                        merged[value_col] = val_index[key][pos]
                    else:
                        merged[right_on] = None
                        merged[value_col] = None
                out.append(merged)
            return out


        fx_rates = [
            {"currency": "EUR", "rate_ts": 100, "to_usd": 1.08},
            {"currency": "EUR", "rate_ts": 200, "to_usd": 1.10},
            {"currency": "JPY", "rate_ts": 150, "to_usd": 0.0065},
        ]
        orders = [
            {"order_id": 1, "currency": "EUR", "order_ts": 90, "amount": 100.0},
            {"order_id": 2, "currency": "EUR", "order_ts": 100, "amount": 100.0},
            {"order_id": 3, "currency": "EUR", "order_ts": 180, "amount": 100.0},
            {"order_id": 4, "currency": "EUR", "order_ts": 250, "amount": 100.0},
            {"order_id": 5, "currency": "JPY", "order_ts": 160, "amount": 1000.0},
        ]

        aligned = asof_left_join(
            orders,
            fx_rates,
            by="currency",
            left_on="order_ts",
            right_on="rate_ts",
            value_col="to_usd",
        )
        for row in aligned:
            print(row["order_id"], row["currency"], row["order_ts"], "->", row["rate_ts"], row["to_usd"])
        ```

        输出：

        ```text
        1 EUR 90 -> None None
        2 EUR 100 -> 100 1.08
        3 EUR 180 -> 100 1.08
        4 EUR 250 -> 200 1.1
        5 JPY 160 -> 150 0.0065
        ```

        第 1 条早于最早报价因此保持 `None`；第 2 条等号边界命中 `100`；第 3 条停留在历史报价 `100` 而未读取未来的 `200`；第 5 条仅在 `JPY` 分区内查找。

??? question "习题 3：用标准库 `sqlite3` 复现并拦截 `LEFT JOIN` 行数与金额膨胀"

    使用 Python 内置的 `sqlite3` 内存数据库完成以下实验：

    1. 创建事实表 `fact_orders`（3 笔订单，总额 `350.0`）和存在重复主键的维表 `dim_products_dirty`（`SKU-1` 出现 2 次）；
    2. 编写 `audit_left_join(conn, dim_table)` 与 `verify_clean_left_join(conn, dim_table)`，动态表名需经白名单校验；
    3. 观测脏维表如何导致行数与金额虚增并被门禁拦截，再对维表去重后重新审计。

    ??? note "参考解答"

        ```python
        import sqlite3

        ALLOWED_DIM_TABLES = frozenset({"dim_products_dirty", "dim_products_clean"})


        def audit_left_join(conn: sqlite3.Connection, dim_table: str) -> dict[str, float]:
            if dim_table not in ALLOWED_DIM_TABLES:
                raise ValueError(f"未授权维表名: {dim_table!r}")

            total_dim, distinct_dim = conn.execute(
                f"SELECT COUNT(*), COUNT(DISTINCT sku_id) FROM {dim_table}"
            ).fetchone()

            before_rows, before_amt = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(amount), 0.0) FROM fact_orders"
            ).fetchone()
            after_rows, after_amt, unmatched = conn.execute(
                f"""
                SELECT
                    COUNT(*),
                    COALESCE(SUM(f.amount), 0.0),
                    SUM(CASE WHEN d.category IS NULL THEN 1 ELSE 0 END)
                FROM fact_orders AS f
                LEFT JOIN {dim_table} AS d ON f.sku_id = d.sku_id
                """
            ).fetchone()

            return {
                "dup_excess": total_dim - distinct_dim,
                "row_inflation": after_rows - before_rows,
                "amount_diff": round(after_amt - before_amt, 6),
                "unmatched_rows": unmatched,
            }


        def verify_clean_left_join(conn: sqlite3.Connection, dim_table: str) -> dict[str, float]:
            report = audit_left_join(conn, dim_table)
            if report["dup_excess"] != 0 or report["row_inflation"] != 0 or report["amount_diff"] != 0.0:
                raise ValueError(f"LEFT JOIN 审计失败 ({dim_table}): {report}")
            return report


        with sqlite3.connect(":memory:") as conn:
            conn.executescript(
                """
                CREATE TABLE fact_orders (order_id INT, sku_id TEXT, amount REAL);
                INSERT INTO fact_orders VALUES
                    (1, 'SKU-1', 100.0),
                    (2, 'SKU-1', 200.0),
                    (3, 'SKU-9', 50.0);

                CREATE TABLE dim_products_dirty (sku_id TEXT, category TEXT);
                INSERT INTO dim_products_dirty VALUES
                    ('SKU-1', 'Books'),
                    ('SKU-1', 'Books_Updated');

                CREATE TABLE dim_products_clean AS
                SELECT sku_id, MAX(category) AS category
                FROM dim_products_dirty
                GROUP BY sku_id;
                """
            )

            try:
                verify_clean_left_join(conn, "dim_products_dirty")
            except ValueError as err:
                print(err)

            clean_report = verify_clean_left_join(conn, "dim_products_clean")
            print("去重后审计通过:", clean_report)
        ```

        输出：

        ```text
        LEFT JOIN 审计失败 (dim_products_dirty): {'dup_excess': 1, 'row_inflation': 2, 'amount_diff': 300.0, 'unmatched_rows': 1}
        去重后审计通过: {'dup_excess': 0, 'row_inflation': 0, 'amount_diff': 0.0, 'unmatched_rows': 1}
        ```

        脏维表仅多出 1 条重复 `SKU-1`，却使 2 条关联订单被复制，行数由 3 涨到 5，总额由 `350.0` 虚增至 `650.0`。按明确规则去重后，行数与金额恢复守恒，同时准确报告了 1 条未匹配订单（`SKU-9`）。

## 参考资料

- [DuckDB 官方文档：Python API 概览](https://duckdb.org/docs/stable/clients/python/overview)
- [DuckDB 官方文档：Window Functions 与 QUALIFY](https://duckdb.org/docs/stable/sql/functions/window_functions)
- [DuckDB 官方文档：ASOF Joins](https://duckdb.org/docs/stable/sql/query_syntax/from#asof-joins)
- [Apache Arrow：C Data Interface 规范](https://arrow.apache.org/docs/format/CDataInterface.html)
- [Python 官方文档：`sqlite3` 与 `bisect` 模块](https://docs.python.org/3/library/sqlite3.html)
