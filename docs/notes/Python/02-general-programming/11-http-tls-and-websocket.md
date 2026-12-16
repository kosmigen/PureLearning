# HTTP 客户端、TLS 与流式通信

本文介绍 Python 中的 TLS 证书链与主机名校验、HTTP 客户端生命周期管理（标准库 `urllib.request` 与现代第三方库 `httpx`）、大文件分块下载与 SSE 流式解析，以及 WebSocket 全双工会话。标准库示例基于 Python 3.14（适用于 Python 3.12+），第三方示例按需注明 `httpx` 与 `websockets` 依赖。

## TLS 握手与证书验证 { #tls-ssl-ssl }

HTTPS 通信不仅依赖加密，还依赖身份验证。如果客户端只建立加密通道而不核验服务端证书，中间人攻击者可以分别与客户端和目标服务器完成握手，从而解密并篡改全部流量。

### 证书信任链、SNI 与主机名校验（SAN）

TLS 身份验证依赖 X.509 证书信任链（Chain of Trust）与主机名绑定：

```mermaid
flowchart LR
    Root["根证书 Root CA (系统或 certifi 信任库锚点)"]
    Inter["中间证书 Intermediate CA (服务端握手时下发)"]
    Leaf["服务端叶证书 Leaf Cert (绑定 SAN: api.example.com)"]

    Root -->|"数字签名背书"| Inter -->|"数字签名背书"| Leaf
```

建立 TLS 连接时，Python `ssl` 模块（底层基于 OpenSSL）会依次完成两项关键检查：

1. **SNI（Server Name Indication）**：云网关、CDN 或反向代理常在同一个 IP 上托管多个 HTTPS 域名。客户端必须在 TLS 握手 `ClientHello` 的 SNI 扩展中发送目标域名（即 `wrap_socket(..., server_hostname="api.example.com")`），服务端才能返回对应站点的证书。
2. **信任链验签与 SAN 主机名匹配**：客户端沿 `Leaf -> Intermediate -> Root CA` 逐级验证签名合法性与有效期（`notBefore <= now <= notAfter`），并核对叶证书的 `subjectAltName`（SAN 扩展，现代标准已弃用旧式 `CN` 匹配）是否包含请求的 `server_hostname`。缺少主机名校验时，任意持有合法域名的攻击者都可以用自己的证书冒充目标站点。

### 使用 `ssl.create_default_context()` 配置安全上下文

在标准库中，创建客户端安全上下文应统一使用 `ssl.create_default_context()`。它会自动禁用不安全的旧协议与弱加密套件、启用 `verify_mode = ssl.CERT_REQUIRED` 和 `check_hostname = True`，并加载系统受信任的根证书库。自 Python 3.13 起，默认上下文还额外开启了 `VERIFY_X509_STRICT` 与 `VERIFY_X509_PARTIAL_CHAIN` 校验标志（如果内网自建 CA 证书缺少规范要求的 `Basic Constraints` 或 `Key Usage` 扩展，Python 3.13+ 可能会拒绝该证书，需重新按规范签发）。

以下是公网强校验、企业内网私有 CA 与双向认证（mTLS）三种常见配置：

```python
from pathlib import Path
import ssl


def build_public_tls_context() -> ssl.SSLContext:
    """访问公网 HTTPS / WSS 服务，要求最低 TLS 1.3。"""
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    return ctx


def build_internal_ca_context(ca_bundle: Path) -> ssl.SSLContext:
    """访问由企业内部私有 CA 签发证书的服务，保留完整链与主机名校验。"""
    return ssl.create_default_context(
        ssl.Purpose.SERVER_AUTH,
        cafile=str(ca_bundle),
    )


def build_mtls_client_context(
    ca_bundle: Path,
    client_cert: Path,
    client_key: Path,
) -> ssl.SSLContext:
    """双向认证 (mTLS)：除校验服务端外，客户端也出示自身证书链与私钥。"""
    ctx = ssl.create_default_context(
        ssl.Purpose.SERVER_AUTH,
        cafile=str(ca_bundle),
    )
    ctx.load_cert_chain(certfile=str(client_cert), keyfile=str(client_key))
    return ctx
```

> 遇到内网自签名证书报错时，不要通过 `ctx.check_hostname = False`、`ctx.verify_mode = ssl.CERT_NONE` 或 `httpx.Client(verify=False)` 关闭校验。正确做法是导出内网 Root CA 的 `.pem` 公钥证书，通过 `cafile`、`ctx.load_verify_locations()` 或环境变量 `SSL_CERT_FILE` 将其加入信任锚点。

### 区分传输层故障与 TLS 校验失败

排查连接异常时，应将传输层错误与证书验证失败分开处理，避免对证书异常做盲目重试：

| 故障阶段 | 典型异常类型 | 关键特征（`verify_code` 等） | 常见根因与处理方式 |
| :--- | :--- | :--- | :--- |
| DNS / TCP 建连阶段 | `socket.gaierror`、`ConnectionRefusedError`、`TimeoutError` | 尚未进入 TLS 握手 | 域名错误、端口未监听或防火墙丢包；可按策略切换节点或退避重试 |
| 证书链验证失败 | `ssl.SSLCertVerificationError`（`ssl.SSLError` 子类） | `verify_code == 18`（自签名）、`20`（缺少本地根证书）、`10`（证书过期） | 不要重试；排查证书过期、服务端漏配中间链（Fullchain）或客户端 CA 配置 |
| 主机名不匹配 | `ssl.SSLCertVerificationError` | `verify_code == 62`（`Hostname mismatch`） | 使用裸 IP 访问域名证书、SNI 传错或遭遇劫持；直接阻断并告警 |

可以直接检查当前运行时的默认 TLS 上下文配置与 OpenSSL 版本：

```python
import ssl

ctx = ssl.create_default_context()
enabled_flags = [
    flag.name
    for flag in ssl.VerifyFlags
    if flag and (ctx.verify_flags & flag) == flag
]
print("OpenSSL 版本:", ssl.OPENSSL_VERSION)
print("校验模式:", ctx.verify_mode.name, "主机名检查:", ctx.check_hostname)
print("默认 VerifyFlags:", enabled_flags)
```

输出示例：

```text
OpenSSL 版本: OpenSSL 3.6.3 9 Jun 2026
校验模式: CERT_REQUIRED 主机名检查: True
默认 VerifyFlags: ['VERIFY_X509_STRICT', 'VERIFY_X509_TRUSTED_FIRST', 'VERIFY_X509_PARTIAL_CHAIN']
```

## HTTP 客户端与请求生命周期 { #http-urllibrequest-httpx }

### 主流客户端库选型

| 客户端库 | 依赖属性 | 同步 / 异步 | HTTP/2 支持 | 连接池复用 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `urllib.request` | Python 标准库内置 | 仅同步 | 不支持 | 单次 `urlopen` 不复用长连接 | 零依赖脚本、CI/CD 钩子、轻量运维工具 |
| `requests` | 第三方（`pip install requests`） | 仅同步 | 不支持 | 需显式使用 `requests.Session()` | 存量纯同步项目（注意默认 `timeout=None` 会无限等待） |
| `httpx` | 第三方（`pip install httpx`） | 同步 `Client` / 异步 `AsyncClient` | 支持（需安装 `httpx[http2]` 并设 `http2=True`） | `Client` / `AsyncClient` 内置连接池 | 现代 Python 工程首选（默认有超时、完整类型注解、支持 ASGI 内存直连测试） |
| `aiohttp` | 第三方（`pip install aiohttp`） | 仅异步（`asyncio`） | 不支持 | `ClientSession` 连接池 | 高吞吐纯异步抓取或与 `aiohttp` 服务端同栈使用 |

### 零依赖方案：`urllib.request` 与异常捕获顺序

编写不引入第三方依赖的脚本时，标准库 `urllib.request` 足够胜任。使用时注意两点：

1. 始终显式传入 `timeout`，避免底层套接字无限阻塞。
2. `urllib.error.HTTPError` 是 `urllib.error.URLError` 的子类，因此 `except HTTPError` 必须写在 `except URLError` 之前。`HTTPError` 表示服务端返回了 `4xx` / `5xx` 状态码，它同时还是类文件响应对象，可以直接调用 `err.read()` 读取服务端返回的详细错误 JSON，并应在读取后关闭响应。

下面结合标准库 `ThreadingHTTPServer` 在本地回环随机端口演示 `201` 成功响应与 `422` 业务错误体读取：

```python
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TinyJSONHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))

        if body.get("amount", 0) <= 0:
            payload = json.dumps({"error": "amount_must_be_positive"}).encode("utf-8")
            status = 422
        else:
            payload = json.dumps({"order_id": "ord_9001", "accepted": body["amount"]}).encode("utf-8")
            status = 201

        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:
        return  # 示例运行期间静默访问日志


def post_json_stdlib(url: str, data: dict[str, Any], timeout: float = 3.0) -> tuple[int, dict[str, Any]]:
    raw_body = json.dumps(data).encode("utf-8")
    req = Request(
        url=url,
        data=raw_body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "kosmigen-stdlib-client/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as http_err:
        # HTTPError 必须在 URLError 之前捕获，且可像响应流一样读取错误体
        with http_err:
            err_body = http_err.read().decode("utf-8", errors="replace")
            return http_err.code, json.loads(err_body)
    except URLError as url_err:
        raise ConnectionError(f"底层网络或 TLS 建连失败: {url_err.reason}") from url_err


def run_stdlib_http_demo() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), TinyJSONHandler)
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/orders"

    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        print("成功请求:", post_json_stdlib(url, {"amount": 99}))
        print("校验失败:", post_json_stdlib(url, {"amount": -5}))
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    run_stdlib_http_demo()
```

输出：

```text
成功请求: (201, {'order_id': 'ord_9001', 'accepted': 99})
校验失败: (422, {'error': 'amount_must_be_positive'})
```

### 连接池复用与四维细粒度超时（`httpx`）

在服务进程中使用 `httpx`（通过 `pip install httpx` 或 `uv add httpx` 安装）时，应避免在每次请求中直接调用顶层 `httpx.get(url)` 或反复创建并销毁 `httpx.AsyncClient()`：

- 每次新建客户端都会丢弃 HTTP Keep-Alive 连接池，迫使每个请求重复经历 DNS 解析、TCP 三次握手与 TLS 握手，跨地域场景每次多出数十到数百毫秒延迟。
- 高并发下短时间创建并关闭大量短连接，会让本机临时端口大量进入 `TIME_WAIT` 状态，触发 `Cannot assign requested address`。

正确做法是在应用生命周期内（如 FastAPI 的 `lifespan` 上下文）共享单个 `Client` / `AsyncClient` 实例，通过 `httpx.Limits` 约束总连接数与保活连接数，在进程退出时关闭。

超时设置方面，单一标量 `timeout=30.0` 很难兼顾不同阶段的需求：`httpx.Timeout` 将超时拆分为四个独立维度：

| 超时维度 | 常见取值参考 | 对应故障场景 |
| :--- | :--- | :--- |
| `connect` | `2.0 ~ 5.0` 秒 | 目标主机宕机或防火墙丢弃 `SYN` 时快速失败 |
| `read` | 普通接口 `5.0 ~ 10.0` 秒；流式生成 `60.0` 秒 | 建连并发送请求后，等待服务端返回下一块数据的最大间隔 |
| `write` | `5.0 ~ 15.0` 秒 | 上传较大请求体时内核发送缓冲长时间无法写入的等待上限 |
| `pool` | `1.0 ~ 3.0` 秒 | 本地连接池达到 `max_connections` 上限时，排队等待空闲连接的上限（超时抛出 `PoolTimeout` 及时限流） |

### 幂等边界、指数退避抖动与 `Retry-After`

面对瞬时连接重置以及 `429`、`502`、`503`、`504` 响应时，重试策略需要同时满足三项约束：

1. **只对幂等请求自动重试**：`GET`、`HEAD`、`PUT`、`DELETE`、`OPTIONS` 具备 HTTP 语义幂等性；普通 `POST`（如创建订单、扣款）在发生 `ReadTimeout` 时可能已经在服务端执行成功，除非请求头携带服务端支持的幂等键（如 `Idempotency-Key`），否则不应自动重试。
2. **使用指数退避加全随机抖动（Full Jitter）**：所有客户端若在故障后按固定间隔（`1s`、`2s`、`4s`）同时重试，会在上游刚恢复时形成重试风暴。第 `attempt` 次重试（从 `0` 开始）在 `[0, min(cap, base * 2 ** attempt)]` 内均匀随机采样休眠时间，可以有效打散并发尖峰。
3. **优先遵守 `Retry-After` 响应头（RFC 9110）**：`429` 或 `503` 响应常携带 `Retry-After`，格式可能是整数秒（如 `5`）或 GMT 日期时间（如 `Wed, 21 Oct 2026 07:28:00 GMT`），客户端应同时支持两种格式并施加本地上限 `max_wait`。

下面的退避与幂等判定模块仅依赖标准库，可直接运行验证：

```python
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import random

IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})
RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})


def is_safe_to_retry(method: str, headers: dict[str, str] | None = None) -> bool:
    if method.upper() in IDEMPOTENT_METHODS:
        return True
    if headers and any(k.lower() == "idempotency-key" and bool(v) for k, v in headers.items()):
        return True
    return False


def parse_retry_after(header_value: str | None, max_wait: float = 60.0) -> float | None:
    if not header_value:
        return None
    raw = header_value.strip()
    if raw.isdigit():
        return min(float(raw), max_wait)

    try:
        target_dt = parsedate_to_datetime(raw)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        delta = (target_dt - datetime.now(timezone.utc)).total_seconds()
        return min(max(0.0, delta), max_wait)
    except (TypeError, ValueError):
        return None


def compute_backoff_delay(
    attempt: int,
    base: float = 0.5,
    cap: float = 15.0,
    retry_after_header: str | None = None,
) -> float:
    server_hint = parse_retry_after(retry_after_header, max_wait=cap)
    if server_hint is not None:
        # 在服务端指定时长基础上附带少量抖动，避免所有客户端同时唤醒
        return server_hint + random.uniform(0.0, 0.25)

    upper_bound = min(cap, base * (2**attempt))
    return random.uniform(0.0, upper_bound)


print("GET 可重试:", is_safe_to_retry("GET"))
print("普通 POST 可重试:", is_safe_to_retry("POST"))
print("带幂等键 POST 可重试:", is_safe_to_retry("POST", {"Idempotency-Key": "req-123"}))
print("解析 Retry-After='5':", parse_retry_after("5"))
```

输出：

```text
GET 可重试: True
普通 POST 可重试: False
带幂等键 POST 可重试: True
解析 Retry-After='5': 5.0
```

将连接池限制、四维超时与上述重试逻辑整合进 `httpx.AsyncClient` 的客户端封装如下：

```python
# 需安装第三方库：pip install httpx
import asyncio
from typing import Any
import httpx


class ResilientAPIClient:
    """复用连接池、配置四维超时并遵循幂等重试约束的异步 HTTP 客户端。"""

    def __init__(self, base_url: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            limits=httpx.Limits(
                max_connections=100,
                max_keepalive_connections=20,
                keepalive_expiry=30.0,
            ),
            timeout=httpx.Timeout(
                connect=3.0,
                read=10.0,
                write=10.0,
                pool=2.0,
            ),
            headers={"User-Agent": "kosmigen-service/1.0"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "ResilientAPIClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        max_attempts: int = 3,
    ) -> Any:
        can_retry = is_safe_to_retry(method, headers)
        total_tries = max_attempts if can_retry else 1

        for attempt in range(total_tries):
            try:
                resp = await self._client.request(
                    method, path, headers=headers, json=json_body
                )
                if resp.status_code in RETRYABLE_STATUS_CODES and attempt < total_tries - 1:
                    delay = compute_backoff_delay(
                        attempt, retry_after_header=resp.headers.get("Retry-After")
                    )
                    await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                return resp.json()

            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError):
                if attempt >= total_tries - 1:
                    raise
                await asyncio.sleep(compute_backoff_delay(attempt))
            except httpx.ReadTimeout:
                if not can_retry or attempt >= total_tries - 1:
                    raise
                await asyncio.sleep(compute_backoff_delay(attempt))
```

## 流式响应、分块下载与 SSE { #sseserver-sent-events }

### 传输块边界与流式消费

普通 `client.get(url)` 会先把完整响应体读入内存，再返回给调用方。下载数百 MB 以上的归档文件、模型权重，或消费大模型逐词推送的文本流时，应使用 `client.stream(...)` 边收边处理。

读取流式响应时，每次收到的网络块边界与业务记录边界未必一致。假设服务端按 NDJSON（每行一条 JSON）输出，第一个块恰好截断在数字中间，客户端必须先按换行符拼出完整行，再交给 JSON 解析器：

```python
import json

pending = b""
for chunk in [b'{"count":', b'12}\n{"count":8}\n']:
    pending += chunk
    while b"\n" in pending:
        line, pending = pending.split(b"\n", 1)
        print(json.loads(line)["count"])

if pending:
    raise ValueError("流结束时最后一行缺少换行符")
```

输出：

```text
12
8
```

实际客户端还应限制单条记录的最大缓冲字节数以及读取空闲超时，避免异常响应耗尽内存。

### 大文件流式分块下载与原子落盘

结合 [04 文件系统、路径与目录操作](04-filesystem-and-paths.md) 中的同目录临时文件原子替换与 [06 哈希摘要、安全随机与编码基础](06-crypto-hashing-and-random.md) 的增量摘要计算，可以以恒定内存完成大文件下载、校验与原子落盘：

```python
# 需安装第三方库：pip install httpx
import hashlib
import os
from pathlib import Path
import tempfile
import httpx


async def download_large_file(
    client: httpx.AsyncClient,
    url: str,
    dest: Path,
    expected_sha256: str | None = None,
    chunk_size: int = 65536,
) -> Path:
    """流式分块下载文件，全程保持恒定缓冲内存，校验通过后原子替换目标文件。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()

    # 在目标同目录创建临时文件，确保 os.replace 处于同一文件系统实现原子重命名
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.part-")
    tmp_path = Path(tmp_name)

    try:
        with os.fdopen(fd, "wb") as out_file:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes(chunk_size=chunk_size):
                    out_file.write(chunk)
                    hasher.update(chunk)
            out_file.flush()
            os.fsync(out_file.fileno())

        if expected_sha256 and hasher.hexdigest() != expected_sha256.lower():
            raise ValueError("下载文件 SHA-256 摘要不匹配，已丢弃临时文件")

        os.replace(tmp_path, dest)
        return dest
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
```

### SSE（Server-Sent Events）协议格式与解析器

**SSE（`Content-Type: text/event-stream`）** 是基于普通 HTTP 长连接的服务端单向事件推送协议。它不需要协议升级握手，兼容 HTTP/2 多路复用和常见企业代理，广泛用于实时通知与大模型流式输出。

SSE 文本流遵循 WHATWG 规范的几条核心规则：

- 固定采用 UTF-8 编码，事件之间以一个空行（`\n\n` 或 `\r\n\r\n`）分隔。
- 以 `:` 开头的行（如 `: keep-alive`）属于注释行，常用于防止反向代理切断空闲连接，解析器应直接忽略。
- 非注释行按第一个 `:` 拆分为 `field` 和 `value`；若 `value` 开头紧跟空格 `' '`，仅去除这一个前导空格。
- 常用字段包括：
  - `event`：事件类型，未指定时默认为 `"message"`。
  - `data`：事件数据；同一事件块内连续出现多行 `data:` 时，必须用 `"\n"` 拼接，不能用后一行覆盖前一行。
  - `id`：事件标识（不能包含 `\x00`），断线重连时客户端可放在请求头 `Last-Event-ID` 中请求续传（前提是服务端支持）。
  - `retry`：服务端建议的重连等待毫秒数（纯十进制数字）。

下面用纯标准库实现符合上述规则的 SSE 行流解析器（既可直接处理行迭代器，也可对接 `httpx` 的 `resp.iter_lines()`）：

```python
from collections.abc import Iterable, Iterator
from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class SSEEvent:
    event: str = "message"
    data: str = ""
    id: str | None = None
    retry: int | None = None


def parse_sse_lines(lines: Iterable[str]) -> Iterator[SSEEvent]:
    """按 WHATWG SSE 规范将按行切分的文本流解析为 SSEEvent 序列。"""
    event_type = "message"
    data_lines: list[str] = []
    last_id: str | None = None
    retry_ms: int | None = None

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")

        if line == "":
            if data_lines:
                yield SSEEvent(
                    event=event_type,
                    data="\n".join(data_lines),
                    id=last_id,
                    retry=retry_ms,
                )
            event_type = "message"
            data_lines = []
            retry_ms = None
            continue

        if line.startswith(":"):
            continue

        field_name, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]

        if field_name == "event":
            event_type = value
        elif field_name == "data":
            data_lines.append(value)
        elif field_name == "id" and "\x00" not in value:
            last_id = value
        elif field_name == "retry" and value.isdigit():
            retry_ms = int(value)


mock_stream = [
    ": gateway-heartbeat\n",
    "id: evt_1\n",
    "event: content_delta\n",
    'data: {"token": "你好"}\n',
    "\n",
    "id: evt_2\n",
    "data: 第一行代码块\n",
    "data: 第二行代码块\n",
    "\n",
    "data: [DONE]\n",
    "\n",
]

for evt in parse_sse_lines(mock_stream):
    print(evt)
```

输出：

```text
SSEEvent(event='content_delta', data='{"token": "你好"}', id='evt_1', retry=None)
SSEEvent(event='message', data='第一行代码块\n第二行代码块', id='evt_2', retry=None)
SSEEvent(event='message', data='[DONE]', id='evt_2', retry=None)
```

## WebSocket 全双工会话 { #websocket }

### 轮询、SSE 与 WebSocket 选型对比

仅需要服务端单向推送时，普通流式 HTTP 或 SSE 通常实现成本更低、代理兼容性更好；当客户端与服务端需要随时低延迟双向互发消息（如协同编辑、实时语音流、行情与报单、Web 终端）时，使用 WebSocket（RFC 6455）。

| 选型维度 | 短轮询 / 长轮询 | SSE（`text/event-stream`） | WebSocket（`ws://` / `wss://`） |
| :--- | :--- | :--- | :--- |
| 通信方向 | 客户端反复拉取 | 服务端到客户端单向流 | 双向全双工并发收发 |
| 载荷格式 | HTTP 文本或二进制 | 仅限 UTF-8 文本（传二进制需 Base64 编码） | 原生区分 UTF-8 文本帧与二进制帧 |
| 单条协议开销 | 每次携带完整 HTTP 头部 | 仅数字节（`data: ...\n\n`） | 极低（服务端下发每帧头部 2~10 字节） |
| 代理与网关兼容 | 普通 HTTP | 普通 HTTP，直接兼容 HTTP/2 复用 | 需 `101 Upgrade` 协议升级，反向代理需配置长连接超时 |

### HTTP `101 Switching Protocols` 升级握手

WebSocket 复用 80 / 443 端口，通过一次 HTTP/1.1 协议升级请求建立连接：

1. 客户端发送带有 `Connection: Upgrade`、`Upgrade: websocket`、`Sec-WebSocket-Version: 13` 和 16 字节随机数的 Base64 值 `Sec-WebSocket-Key` 的 GET 请求。
2. 服务端将 `Sec-WebSocket-Key` 拼接 RFC 6455 规定的固定 GUID `"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"`，计算 SHA-1 后再做 Base64 编码，放入响应头 `Sec-WebSocket-Accept` 并返回 `101 Switching Protocols`。该步骤并非为了加密，而是确认服务端支持 WebSocket 并防止缓存代理误复用普通 HTTP 响应。

用标准库复现 RFC 6455 第 1.3 节的官方握手校验向量：

```python
import base64
import hashlib
import secrets

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def generate_ws_key() -> str:
    return base64.b64encode(secrets.token_bytes(16)).decode("ascii")


def compute_ws_accept(sec_websocket_key: str) -> str:
    combined = (sec_websocket_key.strip() + WS_MAGIC_GUID).encode("ascii")
    return base64.b64encode(hashlib.sha1(combined).digest()).decode("ascii")


sample_key = "dGhlIHNhbXBsZSBub25jZQ=="
print("RFC 校验结果:", compute_ws_accept(sample_key))
print("随机 Key 长度:", len(generate_ws_key()))
```

输出：

```text
RFC 校验结果: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=
随机 Key 长度: 24
```

### 帧类型、Ping/Pong 保活与关闭状态码

完成 `101` 升级后，连接切换为 WebSocket 二进制帧协议，工程上重点关注三类机制：

1. **数据帧：文本帧（Opcode `0x1`）与二进制帧（Opcode `0x2`）**：Python WebSocket 库发送 `str` 时封装为 UTF-8 文本帧，发送 `bytes` / `bytearray` 时封装为二进制帧（适合 Protobuf、MessagePack 或 PCM 音频，免去 Base64 膨胀）。协议强制客户端发往服务端的帧必须使用 4 字节随机异或掩码（Masking），以防恶意脚本污染透明代理缓存。
2. **控制帧：`Ping`（`0x9`）与 `Pong`（`0xA`）心跳保活**：Linux 默认 TCP Keepalive 需空闲 2 小时（7200 秒）才发送首个探测包，且无法穿透七层反向代理（如 Nginx、ALB）；NAT 超时或网络切换常留下双方都未收到 `RST` 的半开死连接，Nginx 默认 `proxy_read_timeout 60s` 也会主动断开空闲连接。配置应用层 `Ping` / `Pong`（如每 20 秒发 `Ping`、20 秒内未收到 `Pong` 即判定失联）可及时清理死连接并维持代理活跃。
3. **关闭帧（`Close`，`0x8`）与双向关闭握手**：正常断开时，主动方发送含 2 字节大端无符号状态码和可选 UTF-8 原因的 `Close` 帧，对端回送确认 `Close` 帧后再关闭底层 TCP 连接。常见状态码包括：
   - `1000`（Normal Closure）：正常结束；
   - `1001`（Going Away）：服务端重启下线或页面离开；
   - `1008`（Policy Violation）：鉴权失败或策略违规；
   - `1011`（Internal Error）：服务端未预期内部异常；
   - `1006`：本地保留伪状态码，表示未完成 `Close` 握手底层连接即异常断开，应用代码不能主动发送。

### 使用 `websockets` 构建服务端与自愈重连客户端

标准库未内置完整的 WebSocket 状态机，实际项目常用 `websockets` 库（`pip install websockets` 或 `uv add websockets`），其 `websockets.asyncio` API 原生集成异步并发与自动心跳保活：

```python
# 需安装第三方库：pip install websockets
import asyncio
import json
import websockets
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve


async def ws_session_handler(ws: ServerConnection) -> None:
    """区分文本帧与二进制帧，并在收到 bye 指令后执行 1000 正常关闭握手。"""
    try:
        async for message in ws:
            if isinstance(message, str):
                req = json.loads(message)
                if req.get("action") == "bye":
                    await ws.close(code=1000, reason="client requested close")
                    return
                await ws.send(json.dumps({"ack": req.get("seq"), "type": "text"}))
            else:
                await ws.send(b"PCM_ACK:" + message[:16])
    except websockets.ConnectionClosedOK:
        pass  # 1000 / 1001 正常关闭
    except websockets.ConnectionClosedError as exc:
        print(f"连接异常中断: code={exc.code}, reason={exc.reason}")


async def run_ws_demo() -> None:
    async with serve(
        ws_session_handler,
        host="127.0.0.1",
        port=0,
        ping_interval=20.0,
        ping_timeout=20.0,
        max_size=4 * 1024 * 1024,  # 限制单条消息上限，防御大帧 OOM
    ) as server:
        port = server.sockets[0].getsockname()[1]
        uri = f"ws://127.0.0.1:{port}"

        async with connect(uri, ping_interval=20.0, ping_timeout=20.0) as ws:
            await ws.send(json.dumps({"action": "ping_app", "seq": 1}))
            print("收到文本帧:", await ws.recv())

            await ws.send(b"\x00\x01\x02\x03audio_chunk")
            print("收到二进制帧:", await ws.recv())

            await ws.send(json.dumps({"action": "bye"}))
            await ws.wait_closed()
            print("关闭状态码:", ws.close_code)
```

对于需要长期在线的行情或事件订阅客户端，可以将 `async with connect(uri) as ws:` 改写为异步迭代循环 `async for ws in connect(uri):`；当连接断开或建连失败并捕获 `websockets.ConnectionClosed` 执行 `continue` 时，`websockets` 会自动按带随机抖动的指数退避发起重连。

## 习题

??? question "习题 1：实现遵循幂等约束与 `Retry-After` 的同步重试执行器"

    使用纯标准库编写函数 `execute_with_retry(method, headers, transport_call, max_attempts=4, sleep_fn=time.sleep)`：

    1. `transport_call()` 无参数，成功时返回 `(status_code, resp_headers, body)`，传输故障时抛出 `TimeoutError` 或 `ConnectionError`。
    2. 仅当 `method` 属于 `GET` / `HEAD` / `PUT` / `DELETE` / `OPTIONS`，或 `headers`（键名不区分大小写）包含非空 `"Idempotency-Key"` 时，才在 `TimeoutError`、`ConnectionError` 或状态码属于 `{429, 502, 503, 504}` 时自动重试；否则最多执行 1 次。
    3. 响应包含 `Retry-After`（忽略大小写，兼容整数秒与 RFC 9110 GMT 日期）时优先按其等待，否则采用 Full Jitter（`random.uniform(0.0, min(8.0, 0.2 * (2 ** attempt)))`），通过注入 `sleep_fn` 收集休眠时长以便快速测试。

    ??? note "参考解答"

        先按 HTTP 方法与幂等键确定允许尝试次数 `limit`，再在重试循环中分别处理瞬时网络异常与可重试状态码，通过 `sleep_fn` 解耦真实等待以便直接观察退避序列：

        ```python
        from collections.abc import Callable
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime, parsedate_to_datetime
        import random
        import time

        ResponseTuple = tuple[int, dict[str, str], bytes]
        SAFE_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})
        RETRY_CODES = frozenset({429, 502, 503, 504})


        def _extract_retry_after(resp_headers: dict[str, str], cap: float = 30.0) -> float | None:
            raw = next((v for k, v in resp_headers.items() if k.lower() == "retry-after"), None)
            if not raw:
                return None
            text = raw.strip()
            if text.isdigit():
                return min(float(text), cap)
            try:
                dt = parsedate_to_datetime(text)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                wait = (dt - datetime.now(timezone.utc)).total_seconds()
                return min(max(0.0, wait), cap)
            except (TypeError, ValueError):
                return None


        def execute_with_retry(
            method: str,
            headers: dict[str, str],
            transport_call: Callable[[], ResponseTuple],
            max_attempts: int = 4,
            sleep_fn: Callable[[float], None] = time.sleep,
        ) -> ResponseTuple:
            has_idem_key = any(k.lower() == "idempotency-key" and bool(v) for k, v in headers.items())
            limit = max_attempts if (method.upper() in SAFE_METHODS or has_idem_key) else 1

            for attempt in range(limit):
                try:
                    status, resp_headers, body = transport_call()
                except (TimeoutError, ConnectionError):
                    if attempt >= limit - 1:
                        raise
                    sleep_fn(random.uniform(0.0, min(8.0, 0.2 * (2**attempt))))
                    continue

                if status in RETRY_CODES and attempt < limit - 1:
                    hint = _extract_retry_after(resp_headers)
                    delay = hint if hint is not None else random.uniform(0.0, min(8.0, 0.2 * (2**attempt)))
                    sleep_fn(delay)
                    continue

                return status, resp_headers, body

            raise RuntimeError("unreachable")


        # 1. 无幂等键 POST 遇到 TimeoutError 不重试
        post_calls = 0

        def flaky_post() -> ResponseTuple:
            global post_calls
            post_calls += 1
            raise TimeoutError("read timed out")

        try:
            execute_with_retry("POST", {}, flaky_post, sleep_fn=lambda _: None)
        except TimeoutError:
            print("无幂等键 POST 实际调用次数:", post_calls)

        # 2. 带 Idempotency-Key 的 POST 按 Retry-After 与退避重试成功
        sleeps: list[float] = []
        future_gmt = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=3), usegmt=True)
        responses: list[ResponseTuple] = [
            (429, {"retry-after": future_gmt}, b"rate limited"),
            (503, {}, b"overloaded"),
            (200, {"Content-Type": "application/json"}, b'{"ok": true}'),
        ]

        status, _, payload = execute_with_retry(
            "POST",
            {"Idempotency-Key": "idem-888"},
            lambda: responses.pop(0),
            sleep_fn=sleeps.append,
        )
        print("最终状态:", status, "载荷:", payload, "重试次数:", len(sleeps))
        ```

        输出示例：

        ```text
        无幂等键 POST 实际调用次数: 1
        最终状态: 200 载荷: b'{"ok": true}' 重试次数: 2
        ```

??? question "习题 2：编写防 UTF-8 跨块截断的字节流增量 SSE 解码器"

    原始网络流中，一个占 3 字节的 UTF-8 汉字可能被拆在相邻的两个 `bytes` 块中，直接对每个块调用 `chunk.decode("utf-8")` 会抛出 `UnicodeDecodeError`。请使用标准库 `codecs.getincrementaldecoder("utf-8")` 实现类 `IncrementalSSEDecoder`，提供 `feed(chunk: bytes, *, final: bool = False) -> list[SSEFrame]`，能够正确处理每次仅喂入 1 字节的极端切分并输出完整事件。

    ??? note "参考解答"

        `codecs.getincrementaldecoder("utf-8")()` 会在内部缓存块尾未完整的多字节序列，待后续字节到达后再解码；外层再配合行缓冲 `self._line_buf` 切分 `\r\n` 或 `\n` 即可正确重组事件：

        ```python
        import codecs
        from dataclasses import dataclass


        @dataclass(slots=True, frozen=True)
        class SSEFrame:
            event: str
            data: str
            id: str | None = None


        class IncrementalSSEDecoder:
            def __init__(self) -> None:
                self._utf8_decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
                self._line_buf = ""
                self._event = "message"
                self._data_parts: list[str] = []
                self._last_id: str | None = None

            def feed(self, chunk: bytes, *, final: bool = False) -> list[SSEFrame]:
                text = self._utf8_decoder.decode(chunk, final=final)
                if not text and not final:
                    return []

                self._line_buf += text
                emitted: list[SSEFrame] = []

                while (nl_pos := self._line_buf.find("\n")) != -1:
                    raw_line = self._line_buf[:nl_pos].rstrip("\r")
                    self._line_buf = self._line_buf[nl_pos + 1 :]
                    frame = self._consume_line(raw_line)
                    if frame is not None:
                        emitted.append(frame)

                return emitted

            def _consume_line(self, line: str) -> SSEFrame | None:
                if line == "":
                    if not self._data_parts:
                        self._event = "message"
                        return None
                    frame = SSEFrame(
                        event=self._event,
                        data="\n".join(self._data_parts),
                        id=self._last_id,
                    )
                    self._event = "message"
                    self._data_parts = []
                    return frame

                if line.startswith(":"):
                    return None

                field, sep, val = line.partition(":")
                if sep and val.startswith(" "):
                    val = val[1:]

                if field == "event":
                    self._event = val
                elif field == "data":
                    self._data_parts.append(val)
                elif field == "id" and "\x00" not in val:
                    self._last_id = val
                return None


        raw_sse_bytes = (
            ": keepalive\r\n"
            "id: 42\r\n"
            "event: token\r\n"
            "data: 深度学习与流式网络\r\n"
            "data: 第二行中文\r\n"
            "\r\n"
        ).encode("utf-8")

        decoder = IncrementalSSEDecoder()
        results: list[SSEFrame] = []
        for i in range(len(raw_sse_bytes)):
            results.extend(decoder.feed(raw_sse_bytes[i : i + 1]))
        results.extend(decoder.feed(b"", final=True))

        print(results)
        ```

        输出：

        ```text
        [SSEFrame(event='token', data='深度学习与流式网络\n第二行中文', id='42')]
        ```

??? question "习题 3：实现 RFC 6455 WebSocket 短帧掩码编解码器"

    按照 RFC 6455 第 5.2 节的二进制帧格式，编写客户端短帧编码函数 `build_client_frame(opcode: int, payload: bytes, mask_key: bytes) -> bytes` 与帧解码函数 `parse_ws_frame(raw: bytes) -> tuple[int, bytes]`（处理 `FIN=1` 且载荷长度 `< 126` 字节的帧）：

    - 第 1 字节为 `0x80 | (opcode & 0x0F)`；
    - 第 2 字节为 `0x80 | len(payload)`（`MASK=1`），紧跟 4 字节 `mask_key`；
    - 载荷字节按 `payload[i] ^ mask_key[i % 4]` 异或掩码，并用 RFC 6455 `"Hello"` 示例向量及 `1000` 关闭帧验证。

    ??? note "参考解答"

        按位拼装前两字节并利用异或运算的自反性实现加掩码与去掩码；关闭帧（`0x8`）载荷的前 2 字节为大端无符号短整数（`!H`）状态码，后续字节为 UTF-8 原因文本：

        ```python
        import struct

        OP_TEXT = 0x1
        OP_CLOSE = 0x8


        def _xor_mask(data: bytes, mask_key: bytes) -> bytes:
            return bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))


        def build_client_frame(
            opcode: int,
            payload: bytes,
            mask_key: bytes = b"\x37\xfa\x21\x3d",
        ) -> bytes:
            if len(payload) >= 126:
                raise ValueError("仅处理长度 < 126 的短帧")
            if len(mask_key) != 4:
                raise ValueError("mask_key 必须为 4 字节")

            first_byte = 0x80 | (opcode & 0x0F)
            second_byte = 0x80 | len(payload)
            return bytes([first_byte, second_byte]) + mask_key + _xor_mask(payload, mask_key)


        def parse_ws_frame(raw: bytes) -> tuple[int, bytes]:
            if len(raw) < 2:
                raise EOFError("WebSocket 帧头不足 2 字节")
            opcode = raw[0] & 0x0F
            is_masked = (raw[1] & 0x80) != 0
            length = raw[1] & 0x7F
            if length >= 126:
                raise ValueError("仅处理长度 < 126 的短帧")

            offset = 2
            if is_masked:
                mask_key = raw[offset : offset + 4]
                offset += 4
                payload = _xor_mask(raw[offset : offset + length], mask_key)
            else:
                payload = raw[offset : offset + length]
            return opcode, payload


        # 1. RFC 6455 Section 5.7 "Hello" 掩码帧验证
        frame = build_client_frame(OP_TEXT, b"Hello", mask_key=b"\x37\xfa\x21\x3d")
        print("编码十六进制:", frame.hex(" "))
        op, body = parse_ws_frame(frame)
        print("解码结果:", hex(op), body.decode("utf-8"))

        # 2. 关闭帧 (1000 Normal Closure)
        close_frame = build_client_frame(OP_CLOSE, struct.pack("!H", 1000) + b"normal exit")
        c_op, c_body = parse_ws_frame(close_frame)
        (close_code,) = struct.unpack("!H", c_body[:2])
        print("关闭帧:", hex(c_op), close_code, c_body[2:].decode("utf-8"))
        ```

        输出：

        ```text
        编码十六进制: 81 85 37 fa 21 3d 7f 9f 4d 51 58
        解码结果: 0x1 Hello
        关闭帧: 0x8 1000 normal exit
        ```

## 参考资料

- [Python 官方文档：`ssl` — 套接字对象的 TLS/SSL 包装器](https://docs.python.org/3/library/ssl.html)
- [Python 官方文档：`urllib.request` — 打开 URL 的可扩展库](https://docs.python.org/3/library/urllib.request.html)
- [HTTPX 官方文档](https://www.python-httpx.org/)
- [`websockets` 官方文档](https://websockets.readthedocs.io/)
- [RFC 9110 — HTTP Semantics](https://datatracker.ietf.org/doc/html/rfc9110)
- [RFC 6455 — The WebSocket Protocol](https://datatracker.ietf.org/doc/html/rfc6455)
