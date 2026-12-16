# 异常处理与错误传播

本文系统介绍 Python 的异常继承体系、捕获与风格取舍、`try / except / else / finally` 控制流、异常链与异常注释、自定义异常与 `warnings` 机制，以及面向并发与批量任务的异常组（`ExceptionGroup` / `except*`）。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

底层转换函数知道哪个值不合法，外层读取代码知道它出现在第几行。借助异常链与异常注释，可以把两段信息完整保留下来，让调用方自行决定是跳过单条记录还是终止整个流程。

## 如何同时保留原因和数据位置

```python
class BadRow(ValueError):
    pass


def parse_row(line: str, number: int) -> int:
    try:
        return int(line)
    except ValueError as exc:
        raise BadRow(f"第 {number} 行不是整数") from exc


for index, line in enumerate(["8", "?", "0"], start=1):
    try:
        value = parse_row(line, index)
    except BadRow as exc:
        print(exc, "<-", type(exc.__cause__).__name__)
    else:
        print("已接收:", value)
```

输出：

```text
已接收: 8
第 2 行不是整数 <- ValueError
已接收: 0
```

`raise BadRow(...) from exc` 让外层异常指向最初的 `ValueError`。外层只捕获 `BadRow`，因此如果传入了 `None` 这类错误类型，引起的 `TypeError` 会继续向上传播，不会被当作坏行数据吞掉。

如果去掉 `else`、把 `print("已接收:", value)` 直接放在 `try` 后面，一旦某一行失败跳过赋值，`value` 就会残留上一轮的旧值。把依赖成功结果的代码放进 `else` 能直接避免这类控制流错误。

## 异常层级与捕获策略

### `BaseException` 与 `Exception` 的分界

所有能被 `raise` 和 `except` 处理的异常类都继承自根类 `BaseException`，但 Python 将它的直接子类明确分成两类：

1. **退出与控制流信号（直接继承 `BaseException`）**：它们不是常规业务错误，而是要求当前栈帧尽快执行 `finally` 清理并退出的生命周期信号：
   - `SystemExit`：调用 `sys.exit()` 触发，携带进程退出码。
   - `KeyboardInterrupt`：终端按下 `Ctrl+C`（`SIGINT`）触发，请求中断执行。
   - `GeneratorExit`：调用生成器或协程的 `.close()` 时触发。
   - `BaseExceptionGroup`（Python 3.11+）：可包含上述系统级信号的异常组。
2. **常规程序与业务异常（继承 `Exception`）**：所有内置运行时错误、标准库错误以及自定义业务异常，都应当继承自 `Exception`（并发组合时为 `ExceptionGroup`）。

```text
BaseException
 ├── BaseExceptionGroup (Python 3.11+)
 │    └── ExceptionGroup (Python 3.11+)
 ├── GeneratorExit          # 生成器/协程 .close() 清理信号
 ├── KeyboardInterrupt      # 用户 Ctrl+C 中断信号
 ├── SystemExit             # sys.exit() 进程退出信号
 └── Exception              # 所有常规错误与自定义异常的共同基类
      ├── ArithmeticError -> ZeroDivisionError, OverflowError
      ├── AttributeError
      ├── LookupError     -> IndexError, KeyError
      ├── OSError         -> FileNotFoundError, PermissionError, TimeoutError, ConnectionError
      ├── RuntimeError    -> RecursionError, NotImplementedError
      ├── StopIteration / StopAsyncIteration
      ├── TypeError
      └── ValueError      -> UnicodeDecodeError, json.JSONDecodeError
```

### 为什么避免裸 `except:` 与宽泛捕获 `BaseException`

编写裸 `except:`（等价于 `except BaseException:`）会带来三类后果：

1. **拦截进程退出与中断**：在循环中吞掉所有异常会让 `Ctrl+C`（`KeyboardInterrupt`）和 `sys.exit()`（`SystemExit`）失效，进程无法正常停止。
2. **破坏生成器清理协议**：在生成器 `yield` 周围拦截 `GeneratorExit` 后若继续 `yield`，解释器会抛出 `RuntimeError: generator ignored GeneratorExit`。
3. **掩盖代码缺陷**：即使是 `except Exception:`，如果不记录日志或不分场景地吞掉，也会把拼写错误导致的 `NameError`、传参错误导致的 `TypeError` 伪装成普通业务失败。

```python
import sys


def guarded_exit() -> str:
    try:
        sys.exit(0)
    except Exception:
        return "caught by Exception"


try:
    guarded_exit()
except SystemExit as exc:
    print("SystemExit 未被 Exception 捕获，退出码:", exc.code)
```

输出：

```text
SystemExit 未被 Exception 捕获，退出码: 0
```

业务代码应只捕获预期内且有能力恢复的具体异常（如 `except (KeyError, ValueError):`）。只有在顶层工作线程、消息消费循环或 Web 框架全局错误处理中间件中，才使用 `except Exception as exc:` 配合完整日志兜底。

### 常见内置异常层级

| 内置异常类 | 直接父类 | 触发语义与典型场景 |
| :--- | :--- | :--- |
| `LookupError` | `Exception` | 查找失败抽象基类，统一涵盖序列下标越界与映射键缺失 |
| `IndexError` | `LookupError` | `list`、`tuple`、`str` 等序列的整数下标越界 |
| `KeyError` | `LookupError` | `dict` 查找键不存在或 `set.remove` 元素不存在 |
| `ValueError` | `Exception` | 参数类型正确，但取值超出域约束（如 `int("abc")`、`math.sqrt(-1)`） |
| `TypeError` | `Exception` | 操作或函数收到不兼容的对象类型（如 `1 + "2"`、参数个数不符） |
| `AttributeError` | `Exception` | 访问或赋值对象不存在的属性 |
| `OSError` | `Exception` | 操作系统级 I/O、文件、网络调用失败（Python 3.3+ 将 `IOError`、`socket.error` 合并为 `OSError` 别名） |
| `FileNotFoundError` | `OSError` | 打开不存在的文件或目录（`ENOENT`） |
| `PermissionError` | `OSError` | 缺少文件系统或端口绑定权限（`EACCES` / `EPERM`） |
| `TimeoutError` | `OSError` | 系统或异步超时（Python 3.11+ 将 `asyncio.TimeoutError` 统一为内置 `TimeoutError`） |

利用抽象父类可以写出简洁的多态错误处理：

```python
def safe_fetch(container: list[str] | dict[int, str], key: int) -> str | None:
    try:
        return container[key]
    except LookupError:
        return None


print(safe_fetch(["a", "b"], 5))
print(safe_fetch({1: "a"}, 5))
print(safe_fetch(["a", "b"], 1))
```

输出：

```text
None
None
b
```

### 预先检查（LBYL）与事后捕获（EAFP）

Python 代码在错误处理风格上常对比两种方式：

- **LBYL（Look Before You Leap）**：执行前先用 `if` 校验所有前置条件（例如 `if key in d: val = d[key]` 或 `if os.path.exists(p): open(p)`）。
- **EAFP（Easier to Ask for Forgiveness than Permission）**：直接尝试操作，失败时由 `try ... except` 捕获异常。

| 评估维度 | LBYL（预先检查） | EAFP（直接执行并捕获） |
| :--- | :--- | :--- |
| 并发安全性（TOCTOU） | 检查与使用之间存在竞态窗口（如文件检查存在后瞬间被删） | 直接执行原子系统调用（如 `open()`）并捕获 `FileNotFoundError`，减少竞态 |
| 正常路径性能 | 需要两次查找或判断（如 `in` + `[]`） | Python 3.11+ 采用零开销异常表，未抛出异常时 `try` 几乎无额外开销 |
| 高频失败代价 | `if` 分支开销很低 | 构造异常和栈回溯开销高；失败率较高时慢于 LBYL 或 `.get()` |
| 适用场景 | 缺失是高频常态（优先 `.get()`），或操作带有不可逆外部副作用 | 失败属低频异常、涉及文件/网络 I/O，或基于鸭子类型的协议调用 |

## `try / except / else / finally` 控制流 { #try-except-else-finally }

### `except` 分支匹配与异常变量清理

当 `try` 块抛出异常实例 `exc` 时，解释器自上而下依次用 `isinstance(exc, Target)` 匹配，且**至多进入第一个匹配的 `except` 分支**：

1. **子类在前、父类在后**：如果把 `LookupError` 写在 `KeyError` 之前，`KeyError` 分支永远不会执行。
2. **多异常匹配**：多个异常类型用元组写成 `except (KeyError, IndexError) as exc:`。自 Python 3.14（PEP 758）起，不需要 `as` 绑定变量时，也支持省略括号直接写 `except KeyError, IndexError:`；绑定 `as exc` 时仍需加括号。
3. **异常变量作用域清理**：通过 `as exc` 绑定的变量在离开 `except` 块时会被解释器自动删除（相当于隐式执行 `del exc`），目的是切断异常对象 `__traceback__` 与当前栈帧的循环引用，避免延迟释放内存。

```python
def classify_lookup(fn) -> str:
    try:
        fn()
    except KeyError:
        return "missing_dict_key"
    except LookupError:
        return "other_lookup_error"


print(classify_lookup(lambda: {}["k"]))
print(classify_lookup(lambda: [][0]))
```

输出：

```text
missing_dict_key
other_lookup_error
```

### 用 `else` 缩小 `try` 的保护范围

`else` 块只在 `try` 块没有抛出异常（且未执行 `return`/`break`/`continue`）时运行。它的实际价值是把“可能按预期失败的步骤”与“成功后的业务处理”隔离开，防止后续代码里的缺陷被同一个 `except` 误捕。

```python
def transform_payload(data: dict[str, int]) -> int:
    return data["misspelled_internal_key"]  # 模拟服务端内部缺陷


def process_request(user_input: dict[str, int]) -> str:
    try:
        item_id = user_input["id"]  # 只保护提取用户入参这一步
    except KeyError:
        return "400 Bad Request: missing 'id'"
    else:
        return f"200 OK: {transform_payload({'id': item_id})}"


print(process_request({}))

try:
    process_request({"id": 42})
except KeyError as exc:
    print("内部缺陷未被误捕:", repr(exc))
```

输出：

```text
400 Bad Request: missing 'id'
内部缺陷未被误捕: KeyError('misspelled_internal_key')
```

### `finally` 的清理保证与控制流陷阱

无论控制流如何离开 `try` / `except` / `else`（正常结束、捕获后返回、抛出未捕获异常、执行 `return` / `break` / `continue`），`finally` 都会在真正离开之前执行。如果前面执行了 `return`，返回值会先暂存，等 `finally` 执行完再返回给调用方：

```python
def trace_execution(fail: bool) -> tuple[str, list[str]]:
    steps: list[str] = []

    def worker() -> str:
        try:
            steps.append("try")
            if fail:
                raise ValueError("boom")
            return "from_try"
        except ValueError:
            steps.append("except")
            return "from_except"
        finally:
            steps.append("finally")

    return worker(), steps


print(trace_execution(False))
print(trace_execution(True))
```

输出：

```text
('from_try', ['try', 'finally'])
('from_except', ['try', 'except', 'finally'])
```

不要在 `finally` 中写跳出该块的 `return`、`break` 或 `continue`。进入 `finally` 时可能正挂着一个等待传播的异常，如果在 `finally` 里直接 `return`，该返回值会静默覆盖并吞掉原异常。从 Python 3.14（PEP 765）起，编译器会在编译期对这类写法发出 `SyntaxWarning`：

```python
import warnings

source = """
def faulty():
    try:
        raise RuntimeError("读取失败")
    finally:
        return "已完成"
"""

with warnings.catch_warnings(record=True) as messages:
    warnings.simplefilter("always", SyntaxWarning)
    compile(source, "<example>", "exec")

print([msg.category.__name__ for msg in messages])
```

输出（Python 3.14）：

```text
['SyntaxWarning']
```

`finally` 只做资源释放或审计记录，让原异常继续向外传播：

```python
def read_value(log: list[str]) -> int:
    try:
        return int("?")
    finally:
        log.append("清理完成")


events: list[str] = []
try:
    read_value(events)
except ValueError:
    events.append("调用者收到错误")

print(events)
```

输出：

```text
['清理完成', '调用者收到错误']
```

## 重新抛出、异常链与异常注释 { #raise-raise-from }

### `raise` 的三种形式与裸 `raise`

`raise` 支持三种写法：

1. `raise ValueError("invalid id")`：抛出具体异常实例，最常用。
2. `raise ValueError`：抛出异常类，解释器会自动调用无参构造 `ValueError()`。
3. **裸 `raise`**（仅限 `except` 块内部）：原封不动地重新抛出当前正在处理的异常及其原始栈回溯。捕获异常仅仅是为了记日志、回滚状态或补充注释时，应使用裸 `raise` 而不是 `raise exc`，避免在调用栈上引入干扰性的重新抛出点。

```python
import traceback


def level_2() -> None:
    raise ValueError("root error at level_2")


def level_1() -> None:
    try:
        level_2()
    except ValueError:
        raise  # 保留指向 level_2 的完整原始栈回溯


try:
    level_1()
except ValueError as err:
    frames = [frame.name for frame in traceback.extract_tb(err.__traceback__)]
    print("调用栈函数:", frames)
```

输出：

```text
调用栈函数: ['<module>', 'level_1', 'level_2']
```

### 隐式上下文（`__context__`）与显式异常链（`raise ... from`）

Python（PEP 3134）通过 `__context__`、`__cause__` 和 `__suppress_context__` 三个属性区分异常处理中的三种传播语义：

- **隐式上下文（`raise NewError()`）**：在 `except` 或 `finally` 块中意外触发另一个异常 B 时，解释器自动设置 `B.__context__ = A`，打印回溯时会显示 `During handling of the above exception, another exception occurred:`，不会丢失最初的故障源头 A。
- **显式异常链（`raise NewError(...) from orig_exc`）**：跨架构分层转换异常时（例如把底层的 `ValueError` 或数据库错误包装成业务层的 `ConfigError`），明确声明因果关系。解释器将 `orig_exc` 写入 `__cause__` 并将 `__suppress_context__` 设为 `True`，回溯提示语变为 `The above exception was the direct cause of the following exception:`。
- **截断异常链（`raise NewError(...) from None`）**：底层异常只是内部实现细节（例如缓存键未命中）且不希望暴露给上层时，用 `from None` 把 `__cause__` 设为 `None`、把 `__suppress_context__` 设为 `True`。默认回溯格式化只输出新异常本身，同时 `__context__` 仍保留在对象中供调试器排查。

| 在 `except orig_exc:` 内的抛出写法 | `__cause__` | `__context__` | `__suppress_context__` | 回溯输出与语义 |
| :--- | :--- | :--- | :--- | :--- |
| `raise NewError()` | `None` | `orig_exc` | `False` | 输出两段栈：处理故障时引发次生故障 |
| `raise NewError() from orig_exc` | `orig_exc` | `orig_exc` | `True` | 输出两段栈：显式跨层转换并保留直接原因 |
| `raise NewError() from None` | `None` | `orig_exc` | `True` | 仅输出 `NewError` 单段栈：向外部屏蔽底层异常 |

```python
class ConfigError(Exception):
    pass


try:
    try:
        int("invalid_port")
    except ValueError as err:
        raise ConfigError("Invalid 'port'") from err
except ConfigError as exc:
    print("显式链:", type(exc.__cause__).__name__, exc.__suppress_context__)

try:
    try:
        _ = {}["internal_cache"]
    except KeyError:
        raise ConfigError("Missing 'host'") from None
except ConfigError as exc:
    print(
        "截断链:",
        exc.__cause__,
        type(exc.__context__).__name__,
        exc.__suppress_context__,
    )
```

输出：

```text
显式链: ValueError True
截断链: None KeyError True
```

### 异常注释 `add_note()`（Python 3.11+）

在批处理循环或重试逻辑中，底层函数知道数据格式不合法，但不知道当前正在处理第几条记录或哪个订单号。Python 3.11（PEP 678）为所有 `BaseException` 新增了 `exc.add_note(note: str)` 与 `exc.__notes__` 属性：外层捕获异常后可以直接追加说明再通过裸 `raise` 重抛，既不改变原异常类型和栈回溯，也会在最终回溯底部按顺序显示这些注释。

```python
def parse_amount(record: dict[str, str]) -> int:
    return int(record["amount"])


batch = [
    {"id": "ORD-101", "amount": "250"},
    {"id": "ORD-102", "amount": "N/A"},
]

try:
    for idx, item in enumerate(batch):
        try:
            parse_amount(item)
        except ValueError as err:
            err.add_note(f"batch index={idx}, order_id={item['id']}")
            raise
except ValueError as caught:
    print("异常类型:", type(caught).__name__)
    print("附带注释:", caught.__notes__)
```

输出：

```text
异常类型: ValueError
附带注释: ['batch index=1, order_id=ORD-102']
```

## 自定义业务异常、断言与警告

### 模块化异常层级与结构化上下文

编写可复用的库、SDK 或服务端模块时，常见做法是为整个包定义一个统一的根异常基类（直接继承 `Exception`），再让具体业务错误继承该基类（类似 `urllib.error.URLError` 或 `requests.exceptions.RequestException`）。这样调用方既可以按具体子类做分支处理（如遇到限流后按等待时间重试），也可以用根异常一次性捕获该模块抛出的所有业务错误，不会误捕 `TypeError` 等代码缺陷。

自定义异常应把错误码、请求 ID、重试秒数等字段保存为实例属性，避免让上层去解析扁平字符串：

```python
class PaymentSDKError(Exception):
    """支付 SDK 根异常基类。"""

    def __init__(self, message: str, *, error_code: str, request_id: str) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.request_id = request_id

    def __str__(self) -> str:
        return f"[{self.error_code}] {self.message} (req_id={self.request_id})"


class RateLimitExceededError(PaymentSDKError):
    def __init__(self, message: str, *, request_id: str, retry_after: float) -> None:
        super().__init__(
            message,
            error_code="RATE_LIMIT_EXCEEDED",
            request_id=request_id,
        )
        self.retry_after = retry_after


try:
    raise RateLimitExceededError(
        "Too many payment requests",
        request_id="req-9981",
        retry_after=2.5,
    )
except PaymentSDKError as exc:
    print(exc)
    print(exc.error_code, isinstance(exc, RateLimitExceededError), getattr(exc, "retry_after", None))
```

输出：

```text
[RATE_LIMIT_EXCEEDED] Too many payment requests (req_id=req-9981)
RATE_LIMIT_EXCEEDED True 2.5
```

### `assert` 语句的适用边界

`assert condition, message` 在语义上等价于：

```python
if __debug__:
    if not condition:
        raise AssertionError(message)
```

不要用 `assert` 校验用户输入、外部配置或权限控制：

1. **优化模式下会被移除**：使用 `python -O` / `python -OO` 或设置 `PYTHONOPTIMIZE=1` 启动时，`__debug__` 为 `False`，编译器会直接跳过所有 `assert` 语句。如果用 `assert user.is_admin` 做鉴权，开启优化后权限检查将完全失效。
2. **缺少业务语义**：`AssertionError` 用于表明程序内部不变量遭到破坏（即代码本身有缺陷）；外部数据校验应显式编写 `if ...: raise ValueError(...)` 或 `PermissionError(...)`。

### 警告机制（`warnings` 模块）

当需要提醒调用方注意废弃接口或次优配置、但又不必中止程序时，使用标准库 `warnings`：

- `warnings.warn(message, category=UserWarning, stacklevel=2)`：将 `stacklevel` 设为 `2`（而非默认的 `1`），可以让警告指向调用该函数的业务代码行，而不是指向库函数内部的 `warn()` 这一行。
- Python 3.13+（PEP 702）新增了 `@warnings.deprecated("...")` 装饰器，同时供静态类型检查器提示废弃并在运行时发出 `DeprecationWarning`。
- `warnings.filterwarnings(...)` 与上下文管理器 `warnings.catch_warnings(record=True)` 可按类别将警告设为 `"ignore"`、`"always"` 或 `"error"`（在测试与 CI 中常将特定警告升级为异常，及早清理废弃调用）。

```python
import warnings


@warnings.deprecated("legacy_connect() is deprecated, use connect_v2() instead")
def legacy_connect(host: str) -> str:
    return f"connected:{host}"


with warnings.catch_warnings(record=True) as recorded:
    warnings.simplefilter("always", DeprecationWarning)
    result = legacy_connect("127.0.0.1")

print(result)
print(recorded[0].category.__name__, "->", recorded[0].message)
```

输出：

```text
connected:127.0.0.1
DeprecationWarning -> legacy_connect() is deprecated, use connect_v2() instead
```

## 多项失败与异常组 { #exceptiongroup-except }

### 为什么并发与批量任务需要 `ExceptionGroup`

同步单调用栈在任意时刻只向上抛出一个异常，但并发或批量操作经常同时产生多个独立失败：

- `asyncio.TaskGroup`（Python 3.11+）同时调度多个网络请求，任务 A 超时、任务 B 连接被拒；
- 关闭连接池或执行多节点回滚时，多个释放动作各自抛出 I/O 错误；
- 表单校验一次检查全部字段，需要把所有字段的错误一起返回给调用方。

为此，Python 3.11（PEP 654）引入了 `ExceptionGroup`、`BaseExceptionGroup` 与 `except*` 语法。

### `ExceptionGroup` 与 `BaseExceptionGroup`

异常组把多个异常组织成树状层次（子元素既可以是单个异常，也可以是嵌套的异常组）：

- **`ExceptionGroup(message, exceptions)`**：继承自 `Exception`，只能包含 `Exception` 子类实例，可被普通 `except Exception:` 捕获。
- **`BaseExceptionGroup(message, exceptions)`**：直接继承 `BaseException`，可以包含 `KeyboardInterrupt`、`SystemExit` 等信号。若传入的子异常全部是 `Exception` 子类，构造时会自动返回 `ExceptionGroup` 实例。

```python
eg = ExceptionGroup(
    "microservice batch failure",
    [
        TimeoutError("Auth service timed out"),
        ValueError("Invalid token payload"),
        ExceptionGroup("DB cluster errors", [ConnectionError("Primary node down")]),
    ],
)

print(isinstance(eg, Exception), len(eg.exceptions))
```

输出：

```text
True 3
```

### `except*` 语法与匹配规则

`except*` 专门用于按类型拆分并消费异常组，它与传统 `except` 的关键区别如下：

| 对比维度 | 传统 `except Target as e:` | 异常组 `except* Target as eg:` |
| :--- | :--- | :--- |
| 分支进入次数 | 至多进入一个分支（首个匹配即结束） | 按顺序依次进入所有匹配分支，每个分支切走匹配自身类型的子异常 |
| `as` 绑定对象 | 单个异常实例 `e` | 过滤后的 `ExceptionGroup`（或 `BaseExceptionGroup`），即使只命中单个普通异常也会包装成异常组 |
| 未匹配异常去向 | 进入某个分支后即视为处理完成 | 所有 `except*` 执行完后，未认领的剩余子异常自动重组为新异常组继续向上抛出 |

```python
handled: list[str] = []

try:
    try:
        raise ExceptionGroup(
            "task_group_errors",
            [
                TimeoutError("rpc 1 timeout"),
                ValueError("bad param"),
                TimeoutError("rpc 2 timeout"),
                KeyError("unhandled key"),
            ],
        )
    except* TimeoutError as eg_timeout:
        handled.append(f"timeouts={len(eg_timeout.exceptions)}")
    except* ValueError as eg_val:
        handled.append(f"values={len(eg_val.exceptions)}")
except ExceptionGroup as remaining:
    print("已处理:", handled)
    print("剩余未处理:", [type(e).__name__ for e in remaining.exceptions])
```

输出：

```text
已处理: ['timeouts=2', 'values=1']
剩余未处理: ['KeyError']
```

与普通 `except` 一样，Python 3.14（PEP 758）也允许在不带 `as` 时省略多异常括号，如 `except* TimeoutError, ValueError:`。

需要注意一条语法限制：**Python 编译器禁止在 `except*` 块中使用跳出该块的 `return`、`break` 或 `continue`**（编写会直接触发 `SyntaxError`）。因为同一个异常组可能需要依次经过多个 `except*` 分支并重抛未匹配部分，提前跳出会截断后续分支与剩余异常。

### 编程式拆分：`subgroup()` 与 `split()`

如果需要以代码逻辑过滤或切分异常组，可以直接使用保持原嵌套结构与元数据的两个方法：

- `eg.subgroup(condition)`：传入异常类型、类型元组或谓词函数 `Callable[[BaseException], bool]`，返回仅含匹配项的子异常组；无匹配项时返回 `None`。
- `eg.split(condition)`：返回二元组 `(matched, rest)`，分别对应匹配部分和未匹配部分（为空则对应位置为 `None`）。`except*` 的底层匹配逻辑即基于 `split()`。

```python
eg = ExceptionGroup("mixed", [ValueError("v1"), TypeError("t1"), ValueError("v2")])
val_group, rest_group = eg.split(ValueError)

print("ValueError 数量:", len(val_group.exceptions) if val_group else 0)
print("其余异常:", [type(e).__name__ for e in rest_group.exceptions] if rest_group else [])
```

输出：

```text
ValueError 数量: 2
其余异常: ['TypeError']
```

## 习题

??? question "习题 1：结合 `add_note()` 与显式异常链构建端口配置解析器"

    定义自定义异常 `ConfigParseError(Exception)`，并编写函数 `load_service_ports(raw_config: dict[str, list[str]]) -> dict[str, list[int]]`：

    1. 遍历每个服务名 `service` 及其端口字符串列表 `port_strs`，将端口转为整数并校验 `1 <= port <= 65535`（越界时抛出 `ValueError`）。
    2. 当转换或范围校验触发 `ValueError` 时，先在该 `ValueError` 上用 `add_note()` 附加 `"service=<service>, index=<idx>, raw=<raw_p>"`，再用 `raise ConfigParseError(...) from err` 建立显式异常链抛出。

    ??? note "参考解答"

        在内层捕获 `ValueError`，把定位信息通过 `add_note()` 附加在根因异常上，再转换为领域异常 `ConfigParseError`。成功解析后的追加操作放在 `else` 块中，保持 `try` 范围最小。

        ```python
        class ConfigParseError(Exception):
            pass


        def load_service_ports(raw_config: dict[str, list[str]]) -> dict[str, list[int]]:
            parsed: dict[str, list[int]] = {}
            for service, port_strs in raw_config.items():
                ports: list[int] = []
                for idx, raw_p in enumerate(port_strs):
                    try:
                        port = int(raw_p)
                        if not (1 <= port <= 65535):
                            raise ValueError(f"Port {port} out of range")
                    except ValueError as err:
                        err.add_note(f"service={service}, index={idx}, raw={raw_p}")
                        raise ConfigParseError(
                            f"Failed to load ports for {service}"
                        ) from err
                    else:
                        ports.append(port)
                parsed[service] = ports
            return parsed


        print(load_service_ports({"web": ["80", "443"]}))

        try:
            load_service_ports({"api": ["8080", "70000"]})
        except ConfigParseError as exc:
            print("外层异常:", exc)
            print("根因类型:", type(exc.__cause__).__name__)
            print("根因注释:", exc.__cause__.__notes__)
        ```

        输出：

        ```text
        {'web': [80, 443]}
        外层异常: Failed to load ports for api
        根因类型: ValueError
        根因注释: ['service=api, index=1, raw=70000']
        ```

??? question "习题 2：用 `ExceptionGroup` 与 `except*` 收集并汇总表单错误"

    实现两个函数：

    1. `validate_user_form(form: dict[str, object]) -> None`：依次检查 `"username"`（必填且为 `str`）和 `"age"`（必填、为 `int` 且 `>= 0`；注意排除 `bool`），把所有发现的 `KeyError`、`TypeError`、`ValueError` 收集起来；若存在任何错误，统一抛出 `ExceptionGroup("form_validation_failed", errors)`。
    2. `summarize_form_errors(form: dict[str, object]) -> dict[str, int]`：调用 `validate_user_form(form)`，用 `except*` 分别统计三类异常的数量，返回 `{"missing": ..., "type": ..., "value": ...}`。

    ??? note "参考解答"

        `bool` 是 `int` 的子类，校验整数时需排除 `isinstance(age, bool)`。`summarize_form_errors` 利用 `except*` 会依次命中多个分支的特点分别计数，且不在 `except*` 内写 `return`。

        ```python
        def validate_user_form(form: dict[str, object]) -> None:
            errors: list[Exception] = []

            if "username" not in form:
                errors.append(KeyError("username"))
            elif not isinstance(form["username"], str):
                errors.append(TypeError("username must be str"))

            if "age" not in form:
                errors.append(KeyError("age"))
            else:
                age = form["age"]
                if isinstance(age, bool) or not isinstance(age, int):
                    errors.append(TypeError("age must be int"))
                elif age < 0:
                    errors.append(ValueError("age must be non-negative"))

            if errors:
                raise ExceptionGroup("form_validation_failed", errors)


        def summarize_form_errors(form: dict[str, object]) -> dict[str, int]:
            counts = {"missing": 0, "type": 0, "value": 0}
            try:
                validate_user_form(form)
            except* KeyError as eg:
                counts["missing"] = len(eg.exceptions)
            except* TypeError as eg:
                counts["type"] = len(eg.exceptions)
            except* ValueError as eg:
                counts["value"] = len(eg.exceptions)
            return counts


        print(summarize_form_errors({"age": -5}))
        print(summarize_form_errors({"username": 123, "age": True}))
        ```

        输出：

        ```text
        {'missing': 1, 'type': 0, 'value': 1}
        {'missing': 0, 'type': 2, 'value': 0}
        ```

??? question "习题 3：修复 `try / except / else / finally` 中的两处控制流问题"

    下面函数有两处缺陷：一是把 `formatter(raw_val)` 放进了 `try` 块，导致 `formatter` 自身抛出的 `KeyError` 被误当成 `store` 缺键；二是在 `finally` 中写了 `return`，吞掉了 `formatter` 抛出的未捕获异常。请写出修正版 `safe_fetch_and_format`。

    ```python
    def buggy_fetch_and_format(store, key, formatter, audit_log):
        try:
            raw_val = store[key]
            result = formatter(raw_val)
        except KeyError:
            result = "DEFAULT"
        finally:
            audit_log.append("DONE")
            return result
    ```

    ??? note "参考解答"

        将 `formatter(raw_val)` 移到 `else` 分支中，使 `except KeyError` 只守护 `store[key]` 查找；同时移除 `finally` 里的 `return`，只保留日志记录，让内部错误正常向外传播。

        ```python
        from collections.abc import Callable


        def safe_fetch_and_format(
            store: dict[str, str],
            key: str,
            formatter: Callable[[str], str],
            audit_log: list[str],
        ) -> str:
            try:
                raw_val = store[key]
            except KeyError:
                return "DEFAULT"
            else:
                return formatter(raw_val)
            finally:
                audit_log.append("DONE")


        log: list[str] = []
        data = {"k1": "hello"}
        print(safe_fetch_and_format(data, "missing", str.upper, log), log)

        try:
            safe_fetch_and_format(data, "k1", lambda v: {}[v], log)
        except KeyError as exc:
            print("formatter 内部异常正常抛出:", repr(exc), log)
        ```

        输出：

        ```text
        DEFAULT ['DONE']
        formatter 内部异常正常抛出: KeyError('hello') ['DONE', 'DONE']
        ```

## 参考资料

- [Python 官方文档 — 内置异常与异常层级](https://docs.python.org/3/library/exceptions.html)
- [Python 官方文档 — 错误和异常教程](https://docs.python.org/3/tutorial/errors.html)
- [Python 官方文档 — `warnings` 警告控制](https://docs.python.org/3/library/warnings.html)
- [PEP 3134 — Exception Chaining and Embedded Tracebacks](https://peps.python.org/pep-3134/)
- [PEP 654 — Exception Groups and `except*`](https://peps.python.org/pep-0654/)
- [PEP 765 — Disallow `return`/`break`/`continue` that exit a `finally` block](https://peps.python.org/pep-0765/)
