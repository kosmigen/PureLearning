# 线程、进程与任务同步

本文记录 Python 中的多线程同步、线程安全队列、多进程启动机制与共享内存，以及 `concurrent.futures` 执行器编排模式。示例基于 Python 3.14（标准库用法适用于 Python 3.12+，3.13/3.14 新增特性与默认行为变化已注明版本）。

## 并发、并行与负载选型

并发程序中，任务的提交顺序、完成顺序和展示顺序是三件不同的事。下面的示例用线程池并发解析一组输入，在允许单项失败的同时按原始下标还原输出顺序：

```python
from concurrent.futures import ThreadPoolExecutor, as_completed


def parse(value: str) -> int:
    return int(value)


rows = ["8", "?", "12"]
answers: list[int | str | None] = [None] * len(rows)

with ThreadPoolExecutor(max_workers=2) as pool:
    future_to_idx = {pool.submit(parse, row): i for i, row in enumerate(rows)}
    for future in as_completed(future_to_idx):
        idx = future_to_idx[future]
        try:
            answers[idx] = future.result()
        except ValueError:
            answers[idx] = "格式错误"

print(answers)
```

输出：

```text
[8, '格式错误', 12]
```

工作线程只返回单项结果，主线程按提交时保存的下标回填列表，失败项不会错位。这里用整数转换演示调度结构；对于如此轻量的计算，直接循环反而更快，只有在替换为阻塞 I/O 或重计算后再评估并发收益。

### 并发与并行的区别

并发与并行描述的是两个不同层面：

- **并发（Concurrency）**是程序结构问题，指在一段时间内同时推进多个生命周期重叠的任务。即使在单核 CPU 上，当线程 A 发起网络读取进入内核等待时，调度器切换到线程 B 处理请求解析，通过重叠等待时间即可同时推进大量请求。
- **并行（Parallelism）**是硬件执行状态，指在同一物理时刻由多个 CPU 核心同时执行多条指令流，例如 4 个核心并行跑纯计算任务，将总耗时缩短为原来的约四分之一。

### I/O 密集型、CPU 密集型与 GIL 边界

在标准 CPython 构建中，**全局解释器锁（GIL, Global Interpreter Lock）**保证同一进程内同一时刻最多只有一个线程执行 Python 字节码。多线程是否有收益，取决于工作负载位于 GIL 的哪一侧：

| 负载类型 | 运行期特征 | CPython GIL 行为 | 常用方案 |
| :--- | :--- | :--- | :--- |
| I/O 密集型 | 大部分时间在等待网络收发、DNS 解析、磁盘读写或 `time.sleep` | 发起阻塞系统调用前自动释放 GIL，返回后再重新获取，多线程可同时在内核等待 | 中低并发用 `ThreadPoolExecutor`，超高并发连接用 `asyncio` |
| C/Rust 原生扩展计算 | `hashlib` 大块摘要、`zlib`/`zstd` 压缩、`numpy` 矩阵运算 | 扩展库进入底层循环前主动释放 GIL（`Py_BEGIN_ALLOW_THREADS`） | `ThreadPoolExecutor` 即可利用多核，无需跨进程拷贝数据 |
| 纯 Python CPU 密集型 | Python 层循环、解析、正则匹配或纯 Python 算法 | 线程持有 GIL 直到切换间隔（默认 `5 ms`，可用 `sys.getswitchinterval()` 查看）才让出，多核退化为交替执行 | `ProcessPoolExecutor`（独立进程与独立 GIL） |

> 自 Python 3.13（PEP 703）与 3.14（PEP 779）起，CPython 提供可选的无 GIL 自由线程构建（如 `python3.14t`）。无 GIL 构建下纯 Python 多线程可以直接并行利用多核，但移除 GIL 只去除了 Python 解释器自身的全局锁，并不会让业务代码自动变成线程安全——原本被粗粒度 GIL 掩盖的数据竞争会更早暴露，锁、队列与不可变设计依然必不可少。

### 任务粒度、上下文切换与序列化成本

并发并不是工作者越多越快，实际加速比受阿姆达尔定律（Amdahl's Law）与物理通信成本限制：

1. **线程创建与切换开销**：每个操作系统线程都有独立调用栈（默认数 MB 虚拟地址空间），内核抢占式上下文切换耗时约 `1 ~ 5 µs` 且会带来 CPU 缓存失效。直接裸建数千个线程容易引发调度颠簸（Thrashing）。
2. **进程启动与 IPC 序列化成本**：创建子进程通常在毫秒至数十毫秒级；父子进程内存隔离，传参和返回值默认需经 `pickle.dumps()`、内核管道传输和 `pickle.loads()`。
3. **任务粒度控制**：如果把“对 100 万个整数求平方”拆成 100 万次单独的跨进程提交，序列化与管道往返耗时可能比单线程慢上百倍。多进程计算应通过**分块批处理（Chunking）**把单次任务粒度拉高到数十毫秒级，或对大块数组使用 `SharedMemory` 共享内存。

## 线程生命周期与状态同步 { #threading }

使用多线程修改共享数据时，需要先划清哪些多步操作必须作为整体执行，再为其加锁。单个容器操作的原子性并不能自动保证跨步骤业务规则的一致性。

### 线程启动、守护线程与线程局部存储

标准库 `threading` 直接封装操作系统原生线程（POSIX `pthread` 或 Windows Thread）：

- **生命周期**：构造 `t = threading.Thread(target=fn, args=(...), name="worker-1")` 时线程尚未创建；调用 `t.start()` 后才派生内核线程开始运行；调用 `t.join(timeout=...)` 等待线程结束。同一个 `Thread` 实例只能调用一次 `start()`。
- **守护线程（`daemon=True`）的退出语义**：Python 进程在**所有非守护线程（`daemon=False`，默认）运行结束**后才会退出。只要还有一个普通子线程停在循环里，主线程跑完后进程也不会终止。标记为 `daemon=True` 的线程用于非关键后台陪跑（如周期心跳或指标采样）：当最后一个非守护线程退出时，解释器会直接强行终止所有守护线程，其 `finally` 块不会运行，未刷盘的文件可能损坏。涉及写文件、写数据库或事务提交的线程不应依赖 `daemon=True`，而应通过 `Event` 或 `Queue.shutdown()` 显式通知退出并 `join()` 回收。
- **线程局部存储（`threading.local()`）**：对外表现为一个共享对象，但在不同线程中读写其属性时底层自动隔离到各线程独立字典中，常用于缓存非线程安全但可按线程复用的资源（例如每个线程各自持有一条 `sqlite3.Connection` 或追踪上下文）。

```python
import threading

tls = threading.local()
observed: dict[str, str] = {}
obs_lock = threading.Lock()


def handle_request(worker_name: str, req_id: str) -> None:
    tls.trace_id = req_id
    with obs_lock:
        observed[worker_name] = tls.trace_id


threads = [
    threading.Thread(target=handle_request, args=(f"t-{i}", f"req-{i:03d}"))
    for i in range(4)
]
for t in threads:
    t.start()
for t in threads:
    t.join()

print(dict(sorted(observed.items())))
```

输出：

```text
{'t-0': 'req-000', 't-1': 'req-001', 't-2': 'req-002', 't-3': 'req-003'}
```

### 竞态条件与互斥锁（`Lock` / `RLock`）

当多个线程同时对同一可变状态执行**读取 -> 计算 -> 写回（Read-Modify-Write）**时，即使源码只有一行 `balance += amount`，在字节码层面也分为读取、加法、写回三步。如果在读取旧值与写回新值之间发生线程切换，后写回的线程就会覆盖前一个线程的增量，造成**更新丢失（Lost Update）**。

下面的示例复现了未加锁账户的更新丢失，并用 `threading.Lock` 修复：

```python
import threading
import time


class UnsafeAccount:
    def __init__(self, balance: int = 0) -> None:
        self.balance = balance

    def deposit(self, amount: int) -> None:
        current = self.balance
        time.sleep(0.0001)  # 放大读写之间的切换窗口
        self.balance = current + amount


class SafeAccount:
    def __init__(self, balance: int = 0) -> None:
        self.balance = balance
        self._lock = threading.Lock()

    def deposit(self, amount: int) -> None:
        with self._lock:
            current = self.balance
            time.sleep(0.0001)
            self.balance = current + amount


unsafe_acc = UnsafeAccount()
safe_acc = SafeAccount()

workers = (
    [threading.Thread(target=unsafe_acc.deposit, args=(10,)) for _ in range(20)]
    + [threading.Thread(target=safe_acc.deposit, args=(10,)) for _ in range(20)]
)
for w in workers:
    w.start()
for w in workers:
    w.join()

print("unsafe < 200:", unsafe_acc.balance < 200)
print("safe balance:", safe_acc.balance)
```

输出：

```text
unsafe < 200: True
safe balance: 200
```

普通互斥锁 `threading.Lock` 不区分持有线程：如果同一个线程已经获取了 `self._lock`，在释放前又嵌套调用了同样请求 `self._lock` 的方法，该线程会当场自我死锁。此时应使用可重入锁 **`threading.RLock`**，它内部维护持有线程 ID 与递归计数，同一线程可多次进入 `with self._rlock:`，退出相同次数后归零释放：

```python
import threading


class Ledger:
    def __init__(self) -> None:
        self._rlock = threading.RLock()
        self.entries: list[int] = []

    def add_entry(self, val: int) -> None:
        with self._rlock:  # 同一线程第 2 次进入，计数加 1
            self.entries.append(val)

    def add_pair(self, a: int, b: int) -> None:
        with self._rlock:  # 第 1 次进入，绑定持有线程
            self.add_entry(a)
            self.add_entry(b)


ledger = Ledger()
ledger.add_pair(1, 2)
print(ledger.entries)
```

输出：

```text
[1, 2]
```

### 协作同步原语：`Event`、`Condition`、`BoundedSemaphore` 与 `Barrier`

除互斥锁外，`threading` 还提供四类用于节奏协调与并发限流的同步原语：

| 同步原语 | 内部状态 | 典型用途 | 注意事项 |
| :--- | :--- | :--- | :--- |
| `Event` | 布尔标志位（初始 `False`） | 主线程向多个工作线程广播启动或停机信号 | 标志为 `True` 时 `wait(timeout)` 立即返回 |
| `Condition` | 一把锁 + 等待队列 | 等待复杂状态谓词成立（如自定义连接池归还） | 不能用 `if` 判断条件；必须用 `while not pred:` 或 `cond.wait_for(pred)` 防止虚假唤醒（Spurious Wakeup） |
| `BoundedSemaphore(N)` | 上限固定为 `N` 的令牌计数器 | 限制最多 `N` 个线程同时访问外部服务或连接池 | 与普通 `Semaphore` 不同，多余调用 `release()` 超过上限时会立即抛出 `ValueError` |
| `Barrier(parties)` | 阶段汇合栅栏 | 压测并发对齐起跑、分阶段计算同步 | 任一线程异常退出时可调用 `barrier.abort()`，其余等待线程立即收到 `BrokenBarrierError` |

```python
import threading
import time

# 1. BoundedSemaphore 拦截多余的 release()
limiter = threading.BoundedSemaphore(2)
try:
    limiter.release()
except ValueError as exc:
    print("over-release:", type(exc).__name__)

# 2. Barrier 对齐起跑 + Condition.wait_for 等待全部完成
start_barrier = threading.Barrier(parties=3, timeout=2.0)
ready_cond = threading.Condition()
completed_workers: list[int] = []


def staged_worker(worker_id: int) -> None:
    start_barrier.wait()
    with limiter:
        time.sleep(0.01)
    with ready_cond:
        completed_workers.append(worker_id)
        ready_cond.notify_all()


workers = [threading.Thread(target=staged_worker, args=(i,)) for i in range(3)]
for w in workers:
    w.start()

with ready_cond:
    all_done = ready_cond.wait_for(lambda: len(completed_workers) == 3, timeout=2.0)

for w in workers:
    w.join()

print("all_done:", all_done, "workers:", sorted(completed_workers))
```

输出：

```text
over-release: ValueError
all_done: True workers: [0, 1, 2]
```

### 死锁成因与预防策略

当线程 1 持有锁 A 并等待锁 B，同时线程 2 持有锁 B 并等待锁 A（例如并发执行 `transfer(a, b)` 与 `transfer(b, a)`），就形成了**循环等待（Circular Wait）**死锁。

处理多锁竞争有两种常用策略：

1. **全局固定加锁顺序（首选）**：加锁前将涉及的对象按稳定唯一的键（例如 `account_id` 或 `id(lock)`）去重并升序排列，始终按“先小后大”顺序获取锁，退出时逆序释放。这样可以彻底打破环形等待条件。
2. **带超时的锁获取**：当锁集合动态变化、无法提前排序时，使用 `lock.acquire(timeout=...)`；若获取失败则释放已持有的锁，短暂退避后重试。

```python
from contextlib import contextmanager
from dataclasses import dataclass, field
import threading


@dataclass
class BankAccount:
    account_id: int
    balance: int
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


@contextmanager
def acquire_ordered(*accounts: BankAccount):
    """按 account_id 去重并升序加锁，消除 AB-BA 死锁，退出时逆序释放。"""
    unique_sorted = sorted(
        {acc.account_id: acc for acc in accounts}.values(),
        key=lambda a: a.account_id,
    )
    acquired: list[threading.Lock] = []
    try:
        for acc in unique_sorted:
            acc.lock.acquire()
            acquired.append(acc.lock)
        yield
    finally:
        for lk in reversed(acquired):
            lk.release()


def safe_transfer(src: BankAccount, dst: BankAccount, amount: int) -> None:
    if src.account_id == dst.account_id:
        return
    with acquire_ordered(src, dst):
        if src.balance >= amount:
            src.balance -= amount
            dst.balance += amount


a1 = BankAccount(account_id=101, balance=1000)
a2 = BankAccount(account_id=202, balance=1000)

threads = (
    [threading.Thread(target=safe_transfer, args=(a1, a2, 5)) for _ in range(100)]
    + [threading.Thread(target=safe_transfer, args=(a2, a1, 3)) for _ in range(100)]
)
for t in threads:
    t.start()
for t in threads:
    t.join()

print("a1:", a1.balance, "a2:", a2.balance, "total:", a1.balance + a2.balance)
```

输出：

```text
a1: 800 a2: 1200 total: 2000
```

## 线程安全队列与背压控制

比起手工操作共享列表与条件变量，线程间传递任务优先使用标准库 `queue`。它内部已封装互斥锁与条件变量，所有 `put()` 与 `get()` 调用都是线程安全的。

### 三种标准队列语义

- **`queue.Queue(maxsize=0)`**：先进先出（FIFO）队列，适合常规任务流水线。
- **`queue.PriorityQueue(maxsize=0)`**：基于 `heapq` 最小堆的优先级队列，较小的值先出队。封装任务对象时，建议使用 `@dataclass(order=True)` 添加自增序号 `seq` 打破同优先级平局，并将业务负载标为 `field(compare=False)`，避免比较不可排序的 `dict` 时抛出 `TypeError`。
- **`queue.LifoQueue(maxsize=0)`**：后进先出栈（LIFO），适合优先复用最近归还的连接对象或深度优先遍历。

```python
from dataclasses import dataclass, field
import queue


@dataclass(order=True)
class PrioritizedJob:
    priority: int
    seq: int
    payload: dict[str, object] = field(compare=False)


pq: queue.PriorityQueue[PrioritizedJob] = queue.PriorityQueue()
pq.put(PrioritizedJob(priority=10, seq=1, payload={"task": "low"}))
pq.put(PrioritizedJob(priority=1, seq=2, payload={"task": "urgent-a"}))
pq.put(PrioritizedJob(priority=1, seq=3, payload={"task": "urgent-b"}))

order = [pq.get_nowait().payload["task"] for _ in range(3)]
print(order)
```

输出：

```text
['urgent-a', 'urgent-b', 'low']
```

### 有界队列与内存背压

默认的 `queue.Queue()`（`maxsize=0`）容量无上限。当上游生产速度持续快于下游消费速度（例如日志采集快于数据库落盘）时，未消费对象会不断堆积直至耗尽内存并触发系统 OOM。

传入正整数上限 `queue.Queue(maxsize=N)` 即可在单机内形成**背压（Backpressure）**：队列达到上限 `N` 后，上游的 `put()` 会自动阻塞（或配合 `timeout` 抛出 `queue.Full` 走降级丢弃逻辑），把队列内存占用限制在 `O(N)` 范围内。消费者每处理完一项后在 `finally` 中调用 `q.task_done()`，主线程便可调用 `q.join()` 精确等待所有已入队且在途的任务处理完毕。

### 多生产者多消费者的有序退出

当存在 `P` 个生产者和 `C` 个阻塞在 `q.get()` 的消费者时，常见退出方式有两种：

1. **哨兵对象模式（兼容 Python 3.12 及更早版本）**：等所有生产者 `join()` 完成后，向队列投递 `C` 个哨兵对象 `_STOP = object()`。当消费者数量会动态伸缩时，维护准确的哨兵个数容易出错。
2. **`Queue.shutdown(immediate=False)` 与 `queue.ShutDown`（Python 3.13+ 新增）**：
   - 调用 `q.shutdown()`（默认 `immediate=False`）后，后续 `q.put()` 会立即抛出 `queue.ShutDown` 拒绝新数据；消费者继续正常取完队列中已有的存量项，队列排空后所有等待和后续调用 `q.get()` 的消费者统一收到 `queue.ShutDown` 退出循环。
   - 传入 `q.shutdown(immediate=True)` 则立即丢弃未消费项并唤醒所有阻塞在 `put()` 和 `get()` 的线程抛出 `ShutDown`，适合紧急中止。

```python
import queue
import threading

bounded_q: queue.Queue[int] = queue.Queue(maxsize=4)
results: list[int] = []
res_lock = threading.Lock()


def producer(start: int, count: int) -> None:
    for val in range(start, start + count):
        bounded_q.put(val)


def consumer() -> None:
    while True:
        try:
            item = bounded_q.get()
        except queue.ShutDown:
            break
        try:
            with res_lock:
                results.append(item * 2)
        finally:
            bounded_q.task_done()


producers = [threading.Thread(target=producer, args=(i * 10, 5)) for i in range(3)]
consumers = [threading.Thread(target=consumer) for _ in range(2)]

for t in producers + consumers:
    t.start()
for p in producers:
    p.join()

bounded_q.shutdown()
bounded_q.join()
for c in consumers:
    c.join()

print("count:", len(results))
print("sample:", sorted(results)[:6])
```

输出：

```text
count: 15
sample: [0, 2, 4, 6, 8, 20]
```

## 多进程启动机制与跨进程通信 { #multiprocessing }

多进程通过独立的操作系统进程绕开单进程 GIL 限制，但各子进程拥有独立虚拟地址空间。编写跨平台多进程代码时，应关注启动方式、参数可序列化性以及主入口保护。

### 三种启动方式：`spawn`、`forkserver` 与 `fork`

不同操作系统和 Python 版本下的进程启动机制存在明显差异：

| 启动方式 | 创建机制 | 平台默认（Python 3.14） | 速度与内存特征 | 线程安全性与使用约束 |
| :--- | :--- | :--- | :--- | :--- |
| `spawn` | 启动全新的 Python 解释器进程，重新导入主模块并反序列化目标函数与参数 | Windows 与 macOS 默认 | 启动较慢，内存干净隔离 | 线程安全；目标函数和参数必须可 `pickle`，且必须有 `if __name__ == "__main__":` |
| `forkserver` | 首次使用时启动一个干净的单线程服务进程，后续工作进程由它派生 | **Python 3.14 起成为 Linux 默认**（替代旧默认的 `fork`） | 隔离干净，后续派生速度优于 `spawn` | 线程安全；同样要求参数可 `pickle` 且具备 `if __name__ == "__main__":` |
| `fork` | 直接调用 `os.fork()`，按写时复制（Copy-on-Write）克隆父进程地址空间 | Python 3.13 及以前 Linux 默认；3.14 起不再默认 | 启动极快，可共享只读内存页 | 父进程存在后台线程时极易死锁，不推荐在多线程程序中启用 |

**为什么多线程进程调用 `fork` 会死锁**：按 POSIX 规范，多线程父进程调用 `os.fork()` 时，内核会复制此刻的全部内存页，但子进程中**只保留发起 `fork()` 的那一个线程**，其他线程在子进程里直接消失。如果 `fork()` 发生的瞬间，父进程中的另一条线程（例如日志、gRPC、OpenSSL 或连接池线程）正好持有了 C 层 `malloc` 或 `logging` 的互斥锁，子进程继承到的这把锁就永远停在已锁定状态，且再也没有拥有者线程能释放它。只要子进程随后写日志或分配内存申请同一把锁，就会永久挂起。这也是 macOS 自 Python 3.8 改用 `spawn`，而 Python 3.14（`gh-84559`）在 Linux 上将默认方式切换为 `forkserver` 的根本原因。

**为什么必须写 `if __name__ == "__main__":`**：在 `spawn` 和 `forkserver` 模式下，子进程会重新导入主脚本以定位目标函数（导入时该模块的 `__name__` 为 `"__mp_main__"` 而非 `"__main__"`）。如果将 `Process().start()` 直接写在模块顶层而不加主入口保护，子进程导入时会再次尝试启动新进程，触发递归派生（CPython 引导检查会抛出 `RuntimeError: An attempt has been made to start a new process before the current process has finished its bootstrapping phase`）。

在可复用库代码中，不要调用 `multiprocessing.set_start_method()` 修改全局设置，应允许调用方传入 `mp_context`，并在测试中显式使用 `multiprocessing.get_context("spawn")` 验证顶层函数可导入、参数可序列化。

### 管道与跨进程队列（`Pipe` / `Queue`）

因为父子进程内存隔离，子进程修改全局变量不会反映到父进程。常规对象通信主要有两种通道：

- **`ctx.Pipe(duplex=True)`**：基于操作系统管道或 UNIX 域套接字的点对点连接 `(conn1, conn2)`，仅适合两个进程直接通信，开销较低。
- **`ctx.Queue(maxsize=N)`**：在管道之上叠加跨进程锁与后台喂料线程（Feeder Thread），支持多生产者进程与多消费者进程安全并发读写。

使用跨进程 `Queue` 时，**应先从结果队列把数据取完，再调用 `proc.join()`**。如果子进程往队列里放入了较大对象而父进程未取走，子进程的后台喂料线程可能阻塞在管道写入上，父进程先 `join()` 就会陷入互相等待。

```python
import multiprocessing as mp


def ipc_square_worker(in_q: mp.Queue, out_q: mp.Queue) -> None:
    while True:
        item = in_q.get()
        if item is None:
            break
        out_q.put((item, item * item))


if __name__ == "__main__":
    ctx = mp.get_context("spawn")
    task_q = ctx.Queue(maxsize=8)
    result_q = ctx.Queue()

    proc = ctx.Process(target=ipc_square_worker, args=(task_q, result_q))
    proc.start()

    for n in (3, 7, 11):
        task_q.put(n)
    task_q.put(None)

    collected = dict(result_q.get(timeout=5.0) for _ in range(3))
    proc.join(timeout=5.0)

    print("exitcode:", proc.exitcode, "collected:", collected)
```

输出：

```text
exitcode: 0 collected: {3: 9, 7: 49, 11: 121}
```

### 零拷贝共享内存（`SharedMemory`）

处理数百 MB 的数值矩阵或图像缓冲区时，直接通过 `Queue` 或 `ProcessPoolExecutor.map` 传参会反复触发 `pickle` 拷贝，抵消多核收益。标准库 `multiprocessing.shared_memory.SharedMemory` 封装了操作系统共享内存（POSIX `shm_open` + `mmap` / Windows 命名文件映射）：父进程创建共享内存后，只需向子进程传递很短的名称 `shm.name`，各子进程即可通过 `memoryview`、`array` 或 `numpy.ndarray(..., buffer=shm.buf)` 直接原地读写同一物理内存页。

共享内存的生命周期独立于单个进程，必须遵守以下释放规则：

1. 使用 `shm.buf` 派生的任何 `memoryview` 视图（如 `shm.buf.cast("q")`），在关闭前必须先调用 `.release()` 解除引用，否则 `shm.close()` 会抛出 `BufferError`。
2. **所有打开过该内存块的进程**（包括父进程和每个子进程）退出前都必须调用 `shm.close()` 解除映射。
3. **创建者进程**还必须在 `finally` 中调用且仅调用一次 `shm.unlink()` 通知内核销毁共享段，避免在 Linux `/dev/shm` 下残留内存泄漏（也可以借助 `multiprocessing.managers.SharedMemoryManager` 上下文管理器统一托管）。

```python
import multiprocessing as mp
from multiprocessing.shared_memory import SharedMemory


def scale_slice_inplace(shm_name: str, start: int, end: int, factor: int) -> None:
    existing_shm = SharedMemory(name=shm_name)
    try:
        int_view = existing_shm.buf.cast("q")  # int64 视图（每元素 8 字节）
        try:
            # 各子进程修改互不重叠的 [start, end) 切片，无需跨进程加锁
            for idx in range(start, end):
                int_view[idx] *= factor
        finally:
            int_view.release()
    finally:
        existing_shm.close()


if __name__ == "__main__":
    ctx = mp.get_context("spawn")
    count = 8
    shm = SharedMemory(create=True, size=count * 8)
    try:
        init_view = shm.buf.cast("q")
        for i in range(count):
            init_view[i] = i
        init_view.release()

        p1 = ctx.Process(target=scale_slice_inplace, args=(shm.name, 0, 4, 10))
        p2 = ctx.Process(target=scale_slice_inplace, args=(shm.name, 4, 8, 10))
        p1.start()
        p2.start()
        p1.join(timeout=5.0)
        p2.join(timeout=5.0)

        res_view = shm.buf.cast("q")
        final_values = list(res_view)
        res_view.release()
        print(final_values)
    finally:
        shm.close()
        shm.unlink()
```

输出：

```text
[0, 10, 20, 30, 40, 50, 60, 70]
```

## 执行器池与 Future 编排 { #concurrentfutures }

日常开发中较少直接手工管理 `Thread` 或 `Process` 列表，更常用 `concurrent.futures` 提供的统一执行器接口：

- **`ThreadPoolExecutor`**：适合 I/O 密集或释放 GIL 的扩展任务；
- **`ProcessPoolExecutor`**：适合纯 Python CPU 密集型任务；
- **`InterpreterPoolExecutor`**（Python 3.14 新增，PEP 734）：在单进程内利用多个子解释器（各具独立 GIL）执行可共享或可序列化数据的并行任务，启动成本介于线程与进程之间。

### `ThreadPoolExecutor` 与 `ProcessPoolExecutor` 编排模式

用 `with ...PoolExecutor(max_workers=...) as pool:` 管理执行器，退出 `with` 块时会自动调用 `pool.shutdown(wait=True)` 等待池内任务结束并回收工作线程或进程。四种核心调度方式对比如下：

| 调度方式 | 结果交付顺序 | 异常处理方式 | 适用场景 |
| :--- | :--- | :--- | :--- |
| `pool.submit(fn, *args)` | 立即返回 `Future` 对象 | 异常暂存在 `Future` 内，调用 `fut.result()` 时重新抛出 | 异构任务编排、绑定回调或单独取消 |
| `pool.map(fn, iterable, chunksize=1)` | 惰性按输入顺序产出结果 | 迭代到出错项时原样抛出异常 | 同构批量转换（`ProcessPoolExecutor` 面对大量小任务时应调大 `chunksize` 摊薄 IPC 成本） |
| `as_completed(fs, timeout=...)` | 按完成先后顺序产出 `Future` | 循环中对每个 `fut.result()` 单独 `try/except` 隔离错误 | 响应耗时差异大的并发请求，避免队头阻塞 |
| `wait(fs, return_when=...)` | 返回 `(done, not_done)` 二元组 | 支持 `ALL_COMPLETED`、`FIRST_COMPLETED` 和 `FIRST_EXCEPTION` | 竞速请求、批次截止时间控制、首个失败即尝试止损 |

```python
from concurrent.futures import (
    FIRST_EXCEPTION,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
import multiprocessing as mp
import time


def io_fetch_task(url_id: int, delay: float) -> tuple[int, str]:
    time.sleep(delay)
    if url_id == 99:
        raise ConnectionError(f"upstream {url_id} unreachable")
    return url_id, f"payload-{url_id}"


def cpu_count_primes(limit: int) -> int:
    count = 0
    for num in range(2, limit):
        if all(num % d != 0 for d in range(2, int(num**0.5) + 1)):
            count += 1
    return count


if __name__ == "__main__":
    # 1. ThreadPoolExecutor + as_completed：按完成顺序消费并隔离单项异常
    completion_order: list[int] = []
    errors: dict[int, str] = {}
    specs = [(1, 0.06), (2, 0.01), (99, 0.02)]

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="io-worker") as tpool:
        fut_to_id = {tpool.submit(io_fetch_task, uid, d): uid for uid, d in specs}
        for fut in as_completed(fut_to_id, timeout=2.0):
            uid = fut_to_id[fut]
            try:
                _, _data = fut.result()
                completion_order.append(uid)
            except ConnectionError as exc:
                errors[uid] = str(exc)

    print("completion_order:", completion_order)
    print("errors:", errors)

    # 2. wait(FIRST_EXCEPTION) + 取消仍在排队的任务
    with ThreadPoolExecutor(max_workers=1) as single_pool:
        f_fail = single_pool.submit(io_fetch_task, 99, 0.005)
        f_running = single_pool.submit(io_fetch_task, 3, 0.05)
        f_queued = single_pool.submit(io_fetch_task, 4, 0.05)
        done, _not_done = wait([f_fail, f_running, f_queued], return_when=FIRST_EXCEPTION)
        print("failed_in_done:", f_fail in done, "queued_cancelled:", f_queued.cancel())

    # 3. ProcessPoolExecutor + chunksize 并行计算
    ctx = mp.get_context("spawn")
    with ProcessPoolExecutor(max_workers=2, mp_context=ctx) as ppool:
        prime_counts = list(ppool.map(cpu_count_primes, [100, 500, 1000, 2000], chunksize=2))
    print("prime_counts:", prime_counts)
```

输出：

```text
completion_order: [2, 1]
errors: {99: 'upstream 99 unreachable'}
failed_in_done: True queued_cancelled: True
prime_counts: [25, 95, 168, 303]
```

### `Future.cancel()` 的边界

`fut.cancel()` 只能取消仍在执行器队列中等待、尚未被工作线程或进程领走执行的任务（返回 `True`）。一旦任务已经进入运行态（`fut.running()` 为 `True`），外部无法安全强杀正在持锁执行的线程函数，`fut.cancel()` 会返回 `False`。如果需要中途停止运行中的任务，应向工作函数传入 `threading.Event`，由任务在循环检查点主动退出。

## 习题

??? question "习题 1：使用 `RLock` 修复库存扣减的竞态条件并支持批量预占"

    下面的库存类存在“检查后再操作（Check-Then-Act）”竞态，并发调用时会导致库存超卖为负数：

    ```python
    class BrokenInventory:
        def __init__(self, stock: int) -> None:
            self.stock = stock

        def reserve(self, qty: int) -> bool:
            if self.stock >= qty:
                self.stock -= qty
                return True
            return False
    ```

    请实现线程安全的 `SafeInventory`：
    1. `reserve(qty: int) -> bool`：库存充足时原子扣减并返回 `True`，不足时返回 `False`；
    2. `reserve_bundle(quantities: list[int]) -> bool`：要么列表中的所有数量全部扣减，要么总库存不足时一件不扣，且内部复用 `reserve()` 不发生自死锁；
    3. 用 30 个并发线程对初始库存 `100` 各抢购 `10` 件，验证成功次数为 `10` 且最终库存为 `0`。

    ??? note "参考解答"

        使用 `threading.RLock` 保护临界区，使 `reserve_bundle()` 持有锁期间可以安全嵌套调用同样请求该锁的 `reserve()`，同时阻止其他线程插队：

        ```python
        import threading
        import time


        class SafeInventory:
            def __init__(self, stock: int) -> None:
                self.stock = stock
                self._lock = threading.RLock()

            def reserve(self, qty: int) -> bool:
                if qty <= 0:
                    raise ValueError("qty must be positive")
                with self._lock:
                    if self.stock >= qty:
                        time.sleep(0.0002)
                        self.stock -= qty
                        return True
                    return False

            def reserve_bundle(self, quantities: list[int]) -> bool:
                with self._lock:
                    if self.stock < sum(quantities):
                        return False
                    for q in quantities:
                        self.reserve(q)
                    return True


        inv = SafeInventory(stock=100)
        outcomes: list[bool] = []
        out_lock = threading.Lock()


        def buyer() -> None:
            ok = inv.reserve(10)
            with out_lock:
                outcomes.append(ok)


        buyers = [threading.Thread(target=buyer) for _ in range(30)]
        for b in buyers:
            b.start()
        for b in buyers:
            b.join()

        print("ok:", outcomes.count(True), "fail:", outcomes.count(False), "stock:", inv.stock)

        inv2 = SafeInventory(stock=25)
        print("bundle 1:", inv2.reserve_bundle([10, 20]), "stock:", inv2.stock)
        print("bundle 2:", inv2.reserve_bundle([10, 15]), "stock:", inv2.stock)
        ```

        输出：

        ```text
        ok: 10 fail: 20 stock: 0
        bundle 1: False stock: 25
        bundle 2: True stock: 0
        ```

??? question "习题 2：使用有界队列与 `Queue.shutdown()` 实现带背压的数据聚合流水线"

    基于 Python 3.13+ 的 `queue.Queue(maxsize=3)` 与 `shutdown()`，编写 `run_pipeline(raw_batches: list[list[int]], num_workers: int = 3) -> dict[str, int]`：

    1. 为每个输入批次启动一个生产者线程，将整数逐条放入容量为 `3` 的有界队列；
    2. 启动 `num_workers` 个消费者线程，忽略负数，累加非负数的个数和平方和，并在捕获 `queue.ShutDown` 时退出；
    3. 所有生产者结束后调用 `q.shutdown()` 与 `q.join()`，最终返回 `{"valid_count": ..., "square_sum": ...}`。

    ??? note "参考解答"

        消费者线程先在局部变量中累计，退出前再加锁合并到全局统计，减少锁竞争；`q.shutdown()` 会在队列排空后统一向所有消费者抛出 `queue.ShutDown`：

        ```python
        import queue
        import threading


        def run_pipeline(raw_batches: list[list[int]], num_workers: int = 3) -> dict[str, int]:
            q: queue.Queue[int] = queue.Queue(maxsize=3)
            stats_lock = threading.Lock()
            valid_count = 0
            square_sum = 0

            def produce(batch: list[int]) -> None:
                for item in batch:
                    q.put(item)

            def consume() -> None:
                nonlocal valid_count, square_sum
                local_cnt = 0
                local_sum = 0
                while True:
                    try:
                        val = q.get()
                    except queue.ShutDown:
                        break
                    try:
                        if val >= 0:
                            local_cnt += 1
                            local_sum += val * val
                    finally:
                        q.task_done()
                with stats_lock:
                    valid_count += local_cnt
                    square_sum += local_sum

            producers = [threading.Thread(target=produce, args=(b,)) for b in raw_batches]
            workers = [threading.Thread(target=consume) for _ in range(num_workers)]

            for t in producers + workers:
                t.start()
            for p in producers:
                p.join()

            q.shutdown()
            q.join()
            for w in workers:
                w.join()

            return {"valid_count": valid_count, "square_sum": square_sum}


        batches = [[1, -2, 3, 4], [5, -9, 6], [7, 8, -1, 10]]
        print(run_pipeline(batches, num_workers=3))
        ```

        输出：

        ```text
        {'valid_count': 8, 'square_sum': 300}
        ```

??? question "习题 3：结合 `ProcessPoolExecutor` 与 `SharedMemory` 实现并行字节频次统计"

    给定一段字节串 `data: bytes`（每字节取值 `0 ~ 255`），结合 `SharedMemory` 与 `ProcessPoolExecutor` 实现并行字节频次统计：

    1. 顶层函数 `partial_byte_histogram(shm_name: str, start: int, end: int) -> list[int]`：子进程挂载共享内存，统计 `[start, end)` 区间内各字节出现次数并返回长度为 `256` 的列表；
    2. 调度函数 `parallel_histogram(data: bytes, workers: int = 2) -> list[int]`：写入共享内存，将索引区间切分提交给 `ProcessPoolExecutor(mp_context=mp.get_context("spawn"))`，汇总结果并在 `finally` 中调用 `close()` 与 `unlink()`。

    ??? note "参考解答"

        大块输入只读共享，子进程只传轻量字符串名称与切片坐标，仅返回 256 个整数的局部计数结果，避免大块数据反复序列化，也不需要跨进程锁：

        ```python
        from concurrent.futures import ProcessPoolExecutor
        import multiprocessing as mp
        from multiprocessing.shared_memory import SharedMemory


        def partial_byte_histogram(shm_name: str, start: int, end: int) -> list[int]:
            shm = SharedMemory(name=shm_name)
            try:
                counts = [0] * 256
                buf = shm.buf
                for idx in range(start, end):
                    counts[buf[idx]] += 1
                return counts
            finally:
                shm.close()


        def parallel_histogram(data: bytes, workers: int = 2) -> list[int]:
            if not data:
                return [0] * 256
            n = len(data)
            shm = SharedMemory(create=True, size=n)
            try:
                shm.buf[:n] = data
                step = (n + workers - 1) // workers
                ranges = [(i, min(i + step, n)) for i in range(0, n, step)]

                total = [0] * 256
                ctx = mp.get_context("spawn")
                with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
                    futures = [
                        pool.submit(partial_byte_histogram, shm.name, s, e)
                        for s, e in ranges
                    ]
                    for fut in futures:
                        part = fut.result(timeout=5.0)
                        for byte_val, count in enumerate(part):
                            total[byte_val] += count
                return total
            finally:
                shm.close()
                shm.unlink()


        if __name__ == "__main__":
            sample = b"python_314_shared_memory!" * 500
            hist = parallel_histogram(sample, workers=2)
            print("total:", sum(hist), "p:", hist[ord("p")], "!:", hist[ord("!")])
        ```

        输出：

        ```text
        total: 12500 p: 500 !: 500
        ```

## 参考资料

- [Python 官方文档：`threading` — 基于线程的并行](https://docs.python.org/3/library/threading.html)
- [Python 官方文档：`queue` — 同步队列类](https://docs.python.org/3/library/queue.html)
- [Python 官方文档：`multiprocessing` — 基于进程的并行](https://docs.python.org/3/library/multiprocessing.html)
- [Python 官方文档：`multiprocessing.shared_memory` — 跨进程共享内存](https://docs.python.org/3/library/multiprocessing.shared_memory.html)
- [Python 官方文档：`concurrent.futures` — 启动并行任务](https://docs.python.org/3/library/concurrent.futures.html)
- [PEP 703 — Making the Global Interpreter Lock Optional in CPython](https://peps.python.org/pep-0703/)（与 [PEP 779](https://peps.python.org/pep-0779/)）
