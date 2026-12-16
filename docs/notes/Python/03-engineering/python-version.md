# Python 版本与项目环境

本文介绍如何确认当前实际运行的 Python 解释器、在多版本共存环境下为项目指定版本、区分项目配置中常见的几类版本号、对齐终端与编辑器等不同入口，以及排查模块导入来源和版本不匹配问题。示例基于 Python 3.14（标准库与命令适用于 Python 3.12+）。

同一个脚本在终端能正常执行，换到编辑器或 IDE 里却报 `ModuleNotFoundError` 或 `SyntaxError`，最常见的原因并不是代码或依赖损坏，而是两个入口启动了不同的 Python 解释器。排查这类问题时，应当先确认解释器路径与环境，再检查包安装状态。

## 确认当前正在运行哪个解释器

把下面的诊断脚本保存为 `check_python.py`，分别在终端、编辑器运行按钮或交互窗口中执行，对比输出结果：

```python
import sys
from pathlib import Path

in_venv = sys.prefix != sys.base_prefix
print("解释器路径:", sys.executable)
print("Python 版本:", f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")
print("使用虚拟环境:", in_venv)
print("sys.prefix:", sys.prefix)
print("sys.base_prefix:", sys.base_prefix)

pyvenv_cfg = Path(sys.prefix) / "pyvenv.cfg"
print("存在 pyvenv.cfg:", pyvenv_cfg.is_file())
```

在虚拟环境中运行的典型输出（路径因操作系统和安装方式而异）：

```text
解释器路径: /path/to/project/.venv/bin/python
Python 版本: 3.14.2
使用虚拟环境: True
sys.prefix: /path/to/project/.venv
sys.base_prefix: /opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14
存在 pyvenv.cfg: True
```

理解这几个字段的含义，可以快速判断环境是否隔离正确：

- **`sys.executable`**：当前进程实际启动的解释器可执行文件路径。即便终端和编辑器都打印 `3.14.2`，只要 `sys.executable` 不同，它们背后对应的 `site-packages` 目录就不同。
- **`sys.prefix` 与 `sys.base_prefix`**：在基础安装下两者相同；在通过标准库 `venv` 或 `uv venv` 创建的虚拟环境中，`sys.prefix` 指向当前虚拟环境目录（如 `.venv`），`sys.base_prefix` 指向创建它所依托的基础 Python 安装目录。因此 `sys.prefix != sys.base_prefix` 是判断是否处于虚拟环境的可靠依据。
- **`pyvenv.cfg`**：Python 启动时检测解释器所在目录的上一级是否存在 `pyvenv.cfg`（PEP 405）。该文件记录了基础安装路径（`home`）、是否继承系统包（`include-system-site-packages`）和版本号，决定解释器加载哪一套 `site-packages`。

## 多版本共存与版本指定

一台开发机上往往同时装有多个 Python：操作系统自带版本、Homebrew 或官方安装包提供的版本、`uv` 托管的独立版本，或是不同项目所需的 3.12、3.13 与 3.14。此外，Python 3.13+ 还提供自由线程构建（如 `3.14t`），需要与常规 GIL 构建区分。

### 查看可用版本并创建指定版本的虚拟环境

如果目标项目目录中尚无 `.venv`，先确认目标解释器已安装，再用该版本显式创建虚拟环境：

| 平台或工具 | 检查已安装版本 | 为项目创建指定版本环境 |
| --- | --- | --- |
| Windows（Python Install Manager，PEP 773） | `py list` | `py -V:3.14 -m venv .venv` |
| Windows（传统 Python Launcher） | `py -0p` | `py -3.14 -m venv .venv` |
| macOS / Linux（系统或 Homebrew 多版本） | `python3.14 --version` | `python3.14 -m venv .venv` |
| 跨平台（使用 `uv` 托管解释器） | `uv python list` | `uv venv --python 3.14` |

在 macOS 或 Linux 上，如果终端里 `python3` 指向的不是预期版本，可以用 `which -a python3` 查看 `PATH` 中所有候选可执行文件的顺序。创建环境后，按[虚拟环境与包管理](../00-language-basics/12-venv.md)中的步骤激活，再运行一次 `check_python.py` 确认路径一致。

### 使用 `.python-version` 固定项目默认版本

在多人协作或 CI 场景下，仅靠 README 口头约定版本很容易漂移。常见做法是在仓库根目录维护 `.python-version` 文件：

```sh
# 使用 uv 下载并固定项目默认 Python 版本（自动写入 .python-version）
uv python install 3.14
uv python pin 3.14
```

`.python-version` 内容通常只有一行版本号（例如 `3.14` 或 `3.14.2`）：

- 写到次版本（`3.14`）时，工具会自动选用本地或官方最新的 3.14.x 安全补丁版，适合大多数开发与 CI 场景；
- 写到修订号（`3.14.2`）时，会要求精确匹配该补丁版本，适合对运行时行为有严格锁定要求的生产服务。

`.python-version` 已被 `uv`、`pyenv` 以及主流编辑器广泛识别。关于 `pyproject.toml`、`uv` 与跨平台锁文件的完整协作方式，可进一步阅读[pyproject.toml、uv 和依赖复现](02-pyproject-and-uv.md)。

## 区分四类版本号：项目、范围声明、运行版本与依赖

查看项目配置文件时，初学者常把几种数字混为一谈。以一段典型的 `pyproject.toml` 为例：

```toml
[project]
name = "invoice-cli"
version = "0.2.0"
requires-python = ">=3.12,<3.15"
dependencies = ["httpx>=0.28,<1"]
```

这四类版本各自承担完全不同的职责：

| 版本概念 | 所在位置或查询方式 | 含义与作用 |
| --- | --- | --- |
| 项目自身版本 | `[project].version`（`0.2.0`） | 当前项目或发行包对外发布的版本号 |
| 支持的 Python 范围 | `[project].requires-python`（`>=3.12,<3.15`） | 声明兼容的解释器区间（此例覆盖 3.12、3.13 与 3.14 稳定版），供包解析器校核 |
| 实际运行的 Python 版本 | `.python-version` 或 `sys.version_info` | 当前进程真正启动的解释器版本 |
| 第三方依赖版本 | `[project].dependencies` 与锁文件 `uv.lock` | 约束与记录第三方库版本，与 Python 自身版本号没有对应关系 |

两点需要特别分清：

1. **修改 `requires-python` 不会自动切换解释器**：它只是向打包工具和依赖解析器声明兼容性。如果当前终端仍激活着 Python 3.11 的旧虚拟环境，直接运行 `python check_python.py` 仍会使用 3.11。
2. **库与应用的 `requires-python` 上界取舍**：最终部署的应用可以把上界与线上镜像对齐（例如 `<3.15`）；但供他人安装的库通常只写下界（例如 `>=3.12`），除非已确认不兼容新版本，否则过早写死上界会阻碍下游升级 Python。

对比不同入口时，要同时记录完整的启动命令：使用 `uv` 管理项目时，通过 `uv run python check_python.py` 查看 `uv` 按 `.python-version` 和 `requires-python` 选中的环境；手工管理虚拟环境时，直接运行 `.venv/bin/python check_python.py`（Windows 为 `.\.venv\Scripts\python.exe check_python.py`）。把两个不同入口的输出混在一起比对，很容易误判问题根源。

### Python 3.12–3.14 的常见版本门槛

当代码在不同解释器间报 `SyntaxError` 或 `ModuleNotFoundError` 时，往往涉及特定次版本才引入的语法或标准库能力：

| 最低版本 | 代表性特性与变化 | 低版本常见表现 |
| --- | --- | --- |
| Python 3.12 | PEP 695 泛型参数语法（`def first[T](items: list[T]) -> T:`）、PEP 701 放宽 f-string 嵌套引号与换行 | 3.11 及以下直接报 `SyntaxError` |
| Python 3.13 | `venv` 默认生成 `.gitignore`、改进交互式 REPL、引入实验性自由线程构建 | 旧版 `venv` 无 `--without-scm-ignore-files` 选项 |
| Python 3.14 | PEP 649/749 注解延迟求值、PEP 750 模板字符串（`t"..."`）、标准库 `compression.zstd`、官方支持自由线程构建、Windows Python Install Manager | 3.13 及以下导入 `compression.zstd` 或使用 `t"..."` 会失败 |

## 对齐终端、编辑器与子进程入口

即使本机已经建好 `.venv`，不同工具入口仍可能各自选中不同的解释器：

- **编辑器与 IDE**：VS Code 需要通过命令面板的 `Python: Select Interpreter` 指向项目 `.venv` 内的解释器（或写入工作区设置 `python.defaultInterpreterPath`）；PyCharm 则在项目设置的 Python Interpreter 中绑定同一路径。切换解释器后，**已经打开的内置终端和 REPL 会话不会自动刷新 `PATH`**，需要关闭重开或重新激活。
- **Jupyter Notebook / Lab**：Notebook 内核（Kernel）由所选的 `ipykernel` 决定，而不是由启动 `jupyter` 命令的终端决定。在单元格中执行 `import sys; print(sys.executable)` 可以立即核对内核归属；推荐在项目环境中安装 `ipykernel`，或用 `uv run --with jupyter jupyter lab` 启动。
- **Python 脚本内部启动子进程**：在脚本里调用其他模块或工具时，不要硬编码 `"python"` 或 `"python3"`，应使用 `sys.executable`，确保子进程继承当前虚拟环境：

```python
import subprocess
import sys

# 始终复用当前进程的解释器，避免意外落回系统全局 Python
cmd = [sys.executable, "-m", "json.tool", "--help"]
result = subprocess.run(cmd, capture_output=True, text=True, check=True)
print("子进程退出码:", result.returncode)
print("输出首行:", result.stdout.splitlines()[0])
```

输出（`usage:` 后的解释器名随可执行文件名显示为 `python` 或 `python3.14`）：

```text
子进程退出码: 0
输出首行: usage: python -m json.tool [-h] [--sort-keys] [--no-ensure-ascii]
```

## 核对库的安装位置与导入来源

确认解释器一致后，如果仍然出现找不到模块、导入内容不对或缺少新接口的问题，可以在 `check_python.py` 末尾加入模块定位检查。这段代码只依赖标准库，即便未安装目标包也能正常运行：

```python
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec


def inspect_package(import_name: str, dist_name: str | None = None) -> None:
    spec = find_spec(import_name)
    print(f"[{import_name}] 导入来源:", spec.origin if spec else "未找到")
    pkg = dist_name or import_name
    try:
        print(f"[{pkg}] 发行版本:", version(pkg))
    except PackageNotFoundError:
        print(f"[{pkg}] 未找到发行包元数据")


inspect_package("json")
inspect_package("httpx")
```

未安装 `httpx` 的环境中输出如下（`json` 路径随安装位置变化）：

```text
[json] 导入来源: /opt/homebrew/Cellar/python@3.14/3.14.2_1/Frameworks/Python.framework/Versions/3.14/lib/python3.14/json/__init__.py
[json] 未找到发行包元数据
[httpx] 导入来源: 未找到
[httpx] 未找到发行包元数据
```

标准库模块（如 `json`）属于解释器内置，不在 PyPI 发行包元数据中，因此 `version("json")` 抛出 `PackageNotFoundError` 是正常现象。对于第三方库，还要注意**导入名与发行包名不一定相同**，例如 `import yaml` 对应的发行包名是 `PyYAML`，`import PIL` 对应 `pillow`。在运行期可以调用 `importlib.metadata.packages_distributions()` 查询当前环境中所有顶层导入名到发行包名的映射。

### 识别本地文件遮蔽（Shadowing）

Python 启动脚本时，脚本所在目录或当前工作目录通常排在 `sys.path` 最前面。如果在项目根目录新建了名为 `httpx.py`、`email.py` 或 `json.py` 的文件，它会优先于 `site-packages` 甚至标准库被导入，导致出现奇怪的 `AttributeError` 或循环导入。

下面在临时目录中模拟同名文件遮蔽 `json` 模块的过程（仅使用 `PathFinder.find_spec` 探测，不改动真实 `sys.path`）：

```python
import sys
from importlib.machinery import PathFinder
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as tmp:
    shadow_file = Path(tmp) / "json.py"
    shadow_file.write_text("# shadow module\n", encoding="utf-8")

    search_paths = [tmp, *sys.path]
    spec = PathFinder.find_spec("json", search_paths)
    print("命中的模块路径:", spec.origin if spec else None)
    print("是否被本地文件遮蔽:", spec is not None and Path(spec.origin).parent == Path(tmp))
```

输出（临时目录路径每次不同）：

```text
命中的模块路径: /var/folders/.../json.py
是否被本地文件遮蔽: True
```

### 常见环境异常排查对照表

| 观察到的现象 | 优先核对的方向 |
| --- | --- |
| 终端和编辑器的 `sys.executable` 路径不同 | 把编辑器运行配置、测试运行器对齐到项目 `.venv`，并重启已打开的终端或交互会话 |
| Python 版本在 `requires-python` 范围内，但 `find_spec` 返回 `None` | 确认是否在该解释器对应的环境中同步了依赖（`uv sync` 或 `.venv/bin/python -m pip install`） |
| `version()` 能查到发行包，但 `spec.origin` 位于项目目录而非 `site-packages` | 检查项目目录或当前工作目录下是否存在同名 `.py` 文件或目录遮蔽了已安装包 |
| `find_spec` 命中 `site-packages`，但运行时报 `ImportError` 或缺少属性 | 对比 `version()` 输出、锁文件版本和代码使用的 API 所属版本，必要时更新锁文件并重新同步 |
| 直接运行脚本正常，但在子进程或 CI 测试中报缺少依赖 | 检查子进程是否误写了 `"python3"` 而非 `sys.executable`，以及 CI 是否用 `uv run` 或 `.venv/bin/python` 启动 |

## 习题

??? question "习题 1：定位终端与编辑器解释器不一致引发的语法错误"

    同一台机器上，终端使用的是 Python 3.14，编辑器默认选中的是 Python 3.11。项目中 `pyproject.toml` 声明了 `requires-python = ">=3.12,<3.15"`，且依赖 `httpx>=0.28,<1`。在编辑器里运行包含下面代码的脚本时直接报 `SyntaxError`：

    ```python
    def first[T](items: list[T]) -> T:
        return items[0]
    ```

    请问：在编辑器终端里重新安装 `httpx` 能解决这个问题吗？正确的排查与修复顺序是什么？

    ??? note "参考解答"

        重新安装 `httpx` 没有用。原因如下：

        1. `def first[T](items: list[T]) -> T:` 使用的是 PEP 695 类型参数语法，需要 Python 3.12 及以上版本的解析器才能通过语法检查；Python 3.11 在编译阶段就会报 `SyntaxError`，根本不会执行到导入 `httpx` 的步骤。
        2. 编辑器当前选中的 Python 3.11 也不满足 `pyproject.toml` 中 `requires-python = ">=3.12,<3.15"` 的声明。

        正确顺序：

        1. 把编辑器的 Python 解释器切换为项目 `.venv` 中的 Python 3.14（与终端对齐），并重启已打开的内置终端或交互窗口；
        2. 分别在终端和编辑器中运行 `check_python.py`，确认两边打印的 `sys.executable` 和 `sys.version_info` 一致；
        3. 语法正常通过后，再用 `find_spec("httpx")` 和 `version("httpx")` 核对依赖是否已在同一环境中同步。

??? question "习题 2：编写纯标准库的环境与遮蔽诊断函数"

    编写一个仅依赖标准库的函数 `diagnose_module(import_name: str, dist_name: str | None = None) -> dict[str, object]`，返回包含以下字段的诊断字典：

    - `executable`：当前解释器路径；
    - `python_version`：`major.minor.micro` 字符串；
    - `in_venv`：是否处于虚拟环境；
    - `origin`：`find_spec(import_name)` 返回的模块来源路径（未找到为 `None`）；
    - `shadowed_by_cwd`：当 `origin` 存在且位于当前工作目录 `Path.cwd()` 内（且不在 `.venv` 目录内）时为 `True`，否则为 `False`；
    - `dist_version`：对应的发行包版本字符串（未找到发行包元数据为 `None`）。

    测试它对标准库模块 `pathlib` 和一个不存在的模块名时的输出。

    ??? note "参考解答"

        ```python
        import sys
        from importlib.metadata import PackageNotFoundError, version
        from importlib.util import find_spec
        from pathlib import Path


        def diagnose_module(
            import_name: str,
            dist_name: str | None = None,
        ) -> dict[str, object]:
            spec = find_spec(import_name)
            origin = spec.origin if spec else None

            shadowed = False
            if origin and origin not in {"built-in", "frozen"}:
                origin_path = Path(origin).resolve()
                cwd = Path.cwd().resolve()
                venv_root = Path(sys.prefix).resolve()
                in_cwd = origin_path.is_relative_to(cwd)
                in_venv_dir = sys.prefix != sys.base_prefix and origin_path.is_relative_to(venv_root)
                shadowed = in_cwd and not in_venv_dir

            pkg_name = dist_name or import_name
            try:
                dist_ver: str | None = version(pkg_name)
            except PackageNotFoundError:
                dist_ver = None

            v = sys.version_info
            return {
                "executable": sys.executable,
                "python_version": f"{v.major}.{v.minor}.{v.micro}",
                "in_venv": sys.prefix != sys.base_prefix,
                "origin": origin,
                "shadowed_by_cwd": shadowed,
                "dist_version": dist_ver,
            }


        for name in ("pathlib", "nonexistent_demo_pkg"):
            info = diagnose_module(name)
            print(name, "-> origin found:", info["origin"] is not None,
                  "shadowed:", info["shadowed_by_cwd"],
                  "dist_version:", info["dist_version"])
        ```

        输出：

        ```text
        pathlib -> origin found: True shadowed: False dist_version: None
        nonexistent_demo_pkg -> origin found: False shadowed: False dist_version: None
        ```

        这里专门排除了项目目录内的 `.venv`，避免把安装在 `./.venv/lib/.../site-packages/` 里的正常第三方库误判为“被当前工作目录遮蔽”。

??? question "习题 3：排查多入口配置漂移与子进程环境逃逸"

    某团队的一个内部工具仓库出现如下配置与代码：

    - `pyproject.toml` 写着 `requires-python = ">=3.13"`；
    - 仓库根目录的 `.python-version` 写着 `3.14`；
    - CI 工作流里写着 `python-version: "3.12"`；
    - 项目脚本 `src/report_cli/runner.py` 内部通过 `subprocess.run(["python3", "-m", "report_cli.worker"], check=True)` 启动子任务。

    指出这套配置和代码里存在的两类隐患，并给出修改方案。

    ??? note "参考解答"

        1. **CI 版本低于 `requires-python` 下界，且与 `.python-version` 脱节**：
           - `pyproject.toml` 声明最低支持 Python 3.13，CI 却使用 3.12 运行，安装器在解析阶段就会因不满足 `requires-python` 而拒绝安装，或在绕过声明运行测试时因 3.13/3.14 新特性报错。
           - 修正：在 CI 中直接读取 `.python-version`（例如在 `uv` 或 `setup-python` 中指定 `python-version-file: ".python-version"`），或在测试矩阵中覆盖声明区间内的版本 `["3.13", "3.14"]`。
        2. **子进程硬编码 `"python3"` 导致虚拟环境逃逸**：
           - 当主脚本通过 `.venv/bin/python` 或定时任务未激活环境启动时，`PATH` 里的 `"python3"` 可能解析为系统全局 Python，导致子任务缺少虚拟环境中的依赖或使用了不同版本的解释器。
           - 修正：把命令列表首项改为 `sys.executable`，即 `subprocess.run([sys.executable, "-m", "report_cli.worker"], check=True)`。

## 参考资料

- [sys — System-specific parameters and functions](https://docs.python.org/3/library/sys.html)
- [venv — Creation of virtual environments](https://docs.python.org/3/library/venv.html)
- [importlib.metadata — Accessing package metadata](https://docs.python.org/3/library/importlib.metadata.html)
- [PEP 405 — Python Virtual Environments](https://peps.python.org/pep-0405/)
- [PEP 773 — A Python Install Manager for Windows](https://peps.python.org/pep-0773/)
- [Installing and managing Python — uv Documentation](https://docs.astral.sh/uv/guides/install-python/)
