# 算法复杂度与数据布局

本文分析 Python 核心容器的时间复杂度与内存行为、对象指针数组与紧凑数值缓冲的局部性差异、`__slots__` 实例布局优化、缓冲协议与 `memoryview` 零拷贝切片，以及减少热点循环开销的常用方法。示例基于 Python 3.14（底层机制适用于 Python 3.12+）。

## 把查找从列表改成集合，代价花到了哪里

评估容器替换收益时，需要把**单次查找、建表开销与重复查询次数**分开计算。把列表转换为集合必须先遍历全部元素并计算哈希；如果总共只查一次，建表开销往往大于列表顺序查找本身。

```python
items = list(range(1000))
queries = [0, 999, 1001]
index = set(items)

print([q in items for q in queries])
print([q in index for q in queries])

# 估算列表顺序查找共需要比较的元素次数
checks = sum(items.index(q) + 1 if q in index else len(items) for q in queries)
print("列表顺序查找比较次数:", checks)
```

输出：

```text
[True, True, False]
[True, True, False]
列表顺序查找比较次数: 2001
```

在长度为 1000 的列表中，查找首项只需访问 1 次，查找末项与不存在的项都要访问 1000 次。集合把这部分成本前置到了建表阶段，并占用额外的哈希表空间——如果把 `set(items)` 写进每次查询的循环体内部，反而会放大开销。

另外，如果需要保留原始顺序或重复计数，不能直接用集合取代列表；可以保留原列表，额外维护一份用于成员判断的集合索引。

## 内置容器的时间复杂度与底层实现 { #python }

### 核心容器复杂度与扩容对照

| 容器类型 | 底层数据结构 | 随机访问 / 按键查找 | 尾部增删 | 头部 / 中间增删 | 成员测试 (`x in c`) | 扩容与内存行为 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `list` | 动态 `PyObject **` 指针数组 | 下标 `O(1)` | 均摊 `O(1)` | `O(n)`（移动后续指针） | `O(n)`（线性比较） | 容量不足时按约 `newsize + (newsize >> 3) + 6` 过量分配；删除元素通常不立即大幅缩容 |
| `dict` | 紧凑开放寻址哈希表（分离稀疏 `indices` 与紧凑 `entries`） | 均摊 `O(1)`（极端冲突 `O(n)`） | 插入/删尾均摊 `O(1)` | 删除任意键均摊 `O(1)`（写入 dummy 墓碑） | 均摊 `O(1)`（按键查） | 负载因子超过约 `2/3` 触发 `O(n)` 重哈希（Rehash）；保留插入顺序 |
| `set` | 开放寻址哈希表（不保序） | 不支持下标 | `add`/`discard` 均摊 `O(1)` | 删除均摊 `O(1)` | 均摊 `O(1)` | 负载因子约 `2/3` 触发重哈希；集合运算复杂度随输入规模线性增长 |
| `collections.deque` | 双向定长块链表（每块 64 个 `PyObject *` 指针） | 首尾 `O(1)`，中间 `d[i]` 为 `O(n)` | 严格 `O(1)` | `appendleft`/`popleft` 严格 `O(1)` | `O(n)` | 按固定块按需分配与释放，无整表搬移；支持 `maxlen` 固定长度环形缓冲 |
| `str` | 不可变紧凑字符数组（PEP 393 自适应 1/2/4 字节码位宽度） | 下标 `O(1)` | 不可原地修改（拷贝 `O(n)`） | 不可原地修改（拷贝 `O(n)`） | 子串查找平均 `O(n)` | 脱离单引用特例后，循环中 `s += chunk` 会反复分配并复制历史内容，退化为 `O(n^2)` |

### 关键底层机理

1. **`list` 的过量分配（Over-allocation）**：
   如果每次 `append()` 只扩容 1 个槽位并重新分配内存，连续追加 `n` 次会退化为 `O(n^2)` 拷贝。CPython 的 `list_resize()` 在扩容时额外预留约 `12.5%` 加常数个槽位，使实际容量按 `0 → 4 → 8 → 16 → 24 → 32 → 40 → 52 → ...` 阶梯增长，从而把 `append` 的均摊复杂度降到 `O(1)`。但代价是头部插入 `insert(0, x)` 和弹出 `pop(0)` 必须移动剩余的 `n - 1` 个指针；先进先出队列应使用 `collections.deque`。
2. **`dict` 的紧凑哈希表与重哈希**：
   从 Python 3.6 起，`dict` 将原先稀疏存放 `(hash, key, value)` 的单表拆分为两张表：一张只存整数下标的稀疏 `indices` 表（随表容量动态采用 1、2、4 或 8 字节整型），以及一张按插入顺序紧凑排列的 `entries` 数组。这保留了插入顺序、降低了空槽内存浪费，也提高了顺序遍历的缓存局部性。但在大字典连续插入触发 Rehash 时仍会产生瞬时抖动；若自定义 `__hash__` 引发大量哈希冲突，查找也会退化为 `O(n)`。
3. **`str` 拼接的 `+=` 退化与 `"".join()`**：
   CPython 对“恰好引用计数为 1 的局部变量 `str` 原地 `+=`”做了特殊的 `realloc` 优化，但这一优化很脆弱：只要字符串被其他容器或变量引用、跨越函数边界或在非 CPython 运行时上执行，就会失效；此外，一旦拼接引入更宽的 Unicode 字符（例如 ASCII 混入中文或 Emoji），也必须整体升级码位宽度并复制。多段文本拼接应统一使用 `"".join(parts)`——它会先扫描各段计算精确总长度与最大码位宽度，再做一次内存分配与一次线性拷贝，稳定保持 `O(n)`。

### 容器扩容、队列与字符串拼接实测

```python
from collections import deque
import sys
import timeit

# 1. 观察 list 过量分配阶梯（元素数 -> 列表对象浅层字节数）
lst: list[int] = []
prev_size = sys.getsizeof(lst)
steps: list[tuple[int, int]] = [(0, prev_size)]
for i in range(1, 45):
    lst.append(i)
    cur_size = sys.getsizeof(lst)
    if cur_size != prev_size:
        steps.append((i, cur_size))
        prev_size = cur_size

print("list 扩容阶梯 (元素数, 字节数):", steps)


# 2. 对比队列头部弹出：list.pop(0) O(n^2) vs deque.popleft() O(n)
N_QUEUE = 25_000


def drain_list(n: int) -> int:
    q = list(range(n))
    total = 0
    while q:
        total += q.pop(0)
    return total


def drain_deque(n: int) -> int:
    q = deque(range(n))
    total = 0
    while q:
        total += q.popleft()
    return total


t_list_pop = min(timeit.repeat(lambda: drain_list(N_QUEUE), repeat=3, number=1))
t_deque_pop = min(timeit.repeat(lambda: drain_deque(N_QUEUE), repeat=3, number=1))
print(
    f"队列弹出 {N_QUEUE} 项 | list.pop(0): {t_list_pop * 1000:.2f} ms"
    f" | deque.popleft(): {t_deque_pop * 1000:.2f} ms | 比值: {t_list_pop / t_deque_pop:.1f}x"
)


# 3. 对比有外部别名时的 str += 退化 vs "".join()
chunks = ["item-" + str(i) for i in range(12_000)]


def concat_plus_aliased(parts: list[str]) -> str:
    s = ""
    snapshots: list[str] = []
    for p in parts:
        snapshots.append(s)  # 额外引用使原地 realloc 失效，退化为 O(n^2)
        s += p
    return s


def concat_join(parts: list[str]) -> str:
    return "".join(parts)


t_plus = min(timeit.repeat(lambda: concat_plus_aliased(chunks), repeat=3, number=1))
t_join = min(timeit.repeat(lambda: concat_join(chunks), repeat=3, number=1))
print(
    f"拼接 {len(chunks)} 段 | += (有别名): {t_plus * 1000:.2f} ms"
    f" | ''.join(): {t_join * 1000:.2f} ms | 比值: {t_plus / t_join:.1f}x"
)
```

在 64 位 Python 3.14.2 上，`list` 扩容阶梯输出为：

```text
list 扩容阶梯 (元素数, 字节数): [(0, 56), (1, 88), (5, 120), (9, 184), (17, 248), (25, 312), (33, 376), (41, 472)]
```

以空列表 `56` 字节为基准，每个指针占 `8` 字节，每次跳变正好对应 `0 → 4 → 8 → 16 → 24 → 32 → 40 → 52` 的槽位容量增长。

## 内存布局与 CPU 缓存局部性 { #cpu-cache-locality }

### `list[float]` 与 `array('d')` 的内存排布差异

列表在内存中连续保存的是对象指针，各个元素对象本身可能分散在堆的不同位置。在 64 位 CPython 中存放大量同类型双精度浮点数时，`list[float]` 与 `array('d')` 的内存结构截然不同：

```mermaid
flowchart TB
    subgraph ListLayout["list[float]：指针数组 + 散落堆对象（多次间接跳转）"]
        LP["PyListObject 指针数组 [ptr0 | ptr1 | ptr2 | ...]（每项 8B）"]
        F0["堆地址 0x1040: PyFloatObject (24B) ob_refcnt + ob_type + 1.0"]
        F1["堆地址 0x7a80: PyFloatObject (24B) ob_refcnt + ob_type + 2.0"]
        F2["堆地址 0x3c20: PyFloatObject (24B) ob_refcnt + ob_type + 3.0"]
        LP --> F0
        LP --> F1
        LP --> F2
    end
    subgraph ArrayLayout["array('d') / bytearray：连续紧凑裸数值"]
        AP["连续缓冲区 | 1.0 (8B) | 2.0 (8B) | 3.0 (8B) | 4.0 (8B) | 5.0 (8B) | 6.0 (8B) | 7.0 (8B) | 8.0 (8B) |"]
    end
```

1. **`list[float]` 的空间与访问成本**：
   - **空间占用 4–5 倍**：列表指针数组为每项存一个 `8` 字节指针（含过量分配均摊约 `9` 字节），而每个浮点数都是独立的 `PyFloatObject` 堆对象（64 位下 `24` 字节：`8B` 引用计数 + `8B` 类型指针 + `8B` `double` 值），按分配器对齐后每项通常消耗 `32 ~ 40` 字节。
   - **指针间接跳转（Pointer Chasing）**：顺序遍历时，CPU 先读指针 `ptr[i]` 再跳往堆上的离散地址取 `ob_fval`，容易触发 L1/L2 缓存未命中与流水线停顿（Memory Stall），同时还伴随引用计数与类型分派成本。
2. **`array.array('d')` 与 `bytearray` 的紧凑存储**：
   - `array('d')` 在单块连续内存中紧挨着存放原生 C `double`（每项固定 `8` 字节），不含 `PyObject` 头部与指针层。
   - 在常见的 64 字节缓存行上，一条对齐的缓存行可容纳 8 个双精度浮点数，适合被 C 扩展、数值库或批量 I/O 连续读取。

> `array('d')` 的直接优势是 4–5 倍内存压缩以及支持缓冲协议零拷贝对接 C/NumPy/文件 I/O。如果在纯 Python `for` 循环中逐项索引 `arr[i]`，每次读取仍会临时装箱成新的 `PyFloatObject`，逐项遍历速度并不一定快于 `list[float]`；计算加速应把连续内存交给 C 内置聚合、批量 I/O（`frombytes`/`tobytes`）或向量化/原生扩展完成。

### 用 `tracemalloc` 对比真实内存占用

`sys.getsizeof(float_list)` 只计算列表对象头和指针数组的浅层大小，不含 20 万个 `PyFloatObject` 本体的内存。下面用 `tracemalloc` 测量实际堆占用：

```python
from array import array
import sys
import tracemalloc

N = 200_000

tracemalloc.start()
float_list = [float(i) * 0.5 for i in range(N)]
list_cur, _ = tracemalloc.get_traced_memory()
tracemalloc.stop()

tracemalloc.start()
float_arr = array("d", (float(i) * 0.5 for i in range(N)))
arr_cur, _ = tracemalloc.get_traced_memory()
tracemalloc.stop()

print(f"元素个数: {N:,}")
print(f"list[float] -> getsizeof(浅层): {sys.getsizeof(float_list) / 1e6:.2f} MB | tracemalloc(真实): {list_cur / 1e6:.2f} MB")
print(f"array('d')  -> getsizeof(浅层): {sys.getsizeof(float_arr) / 1e6:.2f} MB | tracemalloc(真实): {arr_cur / 1e6:.2f} MB")
print(f"真实内存压缩比: {list_cur / arr_cur:.2f}x")
```

在 64 位 Python 3.14 下，`list[float]` 真实占用约 `6.4 MB`，而 `array('d')` 仅约 `1.7 MB`，内存压缩比接近 `4x`。

## 类实例布局与 `__slots__` { #slots }

当进程内需要同时驻留数十万个字段结构固定的对象（如行情快照、订单记录、AST 节点、图顶点）时，普通类实例的动态属性机制会带来可观的内存和访问开销。

默认情况下，Python 实例关联一个动态属性存储（`__dict__` 或 PEP 412 共享键值数组），以支持运行期动态添加任意属性。为类声明 `__slots__`（或使用 Python 3.10+ 的 `@dataclass(slots=True)`）后，CPython 在类创建期即把各字段编译为固定的结构体字节偏移：

- 移除每个实例的 `__dict__` 与 `__weakref__` 指针，字段指针直接内嵌在实例内存块中；
- 每个属性对应 C 层的 `member_descriptor`，读写通过固定偏移直接访问，并能命中 PEP 659 的 `LOAD_ATTR_SLOT` 特化指令。

### 10 万个实例的内存、速度与字节码实测

```python
from dataclasses import dataclass
import dis
import timeit
import tracemalloc


@dataclass
class TickDict:
    symbol_id: int
    price: float
    volume: int
    bid: float
    ask: float


@dataclass(slots=True)
class TickSlots:
    symbol_id: int
    price: float
    volume: int
    bid: float
    ask: float


N = 100_000

tracemalloc.start()
dict_objs = [TickDict(1, 100.5, 50, 100.4, 100.6) for _ in range(N)]
dict_mem, _ = tracemalloc.get_traced_memory()
tracemalloc.stop()

tracemalloc.start()
slot_objs = [TickSlots(1, 100.5, 50, 100.4, 100.6) for _ in range(N)]
slot_mem, _ = tracemalloc.get_traced_memory()
tracemalloc.stop()


def scan_and_update(objs: list) -> float:
    total = 0.0
    for o in objs:
        spread = o.ask - o.bid
        o.price = o.bid + spread * 0.5
        total += o.price
    return total


# 预热触发自适应特化
scan_and_update(dict_objs[:50])
scan_and_update(slot_objs[:50])

t_dict = min(timeit.repeat(lambda: scan_and_update(dict_objs), repeat=5, number=5))
t_slot = min(timeit.repeat(lambda: scan_and_update(slot_objs), repeat=5, number=5))


def read_slot_price(o: TickSlots) -> float:
    return o.price


for _ in range(30):
    read_slot_price(slot_objs[0])
slot_ops = [ins.opname for ins in dis.get_instructions(read_slot_price, adaptive=True)]

print(
    f"10万对象内存 | 普通 dataclass: {dict_mem / 1e6:.2f} MB"
    f" | slots=True: {slot_mem / 1e6:.2f} MB | 节省: {(1 - slot_mem / dict_mem) * 100:.1f}%"
)
print(
    f"10万对象读写 | 普通 dataclass: {t_dict * 1000:.2f} ms"
    f" | slots=True: {t_slot * 1000:.2f} ms | 加速比: {t_dict / t_slot:.2f}x"
)
print("slot 读取特化指令:", slot_ops)
```

在 Python 3.14.2 下，`slot 读取特化指令` 输出为 `['RESUME_CHECK', 'LOAD_FAST_BORROW', 'LOAD_ATTR_SLOT', 'RETURN_VALUE']`。

### 使用 `__slots__` 的边界条件

- **禁止动态绑定未声明属性**：给未列出的属性名赋值会抛出 `AttributeError`。
- **默认不支持弱引用**：如果对象需要放入 `weakref.ref` 或 `WeakValueDictionary`，需在 `__slots__` 中显式包含 `"__weakref__"`，或使用 Python 3.11+ 的 `@dataclass(slots=True, weakref_slot=True)`。
- **继承链约束**：若父类定义了 `__slots__`，但子类未定义 `__slots__`（即便不新增字段也要写 `__slots__ = ()`），子类实例会自动恢复 `__dict__`；多继承时若多个基类都定义了非空 `__slots__`，会触发 `TypeError: multiple bases have instance lay-out conflict`。
- **只读小型记录可比较 `NamedTuple`**：字段不可变且数量较少时，`typing.NamedTuple` 基于紧凑元组实现，内存占用往往与 `__slots__` 相当甚至更低。

## 缓冲协议与 `memoryview` 零拷贝 { #buffer-protocol-memoryview }

### 为什么 `bytes[a:b]` 切片在流式解析中成本高昂

对 `bytes` 或 `bytearray` 执行切片 `chunk = payload[offset : offset + size]` 会申请一块新的 `size` 字节内存并执行 `memcpy`。若在循环中不断对大缓冲区做 `buf = buf[header_len:]` 滑动消费，总复制量会膨胀为 `O(n^2)`，迅速占满 CPU 与内存带宽。

### 缓冲协议与 `memoryview` 视图机制

CPython 的**缓冲协议（Buffer Protocol，PEP 3118 / `Py_buffer`）**允许持有原生字节内存的对象——包括 `bytes`、`bytearray`、`array.array`、`mmap.mmap`、`ctypes` 数组以及 NumPy `ndarray`、Apache Arrow Buffer、PyTorch Tensor——在 C 层直接暴露裸指针、字节长度、格式与维度信息。

`memoryview(obj)` 是缓冲协议在 Python 层的轻量零拷贝视图：

- **切片严格 `O(1)`**：`mv[a:b]` 不拷贝底层数据，仅构造新视图并调整指针偏移与长度。
- **零拷贝类型重解释**：`mv.cast(fmt)` 可将原始字节视图按 `uint32`（`'I'`）、`float64`（`'d'`）等格式或多维形状重新解释，不发生数据复制。
- **直接对接标准库与数值接口**：`struct.unpack_from(fmt, mv, offset)`、`hashlib.sha256(mv)`、`zlib.compress(mv)`、`socket.send(mv)` / `socket.recv_into(mv)`、`file.write(mv)` 以及 `np.frombuffer(mv, ...)` 均可直接消费 `memoryview`。
- **生命周期与 `BufferError` 保护**：只要可变缓冲区（如 `bytearray`、`array.array`）存在未释放的导出视图（包含子切片），底层会拒绝任何可能触发地址重分配的扩容或清空操作并抛出 `BufferError`，防止出现悬空指针。因此应使用 `with memoryview(buf) as mv:`，并在不再需要子视图时调用 `.release()`。

### 切片开销与二进制帧解析实测

```python
import hashlib
import struct
import timeit
import tracemalloc

BUF_SIZE = 20 * 1024 * 1024
raw_bytes = b"\x01\x02\x03\x04" * (BUF_SIZE // 4)
SLICE_LEN = 10 * 1024 * 1024


def slice_bytes_copy() -> int:
    total = 0
    for offset in range(0, 5_000_000, 250_000):
        part = raw_bytes[offset : offset + SLICE_LEN]  # O(SLICE_LEN) 拷贝
        total += len(part)
    return total


def slice_memoryview_zerocopy() -> int:
    total = 0
    with memoryview(raw_bytes) as mv:
        for offset in range(0, 5_000_000, 250_000):
            part = mv[offset : offset + SLICE_LEN]  # O(1) 零拷贝视图
            total += len(part)
    return total


tracemalloc.start()
slice_bytes_copy()
_, peak_bytes = tracemalloc.get_traced_memory()
tracemalloc.stop()

tracemalloc.start()
slice_memoryview_zerocopy()
_, peak_mv = tracemalloc.get_traced_memory()
tracemalloc.stop()

t_copy = min(timeit.repeat(slice_bytes_copy, repeat=3, number=5))
t_mv = min(timeit.repeat(slice_memoryview_zerocopy, repeat=3, number=5))

print(
    f"20次 10MB 切片 | bytes: {t_copy * 1000:.2f} ms (峰值 {peak_bytes / 1e6:.2f} MB)"
    f" | memoryview: {t_mv * 1000:.3f} ms (峰值 {peak_mv / 1e3:.2f} KB)"
)

# 自定义二进制帧零拷贝解析与 BufferError 保护：[4B magic][4B length][payload]
payload = b"hello-zero-copy-buffer-protocol"
frame = bytearray(struct.pack("!4sI", b"KMSG", len(payload)))
frame.extend(payload)

with memoryview(frame) as mv:
    magic, length = struct.unpack_from("!4sI", mv, 0)
    body_view = mv[8 : 8 + length]
    digest = hashlib.sha256(body_view).hexdigest()
    print("帧魔数:", magic, "| 载荷摘要一致:", digest == hashlib.sha256(payload).hexdigest())

    try:
        frame.append(0xFF)
    except BufferError as err:
        print("活跃视图期间扩容被拦截:", err)
    body_view.release()

frame.append(0xFF)
print("释放全部视图后末尾字节:", hex(frame[-1]))
```

## 减少循环中的重复工作 { #pythonic_1 }

在不更换数据结构和运行时的前提下，优化纯 Python 热点循环通常按以下四个方向推进：

1. **把循环推入 C 实现的内置函数与 `itertools`**：`sum`、`min`、`max`、`any`、`all`、`map`、`list.sort` 以及 `itertools`（`accumulate`、`compress`、`chain.from_iterable`、`batched`）内部以纯 C 循环迭代，减少字节码分派次数。
2. **把高频属性或全局符号提升为局部变量**：函数体内的局部变量编译为 `LOAD_FAST`，直接按编译期下标读取栈帧数组；在百万级循环前写 `sqrt = math.sqrt` 或 `append = result.append`，可将 `LOAD_GLOBAL` 与 `LOAD_ATTR` 移出循环体。
3. **使用推导式（PEP 709）与生成器惰性求值**：
   - 从 Python 3.12 起，PEP 709 将列表、集合、字典推导式直接内联进外层函数栈帧，不再构造隐藏的 `<listcomp>` 嵌套函数（字节码中不含 `MAKE_FUNCTION`，通过 `LOAD_FAST_AND_CLEAR` 与异常表保持循环变量不泄漏），配合 `LIST_APPEND` 指令通常快于手写 `for + append`；
   - 仅消费一次的大序列应使用生成器表达式（如 `sum(x * x for x in data)`、`any(cond(x) for x in stream)`），将中间内存从 `O(n)` 压到 `O(1)` 并支持短路提前结束。
4. **对纯函数使用有界缓存 `functools.lru_cache` 与提前返回**：对无副作用且参数可哈希的重复子问题使用 `@functools.lru_cache(maxsize=...)` 或只读字典查表，并将低成本高命中的分支放在 `if` 前端提前 `return`。

> 使用 `lru_cache` 需注意两个内存边界：其一，不要直接装饰普通实例方法，否则缓存键持有的 `self` 强引用会阻止实例被回收，应改用模块级函数或 `@functools.cached_property`；其二，线上接收外部动态输入时应指定合理的 `maxsize`，避免使用无界 `@functools.cache`（`maxsize=None`）造成内存持续增长。

### 四项优化的综合实测

```python
import dis
from functools import lru_cache
import itertools
import math
import timeit

DATA = list(range(1, 50_001))


# 1. 手写循环 vs 内置 sum
def sum_loop(nums: list[int]) -> int:
    total = 0
    for x in nums:
        total += x
    return total


t_loop = min(timeit.repeat(lambda: sum_loop(DATA), repeat=5, number=40))
t_c_sum = min(timeit.repeat(lambda: sum(DATA), repeat=5, number=40))
print(f"[1] 手写循环: {t_loop * 1000:.2f} ms | 内置 sum: {t_c_sum * 1000:.2f} ms | 加速: {t_loop / t_c_sum:.2f}x")


# 2. 循环内属性查找 vs 局部变量绑定
def sqrt_global_attr(nums: list[int]) -> float:
    total = 0.0
    for x in nums:
        total += math.sqrt(x)
    return total


def sqrt_local_fast(nums: list[int]) -> float:
    sqrt = math.sqrt
    total = 0.0
    for x in nums:
        total += sqrt(x)
    return total


t_g = min(timeit.repeat(lambda: sqrt_global_attr(DATA), repeat=5, number=20))
t_l = min(timeit.repeat(lambda: sqrt_local_fast(DATA), repeat=5, number=20))
print(f"[2] math.sqrt: {t_g * 1000:.2f} ms | 局部绑定: {t_l * 1000:.2f} ms | 加速: {t_g / t_l:.2f}x")


# 3. PEP 709 内联推导式 vs for + append
def double_for_append(nums: list[int]) -> list[int]:
    res = []
    for x in nums:
        res.append(x * 2)
    return res


def double_listcomp(nums: list[int]) -> list[int]:
    return [x * 2 for x in nums]


comp_ops = [ins.opname for ins in dis.get_instructions(double_listcomp)]
t_for = min(timeit.repeat(lambda: double_for_append(DATA), repeat=5, number=20))
t_comp = min(timeit.repeat(lambda: double_listcomp(DATA), repeat=5, number=20))
print(
    f"[3] for+append: {t_for * 1000:.2f} ms | 推导式: {t_comp * 1000:.2f} ms"
    f" | 含 MAKE_FUNCTION: {'MAKE_FUNCTION' in comp_ops} | 含 LIST_APPEND: {'LIST_APPEND' in comp_ops}"
)


# 4. lru_cache 消除重复子问题与 itertools.compress 过滤
def ways_plain(n: int) -> int:
    if n <= 2:
        return n
    return ways_plain(n - 1) + ways_plain(n - 2)


@lru_cache(maxsize=256)
def ways_cached(n: int) -> int:
    if n <= 2:
        return n
    return ways_cached(n - 1) + ways_cached(n - 2)


t_plain = timeit.timeit(lambda: ways_plain(28), number=1)
ways_cached.cache_clear()
t_cached = timeit.timeit(lambda: ways_cached(28), number=1)
print(f"[4] 无缓存递归: {t_plain * 1000:.2f} ms | lru_cache: {t_cached * 1000:.4f} ms")

mask = [x % 7 == 0 for x in DATA]
filtered = list(itertools.compress(DATA, mask))
print("itertools.compress 筛选数量:", len(filtered))
```

## 习题

??? question "习题 1：把隐式 `O(n^2)` 的保序去重合并重构为 `O(n)`"

    现有两份包含重复记录的活跃用户日志列表 `day1` 与 `day2`，要求按首次出现顺序合并去重。原始写法如下：

    ```python
    def merge_unique_slow(a: list[str], b: list[str]) -> list[str]:
        result: list[str] = []
        for user in a + b:
            if user not in result:
                result.append(user)
        return result
    ```

    分析其性能瓶颈，编写时间复杂度为 `O(n)` 且严格保留首次出现顺序的 `merge_unique_fast(a, b)`，并对比两者耗时与结果一致性。

    ??? note "参考解答"

        `merge_unique_slow` 有两处开销：`a + b` 额外分配了一份合并列表，且循环中的 `user not in result` 对 `list` 做线性扫描，使总复杂度达到 `O(n^2)`。使用 `itertools.chain(a, b)` 零拷贝串联两个序列，再交给 Python 3.7+ 保序的 `dict.fromkeys()` 在 C 层一次完成去重与保序，整体为 `O(n)`：

        ```python
        import itertools
        import timeit


        def merge_unique_slow(a: list[str], b: list[str]) -> list[str]:
            result: list[str] = []
            for user in a + b:
                if user not in result:
                    result.append(user)
            return result


        def merge_unique_fast(a: list[str], b: list[str]) -> list[str]:
            return list(dict.fromkeys(itertools.chain(a, b)))


        day1 = [f"u_{i % 3000}" for i in range(6_000)]
        day2 = [f"u_{(i + 1500) % 4500}" for i in range(6_000)]

        expected = merge_unique_slow(day1, day2)
        actual = merge_unique_fast(day1, day2)

        t_slow = min(timeit.repeat(lambda: merge_unique_slow(day1, day2), repeat=3, number=1))
        t_fast = min(timeit.repeat(lambda: merge_unique_fast(day1, day2), repeat=3, number=1))

        print("结果一致:", actual == expected, "| 去重后数量:", len(actual))
        print(f"O(n^2) 慢版: {t_slow * 1000:.2f} ms | O(n) dict.fromkeys: {t_fast * 1000:.2f} ms | 加速: {t_slow / t_fast:.1f}x")
        ```

??? question "习题 2：用 `memoryview` 实现零拷贝长度前缀二进制流拆包器"

    假设收到一整块连续排列多条消息的 `bytes` 或 `bytearray`，每条消息格式为 `[4 字节大端无符号长度 L][L 字节载荷]`。请编写生成器函数 `iter_frames_zerocopy(buf: bytes | bytearray)`：

    1. 使用 `memoryview(buf)` 与 `struct.unpack_from("!I", mv, offset)` 逐帧解析；
    2. 每次 `yield` 返回当前载荷的 `memoryview` 零拷贝切片；
    3. 若末尾帧头或帧体截断，抛出 `ValueError`；
    4. 用 200 条、每条 50 KB（共 10 MB）的测试流配合 `tracemalloc` 验证峰值分配远小于载荷总大小。

    ??? note "参考解答"

        通过单个整型游标 `offset` 滑动推进并产出 `mv[offset:end]` 视图，避免在循环中复制载荷字节；调用方消费完每帧后释放视图：

        ```python
        from collections.abc import Iterator
        import struct
        import tracemalloc


        def iter_frames_zerocopy(buf: bytes | bytearray) -> Iterator[memoryview]:
            with memoryview(buf) as mv:
                n = len(mv)
                offset = 0
                while offset < n:
                    if n - offset < 4:
                        raise ValueError(f"帧头截断：偏移 {offset} 处仅剩 {n - offset} 字节")
                    (length,) = struct.unpack_from("!I", mv, offset)
                    offset += 4
                    end = offset + length
                    if end > n:
                        raise ValueError(f"帧体截断：期望 {length} 字节，实际仅剩 {n - offset} 字节")
                    yield mv[offset:end]
                    offset = end


        payload = b"X" * 50_000
        stream = (struct.pack("!I", len(payload)) + payload) * 200

        tracemalloc.start()
        count = 0
        total_bytes = 0
        for frame_view in iter_frames_zerocopy(stream):
            count += 1
            total_bytes += len(frame_view)
            frame_view.release()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        print(f"解析帧数: {count} | 总字节: {total_bytes / 1e6:.1f} MB | 峰值分配: {peak / 1024:.1f} KB")
        ```

??? question "习题 3：排查 `__slots__` 继承链与弱引用缺陷"

    下面定义了树节点基类与子类，但运行时存在两处问题：`BrokenLeaf` 实例依然带有 `__dict__`，且无法对实例创建 `weakref.ref()`。请修复类定义，并验证修复后 5 万个实例的内存占用变化。

    ```python
    class BrokenBase:
        __slots__ = ("node_id", "weight")

        def __init__(self, node_id: int, weight: float) -> None:
            self.node_id = node_id
            self.weight = weight


    class BrokenLeaf(BrokenBase):
        def __init__(self, node_id: int, weight: float, label: str) -> None:
            super().__init__(node_id, weight)
            self.label = label
    ```

    ??? note "参考解答"

        基类需在 `__slots__` 中声明 `"__weakref__"`（整条继承链声明一次即可），并且每个子类都必须显式声明 `__slots__`（即使不新增字段也要写 `__slots__ = ()`），否则子类会重新获得 `__dict__`：

        ```python
        import tracemalloc
        import weakref


        class BrokenBase:
            __slots__ = ("node_id", "weight")

            def __init__(self, node_id: int, weight: float) -> None:
                self.node_id = node_id
                self.weight = weight


        class BrokenLeaf(BrokenBase):
            def __init__(self, node_id: int, weight: float, label: str) -> None:
                super().__init__(node_id, weight)
                self.label = label


        class FixedBase:
            __slots__ = ("node_id", "weight", "__weakref__")

            def __init__(self, node_id: int, weight: float) -> None:
                self.node_id = node_id
                self.weight = weight


        class FixedLeaf(FixedBase):
            __slots__ = ("label",)

            def __init__(self, node_id: int, weight: float, label: str) -> None:
                super().__init__(node_id, weight)
                self.label = label


        leaf = FixedLeaf(1, 3.5, "ok")
        ref = weakref.ref(leaf)
        print("BrokenLeaf 有 __dict__:", hasattr(BrokenLeaf(1, 3.5, "x"), "__dict__"))
        print("FixedLeaf 有 __dict__ :", hasattr(leaf, "__dict__"), "| weakref 可用:", ref() is leaf)

        N = 50_000
        tracemalloc.start()
        b_list = [BrokenLeaf(i, 1.0, "a") for i in range(N)]
        mem_broken, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        tracemalloc.start()
        f_list = [FixedLeaf(i, 1.0, "a") for i in range(N)]
        mem_fixed, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        print(
            f"5万实例内存 | BrokenLeaf: {mem_broken / 1e6:.2f} MB"
            f" | FixedLeaf: {mem_fixed / 1e6:.2f} MB | 节省: {(1 - mem_fixed / mem_broken) * 100:.1f}%"
        )
        ```

## 参考资料

- [Python Wiki：TimeComplexity（内置容器时间复杂度）](https://wiki.python.org/moin/TimeComplexity)
- [Python 官方文档：Buffer Protocol（缓冲协议）](https://docs.python.org/3/c-api/buffer.html)
- [Python 官方文档：`memoryview` 与内置二进制序列](https://docs.python.org/3/library/stdtypes.html#memoryview)
- [Python 官方文档：`array` — 高效数值数组](https://docs.python.org/3/library/array.html)
- [PEP 393 — Flexible String Representation](https://peps.python.org/pep-0393/)
- [PEP 709 — Inlined comprehensions](https://peps.python.org/pep-0709/)
