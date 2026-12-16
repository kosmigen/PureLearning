# 文件读写

本文介绍 Python 的文件打开模式、文本编码、`with` 上下文管理、常用读写方法、文件指针与换行符细节，以及 `pathlib.Path` 路径操作基础。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

程序退出后，内存里的变量随之消失。要让配置、日志或业务记录留到下次运行，需要通过文件系统读写持久化数据。打开文件前通常要明确三件事：文件位置、打开模式，以及文本编码。

## 打开文件与 `with` 上下文管理

使用内置函数 `open()` 打开文件，并配合 `with` 语句管理文件生命周期。离开 `with` 代码块时，Python 会自动刷新缓冲区并关闭文件，即使代码块内部发生了异常也不例外。

下面借助标准库 `tempfile.TemporaryDirectory` 在临时目录里演示追加写入和逐行读取（运行结束后临时目录会自动清理，不会弄乱当前工作目录）：

```python
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as folder:
    log_path = Path(folder) / "expenses.txt"

    with open(log_path, "a", encoding="utf-8") as file:
        file.write("18.5\n")
        file.write("32.0\n")

    total = 0.0
    with open(log_path, "r", encoding="utf-8") as file:
        for line in file:
            total += float(line.strip())

    print(f"累计支出：{total:.1f} 元")
```

输出：

```text
累计支出：50.5 元
```

如果不使用 `with` 而只调用 `open()` 后忘记 `file.close()`，写入的数据可能滞留在内存缓冲区里尚未落盘，同时在循环打开大量文件时会耗尽操作系统的文件描述符限额。

## 打开模式与编码

### 常见打开模式

打开文件前先决定是否允许清空或覆盖原有内容：

| 模式 | 文件不存在时 | 文件已存在时 | 常见用途 |
| --- | --- | --- | --- |
| `"r"` | 抛出 `FileNotFoundError` | 从开头读取（默认模式） | 只读配置、日志或数据文件 |
| `"w"` | 创建新文件 | **立即清空原内容** | 生成全新输出文件 |
| `"a"` | 创建新文件 | 保留原内容，写入追加到末尾 | 持续追加日志或历史记录 |
| `"x"` | 创建新文件 | 抛出 `FileExistsError` | 防止误覆盖已有文件 |
| `"r+"` / `"w+"` / `"a+"` | 同对应主模式 | 同时允许读写 | 既需读取又需更新（注意指针位置） |

以上创建行为都要求父目录已经存在，并且当前进程具有写入权限，否则会抛出 `FileNotFoundError` 或 `PermissionError`。

### 文本模式与二进制模式

- **文本模式**（默认，如 `"r"`、`"w"`、`"a"`）：自动把磁盘字节按指定编码解码为 `str`，写入时再编码回字节。跨平台代码应始终显式传入 `encoding="utf-8"`，避免不同操作系统（尤其是 Windows 常见 GBK / CP936 区域设置）默认编码不一致导致的 `UnicodeDecodeError`。读取带 UTF-8 BOM 的外部文件（如部分 Excel 导出的 CSV）时，可使用 `encoding="utf-8-sig"` 自动剥离文件头的 `\ufeff`。
- **二进制模式**（在模式后加 `"b"`，如 `"rb"`、`"wb"`、`"ab"`）：直接读写原始 `bytes`，不做编码解码，也不做换行符转换，因此**不能**传入 `encoding` 或 `newline` 参数。图片、压缩包、PDF 和网络原始报文都应使用二进制模式。

```python
from io import BytesIO

# 以内存字节流模拟二进制文件，检查 PNG 文件头魔数
png_header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
with BytesIO(png_header) as stream:
    magic = stream.read(8)
    print(magic)
    print("是否为 PNG 头：", magic == b"\x89PNG\r\n\x1a\n")
```

输出：

```text
b'\x89PNG\r\n\x1a\n'
是否为 PNG 头： True
```

## 读取与写入的常用方法

### 读取方法对比

| 方法 | 返回类型 | 行为特点 | 适用场景 |
| --- | --- | --- | --- |
| `for line in file:` | 每次产出一行 `str` | 惰性逐行迭代，内存占用低 | 绝大多数文本文件与大文件 |
| `file.read(size=-1)` | `str`（或 `bytes`） | 从当前位置读完剩余内容；指定 `size` 时最多读 `size` 个字符/字节 | 小文件一次性读取，或按固定块流式读取 |
| `file.readline()` | `str`（或 `bytes`） | 每次读一行；空行返回 `"\n"`，到达文件末尾返回 `""` | 需要精细控制首行表头或分段读取 |
| `file.readlines()` | `list[str]` | 一次把剩余所有行读入列表 | 明确知道文件很小、需要随机索引行号时 |

### 写入方法

- `file.write(text)`：写入一个字符串（二进制模式为 `bytes`），返回写入的字符数（或字节数），**不会**自动补换行符。
- `file.writelines(lines)`：把可迭代对象中的字符串依次写入文件，同样**不会**自动补换行符，每项需自带 `"\n"`。
- `print("done", file=file)`：借助 `print` 的 `sep` 与 `end` 特性写入文本文件，默认自动换行，写简单报告时很方便。

## 文件指针、二次读取与换行符

### 为什么第二次 `read()` 什么也没有

每个打开的文件对象内部都维护着一个**当前读写位置**（文件指针）。每次读取或写入都会推进这个位置；读到文件末尾后，再次调用 `read()` 或 `readline()` 只会得到空字符串 `""`。

下面用标准库 `io.StringIO` 在内存中模拟文本文件，观察指针移动与 `seek(0)` 回到开头的效果：

```python
from io import StringIO

with StringIO("alpha\n\nbeta") as file:
    print("第 1 次 readline:", repr(file.readline()))
    print("第 2 次 readline:", repr(file.readline()))
    print("读完剩余内容:", repr(file.read()))
    print("到末尾后再读:", repr(file.read()))
    file.seek(0)
    print("seek(0) 后 readlines:", file.readlines())

print("离开 with 后是否已关闭:", file.closed)
```

输出：

```text
第 1 次 readline: 'alpha\n'
第 2 次 readline: '\n'
读完剩余内容: 'beta'
到末尾后再读: ''
seek(0) 后 readlines: ['alpha\n', '\n', 'beta']
离开 with 后是否已关闭: True
```

留意第 2 次 `readline()` 与第 4 次读取的差别：文件里的空白行会读到 `'\n'`，只有真正到达文件末尾（EOF）时才返回空字符串 `''`。

调用 `file.tell()` 可以记录当前偏移量，之后传回 `file.seek(pos)` 恢复读取位置。但在文本模式下，UTF-8 等变长编码的字符数与字节数并不一致，不要把 `tell()` 返回的值直接当成“已经读了多少个字符”，也不建议对文本流随意按任意正整数偏移 `seek()`。

### 换行符归谁管与末尾无换行陷阱

逐行遍历文本文件时，除了可能省略换行的最后一行外，每一行末尾都保留着 `"\n"`：

```python
from io import StringIO

with StringIO("  indent\nsecond\nlast") as file:
    for line in file:
        print(repr(line), "->", repr(line.rstrip("\n")))
```

输出：

```text
'  indent\n' -> '  indent'
'second\n' -> 'second'
'last' -> 'last'
```

处理行内容时容易忽略三个细节：

1. **避免多出空行**：`print(line)` 默认会再补一个 `\n`，导致行间多出空行；原样输出可写 `print(line, end="")`，或先用 `line.rstrip("\n")` 去掉行尾换行。
2. **`rstrip("\n")` 与 `strip()` 的区别**：`strip()` 会把行首的缩进空格和制表符一起删掉；需要保留缩进时应只去掉行尾换行（`rstrip("\r\n")` 或 `rstrip("\n")`）。
3. **跨平台换行与 `csv` 模块**：Python 文本模式默认开启通用换行（读取时把 `\r\n`、`\r` 统一转为 `\n`，写入时按当前系统转换）；使用标准库 `csv` 读写文件时，官方要求打开文件时传入 `newline=""`，避免在 Windows 上写出多余的空行。

还有一个常见的追加边界：如果已有文件最后一行没有以 `"\n"` 结尾（例如内容是 `"12"`），直接以 `"a"` 模式追加 `"8\n"` 会拼成 `"128\n"` 而不是两行。后面的[综合练习：保存阅读记录](18-reading-log.md)会专门处理这种末尾缺换行的情况。

## 用 `pathlib` 管理路径

### 为什么程序运行成功却找不到文件

写下 `open("notes.txt", "w")` 时，相对路径是相对于**进程当前工作目录（CWD）**解析的，而不是脚本文件本身所在的目录。终端、IDE 运行按钮和定时任务的默认工作目录往往不同，文件可能被写进了意料之外的文件夹。

用标准库 `pathlib.Path` 可以清晰地检查当前目录和解析后的绝对路径：

```python
from pathlib import Path

print("当前工作目录:", Path.cwd())
path = Path("data") / "notes.txt"
print("相对路径对象:", path)
print("解析后的绝对路径:", path.resolve())
print("是否为已有文件:", path.is_file())
```

如果脚本明确要把数据文件放在自己旁边，可以在 `.py` 文件中通过 `__file__` 锚定路径（注意交互式 REPL 中通常没有 `__file__`）：

```python
from pathlib import Path

data_file = Path(__file__).resolve().with_name("notes.txt")
```

### `Path` 常用属性与便捷方法

`Path` 使用 `/` 运算符拼接路径，自动适配不同操作系统的分隔符，日常最常用的属性与方法如下：

| 写法 | 作用 | 示例结果（以 `Path("/tmp/reports/2026.csv")` 为例） |
| --- | --- | --- |
| `p.name` / `p.stem` / `p.suffix` | 文件名 / 去后缀名 / 扩展名 | `'2026.csv'` / `'2026'` / `'.csv'` |
| `p.parent` | 上级目录 `Path` | `Path('/tmp/reports')` |
| `p.with_suffix(".json")` | 替换扩展名 | `Path('/tmp/reports/2026.json')` |
| `p.exists()` / `p.is_file()` / `p.is_dir()` | 检查是否存在及类型 | `bool` |
| `p.mkdir(parents=True, exist_ok=True)` | 递归创建目录，已存在时不报错 | `None` |
| `p.glob("*.txt")` | 查找匹配模式的文件迭代器 | 产出匹配的 `Path` 对象 |
| `p.read_text(encoding="utf-8")` | 一次性读取小文本文件 | `str` |
| `p.write_text(text, encoding="utf-8")` | 一次性覆盖写入小文本文件 | 写入字符数 `int` |

对于几 KB 到几 MB 的小型配置或文本，`read_text()` / `write_text()`（以及二进制对应的 `read_bytes()` / `write_bytes()`）内部会自动打开并关闭文件，代码非常简短：

```python
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as folder:
    root = Path(folder)
    sub = root / "logs" / "2026"
    sub.mkdir(parents=True, exist_ok=True)

    target = sub / "summary.txt"
    target.write_text("ok\n", encoding="utf-8")
    print(target.name, "内容:", repr(target.read_text(encoding="utf-8")))
    print("所有 txt 文件:", [p.name for p in sub.glob("*.txt")])
```

输出：

```text
summary.txt 内容: 'ok\n'
所有 txt 文件: ['summary.txt']
```

如果是大文件或需要追加写入，仍应使用 `with path.open("a", encoding="utf-8") as file:` 流式读写。更系统的目录遍历、符号链接、原子写入以及 CSV/JSON/Pickle 序列化，可继续阅读[文件系统与路径操作](../02-general-programming/04-filesystem-and-paths.md)和[I/O 流与数据序列化](../02-general-programming/05-io-streams-and-serialization.md)。

## 习题

??? question "习题 1：在临时目录中验证追加模式与防覆盖模式"

    使用 `tempfile.TemporaryDirectory` 和 `pathlib.Path` 完成以下步骤并打印结果：

    1. 检查新路径 `records.txt` 初始不存在；
    2. 用 `"x"` 模式创建该文件并写入首行 `"start\n"`，再尝试用 `"x"` 模式打开同一路径，捕获 `FileExistsError` 并打印提示；
    3. 以 `"a"` 模式分两次追加 `"12\n"` 和 `"8\n"`；
    4. 重新读取文件全部内容，确认三行都在且前面内容没有丢失。

    ??? note "参考解答"

        ```python
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            path = Path(folder) / "records.txt"
            print("初始存在:", path.exists())

            with path.open("x", encoding="utf-8") as file:
                file.write("start\n")

            try:
                with path.open("x", encoding="utf-8"):
                    pass
            except FileExistsError:
                print("文件已存在，x 模式拒绝覆盖")

            for value in [12, 8]:
                with path.open("a", encoding="utf-8") as file:
                    file.write(f"{value}\n")

            print("最终内容:", repr(path.read_text(encoding="utf-8")))
        ```

        输出：

        ```text
        初始存在: False
        文件已存在，x 模式拒绝覆盖
        最终内容: 'start\n12\n8\n'
        ```

        如果把追加循环里的 `"a"` 误写成 `"w"`，每次打开都会清空先前内容，最后只会剩下 `'8\n'`。

??? question "习题 2：逐行过滤日志并保留原有缩进"

    给定如下多行文本（可用 `io.StringIO` 模拟）：

    ```text
    # 服务启动配置
        host = 127.0.0.1

    # 监听端口
        port = 8080
    ```

    编写函数 `extract_lines(stream)`，跳过空白行以及去掉前导空白后以 `#` 开头的注释行，返回有效配置行列表。要求去掉每行末尾的换行符，但**保留有效行原有的前导缩进**。

    ??? note "参考解答"

        ```python
        from io import StringIO


        def extract_lines(stream):
            result = []
            for line in stream:
                cleaned = line.rstrip("\r\n")
                stripped = cleaned.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                result.append(cleaned)
            return result


        sample = "# 服务启动配置\n    host = 127.0.0.1\n\n# 监听端口\n    port = 8080\n"
        with StringIO(sample) as stream:
            print(extract_lines(stream))
        ```

        输出：

        ```text
        ['    host = 127.0.0.1', '    port = 8080']
        ```

        判断空行和注释时用 `strip()`，但加入结果列表时保留只去掉换行的 `cleaned`，就能兼顾过滤准确和缩进不丢失。

??? question "习题 3：复用打开的文件流统计行数与字符数"

    编写函数 `inspect_stream(stream)`，接收一个已打开的文本流，先读取并统计总字符数，再把指针重置到开头，逐行统计非空行数量，最后返回 `(总字符数, 非空行数)`。用 `StringIO("hello\n\nworld\n")` 验证结果。

    ??? note "参考解答"

        ```python
        from io import StringIO


        def inspect_stream(stream):
            content = stream.read()
            char_count = len(content)
            stream.seek(0)
            non_empty_lines = sum(1 for line in stream if line.strip())
            return char_count, non_empty_lines


        with StringIO("hello\n\nworld\n") as stream:
            print(inspect_stream(stream))
        ```

        输出：

        ```text
        (13, 2)
        ```

        如果没有调用 `stream.seek(0)`，第一轮 `read()` 已经把文件指针推到末尾，随后的逐行遍历会立刻结束并错误地得到 `0` 行。

## 参考资料

- [Python 官方教程：Reading and Writing Files](https://docs.python.org/3/tutorial/inputoutput.html#reading-and-writing-files)
- [Python 内置函数：`open()`](https://docs.python.org/3/library/functions.html#open)
- [Python 标准库：`pathlib` — Object-oriented filesystem paths](https://docs.python.org/3/library/pathlib.html)
- [Python 标准库：`io` — Core tools for working with streams](https://docs.python.org/3/library/io.html)
- [Python 标准库：`tempfile` — Generate temporary files and directories](https://docs.python.org/3/library/tempfile.html)
