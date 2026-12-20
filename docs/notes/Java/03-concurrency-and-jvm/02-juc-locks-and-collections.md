# JUC 锁、AQS 与并发容器

在内置监视器锁与基础内存模型之上，`java.util.concurrent`（JUC）提供了一套更细粒度的无锁原子类、显式锁框架、线程协作器与并发容器。本章依次剖析 CAS 原理与 `LongAdder` 分段累加、AQS 队列同步器架构、`ReentrantLock` / `ReadWriteLock` / `StampedLock` 的设计取舍、常用协作原语，以及 `ConcurrentHashMap`、`CopyOnWriteArrayList` 和 `BlockingQueue` 的底层实现与适用边界。完整代码均基于 JDK 21 LTS 验证（绝大多数 JUC 并发原语与新版 `ConcurrentHashMap` 自 Java 8 起可用，示例使用 JDK 21 的 `Thread.ofPlatform()` 启动工作线程）。

## CAS 原理、原子类与 `LongAdder`

### CAS 比较并交换与自旋边界

对于计数器、状态标志或单引用切换这类简单共享状态，每次更新都进入阻塞锁开销偏高。`java.util.concurrent.atomic` 下的原子类（`AtomicInteger`、`AtomicLong`、`AtomicReference` 等）基于处理器的**比较并交换（Compare-And-Swap, CAS）**指令实现无锁更新（底层通过 `VarHandle` / `Unsafe` 映射到 x86 `lock cmpxchg` 或 ARM `ldxr`/`stxr` 原子序列）。

CAS 接收三个操作数：目标内存位置、预期旧值与待写入新值。仅当内存当前值与预期旧值相等时，硬件才原子地将其替换为新值并返回 `true`；否则不修改内存并返回 `false`，由调用方重新读取最新值后重试。以初值为 `100` 的 `AtomicInteger` 为例，两条线程同时调用 `compareAndSet(100, 101)` 时，先成功的线程把值改写为 `101`，另一条线程因预期值失效而失败，需要读取 `101` 后再次尝试改写为 `102`。单纯自增应直接调用 `incrementAndGet()` 或 `getAndAdd()`，避免手写冗余循环。

使用 CAS 无锁循环时，需要关注三类典型约束：

1. **ABA 问题**：若共享值经历 `A → B → A` 两次变更，普通 CAS 只比对当前值是否仍为 `A`，无法察觉中间状态已经变化。在无锁链表或对象复用池等对中间修改敏感的场景中，应使用 `AtomicStampedReference` 绑定整型版本号，或用 `AtomicMarkableReference` 附加布尔标记一并校验。
2. **高竞争自旋与副作用**：当大量线程同时争抢同一个原子变量时，失败线程会反复重试消耗 CPU。若使用 `updateAndGet(fn)` / `accumulateAndGet(...)` 传入自定义更新函数，函数体应当保持纯计算、无外部副作用（如发消息、写日志），因为重试期间该函数可能被执行多次。
3. **单变量作用范围**：单条 CAS 指令只能保护单个内存位置。需要保证多个关联字段一起变更时，可将它们封装为不可变 `record` 对象并交由单个 `AtomicReference` 整体替换，或者退回使用同一把互斥锁保护。

### `AtomicLong` 与 `LongAdder` 的分段累加设计

在监控打点、QPS 统计等**写远多于读**的高并发场景中，所有线程都对 `AtomicLong` 里的同一个 `value` 字段执行 CAS，会导致多核 CPU 缓存行在各核心间剧烈失效与重试。`LongAdder`（继承自 `Striped64`）采用**空间换时间**的分散热点策略：

- **低竞争快路径**：无争用时直接对单一基准字段 `base` 执行 CAS 更新，内存与指令开销与 `AtomicLong` 接近。
- **高竞争分段累加**：探测到 CAS 失败后，按需懒初始化并扩容 `Cell[]` 数组，根据线程探测哈希将不同线程的写操作散列到各自独立的 `Cell` 槽位上累加。OpenJDK 在 `Cell` 类上使用 `@Contended` 填充缓存行，减少相邻计数单元之间的伪共享（False Sharing）。
- **读取汇总与最终一致边界**：调用 `sum()` 时遍历累加 `base` 与所有非空 `Cell` 的值，过程不加全局锁。因此并发写入尚未结束时，`sum()` 返回的是最终一致的近似汇总，不一定对应某一精确瞬间。它适合请求量监控、耗时分布统计等观测指标，但不适合用来判断“最后一个库存名额是否扣减成功”或生成全局递增序号。

> 像扣库存、余额扣减这类“先校验剩余额度再更新”的业务，单机内必须借助互斥锁或基于旧值条件校验的 CAS（如 `AtomicLong.compareAndSet`）让检查与写入作为一个整体生效；跨越多个服务实例时，则要依赖数据库行锁、条件更新或分布式事务机制（详见 [事务与并发锁](../05-data-and-persistence/02-transactions-and-locking.md)）。

下面的程序演示 `AtomicStampedReference` 借助版本号拦截 ABA 更新，以及 4 个线程并发累加 `LongAdder` 后的最终汇总：

```java title="CasAndAdderDemo.java"
import java.util.concurrent.atomic.AtomicStampedReference;
import java.util.concurrent.atomic.LongAdder;

public class CasAndAdderDemo {
    public static void main(String[] args) throws InterruptedException {
        // 1. AtomicStampedReference 通过版本号识别 ABA
        AtomicStampedReference<String> ref = new AtomicStampedReference<>("A", 1);
        int initialStamp = ref.getStamp();

        // 模拟其他线程将值 A -> B -> A，版本号递增 1 -> 2 -> 3
        ref.compareAndSet("A", "B", 1, 2);
        ref.compareAndSet("B", "A", 2, 3);

        boolean staleCas = ref.compareAndSet("A", "C", initialStamp, initialStamp + 1);
        System.out.println("旧版本号 CAS 是否成功: " + staleCas
            + ", 当前值=" + ref.getReference() + ", 当前版本=" + ref.getStamp());

        boolean freshCas = ref.compareAndSet("A", "C", ref.getStamp(), ref.getStamp() + 1);
        System.out.println("新版本号 CAS 是否成功: " + freshCas
            + ", 当前值=" + ref.getReference() + ", 当前版本=" + ref.getStamp());

        // 2. LongAdder 多线程分段累加
        LongAdder adder = new LongAdder();
        Thread[] workers = new Thread[4];
        for (int i = 0; i < workers.length; i++) {
            workers[i] = Thread.ofPlatform().start(() -> {
                for (int j = 0; j < 25_000; j++) {
                    adder.increment();
                }
            });
        }
        for (Thread t : workers) {
            t.join();
        }
        System.out.println("LongAdder 最终汇总   : " + adder.sum());
    }
}
```

输出：

```text
旧版本号 CAS 是否成功: false, 当前值=A, 当前版本=3
新版本号 CAS 是否成功: true, 当前值=C, 当前版本=4
LongAdder 最终汇总   : 100000
```

## AQS 队列同步器与 CLH 队列模型

`AbstractQueuedSynchronizer`（简称 **AQS**）是 `ReentrantLock`、`ReentrantReadWriteLock`、`Semaphore`、`CountDownLatch` 等大多数 JUC 同步器的底层框架。它借助模板方法模式统一封装了线程入队、挂起阻塞、后继唤醒以及中断/超时取消等基础设施，子类只需聚焦“同步状态如何判定获取与释放”。

### 核心组件：`state`、CLH 队列与条件队列

AQS 的运转围绕三部分展开：

1. **同步状态 `private volatile int state`**：通过 `getState()`、`setState()` 与 `compareAndSetState()` 原子维护，不同同步器赋予其各自语义：
   - `ReentrantLock`：`0` 表示空闲，`>= 1` 表示当前独占线程的重入次数；
   - `Semaphore`：剩余可用许可数；
   - `CountDownLatch`：尚未归零的倒计数值；
   - `ReentrantReadWriteLock`：将 32 位拆分为两部分，高 16 位记录共享读锁总持有数，低 16 位记录独占写锁重入次数。
2. **CLH 变体双向同步队列**：当线程尝试修改 `state` 失败时，AQS 将线程包装为队列节点，通过 CAS 原子追加到双向等待队列尾部，随后调用 `LockSupport.park()` 使其挂起进入 `WAITING` 状态（而非像原始 CLH 锁那样持续占用 CPU 忙等）。锁持有者释放资源后，从哨兵头节点 `head` 向后查找首个有效等待节点，调用 `LockSupport.unpark()` 将其唤醒重新参与竞争。
3. **条件队列（`ConditionObject`）**：每个 `Condition` 实例维护独立的单向等待链表。调用 `condition.await()` 会释放已持有的独占锁并将节点移入条件队列挂起；调用 `condition.signal()` 仅把条件队列头节点转移回主同步队列尾部，线程重新竞争到独占锁后才从 `await()` 返回。

```mermaid
flowchart LR
    ST["volatile int state 同步状态"] -->|"CAS 竞争失败"| TAIL["CLH 双向队列尾插入队"]
    HEAD["head 虚哨兵节点"] <-->|"prev / next"| N1["等待节点 1 (park)"]
    N1 <-->|"prev / next"| TAIL
    HEAD -->|"释放锁 unpark 后继"| N1
    COND["ConditionObject 单向条件队列"] -->|"signal() 节点转移回主队列"| TAIL
    HEAD -.->|"await() 释放锁挂起"| COND
```

基于 AQS 自定义同步器时，独占模式重写受保护的 `tryAcquire(int)` 与 `tryRelease(int)`，共享模式重写 `tryAcquireShared(int)` 与 `tryReleaseShared(int)` 即可复用整套排队与唤醒机制。

## `ReentrantLock`、公平策略与 `Condition`

`ReentrantLock` 实现了 `Lock` 接口，与语言内置的 `synchronized`（详见 [线程模型与 Java 内存模型（JMM）](01-threads-and-jmm.md)）同属可重入互斥锁，但在中断响应、超时控制、公平策略和多条件队列方面提供更细粒度的控制：

| 对比维度 | `synchronized` | `ReentrantLock` |
| :--- | :--- | :--- |
| 实现层次 | JVM 字节码监视器（`monitorenter`/`monitorexit`） | JDK 纯 Java 类（基于 AQS） |
| 锁释放方式 | 退出作用域或抛异常时由 JVM 自动释放 | 必须在 `finally` 块中显式调用 `unlock()` |
| 等待中断 | 不支持（阻塞等待监视器时无法被 `interrupt()` 打断） | 支持 `lockInterruptibly()` 响应中断 |
| 超时与非阻塞尝试 | 不支持 | 支持 `tryLock()` 与 `tryLock(timeout, unit)` |
| 公平性策略 | 仅非公平 | 构造器可选非公平（默认）或公平锁 `new ReentrantLock(true)` |
| 条件等待队列 | 单一 `_WaitSet`（`wait`/`notifyAll`） | 可按业务语义创建多个独立 `Condition` 精准唤醒 |

### 非公平锁、公平锁与规范解锁习惯

`ReentrantLock` 默认采用**非公平模式**：当锁刚被释放时，恰好到达的新线程可以先尝试一次 CAS 直接抢占；如果成功，就省去了把队列头节点从内核挂起状态唤醒的上下文切换开销，因此整体吞吐量通常更高，代价是队列中线程可能偶发等待拉长。构造 `new ReentrantLock(true)` 启用**公平模式**后，线程在尝试获取锁前会通过 `hasQueuedPredecessors()` 检查同步队列里是否已有更早的等待者，若有则乖乖排到队尾。需要注意，公平锁保证的是竞争时按入队顺序获取，并不控制操作系统线程调度，且无参 `tryLock()` 按规范约定始终允许插队（若希望尝试加锁同时遵守公平排队，可使用 `tryLock(0, TimeUnit.SECONDS)`）。

编写显式加锁代码时，应当把 `lock()` 或 `lockInterruptibly()` 放在 `try` 块**之前**：

```java
lock.lockInterruptibly();
try {
    // 临界区操作
} finally {
    lock.unlock();
}
```

这样一来，如果加锁过程中线程被中断抛出 `InterruptedException`，代码不会进入 `finally`，避免了在未持有锁的情况下调用 `unlock()` 抛出 `IllegalMonitorStateException` 并掩盖原始异常。

下面的示例利用 `ReentrantLock` 配合 `notFull`、`notEmpty` 两个独立 `Condition` 实现有界阻塞队列：放入元素后仅精准唤醒等待数据的消费者，取出元素后仅精准唤醒等待空位的生产者：

```java title="BoundedQueueConditionDemo.java"
import java.util.ArrayDeque;
import java.util.Queue;
import java.util.concurrent.locks.Condition;
import java.util.concurrent.locks.ReentrantLock;

public class BoundedQueueConditionDemo {
    static final class BoundedQueue<T> {
        private final Queue<T> items = new ArrayDeque<>();
        private final int capacity;
        private final ReentrantLock lock = new ReentrantLock();
        private final Condition notFull = lock.newCondition();
        private final Condition notEmpty = lock.newCondition();

        BoundedQueue(int capacity) {
            this.capacity = capacity;
        }

        public void put(T item) throws InterruptedException {
            lock.lockInterruptibly();
            try {
                while (items.size() == capacity) {
                    notFull.await();
                }
                items.add(item);
                notEmpty.signal();
            } finally {
                lock.unlock();
            }
        }

        public T take() throws InterruptedException {
            lock.lockInterruptibly();
            try {
                while (items.isEmpty()) {
                    notEmpty.await();
                }
                T item = items.remove();
                notFull.signal();
                return item;
            } finally {
                lock.unlock();
            }
        }
    }

    public static void main(String[] args) throws InterruptedException {
        BoundedQueue<Integer> queue = new BoundedQueue<>(2);
        StringBuilder out = new StringBuilder();
        Thread producer = Thread.ofPlatform().start(() -> {
            try {
                for (int i = 1; i <= 5; i++) {
                    queue.put(i * 10);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        Thread consumer = Thread.ofPlatform().start(() -> {
            try {
                for (int i = 1; i <= 5; i++) {
                    if (i > 1) {
                        out.append(" -> ");
                    }
                    out.append(queue.take());
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        producer.join();
        consumer.join();
        System.out.println("消费序列: " + out);
    }
}
```

输出：

```text
消费序列: 10 -> 20 -> 30 -> 40 -> 50
```

## 读写锁 `ReadWriteLock` 与乐观读 `StampedLock`

### `ReentrantReadWriteLock` 与锁降级规则

对于读远多于写的本地配置缓存或路由表，普通互斥锁会让只读请求彼此串行等待。`ReentrantReadWriteLock` 将锁拆分为共享读锁（`readLock()`）与独占写锁（`writeLock()`），遵循**读读共享、读写互斥、写写互斥**。

使用读写锁时，写锁向读锁转换与读锁向写锁转换的行为并不对称：

- **允许锁降级（写锁 → 读锁）**：同一线程持有写锁修改完数据后，在释放写锁前先获取读锁，再释放写锁，最后读取完毕释放读锁。这样可以防止在“释放写锁到紧接着读取数据”的间隙被其他写线程插队改写，保持当前线程看到的视图一致，同时放行其他并发读者。
- **禁止锁升级（读锁 → 写锁）**：已持有读锁的线程若不先释放读锁就直接申请写锁，由于写锁要求所有读锁计数归零而当前线程自己尚未释放，会立即导致单线程自死锁。

### `StampedLock` 的乐观读模式

在极高并发的纯读负载下，`ReentrantReadWriteLock` 每次获取与释放读锁仍然需要用 CAS 更新共享的 `state` 变量，导致多核缓存行反复争用，且源源不断的读请求可能造成写线程饥饿。`StampedLock`（自 Java 8 引入）为此提供三种模式，每次加锁返回一个 `long stamp` 邮戳凭证：

1. **写锁 `writeLock()`**：独占锁，释放时传入对应邮戳 `unlockWrite(stamp)`。
2. **悲观读锁 `readLock()`**：共享锁，与写锁互斥，释放时调用 `unlockRead(stamp)`。
3. **乐观读 `tryOptimisticRead()`**：**不加锁、不修改共享状态**，仅读取当前版本戳。线程先把共享字段拷贝到局部变量，再调用 `validate(stamp)` 校验读取期间是否有写锁介入；若返回 `true`，说明局部变量组成了一致快照，零锁开销完成读取；若返回 `false`，再退化为悲观 `readLock()` 重新读取。

> `StampedLock` 有两项使用边界：**不支持重入**（同一线程嵌套调用 `writeLock()` 会直接自我死锁），且**不支持 `Condition`**。另外，普通的 `readLock()` 与 `writeLock()` 在等待期间不响应中断，若业务需要支持取消等待，应改用 `readLockInterruptibly()` 或 `writeLockInterruptibly()`。

下面的坐标点示例展示了标准的乐观读与退化悲观读模板：

```java title="StampedLockPointDemo.java"
import java.util.concurrent.locks.StampedLock;

public class StampedLockPointDemo {
    static final class Point {
        private double x;
        private double y;
        private final StampedLock lock = new StampedLock();

        void move(double deltaX, double deltaY) {
            long stamp = lock.writeLock();
            try {
                x += deltaX;
                y += deltaY;
            } finally {
                lock.unlockWrite(stamp);
            }
        }

        double distanceFromOrigin() {
            long stamp = lock.tryOptimisticRead();
            double currentX = x;
            double currentY = y;
            if (!lock.validate(stamp)) {
                // 乐观读期间发生过写操作，退化为悲观读锁重新读取
                stamp = lock.readLock();
                try {
                    currentX = x;
                    currentY = y;
                } finally {
                    lock.unlockRead(stamp);
                }
            }
            return Math.hypot(currentX, currentY);
        }
    }

    public static void main(String[] args) {
        Point p = new Point();
        p.move(3.0, 4.0);
        System.out.printf("首次乐观读距离: %.1f%n", p.distanceFromOrigin());
        p.move(3.0, 4.0);
        System.out.printf("再次移动后距离: %.1f%n", p.distanceFromOrigin());
    }
}
```

输出：

```text
首次乐观读距离: 5.0
再次移动后距离: 10.0
```

## 线程协作器：`CountDownLatch`、`CyclicBarrier` 与 `Semaphore`

JUC 在 AQS 与 `ReentrantLock` 之上封装了三种高频线程协调工具，各自面向不同的协作语义：

| 协作器 | 核心语义 | 可否复用 | 底层机制 | 典型适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `CountDownLatch` | 一个或多个线程 `await()` 等待其余线程完成 `N` 次 `countDown()` | 否（一次性） | AQS 共享模式 | 服务启动等待多个子模块预热；主线程等待并行分片任务全部汇总 |
| `CyclicBarrier` | `N` 个参与线程调用 `await()` 互相等待，到齐后一齐放行并可选执行屏障回调 | 是（自动重置或显式 `reset()`） | `ReentrantLock` + `Condition` | 多阶段迭代并行计算、并发压测统一起跑线 |
| `Semaphore` | 维护 `N` 个并发许可，`acquire()` 申请许可、`release()` 归还许可 | 动态借还 | AQS 共享模式（可选公平/非公平） | 数据库/RPC 连接并发限流、保护脆弱下游资源的并发上限 |

下面的综合示例组合了三种协作器：用 `Semaphore(2)` 限制同时访问资源的并发数为 `2`，用 `CyclicBarrier` 协调 4 个工作线程同步推进两个阶段，最后用 `CountDownLatch` 通知主线程完成汇总：

```java title="SynchronizersDemo.java"
import java.util.concurrent.BrokenBarrierException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;

public class SynchronizersDemo {
    public static void main(String[] args) throws InterruptedException {
        int workerCount = 4;
        Semaphore permits = new Semaphore(2); // 最多 2 个线程同时进入受限区
        CountDownLatch allDone = new CountDownLatch(workerCount);
        AtomicInteger maxInFlight = new AtomicInteger(0);
        AtomicInteger inFlight = new AtomicInteger(0);
        AtomicInteger phaseDone = new AtomicInteger(0);

        CyclicBarrier barrier = new CyclicBarrier(workerCount, () ->
            System.out.println("屏障汇总: 第 " + phaseDone.incrementAndGet() + " 阶段全部到达")
        );

        for (int i = 0; i < workerCount; i++) {
            Thread.ofPlatform().start(() -> {
                try {
                    // 阶段 1：受 Semaphore 限流保护
                    permits.acquire();
                    try {
                        int active = inFlight.incrementAndGet();
                        maxInFlight.accumulateAndGet(active, Math::max);
                        Thread.sleep(40);
                    } finally {
                        inFlight.decrementAndGet();
                        permits.release();
                    }
                    barrier.await();

                    // 阶段 2：屏障自动重置后复用
                    Thread.sleep(20);
                    barrier.await();
                } catch (InterruptedException | BrokenBarrierException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    allDone.countDown();
                }
            });
        }

        allDone.await();
        System.out.println("最大同时并发许可占用 <= 2: " + (maxInFlight.get() <= 2));
        System.out.println("CountDownLatch 归零，所有任务完成");
    }
}
```

输出：

```text
屏障汇总: 第 1 阶段全部到达
屏障汇总: 第 2 阶段全部到达
最大同时并发许可占用 <= 2: true
CountDownLatch 归零，所有任务完成
```

## `ConcurrentHashMap` 的底层演进与并发更新

普通的 `HashMap` 在多线程并发写入时会丢失更新甚至破坏桶链表或树结构（详见 [集合框架与底层结构](../02-core-libraries/02-collections-framework.md)），而 `Hashtable` 与 `Collections.synchronizedMap` 用单把全局锁串行化全部读写，高并发下吞吐受限。并发键值存储的标准实现是 `ConcurrentHashMap`。

### 从 JDK 7 分段锁到 JDK 8+ CAS + 桶头 `synchronized`

JDK 8 对 `ConcurrentHashMap` 进行了彻底重构，并一直沿用至 JDK 21：

| 演进维度 | JDK 7 `ConcurrentHashMap` | JDK 8～JDK 21 `ConcurrentHashMap` |
| :--- | :--- | :--- |
| 数据结构 | `Segment[]` + `HashEntry[]` + 链表 | `Node<K,V>[] table` + 链表 + 红黑树（`TreeBin`） |
| 锁机制 | `Segment` 继承 `ReentrantLock`，默认 16 段 | 空桶采用 **CAS** 无锁写入，非空桶仅锁住**当前桶头节点 `synchronized`** |
| 最大并发度 | 受限于初始化时固定的分段数 | 随哈希表数组 `table.length` 扩容线性提升 |
| 读操作 `get()` | 依赖 `volatile` 读（多数无锁） | `table`、`Node.val`、`Node.next` 均为 `volatile`，全程无锁 |
| 扩容机制 | 单段独立扩容 | **多线程协同扩容**：遇到 `ForwardingNode` 标记的写线程会分片协助迁移 |
| 计数统计 | 锁住全部分段累加 | 沿用 `LongAdder` 分段思想（`baseCount` + `CounterCell[]`），`mappingCount()` 返回近似值 |

落在不同桶中的写入可以彼此并行，而落入同一个桶的更新需要竞争同一把桶头锁。因此自定义键类型时，良好的 `hashCode()` 分布不仅影响查找链长，还直接关系到并发写入时的锁竞争程度。

### 禁止 `null` 键值与复合原子操作

使用 `ConcurrentHashMap` 时有两处常见误区：

1. **禁止 `null` 键与 `null` 值**：在单线程 `HashMap` 中，`map.get(k) == null` 还可以再调用 `containsKey(k)` 区分“键不存在”还是“映射值为 `null`”；在并发场景下，两次调用之间其他线程可能正好插入或删除该键，语义无法消除二义性。因此 `ConcurrentHashMap` 在写入 `null` 键或 `null` 值时会直接抛出 `NullPointerException`。
2. **单个方法线程安全不等于复合操作原子**：例如先调用 `int old = map.getOrDefault(id, 0)`，加一后再 `map.put(id, old + 1)`，虽然两次方法调用各自线程安全，但中间的加法不在锁内，两个线程同时读到同一个旧值就会覆盖彼此的写入。同样，手写 `if (!map.containsKey(k)) map.put(k, init())` 也可能让多个线程重复执行 `init()`；即便换成 `putIfAbsent(k, init())`，由于 Java 参数按值先求值，`init()` 在进入方法前依然会被无条件调用。针对同一键的“查-改-写”复合更新，应直接使用桶内加锁的原子复合方法：
   - 累加聚合优先使用 `merge(key, 1, Integer::sum)`；
   - 懒加载初始化优先使用 `computeIfAbsent(key, k -> init())`（仅在键确实缺失时才执行映射函数）；
   - 复杂条件更新使用 `compute(key, (k, oldVal) -> ...)`。

## `CopyOnWriteArrayList` 与 `BlockingQueue` 家族

### `CopyOnWriteArrayList`：写时复制与快照迭代

`CopyOnWriteArrayList` 内部只持有一个 `private transient volatile Object[] array` 引用。所有只读访问（`get`、下标访问、迭代器遍历）全程无锁；每次修改（`add`/`set`/`remove`）在内置锁保护下将原数组完整拷贝出一份新数组，在新数组上完成变更后再原子切换 `array` 引用：

- **弱一致快照迭代**：迭代器创建时捕获当时的底层数组引用，遍历期间其他线程的增删不会影响当前迭代，也不会抛出 `ConcurrentModificationException`（但迭代期间调用 `iterator.remove()` 会抛出 `UnsupportedOperationException`）。
- **适用边界**：仅适合**读多写极少且元素规模不大**的场景，例如事件监听器注册表、小型路由黑白名单。如果写入频繁或集合较大，频繁全量拷贝数组会迅速放大对象分配速率与 GC 压力。

### `BlockingQueue` 四组 API 与实现选型

`BlockingQueue` 是生产者-消费者解耦通道和线程池任务缓冲的基础接口，它在队满入队或队空出队时提供四组行为语义：

| 操作 | 抛异常 | 返回特殊值 | 无限期阻塞 | 超时阻塞 |
| :--- | :--- | :--- | :--- | :--- |
| 入队 | `add(e)` | `offer(e)`（失败返回 `false`） | `put(e)` | `offer(e, timeout, unit)` |
| 出队 | `remove()` | `poll()`（队空返回 `null`） | `take()` | `poll(timeout, unit)` |
| 查看队头 | `element()` | `peek()`（队空返回 `null`） | 不适用 | 不适用 |

常见实现类的结构差异与选型依据如下：

| 实现类 | 是否有界 | 底层结构与锁策略 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `ArrayBlockingQueue` | 强制有界 | 循环数组 + 单把 `ReentrantLock` + 双 `Condition`（可选公平） | 固定缓冲上限的生产者-消费者队列 |
| `LinkedBlockingQueue` | 可选有界（无参默认 `Integer.MAX_VALUE`） | 单向链表 + 读写分离两把锁（`putLock` / `takeLock`），吞吐高于单锁数组 | 高吞吐任务缓冲队列（生产环境建议显式指定有界容量以防 OOM） |
| `PriorityBlockingQueue` | 无界（自动扩容） | 二叉最小堆 + 单锁（元素实现 `Comparable` 或传入 `Comparator`） | 按优先级出队的调度任务 |
| `DelayQueue` | 无界 | 包装 `PriorityQueue` + Leader-Follower 定时等待 | 延迟触发任务、订单超时关单、本地缓存过期清理 |
| `SynchronousQueue` | 零容量 | 无内部缓冲，基于双重栈/队列直接完成线程间元素交接 | 低排队延迟的直接交付型线程池（见 [线程池与 CompletableFuture](03-executors-and-async.md)） |

下面的程序综合演示 `ConcurrentHashMap.merge` 原子聚合词频、`CopyOnWriteArrayList` 遍历快照隔离，以及 `ArrayBlockingQueue` 配合毒丸（Poison Pill）标记平滑结束消费循环：

```java title="ConcurrentCollectionsDemo.java"
import java.util.List;
import java.util.TreeMap;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;

public class ConcurrentCollectionsDemo {
    public static void main(String[] args) throws InterruptedException {
        // 1. ConcurrentHashMap.merge 原子聚合词频
        ConcurrentHashMap<String, Integer> counts = new ConcurrentHashMap<>();
        List.of("java", "jmm", "java", "aqs", "jmm", "java")
            .parallelStream()
            .forEach(w -> counts.merge(w, 1, Integer::sum));
        System.out.println("词频统计: " + new TreeMap<>(counts));

        // 2. CopyOnWriteArrayList 快照迭代（遍历期间写入不抛 ConcurrentModificationException）
        CopyOnWriteArrayList<String> listeners = new CopyOnWriteArrayList<>(List.of("L1", "L2"));
        StringBuilder snapshot = new StringBuilder();
        for (String item : listeners) {
            if ("L1".equals(item)) {
                listeners.add("L3");
            }
            if (!snapshot.isEmpty()) {
                snapshot.append(", ");
            }
            snapshot.append(item);
        }
        System.out.println("遍历快照: [" + snapshot + "]");
        System.out.println("写入后列表: " + listeners);

        // 3. ArrayBlockingQueue + 毒丸标记结束消费
        BlockingQueue<String> queue = new ArrayBlockingQueue<>(3);
        String poisonPill = "EOF";
        StringBuilder consumed = new StringBuilder();
        Thread producer = Thread.ofPlatform().start(() -> {
            try {
                for (String msg : List.of("order-1", "order-2", "order-3", poisonPill)) {
                    queue.put(msg);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        Thread consumer = Thread.ofPlatform().start(() -> {
            try {
                for (String msg = queue.take(); !poisonPill.equals(msg); msg = queue.take()) {
                    if (!consumed.isEmpty()) {
                        consumed.append(", ");
                    }
                    consumed.append(msg);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        producer.join();
        consumer.join();
        System.out.println("队列消费: [" + consumed + "]");
    }
}
```

输出：

```text
词频统计: {aqs=1, java=3, jmm=2}
遍历快照: [L1, L2]
写入后列表: [L1, L2, L3]
队列消费: [order-1, order-2, order-3]
```

阻塞队列如何与线程池的核心线程、临时线程及拒绝策略联动，将在下一篇 [线程池与 CompletableFuture](03-executors-and-async.md) 中继续展开。

## 习题

??? question "习题 1：使用 `ConcurrentHashMap` 与 `LongAdder` 构建高并发事件计数器"

    某埋点模块需要多线程统计各类事件（`login`、`pay`、`refund`）的发生次数。现有如下代码：

    ```java
    Integer old = map.get(event);
    map.put(event, old == null ? 1 : old + 1);
    ```

    1. 说明该写法在并发下为何会丢失计数；
    2. 改用 `ConcurrentHashMap<String, LongAdder>` 配合 `computeIfAbsent` 编写无竞态的完整程序；
    3. 说明在 `computeIfAbsent` 的映射函数内部再次修改同一个 `ConcurrentHashMap` 会引发什么风险。

    ??? note "参考解答"

        `get` + 加一 + `put` 由三步独立操作组成，两条线程同时读到相同的 `old` 值后会覆盖彼此的写入，导致最终计数偏小。结合 `ConcurrentHashMap<String, LongAdder>` 与 `computeIfAbsent`，可以在桶级别原子初始化计数器，并把高频递增分散到 `LongAdder` 的分段单元中：

        ```java title="Ex1ConcurrentWordCounter.java"
        import java.util.List;
        import java.util.TreeMap;
        import java.util.concurrent.ConcurrentHashMap;
        import java.util.concurrent.atomic.LongAdder;

        public class Ex1ConcurrentWordCounter {
            public static void main(String[] args) {
                ConcurrentHashMap<String, LongAdder> counter = new ConcurrentHashMap<>();
                List<String> events = List.of("login", "pay", "login", "refund", "pay", "login");

                events.parallelStream().forEach(event ->
                    counter.computeIfAbsent(event, k -> new LongAdder()).increment()
                );

                TreeMap<String, Long> sorted = new TreeMap<>();
                counter.forEach((k, v) -> sorted.put(k, v.sum()));
                System.out.println("事件统计: " + sorted);
            }
        }
        ```

        输出：

        ```text
        事件统计: {login=3, pay=2, refund=1}
        ```

        风险说明：`computeIfAbsent` 在计算新值期间会持有目标桶的头节点锁（空桶场景会插入临时 `ReservationNode` 占位并加锁）。若在映射 Lambda 中再次对同一个 `ConcurrentHashMap` 执行写操作，落入同一桶会直接抛出 `IllegalStateException: Recursive update`，跨桶并发交叉则可能触发桶级死锁。

??? question "习题 2：`ReentrantReadWriteLock` 锁降级实战与锁升级陷阱"

    解释为什么在 `ReentrantReadWriteLock` 中“持有读锁时直接申请写锁（锁升级）”会导致死锁，而“持有写锁时先申请读锁再释放写锁（锁降级）”是安全的。并编写一个完整可运行的 `ConfigCache` 示例，演示缓存失效时如何结合双重检查与锁降级完成线程安全的配置刷新。

    ??? note "参考解答"

        `ReentrantReadWriteLock` 获取写锁的前提是当前没有任何读锁且没有其他线程持有写锁。若线程 A 已持有读锁却直接请求写锁，写锁会因读锁计数非零而挂起等待，而唯一能释放读锁的正是被挂起的线程 A，从而形成单线程自死锁。相反，当线程 A 已独占写锁时，其他读写线程全部被挡在临界区外；此时线程 A 先获取读锁（读计数变为 `1`）再释放写锁，写锁释放后其他读线程可以立刻并发进入，同时因为线程 A 仍握有读锁，其他写线程在线程 A 完成本次读取之前无法覆盖刚刚刷新的数据。

        ```java title="Ex2LockDowngradeDemo.java"
        import java.util.concurrent.locks.ReentrantReadWriteLock;

        public class Ex2LockDowngradeDemo {
            static final class ConfigCache {
                private volatile boolean valid = false;
                private String value = "";
                private final ReentrantReadWriteLock rwLock = new ReentrantReadWriteLock();

                String getConfig() {
                    rwLock.readLock().lock();
                    if (!valid) {
                        // 必须先释放读锁，再申请写锁（禁止持读锁直接升级写锁）
                        rwLock.readLock().unlock();
                        rwLock.writeLock().lock();
                        try {
                            if (!valid) {
                                value = "db-host=10.0.0.12";
                                valid = true;
                            }
                            // 锁降级：释放写锁前先获取读锁，防止其他写线程在间隙篡改 value
                            rwLock.readLock().lock();
                        } finally {
                            rwLock.writeLock().unlock();
                        }
                    }
                    try {
                        return value;
                    } finally {
                        rwLock.readLock().unlock();
                    }
                }
            }

            public static void main(String[] args) {
                ConfigCache cache = new ConfigCache();
                System.out.println("首次加载配置: " + cache.getConfig());
                System.out.println("命中缓存配置: " + cache.getConfig());
            }
        }
        ```

        输出：

        ```text
        首次加载配置: db-host=10.0.0.12
        命中缓存配置: db-host=10.0.0.12
        ```

??? question "习题 3：基于 `DelayQueue` 实现按到期时间出队的延迟调度"

    设计一个实现 `Delayed` 接口的 `DelayedTask` 类（使用单调时钟 `System.nanoTime()` 记录到期时刻，避免系统挂钟回拨影响），向 `DelayQueue` 依次放入延迟 `120 ms`、`30 ms`、`70 ms` 的三个任务，并通过 `take()` 依次取出打印，验证出队顺序严格按到期先后排列。

    ??? note "参考解答"

        ```java title="Ex3DelayQueueDemo.java"
        import java.util.concurrent.DelayQueue;
        import java.util.concurrent.Delayed;
        import java.util.concurrent.TimeUnit;

        public class Ex3DelayQueueDemo {
            static final class DelayedTask implements Delayed {
                private final String name;
                private final long executeAtNanos;

                DelayedTask(String name, long delayMillis) {
                    this.name = name;
                    this.executeAtNanos = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(delayMillis);
                }

                String name() {
                    return name;
                }

                @Override
                public long getDelay(TimeUnit unit) {
                    return unit.convert(executeAtNanos - System.nanoTime(), TimeUnit.NANOSECONDS);
                }

                @Override
                public int compareTo(Delayed other) {
                    return Long.compare(this.executeAtNanos, ((DelayedTask) other).executeAtNanos);
                }
            }

            public static void main(String[] args) throws InterruptedException {
                DelayQueue<DelayedTask> queue = new DelayQueue<>();
                queue.put(new DelayedTask("task-slow", 120));
                queue.put(new DelayedTask("task-fast", 30));
                queue.put(new DelayedTask("task-mid", 70));

                for (int i = 0; i < 3; i++) {
                    DelayedTask task = queue.take();
                    System.out.println("到期执行: " + task.name());
                }
            }
        }
        ```

        输出：

        ```text
        到期执行: task-fast
        到期执行: task-mid
        到期执行: task-slow
        ```

        实现 `Delayed.compareTo` 时应直接用 `Long.compare(this.executeAtNanos, other.executeAtNanos)` 比较目标单调时间戳，既避免长整型相减溢出，也消除反复调用 `getDelay()` 引入的时间读取抖动。

## 参考资料

- [Java SE 21 API — `java.util.concurrent`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/package-summary.html)
- [Java SE 21 API — `AbstractQueuedSynchronizer`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/locks/AbstractQueuedSynchronizer.html)
- [Java SE 21 API — `ReentrantLock`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/locks/ReentrantLock.html)
- [Java SE 21 API — `StampedLock`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/locks/StampedLock.html)
- [Java SE 21 API — `ConcurrentHashMap`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ConcurrentHashMap.html)
- [Java SE 21 API — `LongAdder`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/atomic/LongAdder.html)
- [Java SE 21 API — `BlockingQueue`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/BlockingQueue.html)
