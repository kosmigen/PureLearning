# 基础语法与对象模型

本文记录 Python 的源码组织规则、名字绑定与对象身份、可变性、拷贝机制以及常见运算符的求值规则。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 源码结构与基本语法

### 编码、注释与文档字符串

Python 3 默认按 **UTF-8** 解码 `.py` 源文件（PEP 3120），通常不需要在文件开头写 `# -*- coding: utf-8 -*-`。如果源码确实使用其他编码，必须在第一行或第二行放置编码声明注释。

Python 提供两类文本说明机制：**注释（Comments）**与**文档字符串（Docstrings，PEP 257）**，两者在编译期和运行期的处理方式完全不同：

| 特性 | 单行注释 `# ...` | 文档字符串 `"""..."""` |
| :--- | :--- | :--- |
| 语法位置 | 任意行首或语句末尾 | 模块、类、函数或方法体内的第一条语句 |
| 编译器处理 | 词法分析阶段直接丢弃，不进入字节码 | 作为字符串字面量保留，绑定到对象的 `__doc__` 属性 |
| 运行期可见性 | 不可见 | 可通过 `obj.__doc__`、`help(obj)`、`inspect.getdoc(obj)` 读取 |
| 常见用途 | 解释实现意图与局部细节 | 说明接口契约（功能、参数、返回值、可能抛出的异常） |

```python
import inspect


def calculate_discount(price: float, rate: float = 0.1) -> float:
    """计算折后价格。

    Args:
        price: 商品原价（非负）。
        rate: 折扣率，取值范围 [0.0, 1.0]。

    Returns:
        保留两位小数的折后金额。
    """
    # 编译期会剥离此行注释
    return round(price * (1.0 - rate), 2)


print(calculate_discount(100.0, 0.15))
print(inspect.getdoc(calculate_discount).splitlines()[0])
```

输出：

```text
85.0
计算折后价格。
```

不要用三引号字符串充当普通多行注释。如果 `"""..."""` 不在模块、类或函数的第一条语句位置，它只是未绑定名字的字符串表达式语句；多行注释应按 PEP 8 在每行开头使用 `#`。

### 标识符命名、硬关键字与软关键字

Python 标识符遵循 Unicode 标准（PEP 3131，UAX #31 `XID_Start` / `XID_Continue`）：首字符必须是字母或下划线 `_`，后续字符可为字母、数字或下划线，且区分大小写。常见 PEP 8 命名约定如下：

- **模块、包、函数、方法、普通变量**：`snake_case`（如 `user_count`）
- **类名与异常名**：`PascalCase`（如 `HttpClientError`）
- **模块级常量**：`UPPER_SNAKE_CASE`（如 `MAX_RETRY_LIMIT`）
- **单前导下划线 `_internal`**：约定为内部实现细节，`from module import *` 不会导入
- **双前导下划线 `__private`**：在类 `Foo` 内部触发名称改写（Name Mangling），重写为 `_Foo__private`，避免子类意外覆盖同名属性
- **双前导与双后置下划线 `__dunder__`**：保留给 Python 数据模型的特殊方法或系统属性（如 `__init__`、`__name__`），业务代码不应自行发明新的 dunder 名称

Python 3.12–3.14 包含 **35 个硬关键字**与 **4 个软关键字**：

| 类别 | 数量 | 包含关键字 | 语法约束 |
| :--- | :--- | :--- | :--- |
| 硬关键字（`keyword.kwlist`） | 35 | `False`, `None`, `True`, `and`, `as`, `assert`, `async`, `await`, `break`, `class`, `continue`, `def`, `del`, `elif`, `else`, `except`, `finally`, `for`, `from`, `global`, `if`, `import`, `in`, `is`, `lambda`, `nonlocal`, `not`, `or`, `pass`, `raise`, `return`, `try`, `while`, `with`, `yield` | 任何上下文中都不能作为普通标识符 |
| 软关键字（`keyword.softkwlist`） | 4 | `match`, `case`, `_`（Python 3.10+ 模式匹配）；`type`（Python 3.12+ 类型别名语句 `type Point = tuple[float, float]`） | 仅在特定语法位置充当关键字，其余位置仍可作为合法标识符 |

```python
import keyword

print("硬关键字数:", len(keyword.kwlist))
print("软关键字:", keyword.softkwlist)

match = "regex_result"
print(keyword.iskeyword("async"), keyword.issoftkeyword("type"), type(match).__name__)
```

输出：

```text
硬关键字数: 35
软关键字: ['_', 'case', 'match', 'type']
True True str
```

### 缩进、物理行与逻辑行

Python 不使用花括号划分代码块，而是由词法分析器根据缩进变化生成 `INDENT` 与 `DEDENT` 词法标记来界定层级。PEP 8 规定每级缩进使用 **4 个空格**；Python 3 中混用 Tab 与空格会直接抛出 `TabError`。

解释器将源码区分为两层行概念：

- **物理行（Physical Line）**：源码中以换行符（`\n` 或 `\r\n`）结束的一行文本。
- **逻辑行（Logical Line）**：合并续行后生成一个 `NEWLINE` 标记的完整语句单元。

合并多个物理行有两种方式：

- **括号隐式续行（推荐）**：在未闭合的 `()`、`[]`、`{}` 内部，换行会被忽略，且行末可以直接写 `#` 注释。
- **反斜杠 `\` 显式续行（不推荐）**：在物理行末尾放置 `\`；若 `\` 后多出空格或注释，会直接触发 `SyntaxError`。

```python
age = 25
is_active = True
is_frozen = False

is_eligible = (
    18 <= age < 60      # 年龄位于有效区间
    and is_active       # 账户已激活
    and not is_frozen   # 未被冻结
)
print(is_eligible)
```

输出：

```text
True
```

### 表达式与语句的边界

在 Python 语法树（AST）中，**表达式（Expression）**与**语句（Statement）**严格区分：

- **表达式**：求值并产出一个对象引用，例如 `1 + 2`、`x > 0`、`len(s)`、列表推导式、条件表达式 `a if cond else b` 以及赋值表达式 `y := f()`。表达式可以嵌套在另一个表达式中，也可以作为函数实参传递。
- **语句**：执行动作或控制流转移，本身不产出值，例如赋值语句 `x = 1`、`if` / `for` / `while`、`def`、`class`、`import`、`return`、`del`。语句不能出现在需要表达式的位置（`if (x = 1):` 会报 `SyntaxError`）。

当一个表达式单独占据一条逻辑行时（例如 `items.append(1)` 或文档字符串），AST 会把它包装成表达式语句（`ast.Expr`），在非交互模式下求值后丢弃结果：

```python
import ast

expr_tree = ast.parse("x + 1", mode="eval")
stmt_tree = ast.parse("x = 1", mode="exec")
print(type(expr_tree.body).__name__)
print(type(stmt_tree.body[0]).__name__)
```

输出：

```text
BinOp
Assign
```

## 名字绑定与对象身份 { #_4 }

要判断一条语句会影响哪些变量，先区分它改变了名字的绑定目标，还是修改了已有对象的内部状态。

### 名字到对象的绑定模型

在 C/C++ 等静态语言中，`int b = a;` 通常会把值复制到 `b` 对应的独立内存槽位。而在 Python 中，命名空间维护的是从**名字（字符串）**到**堆中对象引用（`PyObject*`）**的映射：

- 对象分配在堆内存中；
- 赋值语句 `a = expr` 总是先计算右侧表达式得到一个对象，再将左侧名字 `a` 绑定到该对象；
- `b = a` 不会复制对象内容，只是让 `b` 指向与 `a` 相同的对象（形成别名）。

```python
a = [10, 20]
b = a
b.append(30)
print("a:", a, "同一对象:", a is b)
```

输出：

```text
a: [10, 20, 30] 同一对象: True
```

### 对象三要素：身份、类型与值

CPython 中每个对象都带有 `PyObject` 头部（包含引用计数 `ob_refcnt` 与类型指针 `ob_type`），任何对象自创建起都具备三个要素：

| 要素 | 获取方式 | 生命周期内的可变性 | 说明 |
| :--- | :--- | :--- | :--- |
| 身份标识（Identity） | `id(obj)` | 不可变 | 对象存活期间的唯一整数标识（CPython 中为内存地址） |
| 类型（Type） | `type(obj)` | 原则上不可变 | 指向所属类对象，决定支持哪些运算与方法 |
| 值（Value） | 对象自身与属性 | 取决于类型 | 值可就地修改的为可变对象，创建后不可修改的为不可变对象 |

> 只有当两个对象的生命周期重叠（同时存活）时，`id()` 才保证互不相同。如果一个临时对象刚被创建并立即销毁，后续新建的对象可能复用刚才释放的内存地址，因此不要拿已销毁对象的历史 `id()` 做比较。

```python
x = []
y = []
print("同时存活:", id(x) != id(y))
```

### 身份比较（`is`）与值比较（`==`）

`is` 与 `==` 在判定标准、底层机制和重载能力上完全不同：

| 对比维度 | 身份比较 `a is b` / `a is not b` | 值比较 `a == b` / `a != b` |
| :--- | :--- | :--- |
| 判定标准 | 是否为内存中同一个对象（`id(a) == id(b)`） | 两个对象的逻辑值是否相等 |
| 底层机制 | 直接比较 `PyObject*` 指针，复杂度 `O(1)` | 调用 `a.__eq__(b)`（返回 `NotImplemented` 时尝试 `b.__eq__(a)`），复杂度可能为 `O(n)` |
| 能否重载 | 不能重载 | 可通过定义 `__eq__` 重载 |
| 适用场景 | 单例判断（`x is None`、`x is not None`、自定义哨兵对象） | 数值、字符串、容器及业务对象的值比较 |

```python
list_a = [1, 2, 3]
list_b = [1, 2, 3]
result = None

print("值相等:", list_a == list_b)
print("同一对象:", list_a is list_b)
print("判空:", result is None)
```

输出：

```text
值相等: True
同一对象: False
判空: True
```

### 小整数缓存与字符串驻留的 `is` 陷阱

有时在交互式环境里 `a = 100; b = 100; a is b` 返回 `True`，换成 `1000` 却可能返回 `False`。这源于 CPython 的两项内存复用实现：

1. **小整数缓存池**：CPython 启动时预先创建 `[-5, 256]` 闭区间内的整数单例对象，落在该区间的整数求值会复用同一个对象。
2. **字符串驻留与同代码块常量合并**：CPython 会自动驻留形似标识符的 ASCII 短字符串，且同一个代码块内相同的不可变字面量会在编译期合并到同一常量表槽位（`co_consts`）。需要手动驻留动态字符串以加速字典键比较时，可调用 `sys.intern()`。

```python
import sys

x = int("256")
y = int("256")
m = int("1000")
n = int("1000")
print("256:", x == y, x is y)
print("1000:", m == n, m is n)

s1 = "".join(["hello", "!", "world"])
s2 = "".join(["hello", "!", "world"])
print("动态字符串:", s1 == s2, s1 is s2)
print("强制驻留后:", sys.intern(s1) is sys.intern(s2))
```

输出：

```text
256: True True
1000: True False
动态字符串: True False
强制驻留后: True
```

缓存范围与驻留策略属于解释器实现细节，不同版本和不同代码块之间都可能变化。Python 3.8+ 对 `x is 100` 或 `s is "abc"` 这类字面量身份比较会发出 `SyntaxWarning`。比较数值、字符串和容器内容始终使用 `==`。

### `del` 语句与引用计数

`del x` 并不是直接销毁对象，而是从当前命名空间删除名字 `x`（或从容器中删除某个元素/属性引用），使目标对象的引用计数减 1。只有当引用计数归零（或不可达循环引用被分代垃圾回收器回收）时，对象才会真正释放。

```python
import sys

data = [1, 2, 3]
alias = data
before = sys.getrefcount(data)

del data
after = sys.getrefcount(alias)

print("alias 仍可用:", alias)
print("引用计数减少:", before - after)
```

输出：

```text
alias 仍可用: [1, 2, 3]
引用计数减少: 1
```

在模块顶层调用 `sys.getrefcount(data)` 时，传参本身会临时增加 1 次引用（上面 `before` 为 `3`，`after` 为 `2`）；而在 Python 3.14 的函数局部作用域中，字节码 `LOAD_FAST_BORROW` 会采用借用引用，同样的代码在函数内测得的绝对值会各少 1（`2` 和 `1`），但 `del` 导致的引用计数差值始终为 `1`。因此不要在业务逻辑中依赖 `sys.getrefcount()` 的具体绝对数值。

## 可变性与原地修改 { #mutability }

### 不可变类型与重新绑定

**不可变对象（Immutable Object）**创建后内部值不可更改，常见的内置不可变类型包括 `int`、`float`、`bool`、`complex`、`str`、`bytes`、`tuple`、`frozenset`。

对不可变对象执行 `s = s + " 3.14"` 或 `x = x + 1` 时，实际发生的是**重新绑定（Rebinding）**：右侧先构造出新对象，左侧名字改指新对象，原有对象以及其他指向它的别名都不受影响：

```python
s1 = "python"
s2 = s1
orig_id = id(s1)

s1 = s1 + " 3.14"
print("s1:", s1, "s2:", s2, "id 已变化:", id(s1) != orig_id)
```

输出：

```text
s1: python 3.14 s2: python id 已变化: True
```

### 可变类型与就地修改

**可变对象（Mutable Object）**支持在不改变自身身份（`id()` 不变）的前提下直接修改内部状态，常见的内置可变类型包括 `list`、`dict`、`set`、`bytearray` 以及绝大多数自定义类实例。就地修改会立即对所有别名可见：

```python
shared_tags = ["python", "backend"]
other_ref = shared_tags
orig_id = id(shared_tags)

shared_tags.append("async")
print("other_ref:", other_ref, "id 未变:", id(shared_tags) == orig_id)
```

输出：

```text
other_ref: ['python', 'backend', 'async'] id 未变: True
```

标准库容器遵循命令-查询分离习惯：就地修改方法（如 `list.append()`、`list.extend()`、`list.sort()`、`list.reverse()`、`dict.update()`、`set.add()`）统一返回 `None`，用以提示调用方修改发生在原对象上。不要写成 `items = items.sort()`，否则会把 `items` 覆盖成 `None`。

### 增量赋值（`+=`）在可变与不可变对象上的区别

`a += b` 在字节码层面优先调用原地加法 `__iadd__`，仅当类型未实现 `__iadd__` 时才回退到 `a = a.__add__(b)`：

| 目标对象类型 | 底层调用路径 | `id(a)` 是否变化 | 对别名 `alias = a` 的影响 |
| :--- | :--- | :--- | :--- |
| 不可变对象（`int`、`str`、`tuple` 等） | 无 `__iadd__`，回退为 `a = a.__add__(b)` | 变化（创建新对象并重新绑定） | 无影响（`alias` 仍指向旧对象） |
| 可变对象（`list`、`bytearray` 等） | 调用 `a = a.__iadd__(b)`（列表中等价于 `extend(b)` 并返回 `self`） | 不变（就地扩容修改） | 同步变化（`alias` 看到新增元素） |

```python
t1 = (1, 2)
t2 = t1
t1 += (3, 4)                    # tuple 无 __iadd__，新建元组并重新绑定 t1
print("tuple:", t1, t2, t1 is t2)

l1 = [1, 2]
l2 = l1
l1 += (3, 4)                    # list 调用 __iadd__，原地扩展且接受任意可迭代对象
print("list :", l1, l2, l1 is l2)
```

输出：

```text
tuple: (1, 2, 3, 4) (1, 2) False
list : [1, 2, 3, 4] [1, 2, 3, 4] True
```

### 不可变容器包含可变元素

“元组不可变”的精确含义是：**元组每个槽位保存的对象引用不能增删或替换**，但它并不限制槽位指向的对象本身是否可变。

如果元组内部包含列表等可变元素，不仅内层列表可以就地修改，整个元组也会变得不可哈希（`tuple` 的可哈希性采用递归判定，对含列表的元组调用 `hash()` 会抛出 `TypeError: unhashable type: 'list'`）：

```python
record = ("user_01", ["read", "write"])
before_id = id(record[1])

record[1].append("admin")
print("append 后:", record, "列表 id 未变:", id(record[1]) == before_id)

try:
    record[1] += ["owner"]
except TypeError as err:
    print("捕获异常:", err)

print("异常后列表内容:", record[1])
```

输出：

```text
append 后: ('user_01', ['read', 'write', 'admin']) 列表 id 未变: True
捕获异常: 'tuple' object does not support item assignment
异常后列表内容: ['read', 'write', 'admin', 'owner']
```

`record[1] += ["owner"]` 既抛出异常又改掉了列表，原因在于它分两步执行：第一步调用 `list.__iadd__` 已经把 `"owner"` 原地追加进列表；第二步试图把返回值写回 `record[1]`，触发 `tuple.__setitem__` 报错。

### 函数可变默认参数陷阱

函数参数的默认值在执行 `def` 定义函数时求值**一次**，而不是每次调用重新创建。如果把列表、字典等可变对象直接写成默认值，所有省略该参数的调用都会共享同一个对象：

```python
def add_tag_bad(tag: str, tags: list[str] = []) -> list[str]:
    tags.append(tag)
    return tags


print(add_tag_bad("python"))
print(add_tag_bad("typing"))    # 意外保留了上一次调用追加的 "python"


def add_tag_good(tag: str, tags: list[str] | None = None) -> list[str]:
    result = [] if tags is None else tags
    result.append(tag)
    return result


print(add_tag_good("python"))
print(add_tag_good("typing"))
```

输出：

```text
['python']
['python', 'typing']
['python']
['typing']
```

需要每次调用都获得独立的新可变容器时，应使用 `None` 作为默认占位值并在函数体内初始化。

## 引用、浅拷贝与深拷贝 { #_6 }

只需要再起一个名字指向现有对象时用赋值；需要独立增删外层元素时用浅拷贝；需要彻底隔离多层嵌套可变对象时，显式复制涉及修改的层级或使用 `copy.deepcopy()`。

下面的例子同时对比了别名、浅拷贝与深拷贝在一次内层修改和一次外层追加后的差异：

```python
from copy import deepcopy

cart = [["茶"], ["书"]]
alias = cart
outer = cart.copy()
snapshot = deepcopy(cart)

cart[0].append("杯")
cart.append(["笔"])

print("alias   :", alias)
print("outer   :", outer)
print("snapshot:", snapshot)
print("outer 与 cart 共享外层/内层:", outer is cart, outer[0] is cart[0])
```

输出：

```text
alias   : [['茶', '杯'], ['书'], ['笔']]
outer   : [['茶', '杯'], ['书']]
snapshot: [['茶'], ['书']]
outer 与 cart 共享外层/内层: False True
```

如果把 `cart[0].append("杯")` 换成 `cart[0] = ["杯"]`，替换发生在外层列表的索引 `0` 槽位上，`outer[0]` 仍会保持为原来的 `["茶"]`。

### 序列重复 `*` 初始化嵌套列表的共享引用问题

对序列执行 `seq * n` 不会克隆内部元素，只是将原有的元素引用重复 `n` 份。对不可变元素（如 `[0] * 3`），给某个槽位赋值 `row[0] = 9` 属于重新绑定，不会影响其他槽位；但如果用 `[[0] * 3] * 3` 初始化二维列表，外层 3 个槽位全部指向同一个内层列表：

```python
bad_grid = [[0] * 3] * 3
bad_grid[0][1] = 99
print("重复引用:", bad_grid)

good_grid = [[0] * 3 for _ in range(3)]
good_grid[0][1] = 99
print("推导式  :", good_grid)
```

输出：

```text
重复引用: [[0, 99, 0], [0, 99, 0], [0, 99, 0]]
推导式  : [[0, 99, 0], [0, 0, 0], [0, 0, 0]]
```

使用列表推导式 `[[0] * 3 for _ in range(3)]` 时，每次迭代都会重新求值 `[0] * 3`，从而分配 3 个独立的内层列表。

### 浅拷贝的实现方式与不可变对象优化

**浅拷贝（Shallow Copy）**只分配新的外层容器，容器内部各个槽位仍然保存原对象的引用：

| 拷贝方式 | 示例 | 说明 |
| :--- | :--- | :--- |
| 容器 `.copy()` 方法 | `lst.copy()`, `d.copy()`, `s.copy()` | 语义明确，适用于 `list`、`dict`、`set` |
| 类型构造器 | `list(lst)`, `dict(d)`, `set(s)` | 可同时完成类型转换与浅拷贝 |
| 全切片语法 | `lst[:]` | 仅适用于序列；对 `list` 创建新列表，对 `tuple` / `str` 直接返回原对象 |
| 通用浅拷贝函数 | `copy.copy(obj)` | 通用接口，支持实现了 `__copy__` 协议的自定义类 |

对于 `tuple`、`str`、`int`、`frozenset` 等不可变对象，浅拷贝不会浪费内存创建重复副本，而是直接返回原对象本身：

```python
import copy

t = (1, 2, 3)
print(copy.copy(t) is t, tuple(t) is t, t[:] is t)
```

输出：

```text
True True True
```

### 深拷贝（`copy.deepcopy`）与 `memo` 机制

`copy.deepcopy(obj)` 会递归遍历对象引用图，为每一层可变容器和自定义对象创建新的副本。为了处理循环引用（如列表包含自身）并保留对象图内部原有的共享拓扑，`deepcopy(x, memo=None)` 维护了一个以 `{id(原对象): 新克隆对象}` 为映射的 `memo` 字典：

1. 克隆某个对象前，先检查 `id(obj)` 是否已登记在 `memo` 中；
2. 若已存在，直接返回已创建的新对象引用，既避免了无限递归（`RecursionError`），又还原了原有的引用关系；
3. 如果元组递归地只包含不可变元素（如 `(1, "a", (2, 3))`），`deepcopy` 同样会直接复用原对象。

```python
import copy

cycle_list: list[object] = [1, 2]
cycle_list.append(cycle_list)

cloned = copy.deepcopy(cycle_list)
print("是新对象:", cloned is not cycle_list)
print("保留自引用拓扑:", cloned[2] is cloned)

pure_tuple = (1, "hello", (2, 3))
print("纯不可变元组复用:", copy.deepcopy(pure_tuple) is pure_tuple)
```

输出：

```text
是新对象: True
保留自引用拓扑: True
纯不可变元组复用: True
```

### 自定义拷贝协议：`__copy__` 与 `__deepcopy__`

如果自定义类同时持有需要独立克隆的业务状态（如历史记录列表）以及应当共享或不可复制的资源（如数据库连接、线程锁），可以实现 `__copy__(self)` 和 `__deepcopy__(self, memo)` 定制拷贝策略：

```python
import copy


class TaskContext:
    def __init__(self, db_conn: object, history: list[str]) -> None:
        self.db_conn = db_conn
        self.history = history

    def __copy__(self) -> "TaskContext":
        return type(self)(self.db_conn, self.history)

    def __deepcopy__(self, memo: dict[int, object]) -> "TaskContext":
        new_obj = type(self).__new__(type(self))
        memo[id(self)] = new_obj  # 先登记 memo，防止属性回指自身导致无限递归
        new_obj.db_conn = self.db_conn
        new_obj.history = copy.deepcopy(self.history, memo)
        return new_obj


shared_db = object()
ctx1 = TaskContext(shared_db, ["init"])
ctx2 = copy.deepcopy(ctx1)
ctx2.history.append("step_1")

print("共享连接:", ctx1.db_conn is ctx2.db_conn)
print("ctx1.history:", ctx1.history)
print("ctx2.history:", ctx2.history)
```

输出：

```text
共享连接: True
ctx1.history: ['init']
ctx2.history: ['init', 'step_1']
```

## 运算符与求值规则

### 除法、地板除与取模恒等式

Python 3 的除法与取模在负数场景下与 C/Java 有两点关键差异：

1. **真除法 `/` 与地板除 `//`**：
   - `/` 始终返回 `float`，即使能整除也是如此（`4 / 2` 为 `2.0`）。
   - `//` 执行向负无穷（`-∞`）方向向下取整，而不是 C/Java 的向零截断。两个操作数均为 `int` 时返回 `int`，任一操作数为 `float` 时返回 `float`（如 `7.0 // 2` 为 `3.0`）。
2. **取模 `%` 与 `divmod()`**：
   Python 始终满足恒等式 `(a // b) * b + (a % b) == a`，且非零余数 `a % b` 的符号始终与**除数 `b`** 一致（C/Java 中与被除数 `a` 一致）。内置函数 `divmod(a, b)` 一次返回 `(a // b, a % b)`。

| 表达式 | Python（向 `-∞` 地板除，余数同除数） | C / Java（向 `0` 截断，余数同被除数） | 恒等式校验 |
| :--- | :--- | :--- | :--- |
| `7 // 3`, `7 % 3` | `2`, `1` | `2`, `1` | `2 * 3 + 1 == 7` |
| `-7 // 3`, `-7 % 3` | `-3`, `2` | `-2`, `-1` | `(-3) * 3 + 2 == -7` |
| `7 // -3`, `7 % -3` | `-3`, `-2` | `-2`, `1` | `(-3) * (-3) + (-2) == 7` |
| `-7 // -3`, `-7 % -3` | `2`, `-1` | `2`, `-1` | `2 * (-3) + (-1) == -7` |

```python
print(4 / 2, type(4 / 2).__name__)
print(divmod(-7, 3))
print(divmod(7, -3))
```

输出：

```text
2.0 float
(-3, 2)
(-3, -2)
```

正因为 `n > 0` 时 `a % n` 恒定落在 `[0, n - 1]` 区间内，实现环形缓冲区或游标回绕时直接写 `(idx - 1) % n` 即可，不必像 C 语言那样补写 `(idx - 1 + n) % n`。

### 位运算、成员检测与链式比较

- **位运算符**：包括 `&`（按位与）、`|`（按位或）、`^`（按位异或）、`~`（按位取反）、`<<`（左移）、`>>`（右移）。由于 Python 的 `int` 是任意精度整数，按位取反遵循补码恒等式 `~x == -(x + 1)`（例如 `~5 == -6`）。
- **成员运算符 `in` / `not in`**：优先调用容器的 `__contains__` 方法。`set` 和 `dict` 基于哈希表，平均复杂度为 `O(1)`；`list`、`tuple`、`str` 基于线性扫描，复杂度为 `O(n)`。高频查找应优先转换为 `set`。
- **链式比较**：Python 支持把任意比较运算符（`<`, `<=`, `>`, `>=`, `==`, `!=`, `is`, `is not`, `in`, `not in`）串联，如 `a < b <= c`。它等价于 `a < b and b <= c` 并具备短路特性，同时**保证中间表达式 `b` 只求值一次**：

```python
calls = 0


def compute() -> int:
    global calls
    calls += 1
    return 15


print("比较结果:", 10 < compute() <= 20)
print("调用次数:", calls)
```

输出：

```text
比较结果: True
调用次数: 1
```

### 真值测试与 `and` / `or` 短路求值

任何对象都可以直接放进 `if` / `while` 条件或布尔运算。`bool(x)` 按以下顺序判定真假：

1. 优先调用 `x.__bool__()`（必须返回 `bool`）；
2. 未定义 `__bool__()` 时回退调用 `x.__len__()`，返回 `0` 视为 `False`，非零视为 `True`；
3. 两者均未定义时，自定义类实例默认视为 `True`。

内置类型中只有以下值在布尔上下文中为假值（Falsy），其余皆为真值（Truthy）：

- 常量：`None`、`False`
- 各类数值零：`0`、`0.0`、`0j`、`Decimal(0)`、`Fraction(0, 1)`
- 空容器与空区间：`""`、`b""`、`()`、`[]`、`{}`、`set()`、`frozenset()`、`range(0)`

与 `not x` 始终返回 `bool` 不同，`and` 和 `or` **返回决定最终真假结果的原始操作数本身**：

| 表达式 | 等价逻辑 | 短路规则 | 示例结果 |
| :--- | :--- | :--- | :--- |
| `x and y` | `x if not x else y` | `x` 为假则直接返回 `x`，否则求值并返回 `y` | `[] and "hi"` → `[]`；`"hi" and 123` → `123` |
| `x or y` | `x if x else y` | `x` 为真则直接返回 `x`，否则求值并返回 `y` | `"admin" or "guest"` → `"admin"`；`"" or "guest"` → `"guest"` |

```python
print([] and "unreachable")
print("valid" and [1, 2])
print("" or "default_name")
```

输出：

```text
[]
[1, 2]
default_name
```

用 `x or default` 提供默认值存在零值陷阱：当 `0`、`0.0` 或 `""` 是合法业务值（如 `user_timeout = 0`）时，`user_timeout or 30` 会将其错误替换为 `30`。如果只希望在 `None` 时回退默认值，应显式写成 `30 if user_timeout is None else user_timeout`。

### 海象运算符（`:=` 赋值表达式）

Python 3.8 引入的海象运算符 `NAME := expr`（PEP 572）是一个**表达式**：它把右侧结果绑定给 `NAME`，同时把该值作为整个表达式的结果返回。

常见适用场景包括：

1. 在 `if` / `elif` 条件中保存正则匹配或查找结果并在分支体内复用；
2. 在 `while chunk := stream.read(4096):` 中把读取与循环终止判断写在一起；
3. 在推导式中同时过滤并复用高开销函数的返回值，避免重复调用；
4. 在 `any()` / `all()` 推导式中保留命中的首个元素。

使用 `:=` 需要留意两条规则：

- **语法位置与优先级**：不能作为不加括号的顶层单独语句（`a := 1` 报 `SyntaxError`）；同时 `:=` 的优先级低于所有比较运算符，因此 `if (n := len(items)) > 10:` 必须加括号（省略括号会被解析为 `n := (len(items) > 10)`，把布尔值赋给 `n`）。
- **推导式作用域穿透**：推导式里的普通循环变量局限于推导式内部作用域，但 `:=` 绑定的名字会穿透到外层的函数或模块作用域（因此在 `class` 类体顶层的推导式中使用 `:=` 会报 `SyntaxError`）。

```python
import re

log_line = "ERROR [2026-11-25] Code=503 Service Unavailable"
if (m := re.search(r"Code=(\d+)", log_line)) is not None:
    print("状态码:", int(m.group(1)))

raw_scores = [" 85 ", "40", " 92 ", "58"]
passed = [val for s in raw_scores if (val := int(s.strip())) >= 60]
print("通过分数:", passed, "外层可见的 val:", val)
```

输出：

```text
状态码: 503
通过分数: [85, 92] 外层可见的 val: 58
```

### 运算符优先级与 `**` 结合方向

Python 绝大多数二元运算符是**左结合**的，唯独**幂运算符 `**` 是右结合**的，且 `**` 的优先级**高于左侧的一元正负号，低于右侧的一元正负号**。按优先级从高到低整理如下：

| 优先级（高 → 低） | 类别 | 运算符 | 结合性与要点 |
| :--- | :--- | :--- | :--- |
| 1 | 括号与容器字面量 | `(...)`, `[...]`, `{...}` | 显式控制求值顺序 |
| 2 | 属性、下标切片、调用 | `x.attr`, `x[i]`, `x(args)` | 左结合 |
| 3 | 协程等待 | `await x` | — |
| 4 | 幂运算 | `**` | 右结合：`2 ** 3 ** 2 == 512`；高于左侧负号：`-3 ** 2 == -9` |
| 5 | 一元正负号、按位取反 | `+x`, `-x`, `~x` | 紧邻 `**` 右侧时优先结合：`2 ** -1 == 0.5` |
| 6 | 乘、除、地板除、取模、矩阵乘 | `*`, `/`, `//`, `%`, `@` | 左结合 |
| 7 | 加、减 | `+`, `-` | 左结合 |
| 8 | 位移 | `<<`, `>>` | 左结合，低于加减：`1 << 2 + 1 == 8` |
| 9–11 | 按位与 → 异或 → 或 | `&` → `^` → `\|` | 依次递减，左结合 |
| 12 | 比较、成员与身份 | `<`, `<=`, `>`, `>=`, `==`, `!=`, `is`, `is not`, `in`, `not in` | 同优先级，连续出现时触发链式比较 |
| 13–15 | 布尔逻辑非 → 与 → 或 | `not` → `and` → `or` | `True or False and False` 结果为 `True` |
| 16 | 条件表达式 | `x if cond else y` | 右结合 |
| 17 | 匿名函数 | `lambda args: expr` | — |
| 18 | 赋值表达式 | `:=` | 表达式中优先级最低，混用时通常需要加括号 |

```python
print("右结合:", 2 ** 3 ** 2)
print("左负号 vs 括号:", -3 ** 2, (-3) ** 2)
print("右负号:", 2 ** -1)
print("逻辑优先级:", True or False and False)
```

输出：

```text
右结合: 512
左负号 vs 括号: -9 9
右负号: 0.5
逻辑优先级: True
```

## 习题

??? question "习题 1：判断浅拷贝与 `+=` 在嵌套配置字典中的结果"

    分析下面代码执行后，`base_config` 的四个键各自是什么值，为什么？如果要让 `dev_config` 与 `prod_config` 完全隔离，该如何修改？

    ```python
    base_config = {
        "retries": 3,
        "env": {"LOG_LEVEL": "INFO"},
        "allow_hosts": ["127.0.0.1"],
        "middlewares": ("auth", "cors"),
    }

    dev_config = base_config.copy()
    prod_config = base_config.copy()

    dev_config["retries"] += 2
    dev_config["env"]["LOG_LEVEL"] = "DEBUG"
    dev_config["allow_hosts"] += ["localhost"]
    prod_config["middlewares"] += ("rate_limit",)
    ```

    ??? note "参考解答"

        执行后 `base_config` 的各字段状态为：

        - `base_config["retries"]` 仍为 `3`：`int` 不可变，`+=` 新建整数 `5` 并重新绑定了 `dev_config["retries"]`；
        - `base_config["env"]` 变为 `{"LOG_LEVEL": "DEBUG"}`：`.copy()` 是浅拷贝，内层字典共享同一个对象，原地修改会影响所有副本；
        - `base_config["allow_hosts"]` 变为 `["127.0.0.1", "localhost"]`：内层列表同样共享，且列表的 `+=` 调用 `__iadd__` 就地扩展原列表；
        - `base_config["middlewares"]` 仍为 `("auth", "cors")`：`tuple` 不可变，`+=` 新建元组并重新绑定到 `prod_config["middlewares"]`。

        要彻底隔离所有嵌套字段，改用 `copy.deepcopy(base_config)`：

        ```python
        import copy

        dev_config = copy.deepcopy(base_config)
        prod_config = copy.deepcopy(base_config)
        ```

??? question "习题 2：修复 `or` 零值陷阱并用 `:=` 消除重复计算"

    下面的 `clean_and_scale` 函数有两处问题：一是当调用方传入合法系数 `scale=0.0` 时，`scale or 1.0` 会错误回退为 `1.0`；二是列表推导式对每行数据调用了两次 `parse_metric`。请修复这两个问题。

    ```python
    def parse_metric(raw: str) -> float | None:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            return None
        return float(stripped)


    def clean_and_scale(raw_lines: list[str], scale: float | None = None) -> list[float]:
        factor = scale or 1.0
        return [parse_metric(line) * factor for line in raw_lines if parse_metric(line) is not None]
    ```

    ??? note "参考解答"

        使用 `is None` 判断是否缺省，并在推导式过滤子句中用海象运算符 `:=` 绑定一次解析结果：

        ```python
        def parse_metric(raw: str) -> float | None:
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                return None
            return float(stripped)


        def clean_and_scale(raw_lines: list[str], scale: float | None = None) -> list[float]:
            factor = 1.0 if scale is None else scale
            return [
                val * factor
                for line in raw_lines
                if (val := parse_metric(line)) is not None
            ]


        sample = [" 10.0 ", "# comment", "  ", "25.0"]
        print(clean_and_scale(sample))
        print(clean_and_scale(sample, scale=2.0))
        print(clean_and_scale(sample, scale=0.0))
        ```

        输出：

        ```text
        [10.0, 25.0]
        [20.0, 50.0]
        [0.0, 0.0]
        ```

??? question "习题 3：利用取模恒等式实现环形游标移动"

    给定非空列表 `items`、当前索引 `current_idx` 和任意整数步长 `step`（可正可负，例如 `-1` 或 `-10`），编写函数 `move_circular_cursor(items, current_idx, step) -> tuple[int, str]` 返回移动后的新索引与对应元素。计算新索引时不使用任何 `if / else` 或循环。

    ??? note "参考解答"

        因为当 `n = len(items) > 0` 时，Python 的取模运算结果始终落在 `[0, n - 1]` 区间内，无论 `current_idx + step` 多小都能直接回绕：

        ```python
        def move_circular_cursor(
            items: list[str], current_idx: int, step: int
        ) -> tuple[int, str]:
            if not items:
                raise ValueError("items 不能为空列表")
            new_idx = (current_idx + step) % len(items)
            return new_idx, items[new_idx]


        commands = ["git status", "git add .", "git commit", "git push"]
        print(move_circular_cursor(commands, 0, -1))
        print(move_circular_cursor(commands, 1, -10))
        print(move_circular_cursor(commands, 2, 3))
        ```

        输出：

        ```text
        (3, 'git push')
        (3, 'git push')
        (1, 'git add .')
        ```

## 参考资料

- [Python 官方文档：Lexical analysis（词法分析）](https://docs.python.org/3/reference/lexical_analysis.html)
- [Python 官方文档：Data model（数据模型）](https://docs.python.org/3/reference/datamodel.html)
- [Python 官方文档：Expressions（表达式与运算符优先级）](https://docs.python.org/3/reference/expressions.html)
- [Python 官方文档：`copy` — 浅拷贝与深拷贝](https://docs.python.org/3/library/copy.html)
- [PEP 572 — Assignment Expressions](https://peps.python.org/pep-0572/)
