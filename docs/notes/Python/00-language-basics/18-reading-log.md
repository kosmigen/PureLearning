# 综合练习：保存阅读记录

本文把[阅读周报](../00-getting-started/17-weekly-report.md)升级为一个可以反复运行的命令行记录程序，综合运用[异常处理](13-exceptions.md)、[文件读写](14-files.md)和[类型注解基础](17-type-hints.md)，完整走一遍需求约定、初版实现、结构重构与独立验收的过程。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

动手写代码前，先把程序拆成三件可以独立检查的事：输入时校验单条数据是否合法、保存时确保每次只追加一行独立记录、汇总时区分有效记录和损坏行。每一步都要同时考虑“第一次运行（文件尚不存在）”和“后续反复运行”的差异。

## 先明确程序行为与边界

目标是在一个新的练习目录中创建 `reading_log.py`。每次运行程序，提示用户输入本次阅读的页数，将其追加保存到 `reading-log.txt`（一天可以读多次，一行代表一次记录），然后统计并输出累计页数。

先列出核心交互与异常边界，作为写完后的验收基准：

| 操作场景 | 预期行为 |
| --- | --- |
| 首次运行，文件尚不存在，输入 `12` | 自动创建文件并写入一行 `12`，输出累计 `12` 页 |
| 再次运行，先输入 `abc`，再输入 `8` | 提示重新输入，文件只追加一行 `8`，累计 `20` 页 |
| 再次运行，输入 `0` | 记入一条有效的 `0` 页记录，有效条数加 `1`，累计仍为 `20` 页 |
| 文件中被人手改混入一行 `?` 或 `-2` | 报告出错行号，跳过该行继续汇总，且**不改动**原文件内容 |

## 第一版：先跑通追加与汇总

第一版先把最基本的功能跑通：询问有效页数、以追加模式写入文件，再重新打开文件统计总页数。

```python
def ask_pages():
    while True:
        text = input("这次读了几页？")
        try:
            pages = int(text)
        except ValueError:
            print("请输入整数。")
            continue
        if pages >= 0:
            return pages
        print("页数不能小于 0。")


def total_pages(filename):
    total = 0
    with open(filename, "r", encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            try:
                pages = int(line.strip())
            except ValueError:
                print(f"跳过第 {number} 行，格式有误。")
                continue
            if pages < 0:
                print(f"跳过第 {number} 行，页数为负。")
                continue
            total += pages
    return total


filename = "reading-log.txt"
pages = ask_pages()
with open(filename, "a", encoding="utf-8") as file:
    file.write(f"{pages}\n")

print(f"累计读了 {total_pages(filename)} 页。")
```

### 第一版的思路与三处隐患

看程序最后五行的执行顺序：先取得合法输入并追加写入，关闭文件后再重新读取汇总。由于 `"a"` 模式会在文件不存在时自动创建，因此首次运行无需提前手动建立空文件。

但实际使用和测试时会暴露三个明显缺陷：

1. **校验规则写了两遍**：`ask_pages` 和 `total_pages` 各自做了一遍 `int(...)` 与 `pages < 0` 检查，日后修改规则（例如设置单次上限）容易漏改一处。
2. **文件路径与末尾换行脆弱**：相对路径 `"reading-log.txt"` 依赖当前工作目录，换个目录启动就会读写另一份文件；另外，如果有人手工编辑文件时漏掉最后一行的换行符（例如末尾是 `12`），下次追加 `8\n` 会直接粘成 `128\n`。
3. **顶层代码无法被导入验证**：脚本底部直接调用 `ask_pages()`，在另一个测试脚本里 `import reading_log` 会立刻卡在等待键盘输入处。

## 第二版：分离纯逻辑、文件读写与入口

在动手重构前，先手算一份带坏行的日志，确保统计口径清楚无歧义（第 2 行非数字、第 4 行为负数，第 3 行的 `0` 属于有效记录）：

| 行号 | 内容 | 累计页数 | 有效条数 | 出错行号 |
| ---: | --- | ---: | ---: | --- |
| 1 | `12` | 12 | 1 | `[]` |
| 2 | `?` | 12 | 1 | `[2]` |
| 3 | `0` | 12 | 2 | `[2]` |
| 4 | `-2` | 12 | 2 | `[2, 4]` |
| 5 | `8` | 20 | 3 | `[2, 4]` |

把第二版拆成五个职责单一的函数，用 `if __name__ == "__main__":` 保护命令行入口：

```python
from collections.abc import Iterable
from pathlib import Path


def parse_pages(text: str) -> int:
    pages = int(text)
    if pages < 0:
        raise ValueError("页数不能为负")
    return pages


def ask_pages() -> int:
    while True:
        try:
            return parse_pages(input("这次读了几页？"))
        except ValueError:
            print("请输入不小于 0 的整数。")


def summarize(lines: Iterable[str]) -> tuple[int, int, list[int]]:
    total = 0
    count = 0
    bad_lines: list[int] = []
    for number, line in enumerate(lines, start=1):
        try:
            pages = parse_pages(line)
        except ValueError:
            bad_lines.append(number)
            continue
        total += pages
        count += 1
    return total, count, bad_lines


def append_record(path: Path, pages: int) -> None:
    if pages < 0:
        raise ValueError("页数不能为负")
    with path.open("a+", encoding="utf-8") as file:
        file.seek(0)
        previous = file.read()
        if previous and not previous.endswith("\n"):
            file.write("\n")
        file.write(f"{pages}\n")


def main() -> None:
    path = Path(__file__).resolve().with_name("reading-log.txt")
    append_record(path, ask_pages())
    with path.open("r", encoding="utf-8") as file:
        total, count, bad_lines = summarize(file)
    if bad_lines:
        print("跳过的行号：", bad_lines)
    print(f"有效记录 {count} 条，累计读了 {total} 页。")


if __name__ == "__main__":
    main()
```

### 第二版改进了什么

- **单一校验来源**：`parse_pages` 统一负责整数解析和非负检查。`int()` 自动忽略两侧空白和行尾 `\n`，空行、非数字和负数都会抛出 `ValueError`。交互输入捕获后重试，文件汇总捕获后记录行号并跳过。
- **统计函数与文件解耦**：`summarize` 接收任意 `Iterable[str]`，运行时传入打开的文件对象，测试时直接传入字符串列表即可，不需要真的在磁盘建文件。
- **安全处理末尾缺少换行**：`append_record` 以 `"a+"` 模式打开，先 `seek(0)` 读出已有内容；只有在文件非空且末尾不是 `"\n"` 时，先补写一个换行再写入新记录。
- **固定存储位置与真实报错**：用 `Path(__file__).resolve().with_name("reading-log.txt")` 把日志锚定在脚本同目录。如果目录不可写或文件无权限，`OSError` 会直接暴露给用户，不会误报保存成功。

> 第二版的 `append_record` 把已有文本一次性读入内存，结构清晰，对个人几千行的小日志完全够用。如果日志文件很大，或者需要多个进程并发写入，更适合改成只检查文件末尾字节，或把存储迁移到[使用 SQLite 管理记录](../02-general-programming/12-sqlite-and-local-caching.md)。

## 不碰真实记录，编写可重复验收脚本

由于入口被放进了 `if __name__ == "__main__":`，可以在 `reading_log.py` 同目录下新建 `check_log.py`，导入内部函数并结合 `tempfile.TemporaryDirectory` 做无副作用验证：

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from reading_log import append_record, summarize

assert summarize([]) == (0, 0, [])
assert summarize(["12", "?", "0", "-2", "8"]) == (20, 3, [2, 4])

with TemporaryDirectory() as folder:
    path = Path(folder) / "test-log.txt"
    path.write_text("12", encoding="utf-8")  # 模拟末尾缺少换行
    append_record(path, 8)
    assert path.read_text(encoding="utf-8") == "12\n8\n"

print("基础检查全部通过")
```

运行 `python3 check_log.py`，全部条件满足时输出 `基础检查全部通过`；任何一项不符都会抛出 `AssertionError` 并指出失败位置。

这里要分清 `assert` 和 `if ... raise ValueError` 的职责：`assert` 适合放在测试脚本或内部不变量检查里，因为以优化模式运行（`python3 -O`）时解释器会跳过所有 `assert` 语句；用户输入校验和文件数据解析必须始终使用显式条件与异常。

### 串联多步状态的端到端验收

单个函数通过还不够，把连续三次真实使用串起来，逐一核对每一步结束后文件的完整文本、有效条数、总页数与坏行号：

| 初始状态或本次操作 | 期望文件内容 | 有效条数 | 总页数 | 坏行号 |
| --- | --- | ---: | ---: | --- |
| 文件不存在，追加 `0` | `"0\n"` | 1 | 0 | `[]` |
| 再追加 `12` | `"0\n12\n"` | 2 | 12 | `[]` |
| 手工在末尾追加 `"?"`（不带换行），再追加 `8` | `"0\n12\n?\n8\n"` | 3 | 20 | `[3]` |

同时核对四项指标很重要：如果只检查总页数 `20`，漏掉 `0` 页记录的缺陷会被掩盖；如果只检查汇总结果而不检查文件全文，也看不出 `summarize` 是否意外改动了原文件。

## 后续扩展方向

完成基础版本后，可以按实际需要逐步演进这个小工具：

- **补充日期与书名**：把每行扩展为 `2026-12-16,12` 或使用标准库 `csv` / `json` 存储结构化字段，方便按天、按周或按书目聚合。
- **增加命令行参数**：引入标准库 `argparse`，支持 `reading_log.py --summary` 只看汇总不提示录入，或 `reading_log.py --add 15` 一行命令完成记录。
- **切换结构化存储**：记录量增多或需要多条件查询时，直接改用[使用 SQLite 管理记录](../02-general-programming/12-sqlite-and-local-caching.md)替代纯文本逐行扫描。

## 习题

??? question "习题 1：实现三步端到端验收并确认只读统计不改文件"

    按正文的“三步状态验收表”，在 `TemporaryDirectory` 中完整模拟以下过程并核对每一步的文件内容与统计结果：

    1. 初始文件不存在，调用 `append_record(path, 0)`；
    2. 调用 `append_record(path, 12)`；
    3. 直接用 `"a"` 模式向文件末尾写入无换行的 `"?"`，再调用 `append_record(path, 8)`；
    4. 连续两次打开文件调用 `summarize(file)`，确认两次结果均为 `(20, 3, [3])`，且文件内容始终保持 `"0\n12\n?\n8\n"`。

    ??? note "参考解答"

        ```python
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from reading_log import append_record, summarize

        with TemporaryDirectory() as folder:
            path = Path(folder) / "reading-log.txt"

            append_record(path, 0)
            print("步骤 1 文件内容:", repr(path.read_text(encoding="utf-8")))

            append_record(path, 12)
            print("步骤 2 文件内容:", repr(path.read_text(encoding="utf-8")))

            with path.open("a", encoding="utf-8") as file:
                file.write("?")

            append_record(path, 8)
            for round_no in range(1, 3):
                with path.open("r", encoding="utf-8") as file:
                    print(f"第 {round_no} 次统计:", summarize(file))

            print("最终文件内容:", repr(path.read_text(encoding="utf-8")))
        ```

        预期输出：

        ```text
        步骤 1 文件内容: '0\n'
        步骤 2 文件内容: '0\n12\n'
        第 1 次统计: (20, 3, [3])
        第 2 次统计: (20, 3, [3])
        最终文件内容: '0\n12\n?\n8\n'
        ```

        如果删掉 `append_record` 里补换行的判断，末尾会粘成 `"?8\n"`，第 3 行会一起被当作坏行，统计结果会错误地变成 `(12, 2, [3])`。

??? question "习题 2：用 `O(1)` 内存检查文件末尾是否缺少换行"

    第二版的 `append_record` 为了检查末尾换行，把整个文件读进了内存。请改写 `append_record(path, pages)`：仅当文件已存在且大小大于 `0` 时，以 `"rb"` 模式定位到文件最后一个字节（`file.seek(-1, 2)`），检查它是否为 `b"\n"`，再以 `"a"` 模式写入必要的前置换行与新记录。在临时目录里测试空文件、无末尾换行文件和正常换行文件三种情况。

    ??? note "参考解答"

        ```python
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory


        def append_record_fast(path: Path, pages: int) -> None:
            if pages < 0:
                raise ValueError("页数不能为负")

            needs_newline = False
            if path.exists() and path.stat().st_size > 0:
                with path.open("rb") as raw_file:
                    raw_file.seek(-1, os.SEEK_END)
                    needs_newline = raw_file.read(1) != b"\n"

            with path.open("a", encoding="utf-8") as file:
                if needs_newline:
                    file.write("\n")
                file.write(f"{pages}\n")


        with TemporaryDirectory() as folder:
            p1 = Path(folder) / "new.txt"
            append_record_fast(p1, 10)

            p2 = Path(folder) / "no_nl.txt"
            p2.write_text("12", encoding="utf-8")
            append_record_fast(p2, 8)

            p3 = Path(folder) / "with_nl.txt"
            p3.write_text("12\n", encoding="utf-8")
            append_record_fast(p3, 8)

            print("新建文件:", repr(p1.read_text(encoding="utf-8")))
            print("缺换行文件:", repr(p2.read_text(encoding="utf-8")))
            print("正常换行文件:", repr(p3.read_text(encoding="utf-8")))
        ```

        输出：

        ```text
        新建文件: '10\n'
        缺换行文件: '12\n8\n'
        正常换行文件: '12\n8\n'
        ```

        在二进制模式下 `seek(-1, os.SEEK_END)` 只读取最后 1 个字节，无论日志文件有多大，内存开销始终是常量 `O(1)`。

??? question "习题 3：扩展日志格式为 `日期,页数` 并按天汇总"

    假设日志格式升级为每行 `YYYY-MM-DD,页数`（例如 `2026-12-15,12`）。编写函数 `summarize_by_day(lines: Iterable[str]) -> tuple[dict[str, int], list[int]]`，按日期累加有效页数，遇到缺少逗号、空日期、非整数或负页数的行时记录 1 起始行号并跳过。用 `["2026-12-15,12", "bad", "2026-12-15,8", "2026-12-16,-1", "2026-12-16,0"]` 验证输出。

    ??? note "参考解答"

        ```python
        from collections.abc import Iterable


        def summarize_by_day(lines: Iterable[str]) -> tuple[dict[str, int], list[int]]:
            daily: dict[str, int] = {}
            bad_lines: list[int] = []
            for number, line in enumerate(lines, start=1):
                parts = line.strip().split(",")
                if len(parts) != 2:
                    bad_lines.append(number)
                    continue
                day, raw_pages = parts[0].strip(), parts[1].strip()
                if not day:
                    bad_lines.append(number)
                    continue
                try:
                    pages = int(raw_pages)
                    if pages < 0:
                        raise ValueError("页数不能为负")
                except ValueError:
                    bad_lines.append(number)
                    continue
                daily[day] = daily.get(day, 0) + pages
            return daily, bad_lines


        sample = [
            "2026-12-15,12",
            "bad",
            "2026-12-15,8",
            "2026-12-16,-1",
            "2026-12-16,0",
        ]
        print(summarize_by_day(sample))
        ```

        输出：

        ```text
        ({'2026-12-15': 20, '2026-12-16': 0}, [2, 4])
        ```

## 参考资料

- [Python 标准库：`pathlib` — Object-oriented filesystem paths](https://docs.python.org/3/library/pathlib.html)
- [Python 标准库：`tempfile` — Generate temporary files and directories](https://docs.python.org/3/library/tempfile.html)
- [Python 标准库：`__main__` — Top-level code environment](https://docs.python.org/3/library/__main__.html)
- [Python 标准库：`io` — Core tools for working with streams](https://docs.python.org/3/library/io.html)
