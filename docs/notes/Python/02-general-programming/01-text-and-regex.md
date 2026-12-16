# 文本处理与正则表达式

本文介绍 Python 处理文本与模式匹配的标准库工具，涵盖 Unicode 规范化、`str.translate` 批量清洗、`string` 与 `textwrap` 排版、`re` 正则引擎机制及防回溯写法，以及 `difflib` 文本差异与近似匹配。示例基于 Python 3.14（占有量词与原子组要求 Python 3.11+，无效转义警告自 Python 3.12 起生效）。

处理外部文本之前，通常要先明确哪些字符差异可以忽略，再决定采用普通字符串方法还是正则表达式。一般建议保留原始输入，将规范化后的字符串单独用于比较和索引。

先看一个常见现象：下面两条输入在屏幕上看起来都是 `"Café-07"`，但第一条中的 `"é"` 是单个预组字符 `U+00E9`，第二条则是基础字母 `"e"` 加组合重音符 `U+0301`。我们希望按名字提取字段，同时严格要求末尾是两位 ASCII 数字：

```python
import re
import unicodedata

for raw in ["Café-07", "Cafe\u0301-07", "Café-7", "Café-07x"]:
    name = unicodedata.normalize("NFC", raw)
    m = re.fullmatch(r"(?P<label>.+)-(?P<id>[0-9]{2})", name)
    print(len(raw), m.groupdict() if m else "格式不符")
```

输出：

```text
7 {'label': 'Café', 'id': '07'}
8 {'label': 'Café', 'id': '07'}
6 格式不符
8 格式不符
```

前两条原始长度分别是 7 和 8，经过 `NFC` 规范化后统一成了相同的字符序列。`fullmatch` 要求整段字符串完全符合规则，少一位或多一个字符都会失败；使用 `[0-9]` 而不是 `\d` 则明确排除了全角数字等非 ASCII 数字字符。

## Unicode 规范化与文本清洗 { #unicode }

### 标准等价、兼容等价与 `unicodedata.normalize`

在 Unicode 标准中，视觉上完全一致或语义等价的文本可能对应不同的码位序列。直接对未规范化的字符串做 `==` 判等、字典查找或写入数据库唯一约束，往往会导致漏匹配或重复数据。

常见的等价性差异分为两类：

1. **标准等价（Canonical Equivalence）**：同一字符既有单个预组码位（如 `"é"` 对应 `U+00E9`），也可以由基础字符加零宽组合音标构成（`"e"` `U+0065` + `"\u0301"`）。两者显示效果相同，但长度、字节编码与哈希值都不一样。
2. **兼容等价（Compatibility Equivalence）**：全角字母数字与空格（如 `"Ｐｙｔｈｏｎ　３．１４"`）、排版连字 `"ﬁ"`（`U+FB01`，对应 `f` + `i`）、上标 `"²"` 或罗马数字 `"Ⅳ"`，在语义上对应普通字符，但码位不同。

`unicodedata.normalize(form, unistr)` 提供四种规范化形式：

| 形式 | 全称 | 处理方式 | 常见用途 |
| :--- | :--- | :--- | :--- |
| `NFC` | Canonical Composition | 先按标准等价分解，再合并为预组字符 | 通用文本存储、跨平台文件名对比、Web 数据交换（W3C 推荐） |
| `NFD` | Canonical Decomposition | 按标准等价拆分为基础字符与组合音标 | 剥离西文重音符号、与偏 NFD 形式的文件系统交互 |
| `NFKC` | Compatibility Composition | 按兼容等价分解（全角转半角、展开连字）后再合并 | 搜索分词、表单输入清洗、用户名防仿冒比对 |
| `NFKD` | Compatibility Decomposition | 按兼容等价完全分解，不重新合并 | 同时归一化兼容变体并剔除重音符号 |

> macOS 文件系统对含重音字符的文件名常使用接近 `NFD` 的分解形式，而 Linux、Windows 与浏览器上传通常采用 `NFC`。比较跨平台路径或校重前，应先统一做 `NFC` 规范化；面向账号、昵称等需防范同形字或全角混入的场景，则先用 `NFKC` 再配合 `.casefold()`（比 `.lower()` 更彻底，例如会把德语 `"ß"` 展开为 `"ss"`）。

如果业务需要保留标识符的原貌（例如区分支票金额中的上标或数学符号），使用 `NFKC` 前需确认是否允许折叠兼容字符。下面演示标准等价合并、兼容清洗、大小写折叠与重音剥离：

```python
import unicodedata

# 1. 标准等价：预组字符 vs 组合字符
cafe_c = "Caf\u00e9"       # 长度 4
cafe_d = "Cafe\u0301"      # 长度 5
print("原始相等:", cafe_c == cafe_d, "长度:", len(cafe_c), len(cafe_d))
print("NFC 后相等:", unicodedata.normalize("NFC", cafe_c) == unicodedata.normalize("NFC", cafe_d))

# 2. 兼容等价：全角、连字与上标归一化
dirty = "Ｐｙｔｈｏｎ　３．１４ — ﬁnal²"
print("NFKC:", unicodedata.normalize("NFKC", dirty))

# 3. 大小写无关比较：casefold() 比 lower() 覆盖更多语言规则
print("lower:", "Straße".lower(), "| casefold:", "Straße".casefold())


# 4. 利用 NFD + combining() 剥离拉丁字母重音符号
def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


print("去重音:", strip_accents("Café naïve résumé"))
```

输出：

```text
原始相等: False 长度: 4 5
NFC 后相等: True
NFKC: Python 3.14 — final2
lower: straße | casefold: strasse
去重音: Cafe naive resume
```

需要过滤不可见格式字符（如零宽空格 `\u200b`、字节序标记 `\ufeff`）时，也可以结合 `unicodedata.category(ch)` 判断字符类别是否属于 `"Cf"`（Format）或 `"Cc"`（Control）。

### 单趟批量映射清洗：`str.translate` 与 `str.maketrans`

需要同时替换多种标点并剔除若干控制字符时，连续链式调用十几次 `.replace()` 会反复扫描并创建多个中间字符串。内置的 `str.translate(table)` 按码位映射表做单趟 `O(n)` 扫描，只需分配一次结果字符串。

`str.maketrans` 支持两种常用构造方式：

- `str.maketrans(x, y[, z])`：`x` 与 `y` 必须等长，`x[i]` 映射为 `y[i]`；可选的第三个字符串 `z` 中的每个字符都会被删除（映射为 `None`）。
- `str.maketrans(mapping_dict)`：键为单字符（或整数码位），值可以是单字符、任意长度字符串（一对多展开）或 `None`（删除该字符）。

```python
# 1. 三参数形式：中文标点转英文标点，同时删除 BOM、零宽空格和制表/回车符
punct_table = str.maketrans(
    "，。！？；：（）【】",
    ",.!?;:()[]",
    "\u200b\ufeff\t\r",
)
raw_log = "\ufeff你好，世界！\t这是一条【测试】消息\u200b。\r"
print(raw_log.translate(punct_table))

# 2. 字典形式：一对多展开与删除控制字节同时完成
escape_html = str.maketrans({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "\x00": None,
})
print("a < b & c > 0\x00".translate(escape_html))
```

输出：

```text
你好,世界!这是一条[测试]消息.
a &lt; b &amp; c &gt; 0
```

### `string` 常量与安全模板 `string.Template`

做字符白名单过滤、生成随机字符池或剥离 ASCII 标点时，直接引用标准库 `string` 模块的常量比手写字母表更不易遗漏：

| 常量 | 含义 | 内容概览 |
| :--- | :--- | :--- |
| `string.ascii_lowercase` | 小写 ASCII 字母 | `'abcdefghijklmnopqrstuvwxyz'` |
| `string.ascii_uppercase` | 大写 ASCII 字母 | `'ABCDEFGHIJKLMNOPQRSTUVWXYZ'` |
| `string.ascii_letters` | 全部 ASCII 字母 | `ascii_lowercase + ascii_uppercase` |
| `string.digits` | ASCII 十进制数字 | `'0123456789'` |
| `string.hexdigits` | 十六进制字符 | `'0123456789abcdefABCDEF'` |
| `string.octdigits` | 八进制字符 | `'01234567'` |
| `string.punctuation` | 32 个 ASCII 标点 | `` '!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~' `` |
| `string.whitespace` | ASCII 空白字符 | `' \t\n\r\x0b\x0c'` |
| `string.printable` | 可打印 ASCII 字符集合 | 数字 + 字母 + 标点 + 空白符 |

当模板字符串来自外部配置或用户输入（例如业务侧编辑的通知文案）时，不要对其直接调用 `str.format(...)`。`str.format` 支持属性访问与索引，恶意输入如 `"{user.__class__.__init__.__globals__}"` 可能泄露内部对象属性。此时应改用 `string.Template`：它仅支持 `$var` / `${var}` 纯键替换（用 `$$` 表示字面美元符号），不执行属性查找；调用 `safe_substitute()` 在缺少变量时还会保留原占位符而不是抛出 `KeyError`。在 Python 3.14+ 中，如果是代码内嵌模板且需要自定义转义规则，也可以结合 PEP 750 的模板字符串（`t"..."`）实现安全渲染。

```python
import string

allowed_slug_chars = frozenset(string.ascii_lowercase + string.digits + "-_")
strip_punct = str.maketrans("", "", string.punctuation)

print("Hello, World! #2026".translate(strip_punct))
print("合法 slug:", set("user_01-prod").issubset(allowed_slug_chars))

tpl = string.Template("告警通知：服务 ${service} 当前延迟 ${latency_ms}ms（预算上限 $$0.05/千次）")
print(tpl.safe_substitute(service="order-api", latency_ms=128))
```

输出：

```text
Hello World 2026
合法 slug: True
告警通知：服务 order-api 当前延迟 128ms（预算上限 $0.05/千次）
```

### 多行文本排版：`textwrap`

编写命令行帮助信息、函数内嵌 SQL 模板或生成控制台摘要时，标准库 `textwrap` 提供了四个常用函数：

- `textwrap.dedent(text)`：移除所有非空行的最长公共前导空白，避免函数内的多行三引号字符串被迫顶格书写。
- `textwrap.indent(text, prefix, predicate=None)`：为每一行添加前缀（默认仅作用于非空白行，可通过 `predicate` 自定义条件）。
- `textwrap.wrap(text, width=70)` / `textwrap.fill(text, width=70)`：按最大列宽折行，`wrap` 返回行列表，`fill` 返回用 `\n` 拼接的字符串。
- `textwrap.shorten(text, width, placeholder="...")`：先将连续空白折叠为单个空格，再在不超过 `width` 的前提下按词边界截断并附加省略标记。

```python
import textwrap


def build_sql() -> str:
    return textwrap.dedent("""
        SELECT id, email, created_at
        FROM accounts
        WHERE status = 'ACTIVE'
          AND login_count >= 5;
    """).strip()


sql = build_sql()
print(textwrap.indent(sql, prefix="  | "))

article = "Python   标准库提供了\n\n非常丰富的   文本处理组件与正则表达式支持。"
print("摘要:", textwrap.shorten(article, width=28, placeholder="..."))

paragraph = "Readability counts. Simple is better than complex. Flat is better than nested."
print(textwrap.fill(paragraph, width=32))
```

输出：

```text
  | SELECT id, email, created_at
  | FROM accounts
  | WHERE status = 'ACTIVE'
  |   AND login_count >= 5;
摘要: Python 标准库提供了 非常丰富的...
Readability counts. Simple is
better than complex. Flat is
better than nested.
```

## 正则表达式核心机制与语法 { #re }

遇到固定分隔符切分或简单前后缀判断时，优先使用 `str.split`、`str.partition`、`startswith` 与 `endswith`，可读性和性能都更好。只有需要表达复杂字符模式、变长边界或结构化提取时，再使用标准库 `re`。

### NFA 回溯引擎的工作方式

常见的正则引擎主要分为两类：

- **DFA（确定性有限自动机，如 Google `re2`、Rust `regex`）**：由输入文本驱动，每个字符只扫描一次，最坏时间复杂度稳定为 `O(n)`，不会出现指数级卡顿；代价是不支持反向引用（`\1`）和任意环视。
- **回溯型 NFA（非确定性有限自动机，Python `re`、PCRE、Java、JavaScript 采用）**：由正则模式驱动。遇到量词（`+`、`*`）或分支（`|`）产生多种匹配可能时，引擎会在栈上压入回溯点，先沿一条路径尝试；若后续匹配失败，就弹出最近的回溯点，吐出已消耗的字符并换另一条路径重试，直到匹配成功或穷尽所有分支。

```mermaid
flowchart LR
    Start["扫描文本 'abbc'"] --> MatchA["匹配字面量 'a'"]
    MatchA --> QuantB["贪婪量词 'b+' 匹配 'bb'（压入回溯点）"]
    QuantB --> CheckNext{"检查模式末尾 'b'"}
    CheckNext -- "剩余 'c'，匹配失败" --> Backtrack["回溯并吐出一个 'b'"]
    Backtrack --> Retry["第二个 'b' 匹配模式末尾 'b'"]
    Retry --> Done["返回 Match('abb')"]
```

理解“压栈试探、受阻回退”的执行模型，是排查正则性能问题与规避严重回溯的基础。

### 原始字符串、预编译与 `re.escape`

在 Python 中编写正则模式时，有三项基本习惯可以避免多数低级错误：

1. **使用原始字符串 `r"..."`**：普通字符串会先经过 Python 词法转义再交给正则引擎。例如普通字符串 `"\b"` 是 ASCII 退格控制符（`0x08`），而 `r"\b"` 才保留两个字符 `\` 与 `b`，由 `re` 识别为单词边界。此外，自 Python 3.12 起，普通字符串中出现 `"\d"`、`"\s"` 等无效转义序列会触发 `SyntaxWarning`（后续版本计划升级为 `SyntaxError`）。
2. **高频正则用 `re.compile()` 预编译**：虽然模块级函数（如 `re.search`）内部有容量为 512 的缓存（`re._MAXCACHE`），在热点循环中直接调用仍会重复计算缓存键并查表。提前编译为 `re.Pattern` 对象不仅可以在模块导入期暴露语法错误（Python 3.13+ 新增 `re.PatternError` 作为 `re.error` 的首选别名），还能利用 `pattern.search(text, pos=start, endpos=end)` 在不产生切片副本的情况下扫描大字符串的局部区间。
3. **拼接动态用户输入必须调用 `re.escape()`**：外部关键词若包含 `+`、`()`、`[]`、`.*` 等元字符，直接拼入模式会导致误匹配或抛出 `re.PatternError`。`re.escape()` 会为所有正则特殊字符补全反斜杠转义。

```python
import re

# 1. 普通字符串 "\b" 是退格符，r"\b" 才是单词边界
print("普通字符串 \\b 匹配:", re.search("\bcat\b", "a cat here"))
print("原始字符串 r'\\b' 匹配:", re.search(r"\bcat\b", "a cat here").group())

# 2. 预编译 + pos/endpos 零拷贝局部扫描
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
source = "let total_price = unit_cost * quantity;"
m = TOKEN_RE.search(source, pos=4, endpos=16)
print("局部匹配:", m.group(), m.span())

# 3. 安全转义动态查询词
user_keyword = "price (USD 19.99) [VIP+]"
safe_re = re.compile(rf"Item:\s+{re.escape(user_keyword)}")
print("转义匹配:", bool(safe_re.search("Order -> Item: price (USD 19.99) [VIP+] confirmed")))
```

输出：

```text
普通字符串 \b 匹配: None
原始字符串 r'\b' 匹配: cat
局部匹配: total_price (4, 15)
转义匹配: True
```

### 字符类、边界锚点与编译标志

| 语法 | 匹配语义 | 易忽略的细节 |
| :--- | :--- | :--- |
| `.` | 除 `\n` 外的任意单字符 | 加上 `re.DOTALL`（`re.S`）后包含 `\n` |
| `\d` / `\D` | 数字 / 非数字字符 | Python 3 默认按 Unicode 匹配，`\d` 会匹配全角 `"１２３"` 及其他语种数字；纯 ASCII 数字请写 `[0-9]` 或加 `re.ASCII` |
| `\w` / `\W` | 单词字符 / 非单词字符 | 默认包含中文、日文等所有 Unicode 字母数字及 `_`；仅限英文标识符请用 `re.ASCII` 或 `[A-Za-z0-9_]` |
| `\s` / `\S` | 空白字符 / 非空白字符 | 默认包含空格、`\t\n\r\f\v` 及不间断空格 `\u00a0`、全角空格 `\u3000` |
| `^` / `$` | 字符串开头 / 结尾（或末尾 `\n` 之前） | 开启 `re.MULTILINE` 后匹配每行起止；默认模式下 `r"^\d+$"` 会匹配 `"123\n"` |
| `\A` / `\Z`（`\z`） | 绝对字符串开头 / 绝对字符串结尾 | 不受 `re.MULTILINE` 影响，也不放行末尾 `\n`；Python 3.14 新增 `\z` 作为 `\Z` 的同义写法 |
| `\b` / `\B` | 单词边界（`\w` 与 `\W` 交界） / 非单词边界 | 零宽位置锚点，不消耗字符；注意下划线 `_` 属于 `\w`，`"id_123"` 中 `_` 与 `1` 之间不是 `\b` |

常用编译标志可通过按位或 `|` 组合（如 `re.IGNORECASE | re.MULTILINE`），也可以在模式内部局部启用（如 `(?i:...)`）：

- `re.IGNORECASE`（`re.I`）：忽略大小写。
- `re.MULTILINE`（`re.M`）：让 `^` 和 `$` 匹配每一行的行首和行尾。
- `re.DOTALL`（`re.S`）：让 `.` 匹配包括 `\n` 在内的所有字符。
- `re.ASCII`（`re.A`）：限制 `\w`、`\b`、`\d`、`\s` 仅作用于 ASCII 范围。
- `re.VERBOSE`（`re.X`）：允许将长正则拆成多行并附带 `#` 注释，模式中未转义的空白符会被忽略（需要匹配字面空格时写 `\ ` 或 `[ ]`，字面井号写 `\#`）。

下面演示 `\d` 的 Unicode 默认行为与 `re.VERBOSE` 编写语义化版本号（SemVer 2.0）解析器：

```python
import re

fullwidth = "１２３４５"
print("默认 \\d:", bool(re.fullmatch(r"\d+", fullwidth)))
print("re.ASCII \\d:", bool(re.fullmatch(r"\d+", fullwidth, re.ASCII)))

SEMVER_RE = re.compile(
    r"""
    \A
    (?P<major>0|[1-9][0-9]*) \.
    (?P<minor>0|[1-9][0-9]*) \.
    (?P<patch>0|[1-9][0-9]*)
    (?: - (?P<prerelease>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*) )?   # 可选预发布标签
    (?: \+ (?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*) )?       # 可选构建元数据
    \Z
    """,
    re.VERBOSE,
)

ver = SEMVER_RE.match("3.14.2-rc.1+build.88")
print(ver.groupdict())
```

输出：

```text
默认 \d: True
re.ASCII \d: False
{'major': '3', 'minor': '14', 'patch': '2', 'prerelease': 'rc.1', 'build': 'build.88'}
```

### 贪婪、懒惰与占有量词 / 原子组（防御 ReDoS）

Python 3.11 起，`re` 模块完整支持占有量词（Possessive Quantifiers）和原子组（Atomic Groups），与传统的贪婪、懒惰量词共同构成四种匹配策略：

| 模式类型 | 语法 | 吞吐方式 | 回溯行为 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| 贪婪（Greedy） | `*`, `+`, `?`, `{m,n}` | 优先匹配尽可能多 | 后续受阻时逐字符回退 | 吞吐至最后一个分隔符 |
| 懒惰（Lazy） | `*?`, `+?`, `??`, `{m,n}?` | 优先匹配尽可能少 | 后续受阻时逐字符向右扩张 | 提取成对定界符内的最短片段 |
| 占有（Possessive，3.11+） | `*+`, `++`, `?+`, `{m,n}+` | 一次性匹配尽可能多 | 不保留回溯点，后续失败立刻终止 | 消除无效回溯、加速失败判定、防御 ReDoS |
| 原子组（Atomic Group，3.11+） | `(?>...)` | 组内独立匹配并锁定 | 离开组后不再回退重选组内分支 | 锁定已确定的前缀或分支 |

当正则中存在嵌套歧义量词（如 `r"^(a+)+b$"`、`r"^([a-z]+)*@..."`）且输入末尾无法匹配时，NFA 引擎会穷举所有拆分方式。面对 `"a" * 25 + "!"`，`r"^(a+)+b$"` 的回溯路径可达 `2**24`（16,777,216）条；长度再增加十几个字符就会导致单个请求卡死数分钟，即正则表达式拒绝服务（ReDoS）。

降低回溯风险的关键做法：

- 避免对同一字符集套用嵌套重复量词（如 `(a+)+`、`(.*a)+`）；
- 提取引号或标签内容时，优先用“排除型字符集 + 占有量词”（如 `r'"([^"]*+)"'`、`r"<span>[^<]*+</span>"`），替代宽泛的 `.*?`；
- 当某段已匹配字符不可能归属后续模式时（如数字后紧跟冒号 `r"\d++:"`），改用占有量词 `++`、`*+` 或原子组 `(?>...)`，将最坏复杂度压回线性 `O(n)`；
- 对不可信外部输入（邮箱、URL、检索词），进入正则匹配前先限制最大长度。

```python
import re
import time

# 1. 贪婪 vs 懒惰 vs 排除字符集占有量词
html = "<span>First</span><span>Second</span>"
print("贪婪:", re.findall(r"<span>.*</span>", html))
print("懒惰:", re.findall(r"<span>.*?</span>", html))
print("占有:", re.findall(r"<span>[^<]*+</span>", html))

# 2. 对比嵌套量词回溯与 Python 3.11+ 占有量词/原子组的耗时
vulnerable_re = re.compile(r"^(a+)+b$")
atomic_re = re.compile(r"^(?>(a+))+b$")
possessive_re = re.compile(r"^(a++)+b$")

payload_short = "a" * 21 + "!"
t0 = time.perf_counter_ns()
vulnerable_re.match(payload_short)
slow_ms = (time.perf_counter_ns() - t0) / 1_000_000

# 即便输入扩大到 50,000 字符，占有量词与原子组依然在毫秒内判定失败
payload_huge = "a" * 50_000 + "!"
t1 = time.perf_counter_ns()
atomic_re.match(payload_huge)
possessive_re.match(payload_huge)
fast_ms = (time.perf_counter_ns() - t1) / 1_000_000

print(f"回溯模式(21 字符): {slow_ms:.2f} ms | 原子组+占有量词(50,000 字符): {fast_ms:.3f} ms")
```

输出（耗时因机器略有波动）：

```text
贪婪: ['<span>First</span><span>Second</span>']
懒惰: ['<span>First</span>', '<span>Second</span>']
占有: ['<span>First</span>', '<span>Second</span>']
回溯模式(21 字符): 43.10 ms | 原子组+占有量词(50,000 字符): 0.023 ms
```

## 分组提取、匹配方法与零宽断言 { #_3 }

### 捕获组、非捕获组与反向引用

圆括号既用于限定子表达式的作用范围，也用于提取子串，常见有四种写法：

- **编号捕获组 `(...)`**：按左括号出现顺序从 `1` 开始编号；`match.group(0)` 始终表示整个正则匹配到的完整子串。
- **命名捕获组 `(?P<name>...)`**：通过 `match.group("name")` 或 `match.groupdict()` 按名称取值，增删其他分组时不会导致下游索引错位。
- **非捕获组 `(?:...)`**：仅做语法分组，不分配编号也不保存捕获结果，可减少内存开销并避免影响 `findall` 和 `split` 的输出格式。
- **模式内反向引用 `\1` 或 `(?P=name)`**：要求当前位置匹配与前面某组完全相同的实际文本，常用于配对同种引号或检查重复单词。

```python
import re

# 1. 命名捕获组 + 非捕获组解析访问日志
ACCESS_LOG_RE = re.compile(
    r"(?P<ip>\d{1,3}(?:\.\d{1,3}){3})\s+"
    r"\[(?P<ts>[^\]]++)\]\s+"
    r'"(?P<method>GET|POST|PUT|DELETE)\s+(?P<path>\S++)\s+HTTP/[12]\.[01]"\s+'
    r"(?P<status>[1-5]\d{2})"
)
line = '10.24.8.15 [26/Nov/2026:21:30:05 +0800] "POST /api/v2/orders HTTP/1.1" 201'
print(ACCESS_LOG_RE.fullmatch(line).groupdict())

# 2. 命名反向引用：匹配同种引号闭合
QUOTED_RE = re.compile(r"(?P<quote>['\"])(?P<value>.*?)(?P=quote)")
print("引号值:", QUOTED_RE.search("title='It\"s fine' and tag=\"ok\"").group("value"))

# 3. 命名反向引用：检测相邻重复词
DUP_WORD_RE = re.compile(r"\b(?P<word>[A-Za-z]+)\s+(?P=word)\b", re.IGNORECASE)
print("重复词:", DUP_WORD_RE.search("This is is a subtle typo.").group(0))
```

输出：

```text
{'ip': '10.24.8.15', 'ts': '26/Nov/2026:21:30:05 +0800', 'method': 'POST', 'path': '/api/v2/orders', 'status': '201'}
引号值: It"s fine
重复词: is is
```

### `search`、`match`、`fullmatch`、`findall` 与 `finditer`

五个常用匹配方法的边界和返回值各有侧重：

| 方法 | 匹配范围 | 返回类型 | 典型场景 |
| :--- | :--- | :--- | :--- |
| `search(text)` | 扫描全文，返回首次命中 | `Match \| None` | 判断是否包含目标模式或提取第一处 |
| `match(text)` | 仅从下标 `0` 开始匹配，不限制结尾 | `Match \| None` | 词法分析器前缀匹配；不要用于整串格式校验 |
| `fullmatch(text)` | 要求整个字符串从头到尾完全匹配 | `Match \| None` | 校验完整字段格式 |
| `findall(text)` | 一次性找出全部不重叠匹配并构造列表 | `list[str]` 或 `list[tuple]` | 小文本简单提取；返回值结构随捕获组个数变化 |
| `finditer(text)` | 惰性迭代产出每个 `Match` 对象 | `Iterator[Match]` | 大文本批量提取首选，占用 `O(1)` 额外内存，接口统一 |

使用 `match` 与 `findall` 时有两处容易出错的行为：

- `re.match(r"[0-9]+", "12345hack")` 会返回成功匹配 `"12345"`，因为 `match` 只锚定开头不管末尾；校验整串必须使用 `fullmatch`（或配合 `\A...\Z`）。
- `re.findall()` 在正则含 0 个捕获组时返回 `list[str]`（完整匹配）；含 1 个捕获组时**只返回该组的内容**，丢失组外部分；含 2 个及以上捕获组时返回 `list[tuple[str, ...]]`。如果仅需分组优先级，改用非捕获组 `(?:...)`；若要同时拿到字段名与位置信息，直接使用 `finditer`。

```python
import re

digits_re = re.compile(r"[0-9]+")
print("match('12345hack'):", bool(digits_re.match("12345hack")))
print("fullmatch('12345hack'):", bool(digits_re.fullmatch("12345hack")))

files = "cover.png, banner.jpg, readme.md, icon.svg"
print("带捕获组的 findall:", re.findall(r"\w+\.(png|jpg)", files))
print("非捕获组的 findall:", re.findall(r"\w+\.(?:png|jpg)", files))

# finditer 统一产出 Match 对象，可取命名字段和起止位置
matches = [
    (m.group("name"), m.group("ext"), m.span())
    for m in re.finditer(r"(?P<name>\w+)\.(?P<ext>png|jpg|svg)", files)
]
print("finditer:", matches)
```

输出：

```text
match('12345hack'): True
fullmatch('12345hack'): False
带捕获组的 findall: ['png', 'jpg']
非捕获组的 findall: ['cover.png', 'banner.jpg']
finditer: [('cover', 'png', (0, 9)), ('banner', 'jpg', (11, 21)), ('icon', 'svg', (34, 42))]
```

### 替换与切分：`re.sub`、`re.subn` 与 `re.split`

`re.sub(pattern, repl, string, count=0)` 支持字符串模板和回调函数两种替换方式（`re.subn` 返回 `(new_string, count)` 二元组）：

- **字符串模板**：用 `\g<name>` 或 `\g<1>` 引用捕获组。相比简写 `\1`，`\g<1>` 在后面紧跟数字字面量时不会产生歧义（例如想在组 1 后拼接 `"0"`，写 `r"\10"` 会被解析为第 10 组并报错，而 `r"\g<1>0"` 语义明确）。
- **回调函数 `repl(match: re.Match) -> str`**：每次命中调用一次，可基于捕获值做大小写变换、单位换算或查表替换。

`re.split(pattern, string)` 默认丢弃分隔符；如果在分隔符外加上捕获括号（如 `r"\s*([+\-*/()])\s*"`），切分出的分隔符本身也会保留在结果列表中，很适合编写轻量级表达式分词器。

```python
import re

# 1. 模板替换：\g<name> 重排日期格式
date_re = re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})")
print(date_re.sub(r"\g<d>/\g<m>/\g<y>", "Release: 2026-11-26"))

# 2. 回调替换 + subn：snake_case 转 lowerCamelCase 并统计次数
snake_re = re.compile(r"_([a-z])")
camel, count = snake_re.subn(lambda m: m.group(1).upper(), "max_retry_timeout_ms")
print(camel, count)

# 3. 回调替换：容量单位换算为字节
size_re = re.compile(r"(?P<num>\d+)\s*(?P<unit>KB|MB)")
unit_scale = {"KB": 1024, "MB": 1024 * 1024}


def to_bytes(m: re.Match[str]) -> str:
    return f"{int(m.group('num')) * unit_scale[m.group('unit')]} B"


print(size_re.sub(to_bytes, "Buffer=8KB, MaxUpload=2MB"))

# 4. re.split 保留分隔符实现算式分词
tokens = [tok for tok in re.split(r"\s*([+\-*/()])\s*", "12 + (34 * 5) - 6") if tok]
print(tokens)
```

输出：

```text
Release: 26/11/2026
maxRetryTimeoutMs 3
Buffer=8192 B, MaxUpload=2097152 B
['12', '+', '(', '34', '*', '5', ')', '-', '6']
```

### 零宽断言（Lookaround）

零宽断言只检查当前位置左侧或右侧的上下文条件，自身长度为 0，不消耗字符，也不会进入 `match.group(0)`。在同一个位置连续叠加多个前瞻断言，可以实现无序的逻辑与条件检查。

| 断言类别 | 语法 | 语义 | 标准库 `re` 宽度限制 |
| :--- | :--- | :--- | :--- |
| 正向前瞻（Positive Lookahead） | `(?=...)` | 右侧必须匹配 `...` | 支持变长表达式 |
| 负向前瞻（Negative Lookahead） | `(?!...)` | 右侧不能匹配 `...` | 支持变长表达式 |
| 正向后顾（Positive Lookbehind） | `(?<=...)` | 左侧必须紧接匹配 `...` | 必须为固定长度（如 `(?<=USD )` 合法，`(?<=\d+)` 会报错） |
| 负向后顾（Negative Lookbehind） | `(?<!...)` | 左侧不能紧接匹配 `...` | 必须为固定长度 |

如果业务确实需要变长后顾（如 `(?<=\d+)`），标准库 `re` 会抛出 `re.PatternError`，可改用第三方 `regex` 库或重构模式（例如改用捕获组提取）。下面展示零宽断言的三个常见用法：

```python
import re

# 1. 在同一位置叠加多个正向前瞻校验密码复杂度（8~32 位可打印非空白 ASCII）
PASSWORD_RE = re.compile(
    r"""
    \A
    (?=.*[A-Z])          # 至少包含一个大写字母
    (?=.*[a-z])          # 至少包含一个小写字母
    (?=.*[0-9])          # 至少包含一个数字
    (?=.*[!@#%^&*_+-])   # 至少包含一个指定符号
    [\x21-\x7e]{8,32}    # 实际消耗并校验总长度与字符范围
    \Z
    """,
    re.VERBOSE,
)
print("密码校验:", bool(PASSWORD_RE.fullmatch("Secur3_Pass!")), bool(PASSWORD_RE.fullmatch("alllowercase123!")))

# 2. 纯位置替换：为整数添加千分位逗号
THOUSAND_SEP_RE = re.compile(r"(?<=\d)(?=(?:\d{3})+(?!\d))")
print(THOUSAND_SEP_RE.sub(",", "Total: 1234567890 bytes (port 8080)"))

# 3. 前后环视：提取紧跟在 ¥ 后且后面不跟数字或 % 的金额数字
PRICE_RE = re.compile(r"(?<=¥)\d+(?:\.\d{1,2})?(?!\d|%)")
print("金额:", PRICE_RE.findall("原价 ¥199.50，折扣 15%，折后实付 ¥169.58"))
```

输出：

```text
密码校验: True False
Total: 1,234,567,890 bytes (port 8,080)
金额: ['199.50', '169.58']
```

## 文本差异比较与近似匹配 { #difflib }

### 生成统一补丁：`difflib.unified_diff`

`difflib.unified_diff(a, b, fromfile='', tofile='', lineterm='\n', n=3)` 接收两个行序列，惰性产出 Git 风格的 Unified Diff 行迭代器：

- `---` 与 `+++` 标记前后文件名；
- `@@ -start1,count1 +start2,count2 @@` 标记差异块在旧、新序列中的行范围；
- 前缀 `' '` 表示保留的上下文行（数量由 `n` 控制），`'-'` 表示删除行，`'+'` 表示新增行。

如果传入的是 `text.splitlines()`（每行末尾不含 `\n`），必须显式指定 `lineterm=""`。否则默认的 `lineterm='\n'` 会给头部控制行附带换行而内容行没有换行，用 `"\n".join(...)` 拼接后会产生多余空行。

```python
import difflib

old_cfg = [
    "host = 127.0.0.1",
    "port = 8000",
    "workers = 2",
    "debug = true",
]
new_cfg = [
    "host = 0.0.0.0",
    "port = 8000",
    "workers = 4",
    "debug = false",
    "timeout = 30",
]

patch = "\n".join(
    difflib.unified_diff(
        old_cfg,
        new_cfg,
        fromfile="config.dev.toml",
        tofile="config.prod.toml",
        n=1,
        lineterm="",
    )
)
print(patch)
```

输出：

```text
--- config.dev.toml
+++ config.prod.toml
@@ -1,4 +1,5 @@
-host = 127.0.0.1
+host = 0.0.0.0
 port = 8000
-workers = 2
-debug = true
+workers = 4
+debug = false
+timeout = 30
```

### 序列相似度与拼写建议：`SequenceMatcher` 与 `get_close_matches`

`difflib.SequenceMatcher(isjunk=None, a='', b='')` 基于改进的 Ratcliff/Obershelp 算法递归寻找最长连续匹配子序列：

- `ratio()` 计算相似度 `2.0 * M / T`（`M` 为匹配字符数，`T` 为两序列总长度），范围 `[0.0, 1.0]`，一般大于 `0.6` 表示较接近。在大词库中筛选时，可先调用开销更低的 `real_quick_ratio()` 或 `quick_ratio()` 计算上界提前过滤。
- `get_opcodes()` 返回 `(tag, i1, i2, j1, j2)` 五元组列表，`tag` 取 `'equal'`、`'replace'`、`'delete'` 或 `'insert'`，适合实现行内差异高亮。
- `difflib.get_close_matches(word, possibilities, n=3, cutoff=0.6)` 在内部组合了上界剪枝和 `ratio()` 排序，可直接为 CLI 工具或配置校验提供拼写建议。

> 字符相似度只衡量表面编辑接近度，不能用来判断两个名称是否指向同一业务实体（例如 `"user_id_1"` 与 `"user_id_2"` 相似度很高，却代表不同记录）。

```python
import difflib

# 1. SequenceMatcher 相似度与字符级编辑指令
sm = difflib.SequenceMatcher(None, "python3.13", "python3.14-rc1")
print("ratio:", sm.ratio())
print("opcodes:", sm.get_opcodes())

# 2. CLI 子命令拼写纠错提示
VALID_COMMANDS = ["build", "serve", "deploy", "doctor", "check", "clean"]


def suggest_command(user_cmd: str) -> str:
    if user_cmd in VALID_COMMANDS:
        return f"Executing '{user_cmd}'..."
    candidates = difflib.get_close_matches(user_cmd, VALID_COMMANDS, n=2, cutoff=0.6)
    if candidates:
        hint = ", ".join(f"'{c}'" for c in candidates)
        return f"Unknown command '{user_cmd}'. Did you mean {hint}?"
    return f"Unknown command '{user_cmd}'."


print(suggest_command("deplyo"))
print(suggest_command("sreve"))
```

输出：

```text
ratio: 0.75
opcodes: [('equal', 0, 9, 0, 9), ('replace', 9, 10, 9, 14)]
Unknown command 'deplyo'. Did you mean 'deploy'?
Unknown command 'sreve'. Did you mean 'serve'?
```

## 习题

??? question "习题 1：实现多语言脏文本归一化与 URL Slug 生成器"

    编写函数 `slugify_identifier(raw_title: str, max_len: int = 40) -> str`，按顺序完成以下清洗：

    1. 使用 `unicodedata` 将全角字母/数字与连字（如 `"ﬁ"`）归一化为标准半角字符，并剥离西文拉丁字母上的组合重音（如 `"Café"` 变为 `"Cafe"`）；
    2. 使用 `str.translate` 删除零宽字符（`"\u200b"`、`"\u200c"`、`"\u200d"`、`"\ufeff"`），并执行 `casefold()`；
    3. 使用预编译正则将连续的非 ASCII 小写字母数字字符替换为单个连字符 `"-"`，去掉首尾多余的 `"-"`；
    4. 若结果超过 `max_len`，截断至不超过 `max_len` 且确保末尾不残留孤立的 `"-"`。

    ??? note "参考解答"

        使用 `NFKD` 可以一次完成兼容字符展开和重音分解，随后过滤 `unicodedata.combining(ch)` 去掉音标。再通过 `str.translate` 删除零宽字符，并用占有量词 `[^a-z0-9]++` 压缩分隔符。

        ```python
        import re
        import unicodedata

        _ZERO_WIDTH_TABLE = str.maketrans("", "", "\u200b\u200c\u200d\ufeff")
        _NON_ALNUM_RE = re.compile(r"[^a-z0-9]++")


        def slugify_identifier(raw_title: str, max_len: int = 40) -> str:
            decomposed = unicodedata.normalize("NFKD", raw_title)
            no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
            lowered = no_accents.translate(_ZERO_WIDTH_TABLE).casefold()
            slug = _NON_ALNUM_RE.sub("-", lowered).strip("-")
            if len(slug) > max_len:
                slug = slug[:max_len].rstrip("-")
            return slug


        dirty_title = "\ufeff  Ｐｙｔｈｏｎ　３．１４：Café & ﬁnal\u200b 指南！  "
        print(slugify_identifier(dirty_title))
        print(slugify_identifier("A---Very---Long---Article---Title---2026", max_len=20))
        ```

        输出：

        ```text
        python-3-14-cafe-final
        a-very-long-article
        ```

??? question "习题 2：用 `re.VERBOSE`、命名分组与零宽环视实现日志脱敏"

    编写函数 `mask_sensitive_log(log_text: str) -> str`，在单次预编译正则扫描中完成两类脱敏：

    1. **11 位中国大陆手机号**：匹配前后都不紧邻 ASCII 数字的 `1[3-9][0-9]{9}`（避免误伤 18 位订单号或长数字串，同时能识别紧邻中文或下划线的手机号），保留前 3 位与后 4 位，中间替换为 `****`；
    2. **电子邮箱**：匹配 `local@domain`，通过 `re.sub` 回调动态脱敏用户名 `local`——当 `len(local) <= 2` 时保留首字符加 `***`（如 `hi@io.dev` → `h***@io.dev`），否则保留首尾各 1 字符中间替换为 `***`（如 `alice@kosmigen.com` → `a***e@kosmigen.com`），域名不变。

    ??? note "参考解答"

        手机号边界不宜使用 `\b`，因为下划线 `_` 属于 `\w`，在 `"order_13812345678"` 中会漏匹配。使用纯数字环视 `(?<![0-9])` 和 `(?![0-9])` 既能避开长数字流水号，也能匹配中文或下划线旁的手机号。两个分支合并在一个 `re.VERBOSE` 模式中并交由回调函数分发，只需单趟扫描文本。

        ```python
        import re

        _SENSITIVE_RE = re.compile(
            r"""
            (?<![0-9])
            (?P<phone_prefix>1[3-9][0-9]) [0-9]{4} (?P<phone_suffix>[0-9]{4})
            (?![0-9])
            |
            (?P<email_user>[A-Za-z0-9._%+-]++) @ (?P<email_domain>[A-Za-z0-9-]++(?:\.[A-Za-z0-9-]++)++)
            """,
            re.VERBOSE,
        )


        def _mask_match(m: re.Match[str]) -> str:
            if m.group("phone_prefix") is not None:
                return f"{m.group('phone_prefix')}****{m.group('phone_suffix')}"
            user = m.group("email_user")
            domain = m.group("email_domain")
            masked = f"{user[0]}***" if len(user) <= 2 else f"{user[0]}***{user[-1]}"
            return f"{masked}@{domain}"


        def mask_sensitive_log(log_text: str) -> str:
            return _SENSITIVE_RE.sub(_mask_match, log_text)


        raw = "用户手机:13812345678, 订单号:139000011112222333, 邮箱:alice@kosmigen.com 与 hi@io.dev"
        print(mask_sensitive_log(raw))
        ```

        输出：

        ```text
        用户手机:138****5678, 订单号:139000011112222333, 邮箱:a***e@kosmigen.com 与 h***@io.dev
        ```

??? question "习题 3：配置键拼写诊断与变更补丁生成"

    编写函数 `audit_config_changes(old_lines: list[str], new_lines: list[str], valid_keys: set[str]) -> tuple[list[str], str]`：

    1. 有效配置行格式为 `key = value`（忽略空行和 `#` 开头的注释行），检查 `new_lines` 中的每个 `key` 是否存在于 `valid_keys`；
    2. 对未知键调用 `difflib.get_close_matches(key, sorted(valid_keys), n=1, cutoff=0.6)`：找到候选则生成 `f"Invalid key '{key}', did you mean '{match}'?"`，否则生成 `f"Invalid key '{key}'"`；
    3. 使用 `difflib.unified_diff`（`fromfile="before.conf"`、`tofile="after.conf"`、`n=1`、`lineterm=""`）生成变更补丁，返回 `(warnings, diff_patch)`。

    ??? note "参考解答"

        向 `get_close_matches` 传入排序后的 `sorted(valid_keys)` 可保证存在并列相似度时结果稳定可复现。

        ```python
        import difflib
        import re

        _KV_LINE_RE = re.compile(r"^\s*(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=")


        def audit_config_changes(
            old_lines: list[str],
            new_lines: list[str],
            valid_keys: set[str],
        ) -> tuple[list[str], str]:
            warnings: list[str] = []
            sorted_valid = sorted(valid_keys)

            for line in new_lines:
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                m = _KV_LINE_RE.match(stripped)
                if not m:
                    continue
                key = m.group("key")
                if key not in valid_keys:
                    close = difflib.get_close_matches(key, sorted_valid, n=1, cutoff=0.6)
                    if close:
                        warnings.append(f"Invalid key '{key}', did you mean '{close[0]}'?")
                    else:
                        warnings.append(f"Invalid key '{key}'")

            diff_patch = "\n".join(
                difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile="before.conf",
                    tofile="after.conf",
                    n=1,
                    lineterm="",
                )
            )
            return warnings, diff_patch


        schema = {"host", "port", "max_connections", "read_timeout"}
        before = ["# Server config", "host = 127.0.0.1", "port = 8080"]
        after = ["# Server config", "host = 0.0.0.0", "port = 8080", "max_conections = 500", "foobar = 1"]

        warns, patch = audit_config_changes(before, after, schema)
        print("告警:", warns)
        print(patch)
        ```

        输出：

        ```text
        告警: ["Invalid key 'max_conections', did you mean 'max_connections'?", "Invalid key 'foobar'"]
        --- before.conf
        +++ after.conf
        @@ -1,3 +1,5 @@
         # Server config
        -host = 127.0.0.1
        +host = 0.0.0.0
         port = 8080
        +max_conections = 500
        +foobar = 1
        ```

## 参考资料

- [unicodedata — Unicode Database](https://docs.python.org/3/library/unicodedata.html)
- [string — Common string operations](https://docs.python.org/3/library/string.html)
- [textwrap — Text wrapping and filling](https://docs.python.org/3/library/textwrap.html)
- [re — Regular expression operations](https://docs.python.org/3/library/re.html)
- [Regular Expression HOWTO](https://docs.python.org/3/howto/regex.html)
- [difflib — Helpers for computing deltas](https://docs.python.org/3/library/difflib.html)
