# 垃圾回收与性能诊断

掌握 HotSpot 的内存回收机制与观测工具，能帮助开发者在面对堆占用攀升或延迟毛刺时快速区分正常内存波动与真实故障。本文基于 JDK 21 LTS，梳理可达性分析与并发三色标记、四种引用强度与 `Cleaner`、经典回收算法与分代假说、G1 与分代 ZGC（JEP 439）的工作原理，以及常见 `OutOfMemoryError` 类型、容器内存规划和 `jcmd`/JFR 排查流程。

## 可达性分析与并发标记

### GC Roots 与引用链判定

判断对象是否可回收时，单纯依赖引用计数无法处理循环引用：若 `a.next` 指向 `b` 且 `b.next` 指回 `a`，即使外部不再有任何途径访问这两个节点，它们的引用计数仍然不为零。HotSpot 采用**可达性分析（Reachability Analysis）**——从一组称为 **GC Roots** 的根对象出发，沿强引用关系向下遍历；遍历结束后仍无法到达的对象即为可回收对象。

排查对象滞留原因时，存活引用链通常源自以下几类 GC Roots：

- 活跃线程虚拟机栈帧中的局部变量与方法参数；
- 活跃类加载器所加载类的静态字段引用（例如静态缓存、全局单例）；
- 方法区常量引用的对象与 JNI 本地代码持有的全局引用；
- 当前被 `synchronized` 监视器锁持有的对象，以及 JVM 内部常驻对象（如基本类型对应的 `Class` 实例、系统类加载器）。

在生产监控中，单看一次业务处理后的堆内存绝对值很难判断是否发生泄漏：若导入一批数据后堆占用上涨，需连续观察多次负载相近且回收范围一致的 GC，重点比较**每次回收结束后的存活基线**。如果每轮回收后基线都稳定回落到相近水平，属于正常的短命对象波动或缓存预热；如果经过多轮相同负载与充分预热后，回收后存活基线持续阶梯式抬升，才需要进一步抓取对象直方图与引用链排查泄漏。

### 三色标记与并发写屏障

现代低延迟收集器（如 G1 的并发标记阶段与 ZGC）在标记存活对象时允许应用线程同时运行。分析并发标记的正确性时，通常用**三色抽象**表示扫描进度：

- **白色**：尚未被扫描器访问；标记结束后仍为白色的对象将被回收；
- **灰色**：对象自身已被访问，但其持有的直接引用字段尚未全部扫描完毕；
- **黑色**：对象自身及其所有直接引用均已扫描完毕，扫描器不会再重复访问它。

业务线程并发修改对象引用时，若同时满足下面两个条件，就会发生**漏标**（把本应存活的对象误判为白色而错误回收）：

1. 业务线程在一个黑色对象上新增了指向某个白色对象的引用；
2. 业务线程删除了所有灰色对象通往该白色对象的直接或间接引用。

只要通过写屏障（Write Barrier）破坏上述任一条件，即可保证并发标记不丢活对象：

- **原始快照（SATB，Snapshot-At-The-Beginning，G1 采用）**：通过写前屏障拦截“引用被覆写或置空”的动作，把即将断开的旧引用记入 SATB 队列，确保标记开始瞬间存活的对象在本次周期内都能被扫描到（代价是本次标记开始后变成垃圾的对象只能作为浮动垃圾留到下轮回收）；
- **增量更新（Incremental Update，传统 CMS 采用）**：通过写后屏障拦截黑色对象新增指向白色对象的引用，把该黑色对象重新记入待扫描集合，在重新标记（Remark）阶段再次以它为起点扫描。

## 四种引用强度与 `Cleaner`

为了在“必须存活”与“内存紧张时自动释放”之间提供更精细的控制，`java.lang.ref` 将对象引用分为四个强度等级：

| 引用类型 | 对应类 | 回收时机 | `get()` 返回值 | 是否配合 `ReferenceQueue` | 常见用途 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 强引用（Strong） | 普通赋值 `Object o = new Object()` | 只要可达，宁可抛出 `OutOfMemoryError` 也不回收 | 直接访问目标对象 | 否 | 常规业务逻辑中的绝大多数对象 |
| 软引用（Soft） | `SoftReference<T>` | 内存充足时保留；即将发生 OOM 前回收 | 返回目标对象或 `null` | 可选 | 内存敏感的本地缓存（如图片缩略图） |
| 弱引用（Weak） | `WeakReference<T>` | 只要发生 GC，无论内存是否充足都会回收 | 返回目标对象或 `null` | 可选 | `WeakHashMap`、`ThreadLocalMap` 的 Entry key、元数据关联 |
| 虚引用（Phantom） | `PhantomReference<T>` | 仅剩虚可达时，GC 清理后通知队列 | 始终返回 `null` | 必须配合队列接收入队通知 | 跟踪对象回收状态，协调堆外或本地资源清理 |

### 废弃的 `finalize()` 与 `Cleaner` 替代方案

`Object.finalize()` 存在触发时机不确定、单线程终结队列容易阻塞、可能复活对象以及拖慢回收吞吐等问题，已在 JDK 9 标记为废弃，并在 JDK 18（JEP 421）标记为待移除（`forRemoval = true`）。管理文件句柄、堆外内存等本地资源时，应采用两层防线：

1. 首选实现 `AutoCloseable` 并通过 `try-with-resources` 确定性释放（详见 [异常体系与资源管理](../01-language-basics/06-exceptions-and-assertions.md)）；
2. 若希望在调用方遗漏 `close()` 时增加一道兜底清理，可注册 `java.lang.ref.Cleaner`。注册的清理动作不能直接或间接持有待清理对象的引用，否则目标对象始终可达、`Cleaner` 永远不会触发；通常将清理逻辑写成静态嵌套类或 `record`，仅保存释放所需的原始句柄或标识：

```java title="ReferenceTypesDemo.java"
import java.lang.ref.Cleaner;
import java.lang.ref.PhantomReference;
import java.lang.ref.Reference;
import java.lang.ref.ReferenceQueue;
import java.lang.ref.SoftReference;
import java.lang.ref.WeakReference;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class ReferenceTypesDemo {
    private static final Cleaner CLEANER = Cleaner.create();

    static class NativeHandle implements AutoCloseable {
        private final Cleaner.Cleanable cleanable;

        // 静态嵌套类不隐式引用外层 NativeHandle 实例
        private record ReleaseAction(String resourceId, CountDownLatch latch) implements Runnable {
            @Override
            public void run() {
                System.out.println("Cleaner released  : " + resourceId);
                latch.countDown();
            }
        }

        NativeHandle(String resourceId, CountDownLatch latch) {
            this.cleanable = CLEANER.register(this, new ReleaseAction(resourceId, latch));
        }

        @Override
        public void close() {
            cleanable.clean();
        }
    }

    public static void main(String[] args) throws Exception {
        Object softTarget = new byte[1024];
        Object weakTarget = new Object();
        Object phantomTarget = new Object();

        SoftReference<Object> softRef = new SoftReference<>(softTarget);
        WeakReference<Object> weakRef = new WeakReference<>(weakTarget);
        ReferenceQueue<Object> queue = new ReferenceQueue<>();
        PhantomReference<Object> phantomRef = new PhantomReference<>(phantomTarget, queue);

        CountDownLatch cleaned = new CountDownLatch(1);
        NativeHandle handle = new NativeHandle("off-heap-buf-1", cleaned);

        System.out.println("phantomRef.get()  : " + phantomRef.get());

        // 断开强引用
        softTarget = null;
        weakTarget = null;
        phantomTarget = null;
        handle = null;

        // 仅用于教学演示触发 GC，生产代码不要手动调用 System.gc()
        System.gc();
        Reference<?> queued = queue.remove(1000);
        boolean cleanerRan = cleaned.await(1, TimeUnit.SECONDS);

        System.out.println("softRef alive     : " + (softRef.get() != null));
        System.out.println("weakRef alive     : " + (weakRef.get() != null));
        System.out.println("phantom enqueued  : " + (queued == phantomRef));
        System.out.println("cleaner executed  : " + cleanerRan);
    }
}
```

典型输出（后台清理线程与主线程的打印顺序可能交错）：

```text
phantomRef.get()  : null
Cleaner released  : off-heap-buf-1
softRef alive     : true
weakRef alive     : false
phantom enqueued  : true
cleaner executed  : true
```

## 经典回收算法与分代假说

### 标记-清除、标记-复制与标记-整理

| 算法名称 | 基本过程 | 空间利用率与碎片 | 时间特征 | 适用区域 |
| :--- | :--- | :--- | :--- | :--- |
| 标记-清除（Mark-Sweep） | 标记存活对象后原地清除未标记区域 | 空间利用率高，但容易产生不连续碎片 | 无需移动对象，分配大对象时容易提前触发 GC | 并发清理阶段（碎片过多时降级整理） |
| 标记-复制（Mark-Copy） | 将存活对象整体复制到另一块空闲区域，再清空原区域 | 无内存碎片，但需预留空闲复制目标区 | 耗时只与存活对象数量成正比 | 存活率很低的新生代（Eden + Survivor） |
| 标记-整理（Mark-Compact） | 标记后将存活对象向内存一端紧凑移动，再清理边界外空间 | 无内存碎片，空间利用率高 | 移动对象并更新所有引用地址开销较大 | 存活率较高的老年代 |

### 分代假说与跨代引用卡表

分代收集器将堆对象按存活时间分层管理，背后依赖三项工程经验假说：

1. **弱分代假说**：绝大多数对象都是朝生夕死的（例如单次 HTTP 请求内生成的临时 DTO、字符串与迭代器）。
2. **强分代假说**：熬过越多次垃圾收集的对象，越倾向于长期存活（例如单例服务 Bean、本地配置缓存）。
3. **跨代引用假说**：老年代对象引用新生代对象的比例，远低于同代内部引用的比例。

据此，收集器把对象逻辑划分为**新生代（Young Generation）**与**老年代（Old Generation）**：新生代高频使用标记-复制快速回收短命对象，熬过一定次数的对象（由动态年龄判定与 `-XX:MaxTenuringThreshold` 共同决定）晋升到老年代。

为了避免每次新生代回收（Young GC）都被迫扫描整个老年代寻找跨代引用，JVM 引入了**记忆集（Remembered Set，RSet）**，HotSpot 具体通过**卡表（Card Table）**实现：整个堆按固定粒度（如 512 字节）切分为若干卡页（Card），每当老年代对象修改引用指向新生代对象时，写后屏障将对应卡页标记为脏卡（Dirty Card）。执行 Young GC 时，收集器只需把脏卡范围补充进 GC Roots 扫描即可，大幅减少扫描量。

## G1 GC 与 JDK 21 分代 ZGC

### G1 GC 的 Region 划分与回收周期

自 JDK 9 至 JDK 21，**G1 GC（Garbage-First）**都是 HotSpot 的默认收集器。它不再把新生代和老年代固定成物理连续的大块区域，而是将整个 Java 堆划分为约 `2048` 个大小相等的独立 **Region**（单个 Region 尺寸为 `1 MiB`～`32 MiB` 且必须是 2 的幂，可通过 `-XX:G1HeapRegionSize` 显式设定）。

每个 Region 会按需动态承担四种逻辑角色：

- **Eden / Survivor Region**：构成逻辑上的新生代；
- **Old Region**：构成逻辑上的老年代；
- **Humongous Region（大对象区）**：专门存放大小**超过单个 Region 容量 50%** 的对象（超过一个 Region 时使用连续多个 Humongous Region）。业务若高频分配刚踩过 50% 阈值的 `byte[]` 或大集合，会频繁触发 `G1 Humongous Allocation` 与提前并发标记，是排查 G1 延迟抖动的常见诱因。

G1 围绕用户设定的期望最大停顿时间 **`-XX:MaxGCPauseMillis`**（默认 `200 ms`）动态编排回收节奏，包含以下主要阶段：

```mermaid
flowchart LR
    ALLOC["业务线程持续分配对象 (Eden / Humongous)"] -->|"Eden 满"| YGC["Young GC (STW 并行复制存活对象)"]
    YGC -->|"老年代占比达到 IHOP 阈值"| CM["并发标记周期 (Initial Mark → Concurrent Mark → Remark)"]
    CM -->|"筛选回收收益最高的 Old Region"| MIX["Mixed GC (STW 回收全部 Young + 部分高价值 Old Region)"]
    MIX -->|"回收速度跟不上分配速率时兜底"| FGC["Full GC (整堆标记整理，需尽量避免)"]
    YGC -.->|"堆占用未达阈值，继续运行"| ALLOC
    MIX -.->|"老年代释放完成，回归常态"| ALLOC
```

- **Young GC**：Eden 区填满时触发，STW 并行把存活对象复制到 Survivor 或晋升至 Old Region；
- **并发标记（Concurrent Marking）**：当老年代占用达到阈值（`-XX:InitiatingHeapOccupancyPercent`，默认自适应 IHOP，初始 45%）或遇到大对象分配压力时启动，与业务线程并发标记存活对象并统计各 Old Region 的垃圾占比；
- **Mixed GC**：并发标记结束后，G1 遵循“垃圾最多、单位停顿回收收益最高”的原则挑选部分 Old Region，连同全部新生代在停顿预算内并行复制回收；
- **Full GC（退化兜底）**：若分配速率持续超过 Mixed GC 的回收能力（例如晋升失败或找不到连续空闲 Region 存放巨型对象），G1 会退化为耗时的整堆标记-整理 Full GC，线上应通过调整堆大小、合理设定 Region 尺寸或降低大对象分配频率来规避。

### JDK 21 分代 ZGC（JEP 439）

对于对尾延迟要求苛刻的在线服务（例如期望 P99.9 GC 停顿低于 `1 ms`），G1 数十毫秒级的复制停顿可能仍然偏高。JDK 21 通过 **JEP 439** 正式引入了**分代 ZGC（Generational ZGC）**，启动参数如下：

```sh
java -XX:+UseZGC -XX:+ZGenerational -Xms4g -Xmx4g -jar app.jar
```

> 在 JDK 21 中，单独开启 `-XX:+UseZGC` 默认仍使用旧的非分代模式，必须显式追加 `-XX:+ZGenerational` 才会启用分代 ZGC。自 JDK 23（JEP 474）起分代模式成为 ZGC 默认选项，JDK 24（JEP 490）移除了旧的非分代实现。

ZGC 能将 STW 停顿压至亚毫秒级，且停顿时间几乎不随堆容量线性增长（支持数十 MB 至 16 TB 堆），主要依托两项设计：

1. **染色指针（Colored Pointers）**：利用 64 位对象指针中的若干元数据位直接记录 GC 标记状态、重定位状态及分代跨代信息（因此 ZGC 仅支持 64 位平台，且不能开启 Compressed Oops）。
2. **读屏障（Load Barrier）与并发自愈**：传统收集器在搬迁对象时必须 STW 以防应用线程读到旧地址；ZGC 在业务线程从堆中加载对象引用时插入轻量读屏障检查指针颜色位。若目标对象正处于并发搬迁过程，读屏障立刻查询转发表得到新地址，并将原字段原地更新为新地址（**自愈，Self-healing**），后续访问不再走慢路径。由此，ZGC 将标记与对象转移几乎全部并发执行，STW 仅保留在极短的根扫描与阶段切换点。

引入分代后，ZGC 可以高频独立回收年轻代，显著降低高分配速率场景下的内存与 CPU 开销。线上使用分代 ZGC 时，除关注停顿时长外，还应重点监控是否出现 **`Allocation Stall`**（分配速率超过并发回收速度，导致业务线程被迫等待可用内存）。

### G1 与分代 ZGC 统一日志对比

下面的程序循环分配 600 次 256 KiB 临时数组，并每隔 50 次保留一个数组进入长生命周期列表。保持代码不变，分别以 G1 与分代 ZGC 运行并开启统一日志 `-Xlog:gc`：

```java title="GcAllocationDemo.java"
import java.util.ArrayList;
import java.util.List;

public class GcAllocationDemo {
    public static void main(String[] args) {
        List<byte[]> longLived = new ArrayList<>();
        // 分配短期 256 KiB 对象（低于常见 Region 50% 大对象阈值），并保留少量长期对象
        for (int i = 0; i < 600; i++) {
            byte[] shortLived = new byte[256 * 1024];
            shortLived[0] = (byte) i;
            if (i % 50 == 0) {
                longLived.add(new byte[256 * 1024]);
            }
        }
        System.out.println("retained chunks: " + longLived.size());
    }
}
```

使用 G1 运行：

```sh
javac --release 21 GcAllocationDemo.java
java -Xms128m -Xmx128m -XX:+UseG1GC -Xlog:gc GcAllocationDemo
```

典型输出（具体数值随运行环境波动）：

```text
[0.004s][info][gc] Using G1
[0.018s][info][gc] GC(0) Pause Young (Normal) (G1 Evacuation Pause) 23M->1M(128M) 0.284ms
[0.021s][info][gc] GC(1) Pause Young (Normal) (G1 Evacuation Pause) 76M->2M(128M) 0.228ms
[0.021s][info][gc] GC(2) Pause Young (Normal) (G1 Evacuation Pause) 76M->4M(128M) 0.184ms
retained chunks: 12
```

切换为 JDK 21 分代 ZGC 并输出阶段日志：

```sh
java -Xms256m -Xmx256m -XX:+UseZGC -XX:+ZGenerational -Xlog:gc,gc+phases=info GcAllocationDemo
```

典型输出（节选，具体数值随运行环境波动）：

```text
[0.004s][info][gc] Using The Z Garbage Collector
[0.034s][info][gc] GC(0) Major Collection (Warmup)
[0.034s][info][gc,phases] GC(0) Y: Pause Mark Start (Major) 0.004ms
[0.034s][info][gc,phases] GC(0) Y: Pause Mark End 0.002ms
[0.036s][info][gc,phases] GC(0) Y: Pause Relocate Start 0.001ms
[0.036s][info][gc,phases] GC(0) O: Pause Mark End 0.002ms
retained chunks: 12
[0.050s][info][gc,phases] GC(0) O: Pause Relocate Start 0.003ms
[0.050s][info][gc       ] GC(0) Major Collection (Warmup) Aborted
```

这段演示程序执行时间很短，分代 ZGC 日志末尾的 `Aborted` 表示 JVM 即将退出时中断了尚未收尾的后台回收周期。日志中的 `Y:` 与 `O:` 分别对应年轻代与老年代阶段，`Pause` 行给出每次极短 STW 的耗时。单凭短时微基准不能替代真实业务压测，生产选型仍需在目标流量下同步观测分配速率、停顿分布和并发回收 CPU 占比。

### 常见收集器选型对比

| 收集器 | 启用参数 | 适用场景与压测关注点 |
| :--- | :--- | :--- |
| Serial GC | `-XX:+UseSerialGC` | 单线程回收；适合单核小内存容器、命令行工具或短生命周期进程，关注启动耗时与最小内存足迹 |
| Parallel GC | `-XX:+UseParallelGC` | 吞吐量优先的多线程收集器；适合离线批处理、报表计算等不敏感于单次停顿的任务，对比总执行耗时 |
| G1 GC | `-XX:+UseG1GC` | JDK 21 默认收集器，兼顾吞吐与可控停顿；先沿用默认参数，观察停顿分位数、Humongous 分配与回收后基线 |
| 分代 ZGC | `-XX:+UseZGC -XX:+ZGenerational` | 面向超低尾延迟服务和大堆场景；重点关注 P99.9 延迟、并发回收消耗的 CPU 额度与 `Allocation Stall` |
| Shenandoah GC | `-XX:+UseShenandoahGC` | 低停顿并发收集器；选型前需确认目标 JDK 发行版包含该收集器，重点比对并发 CPU 占用与停顿表现 |

## 常见 `OutOfMemoryError` 类型与容器内存规划

### OOM 异常分类与排查入口

并非所有 `OutOfMemoryError` 都意味着 Java 堆过小。收到告警后，第一步是读取异常信息冒号后的具体描述，明确耗尽的是堆内还是堆外资源：

| OOM 异常信息 | 发生区域 | 常见原因 | 排查与处置建议 |
| :--- | :--- | :--- | :--- |
| `Java heap space` | Java 堆 | 内存泄漏（静态集合或缓存只增不减、未清理会话）或峰值活跃数据超出 `-Xmx` | 启用 `-XX:+HeapDumpOnOutOfMemoryError`，用 MAT / VisualVM 分析 Dominator Tree 与 GC Roots 引用链 |
| `GC overhead limit exceeded` | Java 堆 | 超过 98% 的时间用于 GC 且单次回收不足 2% 堆空间 | 堆濒临耗尽时的保护机制；按 `Java heap space` 排查根因，不要盲目关闭该保护开关 |
| `Metaspace` | 堆外元空间 | 动态代理、CGLIB、反射生成类或脚本引擎持续生成新类且对应类加载器无法卸载 | 显式设置 `-XX:MaxMetaspaceSize`，结合 `jcmd <pid> VM.classloader_stats` 定位增长的类加载器 |
| `Direct buffer memory` | 堆外直接内存 | NIO / Netty 分配的 `DirectByteBuffer` 泄漏、释放滞后或总用量超出 `-XX:MaxDirectMemorySize` | 检查堆外缓冲池释放逻辑与上限配置，配合 NMT（Native Memory Tracking）追踪本地内存 |
| `unable to create native thread` | OS 线程/本地内存 | 平台线程无界创建，触及操作系统 `ulimit -u`、`pid_max` 或宿主机剩余原生内存耗尽 | 用线程转储统计线程数与命名规律，修复线程池配置，或在高并发 I/O 场景迁移至虚拟线程 |
| `Requested array size exceeds VM limit` | Java 堆 | 程序试图分配超过数组长度上限（略小于 `Integer.MAX_VALUE`）的数组 | 检查反序列化长度字段、动态扩容逻辑是否存在溢出或异常输入 |

### 容器环境下的堆与堆外内存预算

在容器环境中，JVM 进程的总物理内存占用（RSS）等于 Java 堆加上所有堆外区域之和。如果容器配额为 `4 GiB`，而启动参数把 `-Xms` 和 `-Xmx` 设为 `3800m`，留给堆外的空间只剩不到 `300 MiB`。一旦线程栈（`线程数 × -Xss`）、元空间、JIT Code Cache、直接缓冲区以及 GC 自身数据结构（卡表、记忆集等）合计超过剩余预算，Linux 内核的 cgroup OOM Killer 会直接发送不可捕获的 `SIGKILL` 终止进程（容器退出码 `137`）。此时 JVM 堆本身并未溢出，既不会打印 `java.lang.OutOfMemoryError`，也来不及写出 `heapdump.hprof`。

容器化部署通常改用容器感知比例参数，并为堆外和诊断日志预留充足余量。下面是一组常见的起始配置（假设 `/var/log/app` 目录存在、可写且所在卷具备充足剩余空间）：

```sh
java \
  -XX:MaxRAMPercentage=70.0 \
  -XX:InitialRAMPercentage=70.0 \
  -XX:MaxMetaspaceSize=256m \
  -XX:+HeapDumpOnOutOfMemoryError \
  -XX:HeapDumpPath=/var/log/app/heapdump.hprof \
  -Xlog:gc*:file=/var/log/app/gc.log:time,uptime,level,tags:filecount=5,filesize=20m \
  -jar app.jar
```

`70%` 堆占比与 `256m` 元空间只是起点而非固定定式。上线前应在接近真实并发和类加载规模的压测环境中，结合 NMT 实测堆外内存水位后再确定各项上限；元空间上限设得过于保守，反而会诱发本可避免的 `OutOfMemoryError: Metaspace`。

## JDK 诊断工具与 JFR 性能剖析

### 常用命令行诊断工具与 `jcmd`

下表中的工具随完整 JDK 发行版提供（使用 `jlink` 或精简 JRE 镜像部署的容器内可能不含这些命令行工具，线上排查前需提前确认镜像配置）：

| 工具 | 常用命令 | 用途与线上风险提示 |
| :--- | :--- | :--- |
| `jps` | `jps -lvm` | 列出本机所有 JVM 进程 PID、主类及启动参数 |
| `jstat` | `jstat -gcutil <pid> 1000 10` | 按秒持续输出各代占用率、Young/Full GC 次数与累计耗时，开销很低 |
| `jstack` | `jstack -l <pid> > thread.txt` | 导出平台线程调用栈、锁持有关系与死锁检查（存在大量虚拟线程时应改用 `jcmd Thread.dump_to_file`） |
| `jmap` | `jmap -histo:live <pid>` / `-dump:live,format=b,file=heap.hprof <pid>` | 输出存活对象直方图或导出堆转储；带 `live` 和堆转储会触发较长 STW，大堆服务应先摘除流量再采集 |
| `jcmd` | `jcmd <pid> help` | 官方推荐的统一诊断入口，覆盖大多数 `jstat`/`jstack`/`jmap` 能力与 JFR 控制 |

使用 `jcmd` 执行常见在线排查（将 `<pid>` 替换为目标 Java 进程号）：

```sh
# 1. 查看生效的 JVM 参数与堆内存摘要
jcmd <pid> VM.flags
jcmd <pid> GC.heap_info

# 2. 导出包含虚拟线程与结构化并发层级的 JSON 线程转储（JDK 21 新增）
jcmd <pid> Thread.dump_to_file -format=json /tmp/threads.json

# 3. 启用本地内存追踪（需启动参数附带 -XX:NativeMemoryTracking=summary）查看堆外分布
jcmd <pid> VM.native_memory summary

# 4. 在不重启服务的前提下动态开启 60 秒 JFR 性能剖析
jcmd <pid> JFR.start name=diag duration=60s settings=profile filename=/tmp/diag.jfr
```

> 生产环境采集对象直方图与堆转储需兼顾判断准确度与数据安全：比较两份间隔一定时间的对象直方图时，要先排除缓存预热带来的阶段性增长，再针对持续上涨的类追查 GC Roots 引用链；此外，堆转储文件可能完整包含内存中的请求载荷、认证令牌与用户敏感数据，采集前必须确认目标磁盘空间充足（通常至少为 `-Xmx` 的 1.2～1.5 倍）、避开高峰或先摘流，并对转储文件严格控制访问权限与脱敏销毁流程。

### JDK Flight Recorder 低开销剖析

**JFR（JDK Flight Recorder）**是内置在 HotSpot JVM 中的事件采集引擎，常规配置下性能开销低于 **1%**，适合在生产环境长期保持环形缓冲录制，或在出现延迟抖动时通过 `jcmd` 动态抓取 30～60 秒的 `.jfr` 样本文件。

录制结束后，可将 `.jfr` 文件导入图形工具 **JDK Mission Control（JMC）** 查看火焰图与时间线，也可以在终端直接用 JDK 自带的 `jfr` 命令筛选摘要与关键事件：

```sh
# 查看录制文件包含的事件种类与条数
jfr summary /tmp/diag.jfr

# 过滤输出 GC 停顿阶段或 JDK 21 虚拟线程固定事件
jfr print --events jdk.GCPhasePause,jdk.VirtualThreadPinned /tmp/diag.jfr
```

对于离线复现或压测脚本，也可直接在启动参数中附带录制选项（如 `-XX:StartFlightRecording=filename=sample.jfr,settings=default`），进程退出时自动落盘。

### 线上故障排查路径

面对生产告警时，应避免凭猜测盲目修改 GC 参数，按照“识别首要现象 → 采集低开销证据 → 定位根因后定向改动”的顺序推进：

```mermaid
flowchart TD
    ALERT["收到线上性能或内存告警"] --> TYPE{"首要异常现象"}

    TYPE -->|"CPU 持续飙高"| CPU1["top -Hp 定位高负载线程 TID 并转为十六进制"]
    CPU1 --> CPU2["jstack 或 JFR ExecutionSample 定位热点方法栈"]
    CPU2 --> CPU3["区分死循环/正则表达式回溯/高频 GC 线程占用"]

    TYPE -->|"内存持续上涨或 OOM"| MEM1["区分堆内 (jstat -gcutil) 还是堆外 (NMT / BufferPool)"]
    MEM1 --> MEM2["堆内: 摘流后 jcmd GC.heap_dump 交 MAT 分析支配树"]
    MEM1 --> MEM3["堆外: 查 Metaspace 类加载器或 DirectByteBuffer 泄漏"]

    TYPE -->|"RT 毛刺 / P99 抖动"| RT1["检查 gc.log 停顿与 Humongous / Allocation Stall"]
    RT1 --> RT2["抓取 60s JFR (profile) 分析锁竞争与 VirtualThreadPinned"]
    RT2 --> RT3["按证据优化代码/锁粒度，必要时调整堆或评估分代 ZGC"]
```

关于 JVM 内存区域布局、压缩指针与类加载器卸载条件，可对照阅读 [JVM 内存与类加载机制](05-jvm-memory-and-classloading.md)；涉及虚拟线程固定事件原理与改造方式，见 [虚拟线程与结构化并发](04-virtual-threads.md)。

## 习题

??? question "习题 1：容器 `Exit Code 137` 与堆外内存规划"

    某 Spring Boot 服务部署在内存上限为 `4 GiB` 的 Kubernetes Pod 中，启动参数配置为 `-Xms3800m -Xmx3800m -XX:+HeapDumpOnOutOfMemoryError`。压测 20 分钟后，Pod 突然重启，容器状态显示 `OOMKilled (Exit Code 137)`，磁盘上未生成 `heapdump.hprof`，业务日志里也没有 `java.lang.OutOfMemoryError`。

    1. 解释为什么既没有抛出 Java `OutOfMemoryError`，也没有写出 `heapdump.hprof`。
    2. 列出除 Java 堆外占用容器 RSS 内存的四项主要开销，并给出一组更合理的 JDK 21 容器启动参数。

    ??? note "参考解答"

        1. 进程是被操作系统内核的 cgroup OOM Killer 终止的，而不是 JVM 堆空间耗尽。当 Java 堆尚未触及 `3800 MiB` 上限时，JVM 自身不会抛出 `OutOfMemoryError`，也就不会触发 `-XX:+HeapDumpOnOutOfMemoryError`。但由于整个进程的常驻内存（堆 + 堆外各区域）超过了容器 `4 GiB` 限额，Linux 内核直接向进程发送不可捕获的 `SIGKILL` 信号（`128 + 9 = 137`）强行杀掉进程。
        2. 除 Java 堆外的四项主要内存开销：
           - 元空间（Metaspace，存放类元数据与字节码）；
           - 平台线程原生调用栈（`线程数 × -Xss`，例如 300 个活跃线程可能占用约 300 MiB）；
           - JIT 编译代码缓存（Code Cache，默认上限可达 240 MiB）；
           - NIO / Netty 直接内存（Direct Memory）、GC 内部数据结构（卡表、记忆集、收集器元数据）以及 JNI 本地库分配。
        3. 调整方向是移除过大的固定堆 `-Xms3800m -Xmx3800m`，改用容器感知比例并为堆外预留 `1.0～1.2 GiB` 余量（同时限定元空间与直接内存上限）：
           `-XX:InitialRAMPercentage=70.0 -XX:MaxRAMPercentage=70.0 -XX:MaxMetaspaceSize=256m -XX:MaxDirectMemorySize=256m -XX:+HeapDumpOnOutOfMemoryError -XX:HeapDumpPath=/var/log/app/heapdump.hprof`。

??? question "习题 2：弱引用、`ThreadLocalMap` 内存泄漏与 `Cleaner` 正确用法"

    1. `ThreadLocal.ThreadLocalMap` 中的 `Entry` 继承自 `WeakReference<ThreadLocal<?>>`，使用弱引用指向 `ThreadLocal` key。为什么在线程池环境下，如果不手动调用 `threadLocal.remove()`，依然可能发生内存泄漏？
    2. 某开发者希望用 `java.lang.ref.Cleaner` 兜底释放堆外句柄，写出了如下代码：

    ```java
    class BufferHolder {
        private static final Cleaner CLEANER = Cleaner.create();
        private final long address;

        BufferHolder(long address) {
            this.address = address;
            CLEANER.register(this, () -> freeNative(this.address));
        }

        private static void freeNative(long addr) { /* release native memory */ }
    }
    ```

    说明为什么 `BufferHolder` 实例无法被回收，并给出修正后的写法。

    ??? note "参考解答"

        1. `Entry` 只有 key 是弱引用，value 依然是强引用。当业务代码断开对 `ThreadLocal` 实例的强引用后，下一次 GC 会回收该 `ThreadLocal` 对象，使 `Entry.key` 变为 `null`。但只要工作线程在线程池中长期存活，就始终存在一条强引用链：`Thread → ThreadLocalMap → Entry[] → Entry → value`。除非后续该线程碰巧再次访问 `ThreadLocalMap` 触发惰性清理（`expungeStaleEntry`），否则这个 `value` 会一直滞留在堆中。因此使用完 `ThreadLocal` 必须在 `finally` 块中调用 `remove()`。
        2. 代码中的 Lambda 表达式 `() -> freeNative(this.address)` 隐式捕获了外部实例 `this`，并被注册进全局静态 `CLEANER` 的内部链表中。这使 `BufferHolder` 实例从静态根 `CLEANER` 出发始终保持强可达，既不会被判定为虚可达触发清理回调，还会造成 `BufferHolder` 自身泄漏。
        3. 修正做法是将清理所需状态抽离到不捕获外部 `this` 的静态 `record`（仅保存 `long address`），同时让 `BufferHolder` 实现 `AutoCloseable` 支持确定性释放：

        ```java
        import java.lang.ref.Cleaner;

        class BufferHolder implements AutoCloseable {
            private static final Cleaner CLEANER = Cleaner.create();
            private final Cleaner.Cleanable cleanable;

            private record State(long address) implements Runnable {
                @Override
                public void run() {
                    freeNative(address);
                }
            }

            BufferHolder(long address) {
                this.cleanable = CLEANER.register(this, new State(address));
            }

            @Override
            public void close() {
                cleanable.clean();
            }

            private static void freeNative(long addr) { /* release native memory */ }
        }
        ```

??? question "习题 3：线上接口偶发 800 ms 长尾毛刺的排查与分代 ZGC 评估"

    某 JDK 21 订单查询服务使用默认 G1 GC（`-Xms8g -Xmx8g`），平时平均响应时间为 `15 ms`，但每小时会出现数次 `600 ms`～`900 ms` 的 P99.9 延迟毛刺。

    1. 结合 GC 日志与 JFR，列出按优先级排序的排查步骤，并说明每一步要验证的证据。
    2. 假设日志中频繁出现 `Pause Young (Concurrent Start) (G1 Humongous Allocation)` 以及随后偶发的 `Pause Full (G1 Compaction Pause) 750ms`，在不更换收集器的前提下给出两项针对性优化措施。
    3. 如果团队评估切换到 JDK 21 分代 ZGC（`-XX:+UseZGC -XX:+ZGenerational`），除配置启用参数外，在堆容量规划与压测验证阶段需要重点关注哪两个指标？

    ??? note "参考解答"

        1. 按排查成本从低到高的步骤：
           - **核对统一 GC 日志时间戳**：将业务延迟毛刺的时间点与 `gc.log` 中的停顿时间戳对齐，确认是否存在超时 Young/Mixed GC、频繁 Humongous 分配或 Full GC 退化；
           - **抓取故障窗口 60 秒 JFR（`jcmd <pid> JFR.start settings=profile`）**：检查 `jdk.GCPhasePause`、`jdk.ObjectAllocationOutsideTLAB`（定位大对象分配代码栈）、`jdk.JavaMonitorEnter`（锁竞争）与 `jdk.VirtualThreadPinned`（如启用虚拟线程）；
           - **检查宿主机与容器资源**：核实同一时间窗口是否存在容器 CPU Throttling、同步写盘阻塞（GC 或业务日志落盘卡顿）或下游 RPC 超时；
           - **检查安全点停顿（`-Xlog:safepoint`）**：排除因长计数循环或线程栈扫描耗时导致的 Time-To-Safepoint（TTSP）拉长。
        2. 在 G1 下的两项针对性优化：
           - **代码侧消除高频大对象分配**：借助 JFR 的 `ObjectAllocationOutsideTLAB` 定位构造超大 `byte[]` 或大字符串的调用点，改为流式写出（直接写 `OutputStream`）或分块缓冲复用；
           - **合理调大 G1 Region 尺寸**：`8 GiB` 堆默认的 Region 大小通常为 `4 MiB`（大对象阈值 `2 MiB`）。若业务确实存在无法拆分的 `2.5 MiB` 对象，可通过 `-XX:G1HeapRegionSize=8m` 将大对象阈值提高到 `4 MiB`，减少 Humongous 连续分配带来的碎片与 Full GC 退化。
        3. 切换 JDK 21 分代 ZGC 时重点关注两项指标：
           - **分配速率、回收后存活基线与 `Allocation Stall`**：并发回收期间应用线程仍在持续申请内存，需根据真实峰值分配速率预留足够的堆余量，确保压测中不出现 `Allocation Stall`；
           - **同等 CPU 配额下的吞吐量、CPU 利用率与端到端尾延迟**：ZGC 并发标记和重定位会消耗更多后台 CPU 资源，需验证在既定 CPU 限额下，停顿缩短的同时整体吞吐与请求 P99.9 确实获得改善。

## 参考资料

- [Oracle JDK 21 HotSpot Virtual Machine Garbage Collection Tuning Guide](https://docs.oracle.com/en/java/javase/21/gctuning/introduction-garbage-collection-tuning.html)
- [JEP 439: Generational ZGC](https://openjdk.org/jeps/439)
- [Oracle JDK 21 Documentation: JDK Flight Recorder](https://docs.oracle.com/en/java/javase/21/jfapi/index.html)
- [Oracle JDK 21 Tools Reference: `jcmd`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jcmd.html)
- [JDK 21 API: `java.lang.ref` Package (`SoftReference`, `WeakReference`, `PhantomReference`, `Cleaner`)](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/ref/package-summary.html)
- [JEP 421: Deprecate Finalization for Removal](https://openjdk.org/jeps/421)
