# 命令行参数、进程与标准流

本文记录 Python 与操作系统进程上下文的交互方式，覆盖环境变量与工作目录、标准三流（`stdin`/`stdout`/`stderr`）、退出码与清理钩子、`subprocess` 子进程调用、信号与有序停机，以及基于 `argparse` 和 `Typer` / `Rich` 的命令行接口设计。示例基于 Python 3.14（标准库用法适用于 Python 3.12+，差异处已注明版本）。

## 进程环境、标准流与退出状态

命令行程序通过三条独立渠道向外反馈信息：标准输出（`stdout`）交付可供下游继续处理的数据，标准错误（`stderr`）输出日志与诊断信息，退出状态码（Exit Code）说明执行是否成功。下面的示例启动一个子进程，演示如何分别捕获这三项反馈：

```python
import os
import subprocess
import sys

program = """
import sys
print("缺少输入文件", file=sys.stderr)
sys.exit(2)
"""
result = subprocess.run(
    [sys.executable, "-c", program],
    capture_output=True,
    text=True,
    encoding="utf-8",
    timeout=5,
    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
)
print("returncode:", result.returncode)
print("stdout:", repr(result.stdout))
print("stderr:", result.stderr.strip())
```

输出：

```text
returncode: 2
stdout: ''
stderr: 缺少输入文件
```

子进程向 `stderr` 写入诊断信息后以状态码 `2` 退出。默认情况下，`subprocess.run()` 会把非零退出码留在 `result.returncode` 中交由调用方自行判断；如果传入 `check=True`，同样的退出码会立即抛出 `subprocess.CalledProcessError`。

### 环境变量与工作目录

在容器与服务端部署中，数据库连接串、API 密钥和运行模式通常通过进程环境变量注入，而不是写死在源码或仓库配置里。Python 启动时会将当前进程的环境变量映射为类字典对象 `os.environ`（底层类型为 `os._Environ`）。

使用环境变量时需要注意以下规则：

1. **区分可选配置与必填凭据**：环境变量的键和值始终是 `str`。可选配置使用 `os.environ.get("LOG_LEVEL", "INFO")` 并显式转换类型，不要写成 `bool(os.environ.get("DEBUG", "false"))`，因为非空字符串 `"false"` 转为布尔值后是 `True`。必填密钥直接用 `os.environ["DATABASE_URL"]` 读取，缺失时在启动阶段立即抛出 `KeyError`，避免服务带病运行。
2. **不要在运行期原地修改 `os.environ`**：`os.environ` 是进程全局可变状态。在多线程或并发服务中修改它，不仅会干扰同一进程内的其他任务，在某些平台上还存在底层 C 库 `setenv`/`getenv` 的线程安全隐患。
3. **为子进程构造独立的 `env` 字典**：需要向子进程传入额外变量时，基于 `os.environ` 拷贝新字典后传给 `subprocess.run(..., env=child_env)`。如果调用不可信的外部脚本或插件，不要全盘透传父进程环境（否则 `AWS_SECRET_ACCESS_KEY`、`OPENAI_API_KEY` 等敏感变量会直接暴露给子进程），应改用最小白名单构造子环境。

```python
import os


def parse_env_bool(raw: str | None, *, default: bool = False) -> bool:
    """安全解析布尔型环境变量，避免 bool('false') 为 True。"""
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"非法布尔环境变量值: {raw!r}")


def build_sanitized_child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """按白名单构造子进程环境变量，避免父进程敏感凭据泄露。"""
    safe_keys = (
        "PATH", "HOME", "USERPROFILE", "SYSTEMROOT",
        "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP",
    )
    env = {k: os.environ[k] for k in safe_keys if k in os.environ}
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    if extra:
        env.update(extra)
    return env


print(parse_env_bool("false"), parse_env_bool("1"))
isolated = build_sanitized_child_env({"WORKER_MODE": "sandbox"})
print("WORKER_MODE:", isolated["WORKER_MODE"])
print("has_secret:", "AWS_SECRET_ACCESS_KEY" in isolated)
```

输出：

```text
False True
WORKER_MODE: sandbox
has_secret: False
```

与环境变量同属进程全局上下文的还有进程标识与当前工作目录：

- **PID 与 PPID**：`os.getpid()` 返回当前进程 ID，`os.getppid()` 返回父进程 ID，常用于结构化日志字段、锁文件诊断或构造进程级临时文件名。
- **当前工作目录（CWD）**：`Path.cwd()`（或 `os.getcwd()`）取决于命令是在哪个目录启动的，而不是脚本文件位于哪里。例如在 `/tmp` 下执行 `python /opt/app/main.py` 时，`Path.cwd()` 是 `/tmp`，脚本所在目录则是 `Path(__file__).resolve().parent`。
- **避免在业务函数中调用 `os.chdir()`**：`os.chdir()` 会立刻改变整个进程内所有线程解析相对路径的基准目录，容易引发难以复现的并发路径错乱。需要为外部命令指定工作目录时，直接向 `subprocess.run(..., cwd=target_dir)` 传参。

### 标准三流与缓冲策略

UNIX 管道（例如 `my-tool --input raw.log | jq '.latency_ms' | head -n 20`）能够将多个独立命令串联成数据处理流水线，前提是各程序遵守标准三流的职责分工：

| 标准流对象 | 文件描述符 | 职责约定 | 默认缓冲策略 |
| :--- | :--- | :--- | :--- |
| `sys.stdin` | `0` | 按行或分块流式读取上游输入，避免一次性 `.read()` 把超大管道流全部载入内存 | 块缓冲 |
| `sys.stdout` | `1` | 仅输出纯净的数据结果（JSON / JSONL / CSV / 纯文本），供下游解析或重定向落盘 | 连接交互终端（TTY）时为行缓冲；接入管道或文件时切换为约 8 KB 块缓冲 |
| `sys.stderr` | `2` | 输出日志、告警、错误堆栈、耗时统计和交互进度条 | 始终为行缓冲，保证崩溃前最后一条报错及时刷出 |

不要把调试信息或进度日志直接 `print()` 到 `sys.stdout`。只要 `stdout` 混入了一行 `"Processing 100 files..."`，下游的 `jq` 或 CSV 解析器在第一行就会报语法错误。所有诊断信息应通过 `logging`（默认写向 `sys.stderr`）或显式 `print(..., file=sys.stderr)` 输出。

当程序作为上游接入管道（例如 `python gen.py | head -n 5`）时，下游读满 5 行就会关闭管道读端。此时上游继续向 `sys.stdout` 写入会收到内核的 `SIGPIPE`，Python 会将其转换为 `BrokenPipeError`。面向管道的 CLI 可以在顶层捕获 `BrokenPipeError` 并安静退出，避免向终端打印多余堆栈。

下面的函数使用内存流演示 `stdin`、`stdout` 和 `stderr` 的职责分离：

```python
import io
import json
from typing import TextIO


def transform_jsonl_stream(in_stream: TextIO, out_stream: TextIO, err_stream: TextIO) -> int:
    """逐行消费 stdin，stdout 仅写合法 JSONL，stderr 写诊断与汇总。"""
    processed = 0
    skipped = 0
    for lineno, raw_line in enumerate(in_stream, start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            print(f"[WARN] line {lineno} invalid JSON: {exc.msg}", file=err_stream)
            skipped += 1
            continue

        enriched = {"id": record["id"], "score": record.get("score", 0) * 10}
        out_stream.write(json.dumps(enriched, ensure_ascii=False) + "\n")
        processed += 1

    print(f"[INFO] done: processed={processed}, skipped={skipped}", file=err_stream)
    return 0 if processed > 0 else 1


fake_in = io.StringIO('{"id": "u1", "score": 9}\nBROKEN_JSON\n{"id": "u2", "score": 7}\n')
fake_out = io.StringIO()
fake_err = io.StringIO()

code = transform_jsonl_stream(fake_in, fake_out, fake_err)
print("exit:", code)
print("stdout:\n" + fake_out.getvalue().strip())
print("stderr:\n" + fake_err.getvalue().strip())
```

输出：

```text
exit: 0
stdout:
{"id": "u1", "score": 90}
{"id": "u2", "score": 70}
stderr:
[WARN] line 2 invalid JSON: Expecting value
[INFO] done: processed=2, skipped=1
```

### 终端检测、退出码与清理钩子

命令行工具可以通过流对象的 `.isatty()` 判断当前是运行在交互式终端，还是运行在管道重定向或无头 CI 环境中：

- **`sys.stdout.isatty()`**：终端交互时返回 `True`，可按需启用 ANSI 颜色和表格排版；重定向到文件（`> out.txt`）或管道（`| grep foo`）时返回 `False`，应关闭 ANSI 转义码，避免日志文件中混入 `\x1b[32m` 等控制字符。同时应遵守社区 `NO_COLOR` 约定及 `TERM=dumb` 检查。
- **`sys.stdin.isatty()`**：返回 `False` 表示标准输入来自管道、文件重定向或无头环境。此时如果缺少必填参数，应直接报错退出，不能调用 `input()` 阻塞等待人工输入，否则会导致 CI 任务挂起直至超时。

```python
import io
import os


def should_use_ansi_color(stream, env: dict[str, str] | None = None) -> bool:
    """结合 NO_COLOR、TERM 与 isatty() 判断是否输出 ANSI 颜色。"""
    current_env = os.environ if env is None else env
    if current_env.get("NO_COLOR"):
        return False
    if current_env.get("TERM") == "dumb":
        return False
    return hasattr(stream, "isatty") and stream.isatty()


print("StringIO:", should_use_ansi_color(io.StringIO()))
print("NO_COLOR:", should_use_ansi_color(io.StringIO(), env={"NO_COLOR": "1"}))
```

输出：

```text
StringIO: False
NO_COLOR: False
```

程序退出时需向父进程返回 `0` 到 `255` 之间的整数退出状态码（在 POSIX Shell 中可通过 `` `$?` `` 查看）：

| 退出状态码 | 通用语义 | 常见触发场景 |
| :--- | :--- | :--- |
| `0` | 执行成功 | `main()` 返回 `0` 并调用 `sys.exit(0)`，或脚本正常执行完毕 |
| `1` | 通用运行或业务错误 | 文件处理失败、依赖不可达、未捕获异常导致解释器退出 |
| `2` | 命令行参数或用法错误 | 缺少必填参数、非法子命令（`argparse` 解析失败默认以 `2` 退出） |
| `126` / `127` | 不可执行 / 命令未找到 | 缺少执行权限，或 `` `$PATH` `` 中不存在目标程序 |
| `128 + N` | 被信号 `N` 终止 | `130`（`SIGINT`，`Ctrl+C`）、`137`（`SIGKILL` 或 OOM 强杀）、`143`（`SIGTERM`） |

控制进程退出与资源清理时，需分清以下机制：

1. **`sys.exit(code)` 本质是抛出 `SystemExit(code)`**：它会沿着调用栈正常展开，外层的 `finally` 块、`with` 上下文管理器以及 `atexit` 回调都会执行。普通业务代码不要调用 `os._exit(code)`——后者直接发起内核系统调用立即终止进程，跳过缓冲刷盘与 `finally`，仅用于 `os.fork()` 后子进程异常时的底层兜底。
2. **`atexit` 的后进先出（LIFO）顺序**：通过 `atexit.register(fn)` 注册的清理函数会在解释器正常退出或触发 `SystemExit` 时按注册的逆序执行，适合删除临时目录或关闭进程级连接池。
3. **`atexit` 的触发边界**：若进程收到未注册处理器的 `SIGTERM`，或收到不可捕获的 `SIGKILL`，`atexit` 钩子不会执行。涉及重要文件落盘时，应配合临时文件与原子替换降低写入中断造成的数据损坏风险。

## 启动子进程与流式通信 { #subprocess }

标准库 `subprocess` 是启动外部命令的首选模块。传递参数时应始终使用参数列表，让每个参数独立占一项；捕获输出时根据输出体量决定使用 `subprocess.run()` 还是流式 `subprocess.Popen`。

### 首选高层接口：`subprocess.run()`

`subprocess.run()` 启动子进程并等待其结束，返回包含执行摘要的 `CompletedProcess` 对象。常用参数约定如下：

- **列表传参 `["cmd", "arg1", "arg2"]`**：直接经由操作系统启动目标程序，不经过 Shell 解释。调用当前虚拟环境的 Python 时优先使用 `sys.executable`，不要硬编码 `"python"`。
- **`capture_output=True`**：等价于同时设置 `stdout=subprocess.PIPE, stderr=subprocess.PIPE`，将两路输出收集到内存，适合中小体量输出。
- **`text=True, encoding="utf-8", errors="replace"`**：将原始字节流按 UTF-8 解码为 `str`，并用 `errors="replace"` 防止外部工具输出非法字节时触发 `UnicodeDecodeError`。
- **`check=True`**：当子进程退出码非零时自动抛出 `subprocess.CalledProcessError`（其 `.returncode`、`.stdout`、`.stderr` 保留了完整现场），避免遗漏返回码检查。
- **`timeout=seconds`**：防止外部命令因网络挂起或等待输入无限阻塞；超时后 `run()` 会自动终止并回收子进程，随后抛出 `subprocess.TimeoutExpired`。

另外需区分两种失败：可执行文件不存在时会抛出 `FileNotFoundError`；程序启动后以非零码退出且启用 `check=True` 时，抛出 `subprocess.CalledProcessError`。

```python
import subprocess
import sys

# 1. 正常执行并捕获标准输出与标准错误
res = subprocess.run(
    [sys.executable, "-c", "import sys; print('ok_data'); print('diag_msg', file=sys.stderr)"],
    capture_output=True,
    text=True,
    encoding="utf-8",
    check=True,
    timeout=5.0,
)
print("ok:", res.returncode, res.stdout.strip(), res.stderr.strip())

# 2. check=True 将非零退出码转为 CalledProcessError
try:
    subprocess.run(
        [sys.executable, "-c", "import sys; print('bad config', file=sys.stderr); sys.exit(2)"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=5.0,
    )
except subprocess.CalledProcessError as exc:
    print("failed:", exc.returncode, exc.stderr.strip())

# 3. timeout 超时后自动终止并回收挂起的子进程
try:
    subprocess.run(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        capture_output=True,
        text=True,
        timeout=0.05,
    )
except subprocess.TimeoutExpired as exc:
    print("timeout:", exc.timeout)
```

输出：

```text
ok: 0 ok_data diag_msg
failed: 2 bad config
timeout: 0.05
```

### 命令注入防护与 `shlex`

把外部输入拼接进命令字符串并设置 `shell=True`，属于高危命令注入漏洞（常见于 Bandit `B602` / Ruff `S602` 告警）。两者的底层行为截然不同：

- **`shell=False`（默认）**：Python 直接调用操作系统接口（POSIX 为 `execve`，Windows 为 `CreateProcess`）启动目标可执行文件，列表中的每个元素原样作为 `argv[1]`、`argv[2]` 传入，期间没有 `/bin/sh` 或 `cmd.exe` 介入。即使参数包含 `; rm -rf /`、`&&`、`|` 或 `` `$(whoami)` ``，在目标程序眼中也只是普通字符串。
- **`shell=True`**：Python 启动的是 `/bin/sh -c "<拼接后的字符串>"`（Windows 为 `cmd.exe`），Shell 会把 `;`、`&&`、`||`、`|` 和命令替换语法当作独立命令解析执行。

> 需要管道、文件重定向或通配符展开（`*.log`）时，不需要为此打开 `shell=True`：分别使用 `Popen` 管道串联、`stdout=open(...)` 和 `Path.glob("*.log")` 在 Python 侧直接完成即可。

标准库 `shlex` 提供了两个常用辅助函数：

- **`shlex.split(cmd)`**：按 POSIX Shell 词法规则将静态配置中的命令字符串拆分为 `argv` 列表（正确处理引号与空格）。
- **`shlex.quote(arg)`** 与 **`shlex.join(argv)`**：生成符合 POSIX Shell 转义规则的字符串，用于拼接远程 SSH 命令或在日志中打印可复现的命令。注意 `shlex.quote()` 仅针对 POSIX Shell，在 Windows `cmd.exe` 下无效，因此本地调用不能用“`shell=True` + `shlex.quote()`”替代列表传参。

```python
import shlex
import subprocess
import sys

malicious_input = "hello.txt; echo INJECTED_SECRET"

# shell=False + 列表传参：恶意输入仅作为普通字符串参数
safe_res = subprocess.run(
    [sys.executable, "-c", "import sys; print('ARG:', repr(sys.argv[1]))", malicious_input],
    capture_output=True,
    text=True,
    encoding="utf-8",
    check=True,
)
print(safe_res.stdout.strip())

raw_cmd = 'git commit -m "fix: handle spaces in title" --no-verify'
print("split:", shlex.split(raw_cmd))
print("quote:", shlex.quote(malicious_input))
```

输出：

```text
ARG: 'hello.txt; echo INJECTED_SECRET'
split: ['git', 'commit', '-m', 'fix: handle spaces in title', '--no-verify']
quote: 'hello.txt; echo INJECTED_SECRET'
```

### 底层流式接口：`subprocess.Popen`、管道串联与防死锁

面对耗时较长的构建、训练任务需要边执行边读取日志，或者需要把两个子进程通过管道直连（`cmd1 | cmd2`）时，一次性等待结束的 `subprocess.run()` 不够用，应使用底层的 `subprocess.Popen`。

始终使用 `with subprocess.Popen(...) as proc:` 上下文管理器，退出作用域时会自动关闭管道句柄并调用 `proc.wait()` 回收子进程，避免文件描述符泄漏和僵尸进程。

**1. 实时逐行消费输出**

开启 `-u`（让 Python 子进程无缓冲输出）并设置 `stderr=subprocess.STDOUT`，把标准错误合并到标准输出的单条管道中逐行迭代：

```python
import subprocess
import sys

captured_lines: list[str] = []

with subprocess.Popen(
    [
        sys.executable,
        "-u",
        "-c",
        "import sys\nfor i in range(3):\n    print(f'step-{i}')\nprint('warn-end', file=sys.stderr)",
    ],
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    encoding="utf-8",
) as proc:
    for line in proc.stdout:
        captured_lines.append(line.rstrip("\n"))

print("returncode:", proc.returncode)
print("lines:", captured_lines)
```

输出：

```text
returncode: 0
lines: ['step-0', 'step-1', 'step-2', 'warn-end']
```

**2. 无 Shell 的双进程管道串联（`p1 | p2`）**

将上游的 `p1.stdout` 直接传入下游的 `stdin`。启动 `p2` 后，父进程必须立刻调用 `p1.stdout.close()` 释放父进程持有的那一份读端引用——只有这样，当 `p2` 提前退出时，`p1` 才能及时收到 `SIGPIPE` 或 EOF 而不会一直阻塞。

```python
import subprocess
import sys

with subprocess.Popen(
    [sys.executable, "-c", "for w in ('apple', 'banana', 'apricot'): print(w)"],
    stdout=subprocess.PIPE,
    text=True,
    encoding="utf-8",
) as p1:
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; print(','.join(s.strip().upper() for s in sys.stdin if s.startswith('a')))",
        ],
        stdin=p1.stdout,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as p2:
        p1.stdout.close()  # 释放父进程对管道读端的额外引用
        final_out, _ = p2.communicate(timeout=5.0)
    p1.wait(timeout=5.0)

print(final_out.strip())
```

输出：

```text
APPLE,APRICOT
```

**3. 避免挂载 `PIPE` 后直接 `p.wait()` 引发死锁**

下面是最常见的子进程死锁反模式：

```python
# 错误示范：输出超过 OS 管道缓冲区时会永久死锁
# p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
# p.wait()
```

操作系统为匿名管道分配的内核缓冲区容量很小（Linux 与 macOS 通常约 **64 KB**，Windows 可能只有 **4 KB**）。当子进程写满缓冲区后，后续 `write()` 会阻塞等待父进程读取；而父进程没有读管道，却在 `p.wait()` 上等待子进程退出，形成相互等待死锁。同理，同时挂载 `stdout=PIPE` 和 `stderr=PIPE` 时，若在主线程先读完 `p.stdout.read()` 再读 `p.stderr`，一旦子进程先写满 `stderr` 缓冲区同样会死锁。

解决方式有两种：

- 需要拿回全部输出并等待退出时，统一调用 `out, err = proc.communicate(input=..., timeout=...)`。它底层在 POSIX 上使用 `selectors` 多路复用、在 Windows 上使用辅助读取线程，同时排空 `stdout` 与 `stderr` 管道，不会堵死缓冲区。
- 需要边运行边逐行读取时，将 `stderr=subprocess.STDOUT` 合并为单路管道消费，或使用双线程 / `asyncio.create_subprocess_exec` 并发读取两路管道。

```python
import subprocess
import sys

heavy_script = "import sys; sys.stdout.write('A' * (256 * 1024)); sys.stderr.write('E' * (128 * 1024))"
with subprocess.Popen(
    [sys.executable, "-c", heavy_script],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    encoding="utf-8",
) as proc:
    stdout_data, stderr_data = proc.communicate(timeout=5.0)

print("returncode:", proc.returncode, "stdout_len:", len(stdout_data), "stderr_len:", len(stderr_data))
```

输出：

```text
returncode: 0 stdout_len: 262144 stderr_len: 131072
```

## 信号处理与有序停机 { #signal }

后台任务或常驻服务收到停止信号时，合理的收尾顺序是：停止接收新任务，完成手头正在执行的最小工作单元，刷盘并关闭连接，最后以预期退出码结束进程。

### 常见终止信号：`SIGINT`、`SIGTERM` 与 `SIGKILL`

信号（Signal）是操作系统内核发往进程的异步通知。与进程退出关系最密切的三个信号如下：

| 信号 | 标准编号 | 常见来源 | Python 默认行为 | 能否捕获或忽略 |
| :--- | :--- | :--- | :--- | :--- |
| `SIGINT` | `2` | 终端按下 `Ctrl+C` | Python 默认注册了处理器，将其转为在主线程抛出 `KeyboardInterrupt`（会触发 `finally` 与 `atexit`） | 能 |
| `SIGTERM` | `15` | `kill <pid>`、`docker stop`、Kubernetes 驱逐 Pod、`systemd stop` | 采用操作系统默认动作直接终止进程——Python 默认**不会**把 `SIGTERM` 转为异常，`finally` 与 `atexit` 都会被跳过 | 能（常驻服务应显式注册处理器） |
| `SIGKILL` | `9` | `kill -9 <pid>`、OOM Killer、容器停机超时后的强制终止 | 内核直接销毁进程并回收内存与句柄 | 不能（任何语言都无法拦截） |

```mermaid
sequenceDiagram
    participant Orch as "K8s / Docker / systemd"
    participant App as "Python 后台进程"
    participant Store as "队列 / 数据库 / 磁盘"

    Orch->>App: 1. 发送 SIGTERM（启动默认 30s 宽限期）
    Note over App: 信号处理器仅置位 stop_event 后立即返回
    App->>App: 2. 主循环检测到 stop_event，停止拉取新任务
    App->>Store: 3. 处理完当前在途任务并提交 offset / 刷盘
    App->>Store: 4. 退出循环，在 finally 中关闭连接池
    App-->>Orch: 5. 以退出码 0 结束（早于 30s 上限）
    Note over Orch,App: 若超过宽限期仍未退出，编排器将发送 SIGKILL 强制终止
```

### 信号处理器的重入限制与平台差异

通过 `signal.signal(signum, handler)` 注册自定义信号处理器时，必须了解以下运行机制：

1. **仅限主线程注册与执行**：只有主线程允许调用 `signal.signal()`。即使进程内有多个工作线程，内核信号到达后，解释器也总是在主线程的字节码边界调用 `handler(signum, frame)`。
2. **处理器内部保持极简且无锁**：信号可能在主线程执行任意代码的瞬间触发。假设主线程刚好处于 `logging.info(...)` 内部并持有日志模块的互斥锁，此时 `SIGTERM` 到达，如果 `handler` 内也调用了 `logging.info()`，主线程会试图再次获取同一把锁而自我死锁。因此，处理器内只应设置布尔标志或调用无阻塞的 `stop_event.set()`，把日志打印、刷盘与关闭连接留在主循环和 `finally` 块中完成。
3. **跨平台差异**：Linux 与 macOS（POSIX）支持 `SIGINT`、`SIGTERM`、`SIGHUP`（常用于配置热重载）、`SIGUSR1` 等信号；Windows 没有原生 POSIX 信号，C 运行时主要支持 `SIGINT`（`Ctrl+C`）与 `SIGBREAK`（`Ctrl+Break`）。虽然 Windows 下的 Python 允许为 `signal.SIGTERM` 注册处理器，但外部进程通常通过控制台事件而非 POSIX `SIGTERM` 通知停机。遍历 `(signal.SIGINT, signal.SIGTERM)` 注册可兼顾基本跨平台兼容。

### 有序停机控制器实现

下面的 `GracefulShutdown` 上下文管理器接管 `SIGINT` 与 `SIGTERM`：首次收到信号时置位 `threading.Event` 通知主循环停止接收新批次；若再次收到信号（例如运维连续按两次 `Ctrl+C`）则抛出 `KeyboardInterrupt` 立即中断；离开 `with` 块时恢复原有信号处理器。

在定时轮询循环中，应使用 `lifecycle.wait(30.0)`（底层调用 `stop_event.wait(timeout)`）替代 `time.sleep(30)`。平时两者同样休眠 30 秒，但一旦 `SIGTERM` 置位了事件，`wait()` 会立即唤醒并进入停机收尾，不会白白消耗容器的 30 秒停机宽限期。

```python
import os
import signal
import threading
from types import FrameType


class GracefulShutdown:
    """捕获 SIGINT/SIGTERM 并在退出作用域时恢复原处理器。"""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self.received_signal: int | None = None
        self._original_handlers: dict[int, object] = {}

    @property
    def should_stop(self) -> bool:
        return self._stop_event.is_set()

    def wait(self, timeout: float) -> bool:
        """可被停机信号立即唤醒的休眠，替代阻塞的 time.sleep。"""
        return self._stop_event.wait(timeout=timeout)

    def _handle_signal(self, signum: int, _frame: FrameType | None) -> None:
        if not self._stop_event.is_set():
            self.received_signal = signum
            self._stop_event.set()
        else:
            raise KeyboardInterrupt(f"Forced exit on repeated signal {signum}")

    def __enter__(self) -> "GracefulShutdown":
        for sig in (signal.SIGINT, signal.SIGTERM):
            self._original_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, self._handle_signal)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        for sig, orig in self._original_handlers.items():
            signal.signal(sig, orig)


processed_batches: list[str] = []
flushed = False
pending_queue = ["batch-1", "batch-2", "batch-3", "batch-4"]

with GracefulShutdown() as lifecycle:
    try:
        for batch in pending_queue:
            if lifecycle.should_stop:
                break
            if batch == "batch-2":
                # 模拟处理 batch-2 中途收到 SIGTERM
                os.kill(os.getpid(), signal.SIGTERM)
            processed_batches.append(batch)
    finally:
        flushed = True

print("signal:", signal.Signals(lifecycle.received_signal).name)
print("processed:", processed_batches)
print("flushed:", flushed)
```

输出：

```text
signal: SIGTERM
processed: ['batch-1', 'batch-2']
flushed: True
```

`batch-2` 完整收尾后循环检测到 `should_stop` 退出，未拉取 `batch-3` 和 `batch-4`，`finally` 中的刷盘逻辑正常执行。

## 命令行接口设计 { #cli_1 }

清晰的命令行接口应将参数解析与业务执行分离，使命令行入口既便于用户查阅帮助，又能在测试中直接传入参数列表核对输出和退出码。

### 标准库 `argparse` 的模块化组织

标准库 `argparse` 零外部依赖、启动开销小，适合运维脚本、构建工具和基础库自带的轻量 CLI。Python 3.14 中，`ArgumentParser` 还新增了默认开启的彩色帮助输出（`color=True`，自动遵守 TTY 与 `NO_COLOR`）以及拼写错误提示（`suggest_on_error=True`）。

组织 `argparse` 代码的常见模式：

1. **拆分 `build_parser()` 与 `main(argv: Sequence[str] | None = None) -> int`**：默认 `argv=None` 时 `parse_args()` 自动读取 `sys.argv[1:]`；测试时可直接传入 `main(["scan", ...])`，无需启动子进程或修改全局 `sys.argv`。
2. **自定义类型校验函数**：转换失败时抛出 `argparse.ArgumentTypeError`，`argparse` 会自动格式化报错信息并以退出码 `2` 终止。
3. **互斥参数组 `add_mutually_exclusive_group()`**：在解析阶段直接拦截 `--json` 与 `--quiet`、`--dry-run` 与 `--force` 等冲突选项。
4. **子命令分发 `add_subparsers(..., required=True)` + `set_defaults(handler=...)`**：每个子命令绑定独立处理函数，避免层层 `if/elif` 分支。

```python
import argparse
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile


def positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"期望整数，实际收到 {raw!r}") from exc
    if value <= 0:
        raise argparse.ArgumentTypeError(f"必须为正整数，实际收到 {value}")
    return value


def handle_scan(args: argparse.Namespace) -> dict[str, object]:
    matched = sorted(p.name for p in args.target.glob(args.pattern))[: args.limit]
    return {"command": "scan", "count": len(matched), "files": matched}


def handle_clean(args: argparse.Namespace) -> dict[str, object]:
    return {"command": "clean", "dry_run": args.dry_run, "force": args.force}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opsctl", description="资产扫描与清理工具")
    parser.add_argument("-v", "--verbose", action="count", default=0, help="提升 stderr 诊断详细度")

    out_group = parser.add_mutually_exclusive_group()
    out_group.add_argument("--json", action="store_true", help="向 stdout 输出单行 JSON")
    out_group.add_argument("-q", "--quiet", action="store_true", help="静默模式，仅通过退出码反馈")

    subparsers = parser.add_subparsers(dest="subcommand", required=True, metavar="<subcommand>")

    scan_parser = subparsers.add_parser("scan", help="扫描目标目录")
    scan_parser.add_argument("target", type=Path, help="目标目录路径")
    scan_parser.add_argument("-p", "--pattern", default="*.md", help="匹配模式（默认: *.md）")
    scan_parser.add_argument("-n", "--limit", type=positive_int, default=50, help="最大返回条数")
    scan_parser.set_defaults(handler=handle_scan)

    clean_parser = subparsers.add_parser("clean", help="清理构建产物")
    mode_group = clean_parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--dry-run", action="store_true", help="仅预览待删除项")
    mode_group.add_argument("-f", "--force", action="store_true", help="执行清理")
    clean_parser.set_defaults(handler=handle_clean)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.verbose > 0:
        print(f"[DEBUG] verbosity={args.verbose}, subcommand={args.subcommand}", file=sys.stderr)

    payload = args.handler(args)
    if not args.quiet:
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"[{payload['command']}] done -> {payload}")
    return 0


with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "a.toml").write_text("", encoding="utf-8")
    (Path(tmp) / "b.toml").write_text("", encoding="utf-8")

    stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        rc = main(["-vv", "--json", "scan", tmp, "--pattern", "*.toml", "--limit", "5"])

    print("rc:", rc)
    print("stderr:", stderr_buf.getvalue().strip())
    print("stdout:", stdout_buf.getvalue().strip())

# 互斥参数冲突时 argparse 自动抛出 SystemExit(2)
try:
    with redirect_stderr(io.StringIO()):
        main(["clean", "--dry-run", "--force"])
except SystemExit as exc:
    print("mutex exit code:", exc.code)
```

输出：

```text
rc: 0
stderr: [DEBUG] verbosity=2, subcommand=scan
stdout: {"command": "scan", "count": 2, "files": ["a.toml", "b.toml"]}
mutex exit code: 2
```

### 第三方 CLI 生态：`Click`、`Typer` 与 `Rich`

当命令行工具包含大量子命令、需要自动生成 Shell 补全脚本（Bash / Zsh / Fish / PowerShell）或富文本终端界面时，通常会引入成熟第三方库：

| 方案 | 参数声明方式 | 核心特点 | 适用场景 |
| :--- | :--- | :--- | :--- |
| `argparse`（标准库） | 命令式 `add_argument()` | 零依赖、启动快、兼容性稳定 | 运维脚本、CI 工具、基础库附带的轻量 CLI |
| `Click` | 装饰器 `@click.option()` | 插件化组合能力强，内置 `CliRunner` 测试工具 | 需动态挂载扩展命令的大型 CLI 框架 |
| `Typer` | 类型注解 + `Annotated` | 基于 `Click`，函数签名即参数规范，内置类型校验与补全 | 现代业务 CLI、研发脚手架与内部平台工具 |
| `Rich` | `Console` / `Table` / `Progress` | 自动检测 TTY 并在非交互输出时降级，支持表格、进度条与高亮堆栈 | 需要良好终端可读性与进度反馈的交互工具 |

结合 `Typer` 与 `Rich`（需安装依赖 `uv add typer rich`）时，依然要遵守标准三流分工：将进度条、表格与提示信息全部绑定到 `err_console = Console(stderr=True)`，让 `stdout` 保持纯净以支持下游管道解析：

```python
# 需安装第三方依赖：uv add typer rich
import json
from pathlib import Path
from typing import Annotated

from rich.console import Console
from rich.progress import track
from rich.table import Table
import typer

app = typer.Typer(help="基于类型注解的目录检查工具", no_args_is_help=True)
err_console = Console(stderr=True)


@app.command()
def inspect(
    target: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="待分析目录")],
    ext: Annotated[str, typer.Option("--ext", "-e", help="文件后缀名")] = ".py",
    output_json: Annotated[bool, typer.Option("--json", help="向 stdout 输出 JSON")] = False,
) -> None:
    files = sorted(target.rglob(f"*{ext}"))
    rows: list[dict[str, object]] = []

    for path in track(files, description="Scanning files...", console=err_console):
        rows.append({"file": str(path.relative_to(target)), "bytes": path.stat().st_size})

    if output_json:
        print(json.dumps(rows, ensure_ascii=False))
        return

    table = Table(title=f"Directory Report ({ext})")
    table.add_column("File", style="cyan")
    table.add_column("Size (Bytes)", justify="right", style="green")
    for item in rows:
        table.add_row(str(item["file"]), str(item["bytes"]))
    err_console.print(table)
```

## 习题

??? question "习题 1：实现隔离环境变量且防超时的子进程执行器"

    编写函数 `run_isolated_python(code: str, *, extra_env: dict[str, str] | None = None, timeout: float = 2.0) -> dict[str, object]`：

    1. 使用 `subprocess.run()` 和 `sys.executable` 执行 `-c <code>`，保持 `shell=False`；
    2. 仅从 `os.environ` 透传白名单系统变量（如 `PATH`、`HOME`、`USERPROFILE`、`SYSTEMROOT`、`LANG`、`LC_ALL`、`TMPDIR`、`TEMP`、`TMP`），并合并 `extra_env`，防止父进程敏感变量泄露；
    3. 正常结束时返回 `{"ok": returncode == 0, "code": returncode, "stdout": ..., "stderr": ..., "timed_out": False}`；
    4. 超时时捕获 `subprocess.TimeoutExpired`，返回 `{"ok": False, "code": None, "stdout": "", "stderr": "timeout", "timed_out": True}`。

    ??? note "参考解答"

        通过白名单过滤构造子进程环境，不开启 `check=True` 以便统一返回结构化结果，单独捕获 `TimeoutExpired`：

        ```python
        import os
        import subprocess
        import sys


        def run_isolated_python(
            code: str,
            *,
            extra_env: dict[str, str] | None = None,
            timeout: float = 2.0,
        ) -> dict[str, object]:
            whitelist = (
                "PATH", "HOME", "USERPROFILE", "SYSTEMROOT",
                "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP",
            )
            child_env = {k: os.environ[k] for k in whitelist if k in os.environ}
            child_env["PYTHONUTF8"] = "1"
            if extra_env:
                child_env.update(extra_env)

            try:
                proc = subprocess.run(
                    [sys.executable, "-c", code],
                    env=child_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "code": None,
                    "stdout": "",
                    "stderr": "timeout",
                    "timed_out": True,
                }

            return {
                "ok": proc.returncode == 0,
                "code": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
                "timed_out": False,
            }


        os.environ["_DEMO_SECRET"] = "TOP_SECRET"
        try:
            r1 = run_isolated_python(
                "import os; print(os.environ.get('_DEMO_SECRET', 'HIDDEN'), os.environ['TASK_ID'])",
                extra_env={"TASK_ID": "job-42"},
            )
        finally:
            os.environ.pop("_DEMO_SECRET", None)

        r2 = run_isolated_python("import time; time.sleep(5)", timeout=0.05)
        print(r1)
        print(r2)
        ```

        输出：

        ```text
        {'ok': True, 'code': 0, 'stdout': 'HIDDEN job-42', 'stderr': '', 'timed_out': False}
        {'ok': False, 'code': None, 'stdout': '', 'stderr': 'timeout', 'timed_out': True}
        ```

??? question "习题 2：排查并修复 `Popen.wait()` 的管道死锁问题"

    下面的函数在子进程只输出几行时正常，但输出超过数百 KB 时会永久挂起。请说明原因，并用两种方式修复：一是使用 `communicate()`，二是使用 `O(1)` 内存的逐行流式计数，最后用输出 15,000 行文本的子进程验证。

    ```python
    import subprocess
    import sys


    def buggy_run_and_count_lines(script: str) -> tuple[int, int]:
        p = subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        code = p.wait()
        lines = len(p.stdout.read().splitlines())
        return code, lines
    ```

    ??? note "参考解答"

        子进程写满约 64 KB 的 OS 匿名管道缓冲区后会阻塞在 `write()` 等待父进程读走数据，而父进程先调用 `p.wait()` 等待子进程退出，形成死锁。

        - `communicate()` 并发排空 `stdout` 与 `stderr` 后再等待进程退出；
        - 流式方式将未使用的 `stderr` 重定向到 `DEVNULL`（或合并至 `STDOUT`），父进程逐行消费 `proc.stdout`，内存占用保持在单行级别。

        ```python
        import subprocess
        import sys


        def safe_via_communicate(script: str) -> tuple[int, int]:
            with subprocess.Popen(
                [sys.executable, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            ) as proc:
                out, _err = proc.communicate(timeout=5.0)
                return proc.returncode, len(out.splitlines())


        def safe_via_streaming(script: str) -> tuple[int, int]:
            line_count = 0
            with subprocess.Popen(
                [sys.executable, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
            ) as proc:
                for _line in proc.stdout:
                    line_count += 1
                code = proc.wait(timeout=5.0)
                return code, line_count


        heavy_script = "for i in range(15000): print(f'log_record_{i:06d}')"
        print("communicate:", safe_via_communicate(heavy_script))
        print("streaming:", safe_via_streaming(heavy_script))
        ```

        输出：

        ```text
        communicate: (0, 15000)
        streaming: (0, 15000)
        ```

??? question "习题 3：用 `argparse` 实现多子命令与标准流分离的键值工具"

    编写函数 `kv_cli(argv: Sequence[str], store: dict[str, str], stdout: TextIO, stderr: TextIO) -> int`，支持两个子命令：

    1. `set <key> <value> [--nx]`：写入键值；若指定 `--nx` 且键已存在，不覆盖原值，向 `stderr` 输出错误并返回 `1`；成功则向 `stdout` 输出 `{"ok": true, "key": ...}` JSON 并返回 `0`。
    2. `get <key> [--default VAL]`：读取键值并向 `stdout` 输出 `{"key": ..., "value": ...}` JSON 返回 `0`；若键不存在且未提供 `--default`，向 `stderr` 输出错误并返回 `1`。

    ??? note "参考解答"

        通过 `add_subparsers(required=True)` 配合 `set_defaults(handler=...)` 分发子命令，正常结果走 `stdout`，错误诊断走 `stderr`：

        ```python
        import argparse
        from collections.abc import Sequence
        import io
        import json
        from typing import TextIO


        def _cmd_set(args: argparse.Namespace, store: dict[str, str], stdout: TextIO, stderr: TextIO) -> int:
            if args.nx and args.key in store:
                print(f"[ERROR] key {args.key!r} already exists (--nx)", file=stderr)
                return 1
            store[args.key] = args.value
            stdout.write(json.dumps({"ok": True, "key": args.key}) + "\n")
            return 0


        def _cmd_get(args: argparse.Namespace, store: dict[str, str], stdout: TextIO, stderr: TextIO) -> int:
            if args.key not in store and args.default is None:
                print(f"[ERROR] key {args.key!r} not found", file=stderr)
                return 1
            val = store.get(args.key, args.default)
            stdout.write(json.dumps({"key": args.key, "value": val}) + "\n")
            return 0


        def kv_cli(argv: Sequence[str], store: dict[str, str], stdout: TextIO, stderr: TextIO) -> int:
            parser = argparse.ArgumentParser(prog="kv")
            sub = parser.add_subparsers(dest="cmd", required=True)

            p_set = sub.add_parser("set")
            p_set.add_argument("key")
            p_set.add_argument("value")
            p_set.add_argument("--nx", action="store_true")
            p_set.set_defaults(handler=_cmd_set)

            p_get = sub.add_parser("get")
            p_get.add_argument("key")
            p_get.add_argument("--default", default=None)
            p_get.set_defaults(handler=_cmd_get)

            args = parser.parse_args(argv)
            return args.handler(args, store, stdout, stderr)


        mem_store: dict[str, str] = {}
        out, err = io.StringIO(), io.StringIO()
        print("set 1:", kv_cli(["set", "host", "127.0.0.1", "--nx"], mem_store, out, err))
        print("set 2:", kv_cli(["set", "host", "10.0.0.1", "--nx"], mem_store, out, err))
        print("get 1:", kv_cli(["get", "host"], mem_store, out, err))
        print("get 2:", kv_cli(["get", "port", "--default", "8080"], mem_store, out, err))
        print("stdout:\n" + out.getvalue().strip())
        print("stderr:\n" + err.getvalue().strip())
        ```

        输出：

        ```text
        set 1: 0
        set 2: 1
        get 1: 0
        get 2: 0
        stdout:
        {"ok": true, "key": "host"}
        {"key": "host", "value": "127.0.0.1"}
        {"key": "port", "value": "8080"}
        stderr:
        [ERROR] key 'host' already exists (--nx)
        ```

## 参考资料

- [Python 官方文档：`subprocess` — 子进程管理](https://docs.python.org/3/library/subprocess.html)
- [Python 官方文档：`signal` — 异步事件信号处理器](https://docs.python.org/3/library/signal.html)
- [Python 官方文档：`argparse` — 命令行选项、参数与子命令解析器](https://docs.python.org/3/library/argparse.html)
- [Python 官方文档：`shlex` — 简单词法分析](https://docs.python.org/3/library/shlex.html)
- [Python 官方文档：`atexit` — 退出处理器](https://docs.python.org/3/library/atexit.html)
- [Typer 官方文档](https://typer.tiangolo.com/) 与 [Rich 官方文档](https://rich.readthedocs.io/)
