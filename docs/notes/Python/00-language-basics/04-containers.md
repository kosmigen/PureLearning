# 容器常用操作

本文系统介绍 Python 四种内置容器（`list`、`tuple`、`dict`、`set`）的选型依据、排序与极值计算、字典计数分组与合并、集合运算、保序去重以及常见陷阱。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

同一份业务数据往往对应多种查询需求：按顺序回放用列表，按主键查找用字典，频繁判断某项是否存在用集合。写处理逻辑之前，先明确“接下来要如何读取和更新数据”，再选择合适的容器或组合容器。

## 按访问模式选择容器

| 容器 | 有序性 | 允许重复 | 可变性 | 成员检查 `x in c` | 典型用途 |
| --- | --- | --- | --- | --- | --- |
| `list` | 有序（按位置） | 是 | 可变 | `O(n)` | 动态增删的序列、事件流、待排序数据 |
| `tuple` | 有序（按位置） | 是 | 不可变 | `O(n)` | 固定字段记录、函数多返回值、字典复合键 |
| `dict` | 保持键的插入顺序 | 键唯一、值可重 | 可变 | `O(1)`（按平均） | 键值映射、按名称计数与分组索引 |
| `set` | 无序 | 否 | 可变 | `O(1)`（按平均） | 成员快速判重、集合交并差运算 |

不同问题对应的自然数据结构如下：

| 需要回答的问题 | 合适的写法 | 保留的信息 |
| --- | --- | --- |
| 第三次响应耗时是多少 | `[120, 85, 120][2]` | 顺序与重复记录 |
| 一条记录包含哪两个固定字段 | `("api-1", 85)` | 位置固定的结构化字段 |
| 某台节点累计处理了多少请求 | `{"api-1": 85}` | 节点到累计值的对应关系 |
| 今天一共有哪些节点上报过 | `{"api-1", "api-2"}` | 不重复的节点集合 |

### 可哈希要求

字典的键与集合的元素都必须**可哈希（hashable）**，即对象在生命周期内哈希值不变。`int`、`str`、`float`、`bool`、`None`、`bytes` 以及只包含可哈希元素的 `tuple` 都可以作键；`list`、`dict`、`set` 这类可变容器不可哈希，不能直接放入集合或当作字典键（复合键应转为 `tuple`）。

## 排序与极值

### `sorted()` 与 `list.sort()`

需要保留原列表顺序时，调用内置函数 `sorted()` 返回新列表；确认可以原地修改列表时，调用 `list.sort()`：

```python
latencies = [120, 260, 200]
ranked = sorted(latencies, reverse=True)
print("新列表:", ranked)
print("原列表:", latencies)

latencies.sort()
print("原地排序后:", latencies)
```

输出：

```text
新列表: [260, 200, 120]
原列表: [120, 260, 200]
原地排序后: [120, 200, 260]
```

需要注意两点：

- `sorted()` 接受**任意可迭代对象**（元组、集合、字典键、生成器等），返回值总是新 `list`。
- `list.sort()` 原地修改列表并返回 `None`；写成 `latencies = latencies.sort()` 会把原列表覆盖成 `None`。

### `key` 函数、多条件排序与稳定性

`sorted()`、`list.sort()`、`max()` 和 `min()` 都接受 `key` 函数，比较时以 `key(item)` 的返回值作为依据，结果中仍保留原始元素。Python 的排序算法（Timsort）保证**稳定性**：`key` 值相等的元素，排序后保持它们在原序列中的相对先后顺序。

```python
records = [("Mon", 200), ("Tue", 85), ("Wed", 200)]

def get_count(record: tuple[str, int]) -> int:
    return record[1]

print(sorted(records, key=get_count, reverse=True))
print(max(records, key=get_count))
```

输出：

```text
[('Mon', 200), ('Wed', 200), ('Tue', 85)]
('Mon', 200)
```

- `Mon` 与 `Wed` 计数并列 `200`，由于排序稳定，`Mon` 仍排在 `Wed` 前面；
- `max()` 在并列最大时只返回最先遇到的那一项 `('Mon', 200)`；
- 空序列传给 `max()` / `min()` 会抛 `ValueError`，可传 `default` 参数兜底（如 `max(items, default=None)`）。

需要按多个条件排序时，可以让 `key` 返回元组；当不同字段的升降序方向相反且无法简单取负号（例如字符串降序、数字升序）时，利用排序稳定性分两步排（**先排次要键，再排主要键**）：

```python
tasks = [
    ("billing", 2, "P1"),
    ("auth", 1, "P1"),
    ("cache", 2, "P2"),
    ("audit", 1, "P2"),
]

# 需求：按优先级升序（P1 在前），同优先级按耗时降序
by_duration = sorted(tasks, key=lambda t: t[1], reverse=True)
final_order = sorted(by_duration, key=lambda t: t[2])
for row in final_order:
    print(row)
```

输出：

```text
('billing', 2, 'P1')
('auth', 1, 'P1')
('cache', 2, 'P2')
('audit', 1, 'P2')
```

### 中文字符串的默认排序规则

Python 对字符串默认按 **Unicode 码点**逐字符比较，并不遵循汉字拼音或笔画顺序。例如“乙”（`U+4E59`）的码点小于“甲”（`U+7532`），排序后“乙”会排在“甲”前面：

```python
print(sorted(["甲", "乙", "甲"]))
print(list(dict.fromkeys(["甲", "乙", "甲"])))
```

输出：

```text
['乙', '甲', '甲']
['甲', '乙']
```

如果需要按中文拼音排序，需要借助专门的排序键（如第三方库 `pypinyin` 或系统 `locale` 配置）。

## 字典的统计、分组与合并

### 累加计数：`get()` 与 `collections.Counter`

用字典按类别累计数量时，`d.get(key, 0)` 在键不存在时返回备用值 `0`，且查询本身不会往字典里插入键：

```python
totals = {"auth": 120}
service = "billing"
totals[service] = totals.get(service, 0) + 80
print(totals)
print(totals.get("search", 0))
print(len(totals))
```

输出：

```text
{'auth': 120, 'billing': 80}
0
2
```

如果只需要统计元素频次或取前 K 高频项，标准库的 `collections.Counter` 更直接：

```python
from collections import Counter

events = ["login", "pay", "login", "refund", "login", "pay"]
counts = Counter(events)
print(counts)
print(counts.most_common(2))
```

输出：

```text
Counter({'login': 3, 'pay': 2, 'refund': 1})
[('login', 3), ('pay', 2)]
```

### 一对多分组：`setdefault()` 与 `defaultdict`

直接赋值 `d[k] = v` 只会保留同名键的最后一条记录。要把每组明细都保存下来，通常把值设为列表：

```python
from collections import defaultdict

rows = [("auth", 80), ("billing", 120), ("auth", 65)]

# 方式一：普通字典 + setdefault
history: dict[str, list[int]] = {}
for service, ms in rows:
    history.setdefault(service, []).append(ms)
print(history)

# 方式二：defaultdict(list)（避免每次循环都构造临时空列表）
grouped: defaultdict[str, list[int]] = defaultdict(list)
for service, ms in rows:
    grouped[service].append(ms)
print(dict(grouped))
```

输出：

```text
{'auth': [80, 65], 'billing': [120]}
{'auth': [80, 65], 'billing': [120]}
```

初始化分组字典时，不要写成 `dict.fromkeys(["auth", "billing"], [])`——`fromkeys` 会把同一个列表对象引用赋给所有键，往 `"auth"` 追加数据时 `"billing"` 也会跟着改变：

```python
broken = dict.fromkeys(["auth", "billing"], [])
broken["auth"].append(80)
print(broken)  # 两个键共享同一个列表
```

输出：

```text
{'auth': [80], 'billing': [80]}
```

### 成员检查、动态视图与合并运算符

- `x in d` 只检查 `x` 是否在字典的**键**中（平均 `O(1)`），不检查值；
- `d.keys()`、`d.values()`、`d.items()` 返回**视图对象**，会实时反映字典的后续变化，其中 `d.keys()` 还支持类似集合的交、并、差运算；
- 自 Python 3.9 起，字典支持 `|`（返回合并后的新字典，右侧覆盖左侧同名键）与 `|=`（原地更新，等价于 `.update()`）：

```python
defaults = {"host": "127.0.0.1", "port": 8000, "debug": False}
override = {"port": 9000, "debug": True}

merged = defaults | override
print(merged)
print("host" in merged, 9000 in merged)
print("公共键:", sorted(defaults.keys() & override.keys()))
```

输出：

```text
{'host': '127.0.0.1', 'port': 9000, 'debug': True}
True False
公共键: ['debug', 'port']
```

（集合与键视图的交集结果类型为 `set`，无固定遍历顺序，上面用 `sorted()` 以固定顺序展示。）

## 集合运算与保序去重

### 创建与集合运算

创建空集合必须写 `set()`，因为 `{}` 表示空字典。集合支持数学集合运算，运算符形式要求两侧都是集合，方法形式（如 `.union()`、`.intersection()`）则允许右侧传入列表、元组等任意可迭代对象：

```python
expected = {"auth", "billing", "search"}
online = {"auth", "billing", "metrics"}

print("交集（正常在线）:", sorted(expected & online))
print("差集（缺失服务）:", sorted(expected - online))
print("并集（全部服务）:", sorted(expected | online))
print("对称差（仅单侧出现）:", sorted(expected ^ online))
print("是否全覆盖:", expected <= online)
```

输出：

```text
交集（正常在线）: ['auth', 'billing']
差集（缺失服务）: ['search']
并集（全部服务）: ['auth', 'billing', 'metrics', 'search']
对称差（仅单侧出现）: ['metrics', 'search']
是否全覆盖: False
```

以上四项集合运算的返回值本身都是 `set`，这里用 `sorted()` 固定打印顺序以便核对。

### 去重并保留首次出现顺序

直接调用 `list(set(items))` 会打乱原有顺序。需要保留首次出现次序时，有两种常用写法：

```python
visits = ["B", "A", "B", "C", "A"]

# 方式一：set 判重 + list 保序（也便于按自定义字段去重）
seen = set()
order = []
for name in visits:
    if name not in seen:
        seen.add(name)
        order.append(name)

# 方式二：利用字典保持插入顺序（Python 3.7+ 语言规范保证）
compact = list(dict.fromkeys(visits))

print(order)
print(compact)
```

输出：

```text
['B', 'A', 'C']
['B', 'A', 'C']
```

`dict.fromkeys(visits)` 遇到重复键时不会把键挪到末尾，因此保留的是首次出现的顺序。两种方式都要求去重依据（元素本身或提取出的键）可哈希。如果元素本身是字典等不可哈希对象，则采用方式一，把元素的唯一标识（如 `item["id"]`）放进 `seen`。

## 遍历修改与延伸阅读

在 `for` 循环遍历容器的过程中，不要直接增删当前容器的元素：

- 遍历字典或集合时增删键，会直接抛出 `RuntimeError: dictionary changed size during iteration`；
- 遍历列表时调用 `remove()` 或 `pop()` 会导致下标前移，悄悄跳过紧邻的下一个元素。

需要按条件过滤或变换容器时，优先创建新容器，结合[推导式](06-comprehensions.md)表达更清晰；如需按原位修改列表，先对副本遍历（如 `for x in list(items):`）或用切片替换 `items[:] = [...]`。

各容器的底层内存结构、哈希冲突和更多方法细节见[内置数据类型与容器](../01-language/02-builtin-types.md)。

## 习题

??? question "习题 1：按名称汇总并找出全部并列第一项"

    给定明细列表 `rows = [("A", 3), ("B", 5), ("A", 4), ("C", 7)]`，按名称累计总量，再找出总量并列第一的所有名称（按名称首次出现的顺序返回）；当输入为空列表时返回 `[]`。

    ??? note "参考解答"

        ```python
        def top_names(rows: list[tuple[str, int]]) -> list[str]:
            totals: dict[str, int] = {}
            for name, value in rows:
                totals[name] = totals.get(name, 0) + value
            highest = max(totals.values(), default=None)
            return [name for name, value in totals.items() if value == highest]

        print(top_names([("A", 3), ("B", 5), ("A", 4), ("C", 7)]))
        print(top_names([]))
        ```

        输出：

        ```text
        ['A', 'C']
        []
        ```

        `A` 与 `C` 汇总后均为 `7`。如果只用 `max(totals, key=totals.get)`，只会返回最先出现的 `'A'` 而漏掉 `'C'`；先求最大值 `highest`，再遍历 `totals.items()` 收集所有等于最大值的键，即可同时保留并列项与首次出现顺序。

??? question "习题 2：排查两处常见容器操作陷阱"

    下面代码期望分别记录两个小组的任务，并对第一个小组的任务列表排序。请指出其中的两处错误及原因，并给出修改后的代码：

    ```python
    groups = dict.fromkeys(["backend", "frontend"], [])
    groups["backend"].append("fix-login")
    groups["backend"].append("add-cache")

    sorted_tasks = groups["backend"].sort()
    print(groups)
    print(sorted_tasks)
    ```

    ??? note "参考解答"

        1. `dict.fromkeys(["backend", "frontend"], [])` 把**同一个空列表对象**同时绑定给了两个键，导致往 `"backend"` 添加的任务也会出现在 `"frontend"` 中。应改用字典推导式 `{name: [] for name in ["backend", "frontend"]}` 为每个键创建独立列表；
        2. `list.sort()` 原地排序并返回 `None`，因此 `sorted_tasks` 变成了 `None`。如需保留原顺序并得到新列表，改用 `sorted()`：

        ```python
        groups = {name: [] for name in ["backend", "frontend"]}
        groups["backend"].extend(["fix-login", "add-cache"])

        sorted_tasks = sorted(groups["backend"])
        print(groups)
        print(sorted_tasks)
        ```

        输出：

        ```text
        {'backend': ['fix-login', 'add-cache'], 'frontend': []}
        ['add-cache', 'fix-login']
        ```

??? question "习题 3：对字典列表按字段保序去重并多条件排序"

    有如下接口调用记录，按 `user_id` 去重（保留每个用户首次出现的记录），再按 `score` 从高到低、同分按 `name` 字母升序排列：

    ```python
    logs = [
        {"user_id": 102, "name": "Chen", "score": 88},
        {"user_id": 101, "name": "Alice", "score": 95},
        {"user_id": 102, "name": "Chen", "score": 70},
        {"user_id": 103, "name": "Bob", "score": 95},
    ]
    ```

    ??? note "参考解答"

        因为每条记录是不可哈希的 `dict`，不能直接放进 `set` 或 `dict.fromkeys()`，应使用辅助集合记录已见过的 `user_id`：

        ```python
        logs = [
            {"user_id": 102, "name": "Chen", "score": 88},
            {"user_id": 101, "name": "Alice", "score": 95},
            {"user_id": 102, "name": "Chen", "score": 70},
            {"user_id": 103, "name": "Bob", "score": 95},
        ]

        seen: set[int] = set()
        unique_logs = []
        for row in logs:
            uid = row["user_id"]
            if uid not in seen:
                seen.add(uid)
                unique_logs.append(row)

        ranked = sorted(unique_logs, key=lambda r: (-r["score"], r["name"]))
        for item in ranked:
            print(item)
        ```

        输出：

        ```text
        {'user_id': 101, 'name': 'Alice', 'score': 95}
        {'user_id': 103, 'name': 'Bob', 'score': 95}
        {'user_id': 102, 'name': 'Chen', 'score': 88}
        ```

## 参考资料

- [Python 官方文档：Built-in Types — Sequence, Mapping, Set Types](https://docs.python.org/3/library/stdtypes.html)
- [Python 官方文档：Sorting Techniques (Sorting HOW TO)](https://docs.python.org/3/howto/sorting.html)
- [Python 官方文档：`collections` — Container datatypes](https://docs.python.org/3/library/collections.html)
- [PEP 584 — Add Union Operators To `dict`](https://peps.python.org/pep-0584/)
