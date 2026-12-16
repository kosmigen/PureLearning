# 数据模型与特殊方法

本文记录 Python 数据模型与双下划线特殊方法（Dunder Methods）的查找机制，涵盖对象创建与释放、文本与字节表示、相等性与哈希契约、排序与真值协议、容器与序列协议、运算符重载以及可调用实例。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 数据模型与特殊方法查找机制

### 协议驱动的统一接口

Python 的内置函数与语法糖（`len(x)`、`x[i]`、`for item in x`、`a + b`）通过约定好的特殊方法与对象协作。设计自定义类型时，只需实现调用方需要的最小协议集合，就能直接融入标准库与内置语法。

例如，下面的 `Playlist` 只定义了 `__len__` 和 `__getitem__`，就已经具备长度查询、索引、切片、遍历以及布尔真值判断能力：

```python
class Playlist:
    def __init__(self, names: list[str]) -> None:
        self._names = tuple(names)

    def __len__(self) -> int:
        return len(self._names)

    def __getitem__(self, index: int | slice):
        return self._names[index]

songs = Playlist(["序曲", "终章"])
print(len(songs), songs[-1])        # 2 终章
print(list(songs), songs[:1])       # ['序曲', '终章'] ('序曲',)
print(bool(Playlist([])))           # False
```

这段代码体现了三条默认回退规则：

- 未定义 `__iter__` 时，迭代会退回序列协议，从下标 `0` 依次取值直到捕获 `IndexError`（若越界时不抛 `IndexError` 而一直返回默认值，遍历将无法终止）；
- 未定义 `__bool__` 时，`bool()` 自动回退到 `len(obj) != 0`；
- 切片直接转发给底层元组时结果也是 `tuple`；若希望 `songs[:1]` 仍然返回 `Playlist`，需显式判断 `isinstance(index, slice)` 并构造新实例。

### 内置操作与 CPython 类型槽位

业务代码中应始终调用顶层内置函数 `len(obj)`、`repr(obj)`，而不是直接写 `obj.__len__()` 或 `obj.__repr__()`。

在 CPython 底层，每个类型对象（`PyTypeObject`）都维护一组固定偏移的 C 函数指针槽位（Type Slots）：

- 对于 `list`、`dict`、`str` 等内置类型，`len(x)` 直接以 `O(1)` 读出 `PyVarObject.ob_size` 字段，不走属性字典查找；
- 对于自定义类，解释器在类创建时把特殊方法绑定到对应类型槽位。调用 `len(obj)` 会直接经由 `type(obj)` 的槽位分发，跳过实例 `obj.__dict__`，既更快也不会被同名的普通实例属性干扰。

| 内置操作 / 语法 | CPython 类型槽位 | 委托调用的特殊方法 |
| :--- | :--- | :--- |
| `len(obj)` | `sq_length` / `mp_length` | `type(obj).__len__(obj)` |
| `repr(obj)` / `str(obj)` | `tp_repr` / `tp_str` | `type(obj).__repr__(obj)` / `__str__(obj)` |
| `hash(obj)` | `tp_hash` | `type(obj).__hash__(obj)` |
| `bool(obj)` | `nb_bool`（回退 `sq_length`） | `type(obj).__bool__(obj)`（回退 `__len__`） |
| `obj[key]` | `mp_subscript` | `type(obj).__getitem__(obj, key)` |
| `a + b` | `nb_add` | `type(a).__add__(a, b)` / `type(b).__radd__(b, a)` |
| `func(*args)` | `tp_call` | `type(func).__call__(func, *args)` |

## 对象创建与资源释放 { #newinit-del }

### `__new__` 构造器与 `__init__` 初始化器

实例化对象时，解释器按顺序调用两个方法：

- **`__new__(cls, *args, **kwargs)`**（构造器）：隐式静态方法（无需写 `@staticmethod`），首参固定为当前类 `cls`，负责在堆上分配内存并返回实例（通常调用 `super().__new__(cls)`）。只有当 `__new__` 返回的对象是 `cls` 或其子类的实例时，解释器才会继续调用 `__init__`；若返回了其他类型或 `None`，`__init__` 不会执行。
- **`__init__(self, *args, **kwargs)`**（初始化器）：负责向已创建好的实例 `self` 写入初始属性或校验参数。`__init__` 必须返回 `None`，返回其他值会立即抛出 `TypeError`。

### `__new__` 的典型应用场景

日常类定义只需编写 `__init__`，但以下两类场景需要重写 `__new__`：

1. **继承不可变内置类型（`str`、`int`、`float`、`tuple`、`bytes`）**：不可变对象的值在 `__new__` 分配完成时即已固化，进入 `__init__` 后无法再修改其自身值，必须在 `__new__` 中先完成归一化再传给 `super().__new__`。
2. **单例或享元对象池（Interning）**：在 `__new__` 中先查缓存字典，命中时直接返回既有实例，避免重复分配。注意若此时类上还定义了 `__init__`，命中缓存返回旧实例时 `__init__` 仍会被再次调用，因此对象池通常直接在 `__new__` 首次创建时完成属性赋值，不再定义 `__init__`。

```python
# 1. 继承不可变 str，在 __new__ 中归一化输入
class UpperIdentifier(str):
    def __new__(cls, raw: str) -> "UpperIdentifier":
        return super().__new__(cls, raw.strip().upper())

uid = UpperIdentifier("  usr_9527 ")
print(uid, isinstance(uid, str))  # USR_9527 True

# 2. 按名称驻留的享元对象池
class Symbol:
    _pool: dict[str, "Symbol"] = {}

    def __new__(cls, name: str) -> "Symbol":
        if name not in cls._pool:
            instance = super().__new__(cls)
            instance.name = name
            cls._pool[name] = instance
        return cls._pool[name]

s1, s2 = Symbol("OK"), Symbol("OK")
print(s1 is s2, s1.name)  # True OK
```

### `__del__` 的局限与 `weakref.finalize`

`__del__(self)` 是终结器（Finalizer），**不等同于** `del x` 语句。`del x` 仅删除名字绑定并使引用计数减 1；只有对象引用计数归零或被垃圾回收器判定为不可达时，才可能调用 `__del__`。

不应依赖 `__del__` 释放外部资源，原因有三点：

- 触发时机不确定（尤其在存在循环引用、其他实现如 PyPy 或解释器退出阶段）；
- 在 `__del__` 中意外把 `self` 重新赋给全局容器会导致对象复活，增加内存泄漏风险；
- `__del__` 内部抛出的异常无法向外传播，只会被抑制并向 `sys.stderr` 打印警告。

对于文件、数据库连接、网络套接字与锁等需要确定性释放的资源，应实现上下文管理器协议并配合 `with` 语句使用（见 [迭代器、生成器与上下文管理器](07-iterators-and-context.md)）。若确实需要在对象被回收时执行兜底清理回调，使用标准库 `weakref.finalize(obj, func, *args)`——它不持有 `obj` 的强引用（回调参数中也不要传入 `self`）：

```python
import gc
import weakref

cleaned_log: list[str] = []

class TempBuffer:
    def __init__(self, buf_id: str) -> None:
        self.buf_id = buf_id
        self._finalizer = weakref.finalize(self, cleaned_log.append, f"released:{buf_id}")

buf = TempBuffer("buf_01")
del buf
gc.collect()
print(cleaned_log)  # ['released:buf_01']
```

## 字符串表示、格式化与字节化 { #reprstrformat-bytes }

### `__repr__` 与 `__str__` 的职责及联动

| 方法 | 触发方式 | 面向受众 | 编写建议 |
| :--- | :--- | :--- | :--- |
| `__repr__(self) -> str` | `repr(obj)`、REPL 求值、调试日志、`f"{obj!r}"` | 开发者与调试工具 | 明确无歧义；尽量返回合法构造表达式（如 `"Point(x=1, y=2)"`），否则用尖括号包裹关键标识 |
| `__str__(self) -> str` | `str(obj)`、`print(obj)`、`f"{obj}"` / `f"{obj!s}"` | 终端用户与展示文本 | 简洁易读，直接输出业务格式 |

由于调试日志经常打印对象表示，密码、令牌等敏感字段应在 `__repr__` 和 `__str__` 中主动隐藏。

两者存在两条固定联动规则：

1. **回退方向单向**：只实现 `__repr__` 时，`str(obj)` 与 `print(obj)` 会自动回退调用 `__repr__`；只实现 `__str__` 时，`repr(obj)` 不会回退，仍输出 `<Class object at 0x...>`。因此如果只打算写一个表示方法，优先写 `__repr__`。
2. **容器元素固定调用 `__repr__`**：对 `list`、`tuple`、`dict`、`set` 调用 `str()` 或 `print()` 时，其内部元素一律调用 `__repr__`，避免字符串中的逗号或引号引起阅读歧义。

```python
class Coordinate:
    def __init__(self, lat: float, lon: float) -> None:
        self.lat, self.lon = lat, lon

    def __repr__(self) -> str:
        return f"Coordinate(lat={self.lat!r}, lon={self.lon!r})"

    def __str__(self) -> str:
        return f"({self.lat}°N, {self.lon}°E)"

loc = Coordinate(31.23, 121.47)
print(str(loc))    # (31.23°N, 121.47°E)
print(repr(loc))   # Coordinate(lat=31.23, lon=121.47)
print(str([loc]))  # [Coordinate(lat=31.23, lon=121.47)]
```

### `__format__` 与 `__bytes__`

- **`__format__(self, format_spec: str) -> str`**：响应 `f"{obj:format_spec}"` 与 `format(obj, format_spec)`。未写格式说明时 `format_spec` 为空字符串 `""`，通常返回 `str(self)`；遇到不支持的格式码应抛出 `ValueError`。
- **`__bytes__(self) -> bytes`**：响应 `bytes(obj)`，返回对象的原始字节序列表示。

```python
import struct

class RGBColor:
    def __init__(self, r: int, g: int, b: int) -> None:
        self.r, self.g, self.b = r, g, b

    def __str__(self) -> str:
        return f"rgb({self.r}, {self.g}, {self.b})"

    def __format__(self, format_spec: str) -> str:
        if not format_spec or format_spec == "css":
            return str(self)
        if format_spec == "hex":
            return f"#{self.r:02x}{self.g:02x}{self.b:02x}"
        if format_spec == "HEX":
            return f"#{self.r:02X}{self.g:02X}{self.b:02X}"
        raise ValueError(f"Unknown format code {format_spec!r} for RGBColor")

    def __bytes__(self) -> bytes:
        return struct.pack("BBB", self.r, self.g, self.b)

color = RGBColor(255, 128, 0)
print(f"{color} | {color:hex} | {color:HEX}")  # rgb(255, 128, 0) | #ff8000 | #FF8000
print(bytes(color))                            # b'\xff\x80\x00'
```

## 相等、哈希、排序与真值 { #eqhash }

### `__eq__` 与 `NotImplemented` 协议

普通类从 `object` 继承的默认 `__eq__` 比较的是对象内存身份（`self is other`）。重写 `__eq__` 实现按值相等时，如果 `other` 不是当前类能识别的类型，必须 **`return NotImplemented`**（内置单例，不是抛出 `NotImplementedError`，也不要直接 `return False`）：

1. 解释器收到 `NotImplemented` 后，会转而尝试调用右操作数的 `other.__eq__(self)`，让对方有机会参与比较；
2. 只有当双方都返回 `NotImplemented` 时，`==` 才回退为 `False`（`!=` 回退为 `True`）。

Python 3 中实现了 `__eq__` 后，默认自动派生取反的 `__ne__`，通常不需要单独手写 `__ne__`。

### 哈希契约与不可变值对象

`dict` 和 `set` 的哈希表结构依赖一条不可破坏的哈希契约：**若 `a == b` 为 `True`，则必须满足 `hash(a) == hash(b)`**（反之哈希碰撞允许存在）。

为了避免破坏这条契约，Python 在类创建期有一条自动保护规则：一旦类重写了 `__eq__` 却未显式定义 `__hash__`，解释器会自动设置 `Cls.__hash__ = None`，把该类标记为不可哈希（放入 `set` 或作 `dict` 键时抛出 `TypeError: unhashable type`）。

- 如果对象是可变的（参与相等比较的字段在生命周期内会改变），保持不可哈希即可；一旦把对象放进字典后再改动参与哈希的字段，键将无法被再次检索。
- 如果对象是逻辑不可变的值对象，实现 `__hash__` 时不要手写位运算，只需将**与 `__eq__` 完全相同的只读属性集合**打包为元组，直接委托给 `hash((self._row, self._col))`：

```python
class GridCell:
    def __init__(self, row: int, col: int, label: str = "") -> None:
        self._row = row
        self._col = col
        self.label = label  # 附属说明，不参与相等与哈希

    @property
    def row(self) -> int:
        return self._row

    @property
    def col(self) -> int:
        return self._col

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, GridCell):
            return NotImplemented
        return (self._row, self._col) == (other._row, other._col)

    def __hash__(self) -> int:
        return hash((self._row, self._col))

c1 = GridCell(1, 2, label="Start")
c2 = GridCell(1, 2, label="Alias")
print(c1 == c2, hash(c1) == hash(c2), c2 in {c1})  # True True True
```

### 富比较与 `@functools.total_ordering`

Python 的六个比较运算符对应六个富比较方法（Rich Comparison Methods）：

| 运算符 | 正向方法 | 左操作数返回 `NotImplemented` 时的反射方法 |
| :---: | :--- | :--- |
| `a == b` | `a.__eq__(b)` | `b.__eq__(a)` |
| `a != b` | `a.__ne__(b)` | `b.__ne__(a)` |
| `a < b` | `a.__lt__(b)` | `b.__gt__(a)` |
| `a <= b` | `a.__le__(b)` | `b.__ge__(a)` |
| `a > b` | `a.__gt__(b)` | `b.__lt__(a)` |
| `a >= b` | `a.__ge__(b)` | `b.__le__(a)` |

如果类只需要支持 `sorted()`、`list.sort()`、`min()`、`max()` 或 `heapq`，仅实现 `__lt__`（配合 `__eq__`）即可。若需要同时支持 `<`、`<=`、`>`、`>=` 全部四个顺序比较，可以使用 `@functools.total_ordering` 装饰器，只需手写 `__eq__` 和其中一个顺序方法（通常为 `__lt__`），其余三个会自动补全：

```python
from functools import total_ordering

@total_ordering
class TaskPriority:
    def __init__(self, weight: int) -> None:
        self.weight = weight

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TaskPriority):
            return NotImplemented
        return self.weight == other.weight

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, TaskPriority):
            return NotImplemented
        return self.weight < other.weight

low, high = TaskPriority(1), TaskPriority(10)
print(high > low, high >= low, low <= high)  # True True True
```

### 布尔真值协议

对象出现在 `if obj:`、`while obj:`、`bool(obj)` 或 `and` / `or` 表达式中时，真值测试按三级顺序回退：

1. 优先调用 `__bool__(self) -> bool`（必须返回 `bool` 类型，否则抛 `TypeError`）；
2. 未定义 `__bool__` 时回退调用 `__len__(self) -> int`，长度非 `0` 为 `True`，等于 `0` 为 `False`；
3. 两者均未定义时，自定义类实例的真值恒为 `True`。

```python
class ConnectionSession:
    def __init__(self, is_active: bool) -> None:
        self.is_active = is_active

    def __bool__(self) -> bool:
        return self.is_active

print(bool(ConnectionSession(True)), bool(ConnectionSession(False)))  # True False
```

## 容器与序列协议

### 长度、容量提示与 `in` 成员测试

- **`__len__(self) -> int`**：供 `len(obj)` 调用，必须返回非负整数。
- **`__length_hint__(self) -> int`**（PEP 424）：供 `operator.length_hint(it)` 使用。当迭代器无法精确得知剩余个数但能以 `O(1)` 给出估算值时，`list(it)` 等构造器可据此预分配底层数组，减少扩容拷贝。
- **`item in container` 的三级回退**：
  1. 优先调用 `__contains__(self, item) -> bool`（如哈希表 `O(1)` 查找或有序数组 `O(log n)` 二分查找）；
  2. 未实现 `__contains__` 时，通过 `__iter__` 线性遍历并逐项用 `==` 比对（`O(n)`）；
  3. 连 `__iter__` 也未实现时，退回旧式序列协议，从下标 `0` 起依次调用 `__getitem__(i)` 直到 `IndexError`。

```python
import bisect

class SortedNumberSet:
    def __init__(self, numbers: list[int]) -> None:
        self._data = sorted(numbers)

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, target: object) -> bool:
        if not isinstance(target, int):
            return False
        idx = bisect.bisect_left(self._data, target)
        return idx < len(self._data) and self._data[idx] == target

s = SortedNumberSet([40, 10, 30, 20])
print(len(s), 20 in s, 25 in s)  # 4 True False
```

### 索引、切片与 `slice.indices`

方括号下标语法由三个特殊方法负责：

- 读取 `obj[key]` -> `__getitem__(self, key)`（序列越界抛 `IndexError`，映射缺键抛 `KeyError`）；
- 赋值 `obj[key] = val` -> `__setitem__(self, key, val)`；
- 删除 `del obj[key]` -> `__delitem__(self, key)`。

写切片 `obj[1:10:2]` 时，Python 会构造 `slice(1, 10, 2)` 对象作为 `key` 传入；多维下标 `matrix[1:3, 0:2]` 则传入包含多个 `slice` 或整数的元组。自定义序列处理切片时，除了转发给内部列表，也可以调用 `key.indices(len(self))` 把负索引、越界和 `None` 规整为标准 `(start, stop, step)` 三元组。切片结果应返回同类型的新实例：

```python
from typing import overload

class ImmutableSeries:
    def __init__(self, values: list[float]) -> None:
        self._values = list(values)

    def __len__(self) -> int:
        return len(self._values)

    @overload
    def __getitem__(self, index: int) -> float: ...
    @overload
    def __getitem__(self, index: slice) -> "ImmutableSeries": ...

    def __getitem__(self, index: int | slice) -> "ImmutableSeries | float":
        if isinstance(index, slice):
            return type(self)(self._values[index])
        if isinstance(index, int):
            return self._values[index]
        raise TypeError(f"Indices must be int or slice, not {type(index).__name__}")

series = ImmutableSeries([10.0, 20.0, 30.0, 40.0])
sub = series[1:3]
print(series[-1], type(sub).__name__, len(sub), sub[0])  # 40.0 ImmutableSeries 2 20.0
```

### 映射缺失键 `__missing__`

继承自 `dict`（或 `collections.UserDict`）的子类若定义了 `__missing__(self, key)`，当使用 `d[key]` 访问不存在的键时，会调用 `self.__missing__(key)` 而非直接抛 `KeyError`（`collections.defaultdict` 与 `collections.Counter` 均依赖该钩子）。`d.get(key)` 与 `key in d` 不会触发 `__missing__`。

如果在 `__missing__` 内部把键转换后再次查询 `self[...]`，必须对已转换类型做终止保护，防止无限递归：

```python
class StrKeyDict(dict[str, object]):
    def __missing__(self, key: object) -> object:
        if isinstance(key, str):
            raise KeyError(key)
        return self[str(key)]

pin_map = StrKeyDict({"2": "GPIO_2", "4": "GPIO_4"})
print(pin_map["2"], pin_map[4])  # GPIO_2 GPIO_4
```

### 反向迭代 `__reversed__`

调用 `reversed(seq)` 时，解释器优先调用 `__reversed__(self)`；若未定义 `__reversed__` 但同时定义了 `__len__` 与 `__getitem__`，则自动按索引从 `len(seq) - 1` 递减到 `0` 生成反向迭代器：

```python
class CountdownRange:
    def __init__(self, start: int, end: int) -> None:
        self.start, self.end = start, end

    def __iter__(self):
        return iter(range(self.start, self.end + 1))

    def __reversed__(self):
        return iter(range(self.end, self.start - 1, -1))

cr = CountdownRange(1, 4)
print(list(cr), list(reversed(cr)))  # [1, 2, 3, 4] [4, 3, 2, 1]
```

## 运算符重载与反向、就地分派

### 算术运算符的三套特殊方法

| 运算 | 表达式 | 正向方法 | 反向方法（右操作数） | 就地增量方法（如 `a += b`） |
| :--- | :---: | :--- | :--- | :--- |
| 加法 | `a + b` | `__add__` | `__radd__` | `__iadd__` |
| 减法 | `a - b` | `__sub__` | `__rsub__` | `__isub__` |
| 乘法 | `a * b` | `__mul__` | `__rmul__` | `__imul__` |
| 矩阵乘法（PEP 465） | `a @ b` | `__matmul__` | `__rmatmul__` | `__imatmul__` |
| 真除法 | `a / b` | `__truediv__` | `__rtruediv__` | `__itruediv__` |
| 整除 | `a // b` | `__floordiv__` | `__rfloordiv__` | `__ifloordiv__` |
| 取模 | `a % b` | `__mod__` | `__rmod__` | `__imod__` |
| 商与余 | `divmod(a, b)` | `__divmod__` | `__rdivmod__` | — |
| 幂运算 | `a ** b` | `__pow__` | `__rpow__` | `__ipow__` |

二元运算与就地运算遵循两条分派规则：

1. **反向方法分派（以 `3 * vec` 为例）**：先调用左操作数 `int.__mul__(3, vec)`，内置 `int` 不认识 `Vector2D` 而返回 `NotImplemented`；因为左右类型不同，解释器随即调用右操作数 `vec.__rmul__(3)`；若仍返回 `NotImplemented`，则抛出 `TypeError`。补充特例：若右操作数是左操作数的**子类**且重写了对应的反向方法，解释器会优先调用子类的反向方法。
2. **就地增量分派（`a += b`）**：若 `a` 实现了 `__iadd__`（可变对象），解释器执行 `a = a.__iadd__(b)`，因此 `__iadd__` 在原地修改后**必须 `return self`**，否则变量 `a` 会被重绑定为 `None`。若未实现 `__iadd__`（不可变对象），自动回退为 `a = a + b` 并重新绑定。

### 一元运算与位运算

- **一元运算**：`-obj`（`__neg__`）、`+obj`（`__pos__`）、`abs(obj)`（`__abs__`）、`~obj`（`__invert__`）。
- **位运算**（同样有对应的 `__r*__` 与 `__i*__` 变体）：`&`（`__and__`）、`|`（`__or__`）、`^`（`__xor__`）、`<<`（`__lshift__`）、`>>`（`__rshift__`）。

```python
import math

class Vector2D:
    def __init__(self, x: float, y: float) -> None:
        self.x, self.y = float(x), float(y)

    def __repr__(self) -> str:
        return f"Vector2D({self.x:g}, {self.y:g})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Vector2D):
            return NotImplemented
        return (self.x, self.y) == (other.x, other.y)

    def __add__(self, other: object) -> "Vector2D":
        if not isinstance(other, Vector2D):
            return NotImplemented
        return Vector2D(self.x + other.x, self.y + other.y)

    def __mul__(self, scalar: object) -> "Vector2D":
        if not isinstance(scalar, (int, float)) or isinstance(scalar, bool):
            return NotImplemented
        return Vector2D(self.x * scalar, self.y * scalar)

    def __rmul__(self, scalar: object) -> "Vector2D":
        return self.__mul__(scalar)

    def __matmul__(self, other: object) -> float:
        if not isinstance(other, Vector2D):
            return NotImplemented
        return self.x * other.x + self.y * other.y

    def __neg__(self) -> "Vector2D":
        return Vector2D(-self.x, -self.y)

    def __abs__(self) -> float:
        return math.hypot(self.x, self.y)

v1, v2 = Vector2D(3, 4), Vector2D(1, 2)
print(v1 + v2, 3 * v1, v1 @ v2, -v1, abs(v1))
# Vector2D(4, 6) Vector2D(9, 12) 11.0 Vector2D(-3, -4) 5.0
```

## 可调用实例（`__call__`） { #call }

任何类只要实现了 `__call__(self, *args, **kwargs)`，其实例就可以像函数一样加括号调用，并可通过内置函数 `callable(obj)` 检验。

与闭包相比，当调用对象既需要保存配置或历史状态，又需要对外暴露属性检视和辅助控制方法（如 `reset()`、状态导出或网络层权重管理）时，可调用类更清晰；单次无状态计算直接用普通函数即可。

```python
class MovingAverage:
    def __init__(self, window_size: int) -> None:
        if window_size < 1:
            raise ValueError("window_size must be >= 1")
        self.window_size = window_size
        self.samples: list[float] = []

    def __call__(self, new_val: float) -> float:
        self.samples.append(new_val)
        if len(self.samples) > self.window_size:
            self.samples.pop(0)
        return sum(self.samples) / len(self.samples)

    def reset(self) -> None:
        self.samples.clear()

ma = MovingAverage(window_size=3)
print(callable(ma), [ma(10.0), ma(20.0), ma(30.0), ma(40.0)])
# True [10.0, 15.0, 20.0, 30.0]
ma.reset()
print(ma.samples)  # []
```

## 习题

??? question "习题 1：实现支持加法、就地累加与零值清理的 `SparseVector`"

    实现稀疏向量类 `SparseVector`，内部用字典仅保存非零维度 `{index: value}`：

    1. `__init__(self, mapping: dict[int, float] | None = None)`：过滤值为 `0` 的项；
    2. `__getitem__(self, idx: int) -> float`：缺省维度返回 `0.0`（不修改内部字典）；
    3. `__len__` 返回非零维度个数，`__bool__` 在存在非零项时为 `True`；
    4. `__add__` 返回新向量，`__iadd__` 原地累加并 `return self`（相加后变为 `0` 的维度须移除）；
    5. `__eq__` 遇到非 `SparseVector` 返回 `NotImplemented`。

    ??? note "参考解答"

        始终剔除值为 `0.0` 的维度可确保稀疏表示规范唯一，从而直接通过内部字典相等判断向量相等：

        ```python
        from typing import Self

        class SparseVector:
            def __init__(self, mapping: dict[int, float] | None = None) -> None:
                self._data: dict[int, float] = {
                    k: float(v) for k, v in (mapping or {}).items() if v != 0
                }

            def __getitem__(self, idx: int) -> float:
                return self._data.get(idx, 0.0)

            def __len__(self) -> int:
                return len(self._data)

            def __bool__(self) -> bool:
                return bool(self._data)

            def __eq__(self, other: object) -> bool:
                if not isinstance(other, SparseVector):
                    return NotImplemented
                return self._data == other._data

            def __add__(self, other: object) -> "SparseVector":
                if not isinstance(other, SparseVector):
                    return NotImplemented
                result = SparseVector(self._data)
                result += other
                return result

            def __iadd__(self, other: object) -> Self:
                if not isinstance(other, SparseVector):
                    return NotImplemented
                for k, v in other._data.items():
                    new_val = self._data.get(k, 0.0) + v
                    if new_val == 0.0:
                        self._data.pop(k, None)
                    else:
                        self._data[k] = new_val
                return self

            def __repr__(self) -> str:
                return f"SparseVector({self._data})"

        sv1 = SparseVector({0: 2.5, 3: -1.0, 99: 0.0})
        sv2 = SparseVector({3: 1.0, 5: 4.0})
        print(len(sv1), sv1[99], sv1 + sv2)
        orig_id = id(sv1)
        sv1 += sv2
        print(id(sv1) == orig_id, sv1)
        ```

        输出：

        ```text
        2 0.0 SparseVector({0: 2.5, 5: 4.0})
        True SparseVector({0: 2.5, 5: 4.0})
        ```

??? question "习题 2：实现 `O(1)` 内存与 `O(1)` 成员判定的惰性等差数列 `ArithmeticRange`"

    仿照内置 `range`，实现只读惰性等差数列 `ArithmeticRange(start: int, stop: int, step: int = 1)`（半开区间 `[start, stop)`，假定 `step > 0`）：

    1. `__len__`：用整除公式 `O(1)` 计算元素个数；
    2. `__getitem__`：支持整数下标（含负索引，越界抛 `IndexError`）与切片（用 `index.indices(len(self))` 返回新 `ArithmeticRange`）；
    3. `__contains__`：`O(1)` 算术整除判断某值是否在数列内（注意排除 `bool` 或非整数）。

    ??? note "参考解答"

        ```python
        class ArithmeticRange:
            def __init__(self, start: int, stop: int, step: int = 1) -> None:
                if step <= 0:
                    raise ValueError("step must be > 0")
                self.start = start
                self.stop = stop
                self.step = step

            def __len__(self) -> int:
                if self.stop <= self.start:
                    return 0
                return (self.stop - self.start + self.step - 1) // self.step

            def __getitem__(self, index: int | slice) -> "int | ArithmeticRange":
                length = len(self)
                if isinstance(index, int) and not isinstance(index, bool):
                    if index < 0:
                        index += length
                    if not (0 <= index < length):
                        raise IndexError("ArithmeticRange index out of range")
                    return self.start + index * self.step
                if isinstance(index, slice):
                    start_idx, stop_idx, step_mul = index.indices(length)
                    if step_mul <= 0:
                        raise ValueError("negative slice step is not supported")
                    new_start = self.start + start_idx * self.step
                    new_stop = self.start + stop_idx * self.step
                    new_step = self.step * step_mul
                    return ArithmeticRange(new_start, new_stop, new_step)
                raise TypeError("Index must be int or slice")

            def __contains__(self, val: object) -> bool:
                if not isinstance(val, int) or isinstance(val, bool):
                    return False
                return self.start <= val < self.stop and (val - self.start) % self.step == 0

            def __repr__(self) -> str:
                return f"ArithmeticRange({self.start}, {self.stop}, {self.step})"

        ar = ArithmeticRange(10, 10**12, 5)
        print(len(ar), ar[0], ar[-1])
        print(500_000_005 in ar, 500_000_003 in ar, list(ar[1:5:2]))
        ```

        输出：

        ```text
        199999999998 10 999999999995
        True False [15, 25]
        ```

??? question "习题 3：结合 `__new__` 驻留复用、哈希契约与 `__format__` 实现 `HexColor`"

    编写不可变且驻留复用的十六进制颜色类 `HexColor`：

    1. 重写 `__new__(cls, hex_str: str)`：接受 `"#ff8000"` 或 `"FF8000"`，校验并归一化为 6 位大写十六进制后缓存到类字典 `_cache`，相同颜色始终返回同一对象；
    2. 实现 `__eq__`、`__hash__`、`__repr__` 与 `__str__`；
    3. 实现 `__format__(self, spec: str) -> str`：空串或 `"hex"` 输出 `"#FF8000"`，`"rgb"` 输出 `"rgb(255, 128, 0)"`，其余抛出 `ValueError`。

    ??? note "参考解答"

        在 `__new__` 首次创建时直接绑定 `_code` 且不定义 `__init__`，避免命中缓存时重复初始化：

        ```python
        class HexColor:
            _cache: dict[str, "HexColor"] = {}

            def __new__(cls, hex_str: str) -> "HexColor":
                code = hex_str.strip().lstrip("#").upper()
                if len(code) != 6 or any(c not in "0123456789ABCDEF" for c in code):
                    raise ValueError(f"Invalid hex color: {hex_str!r}")
                if code not in cls._cache:
                    instance = super().__new__(cls)
                    instance._code = code
                    cls._cache[code] = instance
                return cls._cache[code]

            @property
            def code(self) -> str:
                return self._code

            def __repr__(self) -> str:
                return f"HexColor('#{self._code}')"

            def __str__(self) -> str:
                return f"#{self._code}"

            def __eq__(self, other: object) -> bool:
                if not isinstance(other, HexColor):
                    return NotImplemented
                return self._code == other._code

            def __hash__(self) -> int:
                return hash(self._code)

            def __format__(self, spec: str) -> str:
                if not spec or spec == "hex":
                    return f"#{self._code}"
                if spec == "rgb":
                    r = int(self._code[0:2], 16)
                    g = int(self._code[2:4], 16)
                    b = int(self._code[4:6], 16)
                    return f"rgb({r}, {g}, {b})"
                raise ValueError(f"Unknown format spec {spec!r}")

        c1, c2 = HexColor("#ff8000"), HexColor("FF8000")
        print(c1 is c2, hash(c1) == hash(c2))  # True True
        print(f"{c1:hex} -> {c1:rgb}")         # #FF8000 -> rgb(255, 128, 0)
        ```

## 参考资料

- [Python 官方文档：Data model](https://docs.python.org/3/reference/datamodel.html)
- [Python 官方文档：`weakref.finalize`](https://docs.python.org/3/library/weakref.html#weakref.finalize)
- [Python 官方文档：`functools.total_ordering`](https://docs.python.org/3/library/functools.html#functools.total_ordering)
- [PEP 465 – A dedicated infix operator for matrix multiplication](https://peps.python.org/pep-0465/)
