# 通用编程

本栏目梳理 Python 标准库与常用工具在日常开发中的核心用法，覆盖文本处理、专用容器、日期时区、文件系统、序列化、进程交互、并发与网络通信以及本地存储。示例基于 Python 3.14（标准库语法普遍适用于 Python 3.12+）。

如果你想先看一个完整的脚本示例，可以从[阅读记录](../00-language-basics/18-reading-log.md)或[自动化脚本](../05-applications/automation.md)入手，再按实际需求查阅下表中的专题。处理本地文件时，通常先读前两行即可覆盖大多数场景。

## 专题索引

| 任务场景 | 相关内容 |
| :--- | :--- |
| 找到文件，按行读写 | [路径](04-filesystem-and-paths.md#pathlibpath) · [目录遍历](04-filesystem-and-paths.md#_3) · [流式读取](05-io-streams-and-serialization.md#_1) |
| 清理文字，保存结果 | [文本处理](01-text-and-regex.md) · [正则表达式](01-text-and-regex.md#re) · [JSON、CSV、TOML](05-io-streams-and-serialization.md#json-jsonl-csv-toml) · [压缩归档](05-io-streams-and-serialization.md#_4) |
| 统计频次，按时间整理 | [collections](02-collections-and-algorithms.md#collections) · [迭代工具](../01-language/07-iterators-and-context.md) · [日期与时区](03-datetime-and-timezone.md) |
| 在终端运行工具 | [运行环境](07-os-processes-and-cli.md) · [子进程](07-os-processes-and-cli.md#subprocess) · [信号](07-os-processes-and-cli.md#signal) · [命令行参数](07-os-processes-and-cli.md#cli_1) |
| 与其他程序通信 | [Socket](10-socket-and-network-protocols.md) · [TCP](10-socket-and-network-protocols.md#tcp-framing) · [UDP](10-socket-and-network-protocols.md#udp) · [HTTP](11-http-tls-and-websocket.md#http-urllibrequest-httpx) · [WebSocket](11-http-tls-and-websocket.md#websocket) |
| 同时处理多份任务 | [线程](08-threading-and-multiprocessing.md#threading) · [进程](08-threading-and-multiprocessing.md#multiprocessing) · [执行器](08-threading-and-multiprocessing.md#concurrentfutures) · [asyncio](09-asyncio-and-structured-concurrency.md) |
| 长期保存或核对数据 | [SQLite 与缓存](12-sqlite-and-local-caching.md) · [哈希摘要](06-crypto-hashing-and-random.md#hashlib) · [随机数](06-crypto-hashing-and-random.md#randomsecrets) |

## 从内存样本到真实文件

处理结构化文本时，尽量把“解析计算”与“文件读写”拆开。先编写接收类文件对象的纯函数，用 `io.StringIO` 在内存中验证边界条件，确认解析规则无误后再接入磁盘文件。

假设采集设备上报了一份 CSV，同一个站点可能出现多次：要求汇总各站点的读数总和、保留零值，并在遇到坏行时记录对应行号返回给调用方。

```python
import csv
from collections import Counter
from io import StringIO


def totals(file):
    counts, bad = Counter(), []
    reader = csv.DictReader(file)
    if reader.fieldnames != ["site", "count"]:
        raise ValueError("需要 site 和 count 两列")

    for row in reader:
        name = (row["site"] or "").strip()
        try:
            if not name or row["count"] is None or None in row:
                raise ValueError("字段不完整")
            value = int(row["count"])
            if value < 0:
                raise ValueError("读数为负")
        except ValueError:
            bad.append(reader.line_num)
        else:
            counts[name] += value

    return dict(counts), bad


sample = 'site,count\nA,8\n"B,东",0\nA,4\nC,?\n'
print(totals(StringIO(sample)))
```

输出：

```text
({'A': 12, 'B,东': 0}, [5])
```

这段逻辑把几个容易疏漏的边界交给了标准库和显式校验：

- `"B,东"` 内部的逗号属于字段值而不是列分隔符，交给 `csv.DictReader` 可以按引号规则正确解析，不会像手写 `line.split(",")` 那样把列拆错；
- 表头不符合预期会让整份文件的字段解释失去依据，因此直接抛出 `ValueError` 终止；
- 当某一行列数多于表头时，`csv.DictReader` 会把多余列放到键 `None` 下，列数不足时缺失列的值为 `None`，通过检查 `None in row` 与 `row["count"] is None` 可以一并拦截；
- 第 5 行的数量无法转为整数，函数将物理行号 `reader.line_num` 收集到 `bad` 列表中交由调用方处理（当字段内包含换行符时，`reader.line_num` 表示当前记录结束时读到的物理行号）。

切换到真实磁盘文件时，解析函数 `totals` 不需要做任何改动，只需在外层补上路径定位、编码声明与上下文关闭：

```python
from pathlib import Path

path = Path("counts.csv")
with path.open(encoding="utf-8", newline="") as file:
    counts, bad = totals(file)
print(counts, bad)
```

读写 CSV 文件时传入 `newline=""` 是 `csv` 模块的固定要求，它可以防止文本层与 `csv` 解析器重复处理换行符（在 Windows 上尤其明显）。

## 需求扩展时的常见边界

从单文件脚本演进到批处理工具或常驻服务时，错误往往出现在输入范围、时间边界、幂等性与并发共享上。下表总结了常见的需求变化及其检查方法：

| 需求变化 | 容易出错的地方 | 建议检查方式 |
| :--- | :--- | :--- |
| 输入从单文件变成整个目录 | 匹配到备份/临时文件、不同系统遍历顺序不一致 | 先打印实际命中的文件名列表，并在测试目录放入不该匹配的干扰文件 |
| 按日统计带时区的事件 | 午夜附近记录落到错误自然日、混用 Naive 与 Aware 时间 | 构造同一瞬间的两个不同时区表示，验证汇总日期与差值是否一致 |
| 中途失败后重新导入 | 同一批记录被重复累加，产生脏数据 | 对同一份输入连续执行两次导入，检查唯一键约束与 SQLite 事务回滚 |
| 同时处理多份文件 | 多个工作单元并发写入同一共享字典或输出文件 | 每个任务只返回独立的局部结果，由主控流程最后统一归并 |
| 统计耗时或设置超时 | 用 `time.time()` 计算耗时，系统 NTP 校时后出现负值或跳变 | 耗时统计用 `time.perf_counter_ns()`，超时与 TTL 用 `time.monotonic_ns()` |
| 提升吞吐量引入并发 | 把阻塞 I/O 直接放进协程，或对纯 CPU 计算盲目开多线程 | 先保留一份可对照结果的顺序实现，再按 I/O 密集 / CPU 密集选型并实测耗时与内存 |

处理本地数据时，建议先写一个清晰的顺序执行版本作为基线。后续无论引入多线程、多进程还是 `asyncio`，都可以拿基线版本核对输出是否正确，再比较真实耗时与内存占用。如果数据量只有几兆或单份小文件，引入并发带来的调度和序列化开销往往大于收益。

## 习题

??? question "习题 1：验证用户态写缓冲与显式 `flush()` 的可见性"

    在一个临时目录中用 `open(path, "w", encoding="utf-8")` 打开文件并写入短字符串 `"hello buffer"`。在尚未退出 `with` 块且尚未调用 `flush()` 时，读取 `path.stat().st_size` 观察磁盘上的文件大小；随后调用 `f.flush()` 再次检查文件大小。解释两次读数不同的原因，并写出验证代码。

    ??? note "参考解答"

        `"hello buffer"` 远小于默认用户态缓冲区（通常为 8192 字节），写入时数据会先留在 `TextIOWrapper` / `BufferedWriter` 的用户态内存中，此时操作系统看到的磁盘文件大小仍为 `0`。调用 `flush()` 或退出 `with` 块关闭文件后，缓冲数据才提交给内核。

        ```python
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "demo.txt"
            with target.open("w", encoding="utf-8") as f:
                f.write("hello buffer")
                size_before = target.stat().st_size

                f.flush()
                size_after = target.stat().st_size

        print(f"flush 前: {size_before} B, flush 后: {size_after} B")
        ```

        输出：

        ```text
        flush 前: 0 B, flush 后: 12 B
        ```

??? question "习题 2：对比 `time.time()`、`time.monotonic()` 与 `time.perf_counter()` 并实现计时器"

    简述 `time.time()`、`time.monotonic()` 与 `time.perf_counter()` 三者的区别，并实现一个上下文管理器 `Timer`，用纳秒精度测量代码块的毫秒耗时（保留两位小数）。

    ??? note "参考解答"

        - `time.time()` 返回系统挂钟时间（Unix 时间戳），受 NTP 校时或手动修改系统时间影响，可能向过去回跳或向前突变，只适合记录日历时间，不适合测量耗时。
        - `time.monotonic()` 是单调递增时钟，保证不会因系统校时而倒退，适合超时控制、任务调度和缓存过期判断。
        - `time.perf_counter()` 同样单调，且选用平台最高分辨率计时源，专门用于测量短时间代码片段的执行耗时；其整数版本 `time.perf_counter_ns()` 可避免浮点舍入误差。

        ```python
        from dataclasses import dataclass
        import time


        @dataclass
        class Timer:
            elapsed_ms: float = 0.0

            def __enter__(self) -> "Timer":
                self._start = time.perf_counter_ns()
                return self

            def __exit__(self, exc_type, exc_val, exc_tb) -> None:
                self.elapsed_ms = round((time.perf_counter_ns() - self._start) / 1_000_000, 2)


        with Timer() as timer:
            total = sum(i * i for i in range(100_000))

        print(f"total={total}, 耗时={timer.elapsed_ms:.2f} ms")
        ```

??? question "习题 3：根据负载特征选择并发模型"

    判断以下四个场景分别适合使用 `ThreadPoolExecutor`、`ProcessPoolExecutor` 还是 `asyncio`，并简述理由：

    1. 同时向 2000 台远程服务器发起轻量级 HTTP 健康检查并汇总状态；
    2. 对本地目录中 80 张高分辨率无损 PNG 图片批量执行像素级高斯模糊并重新压缩；
    3. 在小型脚本中并发调用 10 次第三方同步 SDK（内部使用阻塞 `socket` 且没有异步接口）；
    4. 维护一个承载 5000 个浏览器长连接实时推送消息的 WebSocket 网关。

    ??? note "参考解答"

        1. **2000 个并发 HTTP 健康检查：选 `asyncio`**（配合 `httpx.AsyncClient` 与 `asyncio.Semaphore` 限流）。这是高并发网络 I/O 等待型任务，单线程事件循环无需创建数千个操作系统线程，内存和上下文切换成本低。
        2. **80 张大图像素计算与重编码：选 `ProcessPoolExecutor`**。这是典型的 CPU 密集型计算；在标准带 GIL 的解释器中，多线程无法并行执行纯 Python 计算，使用与 CPU 核心数匹配的进程池才能利用多核（如底层依赖释放 GIL 的 C 扩展，也需结合实测再决定是否可用线程）。
        3. **10 次同步阻塞 SDK 调用：选 `ThreadPoolExecutor`**（如果在异步程序中调用，可用 `asyncio.to_thread`）。并发规模小且 SDK 不支持非阻塞接口，直接放进协程会阻塞整个事件循环；交给线程池最直接，网络等待期间会自动释放 GIL。
        4. **5000 个长连接 WebSocket 网关：选 `asyncio`**。长连接大部分时间处于空闲等待状态，如果按一连接一线程分配，仅线程栈就会占用大量内存；基于操作系统 I/O 多路复用的事件循环可以用极低内存维持数千并发连接。

## 参考资料

- [The Python Standard Library](https://docs.python.org/3/library/index.html)
- [csv — CSV File Reading and Writing](https://docs.python.org/3/library/csv.html)
- [io — Core tools for working with streams](https://docs.python.org/3/library/io.html)
- [pathlib — Object-oriented filesystem paths](https://docs.python.org/3/library/pathlib.html)
