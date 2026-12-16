# 日志、指标与请求追踪

本文介绍 Python 标准库 `logging` 的层级架构与事件传播规则、常见配置陷阱与 `dictConfig` 集中配置、`contextvars` 关联的结构化 JSON 日志，以及日志、指标与链路追踪在可观测性中的协同方式。标准库示例基于 Python 3.14（兼容 Python 3.12+），生态扩展部分涉及第三方包 `structlog` 与 OpenTelemetry。

## 程序输出与运行记录 { #logging-print }

命令行程序产生的业务数据结果应写入标准输出（`stdout`），而运行期的进度、警告和故障诊断信息应写入标准错误（`stderr`）或独立日志文件。这样做可以保证 `my-cli | jq` 等管道下游只接收纯净的数据流，不被日志行破坏。

`print()` 面向交互式输出或标准输出数据流，`logging` 则面向诊断、审计与运维分发：

| 对比维度 | `print()` | 标准库 `logging` |
| :--- | :--- | :--- |
| 级别过滤 | 无级别概念，只能改代码或手工加开关 | 内置 `DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL` 五级，可按模块调整 |
| 多路分发 | 默认写入 `sys.stdout`，难以同时写文件与告警 | 单个记录器可挂载多个处理器，同时输出到终端、轮转文件、队列或远程服务 |
| 上下文元数据 | 只输出手工拼接的文本 | 自动附带时间戳、级别、记录器名、文件名、行号、进程/线程标识 |
| 管道隔离 | 混入 `stdout`，容易破坏管道消费者 | `StreamHandler` 默认写入 `sys.stderr`，不污染 `stdout` |
| 第三方库协同 | 无法屏蔽依赖库里的 `print()` | 全生态共享同一棵记录器树，主程序可按命名空间统一降噪或接管 |
| 性能与异常 | 无论是否需要都会先求值参数表达式 | 支持延迟格式化（未命中级别不拼接）与 `logger.exception()` 堆栈记录 |

## 记录器、处理器、过滤器与格式 { #logging }

Python 标准库 `logging` 由四类核心组件协作组成：

- **`Logger`（记录器）**：业务代码调用的入口，按点号分隔命名，形成树状层级结构。
- **`Handler`（处理器）**：决定日志记录发送到哪里（终端流、本地轮转文件、内存队列、网络等），拥有独立的级别和过滤器。
- **`Filter`（过滤器）**：可挂在 `Logger` 或 `Handler` 上，既可返回布尔值放行/拦截事件，也可向 `LogRecord` 注入额外属性。
- **`Formatter`（格式化器）**：挂载在 `Handler` 上，将 `LogRecord` 渲染为文本或 JSON 字符串。

当 `app.orders.payment` 模块调用 `logger.info("扣款成功")` 时，事件沿以下路径流转：

```mermaid
flowchart TD
    A["业务代码调用\nlogger.info('扣款成功')"] --> B{"Logger 有效级别\n是否允许该事件?"}
    B -- "否（直接丢弃）" --> Z1["跳过后续处理"]
    B -- "是" --> C["构造 LogRecord 对象"]
    C --> D{"Logger.Filter\n全部放行?"}
    D -- "任一返回 False" --> Z2["事件被拦截"]
    D -- "全部放行" --> E["遍历当前 Logger 的 Handlers"]
    E --> F{"Handler 级别与 Filter\n是否放行?"}
    F -- "是" --> G["Handler.Formatter 渲染输出"]
    F -- "否" --> H["跳过当前 Handler"]
    G --> I{"当前 Logger 的\npropagate == True?"}
    H --> I
    I -- "是（且存在父级）" --> J["向上传播至父 Logger\n直接触发父级 Handlers\n不再检查父级 Logger 级别"]
    I -- "否或已达 root" --> Z3["流转结束"]
```

> 子记录器向上传播（`propagate=True`）时，Python 会把已经生成的 `LogRecord` 直接交给父级及根记录器的 `Handler` 处理，而不会再次校验父级 `Logger` 自身的 `level`；只有父级 `Handler` 自身的 `level` 和 `Filter` 会参与过滤。

### `Logger` 层级树与有效级别

业务模块顶部获取记录器的常规写法是：

```python
import logging

logger = logging.getLogger(__name__)
```

借助点号 `.`，`logging` 自动构建一棵与 Python 包结构对应的树：`root` → `myapp` → `myapp.api` → `myapp.api.auth`。

记录器创建时默认级别为 `logging.NOTSET`（`0`）。调用 `logger.getEffectiveLevel()` 会沿父链向上查找第一个非 `NOTSET` 的祖先级别，直到根记录器 `root`（默认 `WARNING`）。因此应用只需在顶层给 `myapp` 设置 `INFO`，即可控制全项目，同时把嘈杂的第三方库子树（如 `httpx`、`urllib3`）单独调高到 `WARNING`。

### `Handler` 多路分发与非阻塞队列

标准库在 `logging` 和 `logging.handlers` 中提供了多种处理器：

| Handler 类 | 所在模块 | 适用场景 |
| :--- | :--- | :--- |
| `StreamHandler` | `logging` | 写入文本流（默认 `sys.stderr`），容器化部署由外部采集标准错误流时的首选 |
| `RotatingFileHandler` | `logging.handlers` | 按单文件大小上限（`maxBytes`）切分并保留最近 `backupCount` 份，防止写满磁盘 |
| `TimedRotatingFileHandler` | `logging.handlers` | 按时间周期（如 `when="midnight"`）切分归档，适合传统主机按日留存 |
| `QueueHandler` + `QueueListener` | `logging.handlers` | 业务线程/协程只做内存入队，后台专用线程执行磁盘或网络 I/O |
| `NullHandler` | `logging` | 空实现，供共享库/SDK 挂载，避免宿主未配置日志时触发兜底输出 |

在高并发 Web 服务或 `asyncio` 事件循环中，同步写盘或发送网络日志可能阻塞事件循环。使用标准库 `QueueHandler` 和 `QueueListener` 可以把慢 I/O 移出主线程：

```python
import logging
import logging.handlers
import queue
import tempfile
from pathlib import Path


def demo_async_queue_logging() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        log_file = Path(tmpdir) / "app.log"
        log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()

        # 下游实际执行磁盘 I/O 的处理器（在后台监听线程中运行）
        file_handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(
            logging.Formatter("%(levelname)-8s | %(name)s | %(message)s")
        )

        # respect_handler_level=True 保留各下游 Handler 各自的级别阈值
        listener = logging.handlers.QueueListener(
            log_queue,
            file_handler,
            respect_handler_level=True,
        )
        listener.start()

        logger = logging.getLogger("demo.async_queue")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        queue_handler = logging.handlers.QueueHandler(log_queue)
        logger.addHandler(queue_handler)

        try:
            for i in range(3):
                logger.info("处理订单 #%d 完成", i)
        finally:
            # stop() 会等待队列中剩余日志全部写入下游后再关闭后台线程
            listener.stop()
            logger.removeHandler(queue_handler)
            file_handler.close()

        lines = log_file.read_text(encoding="utf-8").splitlines()
        print("落盘行数:", len(lines))
        print("末行内容:", lines[-1])


demo_async_queue_logging()
```

输出：

```text
落盘行数: 3
末行内容: INFO     | demo.async_queue | 处理订单 #2 完成
```

多进程部署（例如 Gunicorn 或 Uvicorn 多 Worker）时要注意：`RotatingFileHandler` 和 `TimedRotatingFileHandler` 仅保证线程安全，**不是多进程安全的**。多个进程同时对同一个文件重命名轮转会导致句柄错乱和日志丢失。多进程环境应选择以下做法之一：

1. 容器场景中全部输出 JSON 到 `stderr`，由宿主机日志代理（Fluent Bit / Promtail / Vector）统一采集和轮转；
2. 按进程 PID 区分日志文件路径，或经由本地 Syslog / `SocketHandler` 汇总到单个收集进程；
3. 使用具备多进程文件锁的第三方轮转组件。

### `Filter` 与 `Formatter`

`logging.Filter` 的 `filter(self, record)` 返回 `True` 表示放行、`False` 表示丢弃（例如屏蔽高频 `/healthz` 健康检查日志），同时可以直接给 `record` 附加自定义属性（如 `record.trace_id`），供下游 `Formatter` 使用。

`logging.Formatter` 支持三种格式语法：默认的 `%` 风格（`"%(levelname)s %(message)s"`）、`str.format` 风格（`style="{"`）和模板风格（`style="$"`）。需要输出机器可读的 JSON 时，通常继承 `logging.Formatter` 并重写 `format(record)`。

## 常见日志陷阱与排查 { #logging_1 }

### 同一条日志重复输出

重复输出几乎都来自两个原因：一是既给子记录器挂载了处理器，又给祖先或 `root` 挂载了处理器，而子记录器默认 `propagate = True`；二是在函数或模块重复初始化时多次调用 `addHandler()`。

```python
import io
import logging

out = io.StringIO()
parent = logging.getLogger("report")
parent.propagate = False
child = logging.getLogger("report.import")

parent.addHandler(logging.StreamHandler(out))
local = logging.StreamHandler(out)
child.addHandler(local)

child.warning("第一批")       # 子级输出一次，向上传播到父级再输出一次
child.removeHandler(local)
child.warning("第二批")       # 仅由父级输出一次

print(out.getvalue().splitlines())
```

输出：

```text
['第一批', '第一批', '第二批']
```

避免重复和缺失的三条基本原则：

1. 业务子模块只调用 `logging.getLogger(__name__)`，不在业务模块内部私自 `addHandler()`。
2. 在应用入口通过 `dictConfig()` 集中配置输出端，让日志按树统一汇集到顶层命名空间或 `root`。
3. 仅在需要独立通道（例如安全审计日志只写 `audit.log`、不进入主终端）时，为该子树挂载专属处理器并显式设置 `propagate = False`。

如果日志缺失，按事件流转顺序依次核对三个位置：记录器的有效级别（`getEffectiveLevel()`）、处理器的 `level` 阈值，以及挂载在记录器或处理器上的 `Filter`。

### 提前拼接 f-string 失去延迟格式化

调用 `logger.debug(f"payload={obj}")` 时，Python 在进入 `logger.debug` 之前就已经求值了 f-string。即便当前级别是 `INFO`、该日志注定被丢弃，`obj.__str__()` 或昂贵的序列化函数依然会被执行。使用原生 `%` 参数传递则会在确定需要输出时才执行格式化：

```python
import io
import logging


class ExpensivePayload:
    def __init__(self) -> None:
        self.format_count = 0

    def __str__(self) -> str:
        self.format_count += 1
        return "<large-payload>"


stream = io.StringIO()
logger = logging.getLogger("demo.lazy")
logger.setLevel(logging.INFO)
logger.propagate = False
logger.addHandler(logging.StreamHandler(stream))

payload = ExpensivePayload()

logger.debug(f"收到数据: {payload}")   # 即使被过滤，仍提前求值
print("f-string 调用后计数:", payload.format_count)

logger.debug("收到数据: %s", payload)  # 延迟格式化，未命中级别不求值
print("延迟参数调用后计数:", payload.format_count)

logger.info("收到数据: %s", payload)   # 命中级别并真正渲染时才求值
print("INFO 输出后计数:", payload.format_count)
```

输出：

```text
f-string 调用后计数: 1
延迟参数调用后计数: 1
INFO 输出后计数: 2
```

在高频循环或 `DEBUG` 路径中建议坚持 `%` 延迟参数写法（可用 Ruff 的 `G004` 规则检查日志中的 f-string）；如果项目采用 `structlog`，直接传递关键字参数即可同时避免字符串拼接并保留字段类型。

### 捕获异常时丢失调用栈

在 `except` 块里只写 `logger.error("计算失败: %s", exc)` 会丢掉文件名、行号和完整调用栈。在异常处理中优先使用 `logger.exception(...)`（以 `ERROR` 级别记录并自动附加当前异常的 Traceback）；需要以其他级别附带堆栈时传 `exc_info=True`；若不在 `except` 块内但想查看代码执行路径，可传 `stack_info=True`：

```python
import io
import logging

buf = io.StringIO()
logger = logging.getLogger("demo.exc")
logger.setLevel(logging.ERROR)
logger.propagate = False
logger.addHandler(logging.StreamHandler(buf))

try:
    _ = 1 / 0
except ZeroDivisionError:
    logger.exception("订单折扣计算失败: order_id=%s", "ORD-2026-001")

lines = buf.getvalue().splitlines()
print(lines[0])
print(lines[1])
print(lines[-1])
```

输出：

```text
订单折扣计算失败: order_id=ORD-2026-001
Traceback (most recent call last):
ZeroDivisionError: division by zero
```

### 开源库与应用程序的职责边界

库代码和最终运行的应用对日志拥有完全不同的控制权：

| 角色 | 应该做 | 不要做 |
| :--- | :--- | :--- |
| 开源库 / 内部共享 SDK | 各模块用 `logging.getLogger(__name__)`；顶层包 `__init__.py` 仅挂载 `NullHandler()` | 不调用 `basicConfig()`；不添加 `StreamHandler` / `FileHandler`；不修改 `root` 级别 |
| 顶层应用（Web / CLI / Worker） | 启动入口通过 `dictConfig()` 统一配置处理器、格式、级别和第三方降噪规则 | 不依赖未配置时的 `logging.lastResort` 默认兜底输出 |

共享库顶层包的推荐初始化方式只有一行：

```python
# src/my_sdk/__init__.py
import logging

logging.getLogger(__name__).addHandler(logging.NullHandler())
```

只有最终部署运行的应用程序才知道日志应该输出文本还是 JSON、写向 `stderr` 还是文件。如果第三方库私自调用 `basicConfig()`，会抢占根记录器配置，导致应用入口后续的 `basicConfig()` 失效。

## 使用 `dictConfig` 集中配置 { #loggingconfigdictconfig }

相比分散调用 `addHandler()` 和 `setFormatter()`，标准库推荐在程序入口用 `logging.config.dictConfig()` 以纯字典声明完整的日志拓扑。字典可以直接写在配置模块中，也可以从 TOML、YAML 或 JSON 文件加载。

> `dictConfig()` 中的 `disable_existing_loggers` 默认值是 `True`。如果不显式写成 `False`，调用 `dictConfig()` 之前已在模块顶层创建的 `logger = logging.getLogger(__name__)`（且未在字典 `loggers` 键中逐一列出）会被静默置为 `disabled = True`，导致日志无声消失。常规应用应始终显式设置 `"disable_existing_loggers": False`。

下面展示一个多路分流配置：控制台输出 `INFO` 及以上的简明文本，轮转文件保留 `DEBUG` 及以上的详细记录，同时把 `urllib3` 和 `httpx` 的级别调高到 `WARNING`：

```python
import logging
import logging.config
import tempfile
from pathlib import Path
from typing import Any


def build_logging_config(log_path: Path, *, app_level: str = "DEBUG") -> dict[str, Any]:
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "console_human": {
                "format": "%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
                "datefmt": "%H:%M:%S",
            },
            "file_detailed": {
                "format": (
                    "%(asctime)s.%(msecs)03d | %(levelname)-8s | "
                    "%(process)d:%(threadName)s | %(name)s:%(lineno)d | %(message)s"
                ),
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "level": "INFO",
                "formatter": "console_human",
                "stream": "ext://sys.stderr",
            },
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "level": "DEBUG",
                "formatter": "file_detailed",
                "filename": str(log_path),
                "maxBytes": 10 * 1024 * 1024,
                "backupCount": 5,
                "encoding": "utf-8",
            },
        },
        "loggers": {
            "myapp": {
                "level": app_level,
                "handlers": ["console", "file"],
                "propagate": False,
            },
            "urllib3": {"level": "WARNING"},
            "httpx": {"level": "WARNING"},
        },
        "root": {
            "level": "WARNING",
            "handlers": ["console"],
        },
    }


with tempfile.TemporaryDirectory() as tmpdir:
    log_file = Path(tmpdir) / "service.log"
    logging.config.dictConfig(build_logging_config(log_file))

    svc_logger = logging.getLogger("myapp.orders")
    noisy_logger = logging.getLogger("httpx.client")

    svc_logger.debug("SQL 参数校验通过: item_count=%d", 3)  # 仅写文件
    svc_logger.info("订单已提交: order_id=%s", "ORD-9001")   # 同时写控制台和文件
    noisy_logger.info("这条第三方 INFO 已被过滤")

    logging.shutdown()

    lines = log_file.read_text(encoding="utf-8").splitlines()
    print("文件写入行数:", len(lines))
    for line in lines:
        print(line.split(" | ")[-1])
```

输出（不含 `stderr` 上的控制台那一行）：

```text
文件写入行数: 2
SQL 参数校验通过: item_count=3
订单已提交: order_id=ORD-9001
```

自 Python 3.12 起，`logging.config.dictConfig()` 原生支持直接声明 `QueueHandler` 与配套 `QueueListener`，无需手工编写线程启动代码：

```python
# Python 3.12+ dictConfig 原生声明 QueueHandler 片段
queue_handler_cfg = {
    "class": "logging.handlers.QueueHandler",
    "handlers": ["console", "file"],
    "respect_handler_level": True,
}
```

配置加载后，可通过 `logging.getHandlerByName("queue_handler")`（Python 3.12+ 新增）获取处理器并调用 `handler.listener.start()` / `stop()` 管理后台线程生命周期。

## 结构化日志与请求上下文关联 { #json-trace_id }

容器多副本和高并发异步服务下，纯文本日志有三个明显短板：

1. 正则解析脆弱，消息中出现换行符或括号时容易解析错位；
2. 难以按数值字段（如 `status_code >= 500 AND latency_ms > 200`）检索与聚合告警；
3. 多个并发协程或线程的日志交替输出，缺少统一的 `trace_id` / `request_id` 时无法拼出单次请求的完整执行链。

借助标准库 `contextvars.ContextVar`（线程隔离且自动随 `asyncio` 协程子任务传播），结合自定义 `Filter` 与 `JsonFormatter`，无需第三方依赖即可实现请求级上下文透传和单行 JSON 输出：

```python
import asyncio
import contextvars
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any

trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="-")
user_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("user_id", default=None)

# 记录 LogRecord 内置属性名，用于筛选调用方通过 extra={} 传入的业务字段
_STANDARD_LOG_ATTRS = frozenset(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}


class TraceContextFilter(logging.Filter):
    """将当前上下文中的 trace_id 与 user_id 注入每条 LogRecord。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = trace_id_var.get()
        record.user_id = user_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """将 LogRecord 序列化为单行 JSON，适配 ELK / Loki / Datadog。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "-"),
            "module": record.module,
            "lineno": record.lineno,
        }

        if user_id := getattr(record, "user_id", None):
            payload["user_id"] = user_id

        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_ATTRS and key not in payload and not key.startswith("_"):
                payload[key] = value

        # 将异常堆栈序列化为单个字符串字段，防止多行文本在采集链路中被拆断
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


async def handle_request(
    req_trace_id: str,
    uid: str,
    delay: float,
    logger: logging.Logger,
) -> None:
    t_trace = trace_id_var.set(req_trace_id)
    t_user = user_id_var.set(uid)
    try:
        logger.info("开始处理请求", extra={"endpoint": "/v1/checkout"})
        await asyncio.sleep(delay)
        logger.info("请求处理完成", extra={"status_code": 200, "latency_ms": round(delay * 1000, 1)})
    finally:
        trace_id_var.reset(t_trace)
        user_id_var.reset(t_user)


async def main() -> None:
    stream = io.StringIO()
    logger = logging.getLogger("cloud.api")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    handler = logging.StreamHandler(stream)
    handler.addFilter(TraceContextFilter())
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)

    try:
        await asyncio.gather(
            handle_request("tr-aaa-111", "u_alice", 0.03, logger),
            handle_request("tr-bbb-222", "u_bob", 0.01, logger),
        )
    finally:
        logger.removeHandler(handler)

    for line in stream.getvalue().splitlines():
        rec = json.loads(line)
        status = f" {rec['status_code']}" if "status_code" in rec else ""
        print(f"{rec['trace_id']} {rec['user_id']} {rec['message']}{status}")


asyncio.run(main())
```

输出：

```text
tr-aaa-111 u_alice 开始处理请求
tr-bbb-222 u_bob 开始处理请求
tr-bbb-222 u_bob 请求处理完成 200
tr-aaa-111 u_alice 请求处理完成 200
```

两个协程在 `await asyncio.sleep` 处交替调度，但各自的 `trace_id` 和 `user_id` 完全隔离，且退出时通过 `Token` 复位上下文，不会污染复用的协程或线程。

接入集中日志平台前，团队应统一字段命名和类型约定：例如全站统一使用 `trace_id`（不混用 `traceId` 或 `req_id`），并保证 `status_code` 始终是整数而不是时而 `200`、时而 `"200"`，否则 Elasticsearch 等索引引擎会触发类型映射冲突并拒收日志。另外，避免在日志中保存完整请求体或凭据原文。

## 可观测性三大支柱与生态工具 { #_3 }

仅靠日志难以回答“系统 P99 延迟何时开始上升”或“一次跨服务调用耗时集中在哪一段”这类问题。现代分布式系统通常将日志（Logs）、指标（Metrics）和链路追踪（Traces）协同使用：

| 支柱 | 回答的核心问题 | 数据形态 | 常见 Python 工具与后端 |
| :--- | :--- | :--- | :--- |
| Logs（日志） | 发生了什么具体事件与失败上下文？ | 带时间戳和 `trace_id` 的结构化 JSON 事件流 | 标准库 `logging`、`structlog`；后端 ELK / Grafana Loki / Datadog |
| Metrics（指标） | 系统整体健康度与趋势如何？ | 低开销时间序列（Counter / Gauge / Histogram，如 QPS、错误率、P99 延迟） | `prometheus-client`、OpenTelemetry Metrics；后端 Prometheus / VictoriaMetrics / Grafana |
| Traces（追踪） | 单次请求经过了哪些服务、各段耗时多久？ | 共享 `trace_id` 串联的树状 `Span` 集合 | `opentelemetry-sdk` + 自动埋点包；后端 Jaeger / Grafana Tempo / Honeycomb |

三者通过同一时间窗口和 `trace_id` / `span_id` 对应起来：先由 Metrics 告警发现某接口延迟或错误率飙升，再通过 Exemplar 或慢请求记录打开 Trace 瀑布图定位耗时最长的下游 Span，最后用该请求的 `trace_id` 检索关联 Logs 查看具体异常堆栈与业务参数。

### 何时引入 `structlog` 与 OpenTelemetry

- **`structlog`**（安装：`uv add structlog`）：当标准库 `extra={...}` 写法显得冗长，且希望本地开发输出对齐高亮的彩色文本、生产环境切换为 `orjson` 高性能 JSON 时，可以引入 `structlog`。它支持通过 `.bind()` 或 `structlog.contextvars.bind_contextvars()` 绑定请求上下文，并能通过 `ProcessorFormatter` 接管标准库 `logging`，把 `uvicorn`、`sqlalchemy` 等第三方库日志统一转为相同格式的 JSON：

```python
# 需安装第三方依赖：uv add structlog
import structlog

log = structlog.get_logger().bind(service="billing", env="prod")
log.info("invoice_charged", invoice_id="INV-42", amount_cents=9900)
```

- **OpenTelemetry（OTel）**：提供厂商中立的 API、SDK 与 OTLP 协议。在 Python 服务中配合 `opentelemetry-distro` 及框架自动埋点包（如 `opentelemetry-instrumentation-fastapi`、`opentelemetry-instrumentation-httpx`、`opentelemetry-instrumentation-logging`），可以自动为入站 HTTP 和出站 RPC/SQL 创建 Span、传播 W3C `traceparent` 请求头，并通过 `LoggingInstrumentor` 自动向标准库 `LogRecord` 注入 `otelTraceID`、`otelSpanID` 和 `otelServiceName`，无侵入地关联日志与链路追踪。

## 习题

??? question "习题 1：排查日志重复输出并重构为单一出口"

    下面代码运行时，终端会把 `"库存扣减成功"` 打印两遍。请说明原因，并将其重构为集中配置出口的写法，用内存流 `io.StringIO` 验证仅输出一次且业务子模块不挂载处理器。

    ```python
    import logging

    logging.basicConfig(level=logging.INFO)

    service_logger = logging.getLogger("shop.inventory")
    service_logger.setLevel(logging.INFO)
    service_logger.addHandler(logging.StreamHandler())

    service_logger.info("库存扣减成功")
    ```

    ??? note "参考解答"

        **原因分析**：`logging.basicConfig()` 为根记录器 `root` 添加了一个 `StreamHandler`，`shop.inventory` 又额外挂载了第二个 `StreamHandler`。由于子记录器默认 `propagate = True`，日志先在子记录器输出一次，再向上传播到 `root` 输出第二次。

        **重构代码**：子模块只获取命名记录器，由顶层命名空间（或 `root`）统一挂载处理器并决定是否继续向上传播：

        ```python
        import io
        import logging

        stream = io.StringIO()

        app_logger = logging.getLogger("shop")
        app_logger.handlers.clear()
        app_logger.setLevel(logging.INFO)
        app_logger.propagate = False
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(levelname)s | %(name)s | %(message)s"))
        app_logger.addHandler(handler)

        inventory_logger = logging.getLogger("shop.inventory")
        inventory_logger.handlers.clear()
        inventory_logger.info("库存扣减成功: sku=%s", "SKU-42")

        lines = stream.getvalue().splitlines()
        print("输出行数:", len(lines))
        print("输出内容:", lines[0])
        ```

        输出：

        ```text
        输出行数: 1
        输出内容: INFO | shop.inventory | 库存扣减成功: sku=SKU-42
        ```

??? question "习题 2：编写敏感信息脱敏 `Filter` 并结合 JSON 输出"

    请用标准库实现一个 `RedactSecretsFilter(logging.Filter)` 和精简的 `SimpleJsonFormatter`：

    1. 将 `record.__dict__` 中键名包含 `password`、`token`、`secret`、`api_key`（不区分大小写）的自定义字段值替换为 `"***REDACTED***"`；
    2. 用正则将日志消息文本中形如 `Bearer <token>` 的凭据遮蔽为 `Bearer ***REDACTED***`；
    3. 验证最终输出为合法 JSON 且不包含明文密钥。

    ??? note "参考解答"

        注意在修改已渲染文本时，同步清空 `record.args = ()` 并将结果赋回 `record.msg`，避免后续 Formatter 再次格式化时尝试用旧参数替换：

        ```python
        import io
        import json
        import logging
        import re
        from typing import Any

        _SENSITIVE_KEYS = ("password", "token", "secret", "api_key")
        _BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
        _STD_ATTRS = frozenset(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}


        class RedactSecretsFilter(logging.Filter):
            def filter(self, record: logging.LogRecord) -> bool:
                for key in list(record.__dict__.keys()):
                    if key not in _STD_ATTRS and any(s in key.lower() for s in _SENSITIVE_KEYS):
                        record.__dict__[key] = "***REDACTED***"

                rendered = record.getMessage()
                redacted = _BEARER_RE.sub(r"\1***REDACTED***", rendered)
                if redacted != rendered:
                    record.msg = redacted
                    record.args = ()
                return True


        class SimpleJsonFormatter(logging.Formatter):
            def format(self, record: logging.LogRecord) -> str:
                data: dict[str, Any] = {
                    "level": record.levelname,
                    "logger": record.name,
                    "message": record.getMessage(),
                }
                for key, val in record.__dict__.items():
                    if key not in _STD_ATTRS and not key.startswith("_"):
                        data[key] = val
                return json.dumps(data, ensure_ascii=False)


        buf = io.StringIO()
        logger = logging.getLogger("sec.audit")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        handler = logging.StreamHandler(buf)
        handler.addFilter(RedactSecretsFilter())
        handler.setFormatter(SimpleJsonFormatter())
        logger.addHandler(handler)

        try:
            logger.info(
                "上游鉴权头: Authorization=Bearer eyJhbGciOiJIUzI1NiJ9.secretpayload",
                extra={"user": "alice", "api_key": "sk-live-99999", "db_password": "s3cr3t!"},
            )
        finally:
            logger.removeHandler(handler)

        print(buf.getvalue().strip())
        ```

        输出：

        ```text
        {"level": "INFO", "logger": "sec.audit", "message": "上游鉴权头: Authorization=Bearer ***REDACTED***", "user": "alice", "api_key": "***REDACTED***", "db_password": "***REDACTED***"}
        ```

??? question "习题 3：构建双路分流异步队列日志并理解 `respect_handler_level`"

    基于 `logging.handlers.QueueHandler` 和 `QueueListener` 搭建双路分流管道：

    - 主线程写入 10 条 `INFO` 日志和 3 条 `ERROR` 日志；
    - 后台 `QueueListener` 同时挂载一个全量处理器（级别 `INFO`）和一个错误处理器（级别 `ERROR`）；
    - 验证调用 `listener.stop()` 后，全量流收到 13 条，错误流恰好收到 3 条，并解释 `respect_handler_level` 参数的作用。

    ??? note "参考解答"

        `QueueListener` 默认 `respect_handler_level=False`，会直接把队列里的所有记录交给每个下游处理器，忽略下游处理器自身的级别阈值。必须显式传入 `respect_handler_level=True`，错误专用处理器才会只接收 `ERROR` 及以上的记录：

        ```python
        import io
        import logging
        import logging.handlers
        import queue

        all_stream = io.StringIO()
        err_stream = io.StringIO()
        log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()

        all_handler = logging.StreamHandler(all_stream)
        all_handler.setLevel(logging.INFO)
        all_handler.setFormatter(logging.Formatter("%(levelname)s:%(message)s"))

        err_handler = logging.StreamHandler(err_stream)
        err_handler.setLevel(logging.ERROR)
        err_handler.setFormatter(logging.Formatter("%(levelname)s:%(message)s"))

        listener = logging.handlers.QueueListener(
            log_queue,
            all_handler,
            err_handler,
            respect_handler_level=True,
        )
        listener.start()

        logger = logging.getLogger("demo.dual_queue")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        qh = logging.handlers.QueueHandler(log_queue)
        logger.addHandler(qh)

        try:
            for i in range(10):
                logger.info("normal_event_%d", i)
            for j in range(3):
                logger.error("critical_failure_%d", j)
        finally:
            listener.stop()
            logger.removeHandler(qh)

        all_lines = all_stream.getvalue().splitlines()
        err_lines = err_stream.getvalue().splitlines()
        print(f"全量流 {len(all_lines)} 条，错误流 {len(err_lines)} 条")
        print("错误流首行:", err_lines[0])
        ```

        输出：

        ```text
        全量流 13 条，错误流 3 条
        错误流首行: ERROR:critical_failure_0
        ```

## 参考资料

- [Python 官方文档 — `logging` 日志设施](https://docs.python.org/3/library/logging.html)
- [Python 官方文档 — `logging.config` 字典配置规范](https://docs.python.org/3/library/logging.config.html)
- [Python 官方文档 — Logging Cookbook](https://docs.python.org/3/howto/logging-cookbook.html)
- [Python 官方文档 — `contextvars` 上下文变量](https://docs.python.org/3/library/contextvars.html)
- [structlog 官方文档](https://www.structlog.org/en/stable/)
- [OpenTelemetry Python 文档](https://opentelemetry.io/docs/languages/python/)
