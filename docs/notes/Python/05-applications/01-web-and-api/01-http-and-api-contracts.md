# HTTP 接口与 API 契约

本文整理 HTTP 接口设计中的核心协议语义与工程契约，涵盖请求与响应结构、方法安全性与幂等性、`Idempotency-Key` 防重机制、状态码选型、游标分页、RFC 9457 统一错误响应，以及版本演进与鉴权边界。标准库示例基于 Python 3.14（兼容 Python 3.12+）。

客户端超时只说明调用方未在期限内收到回复，并不能证明服务端没有提交数据。设计对外接口时，先约定请求识别、重试语义、分页排序与错误格式，再进入框架实现，能减少联调和线上排障成本。

## HTTP 请求与响应结构 { #http }

HTTP 是一种无状态、基于“请求—响应（Request–Response）”模型的语义协议。HTTP/2 与 HTTP/3 在传输层引入了二进制分帧与多路复用以提升吞吐，但上层的方法、路径、头部、状态码和消息体模型与 HTTP/1.1 保持一致。

一条完整的 HTTP 报文由**起始行（Start Line）**、**头部字段（Headers）**和可选的**消息体（Body）**三部分组成：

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

### URL 定位与参数分层

清晰的 API 路径通常用名词复数表达资源层级，把筛选、排序、分页等修饰条件放到查询参数中，将鉴权与协议元信息放进请求头：

| 报文位置 | 职责 | 合理写法 | 常见反模式 |
| :--- | :--- | :--- | :--- |
| 路径参数（Path） | 唯一标识单个资源或子资源层级 | `/v1/users/42/orders/ord_9` | `/v1/getOrderById?id=ord_9`（动词进入路径） |
| 查询参数（Query） | 过滤、排序、分页、字段裁剪 | `/v1/orders?status=paid&limit=20` | 将密码或令牌放在 `?token=...`（容易落入代理和网关访问日志） |
| 请求头（Header） | 认证凭证、内容协商、幂等键、链路追踪 ID | `Authorization`、`Idempotency-Key`、`X-Request-ID` | 把核心业务实体塞进自定义 Header |
| 消息体（Body） | 创建或修改资源的结构化载荷 | `{"sku": "A1", "quantity": 2}` | 在 `GET` 请求中携带 Body（不少网关、CDN 与代理会直接忽略） |

### 内容协商：`Content-Type` 与 `Accept`

这两个头部字段容易混淆，可以按数据流方向区分：

- **`Content-Type`**：声明**当前报文 Body** 的媒体类型（MIME Type）。客户端发 `POST` 时告知服务端自己发的是 `application/json` 还是 `multipart/form-data`；服务端回包时告知客户端响应体是 `application/json`、`application/problem+json` 还是 `text/event-stream`。若请求体格式不被服务端支持，应返回 `415 Unsupported Media Type`。
- **`Accept`**：客户端声明自己能解析哪些响应格式（如 `Accept: application/json` 或 `Accept: text/csv`）。若服务端无法提供任何匹配格式，应返回 `406 Not Acceptable`。

使用标准库 `urllib.parse` 可以直接拆解请求目标中的路径段与多值查询参数：

```python
from urllib.parse import parse_qs, urlsplit


def inspect_request_target(raw_target: str) -> dict[str, object]:
    parts = urlsplit(raw_target)
    segments = [seg for seg in parts.path.split("/") if seg]
    # parse_qs 保留重复键（如 ?tag=vip&tag=urgent），避免丢失多值过滤条件
    query = parse_qs(parts.query, keep_blank_values=False)
    return {
        "path": parts.path,
        "segments": segments,
        "query": query,
    }


parsed = inspect_request_target("/v1/orders/ord_1024?status=paid&tag=vip&tag=urgent")
print(parsed)
```

输出：

```text
{'path': '/v1/orders/ord_1024', 'segments': ['v1', 'orders', 'ord_1024'], 'query': {'status': ['paid'], 'tag': ['vip', 'urgent']}}
```

## 方法语义与幂等性 { #http_1 }

RFC 9110 为 HTTP 方法定义了两项关键属性：

1. **安全性（Safe）**：请求语义为只读，不会改变服务端资源状态。浏览器预加载、搜索引擎爬虫和代理缓存可以安全地重复发起安全方法。
2. **幂等性（Idempotent）**：同一请求执行 1 次与连续执行 N 次，对服务端**最终资源状态**的影响相同。幂等并不要求每次响应的状态码或正文完全一致——例如第一次 `DELETE /orders/1` 返回 `204`，第二次返回 `404`，但服务端最终状态都是该订单不存在，因此 `DELETE` 属于幂等方法。

| HTTP 方法 | 语义定位 | 安全性（Safe） | 幂等性（Idempotent） | 允许携带 Body | 网络超时后能否直接自动重试 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `GET` | 读取资源表示 | 是 | 是 | 否（语义未定义） | 可以 |
| `HEAD` | 仅读取响应头（检查存在性、长度、ETag） | 是 | 是 | 否 | 可以 |
| `OPTIONS` | 查询服务器支持的通信选项（CORS 预检） | 是 | 是 | 否 | 可以 |
| `PUT` | 用完整新表示全量替换目标资源（或按指定 ID 创建） | 否 | 是 | 是 | 可以（并发写通常配合 `If-Match`） |
| `DELETE` | 删除目标资源 | 否 | 是 | 否（不建议） | 可以 |
| `POST` | 创建新资源、触发非幂等业务动作（如扣款、发券） | 否 | 否 | 是 | 不能盲目重试（需配合 `Idempotency-Key`） |
| `PATCH` | 对资源执行局部修改 | 否 | 默认否（取决于补丁语义） | 是 | 仅在幂等补丁语义或带幂等键时可重试 |

`PATCH` 在规范中不具备天然幂等性。如果补丁语义是赋值覆盖（如把 `nickname` 设为 `"Alice"`），执行多次最终状态一致；但如果补丁语义是追加或增量修改（如 JSON Patch 的 `{"op": "add", "path": "/tags/-", "value": "vip"}` 或 `{"delta_balance": -100}`），连续执行两次就会重复追加或重复扣款。因此 RFC 9110 将 `PATCH` 定义为非幂等方法。

### 网络超时重试与 `Idempotency-Key` 机制

真实网络环境中，客户端触发 `ReadTimeout` 时，服务端可能已经完成扣款与落库，只是响应在返回途中丢失。若客户端此时直接重发 `POST /v1/payments`，就会产生重复扣款或重复建单。

```mermaid
sequenceDiagram
    participant C as 客户端 (App / SDK)
    participant G as 服务端幂等拦截层
    participant DB as 事务数据库 (业务表 + 幂等表)

    C->>G: 1. POST /v1/payments (Idempotency-Key: key-123, amount=9900)
    G->>DB: 2. 写入占位记录 (key-123, fingerprint, status=IN_PROGRESS)
    DB-->>G: 占位成功
    G->>DB: 3. 执行扣款并保存结果 (status=COMPLETED, code=201)
    G--xC: 4. 响应丢包 (客户端触发 ReadTimeout)

    Note over C,G: 客户端携带相同 Idempotency-Key 重试
    C->>G: 5. POST /v1/payments (Idempotency-Key: key-123, amount=9900)
    G->>DB: 6. 命中 key-123，核对请求指纹一致且 status=COMPLETED
    G-->>C: 7. 直接重放已保存的 201 响应，不再执行扣款
```

参考 IETF `Idempotency-Key` 请求头草案与主流支付接口实践，服务端防重机制通常包含四层约束：

1. **客户端绑定业务意图生成唯一键**：每次用户操作（例如点击“确认支付”）生成一个高熵 UUID 或 ULID，通过 `Idempotency-Key` 头发送，并在针对该次操作的全部重试中保持不变；发起新业务操作时再更换新键。
2. **作用域唯一键与状态持久化**：服务端以 `(tenant_id, endpoint, idempotency_key)` 作为唯一约束，记录执行状态（`IN_PROGRESS` / `COMPLETED`）、请求载荷 SHA-256 指纹、已提交响应与过期时间（常见 TTL 为 24 小时），并在数据库事务中协调幂等记录与业务写入。
3. **请求参数篡改拦截（`422`）**：若同一个 `Idempotency-Key` 再次提交时路径或 Body 指纹与首次不同（例如金额从 `9900` 改为 `19900`），应直接拒绝并返回 `422 Unprocessable Content`（部分接口约定返回 `409`），避免客户端误复用旧键导致参数错乱。
4. **并发在途拦截（`409`）**：若首次请求仍在执行（`status == "IN_PROGRESS"`）时收到并发重发，立即返回 `409 Conflict` 并附带 `Retry-After` 头提示稍后重试；若首次执行抛出未预期异常导致业务未提交，应释放占位记录，允许调用方安全重试。

下面用纯 Python 演示服务端幂等拦截的核心语义。进程内字典与线程锁仅用于表达状态机逻辑，多实例部署时应将存储与锁替换为数据库唯一约束事务或分布式锁与持久化存储：

```python
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import threading
import time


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
        scoped_key = f"{client_id}:{method.upper()}:{path}:{idempotency_key}"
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
                if existing.status == "IN_PROGRESS" or existing.response is None:
                    return HttpResponse(
                        status=409,
                        body={"title": "Request with this Idempotency-Key is still in progress"},
                        headers={
                            "Content-Type": "application/problem+json",
                            "Retry-After": "1",
                        },
                    )
                replayed_headers = {**existing.response.headers, "X-Idempotent-Replayed": "true"}
                return HttpResponse(
                    status=existing.response.status,
                    body=existing.response.body,
                    headers=replayed_headers,
                )

            self._store[scoped_key] = IdempotencyRecord(
                fingerprint=fp,
                status="IN_PROGRESS",
                created_at=now,
            )

        try:
            response = handler(payload)
        except Exception:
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
# 第 2 次重试：命中已完成记录，直接重放
r2 = middleware.execute(
    client_id="merchant_a",
    idempotency_key="idem-uuid-001",
    method="POST",
    path="/v1/payments",
    payload=req_body,
    handler=create_payment,
)
# 第 3 次误用旧键并修改金额：被请求指纹拦截
r3 = middleware.execute(
    client_id="merchant_a",
    idempotency_key="idem-uuid-001",
    method="POST",
    path="/v1/payments",
    payload={"order_id": "ord_42", "amount": 19900},
    handler=create_payment,
)

print("首次响应:", r1.status, r1.body)
print("重试响应:", r2.status, r2.body, "replayed=", r2.headers.get("X-Idempotent-Replayed"))
print("篡改拦截:", r3.status, r3.body)
print("实际扣款次数:", charge_count)
```

输出：

```text
首次响应: 201 {'payment_id': 'pay_1', 'amount': 9900}
重试响应: 201 {'payment_id': 'pay_1', 'amount': 9900} replayed= true
篡改拦截: 422 {'title': 'Idempotency-Key payload mismatch'}
实际扣款次数: 1
```

## 状态码语义与选型 { #_1 }

合理的状态码能让调用方区分“请求本身有问题”“资源当前状态冲突”和“服务端临时故障”，进而决定是修正参数、提示用户还是执行退避重试。

| 状态码 | 标准名称 | 适用场景 | 契约细节与注意事项 |
| :--- | :--- | :--- | :--- |
| `200` | OK | 同步查询、更新成功 | 响应体返回目标资源或列表结果 |
| `201` | Created | `POST`（或 `PUT`）新建资源成功 | 建议同时返回 `Location: /v1/orders/<new_id>` 指向新资源 |
| `202` | Accepted | 请求已校验接收，转入后台异步队列执行 | 响应体应提供任务 ID 与状态查询地址（如 `status_url`） |
| `204` | No Content | `DELETE` 成功或无须返回体的更新 | 响应体必须为空，不能附带 `{}` 或 `null` |
| `304` | Not Modified | 条件请求（`If-None-Match` / `If-Modified-Since`）命中缓存 | 客户端继续复用本地缓存，节省序列化与传输带宽 |
| `400` | Bad Request | 报文语法错误（非法 JSON、损坏的 UTF-8、缺失必需传输头） | 表示反序列化或协议解析失败，与语义校验错误 `422` 区分 |
| `401` | Unauthorized | 未认证（缺少令牌、令牌过期或签名无效） | 建议附带 `WWW-Authenticate: Bearer`，提示刷新凭证或重新登录 |
| `403` | Forbidden | 已认证但无权限（普通用户访问管理接口、跨租户访问） | 刷新令牌或重新登录也无法解决，客户端不应自动重试 |
| `404` | Not Found | 资源不存在（或对无权访问的私有资源统一返回以防 ID 枚举） | 路径不存在与资源 ID 不存在均适用 |
| `409` | Conflict | 请求格式合法，但与服务端当前状态冲突 | 如邮箱已注册、乐观锁版本过期、已取消订单不可发货、幂等键在途并发 |
| `422` | Unprocessable Content | 语法为合法 JSON，但字段类型或业务约束未通过 | 如数量为负数、`end_time <= start_time`；FastAPI / Pydantic 校验失败默认返回 `422` |
| `429` | Too Many Requests | 触发限流配额（Rate Limit） | 应返回 `Retry-After` 头，指导调用方按退避策略等待 |
| `500` | Internal Server Error | 服务端未捕获异常或内部错误 | 不向外部暴露 Python 堆栈 Traceback 或 SQL 语句，仅返回 `request_id` |
| `502` | Bad Gateway | 反向代理或网关从上游服务收到非法或断开的响应 | 常见于上游应用进程崩溃、重启或 OOM 被终止 |
| `503` | Service Unavailable | 服务暂时过载、维护中或核心依赖不可用 | 可配合 `Retry-After`，属于可恢复故障，客户端可按退避策略重试 |
| `504` | Gateway Timeout | 网关等待上游应用响应超时 | 常见于慢 SQL、未设超时的下游 HTTP 调用或同步阻塞占满事件循环 |

### 容易混淆的三组状态码

- **`401 Unauthorized` 与 `403 Forbidden`**：历史命名把 `401` 称为 `Unauthorized`，但它在 RFC 9110 中的实际语义是 **Unauthenticated（身份未验证）**；`403 Forbidden` 才表示**已识别身份但无访问权限**。
- **`409 Conflict` 与 `422 Unprocessable Content`**：判断依据是“不查数据库，仅看本次请求本身能否判错”。订单数量填了 `-3`，脱离任何状态即可判为非法，用 `422`；订单数量填了 `2`，但查库后发现库存仅剩 `1` 或并发更新版本号过期，属于当前资源状态冲突，用 `409`。
- **`400 Bad Request` 与 `422 Unprocessable Content`**：残缺的 JSON（如 `{"name": "alice"`）连语法解析都无法完成，返回 `400`；JSON 语法合法但缺少必填字段或邮箱格式不符，现代 HTTP API（如 FastAPI 与 GitHub API）普遍返回 `422`，并在响应体中列出字段级错误列表。

## 分页与稳定排序 { #api-vs }

列表接口如果不限制返回条数，单次查询就可能拖垮内存与网络带宽。常见分页方案有偏移分页与游标分页两类。

### 偏移分页的局限

偏移分页形如 `GET /v1/orders?offset=100000&limit=20`，对应 SQL：

```sql
SELECT id, created_at, amount
FROM orders
ORDER BY created_at DESC, id DESC
LIMIT 20 OFFSET 100000;
```

数据量增大或写入频繁时，偏移分页会暴露两类问题：

1. **深分页线性扫描（`O(offset + limit)`）**：数据库无法直接定位到第 100,000 行，仍需扫描并丢弃前 100,000 行记录，页码越深延迟越高。
2. **翻页数据漂移（Pagination Drift）**：用户阅读第 1 页期间，若头部新插入 2 条记录，翻到第 2 页（`offset=20`）时，第 1 页末尾的 2 条记录会被挤入第 2 页造成重复；若期间有记录被删除，则会有记录被跳过漏读。

### 游标分页（Keyset Pagination）与复合排序键

游标分页改为查询“严格排在上一页最后一条记录之后的 `limit` 条记录”。为避免同一时间戳存在多条记录导致边界漏行，排序键需要构成全局严格全序——常见做法是将唯一主键作为第二排序键（决胜列），例如建立复合索引 `(created_at DESC, id DESC)`，查询使用元组比较：

```sql
SELECT id, created_at, amount
FROM orders
WHERE (created_at, id) < (:last_created_at, :last_id)
ORDER BY created_at DESC, id DESC
LIMIT 21;  -- 多取 1 条（limit + 1），无需额外的 SELECT COUNT(*) 即可判断 has_more
```

为避免客户端耦合底层排序字段名，服务端通常将末尾记录的 `(created_at, id)` 序列化为 URL 安全的 Base64 不透明游标（Opaque Cursor），调用方下一页只需原样带回 `?cursor=...&limit=20`。

| 维度 | 偏移分页（`offset` / `limit`） | 游标分页（`cursor` / `limit`） |
| :--- | :--- | :--- |
| 深分页查询复杂度 | `O(offset + limit)`，随页码线性变慢 | `O(log N + limit)`（走索引范围扫描），延迟稳定 |
| 高频写入下的稳定性 | 容易出现重复或漏读 | 锚定在上一页末尾键值，不受头部新增数据影响 |
| 随机跳页（如直跳第 8 页） | 支持 | 不支持（仅适合顺序翻页） |
| 适用场景 | 后台管理小表（行数较少且需要页码跳转） | 信息流、订单流水、审计日志、公开 API 与大表遍历 |

下面的纯 Python 实现演示了 Base64 游标编解码与 `limit + 1` 翻页逻辑，同时验证同时间戳记录和翻页期间头部新插入记录时的边界稳定性：

```python
import base64
from dataclasses import dataclass
import json


@dataclass(frozen=True)
class OrderRow:
    created_at: str  # ISO-8601 UTC 字符串，字典序与时间序一致
    order_id: int
    amount: int


def encode_cursor(created_at: str, order_id: int) -> str:
    payload = json.dumps({"ts": created_at, "id": order_id}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, int]:
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        data = json.loads(raw.decode("utf-8"))
        ts = data["ts"]
        oid = data["id"]
        if not isinstance(ts, str) or type(oid) is not int:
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
    if not (1 <= limit <= 100):
        raise ValueError("limit 必须在 1 到 100 之间")

    ordered = sorted(rows, key=lambda r: (r.created_at, r.order_id), reverse=True)

    if cursor is not None:
        last_ts, last_id = decode_cursor(cursor)
        ordered = [r for r in ordered if (r.created_at, r.order_id) < (last_ts, last_id)]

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


db_orders = [
    OrderRow("2026-05-01T10:00:00Z", 101, 500),
    OrderRow("2026-05-01T10:00:05Z", 102, 800),
    OrderRow("2026-05-01T10:00:05Z", 103, 900),  # 与 102 时间戳相同，依赖 order_id 排序
    OrderRow("2026-05-01T10:00:10Z", 104, 1200),
    OrderRow("2026-05-01T10:00:15Z", 105, 1500),
]

page1 = query_orders_keyset(db_orders, limit=2)
print("第 1 页:", [r.order_id for r in page1["items"]], "has_more=", page1["has_more"])

# 翻第 2 页前，头部新插入一条最新订单 106
db_orders.append(OrderRow("2026-05-01T10:00:20Z", 106, 2000))

page2 = query_orders_keyset(db_orders, cursor=str(page1["next_cursor"]), limit=2)
print("第 2 页:", [r.order_id for r in page2["items"]], "has_more=", page2["has_more"])

page3 = query_orders_keyset(db_orders, cursor=str(page2["next_cursor"]), limit=2)
print("第 3 页:", [r.order_id for r in page3["items"]], "has_more=", page3["has_more"])
```

输出：

```text
第 1 页: [105, 104] has_more= True
第 2 页: [103, 102] has_more= True
第 3 页: [101] has_more= False
```

新插入的订单 `106` 排在 `(10:00:10Z, 104)` 之前，不会把第 1 页末尾记录挤进第 2 页；同时间戳的 `103` 与 `102` 依靠 `order_id` 决胜列按确定顺序输出，无重复也无漏读。

## RFC 9457 统一错误响应 { #rfc-9457-problem-details }

如果同一套后端里，鉴权层返回 `{"err": "no token"}`，参数校验返回 `{"detail": [...]}`，业务层返回 `{"message": "余额不足", "errorCode": 1002}`，调用方就必须为不同接口维护多套解析逻辑。

**RFC 9457（Problem Details for HTTP APIs，取代旧版 RFC 7807）** 规定了统一的 JSON 错误格式，响应头使用 `Content-Type: application/problem+json`，核心字段和扩展字段分工明确：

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

| 字段 | 类型 | 职责说明 |
| :--- | :--- | :--- |
| `type` | URI 引用 | 标识错误类型的机器可读唯一标识（可指向错误文档页；无独立类型时默认 `"about:blank"`）。调用方应基于 `type` 分支处理，而不是解析 `detail` 文本 |
| `title` | 字符串 | 对该错误类型的简短稳定摘要，不随单次请求动态变化 |
| `status` | 整数 | 与 HTTP 响应状态码保持一致，便于日志系统或中间层直接识别 |
| `detail` | 字符串 | 面向本次具体失败实例的解释说明，不包含内部 SQL、堆栈或敏感信息 |
| `instance` | URI 引用 | 指向发生问题的具体资源路径或事件标识 |
| `request_id` / `errors` | 扩展成员 | RFC 9457 允许添加顶层扩展字段，常用于透传链路追踪 ID 或 `422` 场景下的字段级错误数组 |

## 版本演进、兼容性与鉴权边界 { #_4 }

### 向后兼容与版本演进

对外发布的接口一旦被移动端、前端或第三方集成，调用方往往无法同步升级。契约演进的基本原则是尽量向后兼容，只在发生破坏性变更时升级主版本：

- **向后兼容变更**：响应体新增可选字段、请求体新增带默认值的可选参数、新增独立端点、新增枚举值（要求客户端默认忽略未知字段）。
- **破坏性（Breaking）变更**：删除或重命名已有字段、修改字段数据类型（如 `int` 改为 `str`）、把可选请求字段改为必填、改变已有状态码或业务语义。这类变更需要引入新主版本（如 `/v1/` 演进至 `/v2/`），并在旧版本响应头中通过 `Deprecation` 和 `Sunset`（RFC 8594）提前通告下线时间。

在路径版本（`/v1/orders`）与 Header 版本（`Accept: application/vnd.example.v2+json`）之间，多数团队优先选用路径前缀 `/v1/`，它在浏览器调试、OpenAPI 文档分组、网关路由规则和访问日志排查中更直观。

### Bearer Token、JWT 边界与资源级授权

无状态接口通常通过 `Authorization: Bearer <token>` 请求头携带身份凭证，常见格式为 **JWT（JSON Web Token，RFC 7519）**。

```mermaid
flowchart LR
    H["Header (Base64URL) · alg: EdDSA / RS256, typ: JWT"] --- P["Payload (Base64URL) · sub, exp, iss, scope (明文编码，任何人可解码)"] --- S["Signature · 私钥签名 (防篡改，非加密)"]
```

使用 JWT 和接口鉴权时需要明确四条边界：

1. **签名不等于加密**：常见的 JWS 格式 JWT 只是对 `Header.Payload` 做 Base64URL 编码后附加数字签名，任何拿到令牌的人都可以直接解码读取 Payload。不要在 Payload 中存放密码、手机号、身份证号或密钥，只携带最小身份声明（如 `sub`、`exp`、`iss`、`aud`、`scope`）。
2. **验签必须显式锁定算法白名单**：校验 JWT 时应在服务端代码里固定允许的算法集合（如 `algorithms=["EdDSA"]` 或 `["RS256"]`），不要信任令牌头部声明的 `alg`（可避免 `alg: none` 以及将 RSA 公钥误当 HMAC 密钥的算法混淆漏洞），并强制校验 `exp`、`iss` 与 `aud`。
3. **短生命周期 Access Token 配合可吊销机制**：无状态 JWT 签发后在过期前难以即时作废。生产环境通常把 Access Token 有效期控制在较短窗口（如 5–15 分钟），配合服务端可吊销、可轮换的 Refresh Token；涉及封号或改密时，可结合短 TTL 黑名单或用户级 `token_version` 检查。
4. **每次读写都要执行资源级授权**：认证通过只说明“知道调用者是谁”，每次读取或修改资源都应核对当前身份是否拥有目标资源或所属租户的访问权限。分页游标和资源 ID 本身不能替代授权检查，否则容易产生越权访问（IDOR / BOLA）。

## 习题 { #_5 }

??? question "习题 1：实现 RFC 9457 Problem Details 构造器与校验错误转换器"

    使用 Python 标准库编写不可变数据类 `ProblemDetail` 及辅助函数 `from_validation_errors(*, instance, request_id, field_errors)`，要求：

    1. `ProblemDetail.to_response()` 返回 `(status_code, headers, json_body_str)`，其中 `headers["Content-Type"]` 为 `"application/problem+json; charset=utf-8"`；
    2. 未指定 `type` 时默认 `"about:blank"`；可选扩展字段为 `None` 时不输出，且不允许覆盖 RFC 9457 保留字段；
    3. `from_validation_errors` 构造状态码为 `422`、包含 `request_id` 与 `errors` 的错误对象并打印序列化后的响应。

    ??? note "参考解答"

        将 RFC 9457 保留字段与扩展字典分离，在序列化阶段做保留键冲突检查和空值裁剪：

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
                        raise ValueError(f"扩展字段不可覆盖保留字段: {key}")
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
        print("状态码:", status_code, "类型:", headers["Content-Type"])
        print("响应体:", body_text)
        ```

        输出：

        ```text
        状态码: 422 类型: application/problem+json; charset=utf-8
        响应体: {"type": "https://api.example.com/problems/validation-error", "title": "Request Validation Failed", "status": 422, "detail": "共有 2 个请求字段未通过契约校验。", "instance": "/v1/orders", "request_id": "req_2026_abc", "errors": [{"field": "quantity", "reason": "must be greater than 0"}, {"field": "sku", "reason": "invalid SKU pattern"}]}
        ```

??? question "习题 2：验证幂等拦截器的在途并发拦截（`409 Conflict`）"

    当第 1 个带 `Idempotency-Key` 的支付请求仍在调用下游银行网关时，第 2 个同 Key 并发请求同时到达。请利用 `threading.Event` 构造确定性的并发窗口（不使用 `time.sleep`），验证：

    1. 第 1 个请求未结束时，并发请求立即收到 `409` 及 `Retry-After` 头；
    2. 第 1 个请求完成后，第 3 个同 Key 请求返回 `201` 且带 `X-Idempotent-Replayed: true`，底层业务函数仅执行 1 次。

    ??? note "参考解答"

        通过 `entered` 和 `release` 两个 `threading.Event` 精确控制第 1 个请求的执行停留点，可以稳定复现并发在途窗口：

        ```python
        from collections.abc import Callable
        from dataclasses import dataclass
        import hashlib
        import json
        import threading
        import time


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
                        if rec.state == "IN_PROGRESS" or rec.resp is None:
                            return Response(409, {"title": "Concurrent conflict"}, {"Retry-After": "1"})
                        return Response(
                            rec.resp.status,
                            rec.resp.body,
                            {**rec.resp.headers, "X-Idempotent-Replayed": "true"},
                        )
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
            entered.set()
            release.wait(2.0)
            return Response(201, {"charged": payload["amount"]}, {})


        body: dict[str, object] = {"amount": 5000}
        worker = threading.Thread(
            target=lambda: first_result.append(guard.handle("pay-key-9", body, slow_charge))
        )
        worker.start()

        entered.wait(2.0)
        r_concurrent = guard.handle("pay-key-9", body, slow_charge)

        release.set()
        worker.join(timeout=2.0)
        r_replay = guard.handle("pay-key-9", body, slow_charge)

        print("并发响应:", r_concurrent.status, r_concurrent.headers)
        print("首次完成:", first_result[0].status, first_result[0].body)
        print("重放响应:", r_replay.status, r_replay.headers)
        print("实际执行次数:", calls)
        ```

        输出：

        ```text
        并发响应: 409 {'Retry-After': '1'}
        首次完成: 201 {'charged': 5000}
        重放响应: 201 {'X-Idempotent-Replayed': 'true'}
        实际执行次数: 1
        ```

??? question "习题 3：为分页游标增加 HMAC-SHA256 防篡改签名"

    普通 Base64 游标只是编码而非签名，调用方可以解码并改写排序键值。请编写 `sign_cursor(created_at, order_id, secret)` 与 `verify_cursor(cursor, secret)`，使用 `<base64_payload>.<base64_sig>` 格式附加 16 字节截断 HMAC-SHA256 签名，并在解码 JSON 前先以 `hmac.compare_digest` 常量时间验签。

    ??? note "参考解答"

        游标完整性保护不需要对称加密，先验证 HMAC-SHA256 签名再执行 `json.loads`，可以阻止未经签名的任意载荷进入反序列化阶段：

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
                raise ValueError("游标签名校验失败")

            data = json.loads(_b64_decode(encoded_payload).decode("utf-8"))
            return str(data["ts"]), int(data["id"])


        secret_key = b"cursor-hmac-secret-key-2026"
        token = sign_cursor("2026-05-01T10:00:10Z", 104, secret_key)
        print("正常解码:", verify_cursor(token, secret_key))

        tampered = ("A" if token[0] != "A" else "B") + token[1:]
        try:
            verify_cursor(tampered, secret_key)
        except ValueError as err:
            print("拦截篡改:", err)
        ```

        输出：

        ```text
        正常解码: ('2026-05-01T10:00:10Z', 104)
        拦截篡改: 游标签名校验失败
        ```

## 参考资料

- [RFC 9110: HTTP Semantics](https://www.rfc-editor.org/rfc/rfc9110)
- [RFC 9457: Problem Details for HTTP APIs](https://www.rfc-editor.org/rfc/rfc9457)
- [RFC 7519: JSON Web Token (JWT)](https://www.rfc-editor.org/rfc/rfc7519)
- [RFC 8594: The Sunset HTTP Header Field](https://www.rfc-editor.org/rfc/rfc8594)
- [IETF Draft: The Idempotency-Key HTTP Request Header Field](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/)
