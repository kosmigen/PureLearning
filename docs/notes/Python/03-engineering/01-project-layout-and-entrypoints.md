# 项目结构、包布局与运行入口

本文梳理 Python 项目的源码布局、仓库目录分工、三种常见启动方式、可编辑安装机制、随包静态资源读取、分发名与导入名的区别，以及多包单体仓库（Workspace）的组织方式。示例基于 Python 3.14（标准库与打包规范适用于 Python 3.12+）。

## 启动位置如何影响模块查找

解释器从哪里启动，直接决定了 `sys.path` 最先看到哪些目录。在仓库根目录恰好能 `import` 或打开某个文件，并不代表打包安装后依然有效。

下面在临时目录中模拟一个 `src/` 布局，只用 `PathFinder.find_spec` 检查能否定位模块，不修改当前环境：

```python
from importlib.machinery import PathFinder
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as folder:
    root = Path(folder)
    package = root / "src" / "appkit"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()

    for base in (root, root / "src"):
        found = PathFinder.find_spec("appkit", [str(base)]) is not None
        print(base.name, "->", found)
```

输出（临时目录名每次运行不同，这里以 `tmp...` 示意）：

```text
tmp... -> False
src -> True
```

仅搜索仓库根目录时找不到 `appkit`，必须搜索 `src` 才能命中。实际开发中通常把项目以可编辑方式安装进虚拟环境，再从其他目录导入验证；发布前则应使用构建出的 Wheel 在干净环境中独立安装并运行测试。

## 源码布局 { #src-vs-flat }

现代 Python 项目主要有两种源码组织方式：**`src/` 布局**与**扁平（Flat）布局**。选择的核心标准在于开发、测试与最终分发是否走同一套导入路径。

### 目录形态对比

```text
# 1. src/ 布局（库、CLI 与协作应用推荐）       # 2. 扁平（Flat）布局
my-project/                                     my-project/
├── pyproject.toml                              ├── pyproject.toml
├── uv.lock                                     ├── uv.lock
├── src/                                        ├── my_pkg/
│   └── my_pkg/                                 │   ├── __init__.py
│   │   ├── __init__.py                         │   └── core.py
│   │   └── core.py                             └── tests/
└── tests/                                          └── test_core.py
    └── test_core.py
```

### 为什么现代项目优先使用 `src/` 布局

根本原因在于 Python 启动时的 `sys.path` 机制：在项目根目录运行 `python`、`python -m pytest` 等命令时，当前工作目录（`""`，即仓库根目录）通常会排在 `sys.path[0]` 的最前面。

在**扁平布局**下，这会带来三类容易掩盖缺陷的问题：

1. **测试绕过已安装包，直接命中未安装源码**：即使改错了 `pyproject.toml` 的打包配置，或者忘了把包安装进虚拟环境，根目录里的 `./my_pkg/` 依然会因为 `sys.path[0]` 优先匹配而被成功导入。
2. **漏打包数据文件与子包在本地暴露不出来**：假设在 `my_pkg/templates/mail.html` 新增了非 `.py` 文件，却忘了在构建配置里包含它，或新建子目录漏了 `__init__.py`。本地运行测试读的是仓库里的物理源码目录，测试照常通过；直到构建 Wheel 发版或打进生产镜像，线上才会因缺少文件报错。
3. **根目录杂项脚本遮蔽真实包名**：仓库根目录常放 `scripts/`、`docs/` 或临时 `.py` 文件，扁平布局更容易发生顶层模块名冲突。

采用 **`src/` 布局**后，仓库根目录下不存在同名包目录（源码位于 `src/my_pkg/`）：

- 如果没有先执行 `uv sync` 或 `pip install -e .` 正确安装项目，`import my_pkg` 会立即抛出 `ModuleNotFoundError`，迫使开发与测试面对真实安装后的环境；
- CI 构建出 Wheel 并安装进干净虚拟环境后，测试所见的目录结构与用户机器一致，漏打包文件、错误元数据或缺失入口都会在发布前被拦截。

下面模拟 `sys.path[0]` 指向仓库根目录时，两种布局在未安装状态下的导入差异：

```python
import importlib
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)

    flat_repo = root / "flat_repo"
    (flat_repo / "demo_flat_pkg").mkdir(parents=True)
    (flat_repo / "demo_flat_pkg" / "__init__.py").write_text(
        "SOURCE = 'uninstalled-root-dir'\n", encoding="utf-8"
    )

    src_repo = root / "src_repo"
    (src_repo / "src" / "demo_src_pkg").mkdir(parents=True)
    (src_repo / "src" / "demo_src_pkg" / "__init__.py").write_text(
        "SOURCE = 'installed-from-src'\n", encoding="utf-8"
    )

    orig_path = sys.path.copy()
    try:
        sys.path.insert(0, str(flat_repo))
        mod_flat = importlib.import_module("demo_flat_pkg")
        print("flat 布局未安装时:", mod_flat.SOURCE)

        sys.path[0] = str(src_repo)
        try:
            importlib.import_module("demo_src_pkg")
        except ModuleNotFoundError as err:
            print("src 布局未安装时:", type(err).__name__, err)
    finally:
        sys.path[:] = orig_path
        sys.modules.pop("demo_flat_pkg", None)
        sys.modules.pop("demo_src_pkg", None)
```

输出：

```text
flat 布局未安装时: uninstalled-root-dir
src 布局未安装时: ModuleNotFoundError No module named 'demo_src_pkg'
```

### 两种布局的工程对照

| 对比维度 | `src/` 布局 | 扁平（Flat）布局 |
| :--- | :--- | :--- |
| 测试真实性 | 高：强制针对已安装包执行测试，提前暴露漏打包文件与元数据错误 | 较低：容易误测根目录源码，掩盖打包配置缺陷 |
| 导入隔离性 | 根目录的杂项脚本与 `tests/` 不会意外污染包命名空间 | 根目录同名 `.py` 或子目录容易与依赖包冲突 |
| 开发上手成本 | 需执行一次 `uv sync` 或 `pip install -e .` | 无需安装即可直接导入，但容易产生环境不一致 |
| 工具链支持 | `uv init --package` / `uv init --lib` 默认生成；主流构建后端均原生发现 | 构建时需注意显式排除 `tests/`、`scripts/` 等非包目录 |
| 适用场景 | 库、CLI 工具、服务端应用与多人协作项目 | 一次性脚本、教学演示或无需打包分发的极简原型 |

使用 `uv init --package my-tool`（应用/CLI）或 `uv init --lib my-lib`（可分发库）时，`uv` 会自动创建标准的 `src/` 布局与对应的 `pyproject.toml` 构建配置，不需要手工逐个建目录。

## 仓库目录与文件职责 { #python }

把可导入源码放进 `src/<pkg>/`，把测试、元数据和工具配置留在各自固定位置，同时明确区分**随包分发的只读资源**与**运行时生成的文件**。

### 标准仓库骨架

```text
acme-analytics/                         # 仓库根目录（通常与分发包名一致）
├── pyproject.toml                      # 项目元数据、依赖、入口与工具配置
├── uv.lock                             # 跨平台精确锁文件
├── .python-version                     # 项目目标 Python 版本声明（如 3.13）
├── README.md                           # 项目简介、安装与使用说明
├── LICENSE                             # 许可证文件
├── .gitignore                          # 忽略 .venv/、__pycache__/、dist/、.env 等
├── .pre-commit-config.yaml             # 本地提交前检查配置
├── .github/
│   └── workflows/
│       └── ci.yml                      # CI 自动化检查、矩阵测试与发布配置
├── src/
│   └── acme_analytics/                 # 导入包目录（合法 Python 标识符，snake_case）
│       ├── __init__.py                 # 对外公共 API 门面与版本号导出
│       ├── __main__.py                 # 支持 `python -m acme_analytics` 的薄入口
│       ├── py.typed                    # PEP 561 空标记文件，声明包内含类型注解
│       ├── cli.py                      # 命令行参数解析与控制台入口函数 main()
│       ├── config.py                   # 配置加载与启动校验
│       ├── core/                       # 核心业务子包
│       │   ├── __init__.py
│       │   └── pipeline.py
│       └── data/                       # 随包分发的静态资源（SQL 模板、JSON Schema 等）
│           ├── __init__.py             # 方便 importlib.resources.files("acme_analytics.data") 定位
│           └── default_rules.json
├── tests/                              # 独立测试目录（位于 src/ 之外，不打入 Wheel）
│   ├── conftest.py                     # pytest 共享 Fixture
│   ├── unit/
│   │   └── test_pipeline.py
│   └── integration/
│       └── test_cli.py
└── docs/                               # 项目文档源文件
    └── index.md
```

### 目录职责与分发边界

| 路径 | 核心职责 | 提交进 Git | 打入 Wheel |
| :--- | :--- | :---: | :---: |
| `pyproject.toml` | 声明包名、版本、依赖、脚本入口及 Ruff / mypy / pytest 配置 | 是 | 提取为元数据 |
| `uv.lock` | 记录全平台确定性依赖解析结果与哈希校验 | 是 | 否 |
| `.python-version` | 声明开发与 CI 默认使用的 Python 版本 | 是 | 否 |
| `src/<pkg>/` | 所有生产代码与随包分发的静态资源 | 是 | 是 |
| `src/<pkg>/py.typed` | 空标记文件（PEP 561），告知类型检查器读取本包内联类型标注 | 是 | 是 |
| `tests/` | 单元、集成与端到端测试，放在 `src/` 外模拟外部调用方视角 | 是 | 否 |
| `.venv/`、`dist/`、`__pycache__/` | 本地虚拟环境、构建产物与字节码缓存，加入 `.gitignore` | 否 | 否 |

将测试目录留在仓库顶层 `tests/` 而非 `src/<pkg>/tests/` 有两个直接好处：一是减小分发给用户的 Wheel 体积并避免把测试数据带进安装包；二是迫使测试只能通过公开包路径 `from acme_analytics import ...` 访问代码，与真实用户的导入方式保持一致。

## 三种启动方式与可编辑安装 { #_5 }

直接运行脚本按文件路径定位，`python -m` 按模块路径定位，命令行入口则由安装器生成可执行垫片。让后两种入口复用同一个 `main()` 函数，就能避免维护多套参数解析逻辑。

### 启动方式对照

| 运行方式 | 命令示例 | `sys.path[0]` | `__name__` / `__package__` | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| 1. 直接运行包内脚本 | `python src/my_pkg/cli.py` | `src/my_pkg/` | `"__main__"` / `""`（或 `None`） | 不建议用于包内模块，易触发相对导入失败与路径耦合 |
| 2. 以模块方式运行包 | `python -m my_pkg` | 当前工作目录 `""` | `"__main__"` / `"my_pkg"` | 标准包级执行入口，或运行特定子模块（如 `python -m pytest`） |
| 3. 声明式控制台脚本 | `mycli --help` | 虚拟环境已安装路径 | 垫片脚本导入并调用 `my_pkg.cli:main` | CLI 工具与运维命令的交付形态，任意目录均可执行 |

### 直接运行包内脚本的陷阱与安全路径模式

直接把包内的 `.py` 文件当成脚本运行（`python src/my_pkg/cli.py`）会触发两个常见问题：

1. **破坏包上下文，导致导入失败**：Python 会将 `src/my_pkg/`（而不是 `src/`）放入 `sys.path[0]`，并将 `cli.py` 的 `__package__` 置为空。文件里写相对导入 `from .core import run` 会报 `ImportError: attempted relative import with no known parent package`；未安装包时写绝对导入 `from my_pkg.core import run` 又会报 `ModuleNotFoundError`。
2. **诱发脆弱的路径补丁**：为了让脚本勉强运行，代码里容易混入 `sys.path.append("..")` 或依赖工作目录的 `open("data/config.json")`，换个目录或放进定时任务启动后立即失效。

> 从 Python 3.11 开始，命令行参数 `-P` 或环境变量 `PYTHONSAFEPATH=1` 会禁止解释器自动把脚本所在目录或当前工作目录插入 `sys.path[0]`。在生产环境中运行已安装包时使用 `python -P -m my_pkg`，可以防止当前目录下恰好存在 `json.py`、`logging.py` 等同名文件劫持标准库。

### 模块方式运行 `python -m` 与 `__main__.py`

在包目录 `src/my_pkg/` 中放置 `__main__.py`，整个包就可以通过 `python -m my_pkg` 直接执行。标准库的 `python -m http.server`、`python -m venv`、`python -m unittest` 均基于这一机制。

`__main__.py` 应保持为一层薄封装，不写业务逻辑，只转调 `cli.py` 中的 `main()` 并通过 `raise SystemExit(main())` 把整数退出码交还给操作系统：

```python
# src/acme_analytics/__main__.py
from acme_analytics.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
```

下面动态创建一个包含 `__init__.py`、`cli.py` 和 `__main__.py` 的临时包，并通过子进程执行 `python -m mini_tool` 验证包内相对导入在不同工作目录下依然正常：

```python
import os
import subprocess
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    src_dir = Path(tmp) / "src"
    pkg_dir = src_dir / "mini_tool"
    pkg_dir.mkdir(parents=True)

    (pkg_dir / "__init__.py").write_text("__version__ = '1.0.0'\n", encoding="utf-8")
    (pkg_dir / "cli.py").write_text(
        """
from collections.abc import Sequence
from . import __version__


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv) if argv is not None else []
    target = args[0] if args else "world"
    print(f"mini_tool {__version__}: hello, {target}!")
    return 0
""".lstrip(),
        encoding="utf-8",
    )
    (pkg_dir / "__main__.py").write_text(
        """
import sys
from .cli import main

raise SystemExit(main(sys.argv[1:]))
""".lstrip(),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_dir)
    result = subprocess.run(
        [sys.executable, "-m", "mini_tool", "Kosmigen"],
        cwd=tmp,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    print("returncode:", result.returncode)
    print("stdout:", result.stdout.strip())
```

输出：

```text
returncode: 0
stdout: mini_tool 1.0.0: hello, Kosmigen!
```

### 声明式控制台脚本入口

交付命令行工具时，用户通常希望直接输入短命令名（如 `acme --help`）而非 `python -m acme_analytics`。PEP 621 允许在 `pyproject.toml` 中声明控制台脚本入口：

```toml
[project]
name = "acme-analytics"
version = "0.2.0"

[project.scripts]
# 格式：可执行命令名 = "导入模块路径:入口函数名"
acme = "acme_analytics.cli:main"

[project.gui-scripts]
# 桌面 GUI 入口：在 Windows 上绑定 pythonw.exe，启动时不弹出控制台窗口
acme-studio = "acme_analytics.gui:launch"
```

执行 `uv sync`、`uv tool install .` 或 `pip install .` 后，安装器会在虚拟环境的 `bin/`（POSIX，如 `.venv/bin/acme`）或 `Scripts/`（Windows，如 `.venv/Scripts/acme.exe`）生成平台原生的垫片文件。该垫片头部固定指向虚拟环境对应的 Python 解释器，内容等价于导入 `acme_analytics.cli` 并执行 `sys.exit(main())`。只要该目录位于 `$PATH` 中，或通过 `uv run acme` 调用，就能在文件系统任意目录下运行。

为了让 `[project.scripts]` 垫片与单元测试共用同一个入口函数，建议采用**显式接收 `argv` 并返回整数退出码**的签名：

```python
import argparse
from collections.abc import Sequence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="acme", description="数据处理命令行工具")
    parser.add_argument("input_name", help="待处理的数据集名称")
    parser.add_argument("--dry-run", action="store_true", help="仅演练不写入")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """无参调用时解析 sys.argv[1:]；测试时可直接传入自定义参数列表。"""
    parser = build_parser()
    ns = parser.parse_args(argv)
    mode = "DRY-RUN" if ns.dry_run else "EXECUTE"
    print(f"[{mode}] processing {ns.input_name}")
    return 0


exit_code = main(["orders", "--dry-run"])
print("exit_code:", exit_code)
```

输出：

```text
[DRY-RUN] processing orders
exit_code: 0
```

这种写法既能让安装器生成的垫片直接无参调用 `main()`，又允许测试直接传入 `main(["orders", "--dry-run"])`，无需启动子进程或修改全局 `sys.argv`。

### 可编辑安装（PEP 660）的工作机制

开发过程中如果每改一行源码都要重新打包安装，效率太低。执行 `uv sync`（对声明了 `[build-system]` 的项目默认启用可编辑安装）或 `pip install -e .` 时，构建后端会按 **PEP 660** 生成一个轻量级的 Editable Wheel 并安装到 `.venv/lib/python3.x/site-packages/`：

- 不会把 `src/` 里的 `.py` 文件复制到 `site-packages/`；
- 写入一个指向 `src/` 绝对路径的 `.pth` 文件（如 `_acme_analytics.pth`）或基于 `sys.meta_path` 的导入钩子；
- 写入完整的元数据目录 `acme_analytics-0.2.0.dist-info/`（因此 `importlib.metadata.version("acme-analytics")` 可正常工作）；
- 在 `.venv/bin/` 或 `.venv/Scripts/` 中生成声明好的控制台入口脚本。

这样一来，对 `src/` 下 Python 源码和静态资源的改动都会实时生效。但可编辑安装**不会**重新解析 `pyproject.toml` 元数据，一旦修改了以下内容，需要重新运行 `uv sync`（或 `pip install -e .`）：

- 在 `[project.scripts]` 中新增、重命名或删除命令行入口；
- 修改版本号、依赖列表或 `[project.entry-points]` 插件入口；
- 修改了需要重新编译的 C / Cython / Rust 扩展源码。

## 读取随包静态资源 { #importlibresources }

项目里常有随代码一起分发的模板、SQL 文件、JSON Schema 或默认规则表。这类只读数据应通过 `importlib.resources.files()` 按包定位，而不是靠当前工作目录或 `__file__` 手工拼路径。

### 为什么相对路径与 `__file__` 拼接都不可靠

1. **裸相对路径依赖工作目录**：`open("src/my_pkg/data/rules.json")` 或 `open("data/rules.json")` 依赖进程启动时的 `os.getcwd()`，换个目录调用立即报 `FileNotFoundError`。
2. **`Path(__file__).parent / "data/rules.json"` 隐含磁盘目录假设**：虽然摆脱了工作目录，但前提是包一定以普通解压目录的形式存放在文件系统上。一旦包以 `.zip` 归档（`zipimport` / `zipapp`）、冻结可执行文件或自定义内存加载器运行，`__file__` 可能不存在，或指向类似 `/tmp/app.zip/my_pkg/core.py` 的虚拟路径，操作系统的 `open()` 无法直接打开压缩包内部路径。

### 使用 `importlib.resources.files()` 与 `as_file()`

Python 3.9 起引入并在 Python 3.12–3.14 成为标准接口的 `importlib.resources.files()` 直接通过包的加载器（Loader）读取资源，屏蔽普通目录、`.zip` 归档与冻结包之间的差异：

- `files("acme_analytics.data")` 返回一个实现 `Traversable` 协议的目录对象；
- `.joinpath("default_rules.json")` 定位子资源，`.read_text(encoding="utf-8")` 或 `.read_bytes()` 直接读入内存；
- 如果外部库或 C 扩展（如 `sqlite3.connect(path)`、子进程命令）必须接收真实的操作系统文件路径，使用 `with importlib.resources.as_file(resource) as disk_path:` 上下文管理器。资源原本就在磁盘上时直接零拷贝返回原路径；资源位于 `.zip` 归档内时，自动解压到临时文件并在退出 `with` 块时清理。

下面将一个含 JSON 配置的包真正打包进 `.zip` 文件，通过 `zipimport` 导入后对比 `Path(__file__)` 拼接与 `importlib.resources` 的行为：

```python
import importlib
import importlib.resources as resources
import json
import sys
import tempfile
import zipfile
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    zip_path = Path(tmp) / "bundled_app.zip"

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("zip_demo_pkg/__init__.py", "")
        zf.writestr("zip_demo_pkg/data/__init__.py", "")
        zf.writestr(
            "zip_demo_pkg/data/rules.json",
            json.dumps({"max_retries": 3, "timeout_sec": 10}),
        )

    orig_path = sys.path.copy()
    try:
        sys.path.insert(0, str(zip_path))
        pkg = importlib.import_module("zip_demo_pkg")

        # 基于 __file__ 拼接路径在 zipimport 下无法被操作系统直接打开
        naive_path = Path(pkg.__file__).parent / "data" / "rules.json"
        try:
            naive_path.read_text(encoding="utf-8")
        except OSError as err:
            print("__file__ 拼接失败:", type(err).__name__)

        # 方式 1：通过 Traversable 协议直接读入内存
        rule_res = resources.files("zip_demo_pkg.data").joinpath("rules.json")
        config = json.loads(rule_res.read_text(encoding="utf-8"))
        print("files() 读取结果:", config)

        # 方式 2：需要真实磁盘路径时，用 as_file() 临时落盘并在退出后清理
        with resources.as_file(rule_res) as real_fs_path:
            print("as_file() 临时文件存在:", real_fs_path.is_file())
    finally:
        sys.path[:] = orig_path
        for mod_name in list(sys.modules):
            if mod_name == "zip_demo_pkg" or mod_name.startswith("zip_demo_pkg."):
                sys.modules.pop(mod_name, None)
```

输出：

```text
__file__ 拼接失败: NotADirectoryError
files() 读取结果: {'max_retries': 3, 'timeout_sec': 10}
as_file() 临时文件存在: True
```

### 确保构建后端将非 `.py` 资源打进 Wheel

代码层改用 `importlib.resources` 后，还要确认构建后端确实把资源文件收进了分发包：

- 使用 `hatchling` 或 `uv_build` 时，位于 `src/<pkg>/` 下且未被 `.gitignore` 忽略的普通非代码文件默认会包含进 Wheel；
- 使用 `setuptools` 时，默认可能只收集 `.py` 文件，需要在 `pyproject.toml` 中显式声明：

```toml
[tool.setuptools.package-data]
acme_analytics = ["py.typed", "data/*.json", "templates/*.sql"]
```

虽然 Python 3.12+ 的 `importlib.resources` 已支持命名空间包和嵌套目录，但在静态资源目录（如 `data/`）放一个空的 `__init__.py` 仍然能在不同构建后端与加载器下获得最稳定的行为。

## 分发名、导入名与多包仓库 { #vs-monorepo }

包管理器看到的名称和代码里 `import` 的名称分属两个层面；当仓库内同时维护多个相互依赖的包时，还需要明确工作区内的划分与锁文件边界。

### 分发包名与导入包名

| 维度 | 分发包名（Distribution Name） | 导入包名（Import Name） |
| :--- | :--- | :--- |
| 定义位置 | `pyproject.toml` 的 `[project].name` | `src/` 下的实际 Python 包目录名 |
| 使用场景 | PyPI 检索、`uv add <name>`、`pip install <name>`、`importlib.metadata.version("<name>")` | 代码里的 `import <name>`、`from <name> import ...` |
| 命名规则 | 按 PEP 503 归一化：不区分大小写，连续的 `-`、`_`、`.` 等价；习惯用连字符（`my-awesome-tool`） | 必须是合法 Python 标识符（不能含 `-`）；按 PEP 8 使用全小写下划线（`my_awesome_tool`） |
| 常见不一致案例 | `scikit-learn`、`beautifulsoup4`、`Pillow`、`PyYAML` | `sklearn`、`bs4`、`PIL`、`yaml` |

新建项目建议保持分发名与导入名一一对应（例如 `acme-analytics` 对应 `acme_analytics`），减少安装名和导入名脱节带来的认知成本。

在运行期，可以用正则按 PEP 503 归一化分发名，并通过标准库 `importlib.metadata.packages_distributions()` 查询当前环境中顶层导入包名对应的分发包列表：

```python
import re
from importlib import metadata


def normalize_distribution_name(name: str) -> str:
    """按 PEP 503 将分发包名归一化为标准比较形式。"""
    return re.sub(r"[-_.]+", "-", name).lower()


print(normalize_distribution_name("My_Awesome.Tool"))
print(normalize_distribution_name("my--awesome-tool"))

mapping = metadata.packages_distributions()
sample_items = list(mapping.items())[:3]
print("顶层导入名 -> 分发名示例:", sample_items)
```

输出（示例条目取决于当前环境已安装的第三方包）：

```text
my-awesome-tool
my-awesome-tool
顶层导入名 -> 分发名示例: [('pip', ['pip']), ...]
```

### 多包单体仓库（`uv` Workspaces）

当系统演进为多个紧密协作的组件（例如共享领域模型 `acme-core`、对外接口服务 `acme-api` 和后台任务进程 `acme-worker`），把它们拆进多个独立 Git 仓库往往会引发频繁发内部版本和版本漂移。这时可以采用 Monorepo 搭配 `uv` Workspace：

```text
acme-platform/                          # Workspace 根目录
├── pyproject.toml                      # 定义 [tool.uv.workspace] 成员列表
├── uv.lock                             # 整个工作区共享唯一一份锁文件
└── packages/
    ├── acme-core/                      # 内部共享基础库
    │   ├── pyproject.toml
    │   └── src/acme_core/
    ├── acme-api/                       # API 服务（依赖 acme-core）
    │   ├── pyproject.toml
    │   └── src/acme_api/
    └── acme-worker/                    # 后台任务节点（依赖 acme-core）
        ├── pyproject.toml
        └── src/acme_worker/
```

根目录 `pyproject.toml` 声明工作区成员路径：

```toml
[tool.uv.workspace]
members = ["packages/*"]
```

子包 `packages/acme-api/pyproject.toml` 正常声明依赖，并在 `[tool.uv.sources]` 中标明该依赖来自当前工作区：

```toml
[project]
name = "acme-api"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "acme-core",
    "fastapi>=0.115",
]

[tool.uv.sources]
acme-core = { workspace = true }
```

Workspace 结构带来三项直接收益：

- **单一锁文件**：所有成员包的传递依赖在根目录唯一一份 `uv.lock` 中统一求解，避免不同服务依赖版本互相冲突；
- **跨包同步修改与测试**：在同一次提交里同时修改 `acme-core` 的接口和 `acme-api` 的调用方，所有成员默认以可编辑方式安装在同一虚拟环境中，无需先发内部包即可跑全仓测试；
- **按包独立部署**：构建镜像或部署单个服务时，可以执行 `uv sync --package acme-api --frozen --no-dev`，只安装 `acme-api` 及其所需传递依赖，不把 `acme-worker` 的重型依赖带进 API 容器。

## 习题 { #_7 }

??? question "习题 1：复现扁平布局掩盖漏打包文件的现象"

    某团队采用扁平布局维护包 `report_kit`，其中 `report_kit/core.py` 读取同目录的 `template.txt`。打包时配置漏掉了 `.txt` 文件，但在仓库根目录运行测试全部通过，安装到干净环境后却抛出 `FileNotFoundError`。

    请用标准库在 `tempfile.TemporaryDirectory()` 中同时构造：

    1. 扁平仓库 `flat_repo/report_kit/`（含 `core.py` 和 `template.txt`）；
    2. `src/` 仓库 `src_repo/src/report_kit/`（含 `core.py` 和 `template.txt`）；
    3. 模拟漏打包的已安装目录 `site_packages/report_kit/`（只有 `core.py`，没有 `template.txt`）。

    编写脚本分别模拟在两个仓库根目录导入 `report_kit.core` 并调用 `load_template()`，打印两种布局下的结果差异。

    ??? note "参考解答"

        通过将仓库根目录排在 `site_packages` 之前，可以复现测试在扁平布局下误读源码、在 `src/` 布局下正确命中安装目录并立刻暴露漏打包缺陷的过程：

        ```python
        import importlib
        import sys
        import tempfile
        from pathlib import Path

        CORE_CODE = """
        from pathlib import Path

        def load_template() -> str:
            return (Path(__file__).parent / "template.txt").read_text(encoding="utf-8")
        """.lstrip()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            flat_repo = root / "flat_repo"
            (flat_repo / "report_kit").mkdir(parents=True)
            (flat_repo / "report_kit" / "__init__.py").write_text("", encoding="utf-8")
            (flat_repo / "report_kit" / "core.py").write_text(CORE_CODE, encoding="utf-8")
            (flat_repo / "report_kit" / "template.txt").write_text("HELLO REPORT", encoding="utf-8")

            src_repo = root / "src_repo"
            (src_repo / "src" / "report_kit").mkdir(parents=True)
            (src_repo / "src" / "report_kit" / "__init__.py").write_text("", encoding="utf-8")
            (src_repo / "src" / "report_kit" / "core.py").write_text(CORE_CODE, encoding="utf-8")
            (src_repo / "src" / "report_kit" / "template.txt").write_text("HELLO REPORT", encoding="utf-8")

            site_pkgs = root / "site_packages"
            (site_pkgs / "report_kit").mkdir(parents=True)
            (site_pkgs / "report_kit" / "__init__.py").write_text("", encoding="utf-8")
            (site_pkgs / "report_kit" / "core.py").write_text(CORE_CODE, encoding="utf-8")

            orig_path = sys.path.copy()
            try:
                sys.path = [str(flat_repo), str(site_pkgs), *orig_path]
                mod_flat = importlib.import_module("report_kit.core")
                print("扁平布局结果:", mod_flat.load_template())

                for k in list(sys.modules):
                    if k == "report_kit" or k.startswith("report_kit."):
                        sys.modules.pop(k)

                sys.path = [str(src_repo), str(site_pkgs), *orig_path]
                mod_src = importlib.import_module("report_kit.core")
                try:
                    mod_src.load_template()
                except FileNotFoundError as err:
                    print("src 布局结果:", type(err).__name__, "已提前暴露缺失 template.txt")
            finally:
                sys.path[:] = orig_path
                for k in list(sys.modules):
                    if k == "report_kit" or k.startswith("report_kit."):
                        sys.modules.pop(k)
        ```

        输出：

        ```text
        扁平布局结果: HELLO REPORT
        src 布局结果: FileNotFoundError 已提前暴露缺失 template.txt
        ```

??? question "习题 2：编写兼容 `zipimport` 的包内 SQL 模板加载器"

    使用标准库构造一个临时的 `.zip` 包 `sql_bundle`，内部包含 `sql_bundle/queries/get_user.sql`、`sql_bundle/queries/list_orders.sql` 和一个无关的 `README.md`。实现函数 `load_sql_templates(package: str) -> dict[str, str]`：

    - 仅通过 `importlib.resources.files()` 遍历资源目录；
    - 只读取 `.sql` 文件，返回 `{文件名去后缀: UTF-8 文本内容}` 字典；
    - 在通过 `zipimport` 加载的环境下运行并打印结果。

    ??? note "参考解答"

        使用 `files(package).iterdir()` 配合 `entry.is_file()` 与 `entry.name.endswith(".sql")` 即可统一遍历目录或压缩包资源：

        ```python
        import importlib.resources as resources
        import sys
        import tempfile
        import zipfile
        from pathlib import Path


        def load_sql_templates(package: str) -> dict[str, str]:
            templates: dict[str, str] = {}
            for entry in resources.files(package).iterdir():
                if entry.is_file() and entry.name.endswith(".sql"):
                    stem = entry.name.removesuffix(".sql")
                    templates[stem] = entry.read_text(encoding="utf-8").strip()
            return templates


        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "sql_bundle.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("sql_bundle/__init__.py", "")
                zf.writestr("sql_bundle/queries/__init__.py", "")
                zf.writestr("sql_bundle/queries/get_user.sql", "SELECT id, name FROM users WHERE id = :id;")
                zf.writestr("sql_bundle/queries/list_orders.sql", "SELECT id, total FROM orders;")
                zf.writestr("sql_bundle/queries/README.md", "ignore me")

            orig_path = sys.path.copy()
            try:
                sys.path.insert(0, str(zpath))
                result = load_sql_templates("sql_bundle.queries")
                for name, sql in sorted(result.items()):
                    print(f"{name}: {sql}")
            finally:
                sys.path[:] = orig_path
                for k in list(sys.modules):
                    if k == "sql_bundle" or k.startswith("sql_bundle."):
                        sys.modules.pop(k)
        ```

        输出：

        ```text
        get_user: SELECT id, name FROM users WHERE id = :id;
        list_orders: SELECT id, total FROM orders;
        ```

??? question "习题 3：设计可测试的 CLI 入口与 `pyproject.toml` 声明"

    为分发名 `csv-profiler`（导入包名 `csv_profiler`）的工具完成两项设计：

    1. 写出 `[project]` 与 `[project.scripts]` 片段，使其安装后提供 `csvprof` 命令；
    2. 编写入口函数 `main(argv: Sequence[str] | None = None) -> int`：接收位置参数 `path` 和可选参数 `--delimiter`（默认 `","`），统计文本行数与首行列数；文件不存在时把错误信息输出到 `sys.stderr` 并返回退出码 `2`，正常返回 `0`。演示在不启动子进程的情况下直接调用 `main()` 验证两种分支。

    ??? note "参考解答"

        `pyproject.toml` 声明（分发名用连字符，导入名用下划线）：

        ```toml
        [project]
        name = "csv-profiler"
        version = "0.1.0"
        requires-python = ">=3.12"

        [project.scripts]
        csvprof = "csv_profiler.cli:main"
        ```

        入口函数与直接调用验证：

        ```python
        import argparse
        import io
        import sys
        import tempfile
        from collections.abc import Sequence
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path


        def main(argv: Sequence[str] | None = None) -> int:
            parser = argparse.ArgumentParser(prog="csvprof")
            parser.add_argument("path", type=Path, help="CSV 文件路径")
            parser.add_argument("--delimiter", default=",", help="列分隔符")
            args = parser.parse_args(argv)

            if not args.path.is_file():
                print(f"error: file not found: {args.path}", file=sys.stderr)
                return 2

            lines = args.path.read_text(encoding="utf-8").splitlines()
            cols = len(lines[0].split(args.delimiter)) if lines else 0
            print(f"rows={len(lines)} cols={cols}")
            return 0


        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sales.csv"
            sample.write_text("id,amount,region\n1,99.5,CN\n2,42.0,US\n", encoding="utf-8")

            out = io.StringIO()
            with redirect_stdout(out):
                code_ok = main([str(sample), "--delimiter", ","])
            print("正常分支:", code_ok, out.getvalue().strip())

            err = io.StringIO()
            with redirect_stderr(err):
                code_missing = main([str(Path(tmp) / "missing.csv")])
            print("缺失分支:", code_missing, err.getvalue().strip())
        ```

        输出：

        ```text
        正常分支: 0 rows=3 cols=3
        缺失分支: 2 error: file not found: .../missing.csv
        ```

## 参考资料

- [src layout vs flat layout — Python Packaging User Guide](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)
- [PEP 621 — Storing project metadata in pyproject.toml](https://peps.python.org/pep-0621/)
- [PEP 660 — Editable installs for pyproject.toml based builds](https://peps.python.org/pep-0660/)
- [importlib.resources — Package resource reading, opening and access](https://docs.python.org/3/library/importlib.resources.html)
- [importlib.metadata — Accessing package metadata](https://docs.python.org/3/library/importlib.metadata.html)
- [Using workspaces — uv Documentation](https://docs.astral.sh/uv/concepts/projects/workspaces/)
