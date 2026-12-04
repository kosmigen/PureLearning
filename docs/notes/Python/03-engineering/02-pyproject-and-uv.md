# 依赖管理与环境复现：pyproject.toml 与 uv

在很长一段时期内，Python 项目的依赖与环境管理以“碎片化”闻名：用 `pyenv` 切换解释器版本，用 `python -m venv` 创建虚拟环境，用 `pip` 安装包，用 `pip-tools` 生成锁文件，用 `pipx` 跑命令行工具，元数据则散落在 `setup.py`、`setup.cfg`、`requirements.txt`、`requirements-dev.txt` 等七八个文件里。

如今，随着 **PEP 518 / 621 / 723 / 735** 系列标准的全面落地以及 Rust 编写的现代工具 **`uv`** 的普及，Python 终于拥有了**统一声明式标准（`pyproject.toml`）+ 单二进制极速工作流（`uv` + `uv.lock`）**。本节将系统拆解这套现代依赖管理与环境复现体系。

---

## `pyproject.toml` 标准规范体系：项目的单一事实来源

`pyproject.toml` 采用静态、无副作用的 TOML 语法（Python 3.11+ 标准库已内置 `tomllib` 解析器），彻底取代了需要执行任意 Python 代码的旧式 `setup.py`。一个规范的现代 `pyproject.toml` 由三大官方 PEP 标准块与工具配置区组成：

```toml
# 1. PEP 518 / 517：声明构建后端与构建期隔离依赖
[build-system]
requires = ["hatchling>=1.26"]
build-backend = "hatchling.build"

# 2. PEP 621：项目核心元数据与运行时依赖（会写入发布的 Wheel METADATA）
[project]
name = "acme-analytics"
version = "0.3.0"
description = "Production data processing toolkit"
readme = "README.md"
license = "MIT"
requires-python = ">=3.12"
dependencies = [
    "httpx>=0.28,<1.0",
    "pydantic>=2.10,<3.0",
    "tzdata>=2024.2 ; sys_platform == 'win32'",
]

[project.scripts]
acme = "acme_analytics.cli:main"

# 给“下游终端用户”按需安装的可选功能特性（Extras）
[project.optional-dependencies]
postgres = ["psycopg[binary]>=3.2,<4.0"]
excel = ["openpyxl>=3.1,<4.0"]

# 3. PEP 735：仅限本仓库内部使用的开发/测试/文档依赖组（绝不暴露给 PyPI 终端用户！）
[dependency-groups]
test = [
    "pytest>=8.3",
    "pytest-cov>=6.0",
]
lint = [
    "ruff>=0.9",
    "mypy>=1.14",
]
docs = [
    "mkdocs-material>=9.6",
]
dev = [
    { include-group = "test" },
    { include-group = "lint" },
]

# 4. 各类工程工具的统一配置区
[tool.ruff]
line-length = 100
target-version = "py312"
```

### 核心区块深度解析

1. **PEP 518 `[build-system]`（构建隔离）**：
   - `requires` 指定打包时构建环境需要预先安装的构建后端（如 `hatchling`、`uv_build`、`setuptools`、`maturin`）。
   - `build-backend` 指定遵循 PEP 517 接口的后端入口模块。
   - 借助该声明，构建工具会在一个**全新隔离的临时构建环境**中构建你的包，彻底消除“我机器全局装了旧版 setuptools 导致打包失败”的鸡生蛋问题。
2. **PEP 621 `[project]`（核心元数据）**：
   - `name`、`version`、`requires-python`、`dependencies` 等全部标准化，不再绑定特定构建工具（切换 `setuptools` 到 `hatchling` 时 `[project]` 区块一字不改）。
   - `requires-python = ">=3.12"` 既是给人的说明，更是**给解析器（`uv` / `pip`）的硬约束**——当某用户试图在 Python 3.10 下安装时，安装器会直接拒绝或回退到兼容旧版本，而不是强行安装后再报语法错误。
3. **关键辨析：`[project.optional-dependencies]` vs PEP 735 `[dependency-groups]`**：

过去没有 PEP 735 时，大家被迫把 `pytest`、`ruff`、`mypy` 塞进 `[project.optional-dependencies]` 的 `dev = [...]` 里。这种折中方案存在明显缺陷：它会把仓库私有的开发工具链暴露到公开的 PyPI 元数据里，且不支持在纯应用（无 `[project]` 打包需求）场景下独立使用。**PEP 735（`[dependency-groups]`）**正式终结了这一混用：

| 对比维度 | `[project.dependencies]` | `[project.optional-dependencies]`（Extras） | PEP 735 `[dependency-groups]` |
| :--- | :--- | :--- | :--- |
| **目标受众** | 所有运行本包的用户 | 需要启用特定可选能力的**下游终端用户** | **仅限本仓库开发者与 CI**（测试、静态检查、文档） |
| **写入发布 Wheel METADATA** | 是 | **是**（会出现在 PyPI 页面与 Wheel 中） | **否**（严格仅存在于源码仓库） |
| **用户安装方式** | `uv add acme-analytics` | `uv add "acme-analytics[postgres]"` | 下游无法通过 `pkg[dev]` 安装；仓库内用 `uv sync --group test` |
| **组合复用能力** | 无 | 需自引用 `acme-analytics[a,b]` | 原生支持 `{ include-group = "test" }` 洁净组合 |
| **适用示例** | `httpx`、`pydantic` | `postgres` 驱动、`excel` 导出、`s3` 存储 | `pytest`、`ruff`、`mypy`、`mkdocs-material` |

!!! tip "一句话选型口诀"
    **“用户装完我的包后，为了开启某个业务功能而额外勾选的依赖，放 `[project.optional-dependencies]`；只为了开发、测试、检查和构建本仓库的工具，一律放 PEP 735 `[dependency-groups]`。”**

---

## 版本约束语法（PEP 440）、环境标记与依赖策略

### PEP 440 版本运算符精确含义

Python 生态的依赖版本号与比较运算符由 **PEP 440** 严格定义（兼容常见 SemVer `MAJOR.MINOR.PATCH` 语义）：

| 运算符 | 示例 | 精确等价语义 | 典型场景 |
| :--- | :--- | :--- | :--- |
| `>=` / `<` | `httpx>=0.28,<1.0` | 允许 `0.28.0` 及以上，但在主版本 `1.0.0` 之前截断 | **最清晰直观的范围约束**，开源库首选 |
| `~=`（兼容发布） | `~=2.3.1` | 等价于 `>=2.3.1, ==2.3.*`（允许修订号 `2.3.2`、`2.3.9`，拦截 `2.4.0`） | 锁定次版本，仅接受 Bugfix 补丁升级 |
| `~=`（两位写法） | `~=2.3` | 等价于 `>=2.3, ==2.*`（允许 `2.4.0`、`2.9.5`，拦截 `3.0.0`） | 锁定主版本，接受所有向后兼容的次版本更新 |
| `==` | `pydantic==2.10.6` | 精确匹配单一版本（或配合通配符 `==2.10.*`） | 仅用于锁文件或极少数临时应急固定，**避免滥用于开源库** |
| `!=` | `>=2.0,!=2.4.1` | 跳过某个已知存在严重缺陷的特定版本 | 精准避坑某次上游坏版本发布 |

!!! note "关于预发布版本（Pre-releases）"
    按照 PEP 440，像 `2.0.0a1`（Alpha）、`2.0.0b2`（Beta）、`2.0.0rc1`（Release Candidate）这样的预发布版本**默认不会被普通约束（如 `>=1.9`）选中**，除非你在约束中显式包含预发布号，或在安装器显式开启预发布选项。

### PEP 508 环境标记（Environment Markers）

当某个依赖只在特定操作系统、CPU 架构或 Python 版本下需要安装时，绝不能写两份分开的依赖清单，而应使用 **PEP 508 环境标记**（以分号 `;` 分隔）：

```toml
dependencies = [
    # Windows 系统缺乏 IANA 系统时区库，Python 标准库 zoneinfo 需要 tzdata 兜底
    "tzdata>=2024.2 ; sys_platform == 'win32'",
    # uvloop 仅支持 POSIX（Linux / macOS），Windows 上跳过安装
    "uvloop>=0.21 ; sys_platform != 'win32'",
    # 仅在旧版 Python 补齐新标准库类型特性
    "typing-extensions>=4.12 ; python_version < '3.13'",
    # 仅 Windows 控制台转义色彩支持
    "colorama>=0.4.6 ; os_name == 'nt'",
]
```

下面这段仅依赖标准库的脚本，演示了 `~=` 兼容发布运算符的精确边界判定，以及如何查看当前运行环境的常见 PEP 508 标记值：

```python
import os
import platform
import sys


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(part) for part in v.split("."))


def matches_compatible_release(candidate: str, spec: str) -> bool:
    """实现 PEP 440 兼容发布运算符 ~= 的核心判定逻辑。"""
    if not spec.startswith("~="):
        raise ValueError("spec must start with ~=")
    min_ver = parse_version(spec.removeprefix("~="))
    if len(min_ver) < 2:
        raise ValueError("~= requires at least major.minor (e.g. ~=2.3)")

    cand = parse_version(candidate)
    # 补齐长度以进行元组词典序比较
    pad_len = max(len(cand), len(min_ver))
    cand_pad = cand + (0,) * (pad_len - len(cand))
    min_pad = min_ver + (0,) * (pad_len - len(min_ver))

    # 上界：去掉最后一位，并将倒数第二位加 1（例如 2.3.1 -> (2, 4)；2.3 -> (3,)）
    prefix = min_ver[:-1]
    upper_bound = (*prefix[:-1], prefix[-1] + 1)
    upper_pad = upper_bound + (0,) * (pad_len - len(upper_bound))

    return min_pad <= cand_pad < upper_pad


# 1. ~=2.3.1 等价于 >=2.3.1, ==2.3.*
assert matches_compatible_release("2.3.1", "~=2.3.1") is True
assert matches_compatible_release("2.3.9", "~=2.3.1") is True
assert matches_compatible_release("2.3.0", "~=2.3.1") is False
assert matches_compatible_release("2.4.0", "~=2.3.1") is False

# 2. ~=2.3 等价于 >=2.3, ==2.*
assert matches_compatible_release("2.3.0", "~=2.3") is True
assert matches_compatible_release("2.9.5", "~=2.3") is True
assert matches_compatible_release("3.0.0", "~=2.3") is False

# 3. 检查当前解释器常用的 PEP 508 环境标记变量
current_markers = {
    "sys_platform": sys.platform,
    "os_name": os.name,
    "python_version": ".".join(platform.python_version_tuple()[:2]),
    "platform_machine": platform.machine(),
}
assert current_markers["sys_platform"] in {"linux", "darwin", "win32"} or len(current_markers["sys_platform"]) > 0
```

### 开源库（Library）vs 最终应用（Application）依赖策略对比

写 `pyproject.toml` 时，最容易犯的架构错误是**混淆库与应用的依赖锁定职责**：

| 维度 | 开源库 / 内部共享基础库（Library） | 最终部署应用（Web 服务 / CLI / 数据任务） |
| :--- | :--- | :--- |
| **`pyproject.toml` 约束风格** | **合理宽松**：指定经过验证的最低版本（`>=`）；仅在明确存在主版本不兼容风险时加保守上限（如 `<3.0`）；**严禁全量写死 `==`** | 声明直接依赖的意图范围（如 `fastapi>=0.115`），日常用 `uv add` 维护 |
| **为什么要这样选？** | 库会被下游应用与其他几十个库共同装进同一个环境。过窄的上限或 `==` 会制造人为版本冲突（Dependency Hell） | 应用位于依赖图顶端，不会被别的服务作为上游导入，首要诉求是**开发/CI/线上字节级复现** |
| **锁文件 `uv.lock`** | **绝不打入发布的 Wheel**；但在自身 Git 仓库中提交 `uv.lock` 可确保本库 CI 环境稳定 | **必须提交进 Git**，CI 与生产容器一律使用 `uv sync --frozen` 严格按锁文件安装 |
| **依赖升级节奏** | CI 矩阵定期测试“最低声明版本（`--resolution=lowest-direct`）”与“最新版本”，验证兼容性区间真实有效 | 定期执行 `uv lock --upgrade`（或按包升级 `uv lock --upgrade-package httpx`）并过全套回归测试后提交 |

---

## `uv` 现代一站式项目工作流全解

`uv` 是 Astral（Ruff 背后的团队）用 Rust 开发的统一 Python 包与项目管理工具。它之所以迅速成为现代 Python 工程的事实标准，不仅因为比传统工具快 10–100 倍，更因为它把过去分散在 6 个独立工具里的能力收敛进了**同一套命令心智模型**：

```mermaid
flowchart TB
    UV["uv（单一 Rust 二进制工具链）"]
    UV --> A["Python 版本管理\n替代 pyenv\nuv python install / pin"]
    UV --> B["虚拟环境与依赖安装\n替代 venv + pip\nuv venv / uv sync"]
    UV --> C["跨平台锁文件求解\n替代 pip-tools / Poetry\nuv lock + uv.lock"]
    UV --> D["隔离 CLI 工具运行\n替代 pipx\nuvx / uv tool run"]
    UV --> E["项目脚手架与打包\n替代 build / twine\nuv init / uv build / uv publish"]
```

### `uv` 核心命令全景速查表

| 场景 | 现代 `uv` 命令 | 底层行为与工程要点 |
| :--- | :--- | :--- |
| **安装并固定 Python 版本** | `uv python install 3.13`<br>`uv python pin 3.13` | 自动下载独立编译的 Python 运行时，并在项目根目录写入 `.python-version` |
| **初始化新项目** | `uv init --package my-app`<br>`uv init --lib my-lib` | 生成 `src/` 布局、`pyproject.toml`、`README.md` 与 `.python-version` |
| **添加运行期依赖** | `uv add httpx pydantic` | 更新 `pyproject.toml` -> 求解更新 `uv.lock` -> 同步安装到 `.venv/`，一步到位 |
| **添加可选/开发依赖** | `uv add --optional postgres psycopg`<br>`uv add --group dev pytest ruff` | 精准写入 `[project.optional-dependencies]` 或 PEP 735 `[dependency-groups]` |
| **移除依赖** | `uv remove httpx` | 同时清理不再被其他包引用的孤立传递依赖，保持环境洁净 |
| **生成/更新锁文件** | `uv lock`<br>`uv lock --upgrade-package httpx` | 仅重新解析更新 `uv.lock`，不改动虚拟环境；可精准单包安全升级 |
| **同步虚拟环境** | `uv sync`（本地开发）<br>`uv sync --frozen --no-dev`（生产构建） | `--frozen` 禁止改动 `uv.lock`；`--locked` 还会校验 `pyproject.toml` 与锁文件是否一致（CI 推荐） |
| **在项目环境中执行命令** | `uv run pytest`<br>`uv run python -m acme_analytics` | 无需手动 `source .venv/bin/activate`！自动确认环境与锁文件同步后执行命令 |
| **临时运行隔离 CLI 工具** | `uvx ruff check .`<br>`uvx --from httpie http GET ...` | `uvx` 是 `uv tool run` 的别名：在独立缓存环境中即拉即用，绝不污染当前项目依赖 |

### 团队协作标准实战工作流

1. **新成员克隆仓库后首次启动**（无需提前折腾系统 Python 或手动建 venv）：
   ```sh
   git clone https://github.com/org/acme-analytics.git
   cd acme-analytics
   uv sync                  # 自动下载匹配的 Python、创建 .venv、严格按 uv.lock 安装全部依赖
   uv run pytest            # 直接在隔离环境中运行测试
   ```
2. **日常新增功能与开发依赖**：
   ```sh
   uv add "httpx>=0.28,<1.0"
   uv add --group test pytest-asyncio
   git add pyproject.toml uv.lock
   ```
3. **CI 门禁与 Docker 生产镜像构建**：
   ```sh
   # CI 中校验锁文件没有过期，再按锁文件还原完整测试环境
   uv sync --locked

   # 生产容器中跳过 dev 依赖组，且禁止修改锁文件
   uv sync --frozen --no-dev
   ```

!!! warning "不要把 `.venv/` 提交进 Git，也不要混用 `pip install` 破坏 `uv.lock`"
    在 `uv` 管理的项目中，若有人随手运行 `.venv/bin/pip install requests`，会导致 `requests` 偷偷装进了本地 `.venv` 但没写进 `pyproject.toml` 和 `uv.lock`，等到提交代码到 CI 时立刻报 `ModuleNotFoundError`。请始终用 `uv add` 变更依赖，把 `uv.lock` 视为环境的唯一镜像依据。

---

## `uv.lock` 跨平台通用锁文件机理：告别 `pip freeze` 陷阱

很多团队在迁移前习惯用 `pip freeze > requirements.txt` 来“锁定”依赖。在单人单机上它看似有效，但一旦进入**跨操作系统团队协作（macOS 开发 + Linux Docker 部署 + Windows 同事）**，就会暴露出三大致命硬伤：

### 为什么 `pip freeze > requirements.txt` 无法跨平台复现？

1. **只记录了当前操作系统的单边快照**：你在 macOS 上运行 `pip freeze`，生成的 `requirements.txt` 里**不会包含**只在 Windows 上才需要的 `tzdata`、`colorama` 或 `pywin32`；反过来，Windows 同事跑一次 `pip freeze` 覆盖提交，就会把 `pywin32==308` 塞进文件，直接让 Linux CI 构建当场报错！
2. **直接依赖与传递依赖混成一锅粥**：项目明明只显式引入了 `fastapi` 和 `httpx` 两个库，`pip freeze` 却倒出 60 行扁平列表。半年后你想删掉某个不再用的库，根本分不清剩下的 58 行里哪些是它的传递依赖、哪些是业务直接依赖，最终演变成没人敢动的“依赖化石”。
3. **默认缺失密码学完整性校验**：普通 `pip freeze` 输出不包含文件 SHA-256 哈希，无法防范镜像源被篡改或中间人替换恶意 Wheel 包的供应链风险。

### `uv.lock` 如何通过“通用跨平台求解（Universal Resolution）”根治问题？

`uv.lock` 采用了一种与 `pip freeze` 本质不同的**跨平台统一解析模型**：

- **全平台并行求解**：在 macOS 上执行 `uv lock` 时，`uv` 并不只看 macOS，而是针对 `requires-python` 所涵盖的所有 Python 版本与全部主流操作系统/CPU 架构（Linux x86_64/aarch64、macOS arm64、Windows amd64）一次性求出统一兼容的版本图，并在条件依赖边上完整保留 PEP 508 环境标记（例如 `marker = "sys_platform == 'win32'"`）。
- **精确分发包清单与 SHA-256 哈希防篡改**：`uv.lock` 中每个包条目都会列出对应各平台 Wheel 与 sdist 源码包的下载地址、文件大小及 **SHA-256 校验和**。执行 `uv sync --frozen` 时，`uv` 会校验下载产物的哈希值，任何字节篡改都会直接阻断安装。
- **清晰的依赖层次图**：锁文件完整记录了每个包由谁引入（`dependencies` / `optional-dependencies` / `dev-dependencies`），配合 `uv tree` 可以秒级排查“到底是谁把某个旧版本库拉进来的”。

```toml
# uv.lock 片段示意（自动生成，严禁手工编辑，应直接提交进 Git）
version = 1
requires-python = ">=3.12"

[[package]]
name = "httpx"
version = "0.28.1"
source = { registry = "https://pypi.org/simple" }
dependencies = [
    { name = "anyio" },
    { name = "certifi" },
    { name = "httpcore" },
    { name = "idna" },
]
sdist = { url = "https://.../httpx-0.28.1.tar.gz", hash = "sha256:...", size = 141406 }
wheels = [
    { url = "https://.../httpx-0.28.1-py3-none-any.whl", hash = "sha256:...", size = 73510 },
]
```

!!! tip "控制多平台求解范围（可选）"
    如果你的项目依赖某些只在 Linux 与 macOS 提供预编译 Wheel 的底层计算库（如特定 CUDA 包），不想让通用解析器去为 Windows 找兼容版本，可以在 `pyproject.toml` 中通过 `[tool.uv]` 显式声明目标平台范围：
    ```toml
    [tool.uv]
    environments = [
        "sys_platform == 'linux'",
        "sys_platform == 'darwin'",
    ]
    ```

---

## PEP 723 单文件内联脚本元数据（Inline Script Metadata）

工程日常中经常会遇到一个尴尬的“中间地带”：你只需要写一个 60 行的单文件运维脚本或数据清洗工具（比如 `check_certs.py`），它要用到第三方库 `httpx` 和 `rich`，但为了这么一个小脚本专门建一个完整目录、配 `pyproject.toml` 和 `.venv` 又太重；如果直接装到全局 Python 里，换台机器或发给同事又立刻缺包报错。

**PEP 723（Inline script metadata）** 彻底解决了单文件脚本的依赖自包含问题！只需在 `.py` 文件顶部加入一段标准注释格式的 TOML 元数据块：

```python
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "httpx>=0.28,<1.0",
#   "rich>=13.9",
# ]
# ///

import httpx
from rich import print

resp = httpx.get("https://httpbin.org/json", timeout=5.0)
print(resp.json())
```

### 配合 `uv run` 实现零配置运行

拿到上面这个单文件脚本后，**不需要手动创建虚拟环境，也不需要执行 `pip install`**，只需一行命令：

```sh
uv run check_certs.py
```

`uv` 会自动解析文件顶部的 `# /// script` 元数据块，按需获取兼容版本的 Python，在全局缓存目录中构建一个仅供该脚本使用的隔离虚拟环境（后续再次执行毫秒级命中缓存），并在其中运行脚本。

更实用的是，`uv` 还提供了全套单文件脚本管理子命令：

- `uv init --script check_certs.py`：生成带 PEP 723 骨架的单文件脚本；
- `uv add --script check_certs.py httpx rich`：自动往脚本顶部的 `# /// script` 块里写入并规范化依赖；
- `uv lock --script check_certs.py`：甚至能为单文件脚本生成伴随锁文件 `check_certs.py.lock`，实现单脚本的完全确定性复现！

### PEP 723 语法规范与标准库解析实战

PEP 723 的语法规则非常严谨：
- 起始行必须是精确的 `# /// script`（大小写敏感），结束行必须是 `# ///`；
- 中间每一行必须以 `# `（井号加一个空格）或单独的 `#`（表示空行）开头；
- 剥离前缀 `# ` 后的内容必须是合法的 TOML 文档，且同一文件中不能出现多个同类型的 `script` 块。

下面这段代码直接复用了 PEP 723 官方规范中的参考正则表达式，配合标准库 `tomllib` 解析任意单文件脚本的内联元数据：

```python
import re
import tomllib

PEP723_REGEX = re.compile(
    r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$"
)


def read_inline_script_metadata(script_source: str) -> dict[str, object] | None:
    """按 PEP 723 规范提取并解析 Python 单文件内联脚本元数据。"""
    matches = [
        m for m in PEP723_REGEX.finditer(script_source) if m.group("type") == "script"
    ]
    if len(matches) > 1:
        raise ValueError("Multiple '# /// script' metadata blocks found")
    if not matches:
        return None

    raw_lines = matches[0].group("content").splitlines(keepends=True)
    # 剥离每行开头的 "# " 或 "#"（空注释行）
    toml_text = "".join(
        line[2:] if line.startswith("# ") else line[1:] for line in raw_lines
    )
    return tomllib.loads(toml_text)


sample_script = """#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "httpx>=0.28,<1.0",
#   "rich>=13.9",
# ]
# ///

print("hello standalone script")
"""

meta = read_inline_script_metadata(sample_script)
assert meta is not None
assert meta["requires-python"] == ">=3.12"
assert meta["dependencies"] == ["httpx>=0.28,<1.0", "rich>=13.9"]
```

---

## 练习与实战

### 练习 1：解析 PEP 735 `[dependency-groups]` 的嵌套引用关系

PEP 735 允许一个依赖组通过 `{ include-group = "<other>" }` 引用另一个组，从而避免在 `dev`、`ci`、`all` 之间重复拷贝依赖清单（且标准明确禁止循环引用）。

请你编写函数 `resolve_dependency_group(toml_text: str, group_name: str) -> list[str]`：
1. 使用标准库 `tomllib` 读取 `[dependency-groups]`；
2. 递归展开 `{ include-group = "..." }`，按出现顺序去重返回最终的依赖字符串列表；
3. 如果存在缺失的组名或循环引用（如 `a` 引用 `b`，`b` 又引用 `a`），抛出清晰的 `ValueError`。

??? success "点击查看答案与解析"
    通过维护 `visiting: set[str]`（当前递归调用栈集合）检测环，并用 `seen: set[str]` 保持顺序去重，即可完整实现 PEP 735 组展开逻辑：

    ```python
    import tomllib


    def resolve_dependency_group(toml_text: str, group_name: str) -> list[str]:
        data = tomllib.loads(toml_text)
        groups: dict[str, list[object]] = data.get("dependency-groups", {})
        if group_name not in groups:
            raise ValueError(f"Unknown dependency group: {group_name!r}")

        resolved: list[str] = []
        seen: set[str] = set()

        def visit(name: str, stack: set[str]) -> None:
            if name in stack:
                raise ValueError(f"Cyclic include-group detected at: {name!r}")
            if name not in groups:
                raise ValueError(f"Referenced group does not exist: {name!r}")

            stack.add(name)
            try:
                for item in groups[name]:
                    if isinstance(item, str):
                        if item not in seen:
                            seen.add(item)
                            resolved.append(item)
                    elif isinstance(item, dict) and "include-group" in item:
                        visit(str(item["include-group"]), stack)
                    else:
                        raise ValueError(f"Unsupported dependency-group entry: {item!r}")
            finally:
                stack.remove(name)

        visit(group_name, set())
        return resolved


    good_toml = """
    [dependency-groups]
    test = ["pytest>=8.3", "pytest-cov>=6.0"]
    lint = ["ruff>=0.9", "mypy>=1.14"]
    dev = [
        { include-group = "test" },
        { include-group = "lint" },
        "ipython>=8.30",
    ]
    """
    assert resolve_dependency_group(good_toml, "dev") == [
        "pytest>=8.3",
        "pytest-cov>=6.0",
        "ruff>=0.9",
        "mypy>=1.14",
        "ipython>=8.30",
    ]

    cyclic_toml = """
    [dependency-groups]
    a = [{ include-group = "b" }]
    b = [{ include-group = "a" }]
    """
    try:
        resolve_dependency_group(cyclic_toml, "a")
    except ValueError as exc:
        assert "Cyclic" in str(exc)
    else:
        raise AssertionError("Expected ValueError for cyclic include-group")
    ```

### 练习 2：审阅并重构一份反模式 `pyproject.toml`

一位同事提交了下面这份准备发布到 PyPI 的开源库 `pyproject.toml`，其中暗藏至少 4 处典型依赖与配置问题。请逐一指出问题原因，并给出符合 PEP 621 / PEP 735 的现代规范重构版。

```toml
[project]
name = "fast-csv-tools"
version = "0.1.0"
dependencies = [
    "pydantic==2.10.3",
    "tzdata>=2024.2",
    "pytest>=8.3",
]

[project.optional-dependencies]
dev = ["ruff>=0.9", "mypy>=1.14"]
```

??? success "点击查看答案与解析"
    原配置存在 5 处明显工程缺陷：

    1. **缺少 `[build-system]` 声明**：未显式固定构建后端与版本，不同环境可能回退到旧版默认构建器导致打包差异。
    2. **缺少 `requires-python`**：下游在过旧的 Python 版本上安装时无法提前获得清晰报错，解析器也无法正确求跨版本解。
    3. **开源库对 `pydantic==2.10.3` 过度锁死**：极易与用户项目中其他库产生版本冲突，应放宽为主版本兼容范围 `pydantic>=2.10,<3.0`。
    4. **把测试框架 `pytest` 塞进了核心运行依赖，且把 `ruff`/`mypy` 放进了给终端用户用的 `optional-dependencies`**：所有下游用户安装本库时都会被迫装上 `pytest`；开发检查工具应统一迁入 PEP 735 `[dependency-groups]`。
    5. **`tzdata` 未附加 Windows 环境标记**：Linux 与 macOS 系统自带时区数据库，应加上 `; sys_platform == 'win32'` 避免非 Windows 平台多余安装。

    重构后的规范 `pyproject.toml`：

    ```toml
    [build-system]
    requires = ["hatchling>=1.26"]
    build-backend = "hatchling.build"

    [project]
    name = "fast-csv-tools"
    version = "0.1.0"
    requires-python = ">=3.12"
    dependencies = [
        "pydantic>=2.10,<3.0",
        "tzdata>=2024.2 ; sys_platform == 'win32'",
    ]

    [dependency-groups]
    test = ["pytest>=8.3"]
    lint = ["ruff>=0.9", "mypy>=1.14"]
    dev = [
        { include-group = "test" },
        { include-group = "lint" },
    ]
    ```

### 练习 3：构建 PEP 723 内联元数据生成器与校验器

编写一个纯标准库函数 `build_pep723_header(requires_python: str, dependencies: list[str]) -> str`，要求：
1. 生成严格符合 PEP 723 规范的 `# /// script` 注释块；
2. 对生成的头部进行回环校验（使用前文的解析逻辑或 `tomllib` 解析回来），确保提取出的 `requires-python` 和 `dependencies` 与输入完全一致；
3. 验证当依赖名包含环境标记（如 `"tzdata>=2024.2 ; sys_platform == 'win32'"`）时引号转义正确、不会破坏 TOML 语法。

??? success "点击查看答案与解析"
    使用 `json.dumps()` 生成符合 TOML 基本字符串转义规则的字面量，可以安全处理单双引号、反斜杠与环境标记：

    ```python
    import json
    import re
    import tomllib

    PEP723_RE = re.compile(
        r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$"
    )


    def build_pep723_header(requires_python: str, dependencies: list[str]) -> str:
        lines = [
            "# /// script",
            f"# requires-python = {json.dumps(requires_python)}",
            "# dependencies = [",
        ]
        for dep in dependencies:
            lines.append(f"#   {json.dumps(dep)},")
        lines.extend(["# ]", "# ///"])
        return "\n".join(lines) + "\n"


    def parse_pep723_header(source: str) -> dict[str, object]:
        m = PEP723_RE.search(source)
        assert m is not None and m.group("type") == "script"
        toml_body = "".join(
            line[2:] if line.startswith("# ") else line[1:]
            for line in m.group("content").splitlines(keepends=True)
        )
        return tomllib.loads(toml_body)


    deps = [
        "httpx>=0.28,<1.0",
        'tzdata>=2024.2 ; sys_platform == "win32"',
    ]
    header = build_pep723_header(">=3.12", deps)
    parsed = parse_pep723_header(header + '\nprint("ok")\n')
    assert parsed["requires-python"] == ">=3.12"
    assert parsed["dependencies"] == deps
    ```
