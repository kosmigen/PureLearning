# JVM 内存与类加载机制

类的静态代码块里有一行打印语句。访问 `Config.PORT` 时，控制台却没有任何输出。把 `static final int PORT = 8080;` 改成 `static final int PORT = readPort();`，打印语句又出现了。

第一种写法里的 `PORT` 是编译期常量，调用方的字节码里可能已经有了 8080。后一种要等方法返回才知道值，读取这个字段会触发声明它的类初始化。

## JVM 运行时数据区

一次查询进来，服务线程把方法参数和局部变量放在自己的栈帧里。参数如果是对象引用，别的线程也可能握着指向同一对象的引用。栈帧属于各自的线程，对象却可能被多个线程访问。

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

### 各区域职责与异常边界

| 内存区域 | 线程归属 | 核心存储内容 | 关键 JVM 参数 | 常见异常 |
| :--- | :--- | :--- | :--- | :--- |
| 程序计数器（PC Register） | 线程私有 | 当前线程正在执行的字节码指令行号（执行本地方法时为 `undefined`） | 无 | **唯一不会抛出 OOM 的区域** |
| Java 虚拟机栈（JVM Stack） | 线程私有 | 每次方法调用压入一个**栈帧**，包含局部变量表、操作数栈、动态链接、方法返回地址 | `-Xss`（默认约 `1 MiB`） | `StackOverflowError`、`OutOfMemoryError` |
| 本地方法栈（Native Method Stack） | 线程私有 | 为 `native` 方法执行提供栈空间；HotSpot 将其与虚拟机栈合二为一 | `-Xss` | `StackOverflowError`、`OutOfMemoryError` |
| Java 堆（Heap） | 线程共享 | 几乎所有对象实例、数组、TLAB 分配缓冲、字符串常量池（JDK 7 起迁入堆） | `-Xms`、`-Xmx` | `OutOfMemoryError: Java heap space` |
| 元空间（Metaspace） | 线程共享（本地内存） | HotSpot JDK 8+ 对规范中**方法区**的实现，存放类结构元数据（`Klass`）、方法字节码、运行时常量池与静态变量元信息 | `-XX:MetaspaceSize`、`-XX:MaxMetaspaceSize` | `OutOfMemoryError: Metaspace` |
| 直接内存（Direct Memory） | 进程共享（本地内存） | NIO `ByteBuffer.allocateDirect()` 分配的堆外字节缓冲，减少 Java 堆与内核间拷贝 | `-XX:MaxDirectMemorySize`（默认近似 `-Xmx`） | `OutOfMemoryError: Direct buffer memory` |

几个容易混淆的历史演进边界。

- 从 JDK 8 起，HotSpot 把原来永久代中的类元数据移到本地内存的元空间。检查类加载器是否能释放时，除了堆占用，还要看已加载的类数量和元空间使用量。
- **字符串常量池与静态变量位置**：自 JDK 7 起，字符串常量池（StringTable）和类的静态变量（存储在对应的 `java.lang.Class` 实例中）均位于 **Java 堆**中，受正常垃圾回收管理（字符串不可变性与驻留细节见 [字符串与文本处理](../01-language-basics/03-strings-and-text.md)）。
- **虚拟线程栈位置**：平台线程的调用栈位于堆外原生虚拟机栈，而 JDK 21 虚拟线程的调用栈帧以 Continuation 对象的形式存放在 **Java 堆**中（详见 [虚拟线程与结构化并发](04-virtual-threads.md)）。

通过 `java.lang.management` API 可在运行期直接观测堆、元空间与直接内存池的分配状态。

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

使用 `java -Xms64m -Xmx256m -XX:MaxMetaspaceSize=128m RuntimeMemoryObserveDemo` 运行的典型输出（堆与元空间已用值随运行环境略有差异）。

```text
Heap used / max      : 2.03 MiB / 256.00 MiB
Metaspace used / max : 0.76 MiB / 128.00 MiB
Direct pool          : count=1, used=4.00 MiB
intern == literal    : true
```

## 对象创建与 HotSpot 内存布局

### 对象创建的 5 个步骤

当字节码执行 `new` 指令时，HotSpot 依次完成以下工作。

1. **类加载检查**：在运行时常量池中定位该类的符号引用，检查对应的类是否已完成加载、解析和初始化。若未完成则先触发类加载流程。
2. **堆内存分配**：对象所需内存大小在类加载完成后即完全确定。根据垃圾收集器是否带空间整理功能，分配方式分为**指针碰撞（Bump the Pointer，内存规整时仅移动空闲指针）**和**空闲列表（Free List，内存碎片化时查表分配）**。为避免多线程并发申请内存的锁竞争，HotSpot 为每个线程在 Eden 区预先划出一小块私有区域——**TLAB（Thread Local Allocation Buffer，默认开启 `-XX:+UseTLAB`）**。对象优先在本地 TLAB 无锁指针碰撞分配，仅当 TLAB 用尽申请新块时才通过 CAS 同步。
3. **内存零值初始化**：将分配到的实例字段空间全部清零（不包括对象头），保证 Java 实例字段即使未显式赋初值也具备确定的默认零值（`0`、`false`、`null`）。
4. **设置对象头**：写入对象头信息，包括指向元空间类元数据的 `Klass` 指针、GC 分代年龄与锁状态标志。
5. **执行 `<init>` 构造器**：按父类到子类顺序执行实例字段显式初始化、实例代码块与构造方法体，随后将引用压回操作数栈（详见 [面向对象、类与 Record](../01-language-basics/04-oop-classes-and-objects.md)）。

> JIT 逃逸分析优化：如果即时编译器（C2）经由逃逸分析证明某个对象绝不会逃逸出当前方法或当前线程，HotSpot 可能会执行**标量替换（Scalar Replacement）**，直接把对象的成员变量拆解为局部变量存放在栈帧或寄存器中，根本不在堆上分配该对象。

### 64 位 HotSpot 对象内存布局

在 64 位 HotSpot JVM 中，一个普通对象在堆内存中由三部分连续排列。

1. **对象头（Object Header）**：
   - **Mark Word（8 字节）**：动态复用的状态位字，用于存放对象自身的运行时元数据（身份哈希码、GC 分代年龄、锁标志位或指向锁记录/重量级监视器的指针）。
   - **Klass Pointer（类型指针）**：指向元空间中该对象所属类的 `Klass` 元数据。开启压缩类指针（`-XX:+UseCompressedClassPointers`，默认开启）时占 **4 字节**，关闭时占 **8 字节**。
   - **数组长度（Array Length，仅数组对象存在）**：额外占用 **4 字节**（`int`），这也是 Java 数组长度上限在 `Integer.MAX_VALUE` 量级的直接原因。
2. **实例数据（Instance Data）**：存放对象各字段的实际值（包含从父类继承的字段）。HotSpot 默认按字段宽度从大到小重排（`long`/`double` 8B → `int`/`float` 4B → `short`/`char` 2B → `byte`/`boolean` 1B → 对象引用 `reference`），并将窄字段回填到前面产生的空隙中以减少内部对齐浪费。
3. **对齐填充（Padding）**：HotSpot 自动内存管理系统要求任意对象的起始地址与总大小必须是 **8 字节的整数倍**（由 `-XX:ObjectAlignmentInBytes` 控制，默认 `8`）。若对象头加实例数据总字节数不是 8 的倍数，尾部补齐空字节。

### 64 位 Mark Word 状态位分布

为在有限的 64 bit 中承载多种运行时状态，Mark Word 根据最低 2～3 位锁标志动态改变其余比特的含义（JDK 15 起 JEP 374 已废弃并默认禁用偏向锁，JDK 21 默认仅使用无锁、轻量级锁与重量级锁状态）。

| 对象状态 | 高位字段内容（共 61～62 bit） | 锁标志位（低 2 bit） |
| :--- | :--- | :--- |
| 无锁（Normal） | 未使用 `25 bit` + 身份哈希码 `31 bit`（首次调用 `identityHashCode` 时惰性写入） + 未使用 `1 bit` + GC 分代年龄 `4 bit` + 偏向位 `0` (`1 bit`) | `01` |
| 轻量级锁定（Lightweight Locked） | 指向当前线程栈中锁记录（Lock Record）的指针（`62 bit`） | `00` |
| 重量级锁定（Heavyweight Locked） | 指向堆外互斥量 `ObjectMonitor` 的指针（`62 bit`） | `10` |
| GC 标记（Marked for GC） | 垃圾回收器内部标记使用（`62 bit`） | `11` |

GC 分代年龄占用 `4 bit`，最大值为 `2^4 - 1 = 15`，因此 `-XX:MaxTenuringThreshold` 的最大合法值同样是 `15`。

### 压缩指针（Compressed Oops）与 `32 GiB` 堆边界

在 64 位平台上，原生对象引用（Ordinary Object Pointer，简称 OOP）占 8 字节，会显著增大堆占用并降低 CPU L1/L2 缓存利用率。HotSpot 默认开启 **`-XX:+UseCompressedOops`**（以及 `-XX:+UseCompressedClassPointers`），其原理巧妙利用了“对象按 8 字节对齐”的前提。

- 所有对象地址的低 3 位恒为 `000`；
- JVM 将 64 位真实地址右移 3 位，压缩为 32 位偏移量存储（每个对象引用仅占 **4 字节**），读取时再左移 3 位加基址还原；
- 32 位压缩指针可寻址的最大堆空间为：

$$
2^{32} \times 8\text{ bytes} = 32\text{ GiB}
$$

当 `-Xmx` 达到或超过 `32 GiB` 时，Compressed Oops 自动失效，所有对象引用和 Klass 指针立即膨胀回 `8 字节`，堆内存利用率可能下降 15%～25%。工程上配置大堆时，常见做法是把 `-Xmx` 设在 **`30g`～`31g`** 以继续享受压缩指针红利。若业务确实需要更大堆，则建议直接跨过 `48g` 以上，避免落在 `32g`～`40g` 之间“多花内存却装不下更多对象”的尴尬区间。

## 类加载的 5 个阶段与初始化时机

一个类型从 `.class` 字节码进入 JVM 内存到卸载出内存，其生命周期中的加载与链接初始化包含 5 个核心阶段：**加载（Loading）→ 验证（Verification）→ 准备（Preparation）→ 解析（Resolution）→ 初始化（Initialization）**（其中验证、准备、解析统称为**链接 Linking**）。

```mermaid
flowchart LR
    LOAD["1. 加载 (Loading): 读取字节流生成 Class 对象"] --> VER["2. 验证 (Verification): 校验魔数/字节码/符号安全"]
    VER --> PREP["3. 准备 (Preparation): static 字段分配空间并赋零值"]
    PREP --> RES["4. 解析 (Resolution): 符号引用转为直接引用"]
    RES --> INIT["5. 初始化 (Initialization): 执行 clinit 静态赋值与静态块"]
```

### 准备阶段与初始化阶段的关键区别

- **加载**：通过类的全限定名获取二进制字节流（来源可以是本地 `.class`、JAR 包、网络、动态代理生成字节码等），在元空间生成运行时数据结构，并在堆中创建对应的 `java.lang.Class` 对象作为访问入口。
- **验证**：验证文件格式（`0xCAFEBABE` 魔数、版本号）、元数据继承合法性、字节码指令类型安全与符号引用访问权限。
- **准备**：为类变量（`static` 字段，不含实例字段）分配空间并设置**初始零值**。例如 `public static int count = 123;` 在准备阶段结束后 `count` 的值是 **`0`** 而非 `123`。唯一的例外是同时被 `static final` 修饰的**编译期常量**（基本类型或字符串字面量，字节码中带有 `ConstantValue` 属性），它们在准备阶段就会直接赋予目标常量值。
- **解析**：将常量池内的符号引用（类、字段、方法名描述符）替换为直接引用（内存偏移量或直接指针）。解析并非必须在初始化之前全部完成，支持按需延迟解析（支持 `invokedynamic` 等动态派发）。
- **初始化**：执行编译器自动收集生成的类构造器 `<clinit>()` 方法。`<clinit>()` 按源码出现顺序合并所有 `static` 字段的显式赋值语句与 `static { ... }` 静态代码块。JVM 保证在多线程环境下同一个类的 `<clinit>()` 具备同步互斥语义且只会执行一次，并保证父类 `<clinit>()` 先于子类执行。

### 主动引用与被动引用

JVM 规范严格规定只有对类进行**主动引用**时才会触发初始化（`new` 实例化、读写非常量 `static` 字段、调用 `static` 方法、`Class.forName(...)` 反射调用、初始化子类时先初始化父类、主类入口、接口存在 `default` 方法且实现类初始化）。以下三类常见的**被动引用不会触发目标类初始化**。

1. 通过子类访问父类声明的 `static` 字段，只初始化父类，不初始化子类；
2. 创建某类型的数组（如 `Child[] arr = new Child[2]`），触发的是 JVM 动态生成的数组类 `[L...Child;`，不初始化元素类 `Child`；
3. 引用 `static final` 编译期常量，常量在编译阶段已被内联折叠进调用方的常量池中。而依赖运行期表达式赋值的 `static final`（如 `String.valueOf(21)`）不属于编译期常量，访问时会触发类初始化。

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

**输出**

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

## 类加载器何时把请求交给父加载器

### JDK 9+ 三层内置类加载器与双亲委派

自 JDK 9 引入模块系统（JPMS）以来，JDK 8 中依赖 `jre/lib/ext` 目录的 `ExtClassLoader` 已被移除并替换为 **`PlatformClassLoader`**，三层内置类加载器也不再继承 `URLClassLoader`。

- **启动类加载器（Bootstrap ClassLoader）**：由 C++ 实现（位于 JVM 内部），负责加载 `java.base` 等核心 JDK 模块。在 Java 代码中调用 `String.class.getClassLoader()` 返回 `null`。
- **平台类加载器（Platform ClassLoader）**：负责加载 `java.sql`、`java.xml` 等平台扩展模块，`getName()` 返回 `"platform"`。
- **应用类加载器（Application / System ClassLoader）**：负责加载应用程序 `-cp` 类路径与模块路径下的用户代码与三方依赖，`getName()` 返回 `"app"`。
- **自定义类加载器**：继承 `java.lang.ClassLoader`，默认父加载器为应用类加载器。

**双亲委派模型（Parent Delegation Model）**要求：除启动类加载器外，每个类加载器收到类加载请求时，首先检查该类是否已加载，若未加载则**不自己直接加载，而是先把请求委派给父类加载器**，逐层向上直到启动类加载器。只有当父类加载器反馈自己无法在职责范围内找到该类时，子加载器才尝试调用自身的 `findClass()` 加载。

```mermaid
flowchart BT
    CUSTOM["自定义 ClassLoader"] -->|"1. 向上委派"| APP["AppClassLoader (classpath)"]
    APP -->|"2. 向上委派"| PLAT["PlatformClassLoader (平台模块)"]
    PLAT -->|"3. 向上委派"| BOOT["BootstrapClassLoader (核心模块)"]
    BOOT -.->|"4. 找不到则回退"| PLAT
    PLAT -.->|"5. 找不到则回退"| APP
    APP -.->|"6. 找不到则回退"| CUSTOM
```

双亲委派带来两项核心保障。

1. **沙箱安全**：即使用户在自己的项目里伪造一个 `java.lang.String`，加载请求最终也会委派到启动类加载器，始终返回 JDK 官方的 `String`，核心类库不会被篡改替换。
2. **类唯一性**：在 JVM 中，一个类的唯一身份由**“加载它的 `ClassLoader` 实例 + 类的全限定名”**共同决定。双亲委派避免了同一个类被不同子加载器各自重复加载，进而防止出现 `ClassA cannot be cast to ClassA` 之类的类型不兼容错误。

### 典型打破双亲委派的工程场景

若仅希望拓展类字节码的来源（如从加密文件或网络读取），只需重写 `findClass()`，无需破坏双亲委派。只有在父加载器需要回调子类、或容器必须做版本隔离时，才会重写 `loadClass()` 或借助上下文类加载器打破委派。

1. **SPI 服务发现（以 JDBC 为例）**：`java.sql.Driver` 与 `DriverManager` 位于平台模块（由 `PlatformClassLoader` 加载），而具体的数据库驱动实现（如 `com.mysql.cj.jdbc.Driver`）位于应用 classpath（只能由 `AppClassLoader` 加载）。高层类加载器无法按双亲委派向下看到子加载器的类，因此 `java.util.ServiceLoader` 使用**线程上下文类加载器（TCCL，`Thread.currentThread().getContextClassLoader()`）**，让高层代码反向委托 `AppClassLoader` 加载并实例化厂商驱动。
2. **Tomcat Web 容器多应用隔离**：同一台 Tomcat 进程内可能同时部署两个 WAR 应用，分别依赖 Spring 5 与 Spring 6 或不同版本的 Guava。Tomcat 为每个 Web 应用分配独立的 `WebAppClassLoader`：加载类时先委派 `Bootstrap`/`Platform` 加载 JDK 核心类防止篡改，随后**优先尝试从当前应用自身的 `/WEB-INF/classes` 与 `/WEB-INF/lib` 加载**，找不到再委派父加载器（共享库），从而兼顾应用隔离、公共库共享与核心类安全。
3. **插件化与热部署（OSGi、Arthas、规则引擎）**：为每次发布或每个插件创建独立 `ClassLoader`，卸载旧版本时丢弃该类加载器引用，配合 GC 回收元空间中的旧类元数据。

一个已加载的类能够从元空间**卸载（Class Unloading）**需要同时满足三个条件：该类的所有实例均已被 GC 回收。加载该类的 `ClassLoader` 实例本身已被 GC 回收。该类对应的 `java.lang.Class` 对象没有任何外部强引用（常见泄漏源是缓存框架或 `ThreadLocal` 隐式持有插件类的引用，反射缓存场景参见 [反射、动态代理与注解](../02-core-libraries/07-reflection-and-annotations.md)）。

下面的程序打印 JDK 21 的类加载器层级，并构造一个针对单个类打破双亲委派的 `IsolatedClassLoader`，验证“同名字节码由不同类加载器加载后互不等价”。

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

**输出**

```text
String loader   : null
Driver loader   : platform
App class loader: app
Current TCCL    : app
default == isolated : false
instanceof Payload  : false
isolated label()    : loaded by plugin-loader
```

## `javap` 字节码阅读入门

Java 编译器 `javac` 将源码编译为与硬件平台无关的 `.class` 字节码，JVM 的解释器与 JIT 编译器以此为执行基础。使用 JDK 自带的反汇编工具 `javap` 阅读字节码，能够直接看清字符串拼接、`synchronized`、自动装箱、Lambda、异常处理等语法糖的真实底层实现。

常用参数。

- `javap -c ClassName.class`：反汇编非私有方法的字节码指令；
- `javap -c -p ClassName.class`：包含 `private` 字段与方法；
- `javap -v ClassName.class`：输出完整元数据，包括常量池（Constant Pool）、局部变量表大小（`locals`）、操作数栈最大深度（`stack`）、异常表与行号表。

### 高频字节码指令速查

| 指令类别 | 常见指令 | 含义说明 |
| :--- | :--- | :--- |
| 局部变量读写 | `aload_0`、`iload_1`、`astore_1`、`istore_2` | 在局部变量表与操作数栈之间搬运引用（`a`）或整型（`i`）；实例方法的 slot `0` 固定为 `this` |
| 常量压栈 | `iconst_1`、`bipush`、`ldc` | 将小整数或常量池中的常量压入操作数栈顶 |
| 算术运算 | `iadd`、`isub`、`imul`、`iinc` | 弹出栈顶两个操作数计算后把结果压回栈顶（`iinc` 直接原地自增局部变量） |
| 对象与字段 | `new`、`dup`、`getfield`、`putfield` | 分配对象内存、复制栈顶引用（供 `<init>` 消费同时保留引用）、读写实例字段 |
| 方法调用 | `invokespecial`、`invokevirtual`、`invokestatic`、`invokeinterface`、`invokedynamic` | 分别对应构造器/私有/父类方法、普通虚方法、静态方法、接口方法、动态引导调用（Lambda 与 JDK 9+ 字符串拼接） |
| 同步与异常 | `monitorenter`、`monitorexit`、`athrow` | 进入与退出对象监视器锁；抛出异常对象 |

### 实战示例与反汇编解读

编写包含构造器、整型加法、字符串拼接和 `synchronized` 块的精简示例类。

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

执行 `javac BytecodeSample.java && javap -c -p BytecodeSample.class` 的真实输出。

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

从这段真实字节码可以直接读出四个关键底层机制。

1. **对象初始化三连指令**：构造器偏移 `5`～`9` 处先 `new` 分配内存，再 `dup` 复制栈顶对象引用，随后 `invokespecial` 消费一份引用执行 `Object.<init>`，剩余一份引用则交给 `putfield` 赋值给 `this.lock`。
2. **基于栈的求值模型**：`add(int a, int b)` 中 slot `0` 是 `this`，因此参数 `a`、`b` 分别位于 slot `1`、`2`；`iload_1`、`iload_2` 依次压入操作数栈，`iadd` 弹出相加并压回结果，`ireturn` 返回栈顶整数。
3. **JDK 9+ 字符串拼接优化**：`formatTag` 不再像 JDK 8 那样在字节码里生成 `new StringBuilder` 与一连串 `append`，而是编译为单条 `invokedynamic` 调用 `StringConcatFactory.makeConcatWithConstants`，在运行期按实际参数长度精确预分配目标字节数组。
4. **`synchronized` 的异常兜底释放与非原子自增**：`increment()` 编译出**两个** `monitorexit`（偏移 `18` 为正常路径，偏移 `24` 由 `Exception table` 捕获偏移 `7`～`19` 内的任意异常兜底解锁后再 `athrow` 重抛），保证异常退出绝不遗漏释放锁。同时 `counter++` 在字节码层面拆分为 `getfield → iconst_1 → iadd → putfield` 四步操作，直观解释了为何不加锁时 `counter++` 不具备原子性（内存模型与同步语义详见 [线程模型与 JMM](01-threads-and-jmm.md)）。

关于内存对象的后续回收策略与堆外诊断流程，见 [垃圾回收与性能诊断](06-gc-and-jvm-tuning.md)。

## 注意事项

如果只修改并重新编译 `Config`，旧的调用方可能仍然使用自己的那份 8080。用 `javap -c` 查看调用方，看它是直接装入常量，还是执行 `getstatic`。

想观察类何时装入和初始化，可以分别打开 `-Xlog:class+load=info` 与 `-Xlog:class+init=info`。日志很多，按自己的类名筛选更容易看出顺序。

## 习题

??? question "习题 1　64 位 HotSpot 对象内存大小计算与压缩指针边界"

    在 64 位 HotSpot JVM（JDK 21，默认开启 `-XX:+UseCompressedOops` 与 `-XX:+UseCompressedClassPointers`，默认 8 字节对齐）下，定义如下类。

    ```java
    class OrderRecord {
        private boolean paid;
        private long orderId;
        private int amount;
        private String currency;
    }
    ```

    1. 逐项列出 `OrderRecord` 单个实例在 Java 堆中的字节分布（Mark Word、Klass Pointer、实例字段重排与对齐填充），计算总占用字节数。
    2. 如果将启动参数改为 `-Xmx32g`，该对象总大小会变成多少字节？为何工程上往往将大堆设为 `-Xmx30g` 或 `-Xmx31g` 而非刚好 `32g`？

    ??? note "参考解答"

        1. **默认开启压缩指针（堆小于 32 GiB）时的内存布局**：
           - Mark Word：`8` 字节
           - Klass Pointer（压缩）：`4` 字节（对象头合计 `12` 字节）
           - 实例字段重排：
             - `int amount`（`4` 字节）会优先回填到 `12` 字节对象头之后的 `4` 字节空隙，凑齐 `16` 字节边界（使后续 8 字节的 `long` 自然 8 字节对齐）
             - `long orderId`：`8` 字节（偏移 `16`～`23`）
             - `boolean paid`：`1` 字节（偏移 `24`），紧跟 `3` 字节内部填充至 `28`（确保 4 字节引用对齐）
             - `String currency` 压缩引用：`4` 字节（偏移 `28`～`31`）
           - 合计：`12 + 4 + 8 + 1 + 3 + 4 = 32` 字节，已满足 8 字节整数倍对齐，尾部无需额外填充。
           （注：这里仅计算 `OrderRecord` 实例本身的大小，不包含 `currency` 指向的 `String` 对象浅层之外的堆空间。）
        2. **设置 `-Xmx32g` 时的变化**：
           - 达到 `32 GiB` 边界后，Compressed Oops 失效（`Klass Pointer` 恢复 `8` 字节，每个对象引用恢复 `8` 字节）：
           - 对象头：`8 + 8 = 16` 字节
           - `long orderId`：`8` 字节
           - `String currency` 非压缩引用：`8` 字节
           - `int amount`：`4` 字节
           - `boolean paid`：`1` 字节
           - 对齐填充：`3` 字节（补齐至 8 的倍数）
           - 总大小膨胀为 **`40` 字节**（增加 25%）。因此若把堆刚好设在 `32 GiB`，引用与类指针全部膨胀反而会降低可用对象容量。通常设为 `30g`～`31g` 以保留压缩指针，或直接显著增加至 `48g` 以上。

??? question "习题 2　类加载准备阶段与初始化顺序分析"

    阅读以下代码，写出 `main` 方法的输出结果，并按“准备阶段 → 初始化阶段（`<clinit>`）”的执行顺序逐行解释原因。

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

        **输出**

        ```text
        a=1, b=0
        ```

        **原因分析**：

        1. **准备阶段（Preparation）**：JVM 为 `Counter` 的所有 `static` 字段分配空间并赋予初始零值：`INSTANCE = null`、`a = 0`、`b = 0`（`INSTANCE` 虽是 `final`，但其值由运行期 `new Counter()` 产生，不是编译期常量，因此准备阶段仍为 `null`）。
        2. **初始化阶段（`<clinit>` 按源码声明顺序自上而下执行）**：
           - 首先执行 `INSTANCE = new Counter()`，进入构造器执行 `a++` 和 `b++`，此时 `a == 1`、`b == 1`；
           - 接着执行 `static int a;`：没有显式赋值语句，`<clinit>` 中不会为 `a` 生成重置指令，`a` 保持 `1`；
           - 最后执行 `static int b = 0;`：存在显式赋值 `= 0`，`<clinit>` 执行 `putstatic` 将 `b` 覆盖回 `0`。
        3. 若将 `INSTANCE` 的声明挪到 `a` 和 `b` 之后，二者结果将同为 `1`。编写含静态单例与静态默认字段的类时，应将单例实例字段放在被构造器依赖的其他静态字段之后。

??? question "习题 3　自定义类加载器与元空间类卸载条件"

    某规则引擎平台支持在不停机的情况下热加载租户上传的编译后策略类（`.class` 字节码）。研发人员准备实现一个自定义 `RuleClassLoader`。

    1. 如果希望策略类沿用 JDK 与平台宿主类的双亲委派，仅从数据库读取策略字节码，应该重写 `ClassLoader` 的 `findClass()` 还是 `loadClass()`？什么场景下才需要重写 `loadClass()`？
    2. 某租户先后上传了同一全限定名 `com.tenant.PriceRule` 的 v1 和 v2 两个版本，由 `loaderV1` 和 `loaderV2` 分别加载。为什么宿主代码不能把 `loaderV2` 加载出的对象强转为 `loaderV1` 加载的 `PriceRule` 类型？宿主代码应如何安全调用这两个版本的策略？
    3. 平台运行一周后抛出 `OutOfMemoryError: Metaspace`，请列出 JVM 卸载旧版本策略类必须同时满足的三个条件，并给出一个常见的内存泄漏原因。

    ??? note "参考解答"

        1. **只应重写 `findClass()`**。`ClassLoader.loadClass()` 已经封装了标准的“查已加载缓存 → 委派父加载器 → 调用 `findClass()`”模板逻辑，重写 `findClass()` 既能自定义字节码来源，又能保持双亲委派不破坏核心类安全性。只有在必须实现“子类优先隔离加载”（例如 Tomcat `WebAppClassLoader` 或插件与宿主依赖同名不同版本的第三方库）时，才需要谨慎重写 `loadClass()`，且仍应确保 `java.*` 等核心包优先委派给启动/平台类加载器。
        2. **JVM 以 `(ClassLoader 实例, 全限定类名)` 作为类的唯一标识**，`loaderV1` 与 `loaderV2` 加载的 `PriceRule` 在 JVM 眼中属于两个完全不兼容的类型，直接强转会抛出 `ClassCastException`。正确做法是在**父加载器（宿主应用类加载器）**中定义一个公共接口（如 `com.platform.Rule`），策略类实现该接口。由于父加载器共享接口类型，宿主代码可以把 `loaderV1`、`loaderV2` 实例化的对象统一转型为 `Rule` 接口调用。
        3. **类卸载必须同时满足三个条件**：
           - 该类创建的所有实例对象都已被 GC 回收；
           - 加载该类的 `RuleClassLoader` 实例本身已不可达并被 GC 回收；
           - 该类对应的 `java.lang.Class` 对象没有任何外部强引用。
           **常见泄漏原因**：宿主全局静态 `Map` 缓存了旧策略对象或旧 `Class`/`Method` 反射元数据、未关闭的定时任务/线程池持有旧类实例、或 `ThreadLocal` 中残留了旧策略类对象，导致 `RuleClassLoader` 无法被回收，进而使旧类元数据永久滞留在 Metaspace 中。

## 参考资料

- [Java Virtual Machine Specification, Java SE 21 Edition: Chapter 2 (Run-Time Data Areas)](https://docs.oracle.com/javase/specs/jvms/se21/html/jvms-2.html#jvms-2.5)
- [Java Virtual Machine Specification, Java SE 21 Edition: Chapter 5 (Loading, Linking, and Initializing)](https://docs.oracle.com/javase/specs/jvms/se21/html/jvms-5.html)
- [JDK 21 API: `java.lang.ClassLoader`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/ClassLoader.html)
- [JDK 21 API: `java.util.ServiceLoader`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/ServiceLoader.html)
- [Oracle JDK 21 Tools Reference: `javap`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/javap.html)
- [JEP 374: Deprecate and Disable Biased Locking](https://openjdk.org/jeps/374)
