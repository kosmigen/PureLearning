# GIL 演进、自由线程与子解释器

在过去三十多年里，**GIL（Global Interpreter Lock，全局解释器锁）**一直是 Python 并发领域争议最多、误解也最多的核心机制。但随着 Python 3.12（每解释器独立 GIL）、Python 3.13（实验性无 GIL 构建）到 **Python 3.14 正式支持自由线程（Free-Threading，PEP 779）与标准库并发子解释器（`concurrent.interpreters`，PEP 734）**，CPython 终于进入了真正的多核并行时代。本篇将系统讲清 GIL 的来龙去脉、无锁化改造的四大底层基石，以及三种多核并发路线的工程选型。

---

## 一、GIL 存在的历史与技术根源

GIL 是 CPython 解释器内部的一把**全局互斥锁**：在启用 GIL 的标准构建中，**同一时刻只允许一个操作系统线程执行 Python 字节码**。

```mermaid
flowchart LR
    T1["线程 1 (CPU 密集)"] -- "持有 GIL 执行 5ms" --> GIL{"Global Interpreter Lock"}
    T2["线程 2 (CPU 密集)"] -. "阻塞等待 GIL" .-> GIL
    T3["线程 3 (I/O 或 C 扩展)"] -- "进入内核 I/O / Py_BEGIN_ALLOW_THREADS\n主动释放 GIL -> 真并行" --> OS["操作系统内核 / 原生计算"]
```

### 1. 为什么 CPython 当初必须引入 GIL？

GIL 并非“设计失误”，而是 1990 年代单核 CPU 时代极具工程实用主义的架构权衡：

1. **保护非原子引用计数（`ob_refcnt`）**：CPython 几乎每执行几条字节码就会频繁执行 `Py_INCREF` / `Py_DECREF`。如果没有 GIL，两个线程同时对同一个对象的引用计数做 `+1`/`-1` 会引发数据竞争（Data Race），轻则内存泄漏，重则引用计数提前归零造成悬垂指针与段错误（Use-After-Free）。
2. **极致的单线程性能**：如果当年对每次引用计数都使用 CPU 原子指令（如 x86 `LOCK XADD`）并对所有容器加细粒度锁，单线程性能会暴跌 30%~50% 以上（1999 年著名的 Greg Stein Free-Threading 补丁就因单线程性能严重退化而被否决）。
3. **造就了庞大的 C 扩展生态**：成千上万的 C/C++ 扩展库（早期数据科学、加密、解析库）默认假设“只要持有 GIL，我的模块全局状态就是线程安全的”，极大降低了编写 C 扩展的心智负担。

### 2. GIL 的抢占切换机制（`sys.getswitchinterval()`）

早期的 CPython 按“每执行 100 条字节码释放一次锁”来调度线程，但这导致长耗时字节码与短字节码极不公平。自 Python 3.2 起，CPython 采用了**基于固定时间片（默认 `5 ms`）的协作式抢占机制**：

- 当有其他线程正在等待 GIL 时，等待超过 `sys.getswitchinterval()`（默认 `0.005` 秒）后会向解释器设置一个 `DROP_GIL` 请求标志；
- 当前持有 GIL 的线程在字节码主循环的安全点（如循环回跳 `JUMP_BACKWARD`、函数调用入口）检查 `eval_breaker` 标志，看到请求后主动释放 GIL 并通知等待线程接管；
- 开发者可通过 `sys.getswitchinterval()` 查看、通过 `sys.setswitchinterval(seconds)` 调整该阈值（通常不建议随意调小，否则上下文切换开销会急剧放大）。

### 3. 哪些场景天然不受 GIL 限制？

一个高频误区是“因为有 GIL，所以 Python 多线程毫无用处”。事实恰恰相反，只要线程执行到**主动释放 GIL**的 C 层边界，多个线程就会立刻在多核 CPU 上真正并行：

- **阻塞式 I/O 操作**：网络 Socket 收发、磁盘文件读写、`time.sleep()`、数据库驱动网络等待——进入系统调用前 CPython 自动释放 GIL，返回后再重新竞争 GIL；
- **释放 GIL 的原生 C/Rust 扩展**：标准库中的 `hashlib`（大块数据哈希）、`zlib` / `bz2` / `lzma` 压缩、`sqlite3` 查询，以及第三方 `NumPy`、`SciPy`、`Polars`、`OpenCV` 和使用 `py.detach()` / `allow_threads` 的 Rust PyO3 扩展，在进入纯原生计算循环前都会通过 `Py_BEGIN_ALLOW_THREADS` 宏释放 GIL！

---

## 二、传统 GIL 下的“护航效应”与实测对比

在传统 GIL 构建下，如果在多核机器上用多个线程跑**纯 Python CPU 密集循环**，不仅无法提速，反而常常**比单线程串行还要慢**！背后主要有两大元凶：

1. **护航效应与锁抖动（Convoy Effect & Lock Thrashing）**：多个 CPU 密集线程被操作系统调度到不同物理核上并发唤醒，但每 5 ms 就要在操作系统互斥量/条件变量上反复争抢同一把 GIL，触发大量内核态上下文切换和 CPU 缓存行迁移；
2. **I/O 响应线程饥饿**：当 CPU 密集线程与高并发网络 I/O 线程混跑在同一个进程中时，刚从内核 `epoll` 唤醒的 I/O 线程必须排在 CPU 线程后面抢 GIL，导致接口 P99 延迟恶化。

下面的基准测试在当前环境中同时对比两类任务：**纯 Python 算术循环** vs **释放 GIL 的 `hashlib.pbkdf2_hmac` 密集哈希**（单线程顺序执行 2 份任务 vs 2 线程并发执行）：

```python
import hashlib
import sys
import threading
import time


def pure_python_cpu(n: int) -> int:
    total = 0
    for i in range(n):
        total += (i * i) % 97
    return total


def release_gil_c_cpu(seed: bytes) -> bytes:
    # hashlib.pbkdf2_hmac 在底层 OpenSSL/C 循环期间主动释放 GIL
    return hashlib.pbkdf2_hmac("sha256", seed, b"kosmigen-salt", 120_000)


def bench(fn, args_list):
    # 单线程顺序跑
    t0 = time.perf_counter()
    seq_res = [fn(a) for a in args_list]
    t_seq = time.perf_counter() - t0

    # 多线程并发跑
    par_res = [None] * len(args_list)

    def worker(idx, arg):
        par_res[idx] = fn(arg)

    t1 = time.perf_counter()
    threads = [threading.Thread(target=worker, args=(i, a)) for i, a in enumerate(args_list)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    t_par = time.perf_counter() - t1

    assert seq_res == par_res
    return t_seq, t_par


py_seq, py_par = bench(pure_python_cpu, [600_000, 600_000])
c_seq, c_par = bench(release_gil_c_cpu, [b"task-1", b"task-2"])

print(f"当前 switch interval : {sys.getswitchinterval() * 1000:.1f} ms")
print(f"当前是否启用 GIL     : {sys._is_gil_enabled()}")
print(f"纯 Python CPU  | 单线程: {py_seq * 1000:.1f} ms | 2 线程: {py_par * 1000:.1f} ms | 加速比: {py_seq / py_par:.2f}x")
print(f"C 扩展释放 GIL | 单线程: {c_seq * 1000:.1f} ms | 2 线程: {c_par * 1000:.1f} ms | 加速比: {c_seq / c_par:.2f}x")
```

你会清晰看到：在启用 GIL 的标准构建上，纯 Python 多线程加速比在 `~0.9x - 1.0x` 徘徊（毫无并行收益甚至略慢），而主动释放 GIL 的 `hashlib.pbkdf2_hmac` 轻松跑出接近 `1.7x - 2.0x` 的真多核并行加速比！

---

## 三、自由线程构建（Free-Threading，PEP 703 & PEP 779）

为了在不牺牲单线程性能的前提下彻底摘掉 GIL 这把“历史大锁”，Sam Gross 提出了里程碑式的 **PEP 703（Making the Global Interpreter Lock Optional in CPython）**。经过 Python 3.13 的实验性验证后，**PEP 779** 正式将**自由线程（Free-Threading，常见二进制名为 `python3.14t`）**确立为 **Python 3.14 的官方正式支持构建**（不再是实验特性，单线程额外开销也已压缩到个位数百分比）。

### 1. 摘掉 GIL 后，CPython 如何保证内存不崩溃？四大核心底层改造

直接删掉 GIL 而不做底层重构，解释器几毫秒内就会段错误崩溃。自由线程 CPython 依靠四大核心系统工程创新实现了安全高效的真多线程：

```mermaid
flowchart TB
    FT["Free-Threading CPython (python3.14t)"]
    FT --> BRC["1. 偏向引用计数\nBiased Reference Counting\n归属线程非原子快路径 + 跨线程原子慢路径"]
    FT --> IMM["2. 不朽对象\nImmortal Objects (PEP 683)\nNone/True/小整数/类型对象永不写 refcnt"]
    FT --> LOCK["3. 细粒度对象锁与临界区\nPer-Object PyMutex & Critical Sections\n保护 list/dict/set 内部结构不损坏"]
    FT --> MI["4. 线程安全内存分配器\nmimalloc 替代传统 pymalloc\n线程本地分片无锁分配 + 安全堆遍历 GC"]
```

| 底层核心改造 | 解决什么问题 | 关键实现机理 |
| :--- | :--- | :--- |
| **① 偏向引用计数**<br>（Biased Reference Counting） | 传统多线程每次 `INCREF`/`DECREF` 都用原子指令会严重拖慢单线程与多核吞吐 | 统计表明绝大多数 Python 对象只被创建它的单个线程访问。自由线程对象头记录归属线程 `ob_tid`，将引用计数拆为**本地计数 `ob_ref_local`** 与**共享计数 `ob_ref_shared`**：归属线程访问走极快的**普通非原子加减（快路径）**，仅当其他线程跨线程读写时才走**原子操作（慢路径）**修改共享计数；合并归零时回收。 |
| **② 不朽对象**<br>（PEP 683） | 即使有了偏向引用计数，`None`、`True`、`0`、`int` 类型对象等全局常量仍会被所有线程疯狂共享，引发缓存行争用 | 将全局常驻单例与静态类型对象标记为不朽，`INCREF`/`DECREF` 直接跳过内存写入，彻底消除多核 CPU 的 L1/L2 缓存行乒乓效应（Cache Line Bouncing）。 |
| **③ 每对象细粒度锁与临界区**<br>（Per-Object Locks & Critical Sections） | 多个线程同时向同一个 `list` 执行 `.append()` 或向同一个 `dict` 触发扩容重哈希时，内部指针数组会损坏导致段错误 | 给可变容器对象嵌入轻量级 `PyMutex` 锁，并用 `Py_BEGIN_CRITICAL_SECTION` / `Py_END_CRITICAL_SECTION` 保护单次内置操作；为防死锁，若线程在持有锁期间回调到任意 Python 代码（如自定义 `__hash__`/`__eq__`），运行时会自动挂起外层临界区锁并在返回后重新获取。 |
| **④ `mimalloc` 内存分配器** | 传统 `pymalloc` 依赖 GIL 保护全局 Arena/Pool 链表，并发分配直接内存破坏 | 用微软开源的线程安全分配器 **`mimalloc`** 取代 `pymalloc`。每个线程维护独立的本地堆页（Segment/Page），小对象分配几乎完全无锁；同时 `mimalloc` 支持安全遍历存活堆块，使循环垃圾回收无需依赖传统全局链表即可在短暂 STW（Stop-The-World）同步点安全完成扫描。 |

### 2. 运行期探测、开关控制与 C 扩展自动回退机制

Python 3.13/3.14 提供了清晰的运行时 API 与开关来区分与控制自由线程模式：

- **构建期区分**：`sysconfig.get_config_var("Py_GIL_DISABLED")` 为 `1` 表示当前是自由线程构建（如 `python3.14t`），为 `0` 或 `None` 表示标准带 GIL 构建；
- **运行期探测**：`sys._is_gil_enabled()` 返回当前进程**此刻** GIL 是否处于启用状态；
- **命令行与环境变量控制**（针对自由线程构建）：
  - `python3.14t -X gil=0 app.py` 或 `PYTHON_GIL=0`：禁用 GIL 运行（自由线程构建默认即为 `0`）；
  - `python3.14t -X gil=1 app.py` 或 `PYTHON_GIL=1`：临时强制重新开启 GIL（用于排查并发竞态或兼容旧库）；
- **第三方 C 扩展的自动安全降级**：自由线程构建在 `import` 任何第三方 C 扩展模块时，会检查该模块是否显式声明了 `Py_MOD_GIL_NOT_USED`（通过多阶段初始化槽位 `Py_mod_gil` 或 `PyUnstable_Module_SetGIL`）。如果遇到尚未适配无 GIL 的旧版 C 扩展，CPython 会**在运行时自动重新激活 GIL 并打印 `RuntimeWarning`**，宁可回退并发度，也绝不让旧 C 扩展静默破坏内存！

```python
import sys
import sysconfig


def inspect_gil_runtime() -> dict[str, object]:
    gil_disabled_build = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
    gil_enabled_now = sys._is_gil_enabled()
    return {
        "free_threaded_build": gil_disabled_build,
        "gil_enabled_now": gil_enabled_now,
    }


info = inspect_gil_runtime()
assert isinstance(info["free_threaded_build"], bool)
assert isinstance(info["gil_enabled_now"], bool)
print("当前 GIL 运行时状态:", info)
```

### 3. 致命误区：自由线程 ≠ 你的业务代码自动线程安全！

!!! warning "最容易踩的生产事故：误把解释器内存安全当成业务并发安全"

    自由线程的细粒度对象锁**只保证 CPython 虚拟机和内置容器自身不崩溃（No Segfault）**，**绝不保证你的业务复合逻辑没有竞态条件（Race Condition）**！

    例如最常见的 `counter += 1` 或“先查再插”（Check-Then-Act）：
    1. `counter += 1` 对应至少三条字节码：`LOAD`（读旧值）→ `BINARY_OP (+)`（计算新值）→ `STORE`（写回）。两个线程并发执行时，读到同一个旧值后各自加 1 写回，必然**静默丢失更新**！
    2. `if key not in cache: cache[key] = build()` 涉及先查后写两步操作，在自由线程下两个线程会同时穿透缓存重复构造并互相覆盖。

    **黄金法则**：无论有没有 GIL，只要多个线程共享并修改同一份业务状态，都**必须显式使用 `threading.Lock`、`threading.RLock` 或 `queue.Queue` 等同步原语**，或者改用不可变数据与线程隔离设计。

```python
import threading


def increment_with_lock(threads_count: int, loops: int) -> int:
    counter = 0
    lock = threading.Lock()

    def worker():
        nonlocal counter
        for _ in range(loops):
            with lock:
                counter += 1

    workers = [threading.Thread(target=worker) for _ in range(threads_count)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    return counter


total = increment_with_lock(threads_count=4, loops=5_000)
assert total == 20_000
print("加锁保护后的最终计数:", total)
```

---

## 四、多核并发的另一条路径：并发子解释器（Subinterpreters）

除了摘掉 GIL 让所有线程共享同一个堆（Free-Threading），CPython 还在同一时期打通了另一条极具优雅美感的多核并行路线——**并发子解释器（Subinterpreters）**。

### 1. 从 PEP 554、PEP 684 到 PEP 734（Python 3.14 标准库）

子解释器在 CPython C-API 中其实存在了二十多年，但过去所有子解释器共用同一把全局 GIL，因此无法利用多核：

- **PEP 684（Python 3.12）**：在底层实现了**每解释器独立 GIL（Per-Interpreter GIL）**，将解释器状态（内存分配器、GC、类型缓存、模块字典）彻底隔离进各自的 `PyInterpreterState`；
- **PEP 734（Python 3.14）**：正式将面向 Python 开发者的高层标准库 **`concurrent.interpreters`** 以及 **`concurrent.futures.InterpreterPoolExecutor`** 合入标准库！

### 2. Share-Nothing 隔离模型与实战代码

子解释器的设计哲学介于“共享内存多线程”和“重量级多进程”之间，类似 Erlang Actor / Go CSP / Web Worker：

- **同进程、强隔离**：多个子解释器跑在同一个 OS 进程的不同原生线程中，各自拥有独立的 GIL、独立的 `sys.modules`、独立的全局变量与对象堆——**天然规避了共享可变状态带来的竞态条件**；
- **轻量化启动**：无需操作系统 `fork`/`spawn` 完整新进程，内存占用与创建延迟显著低于 `multiprocessing`；
- **显式安全通信**：跨解释器不能直接丢过去一个可变 `list` 或 `dict`（避免数据竞争），只能传递**可安全共享的不可变值**（通过 `interpreters.is_shareable(obj)` 判定，如 `int`、`float`、`str`、`bytes`、`None`、`bool`、纯可共享元素组成的 `tuple`、`memoryview` 零拷贝缓冲）或借助跨解释器队列 `interpreters.create_queue()` 收发消息。

下面两段代码直接在 **Python 3.14** 标准库中演示底层 `concurrent.interpreters` 消息队列通信，以及高层 `InterpreterPoolExecutor` 真正的多核并行计算：

```python
import concurrent.interpreters as interpreters
import textwrap
from concurrent.futures import InterpreterPoolExecutor

# 1. 探测哪些对象可跨子解释器安全零/低开销共享
assert interpreters.is_shareable(42) is True
assert interpreters.is_shareable("hello") is True
assert interpreters.is_shareable(b"bytes") is True
assert interpreters.is_shareable((1, "a")) is True
assert interpreters.is_shareable([1, 2]) is False       # 可变 list 不可直接共享
assert interpreters.is_shareable({"k": 1}) is False     # 可变 dict 不可直接共享

# 2. 低层 API：创建隔离的子解释器并通过 Queue 传递结果
q = interpreters.create_queue()
interp = interpreters.create()
try:
    interp.prepare_main(out_q=q, limit=100)
    interp.exec(
        textwrap.dedent(
            """
            # 该全局变量仅存在于子解释器内部，绝不污染主解释器命名空间
            local_total = sum(i * i for i in range(limit))
            out_q.put(("subinterpreter_done", local_total))
            """
        )
    )
    tag, value = q.get()
    assert tag == "subinterpreter_done" and value == 328350
finally:
    interp.close()

# 3. 高层 API：InterpreterPoolExecutor 直接跨核并行执行纯 Python 计算
def sum_of_squares(n: int) -> int:
    s = 0
    for i in range(n):
        s += i * i
    return s


with InterpreterPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(sum_of_squares, [5_000, 10_000]))

assert results == [sum_of_squares(5_000), sum_of_squares(10_000)]
print("子解释器队列结果:", (tag, value), "| 池化并行结果:", results)
```

---

## 五、现代 Python 多核并发三维选型指南

站在 Python 3.14 节点上，我们面对 CPU 密集并行任务终于不再只有“硬啃 `multiprocessing`”一条独木桥。如何为真实工程场景选择最合适的并发模型？

| 对比维度 | 传统 `threading`（带 GIL） | 自由线程 `python3.14t`（PEP 703/779） | 并发子解释器 `InterpreterPoolExecutor`（PEP 734） | 多进程 `ProcessPoolExecutor`（`multiprocessing`） |
| :--- | :--- | :--- | :--- | :--- |
| **纯 Python CPU 多核并行** | ❌ 受全局 GIL 限制 | ✅ **真正多核共享内存并行** | ✅ **每解释器独立 GIL 多核并行** | ✅ **OS 级独立进程真多核并行** |
| **启动与内存开销** | 极低（~KB 级线程栈） | 极低（共享进程堆与模块） | **低~中**（单进程内隔离，远轻于多进程） | **高**（完整拷贝/重建解释器进程与模块） |
| **数据共享与通信** | 直接共享内存对象 | 直接共享内存对象（**需开发者自行加锁防竞态**） | Share-Nothing：仅传递可共享不可变值、`Queue` 或 `memoryview` | 跨进程 IPC + `pickle` 序列化（或 `SharedMemory`） |
| **故障与状态隔离** | 弱（全局状态共享） | 弱（需严格审计线程安全） | **强**（独立命名空间、独立全局状态，但同进程崩则全崩） | **最强**（单个 Worker OOM 或 C 扩展段错误不影响主进程） |
| **C 扩展生态兼容性** | 100% 兼容 | 生态快速跟进中（未适配扩展会触发 GIL 自动重开） | 要求扩展支持 PEP 489 多阶段初始化与无全局 C 状态 | **100% 兼容**（最稳妥的兜底方案） |
| **最佳适用场景** | 高并发网络/磁盘 I/O、调用释放 GIL 的 C 扩展 | 超大规模共享只读数据/图计算、低延迟共享缓存多核推理、线程安全现代库 | 隔离型 CPU 任务池、插件沙箱、希望规避 `pickle` 巨额开销又不想写复杂锁代码 | 重度依赖旧 C 扩展、大内存批处理需退出彻底归还 RSS、容错隔离要求极高的任务 |

!!! tip "选型决策口诀"

    - **I/O 密集**：优先 `asyncio`（万级高并发）或 `ThreadPoolExecutor`（兼容同步驱动）；
    - **已有释放 GIL 的原生库（NumPy / Polars / PyO3 / hashlib）**：标准构建下的 `ThreadPoolExecutor` 即可吃满多核；
    - **纯 Python CPU 密集计算**：
      - 需要共享大型内存数据结构且能部署 `python3.14t` → 选 **Free-Threading**（务必做好同步锁设计）；
      - 标准构建 Python 3.14、任务彼此独立且不想引入多进程高昂内存开销 → 选 **`InterpreterPoolExecutor`**；
      - 依赖传统不支持子解释器/无 GIL 的 C 扩展，或需要彻底隔离内存与崩溃风险 → 选 **`ProcessPoolExecutor`**。

---

## 练习与实战

### 练习 1：用 `InterpreterPoolExecutor` 实测多核加速与强命名空间隔离

编写一段基于 Python 3.14 标准库 `concurrent.futures.InterpreterPoolExecutor` 的实验代码：
1. 定义一个顶层模块全局计数器 `MODULE_CALLS = 0` 以及一个纯 Python CPU 密集函数 `count_primes(limit: int) -> int`；
2. 分别使用单线程顺序计算和 `InterpreterPoolExecutor(max_workers=2)` 并行计算两组素数个数，断言结果完全一致并打印耗时与加速比；
3. 再用 `concurrent.interpreters.create()` 验证在子解释器中修改变量 `x = 999` 不会影响主解释器中的 `x = 1`。

??? success "点击查看答案与解析"

    每个子解释器都拥有独立的 `__main__` 命名空间和独立的 GIL，因此在标准 Python 3.14 下无需 `multiprocessing` 就能实现真正的纯 Python 多核加速，且天然免受全局状态污染。

    ```python
    import concurrent.interpreters as interpreters
    import time
    from concurrent.futures import InterpreterPoolExecutor


    def count_primes(limit: int) -> int:
        count = 0
        for n in range(2, limit):
            is_prime = True
            d = 2
            while d * d <= n:
                if n % d == 0:
                    is_prime = False
                    break
                d += 1
            if is_prime:
                count += 1
        return count


    workloads = [60_000, 60_000]

    t0 = time.perf_counter()
    seq = [count_primes(n) for n in workloads]
    t_seq = time.perf_counter() - t0

    t1 = time.perf_counter()
    with InterpreterPoolExecutor(max_workers=2) as pool:
        par = list(pool.map(count_primes, workloads))
    t_par = time.perf_counter() - t1

    assert seq == par
    print(f"素数个数: {par} | 顺序: {t_seq * 1000:.1f} ms | 2 子解释器: {t_par * 1000:.1f} ms | 加速比: {t_seq / t_par:.2f}x")

    # 验证命名空间强隔离
    x = 1
    sub = interpreters.create()
    try:
        sub.exec("x = 999")
    finally:
        sub.close()
    assert x == 1
    print("主解释器变量 x 保持隔离:", x)
    ```

### 练习 2：反汇编揭示为什么 `counter += 1` 即使在自由线程下也不原子

使用 `dis.get_instructions()` 分析函数 `def inc(box): box["n"] += 1` 的字节码序列，列出从读取旧值到写回新值之间的多条独立字节码指令；再用一个包含共享字典的模拟类 `SafeCounter` 演示如何通过 `threading.Lock` 保证多线程并发更新不丢失。

??? success "点击查看答案与解析"

    即便在自由线程构建中，单次 `dict.__getitem__` 和单次 `dict.__setitem__` 各自受对象级 `PyMutex` 保护不会崩溃，但 `box["n"] += 1` 编译为多条离散指令（读取键值 → 执行 `BINARY_OP (+=)` → 写回键值），两条指令之间没有锁覆盖，并发线程会交错读取到旧值导致更新丢失。必须用 `threading.Lock` 把“读-改-写”整个事务包成一个临界区。

    ```python
    import dis
    import threading


    def inc_dict(box: dict[str, int]) -> None:
        box["n"] += 1


    ops = [ins.opname for ins in dis.get_instructions(inc_dict)]
    assert any("SUBSCR" in op for op in ops)
    assert "BINARY_OP" in ops
    assert "STORE_SUBSCR" in ops
    print("box['n'] += 1 拆解出的字节码序列:", ops)


    class SafeCounter:
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._box = {"n": 0}

        def increment(self, times: int) -> None:
            for _ in range(times):
                with self._lock:
                    self._box["n"] += 1

        @property
        def value(self) -> int:
            with self._lock:
                return self._box["n"]


    sc = SafeCounter()
    workers = [threading.Thread(target=sc.increment, args=(2_000,)) for _ in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert sc.value == 8_000
    print("SafeCounter 最终值:", sc.value)
    ```

### 练习 3：构建多子解释器流水线（Worker + Queue 汇总模式）

利用 `concurrent.interpreters.create()` 与 `concurrent.interpreters.create_queue()`，实现一个 2 Worker 的子解释器并行数据清洗管道：
1. 主解释器创建一个输入队列 `in_q` 和一个输出队列 `out_q`，向 `in_q` 投递 4 条原始文本记录和 2 个终止哨兵 `None`；
2. 创建 2 个子解释器，分别在独立线程中通过 `interp.call_in_thread(...)` 或 `threading.Thread` 运行消费循环：从 `in_q` 取出字符串、去除首尾空白并转大写，连同该子解释器的 ID 一起推入 `out_q`；
3. 主解释器收集全部 4 条结果，断言所有字符串清洗正确且成功关闭两个子解释器。

??? success "点击查看答案与解析"

    子解释器之间的 `Queue` 只能安全传递可共享对象（如 `str`、`int`、`tuple`、`None`），非常适合构建无共享可变状态、零竞态条件的生产者-消费者并发管道。

    ```python
    import concurrent.interpreters as interpreters
    import textwrap
    import threading

    in_q = interpreters.create_queue()
    out_q = interpreters.create_queue()

    raw_items = ["  alpha ", " beta  ", "  gamma", "delta  "]
    for item in raw_items:
        in_q.put(item)
    for _ in range(2):
        in_q.put(None)  # 终止哨兵

    worker_code = textwrap.dedent(
        """
        import concurrent.interpreters as interpreters

        my_id = interpreters.get_current().id
        while True:
            item = in_q.get()
            if item is None:
                break
            out_q.put((my_id, item.strip().upper()))
        """
    )

    sub_interpreters = [interpreters.create() for _ in range(2)]
    threads: list[threading.Thread] = []
    try:
        for interp in sub_interpreters:
            interp.prepare_main(in_q=in_q, out_q=out_q)
            th = threading.Thread(target=interp.exec, args=(worker_code,))
            th.start()
            threads.append(th)

        for th in threads:
            th.join()

        results = [out_q.get() for _ in range(len(raw_items))]
    finally:
        for interp in sub_interpreters:
            interp.close()

    cleaned = sorted(text for _, text in results)
    assert cleaned == ["ALPHA", "BETA", "DELTA", "GAMMA"]
    print("子解释器流水线处理结果:", results)
    ```
