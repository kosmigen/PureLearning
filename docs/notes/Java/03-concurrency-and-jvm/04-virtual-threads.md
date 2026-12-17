# 虚拟线程与结构化并发

四百个任务，每个都要等 40 毫秒。用20 个平台线程分批执行，即使忽略切换开销，也得分成 20 批。把每个任务交给一个虚拟线程，许多等待就可以同时发生。

现在把等待换成 40 毫秒的纯计算。四百份计算仍然要占用约 16 秒的 CPU 时间。开再多虚拟线程，也不会给机器多添一个核心。

## 任务在等什么，线程又在等什么

### 一个请求占用一个平台线程

平台线程通常由操作系统调度。如果一个请求的大部分时间都花在等数据库响应上，负责这个请求的平台线程在这期间也没法去接下一个任务。

1. 创建平台线程需要预留栈空间。按每个线程预留 1 MiB 估算，5,000 个线程会预留约 5 GiB 地址空间。实际驻留内存还取决于栈用到了多少。
2. 大量线程反复阻塞和唤醒时，调度和上下文切换也会占用 CPU。

可以用利特尔法则估算平均有多少请求还没结束。系统稳定时，平均在途请求数 $L$ 等于平均到达速率 $\lambda$ 乘以平均响应时间 $W$。

$$
L = \lambda \times W
$$

如果每秒到达 10,000 个请求，平均 0.2 秒后返回，系统里平均就有 2,000 个请求处在等待或执行中。

这些请求不一定同时用到 CPU。虚拟线程的一个用处，就是让大量等待中的任务共用较少的平台线程。

### 虚拟线程的 M:N 挂载与卸载机制

虚拟线程（Virtual Thread，JEP 444）由 JVM 在用户态调度管理，不再与操作系统线程 `1:1` 绑定，而是采用 **M:N 调度模型**：大量（数万乃至数百万）虚拟线程动态挂载到少量平台线程——称为**载体线程（Carrier Thread）**——上执行。

底层调度由 JDK 内置的一个 FIFO 模式 `ForkJoinPool` 负责。

- 载体线程池的默认并行度等于 `Runtime.getRuntime().availableProcessors()`，可通过系统属性 `-Djdk.virtualThreadScheduler.parallelism` 调整，最大载体线程数由 `-Djdk.virtualThreadScheduler.maxPoolSize`（默认 `256`）限制。
- 每个虚拟线程的执行状态由 JVM 内部的 **Continuation（续体）** 承载，其调用栈帧以轻量对象形式存放在 **Java 堆**中，初始仅占用数百字节，随调用深度按需扩缩容。
- 当虚拟线程执行 JDK 已适配的阻塞操作（如网络 Socket I/O、文件 I/O、`Thread.sleep`、`LockSupport.park`、`ReentrantLock.lock`、`BlockingQueue.take`、`Semaphore.acquire`、`Object.wait` 以外的大多数 JUC 阻塞点）时，JVM 会**自动卸载（Unmount）**该虚拟线程：将其当前栈帧复制到堆上的 Continuation 对象中，并立刻释放载体线程去执行队列里的下一个就绪虚拟线程。
- 当 I/O 事件就绪或定时到期时，调度器将虚拟线程重新提交至载体线程池，**重新挂载（Mount）**到任意空闲载体线程上恢复执行。同一虚拟线程在两次阻塞前后可能运行在不同的载体线程上，因此业务代码不应依赖底层载体线程的身份或亲和性。

```mermaid
flowchart LR
    VT1["虚拟线程 VT-1 (阻塞 I/O)"] -.->|"卸载栈帧至堆"| HEAP["Java 堆 Continuation 栈快照"]
    VT2["虚拟线程 VT-2 (就绪)"] -->|"挂载执行"| C1["载体线程 Carrier-1 (OS 线程)"]
    VT3["虚拟线程 VT-3 (就绪)"] -->|"挂载执行"| C2["载体线程 Carrier-2 (OS 线程)"]
    HEAP -.->|"I/O 就绪后重新调度"| POOL["FIFO ForkJoinPool 调度队列"]
    POOL -->|"分配空闲载体"| C1
    POOL -->|"分配空闲载体"| C2
```

### 平台线程与虚拟线程核心差异

| 对比维度 | 平台线程（Platform Thread） | 虚拟线程（Virtual Thread） |
| :--- | :--- | :--- |
| 底层映射 | 与 OS 内核线程 `1:1` 绑定 | JVM 用户态管理，与载体线程 `M:N` 映射 |
| 栈内存 | 需要预留原生线程栈空间 | 栈帧可存放在堆上的栈块里，按需增长 |
| 创建与切换成本 | 涉及系统调用与内核态切换，开销高 | 纯用户态对象分配与栈帧拷贝，微秒级创建与切换 |
| 守护线程属性 | 默认非守护，可由 `setDaemon` 修改 | **恒为守护线程**（`isDaemon() == true`），无法阻止 JVM 退出 |
| 线程优先级 | 可设置 `1`～`10` | 固定为 `Thread.NORM_PRIORITY`（`5`），调用 `setPriority` 无效 |
| 创建方式 | 可以在线程池里重复使用工作线程 | 通常一个任务创建一个虚拟线程 |
| 适用负载 | CPU 密集计算、固定资源隔离 | 高并发阻塞 I/O（HTTP、RPC、JDBC、消息队列消费） |

## JDK 21 创建 API 与工程使用原则

### 四种标准创建入口

JDK 21 在 `java.lang.Thread` 与 `java.util.concurrent.Executors` 中提供了简洁的虚拟线程构建器与执行器 API。

- **`Thread.startVirtualThread(Runnable)`**：最简快捷入口，直接启动一个匿名虚拟线程。
- **`Thread.ofVirtual()`**：返回 `Thread.Builder.OfVirtual`，支持链式配置命名规则（如 `.name("order-vt-", 0)` 自动递增编号）、未捕获异常处理器、`unstarted(Runnable)` 延迟启动以及生成 `ThreadFactory`（`.factory()`）。
- **`Executors.newVirtualThreadPerTaskExecutor()`**：为每个提交的任务启动一个全新的无界虚拟线程。自 JDK 19 起，`ExecutorService` 实现了 `AutoCloseable`，将其放入 `try-with-resources` 语句块时，`close()` 会自动等待所有已提交任务执行结束（行为等同于有序 `shutdown` + `awaitTermination`）。
- **`Thread.isVirtual()`**：在运行期判断任意 `Thread` 实例是否为虚拟线程，便于框架层做观测或分支适配。

### 为什么不池化虚拟线程：用 `Semaphore` 做并发限流

使用平台线程时，线程池同时承担了两项职责：**复用昂贵的线程对象**与**限制对下游资源的并发访问量**。切换至虚拟线程后，第一项职责已不再存在——创建一个虚拟线程的开销与创建一个普通 Java 对象接近，将其放进固定池不仅失去虚拟线程的弹性优势，还容易引入旧的 `ThreadLocal` 状态残留。

若需要保护下游数据库连接池、第三方限频 API 或内存缓冲（例如最多允许 20 个并发查询进入数据库），正确做法仍然是**每请求创建一个虚拟线程**，同时在访问受限资源的边界处使用 `java.util.concurrent.Semaphore` 实施并发度控制（`ReentrantLock` 与 `Semaphore` 原理见 [JUC 锁、AQS 与并发容器](02-juc-locks-and-collections.md)，传统线程池参数见 [线程池与 CompletableFuture](03-executors-and-async.md)）。

```java title="VirtualThreadBasicsDemo.java"
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;

public class VirtualThreadBasicsDemo {
    public static void main(String[] args) throws Exception {
        Thread platform = Thread.ofPlatform().name("pt-0").unstarted(() -> {});
        Thread virtual = Thread.ofVirtual().name("vt-0").unstarted(() -> {});

        System.out.println("platform: name=" + platform.getName()
                + ", isVirtual=" + platform.isVirtual()
                + ", isDaemon=" + platform.isDaemon()
                + ", priority=" + platform.getPriority());
        System.out.println("virtual : name=" + virtual.getName()
                + ", isVirtual=" + virtual.isVirtual()
                + ", isDaemon=" + virtual.isDaemon()
                + ", priority=" + virtual.getPriority());

        // 用 Semaphore 限制下游并发度（例如最多 3 个并发 DB 连接），而不是池化虚拟线程
        Semaphore downstreamLimit = new Semaphore(3);
        AtomicInteger active = new AtomicInteger();
        AtomicInteger peak = new AtomicInteger();

        try (ExecutorService executor = Executors.newVirtualThreadPerTaskExecutor()) {
            List<Future<String>> futures = new ArrayList<>();
            for (int i = 1; i <= 8; i++) {
                int taskId = i;
                futures.add(executor.submit(() -> {
                    downstreamLimit.acquire();
                    try {
                        int now = active.incrementAndGet();
                        peak.accumulateAndGet(now, Math::max);
                        Thread.sleep(Duration.ofMillis(30));
                        return "task-" + taskId + " (virtual=" + Thread.currentThread().isVirtual() + ")";
                    } finally {
                        active.decrementAndGet();
                        downstreamLimit.release();
                    }
                }));
            }
            System.out.println("completed tasks : " + futures.size());
            System.out.println("first result    : " + futures.get(0).get());
            System.out.println("peak concurrency: " + peak.get());
        }
    }
}
```

**输出**

```text
platform: name=pt-0, isVirtual=false, isDaemon=false, priority=5
virtual : name=vt-0, isVirtual=true, isDaemon=true, priority=5
completed tasks : 8
first result    : task-1 (virtual=true)
peak concurrency: 3
```

由于虚拟线程默认是守护线程，如果直接在 `main` 线程中用 `Thread.startVirtualThread(...)` 启动后台任务而不调用 `join()` 或通过 `try (var ex = Executors.newVirtualThreadPerTaskExecutor())` 等待，主线程返回后 JVM 会直接退出并终止未完成的虚拟线程。

## 高并发 I/O 场景优势与适用边界

### 把等待时间重叠起来

这里用 `Thread.sleep(40)` 代替一次阻塞等待，观察两组任务各要等多少轮。

两组各跑 400 个任务。一组共用 20 个平台线程，另一组每个任务都用一个虚拟线程。

```java title="VirtualThreadIoThroughputDemo.java"
import java.time.Duration;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

public class VirtualThreadIoThroughputDemo {
    private static final int TASK_COUNT = 400;
    private static final Duration IO_LATENCY = Duration.ofMillis(40);

    static long runTasks(ExecutorService executor) {
        AtomicInteger done = new AtomicInteger();
        long start = System.nanoTime();
        try (executor) {
            for (int i = 0; i < TASK_COUNT; i++) {
                executor.submit(() -> {
                    try {
                        Thread.sleep(IO_LATENCY);
                        done.incrementAndGet();
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                    }
                });
            }
        }
        long elapsedMs = (System.nanoTime() - start) / 1_000_000;
        if (done.get() != TASK_COUNT) {
            throw new IllegalStateException("Unexpected done count: " + done.get());
        }
        return elapsedMs;
    }

    public static void main(String[] args) {
        long fixedPoolMs = runTasks(Executors.newFixedThreadPool(20));
        long virtualMs = runTasks(Executors.newVirtualThreadPerTaskExecutor());

        System.out.println("tasks          : " + TASK_COUNT + " (40 ms blocking I/O each)");
        System.out.println("fixedPool(20)  : " + fixedPoolMs + " ms");
        System.out.println("virtualThreads : " + virtualMs + " ms");
    }
}
```

**一次输出**（耗时取决于机器和当时的负载）

```text
tasks          : 400 (40 ms blocking I/O each)
fixedPool(20)  : 896 ms
virtualThreads : 51 ms
```

用 20 个平台线程分批处理，单是等待就要花掉大约 800 毫秒。换成虚拟线程，许多等待可以重叠。这个程序用 `sleep` 模拟等待，没有服务器限流、网络拥塞或连接池排队，实际的 [HTTP 请求](../02-core-libraries/06-networking-and-http.md)还会受到这些条件限制。

### 哪些任务不太适合虚拟线程

- **纯 CPU 密集型计算**（加密哈希、矩阵乘法、视频编解码、大规模压缩）：任务执行期间几乎不触发卸载点，不仅无法从虚拟线程获得加速，还会在载体线程间增加无意义的调度开销。此类任务仍应交由与 CPU 核心数匹配的平台线程池或 `ForkJoinPool` 处理。
- **长时间紧密自旋循环**：JDK 21 的虚拟线程调度器以**协作式卸载**为主，尚未引入强制时间片抢占。如果某个虚拟线程陷入数秒的纯计算死循环，它会持续占据一个载体线程，拖慢同一调度器上其他虚拟线程的响应。
- **低并发、低延迟场景**：若服务本身并发连接数长期低于几十且无扩展压力，传统平台线程池已足够稳定，无需盲目迁移。

## `synchronized` 固定（Pinning）问题与 `ReentrantLock` 替代

### 为什么会发生载体线程固定

在 **JDK 21** 的虚拟线程实现中，绝大多数 JDK 阻塞 API 都支持将虚拟线程从载体线程卸载，但存在两类例外会导致虚拟线程被**固定（Pinned）**在当前载体线程上，直到阻塞解除才能释放载体。

1. **在 `synchronized` 方法或代码块内部执行阻塞操作**（例如在 `synchronized` 块中发起 HTTP/DB 请求、执行 `Thread.sleep` 或获取另一把阻塞锁）。原因在于 JDK 21 的 JVM 监视器（Object Monitor）在底层直接绑定到操作系统载体线程的身份标识，Continuation 无法在持有 Monitor 栈帧时安全卸载到堆上。
2. **在执行 JNI 本地方法或外部函数（Foreign Function）期间发生阻塞**。

如果临界区内只是极短的纯内存操作（如更新几个字段、读写一个 `Map`），虚拟线程根本不会在锁内阻塞，或者耗时在微秒级，这种短时固定通常对吞吐影响微乎其微。真正危险的是**长时间且跨 I/O 的 `synchronized` 临界区**：当并发到达的虚拟线程数量超过载体线程数时，所有载体线程全部被钉死在阻塞点上，不仅竞争同一把锁的任务串行化，连**完全无关的其他虚拟线程**也会因为没有空闲载体而集体停滞。

### 诊断工具与 `ReentrantLock` 改造

在 JDK 21 中，可通过以下两种方式发现应用及第三方依赖（如旧版 JDBC 驱动、连接池、日志组件）中的固定热点。

- **JVM 诊断参数**：启动时添加 `-Djdk.tracePinnedThreads=short`（仅打印固定点关键栈帧）或 `-Djdk.tracePinnedThreads=full`（打印完整调用栈），一旦发生固定即向标准输出打印诊断信息。
- **JFR 事件监控**：生产环境推荐使用低开销的 JDK Flight Recorder，关注 `jdk.VirtualThreadPinned` 事件（默认只记录持续超过 `20 ms` 的固定事件，见 [垃圾回收与性能诊断](06-gc-and-jvm-tuning.md)）。

修复方式是将跨阻塞 I/O 的 `synchronized` 替换为 `java.util.concurrent.locks.ReentrantLock`。`ReentrantLock` 基于 Java 层的 AQS 与 `LockSupport.park` 实现，阻塞与持锁期间不绑定 OS 载体线程，虚拟线程可以正常卸载并让出载体。

下面将载体线程数固定为 `2`（`-Djdk.virtualThreadScheduler.parallelism=2`），启动 `4` 个虚拟线程，**每个线程持有各自独立的锁**并阻塞 `80 ms`，直观察看 `synchronized` 固定与 `ReentrantLock` 卸载的区别。

```java title="PinningComparisonDemo.java"
import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.locks.ReentrantLock;

public class PinningComparisonDemo {
    private static void sleepQuietly(Duration d) {
        try {
            Thread.sleep(d);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    static long runScenario(boolean useSynchronized) throws InterruptedException {
        int workers = 4;
        CountDownLatch ready = new CountDownLatch(workers);
        long start = System.nanoTime();
        try (ExecutorService ex = Executors.newVirtualThreadPerTaskExecutor()) {
            for (int i = 0; i < workers; i++) {
                Object monitor = new Object();
                ReentrantLock lock = new ReentrantLock();
                ex.submit(() -> {
                    ready.countDown();
                    if (useSynchronized) {
                        synchronized (monitor) {
                            sleepQuietly(Duration.ofMillis(80));
                        }
                    } else {
                        lock.lock();
                        try {
                            sleepQuietly(Duration.ofMillis(80));
                        } finally {
                            lock.unlock();
                        }
                    }
                });
            }
            ready.await();
        }
        return (System.nanoTime() - start) / 1_000_000;
    }

    public static void main(String[] args) throws InterruptedException {
        // 运行参数: -Djdk.virtualThreadScheduler.parallelism=2 -Djdk.tracePinnedThreads=short
        long syncMs = runScenario(true);
        long lockMs = runScenario(false);
        System.out.println("synchronized (4 independent locks, 2 carriers): " + syncMs + " ms");
        System.out.println("ReentrantLock (4 independent locks, 2 carriers): " + lockMs + " ms");
    }
}
```

```bash
java -Djdk.virtualThreadScheduler.parallelism=2 -Djdk.tracePinnedThreads=short PinningComparisonDemo
```

**一次输出**（线程名、栈帧和耗时可能不同）

```text
VirtualThread[#20]/runnable@ForkJoinPool-1-worker-1 reason:MONITOR
    PinningComparisonDemo.lambda$runScenario$0(PinningComparisonDemo.java:28) <== monitors:1
synchronized (4 independent locks, 2 carriers): 178 ms
ReentrantLock (4 independent locks, 2 carriers): 85 ms
```

四个任务各用一把锁，彼此没有争抢。第一组的两个载体线程都陪着虚拟线程一起等，后两个任务只好再等一轮。第二组在 `sleep` 期间可以卸载，空出来的载体线程能继续接手别的任务。

> 这个现象和 JDK 版本有关。[JEP 491](https://openjdk.org/jeps/491) 在 JDK 24 改变了虚拟线程持有监视器时的行为。对照实验前先确认 `java -version`。

## `ThreadLocal` 内存风险与 `ScopedValue`

### 虚拟线程多了以后，ThreadLocal 占多少内存

在固定 200 个平台线程的旧服务中，开发者经常使用 `ThreadLocal` 实现两类需求：一是传递请求上下文（TraceId、用户身份、租户信息），二是缓存非线程安全或构造昂贵的对象（如 `SimpleDateFormat`、大型 `byte[]` 缓冲）。

进入数万甚至数十万虚拟线程时代后，传统 `ThreadLocal` 会暴露出明显缺陷。

1. **内存放大与缓存失效**：每个虚拟线程都拥有独立的 `ThreadLocalMap`，且虚拟线程用完即销毁而非复用。如果沿用“在 `ThreadLocal` 里缓存 64 KiB 缓冲区”的旧习惯，10 万个并发虚拟线程就会瞬间多占 `6.4 GiB` 堆内存，而且缓存命中率几乎为零。
2. **不受控的可变性与泄漏风险**：调用链上任何深层方法都可以调用 `ThreadLocal.set(...)` 篡改上游上下文。若缺少 `finally { tl.remove(); }`，在长生命周期线程或异步转发中还会拖长对象存活时间。
3. **`InheritableThreadLocal` 拷贝成本**：每派生一个子虚拟线程，JVM 都需要把父线程 `InheritableThreadLocal` 中的条目浅拷贝一份到子线程，导致大规模扇出（Fan-out）时的内存与 GC 压力激增。

在 JDK 21 正式 API 中，仍可遵循两条约束：禁止用 `ThreadLocal` 缓存昂贵大对象。

若某类任务完全不需要普通 `ThreadLocal`，甚至可以通过 `Thread.ofVirtual().allowSetThreadLocals(false)` 显式禁止（调用 `set` 将抛出 `UnsupportedOperationException`）。

### `ScopedValue`（JDK 21 预览特性，JEP 446）

针对不可变上下文的向下透传，JDK 21 引入了预览特性 `java.lang.ScopedValue`（需在编译与运行时添加 `--enable-preview`。该 API 历经多轮预览，已在 JDK 25 JEP 506 中正式定稿）。它把上下文值严格绑定到一段**有限的词法执行作用域**内。

| 特性维度 | `ThreadLocal` / `InheritableThreadLocal` | `ScopedValue`（JDK 21 预览） |
| :--- | :--- | :--- |
| 数据可变性 | 可变，任意下游代码可调用 `set` 覆盖 | **不可变**，只允许在内层作用域做遮蔽重绑定（Rebinding） |
| 生命周期边界 | 依赖人工 `remove()`，易遗漏导致内存泄漏 | 自动绑定到 `where(...).run/call(...)` 作用域，退出即失效 |
| 父子线程共享 | `InheritableThreadLocal` 逐条浅拷贝，开销 `O(k)` | 配合 `StructuredTaskScope` 零拷贝只读共享，开销 `O(1)` |
| 内存与优化 | 每个线程维护独立散列表 | 轻量单向链表节点，更利于 JIT 常量折叠与虚拟线程扩展 |

下面演示 `ScopedValue` 的链式绑定、嵌套作用域重绑定以及退出作用域后自动失效的行为（需使用 `javac --release 21 --enable-preview` 与 `java --enable-preview` 运行）。

```java title="ScopedValuePreviewDemo.java"
import java.lang.ScopedValue;

public class ScopedValuePreviewDemo {
    private static final ScopedValue<String> TRACE_ID = ScopedValue.newInstance();
    private static final ScopedValue<String> TENANT = ScopedValue.newInstance();

    static void handleRequest() {
        System.out.println("outer  -> trace=" + TRACE_ID.get() + ", tenant=" + TENANT.get());
        // 内层重绑定仅在内部作用域生效，退出后自动恢复外层值
        ScopedValue.where(TENANT, "internal-audit").run(() -> {
            System.out.println("inner  -> trace=" + TRACE_ID.get() + ", tenant=" + TENANT.get());
        });
        System.out.println("after  -> trace=" + TRACE_ID.get() + ", tenant=" + TENANT.get());
    }

    public static void main(String[] args) throws Exception {
        String summary = ScopedValue.where(TRACE_ID, "tr-9021")
                .where(TENANT, "acme-prod")
                .call(() -> {
                    handleRequest();
                    return TRACE_ID.get() + "@" + TENANT.get();
                });
        System.out.println("return -> " + summary);
        System.out.println("bound outside scope? " + TRACE_ID.isBound());
    }
}
```

在 JDK 21 下编译和运行这段预览代码时，两条命令都要加 `--enable-preview`。

```sh
javac --release 21 --enable-preview ScopedValuePreviewDemo.java
java --enable-preview ScopedValuePreviewDemo
```

```text
outer  -> trace=tr-9021, tenant=acme-prod
inner  -> trace=tr-9021, tenant=internal-audit
after  -> trace=tr-9021, tenant=acme-prod
return -> tr-9021@acme-prod
bound outside scope? false
```

在作用域之外调用 `TRACE_ID.get()` 会直接抛出 `NoSuchElementException`，因此调用前如果不确定是否已绑定，可使用 `isBound()` 或 `orElse("default")` 安全读取。

## `StructuredTaskScope` 结构化并发简介（JDK 21 预览）

### 传统 `ExecutorService` 的非结构化缺陷

当一个请求需要并行调用“查询用户信息”和“查询订单列表”两个下游接口时，如果使用传统的 `ExecutorService.submit()` 与 `Future.get()`，任务的生命周期与代码结构是割裂的。

- 若订单查询在第 `15 ms` 就快速失败抛出异常，而代码先阻塞在 `userFuture.get()` 上，父线程要白白多等用户查询完成才能感知失败；
- 即使先感知到失败并抛出异常，如果不手工逐个 `cancel(true)`，另一个已经发出的子任务依然会在后台继续运行，形成**线程泄漏（Thread Leak）**并浪费下游资源；
- 若父线程本身被外部超时中断，已提交到线程池的子任务不会自动联动中断；
- 线程转储（Thread Dump）中无法直观看到“谁派生了谁”的父子层级树。

### 结构化并发模型与两种内置关闭策略

**结构化并发（Structured Concurrency，JDK 21 预览特性，JEP 453）**借鉴结构化编程思想，要求：**如果一个任务拆分为多个并发子任务，那么这些子任务必须在同一个词法作用域（`try-with-resources`）内全部汇合或取消，绝不越界逃逸到父作用域之外。**

JDK 21 提供 `java.util.concurrent.StructuredTaskScope`（预览 API，需 `--enable-preview`），默认每个 `fork(...)` 都在一个新的虚拟线程中执行子任务，并内置两种高频协调策略。

1. **`StructuredTaskScope.ShutdownOnFailure`**（全成功聚合 / InvokeAll）：任意一个子任务失败抛出异常，作用域立刻取消其余尚未完成的子任务（通过中断其虚拟线程）。调用 `scope.join().throwIfFailed()` 汇合结果并向上传播首个异常。
2. **`StructuredTaskScope.ShutdownOnSuccess<T>`**（竞速取快 / InvokeAny）：只要第一个子任务成功返回结果，作用域立刻取消其余较慢的子任务。调用 `scope.join()` 后通过 `scope.result()` 获取胜出结果。

```mermaid
flowchart TD
    PARENT["父任务进入 try-with-resources 作用域"] -->|"fork()"| SUB1["子虚拟线程 1: fetchUser (40ms)"]
    PARENT -->|"fork()"| SUB2["子虚拟线程 2: fetchOrders (15ms 抛出异常)"]
    SUB2 -->|"触发 ShutdownOnFailure"| CANCEL["自动中断取消子虚拟线程 1"]
    CANCEL -->|"join() 快速返回"| THROW["throwIfFailed() 抛出 ExecutionException"]
    THROW -->|"close() 保证全部子线程终止"| EXIT["离开作用域，无孤儿线程泄漏"]
```

另外，进入 `StructuredTaskScope` 时，外层线程绑定的 `ScopedValue` 会自动向作用域内所有 `fork` 出的子虚拟线程零拷贝共享，并且通过 `jcmd <pid> Thread.dump_to_file -format=json` 生成的线程转储能够清晰呈现作用域的父子嵌套树。

```java title="StructuredTaskScopePreviewDemo.java"
import java.time.Duration;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.StructuredTaskScope;

public class StructuredTaskScopePreviewDemo {
    record Dashboard(String user, String orders) {}

    static String fetchUser() throws InterruptedException {
        Thread.sleep(Duration.ofMillis(40));
        return "Alice";
    }

    static String fetchOrders(boolean fail) throws InterruptedException {
        if (fail) {
            Thread.sleep(Duration.ofMillis(15));
            throw new IllegalStateException("order-service unavailable");
        }
        Thread.sleep(Duration.ofMillis(60));
        return "[ORD-101, ORD-102]";
    }

    static Dashboard loadDashboard(boolean failOrders) throws InterruptedException, ExecutionException {
        try (var scope = new StructuredTaskScope.ShutdownOnFailure()) {
            StructuredTaskScope.Subtask<String> userTask = scope.fork(StructuredTaskScopePreviewDemo::fetchUser);
            StructuredTaskScope.Subtask<String> orderTask = scope.fork(() -> fetchOrders(failOrders));

            scope.join().throwIfFailed();
            return new Dashboard(userTask.get(), orderTask.get());
        }
    }

    static String raceMirrors() throws InterruptedException, ExecutionException {
        try (var scope = new StructuredTaskScope.ShutdownOnSuccess<String>()) {
            scope.fork(() -> {
                Thread.sleep(Duration.ofMillis(90));
                return "mirror-slow";
            });
            scope.fork(() -> {
                Thread.sleep(Duration.ofMillis(20));
                return "mirror-fast";
            });
            scope.join();
            return scope.result();
        }
    }

    public static void main(String[] args) throws Exception {
        System.out.println("normal   : " + loadDashboard(false));
        try {
            loadDashboard(true);
        } catch (ExecutionException e) {
            System.out.println("failed   : " + e.getCause().getMessage());
        }
        System.out.println("fastest  : " + raceMirrors());
    }
}
```

在 JDK 21 下编译和运行这段预览代码时，两条命令都要加 `--enable-preview`。

```sh
javac --release 21 --enable-preview StructuredTaskScopePreviewDemo.java
java --enable-preview StructuredTaskScopePreviewDemo
```

```text
normal   : Dashboard[user=Alice, orders=[ORD-101, ORD-102]]
failed   : order-service unavailable
fastest  : mirror-fast
```

> `StructuredTaskScope` 与 `ScopedValue` 在 JDK 21 中均属于**预览 API**（需要启用 `--enable-preview` 且在后续版本中 API 签名存在小幅演进，例如 JDK 25 的 `StructuredTaskScope.open(...)` 工厂方法调整）。如果生产服务严格停留在 JDK 21 LTS 且不允许开启预览参数，应坚持使用正式 API `Executors.newVirtualThreadPerTaskExecutor()` 搭配 `Semaphore`、`CompletableFuture` 或显式取消逻辑。在允许预研或计划升级后续 LTS 的项目中，可提前按结构化并发的边界组织并发扇出代码。

## 注意事项

假设连接池只有 20 个连接，同时启动 400 个虚拟线程查询数据库，仍然只能有 20 个任务同时拿到连接。要限制下游并发量，可以在访问资源的位置用信号量设置上限。

这里讨论的是 JDK 21。普通虚拟线程已经可以直接使用，文中的 `ScopedValue` 和 `StructuredTaskScope` 实验需要额外的预览参数。

## 习题

??? question "习题 1　虚拟线程与下游限流的正确并发建模"

    某微服务升级到 JDK 21 后，研发人员准备将原本用于调用下游支付网关的固定线程池 `Executors.newFixedThreadPool(32)` 改为虚拟线程，于是写出了如下代码。

    ```java
    ExecutorService pool = Executors.newFixedThreadPool(32, Thread.ofVirtual().factory());
    ```

    1. 这段代码是否发挥了虚拟线程的设计意图？它试图解决的两个问题分别是什么？
    2. 如果业务既希望每个入站请求都在独立虚拟线程中处理，又必须把发往支付网关的并发连接数严格限制在 `32` 以内，应如何重构？
    3. 如果该服务中还有一个纯内存图像缩放任务（每次计算耗时 150 ms，无 I/O），是否应该一并迁到虚拟线程执行？为什么？

    ??? note "参考解答"

        1. **没有发挥虚拟线程的设计意图，属于典型的“池化虚拟线程”反模式**。旧的 `newFixedThreadPool(32)` 同时承担了“复用昂贵平台线程”和“限制并发访问量为 32”两个职责。换成虚拟线程后，线程创建和销毁极廉价，不再需要靠固定线程池复用虚拟线程，强行池化反而可能带来 `ThreadLocal` 状态残留，并把本可廉价等待的队列控制逻辑混杂在线程池内部。
        2. **正确重构方式**：使用 `Executors.newVirtualThreadPerTaskExecutor()` 为每个任务分配全新虚拟线程，再在调用支付网关的边界处使用 `new Semaphore(32)` 做并发度限流（进入前 `acquire()`，在 `finally` 中 `release()`）。当虚拟线程阻塞在 `semaphore.acquire()` 时，JVM 会自动将其从载体线程卸载，不消耗操作系统线程资源。
        3. **不应迁移到虚拟线程**。纯内存图像缩放属于 CPU 密集型计算，执行过程中不触发阻塞卸载点，无法通过虚拟线程提升吞吐。反而会长时间占用 `ForkJoinPool` 载体线程，造成同一载体池中其他 I/O 虚拟线程饥饿。CPU 密集型任务应继续使用与物理核心数相当的平台线程池隔离执行。

??? question "习题 2　诊断与修复 JDK 21 下的 `synchronized` 固定问题"

    一台 8 核机器用 JDK 21 运行网关，CPU 利用率不足 15%，吞吐量约 80 次/秒。刷新令牌时调用下游平均需要 100 ms。有人看了这段代码，认为已经找到了原因。

    ```java
    class TokenClient {
        private String cachedToken;
        private long expireAt;

        synchronized String getValidToken() {
            if (System.currentTimeMillis() >= expireAt) {
                cachedToken = fetchTokenOverHttp(); // 耗时约 100 ms 的同步 HTTP 调用
                expireAt = System.currentTimeMillis() + 60_000;
            }
            return cachedToken;
        }
    }
    ```

    1. 能从这段代码算出吞吐上限恰好是每秒 80 次吗？还缺哪些信息？
    2. 如何在本地和线上分别快速定位这类问题？
    3. 给出基于 `ReentrantLock` 的修复方案，并说明为什么对于仅包含几行内存读写的短 `synchronized` 块通常无需强行改写。

    ??? note "参考解答"

        1. 算不出来。相同实例上的同步方法会串行执行，而且令牌有效的 60 秒内通常不会再发请求。只有假设 8 个载体线程持续被相互独立、各耗时 100 ms 的调用占用，才有 `8 / 0.1 = 80` 这个粗略估计。还要查实例数量、缓存命中率、锁等待和下游调用次数。
        2. 先检查有没有发生固定，再看调用栈。
           - 测试/压测环境添加 JVM 参数 `-Djdk.tracePinnedThreads=short` 或 `full`，日志会直接输出触发 `reason:MONITOR` 的栈帧；
           - 线上环境通过 JFR（`jcmd <pid> JFR.start ...`）抓取 `jdk.VirtualThreadPinned` 事件，筛选耗时超过阈值的调用栈，对线上性能影响极低。
        3. 下面用 `ReentrantLock` 保护刷新过程。这样能减轻 JDK 21 在持有监视器时阻塞带来的固定问题。同一实例在同一时刻仍只刷新一次。

        ```java
        import java.util.concurrent.locks.ReentrantLock;

        class TokenClient {
            private final ReentrantLock lock = new ReentrantLock();
            private volatile String cachedToken;
            private volatile long expireAt;

            String getValidToken() {
                if (System.currentTimeMillis() < expireAt) {
                    return cachedToken;
                }
                lock.lock();
                try {
                    if (System.currentTimeMillis() >= expireAt) {
                        cachedToken = fetchTokenOverHttp();
                        expireAt = System.currentTimeMillis() + 60_000;
                    }
                    return cachedToken;
                } finally {
                    lock.unlock();
                }
            }

            private String fetchTokenOverHttp() {
                return "token-from-remote";
            }
        }
        ```

        只有几次内存读写的短同步块，不涉及长时间阻塞。可以先保留原来的锁，把精力放在真正占用载体线程的地方。

??? question "习题 3　结合 `ScopedValue` 与 `StructuredTaskScope` 透传链路追踪标识"

    使用 JDK 21 预览特性（`--enable-preview`），编写一段程序。

    1. 定义一个 `ScopedValue<String> TRACE_ID`，在入口处绑定 `"req-7788"`；
    2. 在 `aggregate()` 方法中使用 `StructuredTaskScope.ShutdownOnFailure` 并发 `fork` 两个模拟远程调用（`inventory` 耗时 30 ms，`pricing` 耗时 45 ms），在两个子任务内部直接读取 `TRACE_ID.get()` 并拼接返回；
    3. 说明相较于 `InheritableThreadLocal` + `Executors.newFixedThreadPool`，这套组合在上下文传播与故障取消上的两点核心改进。

    ??? note "参考解答"

        1. 参考实现（编译 `javac --release 21 --enable-preview`，运行 `java --enable-preview`）：

        ```java title="Exercise3ScopedAggregateDemo.java"
        import java.lang.ScopedValue;
        import java.time.Duration;
        import java.util.concurrent.ExecutionException;
        import java.util.concurrent.StructuredTaskScope;

        public class Exercise3ScopedAggregateDemo {
            private static final ScopedValue<String> TRACE_ID = ScopedValue.newInstance();

            static String callUpstream(String service, long latencyMs) throws InterruptedException {
                Thread.sleep(Duration.ofMillis(latencyMs));
                return service + "(trace=" + TRACE_ID.get() + ")";
            }

            static String aggregate() throws InterruptedException, ExecutionException {
                try (var scope = new StructuredTaskScope.ShutdownOnFailure()) {
                    var inventory = scope.fork(() -> callUpstream("inventory", 30));
                    var pricing = scope.fork(() -> callUpstream("pricing", 45));
                    scope.join().throwIfFailed();
                    return inventory.get() + " + " + pricing.get();
                }
            }

            public static void main(String[] args) throws Exception {
                String result = ScopedValue.where(TRACE_ID, "req-7788")
                        .call(Exercise3ScopedAggregateDemo::aggregate);
                System.out.println(result);
            }
        }
        ```

        **输出**

        ```text
        inventory(trace=req-7788) + pricing(trace=req-7788)
        ```

        2. **两点核心改进**：
           - **零拷贝且防泄漏的上下文共享**：`InheritableThreadLocal` 在复用线程池中无法自动更新父线程新值（池中线程早已创建完毕，必须依赖手动封装或 TransmittableThreadLocal），且需要拷贝整个表；`ScopedValue` 搭配 `StructuredTaskScope` 在子虚拟线程启动时直接以 `O(1)` 引用共享不可变绑定，离开外层作用域自动解绑，不会产生状态污染。
           - **确定性的失败取消与无孤儿线程**：传统 `ExecutorService` 中一个子任务抛出异常后另一个任务仍会在后台空跑；`ShutdownOnFailure` 在任一子任务失败时立即中断取消兄弟任务，并由 `try-with-resources` 的 `close()` 保证离开方法前所有子虚拟线程均已终止。

## 参考资料

- [JEP 444: Virtual Threads](https://openjdk.org/jeps/444)
- [Oracle JDK 21 Documentation: Virtual Threads](https://docs.oracle.com/en/java/javase/21/core/virtual-threads.html)
- [JDK 21 API: `java.lang.Thread`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Thread.html)
- [JEP 446: Scoped Values (Preview)](https://openjdk.org/jeps/446)
- [JEP 453: Structured Concurrency (Preview)](https://openjdk.org/jeps/453)
- [JEP 491: Synchronize Virtual Threads without Pinning](https://openjdk.org/jeps/491)
