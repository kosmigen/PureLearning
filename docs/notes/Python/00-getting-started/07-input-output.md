# 输入与输出

本文介绍 Python 控制台交互的核心入口：`input()` 读取标准输入、`print()` 写入标准输出与标准错误，以及输入清洗、数值转换和基础格式化输出。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 使用 `input()` 读取输入

编写交互式脚本时，不能每次更换数据都去修改源码。`input()` 会暂停程序，等待用户在终端输入一行文字并按回车，然后把这行内容作为字符串返回：

```python
city = input("请输入目的地城市：")
print("已记录目的地：", city)
```

运行时输入 `杭州` 并回车，终端显示如下（第一行末尾的 `杭州` 为用户键入的内容）：

```text
请输入目的地城市：杭州
已记录目的地： 杭州
```

`input([prompt])` 的工作流程固定为三步：

1. 如果传入了提示文字 `prompt`，先将其输出到标准输出（末尾不自动换行）；
2. 从标准输入读取一行内容，直到遇到换行符；
3. 去掉末尾的换行符，把剩余文本作为 `str` 对象返回。

### 空行、空白字符与 `EOFError`

用户输入的情况并不总是规整文本，常见边界有三种：

- **直接按回车**：`input()` 返回空字符串 `""`，长度为 `0`。
- **输入空格或制表符后回车**：空白字符会被原样保留，例如输入两个空格会得到 `"  "`。
- **输入流已经结束**：在终端按下 `Ctrl+D`（macOS / Linux）或 `Ctrl+Z` 再回车（Windows），或者从已读完的文件重定向输入时，`input()` 读不到任何行，会抛出 `EOFError`。这与读到空行不同。

排查输入问题时，直接 `print(text)` 往往看不出首尾空格，使用 `repr()` 能显示引号与转义字符：

```python
raw = "  A-007 \t"
print("原始：", repr(raw))
print("清理：", repr(raw.strip()))
```

输出：

```text
原始： '  A-007 \t'
清理： 'A-007'
```

多数场景下，在读取文本后立刻调用 `.strip()` 可以去掉首尾多余的空格、制表符和换行符，减少后续判断失误。

## 输入的数值转换与边界

`input()` 无论收到什么内容，返回值永远是 `str`。如果用户输入 `12`，程序拿到的是字符串 `"12"`，直接参与减法或乘法比较会产生非预期行为或报错。要做数值计算，必须先显式转换类型：

```python
text = input("请输入订购件数：")
quantity = int(text)
unit_price = 18
print("合计金额：", quantity * unit_price, "元")
```

假设输入 `4`，终端输出：

```text
请输入订购件数：4
合计金额： 72 元
```

需要小数时使用 `float()`。转换函数对输入格式有明确要求：

| 输入字符串 | `int(s)` | `float(s)` | 说明 |
| --- | --- | --- | --- |
| `" 03 "` | `3` | `3.0` | 自动忽略首尾空白；整数会丢弃前导零 |
| `"-12"` | `-12` | `-12.0` | 支持正负号 |
| `"3.5"` | `ValueError` | `3.5` | `int()` 不接受带小数点的字符串 |
| `"十二"` | `ValueError` | `ValueError` | 非阿拉伯数字格式无法直接转换 |
| `""` | `ValueError` | `ValueError` | 空字符串不能转为数字 |

如果用户在需要整数的位置输入了 `"十二"`，程序会在 `int()` 那一行抛出 `ValueError` 并中止运行。捕获这类输入错误并提示重新输入，属于[异常处理](../00-language-basics/13-exceptions.md)的范畴；更多类型转换细节可参阅[类型转换](../00-language-basics/01-conversion.md)。

并非所有看起来像数字的输入都该转成 `int`。商品编号 `"007"`、邮政编码 `"010010"`、手机号和身份证号不需要做加减乘除，转为整数反而会丢失前导零或超出预期语义，应当保留为 `str`。

### 一行读入多个值

当用户在同一行用空格输入多个数据时，可以用 `split()` 拆分后再转换：

```python
line = "19.5 3"
price_text, count_text = line.split()
price = float(price_text)
count = int(count_text)
print(price * count)
```

输出：

```text
58.5
```

若输入的项数与左侧变量个数不匹配，解包会抛出 `ValueError`。

## `print()` 的参数与输出控制

`print()` 负责把对象转为文本并写入输出流，其完整函数签名为：

```python
print(*objects, sep=" ", end="\n", file=None, flush=False)
```

各参数的作用如下：

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `*objects` | 无（0 个或多个） | 待输出的对象；依次调用 `str()` 转为字符串 |
| `sep` | `" "` | 多个对象之间的分隔字符串 |
| `end` | `"\n"` | 整次 `print()` 调用结束时追加的字符串 |
| `file` | `None`（即 `sys.stdout`） | 具备 `write()` 方法的目标流对象 |
| `flush` | `False` | 为 `True` 时立即刷新输出缓冲区 |

### 用 `sep` 和 `end` 控制版式

默认情况下，`print()` 会在每两个参数之间插入一个空格，并在末尾加上换行符。按需修改 `sep` 和 `end`，可以精确控制空格和换行：

```python
print("2026-04-01", "A-007", 3, sep=" | ")
print("合计", end=" ")
print(24, "元", sep="")
print()
print("打印完成")
```

输出：

```text
2026-04-01 | A-007 | 3
合计 24元

打印完成
```

第二行把 `end` 设为 `" "`，第三次 `print()` 便接着在同一行继续输出。不传任何参数的 `print()` 只输出一个换行符，常用于插入空行。

### 标准输出、标准错误与缓冲区刷新

`print()` 默认写入 `sys.stdout`（标准输出）。编写命令行工具时，正常结果应写到 `sys.stdout`，警告或错误信息应通过 `file=sys.stderr` 写到标准错误流，这样用户在终端用 `>` 重定向结果到文件时，错误提示不会被混进数据文件里：

```python
import sys

print("status=ok, rows=128")
print("警告：跳过 2 条缺失字段的记录", file=sys.stderr)
```

当 `end` 不是换行符（例如同行打印进度），或标准输出被重定向到管道、日志文件时，输出可能会暂留在缓冲区里，不会立刻出现在屏幕上。此时传入 `flush=True` 可以强制立即输出：

```python
print("正在加载配置...", end="", flush=True)
print("完成")
```

输出：

```text
正在加载配置...完成
```

## 格式化输出入门

只靠 `print()` 的多个位置参数与 `sep`，在混排文字、变量和小数位数时会显得繁琐。Python 推荐优先使用 **f-string**（格式化字符串字面量）拼装输出文本：

```python
code = "A-007"
count = 3
unit_price = 8.5
total = count * unit_price

print(f"{code} × {count} = {total:.2f} 元")
print(f"{count=}, {total=}")
```

输出：

```text
A-007 × 3 = 25.50 元
count=3, total=25.5
```

- `{total:.2f}` 表示按保留两位小数的浮点数格式化；
- `{count=}` 会同时输出表达式名与值（字符串类型还会附带引号），非常适合快速排查变量状态。

更多对齐、千分位、进制与日期格式化语法，可参阅[字符串格式化](../00-language-basics/02-formatting.md)。

## 输入、计算与展示分层

把脚本的交互过程明确拆成**读取与检查输入 → 转换与计算 → 格式化输出**三步，逻辑会更清楚，排查问题也有固定顺序：

```python
raw_code = "  A-007 "
raw_count = " 03 "

# 1. 清洗并核对原始输入
code = raw_code.strip()
print("原始输入：", repr(raw_code), repr(raw_count))

# 2. 类型转换与计算
count = int(raw_count)
unit_price = 8
total = count * unit_price

# 3. 展示结果
print(f"商品 {code}，数量 {count} 件，单价 {unit_price} 元，合计 {total} 元")
```

输出：

```text
原始输入： '  A-007 ' ' 03 '
商品 A-007，数量 3 件，单价 8 元，合计 24 元
```

出现结果不对时，按顺序逐层定位：

1. 原始文本是否符合预期（用 `repr()` 检查首尾空格或空字符串）；
2. 转换规则是否匹配（整数、小数或保留文本）；
3. 数值计算正确后，再调整 `sep`、`end` 或 f-string 格式。

## 习题

??? question "习题 1：格式化打印收银明细"

    编写一段代码，从输入依次读取商品编号和件数（单价固定为 8 元），打印形如 `A-007 × 3 = 24元` 的结果。要求：

    - 编号中的前导零与字母原样保留，并去掉首尾误敲的空格；
    - 乘号两侧各有一个空格，数字与 `元` 之间没有多余空格。

    ??? note "参考解答"

        分别用 `print()` 参数与 f-string 两种方式实现：

        ```python
        code = input("编号：").strip()
        count = int(input("件数："))

        # 方式一：通过 sep="" 自行控制空格位置
        print(code, " × ", count, " = ", count * 8, "元", sep="")

        # 方式二：使用 f-string（更直观）
        print(f"{code} × {count} = {count * 8}元")
        ```

        依次输入 `  A-007 ` 和 `3`，两种方式均输出：

        ```text
        A-007 × 3 = 24元
        ```

        编号保留为 `str` 并先调用 `.strip()`，件数转为 `int` 后参与乘法计算。

??? question "习题 2：预测 `print()` 的输出布局"

    不运行代码，写出下面程序的精确输出（注意空格与空行）：

    ```python
    print("A", "B", sep="-", end="/")
    print("C", "D")
    print()
    print("E", end="")
    print("F")
    ```

    ??? note "参考解答"

        输出为三行（中间第二行为空行）：

        ```text
        A-B/C D

        EF
        ```

        解析：

        - 第一句用 `-` 连接 `A` 和 `B`，末尾不换行而是输出 `/`；
        - 第二句紧跟在 `/` 后，用默认空格连接 `C` 和 `D`，末尾换行；
        - 第三句空 `print()` 输出一个空行；
        - 第四句用 `end=""` 取消换行，因此第五句的 `F` 紧接在 `E` 后。

??? question "习题 3：读取单行记录并计算单价"

    假设用户输入一行包含总价和数量的数据，例如 ` 59.8  4 `（首尾和中间可能有多个空格）。编写程序读取该行，计算单价并保留两位小数输出，形如 `单价：14.95 元`。

    ??? note "参考解答"

        ```python
        line = input("请输入总价和数量（空格分隔）：")
        total_text, count_text = line.split()
        unit_price = float(total_text) / int(count_text)
        print(f"单价：{unit_price:.2f} 元")
        ```

        无参数的 `split()` 会自动忽略首尾空白并将中间连续空格视为单个分隔符，因此对 `" 59.8  4 "` 拆分后直接得到 `["59.8", "4"]`，最终输出 `单价：14.95 元`。

## 参考资料

- [Python 官方文档：Built-in Functions — `input()`](https://docs.python.org/3/library/functions.html#input)
- [Python 官方文档：Built-in Functions — `print()`](https://docs.python.org/3/library/functions.html#print)
- [Python 官方教程：Input and Output](https://docs.python.org/3/tutorial/inputoutput.html)
- [Python 官方文档：`sys` — Standard streams (`stdin`, `stdout`, `stderr`)](https://docs.python.org/3/library/sys.html#sys.stdin)
