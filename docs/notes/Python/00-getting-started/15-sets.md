# 集合

本文介绍 Python 集合（`set`）与不可变集合（`frozenset`）的创建方式、去重与成员查找、增删方法、集合代数运算、关系判断及常见使用边界。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

集合是一种**无序、元素不重复**的容器。它只关心“某个元素是否出现过”，适合做快速去重、成员存在性判断，以及两份名单之间的交集、并集与差集核对。如果同时需要保留首次出现顺序或统计出现次数，应另行保留原列表或使用[字典](14-dictionaries.md)。

## 创建集合与基本特性

非空集合可以直接用花括号写出，也可以用 `set(iterable)` 从任意可迭代对象构造并自动去重。需要特别注意：**空集合必须写成 `set()`**，而 `{}` 创建的是空字典。

```python
tags = ["python", "linux", "python", "sql"]
unique_tags = set(tags)
empty_set = set()
empty_dict = {}

print(len(tags), len(unique_tags))
print("linux" in unique_tags)
print(type(empty_set), type(empty_dict))
```

输出：

```text
4 3
True
<class 'set'> <class 'dict'>
```

集合有三个核心行为特征：

1. **无下标、无固定顺序**：集合不支持 `unique_tags[0]` 索引或切片（会抛出 `TypeError`）。Python 启动时默认启用哈希随机化，不同进程中打印同一个字符串集合的顺序可能不同，因此不要把集合的显示顺序当作业务依据；需要确定顺序时，用 `sorted(s)` 转成有序列表。
2. **平均 `O(1)` 成员检测**：集合底层基于哈希表实现，`x in s` 的查找耗时基本不随数据量增长，而列表的 `x in lst` 需要逐项扫描（`O(n)`）。频繁做白名单或黑名单校验时，把列表转成集合收益明显。
3. **不记录重复次数与首次顺序**：如果只想去重并保留元素首次出现的顺序，可以利用 Python 3.7+ 字典保序的特性写成 `list(dict.fromkeys(tags))`：

```python
tags = ["python", "linux", "python", "sql", "linux"]
ordered_unique = list(dict.fromkeys(tags))
print(ordered_unique)
```

输出：

```text
['python', 'linux', 'sql']
```

## 元素的可哈希约束与等价规则

与字典的键相同，集合中的每一个元素都必须**可哈希（hashable）**。常见可放入集合的类型包括 `int`、`float`、`str`、`bool`、`None`、只含可哈希成员的[元组](13-tuples.md)以及 `frozenset`。将 `list`、`dict` 或普通 `set` 放入集合会触发 `TypeError: unhashable type`。

集合按“哈希值相等且 `==` 成立”去重。由于在 Python 中 `1 == 1.0 == True` 且三者哈希值一致，它们在集合里只会被视为同一个元素：

```python
values = {1, 1.0, True, 0, False}
print(len(values), values)
```

输出：

```text
2 {0, 1}
```

## 增删元素与常见易错点

往集合中添加元素有 `add` 和 `update` 两个方法，两者语义不同：

- `add(x)` 把 `x` 作为**单个元素**加入集合；重复加入已有元素不会报错，也不会增加长度。
- `update(*iterables)` 遍历传入的可迭代对象，把里面的**每一项**逐个加入集合。

新手最容易踩的坑是把单个字符串传给 `update`——字符串本身也是可迭代对象，会被按字符拆开：

```python
roles = set()
roles.add("admin")
roles.add("admin")                  # 重复添加无变化
roles.update(["editor", "viewer"])  # 批量加入多个字符串
print(sorted(roles))

wrong = set()
wrong.update("admin")               # 按字符拆成 'a', 'd', 'm', 'i', 'n'
print(sorted(wrong))
```

输出：

```text
['admin', 'editor', 'viewer']
['a', 'd', 'i', 'm', 'n']
```

删除元素时，根据“元素不存在是否算异常”选择 `remove` 或 `discard`：

- `remove(x)`：删除 `x`；如果 `x` 不存在，抛出 `KeyError`。
- `discard(x)`：删除 `x`；如果 `x` 不存在，静默跳过，不报错。
- `pop()`：移除并返回一个元素（顺序不保证）；空集合调用会抛出 `KeyError`。
- `clear()`：清空所有元素。

```python
roles = {"admin", "editor", "viewer"}
roles.discard("guest")              # 不存在也不报错
roles.remove("viewer")
print(sorted(roles))
```

输出：

```text
['admin', 'editor']
```

常用修改方法速查：

| 方法 | 作用 | 找不到元素或空集合时的行为 |
| --- | --- | --- |
| `s.add(x)` | 加入单个元素 `x` | 已有则忽略 |
| `s.update(it)` | 批量加入可迭代对象中的每个元素 | 已有则忽略 |
| `s.remove(x)` | 删除元素 `x` | 抛出 `KeyError` |
| `s.discard(x)` | 删除元素 `x` | 静默忽略 |
| `s.pop()` | 移除并返回一个元素 | 空集合时抛出 `KeyError` |
| `s.clear()` | 清空集合 | 无副作用 |

## 集合运算与关系判断

集合的核心优势在于用直观的数学运算比较两组数据。每种运算同时提供**运算符**和**方法**两种写法：

| 运算 | 运算符 | 方法 | 含义 |
| --- | --- | --- | --- |
| 并集 | `a \| b` | `a.union(b)` | 在 `a` 或 `b` 中出现的所有元素 |
| 交集 | `a & b` | `a.intersection(b)` | 同时在 `a` 和 `b` 中出现的元素 |
| 差集 | `a - b` | `a.difference(b)` | 在 `a` 中但不在 `b` 中的元素 |
| 对称差集 | `a ^ b` | `a.symmetric_difference(b)` | 只在其中一边出现、不同时属于两边的元素 |
| 子集判断 | `a <= b` | `a.issubset(b)` | `a` 的每个元素都在 `b` 中 |
| 真子集判断 | `a < b` | 无对应方法 | `a <= b` 且 `a != b` |
| 超集判断 | `a >= b` | `a.issuperset(b)` | `b` 的每个元素都在 `a` 中 |
| 互斥判断 | 无对应运算符 | `a.isdisjoint(b)` | 两个集合没有共同元素时返回 `True` |

运算符和方法有一个重要区别：**运算符要求两侧都是集合**（`set` 或 `frozenset`），而方法版本允许右侧传入列表、元组、生成器等任意可迭代对象，例如 `a.union(["x", "y"])`。

上述四种二元运算还有对应的原地修改版本：`|=`, `&=`, `-=`, `^=`（分别等价于 `update`、`intersection_update`、`difference_update`、`symmetric_difference_update`），它们会直接修改左侧集合，不创建新对象。

### 名单核对示例

以活动报名与现场签到核对为例，差集的方向直接决定了业务含义：

```python
registered = {"Alice", "Bob", "Carol"}
present = {"Bob", "Dave"}

absent = registered - present           # 报了名但未到场
walk_in = present - registered          # 未报名但现场到场
both = registered & present             # 报名且如约到场
all_people = registered | present       # 涉及的全部去重人数
diff = registered ^ present             # 只出现在其中一份名单里的人

print("未到场:", sorted(absent))
print("临时到场:", sorted(walk_in))
print("已到场:", sorted(both))
print("总人数:", len(all_people))
print("两侧独有:", sorted(diff))
print("到场者是否均已报名:", present <= registered)
```

输出：

```text
未到场: ['Alice', 'Carol']
临时到场: ['Dave']
已到场: ['Bob']
总人数: 4
两侧独有: ['Alice', 'Carol', 'Dave']
到场者是否均已报名: False
```

如果需要分别给缺席者和临时到场者发不同通知，就要分别计算 `registered - present` 与 `present - registered`，而不能只用对称差集 `registered ^ present`。

## 集合推导式与不可变集合 `frozenset`

与列表和字典一样，集合也支持推导式语法，常用于一边清洗数据一边去重（更多写法见[推导式](../00-language-basics/06-comprehensions.md)）：

```python
raw_emails = [" Alice@Example.com ", "bob@example.com", "alice@example.com", ""]
normalized = {e.strip().lower() for e in raw_emails if e.strip()}
print(sorted(normalized))
```

输出：

```text
['alice@example.com', 'bob@example.com']
```

当你需要把一个集合当作**字典的键**，或者作为**另一个集合的元素**时，普通 `set` 因为可变而不可哈希，可以改用不可变集合 `frozenset`。`frozenset` 支持所有只读的查询和集合运算（`|`、`&`、`-`、`^`、`<=`），但不提供 `add`、`remove` 等修改方法：

```python
# 用无序城市对表示双向航线距离
route_km = {
    frozenset({"北京", "上海"}): 1088,
    frozenset({"上海", "广州"}): 1213,
}
print(route_km[frozenset({"上海", "北京"})])
```

输出：

```text
1088
```

无论查询时先写 `"北京"` 还是先写 `"上海"`，生成的 `frozenset` 相等且哈希值一致，都能命中同一条记录。

## 习题

??? question "习题 1：核对两场活动的签到名单"

    两场分享会的原始签到记录分别是 `["A", "A", "B"]` 和 `["B", "C", "C"]`。

    1. 求出至少参加过一场的人数；
    2. 按字母顺序列出只参加过其中一场的人；
    3. 如果题目改成“找出两场加起来总共只刷卡一次的人”，还能只用集合求解吗？为什么？

    ??? note "参考解答"

        ```python
        first = set(["A", "A", "B"])
        second = set(["B", "C", "C"])

        print(len(first | second))
        print(sorted(first ^ second))
        ```

        输出：

        ```text
        3
        ['A', 'C']
        ```

        不能只用集合回答第 3 问。集合在构造时就会丢弃单场内的重复刷卡次数（例如 `"A"` 在第一场刷了两次、`"C"` 在第二场刷了两次，在集合里都只剩一次）。要统计总刷卡次数，必须保留原始列表并用字典（或 `collections.Counter`）计数。

??? question "习题 2：排查 `update` 字符串陷阱与去重保序"

    下面两段代码各自有一个问题，请指出原因并给出修正写法：

    1. 想把 `"web"` 作为单个标签加入空集合，结果写成了：
       ```python
       tags = set()
       tags.update("web")
       ```
    2. 想把 `items = ["py", "go", "py", "rust", "go"]` 去重并保持原顺序输出 `['py', 'go', 'rust']`，结果写成了 `list(set(items))`。

    ??? note "参考解答"

        1. `update` 会遍历传入的可迭代对象，字符串 `"web"` 被拆成 `'w'`、`'e'`、`'b'` 三个单字符元素加入集合。加入单个字符串应使用 `tags.add("web")`，批量加入时应传入列表或元组 `tags.update(["web"])`。
        2. `set(items)` 是无序的，转回 `list` 后无法保证首次出现顺序。改为利用字典保序特性：

        ```python
        items = ["py", "go", "py", "rust", "go"]
        print(list(dict.fromkeys(items)))
        ```

        输出：`['py', 'go', 'rust']`。

??? question "习题 3：检查用户权限是否满足要求"

    接口要求调用方必须具备集合 `required = {"read", "write"}` 中的全部权限，且不能带有集合 `blocked = {"suspended", "deleted"}` 中的任何状态标记。请用集合运算判断给定用户集合 `user_flags = {"read", "write", "verified"}` 是否通过校验。

    ??? note "参考解答"

        ```python
        required = {"read", "write"}
        blocked = {"suspended", "deleted"}
        user_flags = {"read", "write", "verified"}

        has_all_required = required <= user_flags
        not_blocked = user_flags.isdisjoint(blocked)
        print(has_all_required and not_blocked)
        ```

        输出：`True`。

        `required <= user_flags` 判断所需权限是否为当前权限的子集；`isdisjoint` 判断两组标记是否完全没有交集，比 `len(user_flags & blocked) == 0` 更直接，且遇到第一个交集元素就会提前返回。

## 参考资料

- [Python 官方教程：Sets](https://docs.python.org/3/tutorial/datastructures.html#sets)
- [Python 标准库文档：Set Types — `set`, `frozenset`](https://docs.python.org/3/library/stdtypes.html#set-types-set-frozenset)
