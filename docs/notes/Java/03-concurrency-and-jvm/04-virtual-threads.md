# 虚拟线程与结构化并发

在高并发 I/O 服务中，平台线程与操作系统线程的 1:1 绑定关系常常限制系统的并发上限。本文基于 JDK 21 LTS，介绍虚拟线程的 M:N 调度模型、创建 API 与并发限流实践、`synchronized` 固定（Pinning）诊断与替换，以及线程上下文传递与结构化并发机制。虚拟线程（JEP 444）在 JDK 21 中已正式发布，可直接用于生产环境；`ScopedValue`（JEP 446）与 `StructuredTaskScope`（JEP 453）在 JDK 21 仍处于预览阶段，编译和运行时均需添加 `--enable-preview`。

## 平台线程瓶颈与虚拟线程调度模型

### 平台线程的资源限制与利特尔法则

传统 Java 平台线程直接映射到操作系统内核线程。当业务采用“每请求一线程”模型处理数据库查询、RPC 或外部 HTTP 调用时，请求的大部分耗时都消耗在网络等待上，但对应的平台线程在此期间只能处于阻塞状态，无法服务其他请求。

并发连接数扩大后，平台线程会从两个方面触及系统瓶颈：

1. **线程栈内存开销**：每个平台线程需要预留原生调用栈空间。按默认约 1 MiB 估算，创建 5,000 个平台线程会预留约 5 GiB 虚拟地址空间，随着调用深度增长，实际提交的物理页也会持续抬高进程内存占用。
2. **内核调度与上下文切换开销**：大量线程频繁阻塞和唤醒时，内核态与用户态切换以及 CPU 缓存失效会消耗可观的处理器时间。

系统在稳态下需要同时承载的并发请求数，可以用利特尔法则（Little's Law）估算——平均在途请求数 $L$ 等于平均到达速率 $\lambda$ 乘以平均响应时间 $W$：

$$
L = \lambda \times W
$$

例如，服务每秒接收 10,000 个请求，平均响应时间为 0.2 秒，那么任意时刻平均有 2,000 个请求处于在途状态。如果每个请求主要在等待下游 I/O 返回，系统真正需要的是足够多的轻量执行单元来承载这些等待，而不是 2,000 个高成本的操作系统线程。反过来，若任务本身是 40 毫秒的纯 CPU 计算，400 份计算无论分配给多少线程，总计算量依然需要约 16 秒的 CPU 时间，虚拟线程不会增加处理器的计算能力。

### M:N 载体线程与 Continuation 卸载机制

虚拟线程（Virtual Thread，JEP 444）由 JVM 在用户态统一调度，不再与操作系统线程 `1:1` 绑定，而是采用 **M:N 调度模型**：大量（数万乃至数百万）虚拟线程动态挂载到少量平台线程——称为**载体线程（Carrier Thread）**——上执行。

底层调度由 JDK 内置的 FIFO 模式 `ForkJoinPool` 负责：

- 载体线程池的默认并行度等于 `Runtime.getRuntime().availableProcessors()`，可通过 `-Djdk.virtualThreadScheduler.parallelism` 调整，最大载体线程数由 `-Djdk.virtualThreadScheduler.maxPoolSize`（默认 `256`）限制；
- 每个虚拟线程的执行状态保存在 JVM 内部的 **Continuation（续体）** 中，其调用栈帧以轻量对象形式存放在 **Java 堆**中，初始仅占用数百字节，随调用深度按需扩缩容；
- 当虚拟线程执行 JDK 已适配的阻塞操作（如网络 Socket I/O、文件 I/O、`Thread.sleep`、`LockSupport.park`、`ReentrantLock.lock`、`BlockingQueue.take`、`Semaphore.acquire` 等）时，JVM 会**自动卸载（Unmount）**该虚拟线程：将其当前栈帧保存到堆上的 Continuation 对象中，并立刻释放载体线程去执行队列里的下一个就绪虚拟线程；
- 当 I/O 事件就绪或定时到期时，调度器将虚拟线程重新提交至载体线程池，**重新挂载（Mount）**到任意空闲载体线程上恢复执行。同一虚拟线程在两次阻塞前后可能运行在不同的载体线程上，业务代码不应依赖底层载体线程的身份或 CPU 亲和性。

```mermaid
flowchart LR
    VT1["虚拟线程 VT-1 (阻塞 I/O)"] -.->|"卸载栈帧至堆"| HEAP["Java 堆 Continuation 栈快照"]
    VT2["虚拟线程 VT-2 (就绪)"] -->|"挂载执行"| C1["载体线程 Carrier-1 (OS 线程)"]
    VT3["虚拟线程 VT-3 (就绪)"] -->|"挂载执行"| C2["载体线程 Carrier-2 (OS 线程)"]
    HEAP -.->|"I/O 就绪后重新调度"| POOL["FIFO ForkJoinPool 调度队列"]
    POOL -->|"分配空闲载体"| C1
    POOL -->|"分配空闲载体"| C2
```

### 平台线程与虚拟线程对比

| 对比维度 | 平台线程（Platform Thread） | 虚拟线程（Virtual Thread） |
| :--- | :--- | :--- |
| 底层映射 | 与 OS 内核线程 `1:1` 绑定 | JVM 用户态管理，与载体线程 `M:N` 映射 |
| 栈内存 | 预留固定上限的原生线程栈空间 | 栈帧作为堆上栈块存储，按需动态扩缩 |
| 创建与切换成本 | 涉及系统调用与内核调度，成本较高 | 用户态对象分配与栈帧拷贝，微秒级创建与切换 |
| 守护线程属性 | 默认非守护，可通过 `setDaemon` 修改 | 恒为守护线程（`isDaemon() == true`），无法阻止 JVM 退出 |
| 线程优先级 | 可设置 `1`～`10` | 固定为 `Thread.NORM_PRIORITY`（`5`），调用 `setPriority` 无效 |
| 复用策略 | 通过线程池长期复用工作线程 | 通常为每个任务创建新虚拟线程，无需池化 |
| 适用负载 | CPU 密集计算、固定资源隔离 | 高并发阻塞 I/O（HTTP、RPC、JDBC、消息消费） |

## JDK 21 虚拟线程 API 与并发限流

### 常用创建与执行入口

JDK 21 在 `java.lang.Thread` 与 `java.util.concurrent.Executors` 中提供了创建和管理虚拟线程的标准入口：

- **`Thread.startVirtualThread(Runnable)`**：直接启动一个匿名虚拟线程，适合轻量一次性任务；
- **`Thread.ofVirtual()`**：返回 `Thread.Builder.OfVirtual`，支持链式配置递增命名规则（如 `.name("order-vt-", 0)`）、未捕获异常处理器、延迟启动（`unstarted(Runnable)`）以及生成 `ThreadFactory`（`.factory()`）；
- **`Executors.newVirtualThreadPerTaskExecutor()`**：为每个提交的任务启动一个独立虚拟线程。自 JDK 19 起，`ExecutorService` 实现了 `AutoCloseable`，配合 `try-with-resources` 使用时，`close()` 会等待所有已提交任务结束（行为相当于有序 `shutdown` 加 `awaitTermination`）；
- **`Thread.isVirtual()`**：在运行期检查任意 `Thread` 实例是否为虚拟线程，方便框架层做监控埋点或路径分支。

### 为什么不池化虚拟线程：以 `Semaphore` 保护下游

在平台线程时代，线程池同时承担两项职责：**复用昂贵的线程对象**与**限制下游资源的并发访问量**。切换到虚拟线程后，创建线程的开销已经接近普通对象，继续把虚拟线程放进固定大小线程池不仅失去弹性并发的优势，还容易残留 `ThreadLocal` 上下文状态。

另一方面，虚拟线程并不会扩大下游系统的容量。假设数据库连接池只有 20 个连接，即使同时启动 400 个虚拟线程查库，同一时刻仍只能有 20 个任务拿到连接。若要保护数据库连接池、限频外部接口或固定大小的内存缓冲，应当保留“每任务一个虚拟线程”的模式，而在访问受限资源的边界处通过 `java.util.concurrent.Semaphore` 实施并发度控制（`ReentrantLock` 与 `Semaphore` 的底层机制见 [JUC 锁、AQS 与并发容器](02-juc-locks-and-collections.md)，传统线程池参数配置见 [线程池与 CompletableFuture](03-executors-and-async.md)）：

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

输出：

```text
platform: name=pt-0, isVirtual=false, isDaemon=false, priority=5
virtual : name=vt-0, isVirtual=true, isDaemon=true, priority=5
completed tasks : 8
first result    : task-1 (virtual=true)
peak concurrency: 3
```

由于虚拟线程始终是守护线程，如果在 `main` 线程中仅用 `Thread.startVirtualThread(...)` 启动后台任务而不调用 `join()` 或使用 `try-with-resources` 等待执行器关闭，主线程返回后 JVM 会立刻退出并中止尚未完成的虚拟线程。

## 高并发 I/O 吞吐特征与适用边界

### 阻塞等待重叠实验

下面的实验用 `Thread.sleep(40)` 模拟每次 40 毫秒的阻塞 I/O 等待，对比 400 个任务在 20 线程固定平台线程池与每任务虚拟线程执行器下的总耗时：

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

典型输出（具体数值随运行环境波动）：

```text
tasks          : 400 (40 ms blocking I/O each)
fixedPool(20)  : 896 ms
virtualThreads : 51 ms
```

20 个平台线程处理 400 个各耗时 40 毫秒的任务，至少要分成 20 轮串行等待，总耗时在 800 毫秒以上；虚拟线程将这 400 段等待重叠在同一次时间窗口内完成，总耗时只比单次等待略多。实际发起 [HTTP 请求](../02-core-libraries/06-networking-and-http.md) 时，整体吞吐还会受到对端限流、网络拥塞和本地连接池排队的共同制约。

### 不适合使用虚拟线程的负载

虚拟线程改善的是高并发阻塞 I/O 的吞吐，而不是单任务计算速度。遇到以下几类负载时，通常应保留平台线程池：

- **纯 CPU 密集型计算**（加密哈希、矩阵乘法、音视频编解码、大块数据压缩）：任务运行期间几乎不触发卸载点，切换为虚拟线程既不能缩短总耗时，还会多出一层调度开销，仍应交由规模与 CPU 核心数匹配的平台线程池或 `ForkJoinPool` 隔离执行；
- **长时间紧密循环计算**：JDK 21 的虚拟线程调度以协作式卸载为主，不进行时间片抢占。若某个虚拟线程持续执行数秒不间断的纯计算循环，它会一直占用当前载体线程，拉长同一调度池中其他虚拟线程的排队延迟；
- **低并发、无扩展压力的服务**：如果系统的峰值并发长期只有几十个连接，传统平台线程池足够简单稳定，不必为了追新盲目迁移。

## `synchronized` 固定问题与 `ReentrantLock` 替代

### 载体线程固定的触发条件

在 JDK 21 的虚拟线程实现中，绝大多数 JDK 阻塞 API 都会正常卸载虚拟线程，但遇到两种情况时，虚拟线程会被**固定（Pinned）**在当前载体线程上，直到阻塞结束才能释放载体：

1. **在 `synchronized` 方法或代码块内部执行阻塞操作**（例如在 `synchronized` 块里发起 HTTP/DB 请求、调用 `Thread.sleep` 或阻塞获取另一把锁）。在 JDK 21 中，JVM 的对象监视器（Object Monitor）在底层直接记录操作系统载体线程的身份，Continuation 无法在持有监视器栈帧时安全卸载到堆上。
2. **在执行 JNI 本地方法或外部函数（Foreign Function）期间发生阻塞**。

如果 `synchronized` 临界区内只是几行纯内存读写（例如更新计数或操作内存 `Map`），虚拟线程不会在锁内长时间阻塞，这类极短的持有通常不会对吞吐造成明显影响。真正需要排查的是**跨阻塞 I/O 的长耗时 `synchronized` 临界区**：当同时进入该路径的虚拟线程数量超过载体线程总数时，所有载体线程会被全部占满，不仅竞争同一把锁的任务串行化，连完全不涉及该锁的其他虚拟线程也会因为无可用载体线程而集体停滞。

### 诊断手段与 `ReentrantLock` 改造

在 JDK 21 中，可通过两种手段定位业务代码或第三方依赖（如旧版 JDBC 驱动、连接池、日志组件）中的固定热点：

- **JVM 诊断参数**：压测或本地复现时添加 `-Djdk.tracePinnedThreads=short`（仅打印触发固定的关键栈帧）或 `-Djdk.tracePinnedThreads=full`（打印完整调用栈），发生固定时会直接输出到标准输出；
- **JFR 事件监控**：生产环境优先使用低开销的 JDK Flight Recorder，关注 `jdk.VirtualThreadPinned` 事件（默认记录持续超过 `20 ms` 的固定，采集方式见 [垃圾回收与性能诊断](06-gc-and-jvm-tuning.md)）。

修复跨 I/O 固定问题的直接方式，是将 `synchronized` 替换为 `java.util.concurrent.locks.ReentrantLock`。`ReentrantLock` 基于 Java 层的 AQS 与 `LockSupport.park` 实现，阻塞和持锁期间不绑定操作系统载体线程，虚拟线程可以正常卸载。

下面的对照实验把载体线程并行度限制为 `2`（`-Djdk.virtualThreadScheduler.parallelism=2`），启动 `4` 个虚拟线程，**每个线程持有各自独立的锁**并阻塞 `80 ms`，观察 `synchronized` 固定与 `ReentrantLock` 卸载在耗时上的差别：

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

编译并附带载体并行度与固定追踪参数运行：

```sh
javac --release 21 PinningComparisonDemo.java
java -Djdk.virtualThreadScheduler.parallelism=2 -Djdk.tracePinnedThreads=short PinningComparisonDemo
```

典型输出（线程编号、载体线程名与耗时随运行环境波动）：

```text
VirtualThread[#20]/runnable@ForkJoinPool-1-worker-1 reason:MONITOR
    PinningComparisonDemo.lambda$runScenario$0(PinningComparisonDemo.java:28) <== monitors:1
synchronized (4 independent locks, 2 carriers): 178 ms
ReentrantLock (4 independent locks, 2 carriers): 85 ms
```

四个任务各自持有独立锁，彼此并无锁竞争。使用 `synchronized` 时，前两个虚拟线程在 `sleep` 期间把仅有的两个载体线程全部钉住，后两个任务只能等前一批结束再运行，总耗时接近两轮（约 160 ms 以上）；换成 `ReentrantLock` 后，四个任务在 `sleep` 期间都能卸载让出载体线程，一轮即可全部完成。

> 监视器固定行为与 JDK 版本直接相关。[JEP 491](https://openjdk.org/jeps/491) 已在 JDK 24 中重构了对象监视器实现，使虚拟线程在 `synchronized` 块内阻塞时也能卸载。复现该现象或评估升级收益前，先用 `java -version` 确认实际运行时版本。

## `ThreadLocal` 内存开销与 `ScopedValue`

### 大规模虚拟线程下的 `ThreadLocal` 风险

在固定 200 个平台线程的传统服务中，`ThreadLocal` 常被用于两类用途：向下透传请求上下文（TraceId、用户身份、租户标识），以及缓存非线程安全或创建成本较高的对象（如 `SimpleDateFormat`、大型 `byte[]` 缓冲）。

当并发执行单元扩展到数万甚至数十万虚拟线程后，传统 `ThreadLocal` 会带来三方面负担：

1. **内存放大与缓存失效**：每个虚拟线程都维护独立的 `ThreadLocalMap`，并且用完即销毁。如果仍沿用“在 `ThreadLocal` 中缓存 64 KiB 缓冲区”的写法，10 万个并发虚拟线程就会额外占用约 `6.4 GiB` 堆内存，而且对象几乎没有复用机会。
2. **可变状态与清理疏漏**：调用链中任意深层方法都能调用 `set(...)` 修改上游放入的值；一旦遗漏 `finally { tl.remove(); }`，就会延长无用对象的存活时间。
3. **`InheritableThreadLocal` 的扇出拷贝开销**：每派生一个子虚拟线程，JVM 都必须把父线程 `InheritableThreadLocal` 中的条目逐一浅拷贝到子线程，大规模并行扇出时会明显抬高内存分配与 GC 压力。

在 JDK 21 正式 API 范围内继续使用 `ThreadLocal` 时，不要再用它缓存大对象或重量级工具实例，仅用于轻量请求上下文时也务必在 `finally` 中及时 `remove()`。若某类虚拟线程明确不需要普通 `ThreadLocal`，可在构造时调用 `Thread.ofVirtual().allowSetThreadLocals(false)` 禁止写入（后续调用 `set` 将抛出 `UnsupportedOperationException`）。

### 作用域值 `ScopedValue`（JDK 21 预览）

为解决不可变上下文的向下透传问题，JDK 21 引入了预览特性 `java.lang.ScopedValue`（JEP 446，需启用 `--enable-preview`；该特性经多轮预览后已在 JDK 25 JEP 506 中正式发布）。`ScopedValue` 将上下文值绑定到明确的词法作用域，离开作用域后自动解绑。

| 对比维度 | `ThreadLocal` / `InheritableThreadLocal` | `ScopedValue`（JDK 21 预览） |
| :--- | :--- | :--- |
| 数据可变性 | 可变，任意下游代码均可调用 `set` 覆盖 | 不可变，仅允许在内层作用域做遮蔽重绑定（Rebinding） |
| 生命周期边界 | 依赖人工 `remove()`，遗漏容易造成对象滞留 | 绑定在 `where(...).run/call(...)` 作用域内，退出即失效 |
| 父子线程共享 | `InheritableThreadLocal` 逐条浅拷贝，开销 `O(k)` | 配合 `StructuredTaskScope` 零拷贝只读共享，开销 `O(1)` |
| 底层结构与优化 | 每线程维护独立散列表 | 轻量单向链表节点，利于 JIT 优化与海量虚拟线程扩展 |

下面的示例演示 `ScopedValue` 的链式绑定、内层重绑定以及退出作用域后的自动解绑行为：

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

在 JDK 21 下编译与运行预览特性代码时，两条命令都需要带上 `--enable-preview`：

```sh
javac --release 21 --enable-preview ScopedValuePreviewDemo.java
java --enable-preview ScopedValuePreviewDemo
```

输出：

```text
outer  -> trace=tr-9021, tenant=acme-prod
inner  -> trace=tr-9021, tenant=internal-audit
after  -> trace=tr-9021, tenant=acme-prod
return -> tr-9021@acme-prod
bound outside scope? false
```

在未绑定的作用域之外直接调用 `TRACE_ID.get()` 会抛出 `NoSuchElementException`。如果不确定当前调用栈是否已绑定上下文，可先检查 `isBound()` 或使用 `orElse("default")` 读取默认值。

## 结构化并发与 `StructuredTaskScope`（JDK 21 预览）

### 传统 `ExecutorService` 的生命周期隐患

当一个入口请求需要并行调用“查询用户信息”和“查询订单列表”两个下游接口时，使用传统的 `ExecutorService.submit()` 与 `Future.get()` 容易使子任务生命周期与代码结构脱节：

- 如果订单查询在第 15 ms 就快速失败抛出异常，而主线程先阻塞在 `userFuture.get()` 上，就需要白白等待用户查询完成后才能感知这次失败；
- 即使先捕获到失败并抛出异常，若未手工逐一 `cancel(true)`，其他已经发出的子任务仍会在后台继续运行，形成**线程泄漏（Thread Leak）**并浪费下游配额；
- 当父线程因外部超时被中断时，已经提交到线程池的子任务不会自动联动取消；
- 常规线程转储中看不到“父任务派生子任务”的层级归属，排查卡死链路较费力。

### `StructuredTaskScope` 与内置关闭策略

**结构化并发（Structured Concurrency，JDK 21 预览特性，JEP 453）**将结构化控制的约束引入并发编程：如果一个任务拆分为多个并发子任务，这些子任务必须在同一个词法作用域（`try-with-resources`）内全部汇合或取消，不能越过边界继续存活。

JDK 21 的 `java.util.concurrent.StructuredTaskScope` 默认为每次 `fork(...)` 创建一个虚拟线程，并内置两种常用协调策略：

1. **`StructuredTaskScope.ShutdownOnFailure`**（全成功聚合）：任意一个子任务抛出异常，作用域立刻通过中断取消其余尚未完成的子任务；调用 `scope.join().throwIfFailed()` 汇合结果并向上传播首个异常。
2. **`StructuredTaskScope.ShutdownOnSuccess<T>`**（竞速取快）：只要第一个子任务成功返回结果，作用域立刻取消其余较慢的子任务；调用 `scope.join()` 后通过 `scope.result()` 获取胜出结果。

```mermaid
flowchart TD
    PARENT["父任务进入 try-with-resources 作用域"] -->|"fork()"| SUB1["子虚拟线程 1: fetchUser (40ms)"]
    PARENT -->|"fork()"| SUB2["子虚拟线程 2: fetchOrders (15ms 抛出异常)"]
    SUB2 -->|"触发 ShutdownOnFailure"| CANCEL["自动中断取消子虚拟线程 1"]
    CANCEL -->|"join() 快速返回"| THROW["throwIfFailed() 抛出 ExecutionException"]
    THROW -->|"close() 等待全部子线程终止"| EXIT["离开作用域，无孤儿线程残留"]
```

进入 `StructuredTaskScope` 后，外层绑定的 `ScopedValue` 会自动向作用域内所有 `fork` 出的子虚拟线程零拷贝共享；同时，使用 `jcmd <pid> Thread.dump_to_file -format=json` 导出的线程转储会按作用域保留父子嵌套结构。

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

同样需要在编译与运行时附带 `--enable-preview`：

```sh
javac --release 21 --enable-preview StructuredTaskScopePreviewDemo.java
java --enable-preview StructuredTaskScopePreviewDemo
```

输出：

```text
normal   : Dashboard[user=Alice, orders=[ORD-101, ORD-102]]
failed   : order-service unavailable
fastest  : mirror-fast
```

> 在 JDK 21 LTS 中，普通虚拟线程已正式稳定可用，而 `StructuredTaskScope` 与 `ScopedValue` 仍属于预览 API，且在后续版本中存在接口调整（例如 JDK 25 中 `StructuredTaskScope.open(...)` 的工厂方法演进）。如果生产环境停留在 JDK 21 且不启用 `--enable-preview`，应使用正式 API `Executors.newVirtualThreadPerTaskExecutor()` 配合 `Semaphore`、`CompletableFuture` 或显式取消逻辑；在预研或计划升级后续版本的代码中，可以先按结构化边界组织并发扇出。

## 习题

??? question "习题 1：虚拟线程与下游限流的并发建模"

    某微服务升级到 JDK 21 后，研发人员准备将原本用于调用下游支付网关的固定线程池 `Executors.newFixedThreadPool(32)` 改为虚拟线程，于是写出了如下代码：

    ```java
    ExecutorService pool = Executors.newFixedThreadPool(32, Thread.ofVirtual().factory());
    ```

    1. 这段代码是否符合虚拟线程的设计意图？原来的固定线程池承担了哪两项职责？
    2. 如果业务既希望每个入站请求都在独立虚拟线程中处理，又必须把发往支付网关的并发连接数限制在 `32` 以内，应如何重构？
    3. 如果该服务中还有一个纯内存图像缩放任务（每次计算耗时 150 ms，无 I/O），是否应该一并迁到虚拟线程执行？说明原因。

    ??? note "参考解答"

        1. 这段代码属于“池化虚拟线程”的反模式，背离了虚拟线程的设计初衷。原来的 `newFixedThreadPool(32)` 同时承担了“复用昂贵的平台线程”和“把下游并发访问量限制在 32”两项职责。换成虚拟线程后，线程创建和销毁成本已经很低，不再需要固定池复用；强行池化反而可能残留 `ThreadLocal` 状态，并把本可廉价并发等待的任务积压在池队列中。
        2. 应改用 `Executors.newVirtualThreadPerTaskExecutor()` 为每个任务创建独立虚拟线程，并在调用支付网关的边界处配合 `new Semaphore(32)` 做并发限流（进入前调用 `acquire()`，在 `finally` 中调用 `release()`）。虚拟线程阻塞在 `semaphore.acquire()` 时会自动从载体线程卸载，不占操作系统线程资源。
        3. 不应迁到虚拟线程。纯内存图像缩放是 CPU 密集型计算，执行期间没有阻塞卸载点，虚拟线程无法提高吞吐，反而会长时间占用 `ForkJoinPool` 载体线程，造成同一调度池中的其他 I/O 虚拟线程等待饥饿。这类任务应继续放在与 CPU 核心数匹配的平台线程池中隔离运行。

??? question "习题 2：诊断与修复 JDK 21 下的 `synchronized` 固定问题"

    一台 8 核机器运行基于 JDK 21 虚拟线程的网关服务，压测时发现 CPU 利用率不足 15%，吞吐量徘徊在每秒 80 次左右。刷新令牌的下游 HTTP 调用平均耗时 100 ms。排查时看到了如下代码：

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

    1. 仅凭这段代码能断定吞吐上限恰好是每秒 80 次吗？还需要核实哪些运行期信息？
    2. 在测试环境和生产环境分别应如何定位这类固定热点？
    3. 给出基于 `ReentrantLock` 的改写方案，并说明为什么仅包含几行内存读写的短 `synchronized` 块通常不必急着替换。

    ??? note "参考解答"

        1. 不能直接断定。如果所有请求共享同一个 `TokenClient` 实例，同步方法会串行化，但令牌在 60 秒有效期内命中缓存时并不会每次都发 HTTP 请求。只有在“8 个载体线程持续被多个相互独立、每次耗时 100 ms 的固定调用全部占满”这一假设下，才会得到 `8 / 0.1 = 80` 次/秒的粗略估算。实际排查还需核实 `TokenClient` 实例数量（如是否按租户分实例）、缓存命中率、锁等待时长与真实下游请求频次。
        2. 定位步骤分为测试复现与线上观测：
           - 测试或压测环境添加 `-Djdk.tracePinnedThreads=short`（或 `full`），日志会打印触发 `reason:MONITOR` 的固定调用栈；
           - 生产环境通过 JFR（如 `jcmd <pid> JFR.start settings=profile duration=60s filename=/tmp/diag.jfr`）采集 `jdk.VirtualThreadPinned` 事件，筛查持续时间较长的固定栈帧，对线上性能影响很小。
        3. 可用 `ReentrantLock` 搭配 `volatile` 双重检查改写刷新逻辑，既避免 JDK 21 持监视器阻塞导致的载体固定，又保证单个实例同一时刻只刷新一次：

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

        仅做几次内存读写的短 `synchronized` 块不会在锁内执行耗时阻塞，占用载体线程的时间处于纳秒到微秒级，通常可以先保持原样，优先改造跨 I/O 或锁内等待的代码路径。

??? question "习题 3：结合 `ScopedValue` 与 `StructuredTaskScope` 透传链路标识"

    使用 JDK 21 预览特性（`--enable-preview`）编写一个完整程序：

    1. 定义 `ScopedValue<String> TRACE_ID`，在入口处绑定 `"req-7788"`；
    2. 在 `aggregate()` 方法中使用 `StructuredTaskScope.ShutdownOnFailure` 并发 `fork` 两个模拟远程调用（`inventory` 耗时 30 ms，`pricing` 耗时 45 ms），在子任务内部读取 `TRACE_ID.get()` 并拼接返回；
    3. 对比 `InheritableThreadLocal` 搭配 `Executors.newFixedThreadPool`，说明这套组合在上下文传播与故障取消上的优势。

    ??? note "参考解答"

        1. 参考实现（使用 `javac --release 21 --enable-preview` 编译，`java --enable-preview` 运行）：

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

        输出：

        ```text
        inventory(trace=req-7788) + pricing(trace=req-7788)
        ```

        2. 相比 `InheritableThreadLocal` 加固定线程池的改进主要体现在两处：
           - **零拷贝且自动解绑的上下文共享**：复用线程池中的线程早已创建，`InheritableThreadLocal` 无法自动感知父线程的新上下文（往往需要手工包装任务或引入第三方库），且每次新建线程都要拷贝整张表；`ScopedValue` 配合 `StructuredTaskScope` 在派生子虚拟线程时以 `O(1)` 共享只读绑定，离开外层作用域自动失效，不存在跨请求污染。
           - **确定性的失败取消与生命周期约束**：在传统 `ExecutorService` 中，一个子任务失败后兄弟任务仍可能继续在后台运行；`ShutdownOnFailure` 会在首个子任务失败时立即中断其余子任务，并由 `try-with-resources` 的 `close()` 保证方法返回前所有子虚拟线程均已结束。

## 参考资料

- [JEP 444: Virtual Threads](https://openjdk.org/jeps/444)
- [Oracle JDK 21 Documentation: Virtual Threads](https://docs.oracle.com/en/java/javase/21/core/virtual-threads.html)
- [JDK 21 API: `java.lang.Thread`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Thread.html)
- [JEP 446: Scoped Values (Preview)](https://openjdk.org/jeps/446)
- [JEP 453: Structured Concurrency (Preview)](https://openjdk.org/jeps/453)
- [JEP 491: Synchronize Virtual Threads without Pinning](https://openjdk.org/jeps/491)
