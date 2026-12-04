# 结构化日志与可观测性基础

在本地写脚本时，`print("ok")` 往往能迅速确认代码走到了哪一行；但当项目部署到 Linux 服务器、Docker 容器或 Kubernetes 集群，并发处理成百上千个请求时，满屏杂乱的 `print()` 会迅速变成运维灾难——你不知道某条报错发生在几点几分、属于哪个请求、出自哪个模块，更无法在不改代码的情况下调低或调高输出详略度。

现代 Python 工程必须把日志视为**可观测性（Observability）的一等公民**：从标准库 `logging` 的正确架构出发，规避重复打印与性能损耗陷阱，用 `dictConfig` 集中声明配置，并最终输出携带 `trace_id` 的结构化 JSON 日志，无缝对接 ELK、Grafana Loki 或 Datadog 等日志平台。

---

## 为什么生产项目必须用 `logging` 而不是 `print()`

`print()` 本质上是面向**用户交互或命令行数据输出**的快捷函数，而 `logging` 是面向**诊断、审计与运维**的完整事件分发管道。两者的工程差异如下：

| 对比维度 | `print()` | 标准库 `logging` |
| :--- | :--- | :--- |
| **级别过滤（Severity）** | 无级别概念，只能删代码或加 `if DEBUG:` 开关 | 原生支持 `DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL` 五级，可按模块热调控 |
| **多路分发（Routing）** | 默认硬编码写入 `sys.stdout`，无法同时写文件与告警 | 一个 Logger 可挂载多个 Handler，同时分流到终端、按大小/时间轮转的文件、异步队列或远程服务 |
| **上下文元信息** | 仅输出你手动拼接的文本 | 自动附带高精度时间戳、日志级别、模块名、文件名、行号、进程/线程 ID 等元数据 |
| **不污染 `stdout` 管道** | 日志混入标准输出，直接破坏 `my-cli \| jq` 等 Unix 管道 | `StreamHandler` 默认写入 `sys.stderr`，确保 `stdout` 保持纯净的数据流 |
| **第三方库协同** | 无法屏蔽第三方库里的 `print()` | 整个 Python 生态共享同一套 Logger 树，主程序可统一静音或接管任意依赖库日志 |
| **性能与异常支持** | 无论是否需要都会先计算字符串表达式 | 支持延迟格式化（级别不达标时零拼接开销）及 `logger.exception()` 完整堆栈捕获 |

!!! warning "CLI 工具与数据管道铁律"
    任何可能被其他程序通过管道消费输出的工具（例如输出 JSON、CSV 到标准输出的 CLI），**所有诊断信息与进度日志都必须发往 `stderr` 或独立日志文件，严禁使用 `print()` 污染 `stdout`**。标准库 `logging.StreamHandler()` 的默认流就是 `sys.stderr`。

---

## 标准库 `logging` 四大核心组件与事件流转架构

Python 的 `logging` 模块采用经典的**“生产者—路由器—过滤器—格式器—输出端”**分层设计，由四大核心组件协作完成：

1. **`Logger`（记录器）**：业务代码直接调用的入口，按点分命名构成树状层级结构。
2. **`Handler`（处理器）**：决定日志最终去往哪里（控制台、本地轮转文件、异步队列、Syslog、HTTP 等）。
3. **`Filter`（过滤器）**：挂载在 `Logger` 或 `Handler` 上的钩子，用于细粒度放行/拦截，或向 `LogRecord` 动态注入上下文字段。
4. **`Formatter`（格式化器）**：挂载在 `Handler` 上，将结构化的 `LogRecord` 对象渲染为最终字符串（人类可读文本或 JSON）。

### 日志事件流转全景

当你在 `app.orders.payment` 模块执行 `logger.info("扣款成功")` 时，事件按以下链路流转：

```mermaid
flowchart TD
    A["业务代码调用\nlogger.info('扣款成功')"] --> B{"Logger 有效级别\n是否允许该事件?"}
    B -- "否（直接丢弃）" --> Z1["零开销结束"]
    B -- "是" --> C["构造 LogRecord 对象"]
    C --> D{"Logger.Filter\n全部放行?"}
    D -- "任一返回 False" --> Z2["事件被拦截"]
    D -- "全部放行" --> E["遍历当前 Logger 的 Handlers"]
    E --> F{"Handler 级别 & Filter\n是否放行?"}
    F -- "是" --> G["Handler.Formatter 渲染输出\n(stderr / 轮转文件 / 队列)"]
    F -- "否" --> H["跳过当前 Handler"]
    G --> I{"当前 Logger 的\npropagate == True?"}
    H --> I
    I -- "是（且存在父级）" --> J["向上冒泡至父 Logger\n(app.orders -> app -> root)\n注意：直接触发父级 Handlers，不再重复校验父级 Logger 级别！"]
    I -- "否或已达 Root" --> Z3["流转结束"]
```

!!! note "关键机制：`propagate` 冒泡时跳过父级 Logger 级别检查"
    上图有一个极易被忽略的底层细节：当子 Logger（如 `app.orders`）产生一条 `DEBUG` 日志并向上冒泡到 `root` Logger 时，Python 会**直接把 `LogRecord` 交给父级和根部的 `Handler` 处理，而不会再去检查父级 Logger 自身的 `level`**——只有父级 `Handler` 自身的 `level` 和 `Filter` 会起过滤作用。理解这一点是排查日志重复与丢失的关键。

### 1. `Logger`：按模块层级构建命名树

生产代码获取 Logger 的唯一标准姿势，是在每个模块顶部写：

```python
import logging

logger = logging.getLogger(__name__)
```

借助点号 `.` 分隔，`logging` 会自动维护一棵与 Python 包结构完全同构的树：

- `root`（根记录器，名称为空）
  - `myapp`（包级记录器）
    - `myapp.api`（子包记录器）
      - `myapp.api.auth`（具体模块记录器）

当某个子 Logger 自身未显式设置级别（即默认 `logging.NOTSET = 0`）时，调用 `logger.getEffectiveLevel()` 会沿树向上查找第一个非 `NOTSET` 的祖先级别（直至 `root` 默认的 `WARNING`）。这使得顶层应用只需给 `myapp` 设置一次 `INFO`，就能统一控制整个项目，同时单独把喧闹的 `httpx` 或 `urllib3` 子树调高为 `WARNING`。

### 2. `Handler`：多路分发与异步非阻塞写日志

标准库内置了丰富的生产级 Handler（位于 `logging` 与 `logging.handlers`）：

| Handler 类 | 所在模块 | 核心用途与适用场景 |
| :--- | :--- | :--- |
| `StreamHandler` | `logging` | 输出到文本流（默认 `sys.stderr`）；容器化应用（Docker/K8s）采集标准错误流的首选 |
| `RotatingFileHandler` | `logging.handlers` | 按单文件字节上限（`maxBytes`）自动切割并保留最近 `backupCount` 份历史文件，防止磁盘写满 |
| `TimedRotatingFileHandler` | `logging.handlers` | 按时间周期（如 `when="midnight"` 每天零点）切割归档，适合按日审计的传统主机部署 |
| `QueueHandler` + `QueueListener` | `logging.handlers` | **异步非阻塞架构**：业务线程/协程只把 `LogRecord` 塞入内存队列，由后台专用线程落盘或发往网络 |
| `NullHandler` | `logging` | 什么都不做的空处理器；**开源库必备**，避免下游未配置日志时触发默认告警 |

#### 实战：使用 `QueueHandler` + `QueueListener` 实现非阻塞日志

在高并发 Web 服务或 `asyncio` 事件循环中，同步写磁盘（尤其在磁盘 I/O 抖动或挂载网络卷时）或向远程日志服务器发 HTTP 请求，可能会把主线程卡顿几十毫秒。标准库提供了开箱即用的 `QueueHandler` + `QueueListener` 生产者—消费者模型：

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

        # 1. 真正执行慢速 I/O 的下游 Handler（在后台监听线程中运行）
        file_handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
        )

        # 2. 启动后台监听线程消费队列（respect_handler_level=True 保留各下游 Handler 级别过滤）
        listener = logging.handlers.QueueListener(
            log_queue,
            file_handler,
            respect_handler_level=True,
        )
        listener.start()

        # 3. 主线程 Logger 仅挂载纯内存入队的 QueueHandler，几乎零阻塞
        logger = logging.getLogger("demo.async_queue")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        queue_handler = logging.handlers.QueueHandler(log_queue)
        logger.addHandler(queue_handler)

        try:
            for i in range(5):
                logger.info("处理订单 #%d 完成", i)
        finally:
            # 4. 优雅退出：stop() 会等待队列中剩余日志全部刷入下游 Handler 后再关闭线程
            listener.stop()
            logger.removeHandler(queue_handler)
            file_handler.close()

        lines = log_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 5
        assert "处理订单 #4 完成" in lines[-1]
        print(f"成功通过后台队列落盘 {len(lines)} 条日志，末行: {lines[-1]}")


if __name__ == "__main__":
    demo_async_queue_logging()
```

!!! warning "多进程部署（Gunicorn / Uvicorn Workers）写同一文件的风险"
    `RotatingFileHandler` 与 `TimedRotatingFileHandler` 是**线程安全但非多进程安全**的！如果多个工作进程同时向同一个本地文件执行轮转重命名，会导致文件句柄错乱甚至丢日志。多进程部署时应采取以下三种方案之一：

    1. **容器最佳实践**：所有进程仅将 JSON 日志输出到 `stderr`，交由宿主机日志采集器（Fluent Bit / Promtail / Vector）统一收集与切割；
    2. 按进程 PID 区分文件名，或使用集中式日志代理（Syslog / SocketHandler）；
    3. 使用专门支持多进程文件锁的第三方轮转组件。

### 3. `Filter`：细粒度过滤与上下文注入

`logging.Filter` 的 `filter(self, record: logging.LogRecord) -> bool` 方法拥有双重能力：

- **过滤决策**：返回 `True` 放行，返回 `False` 丢弃（例如丢弃健康检查 `/healthz` 的刷屏请求，或屏蔽包含敏感词的记录）。
- **上下文增强**：直接修改 `record` 对象（例如给 `record.trace_id`、`record.env` 赋值），再返回 `True`，下游 `Formatter` 就能直接引用这些字段。

### 4. `Formatter`：灵活控制展示形态

`logging.Formatter` 支持三种格式风格：默认的 `%` 风格（`"%(levelname)s %(message)s"`）、`str.format` 风格（`style="{"`）和模板风格（`style="$"`，在配置文件中较少使用）。若需要输出机器可读的 JSON，则直接继承 `logging.Formatter` 并重写 `format(self, record)` 方法（后文将给出完整实现）。

---

## `logging` 高频工程陷阱与最佳实践

绝大多数线上日志事故，都源于以下四个经典误区。

### 陷阱 1：提前拼好 f-string，丧失延迟格式化性能优势

调用 `logger.debug(f"payload={expensive_serialize(data)}")` 时，Python 解释器在进入 `logger.debug()` **之前**，就会先求值参数里的 f-string——哪怕线上日志级别是 `INFO`，这条日志注定会被丢弃，`expensive_serialize(data)` 依然被白白执行了一遍！

正确写法是使用标准库原生的 `%` 延迟参数传递，只有在日志确定会被输出时才触发格式化：

```python
import io
import logging


class ExpensivePayload:
    def __init__(self) -> None:
        self.format_count = 0

    def __str__(self) -> str:
        self.format_count += 1
        return "<rendered-large-payload>"


stream = io.StringIO()
logger = logging.getLogger("demo.lazy")
logger.setLevel(logging.INFO)
logger.propagate = False
logger.addHandler(logging.StreamHandler(stream))

payload = ExpensivePayload()

# 反例：即便 DEBUG 被过滤，f-string 仍会在函数调用前立即求值 __str__
logger.debug(f"收到数据: {payload}")
assert payload.format_count == 1

# 正例：延迟格式化（Lazy Formatting），级别未命中时完全跳过 __str__
logger.debug("收到数据: %s", payload)
assert payload.format_count == 1  # 计数未增加，零格式化开销！

# 只有当级别命中且 Handler 真正格式化输出时，才调用 __str__
logger.info("收到数据: %s", payload)
assert payload.format_count == 2
print("延迟格式化验证通过，总求值次数:", payload.format_count)
```

!!! tip "关于延迟格式化的工程权衡"
    - 在热路径（高频循环、`DEBUG` 调试日志）中，务必坚持 `logger.debug("用户 %s 耗时 %.2f ms", uid, ms)` 写法（Ruff 的 `G004` 规则可自动检测日志中的 f-string）。
    - 如果项目全面引入了结构化日志库（如 `structlog`），则推荐直接传关键字参数 `log.debug("user_handled", uid=uid, elapsed_ms=ms)`，既无字符串拼接，又天然保留字段类型。

### 陷阱 2：捕获异常时只打印 `str(e)`，丢弃完整调用栈

线上排错最痛苦的莫过于看到一行 `ERROR 订单创建失败: 'user_id'`，却完全不知道是哪一行抛出的 `KeyError`。

- 在 `except` 块中记录错误，**永远优先使用 `logger.exception("...")`**（它会自动记录 `ERROR` 级别日志，并附带当前异常的完整 Traceback）；
- 如果需要以 `WARNING` 或 `CRITICAL` 级别附带堆栈，显式传入 `exc_info=True`；
- 如果不在 `except` 块内，只是想排查“代码怎么走到这里的”，可以传入 `stack_info=True` 打印当前调用栈。

```python
import io
import logging

buf = io.StringIO()
logger = logging.getLogger("demo.exc")
logger.setLevel(logging.ERROR)
logger.propagate = False
handler = logging.StreamHandler(buf)
logger.addHandler(handler)

try:
    result = 1 / 0
except ZeroDivisionError:
    # 反例：logger.error("计算失败: %s", e) -> 丢失文件名、行号与调用栈！
    # 正例：自动附带完整 Traceback
    logger.exception("订单折扣计算失败，order_id=%s", "ORD-2026-001")

output = buf.getvalue()
assert "ZeroDivisionError: division by zero" in output
assert "Traceback (most recent call last):" in output
print("异常堆栈捕获验证通过，捕获长度:", len(output))
```

### 陷阱 3：同一条日志重复打印两遍甚至多遍

日志“复读机”是 Python 项目中最常见的配置 Bug，背后几乎总是以下两个原因（或其叠加）：

1. **`propagate` 冒泡叠加**：既给子 Logger（如 `app.service`）手动 `addHandler(StreamHandler())`，又调用了 `logging.basicConfig()` 给 `root` 挂了 `StreamHandler()`。由于子 Logger 默认 `propagate = True`，日志先在子 Logger 打印一遍，再冒泡到 `root` 又打印一遍！
2. **重复注册 Handler**：在函数内部、模块重载或多次初始化逻辑里反复调用 `logger.addHandler(...)`，却没有检查是否已存在同类 Handler。

**三条根治原则**：

1. **集中配置在 Root（或单一顶层命名空间）**：业务子模块只做 `logger = logging.getLogger(__name__)`，**绝不在业务模块里私自 `addHandler()`**，让所有日志统一冒泡到应用入口配置好的 Root Handler 输出。
2. **仅在明确需要“独立通道隔离”时设置 `propagate = False`**：例如把安全审计日志单独写入 `audit.log` 且不想让它混入主应用控制台时，才在 `app.audit` 上配置专属 Handler 并显式设 `propagate = False`。
3. **程序入口仅初始化一次**：使用 `logging.config.dictConfig()` 一次性声明完整拓扑，彻底告别零散的 `basicConfig()` 和散落各处的 `addHandler()`。

### 陷阱 4：开源库 vs 应用程序的日志配置职责边界

这是 Python 官方文档着重强调的架构铁律——**库代码与顶层应用对日志的权限完全不同**：

| 角色 | 应该做什么 | **绝对禁止做什么** |
| :--- | :--- | :--- |
| **开源库 / 内部共享 SDK** | 1. 各模块使用 `logging.getLogger(__name__)` 产生日志；<br>2. 在顶层包 `__init__.py` 中仅添加 `logging.getLogger(__name__).addHandler(logging.NullHandler())` | **绝不调用 `logging.basicConfig()`**；<br>**绝不添加 `StreamHandler` / `FileHandler`**；<br>**绝不擅自篡改 `root` Logger 级别** |
| **顶层应用程序（Web/CLI/Worker）** | 在启动入口（如 `main()` 或 ASGI lifespan）通过 `dictConfig()` 统一配置所有 Handler、Formatter、级别及各第三方库降噪规则 | 不要放任日志未配置而依赖 `lastResort` 兜底输出 |

```python
# src/my_awesome_sdk/__init__.py —— 开源库唯一正确的日志初始化写法
import logging

# 防止下游应用完全未配置 logging 时，库内 WARNING 以上日志触发意外输出或旧版警告
logging.getLogger(__name__).addHandler(logging.NullHandler())
```

之所以这样划分边界，是因为**只有最终运行该程序的顶层应用，才知道日志该输出 JSON 还是彩色文本、该写往终端还是写入 `/var/log/service.log`**。库一旦私自调用 `basicConfig()`，就会抢占全局配置权，导致宿主的 `basicConfig()` 静默失效！

---

## 声明式集中配置：`logging.config.dictConfig()` 实战

相比面向过程的 `addHandler` / `setFormatter` 堆砌，官方强烈推荐使用 `logging.config.dictConfig()` 以**纯字典结构**声明整套日志拓扑。字典可以硬编码为配置模板，也可以直接从 YAML / TOML / JSON 配置文件加载。

下面是一个生产级多路分流配置示例：

- **控制台（`console`）**：面向人类开发/运维，输出简洁格式到 `stderr`，级别 `INFO`；
- **轮转文件（`file`）**：面向事后排查，输出含模块名、行号的详细格式，级别 `DEBUG`，按 10 MB 切分保留 5 份；
- **第三方降噪**：把 `urllib3` / `httpx` 的级别调高至 `WARNING`，防止每次 HTTP 连接刷屏；
- **核心开关 `disable_existing_loggers: False`**：防止此前已经导入的模块 Logger 被静默禁用！

!!! warning "经典大坑：`disable_existing_loggers` 默认值是 `True`！"
    在 `dictConfig()` 中，如果不显式写 `"disable_existing_loggers": False`，Python 会默认将其设为 `True`——这会把调用 `dictConfig()` 之前就已经在模块顶层创建的 `logger = logging.getLogger(__name__)` 全部置为 `disabled = True`（除非该 Logger 恰好出现在配置的 `loggers` 字段中），导致业务日志悄无声息地消失！**在几乎所有项目中都应显式写上 `"disable_existing_loggers": False`。**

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
                "maxBytes": 10 * 1024 * 1024,  # 10 MiB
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
            # 对喧闹的第三方网络库单独降噪
            "urllib3": {"level": "WARNING"},
            "httpx": {"level": "WARNING"},
        },
        "root": {
            "level": "WARNING",
            "handlers": ["console"],
        },
    }


def demo_dict_config() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        log_file = Path(tmpdir) / "service.log"
        logging.config.dictConfig(build_logging_config(log_file))

        svc_logger = logging.getLogger("myapp.orders")
        noisy_logger = logging.getLogger("httpx.client")

        svc_logger.debug("SQL 参数校验通过: item_count=%d", 3)  # 仅写入文件，不刷控制台
        svc_logger.info("订单已提交: order_id=%s", "ORD-9001")   # 同时输出到控制台与文件
        noisy_logger.info("这条第三方 INFO 已被降噪过滤")

        # 释放文件句柄（Windows 下临时目录清理前尤为重要）
        logging.shutdown()

        content = log_file.read_text(encoding="utf-8")
        assert "SQL 参数校验通过: item_count=3" in content
        assert "订单已提交: order_id=ORD-9001" in content
        assert "降噪过滤" not in content
        print("dictConfig 多路分流验证通过，文件记录行数:", len(content.splitlines()))


if __name__ == "__main__":
    demo_dict_config()
```

---

## 面向云原生的结构化 JSON 日志与全链路 `trace_id` 关联

在云原生架构下，服务以多副本容器运行，日志被统一推送到 Elasticsearch（ELK）、Grafana Loki 或 Datadog。此时传统纯文本日志会暴露出三大致命缺陷：

1. **解析脆弱**：靠正则表达式去切割空格分隔的文本，一旦日志消息里多了一个换行符或中括号，解析立即崩溃；
2. **无法高效聚合**：很难直接写出 `status_code >= 500 AND latency_ms > 200` 这样的结构化检索与告警条件；
3. **并发请求互相交织**：同一秒内 50 个异步协程交替打印日志，如果没有统一的 `trace_id` / `request_id`，根本无法拼出单次请求的完整执行轨迹。

### 零第三方依赖方案：`ContextVar` + 自定义 `Filter` + `JsonFormatter`

利用 Python 标准库的 `contextvars.ContextVar`（既线程隔离，又原生自动透传给 `asyncio` 协程子任务），我们可以用不到 80 行纯标准库代码构建出生产可用的全链路结构化 JSON 日志系统：

```python
import asyncio
import contextvars
import json
import logging
import io
from datetime import datetime, timezone
from typing import Any

# 1. 定义协程/线程安全的全链路上下文变量
trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="-")
user_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("user_id", default=None)

# 标准 LogRecord 内置属性集合，用于提取调用方通过 extra={} 传入的自定义业务字段
_STANDARD_LOG_ATTRS = frozenset(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}


class TraceContextFilter(logging.Filter):
    """自动将当前上下文中的 trace_id / user_id 注入每一条 LogRecord。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = trace_id_var.get()
        record.user_id = user_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """将 LogRecord 序列化为单行 JSON，天然适配 ELK / Loki / Datadog。"""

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

        # 合并业务代码通过 extra={"order_id": ..., "latency_ms": ...} 传入的扩展字段
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_ATTRS and key not in payload and not key.startswith("_"):
                payload[key] = value

        # 若捕获到异常，将完整堆栈压缩进单个 JSON 字段，避免多行堆栈在日志采集中被撕裂
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


async def handle_request(req_trace_id: str, uid: str, delay: float, logger: logging.Logger) -> None:
    # 模拟 Web 中间件在请求入口绑定上下文，并在退出时用 Token 精确复位
    t_trace = trace_id_var.set(req_trace_id)
    t_user = user_id_var.set(uid)
    try:
        logger.info("开始处理请求", extra={"endpoint": "/v1/checkout"})
        await asyncio.sleep(delay)  # 故意交错调度，验证并发协程间的上下文隔离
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

    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert len(records) == 4
    # 验证两个并发协程的 trace_id 与 user_id 严格配对，零串台
    for rec in records:
        if rec["trace_id"] == "tr-aaa-111":
            assert rec["user_id"] == "u_alice"
        else:
            assert rec["trace_id"] == "tr-bbb-222" and rec["user_id"] == "u_bob"
        print(json.dumps(rec, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
```

!!! tip "结构化字段命名一致性"
    上线接入日志平台前，团队应约定统一的字段名规范（例如统一用 `trace_id` 而非有的服务写 `traceId`、有的写 `req_id`），并且确保同名字段的类型始终一致（例如 `status_code` 始终为整数，绝不能一条日志写 `200`、另一条写 `"200"`，否则 Elasticsearch 等索引引擎会触发类型映射冲突并丢弃整条日志）。

---

## 现代可观测性三大支柱与生态演进

日志只是现代可观测性（Observability）体系的起点。面对分布式微服务系统，仅靠单机日志往往难以回答“整体延迟 P99 怎么突然飙升”或“请求到底卡在下游哪个数据库调用”等问题。业界通常以**三大支柱（Three Pillars）**协同构建全景视图：

| 支柱 | 核心回答的问题 | 数据形态 | 典型 Python 工具与后端生态 |
| :--- | :--- | :--- | :--- |
| **Logs（日志）** | **发生了什么具体事件？**（离散明细与异常上下文） | 带时间戳与 `trace_id` 的结构化 JSON 事件流 | 标准库 `logging`、`structlog`；后端 ELK / Grafana Loki / Datadog |
| **Metrics（指标）** | **系统整体有多健康？趋势如何？**（低开销数值聚合与告警） | 可聚合的时间序列（Counter / Gauge / Histogram，如 QPS、错误率、P99 延迟） | `prometheus-client`、OpenTelemetry Metrics；后端 Prometheus / VictoriaMetrics / Grafana |
| **Traces（链路追踪）** | **一次请求经过了哪些服务、每段耗时多久？** | 由共享 `trace_id` 串联的树状 `Span` 集合 | `opentelemetry-sdk` + 自动埋点包；后端 Jaeger / Grafana Tempo / Honeycomb |

三者并不是孤立的孤岛，而是通过 **`trace_id` / `span_id` 闭环联动**：值班工程师先通过 **Metrics** 告警发现“结账接口 P99 延迟超阈值” → 点击图表的 Exemplar 跳转到慢请求的 **Trace** 火焰图，定位到耗时 2.4 秒的下游支付 Span → 复制该 `trace_id` 一键检索关联 **Logs**，直接看到报错堆栈与业务参数。

### 生态进阶：何时引入 `structlog` 与 `OpenTelemetry`

- **`structlog`（更优雅的结构化日志开发体验）**：
  如果你厌倦了标准库 `extra={...}` 的繁琐写法，可以引入 `structlog`。它通过可插拔的 Processor 链，让**本地开发自动渲染为带高亮对齐的彩色终端日志，生产环境一键切换为高性能 JSON（`orjson`）**，并且支持极简的上下文绑定：

  ```python
  # structlog 典型体验示意（需额外安装 structlog）
  import structlog

  log = structlog.get_logger().bind(service="billing", env="prod")
  log.info("invoice_charged", invoice_id="INV-42", amount_cents=9900)
  # 或在中间件中用 structlog.contextvars.bind_contextvars(request_id="req-99") 自动透传全链路
  ```

  同时 `structlog` 能够通过 `ProcessorFormatter` 接管标准库 `logging`，把第三方库（如 `uvicorn`、`sqlalchemy`）的日志也统一格式化为相同结构的 JSON。

- **`OpenTelemetry`（OTel，云原生事实标准）**：
  OpenTelemetry 提供了厂商中立的 API、SDK 与 OTLP 协议，避免被特定监控厂商绑定。在 Python 项目中，通常只需配置 `opentelemetry-distro` 与对应框架的 Instrumentation（如 `opentelemetry-instrumentation-fastapi`、`opentelemetry-instrumentation-httpx`、`opentelemetry-instrumentation-logging`），就能实现：
  1. 自动为入站 HTTP 请求和出站 RPC/SQL 调用创建 Span 并传播 W3C `traceparent` 请求头；
  2. 通过 `LoggingInstrumentor` 自动向标准库 `logging` 的每条 `LogRecord` 注入 `otelTraceID`、`otelSpanID` 和 `otelServiceName`，零侵入打通日志与分布式链路。

---

## 练习与实战

### 练习 1：排查“日志复读机”故障并重构为单一出口

观察下面这段存在重复输出 Bug 的代码，解释为什么同一条日志会被打印两遍，并重构为规范的集中配置方案，用内存流验证每条日志只输出一次且子模块不私自挂载 Handler。

```python
import logging

# 某处初始化脚本调用了 basicConfig
logging.basicConfig(level=logging.INFO)

# 业务模块又私自给自己的 logger 挂了一个 StreamHandler
service_logger = logging.getLogger("shop.inventory")
service_logger.setLevel(logging.INFO)
service_logger.addHandler(logging.StreamHandler())

service_logger.info("库存扣减成功")  # 终端会重复输出两遍！
```

??? success "点击查看答案与解析"

    **根因分析**：
    `logging.basicConfig()` 给根记录器（`root`）挂载了一个 `StreamHandler`；随后 `shop.inventory` 又私自挂载了第二个 `StreamHandler`。由于子 Logger 默认 `propagate = True`，`service_logger.info(...)` 先由自己的 Handler 输出一次，紧接着向上冒泡到 `root` 再被输出第二次。

    **修复方案与可运行验证**：
    业务子模块只负责 `logging.getLogger(__name__)`，绝不私自调用 `addHandler()`；统一在顶层命名空间（或 `root`）配置唯一的输出出口：

    ```python
    import io
    import logging

    stream = io.StringIO()

    # 1. 仅在应用入口为顶层包 logger 配置一次 Handler，并按需阻断向 root 冒泡
    app_logger = logging.getLogger("shop")
    app_logger.handlers.clear()
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s | %(name)s | %(message)s"))
    app_logger.addHandler(handler)

    # 2. 业务子模块只获取 logger，不附加任何 Handler
    inventory_logger = logging.getLogger("shop.inventory")
    inventory_logger.handlers.clear()
    inventory_logger.info("库存扣减成功: sku=%s", "SKU-42")

    lines = stream.getvalue().splitlines()
    assert len(lines) == 1
    assert lines[0] == "INFO | shop.inventory | 库存扣减成功: sku=SKU-42"
    print("验证通过，精准输出 1 条:", lines[0])
    ```

### 练习 2：编写零依赖敏感信息脱敏 `Filter` 与 JSON 序列化

在生产环境中，开发人员偶尔会误把 `password`、`token`、`api_key` 等凭据打进 `extra` 或日志消息中，造成严重安全泄漏。请编写一个纯标准库组件：

1. 实现 `RedactSecretsFilter(logging.Filter)`，自动将 `record.__dict__` 中键名包含 `password`、`token`、`secret`、`api_key`（不区分大小写）的字段值替换为 `"***REDACTED***"`，同时用正则遮蔽日志文本中形如 `Bearer <token>` 的凭据；
2. 结合 JSON 格式化器验证：脱敏后的日志能正常输出合法 JSON，且明文密钥绝不出现在最终输出中。

??? success "点击查看答案与解析"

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
            # 1. 脱敏 extra 扩展字段
            for key in list(record.__dict__.keys()):
                if key not in _STD_ATTRS and any(s in key.lower() for s in _SENSITIVE_KEYS):
                    record.__dict__[key] = "***REDACTED***"

            # 2. 脱敏格式化后的消息文本中的 Bearer Token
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

    raw_output = buf.getvalue().strip()
    parsed = json.loads(raw_output)
    assert "sk-live-99999" not in raw_output
    assert "s3cr3t!" not in raw_output
    assert "secretpayload" not in raw_output
    assert parsed["user"] == "alice"
    assert parsed["api_key"] == "***REDACTED***"
    assert parsed["db_password"] == "***REDACTED***"
    assert "Bearer ***REDACTED***" in parsed["message"]
    print("脱敏输出:", raw_output)
    ```

### 练习 3：构建多级分流异步队列日志并校验优雅退出

请基于 `logging.handlers.QueueHandler` 与 `QueueListener` 构建一套双路分流异步日志管道：

- 主线程通过单个 `QueueHandler` 快速写入 10 条 `INFO` 日志与 3 条 `ERROR` 日志；
- 后台 `QueueListener` 同时挂载两个下游 Handler：一个全量记录器（`INFO` 及以上）和一个错误专用记录器（`ERROR` 及以上）；
- 验证开启 `respect_handler_level=True` 且调用 `listener.stop()` 优雅关闭后，全量流收到 13 条，错误专用流精确收到 3 条，无任何日志丢失。

??? success "点击查看答案与解析"

    关键点在于构造 `QueueListener` 时必须显式传入 `respect_handler_level=True`（默认是 `False`！若为 `False`，队列监听器会跳过下游 Handler 的级别过滤，把 `INFO` 也发给错误专用 Handler）。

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
        # 阻塞直至队列所有积压记录全部消费完毕
        listener.stop()
        logger.removeHandler(qh)

    all_lines = all_stream.getvalue().splitlines()
    err_lines = err_stream.getvalue().splitlines()

    assert len(all_lines) == 13
    assert len(err_lines) == 3
    assert all(line.startswith("ERROR:") for line in err_lines)
    print(f"验证通过：全量流 {len(all_lines)} 条，错误专用流 {len(err_lines)} 条")
    ```
