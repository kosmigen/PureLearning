# 对象内存布局、引用计数与垃圾回收

在 CPython 中，“一切皆对象”不是一句口号，而是精确的 C 结构体内存布局。一个在 C 语言里只占 4 字节的整数，到了 Python 里为何暴涨到 28 字节？为什么删除了占满数 GB 内存的大列表并手动调用 `gc.collect()`，操作系统监控里的 RSS 内存却纹丝不动？为什么 Python 3.12+ 要把 `None` 和小整数做成“不朽对象”？本篇将自底向上彻底打通 CPython 的对象内存模型、分配器架构与垃圾回收双引擎。

---

## 一、CPython 对象底层内存布局

在 64 位 CPython 中，所有 Python 对象在堆上都以统一的 C 结构体头部开头：定长对象继承 `PyObject`，变长对象继承 `PyVarObject`。

```text
定长对象 PyObject (16 字节):           变长对象 PyVarObject (24 字节):
+---------------------------+          +---------------------------+
| ob_refcnt (8B) 引用计数    |          | ob_refcnt (8B) 引用计数    |
+---------------------------+          +---------------------------+
| ob_type   (8B) 类型指针    |          | ob_type   (8B) 类型指针    |
+---------------------------+          +---------------------------+
| ... 对象自身载荷数据 ...   |          | ob_size   (8B) 元素个数    |
+---------------------------+          +---------------------------+
                                       | ... 变长元素或指针数组 ... |
                                       +---------------------------+
```

此外，**凡是可能参与循环引用的容器对象**（如 `list`、`dict`、`set`、`tuple`、自定义类实例），在 `PyObject` 头部**前方**还会额外附加一个 **16 字节的 `PyGC_Head`**（包含指向前后容器对象的双向链表指针），供循环垃圾回收器串联扫描。

### 1. 为什么一个简单的 `int(1)` 占 28 字节？

Python 的 `int` 是**任意精度大整数**（不存在 64 位溢出），它并不直接存储原生 C `int64_t`。在 64 位 Python 3.12–3.14 中，`PyLongObject` 的底层布局为：

- `ob_refcnt`（8 字节）：引用计数与不朽标记；
- `ob_type`（8 字节）：指向 `int` 类型对象（`&PyLong_Type`）；
- `lv_tag`（8 字节，Python 3.12 起替换传统的 `ob_size`）：同时编码符号位（正/零/负）以及底层数组包含多少个 30-bit `digit`；
- `ob_digit[1]`（4 字节，`uint32_t`）：按 `2^30` 进制存放数值本体，即使数值是 `0` 或 `1`，结构体内也至少保留 1 个 4 字节槽位。

四部分相加：`8 + 8 + 8 + 4 = 28` 字节！当数值超过 `2^30 - 1` 时，每多需要 30 位二进制精度就再多分配一个 4 字节的 `digit`（因此 `2**30` 占 32 字节，`2**60` 占 36 字节）。

下面是 64 位 Python 3.14 下常见内置对象的浅层大小实测对照：

| 对象示例 | 64 位浅层大小（`sys.getsizeof`） | 底层组成解析 |
| :--- | :---: | :--- |
| `object()` | `16 B` | 纯 `PyObject` 头（`ob_refcnt` 8B + `ob_type` 8B） |
| `1.0`（`float`） | `24 B` | `PyObject` (16B) + C `double` (8B) |
| `0` / `1`（`int`） | `28 B` | `PyObject` (16B) + `lv_tag` (8B) + 1 × `uint32_t` (4B) |
| `2**30`（大 `int`） | `32 B` | `PyObject` (16B) + `lv_tag` (8B) + 2 × `uint32_t` (8B) |
| `""`（空 `str`） | `41 B` | PEP 393 紧凑 ASCII 头 `PyASCIIObject` (40B) + 末尾 `\0` (1B) |
| `"你"`（非 ASCII `str`） | `60 B` | `PyCompactUnicodeObject` 头 + 2 字节 UCS-2 字符 + 2 字节 `\0` |
| `()`（空 `tuple`） | `48 B` | `PyGC_Head` (16B) + `PyVarObject` (24B) + 哈希缓存 `ob_hash` (8B，3.14 新增) |
| `[]`（空 `list`） | `56 B` | `PyGC_Head` (16B) + `PyVarObject` (24B) + `ob_item` 指针 (8B) + `allocated` 容量 (8B) |
| `{}`（空 `dict`） | `64 B` | `PyGC_Head` (16B) + `PyObject` (16B) + 元数据与哈希表指针 |
| `set()`（空 `set`） | `216 B` | 包含对象头及内联的 8 槽位 `smalltable` 数组 |

### 2. 浅层大小（Shallow Size）vs 深度大小（Deep Size）

`sys.getsizeof(obj)` **只返回对象壳体自身占用的浅层内存，绝不统计容器内部引用对象的大小**！例如一个存了 1000 个字符串的列表，`sys.getsizeof(lst)` 只统计 `list` 对象头加上 1000 个 8 字节指针数组的大小（约 `8 KB`），而完全忽略这 1000 个字符串本体的内存。

```python
import sys
from collections.abc import Mapping


def deep_sizeof(obj, seen: set[int] | None = None) -> int:
    """递归计算对象及其可达容器内容的近似深度大小，用 id 去重避免重复计算或循环引用。"""
    if seen is None:
        seen = set()
    obj_id = id(obj)
    if obj_id in seen:
        return 0
    seen.add(obj_id)

    size = sys.getsizeof(obj)
    if isinstance(obj, (str, bytes, bytearray)):
        return size
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            size += deep_sizeof(k, seen) + deep_sizeof(v, seen)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for item in obj:
            size += deep_sizeof(item, seen)
    elif hasattr(obj, "__dict__"):
        size += deep_sizeof(obj.__dict__, seen)
    return size


payload = ["item-" + str(i) * 10 for i in range(100)]
shallow = sys.getsizeof(payload)
deep = deep_sizeof(payload)

assert sys.getsizeof(object()) == 16
assert sys.getsizeof(1) == 28
assert sys.getsizeof(2**30) == 32
assert deep > shallow * 5
print(f"payload 浅层大小: {shallow} B | 深度大小: {deep} B")
```

---

## 二、内存分配器分层架构与 PyMalloc 三级内存池

Python 程序每秒可能创建并销毁数百万个短命小对象（整数、短字符串、临时元组、迭代器）。如果每次分配 32 字节都直接调用操作系统的 `malloc()` / `free()`，不仅系统调用与通用堆锁竞争开销巨大，还会导致严重的内存碎片。

为此，CPython 设计了四层内存分配器架构：

```mermaid
flowchart TB
    L3["Layer 3: 对象专属层与类型 Freelist\nint / float / tuple / list / dict 内部缓存与复用链表"]
    L2["Layer 2: CPython 小对象分配器 (<= 512 bytes)\n标准构建: PyMalloc (Arena -> Pool -> Block)\n自由线程构建: mimalloc"]
    L1["Layer 1: 通用堆包装层\nPyMem_Raw / PyMem (大于 512 bytes 直接穿透到系统堆)"]
    L0["Layer 0: 操作系统内核与 C 运行库\nglibc malloc / mmap / VirtualAlloc"]
    L3 --> L2
    L2 --> L1
    L1 --> L0
```

### 1. PyMalloc 三级内存池（Arena → Pool → Block）

在标准 CPython 构建中，凡是**小于等于 512 字节**的对象内存申请，全部由专用小对象分配器 **PyMalloc** 接管，内部按三级粒度组织：

| 层级 | 默认尺寸 | 核心职责与管理方式 |
| :--- | :---: | :--- |
| **Arena（竞技场）** | `256 KiB`（64 位 `1 MiB` 可配置） | 向操作系统 `mmap` 申请或归还的**最小单位**；一个 Arena 切分为 64 个 Pool |
| **Pool（内存页池）** | `4 KiB`（严格对齐 OS 虚拟内存页） | 每个 Pool 只服务**单一尺寸档位（Size Class）**，64 位下按 16 字节步进划分为 32 个档位（16B, 32B, 48B ... 512B） |
| **Block（内存块）** | `16 B ~ 512 B` | 实际交付给单个 Python 对象的定长槽位；Pool 内部通过单向空闲链表在 `O(1)` 时间内弹出或回收 Block |

Pool 在运行过程中处于三种状态：`used`（部分已用，挂在对应 Size Class 双向链表上供快速分配）、`full`（全满，暂脱离分配链表）、`empty`（全部 Block 已释放，可被重新指定为其他 Size Class 复用）。

### 2. 经典生产谜题：为什么对象回收了，RSS 内存却不下降？

线上服务处理完一批大请求后，即使对象已被引用计数或 GC 回收，通过 `ps` / `top` / Kubernetes 监控看到的进程常驻内存（RSS）常常依然居高不下。这通常**不是内存泄漏**，而是由三层缓存机制共同造成的：

1. **Arena 的“钉子户”效应（内存碎片化）**：PyMalloc **只能以整个 256 KiB 的 Arena 为单位**通过 `munmap` 归还给操作系统。假设一个 256 KiB 的 Arena 里原本塞满了 8,000 个小对象，请求结束后释放了 7,999 个，但偏偏残留了 **1 个长生命周期对象**（例如被放进了全局缓存字典），那么整个 256 KiB 的 Arena 都**无法归还 OS**！这些空闲 Block 只能留给后续新的 Python 对象复用。
2. **操作系统 C 库（glibc `malloc`）的堆保留策略**：超过 512 字节的大对象虽然绕过了 PyMalloc，但 `free()` 后 glibc 也倾向于将其留在进程私有堆空间缓存，以加速下次分配（而非立刻向内核归还物理页）。
3. **CPython 类型内部的 Freelist 缓存**：`list`、`tuple`、`dict`、`float` 等类型在对象销毁时会保留一小批“空壳”在内部自由链表中，留待下一次快速重建。

!!! tip "工程缓解策略"

    - 如果批量任务会周期性产生数 GB 的瞬时大对象且之后进程长期空转，优先把这类任务隔离到**短生命周期子进程**（如 `ProcessPoolExecutor(max_tasks_per_child=...)`），子进程退出时操作系统会 100% 彻底回收其所有内存页；
    - 避免把短命请求里创建的零星小对象长期混存在全局容器中，减少长/短命对象混居在同一个 Arena 中的碎片化概率。

---

## 三、对象缓存复用与 PEP 683 不朽对象

为了减少高频字面量的重复创建，CPython 在底层对若干不可变对象实施了缓存复用，并在 Python 3.12 起引入了划时代的 **PEP 683 不朽对象（Immortal Objects）**机制。

### 1. 小整数池、字符串驻留与空容器单例

- **小整数池 `[-5, 256]`**：解释器启动时预先分配好 `-5` 到 `256` 这 262 个 `int` 单例，全局复用同一内存地址；
- **字符串驻留（String Interning）**：所有符合标识符规范的字面量（如变量名、属性名、函数名）、空字符串 `""` 以及全部 256 个单字节 Latin-1 字符都会自动驻留。业务代码也可以手动调用 `sys.intern(s)` 强制驻留高频重复的枚举字符串（如国家码、状态名），从而省内存并加速字典键比对（指针相等即直接命中）；
- **全局单例**：`None`、`True`、`False`、`Ellipsis (...)`、`NotImplemented`、空元组 `()`。

```python
import sys

# 小整数 [-5, 256] 共享同一对象身份；超出范围动态创建的整数则不同
a, b = int("256"), int("256")
c, d = int("100000"), int("100000")
assert a is b
assert c is not d and c == d

# 字符串手动驻留（适合大量重复的动态标签/键名；用 join 避免编译期常量折叠）
s1 = "".join(["region_", "us-east-1"])
s2 = "".join(["region_", "us-east-1"])
assert s1 is not s2 and s1 == s2
i1 = sys.intern(s1)
i2 = sys.intern(s2)
assert i1 is i2
print("驻留前同地址:", s1 is s2, "| 驻留后同地址:", i1 is i2)
```

### 2. PEP 683 不朽对象（Immortal Objects，Python 3.12+）

在 Python 3.11 及以前，即便是像 `None`、`True`、`False`、整数 `0` 这样永远不可能被销毁的全局单例，每被读取或传参一次，CPython 依然要老老实实地对它们的 `ob_refcnt` 做 `+1` 和 `-1` 写操作。这带来了两个隐蔽却致命的系统级痛点：

1. **破坏 `fork()` 写时复制（Copy-on-Write, CoW）**：在 Gunicorn / uWSGI / Celery 等 prefork 多进程服务里，父进程加载好代码与数据后 `fork()` 出 8 个 Worker 进程，操作系统原本让它们共享同一份物理内存页。但子进程只要执行 Python 代码，就不可避免地频繁“读取” `None`、小整数和代码对象常量——结果 `Py_INCREF` **修改了这些对象头的 `ob_refcnt` 字段**！CPU 立即触发写保护页错误（Page Fault），迫使内核把整张 4 KB 共享内存页拷贝成私有副本，导致服务内存占用随 Worker 数线性暴涨。
2. **多核缓存行写争用（Cache Line Bouncing）**：在自由线程（Free-Threading）和每解释器独立 GIL 的子解释器模式下，多个 CPU 核心并发使用 `None` 或整数 `0` 时，反复修改同一个缓存行里的 `ob_refcnt` 会引发剧烈的 MESI 缓存一致性风暴，把多核加速比拖垮。

**PEP 683 的解法极其优雅**：在 `ob_refcnt` 的高位划出一个特殊的“不朽标志位”（在 64 位 Python 3.14 中初始值表现为 `0xC0000000` 即 `3221225472`）。当 `Py_INCREF` / `Py_DECREF` 检测到该标志位时，**直接跳过对内存的写操作**！于是 `None`、`True`、`False`、`[-5, 256]`、空字符串、单字节 ASCII 字符和空元组全部变成了真正的**只读不朽对象**。

```python
import sys

before = sys.getrefcount(None)
refs = [None] * 10_000  # 增加 10,000 个引用
after = sys.getrefcount(None)

# 对不朽对象而言，无论增加多少引用，其 refcount 均纹丝不动！
assert before == after
assert sys.getrefcount(1) == sys.getrefcount(None)
assert sys.getrefcount(()) == sys.getrefcount(None)

# 对比普通可变对象：引用计数随真实引用数量精确增减
box = []
r1 = sys.getrefcount(box)
alias = box
r2 = sys.getrefcount(box)
del alias
r3 = sys.getrefcount(box)
assert r2 == r1 + 1 and r3 == r1
print(f"不朽对象 None refcnt={before} (新增 10000 引用后仍为 {after})")
print(f"普通对象 list refcnt: {r1} -> {r2} -> {r3}")
```

!!! tip "生产 prefork 进阶：`gc.freeze()`"

    除了内置不朽对象之外，用户代码在 `fork()` 之前加载的大型只读配置字典或模块对象仍可能因为循环 GC 扫描修改 `PyGC_Head` 指针而破坏 CoW。在 `fork()` 前调用一次 `gc.collect()` + `gc.freeze()`，可以把现有存活对象移出 GC 链表（不再被后续 GC 改写头部），常能为多 Worker 服务直接省下 30%~50% 的物理内存。

---

## 四、垃圾回收双引擎：引用计数 + 循环垃圾回收器

CPython 采用的是**“引用计数为主、循环垃圾回收为辅”**的双引擎内存管理模型。

### 1. 主引擎：引用计数（Reference Counting）

每个对象在 `ob_refcnt` 中实时维护指向自己的强引用数量：
- **引用 +1**：赋值给新变量、放进容器（`list.append`）、作为函数参数传入；
- **引用 -1**：变量离开作用域、`del var`、变量被重新绑定到别的对象、所在容器被销毁或移除该元素；
- **归零即刻释放**：`ob_refcnt` 降为 `0` 的瞬间，CPython 立刻调用对象的析构逻辑（`tp_dealloc`）并归还内存。

**优势**：内存释放**实时且具确定性**，回收成本均匀摊薄到日常运行中，不会像纯追踪式 GC 那样突然暂停整个程序。
**致命短板**：无法解决**循环引用（Reference Cycle）**——哪怕外部已经没有任何变量能访问到它们，环内对象彼此引用计数仍 `>= 1`，永远不会归零：

```mermaid
flowchart LR
    subgraph Cycle["孤立环岛 (外部已无根引用)"]
        A["Node A\nob_refcnt = 1"] -- "a.peer" --> B["Node B\nob_refcnt = 1"]
        B -- "b.peer" --> A
    end
```

### 2. 辅助引擎：循环垃圾回收器（`gc` 模块）

为了清理这些引用计数无法回收的“孤立环岛”，CPython 引入了只针对**可能形成环的容器对象**的循环 GC（原子对象如 `int`、`float`、`str`、纯原子 `tuple` 根本不可能指向自己，完全不被循环 GC 追踪，零负担！）。

```python
import gc

assert gc.is_tracked(42) is False
assert gc.is_tracked("hello") is False
assert gc.is_tracked(tuple([1, 2, 3])) is False  # 纯原子元组自动取消追踪
assert gc.is_tracked((1, [])) is True            # 含可变容器的元组必须追踪
assert gc.is_tracked([1, 2]) is True
assert gc.is_tracked({"k": "v"}) is True
```

#### 核心算法：`gc_refs` 减法算法（如何精准识别孤立环岛？）

循环 GC 的核心思想非常直观——**试探性地扣除所有“集合内部相互引用”，看看谁还剩下“来自外部的引用”**：

1. **初始化副本**：为本次待扫描集合 `S` 中的每个容器对象复制一份临时计数 `gc_refs = ob_refcnt`；
2. **扣除内部边**：遍历 `S` 中所有对象，通过 `tp_traverse` 找到它直接引用的每一个子对象 `child`；若 `child` 也在 `S` 中，则将 `child.gc_refs -= 1`；
3. **标记外部可达根**：扣除结束后，凡是 `gc_refs > 0` 的对象，说明除了 `S` 内部引用之外，必然还存在来自外部（如栈帧局部变量、全局变量、老年代）的强引用，因此它是**确定存活的（Reachable）**；
4. **传递救活**：从所有 `gc_refs > 0` 的对象出发做图遍历，把它们能到达的一切对象全部移入存活集合；
5. **收割孤立垃圾岛**：经过上述步骤后，仍留在 `gc_refs == 0` 集合中的对象，彼此之间只剩内部闭环、外部完全不可达，即为真正的循环垃圾，由 GC 安全调用 `tp_clear` 打破引用链并释放内存。

#### 从经典三代回收到 Python 3.14 增量 GC 演进

依据**弱分代假说**（绝大多数新创建的对象很快就会死去），传统的 CPython 循环 GC 将容器对象划分为 3 代（Gen 0 / Gen 1 / Gen 2），默认阈值为 `(700, 10, 10)`：新对象进入 Gen 0，熬过一次扫描晋升到下一代，Gen 2 则长期累积所有老对象。

但传统三代回收有一个老大难问题：当服务缓存了数百万个长命容器对象时，一旦触发全量 Gen 2 扫描，GC 必须一次性遍历全部数百万对象，造成长达**数百毫秒甚至数秒的尾延迟尖刺（Tail Latency Spike）**。

**Python 3.14 对此进行了重大架构升级——增量循环垃圾回收（Incremental Cyclic GC）**：
- 摒弃了容易触发全堆大扫荡的传统三代结构，改为 **年轻代（Young） + 增量老年代（Old）双空间模型**；
- `gc.get_threshold()` 变为 `(2000, 10, 0)`（第一项控制年轻代触发阈值，第二项控制老年代增量步长比例，第三项保留用于向后兼容）；
- 每次触发老年代回收时，只增量扫描老年代的一小段切片，将超大堆上的单次最大 GC 停顿时间削减了一个数量级以上！

```python
import gc

print("当前 Python 3.14 GC 阈值:", gc.get_threshold())
print("当前各代计数:", gc.get_count())
assert len(gc.get_threshold()) == 3
```

---

## 五、弱引用（`weakref`）破环与完整生命周期实验

虽然循环 GC 最终能清理孤立引用环，但**依赖循环 GC 兜底不如从源头避免制造循环引用**：循环引用会延迟析构时机、增加 GC 扫描负担，甚至在复杂树形/观察者/缓存结构中引发难以排查的内存飙升。

标准库 `weakref` 提供了**不增加 `ob_refcnt` 的弱引用**：当目标对象的所有强引用消失时，对象立即按引用计数规则归零释放，所有指向它的弱引用自动失效并返回 `None`。

| `weakref` 工具 | 典型应用场景 |
| :--- | :--- |
| `weakref.ref(obj)` / `weakref.proxy(obj)` | 双向链表、DOM/AST 树中**子节点回指父节点**（父持有子用强引用，子回指父用弱引用，彻底破环） |
| `weakref.WeakValueDictionary` | 对象内存缓存（例如按 ID 缓存 ORM 实体或纹理资产）：外部不再使用该实体时自动从缓存蒸发，永不内存泄漏 |
| `weakref.WeakKeyDictionary` | 为外部第三方对象附加元数据而不篡改对象本身，对象销毁时元数据自动清理 |
| `weakref.finalize(obj, cb, *args)` | 现代 Python **强烈推荐替代 `__del__`** 的析构清理钩子：保证回调至多执行一次、不复活对象、不受循环引用破坏 |

### 完整生命周期实验：强引用环 vs 弱引用破环 + `tracemalloc`

下面这段可运行脚本同时验证了三件事：
1. 强引用环在 `del` 之后**不会**立即销毁，必须等到 `gc.collect()` 才触发 `weakref.finalize`；
2. 改用 `weakref.ref` 破环后，`del` 的瞬间即由引用计数**零延迟**销毁；
3. 配合 `tracemalloc` 可以精准抓出哪一行代码制造了未回收的内存净增长。

```python
import gc
import tracemalloc
import weakref


class StrongNode:
    def __init__(self, name: str):
        self.name = name
        self.peer: StrongNode | None = None
        self.payload = bytearray(1024 * 64)  # 64 KiB 载荷


class TreeNode:
    """父 -> 子使用强引用，子 -> 父使用弱引用，天然无环。"""

    def __init__(self, name: str, parent: "TreeNode | None" = None):
        self.name = name
        self.children: list[TreeNode] = []
        self._parent_ref = weakref.ref(parent) if parent is not None else None
        if parent is not None:
            parent.children.append(self)

    @property
    def parent(self) -> "TreeNode | None":
        return self._parent_ref() if self._parent_ref is not None else None


# 实验 1：强引用循环 -> del 后依然存活，直到 gc.collect() 才释放
events: list[str] = []
gc.disable()  # 暂时关闭自动循环 GC，纯粹观察引用计数行为
try:
    n1, n2 = StrongNode("A"), StrongNode("B")
    n1.peer, n2.peer = n2, n1
    weakref.finalize(n1, events.append, "strong_A_freed")

    del n1, n2
    assert events == []  # 存在循环引用，引用计数无法归零！

    collected = gc.collect()
    assert collected >= 2
    assert events == ["strong_A_freed"]
finally:
    gc.enable()

# 实验 2：弱引用破环 -> del 瞬间立刻由引用计数释放，无需循环 GC
tree_events: list[str] = []
gc.disable()
try:
    root = TreeNode("root")
    child = TreeNode("child", parent=root)
    assert child.parent is root
    weakref.finalize(root, tree_events.append, "root_freed")
    weakref.finalize(child, tree_events.append, "child_freed")

    del root, child
    # 无需调用 gc.collect()，引用计数已瞬间清零！
    assert set(tree_events) == {"root_freed", "child_freed"}
finally:
    gc.enable()

# 实验 3：WeakValueDictionary 不会阻止对象回收
cache: weakref.WeakValueDictionary[str, StrongNode] = weakref.WeakValueDictionary()
item = StrongNode("cached")
cache["k1"] = item
assert "k1" in cache
del item
assert "k1" not in cache  # 强引用消失后，缓存条目自动蒸发

# 实验 4：使用 tracemalloc 测量真实内存净增与回收
tracemalloc.start()
snap1 = tracemalloc.take_snapshot()
blobs = [bytearray(1024 * 100) for _ in range(20)]  # 约 2 MiB
snap2 = tracemalloc.take_snapshot()
top_diff = snap2.compare_to(snap1, "lineno")[0]
assert top_diff.size_diff >= 1_900_000
del blobs
tracemalloc.stop()

print("实验全部通过！强引用环回收事件:", events, "| 弱引用即时回收事件:", tree_events)
print(f"tracemalloc 捕获峰值净增: {top_diff.size_diff / 1024:.1f} KiB")
```

!!! warning "哪些内置类型不能直接创建 `weakref`？"

    并非所有对象都支持弱引用：`int`、`str`、`tuple`、`list`、`dict` 的直接实例默认**不支持** `weakref.ref()`（会抛出 `TypeError: cannot create weak reference`），因为它们为了极致紧凑省略了对象内的弱引用链表指针槽位。自定义类默认支持弱引用；但如果自定义类定义了 `__slots__`，必须显式在 `__slots__` 中加入 `"__weakref__"` 才能支持弱引用。

---

## 练习与实战

### 练习 1：揭穿容器浅层大小与“共享元素”的深度内存陷阱

编写函数验证以下场景：
1. 创建包含 `1000` 个独立长字符串的列表 `unique_list = [f"user-{i:06d}-payload" for i in range(1000)]`；
2. 创建包含 `1000` 次重复引用**同一个**长字符串的列表 `shared_list = [shared_str for _ in range(1000)]`（用推导式而非 `[shared_str] * 1000`，以保证两个列表底层容量分配策略完全一致）；
3. 分别计算两者的 `sys.getsizeof()`（浅层大小）与前文 `deep_sizeof()`（按 `id` 去重的深度大小），断言两者的**浅层大小完全相同**，但 `unique_list` 的深度大小远大于 `shared_list`。

??? success "点击查看答案与解析"

    Python 列表内部只保存指向元素对象的 8 字节指针，因此无论这 1000 个槽位是指向 1000 个不同字符串还是重复指向同一个字符串，列表自身的浅层大小完全一致；但按 `id` 去重后的真实内存占用（深度大小）差距可达数倍甚至数十倍。

    ```python
    import sys


    def deep_sizeof(obj, seen: set[int] | None = None) -> int:
        if seen is None:
            seen = set()
        if id(obj) in seen:
            return 0
        seen.add(id(obj))
        total = sys.getsizeof(obj)
        if isinstance(obj, (list, tuple, set, frozenset)):
            total += sum(deep_sizeof(x, seen) for x in obj)
        return total


    unique_list = [f"user-{i:06d}-payload" for i in range(1000)]
    shared_str = "user-000000-payload"
    shared_list = [shared_str for _ in range(1000)]

    assert sys.getsizeof(unique_list) == sys.getsizeof(shared_list)
    d_unique = deep_sizeof(unique_list)
    d_shared = deep_sizeof(shared_list)
    assert d_unique > d_shared * 5
    print(f"浅层大小均约为 {sys.getsizeof(unique_list)} B | unique 深度={d_unique} B | shared 深度={d_shared} B")
    ```

### 练习 2：利用 `WeakValueDictionary` 实现自动淘汰的媒体资源管理器

实现一个类 `AssetManager`：
- 提供 `get_or_load(key: str) -> Asset` 方法，内部维护一个 `weakref.WeakValueDictionary` 缓存和加载计数器 `load_count`；
- 只要外部还持有某个 `Asset` 实例的强引用，再次请求相同 `key` 必须命中缓存（返回同一对象且不增加 `load_count`）；
- 一旦外部丢弃对该 `Asset` 的所有强引用，该对象立即被回收；下次再请求相同 `key` 时自动重新加载（`load_count` 递增）。

??? success "点击查看答案与解析"

    借助 `WeakValueDictionary`，缓存层绝不会成为“内存黑洞”——外部业务逻辑用完即自动释放，热点对象只要仍被业务引用就能跨模块共享同一份内存。注意如果 `Asset` 定义了 `__slots__`，务必包含 `"__weakref__"`。

    ```python
    import weakref


    class Asset:
        __slots__ = ("key", "data", "__weakref__")

        def __init__(self, key: str):
            self.key = key
            self.data = bytearray(4096)


    class AssetManager:
        def __init__(self):
            self._cache: weakref.WeakValueDictionary[str, Asset] = weakref.WeakValueDictionary()
            self.load_count = 0

        def get_or_load(self, key: str) -> Asset:
            obj = self._cache.get(key)
            if obj is None:
                obj = Asset(key)
                self._cache[key] = obj
                self.load_count += 1
            return obj


    mgr = AssetManager()
    a1 = mgr.get_or_load("hero.png")
    a2 = mgr.get_or_load("hero.png")
    assert a1 is a2
    assert mgr.load_count == 1

    # 释放全部强引用，缓存自动淘汰
    del a1, a2
    a3 = mgr.get_or_load("hero.png")
    assert mgr.load_count == 2
    print("AssetManager 缓存命中与自动淘汰验证通过！总加载次数:", mgr.load_count)
    ```

### 练习 3：模拟并排查闭包/回调注册导致的隐式循环引用泄漏

很多事件总线（EventBus）会把对象的方法 `self.on_event` 注册进回调列表。由于**绑定方法（Bound Method）内部强引用了 `self`**，如果对象本身又持有事件总线（或事件总线被对象强引用），就会悄悄形成一个隐蔽的循环引用：`obj -> bus -> bound_method -> obj`。
请编写一段代码复现该隐式循环引用，使用 `gc.get_referrers()` / `gc.collect()` 确认它无法仅靠引用计数释放，然后改用 `weakref.WeakMethod` 修复使其在 `del obj` 瞬间立刻销毁。

??? success "点击查看答案与解析"

    普通绑定方法 `self.on_event` 每次访问都会创建一个新的临时 `method` 对象，因此直接 `weakref.ref(self.on_event)` 会立刻失效变成死引用！标准库专门为此提供了 `weakref.WeakMethod`，它分别弱引用目标实例与底层函数，完美解决事件监听器的循环引用泄漏问题。

    ```python
    import gc
    import weakref


    class LeakyWidget:
        def __init__(self):
            self.callbacks = []
            # 隐式强循环：self -> callbacks -> bound method -> self
            self.callbacks.append(self.on_click)

        def on_click(self):
            return "clicked"


    class CleanWidget:
        def __init__(self):
            self.callbacks = []
            # 使用 WeakMethod 打破绑定方法对 self 的强引用
            self.callbacks.append(weakref.WeakMethod(self.on_click))

        def on_click(self):
            return "clicked"

        def trigger(self):
            results = []
            for cb_ref in self.callbacks:
                cb = cb_ref()
                if cb is not None:
                    results.append(cb())
            return results


    gc.disable()
    try:
        leaked_freed = []
        w1 = LeakyWidget()
        weakref.finalize(w1, leaked_freed.append, True)
        del w1
        assert leaked_freed == []  # 存在循环引用，引用计数无法释放
        gc.collect()
        assert leaked_freed == [True]

        clean_freed = []
        w2 = CleanWidget()
        assert w2.trigger() == ["clicked"]
        weakref.finalize(w2, clean_freed.append, True)
        del w2
        # 未调用 gc.collect()，直接被引用计数瞬间释放！
        assert clean_freed == [True]
    finally:
        gc.enable()

    print("WeakMethod 成功打破绑定方法隐式循环引用！")
    ```
