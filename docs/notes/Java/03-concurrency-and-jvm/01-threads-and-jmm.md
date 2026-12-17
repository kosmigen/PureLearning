# 线程模型与 Java 内存模型（JMM）

两位读者几乎同时打开同一篇文章。访问日志里多了两条记录，阅读量却只从 100 涨到了 101。

同一个 JVM 里的两个线程 A 和 B 分别处理这两个请求，各调用了一次 `visit()`。

```java
private static volatile int views = 100;

static void visit() {
    views++;
}
```

`views` 已经声明为 `volatile`。即使 A 和 B 每次读到的都是当时的最新值，仍有可能少算一次。

## 两个线程都写回了 101

按 [Java 语言规范对后缀自增的定义](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.14.2)，这里的 `views++` 可以分成读取、加一和写回三步。

```java
int before = views;
int after = before + 1;
views = after;
```

`views` 是共享字段，`before` 是局部变量，A 和 B 各有一份。假设两个线程按下表的顺序执行。

| 步骤 | 线程 A | 线程 B | 共享的 `views` |
| --- | --- | --- | ---: |
| 1 | 读到 100 | | 100 |
| 2 | | 读到 100 | 100 |
| 3 | 写回 101 | | 101 |
| 4 | | 写回 101 | 101 |

B 读取 `views` 时，A 还没写，100 确实是当时的最新值。等 A 写入 101，B 手里的 `before` 还是 100。执行 `before + 1` 时，B 没有再读 `views`。

于是 B 又写了一遍 101。两个线程各加了一次，计数器却只增加了 1。这种现象叫作**丢失更新**（lost update）。

如果 B 晚一步，在 A 写完后才读，它拿到的就是 101，最终结果也就成了 102。

## 复现丢失更新

直接把 `views++` 放进两个线程里跑，可能每次都得到 102。要让程序稳定地输出 101，可以在 `int before = views;` 后面加一行，让先读完的线程等另一个线程读完。

[`Phaser`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Phaser.html) 可以让一组线程在指定的位置互相等待。`new Phaser(2)` 里的 2 指 A 和 B。主线程只负责启动它们，等它们结束后打印结果。

| 操作 | 作用 |
| --- | --- |
| `Thread.ofPlatform().start(task)` | 主线程启动一个平台线程，交给它执行 `task` |
| `bothRead.arriveAndAwaitAdvance()` | A 和 B 各调用一次，先到的等后到的 |
| `thread.join()` | 主线程等待指定的工作线程结束 |

程序里有两个初值为 100 的计数器。每次访问都给两个计数器各加一次，方便对照结果。

```java title="Main.java"
import java.util.concurrent.Phaser;
import java.util.concurrent.atomic.AtomicInteger;

public class Main {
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
        Thread a = Thread.ofPlatform().name("A").start(Main::visit);
        Thread b = Thread.ofPlatform().name("B").start(Main::visit);

        a.join();
        b.join();

        System.out.println("分开读写 = " + views);
        System.out.println("原子自增 = " + atomicViews.get());
    }
}
```

用 JDK 21 编译运行。

```bash
javac --release 21 -encoding UTF-8 Main.java
java Main
```

**输出**

```text
分开读写 = 101
原子自增 = 102
```

等 `arriveAndAwaitAdvance()` 返回，A 和 B 早已各自保存了一个 100。谁先写回都一样，`views` 最后只能是 101。

`atomicViews` 的更新过程不同。[`incrementAndGet()`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/atomic/AtomicInteger.html#incrementAndGet()) 把自增作为一次原子操作完成。先完成自增的线程得到 101，另一个得到 102。A 和 B 谁先谁后都不影响总数。

如果要把任务交给[线程池](03-executors-and-async.md)，还要留出足够的工作线程。只有一个线程的执行器会让第二个任务排在队列里，先执行的任务一直等不到它。

实际计数时，`visit()` 里只需保留 `atomicViews.incrementAndGet();`。`Phaser` 是为复现实验加的。

### 平台线程和虚拟线程

把程序里的两处 `ofPlatform()` 换成 `ofVirtual()`，再运行一次，输出仍然是 101 和 102。

在 `Thread.ofPlatform().name("A").start(Main::visit)` 这行代码里，`Main::visit` 是交给线程执行的任务。换掉 `ofPlatform()`，变的是[线程的调度方式](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Thread.html)。

| 线程 | 创建入口 | 调度方式 |
| --- | --- | --- |
| 平台线程 | `Thread.ofPlatform()` | 通常与操作系统的内核线程一一对应，由操作系统调度 |
| 虚拟线程 | `Thread.ofVirtual()` | 由 Java 运行时调度到平台线程上执行 |

`Phaser` 仍然要求两个线程都读完才能写回，换了调度方式也不影响这条约束。

## `join()` 与线程的执行顺序

主线程执行到 `a.join()` 时，要等 A 结束才能继续。此时 B 已经启动了。哪怕主线程一直停在这一行，B 也能照常执行 `visit()`。

假设 A 先结束，三个线程的执行过程可能是这样。

| 主线程 | 线程 A | 线程 B |
| --- | --- | --- |
| 启动 A 和 B | | |
| 在 `a.join()` 处等待 | 读取 100 | 读取 100 |
| | 写入 101，结束 | |
| 在 `b.join()` 处等待 | | 写入 101，结束 |
| 读取 101 | | |

就算把 `a.join()` 和 `b.join()` 交换位置，A 和 B 也照样能读到同一个 100。

| 概念 | 在计数程序里的含义 |
| --- | --- |
| **可见性** | 两次 `join()` 成功返回后，主线程能看到工作线程写下的结果。这个结果可以是 101。 |
| **原子性** | 一次自增作为一个整体生效。`incrementAndGet()` 有这项保证，`volatile int` 上的 `++` 没有。 |

## Java 内存模型与 happens-before

把打印 `views` 的那行代码移到两次 `join()` 之前，主线程可能读到 100，也可能读到 101。移回原处，这一行就只会打印 101。

Java 内存模型（Java Memory Model，JMM）规定了一次读取可以看到哪些写入。判断某次写入对另一个线程是否可见，通常要看两次操作之间有没有 [先行发生关系（happens-before）](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html#jls-17.4.5)。

| 规则 | 先行发生的动作 | 后续动作 |
| --- | --- | --- |
| 程序顺序 | 线程执行某个动作 | 该线程按程序顺序执行后续动作 |
| 线程启动 | 调用 `t.start()` | 线程 `t` 执行任务 |
| 线程结束 | 线程 `t` 执行的所有动作 | 另一个线程从 `t.join()` 成功返回，确认 `t` 已结束 |
| `volatile` | 写入一个 `volatile` 字段 | 按同步顺序随后读取同一个字段 |
| 监视器锁 | 释放一把锁 | 随后获得同一把锁 |

表里的规则可以连起来用。A 写入结果后结束，主线程从 `a.join()` 返回，接着读取结果。前半段由线程结束规则保证，后半段由主线程自己的程序顺序保证。合起来，A 的写入就先行发生于主线程的读取。这是 `happens-before` 的**传递性**。

### 分开统计，再求和

网站每天凌晨汇总前一天的访问日志。上午和下午的记录分成了两个文件，分别交给 A 和 B 统计。既然只需要一天的总数，两个线程就没必要每读到一条记录都去改同一个计数器。

示例用两个字符串数组代替日志文件，每个元素记录一次请求的路径。这里只统计对 `/java` 的访问。将程序单独保存为 `Main.java`。

```java title="Main.java"
public class Main {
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

**输出**

```text
上午 = 2
下午 = 1
合计 = 3
```

A 在自己的局部变量 `total` 里计数，算完后只写一次 `results[0]`。B 写的是 `results[1]`。它们共用一个数组，但[数组的每个元素都是独立的变量](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html#jls-17.4.1)，两份统计结果不会互相覆盖。

主线程在启动 A 之前填好了 `morning`，所以 A 能读到这三条记录。等 `a.join()` 成功返回，主线程也能读到 A 存入 `results[0]` 的 2。同样，主线程在 `b.join()` 返回之后读到下午的访问次数 1。

若把两个线程的赋值语句都改成 `results[0] += count(...)`，它们又得先读同一个元素，再各自写回。开头的漏计问题就回来了。

## 用 `volatile` 发布统计结果

凌晨查前一天的阅读量，页面上显示 0。究竟是昨天没人读，还是日志没统计完？

为了区分这两种情况，查询接口在统计期间返回 `-1`，统计结束后返回实际次数。这样，0 就只表示昨天无人访问。

每份日报对应一个 `Report` 对象。统计线程只调用一次 `publish`，之后不再改动这份日报。查询线程可以随时调用 `read`。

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

这里只有 `ready` 声明成了 `volatile`。假设统计线程调用 `publish(3)`，查询线程一旦读到 `ready` 为 `true`，就能读到 `total` 里的 3。

```text
统计线程    写 total  →  写 ready = true
                              ↓
查询线程                 读到 ready 为 true  →  读 total
```

统计线程先写 `total`，再把 `ready` 设为 `true`。查询线程先读到这个 `true`，才会去读 `total`。中间对 `ready` 的一写一读，把两个线程各自的程序顺序连了起来。

如果先写 `ready = true`，再写 `total = 3`，查询线程就可能刚好在这两行之间执行 `read()`。它看到 `ready` 已经是 `true`，读到的 `total` 却还是默认值 0。

## 同时统计阅读量和访客数

一篇新文章迎来第一位读者。假设代码先给阅读量加一，再把读者 ID 放进集合。恰好在这两行之间查询，页面就会显示 **1 次阅读，0 位访客**。

即使用 `AtomicInteger` 统计阅读量，也只能保证那一次加法。要让页面每次都拿到相互吻合的两个数字，写入和查询可以共用一把锁。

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

[`synchronized` 实例方法锁住的是当前对象](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html#jls-17.1)。同一个 `ArticleStats` 实例正在执行 `visit()` 时，另一个线程得等它退出，才能进入 `snapshot()`。这样，第一次访问前读到的是 `(0, 0)`，访问后读到的是 `(1, 1)`。

| 需求 | 实现方式 | 前提 |
| --- | --- | --- |
| 每次访问都给阅读量加一 | `AtomicInteger.incrementAndGet()` | 单个 JVM 内计数，数值在 `int` 范围内 |
| 汇总多份日志 | 分别计数，`join()` 后求和 | 允许等所有文件处理完再取总数 |
| 查询日报是否已生成 | 写入结果后设置 `volatile` 标志 | 每份结果只发布一次 |
| 同时查询阅读量和独立访客数 | 用同一把锁保护更新和查询 | 所有相关读写都遵守相同的加锁规则 |

## 线程卡在哪一步

假如把两个 `start()` 和两个 `join()` 交错写，先启动 A，等它结束后再启动 B，计数程序就不打印了。A 在 `Phaser` 处等 B，主线程在 `join()` 处等 A，启动 B 的那一行根本没机会执行。

这时可以抓一份线程转储。A 和主线程都可能显示为 `WAITING`。如果是 `snapshot()` 在等 `visit()` 释放同一把锁，查询线程会显示为 `BLOCKED`。

```mermaid
flowchart LR
    NEW["NEW 新建"] -->|"调用 start()"| RUN["RUNNABLE 可运行"]
    RUN -->|"等待进入 synchronized 监视器"| BLK["BLOCKED 阻塞"]
    BLK -->|"成功获取监视器锁"| RUN
    RUN -->|"wait() / join() / LockSupport.park()"| WAIT["WAITING 无限期等待"]
    WAIT -->|"等到目标线程结束 / unpark()"| RUN
    WAIT -->|"wait() 结束后重新争锁"| BLK
    RUN -->|"sleep(ms) / wait(ms) / join(ms) / parkNanos()"| TWAIT["TIMED_WAITING 限期等待"]
    TWAIT -->|"超时到期或提前唤醒"| RUN
    RUN -->|"run() 正常返回或未捕获异常"| TERM["TERMINATED 已终止"]
```

`start()` 让一个新线程开始执行。直接调用平台线程的 `run()` 只会在调用者所在的线程里执行方法。一个线程结束后不能再次 `start()`。

`RUNNABLE` 也包括等 CPU 调度的线程。平台线程在某些本地 I/O 调用中等待时，转储里同样可能显示为 `RUNNABLE`。判断线程在忙什么，要往下读它的调用栈。

??? example "按顺序观察六种状态"

    示例用一个带超时的等待和一次 `Object.wait()` 分别观察两种等待状态。主线程发出通知后暂时保留锁，就能看到工作线程在重新进入同步块时变成 `BLOCKED`。这里用 `getState()` 观察现象，业务代码用锁或同步工具协调进度。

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
                    throw new IllegalStateException("未观察到 " + expected);
                }
                Thread.sleep(1);
            }
            System.out.println(expected);
        }

        public static void main(String[] args) throws InterruptedException {
            Object monitor = new Object();
            var gate = new CountDownLatch(1);
            Thread worker = Thread.ofPlatform().daemon(true).unstarted(() -> {
                while (!run) Thread.onSpinWait();
                try {
                    if (!gate.await(10, TimeUnit.SECONDS)) return;
                    synchronized (monitor) {
                        while (!ready) monitor.wait();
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

    **一次输出**（观察有时间限制，长时间暂停调试可能超时）

    ```text
    NEW
    RUNNABLE
    TIMED_WAITING
    WAITING
    BLOCKED
    TERMINATED
    ```

### 让正在等待的线程退出

任务取消时，主线程可以调用 `worker.interrupt()`。工作线程接到信号后怎么处理，取决于它正在做的事。

| 工作线程在做什么 | 收到中断后的表现 |
| --- | --- |
| 在循环里计算 | 可以用 `isInterrupted()` 检查标志。静态方法 `Thread.interrupted()` 检查当前线程并清除标志 |
| 调用 `sleep`、`wait` 或 `join` 等待 | 抛出 `InterruptedException`，中断标志被清除 |
| 在 `LockSupport.park()` 处等待 | 可以返回，保留中断标志 |
| 等待进入 `synchronized` 代码块 | 仍要等监视器可用 |

下面的任务停在 `await()`，等一份暂时还没有生成的日报。主线程发出取消信号。即使信号先于 `await()` 到达，这个方法也能检测到中断。

```java title="InterruptCoopDemo.java"
import java.util.concurrent.CountDownLatch;

public class InterruptCoopDemo {
    public static void main(String[] args) throws InterruptedException {
        var report = new CountDownLatch(1);
        Thread worker = Thread.ofPlatform().start(() -> {
            try {
                report.await();
            } catch (InterruptedException e) {
                Thread self = Thread.currentThread();
                System.out.println("收到异常时 " + self.isInterrupted());
                self.interrupt();
                System.out.println("恢复标志后 " + self.isInterrupted());
            }
        });
        worker.interrupt();
        worker.join();
        System.out.println("查询已结束");
    }
}
```

**输出**

```text
收到异常时 false
恢复标志后 true
查询已结束
```

如果方法允许抛出 `InterruptedException`，可以把异常交给调用者。这里的 `Runnable.run()` 不能声明这个受检异常，示例在退出前恢复了中断标志。实际任务还要按约定释放手里的资源。

## 同一把锁上可以等什么

统计程序还可以边读文件边处理。读文件的线程往队列里放记录，另一个线程取出记录。队列只能装两条，满了先等人来取，空了就等人放。

`wait()` 会释放当前对象的监视器，让对方有机会修改队列。`notifyAll()` 通知在这个对象上等待的线程，调用者退出同步区后，其他线程才能重新拿到锁。三个方法 `wait()`、`notify()`、`notifyAll()` 都要在持有对应监视器时调用。

```java title="BoundedBufferDemo.java"
import java.util.ArrayDeque;
import java.util.Queue;

public class BoundedBufferDemo {
    static final class BoundedBuffer<T> {
        private final Queue<T> queue = new ArrayDeque<>();
        private final int capacity;
        BoundedBuffer(int capacity) { this.capacity = capacity; }

        public synchronized void put(T item) throws InterruptedException {
            while (queue.size() == capacity) wait();
            queue.add(item);
            notifyAll();
        }

        public synchronized T take() throws InterruptedException {
            while (queue.isEmpty()) wait();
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
                for (int i = 1; i <= 4; i++) buffer.put("msg-" + i);
            } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        });
        Thread consumer = Thread.ofPlatform().start(() -> {
            try {
                for (int i = 1; i <= 4; i++) {
                    if (i > 1) consumed.append(", ");
                    consumed.append(buffer.take());
                }
            } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        });
        producer.join();
        consumer.join();
        System.out.println("按序消费结果: " + consumed);
    }
}
```

**输出**

```text
按序消费结果: msg-1, msg-2, msg-3, msg-4
```

为什么 `take()` 里写的是 `while (queue.isEmpty())`？假如有两个消费者，一条记录到达时它们都被唤醒，第一个已经取走了记录，第二个拿到锁时队列又空了。

重新检查条件也能处理虚假唤醒。若想分开通知“有空位”和“有数据”这两组等待者，可以用 [Condition](02-juc-locks-and-collections.md)。

### 两把锁互相等

A 账户给 B 转账，同时 B 也给 A 转账。要是两次转账都先锁转出账户，就可能各拿着一把锁，等对方松手。把规则改成先锁账号小的那个，两条路径的加锁顺序就一致了。

??? example "按账号顺序给两个账户加锁"

    ```java title="OrderedTransferDemo.java"
    public class OrderedTransferDemo {
        static final class Account {
            final long id;
            private int balance;
            Account(long id, int balance) { this.id = id; this.balance = balance; }
            int balance() { return balance; }

            static void transfer(Account from, Account to, int amount) {
                if (from.id == to.id) return;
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
            Account a = new Account(1001L, 10_000), b = new Account(1002L, 10_000);
            Thread t1 = Thread.ofPlatform().start(() -> {
                for (int i = 0; i < 5_000; i++) Account.transfer(a, b, 1);
            });
            Thread t2 = Thread.ofPlatform().start(() -> {
                for (int i = 0; i < 5_000; i++) Account.transfer(b, a, 1);
            });
            t1.join();
            t2.join();
            System.out.println("账户 A 余额: " + a.balance() + ", 账户 B 余额: " + b.balance()
                + ", 资金总额: " + (a.balance() + b.balance()));
        }
    }
    ```

    **输出**

    ```text
    账户 A 余额: 10000, 账户 B 余额: 10000, 资金总额: 20000
    ```

排查平台线程之间的锁等待，可以用下面的命令。将 `<pid>` 换成第一条命令查到的进程号。

```bash
jcmd -l
jcmd <pid> Thread.print -l
```

沿着 `waiting to lock` 找到持有这把锁的线程，再看它在等谁。两条等待记录绕回原处，通常就能定位到两段加锁顺序相反的代码。前面 `Phaser` 的例子也会一直等待，却没有形成这样的监视器环，工具未必会报告死锁。

## 再看几种常见写法

??? example "拿掉 Phaser，多跑几次自增"

    四个线程各自加 50,000 次。普通字段和 `volatile` 字段都可能少算，也有可能刚好算对。只有加了锁的那一列能保证每次都是 200,000。

    ```java title="ConcurrencyHazardsDemo.java"
    public class ConcurrencyHazardsDemo {
        private static int unsafeCount = 0;
        private static volatile int volatileCount = 0;
        private static int syncCount = 0;
        private static final Object LOCK = new Object();

        public static void main(String[] args) throws InterruptedException {
            int threads = 4, iterations = 50_000;
            Thread[] workers = new Thread[threads];
            for (int i = 0; i < threads; i++) {
                workers[i] = Thread.ofPlatform().start(() -> {
                    for (int j = 0; j < iterations; j++) {
                        unsafeCount++;
                        volatileCount++;
                        synchronized (LOCK) { syncCount++; }
                    }
                });
            }
            for (Thread t : workers) t.join();
            int expected = threads * iterations;
            System.out.println("期望值       : " + expected);
            System.out.println("普通 int     : " + unsafeCount + " (是否丢失更新: " + (unsafeCount < expected) + ")");
            System.out.println("volatile int : " + volatileCount + " (是否丢失更新: " + (volatileCount < expected) + ")");
            System.out.println("synchronized : " + syncCount + " (是否精确一致: " + (syncCount == expected) + ")");
        }
    }
    ```

    **一次输出**

    ```text
    期望值       : 200000
    普通 int     : 199717 (是否丢失更新: true)
    volatile int : 199962 (是否丢失更新: true)
    synchronized : 200000 (是否精确一致: true)
    ```

??? example "懒加载为什么要检查两次"

    配置只在第一次调用时加载。第一次检查让已有实例的读者直接返回。假设两个线程都读到 `null`，它们会先后拿到锁，后拿到的那个要再查一次，免得把已经建好的实例覆盖掉。

    ```java title="ConfigRegistry.java"
    public final class ConfigRegistry {
        private static volatile ConfigRegistry instance;
        private final String env;

        private ConfigRegistry() { this.env = "prod"; }

        public static ConfigRegistry getInstance() {
            ConfigRegistry local = instance; // 减少无竞争时的 volatile 重复读取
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

        public String env() { return env; }
    }
    ```

    外层读取没有加锁。这里通过对 `instance` 的 `volatile` 写和随后的读发布对象。示例里的 `env` 还有 `final` 字段的初始化保证，前提是构造时没有让 `this` 逸出。这项保证不涵盖任意普通字段的后续修改。

    如果初始化不需要传入参数，还可以把实例放在静态内部类里，交给[类初始化过程](05-jvm-memory-and-classloading.md)处理。

??? example "从字节码看 synchronized 和内存屏障"

    `synchronized` 实例方法锁住 `this`，静态方法锁住声明该方法的 `Class` 对象。代码块 `synchronized (lock)` 锁住表达式求出的那个对象。同一个线程可以重复获取这把锁。

    对编译后的类执行 `javap -c -v`。同步代码块能看到 `monitorenter` 和 `monitorexit`，同步方法则带有 `ACC_SYNCHRONIZED` 标记。

    HotSpot 会用对象头中的 Mark Word 记录锁的相关状态。竞争较少时可以走轻量级加锁路径，发生竞争或需要 `wait()` 时可能用到 `ObjectMonitor`。旧资料里常把偏向锁列在第一步，读 JDK 21 代码时不用按这个顺序推演。

    如果锁只被当前线程用到，JIT 有机会消除加锁操作，也可能合并相邻的同步区。能否优化和运行时有关。判断程序是否正确，先看哪些线程访问同一份数据、它们是否使用同一把锁。

    `volatile` 的内存屏障也有类似的区别。编译器可以用 `LoadLoad`、`LoadStore`、`StoreStore`、`StoreLoad` 描述需要维持的读写顺序。在不同处理器上，满足这些约束的指令序列可能不同。前面 `Report` 的可见性推理只依赖 Java 内存模型。

## 注意事项

用 `Thread.sleep(100)` 代替 `join()`，小文件上或许碰巧能算对。日志一大，主线程醒来时，工作线程可能连文件都没读完。[`Thread.sleep()` 没有同步语义](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html#jls-17.3)，也无法替代 `join()` 提供的可见性保证。

文章开头假定两个请求都落在同一个 JVM 里。若网站部署了两个独立的 JVM，`static` 字段也会有两份。只查其中一份，拿到的就是单个实例处理的访问量。

## 习题

??? question "习题 1　分开调用 get 和 set"

    把第一个程序的 `visit()` 方法体替换成这三行。`atomicViews` 的初值仍是 100。两个线程结束后，`atomicViews.get()` 会返回 101 还是 102？

    ```java
    int before = atomicViews.get();
    bothRead.arriveAndAwaitAdvance();
    atomicViews.set(before + 1);
    ```

    ??? note "参考解答"

        **101。** 两个线程都得先执行完 `get()`，才有机会执行 `set()`。它们各自读到 100，又各自写回 101。

        `get()` 和 `set()` 各自都是原子操作，但两个方法之间仍然可以插入另一个线程的写入。去掉 `get()`，等两个线程会合后各调用一次 `atomicViews.incrementAndGet()`，结果就是 102。

??? question "习题 2　上午 2 次，下午 0 次，合计能是 3 次吗？"

    在日志统计程序中，把 `b.join()` 移到三行输出之后，保留 `a.join()` 的位置。程序有没有可能打印出题目里的三个数？

    ??? note "参考解答"

        有可能。上午的结果仍然是 2，因为主线程已经等到 A 结束。主线程会在两处读取 `results[1]`，一次是打印下午的次数，另一次是计算合计。

        ```text
        上午 = 2
        下午 = 0
        合计 = 3
        ```

        如果 B 恰好在两次读取之间写入 1，主线程就可能先读到 0，再读到 1。把 `b.join()` 移回第一次读取之前，两次读到的就都是 1。

??? question "习题 3　同一位读者刷新了一次页面"

    `u1` 打开文章后刷新了一次，随后 `u2` 也打开了这篇文章。用 `ArticleStats` 记录这三次访问，写出 `snapshot()` 的返回值。如果去掉两个方法上的锁，只把 `views` 换成原子整数，并发查询时还会出什么问题？

    ??? note "参考解答"

        把下面的完整程序保存为 `Main.java`。

        ```java title="Main.java"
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

        public class Main {
            public static void main(String[] args) {
                ArticleStats stats = new ArticleStats();
                stats.visit("u1");
                stats.visit("u1");
                stats.visit("u2");
                System.out.println(stats.snapshot());
            }
        }
        ```

        **输出**

        ```text
        Snapshot[views=3, visitors=2]
        ```

        三次访问都计入阅读量。第二次添加 `"u1"` 时，集合里已经有了这个 ID，访客数仍然是 1。等 `"u2"` 访问后，访客数才变成 2。

        去掉锁以后，即使阅读量的每次自增都准确，查询线程仍可能在 `u2` 的阅读量已经计入、ID 尚未加入集合时读到 `(3, 1)`。多个线程同时修改 `HashSet` 也失去了保护。

??? question "习题 4　停止标记已经改了，循环为什么还在跑？"

    下面只摘出两条线程读写同一个普通字段的部分。主线程启动工作线程后把 `stopped` 改成 `true`。为什么工作线程仍可能一直循环？

    ```java
    private static boolean stopped;

    static void work() {
        while (!stopped) Thread.onSpinWait();
    }
    ```

    ??? note "参考解答"

        两个线程之间没有同步操作保证这次写入对循环可见。`onSpinWait()` 只提示处理器当前在自旋。把 `stopped` 声明为 `volatile`，或者让工作线程检查 `isInterrupted()`，由主线程调用 `worker.interrupt()`。

??? question "习题 5　两个线程交替打印奇偶数"

    编写一个完整可运行的 Java 程序：创建两个线程 `odd` 与 `even`，使用 `synchronized` + `wait()`/`notifyAll()` 协作，从 `1` 到 `6` 严格交替输出奇数与偶数（格式如 `odd: 1`、`even: 2`）。并简述为何等待判断必须使用 `while` 而非 `if`。

    ??? note "参考解答"

        ```java title="AlternatePrint.java"
        public class AlternatePrint {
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

        **输出**

        ```text
        odd: 1
        even: 2
        odd: 3
        even: 4
        odd: 5
        even: 6
        ```

        使用 `while` 校验条件的原因有两个：一是防止操作系统级别的虚假唤醒（线程未收到 `notifyAll` 却从 `wait()` 返回）。二是若扩展为多个生产者/消费者或超过两条线程共享同一监视器，某线程被唤醒后重新抢到锁时，`current` 可能已被其他先抢到锁的线程推进，必须再次核对 `current <= MAX && current % 2 != remainder`。

??? question "习题 6　找出互相等锁的线程"

    编写一段程序构造两把 `Object` 监视器锁的交叉获取死锁（提示：将死锁演示线程设为守护线程以便探测后程序正常退出），并在主线程中通过 `ManagementFactory.getThreadMXBean().findDeadlockedThreads()` 检测并打印发生死锁的线程名称、状态、等待的锁名称以及当前锁持有者名称。

    ??? note "参考解答"

        ```java title="DeadlockDetector.java"
        import java.lang.management.ManagementFactory;
        import java.lang.management.ThreadInfo;
        import java.lang.management.ThreadMXBean;

        public class DeadlockDetector {
            public static void main(String[] args) throws InterruptedException {
                Object lockA = new Object(), lockB = new Object();
                var bothLocked = new java.util.concurrent.Phaser(2);
                // 使用守护线程演示死锁，以便主线程探测完毕后 JVM 可正常退出
                Thread.ofPlatform().daemon(true).name("deadlock-1").start(() -> {
                    synchronized (lockA) {
                        bothLocked.arriveAndAwaitAdvance();
                        synchronized (lockB) { System.out.println("t1 acquired both"); }
                    }
                });
                Thread.ofPlatform().daemon(true).name("deadlock-2").start(() -> {
                    synchronized (lockB) {
                        bothLocked.arriveAndAwaitAdvance();
                        synchronized (lockA) { System.out.println("t2 acquired both"); }
                    }
                });

                ThreadMXBean mxBean = ManagementFactory.getThreadMXBean();
                long[] ids = null;
                for (int i = 0; i < 200 && ids == null; i++) {
                    ids = mxBean.findDeadlockedThreads();
                    if (ids == null) Thread.sleep(10);
                }
                if (ids == null) System.out.println("观察超时");
                if (ids != null) {
                    ThreadInfo[] infos = mxBean.getThreadInfo(ids);
                    System.out.println("检测到死锁线程数: " + infos.length);
                    for (ThreadInfo info : infos) {
                        System.out.println(info.getThreadName() + " [" + info.getThreadState()
                            + "] 等待锁 " + info.getLockName() + "，当前持有者: " + info.getLockOwnerName());
                    }
                }
            }
        }
        ```

        **一次输出**（在规定时间内检测到死锁，线程顺序和锁标识可能不同）

        ```text
        检测到死锁线程数: 2
        deadlock-1 [BLOCKED] 等待锁 java.lang.Object@404b9385，当前持有者: deadlock-2
        deadlock-2 [BLOCKED] 等待锁 java.lang.Object@7b23ec81，当前持有者: deadlock-1
        ```

        `findDeadlockedThreads()` 可以检查平台线程之间由监视器或可拥有的同步器形成的死锁。示例用守护线程构造等待，主线程结束后进程可以退出。

## 参考资料

- [Java 语言规范第 17 章 · 线程与锁](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html)
- [Java SE 21 · Thread](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Thread.html)
- [Java SE 21 · Phaser](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Phaser.html)
- [Java SE 21 · AtomicInteger](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/atomic/AtomicInteger.html)
- [OpenJDK JEP 374: Deprecate and Disable Biased Locking](https://openjdk.org/jeps/374)
- [Java SE 21 Tools Reference — `jcmd`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jcmd.html)
- [The JSR-133 Cookbook for Compiler Writers](https://gee.cs.oswego.edu/dl/jmm/cookbook.html)
