# 属性访问、描述符与元编程

本文系统梳理 Python 的运行时自省与反射、`@property` 与属性查找钩子、描述符协议与四级属性查找优先级、`__slots__` 内存布局、`__init_subclass__` 与元类生命周期，以及 `eval`/`exec` 安全边界与 `ast` 语法树操作。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

点号访问既可能直接取出保存在实例字典里的值，也可能触发类上的描述符或计算代码。搞清属性查找的先后顺序和类的构造流程，就能准确决定什么时候用普通属性、什么时候用描述符或类钩子，而什么时候才真正需要元类。

## 读取一个属性，为什么会运行代码

```python
import inspect


class Rectangle:
    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height

    @property
    def area(self) -> int:
        return self.width * self.height


box = Rectangle(3, 4)
box.__dict__["area"] = 100
print(box.area, vars(box)["area"])
print(type(inspect.getattr_static(box, "area")).__name__)
box.width = 5
print(box.area)
```

输出：

```text
12 100
property
20
```

即使直接往实例字典 `box.__dict__` 写入了同名键 `"area"`，正常读取 `box.area` 仍返回 `12`。原因在于类上的 `@property` 是数据描述符，在属性查找链中优先于实例字典。`inspect.getattr_static` 可以在不触发任何代码执行的前提下查看原始描述符对象。修改 `box.width` 后再次读取，`area` 随之变为 `20`。

上面直接写 `__dict__` 只为了演示优先级；日常代码中，对没有 setter 的 `box.area` 赋值会直接触发 `AttributeError`。如果某个操作涉及网络请求或明显耗时，应写成显式方法而非 `@property`，提醒调用方它有执行成本。

## 自省、反射与 `inspect` { #introspectionreflection }

### 运行时自省的七个内置函数

**自省（Introspection）**指在运行期只读查询对象的类型、继承关系和内部属性；**反射（Reflection）**则进一步通过字符串名动态读取、修改、调用或删除属性。

| 内置函数 | 语义与底层行为 | 使用注意事项 |
| :--- | :--- | :--- |
| `type(obj)` | 返回 `obj.__class__`（直接类型） | 不沿继承链匹配；除非要求精确类，否则优先用 `isinstance()` |
| `isinstance(obj, cls)` | 判断对象是否为指定类或子类实例，支持 `int \| str` 联合类型与虚拟子类 | `bool` 是 `int` 的子类（`isinstance(True, int)` 为 `True`） |
| `issubclass(sub, cls)` | 判断类 `sub` 是否为 `cls` 的子类（类自身视为自己的子类） | 第一参数必须是类对象，否则抛 `TypeError` |
| `id(obj)` | 返回对象的唯一整数标识（CPython 中为内存地址） | 对象回收后地址可能被新对象复用 |
| `callable(obj)` | 检查对象能否通过 `obj()` 调用（类是否定义了 `__call__`） | 函数、绑定方法、类以及实现 `__call__` 的实例均返回 `True` |
| `dir([obj])` | 汇总实例、类及基类（MRO）上的属性名列表 | 可由 `__dir__()` 定制；无参调用返回当前局部作用域名字列表 |
| `vars([obj])` | 返回 `obj.__dict__`；无参时等价于 `locals()` | 使用纯 `__slots__` 且未保留 `"__dict__"` 的实例调用会抛 `TypeError` |

```python
class BasePlugin:
    version: str = "1.0"


class MarkdownPlugin(BasePlugin):
    def __init__(self, ext: str = ".md") -> None:
        self.ext = ext

    def __call__(self, text: str) -> str:
        return f"<p>{text}</p>"


plugin = MarkdownPlugin()
print(type(plugin) is BasePlugin, isinstance(plugin, BasePlugin))
print(callable(plugin), vars(plugin), "version" in dir(plugin))
```

输出：

```text
False True
True {'ext': '.md'} True
```

### 动态属性反射与 `hasattr()` 陷阱

当属性名来自配置或外部输入时，使用四个反射函数替代硬编码的点号访问：

| 反射函数 | 等价语法 | 缺失或异常行为 |
| :--- | :--- | :--- |
| `getattr(obj, "x")` | `obj.x` | 缺失时抛出 `AttributeError` |
| `getattr(obj, "x", default)` | 尝试 `obj.x`，缺失返回 `default` | 返回默认值 |
| `hasattr(obj, "x")` | 调用 `getattr(obj, "x")` 并捕获 `AttributeError` | 返回 `bool`（会触发 `@property` 计算） |
| `setattr(obj, "x", val)` | `obj.x = val` | 目标为只读属性或未声明槽位时抛出 `AttributeError` |
| `delattr(obj, "x")` | `del obj.x` | 属性不存在时抛出 `AttributeError` |

```python
class Config:
    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = 8000


cfg = Config()
for key, val in {"port": 9090, "debug": True}.items():
    setattr(cfg, key, val)

print(getattr(cfg, "port"), getattr(cfg, "timeout", 30))
delattr(cfg, "debug")
print("debug 存在:", hasattr(cfg, "debug"))
```

输出：

```text
9090 30
debug 存在: False
```

> `hasattr(obj, name)` 内部实际上执行了 `getattr(obj, name)` 并吞掉 `AttributeError`。这会带来两个问题：一是如果属性是耗时或有副作用的 `@property`，先 `hasattr` 再 `getattr` 会执行两遍；二是如果 `@property` 内部因缺陷抛出 `AttributeError`，`hasattr` 会把它吞掉并误报 `False`。常规写法应直接用 `getattr(obj, name, default)` 或 `try ... except AttributeError:`，一次查找完成。

### 基于 `getattr` 的约定式方法分派

在命令路由器、AST 访问器（`ast.NodeVisitor`）或 HTTP 请求处理器中，通过固定前缀加 `getattr` 可以避免冗长的 `if-elif` 分支，同时防止外部输入直接调用 `__init__` 等内部方法：

```python
from typing import Any


class CommandDispatcher:
    def dispatch(self, command: str, *args: Any, **kwargs: Any) -> str:
        handler = getattr(self, f"cmd_{command.lower()}", self._unknown)
        if not callable(handler):
            return self._unknown(command)
        return handler(*args, **kwargs)

    def _unknown(self, *args: Any, **kwargs: Any) -> str:
        return "ERROR: Unknown command"

    def cmd_ping(self) -> str:
        return "PONG"

    def cmd_echo(self, message: str, *, upper: bool = False) -> str:
        return message.upper() if upper else message


router = CommandDispatcher()
print(router.dispatch("ping"))
print(router.dispatch("echo", "hello", upper=True))
print(router.dispatch("drop_table"))
```

输出：

```text
PONG
HELLO
ERROR: Unknown command
```

### `inspect` 模块核心能力

框架级代码（如依赖注入、测试夹具解析、文档生成器）常用标准库 `inspect` 检视对象结构：

- **`inspect.signature(fn)`**：解析函数签名，返回包含参数名称、参数种类（`POSITIONAL_ONLY`、`POSITIONAL_OR_KEYWORD`、`VAR_POSITIONAL`、`KEYWORD_ONLY`、`VAR_KEYWORD`）、默认值和注解的 `Signature` 对象；`sig.bind(*args, **kwargs)` 与 `apply_defaults()` 可以在不执行函数的情况下模拟实参绑定。
- **精细类型判定**：`isfunction()`（普通函数）、`ismethod()`（已绑定实例或类的方法）、`isgeneratorfunction()`、`iscoroutinefunction()`。
- **静态查找与源码/栈帧**：`inspect.getattr_static()` 在不触发描述符和 `__getattr__` 的情况下查看原始属性定义；`inspect.getsource()` 获取源码；`inspect.currentframe()` 获取当前栈帧。

```python
import inspect


def build_query(table: str, /, limit: int = 10, *, strict: bool = True) -> str:
    return f"{table}:{limit}:{strict}"


sig = inspect.signature(build_query)
print([(p.name, p.kind.name, p.default) for p in sig.parameters.values()])

bound = sig.bind("orders", strict=False)
bound.apply_defaults()
print("模拟绑定:", dict(bound.arguments))


class Service:
    def run(self) -> None:
        pass


print("类上 vs 实例上:", inspect.isfunction(Service.run), inspect.ismethod(Service().run))
```

输出：

```text
[('table', 'POSITIONAL_ONLY', <class 'inspect._empty'>), ('limit', 'POSITIONAL_OR_KEYWORD', 10), ('strict', 'KEYWORD_ONLY', True)]
模拟绑定: {'table': 'orders', 'limit': 10, 'strict': False}
类上 vs 实例上: True True
```

## 计算属性与属性访问钩子 { #property }

### `@property` 与渐进式接口演进

Python 不提倡一开始就为所有字段写 `getX()` / `setX()`。设计类时可以直接暴露普通公开属性 `obj.celsius`；当后续需要补充范围校验或派生计算时，再改为 `@property`——外部读写语法保持不变。初始化时在 `__init__` 里直接赋值给 `self.celsius`（而不是 `self._celsius`），可以自动复用 `@celsius.setter` 的校验逻辑：

```python
class Temperature:
    def __init__(self, celsius: float) -> None:
        self.celsius = celsius

    @property
    def celsius(self) -> float:
        return self._celsius

    @celsius.setter
    def celsius(self, value: float) -> None:
        if value < -273.15:
            raise ValueError("Temperature cannot be below -273.15°C")
        self._celsius = float(value)

    @property
    def fahrenheit(self) -> float:
        return self._celsius * 9.0 / 5.0 + 32.0


temp = Temperature(25.0)
print(temp.celsius, temp.fahrenheit)
```

输出：

```text
25.0 77.0
```

### `@functools.cached_property`

如果只读派生属性的计算开销较大且依赖的数据不变，可以使用 `functools.cached_property`。它是一个**非数据描述符**（只实现了 `__get__`）：

1. 首次读取 `obj.summary_stats` 时，`obj.__dict__` 中不存在该键，触发 `cached_property.__get__` 计算并把结果写进 `obj.__dict__["summary_stats"]`。
2. 后续再次读取时，实例 `__dict__` 优先级高于非数据描述符，直接以 `O(1)` 命中字典返回，不再调用方法。
3. 执行 `del obj.summary_stats` 删掉字典键即可让缓存失效，下次访问重新计算。

```python
from functools import cached_property


class DatasetReport:
    def __init__(self, numbers: tuple[int, ...]) -> None:
        self.numbers = numbers
        self.compute_count = 0

    @cached_property
    def summary_stats(self) -> dict[str, float]:
        self.compute_count += 1
        total = sum(self.numbers)
        return {"sum": float(total), "mean": total / len(self.numbers)}


report = DatasetReport((10, 20, 30))
print("首次:", report.summary_stats, "计算次数:", report.compute_count)
print("命中缓存:", report.summary_stats["mean"], "计算次数:", report.compute_count)
del report.summary_stats
print("失效重算:", report.summary_stats["sum"], "计算次数:", report.compute_count)
```

输出：

```text
首次: {'sum': 60.0, 'mean': 20.0} 计算次数: 1
命中缓存: 20.0 计算次数: 1
失效重算: 60.0 计算次数: 2
```

因为 `@cached_property` 需要把计算结果回写到实例的 `__dict__`，在声明了纯 `__slots__`（未包含 `"__dict__"`）的类上使用它会在首次访问时抛出 `TypeError`。

### `__getattr__` 与 `__getattribute__`

| 对比维度 | `__getattr__(self, name)` | `__getattribute__(self, name)` |
| :--- | :--- | :--- |
| 触发时机 | 仅当常规查找全部失败、即将抛出 `AttributeError` 时作为兜底调用 | 无条件拦截实例的一切点号访问（包括已存在属性、方法甚至 `self.__dict__`） |
| 性能开销 | 对已存在属性的正常访问零额外开销 | 每次属性读取都多一层 Python 函数调用 |
| 递归风险 | 低（避免在内部访问另一个不存在属性即可） | 很高：内部写 `self.x` 或 `self.__dict__` 都会再次触发自身导致 `RecursionError` |
| 典型场景 | 动态 API/RPC 路径代理、缺失属性回退 | 极少数需要全面拦截的透明代理或访问审计 |

```python
class DynamicAPIClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def __getattr__(self, endpoint: str) -> "DynamicAPIClient":
        if endpoint.startswith("_"):
            raise AttributeError(endpoint)
        return DynamicAPIClient(f"{self.base_url}/{endpoint}")

    def url(self) -> str:
        return self.base_url


client = DynamicAPIClient("https://api.kosmigen.com")
print(client.v1.users.profile.url())
```

输出：

```text
https://api.kosmigen.com/v1/users/profile
```

### `__setattr__`、`__delattr__` 与避免无限递归

定义了 `__setattr__(self, name, value)` 或 `__delattr__(self, name)` 后，所有属性赋值（包括 `__init__` 里的 `self.x = 1`）和删除都会经过它们。避免无限递归的固定写法是始终通过 `super()` 委托给父类：

- 在 `__getattribute__` 内读取自身属性时，调用 `super().__getattribute__(name)`（不要写 `self.xxx`）。
- 在 `__setattr__` 内落盘属性时，调用 `super().__setattr__(name, value)`（不要写 `self.name = value`，也不要直接操作 `self.__dict__`，否则会绕过数据描述符且不兼容 `__slots__`）。

```python
class FrozenAfterInit:
    _frozen: bool = False

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        super().__setattr__("_frozen", True)

    def __setattr__(self, name: str, value: object) -> None:
        if self._frozen:
            raise AttributeError(f"Cannot modify {name!r} on frozen instance")
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        if self._frozen:
            raise AttributeError(f"Cannot delete {name!r} on frozen instance")
        super().__delattr__(name)


endpoint = FrozenAfterInit("localhost", 5432)
print(endpoint.host, endpoint.port)
try:
    endpoint.port = 3306
except AttributeError as exc:
    print("拦截修改:", exc)
```

输出：

```text
localhost 5432
拦截修改: Cannot modify 'port' on frozen instance
```

## 描述符协议与属性查找优先级 { #descriptor-protocol }

### 描述符协议的四个方法

只要一个类实现了 `__get__`、`__set__` 或 `__delete__` 中的任意一个，并且把它的实例作为**类属性**挂载在宿主类（Owner Class）上，它就是一个描述符：

| 方法 | 触发时机 | 参数说明 |
| :--- | :--- | :--- |
| `__set_name__(self, owner, name)` | 宿主类 `owner` 创建完成时自动调用一次（PEP 487） | `owner` 为宿主类，`name` 为类属性名字符串，省去重复传入字段名 |
| `__get__(self, instance, owner=None)` | 读取 `obj.attr` 或 `Owner.attr` 时触发 | 通过实例访问时 `instance` 为 `obj`；通过类访问时 `instance` 为 `None`（惯例返回 `self` 便于自省） |
| `__set__(self, instance, value)` | 实例赋值 `obj.attr = value` 时触发 | 对类赋值 `Owner.attr = value` 不会触发 `__set__`，而是直接覆盖类上的描述符 |
| `__delete__(self, instance)` | 执行 `del obj.attr` 时触发 | `instance` 为目标宿主实例 |

### 数据描述符、非数据描述符与四级查找链

描述符按实现的方法分为两类：

- **数据描述符（Data Descriptor）**：定义了 `__set__` 和/或 `__delete__`（通常同时定义 `__get__`）。注意，只写了 getter 的 `@property` 依然在底层实现了抛 `AttributeError` 的 `__set__`，因此 `@property` **永远是数据描述符**。
- **非数据描述符（Non-Data Descriptor）**：仅定义了 `__get__`，例如类里的普通函数、`@classmethod`、`@staticmethod` 和 `@cached_property`。

在未重写 `__getattribute__` 的情况下，访问 `obj.attr` 时 `object.__getattribute__` 严格遵循四级优先级：

```mermaid
flowchart TD
    A["访问 obj.attr"] --> B{"type(obj).__mro__ 中存在数据描述符?"}
    B -- "是" --> C["第 1 级：调用 desc.__get__(obj, type(obj))"]
    B -- "否" --> D{"obj.__dict__ 中存在键 'attr'?"}
    D -- "是" --> E["第 2 级：返回 obj.__dict__['attr']"]
    D -- "否" --> F{"type(obj).__mro__ 中存在非数据描述符或类属性?"}
    F -- "是" --> G["第 3 级：调用 __get__ 或返回类属性值"]
    F -- "否" --> H{"类定义了 __getattr__?"}
    H -- "是" --> I["第 4 级：调用 obj.__getattr__('attr')"]
    H -- "否" --> J["抛出 AttributeError"]
```

下面的代码直接验证数据描述符、实例字典与非数据描述符的优先级顺序：

```python
class DataDesc:
    def __get__(self, instance: object, owner: type | None = None) -> str:
        return "from DataDesc"

    def __set__(self, instance: object, value: object) -> None:
        pass


class NonDataDesc:
    def __get__(self, instance: object, owner: type | None = None) -> str:
        return "from NonDataDesc"


class LookupDemo:
    data_attr = DataDesc()
    non_data_attr = NonDataDesc()


demo = LookupDemo()
vars(demo)["data_attr"] = "from instance __dict__"
vars(demo)["non_data_attr"] = "from instance __dict__"

print("data_attr:", demo.data_attr)
print("non_data_attr:", demo.non_data_attr)
```

输出：

```text
data_attr: from DataDesc
non_data_attr: from instance __dict__
```

### 函数、绑定方法与 `@classmethod` / `@staticmethod` 的底层机制

在类中定义的函数 `def foo(self, x): ...`，通过类访问 `Cls.foo` 是普通函数，通过实例访问 `obj.foo` 却自动绑定了第一个参数 `self`。这是因为 Python 中所有函数对象（`types.FunctionType`）本身都实现了 `__get__`，属于非数据描述符。用纯 Python 可以直接还原 `@staticmethod` 和 `@classmethod` 的行为：

```python
import types
from collections.abc import Callable
from typing import Any


class PureStaticMethod[F: Callable[..., Any]]:
    def __init__(self, fn: F) -> None:
        self.fn = fn

    def __get__(self, instance: object, owner: type | None = None) -> F:
        return self.fn


class PureClassMethod[R]:
    def __init__(self, fn: Callable[..., R]) -> None:
        self.fn = fn

    def __get__(self, instance: object, owner: type | None = None) -> Callable[..., R]:
        if owner is None:
            owner = type(instance)
        return types.MethodType(self.fn, owner)


class Greeter:
    def normal_method(self, msg: str) -> str:
        return f"normal:{msg}"

    @PureStaticMethod
    def static_hi(msg: str) -> str:
        return f"static:{msg}"

    @PureClassMethod
    def class_hi(cls, msg: str) -> str:
        return f"{cls.__name__}:{msg}"


g = Greeter()
raw_fn = Greeter.__dict__["normal_method"]
bound = raw_fn.__get__(g, Greeter)
print(bound("ok"), g.static_hi("ok"), g.class_hi("ok"), Greeter.class_hi("ok"))
```

输出：

```text
normal:ok static:ok Greeter:ok Greeter:ok
```

### 实战模式：结合 `__set_name__` 的通用字段校验描述符

编写描述符时最容易出错的地方，是把值直接存在描述符自身的 `self.value` 上——描述符挂载在**类**上，所有实例共享同一个描述符对象，直接存在 `self` 上会导致不同实例互相覆盖。正确做法是利用 `__set_name__` 生成内部属性名（如 `f"_{name}"`），通过 `getattr`/`setattr` 把数据保存在每个宿主实例 `instance` 自身上，这样既隔离实例状态，也兼容 `__slots__` 且不会引起内存泄漏：

```python
from typing import Any, Self, overload


class BoundedNumber[T: (int, float)]:
    def __init__(
        self,
        expected_type: type[T],
        *,
        min_val: T | None = None,
        max_val: T | None = None,
    ) -> None:
        self.expected_type = expected_type
        self.min_val = min_val
        self.max_val = max_val
        self.public_name = ""
        self.private_name = ""

    def __set_name__(self, owner: type, name: str) -> None:
        self.public_name = name
        self.private_name = f"_{name}"

    @overload
    def __get__(self, instance: None, owner: type) -> Self: ...

    @overload
    def __get__(self, instance: object, owner: type | None = None) -> T: ...

    def __get__(self, instance: object | None, owner: type | None = None) -> Self | T:
        if instance is None:
            return self
        return getattr(instance, self.private_name)

    def __set__(self, instance: object, value: Any) -> None:
        if isinstance(value, bool) or not isinstance(value, self.expected_type):
            raise TypeError(
                f"{self.public_name!r} expects {self.expected_type.__name__}"
            )
        if self.min_val is not None and value < self.min_val:
            raise ValueError(f"{self.public_name!r} must be >= {self.min_val}")
        if self.max_val is not None and value > self.max_val:
            raise ValueError(f"{self.public_name!r} must be <= {self.max_val}")
        setattr(instance, self.private_name, value)


class OrderItem:
    quantity = BoundedNumber(int, min_val=1, max_val=10_000)
    unit_price = BoundedNumber(float, min_val=0.0)

    def __init__(self, quantity: int, unit_price: float) -> None:
        self.quantity = quantity
        self.unit_price = unit_price


item1 = OrderItem(5, 19.9)
item2 = OrderItem(10, 9.9)
print(item1.quantity, item2.quantity, "min_val:", OrderItem.quantity.min_val)
```

输出：

```text
5 10 min_val: 1
```

## 限制实例字段：`__slots__` { #slots }

### `__slots__` 的内存布局与 `member_descriptor`

默认情况下，Python 实例用动态字典 `__dict__` 保存属性并额外携带弱引用指针 `__weakref__`。尽管 CPython 通过键共享字典（PEP 412）和内联值数组（3.11+）不断降低字典开销，当内存中常驻数百万个仅含两三个字段的小对象（如坐标点、行情节点、AST 节点）时，为每个实例维护动态字典的开销依然显著。

在类中声明 `__slots__ = ("x", "y", "z")` 后，类构造器会做三件事：

1. 不再为实例分配 `__dict__` 与 `__weakref__` 槽位。
2. 在实例对象头之后直接紧贴一块定长指针数组，按槽位顺序存放各属性引用。
3. 在类字典中为每个槽位生成一个 C 层级数据描述符 `types.MemberDescriptorType`，访问 `pt.x` 时按固定内存偏移直接读写，不再走字典哈希查找。

| 对比维度 | 默认类（基于 `__dict__`） | 声明 `__slots__` 的类 |
| :--- | :--- | :--- |
| 底层实例存储 | 动态字典 `__dict__` | 定长 C 指针数组 |
| 类级描述符 | 普通实例属性不在 `Cls.__dict__` 中 | 为每个槽位生成 `member_descriptor` 数据描述符 |
| 动态添加未声明属性 | 允许 | 禁止（抛出 `AttributeError`） |
| 适用时机 | 常规业务类 | 大量常驻小对象（先用基准测试确认内存收益） |

```python
import sys
import types


class RegularPoint:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.x, self.y, self.z = x, y, z


class SlottedPoint:
    __slots__ = ("x", "y", "z")

    def __init__(self, x: float, y: float, z: float) -> None:
        self.x, self.y, self.z = x, y, z


p_reg = RegularPoint(1.0, 2.0, 3.0)
p_slot = SlottedPoint(1.0, 2.0, 3.0)
reg_total = sys.getsizeof(p_reg) + sys.getsizeof(p_reg.__dict__)
slot_total = sys.getsizeof(p_slot)

print("有 __dict__:", hasattr(p_reg, "__dict__"), hasattr(p_slot, "__dict__"))
print("描述符类型:", isinstance(SlottedPoint.x, types.MemberDescriptorType))
print("槽位更省内存:", slot_total < reg_total, f"({slot_total} < {reg_total} bytes)")
```

输出（64 位 CPython 示例，具体字节数因版本与平台而异）：

```text
有 __dict__: True False
描述符类型: True
槽位更省内存: True (56 < 344 bytes)
```

使用 `dataclasses` 时（Python 3.10+），只需写 `@dataclass(slots=True)` 即可自动生成 `__slots__`，无需手工同步字段名。

### 保留弱引用与继承体系的三个易错点

如果既想使用 `__slots__`，又需要对实例建立弱引用或允许附加少量动态属性，可以把 `"__weakref__"` 或 `"__dict__"` 显式放进 `__slots__`：

```python
import weakref


class CacheNode:
    __slots__ = ("key", "value", "__weakref__")

    def __init__(self, key: str, value: int) -> None:
        self.key = key
        self.value = value


node = CacheNode("k1", 100)
ref = weakref.ref(node)
print("弱引用有效:", ref() is node)
```

输出：

```text
弱引用有效: True
```

在类继承体系中使用 `__slots__` 时，需要遵守三条规则：

1. **子类忘记声明 `__slots__` 会重新获得 `__dict__`**：即使子类没有新增属性，也必须显式写 `__slots__ = ()`，否则父类省下的内存开销在子类上会失效。
2. **父类未声明 `__slots__` 时，子类也会继承 `__dict__`**：必须从继承链顶端开始统一声明。
3. **不要在子类中重复写父类已有的槽位名**：重复声明会额外分配重复槽位并遮蔽父类的 `member_descriptor`；子类 `__slots__` 只应列出新增字段。

```python
class BaseEntity:
    __slots__ = ("id",)

    def __init__(self, entity_id: int) -> None:
        self.id = entity_id


class UserEntity(BaseEntity):
    __slots__ = ("username",)  # 仅列出子类新增字段

    def __init__(self, entity_id: int, username: str) -> None:
        super().__init__(entity_id)
        self.username = username


user = UserEntity(1, "alice")
print(hasattr(user, "__dict__"), user.id, user.username)
```

输出：

```text
False 1 alice
```

## 类创建钩子与元类 { #init_subclass-metaclass }

### `__init_subclass__(cls, **kwargs)`：不写元类的子类注册钩子

很多原本需要元类完成的任务（如插件自动注册、校验子类必须定义的类属性），用 Python 3.6（PEP 487）引入的 `__init_subclass__` 就能直接解决。每当某个子类类体执行完毕、子类对象刚创建好时，Python 自动调用父类的 `__init_subclass__(cls, **kwargs)`，其中 `cls` 是新生成的子类，且类定义头部的额外关键字参数也会直接传入：

```python
from typing import Any, ClassVar


class SerializerPlugin:
    _registry: ClassVar[dict[str, type["SerializerPlugin"]]] = {}
    format_name: ClassVar[str]

    def __init_subclass__(
        cls, *, fmt: str | None = None, abstract: bool = False, **kwargs: Any
    ) -> None:
        super().__init_subclass__(**kwargs)
        if abstract:
            return
        if not fmt:
            raise TypeError(f"{cls.__name__} must pass fmt=... in class header")
        if fmt in cls._registry:
            raise ValueError(f"Duplicate format: {fmt!r}")
        cls.format_name = fmt
        cls._registry[fmt] = cls

    @classmethod
    def create(cls, fmt: str) -> "SerializerPlugin":
        return cls._registry[fmt]()


class JsonSerializer(SerializerPlugin, fmt="json"):
    pass


class YamlSerializer(SerializerPlugin, fmt="yaml"):
    pass


print("已注册格式:", list(SerializerPlugin._registry))
print("创建实例:", type(SerializerPlugin.create("json")).__name__)
```

输出：

```text
已注册格式: ['json', 'yaml']
创建实例: JsonSerializer
```

### 类本身也是对象：三参数 `type()`

在 Python 中，实例由类创建，而类本身默认都是元类 `type` 的实例（`type` 也是自身的实例：`type(type) is type`；同时 `type` 继承自 `object`：`issubclass(type, object)` 为 `True`）。

写下 `class MyClass(Base): ...` 时，底层实际上是在执行三参数形式的 `type(name, bases, namespace)`：

```python
DynamicGreeter = type(
    "DynamicGreeter",
    (object,),
    {
        "prefix": "Hello",
        "greet": lambda self, name: f"{self.prefix}, {name}!",
    },
)

inst = DynamicGreeter()
print(isinstance(DynamicGreeter, type), issubclass(DynamicGreeter, object))
print(inst.greet("Python"))
```

输出：

```text
True True
Hello, Python!
```

### 元类的完整生命周期

继承 `type` 定义自定义元类（`class MyMeta(type):`）并在类头指定 `metaclass=MyMeta`，可以介入类定义与实例化的全部阶段：

**阶段一：类定义期**

1. `MyMeta.__prepare__(metacls, name, bases, **kwargs)`：在执行类体**之前**调用，返回用于收集类属性的映射对象（默认普通 `dict`）。
2. 执行 `class` 块内的语句，填充该映射。
3. `MyMeta.__new__(metacls, name, bases, namespace, **kwargs)`：分配并构建类对象 `cls`（可在此改造 `bases` 或修改 `namespace`）。
4. `MyMeta.__init__(cls, name, bases, namespace, **kwargs)`：对新建的类对象执行后续初始化。

**阶段二：类实例化期**

调用 `MyModel(*args, **kwargs)` 时，因为 `MyModel` 是 `MyMeta` 的实例，首先触发的是 `MyMeta.__call__(cls, *args, **kwargs)`。默认的 `type.__call__` 会依次调用 `cls.__new__` 与 `cls.__init__`。重写元类的 `__call__` 可以控制单例、对象池或禁止直接实例化。

```python
from collections.abc import MutableMapping
from typing import Any


class NoDuplicateAttrDict(dict[str, Any]):
    """防止在同一个 class 块中重复定义同名方法或属性。"""

    def __setitem__(self, key: str, value: Any) -> None:
        if key in self and not key.startswith("__"):
            raise SyntaxError(f"Duplicate definition in class body: {key!r}")
        super().__setitem__(key, value)


class StrictSingletonMeta(type):
    @classmethod
    def __prepare__(
        metacls, name: str, bases: tuple[type, ...], **kwargs: Any
    ) -> MutableMapping[str, Any]:
        return NoDuplicateAttrDict()

    def __new__(
        metacls,
        name: str,
        bases: tuple[type, ...],
        namespace: MutableMapping[str, Any],
        **kwargs: Any,
    ):
        return super().__new__(metacls, name, bases, dict(namespace), **kwargs)

    def __init__(
        cls,
        name: str,
        bases: tuple[type, ...],
        namespace: MutableMapping[str, Any],
        **kwargs: Any,
    ) -> None:
        super().__init__(name, bases, namespace, **kwargs)
        cls._singleton_instance: Any = None

    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        if cls._singleton_instance is None:
            cls._singleton_instance = super().__call__(*args, **kwargs)
        return cls._singleton_instance


class AppConfig(metaclass=StrictSingletonMeta):
    def __init__(self, env: str = "prod") -> None:
        self.env = env


c1 = AppConfig("prod")
c2 = AppConfig("dev")
print("同一单例:", c1 is c2, "env:", c2.env)

try:
    class BuggyService(metaclass=StrictSingletonMeta):
        def process(self) -> int:
            return 1

        def process(self) -> int:
            return 2
except SyntaxError as exc:
    print("类体查重生效:", exc)
```

输出：

```text
同一单例: True env: prod
类体查重生效: Duplicate definition in class body: 'process'
```

### 元类冲突与元编程手段选型

如果子类多重继承了两个父类 `class Child(BaseA, BaseB):`，而它们的元类 `MetaA` 与 `MetaB` 互不为子类，Python 无法决定应由哪个元类构造 `Child`，会在定义时抛出 `TypeError: metaclass conflict`。解决方式是定义一个同时继承两者的合并元类 `class CombinedMeta(MetaA, MetaB): pass` 并显式指定 `metaclass=CombinedMeta`。

日常开发中应按复杂度由低到高选择工具，不要动辄引入元类：

| 需求场景 | 首选方案 | 理由 |
| :--- | :--- | :--- |
| 单个字段的校验、转换或存取代理 | 描述符 + `__set_name__` | 可复用可组合，不污染元类层级 |
| 改造单个类（生成方法、包装行为、登记路由） | 类装饰器（`@decorator`） | 可自由叠加，不会引发元类冲突 |
| 子类创建时自动注册、校验或绑定类头参数 | `__init_subclass__(cls, **kwargs)` | `object` 原生支持，直观且无元类冲突 |
| 定制类体执行前命名空间（`__prepare__`）、改写 `bases`、定制类对象运算符或 `__instancecheck__` | 元类（Metaclass） | 只有深度介入类对象构造或 `isinstance` 协议（如 `abc.ABCMeta`、`enum.EnumType`、ORM）时才需要 |

## 语法树与动态执行 { #exec-eval-ast }

### `eval`、`exec` 与 `compile`

Python 内置了运行期将字符串或 AST 编译为字节码对象（`types.CodeType`）并执行的接口：

| 内置函数 | 对应 `compile()` 模式 | 行为与返回值 |
| :--- | :--- | :--- |
| `eval(source, globals=None, locals=None)` | `"eval"` | 仅求值单个表达式（不可含赋值、`def`、`import`），直接返回表达式结果 |
| `exec(source, globals=None, locals=None)` | `"exec"` | 执行任意多行语句块，固定返回 `None`（结果从传入的命名空间字典读取） |
| `compile(source, filename, mode)` | `"eval"` / `"exec"` / `"single"` | 预编译源码或 AST 为可复用的代码对象，再交给 `eval()` 或 `exec()` |

```python
formula_code = compile("a * x ** 2 + b * x + c", filename="<formula>", mode="eval")
print("公式求值:", eval(formula_code, {"__builtins__": {}}, {"a": 2, "b": 3, "c": 1, "x": 5}))

namespace: dict[str, object] = {}
exec(
    "def dynamic_adder(n: int) -> int:\n    return n + offset\n",
    {"offset": 100},
    namespace,
)
adder = namespace["dynamic_adder"]
print("动态函数:", adder(23))
```

输出：

```text
公式求值: 66
动态函数: 123
```

### 动态执行的安全边界与 `ast.literal_eval()`

不要把任何不可信的外部输入传给 `eval()` 或 `exec()`，即便传入 `{"__builtins__": {}}` 也不构成安全沙箱：

- 攻击者无需内置函数，仅靠对象自省链 `().__class__.__bases__[0].__subclasses__()` 就能遍历当前进程已加载的所有 `object` 子类并间接执行系统命令。
- 若只需解析包含基本字面量（`str`、`bytes`、`int`、`float`、`complex`、`tuple`、`list`、`dict`、`set`、`bool`、`None`）的文本数据，应使用 `ast.literal_eval()`（或改用 JSON / TOML 等纯数据格式）。`ast.literal_eval()` 只遍历语法树字面量节点，遇到任何函数调用或属性访问会直接抛出 `ValueError`。

```python
import ast

raw = "{'hosts': ('10.0.0.1', '10.0.0.2'), 'ports': [80, 443], 'tls': True}"
print("安全解析:", ast.literal_eval(raw))

try:
    ast.literal_eval("__import__('os').system('whoami')")
except ValueError as exc:
    print("拒绝恶意输入:", type(exc).__name__, "-", str(exc).split(":")[0])
```

输出：

```text
安全解析: {'hosts': ('10.0.0.1', '10.0.0.2'), 'ports': [80, 443], 'tls': True}
拒绝恶意输入: ValueError - malformed node or string on line 1
```

### 使用 `ast` 模块分析与改写代码

标准库 `ast` 暴露了 Python 编译器的抽象语法树前端，常用于静态代码检查（如 linter）或导入期重写（如 `pytest` 的断言重写）：

| 核心接口 | 用途 |
| :--- | :--- |
| `ast.parse(source, mode="exec")` | 将源码字符串解析为 AST 根节点（`ast.Module` / `ast.Expression`） |
| `ast.dump(tree, indent=2)` | 格式化输出节点树，便于调试观察结构 |
| `ast.NodeVisitor` | 只读遍历 AST：覆盖 `visit_<NodeType>`，需要继续遍历子节点时调用 `self.generic_visit(node)` |
| `ast.NodeTransformer` | 原地替换/删除 AST 节点；改写完毕后调用 `ast.fix_missing_locations(tree)` 补齐行号再交给 `compile()` |
| `ast.unparse(tree)` | 将 AST 还原为合法 Python 源码字符串（Python 3.9+） |

```python
import ast


class DangerousCallChecker(ast.NodeVisitor):
    """静态扫描源码中对 eval/exec 的调用位置。"""

    def __init__(self) -> None:
        self.violations: list[tuple[int, str]] = []

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
            self.violations.append((node.lineno, node.func.id))
        self.generic_visit(node)


class ConstantAddFolder(ast.NodeTransformer):
    """在 AST 层面将纯整数常量加法折叠为单个常量。"""

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        if (
            isinstance(node.op, ast.Add)
            and isinstance(node.left, ast.Constant)
            and isinstance(node.right, ast.Constant)
            and type(node.left.value) is int
            and type(node.right.value) is int
        ):
            return ast.Constant(value=node.left.value + node.right.value)
        return node


sample = 'x = int("42")\ny = eval("1 + 2")\n'
checker = DangerousCallChecker()
checker.visit(ast.parse(sample))
print("发现违规调用:", checker.violations)

expr_tree = ast.parse("result = 10 + 20 + 30", mode="exec")
optimized = ast.fix_missing_locations(ConstantAddFolder().visit(expr_tree))
print("折叠后源码:", ast.unparse(optimized))
```

输出：

```text
发现违规调用: [(2, 'eval')]
折叠后源码: result = 60
```

## 习题

??? question "习题 1：用描述符与 `__init_subclass__` 构建轻量级声明式模型"

    不使用元类，仅借助描述符协议（`__set_name__` / `__get__` / `__set__`）和 `__init_subclass__` 实现微型校验模型：

    1. 描述符 `StringField(*, max_length: int)`：赋值时校验值为 `str` 且长度不超过 `max_length`（否则抛 `TypeError` 或 `ValueError`），数据保存在宿主实例自身上。
    2. 基类 `BaseModel`：在 `__init_subclass__` 中沿 MRO 收集子类挂载的所有 `StringField` 字段名到类属性 `__fields__`，并提供通用 `__init__(self, **kwargs)`（检查必填与多余字段）和 `to_dict()`。

    ??? note "参考解答"

        描述符负责单字段命名捕获与类型/长度校验，`__init_subclass__` 在子类定义瞬间汇总全部字段元数据，不需要引入自定义元类。

        ```python
        from typing import Any, ClassVar, Self, overload


        class StringField:
            def __init__(self, *, max_length: int) -> None:
                self.max_length = max_length
                self.name = ""
                self.storage_name = ""

            def __set_name__(self, owner: type, name: str) -> None:
                self.name = name
                self.storage_name = f"_field_{name}"

            @overload
            def __get__(self, instance: None, owner: type) -> Self: ...

            @overload
            def __get__(self, instance: object, owner: type | None = None) -> str: ...

            def __get__(self, instance: object | None, owner: type | None = None) -> Self | str:
                if instance is None:
                    return self
                return getattr(instance, self.storage_name)

            def __set__(self, instance: object, value: Any) -> None:
                if not isinstance(value, str):
                    raise TypeError(f"{self.name!r} must be str")
                if len(value) > self.max_length:
                    raise ValueError(f"{self.name!r} exceeds max_length={self.max_length}")
                setattr(instance, self.storage_name, value)


        class BaseModel:
            __fields__: ClassVar[tuple[str, ...]] = ()

            def __init_subclass__(cls, **kwargs: Any) -> None:
                super().__init_subclass__(**kwargs)
                fields: list[str] = []
                for base in reversed(cls.__mro__):
                    for attr_name, attr_val in base.__dict__.items():
                        if isinstance(attr_val, StringField) and attr_name not in fields:
                            fields.append(attr_name)
                cls.__fields__ = tuple(fields)

            def __init__(self, **kwargs: Any) -> None:
                for field_name in self.__fields__:
                    if field_name not in kwargs:
                        raise TypeError(f"Missing required field: {field_name!r}")
                    setattr(self, field_name, kwargs.pop(field_name))
                if kwargs:
                    raise TypeError(f"Unexpected fields: {list(kwargs)}")

            def to_dict(self) -> dict[str, Any]:
                return {name: getattr(self, name) for name in self.__fields__}


        class Article(BaseModel):
            title = StringField(max_length=10)
            author = StringField(max_length=20)


        post = Article(title="Metaprog", author="Kosmigen")
        print("字段:", Article.__fields__, "内容:", post.to_dict())
        try:
            post.title = "This title is too long"
        except ValueError as exc:
            print("校验拦截:", exc)
        ```

        输出：

        ```text
        字段: ('title', 'author') 内容: {'title': 'Metaprog', 'author': 'Kosmigen'}
        校验拦截: 'title' exceeds max_length=10
        ```

??? question "习题 2：实现带过期时间的 `@ttl_cached_property` 描述符"

    编写一个支持 TTL 过期的缓存属性描述符 `ttl_cached_property(ttl_seconds: float, *, clock=time.monotonic)`：

    1. 在 `ttl_seconds` 窗口内重复访问时直接返回缓存结果，不重新调用方法。
    2. 超过 `ttl_seconds` 后自动重新计算并更新缓存。
    3. 支持通过 `del obj.attr` 手动清空缓存。

    ??? note "参考解答"

        为了在每次访问时都能检查过期时间，缓存不能以同名键写入 `instance.__dict__`（否则会被实例字典直接屏蔽），而是存放在内部键 `f"_ttl_cache_{name}"` 中；定义 `__delete__` 支持 `del obj.attr`（这也让该描述符成为数据描述符，保证每次读取都进入 `__get__`）。

        ```python
        import time
        from collections.abc import Callable
        from typing import Any, Self, overload


        class ttl_cached_property[T]:
            def __init__(
                self,
                ttl_seconds: float,
                *,
                clock: Callable[[], float] = time.monotonic,
            ) -> None:
                self.ttl_seconds = ttl_seconds
                self.clock = clock
                self.fn: Callable[[Any], T] | None = None
                self.cache_key = ""

            def __call__(self, fn: Callable[[Any], T]) -> Self:
                self.fn = fn
                return self

            def __set_name__(self, owner: type, name: str) -> None:
                self.cache_key = f"_ttl_cache_{name}"

            @overload
            def __get__(self, instance: None, owner: type) -> Self: ...

            @overload
            def __get__(self, instance: object, owner: type | None = None) -> T: ...

            def __get__(self, instance: object | None, owner: type | None = None) -> Self | T:
                if instance is None:
                    return self
                if self.fn is None:
                    raise RuntimeError("Descriptor was not bound to a function")
                now = self.clock()
                inst_dict = vars(instance)
                if self.cache_key in inst_dict:
                    expires_at, cached_val = inst_dict[self.cache_key]
                    if now < expires_at:
                        return cached_val
                val = self.fn(instance)
                inst_dict[self.cache_key] = (now + self.ttl_seconds, val)
                return val

            def __delete__(self, instance: object) -> None:
                vars(instance).pop(self.cache_key, None)


        fake_now = 100.0


        class MetricsFetcher:
            def __init__(self) -> None:
                self.calls = 0

            @ttl_cached_property(ttl_seconds=5.0, clock=lambda: fake_now)
            def active_users(self) -> int:
                self.calls += 1
                return self.calls * 10


        fetcher = MetricsFetcher()
        print("首次:", fetcher.active_users, fetcher.calls)
        fake_now = 103.0
        print("未过期:", fetcher.active_users, fetcher.calls)
        fake_now = 106.0
        print("已过期:", fetcher.active_users, fetcher.calls)
        del fetcher.active_users
        print("手动清空后:", fetcher.active_users, fetcher.calls)
        ```

        输出：

        ```text
        首次: 10 1
        未过期: 10 1
        已过期: 20 2
        手动清空后: 30 3
        ```

??? question "习题 3：用 `ast.NodeTransformer` 改写单一比较表达式并记录左右值"

    编写一个 `ComparisonLoggerTransformer(ast.NodeTransformer)`：

    1. 将源码中的单一比较表达式（如 `a == b`、`x > y`，即 `len(node.ops) == 1` 的 `ast.Compare` 节点）改写为调用 `_trace_cmp(left, op_str, right)`。
    2. 改写并编译执行后，既保留原比较结果，又把左右两侧在运行时的真实求值结果记录到日志列表中。

    ??? note "参考解答"

        遍历 `ast.Compare` 时先调用 `self.generic_visit(node)` 处理子表达式，再将支持的单运算符比较替换为 `ast.Call` 节点；最后调用 `ast.fix_missing_locations()` 补齐位置元数据即可交给 `compile()` 执行。

        ```python
        import ast
        from typing import Any

        OP_SYMBOLS: dict[type[ast.cmpop], str] = {
            ast.Eq: "==",
            ast.NotEq: "!=",
            ast.Lt: "<",
            ast.LtE: "<=",
            ast.Gt: ">",
            ast.GtE: ">=",
        }


        class ComparisonLoggerTransformer(ast.NodeTransformer):
            def visit_Compare(self, node: ast.Compare) -> ast.AST:
                self.generic_visit(node)
                if len(node.ops) != 1 or type(node.ops[0]) not in OP_SYMBOLS:
                    return node
                op_str = OP_SYMBOLS[type(node.ops[0])]
                return ast.Call(
                    func=ast.Name(id="_trace_cmp", ctx=ast.Load()),
                    args=[node.left, ast.Constant(value=op_str), node.comparators[0]],
                    keywords=[],
                )


        trace_log: list[str] = []


        def _trace_cmp(left: Any, op: str, right: Any) -> bool:
            res = {
                "==": left == right,
                "!=": left != right,
                "<": left < right,
                "<=": left <= right,
                ">": left > right,
                ">=": left >= right,
            }[op]
            trace_log.append(f"{left!r} {op} {right!r} -> {res}")
            return res


        tree = ast.parse("passed = (2 + 3) == (10 // 2)", mode="exec")
        new_tree = ast.fix_missing_locations(ComparisonLoggerTransformer().visit(tree))
        print("改写源码:", ast.unparse(new_tree))

        ns: dict[str, Any] = {"_trace_cmp": _trace_cmp}
        exec(compile(new_tree, "<ast-demo>", "exec"), ns)
        print("结果:", ns["passed"], "记录:", trace_log)
        ```

        输出：

        ```text
        改写源码: passed = _trace_cmp(2 + 3, '==', 10 // 2)
        结果: True 记录: ['5 == 5 -> True']
        ```

## 参考资料

- [Python 官方文档 — 数据模型（属性访问、描述符与类创建）](https://docs.python.org/3/reference/datamodel.html)
- [Python 官方文档 — 描述符指南（Descriptor Guide）](https://docs.python.org/3/howto/descriptor.html)
- [Python 官方文档 — `inspect` 检查活跃对象](https://docs.python.org/3/library/inspect.html)
- [Python 官方文档 — `ast` 抽象语法树](https://docs.python.org/3/library/ast.html)
- [PEP 487 — Simpler customisation of class creation](https://peps.python.org/pep-0487/)
