# GIL、自由线程与子解释器

本文梳理 CPython 全局解释器锁（GIL）的设计权衡与切换机制、多线程在 I/O 与计算负载下的表现差异、Python 3.13/3.14 自由线程构建（PEP 703 / PEP 779）的底层改造与运行期控制、Python 3.14 并发子解释器（PEP 684 / PEP 734）的隔离模型，以及不同并发执行方式的工程取舍。示例基于 Python 3.14（GIL 与多线程机制适用于 Python 3.12+）。

## 有 GIL 时，两次加一为什么仍可能只加了一次

启用 GIL 的解释器会限制同一时刻执行 Python 字节码的线程数量，但业务上的一次更新往往包含读取、计算、写回多个步骤，线程可以在步骤之间被切出。

用 `threading.Barrier` 让两个线程都先完成读取，再放行写回，可以稳定复现这一现象：

```python
from threading import Barrier, Thread

value = 0
ready = Barrier(2)


def update() -> None:
    global value
    old = value
    ready.wait()
    value = old + 1


threads = [Thread(target=update) for _ in range(2)]
for t in threads:
    t.start()
for t in threads:
    t.join()
print(value)
```

输出：

```text
1
```

两个线程都读到了 `0`，再各自写回 `1`，导致其中一次增量丢失。要确保结果稳定为 `2`，应当移除用于制造交错的屏障，并用同一把 `threading.Lock` 保护整段“读-改-写”操作。注意不要把 `ready.wait()` 放进锁内部，否则先拿到锁的线程会一直等待永远拿不到锁的第二个线程，直接造成死锁。

这个实验表明：GIL 只保护解释器内部状态，不能替代业务层的复合操作同步。即使某条语句在单台机器上连续执行多次没有出错，也不意味着语言规范保证了它的原子性。

## GIL 的作用范围与调度机制 { #gil_1 }

### 全局互斥锁与释放边界

在启用 GIL 的标准 CPython 构建中，GIL 是解释器进程内的一把全局互斥锁：**同一时刻只允许一个操作系统线程执行 Python 字节码**。

```mermaid
flowchart LR
    T1["线程 1（CPU 密集）"] -- "持有 GIL 执行时间片" --> GIL{"Global Interpreter Lock"}
    T2["线程 2（CPU 密集）"] -. "等待获取 GIL" .-> GIL
    T3["线程 3（I/O 或 C 扩展）"] -- "系统调用 / Py_BEGIN_ALLOW_THREADS 释放 GIL" --> OS["操作系统内核 / 原生计算"]
```

很多开发者误以为“存在 GIL 就意味着 Python 多线程完全无法并行”。实际上，只要线程跨越到主动释放 GIL 的 C 层边界，多个线程就会在多核 CPU 上真正并行执行：

- **阻塞式 I/O 操作**：网络 Socket 收发、磁盘文件读写、`time.sleep()`、数据库驱动的网络等待，进入操作系统调用前 CPython 会释放 GIL，返回后再重新竞争。
- **主动释放 GIL 的原生扩展**：标准库中的 `hashlib`（大块数据哈希）、`zlib` / `bz2` / `lzma` 压缩、`sqlite3` 查询，以及第三方 `NumPy`、`SciPy`、`Polars`、`OpenCV` 和使用 `py.detach()` 的 Rust PyO3 扩展，进入纯原生计算循环前都会通过 `Py_BEGIN_ALLOW_THREADS` 宏（或对应的运行期接口）释放 GIL。

### 引入 GIL 的历史权衡

GIL 是 1990 年代单核 CPU 环境下基于工程现实做出的权衡：

1. **保护非原子引用计数（`ob_refcnt`）**：CPython 执行字节码时会高频触发 `Py_INCREF` 与 `Py_DECREF`。如果没有锁保护，多线程并发增减同一对象的引用计数会引发数据竞争，造成内存泄漏，或者使引用计数提前归零引发悬垂指针与段错误（Use-After-Free）。
2. **保障单线程性能**：如果对每一次引用计数操作都使用 CPU 原子指令（如 x86 `LOCK XADD`）并对所有容器加细粒度锁，单线程性能会大幅下降。1999 年 Greg Stein 提出的早期 Free-Threading 补丁就因单线程性能退化严重而未被合入。
3. **降低 C 扩展开发门槛**：大量早期 C/C++ 扩展默认假设“持有 GIL 时模块全局状态不会被并发访问”，这一约定大幅降低了早期科学计算与系统绑定生态的维护成本。

### 基于时间片的抢占切换

早期 CPython 按“每执行 100 条字节码尝试释放一次 GIL”调度线程，但不同字节码的耗时差异很大，调度并不公平。从 Python 3.2 开始，CPython 改为**基于固定时间片（默认 `5 ms`）的协作式抢占机制**：

- 当其他线程等待 GIL 超过 `sys.getswitchinterval()`（默认 `0.005` 秒）时，会向解释器设置 `DROP_GIL` 请求标志；
- 当前持有 GIL 的线程在字节码主循环的安全点（例如循环回跳 `JUMP_BACKWARD`、函数调用入口）检查 `eval_breaker` 标志，看到请求后主动释放 GIL 并通知等待线程接管；
- 可以通过 `sys.getswitchinterval()` 查看当前阈值，通过 `sys.setswitchinterval(seconds)` 调整。通常不建议将其调得过小，否则线程上下文切换与锁竞争开销会明显上升。

## I/O 与计算任务的多线程对比 { #gil_2 }

在带 GIL 的构建中，如果用多个线程并行执行纯 Python CPU 密集循环，不仅通常无法加速，还往往比单线程串行更慢，主要原因有两点：

1. **护航效应与锁抖动（Convoy Effect & Lock Thrashing）**：多个 CPU 密集线程被操作系统调度到不同物理核心上运行，但每 5 ms 就要在底层互斥量与条件变量上争抢同一把 GIL，产生大量内核态上下文切换与 CPU 缓存行迁移。
2. **I/O 线程饥饿**：若 CPU 密集线程与网络 I/O 线程混跑在同一进程中，刚从 `epoll`/`kqueue` 唤醒的 I/O 线程必须排在 CPU 线程之后竞争 GIL，直接拉长服务的尾延迟（P99）。

下面的对比脚本在固定输入与工作量下，分别测量单线程与 2 线程执行**纯 Python 算术循环**和**释放 GIL 的 `hashlib.pbkdf2_hmac` 哈希计算**的耗时：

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
    # hashlib.pbkdf2_hmac 在底层 OpenSSL/C 循环期间释放 GIL
    return hashlib.pbkdf2_hmac("sha256", seed, b"kosmigen-salt", 120_000)


def bench(fn, args_list: list) -> tuple[float, float]:
    t0 = time.perf_counter()
    seq_res = [fn(a) for a in args_list]
    t_seq = time.perf_counter() - t0

    par_res = [None] * len(args_list)

    def worker(idx: int, arg) -> None:
        par_res[idx] = fn(arg)

    t1 = time.perf_counter()
    threads = [
        threading.Thread(target=worker, args=(i, a))
        for i, a in enumerate(args_list)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    t_par = time.perf_counter() - t1

    if seq_res != par_res:
        raise RuntimeError("并发结果与串行结果不一致")
    return t_seq, t_par


py_seq, py_par = bench(pure_python_cpu, [600_000, 600_000])
c_seq, c_par = bench(release_gil_c_cpu, [b"task-1", b"task-2"])

print(f"switch interval : {sys.getswitchinterval() * 1000:.1f} ms")
print(f"GIL enabled     : {sys._is_gil_enabled()}")
print(f"纯 Python CPU   | 单线程: {py_seq * 1000:.1f} ms | 2 线程: {py_par * 1000:.1f} ms | 加速比: {py_seq / py_par:.2f}x")
print(f"C 扩展释放 GIL  | 单线程: {c_seq * 1000:.1f} ms | 2 线程: {c_par * 1000:.1f} ms | 加速比: {c_seq / c_par:.2f}x")
```

在标准带 GIL 的多核机器上运行，典型现象是：纯 Python CPU 任务的 2 线程加速比接近或低于 `1.0x`，而释放 GIL 的 `hashlib.pbkdf2_hmac` 接近 `1.8x ~ 2.0x`。做性能对比时应记录解释器构建版本与 CPU 核心数，并多次重复测量。

## 自由线程构建与运行期控制 { #free-threadingpep-703-pep-779 }

PEP 703 在 Python 3.13 引入了实验性的无 GIL 自由线程构建（`python3.13t`），PEP 779 则在 Python 3.14 将自由线程提升为官方支持状态（仍作为独立的构建变体发布，例如 `python3.14t`）。

### 自由线程的四项核心底层改造

直接移除 GIL 而不改造底层内存与对象管理，多线程解释器会立即发生内存破坏。自由线程 CPython 通过四项底层改造实现安全的多线程执行：

```mermaid
flowchart TB
    FT["Free-Threading CPython (python3.14t)"]
    FT --> BRC["1. 偏向引用计数（Biased Reference Counting）"]
    FT --> IMM["2. 不朽对象（Immortal Objects, PEP 683）"]
    FT --> LOCK["3. 每对象细粒度锁与临界区（PyMutex & Critical Sections）"]
    FT --> MI["4. 线程安全内存分配器（mimalloc）"]
```

| 底层核心改造 | 解决的问题 | 关键实现机理 |
| :--- | :--- | :--- |
| 偏向引用计数（Biased Reference Counting） | 若所有 `INCREF`/`DECREF` 都用原子指令，单线程与多核吞吐会明显下降 | 多数对象仅由创建它的线程访问。对象头记录归属线程 `ob_tid`，引用计数拆为本地计数 `ob_ref_local` 与共享计数 `ob_ref_shared`：归属线程走普通非原子加减（快路径），跨线程访问走原子操作（慢路径）修改共享计数，合并归零时回收 |
| 不朽对象（PEP 683） | `None`、`True`、小整数、`int` 类型对象等全局常量会被所有线程高频共享，造成缓存行争用 | 将全局常驻单例与静态类型对象标记为不朽，`INCREF`/`DECREF` 跳过计数写入，降低多核 L1/L2 缓存行乒乓效应（Cache Line Bouncing） |
| 每对象细粒度锁与临界区（Per-Object Locks & Critical Sections） | 多线程并发向同一 `list` 执行 `.append()` 或向同一 `dict` 触发扩容重哈希时，内部指针数组会损坏 | 给可变容器嵌入轻量 `PyMutex`，用 `Py_BEGIN_CRITICAL_SECTION` / `Py_END_CRITICAL_SECTION` 保护单次内置操作；若持锁期间回调任意 Python 代码（如自定义 `__hash__`/`__eq__`），运行时自动挂起外层临界区锁并在返回后重新获取，防止死锁 |
| `mimalloc` 内存分配器 | 传统 `pymalloc` 依赖 GIL 保护全局 Arena/Pool 链表，并发分配会破坏堆结构 | 以线程安全的 `mimalloc` 取代 `pymalloc`，每线程维护本地堆页（Segment/Page），小对象分配基本无锁；同时支持安全遍历存活堆块，在短暂 STW（Stop-The-World）同步点完成循环垃圾回收 |

### 运行期探测、启动开关与 C 扩展自动回退

“解释器是否采用自由线程构建”与“当前进程此刻是否关闭了 GIL”是两个独立的问题。Python 3.13/3.14 提供了明确的探测接口与控制方式：

- **构建期区分**：`sysconfig.get_config_var("Py_GIL_DISABLED")` 为 `1` 表示当前是自由线程构建（如 `python3.14t`），为 `0` 或 `None` 表示标准带 GIL 构建。
- **运行期探测**：`sys._is_gil_enabled()` 返回当前进程此刻是否启用了 GIL。
- **启动开关**（仅针对自由线程构建）：
  - `python3.14t -X gil=0 app.py` 或 `PYTHON_GIL=0`：关闭 GIL 运行（自由线程构建默认行为）；
  - `python3.14t -X gil=1 app.py` 或 `PYTHON_GIL=1`：临时重新开启 GIL，便于排查并发竞态或兼容旧扩展。
- **未适配 C 扩展的自动回退**：自由线程构建在 `import` 第三方 C 扩展时，会检查该模块是否显式声明了 `Py_MOD_GIL_NOT_USED`（通过多阶段初始化槽位 `Py_mod_gil` 或 `PyUnstable_Module_SetGIL`）。如果导入未适配无 GIL 的旧版 C 扩展，CPython 会在运行期自动重新激活 GIL 并发出 `RuntimeWarning`，以牺牲并发度为代价避免旧扩展破坏内存。

```python
import sys
import sysconfig


def inspect_gil_runtime() -> dict[str, bool]:
    return {
        "free_threaded_build": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
        "gil_enabled_now": sys._is_gil_enabled(),
    }


print("当前 GIL 运行时状态:", inspect_gil_runtime())
```

在标准 Python 3.14 构建下的输出：

```text
当前 GIL 运行时状态: {'free_threaded_build': False, 'gil_enabled_now': True}
```

### 解释器内存安全不等于业务线程安全

> 自由线程的细粒度对象锁只保证 CPython 虚拟机与内置容器自身不会因并发写入而段错误崩溃，不保证业务复合逻辑没有竞态条件。

例如两类常见并发逻辑在自由线程下依然会出现数据错乱：

1. `counter += 1` 至少由读取旧值、执行加法、写回新值三条独立字节码组成，两个线程交错执行必然丢失更新；
2. `if key not in cache: cache[key] = build()` 属于“先查再写”（Check-Then-Act），多线程会同时穿过判断重复构造并互相覆盖。

无论是否启用 GIL，只要多个线程共享并修改同一份可变业务状态，就必须使用 `threading.Lock`、`threading.RLock`、`queue.Queue` 等同步原语，或者改用不可变数据与线程隔离设计：

```python
import threading


def increment_with_lock(threads_count: int, loops: int) -> int:
    counter = 0
    lock = threading.Lock()

    def worker() -> None:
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


print("加锁保护后的最终计数:", increment_with_lock(threads_count=4, loops=5_000))
```

输出：

```text
加锁保护后的最终计数: 20000
```

## 并发子解释器的隔离模型 { #subinterpreters }

### 从 PEP 554、PEP 684 到 PEP 734

子解释器在 CPython C-API 中早已存在，但早期所有子解释器共用同一把全局 GIL，无法利用多核：

- **PEP 684（Python 3.12）**：实现了**每解释器独立 GIL（Per-Interpreter GIL）**，将内存分配器、垃圾回收器、类型缓存和模块状态彻底隔离进各自的 `PyInterpreterState`。
- **PEP 734（Python 3.14）**：将面向 Python 代码的 **`concurrent.interpreters`** 模块和 **`concurrent.futures.InterpreterPoolExecutor`** 合入标准库（源自 PEP 554 提案）。

### Share-Nothing 隔离与跨解释器通信

子解释器介于“共享内存多线程”和“多进程”之间，采用 Share-Nothing 隔离模型：

- **同进程、强状态隔离**：多个子解释器运行在同一 OS 进程的不同原生线程中，各自拥有独立的 GIL、独立的 `sys.modules`、独立的全局变量与对象堆，默认避免了共享可变状态带来的竞态。
- **启动与内存开销低于多进程**：无需 `fork`/`spawn` 完整操作系统进程，创建延迟与内存占用明显低于 `multiprocessing`。
- **受控的数据传递**：不能直接把可变的 `list` 或 `dict` 引用传给另一个子解释器；跨解释器只能传递可安全共享的对象（由 `interpreters.is_shareable(obj)` 判定，包括 `int`、`float`、`str`、`bytes`、`None`、`bool`、全部元素可共享的 `tuple`、`memoryview`），或者借助 `interpreters.create_queue()` 收发消息。任务跨越解释器传递自定义对象或未适配多阶段初始化的 C 扩展时，需要考虑序列化与扩展兼容性。

下面用 Python 3.14 标准库演示可共享性检测、底层 `concurrent.interpreters` 队列通信以及高层 `InterpreterPoolExecutor` 并行计算：

```python
import concurrent.interpreters as interpreters
import textwrap
from concurrent.futures import InterpreterPoolExecutor


def sum_of_squares(n: int) -> int:
    total = 0
    for i in range(n):
        total += i * i
    return total


if __name__ == "__main__":
    # 1. 检查对象是否可跨子解释器直接共享
    samples = [42, "hello", b"bytes", (1, "a"), [1, 2], {"k": 1}]
    for obj in samples:
        print(f"{obj!r:<12} -> shareable={interpreters.is_shareable(obj)}")

    # 2. 低层 API：创建隔离的子解释器并通过队列传回结果
    q = interpreters.create_queue()
    interp = interpreters.create()
    try:
        interp.prepare_main(out_q=q, limit=100)
        interp.exec(
            textwrap.dedent(
                """
                local_total = sum(i * i for i in range(limit))
                out_q.put(("subinterpreter_done", local_total))
                """
            )
        )
        print("子解释器队列结果:", q.get())
    finally:
        interp.close()

    # 3. 高层 API：使用 InterpreterPoolExecutor 并行执行纯 Python 计算
    with InterpreterPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(sum_of_squares, [5_000, 10_000]))
    print("池化并行结果:", results)
```

输出：

```text
42           -> shareable=True
'hello'      -> shareable=True
b'bytes'     -> shareable=True
(1, 'a')     -> shareable=True
[1, 2]       -> shareable=False
{'k': 1}     -> shareable=False
子解释器队列结果: ('subinterpreter_done', 328350)
池化并行结果: [41654167500, 333283335000]
```

## 选择并发执行方式 { #python }

在 Python 3.14 中，面对不同并发需求可以从四个模型中权衡：

| 对比维度 | 传统 `threading`（带 GIL） | 自由线程 `python3.14t`（PEP 703/779） | 子解释器 `InterpreterPoolExecutor`（PEP 734） | 多进程 `ProcessPoolExecutor` |
| :--- | :--- | :--- | :--- | :--- |
| 纯 Python 多核并行 | 不支持（受全局 GIL 限制） | 支持（共享内存真并行） | 支持（每解释器独立 GIL 并行） | 支持（独立 OS 进程并行） |
| 启动与内存开销 | 极低（线程栈为 KB 级） | 极低（共享进程堆与模块） | 低至中等（同进程内独立状态） | 高（独立解释器进程与模块加载） |
| 数据共享与通信 | 直接共享内存对象 | 直接共享内存对象（需自行加锁同步） | Share-Nothing：可共享不可变值、`Queue` 或 `memoryview` | 跨进程 IPC + `pickle` 或 `SharedMemory` |
| 故障与状态隔离 | 弱（全局状态共享） | 弱（需审计所有共享状态线程安全） | 强状态隔离（但同进程崩溃仍互相影响） | 最强（单个 Worker OOM 或段错误不影响主进程） |
| C 扩展兼容性 | 与标准构建一致 | 需扩展适配无 GIL，否则回退开启 GIL | 要求扩展支持 PEP 489 多阶段初始化且无不安全全局 C 状态 | 最稳妥（各进程独立运行） |
| 典型适用场景 | 网络/磁盘 I/O、调用释放 GIL 的原生库 | 共享大型只读数据结构、低延迟共享内存计算 | 彼此独立的 CPU 任务池、隔离执行环境、减少 `pickle` 成本 | 依赖旧 C 扩展、需进程退出归还 RSS、容错隔离要求高 |

工程实践中的一般决策顺序：

- **I/O 密集型任务**：高并发网络 I/O 优先 `asyncio`，依赖同步驱动时使用 `ThreadPoolExecutor`。
- **核心计算已由释放 GIL 的原生库承担**（如 NumPy、Polars、`hashlib`、PyO3 扩展）：标准构建下的 `ThreadPoolExecutor` 即可利用多核。
- **纯 Python CPU 密集型任务**：
  - 需要多线程直接共享大型内存结构且依赖生态已适配无 GIL 时，评估自由线程构建（`python3.14t`），同时落实显式锁设计；
  - 使用标准 Python 3.14 构建、任务相互独立且希望降低多进程内存与序列化成本时，评估 `InterpreterPoolExecutor`；
  - 重度依赖不支持子解释器或无 GIL 的 C 扩展，或需要进程级崩溃与内存回收隔离时，继续使用 `ProcessPoolExecutor`。

## 习题

??? question "习题 1：用 `InterpreterPoolExecutor` 实测纯 Python 多核计算与命名空间隔离"

    基于 Python 3.14 标准库编写一段脚本完成两项验证：

    1. 编写一个纯 Python 素数计数函数 `count_primes(limit: int) -> int`，分别对比单线程顺序执行与 `InterpreterPoolExecutor(max_workers=2)` 并行计算 `[60_000, 60_000]` 的结果与耗时；
    2. 使用 `concurrent.interpreters.create()` 在子解释器中执行 `x = 999`，确认不会修改主解释器中的全局变量 `x = 1`。

    ??? note "参考解答"

        每个子解释器拥有独立的 `__main__` 命名空间和独立的 GIL，可以在不启动新操作系统的子进程前提下并行执行纯 Python 计算，并保持全局状态隔离：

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


        if __name__ == "__main__":
            workloads = [60_000, 60_000]

            t0 = time.perf_counter()
            seq = [count_primes(n) for n in workloads]
            t_seq = time.perf_counter() - t0

            t1 = time.perf_counter()
            with InterpreterPoolExecutor(max_workers=2) as pool:
                par = list(pool.map(count_primes, workloads))
            t_par = time.perf_counter() - t1

            print(
                f"素数个数: {par} | 结果一致: {seq == par} | "
                f"顺序: {t_seq * 1000:.1f} ms | 2 子解释器: {t_par * 1000:.1f} ms | "
                f"加速比: {t_seq / t_par:.2f}x"
            )

            x = 1
            sub = interpreters.create()
            try:
                sub.exec("x = 999")
            finally:
                sub.close()
            print("主解释器变量 x:", x)
        ```

        说明：在双核及以上机器的 Python 3.14 标准构建下，`par` 与 `seq` 均为 `[6057, 6057]`，子解释器池耗时通常明显低于顺序执行，且主解释器中的 `x` 始终为 `1`。

??? question "习题 2：通过字节码反汇编说明 `box['n'] += 1` 为何需要显式锁"

    使用 `dis.get_instructions()` 查看函数 `def inc_dict(box): box["n"] += 1` 生成的字节码序列，指出其中“读取—计算—写回”分别对应哪些指令；再编写一个带 `threading.Lock` 保护的 `SafeCounter` 类，用 4 个线程各累加 2,000 次验证最终计数准确。

    ??? note "参考解答"

        即便在自由线程构建中，单次字典读取与单次字典写入各自受内部对象锁保护而不会崩溃，但 `box["n"] += 1` 编译为多条离散字节码（Python 3.14 中为 `BINARY_OP([])` 取键值、`BINARY_OP(+=)` 计算新值、`STORE_SUBSCR` 写回键值）。指令之间没有跨指令锁覆盖，多线程交错执行会导致更新丢失，需要用 `threading.Lock` 将整个读-改-写包成临界区：

        ```python
        import dis
        import threading


        def inc_dict(box: dict[str, int]) -> None:
            box["n"] += 1


        ops = [
            f"{ins.opname}({ins.argrepr})" if ins.argrepr else ins.opname
            for ins in dis.get_instructions(inc_dict)
        ]
        print("字节码序列:", ops)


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


        counter = SafeCounter()
        workers = [threading.Thread(target=counter.increment, args=(2_000,)) for _ in range(4)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        print("SafeCounter 最终值:", counter.value)
        ```

        在 Python 3.14.2 下的输出：

        ```text
        字节码序列: ['RESUME', 'LOAD_FAST_BORROW(box)', "LOAD_CONST('n')", 'COPY', 'COPY', 'BINARY_OP([])', 'LOAD_SMALL_INT', 'BINARY_OP(+=)', 'SWAP', 'SWAP', 'STORE_SUBSCR', 'LOAD_CONST(None)', 'RETURN_VALUE']
        SafeCounter 最终值: 8000
        ```

??? question "习题 3：构建 2-Worker 子解释器文本清洗流水线"

    利用 `concurrent.interpreters.create()` 与 `concurrent.interpreters.create_queue()` 实现一个 2-Worker 并行文本清洗管道：

    1. 主解释器创建输入队列 `in_q` 和输出队列 `out_q`，写入 4 条带首尾空格的小写字符串以及 2 个终止哨兵 `None`；
    2. 创建 2 个子解释器，分别在独立线程中运行消费循环：从 `in_q` 取出文本、去除空白并转为大写，连同当前子解释器 ID 一起放入 `out_q`；
    3. 主解释器汇总 4 条结果并确保在 `finally` 中关闭全部子解释器。

    ??? note "参考解答"

        通过队列只传递不可变对象（`str`、`int`、`tuple`、`None`），即可在无共享可变状态的前提下完成并发汇总：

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
            in_q.put(None)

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

        print("清洗后排序结果:", sorted(text for _, text in results))
        ```

        输出：

        ```text
        清洗后排序结果: ['ALPHA', 'BETA', 'DELTA', 'GAMMA']
        ```

## 参考资料

- [Python 官方文档：Free-threading HOWTO（Python 自由线程指南）](https://docs.python.org/3/howto/free-threading-python.html)
- [Python 官方文档：`concurrent.interpreters` — 同一进程内的多解释器](https://docs.python.org/3/library/concurrent.interpreters.html)
- [PEP 703 — Making the Global Interpreter Lock Optional in CPython](https://peps.python.org/pep-0703/)
- [PEP 779 — Criteria for supported status for free-threaded Python](https://peps.python.org/pep-0779/)
- [PEP 684 — A Per-Interpreter GIL](https://peps.python.org/pep-0684/)
- [PEP 734 — Multiple Interpreters in the Stdlib](https://peps.python.org/pep-0734/)
