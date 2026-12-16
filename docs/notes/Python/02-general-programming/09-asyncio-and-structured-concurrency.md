# asyncio 与结构化并发

本文记录 Python 异步编程的核心运行机制与并发编排模式，涵盖单线程事件循环、`Coroutine` / `Task` / `Future` 区分、`TaskGroup` 与 `except*` 结构化并发、取消传播与 `asyncio.timeout()`、信号量限流、有界异步队列、`ContextVar` 上下文隔离以及 `asyncio.to_thread()` 阻塞桥接。示例基于 Python 3.14（`TaskGroup` 与 `asyncio.timeout()` 需要 Python 3.11+，`asyncio.Queue.shutdown()` 需要 Python 3.13+）。

## 事件循环与协作式并发模型

协程只有在遇到挂起的 `await` 让出控制权时，事件循环才会调度同一线程中的其他任务；`TaskGroup` 则把一组相关任务的生命周期限定在同一代码块内。下面的示例用 `asyncio.Event` 固定执行时序，观察一个子任务报错时其余任务如何联动清理：

```python
import asyncio


async def main() -> None:
    ready = asyncio.Event()

    async def wait_forever() -> None:
        try:
            ready.set()
            await asyncio.Event().wait()
        finally:
            print("清理等待任务")

    async def fail_fast() -> None:
        await ready.wait()
        raise ValueError("输入无效")

    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(wait_forever())
            group.create_task(fail_fast())
    except* ValueError as errors:
        print("收到异常数量:", len(errors.exceptions))


asyncio.run(main())
```

输出：

```text
清理等待任务
收到异常数量: 1
```

`fail_fast()` 抛出普通异常后，任务组立即请求取消 `wait_forever()`，等待其 `finally` 块执行完毕，最后才在外层抛出 `ExceptionGroup`。若直接调用 `wait_forever()` 却既不 `await` 也不交给任务调度，只会得到一个尚未启动的协程对象。

### 单线程事件循环与协作式让出

使用 `asyncio` 需要先明确其单线程协作式调度模型：

1. **单线程执行 Python 字节码**：除非显式调用 `asyncio.to_thread()` 或 `loop.run_in_executor()`，否则无论同时存在几十个还是数万个 `Task`，它们都在同一个操作系统线程里交替运行。
2. **协作式切换**：普通协程在遇到未完成的 `await` 挂起时交出控制权。如果被 `await` 的对象已经完成，当前协程可能直接继续往下运行而不会切换。需要跨 `await` 挂起点维护共享状态一致性时，仍需使用 `asyncio.Lock` 或队列；若进程内还有其他工作线程访问同一数据，则需按线程安全规则同步。
3. **事件循环的每一轮调度（Tick）**：
   - 依次执行 `Ready` 队列中的就绪回调，推动对应 `Task` 运行到下一个挂起的 `await`；
   - 计算距离最近一个定时器（如 `asyncio.sleep` 或超时截止线）的剩余时间；
   - 调用底层 I/O 多路复用器 `selector.select(timeout)` 等待非阻塞 Socket 就绪，将就绪对应的 `Future` 标记为完成，从而把等待它的 `Task` 放回下一轮 `Ready` 队列。

### `Coroutine`、`Task` 与 `Future` 的区别

异步代码中的许多误区，源于混淆“调用 `async def` 函数”和“将其并发调度”：

| 对象类型 | 创建方式 | 角色与状态 | 并发行为要点 |
| :--- | :--- | :--- | :--- |
| `Coroutine`（协程对象） | 直接调用 `coro = fetch()` | 尚未执行的惰性状态机；若从未被 `await`，垃圾回收时会报 `RuntimeWarning: coroutine was never awaited` | 连续写 `await fetch(1); await fetch(2)` 是纯串行执行，第二个协程要等第一个跑完才启动 |
| `Task`（任务） | `asyncio.create_task(coro)` 或 `tg.create_task(coro)` | `Future` 的子类，协程的调度包装器；创建后即加入事件循环就绪队列 | 真正实现单线程并发的执行单元，支持 `.cancel()`、`.done()` 与 `.result()` |
| `Future`（期物） | `loop.create_future()`（主要由框架或底层库使用） | 表示未来填充结果的占位槽位，不含协程代码，通过 `.set_result()` / `.set_exception()` 唤醒等待方 | 连接回调式 I/O、定时器、线程池与上层 `await` 语法的桥梁 |

下面的示例对比了直接连续 `await` 协程（串行）与包装成 `Task`（并发）的耗时差异：

```python
import asyncio
import time


async def simulated_rpc(name: str, delay: float) -> str:
    await asyncio.sleep(delay)
    return f"ok:{name}"


async def demo_concurrency() -> None:
    # 1. 直接调用 async def 只返回协程对象
    coro = simulated_rpc("lazy", 0.01)
    print("iscoroutine:", asyncio.iscoroutine(coro), "result:", await coro)

    # 2. 连续直接 await 两个协程：严格串行（约 0.08s）
    t0 = time.perf_counter()
    r1 = await simulated_rpc("serial-1", 0.04)
    r2 = await simulated_rpc("serial-2", 0.04)
    serial_cost = time.perf_counter() - t0

    # 3. 包装为 Task 后立刻挂入事件循环：真正并发（约 0.04s）
    t1 = time.perf_counter()
    task_a = asyncio.create_task(simulated_rpc("conc-1", 0.04))
    task_b = asyncio.create_task(simulated_rpc("conc-2", 0.04))
    c1, c2 = await task_a, await task_b
    concurrent_cost = time.perf_counter() - t1

    print("Task is Future:", isinstance(task_a, asyncio.Future))
    print("serial:", (r1, r2), "concurrent:", (c1, c2))
    print("concurrent faster:", concurrent_cost < serial_cost * 0.8)


asyncio.run(demo_concurrency())
```

输出：

```text
iscoroutine: True result: ok:lazy
Task is Future: True
serial: ('ok:serial-1', 'ok:serial-2') concurrent: ('ok:conc-1', 'ok:conc-2')
concurrent faster: True
```

### `asyncio.run()` 生命周期与阻塞事件循环

`asyncio.run(main())` 是运行顶层异步入口的标准方式，内部依次完成：创建新事件循环并绑定当前线程 -> 将 `main()` 封装为主 `Task` 运行 -> 取消并回收退出时的残留任务 -> 调用 `loop.shutdown_asyncgens()` 关闭未结束的异步生成器 -> 调用 `loop.shutdown_default_executor()` 关闭默认线程池 -> 关闭事件循环。如果需要在多次同步调用间复用同一个事件循环，可使用 Python 3.11+ 提供的 `with asyncio.Runner() as runner: runner.run(...)`。

异步服务中最常见的稳定性故障，是在 `async def` 协程内直接调用同步阻塞函数（例如 `time.sleep()`、同步 `requests.get()` 或耗时数百毫秒的大文本解析）。由于事件循环运行在单线程上，同步阻塞调用不会通过 `await` 让出控制权，整个线程会被挂住，导致同进程内其余全部连接的读写、心跳与超时定时器一起停摆。

下面的心跳探针量化了 `time.sleep(0.06)` 与 `await asyncio.sleep(0.06)` 对事件循环延迟的影响：

```python
import asyncio
import time


async def measure_loop_lag(use_blocking_sleep: bool) -> float:
    max_lag_ms = 0.0
    stop = False

    async def heartbeat() -> None:
        nonlocal max_lag_ms
        interval = 0.01
        while not stop:
            expected = time.perf_counter() + interval
            await asyncio.sleep(interval)
            lag_ms = max(0.0, (time.perf_counter() - expected) * 1000)
            max_lag_ms = max(max_lag_ms, lag_ms)

    monitor = asyncio.create_task(heartbeat())
    await asyncio.sleep(0.015)

    if use_blocking_sleep:
        time.sleep(0.06)  # 直接阻塞事件循环线程
    else:
        await asyncio.sleep(0.06)  # 让出控制权，心跳协程正常调度

    await asyncio.sleep(0.015)
    stop = True
    await monitor
    return max_lag_ms


bad_lag = asyncio.run(measure_loop_lag(use_blocking_sleep=True))
good_lag = asyncio.run(measure_loop_lag(use_blocking_sleep=False))
print("blocking lag >= 40ms:", bad_lag >= 40.0)
print("async lag < 25ms:", good_lag < 25.0)
```

输出：

```text
blocking lag >= 40ms: True
async lag < 25ms: True
```

排查线上慢回调时，可启用 `asyncio.run(main(), debug=True)`（或设置环境变量 `PYTHONASYNCIODEBUG=1`），并通过 `asyncio.get_running_loop().slow_callback_duration = 0.05` 调整告警阈值（默认 `0.1` 秒）。当单步同步占用超过阈值时，日志会直接输出耗时任务的文件名与行号。

## 结构化并发与 `TaskGroup`

需要把多个子任务作为一个整体管理时，优先使用 `asyncio.TaskGroup`。如果业务允许单项失败而不影响其他任务，应在子任务内部明确捕获并转换允许降级的异常。

### 散装 `create_task()` 与 `asyncio.gather()` 的隐患

在 `TaskGroup` 引入之前，常见写法是直接调用 `asyncio.create_task()` 或 `asyncio.gather()`，两者在复杂异常路径下都有明显缺陷：

1. **未保留强引用的后台任务被 GC 提前销毁**：事件循环内部对运行中的 `Task` **只保存弱引用**。如果直接写 `asyncio.create_task(send_audit_log())` 而不保存返回值，垃圾回收触发时正在等待 I/O 的任务可能中途被销毁，未捕获的异常也只会在析构时打印 `Task exception was never retrieved`。确需创建脱离当前作用域的独立后台任务时，必须用集合保存强引用并在完成回调中自动移除：

```python
import asyncio

background_tasks: set[asyncio.Task[str]] = set()


async def send_audit_log() -> str:
    await asyncio.sleep(0.01)
    return "logged"


async def spawn_tracked_task() -> None:
    task = asyncio.create_task(send_audit_log())
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    print("tracked while running:", task in background_tasks)
    result = await task
    print("result:", result, "remaining:", len(background_tasks))


asyncio.run(spawn_tracked_task())
```

输出：

```text
tracked while running: True
result: logged remaining: 0
```

2. **`asyncio.gather()` 在部分失败时泄漏孤儿任务**：默认 `return_exceptions=False` 时，只要第一个任务抛出异常，`gather()` 会立刻向外抛出该异常，但**其余仍在运行的子任务不会被取消**。如果外层 `async with db.transaction():` 因异常已关闭连接或回滚事务，这些残留的孤儿任务继续操作资源就会引发连环错误。而开启 `return_exceptions=True` 虽然能等所有任务结束，但即使关键校验已失败也要等待最慢任务跑完，且返回值中混合了正常结果和 `Exception` 实例。

### `asyncio.TaskGroup` 的作用域约束

Python 3.11（PEP 654）引入了结构化并发原语 `asyncio.TaskGroup`，核心原则是**子任务的生命周期不能超出创建它的 `async with` 块**。

```mermaid
sequenceDiagram
    participant Caller as "调用方 (async with TaskGroup)"
    participant T1 as "子任务 1 (10ms 抛错)"
    participant T2 as "子任务 2 (5s 慢 I/O)"

    Caller->>T1: tg.create_task(fail_fast())
    Caller->>T2: tg.create_task(slow_io())
    T1-->>Caller: 抛出 ValueError
    Note over Caller: TaskGroup 捕获异常并向其余子任务发取消请求
    Caller->>T2: T2.cancel()（注入 CancelledError）
    T2->>T2: 执行 finally 清理句柄与状态
    T2-->>Caller: 清理完成退出
    Note over Caller: 全部子任务均已终结后离开块，抛出 ExceptionGroup
```

`async with asyncio.TaskGroup() as tg:` 提供三项明确保证：

1. **退出块前自动汇合**：离开 `async with` 作用域前，隐式等待通过 `tg.create_task()` 创建的所有子任务（包括子任务中继续追加到 `tg` 的任务）全部结束。
2. **任一任务失败时联动取消兄弟任务**：只要组内任意任务抛出非 `CancelledError` 的未捕获异常，任务组立即对组内其余未完成任务调用 `.cancel()`。
3. **等待清理完成后统一汇总异常**：等待所有被取消的任务跑完 `finally` 块后，才把期间发生的未捕获异常打包为 `ExceptionGroup` 抛出。

### 使用 `except*` 分类处理 `ExceptionGroup`

并发执行时，多个子任务可能在同一轮调度中抛出不同类型的异常（例如一个抛 `ValueError`，另一个抛 `ConnectionError`）。Python 3.11+ 配套的 `except*` 语法可以按类型拆分处理 `ExceptionGroup`，且多个匹配的 `except*` 分支会自上而下依次执行：

```python
import asyncio

cleaned_flags: list[str] = []


async def fetch_profile(uid: int) -> dict[str, object]:
    await asyncio.sleep(0.01)
    if uid < 0:
        raise ValueError(f"invalid uid={uid}")
    return {"uid": uid, "role": "member"}


async def fetch_quota(service: str, *, simulate_down: bool = False) -> int:
    try:
        await asyncio.sleep(0.05)
        if simulate_down:
            raise ConnectionError(f"{service} connection reset")
        return 100
    finally:
        cleaned_flags.append(f"cleaned:{service}")


async def run_structured_demo() -> None:
    val_errors: list[str] = []
    net_errors: list[str] = []

    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(fetch_profile(-1))
            t_slow = tg.create_task(fetch_quota("billing"))
    except* ValueError as eg:
        val_errors.extend(str(e) for e in eg.exceptions)
    except* ConnectionError as eg:
        net_errors.extend(str(e) for e in eg.exceptions)

    print("slow cancelled:", t_slow.cancelled())
    print("val_errors:", val_errors, "net_errors:", net_errors)
    print("cleaned:", cleaned_flags)


asyncio.run(run_structured_demo())
```

输出：

```text
slow cancelled: True
val_errors: ['invalid uid=-1'] net_errors: []
cleaned: ['cleaned:billing']
```

## 取消传播与超时控制

`asyncio` 中的取消操作不会粗暴终止栈帧，而是在协程下一次可取消的等待点注入异常。正确处理清理和超时边界，是编写可靠异步程序的关键。

### `CancelledError` 传播与 `BaseException` 继承

调用 `task.cancel()` 时，事件循环会在该协程当前挂起的 `await` 处向内注入 `asyncio.CancelledError`，使调用栈逐层展开并执行 `finally` 和 `async with` 的 `__aexit__`。

自 Python 3.8 起，`asyncio.CancelledError` 的基类从 `Exception` 调整为 `BaseException`（与 `KeyboardInterrupt`、`SystemExit` 同级）。原因在于业务代码里普遍存在 `try: await call_api() except Exception: retry()` 之类的兜底重试逻辑；若 `CancelledError` 继承自 `Exception`，外层超时或 `TaskGroup` 发出的取消信号就会被误当作普通业务异常吞掉，导致任务无法停止。

### 清理规则与 `asyncio.shield()`

编写响应取消的协程应遵守两条规则：

1. **资源释放直接用 `try ... finally` 或 `async with`**：不需要专门 `except asyncio.CancelledError:`；`finally` 块中允许执行简短的异步关闭（如 `await conn.aclose()`），完成后 `CancelledError` 自动继续向上传播。
2. **显式捕获 `CancelledError` 后必须重新抛出**：如果为了打点或业务回滚捕获了 `asyncio.CancelledError`，处理后必须使用裸 `raise` 继续抛出。吞掉它并返回普通值会破坏 Python 3.11+ 中 `asyncio.timeout()` 与结构化取消的记账机制（`task.cancelling()` 计数失衡）。

当某一步关键操作（例如已收到支付扣款响应后必须完成的本地订单落库）不能因外层客户端断连而中断时，可以使用 **`asyncio.shield()`** 保护内部任务。外层取消时，`shield()` 会立即向外层抛出 `CancelledError`，同时阻止取消信号传入内部 `Task` 让其继续运行到底。由于事件循环仅对独立 `Task` 保持弱引用，调用方应显式持有内部 `Task` 的强引用。

```python
import asyncio


async def demo_shield_commit() -> None:
    committed = False

    async def critical_db_commit() -> str:
        nonlocal committed
        await asyncio.sleep(0.04)
        committed = True
        return "COMMITTED"

    inner_commit = asyncio.create_task(critical_db_commit())

    async def request_handler() -> str:
        return await asyncio.shield(inner_commit)

    outer_req = asyncio.create_task(request_handler())
    await asyncio.sleep(0.01)
    outer_req.cancel()

    try:
        await outer_req
        outer_cancelled = False
    except asyncio.CancelledError:
        outer_cancelled = True

    result = await inner_commit
    print("outer_cancelled:", outer_cancelled, "inner_result:", result, "committed:", committed)


asyncio.run(demo_shield_commit())
```

输出：

```text
outer_cancelled: True inner_result: COMMITTED committed: True
```

### 现代超时原语：`asyncio.timeout()` 与 `timeout_at()`

Python 3.11 之前超时控制多用 `asyncio.wait_for(coro, timeout=...)`，但每次只能包裹单个协程。现代代码推荐使用上下文管理器 **`async with asyncio.timeout(delay):`** 和基于单调时钟 `loop.time()` 的 **`async with asyncio.timeout_at(when):`**：

1. **单一总预算覆盖多步流程**：一个 `timeout` 块可包裹“建连 + 发请求 + 读响应体”多个 `await`，共享同一时间上限，避免分段计时叠加拖长总耗时。
2. **统一转为内置 `TimeoutError`**：超时触发时自动向当前任务注入取消并在离开 `async with` 块时转换为内置 `TimeoutError`（Python 3.11+ 中 `asyncio.TimeoutError` 是 `TimeoutError` 的别名）。
3. **支持动态续期**：通过 `cm.reschedule(new_deadline)` 在收到心跳或分块数据时延后截止时间，通过 `cm.expired()` 查询是否超时。
4. **与 `TaskGroup` 组合**：将 `asyncio.timeout()` 包在 `TaskGroup` 外层时，一旦整体超时会自动取消组内所有子任务并等待其清理，外层只需捕获普通的 `TimeoutError`。

```python
import asyncio


async def worker_step(step_id: int, cost: float) -> int:
    await asyncio.sleep(cost)
    return step_id


async def demo_modern_timeout() -> None:
    # 1. timeout 包裹整个 TaskGroup
    try:
        async with asyncio.timeout(0.03):
            async with asyncio.TaskGroup() as tg:
                t_fast = tg.create_task(worker_step(1, 0.005))
                t_hang = tg.create_task(worker_step(2, 0.200))
        timed_out = False
    except TimeoutError:
        timed_out = True

    print("timed_out:", timed_out, "fast:", t_fast.result(), "hang_cancelled:", t_hang.cancelled())

    # 2. timeout_at + reschedule 动态顺延截止线
    loop = asyncio.get_running_loop()
    async with asyncio.timeout_at(loop.time() + 0.02) as cm:
        await asyncio.sleep(0.01)
        cm.reschedule(loop.time() + 0.10)
        await asyncio.sleep(0.03)
    print("rescheduled expired:", cm.expired())


asyncio.run(demo_modern_timeout())
```

输出：

```text
timed_out: True fast: 1 hang_cancelled: True
rescheduled expired: False
```

## 并发限流、背压与阻塞桥接

大规模异步任务除了关注正确取消，还要控制并发上限、内存排队量以及与同步代码的边界。

### 使用 `asyncio.Semaphore` 限制并发度

如果手里有数千个待抓取 URL，直接用 `for` 循环把它们全部提交给 `TaskGroup` 并发执行，很容易瞬间耗尽本机文件描述符（`OSError: [Errno 24] Too many open files`）或触发下游网关的 `429 Too Many Requests` 限流。

在任务组外创建 `sem = asyncio.Semaphore(max_concurrency)`，在每个子任务真正访问下游前用 `async with sem:` 获取令牌，即可把在途并发数控制在设定上限内：

```python
import asyncio


async def bounded_batch_fetch(items: list[int], max_concurrency: int) -> tuple[list[int], int]:
    sem = asyncio.Semaphore(max_concurrency)
    in_flight = 0
    peak_in_flight = 0

    async def limited_worker(x: int) -> int:
        nonlocal in_flight, peak_in_flight
        async with sem:
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            try:
                await asyncio.sleep(0.005)
                return x * 10
            finally:
                in_flight -= 1

    async with asyncio.TaskGroup() as tg:
        tasks = [tg.create_task(limited_worker(x)) for x in items]

    return [t.result() for t in tasks], peak_in_flight


out, peak = asyncio.run(bounded_batch_fetch(list(range(25)), max_concurrency=4))
print("count:", len(out), "first_5:", out[:5], "peak:", peak)
```

输出：

```text
count: 25 first_5: [0, 10, 20, 30, 40] peak: 4
```

### 有界 `asyncio.Queue` 与背压流水线

当输入是持续到达的数据流或百万级记录时，一次性为所有元素创建 `Task` 对象本身就会占用过多内存。此时应使用**有界队列 `asyncio.Queue(maxsize=N)` 搭配固定数量的常驻 Worker 协程**：队列满时上游 `await q.put()` 自动挂起形成背压。

自 Python 3.13 起，`asyncio.Queue` 与线程版 `queue.Queue` 同步引入了 `.shutdown(immediate=False)` 方法和 `asyncio.QueueShutDown` 异常，不再需要按消费者数量手工投递结束哨兵：

```python
import asyncio


async def async_pipeline_demo() -> list[str]:
    q: asyncio.Queue[int] = asyncio.Queue(maxsize=3)
    processed: list[str] = []

    async def producer() -> None:
        for i in range(10):
            await q.put(i)
        q.shutdown()  # 存量元素取空后向所有消费者抛出 QueueShutDown

    async def worker(tag: str) -> None:
        while True:
            try:
                item = await q.get()
            except asyncio.QueueShutDown:
                break
            try:
                await asyncio.sleep(0.002)
                processed.append(f"{tag}:{item}")
            finally:
                q.task_done()

    async with asyncio.TaskGroup() as tg:
        tg.create_task(producer())
        for idx in range(3):
            tg.create_task(worker(f"w{idx}"))

    return processed


res_items = asyncio.run(async_pipeline_demo())
nums = sorted(int(s.split(":")[1]) for s in res_items)
print("total:", len(res_items), "nums:", nums)
```

输出：

```text
total: 10 nums: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
```

### `contextvars.ContextVar` 与协程上下文隔离

在同步多线程服务中，常把 `request_id` 或当前用户写入 `threading.local()` 以便深层函数隐式读取。但在 `asyncio` 中，所有并发请求都在同一个线程内交替运行：请求 A 写入 `tls.req_id = "REQ-ALPHA"` 后在 `await` 处挂起，请求 B 切入将其覆盖为 `"REQ-BETA"`，等请求 A 恢复时读到的就是请求 B 的值。

标准库 `contextvars.ContextVar` 专为异步上下文隔离设计：每次 `create_task()` 都会浅拷贝当前 `Context` 快照，并发兄弟任务各自调用 `.set()` 与 `.reset(token)` 时互不干扰，事件循环切换任务时会自动激活对应任务的上下文。

```python
import asyncio
import contextvars
import threading

broken_tls = threading.local()
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="anonymous"
)


async def get_audit_tags() -> tuple[str, str]:
    await asyncio.sleep(0.01)
    return getattr(broken_tls, "req_id", ""), request_id_var.get()


async def handle_request(rid: str) -> tuple[str, str]:
    broken_tls.req_id = rid
    token = request_id_var.set(rid)
    try:
        return await get_audit_tags()
    finally:
        request_id_var.reset(token)


async def verify_isolation() -> None:
    async with asyncio.TaskGroup() as tg:
        t_a = tg.create_task(handle_request("REQ-ALPHA"))
        t_b = tg.create_task(handle_request("REQ-BETA"))

    print("A (tls, cvar):", t_a.result())
    print("B (tls, cvar):", t_b.result())


asyncio.run(verify_isolation())
```

输出：

```text
A (tls, cvar): ('REQ-BETA', 'REQ-ALPHA')
B (tls, cvar): ('REQ-BETA', 'REQ-BETA')
```

`threading.local` 在两个协程之间发生了串味，而 `ContextVar` 在任意挂起切换下都保持了各自独立的值。

### 使用 `asyncio.to_thread()` 桥接同步阻塞调用

当异步服务必须调用同步库（例如 `sqlite3`、遗留同步 SDK 或阻塞文件读写）时，可以使用 `await asyncio.to_thread(func, /, *args, **kwargs)`：

1. 它将同步函数提交给事件循环默认线程池执行，同时当前协程在事件循环上安全挂起，不会阻塞其他协程；
2. 底层会自动调用 `contextvars.copy_context()`，将当前协程的 `ContextVar` 状态复制到工作线程中。

```python
import asyncio
import contextvars
import time

trace_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace", default="none")


def legacy_blocking_io(payload: str) -> str:
    time.sleep(0.03)
    return f"[{trace_var.get()}] saved:{payload.upper()}"


async def bridge_demo() -> None:
    trace_var.set("req-9527")
    t0 = time.perf_counter()

    async with asyncio.TaskGroup() as tg:
        tasks = [
            tg.create_task(asyncio.to_thread(legacy_blocking_io, f"doc-{i}"))
            for i in range(3)
        ]

    elapsed = time.perf_counter() - t0
    print("concurrent (< 0.08s):", elapsed < 0.08)
    print("outputs:", [t.result() for t in tasks])


asyncio.run(bridge_demo())
```

输出：

```text
concurrent (< 0.08s): True
outputs: ['[req-9527] saved:DOC-0', '[req-9527] saved:DOC-1', '[req-9527] saved:DOC-2']
```

> `asyncio.to_thread()` 适合阻塞式 I/O 或释放 GIL 的原生扩展调用。在启用 GIL 的标准 CPython 下，长时间运行的纯 Python CPU 计算放进线程池仍会与事件循环线程竞争 GIL；此类计算可评估 `loop.run_in_executor(process_pool, ...)`，并计入跨进程序列化与调度开销。

## 习题

??? question "习题 1：使用 `TaskGroup` 与 `except*` 消除孤儿任务泄漏"

    编写异步函数 `verify_checkout(user_ok: bool, risk_ok: bool) -> dict[str, object]`，用 `asyncio.TaskGroup` 并发运行三个子任务：

    1. `check_user()`：等待 `0.005s`，若 `not user_ok` 抛出 `PermissionError("banned_user")`；
    2. `check_risk()`：等待 `0.005s`，若 `not risk_ok` 抛出 `ValueError("high_risk")`；
    3. `reserve_slow_ledger()`：等待 `0.05s`，正常完成向 `audit_log` 追加 `"COMMITTED"`，被取消时在 `finally` 中追加 `"ROLLED_BACK"`（不吞掉 `CancelledError`）。

    在外层用 `except* PermissionError` 与 `except* ValueError` 分类收集错误，返回 `{"ok": ..., "perm_errors": [...], "risk_errors": [...], "audit": audit_log}`。

    ??? note "参考解答"

        `TaskGroup` 检测到任一校验抛错后立即取消慢速账本任务并等待其 `finally` 执行回滚记录，随后外层两个 `except*` 分支按顺序各自收集对应的异常列表：

        ```python
        import asyncio


        async def verify_checkout(user_ok: bool, risk_ok: bool) -> dict[str, object]:
            audit_log: list[str] = []
            perm_errors: list[str] = []
            risk_errors: list[str] = []

            async def check_user() -> str:
                await asyncio.sleep(0.005)
                if not user_ok:
                    raise PermissionError("banned_user")
                return "user_verified"

            async def check_risk() -> str:
                await asyncio.sleep(0.005)
                if not risk_ok:
                    raise ValueError("high_risk")
                return "risk_passed"

            async def reserve_slow_ledger() -> str:
                completed = False
                try:
                    await asyncio.sleep(0.05)
                    completed = True
                    audit_log.append("COMMITTED")
                    return "reserved"
                finally:
                    if not completed:
                        audit_log.append("ROLLED_BACK")

            try:
                async with asyncio.TaskGroup() as tg:
                    tg.create_task(check_user())
                    tg.create_task(check_risk())
                    tg.create_task(reserve_slow_ledger())
            except* PermissionError as eg:
                perm_errors.extend(str(e) for e in eg.exceptions)
            except* ValueError as eg:
                risk_errors.extend(str(e) for e in eg.exceptions)

            return {
                "ok": not perm_errors and not risk_errors,
                "perm_errors": perm_errors,
                "risk_errors": risk_errors,
                "audit": audit_log,
            }


        print("both fail:", asyncio.run(verify_checkout(user_ok=False, risk_ok=False)))
        print("both ok:", asyncio.run(verify_checkout(user_ok=True, risk_ok=True)))
        ```

        输出：

        ```text
        both fail: {'ok': False, 'perm_errors': ['banned_user'], 'risk_errors': ['high_risk'], 'audit': ['ROLLED_BACK']}
        both ok: {'ok': True, 'perm_errors': [], 'risk_errors': [], 'audit': ['COMMITTED']}
        ```

??? question "习题 2：实现带并发限流与单任务独立超时的批量调用"

    编写异步函数 `resilient_batch_call(delays: list[float], *, limit: int = 3, per_item_timeout: float = 0.03) -> list[str]`：

    1. 使用 `asyncio.Semaphore(limit)` 限制同时执行网络等待的任务数不超过 `limit`；
    2. 单次超时计时必须在拿到信号量令牌之后再开始，避免排队时间被误算作请求超时；
    3. 单个任务在 `per_item_timeout` 内完成返回 `"ok:{idx}"`，超时捕获 `TimeoutError` 降级返回 `"timeout:{idx}"`，不中断同批其余任务；
    4. 通过 `TaskGroup` 并发驱动并按输入顺序返回结果列表。

    ??? note "参考解答"

        关键在于上下文管理器的嵌套顺序：外层先 `async with sem:` 领取并发令牌，内层再开启 `async with asyncio.timeout(per_item_timeout):` 计时；单任务内部消化 `TimeoutError` 返回降级值，从而避免触发外层 `TaskGroup` 取消整批任务：

        ```python
        import asyncio


        async def resilient_batch_call(
            delays: list[float],
            *,
            limit: int = 3,
            per_item_timeout: float = 0.03,
        ) -> list[str]:
            sem = asyncio.Semaphore(limit)

            async def call_one(idx: int, delay: float) -> str:
                async with sem:
                    try:
                        async with asyncio.timeout(per_item_timeout):
                            await asyncio.sleep(delay)
                            return f"ok:{idx}"
                    except TimeoutError:
                        return f"timeout:{idx}"

            async with asyncio.TaskGroup() as tg:
                tasks = [tg.create_task(call_one(i, d)) for i, d in enumerate(delays)]

            return [t.result() for t in tasks]


        test_delays = [0.005, 0.08, 0.005, 0.005, 0.09, 0.005, 0.005, 0.005]
        print(asyncio.run(resilient_batch_call(test_delays, limit=2, per_item_timeout=0.03)))
        ```

        输出：

        ```text
        ['ok:0', 'timeout:1', 'ok:2', 'ok:3', 'timeout:4', 'ok:5', 'ok:6', 'ok:7']
        ```

??? question "习题 3：结合 `ContextVar` 与 `asyncio.to_thread()` 透传租户上下文"

    实现以下异步网关组件：

    1. 定义模块级上下文变量 `tenant_var: contextvars.ContextVar[str]`（默认值 `"public"`）；
    2. 编写同步阻塞函数 `sync_query_tenant_storage(key: str) -> str`，内部用 `time.sleep(0.01)` 模拟同步读取，不接收 `tenant` 参数，直接从 `tenant_var.get()` 读取租户并返回 `f"{tenant}:{key}"`；
    3. 编写 `handle_tenant_batch(tenant_id: str, keys: list[str]) -> list[str]`：绑定 `tenant_var`（并在 `finally` 中 `reset`），用 `TaskGroup` + `asyncio.to_thread()` 并发查询全部 `keys`；
    4. 顶层并发执行 `"tenant-A"` 与 `"tenant-B"` 两个租户的批量查询，确认上下文严格隔离且退出后恢复 `"public"`。

    ??? note "参考解答"

        `tg.create_task()` 与 `asyncio.to_thread()` 都会复制当前任务的 `Context` 快照，使后台工作线程中的同步存储函数能够直接读取所属租户标识：

        ```python
        import asyncio
        import contextvars
        import time

        tenant_var: contextvars.ContextVar[str] = contextvars.ContextVar("tenant", default="public")


        def sync_query_tenant_storage(key: str) -> str:
            time.sleep(0.01)
            return f"{tenant_var.get()}:{key}"


        async def handle_tenant_batch(tenant_id: str, keys: list[str]) -> list[str]:
            token = tenant_var.set(tenant_id)
            try:
                async with asyncio.TaskGroup() as tg:
                    tasks = [
                        tg.create_task(asyncio.to_thread(sync_query_tenant_storage, k))
                        for k in keys
                    ]
                return [t.result() for t in tasks]
            finally:
                tenant_var.reset(token)


        async def main() -> None:
            async with asyncio.TaskGroup() as tg:
                fa = tg.create_task(handle_tenant_batch("tenant-A", ["k1", "k2", "k3"]))
                fb = tg.create_task(handle_tenant_batch("tenant-B", ["x1", "x2"]))

            print("A:", fa.result())
            print("B:", fb.result())
            print("after reset:", tenant_var.get())


        asyncio.run(main())
        ```

        输出：

        ```text
        A: ['tenant-A:k1', 'tenant-A:k2', 'tenant-A:k3']
        B: ['tenant-B:x1', 'tenant-B:x2']
        after reset: public
        ```

## 参考资料

- [Python 官方文档：`asyncio` — 异步 I/O](https://docs.python.org/3/library/asyncio.html)
- [Python 官方文档：协程与任务（`TaskGroup`、取消与超时）](https://docs.python.org/3/library/asyncio-task.html)
- [Python 官方文档：`asyncio` 队列与 `Queue.shutdown()`](https://docs.python.org/3/library/asyncio-queue.html)
- [Python 官方文档：`contextvars` — 上下文变量](https://docs.python.org/3/library/contextvars.html)
- [PEP 654 — Exception Groups and `except*`](https://peps.python.org/pep-0654/)
