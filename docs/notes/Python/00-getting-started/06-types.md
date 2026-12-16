# 基本数据类型

本文系统介绍 Python 中最常用的五种基础类型——`int`、`float`、`str`、`bool` 和 `NoneType`，以及动态强类型规则、类型检查和面向排查的文本表示。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

数据的类型决定了它支持哪些操作、占用怎样的表示方式以及运算符的具体含义。开始写处理逻辑之前，先明确每个数据要拿来做什么，再选择对应的类型。

## 五种常见基础类型

下面用一个设备巡检记录中的字段展示最常见的五种基础类型：

```python
device_name = "Sensor-A1"
retry_count = 3
temperature = 24.5
is_online = True
last_error = None

print(device_name, retry_count, temperature, is_online, last_error)
```

输出：

```text
Sensor-A1 3 24.5 True None
```

| 示例值 | 类型名 | 说明 | 常见用途 |
| --- | --- | --- | --- |
| `3`、`-10`、`0` | `int` | 整数，任意精度，不溢出 | 计数、索引、离散数量、时间戳 |
| `24.5`、`-0.25` | `float` | 双精度浮点数（IEEE 754） | 测量值、比例、科学计算 |
| `"Sensor-A1"` | `str` | Unicode 字符串，不可变 | 名称、消息、编号、路径文本 |
| `True`、`False` | `bool` | 布尔值，仅两个取值 | 开关状态、条件判断结果 |
| `None` | `NoneType` | 唯一空值单例 | 尚未赋值、缺失结果、无返回值 |

## 各类基础类型的实用细节

### 整数 `int`

Python 的 `int` 支持任意精度，不会像固定 32 位或 64 位整数那样溢出。数值较大时，可以在数字中间插入下划线 `_` 提高可读性；此外还支持二进制、八进制和十六进制字面量：

```python
population = 1_400_000_000
big_num = 2 ** 100
flags = 0b1010       # 二进制 -> 10
mode = 0o755         # 八进制 -> 493
color = 0xFF         # 十六进制 -> 255

print(population, flags, mode, color)
print(big_num)
```

输出：

```text
1400000000 10 493 255
1267650600228229401496703205376
```

### 浮点数 `float` 与精度特点

带小数点或使用科学计数法（如 `1.5e-3` 表示 `0.0015`）的数字字面量均为 `float`。两个整数做普通除法 `/` 时，即使能整除，结果也始终是 `float`：

```python
print(12 / 2, type(12 / 2).__name__)
print(1.5e-3)
```

输出：

```text
6.0 float
0.0015
```

浮点数采用二进制近似存储小数，像 `0.1` 和 `0.2` 无法被二进制精确表示，因此直接用 `==` 比较浮点运算结果可能出现误差：

```python
import math

print(0.1 + 0.2)
print(0.1 + 0.2 == 0.3)
print(math.isclose(0.1 + 0.2, 0.3))
```

输出：

```text
0.30000000000000004
False
True
```

比较浮点数是否近似相等时使用 `math.isclose()`；涉及金额、税费等要求十进制精确计算的场景，应改用标准库 `decimal.Decimal`（并用字符串构造，例如 `Decimal("0.1") + Decimal("0.2")`）或以整数“分”为单位计算。

### 字符串 `str`

字符串既可以用双引号 `"..."`，也可以用单引号 `'...'` 表示；文本内容本身包含一种引号时，外层换用另一种引号即可减少转义。需要跨多行时使用三引号 `"""..."""`。字符串一旦创建便不可原地修改，关于切片、拼接与常用方法详见 [字符串基础](./09-strings.md)。

### 布尔值 `bool` 与真值规则

布尔值只有 `True` 和 `False`（首字母必须大写）。在 Python 的类型层次中，`bool` 是 `int` 的子类，`True` 对应 `1`、`False` 对应 `0`：

```python
print(isinstance(True, int))
print(True == 1, False == 0)
print(True + True)
```

输出：

```text
True
True True
2
```

虽然语法上允许 `True + 1`，实际代码应把布尔值专用于逻辑判断，避免混进算术表达式（统计布尔列表里 `True` 的个数时 `sum(flags)` 是常见例外）。

此外，Python 中任意对象都可以用 `bool(x)` 判断其真值（truthiness）：`0`、`0.0`、`""`（空字符串）、`None` 以及空容器的布尔值都是 `False`；非零数字和非空字符串（包括 `"0"` 和 `"False"`）的布尔值都是 `True`：

```python
print(bool(0), bool(""), bool(None))
print(bool(-1), bool("0"), bool("False"))
```

输出：

```text
False False False
True True True
```

### 空值 `None`

`None` 是 `NoneType` 的唯一实例，用来明确表达“当前没有值”或“尚未采集”。在数据建模中，“未测到温度”（`None`）与“测到 0 度”（`0`）、“未填备注”（`None`）与“空备注”（`""`）含义截然不同。

判断一个值是不是 `None`，统一使用身份运算符 `is None` 或 `is not None`，而不是 `== None`：

```python
reading = None
print(reading is None, type(reading).__name__)

reading = 0
print(reading is None, reading == 0)
```

输出：

```text
True NoneType
False True
```

## 类型决定运算符行为

同一个运算符作用在不同类型上，语义完全不同：

```python
print(12 + 12)
print("12" + "12")
print(7 * 2)
print("007" * 2)
```

输出：

```text
24
1212
14
007007
```

两个整数相加做算术求和，两个字符串相加做文本拼接；整数与字符串相乘会重复该字符串。理解一段代码的输出前，先确认参与运算的操作数分别是什么类型。

## 动态类型与强类型

Python 同时具备**动态类型（dynamically typed）**与**强类型（strongly typed）**两项特征：

- **动态类型**：类型属于**对象**本身，而不是变量名。同一个变量名可以在不同阶段绑定到不同类型的对象：

```python
value = "12"
print(type(value).__name__)

value = 12
print(type(value).__name__)
```

输出：

```text
str
int
```

- **强类型**：Python 不会在不兼容的类型之间偷偷做隐式转换。例如把字符串 `"7"` 和整数 `1` 直接相加会立刻报错，迫使开发者明确表达意图（拼成文本还是做数值加法）：

```python
# "7" + 1  # TypeError: can only concatenate str (not "int") to str
print(int("7") + 1)
print("7" + str(1))
```

输出：

```text
8
71
```

系统化的类型转换规则与边界情况见 [类型转换](../00-language-basics/01-conversion.md)。

## 类型检查与调试表示

### `type()` 与 `isinstance()`

检查对象类型主要有两个内置函数：

```python
count = 12
flag = True

print(type(count), type(count).__name__)
print(isinstance(count, int))
print(isinstance(count, int | float))   # Python 3.10+ 支持联合类型写法
print(type(flag) is int, isinstance(flag, int))
```

输出：

```text
<class 'int'> int
True
True
False True
```

- `type(obj)` 返回对象的精确类型对象，`.__name__` 取出类型名称字符串。
- `isinstance(obj, T)` 判断对象是否属于 `T` 或其子类，并支持一次检查多个候选类型（如 `int | float` 或 `(int, float)`）。大多数业务代码优先使用 `isinstance()`；如果需要把 `bool` 排除在整数之外，要留意 `isinstance(True, int)` 为 `True` 这一细节。

### `print()` 默认输出与 `repr()` 排查

有些不同类型的值用 `print()` 直接输出时肉眼看起来一模一样（例如字符串 `"7"` 与整数 `7`，或带尾随空格的字符串 `"ok "` 与 `"ok"`）。排查问题时可以用 `repr()` 打印带引号和转义字符的调试表示：

```python
code = "007"
text_num = "7"
count = 7

print(text_num, count)
print(repr(code), repr(text_num), repr(count))
print(text_num == count)
```

输出：

```text
7 7
'007' '7' 7
False
```

通过 `repr()` 可以一眼看出 `'7'` 外层有引号、属于字符串，而 `7` 是整数；两者用 `==` 比较结果为 `False`。

## 如何为业务数据选型

看起来都由数字组成的数据，并不一定都该存成 `int` 或 `float`，选型要看后续需要做哪些操作：

- **编号、邮编、手机号、带前导零的代号**（如 `"007"`、`"010000"`）：选 `str`。转成整数会丢失前导零，且这些字段不需要参与加减运算。
- **数量、次数、序号**（如库存 `0`、重试次数 `3`）：选 `int`。
- **连续测量值**（如温度 `24.5`、耗时 `0.128`）：选 `float`；精确货币金额用 `Decimal`。
- **二选一状态**（如是否在线、柜门是否打开）：选 `bool`。
- **尚未获取或可选的缺失字段**（如尚未测得的温度、未设置的截止时间）：选 `None`。

关于各类数值、字符串和容器类型的完整底层行为，可进一步阅读 [内置类型全解](../01-language/02-builtin-types.md)；下一篇先介绍如何与用户和程序交互：[输入与输出](./07-input-output.md)。

## 习题

??? question "习题 1：为快递柜状态建模"

    为一个智能快递柜的 4 个字段选择合适的类型并赋值：

    - 柜号：`032`（需保留前导零）
    - 未取包裹数：`0`
    - 柜门是否打开：否
    - 柜内温度：传感器暂未回传数据

    用 `repr()` 打印这四个字段，并单独检查温度是否尚未测得。说明为什么不能用 `0` 表示“未测到温度”。

    ??? note "参考解答"

        ```python
        locker_id = "032"
        pending_packages = 0
        is_open = False
        temperature = None

        print(repr(locker_id), repr(pending_packages), repr(is_open), repr(temperature))
        print(temperature is None)
        ```

        输出：

        ```text
        '032' 0 False None
        True
        ```

        `0` 摄氏度是完全正常的有效温度读数；如果拿 `0` 代替缺失值，后续统计平均温度或触发低温告警时会把“没测到”误判成零度。用 `None` 才能和所有有效数值明确区分。

??? question "习题 2：预测运算结果与类型行为"

    不运行代码，写出下面 6 个表达式的结果（会报错的标出错误类型）：

    1. `type(10 / 2).__name__`
    2. `"4" + "5"`
    3. `"4" * 3`
    4. `"4" + 3`
    5. `isinstance(False, int)`
    6. `0.1 + 0.2 == 0.3`

    ??? note "参考解答"

        1. `'float'`（普通除法 `/` 对两个整数运算始终返回浮点数 `5.0`）；
        2. `'45'`（字符串拼接）；
        3. `'444'`（字符串重复 3 次）；
        4. 触发 `TypeError`（Python 是强类型语言，不会把 `str` 和 `int` 隐式相加）；
        5. `True`（`bool` 是 `int` 的子类）；
        6. `False`（二进制浮点误差使 `0.1 + 0.2` 为 `0.30000000000000004`，比较近似相等应使用 `math.isclose(0.1 + 0.2, 0.3)`）。

??? question "习题 3：区分五个容易混淆的“空或零”值"

    对于 `""`、`"0"`、`0`、`False` 和 `None` 这五个值，写出下面代码运行后的输出，并说明为什么 `"0"` 的 `bool()` 结果与 `0` 不同：

    ```python
    values = ["", "0", 0, False, None]
    for v in values:
        print(repr(v), type(v).__name__, bool(v), v is None)
    ```

    ??? note "参考解答"

        输出：

        ```text
        '' str False False
        '0' str True False
        0 int False False
        False bool False False
        None NoneType False True
        ```

        字符串的真值只看长度是否为零，不解析其中的字符内容。`"0"` 是长度为 1 的非空字符串，因此 `bool("0")` 为 `True`；而数字 `0` 的数值为零，因此 `bool(0)` 为 `False`。此外，五个值中只有最后一个满足 `is None`。

## 参考资料

- [Python 官方文档：Built-in Types](https://docs.python.org/3/library/stdtypes.html)
- [Python 官方文档：Floating-Point Arithmetic: Issues and Limitations](https://docs.python.org/3/tutorial/floatingpoint.html)
- [Python 官方文档：Built-in Functions — `type()`、`isinstance()`、`repr()`](https://docs.python.org/3/library/functions.html)
- [Python 官方文档：Built-in Constants — `None`、`True`、`False`](https://docs.python.org/3/library/constants.html)
