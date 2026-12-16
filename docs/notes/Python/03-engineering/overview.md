# 项目工程

本栏目梳理 Python 项目从单文件脚本演进为可复现、可测试、可分发工程的核心实践，涵盖目录布局、环境与依赖管理、配置与日志、静态检查、自动化测试、调试分析以及打包发布。示例基于 Python 3.14（标准库与现代工具链实践普遍适用于 Python 3.12+）。

把一段能跑通的本地脚本交给同事或部署到服务器时，最先冒出来的往往是三个现实问题：对方该用哪个 Python 和哪组依赖、程序应该从哪个入口启动、改完代码后如何确认原有行为没有被破坏。可以带着这三个问题按需查阅下表中的专题。

## 专题索引

| 工程阶段 | 关注问题 | 相关文档 |
| :--- | :--- | :--- |
| 目录与入口 | 代码、测试与静态资源如何分层，如何提供稳定命令行入口 | [项目结构与运行入口](01-project-layout-and-entrypoints.md) |
| 版本与环境 | 多版本解释器如何隔离与对齐，编辑器与终端环境不一致怎么排查 | [Python 版本与项目环境](python-version.md) · [虚拟环境与包管理](../00-language-basics/12-venv.md) |
| 依赖与复现 | `pyproject.toml`、版本约束、`uv` 与跨平台锁文件怎么配合 | [依赖管理与 uv](02-pyproject-and-uv.md) |
| 配置与日志 | 密钥、环境变量与结构化运行日志如何管理 | [配置与环境变量](03-configuration-and-secrets.md) · [日志与可观测性](04-logging-and-observability.md) |
| 调试与分析 | 输出不符预期时如何设断点排错，性能热点怎么定位 | [调试与性能分析](09-debugging-and-profiling.md#breakpoint-pdb) |
| 自动化测试 | 如何写边界测试、隔离外部依赖与评估覆盖率 | [单元测试入门](unit-tests.md) · [pytest 与 Mock](07-pytest-and-mocking.md) · [测试设计与覆盖率](08-test-design-and-coverage.md) |
| 质量与发布 | 代码风格检查、静态类型检查、Wheel 打包与 CI/CD 流水线 | [代码规范与 Ruff](05-linting-and-formatting.md) · [静态类型检查](06-static-type-checking.md) · [打包、发布与 CI/CD](10-packaging-and-ci-cd.md) |

如果是第一次将脚本整理成可复用的项目，可以按以下顺序起步：

1. 先看[目录与运行入口](01-project-layout-and-entrypoints.md)，再[确认 Python 版本和环境](python-version.md)；首次引入第三方包时，可回顾[虚拟环境与包管理](../00-language-basics/12-venv.md)。
2. 程序行为与预期不一致时，先从[调试](09-debugging-and-profiling.md#breakpoint-pdb)入手；需要留存运行轨迹排查线上问题时，再接入[日志管理](04-logging-and-observability.md)。
3. 从[第一个单元测试](unit-tests.md)开始把核心边界固化成自动检查；需要交付给其他团队或发布到仓库时，再阅读[打包与发布](10-packaging-and-ci-cd.md)。

## 把一次改动走完整

工程化的起点不在于一开始就引入全套工具，而在于把**核心逻辑、命令行入口与自动化测试**拆开。下面用纯标准库搭一个最小配额检查包 `quota`：输入当前用量 `used` 与上限 `limit`，判断是否在配额内。

在空目录中准备四个文件：

| 路径 | 职责 |
| :--- | :--- |
| `quota/__init__.py` | 留空，将 `quota` 标记为常规包 |
| `quota/rules.py` | 纯业务判断函数，不读写命令行参数或标准输出 |
| `quota/__main__.py` | 命令行入口，负责解析参数并将错误转为非零退出码 |
| `test_rules.py` | 针对边界值与非法参数的单元测试 |

在 `quota/rules.py` 中编写判断规则：

```python
def within_quota(used: int, *, limit: int = 100) -> bool:
    if used < 0 or limit <= 0:
        raise ValueError("用量不能为负，配额上限必须为正")
    return used <= limit
```

在 `quota/__main__.py` 中解析命令行参数，由入口层统一处理错误展示与退出码：

```python
import argparse
from .rules import within_quota


def main() -> None:
    parser = argparse.ArgumentParser(prog="quota")
    parser.add_argument("used", type=int, help="当前用量")
    parser.add_argument("--limit", type=int, default=100, help="配额上限")
    args = parser.parse_args()

    try:
        ok = within_quota(args.used, limit=args.limit)
    except ValueError as err:
        parser.error(str(err))

    print("正常" if ok else "超限")


if __name__ == "__main__":
    main()
```

在 `test_rules.py` 中直接导入纯函数验证边界，测试时不需要模拟命令行输入或解析终端文本：

```python
import unittest
from quota.rules import within_quota


class QuotaRuleTests(unittest.TestCase):
    def test_boundary(self):
        self.assertTrue(within_quota(100))
        self.assertFalse(within_quota(120, limit=100))
        self.assertTrue(within_quota(120, limit=150))

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            within_quota(-1)
        with self.assertRaises(ValueError):
            within_quota(10, limit=0)
```

在根目录运行各入口，可以快速核对业务逻辑与命令行行为：

| 在根目录执行的命令 | 预期结果 |
| :--- | :--- |
| `python -m quota 100` | 输出 `正常`，退出码 `0` |
| `python -m quota 120 --limit 100` | 输出 `超限`，退出码 `0` |
| `python -m quota 10 --limit 0` | 输出参数错误信息到 `stderr`，退出码非零 |
| `python -m unittest discover -v` | 两个测试方法全部通过 |

## 项目变大后再补哪些环节

只有自己在当前目录运行脚本时，上述四个文件已经足够清晰。当项目开始引入第三方库、多人协作或部署到服务器时，再按实际痛点逐步补齐工程基础设施：

| 演进场景 | 优先引入的实践 | 解决哪类具体问题 |
| :--- | :--- | :--- |
| 引入第三方依赖、需要跨机复现 | [依赖声明与锁文件](02-pyproject-and-uv.md) | 防止不同机器装出不一致版本导致行为漂移 |
| 区分开发/测试/生产配置与密钥 | [配置来源与密钥管理](03-configuration-and-secrets.md) | 避免密码硬编码进 Git、消除路径和环境耦合 |
| 后台任务或服务需要事后排障 | [运行日志与可观测性](04-logging-and-observability.md) | 为运行事件提供时间戳、级别、上下文与持久化输出 |
| 多人并行修改同一代码库 | [格式与静态检查](05-linting-and-formatting.md) · [类型检查](06-static-type-checking.md) | 在代码合并前自动拦截风格分歧、潜在空值与接口错配 |
| 用例增多、共享临时数据与外部调用 | [pytest 与 fixture](07-pytest-and-mocking.md) · [测试设计与覆盖率](08-test-design-and-coverage.md) | 复用测试夹具、隔离网络/数据库依赖、发现遗漏分支 |
| 向其他项目或用户交付成品 | [打包与 CI/CD](10-packaging-and-ci-cd.md) | 产出标准 Wheel，并在流水线中自动执行门禁与发布 |

每引入一个工具或配置项，都应明确它负责拦截哪一类错误，而不是把所有工具一次性堆进空仓库。同时要始终区分**项目声明的约束**（如 `pyproject.toml` 中的 `requires-python` 与 `dependencies`）和**本机实际运行的环境**（虚拟环境里真正安装的解释器与包版本）。

## 习题

??? question "习题 1：区分抽象依赖声明与精确锁文件"

    假设你同时维护两个项目：一个是即将部署到生产服务器的 Web 应用，另一个是准备发布到 PyPI 供其他项目安装的开源工具库。为什么 Web 应用应该提交 `uv.lock` 并在部署时用 `--frozen` 安装，而开源库在 `pyproject.toml` 中不应该把所有依赖都锁死为 `==` 精确版本？

    ??? note "参考解答"

        这取决于项目在依赖图中的位置——**应用（Application）**与**库（Library）**的锁定职责不同：

        - **最终部署的应用（Web 服务、CLI、数据任务）**：处于依赖图顶层，不会被其他项目作为上游库导入。它的首要目标是让开发、CI 与线上运行完全一致的依赖版本，避免某次上游小版本升级引入隐蔽回归。因此应将记录了全部直接与传递依赖版本及 SHA-256 哈希的 `uv.lock` 提交进 Git，部署时使用 `uv sync --frozen --no-dev` 按锁文件还原环境。
        - **发布到 PyPI 的开源库**：会被众多不同项目连同其他第三方库一起装进同一个虚拟环境。如果库 A 在 `pyproject.toml` 中写死 `httpx==0.28.0`，而用户项目中的库 B 写死了 `httpx==0.28.1`，解析器会直接因版本冲突失败。因此库应在 `pyproject.toml` 中声明合理的兼容区间（如 `httpx>=0.27,<1.0`），把精确锁定的决定权交给下游应用。

??? question "习题 2：用标准库 `tomllib` 检查库项目的 `pyproject.toml`"

    编写一个仅使用标准库 `tomllib` 的函数 `audit_library_pyproject(toml_text: str) -> list[str]`，解析给定的 `pyproject.toml` 文本并返回违规提示列表，检查以下三项：

    1. `[build-system]` 是否同时声明了 `requires` 和 `build-backend`；
    2. `[project]` 是否声明了 `requires-python`；
    3. `[project.dependencies]` 中是否存在使用 `==` 过度锁死版本的依赖项。

    ??? note "参考解答"

        使用 Python 3.11+ 标准库 `tomllib.loads()` 即可解析 TOML 内容并做结构化校验：

        ```python
        import tomllib


        def audit_library_pyproject(toml_text: str) -> list[str]:
            data = tomllib.loads(toml_text)
            warnings: list[str] = []

            build_sys = data.get("build-system", {})
            if not build_sys.get("requires") or not build_sys.get("build-backend"):
                warnings.append("缺少完整的 [build-system]（requires / build-backend）声明")

            project = data.get("project", {})
            if not project.get("requires-python"):
                warnings.append("[project] 缺少 requires-python 版本范围声明")

            for dep in project.get("dependencies", []):
                if "==" in dep:
                    warnings.append(f"开源库依赖不建议精确锁死版本: {dep}")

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

        print("不合格示例:", audit_library_pyproject(sample_bad))
        print("合格示例:", audit_library_pyproject(sample_good))
        ```

        输出：

        ```text
        不合格示例: ['缺少完整的 [build-system]（requires / build-backend）声明', '[project] 缺少 requires-python 版本范围声明', '开源库依赖不建议精确锁死版本: httpx==0.28.1']
        合格示例: []
        ```

??? question "习题 3：识别配置泄漏与路径耦合问题"

    阅读下面这段脚本，指出其中存在的 3 个工程问题，并说明应分别借助本栏目的哪篇内容改进：

    ```python
    import sqlite3

    DB_PASSWORD = "prod_secret_987654"


    def run_job():
        print("开始执行任务")
        conn = sqlite3.connect("../data/app.db")
        # 业务逻辑
        conn.close()
    ```

    ??? note "参考解答"

        1. **明文硬编码密钥（`DB_PASSWORD = "prod_secret_987654"`）**：一旦提交进 Git，密钥会长期留在历史记录中。应改为通过环境变量或密钥管理机制注入，并在启动时做配置校验，见[配置与环境变量](03-configuration-and-secrets.md)。
        2. **相对路径耦合当前工作目录（`"../data/app.db"`）**：只要从 cron、容器或其他工作目录启动，路径就会失效或在错误位置新建空数据库。应由外部显式配置数据路径，静态只读资源则通过包资源接口定位，见[项目结构与运行入口](01-project-layout-and-entrypoints.md)。
        3. **用 `print()` 充当日志，且数据库连接未用上下文管理器保护**：`print()` 缺少时间戳、日志级别与结构化字段，不便于检索与分流；中间一旦抛出异常，`conn.close()` 也会被跳过。应改用标准库 `logging`（见[日志与可观测性](04-logging-and-observability.md)）并配合 `contextlib.closing` 或上下文管理器确保连接关闭。

## 参考资料

- [Python Packaging User Guide](https://packaging.python.org/en/latest/)
- [Writing your pyproject.toml — Python Packaging User Guide](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)
- [unittest — Unit testing framework](https://docs.python.org/3/library/unittest.html)
- [uv Documentation](https://docs.astral.sh/uv/)
