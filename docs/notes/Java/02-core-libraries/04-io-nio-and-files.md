# I/O、NIO.2 与序列化

用 `ByteBuffer.allocate(8)` 准备一个缓冲区，往里写入三个字节。紧接着问它还剩多少，`remaining()` 给出的答案是 5。现在直接读，读到的也不是刚写入的第一个字节。

写完之后，位置停在下标 3，离上限 8 还差 5。调用 `flip()` 把上限设成 3、位置移回 0，再读就正好是刚才的三个字节。

## 传统 I/O：字节流、字符流与装饰器模式

`java.io` 包按数据单位（字节 vs 字符）与传输方向（输入 vs 输出）划分为四大抽象基类。

| 抽象基类 | 数据单位 | 典型节点流（直连数据源） | 典型处理流（装饰增强） | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `InputStream` | 字节（8-bit） | `FileInputStream`、`ByteArrayInputStream` | `BufferedInputStream`、`DataInputStream`、`GZIPInputStream` | 图片、压缩包、视频、二进制协议 |
| `OutputStream` | 字节（8-bit） | `FileOutputStream`、`ByteArrayOutputStream` | `BufferedOutputStream`、`DataOutputStream`、`GZIPOutputStream` | 任意二进制数据写出 |
| `Reader` | 字符（UTF-16 `char`） | `FileReader`、`StringReader` | `BufferedReader`、`InputStreamReader`（字节转字符桥接） | 文本文件、配置文件、日志读取 |
| `Writer` | 字符（UTF-16 `char`） | `FileWriter`、`StringWriter` | `BufferedWriter`、`OutputStreamWriter`（字符转字节桥接） | 文本写出 |

### 装饰器模式与资源释放

读一份压缩过的文本文件，需要先读字节、解压，再把字节解码成文字。想逐行读，最外层还可以包一个 `BufferedReader`。每一层接收上一层的结果，这种组织方式叫装饰器模式。

```mermaid
flowchart LR
    SRC["磁盘文件 / 字节数据源"] --> FIS["节点流: FileInputStream"]
    FIS -->|"包装"| BIS["缓冲装饰: BufferedInputStream (8 KiB)"]
    BIS -->|"桥接并指定 UTF-8"| ISR["字符转换: InputStreamReader"]
    ISR -->|"包装按行读取"| BR["行缓冲装饰: BufferedReader"]
    BR -->|"readLine()"| APP["业务代码"]
```

使用装饰链时，只需将最外层包装流放入 `try-with-resources` 语句即可（参见 [异常体系与资源管理](../01-language-basics/06-exceptions-and-assertions.md)）：关闭最外层输出流时，会先自动 `flush()` 刷出缓冲区残留数据，再逐层联动关闭内部节点流，释放操作系统文件描述符。

## 缓冲流与显式 UTF-8 编码

### 为什么必须缓冲

直接循环调用未缓冲的 `FileInputStream.read()` 单字节读取时，每次调用都可能触发一次操作系统 `read` 系统调用并伴随用户态与内核态切换，读取几十 MB 文件会耗费数秒。`BufferedInputStream`、`BufferedOutputStream`、`BufferedReader`、`BufferedWriter` 在 JVM 内存维护一块默认 **8 KiB（8192 字节/字符）** 的缓冲区，一次系统调用批量预读或批量刷盘，可将吞吐量提升一个以上数量级。

如果只是把一个 `InputStream` 的内容原样转发到 `OutputStream`，自 JDK 9 起直接调用 `in.transferTo(out)` 即可，内部已采用固定块缓冲循环搬运，无需手写 `byte[] buf = new byte[8192]` 样板循环。

### 字符集与显式 `StandardCharsets.UTF_8`

把字节还原成文字需要知道编码。JDK 21 通常以 UTF-8 作为默认字符集，读一份旧系统生成的 GBK 文件时仍要显式指定源文件编码。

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

            // 通过缓冲流逐行读取，适合大文件，不会一次性撑爆堆内存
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

**输出**

```text
1 | 第一行: JDK 21 缓冲写出
2 | 第二行: UTF-8 编码确定性验证
```

## NIO.2：`Path`、`Files` 与流式目录遍历

JDK 7 引入的 NIO.2（`java.nio.file`）全面取代了设计陈旧的 `java.io.File`。`java.io.File` 删除或重命名失败时仅返回 `boolean false` 而不告知原因，且缺少符号链接、原子移动与细粒度权限支持；NIO.2 将**不可变路径抽象 `Path`**（JDK 11+ 统一用 `Path.of(...)` 创建）与**工具类 `Files`** 分离，I/O 失败时直接抛出语义清晰的 `NoSuchFileException`、`FileAlreadyExistsException`、`AccessDeniedException` 等异常。

### `Files` 常用操作与内存边界

| 操作类型 | 推荐 API | 内存与行为边界 |
| :--- | :--- | :--- |
| 中小文本一次性读写 | `Files.readString(path, UTF_8)` / `Files.writeString(path, text, UTF_8)` | 将完整内容载入堆内存，仅适合几 MB 以内的配置或中小文件 |
| 大文件流式读写 | `Files.newBufferedReader` / `Files.newInputStream` / `Files.lines` | 惰性按块或按行读取，堆内存占用恒定 |
| 拷贝与原子移动 | `Files.copy(src, dst, REPLACE_EXISTING)` / `Files.move(src, dst, ATOMIC_MOVE)` | 写临时文件后再 `ATOMIC_MOVE` 覆盖目标文件是防止半写损坏的经典做法 |
| 目录列表与递归遍历 | `Files.list(dir)` / `Files.walk(root, maxDepth)` / `Files.find(...)` | 返回惰性 `Stream<Path>`，**持有 OS 目录句柄，必须关闭** |

### 流式遍历必须关闭底层资源

与普通内存集合的 `list.stream()` 不同，`Files.lines`、`Files.list`、`Files.walk` 和 `Files.find` 返回的 `Stream` 底层绑定了操作系统的文件描述符（FD）或目录流句柄。即使终端操作执行完毕，也不会自动关闭这些句柄，**必须放入 `try-with-resources` 中显式关闭**，否则在长驻服务中会逐渐泄漏句柄并触发 `Too many open files`。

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

            // 关键：Files.walk 返回的 Stream 必须放入 try-with-resources 释放目录句柄
            List<String> javaFiles;
            try (Stream<Path> walk = Files.walk(root)) {
                javaFiles = walk
                    .filter(Files::isRegularFile)
                    .filter(p -> p.getFileName().toString().endsWith(".java"))
                    .map(p -> root.relativize(p).toString().replace('\\', '/'))
                    .sorted()
                    .toList();
            }

            // 同样：Files.lines 必须关闭底层文件句柄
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

**输出**

```text
javaFiles : [module/sub/App.java, module/sub/Util.java]
utilLines : 3
```

## `ByteBuffer`、`Channel` 与 `FileChannel` 零拷贝

传统 `java.io` 是面向单向流的阻塞读写，而 `java.nio` 引入了两个核心抽象。

- **`Channel`（通道）**：双向传输端点（如 `FileChannel`、`SocketChannel`），所有读写操作都必须经过 `Buffer`。
- **`Buffer`（缓冲区）**：定长线性内存块（常用 `ByteBuffer`），靠四个位置指针严格维护读写窗口，满足不变式 **`0 <= mark <= position <= limit <= capacity`**。

### `ByteBuffer` 状态切换模型

```mermaid
flowchart LR
    INIT["初始化写入模式: position=0, limit=capacity"] -->|"put / channel.read 写入 N 字节"| WR["写入态: position=N, limit=capacity"]
    WR -->|"flip(): limit=position, position=0"| RD["读取态: 可读区间 [0, N)"]
    RD -->|"get / channel.write 读走 K 字节"| PART["部分读出: position=K, limit=N"]
    PART -->|"compact(): 未读数据移至开头, position=N-K, limit=capacity"| WR
    PART -->|"clear(): position=0, limit=capacity (逻辑清空)"| INIT
```

四个状态操作方法的语义必须区分清楚。

- **`flip()`**：写模式切读模式。设 `limit = position`，`position = 0`，丢弃 `mark`。
- **`rewind()`**：重复读取当前有效数据。保持 `limit` 不变，仅重置 `position = 0`。
- **`clear()`**：准备重新写入整个缓冲区。设 `position = 0`，`limit = capacity`（并不会把底层数组清零，只是重置指针）。
- **`compact()`**：网络拆包/粘包处理的常见操作。将尚未读取的 `[position, limit)` 字节搬移到数组开头 `0` 处，设置 `position = remaining`，`limit = capacity`，紧接着可继续向后追加新数据。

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

**输出**

```text
allocate     -> pos=0, lim=10, cap=10, rem=10
put ABCDE    -> pos=5, lim=10, cap=10, rem=5
flip         -> pos=0, lim=5, cap=10, rem=5
get 2B       -> pos=2, lim=5, cap=10, rem=3, data=AB
compact      -> pos=3, lim=10, cap=10, rem=7
final read   -> CDEFG
```

### 堆内缓冲区 vs 堆外直接缓冲区

| 维度 | `ByteBuffer.allocate(n)`（HeapByteBuffer） | `ByteBuffer.allocateDirect(n)`（DirectByteBuffer） |
| :--- | :--- | :--- |
| 内存位置 | JVM 堆内（包装 `byte[]`） | 操作系统本地堆外内存（受 `-XX:MaxDirectMemorySize` 限制） |
| 分配与回收成本 | 分配快，由常规 GC 自动回收 | 分配较慢（需系统调用），依赖 `Cleaner` 回收 |
| 系统 I/O 额外拷贝 | 需先临时拷贝到堆外缓冲，避免 GC 移动对象地址 | 直接传给操作系统 I/O 系统调用，少一次 JVM 堆拷贝 |
| 适用场景 | 短生命周期、中小数据编解码 | 网络框架（Netty）或大文件传输中的**池化复用缓冲区** |

### `FileChannel.transferTo` 与零拷贝（Zero-Copy）

当服务端把磁盘上的静态文件转发给网络 `SocketChannel` 或复制到另一个文件时，传统 `read` + `write` 路径需要经历 **4 次上下文切换与 4 次数据拷贝**（其中 2 次由 CPU 参与将内核页缓存数据搬入用户态再搬回内核态）。而 `FileChannel.transferTo(long position, long count, WritableByteChannel target)` 在 Linux / macOS 等操作系统上会优先委托给底层 **`sendfile`** 等内核零拷贝机制，让数据直接在内核态完成转发，无需进入 JVM 用户空间。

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

使用 `FileChannel.transferTo` 时有一个必须遵守的工程契约：**单次调用不保证把请求的全部 `count` 字节一次传完**（例如部分操作系统单次 `sendfile` 存在字节上限，或目标非阻塞通道暂时无法接收更多字节），因此必须循环推进偏移量直到传输完毕。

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
                    break; // 防止异常底层通道返回 0 导致空转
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

**输出**

```text
copiedBytes : 3600
identical   : true
```

## Java 原生序列化的安全风险与替代方案

Java 早期提供了基于 `java.io.Serializable`、`ObjectOutputStream` 与 `ObjectInputStream` 的原生二进制对象序列化机制。

- 标记 `implements Serializable` 后，对象图可递归转为字节流；
- 显式声明 `private static final long serialVersionUID = 1L;` 控制类演化时的版本兼容性；
- 使用 `transient` 修饰的字段（如密码、数据库连接、临时缓存）不会写入序列化字节流，反序列化后恢复为该类型的默认值（`null` / `0` / `false`）。

### 为什么现代工程避免使用 Java 原生序列化

1. **严重的反序列化漏洞面（Gadget Chain）**：`ObjectInputStream.readObject()` 在解析不受信任的字节流时，会绕过正常构造器直接实例化类路径中**任意**实现了 `Serializable` 的类，并自动回调其 `readObject()`、`readResolve()`、`hashCode()` 等方法。攻击者只要利用项目依赖树中存在的可拼接利用链（如历史上的 Commons Collections、Spring/JDK 早期组件组合），就能在反序列化完成之前触发任意代码执行（RCE）。
2. **绕过不变量校验**：普通类的反序列化通过底层直接分配对象并填充字段，完全跳过构造器校验（JDK 16+ 的 `record` 是例外，JVM 强制经由其规范构造器重建实例）。
3. **跨语言与版本演进困难**：协议高度耦合 Java 类全限定名和字段结构，无法与其他语言互通，改包名或重构内部字段容易破坏既有持久化数据或 RPC 兼容。

### 给旧程序加上 `ObjectInputFilter`

如果因历史包袱（如 RMI、旧版缓存或会话存储）暂时无法移除原生序列化，**绝不可对不受信任的输入直接调用未过滤的 `readObject()`**。JDK 9（JEP 290）提供了 `ObjectInputFilter`，可为流或整个 JVM 进程（JDK 17 JEP 415）配置严格的**类白名单、最大对象图深度与最大数组长度**。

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

**输出**

```text
restored : userId=u-1001, secretPin=null
blocked  : InvalidClassException (filter status: REJECTED)
```

### 交换数据时可选的格式

| 方案 | 编码形态 | 跨语言支持 | Schema 演化 | 典型适用场景 |
| :--- | :--- | :---: | :--- | :--- |
| **JSON（Jackson）** | 文本（可读） | 极好 | 字段增删宽容 | REST API、外部接口、配置文件、日志 |
| **Protocol Buffers（Protobuf）** | 紧凑二进制 | 极好 | 基于字段编号，前向/后向兼容强 | 微服务内部 RPC（gRPC）、高吞吐消息队列 |
| **Apache Avro / MessagePack** | 二进制 | 好 | Avro 支持显式 Schema 注册表 | 大数据流式存储（Kafka / Hadoop）、缓存紧凑编码 |
| **Java 原生序列化** | 绑定 JVM 二进制 | 仅限 JVM | 脆弱、存在反序列化 RCE 风险 | 仅限遗留系统维护，新项目不选用 |

## 注意事项

`clear()` 会重置读写位置，里面的旧字节还在。接收分批到达的消息时，如果末尾还剩半条记录，先用 `compact()` 保留未读部分，再把下一批字节接在后面。

同样的文件用不同编码打开，字节可以一模一样，看到的文字却不同。和其他程序交换文件时，把编码约定写进读写两端。

## 习题

??? question "习题 1　推演 `ByteBuffer` 指针状态变化"

    假设执行如下 `ByteBuffer` 操作序列，请写出每一步执行完后的 `position`、`limit` 和 `capacity` 值，以及最终读取出的字符串内容。

    1. `ByteBuffer buf = ByteBuffer.allocate(8);`
    2. `buf.put("HELLO".getBytes(StandardCharsets.US_ASCII));`
    3. `buf.flip();`
    4. `buf.get(); buf.get(); buf.get();`（读走 3 字节）
    5. `buf.compact();`
    6. `buf.put("!".getBytes(StandardCharsets.US_ASCII));`
    7. `buf.flip();`（随后将 `[position, limit)` 全部读出为 ASCII 字符串）

    ??? note "参考解答"

        | 步骤 | `position` | `limit` | `capacity` | 说明 |
        | :--- | :---: | :---: | :---: | :--- |
        | 1. `allocate(8)` | `0` | `8` | `8` | 初始写模式 |
        | 2. `put("HELLO")` | `5` | `8` | `8` | 写入 5 字节 `H E L L O` |
        | 3. `flip()` | `0` | `5` | `8` | 切至读模式，有效区间 `[0, 5)` |
        | 4. 连续 3 次 `get()` | `3` | `5` | `8` | 消费 `H E L`，剩余 `L O` 在 `[3, 5)` |
        | 5. `compact()` | `2` | `8` | `8` | 将未读的 `L O` 搬到 `[0, 2)`，切回写模式 |
        | 6. `put("!")` | `3` | `8` | `8` | 在下标 2 写入 `!`，内容为 `L O !` |
        | 7. `flip()` | `0` | `3` | `8` | 切至读模式，读出全部 3 字节为 `"LO!"` |

??? question "习题 2　用 NIO.2 `Files.walk` 与 `Files.lines` 实现目录代码行统计"

    编写一个独立程序。

    1. 在系统临时目录中创建包含多级子目录的测试目录树，放入 `.java`、`.md` 与 `.tmp` 文件；
    2. 使用 `Files.walk` 筛选出所有 `.java` 和 `.md` 普通文件，使用 `Files.lines` 统计每个文件非空行（`!line.isBlank()`）的数量，并按文件扩展名（`.java` / `.md`）汇总总非空行数；
    3. 严格通过 `try-with-resources` 关闭所有 `Files.walk` 和 `Files.lines` 返回的流，并在 `finally` 中完整清理临时目录。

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

        **输出**

        ```text
        non-blank lines : {.java=4, .md=2}
        ```

??? question "习题 3　对比 `record` 与普通类在反序列化不变量校验上的行为差异"

    假设有一个端口配置类型，要求端口必须在 `1..65535` 范围内，否则抛出 `IllegalArgumentException`。

    1. 为什么普通 `Serializable` 类即便在构造器里写了端口范围校验，反序列化被篡改的字节流时仍可能构造出 `port = -1` 的非法对象？
    2. 使用 JDK 16+ 的 `record` 实现 `Serializable` 后，反序列化该 `record` 会如何处理范围校验？请编写可运行程序验证 `record` 的规范构造器在反序列化时确实会被调用。

    ??? note "参考解答"

        1. 普通 `Serializable` 类反序列化时，JVM 会直接通过底层机制为目标类分配实例并按字节流中的字段值逐个赋值，**不会执行该类的构造器**（仅调用首个非 `Serializable` 父类的无参构造器），除非显式编写私有 `readObject(ObjectInputStream)` 手工复查不变量。
        2. 自 JDK 16 起，Java 对象序列化规范对 `record` 做了特殊加固：反序列化 `record` 时，JVM 强制通过其**规范构造器（Canonical Constructor）**传入解码后的组件值重建对象，从而保证构造器中的不变量校验永远不会被绕过。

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

        **输出**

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
