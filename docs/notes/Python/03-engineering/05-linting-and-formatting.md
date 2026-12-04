# 代码质量门禁：Ruff 与 pre-commit

在多人协作的 Python 仓库里，最消耗工程师心力的往往不是复杂算法，而是无休止的风格争论与低级笔误——单引号还是双引号、导入语句怎么分组、忘了删未使用的变量、在默认参数里写了 `items=[]` 导致状态串台。

现代 Python 工程化的答案是**把机械性检查全部交给毫秒级工具自动裁决**：用 **`Ruff`** 一站式接管代码静态检查（Linting）与自动格式化（Formatting），再通过 **`pre-commit` + CI 双重门禁**将质量防线左移到每次代码提交之前，让人工 Code Review 彻底回归架构设计与业务逻辑本身。

---

## 静态检查（Linting）vs 自动格式化（Formatting）的本质分工

初学者常把 Linter 和 Formatter 混为一谈，但二者在编译器原理与工程边界上有着本质区别：

| 对比维度 | 自动格式化（Formatting） | 静态检查（Linting） |
| :--- | :--- | :--- |
| **核心职责** | 统一代码**视觉排版**：缩进、换行、引号、空白行、尾随逗号、长表达式折行 | 静态分析**语义与质量隐患**：潜在 Bug、未用导入、可变默认参数、安全漏洞、陈旧语法 |
| **对 AST 语义的影响** | **严格保证 AST 抽象语法树 100% 等价**，绝不改变程序运行期行为 | 诊断问题并给出修复建议；自动修复（尤其 Unsafe Fix）**可能改变运行期行为或边界表现** |
| **自动化程度** | 100% 确定性自动改写，无需人工介入，零争议（Opinionated） | 规则可按需开关；仅“安全修复（Safe Fix）”可自动改写，其余交由开发者研判 |
| **典型捕获对象** | 超过 88 字符的长行、多余空行、单双引号混用 | `def f(x=[]):`（`B006`）、未定义变量（`F821`）、`subprocess(..., shell=True)`（`S602`）、裸 `except:`（`E722`） |
| **Ruff 对应子命令** | `ruff format` | `ruff check` |

!!! tip "为什么现代工程推崇“无争议自动格式化”？"
    团队在 Code Review 中争论“括号要不要换行”属于典型的**自行车棚效应（Bikeshedding）**——把宝贵的审查注意力浪费在最不重要的排版细节上。将格式化全权交给 `ruff format`（兼容 Black 风格）并在编辑器开启 Save-on-Format 后，全仓库任意两位开发者写出的代码都会呈现高度一致的排版，Git Diff 也因此变得极度干净。

---

## `Ruff` 一体化极速工具链原理与核心工作流

在 Ruff（由 Astral 团队用 Rust 编写）出现之前，一个标准 Python 项目的质量工具链往往要同时安装并维护 **5 到 8 个独立工具**：`Flake8`（以及 `flake8-bugbear`、`flake8-comprehensions`、`flake8-bandit` 等插件）+ `Black` + `isort` + `pyupgrade` + `autoflake`。它们各自用 Python 重复解析一遍源码 AST，不仅配置分散且互相打架，在大仓库里跑一次动辄数十秒。

**Ruff 的核心突破在于架构收敛**：

1. **Rust 原生单一二进制**：无 Python 运行时启动开销，内置多线程并行遍历与本地磁盘缓存（`.ruff_cache`），速度较传统 Python 工具链提升 **10–100 倍**，上万行代码通常几十毫秒跑完。
2. **一次解析，全链路复用**：内建超过 800 条来自主流社区插件的规则以及兼容 Black 的格式化器，单一配置中心（`pyproject.toml`）即可同时替代 `Flake8` + `Black` + `isort` + `pyupgrade` + `bandit`（核心规则）+ `autoflake`。

### 开发—提交—CI 端到端质量门禁流

```mermaid
flowchart LR
    A["本地编码\nIDE 保存时自动格式化"] --> B["本地修复与检查\nruff check --fix\nruff format"]
    B --> C["git commit 触发\npre-commit 本地门禁\n(拦截私密密钥/语法/风格)"]
    C --> D["推送 PR 到远端"]
    D --> E["CI 只读门禁（严禁 --fix）\nruff check .\nruff format --check"]
    E -- "全部通过" --> F["进入人工 Code Review\n与合并流程"]
    E -- "任一失败" --> B
```

### 核心命令详解与 `--unsafe-fixes` 风险边界

| 命令 | 行为 | 典型使用场景 |
| :--- | :--- | :--- |
| `ruff check .` | 仅扫描并报告所有违规项，**不修改文件**；存在违规返回非零退出码 | 本地只读检查、**CI 门禁必备** |
| `ruff check --fix .` | 自动应用**安全修复（Safe Fixes）**，如删除未用导入、排序 import、安全语法升级 | 本地开发一键清理 |
| `ruff check --unsafe-fixes --diff .` | 仅以 Diff 形式**预览**包含不安全修复的改动，**不直接落盘** | 人工审阅后再决定是否应用 |
| `ruff check --fix --unsafe-fixes .` | 同时应用安全与不安全修复（**必须配合 `git diff` 逐行复核**） | 专项代码重构清理 |
| `ruff format .` | 按统一排版规范原地格式化所有 `.py` / `.pyi` 文件 | 本地保存或提交前 |
| `ruff format --check --diff .` | 不改写文件；若有任何文件不符合格式规范则输出 Diff 并返回非零退出码 | **CI 门禁必备** |
| `ruff rule B006` | 直接在终端查阅规则 `B006` 的详细原理、反例、正例与修复安全性说明 | 日常排错与规则选型 |

!!! warning "严守 `--unsafe-fixes` 的风险边界"
    Ruff 将自动修复严格划分为 **Safe（安全）** 与 **Unsafe（不安全）** 两类：

    - **Safe Fix**：保证不改变代码原有运行时语义（例如重排 import 顺序、把 `dict()` 改为字面量 `{}` 当确定未遮蔽内置名时）。
    - **Unsafe Fix**：可能**丢弃有意义的注释**，或在极端边界条件下**轻微改变运行期行为**（例如把 `isinstance(x, (int, float))` 在含自定义元类/异常类型检查时改写、删除看似未用但实际触发了副作用的变量赋值、自动移除可能承载文档价值的注释）。
    - **工程铁律**：日常自动化脚本和 `pre-commit` **只开启 `--fix`（默认仅安全修复）**；绝不要在无人审阅的自动化流水线中盲目开启 `--unsafe-fixes`。

#### 执行顺序黄金法则

当同时运行检查修复和格式化时，**始终先执行 `ruff check --fix`，再执行 `ruff format`**。原因很直观：`ruff check --fix` 可能会删除未用导入、重写导入分组或改写语法（例如将 `Optional[str]` 升级为 `str | None`），这会改变行宽与换行点；紧随其后执行 `ruff format`，才能确保最终产物 100% 符合排版标准。

---

## `pyproject.toml` 生产级配置模板与精选规则集解读

在现代 Ruff（0.2+ 及以后版本）中，所有 Linter 选项都归入 `[tool.ruff.lint]` 子段，Formatter 选项归入 `[tool.ruff.format]` 子段（旧版把 `select`/`ignore` 直接写在 `[tool.ruff]` 顶层的写法已被废弃）。

下面是一份面向 **Python 3.12+** 生产项目的完整配置模板，可直接放入根目录 `pyproject.toml`：

```toml
[tool.ruff]
# 目标 Python 最低版本：直接影响 UP (pyupgrade) 升级到哪一代语法
target-version = "py312"
line-length = 100
src = ["src", "tests"]
extend-exclude = ["migrations", "generated"]

[tool.ruff.lint]
# 精选高信噪比规则集：抓真实 Bug、现代语法、基础安全与测试规范
select = [
    "E",    # pycodestyle 错误
    "W",    # pycodestyle 警告
    "F",    # Pyflakes（未定义名、未用导入/变量等核心静态缺陷）
    "I",    # isort（标准库 / 第三方 / 本地导入分组与排序）
    "B",    # flake8-bugbear（高频 Python 逻辑陷阱）
    "UP",   # pyupgrade（自动升级至 Python 3.12+ 现代惯用写法）
    "SIM",  # flake8-simplify（精简冗余条件与上下文管理器）
    "S",    # flake8-bandit（基础安全审计：硬编码密钥、危险执行等）
    "PT",   # flake8-pytest-style（pytest 装饰器与断言规范）
    "RUF",  # Ruff 专属高价值规则（含 RUF100 自动清理过时 noqa）
]

ignore = [
    # 交由 ruff format 统一处理行宽折行，避免长 URL / 文档字符串误报
    "E501",
    # 若项目同时启用了 COM812 / ISC001 等规则，必须忽略以免与 ruff format 冲突
]

# 允许自动修复全部安全规则，但禁止某些需要人工审阅的规则被自动删除
fixable = ["ALL"]
unfixable = [
    "F401", # 开发中途刚写好 import 还没用到时，避免编辑器保存瞬间被删掉（按团队偏好可选）
    "F841", # 防止未用局部变量被静默删除掩盖写错变量名的 Bug
]

[tool.ruff.lint.per-file-ignores]
# 测试代码天然需要 assert (S101)，允许使用明文测试凭据 (S105/S106)
"tests/**/*.py" = ["S101", "S105", "S106"]
# 包出口文件常做 re-export（若使用 __all__ 显式导出则无需忽略 F401）
"**/__init__.py" = ["F401"]
# 独立运维脚本允许使用 subprocess 与 assert
"scripts/**/*.py" = ["S101", "S603"]

[tool.ruff.lint.isort]
known-first-party = ["my_project"]
combine-as-imports = true

[tool.ruff.format]
quote-style = "double"
indent-style = "space"
docstring-code-format = true # 连 docstring 里的 Python 示例代码块也一并格式化！
```

### 精选规则集深度解析与实战对照

不要盲目开启 `select = ["ALL"]`（800 多条规则里包含大量互相矛盾的风格偏好，例如单双引号、不同风格的 docstring 规范，噪音极高）。上述 10 组精选规则覆盖了生产项目 95% 以上的高价值检查：

| 规则前缀 | 来源 / 定位 | 典型捕获的真实问题 | 现代推荐改写 |
| :--- | :--- | :--- | :--- |
| **`E` / `W`** | `pycodestyle` | 裸 `except:`（`E722`）、`x == None`（`E711`）、缩进异常 | `except Exception:`、`x is None` |
| **`F`** | `Pyflakes` | 未定义变量（`F821`）、未用导入（`F401`）、字典重复键（`F601`）、无占位符 f-string（`F541`） | 精准清理死代码与拼写 Bug |
| **`I`** | `isort` | 导入杂乱无章，合并冲突频发 | 自动按 `stdlib` → `third-party` → `first-party` 字母序分段 |
| **`B`** | `flake8-bugbear` | 可变默认参数 `def f(x=[])`（`B006`）、循环体闭包晚绑定（`B023`）、`except` 内重抛丢上下文未写 `raise ... from err`（`B904`） | `x: list[str] \| None = None`、`raise ValueError(...) from err` |
| **`UP`** | `pyupgrade` | `Optional[int]`、`List[str]`、`super(Child, self)`、`"{}".format(x)` | `int \| None`、`list[str]`、`super()`、`f"{x}"` |
| **`SIM`** | `flake8-simplify` | 嵌套多层的 `with`（`SIM117`）、`if cond: return True else: return False`（`SIM103`） | 合并 `with (open(a) as fa, open(b) as fb):`、`return bool(cond)` |
| **`S`** | `flake8-bandit` | `subprocess.run(cmd, shell=True)`（`S602`）、`pickle.loads`（`S301`）、硬编码密码（`S105`）、`assert` 校验权限（`S101`） | 传参数列表禁 `shell=True`、环境变量注密钥、`if not ...: raise` |
| **`PT`** | `flake8-pytest-style` | `pytest.raises(Exception)` 过宽捕获（`PT011`）、无参装饰器多余括号 `@pytest.fixture()`（`PT001`） | 指定精确异常与 `match=`、统一 `@pytest.fixture` |
| **`RUF`** | Ruff 原生专属 | 类属性直接挂可变容器未标注 `ClassVar`（`RUF012`）、**已失效的僵尸 `# noqa` 注释（`RUF100`）** | 消除隐蔽类状态共享、自动保持豁免注释干净 |

!!! note "警惕 `ruff check` 与 `ruff format` 的规则冲突"
    当你使用 `ruff format` 时，Ruff 官方明确建议避免启用少数仅针对排版的 lint 规则（例如 `W191`、`E111`、`E114`、`E117`、`D206`、`D300`、`Q000`–`Q003`、`COM812`、`COM819`、`ISC001`、`ISC002`）。一旦误启用，Ruff 在运行时也会主动发出冲突警告，把冲突规则加入 `ignore` 即可。

---

## 行内精准豁免与存量老项目渐进式接入策略

### 行内豁免规范：拒绝裸 `# noqa`

任何静态分析器都有极少数合理例外（例如导出兼容符号、已知安全的特定子进程调用、需要刻意对齐的二维矩阵常量）。精准豁免必须遵守三条底线：

1. **必须写明具体规则码**：写 `# noqa: S603`，**严禁写裸 `# noqa`**（裸豁免会把同一行未来新引入的 `F821` 拼写错误或其他致命 Bug 一并静默屏蔽！）。
2. **附带简短原因注释**：让后来者在 Code Review 时明白“为什么此处例外是安全的”。
3. **开启 `RUF100` 自动清理过时豁免**：当代码重构后某条规则不再触发时，`RUF100` 会立刻报错并可自动删掉失效的 `# noqa`，防止“豁免债”越积越多。

```python
import subprocess

# 坏做法：裸 noqa 屏蔽该行全部检查，掩盖其他潜在错误
# result = subprocess.run(cmd, check=True)  # noqa

# 好做法：精准指定规则码 + 简明说明（固定可信命令列表，无 shell 注入风险）
result = subprocess.run(["git", "rev-parse", "--short", "HEAD"], check=True)  # noqa: S603, S607

# 文件级豁免：仅写在文件最顶部（例如自动生成的协议代码）
# ruff: noqa: E501, N802

# 格式化局部关闭：仅用于需要人工对齐可读性的数学矩阵或查找表
# fmt: off
ROTATION_MATRIX = [
    [ 1,  0,  0],
    [ 0,  0, -1],
    [ 0,  1,  0],
]
# fmt: on
```

### 万行历史老项目的渐进式接入三板斧

如果你接手了一个 10 万行历史代码的老仓库，直接执行 `ruff check .` 弹出 4,800 条报错，贸然一次全量修改既容易改出回归 Bug，又会让正在开发中的十几个特性分支全部合并冲突。业界成熟的渐进治理策略分三步走：

#### 1. 规则分批上线 + `ruff check --add-noqa` 快照止血

不要试图一天清零历史债，而是**先锁死增量（从今天起零新增违规）**：

```sh
# 1. 在 pyproject.toml 中先开启核心规则集（如 E, F, I, B, UP）
# 2. 对现有存量违规自动精准追加带规则码的 # noqa: XXX 注释（不修改一行执行逻辑！）
ruff check --add-noqa .

# 3. 立刻在 CI 中启用 ruff check . —— 此后任何新 PR 都不允许引入新违规！
# 4. 后续按模块排期逐个清理带有 # noqa 的历史文件
```

#### 2. Git Diff 增量门禁（完全不动存量文件）

若团队连 `--add-noqa` 的大规模注释改动也暂不想做，可以在 CI 脚本中只扫描本次 PR 新增或修改过的 Python 文件：

```sh
# 仅提取相对 main 分支新增（A）、复制（C）、修改（M）的 .py 文件并交由 Ruff 检查
git diff --name-only --diff-filter=ACM origin/main...HEAD -- '*.py' \
  | while IFS= read -r file; do
      ruff check "$file"
      ruff format --check "$file"
    done
```

#### 3. 一次性格式化 + `.git-blame-ignore-revs` 保护历史追溯

存量项目最担心的是：“一旦跑了全仓库 `ruff format .`，每个文件的每一行 `git blame` 作者全变成我了，以后怎么查某行业务逻辑当初是谁写的？”

Git 2.23+ 以及 GitHub / GitLab Web 界面原生支持 **`.git-blame-ignore-revs`** 机制，彻底解决这一痛点：

1. **纯净提交**：单独发起一个**只包含格式化改动、绝不混杂任何业务逻辑修改**的 PR，合并后记下其完整 40 位 Commit SHA（如 `9a7f3c2...`）。
2. **登记忽略清单**：在仓库根目录创建 `.git-blame-ignore-revs` 并提交进 Git：

```text
# 2026-04-01: 全仓库首次启用 ruff format 统一排版
9a7f3c2d8e1b4f6a0c9d8e7f6a5b4c3d2e1f0a9b
```

3. **本地配置关联**（GitHub/GitLab 网页端会自动读取根目录的该文件，无需额外设置）：

```sh
git config blame.ignoreRevsFile .git-blame-ignore-revs
```

此后无论是本地 `git blame`、VS Code GitLens 还是 GitHub 网页查看 Blame，都会自动穿透这次格式化提交，精准显示真正编写该行业务逻辑的原始作者与 Commit！

---

## 本地提交门禁：`pre-commit` 工作机制与 CI 双保险

工具配置好了，但如果全靠开发者“记得手动敲 `ruff check` 和 `ruff format`”，上线一周内必然失守。`pre-commit` 框架把检查自动挂载到 Git 的 `pre-commit` 钩子阶段：每次执行 `git commit` 时，它会自动拉取隔离环境里的指定版本工具，**仅对当前暂存区（Staged）变更的文件执行毫秒级检查**，发现问题立即中止提交并提示修复。

### 生产级 `.pre-commit-config.yaml` 实战配置

在仓库根目录创建 `.pre-commit-config.yaml`（注意固定具体版本号 `rev` 以确保全团队复现一致，不要写漂移的分支名）：

```yaml
default_language_version:
  python: python3.12

repos:
  # 1. 通用基础卫生与安全检查（零业务侵入、极高回报）
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v5.0.0
    hooks:
      - id: check-yaml          # 校验 YAML 语法（防止 CI 配置 / K8s 清单写炸）
      - id: check-toml          # 校验 pyproject.toml 等 TOML 语法
      - id: check-json          # 校验 JSON 语法
      - id: end-of-file-fixer   # 确保文件末尾有且仅有一个换行符
      - id: trailing-whitespace # 清除行尾多余空格
      - id: check-merge-conflict # 拦截未解决的 <<<<<<< 冲突标记
      - id: check-added-large-files
        args: ["--maxkb=1024"]  # 防止误提交大型二进制/数据集文件撑爆 Git 历史
      - id: detect-private-key  # 强力拦截误提交的 PEM / SSH / RSA 私钥文件！

  # 2. Ruff 官方一体化检查与格式化钩子
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.11.4
    hooks:
      # 第一步：先运行 Linter 并应用安全自动修复（注意：新版也可使用 id: ruff-check）
      - id: ruff-check
        args: ["--fix"]
      # 第二步：紧接着运行 Formatter 统一排版
      - id: ruff-format
```

!!! note "`ruff-pre-commit` 钩子 ID 演进提示"
    在 `ruff-pre-commit` 早期版本中，Linter 钩子名为 `id: ruff`；自 `v0.11.0+` 起官方推荐使用更语义清晰的 `id: ruff-check`（旧名 `ruff` 仍向后兼容），与 `id: ruff-format` 清晰配对。执行 `pre-commit autoupdate` 时建议顺手保持版本与项目中 `pyproject.toml` 所用 Ruff 版本一致。

### `pre-commit` 日常操作工作流

```sh
# 1. 推荐使用 uv 全局安装 pre-commit CLI（或放入项目 dev 依赖组）
uv tool install pre-commit

# 2. 在仓库内安装 Git 钩子（写入 .git/hooks/pre-commit，克隆新仓库后执行一次即可）
pre-commit install

# 3. 首次接入或修改配置后，对全仓库存量文件跑一遍体检
pre-commit run --all-files

# 4. 定期把 .pre-commit-config.yaml 中各仓库 rev 升级到最新稳定标签
pre-commit autoupdate
```

当你 `git commit` 时，若 `ruff-check --fix` 或 `ruff-format` 自动修改了文件，`pre-commit` 会刻意中止本次提交并标红——这是**有意为之的安全设计**：让你用 `git diff` 确认自动修改符合预期，再 `git add` 重新提交即可。若遇到紧急线上救火需要临时绕过钩子，可使用 `git commit --no-verify`，但随后必须由 CI 把关。

### 本地钩子 + CI 门禁的双保险架构

**绝不能只依赖本地 `pre-commit` 作为唯一防线**：新成员可能忘了执行 `pre-commit install`，有人可能用了 `--no-verify`，或者在 GitHub Web 界面直接在线改了文件。

因此生产项目必须采用**“本地自动修 + CI 严格只读判”**的双保险策略：

- **本地 `pre-commit`**：体验优先，开启 `--fix` 与自动 `ruff-format`，替开发者省去手工修改；
- **远端 CI（GitHub Actions）**：确定性优先，**严禁在 CI 中执行 `--fix` 静默改代码**，只运行只读检查命令，不通过则直接阻塞 PR 合并：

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

其中 `--output-format=github` 会将每条报错精准注解到 Pull Request 的对应代码行上，让开发者无需翻找完整 CI 日志就能一眼定位问题。

---

## 练习与实战

### 练习 1：用标准库 `ast` 验证“格式化保持语义等价”而“代码改写改变 AST”

利用 Python 标准库 `ast.parse()` 与 `ast.dump()` 编写一个校验函数 `is_ast_equivalent(src_a: str, src_b: str) -> bool`，验证：

1. 一段排版凌乱（单引号、多余空格、单行过长）的代码与经 `ruff format` 规范化排版后的代码，其 AST 结构 **100% 完全等价**；
2. 把存在可变默认参数隐患的函数 `def add_item(x, buf=[]): ...` 重构为 `def add_item(x, buf=None): ...` 后，AST 发生实质变更（不再等价）。

??? success "点击查看答案与解析"

    格式化工具（`ruff format` / `Black`）在底层验证自身正确性时，正是用类似的 AST 等价性断言确保绝不破坏程序语义：

    ```python
    import ast


    def is_ast_equivalent(src_a: str, src_b: str) -> bool:
        # include_attributes=False 忽略行号与列偏移，仅比较语法树结构与语义节点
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

    # 1. 纯排版差异（引号、空格、换行、尾随逗号）下，AST 完全一致
    assert is_ast_equivalent(messy_code, formatted_code) is True

    # 2. Linting 驱动的逻辑修复（修复 B006 可变默认参数）会实质改变 AST
    buggy_b006 = "def push(x: int, items: list[int] = []) -> list[int]:\n    items.append(x)\n    return items\n"
    fixed_b006 = (
        "def push(x: int, items: list[int] | None = None) -> list[int]:\n"
        "    if items is None:\n"
        "        items = []\n"
        "    items.append(x)\n"
        "    return items\n"
    )
    assert is_ast_equivalent(buggy_b006, fixed_b006) is False
    print("AST 语义等价校验全部通过！")
    ```

### 练习 2：编写基于 `tomllib` 的 `[tool.ruff]` 工程配置审查器

编写一个仅依赖标准库 `tomllib` 的函数 `audit_ruff_config(pyproject_toml: str) -> list[str]`，自动审计团队的 Ruff 配置是否存在以下 4 类常见工程隐患：

1. 仍在使用已废弃的顶层 `[tool.ruff].select` / `ignore`（应迁入 `[tool.ruff.lint]`）；
2. 未启用 `RUF` 或 `RUF100`（无法自动清理过时的 `# noqa` 注释）；
3. 启用了安全规则 `S`，但未在 `[tool.ruff.lint.per-file-ignores]` 中为测试目录放宽 `S101`（会导致所有 `pytest` 的 `assert` 报错）；
4. 同时启用了与 `ruff format` 冲突的规则（如 `COM812` 或 `ISC001`）且未在 `ignore` 中排除。

??? success "点击查看答案与解析"

    ```python
    import tomllib

    FORMATTER_CONFLICT_RULES = {"COM812", "ISC001", "W191", "Q000"}


    def audit_ruff_config(pyproject_toml: str) -> list[str]:
        data = tomllib.loads(pyproject_toml)
        ruff = data.get("tool", {}).get("ruff", {})
        lint = ruff.get("lint", {})
        issues: list[str] = []

        # 1. 检查废弃顶层写法
        if "select" in ruff or "ignore" in ruff:
            issues.append("检测到已废弃的 [tool.ruff] 顶层 select/ignore，请迁入 [tool.ruff.lint]")

        selected = set(lint.get("select", []))
        ignored = set(lint.get("ignore", []))

        # 2. 检查是否启用了 RUF / RUF100 以清理僵尸 noqa
        if "RUF" not in selected and "RUF100" not in selected:
            issues.append("建议启用 RUF 或 RUF100 规则，自动检测失效的 # noqa 注释")

        # 3. 启用了安全规则 S 时检查测试目录 S101 豁免
        if "S" in selected or "S101" in selected:
            per_file = lint.get("per-file-ignores", {})
            has_test_s101 = any(
                "test" in pattern.lower() and ("S101" in rules or "S" in rules)
                for pattern, rules in per_file.items()
            )
            if not has_test_s101:
                issues.append("启用了安全规则 S，但未在 per-file-ignores 中为测试文件放宽 S101 (assert)")

        # 4. 检查与 ruff format 冲突的规则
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

    bad_issues = audit_ruff_config(bad_cfg)
    assert len(bad_issues) == 4
    assert audit_ruff_config(good_cfg) == []
    print("不合规项检测成功:", bad_issues)
    ```

### 练习 3：编写裸 `# noqa` 巡检脚本并设计老仓库渐进治理清单

假设你正在把一个 5 万行的历史 Python 仓库迁移到 Ruff，请：

1. 编写一段基于标准库 `tokenize` 的 Python 巡检脚本，准确识别源码注释中所有**不合规的裸 `# noqa`**（即未携带 `: <规则码>` 的豁免注释），同时**不会误报**字符串字面量里的 `"# noqa"` 文本；
2. 简要列出该 5 万行仓库无痛落地的 4 个关键步骤。

??? success "点击查看答案与解析"

    **1. 基于 `tokenize` 词法分析器的精准扫描脚本**（相比直接全文正则，`tokenize` 只检查真正的 `COMMENT` Token，绝不会把代码字符串里的 `"# noqa"` 误判为注释）：

    ```python
    import io
    import re
    import tokenize

    # 匹配裸 "# noqa"（后面没有紧跟冒号和具体规则码），允许大小写与空格变体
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

    found = find_bare_noqa(sample_source)
    assert found == [(3, "# noqa"), (5, "# NOQA  -- 忘记写规则码")]
    print("精准捕获裸 noqa 违规行:", found)
    ```

    **2. 5 万行历史仓库无痛落地 4 步清单**：
    1. **独立格式化提交 + Blame 保护**：在业务冻结窗口单独跑一次 `ruff format .` 并合入独立 Commit，立刻将 Commit SHA 写入根目录 `.git-blame-ignore-revs`，保护全团队历史追溯体验。
    2. **配置基础规则 + 快照止血**：在 `pyproject.toml` 启用 `E`/`F`/`I`/`B`/`UP`/`RUF100`，对存量历史违规执行 `ruff check --add-noqa .` 精准标号（或采用 CI Git Diff 增量门禁），确保**当天起零新增违规**。
    3. **本地 `pre-commit` + CI 双保险**：上线 `.pre-commit-config.yaml`（`ruff-check --fix` + `ruff-format` + `detect-private-key`），同时在 CI 中配置只读的 `ruff check` 与 `ruff format --check` 阻塞不合规 PR。
    4. **分模块按迭代消债**：在后续迭代中，要求修改到哪个老模块就顺手清理该模块里的 `# noqa` 历史债，配合 `RUF100` 自动清除已失效豁免，逐步逼近零豁免健康基线。
