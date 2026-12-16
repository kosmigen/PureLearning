# 流式读写、序列化与压缩

本文整理 Python 的 `io` 流对象栈、大文件分块与增量解码、结构化格式（JSON、JSON Lines、CSV、TOML）、二进制结构体解包（`struct`）、`pickle` 边界以及压缩归档（含 Python 3.14 原生 `compression.zstd` 与安全解压）。示例基于 Python 3.14（绝大多数用法适用于 Python 3.12+）。

## 字节流、缓冲与文本流 { #python-io }

底层设备按字节分块读写，缓冲层负责合并细碎 I/O，文本层再按字符编码处理字符和换行。三者的边界并不天然重合，读写、解码与记录解析应各自处理所属层级的边界。

### 三层流对象栈（Raw -> Buffered -> Text）

调用 `open("access.log", "r", encoding="utf-8")` 时，`io` 模块并非只创建一个对象，而是按装饰器模式逐层组合三个职责分离的流对象：

```mermaid
flowchart LR
    OS["OS 文件描述符 (FD)"] <--> Raw["1. Raw I/O 层: io.FileIO"]
    Raw <--> Buf["2. Buffered I/O 层: BufferedReader / Writer"]
    Buf <--> Txt["3. Text I/O 层: io.TextIOWrapper"]
    Txt <--> App["Python 业务代码 (str)"]
```

| 层级 | 抽象基类 | 典型实现类 | 数据类型 | 职责 |
| :--- | :--- | :--- | :--- | :--- |
| 原始层（Raw I/O） | `io.RawIOBase` | `io.FileIO` | `bytes` | 直接封装系统文件描述符，每次读写直接触发系统调用（`open(..., "rb", buffering=0)` 返回该层） |
| 缓冲层（Buffered I/O） | `io.BufferedIOBase` | `BufferedReader`、`BufferedWriter`、`BufferedRandom` | `bytes` | 维护用户态缓冲区（默认大小见 `io.DEFAULT_BUFFER_SIZE`），合并小块读写以减少系统调用（`open(..., "rb")` 返回该层） |
| 文本层（Text I/O） | `io.TextIOBase` | `io.TextIOWrapper` | `str` | 包装二进制缓冲流，负责字符集编解码、错误处理策略及通用换行符翻译（`open(..., "r")` 返回该层） |

运行时可以通过 `.buffer` 和 `.raw` 逐层访问底层流——例如 `sys.stdout` 本身是 `TextIOWrapper`，需要直接向标准输出写出原始字节时可调用 `sys.stdout.buffer.write(b"...")`：

```python
import io
from pathlib import Path
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    p = Path(tmp) / "layers.txt"
    p.write_text("hello io stack\n", encoding="utf-8")

    with p.open("r", encoding="utf-8") as text_stream:
        print("文本层:", type(text_stream).__name__)
        print("缓冲层:", type(text_stream.buffer).__name__)
        print("原始层:", type(text_stream.buffer.raw).__name__)

    with p.open("rb", buffering=0) as raw_stream:
        print("无缓冲读取:", type(raw_stream).__name__, raw_stream.read(5))
```

输出：

```text
文本层: TextIOWrapper
缓冲层: BufferedReader
原始层: FileIO
无缓冲读取: FileIO b'hello'
```

### 内存流：`io.BytesIO` 与 `io.StringIO`

标准库和第三方库的序列化接口（如 `csv.writer`、`zipfile.ZipFile`、`tarfile.open`）通常接受实现了 `read` / `write` 协议的类文件对象。需要在内存中完成编解码或编写不触碰磁盘的测试时，可以直接使用内存流：

- **`io.BytesIO`**：在内存中模拟二进制流。写入完成后可用 `.getvalue()` 拷贝出完整 `bytes`，或用 `.getbuffer()` 获取零拷贝、支持原地修改的 `memoryview`。
- **`io.StringIO`**：在内存中模拟文本流，支持 `seek()` / `tell()` 随机游标定位，也适合流式拼接长文本，避免循环中反复 `s += line` 分配新字符串。

```python
import io

# BytesIO + getbuffer() 零拷贝原地修改
bio = io.BytesIO(b"HEADER:0000:PAYLOAD")
with bio.getbuffer() as view:
    view[7:11] = b"0042"
print("BytesIO :", bio.getvalue())

# StringIO 游标定位读取
sio = io.StringIO()
sio.write("line-1\n")
pos = sio.tell()
sio.write("line-2\n")
sio.seek(pos)
print("StringIO:", repr(sio.readline()))
```

输出：

```text
BytesIO : b'HEADER:0042:PAYLOAD'
StringIO: 'line-2\n'
```

### `open()` 核心参数与编解码容错

`open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None)` 的常用参数决定了跨平台读写行为：

1. **打开模式 `mode`**：除 `"r"`（只读）、`"w"`（截断写）、`"a"`（追加）外，`"x"` 表示排他创建，目标已存在时由操作系统原子地抛出 `FileExistsError`，防止误覆盖。
2. **编解码容错 `errors`**：处理混有损坏字节的历史日志或外部管道时，不同策略的行为差异明显：

| `errors` 取值 | 解码遇到非法字节时的行为 | 适用场景 |
| :--- | :--- | :--- |
| `"strict"`（默认） | 立即抛出 `UnicodeDecodeError` | 配置文件、业务核心数据（及早暴露损坏） |
| `"replace"` | 替换为 Unicode 替换字符 `'\ufffd'` | 终端预览或日志检索展示 |
| `"backslashreplace"` | 转义为十六进制字面量（如 `b'\xff'` 变为 `'\\xff'`） | 排障审计，保留损坏字节的原始值 |
| `"surrogateescape"` | 将非法单字节 `0x80..0xFF` 映射到代理码点 `U+DC80..U+DCFF`，用相同策略 `encode` 可逐字节无损还原 | 处理含非 UTF-8 字节的 Linux 文件名或透传未知编码流 |

3. **换行控制 `newline`**：
   - 读取时：默认 `newline=None` 启用通用换行，将 `\r\n`、`\n`、`\r` 统一转为 `"\n"`；设为 `newline=""` 则不转换，原样保留底层换行符（读写 CSV 时必须使用 `newline=""`）。
   - 写入时：默认 `newline=None` 会把 `"\n"` 转为当前系统的 `os.linesep`（Windows 上输出 `\r\n`）；需要跨平台稳定输出 Unix LF（如生成容器脚本或确定性快照）时，显式传入 `newline="\n"`。
4. **缓冲粒度 `buffering`**：`-1` 为默认块缓冲；`0` 为无缓冲（仅二进制模式）；`1` 为行缓冲（仅文本模式，遇 `"\n"` 立即刷出，适合实时日志）；大于 `1` 的整数表示自定义字节缓冲大小。

```python
import io

raw_dirty = b"ok:" + b"\xff\xfe" + b":end"

print("replace         :", ascii(raw_dirty.decode("utf-8", errors="replace")))
print("backslashreplace:", repr(raw_dirty.decode("utf-8", errors="backslashreplace")))

escaped = raw_dirty.decode("utf-8", errors="surrogateescape")
print("surrogateescape 无损还原:", escaped.encode("utf-8", errors="surrogateescape") == raw_dirty)

buf = io.BytesIO()
wrapper = io.TextIOWrapper(buf, encoding="utf-8", newline="\n")
wrapper.write("line1\nline2\n")
wrapper.flush()
print("强制 LF 输出:", buf.getvalue())
```

输出：

```text
replace         : 'ok:\ufffd\ufffd:end'
backslashreplace: 'ok:\\xff\\xfe:end'
surrogateescape 无损还原: True
强制 LF 输出: b'line1\nline2\n'
```

## 大文件按行与按块读取 { #_1 }

按行读取可避免将整份文件载入内存，但峰值内存仍取决于最长的单行长度。按固定字节块读取能把内存上界锁定为常数，但代码必须自行处理跨块字符、跨块记录边界以及末尾缺少换行符的最后一条记录。

### 文本按行迭代与二进制分块读取

- **大文本文件**：直接 `for line in f:`。`TextIOWrapper` 是惰性迭代器，每次只从缓冲区解码一行。
- **大二进制流**：用 `iter(functools.partial(f.read, 65536), b"")` 以 64 KB 为单位循环读取直至遇到哨兵 `b""`；若希望复用同一块内存减少分配，可预分配固定 `bytearray` 配合 `f.readinto(buf)` 与 `memoryview[:n]` 切片取有效字节。

```python
from functools import partial
import io

source = io.BytesIO(b"x" * 150_000)

# 方式 A：64 KB 固定分块迭代
chunk_sizes = [len(chunk) for chunk in iter(partial(source.read, 65536), b"")]
print("分块大小:", chunk_sizes)

# 方式 B：readinto() + memoryview 复用缓冲区
source.seek(0)
buf = bytearray(65536)
view = memoryview(buf)
total_read = 0
while n := source.readinto(buf):
    # 最后一块通常不满 65536 字节，必须按 [:n] 切片取实际写入范围
    total_read += len(view[:n])
print("readinto 总字节:", total_read)
```

输出：

```text
分块大小: [65536, 65536, 18928]
readinto 总字节: 150000
```

### 跨块多字节 UTF-8 截断与增量解码器

从网络套接字 `recv()`、HTTP 流式响应或固定块读取器消费 UTF-8 字节流时，直接对每个分块执行 `chunk.decode("utf-8")` 往往会在中文或 Emoji 上随机抛出 `UnicodeDecodeError`。原因在于 UTF-8 是 1～4 字节变长编码（常见汉字占 3 字节，如 `'中'` 为 `b'\xe4\xb8\xad'`；Emoji 占 4 字节，如 `'🚀'` 为 `b'\xf0\x9f\x9a\x80'`），底层分块不会对齐字符边界。

使用标准库 `codecs.getincrementaldecoder("utf-8")()` 可以安全解决跨块截断：它在内部暂存块尾尚未凑齐完整码点的残缺字节，等下一块到达后再拼合解码；流结束时必须调用一次 `decode(b"", final=True)`，以便在原始流确实缺少尾字节时及时报错而不是静默丢弃数据：

```python
import codecs

# 将 3 字节汉字“中”切分到多个块中
raw = "A中B".encode("utf-8")
decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
for chunk in (raw[:2], raw[2:3], raw[3:]):
    print(chunk.hex(), "->", repr(decoder.decode(chunk, final=False)))
print("final ->", repr(decoder.decode(b"", final=True)))

# 对包含多字节汉字与 4 字节 Emoji 的长文本按每 5 字节极端切分
full_bytes = "Python 流式解码 🚀 零截断".encode("utf-8")
chunks = [full_bytes[i : i + 5] for i in range(0, len(full_bytes), 5)]

dec = codecs.getincrementaldecoder("utf-8")(errors="strict")
parts = [dec.decode(c, final=False) for c in chunks]
parts.append(dec.decode(b"", final=True))
print("重组结果:", "".join(parts))
```

输出：

```text
41e4 -> 'A'
b8 -> ''
ad42 -> '中B'
final -> ''
重组结果: Python 流式解码 🚀 零截断
```

### `mmap` 内存映射文件

在数 GB 的大文件上执行高频随机偏移读取、二进制二分查找或字节级正则搜索时，`mmap` 可将磁盘文件映射到进程虚拟地址空间（POSIX `mmap(2)` / Windows `CreateFileMapping`）。内核只在访问对应页时按需调入页缓存，无需把整个文件读进 Python 堆内存。映射对象同时支持切片、`find()` 和 `re.finditer(rb"...", mm)`。

向 `mmap.mmap(fileno, length=0)` 传入 `length=0` 表示映射整个文件，但如果文件为 0 字节空文件会抛出 `ValueError: cannot mmap an empty file`，映射前需要先检查 `st_size > 0`：

```python
import mmap
from pathlib import Path
import re
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    log_path = Path(tmp) / "events.bin"
    log_path.write_bytes(b"id=100;status=OK\nid=101;status=ERR_TIMEOUT\nid=102;status=OK\n")

    if log_path.stat().st_size > 0:
        with log_path.open("rb") as f, mmap.mmap(
            f.fileno(), length=0, access=mmap.ACCESS_READ
        ) as mm:
            err_ids = [
                m.group(1).decode("ascii")
                for m in re.finditer(rb"id=(\d+);status=ERR_\w+", mm)
            ]
            print("异常事件 ID:", err_ids)
```

输出：

```text
异常事件 ID: ['101']
```

## 结构化数据格式 { #json-jsonl-csv-toml }

一份完整对象适合用 JSON，需要逐条流式消费和追加的记录适合用 JSON Lines，含引号和逗号的表格用 CSV，人工编写的应用配置适合用 TOML（`tomllib`）。

### `json` 类型边界与流式 JSON Lines（`.jsonl`）

标准库 `json` 遵循 RFC 8259，与 Python 内置类型互转时需要注意三处差异：

- **容器与键类型退化**：`tuple` 序列化为 JSON 数组后再解析会变成 `list`；字典的非字符串键（如 `{1: "a"}`）在 `json.dumps` 后会变为字符串键 `{"1": "a"}`。
- **小数精度**：JSON 数字默认解析为二进制 `float`，处理金额时应传入 `parse_float=Decimal` 或将金额编码为十进制字符串。
- **自定义类型扩展**：序列化传入 `default` 回调转换 `Decimal`、`datetime`、`UUID` 等类型，反序列化可按需配合 `object_hook`。

数据量达到数十万条以上时，不要写成单个顶层 JSON 数组 `[{...}, {...}]`——`json.load()` 必须一次性解析整棵结构，也难以向末尾追加记录。日志采集与数据管道普遍采用 **JSON Lines（`.jsonl` / NDJSON）**，每行一条紧凑 JSON 对象，以 `\n` 分隔，可以按行 `O(1)` 内存流式消费：

```python
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
import io
import json
from typing import Any


@dataclass(frozen=True)
class OrderEvent:
    order_id: str
    amount: Decimal
    created_at: datetime


def json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


events = [
    OrderEvent("ORD-1", Decimal("19.99"), datetime(2026, 11, 26, 12, 0, tzinfo=UTC)),
    OrderEvent("ORD-2", Decimal("0.10"), datetime(2026, 11, 26, 12, 1, tzinfo=UTC)),
]

# 流式写出紧凑 JSON Lines
jsonl_stream = io.StringIO()
for ev in events:
    line = json.dumps(
        asdict(ev),
        default=json_default,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    jsonl_stream.write(line + "\n")

# 按行流式读取并用 Decimal 精确求和
jsonl_stream.seek(0)
total = Decimal("0.00")
for raw_line in jsonl_stream:
    if not (stripped := raw_line.strip()):
        continue
    record = json.loads(stripped, parse_float=Decimal)
    total += Decimal(record["amount"])

print("首行示例:", jsonl_stream.getvalue().splitlines()[0])
print("总金额  :", total)
```

输出：

```text
首行示例: {"order_id":"ORD-1","amount":"19.99","created_at":"2026-11-26T12:00:00+00:00"}
总金额  : 20.09
```

### `csv` 模块与跨平台换行编码

CSV 字段内部可能包含逗号、双引号（RFC 4180 转义为 `""`）以及多行换行符，不能用 `line.split(",")` 手工切分，应使用标准库 `csv` 模块（`reader`/`writer`、`DictReader`/`DictWriter`）。打开 CSV 文件时有两条固定约定：

1. **始终传入 `newline=""`**：`csv.writer` 默认直接输出 `\r\n`；若在 Windows 上未指定 `newline=""`，外层 `TextIOWrapper` 会把 `\n` 再替换成 `\r\n`，导致文件中出现 `\r\r\n` 空行。读取含单元格内换行的 CSV 时，也必须靠 `newline=""` 禁止外层提前改写换行符。
2. **面向中文 Excel 导出或导入时使用 `encoding="utf-8-sig"`**：写入时自动在文件头添加 3 字节 UTF-8 BOM（`\xef\xbb\xbf`），避免中文版 Excel 误按 GBK 打开而乱码；读取时 `"utf-8-sig"` 会自动剥离 BOM，防止 `DictReader` 首列键名带入隐形前缀 `"\ufeffid"`。

```python
import csv
from pathlib import Path
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    csv_path = Path(tmp) / "report.csv"
    rows = [
        {"id": "101", "title": '含逗号, 与 "双引号"', "note": "第一行\n单元格内第二行"},
        {"id": "102", "title": "普通条目", "note": "正常备注"},
    ]

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "title", "note"])
        writer.writeheader()
        writer.writerows(rows)

    has_bom = csv_path.read_bytes().startswith(b"\xef\xbb\xbf")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        loaded_rows = list(csv.DictReader(f))

    print("含 UTF-8 BOM:", has_bom)
    print("字段名      :", list(loaded_rows[0].keys()))
    print("内容一致    :", loaded_rows == rows)
```

输出：

```text
含 UTF-8 BOM: True
字段名      : ['id', 'title', 'note']
内容一致    : True
```

### `tomllib` 与 `configparser`

TOML 支持注释、嵌套表和强类型字面量（整数、布尔、带时区日期时间），是现代 Python 生态（如 `pyproject.toml`）的标准配置格式。Python 3.11 起标准库内置了 `tomllib`：

- **必须以二进制模式 `"rb"` 打开文件传给 `tomllib.load(f)`**：TOML 规范要求文件严格遵循 UTF-8，`tomllib` 接收字节流以在内部执行编码校验；解析已有字符串则使用 `tomllib.loads(text)`。
- **只读设计**：PEP 680 刻意只提供读取解析接口；若确需程序化生成 TOML 文件，可安装第三方库 `tomli-w`。

维护传统 `.ini` / `.cfg` 配置时，使用标准库 `configparser.ConfigParser(interpolation=None)`；关闭插值可避免密码或 URL 百分号编码中的字面量 `%` 触发 `InterpolationSyntaxError`。

```python
import configparser
from pathlib import Path
import tempfile
import tomllib

toml_bytes = """
# 服务配置
title = "Kosmigen Worker"
max_retries = 3
launch_at = 2026-11-26T08:30:00Z

[database]
dsn = "postgresql://app:p%40ss@localhost:5432/prod"
enabled = true

[[workers]]
name = "alpha"
concurrency = 4

[[workers]]
name = "beta"
concurrency = 8
""".encode("utf-8")

with tempfile.TemporaryDirectory() as tmp:
    toml_file = Path(tmp) / "config.toml"
    toml_file.write_bytes(toml_bytes)

    with toml_file.open("rb") as f:
        cfg = tomllib.load(f)

    print("retries/enabled:", cfg["max_retries"], cfg["database"]["enabled"])
    print("launch_at      :", repr(cfg["launch_at"]))
    print("workers        :", [w["name"] for w in cfg["workers"]])

# configparser 解析传统 INI（关闭插值兼容含 % 的值）
ini = configparser.ConfigParser(interpolation=None)
ini.read_string("[redis]\nhost = 127.0.0.1\nport = 6379\npassword = raw%secret\n")
print("redis:", ini.getint("redis", "port"), ini.get("redis", "password"))
```

输出：

```text
retries/enabled: 3 True
launch_at      : datetime.datetime(2026, 11, 26, 8, 30, tzinfo=datetime.timezone.utc)
workers        : ['alpha', 'beta']
redis: 6379 raw%secret
```

## 二进制布局与 `pickle` { #_3 }

处理定长二进制记录时，必须明确字节序、字段宽度以及可接受的载荷长度上限；处理通用对象序列化时，需要清楚格式能否跨语言以及反序列化是否会执行代码。

### `struct` 字节序控制与预编译解包

`struct` 用于在 Python 数值类型与紧凑二进制字节序列之间转换，常见于网络协议头、文件魔数头或硬件传感器报文解析。编写格式串时应显式指定首字符字节序修饰符，不要依赖默认的 `@`（它会采用宿主 CPU 字节序并按 C 结构体规则插入对齐填充字节，跨架构容易错位）：

| 首字符 | 字节序 | 字段尺寸与对齐 | 适用场景 |
| :--- | :--- | :--- | :--- |
| `!` 或 `>` | 大端序（高位字节在前） | 标准固定尺寸，无填充 | 网络协议报文头（网络字节序即大端序） |
| `<` | 小端序（低位字节在前） | 标准固定尺寸，无填充 | ZIP / WAV 文件头、x86 / ARM64 紧凑二进制存储 |
| `@`（默认） | 宿主 CPU 本机字节序 | 原生尺寸并自动插入对齐填充 | 仅用于同进程内与本机 C 结构体 / `ctypes` 交互 |

常用格式符包括 `B`/`b`（1 字节无符号/有符号整数）、`H`/`h`（2 字节）、`I`/`i`（4 字节）、`Q`/`q`（8 字节）、`f`/`d`（4/8 字节浮点）、`?`（1 字节布尔）和 `Ns`（定长 `N` 字节串）。高频路径应预先构造 `struct.Struct` 实例复用，并利用 `unpack_from()` 和 `iter_unpack()` 减少切片拷贝：

```python
import struct

# 12 字节大端序协议帧头：4B 魔数 + 1B 版本 + 1B 标志 + 2B 类型 + 4B 载荷长度
FRAME_HEADER = struct.Struct("!4sBBHI")
payload = b'{"ping":1}'
packet = FRAME_HEADER.pack(b"KSMG", 1, 0x02, 1001, len(payload)) + payload

magic, version, flags, msg_type, length = FRAME_HEADER.unpack_from(packet, offset=0)
body = packet[FRAME_HEADER.size : FRAME_HEADER.size + length]
print("帧头:", magic, version, flags, msg_type, length)
print("载荷:", body)

# 连续定长记录批量解包（小端序：uint32 时间戳 + float32 温度）
SAMPLE_REC = struct.Struct("<If")
raw_batch = SAMPLE_REC.pack(1000, 25.5) + SAMPLE_REC.pack(1001, 26.0)
samples = [(ts, round(temp, 2)) for ts, temp in SAMPLE_REC.iter_unpack(raw_batch)]
print("采样:", samples)
```

输出：

```text
帧头: b'KSMG' 1 2 1001 10
载荷: b'{"ping":1}'
采样: [(1000, 25.5), (1001, 26.0)]
```

### `pickle` 的适用边界与安全限制

`pickle` 能保留 JSON 无法直接表达的 Python 类型（如 `tuple`、`set` 以及自定义类实例），常用于同一可信环境内的进程间通信或短期计算缓存：

```python
import pickle

record = {"point": (3, 4), "tags": {"A", "B"}}
encoded = pickle.dumps(record, protocol=pickle.HIGHEST_PROTOCOL)
restored = pickle.loads(encoded)
print("还原一致      :", restored == record)
print("保留 tuple/set:", type(restored["point"]).__name__, type(restored["tags"]).__name__)
print("排序后 tags   :", sorted(restored["tags"]))
```

输出：

```text
还原一致      : True
保留 tuple/set: tuple set
排序后 tags   : ['A', 'B']
```

使用 `pickle` 时需注意两类边界：

- **反序列化代码执行风险**：`pickle` 字节流本质上是面向栈虚拟机的操作码指令，加载过程可以导入模块并执行任意函数。只能反序列化来源完全可信且完整性受控的数据，不要加载来自外部用户、公开缓存或不可信模型仓库的 `.pkl` 文件。
- **长期演进脆弱**：跨语言系统无法直接读取 `pickle`，类路径重构或依赖库升级也会导致历史快照无法反序列化。跨服务交换或长期落盘的结构化数据应优先使用 JSON、Protobuf、Parquet 等显式模式格式。

## 压缩与归档 { #_4 }

压缩单条字节流与将多个文件及目录结构打包归档属于两个独立步骤。解压任何外部归档包之前，都应检查成员路径、文件类型、条目数量及解压后总字节数，避免越界覆盖或磁盘耗尽。

### 压缩标准库对比与 Python 3.14 `compression.zstd`

Python 长期内置 `gzip`、`bz2` 与 `lzma` 三个压缩模块。**Python 3.14（PEP 784）** 新增了统一的 `compression` 命名空间包，并将 Zstandard 算法（`compression.zstd`）纳入标准库（同时可通过 `compression.gzip`、`compression.bz2`、`compression.lzma`、`compression.zlib` 访问原有模块）：

| 模块 | 算法与常见后缀 | 压缩率 | 压缩 / 解压速度 | 适用场景 |
| :--- | :--- | :---: | :---: | :--- |
| `gzip`（`zlib`） | DEFLATE（`.gz`） | 中 | 中 / 快 | HTTP 内容编码、需要兼容旧工具链的通用日志压缩 |
| `bz2` | Burrows-Wheeler（`.bz2`） | 中高 | 慢 / 较慢 | 兼容遗留归档格式；新项目通常改用 `zstd` |
| `lzma` | LZMA2（`.xz`） | 极高 | 慢 / 中 | 追求最小分发体积的源码包或静态镜像（压缩一次、分发多次） |
| `compression.zstd`（3.14+） | Zstandard（`.zst`） | 高（压缩级别范围宽） | 极快 / 极快 | 日志流归档、`.jsonl.zst` 数据集、缓存快照与 `.tar.zst` 包 |

这些模块遵循一致的三层接口：一次性内存 `compress(data)` / `decompress(data)`、流式文件包装器 `open(path, mode="rt"|"wt"|"rb"|"wb")` 以及增量压缩/解压器对象（如 `ZstdCompressor` / `ZstdDecompressor`）。若代码需要同时兼容 Python 3.12 / 3.13 与 3.14+，可按版本条件导入并回退到 `gzip`（或第三方 `zstandard`）：

```python
import gzip
from pathlib import Path
import shutil
import sys
import tempfile

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    zstd = None

sample = ("2026-11-26 INFO request_ok latency_ms=12\n" * 500).encode("utf-8")
gz_bytes = gzip.compress(sample, compresslevel=6)

print("原始字节:", len(sample))
print("gzip    :", len(gz_bytes), "校验:", gzip.decompress(gz_bytes) == sample)

if zstd is not None:
    zst_bytes = zstd.compress(sample, level=3)
    print("zstd    :", len(zst_bytes), "校验:", zstd.decompress(zst_bytes) == sample)

    # 使用 zstd.open + shutil.copyfileobj 实现大文件常数内存流式压缩
    with tempfile.TemporaryDirectory() as tmp:
        raw_file = Path(tmp) / "app.log"
        zst_file = Path(tmp) / "app.log.zst"
        raw_file.write_bytes(sample)

        with raw_file.open("rb") as src, zstd.open(zst_file, "wb", level=3) as dst:
            shutil.copyfileobj(src, dst, length=65536)

        with zstd.open(zst_file, "rt", encoding="utf-8") as reader:
            print("流式首行:", reader.readline().strip())
```

输出（压缩后字节数随底层库版本可能略有波动）：

```text
原始字节: 20500
gzip    : 145 校验: True
zstd    : 60 校验: True
流式首行: 2026-11-26 INFO request_ok latency_ms=12
```

### 安全归档解压（防 Zip Slip / Tar Slip 与压缩炸弹）

将目录树打包成单一归档文件时，标准库提供 `zipfile` 与 `tarfile`。在 Python 3.14 中，`zipfile` 已支持 `zipfile.ZIP_ZSTANDARD`，`tarfile.open()` 也已原生支持 `"w:zst"` 与自动探测读取 `"r:*"`。

归档成员的名称只是字节记录里的字符串，恶意构造的 `.tar` 或 `.zip` 包可能包含 `../../../etc/cron.d/backdoor` 路径穿越条目，或先释放指向外部目录的符号链接再写入该链接下的文件（Zip Slip / Tar Slip）。此外，攻击者还可能构造极高压缩比的“压缩炸弹（Zip Bomb）”，几十 KB 的压缩包展开后迅速耗尽磁盘空间。

两类归档的安全解压规范如下：

1. **`tarfile` 显式启用 `filter="data"`（PEP 706）**：
   - Python 3.12 引入了 `tar.extractall(path=dest, filter="data")`，Python 3.14 已将 `"data"` 设为默认过滤器；为保证 3.12–3.14 行为一致，建议始终显式传入 `filter="data"`。
   - `"data"` 过滤器会拦截绝对路径、`..` 越界路径（抛出 `tarfile.OutsideDestinationError`）、指向归档外部的软硬链接以及特殊设备节点，并剥离 `setuid`/`setgid` 权限位。
2. **`zipfile` 逐项校验路径、拒绝软链并限制实际解压字节数**：
   - 遍历 `zf.infolist()`，检查 Unix 扩展属性高 16 位是否为符号链接（`stat.S_ISLNK(info.external_attr >> 16)`）；
   - 用 `(dest_resolved / info.filename).resolve().is_relative_to(dest_resolved)` 校验落盘边界；
   - 流式拷贝时按**实际读出字节数**累加配额（不轻信可伪造的 `info.file_size` 头字段），超出阈值立即中止。

```python
import io
from pathlib import Path
import shutil
import stat
import tarfile
import tempfile
import zipfile


def safe_extract_zip(
    zf: zipfile.ZipFile,
    dest_dir: Path,
    *,
    max_total_bytes: int = 100 * 1024 * 1024,
) -> list[Path]:
    """防御路径穿越、符号链接注入与压缩炸弹的 ZIP 安全解压函数。"""
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    written_bytes = 0

    for info in zf.infolist():
        unix_mode = info.external_attr >> 16
        if stat.S_ISLNK(unix_mode):
            raise PermissionError(f"拒绝解压 ZIP 符号链接: {info.filename!r}")

        target = (dest_resolved / info.filename).resolve()
        if not target.is_relative_to(dest_resolved):
            raise PermissionError(f"检测到 Zip Slip 路径穿越: {info.filename!r}")

        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as src, target.open("wb") as dst:
            while chunk := src.read(65536):
                written_bytes += len(chunk)
                if written_bytes > max_total_bytes:
                    raise ValueError("超出最大解压字节配额")
                dst.write(chunk)
        extracted.append(target)

    return extracted


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)

    # 1. tarfile filter="data" 拦截 Tar Slip（使用 Python 3.14 原生 w:zst）
    evil_tar = io.BytesIO()
    with tarfile.open(fileobj=evil_tar, mode="w:zst") as tf:
        bad = tarfile.TarInfo(name="../../escaped.txt")
        data = b"malicious"
        bad.size = len(data)
        tf.addfile(bad, io.BytesIO(data))

    evil_tar.seek(0)
    with tarfile.open(fileobj=evil_tar, mode="r:*") as tf:
        try:
            tf.extractall(path=work / "tar_out", filter="data")
        except tarfile.OutsideDestinationError:
            print("tarfile 拦截: OutsideDestinationError")

    # 2. safe_extract_zip 正常解压与配额超限拦截
    good_zip = io.BytesIO()
    with zipfile.ZipFile(good_zip, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("docs/readme.txt", "safe content\n")

    good_zip.seek(0)
    with zipfile.ZipFile(good_zip, mode="r") as zf:
        files = safe_extract_zip(zf, work / "zip_out", max_total_bytes=1024)
        print("ZIP 解压内容:", files[0].read_text(encoding="utf-8").strip())

    good_zip.seek(0)
    with zipfile.ZipFile(good_zip, mode="r") as zf:
        try:
            safe_extract_zip(zf, work / "zip_bomb_out", max_total_bytes=5)
        except ValueError as err:
            shutil.rmtree(work / "zip_bomb_out", ignore_errors=True)
            print("ZIP 配额拦截:", err)
```

输出：

```text
tarfile 拦截: OutsideDestinationError
ZIP 解压内容: safe content
ZIP 配额拦截: 超出最大解压字节配额
```

## 习题

??? question "习题 1：基于增量解码器实现支持任意分块的流式 UTF-8 按行生成器"

    网络流或自定义管道每次产出的 `bytes` 块大小不固定，可能仅 1 字节，将多字节汉字或 `\r\n` 拆分到相邻分块中。编写生成器函数 `iter_stream_lines(chunks: Iterable[bytes]) -> Iterator[str]`：

    1. 使用 `codecs.getincrementaldecoder("utf-8")` 解码，按 `\n` 切分并逐行产出（去掉行尾 `\r\n` 或 `\n`）。
    2. 如果最后一行末尾没有换行符且非空，流结束时同样产出。
    3. 用包含中文、Emoji（`🎉`）和 `\r\n` 的文本，按每块 1 字节切分输入验证结果。

    ??? note "参考解答"

        先用增量解码器把任意粒度的字节块安全转换为完整字符片段，再维护一个 `pending` 缓冲区按 `\n` 切分完整行，并对每行调用 `removesuffix("\r")` 兼容跨块拆开的 `\r\n`：

        ```python
        import codecs
        from collections.abc import Iterable, Iterator


        def iter_stream_lines(chunks: Iterable[bytes]) -> Iterator[str]:
            decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
            pending = ""

            for raw_chunk in chunks:
                pending += decoder.decode(raw_chunk, final=False)
                if "\n" in pending:
                    lines = pending.split("\n")
                    pending = lines.pop()
                    for line in lines:
                        yield line.removesuffix("\r")

            pending += decoder.decode(b"", final=True)
            if pending:
                yield pending.removesuffix("\r")


        raw_text = "第一行：你好世界\r\n第二行：Emoji 🎉 跨块测试\n第三行无尾换行"
        raw_bytes = raw_text.encode("utf-8")
        one_byte_chunks = [raw_bytes[i : i + 1] for i in range(len(raw_bytes))]

        for idx, line in enumerate(iter_stream_lines(one_byte_chunks), start=1):
            print(f"{idx}: {line}")
        ```

        输出：

        ```text
        1: 第一行：你好世界
        2: 第二行：Emoji 🎉 跨块测试
        3: 第三行无尾换行
        ```

??? question "习题 2：结合 `compression.zstd` 与 JSON Lines 实现常数内存账单归档与汇总"

    编写两个函数（Python 3.14+ 优先使用 `compression.zstd`，低于 3.14 回退 `gzip`）：

    1. `archive_transactions(records: Iterable[dict], dest_path: Path) -> None`：流式写出紧凑 JSON Lines 压缩文件，将 `Decimal` 金额序列化为字符串保真。
    2. `summarize_by_currency(src_path: Path) -> dict[str, Decimal]`：按行流式解压读取，仅统计 `status == "SETTLED"` 的记录，按币种返回 `Decimal` 汇总金额。

    ??? note "参考解答"

        通过辅助函数统一打开压缩文本流，写入时逐条序列化，读取时逐行解析并累加 `Decimal`，全程只占用常数级内存：

        ```python
        from collections import defaultdict
        from collections.abc import Iterable
        from decimal import Decimal
        import gzip
        import json
        from pathlib import Path
        import sys
        import tempfile
        from typing import TextIO

        if sys.version_info >= (3, 14):
            from compression import zstd
        else:
            zstd = None


        def open_compressed_text(path: Path, mode: str) -> TextIO:
            if zstd is not None:
                return zstd.open(path, mode, encoding="utf-8")  # type: ignore[return-value]
            return gzip.open(path, mode, encoding="utf-8")  # type: ignore[return-value]


        def archive_transactions(records: Iterable[dict], dest_path: Path) -> None:
            with open_compressed_text(dest_path, "wt") as f:
                for rec in records:
                    line = json.dumps(
                        rec,
                        default=lambda x: str(x) if isinstance(x, Decimal) else x,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    f.write(line + "\n")


        def summarize_by_currency(src_path: Path) -> dict[str, Decimal]:
            totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            with open_compressed_text(src_path, "rt") as f:
                for line in f:
                    if not (stripped := line.strip()):
                        continue
                    item = json.loads(stripped)
                    if item.get("status") == "SETTLED":
                        totals[item["currency"]] += Decimal(item["amount"])
            return dict(totals)


        with tempfile.TemporaryDirectory() as tmp:
            archive_file = Path(tmp) / "tx_2026_11.jsonl.zst"
            sample_txs = (
                {"id": 1, "currency": "CNY", "amount": Decimal("100.10"), "status": "SETTLED"},
                {"id": 2, "currency": "CNY", "amount": Decimal("0.20"), "status": "SETTLED"},
                {"id": 3, "currency": "CNY", "amount": Decimal("999.99"), "status": "FAILED"},
                {"id": 4, "currency": "USD", "amount": Decimal("49.95"), "status": "SETTLED"},
            )
            archive_transactions(sample_txs, archive_file)
            print("按币种汇总:", summarize_by_currency(archive_file))
        ```

        输出：

        ```text
        按币种汇总: {'CNY': Decimal('100.30'), 'USD': Decimal('49.95')}
        ```

??? question "习题 3：用 `struct.Struct` 实现长度前缀日志分帧编解码器"

    设计一种紧凑二进制日志格式，每条记录由 **8 字节大端序帧头** 与 **变长 UTF-8 载荷** 组成：

    - 帧头布局：2 字节魔数 `b"LG"` + 1 字节日志级别（`1..5`）+ 1 字节保留位（`0`）+ 4 字节无符号整数载荷长度 `payload_len`。
    - 实现 `write_framed_logs(stream, entries)` 与 `read_framed_logs(stream)`：读取时校验魔数，若在帧头或载荷中途遇到 EOF（数据被截断），必须抛出 `EOFError`。

    ??? note "参考解答"

        预编译 `struct.Struct("!2sBBI")`（总长 8 字节），并编写 `read_exact(stream, size)` 保证读满指定字节数。在记录边界首次读 1 字节返回空串属于正常结束，其余读取不足均抛出 `EOFError`：

        ```python
        from collections.abc import Iterator
        import io
        import struct

        LOG_HEADER = struct.Struct("!2sBBI")
        MAGIC = b"LG"


        def read_exact(stream: io.BufferedIOBase, size: int) -> bytes:
            chunks: list[bytes] = []
            remaining = size
            while remaining > 0:
                part = stream.read(remaining)
                if not part:
                    raise EOFError(f"流意外截断，尚缺 {remaining} 字节")
                chunks.append(part)
                remaining -= len(part)
            return b"".join(chunks)


        def write_framed_logs(
            stream: io.BufferedIOBase,
            entries: list[tuple[int, str]],
        ) -> None:
            for level, message in entries:
                body = message.encode("utf-8")
                stream.write(LOG_HEADER.pack(MAGIC, level, 0, len(body)))
                stream.write(body)


        def read_framed_logs(stream: io.BufferedIOBase) -> Iterator[tuple[int, str]]:
            while True:
                first = stream.read(1)
                if not first:
                    return
                rest_header = read_exact(stream, LOG_HEADER.size - 1)
                magic, level, _reserved, payload_len = LOG_HEADER.unpack(first + rest_header)
                if magic != MAGIC:
                    raise ValueError(f"非法魔数: {magic!r}")
                body = read_exact(stream, payload_len)
                yield level, body.decode("utf-8")


        buf = io.BytesIO()
        write_framed_logs(buf, [(2, "服务启动"), (4, "连接池水位 85%")])

        buf.seek(0)
        print("完整解码:", list(read_framed_logs(buf)))

        truncated = io.BytesIO(buf.getvalue()[:-3])
        try:
            list(read_framed_logs(truncated))
        except EOFError as err:
            print("截断检测:", err)
        ```

        输出：

        ```text
        完整解码: [(2, '服务启动'), (4, '连接池水位 85%')]
        截断检测: 流意外截断，尚缺 3 字节
        ```

## 参考资料

- [Python 官方文档：`io` — 流处理核心工具](https://docs.python.org/3/library/io.html)
- [Python 官方文档：`codecs` — 编解码器注册与增量解码](https://docs.python.org/3/library/codecs.html)
- [Python 官方文档：`json`、`csv` 与 `tomllib`](https://docs.python.org/3/library/tomllib.html)
- [Python 官方文档：`struct` — 将字节解释为打包二进制数据](https://docs.python.org/3/library/struct.html)
- [Python 官方文档：`compression.zstd` 与 PEP 784](https://docs.python.org/3/library/compression.zstd.html)
- [Python 官方文档：`tarfile` 解压过滤器（PEP 706）](https://docs.python.org/3/library/tarfile.html#extraction-filters)
