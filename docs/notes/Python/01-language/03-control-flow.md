# 控制流与模式匹配

本文记录 Python 的条件分支、`for` 与 `while` 循环及其 `else` 子句、`match - case` 结构化模式匹配、推导式与生成器表达式，以及常用的内置迭代工具。示例基于 Python 3.14（标准语法适用于 Python 3.12+，模式匹配与 `zip(strict=True)` 需 Python 3.10+）。

## 条件分支与提前返回

### `if - elif - else` 与真值判断

Python 使用 `if - elif - else` 构造多路互斥分支（`elif` 可出现任意多次）。解释器自上而下依次对条件做真值测试，命中第一个为真的分支后，执行其代码块并离开整个 `if` 语句。多个互斥条件并列时，应将范围更窄的条件放在前面，并留意边界相等的情形。

条件判断中最常见的混淆发生在 `x is None` 与 `not x` 之间：

| 写法 | 判定为 `True` 的范围 | 适用场景 |
| :--- | :--- | :--- |
| `if x is None:` | 仅当 `x` 是单例对象 `None` | `0`、`0.0`、`""`、`[]`、`False` 属于合法输入，而 `None` 表示未传参或缺失值 |
| `if not x:` | `x` 为任意假值（`None`、`False`、`0`、`0.0`、`""`、`[]`、`{}`、`set()` 等） | 判断容器或字符串是否为空（优于 `len(items) == 0`） |
| `if x:` | `x` 为非空容器、非零数值等真值 | 检查容器非空或布尔标志为真（直接写 `if flag:`，不写 `if flag == True:`） |

```python
def format_discount(discount: float | None) -> str:
    # 若写成 if not discount:，免费的 0.0 折扣会被误判为“未设置折扣”
    if discount is None:
        return "未设置折扣"
    if discount == 0.0:
        return "免费 (0 折)"
    return f"折扣率: {discount:.0%}"

print(format_discount(None))
print(format_discount(0.0))
print(format_discount(0.85))
```

输出：

```text
未设置折扣
免费 (0 折)
折扣率: 85%
```

### 卫语句与提前返回

当函数需要依次校验多个前置条件（如对象非空、账户启用、金额合法、余额足够）时，正向层层嵌套 `if` 会把主干逻辑推向深层缩进。

使用卫语句（Guard Clauses）将异常或边界条件反转并提前 `return` 或 `raise`，可以让正常流程始终停留在最外层缩进：

```python
# 深层嵌套写法：主逻辑被挤压在最内层
def process_payment_nested(user: dict | None, amount: int) -> str:
    if user is not None:
        if user.get("is_active"):
            if amount > 0:
                if user.get("balance", 0) >= amount:
                    return f"扣款成功: {amount}"
                return "余额不足"
            return "金额必须大于 0"
        return "账户已冻结"
    return "用户不存在"

# 卫语句写法：扁平展开前置校验，主路径清晰
def process_payment_flat(user: dict | None, amount: int) -> str:
    if user is None:
        return "用户不存在"
    if not user.get("is_active"):
        return "账户已冻结"
    if amount <= 0:
        return "金额必须大于 0"
    if user.get("balance", 0) < amount:
        return "余额不足"
    return f"扣款成功: {amount}"

alice = {"is_active": True, "balance": 500}
print(process_payment_flat(alice, 200))
print(process_payment_flat(alice, 800))
```

输出：

```text
扣款成功: 200
余额不足
```

### 条件表达式（三元运算符）

Python 的条件表达式（PEP 308）写作 `true_value if condition else false_value`：

- **惰性求值**：先求值 `condition`；为真时只计算并返回 `true_value`，为假时只计算并返回 `false_value`。
- **必须包含 `else`**：缺少 `else` 分支会在语法解析阶段报 `SyntaxError`。
- **结合性与优先级**：条件表达式是右结合的，优先级仅高于 `lambda` 与海象运算符 `:=`。与算术运算符混用时应用括号显式分组。

```python
is_vip = True
base_fee = 100
total = base_fee + (0 if is_vip else 20)
print(total)  # 100
```

虽然 `a if c1 else b if c2 else c` 语法合法（等价于 `a if c1 else (b if c2 else c)`），但多层嵌套会显著降低可读性。超过两路分支时，改用 `if - elif - else` 语句或字典映射表更清晰。

## 循环结构与退出语义 { #for-while-else }

### `for` 循环与 `range()`

Python 的 `for item in iterable:` 由迭代器协议驱动，而非 C 风格的三段式计数循环：

1. 对 `iterable` 调用一次 `iter(iterable)`（触发 `__iter__`）获取迭代器；
2. 每轮循环调用 `next(it)`（触发 `__next__`）并将结果绑定给循环变量；
3. 迭代器耗尽抛出 `StopIteration` 时，`for` 循环自动捕获并正常退出。

需要按等差整数序列迭代时使用内置的 `range(start, stop[, step])`。`range` 不是生成器，而是惰性不可变序列：无论区间跨度多大，内存中只保存 `start`、`stop`、`step` 三个整数，占用恒定的 `O(1)` 空间；同时 `len(r)`、下标访问 `r[i]`、切片 `r[a:b]` 以及整数成员检测 `x in r` 均通过公式直接计算，时间复杂度均为 `O(1)`。

```python
import sys

huge_range = range(0, 10**18, 7)
small_range = range(10)

print(sys.getsizeof(huge_range) == sys.getsizeof(small_range))  # True
print(huge_range[100])                                          # 700
print(7_000_000_000_007 in huge_range)                          # True
print(list(range(10, 0, -3)))                                   # [10, 7, 4, 1]
```

### `while` 循环与流式读取

`while condition:` 适用于事先无法确定迭代次数的场景，例如流式分块读取、轮询或数值收敛。配合海象运算符 `:=`（PEP 572），可以把“读取并判断是否到达末尾”合并到循环头中，避免在循环外与循环末尾重复读取代码：

```python
import io

buffer = io.BytesIO(b"abcdefghij")
chunks: list[bytes] = []
while chunk := buffer.read(4):
    chunks.append(chunk)

print(chunks)  # [b'abcd', b'efgh', b'ij']
```

编写网络重试、图结构回溯或数值迭代的 `while` 循环时，应显式设置最大迭代次数或超时上限，防止异常输入导致死循环。

### `break`、`continue`、`pass` 与跳出多层循环

| 关键字 | 行为说明 | 注意事项 |
| :--- | :--- | :--- |
| `break` | 立即终止并跳出最内层的 `for` 或 `while` 循环，同时跳过该循环的 `else` 子句 | 只能跳出一层循环，Python 不支持带标签的 `break label` |
| `continue` | 跳过本轮循环体剩余语句，直接进入下一轮迭代 | 简单过滤场景优先考虑推导式或生成器 |
| `pass` | 空操作占位语句，执行时无任何效果 | 用于语法要求有代码块但暂不实现的位置；也可用省略号 `...` 占位 |

需要在多层嵌套循环中命中目标后立即全部退出时，常见做法有三种：

1. **提取为独立函数并直接 `return`**（首选）：职责单一且能立刻退出任意层嵌套；
2. **用 `itertools.product` 展平笛卡尔积**：将多层坐标循环合并为单层循环，一个 `break` 即可退出；
3. **抛出异常**：仅在确实表示错误中止路径时使用。

```python
from itertools import product

matrix = [
    [1, 4, 7],
    [2, 5, 8],
    [3, 6, 9],
]

target = 5
found_coord: tuple[int, int] | None = None
for r, c in product(range(len(matrix)), range(len(matrix[0]))):
    if matrix[r][c] == target:
        found_coord = (r, c)
        break

print(found_coord)  # (1, 1)
```

### 循环的 `else` 子句

`for` 与 `while` 循环末尾都可以附带可选的 `else:` 子句。语义上可将它理解为 **`no-break`**：只有当循环没有因为 `break` 而提前退出时，才会执行 `else` 块。

| 循环结束方式 | 是否执行 `else` 子句 |
| :--- | :--- |
| 自然耗尽所有元素（含空输入零次迭代）或 `while` 条件变为假 | 执行 |
| 循环体内执行 `break` | 不执行 |
| 循环体内执行 `return` 或抛出未捕获异常 | 不执行（直接离开当前控制流） |

当需要在循环中区分“中途命中并跳出”与“全部遍历完仍未命中”时，`for - else` 可以省去额外的布尔标志变量（如 `found = False`）：

```python
def find_first_prime(numbers: list[int]) -> int | None:
    for n in numbers:
        if n < 2:
            continue
        for factor in range(2, int(n**0.5) + 1):
            if n % factor == 0:
                break
        else:
            # 内层循环未发生 break，说明 n 没有真因子
            return n
    return None

print(find_first_prime([4, 6, 8, 9, 13, 15, 17]))  # 13
print(find_first_prime([4, 6, 8, 9]))              # None
```

如果函数在命中目标时只需要直接 `return result`，循环结束后写 `return None` 通常比先 `break` 再靠 `else` 分流更短、更易读。

## 结构化模式匹配（`match - case`） { #match-case }

### 基本机制与 `switch` 的区别

Python 3.10 引入了结构化模式匹配（PEP 634 / 635 / 636）。`match` 和 `case` 属于软关键字（Soft Keywords），在非匹配语句中仍可作为普通变量名使用。

与 C / Java 的标量跳转表 `switch` 不同，`match - case` 用于按数据结构形状校验、检查类型并解构变量：

| 对比项 | C / Java `switch` | Python `match` |
| :--- | :--- | :--- |
| 匹配对象 | 单一标量相等比较 | 字面量、序列、映射、类实例及任意嵌套结构 |
| 变量绑定 | 不支持 | 原生解构并绑定内部元素或属性 |
| 穿透（Fall-through） | 默认穿透，需手写 `break` | 不穿透；命中首个 `case` 执行完毕即离开，多值合并用 `\|` |
| 守卫条件 | 不支持 | 支持 `case pattern if condition:` 动态二次过滤 |
| 无匹配行为 | 跳转 `default` 或跳过 | 静默跳过，兜底分支写作 `case _:` |

### 字面量、捕获、通配符与或模式

- **字面量模式**：支持数值、字符串、字节串、布尔值和 `None`。其中 `True`、`False`、`None` 按身份（`is`）比较，其余数值与字符串按值（`==`）比较。
- **变量捕获模式**：不带点号 `.` 的裸标识符（如 `case other_code:`）会无条件匹配当前值，并将其绑定到外层作用域的局部变量中。
- **通配符模式 `_`**：无条件匹配任意值，但不绑定变量名。
- **或模式 `|`**（OR Pattern）：连接多个备选子模式（如 `case 401 | 403:`）。若子模式包含变量绑定，`|` 两侧必须绑定完全相同的变量名集合。

```python
def describe_http_status(code: int) -> str:
    match code:
        case 200 | 201 | 204:
            return "Success"
        case 400:
            return "Bad Request"
        case 401 | 403:
            return "Auth Error"
        case other_code:
            return f"Unhandled status: {other_code}"

print(describe_http_status(201))  # Success
print(describe_http_status(403))  # Auth Error
print(describe_http_status(502))  # Unhandled status: 502
```

### 序列模式与映射模式

- **序列模式（`[p1, p2]` 或 `(p1, p2)`）**：方括号与圆括号在模式中语义完全等价，均匹配任意 `collections.abc.Sequence`（如 `list`、`tuple`、`range`），但明确排除 `str`、`bytes` 与 `bytearray`，防止把单个字符串拆成字符序列。默认要求长度严格相等；使用 `*rest` 可将剩余元素捕获为 `list`，使用 `*_` 则忽略任意数量的剩余元素。
- **映射模式（`{"k1": p1, "k2": p2}`）**：匹配任意映射（如 `dict`），键必须是字面量或带点号的属性值。映射模式默认采用**部分键匹配**——只要指定的键存在且对应值匹配即通过，多余键会被自动忽略。需要收集剩余键值对时可在末尾加 `**extra`（不能写 `**_`）。

```python
def handle_event(event: object) -> str:
    match event:
        case ["quit", reason]:
            return f"Quit: {reason}"
        case ["rm", first_file, *other_files]:
            return f"Remove {1 + len(other_files)} files (first={first_file})"
        case {"type": "click", "coord": (x, y), **extra}:
            return f"Click at ({x}, {y}), extra_keys={sorted(extra)}"
        case _:
            return "Unknown event"

print(handle_event(("quit", "user_exit")))
print(handle_event(["rm", "a.log", "b.log", "c.log"]))
print(handle_event({"type": "click", "coord": (10, 20), "timestamp": 170000, "button": "left"}))
```

输出：

```text
Quit: user_exit
Remove 3 files (first=a.log)
Click at (10, 20), extra_keys=['button', 'timestamp']
```

### 类模式与 `__match_args__`

类模式 `ClassName(attr=pattern, ...)` 首先执行 `isinstance(subject, ClassName)` 检查，再匹配其属性：

- **关键字属性模式**：如 `Point(x=0, y=y_val)`，适用于任何拥有对应属性的对象。
- **位置属性模式**：简写为 `Point(0, y_val)` 时，目标类必须定义 `__match_args__` 元组来声明位置与属性名的映射顺序。`@dataclass` 和 `typing.NamedTuple` 会按字段声明顺序自动生成 `__match_args__`。
- **内置类型的单位置模式**：`int(n)`、`str(s)`、`float(f)`、`dict(d)` 等内置类型支持直接按位置把匹配到的对象自身绑定给括号内变量，便于在混合结构中做类型校验与提取。需留意 `bool` 是 `int` 的子类，外部 JSON 中的 `True` 也会匹配 `int(n)`；若要严格排除布尔值，可在守卫中加上 `type(n) is int`。

```python
from dataclasses import dataclass

@dataclass
class Point:
    x: int
    y: int

def classify_point(pt: object) -> str:
    match pt:
        case Point(0, 0):
            return "Origin"
        case Point(0, y):
            return f"On Y-axis (y={y})"
        case Point(x=x, y=y) if x == y:
            return f"On diagonal (x=y={x})"
        case Point(x, y):
            return f"Point({x}, {y})"
        case _:
            return "Not a Point"

print(Point.__match_args__)         # ('x', 'y')
print(classify_point(Point(0, 8)))  # On Y-axis (y=8)
print(classify_point(Point(5, 5)))  # On diagonal (x=y=5)
```

### `as` 子模式绑定与 `if` 守卫条件

当既要校验子结构又要保留其整体（或记录 `|` 中具体命中的值）时，可使用 `pattern as name`。守卫条件 `case pattern if condition:` 按两阶段执行：先尝试模式匹配并绑定捕获变量，随后在变量生效的上下文中计算 `condition`；若守卫结果为 `False`，解释器放弃当前分支并继续尝试后续 `case`。

```python
from dataclasses import dataclass

@dataclass
class Point:
    x: int
    y: int

def parse_packet(packet: dict) -> str:
    match packet:
        case {
            "version": ("v1" | "v2") as ver,
            "points": [Point(x1, y1) as first_pt, *_],
        } if x1 >= 0 and y1 >= 0:
            return f"{ver}: valid first point {first_pt}"
        case _:
            return "Invalid packet"

print(parse_packet({"version": "v2", "points": [Point(3, 4), Point(5, 6)]}))
print(parse_packet({"version": "v1", "points": [Point(-1, 4)]}))
```

输出：

```text
v2: valid first point Point(x=3, y=4)
Invalid packet
```

### 裸名称捕获与带点号常量匹配

模式匹配中最容易误写的陷阱，是用裸常量名做等值比较。若在外部定义了 `ADMIN = 1` 后写成 `case ADMIN:`，由于 `ADMIN` 不含点号 `.`，Python 会将其解释为变量捕获模式：不仅会无条件匹配并覆盖局部变量 `ADMIN`，后面如果还有其他 `case`，还会直接报 `SyntaxError: name capture 'ADMIN' makes remaining patterns unreachable`。

要按已有常量的值做相等比较（Value Pattern），名称必须包含点号 `.`，通常通过 `Enum` 枚举成员、类属性或模块属性来表达：

```python
from enum import IntEnum

class Role(IntEnum):
    ADMIN = 1
    EDITOR = 2
    GUEST = 3

def check_permission(role_id: int) -> str:
    match role_id:
        case Role.ADMIN:
            return "Full Access"
        case Role.EDITOR:
            return "Write Access"
        case Role.GUEST:
            return "Read Only"
        case _:
            return "Access Denied"

print(check_permission(1))   # Full Access
print(check_permission(99))  # Access Denied
```

## 推导式与生成器表达式 { #comprehensions }

### 四种推导语法

Python 提供三种容器推导式和一种生成器表达式。圆括号 `(expr for x in it)` 生成的是惰性生成器，Python 没有“元组推导式”，需要构造元组时应写 `tuple(expr for x in it)`。

| 类型 | 语法形式 | 返回类型 | 求值方式 |
| :--- | :--- | :--- | :--- |
| 列表推导式 | `[expr for x in iterable if cond]` | `list` | 立即求值，保留全部结果 |
| 集合推导式 | `{expr for x in iterable if cond}` | `set` | 立即求值，按哈希自动去重 |
| 字典推导式 | `{k: v for x in iterable if cond}` | `dict` | 立即求值，构造或反转键值映射 |
| 生成器表达式 | `(expr for x in iterable if cond)` | `generator` | 惰性求值，逐个按需产出 |

相比手动创建空列表再循环 `.append()`，列表推导式在字节码层面使用专用指令（`LIST_APPEND`）操作栈顶容器，省去了每次迭代查找 `.append` 属性的开销。

```python
words = ["  Apple ", "banana", "APPLE", "Cherry ", "ha"]

cleaned_list = [w.strip().lower() for w in words if len(w.strip()) > 2]
unique_set = {w.strip().lower() for w in words if len(w.strip()) > 2}

code_to_name = {200: "OK", 404: "Not Found", 500: "Internal Error"}
name_to_code = {name: code for code, name in code_to_name.items()}

print(cleaned_list)        # ['apple', 'banana', 'apple', 'cherry']
print(sorted(unique_set))  # ['apple', 'banana', 'cherry']
print(name_to_code["Not Found"])  # 404
```

### 过滤、映射、多重循环与作用域隔离

- **右侧 `if` 过滤 vs 左侧 `if - else` 映射**：写在 `for` 右侧的 `if cond` 用于过滤元素，结果长度 `<=` 原序列；写在 `for` 左侧的 `a if cond else b` 是条件表达式，用于逐项转换，结果长度与原序列一致。
- **多重 `for` 顺序**：从左到右的书写顺序与等价嵌套 `for` 循环从外层到内层的顺序一致。
- **作用域隔离与 PEP 709**：Python 3 中推导式循环变量处于独立作用域，不会覆盖外层同名变量（在推导式内用海象运算符 `:=` 绑定的变量除外，它会按规范穿透到外层作用域）。从 Python 3.12（PEP 709）开始，列表、字典和集合推导式会直接内联编译到外层函数帧中，省去临时函数调用开销，同时保持循环变量隔离。

```python
nums = [1, 2, 3, 4]
filtered = [n for n in nums if n % 2 == 0]
mapped = ["even" if n % 2 == 0 else "odd" for n in nums]

matrix = [[1, 2], [3, 4], [5, 6]]
flattened = [item for row in matrix for item in row]

x = "outer"
squares = [x * x for x in range(4)]

print(filtered)   # [2, 4]
print(mapped)     # ['odd', 'even', 'odd', 'even']
print(flattened)  # [1, 2, 3, 4, 5, 6]
print(x, squares) # outer [0, 1, 4, 9]
```

### 生成器表达式的惰性计算

处理大文件、海量数据流，或只需将结果直接交给 `sum()`、`max()`、`any()`、`"".join()` 等消费函数时，生成器表达式避免了一次性构建中间列表：

- **恒定内存**：无论序列规模多大，生成器对象本身只占 `O(1)` 栈帧状态内存（约 200 字节）。
- **一次性消费**：生成器遍历耗尽后再次迭代会得到空结果。
- **省略内层括号**：作为函数唯一实参时，可直接写作 `sum(x * x for x in range(5))`。

```python
import sys

list_comp = [x * x for x in range(10_000)]
gen_expr = (x * x for x in range(10_000))

print(sys.getsizeof(list_comp), sys.getsizeof(gen_expr))
print(sum(x * x for x in range(5)))

g = (n for n in [1, 2, 3])
print(list(g), list(g))  # 第二次遍历为空
```

输出（字节数因平台和 Python 版本略有差异）：

```text
85176 208
30
[1, 2, 3] []
```

### 推导式的可读性边界

当逻辑满足以下任意情况时，应退回普通 `for` 循环或拆分辅助函数：

- 包含超过两个 `for` / `if` 子句，或折行后仍难以一眼看出数据流向；
- 内部需要 `try - except` 异常处理或多步中间变量计算；
- 仅为了执行副作用（如 `[print(x) for x in items]` 或写库）——这既违背推导式构造容器的语义，也会额外分配一个填满 `None` 的列表。

## 常用内置迭代工具 { #pythonic-enumerate-zip-any-all }

### `enumerate`：同时获取索引与元素

需要元素序号时，用 `enumerate(iterable, start=0)` 替代 `for i in range(len(items)):`。`enumerate` 是惰性迭代器，适用于集合、文件流和生成器等不支持下标的对象；传入 `start=1` 可直接生成从 1 开始的编号。

```python
tasks = ["build", "test", "deploy"]
for idx, task in enumerate(tasks, start=1):
    print(f"#{idx}: {task}")
```

输出：

```text
#1: build
#2: test
#3: deploy
```

### `zip`：并行配对与 `strict=True`

`zip(*iterables, strict=False)` 按位置惰性配对多个可迭代对象，产出元组 `(a_i, b_i, ...)`：

- **长度不一致检查（PEP 618，Python 3.10+）**：默认 `strict=False` 会在最短序列耗尽时静默截断。若输入长度理应一致（如表头与数据行），传入 `strict=True` 会在完整迭代结束发现长度不等时立即抛出 `ValueError`；需要向最长序列看齐并用默认值补齐时，使用 `itertools.zip_longest(..., fillvalue=None)`。
- **常见组合**：`dict(zip(keys, values, strict=True))` 构造字典；`zip(*matrix, strict=True)` 完成二维矩阵转置。

```python
headers = ["id", "username", "role"]
row_data = [101, "alice", "admin"]
print(dict(zip(headers, row_data, strict=True)))

matrix_2x3 = [
    [1, 2, 3],
    [4, 5, 6],
]
transposed_3x2 = [list(col) for col in zip(*matrix_2x3, strict=True)]
print(transposed_3x2)

try:
    list(zip(headers, [102, "bob"], strict=True))
except ValueError as exc:
    print(f"ValueError: {exc}")
```

输出：

```text
{'id': 101, 'username': 'alice', 'role': 'admin'}
[[1, 4], [2, 5], [3, 6]]
ValueError: zip() argument 2 is shorter than argument 1
```

### `reversed` 与 `sorted`

- **`reversed(seq)`**：对任意序列或实现了 `__reversed__()` 的对象（Python 3.8+ 包括 `dict` 及其视图）返回 `O(1)` 零拷贝反向迭代器，比切片复制 `seq[::-1]` 更节省内存。
- **`sorted(iterable, *, key=None, reverse=False)`**：每个元素在整个排序过程中只调用一次 `key(item)`。按字典键或对象属性排序时，`operator.itemgetter` / `operator.attrgetter` 比手写 `lambda` 更简洁。需要混合升降序时，可对数值键取负号，或利用排序算法（Python 3.11+ 为 Powersort，稳定排序）先按次要键排、再按主要键排。

```python
from operator import itemgetter

steps = {"first": 1, "second": 2, "third": 3}
print(list(reversed(steps)))  # ['third', 'second', 'first']

candidates = [
    {"name": "Charlie", "score": 90},
    {"name": "Alice", "score": 95},
    {"name": "Bob", "score": 90},
]
# 先按 score 降序，同分时按 name 升序
ranked = sorted(candidates, key=lambda c: (-c["score"], c["name"]))
print([c["name"] for c in ranked])  # ['Alice', 'Bob', 'Charlie']

by_name = sorted(candidates, key=itemgetter("name"))
print([c["name"] for c in by_name])  # ['Alice', 'Bob', 'Charlie']
```

### `any`、`all` 与 `next` 的短路查找

`any(iterable)` 和 `all(iterable)` 配合生成器表达式可替代带布尔标志位的循环判断，并支持短路求值：

| 函数 | 语义 | 短路时机 | 空可迭代对象返回值 |
| :--- | :--- | :--- | :--- |
| `any(it)` | 至少一个元素为真 | 遇到首个真值立即返回 `True` | `False` |
| `all(it)` | 所有元素均为真 | 遇到首个假值立即返回 `False` | `True`（空真，Vacuous Truth） |

配合 `next(generator, default)` 还可以按条件惰性取出第一个命中项，无需遍历剩余元素：

```python
visited = 0

def is_positive(n: int) -> bool:
    global visited
    visited += 1
    return n > 0

data = [10, 20, -5, 30, 40]
# 传入生成器表达式，检查到 -5 即短路返回，30 与 40 不会被求值
print(all(is_positive(x) for x in data), visited)  # False 3

# 仅取第一个满足条件的元素，未命中返回默认值
first_negative = next((x for x in data if x < 0), None)
print(first_negative)  # -5
```

需要注意两点：一是把列表推导式传给 `all([...])` 或 `any([...])` 会先算完所有元素，丧失短路效果；二是 `all([])` 返回 `True`，若业务逻辑要求“非空且全部满足”，应显式写作 `bool(items) and all(cond for x in items)`。

## 习题

??? question "习题 1：使用卫语句与 `any()` 重构深层嵌套校验函数"

    下面的密码强度校验函数存在 4 层 `if - else` 嵌套与手工布尔标志位循环：

    ```python
    def validate_password_legacy(pwd: str | None) -> tuple[bool, str]:
        if pwd is not None:
            if len(pwd) >= 8:
                has_space = False
                for ch in pwd:
                    if ch.isspace():
                        has_space = True
                        break
                if not has_space:
                    has_upper = False
                    has_digit = False
                    for ch in pwd:
                        if ch.isupper():
                            has_upper = True
                        if ch.isdigit():
                            has_digit = True
                    if has_upper and has_digit:
                        return True, "OK"
                    else:
                        return False, "必须同时包含大写字母和数字"
                else:
                    return False, "不能包含空白字符"
            else:
                return False, "长度不能少于 8 位"
        else:
            return False, "密码不能为 None"
    ```

    请使用卫语句与 `any()` + 生成器表达式重构为扁平实现 `validate_password`，保持所有校验规则和返回文案不变。

    ??? note "参考解答"

        将外围条件逐一反转并提前返回，再用 `any()` 替代标志位循环：

        ```python
        def validate_password(pwd: str | None) -> tuple[bool, str]:
            if pwd is None:
                return False, "密码不能为 None"
            if len(pwd) < 8:
                return False, "长度不能少于 8 位"
            if any(ch.isspace() for ch in pwd):
                return False, "不能包含空白字符"
            if not (any(ch.isupper() for ch in pwd) and any(ch.isdigit() for ch in pwd)):
                return False, "必须同时包含大写字母和数字"
            return True, "OK"

        for sample in [None, "Ab1", "Abcdefg 1", "abcdefgh1", "SecurePass2026"]:
            print(repr(sample), "->", validate_password(sample))
        ```

        输出：

        ```text
        None -> (False, '密码不能为 None')
        'Ab1' -> (False, '长度不能少于 8 位')
        'Abcdefg 1' -> (False, '不能包含空白字符')
        'abcdefgh1' -> (False, '必须同时包含大写字母和数字')
        'SecurePass2026' -> (True, 'OK')
        ```

??? question "习题 2：用 `match - case` 实现算术表达式 AST 求值器"

    已知三种使用 `@dataclass` 定义的表达式节点：`Num(value)`、`UnaryOp(op, operand)` 和 `BinOp(op, left, right)`。请使用 `match - case` 实现递归求值函数 `evaluate(node) -> float`：

    - 支持一元运算 `"+"`、`"-"` 与二元运算 `"+"`、`"-"`、`'*'`、`"/"`；
    - 要求 `Num` 的 `value` 为 `int` 或 `float`（且排除 `bool`）；
    - 遇到除法且右操作数求值为 `0` 时抛出 `ZeroDivisionError("除数不能为 0")`；
    - 遇到未知节点或不支持的运算符时抛出 `ValueError`。

    ??? note "参考解答"

        `@dataclass` 自动生成 `__match_args__`，支持按位置解构。在 `Num` 分支中配合 `not isinstance(val, bool)` 排除布尔值：

        ```python
        from dataclasses import dataclass

        @dataclass
        class Num:
            value: int | float

        @dataclass
        class UnaryOp:
            op: str
            operand: "Expr"

        @dataclass
        class BinOp:
            op: str
            left: "Expr"
            right: "Expr"

        type Expr = Num | UnaryOp | BinOp

        def evaluate(node: Expr) -> float:
            match node:
                case Num((int() | float()) as val) if not isinstance(val, bool):
                    return float(val)
                case UnaryOp("+", operand):
                    return +evaluate(operand)
                case UnaryOp("-", operand):
                    return -evaluate(operand)
                case BinOp("+", left, right):
                    return evaluate(left) + evaluate(right)
                case BinOp("-", left, right):
                    return evaluate(left) - evaluate(right)
                case BinOp("*", left, right):
                    return evaluate(left) * evaluate(right)
                case BinOp("/", left, right):
                    divisor = evaluate(right)
                    if divisor == 0.0:
                        raise ZeroDivisionError("除数不能为 0")
                    return evaluate(left) / divisor
                case _:
                    raise ValueError(f"不支持的表达式节点: {node!r}")

        # -(2 + 3) * 4 / 2 => -10.0
        tree = BinOp("/", BinOp("*", UnaryOp("-", BinOp("+", Num(2), Num(3))), Num(4)), Num(2))
        print(evaluate(tree))  # -10.0
        ```

??? question "习题 3：结合 `enumerate`、`zip(strict=True)` 与 `for - else` 校验表格导入"

    编写函数 `parse_table(headers, rows, required_col)`：

    1. 用 `enumerate(rows, start=1)` 追踪从 1 开始的行号；
    2. 用 `dict(zip(headers, row, strict=True))` 组装每行字典（列数不符自动报 `ValueError`）；
    3. 若某行 `required_col` 为 `None` 或 `""`，记录行号并 `break`，在循环外抛出 `ValueError(f"第 {failed_line} 行缺失必填字段: {required_col}")`；
    4. 仅当全部行通过校验时，在循环的 `else` 分支中返回记录列表。

    ??? note "参考解答"

        ```python
        def parse_table(
            headers: list[str],
            rows: list[list[object]],
            required_col: str,
        ) -> list[dict[str, object]]:
            records: list[dict[str, object]] = []
            failed_line: int | None = None

            for line_no, row in enumerate(rows, start=1):
                record = dict(zip(headers, row, strict=True))
                if record.get(required_col) in (None, ""):
                    failed_line = line_no
                    break
                records.append(record)
            else:
                return records

            raise ValueError(f"第 {failed_line} 行缺失必填字段: {required_col}")

        cols = ["id", "email", "dept"]
        print(parse_table(cols, [[1, "alice@example.com", "R&D"]], required_col="email"))
        ```

        当传入 `[[1, "alice@example.com", "R&D"], [2, "", "QA"]]` 时，第二行触发 `break` 跳过 `else`，抛出 `ValueError: 第 2 行缺失必填字段: email`。

## 参考资料

- [Python 官方文档：More Control Flow Tools](https://docs.python.org/3/tutorial/controlflow.html)
- [Python 官方文档：Compound statements](https://docs.python.org/3/reference/compound_stmts.html)
- [PEP 636 – Structural Pattern Matching: Tutorial](https://peps.python.org/pep-0636/)
- [PEP 618 – Add Optional Length-Checking To zip](https://peps.python.org/pep-0618/)
- [PEP 709 – Inlined comprehensions](https://peps.python.org/pep-0709/)
