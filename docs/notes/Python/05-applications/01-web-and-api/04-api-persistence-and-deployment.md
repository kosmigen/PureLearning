# API 持久化、事务与生产部署

把一个接口在本地 `uvicorn --reload` 跑通只需十分钟，但让它在真实流量、并发事务竞争、数据库表结构变更、进程重启与容器弹性扩缩容下长年稳定运行，考验的则是**分层架构、事务边界、Schema 演进与可观测部署**这四项硬功夫。

本章将打通 Web API 迈向生产的最后一公里：从清晰的三层持久化架构和 SQLAlchemy 2.0 现代模式出发，深入 Alembic 零停机迁移、后台任务可靠性边界，最终落脚到生产健康探针、多进程部署模型与 `SIGTERM` 优雅停机清单。

---

## 分层架构与持久化抽象

如果把 `SELECT` / `INSERT`、扣减库存、写审计日志与 HTTP 状态码判断全部糊在一个 200 行的 FastAPI 路由函数里，很快就会遇到三大灾难：业务规则无法脱离 HTTP 请求进行单元测试、换一次查询条件要改五个路由、不同入口（API、CLI 脚本、消息队列消费者）无法复用同一套事务编排。

推荐采用轻量但边界清晰的三层职责拆分（无需过度套用臃肿的 Java 式抽象工厂）：

```mermaid
flowchart LR
    HTTP["HTTP 请求 / 响应"]
    R["Route 层 (FastAPI Router)<br/>参数解析、鉴权依赖、HTTP 状态码映射"]
    S["Service 层 (Use Cases)<br/>核心业务规则、跨表事务边界 commit/rollback"]
    REPO["Repository 层 (Data Access)<br/>封装 SQLAlchemy 查询/写入，返回领域/ORM 实体"]
    DB[("关系型数据库<br/>PostgreSQL / SQLite")]

    HTTP <--> R <--> S <--> REPO <--> DB
```

**各层黄金铁律**：

- **Route 层**：只懂 HTTP（路径、Header、状态码、Pydantic 序列化），**不直接写 SQL / ORM 查询语句**，也不直接调用 `session.commit()`；
- **Service 层**：持有**事务单元（Unit of Work）边界**——只有业务层知道“扣减库存 + 创建订单 + 写入幂等记录”必须同生共死（同一事务 `commit()` 或一起 `rollback()`）；
- **Repository 层**：只负责数据存取（如 `get_by_id`、`add`、`list_by_cursor`），内部只调用 `session.flush()` 获取自增主键或提前触发约束检查，**绝不私自调用 `commit()`**，把提交控制权交还给上层 Service！

---

## SQLAlchemy 2.0 现代模式与异步陷阱

SQLAlchemy 2.0 引入了完整的 PEP 484 类型安全宣言式建模（`DeclarativeBase` + `Mapped[T]` + `mapped_column()`）和统一的 `select(...)` 查询风格，全面取代了 1.x 时代无类型推导的 `Column(...)` 与旧式 `session.query(...)`。

### 类型安全模型与显式预加载

在定义一对多关联（如 `User` -> `Order`）时，线上最臭名昭著的性能杀手是 **N+1 查询**；而在 **`AsyncSession`** 中，SQLAlchemy 甚至**直接禁止隐式懒加载（Lazy Loading）**——一旦你在属性访问时触发隐式 SQL，它会立即抛出 `MissingGreenlet` 异常。正确做法是在 `relationship()` 中将默认加载策略设为 `lazy="raise"`（开发期就强制暴露遗漏！），并在需要关联数据的查询中显式使用 **`selectinload()`**（一对多首选）或 **`joinedload()`**（多对一首选）。

```python
from datetime import datetime, timezone
from sqlalchemy import ForeignKey, Integer, String, DateTime, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, selectinload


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
    # 设为 lazy="raise"，杜绝隐式懒加载引发 N+1 查询或异步 MissingGreenlet 报错
    orders: Mapped[list["Order"]] = relationship(back_populates="customer", lazy="raise")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True, nullable=False)
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    customer: Mapped[Customer] = relationship(back_populates="orders", lazy="raise")


# 创建异步引擎与会话工厂
engine = create_async_engine(
    "postgresql+asyncpg://app:secret@db.internal:5432/orders",
    pool_size=10,        # 常驻连接数（按 Worker 数与数据库 max_connections 严格规划）
    max_overflow=20,     # 突发流量额外允许借用的临时连接数
    pool_pre_ping=True,  # 借出连接前探活，自动剔除因数据库重启/防火墙断开的僵尸连接
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    autoflush=False,
    expire_on_commit=False,  # 异步场景铁律！防止 commit() 后访问对象属性触发隐式刷新报错
)


async def fetch_customer_with_orders(session: AsyncSession, customer_id: int) -> Customer | None:
    """使用 selectinload 仅发 2 条批量 SQL 预加载客户及其订单，零 N+1 查询。"""
    stmt = (
        select(Customer)
        .options(selectinload(Customer.orders))
        .where(Customer.id == customer_id)
    )
    return await session.scalar(stmt)
```

### 请求级 `Session` 依赖与异常自动回滚

通过 FastAPI `yield` 依赖为每次请求分配独立的 `AsyncSession`：一旦路由或服务层抛出任何未捕获异常，在 `except` 分支立即执行 `await session.rollback()`，防止失效事务污染连接池，并在 `finally` 中归还连接。

```python
from collections.abc import AsyncIterator
from typing import Annotated
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """每个 HTTP 请求分配独立 Session；异常自动回滚并可靠归还连接池。"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


DBSession = Annotated[AsyncSession, Depends(get_db_session)]
```

### 同步 `Session` vs 异步 `AsyncSession` 选型对照

| 维度 | 同步 `Session`（`psycopg` / `sqlite3`） | 异步 `AsyncSession`（`asyncpg` / `psycopg` async） |
| :--- | :--- | :--- |
| **对应 FastAPI 路由类型** | **必须搭配普通 `def` 路由**（自动走 AnyIO 线程池） | **搭配 `async def` 路由**（直接跑在事件循环） |
| **并发上限特征** | 受制于线程池大小（默认 40）与数据库连接池大小 | 高并发 I/O 聚合时内存极省，但**仍受数据库自身连接数与锁竞争上限约束** |
| **`expire_on_commit`** | 默认 `True`（commit 后读字段会偷偷再发一条 SQL） | **必须显式设为 `False`** |
| **适用建议** | 团队熟悉同步 ORM、生态插件多、常规中小型企业后台首选 | 高并发 I/O 网关、同时聚合多路下游异步 HTTP/Redis/DB 的现代微服务首选 |

下面我们用 Python 内置 `sqlite3` 写出一个**无需安装第三方库即可直接运行**的分层事务示例（Route -> Service -> Repository），清晰演示“事务成功提交”与“中途异常自动原子回滚”的真实效果：

```python
from contextlib import contextmanager
from dataclasses import dataclass
import sqlite3
from typing import Iterator


@dataclass(frozen=True)
class AccountRecord:
    account_id: str
    balance_cents: int


class AccountRepository:
    """Repository 层：仅封装 SQL 读写，绝不私自调用 commit()。"""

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
    """显式事务上下文：成功则 commit，任何异常立即 rollback。"""
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


class TransferService:
    """Service 层：编排业务校验与原子事务边界。"""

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
            # 模拟写完借方后若目标账户被冻结触发异常，验证借方扣款会被完整回滚
            if to_id == "acc_frozen":
                raise RuntimeError("目标账户已冻结，中止入账")
            self._repo.update_balance(to_id, dst.balance_cents + amount_cents)


# --- 本地内存 SQLite 验证原子事务与回滚 ---
db = sqlite3.connect(":memory:", isolation_level=None)
db.execute("CREATE TABLE accounts (account_id TEXT PRIMARY KEY, balance_cents INTEGER NOT NULL)")
db.execute("INSERT INTO accounts VALUES ('acc_a', 10000), ('acc_b', 2000), ('acc_frozen', 0)")
db.isolation_level = ""  # 开启标准隐式事务控制

service = TransferService(db)
repo = AccountRepository(db)

# 1. 正常转账成功提交
service.transfer("acc_a", "acc_b", 3000)
assert repo.get("acc_a") == AccountRecord("acc_a", 7000)
assert repo.get("acc_b") == AccountRecord("acc_b", 5000)

# 2. 中途失败触发回滚：acc_a 余额保持 7000，绝不会凭空蒸发 1000 分！
try:
    service.transfer("acc_a", "acc_frozen", 1000)
except RuntimeError:
    pass

assert repo.get("acc_a") == AccountRecord("acc_a", 7000)
assert repo.get("acc_frozen") == AccountRecord("acc_frozen", 0)
print("分层事务提交与异常原子回滚验证通过！")
```

---

## 数据库 Schema 演进与 Alembic 零停机迁移

初学者常在应用启动时顺手写一句 `Base.metadata.create_all(engine)`。**这条语句在生产环境绝对禁止用于表结构演进**：

- 它**只会创建尚不存在的新表**，对已有表新增列、改类型、加约束、建索引或删列完全无能为力；
- 多进程 Worker 或多个 Kubernetes Pod 同时启动时，并发执行 `create_all` 极易触发元数据锁竞争或建表报错；
- 没有任何版本审计历史，也无法回滚。

SQLAlchemy 生态的标准迁移工具是 **Alembic**，它把每一次数据库结构变更都变成纳入 Git 版本控制、可审查、可回放、可回滚的 Python 迁移脚本：

```bash
# 1. 根据 ORM 模型与当前数据库差异自动生成迁移草稿
alembic revision --autogenerate -m "add_orders_idempotency_key"

# 2. 【强制人工审查！】检查生成的 migrations/versions/<rev>_*.py：
#    - 重命名列会被 autogenerate 误判为 "DROP 旧列 + ADD 新列"（直接删数据！）
#    - 检查大表索引是否需要 PostgreSQL CREATE INDEX CONCURRENTLY 避免锁表写阻塞
#    - 确认 downgrade() 回滚路径同样安全可用

# 3. 在预发/生产环境通过独立迁移 Job（而非应用启动钩子）执行升级
alembic upgrade head

# 4. 验证回滚与再次升级的幂等安全性（在测试环境演练）
alembic downgrade -1 && alembic upgrade head
```

### 零停机迁移：扩展—收缩（Expand-and-Contract）策略

在滚动发布（Rolling Update）期间，旧版本应用 Pod 与新版本应用 Pod 会在几分钟内**同时连接同一个数据库**。如果你一步直接 `RENAME COLUMN full_name TO display_name` 或删除某列，旧版本 Pod 会瞬间大面积报错 `UndefinedColumn`！

生产零停机改表的标准范式是**扩展—收缩（Expand-and-Contract）三阶段发布**：

```mermaid
flowchart LR
    S1["阶段 1：Expand（扩展）<br/>1. Alembic 新增可空新列 display_name<br/>2. 发布新代码：双写 full_name + display_name<br/>3. 后台分批回填历史数据"]
    S2["阶段 2：Migrate（切换读取）<br/>1. 校验历史回填 100% 一致<br/>2. 发布代码改为只读 display_name<br/>3. 为 display_name 加上 NOT NULL 约束"]
    S3["阶段 3：Contract（收缩清理）<br/>1. 发布代码停止写入旧列 full_name<br/>2. Alembic 迁移安全删除旧列 full_name"]

    S1 --> S2 --> S3
```

---

## 异步后台任务边界：`BackgroundTasks` vs 独立持久化队列

当接口需要触发非核心同步路径的耗时动作（发送邮件、生成 PDF 账单、调用大模型批量向量化、推送 Webhook 通知）时，工程师必须在两种后台执行机制间做出严格区分：

| 对比维度 | FastAPI `BackgroundTasks` | 独立消息队列 Worker（Redis + **ARQ** / **Taskiq** / **Celery**） |
| :--- | :--- | :--- |
| **执行载体** | 与当前 HTTP 请求处于**同一个 Web Worker 进程内** | 独立的后台 Worker 进程集群，与 Web API 解耦 |
| **进程重启 / OOM 崩溃时** | **内存中排队任务瞬间永久丢失** | 任务持久化在 Redis / RabbitMQ / PostgreSQL 中，重启自动恢复 |
| **失败自动重试与死信队列** | 无内置机制 | 原生支持指数退避重试、最大重试次数、死信队列（DLQ）与定时任务 |
| **资源隔离性** | 耗时任务会抢占 Web Worker 的 CPU 与线程池资源 | 独立扩缩容，重任务绝不拖慢在线 API 延迟 |
| **正确适用场景** | 极轻量（< 100ms）、**允许偶发丢失**的收尾动作（写非关键埋点、刷新本地缓存） | **任何绝不允许丢单的可靠业务**：发支付回调、发邮件/短信、导出大文件、LLM 批处理 |

!!! warning "常见生产误区：拿 `BackgroundTasks` 发交易通知或导出大报表"
    一旦发布新版本触发容器重启，或某次大报表把内存吃满触发 OOMKilled，所有排在 `BackgroundTasks` 里的任务都会悄无声息地消失。凡是业务上“丢了会被客户投诉”的异步工作，一律写入持久化任务队列（高一致性场景甚至需采用 **Transactional Outbox 事务发件箱模式**，在同一个数据库事务里写业务表和发件箱表）。

---

## 生产可观测性与部署清单

代码写完只是完成了一半，一个真正能上线扛流量的 FastAPI 服务必须配齐以下五项生产基建：

### 1. 存活探针（`/healthz`）与就绪探针（`/readyz`）严格分离

这是 Kubernetes / 负载均衡部署中最容易写反的配置：

- **存活探针 `GET /healthz`（Liveness）**：只检查**当前应用进程本身有没有死锁或事件循环彻底卡死**，直接返回 `200 {"status": "ok"}`。**绝对不要在 `/healthz` 里查数据库或下游服务！** 否则数据库抖动 5 秒时，K8s 会误以为所有 Web Pod 都死了而疯狂重启整个集群，引发级联雪崩。
- **就绪探针 `GET /readyz`（Readiness）**：检查**该实例是否已准备好承接流量**（如执行轻量的 `SELECT 1` 检测数据库连接池可用、且进程尚未进入优雅停机排水状态）。失败时返回 `503 Service Unavailable`，负载均衡器会把它临时摘出流量池，但不会杀掉进程；数据库恢复后自动重新接流。

### 2. 结构化 JSON 日志与 `contextvars` 请求关联

生产环境严禁使用裸 `print()`。应当通过标准库 `contextvars.ContextVar` 保存当前请求的 `request_id`（异步协程切换时自动隔离上下文，绝不串号！），结合 JSON 日志格式让每一行来自 Route、Service、Repository 的日志自动带上 `request_id`、`method`、`path`、`status_code` 和 `duration_ms`，方便在 Grafana Loki / Datadog / ELK 中一键串联整条请求链路。

```python
import contextvars
import json
import logging
import sys

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class JsonLogFormatter(logging.Formatter):
    """输出结构化单行 JSON 日志，并自动注入当前协程的 request_id。"""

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

### 3. 12-Factor 环境变量配置注入

数据库连接串、JWT 密钥、日志级别、CORS 允许域名必须与代码解耦，全部通过环境变量（配合 `pydantic-settings` 的 `BaseSettings` 在启动阶段强校验，缺关键密钥直接快速失败退出，绝不带着空密钥上线）。严禁把 `.env` 生产密钥提交进 Git 仓库。

### 4. 多进程 Worker 部署模型与反向代理信任边界

Python 单进程受限于单核 CPU，因此部署时有两种标准多核利用模型：

- **物理机 / 虚拟机部署**：使用 `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4`（经验起点为 `CPU 核数` 或 `2 * CPU + 1`，同时务必注意 `Worker 数 * 单进程数据库连接池上限 < 数据库 max_connections`！）。
- **容器化 / Kubernetes 部署（现代首选）**：**每个容器只跑 1 个单进程 Uvicorn**（例如 `uvicorn app.main:app --host 0.0.0.0 --port 8000`），把进程守护、CPU 配额限制、OOM 重启与水平扩缩容全部交给 Kubernetes ReplicaSet + HPA 统一编排，日志采集与内存监控最干净可控。

此外，当 FastAPI 部署在 Nginx / Envoy / Cloudflare 反向代理之后时，必须开启代理头解析（Uvicorn 命令行传入 `--proxy-headers --forwarded-allow-ips="10.0.0.0/8"`，**仅信任你自己的内网代理网段，绝不要在直面公网时盲配 `*`**），否则攻击者可以随意伪造 `X-Forwarded-For` 绕过基于 IP 的限流器。

### 5. `SIGTERM` 优雅停机（Graceful Shutdown）

发布新版本或缩容时，编排平台会先向容器发送 `SIGTERM` 信号，等待宽限期（如 K8s 默认 `terminationGracePeriodSeconds: 30`）后才强杀 `SIGKILL`。完整的零报错发布流水线如下：

```mermaid
sequenceDiagram
    participant K8S as Kubernetes / 负载均衡器
    participant APP as FastAPI + Uvicorn 进程
    participant DB as 数据库连接池

    K8S->>APP: 1. 发送 SIGTERM 准备下线，同时从转发池摘除该 Pod
    Note over APP: 2. /readyz 立即返回 503，停止接收新 TCP 连接
    Note over APP: 3. 继续把已在处理中的在途请求完整执行完并返回响应
    APP->>DB: 4. 触发 lifespan yield 之后清理段：关闭连接池并刷盘日志
    APP-->>K8S: 5. 退出码 0 干净结束（全程零 502 / 零半截事务）
```

!!! tip "上线前生产检查清单（Production Readiness Checklist）"
    1. 数据库迁移通过独立 Alembic Job 完成，应用代码里无 `create_all()`；
    2. 所有外部 HTTP 与数据库调用均配置了明确超时（Connect + Read Timeout），无无限挂起风险；
    3. `async def` 路由中零同步阻塞调用，同步库已放在 `def` 路由或独立队列；
    4. `/healthz` 与 `/readyz` 已分离；错误响应统一 RFC 9457 且严禁泄露 Traceback；
    5. 多 Worker 连接池总和已核对小于数据库 `max_connections`；`--forwarded-allow-ips` 严格限定内网代理网段；
    6. 容器镜像内配置 `exec uvicorn ...` 作为 PID 1，确保 `SIGTERM` 信号直接送达 Uvicorn 而非被外层 Shell 吞掉！

---

## 练习与实战

### 练习 1：在 `sqlite3` 上实现支持防重幂等的订单创建 Service 事务

在真实下单接口中，必须将“写入订单表”与“记录 `Idempotency-Key` 幂等结果表”放在**同一个数据库事务**里——这样既不会出现“订单落库了但幂等键没记上”，也不会出现“幂等键记上了但订单回滚了”。请使用标准库 `sqlite3` 建两张表 `orders` 与 `idempotency_keys`，实现 `OrderService.create_order(idempotency_key, sku, amount_cents)`，验证：

1. 首次调用创建订单并返回 `(201, order_dict)`；
2. 相同 `idempotency_key` 与相同参数重试时，直接从幂等表返回相同订单结果且 `orders` 表总行数仍为 `1`；
3. 相同 `idempotency_key` 但参数不一致时抛出 `ValueError`（对应 HTTP `422`）。

??? success "点击查看答案与解析"
    **核心思路**：借助关系型数据库的 `PRIMARY KEY` 唯一约束与 ACID 单事务语义，在同一个事务里先查幂等表，未命中则插入订单并插入幂等记录后一并 `commit()`，天然解决“业务表与幂等表不一致”的分布式难题。

    ```python
    import hashlib
    import json
    import sqlite3


    class OrderService:
        def __init__(self, conn: sqlite3.Connection) -> None:
            self._conn = conn

        @staticmethod
        def _hash_payload(sku: str, amount_cents: int) -> str:
            raw = json.dumps({"sku": sku, "amount_cents": amount_cents}, sort_keys=True).encode()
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
                    "SELECT fingerprint, response_json FROM idempotency_keys WHERE idem_key = ?",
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
                    "INSERT INTO idempotency_keys (idem_key, fingerprint, response_json) VALUES (?, ?, ?)",
                    (idempotency_key, fp, json.dumps(order_payload)),
                )
                self._conn.commit()
                return 201, order_payload
            except Exception:
                self._conn.rollback()
                raise


    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT NOT NULL, amount_cents INTEGER NOT NULL)")
    conn.execute("CREATE TABLE idempotency_keys (idem_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response_json TEXT NOT NULL)")

    svc = OrderService(conn)
    s1, o1 = svc.create_order(idempotency_key="k-001", sku="BOOK-3014", amount_cents=8900)
    s2, o2 = svc.create_order(idempotency_key="k-001", sku="BOOK-3014", amount_cents=8900)
    assert s1 == s2 == 201 and o1 == o2
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1

    try:
        svc.create_order(idempotency_key="k-001", sku="BOOK-3014", amount_cents=9900)
    except ValueError as err:
        print("同一事务幂等防重与参数篡改拦截验证通过:", err)
    else:
        raise AssertionError("预期应拒绝参数不一致的重用幂等键")
    ```

### 练习 2：并发异步协程下验证 `contextvars` 日志上下文隔离

在异步 Web 服务中，多个并发请求交替在同一个事件循环线程里运行。如果把 `request_id` 错存在全局变量或 `threading.local()` 里，并发协程就会互相覆盖导致日志彻底串号！请用标准库 `asyncio` + `contextvars.ContextVar` 编写一个并发验证程序，同时启动 5 个模拟请求协程，每个协程设置自己的 `request_id` 并在 `await asyncio.sleep(...)` 交出控制权后记录日志，断言每条日志携带的 `request_id` 与发起协程 100% 一致，绝不串号。

??? success "点击查看答案与解析"
    **核心思路**：`asyncio.create_task()` 会自动拷贝当前 `contextvars.Context`，每个 Task 拥有相互隔离的上下文副本；无论 `await` 切换多少次，读取 `request_id_var.get()` 始终精确返回当前请求所属的 ID。

    ```python
    import asyncio
    import contextvars

    request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


    async def db_query_step(step_name: str, delay: float) -> tuple[str, str]:
        await asyncio.sleep(delay)
        return step_name, request_id_var.get()


    async def handle_request(rid: str, delay: float) -> list[tuple[str, str]]:
        token = request_id_var.set(rid)
        try:
            r1 = await db_query_step("auth", delay)
            r2 = await db_query_step("query_orders", delay / 2)
            return [r1, r2]
        finally:
            request_id_var.reset(token)


    async def main() -> None:
        # 5 个请求以不同耗时交错挂起和恢复，考验上下文隔离性
        tasks = [
            asyncio.create_task(handle_request(f"req_{i}", delay=(5 - i) * 0.01))
            for i in range(5)
        ]
        results = await asyncio.gather(*tasks)
        for i, trace in enumerate(results):
            expected_rid = f"req_{i}"
            assert all(recorded_rid == expected_rid for _, recorded_rid in trace), f"串号: {trace}"
        print("5 路并发协程 contextvars 追踪 ID 零串号验证通过！")


    asyncio.run(main())
    ```

### 练习 3：设计并验证分离式的 `/healthz` 与 `/readyz` 探针逻辑（含优雅停机排水态）

请编写一段 FastAPI 探针路由模块（包含全局状态 `AppReadinessState`：`shutting_down: bool` 与 `check_db()` 探测回调），要求：

1. `GET /healthz` 始终快速返回 `200 {"status": "alive"}`，不受数据库短暂抖动影响；
2. `GET /readyz` 在 `shutting_down=True` 或 `check_db()` 返回 `False` 时返回 `503 Service Unavailable`，并在响应体中指明具体原因（`"draining"` 或 `"database_unavailable"`）；仅当两者均健康时返回 `200 {"status": "ready"}`。

??? success "点击查看答案与解析"
    **核心思路**：将就绪判定条件拆分为“进程是否正在优雅下线（Draining）”与“关键依赖连通性”两项，且为数据库探活设置严格短超时（如 1 秒），保证探针本身绝不会长时间挂死。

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
        # 存活探针绝不检查外部依赖，防止数据库抖动引发集群级联重启
        return {"status": "alive"}


    @app.get("/readyz")
    async def readiness() -> JSONResponse:
        code, payload = await probe.evaluate()
        return JSONResponse(status_code=code, content=payload)
    ```
