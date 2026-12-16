# 数据类型与类型转换

本文系统介绍 Python 中常见基础类型与容器类型之间的显式转换规则、数值截断与精度边界、信息不可逆丢失、真值与缺失判断以及文本布尔解析方法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

从终端输入、文本文件、CSV 表格或环境变量读入的数据默认都是字符串 `str`。Python 是强类型语言，不会在运算时把字符串自动转成数字，因此导入外部数据时必须显式完成类型转换，并在转换前后校验数据是否符合业务规则。

## 为什么需要显式转换

如果把来自文本记录的 `"12"` 和 `"8"` 直接相加，Python 会执行字符串拼接得到 `"128"`；把字符串 `"12"` 与整数 `8` 直接相加则会抛出 `TypeError`。要做数值统计，必须先逐项转换成目标数值类型：

```python
raw_latencies = ["12", "8", "20"]
total_ms = 0
for text in raw_latencies:
    total_ms += int(text)
print(total_ms)
```

输出：

```text
40
```

Python 只在数值体系内部做少量隐式提升，例如 `int` 与 `float` 运算结果为 `float`（`1 + 2.5` 得 `3.5`），或者 `bool` 参与算术时作为 `int` 的子类被视作 `1` / `0`（`True + 1` 得 `2`）。跨出数值体系的转换全部需要显式调用构造函数。

## 数值转换：`int()`、`float()` 与精确小数

### `int()` 的解析与截断规则

`int()` 可以从数字字符串或其他数值对象构造整数，常用规则如下：

```python
print(int("  42  "))        # 自动忽略首尾空白
print(int("+12"), int("-7"))
print(int("1_000_000"))     # 支持数字下划线分隔符
print(int(3.9), int(-3.9))  # 浮点数向零截断
print(-39 // 10)            # 整除向下取整，与向零截断不同
```

输出：

```text
42
12 -7
1000000
3 -3
-4
```

处理负数时容易混淆几种取整方式：

- `int(x)` 与 `math.trunc(x)` **向零截断**：`int(-3.9)` 为 `-3`；
- `//` 与 `math.floor(x)` **向下取整**（朝负无穷方向）：`-39 // 10` 为 `-4`；
- `math.ceil(x)` **向上取整**（朝正无穷方向）：`math.ceil(-3.1)` 为 `-3`；
- `round(x)` 采用**四舍六入五成双**（银行家舍入）：`round(2.5)` 为 `2`，`round(3.5)` 为 `4`。

`int(text, base)` 还支持指定 2 到 36 之间的进制解析；传入 `base=0` 时，会根据字符串前缀（`0b`、`0o`、`0x`）自动识别进制。反向转成进制文本则使用 `bin()`、`oct()`、`hex()`：

```python
print(int("101", 2))
print(int("ff", 16))
print(int("0x1a", 0))
print(bin(5), oct(493), hex(255))
```

输出：

```text
5
255
26
0b101 0o755 0xff
```

下表总结了 `int()` 常见的边界输入与异常类型：

| 输入场景 | 表达式 | 结果或异常原因 |
| --- | --- | --- |
| 带正号或首尾空白的整数文本 | `int(" +12 ")` | `12` |
| 带下划线的整数文本 | `int("10_000")` | `10000` |
| 写成小数形式的文本 | `int("12.0")` | `ValueError`，整数解析不接受小数点 |
| 空字符串或纯空白 | `int("")` / `int("  ")` | `ValueError`，缺少数字 |
| 非数字或不支持的对象 | `int(None)` | `TypeError`，该对象不支持整数转换 |

如果业务要求输入必须是整数，不要为了绕过 `"12.0"` 报错而把 `int(text)` 改成 `int(float(text))`——那样会让 `"12.9"` 静默截断成 `12`，掩盖数据错误。正确的做法是直接调用 `int(text)`，把转换失败的 `ValueError` 交给[异常处理](13-exceptions.md)模块处理。

> 从 Python 3.11 起，为了防范超大整数十进制转换导致的拒绝服务风险，解释器默认限制 `str` 与 `int` 之间十进制转换的最大位数为 `4300` 位，超出后抛出 `ValueError`。在科学计算等确有需求的场景中，可通过 `sys.set_int_max_str_digits()` 调整上限。

### `float()` 与特殊浮点值

`float()` 接受整数、小数文本、科学计数法文本以及首尾空白，同时支持 IEEE 754 特殊值 `inf`（正无穷）、`-inf`（负无穷）和 `nan`（非数字）：

```python
import math

print(float(" 18.5 "), float("1.5e-3"))
pos_inf = float("inf")
not_a_num = float("nan")
print(pos_inf > 10**100)
print(not_a_num == not_a_num, math.isnan(not_a_num))
```

输出：

```text
18.5 0.0015
True
False True
```

`nan` 与任何值（包括它自身）做 `==` 比较都返回 `False`，判断是否非数字必须使用 `math.isnan()`。

### 浮点精度与精确十进制

二进制浮点数无法精确表示部分十进制小数（例如 `0.1` 和 `0.2`），直接用 `==` 比较计算结果常常得到 `False`：

```python
import math
from decimal import Decimal

print(0.1 + 0.2)
print(0.1 + 0.2 == 0.3)
print(math.isclose(0.1 + 0.2, 0.3))
print(Decimal("0.1") + Decimal("0.2") == Decimal("0.3"))
```

输出：

```text
0.30000000000000004
False
True
True
```

- 测量值、比例等允许微小误差的场景，用 `math.isclose(a, b, rel_tol=..., abs_tol=...)` 按容差比较；当待比较数值接近 `0` 时，默认的相对容差不起作用，需要显式传入 `abs_tol`。
- 金额、单价、税率等要求精确十进制运算的场景，应使用 `decimal.Decimal` 并**传入字符串构造**（不要写 `Decimal(0.1)`，否则会先把二进制浮点误差带进去），或以整数“分”为单位存储和计算。
- 计数、序号等离散数量直接用 `int` 比较即可。

## 文本转换与信息不可逆丢失

### `str()` 与 `repr()`

把非字符串对象拼进展示文案时使用 `str()`（或 f-string）；排查隐藏空格、类型混淆或转义字符时使用 `repr()`，它会输出带引号和转义标记的调试表示：

```python
code = "0012"
count = 12
print("工单号：" + code + "，数量：" + str(count))
print(repr(code), repr(count), repr(" 12 "))
```

输出：

```text
工单号：0012，数量：12
'0012' 12 ' 12 '
```

### 转换前先确认能否丢弃信息

并不是所有看起来像数字的文本都应该转成 `int` 或 `float`。例如 `"0012"` 可能是货架编号、邮编或工单前缀；一旦转成整数，前导零就永久丢失，再调用 `str()` 也无法恢复：

```python
shelf_code = "0012"
as_int = int(shelf_code)
print(shelf_code, as_int, str(as_int))
```

输出：

```text
0012 12 12
```

类似地，把浮点数字符串 `"12.90"` 转成 `float` 后会丢失末尾的零（表示精度信息），转成 `int` 更会丢失小数部分。凡是不参与算术运算的标识符（手机号、身份证号、邮编、编号），应始终保持 `str` 类型。

### `bytes` 与 `str` 不能直接用 `str()` 解码

处理网络响应或二进制文件时，`bytes` 转 `str` 必须调用 `.decode()`，`str` 转 `bytes` 必须调用 `.encode()`。直接调用 `str(raw_bytes)` 只会得到带 `b'...'` 外壳的字面文本：

```python
raw = "数据".encode("utf-8")
print(raw)
print(str(raw))              # 错误：得到 "b'...'" 文本
print(raw.decode("utf-8"))   # 正确：按 UTF-8 解码为字符串
```

输出：

```text
b'\xe6\x95\xb0\xe6\x8d\xae'
b'\xe6\x95\xb0\xe6\x8d\xae'
数据
```

## 布尔转换、零值与缺失值

### 真值测试规则

Python 中任意对象都可以传给 `bool()` 求真值（`if`、`while` 条件也会隐式调用同一套规则）：

```python
samples = [None, False, 0, 0.0, "", " ", "0", "False", [], [0], {}]
for value in samples:
    print(f"{value!r:<8} -> {bool(value)}")
```

输出：

```text
None     -> False
False    -> False
0        -> False
0.0      -> False
''       -> False
' '      -> True
'0'      -> True
'False'  -> True
[]       -> False
[0]      -> True
{}       -> False
```

内置类型中只有以下几类对象为假（falsy）：

- 常量 `None` 和 `False`；
- 数值零：`0`、`0.0`、`0j`、`Decimal("0")`、`Fraction(0, 1)`；
- 空序列和空容器：`""`、`b""`、`()`、`[]`、`{}`、`set()`、`range(0)`。

其余内置对象均为真（truthy）。

### 区分“零”“空白”与“缺失”

业务数据里，“测量值为 `0`”、“未填（空白字符串）”和“缺失（`None`）”含义完全不同：

- 判断文本是否填写：先调用 `text.strip()` 去掉首尾空白，再判断是否为空串；
- 判断字段是否缺失：使用 `value is None` 或 `value is not None`，不要写成 `if value:`——否则合法的数值 `0` 或 `0.0` 会被误判为缺失。

```python
def format_temp(temp: float | None) -> str:
    if temp is None:
        return "未采集"
    return f"{temp:.1f}°C"

print(format_temp(0.0))
print(format_temp(None))
```

输出：

```text
0.0°C
未采集
```

### 从文本安全解析布尔配置

因为字符串的真值只取决于长度，`"False"`、`"0"`、`"no"` 只要长度大于 0，`bool()` 的结果全都是 `True`。从配置文件、环境变量或 CSV 读入布尔开关时，应先清理空白并统一大小写，再通过显式映射表解析：

```python
BOOL_MAP = {
    "true": True,
    "yes": True,
    "1": True,
    "false": False,
    "no": False,
    "0": False,
}

for raw in [" YES ", "false", "0", "", "maybe"]:
    key = raw.strip().lower()
    if not key:
        print(f"{raw!r:<8} -> 未填写")
    elif key in BOOL_MAP:
        print(f"{raw!r:<8} -> {BOOL_MAP[key]}")
    else:
        print(f"{raw!r:<8} -> 非法值")
```

输出：

```text
' YES '  -> True
'false'  -> False
'0'      -> False
''       -> 未填写
'maybe'  -> 非法值
```

这种显式查表把“未填写”和“填写错误”清楚地分开，避免静默落入错误的默认开关。

## 容器之间的常用转换

`list()`、`tuple()`、`set()`、`dict()` 接受可迭代对象构造目标容器，转换时需注意它们各自的元素语义：

```python
print(list("abc"))                        # 字符串按单个字符拆开
print(tuple([1, 2, 3]))
print(set([3, 1, 2, 1]))                  # 去重，但不保证顺序
pairs = [("host", "127.0.0.1"), ("port", 8080)]
cfg = dict(pairs)
print(cfg)
print(list(cfg))                          # 对字典迭代默认只取键
```

输出：

```text
['a', 'b', 'c']
(1, 2, 3)
{1, 2, 3}
{'host': '127.0.0.1', 'port': 8080}
['host', 'port']
```

容易出错的三处细节：

- `list("abc")` 会把字符串拆成 `['a', 'b', 'c']`；如果想把单个字符串包进列表，应写 `["abc"]`。
- `list(d)`、`tuple(d)`、`set(d)` 对字典转换时默认只提取键；需要键值对列表应写 `list(d.items())`，需要值列表应写 `list(d.values())`。
- `set(items)` 去重后会打乱原有顺序；需要去重同时保持首次出现顺序，可使用 `list(dict.fromkeys(items))`（详见[容器常用操作](04-containers.md)）。

## 习题

??? question "习题 1：过滤空白并保留合法零值求平均"

    传感器原始读数列表为 `["0", " 8 ", "", "12", "  "]`。约定空白项代表未采集，`"0"` 代表合法测量值 `0`。编写函数 `average_readings(rows)` 计算有效读数的平均值；当所有项都为空白（或列表为空）时返回 `None`。

    ??? note "参考解答"

        ```python
        def average_readings(rows: list[str]) -> float | None:
            values = []
            for raw in rows:
                if raw.strip():
                    values.append(int(raw))
            return sum(values) / len(values) if values else None

        print(average_readings(["0", " 8 ", "", "12", "  "]))
        print(average_readings([" ", ""]))
        ```

        输出：

        ```text
        6.666666666666667
        None
        ```

        先按 `raw.strip()` 判断是否填写，再转为 `int`，可以确保 `"0"` 保留参与求和与分母计数。如果先转成整数再按 `if value:` 过滤，就会错误地把 `0` 丢弃，把平均值算成 `10.0`。

??? question "习题 2：排查两处隐蔽的类型转换缺陷"

    下面一段解析导入配置的代码在测试时没有报错，但上线后出现了逻辑错误。请指出两处缺陷并说明如何修复：

    ```python
    raw_timeout = "3.8"
    raw_debug = "False"

    timeout_sec = int(float(raw_timeout))
    debug_mode = bool(raw_debug.strip())
    print(timeout_sec, debug_mode)
    ```

    ??? note "参考解答"

        这段代码会输出 `3 True`，两处转换都不符合预期：

        1. `int(float("3.8"))` 把小数向零截断为 `3`，悄悄丢掉了 `0.8` 秒。如果超时字段允许小数，应直接保留为 `float(raw_timeout)`；如果只允许整数秒，则直接写 `int(raw_timeout)`，让 `"3.8"` 抛出 `ValueError` 以尽早暴露非法配置。
        2. `bool("False")` 因为字符串非空而返回 `True`，导致调试模式被意外开启。应改用小写查表映射：

        ```python
        BOOL_MAP = {"true": True, "false": False, "1": True, "0": False}
        debug_mode = BOOL_MAP[raw_debug.strip().lower()]  # -> False
        ```

??? question "习题 3：编写支持默认值的严格布尔解析函数"

    编写函数 `parse_bool(raw: str | None, *, default: bool | None = None) -> bool | None`：

    - 当 `raw` 为 `None` 或仅含空白字符时，返回 `default`；
    - 当清理空白并转小写后为 `"true"`、`"yes"`、`"1"` 时返回 `True`，为 `"false"`、`"no"`、`"0"` 时返回 `False`；
    - 遇到其他字符串时抛出 `ValueError`，并在报错信息中包含原始值的 `repr()`。

    ??? note "参考解答"

        ```python
        _BOOL_VALUES = {
            "true": True,
            "yes": True,
            "1": True,
            "false": False,
            "no": False,
            "0": False,
        }

        def parse_bool(raw: str | None, *, default: bool | None = None) -> bool | None:
            if raw is None or not raw.strip():
                return default
            key = raw.strip().lower()
            if key in _BOOL_VALUES:
                return _BOOL_VALUES[key]
            raise ValueError(f"无法将 {raw!r} 解析为布尔值")

        print(parse_bool(" Yes "))
        print(parse_bool("  ", default=False))
        print(parse_bool(None, default=True))
        ```

        输出：

        ```text
        True
        False
        True
        ```

        在错误提示中使用 `{raw!r}` 可以直观暴露多余空格或不可见字符，便于排查配置问题。

## 参考资料

- [Python 官方文档：Built-in Functions (`int`、`float`、`str`、`bool`)](https://docs.python.org/3/library/functions.html)
- [Python 官方文档：Built-in Types — Truth Value Testing](https://docs.python.org/3/library/stdtypes.html#truth-value-testing)
- [Python 官方文档：Floating-Point Arithmetic: Issues and Limitations](https://docs.python.org/3/tutorial/floatingpoint.html)
- [Python 官方文档：`decimal` — Decimal fixed-point and floating-point arithmetic](https://docs.python.org/3/library/decimal.html)
- [Python 官方文档：Integer string conversion length limitation](https://docs.python.org/3/library/stdtypes.html#integer-string-conversion-length-limitation)
