# I/O、NIO.2 与序列化

围绕文件读写、字节缓冲与对象持久化，Java 标准库先后演化出 `java.io` 阻塞流、`java.nio` 通道缓冲区与 NIO.2 路径体系。本文依次讨论 `java.io` 装饰器流与显式字符集编码、`Path` 与 `Files` 的流式目录遍历、`ByteBuffer` 状态模型与 `FileChannel` 零拷贝传输，以及 Java 原生序列化的安全隐患和 `ObjectInputFilter` 防护。示例基于 JDK 21 LTS（标准 API 默认采用 UTF-8 字符集自 JDK 18 起生效，`Files.readString`/`writeString` 自 JDK 11 引入）。

## `java.io` 流体系与装饰器模式

`java.io` 包按数据单位（字节与字符）和传输方向（输入与输出）划分出四个抽象基类：

| 抽象基类 | 数据单位 | 典型节点流（直连数据源） | 典型处理流（装饰增强） | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `InputStream` | 字节（8-bit） | `FileInputStream`、`ByteArrayInputStream` | `BufferedInputStream`、`DataInputStream`、`GZIPInputStream` | 图片、压缩包、视频、二进制协议 |
| `OutputStream` | 字节（8-bit） | `FileOutputStream`、`ByteArrayOutputStream` | `BufferedOutputStream`、`DataOutputStream`、`GZIPOutputStream` | 任意二进制数据写出 |
| `Reader` | 字符（UTF-16 `char`） | `FileReader`、`StringReader` | `BufferedReader`、`InputStreamReader`（字节转字符桥接） | 文本文件、配置文件、日志读取 |
| `Writer` | 字符（UTF-16 `char`） | `FileWriter`、`StringWriter` | `BufferedWriter`、`OutputStreamWriter`（字符转字节桥接） | 文本写出 |

### 装饰器组合与资源释放

`java.io` 将直连底层资源的**节点流**与附加缓冲、解压、编码转换或按行读取能力的**处理流**解耦，通过层层包装（装饰器模式）自由组合能力。例如按行读取文本或压缩文件时，可以在字节节点流外逐层叠加缓冲流、字符桥接流与行读取流：

```mermaid
flowchart LR
    SRC["磁盘文件 / 字节数据源"] --> FIS["节点流: FileInputStream"]
    FIS -->|"包装"| BIS["缓冲装饰: BufferedInputStream (8 KiB)"]
    BIS -->|"桥接并指定 UTF-8"| ISR["字符转换: InputStreamReader"]
    ISR -->|"包装按行读取"| BR["行缓冲装饰: BufferedReader"]
    BR -->|"readLine()"| APP["业务代码"]
```

使用装饰链时，只需将最外层包装流放入 `try-with-resources` 语句即可（参见 [异常体系与资源管理](../01-language-basics/06-exceptions-and-assertions.md)）：关闭最外层输出流会先自动 `flush()` 刷出缓冲区中尚未落盘的数据，再逐层联动关闭内部节点流，释放操作系统文件描述符。

## 缓冲流与显式字符集编码

### 缓冲机制与流转发

直接循环调用未缓冲的 `FileInputStream.read()` 单字节读取时，每次调用都可能触发一次操作系统 `read` 系统调用并伴随用户态与内核态切换，读取数十 MB 文件会消耗数秒。`BufferedInputStream`、`BufferedOutputStream`、`BufferedReader` 与 `BufferedWriter` 在 JVM 内存中维护一块默认 **8 KiB（8192 字节/字符）** 的缓冲区，将大量小读写合并为批量系统调用，吞吐量通常可提升一个数量级以上。

如果只是把一个 `InputStream` 的内容原样拷贝到 `OutputStream`，自 JDK 9 起可以直接调用 `in.transferTo(out)`，标准库内部已使用固定块缓冲循环转发，无需手写 `byte[] buf = new byte[8192]` 样板循环。

### 显式字符集编码与 UTF-8

自 JDK 18（JEP 400）起，未传 `Charset` 参数的标准文本 I/O 方法（如 `FileReader`、`FileWriter`、`InputStreamReader` 等）默认统一使用 UTF-8，消除了过去因 Windows 与 Linux 默认编码不同而产生的跨平台乱码。

> 字节序列本身不携带编码元信息，同一份字节文件用不同字符集打开会解出完全不同的字符。与其他系统或程序交换文本文件时，应在读写两端明确约定并显式传入字符集（如 `StandardCharsets.UTF_8`）；读取遗留系统生成的 GBK 等编码文件时，即便运行在 JDK 21 上仍必须显式指定 `Charset.forName("GBK")`。

下面的程序通过 `Files.newBufferedWriter` / `Files.newBufferedReader` 显式指定 UTF-8 完成临时文件的缓冲读写，并在退出前清理临时文件：

```java title="BufferedUtf8Demo.java"
import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

public class BufferedUtf8Demo {
    public static void main(String[] args) throws IOException {
        Path tempFile = Files.createTempFile("java-io-demo-", ".txt");
        try {
            // 显式指定 StandardCharsets.UTF_8，通过缓冲流写出文本
            try (BufferedWriter writer = Files.newBufferedWriter(tempFile, StandardCharsets.UTF_8)) {
                writer.write("第一行: JDK 21 缓冲写出");
                writer.newLine();
                writer.write("第二行: UTF-8 编码确定性验证");
                writer.newLine();
            }

            // 通过缓冲流逐行读取，适合大文件，堆内存占用可控
            try (BufferedReader reader = Files.newBufferedReader(tempFile, StandardCharsets.UTF_8)) {
                String line;
                int no = 0;
                while ((line = reader.readLine()) != null) {
                    System.out.println(++no + " | " + line);
                }
            }
        } finally {
            Files.deleteIfExists(tempFile);
        }
    }
}
```

输出：

```text
1 | 第一行: JDK 21 缓冲写出
2 | 第二行: UTF-8 编码确定性验证
```

## NIO.2：`Path`、`Files` 与流式目录遍历

JDK 7 引入的 NIO.2（`java.nio.file`）用来取代早期的 `java.io.File`。旧的 `File.delete()`、`File.renameTo()` 在失败时仅返回 `false` 而不给出失败原因，也缺乏符号链接、原子移动和细粒度文件属性支持。NIO.2 将不可变路径对象 **`Path`**（JDK 11+ 统一用 `Path.of(...)` 构造）与静态工具类 **`Files`** 分离，操作失败时直接抛出语义明确的 `NoSuchFileException`、`FileAlreadyExistsException`、`AccessDeniedException` 等异常。

### `Files` 常用操作与内存边界

| 操作类型 | 推荐 API | 内存与行为边界 |
| :--- | :--- | :--- |
| 中小文本一次性读写 | `Files.readString(path, UTF_8)` / `Files.writeString(path, text, UTF_8)` | 将完整内容载入堆内存，仅适合几 MB 以内的配置文件或小文本 |
| 大文件流式读写 | `Files.newBufferedReader` / `Files.newInputStream` / `Files.lines` | 惰性按块或按行读取，堆内存占用保持恒定 |
| 拷贝与原子移动 | `Files.copy(src, dst, REPLACE_EXISTING)` / `Files.move(src, dst, ATOMIC_MOVE)` | 先写同目录临时文件再以 `ATOMIC_MOVE` 替换目标，可避免半写损坏 |
| 目录列表与递归遍历 | `Files.list(dir)` / `Files.walk(root, maxDepth)` / `Files.find(...)` | 返回惰性 `Stream<Path>`，持有操作系统目录句柄，必须显式关闭 |

### 流式遍历与文件句柄释放

与基于内存集合创建的 `list.stream()` 不同，`Files.lines`、`Files.list`、`Files.walk` 和 `Files.find` 返回的 `Stream` 底层绑定了操作系统的文件描述符或目录流句柄。即使终端操作执行完毕，这些句柄也不会自动释放，必须用 `try-with-resources` 包裹，否则长驻服务会逐步泄漏句柄直至触发 `Too many open files`。

```java title="Nio2FilesWalkDemo.java"
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Comparator;
import java.util.List;
import java.util.stream.Stream;

public class Nio2FilesWalkDemo {
    public static void main(String[] args) throws IOException {
        Path root = Files.createTempDirectory("nio2-walk-demo-");
        try {
            // 构造测试目录树
            Path sub = Files.createDirectories(root.resolve("module/sub"));
            Files.writeString(root.resolve("readme.md"), "line1\nline2\n", StandardCharsets.UTF_8);
            Files.writeString(sub.resolve("App.java"), "class App {}\n", StandardCharsets.UTF_8);
            Files.writeString(sub.resolve("Util.java"), "class Util {\n  int x;\n}\n", StandardCharsets.UTF_8);

            // Files.walk 返回的 Stream 必须放入 try-with-resources 释放目录句柄
            List<String> javaFiles;
            try (Stream<Path> walk = Files.walk(root)) {
                javaFiles = walk
                    .filter(Files::isRegularFile)
                    .filter(p -> p.getFileName().toString().endsWith(".java"))
                    .map(p -> root.relativize(p).toString().replace('\\', '/'))
                    .sorted()
                    .toList();
            }

            // Files.lines 同样持有底层文件句柄，必须及时关闭
            long utilLines;
            try (Stream<String> lines = Files.lines(sub.resolve("Util.java"), StandardCharsets.UTF_8)) {
                utilLines = lines.count();
            }

            System.out.println("javaFiles : " + javaFiles);
            System.out.println("utilLines : " + utilLines);
        } finally {
            // 倒序删除：先删子文件，再删父目录
            try (Stream<Path> cleanup = Files.walk(root)) {
                List<Path> paths = cleanup.sorted(Comparator.reverseOrder()).toList();
                for (Path p : paths) {
                    Files.deleteIfExists(p);
                }
            }
        }
    }
}
```

输出：

```text
javaFiles : [module/sub/App.java, module/sub/Util.java]
utilLines : 3
```

## `ByteBuffer`、`Channel` 与 `FileChannel` 零拷贝

传统 `java.io` 面向单向字节流或字符流，而 `java.nio` 引入了通道与缓冲区两个抽象：

- **`Channel`（通道）**：双向 I/O 端点（如 `FileChannel`、`SocketChannel`），所有数据读写都经由 `Buffer` 进行。
- **`Buffer`（缓冲区）**：定长线性内存块（常用 `ByteBuffer`），靠四个位置指针维护有效读写区间，始终满足不变式 `0 <= mark <= position <= limit <= capacity`。

### `ByteBuffer` 状态切换模型

读写缓冲区时，状态转换围绕以下路径展开：

```mermaid
flowchart LR
    INIT["初始化写入模式: position=0, limit=capacity"] -->|"put / channel.read 写入 N 字节"| WR["写入态: position=N, limit=capacity"]
    WR -->|"flip(): limit=position, position=0"| RD["读取态: 可读区间 [0, N)"]
    RD -->|"get / channel.write 读走 K 字节"| PART["部分读出: position=K, limit=N"]
    PART -->|"compact(): 未读数据移至开头, position=N-K, limit=capacity"| WR
    PART -->|"clear(): position=0, limit=capacity (逻辑清空)"| INIT
```

四个指针复位方法的语义各自对应不同场景：

- **`flip()`**：由写模式切至读模式。设 `limit = position`、`position = 0` 并丢弃 `mark`，使 `[0, limit)` 恰好覆盖刚才写入的字节。
- **`rewind()`**：重新读取当前有效数据。保持 `limit` 不变，仅把 `position` 重置为 `0`。
- **`clear()`**：准备覆盖写入整个缓冲区。设 `position = 0`、`limit = capacity`，底层数组中的旧字节并不会被清零。
- **`compact()`**：保留尾部未消费字节并切回写模式。将尚未读取的 `[position, limit)` 区间搬移到数组下标 `0` 处，设 `position = remaining`、`limit = capacity`，方便紧接着追加下一批到达的数据。

> 在网络拆包/粘包处理或分块文件解析中，如果一次只读走了完整消息，末尾还残留半条未读完的字节，不能直接调用 `clear()`（否则重置指针后会覆盖掉残留字节），而应调用 `compact()` 把未读片段挪到头部，再继续接收后续字节。

下面的程序逐步打印每个操作后 `ByteBuffer` 的四个指标变化：

```java title="ByteBufferStateDemo.java"
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;

public class ByteBufferStateDemo {
    static String snapshot(String step, ByteBuffer buf) {
        return String.format("%-12s -> pos=%d, lim=%d, cap=%d, rem=%d",
            step, buf.position(), buf.limit(), buf.capacity(), buf.remaining());
    }

    public static void main(String[] args) {
        ByteBuffer buf = ByteBuffer.allocate(10);
        System.out.println(snapshot("allocate", buf));

        buf.put("ABCDE".getBytes(StandardCharsets.US_ASCII));
        System.out.println(snapshot("put ABCDE", buf));

        buf.flip(); // 切换至读模式
        System.out.println(snapshot("flip", buf));

        byte[] firstTwo = new byte[2];
        buf.get(firstTwo); // 消费 "AB"，剩余 "CDE" 未读
        System.out.println(snapshot("get 2B", buf) + ", data=" + new String(firstTwo, StandardCharsets.US_ASCII));

        buf.compact(); // 把未读的 "CDE" 移至 [0..2]，pos=3 准备续写
        System.out.println(snapshot("compact", buf));

        buf.put("FG".getBytes(StandardCharsets.US_ASCII));
        buf.flip();
        byte[] all = new byte[buf.remaining()];
        buf.get(all);
        System.out.println("final read   -> " + new String(all, StandardCharsets.US_ASCII));
    }
}
```

输出：

```text
allocate     -> pos=0, lim=10, cap=10, rem=10
put ABCDE    -> pos=5, lim=10, cap=10, rem=5
flip         -> pos=0, lim=5, cap=10, rem=5
get 2B       -> pos=2, lim=5, cap=10, rem=3, data=AB
compact      -> pos=3, lim=10, cap=10, rem=7
final read   -> CDEFG
```

### 堆内缓冲区与堆外直接缓冲区

| 维度 | `ByteBuffer.allocate(n)`（HeapByteBuffer） | `ByteBuffer.allocateDirect(n)`（DirectByteBuffer） |
| :--- | :--- | :--- |
| 内存位置 | JVM 堆内（包装普通 `byte[]`） | 操作系统本地堆外内存（受 `-XX:MaxDirectMemorySize` 限制） |
| 分配与回收成本 | 分配快，由常规 GC 自动回收 | 分配较慢（涉及本地内存分配），依赖 `Cleaner` 回收 |
| 系统 I/O 额外拷贝 | 执行系统 I/O 时需临时拷贝到堆外缓冲，避免 GC 移动对象地址 | 可直接传给操作系统 I/O 系统调用，省去一次 JVM 堆拷贝 |
| 适用场景 | 短生命周期、中小数据编解码 | 网络框架（如 Netty）或大文件传输中的池化复用缓冲区 |

### `FileChannel.transferTo` 与零拷贝

把磁盘文件发送给网络 `SocketChannel` 或复制到另一个文件时，传统的 `read` 加 `write` 路径需要经历 **4 次上下文切换与 4 次数据拷贝**（其中 2 次由 CPU 把数据从内核页缓存拷到用户态缓冲区，再拷回内核态）。`FileChannel.transferTo(long position, long count, WritableByteChannel target)` 在 Linux / macOS 上会优先利用底层 `sendfile` 等内核机制，使数据在内核态直接流转，绕过 JVM 用户空间拷贝：

```mermaid
flowchart TB
    subgraph TRAD["传统 read + write (4次拷贝, 4次上下文切换)"]
        direction LR
        D1["磁盘"] -->|"DMA"| KC1["内核 Page Cache"]
        KC1 -->|"CPU拷贝"| UB["JVM 用户态缓冲"]
        UB -->|"CPU拷贝"| SB1["内核 Socket 缓冲"]
        SB1 -->|"DMA"| NIC1["网卡 / 目标文件"]
    end

    subgraph ZC["FileChannel.transferTo 零拷贝 (跳过用户态拷贝)"]
        direction LR
        D2["磁盘"] -->|"DMA"| KC2["内核 Page Cache"]
        KC2 -->|"内核直传 / Scatter-Gather DMA"| NIC2["网卡 / 目标文件"]
    end
```

调用 `FileChannel.transferTo` 时需注意单次传输并非保证完成全部 `count` 字节——部分操作系统对单次 `sendfile` 有字节数上限，非阻塞目标通道也可能暂时无法接收更多数据。因此必须循环推进 `position` 直到已传输字节数达到文件总长：

```java title="FileChannelTransferDemo.java"
import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;

public class FileChannelTransferDemo {
    static long copyAll(Path source, Path target) throws IOException {
        try (FileChannel in = FileChannel.open(source, StandardOpenOption.READ);
             FileChannel out = FileChannel.open(target,
                 StandardOpenOption.CREATE,
                 StandardOpenOption.WRITE,
                 StandardOpenOption.TRUNCATE_EXISTING)) {
            long total = in.size();
            long pos = 0;
            while (pos < total) {
                long transferred = in.transferTo(pos, total - pos, out);
                if (transferred == 0) {
                    break; // 防止异常底层通道持续返回 0 导致空转
                }
                pos += transferred;
            }
            return pos;
        }
    }

    public static void main(String[] args) throws IOException {
        Path src = Files.createTempFile("zc-src-", ".bin");
        Path dst = Files.createTempFile("zc-dst-", ".bin");
        try {
            String payload = "zero-copy-payload-".repeat(200);
            Files.writeString(src, payload, StandardCharsets.UTF_8);

            long copied = copyAll(src, dst);
            boolean identical = Files.mismatch(src, dst) == -1L;
            System.out.println("copiedBytes : " + copied);
            System.out.println("identical   : " + identical);
        } finally {
            Files.deleteIfExists(src);
            Files.deleteIfExists(dst);
        }
    }
}
```

输出：

```text
copiedBytes : 3600
identical   : true
```

## Java 原生序列化与 `ObjectInputFilter`

Java 早期提供了基于 `java.io.Serializable`、`ObjectOutputStream` 和 `ObjectInputStream` 的二进制对象序列化机制：

- 类实现标记接口 `Serializable` 后，整个可达对象图可被递归编码为字节流；
- 显式声明 `private static final long serialVersionUID = 1L;` 用于在类结构演进时控制版本兼容；
- 使用 `transient` 修饰的字段（如凭据、连接句柄、临时缓存）不参与序列化，反序列化后恢复为该字段类型的默认值（`null`、`0` 或 `false`）。

### 原生序列化的安全风险与演进缺陷

在现代服务架构中，新建系统通常不再选用 Java 原生序列化，主要原因集中在以下几个方面：

1. **反序列化漏洞面（Gadget Chain）**：`ObjectInputStream.readObject()` 解析不受信任的字节流时，会绕过正常构造器直接实例化类路径中任意实现了 `Serializable` 的类，并自动回调其 `readObject()`、`readResolve()`、`hashCode()` 等方法。只要依赖树中存在可拼接的调用链，攻击者就能在对象还原完成前触发任意代码执行（RCE）。
2. **绕过构造器不变量校验**：普通类反序列化时由底层直接分配内存并填充字段，完全跳过构造器校验（JDK 16+ 的 `record` 是例外，规范强制经由规范构造器重建实例）。
3. **跨语言互通与版本演进脆弱**：字节流格式紧密绑定 Java 类全限定名和字段定义，既无法与其他语言直接交换，重构包名或字段类型也容易破坏既有持久化数据。

### 使用 `ObjectInputFilter` 限制反序列化范围

若遗留系统（如 RMI、旧版会话存储或缓存）暂时无法移除原生序列化，面对外部或不受信任字节流时，不应直接调用未加约束的 `readObject()`。JDK 9（JEP 290）提供了流级 `ObjectInputFilter`，JDK 17（JEP 415）进一步支持 JVM 进程级默认过滤器工厂，可强制施加**类白名单、最大对象图深度与最大数组长度**限制：

```java title="SerializationFilterDemo.java"
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InvalidClassException;
import java.io.ObjectInputFilter;
import java.io.ObjectInputStream;
import java.io.ObjectOutputStream;
import java.io.Serializable;

public class SerializationFilterDemo {
    static final class SessionToken implements Serializable {
        private static final long serialVersionUID = 1L;
        final String userId;
        transient String secretPin; // transient 字段不参与序列化

        SessionToken(String userId, String secretPin) {
            this.userId = userId;
            this.secretPin = secretPin;
        }
    }

    static final class UntrustedPayload implements Serializable {
        private static final long serialVersionUID = 1L;
        final String cmd;

        UntrustedPayload(String cmd) { this.cmd = cmd; }
    }

    static byte[] serialize(Object obj) throws Exception {
        ByteArrayOutputStream baos = new ByteArrayOutputStream();
        try (ObjectOutputStream oos = new ObjectOutputStream(baos)) {
            oos.writeObject(obj);
        }
        return baos.toByteArray();
    }

    static Object deserializeWithWhitelist(byte[] bytes, String allowedClassName) throws Exception {
        // 白名单模式：仅放行指定类，末尾 "!*" 拒绝其余所有未列出的类
        ObjectInputFilter filter = ObjectInputFilter.Config.createFilter(
            "maxdepth=3;maxarray=100;" + allowedClassName + ";!*"
        );
        try (ObjectInputStream ois = new ObjectInputStream(new ByteArrayInputStream(bytes))) {
            ois.setObjectInputFilter(filter);
            return ois.readObject();
        }
    }

    public static void main(String[] args) throws Exception {
        String allowed = SessionToken.class.getName();

        byte[] okBytes = serialize(new SessionToken("u-1001", "999999"));
        SessionToken restored = (SessionToken) deserializeWithWhitelist(okBytes, allowed);
        System.out.println("restored : userId=" + restored.userId + ", secretPin=" + restored.secretPin);

        byte[] badBytes = serialize(new UntrustedPayload("whoami"));
        try {
            deserializeWithWhitelist(badBytes, allowed);
        } catch (InvalidClassException e) {
            System.out.println("blocked  : " + e.getClass().getSimpleName() + " (" + e.getMessage() + ")");
        }
    }
}
```

输出：

```text
restored : userId=u-1001, secretPin=null
blocked  : InvalidClassException (filter status: REJECTED)
```

### 现代序列化与数据交换格式对比

| 方案 | 编码形态 | 跨语言支持 | Schema 演化 | 典型适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **JSON（Jackson）** | 文本（可读） | 广泛支持 | 字段增删宽容 | REST API、对外接口、配置文件、日志 |
| **Protocol Buffers（Protobuf）** | 紧凑二进制 | 广泛支持 | 基于字段编号，前向/后向兼容稳定 | 微服务内部 RPC（gRPC）、高吞吐消息队列 |
| **Apache Avro / MessagePack** | 二进制 | 良好 | Avro 支持显式 Schema 注册表 | 流式存储（Kafka / Hadoop）、缓存紧凑编码 |
| **Java 原生序列化** | 绑定 JVM 二进制 | 仅限 JVM | 脆弱，存在反序列化安全风险 | 仅限遗留系统维护，新项目不建议选用 |

## 习题

??? question "习题 1：推演 `ByteBuffer` 指针状态变化"

    假设依次执行如下 `ByteBuffer` 操作，写出每一步结束后的 `position`、`limit` 和 `capacity` 值，以及最终读出的 ASCII 字符串：

    1. `ByteBuffer buf = ByteBuffer.allocate(8);`
    2. `buf.put("HELLO".getBytes(StandardCharsets.US_ASCII));`
    3. `buf.flip();`
    4. `buf.get(); buf.get(); buf.get();`（读走 3 字节）
    5. `buf.compact();`
    6. `buf.put("!".getBytes(StandardCharsets.US_ASCII));`
    7. `buf.flip();`（随后将 `[position, limit)` 全部读出为 ASCII 字符串）

    ??? note "参考解答"

        | 步骤 | `position` | `limit` | `capacity` | 说明 |
        | :--- | :--- | :--- | :--- | :--- |
        | 1. `allocate(8)` | `0` | `8` | `8` | 初始写模式 |
        | 2. `put("HELLO")` | `5` | `8` | `8` | 写入 5 字节 `H E L L O` |
        | 3. `flip()` | `0` | `5` | `8` | 切至读模式，有效区间 `[0, 5)` |
        | 4. 连续 3 次 `get()` | `3` | `5` | `8` | 消费 `H E L`，剩余 `L O` 在 `[3, 5)` |
        | 5. `compact()` | `2` | `8` | `8` | 将未读的 `L O` 搬到 `[0, 2)`，切回写模式 |
        | 6. `put("!")` | `3` | `8` | `8` | 在下标 2 写入 `!`，有效内容变为 `L O !` |
        | 7. `flip()` | `0` | `3` | `8` | 切至读模式，读出全部 3 字节为 `"LO!"` |

??? question "习题 2：用 NIO.2 `Files.walk` 与 `Files.lines` 统计目录代码行"

    编写一个独立程序：

    1. 在系统临时目录中创建包含多级子目录的测试目录树，放入 `.java`、`.md` 与 `.tmp` 文件；
    2. 使用 `Files.walk` 筛选出所有 `.java` 和 `.md` 普通文件，使用 `Files.lines` 统计每个文件非空行（`!line.isBlank()`）的数量，并按文件扩展名（`.java` / `.md`）汇总总非空行数；
    3. 通过 `try-with-resources` 关闭所有 `Files.walk` 与 `Files.lines` 返回的流，并在 `finally` 中清理临时目录。

    ??? note "参考解答"

        ```java title="Ex2DirLineCounter.java"
        import java.io.IOException;
        import java.io.UncheckedIOException;
        import java.nio.charset.StandardCharsets;
        import java.nio.file.Files;
        import java.nio.file.Path;
        import java.util.Comparator;
        import java.util.List;
        import java.util.Map;
        import java.util.TreeMap;
        import java.util.stream.Collectors;
        import java.util.stream.Stream;

        public class Ex2DirLineCounter {
            static String extensionOf(Path p) {
                String name = p.getFileName().toString();
                int dot = name.lastIndexOf('.');
                return dot >= 0 ? name.substring(dot) : "";
            }

            static long countNonBlankLines(Path file) {
                try (Stream<String> lines = Files.lines(file, StandardCharsets.UTF_8)) {
                    return lines.filter(line -> !line.isBlank()).count();
                } catch (IOException e) {
                    throw new UncheckedIOException(e);
                }
            }

            public static void main(String[] args) throws IOException {
                Path root = Files.createTempDirectory("ex2-line-counter-");
                try {
                    Path src = Files.createDirectories(root.resolve("src"));
                    Files.writeString(src.resolve("Main.java"), "class Main {\n\n  void run() {}\n}\n", StandardCharsets.UTF_8);
                    Files.writeString(src.resolve("Helper.java"), "class Helper {}\n", StandardCharsets.UTF_8);
                    Files.writeString(root.resolve("README.md"), "# Title\n\nBody line\n", StandardCharsets.UTF_8);
                    Files.writeString(root.resolve("ignore.tmp"), "temp data\n", StandardCharsets.UTF_8);

                    Map<String, Long> totals;
                    try (Stream<Path> walk = Files.walk(root)) {
                        totals = walk
                            .filter(Files::isRegularFile)
                            .filter(p -> {
                                String ext = extensionOf(p);
                                return ".java".equals(ext) || ".md".equals(ext);
                            })
                            .collect(Collectors.groupingBy(
                                Ex2DirLineCounter::extensionOf,
                                TreeMap::new,
                                Collectors.summingLong(Ex2DirLineCounter::countNonBlankLines)
                            ));
                    }

                    System.out.println("non-blank lines : " + totals);
                } finally {
                    try (Stream<Path> cleanup = Files.walk(root)) {
                        List<Path> paths = cleanup.sorted(Comparator.reverseOrder()).toList();
                        for (Path p : paths) {
                            Files.deleteIfExists(p);
                        }
                    }
                }
            }
        }
        ```

        输出：

        ```text
        non-blank lines : {.java=4, .md=2}
        ```

??? question "习题 3：对比 `record` 与普通类在反序列化不变量校验上的行为差异"

    假设存在一个端口配置类型，要求端口落在 `1..65535` 范围内，否则抛出 `IllegalArgumentException`：

    1. 为什么普通 `Serializable` 类即便在构造器里编写了端口范围校验，反序列化被篡改的字节流时仍可能得到 `port = -1` 的非法对象？
    2. 改用 JDK 16+ 的 `record` 实现 `Serializable` 后，反序列化过程会如何处理范围校验？请编写可运行程序验证 `record` 的规范构造器在反序列化时确实会被调用。

    ??? note "参考解答"

        1. 普通 `Serializable` 类反序列化时，JVM 直接分配对象内存并按字节流中的字段值逐项赋值，不会执行该类自身的构造器（仅调用首个非 `Serializable` 父类的无参构造器），除非显式编写私有 `readObject(ObjectInputStream)` 手工复验不变量。
        2. 自 JDK 16 起，Java 对象序列化规范对 `record` 做了特殊约束：反序列化 `record` 时，JVM 强制通过其**规范构造器（Canonical Constructor）**传入解码后的组件值重建对象，从而保证构造器里的范围与不变量校验不会被绕过。

        ```java title="Ex3RecordSerialization.java"
        import java.io.ByteArrayInputStream;
        import java.io.ByteArrayOutputStream;
        import java.io.ObjectInputStream;
        import java.io.ObjectOutputStream;
        import java.io.Serializable;

        public class Ex3RecordSerialization {
            record Endpoint(String host, int port) implements Serializable {
                Endpoint {
                    System.out.println("Canonical constructor invoked for " + host + ":" + port);
                    if (port < 1 || port > 65535) {
                        throw new IllegalArgumentException("Invalid port: " + port);
                    }
                }
            }

            public static void main(String[] args) throws Exception {
                Endpoint original = new Endpoint("127.0.0.1", 8080);

                ByteArrayOutputStream baos = new ByteArrayOutputStream();
                try (ObjectOutputStream oos = new ObjectOutputStream(baos)) {
                    oos.writeObject(original);
                }

                try (ObjectInputStream ois = new ObjectInputStream(
                        new ByteArrayInputStream(baos.toByteArray()))) {
                    Endpoint restored = (Endpoint) ois.readObject();
                    System.out.println("restored : " + restored);
                }
            }
        }
        ```

        输出：

        ```text
        Canonical constructor invoked for 127.0.0.1:8080
        Canonical constructor invoked for 127.0.0.1:8080
        restored : Endpoint[host=127.0.0.1, port=8080]
        ```

## 参考资料

- [Java SE 21 API — `java.nio.file.Files`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/nio/file/Files.html)
- [Java SE 21 API — `java.nio.ByteBuffer`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/nio/ByteBuffer.html)
- [Java SE 21 API — `java.nio.channels.FileChannel`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/nio/channels/FileChannel.html)
- [Java SE 21 API — `java.io.ObjectInputFilter`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/io/ObjectInputFilter.html)
- [OpenJDK JEP 400: UTF-8 by Default](https://openjdk.org/jeps/400)
- [OpenJDK JEP 290: Filter Incoming Serialization Data](https://openjdk.org/jeps/290)
- [OpenJDK JEP 415: Context-Specific Deserialization Filters](https://openjdk.org/jeps/415)
