# SQLite、事务与本地缓存

本文介绍 Python 标准库 `sqlite3` 的查询与参数绑定、事务边界与 Python 3.12+ `autocommit` 控制、WAL 并发调优，以及 `dbm` / `shelve` 轻量持久化和进程内缓存（`lru_cache` 陷阱、`TTLLRUCache`、`Singleflight` 与缓存异常防护）。示例基于 Python 3.14（适用 Python 3.12+，并标注 Python 3.13 起 `dbm.sqlite3` 变更）。

## 数据库连接、查询与参数绑定 { #python-db-api-20pep-249-sqlite3 }

### PEP 249 与 `sqlite3` 模块定位

Python 通过 **PEP 249（Python Database API Specification v2.0）** 统一了关系型数据库驱动接口，约定相同的 `connect()` 入口、`Connection` / `Cursor` 对象、`commit()` / `rollback()` 事务方法以及异常继承树（`Error` → `DatabaseError` → `IntegrityError` / `OperationalError` / `ProgrammingError`）。

标准库 `sqlite3` 直接链接了嵌入式 SQLite C 引擎，无需启动独立数据库服务进程：

- 传入文件路径（如 `"app.db"`）读写本地单文件数据库；
- 传入 `":memory:"` 创建纯内存临时库，常用于单元测试与临时计算；
- 传入 `"file:data.db?mode=ro"` 并指定 `uri=True` 可以严格只读模式打开数据库文件。

### 使用 `sqlite3.Row` 读取结果行

默认情况下，`fetchone()` / `fetchall()` 返回纯位置元组。一旦 `SELECT` 列顺序调整，依赖下标 `row[1]` 的代码就会悄悄读错字段。打开连接后，通常应将 `conn.row_factory` 设为 `sqlite3.Row`：

- 支持按列名读取（`row["email"]`、`row.keys()`、`dict(row)`）；
- 保留序列协议，兼容下标访问与元组解包，且比每行构造完整 `dict` 更省内存。

读取结果时，`fetchone()` 在没有更多行时返回 `None`；结果集较大时直接遍历游标（`for row in cur:`）可避免一次性把所有行加载进内存；需要稳定顺序时必须在 SQL 中显式写 `ORDER BY`。

```python
import contextlib
import sqlite3

with contextlib.closing(sqlite3.connect(":memory:")) as conn:
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, email TEXT UNIQUE, active INTEGER)")
    conn.execute("INSERT INTO accounts (email, active) VALUES (?, ?)", ("alice@example.com", 1))

    row = conn.execute("SELECT id, email, active FROM accounts WHERE id = ?", (1,)).fetchone()
    print("列名:", row.keys())
    print("按名访问:", row["email"], "转字典:", dict(row))
    uid, email, active = row
    print("解包:", uid, email, active)
```

输出：

```text
列名: ['id', 'email', 'active']
按名访问: alice@example.com 转字典: {'id': 1, 'email': 'alice@example.com', 'active': 1}
解包: 1 alice@example.com 1
```

### 参数化查询与动态标识符白名单

外部输入不能用 f-string、`%` 或 `.format()` 拼进 SQL 语句，否则攻击者可通过引号和注释字符改变语法结构（SQL 注入）。使用参数化查询时，底层 SQL 编译（`sqlite3_prepare_v2`）与参数绑定（`sqlite3_bind_*`）分阶段执行，输入值始终作为纯数据字面量处理。

`sqlite3` 支持两种占位符风格：

| 占位符风格 | 语法 | 传参类型 | 适用场景与注意点 |
| :--- | :--- | :--- | :--- |
| 位置占位符（`qmark`） | `?` | `tuple` 或 `list` | 参数较少的简单语句；单元素元组必须保留末尾逗号 `(user_id,)`，漏写会报错或把字符串拆成单字符 |
| 命名占位符（`named`） | `:key_name` | `dict` | 字段较多或同一参数在 SQL 中重复出现时可读性更高 |

```python
import contextlib
import sqlite3

with contextlib.closing(sqlite3.connect(":memory:")) as conn:
    conn.execute("CREATE TABLE articles (id INTEGER PRIMARY KEY, title TEXT, tag TEXT)")
    untrusted_title = "Python 指南'); DROP TABLE articles; --"

    # 位置占位符 ?
    conn.execute("INSERT INTO articles (title, tag) VALUES (?, ?)", (untrusted_title, "security"))

    # 命名占位符 :key
    rows = conn.execute(
        "SELECT id, title FROM articles WHERE title LIKE :kw OR tag = :exact_tag",
        {"kw": "%DROP TABLE%", "exact_tag": "security"},
    ).fetchall()
    print("查到记录数:", len(rows), "原文:", rows[0][1])
```

输出：

```text
查到记录数: 1 原文: Python 指南'); DROP TABLE articles; --
```

> 参数绑定只能替换数据值，无法替换表名、列名或 `ASC` / `DESC`。需要动态指定排序列或表名时，必须先用 `frozenset` 白名单（如 `ALLOWED_SORT_COLS = frozenset({"created_at", "price", "id"})`）严格校验输入，通过后再拼入固定标识符。

### 批量写入、`lastrowid` 与 `RETURNING`

写入大量数据时，将 `conn.executemany(sql, iterable)` 放入单个事务中可以复用预编译语句并避免逐条刷盘；`executemany()` 直接接受生成器，流式写入大量记录也不会占满内存。获取自增主键既可以读取游标的 `.lastrowid`，也可以利用 SQLite 3.35+ 原生支持的 `RETURNING` 子句在单次执行中返回生成的列值：

```python
import contextlib
import sqlite3

with contextlib.closing(sqlite3.connect(":memory:")) as conn:
    conn.execute("CREATE TABLE logs (id INTEGER PRIMARY KEY AUTOINCREMENT, level TEXT, msg TEXT)")

    cur = conn.execute("INSERT INTO logs (level, msg) VALUES (?, ?)", ("INFO", "booted"))
    first_id = cur.lastrowid

    returned_id = conn.execute(
        "INSERT INTO logs (level, msg) VALUES (?, ?) RETURNING id",
        ("WARN", "high_latency"),
    ).fetchone()[0]

    batch_gen = (("INFO", f"event-{i}") for i in range(1000))
    with conn:
        conn.executemany("INSERT INTO logs (level, msg) VALUES (?, ?)", batch_gen)

    total = conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0]
    print(f"first_id={first_id}, returned_id={returned_id}, total={total}")
```

输出：

```text
first_id=1, returned_id=2, total=1002
```

## 事务边界、连接关闭与 WAL 并发调优 { #acid-wal }

### 原子事务与 `with conn:` 不关闭连接

把一次库存调拨拆成两条 `UPDATE` 语句时，如果第二条触发约束失败，第一条必须一起撤销。事务把多条操作组合成一个原子提交单位：

```python
from contextlib import closing
import sqlite3

with closing(sqlite3.connect(":memory:", autocommit=False)) as db:
    with db:
        db.execute("CREATE TABLE stock (id INTEGER PRIMARY KEY, n INTEGER CHECK(n >= 0))")
        db.executemany("INSERT INTO stock VALUES (?, ?)", [(1, 2), (2, 5)])

    try:
        with db:
            db.execute("UPDATE stock SET n = n + ? WHERE id = ?", (3, 2))
            db.execute("UPDATE stock SET n = n - ? WHERE id = ?", (3, 1))
    except sqlite3.IntegrityError:
        print("库存不足，事务已回滚")

    print("当前库存:", db.execute("SELECT * FROM stock ORDER BY id").fetchall())
```

输出：

```text
库存不足，事务已回滚
当前库存: [(1, 2), (2, 5)]
```

第二条更新会把 `id=1` 的库存扣成负数，触发 `CHECK(n >= 0)` 约束。异常离开内层 `with db:` 时触发回滚，两条更新全部撤销。

使用 `sqlite3.Connection` 时需要特别区分**事务上下文**与**连接生命周期**：与 `open()` 或 `socket` 不同，`with conn:` **不会关闭数据库连接**，它只负责在块正常结束时调用 `conn.commit()`、在块内抛出异常时调用 `conn.rollback()`（因为同一连接往往需要依次执行多个事务）：

```python
import sqlite3

with sqlite3.connect(":memory:") as conn:
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (42)")

# 退出 with 块后连接仍然打开，可以继续执行查询
print("退出 with 后仍可读:", conn.execute("SELECT x FROM t").fetchone()[0])
conn.close()  # 必须显式 close() 或用 contextlib.closing() 释放资源
```

输出：

```text
退出 with 后仍可读: 42
```

忘记关闭连接会在长运行进程中泄漏文件描述符，在 Windows 上还会锁住 `.db` / `.db-wal` 文件并触发 `ResourceWarning: unclosed database`。标准写法是外层用 `contextlib.closing()` 管关闭，内层用 `with conn:` 管单次事务边界：

```python
import contextlib
import sqlite3

with contextlib.closing(sqlite3.connect(":memory:", autocommit=False)) as conn, conn:
    conn.execute("CREATE TABLE wallet (user TEXT PRIMARY KEY, balance INTEGER CHECK (balance >= 0))")
    conn.execute("INSERT INTO wallet VALUES ('alice', 100)")
```

### Python 3.12+ `autocommit` 与旧式 `isolation_level`

早期 `sqlite3` 通过 `isolation_level=""` 嗅探 SQL 字符串来决定是否自动发送 `BEGIN`：仅遇到 DML（`INSERT` / `UPDATE` / `DELETE`）时隐式开启事务，遇到 `SELECT` 或 `CREATE TABLE` 等 DDL 时却不开启事务，语义晦涩且不符合 PEP 249。

自 **Python 3.12** 起，`sqlite3.connect()` 新增了 `autocommit` 参数（官方文档推荐新代码显式配置，未来版本计划逐步淘汰旧式 `isolation_level`）：

| `autocommit` 取值 | 事务行为语义 | 适用场景 |
| :--- | :--- | :--- |
| `False`（推荐） | 遵循 PEP 249：始终处于显式事务下（含 `SELECT` 快照读与可回滚 DDL），由 `commit()` / `rollback()` 或 `with conn:` 界定提交与回滚 | 绝大多数业务读写代码，行为最可预测 |
| `True` | 自动提交模式：未手动 `BEGIN` 时，每条 SQL 执行完立即提交 | 执行不能在事务内运行的管理语句（如 `PRAGMA journal_mode = WAL`、`VACUUM`） |
| `sqlite3.LEGACY_TRANSACTION_CONTROL` | 沿用 Python 3.11 及之前的 `isolation_level` 嗅探行为（当前默认值） | 兼容未迁移的旧代码 |

在 Python 3.12–3.14 中直接调用 `sqlite3.connect(path, autocommit=False)` 会立即开启隐式事务（`conn.in_transaction` 为 `True`），此时执行 `PRAGMA journal_mode = WAL;` 会直接抛出 `sqlite3.OperationalError: cannot change into wal mode from within a transaction`。稳健的初始化顺序是：先以 `autocommit=True` 打开连接并执行所有初始化 `PRAGMA`，再将 `conn.autocommit` 设为 `False` 切入显式事务模式。

### 四个关键 `PRAGMA` 调优配置

SQLite 的默认配置偏保守：写锁会阻塞并发读，且外键约束默认不检查。每次建立生产连接时，通常应统一配置以下四条 `PRAGMA`：

| `PRAGMA` 指令 | 默认行为问题 | 配置后的效果与注意点 |
| :--- | :--- | :--- |
| `PRAGMA journal_mode = WAL;` | 默认 `DELETE` 模式下，写阻塞所有读、读也阻塞写 | 启用预写式日志（Write-Ahead Logging）：修改顺序写入 `.db-wal`，**读写互不阻塞**；注意 WAL 依赖本地共享内存 `.db-shm`，不适合 NFS / SMB 等网络文件系统，且同一时刻仍只允许单个写事务 |
| `PRAGMA synchronous = NORMAL;` | 默认 `FULL` 每次提交都做多次 `fsync`，吞吐受限 | 配合 WAL 仍能保证系统崩溃不损坏数据库文件（仅极端断电瞬间可能丢失最后一次未刷盘提交），写入吞吐显著提高 |
| `PRAGMA foreign_keys = ON;` | 默认解析 `REFERENCES` 语法但运行时静默忽略外键检查 | 启用外键引用完整性与级联动作；该设置是**连接级**的，每条新连接都必须执行 |
| `PRAGMA busy_timeout = 5000;` | 遇到并发写锁竞争时立刻抛出 `database is locked` | 遇到锁竞争时由引擎自动退避等待最多 5000 ms；配合保持写事务简短，可平滑处理绝大多数并发写冲突 |

下面是集成了初始化顺序、四条 `PRAGMA`、`sqlite3.Row` 与 PEP 249 事务模式的连接工厂函数：

```python
import contextlib
from pathlib import Path
import sqlite3
import tempfile


def open_production_sqlite(db_path: Path | str) -> sqlite3.Connection:
    """创建开启 WAL、外键约束、锁等待与显式事务的 SQLite 连接。"""
    # 1. 先用 autocommit=True 执行非事务级初始化 PRAGMA
    conn = sqlite3.connect(db_path, autocommit=True)
    conn.row_factory = sqlite3.Row

    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")

    # 2. 切入 PEP 249 显式事务模式
    conn.autocommit = False
    return conn


with tempfile.TemporaryDirectory() as tmp_dir:
    db_file = Path(tmp_dir) / "store.db"
    with contextlib.closing(open_production_sqlite(db_file)) as conn:
        with conn:
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
            conn.execute(
                "CREATE TABLE orders ("
                "  id INTEGER PRIMARY KEY,"
                "  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT"
                ")"
            )
            conn.execute("INSERT INTO users (id, name) VALUES (1, 'Alice')")

        try:
            with conn:
                conn.execute("INSERT INTO orders (user_id) VALUES (?)", (999,))
        except sqlite3.IntegrityError as exc:
            print("外键约束拦截并回滚:", exc)
```

输出：

```text
外键约束拦截并回滚: FOREIGN KEY constraint failed
```

## 本地轻量持久化与进程内缓存陷阱

### 哪些结果值得缓存

适合缓存的数据通常同时满足三个条件：计算或 I/O 成本较高、在短时间内会被重复读取、允许有界陈旧。设计缓存时，缓存键必须完整包含所有影响结果的输入参数；当底层数据更新时，应当先完成数据库事务提交，再执行缓存失效或刷新，避免事务回滚后缓存中留下脏值。

### `dbm` 与 `shelve` 的定位和安全边界

如果只需在单进程 CLI 工具中保存少量本地键值状态、不想编写 SQL，标准库提供了两个类字典持久化模块：

1. **`dbm`（`bytes -> bytes`）**：将本地文件映射为字节键值字典。自 **Python 3.13** 起，标准库新增了 `dbm.sqlite3` 并设为跨平台默认后端，解决了以往不同系统上 `ndbm` / `gdbm` / `dumbdbm` 文件格式不互通的问题。
2. **`shelve`（`str -> Any`）**：在 `dbm` 之上叠加 `pickle` 序列化，允许直接按字符串键存取任意可 `pickle` 的 Python 对象。

使用 `shelve` 时，默认 `writeback=False`，原地修改取出的可变对象（如列表、字典）不会自动写回磁盘，必须修改后重新赋值：

```python
from pathlib import Path
import shelve
import tempfile

with tempfile.TemporaryDirectory() as tmp_dir:
    shelf_path = str(Path(tmp_dir) / "cli_state")

    with shelve.open(shelf_path, flag="c") as state:
        state["last_sync"] = {"cursor": 4096, "tags": ["py314", "sqlite"]}

        # writeback=False 时，修改嵌套对象后必须重新赋值回 state
        record = state["last_sync"]
        record["cursor"] = 8192
        state["last_sync"] = record

    with shelve.open(shelf_path, flag="r") as state:
        print("持久化的游标:", state["last_sync"])
```

输出：

```text
持久化的游标: {'cursor': 8192, 'tags': ['py314', 'sqlite']}
```

> `shelve` 底层无条件调用 `pickle.loads()`，打开来源不可信的文件存在任意代码执行（RCE）风险；同时 `dbm` 与 `shelve` 均缺少 TTL 过期机制和良好的多进程并发能力。需要跨进程安全缓存或过期清理时，应改用 SQLite WAL 表加 JSON 序列化。

### `functools.lru_cache` 在长生命周期服务中的两个问题

`@functools.lru_cache(maxsize=128)` 适合纯函数记忆化和短生命周期脚本，但在长期运行的服务进程中直接使用常遇到两类问题：

1. **没有过期时间（TTL）**：`lru_cache` 仅按条目数淘汰。如果总键数小于 `maxsize`（例如只有 50 个租户配置而 `maxsize=128`），底层数据变更后旧结果会一直滞留到进程重启。
2. **直接装饰实例方法会强引用 `self`，导致内存泄漏**：`@lru_cache` 挂在类属性上，实例调用 `worker.parse(2)` 时会将 `(worker, 2)` 存入类级字典并持有 `worker` 的强引用。即使外部已经 `del worker`，只要缓存未淘汰或未清空，垃圾回收器也无法释放该实例。

用 `weakref` 可以直接观察到这一现象：

```python
from functools import lru_cache
import gc
import weakref


class LeakyWorker:
    def __init__(self, size_kb: int) -> None:
        self.buffer = bytearray(size_kb * 1024)

    @lru_cache(maxsize=128)  # 缓存键会强引用 self
    def parse(self, factor: int) -> int:
        return len(self.buffer) * factor


worker = LeakyWorker(64)
observer = weakref.ref(worker)

_ = worker.parse(2)
del worker
gc.collect()
print("清空缓存前仍存活:", observer() is not None)

LeakyWorker.parse.cache_clear()
gc.collect()
print("清空缓存后已回收:", observer() is None)
```

输出：

```text
清空缓存前仍存活: True
清空缓存后已回收: True
```

如果只是缓存无参数的实例属性且希望随实例一同回收，应使用 `@functools.cached_property`；需要带容量上限、TTL 和并发安全的通用缓存，则应使用独立的缓存容器。

## 容量上限、TTL 过期与高并发防护

### 实现线程安全的 `TTLLRUCache`

一个适用于多线程服务的进程内缓存通常需要四项机制：

1. **`O(1)` LRU 容量淘汰**：基于 `collections.OrderedDict` 的 `move_to_end(key)` 与 `popitem(last=False)`，读写命中时将热点键移至队尾，超容时弹出队首最久未用项。
2. **基于 `time.monotonic()` 的 TTL 判定**：使用 [单调时钟](03-datetime-and-timezone.md) 避免 NTP 系统时钟跳变或回拨导致缓存提前失效或长期不失效。
3. **惰性淘汰与主动清理结合**：`get()` 命中已过期条目时立即删除；`set()` 触发容量上限前先主动清理已过期项，避免过期尸体挤占有效热数据的槽位，同时暴露 `purge_expired()` 供定期维护。
4. **`threading.RLock` 保护**：防止多线程及 Python 3.13 / 3.14 自由线程（Free-Threading）构建中并发修改 `OrderedDict` 引发竞态异常。

下面使用 Python 3.12+ 原生泛型语法（PEP 695）实现零依赖的 `TTLLRUCache`：

```python
from collections import OrderedDict
from dataclasses import dataclass
import threading
import time


@dataclass(slots=True, frozen=True)
class CacheStats:
    hits: int
    misses: int
    currsize: int
    maxsize: int


class TTLLRUCache[K, V]:
    """线程安全、支持 LRU 淘汰与单调时钟 TTL 过期的内存缓存。"""

    def __init__(self, maxsize: int = 1024, default_ttl: float = 60.0) -> None:
        if maxsize <= 0:
            raise ValueError("maxsize 必须大于 0")
        if default_ttl <= 0:
            raise ValueError("default_ttl 必须大于 0")
        self._maxsize = maxsize
        self._default_ttl = default_ttl
        self._store: OrderedDict[K, tuple[V, float]] = OrderedDict()
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0

    def get(self, key: K, default: V | None = None) -> V | None:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self._misses += 1
                return default

            value, expires_at = entry
            if now >= expires_at:
                del self._store[key]
                self._misses += 1
                return default

            self._store.move_to_end(key, last=True)
            self._hits += 1
            return value

    def set(self, key: K, value: V, *, ttl: float | None = None) -> None:
        effective_ttl = self._default_ttl if ttl is None else ttl
        if effective_ttl <= 0:
            self.delete(key)
            return

        now = time.monotonic()
        expires_at = now + effective_ttl

        with self._lock:
            if key in self._store:
                self._store[key] = (value, expires_at)
                self._store.move_to_end(key, last=True)
                return

            if len(self._store) >= self._maxsize:
                self._purge_expired_unlocked(now)
            while len(self._store) >= self._maxsize:
                self._store.popitem(last=False)

            self._store[key] = (value, expires_at)

    def delete(self, key: K) -> bool:
        with self._lock:
            return self._store.pop(key, None) is not None

    def purge_expired(self) -> int:
        with self._lock:
            return self._purge_expired_unlocked(time.monotonic())

    def _purge_expired_unlocked(self, now: float) -> int:
        expired_keys = [k for k, (_, exp) in self._store.items() if now >= exp]
        for k in expired_keys:
            del self._store[k]
        return len(expired_keys)

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                currsize=len(self._store),
                maxsize=self._maxsize,
            )


cache = TTLLRUCache[str, int](maxsize=2, default_ttl=10.0)
cache.set("a", 1)
cache.set("b", 2)
_ = cache.get("a")          # "a" 变为最近使用，"b" 成为最久未用
cache.set("c", 3)           # 达到上限，淘汰 "b"
print("淘汰后读取 a/b/c:", cache.get("a"), cache.get("b"), cache.get("c"))

cache.set("temp", 99, ttl=0.03)
time.sleep(0.05)
print("过期后读取 temp:", cache.get("temp"))
print("统计快照:", cache.stats())
```

输出：

```text
淘汰后读取 a/b/c: 1 None 3
过期后读取 temp: None
统计快照: CacheStats(hits=3, misses=2, currsize=1, maxsize=2)
```

### 缓存穿透、击穿与雪崩的防御模式

缓存层与慢速数据源配合时，并发流量可能引发三类经典故障：

| 异常类型 | 触发场景 | 后果 | 防御手段 |
| :--- | :--- | :--- | :--- |
| 缓存穿透（Cache Penetration） | 高频请求缓存和数据库中都不存在的键（如非法 ID） | 查库返回 `None` 未写缓存，所有请求直击数据库 | 参数合法性校验 / 布隆过滤器；**负缓存**：用私有哨兵 `_NEGATIVE_SENTINEL = object()` 为空结果写入较短 TTL（如 5~10 秒） |
| 缓存击穿（Cache Stampede / Breakdown） | 单个高频热点键在 TTL 到期瞬间遭遇大量并发未命中 | 数百线程同时发出相同的重型查询压垮数据源 | **Singleflight（并发回源合并）**：同一键同一时刻只放行 1 个线程回源，其余线程等待并共享结果 |
| 缓存雪崩（Cache Avalanche） | 启动预热时大量键设置了完全相同的 TTL | 到期时刻大批缓存集体失效，回源流量瞬间激增 | **TTL 随机抖动（TTL Jitter）**：写入时设为 `ttl * random.uniform(0.85, 1.15)`，打散失效时间点 |

### `Singleflight` 并发回源合并实战

Singleflight 的全局互斥锁仅在查询或登记进行中调用字典的瞬间短暂持有，不同键之间的回源互不阻塞；针对同一个键同时到达的线程中，只有首位 Leader 执行慢速 `loader()`，其余 Follower 挂在同一 `threading.Event` 上等待结果或异常：

```python
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import random
import threading
import time
from typing import Any

# 区分“缓存未命中”与“数据库确实返回 None（负缓存）”
_NEGATIVE_SENTINEL: Any = object()


@dataclass
class _InFlightCall:
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: BaseException | None = None


class Singleflight:
    """线程安全的同 Key 并发回源合并器。"""

    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._calls: dict[Any, _InFlightCall] = {}

    def do(self, key: Any, fn: Callable[[], Any]) -> Any:
        with self._mu:
            existing = self._calls.get(key)
            if existing is not None:
                is_leader = False
                call = existing
            else:
                is_leader = True
                call = _InFlightCall()
                self._calls[key] = call

        if not is_leader:
            call.done.wait()
            if call.error is not None:
                raise call.error
            return call.result

        # 在锁外执行慢速 I/O，不阻塞其他键的并发回源
        try:
            call.result = fn()
            return call.result
        except BaseException as exc:
            call.error = exc
            raise
        finally:
            with self._mu:
                self._calls.pop(key, None)
                call.done.set()


def get_with_full_protection(
    cache: TTLLRUCache[str, Any],
    flight: Singleflight,
    key: str,
    loader: Callable[[], Any],
    *,
    base_ttl: float = 60.0,
    negative_ttl: float = 5.0,
) -> Any:
    """结合负缓存哨兵、Singleflight 与 TTL 抖动的标准读取流程。"""
    cached = cache.get(key)
    if cached is not None:
        return None if cached is _NEGATIVE_SENTINEL else cached

    def load_and_populate() -> Any:
        # 双重检查：避免前一批刚回填后重复查询
        second_check = cache.get(key)
        if second_check is not None:
            return None if second_check is _NEGATIVE_SENTINEL else second_check

        fresh_val = loader()
        if fresh_val is None:
            cache.set(key, _NEGATIVE_SENTINEL, ttl=negative_ttl)
        else:
            cache.set(key, fresh_val, ttl=base_ttl * random.uniform(0.85, 1.15))
        return fresh_val

    return flight.do(key, load_and_populate)


shared_cache = TTLLRUCache[str, Any](maxsize=256)
shared_flight = Singleflight()
db_query_count = 0
count_lock = threading.Lock()


def heavy_db_query(item_id: str) -> dict[str, str] | None:
    global db_query_count
    with count_lock:
        db_query_count += 1
    time.sleep(0.05)  # 模拟 50ms 慢查询
    if item_id == "missing_id":
        return None
    return {"id": item_id, "title": "Hot Banner"}


with ThreadPoolExecutor(max_workers=40) as pool:
    futures = [
        pool.submit(
            get_with_full_protection,
            shared_cache,
            shared_flight,
            "hot_banner",
            lambda: heavy_db_query("hot_banner"),
        )
        for _ in range(40)
    ]
    hot_results = [f.result() for f in futures]

missing_results = [
    get_with_full_protection(
        shared_cache,
        shared_flight,
        "missing_id",
        lambda: heavy_db_query("missing_id"),
    )
    for _ in range(10)
]

print("40 并发热点结果一致:", len(set(r["title"] for r in hot_results)) == 1)
print("10 次空键均返回 None:", all(r is None for r in missing_results))
print("50 次请求实际回源次数:", db_query_count)
```

输出：

```text
40 并发热点结果一致: True
10 次空键均返回 None: True
50 次请求实际回源次数: 2
```

## 习题

??? question "习题 1：基于 SQLite 严格事务与约束实现原子积分转账账本"

    基于 `autocommit=False`、`PRAGMA foreign_keys = ON` 与 `contextlib.closing` 实现转账函数 `transfer_points(conn, from_uid, to_uid, amount)`：

    1. 账户表 `wallets(uid TEXT PRIMARY KEY, balance INTEGER NOT NULL CHECK (balance >= 0))` 与流水表 `ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, from_uid TEXT NOT NULL REFERENCES wallets(uid), to_uid TEXT NOT NULL REFERENCES wallets(uid), amount INTEGER NOT NULL CHECK (amount > 0))`。
    2. 在同一事务中完成扣减转出方余额、增加转入方余额并写入流水，检查 `cur.rowcount == 1` 防止不存在账户的更新静默影响 0 行。
    3. 验证余额不足（`CHECK` 失败）和转入账户不存在时，账户余额与流水表均完整回滚。

    ??? note "参考解答"

        将三条写操作放入同一个 `with conn:` 事务块中；任何约束失败或 `LookupError` 都会自动触发回滚：

        ```python
        import contextlib
        import sqlite3


        def create_ledger_db() -> sqlite3.Connection:
            conn = sqlite3.connect(":memory:", autocommit=True)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.autocommit = False
            with conn:
                conn.execute(
                    "CREATE TABLE wallets ("
                    "  uid TEXT PRIMARY KEY,"
                    "  balance INTEGER NOT NULL CHECK (balance >= 0)"
                    ")"
                )
                conn.execute(
                    "CREATE TABLE ledger ("
                    "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    "  from_uid TEXT NOT NULL REFERENCES wallets(uid),"
                    "  to_uid TEXT NOT NULL REFERENCES wallets(uid),"
                    "  amount INTEGER NOT NULL CHECK (amount > 0)"
                    ")"
                )
            return conn


        def transfer_points(
            conn: sqlite3.Connection, from_uid: str, to_uid: str, amount: int
        ) -> int:
            if amount <= 0:
                raise ValueError("转账积分必须为正整数")
            with conn:
                c1 = conn.execute(
                    "UPDATE wallets SET balance = balance - :amt WHERE uid = :uid",
                    {"amt": amount, "uid": from_uid},
                )
                if c1.rowcount != 1:
                    raise LookupError(f"转出账户不存在: {from_uid}")

                c2 = conn.execute(
                    "UPDATE wallets SET balance = balance + :amt WHERE uid = :uid",
                    {"amt": amount, "uid": to_uid},
                )
                if c2.rowcount != 1:
                    raise LookupError(f"转入账户不存在: {to_uid}")

                c3 = conn.execute(
                    "INSERT INTO ledger (from_uid, to_uid, amount) VALUES (?, ?, ?)",
                    (from_uid, to_uid, amount),
                )
                return int(c3.lastrowid or 0)


        with contextlib.closing(create_ledger_db()) as db:
            with db:
                db.executemany(
                    "INSERT INTO wallets (uid, balance) VALUES (?, ?)",
                    [("u1", 100), ("u2", 50)],
                )

            tx_id = transfer_points(db, "u1", "u2", 40)

            for args in [("u1", "u2", 200), ("u1", "ghost", 10)]:
                try:
                    transfer_points(db, *args)
                except (sqlite3.IntegrityError, LookupError) as exc:
                    print("回滚异常:", type(exc).__name__, exc)

            balances = dict(db.execute("SELECT uid, balance FROM wallets ORDER BY uid").fetchall())
            ledger_cnt = db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
            print(f"成功流水 ID={tx_id}, 最终余额={balances}, 流水条数={ledger_cnt}")
        ```

        输出：

        ```text
        回滚异常: IntegrityError CHECK constraint failed: balance >= 0
        回滚异常: LookupError 转入账户不存在: ghost
        成功流水 ID=1, 最终余额={'u1': 60, 'u2': 90}, 流水条数=1
        ```

??? question "习题 2：基于 SQLite WAL 实现持久化磁盘 TTL 缓存 `SQLiteDiskCache`"

    编写支持上下文管理的持久化缓存类 `SQLiteDiskCache`（采用 JSON 序列化而非 `pickle`）：

    1. 建表 `cache_entries(key TEXT PRIMARY KEY, value_json TEXT NOT NULL, expires_at REAL NOT NULL)`，并为 `expires_at` 创建二级索引加速清理。
    2. `set(key, value, ttl)` 使用 `INSERT ... ON CONFLICT(key) DO UPDATE` 原子写入或刷新；由于需跨进程重启保留过期时间，落盘时间戳使用 `time.time() + ttl`。
    3. `get(key, default=None)` 在键缺失或过期时删除旧记录并返回 `default`，否则反序列化 JSON 返回；`__exit__` 负责关闭底层连接。

    ??? note "参考解答"

        跨进程重启时不能使用单调时钟，因此采用 `time.time() + ttl`；借助 `ON CONFLICT(key) DO UPDATE` 单语句原子更新并用索引支持 `purge_expired()` 批量删除：

        ```python
        import json
        from pathlib import Path
        import sqlite3
        import tempfile
        import time
        from typing import Any


        class SQLiteDiskCache:
            def __init__(self, db_path: Path | str) -> None:
                self._conn = sqlite3.connect(db_path, autocommit=True)
                self._conn.execute("PRAGMA journal_mode = WAL;")
                self._conn.execute("PRAGMA synchronous = NORMAL;")
                self._conn.execute("PRAGMA busy_timeout = 5000;")
                self._conn.autocommit = False

                with self._conn:
                    self._conn.execute(
                        "CREATE TABLE IF NOT EXISTS cache_entries ("
                        "  key TEXT PRIMARY KEY,"
                        "  value_json TEXT NOT NULL,"
                        "  expires_at REAL NOT NULL"
                        ")"
                    )
                    self._conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache_entries(expires_at)"
                    )

            def close(self) -> None:
                self._conn.close()

            def __enter__(self) -> "SQLiteDiskCache":
                return self

            def __exit__(self, *exc_info: object) -> None:
                self.close()

            def set(self, key: str, value: Any, ttl: float = 300.0) -> None:
                payload = json.dumps(value, ensure_ascii=False)
                expires_at = time.time() + ttl
                with self._conn:
                    self._conn.execute(
                        "INSERT INTO cache_entries (key, value_json, expires_at) "
                        "VALUES (:k, :v, :exp) "
                        "ON CONFLICT(key) DO UPDATE SET "
                        "  value_json = excluded.value_json, "
                        "  expires_at = excluded.expires_at",
                        {"k": key, "v": payload, "exp": expires_at},
                    )

            def get(self, key: str, default: Any = None) -> Any:
                now = time.time()
                row = self._conn.execute(
                    "SELECT value_json, expires_at FROM cache_entries WHERE key = ?",
                    (key,),
                ).fetchone()
                if row is None:
                    return default

                value_json, expires_at = row
                if now >= expires_at:
                    with self._conn:
                        self._conn.execute("DELETE FROM cache_entries WHERE key = ?", (key,))
                    return default
                return json.loads(value_json)

            def purge_expired(self) -> int:
                with self._conn:
                    cur = self._conn.execute(
                        "DELETE FROM cache_entries WHERE expires_at <= ?",
                        (time.time(),),
                    )
                    return cur.rowcount


        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "disk_cache.sqlite3"

            with SQLiteDiskCache(cache_file) as dc1:
                dc1.set("embedding:doc1", [0.12, -0.45, 0.88], ttl=60.0)
                dc1.set("ephemeral", {"tmp": True}, ttl=0.02)

            time.sleep(0.04)

            with SQLiteDiskCache(cache_file) as dc2:
                print("持久化项:", dc2.get("embedding:doc1"))
                print("过期项:", dc2.get("ephemeral"))
        ```

        输出：

        ```text
        持久化项: [0.12, -0.45, 0.88]
        过期项: None
        ```

??? question "习题 3：封装带防穿透与防击穿能力的 `@resilient_cached` 装饰器"

    将 `TTLLRUCache`、Singleflight、负缓存哨兵与 TTL 抖动组合成装饰器 `@resilient_cached(maxsize=256, ttl=30.0, negative_ttl=3.0)`：

    1. 以 `(args, tuple(sorted(kwargs.items())))` 作为可哈希缓存键；
    2. 原函数返回 `None` 时缓存负哨兵 `negative_ttl` 秒，返回非空值时缓存 `ttl * random.uniform(0.9, 1.1)` 秒；
    3. 原函数抛出异常时不写入缓存（允许后续调用重试），同时把该异常传递给同批次等待的并发调用者；
    4. 在包装函数上挂载 `.cache` 属性便于查看命中统计。

    ??? note "参考解答"

        在装饰器闭包中创建独立缓存与进行中请求表，Leader 抛出异常时写入 `slot.err` 并跳过 `cache.set()`，在 `finally` 中移除条目并唤醒所有同批 Follower：

        ```python
        from collections import OrderedDict
        from collections.abc import Callable
        from concurrent.futures import ThreadPoolExecutor
        from dataclasses import dataclass, field
        from functools import wraps
        import random
        import threading
        import time
        from typing import Any

        _MISSING_VAL: Any = object()


        @dataclass
        class _FlightSlot:
            done: threading.Event = field(default_factory=threading.Event)
            value: Any = None
            err: BaseException | None = None


        class _MiniTTLLRU:
            def __init__(self, maxsize: int) -> None:
                self._maxsize = maxsize
                self._data: OrderedDict[Any, tuple[Any, float]] = OrderedDict()
                self._lock = threading.RLock()
                self.hits = 0
                self.misses = 0

            def get(self, key: Any) -> Any:
                now = time.monotonic()
                with self._lock:
                    item = self._data.get(key)
                    if item is None:
                        self.misses += 1
                        return None
                    val, exp = item
                    if now >= exp:
                        del self._data[key]
                        self.misses += 1
                        return None
                    self._data.move_to_end(key)
                    self.hits += 1
                    return val

            def set(self, key: Any, val: Any, *, ttl: float) -> None:
                exp = time.monotonic() + ttl
                with self._lock:
                    self._data[key] = (val, exp)
                    self._data.move_to_end(key)
                    while len(self._data) > self._maxsize:
                        self._data.popitem(last=False)


        def resilient_cached(
            *, maxsize: int = 256, ttl: float = 30.0, negative_ttl: float = 3.0
        ):
            def decorator[R](func: Callable[..., R]) -> Callable[..., R]:
                cache = _MiniTTLLRU(maxsize=maxsize)
                flight_lock = threading.Lock()
                in_flight: dict[Any, _FlightSlot] = {}

                @wraps(func)
                def wrapper(*args: Any, **kwargs: Any) -> R:
                    cache_key = (args, tuple(sorted(kwargs.items())))
                    hit = cache.get(cache_key)
                    if hit is not None:
                        return None if hit is _MISSING_VAL else hit  # type: ignore[return-value]

                    with flight_lock:
                        slot = in_flight.get(cache_key)
                        if slot is None:
                            is_leader = True
                            slot = _FlightSlot()
                            in_flight[cache_key] = slot
                        else:
                            is_leader = False

                    if not is_leader:
                        slot.done.wait()
                        if slot.err is not None:
                            raise slot.err
                        return slot.value

                    try:
                        again = cache.get(cache_key)
                        if again is not None:
                            slot.value = None if again is _MISSING_VAL else again
                            return slot.value

                        val = func(*args, **kwargs)
                        if val is None:
                            cache.set(cache_key, _MISSING_VAL, ttl=negative_ttl)
                        else:
                            cache.set(cache_key, val, ttl=ttl * random.uniform(0.9, 1.1))
                        slot.value = val
                        return val
                    except BaseException as exc:
                        slot.err = exc
                        raise
                    finally:
                        with flight_lock:
                            in_flight.pop(cache_key, None)
                            slot.done.set()

                wrapper.cache = cache  # type: ignore[attr-defined]
                return wrapper

            return decorator


        invocations = 0
        inv_lock = threading.Lock()


        @resilient_cached(maxsize=64, ttl=10.0, negative_ttl=2.0)
        def fetch_user_profile(uid: int) -> dict[str, Any] | None:
            global invocations
            with inv_lock:
                invocations += 1
            time.sleep(0.03)
            if uid < 0:
                raise RuntimeError("invalid negative uid")
            if uid == 404:
                return None
            return {"uid": uid, "role": "admin"}


        with ThreadPoolExecutor(max_workers=20) as ex:
            hot = list(ex.map(fetch_user_profile, [1] * 20))
        missing = [fetch_user_profile(404) for _ in range(5)]
        for _ in range(2):
            try:
                fetch_user_profile(-1)
            except RuntimeError:
                pass

        c = fetch_user_profile.cache  # type: ignore[attr-defined]
        print(f"结果数={len(hot)}, 空键全None={all(x is None for x in missing)}, 底层调用={invocations}")
        print(f"统计: hits={c.hits}, misses={c.misses}")
        ```

        输出示例：

        ```text
        结果数=20, 空键全None=True, 底层调用=4
        统计: hits=4, misses=27
        ```

## 参考资料

- [Python 官方文档：`sqlite3` — SQLite 数据库 DB-API 2.0 接口](https://docs.python.org/3/library/sqlite3.html)
- [PEP 249 — Python Database API Specification v2.0](https://peps.python.org/pep-0249/)
- [SQLite 官方文档：Write-Ahead Logging（WAL）](https://www.sqlite.org/wal.html)
- [SQLite 官方文档：PRAGMA Statements](https://www.sqlite.org/pragma.html)
- [Python 官方文档：`dbm` — Unix 风格键值数据库接口](https://docs.python.org/3/library/dbm.html)
- [Python 官方文档：`functools` — 高阶函数与可调用对象工具](https://docs.python.org/3/library/functools.html)
