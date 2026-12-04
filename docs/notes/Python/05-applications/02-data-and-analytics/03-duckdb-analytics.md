# DuckDB 嵌入式 SQL 分析

在数据工程实践中，我们经常面临一个两难：把几十 GB 本地 Parquet/CSV 导入 PostgreSQL 或搭建 ClickHouse/Spark 集群，**运维与 ETL 搬运成本太重**；而纯用 Python 脚本写复杂的多表关联、时间对齐与多层窗口计算，**可读性又不如 SQL 直观**。

**DuckDB** 正是为此而生的“分析领域的 SQLite”——它是一个用 C++ 编写、零服务端部署、直接嵌入 Python 进程内部的**列式向量化 OLAP 分析引擎**。只需 `pip install duckdb`，你就可以用标准且极度现代化的 SQL 直接扫描本地与远程 Parquet/CSV/JSON，甚至直接对 Python 内存里的 `pandas`、`Polars` 和 `PyArrow` 表做零拷贝 SQL 查询。

```mermaid
flowchart LR
    subgraph Sources["多源零 ETL 直查"]
        S1["本地/S3 Parquet\nHive 分区目录"]
        S2["CSV / NDJSON\n自动类型推断"]
        S3["Python 内存对象\npandas / Polars / PyArrow"]
    end

    subgraph Engine["DuckDB 进程内嵌入式 OLAP 引擎"]
        E1["SQL 解析与优化器\n列裁剪 / 谓词下推 / Join 重排"]
        E2["列式向量化执行\n每批 2048 行 + SIMD + 多核并行"]
        E1 --> E2
    end

    subgraph Outputs["零拷贝返回与导出"]
        O1[".pl() / .arrow() / .df()\nArrow C Data Interface"]
        O2["COPY TO Parquet\nZSTD 压缩 / 分区写盘"]
    end

    S1 --> E1
    S2 --> E1
    S3 --> E1
    E2 --> O1
    E2 --> O2
```

---

## DuckDB 定位：“分析领域的 SQLite”

许多开发者熟悉标准库内置的 `sqlite3`，很容易把 DuckDB 与 SQLite 混为一谈。事实上，两者在部署形态上都追求“零运维、单文件、进程内嵌入”，但在**存储结构与执行引擎设计上完全面向两个互补的世界**：

| 对比维度 | SQLite（嵌入式 OLTP） | DuckDB（嵌入式 OLAP） |
| :--- | :--- | :--- |
| **设计目标** | 高频单行增删改查、点查事务、应用本地状态库 | 千万行级大表扫描、复杂聚合、多表分析、窗口与时序计算 |
| **存储布局** | **行存（Row-oriented）**，搭配 B-Tree 索引 | **列存（Column-oriented）**，按 Row Group + 列块压缩存储 |
| **执行引擎** | 逐行火山模型（一次处理 1 行），单核为主 | **向量化执行引擎（一次批量处理 2048 行）** + 原生多核并行 + SIMD |
| **外部文件直查** | 需先建表并逐行 `INSERT` 导入 | **零 ETL**，直接 `SELECT` 扫描 CSV / Parquet / JSON / Iceberg |
| **典型场景** | Web 应用配置库、桌面端本地缓存、事务型队列 | 本地数仓、特征工程、日志审计、替代重型数据仓库做原型与批处理 |

!!! tip "Polars vs DuckDB：不是二选一，而是黄金搭档"
    - **选 Polars**：偏好强类型 Python 链式 API、需要把数据变换拆成可复用的表达式函数并做静态类型检查/单元测试；
    - **选 DuckDB**：涉及复杂多表 `JOIN` / `ASOF JOIN` / 多层窗口分析、团队更熟悉 SQL，或需要以单文件持久化本地分析数据库（`.duckdb`）；
    - **混编使用**：两者都以 Apache Arrow 为内存通用语，你可以用 DuckDB 一句 SQL 做完多表关联与时间对齐，再调用 `.pl()` 零拷贝交给 Polars 继续做表达式特征工程！

---

## 零 ETL 直接查询多源数据与高效导出

传统数据库分析文件的套路是“建表 → 写脚本导入 → 跑 SQL → 清库”；在 DuckDB 里，**文件本身就是表**。

### 直查 CSV、多文件 Parquet 与 JSON

- **`read_csv`**：自动探测分隔符、引号、日期格式与列类型，并可用 `filename=true` 把原始文件名作为一列保留下来用于溯源；
- **`read_parquet`**：支持通配符匹配多文件、开启 `hive_partitioning=true` 自动识别 `year=2026/month=11` 分区列并做分区裁剪，且天然享受列裁剪与 Row Group 统计跳过；
- **`read_json_auto`**：直接将嵌套 JSON / NDJSON 映射为强类型结构体列（`STRUCT` / `LIST`）；
- **一键转存压缩 Parquet**：用 `COPY (SELECT ...) TO ...` 一步完成清洗、压缩与按列分区落盘。

```python
import duckdb

with duckdb.connect(":memory:") as con:
    # 建议在受限容器/笔记本中显式限制内存上限与并发线程，避免撑爆宿主机
    con.execute("SET memory_limit = '4GB'")
    con.execute("SET threads = 4")

    # 1. 零 ETL 直查本地多个 CSV（自动类型推断 + 保留来源文件名）
    csv_sql = """
        SELECT
            filename,
            region,
            COUNT(*) AS row_cnt,
            SUM(amount) AS total_amount
        FROM read_csv('data/raw/sales_*.csv', auto_detect = true, filename = true)
        WHERE status = 'paid'
        GROUP BY ALL
    """

    # 2. 直查 Hive 分区 Parquet（仅扫描命中的分区与用到的列）
    parquet_sql = """
        SELECT
            year,
            month,
            category,
            SUM(net_amount) AS gmv
        FROM read_parquet('data/lake/year=*/month=*/*.parquet', hive_partitioning = true)
        WHERE year = 2026 AND month = 11
        GROUP BY ALL
    """

    # 3. 直查 NDJSON 日志并一步清洗导出为 ZSTD 压缩 Parquet
    export_sql = """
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
    assert "COPY" in export_sql and "read_parquet" in parquet_sql and "read_csv" in csv_sql
```

---

## 与 Python 生态的零拷贝无缝互操作

DuckDB 最令人惊艳的能力之一是 **Replacement Scans（作用域对象替换扫描）**：只要当前 Python 函数作用域中存在名为 `orders_df` 的 `pandas` DataFrame、`Polars` DataFrame/LazyFrame 或 `PyArrow` Table，DuckDB 的 SQL 里可以直接 `FROM orders_df`，底层通过 **Arrow C Data Interface** 零拷贝直读！

查询结果同样可以按需以多种格式返回：
- **`.pl()`**：零拷贝返回 Polars `DataFrame`（极快，推荐）；
- **`.arrow()`**：零拷贝返回 `pyarrow.Table`；
- **`.df()`**：返回 `pandas.DataFrame`；
- **`.fetchall()` / `.fetchone()`**：返回少量 Python 元组（仅适用于汇总后的小结果集）。

### Relation API 与安全参数化查询防注入

在构建动态分析服务（如把 DuckDB 嵌入 FastAPI 后端）时，**绝对不要用 f-string 直接拼接用户输入的过滤值！** 始终使用位置参数 `?` 或命名参数（如 `$region`）绑定值；而对于不能参数化的动态表名或列名，必须通过**严格白名单校验**。

```python
import duckdb
import polars as pl

# 构造一个内存中的 Polars LazyFrame（也可以是 pandas DataFrame 或 PyArrow Table）
orders_lf = pl.DataFrame(
    {
        "order_id": [1, 2, 3, 4],
        "region": ["East", "East", "West", "West"],
        "amount": [120.0, 280.0, 90.0, 410.0],
    }
).lazy()

ALLOWED_METRICS = {"amount"}


def query_region_stats(
    region: str, min_amount: float, metric_col: str = "amount"
) -> pl.DataFrame:
    if metric_col not in ALLOWED_METRICS:
        raise ValueError(f"非法指标列: {metric_col!r}")

    with duckdb.connect(":memory:") as con:
        # 显式注册 Python 对象比依赖隐式局部变量作用域更清晰、更利于工程维护
        con.register("orders_view", orders_lf)

        # 1. 使用命名参数 ($region / $min_amt) 防止 SQL 注入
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


# 2. Pythonic 的 Relation API：惰性链式组合，同样在最终物化时统一优化执行
with duckdb.connect(":memory:") as con:
    con.register("orders_view", orders_lf)
    rel = (
        con.table("orders_view")
        .filter("amount >= 100")
        .aggregate("region, COUNT(*) AS cnt, AVG(amount) AS avg_amt", "region")
        .order("avg_amt DESC")
    )
    # rel.explain() 可查看优化后执行计划；rel.pl() 零拷贝返回 Polars DataFrame
    summary_pl = rel.pl()
```

!!! warning "工程规范：优先使用 `con.register(...)` 显式绑定对象"
    虽然 `duckdb.sql("SELECT * FROM my_df")` 可以自动捕获调用栈局部变量，十分适合交互式探索，但在生产服务代码中，推荐始终使用独立的 `with duckdb.connect(...) as con:` 连接（避免污染全局默认连接状态），并通过 `con.register("table_name", obj)` 显式声明输入表，代码意图与生命周期一目了然。

---

## 高级分析 SQL 实战精讲

### `GROUP BY` vs 窗口函数 `OVER (PARTITION BY ... ORDER BY ...)`

初学者写分析 SQL 最容易混淆的两类聚合：

- **`GROUP BY`**：把同一分组的多行**折叠成 1 行**（行数骤减，明细行消失）；
- **窗口函数 `OVER (...)`**：**完整保留原始的每一行**，同时为每一行计算它在所属分区（`PARTITION BY`）及排序帧（`ORDER BY ... ROWS/RANGE BETWEEN ...`）内的统计指标。

常见排名函数的精准区别（以同分值 `[100, 100, 80]` 降序为例）：
- **`ROW_NUMBER()`** → `1, 2, 3`（强制严格唯一序号，常用于去重留最新一条）；
- **`RANK()`** → `1, 1, 3`（并列同号，后续跳号）；
- **`DENSE_RANK()`** → `1, 1, 2`（并列同号，后续**不跳号**，常用于“取前 3 个最高价位”）。

### DuckDB 现代 SQL 生产力语法糖：`QUALIFY`、`EXCLUDE`、`REPLACE` 与 `GROUP BY ALL`

标准旧 SQL 经常被迫写出三层套娃子查询与冗长的列名罗列，DuckDB 引入了一组极度优雅的现代分析语法：

1. **`QUALIFY`**：直接按窗口函数的结果过滤行（语义类似 `HAVING` 之于 `GROUP BY`），彻底告别 `SELECT * FROM (SELECT ..., ROW_NUMBER() ... AS rn FROM ...) WHERE rn <= 3` 的套娃子查询！
2. **`SELECT * EXCLUDE (col1, col2)`**：保留绝大多数列，只剔除少量中间辅助列；
3. **`SELECT * REPLACE (expr AS col)`**：保留所有列的原有顺序，就地替换其中一列的清洗表达式；
4. **`GROUP BY ALL` / `ORDER BY ALL`**：自动按 `SELECT` 中所有非聚合列分组，省去把十几个维度列重复抄写两遍的烦恼与改漏风险。

```sql
-- 示例：计算各站点每日累计销量、7 日滑动均值，并用 QUALIFY 一步选出每站点销量 Top-2 日期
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
ORDER BY station, rev_rank;

-- 宽表清理利器：剔除内部调试列，并将 price 就地四舍五入为 2 位小数
SELECT
    * EXCLUDE (_ingest_batch, _raw_payload)
    REPLACE (ROUND(price, 2) AS price)
FROM orders_staging;

-- GROUP BY ALL：新增维度列时无需同步修改 GROUP BY 子句
SELECT
    region,
    channel,
    DATE_TRUNC('month', order_ts) AS order_month,
    COUNT(*) AS orders,
    SUM(amount) AS total_amount
FROM orders
GROUP BY ALL;
```

!!! note "窗口帧中 `ROWS BETWEEN` 与 `RANGE BETWEEN` 的生死之别"
    - `ROWS BETWEEN 6 PRECEDING AND CURRENT ROW` 是**按物理行数**往前数 6 行——如果中间缺测了 3 天，这 7 行实际横跨了 10 天！
    - `RANGE BETWEEN INTERVAL 6 DAYS PRECEDING AND CURRENT ROW` 是**按真实时间戳区间**往前看 6 天——即使采样不均匀或有缺测日，时间窗口径依然精确严格！

### 时序分析神器：`ASOF JOIN` 杜绝未来信息泄露

在量化金融、IoT 传感器、实时定价与日志归因中，经常需要把两张**采样频率不同、时间戳无法精确相等**的异步事件表对齐：
- 左表 `trades`：用户订单成交记录（精确到毫秒，例如 `10:00:05.320`）；
- 右表 `quotes`：汇率或行情报价变动流（仅在价格变化时写入一条，例如 `10:00:02.000`、`10:00:06.100`）。

如果你做普通等值 `JOIN`，命中率几乎为 0；如果你写范围不等式 `trades.ts >= quotes.ts` 再用窗口函数取最新一条，会产生巨大的中间笛卡尔积爆炸（复杂度高达 `O(N * M)`）；更危险的是，如果误用了“最近时间戳（不区分前后）”，会把 `10:00:06.100` 的**未来报价**关联到 `10:00:05.320` 的成交上，造成致命的**未来信息泄露（Look-ahead Bias）**！

DuckDB 原生提供 **`ASOF JOIN`**（以及保留未匹配左表行的 `ASOF LEFT JOIN`）：它按分组键分区、按时间戳排序合并，用 `O((N + M) log M)` 的高效算法，**精准匹配右表中满足 `trades.ts >= quotes.ts` 的最近一条历史记录**：

```sql
-- 将每笔成交精准对齐到成交时刻及之前（<=）的最近一条行情报价，杜绝泄露未来报价！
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

### 多表 `JOIN` 行数审计防御

哪怕 SQL 语法 100% 正确，生产环境中**右表重复键引起的行数悄悄膨胀**以及**外键不对齐导致的大面积 `NULL`** 依然是最隐蔽的分析事故。建立标准化的两步审计防线：

```sql
-- 审计步骤 1：关联前，先验检查右表维表键是否严格唯一
SELECT
    COUNT(*) AS total_rows,
    COUNT(DISTINCT sku_id) AS distinct_keys,
    COUNT(*) - COUNT(DISTINCT sku_id) AS duplicate_key_excess
FROM dim_products;
-- 只有 duplicate_key_excess = 0 时，LEFT JOIN 才保证不膨胀事实表行数！

-- 审计步骤 2：关联后，核对行数守恒、金额守恒与右表缺失率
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

!!! warning "关键指标核对三问"
    每次在复杂分析脚本里加入一个新的 `LEFT JOIN` 后，务必核对三个数字：
    1. **`row_inflation == 0`**：行数是否严格守恒？
    2. **`after_amount == before_amount`**：核心汇总金额是否一丝未变？
    3. **`unmatched_pct`**：右表缺失匹配率是否在预期业务阈值内（例如是否因为大小写/前后空格导致外键根本没拼上）？

---

## 练习与实战

### 练习 1：用现代 DuckDB SQL 消除三层套娃子查询

假设有一张传感器观测表 `readings(station_id VARCHAR, obs_ts TIMESTAMP, pm25 DOUBLE)`，产品需求是：
1. 剔除 `pm25 IS NULL` 或 `pm25 < 0` 的无效记录；
2. 保留每条有效明细行，计算每个站点按 `obs_ts` 排序的**过去 24 小时真实时间窗口内的平均 `pm25`**；
3. 为每个站点筛选出 `pm25` 最高的 **前 3 条观测记录**（同分不跳号，保留所有并列前 3 名）。

请用 DuckDB 的 **`RANGE BETWEEN` + `DENSE_RANK()` + `QUALIFY`** 写出一段扁平、无套娃子查询的清晰 SQL。

??? success "点击查看答案与解析"

    核心技巧是把时间窗用 `RANGE BETWEEN INTERVAL 24 HOURS PRECEDING AND CURRENT ROW` 表达（避免按物理行数统计受缺测影响），并用 `QUALIFY` 直接过滤 `DENSE_RANK()`，整条查询只需一层 `SELECT`：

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

    - 使用 `DENSE_RANK()` 满足“同分不跳号、保留所有并列前 3”；若业务要求每站点严格最多返回 3 行，则改用 `ROW_NUMBER() OVER (PARTITION BY station_id ORDER BY pm25 DESC, obs_ts DESC)`。

### 练习 2：理解并手写防未来泄露的 `ASOF LEFT JOIN`（纯 Python 可运行）

请先写出两张表 `orders(order_id, currency, order_ts, amount_local)` 与 `fx_rates(currency, rate_ts, to_usd)` 的 DuckDB `ASOF LEFT JOIN` SQL，再用纯标准库 Python（借助 `bisect.bisect_right`）实现等价的 `asof_left_join` 函数，并用断言验证：
1. 精准匹配 `rate_ts <= order_ts` 的最近历史汇率；
2. 当订单早于该币种的第一条汇率记录时返回 `None`（绝不错误匹配到未来汇率！）；
3. 当时间戳恰好相等时能正确命中。

??? success "点击查看答案与解析"

    **1. DuckDB SQL 写法**：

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

    **2. 纯 Python `bisect_right` 等价实现与防未来泄露验证**：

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
        """按分区键 by 对齐，为左表每行寻找右表 right_on <= left_on 的最近历史记录。"""
        # 1. 将右表按分区键分组并按时间戳升序排列
        buckets: dict[Any, list[tuple[Any, Any]]] = defaultdict(list)
        for row in right:
            buckets[row[by]].append((row[right_on], row[value_col]))

        ts_index: dict[Any, list[Any]] = {}
        val_index: dict[Any, list[Any]] = {}
        for key, pairs in buckets.items():
            pairs.sort(key=lambda item: item[0])
            ts_index[key] = [p[0] for p in pairs]
            val_index[key] = [p[1] for p in pairs]

        # 2. 对左表每行二分查找最大满足 r_ts <= l_ts 的位置 (bisect_right - 1)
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
                pos = bisect_right(r_ts_list, l_ts) - 1
                if pos >= 0:
                    merged[right_on] = r_ts_list[pos]
                    merged[value_col] = val_index[key][pos]
                else:
                    # 早于全部历史报价 -> 必须返回 None，绝不偷看未来报价！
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
        {"order_id": 1, "currency": "EUR", "order_ts": 90, "amount": 100.0},   # 早于最早报价 -> None
        {"order_id": 2, "currency": "EUR", "order_ts": 100, "amount": 100.0},  # 恰好相等 -> 1.08
        {"order_id": 3, "currency": "EUR", "order_ts": 180, "amount": 100.0},  # 取 100 而非未来 200
        {"order_id": 4, "currency": "EUR", "order_ts": 250, "amount": 100.0},  # 取 200 -> 1.10
        {"order_id": 5, "currency": "JPY", "order_ts": 160, "amount": 1000.0}, # 跨币种隔离 -> 0.0065
    ]

    aligned = asof_left_join(
        orders,
        fx_rates,
        by="currency",
        left_on="order_ts",
        right_on="rate_ts",
        value_col="to_usd",
    )
    assert aligned[0]["to_usd"] is None            # 杜绝泄露 t=100 的未来汇率
    assert aligned[1]["to_usd"] == 1.08            # 边界等号命中
    assert aligned[2]["to_usd"] == 1.08            # 杜绝泄露 t=200 的未来汇率
    assert aligned[3]["to_usd"] == 1.10
    assert aligned[4]["to_usd"] == 0.0065
    ```

### 练习 3：用标准库 `sqlite3` 演示多表 `LEFT JOIN` 行数膨胀审计门禁（纯 Python 可运行）

`sqlite3` 内置在 Python 标准库中，语法与 DuckDB 审计 SQL 高度相通。请编写一段可直接运行的 `sqlite3` 脚本：
1. 构造事实表 `fact_orders`（3 条订单，总额 350.0）与存在重复主键的维表 `dim_products`（`SKU-1` 出现 2 次）；
2. 执行未经清洗的 `LEFT JOIN`，用代码观测到“行数从 3 膨胀为 5，汇总金额从 350.0 虚增为 650.0”的静默灾难；
3. 编写审计函数 `assert_clean_left_join(conn, ...)`：在发现右表键重复或连接后行数/金额不守恒时立即抛出异常拦截，再对维表去重后验证审计通过！

??? success "点击查看答案与解析"

    用内存 `sqlite3` 可以零依赖复现生产中最常见的 `LEFT JOIN` 金额翻倍事故，并把这套“键唯一性 + 行数守恒 + 金额守恒”的审计门禁直接迁移到 DuckDB / CI 测试中：

    ```python
    import sqlite3


    def audit_left_join(conn: sqlite3.Connection, dim_table: str) -> dict[str, float]:
        # 1. 先验检查右表键唯一性
        total_dim, distinct_dim = conn.execute(
            f"SELECT COUNT(*), COUNT(DISTINCT sku_id) FROM {dim_table}"
        ).fetchone()
        dup_excess = total_dim - distinct_dim

        # 2. 对比连接前后的行数与核心指标总额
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
            "dup_excess": dup_excess,
            "row_inflation": after_rows - before_rows,
            "amount_diff": round(after_amt - before_amt, 6),
            "unmatched_rows": unmatched,
        }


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

        # 1. 脏维表导致行数从 3 膨胀至 5 (+2)，销售额从 350 虚增至 650 (+300)！
        dirty_report = audit_left_join(conn, "dim_products_dirty")
        assert dirty_report["dup_excess"] == 1
        assert dirty_report["row_inflation"] == 2
        assert dirty_report["amount_diff"] == 300.0

        # 2. 去重后的干净维表：行数与金额严格守恒，并精准报告 1 条未匹配记录
        clean_report = audit_left_join(conn, "dim_products_clean")
        assert clean_report["dup_excess"] == 0
        assert clean_report["row_inflation"] == 0
        assert clean_report["amount_diff"] == 0.0
        assert clean_report["unmatched_rows"] == 1
    ```
