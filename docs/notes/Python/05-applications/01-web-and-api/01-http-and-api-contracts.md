# 从 HTTP 协议到 API 契约设计

在真正编写第一行 FastAPI 路由代码之前，工程师必须先建立清晰、严谨的 **HTTP 协议心智模型**与**API 契约（Contract）设计规范**。Web 框架能帮你完成路由分发与 JSON 序列化，但它无法替你决定：一次扣款超时重试会不会扣两次钱？客户端收到 `401` 还是 `403` 该触发重新登录？百万条订单记录翻到第 500 页为什么把数据库 CPU 打满？接口报错时前端、客户端 SDK 与排障日志如何用同一套结构对话？

把这些契约问题在接口落地之前定清楚，往往比后期靠打补丁救火节省数倍维护成本。连接建立后的 TLS、客户端连接池与 WebSocket 双向消息通信见 [现代网络通信：TLS、HTTP 客户端与 WebSocket](../../02-general-programming/11-http-tls-and-websocket.md)。本章聚焦应用层的 HTTP 报文语义与生产级 RESTful API 契约设计。

---

## HTTP 请求与响应报文解构

HTTP 是一个无状态、基于“请求—响应（Request–Response）”模型的明文语义协议（HTTP/2 与 HTTP/3 将其二进制分帧以提升传输效率，但上层语义模型完全一致）。一条完整的 HTTP 交互由**起始行（Start Line）**、**头部字段（Headers）**和可选的**消息体（Body）**三部分组成：

```http
POST /v1/orders?dry_run=false HTTP/1.1
Host: api.example.com
Authorization: Bearer eyJhbGciOiJFZERTQSIs...
Content-Type: application/json; charset=utf-8
Accept: application/json
Idempotency-Key: 9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d

{"sku": "BOOK-PY-314", "quantity": 2}
```

服务端处理后返回对应的响应报文：

```http
HTTP/1.1 201 Created
Content-Type: application/json
Location: /v1/orders/ord_01J9X7K2M4
X-Request-ID: req_8f2a9c10d4b7
Cache-Control: no-store

{"id": "ord_01J9X7K2M4", "sku": "BOOK-PY-314", "quantity": 2, "status": "created"}
```

### URL 定位与参数分层职责

一条清晰的 API 路径应当像文件系统一样表达**资源层级（名词复数）**，而把筛选、排序、分页等修饰条件放到查询参数里：

| 报文位置 | 承担职责 | 正面示例 | 常见反模式 |
| :--- | :--- | :--- | :--- |
| **路径参数（Path）** | 唯一标识单个资源或子资源层级 | `/v1/users/42/orders/ord_9` | `/v1/getOrderById?id=ord_9`（动词入路径） |
| **查询参数（Query）** | 过滤、排序、游标分页、字段裁剪 | `/v1/orders?status=paid&limit=20` | 把密码或访问令牌放在 `?token=...`（会落入 Nginx / 代理访问日志！） |
| **请求头（Header）** | 认证凭证、内容协商、幂等键、链路追踪 ID | `Authorization`、`Idempotency-Key`、`X-Request-ID` | 把核心业务实体塞进自定义 Header |
| **消息体（Body）** | 创建或修改资源的结构化载荷 | `{"sku": "A1", "quantity": 2}` | 在 `GET` 请求里携带 Body（大量网关、CDN 与代理会直接丢弃 `GET` 请求体） |

### 内容协商（Content Negotiation）：`Content-Type` 与 `Accept`

初学者经常混淆这两个核心 Header，其实只要记住方向即可：

- **`Content-Type`（我发给你的是什么格式）**：声明**当前这条报文 Body** 的媒体类型（MIME Type）。客户端发 `POST` 时告知服务端自己发了 `application/json` 还是 `multipart/form-data`；服务端回包时告知客户端响应体是 `application/json`、`application/problem+json` 还是 `text/event-stream`。
- **`Accept`（我期望你回给我什么格式）**：客户端告诉服务端自己能够解析哪些响应格式（如 `Accept: application/json` 或 `Accept: text/csv`）。如果服务端不支持客户端请求的格式，应当返回 **`406 Not Acceptable`**；如果客户端发来的请求体格式服务端不认（例如接口只接受 JSON 却收到 `text/plain`），服务端应当返回 **`415 Unsupported Media Type`**。

```python
from urllib.parse import parse_qs, urlsplit


def inspect_request_target(raw_target: str) -> dict[str, object]:
    """使用标准库拆解 HTTP 请求目标中的路径与查询参数。"""
    parts = urlsplit(raw_target)
    # 路径按段切分并去除首尾空段，便于识别版本号与资源标识
    segments = [seg for seg in parts.path.split("/") if seg]
    # parse_qs 保留重复键（如 ?tag=python&tag=api），避免丢失多值过滤条件
    query = parse_qs(parts.query, keep_blank_values=False)
    return {
        "path": parts.path,
        "segments": segments,
        "query": query,
    }


parsed = inspect_request_target("/v1/orders/ord_1024?status=paid&tag=vip&tag=urgent")
assert parsed["segments"] == ["v1", "orders", "ord_1024"]
assert parsed["query"] == {"status": ["paid"], "tag": ["vip", "urgent"]}
print("解析结果:", parsed)
```

---

## HTTP 方法语义矩阵与幂等防重架构

HTTP 协议为每种方法严格定义了两项核心工程属性（RFC 9110）：

1. **安全性（Safe）**：请求在语义上是**只读**的，不会改变服务端资源状态。搜索引擎爬虫、浏览器预加载、代理缓存都可以放心地自动发起安全方法。
2. **幂等性（Idempotent）**：**同一个请求执行 1 次和连续执行 N 次，对服务端最终状态产生的影响完全相同**（注意：幂等关注的是**服务端最终状态**，而不是每次返回的 HTTP 状态码必须一模一样——例如第一次 `DELETE /orders/1` 返回 `204`，第二次返回 `404`，但服务端最终状态都是“该订单已不存在”，因此 `DELETE` 依然是幂等的）。

| HTTP 方法 | 语义定位 | 安全性（Safe） | 幂等性（Idempotent） | 允许携带 Body | 网络超时后能否盲目自动重试 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **`GET`** | 读取资源表示 | 是 | 是 | 否（语义未定义） | 可以（最安全） |
| **`HEAD`** | 仅读取响应头（检查资源是否存在、大小、ETag） | 是 | 是 | 否 | 可以 |
| **`OPTIONS`** | 查询服务器支持的通信选项（CORS 预检） | 是 | 是 | 否 | 可以 |
| **`PUT`** | 用完整新表示**全量替换**目标资源（或按客户端指定 ID 创建） | 否 | 是 | 是 | 可以（需注意并发覆盖，常配合 `If-Match`） |
| **`DELETE`** | 删除目标资源 | 否 | 是 | 否（不建议） | 可以 |
| **`POST`** | 创建新资源、触发非幂等业务动作（如扣款、发券） | 否 | **否** | 是 | **严禁无保护重试**（需引入 `Idempotency-Key`） |
| **`PATCH`** | 对资源执行**局部修改**（如 `{ "status": "shipped" }` 或增量操作） | 否 | **默认否**（取决于补丁语义） | 是 | 仅在采用幂等补丁语义或携带幂等键时可重试 |

!!! warning "为什么 `PATCH` 在规范中不是天然幂等的？"
    如果 `PATCH /users/42` 的语义是“把 `nickname` 改为 `'Alice'`”，执行多次结果一致，看似幂等；但如果语义是 JSON Patch 操作 `{"op": "add", "path": "/tags/-", "value": "vip"}` 或者 `{"delta_balance": -100}`，连续执行两次就会重复追加标签或扣两次款！因此 RFC 9110 将 `PATCH` 定义为**非幂等方法**。

### 分布式重试陷阱与 `Idempotency-Key` 幂等键防重

在真实网络中，客户端超时（Timeout）并不等于服务端没执行成功——极有可能服务端已经完成了扣款与落库，只是响应包在返回途中因网关抖动或移动网络切换而丢失。如果客户端此时重新发起一次 `POST /v1/payments`，就会酿成**重复扣款**或**重复建单**的严重线上事故。

```mermaid
sequenceDiagram
    participant C as 客户端 (App / SDK)
    participant G as 服务端幂等拦截层
    participant DB as 事务数据库 (业务表 + 幂等表)

    C->>G: 1. POST /v1/payments (Idempotency-Key: key-123, amount=9900)
    G->>DB: 2. 尝试占位 (key-123, fingerprint=SHA256(body), status=IN_PROGRESS)
    DB-->>G: 占位成功
    G->>DB: 3. 执行扣款并持久化结果 (status=COMPLETED, code=201, body=...)
    G--xC: 4. 响应在公网丢包 (客户端触发 ReadTimeout)

    Note over C,G: 客户端使用相同的 Idempotency-Key 自动重试
    C->>G: 5. POST /v1/payments (Idempotency-Key: key-123, amount=9900)
    G->>DB: 6. 命中 key-123，校验请求指纹一致且 status=COMPLETED
    G-->>C: 7. 直接重放已保存的 201 响应（绝不二次扣款！）
```

一套生产级的幂等键机制（遵循 IETF `Idempotency-Key` HTTP Header 草案与 Stripe 工程实践）必须包含以下 4 个关键防线：

1. **客户端生成唯一键**：每次业务意图（例如用户点击一次“确认支付”）生成一个高熵 UUID（如 UUIDv4 / ULID），通过请求头 `Idempotency-Key` 传递，并在针对该次意图的全部重试中保持不变；用户重新发起一笔新订单时才换新键。
2. **服务端状态表（带唯一约束）**：以 `(tenant_id, idempotency_key)` 为主键存储状态（`IN_PROGRESS` / `COMPLETED`）、**请求载荷哈希指纹（Fingerprint）**、响应状态码、响应体以及过期时间（通常保留 24 小时后清理）。
3. **请求参数篡改拦截（`422`）**：如果同一个 `Idempotency-Key` 第二次发来时，请求路径或 Body 指纹与首次不一致（例如金额从 `9900` 改成 `19900`），必须直接拒绝（返回 `422 Unprocessable Content`），防止客户端误复用旧键造成资金错乱。
4. **并发在途锁（`409`）**：若第一次请求还在执行中（`status == "IN_PROGRESS"`）就收到并发重试，立即返回 `409 Conflict`（可附带 `Retry-After` 头提示稍后重试），避免两条协程同时扣款。

下面的纯 Python 代码演示了完整的服务端幂等中间件核心逻辑（真实生产环境只需将内存字典与锁替换为 PostgreSQL 唯一约束事务或 Redis `SET NX` + 数据库事务）：

```python
from dataclasses import dataclass
import hashlib
import json
import threading
import time
from typing import Callable


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: dict[str, object]
    headers: dict[str, str]


@dataclass
class IdempotencyRecord:
    fingerprint: str
    status: str  # "IN_PROGRESS" | "COMPLETED"
    created_at: float
    response: HttpResponse | None = None


class IdempotencyMiddleware:
    """生产级 Idempotency-Key 幂等拦截器参考实现（带指纹校验与并发防重）。"""

    def __init__(self, ttl_seconds: float = 86400.0) -> None:
        self._ttl = ttl_seconds
        self._store: dict[str, IdempotencyRecord] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _fingerprint(method: str, path: str, payload: dict[str, object]) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        raw = f"{method.upper()}:{path}:{canonical}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def execute(
        self,
        *,
        client_id: str,
        idempotency_key: str,
        method: str,
        path: str,
        payload: dict[str, object],
        handler: Callable[[dict[str, object]], HttpResponse],
    ) -> HttpResponse:
        scoped_key = f"{client_id}:{idempotency_key}"
        fp = self._fingerprint(method, path, payload)
        now = time.monotonic()

        with self._lock:
            existing = self._store.get(scoped_key)
            if existing is not None and (now - existing.created_at) < self._ttl:
                if existing.fingerprint != fp:
                    return HttpResponse(
                        status=422,
                        body={"title": "Idempotency-Key payload mismatch"},
                        headers={"Content-Type": "application/problem+json"},
                    )
                if existing.status == "IN_PROGRESS":
                    return HttpResponse(
                        status=409,
                        body={"title": "Request with this Idempotency-Key is still in progress"},
                        headers={"Content-Type": "application/problem+json", "Retry-After": "1"},
                    )
                assert existing.response is not None
                # 命中已完成缓存，直接重放原始响应并标记重放头
                replayed_headers = {**existing.response.headers, "X-Idempotent-Replayed": "true"}
                return HttpResponse(
                    status=existing.response.status,
                    body=existing.response.body,
                    headers=replayed_headers,
                )

            # 首次占位：先写入 IN_PROGRESS，防止并发穿透
            self._store[scoped_key] = IdempotencyRecord(
                fingerprint=fp,
                status="IN_PROGRESS",
                created_at=now,
            )

        try:
            response = handler(payload)
        except Exception:
            # 发生未预期 5xx 异常时释放占位，允许客户端安全重试
            with self._lock:
                self._store.pop(scoped_key, None)
            raise

        with self._lock:
            self._store[scoped_key] = IdempotencyRecord(
                fingerprint=fp,
                status="COMPLETED",
                created_at=now,
                response=response,
            )
        return response


# --- 模拟扣款接口与客户端重试验证 ---
middleware = IdempotencyMiddleware()
charge_count = 0


def create_payment(payload: dict[str, object]) -> HttpResponse:
    global charge_count
    charge_count += 1
    return HttpResponse(
        status=201,
        body={"payment_id": f"pay_{charge_count}", "amount": payload["amount"]},
        headers={"Content-Type": "application/json"},
    )


req_body: dict[str, object] = {"order_id": "ord_42", "amount": 9900}

# 第 1 次请求：实际执行扣款
r1 = middleware.execute(
    client_id="merchant_a",
    idempotency_key="idem-uuid-001",
    method="POST",
    path="/v1/payments",
    payload=req_body,
    handler=create_payment,
)
# 第 2 次重试（网络超时重发）：命中重放，不重复扣款
r2 = middleware.execute(
    client_id="merchant_a",
    idempotency_key="idem-uuid-001",
    method="POST",
    path="/v1/payments",
    payload=req_body,
    handler=create_payment,
)
# 第 3 次误用旧 Key 且篡改金额：被指纹拦截返回 422
r3 = middleware.execute(
    client_id="merchant_a",
    idempotency_key="idem-uuid-001",
    method="POST",
    path="/v1/payments",
    payload={"order_id": "ord_42", "amount": 19900},
    handler=create_payment,
)

assert charge_count == 1
assert r1.status == 201 and r2.body == r1.body
assert r2.headers.get("X-Idempotent-Replayed") == "true"
assert r3.status == 422
print(f"实际扣款次数={charge_count}，重放响应={r2.body}，篡改拦截状态码={r3.status}")
```

---

## 精确状态码选型指南与常见误用辨析

许多劣质 API 会把一切响应都包装成 `HTTP 200 OK` 并在 JSON 里放一个 `{"code": 50001}`。这种做法会彻底废掉整个 HTTP 基础设施生态——反向代理（Nginx/Envoy）、CDN、APM 监控告警、浏览器缓存与客户端重试中间件全部依赖标准 HTTP 状态码来判断请求成败、是否可缓存以及是否该触发告警。

### 生产级状态码速查矩阵

| 状态码 | 标准名称 | 精确使用场景 | 契约细节与注意事项 |
| :--- | :--- | :--- | :--- |
| **`200`** | OK | 同步查询成功、全量/局部更新成功 | 响应体包含结果资源或分页列表 |
| **`201`** | Created | `POST`（或 `PUT`）**新建**资源成功 | 推荐同时返回 `Location: /v1/orders/<new_id>` 头指向新资源 |
| **`202`** | Accepted | 请求已校验接收，但由后台异步队列执行（如导出报表、视频转码） | 响应体应返回任务 ID 与轮询状态地址（如 `status_url`） |
| **`204`** | No Content | `DELETE` 成功或不需要返回内容的更新 | **响应体必须完全为空**（不能返回 `{}` 或 `null`） |
| **`304`** | Not Modified | 条件请求（`If-None-Match` / `If-Modified-Since`）命中缓存 | 客户端继续复用本地缓存，节省带宽与服务端序列化开销 |
| **`400`** | Bad Request | 语法层面的畸形请求（非法 JSON 语法、损坏的 UTF-8、缺失必需 Header） | 表示连解析都未通过，与语义校验错误 `422` 区分 |
| **`401`** | Unauthorized | **未认证**（缺少 Token、Token 过期或签名无效） | 应附带 `WWW-Authenticate: Bearer` 响应头，客户端据此跳转登录或刷新 Token |
| **`403`** | Forbidden | **已认证但无权限**（普通用户访问管理员接口、跨租户越权操作） | 重新登录也无法解决，客户端不应盲目刷 Token 重试 |
| **`404`** | Not Found | 资源不存在（或为了防止枚举攻击，对无权访问的私有资源故意伪装为不存在） | 路径拼写错与 ID 不存在均适用 |
| **`409`** | Conflict | 请求本身合法，但与**当前服务端资源状态冲突** | 例如：邮箱已被注册、乐观锁版本号过期、已取消订单不可发货、幂等键在途并发 |
| **`422`** | Unprocessable Content | 语法是合法 JSON，但**字段类型或业务语义校验失败** | 例如：年龄为 `-5`、`end_time <= start_time`；FastAPI / Pydantic 默认校验失败即返回 `422` |
| **`429`** | Too Many Requests | 触发限流配额（Rate Limit） | **必须返回 `Retry-After` 秒数头**，指导客户端执行指数退避 |
| **`500`** | Internal Server Error | 服务端未捕获的逻辑 Bug 或内部崩溃 | **严禁向公网暴露 Python 堆栈 Traceback 或 SQL 语句**，只返回 `request_id` |
| **`502`** | Bad Gateway | 网关/反向代理从上游服务收到非法或断开的响应 | 常见于上游 Uvicorn 进程 OOM 被杀或崩溃重启 |
| **`503`** | Service Unavailable | 服务暂时过载、维护中或依赖数据库不可用（就绪探针失败） | 可配合 `Retry-After`；属于可恢复故障，客户端可按退避策略重试 |
| **`504`** | Gateway Timeout | 网关等待上游应用响应超时 | 常见于慢 SQL、未设超时的外部 HTTP 调用或同步阻塞拖垮事件循环 |

### 三组最高频的状态码误用辨析

1. **`401 Unauthorized` vs `403 Forbidden`**
   HTTP 早期命名把 `401` 叫成了 `Unauthorized`，极具误导性——它在 RFC 9110 中的真实含义是 **Unauthenticated（身份未认证，“你是谁？”）**；而 `403 Forbidden` 才是 **Unauthorized（权限不足，“我知道你是谁，但你不准动这个资源”）**。
2. **`409 Conflict` vs `422 Unprocessable Content`**
   判断标准非常直观：**脱离数据库当前状态，仅看这次请求自身能不能判错？** 如果请求里把订单数量填成了 `-3`，不用查库就知道不合法，用 **`422`**；如果请求合法（买了 2 件商品），但查库发现当前库存只剩 1 件、或者手机号已被他人占用、或者并发更新时 `version` 已被别人改过，这属于**状态冲突**，用 **`409`**。
3. **`400 Bad Request` vs `422 Unprocessable Content`**
   如果客户端传了一段缺右括号的残缺 JSON（`{"name": "alice"`），服务器连反序列化都做不到，返回 **`400`**；如果 JSON 格式完好，只是缺少必填业务字段或邮箱格式不对，现代 API（尤其是 FastAPI 与 GitHub API）推荐统一返回 **`422`**，并在响应体里列出具体出错字段路径。

---

## API 分页设计对比：偏移分页 vs 游标分页

只要列表接口的数据量可能超过几百条，就必须强制分页（同时对 `limit` 设严格上限，如默认 `20`、最大 `100`，防止一次 `limit=1000000` 打爆内存）。工程上有两种主流分页模型，但它们在大数据量和高频写入场景下的表现天差地别。

### 偏移分页（Offset / Limit）的两大致命缺陷

最常见的写法是 `GET /v1/orders?offset=100000&limit=20`，对应 SQL：

```sql
SELECT id, created_at, amount
FROM orders
ORDER BY created_at DESC, id DESC
LIMIT 20 OFFSET 100000;
```

它在生产环境会暴露两个经典问题：

1. **深分页性能雪崩（`O(N)` 扫描）**：数据库无法直接“跳到第 100,000 行”，它必须先扫描并排序前 `100,020` 行，然后把前 `100,000` 行全部丢弃，只返回最后 `20` 行。翻页越深，延迟呈线性恶化。
2. **数据漂移导致的重复与漏读（Pagination Drift）**：当用户在第 1 页浏览时，系统新插入了 2 条最新订单。用户点击“下一页（`offset=20`）”时，原本第 1 页末尾的 2 条订单被挤到了第 `20`、`21` 位，于是用户会在第 2 页**重复看到**刚看过的记录；如果期间有数据被删除，则会有记录被**跳过漏读**。

### 游标分页（Keyset / Cursor Pagination）原理与实现

游标分页彻底抛弃“跳过多少行”的思路，改为告诉数据库：“**给我严格排在上一页最后一条记录之后的 20 条记录**”。

为了保证翻页顺序绝对稳定、绝不丢数据，排序键必须满足**全局严格全序（Total Order）**。如果只按 `created_at` 排序，同一毫秒内创建的多条订单会产生并列，导致翻页边界丢行；正确做法是引入**决胜列（Tie-breaker）**，例如复合索引 `(created_at DESC, id DESC)`，查询条件写为元组比较：

```sql
SELECT id, created_at, amount
FROM orders
WHERE (created_at, id) < (:last_created_at, :last_id)
ORDER BY created_at DESC, id DESC
LIMIT 21;  -- 多查 1 条（limit + 1）即可 O(1) 判断是否还有下一页，无需额外 COUNT(*)！
```

为了让客户端不必关心底层排序列（便于未来演进索引而不破坏契约），服务端把最后一条记录的 `(created_at, id)` 序列化为 **URL-safe Base64 不透明游标（Opaque Cursor）**返回给前端，前端下一页原样带回 `?cursor=...&limit=20` 即可。

| 维度 | 偏移分页（`offset` / `limit`） | 游标分页（`cursor` / `limit`） |
| :--- | :--- | :--- |
| **深分页查询复杂度** | `O(offset + limit)`，越翻越慢 | `O(log N + limit)`（直接走 B+ 树索引范围定位），恒定毫秒级 |
| **高频写入下的稳定性** | 极易出现重复项或漏项 | 边界由记录键值锚定，天然 immune 于头部新增数据 |
| **随机跳页（如直接跳第 8 页）** | 原生支持 | 不支持（只能顺序向前/向后翻页） |
| **典型适用场景** | 后台管理系统小表（总行数 < 1 万且产品强需求跳页） | 信息流、订单流水、审计日志、公开 API、大数据量移动端无限滚动 |

下面用纯 Python 演示完整的 **Base64 不透明游标编解码 + `limit + 1` 探针翻页引擎**（可直接在本地运行验证无重复、无遗漏）：

```python
import base64
from dataclasses import dataclass
import json


@dataclass(frozen=True)
class OrderRow:
    created_at: str  # ISO-8601 UTC 字符串，字典序与时间序严格一致
    order_id: int
    amount: int


def encode_cursor(created_at: str, order_id: int) -> str:
    """将复合排序键编码为 URL 安全的紧凑 Base64 游标（去除末尾 '=' 填充）。"""
    payload = json.dumps({"ts": created_at, "id": order_id}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, int]:
    """还原游标；非法篡改的游标应触发 ValueError，由接口层转为 400/422 错误。"""
    # 补齐 Base64 长度到 4 的倍数
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        data = json.loads(raw.decode("utf-8"))
        ts = data["ts"]
        oid = data["id"]
        if not isinstance(ts, str) or not isinstance(oid, int):
            raise ValueError("游标字段类型非法")
        return ts, oid
    except Exception as exc:
        raise ValueError(f"无效的分页游标: {cursor!r}") from exc


def query_orders_keyset(
    rows: list[OrderRow],
    *,
    cursor: str | None = None,
    limit: int = 2,
) -> dict[str, object]:
    """模拟按 (created_at DESC, order_id DESC) 建有复合索引的游标分页查询。"""
    if not (1 <= limit <= 100):
        raise ValueError("limit 必须在 1 到 100 之间")

    # 模拟数据库复合索引顺序：时间倒序 + ID 倒序
    ordered = sorted(rows, key=lambda r: (r.created_at, r.order_id), reverse=True)

    if cursor is not None:
        last_ts, last_id = decode_cursor(cursor)
        # 等价于 SQL: WHERE (created_at, id) < (:last_ts, :last_id)
        ordered = [r for r in ordered if (r.created_at, r.order_id) < (last_ts, last_id)]

    # 经典 limit + 1 技巧：多取 1 条判断 has_more，避免昂贵的 SELECT COUNT(*)
    window = ordered[: limit + 1]
    has_more = len(window) > limit
    items = window[:limit]

    next_cursor = (
        encode_cursor(items[-1].created_at, items[-1].order_id)
        if has_more and items
        else None
    )
    return {
        "items": items,
        "has_more": has_more,
        "next_cursor": next_cursor,
    }


# 模拟 5 条订单，故意包含两条同一毫秒创建的记录，测试决胜列 order_id 的稳定性
db_orders = [
    OrderRow("2026-05-01T10:00:00Z", 101, 500),
    OrderRow("2026-05-01T10:00:05Z", 102, 800),
    OrderRow("2026-05-01T10:00:05Z", 103, 900),  # 与 102 时间戳完全相同！
    OrderRow("2026-05-01T10:00:10Z", 104, 1200),
    OrderRow("2026-05-01T10:00:15Z", 105, 1500),
]

page1 = query_orders_keyset(db_orders, limit=2)
assert [r.order_id for r in page1["items"]] == [105, 104]  # type: ignore[union-attr]
assert page1["has_more"] is True

# 关键场景：在用户翻第 2 页前，线上新插入 1 条最新订单 106！
db_orders.append(OrderRow("2026-05-01T10:00:20Z", 106, 2000))

page2 = query_orders_keyset(db_orders, cursor=str(page1["next_cursor"]), limit=2)
# 游标精确锚定在 (10:00:10Z, 104) 之后，完全不受新插入 106 影响，且同时间戳 103/102 无漏读
assert [r.order_id for r in page2["items"]] == [103, 102]  # type: ignore[union-attr]

page3 = query_orders_keyset(db_orders, cursor=str(page2["next_cursor"]), limit=2)
assert [r.order_id for r in page3["items"]] == [101]  # type: ignore[union-attr]
assert page3["has_more"] is False and page3["next_cursor"] is None
print("游标分页验证通过，第 1 页游标:", page1["next_cursor"])
```

---

## 统一错误响应契约：RFC 9457 Problem Details

如果一个后端服务里，鉴权中间件返回 `{"err": "no token"}`，参数校验返回 `{"detail": [...]}`, 而业务代码返回 `{"message": "余额不足", "errorCode": 1002}`，调用方就必须为每种接口写一套脆弱的 `if/else` 错误解析逻辑。

业界公认的标准解法是采用 **RFC 9457（Problem Details for HTTP APIs，取代旧版 RFC 7807）**，将所有 4xx / 5xx 错误响应统一为媒体类型 **`application/problem+json`**，固定包含五个核心字段与按需扩展的诊断字段：

```json
{
  "type": "https://api.example.com/problems/insufficient-balance",
  "title": "Insufficient Account Balance",
  "status": 409,
  "detail": "账户可用余额为 50.00 元，不足以支付订单总额 99.00 元。",
  "instance": "/v1/orders/ord_01J9X7K2M4/pay",
  "request_id": "req_8f2a9c10d4b7",
  "errors": [
    {
      "field": "amount",
      "reason": "exceeds_available_balance",
      "available": 5000,
      "required": 9900
    }
  ]
}
```

每个字段都有清晰的机器或人类消费职责：

| 字段 | 类型 | 职责说明 |
| :--- | :--- | :--- |
| **`type`** | URI 引用 | 标识该类错误的**机器可读唯一类型**（理想情况指向错误说明文档页；无独立类型时默认为 `"about:blank"`）。调用方 SDK 应根据 `type` 做分支处理，而不是用正则去匹配中文 `detail` 文案！ |
| **`title`** | 字符串 | 该错误类型的简短、稳定的人类可读摘要，不应随单次请求实例动态变化 |
| **`status`** | 整数 | 与 HTTP 响应状态码保持完全一致（方便日志或代理透传后仍能识别状态码） |
| **`detail`** | 字符串 | 针对**本次具体失败实例**的详细解释（可包含业务提示，但绝不泄漏内部 SQL 或堆栈） |
| **`instance`** | URI 引用 | 标识发生本次具体问题的资源路径或事件追踪 URI |
| **`request_id` / `errors`** | 扩展成员 | RFC 9457 原生允许添加顶层扩展字段：放入全链路追踪 ID 方便客服排障，或在 `422` 场景下放入字段级 `errors` 列表供前端表单高亮定位 |

---

## 版本演进与鉴权安全基础

### API 版本演进策略与向后兼容原则

对外发布的 API 一旦被外部客户端、移动 App 或合作方接入，就不可能要求所有调用方在某一分钟内同步升级。优秀的契约设计遵循**“尽可能向后兼容演进，非破坏性变更不升大版本”**：

- **安全（向后兼容）的变更**：响应体**新增可选字段**、请求体新增带默认值的可选参数、新增全新端点、新增枚举值（要求客户端默认忽略未知字段）。
- **破坏性（Breaking）的变更**：删除或重命名已有字段、改变字段数据类型（如 `int` 改成 `str`）、将原本可选的请求字段改为必填、改变状态码语义。此类变更必须引入新主版本（如 `/v1/...` 演进到 `/v2/...`），并在旧版本响应头中通过 **`Deprecation`** 和 **`Sunset`** 头提前通告下线日期。

在路由路径版本（`/v1/orders`）与 Header 版本（`Accept: application/vnd.example.v2+json`）之间，**绝大多数团队首选路径前缀 `/v1/`**——因为它对浏览器调试、OpenAPI 文档分组、网关路由转发以及日志排查都最直观透明。

### Bearer Token、JWT 边界与安全铁律

现代无状态 API 普遍采用 `Authorization: Bearer <token>` 请求头传递身份凭证，其中最常见的是 **JWT（JSON Web Token，RFC 7519）**。理解 JWT 时必须守住三条安全底线：

```mermaid
flowchart LR
    H["Header (Base64URL)<br/>alg: EdDSA / RS256<br/>typ: JWT"] --- P["Payload (Base64URL)<br/>sub, exp, iat, scope<br/>纯明文编码，任何人可解码！"] --- S["Signature<br/>私钥对 Header.Payload 签名<br/>仅防篡改，绝不加密！"]
```

1. **JWT 是“防篡改签名（JWS）”，不是“加密”**：它的 Header 与 Payload 只是普通的 **Base64URL 编码**，任何拿到令牌的人一秒就能解码看清全部内容。**绝对禁止**在 JWT Payload 中放入用户密码、手机号、身份证号、银行卡号或内部密钥，只应存放最小身份声明（如 `sub` 用户 ID、`exp` 过期时间、`iss` 签发方、`scope` 权限集）。
2. **服务端验签必须显式白名单锁定算法（`algorithms=["RS256"]` 或 `["EdDSA"]`）**：绝不能盲信 Token 头部自己宣称的 `alg`（历史上臭名昭著的 `alg: none` 漏洞与公钥误当 HMAC 对称密钥漏洞皆源于此），且必须强制校验 `exp`、`iss` 与 `aud`。
3. **短生命周期 Access Token + 可吊销 Refresh Token**：由于无状态 JWT 一旦签发在过期前难以立即吊销，生产环境应把 Access Token 有效期控制在较短窗口（如 5–15 分钟），配合服务端可随时吊销的 Refresh Token 轮换机制；涉及账号封禁或修改密码等高危场景，还应引入短 TTL 黑名单或用户级 `token_version` 校验。

!!! tip "延伸阅读"
    进入下一章 [Pydantic v2 数据校验与序列化](02-pydantic-v2.md) 后，我们将学习如何用 Python 类型系统把本章设计的请求/响应契约、字段约束与 RFC 9457 错误详情落成强类型的声明式代码。

---

## 练习与实战

### 练习 1：实现 RFC 9457 Problem Details 构造器与校验错误转换器

请使用 Python 标准库编写一个不可变数据类 `ProblemDetail` 及辅助函数 `from_validation_errors(instance: str, request_id: str, field_errors: list[dict[str, str]]) -> ProblemDetail`，要求：

1. `ProblemDetail.to_response()` 返回一个元组 `(status_code, headers, json_body_str)`，其中 `headers["Content-Type"]` 必须为 `"application/problem+json; charset=utf-8"`；
2. 当未提供自定义 `type` 时默认使用 `"about:blank"`；可选扩展字段（如 `request_id`、`errors`）仅在非空时输出，避免产生多余的 `null` 键；
3. `from_validation_errors` 构造状态码为 `422`、包含规范化 `errors` 列表的 Problem Details 对象，并通过断言验证 JSON 输出结构。

??? success "点击查看答案与解析"
    **核心思路**：将 RFC 9457 的标准字段与扩展字典清晰解耦，序列化时严格保证 `Content-Type: application/problem+json`，且对可选字段做非空裁剪，使响应既严格符合 RFC 9457 又保持载荷精简。

    ```python
    from dataclasses import dataclass, field
    import json
    from typing import Any


    @dataclass(frozen=True)
    class ProblemDetail:
        title: str
        status: int
        type: str = "about:blank"
        detail: str | None = None
        instance: str | None = None
        extensions: dict[str, Any] = field(default_factory=dict)

        def to_dict(self) -> dict[str, Any]:
            body: dict[str, Any] = {
                "type": self.type,
                "title": self.title,
                "status": self.status,
            }
            if self.detail is not None:
                body["detail"] = self.detail
            if self.instance is not None:
                body["instance"] = self.instance
            for key, value in self.extensions.items():
                if key in body:
                    raise ValueError(f"扩展字段不可覆盖 RFC 9457 保留字段: {key}")
                if value is not None:
                    body[key] = value
            return body

        def to_response(self) -> tuple[int, dict[str, str], str]:
            headers = {"Content-Type": "application/problem+json; charset=utf-8"}
            payload = json.dumps(self.to_dict(), ensure_ascii=False)
            return self.status, headers, payload


    def from_validation_errors(
        *,
        instance: str,
        request_id: str,
        field_errors: list[dict[str, str]],
    ) -> ProblemDetail:
        return ProblemDetail(
            type="https://api.example.com/problems/validation-error",
            title="Request Validation Failed",
            status=422,
            detail=f"共有 {len(field_errors)} 个请求字段未通过契约校验。",
            instance=instance,
            extensions={
                "request_id": request_id,
                "errors": field_errors,
            },
        )


    problem = from_validation_errors(
        instance="/v1/orders",
        request_id="req_2026_abc",
        field_errors=[
            {"field": "quantity", "reason": "must be greater than 0"},
            {"field": "sku", "reason": "invalid SKU pattern"},
        ],
    )
    status_code, headers, body_text = problem.to_response()
    parsed = json.loads(body_text)

    assert status_code == 422
    assert headers["Content-Type"] == "application/problem+json; charset=utf-8"
    assert parsed["status"] == 422
    assert parsed["request_id"] == "req_2026_abc"
    assert len(parsed["errors"]) == 2
    print("RFC 9457 响应体:", body_text)
    ```

### 练习 2：为带过期时间与异常恢复的幂等拦截器补齐“在途并发拦截”测试

在实际高并发支付场景中，如果第 1 个请求正在调用下游银行网关（耗时 100ms），此时第 2 个携带相同 `Idempotency-Key` 的并发请求在第 20ms 到达，系统绝不能让两者同时进入扣款函数。请编写一段多线程验证程序，使用 `threading.Event` 精确卡住第 1 个请求的执行，断言：

1. 第 1 个请求未结束时，并发到达的同 Key 请求立即收到 `409 Conflict` 且响应头带有 `Retry-After`；
2. 放行第 1 个请求完成后，第 3 个同 Key 请求命中已完成缓存并返回 `201` 与 `X-Idempotent-Replayed: true`，且底层业务处理器全程仅被调用 1 次。

??? success "点击查看答案与解析"
    **核心思路**：利用 `threading.Event` 构造确定性的并发窗口（无需脆弱的 `time.sleep` 竞态等待）：`entered` 通知主线程“第 1 个请求已经抢到 `IN_PROGRESS` 占位并进入业务函数”，主线程立刻发第 2 个并发请求验证 `409`，随后置位 `release` 让第 1 个请求收尾。

    ```python
    from dataclasses import dataclass
    import hashlib
    import json
    import threading
    import time
    from typing import Callable


    @dataclass(frozen=True)
    class Response:
        status: int
        body: dict[str, object]
        headers: dict[str, str]


    @dataclass
    class Entry:
        fp: str
        state: str
        created_at: float
        resp: Response | None = None


    class IdempotencyGuard:
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._entries: dict[str, Entry] = {}

        def handle(
            self,
            key: str,
            payload: dict[str, object],
            fn: Callable[[dict[str, object]], Response],
        ) -> Response:
            fp = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            with self._lock:
                rec = self._entries.get(key)
                if rec is not None:
                    if rec.fp != fp:
                        return Response(422, {"title": "Payload mismatch"}, {})
                    if rec.state == "IN_PROGRESS":
                        return Response(409, {"title": "Concurrent conflict"}, {"Retry-After": "1"})
                    assert rec.resp is not None
                    return Response(rec.resp.status, rec.resp.body, {**rec.resp.headers, "X-Idempotent-Replayed": "true"})
                self._entries[key] = Entry(fp=fp, state="IN_PROGRESS", created_at=time.monotonic())

            try:
                resp = fn(payload)
            except Exception:
                with self._lock:
                    self._entries.pop(key, None)
                raise

            with self._lock:
                self._entries[key] = Entry(fp=fp, state="COMPLETED", created_at=time.monotonic(), resp=resp)
            return resp


    guard = IdempotencyGuard()
    entered = threading.Event()
    release = threading.Event()
    calls = 0
    first_result: list[Response] = []


    def slow_charge(payload: dict[str, object]) -> Response:
        global calls
        calls += 1
        entered.set()      # 通知主线程：我已持有 IN_PROGRESS 状态并进入慢操作
        release.wait(2.0)  # 等待主线程放行
        return Response(201, {"charged": payload["amount"]}, {})


    body: dict[str, object] = {"amount": 5000}
    worker = threading.Thread(
        target=lambda: first_result.append(guard.handle("pay-key-9", body, slow_charge))
    )
    worker.start()

    assert entered.wait(2.0), "首个请求未能进入处理器"
    # 在第 1 个请求尚未返回时，发起并发同 Key 请求
    r_concurrent = guard.handle("pay-key-9", body, slow_charge)
    assert r_concurrent.status == 409
    assert r_concurrent.headers.get("Retry-After") == "1"

    # 放行第 1 个请求并等待完成
    release.set()
    worker.join(timeout=2.0)
    assert first_result[0].status == 201

    # 完成后再次重试应命中重放
    r_replay = guard.handle("pay-key-9", body, slow_charge)
    assert r_replay.status == 201
    assert r_replay.headers.get("X-Idempotent-Replayed") == "true"
    assert calls == 1
    print("并发在途拦截与重放验证全部通过！")
    ```

### 练习 3：为游标分页增加 HMAC 防篡改签名

普通的 Base64 游标只是编码而非签名，好奇或恶意的调用方可能自行解码并修改里面的排序键甚至注入极端值。请为本章的 `encode_cursor` / `decode_cursor` 增加 **HMAC-SHA256 完整性签名**（格式如 `<base64_payload>.<base64_sig>`），使用 `hmac.compare_digest` 执行常量时间验签，验证正常游标能无损还原，而被篡改任意 1 个字符的游标会立即抛出 `ValueError`。

??? success "点击查看答案与解析"
    **核心思路**：游标防篡改不需要重型加密，只需在 URL-safe Base64 载荷后拼接一段服务端私钥生成的 HMAC-SHA256 截断摘要（如前 16 字节即可提供 128-bit 抗碰撞强度），并在解码前**先用 `hmac.compare_digest` 验签再执行 `json.loads`**，杜绝不可信输入进入反序列化阶段。

    ```python
    import base64
    import hashlib
    import hmac
    import json


    def _b64_encode(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


    def _b64_decode(token: str) -> bytes:
        padding = "=" * (-len(token) % 4)
        return base64.urlsafe_b64decode(token + padding)


    def sign_cursor(created_at: str, order_id: int, secret: bytes) -> str:
        payload_bytes = json.dumps({"ts": created_at, "id": order_id}, separators=(",", ":")).encode("utf-8")
        encoded_payload = _b64_encode(payload_bytes)
        sig = hmac.new(secret, encoded_payload.encode("ascii"), hashlib.sha256).digest()[:16]
        return f"{encoded_payload}.{_b64_encode(sig)}"


    def verify_cursor(cursor: str, secret: bytes) -> tuple[str, int]:
        parts = cursor.split(".")
        if len(parts) != 2:
            raise ValueError("游标格式非法：缺少签名段")
        encoded_payload, encoded_sig = parts
        expected_sig = hmac.new(secret, encoded_payload.encode("ascii"), hashlib.sha256).digest()[:16]
        try:
            actual_sig = _b64_decode(encoded_sig)
        except Exception as exc:
            raise ValueError("游标签名解码失败") from exc

        if not hmac.compare_digest(actual_sig, expected_sig):
            raise ValueError("游标签名校验失败，疑似被篡改")

        data = json.loads(_b64_decode(encoded_payload).decode("utf-8"))
        return str(data["ts"]), int(data["id"])


    secret_key = b"cursor-hmac-secret-key-2026"
    token = sign_cursor("2026-05-01T10:00:10Z", 104, secret_key)
    assert verify_cursor(token, secret_key) == ("2026-05-01T10:00:10Z", 104)

    # 篡改载荷部分任意 1 个字符，应立即被验签拒绝
    tampered = ("A" if token[0] != "A" else "B") + token[1:]
    try:
        verify_cursor(tampered, secret_key)
    except ValueError as err:
        print("成功拦截篡改游标:", err)
    else:
        raise AssertionError("预期应拦截篡改游标")
    ```
