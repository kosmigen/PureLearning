# 类型注解与接口设计

本文系统梳理 Python 渐进式类型系统的核心机制与现代语法，涵盖运行期注解求值（含 Python 3.14 的 PEP 649/749）、PEP 695 泛型与型变、联合与字面量类型、`Callable`/`ParamSpec`/`@overload`、`TypeGuard`/`TypeIs`、`TypedDict` 与 `Protocol`。示例基于 Python 3.14（PEP 695 适用于 3.12+，PEP 696/705/742 适用于 3.13+，`annotationlib` 适用于 3.14+）。

如果一个函数既接收字符串列表也接收整数列表，把返回类型写成 `object` 虽然能通过检查，调用方却失去了具体的元素类型信息。类型变量可以精确表达“输入元素是什么类型，返回值就是什么类型”。

## 如何保留输入元素的具体类型

```python
from collections.abc import Sequence


def first[T](items: Sequence[T]) -> T:
    if not items:
        raise ValueError("需要至少一项")
    return items[0]


print(first(["Tea", "Coffee"]).lower())
print(first([2, 3]) + 1)
```

输出：

```text
tea
3
```

第一处调用传入 `list[str]`，静态检查器推断返回值为 `str`；第二处传入 `list[int]`，返回值为 `int`。类型参数只约束编译前的类型关系，序列是否为空仍需要在运行时检查。

如果希望空序列时返回 `None`，返回值应标为 `T | None`。但当序列元素本身就可能是 `None` 时，调用方无法区分“空序列”和“首项为 `None`”，这类场景抛出异常往往比返回 `None` 更清晰。

## 静态约定与运行时检查 { #type-hints }

### 渐进式类型：静态期与运行期解耦

Python 采用渐进式类型（Gradual Typing）：类型注解默认面向开发者、编辑器和静态类型检查器（如 `mypy`、`pyright`/`basedpyright`、`ty`），CPython 在普通函数调用时不会做隐式校验或类型转换。同一个代码库允许未标注代码与严格标注代码共存，团队可以按模块逐步推进。

| 维度 | 静态类型检查期 | 运行期 |
| :--- | :--- | :--- |
| 执行主体 | `mypy`、`pyright`、`basedpyright`、`ty` 等检查器与 IDE | CPython / PyPy 解释器，或 Pydantic、FastAPI 等自省框架 |
| 职责 | 控制流分析、相容性校验、分支穷尽检查、类型缩窄 | 执行字节码；按需读取注解完成数据校验、依赖注入或序列化 |
| 违规后果 | 检查报错或编辑器提示 | 默认无影响（除非显式使用运行期校验库） |
| 性能开销 | 零运行期开销 | 极小的注解存储或延迟求值开销 |

```python
def add_numbers(a: int, b: int) -> int:
    return a + b


# 静态检查器会对此行报错，但 CPython 运行期照常执行字符串拼接
print(add_numbers("hello ", "world"))  # type: ignore[arg-type]
```

输出：

```text
hello world
```

### 变量注解与 `None`、`Never`、`NoReturn`

在返回值注解中，`None` 与 `Never` 表达完全不同的控制流语义：

| 注解形式 | 语义 | 适用场景 |
| :--- | :--- | :--- |
| `-> None` | 函数正常执行结束，返回 `None` | 记录日志、原地修改状态的过程函数 |
| `-> Never`（3.11+ 推荐） | 底类型（空集）：函数不会正常返回，或表示不可达分支的类型 | 必定抛异常的函数、无限循环、配合 `assert_never` 做分支穷尽检查 |
| `-> NoReturn` | 早期与 `Never` 等价的返回值别名 | 现代代码优先统一使用更通用的 `Never` |

```python
from typing import Never, assert_never

retry_limit: int = 3
cached_token: str  # 仅登记注解，不会在命名空间创建变量


def abort_with_error(reason: str) -> Never:
    raise RuntimeError(f"Fatal: {reason}")


type Status = int | str


def handle_status(val: Status) -> str:
    if isinstance(val, int):
        return f"Code: {val}"
    if isinstance(val, str):
        return f"Message: {val}"
    # 若日后 Status 扩充为 int | str | float 而漏写分支，静态检查器会在此报错
    assert_never(val)


print(handle_status(200), handle_status("OK"))
```

输出：

```text
Code: 200 Message: OK
```

### 内置容器泛型化与 `collections.abc` 抽象入参

自 Python 3.9（PEP 585）起，`list`、`dict`、`set`、`tuple` 等内置容器支持直接下标化（运行期返回 `types.GenericAlias`），不再需要从 `typing` 导入大写的 `List`、`Dict`、`Tuple`。

`tuple` 在类型注解中有两种截然不同的形态：

- **定长异构元组（记录模式）**：`tuple[int, str, bool]` 规定长度恰好为 3 且各位置类型固定；空元组写作 `tuple[()]`。
- **变长同构元组（不可变序列模式）**：`tuple[int, ...]` 表示任意长度、元素均为 `int` 的元组。

函数签名设计通常遵循“入参宽、出参具体”的习惯：参数优先使用 `collections.abc` 的抽象接口（`Iterable`、`Sequence`、`Mapping`），方便调用方传入 `list`、`tuple` 或自定义容器；返回值则使用具体容器（`list`、`dict`），便于调用方直接使用全部方法。

```python
from collections.abc import Iterable, Mapping
from types import GenericAlias

user_record: tuple[int, str, bool] = (1001, "Alice", True)
int_stream: tuple[int, ...] = (1, 2, 3)
empty_tuple: tuple[()] = ()

alias = list[int]
print(isinstance(alias, GenericAlias), alias.__origin__, alias.__args__)


def normalize_names(names: Iterable[str], overrides: Mapping[str, str]) -> list[str]:
    return [overrides.get(name, name).strip().lower() for name in names]


print(normalize_names(("Alice ", "BOB"), {"BOB": "Robert"}))
```

输出：

```text
True <class 'list'> (<class 'int'>,)
['alice', 'robert']
```

### `object` 与 `Any` 的区别

`object` 和 `Any` 都能接收任意值，但类型安全性完全相反：

- **`object` 是顶类型**：任何类型都是 `object` 的子类型，因此任何值都可以赋给 `object`；但对 `object` 只能调用通用方法（如 `str()`），不能直接赋给 `int` 或调用 `.upper()`，必须先用 `isinstance` 缩窄类型。
- **`Any` 是动态逃生舱**：它同时关闭两个方向的检查。任何类型可以赋给 `Any`，`Any` 也可以未经校验赋给任何具体类型、访问任何不存在的属性，并且会将这种“不检查”传染给后续表达式。

| 对比维度 | `object`（类型安全顶类型） | `Any`（动态逃生舱） |
| :--- | :--- | :--- |
| 接受任意类型赋值 | 允许 | 允许 |
| 直接赋给具体类型（如 `int`） | 静态报错（需先缩窄） | 放行 |
| 调用未验证属性 `.foo()` | 静态报错 | 放行，返回类型继续为 `Any` |
| 适用场景 | 接收任意对象并在使用前做类型检查 | 兼容未标注遗留代码或底层动态边界 |

```python
def safe_length_or_int(data: object) -> int:
    if isinstance(data, str):
        return len(data.upper())
    if isinstance(data, int) and not isinstance(data, bool):
        return data
    raise TypeError(f"Unsupported type: {type(data).__name__}")


print(safe_length_or_int("hello"), safe_length_or_int(42))
```

输出：

```text
5 42
```

### 注解的运行期存储与延迟求值（PEP 563 -> PEP 649/749）

在 Python 3.0–3.13 默认模式下，函数、类和模块的注解在定义时立即求值并存入 `__annotations__`，这导致类体引用自身（前向引用）会触发 `NameError`，也会在导入时付出不必要的求值开销。围绕这一问题，Python 经历了三代方案：

| 机制 | 工作方式 | 特点与版本状态 |
| :--- | :--- | :--- |
| 立即求值（3.0–3.13 默认） | 定义时立即执行注解表达式 | 前向引用需手写引号 `"Node"`；导入时即求值 |
| PEP 563（`from __future__ import annotations`，3.7+） | 编译期将所有注解变成字符串 | 消除前向引用和导入开销，但丢失词法作用域，运行期 `get_type_hints()` 解析局部类型易失败 |
| PEP 649 / PEP 749（**Python 3.14+ 默认**） | 编译器生成隐藏的惰性求值函数 `__annotate__(format)`，按需计算注解 | 默认延迟求值、原生支持前向引用、保留局部词法作用域，并通过标准库 `annotationlib` 提供多种检视格式 |

在 Python 3.14 中，`annotationlib.get_annotations(obj, format=...)` 支持按三种格式读取注解：

- `Format.VALUE`：求值为真实类型对象（默认）；
- `Format.FORWARDREF`：遇到尚未定义的符号时返回 `ForwardRef` 代理而不报 `NameError`；
- `Format.STRING`：直接返回源码形式的字符串注解。

```python
import annotationlib
import typing


class TreeNode:
    # Python 3.14 默认延迟求值，类体内可直接前向引用 TreeNode 而无需引号
    def __init__(self, value: int, left: TreeNode | None = None) -> None:
        self.value = value
        self.left = left


hints = typing.get_type_hints(TreeNode.__init__)
str_ann = annotationlib.get_annotations(
    TreeNode.__init__, format=annotationlib.Format.STRING
)
print("求值结果:", hints)
print("字符串形式:", str_ann)
```

输出：

```text
求值结果: {'value': <class 'int'>, 'left': __main__.TreeNode | None, 'return': <class 'NoneType'>}
字符串形式: {'value': 'int', 'left': 'TreeNode | None', 'return': 'None'}
```

## 泛型与类型参数（PEP 695）

### 从传统 `TypeVar` 到 PEP 695 原生语法

Python 3.12 之前声明泛型，必须先在模块作用域实例化 `T = TypeVar("T")`，并在类上继承 `Generic[T]`，既冗长又容易把类型变量泄漏到全局命名空间，还需要手算 `covariant` / `contravariant`。

Python 3.12（PEP 695）引入了紧贴函数名、类名或 `type` 别名后的方括号类型参数语法 `[T]`：类型参数拥有独立的词法作用域，不污染模块命名空间，并自动支持前向引用和自动型变推断。

```python
from collections.abc import Callable


class Box[T]:
    def __init__(self, content: T) -> None:
        self._content = content

    def get(self) -> T:
        return self._content

    def map[U](self, fn: Callable[[T], U]) -> Box[U]:
        return Box(fn(self._content))


int_box = Box(42)
str_box = int_box.map(str)
print(int_box.get(), repr(str_box.get()))
print("类型参数:", [p.__name__ for p in Box.__type_params__])
```

输出：

```text
42 '42'
类型参数: ['T']
```

若泛型类同时继承基类，类型参数写在基类括号前面，例如 `class SubBox[T](Box[T]):`。

### `type` 语句与递归类型别名

PEP 695 引入软关键字 `type` 声明类型别名（运行期创建 `typing.TypeAliasType`）。它原生支持泛型参数，且对右侧表达式惰性求值，可以直接编写递归类型（如 JSON）而无需字符串引号：

```python
from typing import Literal, TypeAliasType

type Point[T] = tuple[T, T]
type Result[T, E] = tuple[Literal[True], T] | tuple[Literal[False], E]
type JSON = None | bool | int | float | str | list[JSON] | dict[str, JSON]


def distance(coord: Point[float]) -> float:
    x, y = coord
    return (x**2 + y**2) ** 0.5


sample: JSON = {"users": [{"id": 1, "active": True}], "meta": None}
print(isinstance(Point, TypeAliasType), distance((3.0, 4.0)), type(sample).__name__)
```

输出：

```text
True 5.0 dict
```

| 声明方式 | 示例 | 原生惰性递归 | 运行时类型 | 适用建议 |
| :--- | :--- | :--- | :--- | :--- |
| 普通赋值 | `IntList = list[int]` | 否 | `types.GenericAlias` | 不推荐（易与普通变量混淆） |
| `TypeAlias`（PEP 613） | `IntList: TypeAlias = list[int]` | 否 | `types.GenericAlias` | 仅用于兼容 Python `< 3.12` |
| `type` 语句（PEP 695） | `type IntList = list[int]` | 是 | `typing.TypeAliasType` | Python 3.12+ 首选 |

### 类型参数的上界、受限元组与默认值（PEP 696）

PEP 695 与 Python 3.13（PEP 696）支持三种类型参数约束：

1. **上界绑定 `[T: Bound]`**：要求 `T` 是 `Bound` 的子类型或满足该协议。函数内可安全访问 `Bound` 的成员，返回值仍保留调用方传入的具体子类。
2. **受限类型元组 `[S: (TypeA, TypeB)]`**：要求 `S` 只能是元组中列出的某一个具体类型且前后一致。注意区分 `[S: (int, str)]` 与 `[T: int | str]`：前者禁止混传 `f(1, "x")`，后者则允许把 `T` 推断为联合类型 `int | str`（在内部执行 `a + b` 会出错）。
3. **默认类型参数 `[T = Default]`（Python 3.13+，PEP 696）**：调用方未显式下标化泛型类或别名时自动采用默认类型。

```python
from typing import Protocol


class SupportsPrice(Protocol):
    @property
    def price(self) -> float: ...


class Product:
    def __init__(self, name: str, price: float) -> None:
        self.name = name
        self.price = price


def cheapest[T: SupportsPrice](items: list[T]) -> T:
    return min(items, key=lambda x: x.price)


def concat_same[S: (str, bytes)](a: S, b: S) -> S:
    return a + b


class Cache[K = str, V = bytes]:
    def __init__(self) -> None:
        self.store: dict[K, V] = {}


p1, p2 = Product("Book", 29.9), Product("Pen", 5.5)
print(cheapest([p1, p2]).name)
print(concat_same("py", "thon"), concat_same(b"raw_", b"bytes"))
print("Cache 默认参数:", [p.__default__ for p in Cache.__type_params__])
```

输出：

```text
Pen
python b'raw_bytes'
Cache 默认参数: [<class 'str'>, <class 'bytes'>]
```

### `ParamSpec`（`[**P]`）与 `TypeVarTuple`（`[*Ts]`）

除单个类型参数 `[T]` 外，PEP 695 还统一了两种高阶类型参数：

- **`ParamSpec`（`[**P]`，PEP 612）**：捕获可调用对象的完整参数列表（位置参数与关键字参数），与 `Callable[P, R]`、`*args: P.args`、`**kwargs: P.kwargs` 配合，常用于装饰器和高阶转发函数。
- **`TypeVarTuple`（`[*Ts]`，PEP 646）**：代表任意数量的类型序列，相当于类型层面的 `*args`，适用于异构元组拼接或多维张量形状标注。

```python
from collections.abc import Callable


def call_with_args[**P, R](fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    return fn(*args, **kwargs)


def prepend[T, *Ts](head: T, tail: tuple[*Ts]) -> tuple[T, *Ts]:
    return (head, *tail)


print(call_with_args(pow, 2, 10))
print(prepend(1, ("age", 18.5)))
```

输出：

```text
1024
(1, 'age', 18.5)
```

### 型变基础与自动推断

设 `Dog` 是 `Animal` 的子类。容器 `Container[Dog]` 与 `Container[Animal]` 之间的子类型关系由型变（Variance）决定：

| 型变类别 | 子类型关系（当 `Dog` 继承 `Animal`） | 原因（读写约束） | 典型标准库类型 |
| :--- | :--- | :--- | :--- |
| 不变（Invariant） | `C[Dog]` 与 `C[Animal]` 互不为子类型 | 可读可写：若把 `list[Dog]` 当作 `list[Animal]` 传入，函数执行 `.append(Cat())` 会破坏原列表 | `list[T]`、`dict[K, V]`、`set[T]` |
| 协变（Covariant） | `C[Dog]` 是 `C[Animal]` 的子类型 | 只读/产出：只读取不写入，取出的 `Dog` 天然是 `Animal` | `Sequence[T]`、`tuple[T, ...]`、`Mapping` 的值 `V`、`Callable` 返回值 |
| 逆变（Contravariant） | `C[Animal]` 是 `C[Dog]` 的子类型 | 只写/消费：能处理任意 `Animal` 的回调，必然能安全处理 `Dog` | `Callable[[T], None]` 的参数类型 `T` |

使用 PEP 695 语法定义泛型类时，静态检查器会根据类型参数在方法中的出现位置自动推断型变：

```python
from collections.abc import Sequence


class Animal:
    def speak(self) -> str:
        return "..."


class Dog(Animal):
    def speak(self) -> str:
        return "Woof!"


def make_all_speak(animals: Sequence[Animal]) -> list[str]:
    return [a.speak() for a in animals]


class ReadOnlyBox[T]:  # T 仅出现在返回值位置，自动推断为协变
    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


dogs: list[Dog] = [Dog(), Dog()]
print(make_all_speak(dogs))

dog_box: ReadOnlyBox[Dog] = ReadOnlyBox(Dog())
animal_box: ReadOnlyBox[Animal] = dog_box
print(animal_box.get().speak())
```

输出：

```text
['Woof!', 'Woof!']
Woof!
```

### `typing.Self`（PEP 673）

在链式调用方法或 `@classmethod` 工厂方法中，如果把返回类型硬编码为基类名，子类调用继承来的方法时静态类型会退化成基类。使用 `typing.Self` 可以指代“当前调用该方法的具体类（含任意子类）”：

```python
from typing import Self


class RequestBuilder:
    def __init__(self) -> None:
        self.headers: dict[str, str] = {}

    def with_header(self, key: str, value: str) -> Self:
        self.headers[key] = value
        return self

    @classmethod
    def with_json_accept(cls) -> Self:
        return cls().with_header("Accept", "application/json")


class AuthRequestBuilder(RequestBuilder):
    def with_bearer_token(self, token: str) -> Self:
        return self.with_header("Authorization", f"Bearer {token}")


req = (
    AuthRequestBuilder.with_json_accept()
    .with_header("X-Trace-Id", "abc-123")
    .with_bearer_token("secret_jwt")
)
print(type(req).__name__, req.headers)
```

输出：

```text
AuthRequestBuilder {'Accept': 'application/json', 'X-Trace-Id': 'abc-123', 'Authorization': 'Bearer secret_jwt'}
```

## 联合类型、字面量、可调用对象与类型缩窄 { #unionliteralcallable }

### 联合类型 `A | B` 与可空参数

Python 3.10（PEP 604）允许用 `|` 构造联合类型（运行期是 `types.UnionType`），可直接替代 `Union[X, Y]` 与 `Optional[X]`，并且能直接传给运行期的 `isinstance()` 与 `issubclass()`。

容易混淆的一点是：**`timeout: float | None` 只表示该参数接受 `float` 或 `None`，并不意味着调用时可以省略该参数**；若要允许省略，仍必须写出默认值 `timeout: float | None = None`。

```python
from types import UnionType


def parse_identifier(raw: int | str | None = None) -> str:
    if raw is None:
        return "anonymous"
    if isinstance(raw, int | str):
        return f"id:{raw}"
    raise TypeError("unexpected type")


print(isinstance(int | str, UnionType))
print(parse_identifier(), parse_identifier(404))
```

输出：

```text
True
anonymous id:404
```

### `Literal`、`Final` 与 `@final`

当约束需要精确到具体值或继承边界时，可使用以下工具：

- **`Literal[v1, v2, ...]`（PEP 586）**：将允许的值限定在指定的字面量集合内（支持 `int`、`str`、`bytes`、`bool`、`Enum` 成员和 `None`）。
- **`Final` / `Final[T]`（PEP 591）**：声明变量或类属性不可重新赋值，也不允许子类覆盖。
- **`@final`（PEP 591）**：装饰方法时禁止子类重写，装饰类时禁止被继承。

```python
from typing import Final, Literal, final

type OpenMode = Literal["r", "w", "a", "rb", "wb"]
DEFAULT_TIMEOUT: Final = 30  # 静态推断为 Literal[30]


class BaseService:
    API_VERSION: Final[str] = "v2"

    @final
    def execute_pipeline(self) -> str:
        return f"{self.API_VERSION}:{self.hook()}"

    def hook(self) -> str:
        return "base"


@final
class PaymentService(BaseService):
    def hook(self) -> str:
        return "payment"


def open_resource(path: str, mode: OpenMode = "r") -> str:
    return f"{path}:{mode}"


print(open_resource("data.bin", "rb"), PaymentService().execute_pipeline())
```

输出：

```text
data.bin:rb v2:payment
```

### `Callable`、`ParamSpec` 与 `Concatenate`

`collections.abc.Callable` 用于标注函数或可调用对象：`Callable[[int, str], bool]` 指定固定参数，`Callable[[], R]` 表示无参，`Callable[..., R]` 不约束参数。

编写装饰器时，用 `[**P, R]` 可以无损保留原函数签名；若装饰器会向原函数注入或剥离首位置参数（如自动注入上下文对象），则配合 `typing.Concatenate[InjectedType, P]`：

```python
from collections.abc import Callable
from functools import wraps
from typing import Concatenate


class RequestContext:
    def __init__(self, user: str) -> None:
        self.user = user


def with_default_context[**P, R](
    fn: Callable[Concatenate[RequestContext, P], R],
) -> Callable[P, R]:
    @wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        ctx = RequestContext(user="admin")
        return fn(ctx, *args, **kwargs)

    return wrapper


@with_default_context
def delete_item(ctx: RequestContext, item_id: int, *, force: bool = False) -> str:
    return f"{ctx.user} deleted {item_id} (force={force})"


print(delete_item(42, force=True))
```

输出：

```text
admin deleted 42 (force=True)
```

### 函数重载 `@overload`

当返回类型取决于输入参数的值或类型时，用 `@typing.overload` 写多个仅含 `...` 的静态签名分支，最后写唯一一个不带 `@overload` 的运行期实现。这样调用方就不必每次拿到联合返回值再手动做 `isinstance` 检查：

```python
from typing import Literal, overload


@overload
def decode_payload(data: bytes, *, as_bytes: Literal[True]) -> bytes: ...


@overload
def decode_payload(data: bytes, *, as_bytes: Literal[False] = False) -> str: ...


@overload
def decode_payload(data: bytes, *, as_bytes: bool) -> str | bytes: ...


def decode_payload(data: bytes, *, as_bytes: bool = False) -> str | bytes:
    if as_bytes:
        return data
    return data.decode("utf-8")


text = decode_payload(b"hello")
raw_buf = decode_payload(b"hello", as_bytes=True)
print(text.upper(), raw_buf)
```

输出：

```text
HELLO b'hello'
```

### `NewType` 与 `Annotated`

当多个业务概念共享相同底层类型（例如用户 ID 和订单 ID 都是 `int`），或者需要把校验元数据附着在类型上时，可使用两个轻量工具：

- **`typing.NewType("Name", BaseType)`**：在静态检查期创建独立的派生子类型，防止把 `OrderId` 错传给需要 `UserId` 的参数；运行期它只是一个原样返回实参的可调用对象，不产生任何包装实例开销。注意两个 `UserId` 做算术运算后静态类型会退回 `int`。
- **`typing.Annotated[T, meta1, ...]`（PEP 593）**：静态检查器忽略后续元数据，将其视同 `T`；运行期框架可通过 `get_type_hints(..., include_extras=True)` 或 `__metadata__` 提取元数据执行校验或依赖注入。

```python
from dataclasses import dataclass
from typing import Annotated, NewType

UserId = NewType("UserId", int)
OrderId = NewType("OrderId", int)


def get_user_label(uid: UserId) -> str:
    return f"User#{uid}"


uid = UserId(1001)
print(get_user_label(uid), type(uid))


@dataclass(frozen=True)
class ValueRange:
    min_val: int
    max_val: int


type Port = Annotated[int, ValueRange(1, 65535), "TCP/UDP port"]


def validate_port(port: Port) -> int:
    for meta in Port.__value__.__metadata__:
        if isinstance(meta, ValueRange) and not (meta.min_val <= port <= meta.max_val):
            raise ValueError(f"Port {port} out of range")
    return port


print(validate_port(8080))
```

输出：

```text
User#1001 <class 'int'>
8080
```

### 类型缩窄：`TypeGuard` 与 `TypeIs`（Python 3.13+）

静态检查器会沿着 `isinstance`、`issubclass`、`is not None`、`callable` 和 `match/case` 自动收窄变量类型。如果把复杂判断抽成返回 `bool` 的辅助函数，调用方会丢失缩窄效果；此时需要自定义类型守卫：

| 对比维度 | `TypeGuard[T]`（PEP 647，3.10+） | `TypeIs[T]`（PEP 742，3.13+ 推荐） |
| :--- | :--- | :--- |
| `if` 为真分支 | 强制将参数类型设为 `T` | 缩窄为原类型与 `T` 的交集 |
| `else` 为假分支 | 不做缩窄（保持原宽泛类型） | 双向缩窄：从原联合类型中剔除 `T`（与 `isinstance` 一致） |
| 子类型约束 | 不要求 `T` 是入参的子类型（适合不变容器如 `list[object]` -> `list[str]`） | 要求 `T` 必须是入参的子类型，防止守卫逻辑自相矛盾 |

```python
from typing import TypeGuard, TypeIs


def is_str_list(items: list[object]) -> TypeGuard[list[str]]:
    return all(isinstance(x, str) for x in items)


def is_str_value(val: int | str) -> TypeIs[str]:
    return isinstance(val, str)


def format_value(val: int | str) -> str:
    if is_str_value(val):
        return val.upper()      # 缩窄为 str
    return f"int:{val + 1}"     # TypeIs 双向缩窄为 int


raw_items: list[object] = ["a", "b"]
if is_str_list(raw_items):
    print("".join(raw_items))
print(format_value("abc"), format_value(99))
```

输出：

```text
ab
ABC int:100
```

## 用 `TypedDict` 标注结构化字典 { #typeddict }

处理 JSON 响应、Webhook 载荷或配置字典时，键名固定且各键对应不同值类型。普通 `dict[str, Any]` 既查不出键名拼写错误，也区分不了各键的具体类型和必填性。`typing.TypedDict`（PEP 589）为这类字典提供字段级静态检查，而运行期对象仍是普通 `dict`（无额外转换开销，也不能用于 `isinstance(d, MyTypedDict)`）。

### 必选键、可选键与 `None` 的区别

键“可以不存在”与键“存在但值可以是 `None`”是两回事：前者通过 `NotRequired[T]` / `Required[T]`（PEP 655，Python 3.11+）和 `total` 参数表达，后者通过 `T | None` 表达。

| 声明模式 | 适用场景 | 写法 |
| :--- | :--- | :--- |
| 默认 `total=True` + `NotRequired[T]` | 大多数键必填，少数键可省略 | 可省略字段写 `NotRequired[T]` |
| `total=False` + `Required[T]` | 大多数键可省略（如 `PATCH` 局部更新），少数主键必填 | 必填字段写 `Required[T]` |

```python
from typing import NotRequired, Required, TypedDict


class CreateUserPayload(TypedDict):
    username: str
    email: str
    bio: NotRequired[str]
    avatar_url: NotRequired[str | None]


class PatchUserPayload(TypedDict, total=False):
    id: Required[int]
    username: str
    bio: str


create_req: CreateUserPayload = {"username": "alice", "email": "alice@example.com"}
patch_req: PatchUserPayload = {"id": 42, "bio": "Python Engineer"}
print(type(create_req) is dict, create_req["username"], patch_req["id"])
```

输出：

```text
True alice 42
```

### `ReadOnly[T]`（PEP 705）与 `Unpack`（PEP 692）

现代 Python 为 `TypedDict` 增加了两项关键能力：

- **`ReadOnly[T]`（Python 3.13+，PEP 705）**：把指定字段标为静态只读，阻止对其进行赋值、删除或 `clear()`；由于只读不再引发写入污染，该字段也支持协变（例如含 `event_id: int` 的字典可安全传给期待 `event_id: ReadOnly[int | str]` 的函数）。
- **`**kwargs: Unpack[TD]`（Python 3.12+，PEP 692）**：把 `TypedDict` 解包到 `**kwargs` 上，让关键字可变参数拥有逐键名、逐类型的精确检查，而不再局限于单一值类型。

```python
from typing import NotRequired, ReadOnly, TypedDict, Unpack


class QueryOptions(TypedDict):
    limit: NotRequired[int]
    offset: NotRequired[int]
    include_deleted: NotRequired[bool]


def query_records(table: str, **kwargs: Unpack[QueryOptions]) -> str:
    limit = kwargs.get("limit", 20)
    deleted = kwargs.get("include_deleted", False)
    return f"SELECT * FROM {table} (limit={limit}, deleted={deleted})"


class AuditEvent(TypedDict):
    event_id: ReadOnly[int | str]
    action: str


def describe_event(ev: AuditEvent) -> str:
    return f"{ev['event_id']}:{ev['action']}"


print(query_records("users", limit=50, include_deleted=True))
print(describe_event({"event_id": 1001, "action": "LOGIN"}))
```

输出：

```text
SELECT * FROM users (limit=50, deleted=True)
1001:LOGIN
```

## 用 `Protocol` 表达结构化行为 { #protocol }

### 名义子类型与结构化子类型

| 对比维度 | 名义子类型（`abc.ABC`） | 结构化子类型（`typing.Protocol`，PEP 544） |
| :--- | :--- | :--- |
| 判定依据 | 显式继承 `class A(B):`（或 `B.register(A)`） | 只要具备约定属性与兼容的方法签名，无需继承关系 |
| 适配第三方类 | 常需写包装适配器类 | 直接按第三方类已有签名定义 `Protocol` 即可 |
| 代码复用与耦合 | 基类可提供默认实现与共享状态 | 纯行为契约，避免模块间因继承产生耦合或循环导入 |

```python
from typing import Protocol


class SupportsClose(Protocol):
    def close(self) -> None: ...


class DatabaseConnection:
    """未继承 SupportsClose，仅凭借方法签名满足协议。"""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.closed = False

    def close(self) -> None:
        self.closed = True


def safe_shutdown(resource: SupportsClose) -> None:
    resource.close()


conn = DatabaseConnection("sqlite:///:memory:")
safe_shutdown(conn)
print("已关闭:", conn.closed)
```

输出：

```text
已关闭: True
```

### `@runtime_checkable` 的边界

默认情况下对 `Protocol` 调用 `isinstance()` 会抛出 `TypeError`。加上 `@typing.runtime_checkable` 后可以在运行时执行 `isinstance()` / `issubclass()`，但有两条明确局限：

1. **只检查属性名是否存在，不检查签名**：底层仅探测目标对象上有没有同名属性或方法，不会校验参数个数、参数类型或返回类型。签名兼容性仍需靠静态检查器把关。
2. **存在属性探测开销**：与普通类的 MRO 指针查表相比，协议运行时检查需要逐一验证成员名是否存在，不适合放在高频热循环里。

```python
from typing import Protocol, runtime_checkable


@runtime_checkable
class Renderable(Protocol):
    def render(self, width: int) -> str: ...


class BrokenWidget:
    def render(self) -> int:  # 签名与协议不兼容
        return 404


# 运行期只检查存在 render 属性，因此仍返回 True
print(isinstance(BrokenWidget(), Renderable))
```

输出：

```text
True
```

### 泛型 `Protocol`、属性协议与回调协议

`Protocol` 还支持三类常见工程写法：

1. **泛型协议**：在 PEP 695 语法下直接写作 `class Identifiable[ID](Protocol):`（不要再写 `Protocol[ID]`）。
2. **只读属性 vs 可写属性**：在协议中写 `@property def id(self) -> ID: ...` 表示只读要求（实现方既可以用普通实例属性也可以用只读 `@property`）；直接写 `name: str` 则要求属性既可读又可写（无 setter 的 `@property` 无法满足）。
3. **回调协议（Callback Protocol）**：当回调函数带有默认值、仅限关键字参数或重载签名时，标准 `Callable[...]` 无法表达；定义一个仅含 `__call__` 方法的 `Protocol` 即可完整描述。

```python
from typing import Protocol


class Identifiable[ID](Protocol):
    @property
    def id(self) -> ID: ...


class RetryHandler(Protocol):
    def __call__(self, url: str, *, max_retries: int = 3, timeout: float = 1.0) -> bool: ...


def fetch_endpoint(url: str, *, max_retries: int = 3, timeout: float = 1.0) -> bool:
    return url.startswith("https://") and max_retries >= 0 and timeout > 0


def run_with_handler(handler: RetryHandler, target_url: str) -> bool:
    return handler(target_url, timeout=2.5)


print(run_with_handler(fetch_endpoint, "https://kosmigen.com"))
```

输出：

```text
True
```

## 习题

??? question "习题 1：使用 PEP 695 与 `ParamSpec` 编写保留签名的重试装饰器"

    编写带参数的装饰器工厂 `retry(attempts: int = 3)`：

    1. 使用 PEP 695 语法 `[**P, R]` 与 `Callable[P, R]` 完整保留被装饰函数的位置参数、关键字参数与返回值类型。
    2. 被装饰函数抛出 `ValueError` 时最多尝试 `attempts` 次；成功则立即返回，耗尽次数后重新抛出最后一次异常。

    ??? note "参考解答"

        通过 `for attempt in range(attempts):` 在最后一次失败时直接用裸 `raise` 重抛，既避免引入多余的 `Optional` 异常变量，又保留原始调用栈。

        ```python
        from collections.abc import Callable
        from functools import wraps


        def retry(attempts: int = 3):
            if attempts < 1:
                raise ValueError("attempts must be >= 1")

            def decorator[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
                @wraps(fn)
                def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
                    for attempt in range(attempts):
                        try:
                            return fn(*args, **kwargs)
                        except ValueError:
                            if attempt == attempts - 1:
                                raise
                    raise RuntimeError("unreachable")

                return wrapper

            return decorator


        calls = 0


        @retry(attempts=3)
        def flaky_parse(raw: str, *, base: int = 10) -> int:
            global calls
            calls += 1
            if calls < 3:
                raise ValueError("temporary failure")
            return int(raw, base=base)


        print("结果:", flaky_parse("ff", base=16), "尝试次数:", calls)
        ```

        输出：

        ```text
        结果: 255 尝试次数: 3
        ```

??? question "习题 2：用 `@overload` 与 `Literal` 让返回值类型跟随布尔开关变化"

    编写函数 `extract_field(record: dict[str, str], key: str, *, required: bool = True)`，并通过 `@overload` 满足：

    1. 调用方不传 `required` 或传入 `required=True` 时，静态返回类型为 `str`（缺键时运行期抛 `KeyError`）。
    2. 调用方传入 `required=False` 时，静态返回类型为 `str | None`（缺键时返回 `None`）。
    3. 传入动态 `bool` 变量时，静态返回类型为 `str | None`。

    ??? note "参考解答"

        将 `required: Literal[True] = True`、`required: Literal[False]` 和兜底的 `required: bool` 拆成三个 `@overload` 签名，后面紧跟唯一的真实实现函数。

        ```python
        from typing import Literal, overload


        @overload
        def extract_field(
            record: dict[str, str], key: str, *, required: Literal[True] = True
        ) -> str: ...


        @overload
        def extract_field(
            record: dict[str, str], key: str, *, required: Literal[False]
        ) -> str | None: ...


        @overload
        def extract_field(
            record: dict[str, str], key: str, *, required: bool
        ) -> str | None: ...


        def extract_field(
            record: dict[str, str], key: str, *, required: bool = True
        ) -> str | None:
            if required:
                return record[key]
            return record.get(key)


        sample = {"host": "127.0.0.1"}
        host = extract_field(sample, "host")
        port = extract_field(sample, "port", required=False)
        print(host.split(".")[0], port)
        ```

        输出：

        ```text
        127 None
        ```

??? question "习题 3：组合 `TypedDict`、`Unpack` 与泛型 `Protocol` 建模序列化接口"

    完成以下类型建模：

    1. 定义 `SerializeOptions(TypedDict)`：必选只读字段 `encoding: ReadOnly[str]`，可省略字段 `indent: NotRequired[int]` 与 `sort_keys: NotRequired[bool]`。
    2. 定义 PEP 695 泛型协议 `Serializer[T](Protocol)`，要求具备 `dumps(self, obj: T, **options: Unpack[SerializeOptions]) -> str`。
    3. 编写一个不继承 `Serializer` 的 `JsonDictSerializer`，并配合泛型函数 `export_payload[T]` 运行验证。

    ??? note "参考解答"

        `Unpack[SerializeOptions]` 把字典定义映射为 `**options` 的精确关键字参数类型，`Protocol` 让实现类无需依赖接口基类即可通过静态校验。

        ```python
        import json
        from typing import NotRequired, Protocol, ReadOnly, TypedDict, Unpack


        class SerializeOptions(TypedDict):
            encoding: ReadOnly[str]
            indent: NotRequired[int]
            sort_keys: NotRequired[bool]


        class Serializer[T](Protocol):
            def dumps(self, obj: T, **options: Unpack[SerializeOptions]) -> str: ...


        class JsonDictSerializer:
            def dumps(
                self, obj: dict[str, object], **options: Unpack[SerializeOptions]
            ) -> str:
                return json.dumps(
                    obj,
                    indent=options.get("indent"),
                    sort_keys=options.get("sort_keys", False),
                )


        def export_payload[T](serializer: Serializer[T], payload: T) -> str:
            return serializer.dumps(payload, encoding="utf-8", sort_keys=True)


        print(export_payload(JsonDictSerializer(), {"b": 1, "a": 2}))
        ```

        输出：

        ```text
        {"a": 2, "b": 1}
        ```

## 参考资料

- [Python 官方文档 — `typing` 类型标注支持](https://docs.python.org/3/library/typing.html)
- [Python 官方文档 — `annotationlib` 注解检视功能（Python 3.14+）](https://docs.python.org/3/library/annotationlib.html)
- [PEP 544 — Protocols: Structural subtyping (static duck typing)](https://peps.python.org/pep-0544/)
- [PEP 695 — Type Parameter Syntax](https://peps.python.org/pep-0695/)
- [PEP 649 — Deferred Evaluation of Annotations Using Descriptors](https://peps.python.org/pep-0649/)
- [PEP 742 — Narrowing types with `TypeIs`](https://peps.python.org/pep-0742/)
