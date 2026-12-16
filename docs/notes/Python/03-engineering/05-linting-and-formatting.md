# Ruff、格式化与提交检查

本文介绍自动格式化、静态检查与测试之间的职责边界，Ruff 的检查与安全修复流程、`pyproject.toml` 规则配置、行内豁免与存量仓库渐进治理策略，以及本地 `pre-commit` 钩子与 CI 只读门禁的配合方式。标准库示例基于 Python 3.14（适用于 Python 3.12+），Ruff 配置以 Ruff 0.9+ 为参考。

格式化工具统一代码排版，静态检查工具报告未使用的名字、可疑写法和常见逻辑或安全隐患；即便两者都通过，仍需要由测试验证业务行为是否正确。

## 为什么排版整齐了，检查仍然报错

下面这段 `sample.py` 同时包含三类彼此独立的问题：

```python
import math

def is_within_limit(used,limit=100):
    return used<limit

print(is_within_limit(100))
```

运行输出：

```text
False
```

三类问题由不同层级的工具分别捕获：

1. **排版风格**：逗号后缺少空格、二元运算符两侧无空格，运行 `ruff format --check sample.py` 会报告格式不符；
2. **静态缺陷**：`import math` 从未使用，运行 `ruff check --select F401 sample.py` 会直接指出未用导入；
3. **业务逻辑边界**：即使把格式和未使用导入都修好，函数在 `used == 100` 时仍返回 `False`。如果需求规定“恰好达到上限 100 也算未超限”，则必须把 `<` 改为 `<=`，这类问题只能靠测试发现。

只想查看诊断而不修改文件时，应保留 `--check` 或加上 `--diff`；准备自动修改时，先看差异，再应用改动并重跑测试。

## 静态检查与自动格式化的边界 { #lintingvs-formatting }

格式化关注外观一致，静态检查关注规则是否满足，测试核验输入输出行为。三者各有覆盖范围，不能互相替代：

| 对比维度 | 自动格式化（Formatting） | 静态检查（Linting） |
| --- | --- | --- |
| 核心职责 | 统一视觉排版：缩进、换行、引号、空行、尾随逗号、长表达式折行 | 静态分析语义与质量隐患：潜在 Bug、未用导入、可变默认参数、安全漏洞、陈旧语法 |
| 对 AST 语义的影响 | 目标是保持语法树语义不变（改动后仍建议重跑测试） | 诊断问题并给出建议；自动修复（尤其 Unsafe Fix）可能改变运行期行为或边界表现 |
| 自动化程度 | 按固定配置直接改写排版 | 规则可按需开关；仅安全修复（Safe Fix）适合自动改写，其余由开发者判断 |
| 典型捕获对象 | 超过行宽的长行、多余空行、单双引号混用 | 可变默认参数 `def f(x=[])`（`B006`）、未定义变量（`F821`）、`subprocess(..., shell=True)`（`S602`）、裸 `except:`（`E722`） |
| Ruff 对应子命令 | `ruff format` | `ruff check` |

现代团队通常采用“无争议自动格式化”策略：在 Code Review 中争论括号折行或单双引号属于典型的自行车棚效应（Bikeshedding），会消耗本应用于业务逻辑与架构设计的审查精力。将排版交给与 Black 风格兼容的 `ruff format`，并在编辑器中开启保存时自动格式化（Save-on-Format），能让仓库内所有人的代码排版保持一致，Git Diff 也更干净。

## 检查、修复与格式化工作流 { #ruff }

Ruff 以单个原生可执行文件整合了代码静态检查、导入排序、语法升级与代码格式化，并内置增量缓存（在比较耗时时应区分首次冷启动检查与命中缓存后的二次检查）。团队从 Flake8、isort、Black 等分散工具迁移时，建议先在一个子包中对照旧工具的规则集与诊断结果，再逐步推广到全仓。

### 开发、提交与 CI 门禁流程

```mermaid
flowchart LR
    A["本地编码<br/>IDE 保存时自动格式化"] --> B["本地修复与检查<br/>ruff check --fix<br/>ruff format"]
    B --> C["git commit 触发<br/>pre-commit 本地门禁"]
    C --> D["推送 PR 到远端"]
    D --> E["CI 只读门禁（不执行 --fix）<br/>ruff check .<br/>ruff format --check"]
    E -- "全部通过" --> F["进入人工 Code Review<br/>与合并流程"]
    E -- "任一失败" --> B
```

### 核心命令速查

| 命令 | 行为 | 典型使用场景 |
| --- | --- | --- |
| `ruff check .` | 仅扫描并报告违规项，不修改文件；存在违规返回非零退出码 | 本地只读检查、CI 门禁 |
| `ruff check --fix .` | 自动应用安全修复（Safe Fixes），如删除未用导入、排序 import、安全语法升级 | 本地开发一键清理 |
| `ruff check --unsafe-fixes --diff .` | 以 Diff 形式预览包含不安全修复的改动，不落盘 | 人工审阅后再决定是否应用 |
| `ruff check --fix --unsafe-fixes .` | 同时应用安全与不安全修复（需配合 `git diff` 逐行复核） | 专项重构清理 |
| `ruff format .` | 按统一排版规范原地格式化 `.py` / `.pyi` 文件 | 本地保存或提交前 |
| `ruff format --check --diff .` | 不改写文件；若存在格式不符则输出 Diff 并返回非零退出码 | CI 格式门禁 |
| `ruff rule B006` | 在终端直接查阅规则 `B006` 的原理、反例、正例与修复安全性说明 | 日常排错与规则选型 |

### Safe Fix 与 Unsafe Fix 的风险边界

Ruff 把自动修复明确划分为 **Safe（安全）** 与 **Unsafe（不安全）** 两类：

- **Safe Fix**：在常规前提下不改变程序原有运行时语义（例如重排 import 顺序、把确定未被遮蔽的 `dict()` 改为 `{}`）。
- **Unsafe Fix**：可能丢弃注释，或在边界条件下改变运行期行为（例如改写涉及自定义元类的类型检查、删除看似未用但右侧含副作用的变量赋值）。

日常自动化脚本与 `pre-commit` 只应开启默认的 `--fix`（仅应用安全修复）；不要在无人审阅的流水线中启用 `--unsafe-fixes`。

### 执行顺序：先 `check --fix`，再 `format`

当同时运行自动修复和格式化时，应当先执行 `ruff check --fix`，再执行 `ruff format`。原因是 `ruff check --fix` 会删除未用导入、重排分组或把 `Optional[str]` 改写为 `str | None`，这些改动会改变行宽与换行位置；随后再执行 `ruff format`，才能确保最终文件符合排版规范。

## 在 pyproject.toml 中配置 Ruff { #pyprojecttoml }

自 Ruff 0.2 起，静态检查配置统一归入 `[tool.ruff.lint]`，格式化配置归入 `[tool.ruff.format]`，直接写在 `[tool.ruff]` 顶层的 `select` / `ignore` 已废弃。如果项目已经在 `[project]` 中声明了 `requires-python`，Ruff 会自动据此推断目标 Python 版本；也可以在 `[tool.ruff]` 下显式固定 `target-version`。

下面是一份面向 Python 3.12+ 项目的 `pyproject.toml` 配置示例：

```toml
[tool.ruff]
# 目标最低 Python 版本，决定 UP (pyupgrade) 升级到哪一代语法
target-version = "py312"
line-length = 100
src = ["src", "tests"]
extend-exclude = ["migrations", "generated"]

[tool.ruff.lint]
# 高信噪比规则集：覆盖常见错误、导入排序、现代语法、基础安全与 pytest 规范
select = [
    "E",    # pycodestyle 错误
    "W",    # pycodestyle 警告
    "F",    # Pyflakes（未定义名、未用导入/变量等）
    "I",    # isort（标准库 / 第三方 / 本地导入分组排序）
    "B",    # flake8-bugbear（高频 Python 逻辑陷阱）
    "UP",   # pyupgrade（升级至 Python 3.12+ 现代语法）
    "SIM",  # flake8-simplify（简化冗余条件与上下文管理）
    "S",    # flake8-bandit（基础安全审计：硬编码密钥、shell 注入等）
    "PT",   # flake8-pytest-style（pytest 装饰器与断言规范）
    "RUF",  # Ruff 专属规则（含 RUF100 清理失效 noqa）
]

ignore = [
    # 行宽折行交由 ruff format 处理，避免长 URL 或文档字符串触发 E501 误报
    "E501",
]

# 允许自动修复安全规则，但保留个别需要人工确认的规则不静默删除
fixable = ["ALL"]
unfixable = [
    "F401", # 开发中途刚写好 import 尚未调用时，避免保存瞬间被删（按团队偏好可选）
    "F841", # 防止未用局部变量被静默删除，掩盖拼错变量名的问题
]

[tool.ruff.lint.per-file-ignores]
# 测试代码需要 assert (S101)，也常出现明文测试凭据 (S105/S106)
"tests/**/*.py" = ["S101", "S105", "S106"]
# 包出口文件常做 re-export（若已声明 __all__ 则无需忽略 F401）
"**/__init__.py" = ["F401"]
# 独立运维脚本允许使用 assert 与固定子进程调用
"scripts/**/*.py" = ["S101", "S603"]

[tool.ruff.lint.isort]
known-first-party = ["my_project"]
combine-as-imports = true

[tool.ruff.format]
quote-style = "double"
indent-style = "space"
docstring-code-format = true # 同时格式化文档字符串中的 Python 代码块
```

### 常用规则集对照

不要直接开启 `select = ["ALL"]`。Ruff 内置八百余条规则，其中包含互相冲突的风格选项（如不同 docstring 规范、单双引号偏好），全量启用只会产生大量噪音。上面选出的 10 组规则覆盖了工程中最常遇到的高价值问题：

| 规则前缀 | 来源 / 定位 | 典型捕获问题 | 推荐写法 |
| --- | --- | --- | --- |
| `E` / `W` | `pycodestyle` | 裸 `except:`（`E722`）、`x == None`（`E711`）、缩进异常 | `except Exception:`、`x is None` |
| `F` | `Pyflakes` | 未定义变量（`F821`）、未用导入（`F401`）、字典重复键（`F601`）、无占位符 f-string（`F541`） | 清理死代码与拼写错误 |
| `I` | `isort` | 导入顺序混乱，频繁引发合并冲突 | 按标准库、第三方、项目内部分组排序 |
| `B` | `flake8-bugbear` | 可变默认参数 `def f(x=[])`（`B006`）、循环闭包晚绑定（`B023`）、`except` 中重抛丢弃上下文未写 `from err`（`B904`） | `x: list[str] \| None = None`、`raise ValueError(...) from err` |
| `UP` | `pyupgrade` | `Optional[int]`、`List[str]`、`super(Child, self)`、`"{}".format(x)` | `int \| None`、`list[str]`、`super()`、`f"{x}"` |
| `SIM` | `flake8-simplify` | 多层嵌套 `with`（`SIM117`）、`if cond: return True else: return False`（`SIM103`） | 合并 `with (open(a) as fa, open(b) as fb):`、`return bool(cond)` |
| `S` | `flake8-bandit` | `subprocess.run(cmd, shell=True)`（`S602`）、`pickle.loads`（`S301`）、硬编码密码（`S105`）、用 `assert` 做权限校验（`S101`） | 传参数列表禁 `shell=True`、从环境变量读密钥、用 `if not ...: raise` |
| `PT` | `flake8-pytest-style` | `pytest.raises(Exception)` 捕获过宽（`PT011`）、无参装饰器多余括号 `@pytest.fixture()`（`PT001`） | 指定精确异常与 `match=`、统一 `@pytest.fixture` |
| `RUF` | Ruff 专属 | 类属性直接赋可变容器未标注 `ClassVar`（`RUF012`）、已失效的 `# noqa` 注释（`RUF100`） | 消除隐蔽类状态共享、自动清理过时豁免 |

### 避免 `ruff check` 与 `ruff format` 规则冲突

同时使用 `ruff format` 时，应避免启用少数只管排版的 lint 规则，包括 `W191`、`E111`、`E114`、`E117`、`D206`、`D300`、`Q000`–`Q003`、`COM812`、`COM819`、`ISC001`、`ISC002`。如果误开了这些规则，Ruff 运行时会给出冲突提示，把冲突项移出 `select` 或加入 `ignore` 即可。

## 豁免规则与存量仓库治理 { #_3 }

接手已有项目时，既要让静态检查生效，又不能因为大面积改动引入回归或阻塞日常开发。

### 行内豁免规范：避免裸 `# noqa`

静态分析存在合理例外，例如导出兼容符号、已知安全的固定子进程命令，或需要手动对齐列的矩阵常量。使用豁免注释时应遵循三条原则：

1. **必须指明具体规则码**：写 `# noqa: S603, S607`，不要写裸 `# noqa`。裸豁免会把同一行未来新引入的 `F821` 拼写错误或其他缺陷一起静默屏蔽。
2. **附带简短原因**：说明为什么该处例外在上下文中是安全的，便于代码审查。
3. **开启 `RUF100` 清理过时豁免**：当后续重构使某条规则不再触发时，`RUF100` 会报错并允许自动移除已经失效的 `# noqa`，避免豁免注释长期堆积。

```python
import subprocess

# 不推荐：裸 noqa 会屏蔽该行全部规则检查
# result = subprocess.run(cmd, check=True)  # noqa

# 推荐：指明具体规则码并说明原因（固定可信命令列表，无 shell 注入风险）
result = subprocess.run(["git", "rev-parse", "--short", "HEAD"], check=True)  # noqa: S603, S607

# 文件级豁免：写在文件最顶部（通常用于自动生成代码）
# ruff: noqa: E501, N802

# 局部关闭格式化：仅用于需要手工列对齐的矩阵或查找表
# fmt: off
ROTATION_MATRIX = [
    [ 1,  0,  0],
    [ 0,  0, -1],
    [ 0,  1,  0],
]
# fmt: on
```

### 存量旧仓库的分批治理策略

面对几万行以上的历史代码，直接全仓大改既容易改出回归，也会导致并行分支大面积合并冲突。常用做法分为三种手段配合推进：

#### 1. 规则分批上线与 `--add-noqa` 锁定增量

先在 `pyproject.toml` 中开启基础高价值规则（如 `E`、`F`、`I`、`B`、`UP`、`RUF100`），用 `--add-noqa` 给存量违规精准打上带规则码的豁免注释，不改动任何执行逻辑：

```sh
# 1. 对存量违规自动追加带具体规则码的 # noqa: XXX 注释
ruff check --add-noqa .

# 2. 随即在 CI 启用 ruff check .，拦截所有新增违规
# 3. 后续迭代按模块逐步清理历史 # noqa
```

#### 2. Git Diff 增量门禁

如果团队暂不想提交大范围 `# noqa` 注释改动，可以在 CI 中只检查当前 PR 新增或修改过的 `.py` 文件：

```sh
git diff --name-only --diff-filter=ACM origin/main...HEAD -- '*.py' \
  | while IFS= read -r file; do
      ruff check "$file"
      ruff format --check "$file"
    done
```

#### 3. 一次性格式化与 `.git-blame-ignore-revs`

很多团队顾虑全仓运行 `ruff format .` 会让 `git blame` 的作者全变成执行格式化的提交者。Git 2.23+ 以及 GitHub、GitLab 网页端均原生支持 `.git-blame-ignore-revs` 机制：

1. 单独发起一个只含格式化改动、不夹杂业务逻辑修改的提交，合入后记下完整 40 位 Commit SHA；
2. 在仓库根目录创建 `.git-blame-ignore-revs` 并提交进 Git：

```text
# 2026-04-01: 全仓库首次启用 ruff format 统一排版
9a7f3c2d8e1b4f6a0c9d8e7f6a5b4c3d2e1f0a9b
```

3. 在本地关联该文件（GitHub / GitLab 网页端会自动读取仓库根目录下的同名文件）：

```sh
git config blame.ignoreRevsFile .git-blame-ignore-revs
```

配置后，本地 `git blame`、编辑器 Blame 插件和托管平台网页都会跳过该格式化提交，直接显示编写对应业务逻辑的原始提交记录。

## 提交检查与 CI 门禁 { #pre-commit-ci }

本地 Git 钩子在提交前即时反馈问题，CI 从干净环境独立复核。两端需要对齐同一版本的工具与配置，并清楚区分“本地只看已暂存文件”与“CI 检查全仓”的范围差异。

### `.pre-commit-config.yaml` 配置示例

在仓库根目录创建 `.pre-commit-config.yaml`，并将每个仓库的 `rev` 固定到具体版本标签，确保团队成员复现一致：

```yaml
default_language_version:
  python: python3.12

repos:
  # 1. 通用基础卫生与安全检查
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v5.0.0
    hooks:
      - id: check-yaml           # 校验 YAML 语法
      - id: check-toml           # 校验 pyproject.toml 等 TOML 语法
      - id: check-json           # 校验 JSON 语法
      - id: end-of-file-fixer    # 保证文件末尾有且仅有一个换行符
      - id: trailing-whitespace  # 清除行尾多余空格
      - id: check-merge-conflict # 拦截未解决的合并冲突标记
      - id: check-added-large-files
        args: ["--maxkb=1024"]   # 防止误提交大型二进制或数据文件
      - id: detect-private-key   # 拦截误提交的 PEM / SSH / RSA 私钥

  # 2. Ruff 检查与格式化钩子（先 check --fix，再 format）
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.11.4
    hooks:
      - id: ruff-check
        args: ["--fix"]
      - id: ruff-format
```

`ruff-pre-commit` 早期版本的 Linter 钩子 ID 为 `ruff`，自 `v0.11.0` 起官方推荐使用语义更清晰的 `ruff-check`（旧名 `ruff` 保持向后兼容），与 `ruff-format` 配对。定期更新版本时，应保持 `.pre-commit-config.yaml` 中的 Ruff 版本与项目依赖中的 Ruff 版本一致，避免本地通过而 CI 报新规则差异。

### `pre-commit` 日常操作

```sh
# 1. 用 uv 全局安装 pre-commit CLI（或放入项目 dev 依赖组）
uv tool install pre-commit

# 2. 在克隆后的仓库中安装 Git 钩子（写入 .git/hooks/pre-commit）
pre-commit install

# 3. 首次接入或修改配置后，对全仓库存量文件跑一次检查
pre-commit run --all-files

# 4. 定期把配置文件中的 rev 更新到最新稳定标签
pre-commit autoupdate
```

执行 `git commit` 时，如果 `ruff-check --fix` 或 `ruff-format` 自动改写了文件，`pre-commit` 会主动中止本次提交。这是刻意的安全机制：让你先用 `git diff` 检查自动修改是否符合预期，确认无误后再 `git add` 并重新提交。紧急情况下可用 `git commit --no-verify` 跳过本地钩子，但远端 CI 仍会执行完整校验。

### 本地自动修与 CI 只读门禁的配合

不应只依赖本地 `pre-commit` 作为唯一防线：新成员可能忘了运行 `pre-commit install`，提交时可能使用了 `--no-verify`，或者有人直接在网页端修改了文件。更稳妥的做法是两端各司其职：

- **本地 `pre-commit`**：侧重开发效率，启用 `--fix` 和自动 `ruff-format`，减少手工调整；
- **远端 CI**：侧重确定性，不执行 `--fix` 静默改写代码，只运行只读检查命令，任一失败即阻止合并。

```yaml
# .github/workflows/lint.yml 片段示意
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - name: Run Ruff lint check
        run: uv run ruff check --output-format=github .
      - name: Run Ruff format check
        run: uv run ruff format --check --diff .
```

`--output-format=github` 会将告警直接标注到 Pull Request 对应的代码行，审查时无需翻找完整构建日志即可定位问题。

## 习题 { #_5 }

??? question "习题 1：用标准库 `ast` 验证格式化保持语法树等价而逻辑修复改变 AST"

    使用标准库 `ast.parse()` 与 `ast.dump()` 编写函数 `is_ast_equivalent(src_a: str, src_b: str) -> bool`，验证：

    1. 一段排版凌乱（单引号、多余空格、单行过长）的代码与经 `ruff format` 规范化排版后的代码，其忽略行列属性后的 AST 结构完全相同；
    2. 把存在可变默认参数隐患的 `def push(x: int, items: list[int] = []) -> list[int]: ...` 修复为 `items: list[int] | None = None` 后，AST 发生实质变更。

    ??? note "参考解答"

        格式化工具（`ruff format` / `Black`）在自检安全性时，同样依赖忽略行列号的 AST 等价性比对来确保不改变语法语义：

        ```python
        import ast


        def is_ast_equivalent(src_a: str, src_b: str) -> bool:
            # include_attributes=False 忽略行号与列偏移，仅比较语法树结构
            tree_a = ast.dump(ast.parse(src_a), include_attributes=False)
            tree_b = ast.dump(ast.parse(src_b), include_attributes=False)
            return tree_a == tree_b


        messy_code = """
        def greet( name:str,  prefix:str='Hello' )->str:
            return f'{prefix}, {name}!'
        """

        formatted_code = '''
        def greet(
            name: str,
            prefix: str = "Hello",
        ) -> str:
            return f"{prefix}, {name}!"
        '''

        buggy_b006 = (
            "def push(x: int, items: list[int] = []) -> list[int]:\n"
            "    items.append(x)\n"
            "    return items\n"
        )
        fixed_b006 = (
            "def push(x: int, items: list[int] | None = None) -> list[int]:\n"
            "    if items is None:\n"
            "        items = []\n"
            "    items.append(x)\n"
            "    return items\n"
        )

        print("纯排版差异 AST 等价:", is_ast_equivalent(messy_code, formatted_code))
        print("修复 B006 后 AST 等价:", is_ast_equivalent(buggy_b006, fixed_b006))
        ```

        输出：

        ```text
        纯排版差异 AST 等价: True
        修复 B006 后 AST 等价: False
        ```

??? question "习题 2：编写基于 `tomllib` 的 `[tool.ruff]` 配置检查器"

    编写纯标准库函数 `audit_ruff_config(pyproject_toml: str) -> list[str]`，检测团队 `pyproject.toml` 中的 Ruff 配置是否存在以下 4 类问题：

    1. 仍使用已废弃的 `[tool.ruff]` 顶层 `select` 或 `ignore`（应迁入 `[tool.ruff.lint]`）；
    2. 未启用 `RUF` 或 `RUF100`（无法自动发现已失效的 `# noqa`）；
    3. 启用了安全规则 `S` 或 `S101`，却未在 `[tool.ruff.lint.per-file-ignores]` 中为测试目录放宽 `S101`；
    4. 启用了与 `ruff format` 冲突的规则（如 `COM812`、`ISC001`、`W191`、`Q000`）且未在 `ignore` 中排除。

    ??? note "参考解答"

        ```python
        import tomllib

        FORMATTER_CONFLICT_RULES = {"COM812", "ISC001", "W191", "Q000"}


        def audit_ruff_config(pyproject_toml: str) -> list[str]:
            data = tomllib.loads(pyproject_toml)
            ruff = data.get("tool", {}).get("ruff", {})
            lint = ruff.get("lint", {})
            issues: list[str] = []

            if "select" in ruff or "ignore" in ruff:
                issues.append("检测到已废弃的 [tool.ruff] 顶层 select/ignore，请迁入 [tool.ruff.lint]")

            selected = set(lint.get("select", []))
            ignored = set(lint.get("ignore", []))

            if "RUF" not in selected and "RUF100" not in selected:
                issues.append("建议启用 RUF 或 RUF100 规则，自动检测失效的 # noqa 注释")

            if "S" in selected or "S101" in selected:
                per_file = lint.get("per-file-ignores", {})
                has_test_s101 = any(
                    "test" in pattern.lower() and ("S101" in rules or "S" in rules)
                    for pattern, rules in per_file.items()
                )
                if not has_test_s101:
                    issues.append("启用了安全规则 S，但未在 per-file-ignores 中为测试文件放宽 S101")

            conflicts = (selected & FORMATTER_CONFLICT_RULES) - ignored
            if conflicts:
                issues.append(f"规则 {sorted(conflicts)} 与 ruff format 存在冲突，请移出 select 或加入 ignore")

            return issues


        bad_cfg = """
        [tool.ruff]
        select = ["E", "F"]

        [tool.ruff.lint]
        select = ["E", "F", "S", "COM812"]
        """

        good_cfg = """
        [tool.ruff]
        target-version = "py312"

        [tool.ruff.lint]
        select = ["E", "F", "I", "B", "UP", "S", "RUF"]
        ignore = ["E501"]

        [tool.ruff.lint.per-file-ignores]
        "tests/**/*.py" = ["S101"]
        """

        print("bad_cfg 检出数量:", len(audit_ruff_config(bad_cfg)))
        for item in audit_ruff_config(bad_cfg):
            print(" -", item)
        print("good_cfg 检出结果:", audit_ruff_config(good_cfg))
        ```

        输出：

        ```text
        bad_cfg 检出数量: 4
         - 检测到已废弃的 [tool.ruff] 顶层 select/ignore，请迁入 [tool.ruff.lint]
         - 建议启用 RUF 或 RUF100 规则，自动检测失效的 # noqa 注释
         - 启用了安全规则 S，但未在 per-file-ignores 中为测试文件放宽 S101
         - 规则 ['COM812'] 与 ruff format 存在冲突，请移出 select 或加入 ignore
        good_cfg 检出结果: []
        ```

??? question "习题 3：用 `tokenize` 扫描裸 `# noqa` 注释并设计老仓库落地步骤"

    假设要将一个 5 万行的历史 Python 仓库迁移到 Ruff，完成两项任务：

    1. 编写基于标准库 `tokenize` 的函数 `find_bare_noqa(source: str) -> list[tuple[int, str]]`，识别源码注释中所有未指定规则码的裸 `# noqa`（忽略大小写），同时不误报字符串字面量里的 `"# noqa"` 文本；
    2. 总结该仓库分阶段落地的 4 个关键步骤。

    ??? note "参考解答"

        1. 使用 `tokenize.generate_tokens` 只检查真正的 `COMMENT` Token，可以避免字符串字面量或文档字符串中的 `# noqa` 造成误报：

        ```python
        import io
        import re
        import tokenize

        _BARE_NOQA_RE = re.compile(r"#\s*noqa\b(?!\s*:\s*[A-Za-z]+\d+)", re.IGNORECASE)


        def find_bare_noqa(source: str) -> list[tuple[int, str]]:
            violations: list[tuple[int, str]] = []
            tokens = tokenize.generate_tokens(io.StringIO(source).readline)
            for tok in tokens:
                if tok.type == tokenize.COMMENT and _BARE_NOQA_RE.search(tok.string):
                    violations.append((tok.start[0], tok.string.strip()))
            return violations


        sample_source = '''
        doc = "文档字符串里提到 # noqa 不应被误报"
        import os  # noqa
        import sys  # noqa: F401
        x = 1  # NOQA  -- 忘记写规则码
        '''

        print("捕获的裸 noqa:", find_bare_noqa(sample_source))
        ```

        输出：

        ```text
        捕获的裸 noqa: [(3, '# noqa'), (5, '# NOQA  -- 忘记写规则码')]
        ```

        2. 存量仓库落地 4 个关键步骤：
           - **独立格式化提交与 Blame 保护**：在低冲突窗口单独提交一次 `ruff format .`，立即将 Commit SHA 登记进 `.git-blame-ignore-revs`；
           - **启用核心规则并锁定增量**：在 `pyproject.toml` 开启 `E`/`F`/`I`/`B`/`UP`/`RUF100`，通过 `ruff check --add-noqa .` 或 CI Git Diff 增量门禁确保从当天起不再引入新违规；
           - **本地钩子与 CI 只读门禁并行**：配置 `.pre-commit-config.yaml`（`ruff-check --fix` + `ruff-format` + `detect-private-key`），同时在 CI 中运行只读的 `ruff check` 与 `ruff format --check`；
           - **按模块持续清债**：在日常迭代修改到历史文件时顺手移除该文件中的 `# noqa`，配合 `RUF100` 自动清除已失效豁免。

## 参考资料

- [Ruff Documentation — An extremely fast Python linter and code formatter](https://docs.astral.sh/ruff/)
- [Ruff Rules Reference](https://docs.astral.sh/ruff/rules/)
- [The Ruff Formatter & Conflicting Lint Rules](https://docs.astral.sh/ruff/formatter/)
- [pre-commit Documentation](https://pre-commit.com/)
- [git-blame Documentation (`--ignore-revs-file`)](https://git-scm.com/docs/git-blame)
- [ast — Abstract Syntax Trees (Python Standard Library)](https://docs.python.org/3/library/ast.html)
