# 调试、计时与性能分析

本文介绍 Python 的故障定位方法、交互式与事后调试（`breakpoint()` 与 `pdb`）、进程卡死与原生崩溃排查（`faulthandler`）、微基准计时（`timeit`）、CPU 剖析（`cProfile`、`sys.monitoring`、采样火焰图）以及内存快照差分（`tracemalloc`）。标准库示例基于 Python 3.12–3.14（包含 Python 3.12 的 `sys.monitoring` 与 Python 3.14 的 `pdb -p`、`faulthandler.dump_c_stack()`）；采样与原生内存剖析小节涉及可选第三方工具 `py-spy`、`scalene` 与 `memray`。

## 先测量再判断：发现意外的重复调用

程序变慢时，应先区分是单次计算成本过高，还是同一操作被意外重复执行。计时只能说明整体耗时变化，函数级剖析还能直接暴露调用次数和时间分布：

```python
import cProfile
import pstats


def parse(row: str) -> int:
    return int(row)


rows = ["10", "0", "3"] * 100
profiler = cProfile.Profile()
profiler.enable()
total = sum(parse(x) for x in rows if parse(x) > 0)
profiler.disable()

stats = pstats.Stats(profiler).stats
calls = sum(data[1] for key, data in stats.items() if key[2] == "parse")
print(total, calls)
```

输出：

```text
1300 500
```

300 行数据产生了 500 次 `parse` 调用：筛选条件执行了 300 次，通过筛选的 200 行在求和表达式里又被转换了一次。改写为先做一次惰性映射 `values = map(parse, rows)`，再计算 `sum(v for v in values if v > 0)`，调用次数降为 300，结果仍为 `1300`。实际加速幅度应在关闭分析器后再单独计时测量。

## 缩小失败范围与定位根因

### 自底向上阅读 Traceback 与异常链

面对几十行的调用栈（Traceback），只看最后一行错误消息往往难以找到真正原因。有效的阅读顺序是**自底向上，穿过框架代码，沿异常链追到起点**：

1. **先看最底部触发点**：确认异常类型与错误消息，再向上找到第一个属于自己业务代码的栈帧（先跳过 `fastapi`、`sqlalchemy`、`pydantic` 等库的转发层）；
2. **向上回溯调用上下文**：确认非法参数或 `None` 是从哪一层传入的，而不是在最底层草率补一个 `if x is None: return` 掩盖问题；
3. **核对异常链（PEP 3134）**：Python 异常对象通过以下属性保留多层因果关系：
   - `__cause__`（显式因果链）：由 `raise NewError(...) from orig_err` 写入，Traceback 中提示 `The above exception was the direct cause of the following exception:`，原始根因通常在链条顶端；
   - `__context__`（隐式上下文链）：在 `except` 分支处理旧异常时意外抛出新异常，Python 自动将旧异常挂到 `__context__`，Traceback 中提示 `During handling of the above exception, another exception occurred:`；
   - `__suppress_context__`：使用 `raise NewError(...) from None` 时仅隐藏 `__context__` 的打印输出，对象上的 `__context__` 属性仍然保留，供调试器检查。

下面的示例对比显式链与隐式链，并沿异常链回溯到最原始的根因异常：

```python
import traceback


class ConfigLoadError(RuntimeError):
    """对外暴露的配置加载异常。"""


def parse_port(raw: str) -> int:
    return int(raw)


def load_service_config(raw_port: str) -> int:
    try:
        return parse_port(raw_port)
    except ValueError as err:
        # 显式链接原始异常，保留 __cause__
        raise ConfigLoadError(f"服务端口配置非法: {raw_port!r}") from err


def broken_fallback_handler(raw_port: str) -> int:
    try:
        return parse_port(raw_port)
    except ValueError:
        # 在异常处理期间触发新错误，Python 自动记录 __context__
        return 100 // 0


def root_cause(exc: BaseException) -> BaseException:
    current = exc
    seen: set[int] = set()
    while id(current) not in seen:
        seen.add(id(current))
        nxt = current.__cause__ or current.__context__
        if nxt is None:
            return current
        current = nxt
    return current


for fn, arg in [(load_service_config, "not-a-number"), (broken_fallback_handler, "bad")]:
    try:
        fn(arg)
    except Exception as exc:
        formatted = "".join(traceback.format_exception(exc))
        marker = next(
            (line for line in formatted.splitlines() if "above exception" in line),
            "",
        )
        print(
            type(exc).__name__,
            "cause=", type(exc.__cause__).__name__ if exc.__cause__ else None,
            "context=", type(exc.__context__).__name__ if exc.__context__ else None,
            "root=", type(root_cause(exc)).__name__,
        )
        print("  ", marker)
```

输出：

```text
ConfigLoadError cause= ValueError context= ValueError root= ValueError
   The above exception was the direct cause of the following exception:
ZeroDivisionError cause= None context= ValueError root= ValueError
   During handling of the above exception, another exception occurred:
```

### 二分排查：`git bisect` 与数据二分

当回归缺陷出现在数百次历史提交之间，或一段较长的数据处理流水线结果异常时，逐项排查效率很低，可以直接按 `O(log n)` 二分缩小范围：

- **提交历史二分（`git bisect`）**：假设 200 次提交前测试通过，当前 `HEAD` 失败。只要有一条能用退出码 `0`（正常）与非 `0`（复现缺陷）判定结果的命令，Git 最多 8 轮就能定位到引入问题的提交：

```sh
git bisect start
git bisect bad HEAD
git bisect good v1.4.0

# 交给测试命令自动二分（pytest 通过返回 0，失败返回非 0）
git bisect run uv run pytest tests/test_billing.py -k test_rounding_edge

# 定位完成后退出二分状态并恢复分支
git bisect reset
```

- **数据与逻辑二分**：处理批量 CSV 或长计算链出错时，先切分前半与后半输入定位到触发异常的单条记录；在函数内部则在中点核对中间不变量，把排查范围迅速压缩到十几行代码。

### 构建最小可复现示例（MRE）

无论是自行定位复杂问题还是向开源库提交 Issue，构造**最小可复现示例（MRE, Minimal Reproducible Example）**都很有效——剥离无关代码的过程中，问题根源往往会直接显现：

| 原则 | 具体做法 | 反面示例 |
| :--- | :--- | :--- |
| Minimal（最小化） | 持续删除与缺陷无关的模块、字段、装饰器和日志，直到再删一行就不再复现 | 贴出整个 300 行的业务视图类 |
| Complete（完整性） | 单文件自包含，含完整 `import`、输入样本与复现步骤，复制即可运行 | 缺少类定义或依赖未给出的外部变量 |
| Reproducible（确定性） | 固定随机种子 `random.seed(42)`、固定时间与时区，消除并发偶发因素 | “偶尔会报错，重试几次有时能过” |
| Isolated（去外部依赖） | 用内存字典、SQLite `:memory:` 或静态 JSON 替代线上数据库和 HTTP 接口 | 必须连接公司内网环境才能执行 |

## 断点调试与 `pdb` { #breakpoint-pdb }

当状态在某个分支悄然偏离预期时，在违规发生前停下来检查变量、调用栈和下一条待执行语句，比反复加减 `print()` 更直接。

### `breakpoint()` 与 `PYTHONBREAKPOINT`

从 Python 3.7（PEP 553）起，内置函数 `breakpoint()` 替代了冗长的 `import pdb; pdb.set_trace()`。它底层调用 `sys.breakpointhook(*args, **kwargs)`，并可通过环境变量 `PYTHONBREAKPOINT` 在不修改代码的前提下切换行为：

| `PYTHONBREAKPOINT` 取值 | 运行时行为 | 适用场景 |
| :--- | :--- | :--- |
| 未设置或空字符串 | 调用标准库 `pdb.set_trace()` | 本地零依赖交互调试 |
| `0` | 禁用所有 `breakpoint()`（直接空操作返回） | CI 或自动化脚本，防止遗留断点阻塞进程 |
| `ipdb.set_trace` | 启动支持语法高亮与补全的 `ipdb` | 已安装 `ipdb` 的本地开发 |
| `pudb.set_trace` | 启动终端全屏交互界面 `pudb` | SSH 远程终端排查复杂状态 |
| `mymod.custom_hook` | 导入并调用自定义可调用对象 | 定制化远程调试或审计钩子 |

```sh
# 临时禁用代码中的全部 breakpoint()
PYTHONBREAKPOINT=0 uv run pytest

# 不改源码直接切换为 ipdb
PYTHONBREAKPOINT=ipdb.set_trace uv run python app.py
```

不要把 `breakpoint()` 或 `pdb.set_trace()` 提交进仓库。建议在 `pyproject.toml` 的 Ruff 规则中启用 `T100`（`flake8-debugger`，参见[代码规范、格式化与 Ruff](05-linting-and-formatting.md)），在提交前与 CI 中自动拦截遗留断点。

### 常用 `pdb` 命令速查

进入 `(Pdb)` 提示符后，直接按回车会重复上一条命令。日常高频命令如下：

| 命令（缩写） | 完整写法与示例 | 作用 |
| :--- | :--- | :--- |
| `n` | `next` | 单步越过（Step Over）：执行当前行，不进入子函数 |
| `s` | `step` | 单步步入（Step Into）：进入当前行调用的第一个 Python 函数 |
| `c` | `continue` | 继续运行直到下一个断点或程序结束 |
| `r` | `return` | 执行直到当前函数即将返回（误步入库函数时快速跳出） |
| `unt [lineno]` | `until 85` | 运行至行号大于等于指定值（用于跳过循环剩余迭代） |
| `w` | `where` | 打印完整调用栈（`>` 指向当前栈帧） |
| `u` / `d` | `up` / `down` | 在调用栈中向上（调用方）或向下（被调用方）切换栈帧 |
| `l` / `ll` | `list` / `longlist` | `l` 查看当前行附近 11 行；`ll` 查看当前函数完整源码 |
| `p expr` / `pp expr` | `p user.id` / `pp payload` | 求值并打印表达式；`pp` 用 `pprint` 格式化嵌套容器 |
| `b file:line, cond` | `b billing.py:42, amount < 0` | 条件断点：仅在条件为真时暂停，适合循环排错 |
| `cl [bp_num]` | `clear 1` | 清除指定编号（或全部）断点 |
| `interact` | `interact` | 在当前栈帧命名空间进入完整交互式 REPL，`Ctrl-D` 返回 `(Pdb)` |
| `q` | `quit` | 中止程序并退出调试器 |

如果局部变量恰好与 `pdb` 命令重名（例如变量名为 `c`、`n` 或 `s`），直接输入 `c` 会执行 `continue`；加上感叹号前缀 `!c` 或使用 `p c` 即可作为 Python 表达式求值。

### 事后调试与 Python 3.14 进程附加

有些错误在程序运行数分钟后才触发，提前打断点单步跟踪成本太高。**事后调试（Post-Mortem Debugging）**让程序全速运行，直到抛出未捕获异常时停在崩溃瞬间的栈帧，保留现场全部局部变量：

```sh
# -c continue 全速启动，遇到未捕获异常后自动进入 (Pdb) 现场
python -m pdb -c continue scripts/etl_job.py

# pytest 在首条失败用例处立即停下并进入 pdb
uv run pytest --pdb -x
```

在交互式 REPL 刚出现未捕获异常后，执行 `import pdb; pdb.pm()` 即可进入刚发生的 `sys.last_exc` 现场；在自定义异常处理钩子中则可调用 `pdb.post_mortem(exc.__traceback__)`。

在 Python 3.14 中，`pdb` 新增了两项实用能力：

- **附加到运行中进程（PEP 768）**：执行 `python -m pdb -p <pid>` 可直接附加到正在运行的 Python 3.14 进程进行交互调试（底层基于 `sys.remote_exec()`），无需提前插桩或重启服务。若生产环境希望禁止外部附加，可在启动时传入 `-X disable-remote-debug` 或设置环境变量 `PYTHON_DISABLE_REMOTE_DEBUG=1`。
- **低开销 `sys.monitoring` 后端**：除默认的 `settrace` 后端外，`pdb` 支持 `pdb.set_default_backend("monitoring")`（或 `pdb.Pdb(backend="monitoring")`），利用 PEP 669 监听机制降低单步调试时的执行损耗，并支持通过 `colorize=True` 启用源码高亮。

下面的非阻塞示例展示了事后调试底层如何沿 `exc.__traceback__` 的 `tb_next` 链表提取最深崩溃栈帧的局部变量，以及 `sys.breakpointhook` 如何被自定义接管：

```python
import sys


def capture_crash_locals(fn, *args) -> dict[str, object]:
    """沿 tb_next 走到异常触发的最底层栈帧并提取局部变量快照。"""
    try:
        fn(*args)
    except Exception as exc:
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        return {
            "exception": type(exc).__name__,
            "function": tb.tb_frame.f_code.co_name if tb else "",
            "lineno": tb.tb_lineno if tb else -1,
            "locals": dict(tb.tb_frame.f_locals) if tb else {},
        }
    return {}


def compute_unit_price(total_cents: int, quantity: int) -> float:
    discount = 0.9
    adjusted = total_cents * discount
    return adjusted / quantity


print("事后快照:", capture_crash_locals(compute_unit_price, 1000, 0))

hook_events: list[tuple[tuple[object, ...], dict[str, object]]] = []
original_hook = sys.breakpointhook
try:
    sys.breakpointhook = lambda *a, **kw: hook_events.append((a, kw))
    breakpoint("check-order", order_id=42)
finally:
    sys.breakpointhook = original_hook

print("拦截到的 breakpoint 调用:", hook_events)
```

输出（`lineno` 随文件行号变化）：

```text
事后快照: {'exception': 'ZeroDivisionError', 'function': 'compute_unit_price', 'lineno': 24, 'locals': {'total_cents': 1000, 'quantity': 0, 'discount': 0.9, 'adjusted': 900.0}}
拦截到的 breakpoint 调用: [(('check-order',), {'order_id': 42})]
```

## 进程卡死与原生崩溃排查：`faulthandler`

标准 Python 异常与 `pdb` 有两类无法覆盖的场景：

1. **C/C++/Rust 扩展触发致命信号**：发生段错误（`SIGSEGV`）、总线错误（`SIGBUS`）或 `SIGABRT` 时，进程会被操作系统立即终止，`try...except` 根本没有机会运行；
2. **多线程死锁或同步 I/O 永久阻塞**：进程既不退出也不输出日志，CPU 占用接近 `0%`，无法从外部看出各线程卡在何处。

标准库 `faulthandler` 完全由异步信号安全的 C 代码实现，专门用于这两类问题：

| 启用方式 / API | 触发机制 | 适用场景 |
| :--- | :--- | :--- |
| `python -X faulthandler app.py` 或 `PYTHONFAULTHANDLER=1` | 解释器启动即开启致命信号捕获 | 建议线上服务与 CI 默认开启，无常规运行开销 |
| `faulthandler.enable(file=sys.stderr, all_threads=True)` | 代码内拦截 `SIGSEGV`、`SIGFPE`、`SIGABRT`、`SIGBUS`、`SIGILL` | 排查 NumPy、C 扩展或 CFFI 引发的底层崩溃 |
| `faulthandler.dump_traceback_later(timeout, repeat=False, file=...)` | 后台 C 看门狗线程计时，超时未取消则转储全部线程栈 | 诊断接口卡死、死锁、测试挂起（配合 `cancel_dump_traceback_later()`） |
| `faulthandler.register(signal.SIGUSR1, all_threads=True)` | 仅 POSIX（Linux/macOS）：执行 `kill -USR1 <pid>` 即时打印全线程栈 | 线上服务不重启、无侵入抓取卡死现场 |

从 Python 3.14 起，在支持的平台上 `faulthandler.enable(..., c_stack=True)` 默认还会附带打印 C 层调用栈，并新增了 `faulthandler.dump_c_stack()` 用于手动转储当前线程的 C 栈，便于直接判断原生扩展崩溃点。

使用 `faulthandler` 需注意：**`file` 参数必须具备真实操作系统文件描述符（`.fileno()`）**。因为它在崩溃信号处理器里直接调用底层 `write()` 系统调用，传入纯内存的 `io.StringIO()` 会抛出 `io.UnsupportedOperation: fileno`。应传入 `sys.stderr`、普通磁盘文件或 `tempfile.TemporaryFile()`。

下面演示手动转储全部线程调用栈，以及使用 `dump_traceback_later()` 捕获阻塞任务的位置：

```python
import faulthandler
import tempfile
import threading
import time


def slow_worker(stop_event: threading.Event) -> None:
    stop_event.wait(timeout=1.0)


# 1. 手动转储全线程调用栈
with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as tmp:
    stop = threading.Event()
    worker = threading.Thread(target=slow_worker, args=(stop,), name="BlockedWorker")
    worker.start()
    try:
        time.sleep(0.02)
        faulthandler.dump_traceback(file=tmp, all_threads=True)
        tmp.flush()
        tmp.seek(0)
        dump_text = tmp.read()
    finally:
        stop.set()
        worker.join()

print("包含当前线程:", "Current thread" in dump_text)
print("包含阻塞子线程:", "slow_worker" in dump_text)


# 2. 看门狗超时自动转储卡住的任务位置
def stalled_task() -> None:
    time.sleep(0.12)


with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as watchdog_log:
    faulthandler.dump_traceback_later(timeout=0.05, repeat=False, file=watchdog_log)
    try:
        stalled_task()
    finally:
        faulthandler.cancel_dump_traceback_later()

    watchdog_log.flush()
    watchdog_log.seek(0)
    watchdog_output = watchdog_log.read()

first_line = watchdog_output.splitlines()[0]
print("看门狗首行:", first_line)
print("定位到阻塞函数:", "stalled_task" in watchdog_output)
```

输出：

```text
包含当前线程: True
包含阻塞子线程: True
看门狗首行: Timeout (0:00:00.050000)!
定位到阻塞函数: True
```

## 微基准计时：`timeit`

### 为什么单次 `time.time()` 不可靠

随手写一段 `t0 = time.time(); do_something(); print(time.time() - t0)` 来比较代码快慢，结果通常失真，原因有四点：

1. **墙钟跳变**：`time.time()` 读取系统墙钟，受 NTP 校时影响可能跳变甚至倒退；测量耗时应使用单调高分辨率时钟 `time.perf_counter()`（也是 `timeit` 的默认计时器）。
2. **调度噪声与缓存冷热**：后台任务抢占、CPU 频率升降以及缓存状态会让单次运行出现数倍波动。
3. **Python 3.11+ 自适应特化预热（PEP 659）**：CPython 会在字节码执行几十次后动态特化热点指令（Inline Caching）。跳过预热直接测单次耗时，反映的是未特化的冷态开销。
4. **偶发 GC 干扰**：某次调用恰好触发分代垃圾回收，会产生明显的毫秒级毛刺。

### 取最小值（`min`）、控制变量与 GC 开关

在微基准测试中，操作系统中断、时间片切换和缓存驱逐只会让代码跑得**更慢**，不会让 CPU 凭空加速。因此 `timeit` 官方文档建议在多轮重复测量后优先参考**最小值 `min(results)`**，它最接近代码自身在无干扰条件下的真实下界耗时；中位数和最大值则用来辅助观察尾延迟与波动程度。

设计微基准时还应注意三点：

- **分离数据准备与计时主体**：避免把造数据算入主体耗时，也不要在多轮计时中重复消费同一个已耗尽的迭代器。
- **留意 `timeit` 默认禁用 GC**：`timeit` 执行计时循环前会调用 `gc.disable()` 以消除无关 GC 尖刺。如果对比的方案之一会大量创建带循环引用的临时对象，禁用 GC 会掩盖其回收成本，此时应在 `setup` 中显式加上 `gc.enable()` 做对照。
- **测试多个输入规模 `N`**：同时测量小规模与较大规模（如 `N=200` 与 `N=4000`），避免被小规模下的常数开销误导复杂度判断。

### 命令行与代码内 `timeit.repeat()` 对比

命令行快速做对比测试（`-s` 指定一次性初始化代码，`-n` 指定每轮循环次数，`-r` 指定重复轮数；省略 `-n` 时自动挑选总耗时不少于 `0.2s` 的次数）：

```sh
# 对比 list 线性扫描 O(n) 与 set 哈希查找 O(1)
python -m timeit -s "data = list(range(10000))" "9999 in data"
python -m timeit -s "data = set(range(10000))"  "9999 in data"
```

在代码内编写带预热和多规模对照的微基准辅助函数：

```python
import statistics
import timeit


def benchmark_us(
    stmt: str,
    setup: str = "pass",
    *,
    number: int = 2000,
    repeat: int = 5,
    globals_ns: dict[str, object] | None = None,
) -> tuple[float, float]:
    """先预热 1 轮，再测 repeat 轮，返回 (单次最小耗时_微秒, 单次中位耗时_微秒)。"""
    timer = timeit.Timer(stmt=stmt, setup=setup, globals=globals_ns)
    timer.timeit(number=max(100, number // 10))
    samples = timer.repeat(repeat=repeat, number=number)
    per_call_us = [(sec / number) * 1_000_000 for sec in samples]
    return min(per_call_us), statistics.median(per_call_us)


for n in (200, 4000):
    list_data = list(range(n))
    set_data = set(list_data)
    target = n - 1

    list_min, _ = benchmark_us(
        "target in list_data",
        number=500,
        repeat=5,
        globals_ns={"list_data": list_data, "target": target},
    )
    set_min, _ = benchmark_us(
        "target in set_data",
        number=5000,
        repeat=5,
        globals_ns={"set_data": set_data, "target": target},
    )
    print(f"N={n:<4d} list={list_min:6.3f} us | set={set_min:6.4f} us | speedup={list_min / set_min:6.1f}x")

chunks = [f"item-{i}" for i in range(500)]
join_min, join_med = benchmark_us("''.join(chunks)", number=500, globals_ns={"chunks": chunks})
print(f"''.join(500 chunks): min={join_min:.2f} us, median={join_med:.2f} us")
```

示例输出（具体数值随机器与负载不同）：

```text
N=200  list= 0.892 us | set=0.0156 us | speedup=  57.2x
N=4000 list=17.420 us | set=0.0161 us | speedup=1082.0x
''.join(500 chunks): min=2.95 us, median=3.02 us
```

## CPU 性能剖析：`cProfile`、`sys.monitoring` 与采样火焰图

### 确定性函数级剖析：`cProfile` 与 `pstats`

标准库 `cProfile` 是用 C 实现的确定性剖析器，记录每次 Python 函数调用与返回的次数和耗时。命令行既可直接按累计时间排序输出，也可导出 `.prof` 文件供可视化工具（如 `snakeviz`）交互查看：

```sh
# 按累计耗时排序打印函数统计
python -m cProfile -s cumtime scripts/report_builder.py

# 保存二进制剖析结果，后续交由可视化工具分析
python -m cProfile -o out.prof scripts/report_builder.py
```

解读 `pstats` 报表时，关键是区分 `tottime` 与 `cumtime`：

| 列名 | 含义 | 用途 |
| :--- | :--- | :--- |
| `ncalls` | 调用总次数；出现 `15/1` 时，斜杠前是总调用次数，斜杠后是原始非递归调用次数 | 发现循环内重复编译正则、重复解析或重复查询 |
| `tottime` | 函数自身纯耗时（不含其调用的任何子函数时间） | 按 `SortKey.TIME` 排序，找出直接消耗 CPU 的叶子函数 |
| `percall`（左） | `tottime / ncalls`，单次自身纯耗时 | 识别单次计算较重的函数 |
| `cumtime` | 函数累计耗时（包含直接与间接调用的全部子函数时间） | 按 `SortKey.CUMULATIVE` 排序，自顶向下追踪是哪条调用链带来高开销 |
| `percall`（右） | `cumtime / primitive_calls`，单次顶层调用的累计耗时 | 评估入口函数或批处理单次请求的端到端成本 |

下面构造包含“上层编排函数”和“底层热点叶子函数”的调用链，对比 `SortKey.TIME` 与 `SortKey.CUMULATIVE` 的差异：

```python
import cProfile
import io
import pstats
from pstats import SortKey


def heavy_leaf_normalizer(records: list[str]) -> list[str]:
    out: list[str] = []
    for rec in records:
        cleaned = "".join(ch.lower() for ch in rec if ch.isalnum())
        out.append(cleaned)
    return out


def lightweight_validator(items: list[str]) -> int:
    return sum(1 for x in items if x)


def pipeline_orchestrator(records: list[str]) -> int:
    normalized = heavy_leaf_normalizer(records)
    return lightweight_validator(normalized)


sample_records = [f"Order-#{i:05d} / SKU-ABC-{i % 97}" for i in range(4000)]

profiler = cProfile.Profile()
profiler.enable()
valid_count = pipeline_orchestrator(sample_records)
profiler.disable()

buf = io.StringIO()
stats = pstats.Stats(profiler, stream=buf).sort_stats(SortKey.CUMULATIVE)
stats.print_stats(5)

by_name = {func: (tt, ct) for (_, _, func), (_, _, tt, ct, _) in stats.stats.items()}
orch_tt, orch_ct = by_name["pipeline_orchestrator"]
leaf_tt, leaf_ct = by_name["heavy_leaf_normalizer"]

print(f"valid_count={valid_count}")
print(f"pipeline_orchestrator: tottime={orch_tt:.5f}s, cumtime={orch_ct:.5f}s")
print(f"heavy_leaf_normalizer: tottime={leaf_tt:.5f}s, cumtime={leaf_ct:.5f}s")
```

示例输出（耗时随硬件变化）：

```text
valid_count=4000
pipeline_orchestrator: tottime=0.00001s, cumtime=0.02941s
heavy_leaf_normalizer: tottime=0.00562s, cumtime=0.02918s
```

可以看到 `pipeline_orchestrator` 自身 `tottime` 极小，却占据了全部 `cumtime`；顺着累计时间往下追，实际 CPU 消耗落在 `heavy_leaf_normalizer` 及其内部的生成器与字符串方法调用上。

### Python 3.12+ 低开销监听：`sys.monitoring`

Python 3.11 及以前，调试器、覆盖率工具（`coverage.py`）和剖析器依赖 `sys.settrace()` 或 `sys.setprofile()`，它们对每一行或每次函数调用都会触发回调，常使程序变慢 5–20 倍。

Python 3.12 引入的 **PEP 669（`sys.monitoring`）** 重构了运行时事件监听：

- **多工具独立槽位**：预留 6 个工具 ID（如 `DEBUGGER_ID=0`、`COVERAGE_ID=1`、`PROFILER_ID=2`、`OPTIMIZER_ID=5`），允许调试器与覆盖率工具同时运行而不互相覆盖；
- **按事件精准订阅**：只订阅关心的字节码事件（`PY_START`、`CALL`、`LINE`、`RAISE` 等），未订阅事件几乎没有运行时损耗；
- **局部永久退订（`sys.monitoring.DISABLE`）**：回调返回 `sys.monitoring.DISABLE` 后，CPython 会在该字节码位置原地移除触发点，后续高频循环恢复接近原生速度。

下面演示用 `sys.monitoring` 统计特定业务函数的调用次数，并在 `finally` 中清理回调与释放工具 ID：

```python
import sys

mon = sys.monitoring
TOOL_ID = mon.PROFILER_ID
call_counts: dict[str, int] = {}


def on_py_start(code, instruction_offset: int):
    if code.co_name in {"hot_compute", "helper_step"}:
        call_counts[code.co_name] = call_counts.get(code.co_name, 0) + 1
    else:
        # 对不关心的代码对象返回 DISABLE，后续不再触发回调
        return mon.DISABLE


def helper_step(x: int) -> int:
    return x * 2 + 1


def hot_compute(n: int) -> int:
    return sum(helper_step(i) for i in range(n))


mon.use_tool_id(TOOL_ID, "mini-profiler")
try:
    mon.register_callback(TOOL_ID, mon.events.PY_START, on_py_start)
    mon.set_events(TOOL_ID, mon.events.PY_START)
    total = hot_compute(100)
finally:
    mon.set_events(TOOL_ID, mon.events.NO_EVENTS)
    mon.register_callback(TOOL_ID, mon.events.PY_START, None)
    mon.free_tool_id(TOOL_ID)

print("total:", total)
print("call_counts:", call_counts)
```

输出：

```text
total: 10000
call_counts: {'hot_compute': 1, 'helper_step': 100}
```

### 生产环境采样剖析与火焰图：`py-spy` 与 `scalene`

`cProfile` 是进程内确定性拦截，对高频短函数会引入明显偏差和性能损耗，不适合直接挂在高并发生产服务上。线上排查应优先使用**统计采样剖析器（Sampling Profiler）**：

| 工具 | 原理与特点 | 典型命令与场景 |
| :--- | :--- | :--- |
| `py-spy` | Rust 实现，从外部进程读取目标 Python 进程内存做低频栈采样（默认 100Hz）；无需改代码、无需重启，开销通常低于 `1%`，原生生成 SVG 火焰图 | 实时查看热点：`py-spy top --pid 12345`；录制火焰图：`py-spy record -o flame.svg --pid 12345 --duration 30` |
| `scalene` | 同时按行拆分 Python CPU 耗时、C/原生扩展耗时、系统耗时、GPU 耗时与内存分配，便于判断瓶颈在 Python 循环还是底层库 | 离线深度分析：`scalene run app.py` 后查看生成的交互式 HTML 报告 |

阅读火焰图（Flame Graph）只需记住三条规则：

- **纵轴（Y 轴）**表示调用栈深度，最底部是入口函数，越往上调用越深；
- **横轴（X 轴）**按函数名字母排序，**不是时间轴**；色块宽度与该函数出现在采样中的比例成正比；
- **定位瓶颈**：优先关注栈顶宽而平的“平顶（Plateau）”，平顶越宽说明该函数自身直接占用的 CPU 比例越高。

## 内存快照差分与泄漏排查：`tracemalloc`

尽管 Python 有引用计数和分代循环 GC，长期运行的服务仍可能内存持续增长直至 OOM。多数情况并非解释器缺陷，而是**意外保留了强引用**：

- 不断向模块级 `dict` 或 `list` 写入缓存却未设置上限或淘汰策略；
- 闭包、回调注册表或日志处理器持续持有本应销毁的请求上下文对象；
- 复杂对象图把短生命周期对象绑定到了长生命周期容器上。

标准库 `tracemalloc` 挂钩在 CPython 内存分配器上，可以记录每块堆内存的分配行号与调用栈。排查内存增长的标准流程分四步：

1. 启动追踪：`tracemalloc.start(25)`（记录最多 25 层调用栈帧，默认只记 1 层）；
2. 预热并采集基线快照：先运行若干轮业务完成模块导入与内部缓存初始化，执行 `gc.collect()` 后调用 `snap1 = tracemalloc.take_snapshot()`；
3. 重复执行疑似泄漏的负载 N 轮，再次 `gc.collect()` 并采集 `snap2 = tracemalloc.take_snapshot()`；
4. 差分对比：过滤掉 `tracemalloc` 和 `importlib` 自身噪声后，调用 `snap2.compare_to(snap1, "lineno")`（需要完整调用路径时改用 `"traceback"`），观察 `size_diff` 随轮数线性增长的代码行。

下面的示例对比无界全局列表与有界 `deque(maxlen=10)` 的快照差分结果：

```python
from collections import deque
import gc
import tracemalloc

_LEAKY_AUDIT_CACHE: list[bytearray] = []
_BOUNDED_AUDIT_CACHE: deque[bytearray] = deque(maxlen=10)


def handle_request_leaky(req_id: int) -> None:
    payload = bytearray(8192)
    payload[0] = req_id % 256
    _LEAKY_AUDIT_CACHE.append(payload)


def handle_request_fixed(req_id: int) -> None:
    payload = bytearray(8192)
    payload[0] = req_id % 256
    _BOUNDED_AUDIT_CACHE.append(payload)


tracemalloc.start(25)
try:
    filters = [
        tracemalloc.Filter(False, "<frozen importlib._bootstrap>"),
        tracemalloc.Filter(False, tracemalloc.__file__),
    ]

    # 1. 无界缓存：预热后执行 60 轮，净增约 60 * 8192 = 491520 字节
    for i in range(10):
        handle_request_leaky(i)
    gc.collect()
    snap_before = tracemalloc.take_snapshot().filter_traces(filters)

    for i in range(60):
        handle_request_leaky(i)
    gc.collect()
    snap_after = tracemalloc.take_snapshot().filter_traces(filters)

    top_leak = snap_after.compare_to(snap_before, "lineno")[0]
    current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    print(f"泄漏点首项: {top_leak.traceback[0].lineno} 行, +{top_leak.size_diff} bytes")
    print(f"当前追踪/峰值: {current_bytes} / {peak_bytes} bytes")

    # 2. 有界缓存：填满上限后再跑 100 轮，净增量接近 0
    _LEAKY_AUDIT_CACHE.clear()
    for i in range(15):
        handle_request_fixed(i)
    gc.collect()
    fixed_before = tracemalloc.take_snapshot().filter_traces(filters)

    for i in range(100):
        handle_request_fixed(i)
    gc.collect()
    fixed_after = tracemalloc.take_snapshot().filter_traces(filters)

    total_growth = sum(stat.size_diff for stat in fixed_after.compare_to(fixed_before, "lineno"))
    print(f"修复后 100 轮净增量: {total_growth} bytes")
finally:
    _LEAKY_AUDIT_CACHE.clear()
    _BOUNDED_AUDIT_CACHE.clear()
    tracemalloc.stop()
```

示例输出（行号与少量元数据字节数会随运行环境微调）：

```text
泄漏点首项: 10 行, +494940 bytes
当前追踪/峰值: 598899 / 605355 bytes
修复后 100 轮净增量: 528 bytes
```

> `tracemalloc` 只追踪经由 Python 内存分配器（`PyMem_Malloc` / `PyObject_Malloc`）申请的堆内存。如果内存上涨源于 C/C++ 扩展直接调用系统 `malloc()`，会出现 `tracemalloc.get_traced_memory()` 平稳而操作系统常驻内存（RSS）持续攀升的现象；这类原生泄漏需改用支持同时追踪 Python 栈与 C/C++ 分配的 `memray`。

## 习题

??? question "习题 1：编写异常链遍历工具 `inspect_exception_chain`"

    当一个顶层 API 错误经过多层包装（如底层 `KeyError` -> 中间层 `ValueError` via `from` -> 顶层 `RuntimeError` via 隐式 `__context__`）时，编写函数 `inspect_exception_chain(exc: BaseException) -> list[dict[str, str]]`：

    1. 从外到内遍历整条异常链（优先沿 `__cause__`，否则沿 `__context__`，并防止引用环路死循环）；
    2. 每层返回 `{"type": 异常类名, "message": str(e), "relation": "top" | "cause" | "context"}`；
    3. 构造一个 3 层嵌套异常示例并打印整条链路，确认末项为原始 `KeyError`。

    ??? note "参考解答"

        遍历时用 `seen: set[int]` 记录已访问对象的 `id`，优先跟随显式 `__cause__`，再回退到隐式 `__context__`：

        ```python
        def inspect_exception_chain(exc: BaseException) -> list[dict[str, str]]:
            chain: list[dict[str, str]] = []
            seen: set[int] = set()
            current: BaseException | None = exc
            relation = "top"

            while current is not None and id(current) not in seen:
                seen.add(id(current))
                chain.append({
                    "type": type(current).__name__,
                    "message": str(current),
                    "relation": relation,
                })
                if current.__cause__ is not None:
                    current = current.__cause__
                    relation = "cause"
                elif current.__context__ is not None:
                    current = current.__context__
                    relation = "context"
                else:
                    current = None

            return chain


        def layer1_lookup(config: dict[str, str]) -> str:
            return config["db_dsn"]


        def layer2_parse(config: dict[str, str]) -> str:
            try:
                return layer1_lookup(config)
            except KeyError as err:
                raise ValueError("配置缺失关键连接串") from err


        def layer3_boot(config: dict[str, str]) -> str:
            try:
                return layer2_parse(config)
            except ValueError:
                raise RuntimeError("服务启动失败")


        try:
            layer3_boot({})
        except RuntimeError as top_exc:
            for item in inspect_exception_chain(top_exc):
                print(item)
        ```

        输出：

        ```text
        {'type': 'RuntimeError', 'message': '服务启动失败', 'relation': 'top'}
        {'type': 'ValueError', 'message': '配置缺失关键连接串', 'relation': 'context'}
        {'type': 'KeyError', 'message': "'db_dsn'", 'relation': 'cause'}
        ```

??? question "习题 2：用 `cProfile` 定位 `O(n^2)` 去重瓶颈并用 `timeit.repeat` 验证加速比"

    下面这个保序去重函数在 3000 条订单输入下明显变慢：

    ```python
    def deduplicate_slow(order_ids: list[str]) -> list[str]:
        result: list[str] = []
        for oid in order_ids:
            if oid not in result:
                result.append(oid)
        return result
    ```

    请完成以下三步：

    1. 用 `cProfile.Profile()` 与 `pstats.Stats` 提取 `deduplicate_slow` 处理 3000 条订单的 `tottime`；
    2. 编写时间复杂度 `O(n)` 且保持首次出现顺序的 `deduplicate_fast`；
    3. 核对两者输出一致，并用带预热的 `timeit.repeat`（5 轮取 `min`）打印加速比。

    ??? note "参考解答"

        `oid not in result` 在 `list` 上是 `O(n)` 线性扫描，放进外层循环后整体退化为 `O(n^2)`。Python 3.7+ 的字典保持插入顺序，`list(dict.fromkeys(order_ids))` 直接在 C 层按哈希去重，复杂度降为 `O(n)`：

        ```python
        import cProfile
        import pstats
        import timeit


        def deduplicate_slow(order_ids: list[str]) -> list[str]:
            result: list[str] = []
            for oid in order_ids:
                if oid not in result:
                    result.append(oid)
            return result


        def deduplicate_fast(order_ids: list[str]) -> list[str]:
            return list(dict.fromkeys(order_ids))


        orders = [f"ORD-{i % 1800:05d}" for i in range(3000)]
        print("结果等价:", deduplicate_slow(orders) == deduplicate_fast(orders))

        pr = cProfile.Profile()
        pr.enable()
        deduplicate_slow(orders)
        pr.disable()

        stats = pstats.Stats(pr)
        slow_tt = next(
            tt
            for (_, _, name), (_, _, tt, _, _) in stats.stats.items()
            if name == "deduplicate_slow"
        )
        print(f"deduplicate_slow tottime: {slow_tt:.5f}s")

        ns = {
            "orders": orders,
            "deduplicate_slow": deduplicate_slow,
            "deduplicate_fast": deduplicate_fast,
        }
        t_slow = timeit.Timer("deduplicate_slow(orders)", globals=ns)
        t_fast = timeit.Timer("deduplicate_fast(orders)", globals=ns)

        t_slow.timeit(number=1)
        t_fast.timeit(number=10)

        slow_min = min(t_slow.repeat(repeat=5, number=5)) / 5
        fast_min = min(t_fast.repeat(repeat=5, number=200)) / 200
        print(f"slow={slow_min * 1000:.3f} ms, fast={fast_min * 1000:.4f} ms, speedup={slow_min / fast_min:.1f}x")
        ```

        示例输出：

        ```text
        结果等价: True
        deduplicate_slow tottime: 0.01780s
        slow=17.120 ms, fast=0.0890 ms, speedup=192.4x
        ```

??? question "习题 3：用 `tracemalloc` 定位并修复事件总线 `EventBus` 的闭包内存泄漏"

    某个 `EventBus` 允许临时任务注册回调，回调函数作为闭包捕获了一个 `bytearray(16384)` 上下文缓冲。如果任务结束后忘记调用 `unsubscribe`，`EventBus._handlers` 会持续累积闭包并阻止大缓冲被回收。请编写代码：

    1. 实现带 `subscribe`、`unsubscribe` 和上下文管理器 `scoped_subscription` 的 `EventBus`；
    2. 分别模拟 40 次“未退订”和 40 次“自动退订”任务，用 `tracemalloc` 两帧快照对比打印两者的内存增量差异。

    ??? note "参考解答"

        闭包通过 `__closure__` 强引用捕获到的 `big_context`。只要事件总线仍然持有回调对象，`big_context` 就无法释放。使用 `contextlib.contextmanager` 在 `finally` 中保证退订即可消除累积：

        ```python
        from collections.abc import Callable, Iterator
        from contextlib import contextmanager
        import gc
        import tracemalloc


        class EventBus:
            def __init__(self) -> None:
                self._handlers: list[Callable[[str], None]] = []

            def subscribe(self, fn: Callable[[str], None]) -> None:
                self._handlers.append(fn)

            def unsubscribe(self, fn: Callable[[str], None]) -> None:
                self._handlers.remove(fn)

            @contextmanager
            def scoped_subscription(self, fn: Callable[[str], None]) -> Iterator[None]:
                self.subscribe(fn)
                try:
                    yield
                finally:
                    self.unsubscribe(fn)


        def run_leaky_job(bus: EventBus, job_id: int) -> None:
            big_context = bytearray(16384)
            big_context[0] = job_id % 256

            def on_event(msg: str) -> None:
                _ = (msg, big_context[0])

            bus.subscribe(on_event)


        def run_safe_job(bus: EventBus, job_id: int) -> None:
            big_context = bytearray(16384)
            big_context[0] = job_id % 256

            def on_event(msg: str) -> None:
                _ = (msg, big_context[0])

            with bus.scoped_subscription(on_event):
                pass


        tracemalloc.start(10)
        try:
            filters = [tracemalloc.Filter(False, tracemalloc.__file__)]

            leaky_bus = EventBus()
            run_leaky_job(leaky_bus, 0)
            gc.collect()
            s1 = tracemalloc.take_snapshot().filter_traces(filters)

            for i in range(40):
                run_leaky_job(leaky_bus, i)
            gc.collect()
            s2 = tracemalloc.take_snapshot().filter_traces(filters)
            print("未退订首项增量:", s2.compare_to(s1, "lineno")[0].size_diff, "bytes")

            safe_bus = EventBus()
            run_safe_job(safe_bus, 0)
            gc.collect()
            s3 = tracemalloc.take_snapshot().filter_traces(filters)

            for i in range(40):
                run_safe_job(safe_bus, i)
            gc.collect()
            s4 = tracemalloc.take_snapshot().filter_traces(filters)
            safe_growth = sum(stat.size_diff for stat in s4.compare_to(s3, "lineno"))
            print("自动退订总增量:", safe_growth, "bytes, 剩余订阅数:", len(safe_bus._handlers))
        finally:
            tracemalloc.stop()
        ```

        示例输出：

        ```text
        未退订首项增量: 656000 bytes
        自动退订总增量: 0 bytes, 剩余订阅数: 0
        ```

## 参考资料

- [pdb — The Python Debugger](https://docs.python.org/3/library/pdb.html)
- [faulthandler — Dump the Python traceback](https://docs.python.org/3/library/faulthandler.html)
- [timeit — Measure execution time of small code snippets](https://docs.python.org/3/library/timeit.html)
- [The Python Profilers (`cProfile` & `pstats`)](https://docs.python.org/3/library/profile.html)
- [tracemalloc — Trace memory allocations](https://docs.python.org/3/library/tracemalloc.html)
- [PEP 669 – Low Impact Monitoring for CPython](https://peps.python.org/pep-0669/)
