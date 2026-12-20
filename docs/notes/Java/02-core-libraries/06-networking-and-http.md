# 网络编程与 HttpClient

Java 标准库在网络通信层面提供了从传输层套接字到应用层 HTTP 的完整抽象，涵盖传统阻塞 I/O（`Socket`、`DatagramSocket`）、基于 `Selector` 的非阻塞多路复用，以及标准库内置的 `java.net.http.HttpClient`。本文以 JDK 21 LTS 为基准，结合协议语义和连接管理细节梳理各类 API 的适用范围与工程边界（`HttpClient` 自 JDK 11 起成为标准模块，并在 JDK 21 中实现了 `AutoCloseable`）。

常规业务调用外部 HTTP 接口通常只需直接使用 `HttpClient`；但涉及自定义二进制协议、长连接网关或底层网络排障时，仍需要清楚 TCP 字节流分帧、UDP 数据报截断与非阻塞事件循环的运作方式。

## Java 网络模型演进与选型

在不同并发规模与协议层次下，JDK 提供的三类网络 API 各有定位：

| 抽象层 | 核心 API | 线程与 I/O 模型 | 适用场景 |
| :--- | :--- | :--- | :--- |
| 传统 BIO | `ServerSocket`、`Socket`、`DatagramSocket` | 每连接一线程，阻塞等待内核缓冲区就绪 | 协议简单、工具脚本，或在 **JDK 21 虚拟线程**下承载高并发常规业务连接 |
| NIO 多路复用 | `Selector`、`ServerSocketChannel`、`SocketChannel`、`ByteBuffer` | 单线程或少量 Reactor 线程轮询大量非阻塞连接 | 自定义底层协议网关、需要精细控制内存与背压（生产环境通常选用 Netty） |
| 标准 HTTP 客户端 | `java.net.http.HttpClient`（JDK 11+） | 内部基于 NIO + `CompletableFuture`，对外暴露同步与异步接口 | 绝大多数 HTTP/1.1、HTTP/2 与 WebSocket 服务调用 |

> 无论采用哪种 I/O 模型，套接字写操作返回只表示字节已拷贝进本机内核发送缓冲区，并不代表对端已经读到或处理完毕。数据是否成功交付应用层，始终需要依赖上层协议的显式确认机制。

## TCP 阻塞通信与消息分帧

### TCP 字节流边界与分帧协议

TCP 是面向连接的**可靠字节流（Byte Stream）**协议，传输层本身不维护应用层消息边界。工程中常说的“粘包”与“拆包”，并不是 TCP 的故障，而是应用层误把单次 `InputStream.read()` 的返回值当成一条完整消息：

- **粘包（合并）**：发送端连续写入多条短消息时，字节可能被合并进同一个 TCP 报文段，或者先后到达接收端内核缓冲区，接收端一次 `read()` 就会同时读出多条消息的内容。
- **拆包（拆分）**：单条大消息超过 MSS（最大报文段长度）或受对端通告窗口限制时，会被拆成多个报文段到达，接收端一次 `read()` 只能拿到半条消息。

因此，在原始 TCP 连接上传输结构化数据时，应用层必须事先约定**分帧协议（Framing）**：

| 分帧方式 | 协议格式 | 优点 | 工程注意点 |
| :--- | :--- | :--- | :--- |
| 定长帧 | 每条消息固定 `N` 字节，不足补齐 | 解析最简单 | 浪费带宽，不适合变长载荷 |
| 分隔符帧 | 末尾附加 `\r\n` 等特殊标记（如 HTTP 头、Redis RESP） | 人类可读，便于抓包调试 | 正文若含分隔符需要转义，且须逐字节扫描边界 |
| **长度前缀帧** | 固定字节头（如 4 字节大端 `int`）+ 精确长度的载荷 | 支持任意二进制载荷、解析高效无需转义 | 必须校验最大帧长上限，防止异常报文声明 `2 GB` 长度触发 `OutOfMemoryError` |

> 长度前缀记录的必须是编码后的字节数（如 UTF-8 编码后的 `payload.length`），不能直接写入 `String.length()`。消息包含中文等多字节字符时，`String.length()` 返回的是 UTF-16 代码单元数而非 UTF-8 字节数；接收方按该值读取会在一个汉字中间提前截断，不仅造成乱码，还会使后续所有帧的边界整体错位。

### 长度前缀 TCP 通信示例

下面在本地回环地址演示典型的“连续写入合并发送 + 长度前缀准确拆帧”：客户端连续写入三条包含中文与 ASCII 文本的消息后再统一 `flush()`，服务端通过 `DataInputStream.readInt()` 与 `readFully()` 还原三条独立消息。Socket 与流均放在 `try-with-resources` 中关闭（详见 [异常体系与资源管理](../01-language-basics/06-exceptions-and-assertions.md)），并设置 `setSoTimeout(...)` 避免对端无响应时读线程永久挂起：

```java title="TcpLengthPrefixedDemo.java"
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

public class TcpLengthPrefixedDemo {
    private static final int MAX_FRAME_BYTES = 64 * 1024;

    static void writeFrame(DataOutputStream out, String message) throws IOException {
        byte[] payload = message.getBytes(StandardCharsets.UTF_8);
        // 写入 UTF-8 字节长度，而不是 message.length()
        out.writeInt(payload.length);
        out.write(payload);
    }

    static String readFrame(DataInputStream in) throws IOException {
        int len = in.readInt();
        if (len < 0 || len > MAX_FRAME_BYTES) {
            throw new IOException("Invalid frame length: " + len);
        }
        byte[] payload = new byte[len];
        in.readFully(payload);
        return new String(payload, StandardCharsets.UTF_8);
    }

    public static void main(String[] args) throws Exception {
        InetAddress loopback = InetAddress.getLoopbackAddress();
        try (ServerSocket server = new ServerSocket(0, 16, loopback)) {
            int port = server.getLocalPort();

            Thread serverThread = Thread.ofVirtual().start(() -> {
                try (Socket client = server.accept();
                     DataInputStream in = new DataInputStream(client.getInputStream());
                     DataOutputStream out = new DataOutputStream(client.getOutputStream())) {
                    client.setSoTimeout(3000);
                    while (true) {
                        String msg;
                        try {
                            msg = readFrame(in);
                        } catch (EOFException eof) {
                            break;
                        }
                        writeFrame(out, "ACK:" + msg);
                        out.flush();
                    }
                } catch (IOException e) {
                    System.err.println("Server error: " + e.getMessage());
                }
            });

            try (Socket socket = new Socket(loopback, port);
                 DataOutputStream out = new DataOutputStream(socket.getOutputStream());
                 DataInputStream in = new DataInputStream(socket.getInputStream())) {
                socket.setSoTimeout(3000);
                // 连续写入三条消息再统一 flush，模拟 TCP 合并发送场景
                writeFrame(out, "订单-1001");
                writeFrame(out, "PAY-2002");
                writeFrame(out, "DONE");
                out.flush();

                for (int i = 0; i < 3; i++) {
                    System.out.println("Received frame " + (i + 1) + ": " + readFrame(in));
                }
            }
            serverThread.join();
        }
    }
}
```

输出：

```text
Received frame 1: ACK:订单-1001
Received frame 2: ACK:PAY-2002
Received frame 3: ACK:DONE
```

如果协议要求半关闭（客户端发完所有请求后通知对端输入结束，但仍需继续读取服务端响应），应调用 `socket.shutdownOutput()` 发送 FIN 报文，而不能直接关闭 `OutputStream`——关闭流会连带关闭整个 `Socket`。

## UDP 无连接通信：`DatagramSocket`

与 TCP 相对，UDP 是**无连接、面向数据报（Message-Oriented）**的传输协议，使用 `DatagramSocket` 与 `DatagramPacket` 编程时需关注以下特征：

- **保留消息边界**：发送方一次 `send(DatagramPacket)` 对应接收方一次 `receive(DatagramPacket)`，不会发生粘包；但如果接收缓冲区小于报文实际载荷，超出部分会被**静默截断**。
- **不保证可靠与有序**：数据报可能丢失、乱序或重复到达，适合 DNS 查询、指标上报、实时音视频等容忍少量丢包、追求低延迟的场景；若同时需要可靠性，一般交由上层协议（如 QUIC）实现。
- **MTU 与分片风险**：以太网标准 MTU 为 1500 字节，扣除 IP 头与 UDP 头后局域网单包载荷上限约 1472 字节。跨公网通信建议将单包控制在 **508 字节以内**，避免触发 IP 分片后任意一片丢失即导致整包作废。
- **复用 `DatagramPacket` 的长度重置**：`receive(packet)` 成功后会把 `packet` 的内部长度改写为本次实际收到的字节数。下一次循环复用同一个 `DatagramPacket` 之前，必须显式调用 `packet.setLength(buf.length)`，否则后续更长的数据报会按上一包的短长度被截断。

```java title="UdpDatagramDemo.java"
import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;

public class UdpDatagramDemo {
    public static void main(String[] args) throws Exception {
        InetAddress loopback = InetAddress.getLoopbackAddress();
        try (DatagramSocket server = new DatagramSocket(0, loopback)) {
            int port = server.getLocalPort();
            server.setSoTimeout(3000);

            Thread serverThread = Thread.ofVirtual().start(() -> {
                byte[] buf = new byte[512];
                DatagramPacket packet = new DatagramPacket(buf, buf.length);
                try {
                    for (int i = 0; i < 2; i++) {
                        // 复用 DatagramPacket 接收前必须重置缓冲区长度，防止被上一包截断
                        packet.setLength(buf.length);
                        server.receive(packet);
                        String msg = new String(
                                packet.getData(), packet.getOffset(), packet.getLength(), StandardCharsets.UTF_8);
                        byte[] reply = ("ECHO:" + msg).getBytes(StandardCharsets.UTF_8);
                        DatagramPacket resp = new DatagramPacket(
                                reply, reply.length, packet.getAddress(), packet.getPort());
                        server.send(resp);
                    }
                } catch (IOException e) {
                    System.err.println("UDP server error: " + e.getMessage());
                }
            });

            try (DatagramSocket client = new DatagramSocket(0, loopback)) {
                client.setSoTimeout(3000);
                byte[] recvBuf = new byte[512];
                DatagramPacket recvPacket = new DatagramPacket(recvBuf, recvBuf.length);

                for (String text : new String[]{"PING", "HELLO-UDP-DATAGRAM"}) {
                    byte[] data = text.getBytes(StandardCharsets.UTF_8);
                    client.send(new DatagramPacket(data, data.length, loopback, port));

                    recvPacket.setLength(recvBuf.length);
                    client.receive(recvPacket);
                    String reply = new String(
                            recvPacket.getData(), recvPacket.getOffset(), recvPacket.getLength(),
                            StandardCharsets.UTF_8);
                    System.out.println("Sent [" + text + "] -> Received [" + reply + "]");
                }
            }
            serverThread.join();
        }
    }
}
```

输出：

```text
Sent [PING] -> Received [ECHO:PING]
Sent [HELLO-UDP-DATAGRAM] -> Received [ECHO:HELLO-UDP-DATAGRAM]
```

## NIO `Selector` 多路复用模型

### 多路复用核心机制

在基于平台线程的传统 BIO 模型中，每个连接独占一条操作系统线程，数万条空闲长连接会占用可观的线程栈内存并带来频繁的上下文切换。`java.nio.channels.Selector` 封装了操作系统的 I/O 多路复用系统调用（Linux 为 `epoll`，macOS 为 `kqueue`，Windows 为 `WEPoll`），使单个事件循环线程可以同时监听成千上万个非阻塞通道（`ServerSocketChannel`、`SocketChannel`）。

```mermaid
flowchart TD
    S["Selector.select() 阻塞等待内核事件"] -->|"至少一个通道就绪"| K["遍历 selectedKeys() 集合"]
    K -->|"必须调用 iter.remove()"| D{"判断 SelectionKey 事件类型"}
    D -->|"OP_ACCEPT"| A["server.accept() 后设为非阻塞, 注册 OP_READ"]
    D -->|"OP_READ"| R["ch.read(ByteBuffer)"]
    R -->|"返回 -1 (对端关闭)"| C["调用 ch.close() 自动取消注册"]
    R -->|"返回 > 0"| P["flip() 解析完整帧, 未完整部分 compact() 留存"]
    D -->|"OP_WRITE (仅发送缓冲区满时注册)"| W["写出剩余 ByteBuffer, 写完立即取消 OP_WRITE"]
    A --> S
    C --> S
    P --> S
    W --> S
```

编写 `Selector` 事件循环时，以下几个环节容易引发 CPU 空转或数据损坏：

1. **手动移除已处理 Key**：`Selector` 只会向 `selectedKeys()` 集合追加就绪事件，处理完成后不会自动清除。遗漏 `it.remove()` 会导致下一轮循环反复处理旧事件。
2. **正确处理 EOF（`read() == -1`）**：对端正常关闭连接后，该通道会持续处于可读状态且 `read()` 始终返回 `-1`。若不立即调用 `channel.close()` 取消注册，`select()` 将立即返回，引发 CPU 100% 空转。
3. **按需注册 `OP_WRITE`**：内核发送缓冲区大多数时候都有空闲空间，常驻监听 `OP_WRITE` 会使 `select()` 每次都不阻塞而立刻返回。正确做法是直接调用 `channel.write(buf)`，仅当仍有 `buf.hasRemaining()`（说明发送缓冲区暂时写满）时才将剩余数据挂到 `SelectionKey.attachment()` 并临时注册 `OP_WRITE`，写完后立刻撤销该兴趣位。
4. **半包缓冲管理**：在需要分帧的真实协议中，每条连接应维护独立的读缓冲区；消费完已到达的完整帧后调用 `buffer.compact()` 保留尚未拼齐的残余字节，而不能调用 `clear()` 丢弃未消费数据。

### 单线程 `Selector` 回显服务端示例

```java title="NioSelectorEchoDemo.java"
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.ByteBuffer;
import java.nio.channels.SelectionKey;
import java.nio.channels.Selector;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.concurrent.atomic.AtomicBoolean;

public class NioSelectorEchoDemo {
    static String sendAndRead(InetSocketAddress addr, String message) throws IOException {
        try (SocketChannel client = SocketChannel.open(addr)) {
            ByteBuffer out = ByteBuffer.wrap(message.getBytes(StandardCharsets.UTF_8));
            while (out.hasRemaining()) {
                client.write(out);
            }
            ByteBuffer in = ByteBuffer.allocate(128);
            int n = client.read(in);
            in.flip();
            return new String(in.array(), 0, n, StandardCharsets.UTF_8);
        }
    }

    public static void main(String[] args) throws Exception {
        InetAddress loopback = InetAddress.getLoopbackAddress();
        AtomicBoolean running = new AtomicBoolean(true);

        try (Selector selector = Selector.open();
             ServerSocketChannel server = ServerSocketChannel.open()) {
            server.bind(new InetSocketAddress(loopback, 0));
            server.configureBlocking(false);
            server.register(selector, SelectionKey.OP_ACCEPT);
            InetSocketAddress addr = (InetSocketAddress) server.getLocalAddress();

            Thread loopThread = new Thread(() -> {
                ByteBuffer buffer = ByteBuffer.allocate(256);
                try {
                    while (running.get()) {
                        selector.select();
                        Iterator<SelectionKey> it = selector.selectedKeys().iterator();
                        while (it.hasNext()) {
                            SelectionKey key = it.next();
                            it.remove(); // 必须手动移除已处理事件，避免重复触发
                            if (!key.isValid()) {
                                continue;
                            }
                            if (key.isAcceptable()) {
                                SocketChannel ch = server.accept();
                                if (ch != null) {
                                    ch.configureBlocking(false);
                                    ch.register(selector, SelectionKey.OP_READ);
                                }
                            } else if (key.isReadable()) {
                                SocketChannel ch = (SocketChannel) key.channel();
                                buffer.clear();
                                int read = ch.read(buffer);
                                if (read == -1) {
                                    ch.close(); // 对端关闭，必须关闭通道以取消注册
                                    continue;
                                }
                                buffer.flip();
                                String req = StandardCharsets.UTF_8.decode(buffer).toString();
                                ByteBuffer resp = ByteBuffer.wrap(
                                        ("NIO:" + req).getBytes(StandardCharsets.UTF_8));
                                while (resp.hasRemaining()) {
                                    ch.write(resp);
                                }
                            }
                        }
                    }
                } catch (IOException e) {
                    if (running.get()) {
                        System.err.println("Selector loop error: " + e.getMessage());
                    }
                }
            }, "nio-reactor");
            loopThread.start();

            System.out.println("Client 1 -> " + sendAndRead(addr, "alpha"));
            System.out.println("Client 2 -> " + sendAndRead(addr, "beta"));

            running.set(false);
            selector.wakeup();
            loopThread.join();
        }
    }
}
```

输出：

```text
Client 1 -> NIO:alpha
Client 2 -> NIO:beta
```

> 上例省略了消息分帧与写队列管理，仅用于展示 `Selector` 的事件分发循环。用于长期运行的生产服务时，还需为每条连接维护独立的读缓冲、待写队列、空闲超时和慢客户端背压控制；工程选型时应结合协议复杂度与吞吐目标，在 JDK 21 虚拟线程阻塞 I/O、原生 `Selector` 与 Netty 之间做好权衡。

## 标准 `java.net.http.HttpClient`（JDK 11+ / JDK 21）

### 核心组件与连接复用原则

JDK 11 引入的 `java.net.http.HttpClient`（JEP 321）替代了设计陈旧且仅支持 HTTP/1.1 的 `HttpURLConnection`。整套 API 围绕三个不可变或线程安全的核心对象组织：

- **`HttpClient`**：客户端主体，内部持有连接池、NIO `SelectorManager` 线程、Cookie 管理器、SSLContext 与任务执行器。
- **`HttpRequest`**：不可变请求对象，通过 `BodyPublishers` 提供字符串、字节数组、文件、输入流或自定义发布者作为请求体。
- **`HttpResponse<T>`**：响应对象，由调用方传入 `BodyHandlers`（如 `ofString()`、`ofByteArray()`、`ofFile(path)`、`ofInputStream()`、`discarding()`）决定如何消费响应体。

```mermaid
flowchart LR
    APP["业务代码 (单例 HttpClient)"] -->|"send() 同步 / sendAsync() 异步"| REQ["不可变 HttpRequest"]
    REQ -->|"查找可复用连接"| POOL["内部连接池 (HTTP/1.1 Keep-Alive / HTTP/2 多路复用)"]
    POOL -->|"未命中则建连 (受 connectTimeout 约束)"| NET["NIO SelectorManager + SocketChannel"]
    NET -->|"响应流到达 (整体受 request.timeout 约束)"| BH["BodyHandler 消费完整响应体"]
    BH -->|"消费完毕后归还连接"| POOL
```

自 **JDK 21** 起，`HttpClient` 实现了 `AutoCloseable`，并提供 `close()`、`shutdown()`、`shutdownNow()` 与 `awaitTermination(...)` 方法。不过服务端应用不应在每次请求时新建一个 `HttpClient` 并用 `try-with-resources` 关闭——每个实例都会启动独立的内部线程与连接池，频繁创建和销毁会丧失 TCP/TLS 连接复用，在高并发下甚至可能耗尽文件描述符与线程资源。合理的做法是在应用生命周期内维护为共享单例，只在应用优雅停机或短生命周期命令行程序退出前关闭。

### 超时分层、协议协商与状态码处理

| 维度 | 配置方式 / 机制 | 关键行为与工程注意点 |
| :--- | :--- | :--- |
| 建连超时 | `HttpClient.newBuilder().connectTimeout(Duration)` | 仅约束 TCP 握手及必要代理连接耗时，超时抛出 `HttpConnectTimeoutException` |
| 单次请求超时 | `HttpRequest.newBuilder().timeout(Duration)` | 约束等待响应的时间；若使用流式响应体（如 `ofInputStream()`），还需单独控制后续流读取耗时 |
| 协议版本 | `.version(HttpClient.Version.HTTP_2)`（默认） | HTTPS 下通过 TLS ALPN 自动协商 `h2`；明文 `http://` 会附带 `Upgrade: h2c` 头，若明确下游只支持 HTTP/1.1（如部分老旧内网网关），显式指定 `Version.HTTP_1_1` 可省去升级尝试 |
| 连接复用前提 | 必须完整消费响应体 | `ofString()`、`ofByteArray()`、`discarding()` 会自动读完响应体并归还连接；使用 `ofInputStream()` 若未读至 EOF 或未关闭流，底层连接会被丢弃而无法复用 |
| HTTP 状态码 | `response.statusCode()` | `4xx`/`5xx` 属于协议层正常完成的响应，不会抛出异常；网络故障、超时或协议解析错误才会抛出 `IOException` |

> 调用方需要区分“收到错误状态码”和“传输层失败”两种结果：服务端返回 `404` 或 `503` 时，`client.send(...)` 会正常返回 `HttpResponse` 对象，业务代码必须主动检查 `statusCode()`；而发生连接超时或响应超时时，调用会直接抛出 `HttpConnectTimeoutException` 或 `HttpTimeoutException`，根本不会产生 `HttpResponse`。

### 同步、异步、超时与错误状态示例

下面借助 JDK 内置模块 `jdk.httpserver`（`com.sun.net.httpserver.HttpServer`）在本地回环启动一个轻量测试服务，验证 `HttpClient` 的同步 `GET`/`POST`、`sendAsync()` 并发请求、`503` 状态检查与 `HttpTimeoutException` 捕获：

```java title="HttpClientSyncAsyncDemo.java"
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executors;

public class HttpClientSyncAsyncDemo {
    static void writeText(com.sun.net.httpserver.HttpExchange ex, int status, String body)
            throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().set("Content-Type", "text/plain; charset=utf-8");
        ex.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(bytes);
        }
    }

    public static void main(String[] args) throws Exception {
        InetAddress loopback = InetAddress.getLoopbackAddress();
        HttpServer server = HttpServer.create(new InetSocketAddress(loopback, 0), 0);
        server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());

        server.createContext("/api/echo", ex -> {
            String method = ex.getRequestMethod();
            String query = ex.getRequestURI().getQuery();
            String reqBody = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            writeText(ex, 200, "method=" + method + ", query=" + query + ", body=" + reqBody);
        });
        server.createContext("/api/slow", ex -> {
            try {
                Thread.sleep(250);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            writeText(ex, 200, "ok");
        });
        server.createContext("/api/unavailable", ex -> writeText(ex, 503, "service busy"));

        server.start();
        String baseUrl = "http://127.0.0.1:" + server.getAddress().getPort();

        // 生产环境应将 HttpClient 作为单例复用，此处仅在短生命周期程序退出前关闭（JDK 21）
        try (HttpClient client = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(Duration.ofSeconds(2))
                .followRedirects(HttpClient.Redirect.NORMAL)
                .build()) {

            // 1. 同步 GET
            HttpRequest getReq = HttpRequest.newBuilder(URI.create(baseUrl + "/api/echo?item=book"))
                    .timeout(Duration.ofSeconds(2))
                    .header("Accept", "text/plain")
                    .GET()
                    .build();
            HttpResponse<String> getResp = client.send(getReq, HttpResponse.BodyHandlers.ofString());
            System.out.println("GET   " + getResp.statusCode() + " (" + getResp.version() + "): " + getResp.body());

            // 2. 同步 POST
            HttpRequest postReq = HttpRequest.newBuilder(URI.create(baseUrl + "/api/echo"))
                    .timeout(Duration.ofSeconds(2))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString("{\"qty\":2}"))
                    .build();
            HttpResponse<String> postResp = client.send(postReq, HttpResponse.BodyHandlers.ofString());
            System.out.println("POST  " + postResp.statusCode() + ": " + postResp.body());

            // 3. 异步并发请求（sendAsync 返回 CompletableFuture）
            List<CompletableFuture<HttpResponse<String>>> futures = List.of("a", "b").stream()
                    .map(k -> HttpRequest.newBuilder(URI.create(baseUrl + "/api/echo?k=" + k))
                            .timeout(Duration.ofSeconds(2))
                            .GET()
                            .build())
                    .map(req -> client.sendAsync(req, HttpResponse.BodyHandlers.ofString()))
                    .toList();
            CompletableFuture.allOf(futures.toArray(CompletableFuture[]::new)).join();
            for (CompletableFuture<HttpResponse<String>> f : futures) {
                HttpResponse<String> r = f.join();
                System.out.println("ASYNC " + r.statusCode() + ": " + r.body());
            }

            // 4. 5xx 不会抛异常，需主动检查 statusCode
            HttpRequest errReq = HttpRequest.newBuilder(URI.create(baseUrl + "/api/unavailable"))
                    .timeout(Duration.ofSeconds(2))
                    .GET()
                    .build();
            HttpResponse<String> errResp = client.send(errReq, HttpResponse.BodyHandlers.ofString());
            System.out.println("5xx status: " + errResp.statusCode() + ", body=" + errResp.body());

            // 5. 请求超时抛出 HttpTimeoutException
            HttpRequest slowReq = HttpRequest.newBuilder(URI.create(baseUrl + "/api/slow"))
                    .timeout(Duration.ofMillis(60))
                    .GET()
                    .build();
            try {
                client.send(slowReq, HttpResponse.BodyHandlers.ofString());
            } catch (HttpTimeoutException e) {
                System.out.println("Timeout caught: " + e.getClass().getSimpleName());
            }
        } finally {
            server.stop(0);
        }
    }
}
```

输出：

```text
GET   200 (HTTP_1_1): method=GET, query=item=book, body=
POST  200: method=POST, query=null, body={"qty":2}
ASYNC 200: method=GET, query=k=a, body=
ASYNC 200: method=GET, query=k=b, body=
5xx status: 503, body=service busy
Timeout caught: HttpTimeoutException
```

### 重试策略与异步回调隔离

在生产服务中接入 `HttpClient` 时，通常还需要明确以下运行约束：

- **幂等性与退避重试**：发起重试前先确认目标操作具备幂等性（如只读 `GET` 或携带幂等键的写接口）。重试需要限制最大次数与总超时预算，采用指数退避并叠加随机抖动，防止下游恢复瞬间涌入同步重试流量；收到 `429` 或 `503` 时优先尊重响应头中的 `Retry-After`，而 `400`、`401`、`404` 等客户端参数或资源缺失错误不应重试。
- **异步回调中的阻塞隔离**：`sendAsync()` 默认将回调提交到客户端内部共享的执行器。如果后续链式处理包含数据库访问、磁盘 I/O 或耗时计算，应通过带独立执行器参数的 `thenApplyAsync(fn, executor)` 切走，避免占满回调线程池影响其他请求。
- **妥善消费响应体**：只检查状态码或响应头时，直接使用 `BodyHandlers.discarding()` 让底层自动排空并归还连接；采用 `BodyHandlers.ofInputStream()` 读取大响应时，务必读完或通过 `try-with-resources` 关闭流，避免连接泄漏。

## 习题

??? question "习题 1：识别原始 TCP 读写中的粘包与内存放大漏洞"

    某自定义 TCP 服务端用如下两段代码分别读取客户端消息，请指出各自在生产环境中的严重缺陷，并说明修复方法：

    ```java
    // 写法 A：直接按单次 read 转换字符串
    byte[] buf = new byte[4096];
    int n = in.read(buf);
    String message = new String(buf, 0, n, StandardCharsets.UTF_8);

    // 写法 B：带长度前缀但未做边界校验
    int len = dataIn.readInt();
    byte[] payload = new byte[len];
    dataIn.readFully(payload);
    ```

    ??? note "参考解答"

        1. **写法 A 的问题**：
           - 未处理 `n == -1`（对端关闭连接时把 `-1` 传入 `String` 构造器会抛出 `StringIndexOutOfBoundsException`）。
           - TCP 是字节流，单次 `read()` 可能只收到半条消息（甚至把一个多字节 UTF-8 中文字符拦腰截断产生乱码），也可能把连续两条消息合并在一起返回。
           - 修复方式：定义明确的分帧协议（如长度前缀或分隔符帧），循环读取直到拼齐完整一帧后再按 UTF-8 解码。
        2. **写法 B 的问题**：
           - 无条件信任外部传入的 `len`。异常或恶意客户端发送负值会触发 `NegativeArraySizeException`，发送接近 `Integer.MAX_VALUE`（2 GiB）的值会直接尝试分配超大数组，引发 `OutOfMemoryError`。
           - 修复方式：在分配数组前校验 `len < 0 || len > MAX_FRAME_BYTES`，超出上限立即断开连接并记录告警。

??? question "习题 2：定位 NIO `Selector` 循环导致 CPU 100% 空转的原因"

    下面是一段简化的 `Selector` 事件循环，上线后一旦有客户端连接并断开，该线程 CPU 立即飙升至 100%。请找出其中的全部缺陷：

    ```java
    while (true) {
        selector.select();
        for (SelectionKey key : selector.selectedKeys()) {
            if (key.isAcceptable()) {
                SocketChannel ch = server.accept();
                ch.configureBlocking(false);
                ch.register(selector, SelectionKey.OP_READ | SelectionKey.OP_WRITE);
            } else if (key.isReadable()) {
                SocketChannel ch = (SocketChannel) key.channel();
                ByteBuffer buf = ByteBuffer.allocate(1024);
                int n = ch.read(buf);
                if (n > 0) {
                    handle(buf);
                }
            }
        }
    }
    ```

    ??? note "参考解答"

        这段代码同时存在三处典型的 NIO 空转缺陷：

        1. **未从 `selectedKeys()` 移除已处理事件**：使用增强 `for` 循环遍历且未通过 `Iterator.remove()` 删除当前 `key`，下一轮循环即使没有新事件到达，旧的 `SelectionKey` 仍留在集合中反复触发。
        2. **常驻注册 `OP_WRITE`**：新连接建立时就注册了 `OP_READ | OP_WRITE`，而 Socket 内核发送缓冲区大多数时间处于可写状态，导致 `selector.select()` 每次都不阻塞、立即返回，形成死循环空转。`OP_WRITE` 只应在一次 `write()` 未能写完数据时临时注册，写出完毕立刻取消。
        3. **忽略 `read() == -1`（对端关闭）**：客户端关闭连接后，通道会持续报告可读且 `ch.read(buf)` 不断返回 `-1`。代码只处理了 `n > 0`，未在 `n == -1` 时调用 `ch.close()`，导致 `Selector` 持续将已关闭通道作为就绪事件返回。

??? question "习题 3：编写带超时与指数退避重试的幂等 `HttpClient` GET 封装"

    基于 `java.net.http.HttpClient` 编写 `getWithRetry(HttpClient client, URI uri, int maxAttempts)` 方法，满足以下要求：

    - 每次请求设置明确的请求超时；
    - 仅在发生 `IOException` 或收到 `429`、`502`、`503`、`504` 时按指数退避重试；
    - 收到 `200` 或 `400`/`404` 等非瞬时状态码时立即返回，不消耗多余重试次数；
    - 说明为何 `HttpClient` 参数应由外部作为单例传入，而不是在方法内部每次新建。

    ??? note "参考解答"

        `HttpClient` 内部封装了连接池与 `SelectorManager` 线程，由调用方作为长生命周期单例传入才能跨请求复用 TCP/TLS 连接，并避免频繁创建和销毁后台线程。下面用本地 `HttpServer` 模拟前两次返回 `503`、第三次恢复 `200`，同时验证 `404` 不触发重试：

        ```java title="Exercise3HttpRetryDemo.java"
        import com.sun.net.httpserver.HttpServer;
        import java.io.IOException;
        import java.io.OutputStream;
        import java.net.InetAddress;
        import java.net.InetSocketAddress;
        import java.net.URI;
        import java.net.http.HttpClient;
        import java.net.http.HttpRequest;
        import java.net.http.HttpResponse;
        import java.nio.charset.StandardCharsets;
        import java.time.Duration;
        import java.util.Set;
        import java.util.concurrent.atomic.AtomicInteger;

        public class Exercise3HttpRetryDemo {
            private static final Set<Integer> RETRYABLE_STATUS = Set.of(429, 502, 503, 504);

            static HttpResponse<String> getWithRetry(HttpClient client, URI uri, int maxAttempts)
                    throws IOException, InterruptedException {
                HttpRequest req = HttpRequest.newBuilder(uri)
                        .timeout(Duration.ofSeconds(2))
                        .GET()
                        .build();
                long backoffMs = 20;
                for (int attempt = 1; attempt <= maxAttempts; attempt++) {
                    try {
                        HttpResponse<String> resp = client.send(req, HttpResponse.BodyHandlers.ofString());
                        if (!RETRYABLE_STATUS.contains(resp.statusCode()) || attempt == maxAttempts) {
                            return resp;
                        }
                    } catch (IOException e) {
                        if (attempt == maxAttempts) {
                            throw e;
                        }
                    }
                    Thread.sleep(backoffMs);
                    backoffMs *= 2;
                }
                throw new IllegalStateException("Unreachable");
            }

            public static void main(String[] args) throws Exception {
                AtomicInteger flakyHits = new AtomicInteger();
                AtomicInteger missingHits = new AtomicInteger();
                HttpServer server = HttpServer.create(
                        new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);

                server.createContext("/flaky", ex -> {
                    int n = flakyHits.incrementAndGet();
                    int code = (n < 3) ? 503 : 200;
                    byte[] body = (code == 200 ? "recovered" : "busy").getBytes(StandardCharsets.UTF_8);
                    ex.sendResponseHeaders(code, body.length);
                    try (OutputStream os = ex.getResponseBody()) {
                        os.write(body);
                    }
                });
                server.createContext("/missing", ex -> {
                    missingHits.incrementAndGet();
                    byte[] body = "not found".getBytes(StandardCharsets.UTF_8);
                    ex.sendResponseHeaders(404, body.length);
                    try (OutputStream os = ex.getResponseBody()) {
                        os.write(body);
                    }
                });

                server.start();
                String baseUrl = "http://127.0.0.1:" + server.getAddress().getPort();
                try (HttpClient client = HttpClient.newBuilder()
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(2))
                        .build()) {
                    HttpResponse<String> r1 = getWithRetry(client, URI.create(baseUrl + "/flaky"), 4);
                    HttpResponse<String> r2 = getWithRetry(client, URI.create(baseUrl + "/missing"), 4);
                    System.out.println("/flaky   -> status=" + r1.statusCode()
                            + ", body=" + r1.body() + ", attempts=" + flakyHits.get());
                    System.out.println("/missing -> status=" + r2.statusCode()
                            + ", body=" + r2.body() + ", attempts=" + missingHits.get());
                } finally {
                    server.stop(0);
                }
            }
        }
        ```

        输出：

        ```text
        /flaky   -> status=200, body=recovered, attempts=3
        /missing -> status=404, body=not found, attempts=1
        ```

        生产环境中建议在指数退避基础上再叠加少量随机抖动，避免下游故障恢复瞬间被大量客户端同时重击。

## 参考资料

- [JDK 21 API: `java.net.http.HttpClient`](https://docs.oracle.com/en/java/javase/21/docs/api/java.net.http/java/net/http/HttpClient.html)
- [JDK 21 API: `java.nio.channels.Selector`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/nio/channels/Selector.html)
- [JDK 21 API: `java.net.Socket` & `java.net.DatagramSocket`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/net/package-summary.html)
- [JEP 321: HTTP Client (Standard)](https://openjdk.org/jeps/321)
- [JDK 21 API: `jdk.httpserver`](https://docs.oracle.com/en/java/javase/21/docs/api/jdk.httpserver/com/sun/net/httpserver/HttpServer.html)
