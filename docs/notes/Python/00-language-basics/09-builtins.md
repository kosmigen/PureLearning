# 常用内置函数

本文梳理 Python 日常高频使用的内置函数，涵盖数值聚合、序列配对与遍历、排序筛选、短路逻辑判断、单次迭代器的消耗特点，以及常用的类型检查与对象内省函数。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

内置函数定义在标准库 `builtins` 模块中，解释器启动时自动可用，无需 `import`。使用内置函数时，除了记住功能，更要分清它们的**读取方式**：有些需要消费完整个输入（如 `sum`、`sorted`），有些则按需惰性读取或命中即停（如 `zip`、`any`、`next`）。

## 聚合统计与数值计算

处理一组数值时，几个基础聚合与数学函数覆盖了大部分统计需求：

| 函数 | 作用 | 关键细节 |
| --- | --- | --- |
| `len(s)` | 返回容器元素个数 | 对内置序列、字典、集合均为 `O(1)` |
| `sum(iterable, start=0)` | 累加数值 | 空序列返回 `start`（默认 `0`）；不支持拼接字符串 |
| `min(...)` / `max(...)` | 求最小或最大值 | 空输入会报 `ValueError`，可配 `default=` 与 `key=` |
| `abs(x)` | 返回绝对值或复数的模 | 保持数值类型语义 |
| `round(x, ndigits=None)` | 按指定小数位舍入 | 采用银行家舍入法（四舍六入五成双） |
| `pow(base, exp, mod=None)` | 幂运算或模幂运算 | 三参数 `pow(a, b, m)` 远快于 `(a ** b) % m` |
| `divmod(a, b)` | 同时求商和余数 | 返回 `(a // b, a % b)` |

```python
latencies_ms = [42, 38, 65, 29, 51, 90, 46]

print("总数:", len(latencies_ms))
print("总耗时:", sum(latencies_ms))
if latencies_ms:
    print("最慢:", max(latencies_ms))
    print("最快:", min(latencies_ms))
    print(f"均值: {sum(latencies_ms) / len(latencies_ms):.1f} ms")
```

输出：

```text
总数: 7
总耗时: 361
最慢: 90
最快: 29
均值: 51.6 ms
```

空列表的 `sum([])` 为 `0`，但 `max([])`、`min([])` 会抛出 `ValueError`，除以 `len([])` 则会抛出 `ZeroDivisionError`。因此在统计前先判断 `if latencies_ms:`，或给 `max`/`min` 显式传入 `default`。

### `key`、`default`、布尔计数与 `divmod`

`max` 与 `min` 的 `key` 参数接收一个单参数函数，用来提取比较依据，返回结果仍是**原始元素**。多个元素并列时，返回**最先出现**的那一项：

```python
tasks = [
    ("sync-db", 12),
    ("build-index", 45),
    ("export-csv", 45),
    ("send-mail", 8),
]

print(max(tasks, key=lambda item: item[1]))
print(max([], default=None))
print("超时任务数:", sum(sec >= 30 for _, sec in tasks))
print("总耗时分秒:", divmod(sum(sec for _, sec in tasks), 60))
```

输出：

```text
('build-index', 45)
None
超时任务数: 2
总耗时分秒: (1, 50)
```

- `default=None` 能把“没有数据”与“最大值恰好为 `0`”区分开；
- 布尔类型 `bool` 是 `int` 的子类，`True` 按 `1` 计算、`False` 按 `0` 计算，因此 `sum(条件 for ...)` 是统计满足条件元素个数的惯用写法；
- `divmod(110, 60)` 一次算出 `(1, 50)`，适合时长换算（分秒）、分页计算（整页数与余项）等场景；
- `round` 在恰好处于中点 `.5` 时向最近的**偶数**舍入，因此 `round(2.5)` 为 `2`，`round(3.5)` 为 `4`；需要严格商业四舍五入时应改用标准库 `decimal.Decimal`。
- 拼接字符串不要用 `sum(parts, "")`（Python 直接抛出 `TypeError`），应改用 `"".join(parts)`。

## 序列遍历与并行配对

### `enumerate`：遍历时附带序号

需要在遍历元素的同时拿到序号时，优先用 `enumerate` 替代 `range(len(...))`。`start=1` 可以让展示序号从 1 开始，且不改变列表本身的 0 基索引规则：

```python
stages = ["fetch", "parse", "store"]
for step, name in enumerate(stages, start=1):
    print(f"步骤 {step}: {name}")
```

输出：

```text
步骤 1: fetch
步骤 2: parse
步骤 3: store
```

### `zip`：多列并行配对与 `strict=True`

`zip` 每次从各个可迭代对象中各取一项组成元组。默认情况下，只要**最短**的那一列耗尽就会静默停止；如果业务上要求各列长度必须严格一致，应传入 `strict=True`（Python 3.10+）：

```python
fields = ["host", "port", "timeout"]
values = ["127.0.0.1", 8080]

print(list(zip(fields, values)))

try:
    print(list(zip(fields, values, strict=True)))
except ValueError as error:
    print(f"长度不一致: {error}")
```

输出：

```text
[('host', '127.0.0.1'), ('port', 8080)]
长度不一致: zip() argument 2 is shorter than argument 1
```

`zip` 是惰性迭代器：开启 `strict=True` 后，它只在迭代到长度不匹配的那一步才抛出 `ValueError`，前面已经处理过的元素不会自动撤销。若要在执行任何副作用前确保长度一致，先比较 `len(...)` 或先用 `list(zip(..., strict=True))` 物化校验。

`zip` 还常与解包配合使用：

```python
keys = ["id", "name", "active"]
row = [101, "Alice", True]
record = dict(zip(keys, row, strict=True))
print(record)

pairs = [("a", 1), ("b", 2), ("c", 3)]
letters, nums = zip(*pairs)  # 转置 / 解配对
print(letters, nums)
```

输出：

```text
{'id': 101, 'name': 'Alice', 'active': True}
('a', 'b', 'c') (1, 2, 3)
```

### `range` 与 `reversed`

- `range(start, stop, step)` 是惰性序列，占用 `O(1)` 内存，支持索引、切片、`len()` 和 `O(1)` 的成员判断 `in`；
- `reversed(seq)` 对序列（或实现了 `__reversed__` 的对象）返回反向迭代器，不会复制整个列表。

## 排序、筛选与单元素查找

### `sorted`：返回新列表的稳定排序

`sorted(iterable, *, key=None, reverse=False)` 接收任意可迭代对象，始终返回一个**新列表**，不会修改原容器（而 `list.sort()` 是列表专属的原地排序方法且返回 `None`）。

Python 内置排序采用 Timsort，保证**稳定排序**：排序键相同时保留元素原有的相对顺序。通过返回元组的 `key` 可以实现多字段排序：

```python
users = [
    {"name": "Chen", "dept": "infra", "score": 88},
    {"name": "Ada", "dept": "core", "score": 95},
    {"name": "Bo", "dept": "core", "score": 88},
]

# 按分数降序、姓名升序排列
ranked = sorted(users, key=lambda u: (-u["score"], u["name"]))
for user in ranked:
    print(user["name"], user["score"])
```

输出：

```text
Ada 95
Bo 88
Chen 88
```

### `map`、`filter` 与 `next`

`map(func, *iterables)` 与 `filter(func, iterable)` 都返回惰性迭代器：

- 当转换或过滤逻辑只需要直接传入现成函数名时（例如 `map(str.strip, lines)`、`filter(None, items)` 去掉假值），写法简洁高效；
- 当需要写 `lambda` 时，通常改用[推导式或生成器表达式](06-comprehensions.md)可读性更好。

查找第一个满足条件的元素时，`next(生成器表达式, 默认值)` 会在命中后立刻停止，不必构造整个结果列表：

```python
raw_lines = ["  alpha ", "", " beta\n", "  "]
cleaned = list(filter(None, map(str.strip, raw_lines)))
print(cleaned)

ports = [80, 443, 8080, 9000]
first_high = next((p for p in ports if p > 1000), None)
first_huge = next((p for p in ports if p > 65535), None)
print(first_high, first_huge)
```

输出：

```text
['alpha', 'beta']
8080 None
```

如果不给 `next` 提供第二个参数，迭代器耗尽时会抛出 `StopIteration`。

## 短路判断与单次迭代器的消耗

### `any` 与 `all` 的短路与空输入语义

- `any(iterable)`：只要遇到第一个真值就立刻返回 `True`，全为假（或为空）时返回 `False`；
- `all(iterable)`：只要遇到第一个假值就立刻返回 `False`，全为真（或为空）时返回 `True`。

```python
samples = [[50, 80], [80, 95], [40], []]
for scores in samples:
    has_pass = any(s >= 60 for s in scores)
    all_pass = all(s >= 60 for s in scores)
    print(f"{str(scores):10s} any={has_pass!s:5s} all={all_pass}")
```

输出：

```text
[50, 80]   any=True  all=False
[80, 95]   any=True  all=True
[40]       any=False all=False
[]         any=False all=True
```

空集合里找不到反例，因此 `all([])` 在逻辑上为 `True`（空真，vacuous truth）。如果业务规则是“至少有一条记录，且全部达标”，必须同时检查非空或数量，例如 `bool(scores) and all(s >= 60 for s in scores)`。

### 单次迭代器的部分消耗

列表和元组可以反复遍历，但 `iter(...)`、生成器表达式、`zip`、`map`、`filter` 和文件对象都是**单次迭代器**。把单次迭代器交给短路函数后，停在半路的迭代器会继续保留剩余部分：

```python
stream = iter([0, 3, 0, 5])
print("是否有真值:", any(stream))  # 读到 3 即停止，0 和 3 已被消费
print("剩余元素:", list(stream))   # 只剩下 [0, 5]
print("再次读取:", list(stream))   # 已耗尽，得到 []
```

输出：

```text
是否有真值: True
剩余元素: [0, 5]
再次读取: []
```

当一个迭代器既要做存在性判断又要后续聚合时，先转成列表或元组保存，避免第二轮读到空数据。关于迭代器协议的底层机制，见[迭代器、生成器与上下文管理](../01-language/07-iterators-and-context.md)。

## 类型检查、对象内省与表示转换

除了数据处理，日常调试和通用代码里还常用到以下几组内置函数：

| 分类 | 常用函数 | 说明 |
| --- | --- | --- |
| 类型与可调用判断 | `isinstance`、`issubclass`、`type`、`callable` | 判断对象类型、继承关系或是否可调用 |
| 属性访问与探索 | `getattr`、`setattr`、`hasattr`、`delattr`、`dir`、`vars`、`help` | 动态读写属性、查看可用成员与文档 |
| 对象标识与哈希 | `id`、`hash` | 获取对象唯一标识（CPython 中为内存地址）与哈希值 |
| 字符与进制转换 | `ord`、`chr`、`bin`、`oct`、`hex` | 字符与 Unicode 码点互转、整数转二进制/八进制/十六进制字符串 |
| 字符串表示 | `str`、`repr`、`ascii`、`format` | 面向用户的字符串、面向调试的表示与格式化 |

类型检查优先使用 `isinstance`（支持继承关系及 `int | float` 联合写法），只在确实需要排除子类时才用 `type(x) is ...`：

```python
print(isinstance(3.14, int | float))
print(isinstance(True, int), type(True) is int)  # bool 是 int 的子类
print(callable(len), callable(42))
print(ord("A"), chr(65), hex(255))
print(getattr("hello", "upper")())
print(getattr("hello", "missing", "fallback"))
```

输出：

```text
True
True False
True False
65 A 0xff
HELLO
fallback
```

由于内置函数都位于作用域链的最外层，给变量起名时应避开 `sum`、`max`、`min`、`list`、`dict`、`id`、`type`、`next` 等常用内置名字；具体遮蔽影响见[变量作用域](08-scope.md)。

## 习题

??? question "习题 1：严格校验长度并查找首个不及格记录"

    编写函数 `first_failure(names, scores)`：

    - `names` 与 `scores` 分别是学生姓名和成绩序列；
    - 返回第一个成绩低于 `60` 的学生姓名，全部及格时返回 `None`；
    - 如果两列长度不等，必须抛出 `ValueError`——即使第一项就已经不及格也必须发现长度错误。

    ??? note "参考解答"

        ```python
        def first_failure(names, scores):
            rows = list(zip(names, scores, strict=True))
            return next((name for name, score in rows if score < 60), None)


        print(first_failure(["甲", "乙"], [50, 70]))
        print(first_failure(["甲", "乙"], [60, 85]))

        try:
            first_failure(["甲", "乙"], [50])
        except ValueError as error:
            print("捕获异常:", error)
        ```

        输出：

        ```text
        甲
        None
        捕获异常: zip() argument 2 is shorter than argument 1
        ```

        如果直接把惰性的 `zip(names, scores, strict=True)` 交给 `next(...)`，第一项 `("甲", 50)` 命中就会立刻返回，永远不会迭代到末尾从而漏掉长度不一致错误。先用 `list(...)` 完整消费（或对序列先比较 `len`）即可在查找前完成校验。

??? question "习题 2：多条件排序与安全取最值"

    给定商品列表 `products = [("pen", 12, 50), ("book", 45, 20), ("cup", 12, 80)]`（每项为 `(名称, 单价, 销量)`）：

    1. 使用 `sorted` 按“单价升序、销量降序”排列；
    2. 使用 `max` 找出销售额（单价 × 销量）最高的商品名称，当传入空列表时安全返回 `None`。

    ??? note "参考解答"

        ```python
        products = [
            ("pen", 12, 50),
            ("book", 45, 20),
            ("cup", 12, 80),
        ]

        ordered = sorted(products, key=lambda p: (p[1], -p[2]))
        print("排序结果:", ordered)


        def best_seller(items):
            top = max(items, key=lambda p: p[1] * p[2], default=None)
            return None if top is None else top[0]


        print("最高销售额:", best_seller(products))
        print("空列表:", best_seller([]))
        ```

        输出：

        ```text
        排序结果: [('cup', 12, 80), ('pen', 12, 50), ('book', 45, 20)]
        最高销售额: cup
        空列表: None
        ```

        `cup` 销售额为 `960`，高于 `book` 的 `900` 和 `pen` 的 `600`。通过 `default=None` 避免空列表触发 `ValueError`。

??? question "习题 3：排查单次迭代器与空输入 `all` 陷阱"

    下面函数想判断“所有数字都为正数，并且返回它们的总和；不满足时返回 `None`”。找出它在传入生成器 `(x for x in [2, 4, 6])` 和空列表 `[]` 时的两个缺陷并修复：

    ```python
    def positive_sum(numbers):
        if all(n > 0 for n in numbers):
            return sum(numbers)
        return None
    ```

    ??? note "参考解答"

        缺陷分析：

        1. 传入单次迭代器 `(x for x in [2, 4, 6])` 时，`all(...)` 会先消耗完整个生成器，随后的 `sum(numbers)` 读到的是空迭代器，错误返回 `0` 而不是 `12`；
        2. 传入空列表 `[]` 时，`all([])` 为 `True`，会返回 `0` 而不是 `None`（若业务要求至少存在一个正数）。

        修复代码（先转为元组或列表一次物化，并检查非空）：

        ```python
        def positive_sum(numbers):
            values = tuple(numbers)
            if not values or not all(n > 0 for n in values):
                return None
            return sum(values)


        print(positive_sum(x for x in [2, 4, 6]))
        print(positive_sum([2, -1, 6]))
        print(positive_sum([]))
        ```

        输出：

        ```text
        12
        None
        None
        ```

## 参考资料

- [Python 标准库文档：Built-in Functions](https://docs.python.org/3/library/functions.html)
- [Python 官方指南：Sorting Techniques](https://docs.python.org/3/howto/sorting.html)
- [PEP 618 – Add Optional Length-Checking To zip](https://peps.python.org/pep-0618/)
- [Python 标准库文档：builtins](https://docs.python.org/3/library/builtins.html)
