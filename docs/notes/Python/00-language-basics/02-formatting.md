# 字符串格式化与常用方法

本文系统介绍 Python 日常文本处理中的清洗、拆分、前后缀移除、连接替换等常用方法，以及 f-string 格式说明微语言、显示精度与计算精度分离，以及 Python 3.12–3.14 的字符串格式化演进。示例基于 Python 3.14（除明确标明 3.14 特性外，标准语法适用于 Python 3.12+）。

整理一行原始文本通常分为三步：先清洗与划分字段，再转换成合适的类型参与计算，最后在展示阶段按格式排版。过早把数据拼成展示字符串，会让后续的排序、汇总与校验变得困难。

## 清洗、拆分与拼接

下面演示解析一条逗号分隔的商品销售记录，再把结果整理成可读文本：

```python
line = "  机械键盘,399,3  "
clean = line.strip()
parts = clean.split(",")
name = parts[0]
price = int(parts[1])
qty = int(parts[2])

print(parts)
print(f"{name} × {qty} = {price * qty} 元")
```

输出：

```text
['机械键盘', '399', '3']
机械键盘 × 3 = 1197 元
```

### `split()`、`rsplit()`、`partition()` 与 `splitlines()`

不同分隔规则对应不同的切分方法，尤其要注意无参 `split()` 与显式分隔符的行为差异：

```python
print("  Mon   12   OK ".split())     # 按连续空白切分并丢弃首尾空白
print("Mon,,12".split(","))           # 指定分隔符时保留空字段

# 名称本身含逗号，约定最后一个逗号之后是数量
row = "  北京,朝阳仓 , 120  "
warehouse, stock = row.rsplit(",", 1)
print(repr(warehouse), repr(stock))
print(warehouse.strip(), int(stock))

# 解析 key=value 配置行（值本身也可能包含 "="）
key, sep, value = "DSN=host=127.0.0.1;port=5432".partition("=")
print(key, repr(sep), value)
```

输出：

```text
['Mon', '12', 'OK']
['Mon', '', '12']
'  北京,朝阳仓 ' ' 120  '
北京,朝阳仓 120
DSN '=' host=127.0.0.1;port=5432
```

- `rsplit(",", 1)` 从右侧最多切一刀，返回两段结果，配合[解包](05-unpacking.md)可直接绑定到两个变量名。
- `partition(sep)` / `rpartition(sep)` 总是返回 `(前段, 分隔符, 后段)` 三元组；即便目标字符串不含分隔符，也不会触发解包 `ValueError`（此时分隔符与后段为空字符串）。
- 按行切分多行文本优先用 `text.splitlines()`，它能统一处理 `\n`、`\r\n` 等不同平台的换行符。
- 处理带引号、转义逗号或跨行字段的标准 CSV（如 `"成都,东站",12`）时，不要手写 `split(",")`，应直接使用标准库 `csv.reader`。

### 用 `join()` 合并文本

把多个字符串拼成一行时，使用 `分隔符.join(iterable)`。注意 `join()` 要求可迭代对象中的每一项都必须是 `str`，数字需要先转换：

```python
tags = ["Python", "SQL", "Docker"]
print("、".join(tags))

codes = [101, 102, 105]
print(", ".join(str(c) for c in codes))
```

输出：

```text
Python、SQL、Docker
101, 102, 105
```

## 清理空白、移除前后缀与替换

`strip()` 与 `removeprefix()` / `removesuffix()`（Python 3.9+）是新手最容易混用的两组方法：

```python
title = "前缀：前线日志.bak"
print(title.strip("前缀："))           # 按字符集合剥除，误伤了“前”
print(title.removeprefix("前缀："))    # 精确移除完整前缀
print(title.removesuffix(".bak"))     # 精确移除完整后缀
print(title.startswith("前缀："), title.endswith((".bak", ".tmp")))
print(title.replace("前", "旧", 1))   # count=1 仅替换首次出现
print(title)                          # 原字符串保持不变
```

输出：

```text
线日志.bak
前线日志.bak
前缀：前线日志
True True
旧缀：前线日志.bak
前缀：前线日志.bak
```

关键差异在于：

- `strip(chars)` / `lstrip(chars)` / `rstrip(chars)` 把参数当成**字符集合**，从两端连续剥离属于该集合的任意字符，直到遇到集合外的字符才停止；不传参数时默认清理所有空白字符（空格、`\t`、`\n` 等）。
- `removeprefix(prefix)` 与 `removesuffix(suffix)` 只在开头或结尾**完整匹配一次**目标子串时移除它，不会多吃字符。
- 字符串是不可变对象，所有方法都返回新字符串，原变量不会自动更新。

日常查找与校验常用方法速查：

| 方法 | 说明 | 示例与结果 |
| --- | --- | --- |
| `sub in s` | 判断是否包含子串（仅判存在时优先用） | `"err" in "error"` → `True` |
| `s.find(sub)` / `s.rfind(sub)` | 返回首次/末次位置，找不到返回 `-1` | `"ababa".find("ba")` → `1` |
| `s.index(sub)` | 同 `find`，但找不到时抛 `ValueError` | `"abc".index("b")` → `1` |
| `s.count(sub)` | 统计非重叠出现次数 | `"banana".count("an")` → `2` |
| `s.lower()` / `s.casefold()` | 转小写 / 更彻底的跨语言大小写归一化 | `"Straße".casefold()` → `"strasse"` |
| `s.startswith(t)` / `s.endswith(t)` | 判断前后缀，支持传元组一次匹配多项 | `"a.md".endswith((".md", ".txt"))` → `True` |

使用 `find()` 判断是否找到时，必须比较 `!= -1`，不能写成 `if s.find(sub):`（子串位于开头时返回 `0`，为假值；找不到时返回 `-1`，反而为真值）。

## f-string 与格式说明微语言

f-string 在引号前加 `f`（或 `F`），花括号内可以放变量和任意表达式。花括号内部完整结构为 `{表达式!转换标志:格式说明}`，其中 `!转换标志` 和 `:格式说明` 都是可选的。

### 基础插值、调试输出与转义花括号

```python
done, goal = 12, 20
raw_tag = " beta "

print(f"工单 #{7:04d} | 完成 {done:>4d}/{goal}")
print(f"进度 {done / goal:.1%}，剩余 {goal - done}")
print(f"总访问量 {1234567:,}")
print(f"原始标签：{raw_tag!r}")            # !r 等价于 repr()
print(f"{{字面花括号}} {goal=}")           # 3.8+ 调试语法，输出表达式名与值
print(f"{done / goal=:.1%}")              # 调试语法可与格式说明组合
```

输出：

```text
工单 #0007 | 完成   12/20
进度 60.0%，剩余 8
总访问量 1,234,567
原始标签：' beta '
{字面花括号} goal=20
done / goal=60.0%
```

- 转换标志有三种：`!s`（调用 `str()`）、`!r`（调用 `repr()`）、`!a`（调用 `ascii()`）。排查日志中的不可见空格或类型问题时，`{x!r}` 非常实用。
- 需要输出字面量 `{` 或 `}` 时，写成双花括号 `{{` 与 `}}`。

### 格式说明微语言速查

冒号右侧遵循 Python 统一的格式说明微语言（Format Specification Mini-Language）：

```text
[[fill]align][sign][#][0][width][grouping_option][.precision][type]
```

| 语法项 | 常见写法 | 含义 | 示例与结果 |
| --- | --- | --- | --- |
| 对齐与填充 | `<`、`>`、`^`、`*^10` | 左对齐、右对齐、居中（可指定填充字符） | `f"{'OK':*^6}"` → `'**OK**'` |
| 符号控制 | `+`、`-`、` ` | `+` 总是显示正负号；空格在正数前留空 | `f"{3:+d}"` → `'+3'` |
| 宽度与补零 | `8`、`04d` | 最小显示宽度；`0` 表示前导补零（超出不截断） | `f"{42:05d}"` → `'00042'` |
| 分组分隔符 | `,`、`_` | 千分位逗号或下划线分组 | `f"{1000000:_}"` → `'1_000_000'` |
| 精度 / 截断 | `.2f`、`.1%`、`.5` | 浮点数小数位数；对 `str` 表示最大截断长度 | `f"{'abcdef':.4}"` → `'abcd'` |
| 数值类型 | `d`、`f`、`e`、`g`、`%` | 十进制整数、定点小数、科学计数、通用格式、百分数 | `f"{0.256:.1%}"` → `'25.6%'` |
| 进制与前缀 | `b`、`o`、`x`、`X`、`#x` | 二/八/十六进制；`#` 带上 `0b`/`0o`/`0x` 前缀 | `f"{255:#06x}"` → `'0x00ff'` |

格式说明里的宽度和精度本身也可以动态嵌套变量，此外 `datetime` 等实现了 `__format__` 的类型也可以直接在冒号后使用专属格式串：

```python
from datetime import date

width, prec = 10, 2
amount = 1234.5
today = date(2026, 4, 15)

print(f"{amount:>{width},.{prec}f}")
print(f"报告日期：{today:%Y-%m-%d}")
```

输出：

```text
  1,234.50
报告日期：2026-04-15
```

需要注意两处常见边界：

- 对数值而言，宽度是**最小宽度**，不会截断更大的数字（例如 `f"{12345:03d}"` 仍输出 `12345`）。
- 宽度按 **Unicode 码点数**统计，而不是终端等宽列数。中文全角字符在终端通常占两列，但长度按 `1` 计算，因此中英文混排做表格对齐时，单纯依赖 `:<10` 可能在终端里视觉不齐。

### 显示精度与计算精度分离

格式化会生成新的字符串，并按指定位数四舍五入展示。后续继续计算时必须使用原始数值，不能把格式化结果转回浮点数参与二次运算：

```python
ratio = 1 / 3
display = f"{ratio:.2f}"
print(display, type(display).__name__)
print(f"{ratio:.1%}")
print(f"用原值计算：{ratio * 3:.2f}")
print(f"用展示值反算：{float(display) * 3:.2f}")
```

输出：

```text
0.33 str
33.3%
用原值计算：1.00
用展示值反算：0.99
```

## 版本演进与其他格式化方式

### Python 3.12+ 的 f-string 改进（PEP 701）

从 Python 3.12 开始，f-string 解析器完成了语法正规化，解除了早期版本的大多数限制：

- 表达式内可以复用外层相同的引号（不必内外层交替单双引号）；
- 表达式内可以直接写反斜杠（如 `"\n"`）；
- 支持跨多行排版并在表达式内写注释；
- 支持任意层级的 f-string 嵌套。

```python
items = ["alpha", "beta", "gamma"]
report = (
    f"条目列表：\n"
    f"{'\n'.join(f'- {name.upper()}' for name in items)}"
)
print(report)
```

输出：

```text
条目列表：
- ALPHA
- BETA
- GAMMA
```

### Python 3.14 的模板字符串 t-string（PEP 750）

Python 3.14 新增了带前缀 `t` 的模板字符串（Template Strings）。它复用 f-string 的插值语法，但**不会立即拼成普通 `str`**，而是返回一个 `string.templatelib.Template` 对象，把静态文本段与动态插值分开保留，供下游渲染器做 HTML 转义、SQL 参数化或结构化日志处理：

```python
user_input = "<script>alert(1)</script>"
tpl = t"<div>Hello, {user_input}</div>"
print(type(tpl).__name__)
print(tpl.strings)
print([item.value for item in tpl.interpolations])
```

输出：

```text
Template
('<div>Hello, ', '</div>')
['<script>alert(1)</script>']
```

日常普通文本拼接仍使用 f-string；涉及防注入（HTML/SQL/Shell）或延迟渲染的库接口才需要 t-string。

### 何时改用 `str.format()` 或 `%`

- **`str.format()`**：f-string 在代码执行到该行时立即求值，不适合“先定义模板、稍后填值”的场景。模板存放在配置文件、数据库或多语言翻译表时，使用 `template.format(name=..., count=...)` 或 `template.format_map(mapping)`。
- **旧式 `%` 格式化**：新代码一般不再用于普通文本拼接，但在标准库 `logging` 中仍然推荐写 `logger.info("user=%s cost=%.2f", user, cost)`，因为日志级别未开启时可以跳过字符串格式化开销。

## 习题

??? question "习题 1：解析进度记录并格式化输出"

    原始记录为 `"  A-07 , 8 , 10 "`，三列依次是任务编号、已完成数、总数。将其整理为 `A-07 [08/10] 80.0%`：

    - 编号去掉首尾空白；
    - 已完成数和总数至少显示两位，不足补零；
    - 当总数为 `0` 时，百分比位置显示 `"暂无数据"`，不能触发除零错误。

    ??? note "参考解答"

        ```python
        def format_progress(row: str) -> str:
            name, done_raw, total_raw = row.split(",")
            done, total = int(done_raw), int(total_raw)
            ratio = f"{done / total:.1%}" if total else "暂无数据"
            return f"{name.strip()} [{done:02d}/{total:02d}] {ratio}"

        print(format_progress("  A-07 , 8 , 10 "))
        print(format_progress("  B-12 , 0 , 0 "))
        ```

        输出：

        ```text
        A-07 [08/10] 80.0%
        B-12 [00/00] 暂无数据
        ```

        `02d` 表示十进制整数最小宽度为 2、不足左侧补零，遇到三位数（如 `100`）时不会截断。

??? question "习题 2：修复路径清理与含逗号字段的拆分错误"

    以下两行代码存在边界问题，请说明它们在什么输入下会出错，并改写为更稳妥的实现：

    ```python
    filename = "backup_report.bak"
    stem = filename.rstrip(".bak")

    record = "Room 301, North Wing, 45"
    room, seats = record.split(",")
    ```

    ??? note "参考解答"

        1. `rstrip(".bak")` 把 `".bak"` 当成字符集合处理，若文件名主体末尾恰好包含 `a`、`b`、`k`、`.`（例如 `"tab.bak"`），会把主文件名里的字符一并删掉。应改用 `removesuffix(".bak")`；
        2. `record` 中房间名称本身包含逗号，`split(",")` 会拆出 3 段，导致解包到两个变量时抛出 `ValueError: too many values to unpack`。约定最后一个逗号后是座位数时，应改用 `rsplit(",", 1)`：

        ```python
        filename = "tab.bak"
        stem = filename.removesuffix(".bak")

        record = "Room 301, North Wing, 45"
        room, seats = record.rsplit(",", 1)
        print(stem, "|", room.strip(), "|", int(seats))
        ```

        输出：

        ```text
        tab | Room 301, North Wing | 45
        ```

        如果输入是带双引号转义的标准 CSV 行，则应进一步改用 `csv.reader`。

??? question "习题 3：生成对齐的费用明细行"

    给定列表 `items = [("API", 1280.5), ("Storage", 85.0), ("CDN", 10420.75)]`，打印一张按列对齐的文本汇总表：左侧项目名左对齐占 10 字符，右侧金额右对齐占 12 字符，带千分位逗号和两位小数，并在最后一行输出总计（要求基于原始数值求和）。

    ??? note "参考解答"

        ```python
        items = [("API", 1280.5), ("Storage", 85.0), ("CDN", 10420.75)]

        print(f"{'Service':<10}{'Cost':>12}")
        print("-" * 22)
        for name, cost in items:
            print(f"{name:<10}{cost:>12,.2f}")
        print("-" * 22)
        total = sum(cost for _, cost in items)
        print(f"{'Total':<10}{total:>12,.2f}")
        ```

        输出：

        ```text
        Service           Cost
        ----------------------
        API           1,280.50
        Storage          85.00
        CDN          10,420.75
        ----------------------
        Total        11,786.25
        ```

## 参考资料

- [Python 官方文档：Format Specification Mini-Language](https://docs.python.org/3/library/string.html#format-specification-mini-language)
- [Python 官方文档：String Methods](https://docs.python.org/3/library/stdtypes.html#string-methods)
- [Python 官方文档：Formatted string literals](https://docs.python.org/3/reference/lexical_analysis.html#formatted-string-literals)
- [PEP 701 — Syntactic formalization of f-strings](https://peps.python.org/pep-0701/)
- [PEP 750 — Template Strings](https://peps.python.org/pep-0750/)
- [Python 官方文档：`csv` — CSV File Reading and Writing](https://docs.python.org/3/library/csv.html)
