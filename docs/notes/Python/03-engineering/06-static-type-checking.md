# 静态类型检查工程实践

在第一章 [类型注解系统](../01-language/10-type-annotations.md) 中，我们已经系统学习了 Python 类型注解的语法体系（PEP 484 / 585 / 695 泛型、`Protocol`、`TypedDict`、`TypeIs` 等）。但在真实工程中，**写了类型注解如果不接入静态类型检查器（Static Type Checker），那些注解就只是不会报警的“昂贵注释”**——只要一次重构漏改了某个调用点，依然会带着隐患上线。

本文聚焦类型系统在**工程落地层面**的全部核心问题：如何在 `mypy`、`Pyright`、`basedpyright` 及新兴 Rust 检查器间选型、如何写出生产级 `pyproject.toml` 严格配置、如何处理没有类型信息的第三方依赖与内部老库、如何高效排查高频类型报错并规范压制注释，以及如何带领一个存量无类型大仓库平滑演进到严格类型门禁。

---

## 现代 Python 静态类型检查器选型全景

Python 官方并未将静态类型检查器内置进 CPython，而是通过 PEP 规范定义了开放的类型标准，催生了多款各具优势的检查器实现：

| 检查器 | 实现语言 / 维护方 | 性能与增量反馈 | 核心优势与生态特点 | 典型适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **`mypy`** | Python + `mypyc` 编译 / 社区核心维护 | 中等（支持 `dmypy` 守护进程增量缓存） | **最成熟、参考级标准实现**；插件生态最丰富（`django-stubs`、`pydantic.mypy`、`sqlalchemy` 插件） | 重度依赖 Django ORM / 复杂插件生态、或团队长期沿用 `mypy` 的大型后端项目 |
| **`Pyright`** | TypeScript（Node.js）/ Microsoft | **极快**，大仓库秒级完成 | **VS Code Pylance 内核**（本地 IDE 与 CI 结果 100% 一致）；控制流缩窄、泛型与 `Protocol` 推导极强 | 使用 VS Code / Cursor 为主力 IDE、追求极致检查速度与更强推导能力的现代项目 |
| **`basedpyright`** | TypeScript（附带 `uv`/pip 封装）/ 社区 | 极快（基于 Pyright 分支） | 默认提供更严格且开箱合理的 `recommended` 模式；内建未用忽略注释检测、基线文件（Baseline）支持及 Pylance 独享增强特性 | 希望免去 Node.js 手动折腾、一步到位获得严格开箱体验的新项目 |
| **`ty` / `Pyrefly`** | **Rust** / Astral（`ty`）、Meta（`Pyrefly`） | **毫秒级超高速**（面向百万行代码设计） | 新一代 Rust 原生类型检查器兼语言服务器（LSP），无需 Node.js，与 `uv`/`Ruff` 工具链高度契合；生态仍在快速迭代成熟中 | 关注前沿工具链、中小型项目尝鲜或超大型 Monorepo 增量性能评估 |

!!! tip "工程选型铁律：明确唯一的 CI 裁决检查器"
    不同类型检查器在类型推断启发式算法、边界情况（如部分 `Any` 传播、自定义插件行为）上存在细微差异。团队应：

    1. **选定唯一一款工具作为 CI 最终裁决者**（如统一用 `mypy`，或统一用 `Pyright` / `basedpyright`），不要在同一套代码库里无意义地同时强迫所有 PR 通过两套检查器的互斥规则；
    2. 若选择 `Pyright` / `basedpyright`，可将它直接纳入 `uv` 的 `[dependency-groups] dev` 并锁死版本，确保本地开发与 CI 行为字节级一致；
    3. 对于新兴 Rust 检查器（`ty` / `Pyrefly`），目前建议在 CI 中作为非阻塞（`continue-on-error`）试验阶段观察，待其覆盖项目全部关键特性后再切换为主门禁。

---

## 在 `pyproject.toml` 中配置工程级严格检查

类型检查器的默认配置为了兼容历史代码通常极其宽松（例如 `mypy` 默认甚至**完全不检查未标注类型的函数体内部**！）。新建项目必须在 `pyproject.toml` 中显式拉高严格度。

### 1. `[tool.mypy]` 生产级配置模板与开关拆解

```toml
[tool.mypy]
python_version = "3.12"
files = ["src", "tests"]

# 一键开启全套官方严格模式（核心推荐！）
strict = true

# 超出 strict = true 的额外高价值错误码，强烈建议手动开启
enable_error_code = [
    "ignore-without-code", # 强制要求写 # type: ignore[error-code]，禁止裸忽略
    "redundant-expr",      # 捕获恒真/恒假的冗余条件表达式
    "truthy-bool",         # 捕获在 if 中误把永真对象（如函数对象或容器）当布尔判断
]

# 输出更友好的终端诊断信息
show_error_codes = true
pretty = true

# 若项目使用 Pydantic v2，可按需启用官方插件增强模型推导
# plugins = ["pydantic.mypy"]

# 针对个别确实无类型存根的第三方库，精准局部豁免（绝不在顶层全局开启！）
[[tool.mypy.overrides]]
module = ["legacy_sdk", "legacy_sdk.*"]
ignore_missing_imports = true
```

如果你需要理解 `strict = true` 背后到底打开了哪些开关，或者在存量项目中需要**逐项渐进开启**，下表列出了最核心的子选项含义：

| `mypy` 选项 | 属于 `strict`? | 工程作用说明 |
| :--- | :---: | :--- |
| `check_untyped_defs = true` | 是 | **即便是没有类型注解的函数，也检查其函数体内部的类型错误**（存量项目第一步必开！） |
| `disallow_untyped_defs = true` | 是 | 禁止编写完全不写参数或返回值注解的函数定义 |
| `disallow_incomplete_defs = true` | 是 | 禁止“只给一部分参数写了注解、漏掉其余参数或返回值”的半吊子签名 |
| `warn_return_any = true` | 是 | 函数声明返回具体类型（如 `-> int`）但实际返回 `Any` 时发出告警，阻断 `Any` 传染 |
| `warn_unused_ignores = true` | 是 | 自动揪出已经不再触发报错的过期 `# type: ignore[...]` 注释，保持代码库整洁 |
| `warn_redundant_casts = true` | 是 | 揪出多余的 `typing.cast()` 调用（表达式本身就已经是目标类型） |
| `strict_equality = true` | 是 | 拦截永远不可能相等的跨类型比较（例如 `user_id == "1001"` 当 `user_id: int` 时直接报错！） |
| `no_implicit_reexport = true` | 是 | 强制要求在 `__init__.py` 中通过 `__all__` 或 `from .x import Foo as Foo` 显式声明对外导出的符号 |

### 2. `[tool.pyright]` 与 `[tool.basedpyright]` 生产级配置模板

Pyright 将严格度归纳为 `off` / `basic` / `standard` / `strict` 四个预设档位（`basedpyright` 在此基础上增加了开箱体验极佳的 `recommended` 与 `all`）：

| `typeCheckingMode` | 严格度定位 | 核心差异与适用阶段 |
| :--- | :--- | :--- |
| **`basic`** | 轻量防明显 Bug | 容忍大量 `Unknown` / 未标注代码，适合刚接手的老项目摸底 |
| **`standard`** | **实用平衡默认档** | 检查参数类型、属性访问、`None` 安全、返回值一致性，但不强制所有符号消灭 `Unknown` |
| **`strict`** | **工程严格满配档** | 禁止隐式 `Unknown` 泄漏、强制完整泛型参数、严格成员访问与未用变量检查（新项目首选） |

```toml
[tool.pyright]
pythonVersion = "3.12"
include = ["src", "tests"]
exclude = ["**/__pycache__", ".venv", "build", "dist"]
stubPath = "typings"

# 新项目推荐直接启用 "strict"；存量演进项目可先从 "standard" 起步
typeCheckingMode = "strict"

# 即使在 standard 模式下也强烈建议升级为 error 的高价值规则
reportUnnecessaryTypeIgnoreComment = "error"
reportUnnecessaryComparison = "error"
reportImplicitStringConcatenation = "warning"
```

---

## 第三方依赖缺失类型信息的全套工程方案

接入类型检查器后，团队遇到的第一个现实拦路虎几乎总是：

```text
error: Cannot find implementation or library stub for module named "some_vendor_pkg"  [import-not-found]
```

切忌一遇到这个报错就在配置顶层无脑写上 `ignore_missing_imports = true`！请严格按以下四级决策树处理：

```mermaid
flowchart TD
    A["导入第三方库报\nimport-not-found / missing stubs"] --> B{"该库是你自己或\n内部团队维护的包?"}
    B -- "是" --> C["方案 1：遵循 PEP 561\n在包目录放空文件 py.typed 并确保打包进 Wheel"]
    B -- "否" --> D{"PyPI / typeshed 上是否有\n官方或社区存根包 (types-xxx)?"}
    D -- "有" --> E["方案 2：将 types-xxx 加入\n[dependency-groups] dev 开发依赖"]
    D -- "无" --> F{"该库是否为核心高频依赖\n且 API 表面积可控?"}
    F -- "是" --> G["方案 3：在 stubs/ 或 typings/\n手写精准 .pyi 存根文件"]
    F -- "否（边缘小库）" --> H["方案 4：仅在 [[tool.mypy.overrides]]\n按模块名精准局部 ignore_missing_imports"]
```

### 方案 1：PEP 561 `py.typed` 标记文件原理（库作者必知）

很多库作者踩过一个隐蔽大坑：明明给自己的开源包写了 100% 完整的 Type Hints，发布到 PyPI 后，下游用户装上跑 `mypy` 却依然报错 `Library stubs not installed`！

原因在于 **PEP 561 规定**：静态类型检查器默认**不会**去解析第三方 `site-packages` 中的内联类型注解（避免把尚未维护好类型的老库误判报错），**除非该包的顶层目录中存在一个名为 `py.typed` 的空标记文件**：

```text
src/
└── my_awesome_lib/
    ├── __init__.py
    ├── client.py
    └── py.typed       # 0 字节空文件即可，声明本包遵循 PEP 561 提供内联类型
```

使用现代构建后端（如 `hatchling` / `uv_build`）打包 `src/my_awesome_lib/` 时，默认会把包内的 `py.typed` 一并打入 `.whl` 产物；若使用旧式 `setuptools`，则务必在 `pyproject.toml` 中确认启用了 `include-package-data = true` 或 `[tool.setuptools.package-data]`，并在打包后用 `unzip -l dist/*.whl | grep py.typed` 复核确认。

### 方案 2：安装独立存根包（Stub Packages）

许多历史悠久的热门库（如 `requests`、`PyYAML`、`redis`、`psycopg2`、`boto3`）本身不含内联类型，而是由 Python 官方 `typeshed` 或社区发布独立的存根包（命名规范通常为 `types-<pkg>` 或 `<pkg>-stubs`）：

```sh
# 仅放入 dev 依赖组，切勿塞进生产运行时 [project.dependencies]！
uv add --dev types-requests types-PyYAML types-redis
```

`mypy` 与 `Pyright` 会自动发现虚拟环境中安装的 `*-stubs` 存根包，无需任何额外配置。

### 方案 3：为内部老库或 C 扩展手写 `.pyi` 存根文件

当公司内部有一个无类型的遗留 SDK、或者封装了 C/Rust 扩展（`.so`/`.pyd`）而缺失类型声明时，可以在仓库中创建独立的 `stubs/`（或 `typings/`）目录，只为你实际调用到的公开接口手写 **`.pyi` 存根文件**（Stub File）：

- `.pyi` 文件只保留模块、类、函数的**类型签名与文档契约**，不执行任何真实逻辑，函数体一律用省略号 `...` 占位；
- `.pyi` 文件中所有前向引用默认延迟求值，且不会对运行期产生任何性能影响。

示例：为假想的无类型模块 `legacy_crypto` 编写 `stubs/legacy_crypto/__init__.pyi`：

```python
# stubs/legacy_crypto/__init__.pyi
from collections.abc import Buffer

DEFAULT_ROUNDS: int

class CryptoError(Exception): ...

def hmac_sha256(key: bytes, payload: Buffer, *, rounds: int = ...) -> str: ...
def verify_signature(key: bytes, payload: Buffer, expected_hex: str) -> bool: ...
```

接着在 `pyproject.toml` 中声明存根目录即可立即生效：

```toml
[tool.mypy]
mypy_path = "stubs"

[tool.pyright]
stubPath = "stubs"
```

### 方案 4：局部覆盖 `[[tool.mypy.overrides]]`（严禁全局开启）

对于极少数调用面很小、不值得手写存根的边缘无类型库，应使用 `[[tool.mypy.overrides]]` 将 `ignore_missing_imports = true` **严格锁死在具体模块名上**：

```toml
[[tool.mypy.overrides]]
module = ["obscure_vendor_lib", "obscure_vendor_lib.*"]
ignore_missing_imports = true
```

!!! warning "绝对不要在 `[tool.mypy]` 顶层开启全局 `ignore_missing_imports = true`"
    全局开启 `ignore_missing_imports = true` 会导致严重隐患：当你不小心把内部模块名拼错（例如把 `from myapp.services import billing` 错写成 `from myapp.servies import billing`）或重构删掉了一个子模块时，`mypy` 不会报 `import-not-found`，而是把它静默当作 `Any` 全部放行，直到线上运行期抛出 `ModuleNotFoundError`！

---

## 真实诊断排错与精准压制规范

真正用好静态类型检查器，核心不在于“怎么用 `# type: ignore` 把报错藏起来”，而在于**读懂报错背后暴露的真实设计缺陷**。

### 四类最高频报错的根因与标准修复模式

#### 1. `Optional` / `T | None` 未缩窄（`Item "None" has no attribute ...`）

当你从字典 `.get()` 或数据库查询拿到 `User | None` 直接访问 `.email` 时，静态检查器会立刻拦截潜在的线上 `AttributeError`。标准修复方式是使用**早返回守卫（Guard Clause）**完成控制流类型缩窄：

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    uid: int
    email: str


def get_display_domain(users: dict[int, User], uid: int) -> str:
    user = users.get(uid)  # 推导类型: User | None
    # 早返回守卫：执行过该分支后，静态检查器确定下方 user 的类型已缩窄为 User
    if user is None:
        return "anonymous.local"
    return user.email.split("@", maxsplit=1)[-1]


assert get_display_domain({1: User(1, "alice@example.com")}, 1) == "example.com"
assert get_display_domain({}, 99) == "anonymous.local"
```

#### 2. 容器型变陷阱：`list[Dog]` 不能传给 `list[Animal]`（不变性 Invariance）

新手常困惑：“`Dog` 明明是 `Animal` 的子类，为什么把 `list[Dog]` 传给接收 `list[Animal]` 的函数时，mypy 会报 `Argument 1 has incompatible type "list[Dog]"; expected "list[Animal]"`？”

这并非检查器太死板，而是防止严重类型破坏：**`list` 是可变容器（Invariant，不变）**——如果函数内部执行了 `animals.append(Cat())`，调用方手里原本纯粹的 `list[Dog]` 就会被悄悄塞进一只 `Cat`！

**标准修复**：只要函数不需要修改入参容器，一律将参数类型改为只读的**协变（Covariant）抽象接口** `Sequence[Animal]`（或只读字典 `Mapping[str, Animal]`）：

```python
from collections.abc import Sequence


class Animal:
    def __init__(self, name: str) -> None:
        self.name = name


class Dog(Animal):
    pass


# 反例：def list_names(animals: list[Animal]) -> list[str]: ...
# 正例：Sequence[T] 是只读协变协议，安全接受 list[Dog]、tuple[Dog, ...] 等任意子类型序列
def list_names(animals: Sequence[Animal]) -> list[str]:
    return [a.name for a in animals]


dogs: list[Dog] = [Dog("Buddy"), Dog("Max")]
assert list_names(dogs) == ["Buddy", "Max"]
```

#### 3. 异构字典 `dict[str, Any]` 引发的类型传染与键名误拼

当业务代码到处传递 `payload: dict[str, object]` 或 `dict[str, Any]` 时，静态检查器无法知道 `payload["amount"]` 到底是 `int` 还是 `str`，也抓不出 `payload["amout"]` 的拼写错误。

**标准修复**：在接口边界用 `TypedDict`（面向 JSON / 字典协议）或 `dataclass`（面向内部领域对象）固化每个字段的精确契约：

```python
from typing import NotRequired, TypedDict


class OrderPayload(TypedDict):
    order_id: str
    amount_cents: int
    coupon_code: NotRequired[str]


def compute_payable_cents(order: OrderPayload) -> int:
    # 静态检查器精确知道 amount_cents 是 int，拼错键名会立刻报 TypedDict key error
    discount = 500 if order.get("coupon_code") == "VIP5" else 0
    return max(0, order["amount_cents"] - discount)


assert compute_payable_cents({"order_id": "O-1", "amount_cents": 2000, "coupon_code": "VIP5"}) == 1500
```

#### 4. `typing.cast()` vs `assert isinstance(...)` 的安全边界

面对静态检查器一时推导不出来的动态返回值（例如 `json.loads()`），很多开发者习惯随手写 `cast(UserDict, data)` 消红线——这是极其危险的反模式：

| 手段 | 运行期行为 | 安全性与适用边界 |
| :--- | :--- | :--- |
| **`typing.cast(T, x)`** | **零运行期检查**，直接原样返回 `x`（相当于对编译器口头保证“相信我它就是 `T`”） | **高风险**：一旦运行期实际类型不符，错误会带着假类型继续向深处传播；**仅限**内部可信不变量、检查器推导局限处慎用 |
| **`if not isinstance(x, T): raise ...`** / `TypeIs` / Pydantic | **真正执行运行期校验**并同步触发静态类型缩窄 | **外部不可信输入（HTTP / JSON / 文件 / 环境变量）唯一安全选择** |
| **`assert isinstance(x, T)`** | 运行期校验（但在 `python -O` 优化模式下会被跳过！） | 适合内部不可能违背的逻辑不变量与测试代码，**不要用于安全鉴权或外部用户输入校验** |

### 精准压制规范与交互式类型调试神器

#### 1. 必须带精确错误码压制，严禁裸 `# type: ignore`

确有极少数场景无法避开检查器局限时，必须标注精确错误码并说明原因：

```python
# 坏做法：裸忽略会掩盖同一行未来新增的拼写错误或真实类型 Bug
# value = dynamic_call(x)  # type: ignore

# 好做法：精准指定错误码（mypy 与 Pyright 分别支持精确错误码）
# value = dynamic_call(x)  # type: ignore[arg-type]
# value = dynamic_call(x)  # pyright: ignore[reportArgumentType]
```

配合前文开启的 `warn_unused_ignores = true` 与 `enable_error_code = ["ignore-without-code"]`（Pyright 对应 `reportUnnecessaryTypeIgnoreComment = "error"`），任何不规范或已过时的压制注释都会在 CI 中自动暴露。

#### 2. 用 `typing.reveal_type()` 与 `typing.assert_type()` 交互调试与做类型单测

当你疑惑“为什么检查器认为这个变量类型不对”时，不必瞎猜——Python 3.11+ 标准库 `typing` 直接提供了两个调试利器：

- **`reveal_type(expr)`**：静态检查器在分析到该行时会输出 `Revealed type is "..."` 诊断信息；在运行期它会将对象运行时类型打印到 `stderr` 并原样返回 `expr`（注意：调试完毕后务必删掉，不要提交进生产代码）。
- **`assert_type(expr, ExpectedType)`**：**类型契约回归测试神器**！静态检查器严格校验 `expr` 的推导类型是否与 `ExpectedType` **完全一致**（连把 `int` 退化成 `Any` 都能精准抓出！），而在运行期则是零开销空操作，非常适合放进测试套件保护复杂泛型 API 不退化。

```python
from typing import assert_type, reveal_type


def parse_port(raw: str | int) -> int:
    if isinstance(raw, int):
        assert_type(raw, int)  # 锁定缩窄后的静态类型确为 int
        return raw
    assert_type(raw, str)      # 锁定此处静态类型确为 str
    return int(raw.strip())


port = parse_port(" 8080 ")
assert_type(port, int)
# 调试时可临时调用 reveal_type(port) 查看静态检查器推导出的精确类型
returned = reveal_type(port)
assert returned == 8080
```

---

## 存量无类型代码库的渐进式严格化路线图

面对一个运行多年、拥有数万行无类型代码的存量仓库，一次性打开全局 `strict = true` 只会换来上万条报错和团队抵触。经过大型工程验证的**四阶段棘轮（Ratchet）路线图**如下：

```mermaid
flowchart LR
    P0["Phase 0：建立 CI 基线\n配置基本 pyproject.toml\n按模块隔离缺失存根"] --> P1["Phase 1：函数体内轻检\n全局开启 check_untyped_defs\n与 warn_unused_ignores"]
    P1 --> P2["Phase 2：按模块分批转严\n由边缘纯逻辑向核心推进\n逐模块启用 disallow_untyped_defs"]
    P2 --> P3["Phase 3：全局严格 + 棘轮锁死\n默认 strict = true\n仅遗留清单放宽且只减不增"]
```

### 推进顺序与“棘轮”配置实战

推进顺序遵循**“先叶子节点、后核心主干”**原则：先从无外部依赖的纯数据结构、工具模块和领域模型（Domain Models / Schemas）入手，因为一旦底层数据契约有了精确类型，上层 Service 与 API 层就能顺理成章地自动享受到类型推导收益。

在 Phase 2 到 Phase 3 过渡期间，最佳实践是**把全局默认切为严格模式，同时把尚未改造的老模块显式登记到一份“只减不增的遗留豁免清单”中**——这样任何**新建的模块从第一天起就自动享受 100% 严格检查**，绝不再新增无类型技术债：

```toml
[tool.mypy]
python_version = "3.12"
strict = true
warn_unused_ignores = true
enable_error_code = ["ignore-without-code"]

# 棘轮机制：新模块自动继承上方 strict = true；仅以下老模块暂缓强制签名注解，每迭代摘除一个！
[[tool.mypy.overrides]]
module = [
    "myapp.legacy_billing.*",
    "myapp.old_importer.*",
]
disallow_untyped_defs = false
disallow_incomplete_defs = false
# 即使对老模块，依然保持函数体内部检查，防止明显运行时 Bug！
check_untyped_defs = true
```

同时可以定期在 CI 中采集量化进度指标，让类型治理成果可视化：

- `mypy --html-report ./mypy-report src/`（或 `--txt-report`）生成每个文件的精确类型覆盖率百分比；
- `pyright --stats` 统计全仓库绑定符号的精确类型占比；
- 在 `basedpyright` 中还可利用 `--writebaseline` 生成基线快照文件，确保报错数量只减不增。

---

## 练习与实战

### 练习 1：修复四类典型静态类型工程报错并用 `assert_type` 锁定契约

下面这段代码虽然在当前单测输入下勉强能跑通，但隐藏了 **4 个典型的静态类型工程问题**：未缩窄的 `None` 访问、可变容器参数不变性导致无法传入子类列表、使用 `dict[str, Any]` 丢失键约束、以及用 `cast()` 掩盖外部 JSON 数据的未校验风险。请将其重构为严格类型安全版本，并用 `assert_type` 锁定关键类型契约并运行验证。

```python
from typing import Any, cast


class Metric:
    def __init__(self, value: float) -> None:
        self.value = value


class LatencyMetric(Metric):
    pass


def average_metrics(items: list[Metric]) -> float:
    return sum(m.value for m in items) / len(items)


def extract_timeout(config: dict[str, Any]) -> int:
    # 隐患：直接 cast 不做任何运行期检查；键缺失或值类型错误会在下游静默传播
    return cast(int, config.get("timeout"))
```

??? success "点击查看答案与解析"

    ```python
    from collections.abc import Sequence
    from typing import NotRequired, TypedDict, assert_type


    class Metric:
        def __init__(self, value: float) -> None:
            self.value = value


    class LatencyMetric(Metric):
        pass


    class ServiceConfig(TypedDict):
        endpoint: str
        timeout: NotRequired[int | None]


    # 1. 参数从不变的 list[Metric] 改为协变只读 Sequence[Metric]，安全接受 list[LatencyMetric]
    def average_metrics(items: Sequence[Metric]) -> float:
        if not items:
            return 0.0
        return sum(m.value for m in items) / len(items)


    # 2. 用 TypedDict 替代 dict[str, Any]，并用运行期 isinstance + None 守卫替代危险的 cast()
    def extract_timeout(config: ServiceConfig, *, default: int = 30) -> int:
        raw = config.get("timeout")
        if raw is None:
            return default
        if not isinstance(raw, int) or isinstance(raw, bool):
            raise TypeError(f"timeout 必须为整数，收到: {type(raw).__name__}")
        assert_type(raw, int)
        return raw


    latencies: list[LatencyMetric] = [LatencyMetric(12.5), LatencyMetric(17.5)]
    avg = average_metrics(latencies)
    assert_type(avg, float)
    assert avg == 15.0

    cfg_a: ServiceConfig = {"endpoint": "https://api.example.com", "timeout": 10}
    cfg_b: ServiceConfig = {"endpoint": "https://api.example.com"}
    assert extract_timeout(cfg_a) == 10
    assert extract_timeout(cfg_b) == 30
    print("四类类型工程问题重构与运行验证全部通过！")
    ```

### 练习 2：编写 `pyproject.toml` 与源码类型卫生联合审计脚本

编写一个纯标准库（`tomllib` + `tokenize` + `re`）审计脚本，同时完成两项工程门禁检查：

1. **审计 `[tool.mypy]` 配置**：
   - 拦截在 `[tool.mypy]` 顶层开启 `ignore_missing_imports = true` 的反模式（只允许出现在 `[[tool.mypy.overrides]]` 中）；
   - 检查是否开启了 `strict = true` 或显式开启了 `warn_unused_ignores = true`；
   - 检查是否在 `enable_error_code` 中启用了 `"ignore-without-code"`。
2. **审计源码注释**：准确揪出不带精确错误码的裸 `# type: ignore`（同时忽略字符串字面量里的文本，放行 `# type: ignore[arg-type]`）。

??? success "点击查看答案与解析"

    ```python
    import io
    import re
    import tokenize
    import tomllib

    # 匹配裸 "# type: ignore"（后面未紧跟 "[error-code]"）
    _BARE_TYPE_IGNORE_RE = re.compile(r"#\s*type:\s*ignore\b(?!\s*\[[a-z0-9\-,\s]+\])", re.IGNORECASE)


    def audit_mypy_config(pyproject_toml: str) -> list[str]:
        data = tomllib.loads(pyproject_toml)
        mypy = data.get("tool", {}).get("mypy", {})
        issues: list[str] = []

        if mypy.get("ignore_missing_imports") is True:
            issues.append("禁止在 [tool.mypy] 顶层开启全局 ignore_missing_imports，请改用 [[tool.mypy.overrides]] 按模块限定")

        is_strict = mypy.get("strict") is True
        if not is_strict and mypy.get("warn_unused_ignores") is not True:
            issues.append("建议开启 strict = true 或显式启用 warn_unused_ignores = true")

        enabled_codes = set(mypy.get("enable_error_code", []))
        if "ignore-without-code" not in enabled_codes:
            issues.append("建议在 enable_error_code 中加入 'ignore-without-code'，禁止裸 # type: ignore")

        return issues


    def find_bare_type_ignores(source: str) -> list[tuple[int, str]]:
        violations: list[tuple[int, str]] = []
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT and _BARE_TYPE_IGNORE_RE.search(tok.string):
                violations.append((tok.start[0], tok.string.strip()))
        return violations


    bad_toml = """
    [tool.mypy]
    python_version = "3.12"
    ignore_missing_imports = true
    """

    good_toml = """
    [tool.mypy]
    python_version = "3.12"
    strict = true
    enable_error_code = ["ignore-without-code"]

    [[tool.mypy.overrides]]
    module = ["legacy_vendor.*"]
    ignore_missing_imports = true
    """

    assert len(audit_mypy_config(bad_toml)) == 3
    assert audit_mypy_config(good_toml) == []

    code = '''
    msg = "示例文案里的 # type: ignore 不算违规"
    a = func_a()  # type: ignore
    b = func_b()  # type: ignore[arg-type]
    c = func_c()  # type: ignore  # 忘记写错误码
    '''
    bare_hits = find_bare_type_ignores(code)
    assert bare_hits == [(3, "# type: ignore"), (5, "# type: ignore  # 忘记写错误码")]
    print("mypy 配置与裸 type: ignore 联合审计通过！")
    ```

### 练习 3：验证 `.pyi` 存根合规性与 PEP 561 `py.typed` 打包检查

假设你要在 CI 中增加一道自定义校验，确保团队维护的手写存根文件（`.pyi`）与发布的内部包符合工程规范。请利用标准库 `ast` 与 `pathlib` 在临时目录中模拟并实现两个检查函数：

1. `validate_stub_source(pyi_source: str) -> list[str]`：解析 `.pyi` 源码，校验所有顶层函数都同时具备**返回值类型注解**，且函数体只包含纯省略号 `...`（不包含误写进存根的实现逻辑）；
2. `check_pep561_package(pkg_dir: Path) -> bool`：验证包根目录同时包含 `__init__.py` 与 PEP 561 标记文件 `py.typed`。

??? success "点击查看答案与解析"

    ```python
    import ast
    import tempfile
    from pathlib import Path


    def validate_stub_source(pyi_source: str) -> list[str]:
        tree = ast.parse(pyi_source)
        errors: list[str] = []

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.returns is None:
                    errors.append(f"存根函数 {node.name}() 缺少返回值类型注解")

                # 合法的 .pyi 函数体应仅由单个 Ellipsis (...) 表达式组成
                is_pure_ellipsis = (
                    len(node.body) == 1
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and node.body[0].value.value is Ellipsis
                )
                if not is_pure_ellipsis:
                    errors.append(f"存根函数 {node.name}() 不应包含具体实现语句，请仅保留 '...'")

        return errors


    def check_pep561_package(pkg_dir: Path) -> bool:
        return (pkg_dir / "__init__.py").is_file() and (pkg_dir / "py.typed").is_file()


    valid_pyi = """
    def sign(key: bytes, data: bytes) -> str: ...
    async def fetch_status(url: str, *, timeout: float = ...) -> int: ...
    """

    invalid_pyi = """
    def bad_missing_ret(x: int): ...
    def bad_with_body(x: int) -> int:
        return x + 1
    """

    assert validate_stub_source(valid_pyi) == []
    issues = validate_stub_source(invalid_pyi)
    assert len(issues) == 2

    with tempfile.TemporaryDirectory() as tmpdir:
        pkg = Path(tmpdir) / "my_sdk"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        assert check_pep561_package(pkg) is False

        (pkg / "py.typed").touch()
        assert check_pep561_package(pkg) is True

    print("存根规范校验与 PEP 561 py.typed 检查全部通过！检测到的错误样本:", issues)
    ```
