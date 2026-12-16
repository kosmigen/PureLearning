# 自动化脚本：汇总多个阅读记录文件

本文承接[阅读记录](../00-language-basics/18-reading-log.md)，将单文件记录扩展为一个只读的批量汇总脚本：自动扫描目录中的各周阅读文件、跳过损坏行并输出分周统计与总计，再逐步收紧文件名匹配规则并在临时目录中独立验收。示例基于 Python 3.14（标准库语法适用于 Python 3.12+）。

写批处理脚本时，优先把“确定输入范围”和“执行统计”拆开，并始终保持只读——不改写原始文件，方便出错后随时重跑核对。

## 准备样本数据

新建一个练习目录，在其中创建两个 UTF-8 文本文件。每行记录一次阅读的非负整数页数，第二个文件故意留一处非法内容，用来观察脚本的容错行为。

`reading-01.txt`：

```text
12
20
26
```

`reading-02.txt`：

```text
8
?
14
```

## 先确认命中的文件范围

动手做统计前，先确认脚本扫描到的文件列表是否符合预期。把下面代码保存为 `summary.py`，在样本所在目录的终端运行 `python summary.py`（Windows）或 `python3 summary.py`（macOS、Linux）：

```python
from pathlib import Path

for path in sorted(Path(".").glob("reading-*.txt")):
    if path.is_file():
        print(path.name)
```

输出：

```text
reading-01.txt
reading-02.txt
```

这里有三个小细节在批处理脚本中很实用：

- `Path(".")` 指向当前工作目录；如果终端里一行也没有打印，先用 `print(Path.cwd())` 检查脚本启动时所处的目录。
- `glob("reading-*.txt")` 在不同操作系统和文件系统下的返回顺序不固定，包一层 `sorted(...)` 能让每次输出顺序稳定，便于肉眼核对。
- `path.is_file()` 会过滤掉恰好同名但实际是子目录的路径，避免后续打开文件时触发 `IsADirectoryError`。

## 实现单文件统计与多文件汇总

确认文件范围无误后，将 `summary.py` 替换为完整统计版本：逐行读取每个文件、校验非负整数、跳过异常行并给出行号提示，最后汇总全部文件页数。

```python
from pathlib import Path


def count_pages(path: Path) -> int:
    total = 0
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                pages = int(text)
            except ValueError:
                print(f"{path.name} 第 {number} 行格式有误，已跳过")
                continue
            if pages < 0:
                print(f"{path.name} 第 {number} 行为负数，已跳过")
                continue
            total += pages
    return total


grand_total = 0
for path in sorted(Path(".").glob("reading-*.txt")):
    if path.is_file():
        pages = count_pages(path)
        print(f"{path.name} 共 {pages} 页")
        grand_total += pages

print(f"合计 {grand_total} 页")
```

输出：

```text
reading-01.txt 共 58 页
reading-02.txt 第 2 行格式有误，已跳过
reading-02.txt 共 22 页
合计 80 页
```

`count_pages` 每次调用都会把 `total` 重置为 `0`，只负责单个文件；`grand_total` 在外层循环中跨文件累加。相比直接对空行报错，`if not text: continue` 可以自然忽略文件末尾多余空行。整个过程以只读模式打开文件，把 `reading-02.txt` 中的 `?` 改成 `10` 再重新运行，总数就会从 `80` 变为 `90`。

## 收紧文件名规则并分离入口

脚本长期反复使用时，最容易出问题的是**输入范围过宽**。如果先前生成的 `reading-log.txt` 或手工留下的 `reading-01-backup.txt` 也在当前目录，它们同样符合 `reading-*.txt`，同一批记录会被重复统计。

如果约定每周文件统一为 `reading-` 加两位数字，可以改用 `folder.iterdir()` 配合 `re.fullmatch` 做完整文件名匹配；同时把核心函数与命令行入口通过 `if __name__ == "__main__":` 隔开，让外部代码可以安全导入函数，并支持通过命令行参数指定任意目标目录（默认当前目录）。

将 `summary.py` 更新如下：

```python
from pathlib import Path
import re
import sys


WEEKLY_PATTERN = re.compile(r"reading-[0-9]{2}\.txt")


def count_pages(path: Path) -> int:
    total = 0
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                pages = int(text)
            except ValueError:
                print(f"{path.name} 第 {number} 行格式有误，已跳过")
                continue
            if pages < 0:
                print(f"{path.name} 第 {number} 行为负数，已跳过")
                continue
            total += pages
    return total


def weekly_files(folder: Path) -> list[Path]:
    return sorted(
        path
        for path in folder.iterdir()
        if path.is_file() and WEEKLY_PATTERN.fullmatch(path.name)
    )


def summary(folder: Path) -> list[tuple[str, int]]:
    return [(path.name, count_pages(path)) for path in weekly_files(folder)]


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    if not target.is_dir():
        print(f"目录不存在: {target}")
        raise SystemExit(1)

    rows = summary(target)
    if not rows:
        print("指定目录没有匹配的周记录文件")
        return

    for name, pages in rows:
        print(f"{name} 共 {pages} 页")
    print(f"合计 {sum(pages for _, pages in rows)} 页")


if __name__ == "__main__":
    main()
```

重构后有几点直接改善：

- **区分“无文件”与“合计零页”**：空目录会明确输出“没有匹配的周记录文件”；只有确实存在周文件且有效记录之和为 `0` 时，才会输出 `合计 0 页`。
- **先汇总再统一展示**：`summary(target)` 返回 `[(文件名, 页数), ...]` 列表，坏行告警会在统计阶段输出，随后逐周打印整齐的汇总行。
- **不绑定工作目录**：既可以在数据目录里直接运行 `python3 summary.py`，也可以在任意路径下运行 `python3 summary.py ./reading_notes`。

## 在临时目录中独立验收

真实数据目录里往往混有历史文件和备份文件，直接拿自己的记录做测试既不方便覆盖边界情况，也有误操作风险。利用标准库 `tempfile.TemporaryDirectory` 可以在每次运行时构造干净的临时目录，退出 `with` 块后自动清理。

在 `summary.py` 同级创建 `verify_summary.py`，重点核对四件事：空目录行为、干扰文件是否被排除、连续运行两次是否幂等、原始文件内容是否未被改动。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from summary import summary


with TemporaryDirectory() as folder:
    root = Path(folder)

    # 1. 空目录返回空列表
    print("空目录结果:", summary(root))

    # 2. 写入正常周文件与容易误匹配的干扰文件
    samples = {
        "reading-02.txt": "8\n?\n14",
        "reading-01.txt": "12\n20\n26\n",
        "reading-log.txt": "100\n",
        "reading-01-backup.txt": "200\n",
    }
    for name, content in samples.items():
        (root / name).write_text(content, encoding="utf-8")

    # 3. 连续汇总两次，核对逐周结果与幂等性
    first_run = summary(root)
    second_run = summary(root)
    expected = [("reading-01.txt", 58), ("reading-02.txt", 22)]

    print("首次汇总:", first_run)
    print("与预期一致:", first_run == expected and second_run == expected)

    # 4. 确认脚本未改动任何原始文件
    unchanged = all(
        (root / name).read_text(encoding="utf-8") == content
        for name, content in samples.items()
    )
    print("原文件未改动:", unchanged)
```

输出：

```text
空目录结果: []
reading-02.txt 第 2 行格式有误，已跳过
reading-02.txt 第 2 行格式有误，已跳过
首次汇总: [('reading-01.txt', 58), ('reading-02.txt', 22)]
与预期一致: True
原文件未改动: True
```

验收时逐周比对 `[('reading-01.txt', 58), ('reading-02.txt', 22)]`，而不是只核对总计 `80`。如果某条记录错归到了另一周，仅看总和往往发现不了问题。

## 编写本地自动化脚本的实用习惯

- **先列出目标，再执行处理**：尤其是涉及重命名、归档或删除的脚本，先打印匹配到的文件路径并加一个 `--dry-run` 预演开关，比事后恢复省心得多。
- **始终显式声明编码**：在 Windows 上 `open()` 未指定编码时可能回退到本地代码页而非 UTF-8，读写文本文件统一写 `encoding="utf-8"`。
- **数据与脚本分开存放**：将练习目录与真实记录目录隔离，避免误把样例数据算进真实统计，或把汇总结果文件再次扫入下一次统计。

更多路径遍历、正则匹配与命令行参数解析细节，可结合阅读[路径与文件系统](../02-general-programming/04-filesystem-and-paths.md)和[进程与命令行工具](../02-general-programming/07-os-processes-and-cli.md)。

## 习题

??? question "习题 1：把周编号限制在 01 到 53 之间"

    当前规则 `r"reading-[0-9]{2}\.txt"` 会匹配 `reading-00.txt` 和 `reading-54.txt`。如果一年最多有 53 周，如何调整 `weekly_files` 的筛选条件，使脚本只保留编号在 `01` 到 `53` 之间的周文件？

    ??? note "参考解答"

        保留 `WEEKLY_PATTERN.fullmatch(path.name)` 之后，追加范围判断 `1 <= int(path.stem[-2:]) <= 53`。由于 Python 的 `and` 具有短路求值特性，只有文件名先通过正则完整匹配，才会切片并转换为整数，不会触发 `ValueError`：

        ```python
        from pathlib import Path
        import re

        WEEKLY_PATTERN = re.compile(r"reading-([0-9]{2})\.txt")


        def weekly_files(folder: Path) -> list[Path]:
            matched: list[Path] = []
            for path in folder.iterdir():
                if not path.is_file():
                    continue
                m = WEEKLY_PATTERN.fullmatch(path.name)
                if m and 1 <= int(m.group(1)) <= 53:
                    matched.append(path)
            return sorted(matched)
        ```

        验收时可在临时目录中同时放入 `reading-00.txt`、`reading-01.txt`、`reading-53.txt` 和 `reading-54.txt`，确认只返回中间两个文件。

??? question "习题 2：让统计函数返回坏行清单而不是直接打印"

    目前 `count_pages` 遇到坏行时直接调用 `print()`，导致调用方（例如生成报告或写入日志的程序）无法拿到具体哪些行出错。请改造 `count_pages`，返回 `(total, bad_lines)` 元组（其中 `bad_lines` 为出错行号与原因的列表），并展示汇总输出效果。

    ??? note "参考解答"

        把错误收集为结构化数据返回，让展示逻辑留在 `main()` 或调用层，函数更容易复用和测试：

        ```python
        from pathlib import Path


        def count_pages(path: Path) -> tuple[int, list[tuple[int, str]]]:
            total = 0
            bad_lines: list[tuple[int, str]] = []
            with path.open(encoding="utf-8") as file:
                for number, line in enumerate(file, start=1):
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        pages = int(text)
                    except ValueError:
                        bad_lines.append((number, "格式有误"))
                        continue
                    if pages < 0:
                        bad_lines.append((number, "页数为负"))
                        continue
                    total += pages
            return total, bad_lines
        ```

        调用方遍历结果后，既可以先打印各周统计表，也可以在末尾集中汇总“共跳过 N 处异常行”，或者将异常清单单独写入审计日志。

??? question "习题 3：为汇总脚本增加 CSV 导出选项"

    使用标准库 `argparse` 和 `csv`，编写一个 `export_csv(rows, output_path)` 函数，将 `summary(folder)` 返回的 `[("reading-01.txt", 58), ("reading-02.txt", 22)]` 写入带表头 `file,pages` 的 CSV 文件，同时注意避免写入空行。

    ??? note "参考解答"

        使用 `csv.writer` 写入 CSV 时，打开文件必须传 `newline=""`，避免在 Windows 平台上出现行间多出空行的问题：

        ```python
        import csv
        from pathlib import Path


        def export_csv(rows: list[tuple[str, int]], output_path: Path) -> None:
            with output_path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["file", "pages"])
                writer.writerows(rows)
        ```

        在命令行入口中用 `argparse.ArgumentParser` 增加可选参数 `--output`（类型为 `Path`）；当用户传入 `--output report.csv` 时调用 `export_csv(rows, args.output)` 即可。注意导出文件命名不要匹配 `reading-NN.txt`，以免被下一次统计误扫入。

## 参考资料

- [pathlib — Object-oriented filesystem paths](https://docs.python.org/3/library/pathlib.html)
- [re — Regular expression operations](https://docs.python.org/3/library/re.html)
- [tempfile — Generate temporary files and directories](https://docs.python.org/3/library/tempfile.html)
- [argparse — Parser for command-line options, arguments and sub-commands](https://docs.python.org/3/library/argparse.html)
