# JVM 内存与类加载机制

Java 程序在运行期的对象分布、类型隔离与指令执行行为，由 HotSpot JVM 的内存布局和类加载体系共同决定。本文以 JDK 21 LTS 为基准，依次拆解 JVM 运行时数据区、对象创建过程与 64 位内存布局、类加载的五个阶段与初始化边界、双亲委派与自定义类加载器，以及通过 `javap` 阅读字节码的基本方法。

## JVM 运行时数据区

线程执行方法时，参数与局部变量保存在各自私有的栈帧中；如果变量存放的是对象引用，引用指向的对象实例则位于所有线程共享的堆内存中。厘清线程私有区域与进程共享区域的边界，是理解并发可见性与内存溢出的前提：

```mermaid
flowchart TB
    subgraph PRIV["线程私有区 (随线程创建与销毁)"]
        PC["程序计数器 (PC Register)"]
        VMS["Java 虚拟机栈 (JVM Stack / 栈帧)"]
        NMS["本地方法栈 (Native Method Stack)"]
    end

    subgraph SHARED["线程共享区 (Java 堆内存)"]
        HEAP["Java 堆 (Heap: 对象实例 / 数组 / TLAB / 字符串常量池)"]
    end

    subgraph NATIVE["堆外本地内存 (OS Native Memory)"]
        META["元空间 Metaspace (方法区实现: Klass 元数据 / 字节码 / 运行时常量池)"]
        DIRECT["直接内存 Direct Memory (NIO DirectByteBuffer)"]
        CODE["Code Cache (JIT 编译后的本地机器码)"]
    end

    VMS -->|"局部变量表对象引用"| HEAP
    HEAP -->|"对象头 Klass Pointer"| META
    VMS -.->|"JNI / Unsafe / ByteBuffer"| DIRECT
```

### 内存区域职责与异常边界

| 内存区域 | 线程归属 | 存储内容 | 常用 JVM 参数 | 常见异常 |
| :--- | :--- | :--- | :--- | :--- |
| 程序计数器（PC Register） | 线程私有 | 当前线程正在执行的字节码指令地址（执行 `native` 方法时为 `undefined`） | 无 | 唯一不会抛出 OOM 的区域 |
| Java 虚拟机栈（JVM Stack） | 线程私有 | 每次方法调用压入一个栈帧，内含局部变量表、操作数栈、动态链接与返回地址 | `-Xss`（默认约 `1 MiB`） | `StackOverflowError`、`OutOfMemoryError` |
| 本地方法栈（Native Method Stack） | 线程私有 | 为 `native` 方法执行提供栈空间；HotSpot 将其与虚拟机栈合二为一 | `-Xss` | `StackOverflowError`、`OutOfMemoryError` |
| Java 堆（Heap） | 线程共享 | 绝大多数对象实例、数组、TLAB 分配缓冲与字符串常量池 | `-Xms`、`-Xmx` | `OutOfMemoryError: Java heap space` |
| 元空间（Metaspace） | 线程共享（本地内存） | HotSpot JDK 8+ 对方法区规范的实现，存放类结构元数据（`Klass`）、方法字节码、运行时常量池与静态变量元信息 | `-XX:MetaspaceSize`、`-XX:MaxMetaspaceSize` | `OutOfMemoryError: Metaspace` |
| 直接内存（Direct Memory） | 进程共享（本地内存） | NIO `ByteBuffer.allocateDirect()` 分配的堆外字节缓冲，减少 Java 堆与内核间的复制 | `-XX:MaxDirectMemorySize`（默认近似 `-Xmx`） | `OutOfMemoryError: Direct buffer memory` |

排查跨版本遗留资料时，需留意 HotSpot 在不同 JDK 版本间的三处内存边界变化：

- **元空间替代永久代**：从 JDK 8 起，HotSpot 将原永久代（PermGen）中的类元数据移入本地内存的元空间（Metaspace）。排查动态生成类是否导致泄漏时，除观察堆占用外，还要关注已加载类数量和元空间水位。
- **字符串常量池与静态变量的位置**：自 JDK 7 起，字符串常量池（StringTable）与类的静态变量（存储在对应的 `java.lang.Class` 对象中）均位于 **Java 堆**内，受常规垃圾回收管理（字符串驻留与不可变语义见 [字符串与文本处理](../01-language-basics/03-strings-and-text.md)）。
- **虚拟线程调用栈的位置**：平台线程的调用栈位于堆外原生虚拟机栈，而 JDK 21 虚拟线程的调用栈帧以 Continuation 对象形式存放在 **Java 堆**中（调度细节见 [虚拟线程与结构化并发](04-virtual-threads.md)）。

通过 `java.lang.management` API 可以在运行期直接读取堆、元空间与直接内存池的当前使用量：

```java title="RuntimeMemoryObserveDemo.java"
import java.lang.management.BufferPoolMXBean;
import java.lang.management.ManagementFactory;
import java.lang.management.MemoryMXBean;
import java.lang.management.MemoryPoolMXBean;
import java.nio.ByteBuffer;

public class RuntimeMemoryObserveDemo {
    private static String formatMiB(long bytes) {
        return bytes < 0 ? "unlimited" : String.format("%.2f MiB", bytes / (1024.0 * 1024.0));
    }

    public static void main(String[] args) {
        MemoryMXBean memoryMXBean = ManagementFactory.getMemoryMXBean();
        System.out.println("Heap used / max      : "
                + formatMiB(memoryMXBean.getHeapMemoryUsage().getUsed()) + " / "
                + formatMiB(memoryMXBean.getHeapMemoryUsage().getMax()));

        for (MemoryPoolMXBean pool : ManagementFactory.getMemoryPoolMXBeans()) {
            if ("Metaspace".equals(pool.getName())) {
                System.out.println("Metaspace used / max : "
                        + formatMiB(pool.getUsage().getUsed()) + " / "
                        + formatMiB(pool.getUsage().getMax()));
            }
        }

        // 分配 4 MiB 堆外直接内存并观察 Direct Buffer Pool 变化
        ByteBuffer direct = ByteBuffer.allocateDirect(4 * 1024 * 1024);
        direct.putInt(0, 42);
        for (BufferPoolMXBean bp : ManagementFactory.getPlatformMXBeans(BufferPoolMXBean.class)) {
            if ("direct".equals(bp.getName())) {
                System.out.println("Direct pool          : count=" + bp.getCount()
                        + ", used=" + formatMiB(bp.getMemoryUsed()));
            }
        }

        // 字符串常量池位于 Java 堆中，intern() 返回池中唯一引用
        String heapStr = new StringBuilder("jvm-").append("21").toString();
        String interned = heapStr.intern();
        System.out.println("intern == literal    : " + (interned == "jvm-21"));
    }
}
```

指定堆与元空间上限运行：

```sh
javac --release 21 RuntimeMemoryObserveDemo.java
java -Xms64m -Xmx256m -XX:MaxMetaspaceSize=128m RuntimeMemoryObserveDemo
```

典型输出（具体数值随运行环境波动）：

```text
Heap used / max      : 2.03 MiB / 256.00 MiB
Metaspace used / max : 0.76 MiB / 128.00 MiB
Direct pool          : count=1, used=4.00 MiB
intern == literal    : true
```

## 对象创建与 HotSpot 内存布局

### 对象创建的五个阶段

字节码执行 `new` 指令时，HotSpot 按以下顺序完成实例化：

1. **类加载检查**：在运行时常量池中定位目标类的符号引用，检查对应的类是否已完成加载、解析与初始化；若尚未加载，则先执行类加载流程。
2. **堆内存分配**：对象占用的字节数在类加载完成后即已确定。依据垃圾收集器是否具备空间整理能力，分配方式分为**指针碰撞（Bump the Pointer，内存连续规整时直接移动空闲指针）**和**空闲列表（Free List，存在碎片时查表分配）**。为减少多线程并发分配时的锁争用，HotSpot 为每个线程在 Eden 区预先划出私有缓冲——**TLAB（Thread Local Allocation Buffer，默认开启 `-XX:+UseTLAB`）**。小对象优先在当前线程的 TLAB 内无锁分配，仅在 TLAB 耗尽向堆申请新块时才通过 CAS 同步。
3. **内存零值初始化**：将新分配的实例字段空间全部清零（不含对象头），确保实例字段即使没有显式赋初值，也拥有确定的默认值（`0`、`false`、`null`）。
4. **设置对象头**：写入指向元空间 `Klass` 元数据的类型指针、GC 分代年龄与锁状态标志。
5. **执行 `<init>` 构造器**：按父类到子类的顺序执行实例字段显式赋值、实例初始化块与构造方法体，再把对象引用留在操作数栈顶（类与构造器细节见 [面向对象、类与 Record](../01-language-basics/04-oop-classes-and-objects.md)）。

> JIT 逃逸分析优化：如果即时编译器（C2）经由逃逸分析确认某个对象不会逃逸出当前方法或当前线程，HotSpot 可能会执行**标量替换（Scalar Replacement）**，将对象的字段直接拆散为局部变量存放在栈帧或寄存器中，完全省去堆上分配。

### 64 位对象内存布局

在 64 位 HotSpot JVM 中，一个普通对象在 Java 堆中由三部分连续排列：

1. **对象头（Object Header）**：
   - **Mark Word（8 字节）**：动态复用的 64 位状态字，存放对象的运行时元数据（身份哈希码、GC 分代年龄、锁标志位或指向锁记录与监视器的指针）；
   - **Klass Pointer（类型指针）**：指向元空间中所属类的 `Klass` 元数据。默认开启压缩类指针（`-XX:+UseCompressedClassPointers`）时占 **4 字节**，关闭时占 **8 字节**；
   - **数组长度（Array Length，仅数组对象包含）**：额外占 **4 字节**（`int`），直接决定了 Java 数组长度处于 `Integer.MAX_VALUE` 量级上限。
2. **实例数据（Instance Data）**：存放对象各实例字段的值（包含父类继承字段）。HotSpot 默认按字段宽度降序排列（`long`/`double` 8B → `int`/`float` 4B → `short`/`char` 2B → `byte`/`boolean` 1B → 对象引用 `reference`），并把较窄字段回填到前面留出的空隙中，以减少内部对齐浪费。
3. **对齐填充（Padding）**：HotSpot 要求任意对象的起始地址与总大小均为 **8 字节的整数倍**（由 `-XX:ObjectAlignmentInBytes` 控制，默认 `8`）。若对象头加实例数据不是 8 的倍数，则在末尾补齐空字节。

### Mark Word 状态位分布

为在 64 bit 内承载多种运行状态，Mark Word 依据最低 2～3 位锁标志解释其余比特位。自 JDK 15（JEP 374）废弃并默认禁用偏向锁后，JDK 21 默认只使用无锁、轻量级锁与重量级锁状态：

| 对象状态 | 高位字段内容（共 61～62 bit） | 锁标志位（低 2 bit） |
| :--- | :--- | :--- |
| 无锁（Normal） | 未使用 `25 bit` + 身份哈希码 `31 bit`（首次调用 `identityHashCode` 时惰性写入） + 未使用 `1 bit` + GC 分代年龄 `4 bit` + 偏向位 `0`（`1 bit`） | `01` |
| 轻量级锁定（Lightweight Locked） | 指向当前线程栈中锁记录（Lock Record）的指针（`62 bit`） | `00` |
| 重量级锁定（Heavyweight Locked） | 指向堆外互斥量 `ObjectMonitor` 的指针（`62 bit`） | `10` |
| GC 标记（Marked for GC） | 垃圾收集器内部标记使用（`62 bit`） | `11` |

GC 分代年龄占用 `4 bit`，最大值为 `2^4 - 1 = 15`，因此 `-XX:MaxTenuringThreshold` 的最大合法值同样为 `15`。

### 压缩指针与 `32 GiB` 堆边界

在 64 位平台上，原生对象引用（Ordinary Object Pointer，简称 OOP）占 8 字节，会拉高堆内存开销并降低 CPU 缓存命中率。HotSpot 默认开启 **`-XX:+UseCompressedOops`**（及 `-XX:+UseCompressedClassPointers`），借助“对象按 8 字节对齐”的前提压缩指针宽度：

- 所有对象地址的低 3 位恒为 `000`；
- JVM 将 64 位真实地址右移 3 位，以 32 位偏移量存储（每个对象引用仅占 **4 字节**），读取时再左移 3 位并加上基址还原；
- 32 位压缩指针能够寻址的最大堆空间为：

$$
2^{32} \times 8\text{ bytes} = 32\text{ GiB}
$$

当 `-Xmx` 达到或超过 `32 GiB` 时，Compressed Oops 自动失效，对象引用和 Klass 指针都会回到 8 字节，堆内可容纳的对象数量可能下降 15%～25%。规划大堆容量时，常见做法是将 `-Xmx` 控制在 **`30g`～`31g`** 以保留压缩指针收益；若业务确实需要更大堆，则直接跨越到 `48g` 以上，避免停留在 `32g`～`40g` 之间“多分配了物理内存，实际可用容量却没有增长”的区间。

## 类加载流程与初始化时机

一个类型从 `.class` 字节码进入内存到运行就绪，依次经过五个阶段：**加载（Loading）→ 验证（Verification）→ 准备（Preparation）→ 解析（Resolution）→ 初始化（Initialization）**，其中验证、准备、解析合称为**链接（Linking）**：

```mermaid
flowchart LR
    LOAD["1. 加载 (Loading): 读取字节流生成 Class 对象"] --> VER["2. 验证 (Verification): 校验魔数/字节码/符号安全"]
    VER --> PREP["3. 准备 (Preparation): static 字段分配空间并赋零值"]
    PREP --> RES["4. 解析 (Resolution): 符号引用转为直接引用"]
    RES --> INIT["5. 初始化 (Initialization): 执行 clinit 静态赋值与静态块"]
```

### 加载、链接与初始化的职责划分

- **加载**：依据类的全限定名获取二进制字节流（可来自本地 `.class`、JAR 包、网络或运行期动态代理生成的字节码），在元空间建立运行时数据结构，并在堆中创建对应的 `java.lang.Class` 对象作为访问入口；
- **验证**：校验文件格式（`0xCAFEBABE` 魔数、主次版本号）、继承关系合法性、字节码类型安全及符号引用的访问权限；
- **准备**：为类变量（`static` 字段，不含实例字段）分配内存并赋**初始零值**。例如 `public static int count = 123;` 在准备阶段结束后 `count` 的值为 **`0`** 而非 `123`。例外是同时由 `static final` 修饰的**编译期常量**（基本类型或字符串字面量，字节码中带有 `ConstantValue` 属性），它们在准备阶段即直接赋予目标常量值；
- **解析**：将常量池中的符号引用（类、字段、方法描述符）替换为直接引用（偏移量或内存指针）。解析不要求在初始化之前一次性全部完成，可以按需延迟执行（以支持 `invokedynamic` 等动态派发）；
- **初始化**：执行编译器自动收集生成的类构造器 `<clinit>()` 方法。`<clinit>()` 按源码顺序汇总所有 `static` 字段的显式赋值与 `static { ... }` 代码块。JVM 保证多线程环境下同一个类的 `<clinit>()` 具备同步互斥语义且仅执行一次，并保证父类 `<clinit>()` 先于子类完成。

### 主动引用与被动引用

JVM 规范明确限定，只有在对类发生**主动引用**时才会触发初始化，包括：`new` 实例化、读写非常量 `static` 字段、调用 `static` 方法、通过 `Class.forName(...)` 反射加载、初始化子类时触发父类初始化、作为程序主类启动，以及接口包含 `default` 方法且其实现类初始化。

以下常见的**被动引用**不会触发目标类的 `<clinit>()`：

1. 通过子类引用父类声明的 `static` 字段，只初始化声明该字段的父类，不初始化子类；
2. 创建某类型的数组（如 `Child[] arr = new Child[2]`），触发的是 JVM 动态生成的数组类 `[L...Child;`，不会初始化元素类 `Child`；
3. 读取 `static final` 编译期常量，因为常量值在编译阶段已直接内联折叠到调用方的常量池中；而依赖运行期表达式赋值的 `static final` 字段（如 `String.valueOf(21)`）不属于编译期常量，读取时会触发声明类的初始化。

```java title="ClassInitOrderDemo.java"
public class ClassInitOrderDemo {
    static class Parent {
        static final String COMPILE_CONST = "JDK-21";
        static int parentValue = 10;

        static {
            System.out.println("[clinit] Parent initialized");
        }

        Parent() {
            System.out.println("[init]   Parent constructor");
        }
    }

    static class Child extends Parent {
        static {
            System.out.println("[clinit] Child initialized");
        }

        Child() {
            System.out.println("[init]   Child constructor");
        }
    }

    static class RuntimeHolder {
        static final String RUNTIME_CONST = String.valueOf(21);

        static {
            System.out.println("[clinit] RuntimeHolder initialized");
        }
    }

    public static void main(String[] args) {
        System.out.println("1. compile-time const: " + Parent.COMPILE_CONST);
        Child[] array = new Child[2];
        System.out.println("2. array created, length=" + array.length);
        System.out.println("3. access Parent static via Child: " + Child.parentValue);
        System.out.println("4. access runtime final const: " + RuntimeHolder.RUNTIME_CONST);
        System.out.println("5. instantiate Child:");
        new Child();
    }
}
```

输出：

```text
1. compile-time const: JDK-21
2. array created, length=2
[clinit] Parent initialized
3. access Parent static via Child: 10
[clinit] RuntimeHolder initialized
4. access runtime final const: 21
5. instantiate Child:
[clinit] Child initialized
[init]   Parent constructor
[init]   Child constructor
```

> 编译期常量内联还会带来一个容易踩坑的构建细节：如果某个公共类修改了 `public static final int PORT = 8080;` 并单独重新编译，但未重新编译依赖它的调用方模块，旧调用方的字节码中仍会保留内联后的旧值 `8080`。定位此类问题时，可用 `javap -c` 查看调用方指令是直接压入常量（`sipush`/`ldc`）还是执行了 `getstatic`。若想在运行期观察类的加载与初始化先后顺序，可在启动参数中添加 `-Xlog:class+load=info` 或 `-Xlog:class+init=info`，再按目标类名过滤日志。

## 类加载器层级与双亲委派机制

### JDK 9+ 三层内置类加载器与委派流程

自 JDK 9 引入模块系统（JPMS）起，早期依赖 `jre/lib/ext` 目录的 `ExtClassLoader` 已被移除并由 **`PlatformClassLoader`** 替代，三层内置类加载器也不再继承 `URLClassLoader`：

- **启动类加载器（Bootstrap ClassLoader）**：由 JVM 内部 C++ 代码实现，负责加载 `java.base` 等基础 JDK 模块。在 Java 代码中调用 `String.class.getClassLoader()` 返回 `null`；
- **平台类加载器（Platform ClassLoader）**：负责加载 `java.sql`、`java.xml` 等平台扩展模块，`getName()` 返回 `"platform"`；
- **应用类加载器（Application / System ClassLoader）**：负责加载 `-cp` 类路径与模块路径下的业务代码和三方依赖，`getName()` 返回 `"app"`；
- **自定义类加载器**：继承 `java.lang.ClassLoader`，默认父加载器为应用类加载器。

**双亲委派模型（Parent Delegation Model）**约定：除启动类加载器外，类加载器收到加载请求时先检查本地是否已经加载过该类；若未加载，则先将请求逐层向上委派给父加载器，直至启动类加载器。只有父加载器在其职责范围内无法找到该类时，子加载器才调用自身的 `findClass()` 尝试加载：

```mermaid
flowchart BT
    CUSTOM["自定义 ClassLoader"] -->|"1. 向上委派"| APP["AppClassLoader (classpath)"]
    APP -->|"2. 向上委派"| PLAT["PlatformClassLoader (平台模块)"]
    PLAT -->|"3. 向上委派"| BOOT["BootstrapClassLoader (核心模块)"]
    BOOT -.->|"4. 找不到则回退"| PLAT
    PLAT -.->|"5. 找不到则回退"| APP
    APP -.->|"6. 找不到则回退"| CUSTOM
```

双亲委派机制提供两项基础保障：

1. **沙箱安全**：即便业务代码伪造了同名 `java.lang.String`，加载请求也会逐级委派到启动类加载器，始终返回 JDK 自带的 `String`，防止核心类被替换。
2. **类唯一性**：在 JVM 中，一个类的唯一身份由**“加载它的 `ClassLoader` 实例 + 全限定类名”**共同决定。双亲委派避免同一个类被多个子加载器重复加载，减少 `ClassA cannot be cast to ClassA` 之类的类型冲突。

### 打破双亲委派的典型场景与类卸载条件

如果只是拓展 `.class` 字节码的读取来源（例如从加密文件、数据库或网络加载），只需重写 `findClass()` 即可保留双亲委派。只有在高层类加载器需要调用应用层实现，或容器必须隔离不同版本依赖时，才会借助上下文类加载器或重写 `loadClass()` 改变默认委派顺序：

1. **SPI 服务发现（以 JDBC 为例）**：`java.sql.Driver` 和 `DriverManager` 位于平台模块（由 `PlatformClassLoader` 加载），而具体的数据库驱动实现（如 `com.mysql.cj.jdbc.Driver`）位于应用类路径（由 `AppClassLoader` 加载）。父加载器无法按双亲委派向下加载子类，因此 `java.util.ServiceLoader` 通过**线程上下文类加载器（TCCL，`Thread.currentThread().getContextClassLoader()`）**反向委托 `AppClassLoader` 加载并实例化厂商驱动。
2. **Tomcat Web 容器的多应用隔离**：同一 Tomcat 进程中可能同时部署两个依赖不同版本 Spring 或 Guava 的 WAR 应用。Tomcat 为每个应用分配独立的 `WebAppClassLoader`：先委派 `Bootstrap` 和 `Platform` 加载 JDK 核心类，再优先从当前应用自身的 `/WEB-INF/classes` 与 `/WEB-INF/lib` 加载，找不到才委派给共享父加载器，兼顾版本隔离与基础类安全。
3. **插件化与热部署（OSGi、Arthas、规则引擎）**：为每次发布或每个插件创建独立 `ClassLoader`，升级时丢弃旧加载器引用，交由垃圾收集器清理旧类元数据。

已加载的类要从元空间完成**卸载（Class Unloading）**，必须同时满足三个条件：该类的所有实例对象均已被回收；加载该类的 `ClassLoader` 实例本身已被回收；该类对应的 `java.lang.Class` 对象没有任何外部强引用。热加载场景常见的元空间泄漏源，是全局缓存框架、静态 `Map` 或 `ThreadLocal` 仍隐式持有插件类的实例或反射元数据（反射缓存相关实践见 [反射、动态代理与注解](../02-core-libraries/07-reflection-and-annotations.md)）。

下面的程序输出 JDK 21 的内置类加载器层级，并通过仅对目标类打破双亲委派的 `IsolatedClassLoader` 验证“同一份字节码由不同类加载器加载后互不等价”：

```java title="ClassLoaderDelegationDemo.java"
import java.io.IOException;
import java.io.InputStream;
import java.sql.Driver;

public class ClassLoaderDelegationDemo {
    public static class Payload {
        public String label() {
            return "loaded by " + getClass().getClassLoader().getName();
        }
    }

    static class IsolatedClassLoader extends ClassLoader {
        private final String targetName;

        IsolatedClassLoader(String name, String targetName) {
            super(name, getSystemClassLoader());
            this.targetName = targetName;
        }

        @Override
        protected Class<?> loadClass(String name, boolean resolve) throws ClassNotFoundException {
            // 仅对目标类打破双亲委派，核心类库仍交由父加载器保证安全
            if (name.equals(targetName)) {
                Class<?> loaded = findLoadedClass(name);
                if (loaded == null) {
                    loaded = findClass(name);
                }
                if (resolve) {
                    resolveClass(loaded);
                }
                return loaded;
            }
            return super.loadClass(name, resolve);
        }

        @Override
        protected Class<?> findClass(String name) throws ClassNotFoundException {
            String resource = name.replace('.', '/') + ".class";
            try (InputStream in = getParent().getResourceAsStream(resource)) {
                if (in == null) {
                    throw new ClassNotFoundException(name);
                }
                byte[] bytes = in.readAllBytes();
                return defineClass(name, bytes, 0, bytes.length);
            } catch (IOException e) {
                throw new ClassNotFoundException(name, e);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        System.out.println("String loader   : " + String.class.getClassLoader());
        System.out.println("Driver loader   : " + Driver.class.getClassLoader().getName());
        System.out.println("App class loader: " + ClassLoaderDelegationDemo.class.getClassLoader().getName());
        System.out.println("Current TCCL    : " + Thread.currentThread().getContextClassLoader().getName());

        String payloadName = Payload.class.getName();
        IsolatedClassLoader isolated = new IsolatedClassLoader("plugin-loader", payloadName);
        Class<?> isolatedClass = isolated.loadClass(payloadName);
        Object isolatedObj = isolatedClass.getDeclaredConstructor().newInstance();

        System.out.println("default == isolated : " + (Payload.class == isolatedClass));
        System.out.println("instanceof Payload  : " + (isolatedObj instanceof Payload));
        System.out.println("isolated label()    : " + isolatedClass.getMethod("label").invoke(isolatedObj));
    }
}
```

输出：

```text
String loader   : null
Driver loader   : platform
App class loader: app
Current TCCL    : app
default == isolated : false
instanceof Payload  : false
isolated label()    : loaded by plugin-loader
```

## 使用 `javap` 阅读字节码

`javac` 将 Java 源码编译为平台无关的 `.class` 字节码，供解释器与 JIT 编译器执行。通过 JDK 自带的反汇编工具 `javap`，可以直接观察字符串拼接、`synchronized`、自动装箱、Lambda 与异常处理在字节码层的真实展开。常用选项包括：

- `javap -c ClassName.class`：反汇编非私有方法的字节码指令；
- `javap -c -p ClassName.class`：同时包含 `private` 字段与方法；
- `javap -v ClassName.class`：输出完整类元数据，包括常量池（Constant Pool）、局部变量表大小（`locals`）、操作数栈深度（`stack`）、异常表与行号表。

### 常见字节码指令分类

| 指令类别 | 常见指令 | 语义说明 |
| :--- | :--- | :--- |
| 局部变量读写 | `aload_0`、`iload_1`、`astore_1`、`istore_2` | 在局部变量表与操作数栈之间搬运引用（`a`）或整型（`i`）；实例方法的 slot `0` 固定为 `this` |
| 常量压栈 | `iconst_1`、`bipush`、`ldc` | 将小整数或常量池中的常量压入操作数栈顶 |
| 算术运算 | `iadd`、`isub`、`imul`、`iinc` | 弹出栈顶两个操作数运算并压回结果（`iinc` 直接原地自增局部变量） |
| 对象与字段 | `new`、`dup`、`getfield`、`putfield` | 分配对象内存、复制栈顶引用（供 `<init>` 消费同时保留引用）、读写实例字段 |
| 方法调用 | `invokespecial`、`invokevirtual`、`invokestatic`、`invokeinterface`、`invokedynamic` | 分别对应构造器/私有/父类方法、虚方法、静态方法、接口方法、动态引导调用（Lambda 与 JDK 9+ 字符串拼接） |
| 同步与异常 | `monitorenter`、`monitorexit`、`athrow` | 进入与退出对象监视器锁；抛出异常对象 |

### 字节码反汇编实例解读

下面的示例类包含构造器、整型加法、字符串拼接和 `synchronized` 代码块：

```java title="BytecodeSample.java"
public class BytecodeSample {
    private int counter;
    private final Object lock = new Object();

    public int add(int a, int b) {
        return a + b;
    }

    public String formatTag(String name) {
        return "tag:" + name + ":" + counter;
    }

    public void increment() {
        synchronized (lock) {
            counter++;
        }
    }
}
```

编译并执行反汇编：

```sh
javac --release 21 BytecodeSample.java
javap -c -p BytecodeSample.class
```

输出：

```text
Compiled from "BytecodeSample.java"
public class BytecodeSample {
  private int counter;

  private final java.lang.Object lock;

  public BytecodeSample();
    Code:
       0: aload_0
       1: invokespecial #1                  // Method java/lang/Object."<init>":()V
       4: aload_0
       5: new           #2                  // class java/lang/Object
       8: dup
       9: invokespecial #1                  // Method java/lang/Object."<init>":()V
      12: putfield      #7                  // Field lock:Ljava/lang/Object;
      15: return

  public int add(int, int);
    Code:
       0: iload_1
       1: iload_2
       2: iadd
       3: ireturn

  public java.lang.String formatTag(java.lang.String);
    Code:
       0: aload_1
       1: aload_0
       2: getfield      #13                 // Field counter:I
       5: invokedynamic #17,  0             // InvokeDynamic #0:makeConcatWithConstants:(Ljava/lang/String;I)Ljava/lang/String;
      10: areturn

  public void increment();
    Code:
       0: aload_0
       1: getfield      #7                  // Field lock:Ljava/lang/Object;
       4: dup
       5: astore_1
       6: monitorenter
       7: aload_0
       8: dup
       9: getfield      #13                 // Field counter:I
      12: iconst_1
      13: iadd
      14: putfield      #13                 // Field counter:I
      17: aload_1
      18: monitorexit
      19: goto          27
      22: astore_2
      23: aload_1
      24: monitorexit
      25: aload_2
      26: athrow
      27: return
    Exception table:
       from    to  target type
           7    19    22   any
          22    25    22   any
}
```

对照源码与反汇编指令，可以看到四处具体的底层实现：

1. **对象初始化三步指令**：构造器偏移 `5`～`9` 处先用 `new` 分配内存，再执行 `dup` 复制栈顶引用；随后 `invokespecial` 消费其中一份引用调用 `Object.<init>`，剩余一份交由 `putfield` 赋给 `this.lock`。
2. **基于操作数栈的求值**：`add(int a, int b)` 中 slot `0` 存放 `this`，参数 `a`、`b` 依次位于 slot `1`、`2`；`iload_1` 和 `iload_2` 将两数压栈，`iadd` 弹出相加并压回结果，`ireturn` 返回栈顶值。
3. **JDK 9+ 字符串拼接机制**：`formatTag` 没有像 JDK 8 那样生成 `new StringBuilder` 与连续 `append` 指令，而是编译为单条 `invokedynamic` 调用 `StringConcatFactory.makeConcatWithConstants`，运行期直接按实际长度预分配底层字节数组。
4. **`synchronized` 的异常兜底释放与自增拆分**：`increment()` 编译出两个 `monitorexit`（偏移 `18` 为正常路径，偏移 `24` 由异常表拦截偏移 `7`～`19` 内的任意异常并解锁后经 `athrow` 重抛），保证异常退出时也能释放监视器。此外，`counter++` 在字节码层被拆分为 `getfield → iconst_1 → iadd → putfield` 四条指令，这也直观说明了为何无同步保护的 `counter++` 不具备原子性（内存模型与同步语义详见 [线程模型与 JMM](01-threads-and-jmm.md)）。

关于堆中对象的可达性判定、垃圾收集器工作机制与堆外内存排查，见 [垃圾回收与性能诊断](06-gc-and-jvm-tuning.md)。

## 习题

??? question "习题 1：64 位 HotSpot 对象内存大小计算与压缩指针边界"

    在 64 位 HotSpot JVM（JDK 21，默认开启 `-XX:+UseCompressedOops` 与 `-XX:+UseCompressedClassPointers`，默认 8 字节对齐）下，定义如下类：

    ```java
    class OrderRecord {
        private boolean paid;
        private long orderId;
        private int amount;
        private String currency;
    }
    ```

    1. 逐项列出 `OrderRecord` 单个实例在 Java 堆中的字节分布（Mark Word、Klass Pointer、实例字段重排与对齐填充），计算总占用字节数。
    2. 如果将启动参数改为 `-Xmx32g`，该对象总大小会变成多少字节？为什么配置大堆时常选用 `-Xmx30g` 或 `-Xmx31g` 而非刚好 `32g`？

    ??? note "参考解答"

        1. 默认开启压缩指针（堆小于 32 GiB）时的内存布局：
           - Mark Word：`8` 字节；
           - Klass Pointer（压缩）：`4` 字节（对象头共 `12` 字节）；
           - 实例字段重排：
             - `int amount`（`4` 字节）优先回填到 `12` 字节对象头后的 `4` 字节空隙，凑齐 `16` 字节边界，使后续 8 字节的 `long` 自然对齐；
             - `long orderId`：`8` 字节（偏移 `16`～`23`）；
             - `boolean paid`：`1` 字节（偏移 `24`），紧跟 `3` 字节内部填充至 `28`（满足 4 字节引用对齐）；
             - `String currency` 压缩引用：`4` 字节（偏移 `28`～`31`）；
           - 合计：`12 + 4 + 8 + 1 + 3 + 4 = 32` 字节，已是 8 字节整数倍，末尾无需额外填充（此处仅计算 `OrderRecord` 自身浅层大小，不含 `currency` 指向的 `String` 实例）。
        2. 设置 `-Xmx32g` 时的变化：
           - 触及 `32 GiB` 上限后，Compressed Oops 自动失效，`Klass Pointer` 与每个对象引用均恢复为 `8` 字节；
           - 对象头：`8 + 8 = 16` 字节；
           - `long orderId`：`8` 字节；
           - `String currency` 非压缩引用：`8` 字节；
           - `int amount`：`4` 字节；
           - `boolean paid`：`1` 字节；
           - 尾部对齐填充：`3` 字节（补齐至 8 的倍数）；
           - 总大小增加到 **`40` 字节**（增幅 25%）。把堆刚好定在 `32 GiB` 会让所有引用和类指针整体膨胀，反而减少可容纳的对象数；因此通常设为 `30g`～`31g` 以保留压缩指针，或直接跨到 `48g` 以上。

??? question "习题 2：类加载准备阶段与 `<clinit>` 初始化顺序"

    阅读以下程序，写出 `main` 方法的输出结果，并按“准备阶段 → 初始化阶段（`<clinit>`）”的顺序逐行解释原因：

    ```java title="Exercise2ClinitTrapDemo.java"
    public class Exercise2ClinitTrapDemo {
        static class Counter {
            static final Counter INSTANCE = new Counter();
            static int a;
            static int b = 0;

            private Counter() {
                a++;
                b++;
            }
        }

        public static void main(String[] args) {
            System.out.println("a=" + Counter.a + ", b=" + Counter.b);
        }
    }
    ```

    ??? note "参考解答"

        输出：

        ```text
        a=1, b=0
        ```

        原因按两个阶段展开：

        1. **准备阶段（Preparation）**：JVM 为 `Counter` 的全部 `static` 字段分配空间并赋初始零值：`INSTANCE = null`、`a = 0`、`b = 0`（`INSTANCE` 虽然带有 `final`，但其值来自运行期 `new Counter()`，不是编译期常量，因此准备阶段仍为 `null`）。
        2. **初始化阶段（`<clinit>` 按声明顺序自上而下执行）**：
           - 先执行 `INSTANCE = new Counter()`，构造器内依次执行 `a++` 和 `b++`，此时 `a == 1`、`b == 1`；
           - 接着处理 `static int a;`：因为没有显式赋值，`<clinit>` 不生成赋值指令，`a` 保持 `1`；
           - 最后执行 `static int b = 0;`：由于存在显式赋值 `= 0`，`<clinit>` 执行 `putstatic` 将 `b` 覆盖回 `0`。
        3. 若把 `INSTANCE` 移到 `a` 与 `b` 声明之后，两者最终值都会是 `1`。编写静态单例类时，应将单例字段放在构造器依赖的其他静态字段之后。

??? question "习题 3：自定义类加载器与元空间类卸载条件"

    某规则引擎平台支持在不停机的情况下热加载租户上传的策略类（`.class` 字节码），研发人员准备实现自定义 `RuleClassLoader`：

    1. 若希望策略类沿用 JDK 与宿主框架的双亲委派，仅改为从数据库读取策略字节码，应该重写 `ClassLoader` 的 `findClass()` 还是 `loadClass()`？什么情况下才需要重写 `loadClass()`？
    2. 某租户先后上传了同一全限定名 `com.tenant.PriceRule` 的 v1 和 v2 版本，分别由 `loaderV1` 和 `loaderV2` 加载。为什么宿主代码不能将 `loaderV2` 创建的实例强转为 `loaderV1` 加载的 `PriceRule` 类型？宿主应如何安全调用这两个版本？
    3. 平台运行一周后抛出 `OutOfMemoryError: Metaspace`，请列出卸载旧版本策略类必须同时满足的三个条件，并给出常见泄漏原因。

    ??? note "参考解答"

        1. 只应重写 `findClass()`。`ClassLoader.loadClass()` 已经封装了“查询已加载缓存 → 委派父加载器 → 调用 `findClass()`”的完整流程，重写 `findClass()` 既能接入自定义字节码存储，又能保持双亲委派。只有在必须实现“子类优先隔离加载”（如 Web 容器多应用隔离，或插件依赖与宿主不同版本的同名三方库）时，才应谨慎重写 `loadClass()`，且仍需保证 `java.*` 等核心包优先委派给启动与平台类加载器。
        2. JVM 以 `(ClassLoader 实例, 全限定类名)` 作为类的唯一标识，`loaderV1` 与 `loaderV2` 加载的 `PriceRule` 属于两个互不兼容的类型，直接强转会抛出 `ClassCastException`。应在**父加载器（宿主应用类加载器）**中定义公共接口（如 `com.platform.Rule`），让各版本策略类实现该接口；由于父加载器共享接口类型，宿主代码可将不同加载器创建的实例统一转为 `Rule` 调用。
        3. 类卸载必须同时满足三个条件：
           - 该类创建的所有实例对象都已被垃圾收集器回收；
           - 加载该类的 `RuleClassLoader` 实例本身已不可达并被回收；
           - 该类对应的 `java.lang.Class` 对象没有任何外部强引用。

           常见泄漏原因包括：宿主静态 `Map` 缓存了旧策略实例或旧 `Class`/`Method` 反射对象、未终止的后台任务或线程池继续引用旧类实例，或 `ThreadLocal` 残留了旧策略类对象，导致 `RuleClassLoader` 无法被回收，旧类元数据持续堆积在 Metaspace 中。

## 参考资料

- [Java Virtual Machine Specification, Java SE 21 Edition: Chapter 2 (Run-Time Data Areas)](https://docs.oracle.com/javase/specs/jvms/se21/html/jvms-2.html#jvms-2.5)
- [Java Virtual Machine Specification, Java SE 21 Edition: Chapter 5 (Loading, Linking, and Initializing)](https://docs.oracle.com/javase/specs/jvms/se21/html/jvms-5.html)
- [JDK 21 API: `java.lang.ClassLoader`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/ClassLoader.html)
- [JDK 21 API: `java.util.ServiceLoader`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/ServiceLoader.html)
- [Oracle JDK 21 Tools Reference: `javap`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/javap.html)
- [JEP 374: Deprecate and Disable Biased Locking](https://openjdk.org/jeps/374)
