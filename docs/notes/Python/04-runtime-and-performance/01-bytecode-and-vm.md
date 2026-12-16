# CPython 的编译、字节码与执行

本文梳理 CPython 从源码文本到代码对象、执行帧与字节码求值的完整链路，涵盖词法分析、PEG 解析、静态符号表、`.pyc` 缓存、`types.CodeType`、栈帧结构、零开销异常表以及 `dis` 反汇编对比。示例基于 CPython 3.14（关键机制对照 Python 3.11–3.14）。

## 代码对象与调用状态的分离

函数对象关联着一份不可变的代码对象（`__code__`），而每次调用传入的参数、局部变量和当前指令位置保存在本次调用的执行帧中。观察同一个函数的代码对象和两次调用，可以把静态编译产物与动态运行状态分开：

```python
import dis


def plus_fee(amount):
    fee = 3
    return amount + fee


code = plus_fee.__code__
print("局部变量名:", code.co_varnames)
print("两次调用结果:", plus_fee(10), plus_fee(20))
print("字节码序列:", [op.opname for op in dis.get_instructions(plus_fee)])
```

输出（CPython 3.14）：

```text
局部变量名: ('amount', 'fee')
两次调用结果: 13 23
字节码序列: ['RESUME', 'LOAD_SMALL_INT', 'STORE_FAST', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'BINARY_OP', 'RETURN_VALUE']
```

`co_varnames` 只记录局部变量槽位名称，`10` 和 `20` 在两次调用时分别绑定到各自的执行帧。在 CPython 3.14 中，解释器既把小整数 `3` 直接编码进 `LOAD_SMALL_INT` 指令参数，也把相邻两次局部变量读取合并为超级指令 `LOAD_FAST_BORROW_LOAD_FAST_BORROW`。

如果把函数体内的 `fee = 3` 改为默认参数 `def plus_fee(amount, fee=3):`，默认值由函数对象的 `plus_fee.__defaults__` 保存，而不再通过函数体内的指令赋值。阅读反汇编时，先明确数据来源（立即数、常量池、局部变量槽、默认参数、闭包或全局字典），再核对指令语义。

## 源码如何变成代码对象 { #_1 }

执行 `python app.py` 或 `import module` 时，CPython 前端按顺序将纯文本源码转换为虚拟机可执行的字节码指令流：

```mermaid
flowchart LR
    Src["源码 (.py 文本)"] --> Lex["1. 词法分析\nTokenizer / INDENT 与 DEDENT"]
    Lex --> Parse["2. 语法解析\nPEG Parser (PEP 617) -> AST"]
    Parse --> Sym["3. 符号表分析\nsymtable 静态判定作用域"]
    Sym --> Comp["4. 字节码编译\nCFG 构建 + 编译期优化 + 指令生成"]
    Comp --> Code["Code Object\n(types.CodeType)"]
    Code -. "模块导入时可选缓存 (marshal)" .-> Pyc[".pyc 缓存文件\n(__pycache__)"]
    Code --> PVM["5. PVM 栈虚拟机执行\n每次调用创建执行帧"]
```

### 词法分析与缩进敏感语法

Python 不使用花括号 `{}` 划分代码块，而是通过缩进界定层级。词法分析器（对应标准库 `tokenize`）把源码切分为 `NAME`、`NUMBER`、`OP`、`STRING` 等 Token，同时维护一个**缩进深度栈（Indentation Stack）**：

- 当前行缩进大于栈顶时，压栈并发出虚拟的 `INDENT` Token；
- 当前行缩进回退到栈中更浅的层级时，连续弹栈并发出对应数量的 `DEDENT` Token；
- 缩进深度无法匹配栈中任何历史层级时，直接在词法阶段抛出 `IndentationError`。

```python
import io
import tokenize

source = """\
def greet(ok):
    if ok:
        return 1
    return 0
"""

tokens = [
    (tokenize.tok_name[tok.type], tok.string)
    for tok in tokenize.generate_tokens(io.StringIO(source).readline)
    if tok.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER)
]
indent_tokens = [name for name, _ in tokens if name in ("INDENT", "DEDENT")]
print("缩进虚拟 Token 序列:", indent_tokens)
```

输出：

```text
缩进虚拟 Token 序列: ['INDENT', 'INDENT', 'DEDENT', 'DEDENT']
```

### PEG 解析器与抽象语法树（AST）

从 Python 3.9（PEP 617）起，CPython 用 **PEG（Parsing Expression Grammar）解析器**替换了沿用多年的旧 LL(1) 解析器：

| 对比维度 | 旧 LL(1) 解析器（≤ 3.8） | 新 PEG 解析器（≥ 3.9, PEP 617） |
| :--- | :--- | :--- |
| 前瞻能力 | 严格单 Token 前瞻，二义性语法需额外绕过 | 结合 Packrat 记忆化支持无限前瞻，线性时间解析 |
| 左递归处理 | 不支持左递归 | 支持直接和间接左递归 |
| 中间表示 | 先构造具体语法树（CST），再转换为 AST | 解析规则直接构造 **AST**，减少一层中间分配 |
| 语法演进 | 受单 Token 前瞻限制 | 支持带括号的多上下文 `with (...)`、`match/case` 以及更精准的语法错误定位 |

关于 AST 节点结构、读写上下文以及 `ast` 标准库遍历改写方法，见[抽象语法树](syntax-tree.md)。

### 符号表分析与静态作用域判定

Python 的变量作用域是在**编译期静态决定**的（词法作用域，Lexical Scoping），并非运行期动态查找。生成字节码前，编译器先对 AST 做一次完整的符号表分析（对应标准库 `symtable`），将每个作用域中的名字归入以下四类之一：

| 变量分类 | 判定规则 | 常见访问指令 |
| :--- | :--- | :--- |
| **Local（局部变量）** | 在当前函数体内被绑定（参数、赋值、`def`、`class`、`import`、`for` 目标等）且未被内层函数捕获 | `LOAD_FAST` / `LOAD_FAST_BORROW` / `STORE_FAST` |
| **Cell（单元变量）** | 在当前函数体内绑定，同时被内层嵌套函数引用（装箱到 `cell` 对象以延长生命周期） | `LOAD_DEREF` / `STORE_DEREF` |
| **Free（自由变量）** | 在当前函数体内读取且未重新绑定，引用外层封闭函数的 `cell` 变量 | `LOAD_DEREF` / `STORE_DEREF` |
| **Global / Builtin** | 显式声明 `global`，或既非当前函数局部也非外层嵌套作用域的变量 | `LOAD_GLOBAL` / `STORE_GLOBAL` |

```python
import symtable

code_src = """\
G = 10

def outer(x):
    y = x + 1
    def inner(z):
        return y + z + G
    return inner
"""

top = symtable.symtable(code_src, "<demo>", "exec")
# Python 3.14 (PEP 649) 可能生成延迟注解子表，按名称筛选更稳妥
outer_tbl = next(c for c in top.get_children() if c.get_name() == "outer")
inner_tbl = next(c for c in outer_tbl.get_children() if c.get_name() == "inner")

print("outer locals:", outer_tbl.get_locals(), "| frees:", outer_tbl.get_frees())
print(
    "inner locals:", inner_tbl.get_locals(),
    "| frees:", inner_tbl.get_frees(),
    "| globals:", inner_tbl.get_globals(),
)
```

输出：

```text
outer locals: ('x', 'y', 'inner') | frees: ()
inner locals: ('z',) | frees: ('y',) | globals: ('G',)
```

这也是 `UnboundLocalError` 的根本原因：

```python
x = 10


def broken():
    print(x)  # 运行时抛出 UnboundLocalError，不会回退读取全局 x
    x = 20
```

符号表分析在编译期看到函数体内的 `x = 20`，便把 `x` 静态判定为 `broken` 的局部变量并生成 `LOAD_FAST`；运行到 `print(x)` 时局部槽位尚未初始化，虚拟机直接抛出 `UnboundLocalError`，不会再去查全局字典。

### CFG 构建与编译期优化

完成符号表分析后，编译器将 AST 翻译为控制流图（CFG, Control Flow Graph）基本块，并在输出线性字节码前执行轻量级编译期优化：

- **常量折叠（Constant Folding）**：将纯常量表达式在编译期求值并写入常量池，例如 `24 * 60 * 60` 折叠为 `86400`，`"py" + "thon"` 折叠为 `"python"`。
- **成员测试常量化**：`x in [1, 2, 3]` 中的字面量列表或集合会被转为不可变元组 `(1, 2, 3)` 或 `frozenset({1, 2, 3})`，避免每次执行都重新构建临时容器。
- **不可达代码消除（Dead Code Elimination）**：如 `if False:` 分支或 `return` 之后的不可达语句会从字节码中剔除。

```python
def compute_seconds(days):
    if False:
        return -1  # 编译期会被剔除
    return days * (24 * 60 * 60)


print("co_consts:", compute_seconds.__code__.co_consts)
```

输出（CPython 3.14）：

```text
co_consts: (False, 86400)
```

常量池中保留了折叠后的 `86400`，不可达分支中的 `-1` 已经消失。

### `.pyc` 字节码缓存文件结构

导入模块时，为避免每次启动重复执行词法分析、语法解析与字节码编译，CPython 会将顶层 `Code Object` 用 `marshal` 序列化并缓存到 `__pycache__/<module>.cpython-314.pyc`。直接运行的入口脚本（如 `python app.py`）默认不生成 `.pyc` 文件，只有被 `import` 的模块才会写入缓存。

自 Python 3.7（PEP 552）起，`.pyc` 文件头固定为 **16 字节**，其后紧跟 `marshal` 载荷：

```text
+-------------------+-------------------+-------------------+-------------------+----------------------+
|  Magic Number (4B)|  Bit Field (4B)   |  Timestamp /      |  Source Size /    |  marshal 序列化的     |
|  字节码版本号+CRLF |  校验模式标志位     |  Hash 前 4 字节   |  Hash 后 4 字节   |  Code Object 载荷    |
+-------------------+-------------------+-------------------+-------------------+----------------------+
  字节 0..3           字节 4..7           字节 8..11          字节 12..15         字节 16..EOF
```

- **Magic Number（0..3 字节）**：标识字节码格式版本（例如 CPython 3.14 为 `2b0e0d0a`），不同次版本的 Magic Number 不同，避免加载不兼容的字节码。
- **Bit Field（4..7 字节）**：
  - `0`（默认）：**时间戳模式**，8..11 字节存源码修改时间 `mtime`，12..15 字节存源码字节大小；
  - bit 0 为 `1`：**确定性哈希模式**（`py_compile.PycInvalidationMode.CHECKED_HASH` / `UNCHECKED_HASH`），8..15 字节存源码内容的 64 位 SipHash，避免构建产物依赖文件时间戳，适用于可重现构建。

```python
import importlib.util
import marshal
import py_compile
import struct
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp) / "sample.py"
    src.write_text("SECONDS_PER_DAY = 24 * 60 * 60\n", encoding="utf-8")
    pyc_path = Path(py_compile.compile(str(src), doraise=True))
    raw = pyc_path.read_bytes()

    magic = raw[:4]
    bitfield, mtime, src_size = struct.unpack("<III", raw[4:16])
    code_obj = marshal.loads(raw[16:])

    print("magic 匹配:", magic == importlib.util.MAGIC_NUMBER, f"({magic.hex()})")
    print(f"bitfield={bitfield}, src_size={src_size}, consts={code_obj.co_consts}")
```

输出（CPython 3.14）：

```text
magic 匹配: True (2b0e0d0a)
bitfield=0, src_size=31, consts=(24, None, 86400)
```

> `marshal` 仅用于 CPython 内部读写 `.pyc` 缓存，既不保证跨 Python 版本兼容，也不应反序列化来源不可信的数据。

## 代码对象保存了什么 { #typescodetype }

编译器的输出是**不可变**的 `types.CodeType` 实例。模块、函数、类体以及推导式都有各自独立的代码对象，可通过 `fn.__code__` 检查其中的字段：

| 核心属性 | 类型 | 说明 |
| :--- | :--- | :--- |
| `co_code` | `bytes` | 原始字节码指令序列（基础指令宽 2 字节：`1B opcode + 1B arg`，内联缓存槽位紧随其后） |
| `co_consts` | `tuple` | 常量池：数值、字符串、元组常量以及嵌套定义的代码对象 |
| `co_names` | `tuple[str, ...]` | 非局部变量名表：全局变量名、属性名（如 `obj.attr` 中的 `"attr"`）、导入的模块名 |
| `co_varnames` | `tuple[str, ...]` | 形参与普通局部变量名表，运行时按整数下标以 `O(1)` 定位槽位 |
| `co_cellvars` | `tuple[str, ...]` | 当前作用域中被内层函数捕获的变量名 |
| `co_freevars` | `tuple[str, ...]` | 当前函数引用的外层闭包变量名 |
| `co_stacksize` | `int` | 编译期计算出的最大求值栈深度，供虚拟机一次性预分配求值栈 |
| `co_positions()` | `Iterator[tuple]` | Python 3.11+（PEP 657）每条指令对应的 `(lineno, end_lineno, col_offset, end_col_offset)` 四元组 |
| `co_exceptiontable` | `bytes` | Python 3.11+ 压缩编码的零开销异常跳转表 |

观察嵌套函数内外两层代码对象的字段分布：

```python
def make_adder(base):
    tag = "adder"

    def add(x, y):
        return base + x + y + len(tag)

    return add


adder_fn = make_adder(10)
outer_code = make_adder.__code__
inner_code = adder_fn.__code__
positions = [p for p in inner_code.co_positions() if p[2] is not None]

print("outer co_cellvars :", outer_code.co_cellvars)
print("inner co_freevars :", inner_code.co_freevars)
print("inner co_varnames :", inner_code.co_varnames)
print("inner co_names    :", inner_code.co_names)
print("inner co_stacksize:", inner_code.co_stacksize)
print("首条有效指令位置  :", positions[0])
```

输出（CPython 3.14，位置行号取决于脚本所在行）：

```text
outer co_cellvars : ('base', 'tag')
inner co_freevars : ('base', 'tag')
inner co_varnames : ('x', 'y')
inner co_names    : ('len',)
inner co_stacksize: 4
首条有效指令位置  : (4, 4, 0, 0)
```

Python 3.10 及以前只记录指令对应的行号（`co_lnotab`），面对 `a[i][j] + b[k]` 抛出的 `TypeError` 或 `IndexError` 时无法区分具体是哪一侧子表达式出错。Python 3.11 起，PEP 657 用变长压缩编码在 `co_positions()` 中保存每条指令的起止行列区间，Traceback 渲染器据此精确标出 `~~~^^^~~~` 指示范围。

尽管 `CodeType` 本身不可变，但可以通过 `code.replace(...)` 构造替换了部分字段（如 `co_consts`、`co_name`）的新代码对象，再交给 `types.FunctionType` 组装成新函数。

## 执行帧和操作数栈 { #pvm-typesframetype }

理解虚拟机执行过程时，需要明确区分静态模板与动态实例：

- **`Code Object`（静态只读）**：编译完成后不再变化，可被多次调用、递归层级以及多个线程共享。
- **`Frame` 栈帧（动态可变）**：**每次函数调用都会创建独立的执行帧**，存放本次调用的局部变量数组、求值栈、当前指令偏移 `f_lasti` 以及指向调用方的返回链 `f_back`。

```mermaid
flowchart TB
    subgraph ThreadStack["线程调用栈 (Call Stack)"]
        F1["Frame #1: module\nf_code -> module code\nf_lasti = 12\nf_back = None"]
        F2["Frame #2: outer(x=5)\nf_code -> outer code\nf_locals = {x: 5}\nf_back -> Frame #1"]
        F3["Frame #3: inner(z=2)\nf_code -> inner code\nf_locals = {z: 2, y: 6}\n求值栈: [6, 2]\nf_lasti = 8\nf_back -> Frame #2"]
        F3 -- "f_back" --> F2
        F2 -- "f_back" --> F1
    end
```

### 栈帧核心字段与 3.11–3.14 架构演进

| 属性 | 说明 |
| :--- | :--- |
| `f_code` | 当前栈帧执行的 `Code Object` |
| `f_locals` | 局部命名空间视图；Python 3.13（PEP 667）起函数帧返回实时同步的 `FrameLocalsProxy`，修正了早期写入 `f_locals` 可能丢失或不同步的问题 |
| `f_globals` / `f_builtins` | 当前模块的全局字典与内置命名空间字典 |
| `f_lasti` | 上一条执行指令在 `co_code` 中的字节偏移量 |
| `f_lineno` | 当前正在执行的源码行号 |
| `f_back` | 指向调用方栈帧的引用，串联起完整调用栈 |

在 Python 3.10 及以前，每次调用 Python 函数都要在堆上分配一个完整的 `PyFrameObject` 并压入新的 C 调用栈帧。从 Python 3.11 起，CPython 进行了两项关键改动，大幅降低了函数调用成本：

1. **轻量级内部帧 `_PyInterpreterFrame`**：直接从每个线程预分配的连续帧内存池中顺序切分，消除了常规函数调用的堆分配开销；只有在代码调用 `sys._getframe()`、`inspect.currentframe()`、调试器挂载或生成异常回溯时，才按需惰性包装成 Python 可见的 `FrameObject`。
2. **Python 到 Python 调用不消耗 C 栈帧**：解释器主循环内部直接切换帧指针执行被调函数，既提升了调用速度，也避免了普通递归过早触发 C 栈溢出。

在运行期检查当前帧与调用方帧时，必须在 `finally` 块中主动删除保存帧对象的局部变量，避免帧对象通过自身局部变量间接引用自己而产生循环引用：

```python
import inspect


def level_two(val):
    frame = inspect.currentframe()
    try:
        caller = frame.f_back
        print("当前函数:", frame.f_code.co_name, "| 局部 val:", frame.f_locals["val"])
        print("调用方  :", caller.f_code.co_name, "| 调用方 step:", caller.f_locals["step"])
        return frame.f_lasti, frame.f_lineno
    finally:
        del frame


def level_one():
    step = 1
    return level_two(42)


lasti, lineno = level_one()
print(f"执行位置: f_lasti={lasti}, f_lineno={lineno}")
```

输出（CPython 3.14，`f_lasti` 与 `f_lineno` 随代码所在位置而变）：

```text
当前函数: level_two | 局部 val: 42
调用方  : level_one | 调用方 step: 1
执行位置: f_lasti=276, f_lineno=10
```

### 基于栈的指令求值过程

CPython 采用**基于栈（Stack-Based）**的虚拟机设计，而非基于寄存器（如 LuaJIT）。算术与逻辑指令不在编码中指定寄存器编号，而是从求值栈顶弹出输入对象、将结果压回栈顶。

以 `a * b + c`（`a = 3, b = 4, c = 5`）为例：

| 步骤 | 指令语义 | 求值栈（底 → 顶） | 说明 |
| :--- | :--- | :--- | :--- |
| 1 | 加载局部变量 `a`、`b` | `[3, 4]` | 按编译期槽位下标以 `O(1)` 压栈 |
| 2 | `BINARY_OP (*)` | `[12]` | 弹出 `4` 和 `3`，相乘后压回 `12` |
| 3 | 加载局部变量 `c` | `[12, 5]` | 将 `c` 压入栈顶 |
| 4 | `BINARY_OP (+)` | `[17]` | 弹出 `5` 和 `12`，相加后压回 `17` |
| 5 | `RETURN_VALUE` | `[]` | 弹出 `17` 作为返回值 |

栈式虚拟机结构简单、指令编码紧凑且易于移植，代价是数据搬运指令相对较多。Python 3.13/3.14 进一步引入了**超级指令（Superinstructions）**（例如 `LOAD_FAST_BORROW_LOAD_FAST_BORROW` 一次加载两个局部变量）以及借用引用（Borrowed Reference）机制，减少指令派发次数和临时引用计数修改。

### 零开销异常表（`co_exceptiontable`）

在 Python 3.10 及以前，每次进入 `try:` 块都要执行 `SETUP_FINALLY` 将处理器压入块栈，正常离开时再执行 `POP_BLOCK`——即便全程没有异常，循环中的 `try` 也会支付这两条指令的成本。

Python 3.11 起引入了静态压缩编码的**零开销异常表（`co_exceptiontable`）**：

- **无异常路径**：进入和离开 `try` 块不执行任何额外设置或清理指令；
- **异常触发路径**：虚拟机根据当前指令偏移 `f_lasti` 在 `co_exceptiontable` 中查找匹配的区间 `[start, end)`，按表项裁剪求值栈深度并直接跳转到对应的 `except` / `finally` 处理入口。

```python
import dis


def safe_divide(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        return 0


dis.dis(safe_divide)
```

在 CPython 3.14 下观察关键片段：

```text
  L1:     LOAD_FAST_BORROW_LOAD_FAST_BORROW 1 (a, b)
          BINARY_OP               11 (/)
  L2:     RETURN_VALUE

  L3:     PUSH_EXC_INFO
          LOAD_GLOBAL              0 (ZeroDivisionError)
          CHECK_EXC_MATCH
          ...
ExceptionTable:
  L1 to L2 -> L3 [0]
  L3 to L4 -> L6 [1] lasti
  L5 to L6 -> L6 [1] lasti
```

`try` 主体内部没有 `SETUP_*` 指令。末尾的 `ExceptionTable:` 明确标出：只要指令指针在 `L1` 到 `L2` 之间发生异常，虚拟机就把栈裁剪到深度 `0` 并跳转至 `L3` 开始匹配异常类型。

## 使用 `dis` 比较实现 { #dis }

用 `dis` 比较两个等价实现时，先确认语义一致，再观察指令差异。字节码条数少不代表运行必然更快——单条指令的底层耗时差异很大，最终性能结论仍须配合 `timeit` 实测。

### 分支跳转与循环结构

带有条件判断的 `for` 循环体现了几个核心控制流指令：

- `GET_ITER`：按迭代器协议获取对象的迭代器；
- `FOR_ITER`：获取下一个元素压栈，迭代结束时直接跳出循环体；
- `POP_JUMP_IF_TRUE` / `POP_JUMP_IF_FALSE`：根据栈顶布尔结果执行条件跳转；
- `JUMP_BACKWARD`：跳回循环头部，同时作为异步信号检查、线程切换检测与热循环计数触发点。

```python
import dis


def sum_even(nums):
    total = 0
    for x in nums:
        if x % 2 == 0:
            total += x
    return total


dis.dis(sum_even)
```

在 CPython 3.14 的反汇编中可以看到循环由 `GET_ITER` 进入，在 `L1` 处通过 `FOR_ITER` 驱动迭代，条件判断后由 `JUMP_BACKWARD` 回到 `L1`，循环结束时由 `END_FOR` 和 `POP_ITER` 清理栈上的迭代器。

### 变量查找开销对比

在热循环中，不同作用域的变量读取对应的底层路径不同：

| 指令族 | 作用域类型 | 底层访问路径 | 相对开销 |
| :--- | :--- | :--- | :--- |
| `LOAD_FAST` / `LOAD_FAST_BORROW`（3.14+） | 函数局部变量 | 通过编译期确定的整数下标直接读取帧内数组 `fastlocals[i]`；`BORROW` 变体还省去临时引用计数加减 | 最低（单次数组偏移） |
| `LOAD_DEREF` | 闭包 `cell` / `free` 变量 | 先查帧数组取出 `PyCellObject*`，再解引用读取目标对象 | 次低（多一次指针间接访问） |
| `LOAD_GLOBAL` | 全局变量 / 内置函数 | 先查模块全局字典，未命中再查内置字典（3.11+ 虽有内联缓存，但未特化或字典版本变化时仍需哈希查找） | 相对较高（字典查找与版本校验） |

可以通过基准对比三者编译出的指令与运行耗时：

```python
import dis
import timeit

GLOBAL_VAL = 1


def make_benchmarks():
    cell_val = 1

    def via_local(n):
        local_val = 1
        total = 0
        for _ in range(n):
            total += local_val
        return total

    def via_closure(n):
        total = 0
        for _ in range(n):
            total += cell_val
        return total

    def via_global(n):
        total = 0
        for _ in range(n):
            total += GLOBAL_VAL
        return total

    return via_local, via_closure, via_global


f_local, f_closure, f_global = make_benchmarks()

for label, fn in (("local", f_local), ("closure", f_closure), ("global", f_global)):
    ops = sorted({ins.opname for ins in dis.get_instructions(fn) if ins.opname.startswith("LOAD_")})
    elapsed_ms = timeit.timeit(lambda f=fn: f(200_000), number=5) * 1000
    print(f"{label:7s} | 耗时={elapsed_ms:6.2f} ms | LOAD 指令={ops}")
```

这也是热循环常见写法“把循环外高频使用的全局函数或方法绑定到局部变量”（例如 `append = result.append`、`sqrt = math.sqrt`）的底层原因——把每次迭代的全局/属性查找降格为局部槽位读取。

### 观察 PEP 659 自适应指令特化

从 Python 3.11 起，CPython 的自适应特化解释器会在代码执行变热后，把通用多态字节码原地改写为面向具体类型的特化指令（完整机制与 Tier 2 优化见[JIT 与解释器优化](04-jit-and-tier2-optimizer.md)）。

通过 `dis.get_instructions(fn, adaptive=True)` 或 `dis.dis(fn, adaptive=True, show_caches=True)`，可以观察一条通用的 `BINARY_OP` 如何在整数加法预热后变为 `BINARY_OP_ADD_INT`：

```python
import dis


def add_pair(a, b):
    return a + b


before_ops = [ins.opname for ins in dis.get_instructions(add_pair, adaptive=True)]

for _ in range(100):
    add_pair(3, 5)

after_ops = [ins.opname for ins in dis.get_instructions(add_pair, adaptive=True)]

print("特化前:", before_ops)
print("特化后:", after_ops)
```

输出（CPython 3.14）：

```text
特化前: ['RESUME', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'BINARY_OP', 'RETURN_VALUE']
特化后: ['RESUME_CHECK', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'BINARY_OP_ADD_INT', 'RETURN_VALUE']
```

换用浮点数或字符串反复调用同一函数，可以看到它分别特化为 `BINARY_OP_ADD_FLOAT` 或 `BINARY_OP_ADD_UNICODE`；当输入类型频繁混合或传入自定义类型时，指令又会重新特化或退回通用的 `BINARY_OP`。

## 习题 { #_2 }

??? question "习题 1：用 `symtable` 分析闭包与缺失 `nonlocal` 时的作用域变化"

    使用标准库 `symtable` 编写 `inspect_scopes(source: str) -> dict[str, dict[str, list[str]]]`，收集源码中所有函数的 `locals`、`frees`、`globals`（按字母排序）。对比内层函数有 `nonlocal count` 与去掉 `nonlocal count`（保留 `count = count + delta`）两种情况的输出，并说明差异原因。

    ??? note "参考解答"

        递归遍历 `SymbolTable.get_children()` 并筛选 `get_type() == "function"` 即可提取各函数的作用域分类。去掉 `nonlocal count` 后，编译器看到赋值语句 `count = ...`，会在静态分析阶段把 `count` 归入 `inner` 的 `locals` 而非 `frees`，运行时就会在求值右侧 `count` 时抛出 `UnboundLocalError`：

        ```python
        import symtable


        def inspect_scopes(source: str) -> dict[str, dict[str, list[str]]]:
            root = symtable.symtable(source, "<exercise>", "exec")
            result: dict[str, dict[str, list[str]]] = {}

            def walk(tbl: symtable.SymbolTable) -> None:
                if tbl.get_type() == "function":
                    result[tbl.get_name()] = {
                        "locals": sorted(tbl.get_locals()),
                        "frees": sorted(tbl.get_frees()),
                        "globals": sorted(tbl.get_globals()),
                    }
                for child in tbl.get_children():
                    walk(child)

            walk(root)
            return result


        sample_ok = """\
        SCALE = 2
        def outer(base):
            count = base
            def inner(delta):
                nonlocal count
                count = count + delta
                return count * SCALE
            return inner
        """

        sample_bug = """\
        def outer(base):
            count = base
            def inner(delta):
                count = count + delta
                return count
            return inner
        """

        print("含 nonlocal:", inspect_scopes(sample_ok)["inner"])
        print("缺 nonlocal:", inspect_scopes(sample_bug)["inner"])
        ```

        输出：

        ```text
        含 nonlocal: {'locals': ['delta'], 'frees': ['count'], 'globals': ['SCALE']}
        缺 nonlocal: {'locals': ['count', 'delta'], 'frees': [], 'globals': []}
        ```

??? question "习题 2：用 `CodeType.replace()` 派生代码对象并避开 `LOAD_SMALL_INT` 陷阱"

    定义 `def price(qty): return qty * 1000`，使用 `price.__code__.replace(co_consts=...)` 将常量 `1000` 替换为 `2500`，并通过 `types.FunctionType` 构造新函数 `vip_price`。验证原函数 `price(3)` 与新函数 `vip_price(3)` 各自的结果，并解释为什么在 Python 3.14 中如果把常量写成 `100`，`co_consts` 中可能找不到 `100`。

    ??? note "参考解答"

        Python 3.14 新增了 `LOAD_SMALL_INT` 指令，将 `0..255` 范围内的小整数字面量直接编码进指令参数，而不再放入 `co_consts`。因此演示替换 `co_consts` 时应选用大于 `255` 的常量（如 `1000`）：

        ```python
        import types


        def price(qty):
            return qty * 1000


        old_code = price.__code__
        new_consts = tuple(2500 if c == 1000 else c for c in old_code.co_consts)
        new_code = old_code.replace(co_consts=new_consts)
        vip_price = types.FunctionType(new_code, price.__globals__, name="vip_price")

        print("原常量池:", old_code.co_consts)
        print(f"price(3)={price(3)} | vip_price(3)={vip_price(3)}")
        ```

        输出（CPython 3.14）：

        ```text
        原常量池: (1000,)
        price(3)=3000 | vip_price(3)=7500
        ```

??? question "习题 3：追踪自适应特化、重新特化与回退的完整过程"

    定义一个函数 `def combine(x, y): return x + y`，利用 `dis.get_instructions(combine, adaptive=True)` 依次记录四个阶段中 `BINARY_OP*` 指令的名称：

    1. 尚未调用前；
    2. 连续用字符串调用 100 次后；
    3. 改用整数连续调用 200 次后；
    4. 改用自定义实现 `__add__` 的类实例连续调用 200 次后。

    ??? note "参考解答"

        当已特化指令的类型守卫连续失败后，自适应计数器会重置并重新执行特化：遇到另一种稳定的内置类型（如 `int`）时重新特化为新指令；遇到自定义对象或不稳定多态输入时则退回通用 `BINARY_OP`：

        ```python
        import dis


        def get_add_opcode(fn) -> str:
            return next(
                ins.opname
                for ins in dis.get_instructions(fn, adaptive=True)
                if ins.opname.startswith("BINARY_OP")
            )


        class Box:
            def __init__(self, value):
                self.value = value

            def __add__(self, other):
                return Box(self.value + other.value)


        def combine(x, y):
            return x + y


        stage0 = get_add_opcode(combine)

        for _ in range(100):
            combine("py", "thon")
        stage1 = get_add_opcode(combine)

        for _ in range(200):
            combine(10, 20)
        stage2 = get_add_opcode(combine)

        b1, b2 = Box(1), Box(2)
        for _ in range(200):
            combine(b1, b2)
        stage3 = get_add_opcode(combine)

        print(f"初始: {stage0} -> 字符串: {stage1} -> 整数: {stage2} -> 自定义类: {stage3}")
        ```

        输出（CPython 3.14）：

        ```text
        初始: BINARY_OP -> 字符串: BINARY_OP_ADD_UNICODE -> 整数: BINARY_OP_ADD_INT -> 自定义类: BINARY_OP
        ```

## 参考资料

- [Python 官方文档：`dis` — Python 字节码反汇编器](https://docs.python.org/3/library/dis.html)
- [Python 官方文档：`symtable` — 访问编译器符号表](https://docs.python.org/3/library/symtable.html)
- [Python 官方文档：`inspect` — 检查活跃对象](https://docs.python.org/3/library/inspect.html)
- [PEP 552 — Deterministic pycs](https://peps.python.org/pep-0552/)
- [PEP 657 — Include Fine Grained Error Locations in Tracebacks](https://peps.python.org/pep-0657/)
- [PEP 667 — Consistent views of namespaces](https://peps.python.org/pep-0667/)
