# 线程池与 CompletableFuture

频繁为每个请求创建并销毁平台线程，在并发突增时会带来明显的线程栈内存占用与内核调度开销。本章围绕 Java 的任务执行与异步编排体系展开，包括 `ThreadPoolExecutor` 的七项参数与调度流程、`Executors` 默认工厂的容量隐患、队列与拒绝策略选型、线程数估算与优雅关闭、`ForkJoinPool` 的工作窃取机制，以及 `CompletableFuture` 的组合编排、线程池隔离和超时边界。文中所有完整程序均在 JDK 21 LTS 下验证（`CompletableFuture` 超时算子自 JDK 9 引入，`ExecutorService` 实现 `AutoCloseable` 自 JDK 19 起正式支持）。

## `ThreadPoolExecutor` 核心参数与任务提交流程

向 `ThreadPoolExecutor` 提交一个 `Runnable` 任务时，它可能由核心线程立即运行、进入阻塞队列排队、触发创建临时线程，或在过载时被拒绝。这几种走向由构造器的七个参数共同决定：

| 参数名 | 类型 | 作用与工程要点 |
| :--- | :--- | :--- |
| `corePoolSize` | `int` | 常驻核心线程数；默认空闲时不回收，调用 `allowCoreThreadTimeOut(true)` 后可按 `keepAliveTime` 销毁 |
| `maximumPoolSize` | `int` | 线程池允许同时存在的最大线程总数（核心线程与临时非核心线程之和） |
| `keepAliveTime` | `long` | 临时非核心线程空闲后在被回收前的最大存活时长 |
| `unit` | `TimeUnit` | `keepAliveTime` 的时间单位 |
| `workQueue` | `BlockingQueue<Runnable>` | 核心线程全忙时用于暂存待执行任务的阻塞队列（实现类对比见 [JUC 锁、AQS 与并发容器](02-juc-locks-and-collections.md)） |
| `threadFactory` | `ThreadFactory` | 控制线程命名、守护状态与异常处理器，便于在线程转储中快速定位业务分组，如 `Thread.ofPlatform().name("order-", 1).factory()` |
| `handler` | `RejectedExecutionHandler` | 队列已满且线程数达到 `maximumPoolSize` 时的过载保护策略 |

### 任务提交流程与内部状态

调用 `ThreadPoolExecutor.execute(Runnable)` 后，调度严格按四个阶梯推进。需要特别留意的是**先入队缓冲、队列塞满后才扩容非核心线程**——而非“先扩满 `maximumPoolSize` 再入队”。因此如果一个线程池配置为 `corePoolSize = 2`、`maximumPoolSize = 8` 且队列容量为 `100`，一次性提交 10 个耗时任务时，监控中只会看到 2 个工作线程在运行，其余 8 个任务都会停在队列中等待：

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

排查线程池状态与异常时，还要了解两处内部机制：

1. **状态与线程数打包存储（`ctl`）**：`ThreadPoolExecutor` 用单个 `AtomicInteger ctl` 的高 3 位编码生命周期状态（`RUNNING`、`SHUTDOWN`、`STOP`、`TIDYING`、`TERMINATED`），低 29 位记录当前有效工作线程数，一次 CAS 即可原子校验状态与数量的一致性。
2. **`execute()` 与 `submit()` 的异常传播差异**：通过 `execute(Runnable)` 提交的任务若抛出未捕获异常，会沿工作线程交给 `UncaughtExceptionHandler`（未设置时默认输出到标准错误流）；而 `submit()` 将任务包装为 `FutureTask` 并捕获所有异常，只有调用方执行 `future.get()` 时才以 `ExecutionException` 形式重新抛出。如果不保存或不检查返回的 `Future`，业务异常就会被静默吞掉。

## 为什么不直接用 `Executors` 默认工厂

`java.util.concurrent.Executors` 提供了若干单行创建线程池的静态工厂方法，但它们为了调用简短隐藏了队列容量或线程数上限，在生产高流量下容易诱发内存溢出（`OutOfMemoryError`）：

| 工厂方法 | 底层参数配置 | 线上风险 |
| :--- | :--- | :--- |
| `newFixedThreadPool(n)` | `core = max = n`，队列为无界 `LinkedBlockingQueue`（默认容量 `Integer.MAX_VALUE`） | 下游慢查询导致任务无限制积压在队列中，堆内存耗尽触发 OOM |
| `newSingleThreadExecutor()` | `core = max = 1`，队列为无界 `LinkedBlockingQueue` | 单线程阻塞时排队任务持续膨胀，最终耗尽堆内存 |
| `newCachedThreadPool()` | `core = 0`，`max = Integer.MAX_VALUE`，队列为 `SynchronousQueue` | 瞬时流量突刺会无上限派生平台线程，耗尽系统线程配额或原生栈内存 |
| `newScheduledThreadPool(n)` | `core = n`，`max = Integer.MAX_VALUE`，队列为自动扩容的 `DelayedWorkQueue` | 定时或延迟任务生产速度长期高于消费速度时队列持续扩张，触发堆 OOM |

生产服务通常需要显式限制排队上限、定制有业务含义的线程名前缀，并在触发拒绝时上报监控指标，直接构造 `ThreadPoolExecutor` 会更清晰可控。

> JDK 21 提供的 `Executors.newVirtualThreadPerTaskExecutor()` 面向高并发 I/O 场景，每次提交都会启动轻量虚拟线程，不需要复用池化线程（机制与限流方式见 [虚拟线程与结构化并发](04-virtual-threads.md)）。

## 队列选型、拒绝策略、线程数估算与优雅关闭

### 工作队列与拒绝策略选型

工作队列直接决定线程池面对流量突刺时的缓冲行为与延迟特征：

- **有界队列**：`ArrayBlockingQueue` 与指定容量的 `LinkedBlockingQueue` 都能约束最大排队数量。容量设置不能只看条数，必须结合单任务持有的对象内存大小与可接受的**排队等待时间**综合评估——即便队列里只排了一个任务，如果正在执行的任务卡在慢 SQL 或下游 HTTP 调用上长达 30 秒，排在后面的请求依然会因为等待超时而失败。
- **直接交接队列（`SynchronousQueue`）**：零容量缓冲，提交的任务要么立刻交给空闲工作线程，要么触发扩容直到 `maximumPoolSize` 后直接拒绝。适合对排队延迟高度敏感、希望快速失败并交由上游重试或降级的微服务 RPC 场景。

当工作队列已满且工作线程达到 `maximumPoolSize` 时，JDK 内置了四种拒绝策略：

| 拒绝策略 | 行为 | 适用场景与注意边界 |
| :--- | :--- | :--- |
| `AbortPolicy`（默认） | 直接抛出 `RejectedExecutionException` | 核心接口需要快速失败，并向上游返回明确限流错误（如 HTTP 429/503） |
| `CallerRunsPolicy` | 线程池处于运行态时退回调用者线程亲自执行；已关闭则丢弃 | 能自然向提交方施加反压；但若提交者是 Netty I/O 线程或事件循环，会阻塞其他正常请求 |
| `DiscardPolicy` | 静默丢弃新提交的任务，不抛异常 | 仅适用于允许丢失的非关键埋点、监控采样等场景 |
| `DiscardOldestPolicy` | 丢弃队头等待最久的任务，再重试提交当前任务 | 适合只需保留最新状态的实时快照刷新；不应与 `submit()` + `Future.get()` 混用，否则被丢弃任务的调用方会无限阻塞 |

若需要在过载时记录告警日志、递增拒绝指标或将任务转存至持久化队列，可直接实现 `RejectedExecutionHandler` 接口定制策略。

### 核心线程数估算与调优

线程池规模的合理起点取决于任务的资源瓶颈类型（记可用逻辑 CPU 核数为 `N_cpu`，通过 `Runtime.getRuntime().availableProcessors()` 获取）：

- **CPU 密集型任务**（加解密、音视频编解码、纯内存计算）：线程几乎不阻塞，并发线程数超过 CPU 核心数只会增加上下文切换与缓存失效，一般从 `N_cpu` 或 `N_cpu + 1` 起步。
- **I/O 密集型任务**（数据库查询、HTTP/RPC 远程调用）：线程大部分时间在等待外部响应，CPU 处于空闲。可参考 Brian Goetz 给出的估算公式作为初始参考：

$$N_{\text{threads}} = N_{\text{cpu}} \times U_{\text{cpu}} \times \left(1 + \frac{W}{C}\right)$$

其中 $U_{\text{cpu}} \in (0, 1]$ 为目标 CPU 利用率，$W$ 为任务平均等待时间，$C$ 为平均纯计算时间。

公式仅用于确定压测基线，而非最终生产参数。调大线程数之前，需要结合实际压测观察任务在队列中的平均等待时长、CPU 利用率以及下游数据库连接池或第三方接口的并发承载上限，避免本地线程池放大反而把下游打垮。

### 优雅关闭：`shutdown`、`awaitTermination` 与 `AutoCloseable`

进程停机或模块卸载时直接丢弃线程池，会导致队列任务丢失、非守护工作线程阻止 JVM 正常退出，或写操作半途中断。停止线程池需要区分两个方法：

- `shutdown()`：平滑停止。拒绝接收新任务，但会继续把正在执行以及队列里已排队的任务全部处理完毕。
- `shutdownNow()`：强制中止。拒绝新任务，向所有运行中的工作线程发出 `interrupt()`，并立刻清空返回队列中尚未开始的任务列表。

工程中通用的两阶段关闭流程是先调用 `shutdown()`，再通过 `awaitTermination(timeout, unit)` 等待宽限期；若超时仍未结束，再调用 `shutdownNow()` 尝试中断正在运行的任务。正在执行的任务代码本身也需要能正确[响应中断](01-threads-and-jmm.md)，如果内部吞掉中断或卡在不可中断的阻塞调用上，线程池依然无法按时退出。

> 自 JDK 19 起，`ExecutorService` 继承了 `AutoCloseable`，在 JDK 21 中可以直接用 `try-with-resources` 管理短生命周期线程池。退出代码块时 `close()` 会先调用 `shutdown()` 并等待所有已提交任务结束；如果任务可能长时间卡在网络或磁盘 I/O 上，仍须在具体 I/O 客户端层面配置明确的超时。

下面的程序通过 `CountDownLatch` 让工作线程停在统一屏障处，直观验证 `core = 2`、`max = 4`、`queueCapacity = 2` 的线程池在瞬间涌入 7 个阻塞任务时的分配、拒绝以及两阶段优雅关闭过程：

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

输出：

```text
拒绝任务 #1 (poolSize=4, queueSize=2)
提交 7 个阻塞任务后 -> 活跃池大小=4, 队列积压=2, 被拒数量=1
优雅关闭完成 -> 实际完成任务数=6, isTerminated=true
```

### `ScheduledThreadPoolExecutor` 与定时调度边界

周期性后台任务常使用 `ScheduledThreadPoolExecutor`（底层基于延迟堆 `DelayedWorkQueue`），编写定时任务时要关注两处行为边界：

- **`scheduleAtFixedRate` 与 `scheduleWithFixedDelay`**：前者按“上一次任务**开始**时刻 + 周期”排期（若单次执行耗时超过周期，下一次会在本次结束后紧接着执行，不会并发重叠）；后者按“上一次任务**结束**时刻 + 延迟”排期，确保两次运行之间留出固定间隔。
- **未捕获异常中止后续调度**：周期任务只要有某一次向外抛出未捕获异常，调度器就会停止后续全部周期触发，且异常不会直接打印在控制台（需要检查返回的 `ScheduledFuture`）。对于允许下个周期继续重试的后台任务，应在任务最外层主动捕获并记录异常。

## `ForkJoinPool` 与工作窃取算法

`ThreadPoolExecutor` 让所有工作线程共享同一条阻塞队列，适合彼此独立的请求处理任务；面对可递归拆分的 CPU 密集型分治计算（如大数组归约、归并排序、树遍历），所有线程竞争单一队列容易成为瓶颈，JDK 为此提供了基于**工作窃取（Work-Stealing）**算法的 `ForkJoinPool`。

### 双端队列与头尾分离窃取

在 `ForkJoinPool` 中，每个工作线程都维护一条专属的**双端工作队列（WorkQueue / Deque）**：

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

- **本线程 LIFO 操作队列头部**：工作线程通过 `fork()` 拆分出的子任务压入自身队列顶部，随后也优先从顶部弹出最新拆出的小粒度子任务处理，有利于提升 CPU L1/L2 缓存命中率。
- **空闲线程 FIFO 从他人队列尾部窃取**：本地队列耗尽的空闲线程会随机扫描其他线程队列的**尾部**窃取任务。尾部保存的是更早拆分、计算粒度更大的子任务，窃取一次即可让空闲线程持续忙碌较长时间；同时本线程操作队头、窃取者操作队尾，降低了双端队列上的并发竞争。

将区间二分拆解为 `left` 和 `right` 后，习惯做法是调用 `left.fork()` 把左半段压入队列供他人窃取或后续消费，当前线程立刻直接执行 `right.compute()`，最后再调用 `left.join()` 汇总左半段结果，避免当前线程空转等待：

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

输出：

```text
并行分治求和结果: 5000050000
等差数列公式验证: 5000050000
```

### `ForkJoinPool.commonPool()` 的全局共享风险

同一 JVM 内所有 `parallelStream()` 并行流（见 [Lambda、Stream 与 Optional](../02-core-libraries/03-lambda-streams-and-optional.md)）以及未传入自定义 `Executor` 的 `CompletableFuture.*Async(...)` 方法，默认共享全局唯一的 `ForkJoinPool.commonPool()`（默认并行度通常为 `N_cpu - 1`，工作线程均为守护线程）。

如果把耗时较长的同步网络请求或数据库查询放进 `commonPool()`，有限的公共线程很快会被占满，连带拖慢进程中其他模块看似毫无关联的并行流与异步回调。因此面向阻塞 I/O 的异步编排应配置独立业务线程池。

## `CompletableFuture` 异步编排与线程池隔离

早期的 `Future<V>` 只能通过阻塞调用 `get()` 或轮询 `isDone()` 获取结果，难以清晰表达“先查 A 再查 B”“并行查 A 与 B 后合并”“任一子调用失败时降级兜底”等有向无环图（DAG）编排逻辑。`CompletableFuture<T>` 同时实现了 `Future<T>` 与 `CompletionStage<T>`，支持非阻塞的链式流水线和扇出/扇入汇聚。

### 核心编排算子分类

| 类别 | 常用方法 | 语义说明 |
| :--- | :--- | :--- |
| 发起异步任务 | `supplyAsync(supplier, executor)` / `runAsync(runnable, executor)` | 在指定线程池异步执行有返回值或无返回值的任务 |
| 串行转换与消费 | `thenApply` / `thenAccept` / `thenRun`（及 `*Async` 重载） | 接收前序阶段结果做同步转换、消费或触发后置动作 |
| 扁平异步串联 | `thenCompose(fn)` | 当回调本身返回新的 `CompletableFuture<U>` 时自动展平，避免嵌套 `CompletableFuture<CompletableFuture<U>>` |
| 双任务并行汇聚 | `thenCombine(other, biFn)` / `applyToEither(other, fn)` | 两个独立异步任务都完成后合并结果，或任一先完成即采用其结果 |
| 多任务批量汇聚 | `CompletableFuture.allOf(cfs...)` / `anyOf(cfs...)` | 等待全部任务完成（返回 `CompletableFuture<Void>`，完成后再逐个 `join()` 取值）或首个完成 |
| 超时护栏（JDK 9+） | `orTimeout(t, unit)` / `completeOnTimeout(val, t, unit)` | 超时后自动以 `TimeoutException` 异常结束，或降级为给定默认值 |
| 异常恢复与观测 | `exceptionally` / `handle` / `whenComplete` | `exceptionally` 仅失败时兜底；`handle(res, ex)` 成败皆映射新值；`whenComplete` 做日志或监控副作用并透传原状态 |

### 回调线程归属与线程池隔离

在真实服务中组合多个 `CompletableFuture` 时，需要明确回调落在哪个线程上执行：

1. **按业务域隔离线程池**：无参 `supplyAsync(fn)` 默认使用全局 `ForkJoinPool.commonPool()`。对于慢查询或外部 RPC，应始终显式传入专用的有界线程池，避免阻塞公共池。
2. **同步回调与异步回调的线程归属**：不带 `Async` 后缀的方法（如 `thenApply`）在注册回调时若前序任务已完成，会直接在**当前注册线程**中同步执行；若前序任务尚未完成，则由**完成前序任务的那个工作线程**顺带执行。如果需要将后续耗时步骤切换到指定池中执行，应显式调用 `thenApplyAsync(fn, executor)`。
3. **避免同池父子阻塞引发饥饿死锁**：假设某个线程池只有有限数量的工作线程，父任务占住工作线程后，把子任务提交回**同一个线程池**并立刻调用 `child.join()` 等待结果；当所有工作线程都被父任务占满时，子任务排在队列里永远得不到执行机会，形成线程池饥饿死锁。正确做法是用 `thenCompose` 将后续阶段异步衔接，让父任务算完后立即归还线程，或为父子任务划分不同线程池。

下面的订单聚合示例在独立 I/O 线程池中并行查询用户、库存与优惠券：优惠券下游抛出异常时走 `exceptionally` 降级为 `0` 元折扣，库存查询附加 `completeOnTimeout` 超时兜底，最后通过 `thenCombine` 合并视图：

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

            // 为库存查询设置超时兜底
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

输出：

```text
订单聚合结果: OrderView[user=Alice, stock=18, couponDiscount=0]
```

取值时 `join()` 与 `get()` 都会阻塞等待完成，区别在于 `get()` 抛出受检异常 `ExecutionException` 和 `InterruptedException`，而 `join()` 将原始异常包装为非受检的 `CompletionException`，在 Stream 管道和 Lambda 表达式中书写更紧凑。

### 异常恢复算子与超时边界

三种常用异常处理算子的触发时机与返回值能力如下：

| 算子 | 仅失败时触发 | 能否修改返回值 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `exceptionally(ex -> fallback)` | 是 | 能（返回同类型降级值） | 下游接口失败或超时后提供默认值兜底 |
| `handle((res, ex) -> ...)` | 否（成败皆进） | 能（可转为新类型 `U`） | 统一将正常结果与异常映射为响应包装对象 |
| `whenComplete((res, ex) -> ...)` | 否（成败皆进） | 不能（透传原结果或原异常） | 记录耗时指标、输出告警日志或释放上下文资源 |

在生产环境排查 `CompletableFuture` 异常与超时问题时，有三处边界容易踩坑：

- **异常包装层级**：异步回调收到的异常参数 `ex` 通常被外层包装为 `CompletionException`，按具体业务异常类型做分支判断前应先拆包检查 `ex.getCause()`。
- **`allOf` 不自动取消兄弟任务**：`CompletableFuture.allOf(f1, f2, ...)` 在某个子任务提前失败时不会自动中断仍在运行的其他子任务；如需“任一失败即止损”，要额外传递共享取消标志或协作中断信号。
- **`orTimeout` / `completeOnTimeout` 不中止底层 I/O**：超时算子只负责在超时点把 `CompletableFuture` 置为完成状态，让上游调用方尽快脱身，**并不会自动取消已经发出的网络请求或终止后台工作线程**。如果不给底层 HTTP 客户端连接/读取、JDBC 语句或 RPC 框架单独配置超时，工作线程仍会被慢下游持续占满。

## 习题

??? question "习题 1：推演 `ThreadPoolExecutor` 瞬间提交流向与无界队列隐患"

    现有一个自定义线程池：`corePoolSize = 2`，`maximumPoolSize = 4`，`workQueue = new ArrayBlockingQueue<>(2)`，拒绝策略为 `AbortPolicy`。假设瞬间连续提交 7 个各自耗时 10 秒的任务 `T1`～`T7`：

    1. 逐一说明 `T1` 到 `T7` 分别由哪类线程执行、进入队列还是被拒绝；
    2. 假如将 `workQueue` 改为无参构造的 `new LinkedBlockingQueue<>()`，上述 7 个任务以及持续到来的 100 万个任务会如何演化？`maximumPoolSize = 4` 还能起到扩容作用吗？

    ??? note "参考解答"

        1. **任务分配路径**：
           - `T1`、`T2`：当前线程数 `< corePoolSize (2)`，分别创建第 1、2 个核心线程立即执行；
           - `T3`、`T4`：核心线程已满，尝试入队 `ArrayBlockingQueue(2)` 成功，进入队列等待；
           - `T5`、`T6`：队列已满且当前线程数 `< maximumPoolSize (4)`，创建第 3、4 个临时非核心线程立即执行（此时 `T5`/`T6` 反而比早提交但仍在队中等待的 `T3`/`T4` 更早开始运行）；
           - `T7`：队列已满且线程数达到 `maximumPoolSize (4)`，触发 `AbortPolicy` 立即抛出 `RejectedExecutionException`。
        2. **改为无参 `LinkedBlockingQueue` 的后果**：
           - 无参 `LinkedBlockingQueue` 容量为 `Integer.MAX_VALUE`。前两个任务占满核心线程后，后续任务都会直接进入队列排队；
           - 因为队列几乎不会满，线程池始终不会触发创建非核心线程的分支，`maximumPoolSize = 4` 实际形同虚设；若提交速率长期高于处理速率，任务排队延迟和堆内存占用会持续增长直至 OOM。

??? question "习题 2：使用 `CompletableFuture.allOf` 实现容错批量分片查询"

    需要并行查询 4 个数据分片 `shard-1`～`shard-4`：

    1. 使用独立的自定义 `ThreadPoolExecutor` 执行查询（不占用 `ForkJoinPool.commonPool()`）；
    2. 模拟 `shard-3` 抛出运行时异常，要求每个分片附加 `300 ms` 超时控制并在失败时降级为 `"<shardId>:FALLBACK"`，且不影响其余分片；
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

        输出：

        ```text
        分片汇聚结果: [shard-1:OK, shard-2:OK, shard-3:FALLBACK, shard-4:OK]
        ```

        因为每个子 `CompletableFuture` 都各自绑定了 `.exceptionally(...)` 兜底，`allOf(...).join()` 不会因单个分片异常而提前抛错；等待 `allOf().join()` 返回时所有子任务均已完成，随后按原列表顺序映射 `CompletableFuture::join` 既能保持原始顺序，也不会再产生额外阻塞。

??? question "习题 3：诊断并修复线程池饥饿死锁"

    假设有一个固定单线程的 `ExecutorService singlePool`，下面这段代码调用 `bad.join()` 时会发生什么？

    ```java
    CompletableFuture<String> bad = CompletableFuture.supplyAsync(() -> {
        CompletableFuture<String> child = CompletableFuture.supplyAsync(
            () -> "child-step", singlePool
        );
        return "parent-step -> " + child.join(); // 在同一池内同步等待子任务
    }, singlePool);
    ```

    1. 解释为何调用 `bad.join()` 会永久卡死；
    2. 在继续复用同一个 `singlePool` 的前提下，改用非阻塞编排算子重写并运行验证。

    ??? note "参考解答"

        1. **饥饿死锁原因**：外层父任务占用了 `singlePool` 中唯一的工作线程，接着把子任务提交到同一个 `singlePool` 队列并立刻调用 `child.join()` 阻塞当前线程。子任务在队列中永远等不到空闲线程执行，父任务又因等待子任务完成而不会释放线程，形成线程池饥饿死锁（即使线程数扩展为 `N`，当 `N` 个并发请求同时进入父任务时同样会死锁）。
        2. **非阻塞修复实现**：改用 `thenCompose` 替代任务体内的同步 `join()`，父任务计算完自身阶段后立刻返回并释放工作线程，由 `CompletableFuture` 在同一线程恢复空闲后继续调度子任务：

        ```java title="Ex3StarvationFixDemo.java"
        import java.util.concurrent.ArrayBlockingQueue;
        import java.util.concurrent.CompletableFuture;
        import java.util.concurrent.ExecutorService;
        import java.util.concurrent.ThreadPoolExecutor;
        import java.util.concurrent.TimeUnit;

        public class Ex3StarvationFixDemo {
            public static void main(String[] args) {
                ExecutorService singlePool = new ThreadPoolExecutor(
                    1, 1, 0L, TimeUnit.MILLISECONDS,
                    new ArrayBlockingQueue<>(8),
                    Thread.ofPlatform().name("single-", 1).factory()
                );
                try {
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

        输出：

        ```text
        非阻塞串联结果: parent-step -> child-step
        ```

## 参考资料

- [Java SE 21 API — `java.util.concurrent.ThreadPoolExecutor`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ThreadPoolExecutor.html)
- [Java SE 21 API — `java.util.concurrent.ForkJoinPool`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ForkJoinPool.html)
- [Java SE 21 API — `java.util.concurrent.CompletableFuture`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/CompletableFuture.html)
- [Java SE 21 API — `java.util.concurrent.ExecutorService`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ExecutorService.html)
- [Java SE 21 API — `java.util.concurrent.Executors`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Executors.html)
- [Java SE 21 API — `java.util.concurrent.ScheduledThreadPoolExecutor`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ScheduledThreadPoolExecutor.html)
