# Socket、TCP 消息边界与 UDP

本文介绍 Python 网络编程的底层套接字模型、TCP 字节流分帧协议、UDP 数据报边界与超时重试、非阻塞多路复用（`selectors`）以及高层 `asyncio` 流（Streams）的背压机制。示例基于 Python 3.14（标准库接口适用于 Python 3.12+）。

## 地址与套接字 { #socket }

套接字是进程与操作系统网络协议栈之间的通信端点。创建套接字时，地址族决定寻址空间与地址格式，套接字类型决定传输语义。

### 地址族：`AF_INET`、`AF_INET6` 与 `AF_UNIX`

| 地址族常量 | 寻址空间 | Python 地址参数格式 | 常见用途与特性 |
| :--- | :--- | :--- | :--- |
| `socket.AF_INET` | IPv4（32 位地址） | 二元组 `(host: str, port: int)`，如 `("127.0.0.1", 8080)` | 常规局域网与公网通信；`"0.0.0.0"` 监听本机所有 IPv4 网卡，`"127.0.0.1"` 仅限回环访问 |
| `socket.AF_INET6` | IPv6（128 位地址） | 四元组 `(host, port, flowinfo, scope_id)`，常用二元组简写 `("::1", 8080)` | 双栈与云原生网络；`"::"` 监听所有 IPv6 接口（是否同时接收 IPv4 映射地址受 `IPV6_V6ONLY` 控制） |
| `socket.AF_UNIX` | 本地文件路径或抽象命名空间 | 路径字符串或 `bytes`，如 `"/run/uvicorn.sock"` | 同机跨进程通信（类 Unix 及现代 Windows 10+ 支持 `SOCK_STREAM`）；绕过 TCP/IP 协议栈与路由，支持文件系统权限控制 |

当反向代理（如 Nginx）与同机部署的 Gunicorn / Uvicorn 进程通信，或客户端访问本机 Docker 守护进程（`/var/run/docker.sock`）、本地 PostgreSQL / Redis 实例时，优先使用 `AF_UNIX` 可以避免 TCP 握手、校验和与临时端口占用，并能直接通过 `chmod` / `chown` 控制访问权限。如果上次服务端异常退出残留了同名 `.sock` 文件，重新 `bind()` 前应先确认无活跃监听并安全清理旧路径。

### 套接字类型：`SOCK_STREAM` 与 `SOCK_DGRAM`

| 对比维度 | `socket.SOCK_STREAM`（TCP） | `socket.SOCK_DGRAM`（UDP） |
| :--- | :--- | :--- |
| 连接模型 | 面向连接：通信前需三次握手，断开需四次挥手，点对点一对一 | 无连接：无需握手，单个套接字可随时向多个目标地址收发数据 |
| 数据边界 | 无消息边界的连续字节流（Byte Stream），需应用层自行分帧 | 保留报文边界（Datagram），一次 `sendto` 对应对端一次 `recvfrom` |
| 可靠性与顺序 | 内核保证不丢、不重、按序到达（ACK、超时重传、序列号重排） | 尽力而为（Best-Effort），可能丢包、乱序或重复，无内核级重传 |
| 流控与拥塞控制 | 内置滑动窗口流控与 CUBIC / BBR 拥塞控制 | 无内置流控与拥塞控制，发送速率由应用层自行控制 |
| 首部开销与延迟 | 首部至少 20 字节，握手与队头阻塞带来额外延迟 | 首部固定 8 字节，无握手延迟，无传输层队头阻塞 |
| 典型上层协议 | HTTP/1.1、HTTP/2、TLS、SSH、PostgreSQL、Redis | DNS、HTTP/3（QUIC）、WebRTC、NTP、实时状态同步 |

### `SO_REUSEADDR` 与 `TIME_WAIT`

重启服务端进程时，经常遇到 `bind()` 抛出 `OSError: [Errno 98] Address already in use`（macOS 为 `Errno 48`）。原因在于 TCP 四次挥手的状态机：主动发起关闭（先发 `FIN`）的一方在发完最后一个 `ACK` 后，会进入 `TIME_WAIT` 状态并停留 `2 * MSL`（Linux 默认为 60 秒）。这一等待有两个目的：确保对端收到最后的 `ACK`（若丢失可响应对端重传的 `FIN`），以及让网络中残留的旧连接延迟报文自然过期，避免污染复用同一四元组的新连接。

默认情况下，本地端口只要还挂着处于 `TIME_WAIT` 的连接，内核就不允许新监听套接字再次 `bind` 该端口。因此 TCP 服务端通常在 `bind()` 之前设置 `SO_REUSEADDR`：

```python
import socket

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server_sock:
    # 必须在 bind() 之前设置 SO_REUSEADDR
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind(("127.0.0.1", 0))  # 端口 0 表示由内核分配可用临时端口
    server_sock.listen(128)
    print("监听地址:", server_sock.getsockname())
```

输出示例：

```text
监听地址: ('127.0.0.1', 58412)
```

> `SO_REUSEADDR` 在不同操作系统上的语义存在差异。在 POSIX 系统上，它主要用于允许绑定仍存在 `TIME_WAIT` 连接的端口（多进程共同监听同一端口则需要另行检查平台对 `SO_REUSEPORT` 的支持）；而在 Windows 上，开启 `SO_REUSEADDR` 甚至可能允许另一进程绑定正在活跃监听的端口，若要阻止端口被抢占应关注 Windows 专有的 `socket.SO_EXCLUSIVEADDRUSE`（标准库 `http.server` 与 `asyncio` 已做平台适配）。

### 协议无关解析 `getaddrinfo()` 与网络字节序

旧代码常调用 `socket.gethostbyname(hostname)`，但该函数仅支持 IPv4，在纯 IPv6 或双栈环境中会失效，也无法同时返回端口和套接字类型。现代网络程序应统一使用 `socket.getaddrinfo()` 解析候选地址；客户端建立 TCP 连接时则可直接调用高层函数 `socket.create_connection()`，它内部会遍历 `getaddrinfo()` 返回的 IPv6 / IPv4 候选列表依次尝试连接：

```python
import socket

infos = socket.getaddrinfo(
    host="127.0.0.1",
    port=8080,
    family=socket.AF_UNSPEC,     # 同时接纳 IPv4 与 IPv6
    type=socket.SOCK_STREAM,     # 仅筛选 TCP 流式套接字
)

for family, socktype, proto, canonname, sockaddr in infos:
    print(f"family={family.name}, type={socktype.name}, sockaddr={sockaddr}")
```

输出：

```text
family=AF_INET, type=SOCK_STREAM, sockaddr=('127.0.0.1', 8080)
```

在不同 CPU 架构之间传输多字节二进制整数（如端口号、帧长度）时，必须约定统一的**字节序（Endianness）**：

- **主机字节序**：主流 x86_64 与 ARM64 处理器采用**小端序（Little-Endian）**，低有效字节位于低地址（`0x12345678` 存储为 `78 56 34 12`）。
- **网络字节序（RFC 1700）**：TCP/IP 协议簇统一规定采用**大端序（Big-Endian）**，高有效字节先传输（`12 34 56 78`）。

`socket` 模块保留了 C 风格的 `htons()` / `htonl()` / `ntohs()` / `ntohl()`，但在 Python 中更推荐使用 [05 流式 I/O 与序列化](05-io-streams-and-serialization.md) 介绍的 `struct` 模块，并以格式前缀 `!`（网络大端序、标准字节大小且无填充对齐）打包和解包协议头：

```python
import struct
import sys

value = 0x12345678
net_bytes = struct.pack("!I", value)  # !I: 网络大端序 4 字节无符号整数 (uint32)
unpacked = struct.unpack("!I", net_bytes)[0]

print("主机字节序:", sys.byteorder)
print("网络字节序十六进制:", net_bytes.hex(" "))
print("解包还原:", hex(unpacked))
```

输出：

```text
主机字节序: little
网络字节序十六进制: 12 34 56 78
解包还原: 0x12345678
```

## TCP 字节流与消息分帧 { #tcp-framing }

### 为什么 TCP 没有“消息边界”

常被称作“TCP 粘包 / 拆包”的现象并不是协议缺陷。TCP 向应用层提供的抽象本来就是一条有序、无结构的**连续字节流**，而非独立的报文序列。由于内核发送端的 Nagle 合并算法、链路层 MSS 分段、网卡 TSO / GRO 卸载以及接收端缓冲区排队，发送方调用两次 `sendall()` 写入的数据，接收方在 `recv(4096)` 中可能一次合并读出，也可能在任意字节位置被拆成多次返回：

```mermaid
flowchart LR
    subgraph Sender["发送方应用"]
        S1["sendall(b'MsgA') (4B)"]
        S2["sendall(b'MessageB') (8B)"]
    end

    subgraph KernelPipe["TCP 字节流管道 (无消息边界)"]
        Stream["M | s | g | A | M | e | s | s | a | g | e | B"]
    end

    subgraph Receiver["接收方 recv(4096) 可能的切分结果"]
        R1["合并读取: b'MsgAMessageB'"]
        R2["跨界切分: b'MsgAMe' 与 b'ssageB'"]
        R3["分段到达: b'Ms' 与 b'gAMessageB'"]
    end

    S1 --> Stream
    S2 --> Stream
    Stream --> R1
    Stream --> R2
    Stream --> R3
```

本地低负载测试中看似每次 `recv()` 都正好读到一条完整 JSON，只是消息体极小且发送间隔大于 RTT 带来的巧合。应用程序必须在字节流之上自行约定分帧规则。

下面用一段纯内存循环演示 1 字节长度前缀协议如何处理跨块切分：每条消息首字节为载荷长度（上限 255 字节），随后紧跟对应数量的字节。三条输入块故意将第一条消息的尾部和第二条消息的长度头混在同一块中：

```python
buf = bytearray()
for chunk in [b"\x03a", b"bc\x02", b"de"]:
    buf.extend(chunk)
    while buf and len(buf) >= 1 + buf[0]:
        end = 1 + buf[0]
        print("收到完整消息:", bytes(buf[1:end]))
        del buf[:end]
    print("剩余暂存字节数:", len(buf))

if buf:
    raise EOFError("流结束时仍有未收全的消息")
```

输出：

```text
剩余暂存字节数: 2
收到完整消息: b'abc'
剩余暂存字节数: 1
收到完整消息: b'de'
剩余暂存字节数: 0
```

第一块只有长度 `3` 和首字节 `a`，必须暂存等待；第二块到达后取出完整的 `b'abc'`，缓冲区还留有下一条消息的长度字节 `\x02`；第三块到达后取出 `b'de'`，缓冲区归零。如果提前去掉最后一块，循环结束后 `buf` 非空，即可准确识别连接中途截断。

### `send`、`sendall`、`recv` 与半关闭契约

直接操作 TCP 套接字时，必须遵守以下读写约定：

1. **`sock.send(data)` 允许部分写入**：当内核发送缓冲区剩余空间小于 `len(data)` 时，`send()` 只拷入部分字节并返回实际写入的字节数，不会报错。忽略返回值会导致尾部数据静默丢失。
2. **阻塞模式发送完整字节串应使用 `sock.sendall(data)`**：它在 C 层循环切片发送，直到全部字节写入内核缓冲区或发生超时/断开异常（非阻塞模式下不应调用 `sendall()`）。
3. **`sock.recv(bufsize)` 的 `bufsize` 是读取上限，返回 `b""` 表示对端 EOF**：只要内核接收缓冲区有至少 1 字节可读，`recv(4096)` 就会立即返回当前可用数据。只有当对端调用 `close()` 或 `shutdown(socket.SHUT_WR)` 发送了 `FIN`，且本端把剩余数据全部读完后，`recv()` 才会返回 `b""`。若连接正常但暂时无数据，阻塞 `recv()` 会等待，非阻塞模式则抛出 `BlockingIOError`，绝不会用 `b""` 表示“暂时没数据”。循环读取时漏写 `if not chunk: break` 会导致对端断开后出现 100% CPU 死循环。
4. **TCP 半关闭（`sock.shutdown(socket.SHUT_WR)`）**：TCP 是全双工信道，读写方向相互独立。`sock.close()` 会同时关闭双向并释放本地描述符；调用 `sock.shutdown(socket.SHUT_WR)` 则只向对端发送 `FIN` 表明不再写入，同时保留读方向继续收完服务端返回的剩余响应，之后再关闭套接字。

### 三种常见分帧方案与 4 字节长度前缀实战

| 分帧方案 | 编码规则 | 代表协议 | 特点与取舍 |
| :--- | :--- | :--- | :--- |
| 定长帧 | 每条消息固定 `N` 字节，不足补齐 | 传统报盘、固定遥测帧 | 解析简单，但短消息浪费带宽，难以承载变长数据 |
| 分隔符帧 | 使用特殊字节序列（如 `\r\n`、`\n`）界定结尾 | HTTP/1.1 头部、SMTP、NDJSON | 文本可读性好；载荷若含分隔符需转义，且需扫描边界并限制最大行长 |
| 长度前缀帧 | 固定长度头部（如 4 字节大端 `uint32`）声明后续载荷长度 | HTTP/2、gRPC、PostgreSQL、Kafka、Redis Bulk String | 二进制安全无需转义，可提前校验长度并一次性预分配缓冲区 |

工程实现长度前缀分帧时，需要处理好两个边界条件：

- **单帧长度上限（`MAX_FRAME_SIZE`）**：在分配缓冲区前校验解码出来的长度，防止恶意或错位字节流发送 `0xFFFFFFFF`（4 GiB）导致内存耗尽。
- **区分帧边界处的正常关闭与半包截断**：读取 4 字节帧头的第 1 字节即读到 `b""` 时，说明对端在消息边界正常关闭，返回 `None`；如果在帧头中途或载荷中途遇到 `b""`，则说明消息被截断，应抛出 `EOFError`。
- **使用 `recv_into()` 减少拷贝**：配合预分配 `bytearray` 与 `memoryview` 切片直接原地接收字节，避免反复拼接小块 `bytes`。

下面在本地回环（`127.0.0.1` + 随机端口 `0`）运行完整的 4 字节大端长度前缀服务端与客户端，连续发送 20 条大小悬殊的消息（包含 128 KiB 大包）并利用 `shutdown(socket.SHUT_WR)` 完成半关闭：

```python
import json
import socket
import struct
import threading
from typing import Any

# 4 字节网络大端序无符号整数 (!I)
HEADER_STRUCT = struct.Struct("!I")
# 单帧最大载荷 16 MiB，防御异常长度头导致 OOM
MAX_FRAME_SIZE = 16 * 1024 * 1024


def recv_exact(sock: socket.socket, num_bytes: int) -> bytes:
    """从流式套接字精确读取 num_bytes 字节；中途遇到 EOF 抛出 EOFError。"""
    if num_bytes < 0:
        raise ValueError(f"num_bytes 不能为负数: {num_bytes}")
    if num_bytes == 0:
        return b""

    buf = bytearray(num_bytes)
    view = memoryview(buf)
    read_so_far = 0

    while read_so_far < num_bytes:
        n = sock.recv_into(view[read_so_far:], num_bytes - read_so_far)
        if n == 0:
            raise EOFError(
                f"连接中途断开：期望 {num_bytes} 字节，仅收到 {read_so_far} 字节"
            )
        read_so_far += n

    return bytes(buf)


def send_frame(sock: socket.socket, payload: bytes) -> None:
    """按 [4B 大端长度头 + payload] 封帧并完整发送。"""
    length = len(payload)
    if length > MAX_FRAME_SIZE:
        raise ValueError(f"载荷 {length} B 超出上限 {MAX_FRAME_SIZE} B")
    sock.sendall(HEADER_STRUCT.pack(length) + payload)


def recv_frame(sock: socket.socket) -> bytes | None:
    """读取完整一帧；若在帧边界遇到正常 EOF 返回 None。"""
    first = sock.recv(1)
    if first == b"":
        return None

    rest_header = recv_exact(sock, HEADER_STRUCT.size - 1)
    (payload_len,) = HEADER_STRUCT.unpack(first + rest_header)

    if payload_len > MAX_FRAME_SIZE:
        raise ValueError(f"非法帧长度: {payload_len} B > {MAX_FRAME_SIZE} B")

    return recv_exact(sock, payload_len)


def run_framing_demo() -> None:
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind(("127.0.0.1", 0))
    server_sock.listen(8)
    host, port = server_sock.getsockname()

    def server_worker() -> None:
        with server_sock:
            conn, _ = server_sock.accept()
            with conn:
                while (raw := recv_frame(conn)) is not None:
                    req: dict[str, Any] = json.loads(raw.decode("utf-8"))
                    resp = {"seq": req["seq"], "echo_size": len(req["body"])}
                    send_frame(conn, json.dumps(resp).encode("utf-8"))

    t = threading.Thread(target=server_worker, daemon=True)
    t.start()

    with socket.create_connection((host, port), timeout=5.0) as client_sock:
        expected_sizes: list[int] = []
        for seq in range(20):
            body = "X" * (131072 if seq % 5 == 0 else seq * 3 + 1)
            expected_sizes.append(len(body))
            msg = json.dumps({"seq": seq, "body": body}).encode("utf-8")
            send_frame(client_sock, msg)

        # 半关闭写方向，通知服务端请求已发完，继续读完剩余响应
        client_sock.shutdown(socket.SHUT_WR)

        received_sizes: list[int] = []
        while (reply_bytes := recv_frame(client_sock)) is not None:
            reply = json.loads(reply_bytes.decode("utf-8"))
            received_sizes.append(reply["echo_size"])

    t.join(timeout=2.0)
    print(
        "消息总数:", len(received_sizes),
        "全部一致:", received_sizes == expected_sizes,
        "最大单帧:", max(received_sizes),
    )


if __name__ == "__main__":
    run_framing_demo()
```

输出：

```text
消息总数: 20 全部一致: True 最大单帧: 131072
```

## UDP 数据报与超时重试 { #udp }

### 报文边界、MTU 分片与缓冲区截断

UDP 保留数据报边界，不需要应用层做字节流分帧，但传输层不提供可靠性、顺序和去重保证。在实际工程中（如健康探测、StatsD 指标上报、DNS 查询或内网服务发现），需要处理三个关键限制：

1. **控制单包大小以避开 IP 分片（MTU 限制）**：UDP 首部 16 位长度字段理论最大载荷为 `65535 - 20(IPv4 头) - 8(UDP 头) = 65507` 字节，但标准以太网 MTU 为 `1500` 字节，扣除头部后仅剩 `1472` 字节（经过 PPPoE、VPN 隧道或 IPv6 时安全载荷更小）。超过路径 MTU 会触发 IP 分片，而只要丢失任意一片，整个 UDP 数据报就会被接收端内核丢弃。现代协议（如 QUIC、DNS EDNS0）通常将单个 UDP 载荷控制在 `1200 ~ 1400` 字节以内。
2. **`recvfrom(bufsize)` 缓冲区不能小于预期报文**：与 TCP 把多余字节留待下次 `recv()` 不同，如果 UDP 对端发来 500 字节而本端调用 `recvfrom(100)`，多出的 400 字节会被内核直接截断丢弃（在 Windows 上还会抛出 `OSError: [WinError 10040] WSAEMSGSIZE`）。一般应传入 `2048` 或 `65535`。
3. **应用层自行维护请求 ID、超时与重试**：UDP 丢包不会触发连接错误，阻塞的 `recvfrom()` 会一直等待。客户端应配置 `settimeout()` 并在报文中携带 `req_id`，重发后过滤掉上一轮迟到的旧响应。

### 本地回环 UDP 请求与重试示例

```python
import json
import socket
import threading
from typing import Any

MAX_UDP_PAYLOAD = 1200  # 控制在公网安全 MTU 范围内，避免 IP 分片


def udp_echo_server(sock: socket.socket, stop_event: threading.Event) -> None:
    sock.settimeout(0.2)
    while not stop_event.is_set():
        try:
            datagram, client_addr = sock.recvfrom(2048)
        except TimeoutError:
            continue

        req = json.loads(datagram.decode("utf-8"))
        resp = {"req_id": req["req_id"], "result": req["metric"].upper()}
        sock.sendto(json.dumps(resp).encode("utf-8"), client_addr)


def udp_request_with_retry(
    server_addr: tuple[str, int],
    metric: str,
    timeout_sec: float = 0.3,
    max_retries: int = 3,
) -> dict[str, Any]:
    req_id = 1001
    payload = json.dumps({"req_id": req_id, "metric": metric}).encode("utf-8")
    if len(payload) > MAX_UDP_PAYLOAD:
        raise ValueError(f"UDP 载荷 ({len(payload)} B) 超过安全上限 {MAX_UDP_PAYLOAD} B")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
        cli.settimeout(timeout_sec)
        for attempt in range(1, max_retries + 1):
            cli.sendto(payload, server_addr)
            try:
                while True:
                    raw, _ = cli.recvfrom(2048)
                    resp: dict[str, Any] = json.loads(raw.decode("utf-8"))
                    # 校验 req_id，丢弃迟到的旧响应
                    if resp.get("req_id") == req_id:
                        return resp
            except TimeoutError:
                if attempt == max_retries:
                    raise TimeoutError(f"UDP 请求经 {max_retries} 次尝试仍超时") from None

    raise RuntimeError("unreachable")


def run_udp_demo() -> None:
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv_sock.bind(("127.0.0.1", 0))
    server_addr = srv_sock.getsockname()

    stop_evt = threading.Event()
    worker = threading.Thread(target=udp_echo_server, args=(srv_sock, stop_evt), daemon=True)
    worker.start()

    try:
        reply = udp_request_with_retry(server_addr, metric="cpu.load.1m")
        print("UDP 响应:", reply)
    finally:
        stop_evt.set()
        worker.join(timeout=1.0)
        srv_sock.close()


if __name__ == "__main__":
    run_udp_demo()
```

输出：

```text
UDP 响应: {'req_id': 1001, 'result': 'CPU.LOAD.1M'}
```

## 非阻塞 I/O、多路复用与 asyncio 流 { #socketio-selectors-asyncio-streams }

### 阻塞、超时与非阻塞三种模式

同一个套接字可以通过 `setblocking()` 或 `settimeout()` 在三种模式间切换：

| 模式 | 设置方式 | 内核缓冲未就绪时的行为 | 适用场景 |
| :--- | :--- | :--- | :--- |
| 阻塞模式（默认） | `setblocking(True)` 或 `settimeout(None)` | 无限期挂起当前线程，直到有数据可读、有空间可写或对端关闭 | 极简一次性脚本（生产环境需配超时，否则半开死连接会长期挂死线程） |
| 超时阻塞模式 | `settimeout(5.0)`（正浮点数秒） | 最多等待指定秒数，超时抛出内置 `TimeoutError`（Python 3.10+ 已将 `socket.timeout` 合并为 `TimeoutError` 的别名） | 同步客户端、线程池驱动与受控 RPC |
| 非阻塞模式 | `setblocking(False)`（等价于 `settimeout(0.0)`） | 立即返回；若当前无法读写，抛出 `BlockingIOError`（对应 `EAGAIN` / `EWOULDBLOCK`） | 配合 `selectors` 或 `asyncio` 事件循环处理多连接并发 |

在非阻塞套接字上调用 `connect((host, port))` 时，由于 TCP 三次握手至少需要一个 RTT，调用会立即抛出 `BlockingIOError`（`EINPROGRESS`）。这表示内核已在后台发起握手；当该套接字在多路复用器中首次触发 `EVENT_WRITE` 且 `getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0` 时，说明连接建立成功。

### `selectors.DefaultSelector` 单线程多路复用

如果只是把大量套接字设为非阻塞并在循环里反复调用 `recv()`，空闲时会造成 100% CPU 忙等。I/O 多路复用的思路是由操作系统内核同时监控所有文件描述符，只在真正就绪时唤醒进程并返回就绪集合。

标准库 `selectors.DefaultSelector` 会自动选用当前平台的高效多路复用后端：

- **Linux**：`EpollSelector`（基于 `epoll`，复杂度 `O(就绪数)`）
- **macOS / BSD**：`KqueueSelector`（基于 `kqueue`，复杂度 `O(就绪数)`）
- **Windows**：`SelectSelector`（基于 `select`）

就绪通知只代表“可以尝试读写”，并不保证一条完整消息已经到达，因此每个连接都需要维护自己的缓冲和待发送状态。下面实现一个单线程多客户端回显服务骨架：

```python
from dataclasses import dataclass, field
import selectors
import socket


@dataclass
class ConnState:
    addr: tuple[str, int]
    out_buf: bytearray = field(default_factory=bytearray)


class SingleThreadReactorServer:
    """基于 selectors.DefaultSelector 的单线程多路复用服务端。"""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.sel = selectors.DefaultSelector()
        self.listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listen_sock.bind((host, port))
        self.listen_sock.listen(128)
        self.listen_sock.setblocking(False)
        self.address: tuple[str, int] = self.listen_sock.getsockname()

        # data=None 标识监听套接字
        self.sel.register(self.listen_sock, selectors.EVENT_READ, data=None)

    def _accept(self, sock: socket.socket) -> None:
        conn, addr = sock.accept()
        conn.setblocking(False)
        # 初始只注册 EVENT_READ，待有写缓冲时再开启 EVENT_WRITE
        self.sel.register(conn, selectors.EVENT_READ, data=ConnState(addr=addr))

    def _service_connection(self, key: selectors.SelectorKey, mask: int) -> None:
        sock: socket.socket = key.fileobj  # type: ignore[assignment]
        state: ConnState = key.data

        if mask & selectors.EVENT_READ:
            try:
                chunk = sock.recv(4096)
            except BlockingIOError:
                chunk = None
            except ConnectionResetError:
                self._close_conn(sock)
                return

            if chunk == b"":
                self._close_conn(sock)
                return
            if chunk:
                state.out_buf.extend(chunk.upper())
                self.sel.modify(sock, selectors.EVENT_READ | selectors.EVENT_WRITE, data=state)

        if (mask & selectors.EVENT_WRITE) and state.out_buf:
            try:
                # 非阻塞模式下使用 send() 按内核可用空间分批写入
                sent = sock.send(state.out_buf)
                del state.out_buf[:sent]
            except BlockingIOError:
                pass
            except BrokenPipeError:
                self._close_conn(sock)
                return

            # 待发缓冲清空后立即取消 EVENT_WRITE，防止 select 空转
            if not state.out_buf:
                self.sel.modify(sock, selectors.EVENT_READ, data=state)

    def _close_conn(self, sock: socket.socket) -> None:
        self.sel.unregister(sock)
        sock.close()

    def poll_once(self, timeout: float = 0.1) -> None:
        for key, mask in self.sel.select(timeout=timeout):
            if key.data is None:
                self._accept(key.fileobj)  # type: ignore[arg-type]
            else:
                self._service_connection(key, mask)

    def close(self) -> None:
        for key in list(self.sel.get_map().values()):
            self.sel.unregister(key.fileobj)
            key.fileobj.close()  # type: ignore[union-attr]
        self.sel.close()
```

> 使用 `selectors` 时不要给空写缓冲的连接常驻注册 `EVENT_WRITE`。只要内核发送缓冲区未满（绝大多数时间都是如此），`EVENT_WRITE` 就会立刻就绪，导致 `sel.select()` 每次瞬间返回、线程空转占满 100% CPU。正确做法是平时只监听 `EVENT_READ`，仅当 `out_buf` 非空时通过 `modify()` 加上 `EVENT_WRITE`，排空后立刻切回只监听 `EVENT_READ`。

### 高层 `asyncio` Streams 与写背压

直接维护 `selectors` 状态机涉及大量显式缓冲切片和状态切换。结合 [09 异步编程与 asyncio 结构化并发](09-asyncio-and-structured-concurrency.md)，`asyncio` 在底层封装了 `DefaultSelector` 与非阻塞套接字，通过 `asyncio.start_server()` 和 `asyncio.open_connection()` 提供高层协程流对象 `(StreamReader, StreamWriter)`：

| 核心操作 | 常用写法 | 行为说明与注意点 |
| :--- | :--- | :--- |
| 精确读取定长字节 | `data = await reader.readexactly(n)` | 不足 `n` 字节即遇到 EOF 时抛出 `asyncio.IncompleteReadError`；`exc.partial` 保存已读部分，长度为 `0` 表示帧边界正常 EOF |
| 按行读取 | `line = await reader.readline()` | 读至 `\n`，默认单行上限 `limit=64 KiB`，超限抛出 `asyncio.LimitOverrunError` |
| 写入并施加背压 | `writer.write(b)` 后紧跟 `await writer.drain()` | `write()` 是普通同步方法，仅将数据追加到用户态缓冲；必须配合 `drain()` 控制积压 |
| 关闭连接 | `writer.close()` 后紧跟 `await writer.wait_closed()` | `close()` 只发起异步关闭；`wait_closed()` 等待底层传输与缓冲彻底清理，避免 `ResourceWarning` |

`writer.write(chunk)` 之所以设计为同步函数而另设 `await writer.drain()`，核心在于实现**写背压（Backpressure）**。假设服务端以高速生成数据流，而客户端处于弱网只能慢速消费：若只调用 `writer.write()` 而不调用 `await writer.drain()`，无法进入内核缓冲区的数据会无限堆积在 Python 进程的用户态缓冲区中，短时间内就会引发 OOM。

```mermaid
sequenceDiagram
    participant Coro as "业务协程 (Producer)"
    participant Writer as "StreamWriter 用户态缓冲"
    participant Loop as "asyncio 事件循环与内核 Socket"

    Coro->>Writer: "writer.write(chunk) (缓冲超过高水位 64 KiB)"
    Writer->>Writer: "触发 pause_writing() 标记暂停"
    Coro->>Writer: "await writer.drain()"
    Note over Coro,Writer: "协程挂起让出事件循环，暂停继续生产"
    Loop-->>Writer: "对端消费数据，缓冲降至低水位 16 KiB 以下"
    Writer->>Writer: "触发 resume_writing() 恢复写入"
    Writer-->>Coro: "drain() 返回，协程继续下一轮写入"
```

缓冲未达到高水位线（默认 `64 KiB`）时，`await writer.drain()` 开销极低；一旦超线，当前协程会暂停执行，直到积压降到低水位线（默认 `16 KiB`）以下再恢复。

下面用 `asyncio` Streams 重写 4 字节大端长度前缀服务端与客户端，配合 Python 3.11+ 的 `asyncio.timeout()` 为每次读帧设置空闲超时：

```python
import asyncio
import struct

HEADER = struct.Struct("!I")
MAX_FRAME = 16 * 1024 * 1024


async def async_send_frame(writer: asyncio.StreamWriter, payload: bytes) -> None:
    if len(payload) > MAX_FRAME:
        raise ValueError(f"载荷超限: {len(payload)}")
    writer.write(HEADER.pack(len(payload)) + payload)
    await writer.drain()


async def async_recv_frame(reader: asyncio.StreamReader) -> bytes | None:
    try:
        header_bytes = await reader.readexactly(HEADER.size)
    except asyncio.IncompleteReadError as exc:
        if len(exc.partial) == 0:
            return None  # 帧边界正常 EOF
        raise EOFError(f"帧头截断：仅收到 {len(exc.partial)} 字节") from exc

    (length,) = HEADER.unpack(header_bytes)
    if length > MAX_FRAME:
        raise ValueError(f"非法帧长度: {length}")

    try:
        return await reader.readexactly(length)
    except asyncio.IncompleteReadError as exc:
        raise EOFError(f"载荷截断：期望 {length} 字节，仅收到 {len(exc.partial)} 字节") from exc


async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            # 单次读帧设置空闲超时，防止 Slowloris 慢连接长期占用资源
            async with asyncio.timeout(10.0):
                frame = await async_recv_frame(reader)
            if frame is None:
                break
            await async_send_frame(writer, b"ACK:" + frame)
    finally:
        writer.close()
        await writer.wait_closed()


async def main() -> None:
    server = await asyncio.start_server(handle_client, host="127.0.0.1", port=0)
    host, port = server.sockets[0].getsockname()[:2]

    async with server:
        reader, writer = await asyncio.open_connection(host, port)
        try:
            replies: list[bytes] = []
            for i in range(3):
                await async_send_frame(writer, f"task-{i}".encode("utf-8"))
                reply = await async_recv_frame(reader)
                if reply is not None:
                    replies.append(reply)
            print("收到的响应:", replies)
        finally:
            writer.close()
            await writer.wait_closed()


if __name__ == "__main__":
    asyncio.run(main())
```

输出：

```text
收到的响应: [b'ACK:task-0', b'ACK:task-1', b'ACK:task-2']
```

## 习题

??? question "习题 1：实现带魔数、版本号与 CRC32 校验的二进制协议编解码器"

    基于 `struct` 与 `zlib.crc32` 编写编码函数 `encode_packet(version: int, payload: bytes) -> bytes` 与流式解码函数 `decode_packet_from_stream(stream: io.BufferedIOBase) -> tuple[int, bytes] | None`，要求如下：

    1. 固定 11 字节网络字节序（`!`）帧头：`magic`（2 字节固定为 `b"KM"`，`2s`）、`version`（1 字节无符号整数 `B`）、`length`（4 字节无符号整数 `I`，上限 `4 MiB`）、`crc32`（4 字节无符号整数 `I`，对 `payload` 计算 `zlib.crc32(payload)`）。
    2. 在帧起始处遇到 EOF 返回 `None`；遇到魔数不符、长度超限、流截断或 CRC32 校验失败时分别抛出清晰的异常。

    ??? note "参考解答"

        使用预编译的 `struct.Struct("!2sBII")`（`2 + 1 + 4 + 4 = 11` 字节）处理定长帧头。解码时先读 1 字节以区分帧边界正常 EOF 与半包截断；核对魔数和长度上限后再精确读取载荷并比对 CRC32：

        ```python
        import io
        import struct
        import zlib

        MAGIC = b"KM"
        MAX_PACKET_LEN = 4 * 1024 * 1024
        PACKET_HEADER = struct.Struct("!2sBII")


        class ProtocolError(ValueError):
            """协议格式、魔数或校验和异常。"""


        def _read_exact(stream: io.BufferedIOBase, n: int) -> bytes:
            chunks: list[bytes] = []
            remaining = n
            while remaining > 0:
                chunk = stream.read(remaining)
                if not chunk:
                    raise EOFError(f"流中途截断：还需 {remaining} 字节")
                chunks.append(chunk)
                remaining -= len(chunk)
            return b"".join(chunks)


        def encode_packet(version: int, payload: bytes) -> bytes:
            if not (0 <= version <= 255):
                raise ValueError("version 必须在 0..255 范围内")
            if len(payload) > MAX_PACKET_LEN:
                raise ProtocolError(f"载荷长度超限: {len(payload)}")
            checksum = zlib.crc32(payload)
            return PACKET_HEADER.pack(MAGIC, version, len(payload), checksum) + payload


        def decode_packet_from_stream(stream: io.BufferedIOBase) -> tuple[int, bytes] | None:
            first = stream.read(1)
            if not first:
                return None

            header_bytes = first + _read_exact(stream, PACKET_HEADER.size - 1)
            magic, version, length, expected_crc = PACKET_HEADER.unpack(header_bytes)

            if magic != MAGIC:
                raise ProtocolError(f"非法协议魔数: {magic!r}")
            if length > MAX_PACKET_LEN:
                raise ProtocolError(f"单帧长度超限: {length}")

            payload = _read_exact(stream, length)
            actual_crc = zlib.crc32(payload)
            if actual_crc != expected_crc:
                raise ProtocolError(
                    f"CRC32 校验失败：期望 {expected_crc:#010x}，实际 {actual_crc:#010x}"
                )
            return version, payload


        wire = encode_packet(1, b"hello") + encode_packet(2, b"")
        buf = io.BytesIO(wire)
        print(decode_packet_from_stream(buf))
        print(decode_packet_from_stream(buf))
        print(decode_packet_from_stream(buf))

        corrupted = bytearray(encode_packet(1, b"transfer:100"))
        corrupted[-1] ^= 0xFF
        try:
            decode_packet_from_stream(io.BytesIO(bytes(corrupted)))
        except ProtocolError as err:
            print("拦截损坏帧:", err)
        ```

        输出：

        ```text
        (1, b'hello')
        (2, b'')
        None
        拦截损坏帧: CRC32 校验失败：期望 0x0261f179，实际 0x2f631ef4
        ```

??? question "习题 2：用 `socket.socketpair()` 与 `selectors` 完成单线程非阻塞双向传输"

    编写函数 `transfer_via_selector(lines: list[bytes]) -> list[bytes]`：创建一对非阻塞匿名连通套接字 `socket.socketpair()`，在同一个 `selectors.DefaultSelector` 循环中同时驱动发送端 `sock_w`（按 `\n` 拼接后每次最多写出 512 字节，写空后立即注销写监听并关闭发送 EOF）与接收端 `sock_r`（每次最多读 256 字节，读到 EOF 后关闭并还原行列表）。

    ??? note "参考解答"

        使用独立发送缓冲 `out_buf` 与接收缓冲 `in_buf`，`sock_w` 排空缓冲后立刻 `unregister` 并 `close()`，既避免 `EVENT_WRITE` 空转，又向 `sock_r` 发送 EOF 终止循环：

        ```python
        import selectors
        import socket


        def transfer_via_selector(lines: list[bytes]) -> list[bytes]:
            sock_w, sock_r = socket.socketpair()
            sock_w.setblocking(False)
            sock_r.setblocking(False)

            out_buf = bytearray(b"\n".join(lines) + (b"\n" if lines else b""))
            in_buf = bytearray()

            with selectors.DefaultSelector() as sel:
                sel.register(sock_r, selectors.EVENT_READ, data="reader")
                if out_buf:
                    sel.register(sock_w, selectors.EVENT_WRITE, data="writer")
                else:
                    sock_w.close()

                eof_reached = False
                while not eof_reached:
                    for key, mask in sel.select(timeout=1.0):
                        if key.data == "writer" and (mask & selectors.EVENT_WRITE):
                            sent = sock_w.send(out_buf[:512])
                            del out_buf[:sent]
                            if not out_buf:
                                sel.unregister(sock_w)
                                sock_w.close()
                        elif key.data == "reader" and (mask & selectors.EVENT_READ):
                            chunk = sock_r.recv(256)
                            if chunk == b"":
                                sel.unregister(sock_r)
                                sock_r.close()
                                eof_reached = True
                            else:
                                in_buf.extend(chunk)

            return bytes(in_buf).splitlines() if in_buf else []


        sample = [f"msg-{i}-{'A' * 300}".encode("ascii") for i in range(6)]
        restored = transfer_via_selector(sample)
        print("还原行数:", len(restored), "完全匹配:", restored == sample)
        ```

        输出：

        ```text
        还原行数: 6 完全匹配: True
        ```

??? question "习题 3：基于 `asyncio` Streams 编写带限流与超时的行协议处理器"

    编写异步处理器 `bounded_kv_handler(reader, writer, store, sem, idle_timeout=2.0)`，处理以 `\n` 分隔的 UTF-8 命令：

    - `SET <key> <value>`：写入 `store` 并回复 `OK\n`
    - `GET <key>`：存在回复 `VALUE <val>\n`，不存在回复 `NOT_FOUND\n`
    - `QUIT`：回复 `BYE\n` 后断开

    要求使用 `asyncio.Semaphore` 限制并发连接数，使用 `asyncio.timeout(idle_timeout)` 保护每次 `readline()`（超时回复 `ERR timeout\n` 并断开），每次写出后调用 `await writer.drain()`，并在 `finally` 中完成 `writer.close()` 与 `await writer.wait_closed()`。

    ??? note "参考解答"

        通过 `async with sem:` 控制并发槽位，所有分支统一在 `finally` 中关闭写入流，并借助 `socket.socketpair()` 在内存中完成端到端交互验证：

        ```python
        import asyncio
        import socket


        async def bounded_kv_handler(
            reader: asyncio.StreamReader,
            writer: asyncio.StreamWriter,
            store: dict[str, str],
            sem: asyncio.Semaphore,
            idle_timeout: float = 2.0,
        ) -> None:
            async with sem:
                try:
                    while True:
                        try:
                            async with asyncio.timeout(idle_timeout):
                                raw_line = await reader.readline()
                        except TimeoutError:
                            writer.write(b"ERR timeout\n")
                            await writer.drain()
                            break

                        if not raw_line:
                            break

                        parts = raw_line.decode("utf-8").rstrip("\r\n").split(" ", 2)
                        cmd = parts[0].upper()

                        if cmd == "SET" and len(parts) == 3:
                            store[parts[1]] = parts[2]
                            resp = b"OK\n"
                        elif cmd == "GET" and len(parts) == 2:
                            val = store.get(parts[1])
                            resp = f"VALUE {val}\n".encode("utf-8") if val is not None else b"NOT_FOUND\n"
                        elif cmd == "QUIT":
                            writer.write(b"BYE\n")
                            await writer.drain()
                            break
                        else:
                            resp = b"ERR invalid_command\n"

                        writer.write(resp)
                        await writer.drain()
                finally:
                    writer.close()
                    await writer.wait_closed()


        async def demo() -> None:
            s_srv, s_cli = socket.socketpair()
            srv_reader, srv_writer = await asyncio.open_connection(sock=s_srv)
            cli_reader, cli_writer = await asyncio.open_connection(sock=s_cli)

            store: dict[str, str] = {}
            sem = asyncio.Semaphore(100)

            async with asyncio.TaskGroup() as tg:
                tg.create_task(bounded_kv_handler(srv_reader, srv_writer, store, sem))
                cli_writer.write(b"SET lang Python3.14\nGET lang\nGET missing\nQUIT\n")
                await cli_writer.drain()

                replies = [await cli_reader.readline() for _ in range(4)]
                cli_writer.close()
                await cli_writer.wait_closed()

            print([r.decode().strip() for r in replies])


        asyncio.run(demo())
        ```

        输出：

        ```text
        ['OK', 'VALUE Python3.14', 'NOT_FOUND', 'BYE']
        ```

## 参考资料

- [Python 官方文档：`socket` — 底层网络接口](https://docs.python.org/3/library/socket.html)
- [Python 官方文档：Socket Programming HOWTO](https://docs.python.org/3/howto/sockets.html)
- [Python 官方文档：`selectors` — 高级 I/O 多路复用](https://docs.python.org/3/library/selectors.html)
- [Python 官方文档：`asyncio` Streams（流）](https://docs.python.org/3/library/asyncio-stream.html)
- [Python 官方文档：`struct` — 二进制数据打包与解包](https://docs.python.org/3/library/struct.html)
