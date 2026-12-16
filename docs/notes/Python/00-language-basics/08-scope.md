# 变量作用域

本文介绍 Python 的词法作用域与命名空间、LEGB 查找顺序、`UnboundLocalError` 的成因、原地修改与重新绑定的区别、`global` / `nonlocal` 声明、循环中的延迟绑定陷阱，以及推导式与类体中的作用域细节。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

作用域决定了代码在某处使用一个名字时去哪里查找它。Python 采用**词法作用域**（静态作用域）：一个函数即使被传递到别处调用，查找外层名字时仍以**定义该函数时的代码层级**为准，但读取到的值取决于**调用发生时的最新绑定**。

## 作用域与命名空间

两个相关概念容易混淆：

- **命名空间（namespace）**：运行期从名字到对象的映射（如模块的 `__dict__`、函数的局部帧）；
- **作用域（scope）**：代码中可以直接访问某个命名空间的静态文本区域。

Python 只在四种语法结构处创建新的作用域：**模块**、**函数（含 `lambda`）**、**类定义体**、**推导式与生成器表达式**。`if`、`for`、`while`、`with`、`try` 等语句块**不会**创建新作用域：

```python
for index in range(3):
    last_value = index * 10

print(index, last_value)  # 循环结束后，index 与 last_value 仍在当前作用域可见
```

输出：

```text
2 20
```

同理，如果一个变量只在某个未执行的 `if` 分支里赋值，在分支外读取它会触发 `NameError`。只有一个例外：`except Exception as err:` 中的异常变量 `err` 在离开 `except` 块时会被 Python 自动删除，避免异常对象持有栈帧引用导致循环引用。

## LEGB 名字查找规则

在函数体内读取一个名字时，解释器按 **LEGB** 顺序逐层查找，命中即停止：

| 层级 | 英文 | 含义 |
| --- | --- | --- |
| L | Local | 当前函数本次调用的局部作用域（含形参） |
| E | Enclosing | 外层嵌套函数的局部作用域（由内向外逐层查找） |
| G | Global | 当前模块的全局作用域（模块顶层） |
| B | Builtins | `builtins` 模块中的内置名字（如 `len`、`max`、`int`、`ValueError`） |

```python
tax_rate = 0.05  # Global


def make_billing():
    tax_rate = 0.13  # Enclosing

    def final_price(amount):
        # amount 在 Local，tax_rate 在 Enclosing，round 在 Builtins
        return round(amount * (1 + tax_rate), 2)

    return final_price(100)


print(make_billing(), tax_rate)
```

输出：

```text
113.0 0.05
```

`final_price` 内部直接读取了外层的 `tax_rate`，而模块顶层的 `tax_rate` 保持为 `0.05`。如果在 `final_price` 内部给 `tax_rate` 赋值，只会创建一个新的局部变量，同样不会改动外层的同名变量：

```python
limit = 20


def reset_local():
    limit = 50
    print("函数内:", limit)


reset_local()
print("函数外:", limit)
```

输出：

```text
函数内: 50
函数外: 20
```

### 避免遮蔽内置名字

因为 Builtins 位于查找链最末位，如果在模块或函数里给 `max`、`list`、`dict`、`sum`、`id`、`type` 等内置名字赋值，就会遮蔽内置对象，导致后续调用失败：

```python
max = 100
try:
    max(10, 20)
except TypeError as error:
    print(type(error).__name__, ":", error)
del max  # 删除遮蔽绑定后，重新解析到 builtins.max
print(max(10, 20))
```

输出：

```text
TypeError : 'int' object is not callable
20
```

命名时优先用更具语义的名字（如 `max_value`、`user_id`、`items`），或按 PEP 8 习惯加尾部下划线（如 `type_`、`class_`）。

### 查找位置由定义处决定

把函数作为返回值或回调传给其他函数后，它查找外层变量时仍看自己定义时的外层，而不是调用处的局部环境：

```python
prefix = "GLOBAL"


def show_prefix():
    return prefix


def run_in_local():
    prefix = "LOCAL"
    return show_prefix()


print(run_in_local())
```

输出：

```text
GLOBAL
```

## 为什么会出现 `UnboundLocalError`

如果一个名字在函数体内读取前没有定义，通常会抛出 `NameError`。但当模块全局已有该变量，函数体内又对它赋值时，提前读取会触发 `UnboundLocalError`：

```python
threshold = 20


def increase_broken():
    threshold = threshold + 10
    return threshold


try:
    increase_broken()
except UnboundLocalError as error:
    print(type(error).__name__)
```

输出：

```text
UnboundLocalError
```

原因在于**作用域归属在编译函数体时就已经静态决定**。只要函数体中存在对某个名字的绑定操作（`=`、`+=`、`for x in ...`、`import x`、`def x`、`del x`、海象运算符 `:=`），编译器就会把该名字在整个函数体中全部标记为局部变量——哪怕赋值语句位于不会执行的 `if False:` 分支里也是如此。执行到右侧读取 `threshold` 时，该局部变量尚未赋值，因此抛出 `UnboundLocalError`。

大多数情况下，把旧值作为参数传入、把新值通过 `return` 返回，比直接改写外层变量更清晰，也更容易测试：

```python
def raise_threshold(current, delta=10):
    return current + delta


threshold = 20
updated = raise_threshold(threshold)
print(threshold, updated)
```

输出：

```text
20 30
```

## 原地修改对象与重新绑定名字

操作可变对象时，需要区分“修改对象本身”与“把变量名重新绑定到另一个对象”：

```python
def update_records(records):
    records.append("new-item")  # 原地修改传入的列表对象
    records = ["replaced"]      # 重新绑定局部变量，不影响外部
    return records


history = ["init"]
other = update_records(history)
print("外部:", history)
print("返回:", other)
```

输出：

```text
外部: ['init', 'new-item']
返回: ['replaced']
```

刚进入函数时，`records` 与 `history` 指向同一个列表对象。调用 `.append()` 改动的是堆上的列表内容，外部能立即看到；随后的 `records = ["replaced"]` 只是把局部名字 `records` 指向新列表，外部的 `history` 仍指向原列表。同样地，如果函数内只对模块级可变容器执行 `CACHE["k"] = 1` 而不对 `CACHE` 重新赋值，不需要 `global` 声明；但共享可变全局状态容易引入隐蔽耦合，工程代码中应谨慎使用。

## `global` 与 `nonlocal`

当确实需要在函数内部重新绑定外层作用域的名字时，必须显式声明作用域归属：

- **`global name`**：将函数内对 `name` 的绑定指向当前模块的全局作用域（即使该名字在模块顶层尚未创建，赋值时也会自动创建为全局变量）；
- **`nonlocal name`**：将内层函数对 `name` 的绑定指向最近的、**已定义该名字**的外层函数作用域（不能指向模块全局；外层函数未定义该名字时会直接报 `SyntaxError`）。

下面用 `nonlocal` 实现两个彼此独立的计数器：

```python
def make_counter(start=0):
    total = start

    def add(step=1):
        nonlocal total
        total += step
        return total

    return add


counter_a = make_counter()
counter_b = make_counter(100)
print(counter_a(5), counter_a(3), counter_b(10))
```

输出：

```text
5 8 110
```

每次调用 `make_counter()` 都会创建一份独立的 `total` 绑定，`counter_a` 与 `counter_b` 互不干扰。普通计算函数使用参数和返回值即可；需要让函数在多次调用间保留独立状态时，再考虑[闭包](../01-language/04-functions.md#closures)或类。

## 闭包中的延迟绑定与循环陷阱

内层函数引用外层函数的变量时，闭包捕获的是**变量绑定本身**，而不是定义那一刻的变量值。在 `for` 循环中批量定义函数或 `lambda` 时，这一点很容易引发意外结果：

```python
def make_checks_buggy():
    checks = []
    for limit in [10, 20, 30]:
        def check(value):
            return value >= limit
        checks.append(check)
    return checks


print([fn(15) for fn in make_checks_buggy()])
```

输出：

```text
[False, False, False]
```

循环并不会为每一轮创建新的作用域。三个 `check` 函数共享同一次 `make_checks_buggy` 调用中的同一个 `limit`。等到循环结束真正调用它们时，`limit` 的值已经是最后一轮的 `30`，因此全部返回 `False`。

常见修复方式有三种：

1. **工厂函数隔离每轮绑定**（推荐，函数签名干净，调用者不会误传额外参数）：

```python
def make_threshold_check(limit):
    def check(value):
        return value >= limit
    return check


checks = [make_threshold_check(n) for n in [10, 20, 30]]
print([fn(15) for fn in checks])
print([fn(30) for fn in checks])
```

输出：

```text
[True, False, False]
[True, True, True]
```

2. **默认参数定格当前值**（适合简短的 `lambda` 回调，利用默认参数在定义时求值的特性）：

```python
checks = [lambda value, limit=n: value >= limit for n in [10, 20, 30]]
print([fn(15) for fn in checks])
```

输出：

```text
[True, False, False]
```

3. **使用 `functools.partial` 预绑定参数**：

```python
from functools import partial


def is_at_least(limit, value):
    return value >= limit


checks = [partial(is_at_least, n) for n in [10, 20, 30]]
print([fn(15) for fn in checks])
```

输出：

```text
[True, False, False]
```

## 推导式、类体与 `locals()` 的作用域细节

### 推导式不泄露迭代变量

在 Python 3 中，列表、集合、字典推导式以及生成器表达式都有自己独立的作用域，其中的循环变量不会覆盖外层同名变量（只有海象运算符 `:=` 赋值的目标会绑定到外层非推导式作用域）：

```python
x = "outer"
squares = [x * x for x in range(4)]
print(squares, x)
```

输出：

```text
[0, 1, 4, 9] outer
```

### 类体不参与方法的 Enclosing 查找

类定义体拥有自己的局部作用域，但**不会**作为类内方法的 Enclosing 作用域。方法内不能直接按裸名字读取类属性，必须通过 `self.attr`、`cls.attr` 或 `ClassName.attr` 访问：

```python
rate = 1.0


class Pricing:
    rate = 0.8

    def get_rate(self):
        return rate, self.rate  # 裸名字 rate 跳过类体，直接找到模块全局 1.0


print(Pricing().get_rate())
```

输出：

```text
(1.0, 0.8)
```

### `globals()` 与 `locals()` 的行为

`globals()` 返回当前模块真正的全局字典；而在函数内部，`locals()` 返回局部变量的快照字典。自 Python 3.13（PEP 667）起，函数内每次调用 `locals()` 都明确返回一个独立的字典快照，修改这个字典不会改变函数的局部变量本身：

```python
def inspect_locals():
    count = 1
    snapshot = locals()
    snapshot["count"] = 99
    return count, snapshot["count"], locals()["count"]


print(inspect_locals())
```

输出：

```text
(1, 99, 1)
```

因此不要依赖修改 `locals()` 来动态创建或改写函数局部变量，动态键值映射应直接使用普通 `dict`。

## 习题

??? question "习题 1：判断作用域查找与 `UnboundLocalError`"

    不运行代码，先判断下面两个函数 `f()` 与 `g()` 分别会产生什么结果，并说明原因：

    ```python
    value = 10


    def f():
        print(value)
        if False:
            value = 20


    def g():
        items = [1, 2]

        def inner():
            items.append(3)
            return items

        return inner()
    ```

    ??? note "参考解答"

        - 调用 `f()` 会抛出 `UnboundLocalError`。尽管 `if False:` 永远不会执行，但编译器在编译 `f` 时看到函数体内有 `value = 20`，已将 `value` 静态判定为局部变量；执行 `print(value)` 时它尚未绑定任何值。
        - 调用 `g()` 正常返回 `[1, 2, 3]`。`inner` 内部只调用了 `items.append(3)`，没有对名字 `items` 重新赋值，因此 `items` 作为自由变量从外层函数 `g` 的作用域查得，原地追加后返回该列表。

??? question "习题 2：修复循环中的延迟绑定"

    下面代码想为不同税率生成一组计税函数，但结果全部按最后一个税率计算。请改用工厂函数修复它，使对金额 `100` 依次输出 `[105.0, 110.0, 113.0]`：

    ```python
    calculators = []
    for rate in [0.05, 0.10, 0.13]:
        def calc(amount):
            return round(amount * (1 + rate), 2)
        calculators.append(calc)

    print([fn(100) for fn in calculators])
    ```

    ??? note "参考解答"

        ```python
        def make_tax_calculator(rate):
            def calc(amount):
                return round(amount * (1 + rate), 2)
            return calc


        calculators = [make_tax_calculator(r) for r in [0.05, 0.10, 0.13]]
        print([fn(100) for fn in calculators])
        ```

        输出：

        ```text
        [105.0, 110.0, 113.0]
        ```

        每次调用 `make_tax_calculator(r)` 都会建立独立的局部作用域，每个返回函数捕获的 `rate` 绑定互不干扰。

??? question "习题 3：用 `nonlocal` 编写带重置功能的限流计数器"

    编写工厂函数 `make_limiter(limit)`，返回两个函数 `(acquire, reset)`：

    - `acquire()` 每次调用检查已用次数是否小于 `limit`：若小于则次数加 1 并返回 `True`，否则保持次数不变并返回 `False`；
    - `reset()` 将已用次数清零；
    - 创建 `limit=2` 的实例，验证连续调用三次 `acquire()`、调用 `reset()` 再调用一次 `acquire()` 的结果。

    ??? note "参考解答"

        ```python
        def make_limiter(limit):
            used = 0

            def acquire():
                nonlocal used
                if used >= limit:
                    return False
                used += 1
                return True

            def reset():
                nonlocal used
                used = 0

            return acquire, reset


        acquire, reset = make_limiter(2)
        print(acquire(), acquire(), acquire())
        reset()
        print(acquire())
        ```

        输出：

        ```text
        True True False
        True
        ```

        `acquire` 与 `reset` 共享同一次 `make_limiter(2)` 调用创建的 `used` 单元格变量，并通过 `nonlocal used` 对其重新绑定。

## 参考资料

- [Python 官方教程：Python Scopes and Namespaces](https://docs.python.org/3/tutorial/classes.html#python-scopes-and-namespaces)
- [Python 语言参考：Naming and binding](https://docs.python.org/3/reference/executionmodel.html#naming-and-binding)
- [Python 官方 FAQ：Why am I getting an UnboundLocalError when the variable has a value?](https://docs.python.org/3/faq/programming.html#why-am-i-getting-an-unboundlocalerror-when-the-variable-has-a-value)
- [Python 官方 FAQ：Why do lambdas defined in a loop with different values all return the same result?](https://docs.python.org/3/faq/programming.html#why-do-lambdas-defined-in-a-loop-with-different-values-all-return-the-same-result)
- [PEP 667 – Consistent views of namespaces](https://peps.python.org/pep-0667/)
