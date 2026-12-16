# 字典

本文介绍 Python 字典（`dict`）的创建、增删改查、键存在性判断、合并与遍历方式、键的哈希约束，以及计数与分组等常见写法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

字典是一种**键到值的映射（mapping）**。用名称、编号等键直接查找对应的值，平均时间复杂度为 `O(1)`，不需要像列表那样记下标位置。

## 创建字典与基本读写

字典字面量使用花括号，每一项写作 `键: 值`，项与项之间用逗号隔开。同一个字典中键是唯一的：给已有键赋值会更新旧值，给新键赋值会新增一条记录。

```python
stock = {"apple": 12, "banana": 20}
print(stock["banana"])

stock["apple"] = 15         # 更新已有键
stock["orange"] = 26        # 新增键
print(stock, len(stock))
```

输出：

```text
20
{'apple': 15, 'banana': 20, 'orange': 26} 3
```

除了字面量，还可以通过 `dict()` 构造函数从键值对序列或关键字参数创建字典；空字典写作 `{}` 或 `dict()`：

```python
empty = {}
from_pairs = dict([("host", "127.0.0.1"), ("port", 8080)])
from_kwargs = dict(timeout=5, retries=3)
defaults = dict.fromkeys(["read", "write", "exec"], False)

print(empty)
print(from_pairs)
print(from_kwargs)
print(defaults)
```

输出：

```text
{}
{'host': '127.0.0.1', 'port': 8080}
{'timeout': 5, 'retries': 3}
{'read': False, 'write': False, 'exec': False}
```

需要注意两个细节：

- 如果字面量中出现重复键（例如 `{"a": 1, "a": 2}`），后面的值会覆盖前面的值，结果只有 `{"a": 2}`；
- `dict.fromkeys(keys, value)` 会让所有键共享同一个 `value` 对象。`value` 是 `False`、`0`、`None` 这类不可变值时没问题，但写成 `dict.fromkeys(["a", "b"], [])` 会让两个键指向同一个列表，修改其一会影响另一个。需要独立容器时，改用字典推导式 `{k: [] for k in ["a", "b"]}`。

从 Python 3.7 起，语言规范正式保证字典**保持键的插入顺序**。更新已有键的值不会改变该键的顺序；删除后重新插入则会排到末尾。

## 判断键是否存在与安全读取

当某个键对应的值恰好是 `0`、`""` 或 `None` 时，不能靠判断值的真假来区分“值本身为零”还是“根本没有这条记录”。应显式用 `in` 检查键是否存在：

```python
stock = {"apple": 0, "banana": 20}
for item in ["apple", "pear"]:
    if item in stock:
        print(f"{item}: 库存 {stock[item]}")
    else:
        print(f"{item}: 未建档")
```

输出：

```text
apple: 库存 0
pear: 未建档
```

`in` 和 `not in` 对字典检查的是**键**，而不是值。

直接用 `d[key]` 读取不存在的键会触发 `KeyError`。若希望键不存在时返回一个备用值且**不改动原字典**，使用 `get(key, default=None)`：

```python
stock = {"apple": 12, "banana": 0}
print(stock.get("pear"))        # 找不到默认返回 None
print(stock.get("pear", 0))     # 指定备用值
print("pear" in stock)          # get 不会往字典里插入新键
```

输出：

```text
None
0
False
```

相比之下，`setdefault(key, default=None)` 在键不存在时会把 `default` 写入字典再返回；如果键已经存在，则直接返回原值，不覆盖：

```python
config = {"retries": 3}
print(config.setdefault("retries", 5))  # 键已存在，返回原值 3
print(config.setdefault("timeout", 10)) # 键不存在，写入并返回 10
print(config)
```

输出：

```text
3
10
{'retries': 3, 'timeout': 10}
```

## 删除、更新与合并字典

删除字典中的条目常用三种方式：

- `del d[key]`：直接删除指定键，不存在时触发 `KeyError`；
- `d.pop(key)` / `d.pop(key, default)`：删除指定键并返回原值；若提供了 `default`，键不存在时返回 `default` 而不报错；
- `d.popitem()`：按后进先出顺序删除并返回最后插入的 `(key, value)` 元组，空字典调用会触发 `KeyError`。

```python
headers = {"Host": "example.com", "Accept": "*/*", "X-Trace": "abc"}
trace = headers.pop("X-Trace")
missing = headers.pop("Authorization", None)
last_pair = headers.popitem()

print(trace, missing, last_pair)
print(headers)
```

输出：

```text
abc None ('Accept', '*/*')
{'Host': 'example.com'}
```

合并多个字典时，根据是否希望修改原字典选择不同写法。Python 3.9 起引入了字典并集运算符 `|` 和原地合并运算符 `|=`（PEP 584），发生键冲突时以右侧字典的值为准：

```python
base_cfg = {"host": "localhost", "port": 8000, "debug": False}
override = {"port": 9000, "debug": True}

merged = base_cfg | override    # 创建新字典，base_cfg 不变
print(merged)
print(base_cfg)

base_cfg |= {"timeout": 30}     # 原地更新，等价于 base_cfg.update({"timeout": 30})
print(base_cfg)
```

输出：

```text
{'host': 'localhost', 'port': 9000, 'debug': True}
{'host': 'localhost', 'port': 8000, 'debug': False}
{'host': 'localhost', 'port': 8000, 'debug': False, 'timeout': 30}
```

`update()` 同样执行原地更新，除了接收字典外，还可以接收 `(key, value)` 键值对序列或关键字参数（如 `d.update(port=9000)`）。

常用方法与操作速查：

| 操作 | 作用 | 是否修改原字典 |
| --- | --- | --- |
| `d[k]` | 按键读取，不存在抛 `KeyError` | 否 |
| `d.get(k, default)` | 按键读取，不存在返回 `default` | 否 |
| `d.setdefault(k, default)` | 存在则取值，不存在则写入 `default` 后返回 | 可能修改 |
| `d.pop(k[, default])` | 删除键并返回旧值 | 是 |
| `d.popitem()` | 弹出最后插入的 `(k, v)` | 是 |
| `del d[k]` / `d.clear()` | 删除单个键 / 清空所有键值 | 是 |
| `d.update(other)` / `d \|= other` | 原地合并键值 | 是 |
| `d1 \| d2` | 返回合并后的新字典（右侧优先） | 否 |
| `d.keys()` / `d.values()` / `d.items()` | 返回键、值、键值对的动态视图 | 否 |
| `d.copy()` | 返回浅拷贝 | 否 |

## 遍历与动态视图对象

直接遍历字典时，循环变量依次得到的是**键**；需要同时拿到键和值时使用 `.items()`，只需要值时使用 `.values()`：

```python
scores = {"Alice": 92, "Bob": 85, "Carol": 96}

for name in scores:
    print(name)

for name, score in scores.items():
    print(f"{name}: {score}")

print("总分:", sum(scores.values()))
```

输出：

```text
Alice
Bob
Carol
Alice: 92
Bob: 85
Carol: 96
总分: 273
```

`keys()`、`values()`、`items()` 返回的不是静态列表，而是**字典视图（dictionary views）**。原字典增删键之后，已有视图会立刻反映最新内容；同时，`keys()` 与（当所有值都可哈希时的）`items()` 还支持类似[集合](15-sets.md)的交集 `&`、差集 `-` 等运算：

```python
old_env = {"HOST": "127.0.0.1", "PORT": "8000", "DEBUG": "1"}
new_env = {"HOST": "0.0.0.0", "PORT": "8000", "WORKERS": "4"}

keys_view = old_env.keys()
print("共同键:", sorted(keys_view & new_env.keys()))
print("新增键:", sorted(new_env.keys() - keys_view))
```

输出：

```text
共同键: ['HOST', 'PORT']
新增键: ['WORKERS']
```

注意：**不要在遍历字典的过程中增删键**，否则会抛出 `RuntimeError: dictionary changed size during iteration`。如果需要按条件删除条目，可以先用 `list(d)` 固定一份键快照，或者用字典推导式构建新字典（详见[推导式](../00-language-basics/06-comprehensions.md)）：

```python
prices = {"pen": 5, "eraser": 0, "notebook": 18}
valid = {k: v for k, v in prices.items() if v > 0}
print(valid)
```

输出：

```text
{'pen': 5, 'notebook': 18}
```

## 键的约束与相等规则

字典底层基于哈希表实现，因此对键和值的要求不同：

- **值可以是任意对象**：数字、字符串、列表、另一个字典、函数都可以。
- **键必须可哈希（hashable）**：常见合法键包括 `str`、`int`、`float`、`bool`、`None`，以及只包含可哈希元素的[元组](13-tuples.md)。`list`、`dict`、`set` 这类可变容器不可哈希，用作键会抛出 `TypeError: unhashable type`。

另外，字典判断两个键是否相同，依据的是“哈希值相等且 `==` 为真”。在 Python 中 `1 == 1.0 == True` 且三者哈希值相同，因此它们会被视为**同一个键**：

```python
mixed = {1: "int", True: "bool", 1.0: "float"}
print(mixed)
```

输出：

```text
{1: 'float'}
```

保留的是最先插入的键对象 `1`，值则更新为最后一次赋值的 `"float"`。实际代码中不要在同一个字典里混用 `int` 与 `bool` 作为键。

## 常见模式：计数、分组与嵌套字典

### 频次统计

统计列表中各元素出现次数时，用 `get(key, 0) + 1` 可以避免单独写 `if key in counts` 分支：

```python
events = ["login", "click", "login", "logout", "click", "login"]
counts = {}
for event in events:
    counts[event] = counts.get(event, 0) + 1
print(counts)
```

输出：

```text
{'login': 3, 'click': 2, 'logout': 1}
```

实际工程里也可以直接使用标准库的 `collections.Counter(events)` 完成同类统计。

### 一键多值分组

同一个键在字典里只能对应一个当前值。如果需要保留同一个键对应的多条记录，可以让键对应一个列表：

```python
logs = [("甲", "09:00"), ("乙", "10:00"), ("甲", "15:00")]
visits = {}
for name, timestamp in logs:
    if name not in visits:
        visits[name] = []
    visits[name].append(timestamp)

print(visits)
print(visits.get("丙", []))
print("丙" in visits)
```

输出：

```text
{'甲': ['09:00', '15:00'], '乙': ['10:00']}
[]
False
```

第一次遇到 `"甲"` 时创建空列表，第二次遇到 `"甲"` 时取回原列表并追加。常见错误是把 `visits[name] = []` 直接写在循环开头而不做判断，那样每次都会覆盖旧列表，最终只剩下最后一次记录。

上面的 `if` 初始化也可以写成 `visits.setdefault(name, []).append(timestamp)`，或者使用标准库的 `collections.defaultdict(list)`。

### 浅拷贝与嵌套修改

字典的 `.copy()` 只复制最外层的键值映射；如果值是列表或内层字典，拷贝后的新旧字典仍共享同一个内层对象：

```python
base = {"timeout": 5, "tags": ["v1"]}
clone = base.copy()
clone["timeout"] = 10
clone["tags"].append("beta")

print(base)
print(clone)
```

输出：

```text
{'timeout': 5, 'tags': ['v1', 'beta']}
{'timeout': 10, 'tags': ['v1', 'beta']}
```

修改 `clone["timeout"]` 只影响 `clone`，但往 `clone["tags"]` 追加元素同时改变了 `base["tags"]`。需要彻底隔离嵌套结构时，使用标准库的 `copy.deepcopy(base)`。

更多容器选型与组合用法可参考[容器选择与常用操作](../00-language-basics/04-containers.md)。

## 习题

??? question "习题 1：颜色频次统计与无副作用查询"

    统计列表 `["红", "蓝", "红", "红"]` 中每种颜色出现的次数，存进字典 `counts`。然后查询没有出现过的 `"绿"`，要求得到 `0`，并且查询完成后 `"绿"` 不能出现在 `counts` 中。

    ??? note "参考解答"

        ```python
        counts = {}
        for color in ["红", "蓝", "红", "红"]:
            counts[color] = counts.get(color, 0) + 1

        print(counts.get("绿", 0))
        print("绿" in counts)
        print(counts)
        ```

        输出：

        ```text
        0
        False
        {'红': 3, '蓝': 1}
        ```

        使用 `get("绿", 0)` 可以提供默认值且不修改字典；如果误用 `setdefault("绿", 0)`，会把 `"绿": 0` 写入字典。

??? question "习题 2：按部门归类员工名单"

    给定记录 `records = [("研发", "周明"), ("设计", "林岚"), ("研发", "陈晨"), ("测试", "赵宇")]`，构造字典 `by_dept`，键为部门名称，值为该部门所有员工姓名组成的列表。

    ??? note "参考解答"

        ```python
        records = [("研发", "周明"), ("设计", "林岚"), ("研发", "陈晨"), ("测试", "赵宇")]
        by_dept = {}
        for dept, member in records:
            by_dept.setdefault(dept, []).append(member)

        print(by_dept)
        ```

        输出：

        ```text
        {'研发': ['周明', '陈晨'], '设计': ['林岚'], '测试': ['赵宇']}
        ```

        也可以用显式的 `if dept not in by_dept: by_dept[dept] = []` 后再 `append`，两者效果一致。

??? question "习题 3：合并配置并保持默认配置不变"

    默认配置为 `defaults = {"retries": 3, "timeout": 10, "region": "cn"}`，用户只覆盖了 `user_cfg = {"timeout": 30}`。请生成合并后的新配置 `effective`，确保 `defaults` 未被修改，并说明下面两行代码分别输出什么以及原因：

    ```python
    d = {0: "zero", False: "false"}
    print(len(d), d)
    ```

    ??? note "参考解答"

        合并配置（Python 3.9+）：

        ```python
        defaults = {"retries": 3, "timeout": 10, "region": "cn"}
        user_cfg = {"timeout": 30}
        effective = defaults | user_cfg

        print(effective)
        print(defaults)
        ```

        输出：

        ```text
        {'retries': 3, 'timeout': 30, 'region': 'cn'}
        {'retries': 3, 'timeout': 10, 'region': 'cn'}
        ```

        第二题输出 `1 {0: 'false'}`。因为在 Python 中 `bool` 是 `int` 的子类，`0 == False` 且 `hash(0) == hash(False)`，字典将两者视为同一个键，保留先插入的键 `0` 并把值更新为 `"false"`。

## 参考资料

- [Python 官方教程：Dictionaries](https://docs.python.org/3/tutorial/datastructures.html#dictionaries)
- [Python 标准库文档：Mapping Types — `dict`](https://docs.python.org/3/library/stdtypes.html#mapping-types-dict)
- [PEP 584：Add Union Operators To `dict`](https://peps.python.org/pep-0584/)
- [Python 标准库文档：`collections.Counter` 与 `defaultdict`](https://docs.python.org/3/library/collections.html)
