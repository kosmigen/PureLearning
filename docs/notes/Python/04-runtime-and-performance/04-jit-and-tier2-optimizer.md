# 自适应特化与实验性 JIT

本文梳理 CPython 3.11–3.14 的多层执行优化机制，包括动态分派的运行时成本、PEP 659 自适应特化解释器（Tier 1）、微操作与轨迹优化器（Tier 2）、PEP 744 实验性 Copy-and-Patch JIT 的构建与运行原理，以及不同 Python 运行时的评估方式。示例基于 Python 3.14.2（自适应字节码机制适用于 Python 3.11+）。

## 同一个加号，执行多次后有什么变化

CPython 会记录热点指令在运行期反复遇到的类型，为常见操作选择更具体的字节码实现。这种优化称为**自适应特化（Adaptive Specialization）**，它在没有启用 JIT 的标准 CPython 中也会生效。

在 Python 3.11+ 中可以通过 `dis.get_instructions(..., adaptive=True)` 观察这一变化（特化触发阈值与指令名随小版本可能调整）：

```python
import dis


def add(a, b):
    return a + b


def binary_ops() -> list[str]:
    return [
        ins.opname
        for ins in dis.get_instructions(add, adaptive=True)
        if "BINARY" in ins.opname
    ]


print("预热前:", binary_ops())
for i in range(5000):
    add(i, 1)
print("预热后:", binary_ops())
print("传入字符串:", add("a", "b"))
```

输出（Python 3.14.2）：

```text
预热前: ['BINARY_OP']
预热后: ['BINARY_OP_ADD_INT']
传入字符串: ab
```

连续传入整数后，通用指令 `BINARY_OP` 在原地改写为面向整数加法的 `BINARY_OP_ADD_INT`。随后传入字符串依然返回 `"ab"`，因为特化指令在执行前会做类型前提检查，条件不成立时自动退回通用逻辑，不改变语言语义。如果前两行输出相同，也不能据此推断 JIT 是否启用。

## 动态分派与属性查找的开销 { #_1 }

在 C、Rust、Go 等静态编译语言中，`a + b` 和 `obj.x` 在编译期就确定了内存布局与类型：前者往往对应单条 CPU `ADD` 指令，后者对应“基址加固定偏移”的内存读取。

在 Python 中，变量本身不携带类型，类型信息保存在堆对象的 `PyObject->ob_type` 字段上。编译 `def add(a, b): return a + b` 时，编译器只能发出通用的 `BINARY_OP (+)`。没有特化时，每次执行 `a + b` 都要经历完整的**动态分派（Dynamic Dispatch）**：

1. **读取对象类型指针**：分别获取 `Py_TYPE(a)` 与 `Py_TYPE(b)`；
2. **查询 C 类型槽位表**：检查 `a` 的 `tp_as_number` 是否非空，再取出函数指针 `nb_add`；
3. **处理子类优先与反向运算**：如果 `b` 是 `a` 的子类，或 `nb_add` 返回 `NotImplemented`，再查找 `b` 的 `tp_as_number->nb_add`（对应 `__radd__`）；
4. **间接调用与拆箱装箱**：通过函数指针跳转进入 `long_add`，再次校验两侧操作数类型、取出底层数字数组相加、分配新的结果对象并维护引用计数。

属性读取 `obj.x` 的通用路径（`LOAD_ATTR`）同样需要遵循完整的**描述符协议（Descriptor Protocol）**：先沿 `type(obj).__mro__` 逐层查找类字典确认 `x` 是否为数据描述符（同时定义 `__get__` 与 `__set__` / `__delete__`）；若不是，再去查实例字典 `obj.__dict__`；若未命中，再检查类字典中的非数据描述符或类属性；最后才回退到 `__getattr__` 钩子。

如果一个热点循环每次迭代处理的都是相同类型（例如 `total += price` 两侧始终为 `float`），重复执行上述通用查表流程就会构成主要开销。

## Tier 1 自适应特化解释器 { #tier-1pep-659 }

### 内联缓存与原地快速化

自 Python 3.11（PEP 659）起，代码对象（Code Object）的可特化指令（如 `BINARY_OP`、`LOAD_ATTR`、`CALL`、`LOAD_GLOBAL`）后面紧跟着若干个 2 字节的 **`CACHE` 槽位**，组成该指令专属的**内联缓存（Inline Cache, IC）**：

- **首个 `CACHE` 槽位**：保存自适应计数器（`counter`），控制触发特化的时机以及失败后的退避节奏；
- **后续 `CACHE` 槽位**：保存特化所需的元数据，例如类对象的版本标签（`tp_version_tag`）、全局或模块字典键版本（`dk_version`）、共享键字典中的固定值槽索引（`index`）等。

一条指令从通用走向特化的流程分为三步：

1. **预热与触发**：每次执行通用指令时递减计数器；计数器归零后调用 `_Py_Specialize_*` 检查当前操作数类型和对象布局。
2. **原地快速化（Quickening）**：若存在匹配的快速路径，解释器直接覆写 `co_code_adaptive` 中的操作码，并将版本号或槽位索引写入随后的 `CACHE` 槽位。
3. **守卫与快速执行**：下次执行到该偏移时，解释器直接进入特化分支，只做轻量级**守卫检查（Guard）**（如比较指针 `Py_IS_TYPE(left, &PyLong_Type)` 或比对 32 位版本号），命中后跳过通用查表直接运算。

Python 3.12–3.14 中常见的高频特化指令如下：

| 通用指令 | 典型特化指令（Python 3.12–3.14） | 省去的通用路径开销 |
| :--- | :--- | :--- |
| `BINARY_OP` | `BINARY_OP_ADD_INT`、`BINARY_OP_ADD_FLOAT`、`BINARY_OP_ADD_UNICODE`、`BINARY_OP_MULTIPLY_INT`、`BINARY_OP_SUBSCR_LIST_INT`（3.14 下标归入 `BINARY_OP`，3.12/3.13 为 `BINARY_SUBSCR_LIST_INT`） | 跳过 `tp_as_number` 查表、子类反射检查与通用分派，直接进入内联算术或列表索引路径 |
| `LOAD_ATTR`（属性） | `LOAD_ATTR_INSTANCE_VALUE`、`LOAD_ATTR_SLOT`、`LOAD_ATTR_MODULE`、`LOAD_ATTR_CLASS` | 校验 `tp_version_tag` 与键版本后，按缓存的 `index` 直接读取实例值数组或 `__slots__` 偏移，跳过描述符查找与哈希表探测 |
| `LOAD_ATTR`（方法调用） | `LOAD_ATTR_METHOD_WITH_VALUES`、`LOAD_ATTR_METHOD_NO_DICT`、`LOAD_ATTR_METHOD_LAZY_DICT` | 缓存类上的函数对象，直接将 `(function, self)` 推入求值栈，免去每次调用都分配临时 `bound method` 对象 |
| `CALL` | `CALL_PY_EXACT_ARGS`、`CALL_BUILTIN_FAST`、`CALL_LEN`、`CALL_ISINSTANCE` | 跳过通用参数解包与可调用性检查，直接建立 Python 栈帧或调用 C 内置函数 |
| `LOAD_GLOBAL` | `LOAD_GLOBAL_MODULE`、`LOAD_GLOBAL_BUILTIN` | 校验全局与内置字典版本号后按槽位索引读取指针，省去字符串哈希查找 |

### 去优化与调用点多态性

当特化指令的守卫检查失败（例如 `BINARY_OP_ADD_INT` 遇到 `str` 或自定义类，或类对象被动态修改导致 `tp_version_tag` 失效），解释器按以下路径保持语义正确：

1. **回退执行（Fallback）**：当前这次调用立即退回通用字节码逻辑执行，结果不受影响；
2. **扣减计数器**：守卫失败会扣减 `CACHE` 中的 `counter`；
3. **重新特化或去优化（Deoptimization）**：计数器归零后重新评估当前类型；如果该位置反复遇到不兼容类型或缺少对应特化（如自定义 `__add__`），指令退回通用形态，并采用**指数退避（Exponential Backoff）**拉长下次尝试特化的间隔，避免频繁特化与失效的抖动开销。

这也对应动态语言优化中的**调用点多态性（Call-Site Polymorphism）**概念：

- **单态（Monomorphic）**：同一字节码位置稳定接收同一种类型，内联缓存命中率最高。
- **多态（Polymorphic）**：同一位置在少数几种类型之间交替（如 `int` 与 `float` 混传），单槽内联缓存会频繁失配。
- **超态（Megamorphic）**：同一位置混杂大量无共同布局的不同类型，基本退回通用路径。

### 用 `dis` 观测特化、去优化与单态/多态差异

下面用标准库演示单态预热、属性与方法特化、自定义类触发去优化，以及单态循环与多态混杂循环的耗时对比：

```python
import dis
import io
import timeit


def add_pair(a, b):
    return a + b


def opnames(fn) -> list[str]:
    return [ins.opname for ins in dis.get_instructions(fn, adaptive=True)]


before = opnames(add_pair)
for _ in range(20):
    add_pair(10, 20)
after_int = opnames(add_pair)

# 属性与方法调用特化
class Point:
    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y

    def norm2(self) -> int:
        return self.x * self.x + self.y * self.y


def read_point(p: Point) -> int:
    return p.x + p.norm2()


pt = Point(3, 4)
for _ in range(30):
    read_point(pt)
point_ops = opnames(read_point)

# 查看带 CACHE 槽位的反汇编
buf = io.StringIO()
dis.dis(add_pair, file=buf, adaptive=True, show_caches=True)
has_cache_slots = "CACHE" in buf.getvalue()

# 用自定义类触发去优化
class CustomNum:
    __slots__ = ("val",)

    def __init__(self, val: int) -> None:
        self.val = val

    def __add__(self, other: "CustomNum") -> "CustomNum":
        return CustomNum(self.val + other.val)


c1, c2 = CustomNum(1), CustomNum(2)
for _ in range(120):
    add_pair(c1, c2)
after_deopt = opnames(add_pair)

print("特化前:", before)
print("单态特化后:", after_int)
print("包含 CACHE 槽位:", has_cache_slots)
print("去优化后:", after_deopt)
print("属性与方法特化:", point_ops)
```

在 Python 3.14.2 下的输出：

```text
特化前: ['RESUME', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'BINARY_OP', 'RETURN_VALUE']
单态特化后: ['RESUME_CHECK', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'BINARY_OP_ADD_INT', 'RETURN_VALUE']
包含 CACHE 槽位: True
去优化后: ['RESUME_CHECK', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'BINARY_OP', 'RETURN_VALUE']
属性与方法特化: ['RESUME_CHECK', 'LOAD_FAST_BORROW', 'LOAD_ATTR_INSTANCE_VALUE', 'LOAD_FAST_BORROW', 'LOAD_ATTR_METHOD_WITH_VALUES', 'CALL_PY_EXACT_ARGS', 'BINARY_OP_ADD_INT', 'RETURN_VALUE']
```

继续对比完全相同的累加循环在单态 `float` 列表与 `float`/`int` 交替列表上的运行差异：

```python
import timeit


def sum_values(items: list) -> float:
    acc = 0.0
    for x in items:
        acc = acc + x
    return acc


def sum_values_poly(items: list) -> float:
    acc = 0.0
    for x in items:
        acc = acc + x
    return acc


mono_data = [float(i) for i in range(4_000)]
poly_data = [float(i) if i % 2 == 0 else i for i in range(4_000)]

t_mono = min(timeit.repeat(lambda: sum_values(mono_data), repeat=5, number=80))
t_poly = min(timeit.repeat(lambda: sum_values_poly(poly_data), repeat=5, number=80))

print(f"单态 float 循环: {t_mono * 1000:.2f} ms")
print(f"多态混杂循环   : {t_poly * 1000:.2f} ms (比值 {t_poly / t_mono:.2f}x)")
```

单态列表能稳定命中 `BINARY_OP_ADD_FLOAT`，而 `float` 与 `int` 交替列表会反复触发守卫失败和通用路径回退，耗时明显高于单态版本。

面向 PEP 659 的编码建议：

1. **保持热点路径输入类型稳定**：在高频数值循环入口处统一转换类型（例如全部转为 `float`），避免在热循环中混装 `int`、`float`、`Decimal` 或 `None`。
2. **固定实例属性布局**：在 `__init__` 中按一致顺序初始化所有实例属性，避免在运行期随机给部分实例动态新增属性，也不要频繁在运行期给类打猴子补丁（Monkey Patch），以免刷新 `tp_version_tag` 使已缓存指令失效。
3. **热点路径避免过度泛化的超态包装**：若单个工具函数在热点循环里高频处理十几种完全不同的对象类型，按类型拆分成专用函数更容易保持单态特化。

## Tier 2 微操作与轨迹优化器 { #tier-2micro-ops-uops }

### 单字节码特化的边界局限

Tier 1 特化以单条字节码为单位，无法消除跨字节码的重复检查。以一段简单循环为例：

```python
total = 0
for i in range(n):
    total = total + i + 1
```

即使两条加法都已特化为 `BINARY_OP_ADD_INT`，每一轮迭代依然存在跨指令冗余：

1. 计算 `total + i` 时检查 `total` 和 `i` 是否为 `int`，产出临时整数 `tmp`；
2. 紧接着计算 `tmp + 1` 时，又重新检查 `tmp` 和常量 `1` 是否为 `int`，尽管上一条指令刚确保了 `tmp` 的类型；
3. 如果循环内连续访问同一个对象的多个属性或同一全局函数，每条 `LOAD_ATTR` / `LOAD_GLOBAL` 都会重复核对相同的类型或字典版本号。

### 微操作拆解与跨字节码优化

CPython 3.13/3.14 引入了 **Tier 2 微操作轨迹优化器（uops Trace Optimizer）**，将粗粒度特化字节码拆解为更细的原子微操作（Micro-ops / uops）。例如，`LOAD_ATTR_INSTANCE_VALUE` 可以拆分为：

- `_GUARD_TYPE_VERSION`：校验对象类型版本标签；
- `_GUARD_DICT_VERSION`：校验实例字典键版本；
- `_LOAD_ATTR_INSTANCE_VALUE`：按固定槽位索引直接读取属性指针。

当某段热点循环（由反向跳转 `JUMP_BACKWARD` 计数器识别）达到 Tier 2 阈值时，**轨迹投影器（Trace Projector）**沿热路径把连续的特化字节码拆解并展平，构建成线性微操作序列（封装在 `_PyExecutorObject` 中），并可跨过函数调用边界将小型被调函数内联进同一条轨迹。

随后，Tier 2 的抽象解释器对线性微操作序列执行轻量级前向优化 Pass：

```mermaid
flowchart TB
    subgraph Before["拆解后的原始 uops 序列"]
        U1["_GUARD_BOTH_INT (total, i)"] --> U2["_BINARY_OP_ADD_INT -> tmp"]
        U2 --> U3["_GUARD_BOTH_INT (tmp, 1)  冗余守卫"]
        U3 --> U4["_BINARY_OP_ADD_INT -> total"]
    end
    subgraph After["Tier 2 抽象解释器优化后"]
        O1["_GUARD_BOTH_INT (total, i)"] --> O2["_BINARY_OP_ADD_INT -> tmp"]
        O2 --> O3["_BINARY_OP_ADD_INT (tmp, 1) -> total"]
    end
    Before -->|"守卫消除与常量类型传播"| After
```

核心优化手段包括：

1. **冗余守卫消除（Guard Elimination）**：抽象解释器跟踪每个局部变量与求值栈槽的抽象类型。若前面的守卫或操作已确定某个对象类型为 `int`（或确定对象类型版本在两次属性读取之间未被修改），后续重复的 `_GUARD_*` 微操作会被直接移除。
2. **常量传播与折叠（Constant Propagation & Folding）**：`LOAD_CONST` 字面量及经验证的稳定全局绑定（如内置 `len`、`range`）可直接固化到轨迹常量中，免去循环内查表。
3. **跨调用内联（Trace Inlining）**：沿 `CALL_PY_EXACT_ARGS` 进入被调函数，削减栈帧切换开销，并为后续版本的逃逸分析与数值拆箱（Unboxing）提供中间表示（IR）基础。
4. **侧出口（Side Exit）兜底**：任何保留下来的 `_GUARD_*` 在运行期校验失败时，执行流立即经由侧出口重建栈帧状态，准确切回 Tier 1 解释器对应的字节码位置继续执行，保证 Python 的动态语义不变。

需要说明的是，Tier 2 的内部微操作集合、触发阈值与优化 Pass 属于 CPython 实现细节，在 3.13、3.14 及后续版本中仍在持续演进。

## 实验性 Copy-and-Patch JIT { #pep-744copy-and-patch-jit }

### 为什么采用 Copy-and-Patch 而非内嵌 LLVM

与 JVM HotSpot C2、V8 TurboFan 或 PyPy 不同，CPython 在 PEP 744 中选择了 **Copy-and-Patch** 架构（由 Fredrik Kjolstad 与 Haoran Xu 在 OOPSLA 2021 提出），主要出于三项工程约束：

- **体积与依赖**：在解释器中内嵌完整 LLVM 会显著增加二进制发行包体积与跨平台打包维护成本；
- **编译延迟与内存**：运行期构建 SSA、执行图着色寄存器分配等重型编译步骤会带来较高预热延迟和内存开销，不适合大量短生命周期脚本与 CLI 工具；
- **维护规模**：CPython 需要同时支持 `x86_64`、`aarch64` 与 Linux、macOS、Windows，运行期编译器越精简越易于长期维护。

Copy-and-Patch 把重型编译工作提前到 **CPython 发行版构建期**，运行期不再依赖 LLVM：

```mermaid
flowchart TB
    subgraph BuildTime["构建期（编译 CPython 时执行一次）"]
        CDef["bytecodes.c 中的微操作 C 实现"] --> Clang["Clang / LLVM 离线编译优化"]
        Clang --> Stencil["生成各架构机器码模板 Stencils（含重定位空洞）"]
    end
    subgraph RunTime["运行期（无需 LLVM 依赖）"]
        Trace["Tier 2 优化后的 uops 轨迹"] --> Alloc["申请可执行内存页"]
        Stencil -.->|"按序列 memcpy 机器码模板"| Alloc
        Alloc --> Patch["修补空洞（填入具体常量、指针与跳转地址）"]
        Patch --> Exec["CPU 直接执行原生机器码"]
    end
```

1. **构建期离线生成模板（Stencil Generation）**：构建 CPython 时，构建脚本用 Clang/LLVM 将每个微操作的 C 实现离线编译为目标架构的优化机器码片段（**Stencil**），把运行期才能确定的指针、常量、下一模板跳转地址和侧出口地址标记为**空洞（Holes / Relocations）**，生成静态头文件编入二进制。
2. **运行期拼装（Copy & Patch）**：用户运行 Python 时不需要安装 LLVM。Tier 2 生成热点 uop 轨迹后，JIT 仅做两步：将各 uop 对应的机器码模板依次 `memcpy` 到可执行内存页（Copy），再按空洞偏移表填入真实常量、指针和跳转地址（Patch）。运行期编译核心代码精简，单条轨迹编译耗时在微秒级。

### 构建开关、运行期控制与 `sys._jit` 探测

截至 Python 3.13 / 3.14，Copy-and-Patch JIT 仍处于**实验阶段（Experimental）**，标准发行版默认不激活，可通过构建参数与环境变量控制：

- **源码构建参数**：
  - `./configure --enable-experimental-jit`：编入 JIT 且默认开启；
  - `./configure --enable-experimental-jit=yes-off`：编入 JIT 但默认关闭，允许运行期按需打开。
- **运行期环境变量**：
  - `PYTHON_JIT=1 python app.py`：在支持 JIT 的构建中启用；
  - `PYTHON_JIT=0 python app.py`：强制禁用，用于 A/B 基准回归对比或排查问题。
- **Python 3.14 诊断接口 `sys._jit`**：用于区分“构建是否包含 JIT”（`is_available()`）、“当前是否启用”（`is_enabled()`）以及“当前执行帧是否正运行在 JIT 代码中”（`is_active()`）。该模块带下划线前缀，属于内部诊断接口，跨次版本可能变动。

```python
import platform
import sys


def inspect_jit_status() -> dict[str, object]:
    jit_mod = getattr(sys, "_jit", None)
    if jit_mod is None:
        return {
            "python_version": platform.python_version(),
            "jit_api_present": False,
            "available": False,
            "enabled": False,
            "active": False,
        }
    return {
        "python_version": platform.python_version(),
        "jit_api_present": True,
        "available": bool(jit_mod.is_available()),
        "enabled": bool(jit_mod.is_enabled()),
        "active": bool(jit_mod.is_active()),
    }


for k, v in inspect_jit_status().items():
    print(f"{k:<18}: {v}")
```

在标准 Python 3.14.2（未编译 JIT）构建下的输出：

```text
python_version    : 3.14.2
jit_api_present   : True
available         : False
enabled           : False
active            : False
```

### 不同负载对 Tier 2 与 JIT 的适配度

> 在 Python 3.13/3.14 阶段，实验性 Copy-and-Patch JIT 仍处于持续完善优化 Pass 的阶段。综合基准测试中其相对纯 Tier 1 解释器的整体提升幅度温和，收益高度依赖负载特征。

| 负载类型 | 对 Tier 2 / JIT 的友好度 | 原因说明 |
| :--- | :--- | :--- |
| 长耗时纯 Python 算术与状态机循环（单态类型稳定） | 高 | 迭代次数远超预热阈值，守卫消除与机器码执行可摊销编译成本 |
| 高频纯 Python 属性访问与小函数调用 | 中高 | 轨迹内联与版本守卫消除可削减调度和栈帧开销 |
| 短生命周期 CLI 或脚本（数十毫秒退出） | 低（可能负收益） | 轨迹未预热完成程序即退出，额外付出跟踪成本 |
| 网络 / 数据库 I/O 密集型 Web 服务 | 极低 | 绝大部分耗时在系统调用等待与序列化，优化字节码循环对端到端延迟影响有限 |
| 重度 NumPy / PyTorch / Polars 数值负载 | 极低 | 核心计算位于 C/C++/Rust/CUDA 内核，Python 侧仅承担少量编排工作 |

## 对比不同运行时 { #python }

评估替换运行时或引入原生扩展时，需要固定输入与依赖，分开测量**启动阶段、预热阶段和稳定运行阶段**的耗时，短脚本与常驻服务往往会得出不同结论：

| 方案 | 选型前先确认 | 基准测试关注点 |
| :--- | :--- | :--- |
| CPython（标准 / 实验性 JIT） | 解释器版本、构建参数、`sys._jit` 可用与启用状态 | 保存相同输入在 `PYTHON_JIT=0` 与 `PYTHON_JIT=1` 下的对照结果 |
| PyPy | 项目依赖的 C 扩展是否兼容（尤其是 C-API 重度依赖库） | 分开统计冷启动、预热期、稳定吞吐与内存占用 |
| GraalPy | Java 生态互操作需求及第三方 Python 包兼容性 | 将 JVM 初始化与跨语言调用成本计入端到端耗时 |
| CPython + 原生扩展 | 剖析后的热点占比、边界传参与数据复制成本 | 分别测量逐项细粒度调用与批量粗粒度调用 |

当火焰图显示主要耗时位于网络或数据库等待时，更换解释器对总耗时改善甚微。若纯 Python 计算占比确实较高，可以先估算[原生扩展的理论收益](06-native-extensions-and-pyo3.md)，再决定继续留在纯 Python、切换运行时还是将热点下沉至原生代码。

## 习题

??? question "习题 1：观测容器下标读取与内置 `len()` 的自适应特化"

    编写一段使用标准库 `dis` 的脚本，定义函数 `def head_plus_len(items: list[int]) -> int: return items[0] + len(items)`：

    1. 打印调用前该函数的自适应字节码指令列表；
    2. 传入 `list[int]` 预热 30 次后再次打印自适应字节码指令列表，识别其中发生特化的指令及其作用。

    ??? note "参考解答"

        在 Python 3.12–3.14 中，`len(items)` 会触发全局内置查找特化（`LOAD_GLOBAL_BUILTIN`）和专用内置调用特化（`CALL_LEN`）；下标读取 `items[0]` 会特化为针对 `list` 整数下标的快速指令（Python 3.14 中为 `BINARY_OP_SUBSCR_LIST_INT`，3.12/3.13 中为 `BINARY_SUBSCR_LIST_INT`）；整数加法特化为 `BINARY_OP_ADD_INT`：

        ```python
        import dis


        def head_plus_len(items: list[int]) -> int:
            return items[0] + len(items)


        def get_ops(fn) -> list[str]:
            return [ins.opname for ins in dis.get_instructions(fn, adaptive=True)]


        before = get_ops(head_plus_len)

        sample = [42, 7, 9]
        for _ in range(30):
            head_plus_len(sample)

        after = get_ops(head_plus_len)
        print("预热前:", before)
        print("预热后:", after)
        ```

        输出（Python 3.14.2）：

        ```text
        预热前: ['RESUME', 'LOAD_FAST_BORROW', 'LOAD_SMALL_INT', 'BINARY_OP', 'LOAD_GLOBAL', 'LOAD_FAST_BORROW', 'CALL', 'BINARY_OP', 'RETURN_VALUE']
        预热后: ['RESUME_CHECK', 'LOAD_FAST_BORROW', 'LOAD_SMALL_INT', 'BINARY_OP_SUBSCR_LIST_INT', 'LOAD_GLOBAL_BUILTIN', 'LOAD_FAST_BORROW', 'CALL_LEN', 'BINARY_OP_ADD_INT', 'RETURN_VALUE']
        ```

??? question "习题 2：验证运行期动态修改类属性使 `LOAD_ATTR_INSTANCE_VALUE` 失效"

    定义一个含实例属性 `value` 的普通类 `Metric` 及读取函数 `def read_value(m): return m.value`：

    1. 预热 `read_value(m)` 使其特化为 `LOAD_ATTR_INSTANCE_VALUE`；
    2. 在运行期动态给 `Metric.value` 绑定一个 `@property`（返回 `self.__dict__["value"] * 100`）；
    3. 观察第一次调用是否立即返回新结果，以及继续调用 120 次后字节码变成了什么指令，并解释底层原因。

    ??? note "参考解答"

        给类动态挂载属性时，CPython 内部会调用 `PyType_Modified()` 递增类的 `tp_version_tag`。下一次执行 `LOAD_ATTR_INSTANCE_VALUE` 时版本号守卫立刻失败，马上回退到完整的描述符协议路径（数据描述符优先级高于实例 `__dict__`），随后在多次调用后重新特化为 `LOAD_ATTR_PROPERTY`：

        ```python
        import dis


        class Metric:
            def __init__(self, value: int) -> None:
                self.value = value


        def read_value(m: Metric) -> int:
            return m.value


        def get_ops(fn) -> list[str]:
            return [ins.opname for ins in dis.get_instructions(fn, adaptive=True)]


        m = Metric(10)
        for _ in range(30):
            read_value(m)
        print("修改类之前:", get_ops(read_value))

        # 动态挂载数据描述符
        Metric.value = property(lambda self: self.__dict__["value"] * 100)  # type: ignore[assignment]
        print("修改后首次返回值:", read_value(m))

        for _ in range(120):
            read_value(m)
        print("修改类并重新预热后:", get_ops(read_value))
        ```

        输出（Python 3.14.2）：

        ```text
        修改类之前: ['RESUME_CHECK', 'LOAD_FAST_BORROW', 'LOAD_ATTR_INSTANCE_VALUE', 'RETURN_VALUE']
        修改后首次返回值: 1000
        修改类并重新预热后: ['RESUME_CHECK', 'LOAD_FAST_BORROW', 'LOAD_ATTR_PROPERTY', 'RETURN_VALUE']
        ```

??? question "习题 3：三种生产场景下的运行时与优化策略评审"

    结合 Tier 1/2、Copy-and-Patch JIT、PyPy 与原生扩展的适用条件，对以下三个优化提案给出建议并说明理由：

    1. **场景 A**：一个 FastAPI 订单网关，P99 延迟 `180 ms`，剖析显示 `155 ms` 耗在 PostgreSQL 查询与下游 gRPC 调用。团队提议切换到启用实验性 JIT 的 CPython 或 PyPy。
    2. **场景 B**：一个离线金融蒙特卡洛定价脚本，4,000 行纯 Python 状态机与数值迭代，几乎不依赖第三方 C 扩展，单次运行 12 分钟，团队暂无 C/Rust 人力。
    3. **场景 C**：一个供下游数据科学用户通过 `pip` 安装的开源日志解析库，需兼容标准 CPython 3.12–3.14 并与 Pandas/Polars 协作，其中二进制与正则解析函数占 85% CPU。

    ??? note "参考解答"

        1. **场景 A（I/O 占比 86%）——不建议更换运行时或依赖 JIT**：
           按 Amdahl 定律，即便将剩余 `25 ms` 的 Python 执行耗时压至零，端到端 P99 仍停留在 `155 ms` 左右；若切到 PyPy，还会失去 `uvloop`、`asyncpg`、`pydantic-core` 等现代 C/Rust 扩展的速度优势。应优先优化 SQL 索引、消除 N+1 查询、并发聚合下游 gRPC 调用并合理配置连接池与缓存。
        2. **场景 B（长耗时、无重度 C 扩展依赖的纯 Python 计算）——优先评估 PyPy 或 NumPy 向量化**：
           无重度 C 扩展依赖的长时运行纯 Python 计算适合先用 PyPy 做基准验证，分别记录启动、预热与稳定运行耗时并核对结果一致性；如果核心采样与路径计算可以矩阵化，也可优先评估使用 NumPy 向量化改写热循环。
        3. **场景 C（面向标准 CPython 生态的开源包，单一热点占 85% CPU）——保持 CPython 基座，用 Rust（PyO3 + maturin）或 Cython 下沉解析内核**：
           开源库无法要求下游用户更换 Python 解释器。应以批量接口将日志缓冲一次性传入原生扩展处理，配套结果一致性测试，并将跨语言转换、多平台打包与维护成本纳入权衡。

## 参考资料

- [PEP 659 — Specializing Adaptive Interpreter](https://peps.python.org/pep-0659/)
- [PEP 744 — JIT Compilation](https://peps.python.org/pep-0744/)
- [Python 官方文档：`dis` — Python 字节码反汇编器](https://docs.python.org/3/library/dis.html)
- [Python 官方文档：What's New In Python 3.14](https://docs.python.org/3/whatsnew/3.14.html)
- [Haoran Xu & Fredrik Kjolstad (OOPSLA 2021): Copy-and-Patch Compilation](https://dl.acm.org/doi/10.1145/3485513)
