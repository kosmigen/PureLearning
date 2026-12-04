# NumPy 数组计算与表格数据基础

在 Python 生态中，纯 Python 列表（`list`）与 `for` 循环虽然极其灵活，但在面对百万级数值矩阵与业务宽表时往往慢上数十倍甚至上百倍。现代 Python 数据科学之所以能兼顾“胶水语言的开发效率”与“原生编译语言的算力”，核心起点正是 **NumPy** 定义的连续内存多维数组模型（`ndarray`），以及建立在其上的 **pandas** 表格抽象（`Series` 与 `DataFrame`）。

本章从底层内存布局出发，彻底理清 NumPy 的零拷贝视图与副本边界、轴语义、向量化与广播机制，再深入现代 pandas 2.x+ 的索引规范、Copy-on-Write 防线、可空扩展缺失值体系、宽长表重塑与防行数爆炸的安全关联。

```mermaid
flowchart LR
    A["纯 Python list\n指针数组 + 装箱 PyObject\n解释器逐元素循环"] -->|"内存连续化 + SIMD"| B["NumPy ndarray\n同质连续缓冲区 + 元数据头\ndtype / shape / strides"]
    B -->|"视图/广播零拷贝"| C["向量化算子\nufunc / axis 聚合 / 广播"]
    B -->|"列级组合 + 行标签"| D["pandas DataFrame\n.loc/.iloc / CoW / pd.NA\nmelt / groupby / safe merge"]
    D -->|"更大规模与多核并进"| E["Arrow 列式生态\nPolars / DuckDB / Parquet"]
```

---

## NumPy `ndarray` 底层内存模型

### 为什么纯 Python `list` 在数值计算中慢？

一个存放 100 万个浮点数的 Python `list[float]`，在内存中并不是一段连续的 `double` 数组，而是：

1. **间接指针数组**：`list` 本身只保存 100 万个 `PyObject *` 指针；
2. **逐个堆分配装箱**：每个浮点数都是一个独立的 `PyFloatObject`（在 64 位 CPython 中占 24 字节，外加指针 8 字节，共约 32 字节，是原生 `float64` 8 字节的 **4 倍**）；
3. **缓存未命中（Cache Miss）**：元素分散在堆内存各处，CPU 硬件预取器难以命中，也无法启用 SIMD（单指令多数据，如 AVX2 / NEON）批量运算；
4. **循环期动态类型检查**：Python `for` 循环每迭代一次都要派发字节码并检查操作数类型。

相比之下，NumPy 的 `ndarray` 将结构拆分为极其精简的两部分：**固定类型的连续原生内存缓冲区（Data Buffer）** + **轻量级元数据头（Header）**。

```mermaid
flowchart TB
    subgraph Header["ndarray 元数据头（极小，固定开销）"]
        H1["data ptr -> 指向底层连续字节缓冲区"]
        H2["dtype: float64 (每元素 8 字节)"]
        H3["shape: (2, 3)"]
        H4["strides: (24, 8) 字节步长"]
    end
    subgraph Buffer["连续内存缓冲区（48 字节，紧密排列，SIMD 友好）"]
        direction LR
        B0["[0,0]\n0..7"] --- B1["[0,1]\n8..15"] --- B2["[0,2]\n16..23"] --- B3["[1,0]\n24..31"] --- B4["[1,1]\n32..39"] --- B5["[1,2]\n40..47"]
    end
    H1 --> B0
```

### 元数据三要素：`dtype`、`shape` 与 `strides`

理解 `ndarray` 的灵魂，在于读懂 **`strides`（步长）**：它是一个元组，记录沿着每个维度前进 1 个索引时，底层内存指针需要跨越的**字节数**。

对于一个行优先（C-order，默认）的二维数组 `arr`，形状为 `(rows, cols)`、元素宽度为 `itemsize` 字节，访问任意元素 `arr[i, j]` 对应的字节偏移量只需一次简单的线性地址计算：

$$\text{offset}(i, j) = i \times \text{strides}[0] + j \times \text{strides}[1]$$

当 `arr` 为 `shape=(2, 3)`、`dtype=float64`（`itemsize=8`）时：
- 沿列前进一格（`axis=1`）跨越 `8` 字节；
- 沿行前进一格（`axis=0`）跳过一整行 3 个元素，跨越 `3 * 8 = 24` 字节；
- 因此 `arr.strides == (24, 8)`。

转置 `arr.T` 做了什么？**它根本没有搬运内存里的任何一个字节！** 它只是新建了一个元数据头，把 `shape` 改为 `(3, 2)`，把 `strides` 交换为 `(8, 24)`，指针仍然指向同一块底层缓冲区。

### 零拷贝视图（View）vs 独立副本（Copy）

正因为 NumPy 可以通过改写元数据头来复用同一块缓冲区，工程中必须清晰分辨**哪些操作返回视图（共享内存），哪些操作返回副本（独立内存）**，否则极易引发隐蔽的“改了衍生变量，原数组被悄悄污染”的 Bug。

| 操作类型 | 示例 | 返回 View 还是 Copy？ | 说明与注意事项 |
| :--- | :--- | :--- | :--- |
| **基础切片（Basic Slicing）** | `arr[1:3, ::2]` | **View（零拷贝）** | 仅调整起点指针、`shape` 和 `strides` |
| **转置 / 交换轴** | `arr.T`、`arr.swapaxes(0, 1)` | **View（零拷贝）** | 仅交换 `shape` 与 `strides` 顺序 |
| **重塑形状（`reshape`）** | `arr.reshape(3, 2)` | **通常 View，不连续时 Copy** | NumPy 2.x 支持 `arr.reshape((3, 2), copy=False)` 强制断言零拷贝 |
| **扁平化** | `arr.ravel()` vs `arr.flatten()` | `ravel()` 尽量 View；`flatten()` 必 Copy | 需要隔离写入时优先用 `flatten()` 或显式 `.copy()` |
| **花式索引（Fancy Indexing）** | `arr[[0, 2]]`、`arr[idx_arr]` | **必 Copy** | 离散位置无法用统一 `strides` 表示 |
| **布尔掩码（Boolean Mask）** | `arr[arr > 0]` | **必 Copy** | 筛选后元素个数与位置不规则，必须新分配内存 |
| **算术/类型转换** | `arr * 2`、`arr.astype(np.float32)` | **必 Copy** | 生成新的结果缓冲区（原地写法 `arr *= 2` 除外） |

下面的代码示例直观展示了 `np.shares_memory` 检查视图与副本，以及原地修改带来的副作用边界（需安装 `numpy>=2.0` 运行）：

```python
import numpy as np

base = np.arange(12, dtype=np.int64).reshape(3, 4)
assert base.strides == (32, 8)  # 每行 4 * 8 = 32 字节，每列 8 字节

# 1. 基础切片与转置：都是零拷贝 View，共享同一块底层缓冲区
sub_view = base[:2, 1:3]
transposed = base.T
assert np.shares_memory(base, sub_view)
assert np.shares_memory(base, transposed)
assert transposed.strides == (8, 32)  # 仅交换步长，未复制任何数据

# 修改视图会直接改变原数组 base！
sub_view[0, 0] = 999
assert base[0, 1] == 999

# 2. 花式索引与布尔掩码：一定返回独立 Copy
fancy_copy = base[[0, 2]]
mask_copy = base[base > 5]
assert not np.shares_memory(base, fancy_copy)
assert not np.shares_memory(base, mask_copy)

fancy_copy[0, 0] = -1
assert base[0, 0] == 0  # 原数组不受影响

# 3. 防御性拷贝：当你不确定上游给的是不是视图时，显式 .copy()
safe_slice = base[:2, 1:3].copy()
assert not np.shares_memory(base, safe_slice)
```

!!! warning "警惕：对布尔掩码“读取”是副本，但直接“赋值”是原地写入！"
    - `selected = arr[arr > 0]; selected[0] = 99`：先取值产生了 Copy，改 `selected` 不会影响 `arr`；
    - `arr[arr > 0] = 99`：触发 `__setitem__`，Python 直接在 `arr` 原地把满足条件的位置改写为 `99`。

即使当前环境尚未安装 NumPy，我们也可以用 Python 标准库 `array` + `memoryview` 亲手验证“连续缓冲区 + 零拷贝视图 + 步长偏移”的底层机制（可直接用 `.venv/bin/python` 运行）：

```python
from array import array

# 在连续内存中存放 6 个双精度浮点数（每个 8 字节，总计 48 字节）
buf = array("d", [10.0, 20.0, 30.0, 40.0, 50.0, 60.0])
mv = memoryview(buf)
assert mv.nbytes == 48 and mv.itemsize == 8

# 将一维连续缓冲区先视为字节视图，再零拷贝重塑为 (2, 3) 二维双精度视图（C-order）
mat_view = mv.cast("B").cast("d", shape=(2, 3))
assert mat_view.shape == (2, 3)
assert mat_view.strides == (24, 8)
assert mat_view[1, 2] == 60.0

# 通过视图修改 [0, 1]，底层 buf 的第 1 号元素同步变化（零拷贝共享内存）
mat_view[0, 1] = 999.0
assert buf[1] == 999.0
```

---

## 轴语义、向量化与广播规则

### 轴语义（`axis`）：记住“沿哪条轴折叠”

新手最常困惑的问题是：“为什么 `arr.sum(axis=0)` 算出的是**每一列的和**，而不是每一行的和？”

记住一句话就永远不会混：**`axis=k` 指的是“沿着第 `k` 维的方向扫描，并把第 `k` 维折叠（坍缩）掉”**。

对于二维矩阵 `shape = (rows, cols)`（第 0 维是行，第 1 维是列）：
- `axis=0`：沿着**行方向（纵向跨行）**把所有行加到一起，第 0 维消失，结果形状为 `(cols,)` —— 即**每列的聚合值**；
- `axis=1`：沿着**列方向（横向跨列）**把所有列加到一起，第 1 维消失，结果形状为 `(rows,)` —— 即**每行的聚合值**；
- `keepdims=True`：折叠后把该维度保留为长度 `1`（如 `(1, cols)` 或 `(rows, 1)`），**专门为了后续直接与原矩阵做广播运算！**

### 向量化（Vectorization）与 NumPy 2.x 注意事项

向量化不是语法糖，而是将“在 Python 解释器里循环 100 万次”替换为“一次函数调用进入 C/SIMD 紧循环（ufunc）”。例如计算两百万个点的欧氏距离、条件裁剪（`np.clip`）、条件分支（`np.where`），向量化通常比原生 Python `for` 循环快 **30x ~ 150x**。

!!! note "NumPy 2.x 的关键现代变化（NEP 50 等）"
    如果你从旧教程迁移到 NumPy 2.x，请留意以下重要语义更新：

    1. **标量类型提升更严格（NEP 50）**：Python 标量与 NumPy 数组运算时不再根据标量“数值大小”隐式变宽类型，例如 `np.uint8(200) + np.uint8(100)` 会直接按 `uint8` 溢出或报错（或 `np.array([200], dtype=np.uint8) + 100` 保持 `uint8` 截断溢出），涉及累加大数时务必显式使用 `dtype=np.int64` 或 `np.float64`。
    2. **`copy=False` 语义清晰化**：`np.asarray(x, copy=False)` 在必须拷贝时会显式抛出 `ValueError`，而 `copy=None` 表示“仅在必要时拷贝”。

### 广播规则（Broadcasting Rules）：零拷贝的维度自动对齐

广播允许 NumPy 对**形状不同但维度兼容**的数组直接执行逐元素运算，而且在底层是通过将扩展维度的 `stride` 设为 **`0`** 实现的——**不会实际复制内存来拼出一个巨大的临时数组**。

广播的判定遵循严格的三步法则：

1. **从右向左对齐维度**：若两个数组维数不同，在较短形状的**左侧**补 `1` 直到维数一致；
2. **逐维检查兼容性**：对每一维，两个长度必须**相等**，或者**其中至少一个为 `1`**；否则立即抛出 `ValueError: operands could not be broadcast together`；
3. **输出形状取每维最大值**：所有长度为 `1` 的维度在逻辑上沿该轴虚拟重复，步长为 `0`。

| 数组 A 形状 | 数组 B 形状 | 右对齐后 | 是否兼容 | 输出形状 | 典型场景 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| `(100, 4)` | `(4,)` | `(100, 4)` vs `(1, 4)` | 是 | `(100, 4)` | 每列减去列均值 |
| `(100, 4)` | `(100,)` | `(100, 4)` vs `(1, 100)` | **否** | 报错 | 误把行向量直接减矩阵（末尾 `4 != 100`） |
| `(100, 4)` | `(100, 1)` | `(100, 4)` vs `(100, 1)` | 是 | `(100, 4)` | 用 `keepdims=True` 每行除以行总和 |
| `(3, 1, 5)` | `(4, 5)` | `(3, 1, 5)` vs `(1, 4, 5)` | 是 | `(3, 4, 5)` | 批量外积 / 成对距离矩阵 |

下面的 NumPy 代码演示了用 `keepdims=True` + 广播完成“按行归一化”与“按列 Z-score 标准化”，全程零循环、零冗余扩展拷贝：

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

# 1. 按列（axis=0）做 Z-score 标准化：col_mean 形状为 (1, 4)
col_mean = X.mean(axis=0, keepdims=True)
col_std = X.std(axis=0, keepdims=True)
X_zscore = (X - col_mean) / col_std
assert X_zscore.shape == (3, 4)
assert np.allclose(X_zscore.mean(axis=0), 0.0)

# 2. 按行（axis=1）做占比归一化：row_sum 形状为 (3, 1)，与 (3, 4) 完美广播
row_sum = X.sum(axis=1, keepdims=True)
X_ratio = X / row_sum
assert np.allclose(X_ratio.sum(axis=1), 1.0)

# 3. 经典技巧：用 None (np.newaxis) 计算 3 个样本两两欧氏距离矩阵 (3, 3)
diff = X[:, None, :] - X[None, :, :]  # (3, 1, 4) - (1, 3, 4) -> (3, 3, 4)
dist_matrix = np.sqrt(np.sum(diff**2, axis=-1))
assert dist_matrix.shape == (3, 3)
assert np.allclose(np.diag(dist_matrix), 0.0)
```

为了加深理解，下面是一段纯标准库 Python 实现的广播规则判定器，可直接运行验证所有边界情况：

```python
from itertools import zip_longest


def broadcast_shapes(*shapes: tuple[int, ...]) -> tuple[int, ...]:
    """按 NumPy 规则从右向左推导多数组广播后的最终形状。"""
    if not shapes:
        return ()
    result_rev: list[int] = []
    # 将所有 shape 反转（实现从右向左对齐），短的左侧补 1
    for dims in zip_longest(*(reversed(s) for s in shapes), fillvalue=1):
        non_one = {d for d in dims if d != 1}
        if len(non_one) > 1:
            raise ValueError(f"不兼容的广播维度: shapes={shapes}, 冲突维度={dims}")
        result_rev.append(next(iter(non_one)) if non_one else 1)
    return tuple(reversed(result_rev))


assert broadcast_shapes((100, 4), (4,)) == (100, 4)
assert broadcast_shapes((100, 4), (100, 1)) == (100, 4)
assert broadcast_shapes((3, 1, 5), (4, 5)) == (3, 4, 5)
assert broadcast_shapes((3, 1, 4), (1, 3, 4)) == (3, 3, 4)

try:
    broadcast_shapes((100, 4), (100,))
except ValueError as err:
    assert "不兼容" in str(err)
else:
    raise AssertionError("应当抛出不兼容维度错误")
```

---

## `pandas` 核心表格模型：索引、CoW 与缺失值体系

如果说 NumPy 擅长**同质数值矩阵**（所有元素类型一致），那么现实世界的业务报表、日志和实验记录几乎都是**异构表格**（同时包含时间戳、字符串 ID、分类标签、整型计数与浮点金额）。`pandas` 通过两个核心抽象承接这类场景：

- **`Series`**：带行标签（`Index`）的一维同质数组（可理解为“带索引的一列”）；
- **`DataFrame`**：共享同一个行 `Index` 的多列 `Series` 映射集合（底层以块/列形式存放在 NumPy 数组或 PyArrow 数组中）。

### 标签索引 `.loc` vs 整数位置 `.iloc`

访问与修改数据时，**严禁依赖裸方括号 `df[...]` 做复杂行列混选**，始终明确区分两个索引器：

| 索引器 | 定位依据 | 切片区间语义 | 典型写法 |
| :--- | :--- | :--- | :--- |
| **`.loc[row_labels, col_labels]`** | **行/列标签名**或布尔掩码 | **双端闭区间**（包含终点！） | `df.loc["2026-11-01":"2026-11-03", ["city", "revenue"]]` |
| **`.iloc[row_pos, col_pos]`** | **从 0 开始的整数位置** | **左闭右开**（同 Python `list`） | `df.iloc[0:10, 1:3]` |

!!! warning "整数行标签陷阱"
    当 `df` 经过 `filter` 或 `sort_values` 后，行索引可能变成 `[12, 3, 88]`。此时 `df.loc[3]` 取的是**标签为 3** 的那一行（第 2 行），而 `df.iloc[3]` 取的是**第 4 行**（甚至直接越界 `IndexError`）！如果后续只按位置处理，请及时调用 `.reset_index(drop=True)`。

### 严禁链式赋值：现代 pandas 2.x+ Copy-on-Write 演进

在 pandas 工程中，最臭名昭著的坑莫过于**链式赋值（Chained Indexing）**：

```python
import pandas as pd

# 现代 pandas 2.x 强烈建议在入口全局开启 Copy-on-Write（pandas 3.0 起已默认启用）
pd.options.mode.copy_on_write = True

df = pd.DataFrame(
    {
        "station": ["BJ", "SH", "GZ"],
        "temp_c": [12.0, -999.0, 26.5],
        "status": ["ok", "ok", "ok"],
    }
)

# 反模式（严禁！）：链式赋值
# df[df["temp_c"] < -100]["status"] = "invalid"
# 原因：df[cond] 先创建一个独立/写时复制的临时对象，紧接着 ["status"] = ... 修改的是临时对象，
# 原 df 根本不会被修改，在 CoW 下还会抛出 ChainedAssignmentError！

# 正确写法 1：单步 .loc 原地修改
df.loc[df["temp_c"] < -100, "status"] = "invalid"

# 正确写法 2（推荐用于数据管道）：不可变风格 .assign + np.where / .where
cleaned = df.assign(
    temp_c=lambda d: d["temp_c"].mask(d["temp_c"] < -100),
    is_valid=lambda d: d["status"].eq("ok"),
)
assert cleaned.loc[1, "status"] == "invalid"
assert pd.isna(cleaned.loc[1, "temp_c"])
```

**为什么 Copy-on-Write（CoW）是巨大进步？**
在旧版 pandas 中，切出一个子表 `sub = df[["a", "b"]]` 到底是视图还是副本取决于内部块布局，极不稳定。开启 CoW 后规则变得铁板一块：**任何切片、筛选、列选择在逻辑上都表现得像独立副本（写入时才真正延迟拷贝底层缓冲）——既保证零意外副作用，又在只读场景下保持零拷贝性能**。

### 缺失值体系：`np.nan` 的历史包袱 vs `pd.NA` 可空扩展类型

旧版 NumPy 后端的最大痛点之一，是原生整型（`int64`）与布尔型（`bool`）**没有缺失值编码**。一旦一列用户 ID（`int64`）里出现一个空值，pandas 被迫把整列静默升格为 **`float64`**！这不仅让 `10001` 显示成 `10001.0`，还会让超过 2 的 53 次方的 64 位雪花 ID 发生**静默精度截断**（两个不同订单号变成同一个浮点数）。

现代 pandas 2.x 提供了**可空扩展类型（Nullable Extension Dtypes）**及 **PyArrow 后端（`dtype_backend="pyarrow"`）**，使用统一的哨兵 **`pd.NA`**（底层以独立 1-bit 空值位图存储，不污染数值精度）：

| 类型家族 | 缺失值标记 | 整型混入缺失值时 | 比较行为 | 推荐度 |
| :--- | :--- | :--- | :--- | :--- |
| 传统 NumPy 后端（`int64`/`float64`/`object`） | `np.nan` / `None` | **静默升格为 `float64`**（危险） | `np.nan == np.nan` 为 `False` | 仅兼容老代码 |
| pandas 可空扩展类型（`Int64`/`boolean`/`string`） | `pd.NA` | 保持 `Int64`（精度无损） | 三值逻辑：`pd.NA == 1` 返回 `pd.NA` | **推荐** |
| PyArrow 后端（`int64[pyarrow]`/`string[pyarrow]`） | `pd.NA` | 保持 Arrow 整型且内存更省 | 统一 `pd.NA`，与 Polars/DuckDB 零拷贝互通 | **强烈推荐（大表/新项目）** |

```python
import pandas as pd

# 1. 传统 NumPy 后端：一个 None 导致整列整型升格为 float64！
legacy = pd.Series([1001, 1002, None])
assert str(legacy.dtype) == "float64"

# 2. 可空扩展类型（注意大写的 Int64）：精度完整保留
nullable = pd.Series([1001, 1002, None], dtype="Int64")
assert str(nullable.dtype) == "Int64"
assert pd.isna(nullable.iloc[2])

# 3. 读取文件时直接启用 PyArrow 后端，一次性获得可空整型、紧凑字符串与更快读取
# df = pd.read_parquet("orders.parquet", dtype_backend="pyarrow")

# 4. 注意 pd.NA 的三值逻辑：绝不能直接把含 pd.NA 的布尔序列放进 if 判断
mask = nullable.gt(1001)  # [False, True, <NA>]
# 过滤时务必显式填充未知值，例如 fillna(False)
filtered = nullable[mask.fillna(False)]
assert filtered.tolist() == [1002]
```

---

## 表格重塑、分组聚合与安全多表关联

### 宽表（Wide）与长表（Tidy / Long）互转

数据分析与可视化中，**整洁数据（Tidy Data）** 是最核心的组织原则：**每一列是一个变量，每一行是一条独立观测**。

- **宽表（Wide）**：如“行是日期，列是北京/上海/广州三个站点的气温矩阵”——适合人类肉眼看交叉报表或矩阵运算；
- **长表（Long / Tidy）**：`(date, station, temp_c)` 三列——适合 `groupby` 分组统计、SQL 窗口查询、数据库入库以及 Seaborn / Plotly 分面绘图。

三把核心重塑工具：
- **`melt`（宽 → 长）**：将多个测量列折叠成 `var_name` + `value_name` 两列；
- **`pivot`（长 → 宽，严格要求索引+列键唯一）**：若存在重复组合会直接报错（安全！）；
- **`pivot_table`（长 → 宽，带聚合函数 `aggfunc`）**：允许重复键并自动聚合（如求均值/总和）。

```python
import pandas as pd

# 宽表：日期 x 站点矩阵
wide = pd.DataFrame(
    {
        "date": ["2026-11-01", "2026-11-02"],
        "BJ": [12.5, 11.0],
        "SH": [18.2, 19.1],
        "GZ": [25.4, 26.0],
    }
)

# 宽 -> 长（Tidy）
long_df = wide.melt(id_vars="date", var_name="station", value_name="temp_c")
assert len(long_df) == 6
assert list(long_df.columns) == ["date", "station", "temp_c"]

# 长 -> 宽（唯一键用 pivot；若有重复键则用 pivot_table 指定 aggfunc）
restored = long_df.pivot(index="date", columns="station", values="temp_c").reset_index()
assert set(["date", "BJ", "SH", "GZ"]).issubset(restored.columns)
```

### `groupby`：Split-Apply-Combine、命名聚合与 `.transform`

`groupby` 遵循经典的 **Split（按分组键切桶）→ Apply（每桶独立计算）→ Combine（拼回结果）** 范式。现代 pandas 工程中最常用的两种 Apply 形态：

1. **`.agg(...)` 命名聚合（折叠行数）**：直接指定输出列名、目标列和聚合函数，一步生成扁平无 MultiIndex 的整洁汇总表；
2. **`.transform(...)` 组内广播（保留原行数）**：把组内聚合结果直接对齐回每一行，计算“单笔订单占该门店总销售额的百分比”或“相对同组均值的偏差”，彻底省去“先 `groupby` 再 `merge` 回原表”的冗余代码。

```python
import pandas as pd

orders = pd.DataFrame(
    {
        "store": ["A", "A", "A", "B", "B"],
        "order_id": [1, 2, 3, 4, 5],
        "amount": [100.0, 300.0, 200.0, 50.0, 150.0],
    }
)

# 1. 命名聚合：每个门店一行，列名干净清晰
summary = orders.groupby("store", as_index=False).agg(
    order_count=("order_id", "count"),
    total_amount=("amount", "sum"),
    avg_amount=("amount", "mean"),
)
assert summary.loc[summary["store"] == "A", "total_amount"].item() == 600.0

# 2. transform：保留原表的 5 行，直接计算每单占所在门店总额的比例
orders = orders.assign(
    store_total=lambda d: d.groupby("store")["amount"].transform("sum"),
    share_in_store=lambda d: d["amount"] / d["store_total"],
)
assert len(orders) == 5
assert abs(orders.loc[orders["order_id"] == 2, "share_in_store"].item() - 0.5) < 1e-9
```

### `merge` 多表关联铁律：用 `validate` 阻断静默笛卡尔积爆炸

在数据管道故障复盘中，**排名第一的静默数据灾难**往往长这样：

你有一张 100 万行的订单事实表 `orders`，需要 `left join` 一张商品维表 `products` 来补齐类目名称。某天上游维表因为数据同步 Bug，某个热门 `sku_id` 出现了 2 条重复记录。如果你只写了 `orders.merge(products, on="sku_id", how="left")`：
- 代码**不会报任何错**；
- 该热门商品的 20 万条订单会被静默复制成 **40 万条**；
- 财务大盘的总 GMV 凭空暴涨，直到老板发现报表对不上账！

**铁律：任何生产级 `merge` 都必须显式传入 `validate` 参数，并按需搭配 `indicator=True` 审计未匹配率！**

| `validate` 取值 | 契约含义 | 常见业务场景 | 违背时行为 |
| :--- | :--- | :--- | :--- |
| `"one_to_one"` (`"1:1"`) | 左表和右表的关联键均严格唯一 | 主表扩展属性表一对一合并 | 立即抛出 `MergeError` |
| `"many_to_one"` (`"m:1"`) | **右表关联键必须唯一**（左表可重复） | 事实表左连接维表（最常用！） | 右表出现重复键立即熔断报错 |
| `"one_to_many"` (`"1:m"`) | 左表关联键必须唯一（右表可重复） | 维表关联明细子表 | 左表出现重复键立即熔断报错 |

```python
import pandas as pd

orders = pd.DataFrame(
    {
        "order_id": [101, 102, 103],
        "sku_id": ["SKU-1", "SKU-1", "SKU-9"],
        "amount": [120.0, 80.0, 50.0],
    }
)

# 含脏重复键的维表（SKU-1 重复出现 2 次）
dirty_products = pd.DataFrame(
    {
        "sku_id": ["SKU-1", "SKU-1", "SKU-2"],
        "category": ["Books", "Books_v2", "Tech"],
    }
)

# 1. 加上 validate="many_to_one" 后，重复键立刻被拦截，绝不悄悄翻倍销售额！
try:
    orders.merge(dirty_products, on="sku_id", how="left", validate="many_to_one")
except pd.errors.MergeError:
    pass  # 预期捕获并告警

# 2. 先去重维表（显式声明保留策略），再带 validate + indicator 执行安全关联
clean_products = dirty_products.drop_duplicates(subset=["sku_id"], keep="last")
enriched = orders.merge(
    clean_products,
    on="sku_id",
    how="left",
    validate="many_to_one",
    indicator="_merge_status",
)

# 3. 关联后强断言：左连接绝不能改变事实表行数，并检查未匹配键
assert len(enriched) == len(orders)
unmatched = enriched.loc[enriched["_merge_status"] == "left_only", "sku_id"].tolist()
assert unmatched == ["SKU-9"]
```

!!! tip "何时留在 NumPy/pandas，何时转向 Polars / DuckDB？"
    - **留在 NumPy**：稠密多维张量、线性代数、信号处理、科学仿真及作为 SciPy / scikit-learn / PyTorch 的底层接口。
    - **留在 pandas**：中小规模交互探索（百万行以内）、强依赖 statsmodels / scikit-learn 旧接口的存量 Notebook。
    - **果断转向 Polars / DuckDB**：单表超数百万行、宽表 Parquet 列裁剪、多核并行 ETL 或需要复杂窗口/时序 SQL——下一篇我们将正式进入 [Polars 表达式与惰性查询引擎](02-polars-lazy-queries.md)。

---

## 练习与实战

### 练习 1：用步长（`strides`）推导零拷贝视图与广播内存开销

设有一个连续的 `float64`（每元素 8 字节）三维数组 `A`，形状为 `(4, 3, 5)`（行优先 C-order）。请回答：
1. `A.strides` 是多少字节？
2. 切片 `V = A[:, 1:, ::2]` 是否拷贝数据？它的 `shape` 与 `strides` 分别是多少？
3. 若计算 `A - A.mean(axis=(0, 2), keepdims=True)`，减数张量的形状是什么？参与广播时是否需要分配一个 `(4, 3, 5)` 的临时副本给减数？

??? success "点击查看答案与解析"

    1. **原数组 `A` 的步长**：
       - 最后一维（`axis=2`，长度 5）：步长为 `8` 字节；
       - 中间维（`axis=1`，长度 3）：跨过 5 个元素，`5 * 8 = 40` 字节；
       - 最外维（`axis=0`，长度 4）：跨过 `3 * 5 = 15` 个元素，`15 * 8 = 120` 字节；
       - 因此 `A.strides == (120, 40, 8)`。
    2. **切片 `V = A[:, 1:, ::2]`**：
       - 属于基础切片，**零拷贝 View**（与 `A` 共享底层内存，只是数据起始指针向右偏移 `1 * 40 = 40` 字节）；
       - `V.shape == (4, 2, 3)`（`axis=1` 从索引 1 起剩 2 个；`axis=2` 步长 2 取索引 `0, 2, 4` 共 3 个）；
       - `V.strides == (120, 40, 16)`（`axis=2` 步幅变为 2，故字节步长翻倍为 `2 * 8 = 16`）。
    3. **广播减法**：
       - `A.mean(axis=(0, 2), keepdims=True)` 折叠第 0 维和第 2 维，形状为 `(1, 3, 1)`，仅占 `3 * 8 = 24` 字节；
       - 广播时 NumPy 通过把长度为 1 的两个维度步长设为 `0`（虚拟步长 `(0, 8, 0)`）直接迭代参与减法，**不需要**为减数分配 `(4, 3, 5)` 的副本（只有最终输出结果数组需要分配 `(4, 3, 5)`）。

    用纯标准库 Python 验证三维 C-order 步长与切片元数据计算逻辑：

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
        """返回 (起始字节偏移, 新 shape, 新 strides)。"""
        byte_offset = 0
        new_shape: list[int] = []
        new_strides: list[int] = []
        for dim_len, stride, sl in zip(shape, strides, slices, strict=True):
            start, stop, step = sl.indices(dim_len)
            count = len(range(start, stop, step))
            byte_offset += start * stride
            new_shape.append(count)
            new_strides.append(stride * step)
        return byte_offset, tuple(new_shape), tuple(new_strides)


    base_strides = compute_c_strides((4, 3, 5), itemsize=8)
    assert base_strides == (120, 40, 8)

    offset, v_shape, v_strides = slice_metadata(
        (4, 3, 5),
        base_strides,
        (slice(None), slice(1, None), slice(None, None, 2)),
    )
    assert offset == 40
    assert v_shape == (4, 2, 3)
    assert v_strides == (120, 40, 16)
    ```

### 练习 2：重构充满反模式的 pandas 数据清洗代码

下面是一段在评审中经常遇到的隐患代码，请指出其中隐藏的 **4 个工程缺陷**，并用现代 pandas 2.x 风格重构：

```python
# 隐患代码（切勿照搬）
import pandas as pd


def legacy_process(df: pd.DataFrame) -> pd.DataFrame:
    # 目标：过滤有效记录、修复异常负价、按门店算单笔占比
    sub = df[df["status"] == "paid"]
    sub[sub["price"] < 0]["price"] = 0.0
    totals = sub.groupby("store")["price"].sum().reset_index()
    totals.columns = ["store", "store_total"]
    merged = sub.merge(totals, on="store", how="left")
    merged["ratio"] = merged["price"] / merged["store_total"]
    return merged
```

??? success "点击查看答案与解析"

    **原代码的 4 个核心工程缺陷**：

    1. **链式赋值 Bug**：`sub[sub["price"] < 0]["price"] = 0.0` 在 CoW 下会报错或静默写入临时副本，原 `sub` 的负价根本没有被修正。
    2. **多余的 `groupby` + `merge` 往返**：求组内汇总再拼回原表可以直接用 `groupby("store")["price"].transform("sum")` 一步完成，更简洁且避免二次哈希连接开销。
    3. **缺失 `validate` 契约保护**：即便要做 `merge`，未传 `validate="many_to_one"` 缺乏防膨胀兜底。
    4. **除零风险与隐式原地修改**：若某门店修正负价后 `store_total == 0.0`，`price / store_total` 会产生 `NaN` 或 `inf`；且直接改写切片对象容易污染上游。

    **现代 pandas 2.x 不可变风格重构**：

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

### 练习 3：手写带 `validate` 门禁的安全左连接工具（纯 Python 可运行）

为了彻底理解 `pandas.merge(..., validate="many_to_one", indicator=True)` 在底层如何防御笛卡尔积爆炸，请用纯标准库 Python 实现一个 `safe_left_join(left, right, key, *, validate="many_to_one")` 函数：
- 当 `validate="many_to_one"` 且右表 `key` 出现重复时，立即抛出 `ValueError` 并报告重复键值；
- 当 `validate="one_to_one"` 且左表或右表任意一侧 `key` 重复时，抛出 `ValueError`；
- 返回合并后的行列表以及审计摘要（总行数、匹配行数、未匹配行数），并用断言验证“脏维表拦截”与“干净维表行数守恒”。

??? success "点击查看答案与解析"

    在生产数据管道里，把连接基数契约（1:1 / m:1）与行数守恒检查封装成统一入口，能把最隐蔽的静默重复膨胀消灭在摇篮里：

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
            raise ValueError(f"右表键 {key!r} 存在重复，拒绝笛卡尔积膨胀: {right_dups}")

        if validate == "one_to_one":
            left_dups = _find_duplicates(left, key)
            if left_dups:
                raise ValueError(f"左表键 {key!r} 违反 one_to_one 约束: {left_dups}")

        right_index = {row[key]: row for row in right}
        right_cols = [c for c in (right[0].keys() if right else []) if c != key]

        joined: list[dict[str, Any]] = []
        matched = 0
        for lrow in left:
            k = lrow[key]
            rrow = right_index.get(k)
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
        assert audit["joined_rows"] == audit["left_rows"]  # 行数守恒不变量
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

    # 1. 脏维表必须被熔断拦截
    try:
        safe_left_join(orders, dirty_dim, key="sku", validate="many_to_one")
    except ValueError as err:
        assert "拒绝笛卡尔积膨胀" in str(err)
    else:
        raise AssertionError("脏维表未被拦截")

    # 2. 清洗去重后：行数严格守恒（3 行 -> 3 行），且精准审计出 1 条未匹配
    clean_dim = [{"sku": "A", "category": "Book"}]
    result, audit = safe_left_join(orders, clean_dim, key="sku", validate="many_to_one")
    assert audit == {"left_rows": 3, "joined_rows": 3, "matched_rows": 2, "unmatched_rows": 1}
    assert sum(r["amount"] for r in result) == 350
    assert result[2]["category"] is None and result[2]["_merge"] == "left_only"
    ```
