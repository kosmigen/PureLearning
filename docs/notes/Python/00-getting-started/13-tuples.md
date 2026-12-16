# 元组

本文介绍 Python 中元组（`tuple`）的创建方式、单元素逗号规则、索引与切片、打包与解包、不可变性与可哈希约束，以及元组与列表、字典的选型边界。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

元组是一种**不可变有序序列**。它固定了元素的位置和数量，适合表示一条字段位置明确的小型记录，例如坐标 `(x, y)`、RGB 颜色 `(255, 128, 0)`、网络地址 `("127.0.0.1", 8080)` 或函数返回的多项结果。

## 创建元组与单元素逗号规则

创建元组最常见的写法是用圆括号把逗号分隔的元素括起来；在不产生语法歧义的位置，圆括号甚至可以省略。真正决定一个表达式是不是元组的是**逗号**，而不是括号。

```python
point = (3, 5)
endpoint = "127.0.0.1", 8080        # 省略括号，依然创建元组
empty = ()                          # 空元组必须写圆括号，或用 tuple()
single = (42,)                      # 单元素元组必须保留尾随逗号
not_a_tuple = (42)                  # 仅表示分组括号，结果仍是 int
from_list = tuple(["GET", "POST"])  # 从任意可迭代对象转换

print(point, endpoint)
print(type(single), type(not_a_tuple))
print(len(empty), len(single), from_list)
```

输出：

```text
(3, 5) ('127.0.0.1', 8080)
<class 'tuple'> <class 'int'>
0 1 ('GET', 'POST')
```

有两类位置不能省括号：

- **空元组**：只能写 `()` 或 `tuple()`；
- **表达式嵌套处**：例如把元组作为函数实参传递时，必须写 `print((1, 2))`，写成 `print(1, 2)` 表示传两个独立参数；列表中的元组 `[("A", 3), ("B", 5)]` 也需要用括号标明边界。

将字符串传给 `tuple("ok")` 会按字符拆成 `('o', 'k')`，如果希望得到只含这一个字符串的元组，应写 `("ok",)`。

## 索引、切片与常用操作

元组支持按位置索引、负下标、切片、成员检测、拼接与重复，操作规则与[列表](12-lists.md)一致。区别在于所有会产生新序列的操作都会返回**新的元组**，原元组保持不变。

```python
rgb = (255, 128, 0)
print(rgb[0], rgb[-1])          # 正向与反向索引
print(rgb[:2])                  # 切片返回新元组
print(128 in rgb, len(rgb))

rgba = rgb + (255,)             # 拼接需要两侧都是元组
zeros = (0,) * 3                # 重复元素
print(rgba, zeros)
```

输出：

```text
255 0
(255, 128)
True 3
(255, 128, 0, 255) (0, 0, 0)
```

因为不支持原地修改，元组只提供两个查询方法：`count` 和 `index`。

```python
status_codes = (200, 404, 200, 500)
print(status_codes.count(200))  # 统计出现次数
print(status_codes.index(404))  # 返回首次出现的下标，找不到会触发 ValueError
```

输出：

```text
2
1
```

两个元组还可以用 `==`、`<`、`>` 等运算符按**字典序**逐项比较：从下标 `0` 开始依次比较对应元素，遇到第一对不相等的元素即分出大小；若前面全部相等，则较短的元组更小。这一特性常用于版本号比较或多字段排序：

```python
print((3, 14, 0) > (3, 12, 8))

tasks = [(2, "test"), (1, "fix"), (1, "docs")]
print(sorted(tasks))
```

输出：

```text
True
[(1, 'docs'), (1, 'fix'), (2, 'test')]
```

常用操作速查：

| 操作 | 含义 | 说明 |
| --- | --- | --- |
| `t[i]` / `t[a:b]` | 索引与切片 | 下标越界触发 `IndexError`；切片返回新元组 |
| `x in t` | 成员检测 | 线性扫描，`O(n)` |
| `t1 + t2` | 拼接 | 返回新元组，右侧也须为元组 |
| `t * n` | 重复 | 返回新元组 |
| `t.count(x)` | 计数 | 返回 `x` 出现的次数 |
| `t.index(x)` | 查找位置 | 返回首次出现下标，不存在时触发 `ValueError` |
| `len(t)` / `min(t)` / `max(t)` | 聚合查询 | 要求元素可比较（`min`/`max`） |

## 打包与解包

把多个值写在一起赋给单个变量叫**打包（packing）**；把元组中的元素按顺序拆开赋给多个变量叫**解包（unpacking）**。

```python
record = ("A-01", 25, 19.5)     # 打包
sku, quantity, price = record   # 解包
print(sku, quantity * price)
```

输出：

```text
A-01 487.5
```

普通解包要求左右两侧的元素个数严格相等，数量不匹配会抛出 `ValueError`。如果只关心首尾几项、想把中间剩余元素打包收进列表，可以使用带星号的目标（`*rest`）；不需要使用的字段习惯用 `_` 占位：

```python
header, *rows, footer = ("TITLE", "r1", "r2", "r3", "END")
print(header, rows, footer)

host, _, path = ("example.com", 443, "/api/v1")
print(host, path)
```

输出：

```text
TITLE ['r1', 'r2', 'r3'] END
example.com /api/v1
```

带星号的收集变量得到的结果始终是 `list`，即使匹配到了 0 个元素（得到 `[]`）。一个解包表达式里最多只能出现一个带星号的目标。

日常代码里，解包最常见的四个场景是：

1. **交换两个变量**：无需临时变量，右侧先打包成元组，再解包回左侧。
2. **遍历元组列表**：在 `for` 循环头直接拆出各个字段，省去 `record[0]`、`record[1]` 的下标写法。
3. **配合 `enumerate` 与 `zip`**：二者每次迭代都产出元组，解包后代码更直观。
4. **接收函数多返回值**：Python 函数写 `return a, b` 实际返回的是一个元组，调用处可直接解包接收。

```python
left, right = 10, 20
left, right = right, left
print(left, right)

inventory = [("A", 12), ("B", 20), ("C", 8)]
for shelf, count in inventory:
    print(f"货架 {shelf}: {count} 件")
```

输出：

```text
20 10
货架 A: 12 件
货架 B: 20 件
货架 C: 8 件
```

更多嵌套解包与星号表达式细节见[拆包](../00-language-basics/05-unpacking.md)。

## 不可变性、嵌套可变对象与可哈希性

元组创建后，长度与每个槽位指向的对象都不能直接替换。尝试给某个下标重新赋值会抛出 `TypeError`：

```python
coord = (10, 20)
# coord[0] = 30          # TypeError: 'tuple' object does not support item assignment
coord = (30, coord[1])   # 需要更新时，构造新元组并重新绑定变量
print(coord)
```

输出：

```text
(30, 20)
```

### 嵌套可变对象时的行为

元组的不可变指的是**槽位中的对象引用不能换**，并不限制槽位所指向的对象自身发生原地修改。如果元组里放了一个列表，往该列表里追加元素不会报错：

```python
batch = ("周一班次", [12])
batch[1].append(8)
print(batch)

label, counts = batch
print(label, sum(counts))
```

输出：

```text
('周一班次', [12, 8])
周一班次 20
```

这里 `batch[1]` 始终指向同一个列表对象，只是列表内部多了一项；但如果写 `batch[1] = [20]`，试图把槽位换成另一个列表对象，就会触发 `TypeError`。

有一个容易踩的边界情况：对元组里的列表使用 `+=`（如 `batch[1] += [5]`）。列表的 `+=` 会先原地修改列表，然后 Python 再把结果写回 `batch[1]`；写回这一步会触发 `TypeError`，但**列表此时已经被改掉了**。实际编码中应避免往元组里存放会原地修改的容器，或者明确用 `.append()` / `.extend()` 方法调用。

### 可哈希性与字典键

一个对象能否作为[字典](14-dictionaries.md)的键或[集合](15-sets.md)的元素，取决于它是否**可哈希（hashable）**。元组的规则是递归的：

- 仅包含不可变且可哈希元素（如 `int`、`str`、`float`、其他可哈希元组）的元组是可哈希的；
- 只要元组中嵌套了任意不可哈希对象（如 `list`、`dict`、`set`），整个元组就不再可哈希，调用 `hash()` 或用作字典键都会抛出 `TypeError`。

```python
grid_cost = {
    (0, 0): 1,
    (0, 1): 4,
    (1, 0): 2,
}
print(grid_cost[(0, 1)])
```

输出：

```text
4
```

把二维坐标 `(row, col)` 或复合主键 `(region, service)` 直接写成元组做字典键，既简洁又不需要手动拼接字符串。

## 典型用法与容器选型

实际项目里，列表和元组经常配合使用：**外层列表**承载数量会动态增减的记录集合，**内层元组**固定单条记录里的几个字段。

```python
shipments = [("A", 3), ("B", 5)]
shipments.append(("C", 4))
for shelf, qty in shipments:
    print(shelf, qty)
```

输出：

```text
A 3
B 5
C 4
```

选择列表、元组还是字典，主要看数据的结构和变化方式：

| 容器 | 是否可变 | 常见语义 | 可作字典键 | 典型场景 |
| --- | --- | --- | --- | --- |
| `list` | 可变 | 同类元素的动态集合 | 否 | 待办列表、日志行、不断追加的记录 |
| `tuple` | 不可变 | 位置和数量固定的单条记录 | 元素均可哈希时可以 | 坐标、RGB 颜色、复合键、多返回值 |
| `dict` | 可变 | 按名称索引的键值映射 | 否 | 字段较多的记录、配置项、按 key 查表 |

当一条记录超过 3～4 个字段时，读到 `record[5]` 往往已经看不出它代表什么含义。此时应当改用[字典](14-dictionaries.md)按字段名取值，或者使用标准库的 `collections.namedtuple`（既保留元组的不可变、可解包与低内存开销，又能按属性名访问）：

```python
from collections import namedtuple

Point = namedtuple("Point", ["x", "y"])
p = Point(3, 5)
print(p.x, p.y, p[0])
x, y = p
print(x + y)
```

输出：

```text
3 5 3
8
```

关于元组底层的内存布局与更多容器类型对比，可进一步阅读[容器选择与常用操作](../00-language-basics/04-containers.md)与[内置数据类型与容器](../01-language/02-builtin-types.md)。

## 习题

??? question "习题 1：按货架统计元组列表中的数量"

    已有货架入库记录 `records = [("A", 3), ("B", 5)]`，每条记录的第一个元素是货架编号，第二个元素是件数。请补入一条 A 货架数量为 `2` 的记录，再通过循环解包只统计 A 货架的总件数并打印。

    ??? note "参考解答"

        ```python
        records = [("A", 3), ("B", 5)]
        records.append(("A", 2))

        total = 0
        for shelf, count in records:
            if shelf == "A":
                total += count

        print(total)
        ```

        输出：`5`。

        外层列表负责追加新记录，内层元组固定了每条记录的两个字段位置；在 `for` 循环中直接写成 `for shelf, count in records` 可以避免下标写反。

??? question "习题 2：判断单元素元组与嵌套可变对象的行为"

    不运行代码，先判断下面四个操作的结果（返回值或异常类型），再运行验证：

    ```python
    a = (10)
    b = (10,)
    t = ("cfg", [1, 2])
    t[1].append(3)
    ```

    1. `type(a)` 与 `type(b)` 分别是什么？
    2. `t` 的最终值是什么？
    3. 如果接着执行 `d = {t: "ok"}`，会发生什么？为什么？

    ??? note "参考解答"

        1. `type(a)` 是 `<class 'int'>`，`type(b)` 是 `<class 'tuple'>`。圆括号在 `(10)` 中只起分组作用，单元素元组必须带逗号。
        2. `t` 的值为 `('cfg', [1, 2, 3])`。`t[1]` 指向的列表对象本身被原地修改，元组槽位里的引用并未替换，因此不会报错。
        3. `d = {t: "ok"}` 会抛出 `TypeError: unhashable type: 'list'`。字典键要求对象可哈希，而元组只有在所有嵌套元素都可哈希时才可哈希，`t` 包含列表，因此不能作键。

??? question "习题 3：用星号解包拆分日志记录"

    一条请求日志以元组表示：`log = ("2026-05-01", "GET", "/orders", 200, "18ms")`。请用一次解包同时取出首项 `date`、末项 `latency`，以及中间所有字段组成的列表 `details`，并打印三者。

    ??? note "参考解答"

        ```python
        log = ("2026-05-01", "GET", "/orders", 200, "18ms")
        date, *details, latency = log
        print(date)
        print(details)
        print(latency)
        ```

        输出：

        ```text
        2026-05-01
        ['GET', '/orders', 200]
        18ms
        ```

        带星号的 `details` 会贪婪收集首尾匹配之外的所有中间元素，结果类型为 `list`。

## 参考资料

- [Python 官方教程：Tuples and Sequences](https://docs.python.org/3/tutorial/datastructures.html#tuples-and-sequences)
- [Python 标准库文档：Built-in Types — `tuple`](https://docs.python.org/3/library/stdtypes.html#tuple)
- [Python 官方 FAQ：Why are there separate tuple and list data types?](https://docs.python.org/3/faq/design.html#why-are-there-separate-tuple-and-list-data-types)
- [Python 标准库文档：`collections.namedtuple`](https://docs.python.org/3/library/collections.html#collections.namedtuple)
