# 静态类型检查与错误定位

本文介绍静态类型检查的工程落地方法，包括检查器选型、`pyproject.toml` 严格度配置、第三方库缺失类型声明的处理、高频报错定位与调试，以及存量代码库的渐进收紧策略。关于类型注解语法、`Protocol`、泛型与型变规则，另见 [类型注解与接口设计](../01-language/10-type-annotations.md)。示例基于 Python 3.14，配置模板适用于 Python 3.12+。

静态类型检查器沿控制流追踪变量在每个位置可能具有的类型。多数有价值的告警出现在两个函数的边界处：上游查找操作可能返回 `None`，下游调用方却默认结果一定存在。

## 用控制流缩窄区分缺失与零值

```python
def lookup(stock: dict[str, int], code: str) -> int | None:
    return stock.get(code)


def report(value: int | None) -> str:
    if value is None:
        return "未登记"
    return f"可用 {value + 1} 件（含样品）"


for code in ("A", "B"):
    print(report(lookup({"A": 0}, code)))
```

输出：

```text
可用 1 件（含样品）
未登记
```

`if value is None:` 分支直接返回后，静态检查器能把后续路径中的 `value` 缩窄为 `int`。如果删去这个判断，检查器会立刻指出 `value + 1` 可能对 `None` 执行加法。

若改写成 `if not value:`，虽然同样排除了 `None`，但在逻辑上会把库存为 `0` 的商品 `A` 误判为“未登记”。静态检查只能确认类型相容，这类业务边界差异仍需由单元测试覆盖。

## 选择静态类型检查器 { #python }

CPython 本身不内置静态类型检查器，而是通过 PEP 规范维护开放的类型标准，社区据此实现了多款检查器。它们都可以独立于编辑器运行；团队在讨论严格度之前，应先统一 Python 版本、源码路径和检查命令，避免把环境差异误当成类型错误。

| 检查器 | 实现语言 / 维护方 | 性能与增量反馈 | 生态与特点 | 常见适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `mypy` | Python + `mypyc` / 社区核心维护 | 中等（支持 `dmypy` 守护进程增量缓存） | 最成熟的参考实现，插件生态完整（`django-stubs`、`pydantic.mypy`、`sqlalchemy` 插件） | 依赖 Django ORM 等复杂插件，或长期沿用 `mypy` 的后端项目 |
| `Pyright` | TypeScript（Node.js）/ Microsoft | 快，大型仓库可秒级完成 | VS Code Pylance 内核，控制流缩窄、泛型与 `Protocol` 推导细致 | 以 VS Code / Cursor 为主力编辑器、追求本地与 CI 一致的项目 |
| `basedpyright` | TypeScript（附带 pip / `uv` 封装）/ 社区 | 快（基于 Pyright 分支） | 默认 `recommended` 模式开箱即用，内建未用忽略检测、基线文件（Baseline）支持及额外诊断 | 希望免去单独维护 Node.js 环境、直接获得严格预设的新项目 |
| `ty` / `Pyrefly` | Rust / Astral（`ty`）、Meta（`Pyrefly`） | 毫秒级，面向超大型代码库设计 | 原生二进制兼语言服务器（LSP），无需 Node.js，与 `uv` / Ruff 工具链衔接紧密，生态持续演进中 | 评估前沿工具链、中小型项目试用或大型 Monorepo 增量性能测试 |

常用本地与 CI 检查命令示例：

```sh
# mypy 全量检查与守护进程增量检查
uv run mypy src tests
uv run dmypy run -- src tests

# Pyright / basedpyright
uv run pyright
uv run basedpyright

# Astral ty（按需评估）
uv run ty check
```

工程选型应遵循两条基本约束：

1. **只指定一款检查器作为 CI 最终门禁**。不同检查器在类型推导启发式、部分 `Any` 传播和第三方插件支持上存在细微差异，不要在 CI 中强迫所有提交同时满足两款检查器的冲突规则。
2. **把检查器纳入开发依赖并锁定版本**。将 `mypy`、`pyright` 或 `basedpyright` 写入 `pyproject.toml` 的 `[dependency-groups] dev`，保证本地终端与 CI 环境运行完全一致的版本。新兴 Rust 检查器在覆盖全部项目特性前，可先在 CI 中以非阻塞步骤并行观察。

## 严格度与检查范围 { #pyprojecttoml }

接入检查器时，先明确哪些目录参与检查、目标 Python 版本是什么、哪些旧模块允许暂缓严格签名。注意配置里的目标版本应与项目声明的最低支持版本（`requires-python`）对齐，而非开发者本机的最高版本，这样才能拦截高版本标准库或语法（例如 Python 3.12 的 PEP 695 泛型语法、Python 3.13 的 `TypeIs` 与 `ReadOnly`、Python 3.14 的 `annotationlib`）被误用到低版本支持环境中。

### `[tool.mypy]` 配置模板与开关拆解

```toml
[tool.mypy]
python_version = "3.12"
files = ["src", "tests"]

# 开启官方全套严格模式
strict = true

# strict 之外的高价值错误码
enable_error_code = [
    "ignore-without-code", # 要求写成 # type: ignore[error-code]，拒绝裸忽略
    "redundant-expr",      # 捕获恒真或恒假的冗余条件表达式
    "truthy-bool",         # 捕获在 if 中把永真对象（如函数对象）当布尔值判断
]

show_error_codes = true
pretty = true

# 使用 Pydantic v2 时可按需启用官方插件
# plugins = ["pydantic.mypy"]

# 对确实缺少存根的少数第三方库做模块级局部豁免
[[tool.mypy.overrides]]
module = ["legacy_sdk", "legacy_sdk.*"]
ignore_missing_imports = true
```

存量项目如果暂时无法一步启用 `strict = true`，可以先理解 `strict` 实际展开了哪些子选项，再按顺序逐项收紧：

| `mypy` 选项 | 属于 `strict` | 作用说明 |
| :--- | :---: | :--- |
| `check_untyped_defs = true` | 是 | 对没有类型注解的函数同样检查函数体内部错误，适合作为存量项目第一步 |
| `disallow_untyped_defs = true` | 是 | 要求所有函数定义补齐参数和返回值注解 |
| `disallow_incomplete_defs = true` | 是 | 拒绝只标注部分参数、遗漏其余参数或返回值的半完整签名 |
| `disallow_any_generics = true` | 是 | 禁止写裸泛型如 `list`、`dict`，要求明确参数如 `list[str]` |
| `warn_return_any = true` | 是 | 函数声明返回具体类型（如 `-> int`）却实际返回 `Any` 时告警，阻断 `Any` 传播 |
| `warn_unused_ignores = true` | 是 | 报告已不再触发报错的过期 `# type: ignore[...]` 注释 |
| `warn_redundant_casts = true` | 是 | 报告表达式本身已是目标类型的多余 `typing.cast()` 调用 |
| `strict_equality = true` | 是 | 拦截永远不可能成立的跨类型比较（如 `user_id: int` 与 `"1001"` 比较） |
| `no_implicit_reexport = true` | 是 | 要求在 `__init__.py` 中通过 `__all__` 或 `from .x import Foo as Foo` 显式再导出符号 |

### `[tool.pyright]` 与 `[tool.basedpyright]` 配置模板

Pyright 将检查档位划分为 `off`、`basic`、`standard`、`strict` 四级（`basedpyright` 额外提供默认的 `recommended` 与最严格的 `all`）：

| `typeCheckingMode` | 定位 | 差异与适用阶段 |
| :--- | :--- | :--- |
| `basic` | 轻量查错 | 容忍大量 `Unknown` 与未标注代码，适合接手老项目初期摸底 |
| `standard` | 平衡默认档 | 检查参数类型、属性访问、`None` 安全与返回值一致，不强制消除全部 `Unknown` |
| `strict` | 严格工程档 | 限制隐式 `Unknown` 扩散、要求补全泛型参数、检查未用符号，适合新项目 |

```toml
[tool.pyright]
pythonVersion = "3.12"
include = ["src", "tests"]
exclude = ["**/__pycache__", ".venv", "build", "dist"]
stubPath = "typings"

# 新项目优先 "strict"；存量项目可先从 "standard" 起步
typeCheckingMode = "strict"

# 在 standard 模式下也建议提升为 error 的高信噪比规则
reportUnnecessaryTypeIgnoreComment = "error"
reportUnnecessaryComparison = "error"
reportImplicitStringConcatenation = "warning"
```

## 第三方库缺失类型声明的处理 { #_2 }

接入类型检查后，最先遇到的问题通常是第三方依赖缺少类型信息：

```text
error: Cannot find implementation or library stub for module named "some_vendor_pkg"  [import-not-found]
```

不要一看到该报错就在顶层配置里全局开启 `ignore_missing_imports = true`。按以下四级决策路径处理：

```mermaid
flowchart TD
    A["导入第三方库报 import-not-found 或 missing stubs"] --> B{"该库是否为团队自研或内部维护的包?"}
    B -- "是" --> C["方案 1：遵循 PEP 561 放置 py.typed 并确认打入 Wheel"]
    B -- "否" --> D{"PyPI 或 typeshed 是否有官方/社区存根包 (types-xxx)?"}
    D -- "有" --> E["方案 2：将 types-xxx 加入 dev 依赖组"]
    D -- "无" --> F{"是否为高频核心依赖且 API 表面积可控?"}
    F -- "是" --> G["方案 3：在 stubs/ 或 typings/ 手写精准 .pyi 存根"]
    F -- "否（边缘依赖）" --> H["方案 4：在 overrides 中按模块名局部 ignore_missing_imports"]
```

### 方案 1：遵循 PEP 561 放置 `py.typed` 标记文件

库作者常遇到一种困惑：包内源码已经写全了类型注解，发布到 PyPI 后，下游运行 `mypy` 仍然报错 `Library stubs not installed`。

根据 **PEP 561**，静态检查器默认不会解析 `site-packages` 中第三方包的内联注解（防止把尚未维护好类型的老库误判报错），除非该包顶层目录存在名为 `py.typed` 的空标记文件：

```text
src/
└── my_awesome_lib/
    ├── __init__.py
    ├── client.py
    └── py.typed       # 0 字节空文件即可，声明本包提供内联类型
```

使用 `hatchling` 或 `uv_build` 构建 `src/my_awesome_lib/` 时，默认会将包内的 `py.typed` 一并打入 `.whl`。若项目仍使用 `setuptools`，需确认 `include-package-data = true` 或配置 `[tool.setuptools.package-data]`，并在打包后执行 `unzip -l dist/*.whl | grep py.typed` 复核。

### 方案 2：安装独立存根包

部分历史悠久的热门库（如 `requests`、`PyYAML`、`redis`、`psycopg2`、`boto3`）本身不包含内联类型，而是由官方 `typeshed` 或社区维护独立存根包（通常命名为 `types-<pkg>` 或 `<pkg>-stubs`）：

```sh
# 仅加入开发依赖组，不要放进运行时 [project.dependencies]
uv add --dev types-requests types-PyYAML types-redis
```

安装到同一虚拟环境后，`mypy` 和 `Pyright` 会自动发现这些存根包，不需要额外配置。

### 方案 3：为内部老库或 C 扩展手写 `.pyi` 存根

面对无类型的内部遗留 SDK 或 C / Rust 扩展（`.so` / `.pyd`），可以在仓库内建立 `stubs/`（或 `typings/`）目录，只为实际调用到的公开接口编写 `.pyi` 存根文件（也可以先用 `mypy` 自带的 `stubgen` 生成骨架再按需精简）：

- `.pyi` 只包含模块、类、函数的类型签名，函数体统一用省略号 `...` 占位；
- `.pyi` 中前向引用默认延迟求值，且只供静态检查期读取，不产生运行期开销。

以假想模块 `legacy_crypto` 为例，编写 `stubs/legacy_crypto/__init__.pyi`：

```python
# stubs/legacy_crypto/__init__.pyi
from collections.abc import Buffer

DEFAULT_ROUNDS: int

class CryptoError(Exception): ...

def hmac_sha256(key: bytes, payload: Buffer, *, rounds: int = ...) -> str: ...
def verify_signature(key: bytes, payload: Buffer, expected_hex: str) -> bool: ...
```

在 `pyproject.toml` 中指向该目录即可生效：

```toml
[tool.mypy]
mypy_path = "stubs"

[tool.pyright]
stubPath = "stubs"
```

### 方案 4：按模块名局部豁免

对于调用面很小、不值得维护存根的边缘库，应在 `[[tool.mypy.overrides]]` 中把豁免限定到具体模块名：

```toml
[[tool.mypy.overrides]]
module = ["obscure_vendor_lib", "obscure_vendor_lib.*"]
ignore_missing_imports = true
```

> 不要在 `[tool.mypy]` 顶层开启全局 `ignore_missing_imports = true`。一旦全局开启，内部模块名拼写错误（例如把 `myapp.services` 误写成 `myapp.servies`）或重构删除子模块后残留的旧导入都不会报错，而是被静默当成 `Any` 放行，直到运行期才抛出 `ModuleNotFoundError`。

## 定位与修复类型不一致 { #_3 }

遇到报错时，先搞清检查器在报错行实际推导出的类型，优先通过缩窄控制流或修正接口签名来解决，而不是急于用 `cast` 或 `# type: ignore` 压掉提示。

### 四类高频报错的根因与修法

**1. `T | None` 未缩窄（`Item "None" has no attribute ...`）**

字典 `.get()` 或数据库查询返回 `User | None` 时，直接访问属性会被检查器拦截。使用早返回守卫（Guard Clause）即可在余下分支缩窄为 `User`：

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    uid: int
    email: str


def get_display_domain(users: dict[int, User], uid: int) -> str:
    user = users.get(uid)  # 推导类型: User | None
    if user is None:
        return "anonymous.local"
    return user.email.split("@", maxsplit=1)[-1]


users = {1: User(1, "alice@example.com")}
print(get_display_domain(users, 1))
print(get_display_domain(users, 99))
```

输出：

```text
example.com
anonymous.local
```

**2. 可变容器的不变性陷阱（`list[Dog]` 不能传给 `list[Animal]`）**

即使 `Dog` 是 `Animal` 的子类，把 `list[Dog]` 传给接收 `list[Animal]` 的函数仍会报 `Argument 1 has incompatible type "list[Dog]"; expected "list[Animal]"`。

因为 `list` 可变，属于不变（Invariant）容器：如果被调用函数内部执行 `animals.append(Cat())`，调用方持有的 `list[Dog]` 就会被混入 `Cat`。只要函数不修改入参容器，将参数类型改为只读协变（Covariant）接口 `Sequence[Animal]`（映射则改用 `Mapping[str, Animal]`）即可：

```python
from collections.abc import Sequence


class Animal:
    def __init__(self, name: str) -> None:
        self.name = name


class Dog(Animal):
    pass


# 反例：def list_names(animals: list[Animal]) -> list[str]: ...
# 正例：Sequence[T] 为只读协变接口，可安全接收 list[Dog]、tuple[Dog, ...]
def list_names(animals: Sequence[Animal]) -> list[str]:
    return [a.name for a in animals]


dogs: list[Dog] = [Dog("Buddy"), Dog("Max")]
print(list_names(dogs))
```

输出：

```text
['Buddy', 'Max']
```

**3. 异构字典 `dict[str, Any]` 引发的类型丢失与键名拼错**

用 `dict[str, Any]` 或 `dict[str, object]` 在函数之间传递结构化数据时，检查器既不知道各字段的值类型，也发现不了 `order["amout_cents"]` 这类键名拼写错误。在 JSON / 字典协议边界改用 `TypedDict`，在内部领域逻辑改用 `dataclass`：

```python
from typing import NotRequired, TypedDict


class OrderPayload(TypedDict):
    order_id: str
    amount_cents: int
    coupon_code: NotRequired[str]


def compute_payable_cents(order: OrderPayload) -> int:
    # 检查器知道 amount_cents 为 int，拼错键名会立即报错
    discount = 500 if order.get("coupon_code") == "VIP5" else 0
    return max(0, order["amount_cents"] - discount)


sample: OrderPayload = {
    "order_id": "O-1",
    "amount_cents": 2000,
    "coupon_code": "VIP5",
}
print(compute_payable_cents(sample))
```

输出：

```text
1500
```

**4. `typing.cast()` 与运行期校验的安全边界**

解析 `json.loads()` 等动态数据时，直接套一层 `cast(OrderPayload, data)` 只是在安抚检查器，不会对数据做任何校验：

| 手段 | 运行期行为 | 适用边界 |
| :--- | :--- | :--- |
| `typing.cast(T, x)` | 无运行期检查，原样返回 `x` | 仅用于内部可信不变量、检查器推导确有局限的位置；不可用于外部数据 |
| `if not isinstance(x, T): raise ...` / `TypeIs` / Pydantic | 真正执行运行期校验，并同步完成静态类型缩窄 | 外部输入（HTTP、JSON、文件、环境变量）的标准做法 |
| `assert isinstance(x, T)` | 执行运行期校验，但在 `python -O` 优化模式下会被移除 | 适合内部逻辑不变量与测试代码，不用于权限检查或外部输入校验 |

### 用 `reveal_type()` 与 `assert_type()` 调试和锁定契约

Python 3.11+ 标准库 `typing` 内置了两个配合静态检查器工作的辅助函数：

- `reveal_type(expr)`：静态检查器分析到该行时会打印 `Revealed type is "..."`；运行期它会将运行时类型写到 `stderr` 并原样返回 `expr`。仅用于排查阶段，提交代码前应移除。
- `assert_type(expr, ExpectedType)`：要求静态检查器确认 `expr` 的推导类型与 `ExpectedType` **完全相同**（连 `int` 退化成 `Any` 也会报错）；运行期为空操作、无额外开销，适合放在测试套件里防止复杂泛型签名退化。

```python
from typing import assert_type, reveal_type


def parse_port(raw: str | int) -> int:
    if isinstance(raw, int):
        assert_type(raw, int)
        return raw
    assert_type(raw, str)
    return int(raw.strip())


port = parse_port(" 8080 ")
assert_type(port, int)
print("port =", reveal_type(port))
```

运行输出（`reveal_type` 的诊断写入 `stderr`，`print` 写入 `stdout`）：

```text
Runtime type is 'int'
port = 8080
```

### 精确限定忽略范围

确实遇到检查器表达力局限而需要压制单行报错时，必须写出精确错误码并附上简短理由，不要使用裸 `# type: ignore`：

```python
# 避免：裸忽略会掩盖同一行后续引入的其他真实错误
# value = dynamic_call(x)  # type: ignore

# 推荐：指定精确错误码
# value = dynamic_call(x)  # type: ignore[arg-type]
# value = dynamic_call(x)  # pyright: ignore[reportArgumentType]
```

配合 `warn_unused_ignores = true`、`enable_error_code = ["ignore-without-code"]`（Pyright 对应 `reportUnnecessaryTypeIgnoreComment = "error"`），无错误码或已失效的忽略注释都会在 CI 中自动报出。

## 存量项目的渐进式收紧策略 { #_6 }

面对数万行无类型历史代码，直接打开全局 `strict = true` 会瞬间产生大量报错并阻塞业务交付。工程上通常采用四阶段棘轮（Ratchet）策略逐步收紧：

```mermaid
flowchart LR
    P0["Phase 0：建立 CI 基线\n配置基础 pyproject.toml\n按模块隔离缺失存根"] --> P1["Phase 1：函数体内轻检\n全局开启 check_untyped_defs\n与 warn_unused_ignores"]
    P1 --> P2["Phase 2：按模块分批转严\n由底层纯逻辑向主干推进\n逐模块开启 disallow_untyped_defs"]
    P2 --> P3["Phase 3：全局严格 + 棘轮锁死\n默认 strict = true\n遗留豁免清单只减不增"]
```

推进顺序遵循“先叶子节点、后核心主干”：优先为无外部依赖的数据结构、Schema、工具函数和领域模型补齐注解。底层数据契约稳定后，上层 Service 和接口层就能直接享受类型推导，减少重复修改。

进入 Phase 2 到 Phase 3 的过渡期后，最有效的配置方式是把全局默认切换为 `strict = true`，再将尚未改造的老模块显式登记到只减不增的豁免清单中。这样所有新增模块默认接受严格检查，不会继续产生无类型债务：

```toml
[tool.mypy]
python_version = "3.12"
strict = true
warn_unused_ignores = true
enable_error_code = ["ignore-without-code"]

# 新模块自动继承 strict = true；仅对以下待改造模块暂缓强制函数签名注解
[[tool.mypy.overrides]]
module = [
    "myapp.legacy_billing.*",
    "myapp.old_importer.*",
]
disallow_untyped_defs = false
disallow_incomplete_defs = false
# 即使对老模块仍检查函数体内部，拦住明显的运行期错误
check_untyped_defs = true
```

可以在 CI 中定期输出量化指标，跟踪类型治理进度：

- `mypy --html-report ./mypy-report src/` 或 `--txt-report`：统计各文件精确类型覆盖率；
- `pyright --stats`：统计全仓已绑定符号的精确类型占比；
- `basedpyright --writebaseline`：生成基线快照文件，确保报错总数只降不升。

## 习题

??? question "习题 1：修复四类静态类型问题并用 `assert_type` 锁定契约"

    下面代码隐藏了 4 个典型静态类型问题：空序列与 `None` 处理缺失、可变容器入参不变性导致无法传入子类列表、使用 `dict[str, Any]` 丢失键约束、以及用 `cast()` 跳过外部数据校验。请将其重构为类型安全版本，并用 `assert_type` 校验关键中间与返回值类型。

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
        return cast(int, config.get("timeout"))
    ```

    ??? note "参考解答"

        1. 将 `average_metrics` 的参数改为只读协变接口 `Sequence[Metric]`，并处理空序列；
        2. 用 `TypedDict`（配合 `NotRequired`）约束配置字典字段；
        3. 用显式 `None` 守卫和 `isinstance`（排除 `bool`，因 `bool` 是 `int` 的子类）替代无运行期检查的 `cast`。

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


        def average_metrics(items: Sequence[Metric]) -> float:
            if not items:
                return 0.0
            return sum(m.value for m in items) / len(items)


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
        print("avg:", avg)

        cfg_a: ServiceConfig = {"endpoint": "https://api.example.com", "timeout": 10}
        cfg_b: ServiceConfig = {"endpoint": "https://api.example.com"}
        print("timeouts:", extract_timeout(cfg_a), extract_timeout(cfg_b))
        ```

        输出：

        ```text
        avg: 15.0
        timeouts: 10 30
        ```

??? question "习题 2：编写 `pyproject.toml` 与源码裸 `# type: ignore` 审计脚本"

    仅使用标准库（`tomllib`、`tokenize`、`re`）实现两个审计函数：

    1. `audit_mypy_config(pyproject_toml: str) -> list[str]`：检查 `[tool.mypy]` 顶层是否误开 `ignore_missing_imports = true`、是否开启 `strict = true` 或 `warn_unused_ignores = true`、以及 `enable_error_code` 是否包含 `"ignore-without-code"`；
    2. `find_bare_type_ignores(source: str) -> list[tuple[int, str]]`：找出不带错误码的裸 `# type: ignore` 注释，同时忽略字符串字面量里的文本，放行 `# type: ignore[arg-type]`。

    ??? note "参考解答"

        借助 `tokenize.generate_tokens` 只扫描 `tokenize.COMMENT` 词法单元，避免误报字符串内容；用负向前瞻正则排除已带 `[error-code]` 的合法注释。

        ```python
        import io
        import re
        import tokenize
        import tomllib

        _BARE_TYPE_IGNORE_RE = re.compile(
            r"#\s*type:\s*ignore\b(?!\s*\[[a-z0-9\-,\s]+\])",
            re.IGNORECASE,
        )


        def audit_mypy_config(pyproject_toml: str) -> list[str]:
            data = tomllib.loads(pyproject_toml)
            mypy = data.get("tool", {}).get("mypy", {})
            issues: list[str] = []

            if mypy.get("ignore_missing_imports") is True:
                issues.append(
                    "不要在 [tool.mypy] 顶层开启全局 ignore_missing_imports，请改用 [[tool.mypy.overrides]]"
                )

            is_strict = mypy.get("strict") is True
            if not is_strict and mypy.get("warn_unused_ignores") is not True:
                issues.append("建议开启 strict = true 或 warn_unused_ignores = true")

            enabled_codes = set(mypy.get("enable_error_code", []))
            if "ignore-without-code" not in enabled_codes:
                issues.append("建议在 enable_error_code 中加入 'ignore-without-code'")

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
        print("bad_toml issues:", len(audit_mypy_config(bad_toml)))
        print("good_toml issues:", audit_mypy_config(good_toml))

        sample_code = '''
        msg = "字符串里的 # type: ignore 不算违规"
        a = func_a()  # type: ignore
        b = func_b()  # type: ignore[arg-type]
        c = func_c()  # type: ignore  # 忘记写错误码
        '''
        print("bare ignores:", find_bare_type_ignores(sample_code))
        ```

        输出：

        ```text
        bad_toml issues: 3
        good_toml issues: []
        bare ignores: [(3, '# type: ignore'), (5, '# type: ignore  # 忘记写错误码')]
        ```

??? question "习题 3：校验 `.pyi` 存根合规性与 PEP 561 `py.typed` 标记"

    使用标准库 `ast`、`pathlib` 和 `tempfile` 实现两个 CI 检查函数并验证：

    1. `validate_stub_source(pyi_source: str) -> list[str]`：检查 `.pyi` 中所有顶层函数（同步与异步）都具备返回值类型注解，且函数体仅包含单个省略号 `...`；
    2. `check_pep561_package(pkg_dir: Path) -> bool`：检查包目录是否同时包含 `__init__.py` 与 `py.typed`。

    ??? note "参考解答"

        解析 `.pyi` 源码为 AST 后，逐个检查 `FunctionDef` / `AsyncFunctionDef` 的 `returns` 节点和单语句 `Ellipsis` 常量。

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
                        errors.append(f"存根函数 {node.name}() 缺少返回值注解")

                    is_pure_ellipsis = (
                        len(node.body) == 1
                        and isinstance(node.body[0], ast.Expr)
                        and isinstance(node.body[0].value, ast.Constant)
                        and node.body[0].value.value is Ellipsis
                    )
                    if not is_pure_ellipsis:
                        errors.append(f"存根函数 {node.name}() 函数体应仅保留 '...'")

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

        print("valid_pyi:", validate_stub_source(valid_pyi))
        print("invalid_pyi:", validate_stub_source(invalid_pyi))

        with tempfile.TemporaryDirectory() as tmpdir:
            pkg = Path(tmpdir) / "my_sdk"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            before = check_pep561_package(pkg)
            (pkg / "py.typed").touch()
            after = check_pep561_package(pkg)
            print("pep561 before/after:", before, after)
        ```

        输出：

        ```text
        valid_pyi: []
        invalid_pyi: ['存根函数 bad_missing_ret() 缺少返回值注解', "存根函数 bad_with_body() 函数体应仅保留 '...'"]
        pep561 before/after: False True
        ```

## 参考资料

- [Python Typing Specification — 类型系统官方规范](https://typing.python.org/en/latest/spec/index.html)
- [Python 官方文档 — `typing` 类型标注支持](https://docs.python.org/3/library/typing.html)
- [PEP 561 — Distributing and Packaging Type Information](https://peps.python.org/pep-0561/)
- [mypy 官方文档 — Configuration & Strict Mode](https://mypy.readthedocs.io/en/stable/config_file.html)
- [Pyright 官方文档 — Configuration](https://microsoft.github.io/pyright/#/configuration)
- [basedpyright 官方文档](https://docs.basedpyright.com/latest/)
