# 变量与常量

本文介绍 Python 的变量赋值与名字绑定机制、更新与复合赋值、多变量解包与交换、常量的命名约定，以及标识符语法规则与命名规范。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

赋值语句把一个名字与某个对象关联起来。追踪连续赋值的执行结果时，最稳妥的做法是按行记录每个名字当前指向的值。

## 变量的定义与求值顺序

执行 `变量名 = 表达式` 时，Python **先计算等号右边的表达式**得到结果对象，再将左边的名字绑定到这个对象上：

```python
unit_price = 25
quantity = 4
subtotal = unit_price * quantity
print(subtotal)
```

输出：

```text
100
```

在 Python 中不需要提前声明变量类型，首次赋值即创建该名字的绑定。随后在同一作用域中写到 `unit_price`，解释器就会取出它当前指向的 `25`。

## 重新绑定与复合赋值

对已有变量再次赋值，会把该名字重新指向新算出的结果：

```python
stock = 12
stock = stock + 5
print(stock)
```

输出：

```text
17
```

执行 `stock = stock + 5` 时，解释器先读取右侧原来的 `stock`（`12`），算出 `17`，再把 `stock` 重新绑定到 `17`。

这类“基于原值做运算再写回”的操作，可以用复合赋值运算符简写（如 `+=`、`-=`、`*=`、`/=`、`//=`、`%=`）：

```python
stock = 12
stock += 5      # 对整数而言，效果等同于 stock = stock + 5
stock -= 2
print(stock)
```

输出：

```text
15
```

使用复合赋值前，变量必须已经存在。如果直接写 `count += 1` 而此前从未给 `count` 赋过初值，读取右侧原值时会直接触发 `NameError`。因此累加前通常先初始化（如 `count = 0`）。

### 赋值保存的是当时的计算结果

修改一个参与过计算的变量，**不会**自动更新之前已经算好的其他变量：

```python
unit_price = 25
quantity = 4
subtotal = unit_price * quantity

quantity += 2
print(quantity, subtotal)

subtotal = unit_price * quantity
print(subtotal)
```

输出：

```text
6 100
150
```

`subtotal = unit_price * quantity` 在执行那一刻就已经算出 `100`，它记录的是整数 `100`，而不是一条会随 `quantity` 自动刷新的公式。`quantity` 变成 `6` 之后，必须重新赋值才能让 `subtotal` 反映新的总价。

## 多变量赋值、交换与链式赋值

### 并行赋值与交换两个变量

想交换两个变量的值时，直接依次覆盖会丢掉旧值：

```python
left = 3
right = 8
left = right
right = left
print(left, right)
```

按行追踪每个名字的绑定状态：

| 执行语句 | `left` | `right` |
| --- | ---: | ---: |
| 初始状态 | `3` | `8` |
| `left = right` | `8` | `8` |
| `right = left` | `8` | `8` |

执行第二条赋值时，`left` 原本的 `3` 已经被覆盖。传统的解决办法是借助临时变量暂存旧值；Python 还支持直接用元组解包一步交换：

```python
left = 3
right = 8
left, right = right, left
print(left, right)
```

输出：

```text
8 3
```

`left, right = right, left` 会先把等号右边求值为一个包含 `(8, 3)` 的元组，再依次绑定到左边的 `left` 和 `right`，因此不会发生互相覆盖。

同样的写法也常用于一次给多个相关变量赋初值：

```python
host, port = "127.0.0.1", 8080
print(host, port)
```

输出：

```text
127.0.0.1 8080
```

### 链式赋值的注意事项

Python 允许用 `x = y = 0` 把多个名字同时绑定到同一个对象。当右侧是整数、字符串、`None` 等不可变对象时，修改其中一个变量只是重新绑定，互不影响：

```python
x = y = 0
x += 1
print(x, y)
```

输出：

```text
1 0
```

但如果右侧是列表、字典等可变对象，例如 `a = b = []`，`a` 和 `b` 会指向同一个列表，对 `a` 原地追加元素也会同步出现在 `b` 中。需要各自独立的可变容器时，应分行写 `a = []`、`b = []`。关于对象绑定与可变性的深入原理，见 [基础语法与对象模型](../01-language/01-basics-and-object-model.md)。

## 常量约定

程序运行期间预期保持不变的配置值（如税率、最大重试次数、超时秒数）称为**常量**。Python 语言层面没有类似 `const` 或 `final` 的运行期只读关键字，社区采用 PEP 8 的命名约定：**全部大写字母加下划线**来标识常量：

```python
MAX_RETRIES = 3
TAX_RATE = 0.08

price = 200
final_price = price * (1 + TAX_RATE)
print(MAX_RETRIES, final_price)
```

输出：

```text
3 216.0
```

全大写是写给开发者和代码审查看的约定；在运行期解释器并不会阻止对 `MAX_RETRIES` 重新赋值。在需要静态检查的项目中，可以配合标准库 `typing.Final` 做类型标注（如 `MAX_RETRIES: Final[int] = 3`），由静态类型检查器在提交前拦截误改。

## 标识符规则与命名规范

### 语法硬规则

变量名、函数名、类名在语法上统称为**标识符（identifier）**，必须满足以下规则，否则直接触发 `SyntaxError`：

1. 首字符必须是字母（支持 Unicode 字母，包括中文，但工程代码统一推荐英文 ASCII）或下划线 `_`；
2. 后续字符可以是字母、下划线 `_` 或数字 `0`–`9`；
3. 不能包含空格、连字符 `-` 或其他标点符号；
4. 严格区分大小写，`total`、`Total` 和 `TOTAL` 是三个互不相同的名字；
5. 不能与 Python 的保留关键字同名。

Python 3.14 共有 35 个硬关键字（如 `if`、`else`、`for`、`while`、`def`、`class`、`return`、`import`、`True`、`False`、`None` 等），可以通过标准库 `keyword` 模块实时查看和校验：

```python
import keyword

print(len(keyword.kwlist))
print(keyword.iskeyword("class"), keyword.iskeyword("user_name"))
print(keyword.softkwlist)
```

输出：

```text
35
True False
['_', 'case', 'match', 'type']
```

`softkwlist` 列出的是软关键字（Python 3.10+ 引入 `match`/`case`/`_`，Python 3.12+ 引入 `type`）：它们只在特定语句结构中充当关键字，在其他上下文仍允许作为普通变量名，但为了可读性通常也应避开（单个 `_` 除外）。

### 不要遮蔽内置名称

`print`、`len`、`list`、`dict`、`str`、`int`、`sum`、`id`、`type` 等内置函数和类型名**不是关键字**，Python 语法上允许把它们当作变量名赋值，但这会在当前作用域里覆盖掉原本的内置功能：

```python
# 演示风险，不要在真实代码中这样写
# sum = 100
# print(sum([1, 2, 3]))  # TypeError: 'int' object is not callable
```

如果不小心在交互窗口覆盖了某个内置名字，可以用 `del` 删除局部绑定（如 `del sum`）恢复对内置名称的访问。

### PEP 8 常用命名风格

| 用途 | 推荐风格 | 示例 |
| --- | --- | --- |
| 普通变量、函数、模块名 | 小写加下划线（`snake_case`） | `total_amount`、`retry_count`、`user_id` |
| 常量 | 全大写加下划线（`UPPER_SNAKE_CASE`） | `DEFAULT_TIMEOUT`、`MAX_CONNECTIONS` |
| 类名 | 大驼峰（`CapWords`） | `OrderItem`、`HttpClient` |
| 临时占位/不需要使用的值 | 单个下划线 | `_` |
| 模块或类内部使用的名称 | 前置单下划线 | `_cache`、`_parse_header` |

命名尽量直接表达含义与单位（如 `timeout_seconds`、`disk_usage_gb`），避免无意义的单字母缩写（循环索引 `i`、`j` 或坐标 `x`、`y` 等常见惯例除外）。

## 删除变量绑定（`del`）

`del 变量名` 会把该名字从当前命名空间中移除，之后再读取它会触发 `NameError`：

```python
temp_token = "abc123"
del temp_token
# print(temp_token)  # NameError: name 'temp_token' is not defined
```

`del` 解除的是**名字与对象之间的绑定**；如果还有其他变量指向同一个对象，那个对象仍然完好可用。

理解变量绑定后，下一篇介绍变量所指向的常见值类型：[基本数据类型](./06-types.md)。

## 习题

??? question "习题 1：记录温度变化并避免覆盖旧读数"

    温度传感器第一次读数为 `18`，第二次更新为 `23`。编写一段代码，保留前一次读数 `previous` 和当前读数 `current`，并打印 `previous`、`current` 以及温差 `current - previous`。如果先改写 `current` 再赋值给 `previous`，结果会变成什么？

    ??? note "参考解答"

        正确顺序是先保存旧值，再更新当前值：

        ```python
        current = 18
        previous = current
        current = 23
        print(previous, current, current - previous)
        ```

        输出：

        ```text
        18 23 5
        ```

        如果把中间两行调换为先执行 `current = 23` 再执行 `previous = current`，那么 `previous` 读到的也是 `23`，输出会变成 `23 23 0`，旧读数 `18` 已经丢失。

??? question "习题 2：追踪并行赋值与非联动计算"

    不运行代码，按行推演并写出下面脚本的输出结果：

    ```python
    a, b = 10, 20
    total = a + b
    a += 5
    a, b = b, a + b
    print(a, b, total)
    ```

    ??? note "参考解答"

        逐行追踪各变量绑定：

        1. `a, b = 10, 20`：`a = 10`，`b = 20`；
        2. `total = a + b`：`total = 30`（保存当时的和，后续不会自动更新）；
        3. `a += 5`：`a = 15`，`b = 20`；
        4. `a, b = b, a + b`：先算右边 `(b, a + b)` 即 `(20, 35)`，再同时绑定给左侧，得到 `a = 20`、`b = 35`。

        最终输出：

        ```text
        20 35 30
        ```

??? question "习题 3：辨别合法、非法与高风险变量名"

    判断下面 7 个候选名字分别属于哪种情况（合法且符合规范 / 语法错误 / 合法但遮蔽内置名或不符合习惯）：

    `2nd_item`、`order_total`、`max-retry`、`return`、`list`、`MAX_WORKERS`、`_buffer`

    ??? note "参考解答"

        - `2nd_item`：**语法错误**，不能以数字开头；
        - `order_total`：**合法且符合规范**，标准 `snake_case` 变量名；
        - `max-retry`：**语法错误**，连字符 `-` 会被解析为减号，应改用下划线 `max_retry`；
        - `return`：**语法错误**，属于 Python 保留关键字；
        - `list`：**合法但高风险**，会遮蔽内置类型 `list`，后续无法再调用 `list(...)`；
        - `MAX_WORKERS`：**合法且符合规范**，用于全大写常量约定；
        - `_buffer`：**合法且符合规范**，常用于表示模块或类内部使用的变量。

## 参考资料

- [Python 官方文档：Assignment statements](https://docs.python.org/3/reference/simple_stmts.html#assignment-statements)
- [Python 官方文档：Identifiers and keywords](https://docs.python.org/3/reference/lexical_analysis.html#identifiers)
- [Python 官方文档：`keyword` — Testing for Python keywords](https://docs.python.org/3/library/keyword.html)
- [PEP 8 – Naming Conventions](https://peps.python.org/pep-0008/#naming-conventions)
