# 序列与切片

本文系统介绍 Python 内置序列类型的通用操作、`seq[start:stop:step]` 切片求值规则、步长与负向切片边界、可变序列的切片赋值与删除、浅拷贝语义以及 `slice` 对象和迭代器切片用法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 通用序列操作

Python 内置的常见序列类型包括 `list`、`tuple`、`str`、`bytes`、`bytearray` 和 `range`。它们都按整数下标有序排列元素，支持一套统一的通用操作：

| 操作 | 写法 | 说明 |
| --- | --- | --- |
| 索引 | `seq[i]` | 正索引从 `0` 开始，负索引 `-1` 指向末尾；越界抛 `IndexError` |
| 切片 | `seq[start:stop:step]` | 提取子序列，返回与原序列相同的类型；越界自动截断 |
| 长度 | `len(seq)` | 返回元素个数 |
| 成员测试 | `x in seq` / `x not in seq` | 线性扫描（`range` 的整数成员检查为 `O(1)`） |
| 拼接与重复 | `s1 + s2` / `seq * n` | `range` 不支持 `+` 与 `*` |
| 查找与计数 | `seq.index(x)` / `seq.count(x)` | 返回首次出现下标或出现次数 |

按照能否原地修改，序列分为**可变序列**（`list`、`bytearray`）与**不可变序列**（`tuple`、`str`、`bytes`、`range`）。所有序列都支持切片读取，只有可变序列支持通过切片赋值和删除。

## 切片基础：`start:stop:step`

切片语法 `seq[start:stop:step]` 的三个参数依次控制起始位置、停止位置和步长。区间遵循**左闭右开**：包含 `start`，不包含 `stop`。

```python
daily_requests = [120, 200, 260, 0, 180, 320, 220]
print(daily_requests[:3])     # 前 3 项（索引 0, 1, 2）
print(daily_requests[1:4])    # 索引 1, 2, 3
print(daily_requests[-3:])    # 最后 3 项
print(daily_requests[5:30])   # 终点越界时截断到末尾，不报错
```

输出：

```text
[120, 200, 260]
[200, 260, 0]
[180, 320, 220]
[320, 220]
```

理解左闭右开区间的直观方式是把下标想象成**画在元素之间的刻度线**：`daily_requests[1:4]` 表示从第 1 个元素之后切开，到第 4 个元素之后结束。因此对任意分界点 `k`，`seq[:k] + seq[k:]` 恰好完整拼回原序列（无遗漏、无重复），且正常范围内子序列长度等于 `stop - start`。

与单个索引不同，切片能容忍越界边界：直接访问 `daily_requests[30]` 会触发 `IndexError`，而 `daily_requests[5:30]` 取到末尾即可，`daily_requests[30:40]` 则安静地返回空列表 `[]`。

切片返回值保持原序列类型：`str` 切得 `str`，`tuple` 切得 `tuple`，`range` 切得新的 `range`：

```python
print("Python"[1:4])
print((10, 20, 30, 40)[1:3])
print(range(0, 10)[2:8:2])
```

输出：

```text
yth
(20, 30)
range(2, 8, 2)
```

## 步长、方向与负向切片边界

第三个参数 `step` 决定每次移动的距离与方向：

```python
nums = [12, 20, 26, 0, 18, 32, 22]
print(nums[::2])    # 从头到尾每隔 1 项取 1 次
print(nums[::-1])   # 反向复制整个列表
```

输出：

```text
[12, 26, 18, 22]
[22, 32, 18, 0, 26, 20, 12]
```

省略 `start` 或 `stop` 时的默认值取决于 `step` 的正负号：

- `step > 0`（默认 `1`）：从左向右扫描，`start` 默认为 `0`，`stop` 默认为 `len(seq)`；
- `step < 0`：从右向左扫描，`start` 默认为 `len(seq) - 1`，`stop` 默认停在索引 `0` 之前；
- `step == 0`：没有前进方向，直接抛出 `ValueError: slice step cannot be zero`。

以下例子集中展示了方向与边界配合时最容易看错的情况（以 `nums = [12, 20, 26, 0, 18, 32, 22]` 为例，长度为 `7`）：

| 表达式 | 实际访问的下标 | 结果 | 说明 |
| --- | --- | --- | --- |
| `nums[1:6:2]` | `1, 3, 5` | `[20, 0, 32]` | 正向间隔采样 |
| `nums[5:1:-2]` | `5, 3` | `[32, 0]` | 反向采样，不含 `stop=1` |
| `nums[5:1]` | 无 | `[]` | 默认正向，起点 `5` 已越过终点 `1` |
| `nums[2::-1]` | `2, 1, 0` | `[26, 20, 12]` | 省略 `stop`，反向走到开头并包含索引 `0` |
| `nums[2:-1:-1]` | 无 | `[]` | 显式 `-1` 会被折算为索引 `6`，反向起点 `2` 已在 `6` 左侧 |

特别注意最后两行的差异：反向切片想包含索引 `0`，必须把 `stop` 留空（或写 `None`），写成 `-1` 会被解析成末尾下标 `len(seq) - 1`，而不是“索引 0 的左边”。

### 取“最后 `n` 项”时的 `n = 0` 边界

在实现“查看最近 `n` 条记录”等功能时，直接写 `records[-n:]` 隐藏了一个边界错误：在整数算术中 `-0` 等于 `0`，因此当 `n == 0` 时，`records[-n:]` 会变成 `records[0:]`，返回**全部记录**而不是空列表：

```python
records = [12, 20, 26]
for n in (2, 0, 10):
    buggy = records[-n:]
    safe = records[-n:] if n > 0 else []
    print(f"n={n}: buggy={buggy}, safe={safe}")
```

输出：

```text
n=2: buggy=[20, 26], safe=[20, 26]
n=0: buggy=[12, 20, 26], safe=[]
n=10: buggy=[12, 20, 26], safe=[12, 20, 26]
```

编写与参数 `n` 相关的末尾切片时，务必单独处理 `n <= 0` 的情况。

## 可变序列的切片赋值与删除

列表等可变序列允许把切片放在赋值号左侧或 `del` 语句后，一次性替换、插入或删除多个位置：

```python
scores = [12, 20, 26, 0, 18]
backup = scores[:]          # 创建外层副本

scores[1:3] = [46]          # 连续切片替换为不同长度的序列
print("替换后:", scores)

scores[1:1] = [15, 16]      # 空切片赋值实现原地插入
print("插入后:", scores)

scores[::2] = [10, 20, 30]  # 扩展切片（步长 != 1）替换，两侧长度必须一致
print("隔项替换:", scores)

del scores[-2:]             # 删除末尾两项
print("删除后:", scores, "原副本:", backup)
```

输出：

```text
替换后: [12, 46, 0, 18]
插入后: [12, 15, 16, 46, 0, 18]
隔项替换: [10, 15, 20, 46, 30, 18]
删除后: [10, 15, 20, 46] 原副本: [12, 20, 26, 0, 18]
```

规则要点：

- **连续切片赋值**（未指定步长或步长为 `1`）：右侧可以是任意长度的可迭代对象，列表会自动伸缩。利用 `items[:] = []` 可以在原地清空列表并保留原有对象引用（等价于 `items.clear()`），而 `items = []` 只是让变量指向一个全新的空列表。
- **扩展切片赋值**（步长不为 `1`）：右侧元素个数必须与被选中的位置数量完全相等，否则抛出 `ValueError`。
- **删除切片**：`del items[start:stop:step]` 支持连续删除和隔项删除。
- 不可变序列（`str`、`tuple`、`bytes`）不支持切片赋值或删除，会抛出 `TypeError`。

## 切片复制与浅拷贝

对列表执行全切片 `backup = scores[:]`（等价于 `scores.copy()`）会创建一个新的外层列表对象；如果元素是数字、字符串等不可变对象，修改其中一个列表不会影响另一个。

但切片只做**浅拷贝**：当列表中嵌套了列表或字典等可变对象时，两份外层列表仍共享同一个内层对象引用：

```python
matrix = [[1, 2], [3, 4]]
copied = matrix[:]
copied[0].append(99)
print("matrix:", matrix)
print("copied:", copied)
```

输出：

```text
matrix: [[1, 2, 99], [3, 4]]
copied: [[1, 2, 99], [3, 4]]
```

需要彻底隔离嵌套可变对象时，应使用 `copy.deepcopy()`；对象引用与拷贝机制的完整说明见[进阶导读](../01-language/reading-guide.md)与[名字绑定、可变性与拷贝](../01-language/01-basics-and-object-model.md)。

对于 `tuple`、`str`、`bytes` 等不可变序列，`s[:] is s` 在 CPython 中通常返回原对象本身，不会产生额外内存拷贝。

## `slice` 对象与迭代器切片

### 命名 `slice` 与 `indices()`

在 Python 底层，写法 `seq[start:stop:step]` 会被解释器包装成一个 `slice(start, stop, step)` 对象传给 `__getitem__`。手动创建具名 `slice` 对象可以让固定宽度文本解析更具可读性，避免满屏魔数：

```python
DATE = slice(0, 10)
LEVEL = slice(11, 16)
MESSAGE = slice(17, None)

log_line = "2026-04-15 ERROR Connection reset by peer"
print(log_line[DATE], "|", log_line[LEVEL], "|", log_line[MESSAGE])
```

输出：

```text
2026-04-15 | ERROR | Connection reset by peer
```

需要知道某个 `slice` 对象作用在指定长度的序列上究竟对应哪些具体下标时，可以调用 `slice.indices(length)`，它会返回可直接解包给 `range()` 的规范化三元组 `(start, stop, step)`：

```python
letters = "ABCDE"
part = slice(-2, None, -2)
bounds = part.indices(len(letters))
print(bounds)
print(list(range(*bounds)))
print(letters[part])
```

输出：

```text
(3, -1, -2)
[3, 1]
DB
```

这里 `bounds` 返回的 `(3, -1, -2)` 是为 `range(3, -1, -2)` 设计的循环终止边界（`-1` 表示数到 `0` 后停止）；如果把它原样写进切片 `letters[3:-1:-2]`，`-1` 会再次被按负索引折算为 `4`，从而得到空字符串。

### 对迭代器与大文件切片：`itertools.islice()`

生成器、文件对象等迭代器不支持直接下标切片（会报 `TypeError: '...' object is not subscriptable`）。如果只需取大文件的前几行或某个区间，使用 `itertools.islice()` 可以按需消费，避免先把整份数据读成列表：

```python
from itertools import islice

stream = (x * x for x in range(100))
# 取第 2 到第 7 项（左闭右开），步长为 2
print(list(islice(stream, 2, 8, 2)))
```

输出：

```text
[4, 16, 36]
```

注意 `islice` 不支持负数 `start`、`stop` 或 `step`（因为迭代器无法提前获知总长度，也无法倒退）。

## 习题

??? question "习题 1：按固定长度切分序列"

    编写函数 `chunk_text(text: str, size: int) -> list[str]`，把字符串按每 `size` 个字符切分为一组，末尾不足 `size` 个字符也保留；输入空字符串时返回 `[]`。例如 `chunk_text("ABCDEFGHIJ", 4)` 应返回 `['ABCD', 'EFGH', 'IJ']`。

    ??? note "参考解答"

        ```python
        def chunk_text(text: str, size: int) -> list[str]:
            if size <= 0:
                raise ValueError("size 必须为正整数")
            return [text[start:start + size] for start in range(0, len(text), size)]

        print(chunk_text("ABCDEFGHIJ", 4))
        print(chunk_text("", 4))
        ```

        输出：

        ```text
        ['ABCD', 'EFGH', 'IJ']
        []
        ```

        起始位置依次为 `0`、`4`、`8`，最后一段 `text[8:12]` 会利用切片的越界截断特性自然取到末尾的 `"IJ"`；如果按 `len(text) // size` 循环，则会漏掉末尾不足一块的片段。

        在 Python 3.12+ 中，也可以直接借助标准库 `itertools.batched("ABCDEFGHIJ", 4)`（返回字符元组），再用 `"".join` 拼回每段字符串。

??? question "习题 2：排查倒序切片与“最近 N 条”逻辑错误"

    下面两个函数各有边界问题，请找出在什么输入下结果错误，并给出正确实现：

    ```python
    def prefix_reversed(seq, k):
        # 期望返回前 k 个元素的倒序，例如 prefix_reversed("ABCDE", 3) -> "CBA"
        return seq[k - 1:-1:-1]

    def tail_items(seq, n):
        # 期望返回最后 n 个元素，n 为 0 时返回空切片
        return seq[-n:]
    ```

    ??? note "参考解答"

        1. `prefix_reversed("ABCDE", 3)` 实际执行 `"ABCDE"[2:-1:-1]`，其中 `stop=-1` 会被解析为末尾索引 `4`，由于反向移动时起点 `2` 已经在 `4` 左侧，返回空字符串 `""`；此外当 `k == 0` 时 `k - 1` 为 `-1`，又会从末尾开始反向切片。正确做法是先取前 `k` 项再反转，或显式省略 `stop`：

        ```python
        def prefix_reversed(seq, k):
            if k <= 0:
                return seq[:0]
            return seq[:k][::-1]
        ```

        2. `tail_items(seq, 0)` 中 `-0 == 0`，`seq[0:]` 会返回整个序列。正确写法为：

        ```python
        def tail_items(seq, n):
            return seq[-n:] if n > 0 else seq[:0]
        ```

        用 `seq[:0]` 可以保证不论传入 `list`、`tuple` 还是 `str`，返回的空序列都与原输入类型一致。

??? question "习题 3：用切片赋值原地替换区间与浅拷贝排查"

    分析下面代码执行后 `a`、`b` 与 `grid` 的值分别是什么：

    ```python
    a = [10, 20, 30, 40, 50]
    b = a
    a[1:4] = [99]

    grid = [[0, 0], [0, 0]]
    copy_grid = grid[:]
    copy_grid[1] = [1, 1]
    copy_grid[0][0] = 7

    print("a:", a, "b:", b, "a is b:", a is b)
    print("grid:", grid)
    print("copy_grid:", copy_grid)
    ```

    ??? note "参考解答"

        输出：

        ```text
        a: [10, 99, 50] b: [10, 99, 50] a is b: True
        grid: [[7, 0], [0, 0]]
        copy_grid: [[7, 0], [1, 1]]
        ```

        原因：

        - `a[1:4] = [99]` 原地修改列表对象，`b` 指向同一对象，因此 `a` 和 `b` 同步变化且 `a is b` 为 `True`；
        - `copy_grid = grid[:]` 是浅拷贝：给 `copy_grid[1]` 重新绑定新列表 `[1, 1]` 只改动了外层副本，不影响 `grid[1]`；但 `copy_grid[0][0] = 7` 原地修改了共享的内层列表 `grid[0]`，因此 `grid[0]` 也变成 `[7, 0]`。

## 参考资料

- [Python 官方文档：Sequence Types — `list`, `tuple`, `range`](https://docs.python.org/3/library/stdtypes.html#sequence-types-list-tuple-range)
- [Python 官方文档：Built-in Functions — `slice`](https://docs.python.org/3/library/functions.html#slice)
- [Python 官方文档：`itertools` — `islice()` 与 `batched()`](https://docs.python.org/3/library/itertools.html)
- [Python 官方文档：Expressions — Slicings](https://docs.python.org/3/reference/expressions.html#slicings)
