# NumPy 数组与 pandas 表格

本文整理 NumPy `ndarray` 的内存布局、视图与副本边界、轴语义、广播机制和 NumPy 2.x 语义变化，以及 pandas 2.x/3.x 的索引规则、Copy-on-Write、可空类型体系、表格重塑、分组计算与连接校验。语法以 Python 3.12–3.14 为基准，第三方库示例基于 `numpy>=2.0` 与 `pandas>=2.2`（可选 `pyarrow`，可通过 `uv add numpy pandas pyarrow` 安装）；文中也提供仅用标准库即可运行的原理验证代码。

## 轴方向与标签对齐直觉

用二维数组记录两个日期、三个站点的观测值（刻意选用非方阵 `2 x 3`，这样一旦轴方向写反，结果长度会立刻暴露差异）：

```python
import numpy as np
import pandas as pd

counts = np.array([[8, 4, 3], [5, 6, 9]])
print(counts.sum(axis=0).tolist())  # 沿行折叠：每个站点的两日合计
print(counts.sum(axis=1).tolist())  # 沿列折叠：每个日期的跨站合计

frame = pd.DataFrame(counts, columns=["A", "B", "C"])
offset = pd.Series({"C": 10, "A": 1, "B": 2})
print((frame + offset).iloc[0].tolist())
```

输出：

```text
[13, 10, 12]
[15, 20]
[9, 6, 13]
```

`axis` 指定的是被聚合折叠掉的维度：第一行把两天合并，留下 3 个站点的结果；第二行把 3 个站点合并，留下 2 天的结果。最后一行展示表格的标签对齐：尽管 `offset` 中 `"C"` 排在最前面，`frame + offset` 仍按列名把 `1` 加到列 `A` 上。如果先把它转成裸 NumPy 数组相加，位置就会取代标签，导致列 `A` 被错误地加上 `10`。

## 数组的形状、类型与视图 { #numpy-ndarray }

### 为什么纯 Python `list` 在数值计算中较慢

一个存放 100 万个浮点数的 `list[float]` 在内存中并不是连续的 `double` 数组：

1. **间接指针数组**：`list` 内部只存 100 万个 `PyObject *` 指针；
2. **逐个堆分配装箱**：每个浮点数都是独立的 `PyFloatObject`（64 位 CPython 下对象本身占 24 字节，外加列表槽位指针 8 字节，共约 32 字节，是原生 `float64` 8 字节的 4 倍）；
3. **缓存局部性差**：元素分散在堆内存中，CPU 缓存行利用率低，也难以发挥 AVX2 / NEON 等 SIMD 向量指令；
4. **循环期解释开销**：Python `for` 循环每次迭代都要执行字节码派发和动态类型检查。

NumPy 的 `ndarray` 将数据结构拆分为两部分：**固定类型的连续原生内存缓冲区（Data Buffer）**与**轻量级元数据头（Header）**。

```mermaid
flowchart TB
    subgraph Header["ndarray 元数据头 (固定小开销)"]
        H1["data ptr -> 指向连续字节缓冲区"]
        H2["dtype: float64 (每元素 8 字节)"]
        H3["shape: (2, 3)"]
        H4["strides: (24, 8) 字节步长"]
    end
    subgraph Buffer["连续内存缓冲区 (48 字节, 紧密排列)"]
        direction LR
        B0["[0,0] 0..7"] --- B1["[0,1] 8..15"] --- B2["[0,2] 16..23"] --- B3["[1,0] 24..31"] --- B4["[1,1] 32..39"] --- B5["[1,2] 40..47"]
    end
    H1 --> B0
```

### 元数据三要素：`dtype`、`shape` 与 `strides`

- `dtype`：决定每个元素的二进制编码与字节宽度（`itemsize`）；
- `shape`：描述每个维度的长度；
- `strides`：记录沿每个维度前进 1 个索引时，底层内存指针跨越的**字节数**。

对于默认的行优先（C-order）二维数组，任意位置 `arr[i, j]` 相对首地址的字节偏移量为：

```text
offset(i, j) = i * strides[0] + j * strides[1]
```

当 `arr` 为 `shape=(2, 3)`、`dtype=float64`（`itemsize=8`）时，沿列前进一格跨 `8` 字节，沿行前进一格跨整行 3 个元素即 `3 * 8 = 24` 字节，因此 `arr.strides == (24, 8)`。

转置 `arr.T` 不会复制内存中的任何数据：它只新建一个元数据头，将 `shape` 改为 `(3, 2)`、`strides` 交换为 `(8, 24)`，指针继续指向同一块缓冲区。

### 视图（View）与副本（Copy）

正因为 NumPy 可以通过改写元数据头复用底层缓冲，写入数据前必须清楚操作返回的是共享内存的**视图**还是独立的**副本**：

| 操作类型 | 示例 | 返回 View 还是 Copy | 说明 |
| :--- | :--- | :--- | :--- |
| 基础切片（Basic Slicing） | `arr[1:3, ::2]` | View（零拷贝） | 仅调整起点指针、`shape` 和 `strides` |
| 转置 / 交换轴 | `arr.T`、`arr.swapaxes(0, 1)` | View（零拷贝） | 仅交换 `shape` 与 `strides` 顺序 |
| 重塑形状（`reshape`） | `arr.reshape(3, 2)` | 连续时 View，否则 Copy | NumPy 2.x 支持 `arr.reshape((3, 2), copy=False)` 禁止隐式拷贝 |
| 扁平化 | `arr.ravel()` vs `arr.flatten()` | `ravel()` 尽量 View；`flatten()` 必 Copy | 后续要修改且需隔离原数组时用 `flatten()` 或 `.copy()` |
| 花式索引（Fancy Indexing） | `arr[[0, 2]]`、`arr[idx_arr]` | 必 Copy | 离散位置无法用固定 `strides` 描述 |
| 布尔掩码读取 | `arr[arr > 0]` | 必 Copy | 命中位置与数量不规则，需分配新内存 |
| 算术运算 / 类型转换 | `arr * 2`、`arr.astype(np.float32)` | 必 Copy | 生成新缓冲区（原地 `arr *= 2` 除外） |

用 `np.shares_memory` 可以直接检查两个数组是否共享底层缓冲区：

```python
import numpy as np

base = np.arange(12, dtype=np.int64).reshape(3, 4)
print("base.strides:", base.strides)  # (32, 8)

# 1. 基础切片与转置：零拷贝视图
sub_view = base[:2, 1:3]
transposed = base.T
print("shares(sub_view, transposed):", np.shares_memory(base, sub_view), np.shares_memory(base, transposed))
print("transposed.strides:", transposed.strides)  # (8, 32)

# 修改视图会同步影响原数组
sub_view[0, 0] = 999
print("base[0, 1] after view write:", base[0, 1])  # 999

# 2. 花式索引与布尔掩码读取：独立副本
fancy_copy = base[[0, 2]]
mask_copy = base[base > 5]
print("shares(fancy, mask):", np.shares_memory(base, fancy_copy), np.shares_memory(base, mask_copy))

fancy_copy[0, 0] = -1
print("base[0, 0] unchanged:", base[0, 0])  # 0

# 3. 防御性拷贝：不确定上游是否传入视图时显式 .copy()
safe_slice = base[:2, 1:3].copy()
print("shares(safe_slice):", np.shares_memory(base, safe_slice))  # False
```

> 布尔掩码“读取”和“赋值”行为不同：`selected = arr[arr > 0]; selected[0] = 99` 修改的是新副本，不影响 `arr`；而直接写 `arr[arr > 0] = 99` 会调用 `__setitem__`，直接在 `arr` 原地覆写满足条件的位置。

用 Python 标准库 `array` 与 `memoryview` 就能直接复现“连续缓冲 + 步长重塑 + 零拷贝共享内存”的底层机制：

```python
from array import array

# 连续存放 6 个双精度浮点数（每个 8 字节，共 48 字节）
buf = array("d", [10.0, 20.0, 30.0, 40.0, 50.0, 60.0])
mv = memoryview(buf)
mat_view = mv.cast("B").cast("d", shape=(2, 3))

print("nbytes/itemsize:", mv.nbytes, mv.itemsize)
print("shape/strides:", mat_view.shape, mat_view.strides)
print("mat_view[1, 2]:", mat_view[1, 2])

mat_view[0, 1] = 999.0
print("buf[1] after view update:", buf[1])
```

输出：

```text
nbytes/itemsize: 48 8
shape/strides: (2, 3) (24, 8)
mat_view[1, 2]: 60.0
buf[1] after view update: 999.0
```

## 广播和聚合 { #_1 }

### 轴语义（`axis`）与 `keepdims`

聚合操作中的 `axis=k` 表示“沿第 `k` 维扫描并将该维折叠掉”：

- 对形状 `(rows, cols)` 的二维数组，`axis=0` 沿行方向压缩，第 0 维消失，得到长度为 `cols` 的每列聚合结果；
- `axis=1` 沿列方向压缩，第 1 维消失，得到长度为 `rows` 的每行聚合结果；
- 传入 `keepdims=True` 会把折叠维保留为长度 `1`（如 `(1, cols)` 或 `(rows, 1)`），方便直接与原矩阵做广播减法或除法。

### 广播规则与零拷贝维度扩展

广播允许对形状不同但维度兼容的数组直接做逐元素运算。在底层，NumPy 将长度为 `1` 的扩展维度步长设为 **`0`**，不会实际分配扩展后的大临时数组。

判定两个（或多个）形状能否广播遵循三步规则：

1. **右对齐**：维数不同时，在较短形状的**左侧**补 `1` 直到维数相同；
2. **逐维检查**：每一维的长度要么相等，要么其中至少一个为 `1`；否则抛出 `ValueError: operands could not be broadcast together`；
3. **输出形状**：取每一维的最大值。

| 数组 A 形状 | 数组 B 形状 | 右对齐后 | 是否兼容 | 输出形状 | 典型用途 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| `(100, 4)` | `(4,)` | `(100, 4)` vs `(1, 4)` | 是 | `(100, 4)` | 每列减去列均值 |
| `(100, 4)` | `(100,)` | `(100, 4)` vs `(1, 100)` | 否 | 报错 | 误用一维行向量减矩阵（末维 `4 != 100`） |
| `(100, 4)` | `(100, 1)` | `(100, 4)` vs `(100, 1)` | 是 | `(100, 4)` | `keepdims=True` 按行除以行总和 |
| `(3, 1, 5)` | `(4, 5)` | `(3, 1, 5)` vs `(1, 4, 5)` | 是 | `(3, 4, 5)` | 批量外积 / 成对距离计算 |

下面的 NumPy 示例演示了按列 Z-score 标准化、按行占比归一化以及用 `None`（即 `np.newaxis`）计算两两欧氏距离矩阵：

```python
import numpy as np

# 3 个样本 x 4 个特征
X = np.array(
    [
        [10.0, 200.0, 3.0, 40.0],
        [20.0, 220.0, 5.0, 60.0],
        [30.0, 240.0, 7.0, 80.0],
    ],
    dtype=np.float64,
)

# 1. 按列（axis=0）做 Z-score 标准化：col_mean / col_std 形状均为 (1, 4)
col_mean = X.mean(axis=0, keepdims=True)
col_std = X.std(axis=0, keepdims=True)
X_zscore = (X - col_mean) / col_std
print("zscore col means:", np.round(X_zscore.mean(axis=0), 6).tolist())

# 2. 按行（axis=1）做占比归一化：row_sum 形状为 (3, 1)
row_sum = X.sum(axis=1, keepdims=True)
X_ratio = X / row_sum
print("row ratio sums:", np.round(X_ratio.sum(axis=1), 6).tolist())

# 3. 插入虚拟轴计算 3 x 3 样本欧氏距离矩阵
diff = X[:, None, :] - X[None, :, :]  # (3, 1, 4) - (1, 3, 4) -> (3, 3, 4)
dist_matrix = np.sqrt(np.sum(diff**2, axis=-1))
print("dist_matrix shape:", dist_matrix.shape, "diag:", np.diag(dist_matrix).tolist())
```

输出：

```text
zscore col means: [0.0, 0.0, 0.0, 0.0]
row ratio sums: [1.0, 1.0, 1.0]
dist_matrix shape: (3, 3) diag: [0.0, 0.0, 0.0]
```

下面用纯标准库实现广播形状推导函数，便于核对任意多维输入：

```python
from itertools import zip_longest


def broadcast_shapes(*shapes: tuple[int, ...]) -> tuple[int, ...]:
    """按 NumPy 规则从右向左推导广播后的输出形状。"""
    if not shapes:
        return ()
    result_rev: list[int] = []
    for dims in zip_longest(*(reversed(s) for s in shapes), fillvalue=1):
        non_one = {d for d in dims if d != 1}
        if len(non_one) > 1:
            raise ValueError(f"不兼容的广播维度: shapes={shapes}, 冲突维度={dims}")
        result_rev.append(next(iter(non_one)) if non_one else 1)
    return tuple(reversed(result_rev))


print(broadcast_shapes((100, 4), (4,)))
print(broadcast_shapes((100, 4), (100, 1)))
print(broadcast_shapes((3, 1, 5), (4, 5)))
try:
    broadcast_shapes((100, 4), (100,))
except ValueError as err:
    print("捕获错误:", err)
```

输出：

```text
(100, 4)
(100, 4)
(3, 4, 5)
捕获错误: 不兼容的广播维度: shapes=((100, 4), (100,)), 冲突维度=(4, 100)
```

### 向量化与 NumPy 2.x 语义变化

批量数值变换应尽量使用向量化原语（如 `np.clip`、`np.where`、ufunc），把循环下沉到原生编译代码；具体性能收益还受 `dtype`、内存连续性、中间临时数组以及数组规模影响。

从 NumPy 1.x 升级到 NumPy 2.x 时需关注两项变化：

- **NEP 50 标量类型提升规则**：Python 标量与 NumPy 数组混合运算时，不再根据标量的具体数值大小动态放宽数组 `dtype`。例如 `np.array([200], dtype=np.uint8) + 100` 会保留 `uint8` 并发生截断回绕（`44`），而不是自动升格为 `uint16`。大数累加或可能溢出的窄整型计算应显式指定 `dtype=np.int64` 或 `np.float64`。
- **`copy` 参数三态语义**：`np.asarray(x, copy=False)` 在底层无法避免拷贝时会直接抛出 `ValueError`；`copy=None` 表示“仅在必要时拷贝”；`copy=True` 表示始终拷贝。

## 标签与缺失值 { #pandas-cow }

### 标签索引 `.loc` 与位置索引 `.iloc`

筛选和更新表格子集时，应避免依赖裸方括号 `df[...]` 做复杂行列混选，而是始终明确使用 `.loc` 或 `.iloc`：

| 索引器 | 定位依据 | 切片区间语义 | 示例 |
| :--- | :--- | :--- | :--- |
| `.loc[rows, cols]` | 行/列标签或布尔掩码 | **双端闭区间**（包含终点） | `df.loc["2026-11-01":"2026-11-03", ["city", "revenue"]]` |
| `.iloc[rows, cols]` | 从 `0` 开始的整数位置 | **左闭右开**（与 Python 切片一致） | `df.iloc[0:10, 1:3]` |

当 DataFrame 经过筛选或排序后，原来的整数行标签会被保留且不再连续（例如索引变成 `[12, 3, 88]`）。此时 `df.loc[3]` 取的是标签为 `3` 的第二行，而 `df.iloc[3]` 会因越界抛出 `IndexError`。若后续只需按行号顺序访问，应及时调用 `.reset_index(drop=True)`。

### 避免链式赋值与 Copy-on-Write（CoW）

旧版 pandas 中最容易引发隐蔽错误的是**链式赋值（Chained Indexing）**，例如 `df[df["temp_c"] < -100]["status"] = "invalid"`。前一次索引 `df[cond]` 会生成临时子对象，随后的 `["status"] = ...` 改写的是临时对象而非原 `df`。

pandas 2.x 提供了全局开关 `pd.options.mode.copy_on_write = True`（pandas 3.0 起默认启用且移除旧模式）。在 Copy-on-Write 规则下：

- 任意切片、列选择和过滤结果在语义上都等同于独立副本，不再因为内部内存块布局差异出现“有时是视图、有时是副本”的不确定行为；
- 只读场景仍保持零拷贝，仅当对派生对象执行写入时才延迟复制对应列数据；
- 链式赋值会明确报错（`ChainedAssignmentError`）或被拒绝生效，迫使代码改用单步 `.loc` 赋值或不可变风格的 `.assign(...)`。

```python
import pandas as pd

# pandas 2.x 建议在程序入口开启 CoW（pandas 3.0 默认启用）
pd.options.mode.copy_on_write = True

df = pd.DataFrame(
    {
        "station": ["BJ", "SH", "GZ"],
        "temp_c": [12.0, -999.0, 26.5],
        "status": ["ok", "ok", "ok"],
    }
)

# 正确写法 1：单步 .loc 原地修改
df.loc[df["temp_c"] < -100, "status"] = "invalid"

# 正确写法 2（适合数据管道）：不可变链式 .assign + .mask
cleaned = df.assign(
    temp_c=lambda d: d["temp_c"].mask(d["temp_c"] < -100),
    is_valid=lambda d: d["status"].eq("ok"),
)
print(cleaned.to_dict(orient="records"))
```

### 缺失值体系：`np.nan`、`pd.NA` 与 PyArrow 后端

传统 NumPy 后端的 `int64` 和 `bool` 没有缺失值编码：只要整型 ID 列里混入一个 `None`，pandas 就会把整列静默升格为 `float64`。这不仅会把整数显示为小数，还会让超过 `2**53` 的 64 位雪花 ID 丢失低位精度（两个不同 ID 被舍入成同一个浮点数）。

现代 pandas 2.x+ 提供可空扩展类型（Nullable Extension Dtypes）和 PyArrow 后端（`dtype_backend="pyarrow"`），使用独立 1-bit 空值位图与统一的缺失值标记 `pd.NA`：

| 类型家族 | 缺失值标记 | 整型含缺失值时的行为 | 比较语义 | 适用建议 |
| :--- | :--- | :--- | :--- | :--- |
| 传统 NumPy 后端（`int64`/`float64`/`object`） | `np.nan` / `None` | 静默升格为 `float64`（精度风险） | `np.nan == np.nan` 为 `False` | 仅维护历史兼容代码 |
| 可空扩展类型（`Int64`/`boolean`/`string`） | `pd.NA` | 保持 `Int64`，不损精度 | 三值逻辑：`pd.NA == 1` 返回 `pd.NA` | 常规新代码推荐 |
| PyArrow 后端（`int64[pyarrow]`/`string[pyarrow]`） | `pd.NA` | 保持 Arrow 整型且字符串更省内存 | 统一 `pd.NA`，可与 Polars/DuckDB 零拷贝互通 | 大表及新项目优先 |

```python
import pandas as pd

# 1. 传统后端：混入 None 导致整列升格为 float64
legacy = pd.Series([1001, 1002, None])
print("legacy dtype:", legacy.dtype)  # float64

# 2. 可空扩展类型（大写 Int64）：完整保留整型精度
nullable = pd.Series([1001, 1002, None], dtype="Int64")
print("nullable dtype:", nullable.dtype, "is_na[2]:", pd.isna(nullable.iloc[2]))

# 读取 Parquet/CSV 时可直接开启 PyArrow 后端：
# df = pd.read_parquet("orders.parquet", dtype_backend="pyarrow")

# 3. pd.NA 遵循三值逻辑，做布尔过滤前应显式 fillna(False)
mask = nullable.gt(1001)  # [False, True, <NA>]
filtered = nullable[mask.fillna(False)]
print("filtered:", filtered.tolist())  # [1002]
```

## 分组、重塑和连接 { #_2 }

做任何聚合或表连接之前，先明确每张表的粒度（即“每一行代表一个什么实体”）。

### 宽表与长表互转（Tidy Data）

整洁数据（Tidy Data）要求**每列是一个变量、每行是一条观测**：

- **宽表（Wide）**：例如行是日期、列是各站点气温，适合人工阅读交叉表或矩阵运算；
- **长表（Long / Tidy）**：`(date, station, temp_c)` 三列结构，适合 `groupby` 分组统计、SQL 查询以及可视化库分面绘图。

三项核心重塑方法：

- `melt`（宽转长）：将多个测量列折叠成变量列与数值列；
- `pivot`（长转宽）：要求 `(index, columns)` 组合严格唯一，发现重复键直接报错；
- `pivot_table`（长转宽并聚合）：允许重复键，通过 `aggfunc` 指定汇总函数。

```python
import pandas as pd

wide = pd.DataFrame(
    {
        "date": ["2026-11-01", "2026-11-02"],
        "BJ": [12.5, 11.0],
        "SH": [18.2, 19.1],
        "GZ": [25.4, 26.0],
    }
)

long_df = wide.melt(id_vars="date", var_name="station", value_name="temp_c")
print("long shape:", long_df.shape, "columns:", list(long_df.columns))

restored = long_df.pivot(index="date", columns="station", values="temp_c").reset_index()
print("restored columns:", list(restored.columns))
```

### `groupby`：命名聚合与 `transform`

`groupby` 遵循 Split（按分组键分桶）→ Apply（每桶计算）→ Combine（拼合结果）模式，日常最常用两种形态：

- **命名聚合 `.agg(out_col=("src_col", "func"))`**：折叠行数，配合 `as_index=False` 直接产出扁平列名；
- **组内广播 `.transform("func")`**：保持原表行数不变，将每组的汇总值对齐回每一行，省去“先 `groupby` 再 `merge` 回原表”的步骤。

```python
import pandas as pd

orders = pd.DataFrame(
    {
        "store": ["A", "A", "A", "B", "B"],
        "order_id": [1, 2, 3, 4, 5],
        "amount": [100.0, 300.0, 200.0, 50.0, 150.0],
    }
)

summary = orders.groupby("store", as_index=False).agg(
    order_count=("order_id", "count"),
    total_amount=("amount", "sum"),
    avg_amount=("amount", "mean"),
)
print(summary.to_dict(orient="records"))

enriched = orders.assign(
    store_total=lambda d: d.groupby("store")["amount"].transform("sum"),
    share_in_store=lambda d: d["amount"] / d["store_total"],
)
print(enriched[["order_id", "store", "share_in_store"]].to_dict(orient="records"))
```

### `merge` 多表连接：用 `validate` 阻断静默行膨胀

数据管道中极隐蔽的一类故障是关联键意外重复：事实表 `orders` 左连接维表 `products` 时，如果维表中某个 `sku_id` 因同步缺陷出现了 2 条记录，普通 `orders.merge(products, on="sku_id", how="left")` 不会报错，而是把对应订单静默复制成两份，导致总销售额虚增。

执行 `merge` 时应显式传入 `validate` 声明连接基数关系，必要时配合 `indicator=True` 审计未匹配键，并在合并前后核对行数与指标总量：

| `validate` 取值 | 契约含义 | 常见场景 | 违背时行为 |
| :--- | :--- | :--- | :--- |
| `"one_to_one"` (`"1:1"`) | 左表与右表连接键均唯一 | 主表合并扩展属性表 | 抛出 `MergeError` |
| `"many_to_one"` (`"m:1"`) | 右表连接键唯一（左表可重复） | 事实表左连接维表（最常用） | 右表键重复立即报错 |
| `"one_to_many"` (`"1:m"`) | 左表连接键唯一（右表可重复） | 维表关联明细子表 | 左表键重复立即报错 |

```python
import pandas as pd

orders = pd.DataFrame(
    {
        "order_id": [101, 102, 103],
        "sku_id": ["SKU-1", "SKU-1", "SKU-9"],
        "amount": [120.0, 80.0, 50.0],
    }
)

dirty_products = pd.DataFrame(
    {
        "sku_id": ["SKU-1", "SKU-1", "SKU-2"],
        "category": ["Books", "Books_v2", "Tech"],
    }
)

# 1. 带 validate="many_to_one" 会立即拦截重复维表键
try:
    orders.merge(dirty_products, on="sku_id", how="left", validate="many_to_one")
except pd.errors.MergeError as err:
    print("拦截脏维表:", err)

# 2. 先按明确策略去重，再执行带 validate 和 indicator 的关联
clean_products = dirty_products.drop_duplicates(subset=["sku_id"], keep="last")
enriched = orders.merge(
    clean_products,
    on="sku_id",
    how="left",
    validate="many_to_one",
    indicator="_merge_status",
)
unmatched = enriched.loc[enriched["_merge_status"] == "left_only", "sku_id"].tolist()
print("行数守恒:", len(enriched) == len(orders), "未匹配键:", unmatched)
```

### 工具选型边界

- **留在 NumPy**：稠密多维张量、线性代数、信号处理与科学仿真，以及作为 SciPy / scikit-learn / PyTorch 的底层数组交换格式；
- **留在 pandas**：百万行以内的中小规模探索分析，或强依赖 statsmodels / 存量 Notebook 生态的场景；
- **切换到 Polars 或 DuckDB**：数百万行以上表格、宽表 Parquet 列裁剪、多核并行批处理或复杂窗口/时序 SQL 分析，可继续阅读 [Polars 表达式与惰性查询](02-polars-lazy-queries.md) 与 [DuckDB 本地分析](03-duckdb-analytics.md)。

## 习题 { #_3 }

??? question "习题 1：推导三维数组的 `strides`、切片视图与广播内存开销"

    设有一个行优先（C-order）连续存储的 `float64`（每元素 8 字节）三维数组 `A`，形状为 `(4, 3, 5)`。请回答：

    1. `A.strides` 是多少字节？
    2. 切片 `V = A[:, 1:, ::2]` 是否拷贝底层数据？它的 `shape`、起始字节偏移与 `strides` 分别是多少？
    3. 计算 `A - A.mean(axis=(0, 2), keepdims=True)` 时，减数数组的形状是什么？广播阶段是否为减数分配了 `(4, 3, 5)` 大小的临时副本？

    ??? note "参考解答"

        1. `A.strides` 为 `(120, 40, 8)`：
           - `axis=2`（长度 5）：跨越 1 个元素，步长 `8` 字节；
           - `axis=1`（长度 3）：跨越 5 个元素，`5 * 8 = 40` 字节；
           - `axis=0`（长度 4）：跨越 `3 * 5 = 15` 个元素，`15 * 8 = 120` 字节。
        2. `V = A[:, 1:, ::2]` 属于基础切片，是**零拷贝 View**：
           - 起始字节偏移为 `1 * 40 = 40` 字节；
           - `V.shape == (4, 2, 3)`（`axis=1` 取索引 `1, 2`；`axis=2` 步幅 2 取索引 `0, 2, 4`）；
           - `V.strides == (120, 40, 16)`（`axis=2` 步幅翻倍，字节步长为 `2 * 8 = 16`）。
        3. `A.mean(axis=(0, 2), keepdims=True)` 形状为 `(1, 3, 1)`，仅占 `24` 字节。参与广播时，长度为 1 的两个维度使用虚拟步长 `0`（即 `(0, 8, 0)`），不需要为减数分配 `(4, 3, 5)` 的副本（只有最终运算结果数组需要分配 `(4, 3, 5)`）。

        用纯标准库代码验证 C-order 步长与切片元数据计算：

        ```python
        def compute_c_strides(shape: tuple[int, ...], itemsize: int) -> tuple[int, ...]:
            strides = [0] * len(shape)
            acc = itemsize
            for idx in range(len(shape) - 1, -1, -1):
                strides[idx] = acc
                acc *= shape[idx]
            return tuple(strides)


        def slice_metadata(
            shape: tuple[int, ...],
            strides: tuple[int, ...],
            slices: tuple[slice, ...],
        ) -> tuple[int, tuple[int, ...], tuple[int, ...]]:
            byte_offset = 0
            new_shape: list[int] = []
            new_strides: list[int] = []
            for dim_len, stride, sl in zip(shape, strides, slices, strict=True):
                start, stop, step = sl.indices(dim_len)
                byte_offset += start * stride
                new_shape.append(len(range(start, stop, step)))
                new_strides.append(stride * step)
            return byte_offset, tuple(new_shape), tuple(new_strides)


        base_strides = compute_c_strides((4, 3, 5), itemsize=8)
        offset, v_shape, v_strides = slice_metadata(
            (4, 3, 5),
            base_strides,
            (slice(None), slice(1, None), slice(None, None, 2)),
        )
        print("A.strides:", base_strides)
        print("V offset/shape/strides:", offset, v_shape, v_strides)
        ```

        输出：

        ```text
        A.strides: (120, 40, 8)
        V offset/shape/strides: 40 (4, 2, 3) (120, 40, 16)
        ```

??? question "习题 2：重构包含隐蔽缺陷的 pandas 清洗代码"

    指出下面函数中的 4 处问题，并用现代 pandas 2.x/3.x 的不可变风格重写：

    ```python
    import pandas as pd


    def legacy_process(df: pd.DataFrame) -> pd.DataFrame:
        # 目标：过滤已支付记录、将异常负价归零、计算单笔占门店总额比例
        sub = df[df["status"] == "paid"]
        sub[sub["price"] < 0]["price"] = 0.0
        totals = sub.groupby("store")["price"].sum().reset_index()
        totals.columns = ["store", "store_total"]
        merged = sub.merge(totals, on="store", how="left")
        merged["ratio"] = merged["price"] / merged["store_total"]
        return merged
    ```

    ??? note "参考解答"

        原代码存在 4 个问题：

        1. **链式赋值失效**：`sub[sub["price"] < 0]["price"] = 0.0` 修改的是临时对象，CoW 下会报错或静默无效；
        2. **冗余的 `groupby` + `merge`**：组内总额对齐回原表可直接用 `groupby("store")["price"].transform("sum")`；
        3. **缺少 `validate` 校验**：做 `merge` 时未传入 `validate="many_to_one"`；
        4. **除零风险与隐式原地改写**：门店修正后总额为 `0.0` 时除法会产生 `NaN`/`inf`，且直接写入筛选后的子表容易混入副作用。

        现代写法：

        ```python
        import pandas as pd


        def clean_and_compute_ratio(df: pd.DataFrame) -> pd.DataFrame:
            return (
                df.loc[df["status"].eq("paid")]
                .copy()
                .assign(
                    price=lambda d: d["price"].clip(lower=0.0),
                    store_total=lambda d: d.groupby("store")["price"].transform("sum"),
                    ratio=lambda d: d["price"].div(d["store_total"].replace(0.0, pd.NA)),
                )
            )
        ```

??? question "习题 3：用标准库实现带 `validate` 门禁的安全左连接"

    为加深对 `pandas.merge(..., validate="many_to_one", indicator=True)` 底层校验的理解，请用纯标准库实现 `safe_left_join(left, right, key, *, validate="many_to_one")`：

    1. 当 `validate="many_to_one"` 且右表 `key` 存在重复值时，抛出 `ValueError` 并指出重复键；
    2. 当 `validate="one_to_one"` 且左右任意一侧 `key` 重复时，抛出 `ValueError`；
    3. 为每条输出记录附加 `_merge` 标记（`"both"` / `"left_only"`），并返回包含总行数、匹配行数、未匹配行数的审计字典。

    ??? note "参考解答"

        ```python
        from collections import Counter
        from typing import Any


        def _find_duplicates(rows: list[dict[str, Any]], key: str) -> list[Any]:
            counts = Counter(row[key] for row in rows)
            return sorted(k for k, c in counts.items() if c > 1)


        def safe_left_join(
            left: list[dict[str, Any]],
            right: list[dict[str, Any]],
            key: str,
            *,
            validate: str = "many_to_one",
        ) -> tuple[list[dict[str, Any]], dict[str, int]]:
            if validate not in {"one_to_one", "many_to_one"}:
                raise ValueError(f"不支持的 validate 模式: {validate!r}")

            right_dups = _find_duplicates(right, key)
            if right_dups:
                raise ValueError(f"右表键 {key!r} 存在重复: {right_dups}")

            if validate == "one_to_one":
                left_dups = _find_duplicates(left, key)
                if left_dups:
                    raise ValueError(f"左表键 {key!r} 违反 one_to_one 约束: {left_dups}")

            right_index = {row[key]: row for row in right}
            right_cols = [c for c in (right[0].keys() if right else []) if c != key]

            joined: list[dict[str, Any]] = []
            matched = 0
            for lrow in left:
                rrow = right_index.get(lrow[key])
                merged = dict(lrow)
                if rrow is not None:
                    matched += 1
                    for col in right_cols:
                        merged[col] = rrow[col]
                    merged["_merge"] = "both"
                else:
                    for col in right_cols:
                        merged[col] = None
                    merged["_merge"] = "left_only"
                joined.append(merged)

            audit = {
                "left_rows": len(left),
                "joined_rows": len(joined),
                "matched_rows": matched,
                "unmatched_rows": len(joined) - matched,
            }
            return joined, audit


        orders = [
            {"order_id": 1, "sku": "A", "amount": 100},
            {"order_id": 2, "sku": "A", "amount": 200},
            {"order_id": 3, "sku": "Z", "amount": 50},
        ]
        dirty_dim = [
            {"sku": "A", "category": "Book"},
            {"sku": "A", "category": "Book_v2"},
        ]

        try:
            safe_left_join(orders, dirty_dim, key="sku", validate="many_to_one")
        except ValueError as err:
            print("脏维表拦截:", err)

        clean_dim = [{"sku": "A", "category": "Book"}]
        result, audit = safe_left_join(orders, clean_dim, key="sku", validate="many_to_one")
        print("审计结果:", audit)
        print("总金额:", sum(r["amount"] for r in result))
        print("末行记录:", result[2])
        ```

        输出：

        ```text
        脏维表拦截: 右表键 'sku' 存在重复: ['A']
        审计结果: {'left_rows': 3, 'joined_rows': 3, 'matched_rows': 2, 'unmatched_rows': 1}
        总金额: 350
        末行记录: {'order_id': 3, 'sku': 'Z', 'amount': 50, 'category': None, '_merge': 'left_only'}
        ```

## 参考资料

- [NumPy 官方文档：Broadcasting（广播规则）](https://numpy.org/doc/stable/user/basics.broadcasting.html)
- [NumPy 官方文档：Copies and Views（视图与副本）](https://numpy.org/doc/stable/user/basics.copies.html)
- [NumPy 2.0 迁移指南与 NEP 50](https://numpy.org/doc/stable/numpy_2_0_migration_guide.html)
- [pandas 官方文档：Copy-on-Write (CoW)](https://pandas.pydata.org/docs/user_guide/copy_on_write.html)
- [pandas 官方文档：Working with missing data](https://pandas.pydata.org/docs/user_guide/missing_data.html)
- [pandas 官方文档：Merge, join, concatenate and compare](https://pandas.pydata.org/docs/user_guide/merging.html)
