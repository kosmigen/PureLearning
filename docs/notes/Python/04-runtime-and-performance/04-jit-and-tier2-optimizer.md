# 自适应特化、微操作与 CPython JIT

长期以来，CPython 给工程师留下的印象是一台“逐条解释通用字节码的慢速虚拟机”。但在 Python 3.11 到 3.14 的连续演进中，CPython 核心团队（Faster CPython 项目）在不破坏 Python 动态语义与 C-API 生态的前提下，逐步构建起了一套**分层优化执行架构**：

- **Tier 1**：PEP 659 **自适应特化解释器（Specializing Adaptive Interpreter）**（Python 3.11+ 全面启用）；
- **Tier 2**：基于**微操作（Micro-ops / uops）的轨迹优化器（Trace Optimizer）**（Python 3.13/3.14 持续完善）；
- **Native Backend**：PEP 744 **Copy-and-Patch JIT 编译器**（Python 3.13/3.14 实验性编译后端）。

理解这三层架构的工作机制与边界条件，不仅能让你看透现代 Python 为什么越来越快，也能帮助你在日常开发中写出对内联缓存和 JIT 更“友好”的高性能代码，并在需要更极致性能时理性权衡 CPython、PyPy、GraalPy 与原生扩展。

```mermaid
flowchart LR
    Code["通用字节码\n(BINARY_OP / LOAD_ATTR / CALL)"] -->|"预热计数达阈值\n原地快速化 (Quickening)"| Tier1["Tier 1 自适应特化解释器\n(PEP 659 Inline Cache)\nBINARY_OP_ADD_INT / LOAD_ATTR_INSTANCE_VALUE"]
    Tier1 -->|"守卫失败 (Guard Miss)\n去优化回退"| Code
    Tier1 -->|"热循环反向跳转达阈值\n跟踪并拆解为微操作轨迹"| Tier2["Tier 2 微操作优化器\n(uops Trace Optimizer)\n守卫消除 / 常量传播"]
    Tier2 -->|"拷贝 Stencil 机器码模板\n+ 填入地址与常量补丁"| JIT["PEP 744 Copy-and-Patch JIT\n原生机器码直接执行"]
    JIT -->|"侧出口 (Side Exit)\n动态类型突变时安全回退"| Tier1
```

---

## 为什么动态语言的通用字节码执行慢？

在静态编译语言（如 C、Rust、Go）中，表达式 `a + b` 或成员访问 `obj.x` 在编译期就已确定确切的内存布局与类型：`a + b` 往往直接编译为一条 CPU 的 `ADD` 指令，`obj.x` 直接编译为“基址寄存器 + 固定字节偏移”的一次内存读取。

而在 Python 中，变量本身不携带类型，类型信息挂在堆上的每个对象实例（`PyObject->ob_type`）上。因此编译器在编译 `def add(a, b): return a + b` 时，只能生成一条**通用字节码 `BINARY_OP (+)`**。在没有特化优化的传统解释循环中，每执行一次 `a + b` 都要经历漫长的**动态分派（Dynamic Dispatch）**：

1. **取对象类型指针**：分别读取 `Py_TYPE(a)` 与 `Py_TYPE(b)`；
2. **查 C 类型虚表（Slot Table）**：检查 `a` 的类型结构体 `tp_as_number` 是否非空，再取出函数指针 `nb_add`；
3. **处理反射与子类优先级**：如果 `b` 是 `a` 的子类，或者 `nb_add` 返回 `NotImplemented`，还要查 `b` 的 `tp_as_number->nb_add`（对应 `__radd__`）；
4. **间接函数调用与拆箱/装箱**：通过函数指针跳转进入 `long_add`，在内部再次校验两个操作数都是 `int`，取出底层数字数组相加，分配新的结果 `PyLongObject`，并维护引用计数。

属性访问 `obj.x` 的通用路径（`LOAD_ATTR`）甚至更复杂：它必须遵循完整的**描述符协议（Descriptor Protocol）**——先沿 `type(obj).__mro__` 逐层查找类字典判断 `x` 是否是数据描述符（同时定义了 `__get__` 和 `__set__` / `__delete__`）；若不是，再去查实例字典 `obj.__dict__`；若仍未命中，再回看类字典中是否存在非数据描述符（如普通方法函数）或类属性；最后还要检查 `__getattr__` 钩子。

!!! note "慢的根源不是解释循环本身，而是重复的动态查找"

    真实业务程序虽然使用了动态类型语言，但在绝大多数热点代码位置（Call Site），**实际流经的类型几乎是不变的**——某个循环里的 `total += price` 连续执行一百万次，可能 100% 都是 `float + float`；`point.x` 连续访问一百万次，每次拿到的都是同一个 `Point` 类的实例属性。把每次都要重复做的“类型查表与描述符解析”缓存下来，就是自适应特化解释器的出发点。

---

## Tier 1：自适应特化解释器（PEP 659）

Python 3.11 正式引入了 **PEP 659（Specializing Adaptive Interpreter）**，并在 3.12–3.14 中持续扩充特化指令家族与优化缓存结构。它的核心思路非常朴素：**既然运行前不知道类型，那就边跑边观察，一旦发现某条指令的类型稳定，就原地把它替换成专属的“特化指令”**。

### 指令预热、快速化（Quickening）与内联缓存

在 CPython 3.11+ 中，代码对象（`Code Object`）的字节码并不是紧密挤在一起的纯指令流，而是在可特化指令（如 `BINARY_OP`、`LOAD_ATTR`、`CALL`、`LOAD_GLOBAL`、`BINARY_SUBSCR` 等）之后，紧跟着若干个固定长度（每个 2 字节）的 **`CACHE` 槽位**。这些 `CACHE` 槽位构成该指令专属的**内联缓存（Inline Cache, IC）**：

- **第一个 `CACHE` 槽位**：存放**自适应计数器（`counter`）**，控制何时触发特化以及特化失败后的退避节奏；
- **后续 `CACHE` 槽位**：存放特化所需的元数据——例如类对象的版本标签（`tp_version_tag`）、模块/全局字典键版本（`dk_version`）、共享键字典中的固定值槽索引（`index`）等。

当函数刚开始执行时，所有可特化指令都处于通用形态：

1. **预热与触发**：每执行一次通用指令，其 `CACHE` 中的计数器递减；当计数器降到触发阈值时，解释器调用对应的 `_Py_Specialize_*` 函数，检查当前实际操作数的类型与对象布局。
2. **原地快速化（Quickening）**：若满足某个快速路径的条件，解释器会**直接覆写 `co_code_adaptive` 中的操作码**，同时把类型版本标签、属性索引等写入紧随其后的 `CACHE` 槽位。
3. **快速路径执行**：下次执行到同一字节码偏移时，虚拟机直接派发到特化指令的 `case` 分支。特化指令只做极廉价的**守卫检查（Guard）**（例如直接比较指针 `Py_IS_TYPE(left, &PyLong_Type)` 或比对 32 位整数版本号），命中后跳过全部通用查表逻辑，直达核心操作。

常见的高频特化家族对照如下：

| 通用指令 | 典型特化指令（Python 3.12–3.14） | 快速路径省去了什么开销？ |
| :--- | :--- | :--- |
| `BINARY_OP` | `BINARY_OP_ADD_INT`、`BINARY_OP_ADD_FLOAT`、`BINARY_OP_ADD_UNICODE`、`BINARY_OP_MULTIPLY_INT` | 跳过 `tp_as_number` 虚表查表、子类反射检查与通用分派，直接调用内联整数/浮点运算 |
| `LOAD_ATTR` | `LOAD_ATTR_INSTANCE_VALUE`、`LOAD_ATTR_SLOT`、`LOAD_ATTR_MODULE`、`LOAD_ATTR_CLASS` | 校验 `tp_version_tag` 与键版本后，直接按固定 `index` 偏移从实例值数组或 `__slots__` 槽位读取指针，跳过描述符与字典哈希查找 |
| `LOAD_ATTR`（方法调用） | `LOAD_ATTR_METHOD_WITH_VALUES`、`LOAD_ATTR_METHOD_NO_DICT`、`LOAD_ATTR_METHOD_LAZY_DICT` | 缓存类上的函数对象，直接把 `(function, self)` 推入求值栈，**免去每次调用都临时创建 `bound method` 对象的堆分配开销** |
| `CALL` | `CALL_PY_EXACT_ARGS`、`CALL_BUILTIN_FAST`、`CALL_LEN`、`CALL_ISINSTANCE` | 跳过通用参数解包与可调用对象类型检查，直接推入新 Python 栈帧或直接执行 C 内置快速路径 |
| `LOAD_GLOBAL` | `LOAD_GLOBAL_MODULE`、`LOAD_GLOBAL_BUILTIN` | 校验全局与内置字典版本号后，按缓存索引直接读取槽位指针，省去字符串哈希查找 |

### 去优化（Deoptimization）与单态 / 多态陷阱

特化指令并不是一劳永逸的。如果在某次调用中，守卫检查失败（例如 `BINARY_OP_ADD_INT` 突然遇到了两个 `str` 或 `float`，或者某个类在运行期被动态修改了属性导致 `tp_version_tag` 递增失效），解释器必须保证语义绝对正确：

1. **回退执行（Fallback）**：当前这一次执行立即跳转回通用指令逻辑，不会报错、不会丢结果；
2. **扣减缓存计数**：每次守卫失败都会扣减该指令的 `counter`；
3. **重新特化或去优化（Deoptimization）**：当失败累计到计数器归零时，解释器会再次尝试根据当前类型重新特化；如果该位置不断出现不兼容类型或没有对应特化（如自定义类的 `__add__`），指令就会**去优化回退为通用指令**，同时采用**指数退避（Exponential Backoff）**拉长下次尝试特化的间隔，避免陷入“反复特化 → 反复失败”的抖动损耗。

这就引出了动态语言性能优化中的一个经典概念——**调用点多态性（Call-Site Polymorphism）**：

- **单态（Monomorphic）**：某条指令点始终只遇到一种固定类型（如永远是 `int + int` 或同一个 `Order` 类的属性读取）。内联缓存命中率接近 `100%`，Tier 1 收益最大化。
- **多态（Polymorphic）**：指令点交替出现少数几种类型（如 `int` 与 `float` 混传，或两三个无共同布局的鸭子类型对象交替传入）。单槽内联缓存会频繁失效、触发回退与重新特化抖动。
- **超态（Megamorphic）**：指令点混杂大量不同类型或自定义动态类型，缓存几乎永远失配，退回纯通用字节码路径。

### 实测：用 `dis.dis(..., adaptive=True)` 亲眼观测特化与去优化

Python 3.11+ 的 `dis` 模块新增了两个关键参数：`adaptive=True`（显示经过运行时原地改写后的实际特化指令）与 `show_caches=True`（显示指令后面的 `CACHE` 槽位及计数器变化）。下面的脚本完全基于标准库，在 Python 3.14 上实测单态特化、方法调用特化、多态冲击与去优化全过程：

```python
import dis
import io
import timeit


def add_pair(a, b):
    return a + b


def opnames(fn) -> list[str]:
    return [ins.opname for ins in dis.get_instructions(fn, adaptive=True)]


# 1. 刚定义完成：通用字节码 BINARY_OP
before = opnames(add_pair)
assert "BINARY_OP" in before

# 2. 单态预热（持续传入 int）：原地快速化为 BINARY_OP_ADD_INT
for _ in range(10):
    add_pair(10, 20)
after_int = opnames(add_pair)
assert "BINARY_OP_ADD_INT" in after_int

# 3. 验证属性读取与方法调用特化
class Point:
    def __init__(self, x: int, y: int) -> None:
        self.x = x
        self.y = y

    def norm2(self) -> int:
        return self.x * self.x + self.y * self.y


def read_point(p: Point) -> int:
    return p.x + p.norm2()


pt = Point(3, 4)
for _ in range(20):
    read_point(pt)

point_ops = opnames(read_point)
assert "LOAD_ATTR_INSTANCE_VALUE" in point_ops
assert any(op.startswith("LOAD_ATTR_METHOD_") for op in point_ops)
assert "CALL_PY_EXACT_ARGS" in point_ops

# 4. 打印带 CACHE 槽位的自适应反汇编片段
buf = io.StringIO()
dis.dis(add_pair, file=buf, adaptive=True, show_caches=True)
assert "CACHE" in buf.getvalue()

# 5. 自定义类型冲击：触发去优化（Deoptimization）回退为通用 BINARY_OP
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
assert "BINARY_OP" in after_deopt
assert "BINARY_OP_ADD_INT" not in after_deopt

# 6. 量化对比：单态循环 vs 多态混杂循环
def sum_mono(items: list) -> float:
    acc = 0.0
    for x in items:
        acc = acc + x
    return acc


def sum_poly(items: list) -> float:
    acc = 0.0
    for x in items:
        acc = acc + x
    return acc


mono_data = [float(i) for i in range(4_000)]
poly_data = [float(i) if i % 2 == 0 else i for i in range(4_000)]

t_mono = min(timeit.repeat(lambda: sum_mono(mono_data), repeat=5, number=80))
t_poly = min(timeit.repeat(lambda: sum_poly(poly_data), repeat=5, number=80))

assert sum_mono(mono_data) == sum_poly(poly_data)
print("特化前:", before)
print("单态特化后:", after_int)
print("自定义类去优化后:", after_deopt)
print("属性与方法特化:", point_ops)
print(f"单态循环: {t_mono * 1000:.2f} ms | 多态混杂循环: {t_poly * 1000:.2f} ms | 比值: {t_poly / t_mono:.2f}x")
```

运行这段脚本，你会清楚地看到：

1. 预热前 `add_pair` 停留在通用 `BINARY_OP`，仅需极少数次单态调用就原地改写为 `BINARY_OP_ADD_INT`；
2. `read_point` 同时完成了属性读取特化（`LOAD_ATTR_INSTANCE_VALUE`）、无临时方法对象分配的方法加载特化（`LOAD_ATTR_METHOD_WITH_VALUES`）以及精确参数调用特化（`CALL_PY_EXACT_ARGS`）；
3. 当 `CustomNum` 连续冲击时，内联缓存计数器归零并触发去优化，指令重新退回通用 `BINARY_OP`；
4. 在完全相同的 `acc = acc + x` 循环体下，统一保持 `float` 的单态数据比 `float` 与 `int` 交替混杂的数据更稳定命中 `BINARY_OP_ADD_FLOAT`，后者不断在守卫失败与慢路径间切换，开销明显上升。

!!! tip "写给业务代码的 PEP 659 友好准则"

    1. **保持热点函数参数类型稳定**：不要在同一个高频数值循环里混装 `int`、`float`、`Decimal` 或 `None`；提前在入口处做数据归一化（例如统一转为 `float`）。
    2. **保持实例属性布局一致**：在 `__init__` 中按固定顺序一次性初始化全部属性，避免在运行期随机给部分实例动态 `setattr` 新字段，或频繁给类动态打猴子补丁（Monkey Patch），否则会频繁刷新 `tp_version_tag` 令所有相关内联缓存失效。
    3. **避免过度抽象的超态包装器**：如果一个通用工具函数同时被十几种完全不同接口的对象高频调用，热点路径下拆分为类型专用的实现往往更容易触发特化。

---

## Tier 2：微操作（Micro-ops / uops）轨迹优化器

PEP 659 的 Tier 1 特化已经让 CPython 3.11+ 获得了可观的提速，但它存在一道天然的天花板：**优化粒度被死死锁在“单条字节码”边界之内**。

来看一段极普通的循环代码：

```python
total = 0
for i in range(n):
    total = total + i + 1
```

在 Tier 1 中，哪怕两条加法都成功特化成了 `BINARY_OP_ADD_INT`，每一轮循环依然要做大量跨指令的重复劳动：

1. `total + i` 执行前，检查 `total` 是 `int`、检查 `i` 是 `int`，算出临时整数 `tmp`；
2. 紧接着下一条字节码 `tmp + 1` 执行前，**又要重新检查 `tmp` 是不是 `int`**（尽管上一条指令刚刚生产出它！）、又要检查常量 `1` 是不是 `int`；
3. 如果循环里多次访问全局函数或同一个对象的多个属性，每条 `LOAD_GLOBAL` / `LOAD_ATTR` 都会一遍又一遍重复校验完全相同的字典版本和对象类型。

为了打破单条字节码的边界，CPython 3.13/3.14 引入了 **Tier 2 微操作轨迹优化器（uops Trace Optimizer）**：

### 从“粗粒度字节码”到“细粒度微操作（uops）”

每条 Tier 1 特化字节码，本质上都是若干个更原子化步骤的组合。例如，一条 `LOAD_ATTR_INSTANCE_VALUE` 可以被拆解成三个独立的微操作（Micro-op / uop）：

- `_GUARD_TYPE_VERSION`：校验对象类型版本标签是否匹配缓存；
- `_GUARD_DICT_VERSION`：校验实例字典键版本是否未变；
- `_LOAD_ATTR_INSTANCE_VALUE`：直接按固定索引从值数组取出属性指针。

当某段热点循环（由 `JUMP_BACKWARD` 反向跳转计数器识别）执行次数达到 Tier 2 阈值时，CPython 的**轨迹投影器（Trace Projector）**会沿着该热路径把一路上的特化字节码全部拆解并展平，拼成一条**线性的微操作轨迹（uops Trace，封装在 `_PyExecutorObject` 中）**，甚至可以跨过函数调用边界把小型被调函数内联进同一条轨迹。

### 跨字节码边界的核心优化 Pass

一旦形成线性的微操作序列，Tier 2 的抽象解释器（Abstract Interpreter）只需做一次轻量前向扫描，就能完成多项单条字节码永远做不到的全局优化：

```mermaid
flowchart TB
    subgraph Before["拆解后的原始 uops 序列（存在大量冗余）"]
        U1["_GUARD_BOTH_INT (total, i)"] --> U2["_BINARY_OP_ADD_INT -> tmp"]
        U2 --> U3["_GUARD_BOTH_INT (tmp, 1)  # 冗余!"]
        U3 --> U4["_BINARY_OP_ADD_INT -> total"]
    end
    subgraph After["Tier 2 抽象解释器优化后"]
        O1["_GUARD_BOTH_INT (total, i)"] --> O2["_BINARY_OP_ADD_INT -> tmp (已知必为 int)"]
        O2 --> O3["_BINARY_OP_ADD_INT (tmp, 1) -> total"]
    end
    Before -->|"守卫消除 + 常量类型传播"| After
```

1. **冗余类型与版本守卫消除（Guard Elimination）**：抽象解释器维护每个局部变量与求值栈槽的抽象符号类型（Symbol / Type）。一旦 `_GUARD_BOTH_INT` 或 `_BINARY_OP_ADD_INT` 已经证明某个结果必然是 `int`，或者 `p` 已经在前面通过了 `_GUARD_TYPE_VERSION(Point)` 且中间没有任何可能修改其类型的操作，后续所有重复的类型守卫会被**直接从轨迹中抹除**。
2. **常量传播与常量折叠（Constant Propagation & Folding）**：`LOAD_CONST` 加载的字面量、已验证的全局不可变绑定（如内置函数 `len`、`range`）可以直接把确切指针与类型固化到轨迹常量池中，省去反复查字典和守卫检查。
3. **跨调用内联（Trace Inlining）与逃逸/装箱优化基础**：轨迹顺着 `CALL_PY_EXACT_ARGS` 进入被调函数体，消除栈帧切换的公共开销；同时为后续版本进一步减少循环内临时对象堆分配（逃逸分析与数值拆箱 Unboxing）奠定 IR（中间表示）基础。
4. **安全兜底机制——侧出口（Side Exit）**：轨迹优化建立在“类型与环境假设成立”的前提上。每条保留下来的 `_GUARD_*` 微操作一旦在运行期遇到意外情况（例如中途变量突然变成了 `str` 或触发了动态全局修改），执行流会立刻通过**侧出口（Side Exit）**重建栈帧状态，**无缝切回 Tier 1 解释器的精确字节码位置**继续执行，确保 Python 动态语义 100% 严丝合缝。

---

## PEP 744：Copy-and-Patch JIT 编译器

有了 Tier 2 优化后的线性微操作（uops）轨迹，如果继续用 C 语言的 `switch` / computed-goto 循环逐条解释这些 uop，仍然残留一定的分发与栈搬运开销。于是 **PEP 744** 在 Python 3.13 中引入了实验性的原生机器码编译后端——**Copy-and-Patch JIT**，并在 Python 3.14 中持续优化代码生成质量与跨平台支持。

### 为什么 CPython 选择 Copy-and-Patch，而不是内嵌 LLVM？

提到 JIT，很多人第一反应是像 JVM HotSpot C2、V8 TurboFan 或 PyPy 那样构建全功能动态编译器，或者干脆把 LLVM 塞进解释器进程里做实时优化。但 CPython 的工程约束截然不同：

- **安装包体积与构建复杂度**：内嵌 LLVM 会让 CPython 二进制体积暴涨数十到上百 MB，且极大地抬高所有平台打包与安全维护成本；
- **编译延迟与内存占用**：重型优化编译器（SSA 构建、图着色寄存器分配、指令调度）在运行期需要消耗可观的 CPU 与内存，对于大量短生命周期的 Python CLI、脚本与 Serverless 函数得不偿失；
- **核心维护团队规模**：CPython 团队规模远小于 V8/JVM，且必须同时维护 `x86_64`、`aarch64`、Linux、macOS、Windows 等多平台。

**Copy-and-Patch**（由 Fredrik Kjolstad 与 Haoran Xu 在 OOPSLA 2021 提出）以一种极其巧妙的思路绕开了上述所有痛点——**把重活全部前移到 CPython 编译构建期，运行期只做“复制粘贴 + 填空”**：

```mermaid
flowchart TB
    subgraph BuildTime["构建期 (Build Time，仅在编译 CPython 时运行一次)"]
        CDef["bytecodes.c 中定义的\n数百个微操作 (uops) C 实现"] --> Clang["Clang / LLVM 离线编译\n(已做好指令选择与局部优化)"]
        Clang --> Stencil["生成各 CPU 架构的机器码模板\n(Stencils，留出重定位空洞 Holes)\n打包进 jit_stencils.h"]
    end
    subgraph RunTime["运行期 (Runtime，零 LLVM 依赖！)"]
        Trace["Tier 2 优化后的 uops 轨迹"] --> Alloc["申请可执行内存页"]
        Stencil -.->|"按序列 memcpy 机器码模板"| Alloc
        Alloc --> Patch["打补丁 (Patch)\n将具体常量/指针/下一模板跳转地址填入空洞"]
        Patch --> Exec["CPU 直接跳转执行原生机器码"]
    end
```

1. **构建期离线编译模板（Stencil Generation）**：在构建 CPython 发行版时，构建脚本调用 Clang/LLVM 把每个微操作的 C 代码分别编译成目标架构的机器码片段（**Stencil，模板**），但把运行时才能确定的地址（如对象指针、立即数常量、下一个微操作的地址、侧出口地址）标记为**空洞（Holes / Relocations）**，最终导出为静态 C 头文件编进 CPython 二进制中。
2. **运行期零依赖极速拼装（Copy & Patch）**：用户在机器上跑 Python 时**完全不需要安装 LLVM**！当 Tier 2 生成一条热点 uop 轨迹后，JIT 编译器所做的全部工作只有两步：
   - **Copy**：把轨迹中每个 uop 对应的预编译机器码字节块依次 `memcpy` 到一块可执行内存区；
   - **Patch**：遍历每个模板记录的空洞偏移表，把本次轨迹里真实的指针、常量和相邻代码块的跳转地址直接写进去（类似操作系统加载动态库时的重定位）。
   - 整个运行期编译器的核心 C 代码仅有几百行，编译单条轨迹耗时在**微秒级**，且每个 uop 内部都已经享受过 Clang `-O3` 级别的机器码优化！

### 当前状态、开启方式与运行时探测

截至 Python 3.13 / 3.14，CPython 的 Copy-and-Patch JIT 仍处于**实验阶段（Experimental）**，默认标准二进制发行版中通常未默认激活（或需特定构建变体）：

- **从源码构建期启用**：
  - `./configure --enable-experimental-jit`：编译并默认开启 JIT；
  - `./configure --enable-experimental-jit=yes-off`：把 JIT 编进二进制，但默认关闭，允许运行期按需打开（许多发行版实验构建采用此模式）。
- **运行期环境变量控制**：
  - `PYTHON_JIT=1 python app.py`：在支持 JIT 的构建中启用 JIT；
  - `PYTHON_JIT=0 python app.py`：强制禁用 JIT，便于做 A/B 性能对照回归或排查问题。
- **Python 3.14 标准探测 API（`sys._jit`）**：Python 3.14 新增了私有模块 `sys._jit` 用于查询当前解释器的 JIT 构建与激活状态（注意下划线前缀代表其为 CPython 内部诊断接口，不同次版本可能调整）：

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


status = inspect_jit_status()
assert isinstance(status["available"], bool)
assert isinstance(status["enabled"], bool)
assert isinstance(status["active"], bool)
# 若构建未包含 JIT，则不可能处于启用或激活状态
if not status["available"]:
    assert not status["enabled"] and not status["active"]

for k, v in status.items():
    print(f"{k:<18}: {v}")
```

### 适合与不适合 CPython JIT 的负载特征

!!! warning "不要把实验性 CPython JIT 幻想成一夜提速 10 倍的银弹"

    在 Python 3.13/3.14 阶段，Copy-and-Patch JIT 仍处于夯实基础设施与扩展优化 Pass 的演进期，目前在综合基准（pyperformance）上相对仅开启 Tier 1 的解释器提升幅度温和（部分纯计算微基准有明显收益，也有少数短生命周期或高分支负载几乎持平甚至略有预热成本）。是否受益高度取决于负载画像：

| 负载类型 | 对 Tier 2 / JIT 的友好度 | 核心原因 |
| :--- | :--- | :--- |
| **长耗时纯 Python 算术与状态机循环**（单态类型稳定） | **高** | 循环迭代次数远超预热阈值，守卫消除与机器码直出充分摊销编译开销 |
| **高频纯 Python 对象属性与小函数调用** | **中高** | 轨迹内联与版本守卫消除可显著削减解释器调度与栈帧开销 |
| **短生命周期 CLI / 脚本（运行几十毫秒即退出）** | **低（甚至负收益）** | 程序在轨迹尚未预热或刚编译完成时就已退出，白付跟踪开销 |
| **网络/数据库 I/O 密集型 Web 服务** | **极低** | 90% 以上时间花在 `epoll`/`kqueue` 等待套接字或序列化，优化字节码循环几乎不影响端到端延迟 |
| **重度 NumPy / PyTorch / Polars 数值负载** | **极低** | 核心计算早已在 C/C++/Rust/CUDA 侧执行，Python 仅做极少量的调度编排 |

---

## 主流 Python 运行时加速方案横向对比

当纯 Python 执行速度确实成为瓶颈时，除了关注 CPython 自身的 Tier 1 / Tier 2 / JIT 演进，业界还有多条成熟路线。它们在**加速上限、C 扩展兼容性、内存占用与工程维护成本**之间做出了截然不同的取舍：

| 方案 | 核心机制 | 纯 Python 计算加速比 | C-API / 科学计算生态兼容性 | 内存与启动特性 | 典型最佳适用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **CPython（3.12–3.14 + PEP 659 + 实验 JIT）** | 自适应特化解释器 + Tier 2 uops + Copy-and-Patch JIT | 基准（相对 3.10 已有约 `1.25x–1.6x` 综合提速，持续增长） | **100% 原生标准**（全部 wheel 开箱即用） | 启动极快，基础内存极小 | 95% 通用后端、自动化、AI/数据胶水层、现代标准生产环境 |
| **PyPy** | **Tracing JIT**（RPython 元追踪编译，深度拆箱与循环机器码生成） | **`5x ~ 30x`**（纯 Python 数值与算法循环极强） | **受限**：通过 `cpyext` 模拟 C-API，跨边界开销大，NumPy/PyTorch 等扩展性能常不如 CPython，且语言版本通常滞后于最新 CPython | 启动略慢，JIT 预热与分代 GC 带来更高的常驻内存 | 长期运行的纯 Python CPU 密集服务（解析器、仿真、算法引擎、极少依赖 C 扩展） |
| **GraalPy** | 基于 **Truffle + GraalVM** 的多语言 AST/字节码 JIT | **`4x ~ 15x`**（预热充分后纯 Python 表现优异） | 正在完善原生扩展支持，但相比 CPython 仍有生态与调试适配成本 | 依托 JVM/GraalVM，启动预热时间长、内存基线明显高于 CPython | 需要在 Java/JVM 生态中无缝嵌入 Python（Polyglot 互操作）的企业平台 |
| **CPython + 原生扩展（Rust PyO3 / Cython / C）** | 保留 CPython 主进程，仅把核心计算内核编译为原生机器码（可释放 GIL + SIMD + 多核并行） | 热点内核可达 **`20x ~ 500x`** | **100% 兼容 CPython 生态**，可通过 `abi3` 跨版本分发 | 启动零额外负担，内存极致可控 | 生产级核心库与服务（如 Pydantic v2、Ruff、Polars、Cryptography 的架构范式） |

!!! tip "架构选型一句话结论"

    - 如果你的项目重度依赖现代 Python 3.12–3.14 生态（FastAPI、PyTorch、NumPy、Polars、Pydantic），**留在最新版本的 CPython** 是最稳妥的基座；
    - 如果是一段**几乎零 C 扩展依赖的长运行纯 Python 计算服务**且不愿引入第二门语言，可以直接用 **PyPy** 做基准测试，往往零代码改动就能获得数倍加速；
    - 如果需要在标准 CPython 生态内对核心热点取得数量级突破并利用多核与 SIMD，**将热点模块下沉为 Rust (PyO3) 或 Cython 原生扩展**（见 [06 原生扩展、FFI 与 Rust/PyO3 加速](06-native-extensions-and-pyo3.md)）才是工业界最主流的终极方案。

---

## 练习与实战

### 练习 1：观测容器下标访问与全局查找的自适应特化

编写一段纯标准库脚本，构造一个同时包含**列表下标读取**（`items[i]`）和**全局内置函数调用**（`len(items)`）的函数 `head_plus_len(items)`：

1. 在调用前记录其自适应指令列表；
2. 连续传入 `list[int]` 预热 20 次后，再次读取自适应指令列表，断言列表中出现了特化的下标读取指令（或 `BINARY_SUBSCR` / `BINARY_OP` 家族特化）以及内置函数调用特化（如 `CALL_LEN` 或 `LOAD_GLOBAL_BUILTIN`）；
3. 打印预热前后的完整差异。

??? success "点击查看答案与解析"

    在 Python 3.12–3.14 中，`len(items)` 会同时触发全局内置查找特化（`LOAD_GLOBAL_BUILTIN`）与专用内置调用特化（`CALL_LEN`），下标访问 `items[0]` 也会特化为针对 `list` 整数索引的快速指令（Python 3.14 中 `BINARY_OP` 统一承载了下标运算，特化为 `BINARY_OP_SUBSCR_LIST_INT`；3.12/3.13 中为 `BINARY_SUBSCR_LIST_INT`）：

    ```python
    import dis


    def head_plus_len(items: list[int]) -> int:
        return items[0] + len(items)


    def get_ops(fn) -> list[str]:
        return [ins.opname for ins in dis.get_instructions(fn, adaptive=True)]


    before = get_ops(head_plus_len)

    sample = [42, 7, 9]
    for _ in range(20):
        assert head_plus_len(sample) == 45

    after = get_ops(head_plus_len)

    assert "LOAD_GLOBAL_BUILTIN" in after
    assert "CALL_LEN" in after
    assert any("SUBSCR_LIST_INT" in op for op in after)
    assert "BINARY_OP_ADD_INT" in after

    print("预热前:", before)
    print("预热后:", after)
    ```

### 练习 2：复现“动态猴子补丁破坏类版本缓存”实验

我们知道 `LOAD_ATTR_INSTANCE_VALUE` 依赖类对象的 `tp_version_tag` 与实例字典结构稳定。请编写一个实验函数：

1. 定义一个普通类 `Metric`，包含属性 `value`；
2. 编写函数 `read_value(m)` 读取 `m.value`，预热后断言其指令已特化为 `LOAD_ATTR_INSTANCE_VALUE`；
3. 在运行期动态给 `Metric` 类挂载一个同名的 `@property` 数据描述符（覆盖原本的实例属性语义），验证 `read_value(m)` 不仅立即返回新的 `@property` 计算值（证明守卫检查保证语义正确），而且连续调用后指令会重新特化或不再保持错误的 `LOAD_ATTR_INSTANCE_VALUE`。

??? success "点击查看答案与解析"

    给类动态设置新属性时，CPython 内部会调用 `PyType_Modified()` 递增类的 `tp_version_tag`，导致所有缓存了旧版本号的 `LOAD_ATTR_INSTANCE_VALUE` 守卫立即失败，从而安全走入描述符协议并触发重新特化：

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
    for _ in range(20):
        assert read_value(m) == 10

    ops_before_patch = get_ops(read_value)
    assert "LOAD_ATTR_INSTANCE_VALUE" in ops_before_patch

    # 运行期动态挂载数据描述符（property 优先级高于实例 __dict__）
    Metric.value = property(lambda self: self.__dict__["value"] * 100)  # type: ignore[assignment]

    # 守卫立即感知类版本变更，绝不会读出陈旧的 10！
    assert read_value(m) == 1000

    for _ in range(120):
        assert read_value(m) == 1000

    ops_after_patch = get_ops(read_value)
    assert "LOAD_ATTR_INSTANCE_VALUE" not in ops_after_patch
    print("打补丁前:", ops_before_patch)
    print("打补丁后:", ops_after_patch)
    ```

### 练习 3：架构选型诊断——哪类服务该换运行时，哪类不该？

你正在评审三个团队提出的性能优化提案，请结合本章 Tier 1/2、Copy-and-Patch JIT、PyPy 与原生扩展的机理，逐一给出最合理的工程建议并说明理由：

- **场景 A**：一个 FastAPI 订单网关，P99 延迟 `180 ms`，火焰图显示 `155 ms` 耗在 PostgreSQL 查询和下游 gRPC 调用，团队提议“把运行时从 CPython 换成开启实验性 JIT 的构建或迁移到 PyPy”。
- **场景 B**：一个离线金融蒙特卡洛定价引擎，用纯 Python 写了 4,000 行状态机和数值迭代逻辑，几乎不依赖第三方 C 扩展，每次运行耗时 12 分钟，团队短期内没有 Rust/C 人力。
- **场景 C**：一个面向数据科学家的开源日志解析库，必须作为标准 pip 包兼容 CPython 3.12–3.14 并与 Pandas/Polars 协作，其中某个正则与二进制解码热点函数占了 85% CPU。

??? success "点击查看答案与解析"

    1. **场景 A（FastAPI 网关，86% 时间在 I/O）——否决换运行时与 JIT**：
       - 按 Amdahl 定律，即便把剩余 `25 ms` 的 Python 代码加速到极限，P99 也只能降到 `155 ms` 左右，收益微乎其微；
       - 换成 PyPy 还会损失现代异步驱动（如 `uvloop`、`asyncpg`、`pydantic-core`）的 C/Rust 原生加速优势，甚至导致整体变慢。
       - **正确动作**：优化 SQL 索引、消除 N+1 查询、对下游 gRPC 做并行聚合与连接池/缓存优化。

    2. **场景 B（零 C 扩展、长耗时纯 Python 数值引擎、缺 C/Rust 人力）——优先评估 PyPy 或 NumPy 向量化**：
       - 12 分钟的纯 Python 热点循环正好是 **PyPy Tracing JIT** 的王牌主场：启动预热占比可忽略不计，且几乎无 C-API 互操作损耗，往往零代码改动即可提速 `5x ~ 20x`；
       - 若算法可矩阵化，也可先评估用 NumPy 向量化改写核心循环。

    3. **场景 C（需兼容标准 CPython/Polars 生态的开源热点解析库）——CPython 基座 + Rust (PyO3 + maturin) 下沉热点**：
       - 开源库无法强制所有下游用户切换解释器，必须在标准 CPython 生态内发包；
       - 仅把占 85% CPU 的解析内核用 **Rust + PyO3** 重写（配合 `memoryview`/缓冲协议零拷贝与 `abi3` 跨版本 wheel 分发），既能获得 `20x ~ 100x` 加速与内存安全保障，又保持对下游 Python 用户完全透明。
