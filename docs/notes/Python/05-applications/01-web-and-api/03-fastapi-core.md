# FastAPI 路由与依赖注入

本文梳理 FastAPI 的 ASGI 分层架构、同步与异步路由调度、参数校验与响应裁剪、声明式依赖注入（`Depends`）、应用生命周期（`lifespan`）、中间件模型及内存级接口测试。语法以 Python 3.12–3.14 为基准，第三方库示例基于 FastAPI 0.115+、Pydantic v2 与 `httpx`（可通过 `uv add fastapi uvicorn httpx` 安装，测试额外安装 `pytest`）。

## 快速观察：用依赖覆盖隔离接口测试

路由负责把 HTTP 请求映射到业务处理函数。把读取外部数据的步骤声明为依赖后，测试阶段就可以用 `app.dependency_overrides` 替换数据源，通过 `TestClient` 直接在内存里走完路由匹配、参数校验与业务逻辑，无需启动真实服务器。

```python
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

app = FastAPI()


def inventory() -> dict[int, int]:
    return {1: 8}


@app.get("/items/{item_id}")
def read_item(
    item_id: int,
    stock: Annotated[dict[int, int], Depends(inventory)],
) -> dict[str, int]:
    if item_id not in stock:
        raise HTTPException(status_code=404, detail="没有这项记录")
    return {"count": stock[item_id]}


app.dependency_overrides[inventory] = lambda: {1: 0}
try:
    with TestClient(app) as client:
        r1 = client.get("/items/1")
        r2 = client.get("/items/2")
        r3 = client.get("/items/abc")
        print(r1.status_code, r1.json())
        print(r2.status_code, r2.json())
        print(r3.status_code, r3.json()["detail"][0]["type"])
finally:
    app.dependency_overrides.pop(inventory, None)
```

输出：

```text
200 {'count': 0}
404 {'detail': '没有这项记录'}
422 int_parsing
```

第一条请求验证了依赖覆盖生效，库存为 `0` 仍是有效记录；第二条触发路由内的业务判断返回 `404`；第三条在进入路由函数前就被 Pydantic 拦截并返回 `422`。`finally` 块及时移除覆盖项，防止污染同一进程内的其他测试。

## 从 ASGI 请求到路由函数 { #asgi-fastapi }

ASGI 3.0 将 Web 应用抽象为单个异步可调用对象 `async def app(scope, receive, send)`：

- `scope`：连接与请求的元数据字典（协议类型 `http`/`websocket`/`lifespan`、路径、方法、请求头等）；
- `receive`：从服务器异步读取请求体分片或客户端事件的协程函数；
- `send`：向服务器异步发送响应头和响应体分片的协程函数。

FastAPI 并非从零实现的单体框架，而是建立在四层协作之上：

```mermaid
flowchart TB
    CLIENT["客户端 / 反向代理 (Nginx, Envoy)"]
    UVI["1. ASGI 服务器: Uvicorn (TCP/HTTP 解析, 事件循环, 多 Worker)"]
    STAR["2. Web 内核: Starlette (路由树, Request/Response, 中间件, WebSocket, Lifespan)"]
    PYD["3. 数据契约: Pydantic v2 (pydantic-core Rust 入参校验, 出参过滤, JSON Schema)"]
    FAPI["4. 整合层: FastAPI (解析函数签名, Annotated, Depends, 生成 OpenAPI)"]

    CLIENT --> UVI --> STAR --> FAPI
    PYD --> FAPI
```

明确这四层分工有助于快速定位排查文档：

- **连接超时、并发连接上限、多进程管理、代理头解析与停机信号**：查 **Uvicorn**（或所用 ASGI 服务器）文档；
- **路由匹配、中间件、流式响应、文件上传、静态文件与 WebSocket**：查 **Starlette** 文档；
- **字段类型转换、校验错误细节、自定义序列化与 JSON Schema**：查 **Pydantic v2** 文档；
- **依赖注入图、安全方案、`response_model` 与 OpenAPI 文档定制**：查 **FastAPI** 文档。

实际支持的 HTTP 版本（HTTP/1.1、HTTP/2、HTTP/3）取决于前置反向代理与 ASGI 服务器的配置，而不是 FastAPI 代码本身。

## 同步路由与异步路由 { #def-async-def }

FastAPI（底层由 Starlette 驱动）对 `async def` 和普通 `def` 路由采用截然不同的调度方式：

| 路由声明方式 | 底层执行位置 | 适用场景 | 误用风险 |
| :--- | :--- | :--- | :--- |
| `async def endpoint(...)` | 直接在主事件循环线程中执行 | 内部全部 I/O 均使用原生异步库（`httpx.AsyncClient`、`asyncpg`、`redis.asyncio`、SQLAlchemy `AsyncSession`） | 一旦调用同步阻塞操作（`time.sleep()`、`requests.get()`、`psycopg2`、同步 `sqlite3`），整个事件循环会卡住，该 Worker 无法响应任何其他请求（包括健康检查 `/healthz`） |
| `def endpoint(...)` | 自动提交到 AnyIO 后台线程池（默认上限 40 线程）执行 | 内部调用传统同步 I/O 库（同步 ORM、同步 SDK、本地磁盘读写） | 并发慢请求超过 40 个且缺少超时控制时线程池会排队积压；纯 CPU 密集型计算仍受标准 CPython GIL 制约（Python 3.13/3.14 free-threaded 构建除外），应卸载到独立进程或任务队列 |

```mermaid
flowchart LR
    REQ["并发 HTTP 请求"]
    LOOP["主事件循环 (Event Loop)"]
    POOL["AnyIO 工作线程池 (默认 40 线程)"]

    REQ --> LOOP
    LOOP -->|"async def (非阻塞 await)"| LOOP
    LOOP -->|"普通 def (自动 run_in_threadpool)"| POOL
    POOL -->|"执行完毕返回响应"| LOOP
```

在 `async def` 路由中直接调用一个普通 `def` 辅助函数**不会**自动切换到线程池。如果异步路径里确实必须调用某个同步阻塞函数，应显式使用 `await asyncio.to_thread(fn, ...)` 或 `await anyio.to_thread.run_sync(fn, ...)`。

下面用标准库 `asyncio` 在同一事件循环里并发运行 4 个耗时 50ms 的请求，对比三种写法的耗时差异：

```python
import asyncio
import time


def blocking_sync_io(delay: float) -> str:
    """模拟同步阻塞的数据库查询或 requests.get() 调用。"""
    time.sleep(delay)
    return "ok"


async def bad_async_route() -> str:
    # 反模式：在协程中直接阻塞事件循环
    return blocking_sync_io(0.05)


async def threadpool_route() -> str:
    # 模拟 FastAPI 对普通 def 路由的处理：交由工作线程执行
    return await asyncio.to_thread(blocking_sync_io, 0.05)


async def native_async_route() -> str:
    # 全程使用非阻塞 await
    await asyncio.sleep(0.05)
    return "ok"


async def benchmark() -> None:
    t0 = time.perf_counter()
    await asyncio.gather(*(bad_async_route() for _ in range(4)))
    bad_ms = (time.perf_counter() - t0) * 1000

    t1 = time.perf_counter()
    await asyncio.gather(*(threadpool_route() for _ in range(4)))
    pool_ms = (time.perf_counter() - t1) * 1000

    t2 = time.perf_counter()
    await asyncio.gather(*(native_async_route() for _ in range(4)))
    async_ms = (time.perf_counter() - t2) * 1000

    print(
        f"4 并发耗时 -> 阻塞协程: {bad_ms:.1f}ms | "
        f"线程池(def): {pool_ms:.1f}ms | 原生 async: {async_ms:.1f}ms"
    )


asyncio.run(benchmark())
```

典型输出（具体数值随机器调度略有浮动）：

```text
4 并发耗时 -> 阻塞协程: 204.2ms | 线程池(def): 53.6ms | 原生 async: 51.3ms
```

> 不确定底层库是否为原生异步时，将路由声明为普通 `def`。只有确认整条调用链的数据库驱动、HTTP 客户端、缓存客户端全部通过 `await` 非阻塞等待且无长耗时 CPU 计算时，才声明为 `async def`。

## 参数来源、校验与响应模型 { #_1 }

FastAPI 根据函数签名与类型注解自动推断参数来源，解析优先级如下：

1. 参数名出现在路径模板（如 `/orders/{order_id}`）中：按**路径参数**（`Path`）解析；
2. 参数类型是 Pydantic `BaseModel`（或显式标注 `Body`）：按**请求体**（JSON）解析；
3. 参数显式标注了 `Header`、`Cookie`、`Form`、`File` 或 `Depends`：按对应位置解析；
4. 其余基础标量类型（`int`、`str`、`bool` 等）：默认按**查询参数**（`Query`）解析。

现代 FastAPI 推荐使用 `typing.Annotated` 将类型声明与约束元数据组合在一起，例如 `Annotated[int, Query(ge=1, le=100)] = 20`，这样默认值依然保持标准 Python 语法，同时静态类型检查器（`mypy` / `pyright`）也能准确识别参数类型。

### 模块化路由、出参裁剪与统一错误处理

中大型服务通常使用 `APIRouter` 按业务域拆分路由，在出口处使用 `response_model` 执行字段裁剪——即使内部返回了包含成本价、风控分或密码哈希的字典/ORM 对象，序列化前也会自动剥离未在响应模型中声明的字段。

错误响应建议通过 `@app.exception_handler` 统一转换为 RFC 9457（`application/problem+json`）格式，同时覆盖业务领域异常与参数校验异常 `RequestValidationError`：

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
    """对外响应模型：自动裁剪内部字段。"""

    order_id: str
    sku: str
    quantity: int
    status: str


class DomainError(Exception):
    """业务领域异常，交由全局异常处理器转换为 RFC 9457 响应。"""

    def __init__(
        self,
        *,
        status_code: int,
        error_type: str,
        title: str,
        detail: str,
    ) -> None:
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
async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    field_errors = [
        {
            "field": ".".join(str(part) for part in err["loc"]),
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
    # internal_cost_cents 未在 OrderPublic 中声明，输出前会被自动过滤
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

Starlette 0.40+ / 现代 FastAPI 按 RFC 9110 引入了 `status.HTTP_422_UNPROCESSABLE_CONTENT`（旧常量 `HTTP_422_UNPROCESSABLE_ENTITY` 已逐步弃用，两者状态码均为 `422`）。此外，FastAPI 会自动将请求头参数名中的下划线映射为连字符（如 `idempotency_key` 对应 `Idempotency-Key`），显式写出 `alias="Idempotency-Key"` 可让契约更明确。

## 依赖的生命周期 { #depends }

FastAPI 的依赖注入（DI）不依赖外部容器配置：任何普通函数、协程函数、生成器函数或可调用类实例都可以传给 `Depends(...)`，相互依赖的函数自然组成一张有向无环图（DAG）：

```mermaid
flowchart TD
    R["路由函数: list_articles(user, page, db)"]
    U["get_current_user(db, Authorization)"]
    P["get_cursor_page(cursor, limit)"]
    DB["get_db() (yield 依赖)"]

    R --> U
    R --> P
    R --> DB
    U --> DB
```

上图中 `list_articles` 和 `get_current_user` 都声明了 `get_db()`，但同一请求内只会打开一次连接。这源于 `Depends` 的三项核心机制：

1. **单次请求内缓存（`use_cache=True`）**：同一 HTTP 请求生命周期内，同一个依赖函数无论被多少层子依赖或路由引用，默认只执行一次并复用返回值。只有确实需要每次重新求值时（例如生成独立随机数或独立会话），才显式指定 `Depends(fn, use_cache=False)`。
2. **`yield` 依赖与请求级清理**：在依赖函数中用 `try ... yield resource ... finally: cleanup()`，FastAPI 会在路由执行完毕并生成响应后恢复生成器执行 `finally` 段。即使路由抛出未捕获异常，清理逻辑仍会执行，适合管理数据库会话、临时文件或分布式锁。
3. **`Annotated` 类型别名与路由级依赖**：将 `Annotated[T, Depends(fn)]` 提取为语义化类型别名，可以减少重复注解并保留静态类型推导。如果路由只需执行鉴权或限流拦截而不使用返回值，可以挂在装饰器或 `APIRouter` 的 `dependencies=[Depends(...)]` 参数上。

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
        if user_id == "u_42":
            return frozenset({"member", "editor"})
        return frozenset({"member"})

    def close(self) -> None:
        self.closed = True


def get_db() -> Iterator[FakeDBSession]:
    """yield 依赖：单次请求内共享实例，结束时通过 finally 释放资源。"""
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


CurrentUser = Annotated[UserContext, Depends(get_current_user)]
PageParams = Annotated[CursorPageParams, Depends(get_cursor_page)]

app = FastAPI()


@app.get("/v1/articles")
def list_articles(
    user: CurrentUser,
    page: PageParams,
    db: DBSession,
) -> dict[str, object]:
    # 此处的 db 与 get_current_user 收到的是同一个会话实例
    return {
        "viewer": user.user_id,
        "roles": sorted(user.roles),
        "limit": page.limit,
        "db_active": not db.closed,
    }
```

编写 `yield` 依赖时需注意两处边界：

- **不要静默吞掉异常**：如果在 `yield` 周围写了 `except` 块（例如捕获数据库约束错误），处理完回滚或日志后必须重新 `raise`，或显式转换为 `HTTPException` 抛出；
- **`finally` 只做资源释放**：清理阶段应只负责关闭连接、回滚未提交事务等收尾动作，不要在响应已经生成后试图返回新的 HTTP 错误码。

与路由规则一致，同步普通函数或普通生成器 `def get_db()` 依赖同样会被调度到线程池执行，而 `async def` 依赖直接在事件循环中运行。

## 启动、关闭和中间件 { #lifespan }

### 使用 `lifespan` 管理跨请求资源

早期文档中的 `@app.on_event("startup")` 和 `@app.on_event("shutdown")` 已被 FastAPI 弃用。现代写法是使用 `contextlib.asynccontextmanager` 定义 `lifespan(app)` 并传入 `FastAPI(lifespan=lifespan)`：

- **`yield` 之前**：在应用开始接收请求前一次性创建进程级长生命周期资源——如 `httpx.AsyncClient` 连接池、数据库 `AsyncEngine`、Redis 客户端或只读模型权重，并挂载到 `app.state`；
- **`yield` 之后（建议放进 `finally`）**：当进程收到 `SIGTERM` / `SIGINT` 信号且在途请求全部完成后，按逆序关闭连接池、刷新缓冲日志。

### HTTP 中间件的洋葱模型

HTTP 中间件逐层包裹请求与响应：最外层中间件最先收到请求、最后收到响应，适合处理全站横切逻辑，例如生成或透传 `X-Request-ID`、记录请求耗时以及注入统一安全响应头。

```python
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
import time
import uuid

from fastapi import FastAPI, Request, Response
import httpx


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=5.0),
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
    )
    app.state.http_client = http_client
    try:
        yield
    finally:
        await http_client.aclose()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def request_context_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
    request.state.request_id = request_id
    started = time.perf_counter()

    response = await call_next(request)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
    return response
```

注册多个中间件时，后调用 `app.add_middleware(...)`（或写在更下方的 `@app.middleware("http")`）会包在更外层，即**后注册者先收到请求、后看到响应**。

### 纯 ASGI 中间件与 `BaseHTTPMiddleware` 的边界

`@app.middleware("http")` 底层基于 Starlette 的 `BaseHTTPMiddleware`。它写法直观，但会为每次请求引入额外的任务包装和响应体流式代理开销，且在结合 `contextvars` 传递上下文或处理长时间 Server-Sent Events（SSE）流式响应时存在边界问题。

对于高吞吐网关、SSE/流式输出或对延迟敏感的核心服务，应优先实现标准三参数纯 ASGI 中间件类（`async def __call__(self, scope, receive, send)`），并通过 `app.add_middleware(MyMiddleware)` 注册。

## 接口测试 { #_3 }

接口测试应覆盖四类典型路径：合法输入、参数校验失败（`422`）、业务状态异常（如 `404`、`409`）以及依赖异常或替换行为。借助 `app.dependency_overrides`，可以在不启动外部数据库和鉴权服务的前提下，以毫秒级速度在内存里完成端到端 ASGI 协议验证。

常用的两类内存测试客户端：

- **同步客户端 `fastapi.testclient.TestClient(app)`**：底层基于 `httpx`，适合常规同步 `pytest` 用例。**必须用 `with TestClient(app) as client:` 上下文管理器**，否则 `lifespan` 启动与清理钩子不会被触发。
- **异步客户端 `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")`**：适合异步测试框架（如 `pytest-asyncio` / `anyio`），便于与异步数据库事务夹具和并发协程配合。需要注意 `ASGITransport` 默认不触发 `lifespan`，若被测路由依赖 `app.state` 初始化资源，需显式进入 `app.router.lifespan_context(app)` 或使用 `asgi-lifespan`。

```python
from collections.abc import Iterator

from fastapi.testclient import TestClient
import pytest

# 假设从应用模块导入 app, FakeDBSession, UserContext, get_current_user, get_db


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
        # 使用 with 触发 lifespan 启动与关闭逻辑
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_list_articles_with_overrides(client: TestClient) -> None:
    resp = client.get("/v1/articles?limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["viewer"] == "u_test_admin"
    assert body["roles"] == ["admin"]
    assert body["limit"] == 10
```

异步场景下可改用 `httpx.ASGITransport`：

```python
import httpx


async def call_in_memory_async(app) -> tuple[int, dict[str, object]]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/v1/articles?limit=10")
        return resp.status_code, resp.json()
```

## 习题 { #_4 }

??? question "习题 1：实现轻量依赖解析器，理解 `use_cache` 与 `yield` 清理"

    不依赖 FastAPI，仅用标准库编写一个迷你依赖求解函数 `resolve_dependency(fn, *, cache, stack, use_cache=True, deps=None)`：

    1. 使用 `contextlib.ExitStack` 与 `inspect.isgeneratorfunction` 托管生成器形式的 `yield` 依赖，在离开 `ExitStack` 时自动触发 `finally` 清理；
    2. 使用请求级字典 `cache` 实现同一依赖默认只求值一次（`use_cache=True`）；
    3. 模拟 `get_current_user` 和路由本身同时依赖 `get_db`，打印完整的生命周期事件列表，验证连接仅创建 1 次且在请求结束时关闭。

    ??? note "参考解答"

        FastAPI 的 `Depends` 引擎底层就是递归解析依赖 DAG、维护请求级缓存字典，并借助 `ExitStack` / `AsyncExitStack` 管理 `yield` 依赖的退出顺序：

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
            db_in_route = resolve_dependency(
                get_db, cache=request_cache, stack=request_stack
            )
            print("请求中:", user, "连接打开:", db_in_route["open"])

        print("请求后连接打开:", db_in_route["open"])
        print("生命周期事件:", events)
        ```

        输出：

        ```text
        请求中: {'uid': 'alice', 'db_open': True} 连接打开: True
        请求后连接打开: False
        生命周期事件: ['db_open', 'load_user_from_db_1', 'db_close']
        ```

??? question "习题 2：编写基于角色的权限依赖工厂 `require_roles(*allowed_roles)`"

    不同路由往往要求不同的角色集合（如 `"admin"`、`"billing_operator"`）。请实现带参数的依赖工厂 `require_roles(*allowed_roles: str)`：

    1. 返回一个依赖函数，自动注入已认证的 `CurrentUser`；
    2. 当用户不具备任何允许的角色时，抛出 `403 Forbidden`（而非 `401 Unauthorized`）并说明所需角色；
    3. 分别演示通过 `Annotated` 注入用户对象，以及通过路由装饰器 `dependencies=[Depends(...)]` 仅做鉴权拦截两种用法。

    ??? note "参考解答"

        通过闭包捕获不可变角色集合 `frozenset(allowed_roles)`，返回标准依赖函数供 `Depends` 调用。用户身份已在 `CurrentUser` 阶段校验通过，因此缺少角色权限应返回 `403`：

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


        # 方式 A：路由内部需要用户上下文时，使用 Annotated 注入
        @app.post("/v1/admin/refunds")
        async def approve_refund(admin: AdminUser) -> dict[str, str]:
            return {"approved_by": admin.user_id}


        # 方式 B：只需权限拦截、不需要用户对象时，挂载到 dependencies
        @app.delete(
            "/v1/admin/cache",
            status_code=status.HTTP_204_NO_CONTENT,
            dependencies=[Depends(require_roles("admin"))],
        )
        async def purge_cache() -> None:
            return None
        ```

??? question "习题 3：编写纯 ASGI 3.0 追踪与计时中间件"

    为了避免 `BaseHTTPMiddleware` 对 SSE 流式响应的缓冲开销，请实现纯 ASGI 3.0 中间件类 `RequestIdTimingMiddleware`：

    1. 遇到非 HTTP 协议（如 `lifespan`、`websocket`）直接透传给下层应用；
    2. 对 HTTP 请求，读取原始请求头中的 `b"x-request-id"`（缺失时生成新 ID），并写入 `scope["state"]["request_id"]`；
    3. 拦截 `http.response.start` 消息，在响应头列表追加 `b"x-request-id"` 与 `b"x-process-time-ms"` 两个字节对，不触碰响应体；
    4. 用纯 `asyncio` 构造最小 ASGI 应用验证响应头注入效果。

    ??? note "参考解答"

        纯 ASGI 中间件只包裹 `send` 回调并修改 `http.response.start` 中的字节对头列表，不缓冲任何响应体，适用于普通 JSON 接口与流式 SSE 接口：

        ```python
        import asyncio
        from collections.abc import Awaitable, Callable
        import time
        from typing import Any
        import uuid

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

                # ASGI 规范保证请求头名称为小写 bytes
                req_headers = dict(scope.get("headers", []))
                raw_rid = req_headers.get(b"x-request-id")
                request_id = (
                    raw_rid.decode("latin1") if raw_rid else f"req_{uuid.uuid4().hex[:12]}"
                )
                scope.setdefault("state", {})["request_id"] = request_id
                started = time.perf_counter()

                async def send_with_headers(message: Message) -> None:
                    if message["type"] == "http.response.start":
                        elapsed_ms = (time.perf_counter() - started) * 1000.0
                        headers = list(message.get("headers", []))
                        headers.append((b"x-request-id", request_id.encode("latin1")))
                        headers.append(
                            (b"x-process-time-ms", f"{elapsed_ms:.2f}".encode("ascii"))
                        )
                        message = {**message, "headers": headers}
                    await send(message)

                await self.app(scope, receive, send_with_headers)


        async def demo_app(scope: Scope, receive: Receive, send: Send) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b"pong"})


        async def main() -> None:
            wrapped = RequestIdTimingMiddleware(demo_app)
            sent: list[Message] = []

            async def fake_receive() -> Message:
                return {"type": "http.request", "body": b""}

            async def fake_send(msg: Message) -> None:
                sent.append(msg)

            scope: Scope = {"type": "http", "headers": [(b"x-request-id", b"trace-999")]}
            await wrapped(scope, fake_receive, fake_send)

            header_map = dict(sent[0]["headers"])
            print("state.request_id:", scope["state"]["request_id"])
            print("x-request-id:", header_map[b"x-request-id"].decode("latin1"))
            print("has x-process-time-ms:", b"x-process-time-ms" in header_map)


        asyncio.run(main())
        ```

        输出：

        ```text
        state.request_id: trace-999
        x-request-id: trace-999
        has x-process-time-ms: True
        ```

## 参考资料

- [FastAPI 官方文档：Dependencies（依赖注入）](https://fastapi.tiangolo.com/tutorial/dependencies/)
- [FastAPI 官方文档：Lifespan Events（应用生命周期）](https://fastapi.tiangolo.com/advanced/events/)
- [FastAPI 官方文档：Testing（接口测试）](https://fastapi.tiangolo.com/tutorial/testing/)
- [Starlette 官方文档：Middleware（中间件与纯 ASGI 实现）](https://www.starlette.io/middleware/)
- [ASGI 3.0 协议规范](https://asgi.readthedocs.io/en/latest/specs/main.html)
- [RFC 9457 — Problem Details for HTTP APIs](https://www.rfc-editor.org/rfc/rfc9457)
