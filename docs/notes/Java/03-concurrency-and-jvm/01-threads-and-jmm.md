# 线程模型与 Java 内存模型（JMM）

本文系统梳理 Java 多线程的底层基础：平台线程与虚拟线程的调度差异、线程生命周期与中断协作、并发中的原子性/可见性/有序性问题、Java 内存模型（JMM）与 `happens-before` 规则、`volatile` 与 `synchronized` 的底层语义、死锁预防与排查，以及 `ThreadLocal` 的隔离机制与内存泄漏防范。文中完整示例基于 JDK 21 LTS（JMM 与监视器同步规则通用于 Java 8 及以上版本，`Thread.ofPlatform()` 与虚拟线程 API 自 JDK 21 正式提供）。

## 线程创建、生命周期与中断协作

Java 程序启动时由 JVM 创建主线程运行 `main()`，后续需要并行处理 I/O 或拆分计算任务时，可通过 `Thread` API 派生新的执行流。在 JDK 21 中，线程按调度方式分为平台线程和虚拟线程两类。

### 平台线程与虚拟线程的创建

传统代码通过 `new Thread(Runnable)` 或继承 `Thread` 创建线程；JDK 21 新增了构建器入口 `Thread.ofPlatform()` 与 `Thread.ofVirtual()`，可以链式配置线程名称、守护属性和未捕获异常处理器：

| 线程类型 | 创建入口 | 调度与内存特征 | 适用场景 |
| :--- | :--- | :--- | :--- |
| 平台线程 | `Thread.ofPlatform()` / `new Thread(...)` | 通常与操作系统内核线程一一对应，由操作系统抢占调度，默认预留独立原生调用栈 | CPU 密集计算、固定规模线程池与底层并发框架 |
| 虚拟线程 | `Thread.ofVirtual()` | 由 JVM 调度到少量平台载体线程上运行，栈帧按需存放在 Java 堆中，详见 [虚拟线程与结构化并发](04-virtual-threads.md) | 大量阻塞型网络 I/O 与高并发请求处理 |

启动线程与退出语义有三处常见边界：

- **`start()` 与 `run()`**：调用 `thread.start()` 会向运行时申请新执行流并在其中回调 `run()`；直接调用 `thread.run()` 只是在当前线程里执行普通方法，不会产生并发。同一个 `Thread` 实例只能启动一次，重复调用 `start()` 会抛出 `IllegalThreadStateException`。
- **守护线程（Daemon Thread）**：JVM 进程在所有非守护线程运行结束后才会退出。通过 `Thread.ofPlatform().daemon(true)` 标记的守护线程只适合后台心跳、采样等可随时丢弃的辅助工作；一旦最后一个非守护线程退出，守护线程会被直接终止，其 `finally` 块不会执行，未刷盘的文件或事务可能处于半完成状态。虚拟线程默认就是守护线程。
- **优先传入 `Runnable` 而非继承 `Thread`**：将任务逻辑与线程调度载体解耦，便于后续无缝迁移到线程池（见 [线程池与 CompletableFuture](03-executors-and-async.md)）。

### 六种线程状态与转换

`Thread.State` 枚举定义了 Java 线程在生命周期内的六种状态：

```mermaid
flowchart LR
    NEW["NEW 新建"] -->|"调用 start()"| RUN["RUNNABLE 可运行"]
    RUN -->|"等待进入 synchronized 监视器"| BLK["BLOCKED 阻塞"]
    BLK -->|"成功获取监视器锁"| RUN
    RUN -->|"wait() / join() / LockSupport.park()"| WAIT["WAITING 无限期等待"]
    WAIT -->|"目标线程结束 / unpark()"| RUN
    WAIT -->|"wait() 被唤醒后重新争锁"| BLK
    RUN -->|"sleep(ms) / wait(ms) / join(ms) / parkNanos()"| TWAIT["TIMED_WAITING 限期等待"]
    TWAIT -->|"超时到期或提前唤醒"| RUN
    RUN -->|"run() 正常返回或抛出未捕获异常"| TERM["TERMINATED 已终止"]
```

读取线程转储时容易混淆 `RUNNABLE` 与 `BLOCKED`：

- `RUNNABLE` 既涵盖正在 CPU 核心上执行的线程，也涵盖在操作系统就绪队列里等待时间片的线程；部分平台线程停在底层 Socket 或文件读取系统调用上时，转储中同样显示为 `RUNNABLE`，需要进一步核对调用栈顶部的本地方法帧。
- `BLOCKED` 在 Java 规范中专指线程正等待获取 `synchronized` 监视器锁（包括从 `Object.wait()` 醒来后重新竞争锁的阶段）；阻塞在 `ReentrantLock`、`CountDownLatch` 等 `java.util.concurrent` 同步器上的线程底层使用 `LockSupport.park()`，状态显示为 `WAITING` 或 `TIMED_WAITING`。

下面的程序通过一个带超时的 `CountDownLatch.await()` 和一次 `Object.wait()`，按顺序完整观测工作线程经历六种状态的过程。主线程发出 `notifyAll()` 后先保持持有监视器锁，即可观察到工作线程在重新进入同步块前短暂处于 `BLOCKED`：

```java title="ThreadStateDemo.java"
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class ThreadStateDemo {
    private static volatile boolean run;
    private static boolean ready;

    private static void observe(Thread t, Thread.State expected)
            throws InterruptedException {
        long start = System.nanoTime();
        while (t.getState() != expected) {
            if (System.nanoTime() - start > TimeUnit.SECONDS.toNanos(5)) {
                throw new IllegalStateException("未在超时内观察到状态 " + expected);
            }
            Thread.sleep(1);
        }
        System.out.println(expected);
    }

    public static void main(String[] args) throws InterruptedException {
        Object monitor = new Object();
        CountDownLatch gate = new CountDownLatch(1);
        Thread worker = Thread.ofPlatform().daemon(true).unstarted(() -> {
            while (!run) {
                Thread.onSpinWait();
            }
            try {
                if (!gate.await(10, TimeUnit.SECONDS)) {
                    return;
                }
                synchronized (monitor) {
                    while (!ready) {
                        monitor.wait();
                    }
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });

        observe(worker, Thread.State.NEW);
        worker.start();
        observe(worker, Thread.State.RUNNABLE);
        run = true;
        observe(worker, Thread.State.TIMED_WAITING);
        gate.countDown();
        observe(worker, Thread.State.WAITING);
        synchronized (monitor) {
            ready = true;
            monitor.notifyAll();
            observe(worker, Thread.State.BLOCKED);
        }
        worker.join();
        observe(worker, Thread.State.TERMINATED);
    }
}
```

输出：

```text
NEW
RUNNABLE
TIMED_WAITING
WAITING
BLOCKED
TERMINATED
```

示例中的 `getState()` 仅用于诊断与观测，业务代码应依赖锁或同步原语协调步骤，而不是轮询线程状态做流程控制。

### `join()` 等待与中断协作机制

当主线程需要汇总多个工作线程的产出时，应先调用全部工作线程的 `start()`，再依次调用它们的 `join()`。如果把 `a.start(); a.join(); b.start(); b.join();` 交错排布，不仅会退化为串行执行，而且一旦线程 A 在执行中等待线程 B 到达某个屏障，程序还会因为 B 尚未启动而永久卡住。

> 不要用 `Thread.sleep(ms)` 代替 `join()` 等待子线程完成。一方面，固定休眠无法适应数据量波动或系统负载变化；另一方面，Java 内存模型规定 `Thread.sleep()` 不具备任何同步语义，既不能保证目标线程已执行完毕，也无法建立跨线程的写入可见性。

取消正在运行的任务时，Java 采用协作式中断机制：调用方执行 `worker.interrupt()` 仅向目标线程发出中断信号，由目标线程决定如何收尾退出。不同执行状态对中断信号的反应如下：

| 目标线程所处状态 | 收到 `interrupt()` 后的行为 |
| :--- | :--- |
| 正常计算或循环中 | 仅置位中断标志；循环内用实例方法 `isInterrupted()` 查询（不清除标志），或用静态方法 `Thread.interrupted()` 查询并清除当前线程标志 |
| 停在 `sleep()`、`wait()`、`join()`、`await()` 等可中断阻塞点 | 立即抛出 `InterruptedException`，同时 JVM 自动清除该线程的中断标志 |
| 停在 `LockSupport.park()` | 解除挂起返回，但保留中断标志为 `true` |
| 等待进入 `synchronized` 监视器锁 | 仅置位中断标志，线程仍需继续等待锁释放（可中断锁见 [JUC 锁、AQS 与并发容器](02-juc-locks-and-collections.md)） |

下面的示例演示阻塞中的工作线程如何响应取消信号。即便 `worker.interrupt()` 在工作线程尚未进入 `await()` 前就已调用，`await()` 在入口处仍会检测到中断标志并抛出 `InterruptedException`：

```java title="InterruptCoopDemo.java"
import java.util.concurrent.CountDownLatch;

public class InterruptCoopDemo {
    public static void main(String[] args) throws InterruptedException {
        CountDownLatch reportReady = new CountDownLatch(1);
        Thread worker = Thread.ofPlatform().start(() -> {
            try {
                reportReady.await();
            } catch (InterruptedException e) {
                Thread self = Thread.currentThread();
                System.out.println("捕获异常时中断标志: " + self.isInterrupted());
                self.interrupt();
                System.out.println("恢复标志后中断标志: " + self.isInterrupted());
            }
        });

        worker.interrupt();
        worker.join();
        System.out.println("任务取消并退出");
    }
}
```

输出：

```text
捕获异常时中断标志: false
恢复标志后中断标志: true
任务取消并退出
```

捕获 `InterruptedException` 后的合规处理方式只有两种：方法签名允许时直接向上抛出，由外层决定是否中止流程；像 `Runnable.run()` 这样不能声明受检异常的边界，则应在清理资源的同时调用 `Thread.currentThread().interrupt()` 恢复中断标志，避免吞掉取消信号。

## 并发三大问题与 Java 内存模型（JMM）

多线程共享可变状态时，程序行为偏离直觉往往源于三个独立维度的问题：

- **原子性（Atomicity）**：一组逻辑上不可分割的操作在执行期间不应被其他线程插入干扰，要么全部生效，要么全部未发生。
- **可见性（Visibility）**：一个线程对共享变量的修改，何时能够被其他线程读取到最新值。
- **有序性（Ordering）**：编译器优化与 CPU 乱序执行在单线程语义不变（as-if-serial）的前提下可能重排指令顺序，但在多线程交叉读写时会暴露出意外的执行顺序。

### 丢失更新与复合操作非原子性

即便把共享计数器声明为 `volatile int views = 100`，两个线程各自执行一次 `views++`，最终结果仍可能是 `101`。按 Java 语言规范，后缀自增拆分为读取、加一、写回三个独立步骤：

```java
int before = views;
int after = before + 1;
views = after;
```

其中 `views` 是共享字段，`before` 是各线程栈帧私有的局部变量。若两线程按下表交错执行，两个线程都读到了当时的最新值 `100`，随后先后写回 `101`，一次增量就此丢失，称为**丢失更新（Lost Update）**：

| 步骤 | 线程 A | 线程 B | 共享字段 `views` |
| :--- | :--- | :--- | :--- |
| 1 | 读取 `views` 得到 `100` | — | `100` |
| 2 | — | 读取 `views` 得到 `100` | `100` |
| 3 | 计算并写回 `101` | — | `101` |
| 4 | — | 计算并写回 `101` | `101` |

直接并发跑两次 `views++` 未必每次都能撞上交错窗口。下面借助 `Phaser(2)` 让两个线程都先完成读取并停在会合点，再同时写回，对照 `volatile` 分开读写与 `AtomicInteger.incrementAndGet()` 原子自增的结果差异：

```java title="LostUpdateDemo.java"
import java.util.concurrent.Phaser;
import java.util.concurrent.atomic.AtomicInteger;

public class LostUpdateDemo {
    private static volatile int views = 100;
    private static final AtomicInteger atomicViews = new AtomicInteger(100);
    private static final Phaser bothRead = new Phaser(2);

    private static void visit() {
        int before = views;
        bothRead.arriveAndAwaitAdvance();

        views = before + 1;
        atomicViews.incrementAndGet();
    }

    public static void main(String[] args) throws InterruptedException {
        Thread a = Thread.ofPlatform().name("A").start(LostUpdateDemo::visit);
        Thread b = Thread.ofPlatform().name("B").start(LostUpdateDemo::visit);

        a.join();
        b.join();

        System.out.println("分开读写 = " + views);
        System.out.println("原子自增 = " + atomicViews.get());
    }
}
```

输出：

```text
分开读写 = 101
原子自增 = 102
```

将示例中的 `Thread.ofPlatform()` 换成 `Thread.ofVirtual()`，输出依然是 `101` 与 `102`——虚拟线程改变的是调度方式，并不会自动消除共享变量的竞态条件。另外，若将带有 `Phaser` 屏障的任务提交给[线程池](03-executors-and-async.md)，线程池至少要能同时运行与参与数相等的线程，单线程执行器会让第二个任务排在队列中，导致先运行的任务永久等待。

去掉人为制造交错的 `Phaser`，把迭代次数放大到 4 线程各执行 50,000 次自增，可以直接对比普通 `int`、`volatile int` 与 `synchronized` 锁保护在真实并发争用下的统计差异：

```java title="ConcurrencyHazardsDemo.java"
public class ConcurrencyHazardsDemo {
    private static int unsafeCount = 0;
    private static volatile int volatileCount = 0;
    private static int syncCount = 0;
    private static final Object LOCK = new Object();

    public static void main(String[] args) throws InterruptedException {
        int threads = 4;
        int iterations = 50_000;
        Thread[] workers = new Thread[threads];
        for (int i = 0; i < threads; i++) {
            workers[i] = Thread.ofPlatform().start(() -> {
                for (int j = 0; j < iterations; j++) {
                    unsafeCount++;
                    volatileCount++;
                    synchronized (LOCK) {
                        syncCount++;
                    }
                }
            });
        }
        for (Thread t : workers) {
            t.join();
        }

        int expected = threads * iterations;
        System.out.println("期望值       : " + expected);
        System.out.println("普通 int     : " + unsafeCount + " (丢失更新: " + (unsafeCount < expected) + ")");
        System.out.println("volatile int : " + volatileCount + " (丢失更新: " + (volatileCount < expected) + ")");
        System.out.println("synchronized : " + syncCount + " (精确一致: " + (syncCount == expected) + ")");
    }
}
```

典型输出（并发交错结果可能不同）：

```text
期望值       : 200000
普通 int     : 199086 (丢失更新: true)
volatile int : 199871 (丢失更新: true)
synchronized : 200000 (精确一致: true)
```

> 本文讨论的内存可见性与锁约束均仅在**单个 JVM 进程内**有效。若服务以多实例部署，每个进程都维护各自独立的堆内存与 `static` 字段，跨节点的全局计数或互斥协调需要借助数据库事务、Redis 或专用协调服务。

### JMM 抽象与 `happens-before` 规则

现代多核处理器为弥补 CPU 与主存之间的速度鸿沟，引入了寄存器、多级缓存（L1/L2/L3）和写缓冲区，同时 JIT 编译器与 CPU 流水线会对无数据依赖的指令进行重排。为了屏蔽不同硬件架构的内存差异，**Java 内存模型（Java Memory Model, JMM）**抽象出**主内存**与每个线程私有的**工作内存**：共享变量存储在主内存中，线程读写时操作的是工作内存中的副本，同步动作负责界定副本与主内存之间的刷新时机。

日常编写并发代码时，不需要对照硬件缓存协议逐条推导，而是依据 JMM 规范给出的 **`happens-before`（先行发生）** 偏序关系判断可见性：若动作 A `happens-before` 动作 B，则 A 的执行结果对 B 必然可见，且 A 的可见效果排在 B 之前。

| 规则名称 | 先行发生的动作（A） | 后续动作（B） |
| :--- | :--- | :--- |
| 程序顺序规则 | 同一线程内的前一条语句 | 同一线程内按代码顺序在其后的语句 |
| 监视器锁规则 | 对某一监视器执行解锁（退出 `synchronized`） | 随后对同一监视器执行加锁（进入 `synchronized`） |
| `volatile` 变量规则 | 对一个 `volatile` 字段的写操作 | 随后按同步顺序对同一字段的读操作 |
| 线程启动规则 | 主调线程调用 `t.start()` | 线程 `t` 内执行的任意动作 |
| 线程终止规则 | 线程 `t` 内执行的全部动作 | 另一线程从 `t.join()` 成功返回（或 `t.isAlive()` 返回 `false`） |
| 线程中断规则 | 调用 `t.interrupt()` | 被中断线程检测到中断（抛出 `InterruptedException` 或查询标志返回 `true`） |
| 传递性 | A `happens-before` B 且 B `happens-before` C | A `happens-before` C |

利用线程启动规则、线程终止规则和传递性，可以把共享写竞争改造为“分片各自计算、结束后合并”的无锁归约结构。下面的程序由两个线程分别统计上午和下午日志中的目标路径数量，各自写入结果数组的不同下标（Java 规范规定数组的每个元素都是独立变量），主线程在两次 `join()` 返回后再汇总：

```java title="SplitLogCountDemo.java"
public class SplitLogCountDemo {
    private static int count(String[] paths) {
        int total = 0;
        for (String path : paths) {
            if ("/java".equals(path)) {
                total++;
            }
        }
        return total;
    }

    public static void main(String[] args) throws InterruptedException {
        String[] morning = {"/java", "/python", "/java"};
        String[] evening = {"/java", "/about"};
        int[] results = new int[2];

        Thread a = Thread.ofPlatform().start(() -> results[0] = count(morning));
        Thread b = Thread.ofPlatform().start(() -> results[1] = count(evening));

        a.join();
        b.join();

        System.out.println("上午 = " + results[0]);
        System.out.println("下午 = " + results[1]);
        System.out.println("合计 = " + (results[0] + results[1]));
    }
}
```

输出：

```text
上午 = 2
下午 = 1
合计 = 3
```

主线程在调用 `start()` 前初始化了 `morning` 与 `evening`，根据线程启动规则，工作线程能看到完整的输入数组；工作线程写入各自槽位后退出，根据线程终止规则与传递性，主线程在 `join()` 返回后能稳定读取到最终结果。若把 `b.join()` 推迟到打印之后，主线程读取 `results[1]` 与工作线程写入之间就失去 `happens-before` 链，可能出现前后两次读取结果不一致的现象。

## `volatile` 语义、指令重排序与安全发布

`volatile` 是比监视器锁更轻量的同步修饰符，它提供两项底层保证，但不保证复合操作的原子性：

1. **内存可见性**：对 `volatile` 变量的写入会刷新至主内存并使其他核心对应缓存行失效，后续读取会获取最新值。
2. **禁止跨边界指令重排序**：编译器与处理器不得将 `volatile` 写之前的普通读写重排到写之后，也不得将 `volatile` 读之后的普通读写重排到读之前。

### 状态标志与安全发布

借助 `volatile` 规则与传递性，只需把状态标志位声明为 `volatile`，就可以安全发布它之前写入的普通字段。例如下面的日报发布器，统计线程仅调用一次 `publish()`，查询线程随时调用 `read()`：

```java
final class Report {
    private int total;
    private volatile boolean ready;

    void publish(int value) {
        total = value;
        ready = true;
    }

    int read() {
        return ready ? total : -1;
    }
}
```

这里存在一条完整的 `happens-before` 链路：

```text
统计线程    写 total  →  写 ready = true
                              ↓ (volatile 写-读)
查询线程                 读到 ready == true  →  读 total
```

只要查询线程读到 `ready` 为 `true`，就能保证看到统计线程写入的 `total`。一旦把 `publish()` 中两行赋值颠倒为先写 `ready = true` 再写 `total = value`，查询线程就可能在两行之间进入 `read()`，看到 `ready` 已就绪却读出默认值 `0`。

在编译器实现层面，JSR-133 Cookbook 将上述排序约束抽象为 `LoadLoad`、`LoadStore`、`StoreStore`、`StoreLoad` 四类逻辑内存屏障。不同 CPU 架构落地的机器指令差别较大：x86-64 采用较强的总存储顺序（TSO），主要在 `volatile` 写后生成 `lock addl` 等全屏障指令；ARM64 等弱内存序架构则需使用 `ldar`/`stlr` 或 `dmb` 指令维护加载与存储顺序。编写 Java 代码时只需严格遵循 JMM 的 `happens-before` 语义，无需绑定具体 CPU 特性。

### 双重检查锁定（DCL）与 `final` 字段保证

延迟初始化单例时，常见写法是双重检查锁定（Double-Checked Locking, DCL）：外层无锁快速返回已创建的实例，仅在首次为 `null` 时加锁并在锁内二次判空。此时保存单例引用的静态字段**必须声明为 `volatile`**：

```java title="ConfigRegistryDemo.java"
public class ConfigRegistryDemo {
    public static final class ConfigRegistry {
        private static volatile ConfigRegistry instance;
        private final String env;

        private ConfigRegistry() {
            this.env = "prod";
        }

        public static ConfigRegistry getInstance() {
            ConfigRegistry local = instance; // 减少已初始化后的重复 volatile 读取
            if (local == null) {
                synchronized (ConfigRegistry.class) {
                    local = instance;
                    if (local == null) {
                        local = new ConfigRegistry();
                        instance = local;
                    }
                }
            }
            return local;
        }

        public String env() {
            return env;
        }
    }

    public static void main(String[] args) throws InterruptedException {
        ConfigRegistry[] seen = new ConfigRegistry[2];
        Thread t1 = Thread.ofPlatform().start(() -> seen[0] = ConfigRegistry.getInstance());
        Thread t2 = Thread.ofPlatform().start(() -> seen[1] = ConfigRegistry.getInstance());
        t1.join();
        t2.join();

        System.out.println("同一实例: " + (seen[0] == seen[1]));
        System.out.println("读取配置: " + seen[0].env());
    }
}
```

输出：

```text
同一实例: true
读取配置: prod
```

`new ConfigRegistry()` 在底层拆分为分配堆内存、执行构造器初始化字段、将引用写入 `instance` 三步。若缺少 `volatile`，第二步与第三步可能被重排序，导致另一线程在外层判空时拿到非 `null` 引用，却读到未初始化完的普通字段。补充 `volatile` 后，引用赋值对应的写屏障会阻止构造过程中的字段写入越界到发布之后。

此外，JMM 对 `final` 字段提供专门的初始化安全保证：只要构造器没有让 `this` 引用提前逸出，其他线程看到该对象引用时，无需额外同步也能读到 `final` 字段的正确初始值（这项保证不涵盖普通可变字段的后续更新）。如果单例初始化不需要外部传参，更简洁的做法是将实例放入静态内部类，直接复用 JVM 的[类初始化锁](05-jvm-memory-and-classloading.md)保证线程安全与懒加载。

## `synchronized` 监视器锁与 `wait`/`notify` 协作

`volatile` 和原子类能保护单个变量的读取或更新，但当多个共享字段之间存在必须同时成立的业务不变量时，需要用互斥锁把整段复合读写保护起来。

### 锁粒度、复合不变量与 HotSpot 锁演进

假设文章统计对象同时维护阅读量 `views` 与独立访客集合 `visitors`。如果先增加 `views` 再向集合添加读者 ID，中间没有互斥保护，查询线程就可能看到“1 次阅读、0 位访客”的撕裂快照；同时并发修改 `HashSet` 还会破坏其内部结构。将更新和查询都加上 `synchronized`，用同一把监视器锁序列化访问即可维持一致性：

```java
import java.util.HashSet;
import java.util.Set;

final class ArticleStats {
    record Snapshot(int views, int visitors) {}

    private int views;
    private final Set<String> visitors = new HashSet<>();

    synchronized void visit(String readerId) {
        views++;
        visitors.add(readerId);
    }

    synchronized Snapshot snapshot() {
        return new Snapshot(views, visitors.size());
    }
}
```

结合前面章节的同步工具，常见共享状态需求的选型可以归结为下表：

| 业务需求 | 推荐同步手段 | 适用前提 |
| :--- | :--- | :--- |
| 单字段高频自增 | `AtomicInteger` / `AtomicLong` / `LongAdder` | 单 JVM 内独立计数 |
| 离线或批量分片聚合 | 线程局部统计 + `join()` 后主线程归约 | 允许等待所有分片完成后统一汇总 |
| 单次状态发布 | 写完数据后更新 `volatile` 状态标志 | 发布后不再修改目标数据，或目标为不可变对象 |
| 关联多字段复合不变量 | `synchronized` 或 `ReentrantLock` 保护全部相关读写 | 所有访问路径严格使用同一把锁 |

`synchronized` 支持三种语法形态，且均为**可重入锁**（同一线程嵌套进入同一监视器时重入计数递增，不会自我阻塞）：

- **实例方法**：锁定当前实例对象 `this`。
- **静态方法**：锁定声明该方法的 `Class` 对象。
- **同步代码块 `synchronized (lock)`**：锁定括号内表达式求出的对象引用。对外暴露的类建议优先使用私有的 `private final Object lock = new Object()`，避免外部代码直接锁住 `this` 引发意外竞争或死锁。

从字节码与 HotSpot 运行时看 `synchronized` 的底层实现：

1. **字节码指令**：用 `javap -c -v` 反编译可见，同步代码块由配对的 `monitorenter` 与正常/异常两条路径上的 `monitorexit` 实现（异常表兜底保证抛异常也释放锁）；同步方法则在方法元信息中设置 `ACC_SYNCHRONIZED` 访问标志，由方法调用与返回指令隐式完成加解锁。
2. **对象头与锁升级**：HotSpot 使用对象头中的 Mark Word 记录锁状态。无竞争或轻度交替访问时走轻量级加锁路径（在线程栈帧创建锁记录并 CAS 替换 Mark Word）；发生激烈并发竞争或调用 `wait()` 时，锁会膨胀为重量级锁，指向底层 C++ `ObjectMonitor` 结构（内部维护 `_EntryList` 阻塞队列与 `_WaitSet` 等待集合）。需要注意，早期资料常将**偏向锁（Biased Locking）**列在锁升级第一步，但该特性因撤销开销大、在现代并发负载下收益低，已自 JDK 15（JEP 374）起默认禁用并标记弃用，阅读 JDK 21 行为时无需再按偏向锁路径推演。
3. **JIT 优化**：逃逸分析确认锁对象仅被当前线程访问时，JIT 编译器可执行**锁消除**（如方法内局部 `StringBuffer`）；连续循环内反复加解同一把锁时，也可能触发**锁粗化**以减少同步开销。这些属于运行时优化，编写代码时仍须严格按 JMM 语义设计同步边界。

### 基于监视器的等待通知与条件重检

每个对象监视器都自带一个等待集合，通过 `Object.wait()`、`notify()` 与 `notifyAll()` 实现线程间条件协作。这三个方法必须在持有对应对象锁的 `synchronized` 块内调用，否则会抛出 `IllegalMonitorStateException`：

- `wait()` 会原子地释放当前持有的监视器锁并挂起当前线程（进入 `WAITING`），让其他线程有机会修改条件；
- `notifyAll()` 唤醒该监视器上等待的所有线程（`notify()` 只随机唤醒其中一个），但被唤醒的线程需等待调用者退出同步块释放锁后，才逐个竞争锁并从 `wait()` 处继续执行。

下面的有界缓冲区示例演示生产者与消费者如何在同一监视器上协作：队列满时生产者挂起，队列空时消费者挂起：

```java title="BoundedBufferDemo.java"
import java.util.ArrayDeque;
import java.util.Queue;

public class BoundedBufferDemo {
    static final class BoundedBuffer<T> {
        private final Queue<T> queue = new ArrayDeque<>();
        private final int capacity;

        BoundedBuffer(int capacity) {
            this.capacity = capacity;
        }

        public synchronized void put(T item) throws InterruptedException {
            while (queue.size() == capacity) {
                wait();
            }
            queue.add(item);
            notifyAll();
        }

        public synchronized T take() throws InterruptedException {
            while (queue.isEmpty()) {
                wait();
            }
            T item = queue.remove();
            notifyAll();
            return item;
        }
    }

    public static void main(String[] args) throws InterruptedException {
        BoundedBuffer<String> buffer = new BoundedBuffer<>(2);
        StringBuilder consumed = new StringBuilder();
        Thread producer = Thread.ofPlatform().start(() -> {
            try {
                for (int i = 1; i <= 4; i++) {
                    buffer.put("msg-" + i);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        Thread consumer = Thread.ofPlatform().start(() -> {
            try {
                for (int i = 1; i <= 4; i++) {
                    if (i > 1) {
                        consumed.append(", ");
                    }
                    consumed.append(buffer.take());
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        producer.join();
        consumer.join();
        System.out.println("按序消费结果: " + consumed);
    }
}
```

输出：

```text
按序消费结果: msg-1, msg-2, msg-3, msg-4
```

等待判断必须写成 `while (条件不满足) wait()` 而非 `if`，原因有二：其一，操作系统底层条件变量允许发生**虚假唤醒（Spurious Wakeup）**，线程可能在未收到通知的情况下从 `wait()` 返回；其二，当多个消费者同时被 `notifyAll()` 唤醒时，先抢到锁的线程可能已经取走唯一元素，后抢到锁的线程进入后条件已不再成立，必须重新检查。若希望将“缓冲区非满”与“缓冲区非空”分离为两条独立等待队列以减少无效唤醒，可使用 `ReentrantLock` 配合多 `Condition`（详见 [JUC 锁、AQS 与并发容器](02-juc-locks-and-collections.md)）。

## 死锁成因、预防与线程转储排查

当两个或多个线程互相持有对方下一步所需的锁，且都不愿释放已占有的资源时，就会发生**死锁（Deadlock）**。死锁同时满足四个条件：资源互斥、持有并等待、不可剥夺以及**循环等待**。

在业务代码中，破坏循环等待是最直接有效的预防策略——对需要同时获取的多把锁规定全局一致的加锁顺序。例如双向并发转账中，如果每个线程都按“先锁转出账户、再锁转入账户”的顺序加锁，A 转 B 与 B 转 A 并发执行就会相互锁死；只要改为统一按账户唯一 `id` 升序获取两把锁，循环等待环便不复存在：

```java title="OrderedTransferDemo.java"
public class OrderedTransferDemo {
    static final class Account {
        final long id;
        private int balance;

        Account(long id, int balance) {
            this.id = id;
            this.balance = balance;
        }

        int balance() {
            return balance;
        }

        static void transfer(Account from, Account to, int amount) {
            if (from.id == to.id) {
                return;
            }
            Account first = from.id < to.id ? from : to;
            Account second = from.id < to.id ? to : from;
            synchronized (first) {
                synchronized (second) {
                    if (from.balance >= amount) {
                        from.balance -= amount;
                        to.balance += amount;
                    }
                }
            }
        }
    }

    public static void main(String[] args) throws InterruptedException {
        Account a = new Account(1001L, 10_000);
        Account b = new Account(1002L, 10_000);
        Thread t1 = Thread.ofPlatform().start(() -> {
            for (int i = 0; i < 5_000; i++) {
                Account.transfer(a, b, 1);
            }
        });
        Thread t2 = Thread.ofPlatform().start(() -> {
            for (int i = 0; i < 5_000; i++) {
                Account.transfer(b, a, 1);
            }
        });
        t1.join();
        t2.join();
        System.out.println("账户 A 余额: " + a.balance()
            + ", 账户 B 余额: " + b.balance()
            + ", 资金总额: " + (a.balance() + b.balance()));
    }
}
```

输出：

```text
账户 A 余额: 10000, 账户 B 余额: 10000, 资金总额: 20000
```

线上怀疑服务卡死时，可用 JDK 自带的 `jcmd` 抓取包含锁信息的完整线程转储（将 `<pid>` 替换为第一条命令查到的目标进程号）：

```bash
jcmd -l
jcmd <pid> Thread.print -l
```

分析转储时，顺着某线程调用栈里的 `waiting to lock <addr>` 找到持有该锁的线程（对应 `locked <addr>`），再继续追查它正在等待哪把锁；如果链路绕回起点，转储末尾通常也会直接输出 `Found one Java-level deadlock` 汇总。需要注意，JVM 内置死锁检测主要识别监视器锁与 JUC 可拥有同步器（如 `ReentrantLock`）形成的闭环；像前文提到“单线程执行器运行两个相互等待 `Phaser` 屏障的任务”这类资源饥饿或业务等待，线程显示为 `WAITING` 但不存在锁依赖环，需要结合线程池队列和业务调用栈定位。

## `ThreadLocal` 隔离原理与内存泄漏防范

除共享加锁外，另一条消除数据竞争的思路是**线程封闭（Thread Confinement）**：让每个线程操作只属于自己的数据副本。`ThreadLocal<T>` 提供了线程局部存储能力，常用于透传单次请求的链路追踪 ID（如日志 MDC）、绑定当前线程的数据库连接或复用非线程安全的格式化工具。

### 底层结构与弱引用设计

很多初学者误以为 `ThreadLocal` 内部维护了一张以 `Thread` 为键的全局哈希表。实际情况恰恰相反：**数据直接存放在每个 `Thread` 实例内部的 `threadLocals` 字段中**，该字段类型为 `ThreadLocal.ThreadLocalMap`：

- `ThreadLocalMap` 是基于开放定址法（线性探测）实现的定制哈希表，表项 `Entry` 继承自 `WeakReference<ThreadLocal<?>>`；
- 每个 `Entry` 的 **Key 是指向 `ThreadLocal` 实例的弱引用**，而 **Value 是指向业务数据的强引用**。

之所以将 Key 设为弱引用，是为了在某个局部或临时创建的 `ThreadLocal` 变量失去外部强引用后，垃圾回收器能够回收该 `ThreadLocal` 对象，而不至于被长期存活的线程表死死拉住。

### 线程池复用下的内存泄漏与串扰

弱引用只解决了 Key 的回收问题，却无法自动清除 Value：当 `ThreadLocal` 实例被 GC 回收后，`Entry` 的 Key 变为 `null`，但 Value 仍沿着 `当前 Thread → ThreadLocalMap → Entry → Value` 这条强引用链存活。

普通线程执行完退出后，其 `Thread` 对象与整个 `ThreadLocalMap` 会一并回收。但在使用[线程池](03-executors-and-async.md)的服务中，核心工作线程会长期存活并反复复用，由此引发两类线上事故：

1. **内存泄漏**：陈旧的 `Entry`（`key == null`）虽然会在后续调用同线程 `ThreadLocal` 的 `get()`、`set()`、`remove()` 时被顺带探测清理，但如果该线程之后不再触发相关操作，大对象 Value 就会长期驻留堆内存。
2. **上下文脏数据串扰**：静态 `ThreadLocal` 本身不会被回收，若前一个请求结束时未清理，下一个复用同一工作线程的请求会直接读到上一个用户的身份或追踪 ID。

工程中通常配合两项做法规避上述问题：一是将 `ThreadLocal` 声明为 `private static final`，避免反复创建新实例；二是在单次任务或请求拦截器边界，使用 `try / finally` 成对调用 `set()` 与 `remove()`。

下面的示例复用同一工作线程连续处理两次任务，演示显式 `remove()` 如何保证前后请求上下文互不污染：

```java title="ThreadLocalScopeDemo.java"
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class ThreadLocalScopeDemo {
    private static final ThreadLocal<String> TRACE_ID = new ThreadLocal<>();

    private static void handleWithCleanup(String reqTraceId) {
        TRACE_ID.set(reqTraceId);
        try {
            System.out.println(Thread.currentThread().getName()
                + " 处理请求 -> traceId=" + TRACE_ID.get());
        } finally {
            TRACE_ID.remove();
        }
    }

    public static void main(String[] args) {
        try (ExecutorService single = Executors.newSingleThreadExecutor(
                Thread.ofPlatform().name("worker-", 1).factory())) {
            single.submit(() -> handleWithCleanup("trace-101"));
            single.submit(() -> {
                System.out.println(Thread.currentThread().getName()
                    + " 下一任务开始前 -> traceId=" + TRACE_ID.get());
                handleWithCleanup("trace-102");
            });
        }
    }
}
```

输出：

```text
worker-1 处理请求 -> traceId=trace-101
worker-1 下一任务开始前 -> traceId=null
worker-1 处理请求 -> traceId=trace-102
```

> 在高并发虚拟线程场景下，进程内可能同时存在数十万条虚拟线程，若每条线程都通过 `ThreadLocal` 缓存重型对象，堆内存占用会随虚拟线程数线性放大。对于只需向下游调用栈单向透传的不可变上下文，可关注 JDK 21 起演进的作用域值（`ScopedValue`，详见 [虚拟线程与结构化并发](04-virtual-threads.md)）。

## 习题

??? question "习题 1：分析原子类组合调用的竞态与普通停止标志的可见性"

    阅读以下两段相互独立的并发代码片段，分别回答问题：

    1. 在前文 `LostUpdateDemo` 中，若将 `visit()` 方法体替换为以下三行（`atomicViews` 初值仍为 `100`），两个线程结束后 `atomicViews.get()` 返回 `101` 还是 `102`？为什么？

        ```java
        int before = atomicViews.get();
        bothRead.arriveAndAwaitAdvance();
        atomicViews.set(before + 1);
        ```

    2. 下面的工作线程执行 `work()`，主线程启动它后将 `stopped` 改为 `true`，工作线程为何仍可能一直停在循环中不退出？应如何修复？

        ```java
        private static boolean stopped;

        static void work() {
            while (!stopped) {
                Thread.onSpinWait();
            }
        }
        ```

    ??? note "参考解答"

        1. **返回 `101`。** `AtomicInteger.get()` 与 `AtomicInteger.set()` 各自是原子操作，但把两个调用分开组合后，整体不再具备原子性。两个线程都会先完成 `get()` 拿到 `100`，经过 `Phaser` 会合后再各自执行 `set(101)`，第二次写入覆盖了第一次写入。正确的原子更新应直接调用 `atomicViews.incrementAndGet()`（或基于 CAS 循环的 `updateAndGet`）。
        2. **缺少 `happens-before` 同步关系。** `stopped` 是普通字段，主线程写入 `true` 与工作线程读取之间不存在可见性保证；JIT 编译器甚至可能将循环优化为只读一次 `stopped` 缓存在寄存器中。`Thread.onSpinWait()` 只是向处理器发出的自旋提示，不提供内存屏障。修复方式有两种：将 `stopped` 声明为 `volatile boolean stopped`，或者改为让工作线程检查 `!Thread.currentThread().isInterrupted()`，由主线程调用 `worker.interrupt()` 触发退出。

??? question "习题 2：使用 `synchronized` 与 `wait()`/`notifyAll()` 实现两线程交替打印奇偶数"

    编写一个完整可运行的 Java 程序：创建两个线程 `odd` 与 `even`，利用 `synchronized` 配合 `wait()`/`notifyAll()` 协作，从 `1` 到 `6` 严格交替输出奇数与偶数（格式如 `odd: 1`、`even: 2`），并说明等待条件为何必须使用 `while` 循环而非 `if`。

    ??? note "参考解答"

        ```java title="Ex2AlternatePrint.java"
        public class Ex2AlternatePrint {
            private static int current = 1;
            private static final int MAX = 6;
            private static final Object LOCK = new Object();

            public static void main(String[] args) throws InterruptedException {
                Thread odd = Thread.ofPlatform().name("odd").start(() -> printParity(1));
                Thread even = Thread.ofPlatform().name("even").start(() -> printParity(0));
                odd.join();
                even.join();
            }

            private static void printParity(int remainder) {
                synchronized (LOCK) {
                    while (current <= MAX) {
                        while (current <= MAX && current % 2 != remainder) {
                            try {
                                LOCK.wait();
                            } catch (InterruptedException e) {
                                Thread.currentThread().interrupt();
                                return;
                            }
                        }
                        if (current <= MAX) {
                            System.out.println(Thread.currentThread().getName() + ": " + current);
                            current++;
                            LOCK.notifyAll();
                        }
                    }
                }
            }
        }
        ```

        输出：

        ```text
        odd: 1
        even: 2
        odd: 3
        even: 4
        odd: 5
        even: 6
        ```

        使用 `while` 校验条件的原因有两点：一是防范操作系统级别的虚假唤醒（线程在未收到通知时从 `wait()` 返回）；二是若后续扩展为多条线程共享同一把监视器锁，线程被唤醒并重新抢到锁时，`current` 可能已被其他更早拿到锁的线程推进，必须重新核对 `current <= MAX && current % 2 != remainder`。

??? question "习题 3：通过 `ThreadMXBean` 编程检测监视器交叉加锁死锁"

    编写一段完整程序构造两把 `Object` 监视器锁的交叉获取死锁（提示：将死锁演示线程设为守护线程，以便主线程完成探测后 JVM 可正常退出），并在主线程中通过 `ManagementFactory.getThreadMXBean().findDeadlockedThreads()` 检测并打印发生死锁的线程名称、状态、等待的锁标识以及当前持有者名称。

    ??? note "参考解答"

        ```java title="Ex3DeadlockDetector.java"
        import java.lang.management.ManagementFactory;
        import java.lang.management.ThreadInfo;
        import java.lang.management.ThreadMXBean;
        import java.util.concurrent.Phaser;

        public class Ex3DeadlockDetector {
            public static void main(String[] args) throws InterruptedException {
                Object lockA = new Object();
                Object lockB = new Object();
                Phaser bothLocked = new Phaser(2);

                // 使用守护线程演示死锁，确保主线程探测结束后进程可正常退出
                Thread.ofPlatform().daemon(true).name("deadlock-1").start(() -> {
                    synchronized (lockA) {
                        bothLocked.arriveAndAwaitAdvance();
                        synchronized (lockB) {
                            System.out.println("deadlock-1 acquired both");
                        }
                    }
                });
                Thread.ofPlatform().daemon(true).name("deadlock-2").start(() -> {
                    synchronized (lockB) {
                        bothLocked.arriveAndAwaitAdvance();
                        synchronized (lockA) {
                            System.out.println("deadlock-2 acquired both");
                        }
                    }
                });

                ThreadMXBean mxBean = ManagementFactory.getThreadMXBean();
                long[] ids = null;
                for (int i = 0; i < 200 && ids == null; i++) {
                    ids = mxBean.findDeadlockedThreads();
                    if (ids == null) {
                        Thread.sleep(10);
                    }
                }
                if (ids == null) {
                    System.out.println("探测超时");
                    return;
                }
                ThreadInfo[] infos = mxBean.getThreadInfo(ids);
                System.out.println("检测到死锁线程数: " + infos.length);
                for (ThreadInfo info : infos) {
                    System.out.println(info.getThreadName() + " [" + info.getThreadState()
                        + "] 等待锁 " + info.getLockName() + "，当前持有者: " + info.getLockOwnerName());
                }
            }
        }
        ```

        典型输出（线程排列顺序与对象哈希标识随运行环境变化）：

        ```text
        检测到死锁线程数: 2
        deadlock-1 [BLOCKED] 等待锁 java.lang.Object@404b9385，当前持有者: deadlock-2
        deadlock-2 [BLOCKED] 等待锁 java.lang.Object@7b23ec81，当前持有者: deadlock-1
        ```

        `findDeadlockedThreads()` 能够检测平台线程之间由对象监视器以及可拥有同步器（如 `ReentrantLock`）构成的锁闭环；由于它触发的遍历开销较高，线上仅适合作为低频诊断或应急自检手段，不应放到热路径高频轮询。

## 参考资料

- [Java Language Specification, Java SE 21 — Chapter 17: Threads and Locks](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html)
- [Java SE 21 API — `java.lang.Thread`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Thread.html)
- [Java SE 21 API — `java.lang.ThreadLocal`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/ThreadLocal.html)
- [Java SE 21 API — `java.util.concurrent.Phaser`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Phaser.html)
- [Java SE 21 API — `java.util.concurrent.atomic.AtomicInteger`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/atomic/AtomicInteger.html)
- [OpenJDK JEP 374: Deprecate and Disable Biased Locking](https://openjdk.org/jeps/374)
- [Java SE 21 Tools Reference — `jcmd`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jcmd.html)
- [The JSR-133 Cookbook for Compiler Writers](https://gee.cs.oswego.edu/dl/jmm/cookbook.html)
