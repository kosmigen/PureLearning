# 内置类型与容器

选择数据类型时需要同时考虑值的比较与精度规则、是否保留顺序与重复项、以及后续如何修改。本文系统梳理 Python 的数值、文本与字节、序列、映射、集合以及切片和解包机制。示例基于 Python 3.14（除 PEP 750 `t-string` 为 Python 3.14 新增外，其余特性适用于 Python 3.12+）。

## 数值、布尔与空值

### 任意精度整数（`int`）

Python 3 统一了整数类型，不再区分定长 `int` 与长整型 `long`。CPython 中的 `int` 底层使用变长数组结构 `PyLongObject`（按 `2**30` 进制分块存储），只要内存充足就不会发生静默算术溢出。

> 为防范超大整数与十进制字符串互转的 `O(n^2)` 复杂度攻击（CVE-2020-10735），Python 3.11+ 默认将 `int(str)` 与 `str(int)` 的十进制位数上限设为 **4300 位**，需要突破时可调用 `sys.set_int_max_str_digits()` 调整；该限制不影响二进制/十六进制转换或纯数值计算。

整数支持多进制字面量（`0b` 二进制、`0o` 八进制、`0x` 十六进制）及对应转换函数 `bin()`、`oct()`、`hex()`；也支持使用单下划线 `_` 分组（PEP 515），编译器在词法阶段会忽略它（不能连续写 `__`，也不能放在首尾）：

```python
huge_num = 2 ** 256
million = 1_000_000
perm_mask = 0o755
rgba_color = 0xFF_80_00_FF
flag_bits = 0b1101_0110

print("2**256 二进制位数:", huge_num.bit_length())
print(million, perm_mask, hex(255), bin(5))
print(int("0xFF_80", 16) == 0xFF80, rgba_color == 0xFF8000FF, flag_bits)
```

输出：

```text
2**256 二进制位数: 257
1000000 493 0xff 0b101
True True 214
```

### 双精度浮点数（`float`）与 `math.isclose`

Python 的 `float` 映射为 C 双精度浮点数（`double`），遵循 **IEEE 754 binary64** 标准（1 位符号位、11 位指数位、52 位尾数位，约 15–17 位十进制有效数字）。

十进制小数 `0.1` 的分母含有质因数 `5`，在二进制下是无限循环小数，截断到 52 位尾数后必然带入微小舍入误差，因此 `0.1 + 0.2` 并不严格等于 `0.3`。比较浮点数应使用 `math.isclose()`（PEP 485），根据场景指定相对容差 `rel_tol`（默认 `1e-9`）和绝对容差 `abs_tol`（比较接近 `0.0` 的数时必须显式提供 `abs_tol`）。

此外，IEEE 754 规定 `nan`（非数字）与任何值（包括自身）比较 `==` 都返回 `False`，检查特殊浮点值应使用 `math.isnan()` 和 `math.isinf()`：

```python
import math

print("0.1 + 0.2 =", repr(0.1 + 0.2), "等于 0.3:", 0.1 + 0.2 == 0.3)
print("isclose:", math.isclose(0.1 + 0.2, 0.3))
print("近零比较:", math.isclose(1e-10, 2e-10, abs_tol=1e-9))

pos_inf = float("inf")
nan_val = float("nan")
print("isinf:", math.isinf(pos_inf), "nan == nan:", nan_val == nan_val, "isnan:", math.isnan(nan_val))
```

输出：

```text
0.1 + 0.2 = 0.30000000000000004 等于 0.3: False
isclose: True
近零比较: True
isinf: True nan == nan: False isnan: True
```

### `Decimal`、`Fraction` 与复数

当场景不能接受二进制浮点误差（如金融结算、税务计费）或需要精确分数/复数运算时，标准库提供了对应数值类型：

| 类型 | 底层表示 | 特点 | 适用场景与注意事项 |
| :--- | :--- | :--- | :--- |
| `float` | IEEE 754 64 位二进制浮点 | 硬件指令直接计算，速度最快 | 科学计算、图形学、机器学习 |
| `decimal.Decimal` | 十进制浮点（可配精度与舍入模式） | 与十进制手算一致，无 `0.1 + 0.2` 误差 | 金融与账务；**应从字符串或整数构造**（`Decimal("0.1")`），不要传 `float` |
| `fractions.Fraction` | 约分后的整数对 `(numerator, denominator)` | 精确表示有理数（如 `1/3`），无截断 | 比例与分数代数运算 |
| `complex` | 两个双精度浮点 `(real, imag)`，后缀 `j`/`J` | 原生支持复数算术及 `cmath` | 信号处理、傅里叶变换 |

`Decimal` 默认使用银行家舍入 `ROUND_HALF_EVEN`（四舍六入五成双）；若业务要求常见四舍五入，在 `.quantize()` 中显式传入 `ROUND_HALF_UP`：

```python
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

print("Decimal 加法:", Decimal("0.1") + Decimal("0.2"))
price = Decimal("19.995").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
print("四舍五入到分:", price)

print("分数加法:", Fraction(1, 3) + Fraction(1, 6))

z = 3 + 4j
print("复数:", z.real, z.imag, abs(z), z.conjugate())
```

输出：

```text
Decimal 加法: 0.3
四舍五入到分: 20.00
分数加法: 1/2
复数: 3.0 4.0 5.0 (3-4j)
```

### 布尔类型（`bool`）与空值 `None`

由于历史兼容原因，`bool` 是 `int` 的直接子类（`issubclass(bool, int)` 为 `True`），全局只有 `True`（值等同 `1`）和 `False`（值等同 `0`）两个单例。这一继承关系既支持用 `sum(s >= 60 for s in scores)` 统计满足条件的数量，也会在字典键和集合元素中引发跨类型键合并：

```python
scores = [55, 72, 88, 91, 49]
print("及格人数:", sum(s >= 60 for s in scores))

prices = {1: "整数", True: "布尔值", 1.0: "浮点数"}
print("字典内容:", len(prices), prices)
print("值相等与哈希相等:", 1 == True == 1.0, hash(1) == hash(True) == hash(1.0))
print("加类型标签区分:", len({("id", 1), ("enabled", True)}))
```

输出：

```text
及格人数: 3
字典内容: 1 {1: '浮点数'}
值相等与哈希相等: True True
加类型标签区分: 2
```

上例中 `1`、`True`、`1.0` 两两相等且哈希值相同，字典保留第一次插入的键对象 `1`，并用后两次写入的值覆盖原值。若键来自不同的编号体系，应把类别一并编入复合键（例如元组 `("id", 1)`）中加以区分。

**空值 `None`** 是 `types.NoneType` 的唯一单例，用于表示缺失值、默认占位或无显式返回值函数的默认返回结果。`None` 不支持算术或大小比较，判空始终写 `x is None` 或 `x is not None`。

## 文本、字节与字符串模板

### `str`、`bytes` 与编码边界

Python 3 严格区分文本与原始字节，不在两者间做隐式转换：

- **`str`**：由 Unicode 码点（`U+0000`–`U+10FFFF`）组成的不可变序列。内置函数 `ord(ch)` 返回码点整数，`chr(code)` 还原为字符。CPython 采用 PEP 393 弹性字符串表示，按字符串中的最大码点选用每字符 1 字节（Latin-1）、2 字节（UCS-2）或 4 字节（UCS-4）的定宽存储，因此下标访问 `s[i]` 与 `len(s)` 都是 `O(1)`。
- **`bytes`**：由 `0`–`255` 整数组成的不可变原始字节序列，用于文件与网络 I/O。

常见实践是在程序边界完成解码与编码：读入外部字节时尽快 `bytes.decode("utf-8")` 转为 `str`，内部全程处理 `str`，写出外部 I/O 时再 `str.encode("utf-8")` 转为 `bytes`。注意不要对 UTF-8 字节流按任意位置直接切片解码，因为多字节字符可能被切开；处理分块传输流时应使用增量解码器保留解码状态。

```python
text = "Python 编程 🚀"
raw_bytes = text.encode("utf-8")

print("字符数:", len(text), "火箭码点:", hex(ord("🚀")), chr(0x1F680))
print("UTF-8 字节数:", len(raw_bytes))     # 7 ASCII + 2*3 汉字 + 1 空格 + 4 Emoji = 18
print("解码还原:", raw_bytes.decode("utf-8"))
```

输出：

```text
字符数: 11 火箭码点: 0x1f680 🚀
UTF-8 字节数: 18
解码还原: Python 编程 🚀
```

### `str` 不可变性与常用方法

`str` 是不可变对象，所有文本处理方法都返回新字符串。在循环中大量拼接字符串时，不要反复执行 `s += piece`（最坏可能退化为 `O(n^2)`），而应先将片段放进列表，再调用一次 `"".join(pieces)`——它会预先计算总长度并一次分配内存，时间复杂度为 `O(n)`。

常用字符串方法与注意点如下：

| 方法 | 行为与注意事项 |
| :--- | :--- |
| `sep.join(iterable)` | 以 `sep` 连接全部 `str` 元素；非字符串需先转换 |
| `s.split(sep=None, maxsplit=-1)` | 省略 `sep` 时按任意连续空白切分并忽略首尾空白；显式传 `sep=" "` 时严格按单个空格切分，连续分隔符会产生空串 `""` |
| `s.partition(sep)` / `rpartition(sep)` | 按首个或末个 `sep` 拆成固定三元组 `(head, sep, tail)`；找不到时返回 `(s, "", "")`，解包不会报 `ValueError` |
| `s.strip([chars])` | 剔除首尾属于 `chars` **字符集合**的任意字符，而不是按完整子串剔除 |
| `s.removeprefix(p)` / `removesuffix(s)` | Python 3.9+ 新增，按完整前缀/后缀子串精确剥离，替代容易误删的 `lstrip` / `rstrip` |
| `s.replace(old, new, count=-1)` | 替换子串，可用 `count` 限制最大替换次数 |

```python
print("  a   b\tc\n ".split())
print("a,,b".split(","))
print("localhost:8080".partition(":"))

# lstrip 接收的是字符集 {'t','e','s','_'}，会误删 toast 开头的 't'
print("lstrip 误删:", "test_toast.py".lstrip("test_"))
print("精确去前后缀:", "test_toast.py".removeprefix("test_").removesuffix(".py"))

# 原始字符串 r"..." 不转义反斜杠，常用于正则与 Windows 路径
win_path = r"C:\new_folder\test\node.exe"
print("原始字符串:", win_path)
```

输出：

```text
['a', 'b', 'c']
['a', '', 'b']
('localhost', ':', '8080')
lstrip 误删: oast.py
精确去前后缀: toast
原始字符串: C:\new_folder\test\node.exe
```

### `bytes`、`bytearray` 与 `memoryview`

处理二进制报文、文件缓冲或加密数据时，常会配合使用以下三种类型：

- **`bytes`**（不可变字节序列）：单下标访问 `b[0]` 返回 `0`–`255` 之间的 **`int`**，切片 `b[0:1]` 才返回长度为 1 的 `bytes`。
- **`bytearray`**（可变字节数组）：支持原地修改（`ba[0] = 0x41`）、`.append(int)`、`.extend(bytes)`，适合增量组装二进制缓冲。
- **`memoryview`**（零拷贝内存视图）：基于缓冲区协议（Buffer Protocol）。对 `bytes` 或 `bytearray` 直接切片会分配内存并拷贝数据，而对 `memoryview` 切片只创建指向同一段底层内存的轻量视图；若底层对象可写（如 `bytearray`），还可通过视图切片原地改写指定区间。

```python
packet = b"HTTP"
print("单下标:", packet[0], type(packet[0]).__name__, "切片:", packet[0:1])

buf = bytearray(b"0000_PAYLOAD_0000")
mv = memoryview(buf)
payload_view = mv[5:12]
print("切片内容:", bytes(payload_view))

payload_view[:] = b"UPDATED"
print("原地改写后:", buf)
```

输出：

```text
单下标: 72 int 切片: b'H'
切片内容: b'PAYLOAD'
原地改写后: bytearray(b'0000_UPDATED_0000')
```

### `f-string` 格式化与 PEP 701

`f-string` 在编译期直接生成 `FORMAT_VALUE` 与 `BUILD_STRING` 字节码，比 `%` 格式化和 `str.format()` 更简洁也更快。Python 3.12（PEP 701）放宽了 `f-string` 的词法限制：`{...}` 内部可以重用与外层相同的引号、任意多层嵌套、使用反斜杠转义，以及跨行编写并加入 `#` 注释。

完整占位符语法为 `f"{expr [=] [!s|!r|!a] [:format_spec]}"`：

| 语法组件 | 示例 | 作用 |
| :--- | :--- | :--- |
| 调试等号 `=` | `f"{len(user)=}"` | 同时输出表达式源码与求值结果（默认对结果用 `!r`） |
| 转换标志 `!r` / `!s` / `!a` | `f"{user!r}"` | 格式化前先调用 `repr()`、`str()` 或 `ascii()` |
| 对齐与填充 | `f"{'OK':->6}"` | `<` 左对齐、`>` 右对齐、`^` 居中，前面可指定单个填充字符 |
| 千分位与小数精度 | `f"{score:,.2f}"` | `,` 或 `_` 作千分位；`.2f` 固定两位小数；`.1%` 百分比 |
| 进制与零填充 | `f"{42:#06x}"` | `b`/`o`/`x`/`X` 转换进制，`#` 带前缀，`06` 指定总宽度并补零 |

```python
user = "Alice"
score = 12345.6789
items = ["a", "b", "c"]

print(f"{user!r}", "|", f"{len(user)=}")
print(f"{score:,.2f}", "|", f"{'OK':->6}", "|", f"{42:#06x}")
# Python 3.12+ (PEP 701)：大括号内部可直接复用双引号
print(f"Joined: {", ".join(items)}")
```

输出：

```text
'Alice' | len(user)=5
12,345.68 | ----OK | 0x002a
Joined: a, b, c
```

### 模板字符串 `t-string`（Python 3.14，PEP 750）

`f-string` 在求值处立即拼出扁平的 `str`，接收方无法再分辨哪部分是静态模板字面量、哪部分是外部输入的动态值。如果直接用 `f-string` 拼 SQL 或 HTML，容易引发 SQL 注入或 XSS。

Python 3.14 通过 PEP 750 引入了模板字符串 `t"..."`（`t-string`）：

- 它不会直接求值为 `str`，而是返回一个 `string.templatelib.Template` 实例；
- `Template` 将静态字符串元组（`template.strings`）与动态插值元组（`template.interpolations`）分开保存；
- 遍历 `template` 会按出现顺序依次产出静态 `str` 与 `Interpolation` 对象，每个 `Interpolation` 携带四个属性：`value`（原始求值结果）、`expression`（表达式源码文本）、`conversion`（`"r"`/`"s"`/`"a"`/`None`）和 `format_spec`（格式说明符）。

消费者函数因此可以对静态文本原样放行，而只对动态插值执行上下文相关的转义或参数化绑定：

```python
import html
from string.templatelib import Interpolation, Template


def safe_html(template: Template) -> str:
    parts: list[str] = []
    for item in template:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, Interpolation):
            escaped = html.escape(str(item.value))
            parts.append(format(escaped, item.format_spec))
    return "".join(parts)


untrusted = "<script>alert(1)</script>"
tpl = t"<div class='user'>{untrusted}</div>"

print("strings:", tpl.strings)
print("rendered:", safe_html(tpl))
```

输出：

```text
strings: ("<div class='user'>", '</div>')
rendered: <div class='user'>&lt;script&gt;alert(1)&lt;/script&gt;</div>
```

## 列表与元组

### 列表（`list`）的内存布局与时间复杂度

CPython 的 `list`（`PyListObject`）不是链表，而是**连续的动态 C 指针数组**（`PyObject **ob_item`）。数组里存放的是指向各个元素对象的指针（64 位平台上每槽位 8 字节），因此可以混合存放任意类型的对象，且按索引读写 `lst[i]` 的时间复杂度为 `O(1)`。

为了避免每次 `.append()` 都重新分配内存，CPython 会按约 `1.125` 倍的策略超额预分配槽位（`new_allocated = newsize + (newsize >> 3) + 6`），使尾部追加 `.append()` 和尾部弹出 `.pop()` 的均摊复杂度保持在 `O(1)`。而在头部或中间插入/删除需要整体搬移后续指针，复杂度为 `O(n)`：

| 操作 | 示例 | 平均时间复杂度 | 使用建议 |
| :--- | :--- | :--- | :--- |
| 随机索引读写 | `lst[i]` / `lst[i] = x` | `O(1)` | 连续数组偏移寻址 |
| 尾部追加 / 弹出 | `lst.append(x)` / `lst.pop()` | `O(1)`（均摊） | 适合作为后进先出栈（LIFO） |
| 头部或中间增删 | `lst.insert(0, x)` / `lst.pop(0)` | `O(n)` | 高频双端队列操作改用 `collections.deque`（首尾均为 `O(1)`） |
| 成员检测 / 查找 | `x in lst` / `lst.index(x)` | `O(n)` | 高频成员检测改用 `set` 或 `dict`（`O(1)`） |
| 切片读取 | `lst[a:b]` | `O(b - a)` | 分配新列表并复制区间内的对象指针 |
| 排序 | `lst.sort()` / `sorted(lst)` | `O(n log n)` | 自适应稳定排序（Python 3.11+ 采用 Powersort） |

### 列表常用操作与排序对比

- **`append(x)` 与 `extend(iterable)`**：`append(x)` 将 `x` 作为单个元素追加到末尾（长度加 1）；`extend(iterable)` 遍历可迭代对象并逐个追加元素。
- **`remove(x)` 与 `pop(i=-1)`**：`remove(x)` 按值删除首个等于 `x` 的元素（找不到抛 `ValueError`，返回 `None`）；`pop(i)` 按索引删除并返回对应元素。
- **`list.sort()` 与 `sorted()`**：两者都采用稳定排序算法 Powersort（键相等的元素保持原有先后次序），都支持 `key` 和 `reverse` 关键字参数，区别在于是否就地修改与适用范围：

| 对比维度 | `lst.sort(*, key=None, reverse=False)` | `sorted(iterable, /, *, key=None, reverse=False)` |
| :--- | :--- | :--- |
| 适用对象 | 仅限 `list` | 任意可迭代对象（`tuple`、`dict`、`set`、生成器等） |
| 是否修改原对象 | 就地排序原列表，不额外分配外层列表 | 不修改原对象，总是返回新的 `list` |
| 返回值 | `None` | 排序后的新 `list` |

```python
users = [
    {"name": "Charlie", "age": 30},
    {"name": "Alice", "age": 25},
    {"name": "Bob", "age": 25},
]

# sorted() 保持稳定排序：同龄的 Alice 仍在 Bob 之前，且原列表不变
by_age = sorted(users, key=lambda u: u["age"])
print("sorted:", [u["name"] for u in by_age], "原首项:", users[0]["name"])

ret = users.sort(key=lambda u: (u["age"], u["name"]))
print("sort 返回值:", ret, "就地排序后:", [u["name"] for u in users])
```

输出：

```text
sorted: ['Alice', 'Bob', 'Charlie'] 原首项: Charlie
sort 返回值: None 就地排序后: ['Alice', 'Bob', 'Charlie']
```

### 元组（`tuple`）的语义与内存优势

`list` 通常用于存放同质、长度动态变化的集合（如日志行、订单列表）；`tuple` 通常用于表达**位置含义固定的不可变记录**（如坐标 `(lat, lon)`、数据库行、函数多返回值）。

决定元组语法的是**逗号 `,`** 而不是圆括号 `()`：空元组写作 `()`，单元素元组必须带尾随逗号 `(42,)` 或 `42,`；写成 `(42)` 只是普通分组括号，结果仍是整数 `42`。

相比 `list`，`tuple` 在底层有几项优势：

1. **单块连续内存**：`PyTupleObject` 长度固定，头部与元素指针内联在同一块紧凑内存中，无需像 `list` 那样分开分配头部和指针数组并预留扩容空槽；
2. **常量折叠与自由列表复用**：由不可变字面量组成的元组（如 `(1, 2, 3)`）可在编译期直接放进 `co_consts`，运行期无重复构造开销；
3. **可哈希**：只要所有元素都可哈希，元组本身就能作为 `dict` 键或 `set` 元素。

```python
import sys

not_a_tuple = (42)
single_tuple = (42,)
implicit_tuple = 42,
print(type(not_a_tuple).__name__, type(single_tuple).__name__, single_tuple == implicit_tuple)

t = (1, 2, 3, 4, 5)
l = [1, 2, 3, 4, 5]
print("tuple 字节数:", sys.getsizeof(t), "list 字节数:", sys.getsizeof(l))
```

输出：

```text
int tuple True
tuple 字节数: 88 list 字节数: 104
```

### 具名元组：`typing.NamedTuple`

当元组字段较多时，用 `row[0]`、`row[1]` 访问会降低可读性。具名元组是 `tuple` 的子类，既保留普通元组的轻量内存布局（无实例 `__dict__`）、不可变性、下标访问和序列解包能力，又支持按属性名读取字段。

相比早期的 `collections.namedtuple` 工厂函数，现代 Python 推荐使用 **`typing.NamedTuple`** 类语法，可以直接声明类型注解、字段默认值、文档字符串和自定义方法：

```python
from typing import NamedTuple


class Endpoint(NamedTuple):
    host: str
    port: int = 443
    use_tls: bool = True

    @property
    def url(self) -> str:
        scheme = "https" if self.use_tls else "http"
        return f"{scheme}://{self.host}:{self.port}"


ep = Endpoint("api.kosmigen.com")
host, port, tls = ep
insecure_ep = ep._replace(port=80, use_tls=False)

print(ep.url, "| 解包:", (host, port, tls), "| 是 tuple:", isinstance(ep, tuple))
print(insecure_ep.url, "| 转字典:", insecure_ep._asdict())
```

输出：

```text
https://api.kosmigen.com:443 | 解包: ('api.kosmigen.com', 443, True) | 是 tuple: True
http://api.kosmigen.com:80 | 转字典: {'host': 'api.kosmigen.com', 'port': 80, 'use_tls': False}
```

## 字典与集合

### 字典（`dict`）的紧凑哈希表与可哈希契约

从 Python 3.7 起，字典保留键的首次插入顺序已成为语言规范。CPython 采用紧凑哈希表布局，将哈希表拆为两部分（下面为逻辑示意，具体字段与容量随实现和运行环境变化）：

```text
逻辑视图: {"host": "localhost", "port": 8080}

1. 稀疏索引表 dk_indices（仅存紧凑条目下标，-1 表示空桶）:
   [ -1 |  0 | -1 | -1 |  1 | -1 | -1 | -1 ]
           │              └──────────────────────┐
           ▼                                     ▼
2. 紧凑条目数组 dk_entries（按插入顺序连续追加）:
   Index 0: [ hash("host") | key="host" | val="localhost" ]
   Index 1: [ hash("port") | key="port" | val=8080        ]
```

这种布局把内存占用降低了约 20%–25%，并让迭代直接顺序扫描紧凑条目数组；查找、插入和删除的平均时间复杂度均为 `O(1)`。对已有键赋新值不会改变其顺序，删除后再重新插入则会排到末尾。

能作为 `dict` 键或 `set` 元素的对象必须**可哈希（Hashable）**，满足两条约束：

1. 实现了 `__hash__()`（在对象整个生命周期内返回不变的整数）和 `__eq__()`；
2. 若 `a == b`，则必须满足 `hash(a) == hash(b)`。反过来，哈希值相等并不推出对象相等——不同对象发生哈希碰撞时，字典会继续调用 `==` 逐个比对键。

内置不可变类型（`int`、`float`、`str`、`bytes`、`frozenset` 以及所有元素均可哈希的 `tuple`）均可哈希；内置可变容器（`list`、`dict`、`set`、`bytearray`）将 `__hash__` 设为 `None`，用作字典键会直接抛出 `TypeError`。

### 字典核心操作与动态视图

- `d.get(key, default=None)`：安全读取，键不存在时返回 `default` 且不修改字典；
- `d.setdefault(key, default=None)`：键存在时直接返回值，不存在时先写入 `d[key] = default` 再返回；
- `d.pop(key[, default])`：删除并返回对应值，提供 `default` 时缺失不抛 `KeyError`；
- **合并运算符 `|` 与 `|=`**（Python 3.9+，PEP 584）：`d1 | d2` 返回新字典，`d1 |= d2` 就地更新 `d1`，遇到重复键时右侧覆盖左侧；
- **动态字典视图**：`d.keys()`、`d.values()`、`d.items()` 以 `O(1)` 开销返回动态窗口视图，实时反映底层字典变化。`d.keys()`（以及当所有值都可哈希时的 `d.items()`）还支持集合的交 `&`、并 `|`、差 `-`、对称差 `^` 运算。

```python
defaults = {"host": "127.0.0.1", "port": 8000, "debug": False}
custom = {"port": 9000, "workers": 4}

merged = defaults | custom
keys_view = merged.keys()
print("合并后:", merged)

merged["timeout"] = 30
print("视图实时更新:", "timeout" in keys_view)
print("公共键:", defaults.keys() & custom.keys(), "新增键:", custom.keys() - defaults.keys())
```

输出：

```text
合并后: {'host': '127.0.0.1', 'port': 9000, 'debug': False, 'workers': 4}
视图实时更新: True
公共键: {'port'} 新增键: {'workers'}
```

不要在直接遍历字典（`for k in d:`）的循环体内新增或删除键，否则会触发 `RuntimeError: dictionary changed size during iteration`。若需按条件删除，先对键做静态快照 `for k in list(d):`，或用字典推导式构造新字典。

### `collections` 中的映射工具

分组聚合、频次统计和多层配置回退场景，可以直接使用标准库 `collections` 提供的三个映射工具：

| 类型 | 机制 | 常见用途 |
| :--- | :--- | :--- |
| `defaultdict(factory)` | 访问缺失键时自动调用无参工厂函数 `factory()` 生成默认值并写入 | 一对多分组聚合，省去重复的 `if k not in d:` |
| `Counter(iterable)` | 专用于计数：读取缺失键返回 `0` 且不写入字典；提供 `.most_common(n)` 与多重集运算 | 词频统计、Top-K、异位词比对 |
| `ChainMap(*maps)` | 将多个字典零拷贝串联为逻辑视图，读取从左到右查找，写入默认只作用于第一个字典 | 多级配置优先级（命令行 → 环境变量 → 默认值） |

```python
from collections import ChainMap, Counter, defaultdict

records = [("backend", "Alice"), ("frontend", "Bob"), ("backend", "Charlie")]
groups: defaultdict[str, list[str]] = defaultdict(list)
for dept, name in records:
    groups[dept].append(name)
print("分组:", dict(groups), "缺失组:", groups["qa"])

counts = Counter(["apple", "banana", "apple", "cherry", "banana", "apple"])
print("Top 2:", counts.most_common(2), "缺失键:", counts["pear"])

config = ChainMap({"debug": True}, {"port": 9090, "debug": False}, {"host": "0.0.0.0", "port": 8080})
print("生效配置:", config["host"], config["port"], config["debug"])
```

输出：

```text
分组: {'backend': ['Alice', 'Charlie'], 'frontend': ['Bob']} 缺失组: []
Top 2: [('apple', 3), ('banana', 2)] 缺失键: 0
生效配置: 0.0.0.0 9090 True
```

### 集合（`set`）与不可变集合（`frozenset`）

`set`（可变集合）与 `frozenset`（不可变且可哈希集合）底层同样基于哈希表，元素必须可哈希且自动去重，成员检测平均复杂度为 `O(1)`，不保证迭代顺序。

- `{}` 创建的是**空字典**，创建空可变集合必须写 `set()`；
- 需要**保序去重**时，利用字典的插入顺序保证写 `list(dict.fromkeys(items))`。

集合运算符要求两侧均为集合，而对应的具名方法接受任意可迭代对象：

| 运算 | 运算符（两侧需为集合） | 等价方法（支持任意 `Iterable`） | 含义 |
| :--- | :--- | :--- | :--- |
| 并集 | `a \| b`（就地：`a \|= b`） | `a.union(b)` | 属于 `a` 或属于 `b` |
| 交集 | `a & b`（就地：`a &= b`） | `a.intersection(b)` | 同时属于 `a` 和 `b` |
| 差集 | `a - b`（就地：`a -= b`） | `a.difference(b)` | 属于 `a` 但不属于 `b` |
| 对称差集 | `a ^ b`（就地：`a ^= b`） | `a.symmetric_difference(b)` | 仅属于其中一个集合 |
| 子集 / 真子集 | `a <= b` / `a < b` | `a.issubset(b)` | `a` 是否包含于 `b` |
| 超集 / 真超集 | `a >= b` / `a > b` | `a.issuperset(b)` | `a` 是否包含 `b` |
| 不相交判定 | — | `a.isdisjoint(b)` | 交集是否为空（发现首个公共元素立即短路返回 `False`） |

```python
s1 = {1, 2, 3, 4}
s2 = {3, 4, 5, 6}
print("并:", s1 | s2, "交:", s1 & s2, "差:", s1 - s2, "对称差:", s1 ^ s2)
print("真子集:", {1, 2} < s1, "不相交:", {1, 2}.isdisjoint([5, 6]))

raw_items = ["b", "a", "c", "a", "b", "d"]
print("保序去重:", list(dict.fromkeys(raw_items)))

visited_edges = {frozenset({(0, 0), (0, 1)})}
print("frozenset 入集合:", len(visited_edges))
```

输出：

```text
并: {1, 2, 3, 4, 5, 6} 交: {3, 4} 差: {1, 2} 对称差: {1, 2, 5, 6}
真子集: True 不相交: True
保序去重: ['b', 'a', 'c', 'd']
frozenset 入集合: 1
```

## 切片与解包

### 切片协议、`slice` 对象与列表切片赋值

所有内置序列（`str`、`bytes`、`bytearray`、`list`、`tuple`、`range`、`memoryview`）均支持 `seq[start:stop:step]`：

- **左闭右开 `[start, stop)`**：包含 `start`，不包含 `stop`；对正步长 `1`，`seq[:k] + seq[k:] == seq` 恒成立。
- **负索引与越界截断**：负索引 `-k` 表示 `len(seq) - k`；单下标越界抛 `IndexError`，但切片越界会自动截断到合法范围并返回空序列，不抛异常。
- **负步长**：`step < 0`（如 `seq[::-1]`）从右向左遍历，缺省 `start` 为末尾、`stop` 为头部之前。
- **命名 `slice` 对象**：`seq[a:b:c]` 等价于 `seq[slice(a, b, c)]`，解析定长文本记录时可以把切片定义成具名常量复用。
- **列表切片赋值**：`lst[a:b] = iterable` 支持就地替换、插入或删除区段，且不要求两侧长度一致；若使用非 1 步长的扩展切片 `lst[a:b:step] = iterable`，则右侧元素数量必须与选中的槽位数严格相等，否则抛出 `ValueError`。

```python
nums = [0, 10, 20, 30, 40, 50]
print(nums[1:4], nums[-3:], nums[::-1], nums[100:200])

record = "2026-11-25ORD-9981  SUCCESS"
DATE_SLICE = slice(0, 10)
ORDER_SLICE = slice(10, 20)
STATUS_SLICE = slice(20, None)
print(record[DATE_SLICE], record[ORDER_SLICE].strip(), record[STATUS_SLICE])

data = [1, 2, 3, 4, 5]
orig_id = id(data)
data[1:4] = [20, 30]
print("替换后:", data)
data[:] = []                    # 就地清空，保留原列表身份
print("清空后:", data, "id 未变:", id(data) == orig_id)
```

输出：

```text
[10, 20, 30] [30, 40, 50] [50, 40, 30, 20, 10, 0] []
2026-11-25 ORD-9981 SUCCESS
替换后: [1, 20, 30, 5]
清空后: [] id 未变: True
```

### 序列解包、星号捕获与嵌套解包

解包适用于任意可迭代对象（列表、元组、字符串、字典键、生成器等；需要字典键值对时应解包 `d.items()`）：

- **平行赋值与变量交换**：`a, b = b, a + b` 先将等号右侧全部求值，再依次绑定到左侧名字，无需临时变量。
- **星号捕获 `*rest`**（PEP 3132）：同一解包层级最多允许一个 `*` 目标，用于捕获剩余全部元素。无论右侧是什么可迭代对象、匹配到几个元素（包括 0 个），`*rest` 绑定得到的始终是 **`list`**。
- **嵌套解包与 `_` 占位**：左侧结构与右侧匹配即可一步取出深层字段，不需要的字段通常用 `_` 或 `*_` 占位。需要注意在交互式 REPL 中 `_` 保存上一条表达式结果，而在使用 `gettext` 的国际化模块中 `_` 常被导入为翻译函数，这类场合可改用 `_ignored`。

```python
a, b = 1, 2
a, b = b, a + b
print("平行赋值:", a, b)

first, *middle, last = (10, 20, 30, 40, 50)
head, *empty_mid, tail = ["only_two", "items"]
print("星号捕获:", first, middle, last, "| 空捕获:", empty_mid)

user_record = ("USR-001", "Alice", ("Shanghai", (31.2304, 121.4737)))
user_id, _, (city, (lat, lon)) = user_record
header, *_, checksum = ["MAGIC", "v1", "payload_1", "0xABCD"]
print("嵌套解包:", user_id, city, (lat, lon), "| 首尾:", (header, checksum))
```

输出：

```text
平行赋值: 2 3
星号捕获: 10 [20, 30, 40] 50 | 空捕获: []
嵌套解包: USR-001 Shanghai (31.2304, 121.4737) | 首尾: ('MAGIC', '0xABCD')
```

### 用 `*` 和 `**` 展开容器与调用参数

PEP 448 允许在 `list`、`tuple`、`set`、`dict` 字面量以及函数调用中多次使用 `*`（展开可迭代对象）和 `**`（展开映射）。字典字面量中遇到重复键时，后出现的键覆盖先出现的键：

```python
part_a = [1, 2]
part_b = (3, 4)
print("列表拼接:", [0, *part_a, *part_b, *range(5, 7)])
print("集合合并:", {*part_a, *part_b, 2, 3})

base_headers = {"Accept": "application/json", "User-Agent": "Kosmigen/1.0"}
auth_headers = {"Authorization": "Bearer token_xyz"}
final_headers = {**base_headers, **auth_headers, "User-Agent": "Kosmigen/2.0"}
print("请求头:", final_headers)


def connect(host: str, port: int, *, timeout: int = 10, ssl: bool = True) -> str:
    return f"{host}:{port} (timeout={timeout}, ssl={ssl})"


print(connect(*("db.internal", 5432), **{"timeout": 5, "ssl": False}))
```

输出：

```text
列表拼接: [0, 1, 2, 3, 4, 5, 6]
集合合并: {1, 2, 3, 4}
请求头: {'Accept': 'application/json', 'User-Agent': 'Kosmigen/2.0', 'Authorization': 'Bearer token_xyz'}
db.internal:5432 (timeout=5, ssl=False)
```

## 习题

??? question "习题 1：用 `Decimal` 修复订单金额汇总的浮点误差"

    实现函数 `calculate_order_total(items: list[tuple[str, int, str]]) -> Decimal`。输入每项为 `(单价字符串, 购买数量, 折扣率字符串)`，例如 `[("19.99", 3, "0.85"), ("0.10", 1, "1.00"), ("0.20", 1, "1.00")]`。每项先计算 `单价 * 数量 * 折扣率`，再按四舍五入（`ROUND_HALF_UP`）保留到分（`0.01`），最后汇总返回总金额。

    ??? note "参考解答"

        构造 `Decimal` 时始终传入字符串或整数，不要传入 `float`，并用 `quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)` 指定舍入规则：

        ```python
        from decimal import Decimal, ROUND_HALF_UP

        CENT = Decimal("0.01")


        def calculate_order_total(items: list[tuple[str, int, str]]) -> Decimal:
            total = Decimal("0.00")
            for unit_price, qty, discount in items:
                raw_subtotal = Decimal(unit_price) * qty * Decimal(discount)
                total += raw_subtotal.quantize(CENT, rounding=ROUND_HALF_UP)
            return total


        simple_order = [("0.10", 1, "1.00"), ("0.20", 1, "1.00")]
        complex_order = [("19.99", 3, "0.85"), *simple_order]
        print("简单订单:", calculate_order_total(simple_order))
        print("含折扣订单:", calculate_order_total(complex_order))
        ```

        输出：

        ```text
        简单订单: 0.30
        含折扣订单: 51.27
        ```

??? question "习题 2：用 PEP 750 `t-string` 构建参数化 SQL 查询"

    基于 Python 3.14 的 `string.templatelib.Template` 与 `Interpolation`，编写函数 `build_sql_query(template: Template) -> tuple[str, tuple[object, ...]]`：保留模板中的静态 SQL 片段，将每个动态插值替换为占位符 `?`，并把对应的原始值按顺序收集到参数元组中返回。

    ??? note "参考解答"

        遍历 `Template` 时，静态文本直接拼接，动态 `Interpolation` 替换为 `?` 并将 `item.value` 收集到绑定参数中，避免外部输入与 SQL 语法混在一起：

        ```python
        from string.templatelib import Interpolation, Template


        def build_sql_query(template: Template) -> tuple[str, tuple[object, ...]]:
            sql_parts: list[str] = []
            params: list[object] = []
            for item in template:
                if isinstance(item, str):
                    sql_parts.append(item)
                elif isinstance(item, Interpolation):
                    sql_parts.append("?")
                    params.append(item.value)
            return "".join(sql_parts), tuple(params)


        malicious_role = "guest' OR '1'='1"
        min_age = 18
        query_tpl = t"SELECT id, name FROM users WHERE role = {malicious_role} AND age >= {min_age}"

        sql, bind_params = build_sql_query(query_tpl)
        print("SQL   :", sql)
        print("Params:", bind_params)
        ```

        输出：

        ```text
        SQL   : SELECT id, name FROM users WHERE role = ? AND age >= ?
        Params: ("guest' OR '1'='1", 18)
        ```

??? question "习题 3：用星号解包、`defaultdict` 与集合差集统计访问日志"

    给定访问日志列表 `logs`，每条记录形如 `(timestamp, client_ip, method, path, status_code, *extra_tags)`（末尾 `extra_tags` 数量不定，可能为 0 个）。编写 `analyze_access_logs(logs)` 返回包含三项结果的字典：

    1. `"unique_ips_per_path"`：每个 `path` 对应的去重客户端 IP 集合；
    2. `"error_ips"`：触发过 `status_code >= 500` 的 IP 集合；
    3. `"normal_only_ips"`：访问过接口、但从未触发过 `5xx` 错误的 IP 集合。

    ??? note "参考解答"

        在 `for` 循环中用 `*_` 忽略不定长的末尾标签，结合 `defaultdict(set)` 与集合差集 `all_ips - error_ips` 在 `O(n)` 时间内完成统计：

        ```python
        from collections import defaultdict


        def analyze_access_logs(logs: list[tuple]) -> dict[str, object]:
            path_ips: defaultdict[str, set[str]] = defaultdict(set)
            all_ips: set[str] = set()
            error_ips: set[str] = set()

            for _, ip, _, path, status, *_ in logs:
                path_ips[path].add(ip)
                all_ips.add(ip)
                if status >= 500:
                    error_ips.add(ip)

            return {
                "unique_ips_per_path": dict(path_ips),
                "error_ips": error_ips,
                "normal_only_ips": all_ips - error_ips,
            }


        sample_logs = [
            ("10:00:01", "10.0.0.1", "GET", "/api/orders", 200),
            ("10:00:02", "10.0.0.2", "POST", "/api/orders", 502, "retry", "upstream_timeout"),
            ("10:00:03", "10.0.0.1", "GET", "/api/orders", 200, "cached"),
            ("10:00:04", "10.0.0.3", "GET", "/api/users", 200),
            ("10:00:05", "10.0.0.2", "GET", "/api/users", 200),
        ]

        report = analyze_access_logs(sample_logs)
        print("unique_ips_per_path:", {p: sorted(ips) for p, ips in report["unique_ips_per_path"].items()})
        print("error_ips:", sorted(report["error_ips"]))
        print("normal_only_ips:", sorted(report["normal_only_ips"]))
        ```

        输出：

        ```text
        unique_ips_per_path: {'/api/orders': ['10.0.0.1', '10.0.0.2'], '/api/users': ['10.0.0.2', '10.0.0.3']}
        error_ips: ['10.0.0.2']
        normal_only_ips: ['10.0.0.1', '10.0.0.3']
        ```

## 参考资料

- [Python 官方文档：Built-in Types（内置类型）](https://docs.python.org/3/library/stdtypes.html)
- [Python 官方文档：`decimal` — 十进制定点与浮点算术](https://docs.python.org/3/library/decimal.html)
- [Python 官方文档：`collections` — 容器数据类型](https://docs.python.org/3/library/collections.html)
- [PEP 584 — Add Union Operators To `dict`](https://peps.python.org/pep-0584/)
- [PEP 701 — Syntactic formalization of f-strings](https://peps.python.org/pep-0701/)
- [PEP 750 — Template Strings](https://peps.python.org/pep-0750/)
