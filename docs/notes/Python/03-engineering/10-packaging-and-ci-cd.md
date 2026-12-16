# 构建、分发与持续集成

本文介绍现代 Python 项目的打包规范（PEP 517 / PEP 518 / PEP 427）、源码包与 Wheel 的结构及校验方法、隔离构建与仓外冒烟测试、GitHub Actions 持续集成、PEP 440 版本管理与 PyPI OIDC 可信发布，以及面向服务部署的多阶段 Docker 镜像构建。标准库示例基于 Python 3.12–3.14；工程工具涉及 `uv`、`build`、`hatchling`、`ruff`、`mypy`、`pytest` 与 Docker。项目目录布局与锁文件基础可先参考[项目目录结构、包布局与运行入口](01-project-layout-and-entrypoints.md)和[pyproject.toml 与 uv 依赖管理](02-pyproject-and-uv.md)。

## 源码可导入不代表打包完整

交付给用户或部署环境的是构建产物，而不是本地工作目录。源码仓库里的模板、数据文件、类型标记和版本信息，只有被构建后端收录进分发包，安装后才能正常读取。

在配置好构建后端并安装 `build` 的项目根目录运行 `python -m build`（或 `uv build`）后，可以直接用标准库 `zipfile` 检查 `dist/` 下每份 Wheel 的成员清单（下例假定包名为 `reading`）：

```python
from pathlib import Path
from zipfile import ZipFile

wheels = sorted(Path("dist").glob("*.whl"))
if not wheels:
    raise FileNotFoundError("dist/ 目录下还没有构建好的 wheel")

required = {"reading/__init__.py", "reading/templates/report.txt"}
for path in wheels:
    with ZipFile(path) as archive:
        names = set(archive.namelist())
    print(path.name, sorted(required - names))
```

输出为 `[]` 表示必需文件都已打包进去；若缺少模板文件，需先排查 `pyproject.toml` 中的包数据包含规则。确认清单完整后，还应把这份 Wheel 安装到新的虚拟环境中，离开源码目录再执行导入和命令入口检查，这样才能发现漏声明运行时依赖或隐式依赖当前工作目录的问题。

## 构建前端与后端（PEP 517 / PEP 518）

### 为什么淘汰 `setup.py install`

早期 Python 项目普遍在根目录放一份 `setup.py`，通过 `python setup.py install` 或 `python setup.py sdist bdist_wheel` 打包安装。这种做法存在四项结构性缺陷：

1. **读取元数据必须执行任意代码**：连包名和版本号都要先运行 `setup.py` 才能得知，容易受本地环境副作用影响，也带来安全风险；
2. **构建依赖循环矛盾**：若 `setup.py` 顶层导入了 `cython` 或 `numpy`，安装前目标环境尚未安装这些包，命令直接失败；
3. **污染环境且难以干净卸载**：`setup.py install` 生成旧式 `.egg` 并绕过现代安装器的元数据记录，升级和卸载容易残留文件；
4. **构建命令与 `setuptools` 强绑定**：前端命令和实际打包引擎耦合在一起，无法平滑替换其他后端。

两项核心 PEP 解决了这些问题：

- **PEP 518**：规定在 `pyproject.toml` 的 `[build-system]` 中以声明式 TOML 列出**构建时依赖（`requires`）**。构建前端会先创建干净的隔离虚拟环境装好构建依赖，再启动打包；
- **PEP 517**：拆分**构建前端**（如 `uv build`、`python -m build`、`pip`）与**构建后端**（如 `hatchling`、`uv_build`、`maturin`），双方只通过标准钩子（`build_wheel`、`build_sdist`）通信。无论底层是纯 Python、Rust 还是 C/C++ 扩展，外部构建和安装命令都保持一致。

### 主流构建后端选型

| 构建后端 | 适用项目类型 | 配置特点 | 代表项目 |
| :--- | :--- | :--- | :--- |
| `hatchling` | 纯 Python 项目（常用首选） | 严格遵循 PEP 621 / PEP 639，支持 `src/` 布局与灵活文件规则，生态成熟 | FastAPI、HTTPX、大量纯 Python 库 |
| `uv_build` | 纯 Python 项目 | `uv` 官方 Rust 实现的原生构建后端，默认契合 `src/` 布局、速度极快 | 使用 `uv init --lib` 新建的纯 Python 库 |
| `setuptools` | 传统通用项目或简单 C 扩展 | 历史久、兼容旧 `setup.py` 迁移与基础 `Extension` 编译，配置项较多 | 存量库与传统插件 |
| `maturin` | Rust / PyO3 混合扩展 | 直接衔接 `Cargo.toml` 与 `pyproject.toml`，便于跨平台构建二进制 Wheel | Pydantic Core、Ruff、Polars、Cryptography |
| `scikit-build-core` | C / C++（CMake）扩展 | 替代旧版 `scikit-build`，集成 CMake、Ninja 与跨平台工具链 | OpenCV 相关扩展、C++ 绑定 |
| `meson-python` | C / C++ / Fortran / Cython 科学计算 | 基于 Meson 构建系统，支持复杂原生库与增量编译 | NumPy、SciPy、pandas |

纯 Python 库典型的声明式 `pyproject.toml` 构建配置（以 `hatchling` 为例）：

```toml
[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[project]
name = "acme-toolkit"
version = "1.2.0"
description = "数据处理与命令行工具包"
readme = "README.md"
license = "MIT"
requires-python = ">=3.12"
dependencies = ["httpx>=0.28,<1.0"]

[project.scripts]
acme = "acme_toolkit.cli:main"

[tool.hatch.build.targets.wheel]
packages = ["src/acme_toolkit"]
```

## 源码包（`sdist`）与预构建包（`wheel`）

### `sdist` 与 `wheel` 的区别

执行构建后，`dist/` 下通常会同时生成两种互补的分发归档：**源码分发包（`sdist`）**与**预构建分发包（`wheel`）**：

| 维度 | 源码分发包（`sdist`, `.tar.gz`） | 预构建分发包（`wheel`, `.whl`） |
| :--- | :--- | :--- |
| 底层格式 | gzip 压缩的 tar 归档 | 遵循 PEP 427 的 ZIP 归档 |
| 包含内容 | 源码、`pyproject.toml`、`README`、`LICENSE`、测试文件、原生扩展源码与 `PKG-INFO` | 可直接导入的包目录、静态资源、以及标准 `*.dist-info/` 元数据目录 |
| 安装过程 | 需启动隔离构建环境并调用后端生成 Wheel；含原生扩展时还需本机 C/Rust 工具链 | 不执行任何构建脚本：核对 `RECORD` 哈希后直接解压至 `site-packages/` 并生成 CLI 入口 |
| 主要作用 | 开源合规审计、Linux 发行版重打包、罕见平台源码编译兜底 | 目标平台存在兼容 Wheel 时直接高速安装 |

### `.whl` 内部结构与 `*.dist-info/`

将 `.whl` 当作 ZIP 文件解压，可以看到固定的标准布局：

```text
acme_toolkit-1.2.0-py3-none-any.whl
├── acme_toolkit/
│   ├── __init__.py
│   ├── cli.py
│   └── py.typed                        # PEP 561 类型检查标记文件
└── acme_toolkit-1.2.0.dist-info/
    ├── METADATA                        # 核心元数据（Name、Version、Requires-Dist 等，RFC 822 格式）
    ├── WHEEL                           # Wheel 格式版本、生成器标识、Root-Is-Purelib 与 Tag
    ├── entry_points.txt                # 入口映射，如 [console_scripts] acme = acme_toolkit.cli:main
    ├── licenses/LICENSE                # 许可证文件（PEP 639）
    └── RECORD                          # 每个成员的路径、sha256=<urlsafe-base64> 摘要与字节数
```

`RECORD` 是保障完整性与干净卸载的清单文件。每一行采用 CSV 格式 `相对路径,sha256=<无填充 base64url 摘要>,字节数`；`RECORD` 自身那一行后两列留空，以避免循环哈希。安装器解压时据此校验文件是否损坏，卸载时则严格按清单删除全部已安装文件。

### Wheel 文件名标签与标准库校验示例

Wheel 文件名由连字符分隔的兼容性标签组成：

```text
{distribution}-{version}(-{build tag})?-{python tag}-{abi tag}-{platform tag}.whl
```

常见标签组合对照如下：

| Wheel 文件名示例 | `python` | `abi` | `platform` | 含义 |
| :--- | :--- | :--- | :--- | :--- |
| `acme_toolkit-1.2.0-py3-none-any.whl` | `py3` | `none` | `any` | 纯 Python 通用包，不绑定 ABI 与平台，一次构建全平台通用 |
| `fast_ext-2.1.0-cp313-cp313-manylinux_2_17_x86_64.whl` | `cp313` | `cp313` | `manylinux_2_17_x86_64` | 专为 CPython 3.13 与 Linux x86_64（glibc 2.17+）编译的原生扩展包（Python 3.13+/3.14 自由线程构建会使用带 `t` 后缀的 ABI 标签，如 `cp314t`） |
| `rust_ext-0.9.0-cp312-abi3-macosx_11_0_arm64.whl` | `cp312` | `abi3` | `macosx_11_0_arm64` | 基于 Limited C API（`abi3`）的稳定 ABI 包，单个 Wheel 可兼容 Python 3.12 及更高 3.x 版本（macOS Apple Silicon） |

下面仅使用标准库构造一个合规的最小 `.whl` 文件，然后解析其文件名标签、`METADATA` 并逐条核验 `RECORD` 的大小与 SHA-256 摘要：

```python
import base64
import csv
from email.parser import Parser
import hashlib
import io
from pathlib import Path
import tempfile
import zipfile


def sha256_record_digest(data: bytes) -> str:
    """按 PEP 427 计算 RECORD 所需的 sha256=<urlsafe-base64-no-pad> 摘要。"""
    digest = hashlib.sha256(data).digest()
    encoded = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return f"sha256={encoded}"


def build_minimal_wheel(target_dir: Path) -> Path:
    whl_path = target_dir / "acme_toolkit-1.2.0-py3-none-any.whl"
    dist_info = "acme_toolkit-1.2.0.dist-info"
    files: dict[str, bytes] = {
        "acme_toolkit/__init__.py": b'__version__ = "1.2.0"\n',
        "acme_toolkit/py.typed": b"",
        f"{dist_info}/METADATA": (
            "Metadata-Version: 2.3\n"
            "Name: acme-toolkit\n"
            "Version: 1.2.0\n"
            "Requires-Python: >=3.12\n"
            "Requires-Dist: httpx>=0.28,<1.0\n"
        ).encode("utf-8"),
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\n"
            "Generator: demo-builder 1.0\n"
            "Root-Is-Purelib: true\n"
            "Tag: py3-none-any\n"
        ).encode("utf-8"),
        f"{dist_info}/entry_points.txt": b"[console_scripts]\nacme = acme_toolkit.cli:main\n",
    }

    record_buf = io.StringIO()
    writer = csv.writer(record_buf, lineterminator="\n")
    for rel_path, content in files.items():
        writer.writerow([rel_path, sha256_record_digest(content), str(len(content))])
    record_path = f"{dist_info}/RECORD"
    writer.writerow([record_path, "", ""])

    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in files.items():
            zf.writestr(rel_path, content)
        zf.writestr(record_path, record_buf.getvalue().encode("utf-8"))
    return whl_path


def verify_wheel_integrity(whl_path: Path) -> dict[str, object]:
    parts = whl_path.stem.split("-")
    dist, ver, py_tag, abi_tag, plat_tag = parts[0], parts[1], parts[-3], parts[-2], parts[-1]

    with zipfile.ZipFile(whl_path, "r") as zf:
        names = zf.namelist()
        dist_info_dir = next(n.split("/")[0] for n in names if ".dist-info/" in n)

        meta_text = zf.read(f"{dist_info_dir}/METADATA").decode("utf-8")
        meta = Parser().parsestr(meta_text)

        record_text = zf.read(f"{dist_info_dir}/RECORD").decode("utf-8")
        checked_files = 0
        mismatches: list[str] = []
        for rel_path, digest, size_str in csv.reader(io.StringIO(record_text)):
            if rel_path == f"{dist_info_dir}/RECORD":
                continue
            raw = zf.read(rel_path)
            if int(size_str) != len(raw) or digest != sha256_record_digest(raw):
                mismatches.append(rel_path)
            checked_files += 1

    return {
        "distribution": dist,
        "version": ver,
        "is_pure_py3": (py_tag, abi_tag, plat_tag) == ("py3", "none", "any"),
        "requires_dist": meta.get_all("Requires-Dist", []),
        "checked_files": checked_files,
        "mismatches": mismatches,
    }


with tempfile.TemporaryDirectory() as tmp:
    wheel_file = build_minimal_wheel(Path(tmp))
    print(verify_wheel_integrity(wheel_file))
```

输出：

```text
{'distribution': 'acme_toolkit', 'version': '1.2.0', 'is_pure_py3': True, 'requires_dist': ['httpx>=0.28,<1.0'], 'checked_files': 5, 'mismatches': []}
```

## 隔离构建、归档审计与仓外冒烟测试

发版前应直接检验即将交付的那一份归档文件，按“构建 -> 审计成员 -> 仓外安装冒烟”三步执行。

### 第一步：清理并隔离构建 `dist/`

```sh
# 清理旧产物，避免把历史版本一并上传
rm -rf dist/

# 使用 uv 在隔离构建环境中生成 sdist (.tar.gz) 和 wheel (.whl)
uv build
# 未使用 uv 时，可使用 PyPA 官方构建前端：python -m build
```

### 第二步：审计归档文件清单

在发布脚本或 CI 中扫描 `.whl` 与 `.tar.gz` 的文件列表，同时校验两件事：必需资产没有遗漏（如 `py.typed`、静态模板），敏感或无关文件没有误打入（如 `.env`、`.pem`、`.key`、`.git/`、`__pycache__/`、`.DS_Store`）：

```python
import io
from pathlib import Path
import tarfile
import tempfile
import zipfile

FORBIDDEN_PATTERNS = (".env", ".pem", ".key", ".git/", "__pycache__/", ".DS_Store")


def audit_archive_members(
    archive_path: Path,
    required_suffixes: tuple[str, ...] = (),
) -> list[str]:
    """同时支持审计 .whl (zip) 与 .tar.gz (sdist) 的文件清单。"""
    if archive_path.suffix == ".whl":
        with zipfile.ZipFile(archive_path, "r") as zf:
            members = zf.namelist()
    elif archive_path.name.endswith(".tar.gz"):
        with tarfile.open(archive_path, "r:gz") as tf:
            members = tf.getnames()
    else:
        raise ValueError(f"不支持的归档格式: {archive_path}")

    issues: list[str] = []
    for member in members:
        parts = Path(member).parts
        if any(pat.rstrip("/") in parts or member.endswith(pat) for pat in FORBIDDEN_PATTERNS):
            issues.append(f"包含禁止打包的文件: {member}")

    for suffix in required_suffixes:
        if not any(m.endswith(suffix) for m in members):
            issues.append(f"缺少必需的包内文件: *{suffix}")

    return issues


with tempfile.TemporaryDirectory() as tmp:
    tmp_dir = Path(tmp)

    good_sdist = tmp_dir / "acme_toolkit-1.2.0.tar.gz"
    with tarfile.open(good_sdist, "w:gz") as tf:
        for rel in (
            "acme_toolkit-1.2.0/pyproject.toml",
            "acme_toolkit-1.2.0/src/acme_toolkit/py.typed",
        ):
            info = tarfile.TarInfo(name=rel)
            info.size = 0
            tf.addfile(info, io.BytesIO(b""))

    bad_whl = tmp_dir / "bad-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(bad_whl, "w") as zf:
        zf.writestr("acme_toolkit/__init__.py", b"")
        zf.writestr("acme_toolkit/.env", b"SECRET_KEY=leaked")

    print("good_sdist issues:", audit_archive_members(good_sdist, required_suffixes=("py.typed",)))
    print("bad_whl issues:", audit_archive_members(bad_whl, required_suffixes=("py.typed",)))
```

输出：

```text
good_sdist issues: []
bad_whl issues: ['包含禁止打包的文件: acme_toolkit/.env', '缺少必需的包内文件: *py.typed']
```

### 第三步：在仓库目录外运行纯净环境冒烟测试

不要在项目根目录直接执行 `python -c "import acme_toolkit"` 来验收构建结果——解释器可能直接导入本地目录或可编辑安装（`-e .`）的源码，掩盖漏打包文件或漏写 `dependencies` 的缺陷。应先切换工作目录到仓库之外（如 `/tmp`），从零安装刚刚构建出的 `.whl`，验证导入路径、版本号、随包资源和命令行入口：

```sh
# 方式 A：使用 uv --isolated --no-project 在临时隔离环境中验证
WHEEL_PATH="$(realpath dist/*.whl)"
(
  cd /tmp
  uv run --isolated --no-project --with "$WHEEL_PATH" \
    python -c "import acme_toolkit; print(acme_toolkit.__file__, acme_toolkit.__version__)"
  uv run --isolated --no-project --with "$WHEEL_PATH" acme --help
)

# 方式 B：使用标准库 venv 验证
python -m venv /tmp/smoke-venv
/tmp/smoke-venv/bin/pip install --no-cache-dir dist/*.whl
(cd /tmp && /tmp/smoke-venv/bin/python -c "import acme_toolkit; print(acme_toolkit.__file__)")
(cd /tmp && /tmp/smoke-venv/bin/acme --help)
rm -rf /tmp/smoke-venv
```

## 持续集成（GitHub Actions）

合理的 Python CI 流水线通常按以下顺序组织检查，并保留各阶段独立日志以便定位：

1. **快速失败（Fast-Fail）**：将耗时数秒的 `ruff check`、`ruff format --check` 与 `mypy` 放入独立 Job，格式或类型出错时迅速反馈；
2. **多系统与多版本矩阵**：覆盖 `ubuntu-latest`、`macos-latest`、`windows-latest` 与声明支持的 Python 版本（如 `3.12`、`3.13`、`3.14`），提早暴露路径分隔符、Windows 默认编码（非 UTF-8）及新版本差异；
3. **验证实际交付物**：不仅在源码树里跑 `pytest`，还要执行 `uv build` 并在仓库外安装刚产出的 `.whl` 做冒烟测试。

以下是一份可直接参考的 `.github/workflows/ci.yml`：

```yaml
name: CI

on:
  push:
    branches: ["main"]
  pull_request:

# 同一 PR 有新提交时取消未完成的旧运行，节省 runner 时间
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

# 最小权限：默认仅授予仓库只读权限
permissions:
  contents: read

jobs:
  quality:
    name: Lint, Format & Typecheck
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Install uv
        uses: astral-sh/setup-uv@v5
        with:
          enable-cache: true
          cache-dependency-glob: "uv.lock"

      - name: Set up Python
        run: uv python install 3.13

      - name: Sync dependencies (frozen)
        run: uv sync --frozen --all-groups

      - name: Ruff lint & format check
        run: |
          uv run ruff check .
          uv run ruff format --check .

      - name: Static type checking
        run: uv run mypy src tests

  test:
    name: Test (${{ matrix.os }} / Python ${{ matrix.python-version }})
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, macos-latest, windows-latest]
        python-version: ["3.12", "3.13", "3.14"]
        # 如需控制 CI 成本，可按需用 exclude 缩减 macOS/Windows 的旧版本组合
    steps:
      - uses: actions/checkout@v4

      - name: Install uv
        uses: astral-sh/setup-uv@v5
        with:
          enable-cache: true
          cache-dependency-glob: "uv.lock"

      - name: Install Python ${{ matrix.python-version }}
        run: uv python install ${{ matrix.python-version }}

      - name: Sync dependencies
        run: uv sync --frozen --python ${{ matrix.python-version }}

      - name: Run pytest with coverage
        run: uv run --python ${{ matrix.python-version }} pytest --cov=src --cov-report=xml

      - name: Upload coverage report
        if: matrix.os == 'ubuntu-latest' && matrix.python-version == '3.13'
        uses: actions/upload-artifact@v4
        with:
          name: coverage-xml
          path: coverage.xml

  build-and-smoke:
    name: Build & Smoke-Test Wheel
    needs: [quality]
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Install uv
        uses: astral-sh/setup-uv@v5
        with:
          enable-cache: true

      - name: Build sdist and wheel
        run: uv build

      - name: Smoke-test built wheel outside repo
        shell: bash
        run: |
          WHEEL_PATH="$(realpath dist/*.whl)"
          cd /tmp
          uv run --isolated --no-project --with "$WHEEL_PATH" \
            python -c "import acme_toolkit; print(acme_toolkit.__version__)"

      - name: Upload dist artifacts
        uses: actions/upload-artifact@v4
        with:
          name: python-package-distributions
          path: dist/
```

## 版本号规范与发布到 TestPyPI / PyPI

### PEP 440 版本号与 Git Tag 驱动发布

PyPI 要求所有发行版版本号符合 **PEP 440**。它与 SemVer 类似，但预发布后缀不使用连字符：

| 版本阶段 | SemVer 常见写法 | PEP 440 合法写法 | 安装器默认行为 |
| :--- | :--- | :--- | :--- |
| 正式发布（Final） | `1.0.0` | `1.0.0` | 默认安装 |
| Alpha 预览 | `1.0.0-alpha.1` | `1.0.0a1` | 默认忽略，需显式 `--pre` 或指定精确版本 |
| Beta 公开测试 | `1.0.0-beta.2` | `1.0.0b2` | 默认忽略 |
| 发布候选（RC） | `1.0.0-rc.1` | `1.0.0rc1` | 默认忽略，适合正式版前最后一轮用户验证 |
| 开发快照（Dev） | — | `1.0.0.dev3` | 默认忽略 |
| 打包元数据热修（Post） | — | `1.0.0.post1` | 仅用于修复 README 或打包元数据，不改动代码逻辑 |

建议由 **Git Tag 驱动发布**：在 `pyproject.toml` 更新 `version`（或配合 `hatch-vcs` 从 Git Tag 自动推导版本），合并后推送标签 `git tag v1.0.0 && git push origin v1.0.0`，由 CI 从干净提交执行构建、校验与上传，避免在个人开发机上误传未提交修改。

### TestPyPI 演练与版本号不可变性

> PyPI 版本号具有永久不可变性：一旦 `1.0.0` 上传至正式 PyPI，即使在后台删除该文件，`1.0.0` 也不能再次上传，只能递增版本号（如 `1.0.1`）重新发布。

首次配置发布流水线或大版本变更前，应先发布到独立沙盒索引 **TestPyPI**（`https://test.pypi.org/`）验证完整安装流程：

```sh
# 1. 上传 dist/* 到 TestPyPI（或通过下方 OIDC 工作流自动发布）
uv publish --publish-url https://test.pypi.org/legacy/

# 2. 在全新隔离环境从 TestPyPI 安装被测包，第三方依赖仍从正式 PyPI 解析
uv run --isolated --no-project \
  --default-index https://test.pypi.org/simple/ \
  --index https://pypi.org/simple/ \
  --with "acme-toolkit==1.0.0rc1" \
  python -c "import acme_toolkit; print(acme_toolkit.__version__)"
```

### OIDC Trusted Publishing（可信发布）

传统发布方式需要在 PyPI 后台生成长期有效的 `pypi-AgEI...` API Token，并存入本机 `~/.pypirc` 或 GitHub Repository Secrets，一旦泄露就需要紧急吊销与轮换。

PyPI 官方推荐的 **OIDC Trusted Publishing（可信发布）**无需保存长期静态密钥：

1. 在 PyPI / TestPyPI 项目的 **Publishing** 页面登记四项绑定信息：GitHub 拥有者、仓库名、工作流文件名（如 `release.yml`）以及 GitHub Environment 名称（如 `pypi`）；
2. Git Tag 触发发布 Job 时，Job 通过 `permissions: id-token: write` 向 GitHub OIDC 提供方申请一枚仅对当前运行有效的短时签名 JWT；
3. PyPI 校验该 JWT 声明与登记条件一致后，签发短时上传凭证完成发布。

以下 `.github/workflows/release.yml` 将构建与发布拆分为两个 Job，确保上传的是同一份经过构建与留存的产物，而不是在发布阶段重新构建：

```yaml
name: Release to PyPI

on:
  push:
    tags:
      - "v*.*.*"

permissions:
  contents: read

jobs:
  build:
    name: Build distribution archives
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv build
      - uses: actions/upload-artifact@v4
        with:
          name: release-dists
          path: dist/

  publish-pypi:
    name: Publish to PyPI via OIDC
    needs: [build]
    runs-on: ubuntu-latest
    # 建议在 GitHub Environments 为 pypi 环境配置 Required reviewers 人工审批
    environment:
      name: pypi
      url: https://pypi.org/p/acme-toolkit
    permissions:
      id-token: write
    steps:
      - uses: actions/download-artifact@v4
        with:
          name: release-dists
          path: dist/

      - name: Publish package distributions to PyPI
        uses: pypa/gh-action-pypi-publish@release/v1
        # 如需先发布到 TestPyPI，可在前置 Job 中传入：
        # with:
        #   repository-url: https://test.pypi.org/legacy/
```

## 容器化交付：多阶段 `Dockerfile` 与 `uv`

对于 Web API、后台 Worker 或数据处理服务，交付物通常是 OCI / Docker 镜像而非 PyPI 包。单阶段 `Dockerfile`（`FROM python:3.14` -> `COPY . .` -> `pip install .`）通常会带来三个问题：

1. **层缓存失效**：先 `COPY . .` 再安装依赖，修改任意一行源码或文档都会触发全量重装依赖；
2. **镜像体积大且包含多余工具**：完整版基础镜像常超过 `1 GB`，内含编译器、构建工具、下载缓存和开发测试依赖；
3. **默认以 `root` 运行**：容器内一旦发生命令注入，进程直接拥有 `root` 权限。

### 两阶段 `Dockerfile` 与 `uv` 模板

通过“先仅拷贝锁文件安装第三方生产依赖（`--no-install-project --no-dev`）+ 再拷贝源码安装项目本身 + 运行阶段仅拷贝 `.venv` 并切换非 `root` 用户”，可以同时解决缓存复用、镜像瘦身与权限隔离问题：

```dockerfile
# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 1: Builder —— 按锁文件安装生产依赖与项目本身
# ==============================================================================
FROM python:3.14-slim AS builder

# 直接从官方镜像拷贝静态编译的 uv 二进制
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /bin/

# UV_COMPILE_BYTECODE=1：构建期预编译 .pyc，加快容器启动
# UV_LINK_MODE=copy：在 BuildKit 缓存挂载跨文件系统时避免硬链接失败
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# 第 1 层（高复用缓存层）：仅拷贝元数据与锁文件，安装第三方生产依赖
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

# 第 2 层（频繁变动层）：拷贝项目源码并安装项目本身（非可编辑模式）
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ==============================================================================
# Stage 2: Runtime —— 仅保留运行环境的非 root 镜像
# ==============================================================================
FROM python:3.14-slim AS runtime

RUN groupadd --system --gid 10001 appgroup \
    && useradd --system --uid 10001 --gid appgroup --no-create-home appuser

WORKDIR /app

# 仅从 builder 拷贝成品 .venv，不含 uv、构建缓存与 dev 依赖
COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv

# 将虚拟环境置于 PATH 首位，关闭 stdout 缓冲并默认开启 faulthandler
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1

USER appuser

EXPOSE 8000

# 使用 exec 数组形式，确保应用进程作为 PID 1 直接接收 SIGTERM 信号
CMD ["acme-server", "--host", "0.0.0.0", "--port", "8000"]
```

### 配套 `.dockerignore` 清单

在项目根目录维护 `.dockerignore`，避免 `docker build` 把本地 `.venv`、Git 历史、缓存目录和本地 `.env` 密钥发送进构建上下文：

```gitignore
.git
.github
.venv
.mypy_cache
.pytest_cache
.ruff_cache
__pycache__
*.pyc
.env
.env.*
dist/
tests/
docs/
```

对比单阶段 `python:3.14` 镜像，两阶段构建配合 `.dockerignore` 后：只修改业务代码且依赖层命中缓存时可跳过依赖安装；剔除完整基础镜像、编译工具和开发依赖后，常见服务镜像体积可从约 `1.1 GB` 降至 `150–220 MB`；运行期以非 `root` 用户 `appuser` 执行并默认开启 `PYTHONFAULTHANDLER=1`。镜像构建完成后，应通过容器的实际入口启动并验证配置读取、健康检查与 `SIGTERM` 退出行为。

## 习题

??? question "习题 1：编写 Wheel 发布前质检函数 `validate_release_wheel`"

    在发版流水线中，需要对 `uv build` 生成的 `.whl` 做发布前自动检查。请仅使用 Python 标准库（`zipfile`、`csv`、`hashlib`、`base64`、`email.parser`）编写 `validate_release_wheel(whl_path: Path, expected_package: str) -> list[str]`，合规时返回空列表 `[]`，否则返回全部违规说明：

    1. 必须包含 `{expected_package}/py.typed`；
    2. 不得包含 `.env`、`.pem` 或 `tests/` 目录下的文件；
    3. `*.dist-info/METADATA` 必须同时包含 `Name`、`Version` 与 `Requires-Python`；
    4. `*.dist-info/RECORD` 记录的每个文件都必须存在，且大小与 PEP 427 SHA-256 摘要一致（文件被篡改时能检出）。

    并构造三份测试 Wheel（合规、文件内容被篡改、含 `.env` 与 `tests/` 且缺 `py.typed`）打印检查结果。

    ??? note "参考解答"

        ```python
        import base64
        import csv
        from email.parser import Parser
        import hashlib
        import io
        from pathlib import Path
        import tempfile
        import zipfile


        def _pep427_sha256(data: bytes) -> str:
            raw = hashlib.sha256(data).digest()
            return "sha256=" + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


        def validate_release_wheel(whl_path: Path, expected_package: str) -> list[str]:
            errors: list[str] = []
            with zipfile.ZipFile(whl_path, "r") as zf:
                names = set(zf.namelist())

                if f"{expected_package}/py.typed" not in names:
                    errors.append(f"缺少类型标记文件: {expected_package}/py.typed")

                for name in sorted(names):
                    parts = Path(name).parts
                    if name.endswith((".env", ".pem")) or ".env" in parts or "tests" in parts:
                        errors.append(f"包含禁止打包文件: {name}")

                dist_infos = {n.split("/")[0] for n in names if ".dist-info/" in n}
                if len(dist_infos) != 1:
                    errors.append("wheel 必须包含且仅包含一个 .dist-info 目录")
                    return errors
                dist_info = next(iter(dist_infos))

                meta = Parser().parsestr(zf.read(f"{dist_info}/METADATA").decode("utf-8"))
                for field in ("Name", "Version", "Requires-Python"):
                    if not meta.get(field):
                        errors.append(f"METADATA 缺少必需字段: {field}")

                record_name = f"{dist_info}/RECORD"
                record_text = zf.read(record_name).decode("utf-8")
                for rel_path, digest, size_str in csv.reader(io.StringIO(record_text)):
                    if rel_path == record_name:
                        continue
                    if rel_path not in names:
                        errors.append(f"RECORD 引用了缺失文件: {rel_path}")
                        continue
                    content = zf.read(rel_path)
                    if size_str and int(size_str) != len(content):
                        errors.append(f"文件长度不匹配: {rel_path}")
                    if digest and digest != _pep427_sha256(content):
                        errors.append(f"SHA-256 校验失败: {rel_path}")

            return errors


        def _make_wheel(
            path: Path,
            extra_files: dict[str, bytes] | None = None,
            tamper_init: bool = False,
            include_py_typed: bool = True,
        ) -> None:
            dist_info = "demo_pkg-1.0.0.dist-info"
            files: dict[str, bytes] = {
                "demo_pkg/__init__.py": b'__version__ = "1.0.0"\n',
                f"{dist_info}/METADATA": (
                    b"Metadata-Version: 2.3\n"
                    b"Name: demo-pkg\n"
                    b"Version: 1.0.0\n"
                    b"Requires-Python: >=3.12\n"
                ),
            }
            if include_py_typed:
                files["demo_pkg/py.typed"] = b""
            if extra_files:
                files.update(extra_files)

            buf = io.StringIO()
            writer = csv.writer(buf, lineterminator="\n")
            for rel, data in files.items():
                writer.writerow([rel, _pep427_sha256(data), str(len(data))])
            writer.writerow([f"{dist_info}/RECORD", "", ""])

            with zipfile.ZipFile(path, "w") as zf:
                for rel, data in files.items():
                    if tamper_init and rel == "demo_pkg/__init__.py":
                        data = b'__version__ = "9.9.9"\n'
                    zf.writestr(rel, data)
                zf.writestr(f"{dist_info}/RECORD", buf.getvalue().encode("utf-8"))


        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label, fname, kwargs in [
                ("合规", "demo_pkg-1.0.0-py3-none-any.whl", {}),
                ("篡改", "tampered-1.0.0-py3-none-any.whl", {"tamper_init": True}),
                (
                    "泄露+缺标记",
                    "leaky-1.0.0-py3-none-any.whl",
                    {
                        "extra_files": {"demo_pkg/.env": b"TOKEN=123", "tests/test_a.py": b""},
                        "include_py_typed": False,
                    },
                ),
            ]:
                p = root / fname
                _make_wheel(p, **kwargs)
                print(label, "->", validate_release_wheel(p, "demo_pkg"))
        ```

        输出：

        ```text
        合规 -> []
        篡改 -> ['SHA-256 校验失败: demo_pkg/__init__.py']
        泄露+缺标记 -> ['缺少类型标记文件: demo_pkg/py.typed', '包含禁止打包文件: demo_pkg/.env', '包含禁止打包文件: tests/test_a.py']
        ```

??? question "习题 2：编写 PEP 440 版本分类与 Wheel 文件名标签解析器"

    请仅使用标准库 `re` 编写 `parse_wheel_filename(filename: str) -> dict[str, object]`，解析 Wheel 文件名中的 `distribution`、`version`、`build_tag`（可选）、`python_tag`、`abi_tag`、`platform_tag`、`is_pure_python` 与 `is_prerelease`（含 `aN`、`bN`、`rcN` 或 `.devN`），并测试纯 Python 预发布包、平台原生正式包与带 `build_tag` 的 `abi3` 开发版。

    ??? note "参考解答"

        PEP 427 规定 Wheel 文件名末尾固定为三段 `-{python}-{abi}-{platform}.whl`；可选的 `build_tag` 位于 `version` 与 `python_tag` 之间，因此从右侧切出最后三段最为稳妥：

        ```python
        import re

        PEP440_RE = re.compile(
            r"^(?P<release>\d+(?:\.\d+)*)"
            r"(?P<pre>(?:a|b|rc)\d+)?"
            r"(?P<post>\.post\d+)?"
            r"(?P<dev>\.dev\d+)?$"
        )


        def parse_wheel_filename(filename: str) -> dict[str, object]:
            if not filename.endswith(".whl"):
                raise ValueError(f"不是合法 wheel 文件名: {filename}")
            parts = filename[:-4].split("-")
            if len(parts) not in (5, 6):
                raise ValueError(f"wheel 文件名段数非法: {filename}")

            dist, version = parts[0], parts[1]
            build_tag = parts[2] if len(parts) == 6 else None
            py_tag, abi_tag, plat_tag = parts[-3], parts[-2], parts[-1]

            ver_match = PEP440_RE.match(version)
            if ver_match is None:
                raise ValueError(f"版本号不符合 PEP 440 规范: {version}")

            return {
                "distribution": dist,
                "version": version,
                "build_tag": build_tag,
                "python_tag": py_tag,
                "abi_tag": abi_tag,
                "platform_tag": plat_tag,
                "is_pure_python": abi_tag == "none" and plat_tag == "any",
                "is_prerelease": bool(ver_match.group("pre") or ver_match.group("dev")),
            }


        for name in (
            "acme_toolkit-1.2.0rc1-py3-none-any.whl",
            "fast_json-2.4.1-cp313-cp313-manylinux_2_17_x86_64.whl",
            "rust_core-0.9.0.dev2-1-cp312-abi3-macosx_11_0_arm64.whl",
        ):
            print(parse_wheel_filename(name))
        ```

        输出：

        ```text
        {'distribution': 'acme_toolkit', 'version': '1.2.0rc1', 'build_tag': None, 'python_tag': 'py3', 'abi_tag': 'none', 'platform_tag': 'any', 'is_pure_python': True, 'is_prerelease': True}
        {'distribution': 'fast_json', 'version': '2.4.1', 'build_tag': None, 'python_tag': 'cp313', 'abi_tag': 'cp313', 'platform_tag': 'manylinux_2_17_x86_64', 'is_pure_python': False, 'is_prerelease': False}
        {'distribution': 'rust_core', 'version': '0.9.0.dev2', 'build_tag': '1', 'python_tag': 'cp312', 'abi_tag': 'abi3', 'platform_tag': 'macosx_11_0_arm64', 'is_pure_python': False, 'is_prerelease': True}
        ```

??? question "习题 3：诊断单阶段生产 `Dockerfile` 的四处工程缺陷"

    指出下面 5 行 `Dockerfile` 在缓存复用、镜像体积、安全权限与信号处理方面的四处问题，并说明修复方式：

    ```dockerfile
    FROM python:3.14
    WORKDIR /app
    COPY . .
    RUN pip install -r requirements.txt
    CMD uvicorn acme.main:app --host 0.0.0.0 --port 8000
    ```

    ??? note "参考解答"

        1. **层缓存失效**：在安装依赖之前执行 `COPY . .`，任意源码、测试或文档改动都会导致依赖安装层重建。应拆分为两阶段构建，在 Builder 阶段先只拷贝 `pyproject.toml` 与 `uv.lock`，执行 `uv sync --frozen --no-install-project --no-dev`，再拷贝 `src/` 安装项目本身。
        2. **镜像体积大且包含无关构建文件**：直接使用完整版 `python:3.14` 且未配 `.dockerignore`，会把编译器、开发头文件、`.git` 与 `.env` 一并带入镜像。应在 Runtime 阶段改用 `python:3.14-slim`，仅从 Builder 拷贝 `/app/.venv`，并配置 `.dockerignore`。
        3. **默认以 `root` 进程运行**：未创建普通系统用户，放大漏洞影响范围。应在 Runtime 阶段创建专用系统用户 `appuser`，拷贝文件时设置 `--chown=appuser:appuser`，并通过 `USER appuser` 降权运行。
        4. **Shell 形式 `CMD` 阻断停机信号**：`CMD uvicorn ...` 会通过 `/bin/sh -c` 启动子进程，容器编排发送的 `SIGTERM` 会落在 shell 上而非 `uvicorn`，导致无法平滑停机并最终被 `SIGKILL` 强制终止。应改为 exec 数组形式：`CMD ["uvicorn", "acme.main:app", "--host", "0.0.0.0", "--port", "8000"]`。

## 参考资料

- [Python Packaging User Guide (PyPA)](https://packaging.python.org/)
- [PEP 517 – A build-system independent format for source trees](https://peps.python.org/pep-0517/)
- [PEP 427 – The Wheel Binary Package Format 1.0](https://peps.python.org/pep-0427/)
- [PEP 440 – Version Identification and Dependency Specification](https://peps.python.org/pep-0440/)
- [PyPI — Trusted Publishers](https://docs.pypi.org/trusted-publishers/)
- [uv — Using uv in Docker](https://docs.astral.sh/uv/guides/integration/docker/)
