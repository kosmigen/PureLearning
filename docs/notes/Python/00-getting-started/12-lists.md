# 列表

本文介绍 Python 列表（`list`）的创建、索引与切片、增删改查方法、排序机制、引用与复制陷阱，以及遍历筛选的安全做法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

列表是有序、允许元素重复且**可以原地修改**的序列容器。阅读任何一个列表操作时，建议先看两件事：第一，它会不会直接改动原列表；第二，调用结束后返回什么值。

## 创建、索引与基本统计

用方括号 `[]` 可以创建列表，元素之间用逗号分隔；也可以用 `list()` 把其他可迭代对象（如 `range`、字符串、元组）转成列表：

```python
temps = [21, 24, 19]
digits = list(range(1, 5))
print(temps[0], temps[-1])
temps[0] = 22
temps.append(25)
print(temps, digits)
```

输出：

```text
21 19
[22, 24, 19, 25] [1, 2, 3, 4]
```

列表虽然语法上允许混放不同类型的元素，但日常开发通常在同一列表中存放结构一致的数据，方便统一遍历和聚合。

### 遍历与常用内置函数

用 `for` 可以按顺序取出列表中的每一项；常见统计可以直接调用内置函数 `len()`、`sum()`、`min()`、`max()`，判断元素是否存在用 `in`：

```python
sales = [120, 200, 180]
total = 0
for amount in sales:
    total += amount
print("循环累加：", total)
print("内置函数：", len(sales), sum(sales), min(sales), max(sales))
print(200 in sales)
```

输出：

```text
循环累加： 500
内置函数： 3 500 120 200
True
```

### 切片读取与切片赋值

列表支持与字符串相同的切片读取（见[切片](../00-language-basics/03-slices.md)）；由于列表可变，还支持通过切片一次性替换、插入或删除一段元素：

```python
nums = [10, 20, 30, 40, 50]
print(nums[1:4])
nums[1:3] = [21, 22, 23]   # 用 3 个元素替换原来的 2 个元素
print(nums)
nums[2:4] = []             # 删除索引 2 到 3 的片段
print(nums)
```

输出：

```text
[20, 30, 40]
[10, 21, 22, 23, 40, 50]
[10, 21, 40, 50]
```

## 增删改方法与返回值约定

下面通过一组连续操作对比列表常见的增删方式：

```python
queue = [12, 20]
queue.extend([8, 6])
queue.insert(1, 15)
print(queue)

last = queue.pop()
queue.remove(20)
print(last, queue)

del queue[0]
print(queue)
```

输出：

```text
[12, 15, 20, 8, 6]
6 [12, 15, 8]
[15, 8]
```

常用修改操作汇总：

| 操作 | 作用 | 返回值 | 典型开销 |
| --- | --- | --- | --- |
| `lst.append(x)` | 在末尾添加单个元素（即使 `x` 本身是列表） | `None` | 均摊 `O(1)` |
| `lst.extend(items)` | 依次展开并追加 `items` 中的每个元素 | `None` | `O(k)`（`k` 为追加数量） |
| `lst.insert(i, x)` | 在索引 `i` 之前插入元素 `x` | `None` | `O(n)` |
| `lst.pop(i=-1)` | 删除并返回索引 `i` 处元素，省略 `i` 取末尾项；空列表抛 `IndexError` | 被删除的元素 | 末尾 `O(1)`，头部/中间 `O(n)` |
| `lst.remove(x)` | 删除第一次出现的等于 `x` 的元素；找不到抛 `ValueError` | `None` | `O(n)` |
| `lst.clear()` | 清空所有元素 | `None` | `O(1)` |
| `del lst[i]` / `del lst[a:b]` | 按索引或切片删除，不返回被删元素 | 语句，无返回值 | 末尾 `O(1)`，头部/中间 `O(n)` |

需要注意两点：

1. **区分 `append` 与 `extend`**：`[1, 2].append([3, 4])` 得到 `[1, 2, [3, 4]]`（嵌套列表），而 `[1, 2].extend([3, 4])` 得到 `[1, 2, 3, 4]`。对列表使用 `+=`（例如 `lst += [3, 4]`）同样执行原地扩展，效果等同于 `extend`。
2. **原地修改方法统一返回 `None`**：Python 刻意让 `append`、`extend`、`insert`、`remove`、`clear`、`sort`、`reverse` 这类纯原地修改方法返回 `None`，以此提醒调用者“改动发生在原列表上”，防止误写成链式调用或覆盖原变量。如果需要频繁在列表头部插入或弹出元素，改用标准库的 `collections.deque`（双端均为 `O(1)`）。

## 查找、统计与排序

### 查找与计数

`count(x)` 返回 `x` 在列表中出现的次数；`index(x[, start[, stop]])` 返回第一次出现的索引，元素不存在时抛出 `ValueError`：

```python
tags = ["py", "web", "py", "sql"]
print(tags.count("py"))
print(tags.index("py"))
print(tags.index("py", 1))  # 从索引 1 开始查找
```

输出：

```text
2
0
2
```

### `sorted()` 与 `list.sort()`

排序是初学者最常踩返回值坑的地方：`sorted()` 返回一个**新列表**且不动原列表；`list.sort()` **原地排序并返回 `None`**：

```python
scores = [8, 3, 8, 5]
ordered = sorted(scores)
print(scores, ordered)

result = scores.sort()
print(scores, result)
```

输出：

```text
[8, 3, 8, 5] [3, 5, 8, 8]
[3, 5, 8, 8] None
```

千万不要写 `scores = scores.sort()`，这样会把 `scores` 覆盖成 `None`，丢掉原来的列表。类似地，原地反转是 `lst.reverse()`（返回 `None`），不改原列表则用 `reversed(lst)`。

`sorted()` 和 `list.sort()` 都接受两个常用关键字参数：

- `reverse=True`：按降序排列；
- `key=func`：先对每个元素调用 `func` 取得排序键再比较（只调用一次，不是两两比较）。

```python
words = ["pear", "fig", "apple", "kiwi"]
print(sorted(words, key=len))
print(sorted(words, key=len, reverse=True))
```

输出：

```text
['fig', 'pear', 'kiwi', 'apple']
['apple', 'pear', 'kiwi', 'fig']
```

Python 内置排序算法（Timsort）是**稳定排序**：当两个元素的排序键相等时（例如上面长度同为 4 的 `"pear"` 和 `"kiwi"`），它们在结果中保持原本的先后顺序。这一特性适合先按次要条件排序、再按主要条件排序的多级排序场景。

## 引用、复制与嵌套陷阱

因为列表是可变对象，直接赋值不会复制列表，只是多了一个指向同一对象的名字：

```python
a = [1, 2, 3]
b = a              # 指向同一个列表
c = a.copy()       # 浅拷贝（也可用 a[:] 或 list(a)）
b.append(4)
print(a, b, c)
```

输出：

```text
[1, 2, 3, 4] [1, 2, 3, 4] [1, 2, 3]
```

如果列表内部还嵌套了子列表，`copy()` / `[:]` 只复制最外层，内层子列表仍然共享引用；需要彻底隔离所有层级时使用 `copy.deepcopy()`。

另一个常见陷阱是用 `*` 创建二维列表：

```python
bad_grid = [[0] * 3] * 2
bad_grid[0][0] = 9
print("错误写法：", bad_grid)

good_grid = [[0] * 3 for _ in range(2)]
good_grid[0][0] = 9
print("正确写法：", good_grid)
```

输出：

```text
错误写法： [[9, 0, 0], [9, 0, 0]]
正确写法： [[9, 0, 0], [0, 0, 0]]
```

`[[0] * 3] * 2` 把同一个内层列表的引用重复放了两次，改第一行第二行跟着变；使用列表推导式则每次循环都会创建独立的新行。列表推导式的更多写法见[推导式](../00-language-basics/06-comprehensions.md)。

## 遍历时修改列表的安全做法

在 `for` 循环中直接删除当前正在遍历的列表元素，容易发生漏删。例如把 `[0, 0, 12]` 中的 `0` 全部删掉时，删掉索引 `0` 处的第一个 `0` 后，后面的元素全部前移，第二个 `0` 移到了索引 `0`，而循环下一步却去读取索引 `1`，于是直接跳过了第二个 `0` 读到 `12`：

```python
# 错误示范：边遍历边删除会漏掉相邻的 0
broken = [0, 0, 12]
for x in broken:
    if x == 0:
        broken.remove(x)
print("漏删结果：", broken)
```

输出：

```text
漏删结果： [0, 12]
```

安全的筛选方式是**构建新列表**，而不是边遍历边删原列表：

```python
readings = [0, 0, 12, 0, 5]

# 方式一：普通循环收集
active = []
for value in readings:
    if value > 0:
        active.append(value)

# 方式二：列表推导式
active_comp = [value for value in readings if value > 0]

print(active, active_comp, readings)
```

输出：

```text
[12, 5] [12, 5] [0, 0, 12, 0, 5]
```

如果有多处代码共享着原列表的引用、必须原地替换原列表的内容，可以使用切片赋值：`readings[:] = [v for v in readings if v > 0]`。

当一组数据创建后不再增删（例如坐标点、数据库记录行），或者需要作为字典键使用时，应当改用不可变的[元组](13-tuples.md)。

## 习题

??? question "习题 1：去掉一个最高分和一个最低分"

    评委打分为 `scores = [7, 10, 5, 10, 8]`。要求：

    1. 去掉一个最高分和一个最低分，求其余三项的和，且**不修改**原列表 `scores`；
    2. 思考：如果要求参与计分的三项还必须**保持原来的先后顺序**（即 `[7, 10, 8]` 而非 `[7, 8, 10]`），应该怎样实现？

    ??? note "参考解答"

        如果只关心去掉两端各一项后的集合与总分，排序后切片最简洁：

        ```python
        scores = [7, 10, 5, 10, 8]
        kept_sorted = sorted(scores)[1:-1]
        print(kept_sorted, sum(kept_sorted), scores)
        ```

        输出：`[7, 8, 10] 25 [7, 10, 5, 10, 8]`。不能按值过滤 `x != max(scores)`，否则两个 `10` 会被一起删掉。

        如果还要保留原始顺序，可以先浅拷贝一份列表，再分别只删除一次最大值与最小值：

        ```python
        scores = [7, 10, 5, 10, 8]
        kept_in_order = scores.copy()
        kept_in_order.remove(max(kept_in_order))
        kept_in_order.remove(min(kept_in_order))
        print(kept_in_order, sum(kept_in_order), scores)
        ```

        输出：`[7, 10, 8] 25 [7, 10, 5, 10, 8]`。`remove()` 只删除首次匹配的元素，且操作在副本上进行，原列表保持不变。

??? question "习题 2：找出两段代码中的列表陷阱"

    分析下面两段代码各自会输出什么，为什么会出错，并给出正确写法：

    ```python
    # 片段 A
    nums = [3, 1, 2]
    nums = nums.sort()
    print(nums)

    # 片段 B
    board = [["."] * 2] * 3
    board[1][0] = "X"
    print(board)
    ```

    ??? note "参考解答"

        - **片段 A** 输出 `None`：`list.sort()` 原地排序并返回 `None`，重新赋给 `nums` 会丢掉原列表。正确写法是直接写 `nums.sort()`，或使用 `nums = sorted(nums)`。
        - **片段 B** 输出 `[['X', '.'], ['X', '.'], ['X', '.']]`：外层 `* 3` 复制了三次同一个内层列表的引用，改一行会同步影响所有行。正确写法为 `board = [["."] * 2 for _ in range(3)]`。

??? question "习题 3：按价格筛选并排序商品"

    给定商品列表 `items = [("钢笔", 45), ("赠品", 0), ("笔记本", 20), ("文件夹", 20), ("书签", -5)]`。筛选出价格大于 `0` 的有效商品，按价格从低到高排序（价格相同时保持原来的先后顺序），并且不修改原列表 `items`。

    ??? note "参考解答"

        ```python
        items = [("钢笔", 45), ("赠品", 0), ("笔记本", 20), ("文件夹", 20), ("书签", -5)]
        valid = [item for item in items if item[1] > 0]
        ordered = sorted(valid, key=lambda item: item[1])
        print(ordered)
        print("原列表未变：", items)
        ```

        输出：

        ```text
        [('笔记本', 20), ('文件夹', 20), ('钢笔', 45)]
        原列表未变： [('钢笔', 45), ('赠品', 0), ('笔记本', 20), ('文件夹', 20), ('书签', -5)]
        ```

        由于 Python 的 `sorted()` 是稳定排序，同为 20 元的 `"笔记本"` 仍排在 `"文件夹"` 之前。

## 参考资料

- [Python 官方文档：Built-in Types — Sequence Types (`list`)](https://docs.python.org/3/library/stdtypes.html#lists)
- [Python 官方教程：Data Structures — More on Lists](https://docs.python.org/3/tutorial/datastructures.html#more-on-lists)
- [Python 官方文档：Sorting Techniques](https://docs.python.org/3/howto/sorting.html)
- [Python 官方文档：`copy` — Shallow and deep copy operations](https://docs.python.org/3/library/copy.html)
