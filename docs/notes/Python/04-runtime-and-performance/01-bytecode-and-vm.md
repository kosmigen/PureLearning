# CPython 编译管线、字节码与虚拟机

很多人把 Python 简单归类为“逐行翻译执行的解释型语言”，但这种说法并不准确。CPython 的真实架构是**“先编译为字节码（Bytecode），再由基于栈的虚拟机（Python Virtual Machine, PVM）执行”**。理解从 `.py` 源码到 `Code Object`、再到运行期 `Frame` 栈帧的完整管线，不仅能帮你看透 `UnboundLocalError`、闭包捕获、`.pyc` 缓存与异常性能等日常谜题，更是后续掌握自适应特化与 JIT 的基础。

---

## 一、从源码到字节码的完整编译管线

当你在终端执行 `python app.py` 或 `import module` 时，CPython 前端会按严格顺序将纯文本源码一步步降维成虚拟机可直接执行的字节码指令流：

```mermaid
flowchart LR
    Src["源码 (.py 文本)"] --> Lex["1. 词法分析\nTokenizer / INDENT & DEDENT"]
    Lex --> Parse["2. 语法解析\nPEG Parser (PEP 617) -> AST"]
    Parse --> Sym["3. 符号表分析\nsymtable 静态判定作用域"]
    Sym --> Comp["4. 字节码编译\nCFG 构建 + 常量折叠 + 指令生成"]
    Comp --> Code["Code Object\n(types.CodeType)"]
    Code -. "可选缓存序列化 (marshal)" .-> Pyc[".pyc 缓存文件\n(__pycache__)"]
    Code --> PVM["5. PVM 栈虚拟机执行\n动态创建 Frame 栈帧"]
```

### 1. 词法分析（Tokenizer）与缩进敏感语法

Python 没有 C/Java 风格的花括号 `{}`，而是依靠缩进划分代码块。词法分析器（对应标准库 `tokenize`）除了把源码切分成 `NAME`、`NUMBER`、`OP`、`STRING` 等 Token 之外，内部还维护一个**缩进深度栈（Indentation Stack）**：

- 当某行缩进大于栈顶时，压栈并发出一个虚拟的 `INDENT` Token；
- 当缩进回退到之前某个层级时，连续弹栈并发出对应数量的 `DEDENT` Token；
- 当缩进无法匹配栈中任何历史深度时，直接在词法阶段抛出 `IndentationError`。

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
assert indent_tokens == ["INDENT", "INDENT", "DEDENT", "DEDENT"]
print("缩进虚拟 Token 序列:", indent_tokens)
```

### 2. PEG 解析器与抽象语法树（AST）

从 Python 3.9（**PEP 617**）起，CPython 用全新的 **PEG（Parsing Expression Grammar）解析器**彻底替换了沿用三十年的旧 LL(1) 解析器：

| 对比维度 | 旧 LL(1) 解析器（≤ 3.8） | 新 PEG 解析器（≥ 3.9, PEP 617） |
| :--- | :--- | :--- |
| 前瞻能力 | 严格单 Token 前瞻，二义性语法必须靠手写 hack 绕过 | 借助 Packrat 记忆化支持无限前瞻，线性时间解析 |
| 左递归处理 | 原生不支持左递归 | 支持直接/间接左递归 |
| 中间表示 | 先生成冗余的 CST（具体语法树），再转 AST | 解析规则直接构造 **AST**，减少一层内存分配 |
| 催生的新语法 | 受限于语法表达力 | 带括号的多上下文 `with (...)`、结构化模式匹配 `match/case`、更友好的语法错误定位 |

我们可以通过标准库 `ast` 直接查看源码被解析后的树形结构：

```python
import ast

tree = ast.parse("result = a * b + 1")
dumped = ast.dump(tree, indent=2)
assert "BinOp" in dumped and "Mult" in dumped and "Add" in dumped
print(dumped)
```

### 3. 符号表分析（`symtable`）与静态作用域判定

很多人误以为 Python 是“动态作用域”语言——其实恰恰相反，**Python 的变量作用域是完全在编译期静态决定的**（词法作用域，Lexical Scoping）。在生成字节码之前，编译器会先对 AST 做一次完整的符号表遍历（对应标准库 `symtable`），将每个作用域里出现的变量名精确归类为四类之一：

| 变量分类 | 含义与判定规则 | 对应字节码访问指令 |
| :--- | :--- | :--- |
| **Local（局部变量）** | 在当前函数体内被绑定（赋值、`def`、`class`、`import`、`for` 目标、参数）且未被内层函数引用 | `LOAD_FAST` / `LOAD_FAST_BORROW` / `STORE_FAST` |
| **Cell（单元变量）** | 在当前函数体内绑定，**并且**被内层嵌套函数引用（需要装箱进 `cell` 对象延长生命周期） | `LOAD_DEREF` / `STORE_DEREF` |
| **Free（自由变量）** | 在当前函数体内读取但未绑定，来自外层封闭函数（Enclosing Scope）的 `cell` 变量 | `LOAD_DEREF` / `STORE_DEREF` |
| **Global / Builtin** | 显式声明 `global` 或既非本地也非外层嵌套作用域的变量 | `LOAD_GLOBAL` / `STORE_GLOBAL` |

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
# Python 3.14 (PEP 649) 会在子符号表中额外包含延迟注解作用域 __annotate__，按名称筛选更稳妥
outer_tbl = next(c for c in top.get_children() if c.get_name() == "outer")
inner_tbl = next(c for c in outer_tbl.get_children() if c.get_name() == "inner")

# outer 中 y 被 inner 捕获 -> 既属于 local 也是 free/cell 的源头；x 仅是普通 local
assert outer_tbl.lookup("x").is_local() and not outer_tbl.lookup("x").is_free()
assert outer_tbl.lookup("y").is_local()
assert "y" in outer_tbl.get_frees() or outer_tbl.lookup("y").is_assigned()

# inner 中 y 来自外层闭包 (is_free)，G 为全局引用 (is_global)
assert inner_tbl.lookup("z").is_local()
assert inner_tbl.lookup("y").is_free()
assert inner_tbl.lookup("G").is_global()
print("outer locals:", outer_tbl.get_locals())
print("inner locals:", inner_tbl.get_locals(), "| frees:", inner_tbl.get_frees(), "| globals:", inner_tbl.get_globals())
```

!!! warning "为什么会出现经典陷阱 `UnboundLocalError`？"

    ```python
    x = 10
    def broken():
        print(x)  # 触发 UnboundLocalError，而不是打印全局的 10！
        x = 20
    ```

    因为符号表分析在**编译期**看到了函数体内的 `x = 20`，便将 `x` 静态标记为 `Local` 变量并为其生成 `LOAD_FAST` 指令。运行时执行到 `print(x)` 时，局部槽位尚未赋值，于是直接抛出 `UnboundLocalError`，根本不会回退去查全局命名空间。

### 4. 字节码编译、CFG 与常量折叠优化

符号表构建完毕后，编译器将 AST 翻译为控制流图（CFG, Control Flow Graph）基本块，并在输出线性字节码之前执行一系列轻量级**编译期优化**（传统上称为 Peephole Optimizer，现代 CPython 已重构为 AST/CFG 优化阶段）：

- **常量折叠（Constant Folding）**：把编译期即可求值的常量表达式直接算好存入常量池，例如 `24 * 60 * 60` 直接变成 `86400`，`"py" + "thon"` 直接变成 `"python"`；
- **成员测试常量化**：`x in [1, 2, 3]` 中的字面量列表会被自动优化为不可变元组 `(1, 2, 3)` 或 `frozenset({1, 2, 3})`，避免每次循环都重新构造临时列表；
- **不可达代码消除（Dead Code Elimination）**：例如 `if False:` 分支或 `return` 之后的不可达语句会直接从字节码中剔除。

```python
import dis


def compute_seconds(days):
    if False:
        return -1  # 编译期会被完全消除
    return days * (24 * 60 * 60)


assert 86400 in compute_seconds.__code__.co_consts
assert -1 not in compute_seconds.__code__.co_consts
print("co_consts:", compute_seconds.__code__.co_consts)
```

### 5. `.pyc` 字节码缓存文件结构（PEP 552）

导入模块时，为了避免每次启动都重复经历“词法 → PEG → AST → 符号表 → 编译”的前端耗时，CPython 会将模块顶层编译得到的 `Code Object` 用内置模块 `marshal` 序列化，写入 `__pycache__/<module>.cpython-314.pyc`。

自 Python 3.7（**PEP 552**）起，`.pyc` 文件头部固定为 **16 字节**，紧跟其后的是 `marshal` 载荷：

```text
+-------------------+-------------------+-------------------+-------------------+----------------------+
|  Magic Number (4B)|  Bit Field (4B)   |  Timestamp /      |  Source Size /    |  marshal 序列化的     |
|  字节码版本号+CRLF |  校验模式标志位     |  Hash 前 4 字节   |  Hash 后 4 字节   |  Code Object 载荷    |
+-------------------+-------------------+-------------------+-------------------+----------------------+
  字节 0..3           字节 4..7           字节 8..11          字节 12..15         字节 16..EOF
```

- **Magic Number（0..3 字节）**：标识解释器字节码格式版本（例如 Python 3.14 的十六进制为 `2b0e0d0a`），跨次版本（如 3.13 vs 3.14）Magic Number 不同，因此不会误加载不兼容字节码；
- **Bit Field（4..7 字节）**：
  - `0`（默认）：**时间戳模式**，8..11 字节存源码 `mtime`，12..15 字节存源码字节大小；
  - bit 0 为 `1`：**确定性哈希模式**（`py_compile.PycInvalidationMode.CHECKED_HASH` / `UNCHECKED_HASH`），8..15 字节存源码内容的 64 位 SipHash，彻底消除构建产物对文件修改时间戳的依赖，非常适合可重现构建（Reproducible Builds）。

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

    assert magic == importlib.util.MAGIC_NUMBER
    assert bitfield == 0
    assert src_size == len(src.read_bytes())
    assert 86400 in code_obj.co_consts
    print(f"magic={magic.hex()}, bitfield={bitfield}, src_size={src_size}, consts={code_obj.co_consts}")
```

---

## 二、代码对象（`types.CodeType`）核心字段解剖

编译器的最终产物是一个**不可变**的 `types.CodeType` 实例（即 `Code Object`）。模块、函数、类体、推导式都有各自独立的代码对象。你可以通过 `fn.__code__` 透视任何函数的“基因图谱”：

| 核心属性 | 类型 | 作用说明 |
| :--- | :--- | :--- |
| `co_code` | `bytes` | 原始字节码指令序列（每条指令基础宽度 2 字节：`1B opcode + 1B arg`，自适应内联缓存槽位紧随其后） |
| `co_consts` | `tuple` | 常量池：数字/字符串/元组常量、嵌套函数的 `Code Object` 等 |
| `co_names` | `tuple[str, ...]` | 非局部变量名表：全局变量名、属性名（如 `obj.attr` 中的 `"attr"`）、模块名 |
| `co_varnames` | `tuple[str, ...]` | 形参与普通局部变量名表，运行时直接用整数下标做 `O(1)` 数组定位（`LOAD_FAST`） |
| `co_cellvars` | `tuple[str, ...]` | 当前作用域被内层函数捕获的变量名（供创建 `cell` 槽位） |
| `co_freevars` | `tuple[str, ...]` | 当前函数引用的外层闭包变量名 |
| `co_stacksize` | `int` | 编译期精确算出的最大求值栈深度（虚拟机据此一次性预分配栈空间，运行时无需动态扩容） |
| `co_positions()` | `Iterator[tuple]` | Python 3.11+（**PEP 657**）每条字节码指令对应的 `(lineno, end_lineno, col_offset, end_col_offset)` 四元组精确行列范围 |
| `co_exceptiontable` | `bytes` | Python 3.11+ 压缩编码的零开销异常跳转表 |

```python
import types


def make_adder(base):
    tag = "adder"

    def add(x, y):
        return base + x + y + len(tag)

    return add


adder_fn = make_adder(10)
outer_code = make_adder.__code__
inner_code = adder_fn.__code__

assert isinstance(inner_code, types.CodeType)
assert outer_code.co_cellvars == ("base", "tag")
assert inner_code.co_freevars == ("base", "tag")
assert inner_code.co_varnames == ("x", "y")
assert inner_code.co_names == ("len",)
assert inner_code.co_stacksize >= 2

# Python 3.11+ PEP 657: 精细行列定位信息 (lineno, end_lineno, col_offset, end_col_offset)
positions = [p for p in inner_code.co_positions() if p[2] is not None]
assert len(positions) > 0
print("outer co_cellvars :", outer_code.co_cellvars)
print("inner co_freevars :", inner_code.co_freevars)
print("inner co_varnames :", inner_code.co_varnames)
print("inner co_stacksize:", inner_code.co_stacksize)
print("首条有效指令位置  :", positions[0])
```

!!! tip "为什么 Python 3.11+ 的报错能精确标出哪一段子表达式出错？"

    过去 CPython 只记录指令对应的行号（`co_lnotab`），面对 `a[i][j] + b[k]` 抛出 `TypeError` 或 `IndexError` 时无法区分究竟是 `a[i]` 还是 `b[k]` 出了问题。PEP 657 在 `co_positions()` 中用变长压缩编码存储了每条指令的起止行号与列偏移，使得 Traceback 渲染器能精准画出 `~~~^^^~~~` 指示器。

---

## 三、PVM 栈式虚拟机与栈帧（`types.FrameType`）

理解虚拟机运行时，最关键的是分清**静态模板**与**动态实例**这两个概念：

- **`Code Object`（静态只读）**：相当于“菜谱”，编译完成后就固定不变，可以同时被多个递归调用、多个线程共享。
- **`Frame` 栈帧（动态可变）**：相当于“正在做菜的工作台”，**每次函数调用都会新建一个栈帧**，保存本次调用独立的局部变量数组、求值栈、当前指令指针 `f_lasti` 以及指向调用者的返回链 `f_back`。

```mermaid
flowchart TB
    subgraph ThreadStack["线程调用栈 (Call Stack)"]
        F1["Frame #1: module\nf_code -> module code\nf_lasti = 12\nf_back = None"]
        F2["Frame #2: outer(x=5)\nf_code -> outer code\nf_locals = {x: 5}\nf_back -> Frame #1"]
        F3["Frame #3: inner(z=2)\nf_code -> inner code\nf_locals = {z: 2, y: 6}\n求值栈 (Eval Stack): [6, 2]\nf_lasti = 8\nf_back -> Frame #2"]
        F3 -- "f_back" --> F2
        F2 -- "f_back" --> F1
    end
```

### 1. 栈帧核心字段与 Python 3.11–3.14 架构演进

| 属性 | 说明 |
| :--- | :--- |
| `f_code` | 当前栈帧正在执行的 `Code Object` |
| `f_locals` | 当前局部作用域命名空间视图（Python 3.13 **PEP 667** 起，函数帧返回实时同步的 `FrameLocalsProxy`，修复了过去修改 `f_locals` 不生效或行为飘忽的顽疾） |
| `f_globals` / `f_builtins` | 模块全局字典与内置命名空间字典 |
| `f_lasti` | 上一条执行指令在 `co_code` 中的字节偏移量（指令指针） |
| `f_lineno` | 当前正在执行的源码行号 |
| `f_back` | 指向调用方栈帧的链表指针（构成完整调用栈） |

!!! note "Python 3.11+ 为什么函数调用骤然变快？"

    在 Python 3.10 及以前，每次调用 Python 函数都要在堆上 `malloc` 一个完整的 `PyFrameObject` 并压入 C 调用栈。Python 3.11 起，CPython 做了两项大刀阔斧的改造：
    1. **轻量级内部帧 `_PyInterpreterFrame`**：直接从每个线程预分配的连续帧内存池中顺序切分，消除了昂贵的堆分配；只有当用户代码真正访问 `sys._getframe()`、调试器或产生异常回溯时，才**按需惰性包装**成 Python 可见的 `FrameObject`；
    2. **Python-to-Python 调用不消耗 C 栈帧**：解释器主循环内部直接切换帧指针继续执行，既大幅提升调用速度，也避免了浅递归触发 C 栈溢出。

```python
import inspect


def level_two(val):
    frame = inspect.currentframe()
    try:
        caller = frame.f_back
        assert frame.f_code.co_name == "level_two"
        assert caller is not None and caller.f_code.co_name == "level_one"
        assert frame.f_locals["val"] == 42
        assert caller.f_locals["step"] == 1
        return frame.f_lasti, frame.f_lineno
    finally:
        # 必须显式解除对 frame 的局部引用，避免帧自身形成短暂引用环
        del frame


def level_one():
    step = 1
    return level_two(42)


lasti, lineno = level_one()
assert lasti >= 0 and lineno > 0
print(f"level_two 执行位置: f_lasti={lasti}, f_lineno={lineno}")
```

### 2. 基于栈的指令求值过程

CPython 虚拟机是**基于栈（Stack-Based）**而非基于寄存器（Register-Based，如 LuaJIT、Dalvik/ART）的设计。绝大多数算术与逻辑指令不携带操作数地址，而是直接从求值栈顶部弹出输入、把计算结果压回栈顶。

以表达式 `a * b + c` 为例，假设 `a = 3, b = 4, c = 5`：

| 执行步骤 | 字节码指令（概念语义） | 求值栈状态（底 → 顶） | 说明 |
| :--- | :--- | :--- | :--- |
| 1 | 加载局部变量 `a`, `b` | `[3, 4]` | 按槽位索引 `O(1)` 压栈 |
| 2 | `BINARY_OP (*)` | `[12]` | 弹出 `4` 和 `3`，相乘后压回 `12` |
| 3 | 加载局部变量 `c` | `[12, 5]` | 将 `c` 压入栈顶 |
| 4 | `BINARY_OP (+)` | `[17]` | 弹出 `5` 和 `12`，相加后压回 `17` |
| 5 | `RETURN_VALUE` | `[]` | 弹出 `17` 作为函数返回值 |

栈式架构的优势是**编译器极简、指令编码短小紧凑、移植性强**；代价是相比寄存器虚拟机需要更多的数据搬运指令。Python 3.13/3.14 在此基础上进一步引入了**超级指令（Superinstructions）**（例如 `LOAD_FAST_BORROW_LOAD_FAST_BORROW` 一次加载两个局部变量）以及栈顶缓存优化来摊薄指令派发开销。

### 3. Python 3.11+ 零开销异常表（Zero-Cost Exception Handling）

在 Python 3.10 及以前，进入每一个 `try:` 代码块时，虚拟机都必须在运行时执行 `SETUP_FINALLY` 指令把异常处理器压入块栈（Block Stack），正常离开时再执行 `POP_BLOCK`——哪怕完全没有抛出异常，每次循环都要白白支付这两条指令的开销。

Python 3.11 引入了源自 JVM / C++ 的**零开销异常表（`co_exceptiontable`）**：

- **无异常的快乐路径（Happy Path）**：进入和离开 `try` 块**不执行任何额外指令**（真正零执行成本）；
- **发生异常的慢路径**：虚拟机拿着当前指令偏移量 `f_lasti`，去查编译期生成的静态表 `co_exceptiontable`，匹配到对应区间 `[start, end)` 后，直接把求值栈裁剪到目标深度并跳转到 `except`/`finally` 入口地址。

```python
import dis
import io
from contextlib import redirect_stdout


def safe_divide(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        return 0


buf = io.StringIO()
with redirect_stdout(buf):
    dis.dis(safe_divide)

output = buf.getvalue()
assert "ExceptionTable:" in output
assert "SETUP_FINALLY" not in output
assert len(safe_divide.__code__.co_exceptiontable) > 0
print(output)
```

在 Python 3.14 的反汇编输出中，可以看到 `try` 主体内部没有任何 `SETUP_*` 指令，而末尾清晰列出了 `ExceptionTable:`（例如 `L1 to L2 -> L3 [0]`），含义为：“若指令指针位于 `L1` 到 `L2` 之间发生异常，则清空至栈深 `0` 并直接跳转至 `L3` 的 `PUSH_EXC_INFO` 处理”。

---

## 四、用 `dis` 深度拆解真实字节码

标准库 `dis`（Disassembler）是观察 CPython 内部行为的显微镜。下面我们通过三个关键场景直击现代 CPython 字节码的真实开销。

### 1. 分支跳转与循环结构

观察带有条件判断的 `for` 循环，可以看到几个核心控制流指令：
- `GET_ITER`：在循环入口调用对象的迭代器协议；
- `FOR_ITER`：拉取下一项压栈，或在迭代耗尽时直接跳出循环体；
- `POP_JUMP_IF_FALSE`：弹出布尔条件，为假时跳过 `if` 分支；
- `JUMP_BACKWARD`：跳回循环头（同时充当异步信号检查、GIL 切换与自适应热循环计数的触发点！）。

```python
import dis
import io
from contextlib import redirect_stdout


def sum_even(nums):
    total = 0
    for x in nums:
        if x % 2 == 0:
            total += x
    return total


buf = io.StringIO()
with redirect_stdout(buf):
    dis.dis(sum_even)

text = buf.getvalue()
assert "FOR_ITER" in text
assert "JUMP_BACKWARD" in text
assert sum_even([1, 2, 3, 4, 5, 6]) == 12
print(text)
```

### 2. 变量查找开销对比：`LOAD_FAST` vs `LOAD_DEREF` vs `LOAD_GLOBAL`

在循环热点里，不同作用域的变量读取走的是完全不同的底层数据结构：

| 指令族 | 作用域类型 | 底层访问路径 | 相对速度 |
| :--- | :--- | :--- | :--- |
| `LOAD_FAST` / `LOAD_FAST_BORROW`（3.14+） | 函数局部变量 | 直接用编译期确定的数组索引 `fastlocals[i]` 访问；3.14 的 `BORROW` 变体甚至**免除了临时的引用计数加减** | **最快**（一次指针数组偏移） |
| `LOAD_DEREF` | 闭包 `cell` / `free` 变量 | 先查数组取出 `PyCellObject*`，再解引用 `cell->ob_ref` 取出真正对象 | **次快**（多一次指针间接寻址） |
| `LOAD_GLOBAL` | 全局变量 / 内置函数 | 先查模块 `globals` 字典，未命中再查 `builtins` 字典（虽有 3.11+ 内联缓存加速，但未特化或字典版本变更时仍需哈希查找） | **较慢**（字典查表 + 版本校验） |

下面这段基准脚本直接在热循环中对比三者的字节码与耗时差异：

```python
import dis
import timeit

GLOBAL_VAL = 1


def make_benchmarks():
    cell_val = 1

    def via_local(n):
        local_val = 1
        s = 0
        for _ in range(n):
            s += local_val
        return s

    def via_closure(n):
        s = 0
        for _ in range(n):
            s += cell_val
        return s

    def via_global(n):
        s = 0
        for _ in range(n):
            s += GLOBAL_VAL
        return s

    return via_local, via_closure, via_global


f_local, f_closure, f_global = make_benchmarks()

# 核实三者确实编译出了不同作用域的加载指令
local_ops = {ins.opname for ins in dis.get_instructions(f_local)}
closure_ops = {ins.opname for ins in dis.get_instructions(f_closure)}
global_ops = {ins.opname for ins in dis.get_instructions(f_global)}

assert any(op.startswith("LOAD_FAST") for op in local_ops)
assert "LOAD_DEREF" in closure_ops
assert "LOAD_GLOBAL" in global_ops

n = 200_000
t_local = timeit.timeit(lambda: f_local(n), number=5)
t_closure = timeit.timeit(lambda: f_closure(n), number=5)
t_global = timeit.timeit(lambda: f_global(n), number=5)

assert f_local(10) == f_closure(10) == f_global(10) == 10
print(f"local  (LOAD_FAST*) : {t_local * 1000:.2f} ms")
print(f"closure(LOAD_DEREF) : {t_closure * 1000:.2f} ms")
print(f"global (LOAD_GLOBAL): {t_global * 1000:.2f} ms")
```

这也是经典 Python 优化手法 **“循环外将高频全局函数/方法绑定到局部变量”**（如 `append = result.append` 或 `sqrt = math.sqrt`）在字节码层面的根本依据——把每次迭代的 `LOAD_GLOBAL` + `LOAD_ATTR` 降格为一次 `LOAD_FAST`。

### 3. 观察 PEP 659 自适应指令特化（`dis.dis(..., adaptive=True)`）

自 Python 3.11 起，CPython 解释器会在函数或循环变得“足够热”之后，悄悄将通用的多态字节码指令**原地改写（Quickening & Specialization）**为面向特定类型的专用指令（详细原理将在第 4 篇《自适应特化、微操作与 CPython JIT》深入剖析）。

现在，我们可以立刻用 `dis.dis(fn, adaptive=True, show_caches=True)` 亲眼见证一条通用加法指令 `BINARY_OP` 如何在运行几十次整数加法后自动进化为 `BINARY_OP_ADD_INT`：

```python
import dis


def add_pair(a, b):
    return a + b


before_ops = [ins.opname for ins in dis.get_instructions(add_pair, adaptive=True)]
assert "BINARY_OP" in before_ops

# 预热调用，触发 PEP 659 自适应特化器
for _ in range(100):
    add_pair(3, 5)

after_ops = [ins.opname for ins in dis.get_instructions(add_pair, adaptive=True)]
assert "BINARY_OP_ADD_INT" in after_ops

print("特化前指令:", before_ops)
print("特化后指令:", after_ops)
```

如果把上述预热输入换成浮点数 `add_pair(1.5, 2.5)` 或字符串 `add_pair("a", "b")`，你会看到它相应特化为 `BINARY_OP_ADD_FLOAT` 或 `BINARY_OP_ADD_UNICODE`；而如果随后传入混合类型导致类型守卫（Type Guard）反复失败，解释器又会优雅地回退到通用 `BINARY_OP`，保证语义 100% 正确。

---

## 练习与实战

### 练习 1：揭开闭包与作用域判定的静态真相

使用标准库 `symtable` 编写一个函数 `inspect_scopes(source: str) -> dict[str, dict[str, list[str]]]`，解析给定源码中**所有嵌套函数**的作用域信息，返回每个函数名对应的 `locals`、`frees`、`globals` 列表（按字母排序）。用包含外层函数、内层闭包及全局变量的测试代码验证输出，并解释为什么内层函数如果加上一句 `count = count + 1`（且没有 `nonlocal count`）会改变 `symtable` 中 `count` 的归类。

??? success "点击查看答案与解析"

    递归遍历 `symtable.SymbolTable.get_children()` 即可收集所有函数的静态符号分类。若在内层函数写入 `count = count + 1` 而未声明 `nonlocal count`，编译器会在符号表分析阶段直接把 `count` 划为该函数的 `local`（而不再是 `free`），从而导致运行时读取未绑定局部变量抛出 `UnboundLocalError`。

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

    info_ok = inspect_scopes(sample_ok)
    assert info_ok["inner"]["frees"] == ["count"]
    assert info_ok["inner"]["globals"] == ["SCALE"]

    info_bug = inspect_scopes(sample_bug)
    assert "count" in info_bug["inner"]["locals"]
    assert "count" not in info_bug["inner"]["frees"]
    print("正确闭包:", info_ok["inner"])
    print("缺 nonlocal:", info_bug["inner"])
    ```

### 练习 2：利用 `CodeType.replace()` 观察代码对象不可变性与常量替换

Python 的 `Code Object` 是不可变对象，但提供了 `.replace(**kwargs)` 方法用于构造派生代码对象。请编写实验代码：
1. 定义函数 `def price(qty): return qty * 100`；
2. 利用 `price.__code__.replace(co_consts=...)` 将常量池中的 `100` 替换为 `250`，生成新的代码对象；
3. 用 `types.FunctionType` 将新代码对象包装成新函数 `vip_price`，断言原函数 `price(3) == 300` 未被修改，而 `vip_price(3) == 750`。

??? success "点击查看答案与解析"

    需要注意 Python 3.14 引入了 `LOAD_SMALL_INT`（针对小整数 `0..255` 直接将立即数编码进指令参数而非放进 `co_consts`），而对于非小整数或大常量则存储在 `co_consts` 中。因此如果常量 `100` 被编码成了 `LOAD_SMALL_INT`，应选一个大于 `255` 的常量（如 `1000`）来观察 `co_consts` 替换，这也是亲自用 `dis` 验证字节码的价值所在！

    ```python
    import types


    def price(qty):
        return qty * 1000


    old_code = price.__code__
    assert 1000 in old_code.co_consts

    new_consts = tuple(2500 if c == 1000 else c for c in old_code.co_consts)
    new_code = old_code.replace(co_consts=new_consts)
    vip_price = types.FunctionType(new_code, price.__globals__, name="vip_price")

    assert price(3) == 3000
    assert vip_price(3) == 7500
    print(f"原函数 price(3)={price(3)} | 新函数 vip_price(3)={vip_price(3)}")
    ```

### 练习 3：观察自适应特化的“进化”与“去优化回退”

编写一段使用 `dis.get_instructions(fn, adaptive=True)` 的实验脚本：
1. 定义 `def combine(x, y): return x + y`；
2. 先用字符串连续调用 `100` 次，断言其字节码中的加法指令特化为了 `BINARY_OP_ADD_UNICODE`；
3. 随后交替传入整数和浮点数混合运算，或反复传入不匹配的自定义对象（如实现 `__add__` 的类）连续调用多次，观察指令是否从 `BINARY_OP_ADD_UNICODE` 发生重新特化或回退，打印整个生命周期中的指令变化。

??? success "点击查看答案与解析"

    当特化指令的守卫条件（例如“两个操作数均为 `str`”）连续多次失败时，自适应计数器会归零并重新触发特化器：如果新类型同样稳定（如 `int`）就改特化为 `BINARY_OP_ADD_INT`；如果是自定义对象或高度多态输入，则退回通用 `BINARY_OP`。

    ```python
    import dis


    def get_add_opcode(fn) -> str:
        for ins in dis.get_instructions(fn, adaptive=True):
            if ins.opname.startswith("BINARY_OP"):
                return ins.opname
        raise AssertionError("未找到 BINARY_OP 指令")


    class Box:
        def __init__(self, v):
            self.v = v

        def __add__(self, other):
            return Box(self.v + other.v)


    def combine(x, y):
        return x + y


    stage0 = get_add_opcode(combine)
    assert stage0 == "BINARY_OP"

    for _ in range(100):
        combine("py", "thon")
    stage1 = get_add_opcode(combine)
    assert stage1 == "BINARY_OP_ADD_UNICODE"

    # 切换为稳定整数输入，触发重新特化
    for _ in range(200):
        combine(10, 20)
    stage2 = get_add_opcode(combine)
    assert stage2 == "BINARY_OP_ADD_INT"

    # 切换为自定义类，触发去优化回退
    b1, b2 = Box(1), Box(2)
    for _ in range(200):
        combine(b1, b2)
    stage3 = get_add_opcode(combine)
    assert stage3 != "BINARY_OP_ADD_INT"

    print(f"初始: {stage0} -> 字符串预热: {stage1} -> 整数切换: {stage2} -> 自定义类: {stage3}")
    ```
