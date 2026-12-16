# 字符串

本文介绍 Python 字符串（`str`）的字面量写法、Unicode 码点与索引、不可变性、日常高频方法、格式化入门以及与字节串的关系。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 创建字符串与转义

字符串用来表示有序的文本序列，可以用成对的单引号或双引号包住。两者含义完全相同，实际编写时常通过互换外层引号来避免转义内部引号；跨越多行的长文本可以用成对的三引号（`"""..."""` 或 `'''...'''`）：

```python
greeting = 'She said "hello".'
note = """第一行记录
第二行记录"""
print(greeting)
print(note)
```

输出：

```text
She said "hello".
第一行记录
第二行记录
```

在普通字符串中，反斜杠 `\` 用于引出转义字符；加上前缀 `r`（或 `R`）构成**原始字符串**，则会把反斜杠按字面字符保留，适合编写 Windows 路径和正则表达式：

```python
print("第一行\n第二行")
print("列1\t列2")
print("C:\\logs\\2026\\app.log")
print(r"C:\logs\2026\app.log")
```

输出：

```text
第一行
第二行
列1	列2
C:\logs\2026\app.log
C:\logs\2026\app.log
```

常见转义序列如下：

| 转义写法 | 含义 |
| --- | --- |
| `\n` | 换行符 |
| `\t` | 水平制表符 |
| `\\` | 单个反斜杠 |
| `\'` / `\"` | 单引号 / 双引号 |
| `\r` | 回车符 |
| `\uXXXX` | 4 位十六进制表示的 Unicode 字符（如 `\u00a9` 为 `©`） |

原始字符串有一个语法边界：不能以奇数个反斜杠结尾（例如 `r"C:\logs\"` 会触发 `SyntaxError`），因为末尾的反斜杠仍会转义闭合引号。确实需要末尾反斜杠时，可写成 `r"C:\logs" "\\"`。

圆括号内相邻的字符串字面量会自动合并为一个字符串，适合折行书写长文本或 SQL 语句：

```python
message = (
    "连接超时："
    "请检查目标端口是否已启动"
)
print(message)
```

输出：

```text
连接超时：请检查目标端口是否已启动
```

## Unicode 码点、索引与切片

Python 的 `str` 是 **Unicode 码点（code point）** 的序列。`len()` 返回码点数量，而不是字节数，也不一定等于肉眼看到的“字符个数”。部分带组合变音符号的字母或组合表情看起来是一个字形，实际可能由多个码点组成：

```python
word = "杭州西湖"
accented = "e\u0301"       # 字母 e + 组合尖音符
print(word, len(word))
print(accented, len(accented))
```

输出：

```text
杭州西湖 4
é 2
```

### 索引与基础切片

用方括号加整数下标可以取出单个码点：正向索引从左到右从 `0` 开始，负向索引从右到左从 `-1` 开始：

| 字符 | `杭` | `州` | `西` | `湖` |
| --- | --- | --- | --- | --- |
| 正向索引 | `0` | `1` | `2` | `3` |
| 负向索引 | `-4` | `-3` | `-2` | `-1` |

```python
word = "杭州西湖"
print(word[0], word[-1])
print(word[1:3])
print(word[:2], word[2:])
```

输出：

```text
杭 湖
州西
杭州 西湖
```

- 单个索引超出范围（如 `word[4]` 或 `word[-5]`）会抛出 `IndexError`。
- 切片 `word[start:stop]` 采用左闭右开区间，取出从 `start` 到 `stop - 1` 的连续子串；切片越界不会报错，而是自动截断到有效边界。完整的步长与负向切片规则见[切片](../00-language-basics/03-slices.md)。

## 不可变性与字符串拼接

字符串一旦创建就**不可原地修改**。试图执行 `word[0] = "苏"` 会触发 `TypeError`。所有字符串修改方法都不会改动原字符串，而是返回一个新的字符串对象：

```python
code = "v1-beta"
updated = code.replace("beta", "release")
print(code, updated)
print("*" * 6)
print("[" + updated + "]")
```

输出：

```text
v1-beta v1-release
******
[v1-release]
```

`+` 用于拼接两个字符串，`*` 用于将字符串重复指定次数（乘以 `0` 或负数得到空字符串 `""`）。注意 `+` 不会自动转换数字，`"第" + 1` 会报 `TypeError`，应改用 f-string 或先 `str(1)`。

如果在循环里需要拼接成百上千段文本，反复使用 `result += piece` 每次都可能分配新字符串；更稳妥的做法是先把片段放进列表，最后调用 `"".join(pieces)` 一次性合并：

```python
parts = ["2026", "04", "15"]
print("-".join(parts))
```

输出：

```text
2026-04-15
```

## 常用字符串方法

字符串内置了大量处理文本的方法，日常使用可以归为四类。

### 查找与存在性判断

只关心“是否包含”时用 `in` 或 `not in`；需要子串位置时用 `find()` 或 `index()`：

```python
filename = "草稿-春天.txt"
print("春天" in filename)
print(filename.startswith("草稿-"))
print(filename.endswith((".txt", ".md")))
print(filename.find("草稿"), filename.find("冬天"))
```

输出：

```text
True
True
True
0 -1
```

- `startswith()` 和 `endswith()` 都支持传入字符串元组，一次判断多个候选前缀或后缀。
- `find()` 找到时返回起始下标，找不到返回 `-1`；`index()` 的区别在于找不到时抛出 `ValueError`。
- **位置 `0` 是合法下标，但在布尔判断中为假值**。因此检查是否找到必须写 `filename.find("草稿") != -1`，不要写成 `if filename.find("草稿"):`。

### 空白清理与前后缀移除

```python
raw = "  草稿-春天.txt  "
clean = raw.strip()
stem = clean.removeprefix("草稿-").removesuffix(".txt")
print(repr(clean), repr(stem))
print("tab.bak".rstrip(".bak"))
print("tab.bak".removesuffix(".bak"))
```

输出：

```text
'草稿-春天.txt' '春天'
t
tab
```

特别注意 `strip()` / `lstrip()` / `rstrip()` 与 `removeprefix()` / `removesuffix()`（Python 3.9+）的根本区别：

- `strip(chars)` 传入的是**字符集合**，会从两端持续删掉所有属于该集合的字符，直到遇到集合外的字符才停；因此 `"tab.bak".rstrip(".bak")` 在去掉 `.bak` 后还会继续删掉 `"tab"` 末尾的 `b` 和 `a`，只剩下 `"t"`。
- `removeprefix(prefix)` 与 `removesuffix(suffix)` 只在开头或结尾**完整匹配一次**指定子串时将其移除，不匹配则原样返回。清理固定前缀或扩展名应优先使用它们。

### 拆分、连接与替换

```python
line = "  Alice   92  math  "
print(line.split())

csv_row = "Alice,,92"
print(csv_row.split(","))

key, sep, value = "host=127.0.0.1:8000".partition("=")
print(key, value)
```

输出：

```text
['Alice', '92', 'math']
['Alice', '', '92']
host 127.0.0.1:8000
```

- 无参数的 `split()` 按任意连续空白切分，并自动丢弃首尾空白；指定分隔符的 `split(",")` 则严格按每个逗号切分，会保留空字段。
- `partition(sep)` 只按第一次出现的分隔符切成 `(前段, 分隔符, 后段)` 三元组，解析 `key=value` 配置行时比 `split("=", 1)` 更直观，即使字符串不含 `=` 也不会解包失败。
- `splitlines()` 按行拆分多行文本，自动兼容 `\n`、`\r\n` 等换行风格。
- `replace(old, new, count=-1)` 默认替换全部匹配项，传入 `count=1` 可限制只替换一次。

### 大小写转换与内容校验

| 方法 | 作用 | 示例与结果 |
| --- | --- | --- |
| `lower()` / `upper()` | 转为全小写 / 全大写 | `"PyThon".lower()` → `"python"` |
| `casefold()` | 更彻底的大小写归一化，适合不区分大小写比较 | `"Straße".casefold()` → `"strasse"` |
| `title()` | 每个单词首字母大写 | `"hello world".title()` → `"Hello World"` |
| `count(sub)` | 统计非重叠子串出现次数 | `"banana".count("an")` → `2` |
| `isdecimal()` / `isdigit()` | 判断是否为纯数字字符（`isdecimal` 最严格） | `"42".isdecimal()` → `True` |
| `isalpha()` / `isalnum()` | 判断是否为纯字母 / 字母与数字 | `"v2".isalnum()` → `True` |
| `isspace()` | 判断是否非空且全为空白字符 | `" \t\n".isspace()` → `True` |

需要注意 `"²".isdigit()` 返回 `True`，但 `int("²")` 会抛出 `ValueError`；检查能否安全转为十进制整数（不含符号）时，`isdecimal()` 更贴近直觉。

## 格式化与编码简述

### f-string 简介

在字符串前加 `f` 即可把变量与表达式直接嵌入花括号中：

```python
item = "机械键盘"
price = 399
discount = 0.85
print(f"{item} 折后价：{price * discount:.2f} 元")
```

输出：

```text
机械键盘 折后价：339.15 元
```

自 Python 3.12（PEP 701）起，f-string 表达式内部允许复用外层同种引号、直接包含反斜杠，也可以跨行排版与写注释，语法限制大幅减少。完整的格式说明符与对齐语法见[字符串格式化](../00-language-basics/02-formatting.md)。

### 文本 `str` 与字节 `bytes`

程序内部处理文本统一使用 `str`；当文本需要写入磁盘文件或经网络发送时，必须按特定编码（默认推荐 UTF-8）编码成字节序列 `bytes`，读回时再解码：

```python
text = "你好"
raw_bytes = text.encode("utf-8")
print(raw_bytes, len(raw_bytes))
print(raw_bytes.decode("utf-8"))
```

输出：

```text
b'\xe4\xbd\xa0\xe5\xa5\xbd' 6
你好
```

两个汉字在 `str` 中长度为 `2`（2 个码点），按 UTF-8 编码后占 `6` 个字节。明确区分文本与字节可以避免后续读写文件时的乱码问题。

## 习题

??? question "习题 1：安全清理备份文件名"

    编写一段代码，把 `"  report.txt.bak  "` 清理为 `"report.txt"`。要求：

    1. 当输入为 `"bakery.txt"` 时，保持 `"bakery.txt"` 不变；
    2. 当输入为 `"data.bak.bak"` 时，只去掉末尾的一个 `.bak`，得到 `"data.bak"`；
    3. 说明为什么这里不适合用 `replace(".bak", "")` 或 `rstrip(".bak")`。

    ??? note "参考解答"

        ```python
        for raw in ("  report.txt.bak  ", "bakery.txt", "data.bak.bak"):
            clean = raw.strip().removesuffix(".bak")
            print(repr(raw), "->", repr(clean))
        ```

        输出：

        ```text
        '  report.txt.bak  ' -> 'report.txt'
        'bakery.txt' -> 'bakery.txt'
        'data.bak.bak' -> 'data.bak'
        ```

        原因：

        - 必须先 `strip()` 去掉末尾空格，`.bak` 才会位于字符串结尾；
        - `replace(".bak", "")` 会删掉字符串中间的所有 `.bak`，导致 `"data.bak.bak"` 变成 `"data"`；
        - `rstrip(".bak")` 把参数当字符集合处理，会把 `"data.bak.bak"` 末尾连续的 `.`、`b`、`a`、`k` 全部削掉，甚至误伤正常文件名结尾的 `a`、`b`、`k`。

??? question "习题 2：排查 `find()` 判断条件错误"

    下面代码想筛选包含 `"draft"` 的文件名，但遇到 `"draft-plan.md"` 时却漏判了。请找出原因并给出两种正确写法：

    ```python
    name = "draft-plan.md"
    if name.find("draft"):
        print("这是草稿文件")
    ```

    ??? note "参考解答"

        `"draft"` 出现在字符串开头，`name.find("draft")` 返回索引 `0`。`0` 在 `if` 判断中是假值，分支没有执行；更糟糕的是，当 `"draft"` 完全不存在时 `find()` 返回 `-1`，`-1` 反而会被当成真值。

        正确写法：

        ```python
        name = "draft-plan.md"

        # 方式一（推荐）：只判断是否存在时直接用 in
        if "draft" in name:
            print("这是草稿文件")

        # 方式二：确实需要位置信息时显式比较 != -1
        if name.find("draft") != -1:
            print("这是草稿文件")
        ```

??? question "习题 3：规范化逗号分隔记录"

    有一行原始数据 `raw = "  Alice , 92 , Math  "`。用字符串方法将其清理为规范格式 `"alice:92:math"`（全小写、去掉每段首尾空格、用冒号连接）。

    ??? note "参考解答"

        ```python
        raw = "  Alice , 92 , Math  "
        parts = [field.strip().lower() for field in raw.split(",")]
        result = ":".join(parts)
        print(result)
        ```

        也可以写成普通循环：

        ```python
        raw = "  Alice , 92 , Math  "
        parts = []
        for field in raw.split(","):
            parts.append(field.strip().lower())
        print(":".join(parts))
        ```

        输出均为 `alice:92:math`。

## 参考资料

- [Python 官方文档：Text Sequence Type — `str`](https://docs.python.org/3/library/stdtypes.html#text-sequence-type-str)
- [Python 官方文档：String Methods](https://docs.python.org/3/library/stdtypes.html#string-methods)
- [Python 官方文档：Unicode HOWTO](https://docs.python.org/3/howto/unicode.html)
- [PEP 701 — Syntactic formalization of f-strings](https://peps.python.org/pep-0701/)
