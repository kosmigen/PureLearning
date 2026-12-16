# 解包与多重赋值

本文系统介绍 Python 的可迭代对象解包、多重赋值的求值顺序、循环解包、带星号的扩展解包（PEP 3132）、嵌套结构解包、字典解包陷阱，以及字面量与函数调用中 `*` / `**` 展开的用法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

解包（unpacking）把数据的结构直接写在赋值号左侧，让每个位置拥有可读的名字，避免反复查阅 `record[0]`、`record[1]` 代表什么字段，同时在数据列数不符时第一时间暴露错误。

## 基本解包与求值顺序

### 任意可迭代对象都支持解包

解包不局限于元组和列表，字符串、`range`、生成器等任何可迭代对象都可以按顺序拆给左侧变量：

```python
record = ("2026-04-15", "api-gateway", 42)
day, service, latency_ms = record
print(f"{day} {service} 耗时 {latency_ms} ms")

c1, c2, c3 = "RGB"
x, y, z = range(10, 40, 10)
print(c1, c2, c3, "|", x, y, z)
```

输出：

```text
2026-04-15 api-gateway 耗时 42 ms
R G B | 10 20 30
```

普通解包要求左右两侧的元素数量严格相等。右侧过多或过少都会立刻抛出 `ValueError`（`too many values to unpack` 或 `not enough values to unpack`）。

如果右侧明确只有一个元素，想在取值的同时断言长度为 `1`，可以用单元素元组解包（决定元组语法的是逗号，而非圆括号）：

```python
(only_item,) = ["singleton"]
print(only_item)
```

输出：

```text
singleton
```

### 先完整计算右侧，再从左到右绑定

多重赋值会先把等号右边的所有表达式全部求值完毕，再按顺序赋给左边的目标。这个规则让变量交换与递推更新都不需要临时变量：

```python
first, last = 20, 12
first, last = last, first
print("交换后:", first, last)

# 递推计算斐波那契数列前 6 项
a, b = 0, 1
fibs = []
for _ in range(6):
    fibs.append(a)
    a, b = b, a + b
print("斐波那契:", fibs)
```

输出：

```text
交换后: 12 20
斐波那契: [0, 1, 1, 2, 3, 5]
```

如果把 `first, last = last, first` 拆成 `first = last` 和 `last = first` 两行，第二行读到的已经是覆盖后的 `first`，交换会失败。

同时要区分**多重赋值**与**链式赋值**：`x, y = [], []` 创建了两个独立的空列表，而 `x = y = []` 会让 `x` 和 `y` 绑定到同一个列表对象，修改其中一个会影响另一个：

```python
x = y = []
x.append(1)
print("链式赋值:", x, y, x is y)

p, q = [], []
p.append(1)
print("多重赋值:", p, q, p is q)
```

输出：

```text
链式赋值: [1] [1] True
多重赋值: [1] [] False
```

## 在循环中解包

`for` 循环天然支持在循环变量位置直接解包，配合 `dict.items()`、`enumerate()` 与 `zip()` 使用频率极高：

```python
orders = [("keyboard", 2), ("mouse", 3), ("keyboard", 1)]
totals: dict[str, int] = {}
for item, qty in orders:
    totals[item] = totals.get(item, 0) + qty

for item, qty in totals.items():
    print(item, qty)
```

输出：

```text
keyboard 3
mouse 3
```

并行遍历两个长度应当一致的序列时，建议使用 Python 3.10+ 引入的 `zip(..., strict=True)`。这样一旦两端长度不匹配会立即抛出 `ValueError`，不会静默截断多出的尾部元素：

```python
names = ["Alice", "Bob", "Chen"]
scores = [92, 85, 96]

for rank, (name, score) in enumerate(zip(names, scores, strict=True), start=1):
    print(f"#{rank} {name}: {score}")
```

输出：

```text
#1 Alice: 92
#2 Bob: 85
#3 Chen: 96
```

## 带星号的扩展解包（PEP 3132）

当记录长度不固定（例如首项是名称、末项是耗时、中间有任意数量的标签）时，可以在左侧目标中用单个 `*变量` 收集余下的所有元素：

```python
rows = [
    ("billing", "prod", "v2", 85),
    ("auth", 42),
]

for service, *tags, latency in rows:
    print(service, tags, latency)
```

输出：

```text
billing ['prod', 'v2'] 85
auth [] 42
```

扩展解包的规则非常明确：

- 带星号的目标**始终得到一个 `list`**，即使右侧是元组、字符串，或者余下元素为 0 个（此时得到空列表 `[]`）；
- 其余非星号目标每个必须至少分到一项，因此上例的每条记录至少要有 2 个元素，否则抛 `ValueError`；
- 同一层赋值目标中**最多只能出现一个**带星号的变量，否则解释器无法确定中间元素如何切分，直接报 `SyntaxError`；
- 只需丢弃某项或余下多项时，社区惯例用 `_` 或 `*_` 占位（例如 `head, *_ = record`）。

不过在处理固定格式的导入文件或协议报文时，不要随意在末尾加 `*_`。如果上游意外多出一列，普通解包抛出的 `ValueError` 正好能第一时间暴露字段错位，加上 `*_` 反而会把错误掩盖掉。

## 嵌套解包与字典解包陷阱

### 按层级拆开嵌套记录

只要左侧结构与右侧数据的嵌套形状一致，就可以一次把多层结构全部拆开：

```python
day, (host, latency) = ("2026-04-15", ("api-1", 42))
print(day, host, latency)

records = [("A", (3, 8)), ("B", (2, 5))]
for index, (code, (count, price)) in enumerate(records, start=1):
    print(index, code, count * price)
```

输出：

```text
2026-04-15 api-1 42
1 A 24
2 B 10
```

第一轮 `enumerate` 交出 `(1, ("A", (3, 8)))`：最外层拆成序号与记录，记录拆成编号和明细元组，内层再拆成数量和单价。嵌套超过两三层时可读性会迅速下降，此时改用分步解包或具名数据类更易维护。

### 字典直接解包交出的是键

对字典迭代默认产出的是**键**，而不是值或键值对。直接解包字典往往不会报错，却会拿到意料之外的字符串键名：

```python
item = {"title": "机械键盘", "price": 399}
a, b = item
print("直接解包字典:", a, b)
print("按键读取:", item["title"], item["price"])
```

输出：

```text
直接解包字典: title price
按键读取: 机械键盘 399
```

读取特定字段时应明确使用 `item["key"]` 或 `item.get("key")`，遍历全部条目时则使用 `item.items()`（更多字典用法见[容器常用操作](04-containers.md)）。

## 两个方向的 `*` 与 `**`：收集与展开

星号出现在不同位置时方向恰好相反：

| 出现位置 | 语法示例 | 方向与作用 |
| --- | --- | --- |
| 赋值目标左侧 | `first, *rest = seq` | **收集**：把多项收进一个新列表 |
| 序列/集合字面量右侧 | `[0, *a, *b, 9]`、`(*seq,)` | **展开**：把可迭代对象的元素平铺进新容器（PEP 448） |
| 字典字面量右侧 | `{**defaults, **override}` | **展开**：把映射的键值对合并进新字典，后者覆盖前者 |
| 函数调用实参 | `func(*args, **kwargs)` | **展开**：按位置参数和关键字参数传入函数 |

在容器字面量与函数调用中展开的示例：

```python
head = [12, 8]
merged_list = [0, *head, 20]
merged_tuple = (*head, 99)

defaults = {"timeout": 5, "retries": 2}
override = {"retries": 4, "verify": True}
config = {**defaults, **override}

def connect(host: str, port: int, *, timeout: int = 5) -> str:
    return f"{host}:{port} (timeout={timeout}s)"

endpoint = ("127.0.0.1", 8080)
options = {"timeout": 10}

print(merged_list)
print(merged_tuple)
print(config)
print(connect(*endpoint, **options))
```

输出：

```text
[0, 12, 8, 20]
(12, 8, 99)
{'timeout': 5, 'retries': 4, 'verify': True}
127.0.0.1:8080 (timeout=10s)
```

函数形参中 `*args` / `**kwargs` 的收集机制详见[函数参数](07-arguments.md)；文本拆分后结合解包提取字段的示例见[字符串格式化与常用方法](02-formatting.md)。

## 习题

??? question "习题 1：解析变长数量记录"

    有三条物料记录 `("A", 2, 3, "件")`、`("B", 4, "箱")`、`("C", "个")` 和 `("D", 0, "套")`。第一项固定为编号，最后一项固定为单位，中间包含 0 个或多个数量。编写代码输出每个编号的合计数量与单位；缺少数量项时打印“缺少数量”（注意数量为 `0` 属于有效数量，不应误判为缺少）。

    ??? note "参考解答"

        ```python
        rows = [
            ("A", 2, 3, "件"),
            ("B", 4, "箱"),
            ("C", "个"),
            ("D", 0, "套"),
        ]

        for code, *counts, unit in rows:
            if counts:
                print(f"{code}: {sum(counts)} {unit}")
            else:
                print(f"{code}: 缺少数量")
        ```

        输出：

        ```text
        A: 5 件
        B: 4 箱
        C: 缺少数量
        D: 0 套
        ```

        `counts` 始终是列表，四轮中依次为 `[2, 3]`、`[4]`、`[]`、`[0]`。因为 `[0]` 是非空列表（真值为 `True`），`if counts:` 能准确区分“缺少数量”和“数量为 0”。

??? question "习题 2：预测多重赋值、链式赋值与字典解包的结果"

    不运行代码，写出下面三段代码的输出并说明原因：

    ```python
    # 片段 1
    x, y = 1, 2
    x, y = y, x + y
    print(x, y)

    # 片段 2
    a = b = [10]
    a += [20]
    print(a, b)

    # 片段 3
    meta = {"env": "prod", "region": "cn"}
    first, second = meta
    print(first, second)
    ```

    ??? note "参考解答"

        输出依次为：

        ```text
        2 3
        [10, 20] [10, 20]
        env region
        ```

        原因：

        1. 片段 1 先计算右侧 `(y, x + y)` 得 `(2, 3)`，再依次赋给 `x`、`y`，因此输出 `2 3`；
        2. 片段 2 的链式赋值让 `a` 与 `b` 指向同一个列表对象，列表的 `+=` 执行原地扩展，两者同时变成 `[10, 20]`；
        3. 片段 3 直接解包字典会取出键名而非键值，因此得到 `env region`。

??? question "习题 3：结合 `zip`、`enumerate` 与展开运算生成汇总"

    给定任务列表 `tasks = ["sync", "backup", "report"]`、耗时列表 `durations = [12, 45, 8]`，以及默认配置 `base_cfg = {"retry": 1, "timeout": 30}` 和覆盖配置 `extra_cfg = {"timeout": 60}`：

    1. 使用 `{**..., **...}` 生成合并后的新配置（不修改 `base_cfg`）；
    2. 使用 `enumerate` 与 `zip(..., strict=True)` 一行解包序号、任务名和耗时，按 `1. sync -> 12s` 格式输出。

    ??? note "参考解答"

        ```python
        tasks = ["sync", "backup", "report"]
        durations = [12, 45, 8]
        base_cfg = {"retry": 1, "timeout": 30}
        extra_cfg = {"timeout": 60}

        merged_cfg = {**base_cfg, **extra_cfg}
        print("配置:", merged_cfg, "原默认:", base_cfg)

        for idx, (task, sec) in enumerate(zip(tasks, durations, strict=True), start=1):
            print(f"{idx}. {task} -> {sec}s")
        ```

        输出：

        ```text
        配置: {'retry': 1, 'timeout': 60} 原默认: {'retry': 1, 'timeout': 30}
        1. sync -> 12s
        2. backup -> 45s
        3. report -> 8s
        ```

## 参考资料

- [Python 官方文档：Simple statements — Assignment statements](https://docs.python.org/3/reference/simple_stmts.html#assignment-statements)
- [PEP 3132 — Extended Iterable Unpacking](https://peps.python.org/pep-3132/)
- [PEP 448 — Additional Unpacking Generalizations](https://peps.python.org/pep-0448/)
- [Python 官方文档：Built-in Functions (`enumerate`、`zip`)](https://docs.python.org/3/library/functions.html)
