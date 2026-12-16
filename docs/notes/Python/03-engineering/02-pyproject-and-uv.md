# pyproject.toml、uv 和依赖复现

本文介绍现代 Python 项目的依赖声明标准（`pyproject.toml`、PEP 440/508/735）、库与应用的版本策略、`uv` 项目管理工作流、跨平台锁文件 `uv.lock` 的复现机制，以及单文件脚本的 PEP 723 内联元数据。标准库示例基于 Python 3.14（适用于 Python 3.12+），命令行示例需安装 `uv`。

项目声明规定允许安装哪些版本，锁文件记录具体解析结果，虚拟环境保存本机实际安装的内容。排查“同一份代码在另一台机器上行为不同”时，可以沿着 **声明 → 锁文件 → 虚拟环境** 的顺序逐层核对。

## 声明、锁文件与虚拟环境的三层关系

Python 3.11 起标准库内置了只读 TOML 解析器 `tomllib`。先用它读取一段 `pyproject.toml` 配置，观察依赖声明与工具配置的区别：

```python
import tomllib

config = tomllib.loads("""
[project]
name = "report-cli"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["httpx>=0.28,<1"]

[tool.ruff]
line-length = 88
""")
print("运行时依赖:", config["project"]["dependencies"])
print("Ruff 行宽:", config["tool"]["ruff"]["line-length"])
```

输出：

```text
运行时依赖: ['httpx>=0.28,<1']
Ruff 行宽: 88
```

`dependencies` 只给出允许的版本范围，无法据此断言当前环境装了哪一个具体补丁版；`[tool.ruff]` 只是工具配置，不会让 Ruff 成为运行期依赖。在使用 `uv` 管理的项目中，可以用 `uv lock --check` 检查声明与锁文件是否同步，再用 `uv sync --locked` 按锁文件还原项目专用虚拟环境。

## 项目元数据与构建配置 { #pyprojecttoml }

`pyproject.toml` 使用静态、无副作用的 TOML 语法取代了需要执行任意 Python 代码的旧式 `setup.py`。一份完整的现代 `pyproject.toml` 通常包含四个区块：`[build-system]`、`[project]`、`[dependency-groups]` 以及各工具专属的 `[tool.*]`。添加一项配置前，先明确它由哪一类工具读取。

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

# 供下游终端用户按需安装的可选功能特性（Extras）
[project.optional-dependencies]
postgres = ["psycopg[binary]>=3.2,<4.0"]
excel = ["openpyxl>=3.1,<4.0"]

# 3. PEP 735：仅限本仓库内部使用的开发、测试与文档依赖组（不写入发布产物）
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

### 核心区块职责解析

1. **PEP 518 / 517 `[build-system]`（构建隔离）**：
   - `requires` 列出打包时需要预先安装的构建后端（常见有 `hatchling`、`uv_build`、`setuptools`、`maturin`）；
   - `build-backend` 指定遵循 PEP 517 接口的后端入口；
   - 打包工具会据此创建临时隔离构建环境，避免因本机全局装了旧版构建工具而打包失败。
2. **PEP 621 `[project]`（标准化核心元数据）**：
   - `name`、`version`、`license`（PEP 639 支持 SPDX 表达式如 `"MIT"`）、`requires-python`、`dependencies` 等字段不再绑定特定构建后端，从 `setuptools` 迁移到 `hatchling` 时该区块基本不用改动；
   - `requires-python = ">=3.12"` 不仅是文档说明，更是包解析器（`uv` / `pip`）的硬约束：在 Python 3.10 上安装时解析器会直接拒绝或回退到兼容旧版，而不是强行安装后再在运行期报语法错误。
3. **PEP 735 `[dependency-groups]` 与 `[project.optional-dependencies]` 的分工**：
   - 早期没有 PEP 735 时，许多项目把 `pytest`、`ruff`、`mypy` 写进 `[project.optional-dependencies]` 的 `dev = [...]` 中，这会把仓库内部工具链暴露到公开发布的 Wheel 元数据，也难以服务于不需要打包发布的纯应用项目；
   - PEP 735 引入顶层 `[dependency-groups]`，将其与面向终端用户的可选特性（Extras）分开。

| 对比维度 | `[project].dependencies` | `[project.optional-dependencies]`（Extras） | PEP 735 `[dependency-groups]` |
| --- | --- | --- | --- |
| 目标受众 | 所有运行本包的用户 | 需要启用特定可选能力的下游终端用户 | 仅限本仓库开发者与 CI（测试、检查、文档） |
| 写入发布 Wheel METADATA | 是 | 是（会出现在 PyPI 元数据与 Wheel 中） | 否（仅存在于源码仓库） |
| 安装方式 | `uv add acme-analytics` | `uv add "acme-analytics[postgres]"` | 下游不能通过 `pkg[dev]` 安装；仓库内用 `uv sync --group test` |
| 组合复用能力 | 无 | 需自引用 `acme-analytics[a,b]` | 原生支持 `{ include-group = "test" }` 组合 |
| 适用示例 | `httpx`、`pydantic` | `postgres` 驱动、`excel` 导出、`s3` 存储 | `pytest`、`ruff`、`mypy`、`mkdocs-material` |

区分二者的原则很直接：用户安装你的包后，为开启某项业务功能而额外勾选的依赖放进 `[project.optional-dependencies]`；仅用于开发、测试、静态检查和文档构建的仓库内部工具放进 `[dependency-groups]`。

## 版本范围、环境标记与库/应用策略 { #pep-440 }

下界应覆盖经过验证的最低支持版本，上界需要有明确的兼容性理由。理解 PEP 440 版本运算符和 PEP 508 环境标记，才能写出既不引发依赖冲突又足够精确的约束。

### PEP 440 版本运算符

Python 生态的版本比较规则由 PEP 440 定义（兼容常见的 `MAJOR.MINOR.PATCH` 语义）：

| 运算符 | 示例 | 精确等价语义 | 典型用途 |
| --- | --- | --- | --- |
| `>=` / `<` | `httpx>=0.28,<1.0` | 允许 `0.28.0` 及以上，在 `1.0.0` 之前截断 | 语义最直白，开源库常用 |
| `~=`（三位写法） | `~=2.3.1` | 等价于 `>=2.3.1, ==2.3.*`（允许 `2.3.2`、`2.3.9`，拦截 `2.4.0`） | 固定次版本，仅接受修订号补丁 |
| `~=`（两位写法） | `~=2.3` | 等价于 `>=2.3, ==2.*`（允许 `2.4.0`、`2.9.5`，拦截 `3.0.0`） | 固定主版本，接受兼容的次版本更新 |
| `==` | `pydantic==2.10.6` | 精确匹配单一版本（或配合通配符 `==2.10.*`） | 用于锁文件或临时应急固定，避免在开源库中滥用 |
| `!=` | `>=2.0,!=2.4.1` | 跳过某个已知存在缺陷的特定版本 | 规避上游某次有问题的发布 |

按 PEP 440 规范，预发布版本（如 `2.0.0a1`、`2.0.0b2`、`2.0.0rc1`）默认不会被普通约束（如 `>=1.9`）选中，除非约束字符串里显式包含预发布号，或在解析器中开启预发布选项。

### PEP 508 环境标记

当某个依赖只在特定操作系统、CPU 架构或 Python 版本下需要安装时，应使用 PEP 508 环境标记（以分号 `;` 分隔），而不是维护多份分散的依赖清单：

```toml
dependencies = [
    # Windows 缺少系统 IANA 时区库，标准库 zoneinfo 需要 tzdata 兜底
    "tzdata>=2024.2 ; sys_platform == 'win32'",
    # uvloop 仅支持 POSIX（Linux / macOS），Windows 跳过安装
    "uvloop>=0.21 ; sys_platform != 'win32'",
    # 在较低 Python 版本上补齐新标准库类型特性
    "typing-extensions>=4.12 ; python_version < '3.13'",
    # 仅 Windows 控制台需要色彩转义支持
    "colorama>=0.4.6 ; os_name == 'nt'",
]
```

下面这段仅依赖标准库的示例演示了 `~=` 兼容发布运算符的上界推导规则，并打印当前解释器上最常用的 PEP 508 环境标记值：

```python
import os
import platform
import sys


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(part) for part in v.split("."))


def matches_compatible_release(candidate: str, spec: str) -> bool:
    """实现 PEP 440 兼容发布运算符 ~= 的核心比较逻辑。"""
    if not spec.startswith("~="):
        raise ValueError("spec must start with ~=")
    min_ver = parse_version(spec.removeprefix("~="))
    if len(min_ver) < 2:
        raise ValueError("~= requires at least major.minor (e.g. ~=2.3)")

    cand = parse_version(candidate)
    pad_len = max(len(cand), len(min_ver))
    cand_pad = cand + (0,) * (pad_len - len(cand))
    min_pad = min_ver + (0,) * (pad_len - len(min_ver))

    # 上界：去掉最后一位，将倒数第二位加 1（如 2.3.1 -> (2, 4)；2.3 -> (3,)）
    prefix = min_ver[:-1]
    upper_bound = (*prefix[:-1], prefix[-1] + 1)
    upper_pad = upper_bound + (0,) * (pad_len - len(upper_bound))

    return min_pad <= cand_pad < upper_pad


cases = [
    ("2.3.1", "~=2.3.1"),
    ("2.3.9", "~=2.3.1"),
    ("2.3.0", "~=2.3.1"),
    ("2.4.0", "~=2.3.1"),
    ("2.3.0", "~=2.3"),
    ("2.9.5", "~=2.3"),
    ("3.0.0", "~=2.3"),
]
for cand, spec in cases:
    print(f"{cand:5} matches {spec:7} -> {matches_compatible_release(cand, spec)}")

current_markers = {
    "sys_platform": sys.platform,
    "os_name": os.name,
    "python_version": ".".join(platform.python_version_tuple()[:2]),
    "platform_machine": platform.machine(),
}
print("当前环境标记:", current_markers)
```

输出（最后一行随操作系统与 CPU 架构不同而变化）：

```text
2.3.1 matches ~=2.3.1 -> True
2.3.9 matches ~=2.3.1 -> True
2.3.0 matches ~=2.3.1 -> False
2.4.0 matches ~=2.3.1 -> False
2.3.0 matches ~=2.3   -> True
2.9.5 matches ~=2.3   -> True
3.0.0 matches ~=2.3   -> False
当前环境标记: {'sys_platform': 'darwin', 'os_name': 'posix', 'python_version': '3.14', 'platform_machine': 'arm64'}
```

### 开源库与最终应用的依赖策略对比

编写 `pyproject.toml` 时，常见的失误是混淆“供他人安装的库”与“最终部署的应用”在依赖锁定上的职责差异：

| 维度 | 开源库 / 内部共享基础库（Library） | 最终部署应用（Web 服务 / CLI / 数据任务） |
| --- | --- | --- |
| `pyproject.toml` 约束风格 | 合理宽松：声明验证过的最低版本（`>=`）；仅在明确存在主版本破坏风险时加保守上限（如 `<3.0`）；避免把直接依赖全量写死 `==` | 声明直接依赖的期望范围（如 `fastapi>=0.115`），日常用 `uv add` 维护 |
| 选型原因 | 库会与下游应用中的大量其他库共存于同一环境，过窄上限或 `==` 会制造人为版本冲突 | 应用位于依赖图顶端，不会被其他服务导入，首要目标是开发、CI 与线上一致复现 |
| 锁文件 `uv.lock` | 不打入发布的 Wheel；但在自身 Git 仓库中提交 `uv.lock` 可让本库 CI 环境保持稳定 | 必须提交进 Git，CI 使用 `uv sync --locked`，生产镜像使用 `uv sync --frozen --no-dev` |
| 升级与兼容验证 | CI 矩阵定期测试最低声明版本（`--resolution=lowest-direct`）与最新版本，验证声明范围真实可用 | 定期执行 `uv lock --upgrade` 或单包升级 `uv lock --upgrade-package httpx`，通过回归测试后提交 |

## 使用 uv 管理项目与依赖 { #uv }

`uv` 用单个 Rust 可执行文件统一了 Python 版本管理、虚拟环境、依赖求解、隔离工具执行与打包发布。日常协作中的核心循环很清晰：`uv add` 更新依赖声明与锁文件，`uv sync` 让 `.venv` 与锁文件对齐，`uv run` 直接在项目环境中运行命令。如果旧环境里混装了多个项目，应先各自独立建环境（详见[Python 版本与项目环境](python-version.md)）。

```mermaid
flowchart TB
    UV["uv（单一 Rust 二进制工具链）"]
    UV --> A["Python 版本管理<br/>uv python install / pin"]
    UV --> B["虚拟环境与依赖同步<br/>uv venv / uv sync"]
    UV --> C["跨平台锁文件求解<br/>uv lock + uv.lock"]
    UV --> D["隔离 CLI 工具运行<br/>uvx / uv tool run"]
    UV --> E["项目初始化与打包发布<br/>uv init / uv build / uv publish"]
```

### `uv` 常用命令速查

| 场景 | 命令示例 | 底层行为与要点 |
| --- | --- | --- |
| 安装并固定 Python 版本 | `uv python install 3.14`<br>`uv python pin 3.14` | 下载独立构建的 Python 运行时，并在项目根目录写入 `.python-version` |
| 初始化新项目 | `uv init --package my-app`<br>`uv init --lib my-lib` | 生成 `src/` 布局、`pyproject.toml`、`README.md` 与 `.python-version` |
| 添加运行时依赖 | `uv add httpx pydantic` | 更新 `pyproject.toml` → 求解并更新 `uv.lock` → 同步安装到 `.venv/` |
| 添加可选或开发依赖 | `uv add --optional postgres psycopg`<br>`uv add --group dev pytest ruff` | 分别写入 `[project.optional-dependencies]` 或 PEP 735 `[dependency-groups]` |
| 移除依赖 | `uv remove httpx` | 同步清理不再被其他包引用的孤立传递依赖 |
| 生成或单包升级锁文件 | `uv lock`<br>`uv lock --upgrade-package httpx` | 仅更新 `uv.lock` 不改动虚拟环境；可按包定向升级控制变更面 |
| 同步虚拟环境 | `uv sync`（本地开发）<br>`uv sync --frozen --no-dev`（生产构建） | `--frozen` 禁止改动 `uv.lock`；`--locked` 同时校验声明与锁文件一致 |
| 在项目环境中运行命令 | `uv run pytest`<br>`uv run python -m acme_analytics` | 无需手工 `activate`，自动确认环境同步后执行目标命令 |
| 临时运行隔离 CLI 工具 | `uvx ruff check .`<br>`uvx --from httpie http GET ...` | `uvx` 是 `uv tool run` 的别名，在独立缓存环境中运行，不污染项目依赖 |

### 团队协作标准工作流

1. **新成员克隆仓库后首次启动**（无需手工配置系统 Python 或创建虚拟环境）：

```sh
git clone https://github.com/org/acme-analytics.git
cd acme-analytics
uv sync        # 按 .python-version 获取解释器、创建 .venv 并按 uv.lock 安装依赖
uv run pytest  # 直接在项目虚拟环境中运行测试
```

2. **日常新增业务依赖与开发依赖**：

```sh
uv add "httpx>=0.28,<1.0"
uv add --group test pytest-asyncio
git add pyproject.toml uv.lock
```

3. **CI 检查与容器生产镜像构建**：

```sh
# CI：先确认 pyproject.toml 与 uv.lock 没有漂移，再还原测试环境
uv sync --locked

# 生产镜像：跳过开发依赖组，直接按锁文件安装且不重新求解
uv sync --frozen --no-dev
```

> 不要把 `.venv/` 提交进 Git，也不要在 `uv` 管理的项目中直接运行 `.venv/bin/pip install ...`。绕过 `uv` 安装的包不会写入 `pyproject.toml` 和 `uv.lock`，本地虽然能导入，提交到 CI 或其他同事机器上仍会报 `ModuleNotFoundError`。

## 锁文件机制与跨平台复现 { #uvlock-pip-freeze }

执行 `uv sync` 时，最常需要区分 `--locked` 和 `--frozen` 两个参数：

- **`--locked`**：校验 `pyproject.toml` 与 `uv.lock` 是否一致；如果有人改了 `pyproject.toml` 却忘了重新运行 `uv lock`，命令会直接失败并拒绝改写锁文件。CI 中需要发现声明漂移时应选用 `--locked`。
- **`--frozen`**：完全信任现有 `uv.lock` 并跳过新鲜度校验，也不修改锁文件。适合已经过 CI 校验后的 Docker 生产构建阶段。

### 为什么 `pip freeze > requirements.txt` 难以跨平台复现

1. **只记录了单台机器的单边快照**：在 macOS 上运行 `pip freeze`，生成的清单不会包含只在 Windows 上需要的 `tzdata`、`colorama` 或 `pywin32`；反过来，Windows 开发者运行一次 `pip freeze` 覆盖提交，又会把 `pywin32` 写入清单，导致 Linux CI 直接报错。
2. **直接依赖与传递依赖混在一起**：项目只显式依赖 `fastapi` 和 `httpx`，`pip freeze` 却输出五六十行扁平列表。后续要移除某个包时，很难分辨其余几十行里哪些是它的传递依赖、哪些是业务直接依赖。
3. **默认缺少哈希完整性校验**：普通 `pip freeze` 不记录文件 SHA-256 哈希，无法在安装期发现镜像源产物被篡改的风险。

### `uv.lock` 的跨平台统一求解模型

`uv.lock` 在设计上与单机 `pip freeze` 不同：

- **全平台统一解析**：在 macOS 上运行 `uv lock` 时，`uv` 会针对 `requires-python` 涵盖的所有 Python 版本以及主流操作系统/架构（Linux、macOS、Windows）求解统一兼容的版本图，并在条件依赖边上保留 PEP 508 环境标记（例如 `marker = "sys_platform == 'win32'"`）。
- **分发产物与 SHA-256 哈希校验**：锁文件为每个包记录对应 Wheel 与 sdist 源码包的下载地址、大小和 SHA-256 校验和。执行 `uv sync --frozen` 或 `--locked` 时会核对哈希，防止产物被篡改。
- **保留依赖层级结构**：锁文件记录了每个包的引入路径，配合 `uv tree` 可以快速定位某个间接依赖是由哪一条依赖链拉进来的。

```toml
# uv.lock 片段示意（由 uv 自动生成并提交进 Git，不要手工编辑）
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

如果项目依赖仅在 Linux 和 macOS 提供预编译 Wheel 的底层计算库（例如特定 CUDA 扩展），不希望通用解析器去尝试为 Windows 找兼容版本，可以在 `pyproject.toml` 中限定目标解析平台：

```toml
[tool.uv]
environments = [
    "sys_platform == 'linux'",
    "sys_platform == 'darwin'",
]
```

## 单文件脚本的内联元数据 { #pep-723-inline-script-metadata }

日常开发中经常有几十行的单文件运维脚本或数据清理脚本需要用到 `httpx`、`rich` 等第三方库。为它单独建目录和维护 `pyproject.toml` 太重，直接装到全局环境又无法跨机复用。

PEP 723（Inline script metadata）把 Python 版本约束和依赖列表以注释块形式直接写在 `.py` 文件顶部。普通 `python` 解释器只把它们当作注释忽略，支持 PEP 723 的运行器（如 `uv run`）则会解析并自动准备隔离环境：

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

### 配合 `uv` 运行与管理单文件脚本

拿到上述脚本 `check_certs.py` 后，不需要手动建虚拟环境或执行 `pip install`，直接运行：

```sh
uv run check_certs.py
```

`uv` 会读取 `# /// script` 块，准备兼容版本的 Python 并在缓存目录中构建仅供该脚本使用的隔离环境（后续再次执行直接复用缓存）。在 Unix 系统上还可以在文件首行加上 `#!/usr/bin/env -S uv run --script` 并赋予可执行权限，直接以 `./check_certs.py` 运行。

`uv` 同样提供配套的脚本管理子命令：

- `uv init --script check_certs.py`：生成带 PEP 723 骨架的单文件脚本；
- `uv add --script check_certs.py httpx rich`：自动向 `# /// script` 块添加并格式化依赖；
- `uv lock --script check_certs.py`：为单文件脚本生成伴随锁文件 `check_certs.py.lock`，实现精确复现。

### PEP 723 语法规则与标准库解析示例

PEP 723 对注释块格式有严格约定：

- 起始行必须是精确的 `# /// script`（大小写敏感），结束行必须是 `# ///`；
- 中间每一行必须以 `# `（井号加一个空格）或单独的 `#`（表示空行）开头；
- 去掉前缀 `# ` 后的文本必须是合法的 TOML，且同一文件中不能出现多个 `script` 元数据块。

下面复用 PEP 723 规范中的参考正则表达式，配合标准库 `tomllib` 解析单文件脚本的内联元数据：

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
print("requires-python:", meta["requires-python"] if meta else None)
print("dependencies:", meta["dependencies"] if meta else None)
```

输出：

```text
requires-python: >=3.12
dependencies: ['httpx>=0.28,<1.0', 'rich>=13.9']
```

## 习题 { #_3 }

??? question "习题 1：解析 PEP 735 `[dependency-groups]` 的嵌套引用关系"

    PEP 735 允许一个依赖组通过 `{ include-group = "<other>" }` 引用另一个组，从而避免在 `dev`、`ci`、`all` 之间重复拷贝依赖，同时标准禁止循环引用。

    编写函数 `resolve_dependency_group(toml_text: str, group_name: str) -> list[str]`：

    1. 使用标准库 `tomllib` 读取 `[dependency-groups]`；
    2. 递归展开 `{ include-group = "..." }`，按首次出现顺序去重返回最终的依赖字符串列表；
    3. 当引用的组不存在或存在循环引用（例如 `a` 引用 `b`，`b` 又引用 `a`）时，抛出信息清晰的 `ValueError`。

    ??? note "参考解答"

        使用递归栈集合 `stack` 检测环，用 `seen` 集合配合列表实现保序去重：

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
        print("dev 展开结果:", resolve_dependency_group(good_toml, "dev"))

        cyclic_toml = """
        [dependency-groups]
        a = [{ include-group = "b" }]
        b = [{ include-group = "a" }]
        """
        try:
            resolve_dependency_group(cyclic_toml, "a")
        except ValueError as exc:
            print("循环引用检测:", exc)
        ```

        输出：

        ```text
        dev 展开结果: ['pytest>=8.3', 'pytest-cov>=6.0', 'ruff>=0.9', 'mypy>=1.14', 'ipython>=8.30']
        循环引用检测: Cyclic include-group detected at: 'a'
        ```

??? question "习题 2：审阅并重构一份开源库 `pyproject.toml`"

    下面是一份准备发布到 PyPI 的开源库 `pyproject.toml`，其中存在多处依赖与构建配置问题。逐一指出原因，并给出符合 PEP 518 / PEP 621 / PEP 735 的重构版本：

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

    ??? note "参考解答"

        原配置存在 5 处问题：

        1. **缺少 `[build-system]` 声明**：未固定构建后端及其最低版本，不同环境可能回退到不一致的默认构建器。
        2. **缺少 `requires-python`**：在过旧的 Python 上安装时无法提前报错，跨版本解析器也缺乏解释器区间约束。
        3. **开源库对 `pydantic==2.10.3` 过度锁死**：容易与下游项目其他库产生版本冲突，应改为兼容范围 `pydantic>=2.10,<3.0`。
        4. **运行依赖与开发依赖错位**：把 `pytest` 放进核心 `dependencies` 会迫使所有下游用户安装测试框架；把 `ruff`/`mypy` 放进 `[project.optional-dependencies]` 会把仓库内部检查工具暴露到 PyPI 元数据，应迁入 PEP 735 `[dependency-groups]`。
        5. **`tzdata` 缺少平台环境标记**：Linux 和 macOS 自带系统时区数据库，应添加 `; sys_platform == 'win32'` 避免非 Windows 平台多余安装。

        重构后的 `pyproject.toml`：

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

??? question "习题 3：构建 PEP 723 内联元数据生成器与回环校验"

    编写纯标准库函数 `build_pep723_header(requires_python: str, dependencies: list[str]) -> str`：

    1. 生成符合 PEP 723 规范的 `# /// script` 注释块；
    2. 对生成结果做回环解析，验证提取出的 `requires-python` 和 `dependencies` 与输入一致；
    3. 确保当依赖包含环境标记和双引号（如 `'tzdata>=2024.2 ; sys_platform == "win32"'`）时引号正确转义，不破坏 TOML 语法。

    ??? note "参考解答"

        使用 `json.dumps()` 输出符合 TOML 基本字符串转义规则的字面量，可以安全转义引号与反斜杠：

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
            match = PEP723_RE.search(source)
            if match is None or match.group("type") != "script":
                raise ValueError("No valid '# /// script' metadata block found")
            toml_body = "".join(
                line[2:] if line.startswith("# ") else line[1:]
                for line in match.group("content").splitlines(keepends=True)
            )
            return tomllib.loads(toml_body)


        deps = [
            "httpx>=0.28,<1.0",
            'tzdata>=2024.2 ; sys_platform == "win32"',
        ]
        header = build_pep723_header(">=3.12", deps)
        print(header.rstrip())

        parsed = parse_pep723_header(header + '\nprint("ok")\n')
        print("回环校验一致:", parsed["requires-python"] == ">=3.12" and parsed["dependencies"] == deps)
        ```

        输出：

        ```text
        # /// script
        # requires-python = ">=3.12"
        # dependencies = [
        #   "httpx>=0.28,<1.0",
        #   "tzdata>=2024.2 ; sys_platform == \"win32\"",
        # ]
        # ///
        回环校验一致: True
        ```

## 参考资料

- [PEP 518 — Specifying Minimum Build System Requirements for Python Projects](https://peps.python.org/pep-0518/)
- [PEP 621 — Storing project metadata in pyproject.toml](https://peps.python.org/pep-0621/)
- [PEP 440 — Version Identification and Dependency Specification](https://peps.python.org/pep-0440/)
- [PEP 723 — Inline script metadata](https://peps.python.org/pep-0723/)
- [PEP 735 — Dependency Groups in pyproject.toml](https://peps.python.org/pep-0735/)
- [Working on projects — uv Documentation](https://docs.astral.sh/uv/guides/projects/)
