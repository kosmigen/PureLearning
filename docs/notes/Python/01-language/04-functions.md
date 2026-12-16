# 函数、闭包与装饰器

本文记录 Python 函数对象的运行期行为、五类参数与绑定规则、默认参数求值时机、LEGB 作用域、闭包与 `cell` 机制、装饰器编写规范，以及 `lambda`、`functools`、`operator` 等高阶函数工具。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 函数对象与一等公民特性 { #first-class-functions }

### `def` 的运行期行为与核心属性

Python 的 `def` 是运行期可执行语句，而非编译期静态声明。解释器执行到 `def` 时会完成四件事：

1. 关联编译期生成的字节码对象（存入 `__code__`）；
2. 求值默认参数表达式（存入 `__defaults__` 与 `__kwdefaults__`）；
3. 捕获外层自由变量引用（存入 `__closure__`）与定义所在模块的全局命名空间引用（`__globals__`）；
4. 在堆上实例化一个 `function` 对象，并绑定到当前作用域的对应名字上。

因此函数可以按条件动态定义，也可以在另一个函数内部每次调用时重新生成。

| 核心属性 | 类型 | 说明 |
| :--- | :--- | :--- |
| `__name__` | `str` | 函数定义时的名称 |
| `__qualname__` | `str` | 含外层类或外层函数嵌套路径的限定名（PEP 3155） |
| `__doc__` | `str \| None` | 文档字符串，未写时为 `None` |
| `__annotations__` | `dict[str, Any]` | 参数与返回值类型注解字典（Python 3.14 起默认按 PEP 649 惰性求值） |
| `__defaults__` | `tuple[Any, ...] \| None` | 位置或关键字参数的默认值元组 |
| `__kwdefaults__` | `dict[str, Any] \| None` | 仅关键字参数的默认值字典 |
| `__code__` | `types.CodeType` | 编译后的字节码对象（含指令、常量表、局部与自由变量名等） |
| `__globals__` | `dict[str, Any]` | 函数定义所在模块的全局命名空间引用 |
| `__closure__` | `tuple[CellType, ...] \| None` | 闭包捕获的自由变量 `cell` 元组 |
| `__dict__` | `dict[str, Any]` | 自定义属性字典，支持在函数对象上挂载元数据 |

```python
def calculate_tax(amount: float, rate: float = 0.13, *, round_digits: int = 2) -> float:
    """计算含税金额并按指定位数四舍五入。"""
    return round(amount * (1 + rate), round_digits)

calculate_tax.version = "1.2.0"

print(calculate_tax.__name__)             # calculate_tax
print(calculate_tax.__defaults__)         # (0.13,)
print(calculate_tax.__kwdefaults__)       # {'round_digits': 2}
print(calculate_tax.__code__.co_varnames) # ('amount', 'rate', 'round_digits')
print(calculate_tax.__dict__)             # {'version': '1.2.0'}
```

### 一等公民的四种用法

Python 中的函数都是 `types.FunctionType` 实例，与其他数据对象享有同等操作权限：赋值起别名、存入容器（常用于表驱动命令分派）、作为参数传给高阶函数、作为返回值构造工厂函数。引用 `add` 传递函数对象本身，写 `add(3, 4)` 才会触发调用并返回结果。

```python
from collections.abc import Callable

def add(a: int, b: int) -> int:
    return a + b

def multiply(a: int, b: int) -> int:
    return a * b

# 1. 赋值给变量；2. 存入字典构成分派表
op = add
operations: dict[str, Callable[[int, int], int]] = {"add": add, "mul": multiply}

# 3. 作为参数传入高阶函数；4. 返回新的函数对象
def apply_with_offset(
    func: Callable[[int, int], int],
    offset: int,
) -> Callable[[int, int], int]:
    def wrapped(x: int, y: int) -> int:
        return func(x, y) + offset
    return wrapped

boosted_add = apply_with_offset(add, 100)
print(op(3, 4), operations["mul"](3, 4), boosted_add(3, 4))  # 7 12 107
```

### `return`、隐式 `None` 与多返回值解包

`return` 立即结束当前函数栈帧并将结果返回调用方：

- 函数体执行到末尾未遇到 `return`，或执行裸 `return` 时，自动返回 `None`。
- Python 函数始终只返回一个对象。`return a, b, c` 是省略圆括号的元组构造（等价于 `return (a, b, c)`），调用侧通过序列解包拆分变量。

```python
def noop() -> None:
    pass

def min_max_avg(numbers: list[float]) -> tuple[float, float, float]:
    return min(numbers), max(numbers), sum(numbers) / len(numbers)

print(noop())  # None
low, high, avg = min_max_avg([10.0, 20.0, 30.0])
first, *rest = min_max_avg([10.0, 20.0, 30.0])
print(low, high, avg)  # 10.0 30.0 20.0
print(first, rest)     # 10.0 [30.0, 20.0]
```

### 文档字符串与签名自省

函数体第一条语句若为字符串字面量，会被绑定为 `__doc__`。按 PEP 257 约定，首行写单句摘要；多行时第二行留空，再补充参数、返回值与异常说明。运行期可通过 `inspect.getdoc()` 与 `inspect.signature()` 检查文档和参数签名：

```python
import inspect

def parse_port(raw: str, *, allow_privileged: bool = False) -> int:
    """将字符串解析为合法的 TCP/UDP 端口号。

    Args:
        raw: 待解析的端口字符串。
        allow_privileged: 是否允许 1~1023 范围内的特权端口。

    Raises:
        ValueError: 端口号超出合法范围或格式错误。
    """
    port = int(raw)
    min_port = 1 if allow_privileged else 1024
    if not (min_port <= port <= 65535):
        raise ValueError(f"Port {port} out of range [{min_port}, 65535]")
    return port

sig = inspect.signature(parse_port)
print(list(sig.parameters))                      # ['raw', 'allow_privileged']
print(sig.parameters["allow_privileged"].kind)   # KEYWORD_ONLY
print(sig.return_annotation)                     # <class 'int'>
```

## 参数类型与绑定规则

### 五类参数的声明顺序

当函数同时使用全部五类参数时，必须遵循如下顺序：

```text
def func(pos_only, /, pos_or_kw, *args, kw_only, **kwargs):
         ────────     ─────────  ─────  ───────  ────────
         1.仅位置     2.位置/关键字 3.可变位置 4.仅关键字 5.可变关键字
```

| 序号 | 参数种类 | 语法特征 | 传参约束 | 默认值规则 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | 仅位置参数（PEP 570） | `/` 左侧 | 只能按位置传参 | 支持；无默认值项在前 |
| 2 | 位置或关键字参数 | `/` 右侧、`*` 左侧 | 位置或关键字均可 | 支持；无默认值项在前 |
| 3 | 可变位置参数 | `*args` | 多余位置实参打包为 `tuple` | 不适用（默认 `()`） |
| 4 | 仅关键字参数（PEP 3102） | `*` 或 `*args` 右侧 | 只能按 `name=val` 传参 | 支持；无默认值项可位于有默认值项之后 |
| 5 | 可变关键字参数 | `**kwargs` | 多余关键字实参打包为 `dict` | 不适用（默认 `{}`） |

各分隔符的实际用途：

- **仅位置参数 `/`**：一是把形参命名从公开 API 中解耦，后续重命名不影响调用方；二是避免具名形参与 `**kwargs` 发生键冲突（例如 `def render_tag(tag_name, /, **attrs)` 允许调用 `render_tag("div", tag_name="custom")` 而不会报重复传参错误）。
- **仅关键字参数 `*`**：如果不需要接收任意多余位置参数，放一个裸 `*` 即可开启仅关键字区。布尔开关（如 `overwrite=False`、`strict=True`）及多项配置参数放在 `*` 右侧，可以避免调用端出现难以辨认的 `process("a.txt", True, False, True)`。
- **调用端解包**：`*iterable` 将可迭代对象展开为位置实参，`**mapping` 将字典展开为关键字实参。

```python
def render_tag(tag_name: str, /, **attrs: str) -> str:
    attr_str = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    return f"<{tag_name} {attr_str}>".strip()

def full_signature(
    a: int,
    b: int = 2,
    /,
    c: int = 3,
    *args: int,
    d: int,
    e: int = 5,
    **kwargs: int,
) -> tuple:
    return (a, b, c, args, d, e, kwargs)

print(render_tag("div", id="main", tag_name="custom"))
print(full_signature(10, 20, 30, 40, 50, d=60, x=99))
```

输出：

```text
<div id="main" tag_name="custom">
(10, 20, 30, (40, 50), 60, 5, {'x': 99})
```

### 实参绑定优先级

调用函数时，位置实参必须位于关键字实参之前（`f(a=1, 2)` 报 `SyntaxError`；`*iterable` 解包即便写在关键字实参之后也会先按位置绑定）。绑定步骤依次为：

1. 所有位置实参按顺序填入 `pos_only` 与 `pos_or_kw` 槽位，溢出部分打包为 `tuple` 绑定到 `*args`；
2. 关键字实参按名称填入 `pos_or_kw` 与 `kw_only` 槽位（若该槽位已被位置实参填充，抛出 `TypeError: got multiple values for argument`），未匹配的键打包为 `dict` 绑定到 `**kwargs`；
3. 尚未填充的槽位从 `__defaults__` 与 `__kwdefaults__` 取默认值；仍有必填槽位为空则抛出 `TypeError`。

## 默认参数的求值时机

### 定义期单次求值与可变默认值共享

默认参数表达式**只在 `def` 执行创建函数对象时求值一次**，求得的对象引用直接保存在 `__defaults__` 或 `__kwdefaults__` 中。后续调用未传该参数时，形参会直接绑定到同一个对象。

若默认参数是 `list`、`dict`、`set` 等可变容器，函数体内的原地修改会持续保留在 `__defaults__` 上，导致跨调用状态污染：

```python
def append_tag_buggy(tag: str, tags: list[str] = []) -> list[str]:
    tags.append(tag)
    return tags

first = append_tag_buggy("python")
second = append_tag_buggy("rust")
print(first, second, first is second)
print(append_tag_buggy.__defaults__)
```

输出：

```text
['python', 'rust'] ['python', 'rust'] True
(['python', 'rust'],)
```

### 使用 `None` 或唯一哨兵隔离状态

需要每次未传参时获得新容器时，采用两种标准写法：

1. **常规场景使用 `None` 哨兵**：默认值为 `None`，在函数体内 `if tags is None: tags = []`。
2. **`None` 本身是有效输入时使用唯一哨兵**：在模块顶层创建 `_MISSING = object()`，用 `is _MISSING` 区分“调用方未传参”与“调用方显式传入 `None`”。

```python
from typing import Any

def append_tag_safe(tag: str, tags: list[str] | None = None) -> list[str]:
    if tags is None:
        tags = []
    tags.append(tag)
    return tags

_MISSING = object()

def cache_set(key: str, value: Any = _MISSING) -> str:
    if value is _MISSING:
        return f"未提供值: {key}"
    if value is None:
        return f"显式缓存 None: {key}"
    return f"缓存 {value!r}: {key}"

print(append_tag_safe("python"), append_tag_safe("rust"))
print(cache_set("user:1"))
print(cache_set("user:1", None))
```

输出：

```text
['python'] ['rust']
未提供值: user:1
显式缓存 None: user:1
```

## 作用域与 LEGB 查找规则 { #legb }

### L -> E -> G -> B 词法作用域

Python 采用静态词法作用域：名字归属的作用域由源代码文本嵌套结构在编译期决定，与运行期调用栈无关。在函数内读取变量名时，解释器按 **LEGB** 顺序由内向外查找：

| 层级 | 名称 | 范围与生命周期 |
| :---: | :--- | :--- |
| 1 | **L（Local）** | 当前函数调用栈帧内的局部名字与形参；每次调用创建，返回时销毁 |
| 2 | **E（Enclosing）** | 由内向外的各层嵌套外层函数局部作用域；被内层引用时通过 `cell` 延寿 |
| 3 | **G（Global）** | 当前模块顶层命名空间（`module.__dict__`） |
| 4 | **B（Built-in）** | `builtins` 内置模块中的符号（如 `len`、`int`、`ValueError`） |

四层均未命中时抛出 `NameError`。

```python
level = "Global"

def outer() -> tuple[str, str, int]:
    level = "Enclosing"

    def inner() -> tuple[str, str, int]:
        local_var = "Local"
        return local_var, level, len(local_var)  # 依次命中 L、E、B

    return inner()

print(outer())  # ('Local', 'Enclosing', 5)
```

### 编译期局部变量判定与 `UnboundLocalError`

编译函数体时，只要函数体内任意位置出现对某个名字的绑定语句（`x = ...`、`x += ...`、`for x in ...`、`import x`、`except Exception as x`），且没有显式声明 `global x` 或 `nonlocal x`，编译器就会将该名字在整个函数体内静态判定为局部变量（生成 `LOAD_FAST` 指令），不再向外层 E/G/B 查找。

如果在赋值之前先读取该名字，局部槽位尚未初始化，运行期会抛出 `UnboundLocalError`：

```python
counter = 10

def broken_increment() -> None:
    # counter += 1 使编译器将整个函数中的 counter 标记为局部变量
    counter += 1

try:
    broken_increment()
except UnboundLocalError as exc:
    print(type(exc).__name__, exc)
```

输出：

```text
UnboundLocalError cannot access local variable 'counter' where it is not associated with a value
```

### `global` 与 `nonlocal` 的边界

需要在函数内部**重新绑定**外层名字指向的对象时，必须显式声明：

- **`global var`**：直接绑定当前模块全局命名空间；即使全局尚未定义该变量，函数内赋值后也会在全局创建。
- **`nonlocal var`**（PEP 3104）：向外层嵌套函数作用域逐层查找最近的同名局部变量并绑定。`nonlocal` 不能穿透到模块全局；若所有外层函数中都不存在该局部变量，编译期直接抛出 `SyntaxError`。

如果只是原地修改外层可变对象的内容（如 `outer_list.append(1)`），并未改变名字本身的引用绑定，不需要声明 `global` 或 `nonlocal`。

```python
app_state = "INIT"

def make_session() -> tuple[str, int, int]:
    seq = 0

    def step() -> int:
        global app_state
        nonlocal seq
        app_state = "RUNNING"
        seq += 1
        return seq

    first = step()
    second = step()
    return app_state, first, second

print(make_session(), app_state)  # ('RUNNING', 1, 2) RUNNING
```

## 闭包 { #closures }

### 形成条件与底层 `cell` 对象

闭包（Closure）是指延伸了词法作用域的嵌套函数：外层函数执行完毕、栈帧销毁后，内层函数仍能访问并修改其捕获的外层局部变量。形成闭包需要满足三个条件：

1. 存在嵌套函数定义；
2. 内层函数引用了外层函数的局部变量（称为自由变量，Free Variables）；
3. 外层函数将内层函数返回或传递到外部作用域。

普通局部变量保存在栈帧的快速数组中，随函数返回释放。当编译器检测到某个外层局部变量被内层函数捕获时，会在堆上为其创建一个间接容器——**`cell` 对象**。外层栈帧与内层函数的 `__closure__` 元组共享指向同一个 `cell` 的指针，真实值存放在 `cell.cell_contents` 中。

多次调用外层函数会创建不同的函数对象和彼此独立的 `cell`，但它们共享同一份编译后的 `__code__` 字节码；而在同一次外层调用中创建的多个内部函数会共享同一份 `cell`。

```python
def make_price(rate: float):
    def quote(amount: float, *, fee: float = 0) -> float:
        return amount * rate + fee
    return quote

regular = make_price(1)
double = make_price(2)

print(regular(12), double(12, fee=3))          # 12 27
print(regular.__code__ is double.__code__)     # True
print(regular is double)                       # False
print(double.__code__.co_freevars)             # ('rate',)
print(double.__closure__[0].cell_contents)     # 2
```

注意闭包变量与默认参数在求值时机上的差别：闭包里的自由变量在**调用时**才从 `cell` 读取，而默认参数在**创建内部函数时**就已经求值并存入 `__defaults__` / `__kwdefaults__`。两者都可能延长被引用对象的生命周期。

### 轻量级函数工厂

当某个组件只维护少量私有状态、且对外只需暴露单一调用入口时，用闭包构建函数工厂往往比编写一个仅含 `__init__` 和单一方法的类更直接：

```python
from collections.abc import Callable

def make_exponential_backoff(base_delay: float, factor: float = 2.0) -> Callable[[], float]:
    attempt = 0

    def next_delay() -> float:
        nonlocal attempt
        delay = base_delay * (factor ** attempt)
        attempt += 1
        return delay

    return next_delay

backoff = make_exponential_backoff(0.5, factor=2.0)
print([backoff(), backoff(), backoff()])  # [0.5, 1.0, 2.0]
```

### 循环闭包的延迟绑定与立即绑定解法

闭包保存的是自由变量对应的 `cell` 引用，而不是定义函数那一刻的值快照。在 `for` 循环中批量创建函数并引用循环变量时，所有函数共享同一个循环变量的 `cell`；循环结束后再调用它们，读到的全是最后一次迭代留下的值（延迟绑定，Late Binding）。

解决延迟绑定有两种常用做法：利用默认参数在定义期立即求值，或使用 `functools.partial` 在当次迭代直接冻结参数。

```python
from functools import partial

# 错误示范：所有 lambda 共享同一个 i 的 cell，循环结束后 i == 3
buggy = [lambda x: x * i for i in range(4)]
print([fn(10) for fn in buggy])  # [30, 30, 30, 30]

# 解法 1：利用默认参数在定义期立即求值
fixed_default = [lambda x, factor=i: x * factor for i in range(4)]
print([fn(10) for fn in fixed_default])  # [0, 10, 20, 30]

# 解法 2：用 functools.partial 显式冻结参数
def multiply_by(factor: int, x: int) -> int:
    return factor * x

fixed_partial = [partial(multiply_by, i) for i in range(4)]
print([fn(10) for fn in fixed_partial])  # [0, 10, 20, 30]
```

## 装饰器 { #decorators }

### `@decorator` 语法糖与执行时机

装饰器是接收可调用对象（或类）并返回新对象的高阶函数或类，常用于在不修改原函数主体的前提下添加日志、鉴权、缓存、计时或重试逻辑。`@decorator` 是重绑定赋值的语法糖：

```python
@decorator
def target():
    pass

# 等价于：
def target():
    pass
target = decorator(target)
```

需要明确区分两个时机：

- **定义期 / 模块导入期**：执行到 `@decorator` 修饰的 `def` 时，`decorator(target)` 会立即执行。
- **运行期 / 调用期**：业务代码实际调用 `target(...)` 时，才执行装饰器返回的 `wrapper(...)`。

### 使用 `@functools.wraps` 保留元信息与参数透传

直接返回内部 `wrapper` 会导致原函数的 `__name__`、`__doc__`、`__annotations__` 全部被覆盖为 `wrapper` 的信息，使日志、文档生成和签名自省（如 `inspect.signature`、FastAPI 依赖注入）失效。

编写函数装饰器应始终满足三点：

1. 用 `@functools.wraps(func)` 装饰 `wrapper`：复制 `__module__`、`__name__`、`__qualname__`、`__doc__`、`__annotations__`、`__type_params__`（Python 3.12+），合并 `__dict__`，并设置 `__wrapped__ = func`（`inspect.signature` 会自动穿透 `__wrapped__`，调用方也可通过 `__wrapped__` 绕过装饰器调用原函数）；
2. 用 `wrapper(*args, **kwargs)` 接收任意实参并透传给 `func(*args, **kwargs)`；
3. 显式 `return` 原函数的返回值，避免吞掉结果变成 `None`。

```python
import functools
from collections.abc import Callable

def audit_log[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """使用 Python 3.12+ PEP 695 ParamSpec 泛型语法保留完整调用签名。"""
    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        result = func(*args, **kwargs)
        wrapper.last_call = (args, kwargs, result)
        return result

    wrapper.last_call = None
    return wrapper

@audit_log
def power(base: int, exp: int = 2) -> int:
    """计算整数幂。"""
    return base ** exp

print(power(3, exp=3))          # 27
print(power.__name__)           # power
print(power.__doc__)            # 计算整数幂。
print(power.last_call)          # ((3,), {'exp': 3}, 27)
print(power.__wrapped__(2, 4))  # 16
```

### 带参数装饰器与双模装饰器

装饰器本身需要配置参数时（如 `@trace(prefix="AUDIT")`），`@` 后的表达式会先被调用并返回一个真正的装饰器函数，再由该装饰器接收目标函数，形成“配置工厂 -> 装饰器 -> 包装函数”的三层嵌套。

令第一个位置参数默认为 `func=None` 并将配置项放在 `*` 之后作为仅关键字参数，可以同时支持无括号 `@trace` 与带参数 `@trace(prefix=...)` 两种写法：

```python
import functools
from typing import Any
from collections.abc import Callable

def trace(
    func: Callable[..., Any] | None = None,
    *,
    prefix: str = "TRACE",
) -> Callable[..., Any]:
    def decorator(target: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(target)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            res = target(*args, **kwargs)
            return f"[{prefix}] {target.__name__} -> {res}"
        return wrapper

    if func is not None:
        return decorator(func)
    return decorator

@trace
def greet_default(name: str) -> str:
    return f"Hello, {name}"

@trace(prefix="AUDIT")
def greet_custom(name: str) -> str:
    return f"Hello, {name}"

print(greet_default("Alice"))  # [TRACE] greet_default -> Hello, Alice
print(greet_custom("Bob"))     # [AUDIT] greet_custom -> Hello, Bob
```

### 基于类的装饰器与装饰类的装饰器

这两个术语容易混淆，含义完全不同：

- **基于类的装饰器**：用实现 `__call__` 的类去装饰函数，通过 `__init__` 保存原函数和复杂状态，并用 `functools.update_wrapper(self, func)` 同步元信息。
- **装饰类的装饰器**：以 `class` 对象 `cls` 为参数（如 `@dataclass`、`@functools.total_ordering`），为其注入属性、包装方法或登记到注册表后返回 `cls`。

```python
import functools
from typing import Any
from collections.abc import Callable

# 1. 用类实现的有状态函数装饰器
class CountCalls:
    def __init__(self, func: Callable[..., Any]) -> None:
        functools.update_wrapper(self, func)
        self.func = func
        self.call_count = 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.call_count += 1
        return self.func(*args, **kwargs)

@CountCalls
def compute(x: int) -> int:
    return x * 2

print(compute(3), compute(5), compute.call_count)  # 6 10 2

# 2. 装饰类的装饰器：自动注册插件
PLUGIN_REGISTRY: dict[str, type] = {}

def register_plugin(name: str) -> Callable[[type], type]:
    def decorator(cls: type) -> type:
        PLUGIN_REGISTRY[name] = cls
        cls.plugin_name = name
        return cls
    return decorator

@register_plugin("json_exporter")
class JsonExporter:
    pass

print(PLUGIN_REGISTRY["json_exporter"] is JsonExporter, JsonExporter.plugin_name)
```

> 若用上面未实现 `__get__` 的 `CountCalls` 类去装饰另一个类里的实例方法（`def method(self)`），调用 `obj.method()` 会因为无法绑定 `self` 而抛出 `TypeError`。装饰类实例方法时，优先用闭包函数实现装饰器，或在装饰器类中补全描述符 `__get__(self, instance, owner)`（使用 `types.MethodType(self, instance)`）。

### 多层装饰器的组装与执行顺序

堆叠多个装饰器时：

```python
@outer
@inner
def func():
    pass
```

等价于 `func = outer(inner(func))`：

- **定义期组装顺序（自下而上）**：先应用紧贴函数的 `@inner`，再将结果交给上方的 `@outer`。
- **运行期执行顺序（自上而下，洋葱模型）**：先进入 `outer` 前置逻辑 -> `inner` 前置逻辑 -> 原函数 `func` -> `inner` 后置逻辑 -> `outer` 后置逻辑。

```python
import functools
from collections.abc import Callable

def wrap_tag(tag: str):
    def decorator(func: Callable[[], str]) -> Callable[[], str]:
        @functools.wraps(func)
        def wrapper() -> str:
            return f"<{tag}>{func()}</{tag}>"
        return wrapper
    return decorator

@wrap_tag("div")
@wrap_tag("p")
def render_text() -> str:
    return "Hello"

print(render_text())  # <div><p>Hello</p></div>
```

## 高阶函数与标准库工具

### 匿名函数 `lambda`

`lambda 参数列表: 表达式` 在表达式内部创建匿名函数对象，其底层结构与 `def` 一致，只是 `__name__` 固定为 `"<lambda>"`。

- **语法限制**：冒号右侧只能是单个表达式（可使用 `:=`），不能包含赋值语句 `=`、`return`、`try/except`、`while` 等语句。
- **使用边界**：适合充当 `sorted()`、`min()`、`max()` 的短小 `key` 回调。按 PEP 8 规范，不要把 `lambda` 赋值给具名变量（如 `f = lambda x: x + 1`）；需要命名时直接用 `def`，以保证异常回溯栈显示清晰的函数名。

### `map`、`filter` 与推导式的取舍

Python 3 的 `map(func, *iterables)` 与 `filter(pred, iterable)` 返回 `O(1)` 内存的惰性迭代器。与推导式/生成器表达式的取舍如下：

| 场景 | `map` / `filter` 写法 | 推导式 / 生成器写法 | 建议 |
| :--- | :--- | :--- | :--- |
| 已有现成具名函数 | `map(str.strip, lines)` | `(line.strip() for line in lines)` | `map` 更简洁，且省去 Python 层循环开销 |
| 需要算术或复杂表达式 | `map(lambda x: x ** 2, nums)` | `(x ** 2 for x in nums)` | 推导式或生成器更清晰，避免额外 `lambda` 调用 |
| 同时做过滤与映射 | `map(lambda x: x * 2, filter(lambda x: x > 0, nums))` | `[x * 2 for x in nums if x > 0]` | 推导式扁平直观 |
| 多序列并行映射 | `map(pow, [2, 3], [3, 2])` | `[pow(a, b) for a, b in zip([2, 3], [3, 2])]` | 均可；`map` 默认按最短序列截断 |

```python
raw_inputs = ["  42 ", " -7", " 100  "]
parsed = list(map(int, raw_inputs))
positive_squares = [x ** 2 for x in parsed if x > 0]

print(parsed)            # [42, -7, 100]
print(positive_squares)  # [1764, 10000]
```

### `functools` 常用工具

- **`functools.reduce(func, iterable[, initializer])`**：从左到右累积归约。建议始终传入 `initializer` 防止空序列报 `TypeError`。常规求和、求积、布尔判断应直接用 `sum()`、`math.prod()`、`any()`、`all()`。
- **`functools.partial(func, /, *args, **keywords)`**：固定函数的部分位置或关键字参数，返回新的可调用 `partial` 对象（带 `.func`、`.args`、`.keywords` 自省属性），适合将多参函数适配为回调。
- **`@functools.cache` 与 `@functools.lru_cache(maxsize=128, typed=False)`**：按入参缓存纯函数结果（记忆化），能把重叠子问题递归从 `O(2^n)` 降到 `O(n)`。`@cache`（Python 3.9+）等价于 `maxsize=None`，无淘汰上限；`@lru_cache` 按最近最少使用策略控制内存。两者都要求所有入参可哈希，且支持 `.cache_info()` 与 `.cache_clear()`。注意避免直接将 `@lru_cache` 套在普通实例方法上，因为缓存键会强引用 `self` 阻碍实例垃圾回收。

```python
from functools import lru_cache, partial, reduce

# 1. reduce 配合初始值安全读取嵌套字典
config = {"db": {"primary": {"host": "10.0.0.1"}}}
host = reduce(
    lambda d, key: d.get(key) if isinstance(d, dict) else None,
    ["db", "primary", "host"],
    config,
)

# 2. partial 固定关键字参数
int_base2 = partial(int, base=2)

# 3. lru_cache 记忆化递归
@lru_cache(maxsize=64)
def fib(n: int) -> int:
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)

print(host)                         # 10.0.0.1
print(int_base2("1010"), int_base2.keywords)  # 10 {'base': 2}
print(fib(30), fib.cache_info())
fib.cache_clear()
```

输出：

```text
10.0.0.1
10 {'base': 2}
832040 CacheInfo(hits=28, misses=31, maxsize=64, currsize=31)
```

### `operator` 模块

`operator` 将常见下标、属性访问和方法调用封装为 C 层实现的可调用对象，可用于替代高频排序和映射中的样板 `lambda`：

| 工具函数 | 等价语义 | 扩展能力 |
| :--- | :--- | :--- |
| `operator.itemgetter(k)` | `lambda obj: obj[k]` | 传入多个键 `itemgetter(k1, k2)` 直接返回元组 |
| `operator.attrgetter("a")` | `lambda obj: obj.a` | 支持点号级联路径（如 `"addr.city"`）及多属性元组 |
| `operator.methodcaller("m", *a)` | `lambda obj: obj.m(*a)` | 预先绑定调用方法时的位置与关键字实参 |

```python
from dataclasses import dataclass
from operator import attrgetter, itemgetter, methodcaller

employees = [
    {"dept": "AI", "level": 3, "name": "Bob"},
    {"dept": "AI", "level": 2, "name": "Alice"},
    {"dept": "Infra", "level": 1, "name": "Charlie"},
]
sorted_emp = sorted(employees, key=itemgetter("dept", "level"))
print([e["name"] for e in sorted_emp])  # ['Alice', 'Bob', 'Charlie']

@dataclass
class Address:
    city: str

@dataclass
class User:
    name: str
    addr: Address

users = [User("Bob", Address("Shanghai")), User("Alice", Address("Beijing"))]
users.sort(key=attrgetter("addr.city"))
print([u.name for u in users])  # ['Alice', 'Bob']

raw_tags = ["  python-3.14 ", "  rust-2024 "]
cleaned = list(map(methodcaller("replace", "-", "_"), map(methodcaller("strip"), raw_tags)))
print(cleaned)  # ['python_3.14', 'rust_2024']
```

## 习题

??? question "习题 1：实现支持无括号与带参数调用的 `@retry` 装饰器"

    编写一个双模装饰器 `retry`，满足以下要求：

    1. 同时支持 `@retry`（默认 `max_attempts=3`，捕获 `(Exception,)`）和 `@retry(max_attempts=2, exceptions=(ValueError, TimeoutError))`；
    2. 抛出匹配异常时自动重试，达到次数上限后将最后一次异常原样重新抛出，非匹配异常立即向外传播；
    3. 使用 `@functools.wraps` 保留原函数元信息，并在包装函数上记录最近一次调用实际尝试次数 `attempts_used`。

    ??? note "参考解答"

        通过 `func=None` 与 `*` 仅关键字配置参数区分无括号与带参数两种调用方式：

        ```python
        import functools
        from typing import Any
        from collections.abc import Callable

        def retry(
            func: Callable[..., Any] | None = None,
            *,
            max_attempts: int = 3,
            exceptions: tuple[type[BaseException], ...] = (Exception,),
        ) -> Callable[..., Any]:
            if max_attempts < 1:
                raise ValueError("max_attempts must be >= 1")

            def decorator(target: Callable[..., Any]) -> Callable[..., Any]:
                @functools.wraps(target)
                def wrapper(*args: Any, **kwargs: Any) -> Any:
                    wrapper.attempts_used = 0
                    last_exc: BaseException | None = None
                    for _ in range(max_attempts):
                        wrapper.attempts_used += 1
                        try:
                            return target(*args, **kwargs)
                        except exceptions as exc:
                            last_exc = exc
                    raise last_exc  # type: ignore[misc]

                wrapper.attempts_used = 0
                return wrapper

            if func is not None:
                return decorator(func)
            return decorator

        state = {"count": 0}

        @retry
        def flaky_fetch() -> str:
            state["count"] += 1
            if state["count"] < 3:
                raise ConnectionError("temporary error")
            return "200 OK"

        print(flaky_fetch(), flaky_fetch.attempts_used, flaky_fetch.__name__)
        # 200 OK 3 flaky_fetch
        ```

??? question "习题 2：修复“可变默认参数 + 循环闭包延迟绑定”双重缺陷"

    分析下面函数连续调用 `register_formatters(["info", "error"])` 与 `register_formatters(["debug"])` 会出现什么问题，并给出修复版本：

    ```python
    def register_formatters(levels: list[str], handlers: list = []) -> list:
        for level in levels:
            handlers.append(lambda msg: f"[{level.upper()}] {msg}")
        return handlers
    ```

    ??? note "参考解答"

        存在两个问题：

        1. **可变默认参数共享**：`handlers=[]` 在 `def` 定义期只创建一次，第二次调用未传 `handlers` 时会继续向同一个列表追加，返回 3 个函数而非 1 个。
        2. **循环闭包延迟绑定**：`lambda` 捕获的是循环变量 `level` 的 `cell`，循环结束后全部输出最后一个级别 `[ERROR]`（二次调用后甚至共享并受后续修改影响）。

        使用 `None` 哨兵初始化列表，并通过默认参数（或辅助工厂函数）立即绑定当次循环的 `level`：

        ```python
        from collections.abc import Callable

        def register_formatters(
            levels: list[str],
            handlers: list[Callable[[str], str]] | None = None,
        ) -> list[Callable[[str], str]]:
            if handlers is None:
                handlers = []
            for level in levels:
                handlers.append(lambda msg, lv=level: f"[{lv.upper()}] {msg}")
            return handlers

        batch1 = register_formatters(["info", "error"])
        batch2 = register_formatters(["debug"])
        print([fn("disk full") for fn in batch1])  # ['[INFO] disk full', '[ERROR] disk full']
        print([fn("connected") for fn in batch2])  # ['[DEBUG] connected']
        ```

??? question "习题 3：用闭包与唯一哨兵实现可重置配额限制器"

    编写工厂函数 `make_rate_limiter(limit: int)`，返回内层函数 `acquire(cost: int = 1, *, reset_to=...) -> tuple[bool, int]`：

    1. 闭包变量 `remaining` 初始等于 `limit`；
    2. 若调用时传入了 `reset_to`（包括 `reset_to=0`），先将 `remaining` 重置为 `reset_to`；
    3. 若 `remaining >= cost`，扣减 `cost` 并返回 `(True, remaining)`；否则不扣减，返回 `(False, remaining)`。

    ??? note "参考解答"

        使用模块级唯一哨兵 `_UNSET = object()` 区分未传参与显式传入整数（含 `0`），并用 `nonlocal remaining` 允许内层函数重绑定配额：

        ```python
        from typing import Any
        from collections.abc import Callable

        _UNSET: Any = object()

        def make_rate_limiter(limit: int) -> Callable[..., tuple[bool, int]]:
            remaining = limit

            def acquire(cost: int = 1, *, reset_to: int = _UNSET) -> tuple[bool, int]:
                nonlocal remaining
                if reset_to is not _UNSET:
                    remaining = reset_to
                if remaining >= cost:
                    remaining -= cost
                    return True, remaining
                return False, remaining

            return acquire

        limiter = make_rate_limiter(5)
        print(limiter(2))                 # (True, 3)
        print(limiter(3))                 # (True, 0)
        print(limiter(1))                 # (False, 0)
        print(limiter(4, reset_to=10))    # (True, 6)
        ```

## 参考资料

- [Python 官方文档：Defining Functions](https://docs.python.org/3/tutorial/controlflow.html#defining-functions)
- [Python 官方文档：`functools` 模块](https://docs.python.org/3/library/functools.html)
- [Python 官方文档：`operator` 模块](https://docs.python.org/3/library/operator.html)
- [PEP 570 – Python Positional-Only Parameters](https://peps.python.org/pep-0570/)
- [PEP 649 – Deferred Evaluation of Annotations](https://peps.python.org/pep-0649/)
