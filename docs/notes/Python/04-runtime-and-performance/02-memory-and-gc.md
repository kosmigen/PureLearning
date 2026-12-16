# 对象内存、引用计数与循环回收

本文介绍 CPython 对象的底层内存结构、浅层与深度大小测量、PyMalloc 与 `mimalloc` 分层分配器、对象复用与 PEP 683 不朽对象、引用计数与循环垃圾回收机制，以及 `weakref` 和 `tracemalloc` 在内存排查中的用法。示例与字节数基于 64 位 CPython 3.14（关键差异对照 Python 3.12–3.14）。

## 删除变量名与对象存活

变量名只是强引用的一种来源，列表、字典、闭包和实例属性同样会持有对象。排查内存增长时，需要先确认对象是否仍能从程序中的活跃引用链到达。观察对象存活状态时，应使用弱引用，避免观察代码本身继续持有强引用：

```python
import gc
import weakref


class Node:
    pass


node = Node()
watch = weakref.ref(node)
items = [node]

del node
print("仅删变量名后仍存活:", watch() is not None)

items.clear()
gc.collect()
print("清空容器后已回收  :", watch() is None)
```

输出：

```text
仅删变量名后仍存活: True
清空容器后已回收  : True
```

第一行输出 `True`，因为 `items` 列表还持有指向该实例的强引用；清空列表后引用计数归零，对象才会被销毁。这里的 `gc.collect()` 仅用于演示统一检查回收结果，无循环引用的普通对象并不依赖手动调用 `gc.collect()`。

如果在 `del node` 之前加上 `node.next = node`，清空列表后对象仍通过自引用保持引用计数为 `1`。此时单纯靠引用计数无法释放，必须由循环垃圾回收器识别出它已无法从外部到达并打破引用链。此外，**对象析构、内存归还分配器复用、操作系统观察到进程常驻内存（RSS）下降**三者可能发生在不同时间点。

## 对象大小包含哪些部分 { #cpython }

### `PyObject`、`PyVarObject` 与 `PyGC_Head`

在 64 位标准 CPython 中，所有堆对象都以统一的 C 结构体头部起始：定长对象使用 `PyObject`，变长对象使用 `PyVarObject`。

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

凡是可能参与循环引用的容器类型（如 `list`、`dict`、`set`、`tuple`、常规自定义类实例），CPython 还在 `PyObject` 头部之前额外分配一个 **16 字节的 `PyGC_Head`**（包含用于串联双向链表的指针），供循环垃圾回收器追踪扫描。`sys.getsizeof(obj)` 在调用 `obj.__sizeof__()` 的基础上，会自动把 GC 类型的这 16 字节头部计入结果（例如 64 位 Python 3.14 中 `[].__sizeof__()` 为 `40`，`sys.getsizeof([])` 为 `56`）。

### 为什么 `int(1)` 占 28 字节

Python 的 `int` 是任意精度整数，不会发生 64 位溢出，内部并不直接存储单个 C `int64_t`。在 64 位 Python 3.12–3.14 中，`PyLongObject` 由四部分组成：

- `ob_refcnt`（8 字节）：引用计数与不朽标记；
- `ob_type`（8 字节）：指向 `int` 类型对象（`&PyLong_Type`）；
- `lv_tag`（8 字节，Python 3.12 起替换原 `ob_size`）：同时编码符号位（正、零、负）和底层 30-bit 数字块数量；
- `ob_digit[1]`（4 字节，`uint32_t`）：按 `2**30` 进制保存数值本体，哪怕数值为 `0` 或 `1` 也保留 1 个 4 字节槽位。

四者合计 `8 + 8 + 8 + 4 = 28` 字节。数值超过 `2**30 - 1` 后，每增加 30 位二进制精度就多分配 1 个 4 字节块，因此 `2**30` 占 32 字节，`2**60` 占 36 字节。

64 位 CPython 3.14 常见内置对象的浅层大小实测如下：

| 对象示例 | 64 位浅层大小（`sys.getsizeof`） | 底层组成说明 |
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
| `set()`（空 `set`） | `216 B` | `PyGC_Head` + 对象头及内联的 8 槽位 `smalltable` 数组 |

### 浅层大小与深度大小

`sys.getsizeof(obj)` 只计算对象自身壳体的浅层占用，不会递归统计容器内部所引用对象的内存。例如存有 1000 个字符串的列表，`sys.getsizeof` 只包含列表头加上 1000 个 8 字节指针数组的体积，不包含这 1000 个字符串本体。

递归估算容器总内存时，必须用对象 `id` 去重，既避免把共享对象重复计费，也防止在循环引用中无限递归：

```python
import sys
from collections.abc import Mapping


def deep_sizeof(obj, seen: set[int] | None = None) -> int:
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
print(f"payload 浅层大小: {sys.getsizeof(payload)} B | 深度大小: {deep_sizeof(payload)} B")
```

输出（64 位 CPython 3.14）：

```text
payload 浅层大小: 920 B | 深度大小: 7420 B
```

对于需要创建大量同类实例的场景，通过 `__slots__` 去掉实例级 `__dict__` 可显著压缩对象体积，详见[复杂度与内存布局](05-complexity-and-data-layout.md)。

## 分配器与进程内存 { #pymalloc }

Python 程序每秒会高频创建和销毁大量短命小对象（整数、短字符串、临时元组、迭代器）。若每次几十字节的申请都直接调用系统 `malloc()` / `free()`，会带来较高的分配开销与堆碎片。CPython 因此设计了四层内存分配架构：

```mermaid
flowchart TB
    L3["Layer 3: 对象专属层与类型 Freelist\nint / float / tuple / list / dict 内部复用链表"]
    L2["Layer 2: CPython 小对象分配器 (<= 512 bytes)\n标准构建: PyMalloc (Arena -> Pool -> Block)\n自由线程构建: mimalloc"]
    L1["Layer 1: 通用堆包装层\nPyMem_Raw / PyMem (大于 512 bytes 转交系统堆)"]
    L0["Layer 0: 操作系统内核与 C 运行库\nglibc malloc / mmap / VirtualAlloc"]
    L3 --> L2
    L2 --> L1
    L1 --> L0
```

### PyMalloc 三级内存池（Arena → Pool → Block）

在标准 CPython 构建中，所有**小于等于 512 字节**的对象分配由小对象分配器 **PyMalloc** 管理，分为三级：

| 层级 | 默认尺寸 | 职责与管理方式 |
| :--- | :---: | :--- |
| **Arena** | `256 KiB`（64 位 `1 MiB` 可配置） | 向操作系统 `mmap` 申请和 `munmap` 归还的最小单位；切分为若干个 Pool |
| **Pool** | `4 KiB`（对齐 OS 内存页） | 每个 Pool 只服务单一尺寸档位（Size Class）；64 位下按 16 字节步进分为 32 个档位（16 B 至 512 B） |
| **Block** | `16 B ~ 512 B` | 交付给单个 Python 对象的定长槽位；Pool 内用空闲链表以 `O(1)` 分配和回收 |

Pool 在运行期处于三种状态：`used`（部分已用，挂在对应档位链表上供分配）、`full`（全满，暂脱离分配链表）、`empty`（所有 Block 已释放，可被重新分配给其他尺寸档位复用）。在自由线程构建（`3.13t` / `3.14t`）中，CPython 改用线程安全的 `mimalloc` 替代 PyMalloc。

### 为什么对象释放后进程 RSS 往往不下降

处理完大批量请求后，即使对象已被引用计数或循环 GC 回收，系统监控（`ps`、`top` 或容器内存指标）看到的进程常驻内存（RSS）常常没有回落。这并不一定代表内存泄漏，而常由三层缓存机制共同导致：

1. **Arena 碎片固定（钉子户效应）**：PyMalloc 只能以整个 Arena 为单位向操作系统归还内存。一个 256 KiB 的 Arena 中如果释放了 7,999 个小对象，但只要还残留 1 个长生命周期对象（例如放入全局缓存字典的键），整个 Arena 就无法 `munmap` 归还 OS，空出的 Block 只能留待后续 Python 对象复用。
2. **C 运行库堆保留策略**：大于 512 字节的对象虽然绕过了 PyMalloc，但 `free()` 后 glibc 等通用分配器仍可能把已释放页面保留在进程堆中供下次快速复用。
3. **CPython 类型 Freelist 缓存**：`list`、`tuple`、`dict`、`float` 等内置类型销毁对象时会在内部保留少量空壳，以便后续创建同类对象时直接复用。

工程上可通过两种方式缓解 RSS 长期虚高：

- 对于周期性产生数 GB 瞬时数据的批处理任务，将其放到短生命周期子进程执行（例如 `ProcessPoolExecutor(max_tasks_per_child=...)`），子进程退出后内核会完整回收其全部物理页；
- 尽量避免把短命请求中创建的零星小对象长期留存在全局容器中，降低长短生命周期对象混居在同一 Arena 的概率。

## 共享对象和不朽对象 { #pep-683 }

### 小整数池、字符串驻留与全局单例

CPython 会复用部分高频不可变对象以节省内存与分配时间：

- **小整数池 `[-5, 256]`**：解释器启动时预先创建 `-5` 到 `256` 的整数对象并全局复用；
- **字符串驻留（String Interning）**：符合标识符规则的字面量、空字符串 `""` 以及 256 个单字节 Latin-1 字符会自动驻留；对于运行期动态生成且大量重复的枚举键或标签（如地域码、状态名），可手动调用 `sys.intern(s)` 减少内存占用并加速字典键比对；
- **全局单例**：`None`、`True`、`False`、`Ellipsis`、`NotImplemented` 以及空元组 `()`。

```python
import sys

a, b = int("256"), int("256")
c, d = int("100000"), int("100000")
print("256 同一对象:", a is b, "| 100000 同一对象:", c is d, "| 相等:", c == d)

# 用 join 避免编译期常量折叠，演示运行期动态字符串驻留
s1 = "".join(["region_", "us-east-1"])
s2 = "".join(["region_", "us-east-1"])
print("驻留前同地址:", s1 is s2, "| 驻留后同地址:", sys.intern(s1) is sys.intern(s2))
```

输出：

```text
256 同一对象: True | 100000 同一对象: False | 相等: True
驻留前同地址: False | 驻留后同地址: True
```

### PEP 683 不朽对象

在 Python 3.11 及以前，像 `None`、`True`、`False`、小整数这类永不销毁的全局对象，每被读取或传参一次，CPython 仍要修改其 `ob_refcnt`。这会引发两类系统级开销：

1. **破坏 `fork()` 写时复制（Copy-on-Write, CoW）**：在 Gunicorn / uWSGI 等 prefork 多进程服务中，父进程 `fork()` 出多个 Worker 后原本共享只读物理页。但子进程一执行 Python 代码就会高频读写 `None` 与小整数的 `ob_refcnt`，立即触发缺页写时复制，导致整张 4 KiB 内存页被复制成私有副本，多 Worker 内存占用随之膨胀。
2. **多核缓存行写争用（Cache Line Bouncing）**：在自由线程（[GIL 与自由线程](03-gil-and-free-threading.md)）或每解释器独立 GIL 的子解释器模式下，多核并发修改共享全局对象的 `ob_refcnt` 会引发频繁的缓存一致性同步，拖累扩展性。

从 Python 3.12（PEP 683）起，CPython 将 `None`、`True`、`False`、小整数、空元组及静态类型等标记为**不朽对象（Immortal Objects）**：其 `ob_refcnt` 被设为特殊哨兵位，引用增减操作会直接跳过写回，内存页保持真正只读。

```python
import sys

before = sys.getrefcount(None)
refs = [None] * 10_000
after = sys.getrefcount(None)

box = []
r1 = sys.getrefcount(box)  # 包含传参给 getrefcount 的 1 个临时引用，因此为 2
alias = box
r2 = sys.getrefcount(box)
del alias
r3 = sys.getrefcount(box)

print(f"不朽对象 None refcnt: {before} -> {after} (未变化)")
print(f"普通对象 list refcnt: {r1} -> {r2} -> {r3}")
```

输出（64 位 CPython 3.14）：

```text
不朽对象 None refcnt: 3221225472 -> 3221225472 (未变化)
普通对象 list refcnt: 2 -> 3 -> 2
```

不朽对象的具体计数哨兵值属于解释器内部实现细节，会随版本或构建选项改变，业务代码不应据此判断引用数量。

在 Linux prefork 服务中，除内置不朽对象外，应用在 `fork()` 前加载的大型配置或模块对象仍可能因循环 GC 改写 `PyGC_Head` 而触发 CoW。在 `fork()` 之前执行一次 `gc.collect()` 和 `gc.freeze()`，将现有存活对象移出后续 GC 扫描链表，可进一步减少多进程物理内存复制。

## 引用计数和循环回收 { #_2 }

CPython 采用**引用计数为主、分代循环垃圾回收为辅**的双引擎内存回收机制。

### 主引擎：引用计数

每个对象在 `ob_refcnt` 中维护指向自己的强引用数量：

- **引用加 1**：变量赋值、放入容器（如 `list.append`）、作为参数传入函数；
- **引用减 1**：变量离开作用域、执行 `del var`、变量重新绑定到其他对象、从容器移除或容器本身销毁；
- **归零即刻释放**：`ob_refcnt` 降为 `0` 时，解释器立即调用 `tp_dealloc` 释放资源。

引用计数的特点是回收实时、停顿可预测，且成本均匀摊薄到日常操作中。但它无法单独处理**循环引用（Reference Cycle）**：当一组对象互相引用且外部已无任何可达路径时，环内各对象的引用计数仍大于等于 1，永远不会自行归零。

```mermaid
flowchart LR
    subgraph Cycle["孤立引用环 (外部已无根引用)"]
        A["Node A\nob_refcnt = 1"] -- "a.peer" --> B["Node B\nob_refcnt = 1"]
        B -- "b.peer" --> A
    end
```

### 辅助引擎：循环垃圾回收器（`gc`）

为了清理孤立引用环，CPython 提供了循环垃圾回收器，且**只追踪可能持有其他对象的容器类型**。像 `int`、`float`、`str` 这类原子对象，以及动态构造的纯原子元组，都不会进入 GC 链表：

```python
import gc

print("int        :", gc.is_tracked(42))
print("str        :", gc.is_tracked("hello"))
print("纯原子 tuple:", gc.is_tracked(tuple([1, 2, 3])))
print("含列表 tuple:", gc.is_tracked((1, [])))
print("list       :", gc.is_tracked([1, 2]))
print("dict       :", gc.is_tracked({"k": "v"}))
```

输出：

```text
int        : False
str        : False
纯原子 tuple: False
含列表 tuple: True
list       : True
dict       : True
```

（编译期常量池中的纯原子字面量元组在首次创建时可能处于被追踪状态，会在第一次循环 GC 扫描时自动取消追踪。）

循环 GC 识别孤立环岛的核心方法是 **`gc_refs` 减法算法**——试探性地扣除待扫描集合内部的所有互相引用，检查剩余计数是否仍存在来自集合外部的引用：

1. **复制计数**：为本次待扫描集合 `S` 中的每个容器对象创建临时副本 `gc_refs = ob_refcnt`；
2. **扣除内部边**：通过各容器的 `tp_traverse` 遍历直接引用的子对象 `child`；只要 `child` 也在 `S` 中，就执行 `child.gc_refs -= 1`；
3. **标记外部可达根**：扣除完成后，凡是 `gc_refs > 0` 的对象必然存在来自 `S` 之外（栈帧局部变量、全局变量或老年代对象）的强引用，标记为存活；
4. **传播可达性**：从所有存活根出发遍历引用图，将它们直接或间接可达的一切对象全部移入存活集合；
5. **打破环并回收**：剩余仍满足 `gc_refs == 0` 的对象仅靠内部闭环互相维持，外部完全不可达；GC 调用它们的 `tp_clear` 切断引用环，使引用计数归零并释放内存。

### Python 3.13 与 3.14 的分代及增量回收变化

CPython 的循环回收策略在同系列小版本中也可能调整：

- **CPython 3.13**：采用经典三代分代回收（0 代、1 代、2 代），通过三元组阈值控制各代触发频率。
- **CPython 3.14.0 至 3.14.4**：改用增量回收机制，移除中间代，仅保留新生代与老年代，因此 `gc.get_threshold()` 返回的三元组中第三个值默认显示为 `0` 且被忽略（例如 `(2000, 10, 0)`）。
- **CPython 3.14.5 及之后**：重新恢复中间代以及第三个阈值的作用。

因此，在诊断 GC 触发频率或调优阈值前，应先打印运行环境的完整版本号、构建选项和当前阈值，不要假设所有 3.14 环境共享相同的分代参数：

```python
import gc
import platform

print("Python 版本 :", platform.python_version())
print("当前 GC 阈值:", gc.get_threshold())
print("当前各代计数:", gc.get_count())
```

## 弱引用何时合适 { #weakref }

虽然循环 GC 最终能够清理孤立环，但循环引用会推迟析构时机并增加 GC 扫描开销。在树形结构、事件回调或内存缓存场景中，从源头避免产生不必要的强引用环更直接。

弱引用指向目标对象但不增加其引用计数，不会阻止对象被回收。使用时应先调用弱引用取出目标对象并判断是否为 `None`，再通过这次得到的局部强引用完成后续操作：

| `weakref` 工具 | 适用场景 |
| :--- | :--- |
| `weakref.ref(obj)` / `weakref.proxy(obj)` | 树形结构或双向链表中子节点回指父节点（父持子强引用、子指父弱引用，直接破环） |
| `weakref.WeakValueDictionary` | 内存对象缓存（如按 ID 缓存媒体或实体对象）：外部强引用消失后缓存条目自动失效 |
| `weakref.WeakKeyDictionary` | 为外部对象附加元数据而不侵入原对象属性，对象销毁时对应元数据自动移除 |
| `weakref.WeakMethod` | 弱引用对象的绑定方法（`self.on_event`），避免事件总线回调导致隐式循环引用 |
| `weakref.finalize(obj, cb, *args)` | 替代 `__del__` 的清理钩子：保证回调至多执行一次、不复活对象、不受循环引用顺序干扰 |

### 强引用环、弱引用破环与 `tracemalloc` 对照实验

下面分别演示强引用环在关闭自动 GC 时不会立即销毁、改用弱引用回指父节点后立即销毁、`WeakValueDictionary` 自动淘汰，以及使用 `tracemalloc` 定位具体代码行的内存净增长：

```python
import gc
import tracemalloc
import weakref


class StrongNode:
    def __init__(self, name: str):
        self.name = name
        self.peer: StrongNode | None = None
        self.payload = bytearray(1024 * 64)


class TreeNode:
    """父 -> 子持强引用，子 -> 父持弱引用，无循环引用。"""

    def __init__(self, name: str, parent: "TreeNode | None" = None):
        self.name = name
        self.children: list[TreeNode] = []
        self._parent_ref = weakref.ref(parent) if parent is not None else None
        if parent is not None:
            parent.children.append(self)

    @property
    def parent(self) -> "TreeNode | None":
        return self._parent_ref() if self._parent_ref is not None else None


# 1. 强引用环：del 后不会立刻释放，必须等 gc.collect()
strong_events: list[str] = []
gc.disable()
try:
    n1, n2 = StrongNode("A"), StrongNode("B")
    n1.peer, n2.peer = n2, n1
    weakref.finalize(n1, strong_events.append, "strong_A_freed")
    del n1, n2
    print("强引用环 del 后事件:", strong_events)
    gc.collect()
    print("gc.collect() 后事件:", strong_events)
finally:
    gc.enable()

# 2. 弱引用破环：del 后立即由引用计数释放，不依赖循环 GC
tree_events: list[str] = []
gc.disable()
try:
    root = TreeNode("root")
    child = TreeNode("child", parent=root)
    weakref.finalize(root, tree_events.append, "root_freed")
    weakref.finalize(child, tree_events.append, "child_freed")
    del root, child
    print("弱引用树 del 后事件:", sorted(tree_events))
finally:
    gc.enable()

# 3. WeakValueDictionary 缓存自动失效
cache: weakref.WeakValueDictionary[str, StrongNode] = weakref.WeakValueDictionary()
item = StrongNode("cached")
cache["k1"] = item
print("缓存命中:", "k1" in cache)
del item
print("删强引用后缓存命中:", "k1" in cache)

# 4. tracemalloc 定位净增内存来源
tracemalloc.start()
snap1 = tracemalloc.take_snapshot()
blobs = [bytearray(1024 * 100) for _ in range(20)]  # 约 2 MiB
snap2 = tracemalloc.take_snapshot()
top_diff = snap2.compare_to(snap1, "lineno")[0]
print(f"tracemalloc 最大净增: {top_diff.size_diff / 1024:.1f} KiB")
del blobs
tracemalloc.stop()
```

输出：

```text
强引用环 del 后事件: []
gc.collect() 后事件: ['strong_A_freed']
弱引用树 del 后事件: ['child_freed', 'root_freed']
缓存命中: True
删强引用后缓存命中: False
tracemalloc 最大净增: 2001.1 KiB
```

并非所有 Python 对象都支持弱引用。`int`、`str`、`tuple`、`list`、`dict` 的直接实例为了保持内存紧凑，省略了弱引用链表指针槽位，直接对其调用 `weakref.ref()` 会抛出 `TypeError`。常规自定义类默认支持弱引用；但如果自定义类定义了 `__slots__`，必须在 `__slots__` 中显式加入 `"__weakref__"` 才能创建弱引用。

## 习题 { #_3 }

??? question "习题 1：对比共享元素容器的浅层大小与深度大小"

    分别构造两个长度为 1000 的列表：

    1. `unique_list = [f"user-{i:06d}-payload" for i in range(1000)]`（1000 个独立字符串）；
    2. `shared_list = [shared_str for _ in range(1000)]`（1000 次重复引用同一个 `shared_str = "user-000000-payload"`，使用推导式而非乘法以保持列表容量扩容行为一致）。

    分别打印两者的 `sys.getsizeof()` 和按 `id` 去重的 `deep_sizeof()`，解释为什么两者浅层大小完全一致而深度大小相差悬殊。

    ??? note "参考解答"

        Python 的 `list` 内部只存放指向元素对象的 8 字节指针数组。无论 1000 个槽位指向 1000 个不同字符串还是指向同一个字符串，列表壳体与指针数组本身的大小相同；但在按 `id` 去重统计深度内存时，共享字符串只计费一次，因此两者真实内存差距巨大：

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

        print("unique 浅层:", sys.getsizeof(unique_list), "B | 深度:", deep_sizeof(unique_list), "B")
        print("shared 浅层:", sys.getsizeof(shared_list), "B | 深度:", deep_sizeof(shared_list), "B")
        ```

        输出（64 位 CPython 3.14）：

        ```text
        unique 浅层: 8856 B | 深度: 68856 B
        shared 浅层: 8856 B | 深度: 8916 B
        ```

??? question "习题 2：用 `WeakValueDictionary` 实现可自动回收的资源缓存"

    设计一个 `Asset` 类（使用 `__slots__` 节省内存）和一个 `AssetManager` 类：

    - `AssetManager.get_or_load(key: str) -> Asset` 内部使用 `weakref.WeakValueDictionary` 缓存资源并记录 `load_count`；
    - 只要外部还持有某个 `Asset` 的强引用，再次按相同 `key` 获取时必须返回同一对象且不增加 `load_count`；
    - 外部释放所有强引用后，对象被自动回收；再次请求同一 `key` 时重新加载并使 `load_count` 递增。

    ??? note "参考解答"

        使用 `__slots__` 的类必须显式声明 `"__weakref__"` 才能存入 `WeakValueDictionary`：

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
        print("复用同一实例:", a1 is a2, "| load_count:", mgr.load_count)

        del a1, a2
        a3 = mgr.get_or_load("hero.png")
        print("释放后重新加载 load_count:", mgr.load_count)
        ```

        输出：

        ```text
        复用同一实例: True | load_count: 1
        释放后重新加载 load_count: 2
        ```

??? question "习题 3：复现绑定方法导致的隐式循环引用并用 `WeakMethod` 修复"

    如果对象内部把自己的绑定方法 `self.on_click` 存进 `self.callbacks` 列表，就会形成隐式引用环：`self -> callbacks -> bound_method -> self`（因为绑定方法对象内部强引用了 `self`）。

    编写实验代码对比 `LeakyWidget`（直接存 `self.on_click`）与 `CleanWidget`（存 `weakref.WeakMethod(self.on_click)`）：在临时关闭自动 GC 后删除实例，观察哪一个必须等待 `gc.collect()` 才能释放，并解释为什么不能直接用 `weakref.ref(self.on_click)`。

    ??? note "参考解答"

        每次读取 `self.on_click` 都会即时创建一个临时的绑定方法对象；如果直接写成 `weakref.ref(self.on_click)`，这个临时绑定方法语句结束就被销毁，弱引用立刻失效返回 `None`。标准库 `weakref.WeakMethod` 会分别弱引用实例与底层函数，调用时再按需重建绑定方法：

        ```python
        import gc
        import weakref


        class LeakyWidget:
            def __init__(self):
                self.callbacks = []
                self.callbacks.append(self.on_click)

            def on_click(self):
                return "clicked"


        class CleanWidget:
            def __init__(self):
                self.callbacks = []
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
            leaked_freed: list[bool] = []
            w1 = LeakyWidget()
            weakref.finalize(w1, leaked_freed.append, True)
            del w1
            print("LeakyWidget del 后释放:", leaked_freed)
            gc.collect()
            print("LeakyWidget GC 后释放 :", leaked_freed)

            clean_freed: list[bool] = []
            w2 = CleanWidget()
            print("CleanWidget 触发结果  :", w2.trigger())
            weakref.finalize(w2, clean_freed.append, True)
            del w2
            print("CleanWidget del 后释放:", clean_freed)
        finally:
            gc.enable()
        ```

        输出：

        ```text
        LeakyWidget del 后释放: []
        LeakyWidget GC 后释放 : [True]
        CleanWidget 触发结果  : ['clicked']
        CleanWidget del 后释放: [True]
        ```

## 参考资料

- [Python 官方文档：`gc` — 垃圾回收器接口](https://docs.python.org/3/library/gc.html)
- [Python 官方文档：`weakref` — 弱引用](https://docs.python.org/3/library/weakref.html)
- [Python 官方文档：`tracemalloc` — 跟踪内存分配](https://docs.python.org/3/library/tracemalloc.html)
- [Python 官方文档：Memory Management（C API 内存管理与 PyMalloc）](https://docs.python.org/3/c-api/memory.html)
- [PEP 683 — Immortal Objects, Using a Fixed Refcount](https://peps.python.org/pep-0683/)
