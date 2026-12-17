# JUC 锁、AQS 与并发容器

页面阅读量存在 `ConcurrentHashMap` 里。先用 `getOrDefault(id, 0)` 取旧值，加一后再 `put` 回去，两个请求同时进来仍有可能少算一次。

这两个方法各自都能安全地并发调用，但中间隔着一次加法。用 `counts.merge(id, 1, Integer::sum)`，对同一个键的这次更新就能一起完成。

## CAS 原理、`Atomic*` 与 `LongAdder`

### 两个线程同时更新一个值

假设计数器是 `AtomicInteger`，初值为 100。A、B 都执行 `compareAndSet(100, 101)`。先成功的那个把值改成了 101，另一个发现它已经不是 100，返回 `false`。这一步叫比较并交换（CAS）。

如果 B 也要加一次，得重新读出 101，再尝试把它改成 102。只想做加法，直接用 `incrementAndGet()` 更合适。

手写 CAS 循环时，下面三个问题容易被忽略。

1. **ABA**。值从 A 变成 B 又变回 A，单看值就发现不了中间那次变化。需要区分两次 A 时，可以用 `AtomicStampedReference` 一并比较版本号。
2. **重试次数**。很多线程同时修改一个变量，失败的一方可能反复重试。更新函数若包含发消息等副作用，也可能重复执行。
3. **更新范围**。一次 CAS 针对一个变量。需要同时改两个字段时，可以让一个 `AtomicReference` 指向包含两个值的不可变对象，或者给相关读写加同一把锁。

### `AtomicLong` 与 `LongAdder` 的分段累加设计

监控里统计请求次数时，写得很频繁，可能每隔一秒才读一次。`LongAdder` 可以把更新分散到多个位置，读取时再求和。

- **低竞争路径**：直接对单一字段 `base` 执行 CAS 更新，开销与 `AtomicLong` 相近。
- 争用增加时，多个线程可以在不同的 `Cell` 上累加。OpenJDK 用填充减少相邻计数单元之间的伪共享。
- `sum()` 把 `base` 和各个单元的值相加。并发写入期间它不保证返回同一时刻的快照。如果每次调用都要拿到一个独立的序号，可以用 `AtomicLong.incrementAndGet()`。

```java title="CasAndAdderDemo.java"
import java.util.concurrent.atomic.AtomicStampedReference;
import java.util.concurrent.atomic.LongAdder;

public class CasAndAdderDemo {
    public static void main(String[] args) throws InterruptedException {
        // 1. AtomicStampedReference 通过版本号识别 ABA
        AtomicStampedReference<String> ref = new AtomicStampedReference<>("A", 1);
        int initialStamp = ref.getStamp();

        // 模拟其他线程将值 A -> B -> A，版本号随之递增 1 -> 2 -> 3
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

**输出**

```text
旧版本号 CAS 是否成功: false, 当前值=A, 当前版本=3
新版本号 CAS 是否成功: true, 当前值=C, 当前版本=4
LongAdder 最终汇总   : 100000
```

## AQS 队列同步器与 CLH 队列模型

`AbstractQueuedSynchronizer`（简称 **AQS**）是 `ReentrantLock`、`ReentrantReadWriteLock`、`Semaphore`、`CountDownLatch` 等多数 JUC 同步器的底层骨架。AQS 通过**模板方法模式**将线程排队、阻塞挂起、唤醒与中断取消等复杂逻辑统一封装，子类只需关注“同步状态如何获取与释放”。

### 核心组件：`state`、CLH 队列与条件队列

1. **同步状态 `private volatile int state`**：通过 `getState()`、`setState()` 与 `compareAndSetState()` 原子维护，语义由各同步器自由定义：
   - `ReentrantLock`：`0` 表示空闲，`>= 1` 表示当前线程的重入次数；
   - `Semaphore`：当前剩余可用许可数；
   - `CountDownLatch`：尚未归零的倒计数值；
   - `ReentrantReadWriteLock`：高 16 位记录读锁总持有数，低 16 位记录写锁重入次数。
2. **CLH 变体双向同步队列**：线程尝试获取资源失败时，AQS 将该线程包装为节点，以 CAS 原子追加到虚拟双向队列尾部，随后调用 `LockSupport.park()` 让线程进入 `WAITING` 状态（而非像传统 CLH 那样在 CPU 上忙等自旋）。当前持有者释放资源时，从 `head` 向后找到首个有效等待节点，调用 `LockSupport.unpark()` 唤醒它重新竞争。
3. **条件队列（`ConditionObject`）**：每个 `Condition` 独立维护一条单向等待链表。调用 `condition.await()` 会释放当前持有的独占锁并将节点挂入条件队列。调用 `condition.signal()` 仅将条件队列头节点转移回主同步队列尾部，待重新抢到锁后才从 `await()` 返回。

```mermaid
flowchart LR
    ST["volatile int state 同步状态"] -->|"CAS 竞争失败"| TAIL["CLH 双向队列尾插入队"]
    HEAD["head 虚哨兵节点"] <-->|"prev / next"| N1["等待节点 1 (park)"]
    N1 <-->|"prev / next"| TAIL
    HEAD -->|"释放锁 unpark 后继"| N1
    COND["ConditionObject 单向条件队列"] -->|"signal() 节点转移回主队列"| TAIL
    HEAD -.->|"await() 释放锁挂起"| COND
```

子类根据资源共享特性，只需按需重写两组受保护钩子方法即可完成自定义同步器：独占模式重写 `tryAcquire(int)` 与 `tryRelease(int)`。共享模式重写 `tryAcquireShared(int)` 与 `tryReleaseShared(int)`。

## `ReentrantLock` 公平锁、可中断与 `Condition`

`ReentrantLock` 实现了 `Lock` 接口，与语言内置 `synchronized`（详见 [线程模型与 JMM](01-threads-and-jmm.md)）都是可重入互斥锁，但提供了更丰富的并发控制能力。

| 对比维度 | `synchronized` | `ReentrantLock` |
| :--- | :--- | :--- |
| 实现层次 | JVM 字节码监视器（`monitorenter`/`monitorexit`） | JDK 纯 Java 类（基于 AQS） |
| 锁释放方式 | 退出作用域或抛异常时自动释放 | 必须在 `finally` 中显式调用 `unlock()` |
| 等待中断 | 不支持（等待监视器锁不可被 `interrupt()` 打断） | 支持 `lockInterruptibly()` 响应中断 |
| 超时与非阻塞尝试 | 不支持 | 支持 `tryLock()` 与 `tryLock(timeout, unit)` |
| 公平性策略 | 仅非公平 | 构造器可选非公平（默认）或公平锁 `new ReentrantLock(true)` |
| 条件等待队列 | 单一 `_WaitSet`（`wait`/`notifyAll`） | 可创建多个独立 `Condition` 精准唤醒 |

### 先排队的线程一定先拿到锁吗？

- 默认的非公平锁允许新到的线程先试一次。刚释放的锁可能被它直接拿走，队列里的线程需要继续等待。
- 公平锁在有竞争时倾向于让等待最久的线程先获取锁。它不能保证线程调度顺序，而且无参 `tryLock()` 仍然可以插队。

先成功拿到锁，再进入 `try`。这样即使加锁时被中断，`finally` 也不会去释放一把自己没有拿到的锁。

下面使用 `ReentrantLock` + 双 `Condition` 实现精准唤醒的有界队列。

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

        BoundedQueue(int capacity) { this.capacity = capacity; }

        public void put(T item) throws InterruptedException {
            lock.lockInterruptibly();
            try {
                while (items.size() == capacity) notFull.await();
                items.add(item);
                notEmpty.signal();
            } finally { lock.unlock(); }
        }

        public T take() throws InterruptedException {
            lock.lockInterruptibly();
            try {
                while (items.isEmpty()) notEmpty.await();
                T item = items.remove();
                notFull.signal();
                return item;
            } finally { lock.unlock(); }
        }
    }

    public static void main(String[] args) throws InterruptedException {
        BoundedQueue<Integer> queue = new BoundedQueue<>(2);
        StringBuilder out = new StringBuilder();
        Thread producer = Thread.ofPlatform().start(() -> {
            try { for (int i = 1; i <= 5; i++) queue.put(i * 10); }
            catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        });
        Thread consumer = Thread.ofPlatform().start(() -> {
            try {
                for (int i = 1; i <= 5; i++) {
                    if (i > 1) out.append(" -> ");
                    out.append(queue.take());
                }
            } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        });
        producer.join();
        consumer.join();
        System.out.println("消费序列: " + out);
    }
}
```

**输出**

```text
消费序列: 10 -> 20 -> 30 -> 40 -> 50
```

## 读写锁 `ReadWriteLock` 与乐观读 `StampedLock`

### `ReentrantReadWriteLock` 与锁降级规则

对于读多写少的本地缓存或路由表，互斥锁会让只读线程彼此阻塞。`ReentrantReadWriteLock` 将锁拆分为共享读锁（`readLock()`）与独占写锁（`writeLock()`），遵循**读读共享、读写互斥、写写互斥**。

从写锁换到读锁和从读锁换到写锁，过程并不对称。

- **允许锁降级（写锁 → 读锁）**：同一线程持有写锁修改数据后，在释放写锁前先获取读锁，再释放写锁，最后使用完毕释放读锁。这样能保证在“释放写锁到读取数据”的间隙不会被其他写线程插队覆盖，维持当前线程视图的一致性。
- **禁止锁升级（读锁 → 写锁）**：持有读锁的线程直接调用 `writeLock().lock()` 会永久阻塞导致自身死锁（写锁要求读锁计数归零，而当前线程自己尚未释放读锁）。

### `StampedLock` 的乐观读模式

高并发纯读场景下，`ReentrantReadWriteLock` 每次获取/释放读锁仍需通过 CAS 修改同一个共享 `state` 变量，导致多核 CPU 缓存行争用，且持续到来的读请求容易引发写线程饥饿。`StampedLock`（JDK 8 引入）为此提供三种访问模式，每次加锁返回一个 `long stamp` 邮戳凭证。

1. **写锁 `writeLock()`**：独占锁，释放需传入对应 `unlockWrite(stamp)`。
2. **悲观读锁 `readLock()`**：共享锁，与写锁互斥，释放调用 `unlockRead(stamp)`。
3. **乐观读 `tryOptimisticRead()`**：**不加锁、不修改共享状态**，仅读取当前版本戳。业务线程把共享字段拷贝到局部变量后，调用 `validate(stamp)` 检查读取期间是否有写锁介入——若返回 `true` 则数据快照一致，零锁开销结束。若返回 `false` 再退化为悲观 `readLock()` 重新读取。

> `StampedLock` 有两项硬性约束：**不支持重入**（同一线程嵌套调用 `writeLock()` 会直接死锁），且**不支持 `Condition`**。若需响应中断，应使用 `readLockInterruptibly()` / `writeLockInterruptibly()`。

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

**输出**

```text
首次乐观读距离: 5.0
再次移动后距离: 10.0
```

## 线程协作器：`CountDownLatch`、`CyclicBarrier` 与 `Semaphore`

JUC 在 AQS 与 `ReentrantLock` 之上封装了三类高频线程协作原语。

| 协作器 | 核心语义 | 可否重置复用 | 底层机制 | 典型适用场景 |
| :--- | :--- | :---: | :--- | :--- |
| `CountDownLatch` | 一个或多个线程 `await()` 等待其余线程完成 `N` 次 `countDown()` | 否（一次性） | AQS 共享模式 | 启动预热等待多个子模块初始化完成；并行拆分任务后主线程汇总 |
| `CyclicBarrier` | `N` 个参与线程调用 `await()` 相互等待，到齐后一齐放行并可选执行屏障回调 | 是（自动重置或调用 `reset()`） | `ReentrantLock` + `Condition` | 多阶段迭代并行计算、并发压测统一起跑线 |
| `Semaphore` | 维护 `N` 个并发许可，线程 `acquire()` 消费许可、`release()` 归还许可 | 动态借还 | AQS 共享模式（支持公平/非公平） | 数据库/RPC 连接池并发流控、保护下游脆弱依赖的并发上限 |

下面在一个完整示例中组合使用三者：用 `Semaphore` 限制同时访问资源的并发数为 2，用 `CyclicBarrier` 协调 4 个工作线程同步推进两阶段任务，用 `CountDownLatch` 通知主线程汇总。

```java title="SynchronizersDemo.java"
import java.util.concurrent.BrokenBarrierException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;

public class SynchronizersDemo {
    public static void main(String[] args) throws InterruptedException {
        int workerCount = 4;
        Semaphore permits = new Semaphore(2); // 最多 2 个线程同时进入临界资源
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

                    // 阶段 2：屏障重置后自动复用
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

**输出**

```text
屏障汇总: 第 1 阶段全部到达
屏障汇总: 第 2 阶段全部到达
最大同时并发许可占用 <= 2: true
CountDownLatch 归零，所有任务完成
```

## `ConcurrentHashMap` 的底层演进与并发更新

标准 `HashMap` 在多线程并发写入时会丢失更新甚至破坏结构（详见 [集合框架与底层结构](../02-core-libraries/02-collections-framework.md)），而 `Hashtable` 与 `Collections.synchronizedMap` 使用单把全局锁串行化所有读写。

高并发键值映射的标准选择是 `ConcurrentHashMap`。

### 从 JDK 7 分段锁到 JDK 8+ CAS + 桶头 `synchronized`

| 演进维度 | JDK 7 `ConcurrentHashMap` | JDK 8～JDK 21 `ConcurrentHashMap` |
| :--- | :--- | :--- |
| 数据结构 | `Segment[]` + `HashEntry[]` + 链表 | `Node<K,V>[] table` + 链表 + 红黑树（`TreeBin`） |
| 锁机制 | `Segment` 继承 `ReentrantLock`，默认 16 段 | 空桶用 **CAS** 无锁写入，非空桶仅锁**当前桶头节点 `synchronized`** |
| 最大并发度 | 受限于初始化时固定的 `Segment` 数量 | 随桶数组 `table.length` 扩容线性提升 |
| 读操作 `get()` | 依赖 `volatile` 读（多数无锁） | `table`、`Node.val`、`Node.next` 均为 `volatile`，全程无锁 |
| 扩容机制 | 单段独立扩容 | **多线程协同扩容**：遇到 `ForwardingNode` 标记桶的其他写线程会分片协助迁移 |
| 计数统计 | 锁住全部段求和 | 复用 `LongAdder` 思想（`baseCount` + `CounterCell[]`），`mappingCount()` 返回近似值 |

同一个桶中的更新可能需要互相等候，落在其他桶的更新仍有机会并行。所以自定义键的 `hashCode()` 如果总返回同一个数，影响的既有查找长度，也有并发更新时的锁竞争。

### 先查再写的两种问题

1. **禁止 `null` 键与 `null` 值**：在单线程 `HashMap` 中，`get(k) == null` 可再调用 `containsKey(k)` 判断键是否存在。但在并发场景下两次调用之间其他线程可能删除了该键，造成二义性。因此 `ConcurrentHashMap` 直接拒绝 `null` 键与 `null` 值（写入即抛 `NullPointerException`）。
2. `if (!map.containsKey(k)) map.put(k, init());` 可能让两个线程都执行初始化。已有值时希望跳过初始化，可以用 `computeIfAbsent`。`putIfAbsent(k, init())` 在进入方法之前就会先计算参数。

## `CopyOnWriteArrayList` 与 `BlockingQueue` 家族

### `CopyOnWriteArrayList`：写时复制与弱一致快照

`CopyOnWriteArrayList` 内部持有 `private transient volatile Object[] array`。

所有读操作（`get`、遍历）完全无锁。每次修改操作（`add`/`set`/`remove`）在内置锁保护下将原数组整份复制出新数组，在新数组上完成变更后再将 `array` 引用指向新数组。

- **快照迭代语义**：迭代器创建时捕获当时的底层数组引用，遍历途中其他线程的增删不会影响当前迭代，也绝不会抛出 `ConcurrentModificationException`（但迭代期间调用 `iterator.remove()` 会抛 `UnsupportedOperationException`）。
- **选型边界**：仅适合**极度读多写少且元素数量小**的场景（例如事件监听器列表、路由黑白名单）。写入频繁或列表较大时，全量数组拷贝会带来剧烈的内存分配与 GC 压力。

### `BlockingQueue` 四组 API 与核心实现选型

`BlockingQueue` 是构建生产者-消费者解耦通道与线程池工作队列的核心抽象，不同方法在队满/队空时的处理策略分为四组。

| 操作 | 抛异常 | 返回特殊值 | 无限期阻塞 | 超时阻塞 |
| :--- | :--- | :--- | :--- | :--- |
| 入队 | `add(e)` | `offer(e)`（`false`） | `put(e)` | `offer(e, timeout, unit)` |
| 出队 | `remove()` | `poll()`（`null`） | `take()` | `poll(timeout, unit)` |
| 窥视队头 | `element()` | `peek()`（`null`） | 不适用 | 不适用 |

常见实现类特性对比。

| 实现类 | 是否有界 | 底层结构与锁策略 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `ArrayBlockingQueue` | 强制有界 | 循环数组 + 单把 `ReentrantLock` + 双 `Condition`（可选公平） | 固定缓冲上限的生产者-消费者队列 |
| `LinkedBlockingQueue` | 可选有界（无参默认 `Integer.MAX_VALUE`） | 单向链表 + 读写分离两把锁（`putLock` / `takeLock`），吞吐高于单锁数组 | 高吞吐线程池任务队列（生产务必显式传有界容量防 OOM） |
| `PriorityBlockingQueue` | 无界（自动扩容） | 二叉最小堆 + 单锁（元素需 `Comparable` 或传 `Comparator`） | 按优先级调度的任务队列 |
| `DelayQueue` | 无界 | 包装 `PriorityQueue` + Leader-Follower 定时等待 | 延迟消息、订单超时关单、本地缓存过期清理 |
| `SynchronousQueue` | 零容量 | 无内部缓冲，基于双重栈/队列直接线程交接 | 高响应直接交付型线程池（见 [线程池与 CompletableFuture](03-executors-and-async.md)） |

下面的程序用到了 `ConcurrentHashMap.merge`、`CopyOnWriteArrayList` 遍历快照与 `ArrayBlockingQueue` 毒丸（Poison Pill）收尾模式。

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
            .parallelStream().forEach(w -> counts.merge(w, 1, Integer::sum));
        System.out.println("词频统计: " + new TreeMap<>(counts));

        // 2. CopyOnWriteArrayList 迭代快照语义（遍历时写入不抛 ConcurrentModificationException）
        CopyOnWriteArrayList<String> listeners = new CopyOnWriteArrayList<>(List.of("L1", "L2"));
        StringBuilder snapshot = new StringBuilder();
        for (String item : listeners) {
            if ("L1".equals(item)) listeners.add("L3");
            if (!snapshot.isEmpty()) snapshot.append(", ");
            snapshot.append(item);
        }
        System.out.println("遍历快照: [" + snapshot + "]");
        System.out.println("写入后列表: " + listeners);

        // 3. ArrayBlockingQueue + 毒丸结束消费
        BlockingQueue<String> queue = new ArrayBlockingQueue<>(3);
        String poisonPill = "EOF";
        StringBuilder consumed = new StringBuilder();
        Thread producer = Thread.ofPlatform().start(() -> {
            try {
                for (String msg : List.of("order-1", "order-2", "order-3", poisonPill)) queue.put(msg);
            } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        });
        Thread consumer = Thread.ofPlatform().start(() -> {
            try {
                for (String msg = queue.take(); !poisonPill.equals(msg); msg = queue.take()) {
                    if (!consumed.isEmpty()) consumed.append(", ");
                    consumed.append(msg);
                }
            } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        });
        producer.join();
        consumer.join();
        System.out.println("队列消费: [" + consumed + "]");
    }
}
```

**输出**

```text
词频统计: {aqs=1, java=3, jmm=2}
遍历快照: [L1, L2]
写入后列表: [L1, L2, L3]
队列消费: [order-1, order-2, order-3]
```

了解阻塞队列如何与线程池核心参数协同调度，继续阅读 [线程池与 CompletableFuture](03-executors-and-async.md)。

## 注意事项

如果值换成 `LongAdder`，可以让多个线程分散更新计数。更新仍在进行时，`sum()` 返回的数值未必对应某一个精确时刻。拿它画请求量趋势图很方便，用它判断最后一个名额该给谁就会有问题。

像扣库存这样需要检查旧值再更新的操作，要让检查和写入一起生效。涉及多台机器时，还得考虑[数据库里的并发更新](../05-data-and-persistence/02-transactions-and-locking.md)。

## 习题

??? question "习题 1　使用 `ConcurrentHashMap` 与 `LongAdder` 构建高并发事件计数器"

    某埋点模块需要多线程统计各类事件（`login`、`pay`、`refund`）的发生次数。有人写了下面这段代码。

    ```java
    Integer old = map.get(event);
    map.put(event, old == null ? 1 : old + 1);
    ```

    说明该写法为何在并发下会丢失计数。并改用 `ConcurrentHashMap<String, LongAdder>` 配合 `computeIfAbsent` 编写无竞态的完整实现。同时说明在 `computeIfAbsent` 的 Lambda 内部再次调用同一个 `map.put(...)` 会有何风险。

    ??? note "参考解答"

        `get` + 加 1 + `put` 是三步独立的非原子操作，两条线程同时读到相同的 `old` 值后会覆盖彼此的写入，导致计数偏小。使用 `ConcurrentHashMap<String, LongAdder>` 配合 `computeIfAbsent` 可将“按需原子创建桶内 `LongAdder`”与“高并发无锁分段自增”结合起来。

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

        **输出**

        ```text
        事件统计: {login=3, pay=2, refund=1}
        ```

        风险说明：`computeIfAbsent` 在写入新键前会占住目标桶的头节点锁（甚至在空桶处插入临时的 `ReservationNode` 占位并加锁）。如果在映射函数 Lambda 中再次修改同一个 `ConcurrentHashMap`，若落入同一桶会直接抛出 `IllegalStateException: Recursive update`，若跨桶并发交叉则可能触发桶级死锁。

??? question "习题 2　`ReentrantReadWriteLock` 锁降级实战与锁升级陷阱"

    解释为什么在 `ReentrantReadWriteLock` 中“持有读锁时申请写锁（锁升级）”会导致死锁，而“持有写锁时先申请读锁再释放写锁（锁降级）”是安全的。请编写一个完整可运行的 `ConfigCache` 类，演示在缓存失效时如何通过双重检查与锁降级完成线程安全的配置刷新。

    ??? note "参考解答"

        原因分析：`ReentrantReadWriteLock` 获取写锁的条件是“当前没有任何读锁且没有其他线程持有写锁”。若线程 A 已持有读锁，在不释放读锁的情况下请求写锁，写锁会因读锁计数非零而挂起等待，而唯一能释放读锁的线程 A 自己已经阻塞，从而发生单线程自死锁。相反，当线程 A 已独占写锁时，其他读写线程全部被挡在外面，此时线程 A 获取读锁（读计数变为 1）并随后释放写锁，写锁释放后其他读线程立刻可并发读取，同时因为线程 A 仍持有读锁，其他写线程在线程 A 完成本次读取前无法篡改刚刚刷新的数据。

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

        **输出**

        ```text
        首次加载配置: db-host=10.0.0.12
        命中缓存配置: db-host=10.0.0.12
        ```

??? question "习题 3　基于 `DelayQueue` 实现按到期时间出队的延迟调度"

    设计一个实现 `Delayed` 接口的 `DelayedTask` 类（使用单调时钟 `System.nanoTime()` 记录到期时刻，避免系统挂钟回拨影响），向 `DelayQueue` 依次投入延迟 120 ms、30 ms、70 ms 的三个任务，并通过 `take()` 依次取出打印，验证输出顺序严格按到期先后排列。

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

        **输出**

        ```text
        到期执行: task-fast
        到期执行: task-mid
        到期执行: task-slow
        ```

        提示：实现 `Delayed.compareTo` 时建议直接比较 `Long.compare(this.executeAtNanos, other.executeAtNanos)`，避免相减溢出或重复调用 `getDelay` 引入时间抖动。

## 参考资料

- [Java SE 21 API — `java.util.concurrent`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/package-summary.html)
- [Java SE 21 API — `AbstractQueuedSynchronizer`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/locks/AbstractQueuedSynchronizer.html)
- [Java SE 21 API — `StampedLock`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/locks/StampedLock.html)
- [Java SE 21 API — `ConcurrentHashMap`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ConcurrentHashMap.html)
- [Java SE 21 API — `LongAdder`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/atomic/LongAdder.html)
