# 推导式

本文系统介绍 Python 的列表、字典、集合推导式与生成器表达式，涵盖阅读顺序、过滤条件与条件表达式的区别、嵌套推导顺序、求值时机、变量作用域、海象运算符配合、Python 3.12+ 字节码内联优化（PEP 709）以及适用边界。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

推导式把“遍历、筛选、变换并构建新容器”的常见循环浓缩成一条声明式表达式。决定用列表推导式还是生成器表达式时，还要兼顾内存占用与结果会被遍历几次。

## 从 `for` 循环到列表推导式

假设要从一周的请求耗时中筛出所有达到 `200` 毫秒的慢请求。用普通 `for` 循环可以写成：

```python
latencies = [120, 200, 260, 0, 180, 320, 220]
slow = []
for ms in latencies:
    if ms >= 200:
        slow.append(ms)
print(slow)
```

改写为列表推导式只需一行：

```python
latencies = [120, 200, 260, 0, 180, 320, 220]
slow = [ms for ms in latencies if ms >= 200]
margin = [200 - ms for ms in latencies if ms < 200]

print(slow)
print(margin)
```

输出：

```text
[200, 260, 320, 220]
[80, 200, 20]
```

阅读任何推导式时，按三步拆解最不容易看乱：

1. 先找 `for ms in latencies`，确认数据源与迭代变量；
2. 再看后面的 `if ms < 200`，确认哪些元素会被保留；
3. 最后看最左边的表达式 `200 - ms`，确认放入新列表的值。

## 筛选条件与条件表达式的区别

初学者最常混淆的是 `if` 写在 `for` 后面还是写在 `for` 前面：

```python
latencies = [120, 200, 260, 0]

# 1. for 之后的 if：过滤（筛掉不满足条件的项，长度可能减少）
only_slow = [ms for ms in latencies if ms >= 200]

# 2. for 之前的 A if cond else B：条件表达式（逐项映射，长度不变）
labels = ["慢" if ms >= 200 else "正常" for ms in latencies]

# 3. 两者可以组合使用：先过滤无效值，再给有效值打标签
raw = [120, None, 260, 0]
checked = ["慢" if ms >= 200 else "正常" for ms in raw if ms is not None]

print(only_slow)
print(labels)
print(checked)
```

输出：

```text
[200, 260]
['正常', '慢', '慢', '正常']
['正常', '慢', '正常']
```

- 写在 `for` 之后的是**过滤子句**（不能带 `else`），决定元素去留；
- 写在 `for` 之前的是普通**三元条件表达式**（必须带 `else`），决定每一项变换成什么值，输入多少项就输出多少项。如果后续要让结果和原序列按位置一一对应，先确认中途没有用过滤子句删掉元素。

## 四种推导形式：列表、字典、集合与生成器

括号与表达式形态决定了推导式生成的结果类型：

| 形式 | 语法 | 返回类型 | 求值方式 | 能否多次遍历 |
| --- | --- | --- | --- | --- |
| 列表推导式 | `[expr for x in it]` | `list` | 立即全部计算 | 可以 |
| 字典推导式 | `{k: v for x in it}` | `dict` | 立即全部计算 | 可以 |
| 集合推导式 | `{expr for x in it}` | `set` | 立即全部计算 | 可以 |
| 生成器表达式 | `(expr for x in it)` | `generator` | 惰性按需计算 | 只能遍历一次 |

```python
records = [("Mon", 120), ("Tue", 200), ("Wed", 120)]

# 字典推导式：键值对形式，重复键保留最后一次写入的值
by_day = {day: ms for day, ms in records}

# 集合推导式：单个表达式，自动去重
unique_ms = {ms for _, ms in records}

# 生成器表达式：惰性计算，一次消费完即耗尽
squares = (ms * ms for _, ms in records)
print(by_day)
print(sorted(unique_ms))
print(sum(squares))
print(list(squares))
```

输出：

```text
{'Mon': 120, 'Tue': 200, 'Wed': 120}
[120, 200]
68800
[]
```

需要注意两处语法细节：

- **没有“元组推导式”**：圆括号写出的是生成器表达式，如果需要元组，显式调用 `tuple(ms * 2 for _, ms in records)`。
- 当生成器表达式作为函数调用的**唯一参数**时，可以省略外层圆括号，例如 `sum(ms * ms for _, ms in records)` 或 `any(ms > 300 for _, ms in records)`，比先建一个列表再传给 `sum([...])` 更省内存。

字典推导式也常用于过滤或键值互换：

```python
config = {"host": "127.0.0.1", "port": 8000, "token": ""}
non_empty = {k: v for k, v in config.items() if v}
print(non_empty)
```

输出：

```text
{'host': '127.0.0.1', 'port': 8000}
```

## 嵌套推导式与执行顺序

一个推导式里可以连续写多个 `for` 子句，它们的排列顺序与等价的多层 `for` 循环完全一致——**最左边是外层循环，向右依次是内层循环**。

下面对比“展平二维列表”“按行聚合”和“保持二维结构的嵌套推导”三种写法：

```python
batches = [[12, 8], [], [6, 4]]

# 1. 两个 for 从左到右（外层 batch -> 内层 n），展平为一维；空批次消失
flat = [n for batch in batches for n in batch]

# 2. 按外层批次汇总，保留 3 个批次的边界
batch_sums = [sum(batch) for batch in batches]

# 3. 嵌套列表推导式（内层方括号构成输出表达式），保留二维结构
doubled = [[n * 2 for n in batch] for batch in batches]

# 4. 笛卡尔积
coords = [(r, c) for r in range(2) for c in range(3)]

print("flat:", flat)
print("batch_sums:", batch_sums)
print("doubled:", doubled)
print("coords:", coords)
```

输出：

```text
flat: [12, 8, 6, 4]
batch_sums: [20, 0, 10]
doubled: [[24, 16], [], [12, 8]]
coords: [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)]
```

在统计批次均值等场景中，要清楚区分 `flat` 与 `batch_sums`：展平会让空批次 `[]` 消失，从而改变分母。

## 求值时机、作用域、海象运算符与性能机制

### 立即求值与惰性求值的差别

列表推导式在执行到该行时就全部计算完毕；生成器表达式在创建时**只对最外层的 `in <iterable>` 求值**以获取迭代器，其余筛选和输出表达式直到真正迭代取下一项时才运行：

```python
data = [1, 2, 3]
eager = [n * n for n in data]
lazy = (n * n for n in data)

data[0] = 10            # 原地修改底层列表尚未读取的元素
print("eager:", eager)
print("lazy 第 1 次:", list(lazy))
print("lazy 第 2 次:", list(lazy))
```

输出：

```text
eager: [1, 4, 9]
lazy 第 1 次: [100, 4, 9]
lazy 第 2 次: []
```

如果把上面的 `data[0] = 10` 换成重新绑定 `data = [10, 20, 30]`，`lazy` 依然会产出 `[1, 4, 9]`，因为生成器在创建瞬间就已经拿到了旧列表对象的迭代器。关于迭代器协议与生成器的底层机制，见[迭代器、生成器与上下文管理器](../01-language/07-iterators-and-context.md)。

### 局部作用域隔离

在 Python 3 中，推导式的循环变量拥有独立作用域，不会覆盖外层同名变量：

```python
x = "outer"
nums = [x * 2 for x in range(3)]
print(nums, x)
```

输出：

```text
[0, 2, 4] outer
```

### 配合海象运算符 `:=` 避免重复计算

如果过滤条件和输出表达式需要用到同一个计算结果，可以使用 Python 3.8+ 的赋值表达式（海象运算符 `:=`）缓存该结果，避免重复调用函数：

```python
raw_lines = ["  12  ", "", "  45 ", "   ", " 0 "]
cleaned = [text for line in raw_lines if (text := line.strip())]
print(cleaned)
```

输出：

```text
['12', '45', '0']
```

注意一个规范细节：与普通循环变量不同，推导式中由 `:=` 绑定的名字（上例的 `text`）会写入外层当前作用域，循环结束后仍可访问其最后一次绑定的值；同时不要用 `:=` 绑定与推导式循环变量同名的变量（会报 `SyntaxError`）。

### Python 3.12+ 的推导式内联优化（PEP 709）

在 Python 3.12 之前，列表、字典和集合推导式在底层会被编译成一个临时的匿名函数，每次执行都要创建并销毁一次函数栈帧。从 Python 3.12 起（PEP 709），这三种推导式改为**直接在当前函数字节码中内联执行**，在保持循环变量不泄漏到外层作用域的前提下，消除了临时帧的创建开销（生成器表达式由于需要挂起和恢复状态，仍保持独立的生成器帧）。

## 什么时候不要用推导式

推导式追求的是把清晰的数据转换写得紧凑，而不是把所有循环强行压成一行。遇到下面几类情况，改用普通 `for` 循环更合适：

- **依赖副作用而非返回值**：不要写 `[print(x) for x in items]`。这不仅掩盖意图，还会白白构造一个元素全为 `None` 的列表再丢弃。
- **需要中途打日志、逐条捕获异常或更新多个统计量**：普通循环更容易在对应步骤插入 `try/except` 和状态更新，也方便设置断点调试。
- **超过两层的嵌套或长条件表达式**：一旦读者需要停下来数括号和 `for`/`if` 的归属层级，拆成具名辅助函数或普通循环通常更易读。

## 习题

??? question "习题 1：对二维数据分别保留结构与展平求平方"

    给定二维数据 `rows = [[1, None], [], [0, 3]]`，取出所有有效数字（即非 `None` 的元素）并计算平方：

    1. 保留每行的分组结构（空行仍保留为 `[]`）；
    2. 展平为一维列表。

    要求 `0` 被正常保留为有效数字，不能被误过滤。

    ??? note "参考解答"

        ```python
        rows = [[1, None], [], [0, 3]]

        grouped = [[x * x for x in row if x is not None] for row in rows]
        flat = [x * x for row in rows for x in row if x is not None]

        print("保留行结构:", grouped)
        print("展平为一维:", flat)
        ```

        输出：

        ```text
        保留行结构: [[1], [], [0, 9]]
        展平为一维: [1, 0, 9]
        ```

        筛选条件必须写 `x is not None`，如果写成 `if x:`，合法数字 `0` 会被当成假值过滤掉。

??? question "习题 2：判断生成器表达式在修改与重绑定后的输出"

    分析下面代码运行后的三行输出，并解释 `g1` 与 `g2` 行为不同的原因：

    ```python
    nums = [1, 2, 3]
    g1 = (n * 10 for n in nums)
    nums[1] = 20
    print("g1:", list(g1))

    nums2 = [1, 2, 3]
    g2 = (n * 10 for n in nums2)
    nums2 = [100, 200]
    print("g2 第 1 次:", list(g2))
    print("g2 第 2 次:", list(g2))
    ```

    ??? note "参考解答"

        输出：

        ```text
        g1: [10, 200, 30]
        g2 第 1 次: [10, 20, 30]
        g2 第 2 次: []
        ```

        原因：

        - 生成器表达式在创建时会立即对最外层的可迭代对象求值，并持有该对象的迭代器；
        - 对 `g1`，`nums[1] = 20` **原地修改**了原列表对象的第 2 个元素，后续消费 `g1` 时读到了更新后的 `20`；
        - 对 `g2`，`nums2 = [100, 200]` 只是把变量 `nums2` **重新绑定**到了一个新列表，原列表对象未变，`g2` 内部持有的迭代器仍指向旧列表 `[1, 2, 3]`；第一次 `list(g2)` 消费完后生成器耗尽，第二次返回 `[]`。

??? question "习题 3：用字典推导式与海象运算符清洗配置行"

    给定原始配置行列表：

    ```python
    lines = [
        "  host = 127.0.0.1 ",
        "# comment line",
        "   ",
        "port = 8080",
        "debug = false",
    ]
    ```

    忽略空白行和以 `#` 开头的注释行，用推导式把有效行解析为键值都去掉首尾空白的字典 `{'host': '127.0.0.1', 'port': '8080', 'debug': 'false'}`。

    ??? note "参考解答"

        借助 `:=` 先把去空白后的文本存进 `clean`，再通过 `partition("=")` 拆成键值：

        ```python
        lines = [
            "  host = 127.0.0.1 ",
            "# comment line",
            "   ",
            "port = 8080",
            "debug = false",
        ]

        config = {
            k.strip(): v.strip()
            for raw in lines
            if (clean := raw.strip()) and not clean.startswith("#")
            for k, _, v in [clean.partition("=")]
        }
        print(config)
        ```

        如果觉得上面借助单元素列表解包不够直观，先用生成器预处理通常更容易阅读：

        ```python
        lines = [
            "  host = 127.0.0.1 ",
            "# comment line",
            "   ",
            "port = 8080",
            "debug = false",
        ]

        valid_lines = (
            clean
            for raw in lines
            if (clean := raw.strip()) and not clean.startswith("#")
        )
        config = {
            k.strip(): v.strip()
            for k, _, v in (line.partition("=") for line in valid_lines)
        }
        print(config)
        ```

        两种写法均输出：

        ```text
        {'host': '127.0.0.1', 'port': '8080', 'debug': 'false'}
        ```

## 参考资料

- [Python 官方文档：Data Structures — List Comprehensions](https://docs.python.org/3/tutorial/datastructures.html#list-comprehensions)
- [Python 官方文档：Expressions — Displays for lists, sets and dictionaries](https://docs.python.org/3/reference/expressions.html#displays-for-lists-sets-and-dictionaries)
- [Python 官方文档：Expressions — Generator expressions](https://docs.python.org/3/reference/expressions.html#generator-expressions)
- [PEP 709 — Inlined comprehensions](https://peps.python.org/pep-0709/)
- [PEP 572 — Assignment Expressions](https://peps.python.org/pep-0572/)
