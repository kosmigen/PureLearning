# 线程池与 CompletableFuture

线程池的核心线程数是 2，最大线程数是 8。一次提交 10 个耗时任务，监控里只看到两个线程在干活，剩下八个一直排队。

假如用的是容量 100 的队列，这个现象很正常。核心线程都在忙时，新任务先尝试进队。队列还塞得下，就没有触发继续创建线程的那一步。

## `ThreadPoolExecutor` 核心参数与任务提交流程

把一个 `Runnable` 交给 `ThreadPoolExecutor`，可能由新线程立即执行，也可能先进入队列，甚至会被拒绝。想判断下一次提交走哪条路，先看构造器里的几个参数。

| 参数名 | 类型 | 作用与工程要点 |
| :--- | :--- | :--- |
| `corePoolSize` | `int` | 常驻核心线程数；默认空闲不回收，调用 `allowCoreThreadTimeOut(true)` 后也可超时销毁 |
| `maximumPoolSize` | `int` | 线程池允许创建的线程总数上限（核心线程 + 临时非核心线程） |
| `keepAliveTime` | `long` | 非核心线程空闲后在被回收前的最大存活时长 |
| `unit` | `TimeUnit` | `keepAliveTime` 的时间单位 |
| `workQueue` | `BlockingQueue<Runnable>` | 核心线程全忙时用于暂存任务的阻塞队列（队列实现详见 [JUC 锁、AQS 与并发容器](02-juc-locks-and-collections.md)） |
| `threadFactory` | `ThreadFactory` | 给线程命名，便于在线程转储中找到同一组任务。例如 `Thread.ofPlatform().name("order-", 1).factory()` |
| `handler` | `RejectedExecutionHandler` | 当工作队列已满且线程数达到 `maximumPoolSize` 时的过载保护策略 |

### 任务提交流程与内部状态

提交一个任务到 `ThreadPoolExecutor.execute(Runnable)` 时，调度严格按**四个阶梯**推进——注意**先入队缓冲、队满后才扩容非核心线程**，而非直觉上的“先扩到 `maximumPoolSize` 再入队”。

```mermaid
flowchart TD
    SUB["提交新任务 execute(task)"] --> C1{"当前工作线程数 < corePoolSize?"}
    C1 -->|"是"| ADD1["创建核心线程并立即执行"]
    C1 -->|"否"| C2{"workQueue.offer(task) 入队成功?"}
    C2 -->|"是"| WAIT["任务在工作队列排队等待空闲线程"]
    C2 -->|"否 (队列已满)"| C3{"当前工作线程数 < maximumPoolSize?"}
    C3 -->|"是"| ADD2["创建临时非核心线程并立即执行"]
    C3 -->|"否 (达到上限)"| REJ["触发 RejectedExecutionHandler 拒绝策略"]
```

有两处细节会影响排查结果。

1. **状态与线程数打包存储（`ctl`）**：`ThreadPoolExecutor` 用单个 `AtomicInteger ctl` 的高 3 位保存生命周期状态（`RUNNING`、`SHUTDOWN`、`STOP`、`TIDYING`、`TERMINATED`），低 29 位保存有效工作线程数，一次 CAS 即可原子完成状态与计数一致性校验。
2. `execute` 提交的普通 `Runnable` 若把异常抛出工作线程，可以由未捕获异常处理器接收。`submit` 会把失败记录在 `Future` 中，调用 `get()` 时才能从 `ExecutionException` 找到原始原因。

## 为什么不直接用 `Executors` 默认工厂

`java.util.concurrent.Executors` 提供了若干一行创建线程池的静态工厂方法，但它们为了调用简便隐藏了关键边界参数，在生产高流量下容易触发内存溢出（`OutOfMemoryError`）。

| 工厂方法 | 底层参数配置 | 线上风险 |
| :--- | :--- | :--- |
| `newFixedThreadPool(n)` | `core = max = n`，队列为**无界** `LinkedBlockingQueue`（默认容量 `Integer.MAX_VALUE`） | 下游慢查询导致任务无限制积压在队列中，堆内存耗尽触发 OOM |
| `newSingleThreadExecutor()` | `core = max = 1`，队列为**无界** `LinkedBlockingQueue` | 同上，单线程阻塞时队列无限膨胀导致 OOM |
| `newCachedThreadPool()` | `core = 0`，`max = Integer.MAX_VALUE`，队列为 `SynchronousQueue` | 瞬时请求突刺会无上限创建平台线程，耗尽系统线程数或原生栈内存引发 OOM |
| `newScheduledThreadPool(n)` | `core = n`，`max = Integer.MAX_VALUE`，队列为无界扩容的 `DelayedWorkQueue` | 定时/延迟任务生产速度长期大于消费速度时持续扩容，触发堆 OOM |

如果服务需要限制排队数量、给线程命名或记录拒绝次数，直接构造 `ThreadPoolExecutor` 更方便。

## 队列选型、拒绝策略、线程数估算与优雅关闭

### 工作队列与拒绝策略选型

工作队列决定了线程池在面对突发流量时的排队与弹性行为。

- **有界队列**。`ArrayBlockingQueue` 和指定容量的 `LinkedBlockingQueue` 都能限制排队的任务数。每个任务持有的对象大小不同，即使排队数量相同，占用内存也可能差很多。
- **直接交接队列（`SynchronousQueue`）**：容量为 0，任务不排队，要么立即交给空闲线程，要么触发扩容直到 `maximumPoolSize` 后快速拒绝。适合对排队延迟极敏感、宁愿快速失败触发上游降级或重试的微服务 RPC 场景。

当队列满且线程数触顶时，JDK 内置 4 种拒绝策略供选择。

| 拒绝策略 | 行为 | 适用场景与注意边界 |
| :--- | :--- | :--- |
| `AbortPolicy`（默认） | 直接抛出 `RejectedExecutionException` | 关键业务需要快速失败并向调用方返回限流错误码（如 HTTP 429/503） |
| `CallerRunsPolicy` | 线程池还在运行时，由提交者执行。已关闭时丢弃 | 提交者会被任务占用。若它负责事件循环，其他请求也会跟着等 |
| `DiscardPolicy` | 静默丢弃当前新任务，不抛异常 | 仅适用于可容忍丢失的非核心埋点、监控采样等场景 |
| `DiscardOldestPolicy` | 丢弃队列头部等待最久的任务，再重试提交当前任务 | 适合只需保留最新状态的实时行情/快照刷新；**切勿与 `submit()` + `Future.get()` 混用**，否则被丢弃任务的调用者会永久阻塞 |

若需在过载时记录指标告警或将任务降级写入持久存储，可直接实现 `RejectedExecutionHandler` 函数式接口自定义策略。

### 核心线程数估算与调优

线程池大小的合理起点取决于任务瓶颈类型（设可用逻辑 CPU 核数为 `N_cpu`，即 `Runtime.getRuntime().availableProcessors()`）。

- **CPU 密集型任务**（加密、压缩、密集计算）：线程几乎不阻塞，线程数超过 CPU 核数只会增加上下文切换与缓存失效开销，初始通常设为 `N_cpu` 或 `N_cpu + 1`。
- **I/O 密集型任务**（数据库查询、HTTP/RPC 调用）：线程大部分时间在等待外部响应，CPU 处于空闲。可参考 Brian Goetz 提出的估算模型：

    $$N_{\text{threads}} = N_{\text{cpu}} \times U_{\text{cpu}} \times \left(1 + \frac{W}{C}\right)$$

    其中 $U_{\text{cpu}} \in (0, 1]$ 为目标 CPU 利用率，$W$ 为任务平均等待时间，$C$ 为平均纯计算时间。

这个估算只能给出压测的起点。调大线程数之前，先看任务在队列里等多久、下游连接池还有没有空位。

### 优雅关闭：`shutdown`、`awaitTermination` 与 `AutoCloseable`

进程停机或模块卸载时直接丢弃线程池，会导致队列任务丢失、非守护工作线程阻止 JVM 退出或正在写的事务半途中断。关闭线程池区分两个方法。

- `shutdown()`：平滑停止。拒绝接收新任务，但会继续把正在执行以及阻塞队列中已提交的任务全部跑完。
- `shutdownNow()`：强制中止。拒绝新任务，尝试对所有运行中的工作线程发出 `interrupt()`，并立刻清空返回尚未执行的队列任务列表。

标准的两阶段优雅关闭流程是：先调用 `shutdown()`，再用 `awaitTermination(timeout, unit)` 等待宽限期。

超时后，`shutdownNow()` 会尝试中断正在执行的任务，并返回还没开始的任务。正在运行的代码也要能[响应中断](01-threads-and-jmm.md)。如果一直忽略中断，线程池仍然无法结束。

> JDK 21 可以用 `try-with-resources` 管理 `ExecutorService`。离开作用域时 `close()` 要等待线程池终止。如果任务可能卡在 I/O 上，要把超时也定在具体的 I/O 调用上。

这个程序让工作线程先停在同一个等待点。这样可以观察哪些任务入队，哪一次提交触发了拒绝策略。

```java title="CustomThreadPoolDemo.java"
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.RejectedExecutionHandler;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

public class CustomThreadPoolDemo {
    public static void main(String[] args) throws InterruptedException {
        ThreadFactory factory = Thread.ofPlatform().name("biz-pool-", 1).factory();
        AtomicInteger rejected = new AtomicInteger();
        AtomicInteger completed = new AtomicInteger();
        CountDownLatch releaseWorkers = new CountDownLatch(1);

        RejectedExecutionHandler handler = (r, executor) -> {
            int n = rejected.incrementAndGet();
            System.out.println("拒绝任务 #" + n
                + " (poolSize=" + executor.getPoolSize()
                + ", queueSize=" + executor.getQueue().size() + ")");
        };

        // core=2, max=4, queueCapacity=2 => 瞬时最多容纳 4 个执行 + 2 个排队 = 6 个任务
        ThreadPoolExecutor pool = new ThreadPoolExecutor(
            2, 4, 30, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(2),
            factory,
            handler
        );

        for (int i = 1; i <= 7; i++) {
            pool.execute(() -> {
                try {
                    releaseWorkers.await();
                    completed.incrementAndGet();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            });
        }

        System.out.println("提交 7 个阻塞任务后 -> 活跃池大小=" + pool.getPoolSize()
            + ", 队列积压=" + pool.getQueue().size()
            + ", 被拒数量=" + rejected.get());

        releaseWorkers.countDown();
        gracefulShutdown(pool, 5);
        System.out.println("优雅关闭完成 -> 实际完成任务数=" + completed.get()
            + ", isTerminated=" + pool.isTerminated());
    }

    static void gracefulShutdown(ExecutorService pool, long timeoutSeconds) {
        pool.shutdown();
        try {
            if (!pool.awaitTermination(timeoutSeconds, TimeUnit.SECONDS)) {
                pool.shutdownNow();
                pool.awaitTermination(timeoutSeconds, TimeUnit.SECONDS);
            }
        } catch (InterruptedException e) {
            pool.shutdownNow();
            Thread.currentThread().interrupt();
        }
    }
}
```

**输出**

```text
拒绝任务 #1 (poolSize=4, queueSize=2)
提交 7 个阻塞任务后 -> 活跃池大小=4, 队列积压=2, 被拒数量=1
优雅关闭完成 -> 实际完成任务数=6, isTerminated=true
```

### `ScheduledThreadPoolExecutor` 与定时调度边界

周期性后台任务通常使用 `ScheduledThreadPoolExecutor`（底层基于延迟堆 `DelayedWorkQueue`），工程中需注意两类边界。

- **`scheduleAtFixedRate` vs `scheduleWithFixedDelay`**：前者以“上一次任务**开始**时刻 + 周期”计算下一次触发（若单次执行耗时超过周期，下一次会在本次结束后立刻紧接着跑，不会并发重叠）。后者以“上一次任务**结束**时刻 + 延迟”计算下一次触发，保证两次执行之间留有固定冷却间隔。
- 周期任务有一次抛出异常，后续执行就会停止。通过返回的 `ScheduledFuture` 可以检查失败原因。若某种错误允许下次重试，在任务里捕获并记录该类异常。

## `ForkJoinPool` 与工作窃取算法

`ThreadPoolExecutor` 所有工作线程共用一把队列锁（或读写两把锁），适合相互独立的任务。面对“递归分治”类 CPU 密集型计算（如大数组归并、矩阵运算、树遍历），JDK 引入了基于**工作窃取（Work-Stealing）**算法的 `ForkJoinPool`。

### 双端队列与头尾分离窃取

在 `ForkJoinPool` 中，每个工作线程都维护一条专属的**双端工作队列（WorkQueue / Deque）**。

```mermaid
flowchart LR
    subgraph W1["繁忙工作线程 1"]
        Q1["本地双端队列: 头部压栈子任务 / 尾部存较大早期任务"]
    end
    subgraph W2["空闲工作线程 2"]
        Q2["本地双端队列为空"]
    end
    W1 -->|"LIFO 从自身头部 push / pop 子任务"| Q1
    W2 -->|"FIFO 从对方尾部窃取大粒度任务"| Q1
```

- **本线程 LIFO 操作队列头部**：工作线程调用 `fork()` 拆分出的子任务压入自己队列的顶部，后续 `join()` 时也优先从顶部弹出最新拆出的小任务执行，最大化利用 CPU L1/L2 缓存局部性。
- **空闲线程 FIFO 从他人队列尾部窃取**：当某个工作线程本地队列空了，它随机扫描其他线程队列的**尾部**窃取任务。尾部往往存放更早拆分、粒度更大的子任务，窃取一次就能让空闲线程满负荷运转较久。同时本线程操作头部、窃取线程操作尾部，较大减少了双端队列的并发锁/CAS 竞争。

把任务分成两份后，可以让 `left.fork()` 把左边留给其他工作线程，当前线程先算 `right.compute()`，再用 `left.join()` 取回左边的结果。

```java title="ForkJoinSumDemo.java"
import java.util.concurrent.ForkJoinPool;
import java.util.concurrent.RecursiveTask;

public class ForkJoinSumDemo {
    static final class RangeSumTask extends RecursiveTask<Long> {
        private static final int THRESHOLD = 10_000;
        private final long[] data;
        private final int start;
        private final int end;

        RangeSumTask(long[] data, int start, int end) {
            this.data = data;
            this.start = start;
            this.end = end;
        }

        @Override
        protected Long compute() {
            if (end - start <= THRESHOLD) {
                long sum = 0;
                for (int i = start; i < end; i++) {
                    sum += data[i];
                }
                return sum;
            }
            int mid = start + (end - start) / 2;
            RangeSumTask left = new RangeSumTask(data, start, mid);
            RangeSumTask right = new RangeSumTask(data, mid, end);
            left.fork();                     // 左半段入队等待窃取或本线程后续处理
            long rightVal = right.compute(); // 右半段由当前线程直接计算，避免闲置
            long leftVal = left.join();
            return leftVal + rightVal;
        }
    }

    public static void main(String[] args) {
        int n = 100_000;
        long[] data = new long[n];
        for (int i = 0; i < n; i++) {
            data[i] = i + 1;
        }
        try (ForkJoinPool pool = new ForkJoinPool(4)) {
            long total = pool.invoke(new RangeSumTask(data, 0, data.length));
            System.out.println("并行分治求和结果: " + total);
            System.out.println("等差数列公式验证: " + ((long) n * (n + 1) / 2));
        }
    }
}
```

**输出**

```text
并行分治求和结果: 5000050000
等差数列公式验证: 5000050000
```

### 警惕 `ForkJoinPool.commonPool()` 的全局共享风险

整个 JVM 内所有 `parallelStream()` 并行流（见 [Lambda、Stream 与 Optional](../02-core-libraries/03-lambda-streams-and-optional.md)）以及不传自定义 `Executor` 的 `CompletableFuture.*Async(...)` 调用，都默认共享唯一的 `ForkJoinPool.commonPool()`（默认并行度通常为 `N_cpu - 1`，且工作线程均为守护线程）。

如果在 `commonPool()` 中提交耗时的同步网络或数据库阻塞 I/O，会迅速耗尽全部公共工作线程，把进程内毫不相干的其他并行流与异步回调一起拖入假死。

## `CompletableFuture` 异步编排与线程池隔离

传统的 `Future<V>` 只能通过阻塞调用 `get()` 或反复轮询 `isDone()` 获取结果，无法优雅地表达“A 完成后再调 B”“A 与 B 并行执行完后合并结果”“任一子调用失败时兜底降级”等有向无环图（DAG）编排。`CompletableFuture<T>` 同时实现了 `Future<T>` 与 `CompletionStage<T>`，支持非阻塞的链式与扇出/扇入异步流水线。

### 核心编排算子分类

| 类别 | 常用方法 | 语义说明 |
| :--- | :--- | :--- |
| 发起异步任务 | `supplyAsync(supplier, executor)` / `runAsync(runnable, executor)` | 在指定线程池异步执行有返回值 / 无返回值的任务 |
| 串行转换与消费 | `thenApply` / `thenAccept` / `thenRun`（及 `*Async` 重载） | 接收前序结果做同步转换、消费或触发后置动作 |
| 扁平异步串联 | `thenCompose(fn)` | 当回调本身返回另一个 `CompletableFuture<U>` 时自动展平，避免嵌套 `CompletableFuture<CompletableFuture<U>>` |
| 双任务并行汇聚 | `thenCombine(other, biFn)` / `applyToEither(other, fn)` | 两个独立异步任务都完成后合并结果 / 任意一个先完成即采用其结果 |
| 多任务批量汇聚 | `CompletableFuture.allOf(cfs...)` / `anyOf(cfs...)` | 等待全部完成（返回 `CompletableFuture<Void>`，之后再逐个 `join()` 取值）或首个完成 |
| 超时护栏（JDK 9+） | `orTimeout(t, unit)` / `completeOnTimeout(val, t, unit)` | 超时自动以 `TimeoutException` 异常完成，或自动降级为给定默认值 |
| 异常恢复与观测 | `exceptionally` / `handle` / `whenComplete` | `exceptionally` 仅异常时兜底；`handle(res, ex)` 无论成败均映射新结果；`whenComplete` 仅做日志/监控副作用，透传原结果或原异常 |

### 回调线程归属与线程池隔离原则

### 回调在哪个线程执行

1. `supplyAsync(fn)` 默认通常使用公共的 `ForkJoinPool`。慢查询很多时，可以显式传入执行器，避免其他共用线程池的任务一直排队。
2. `thenApply` 的回调可能在完成上一步的线程中执行，也可能由注册回调的线程执行。需要指定执行器时用 `thenApplyAsync(fn, executor)`。
3. 假设一个线程池只有一个工作线程。父任务把子任务放回同一个池，然后调用 `join()` 等结果。父任务不退出，队列里的子任务就没机会运行。可以用 `thenCompose` 把后续步骤接上，让工作线程先返回。

订单页要同时查用户、库存和优惠券。优惠券查询失败时返回默认值，库存查询超时也有单独的处理。

```java title="OrderAggregationDemo.java"
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

public class OrderAggregationDemo {
    record OrderView(String user, int stock, int couponDiscount) {}

    public static void main(String[] args) {
        ExecutorService ioPool = new ThreadPoolExecutor(
            4, 4, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(32),
            Thread.ofPlatform().name("order-io-", 1).factory()
        );
        try {
            CompletableFuture<String> userFuture = CompletableFuture.supplyAsync(() -> {
                sleepMillis(40);
                return "Alice";
            }, ioPool);

            CompletableFuture<Integer> stockFuture = CompletableFuture.supplyAsync(() -> {
                sleepMillis(30);
                return 18;
            }, ioPool);

            // 模拟优惠券下游异常，走 exceptionally 降级为 0 元折扣
            CompletableFuture<Integer> couponFuture = CompletableFuture.<Integer>supplyAsync(() -> {
                sleepMillis(20);
                throw new IllegalStateException("coupon service unavailable");
            }, ioPool).exceptionally(ex -> 0);

            // 若某个非核心查询超时，使用 completeOnTimeout 兜底
            CompletableFuture<Integer> guardedStock = stockFuture
                .completeOnTimeout(0, 200, TimeUnit.MILLISECONDS);

            CompletableFuture<OrderView> aggregated = userFuture
                .thenCombine(guardedStock, (u, s) -> new OrderView(u, s, 0))
                .thenCombine(couponFuture, (view, discount) ->
                    new OrderView(view.user(), view.stock(), discount));

            System.out.println("订单聚合结果: " + aggregated.join());
        } finally {
            ioPool.shutdown();
        }
    }

    private static void sleepMillis(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
```

**输出**

```text
订单聚合结果: OrderView[user=Alice, stock=18, couponDiscount=0]
```

说明：`join()` 与 `get()` 都可以阻塞取回结果，差异在于 `get()` 抛出受检异常 `ExecutionException` 和 `InterruptedException`，而 `join()` 将原始异常包装为非受检的 `CompletionException`，在 Stream 管道与 Lambda 表达式中使用更为简洁。

### 异常恢复算子对比与常见误区

| 算子 | 仅失败时触发 | 能否修改返回值 | 典型用途 |
| :--- | :---: | :---: | :--- |
| `exceptionally(ex -> fallback)` | 是 | 能（返回同类型降级值） | 下游接口失败或超时后提供默认值兜底 |
| `handle((res, ex) -> ...)` | 否（成败皆进） | 能（可转为新类型 `U`） | 统一将正常结果与异常转换为响应包装对象 |
| `whenComplete((res, ex) -> ...)` | 否（成败皆进） | 不能（透传原结果/异常） | 记录耗时指标、告警日志或清理上下文资源 |

排查 `CompletableFuture` 异常链时需留意两处细节：一是回调入参 `ex` 往往被外层包装为 `CompletionException`，判断具体业务异常类型时需检查 `ex.getCause()`。二是 `CompletableFuture.allOf(f1, f2, ...)` 在某个子任务提前失败时**不会自动取消其余仍在运行的子任务**，若希望失败即止损，需配合自定义中断信号或在各任务内部检查取消标志。

## 注意事项

队列长度和排队时间要一起看。前面只有一个任务，但它要等下游 30 秒，后面的请求一样可能超时。

用 `CompletableFuture.orTimeout` 让调用方尽快拿到异常，并不能保证已经发出去的网络请求同时停止。还要给 HTTP 客户端或数据库查询本身设超时。

## 习题

??? question "习题 1　推演 `ThreadPoolExecutor` 瞬间提交流向与无界队列陷阱"

    现有一个自定义线程池：`corePoolSize = 2`，`maximumPoolSize = 4`，`workQueue = new ArrayBlockingQueue<>(2)`，拒绝策略为 `AbortPolicy`。假设连续瞬间提交 7 个各自耗时 10 秒的任务 `T1`～`T7`。

    1. 逐一说明 `T1` 到 `T7` 分别由哪类线程执行、进入队列还是被拒绝；
    2. 假如将 `workQueue` 改为无参构造的 `new LinkedBlockingQueue<>()`，上述 7 个任务以及持续到来的 100 万个任务会如何演化？`maximumPoolSize = 4` 还能起到扩容作用吗？

    ??? note "参考解答"

        1. **任务分配路径**：
           - `T1`、`T2`：当前线程数 `< corePoolSize (2)`，分别创建第 1、2 个核心线程立即执行；
           - `T3`、`T4`：核心线程已满，尝试入队 `ArrayBlockingQueue(2)` 成功，在队列中排队等待；
           - `T5`、`T6`：队列已满，且当前线程数 `< maximumPoolSize (4)`，创建第 3、4 个临时非核心线程立即执行（注意此时 `T5`/`T6` 反而比早提交但在队里排队的 `T3`/`T4` 先开始运行）；
           - `T7`：队列已满且线程数达到 `maximumPoolSize (4)`，触发 `AbortPolicy` 立即抛出 `RejectedExecutionException`。
        2. **改为无参 `LinkedBlockingQueue` 的后果**：
           - 无参 `LinkedBlockingQueue` 的容量为 `Integer.MAX_VALUE`。前两个任务都在运行时，后面的任务先进入队列。
           - 在队列还能收下新任务的情况下，线程池不会因为任务积压而继续扩容到 4 个线程。若提交速度长期高于处理速度，排队时间和内存占用都会增长。

??? question "习题 2　使用 `CompletableFuture.allOf` 实现容错批量分片查询"

    需要并行查询 4 个数据分片 `shard-1`～`shard-4`。

    1. 使用独立自定义 `ThreadPoolExecutor` 执行查询（不占用 `ForkJoinPool.commonPool()`）；
    2. 模拟 `shard-3` 抛出运行时异常，要求每个分片均附加 300 ms 超时控制并在失败时降级为 `"<shardId>:FALLBACK"`，不能影响其他分片；
    3. 使用 `CompletableFuture.allOf` 等待全部完成后，按原始分片顺序输出汇聚结果列表。

    ??? note "参考解答"

        ```java title="Ex2BatchQueryDemo.java"
        import java.util.List;
        import java.util.concurrent.ArrayBlockingQueue;
        import java.util.concurrent.CompletableFuture;
        import java.util.concurrent.ExecutorService;
        import java.util.concurrent.ThreadPoolExecutor;
        import java.util.concurrent.TimeUnit;

        public class Ex2BatchQueryDemo {
            public static void main(String[] args) {
                ExecutorService pool = new ThreadPoolExecutor(
                    4, 4, 0L, TimeUnit.MILLISECONDS,
                    new ArrayBlockingQueue<>(16),
                    Thread.ofPlatform().name("shard-io-", 1).factory()
                );
                try {
                    List<String> shards = List.of("shard-1", "shard-2", "shard-3", "shard-4");
                    List<CompletableFuture<String>> futures = shards.stream()
                        .map(id -> CompletableFuture.supplyAsync(() -> fetchShard(id), pool)
                            .orTimeout(300, TimeUnit.MILLISECONDS)
                            .exceptionally(ex -> id + ":FALLBACK"))
                        .toList();

                    CompletableFuture.allOf(futures.toArray(CompletableFuture[]::new)).join();
                    List<String> results = futures.stream().map(CompletableFuture::join).toList();
                    System.out.println("分片汇聚结果: " + results);
                } finally {
                    pool.shutdown();
                }
            }

            private static String fetchShard(String shardId) {
                if ("shard-3".equals(shardId)) {
                    throw new RuntimeException("connection reset");
                }
                return shardId + ":OK";
            }
        }
        ```

        **输出**

        ```text
        分片汇聚结果: [shard-1:OK, shard-2:OK, shard-3:FALLBACK, shard-4:OK]
        ```

        要点：因为每个子 `CompletableFuture` 都独立绑定了 `.exceptionally(...)` 兜底，所以 `allOf(...).join()` 不会因单个分片异常而提前抛错。且调用 `allOf().join()` 返回后，所有子 `CompletableFuture` 均已进入完成态，再按原列表顺序映射 `CompletableFuture::join` 可保证顺序稳定且零额外阻塞。

??? question "习题 3　诊断并修复线程池饥饿死锁"

    假设有一个固定 1 线程的 `ExecutorService singlePool`，某段代码如下。

    ```java
    CompletableFuture<String> bad = CompletableFuture.supplyAsync(() -> {
        CompletableFuture<String> child = CompletableFuture.supplyAsync(
            () -> "child-step", singlePool
        );
        return "parent-step -> " + child.join(); // 在同一池内同步等待子任务
    }, singlePool);
    ```

    1. 解释为什么调用 `bad.join()` 会永久卡死；
    2. 在保持使用同一个 `singlePool` 的前提下，改用非阻塞编排算子重写并运行验证。

    ??? note "参考解答"

        1. **饥饿死锁原因**：外层父任务占用了 `singlePool` 中唯一的工作线程。随后父任务把子任务提交进同一个 `singlePool` 的队列，并立即调用 `child.join()` 阻塞当前工作线程。子任务在队列里永远等不到空闲线程来执行，父任务又因等待子任务完成而绝不释放线程，构成典型的线程池饥饿死锁（即使把线程数放大到 `N`，当 `N` 个并发请求同时进入父任务时依然会瞬间死锁）。
        2. **非阻塞修复代码**：用 `thenCompose` 替代任务体内的同步 `join()`，父任务计算完自身阶段后立刻返回并归还工作线程，由 `CompletableFuture` 框架在空闲线程上继续调度子任务：

        ```java title="Ex3StarvationFixDemo.java"
        import java.util.concurrent.ArrayBlockingQueue;
        import java.util.concurrent.CompletableFuture;
        import java.util.concurrent.ExecutorService;
        import java.util.concurrent.ThreadPoolExecutor;
        import java.util.concurrent.TimeUnit;

        public class Ex3StarvationFixDemo {
            public static void main(String[] args) {
                // 单线程工作池：若在父任务内同步 join() 同一池的子任务会直接饥饿死锁
                ExecutorService singlePool = new ThreadPoolExecutor(
                    1, 1, 0L, TimeUnit.MILLISECONDS,
                    new ArrayBlockingQueue<>(8),
                    Thread.ofPlatform().name("single-", 1).factory()
                );
                try {
                    // 修复方式：使用 thenCompose 非阻塞编排，释放工作线程去执行子任务
                    CompletableFuture<String> pipeline = CompletableFuture
                        .supplyAsync(() -> "parent-step", singlePool)
                        .thenCompose(parentResult ->
                            CompletableFuture.supplyAsync(() -> parentResult + " -> child-step", singlePool));

                    System.out.println("非阻塞串联结果: " + pipeline.join());
                } finally {
                    singlePool.shutdown();
                }
            }
        }
        ```

        **输出**

        ```text
        非阻塞串联结果: parent-step -> child-step
        ```

## 参考资料

- [Java SE 21 API — `java.util.concurrent.ThreadPoolExecutor`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ThreadPoolExecutor.html)
- [Java SE 21 API — `java.util.concurrent.ForkJoinPool`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ForkJoinPool.html)
- [Java SE 21 API — `java.util.concurrent.CompletableFuture`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/CompletableFuture.html)
- [Java SE 21 API — `java.util.concurrent.ExecutorService`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ExecutorService.html)
- [Java SE 21 API — `java.util.concurrent.Executors`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Executors.html)
