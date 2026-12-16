# 类型注解基础

本文介绍 Python 类型注解的基本语法、运行期与静态检查期的边界、内置容器与联合类型标注、类型收窄、抽象集合接口（`collections.abc`）以及常见进阶标注写法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

类型注解把函数和变量的接口约定直接写在代码旁边：参数需要支持哪些操作、返回值有没有可能缺失、变量里装的是什么元素，都能在阅读或调用前一目了然，也能让 IDE 自动补全和静态检查工具提前发现错误。

## 函数与变量的类型注解

在函数形参后加 `: 类型`、在参数列表后加 `-> 返回类型` 即可完成函数标注；带默认值的参数写成 `参数名: 类型 = 默认值`：

```python
def within_budget(cost: float, limit: float = 100.0) -> bool:
    return cost <= limit


print(within_budget(85.5))
print(within_budget(120.0, 150.0))
```

输出：

```text
True
True
```

如果函数只负责打印输出或原地修改对象、没有有意义的返回值，返回类型标注为 `-> None`。

变量同样可以加类型注解，常见于空容器初始化或类属性声明：

```python
ports: list[int] = []
ports.append(8080)
print(ports)
```

输出：

```text
[8080]
```

需要注意，`ports: list[int]`（不带 `= []`）只是登记了类型注解，**不会在运行期创建变量**。如果在未赋值前直接执行 `ports.append(8080)`，会触发 `NameError`。

## 注解不会在运行时自动校验或转换

Python 采用渐进式类型（Gradual Typing）：类型注解面向读者、编辑器和静态检查工具（如 `mypy`、`pyright`、`ty`），CPython 解释器在调用函数时**不会**强制检查实参类型，也**不会**自动把字符串转成整数。

```python
def show_port(port: int) -> None:
    print("收到参数：", repr(port))


show_port("8080")  # 静态检查器会报错，但 Python 运行时照常执行
```

输出：

```text
收到参数： '8080'
```

由此引出两条实践边界：

1. **外部输入仍需显式转换与校验**：从键盘、文件或网络收到的文本依然要用 `int()` / `float()` 转换，并配合[异常处理](13-exceptions.md)应对非法格式。
2. **类型正确不等于业务合法**：负数和正数同属 `int`，范围约束依然要靠运行期逻辑检查。另外，对于返回 `None` 的原地修改函数，调用方不要误写成 `items = add_port(items, 80)`：

```python
def add_port(ports: list[int], port: int) -> None:
    if not 1 <= port <= 65535:
        raise ValueError(f"端口超出有效范围：{port}")
    ports.append(port)


opened: list[int] = []
result = add_port(opened, 443)
print(result, opened)
```

输出：

```text
None [443]
```

> 从 Python 3.14 起，函数、类和模块的类型注解默认采用**延迟求值**（PEP 649）：注解在定义时不再立即求值，而是在真正访问 `__annotations__` 或调用 `annotationlib.get_annotations()` / `typing.get_type_hints()` 时按需解析，既降低了定义开销，也减少了对前向引用加引号的需要。

## 内置容器与联合类型

自 Python 3.9（PEP 585）和 Python 3.10（PEP 604）起，内置容器和联合类型可以直接用原生语法书写，不再需要从 `typing` 导入旧的大写别名 `List`、`Dict`、`Tuple`、`Union` 或 `Optional`：

| 注解写法 | 合法示例 | 表达的约定 |
| --- | --- | --- |
| `list[int]` | `[80, 443, 8080]` | 元素全为整数的列表 |
| `dict[str, float]` | `{"cpu": 0.42, "mem": 0.68}` | 键为字符串、值为浮点数的字典 |
| `set[str]` | `{"dev", "prod"}` | 元素为字符串的集合 |
| `tuple[str, int]` | `("localhost", 8080)` | 固定长度为 2，第 1 项是 `str`、第 2 项是 `int` |
| `tuple[int, ...]` | `(1, 2, 3)`、`()` | 任意长度的整数元组（`...` 表示变长同构） |
| `tuple[()]` | `()` | 空元组 |
| <code>int &#124; None</code> | `0` 或 `None` | 整数或缺失值 |
| <code>int &#124; float</code> | `3` 或 `3.5` | 整数或浮点数 |

留意 `tuple` 的两种截然不同的写法：`tuple[str, int]` 描述**定长异构记录**，每项位置与类型严格一一对应；`tuple[int, ...]` 描述**变长不可变序列**，允许任意数量的同类元素。

## 表达缺失值与类型收窄

字典查找、搜索或解析操作经常需要区分“查到了零”和“根本没查到”。用 `int | None` 可以清楚地把两种情况区分开：

```python
def find_quota(quotas: dict[str, int], user: str) -> int | None:
    return quotas.get(user)


def describe_quota(used: int | None, limit: int = 100) -> str:
    if used is None:
        return "暂无配额记录"
    return f"剩余 {max(limit - used, 0)} 次"


quotas = {"alice": 0, "bob": 120}
for name in ["alice", "bob", "charlie"]:
    print(name, "->", describe_quota(find_quota(quotas, name)))
```

输出：

```text
alice -> 剩余 100 次
bob -> 剩余 0 次
charlie -> 暂无配额记录
```

在 `describe_quota` 中，先通过 `if used is None:` 提前返回；能走到下一行 `limit - used` 时，`used` 的类型范围已被缩小为纯 `int`。静态类型检查器能够识别 `is None`、`is not None` 和 `isinstance(x, ...)` 等条件分支，这一分析过程称为**类型收窄（type narrowing）**。

还要区分“允许传 `None`”和“允许省略参数”：

- `def connect(timeout: int | None) -> None:` 允许调用 `connect(None)`，但调用 `connect()` 仍会因缺少必填参数而报错；
- `def connect(timeout: int | None = None) -> None:` 才表示调用方既可以传 `None`，也可以不传该参数。

## 参数用抽象接口，返回值用具体类型

标注函数参数时，不要动辄写死 `list[int]` 或 `dict[str, int]`。如果函数只需要遍历元素、不需要修改列表，使用标准库 `collections.abc` 中的抽象类型能同时兼容列表、元组、集合和生成器：

| 抽象类型（`collections.abc`） | 支持的能力 | 典型接收对象 |
| --- | --- | --- |
| `Iterable[T]` | 可用 `for` 逐项遍历（可能只能遍历一次） | `list`、`tuple`、`set`、生成器表达式 |
| `Sequence[T]` | 有长度 `len()` 且支持按索引/切片读取 | `list`、`tuple`、`range` |
| `Mapping[K, V]` | 只读按键查找、`in`、`keys()` / `items()` | `dict`、`MappingProxyType` |
| `Callable[[Arg1, Arg2], Ret]` | 可调用对象（函数、方法、lambda） | 函数对象、实现 `__call__` 的实例 |

```python
from collections.abc import Callable, Iterable, Sequence


def total(values: Iterable[int]) -> int:
    return sum(values)


def latest(values: Sequence[int]) -> int | None:
    return values[-1] if values else None


def apply_twice(fn: Callable[[int], int], value: int) -> int:
    return fn(fn(value))


print(total(n * 2 for n in [1, 2, 3]))
print(latest((5, 0)), latest([]))
print(apply_twice(lambda x: x + 3, 10))
```

输出：

```text
12
0 None
16
```

`total` 只需单次求和，因此标注为 `Iterable[int]`，生成器表达式可以直接传入；`latest` 需要用下标 `values[-1]` 取最后一项，生成器不支持索引，因此标注为 `Sequence[int]`。

返回值则通常使用**具体类型**（如 `-> list[int]`、`-> dict[str, int]`），让调用方明确知道拿到的对象支持哪些修改和查找操作。

## 常见进阶标注速览

日常写项目很快还会遇到以下几种实用标注：

### `Any` 与 `object`

- `Any`（来自 `typing`）表示关闭静态类型检查，可以赋值给任意类型、调用任意属性，只在对接动态数据或渐进迁移旧代码时少量使用。
- `object` 是所有类型的共同基类，任何值都能传入，但未经 `isinstance()` 收窄前只能调用 `object` 自身的方法（如 `str()`、`repr()`），比 `Any` 安全得多。

### `Literal` 与 `TypedDict`

当参数只接受有限几个固定字面量时用 `Literal`；当字典具有固定键名且不同键对应不同值类型时用 `TypedDict`：

```python
from typing import Literal, TypedDict


class ServerConfig(TypedDict):
    host: str
    port: int
    mode: Literal["dev", "prod"]


def format_banner(cfg: ServerConfig) -> str:
    return f"[{cfg['mode']}] http://{cfg['host']}:{cfg['port']}"


config: ServerConfig = {"host": "127.0.0.1", "port": 8080, "mode": "dev"}
print(format_banner(config))
```

输出：

```text
[dev] http://127.0.0.1:8080
```

### 类型别名与基础泛型（Python 3.12+）

Python 3.12（PEP 695）引入了简洁的 `type` 类型别名语句和直接写在函数名后的类型参数 `[T]`，可以表达“输入序列里装什么类型，返回值就是什么类型”：

```python
from collections.abc import Sequence

type Headers = dict[str, str]


def first[T](items: Sequence[T]) -> T:
    if not items:
        raise ValueError("序列不能为空")
    return items[0]


headers: Headers = {"Content-Type": "application/json"}
print(headers["Content-Type"])
print(first(["alpha", "beta"]).upper())
print(first([10, 20]) + 5)
```

输出：

```text
application/json
ALPHA
15
```

想了解 `Protocol`、协变逆变、`ParamSpec` 等深入类型系统设计，可阅读[类型注解与接口设计](../01-language/10-type-annotations.md)；想在项目和 CI 中配置 `mypy`、`pyright` 或 `ty` 自动执行检查，可继续阅读[静态类型检查](../03-engineering/06-static-type-checking.md)。

## 习题

??? question "习题 1：查找第一个非空整数并区分 `0` 与缺失"

    编写带完整类型注解的函数 `first_known(values)`，接收一个可能包含 `int` 或 `None` 的可迭代对象，返回其中第一个不为 `None` 的整数；如果全部都是 `None` 或输入为空，返回 `None`。要求结果能区分有效值 `0` 和未找到 `None`，分别用列表 `[None, 0, 8]` 和生成器 `(x for x in [None, None])` 验证输出。

    ??? note "参考解答"

        ```python
        from collections.abc import Iterable


        def first_known(values: Iterable[int | None]) -> int | None:
            for value in values:
                if value is not None:
                    return value
            return None


        print(first_known([None, 0, 8]))
        print(first_known(x for x in [None, None]))
        ```

        输出：

        ```text
        0
        None
        ```

        方括号里的 `int | None` 表示单个元素可能为空，返回处的 `int | None` 表示整个搜索可能无结果；判断有效值时必须写 `value is not None`，如果误写成 `if value:`，合法的 `0` 会被跳过。

??? question "习题 2：找出并修正三处类型注解与运行期误用"

    下面这段代码在语法上能通过解析，但包含三处典型问题，请逐一指出并改写为正确版本：

    ```python
    def append_tag(tags: list[str], tag: str | None) -> list[str]:
        if tag is not None:
            tags.append(tag)


    items: list[str]
    items = append_tag(items, "python")
    ```

    ??? note "参考解答"

        三处问题分别是：

        1. **`items: list[str]` 未赋初值**：只写变量注解不会创建空列表，运行时引用 `items` 会直接触发 `NameError`，应改为 `items: list[str] = []`。
        2. **返回值注解与实际不符**：`append_tag` 原地修改列表且没有 `return` 语句，实际返回 `None`，返回注解应改为 `-> None`；调用方也不应把返回值覆盖回 `items`（否则 `items` 会变成 `None`）。
        3. **可选参数语义**：如果希望调用方能不传 `tag`（如 `append_tag(items)`），需补充默认值 `tag: str | None = None`；如果必须显式传参，保持无默认值即可。

        修正后：

        ```python
        def append_tag(tags: list[str], tag: str | None = None) -> None:
            if tag is not None:
                tags.append(tag)


        items: list[str] = []
        append_tag(items, "python")
        append_tag(items)
        print(items)
        ```

        输出：

        ```text
        ['python']
        ```

??? question "习题 3：放宽函数参数的类型约束"

    下面的函数只做只读统计，却把参数写死为 `dict` 和 `list`，导致传入元组或生成器时静态检查会报错。请改用 `collections.abc` 中的抽象类型重新标注该函数，保持返回值使用具体类型。

    ```python
    def pick_scores(scores: dict[str, int], names: list[str]) -> list[int]:
        return [scores[name] for name in names if name in scores]
    ```

    ??? note "参考解答"

        ```python
        from collections.abc import Iterable, Mapping


        def pick_scores(scores: Mapping[str, int], names: Iterable[str]) -> list[int]:
            return [scores[name] for name in names if name in scores]


        data = {"alice": 92, "bob": 85}
        print(pick_scores(data, ("bob", "charlie", "alice")))
        ```

        输出：

        ```text
        [85, 92]
        ```

        `scores` 只需要只读查找与 `in` 判断，改为 `Mapping[str, int]`；`names` 只需遍历一次，改为 `Iterable[str]`；返回值本身新建了一个列表，保留具体的 `list[int]`。

## 参考资料

- [Python 标准库：`typing` — Support for type hints](https://docs.python.org/3/library/typing.html)
- [Python 标准库：`collections.abc` — Abstract Base Classes for Containers](https://docs.python.org/3/library/collections.abc.html)
- [PEP 484 – Type Hints](https://peps.python.org/pep-0484/)
- [PEP 585 – Type Hinting Generics In Standard Collections](https://peps.python.org/pep-0585/)
- [PEP 604 – Allow writing union types as `X | Y`](https://peps.python.org/pep-0604/)
- [PEP 649 – Deferred Evaluation Of Annotations Using Descriptors](https://peps.python.org/pep-0649/)
