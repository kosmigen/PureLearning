# FastAPI 核心架构与依赖注入

理解了 HTTP 契约规范与 Pydantic v2 数据校验后，我们已经拥有了构建生产级 API 的半壁江山。本章聚焦 Python 现代异步 Web 框架 **FastAPI** 的底层运行机制、并发选型铁律、依赖注入树（Dependency Injection）、应用生命周期管理（`lifespan`）以及零外部依赖的高速自动化测试体系。

---

## ASGI 协议与 FastAPI 技术栈分层

在 Python Web 发展史上，传统的 **WSGI**（PEP 3333，支撑 Flask / Django 早期版本）采用同步“一请求一线程”阻塞模型，面对高并发 I/O 等待（调用大模型 API、聚合微服务、维持 WebSocket / SSE 长连接）时线程切换与内存开销极高。

现代异步标准 **ASGI（Asynchronous Server Gateway Interface）** 以原生 `async def app(scope, receive, send)` 协程接口取代同步调用，既支持普通 HTTP 请求，也原生支持 HTTP/2、SSE 流式响应与 WebSocket 全双工连接。FastAPI 并非从零造轮子，而是站在三层分工极度清晰的基石之上：

```mermaid
flowchart TB
    CLIENT["客户端 / 反向代理 (Nginx / Envoy)"]
    UVI["1. ASGI 服务器：Uvicorn (uvloop + httptools)<br/>负责 TCP/HTTP 协议解析、事件循环调度与多 Worker 管理"]
    STAR["2. Web 内核：Starlette<br/>负责路由树、Request/Response、中间件洋葱模型、WebSocket、Lifespan"]
    PYD["3. 契约引擎：Pydantic v2 (pydantic-core Rust)<br/>负责入参解析、类型校验、出参过滤与 JSON Schema 生成"]
    FAPI["4. 声明式整合层：FastAPI<br/>读取函数签名 + Annotated + Depends -> 自动串联 Starlette 与 Pydantic 并生成 OpenAPI"]

    CLIENT --> UVI --> STAR --> FAPI
    PYD --> FAPI
```

这四层清晰分工意味着：当你在生产环境排查路由、中间件、上传流或静态文件问题时，翻看 **Starlette** 文档往往能直击本质；排查字段校验与序列化细节时，直接看 **Pydantic v2**；排查超时、连接数、Graceful Shutdown 与多进程调度时，直接看 **Uvicorn**。

---

## 生产第一性能雷区：`def` 与 `async def` 路由选型铁律

在 FastAPI 线上故障统计中，**排在第一位的并发雪崩原因不是 Python 慢，而是误把同步阻塞代码写进了 `async def` 路由里**。

FastAPI（底层 Starlette）对两类路由函数的调度策略截然不同：

| 路由声明方式 | 底层执行位置 | 正确用法 | 误用后果 |
| :--- | :--- | :--- | :--- |
| **`async def endpoint(...)`** | **直接在主事件循环（Event Loop）中执行** | 内部**全部** I/O 调用均使用原生异步库（`httpx.AsyncClient`、`asyncpg`、`redis.asyncio`、`SQLAlchemy AsyncSession`） | **灾难性阻塞！** 只要调用一次同步 `time.sleep()`、`requests.get()`、`psycopg2` 或同步 `sqlite3`，主事件循环会被整条冻死，期间该 Worker **无法处理任何其他并发请求**（包括健康检查 `/healthz` 超时导致被 K8s 误杀） |
| **`def endpoint(...)`** | **自动提交到后台 `anyio` 线程池（默认容量 40 线程）执行** | 内部调用同步阻塞库（传统同步 ORM、同步 SDK、本地文件读写） | 适合同步 I/O，但若并发同步慢请求超过 40 个且无超时控制，线程池会排队积压；纯 CPU 密集型计算仍受线程与 GIL 制约（Python 3.13+/3.14 free-threaded 除外），应交由独立 Worker 进程 |

```mermaid
flowchart LR
    REQ["并发到达的 HTTP 请求"]
    LOOP["主事件循环 (Event Loop)"]
    POOL["AnyIO 工作线程池 (默认 40 线程)"]

    REQ --> LOOP
    LOOP -->|"async def 路由（非阻塞 await）"| LOOP
    LOOP -->|"普通 def 路由（自动 run_in_threadpool）"| POOL
    POOL -->|"执行完毕回调返回响应"| LOOP
```

下面用标准库 `asyncio` 模拟同一事件循环里同时处理 4 个请求：对比“错误地在 `async def` 里同步阻塞”与“正确使用 `asyncio.to_thread`（即 Starlette 对 `def` 路由做的事）或真异步 `await`”的天壤之别：

```python
import asyncio
import time


def blocking_sync_io(delay: float) -> str:
    """模拟同步阻塞的数据库查询或 requests.get() 调用。"""
    time.sleep(delay)
    return "ok"


async def bad_async_route() -> str:
    # 反模式！在 async def 中调用同步阻塞函数，直接冻死整个事件循环
    return blocking_sync_io(0.05)


async def good_threadpool_route() -> str:
    # 等价于 FastAPI 为普通 def 路由自动做的事：丢进线程池释放事件循环
    return await asyncio.to_thread(blocking_sync_io, 0.05)


async def good_native_async_route() -> str:
    # 最佳异步模式：全程使用原生非阻塞 await
    await asyncio.sleep(0.05)
    return "ok"


async def benchmark() -> None:
    t0 = time.perf_counter()
    await asyncio.gather(*(bad_async_route() for _ in range(4)))
    bad_elapsed = time.perf_counter() - t0

    t1 = time.perf_counter()
    await asyncio.gather(*(good_threadpool_route() for _ in range(4)))
    pool_elapsed = time.perf_counter() - t1

    t2 = time.perf_counter()
    await asyncio.gather(*(good_native_async_route() for _ in range(4)))
    async_elapsed = time.perf_counter() - t2

    # 4 个 50ms 请求：阻塞版串行耗时 >= 200ms；线程池版与真异步版并发耗时约 50ms
    assert bad_elapsed >= 0.19
    assert pool_elapsed < 0.14 and async_elapsed < 0.14
    print(
        f"4 并发耗时对比 -> 错误阻塞: {bad_elapsed*1000:.1f}ms | "
        f"线程池(def): {pool_elapsed*1000:.1f}ms | 原生 async: {async_elapsed*1000:.1f}ms"
    )


asyncio.run(benchmark())
```

!!! warning "选型黄金口诀"
    **不确定你调的库是不是异步？那就把路由写成普通 `def`！** 只有当你确认整条调用链里的数据库驱动、HTTP 客户端、缓存客户端全部带 `await` 且不会执行长耗时同步计算时，才把路由声明为 `async def`。

---

## 路由声明、参数绑定、响应过滤与统一异常处理

在 FastAPI 中，参数来源完全由**类型注解与显式参数描述符**声明，配合 `APIRouter` 按业务域模块化拆分路由，并使用 `response_model` 在出口处自动执行 Pydantic 响应裁剪（即使内部返回了包含 `password_hash` 或审计字段的对象，也会在序列化前安全剥离）：

```python
from typing import Annotated
from fastapi import APIRouter, FastAPI, Header, Path, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(pattern=r"^[A-Z]{2,6}-\d{4}$")
    quantity: int = Field(ge=1, le=99)


class OrderPublic(BaseModel):
    """对外安全响应模型：自动裁剪内部风控分、成本价等字段。"""

    order_id: str
    sku: str
    quantity: int
    status: str


class DomainError(Exception):
    """自定义业务领域异常，统一由全局异常处理器转换为 RFC 9457 响应。"""

    def __init__(self, *, status_code: int, error_type: str, title: str, detail: str) -> None:
        self.status_code = status_code
        self.error_type = error_type
        self.title = title
        self.detail = detail


app = FastAPI(title="Order Service", version="1.0.0")
orders_router = APIRouter(prefix="/v1/orders", tags=["orders"])


@app.exception_handler(DomainError)
async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        media_type="application/problem+json",
        content={
            "type": exc.error_type,
            "title": exc.title,
            "status": exc.status_code,
            "detail": exc.detail,
            "instance": request.url.path,
            "request_id": getattr(request.state, "request_id", None),
        },
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    field_errors = [
        {
            "field": ".".join(str(p) for p in err["loc"]),
            "code": err["type"],
            "message": err["msg"],
        }
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        media_type="application/problem+json",
        content={
            "type": "https://api.example.com/problems/validation-error",
            "title": "Request Validation Failed",
            "status": 422,
            "detail": f"共有 {len(field_errors)} 个参数未通过校验。",
            "instance": request.url.path,
            "request_id": getattr(request.state, "request_id", None),
            "errors": field_errors,
        },
    )


@orders_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=OrderPublic,
)
async def create_order(
    payload: OrderCreate,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8)],
) -> dict[str, object]:
    # 即使内部字典包含 internal_cost_cents，response_model=OrderPublic 也会自动过滤掉！
    return {
        "order_id": f"ord_{idempotency_key[:8]}",
        "sku": payload.sku,
        "quantity": payload.quantity,
        "status": "created",
        "internal_cost_cents": 1500,
    }


@orders_router.get("/{order_id}", response_model=OrderPublic)
async def get_order(
    order_id: Annotated[str, Path(pattern=r"^ord_[a-zA-Z0-9]+$")],
    include_archived: Annotated[bool, Query()] = False,
) -> dict[str, object]:
    if order_id == "ord_missing" and not include_archived:
        raise DomainError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_type="https://api.example.com/problems/order-not-found",
            title="Order Not Found",
            detail=f"订单 {order_id} 不存在或已被归档。",
        )
    return {"order_id": order_id, "sku": "BOOK-3014", "quantity": 1, "status": "paid"}


app.include_router(orders_router)
```

---

## `Depends` 依赖注入树深度剖析

FastAPI 最迷人的设计在于其**基于普通函数的声明式依赖注入（DI）系统**——不需要沉重的 XML 配置或全局单例容器，任何普通函数、协程函数、生成器函数甚至可调用类都可以作为依赖节点，并自然组合成一棵**有向无环依赖树（DAG）**。

```mermaid
flowchart TD
    R["路由函数: create_order(user, page, db)"]
    U["get_current_user(token, db)"]
    T["extract_bearer_token(Authorization Header)"]
    P["get_pagination(cursor, limit)"]
    DB["get_db_session() [yield 依赖]"]

    R --> U
    R --> P
    R --> DB
    U --> T
    U --> DB
```

观察上图右侧的 `DB` 节点：`create_order` 和 `get_current_user` 都依赖了 `get_db_session()`，它会打开两次数据库连接吗？

不会！这正是 FastAPI 依赖注入的三大核心机制：

1. **同请求自动缓存（`use_cache=True` 默认开启）**：在**单次 HTTP 请求生命周期内**，同一个依赖函数无论被多少层子依赖或路由参数引用，默认只求值一次并复用其返回值（上图中 `get_current_user` 与 `create_order` 共享同一个数据库会话与事务上下文！）。仅当确需每次重新生成新实例（如生成一次性随机数）时，才显式写 `Depends(fn, use_cache=False)`。
2. **`yield` 依赖实现请求级资源清理**：在依赖函数中使用 `try ... yield resource ... finally: close()`，FastAPI 会在**路由执行完毕（且响应准备就绪）之后**自动恢复生成器执行 `finally` 清理段。即使路由内部抛出了未捕获异常，清理逻辑依然可靠触发，用来管理数据库 `Session` 回滚/关闭或临时文件释放再合适不过。
3. **现代 `Annotated[T, Depends(...)]` 别名复用**：把依赖绑定封装为类型别名（如 `CurrentUser = Annotated[UserContext, Depends(get_current_user)]`），既能让路由函数签名清爽可读，又能被 `mypy` / `pyright` 完整识别真实返回类型。

```python
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status


@dataclass(frozen=True)
class UserContext:
    user_id: str
    roles: frozenset[str]


@dataclass(frozen=True)
class CursorPageParams:
    cursor: str | None
    limit: int


class FakeDBSession:
    def __init__(self) -> None:
        self.closed = False

    def query_user_roles(self, user_id: str) -> frozenset[str]:
        return frozenset({"member", "editor"}) if user_id == "u_42" else frozenset({"member"})

    def close(self) -> None:
        self.closed = True


def get_db() -> Iterator[FakeDBSession]:
    """yield 依赖：单次请求内自动复用，请求结束无论成功失败必执行 finally 关闭连接。"""
    session = FakeDBSession()
    try:
        yield session
    finally:
        session.close()


DBSession = Annotated[FakeDBSession, Depends(get_db)]


def get_current_user(
    db: DBSession,
    authorization: Annotated[str | None, Header()] = None,
) -> UserContext:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.removeprefix("Bearer ").strip()
    user_id = f"u_{token}"
    roles = db.query_user_roles(user_id)
    return UserContext(user_id=user_id, roles=roles)


def get_cursor_page(
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CursorPageParams:
    return CursorPageParams(cursor=cursor, limit=limit)


# 语义化依赖别名：在业务路由中零样板复用
CurrentUser = Annotated[UserContext, Depends(get_current_user)]
PageParams = Annotated[CursorPageParams, Depends(get_cursor_page)]

app = FastAPI()


@app.get("/v1/articles")
def list_articles(user: CurrentUser, page: PageParams, db: DBSession) -> dict[str, object]:
    # 这里的 db 与 get_current_user 里拿到的 db 是同一个会话实例！
    return {
        "viewer": user.user_id,
        "roles": sorted(user.roles),
        "limit": page.limit,
        "db_active": not db.closed,
    }
```

!!! tip "子依赖异常处理注意细节"
    在 `yield` 依赖的 `except` 块中，如果捕获业务异常后**必须显式 `raise`**（或者将业务异常转为 `HTTPException` 抛出），切忌把异常静默吞掉；并且 `finally` 块中只应做释放连接、回滚事务等清理工作，不应在发送响应后试图再抛新的 HTTP 错误码。

---

## `lifespan` 应用生命周期与中间件洋葱模型

### 用 `lifespan` 取代已废弃的 `@app.on_event`

旧教程里常见的 `@app.on_event("startup")` 与 `@app.on_event("shutdown")` **已在 FastAPI 中正式弃用**。现代规范要求统一使用 `contextlib.asynccontextmanager` 定义 `lifespan(app)`：

- **`yield` 之前**：服务开始接收流量前一次性初始化全局长生命周期资源——如 `httpx.AsyncClient` 连接池、数据库 `AsyncEngine` 连接池、Redis 客户端或机器学习模型权重，挂载到 `app.state`；
- **`yield` 之后**：进程收到 `SIGTERM` / `SIGINT` 优雅停机信号且所有在途请求处理完毕后，按相反顺序安全关闭连接池、刷盘缓冲日志。

### 中间件执行洋葱模型

HTTP 中间件按照**洋葱模型（Onion Model）**逐层包裹请求：外层中间件最先看到请求、最后看到响应，非常适合处理跨所有路由的横切关注点——例如生成/透传 **`X-Request-ID`**、记录结构化访问耗时指标与统一安全响应头。

```python
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
import time
import uuid
from fastapi import FastAPI, Request, Response
import httpx


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 启动阶段：创建进程级共享异步 HTTP 连接池
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=5.0),
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
    )
    app.state.http_client = http_client
    try:
        yield
    finally:
        # 优雅停机阶段：等待请求结束后安全关闭底层连接池
        await http_client.aclose()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def request_context_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    # 1. 进入洋葱前：复用上游网关传入的 X-Request-ID 或生成新 ID
    request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
    request.state.request_id = request_id
    started = time.perf_counter()

    # 2. 交由下一层中间件或路由函数处理
    response = await call_next(request)

    # 3. 离开洋葱时：补充全链路追踪头与服务端耗时头
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
    return response
```

!!! note "高并发极致性能提示：纯 ASGI 中间件 vs `@app.middleware('http')`"
    `@app.middleware("http")` 底层基于 Starlette 的 `BaseHTTPMiddleware`，写法直观但会带来轻微的响应流包装开销（且在配合 `contextvars` 与流式响应 SSE 时有特定边界）。对于超高吞吐核心网关或重度使用 SSE 流式推送的服务，建议编写标准三参数纯 ASGI 中间件类（`async def __call__(self, scope, receive, send)`）。

---

## 零外部依赖的高速自动化接口测试

FastAPI 的依赖注入设计在测试阶段释放了最大威力：**`app.dependency_overrides`** 允许你在不改动业务代码、不启动真实数据库或第三方鉴权服务的前提下，直接将依赖树中的任意节点替换为内存 Stub 或测试双（Test Double），并在内存中通过 ASGI 协议直接跑完完整路由、校验、鉴权与异常映射测试（单条用例通常仅需数毫秒）。

现代测试有两种主流入口：

1. **`fastapi.testclient.TestClient(app)`**：基于 `httpx` 的同步测试客户端，适合普通同步 `pytest` 测试函数（注意要用 `with TestClient(app) as client:` 上下文管理器才会触发 `lifespan` 启动与关闭！）。
2. **`httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")`**：原生异步测试客户端，适合测试异步数据库会话、异步 `lifespan` 与并发协程场景。

```python
from collections.abc import Iterator
import pytest
from fastapi.testclient import TestClient

# 假设导入上一节定义的 app, FakeDBSession, UserContext, get_current_user, get_db


class StubAdminDB(FakeDBSession):
    def query_user_roles(self, user_id: str) -> frozenset[str]:
        return frozenset({"admin"})


@pytest.fixture()
def client() -> Iterator[TestClient]:
    stub_db = StubAdminDB()

    def override_db() -> Iterator[FakeDBSession]:
        yield stub_db

    def override_user() -> UserContext:
        return UserContext(user_id="u_test_admin", roles=frozenset({"admin"}))

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    try:
        # 使用 with 语句确保 lifespan 启动与停机钩子完整执行
        with TestClient(app) as test_client:
            yield test_client
    finally:
        # 务必清理覆盖表，防止污染后续测试用例！
        app.dependency_overrides.clear()


def test_list_articles_with_overrides(client: TestClient) -> None:
    resp = client.get("/v1/articles?limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["viewer"] == "u_test_admin"
    assert body["roles"] == ["admin"]
    assert body["limit"] == 10
```

---

## 练习与实战

### 练习 1：手写轻量依赖注入解析器，深刻理解 `use_cache` 与 `yield` 清理机制

不依赖 FastAPI 框架，用不到 60 行纯 Python 编写一个迷你依赖求解器 `resolve_dependency(fn, cache, exit_stack)`，支持：

1. 使用 `contextlib.ExitStack` 管理生成器函数（`inspect.isgeneratorfunction`）形式的 `yield` 依赖，在请求结束离开 `ExitStack` 时自动执行 `finally` 清理；
2. 利用 `cache: dict[Callable, Any]` 实现单次请求内同一依赖只求值一次（类似 FastAPI `use_cache=True`）；
3. 用断言验证：两个不同业务函数共用 `get_db` 时，连接仅创建 1 次，且离开请求上下文后自动关闭。

??? success "点击查看答案与解析"
    **核心思路**：FastAPI 的 `Depends` 引擎本质上就是递归求解依赖图 + 请求级 `cache` 字典 + `contextlib.ExitStack` / `AsyncExitStack` 托管生成器生命周期。把这个微内核亲手实现一遍，以后遇到任何嵌套 `yield` 依赖都能一眼看穿执行顺序。

    ```python
    from collections.abc import Callable, Iterator
    from contextlib import ExitStack, contextmanager
    import inspect
    from typing import Any


    def resolve_dependency(
        fn: Callable[..., Any],
        *,
        cache: dict[Callable[..., Any], Any],
        stack: ExitStack,
        use_cache: bool = True,
        deps: dict[str, Callable[..., Any]] | None = None,
    ) -> Any:
        if use_cache and fn in cache:
            return cache[fn]

        kwargs = {
            name: resolve_dependency(dep_fn, cache=cache, stack=stack)
            for name, dep_fn in (deps or {}).items()
        }

        if inspect.isgeneratorfunction(fn):
            # 将 yield 生成器包装为上下文管理器交给 ExitStack 托管清理
            cm = contextmanager(fn)(**kwargs)
            value = stack.enter_context(cm)
        else:
            value = fn(**kwargs)

        if use_cache:
            cache[fn] = value
        return value


    events: list[str] = []


    def get_db() -> Iterator[dict[str, object]]:
        conn: dict[str, object] = {"id": 1, "open": True}
        events.append("db_open")
        try:
            yield conn
        finally:
            conn["open"] = False
            events.append("db_close")


    def get_current_user(db: dict[str, object]) -> dict[str, object]:
        events.append(f"load_user_from_db_{db['id']}")
        return {"uid": "alice", "db_open": db["open"]}


    with ExitStack() as request_stack:
        request_cache: dict[Callable[..., Any], Any] = {}
        user = resolve_dependency(
            get_current_user,
            cache=request_cache,
            stack=request_stack,
            deps={"db": get_db},
        )
        # 路由本体再次申请 get_db：直接命中缓存，不会二次打开连接！
        db_in_route = resolve_dependency(get_db, cache=request_cache, stack=request_stack)
        assert user["uid"] == "alice" and db_in_route["open"] is True

    # 离开 with 块后，ExitStack 自动触发 get_db 的 finally 关闭连接
    assert db_in_route["open"] is False
    assert events == ["db_open", "load_user_from_db_1", "db_close"]
    print("迷你 DI 容器生命周期事件:", events)
    ```

### 练习 2：编写基于角色的权限依赖工厂 `require_roles(*allowed_roles)`

在真实 FastAPI 项目中，不同路由需要校验不同角色（如 `"admin"`、`"billing_operator"`）。请编写一个带参数的依赖工厂函数 `require_roles(*allowed_roles: str)`，它返回一个供 `Depends(...)` 使用的校验依赖函数：

1. 自动依赖 `CurrentUser` 提取已认证用户；
2. 若当前用户缺少所需角色，抛出 `403 Forbidden`（而非 `401`！）并附带明确说明；
3. 展示如何分别将其挂载到单个路由的 `dependencies=[Depends(require_roles("admin"))]` 以及注入为类型别名参数。

??? success "点击查看答案与解析"
    **核心思路**：依赖工厂利用闭包捕获允许的角色集合 `required = frozenset(allowed_roles)`，返回一个标准依赖函数 `_checker(user: CurrentUser) -> UserContext`。权限校验失败必须返回 `403 Forbidden`，因为用户身份已由上游 `CurrentUser` 认证通过。

    ```python
    from collections.abc import Callable
    from dataclasses import dataclass
    from typing import Annotated
    from fastapi import Depends, FastAPI, HTTPException, status


    @dataclass(frozen=True)
    class UserContext:
        user_id: str
        roles: frozenset[str]


    def get_current_user() -> UserContext:
        return UserContext(user_id="u_100", roles=frozenset({"member"}))


    CurrentUser = Annotated[UserContext, Depends(get_current_user)]


    def require_roles(*allowed_roles: str) -> Callable[[CurrentUser], UserContext]:
        required = frozenset(allowed_roles)

        def _check_roles(user: CurrentUser) -> UserContext:
            if not (user.roles & required):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Requires one of roles: {sorted(required)}",
                )
            return user

        return _check_roles


    AdminUser = Annotated[UserContext, Depends(require_roles("admin", "super_admin"))]

    app = FastAPI()


    # 方式 A：需要拿到用户对象时，用 Annotated 注入
    @app.post("/v1/admin/refunds")
    async def approve_refund(admin: AdminUser) -> dict[str, str]:
        return {"approved_by": admin.user_id}


    # 方式 B：只需鉴权拦截、路由内部不需要用户对象时，挂载到 dependencies 参数
    @app.delete(
        "/v1/admin/cache",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(require_roles("admin"))],
    )
    async def purge_cache() -> None:
        return None
    ```

### 练习 3：编写纯 ASGI 计时与 `X-Request-ID` 透传中间件

为了避免 `BaseHTTPMiddleware` 对 SSE 流式响应的缓冲开销，请编写一个符合 ASGI 3.0 规范的纯中间件类 `RequestIdTimingMiddleware`，拦截 `http.response.start` 消息并在发送响应头前注入小写的 `x-request-id` 与 `x-process-time-ms` 两个字节对头部，同时放行非 HTTP 协议（如 `lifespan` 或 `websocket`）不做干扰。

??? success "点击查看答案与解析"
    **核心思路**：纯 ASGI 中间件不解析也不缓冲请求/响应体，只在 `scope["type"] == "http"` 时包裹 `send` 回调，监听 `message["type"] == "http.response.start"` 事件，在 `message["headers"]` 列表（`list[tuple[bytes, bytes]]`）末尾追加追踪与耗时响应头，零内存拷贝且完全兼容流式 SSE 响应。

    ```python
    import asyncio
    from collections.abc import Awaitable, Callable
    import time
    import uuid
    from typing import Any

    Scope = dict[str, Any]
    Message = dict[str, Any]
    Receive = Callable[[], Awaitable[Message]]
    Send = Callable[[Message], Awaitable[None]]
    ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


    class RequestIdTimingMiddleware:
        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            # 从原始 ASGI 请求头中提取上游 x-request-id（ASGI 规范保证头名为小写 bytes）
            req_headers = dict(scope.get("headers", []))
            raw_rid = req_headers.get(b"x-request-id")
            request_id = raw_rid.decode("latin1") if raw_rid else f"req_{uuid.uuid4().hex[:12]}"
            scope.setdefault("state", {})["request_id"] = request_id
            started = time.perf_counter()

            async def send_with_headers(message: Message) -> None:
                if message["type"] == "http.response.start":
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                    headers = list(message.get("headers", []))
                    headers.append((b"x-request-id", request_id.encode("latin1")))
                    headers.append((b"x-process-time-ms", f"{elapsed_ms:.2f}".encode("ascii")))
                    message = {**message, "headers": headers}
                await send(message)

            await self.app(scope, receive, send_with_headers)


    # --- 脱离框架直接用纯 asyncio 验证 ASGI 中间件行为 ---
    async def demo_app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"pong"})


    async def verify() -> None:
        wrapped = RequestIdTimingMiddleware(demo_app)
        sent: list[Message] = []

        async def fake_receive() -> Message:
            return {"type": "http.request", "body": b""}

        async def fake_send(msg: Message) -> None:
            sent.append(msg)

        scope: Scope = {"type": "http", "headers": [(b"x-request-id", b"trace-999")]}
        await wrapped(scope, fake_receive, fake_send)

        header_map = dict(sent[0]["headers"])
        assert header_map[b"x-request-id"] == b"trace-999"
        assert b"x-process-time-ms" in header_map
        print("纯 ASGI 中间件验证通过，注入响应头:", header_map)


    asyncio.run(verify())
    ```
