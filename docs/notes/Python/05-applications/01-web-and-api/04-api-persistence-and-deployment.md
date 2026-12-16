# API 持久化与事务边界

本文梳理 Web API 后端的数据持久化与上线实践，涵盖乐观并发控制、分层事务边界、SQLAlchemy 2.0 会话与预加载、Alembic 零停机迁移、响应后异步任务选型，以及生产探针、结构化日志与平滑停机。语法以 Python 3.12–3.14 为基准；除内置 `sqlite3` 演示外，第三方库示例基于 SQLAlchemy 2.0、Alembic、FastAPI、Uvicorn 与 `pydantic-settings`。

## 并发更新与乐观锁

Web 请求通常是无状态的：客户端先读取一条记录，间隔一段时间后再提交修改，两次请求之间数据库中的记录可能已经被其他请求改写。把读取到的版本号随请求带回，并在同一条 `UPDATE` 语句中校验并递增版本号，即可通过**乐观锁（Optimistic Locking）**检测基于过期数据的写入。

下面用标准库内存 SQLite 演示两个客户端都读取到版本 `1` 后先后提交更新的结果：

```python
from contextlib import closing
import sqlite3

with closing(sqlite3.connect(":memory:")) as db:
    db.execute("CREATE TABLE item(id INTEGER PRIMARY KEY, stock INT, version INT)")
    db.execute("INSERT INTO item VALUES(1, 10, 1)")
    db.commit()

    for new_stock in (8, 5):
        with db:
            cur = db.execute(
                "UPDATE item SET stock = ?, version = version + 1 "
                "WHERE id = ? AND version = ?",
                (new_stock, 1, 1),
            )
            print("affected rows:", cur.rowcount)

    print("final row:", db.execute("SELECT stock, version FROM item").fetchone())
```

输出：

```text
affected rows: 1
affected rows: 0
final row: (8, 2)
```

第一次更新命中版本 `1` 并将其递增为 `2`；第二次更新仍带条件 `version = 1`，因此影响行数为 `0`。需要注意的是，`rowcount == 0` 既可能是版本冲突，也可能是记录根本不存在——应用层应再做一次查询或按接口约定区分这两种情况：

- 如果接口采用 HTTP 条件请求头 `ETag` 与 `If-Match`，版本不匹配时返回 `412 Precondition Failed`；
- 如果版本号作为请求体字段传递，通常返回 `409 Conflict`，提示客户端重新拉取最新版本后决策。

当同一行存在极高并发写入竞争（如热门商品扣减库存、账户余额变动）时，乐观锁的重试成本会上升，此时可在数据库事务内改用**悲观锁**（如 PostgreSQL 的 `SELECT ... FOR UPDATE`）或单条原子条件更新（`UPDATE ... SET stock = stock - ? WHERE id = ? AND stock >= ?`）。

## 按业务操作划分事务 { #_1 }

把 SQL 查询、多表写入、业务校验和 HTTP 状态码判断全部写进路由函数，会导致业务规则无法脱离 HTTP 层测试，且同一事务编排无法被 CLI 脚本或消息队列消费者复用。

实践中常采用轻量三层拆分，每层保持清晰的职责边界：

```mermaid
flowchart LR
    HTTP["HTTP 请求 / 响应"]
    R["Route 层 (FastAPI Router: 参数解析, 鉴权, 状态码映射)"]
    S["Service 层 (Use Cases: 业务规则, 事务边界 commit/rollback)"]
    REPO["Repository 层 (SQLAlchemy 读写, 返回实体)"]
    DB[("关系型数据库 (PostgreSQL / SQLite)")]

    HTTP <--> R <--> S <--> REPO <--> DB
```

三层分工原则如下：

- **Route 层**：负责 HTTP 协议细节（路径、请求头、响应模型、错误码映射），不直接编写 SQL / ORM 查询，也不调用 `session.commit()`。
- **Service 层**：持有**事务单元（Unit of Work）**边界。只有业务用例清楚哪些写操作必须保持原子性（例如“扣减库存 + 创建订单 + 记录幂等键”要么一起 `commit()`，要么一起 `rollback()`）。
- **Repository 层**：封装具体的数据读写（如 `get_by_id`、`add`、`list_by_cursor`）。需要提前获取自增主键或校验数据库唯一约束时可调用 `session.flush()`，但不在 Repository 内部自行 `commit()`，将提交控制权保留给上层 Service。

## 会话与并发 { #sqlalchemy-20 }

数据库 `Session` 保存当前事务状态与身份映射（Identity Map）缓存。**每个独立并发请求或协程任务都必须持有独立的会话实例**，不能把同一个 `AsyncSession` 同时传给 `asyncio.gather()` 中的多个并发协程。

### 类型安全模型与显式预加载

定义一对多关联（如 `Customer` 与 `Order`）时，访问关联属性若触发隐式查询，同步代码里会酿成 **N+1 查询**问题；而在 `AsyncSession` 中，SQLAlchemy 禁止在普通属性访问时隐式触发异步 I/O，一旦发生懒加载就会直接抛出 `MissingGreenlet` 异常。

推荐做法是在 `relationship()` 中将默认策略设为 `lazy="raise"`，让遗漏预加载在开发与测试期立即暴露；需要关联数据时，在查询语句中显式调用 `selectinload()`（一对多首选，发两条批量 SQL）或 `joinedload()`（多对一首选，通过 `LEFT OUTER JOIN` 一次取回）：

```python
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    selectinload,
)


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    # 设为 lazy="raise"，防止隐式懒加载引发 N+1 或 MissingGreenlet
    orders: Mapped[list["Order"]] = relationship(
        back_populates="customer", lazy="raise"
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id"), index=True, nullable=False
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    customer: Mapped[Customer] = relationship(back_populates="orders", lazy="raise")


engine = create_async_engine(
    "postgresql+asyncpg://app:secret@db.internal:5432/orders",
    pool_size=10,        # 常驻连接数（需结合 Worker 数与数据库上限计算）
    max_overflow=20,     # 突发流量额外允许借用的临时连接数
    pool_pre_ping=True,  # 借出连接前探活，自动剔除因网络闪断/重启失效的连接
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    autoflush=False,
    expire_on_commit=False,  # 异步场景必备：避免 commit() 后读取属性触发隐式刷新报错
)


async def fetch_customer_with_orders(
    session: AsyncSession, customer_id: int
) -> Customer | None:
    """使用 selectinload 显式预加载订单集合，避免 N+1 查询。"""
    stmt = (
        select(Customer)
        .options(selectinload(Customer.orders))
        .where(Customer.id == customer_id)
    )
    return await session.scalar(stmt)
```

### 请求级 `Session` 依赖与异常回滚

在 FastAPI 中使用 `yield` 依赖为每次请求创建独立的 `AsyncSession`：发生未捕获异常时立即 `rollback()`，避免脏事务污染归还给连接池的连接，最后由 `async with` 上下文安全关闭会话。

```python
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """为每次请求分配独立会话；异常时回滚并在退出时归还连接池。"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


DBSession = Annotated[AsyncSession, Depends(get_db_session)]
```

### 同步 `Session` 与异步 `AsyncSession` 对比

| 维度 | 同步 `Session`（`psycopg` / `sqlite3`） | 异步 `AsyncSession`（`asyncpg` / `psycopg` async） |
| :--- | :--- | :--- |
| 对应 FastAPI 路由类型 | 搭配普通 `def` 路由（由 AnyIO 线程池执行） | 搭配 `async def` 路由（直接在事件循环中执行） |
| 并发瓶颈特征 | 受工作线程池容量（默认 40）与数据库连接池共同限制 | 高并发多路 I/O 聚合时内存占用更低，但仍受数据库连接上限与行锁竞争制约 |
| `expire_on_commit` | 默认 `True`（提交后再读属性会再次发 SQL 刷新） | 必须显式设为 `False` |
| 适用场景 | 常规 CRUD 后台、团队偏同步生态或依赖同步扩展库 | 高并发 I/O 网关、单请求同时聚合数据库/缓存/下游异步 HTTP 的服务 |

### 标准库 `sqlite3` 分层事务与回滚示例

下面不依赖第三方库，用标准库 `sqlite3` 演示 `Repository` 与 `Service` 协作完成原子转账：正常转账一起提交，中途触发业务异常则自动回滚已执行的借方扣款。

```python
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import sqlite3


@dataclass(frozen=True)
class AccountRecord:
    account_id: str
    balance_cents: int


class AccountRepository:
    """Repository 层：仅封装 SQL 读写，不调用 commit()。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, account_id: str) -> AccountRecord | None:
        row = self._conn.execute(
            "SELECT account_id, balance_cents FROM accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        return AccountRecord(row[0], row[1]) if row else None

    def update_balance(self, account_id: str, new_balance: int) -> None:
        self._conn.execute(
            "UPDATE accounts SET balance_cents = ? WHERE account_id = ?",
            (new_balance, account_id),
        )


@contextmanager
def transaction_scope(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """显式事务边界：正常退出提交，任何异常立即回滚。"""
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


class TransferService:
    """Service 层：执行业务校验并持有事务边界。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._repo = AccountRepository(conn)

    def transfer(self, from_id: str, to_id: str, amount_cents: int) -> None:
        if amount_cents <= 0:
            raise ValueError("转账金额必须大于 0")
        with transaction_scope(self._conn):
            src = self._repo.get(from_id)
            dst = self._repo.get(to_id)
            if src is None or dst is None:
                raise LookupError("源账户或目标账户不存在")
            if src.balance_cents < amount_cents:
                raise ValueError("源账户余额不足")
            self._repo.update_balance(from_id, src.balance_cents - amount_cents)
            if to_id == "acc_frozen":
                raise RuntimeError("目标账户已冻结，中止入账")
            self._repo.update_balance(to_id, dst.balance_cents + amount_cents)


db = sqlite3.connect(":memory:", isolation_level=None)
db.execute(
    "CREATE TABLE accounts (account_id TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL)"
)
db.execute(
    "INSERT INTO accounts VALUES ('acc_a', 10000), ('acc_b', 2000), ('acc_frozen', 0)"
)
db.isolation_level = ""  # 开启标准事务控制

service = TransferService(db)
repo = AccountRepository(db)

service.transfer("acc_a", "acc_b", 3000)
print("正常转账后:", repo.get("acc_a"), repo.get("acc_b"))

try:
    service.transfer("acc_a", "acc_frozen", 1000)
except RuntimeError as err:
    print("异常中止:", err)

print("回滚后余额:", repo.get("acc_a"), repo.get("acc_frozen"))
```

输出：

```text
正常转账后: AccountRecord(account_id='acc_a', balance_cents=7000) AccountRecord(account_id='acc_b', balance_cents=5000)
异常中止: 目标账户已冻结，中止入账
回滚后余额: AccountRecord(account_id='acc_a', balance_cents=7000) AccountRecord(account_id='acc_frozen', balance_cents=0)
```

## 迁移表结构 { #schema-alembic }

### 为什么不在应用启动时调用 `create_all`

开发原型时常见的 `Base.metadata.create_all(engine)` 不能用于生产环境的表结构演进：

- 它只创建尚未存在的表，无法处理加列、修改字段类型、增删约束或新建索引；
- 多 Worker 或多 Pod 同时启动时，并发执行建表语句容易引发元数据锁竞争或报错；
- 缺少版本历史与回滚脚本，难以审计和复现。

SQLAlchemy 生态使用 **Alembic** 将每次表结构变更记录为纳入 Git 管理的 Python 迁移脚本：

```bash
# 1. 根据 ORM 元数据与当前数据库差异生成迁移脚本草稿
alembic revision --autogenerate -m "add_orders_idempotency_key"

# 2. 人工审查生成的 migrations/versions/<rev>_*.py：
#    - 列重命名容易被 autogenerate 误判为 DROP 旧列 + ADD 新列（会丢失数据）
#    - 大表建索引在 PostgreSQL 中应改用 CREATE INDEX CONCURRENTLY 避免阻塞写入
#    - 确认 downgrade() 回滚路径同样安全可用

# 3. 通过独立发布/迁移 Job 执行升级（不要放到应用启动钩子）
alembic upgrade head

# 4. 在测试环境验证回滚与重新升级的幂等性
alembic downgrade -1 && alembic upgrade head
```

### 兼容新旧版本的扩展—收缩迁移

滚动发布（Rolling Update）期间，旧版与新版应用实例会同时连接同一个数据库。直接执行 `RENAME COLUMN` 或删除旧列，会导致仍在服务的旧实例立刻抛出 `UndefinedColumn`。

零停机改表通常采用**扩展—收缩（Expand-and-Contract）**三阶段策略：

```mermaid
flowchart LR
    S1["1. Expand: 新增可空新列, 新代码双写新旧列, 分批回填历史数据"]
    S2["2. Migrate: 核对新旧列一致, 切换读取新列, 补充 NOT NULL 约束"]
    S3["3. Contract: 停止写入旧列, 确认无旧实例读取后删除旧列"]

    S1 --> S2 --> S3
```

## 响应之后的工作 { #backgroundtasks-vs }

当接口需要触发非核心路径的后续动作（发邮件、生成报表、回调 Webhook、批量向量化）时，需要明确区分进程内后台任务与独立持久化任务队列：

| 对比维度 | FastAPI `BackgroundTasks` | 独立消息队列 Worker（Redis + ARQ / Taskiq / Celery） |
| :--- | :--- | :--- |
| 执行载体 | 与当前 HTTP 请求位于同一个 Web Worker 进程内 | 独立的后台 Worker 进程集群，与 Web 服务解耦 |
| 进程重启 / OOM 时 | 内存中排队的任务直接丢失 | 任务持久化在 Redis / RabbitMQ / 数据库中，重启可恢复 |
| 重试与死信队列 | 无内置机制 | 支持指数退避重试、最大重试上限、死信队列（DLQ）与定时调度 |
| 资源隔离 | 耗时或高内存任务会拖慢在线 API 延迟 | 独立扩缩容，不影响在线接口响应 |
| 适用场景 | 耗时极短（通常 `< 100ms`）且允许偶发丢失的轻量收尾（如非关键埋点） | 不可丢失的可靠业务（支付通知、邮件/短信、大文件导出、批处理任务） |

> 如果业务要求“不能丢单”，就不能用 `BackgroundTasks` 处理。对于强一致场景，即使使用独立消息队列，也要考虑“数据库刚 `commit()` 完、进程在投递消息前崩溃”的窗口期——此时应采用 **Transactional Outbox（事务发件箱）模式**，在同一个数据库事务里写入业务表和发件箱表，再由后台轮询器或 CDC 进程可靠转发到消息队列。

## 部署时观察什么 { #_3 }

生产排障需要把接口的错误率、P95/P99 延迟与数据库连接池等待、长事务耗时及后台队列积压关联起来观察。

### 分离存活探针（`/healthz`）与就绪探针（`/readyz`）

容器编排与负载均衡通常配置两类探针，职责不能混用：

- **存活探针 `GET /healthz`（Liveness）**：仅验证当前进程和事件循环是否仍在响应，直接返回 `200 {"status": "alive"}`。不要在 `/healthz` 里访问数据库或外部依赖，否则数据库短暂抖动几秒时，编排平台会误判所有应用实例死亡并集中重启，引发级联雪崩。
- **就绪探针 `GET /readyz`（Readiness）**：验证该实例当前是否适合承接新流量，例如在短超时内执行轻量 `SELECT 1` 确认数据库连接可用，并检查进程是否已进入停机排水状态。检查失败时返回 `503 Service Unavailable`，负载均衡会将该实例暂时移出转发池而不重启进程；依赖恢复后再自动接流。

### 结构化 JSON 日志与 `contextvars` 关联

生产日志应输出单行结构化 JSON 而非散落的 `print()`，便于日志系统按字段索引。在异步服务中，同一线程内并发运行着多个请求协程，不能把 `request_id` 存放在全局变量或 `threading.local()` 中（会发生串号），而应使用标准库 `contextvars.ContextVar` 实现协程级隔离：

```python
import contextvars
import json
import logging
import sys

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)


class JsonLogFormatter(logging.Formatter):
    """输出单行 JSON 日志，自动附加当前协程的 request_id。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get(),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonLogFormatter())
logger = logging.getLogger("api.demo")
logger.handlers = [handler]
logger.setLevel(logging.INFO)
logger.propagate = False

token = request_id_var.set("req_8f2a9c10")
try:
    logger.info("订单创建成功")
finally:
    request_id_var.reset(token)
```

输出：

```text
{"level": "INFO", "logger": "api.demo", "request_id": "req_8f2a9c10", "message": "订单创建成功"}
```

### 环境变量配置、Worker 模型与代理信任边界

- **12-Factor 配置注入**：数据库连接串、签名密钥、日志级别和 CORS 白名单全部通过环境变量注入，使用 `pydantic-settings` 的 `BaseSettings` 在启动阶段强校验，缺少关键配置时直接失败退出，不把生产 `.env` 提交进版本库。
- **多核 Worker 与连接池核算**：
  - 物理机 / 虚拟机部署：使用 `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4`，同时核算 `总 Worker 数 * (pool_size + max_overflow) < 数据库 max_connections`（保留运维与迁移连接余量）；
  - 容器 / Kubernetes 部署：常见做法是每个容器只运行 1 个单进程 Uvicorn，把进程重启、CPU 配额与水平扩缩容交给 Kubernetes ReplicaSet + HPA 统一管理，内存与日志监控更清晰。
- **反向代理头信任边界**：应用位于 Nginx / Envoy / Cloudflare 之后时，给 Uvicorn 传入 `--proxy-headers --forwarded-allow-ips="10.0.0.0/8"`，只信任明确的内网代理网段。面向公网部署时不要盲目配置 `*`，否则客户端可伪造 `X-Forwarded-For` 绕过基于 IP 的限流策略。

### `SIGTERM` 平滑停机

版本发布或缩容时，平台先发送 `SIGTERM`，在宽限期（如 Kubernetes 默认 `terminationGracePeriodSeconds: 30`）后再发送 `SIGKILL`。完整的平滑下线流程如下：

```mermaid
sequenceDiagram
    participant K8S as Kubernetes / 负载均衡器
    participant APP as FastAPI + Uvicorn 进程
    participant DB as 数据库连接池

    K8S->>APP: 1. 发送 SIGTERM，同时从转发列表摘除该实例
    Note over APP: 2. /readyz 返回 503，停止接收新连接
    Note over APP: 3. 继续处理并响应已进入的在途请求
    APP->>DB: 4. 执行 lifespan yield 后清理段，关闭连接池
    APP-->>K8S: 5. 以退出码 0 结束，避免 502 与半截事务
```

容器镜像的启动命令应使用 `exec` 形式（如 Dockerfile `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]` 或启动脚本末尾 `exec uvicorn ...`），保证 Uvicorn 作为 PID 1 直接收到 `SIGTERM`，而不是被外层 Shell 吞掉信号。

### 上线前核对要点

1. 表结构变更通过独立 Alembic 迁移任务执行，应用代码不含 `create_all()`；
2. 所有下游 HTTP 请求和数据库操作均设置了明确的连接超时与读取超时；
3. `async def` 路由中不含同步阻塞调用，同步库放在 `def` 路由或独立后台队列；
4. `/healthz` 与 `/readyz` 已分离，异常响应统一为 RFC 9457 且不向客户端暴露堆栈；
5. 全集群总连接池上限低于数据库 `max_connections`，`--forwarded-allow-ips` 仅覆盖受信任代理网段；
6. 容器内以 PID 1 直接运行 Uvicorn，实测过 `SIGTERM` 排水退出路径。

## 习题 { #_4 }

??? question "习题 1：在 `sqlite3` 上实现带防重幂等的单事务订单服务"

    下单接口需要把“写入 `orders` 表”和“写入 `idempotency_keys` 幂等表”放进同一个数据库事务，避免订单写入成功但幂等记录丢失。请使用标准库 `sqlite3` 实现 `OrderService.create_order(idempotency_key, sku, amount_cents)`：

    1. 首次调用插入订单并持久化请求指纹与响应 JSON，返回 `(201, order_dict)`；
    2. 相同 `idempotency_key` 与相同参数重试时，直接返回缓存的订单结果且 `orders` 表行数保持为 `1`；
    3. 相同 `idempotency_key` 但参数不同时抛出 `ValueError`（接口层映射为 `422` 或 `409`）。

    ??? note "参考解答"

        利用主键唯一约束与单事务原子提交，在同一个事务里先查幂等表，未命中再写入业务表和幂等表并统一 `commit()`：

        ```python
        import hashlib
        import json
        import sqlite3


        class OrderService:
            def __init__(self, conn: sqlite3.Connection) -> None:
                self._conn = conn

            @staticmethod
            def _hash_payload(sku: str, amount_cents: int) -> str:
                raw = json.dumps(
                    {"sku": sku, "amount_cents": amount_cents}, sort_keys=True
                ).encode()
                return hashlib.sha256(raw).hexdigest()

            def create_order(
                self,
                *,
                idempotency_key: str,
                sku: str,
                amount_cents: int,
            ) -> tuple[int, dict[str, object]]:
                fp = self._hash_payload(sku, amount_cents)
                try:
                    row = self._conn.execute(
                        "SELECT fingerprint, response_json FROM idempotency_keys "
                        "WHERE idem_key = ?",
                        (idempotency_key,),
                    ).fetchone()
                    if row is not None:
                        saved_fp, saved_json = row
                        if saved_fp != fp:
                            raise ValueError("Idempotency-Key 已被用于不同的请求参数")
                        return 201, json.loads(saved_json)

                    cursor = self._conn.execute(
                        "INSERT INTO orders (sku, amount_cents) VALUES (?, ?)",
                        (sku, amount_cents),
                    )
                    order_payload: dict[str, object] = {
                        "order_id": cursor.lastrowid,
                        "sku": sku,
                        "amount_cents": amount_cents,
                    }
                    self._conn.execute(
                        "INSERT INTO idempotency_keys "
                        "(idem_key, fingerprint, response_json) VALUES (?, ?, ?)",
                        (idempotency_key, fp, json.dumps(order_payload)),
                    )
                    self._conn.commit()
                    return 201, order_payload
                except Exception:
                    self._conn.rollback()
                    raise


        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE orders ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "sku TEXT NOT NULL, amount_cents INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE idempotency_keys ("
            "idem_key TEXT PRIMARY KEY, "
            "fingerprint TEXT NOT NULL, response_json TEXT NOT NULL)"
        )

        svc = OrderService(conn)
        print("首次:", svc.create_order(idempotency_key="k-001", sku="BOOK-3014", amount_cents=8900))
        print("重放:", svc.create_order(idempotency_key="k-001", sku="BOOK-3014", amount_cents=8900))
        print("订单总数:", conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0])

        try:
            svc.create_order(idempotency_key="k-001", sku="BOOK-3014", amount_cents=9900)
        except ValueError as err:
            print("参数冲突:", err)
        ```

        输出：

        ```text
        首次: (201, {'order_id': 1, 'sku': 'BOOK-3014', 'amount_cents': 8900})
        重放: (201, {'order_id': 1, 'sku': 'BOOK-3014', 'amount_cents': 8900})
        订单总数: 1
        参数冲突: Idempotency-Key 已被用于不同的请求参数
        ```

??? question "习题 2：验证并发协程下 `contextvars` 日志上下文隔离"

    异步 Web 服务中多个并发请求交替运行在同一个事件循环线程里。请使用 `asyncio` 与 `contextvars.ContextVar` 启动 5 个模拟请求任务，每个任务设置各自的 `request_id`，并经过两次不同时长的 `await asyncio.sleep(...)` 交错挂起恢复后读取 `request_id_var.get()`，打印结果验证是否发生串号。

    ??? note "参考解答"

        `asyncio.create_task()` 会复制当前上下文给新创建的 `Task`，因此各任务在任意 `await` 切换点都不会互相覆盖 `ContextVar`：

        ```python
        import asyncio
        import contextvars

        request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
            "request_id", default="-"
        )


        async def db_step(step_name: str, delay: float) -> tuple[str, str]:
            await asyncio.sleep(delay)
            return step_name, request_id_var.get()


        async def handle_request(rid: str, delay: float) -> tuple[str, list[tuple[str, str]]]:
            token = request_id_var.set(rid)
            try:
                r1 = await db_step("auth", delay)
                r2 = await db_step("query_orders", delay / 2)
                return rid, [r1, r2]
            finally:
                request_id_var.reset(token)


        async def main() -> None:
            tasks = [
                asyncio.create_task(handle_request(f"req_{i}", delay=(5 - i) * 0.01))
                for i in range(5)
            ]
            for expected_rid, steps in await asyncio.gather(*tasks):
                matched = all(seen == expected_rid for _, seen in steps)
                print(expected_rid, "一致:", matched, steps)


        asyncio.run(main())
        ```

        输出：

        ```text
        req_0 一致: True [('auth', 'req_0'), ('query_orders', 'req_0')]
        req_1 一致: True [('auth', 'req_1'), ('query_orders', 'req_1')]
        req_2 一致: True [('auth', 'req_2'), ('query_orders', 'req_2')]
        req_3 一致: True [('auth', 'req_3'), ('query_orders', 'req_3')]
        req_4 一致: True [('auth', 'req_4'), ('query_orders', 'req_4')]
        ```

??? question "习题 3：实现分离式 `/healthz` 与 `/readyz` 探针（含停机排水态）"

    编写一个 FastAPI 探针模块，使用 `ReadinessProbe` 封装 `shutting_down: bool` 状态与异步回调 `check_db()`：

    1. `GET /healthz` 始终快速返回 `200 {"status": "alive"}`，不访问数据库；
    2. `GET /readyz` 在 `shutting_down=True` 时返回 `503` 及原因 `"draining"`；在数据库探活失败或超过 1 秒超时时返回 `503` 及原因 `"database_unavailable"`；两者正常时返回 `200 {"status": "ready"}`。

    ??? note "参考解答"

        通过 `asyncio.wait_for(..., timeout=1.0)` 为数据库探活加上硬超时，防止探针自身被慢连接拖死：

        ```python
        import asyncio
        from collections.abc import Awaitable, Callable
        from dataclasses import dataclass

        from fastapi import FastAPI, status
        from fastapi.responses import JSONResponse


        @dataclass
        class ReadinessProbe:
            check_db: Callable[[], Awaitable[bool]]
            shutting_down: bool = False

            async def evaluate(self) -> tuple[int, dict[str, str]]:
                if self.shutting_down:
                    return status.HTTP_503_SERVICE_UNAVAILABLE, {
                        "status": "not_ready",
                        "reason": "draining",
                    }
                try:
                    db_ok = await asyncio.wait_for(self.check_db(), timeout=1.0)
                except TimeoutError:
                    db_ok = False
                if not db_ok:
                    return status.HTTP_503_SERVICE_UNAVAILABLE, {
                        "status": "not_ready",
                        "reason": "database_unavailable",
                    }
                return status.HTTP_200_OK, {"status": "ready"}


        async def ping_database() -> bool:
            return True


        probe = ReadinessProbe(check_db=ping_database)
        app = FastAPI()


        @app.get("/healthz")
        async def liveness() -> dict[str, str]:
            # 存活探针不访问外部依赖，避免数据库抖动触发集群重启
            return {"status": "alive"}


        @app.get("/readyz")
        async def readiness() -> JSONResponse:
            code, payload = await probe.evaluate()
            return JSONResponse(status_code=code, content=payload)
        ```

## 参考资料

- [SQLAlchemy 2.0 官方文档：ORM 与 Core 总览](https://docs.sqlalchemy.org/en/20/)
- [SQLAlchemy 2.0 官方文档：Asynchronous I/O (`asyncio`)](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)
- [Alembic 官方文档](https://alembic.sqlalchemy.org/en/latest/)
- [Uvicorn 官方文档：Deployment（部署与代理头配置）](https://www.uvicorn.org/deployment/)
- [Python 官方文档：`contextvars` — 上下文变量](https://docs.python.org/3/library/contextvars.html)
- [Kubernetes 官方文档：Configure Liveness, Readiness and Startup Probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)
