# 文件路径与目录操作

本文系统梳理 Python 的路径抽象（`pathlib`）、目录遍历与模式匹配、文件元数据与链接机制、POSIX 权限控制、高阶文件树操作（`shutil`）、安全临时文件（`tempfile`）以及原子写入协议。示例基于 Python 3.14（标准用法适用于 Python 3.12+）。

## 路径抽象与基准目录 { #pathlibpath }

相对路径始终以进程当前工作目录为解析起点，而脚本文件所在目录和进程启动目录往往并不相同。编写读写文件的函数时，让调用方显式传入根目录，通常比在函数内部调用 `os.chdir()` 切换全局工作目录更易于测试和并发复用。

### 纯路径（`PurePath`）与具体路径（`Path`）

`pathlib` 将“纯内存路径词法计算”与“真实操作系统 I/O 调用”拆分为两层继承体系：

```mermaid
classDiagram
    PurePath <|-- PurePosixPath
    PurePath <|-- PureWindowsPath
    PurePath <|-- Path
    PurePosixPath <|-- PosixPath
    PureWindowsPath <|-- WindowsPath
    Path <|-- PosixPath
    Path <|-- WindowsPath
```

| 类型家族 | 代表类 | 是否发起系统调用 | 适用场景 |
| :--- | :--- | :--- | :--- |
| 纯路径（Pure Paths） | `PurePath`、`PurePosixPath`、`PureWindowsPath` | 否，仅做词法运算 | 跨平台解析异构路径（如在 Linux 上解析 Windows 日志路径 `C:\Users\app\error.log`），或构造对象存储 Key、SFTP 远端路径 |
| 具体路径（Concrete Paths） | `Path`（按宿主系统实例化为 `PosixPath` 或 `WindowsPath`） | 是，支持完整磁盘 I/O | 日常文件与目录操作，在纯路径属性基础上提供 `stat()`、`iterdir()`、`walk()`、`open()`、`mkdir()` 等方法 |

直接调用 `Path(...)` 时，`pathlib` 会根据 `os.name` 自动返回 `PosixPath`（Linux / macOS）或 `WindowsPath`（Windows）。如果在 POSIX 系统上直接实例化 `WindowsPath("C:/Temp")`，解释器会抛出 `UnsupportedOperation`（Python 3.13+，`NotImplementedError` 的子类），此时应改用 `PureWindowsPath`。具体路径实现了 `os.PathLike` 协议（`__fspath__`），可直接传入 `open()`、`os` 和 `shutil` 的绝大多数函数。

```python
from pathlib import Path, PurePosixPath, PureWindowsPath

# 在任意操作系统上解析 Windows 路径的词法结构
win_log = PureWindowsPath(r"C:\ProgramData\Kosmigen\logs\worker.2026.log.gz")
print("drive/root/anchor:", win_log.drive, repr(win_log.root), repr(win_log.anchor))
print("name:", win_log.name)

# 在任意操作系统上构造 POSIX 风格远端路径（如对象存储 Key）
s3_key = PurePosixPath("datasets") / "2026" / "train.parquet"
print("s3_key:", s3_key)

# 具体路径实现了 os.PathLike 协议
local_path = Path("docs") / "notes" / "overview.md"
print("fspath:", local_path.__fspath__())
```

输出：

```text
drive/root/anchor: C: '\\' 'C:\\'
name: worker.2026.log.gz
s3_key: datasets/2026/train.parquet
fspath: docs/notes/overview.md
```

### 路径拼接、组成部分与快捷读写

`PurePath` 重载了 `/` 运算符（`__truediv__`）来替代 `os.path.join()`，并会自动归一化多余斜杠和单点目录 `.`。路径各组成部分通过只读属性暴露，变换方法均返回新路径对象而不修改原对象：

| 属性 / 方法 | 返回值示例（以 `Path("/srv/data/archive.tar.gz")` 为例） | 说明 |
| :--- | :--- | :--- |
| `p.parts` | `('/', 'srv', 'data', 'archive.tar.gz')` | 按平台分隔符拆解后的不可变元组 |
| `p.parent` | `Path('/srv/data')` | 词法上的直接父目录（不解析 `..` 或符号链接） |
| `p.parents` | `[Path('/srv/data'), Path('/srv'), Path('/')]` | 所有祖先目录组成的不可变序列，支持索引和切片 |
| `p.name` | `'archive.tar.gz'` | 最后一段完整文件名（含所有扩展名） |
| `p.stem` | `'archive.tar'` | 去掉最后一段后缀后的主文件名 |
| `p.suffix` | `'.gz'` | 最后一段扩展名（带前导 `.`，无扩展名时为 `''`） |
| `p.suffixes` | `['.tar', '.gz']` | 全部扩展名列表 |
| `p.with_name(new)` | `Path('/srv/data/index.json')` | 替换整个 `name`，保持父目录不变 |
| `p.with_stem(new)` | `Path('/srv/data/backup.tar.gz')` | 仅替换 `stem`，保留最后一段 `suffix` |
| `p.with_suffix(ext)` | `Path('/srv/data/archive.tar.xz')` | 替换最后一段 `suffix`（传入 `""` 则移除最后一段后缀） |

```python
from pathlib import PurePosixPath

archive = PurePosixPath("/srv/data/2026/archive.tar.gz")

print("parts   :", archive.parts)
print("parent  :", archive.parent)
print("grandpa :", archive.parents[1])
print("stem/ext:", archive.stem, archive.suffix, archive.suffixes)

# 不可变路径变换
checksum_file = archive.with_name(f"{archive.name}.sha256")
recompressed = archive.with_suffix(".zst")
# 剥离多级复合扩展名（如 .tar.gz）
pure_stem = archive.name.removesuffix("".join(archive.suffixes))

print("checksum:", checksum_file)
print("recomp  :", recompressed)
print("pure    :", pure_stem)
```

输出：

```text
parts   : ('/', 'srv', 'data', '2026', 'archive.tar.gz')
parent  : /srv/data/2026
grandpa : /srv/data
stem/ext: archive.tar .gz ['.tar', '.gz']
checksum: /srv/data/2026/archive.tar.gz.sha256
recomp  : /srv/data/2026/archive.tar.zst
pure    : archive
```

> 使用 `/` 拼接路径时，如果右侧操作数是绝对路径（例如以 `"/"` 开头），与 `os.path.join()` 一样，左侧已有前缀会被直接丢弃并重置为右侧路径：`PurePosixPath("/var/app/uploads") / "/etc/passwd"` 的结果是 `PurePosixPath("/etc/passwd")`。处理外部输入路径片段时，不能仅靠 `/` 拼接就假定结果仍落在根目录内。

对于中小型配置文件或状态文件，`Path` 提供了无需手写 `with open(...)` 的快捷方法：

- `p.read_text(encoding="utf-8")` / `p.write_text(data, encoding="utf-8")`：一次性读写完整文本（建议始终显式传入 `encoding="utf-8"`，避免不同平台默认编码差异）；
- `p.read_bytes()` / `p.write_bytes(b"...")`：一次性读写原始字节；
- `p.mkdir(parents=True, exist_ok=True)`：递归创建缺失父目录，目录已存在时不报错；
- `Path.from_uri("file:///...")`（Python 3.13+）：将 `file://` URI 还原为本地 `Path` 对象。

### 工作目录、脚本目录与用户主目录

本地运行正常的脚本放到 `cron`、CI 或其他工作目录下启动时容易报 `FileNotFoundError`，常见原因是混淆了两个基准目录：

- **`Path.cwd()`**：返回启动 Python 进程时的终端当前工作目录，适合处理用户通过命令行传入的相对路径。
- **`Path(__file__).resolve().parent`**：先对当前模块文件路径 `__file__` 调用 `.resolve()`（消除 `..` 和符号链接），再取 `.parent`，得到与启动目录无关的脚本物理位置。若资源文件随 Python 包一起打包分发（如 wheel），则应改用标准库 `importlib.resources.files()` 读取，避免依赖源码目录布局。
- **`Path.home()` 与 `expanduser()`**：跨平台解析用户主目录（POSIX 的 `HOME` 与 Windows 的 `USERPROFILE`）。

```python
from pathlib import Path

# 真实模块中通常写作：module_dir = Path(__file__).resolve().parent
simulated_file = Path("/opt/kosmigen/src/app/loader.py")
module_dir = simulated_file.parent
project_root = module_dir.parents[1]
config_path = project_root / "configs" / "default.toml"

print("config:", config_path)
print("same home:", Path("~/.cache/kosmigen").expanduser() == Path.home() / ".cache" / "kosmigen")
```

输出：

```text
config: /opt/kosmigen/configs/default.toml
same home: True
```

### 路径边界校验与防御目录穿越

在 Web 文件下载接口、附件存储或插件资源加载器中，直接拼接用户输入路径会引入目录穿越漏洞（Path Traversal，CWE-22），常见绕过手法有三类：

1. **相对回溯**：传入 `../../../etc/passwd` 跳出沙箱目录；
2. **绝对路径重置**：传入 `/etc/passwd`，借助 `/` 运算符覆盖左侧根目录；
3. **同前缀旁路目录**：若错误使用字符串前缀检查 `str(target).startswith(str(root))`，当根目录为 `/srv/uploads` 时，传入 `../uploads_secret/keys.pem` 会解析为 `/srv/uploads_secret/keys.pem`，字符串前缀匹配仍返回 `True`。

可靠的校验方式是对沙箱根目录和候选目标路径分别调用 `.resolve()`（消解 `.`、`..` 并追踪所有符号链接至真实物理路径），再通过 `candidate.is_relative_to(root_resolved)` 按路径组件粒度判断归属关系：

```python
from pathlib import Path
import tempfile


class PathTraversalError(PermissionError):
    """请求路径越出了允许的沙箱目录范围。"""


def safe_join(sandbox_root: Path, untrusted_path: str) -> Path:
    """将不可信路径限制在 sandbox_root 内部，拦截 ../、绝对路径与软链接逃逸。"""
    root_resolved = sandbox_root.resolve()
    candidate = (root_resolved / untrusted_path).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise PathTraversalError(f"拒绝越界路径: {untrusted_path!r}")
    return candidate


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    sandbox = base / "uploads"
    sibling_secret = base / "uploads_secret"
    (sandbox / "2026").mkdir(parents=True)
    sibling_secret.mkdir()

    report = sandbox / "2026" / "report.pdf"
    report.write_bytes(b"%PDF-1.7")
    secret = sibling_secret / "keys.pem"
    secret.write_text("PRIVATE KEY", encoding="utf-8")
    (sandbox / "innocent_link.txt").symlink_to(secret)

    # 合法内部路径
    ok = safe_join(sandbox, "2026/../2026/report.pdf")
    print("合法路径:", ok.relative_to(sandbox.resolve()).as_posix())

    # 四种越界载荷
    for payload in [
        "../../etc/passwd",
        "/etc/passwd",
        "../uploads_secret/keys.pem",
        "innocent_link.txt",
    ]:
        try:
            safe_join(sandbox, payload)
        except PathTraversalError as err:
            print("已拦截  :", err)
```

输出：

```text
合法路径: 2026/report.pdf
已拦截  : 拒绝越界路径: '../../etc/passwd'
已拦截  : 拒绝越界路径: '/etc/passwd'
已拦截  : 拒绝越界路径: '../uploads_secret/keys.pem'
已拦截  : 拒绝越界路径: 'innocent_link.txt'
```

## 遍历与筛选文件 { #_3 }

目录遍历前需要明确四个决策：是否递归子目录、是否跟随符号链接、如何处理权限或瞬态错误、以及是否需要确定性排序。底层文件系统不保证枚举顺序，需要稳定输出时应显式调用 `sorted()`。

### `iterdir()`、`glob()` / `rglob()` 与纯内存匹配

Python 为不同层次的筛选提供了对应的工具：

- **`Path.iterdir()`**：惰性迭代当前目录的直接子项（不含 `.` 和 `..`，不递归），底层基于 `os.scandir()`，适合大目录流式扫描。
- **`Path.glob(pattern)` 与 `Path.rglob(pattern)`**：支持 `*`（单层通配）、`?`（单字符）、`[seq]`（字符集）以及 `**`（跨多层目录递归）。`root.glob("*.txt")` 只检查当前这一层，而 `root.rglob("*.txt")` 等价于 `root.glob("**/*.txt")`，会递归进入子目录。`relative_to(root).as_posix()` 可生成跨平台统一的展示路径。
- **纯内存模式匹配**：如果已经从遍历结果或清单中拿到了路径/文件名列表，不需要再次扫描磁盘：
  - `fnmatch.fnmatch(name, pat)`：按当前操作系统大小写规则匹配；
  - `fnmatch.fnmatchcase(name, pat)`：跨平台强制区分大小写；
  - `PurePath.full_match(pat)`（Python 3.13+）：支持 `**` 递归通配符的纯内存路径匹配。

```python
import fnmatch
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "main.py").write_text("# main\n", encoding="utf-8")
    (root / "src" / "pkg" / "utils.py").write_text("# utils\n", encoding="utf-8")
    (root / "README.md").write_text("# readme\n", encoding="utf-8")

    print("顶层子项:", sorted(p.name for p in root.iterdir()))
    print("当前层py:", [p.name for p in root.glob("*.py")])
    print("递归py  :", sorted(p.relative_to(root).as_posix() for p in root.rglob("*.py")))

# 纯内存通配符匹配（无磁盘 I/O）
print("fnmatch   :", fnmatch.fnmatchcase("worker_01.py", "worker_[0-9][0-9].py"))
print("full_match:", PurePosixPath("src/pkg/utils.py").full_match("src/**/*.py"))
```

输出：

```text
顶层子项: ['README.md', 'src']
当前层py: []
递归py  : ['src/main.py', 'src/pkg/utils.py']
fnmatch   : True
full_match: True
```

### `Path.walk()` 递归遍历、子树剪枝与容错

`rglob("*.py")` 写法简洁，但在大型代码仓库中有明显的性能问题：它无法在进入子目录前跳过 `.git`、`node_modules` 或 `.venv` 等无关目录。

Python 3.12 新增了原生的 `Path.walk(top_down=True, on_error=None, follow_symlinks=False)`，每次迭代返回三元组 `(dirpath, dirnames, filenames)`：

- `dirpath` 是 `Path` 实例，`dirnames` 与 `filenames` 是当前层级的名称字符串列表（`list[str]`）；
- **原地剪枝**：在默认 `top_down=True`（自顶向下先序遍历）模式下，原地修改 `dirnames`（使用切片赋值 `dirnames[:] = [...]` 或 `dirnames.remove(...)`），被移除的目录不会再被递归进入。若写成 `dirnames = [...]`，只是重新绑定了局部变量，不会影响内部遍历队列；
- **防软链环路**：保持默认 `follow_symlinks=False`，避免指向祖先目录的符号链接引发无限递归；
- **两层异常容错**：
  1. 无法读取的子目录（如权限 `0o000`）产生的 `OSError` 会交给 `on_error` 回调处理，不会中断整个遍历；
  2. 在 `walk()` 列出 `filenames` 之后到业务代码执行 `stat()` 之间，并发进程可能已经删掉临时文件（TOCTOU 竞态），应在单文件 `stat()` 处捕获 `FileNotFoundError`。

```python
from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import tempfile

SKIP_DIRS = frozenset({".git", "__pycache__", "node_modules", ".venv", ".mypy_cache"})


@dataclass
class ScanReport:
    py_files: list[str] = field(default_factory=list)
    total_bytes: int = 0
    skipped_errors: list[str] = field(default_factory=list)


def scan_python_project(root: Path) -> ScanReport:
    report = ScanReport()

    def handle_walk_error(err: OSError) -> None:
        report.skipped_errors.append(f"{type(err).__name__}: {Path(err.filename).name}")

    for dirpath, dirnames, filenames in root.walk(
        top_down=True,
        on_error=handle_walk_error,
        follow_symlinks=False,
    ):
        # 必须原地切片赋值 dirnames[:] 才能生效剪枝；排序保证输出顺序稳定
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)

        for name in sorted(filenames):
            if not name.endswith(".py"):
                continue
            file_path = dirpath / name
            try:
                st = file_path.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue  # 容忍扫描途中被删除的瞬态文件
            except PermissionError as err:
                report.skipped_errors.append(f"PermissionError: {err.filename}")
                continue

            report.py_files.append(file_path.relative_to(root).as_posix())
            report.total_bytes += st.st_size

    return report


with tempfile.TemporaryDirectory() as tmp:
    repo = Path(tmp)
    (repo / "src").mkdir()
    (repo / "src" / "core.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "ignored.py").write_text("y = 2\n", encoding="utf-8")

    locked_dir = repo / "restricted"
    locked_dir.mkdir()
    can_test_perm = sys.platform != "win32" and getattr(os, "geteuid", lambda: -1)() != 0
    if can_test_perm:
        locked_dir.chmod(0o000)

    try:
        result = scan_python_project(repo)
        print("扫描到的文件:", result.py_files)
        print("总字节数    :", result.total_bytes)
        print("跳过错误    :", result.skipped_errors)
    finally:
        if can_test_perm:
            locked_dir.chmod(0o700)
```

输出（非 root POSIX 环境）：

```text
扫描到的文件: ['src/core.py']
总字节数    : 6
跳过错误    : ['PermissionError: restricted']
```

## 属性、链接与权限控制 { #_4 }

先检查 `exists()` 再 `open()` 仍然存在竞态窗口（文件可能在两次调用之间被移走或替换），实际读写位置仍需处理 `FileNotFoundError`、`PermissionError` 等 `OSError`。

### `stat()`、`lstat()` 与断链识别

每次调用 `p.exists()`、`p.is_file()` 或 `p.is_dir()` 都会触发一次系统调用获取 `os.stat_result`。若在热路径上同时需要文件类型、大小和修改时间，应直接调用一次 `p.stat()` 或 `p.lstat()` 并复用返回结果（Python 3.14 还为 `Path` 引入了带缓存语义的 `p.info` 辅助对象，适合在单次检查中复用类型查询）。

- **`p.stat()`**：默认 `follow_symlinks=True`，遇到符号链接时返回最终目标文件的元数据；若目标不存在则抛出 `FileNotFoundError`。
- **`p.lstat()`**：等价于 `p.stat(follow_symlinks=False)`，直接返回符号链接自身的元数据。

常用 `stat_result` 字段如下：

| 字段 | 类型与单位 | 说明 |
| :--- | :--- | :--- |
| `st_size` | `int`（字节） | 普通文件的精确字节数；目录或符号链接的大小因文件系统而异 |
| `st_mtime_ns` | `int`（纳秒整数） | 内容最后修改时间；优先使用 `_ns` 整数后缀，避免 `float` 秒级时间戳的精度损失 |
| `st_ino` / `st_dev` | `int` | inode 编号与挂载设备号；`(st_dev, st_ino)` 在同一台机器上唯一标识一个物理文件实体 |
| `st_nlink` | `int` | 指向该 inode 的硬链接目录项数量 |
| `st_mode` | `int`（位掩码） | 同时编码文件类型位与 POSIX 权限位（`rwxrwxrwx`） |

清理脚本和备份工具常在**断链（Broken / Dangling Symlink，即目标已删除的符号链接）**上出现判断错误。四个常用判定方法的真值对比如下：

| 方法调用 | 普通文件 | 有效符号链接 | 断链（目标已删除） | 不存在的路径 |
| :--- | :---: | :---: | :---: | :---: |
| `p.exists()` | `True` | `True` | `False` | `False` |
| `p.exists(follow_symlinks=False)` | `True` | `True` | `True` | `False` |
| `p.is_symlink()` | `False` | `True` | `True` | `False` |
| `p.is_file()` | `True` | `True`（目标为文件） | `False` | `False` |

因此，识别断链的准确条件是 `p.is_symlink() and not p.exists()`。

### 硬链接与符号链接

在类 Unix 文件系统中，文件名不直接绑定磁盘数据块，而是通过**目录项（dentry） -> inode 元数据 -> 数据块**三级结构寻址：

```mermaid
flowchart LR
    subgraph Dir["目录项 (Directory Entries)"]
        D1["orig.txt"]
        D2["hard.txt (硬链接)"]
        D3["sym.txt (符号链接)"]
    end

    subgraph Inodes["Inode 表"]
        I101["Inode #101 (nlink=2)"]
        I205["Inode #205 (symlink)"]
    end

    subgraph Blocks["磁盘数据块"]
        B1["文件内容: hello world"]
        B2["目标路径文本: orig.txt"]
    end

    D1 --> I101
    D2 --> I101
    I101 --> B1

    D3 --> I205
    I205 --> B2
    B2 -. "按路径名二次解析" .-> D1
```

| 对比维度 | 硬链接 `new_link.hardlink_to(target)` | 符号链接 `new_link.symlink_to(target)` |
| :--- | :--- | :--- |
| 底层结构 | 指向同一个 `st_ino` 的平等目录项别名 | 拥有独立 `st_ino` 的特殊文件，内容为目标路径字符串 |
| 原文件被 `unlink()` 后 | `st_nlink` 减 1；只要 `st_nlink >= 1`，数据和其余硬链接仍可读 | 立即失效成为断链 |
| 跨文件系统 / 跨分区 | 不支持（各分区 inode 空间独立，抛 `EXDEV`） | 支持（仅保存路径文本） |
| 链接目录 | 操作系统禁止（防止目录树成环） | 支持（Windows 需传 `target_is_directory=True`） |

`hardlink_to` 与 `symlink_to` 的参数方向一致：调用方是即将新建的链接路径，参数是已存在的目标路径（早期 Python 3.8 参数相反的 `link_to` 已被移除）。

```python
from pathlib import Path
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    orig = d / "dataset.bin"
    orig.write_bytes(b"payload-v1")

    hard = d / "dataset_hard.bin"
    sym = d / "dataset_sym.bin"
    hard.hardlink_to(orig)
    sym.symlink_to("dataset.bin")  # 相对路径符号链接更便于目录整体迁移

    print("同 inode:", orig.stat().st_ino == hard.stat().st_ino, "nlink:", orig.stat().st_nlink)
    print("软链独立:", sym.lstat().st_ino != orig.stat().st_ino, "指向:", sym.readlink())

    # 删除原文件名后，硬链接仍可读，符号链接变为断链
    orig.unlink()
    print("删除原文件后 -> 硬链接内容:", hard.read_bytes(), "nlink:", hard.stat().st_nlink)
    print(
        "断链判定 -> is_symlink:",
        sym.is_symlink(),
        "exists:",
        sym.exists(),
        "no_follow:",
        sym.exists(follow_symlinks=False),
    )
```

输出：

```text
同 inode: True nlink: 2
软链独立: True 指向: dataset.bin
删除原文件后 -> 硬链接内容: b'payload-v1' nlink: 1
断链判定 -> is_symlink: True exists: False no_follow: True
```

### POSIX 权限位与 `chmod()`

在 Linux / macOS 环境中生成私钥、凭证文件或可执行脚本时，需要显式控制权限位：

- **直接设置八进制掩码**：例如 `0o600`（仅属主可读写，适合私钥与凭证）、`0o644`（属主读写，其余只读）、`0o755`（可执行脚本）；
- **增量修改权限**：用 `stat.S_IMODE(p.stat().st_mode)` 提取当前权限位，配合 `|` 添加权限、`& ~` 移除权限，再用 `stat.filemode()` 输出类似 `ls -l` 的可读格式。

```python
import os
from pathlib import Path
import stat
import sys
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    secret_key = Path(tmp) / "id_ed25519"
    secret_key.write_text("PRIVATE-KEY-MATERIAL\n", encoding="utf-8")
    secret_key.chmod(0o600)

    script = Path(tmp) / "deploy.sh"
    script.write_text("#!/usr/bin/env sh\necho ok\n", encoding="utf-8")
    script.chmod(0o644)

    # 在原有权限基础上增加属主可执行位（u+x），移除组及其他用户的写权限（go-w）
    current_mode = stat.S_IMODE(script.stat().st_mode)
    new_mode = (current_mode | stat.S_IXUSR) & ~(stat.S_IWGRP | stat.S_IWOTH)
    script.chmod(new_mode)

    if sys.platform != "win32":
        print("私钥权限:", stat.filemode(secret_key.stat().st_mode))
        print("脚本权限:", stat.filemode(script.stat().st_mode), "可执行:", os.access(script, os.X_OK))
```

输出（POSIX 环境）：

```text
私钥权限: -rw-------
脚本权限: -rwxr--r-- 可执行: True
```

## 高阶文件树操作、临时文件与原子写入 { #_5 }

文件复制、整树清理、并发临时空间和崩溃安全写入分属不同层次的需求。特别是写入重要状态文件时，需要区分三件不同的事：原子替换（读者要么看到旧版、要么看到新版，不读到半截内容）、断电持久化（刷盘至物理介质）以及多写入者协调（文件锁或数据库事务）。

### `shutil` 文件树工具与 Python 3.14 `Path` 复制移动

`pathlib.Path` 传统上聚焦单文件与空目录操作（例如 `Path.rmdir()` 遇到非空目录会抛 `OSError`）。涉及目录树复制删除、跨分区移动与磁盘检查时，标准库提供 `shutil` 模块：

| 函数 | 功能与要点 |
| :--- | :--- |
| `shutil.copyfile(src, dst)` | 仅流式复制文件内容，不保留权限位与时间戳 |
| `shutil.copy(src, dst)` | 复制文件内容与 POSIX 权限位，`dst` 可为目标目录 |
| `shutil.copy2(src, dst)` | 复制内容、权限位与 `mtime` 等完整元数据，备份场景常用 |
| `shutil.copytree(src, dst, dirs_exist_ok=True, ignore=...)` | 递归拷贝目录树；`dirs_exist_ok=True` 允许写入已有目录，配合 `shutil.ignore_patterns(...)` 排除缓存 |
| `shutil.move(src, dst)` | 同文件系统内直接重命名；跨分区自动回退为 `copy2` 加删除源路径 |
| `shutil.rmtree(path, onexc=...)` | 递归删除非空目录树；Python 3.12+ 推荐使用 `onexc` 回调（替代已废弃的 `onerror`）处理只读文件删除失败 |
| `shutil.which(cmd)` | 在 `PATH` 中查找可执行文件绝对路径，调用外部 CLI 前可先检测 |
| `shutil.disk_usage(path)` | 返回命名元组 `(total, used, free)`（单位字节），落盘大文件前可预检可用空间 |

从 **Python 3.14** 开始，`Path` 也新增了原生方法 `copy()`、`copy_into()`、`move()` 和 `move_into()`，能够直接对单个文件或目录树完成复制和移动。需要过滤模式（`ignore`）或自定义删除错误回调（`onexc`）时，仍可配合 `shutil` 使用。

```python
import os
from pathlib import Path
import shutil
import stat
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    src_dir = work / "src_pkg"
    (src_dir / "__pycache__").mkdir(parents=True)
    (src_dir / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (src_dir / "__pycache__" / "app.pyc").write_bytes(b"\x00\x01")

    # 1. copytree 配合 ignore_patterns 过滤缓存，合并写入已存在目录
    dst_dir = work / "release_pkg"
    dst_dir.mkdir()
    shutil.copytree(
        src_dir,
        dst_dir,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print("发布目录内容:", sorted(p.name for p in dst_dir.iterdir()))

    # 2. rmtree 配合 Python 3.12+ onexc 解除只读属性后重试删除
    readonly_file = dst_dir / "locked.cfg"
    readonly_file.write_text("lock=1\n", encoding="utf-8")
    readonly_file.chmod(stat.S_IREAD)

    def remove_readonly(func, path, exc: BaseException) -> None:
        if isinstance(exc, PermissionError):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            func(path)
        else:
            raise exc

    shutil.rmtree(dst_dir, onexc=remove_readonly)
    print("清理后存在  :", dst_dir.exists())

    # 3. 探测可用磁盘空间与外部命令
    usage = shutil.disk_usage(work)
    print("剩余空间 > 0:", usage.free > 0, "找到 python:", shutil.which("python3") is not None)
```

输出：

```text
发布目录内容: ['app.py']
清理后存在  : False
剩余空间 > 0: True 找到 python: True
```

### 安全临时文件与 `delete_on_close`

在多进程服务或并发脚本中，不要硬编码固定临时路径（如 `Path("/tmp/export.csv")`）：并发任务会相互覆盖，在多用户环境下还会暴露符号链接抢占风险。标准库 `tempfile` 通过随机后缀和排他创建标志（`O_CREAT | O_EXCL`）提供安全隔离：

- **`tempfile.TemporaryDirectory()`**：创建权限为 `0o700`（仅当前用户可访问）的独立临时目录，内部可自由创建与重复打开子文件，退出 `with` 块时自动递归删除。
- **`tempfile.NamedTemporaryFile(..., delete_on_close=False)`（Python 3.12+）**：旧版 `NamedTemporaryFile` 在默认 `delete=True` 下，一旦在 `with` 块内 `close()` 就会立即删除文件；但在 Windows 上，处于打开状态的文件又无法被其他进程（如外部 CLI 工具）按路径再次打开。设置 `delete_on_close=False` 后，可以在 `with` 块内先写完并 `close()` 释放文件锁，把 `f.name` 交给其他读取者使用，直到退出 `with` 作用域时再自动清理。

```python
from pathlib import Path
import tempfile

with tempfile.NamedTemporaryFile(
    mode="w",
    encoding="utf-8",
    suffix=".json",
    delete_on_close=False,  # Python 3.12+：关闭句柄时不删除，离开 with 块再删
) as tmp_file:
    tmp_path = Path(tmp_file.name)
    tmp_file.write('{"status": "ready"}\n')
    tmp_file.close()  # 释放文件锁，Windows 与 POSIX 上均可再次打开

    print("块内读取:", tmp_path.read_text(encoding="utf-8").strip())
    print("块内存在:", tmp_path.exists())

print("块外存在:", tmp_path.exists())
```

输出：

```text
块内读取: {"status": "ready"}
块内存在: True
块外存在: False
```

### 原子写入与持久化替换

直接执行 `config_path.write_text(new_json, encoding="utf-8")` 或 `open(config_path, "w")` 更新关键配置或状态文件存在两类风险：

1. `"w"` 模式携带 `O_TRUNC` 标志，写入第一个新字节之前就会把原文件截断为 0 字节。如果写入中途抛异常、进程被 `SIGKILL` 终止或机器断电，磁盘上只剩半截损坏数据，旧版本也同时丢失。
2. 并发读取者可能在写入中途读到空文件或只写了一半的内容（Torn Read）。

通用解法是在**目标文件同一目录**创建临时文件，完整写入并刷盘后调用 `os.replace()` 原子替换：

```mermaid
sequenceDiagram
    participant App as Python 进程
    participant Kernel as OS 页缓存 / 目录项
    participant Disk as 物理磁盘

    App->>Kernel: 1. 在 target.parent 同目录创建排他临时文件
    App->>App: 2. 向临时文件写入完整内容
    App->>Kernel: 3. tmp.flush() 刷出用户态缓冲
    App->>Disk: 4. os.fsync(tmp.fileno()) 强制脏页落盘
    App->>Kernel: 5. tmp.close() 关闭句柄
    App->>Kernel: 6. os.replace(tmp_path, target) 原子切换目录项
```

有两个细节决定该流程是否有效：

1. **临时文件必须建在 `dir=target.parent` 下**：如果默认建在 `/tmp`（往往位于独立的 `tmpfs` 挂载点），而目标文件位于数据盘挂载点，`os.replace()` 会因为跨设备移动抛出 `OSError`（`EXDEV`），内核级原子替换要求源与目标处于同一文件系统。
2. **`os.replace()` 之前执行 `flush()` 与 `os.fsync()`**：不刷盘时，断电可能造成目录项已指向新 inode 但数据块尚未写入磁盘，重启后读到全零或空文件；在 POSIX 系统上，对父目录文件描述符再执行一次 `os.fsync()` 还能保证新的目录项变更本身已落盘。

下面的上下文管理器 `atomic_write_text` 封装了上述步骤，保留已有文件的 POSIX 权限位，并在发生任何异常（包括 `KeyboardInterrupt`）时清理残留临时文件：

```python
from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import TextIO


@contextmanager
def atomic_write_text(
    target: Path,
    *,
    encoding: str = "utf-8",
    default_mode: int = 0o644,
) -> Iterator[TextIO]:
    """通过同目录临时文件 + fsync + os.replace 原子更新文本文件。"""
    target = Path(target)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)

    try:
        preserved_mode = stat.S_IMODE(target.stat().st_mode)
    except FileNotFoundError:
        preserved_mode = default_mode

    fd, raw_tmp_path = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=parent,  # 保证与 target 在同一文件系统
    )
    tmp_path = Path(raw_tmp_path)

    try:
        if sys.platform != "win32":
            os.chmod(fd, preserved_mode)
        with os.fdopen(fd, mode="w", encoding=encoding) as f:
            yield f
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp_path, target)

        if sys.platform != "win32" and hasattr(os, "O_DIRECTORY"):
            dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


with tempfile.TemporaryDirectory() as tmp:
    cfg = Path(tmp) / "settings.json"

    with atomic_write_text(cfg) as f:
        f.write('{"version": 1}\n')
    print("初始内容:", cfg.read_text(encoding="utf-8").strip())

    # 模拟写入新版本中途失败
    try:
        with atomic_write_text(cfg) as f:
            f.write('{"version": 2, "broken": ')
            raise RuntimeError("disk quota exceeded")
    except RuntimeError as err:
        print("写入中断:", err)

    print("故障后内容:", cfg.read_text(encoding="utf-8").strip())
    print("目录内文件:", [p.name for p in Path(tmp).iterdir()])
```

输出：

```text
初始内容: {"version": 1}
写入中断: disk quota exceeded
故障后内容: {"version": 1}
目录内文件: ['settings.json']
```

## 习题

??? question "习题 1：实现防穿越与后缀白名单校验的静态资源定位器"

    编写函数 `resolve_static_asset(static_root: Path, request_path: str, allowed_suffixes: set[str]) -> Path`，模拟静态文件服务的路径解析逻辑，要求：

    1. 请求路径可能带前导 `"/"`（如 `"/js/../js/app.mjs"`），将其视为 `static_root` 下的相对路径；任何试图通过 `..` 或符号链接跳出 `static_root` 的请求抛出 `PermissionError`。
    2. 校验解析后的文件后缀（忽略大小写）必须在 `allowed_suffixes` 中，否则抛出 `PermissionError`。
    3. 目标必须是真实存在的普通文件（拒绝目录和断链），否则抛出 `FileNotFoundError`。

    ??? note "参考解答"

        HTTP URL 路径常以 `"/"` 开头，直接用 `static_root / request_path` 会覆盖 `static_root`。先通过 `lstrip("/\\")` 剥离前导斜杠，再对根目录与候选路径同时调用 `.resolve()` 并检查 `is_relative_to()`，最后核对扩展名白名单与 `is_file()`：

        ```python
        from pathlib import Path
        import tempfile


        def resolve_static_asset(
            static_root: Path,
            request_path: str,
            allowed_suffixes: set[str],
        ) -> Path:
            root_resolved = static_root.resolve()
            rel_part = request_path.lstrip("/\\")
            candidate = (root_resolved / rel_part).resolve()

            if not candidate.is_relative_to(root_resolved) or candidate == root_resolved:
                raise PermissionError(f"越界路径: {request_path!r}")

            normalized_allow = {s.lower() for s in allowed_suffixes}
            if candidate.suffix.lower() not in normalized_allow:
                raise PermissionError(f"不允许的后缀: {candidate.suffix!r}")

            if not candidate.is_file():
                raise FileNotFoundError(f"资源不存在: {request_path!r}")

            return candidate


        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pub = base / "public"
            (pub / "js").mkdir(parents=True)
            (pub / "js" / "app.mjs").write_text("export default 1;\n", encoding="utf-8")
            (pub / ".env").write_text("SECRET=123\n", encoding="utf-8")

            outside = base / "outside.mjs"
            outside.write_text("// outside\n", encoding="utf-8")
            (pub / "js" / "escape.mjs").symlink_to(outside)

            allow = {".css", ".mjs", ".png"}
            for req in ["/js/../js/app.mjs", "/../../etc/passwd", "/js/escape.mjs", "/.env", "/js/missing.mjs"]:
                try:
                    resolved = resolve_static_asset(pub, req, allow)
                    print(req, "-> OK:", resolved.relative_to(pub.resolve()).as_posix())
                except (PermissionError, FileNotFoundError) as err:
                    print(req, "->", type(err).__name__)
        ```

        输出：

        ```text
        /js/../js/app.mjs -> OK: js/app.mjs
        /../../etc/passwd -> PermissionError
        /js/escape.mjs -> PermissionError
        /.env -> PermissionError
        /js/missing.mjs -> FileNotFoundError
        ```

??? question "习题 2：用 `Path.walk()` 统计硬链接去重体积并清理断链"

    在基于硬链接的快照备份目录中，直接累加 `st_size` 会重复计算共享同一个 inode 的多个硬链接。编写函数 `inspect_and_prune_storage(root: Path, ignore_dirs: set[str]) -> tuple[int, list[str]]`：

    1. 使用 `Path.walk()` 并原地修改 `dirnames[:]` 跳过 `ignore_dirs`。
    2. 发现断链时记录其 POSIX 相对路径并安全删除（`unlink(missing_ok=True)`）；有效符号链接保留且不计入普通文件体积。
    3. 按 `(st_dev, st_ino)` 对普通文件去重累加字节大小，返回 `(unique_physical_bytes, removed_broken_links)`。

    ??? note "参考解答"

        遍历当前层的 `dirnames + filenames`（指向不存在目录的断链可能落在 `dirnames` 中），遇到符号链接时通过 `is_symlink() and not exists()` 识别断链并删除；对普通文件调用 `stat(follow_symlinks=False)`，利用 `seen_inodes` 集合按 `(st_dev, st_ino)` 去重：

        ```python
        from pathlib import Path
        import tempfile


        def inspect_and_prune_storage(
            root: Path,
            ignore_dirs: set[str],
        ) -> tuple[int, list[str]]:
            seen_inodes: set[tuple[int, int]] = set()
            unique_bytes = 0
            removed_broken: list[str] = []

            for dirpath, dirnames, filenames in root.walk(top_down=True, follow_symlinks=False):
                dirnames[:] = sorted(d for d in dirnames if d not in ignore_dirs)

                for entry_name in sorted(dirnames + filenames):
                    entry = dirpath / entry_name
                    if entry.is_symlink():
                        if not entry.exists():
                            removed_broken.append(entry.relative_to(root).as_posix())
                            entry.unlink(missing_ok=True)
                        continue

                    if entry_name in dirnames:
                        continue

                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue

                    inode_key = (st.st_dev, st.st_ino)
                    if inode_key not in seen_inodes:
                        seen_inodes.add(inode_key)
                        unique_bytes += st.st_size

            return unique_bytes, sorted(removed_broken)


        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp)
            (storage / "snap1").mkdir()
            (storage / "snap2").mkdir()
            (storage / ".trash").mkdir()

            f1 = storage / "snap1" / "model.bin"
            f1.write_bytes(b"A" * 100)
            (storage / "snap2" / "model.bin").hardlink_to(f1)
            (storage / ".trash" / "junk.bin").write_bytes(b"B" * 500)
            (storage / "snap2" / "valid_ref.bin").symlink_to(f1)
            (storage / "snap2" / "dangling.bin").symlink_to(storage / "missing.bin")

            total_bytes, cleaned = inspect_and_prune_storage(storage, ignore_dirs={".trash"})
            print("真实物理字节:", total_bytes)
            print("已清理断链  :", cleaned)
            print("有效软链仍在:", (storage / "snap2" / "valid_ref.bin").is_symlink())
        ```

        输出：

        ```text
        真实物理字节: 100
        已清理断链  : ['snap2/dangling.bin']
        有效软链仍在: True
        ```

??? question "习题 3：基于原子写入实现本地 JSON 计数器"

    实现函数 `increment_persistent_counter(state_file: Path, key: str, delta: int = 1) -> int`：

    1. 文件不存在时视初始状态为 `{}`；已存在时读取 UTF-8 JSON 并将 `key` 对应整数累加 `delta`。
    2. 使用同目录临时文件 + `flush()` + `os.fsync()` + `os.replace()` 原子写回文件，并返回累加后的值。

    ??? note "参考解答"

        读取旧状态时捕获 `FileNotFoundError`，序列化新 JSON 为字节串后通过同目录临时文件原子替换目标文件；若参数校验或序列化抛出异常，原文件保持不变且不留下临时文件：

        ```python
        import json
        import os
        from pathlib import Path
        import tempfile


        def atomic_save_bytes(target: Path, payload: bytes) -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=target.parent,
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(payload)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, target)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise


        def increment_persistent_counter(state_file: Path, key: str, delta: int = 1) -> int:
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = {}

            new_val = int(data.get(key, 0)) + delta
            data[key] = new_val
            encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            atomic_save_bytes(state_file, encoded)
            return new_val


        with tempfile.TemporaryDirectory() as tmp:
            counter_path = Path(tmp) / "state" / "counters.json"
            print("第1次:", increment_persistent_counter(counter_path, "jobs"))
            print("第2次:", increment_persistent_counter(counter_path, "jobs", delta=4))
            print("文件内容:", json.loads(counter_path.read_text(encoding="utf-8")))
        ```

        输出：

        ```text
        第1次: 1
        第2次: 5
        文件内容: {'jobs': 5}
        ```

## 参考资料

- [Python 官方文档：`pathlib` — 面向对象的文件系统路径](https://docs.python.org/3/library/pathlib.html)
- [Python 官方文档：`shutil` — 高阶文件操作](https://docs.python.org/3/library/shutil.html)
- [Python 官方文档：`tempfile` — 生成临时文件和目录](https://docs.python.org/3/library/tempfile.html)
- [Python 官方文档：`stat` — 解释 `stat()` 结果](https://docs.python.org/3/library/stat.html)
- [Python 官方文档：`os` — `os.replace` 与 `os.fsync`](https://docs.python.org/3/library/os.html)
