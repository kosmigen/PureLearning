# 类、实例与继承

本文记录 Python 类对象的创建过程、属性查找与访问控制、方法绑定机制、多重继承与 C3 MRO、`super()` 协作式继承、Mixin 与 `__init_subclass__`、抽象基类（`abc`）与 `Protocol`，以及 `@dataclass` 和 `enum` 枚举体系。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 类对象、实例与属性查找

### `class` 语句的运行期执行过程

与 `def` 相同，`class` 是运行期可执行代码块。解释器执行 `class MyClass(Base): ...` 时按四个步骤运作：

1. 求值基类列表并确定元类（默认为 `type`）；
2. 调用元类的 `__prepare__` 创建空的类体局部命名空间字典 `namespace`；
3. 在该局部命名空间中自上而下执行类体中的所有顶层语句（属性赋值、方法定义、条件分支或推导式均可）；
4. 调用 `type("MyClass", (Base,), namespace)` 生成类对象，将其属性表封装为只读视图 `MyClass.__dict__`（`mappingproxy`），再绑定到当前作用域的名字 `MyClass`。

```python
class ServiceConfig:
    env = "production"
    retry_delays = [2 ** i for i in range(3)]

    def describe(self) -> str:
        return f"env={self.env}"

print(isinstance(ServiceConfig, type))     # True
print(ServiceConfig.retry_delays)          # [1, 2, 4]
print("describe" in ServiceConfig.__dict__) # True
```

### 实例化两阶段与 `self` 绑定

调用 `obj = MyClass(arg1, arg2)` 时，元类的 `type.__call__` 协调两个阶段：

1. **构造（`__new__`）**：调用 `MyClass.__new__(MyClass, arg1, arg2)`（默认继承自 `object.__new__`）分配内存并返回尚未初始化的空白实例 `obj`；
2. **初始化（`__init__`）**：只要 `__new__` 返回的 `obj` 是 `MyClass`（或其子类）的实例，解释器再自动调用 `MyClass.__init__(obj, arg1, arg2)`，将实例作为首参 `self` 传入并写入 `obj.__dict__`。

`self` 并非语法关键字，而是实例方法首参的通用约定。通过实例调用 `obj.method(x)` 时，绑定机制会自动将 `obj` 传入第一个参数，底层与 `MyClass.method(obj, x)` 等价。

```python
class Counter:
    def __init__(self, start: int = 0) -> None:
        self.count = start

    def increment(self, step: int = 1) -> int:
        self.count += step
        return self.count

c = Counter(10)
print(c.__dict__)              # {'count': 10}
print(c.increment(5))          # 15
print(Counter.increment(c, 5)) # 20
```

### 属性查找、遮蔽与可变类属性陷阱

读取普通实例属性 `obj.attr` 时（前提是类上不存在同名数据描述符，如 `@property`），查找顺序如下：

1. 先查找实例自身的 `obj.__dict__`；
2. 未命中时，按 `type(obj).__mro__` 顺序依次查找所属类及各基类的 `__dict__`；
3. 仍未命中时，若类定义了 `__getattr__` 则调用之，否则抛出 `AttributeError`。

对普通属性赋值 `obj.attr = value` 时，**只写入当前实例的 `obj.__dict__`**，不会修改类属性。这一规则带来两种截然不同的表现：

- **不可变类属性的遮蔽**：`cart1.tax_rate = 0.2` 会在 `cart1.__dict__` 中新增同名键，仅遮蔽 `cart1` 读取到的类属性，不影响 `cart2`。
- **可变类属性的原地修改污染**：若把 `list`、`dict` 等可变容器直接定义为类属性，执行 `cart1.items.append("Laptop")` 时，`cart1.items` 先按查找规则回退拿到类属性上的共享列表，再原地修改，导致所有实例的状态串在一起。实例独享的可变容器应在 `__init__` 中为每个实例单独创建（或在 `@dataclass` 中使用 `field(default_factory=list)`）。

```python
class BuggyCart:
    items: list[str] = []  # 所有实例共享同一个列表
    tax_rate: float = 0.1

cart1, cart2 = BuggyCart(), BuggyCart()
cart1.tax_rate = 0.2       # 仅写入 cart1.__dict__，遮蔽类属性
cart1.items.append("Laptop")  # 原地修改共享类属性

print(cart1.tax_rate, cart2.tax_rate)                 # 0.2 0.1
print(cart2.items, cart1.items is BuggyCart.items)    # ['Laptop'] True
```

### 访问控制约定与双下划线名称改写

Python 不提供 `public` / `protected` / `private` 关键字，而是依靠命名约定和编译期名称改写区分接口与实现：

| 命名形态 | 语义级别 | 解释器行为与约定 |
| :--- | :--- | :--- |
| `name` | 公有（Public） | 公开接口，外部可自由读写 |
| `_name` | 内部实现（Protected / Internal） | 社区约定仅供内部使用（`from mod import *` 默认跳过）；解释器不改名 |
| `__name` | 名称改写（Name Mangling） | 双下划线开头且不以双下划线结尾的标识符，在类体内编译期自动改写为 `_ClassName__name` |
| `__name__` | 特殊方法 / 属性（Dunder） | Python 数据模型保留命名，自定义业务属性不要套用这种命名格式 |

双下划线名称改写的目的并非安全加密（外部仍可通过 `obj._ClassName__attr` 访问），而是防止子类在不知情的情况下意外覆盖父类的内部属性或辅助方法：

```python
class BaseToken:
    def __init__(self, secret: str) -> None:
        self._hint = "internal"
        self.__secret = secret  # 改写为 _BaseToken__secret

    def verify(self, candidate: str) -> bool:
        return self.__secret == candidate

class SubToken(BaseToken):
    def __init__(self, secret: str, custom_secret: int) -> None:
        super().__init__(secret)
        self.__secret = custom_secret  # 改写为 _SubToken__secret，不冲突

token = SubToken("root_pwd", 42)
print(token.verify("root_pwd"))  # True
print(token.__dict__)
# {'_hint': 'internal', '_BaseToken__secret': 'root_pwd', '_SubToken__secret': 42}
```

## 实例方法、类方法与静态方法 { #classmethod-staticmethod }

### 普通函数如何变为绑定方法

类体中定义的函数在 `Cls.__dict__` 中只是普通 `function` 对象。Python 中每个 `function` 对象都实现了非数据描述符的 `__get__(self, instance, owner)` 方法：

- 通过类访问 `Cls.func` 时调用 `func.__get__(None, Cls)`，因 `instance` 为 `None`，直接返回原函数；
- 通过实例访问 `obj.func` 时调用 `func.__get__(obj, Cls)`，返回 `types.MethodType(func, obj)` 绑定方法对象。该对象持有 `__self__`（指向实例 `obj`）和 `__func__`（指向原函数 `func`），调用时自动展开为 `func(obj, *args, **kwargs)`。

```python
class Counter:
    def __init__(self) -> None:
        self.value = 0

    def add(self, n: int) -> None:
        self.value += n

a, b = Counter(), Counter()
step = a.add
step(3)
Counter.add(b, 5)

print(a.value, b.value)              # 3 5
print(step.__self__ is a)            # True
print(step.__func__ is Counter.add)  # True
```

### `@classmethod`：接收 `cls` 的多态备选构造器

`@classmethod` 修饰的方法无论通过类还是实例调用，第一个参数都会绑定为当前类对象 `cls`。由于 Python 一个类只能有一个 `__init__`，`@classmethod` 常用于编写备选构造器（如 `dict.fromkeys()`、`datetime.fromisoformat()`）。

在备选构造器内部使用 `cls(...)` 而非硬编码父类名，子类继承调用该方法时就能多态地构造出子类实例：

```python
from typing import Self

class DateRecord:
    def __init__(self, year: int, month: int, day: int) -> None:
        self.year, self.month, self.day = year, month, day

    @classmethod
    def from_iso(cls, iso_str: str) -> Self:
        y, m, d = map(int, iso_str.split("-"))
        return cls(y, m, d)

class AuditDateRecord(DateRecord):
    pass

rec = AuditDateRecord.from_iso("2026-11-25")
print(type(rec).__name__, rec.year, rec.month, rec.day)  # AuditDateRecord 2026 11 25
```

### `@staticmethod`：无隐式首参的辅助函数

`@staticmethod` 屏蔽描述符绑定，调用时不自动传入 `self` 或 `cls`，行为与普通函数一致。当某个无状态辅助计算在概念上强从属于当前类、放在类名下便于组织时，使用 `@staticmethod`；若与类关系松散，直接定义为模块级函数通常更简洁。

```python
class Temperature:
    def __init__(self, celsius: float) -> None:
        self.celsius = celsius

    @staticmethod
    def celsius_to_fahrenheit(c: float) -> float:
        return c * 9 / 5 + 32

print(Temperature.celsius_to_fahrenheit(0))      # 32.0
print(Temperature(100).celsius_to_fahrenheit(100))  # 212.0
```

### 三类方法对比与选型

| 维度 | 实例方法 | 类方法（`@classmethod`） | 静态方法（`@staticmethod`） |
| :--- | :--- | :--- | :--- |
| 隐式首参 | `self`（当前实例） | `cls`（当前类，支持子类多态） | 无 |
| 可访问状态 | 实例属性与类属性 | 类属性 | 仅显式传入参数 |
| 调用方式 | `obj.m()` 或 `Cls.m(obj)` | `Cls.m()` 或 `obj.m()` | `Cls.m()` 或 `obj.m()` |
| 典型用途 | 读写实例状态的常规方法 | 备选构造器（`from_xxx`）、类级工厂或注册 | 与该类强相关的无状态纯计算 |

## 继承、MRO 与 `super()` { #mro-super }

### 单继承、方法重写与类型检查

Python 3 中所有未指定基类的类都默认继承自 `object`。子类继承父类的属性与方法，并可定义同名方法进行重写。

运行期判断类型应优先使用 `isinstance(obj, Cls)` 与 `issubclass(Sub, Cls)`，避免写 `type(obj) is Cls`——后者无法识别子类实例，违背里氏替换原则。从 Python 3.10 起，第二个参数除元组 `(int, float)` 外也支持联合类型 `int | float`。

```python
class Animal:
    def speak(self) -> str:
        return "..."

class Dog(Animal):
    def speak(self) -> str:
        return "Woof"

dog = Dog()
print(dog.speak())                         # Woof
print(isinstance(dog, Animal))             # True
print(issubclass(Dog, Animal | int))       # True
```

### 多重继承与 C3 线性化算法

在多重继承和菱形继承（如 `B`、`C` 同继承自 `A`，`D` 同时继承 `B` 与 `C`）中，Python 使用 **C3 线性化算法**在类创建期计算确定、无重复的方法解析顺序，存入 `cls.__mro__`（也可调用 `cls.mro()` 返回列表）。

C3 算法保证三条性质：

1. **子类优先于父类**（Local Precedence）：子类始终排在其所有基类之前；
2. **保持基类声明顺序**（Monotonicity）：`class D(B, C)` 中 `B` 在 `C` 之前，则 `D.__mro__` 中 `B` 必在 `C` 之前；
3. **公共基类殿后且唯一**：菱形继承中须等所有分支子类查找完后才查找公共基类，且每个类在 MRO 中仅出现一次。

若继承关系存在无法满足单调性的顺序冲突（例如同时继承 `X(A, B)` 与 `Y(B, A)`），解释器会在类定义期抛出 `TypeError: Cannot create a consistent method resolution order (MRO)`。

```python
class A:
    def who(self) -> str:
        return "A"

class B(A):
    pass

class C(A):
    def who(self) -> str:
        return "C"

class D(B, C):
    pass

print([cls.__name__ for cls in D.__mro__])  # ['D', 'B', 'C', 'A', 'object']
print(D().who())                            # C
```

上例中 `B` 虽然未重写 `who()`，但查找并不会直接跳到 `B` 的父类 `A`，而是按 `D.__mro__` 先检查同级的 `C`。

### `super()` 的实际行为

`super()` 在方法内无参调用时等价于 `super(__class__, self)`。它**不是**静态地调用源码中写出的直接父类，而是沿着 **`self` 真实类型的 `__mro__`**，从当前方法所在类 `__class__` 向后走一步，委托给 MRO 链上的下一个类。

正因为如此，在菱形继承中每个分支只需各调用一次 `super()`，整条 MRO 链上的每个类就会按顺序恰好执行一次，避免公共基类被重复调用：

```python
class Root:
    def trace(self) -> list[str]:
        return ["Root"]

class Left(Root):
    def trace(self) -> list[str]:
        # 当 self 为 Diamond 实例时，下一站是 Right 而非 Root
        return ["Left"] + super().trace()

class Right(Root):
    def trace(self) -> list[str]:
        return ["Right"] + super().trace()

class Diamond(Left, Right):
    def trace(self) -> list[str]:
        return ["Diamond"] + super().trace()

print(Diamond().trace())  # ['Diamond', 'Left', 'Right', 'Root']
```

### 协作式多重继承的参数转发

由于多继承中 `super().__init__()` 的下一站可能是未知的兄弟类，各类的 `__init__` 签名往往不同。编写协作式多重继承时应遵守以下约定：

1. 各中间类在 `__init__` 中用仅关键字参数提取自己需要的参数，并用 `**kwargs` 接收其余参数；
2. 通过 `super().__init__(**kwargs)` 将剩余参数继续向 MRO 下一站转发；
3. 当调用链到达终点 `object.__init__()`（不接受额外参数）时，若有拼写错误的未消费参数，会自动抛出 `TypeError`。

```python
class BaseComponent:
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)

class NetworkNode(BaseComponent):
    def __init__(self, *, host: str, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.host = host

class AuthenticatedNode(BaseComponent):
    def __init__(self, *, token: str, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.token = token

class SecureClient(NetworkNode, AuthenticatedNode):
    def __init__(self, *, host: str, token: str, timeout: int = 5) -> None:
        super().__init__(host=host, token=token)
        self.timeout = timeout

client = SecureClient(host="10.0.0.1", token="sec_123")
print(client.host, client.token, client.timeout)  # 10.0.0.1 sec_123 5
```

### Mixin、`__init_subclass__` 与组合优先

过深的多重继承难以维护，工程中多重继承通常只用于 **Mixin（混入类）**。编写 Mixin 时应注意：

- **职责单一**：每个 Mixin 只提供一项正交能力（如序列化、日志格式化）；
- **尽量无状态**：不定义 `__init__` 独占实例字段，只依赖宿主类提供的属性或协议；
- **不单独实例化**：命名通常以 `Mixin` 结尾；
- **靠左声明**：在 `class Product(JsonSerializableMixin, BaseEntity):` 中把 Mixin 放在主基类左侧，确保 MRO 优先命中 Mixin 方法。

```python
import json

class JsonSerializableMixin:
    def to_json(self) -> str:
        data = {k: v for k, v in self.__dict__.items() if not k.startswith("_")}
        return json.dumps(data, sort_keys=True)

class BaseEntity:
    def __init__(self, entity_id: int) -> None:
        self.entity_id = entity_id

class Product(JsonSerializableMixin, BaseEntity):
    def __init__(self, entity_id: int, name: str) -> None:
        super().__init__(entity_id)
        self.name = name
        self._cache = None

print(Product(101, "Keyboard").to_json())  # {"entity_id": 101, "name": "Keyboard"}
```

当父类需要在每个子类创建时自动执行注册或约束校验（例如收集插件、检查类属性）时，可以在父类定义 **`__init_subclass__(cls, **kwargs)`** 钩子（PEP 487），无需为此编写自定义元类：

```python
class Exporter:
    registry: dict[str, type["Exporter"]] = {}

    def __init_subclass__(cls, *, fmt: str, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        Exporter.registry[fmt] = cls

class CsvExporter(Exporter, fmt="csv"):
    pass

class JsonExporter(Exporter, fmt="json"):
    pass

print(list(Exporter.registry))  # ['csv', 'json']
```

除清晰的 `is-a` 接口继承与轻量级 Mixin 外，大多数业务复用应优先选择**对象组合**（`has-a`，将协作者作为实例属性注入），便于在运行期替换策略并减少基类与子类之间的命名空间耦合。

## 抽象基类与行为约定 { #abc }

### `abc.ABC` 与 `@abstractmethod`

当需要在运行期强制所有子类实现指定接口时，可以使用标准库 `abc` 模块（PEP 3119）：

- 继承 `abc.ABC` 且包含未实现 `@abstractmethod` 的类不能直接实例化；
- 任何具体子类若漏实现任意抽象方法，实例化时会立即抛出 `TypeError`；
- 抽象方法体内可以提供默认逻辑，供子类重写时通过 `super()` 复用。

与 `@property`、`@classmethod`、`@staticmethod` 组合使用时，`@abstractmethod` 必须放在最内层（紧贴 `def`）。

```python
from abc import ABC, abstractmethod
from typing import Self

class DriverContract(ABC):
    @property
    @abstractmethod
    def protocol_name(self) -> str:
        """子类必须提供协议名属性。"""

    @classmethod
    @abstractmethod
    def from_dsn(cls, dsn: str) -> Self:
        """子类必须提供 DSN 工厂构造器。"""

class PostgresDriver(DriverContract):
    @property
    def protocol_name(self) -> str:
        return "postgresql"

    @classmethod
    def from_dsn(cls, dsn: str) -> Self:
        return cls()

class IncompleteDriver(DriverContract):
    pass

drv = PostgresDriver.from_dsn("postgresql://localhost/db")
print(drv.protocol_name)  # postgresql

try:
    IncompleteDriver()
except TypeError as exc:
    print(exc)
```

输出：

```text
postgresql
Can't instantiate abstract class IncompleteDriver without an implementation for abstract methods 'from_dsn', 'protocol_name'
```

### 虚拟子类注册、`__subclasshook__` 与 `Protocol`

`abc.ABC` 提供了两种无需显式继承即可通过 `isinstance()` / `issubclass()` 检查的机制：

1. **`MyABC.register(ExternalClass)`（虚拟子类）**：将无法修改源码的外部类登记为虚拟子类。虚拟子类不会进入 `__mro__`，不会继承 ABC 的任何方法，也不会接受 `@abstractmethod` 完整性检查。
2. **`@classmethod def __subclasshook__(cls, C)`**：根据目标类 `C` 是否具备指定属性或方法动态返回 `True`、`False` 或 `NotImplemented`，把名义检查与结构化判断结合起来。

```python
from abc import ABC

class Closeable(ABC):
    @classmethod
    def __subclasshook__(cls, C: type) -> bool:
        if cls is Closeable:
            if any("close" in B.__dict__ and B.__dict__["close"] is not None for B in C.__mro__):
                return True
        return NotImplemented

class CustomStream:
    def close(self) -> None:
        pass

print(isinstance(CustomStream(), Closeable))  # True
print(issubclass(CustomStream, Closeable))    # True
```

在选型上：如果目标是在**静态类型检查阶段**表达“只要具备指定方法签名即可兼容”，优先使用 `typing.Protocol`（PEP 544，无需继承，详情见 [类型注解与静态检查](10-type-annotations.md)）；如果需要在**运行期**拦截未实现接口的子类实例化，或者希望子类直接继承一组现成的 Mixin 方法，则使用 `abc.ABC`。

### `collections.abc` 标准容器抽象基类

编写通用函数做容器接口检测，或自定义标准容器时，应直接使用 `collections.abc` 中的抽象基类；继承它们只需实现少量核心抽象方法即可获得成套配套方法：

| 抽象基类 | 父 ABC | 必须实现的抽象方法 | 自动提供的 Mixin 方法 |
| :--- | :--- | :--- | :--- |
| `Iterable` | — | `__iter__` | — |
| `Iterator` | `Iterable` | `__next__` | `__iter__`（返回 `self`） |
| `Sized` | — | `__len__` | — |
| `Container` | — | `__contains__` | — |
| `Collection` | `Sized`, `Iterable`, `Container` | `__len__`, `__iter__`, `__contains__` | — |
| `Sequence` | `Reversible`, `Collection` | `__getitem__`, `__len__` | `__contains__`, `__iter__`, `__reversed__`, `index`, `count` |
| `MutableSequence` | `Sequence` | `__getitem__`, `__setitem__`, `__delitem__`, `__len__`, `insert` | 继承 `Sequence` + `append`, `reverse`, `extend`, `pop`, `remove`, `__iadd__` |
| `Mapping` | `Collection` | `__getitem__`, `__iter__`, `__len__` | `__contains__`, `keys`, `items`, `values`, `get`, `__eq__`, `__ne__` |
| `MutableMapping` | `Mapping` | `__getitem__`, `__setitem__`, `__delitem__`, `__iter__`, `__len__` | 继承 `Mapping` + `pop`, `popitem`, `clear`, `update`, `setdefault` |
| `Set` | `Collection` | `__contains__`, `__iter__`, `__len__` | 集合比较（`<`, `<=`, `==`）与集合运算（`&`, `\|`, `-`, `^`, `isdisjoint`） |

## 数据类（`@dataclass`）与枚举（`enum`） { #dataclassenum }

### `@dataclass` 自动生成样板方法

`dataclasses.dataclass`（PEP 557）扫描类上的类型注解，按字段声明顺序自动生成 `__init__`、`__repr__`、`__eq__`（按同类型全部字段值比较，而非普通类的地址比较）以及支持模式匹配的 `__match_args__`。标注为 `typing.ClassVar[T]` 的属性会被视作类属性，不进入实例字段和 `__init__` 参数。

```python
from dataclasses import dataclass
from typing import ClassVar

@dataclass
class Point2D:
    x: float
    y: float = 0.0
    dimension: ClassVar[int] = 2

p1 = Point2D(3.0, 4.0)
p2 = Point2D(3.0, 4.0)
print(p1 == p2, repr(p1), Point2D.dimension)  # True Point2D(x=3.0, y=4.0) 2
```

### `field()` 精细化配置

`@dataclass` 禁止直接将 `list`、`dict`、`set` 等可变对象设为字段默认值（类定义期直接抛 `ValueError`），必须借助 `dataclasses.field(default_factory=...)` 在每次实例化时生成独立对象。

| `field()` 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `default` | `MISSING` | 不可变默认值 |
| `default_factory` | `MISSING` | 零参可调用对象（如 `list`、`dict`、`uuid.uuid4`），每次实例化调用 |
| `init` | `True` | `False` 时不生成 `__init__` 形参，常与 `__post_init__` 配合计算派生字段 |
| `repr` | `True` | `False` 时在 `__repr__` 中隐藏字段（如密码、密钥、大型缓存） |
| `compare` | `True` | `False` 时不参与 `__eq__` 与排序比较 |
| `hash` | `None` | 默认跟随 `compare` 决定是否参与 `__hash__` |
| `kw_only` | `MISSING` | 仅将该字段设为仅关键字参数（Python 3.10+） |

```python
from dataclasses import dataclass, field

@dataclass
class UserAccount:
    username: str
    password_hash: str = field(repr=False, compare=False)
    roles: list[str] = field(default_factory=list, compare=False)

u1 = UserAccount("alice", "sha256:secret1")
u2 = UserAccount("alice", "sha256:secret2", roles=["admin"])
u1.roles.append("viewer")

print(u1)        # UserAccount(username='alice', roles=['viewer'])
print(u1 == u2)  # True
print(u2.roles)  # ['admin']
```

### `__post_init__` 与 `InitVar`

若定义了 `__post_init__`，自动生成的 `__init__` 在完成字段赋值后会自动调用它，适合做交叉校验或计算派生字段。若某个参数只在初始化时使用、不需要作为实例字段长期保留，可将其标注为 `dataclasses.InitVar[T]`；该参数会传入 `__init__` 并原样转发给 `__post_init__`，不会写入实例的 `__dict__`（若在类体中为 `InitVar` 指定了默认值，该默认值仅作为类属性保留）。

```python
from dataclasses import InitVar, dataclass, field

@dataclass
class Rectangle:
    width: float
    height: float
    scale: InitVar[float] = 1.0
    area: float = field(init=False)

    def __post_init__(self, scale: float) -> None:
        if self.width <= 0 or self.height <= 0 or scale <= 0:
            raise ValueError("Dimensions and scale must be positive")
        self.width *= scale
        self.height *= scale
        self.area = self.width * self.height

rect = Rectangle(3.0, 4.0, scale=2.0)
print(rect.width, rect.height, rect.area, "scale" in rect.__dict__)  # 6.0 8.0 48.0 False
```

### 装饰器级开关：`frozen`、`slots`、`kw_only`、`order`

- **`frozen=True`**：初始化后禁止修改字段（触发 `FrozenInstanceError`），并自动生成 `__hash__` 使其可作为字典键或放入集合。在 `frozen=True` 的 `__post_init__` 中设置派生字段时，需调用 `object.__setattr__(self, "attr", val)`。
- **`slots=True`**（Python 3.10+）：自动生成 `__slots__` 移除实例 `__dict__`，显著减少大量小对象的内存占用，并阻止拼写错误导致的意外动态属性挂载。
- **`kw_only=True`**（Python 3.10+）：将所有字段设为仅关键字参数，解决子类继承带默认值字段的父 dataclass 后无法新增必填字段的问题。
- **`order=True`**：按字段声明顺序自动生成 `__lt__`、`__le__`、`__gt__`、`__ge__`。

```python
from dataclasses import FrozenInstanceError, dataclass

@dataclass(frozen=True, slots=True, order=True, kw_only=True)
class SemanticVersion:
    major: int
    minor: int
    patch: int = 0

v1 = SemanticVersion(major=1, minor=2)
v2 = SemanticVersion(major=1, minor=10, patch=1)

print(v1 < v2, v1 in {v1, v2}, hasattr(v1, "__dict__"))  # True True False

try:
    v1.major = 2  # type: ignore[misc]
except FrozenInstanceError as exc:
    print(type(exc).__name__, exc)  # FrozenInstanceError cannot assign to field 'major'
```

### `enum` 枚举体系

使用标准库 `enum` 可以用具名枚举成员替代散落的魔术数字与魔术字符串：

| 枚举基类 / 工具 | 特点与适用场景 |
| :--- | :--- |
| `Enum` | 强类型枚举，成员有 `.name` 与 `.value`，不与原始值相等（`Color.RED == 1` 为 `False`），建议用 `is` 判等 |
| `IntEnum` | 同时继承 `int` 与 `Enum`，可直接参与整数比较或算术运算 |
| `StrEnum`（Python 3.11+） | 同时继承 `str` 与 `Enum`，`f"{Env.DEV}"` 直接输出其字符串值，适合配置项与 JSON API |
| `Flag` / `IntFlag` | 支持按位运算（`\|`、`&`、`in`、`~`）的位掩码枚举，适合权限与多选特性标志 |
| `@unique` | 禁止出现重复 `.value` 别名，重复时在类定义期抛出 `ValueError` |
| `auto()` | 自动赋值：`Enum`/`IntEnum` 从 1 递增，`Flag` 按 2 的幂次递增，`StrEnum` 生成小写成员名 |

```python
from enum import Flag, StrEnum, auto, unique

@unique
class Environment(StrEnum):
    DEV = auto()
    STAGING = auto()
    PROD = auto()

class Permission(Flag):
    READ = auto()
    WRITE = auto()
    EXECUTE = auto()
    RW = READ | WRITE

print(Environment.PROD == "prod", f"env={Environment.DEV}")  # True env=dev
print(Environment("staging") is Environment.STAGING)         # True

user_perm = Permission.READ | Permission.WRITE
print(user_perm is Permission.RW, Permission.READ in user_perm, Permission.EXECUTE in user_perm)
# True True False
```

## 习题

??? question "习题 1：用 `super()` 协作式多重继承构建文本处理流水线"

    设计一组协作式文本处理器：

    1. `BaseProcessor` 定义协作式 `__init__(self, **kwargs)` 与 `process(self, text: str) -> str`（原样返回 `text`）；
    2. `StripProcessor`、`LowerProcessor` 分别先调用 `super().process(text)`，再去除首尾空白或转小写；
    3. `PrefixProcessor` 通过仅关键字参数 `prefix: str` 初始化并向 `super().__init__(**kwargs)` 转发，在 `super().process(text)` 前拼接 `self.prefix`；
    4. 定义 `class CleanTagProcessor(PrefixProcessor, LowerProcessor, StripProcessor): pass`。写出它的 `__mro__` 顺序，并解释为何 `CleanTagProcessor(prefix="#").process("  PyTHon  ")` 的结果是 `"#python"`。

    ??? note "参考解答"

        `CleanTagProcessor.__mro__` 为：`(CleanTagProcessor, PrefixProcessor, LowerProcessor, StripProcessor, BaseProcessor, object)`。

        每个处理器都先调用 `super().process(text)` 深入到最底层的 `BaseProcessor` 取得原文本，随后按回栈顺序依次执行 `StripProcessor` -> `LowerProcessor` -> `PrefixProcessor`：

        ```python
        class BaseProcessor:
            def __init__(self, **kwargs: object) -> None:
                super().__init__(**kwargs)

            def process(self, text: str) -> str:
                return text

        class StripProcessor(BaseProcessor):
            def process(self, text: str) -> str:
                return super().process(text).strip()

        class LowerProcessor(BaseProcessor):
            def process(self, text: str) -> str:
                return super().process(text).lower()

        class PrefixProcessor(BaseProcessor):
            def __init__(self, *, prefix: str, **kwargs: object) -> None:
                super().__init__(**kwargs)
                self.prefix = prefix

            def process(self, text: str) -> str:
                return f"{self.prefix}{super().process(text)}"

        class CleanTagProcessor(PrefixProcessor, LowerProcessor, StripProcessor):
            pass

        print([c.__name__ for c in CleanTagProcessor.__mro__])
        print(CleanTagProcessor(prefix="#").process("  PyTHon  "))  # #python
        ```

??? question "习题 2：结合 `abc.ABC` 与 `@classmethod` 实现多态反序列化基类"

    定义抽象基类 `SerializableEntity(ABC)`：

    1. 包含抽象类方法 `expected_type(cls) -> str` 与抽象实例方法 `to_dict(self) -> dict[str, object]`；
    2. 提供具体类方法 `from_dict(cls, payload: dict[str, object]) -> Self`：校验 `payload.get("type") == cls.expected_type()`（不匹配则抛 `ValueError`），剔除 `"type"` 后解包传给 `cls(**kwargs)`；
    3. 实现具体子类 `OrderEntity(order_id: int, amount: float)` 并验证序列化往返。

    ??? note "参考解答"

        `@classmethod` 与 `@abstractmethod` 组合时，`@abstractmethod` 写在最内层；`from_dict` 中调用 `cls(**kwargs)` 可确保任意子类复用该方法时构造出对应的子类实例：

        ```python
        from abc import ABC, abstractmethod
        from typing import Self

        class SerializableEntity(ABC):
            @classmethod
            @abstractmethod
            def expected_type(cls) -> str: ...

            @abstractmethod
            def to_dict(self) -> dict[str, object]: ...

            @classmethod
            def from_dict(cls, payload: dict[str, object]) -> Self:
                actual_type = payload.get("type")
                if actual_type != cls.expected_type():
                    raise ValueError(f"Expected {cls.expected_type()!r}, got {actual_type!r}")
                kwargs = {k: v for k, v in payload.items() if k != "type"}
                return cls(**kwargs)  # type: ignore[arg-type]

        class OrderEntity(SerializableEntity):
            def __init__(self, order_id: int, amount: float) -> None:
                self.order_id = order_id
                self.amount = amount

            @classmethod
            def expected_type(cls) -> str:
                return "order"

            def to_dict(self) -> dict[str, object]:
                return {"type": self.expected_type(), "order_id": self.order_id, "amount": self.amount}

        raw = {"type": "order", "order_id": 9527, "amount": 199.5}
        order = OrderEntity.from_dict(raw)
        print(type(order).__name__, order.to_dict())
        # OrderEntity {'type': 'order', 'order_id': 9527, 'amount': 199.5}
        ```

??? question "习题 3：用 `@dataclass(frozen=True, slots=True)` 与 `InitVar` 实现不可变金额对象"

    设计不可变值对象 `Money`：

    1. 启用 `frozen=True` 与 `slots=True`；
    2. 字段包括 `cents: int = 0`、`currency: str = "CNY"`，以及不出现在 `__init__` 且不参与比较的派生字段 `formatted: str = field(init=False, compare=False)`；
    3. 定义初始化专用参数 `raw_yuan: InitVar[float | None] = None`：传入 `raw_yuan` 时在 `__post_init__` 中用 `round(raw_yuan * 100)` 计算 `cents`，将 `currency` 转为大写，并生成 `formatted`（如 `"CNY 19.99"`）。

    ??? note "参考解答"

        在 `frozen=True` 的数据类中，直接写 `self.attr = val` 会被拦截并报 `FrozenInstanceError`，因此在 `__post_init__` 中必须通过 `object.__setattr__` 完成初始化赋值：

        ```python
        from dataclasses import InitVar, dataclass, field

        @dataclass(frozen=True, slots=True)
        class Money:
            cents: int = 0
            currency: str = "CNY"
            raw_yuan: InitVar[float | None] = None
            formatted: str = field(init=False, compare=False)

            def __post_init__(self, raw_yuan: float | None) -> None:
                final_cents = round(raw_yuan * 100) if raw_yuan is not None else self.cents
                norm_currency = self.currency.upper()
                object.__setattr__(self, "cents", final_cents)
                object.__setattr__(self, "currency", norm_currency)
                object.__setattr__(self, "formatted", f"{norm_currency} {final_cents / 100:.2f}")

        m1 = Money(raw_yuan=19.99, currency="cny")
        m2 = Money(cents=1999, currency="CNY")
        print(m1.formatted, m1 == m2, {m1: "Paid"}[m2])  # CNY 19.99 True Paid
        ```

## 参考资料

- [Python 官方文档：Classes](https://docs.python.org/3/tutorial/classes.html)
- [Python 官方文档：`abc` 模块](https://docs.python.org/3/library/abc.html)
- [Python 官方文档：`dataclasses` 模块](https://docs.python.org/3/library/dataclasses.html)
- [Python 官方文档：`enum` 模块](https://docs.python.org/3/library/enum.html)
- [The Python 2.3 Method Resolution Order (C3 Linearization)](https://www.python.org/download/releases/2.3/mro/)
