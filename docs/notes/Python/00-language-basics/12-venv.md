# 虚拟环境与包管理

本文介绍 Python 虚拟环境的工作原理、跨平台创建与激活方式、不激活直接调用的方法、使用 `pip` 安装与复现依赖、编辑器与终端环境核对，以及“已安装却无法导入”的排查流程。示例基于 Python 3.14（标准命令适用于 Python 3.12+）。

不同项目经常依赖同一个第三方库的不同版本，而操作系统自带的 Python 又可能被系统工具依赖。虚拟环境为每个项目建立独立的解释器入口和包安装目录，让依赖互不干扰。前面的练习只使用标准库，如果想先学文件读写，也可以[直接阅读文件一节](14-files.md)。

## 虚拟环境的工作原理

通过标准库 `venv` 创建的虚拟环境并不是完整复制一份 Python，而是一个轻量目录（通常命名为 `.venv`），包含三个核心部分：

| 路径（macOS / Linux） | 路径（Windows） | 作用 |
| --- | --- | --- |
| `.venv/pyvenv.cfg` | `.venv\pyvenv.cfg` | 记录基础 Python 路径、版本与隔离配置 |
| `.venv/bin/` | `.venv\Scripts\` | 存放解释器链接或启动器、激活脚本及已安装包的命令行入口 |
| `.venv/lib/python3.x/site-packages/` | `.venv\Lib\site-packages\` | 存放本项目独立安装的第三方库 |

从 Python 3.13 起，`python -m venv .venv` 默认会在环境目录内自动生成 `.gitignore`（内容为 `*`），避免误把整个虚拟环境提交进 Git 仓库（不需要该文件时可传 `--without-scm-ignore-files`）。

在较新的 Debian、Ubuntu 和 macOS Homebrew 环境中，直接向系统全局环境运行 `pip install` 会触发 `error: externally-managed-environment`（PEP 668）。这是为了防止第三方包覆盖系统包管理器维护的依赖；为项目创建并激活虚拟环境后再安装即可正常使用。

## 创建、激活与退出虚拟环境

在项目根目录下打开终端，按操作系统选择对应命令。第一条仅在首次创建环境时执行，第二条在新开的终端窗口需要切换环境时执行：

=== "macOS / Linux"

    使用 bash 或 zsh 时执行：

    ```sh
    python3 -m venv .venv
    source .venv/bin/activate
    ```

=== "Windows PowerShell"

    ```powershell
    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    ```

=== "Windows 命令提示符"

    ```bat
    python -m venv .venv
    .venv\Scripts\activate.bat
    ```

激活成功后，终端提示符前通常会出现 `(.venv)` 标记。**激活的实质**只是修改当前终端会话的 `PATH` 环境变量（把 `.venv/bin` 或 `.venv\Scripts` 放到最前面）并设置 `VIRTUAL_ENV`，让输入的 `python` 与 `pip` 优先命中当前项目的环境。

如果 Windows PowerShell 因执行策略限制拒绝运行 `Activate.ps1`，无需修改系统策略，直接用绝对或相对路径执行 `.venv\Scripts\python.exe` 即可（见下文“不激活直接调用”）。

### 确认当前环境与退出

激活后，在同一个终端运行：

```sh
python -m pip --version
python -m pip list
```

第一条输出的路径应当指向本项目目录内的 `.venv`；第二条列出当前环境已安装的包（新建环境通常只有 `pip`）。

需要退出当前虚拟环境时，在已激活的终端中执行：

```sh
deactivate
```

`deactivate` 只会恢复当前终端的 `PATH`，不会删除 `.venv` 目录或已安装的包。若想彻底清理环境，直接删除整个 `.venv` 文件夹即可。

## 不激活直接调用虚拟环境

脚本最终运行在哪个环境里，取决于**启动它的那个解释器可执行文件**，而不是终端里是否执行过 `activate`。在 CI 流水线、定时任务或未激活环境的新终端中，可以直接通过路径调用项目环境里的 Python：

| 平台 | 运行项目脚本 | 安装或检查依赖 |
| --- | --- | --- |
| macOS / Linux | `.venv/bin/python app.py` | `.venv/bin/python -m pip check` |
| Windows PowerShell | `.\.venv\Scripts\python.exe app.py` | `.\.venv\Scripts\python.exe -m pip check` |

这种写法不依赖当前 shell 的激活状态，也适合在脚本和文档中精确指定执行环境。

## 使用 `pip` 管理依赖与复现环境

在已激活的虚拟环境中，建议始终写 `python -m pip ...` 而不是裸写 `pip ...`。这样能确保包一定装进当前 `python` 对应的环境，避免多版本共存时 `pip` 指向另一个解释器。

### 常用 `pip` 命令

| 命令 | 作用 |
| --- | --- |
| `python -m pip install requests` | 安装最新兼容版本（需要联网） |
| `python -m pip install "httpx>=0.27,<1.0"` | 按版本区间安装（注意用引号防止 shell 把 `<`/`>` 当重定向） |
| `python -m pip install -U pip` | 升级指定包（此处升级 `pip` 自身） |
| `python -m pip uninstall requests` | 卸载指定包 |
| `python -m pip list` | 列出已安装包及版本 |
| `python -m pip list --outdated` | 查看可更新的已安装包 |
| `python -m pip show requests` | 查看包的安装路径、版本与依赖关系 |
| `python -m pip check` | 校验已安装包声明的依赖版本是否冲突或缺失 |

### 导出清单与在空环境中复现

在独立的练习环境中安装所需依赖后，可以用 `freeze` 导出当前环境的精确版本清单：

```sh
python -m pip show requests
python -m pip freeze > requirements.txt
python -m pip check
```

注意 `>` 会覆盖同名文件，如果项目已有 `requirements.txt`，导出练习清单时换一个文件名（例如 `demo-requirements.txt`）。

在另一台机器或新建的空虚拟环境中，只需执行：

```sh
python -m pip install -r requirements.txt
```

关于 `requirements.txt` 与环境迁移，需要分清三件事：

1. **`pip freeze` 包含全部间接依赖**：它记录的是当前环境里所有已安装包的精确版本，适合锁死可复现环境；但维护项目时通常还需要记录你主动引入的顶层依赖（例如在 `pyproject.toml` 中声明）；
2. **清单不保存 Python 解释器与系统库**：迁移项目时要同时说明所需 Python 版本，并在目标机器上重新创建虚拟环境、重新安装依赖；
3. **不要直接复制或移动 `.venv` 目录**：虚拟环境内的启动脚本与 `pyvenv.cfg` 可能包含创建时的绝对路径，跨目录或跨机器搬运极易失效。团队协作时提交源码、依赖声明和锁文件，忽略 `.venv/`。
4. **`pip check` 不能替代运行测试**：它只核对元数据中声明的依赖版本是否相容，无法保证代码里导入的每个模块都已安装，也无法验证程序行为正确。

当项目进入规范化开发阶段，推荐使用 `pyproject.toml` 声明项目元数据与依赖，并结合 `uv` 统一管理 Python 版本、虚拟环境与锁文件（详见[pyproject.toml 与 uv](../03-engineering/02-pyproject-and-uv.md) 与[确认 Python 版本和环境](../03-engineering/python-version.md)）。

## 核对终端与编辑器是否共用同一环境

新手最常见的环境困惑是“终端里能跑，编辑器里点运行就报错”。把下面代码保存为 `where_am_i.py`，在激活后的终端里运行一次，再用编辑器的运行按钮执行一次，比对两边的输出：

```python
import sys

print("实现:", sys.implementation.name)
print("版本:", sys.version.split()[0])
print("解释器:", sys.executable)
print("当前环境 prefix:", sys.prefix)
print("基础环境 base_prefix:", sys.base_prefix)
print("处于虚拟环境:", sys.prefix != sys.base_prefix)
```

| 输出字段 | 判断方法 |
| --- | --- |
| `sys.implementation.name` 与版本 | 常见为 `cpython` 与 `3.14.x`，确认创建环境时选用的主次版本 |
| `sys.executable` | 实际执行当前脚本的解释器绝对路径 |
| `sys.prefix` | 当前生效环境所在的根目录 |
| `sys.base_prefix` | 创建该虚拟环境所依赖的基础 Python 目录 |
| `sys.prefix != sys.base_prefix` | 在 `venv` 虚拟环境中应为 `True` |

如果终端与编辑器输出的 `sys.executable` 不同，在编辑器（如 VS Code 的“Python: Select Interpreter”或 PyCharm 的 Project Interpreter）中手动指向当前项目的 `.venv/bin/python`（Windows 为 `.venv\Scripts\python.exe`）。在终端中执行 `activate` 不会自动改变已经打开的编辑器进程所使用的解释器。

## 排查“已安装却无法导入”

执行了安装命令后运行代码仍然遇到 `ModuleNotFoundError`，按以下顺序逐项排查：

1. **比对安装环境与运行环境**：对比 `python -m pip --version` 括号里的路径与脚本打印的 `sys.executable` 是否指向同一个 `.venv`；
2. **核对发行包名与导入名**：例如安装了 `PyYAML` 应 `import yaml`，安装了 `Pillow` 应 `import PIL`（见[包与第三方库](11-packages.md)）；
3. **排除本地同名文件遮挡**：检查项目目录里是否有名为 `requests.py`、`yaml.py` 或同名的子目录挡住了已安装的第三方库；
4. **确认是否重启了交互会话**：若在运行中的 REPL 或编辑器终端里新装了包，部分缓存状态可能需要重新启动内核或进程。

下面这段简短的诊断代码可以一次性确认当前解释器和指定导入名的真实解析位置：

```python
from importlib.util import find_spec
import sys

target = "json"  # 排查第三方库时改为实际导入名，例如 "requests"
spec = find_spec(target)
print("解释器:", sys.executable)
print("解析位置:", spec.origin if spec else "未找到")
```

如果“解析位置”显示 `未找到`，说明当前 `sys.executable` 对应的环境中确实没有该导入名；如果路径指向了项目源码目录里的某个 `.py` 文件，则说明发生了本地同名遮挡。

## 习题

??? question "习题 1：排查终端成功但编辑器报 `ModuleNotFoundError`"

    你在终端激活 `.venv` 后安装了 `requests`，终端运行脚本正常；但在编辑器点击运行却报 `ModuleNotFoundError: No module named 'requests'`。请编写一段不超过 10 行的检查脚本，分别在终端和编辑器运行后，如何通过输出区分“解释器不一致”“包未安装”和“本地同名文件遮挡”三种情况？

    ??? note "参考解答"

        ```python
        from importlib.util import find_spec
        import sys

        spec = find_spec("requests")
        print("executable:", sys.executable)
        print("origin:", spec.origin if spec else "未找到")
        ```

        判读方式：

        1. **解释器不一致**：两端打印的 `sys.executable` 路径不同（例如编辑器指向系统 Python 而非项目的 `.venv`），在编辑器中选择项目的 `.venv` 解释器即可；
        2. **包未安装**：两端 `sys.executable` 一致，但 `origin` 显示 `未找到`，说明该环境下没有 `requests` 导入名（检查是否拼错导入名，或用同一解释器执行 `-m pip install`）；
        3. **同名文件遮挡**：`origin` 指向了项目目录下的 `requests.py` 或 `requests/` 文件夹，重命名本地文件后重新运行。

??? question "习题 2：判断环境迁移做法的正误"

    同事把整个项目文件夹（连同里面的 `.venv/`）压缩发给你，让你解压到自己电脑的另一个路径下直接运行。这种做法会遇到什么问题？更可靠的交付与复现步骤是什么？

    ??? note "参考解答"

        **问题**：

        - `.venv/pyvenv.cfg` 和 `.venv/bin/`（或 `Scripts/`）里的启动脚本包含原机器的绝对路径，换路径或换电脑后往往无法启动或指向不存在的基础 Python；
        - 不同操作系统（macOS / Linux / Windows）及 CPU 架构的二进制扩展包互不兼容，直接拷贝的包无法运行。

        **可靠做法**：

        1. 只交付项目源码、Python 版本说明和依赖清单（如 `requirements.txt` 或 `pyproject.toml` + 锁文件），不打包 `.venv/`；
        2. 在新机器上先安装兼容版本的 Python，在项目目录新建虚拟环境（`python3 -m venv .venv`）；
        3. 使用新环境的 `pip` 安装依赖（`.venv/bin/python -m pip install -r requirements.txt`），随后运行 `.venv/bin/python -m pip check` 和项目测试验证。

??? question "习题 3：在不激活终端的情况下完成环境校验"

    假设你在 macOS / Linux 的项目根目录里已经建好 `.venv`，现在要写进一条自动化脚本，要求**不调用 `source .venv/bin/activate`**，依次完成：

    1. 确认当前使用的是 `.venv` 内的 `pip`；
    2. 检查已安装依赖是否存在声明冲突；
    3. 用该虚拟环境运行项目根目录的 `app.py`。

    写出对应命令，并说明为什么第 2 步通过仍不能省略第 3 步或测试。

    ??? note "参考解答"

        ```sh
        .venv/bin/python -m pip --version
        .venv/bin/python -m pip check
        .venv/bin/python app.py
        ```

        （Windows PowerShell 对应将 `.venv/bin/python` 换为 `.\.venv\Scripts\python.exe`。）

        `pip check` 只核对“已经安装的包”各自声明的依赖范围是否满足，它不知道 `app.py` 实际 `import` 了哪些库，也不检查运行期逻辑；因此必须实际运行程序或测试套件来验证。

## 参考资料

- [Python 标准库文档：venv — Creation of virtual environments](https://docs.python.org/3/library/venv.html)
- [Python 官方指南：Installing Python Modules](https://docs.python.org/3/installing/index.html)
- [PyPA pip 文档：User Guide](https://pip.pypa.io/en/stable/user_guide/)
- [PEP 405 – Python Virtual Environments](https://peps.python.org/pep-0405/)
- [PEP 668 – Marking Python base environments as “externally managed”](https://peps.python.org/pep-0668/)
