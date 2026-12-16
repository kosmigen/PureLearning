# 函数

本文介绍 Python 函数的定义与调用机制、`return` 与 `print` 的区别、参数传递基础、可变默认参数陷阱、局部变量作用域、文档字符串以及边界路径验证。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

当同一段计算逻辑需要在多处复用，或者某段代码承担一个独立清晰的子任务时，应把它封装为函数：把会变化的输入写成**参数**，把调用方还要继续使用的结果交给 **`return`**。

## 定义函数与调用过程

使用 `def` 关键字定义函数，函数名按 PEP 8 习惯采用小写字母加下划线（`snake_case`）。下面定义了一个计算折后价的函数，规定减免额超过原价时最低返回 `0`：

```python
def discounted_price(price, reduction):
    if reduction >= price:
        return 0
    return price - reduction


print(discounted_price(30, 5))
print(discounted_price(8, 10))
```

输出：

```text
25
0
```

跟踪一次调用的执行过程：

1. 调用 `discounted_price(30, 5)` 时，解释器建立本次调用的局部执行环境，把实参 `30` 和 `5` 分别绑定到形参 `price` 与 `reduction`。
2. `reduction >= price` 为 `False`，程序跳过 `if` 分支，执行 `return price - reduction`，把 `25` 交回调用处，再由外层 `print` 打印。
3. 第二次调用 `discounted_price(8, 10)` 时条件成立，执行 `return 0` 会**立即结束本次调用**，后面的减法不会执行。

### 定义和调用是两件事

解释器执行到 `def` 语句时，只是创建函数对象并把它绑定到函数名上，**并不会执行函数体**；只有写下带括号的调用表达式 `discounted_price(...)` 时，函数体才会运行。另外，函数定义必须在第一次调用之前执行，否则会触发 `NameError`。

不加括号直接引用函数名得到的是函数对象本身，加上括号才是调用并取得返回值：

```python
fn = discounted_price       # 绑定函数对象，不执行函数体
print(fn)
print(fn(50, 12))           # 通过别名调用
```

输出（内存地址因运行而异）：

```text
<function discounted_price at 0x...>
38
```

## 返回值与 `print` 的区别

`print` 只负责把内容显示到终端；`return` 负责把计算结果交回给调用方，让后续代码可以继续参与运算、存入容器或决定何时展示。

```python
def show_total(a, b):
    print(a + b)

def calculate_total(a, b):
    return a + b

first = show_total(12, 8)
second = calculate_total(12, 8)
print(first, second)
print(second + 5)
```

输出：

```text
20
None 20
25
```

如果函数体没有写 `return`，或者只写了不带值的 `return`，Python 会默认返回 `None`。因此 `show_total` 虽然打印了 `20`，但变量 `first` 拿到的其实是 `None`。

当同一条规则既要展示又要继续计算时（例如单品展示折后价、购物车还要累加多件商品的折后价），函数应该返回金额，由调用方决定是否打印：

```python
item_a = discounted_price(30, 5)
item_b = discounted_price(8, 10)
print(item_a, item_b)
print("合计:", item_a + item_b)
```

输出：

```text
25 0
合计: 25
```

如果函数里只做了 `print` 而漏写 `return`，后续执行 `item_a + item_b` 会触发 `TypeError: unsupported operand type(s) for +: 'NoneType' and 'NoneType'`。

### 返回多个值

Python 函数可以通过逗号返回多个值，底层实际是把它们打包成一个[元组](13-tuples.md)返回；调用方可以用解包语法分别接收：

```python
def min_max(numbers):
    return min(numbers), max(numbers)

low, high = min_max([14, 7, 29, 11])
print(low, high)
```

输出：

```text
7 29
```

## 参数传递基础：位置参数、关键字参数与默认值

调用函数时，既可以按定义顺序传**位置参数**，也可以按形参名传**关键字参数**。混用时，所有位置参数必须写在关键字参数之前：

```python
def format_price(amount, currency="CNY", tax_rate=0.0):
    total = amount * (1 + tax_rate)
    return f"{currency} {total:.2f}"

print(format_price(100))
print(format_price(100, "USD", 0.08))
print(format_price(100, tax_rate=0.13))
```

输出：

```text
CNY 100.00
USD 108.00
CNY 113.00
```

定义函数时，带有默认值的形参必须放在没有默认值的形参之后，否则在解析阶段就会报 `SyntaxError`。

### 可变默认参数陷阱

默认参数表达式**只在 `def` 执行定义函数时求值一次**，而不是每次调用时重新创建。如果把列表、字典或集合这类可变对象写成默认值，多次调用会共享同一个对象：

```python
def add_item_buggy(item, bucket=[]):
    bucket.append(item)
    return bucket

print(add_item_buggy("pen"))
print(add_item_buggy("book"))       # 意外保留了上一次调用的 "pen"
```

输出：

```text
['pen']
['pen', 'book']
```

标准做法是用 `None` 作为占位默认值，在函数体内按需创建新容器：

```python
def add_item(item, bucket=None):
    if bucket is None:
        bucket = []
    bucket.append(item)
    return bucket

print(add_item("pen"))
print(add_item("book"))
```

输出：

```text
['pen']
['book']
```

关于 `*args`、`**kwargs`、仅限位置参数（`/`）和仅限关键字参数（`*`），见[参数传递](../00-language-basics/07-arguments.md)。

## 局部变量与外部数据

形参以及在函数体内赋值的变量都是**局部变量**，只在本次调用期间有效，函数返回后即被回收。给局部变量重新赋值不会影响外部同名变量：

```python
rate = 1.0

def apply_discount(price):
    rate = 0.8              # 这是函数内部的局部变量，不影响外部 rate
    return price * rate

print(apply_discount(100), rate)
```

输出：

```text
80.0 1.0
```

但需要注意**传入可变容器时的原地修改**。函数接收的是对象的引用：在函数内给形参重新绑定新对象不会影响调用方，但对传入的列表或字典调用 `.append()`、`pop()` 等原地方法，会直接改动调用方手里的对象：

```python
def append_copy(items, value):
    result = items.copy()   # 先拷贝一份，避免意外改动调用方的原列表
    result.append(value)
    return result

origin = [1, 2]
updated = append_copy(origin, 3)
print(origin, updated)
```

输出：

```text
[1, 2] [1, 2, 3]
```

写函数时应明确约定：要么返回新对象且不改动输入，要么把“原地修改输入”作为明确职责并通常返回 `None`（类似 `list.sort()`）。关于 LEGB 查找链与 `global`/`nonlocal`，见[作用域](../00-language-basics/08-scope.md)。

## 文档字符串、类型提示与边界检查

### 文档字符串与类型提示

在函数体第一行放一个三引号字符串，就是该函数的**文档字符串（docstring）**，说明函数用途、参数含义和返回值，可以通过 `help(func)` 或 `func.__doc__` 查看。同时，Python 支持可选的参数与返回值类型注解（详见[类型标注](../00-language-basics/17-type-hints.md)），用来提升可读性并配合静态检查工具：

```python
def remaining_quota(used: int, limit: int) -> int:
    """计算剩余额度；已用额度达到或超过上限时返回 0。"""
    if used >= limit:
        return 0
    return limit - used

print(remaining_quota.__doc__)
print(remaining_quota(12, 20), remaining_quota(25, 20))
```

输出：

```text
计算剩余额度；已用额度达到或超过上限时返回 0。
8 0
```

### 检查每一条返回路径

写完带条件分支的函数后，至少用一组覆盖边界的输入验证每条返回路径。以上面的 `remaining_quota` 为例，临界点是 `used == limit`，取临界点两侧各一个值加上临界点本身，就是最小的一组检查用例：

```python
cases = [
    (19, 20, 1),   # 小于上限
    (20, 20, 0),   # 恰好达到上限
    (21, 20, 0),   # 超过上限
    (0, 20, 20),   # 零值输入
]

for used, limit, expected in cases:
    actual = remaining_quota(used, limit)
    print(f"({used}, {limit}) -> {actual} (期望 {expected})")
```

输出：

```text
(19, 20) -> 1 (期望 1)
(20, 20) -> 0 (期望 0)
(21, 20) -> 0 (期望 0)
(0, 20) -> 20 (期望 20)
```

这样能第一时间发现把 `>=` 误写成 `>`、或在边界值漏写返回语句的错误。深入的自动化测试写法见[单元测试](../03-engineering/unit-tests.md)；关于函数作为一等对象、闭包与装饰器的完整机制，见[函数、闭包与装饰器](../01-language/04-functions.md)。

## 习题

??? question "习题 1：按库存计算实际发货件数"

    编写函数 `shipped(stock, wanted)`，根据库存 `stock` 和订购量 `wanted`（均为非负整数）返回实际能发出的件数（库存不足时按全部库存发货）。

    1. 分别验证库存恰好足够 `(5, 5)`、库存为零 `(0, 3)` 的返回结果；
    2. 在一条语句中调用两次该函数，打印 `(2, 5)` 和 `(8, 3)` 两件商品的发货总数。

    ??? note "参考解答"

        ```python
        def shipped(stock, wanted):
            if stock < wanted:
                return stock
            return wanted

        print(shipped(5, 5), shipped(0, 3))
        print(shipped(2, 5) + shipped(8, 3))
        ```

        输出：

        ```text
        5 0
        5
        ```

        也可以直接写 `return min(stock, wanted)`。因为函数通过 `return` 交出整数结果，调用方既可以直接打印，也可以把多次调用的结果相加。

??? question "习题 2：修复可变默认参数缺陷"

    下面的函数用于向日志列表追加一条带级别前缀的消息，但连续调用时出现了串数据问题。请说明原因并修改：

    ```python
    def record_log(message, level="INFO", logs=[]):
        logs.append(f"[{level}] {message}")
        return logs

    a = record_log("服务启动")
    b = record_log("连接超时", level="WARN")
    print(a)
    print(b)
    ```

    ??? note "参考解答"

        原因：默认参数 `logs=[]` 在 `def record_log` 执行时只创建了一次，两次未传 `logs` 的调用都往同一个列表里追加，导致 `a` 和 `b` 指向同一个包含两条记录的列表。

        修复方式：改用 `None` 作默认值，并在函数体内创建新列表：

        ```python
        def record_log(message, level="INFO", logs=None):
            if logs is None:
                logs = []
            logs.append(f"[{level}] {message}")
            return logs

        a = record_log("服务启动")
        b = record_log("连接超时", level="WARN")
        print(a)
        print(b)
        ```

        输出：

        ```text
        ['[INFO] 服务启动']
        ['[WARN] 连接超时']
        ```

??? question "习题 3：返回多项统计并处理空输入"

    编写函数 `summarize_scores(scores)`，接收一个数字列表，返回 `(最低分, 最高分, 平均分)` 三元组（平均分保留两位小数）。如果传入空列表，返回 `None`，避免触发 `ValueError` 或 `ZeroDivisionError`。

    ??? note "参考解答"

        ```python
        def summarize_scores(scores):
            if not scores:
                return None
            low = min(scores)
            high = max(scores)
            avg = round(sum(scores) / len(scores), 2)
            return low, high, avg

        print(summarize_scores([88, 92, 75, 95]))
        print(summarize_scores([]))
        ```

        输出：

        ```text
        (75, 95, 87.5)
        None
        ```

        在入口处先用 `if not scores: return None` 做早返回（guard clause），可以保证后续 `min`、`max` 和除法运算面对的都是非空列表。

## 参考资料

- [Python 官方教程：Defining Functions](https://docs.python.org/3/tutorial/controlflow.html#defining-functions)
- [Python 官方教程：More on Defining Functions](https://docs.python.org/3/tutorial/controlflow.html#more-on-defining-functions)
- [Python 语言参考：Function definitions](https://docs.python.org/3/reference/compound_stmts.html#function-definitions)
- [Python 官方 FAQ：Why are default values shared between objects?](https://docs.python.org/3/faq/programming.html#why-are-default-values-shared-between-objects)
