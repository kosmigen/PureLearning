# 对象、类型与执行模型

一行 `result = transform(data)` 涉及三个名字：`transform` 指向可调用对象，`data` 指向输入对象，`result` 在调用返回后绑定到结果对象。本文从这条语句出发，串联 Python 的名字绑定、对象与类型体系、动态强类型分派以及 CPython 执行帧模型，并给出各语言专题的索引。示例基于 Python 3.14（核心机制适用于 Python 3.12+）。

## 函数调用与名字绑定

Python 的参数传递采用**按对象引用传递（Call by Object Reference / Call by Sharing）**：实参不会在进入函数时自动拷贝，形参只是与实参绑定到同一个对象。因此，函数内是原地修改对象还是重新绑定局部名字，会产生完全不同的外部效果：

```python
def transform(values: list[int]) -> list[int]:
    values.append(3)
    values = values + [4]
    return values


data = [1, 2]
result = transform(data)
print("data  :", data)
print("result:", result)
print("同一对象:", data is result)
```

输出：

```text
data  : [1, 2, 3]
result: [1, 2, 3, 4]
同一对象: False
```

按执行步骤追踪两个名字指向的对象：

| 时刻 | 外部 `data` | 函数局部 `values` |
| :--- | :--- | :--- |
| 刚进入 `transform` | 原列表 `[1, 2]` | 同一个原列表 `[1, 2]` |
| 执行 `values.append(3)` 后 | 原列表变为 `[1, 2, 3]` | 同一个原列表 `[1, 2, 3]` |
| 执行 `values = values + [4]` 后 | 仍指向 `[1, 2, 3]` | 指向新建列表 `[1, 2, 3, 4]` |

如果把第三行改为 `values += [4]`，列表会调用就地加法 `__iadd__` 直接扩展原对象，最终 `data` 与 `result` 都为 `[1, 2, 3, 4]`，且 `data is result` 为 `True`。相同的语法形式作用于不同类型时，具体行为由目标对象的类型方法决定。

## 一切皆对象与顶层类型关系

在 Python 中，不仅数字、字符串和容器是运行期对象，**函数、类、模块以及类型本身也是一等对象（First-class Object）**。它们可以被赋给变量、作为参数传递、放进容器，普通函数甚至自带 `__dict__`，可以在运行期动态挂载属性。

所有对象和类共同挂在两个顶层内建类型上：

- **`object`**：所有类继承链的共同基类，任何类型最终都继承自 `object`；
- **`type`**：默认元类，所有类对象（包括 `object` 以及 `type` 自身）都由 `type` 实例化而来。

```python
def greet(name: str) -> str:
    return f"Hello, {name}"


class Greeter:
    pass


greet.version = "1.0"
print(greet.version, "version" in greet.__dict__)
print(isinstance(greet, object), isinstance(Greeter, type))
print(isinstance(type, object), isinstance(object, type), isinstance(type, type))
```

输出：

```text
1.0 True
True True
True True True
```

## 动态强类型与协议分派

在 Python 中，**类型属于对象，而不是名字**。同一个名字在不同时刻可以重新绑定到不同类型的对象，这就是“动态类型”；而在运算发生时，解释器不会擅自把不兼容的类型隐式转换成同一种类型，这就是“强类型”。

例如：

- `3 + 4` 得到 `7`，`[3] + [4]` 拼出新列表 `[3, 4]`；
- `[3] + 4` 或 `"3" + 3` 会直接抛出 `TypeError`，不会把整数隐式转成列表或字符串；
- `"3" * 3` 得到 `"333"` 并不是弱类型转换，而是序列类型明确实现了与整数 `int` 配合的重复操作（`__mul__`）。

因此，函数通常只关心传入对象是否支持所需的操作协议（鸭子类型），而不强制要求它继承自某个特定基类：

```python
def describe(value) -> tuple[str, int]:
    return type(value).__name__, len(value)


for item in ["茶叶", [3, 4], {"tea": 2}]:
    print(describe(item))
```

输出：

```text
('str', 2)
('list', 2)
('dict', 1)
```

`describe` 只依赖对象实现 `__len__`，字符串、列表和字典分别返回字符数、元素数和键的数量。类型注解（如 `Sized` 或自定义 `Protocol`）可以把这类契约清晰地写给阅读者和静态检查器，运行期是否强制校验则取决于是否接入了额外校验工具。

## 编译、代码对象与执行帧

CPython 执行一段 Python 代码时，通常经历从源码到执行帧的几个层次：

1. **编译为代码对象（Code Object）**：解析源码生成抽象语法树（AST），再编译为包含字节码指令与常量表（`co_consts`）的不可变代码对象，可通过函数的 `__code__` 属性查看。
2. **定义阶段创建函数对象**：执行到 `def` 语句时，解释器把已编译好的代码对象与当前模块全局命名空间、默认参数值、闭包自由变量打包成一个函数对象并绑定到函数名。
3. **调用阶段创建执行帧（Frame）**：每次调用函数都会创建一份独立的执行帧，保存本次调用的实参绑定、局部名字表和当前指令位置。函数返回后执行帧随之销毁，局部名字不再可见；仍被外部引用（如返回值 `result` 或闭包）的对象则继续存活。

标准库 `dis` 模块可以反汇编任意函数的字节码，直观对照每条语句在虚拟机中的执行顺序：

```python
import dis


def add_pair(x: int, y: int) -> int:
    total = x + y
    return total


dis.dis(add_pair)
```

在 Python 3.14 中可以看到 `LOAD_FAST_BORROW_LOAD_FAST_BORROW`、`BINARY_OP`、`STORE_FAST` 等指令，以及 `add_pair.__code__.co_varnames` 中记录的局部变量名。

## 按现象查机制

下表按日常排查问题时常见的现象，汇总本板块各专题的查阅入口：

| 想解释的现象 | 优先观察点 | 对应专题 |
| :--- | :--- | :--- |
| 两处数据一起变化 | 对象身份 `id()`、修改发生的层级 | [对象模型](01-basics-and-object-model.md) · [容器](02-builtin-types.md) |
| 某条分支未执行或提前跳出 | 条件真值、提前返回、异常传播路径 | [控制流](03-control-flow.md) · [异常](08-exceptions.md) |
| 同一个函数记住了不同状态 | 函数定义时机、闭包变量、绑定实例 | [闭包](04-functions.md) · [类](05-oop-and-classes.md) |
| 自定义对象支持 `len()`、`for` 或 `+` | 对应的特殊方法与协议约定 | [特殊方法](06-data-model.md) · [迭代器](07-iterators-and-context.md) |
| 换环境后导入失败或类型检查报错 | 模块搜索路径、静态类型与运行期接口差异 | [模块](09-modules-and-packages.md) · [类型](10-type-annotations.md) |
| 读取或写入属性时触发额外逻辑 | 属性定义位置、描述符与属性查找链 | [描述符](11-metaprogramming.md) |

## 习题

??? question "习题 1：验证函数、类与 `type`/`object` 的对象关系"

    定义一个普通函数 `greet(name: str) -> str` 和一个空类 `Greeter`，写一段简短代码打印并验证：

    1. 函数对象可以在运行期挂载自定义属性（例如 `greet.author = "kosmigen"`）并出现在 `greet.__dict__` 中；
    2. `greet`、`Greeter` 与 `type` 都是 `object` 的实例，同时 `Greeter`、`object` 与 `type` 也都是 `type` 的实例。

    ??? note "参考解答"

        ```python
        def greet(name: str) -> str:
            return f"Hello, {name}"


        class Greeter:
            pass


        greet.author = "kosmigen"
        print("函数属性:", greet.author, "author" in greet.__dict__)
        print(
            "isinstance(..., object):",
            isinstance(greet, object),
            isinstance(Greeter, object),
            isinstance(type, object),
        )
        print(
            "isinstance(..., type):",
            isinstance(Greeter, type),
            isinstance(object, type),
            isinstance(type, type),
        )
        ```

        输出：

        ```text
        函数属性: kosmigen True
        isinstance(..., object): True True True
        isinstance(..., type): True True True
        ```

        `object` 是继承体系的顶点，而 `type` 是类型创建体系的顶点，两者互为彼此关系中的根对象。

??? question "习题 2：预测动态强类型表达式的结果或异常"

    不运行代码，先判断下面四个表达式各自返回什么值和类型，或者抛出什么异常，并说明原因：

    1. `True + True + 2.5`
    2. `"3" * 3`
    3. `"3" + 3`
    4. `[1, 2] + (3, 4)`

    ??? note "参考解答"

        1. **`True + True + 2.5` → `4.5`（`float`）**：`bool` 是 `int` 的子类，`True` 对应整数 `1`，再与 `float` 相加提升为 `float`。
        2. **`"3" * 3` → `"333"`（`str`）**：`str` 显式重载了与整数相乘的序列重复操作（`__mul__`），不是隐式类型转换。
        3. **`"3" + 3` → 抛出 `TypeError`**：强类型边界禁止将 `str` 与 `int` 隐式拼接。
        4. **`[1, 2] + (3, 4)` → 抛出 `TypeError`**：列表的 `+`（`__add__`）要求右侧同样是 `list`；若要合并任意可迭代对象，应使用 `list.extend()` 或 `[*a, *b]` 解包。

??? question "习题 3：用 `dis` 观察编译期常量折叠与左结合性"

    比较下面三个函数的反汇编指令与 `__code__.co_consts`，解释为什么 `f1` 和 `f3` 在编译期就折叠出了 `86400`，而 `f2` 没有：

    ```python
    def f1() -> int:
        return 24 * 60 * 60


    def f2(days: int) -> int:
        return days * 24 * 60 * 60


    def f3(days: int) -> int:
        return days * (24 * 60 * 60)
    ```

    ??? note "参考解答"

        ```python
        import dis


        def f1() -> int:
            return 24 * 60 * 60


        def f2(days: int) -> int:
            return days * 24 * 60 * 60


        def f3(days: int) -> int:
            return days * (24 * 60 * 60)


        for fn in (f1, f2, f3):
            print(f"{fn.__name__}: 86400 in co_consts -> {86400 in fn.__code__.co_consts}")

        print("--- f2 ---")
        dis.dis(f2)
        print("--- f3 ---")
        dis.dis(f3)
        ```

        在 Python 3.14 下，常量折叠结果与字节码差异如下：

        - `f1` 整个表达式都是纯字面量，编译期直接折叠成 `86400`，运行期直接 `LOAD_CONST` 返回；
        - `f2` 中乘法是**左结合**的，语法树等价于 `((days * 24) * 60) * 60`。由于运行期 `days` 的类型未知（调用方甚至可以传入自定义重载了 `*` 的对象），编译器不能假设乘法满足结合律，因此保留了三次 `BINARY_OP (*)`（Python 3.14 中 `24` 和 `60` 还会通过 `LOAD_SMALL_INT` 直接加载，不必放进常量表）；
        - `f3` 用括号把 `(24 * 60 * 60)` 划成纯常量子树，编译期即可折叠为 `86400`，运行期只需一次乘法指令。

## 参考资料

- [Python 官方文档：Execution Model（执行模型）](https://docs.python.org/3/reference/executionmodel.html)
- [Python 官方文档：Data Model（数据模型）](https://docs.python.org/3/reference/datamodel.html)
- [Python 官方文档：`dis` — Python 字节码反汇编器](https://docs.python.org/3/library/dis.html)
- [Python 官方文档：Glossary（术语表）](https://docs.python.org/3/glossary.html)
