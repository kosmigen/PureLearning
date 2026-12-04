# 本章导读

能写出跑通逻辑的 200 行脚本，与能够长期维护、多人协作、零事故发布一个 20,000 行生产级 Python 项目，中间隔着一道名为**软件工程化（Software Engineering）**的鸿沟。

如果说第一章 [Python 语言](../01-language/overview.md) 关注语法与协议、第二章 [通用编程](../02-general-programming/overview.md) 关注标准库与系统交互，那么本章 **项目工程（Project Engineering）** 的核心目标就是：**用现代统一工具链，把一段“在我电脑上能跑”的代码，升级为可复现、可测试、可观测、可安全分发的工程产物。**

---

## 现代 Python 工程化的演进拐点

在过去很长一段时间里，Python 工程生态最大的痛点是**工具极度碎片化**：环境要装 `pyenv` + `virtualenv`，依赖要管 `pip` + `pip-tools` + `requirements.txt`，代码检查要配 `flake8` + `isort` + `black` + `pyupgrade`，配置散落在 `setup.py`、`setup.cfg`、`MANIFEST.in`、`.flake8` 五六个文件里。

而在 Python 3.12–3.14 时代，社区完成了历史性的收敛与提速——核心可以概括为**“一份配置中心（`pyproject.toml`）+ 一套 Rust 驱动的现代极速工具链”**：

```mermaid
flowchart LR
    A["1. 项目结构与入口\nsrc/ layout + pyproject.toml"] --> B["2. 环境与依赖锁定\nuv + uv.lock"]
    B --> C["3. 配置与可观测性\n分层配置 + 结构化 logging"]
    C --> D["4. 静态质量门禁\nRuff + mypy / Pyright"]
    D --> E["5. 自动化测试\npytest + coverage + Hypothesis"]
    E --> F["6. 调试与性能剖析\npdb + cProfile + tracemalloc"]
    F --> G["7. 打包与 CI/CD\nwheel + GitHub Actions + PyPI / Docker"]
```

---

## 现代工程工具链全景对照

| 工程环节 | 现代首选方案（2025–2026 主流） | 传统/历史方案（维护旧项目时仍需了解） | 核心解决的问题 |
| :--- | :--- | :--- | :--- |
| **项目元数据与配置中心** | 统一 `pyproject.toml`（PEP 518 / 621 / 735） | `setup.py`、`setup.cfg`、分散的 dotfiles | 声明式元数据、构建隔离、工具配置单一事实来源 |
| **Python 版本与依赖管理** | `uv` + `uv.lock` | `pyenv` + `venv` + `pip` + `requirements.txt` / Poetry | 毫秒级解析、跨平台确定性锁文件、环境一键复现 |
| **代码检查与格式化** | `Ruff`（单二进制同时替代 lint + format + isort） | `Black` + `Flake8` + `isort` + `pylint` | 零配置冲突、CI 与保存时毫秒级即时反馈 |
| **静态类型检查** | `Pyright` / `basedpyright` / `mypy` / `ty` | 纯运行期试错或零散注释 | 在上线前暴露 `None` 解引用与接口契约破坏 |
| **自动化测试与覆盖率** | `pytest` + `unittest.mock` + `coverage.py` + `Hypothesis` | `unittest` 样板类 + 手工回归测试 | 极简断言重写、Fixture 隔离、性质驱动边界发现 |
| **日志、调试与剖析** | 标准库 `logging`（`dictConfig`/JSON）+ `pdb` + `cProfile` + `tracemalloc` | 满屏 `print()` 排错、凭直觉盲目优化 | 线上精准溯源、量化定位 CPU 热点与内存泄漏 |
| **打包、CI 与发布** | `uv build`（wheel / sdist）+ GitHub Actions + OIDC Trusted Publishing | 手动执行 `python setup.py sdist` + 长效明文 PyPI Token | 隔离验证构建产物、无密钥安全自动发布 |

---

## 工程化设计的五条底线原则

在深入本章各个工具的具体参数之前，先确立五条贯穿全章的工程铁律：

1. **单一事实来源（Single Source of Truth）**：项目名称、版本、依赖范围、Ruff 规则、mypy 严格度、pytest 选项全部收敛到根目录唯一一份 `pyproject.toml` 中，避免多处配置相互打架。
2. **环境必须可销毁重建（Reproducibility）**：任何时候把 `.venv` 整目录删掉，只需一条 `uv sync --frozen` 就能在任意新机器或 CI 容器中还原出字节级一致的依赖版本树。
3. **代码与配置严格分离（Config vs Code）**：开发、测试、生产环境运行的是**完全相同的构建产物（Wheel / Docker 镜像）**，差异仅来自外部环境变量或挂载配置文件；任何密钥、Token 绝不进入 Git 历史。
4. **门禁左移与自动化（Shift Left）**：格式化、导入排序、静态类型检查和单元测试必须在本地提交前（`pre-commit`）和 Pull Request CI 中自动拦截，绝不依赖人工 Code Review 去肉眼挑缩进或拼写错误。
5. **先度量，再优化（Measure First）**：面对性能或内存问题，严禁靠“感觉”重写代码；必须先在可复现负载下采集 `cProfile` 与 `tracemalloc` 基线数据，改完后再做前后量化对比。

---

## 本章知识图谱与阅读路线

本章共 10 篇实战专题，按项目从零初始化到上线运维的真实顺序编排：

1. **[01 项目目录结构、包布局与运行入口](01-project-layout-and-entrypoints.md)**：`src/` vs flat 布局、`__main__.py`、`[project.scripts]` 控制台入口、`importlib.resources` 包内资源读取与 Workspace 多包结构。
2. **[02 依赖管理与环境复现：pyproject.toml 与 uv](02-pyproject-and-uv.md)**：PEP 621/735 规范、依赖组、版本约束策略、`uv.lock` 跨平台锁定与 PEP 723 单文件内联依赖脚本。
3. **[03 应用配置分层与密钥安全管理](03-configuration-and-secrets.md)**：12-Factor 配置原则、分层覆盖顺序、`.env` 与强类型校验（`pydantic-settings` / `dataclass`）、密钥防泄露规范。
4. **[04 结构化日志与可观测性基础](04-logging-and-observability.md)**：`logging` 四大组件架构、`propagate` 重复输出陷阱、`dictConfig`、基于 `ContextVar` 的 `trace_id` 关联与 JSON 结构化日志。
5. **[05 代码质量门禁：Ruff 与 pre-commit](05-linting-and-formatting.md)**：Lint 与 Format 职责划分、Ruff 规则集选型、渐进式治理存量代码与 `pre-commit` 本地自动拦截。
6. **[06 静态类型检查工程实践](06-static-type-checking.md)**：`mypy` / `Pyright` / `basedpyright` / `ty` 选型、严格模式、`py.typed` 与 `.pyi` 存根文件、第三方无类型库处理策略。
7. **[07 自动化测试实战：pytest 与 Mock](07-pytest-and-mocking.md)**：断言重写、Fixture 作用域与清理、`tmp_path`/`monkeypatch`/`capsys`、`parametrize` 与 `unittest.mock` 目标命名空间替换铁律。
8. **[08 测试体系设计、覆盖率与性质测试](08-test-design-and-coverage.md)**：测试金字塔、等价类/边界值、分支覆盖率误区、性质测试（`Hypothesis`）与消灭偶发脆弱测试（Flaky Tests）。
9. **[09 调试排错与性能剖析工作流](09-debugging-and-profiling.md)**：最小复现（MRE）、`breakpoint()`/`pdb`、`faulthandler`、`timeit` 微基准、`cProfile` CPU 剖析与 `tracemalloc` 内存快照对比。
10. **[10 打包、分发与 CI/CD 自动化](10-packaging-and-ci-cd.md)**：PEP 517/518 构建后端、`sdist` 与 `wheel` 解剖、干净环境冒烟测试、GitHub Actions 矩阵 CI、OIDC Trusted Publishing 发布 PyPI 与多阶段 Docker 构建。

---

## 练习与实战

### 练习 1：区分“抽象依赖声明”与“精确锁文件”

假设你在维护一个即将部署到生产服务器的 Web 应用，同时又在维护一个准备发布到 PyPI 供他人安装的开源工具库。请分析：**为什么应用部署必须提交 `uv.lock` 并用 `--frozen` 安装，而开源库发布到 PyPI 时其 `pyproject.toml` 中的依赖却不应该全部锁死为 `==` 精确版本？**

??? success "点击查看答案与解析"

    这是 Python 依赖管理中最核心的**“应用（Application） vs 库（Library）”**二元法则：

    - **最终部署的应用（Web 服务 / CLI / 数据任务）**：它是依赖图的顶层终点，不会再被其他项目作为上游库导入。为了保证开发、CI 与线上服务器运行完全一致的第三方代码（防止某天上游小版本升级悄悄引入破坏性变更），**必须把精确记录了所有直接与传递依赖版本及 SHA-256 哈希的 `uv.lock` 提交进 Git**，部署时用 `uv sync --frozen` 严格按锁文件还原。
    - **发布到 PyPI 的开源库**：它会被成百上千个不同项目与其它库共同安装进同一个虚拟环境。如果库 A 在 `pyproject.toml` 中把依赖写死为 `httpx==0.28.0`，而用户项目里另一个库 B 写死了 `httpx==0.28.1`，依赖解析器就会直接报版本冲突（Dependency Hell）导致无法安装！因此开源库在 `pyproject.toml` 中应声明合理的**兼容性区间**（如 `httpx>=0.27,<1.0`），把最终精确锁定的权力交给下游应用项目的锁文件。

### 练习 2：审视一个常见工程坏味道的 `pyproject.toml` 诊断脚本

编写一段仅使用标准库 `tomllib` 的 Python 脚本，解析给定的一段 `pyproject.toml` 文本内容，并自动检查以下三条工程规范：

1. 是否声明了 `[build-system]` 的 `requires` 和 `build-backend`；
2. `[project]` 中是否声明了 `requires-python`；
3. `[project.dependencies]` 中是否存在硬编码 `==` 的过度锁死风险（针对开源库场景给出告警列表）。

??? success "点击查看答案与解析"

    利用 Python 3.11+ 标准库 `tomllib.loads()` 可以零依赖完成工程配置合规检查：

    ```python
    import tomllib


    def audit_library_pyproject(toml_text: str) -> list[str]:
        data = tomllib.loads(toml_text)
        warnings: list[str] = []

        build_sys = data.get("build-system", {})
        if not build_sys.get("requires") or not build_sys.get("build-backend"):
            warnings.append("缺少完整的 [build-system] (requires / build-backend) 声明")

        project = data.get("project", {})
        if not project.get("requires-python"):
            warnings.append("[project] 缺少 requires-python 最低版本声明")

        for dep in project.get("dependencies", []):
            if "==" in dep:
                warnings.append(f"开源库依赖建议放宽精确锁死版本: {dep}")

        return warnings


    sample_bad = """
    [project]
    name = "demo-lib"
    version = "0.1.0"
    dependencies = ["httpx==0.28.1", "pydantic>=2.0"]
    """

    sample_good = """
    [build-system]
    requires = ["hatchling"]
    build-backend = "hatchling.build"

    [project]
    name = "demo-lib"
    version = "0.1.0"
    requires-python = ">=3.12"
    dependencies = ["httpx>=0.27,<1.0", "pydantic>=2.0,<3.0"]
    """

    bad_issues = audit_library_pyproject(sample_bad)
    assert len(bad_issues) == 3
    assert audit_library_pyproject(sample_good) == []
    print("违规检测:", bad_issues)
    ```

### 练习 3：识别配置泄漏与环境耦合隐患

阅读下面这段“反面教材”代码，指出其中隐藏的 3 个典型工程化问题，并说明应分别用本章哪一节的技术来根治：

```python
import sqlite3

DB_PASSWORD = "prod_secret_987654"


def run_job():
    print("开始执行任务")
    conn = sqlite3.connect("../data/app.db")
    # ... 业务逻辑 ...
    conn.close()
```

??? success "点击查看答案与解析"

    这段短短几行代码踩中了生产项目的三大经典雷区：

    1. **硬编码明文密钥（`DB_PASSWORD = "prod_secret_987654"`）**：一旦提交进 Git，密钥将永久留在版本历史中构成严重安全事故。应改为通过环境变量或密钥管理系统注入（详见 **[03 应用配置分层与密钥安全管理](03-configuration-and-secrets.md)**）。
    2. **相对路径耦合当前工作目录（`"../data/app.db"`）**：脚本一旦换个工作目录启动（例如从 cron 任务或项目根目录执行），路径立即失效或悄悄在错误位置新建出一个空库。应通过外部显式配置路径，或基于包资源/锚定路径解析（详见 **[01 项目目录结构、包布局与运行入口](01-project-layout-and-entrypoints.md)**）。
    3. **用 `print()` 替代结构化日志，且未用上下文管理器保护异常资源释放**：`print()` 没有时间戳、日志级别与请求上下文，无法分流到日志文件或检索平台；中间抛错时 `conn.close()` 还会被跳过。应改用标准库 `logging`（详见 **[04 结构化日志与可观测性基础](04-logging-and-observability.md)**）并结合上下文管理器确保清理。
