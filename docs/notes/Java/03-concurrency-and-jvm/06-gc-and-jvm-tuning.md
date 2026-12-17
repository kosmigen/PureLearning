# 垃圾回收与性能诊断

批量导入了一万行记录，堆占用从 100 MB 涨到 300 MB。导入结束后，监控曲线还停在 300 MB。只看这两个数字，很难判断程序有没有漏掉该释放的对象。

可以先找几次负载相近、回收范围也相近的 GC，看回收之后还剩多少。每轮都回到 100 MB 左右，和每轮都比上一次多留 20 MB，接下来的排查方向就不同了。

## 可达性分析与 GC Roots

### 两个对象互相引用，还能回收吗？

假设有两个节点，`a.next` 指向 `b`，`b.next` 又指回 `a`。如果程序中已经没有办法从其他地方找到它们，两者就都可以回收。只数引用次数，两个节点却各有一次引用。

HotSpot 从一组称为 **GC Roots** 的起点沿引用关系寻找存活对象。排查对象为什么还在时，经常会碰到几类路径。

- 工作线程仍在执行，栈帧里的局部变量还引用着对象。
- 活跃的类加载器加载了一个类，它的静态缓存一直保留着对象。
- 本地代码通过 JNI 全局引用持有对象，一直没有释放。

如果把上面两个节点中的一个放进静态缓存，顺着它的 `next` 就能找到另一个。只要这条强引用链还在，两个节点都会留下来。

### 三色标记与并发漏标屏障

现代低延迟收集器（如 G1 并发标记阶段、ZGC）在标记存活对象时允许业务线程并发运行。并发标记常以**三色抽象**描述对象状态：**白色**（尚未访问，标记结束后仍为白色即回收）、**灰色**（自身已访问，但直接引用字段尚未扫描完毕）、**黑色**（自身及其所有直接引用均已扫描完毕）。

并发执行期间，若业务线程同时造成以下两个条件，就会发生**漏标**（把存活对象误判为白色并回收）。

1. 业务线程在黑色对象上插入了一条指向某个白色对象的新引用；
2. 业务线程删除了所有灰色对象到达该白色对象的直接或间接引用。

打破任意一个条件即可保证正确性，不同收集器采用不同的写屏障（Write Barrier）方案。

- **原始快照（SATB，Snapshot-At-The-Beginning，G1 采用）**：通过写前屏障拦截“引用被覆盖或置空”的操作，将即将被断开的旧引用记录到 SATB 队列中，保证标记开始时刻存活的对象在本次周期内都不会被漏标（代价是可能产生少量浮动垃圾留到下次回收）。
- **增量更新（Incremental Update，传统 CMS 采用）**：通过写后屏障拦截黑色对象新增指向白色对象的引用，将其记为待重扫集合，在重新标记阶段重新以该黑色对象为根扫描。

## Java 四种引用强度与 `Cleaner`

为了在“必须存活”和“内存吃紧时自动释放”之间提供细粒度控制，`java.lang.ref` 将对象引用划分为四个强度等级。

| 引用类型 | 对应类 | 垃圾回收时机 | `get()` 行为 | 是否需配合 `ReferenceQueue` | 典型应用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 强引用（Strong） | 普通赋值 `Object o = new Object()` | 只要可达，宁可抛出 `OutOfMemoryError` 也不回收 | 直接访问对象 | 否 | 常规业务逻辑中的绝大多数对象 |
| 软引用（Soft） | `SoftReference<T>` | 内存充足时保留；**即将发生 OOM 前**二次回收 | 返回目标对象或 `null` | 可选 | 内存敏感的本地缓存（如图片缩略图缓冲） |
| 弱引用（Weak） | `WeakReference<T>` | **只要发生 GC**，无论内存是否充足都会立即回收 | 返回目标对象或 `null` | 可选 | `WeakHashMap`、`ThreadLocalMap` 的 Entry key、元数据映射 |
| 虚引用（Phantom） | `PhantomReference<T>` | 对象只剩虚可达时，可由 GC 清除关联引用 | 返回 `null` | 需要接收入队通知时使用 | 跟踪可达性变化，协调本地资源的清理 |

### 废弃的 `finalize()` 与现代替代方案 `Cleaner`

`Object.finalize()` 存在执行时机不确定、单线程队列易阻塞、可能“复活”对象及拖慢 GC 吞吐等缺陷，已于 JDK 9 标记为废弃、JDK 18（JEP 421）标记为待移除（`forRemoval = true`）。如果一段代码要释放文件句柄或本地内存，可以分两层处理。

1. 首选实现 `AutoCloseable` 并通过 `try-with-resources` 确定性关闭（参见 [异常体系与资源管理](../01-language-basics/06-exceptions-and-assertions.md)）；
2. 如果还要防备调用方忘记关闭，可以注册 `Cleaner`。清理动作不要直接或间接持有待清理的对象，否则对象一直可达。示例把动作写成静态嵌套类，单独保存清理所需的数据。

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

        // 仅用于教学演示触发 GC，生产代码禁止手动调用 System.gc()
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

典型运行输出（`Cleaner released` 与主线程打印顺序可能略有交错）。

```text
phantomRef.get()  : null
Cleaner released  : off-heap-buf-1
softRef alive     : true
weakRef alive     : false
phantom enqueued  : true
cleaner executed  : true
```

## 基础回收算法与分代假说

### 三种回收算法

| 算法名称 | 核心步骤 | 空间利用率与碎片 | 时间特征 | 适用区域 |
| :--- | :--- | :--- | :--- | :--- |
| 标记-清除（Mark-Sweep） | 标记存活对象，原地清除未标记空间 | 空间利用率高，但产生大量**不连续内存碎片** | 无需移动对象，分配大对象易提前触发 GC | 并发清理阶段（碎片过多时需降级整理） |
| 标记-复制（Mark-Copy） | 将存活对象整体复制到另一块空闲区域，清空原区域 | **无内存碎片**，但需预留空闲复制目标区 | 开销仅与**存活对象数量**成正比 | 存活率极低的新生代（如 Eden + Survivor） |
| 标记-整理（Mark-Compact） | 标记后将存活对象向内存一端紧凑移动，清理边界外空间 | **无内存碎片**，空间利用率 100% | 移动并修正所有引用地址开销较大 | 存活率高的老年代 |

### 分代假说与跨代引用优化

现代分代垃圾收集器的设计建立在三条长期验证的经验法则之上。

1. **弱分代假说**：绝大多数对象都是朝生夕死的（例如一次 HTTP 请求内创建的临时 DTO、字符串、迭代器）。
2. **强分代假说**：熬过越多次垃圾收集过程的对象，就越难以消亡（如 Spring 单例 Bean、本地配置缓存）。
3. **跨代引用假说**：跨代引用（老年代对象指向新生代对象）相对于同代引用仅占极少数。

据此，收集器将对象按年龄划分为**新生代（Young Generation）**与**老年代（Old Generation）**：新生代高频使用高效的标记-复制算法快速清理短命对象。对象经过若干次回收存活后（默认年龄阈值由动态年龄判定与 `-XX:MaxTenuringThreshold` 共同决定）晋升至老年代。

为了避免每次新生代回收（Minor / Young GC）都被迫扫描整个老年代寻找跨代引用，JVM 在老年代引入**记忆集（Remembered Set，RSet）**，HotSpot 具体采用**卡表（Card Table）**实现：将堆划分为固定大小（如 512 字节）的卡页（Card），每当老年代对象修改引用字段指向新生代对象时，写后屏障将该卡页标记为“脏卡（Dirty Card）”；Young GC 时只需把脏卡加入 GC Roots 扫描范围即可，较大缩短停顿时间。

## 现代收集器：G1 GC 与 JDK 21 分代 ZGC

### G1 GC：面向大堆与可预测停顿的默认收集器

自 JDK 9 起直至 JDK 21，**G1 GC（Garbage-First）**都是 HotSpot 的默认垃圾收集器。它打破了早期物理连续的新生代/老年代固定分区，而是将整个 Java 堆划分为约 `2048` 个大小相等的独立区域——**Region**（单个 Region 大小为 `1 MiB`～`32 MiB`，必须是 2 的幂，可通过 `-XX:G1HeapRegionSize` 显式指定）。

每个 Region 根据需要动态扮演四种逻辑角色。

- **Eden / Survivor Region**：构成逻辑上的新生代；
- **Old Region**：构成逻辑上的老年代；
- **Humongous Region（大对象区）**：专门存放大小**超过单个 Region 容量 50%** 的大对象（超过一个 Region 时使用连续多个 Humongous Region）。如果程序高频分配刚好踩过 50% 阈值的 `byte[]` 数组，会持续触发 `G1 Humongous Allocation` 与提前并发标记，这是线上排查 G1 抖动的高频根因之一。

G1 围绕用户设定的期望最大停顿时间 **`-XX:MaxGCPauseMillis`**（默认 `200 ms`）动态编排回收节奏，核心包含三种回收模式。

```mermaid
flowchart LR
    ALLOC["业务线程持续分配对象 (Eden / Humongous)"] -->|"Eden 满"| YGC["Young GC (STW 并行复制存活对象)"]
    YGC -->|"老年代占比达到 IHOP 阈值"| CM["并发标记周期 (Initial Mark → Concurrent Mark → Remark)"]
    CM -->|"筛选回收收益最高的 Old Region"| MIX["Mixed GC (STW 回收全部 Young + 部分高价值 Old Region)"]
    MIX -->|"回收速度跟不上分配速率时兜底"| FGC["Full GC (单/多线程整堆整理，需尽量避免)"]
    YGC -.->|"堆占用未达阈值，继续运行"| ALLOC
    MIX -.->|"老年代释放完成，回归常态"| ALLOC
```

- **Young GC**：Eden 区满时触发，STW 并行将存活对象复制到 Survivor 或晋升到 Old Region。
- **并发标记（Concurrent Marking）**：当老年代占用达到阈值（`-XX:InitiatingHeapOccupancyPercent`，默认自适应 IHOP，初始 45%）或触发大对象分配时启动，与业务线程并发扫描存活对象，计算每个 Old Region 的可回收垃圾比例。
- **Mixed GC**：并发标记完成后，G1 不会一次性清理所有老年代，而是按照“**垃圾最多、回收性价比最高（Garbage-First）**”的原则挑选若干 Old Region，连同整个新生代一起在停顿预算（`MaxGCPauseMillis`）内完成复制回收。
- **Full GC（退化兜底）**：若对象分配速率持续超过 Mixed GC 回收速率（晋升失败或巨型对象无连续 Region 可放），G1 会退化为耗时的整堆标记-整理 Full GC，线上应通过增大堆、调整 Region 大小或优化对象分配率避免其发生。

### JDK 21 分代 ZGC（JEP 439）

当在线服务对尾部延迟极为敏感（例如要求 P99.9 停顿低于 `1 ms`），G1 数十毫秒级的复制停顿可能依然偏高。JDK 21 通过 **JEP 439** 正式引入了**分代 ZGC（Generational ZGC）**，通过以下参数开启。

```sh
java -XX:+UseZGC -XX:+ZGenerational -Xms4g -Xmx4g -jar app.jar
```

> JDK 21 中 ZGC 默认仍为非分代模式，需显式追加 `-XX:+ZGenerational` 开启分代。自 JDK 23（JEP 474）起分代模式成为 ZGC 默认选项，JDK 24（JEP 490）移除了旧的非分代模式。

ZGC 实现**亚毫秒级 STW 停顿（且停顿时间几乎与堆大小脱钩，支持数十 MB 至 16 TB 堆）**依赖两项核心机制。

1. **染色指针（Colored Pointers）**：利用 64 位对象指针中的若干元数据比特位直接编码 GC 标记状态、重定位状态以及分代 ZGC 的跨代记忆信息（因此 ZGC 仅支持 64 位平台，且不支持 Compressed Oops）。
2. **读屏障（Load Barrier）与并发自愈**：绝大多数收集器在转移对象期间必须 STW 防止业务线程读到旧地址；ZGC 在业务线程从堆中读取对象引用时插入极轻量的读屏障，检查指针颜色位。若目标对象正处于并发转移中，读屏障立即查转发表定位新地址，并把原字段指针原地修正为新地址（**自愈，Self-healing**），后续读取不再触发慢路径。借此，ZGC 将**标记**与**对象转移**几乎全部并发化，STW 仅发生在极短暂的 GC Roots 初始扫描与阶段切换瞬间。

分代 ZGC 可以单独回收年轻代。若短命对象很多，可以观察年轻代的回收频率、并发回收耗时和分配时的等待时间。

### 同一段程序的 G1 和分代 ZGC 日志

同一份程序每次分配一个 256 KiB 的数组，每隔 50 次再往列表里放一个数组。运行两遍，只更换 JVM 参数。JDK 21 可以用 `-Xlog:gc` 打开回收日志。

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

```bash
java -Xms128m -Xmx128m -XX:+UseG1GC -Xlog:gc GcAllocationDemo
```

**G1 的一次输出**（时间、内存占用和回收次数都会变化）

```text
[0.004s][info][gc] Using G1
[0.018s][info][gc] GC(0) Pause Young (Normal) (G1 Evacuation Pause) 23M->1M(128M) 0.284ms
[0.021s][info][gc] GC(1) Pause Young (Normal) (G1 Evacuation Pause) 76M->2M(128M) 0.228ms
[0.021s][info][gc] GC(2) Pause Young (Normal) (G1 Evacuation Pause) 76M->4M(128M) 0.184ms
retained chunks: 12
```

```bash
java -Xms256m -Xmx256m -XX:+UseZGC -XX:+ZGenerational -Xlog:gc,gc+phases=info GcAllocationDemo
```

**分代 ZGC 的一次输出**（节选）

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

这次程序很快就退出了，日志末尾的 `Aborted` 表示退出时这轮回收还没做完。单凭这两次运行，无法比较两种收集器的吞吐量。

这份分代 ZGC 日志里，`Y:` 和 `O:` 分别标记年轻代和老年代的阶段。`Pause` 行是某一次停顿的耗时。换一台机器、换一批对象，数字都会变。看到 `Allocation Stall` 时，可以同时查看应用的分配速率、剩余空间和并发回收进度。

### 在同一负载下比较收集器

| 收集器 | 启用参数 | 比较时关注什么 |
| --- | --- | --- |
| Serial GC | `-XX:+UseSerialGC` | 单线程回收。在资源很少或运行时间短的进程中看启动开销和内存占用 |
| Parallel GC | `-XX:+UseParallelGC` | 跑同一批离线任务，对比总耗时以及暂停时间 |
| G1 GC | `-XX:+UseG1GC` | 先保留默认配置，观察暂停分布和回收后占用。暂停目标不保证每次都能达到 |
| 分代 ZGC | `-XX:+UseZGC -XX:+ZGenerational` | 关注尾延迟，也要看并发回收消耗的 CPU 和有无分配停顿 |
| Shenandoah GC | `-XX:+UseShenandoahGC` | 先确认所用 JDK 构建提供这个收集器，再比较并发回收时的 CPU 和停顿时间 |

## 常见 `OutOfMemoryError` 类型与内存规划

并非所有 `OutOfMemoryError` 都是因为 Java 堆不够大。收到 OOM 告警时，第一步是读取异常冒号后的具体描述字符串。

| OOM 异常信息 | 发生区域 | 常见直接原因 | 优先排查与处置 |
| :--- | :--- | :--- | :--- |
| `Java heap space` | Java 堆 | 内存泄漏（静态集合/缓存只增不减、未关闭会话）或业务峰值确实超出 `-Xmx` | 开启 `-XX:+HeapDumpOnOutOfMemoryError`，用 MAT / VisualVM 分析 Dominator Tree 与 GC Roots 引用链 |
| `GC overhead limit exceeded` | Java 堆 | 超过 98% 的时间用于 GC 且单次回收不足 2% 堆空间 | 堆接近耗尽却未立刻分配失败的保护信号；根因与处置同 `Java heap space`，切勿盲目关闭检查参数 |
| `Metaspace` | 堆外元空间 | 动态代理、CGLIB、反射生成类、Groovy/脚本引擎反复生成新类且类加载器未卸载 | 设置 `-XX:MaxMetaspaceSize`，用 `jcmd <pid> VM.classloader_stats` 与 `GC.class_stats` 定位持续增长的类加载器 |
| `Direct buffer memory` | 堆外直接内存 | NIO / Netty 频繁分配 `DirectByteBuffer` 泄漏、未释放引用或超过 `-XX:MaxDirectMemorySize` | 检查堆外缓存池释放与 `-XX:MaxDirectMemorySize` 配置，结合 NMT 跟踪本地内存 |
| `unable to create native thread` | OS 线程/本地内存 | 平台线程泄漏创建过多，触及 OS `ulimit -u`、`pid_max` 或宿主机可用原生内存耗尽 | `jstack` 统计线程数与命名规律，修复线程池无界创建问题，或在高 I/O 场景迁移至虚拟线程 |
| `Requested array size exceeds VM limit` | Java 堆 | 代码试图分配超过数组长度硬上限（略小于 `Integer.MAX_VALUE`）的数组 | 检查反序列化长度字段、动态扩容逻辑是否存在溢出或恶意输入 |

### 容器给了 4 GiB，堆可以设多大

给容器分配 4 GiB，把 `-Xms` 和 `-Xmx` 都设成 3800 MiB，留给堆以外的空间只剩约 296 MiB。线程栈、元空间、代码缓存、直接缓冲区和 GC 的数据结构都要占用内存。预留的地址空间和已经驻留在物理内存里的页也要分开看。

如果进程被容器的内存限制终止，JVM 可能来不及写出堆转储。退出码 137 说明进程通常是被 `SIGKILL` 终止的，还得结合容器事件和系统日志判断原因。

下面是一组便于实验的启动参数。假定当前目录有 `app.jar`，`/var/log/app` 存在、可写并有足够的剩余空间。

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

这里的 70% 和 256 MB 只是实验值。先在接近实际负载的环境里量一下堆外用量，再定上限。把元空间限制设得过低，还会引入新的 `OutOfMemoryError: Metaspace`。

## 常用诊断工具与 JFR 飞行记录器排查流程

### JDK 内置命令行工具速查

下面的工具随 JDK 一起提供。精简的运行时镜像里可能没有这些命令。

| 工具 | 典型命令 | 核心用途与线上风险提示 |
| :--- | :--- | :--- |
| `jps` | `jps -lvm` | 列出本机所有 JVM 进程 PID、主类及启动参数 |
| `jstat` | `jstat -gcutil <pid> 1000 10` | 按秒持续输出各代占用率、YGC/FGC 次数与累计耗时，极低开销 |
| `jstack` | `jstack -l <pid> > thread.txt` | 导出平台线程栈、锁持有关系与死锁检测（大量虚拟线程时改用 `jcmd Thread.dump_to_file`） |
| `jmap` | `jmap -histo:live <pid>` / `-dump:live,format=b,file=heap.hprof <pid>` | 统计存活对象直方图或导出堆转储；**注意带 `live` 与 dump 会触发较长 STW**，线上大堆优先先摘流量再抓取 |
| `jcmd` | `jcmd <pid> help` | **现代官方推荐的统一诊断入口**，可替代大多数 `jstat`/`jstack`/`jmap` 与 JFR 控制操作 |

下面几条命令中的 `<pid>` 都换成目标 Java 进程的编号。

```sh
# 1. 查看生效的 JVM 参数与堆内存摘要
jcmd <pid> VM.flags
jcmd <pid> GC.heap_info

# 2. 导出包含虚拟线程与结构化并发层级的 JSON 线程转储（JDK 21 新增）
jcmd <pid> Thread.dump_to_file -format=json /tmp/threads.json

# 3. 启用本地内存追踪（需启动时附带 -XX:NativeMemoryTracking=summary）查看堆外分布
jcmd <pid> VM.native_memory summary

# 4. 在不重启服务的情况下动态开启 60 秒 JFR 性能剖析
jcmd <pid> JFR.start name=diag duration=60s settings=profile filename=/tmp/diag.jfr
```

### JDK Flight Recorder（JFR）低开销全链路剖析

**JFR（JDK Flight Recorder）** 是直接内置于 HotSpot JVM 内部的事件采集引擎，典型配置下性能开销低于 **1%**，适合在生产环境长期开启持续环形缓冲，或在延迟抖动窗口按需录制 30～60 秒的 `.jfr` 样本文件。

录制完成后，既可以用图形工具 **JDK Mission Control（JMC）** 打开做火焰图与时间轴分析，也可以直接在终端用 JDK 自带的 `jfr` 命令快速检查摘要或过滤特定事件。

```sh
# 查看录制文件包含的事件种类与计数
jfr summary /tmp/diag.jfr

# 过滤查看耗时较长的垃圾回收停顿或 JDK 21 虚拟线程固定事件
jfr print --events jdk.GCPhasePause,jdk.VirtualThreadPinned /tmp/diag.jfr
```

对于离线启动场景，也可在启动参数中直接挂载录制（例如 `-XX:StartFlightRecording=filename=sample.jfr,settings=default`），程序退出时会自动落盘。

### 生产性能故障标准排查决策流

遇到线上告警时，避免凭直觉盲目调参，按“现象定位 → 采集证据 → 根因验证”的固定路径收敛问题。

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
    RT2 --> RT3["按证据优化代码/锁粒度，必要时调整堆或切换分代 ZGC"]
```

关于 JVM 运行时区域划分与类加载器元空间细节，可对照阅读 [JVM 内存与类加载机制](05-jvm-memory-and-classloading.md)。涉及虚拟线程固定事件排查可参考 [虚拟线程与结构化并发](04-virtual-threads.md)。

## 注意事项

示例里的 100 MB 和 300 MB 只用来说明看图的方法。同一批数据反复导入后，如果还在增长，可以对比两份对象直方图，再查增长的对象被谁引用。缓存正在预热也会使存活对象增多。

堆转储可能包含完整请求、令牌和用户数据。采集前先确认磁盘空间，限制文件访问范围，并给采集安排合适的时间窗口。

## 习题

??? question "习题 1　容器 `Exit Code 137` 与堆外内存规划"

    某 Spring Boot 服务部署在内存上限为 `4 GiB` 的 Kubernetes Pod 中，启动参数配置为 `-Xms3800m -Xmx3800m -XX:+HeapDumpOnOutOfMemoryError`。上线高并发压测 20 分钟后，Pod 突然重启，容器状态显示 `OOMKilled (Exit Code 137)`，且磁盘上没有生成任何 `heapdump.hprof` 文件，业务日志里也没有 `java.lang.OutOfMemoryError`。

    1. 解释为什么既没有抛出 Java `OutOfMemoryError`，也没有生成 `heapdump.hprof` 文件。
    2. 列出除 Java 堆之外占用容器 RSS 内存的四项主要开销，并给出一组合理的 JDK 21 容器启动参数。

    ??? note "参考解答"

        1. **根因是触发了操作系统内核的 cgroup OOM Killer，而非 JVM 堆耗尽**。当 Java 堆尚未触及 `3800 MiB` 上限时，JVM 自身不会抛出 `OutOfMemoryError`，自然也不会触发 `-XX:+HeapDumpOnOutOfMemoryError`。但由于整个 JVM 进程的总常驻内存（堆 + 堆外各区域）超过了容器 `4 GiB` 物理上限，Linux 内核直接向进程发送不可捕获的 `SIGKILL` 信号（`128 + 9 = 137`）强行终止进程。
        2. **除 Java 堆外的四项主要内存开销**：
           - 元空间（Metaspace，存放类元数据与字节码）；
           - 平台线程原生栈（`线程数 × -Xss`，例如 300 个线程即占用约 300 MiB 栈空间）；
           - JIT 编译代码缓存（Code Cache，默认可达 240 MiB）；
           - NIO / Netty 直接内存（Direct Memory）以及 GC 内部数据结构（卡表、记忆集、ZGC/G1 元数据）和 JNI 本地库分配。
        3. **推荐参数调整**：去掉固定的 `-Xms3800m -Xmx3800m`，改用容器感知百分比并限制元空间与直接内存上限（为堆外预留 `1.0～1.2 GiB` 余量）：
           `-XX:InitialRAMPercentage=70.0 -XX:MaxRAMPercentage=70.0 -XX:MaxMetaspaceSize=256m -XX:MaxDirectMemorySize=256m -XX:+HeapDumpOnOutOfMemoryError -XX:HeapDumpPath=/var/log/app/heapdump.hprof`。

??? question "习题 2　弱引用、`ThreadLocalMap` 内存泄漏与 `Cleaner` 正确用法"

    1. `ThreadLocal.ThreadLocalMap` 中的 `Entry` 继承自 `WeakReference<ThreadLocal<?>>`，用弱引用指向 `ThreadLocal` key。为什么在线程池场景下，如果不手动调用 `threadLocal.remove()`，依然可能发生内存泄漏？
    2. 某开发者使用 `java.lang.ref.Cleaner` 兜底释放堆外句柄，写出了如下代码：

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

    为什么对象一直没有被回收？怎样才能让清理动作在需要时执行？

    ??? note "参考解答"

        1. **`Entry` 只有 key 是弱引用，value 依然是强引用**。当外部业务代码断开对 `ThreadLocal` 实例的强引用后，下一次 GC 会回收 `ThreadLocal` 对象，使 `Entry.key` 变为 `null`。但只要工作线程仍在线程池中长期存活，存在一条强引用链：`Thread → ThreadLocalMap → Entry[] → Entry → value`。除非后续该线程碰巧再次读写 `ThreadLocalMap` 触发惰性清理（`expungeStaleEntry`），否则这个 `value` 对象将一直滞留在堆中造成内存泄漏。因此每次使用完 `ThreadLocal` 必须在 `finally` 块中显式执行 `remove()`。
        2. **问题出在这里**：Lambda 表达式 `() -> freeNative(this.address)` 隐式捕获了外部实例 `this`（等价于持有 `BufferHolder` 的强引用），并把该 Lambda 注册进了全局静态 `CLEANER` 维护的链表中。这导致 `BufferHolder` 实例从 `CLEANER` 出发始终强可达，永远不会被 GC 判定为虚可达，清理回调永远不会执行，同时还会导致 `BufferHolder` 对象本身泄漏。
        3. **正确改法**：把清理状态提取到不持有外部对象引用的 `static` 内部类或 `record`（仅保存基本类型 `long address`），同时让 `BufferHolder` 实现 `AutoCloseable` 支持显式关闭：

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

??? question "习题 3　线上接口偶发 800 ms 长尾毛刺的排查与分代 ZGC 评估"

    某 JDK 21 订单查询服务使用默认 G1 GC（`-Xms8g -Xmx8g`），平时平均响应时间为 `15 ms`，但每小时会出现数次 `600 ms`～`900 ms` 的 P999 延迟毛刺。

    1. 结合 GC 日志与 JFR，列出按优先级排序的四步排查流程，说明每一步要找什么关键证据。
    2. 假设排查发现日志中频繁出现 `Pause Young (Concurrent Start) (G1 Humongous Allocation)` 以及随后偶发的 `Pause Full (G1 Compaction Pause) 750ms`，请给出不更换收集器时的两项针对性优化措施。
    3. 如果团队评估切换到 JDK 21 分代 ZGC（`-XX:+UseZGC -XX:+ZGenerational`），除了开启参数外，在堆容量规划和压测验证中需要重点关注哪两个指标？

    ??? note "参考解答"

        1. **四步排查流程**：
           - **第一步：核对统一 GC 日志（`gc.log`）时间戳**：将延迟毛刺时间点与 GC 停顿时间点对齐，确认是否存在长 Young GC、Mixed GC 超过 `MaxGCPauseMillis` 预算、Humongous 分配或 Full GC 退化；
           - **第二步：采集故障窗口 60 秒 JFR（`jcmd <pid> JFR.start settings=profile`）**：分析 `jdk.GCPhasePause`、`jdk.ObjectAllocationOutsideTLAB`（定位大对象分配代码栈）、`jdk.JavaMonitorEnter`（锁竞争）与 `jdk.VirtualThreadPinned`（若启用虚拟线程）；
           - **第三步：核对宿主机与系统资源**：确认是否同时存在容器 CPU Throttling、磁盘刷盘阻塞（GC 日志或业务日志同步写盘卡顿）或下游 RPC 超时；
           - **第四步：检查安全点停顿（`-Xlog:safepoint`）**：排除因长计数循环或大批量线程偏向/栈扫描导致的 Time-To-Safepoint（TTSP）过长。
        2. **G1 下的针对性优化**：
           - **代码侧消除高频大对象**：依据 JFR `ObjectAllocationOutsideTLAB` 找到反复分配大数组/大字符串序列化结果的调用点，改为流式输出（如直接写 `OutputStream` 而非先拼成超大 `byte[]`）或复用分块缓冲；
           - **合理调大 G1 Region 大小**：8 GiB 堆默认 Region 大小为 `4 MiB`（大对象阈值 `2 MiB`）。若业务确实存在不可避免的 `2.5 MiB` 对象，可通过 `-XX:G1HeapRegionSize=8m` 将大对象阈值提高到 `4 MiB`，避免触发 Humongous 连续 Region 分配碎片和 Full GC。
        3. **切换 JDK 21 分代 ZGC 的两项重点关注指标**：
           - 比较相同流量下的分配速率、回收后存活量和 `Allocation Stall`。并发回收时应用还会申请内存，所需余量要结合实际峰值估算。
           - 在相同的 CPU 配额下，同时记录吞吐量、CPU 利用率和请求尾延迟，确认暂停缩短后业务请求是否也更快。

## 参考资料

- [Oracle JDK 21 HotSpot Virtual Machine Garbage Collection Tuning Guide](https://docs.oracle.com/en/java/javase/21/gctuning/introduction-garbage-collection-tuning.html)
- [JEP 439: Generational ZGC](https://openjdk.org/jeps/439)
- [Oracle JDK 21 Documentation: JDK Flight Recorder](https://docs.oracle.com/en/java/javase/21/jfapi/index.html)
- [Oracle JDK 21 Tools Reference: `jcmd`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jcmd.html)
- [JDK 21 API: `java.lang.ref` Package (`SoftReference`, `WeakReference`, `PhantomReference`, `Cleaner`)](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/ref/package-summary.html)
- [JEP 421: Deprecate Finalization for Removal](https://openjdk.org/jeps/421)
