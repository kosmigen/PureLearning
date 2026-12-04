# 打包、分发与 CI/CD 自动化

写出通过全部单元测试的 Python 代码，只是工程旅程的半程；只有把代码稳定地打包为标准分发产物（`wheel` / `sdist`）或生产容器镜像，并让代码检查、跨平台测试、产物审计与版本发布全部自动化，你的项目才真正具备**可交付、可复现、低风险上线**的工业级能力。

现代 Python 打包与交付体系围绕三大支柱展开：**基于 PEP 517/518 的声明式隔离构建**、**零长期密钥的 OIDC 可信发布（Trusted Publishing）**，以及**面向生产服务的多阶段 `uv` Docker 容器镜像构建**。

```mermaid
flowchart LR
    A["Git Push / PR\n代码与锁文件提交"] --> B["CI 快速门禁\nRuff lint + format\nmypy / Pyright"]
    B --> C["跨平台矩阵测试\nLinux / macOS / Windows\nPython 3.12 / 3.13 / 3.14"]
    C --> D["PEP 517 隔离构建\nuv build -> sdist + wheel\n包内容审计 + 仓外冒烟测试"]
    D --> E["Git Tag 触发发布\nTestPyPI 预演\nOIDC Trusted Publishing -> PyPI"]
    D --> F["服务容器交付\n两阶段 Dockerfile + uv\n轻量 slim + 非 root 运行"]
```

---

## 现代 PEP 517 / PEP 518 构建体系与后端选型

### 告别 `python setup.py install` 的不安全历史

在旧时代，Python 打包高度依赖根目录的 `setup.py` 脚本——用户甚至需要手动执行 `python setup.py install` 或 `python setup.py sdist bdist_wheel`。这种做法存在四大工程硬伤：

1. **隐式执行任意代码**：想读取包名和版本号都必须先运行用户的 `setup.py` Python 脚本，极易引入安全风险或受本地环境副作用干扰；
2. **构建依赖“鸡生蛋”死循环**：如果 `setup.py` 顶部写了 `import cython` 或 `import numpy`，用户安装前本机根本还没装这些构建依赖，直接报错中断；
3. **污染当前环境**：`setup.py install` 绕过现代包管理器的元数据追踪（生成老旧的 `.egg`），难以干净卸载与升级；
4. **锁死单一工具**：把构建前端（用户调用的命令）和构建后端（实际打包的引擎）硬耦合在 `setuptools` 一家身上。

现代 Python 通过两项核心标准彻底终结了上述乱象：

- **PEP 518**：规定在 `pyproject.toml` 的 `[build-system]` 中用纯声明式 TOML 列出**构建时依赖（`requires`）**，构建工具会先创建一个干净的隔离虚拟环境装好这些构建依赖，再开始构建；
- **PEP 517**：把打包拆分为**构建前端**（如 `uv build`、`python -m build`、`pip`）与**构建后端**（如 `hatchling`、`uv_build`、`maturin`），两者只通过标准钩子接口（`build_wheel`、`build_sdist`）通信。从此无论底层是纯 Python、Rust 还是 C++ 项目，外部构建和安装命令永远统一！

### 主流构建后端选型对比

| 构建后端 | 适用项目类型 | `[build-system]` 配置特点与优势 | 典型代表项目 |
| :--- | :--- | :--- | :--- |
| **`hatchling`** | **纯 Python 项目（现代首选）** | 零样板配置、严格遵循 PEP 621、原生支持 `src/` 布局与灵活文件包含规则，社区生态极成熟 | FastAPI 生态、HTTPX、大量现代纯 Python 库 |
| **`uv_build`** | **纯 Python 项目（极速原生首选）** | Astral 官方推出的 `uv` 原生 Rust 构建后端，毫秒级打包、默认强制契合 `src/` 规范、零额外依赖 | 现代 `uv init --lib` 新建的纯 Python 库 |
| **`setuptools`** | 传统通用项目 / 简单 C 扩展 | 历史最悠久、兼容旧 `setup.py` 迁移与基础 `Extension` 编译，配置项较多 | 存量老牌库与传统插件 |
| **`maturin`** | **Rust / PyO3 混合扩展** | 无缝桥接 `Cargo.toml` 与 `pyproject.toml`，一键交叉编译各平台二进制 wheel | Pydantic Core、Ruff、Polars、Cryptography |
| **`scikit-build-core`** | **C / C++（CMake 驱动）扩展** | 现代替代老旧 `scikit-build`，深度集成 CMake、Ninja 与跨平台编译工具链 | OpenCV 相关扩展、高性能 C++ 绑定 |
| **`meson-python`** | **C / C++ / Fortran / Cython 科学计算** | 基于 Meson 构建系统，支持复杂原生库与增量编译，已成为科学计算基石 | NumPy、SciPy、pandas |

纯 Python 库最典型的声明式 `pyproject.toml` 构建配置（以 `hatchling` 为例）：

```toml
[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[project]
name = "acme-toolkit"
version = "1.2.0"
description = "生产级数据处理工具包"
readme = "README.md"
requires-python = ">=3.12"
dependencies = ["httpx>=0.28,<1.0"]

[project.scripts]
acme = "acme_toolkit.cli:main"

[tool.hatch.build.targets.wheel]
packages = ["src/acme_toolkit"]
```

---

## 两种标准分发产物深度解剖：`sdist` 与 `wheel`

执行构建命令后，`dist/` 目录下通常会同时产出两类互补的标准分发文件：**源码分发包（`sdist`）**与**预构建分发包（`wheel`）**。

| 维度 | 源码分发包（`sdist`, `.tar.gz`） | 预构建分发包（`wheel`, `.whl`） |
| :--- | :--- | :--- |
| **底层格式** | 标准 gzip 压缩的 tar 归档包 | 遵循 **PEP 427** 规范的标准 **ZIP 压缩包** |
| **包含内容** | 源码、`pyproject.toml`、`README`、`LICENSE`、测试文件、原始 C/Rust 源码与 `PKG-INFO` | 编译/整理好的可导入包目录、静态资产、以及标准 **`*.dist-info/`** 元数据目录 |
| **安装过程** | **需要拉起构建后端**：创建临时构建环境 -> 执行构建生成 wheel -> 若含原生扩展还需本机 C/Rust 编译器 | **绝不执行任何构建脚本**：直接校验 `RECORD` 哈希并毫秒级解压到 `site-packages/`，自动生成 CLI 启动脚本 |
| **核心价值** | 开源合规审计、Linux 发行版重打包、罕见 CPU 架构下的源码编译兜底 | 99% 用户的日常默认安装形态——极速、安全、确定性高 |

### 深度解剖 `.whl` 内部结构与 `*.dist-info/`

把任意一个 `.whl` 文件后缀改成 `.zip` 解压，你会看到一个极其清爽的标准结构：

```text
acme_toolkit-1.2.0-py3-none-any.whl
├── acme_toolkit/
│   ├── __init__.py
│   ├── cli.py
│   └── py.typed                        # PEP 561 类型检查标记文件
└── acme_toolkit-1.2.0.dist-info/
    ├── METADATA                        # 核心包元数据（Name/Version/Requires-Dist 等，RFC 822 格式）
    ├── WHEEL                           # Wheel 格式版本、生成器标识、Root-Is-Purelib 与 Tag
    ├── entry_points.txt                # 控制台命令映射，如 [console_scripts] acme = acme_toolkit.cli:main
    ├── licenses/LICENSE                # 许可证文本（PEP 639）
    └── RECORD                          # 归档内每个文件的路径、sha256=<base64url> 校验和与字节数
```

其中 **`RECORD`** 是保障分发完整性与干净卸载的关键：每一行格式为 `相对路径,sha256=<urlsafe-base64无等号摘要>,文件字节数`（`RECORD` 文件自身那一行后两列留空，避免循环哈希）。安装器在解压后会逐一核对摘要，卸载时则严格按 `RECORD` 清单删光所有文件不留残留。

### 解析 Wheel 文件名标签规范（PEP 425）

Wheel 的文件名不是随意命名的，而是由连字符分隔的精确兼容性标签（Tag）：

```text
{distribution}-{version}(-{build tag})?-{python tag}-{abi tag}-{platform tag}.whl
```

对比两种最常见的 Wheel 文件名：

| Wheel 文件名示例 | `python` | `abi` | `platform` | 含义解读 |
| :--- | :--- | :--- | :--- | :--- |
| `acme_toolkit-1.2.0-py3-none-any.whl` | `py3` | `none` | `any` | **纯 Python 通用包**：不绑定 CPython ABI，也不区分操作系统或 CPU 架构，一次构建全平台通吃 |
| `fast_ext-2.1.0-cp313-cp313-manylinux_2_17_x86_64.whl` | `cp313` | `cp313` | `manylinux_2_17_x86_64` | **平台编译扩展包**：专为 CPython 3.13、Linux x86_64（兼容 glibc 2.17+）编译的原生二进制包 |
| `rust_ext-0.9.0-cp312-abi3-macosx_11_0_arm64.whl` | `cp312` | `abi3` | `macosx_11_0_arm64` | **Stable ABI 扩展包**：基于 Limited C API（`abi3`），一份 wheel 兼容 Python 3.12 及之后所有 3.x 小版本（Apple Silicon macOS） |

下面的可运行 Python 脚本使用纯标准库（`zipfile`、`email.parser`、`hashlib`、`base64`）在临时目录构造一个合规的最小 `.whl` 包，然后像安装器一样解析其文件名 Tag、`METADATA` 并全量核验 `RECORD` 的 SHA-256 哈希：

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
    """按 PEP 427 规范计算 RECORD 的 sha256=<urlsafe-base64-no-pad> 摘要。"""
    digest = hashlib.sha256(data).digest()
    encoded = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return f"sha256={encoded}"


def build_minimal_wheel(target_dir: Path) -> Path:
    """仅用标准库生成一个符合 PEP 427 结构的最小纯 Python wheel。"""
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
    writer.writerow([record_path, "", ""])  # RECORD 自身不写哈希与大小

    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in files.items():
            zf.writestr(rel_path, content)
        zf.writestr(record_path, record_buf.getvalue().encode("utf-8"))
    return whl_path


def verify_wheel_integrity(whl_path: Path) -> dict[str, object]:
    """解析 wheel 文件名标签、METADATA 元数据并全量校验 RECORD 哈希。"""
    parts = whl_path.stem.split("-")
    dist, ver, py_tag, abi_tag, plat_tag = parts[0], parts[1], parts[-3], parts[-2], parts[-1]

    with zipfile.ZipFile(whl_path, "r") as zf:
        names = zf.namelist()
        dist_info_dir = next(n.split("/")[0] for n in names if ".dist-info/" in n)

        # 1. 解析 METADATA（兼容 RFC 822 头部格式）
        meta_text = zf.read(f"{dist_info_dir}/METADATA").decode("utf-8")
        meta = Parser().parsestr(meta_text)

        # 2. 逐条核验 RECORD 里的文件大小与 SHA-256 校验和
        record_text = zf.read(f"{dist_info_dir}/RECORD").decode("utf-8")
        checked_files = 0
        for rel_path, digest, size_str in csv.reader(io.StringIO(record_text)):
            if rel_path == f"{dist_info_dir}/RECORD":
                assert digest == "" and size_str == ""
                continue
            raw = zf.read(rel_path)
            assert int(size_str) == len(raw)
            assert digest == sha256_record_digest(raw)
            checked_files += 1

    return {
        "distribution": dist,
        "version": ver,
        "is_pure_py3": (py_tag, abi_tag, plat_tag) == ("py3", "none", "any"),
        "requires_dist": meta.get_all("Requires-Dist", []),
        "checked_files": checked_files,
    }


with tempfile.TemporaryDirectory() as tmp:
    wheel_file = build_minimal_wheel(Path(tmp))
    report = verify_wheel_integrity(wheel_file)
    assert report["distribution"] == "acme_toolkit"
    assert report["version"] == "1.2.0"
    assert report["is_pure_py3"] is True
    assert report["requires_dist"] == ["httpx>=0.28,<1.0"]
    assert report["checked_files"] == 5
```

---

## 本地构建与隔离冒烟测试工作流

发版事故中排名第一的“冤案”，不是代码有 Bug，而是**打包清单出错**：比如忘了把 `py.typed` 或模板文件打进 wheel 导致用户安装后 `FileNotFoundError`，或者一不小心把本地的 `.env` 密钥文件、`.sqlite` 测试数据库打包上传到了公开 PyPI！

每次发布前，务必严格执行以下**三步本地校验流水线**：

### 第一步：隔离构建 `dist/` 产物

```sh
# 清理旧构建产物，避免误上传历史版本残留
rm -rf dist/

# 使用 uv 在隔离构建环境中同时生成 sdist (.tar.gz) 和 wheel (.whl)
uv build
# 若项目未使用 uv，也可用 PyPA 官方构建前端：python -m build
```

### 第二步：用 `zipfile` / `tarfile` 审计包内文件清单

养成在发版脚本或 CI 中**自动扫描 `.whl` 与 `.tar.gz` 内部文件清单**的习惯，既检查“必需资产是否齐全”（如 `py.typed`、静态模板），也拦截“绝对禁止泄露的敏感/垃圾文件”（如 `.env`、`.pem`、`.pyc`、`__pycache__`、`tests/` 误入 wheel）。

```python
import io
from pathlib import Path
import tarfile
import tempfile
import zipfile

FORBIDDEN_PATTERNS = (".env", ".pem", ".key", ".git/", "__pycache__/", ".DS_Store")


def audit_archive_members(archive_path: Path, required_suffixes: tuple[str, ...] = ()) -> list[str]:
    """同时支持审计 .whl (zip) 与 .tar.gz (sdist) 的成员清单，返回问题列表。"""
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
            issues.append(f"检测到禁止打包的敏感/垃圾文件: {member}")

    for suffix in required_suffixes:
        if not any(m.endswith(suffix) for m in members):
            issues.append(f"缺失必需的包内资产文件: *{suffix}")

    return issues


with tempfile.TemporaryDirectory() as tmp:
    tmp_dir = Path(tmp)

    # 1. 构造一个合规的 .tar.gz sdist（包含 pyproject.toml 与 py.typed）
    good_sdist = tmp_dir / "acme_toolkit-1.2.0.tar.gz"
    with tarfile.open(good_sdist, "w:gz") as tf:
        for rel in ("acme_toolkit-1.2.0/pyproject.toml", "acme_toolkit-1.2.0/src/acme_toolkit/py.typed"):
            info = tarfile.TarInfo(name=rel)
            info.size = 0
            tf.addfile(info, io.BytesIO(b""))

    assert audit_archive_members(good_sdist, required_suffixes=("py.typed",)) == []

    # 2. 构造一个误打包了 .env 且漏掉 py.typed 的违规 wheel
    bad_whl = tmp_dir / "bad-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(bad_whl, "w") as zf:
        zf.writestr("acme_toolkit/__init__.py", b"")
        zf.writestr("acme_toolkit/.env", b"SECRET_KEY=leaked")

    bad_issues = audit_archive_members(bad_whl, required_suffixes=("py.typed",))
    assert len(bad_issues) == 2
    assert any(".env" in msg for msg in bad_issues)
    assert any("py.typed" in msg for msg in bad_issues)
```

### 第三步：在仓库外部的干净虚拟环境中运行冒烟测试

!!! warning "绝不要在项目根目录直接运行导入测试！"

    如果你在项目根目录执行 `python -c "import acme_toolkit"`，Python 很容易直接加载本地工作区目录或可编辑安装（`-e .`）的源码，**完全掩盖掉“漏打包文件”或“漏写 `dependencies`”的致命缺陷**！

正确做法是切换工作目录到仓库外部（如 `/tmp`），从零安装刚刚构建出来的 `.whl` 文件并执行导入、版本读取、包内资源加载与 CLI 命令冒烟测试：

```sh
# 方式 A：利用 uv --isolated --no-project 在临时隔离环境中直接安装刚打出的 wheel
WHEEL_PATH="$(realpath dist/*.whl)"
(
  cd /tmp
  uv run --isolated --no-project --with "$WHEEL_PATH" \
    python -c "import acme_toolkit; print(acme_toolkit.__file__, acme_toolkit.__version__)"
  uv run --isolated --no-project --with "$WHEEL_PATH" acme --help
)

# 方式 B：标准库 venv 纯净环境冒烟测试
python -m venv /tmp/smoke-venv
/tmp/smoke-venv/bin/pip install --no-cache-dir dist/*.whl
(cd /tmp && /tmp/smoke-venv/bin/python -c "import acme_toolkit; print(acme_toolkit.__file__)")
(cd /tmp && /tmp/smoke-venv/bin/acme --help)
rm -rf /tmp/smoke-venv
```

---

## 持续集成（CI）工作流设计：GitHub Actions 实战模板

一个成熟的 Python CI 流水线遵循三大设计原则：

1. **快速失败（Fast-Fail）**：把毫秒级完成的 `ruff check`、`ruff format --check` 与静态类型检查放进独立前置/并行 Job，格式或类型出错 15 秒内立即标红，不白白消耗昂贵的 macOS/Windows 测试机分钟数；
2. **多平台与多版本矩阵（Matrix）**：覆盖 `ubuntu-latest`、`macos-latest`、`windows-latest` 以及项目声明支持的 Python 版本（`3.12`、`3.13`、`3.14`），提前暴露路径分隔符、文件编码（Windows 默认非 UTF-8）与新版本兼容问题；
3. **验证真正要交付的产物**：CI 不止跑 `pytest`，还要执行 `uv build` 并在仓外干净环境中安装验证生成的 `.whl`。

以下是一份可直接落地参考的 `.github/workflows/ci.yml` 生产模板：

```yaml
name: CI

on:
  push:
    branches: ["main"]
  pull_request:

# 同一 PR 有新提交时自动取消正在跑的旧流水线，节省 runner 资源
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

# 最小权限原则：默认仅赋予仓库只读权限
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
        # 可按需排除冗余组合以控制 CI 成本，例如仅在 Linux 跑全版本，macOS/Windows 跑最新稳定版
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

---

## 安全发布至 TestPyPI 与 PyPI

### 版本号规范（PEP 440）与 Git Tag 驱动发布

PyPI 强制要求所有发行版版本号严格遵循 **PEP 440**（与前端常见的 SemVer 非常接近，但在预发布后缀上没有连字符）：

| 版本阶段 | 语义化版本习惯 | **合法 PEP 440 写法** | 安装器默认行为 |
| :--- | :--- | :--- | :--- |
| **正式发布（Final）** | `1.0.0` | `1.0.0` | 默认安装 |
| **Alpha 内部预览** | `1.0.0-alpha.1` | `1.0.0a1` | 默认忽略，需显式 `--pre` 或指定精确版本 |
| **Beta 公开测试** | `1.0.0-beta.2` | `1.0.0b2` | 默认忽略 |
| **发布候选（Release Candidate）** | `1.0.0-rc.1` | `1.0.0rc1` | 默认忽略，适合正式版前最后一轮真实用户验证 |
| **开发快照（Dev）** | — | `1.0.0.dev3` | 默认忽略 |
| **打包元数据热修（Post）** | — | `1.0.0.post1` | 仅用于修复 README/打包元数据（不改代码逻辑） |

工程中推荐采用 **Git Tag 驱动发布**：更新 `pyproject.toml` 中的 `version`（或配合 `hatch-vcs` 从 Git Tag 自动推导单一版本号），合并 PR 后推送带前缀的标签 `git tag v1.0.0 && git push origin v1.0.0`，由 CI 自动完成构建、校验与发布，杜绝开发者在个人笔记本上随手打包上传“脏工作区代码”。

### 先发 TestPyPI 演练验证

!!! warning "PyPI 版本号具有永久不可变性"

    一旦某个版本（例如 `1.0.0`）上传到正式 PyPI，即使你立即在网页后台删除该文件，**`1.0.0` 这个版本号也永远无法再次重新上传**！只能递增版本号（如 `1.0.1`）重发。

因此首次配置发布流程或大版本改动时，务必先发布到独立的沙盒环境 **TestPyPI**（`https://test.pypi.org/`）完整演练：

```sh
# 1. 发布 dist/* 到 TestPyPI（或通过下文的 GitHub Actions OIDC 自动触发）
uv publish --publish-url https://test.pypi.org/legacy/

# 2. 在全新隔离环境验证从 TestPyPI 安装（同时指定正式 PyPI 拉取第三方依赖）
uv run --isolated --no-project \
  --default-index https://test.pypi.org/simple/ \
  --index https://pypi.org/simple/ \
  --with "acme-toolkit==1.0.0rc1" \
  python -c "import acme_toolkit; print(acme_toolkit.__version__)"
```

### OIDC Trusted Publishing（可信发布）：彻底告别长效 API Token

传统的发布流程要求你在 PyPI 后台生成一串长期有效的 `pypi-AgEI...` API Token，再复制粘贴进本机 `~/.pypirc` 或 GitHub Repository Secrets。一旦员工离职、日志误打印或配置泄露，攻击者就能直接向你的热门开源库投毒！

**OIDC Trusted Publishing（PyPI 官方推荐的可信发布机制）**彻底消除了长期静态密钥：

1. 你在 PyPI / TestPyPI 网页后台的 **Publishing** 设置中登记四个绑定条件：**GitHub 仓库拥有者、仓库名、工作流文件名（如 `release.yml`）、GitHub Environment 名称（如 `pypi`）**；
2. 当 Git Tag 触发 GitHub Actions 发布 Job 时，Job 通过 `permissions: id-token: write` 向 GitHub OIDC 提供方申请一枚**仅存活几分钟、只对当前这次运行有效的临时签名 JWT 令牌**；
3. PyPI 核验该 JWT 的签发身份与预设的仓库/工作流/保护环境完全匹配后，直接签发短时上传凭证并完成发布——**整个仓库里不需要存放任何 `PYPI_API_TOKEN` Secret，也不再存在 `~/.pypirc`！**

以下是一份完整的 `.github/workflows/release.yml` 自动化可信发布模板（包含隔离构建、先发 TestPyPI 或直接受保护环境审批发布 PyPI）：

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
    # 配合 GitHub Environments 设置人工审批保护（Required reviewers）更安全
    environment:
      name: pypi
      url: https://pypi.org/p/acme-toolkit
    permissions:
      id-token: write  # OIDC Trusted Publishing 唯一必需权限，无需任何 API Token Secret！
    steps:
      - uses: actions/download-artifact@v4
        with:
          name: release-dists
          path: dist/

      - name: Publish package distributions to PyPI
        uses: pypa/gh-action-pypi-publish@release/v1
        # 如需先发布到 TestPyPI，只需在另一 Job 中传入：
        # with:
        #   repository-url: https://test.pypi.org/legacy/
```

---

## 生产服务容器化打包：多阶段 Docker 构建 + `uv` 最佳实践

如果你开发的是 Web API、后台 Worker 或数据处理服务，最终交付物通常不是 PyPI 库，而是 **Docker / OCI 容器镜像**。

新手写的单阶段 `Dockerfile`（`FROM python:3.14` -> `COPY . .` -> `pip install .`）通常会同时踩中三个生产大坑：

1. **层缓存彻底失效**：把 `COPY . .` 写在安装依赖之前，哪怕你只改了一行注释，整个依赖安装层也要重新下载编译，CI 构建耗时从 10 秒暴涨到 5 分钟；
2. **镜像臃肿且攻击面大**：完整镜像动辄 1GB+，里面塞满了 `gcc`、构建工具、`uv` 缓存与开发测试依赖；
3. **默认 `root` 运行**：一旦应用存在漏洞被注入命令，容器内直接就是 `root` 权限。

### 现代两阶段 `Dockerfile` + `uv` 黄金模板

核心优化秘诀在于**“依赖层与代码层分离（`--no-install-project`）+ 多阶段剥离运行环境 + 非 root 用户执行”**：

```dockerfile
# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 1: Builder — 负责按锁文件解析、编译安装依赖与打包项目虚拟环境
# ==============================================================================
FROM python:3.14-slim AS builder

# 从官方镜像直接拷贝静态编译的 uv 二进制，零额外安装开销
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /bin/

# UV_COMPILE_BYTECODE=1：构建期提前编译 .pyc，显著加快容器冷启动速度
# UV_LINK_MODE=copy：在挂载缓存与跨文件系统场景下避免硬链接报错
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# 第 1 层（高复用缓存层）：仅先拷贝元数据与锁文件，安装纯第三方生产依赖！
# 只要 pyproject.toml 和 uv.lock 没变，改一万次业务代码都会瞬间命中 Docker 缓存！
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

# 第 2 层（频繁变动层）：再拷贝项目源码与 README，安装项目本身（非可编辑模式更干净）
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ==============================================================================
# Stage 2: Runtime — 极简、无构建工具、非 root 用户的线上运行镜像
# ==============================================================================
FROM python:3.14-slim AS runtime

# 1. 创建无登录权限的专用非 root 系统用户与组
RUN groupadd --system --gid 10001 appgroup \
    && useradd --system --uid 10001 --gid appgroup --no-create-home appuser

WORKDIR /app

# 2. 仅从 builder 拷贝成品 .venv（彻底剥离 uv、缓存、源码构建残留与 dev 依赖）
COPY --from=builder --chown=appuser:appuser /app/.venv /app/.venv

# 3. 将虚拟环境 bin 目录置顶到 PATH，关闭 stdout 缓冲确保容器日志实时可见
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1

# 4. 切换为非 root 用户运行
USER appuser

EXPOSE 8000

# 5. 使用 exec 列表形式作为入口，确保应用进程为 PID 1 并能正确接收 SIGTERM 优雅停机
CMD ["acme-server", "--host", "0.0.0.0", "--port", "8000"]
```

### 配套 `.dockerignore` 防护清单

别忘了在项目根目录维护一份严格的 `.dockerignore`，避免 `docker build` 把本地几百 MB 的 `.venv`、Git 历史和本地 `.env` 密钥发送给 Docker Daemon：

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

!!! tip "两阶段镜像的收益有多大？"

    对比单阶段 `python:3.14` 镜像，上述两阶段 + `uv --no-install-project --no-dev` 方案通常能带来三项立竿见影的提升：

    - **增量构建时间**：仅修改业务代码时，由于依赖层 100% 命中缓存，重新构建通常只需 **2–5 秒**；
    - **镜像体积**：剔除完整基础包、编译工具链、`uv` 与 `dev` 测试依赖后，生产镜像往往从 `1.1 GB` 压缩至 **`150–220 MB`**；
    - **安全合规**：镜像中既无构建器也无明文密钥，运行期默认启用 `PYTHONFAULTHANDLER=1` 且以非 root `appuser` 隔离运行。

---

## 练习与实战

### 练习 1：编写 Wheel 发行版发布前自动化质检工具

在发版流水线中，我们需要对 `uv build` 产出的 `.whl` 包执行发布前自动门禁校验。请仅使用 Python 标准库（`zipfile`、`csv`、`hashlib`、`base64`、`email.parser`）编写函数 `validate_release_wheel(whl_path: Path, expected_package: str) -> list[str]`，检查以下 4 项规则并返回所有违规提示（合规时返回空列表 `[]`）：

1. 包内必须包含 `{expected_package}/py.typed` 文件；
2. 包内绝对禁止出现 `.env`、`.pem` 或 `tests/` 目录下的任何文件；
3. `*.dist-info/METADATA` 中必须同时包含 `Name`、`Version` 与 `Requires-Python` 三个字段；
4. `*.dist-info/RECORD` 中记录的每一个文件都必须真实存在且 SHA-256 哈希值与文件内容完全一致（若发生内容篡改必须检测出错误）。

编写测试用例分别验证：合规 wheel 通过校验、被篡改文件内容的 wheel 触发哈希校验失败、含 `.env` 与缺失 `py.typed` 的 wheel 触发对应告警。

??? success "点击查看答案与解析"

    **核心思路**：通过 `zipfile.ZipFile` 读取所有归档成员，先做安全黑名单与必需资产白名单扫描，再解析 `*.dist-info/METADATA` 验证核心元数据字段，最后读取 `*.dist-info/RECORD` 并重新计算每个文件的 PEP 427 `sha256=<urlsafe-base64>` 摘要，精准捕获任何漏打包、密钥泄露或篡改问题。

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

            # 1. 检查 py.typed
            if f"{expected_package}/py.typed" not in names:
                errors.append(f"缺少类型标记文件: {expected_package}/py.typed")

            # 2. 拦截敏感文件与测试目录
            for name in sorted(names):
                parts = Path(name).parts
                if name.endswith((".env", ".pem")) or ".env" in parts or "tests" in parts:
                    errors.append(f"检测到禁止打包文件: {name}")

            # 定位 *.dist-info/
            dist_infos = {n.split("/")[0] for n in names if ".dist-info/" in n}
            if len(dist_infos) != 1:
                errors.append("wheel 必须包含且仅包含一个 .dist-info 目录")
                return errors
            dist_info = next(iter(dist_infos))

            # 3. 校验 METADATA 必需字段
            meta = Parser().parsestr(zf.read(f"{dist_info}/METADATA").decode("utf-8"))
            for field in ("Name", "Version", "Requires-Python"):
                if not meta.get(field):
                    errors.append(f"METADATA 缺少必需字段: {field}")

            # 4. 校验 RECORD 完整性与 SHA-256 哈希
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
                    errors.append(f"SHA-256 校验失败（文件可能已被篡改）: {rel_path}")

        return errors


    def _make_wheel(path: Path, extra_files: dict[str, bytes] | None = None, tamper_init: bool = False, include_py_typed: bool = True) -> None:
        dist_info = "demo_pkg-1.0.0.dist-info"
        files: dict[str, bytes] = {
            "demo_pkg/__init__.py": b'__version__ = "1.0.0"\n',
            f"{dist_info}/METADATA": b"Metadata-Version: 2.3\nName: demo-pkg\nVersion: 1.0.0\nRequires-Python: >=3.12\n",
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
                    data = b'__version__ = "9.9.9"\n'  # 写入被篡改内容但 RECORD 保持旧哈希
                zf.writestr(rel, data)
            zf.writestr(f"{dist_info}/RECORD", buf.getvalue().encode("utf-8"))


    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        ok_whl = root / "demo_pkg-1.0.0-py3-none-any.whl"
        _make_wheel(ok_whl)
        assert validate_release_wheel(ok_whl, "demo_pkg") == []

        tampered_whl = root / "tampered-1.0.0-py3-none-any.whl"
        _make_wheel(tampered_whl, tamper_init=True)
        tamper_errors = validate_release_wheel(tampered_whl, "demo_pkg")
        assert any("SHA-256" in err for err in tamper_errors)

        leaky_whl = root / "leaky-1.0.0-py3-none-any.whl"
        _make_wheel(leaky_whl, extra_files={"demo_pkg/.env": b"TOKEN=123", "tests/test_a.py": b""}, include_py_typed=False)
        leaky_errors = validate_release_wheel(leaky_whl, "demo_pkg")
        assert len(leaky_errors) == 3
    ```

### 练习 2：编写 PEP 440 版本分类与 Wheel 文件名标签解析器

在自动化发布网关中，脚本需要根据构建出的 `.whl` 文件名自动决策：

1. 该产物是**纯 Python 通用包**（`py3-none-any`），还是**平台编译二进制包**（如 `cp313-cp313-manylinux_...` 或 `abi3`）？
2. 该版本号是否属于**预发布版本**（含 `aN`、`bN`、`rcN` 或 `.devN`，应先发 TestPyPI 或标注为 GitHub Pre-release）？

请仅用标准库 `re` 编写函数 `parse_wheel_filename(filename: str) -> dict[str, object]`，解析文件名中的 `distribution`、`version`、`python_tag`、`abi_tag`、`platform_tag`、`is_pure_python` 与 `is_prerelease`，并验证各类典型 Wheel 文件名。

??? success "点击查看答案与解析"

    **核心思路**：PEP 427 规定 wheel 文件名末尾永远是固定三段标签 `-{python}-{abi}-{platform}.whl`（如果存在可选 `build_tag`，它位于 `version` 和 `python_tag` 之间，因此从右侧切分后三位最稳妥）。PEP 440 预发布版本匹配 `(?:a|b|rc)\d+|\.dev\d+`。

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

        is_prerelease = bool(ver_match.group("pre") or ver_match.group("dev"))
        is_pure_python = abi_tag == "none" and plat_tag == "any"

        return {
            "distribution": dist,
            "version": version,
            "build_tag": build_tag,
            "python_tag": py_tag,
            "abi_tag": abi_tag,
            "platform_tag": plat_tag,
            "is_pure_python": is_pure_python,
            "is_prerelease": is_prerelease,
        }


    pure_rc = parse_wheel_filename("acme_toolkit-1.2.0rc1-py3-none-any.whl")
    assert pure_rc["is_pure_python"] is True
    assert pure_rc["is_prerelease"] is True

    native_final = parse_wheel_filename("fast_json-2.4.1-cp313-cp313-manylinux_2_17_x86_64.whl")
    assert native_final["is_pure_python"] is False
    assert native_final["is_prerelease"] is False

    abi3_dev = parse_wheel_filename("rust_core-0.9.0.dev2-1-cp312-abi3-macosx_11_0_arm64.whl")
    assert abi3_dev["build_tag"] == "1"
    assert abi3_dev["abi_tag"] == "abi3"
    assert abi3_dev["is_prerelease"] is True
    ```

### 练习 3：重构存在三大隐患的生产服务 `Dockerfile`

下面是一份常见的新手 `Dockerfile`，请指出其中存在的 **4 个典型工程缺陷**（涉及构建缓存、安全权限、镜像体积与进程信号），并写出修复要点：

```dockerfile
FROM python:3.14
WORKDIR /app
COPY . .
RUN pip install -r requirements.txt
CMD uvicorn acme.main:app --host 0.0.0.0 --port 8000
```

??? success "点击查看答案与解析"

    这份 5 行 `Dockerfile` 踩中了容器化部署的四大经典雷区：

    1. **Docker 层缓存全面失效**：先执行 `COPY . .` 再安装依赖，导致任意一行源码、README 或测试文件变动都会破坏缓存、强制重新下载安装所有依赖。**修复**：改用两阶段构建，Builder 阶段先仅拷贝 `pyproject.toml` 和 `uv.lock`，执行 `uv sync --frozen --no-install-project --no-dev` 锁住高复用依赖缓存层，之后再拷贝 `src/` 安装项目本身。
    2. **基础镜像臃肿且把构建工具带入线上**：直接使用完整版 `python:3.14`（含大量编译工具和开发头文件）而非多阶段 + `python:3.14-slim`，同时也没有过滤 `.git`、`.env` 和开发测试依赖。**修复**：Runtime 阶段切换到干净的 `python:3.14-slim`，仅从 Builder 拷贝 `/app/.venv`，并配齐 `.dockerignore`。
    3. **默认以 `root` 用户运行应用**：容器内默认 UID 为 `0`，显著放大潜在安全漏洞的破坏半径。**修复**：在 Runtime 阶段创建无登录权限的系统用户 `appuser`，拷贝文件时设置 `--chown=appuser:appuser`，并通过 `USER appuser` 降权运行。
    4. **使用 Shell 形式 `CMD` 导致信号转发失效**：`CMD uvicorn ...` 会由 `/bin/sh -c` 启动子进程，Kubernetes / Docker 发送的 `SIGTERM` 优雅停机信号落到 shell 上而不是 Python 进程，导致停机必等 10 秒后被 `SIGKILL` 强杀。**修复**：改用 exec JSON 数组形式 `CMD ["uvicorn", "acme.main:app", "--host", "0.0.0.0", "--port", "8000"]`。
