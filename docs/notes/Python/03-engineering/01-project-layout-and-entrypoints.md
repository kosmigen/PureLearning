# 项目目录结构、包布局与运行入口

在第一章 [模块与包机制](../01-language/09-modules-and-packages.md) 中，我们已经剖析了 Python 解释器如何通过 `sys.modules`、`sys.meta_path` 与 `sys.path` 查找并加载模块。然而，理解语言层面的 `import` 机制，并不等于能搭建出经得起长期维护和发布考验的工程目录。

在实际开发中，许多令团队头疼的事故都源自目录布局与启动入口设计不当：本地 `pytest` 全绿，打成 Wheel 发布后用户一运行却报 `FileNotFoundError` 找不到内置模板；或者只要换一个工作目录执行脚本，`import` 和相对路径就全线崩溃。本节将聚焦**工程级项目布局、运行入口设计、包内资源读取与多包工作区**，一次性扫清这些高频隐患。

---

## 两种包布局的终极对决：`src/` 布局 vs 扁平（Flat）布局

Python 社区长期存在两种源码组织风格：**`src/` 布局（Src Layout）**与**扁平布局（Flat Layout）**。二者在目录结构上看似只差一层 `src/` 目录，但在导入隔离与测试可信度上却有天壤之别。

### 目录形态对比

```text
# 1. src/ 布局（现代库与应用强烈推荐）        # 2. 扁平（Flat）布局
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

### 为什么现代 Python 工程强烈推荐 `src/` 布局？

核心根源在于 Python 启动时的 `sys.path` 规则：当你在项目根目录执行 `python`、`python -m pytest` 或某些测试命令时，**当前工作目录（`""`，即仓库根目录）通常会被放在 `sys.path[0]` 的最前面**。

在**扁平布局**下，这会引发一个极其隐蔽的“测试幻觉”陷阱：

1. **意外绕过已安装包，直接测到未安装源码**：即便你修改了 `pyproject.toml` 里的打包配置，或者忘了把包安装进虚拟环境，根目录下的 `./my_pkg/` 依然能因为 `sys.path[0]` 优先匹配而被 `import my_pkg` 成功导入。
2. **漏打包数据文件与子包在本地完全暴露不出来**：假设你在 `my_pkg/templates/mail.html` 新增了一个非 `.py` 模板文件，但忘了在构建后端中声明打包它，或者新建子目录忘了放 `__init__.py`。本地跑 `pytest` 时读的是仓库里的物理源码目录，测试全部通过；直到发版到 PyPI 或构建生产 Docker 镜像后，线上才因为包里压根没有这个文件而直接崩溃！
3. **测试工具脚本与真实包混淆**：仓库根目录常放有运维脚本、`docs/`、`scripts/` 等文件夹，扁平布局容易导致意料之外的顶层名称遮蔽（Shadowing）。

换成 **`src/` 布局**后，仓库根目录下不存在 `my_pkg/` 目录（它藏在 `src/my_pkg/` 里）：

- 如果你没有通过 `uv sync` 或 `pip install -e .` 正确安装项目，`import my_pkg` 会**立刻在第一秒抛出 `ModuleNotFoundError`**，强迫你在真实安装后的环境中开发与测试。
- CI 构建出 Wheel 并安装进干净虚拟环境后，测试面对的目录拓扑与用户机器 100% 一致，任何漏打包文件、错误元数据或缺失入口都会在发布前被瞬间拦截。

```python
import sys
import tempfile
from pathlib import Path

# 模拟对比：当 sys.path[0] 指向仓库根目录时，两种布局的导入行为差异
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)

    # 1. 扁平布局：未安装到 site-packages，但仅凭 cwd=root 就能意外导入
    flat_repo = root / "flat_repo"
    (flat_repo / "demo_flat_pkg").mkdir(parents=True)
    (flat_repo / "demo_flat_pkg" / "__init__.py").write_text(
        "SOURCE = 'uninstalled-root-dir'\n", encoding="utf-8"
    )

    # 2. src/ 布局：源码位于 src/ 下，根目录无法直接命中，强制走正式安装路径
    src_repo = root / "src_repo"
    (src_repo / "src" / "demo_src_pkg").mkdir(parents=True)
    (src_repo / "src" / "demo_src_pkg" / "__init__.py").write_text(
        "SOURCE = 'installed-from-src'\n", encoding="utf-8"
    )

    orig_path = sys.path.copy()
    try:
        # 模拟在 flat_repo 根目录运行测试
        sys.path.insert(0, str(flat_repo))
        import demo_flat_pkg  # 即使没安装也能悄悄导入！

        assert demo_flat_pkg.SOURCE == "uninstalled-root-dir"

        # 模拟在 src_repo 根目录运行测试（未安装时）
        sys.path[0] = str(src_repo)
        try:
            import demo_src_pkg  # noqa: F401
        except ModuleNotFoundError:
            blocked_uninstalled = True
        else:
            blocked_uninstalled = False

        assert blocked_uninstalled is True
    finally:
        sys.path[:] = orig_path
        sys.modules.pop("demo_flat_pkg", None)
        sys.modules.pop("demo_src_pkg", None)
```

### 两种布局工程维度对照

| 对比维度 | `src/` 布局 | 扁平（Flat）布局 |
| :--- | :--- | :--- |
| **测试真实性** | **极高**：强制测试“安装后的包”，能提前暴露漏打包数据文件与元数据缺陷 | **较低**：容易误测根目录未安装源码，造成“本地过、上线炸” |
| **导入隔离性** | 仓库根目录的杂项脚本与 `tests/` 绝不会意外污染包命名空间 | 根目录下的同名 `.py` 或目录容易与依赖包产生冲突 |
| **开发上手门槛** | 需执行一次 `uv sync`（自动可编辑安装）或 `pip install -e .` | 零安装即可直接导入，但往往埋下环境不一致隐患 |
| **现代工具链支持** | `uv init --lib` / `uv init --package` 默认生成；`hatchling` / `setuptools` / `uv_build` 开箱自动发现 | 需注意排除 `tests/`、`scripts/` 被误打包进 Wheel |
| **典型适用场景** | **几乎所有生产级库、CLI 工具、微服务与多人协作应用** | 仅用于一次性内部脚本、教学演示，或无需打包分发的极简原型 |

!!! tip "现代脚手架一步到位"
    使用 `uv init --package my-tool`（构建可执行应用/CLI）或 `uv init --lib my-lib`（构建可分发库）时，`uv` 会自动生成标准的 `src/` 布局与对应的 `pyproject.toml` 构建配置，不再需要手工逐个建目录。

---

## 生产级 Python 仓库完整目录树解剖

一个规范、可直接投入团队协作与 CI/CD 的现代 Python 仓库，其标准骨架如下：

```text
acme-analytics/                         # 仓库根目录（通常与分发包名一致）
├── pyproject.toml                      # 项目元数据、依赖、入口与工具配置唯一事实来源
├── uv.lock                             # 跨平台精确锁文件（应用必提交；库通常也提交以锁齐 CI）
├── .python-version                     # 项目目标 Python 版本声明（如 3.13）
├── README.md                           # 项目简介、安装与快速开始（同时供 PyPI 展示）
├── LICENSE                             # 开源或内部许可证文件
├── .gitignore                          # 忽略 .venv/、__pycache__/、dist/、.env 等生成与敏感文件
├── .pre-commit-config.yaml             # 本地提交前自动门禁（Ruff、密钥扫描、格式检查）
├── .github/
│   └── workflows/
│       └── ci.yml                      # GitHub Actions 自动化检查、矩阵测试与发布流水线
├── src/
│   └── acme_analytics/                 # 实际导入包目录（合法 Python 标识符，snake_case）
│       ├── __init__.py                 # 包对外公共 API 门面与版本号导出
│       ├── __main__.py                 # 支持 `python -m acme_analytics` 的极薄入口
│       ├── py.typed                    # PEP 561 标记空文件：向类型检查器声明本包内含类型注解
│       ├── cli.py                      # 命令行参数解析与控制台入口函数 main()
│       ├── config.py                   # 强类型配置加载与启动校验
│       ├── core/                       # 核心业务子包
│       │   ├── __init__.py
│       │   └── pipeline.py
│       └── data/                       # 包内静态非代码资源（SQL 模板、JSON Schema 等）
│           ├── __init__.py             # 便于 importlib.resources.files("acme_analytics.data") 定位
│           └── default_rules.json
├── tests/                              # 独立测试目录（位于 src/ 之外，绝不随 Wheel 分发）
│   ├── conftest.py                     # pytest 共享 Fixture 定义
│   ├── unit/
│   │   └── test_pipeline.py
│   └── integration/
│       └── test_cli.py
└── docs/                               # 项目文档（如 MkDocs / Sphinx 源文件）
    └── index.md
```

### 核心目录与文件职责清单

| 路径 | 核心职责 | 提交进 Git | 打入 Wheel |
| :--- | :--- | :---: | :---: |
| `pyproject.toml` | 声明包名、版本、依赖、脚本入口及 Ruff / mypy / pytest 配置 | 是 | 元数据提取 |
| `uv.lock` | 记录全平台确定性依赖解析结果与哈希校验 | 是 | 否 |
| `.python-version` | 声明开发与 CI 使用的 Python 主版本（如 `3.13`） | 是 | 否 |
| `src/<pkg>/` | 所有生产代码与包内随包分发的静态资源文件 | 是 | **是** |
| `src/<pkg>/py.typed` | 空标记文件（PEP 561），告知 `mypy`/`Pyright` 可信任本包内联类型标注 | 是 | **是** |
| `tests/` | 单元、集成与端到端测试；放在 `src/` 外以模拟“外部用户视角”导入包 | 是 | **否** |
| `.venv/`、`dist/`、`__pycache__/` | 本地虚拟环境、构建产物与字节码缓存，必须加入 `.gitignore` | **否** | **否** |

!!! warning "不要把 `tests/` 放进 `src/<pkg>/` 里面"
    将测试目录放在仓库顶层 `tests/`（而不是 `src/acme_analytics/tests/`）有两大工程收益：第一，减小分发给用户的 Wheel 体积并避免暴露测试夹具数据；第二，迫使测试代码只能通过公开包路径 `from acme_analytics import ...` 访问代码，与真实调用方体验完全一致。

---

## 三种运行入口的本质差异与工程选型

写完包代码后，如何启动程序？Python 中常见的启动方式有三种，它们对 `sys.path`、`__package__` 和工作目录（`cwd`）的影响截然不同。

### 启动方式全景对照

| 运行方式 | 命令示例 | `sys.path[0]` | `__name__` / `__package__` | 适用场景与推荐度 |
| :--- | :--- | :--- | :--- | :--- |
| **1. 直接运行包内脚本** | `python src/my_pkg/cli.py` | `src/my_pkg/` | `"__main__"` / `""`（或 `None`） | **强烈不推荐用于包内模块**：极易触发相对导入失败与路径耦合 |
| **2. 以模块方式运行包** | `python -m my_pkg` | 当前工作目录 `""` | `"__main__"` / `"my_pkg"` | **推荐**：标准包级执行入口、调试指定子模块（如 `python -m pytest`） |
| **3. 声明式控制台脚本** | `mycli --help` | 虚拟环境已安装路径 | 由生成垫片调用 `my_pkg.cli:main` | **生产首选**：CLI 工具与运维命令的终极交付形态，脱离路径任意目录可用 |

### 方式 1：直接运行包内脚本 `python src/my_pkg/cli.py` 的两大陷阱

许多初学者习惯直接把包里的某个 `.py` 文件当成脚本去运行，这会立刻踩中两个典型坑：

1. **破坏包上下文，引发 `ImportError`**：当你执行 `python src/my_pkg/cli.py` 时，Python 把 `src/my_pkg/`（而不是 `src/`）放进了 `sys.path[0]`，并将 `cli.py` 的 `__package__` 置为空。结果文件内无论是写相对导入 `from .core import run`（报错 `attempted relative import with no known parent package`），还是在未安装包时写绝对导入 `from my_pkg.core import run`（报错 `ModuleNotFoundError`），都会直接崩盘。
2. **诱导编写脆弱的 `sys.path.append("..")` 黑魔法与 `cwd` 相对路径**：为了强行让脚本跑起来，有人会在文件顶部硬改 `sys.path`，或写 `open("data/config.json")`，导致程序一旦换到其他目录启动（例如 cron 定时任务或容器入口）便立刻找不到文件。

!!! note "安全路径模式：`python -P` 与 `PYTHONSAFEPATH=1`"
    从 Python 3.11 开始，传入 `-P` 参数或设置环境变量 `PYTHONSAFEPATH=1` 可以禁止解释器自动将脚本目录或当前目录注入 `sys.path[0]`。这在生产环境执行已安装的包（`python -P -m my_pkg`）时尤为安全，可防止当前目录下恰好存在名为 `json.py` 或 `logging.py` 的文件劫持标准库。

### 方式 2：模块方式运行 `python -m my_pkg` 与 `__main__.py`

在包目录 `src/my_pkg/` 下放置一个名为 **`__main__.py`** 的特殊模块，就能把**整个包变成一个可直接执行的程序**——这正是标准库 `python -m http.server`、`python -m venv`、`python -m unittest` 背后的工作机制。

工程最佳实践是保持 `__main__.py` **极度精简（Thin Wrapper）**，不写任何业务逻辑，只负责转调 `cli.py` 中的 `main()` 函数，并用 `raise SystemExit(main())` 把整数退出码正确交还给操作系统：

```python
# src/acme_analytics/__main__.py
from acme_analytics.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
```

下面通过一段标准库代码，动态创建一个包含 `__init__.py`、`cli.py` 和 `__main__.py` 的完整包，并真实用子进程 `python -m` 启动验证：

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
    # 故意把工作目录切到 tmp 之外（或任意其他目录），验证包内相对导入依然完全正常
    result = subprocess.run(
        [sys.executable, "-m", "mini_tool", "Kosmigen"],
        cwd=tmp,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "mini_tool 1.0.0: hello, Kosmigen!"
```

### 方式 3：声明式控制台脚本入口 `[project.scripts]` 与 `[project.gui-scripts]`

对于交付给开发者、运维人员或终端用户的命令行工具，记住一长串 `python -m acme_analytics.cli ...` 显然不够优雅。PEP 621 标准允许你在 `pyproject.toml` 中声明**控制台脚本入口（Entry Points）**：

```toml
[project]
name = "acme-analytics"
version = "0.2.0"

[project.scripts]
# 格式：可执行命令名 = "导入模块路径:入口函数名"
acme = "acme_analytics.cli:main"

[project.gui-scripts]
# 仅用于桌面 GUI 应用：在 Windows 上会自动绑定 pythonw.exe，启动时不弹出黑色控制台窗口
acme-studio = "acme_analytics.gui:launch"
```

当你执行 `uv sync`、`uv tool install .` 或 `pip install .` 安装该包时，安装器会自动完成以下工作：

1. 在虚拟环境的 `bin/` 目录（POSIX，如 `.venv/bin/acme`）或 `Scripts/` 目录（Windows，如 `.venv/Scripts/acme.exe`）中生成平台原生的可执行垫片文件（Wrapper Script）。
2. 该垫片文件头部固定写死了对应虚拟环境 Python 解释器的绝对路径（Shebang），内容等价于导入 `acme_analytics.cli` 并执行 `sys.exit(main())`。
3. 只要该路径在 `$PATH` 中（或通过 `uv run acme` 调用），用户在**文件系统任意目录**下直接输入 `acme --version` 即可运行，完全脱离仓库源码路径。

#### 可测试的 `main()` 函数设计规范

为了让 `[project.scripts]` 与单元测试都能优雅复用同一个入口函数，推荐遵循**“显式接收 `argv` + 返回整数退出码”**的签名约定：

```python
import argparse
from collections.abc import Sequence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="acme", description="数据处理命令行工具")
    parser.add_argument("input_name", help="待处理的数据集名称")
    parser.add_argument("--dry-run", action="store_true", help="仅演练不写入")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """既可由 [project.scripts] 无参调用，也可在单元测试中传入自定义 argv 列表。"""
    parser = build_parser()
    # 当 argv 为 None 时，parse_args 自动读取 sys.argv[1:]
    ns = parser.parse_args(argv)
    mode = "DRY-RUN" if ns.dry_run else "EXECUTE"
    print(f"[{mode}] processing {ns.input_name}")
    return 0


# 单元测试中可直接调用 main(["orders", "--dry-run"])，无需启动子进程或 monkeypatch sys.argv！
assert main(["orders", "--dry-run"]) == 0
```

#### 可编辑安装（Editable Install）的底层原理

在开发期，你显然不希望每改一行 `src/acme_analytics/cli.py` 就重新打包安装一遍。执行 `uv sync`（对包含 `[build-system]` 的项目默认开启可编辑安装）或 `pip install -e .` 时，构建后端会按照 **PEP 660** 生成一个轻量级的 **Editable Wheel** 并安装到 `.venv/lib/python3.x/site-packages/` 中：

- 它**不会**把你的 `.py` 源码复制到 `site-packages/`，而是在 `site-packages/` 中写入：
  1. 一个极小的 `.pth` 路径文件（例如 `_acme_analytics.pth`，内容就是 `/abs/path/to/repo/src`）或基于 `sys.meta_path` 的轻量导入钩子；
  2. 完整的元数据目录 `acme_analytics-0.2.0.dist-info/`（支持 `importlib.metadata.version("acme-analytics")`）；
  3. 已经生成好的 `.venv/bin/acme` 控制台入口命令。
- 因此，你对 `src/` 下任意 Python 代码和静态资源文件的修改都会**实时生效**，无需重新安装。

!!! warning "什么情况下必须重新执行 `uv sync` / `pip install -e .`？"
    可编辑安装仅映射源码目录，**不会**实时重新解析 `pyproject.toml` 元数据。一旦你修改了以下内容，必须重新运行 `uv sync`：

    - 在 `[project.scripts]` 中新增、重命名或删除了命令行入口；
    - 修改了 `[project]` 的版本号、依赖项或入口点插件（`[project.entry-points]`）；
    - 编译型扩展模块（C / Cython / Rust）修改了源码需要重新编译。

---

## 包内非代码资源文件的正确读取（`importlib.resources`）

生产包里经常需要随代码一同分发非 `.py` 静态资产：例如 SQL 查询模板、JSON Schema 校验规则、邮箱 HTML 模板、机器学习小型词表或内置默认配置。

### 为什么相对路径与 `__file__` 拼接都很脆弱？

1. **裸相对路径（绝对禁止）**：`open("src/my_pkg/data/rules.json")` 或 `open("data/rules.json")` 完全依赖进程启动时的当前工作目录（`os.getcwd()`）。用户换个目录运行 `acme` 立刻报 `FileNotFoundError`。
2. **`Path(__file__).parent / "data/rules.json"`（隐性脆弱）**：虽然它摆脱了 `cwd` 依赖，但它强假设了“包一定以普通解压目录的形式躺在物理磁盘上”。一旦你的包通过 **`.zip` 归档（`zipimport` / zipapp）**、冻结单文件可执行程序或某些虚拟内存加载器运行，`__file__` 要么不存在，要么指向一个类似 `/tmp/app.zip/my_pkg/core.py` 的虚拟路径——操作系统原生的 `open()` 根本无法直接打开压缩包内部的路径！

### 现代标准解法：`importlib.resources.files()` 与 `as_file()`

Python 3.9 起引入、并在 3.12–3.14 成为唯一推荐标准的 **`importlib.resources.files()`** 接口，直接基于包的加载器（Loader）抽象读取资源，彻底屏蔽底层是普通目录、`.zip` 包还是冻结镜像的差异：

- `files("acme_analytics.data")` 返回一个实现 `Traversable` 协议的目录对象；
- 调用 `.joinpath("default_rules.json")` 定位子资源，并用 `.read_text(encoding="utf-8")` 或 `.read_bytes()` 直接读入内存；
- 如果你必须把资源路径传给只认真实操作系统文件路径的外部工具或 C 扩展库（例如 `sqlite3.connect(path)` 或 `subprocess`），使用 **`with importlib.resources.as_file(resource) as disk_path:`** 上下文管理器——当资源本来就在磁盘上时它零拷贝直接返回原路径；当资源在 `.zip` 压缩包内时，它自动解压到临时文件并在退出 `with` 块时安全清理！

下面这段完整可运行代码把一个包含 JSON 数据文件的包真正打包进了 `.zip` 文件中，并现场对比 `Path(__file__)` 失败与 `importlib.resources` 完美通杀的效果：

```python
import importlib.resources as resources
import json
import sys
import tempfile
import zipfile
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    zip_path = Path(tmp) / "bundled_app.zip"

    # 构造一个纯内存/ZIP 分发的包：zip_demo_pkg/data/rules.json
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
        import zip_demo_pkg

        # 反面教材：基于 __file__ 拼接路径直接 open()，在 zipimport 下直接失败！
        naive_path = Path(zip_demo_pkg.__file__).parent / "data" / "rules.json"
        try:
            naive_path.read_text(encoding="utf-8")
        except (FileNotFoundError, NotADirectoryError):
            naive_failed = True
        else:
            naive_failed = False
        assert naive_failed is True

        # 现代标准写法 1：直接通过 Traversable 协议读取文本/字节（零临时文件开销）
        rule_res = resources.files("zip_demo_pkg.data").joinpath("rules.json")
        config = json.loads(rule_res.read_text(encoding="utf-8"))
        assert config == {"max_retries": 3, "timeout_sec": 10}

        # 现代标准写法 2：需要真实磁盘文件路径传给外部库时，用 as_file() 自动临时落盘并清理
        with resources.as_file(rule_res) as real_fs_path:
            assert real_fs_path.is_file()
            assert json.loads(real_fs_path.read_text(encoding="utf-8"))["max_retries"] == 3
    finally:
        sys.path[:] = orig_path
        for mod_name in list(sys.modules):
            if mod_name == "zip_demo_pkg" or mod_name.startswith("zip_demo_pkg."):
                sys.modules.pop(mod_name, None)
```

!!! tip "确保构建后端确实把非 `.py` 资源打进了 Wheel"
    - 使用 **`hatchling`** 或 **`uv_build`** 时，位于 `src/<pkg>/` 内的普通非代码资源文件默认会被自动包含进 Wheel（除非被 `.gitignore` 忽略）。
    - 使用 **`setuptools`** 时，默认可能只打包 `.py` 文件，需在 `pyproject.toml` 中显式配置：
      ```toml
      [tool.setuptools.package-data]
      acme_analytics = ["py.typed", "data/*.json", "templates/*.sql"]
      ```
    - 资源所在子目录（如 `data/`）建议放一个空的 `__init__.py`，这样 `resources.files("acme_analytics.data")` 在所有 Python 版本与加载器下都最稳健。

---

## 分发包名 vs 导入包名，以及多包单体仓库（Monorepo）

### 分发包名（Distribution Name）vs 导入包名（Import Name）

在 Python 生态中，一个“包”其实有两个不同层面的名字，新手极易混淆：

| 维度 | 分发包名（Distribution Name） | 导入包名（Import Name） |
| :--- | :--- | :--- |
| **定义位置** | `pyproject.toml` 中的 `[project].name` | `src/` 下的实际 Python 包目录名 |
| **使用场景** | PyPI 检索、`uv add <name>`、`pip install <name>`、`importlib.metadata.version("<name>")` | 代码中的 `import <name>`、`from <name> import ...` |
| **命名规范** | PEP 503 规范化：不区分大小写，连续的 `-`、`_`、`.` 等价；习惯用连字符（kebab-case），如 `my-awesome-tool` | 必须是合法 Python 标识符（绝不能含 `-`）；遵循 PEP 8 全小写下划线（snake_case），如 `my_awesome_tool` |
| **生态历史著名不一致案例** | `scikit-learn`、`beautifulsoup4`、`Pillow`、`PyYAML` | `sklearn`、`bs4`、`PIL`、`yaml` |

**新建项目黄金法则**：保持分发名与导入名**一一对应**（分发名用连字符 `acme-analytics`，导入名用下划线 `acme_analytics`），避免给使用者制造额外的心智负担。

在运行期，标准库 `importlib.metadata` 可以查询分发包版本号以及分发名与导入名的映射关系：

```python
import re
from importlib import metadata


def normalize_distribution_name(name: str) -> str:
    """按 PEP 503 规范将任意分发包名归一化为标准比较形式。"""
    return re.sub(r"[-_.]+", "-", name).lower()


assert normalize_distribution_name("My_Awesome.Tool") == "my-awesome-tool"
assert normalize_distribution_name("my--awesome-tool") == "my-awesome-tool"

# 运行期自省当前环境中“导入顶层包名 -> 所属分发包名列表”的映射
mapping = metadata.packages_distributions()
assert isinstance(mapping, dict)
```

### 多包单体仓库（Monorepo / `uv` Workspaces）结构概览

当系统成长为多个紧密协作的内部组件（例如共享领域模型 `acme-core`、Web 接口服务 `acme-api` 和异步后台任务 `acme-worker`）时，把它们拆成 3 个独立 Git 仓库往往会导致频繁发内部版与版本漂移。此时可以采用 **Monorepo + `uv` Workspace（工作区）**架构：

```text
acme-platform/                          # Workspace 根目录
├── pyproject.toml                      # 定义 [tool.uv.workspace] 成员列表
├── uv.lock                             # 整个工作区共享唯一一份统一锁文件！
└── packages/
    ├── acme-core/                      # 内部共享基础库
    │   ├── pyproject.toml
    │   └── src/acme_core/
    ├── acme-api/                       # 对外 API 服务（依赖 acme-core）
    │   ├── pyproject.toml
    │   └── src/acme_api/
    └── acme-worker/                    # 后台任务节点（依赖 acme-core）
        ├── pyproject.toml
        └── src/acme_worker/
```

根目录 `pyproject.toml` 只需声明工作区成员通配符：

```toml
[tool.uv.workspace]
members = ["packages/*"]
```

子包 `packages/acme-api/pyproject.toml` 像声明普通依赖一样写入 `acme-core`，并在 `[tool.uv.sources]` 中指明它来自当前工作区：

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

**Workspace 模式的核心工程红利**：

- **唯一锁文件（Single Lockfile）**：`acme-core`、`acme-api` 与 `acme-worker` 的全部传递依赖在根目录唯一一份 `uv.lock` 中统一求解，杜绝不同服务依赖冲突的“版本分裂”。
- **跨包原子提交与即时热联动**：在单个 Pull Request 中同时修改 `acme-core` 接口与 `acme-api` 调用方，由于所有工作区成员均以可编辑方式安装在同一虚拟环境中，改完无需打包即可直接跑全仓测试。
- **独立打包与镜像构建**：上线部署时仍可按包精准导出依赖（如 `uv sync --package acme-api --frozen --no-dev`），只装 API 所需依赖而不把 `worker` 的重型库塞进 API 容器。

---

## 练习与实战

### 练习 1：复现并诊断“扁平布局隐蔽漏打包”事故

假设某团队采用扁平布局开发了库 `report_kit`，其中 `report_kit/core.py` 使用 `Path(__file__).parent / "template.txt"` 读取同目录的模板文件。他们在仓库根目录运行 `pytest` 全部通过，但将代码拷贝打包（故意模拟打包配置漏掉了 `.txt` 文件）安装到目标环境后却崩溃了。

请编写一段自包含的标准库验证脚本，在 `tempfile.TemporaryDirectory()` 中同时构造：
1. 源目录 `flat_repo/report_kit/`（含 `core.py` 和 `template.txt`）；
2. 模拟的“已安装目录” `site_packages/report_kit/`（只含 `core.py`，漏掉了 `template.txt`）；

并断言证明：当 `sys.path` 优先命中 `flat_repo` 时读取成功（测试假绿），而当把源码移入 `src_repo/src/report_kit/` 且 `sys.path` 只包含 `src_repo` 和 `site_packages` 时，漏打包的 `FileNotFoundError` 会立刻暴露！

??? success "点击查看答案与解析"
    这道题直观还原了 `src/` 布局最核心的工程价值：**阻止测试环境绕过安装目录偷看本地源码树**。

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

        # 1. 扁平布局仓库根目录（含源码和 template.txt）
        flat_repo = root / "flat_repo"
        (flat_repo / "report_kit").mkdir(parents=True)
        (flat_repo / "report_kit" / "__init__.py").write_text("", encoding="utf-8")
        (flat_repo / "report_kit" / "core.py").write_text(CORE_CODE, encoding="utf-8")
        (flat_repo / "report_kit" / "template.txt").write_text("HELLO REPORT", encoding="utf-8")

        # 2. src/ 布局仓库根目录（源码藏在 src/ 下）
        src_repo = root / "src_repo"
        (src_repo / "src" / "report_kit").mkdir(parents=True)
        (src_repo / "src" / "report_kit" / "__init__.py").write_text("", encoding="utf-8")
        (src_repo / "src" / "report_kit" / "core.py").write_text(CORE_CODE, encoding="utf-8")
        (src_repo / "src" / "report_kit" / "template.txt").write_text("HELLO REPORT", encoding="utf-8")

        # 3. 模拟打包漏掉了 template.txt 的安装目录 site-packages
        site_pkgs = root / "site_packages"
        (site_pkgs / "report_kit").mkdir(parents=True)
        (site_pkgs / "report_kit" / "__init__.py").write_text("", encoding="utf-8")
        (site_pkgs / "report_kit" / "core.py").write_text(CORE_CODE, encoding="utf-8")

        orig_path = sys.path.copy()
        try:
            # 场景 A：扁平布局根目录跑 pytest -> 误命中 flat_repo，掩盖了漏打包缺陷！
            sys.path = [str(flat_repo), str(site_pkgs), *orig_path]
            mod_flat = importlib.import_module("report_kit.core")
            assert mod_flat.load_template() == "HELLO REPORT"

            # 清理缓存，切换到场景 B：src/ 布局根目录跑 pytest -> 正确命中 site_packages，立刻暴露缺陷！
            for k in list(sys.modules):
                if k == "report_kit" or k.startswith("report_kit."):
                    sys.modules.pop(k)

            sys.path = [str(src_repo), str(site_pkgs), *orig_path]
            mod_installed = importlib.import_module("report_kit.core")
            try:
                mod_installed.load_template()
            except FileNotFoundError:
                bug_caught_early = True
            else:
                bug_caught_early = False

            assert bug_caught_early is True
        finally:
            sys.path[:] = orig_path
            for k in list(sys.modules):
                if k == "report_kit" or k.startswith("report_kit."):
                    sys.modules.pop(k)
    ```

### 练习 2：编写支持 `zipimport` 的包内多模板加载器

请你用标准库构造一个包含多份 SQL 模板文件（`queries/get_user.sql`、`queries/list_orders.sql`）的临时 `.zip` 包 `sql_bundle`，并实现函数 `load_sql_templates(package: str) -> dict[str, str]`：
- 仅使用 `importlib.resources.files()` 遍历该资源目录下的所有 `.sql` 文件（忽略 `__init__.py` 等其他文件）；
- 返回 `{文件名不带后缀: 文件UTF-8文本内容}` 的字典；
- 在通过 `zipimport` 导入的环境下验证通过。

??? success "点击查看答案与解析"
    使用 `files(package).iterdir()` 配合 `item.is_file()` 与 `item.name.endswith(".sql")` 即可优雅遍历任意加载器下的资源目录，无需关心底层是否为真实文件夹。

    ```python
    import importlib.resources as resources
    import sys
    import tempfile
    import zipfile
    from pathlib import Path


    def load_sql_templates(package: str) -> dict[str, str]:
        templates: dict[str, str] = {}
        root = resources.files(package)
        for entry in root.iterdir():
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
            assert result == {
                "get_user": "SELECT id, name FROM users WHERE id = :id;",
                "list_orders": "SELECT id, total FROM orders;",
            }
        finally:
            sys.path[:] = orig_path
            for k in list(sys.modules):
                if k == "sql_bundle" or k.startswith("sql_bundle."):
                    sys.modules.pop(k)
    ```

### 练习 3：设计可单元测试的 CLI 入口与 `pyproject.toml` 声明审查

为一个名为 `csv-profiler`（导入包名 `csv_profiler`）的 CLI 工具：
1. 写出它完整的 `[project]` 与 `[project.scripts]` 片段，使其安装后提供 `csvprof` 命令；
2. 编写入口函数 `main(argv: Sequence[str] | None = None) -> int`：接收位置参数 `path` 和可选参数 `--delimiter`（默认 `","`），统计给定文本行数并在文件不存在时输出错误信息到 `stderr` 且返回非零退出码 `2`；
3. 编写单元测试断言验证正常文件返回 `0`、缺失文件返回 `2`。

??? success "点击查看答案与解析"
    `pyproject.toml` 声明如下（分发名用连字符 `csv-profiler`，导入名用下划线 `csv_profiler`）：

    ```toml
    [project]
    name = "csv-profiler"
    version = "0.1.0"
    requires-python = ">=3.12"

    [project.scripts]
    csvprof = "csv_profiler.cli:main"
    ```

    入口实现与无子进程单元测试（`main` 返回退出码而非直接调用 `sys.exit()`，测试极其干净）：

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
        assert code_ok == 0
        assert out.getvalue().strip() == "rows=3 cols=3"

        err = io.StringIO()
        with redirect_stderr(err):
            code_missing = main([str(Path(tmp) / "missing.csv")])
        assert code_missing == 2
        assert "file not found" in err.getvalue()
    ```
