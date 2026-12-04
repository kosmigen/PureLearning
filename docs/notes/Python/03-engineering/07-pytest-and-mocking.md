# 自动化测试实战：pytest 与 Mock

如果一个项目没有可随时一键运行的自动化测试，每一次重构都是在走钢丝，每一次升级依赖都是在开盲盒。虽然 Python 标准库自带了借鉴自 Java JUnit 的 `unittest`，但它要求所有用例都必须继承 `unittest.TestCase`、强记几十个 `self.assertEqual` / `self.assertRaisesRegex` 样板方法，且夹具复用高度依赖类继承。

在现代 Python 工程（3.12–3.14+）中，**`pytest`** 已经毫无悬念地成为事实标准：你可以直接用最纯粹的普通函数与原生 `assert` 写出表达力极强的测试，依靠基于参数名的 **Fixture 依赖注入**优雅管理复杂资源，并配合标准库 **`unittest.mock`** 在必要边界实现安全隔离。

```mermaid
flowchart LR
    A["1. 测试发现\ntest_*.py / test_*"] --> B["2. 导入钩子 AST 重写\nAssertion Rewriting"]
    B --> C["3. Fixture 依赖图解析\nsession → package → module → class → function"]
    C --> D["4. 执行测试体\n原生 assert / raises / approx"]
    D --> E["5. 逆序 Teardown 清理\nyield 之后逻辑 & monkeypatch 复原"]
    E --> F["6. 精细 Diff 与报告输出"]
```

---

## `pytest` 测试发现规则与断言重写（Assertion Rewriting）

### 零配置测试发现规则与 `pyproject.toml` 入口

在项目根目录执行 `pytest`（或 `uv run pytest`）时，pytest 会按以下默认约定自动递归扫描测试项：

| 扫描层级 | 默认匹配规则 | 关键注意事项 |
| :--- | :--- | :--- |
| **测试文件** | `test_*.py` 或 `*_test.py` | 推荐使用统一的 `test_<模块名>.py` 命名风格，集中在根目录 `tests/` 下 |
| **测试函数** | 模块顶层以 `test_` 开头的函数 | 无需继承任何基类，函数名应清晰描述“测什么场景 + 期望结果” |
| **测试类** | 以 `Test` 开头且**没有 `__init__` 方法**的类 | 类中仅以 `test_` 开头的方法会被收集；一旦定义了 `__init__`，pytest 会跳过整个类并发出 `PytestCollectionWarning` |
| **兼容性** | 自动兼容标准库 `unittest.TestCase` 子类 | 老项目可以无缝切换为 `pytest` 运行器，再逐步将新增测试迁移到 pytest 风格 |

在采用 `src/` 布局的现代项目中（参见 [01 项目目录结构、包布局与运行入口](01-project-layout-and-entrypoints.md)），推荐将 pytest 的默认选项统一固化在根目录 `pyproject.toml` 中：

```toml
[tool.pytest.ini_options]
minversion = "8.0"
testpaths = ["tests"]
# -ra: 汇总除通过外的所有状态(失败/跳过/预期失败)
# --strict-markers: 禁止使用未在 markers 中注册的自定义标记
# --strict-config: 配置文件中出现拼写错误的键时立即报错
addopts = ["-ra", "--strict-markers", "--strict-config"]
```

### 为什么原生 `assert` 就能输出精细 Diff：AST 断言重写原理

初识 `pytest` 的开发者往往会感到惊奇：标准 Python 中 `assert a == b` 失败时只会冰冷地抛出一个空荡荡的 `AssertionError`；但在 `pytest` 中，同样一句原生 `assert actual == expected`，失败时却能精准指出两个嵌套字典里哪一个键的值不同、多出了哪个键、或者长字符串从第几个字符开始出现差异。

这并非黑魔法，而是 `pytest` 在测试收集阶段向 `sys.meta_path` 注册了自定义的导入钩子（`AssertionRewritingHook`），在把测试模块编译为字节码之前，对其 **抽象语法树（AST）** 进行了透明重写：

1. 将每一条 `assert expr` 拆解，把比较运算符两侧以及函数调用、下标访问等子表达式的中间求值结果缓存到临时变量中；
2. 如果断言为假，调用内部格式化引擎（`pytest_assertrepr_compare` 钩子）针对 `dict`、`list`、`set`、`str`、`dataclass` 等类型生成结构化的差异报告，并将重写后的字节码缓存到 `__pycache__/*.pyc` 中避免重复解析。

```python
def test_user_profile_diff() -> None:
    actual = {
        "id": 1001,
        "roles": ["viewer", "editor"],
        "quota": {"daily_limit": 500, "used": 120},
    }
    expected = {
        "id": 1001,
        "roles": ["viewer", "admin"],
        "quota": {"daily_limit": 500, "used": 120},
    }
    # 直接使用原生 assert，无需记忆 assertDictEqual
    assert actual == expected
```

当上述断言失败时，pytest 输出的诊断信息直接定位到差异元素，大幅缩短排错时间：

```text
E       AssertionError: assert {'id': 1001, 'quota': {'daily_limit': 500, 'used': 120}, 'roles': ['viewer', 'editor']}
E                            == {'id': 1001, 'quota': {'daily_limit': 500, 'used': 120}, 'roles': ['viewer', 'admin']}
E         Omitting 2 identical items, use -vv to show
E         Differing items:
E         {'roles': ['viewer', 'editor']} != {'roles': ['viewer', 'admin']}
```

!!! warning "断言重写的两条边界注意事项"
    1. **切勿在运行测试时开启 `python -O`**：Python 的优化模式 `-O` 会直接从字节码中移除所有 `assert` 语句，导致测试套件“假通过”。
    2. **自定义辅助断言模块需要显式注册**：`pytest` 默认只重写测试文件与 `conftest.py` 中的 `assert`。如果你把通用断言抽取到了 `tests/helpers/assertions.py` 并在测试中导入它，需在 `tests/conftest.py` 顶部调用 `pytest.register_assert_rewrite("tests.helpers.assertions")` 才能让辅助函数里的 `assert` 也获得精细 Diff。

### 精确断言异常：`pytest.raises(ExcType, match=r"...")`

验证失败路径（Sad Path）与验证成功路径同等重要。使用 `pytest.raises` 上下文管理器时，应遵守两条规范：

1. **始终结合 `match=r"..."` 校验错误消息正则**（或检查自定义异常对象的业务错误码），防止代码因其他完全无关的原因抛出了同类型异常（例如另一个地方意外抛出 `ValueError`）而造成“假绿”；
2. **`with pytest.raises(...)` 块内只放应当抛出异常的那一行调用**，不要把前置准备代码塞进 `with` 块里，否则准备阶段报错会被误判为测试通过。

```python
import pytest


class InsufficientBalanceError(ValueError):
    def __init__(self, balance: int, required: int) -> None:
        self.balance = balance
        self.required = required
        super().__init__(f"余额不足: 当前 {balance} 分，需要 {required} 分")


def withdraw(balance: int, amount: int) -> int:
    if amount <= 0:
        raise ValueError(f"取款金额必须为正数，收到: {amount}")
    if amount > balance:
        raise InsufficientBalanceError(balance=balance, required=amount)
    return balance - amount


def test_withdraw_rejects_non_positive_amount() -> None:
    with pytest.raises(ValueError, match=r"必须为正数.*-50"):
        withdraw(balance=1000, amount=-50)


def test_withdraw_exposes_structured_error_fields() -> None:
    with pytest.raises(InsufficientBalanceError, match=r"余额不足") as exc_info:
        withdraw(balance=200, amount=500)

    # 通过 exc_info.value 进一步校验异常实例上的结构化属性
    assert exc_info.value.balance == 200
    assert exc_info.value.required == 500
```

!!! tip "不要把 `pytest.raises` 写成裸的 `pytest.raises(Exception)`"
    捕获过于宽泛的 `Exception` 或 `BaseException` 会把 `TypeError`、`KeyError`、`AttributeError` 等真正的编程 Bug 一并当成“符合预期的异常”吞掉。务必指明最精确的异常子类。

### 浮点数安全断言：`pytest.approx()`

受 IEEE 754 二进制浮点表示精度限制，Python 中 `0.1 + 0.2` 的实际值是 `0.30000000000000004`，直接写 `assert 0.1 + 0.2 == 0.3` 必然失败。`pytest.approx()` 提供了清晰、支持容器递归对比的容差断言：

- 默认采用相对误差 `rel=1e-6` 与绝对误差 `abs=1e-12`（满足其一即视为相等）；
- 直接支持对 `list`、`tuple`、`dict` 甚至 NumPy 数组做整体容差比较，无需手写循环遍历 `math.isclose`。

```python
import pytest


def compute_metrics(values: list[float]) -> dict[str, float]:
    total = sum(values)
    mean = total / len(values)
    return {"total": total, "mean": mean}


def test_float_assertions_with_approx() -> None:
    # 1. 标量浮点比较
    assert 0.1 + 0.2 == pytest.approx(0.3)

    # 2. 容器整体比较（字典键值结构完全保留，仅对数值应用容差）
    result = compute_metrics([0.1, 0.2, 0.3])
    assert result == pytest.approx({"total": 0.6, "mean": 0.2}, rel=1e-6)

    # 3. 比较目标是 0.0 时，相对误差 rel * 0.0 == 0 会失效，必须显式指定 abs 绝对容差！
    residual = 1e-9 - 1e-9 + 5e-10
    assert residual == pytest.approx(0.0, abs=1e-8)
```

### 告警断言：`pytest.warns()`

当你在维护开源库或内部 SDK、需要将旧接口标记为废弃（`DeprecationWarning`）时，同样应该为告警编写自动化测试，防止后续重构把告警意外删掉：

```python
import warnings
import pytest


def legacy_parse(raw: str) -> list[str]:
    warnings.warn(
        "legacy_parse() 将在 v2.0 移除，请改用 parse_records()",
        DeprecationWarning,
        stacklevel=2,
    )
    return raw.splitlines()


def test_legacy_parse_emits_deprecation_warning() -> None:
    with pytest.warns(DeprecationWarning, match=r"将在 v2\.0 移除") as record:
        lines = legacy_parse("a\nb")

    assert lines == ["a", "b"]
    assert len(record) == 1
```

---

## Fixture 依赖注入体系深度剖析

在 `unittest` 中，共享测试前置数据通常依赖在基类 `setUp()` 里往 `self.xxx` 上挂一堆属性——随着项目膨胀，一个子类测试往往搞不清 `self.db` 和 `self.client` 到底是在哪一层父类初始化的。

`pytest` 用**声明式依赖注入（Dependency Injection）**彻底解决了这一问题：测试函数只需在参数列表中写出所需资源的名称，`pytest` 就会自动定位同名的 `@pytest.fixture`，按依赖拓扑顺序构建并注入；Fixture 之间也可以互相依赖，形成清晰的有向无环图（DAG）。

### 五种作用域（Scope）与状态污染防范

`@pytest.fixture(scope=...)` 控制资源实例被创建与销毁的频率，共有五种作用域，生命周期由短到长排列如下：

| 作用域 `scope` | 创建与销毁频率 | 典型适用资源 | 状态污染风险与防范策略 |
| :--- | :--- | :--- | :--- |
| **`function`**（默认） | 每个测试函数各独立创建与销毁一次 | 临时目录、内存对象、Fake 仓库、单测 DB 事务 | 隔离性最强，**默认首选** |
| **`class`** | 同一个测试类中的所有测试方法共享一份 | 按类分组的只读客户端或轻量共享数据 | 类内测试不可修改该对象内部状态 |
| **`module`** | 同一个 `.py` 测试文件内共享一份 | 解析耗时较大的只读静态数据集、本地只读 SQLite 快照 | 严禁返回可变 `list`/`dict` 让测试原地改动；或仅作为只读模板 |
| **`package`** | 同一个测试包目录（含子目录）内共享一份 | 集成测试专用的子包服务实例 | 仅在子包全部用例共享同一无状态服务时使用 |
| **`session`** | 整个 `pytest` 进程生命周期只创建一次 | 启动耗时数秒的测试数据库引擎、Docker 容器、加载大型模型权重 | **风险最高**：必须搭配 `function` 级事务回滚或清表 Fixture 隔离写入 |

!!! warning "高作用域不能依赖低作用域（`ScopeMismatch`）与经典隔离组合"
    `pytest` 强制规定：**作用域更宽的 Fixture 不能请求作用域更窄的 Fixture**（例如 `session` 级 Fixture 不能注入 `function` 级的 `tmp_path` 或 `monkeypatch`，否则会直接抛出 `ScopeMismatch` 错误）。

    生产级数据库集成测试的黄金组合是**“宽作用域建引擎 + 窄作用域做事务回滚”**：用 `session` 作用域只建一次数据库连接与表结构（消除建表开销），再用 `function` 作用域为每条测试开启独立事务并在结束时 `rollback()`，兼得速度与绝对隔离。

### `yield` Fixture：优雅实现 Setup 与 Teardown 资源清理

在 `pytest` 中，只需将 Fixture 函数中的 `return` 替换为 `yield`，就能把**初始化（Setup）**与**销毁清理（Teardown）**紧密内聚在同一个函数内：

- `yield` 之前的代码负责准备资源并将结果交给测试函数；
- 无论测试函数是**通过、断言失败还是抛出未捕获异常**，pytest 都会保证继续执行 `yield` 之后的清理逻辑；
- 当多个 Fixture 存在依赖链（`A` 依赖 `B`）时，Teardown 严格按照 **后进先出（LIFO）** 顺序执行（先清理 `A`，再清理 `B`）。

```python
from collections.abc import Iterator
import sqlite3
import pytest


@pytest.fixture(scope="session")
def db_engine() -> Iterator[sqlite3.Connection]:
    # Setup: 整个测试会话仅建一次连接与 Schema
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT UNIQUE)")
    conn.commit()
    try:
        yield conn
    finally:
        # Teardown: 会话结束时确保关闭连接
        conn.close()


@pytest.fixture(scope="function")
def db_session(db_engine: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    # 每条测试独占一条 SAVEPOINT，测后统一回滚，彻底杜绝测试间脏数据残留
    db_engine.execute("SAVEPOINT test_case")
    try:
        yield db_engine
    finally:
        db_engine.execute("ROLLBACK TO SAVEPOINT test_case")
        db_engine.execute("RELEASE SAVEPOINT test_case")


def test_insert_alice(db_session: sqlite3.Connection) -> None:
    db_session.execute("INSERT INTO users (name) VALUES (?)", ("alice",))
    row = db_session.execute("SELECT name FROM users").fetchone()
    assert row["name"] == "alice"


def test_table_starts_clean(db_session: sqlite3.Connection) -> None:
    # 上一条测试插入的 alice 已被回滚，这里必然为空
    count = db_session.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    assert count == 0
```

!!! warning "`yield` 之前抛异常时，`yield` 之后的清理不会执行"
    如果一个 Fixture 同时申请了资源 A 和资源 B，在申请 B 时抛出异常，由于程序还没执行到 `yield`，`yield` 之后的代码根本不会运行，导致资源 A 泄漏！
    **最佳实践**：遵守**单一职责原则**，把资源 A 和资源 B 拆成两个独立的 `yield` Fixture（让 B 依赖 A）；或者使用 `contextlib.ExitStack` 统一托管清理回调。

### `conftest.py` 目录层级共享与工厂 Fixture

`conftest.py` 是 `pytest` 自动发现的特殊配置文件，用于在不写任何 `import` 语句的前提下跨文件共享 Fixture：

```text
tests/
├── conftest.py              # 全局共享：如 frozen_clock、sample_config、自定义 Hook
├── unit/
│   ├── conftest.py          # 仅 unit/ 下可见：可覆盖上层同名 Fixture，例如注入纯内存 Fake 仓库
│   └── test_pricing.py
└── integration/
    ├── conftest.py          # 仅 integration/ 下可见：注入真实 SQLite / HTTP TestClient
    └── test_order_api.py
```

- **就近覆盖原则**：子目录中的 `conftest.py` 可以重新定义与父目录同名的 Fixture，只影响该子目录及更深层测试；
- **切勿手动 `import conftest`**：`conftest.py` 由 pytest 运行时自动加载并注入，手动导入可能导致模块被加载两次、Fixture 重复注册。

当单条测试需要创建**多个不同属性的测试对象**（例如同时创建普通用户与管理员用户）时，可以使用 **工厂 Fixture（Factory as Fixture）**——让 Fixture 返回一个构建函数，同时把创建出的临时资源记录下来在 Teardown 时统一回收：

```python
from collections.abc import Callable, Iterator
from dataclasses import dataclass
import pytest


@dataclass
class User:
    user_id: int
    name: str
    is_admin: bool = False


@pytest.fixture
def make_user() -> Iterator[Callable[..., User]]:
    created: list[User] = []

    def _factory(name: str, *, is_admin: bool = False) -> User:
        user = User(user_id=len(created) + 1, name=name, is_admin=is_admin)
        created.append(user)
        return user

    yield _factory
    created.clear()


def test_admin_can_delete_regular_user(make_user: Callable[..., User]) -> None:
    admin = make_user("root", is_admin=True)
    member = make_user("bob")
    assert admin.is_admin and not member.is_admin
    assert admin.user_id != member.user_id
```

### 高频内置 Fixture 实战：`tmp_path`、`monkeypatch`、`capsys`、`caplog`

`pytest` 内置了一组极其顺手的标准 Fixture，熟练掌握这四个即可覆盖日常 90% 的环境与 I/O 隔离需求：

| 内置 Fixture | 返回对象类型 / 能力 | 解决的痛点与典型用法 |
| :--- | :--- | :--- |
| **`tmp_path`** | `pathlib.Path`（默认 `function` 级） | 为每条测试创建独立的临时目录，彻底替代脆弱的相对路径写文件；会话级临时目录可用 `tmp_path_factory` |
| **`monkeypatch`** | `pytest.MonkeyPatch` | 安全篡改环境变量（`setenv`/`delenv`）、对象属性（`setattr`）、字典键值（`setitem`）、工作目录（`chdir`），测后**自动 100% 复原** |
| **`capsys`** | `pytest.CaptureFixture[str]` | 捕获被测代码写入 `sys.stdout` 和 `sys.stderr` 的文本，非常适合测试 CLI 输出与错误提示 |
| **`caplog`** | `pytest.LogCaptureFixture` | 拦截标准库 `logging` 发出的日志记录，按级别、Logger 名、消息文本与结构化字段断言可观测性 |

下面用一段完整代码串联这四个内置 Fixture 的标准实战姿势：

```python
import logging
import os
from pathlib import Path
import sys
import pytest

logger = logging.getLogger("app.exporter")


def export_report(output_dir: Path) -> Path:
    env = os.environ.get("APP_ENV", "dev")
    target = output_dir / f"report-{env}.txt"
    target.write_text(f"env={env}\nstatus=ok\n", encoding="utf-8")
    logger.info("Report exported to %s (env=%s)", target.name, env)
    print(f"Exported: {target.name}")
    if env == "dev":
        print("Warning: running in dev mode", file=sys.stderr)
    return target


def test_export_report_full_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 1. monkeypatch: 临时设置环境变量，测试结束后自动恢复原值（即使中途失败）
    monkeypatch.setenv("APP_ENV", "staging")

    # 2. caplog: 指定捕获级别与目标 logger
    with caplog.at_level(logging.INFO, logger="app.exporter"):
        # 3. tmp_path: 传入隔离临时目录，不污染工作区
        result_file = export_report(tmp_path)

    # 验证落盘文件内容
    assert result_file == tmp_path / "report-staging.txt"
    assert result_file.read_text(encoding="utf-8") == "env=staging\nstatus=ok\n"

    # 4. capsys: 分别断言标准输出与标准错误（调用 readouterr() 会清空当前缓冲区）
    captured = capsys.readouterr()
    assert "Exported: report-staging.txt" in captured.out
    assert captured.err == ""

    # 验证结构化日志记录
    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "INFO"
    assert "report-staging.txt" in caplog.text
```

!!! warning "永远不要在测试里直接修改 `os.environ[\"KEY\"] = \"val\"`"
    直接操作全局 `os.environ`、`os.chdir()` 或直接给模块属性赋值，一旦测试在中途断言失败，后续清理代码不会执行，污染将泄露给同一进程中后续运行的所有测试！统一交给 `monkeypatch`（或在 `unittest` 中用 `mock.patch.dict(os.environ, ...)`），让框架保证清理。

---

## 参数化测试与标记管理（Markers）

### `@pytest.mark.parametrize` 与 `pytest.param(..., id=...)`

当同一段逻辑需要用 10 组边界输入验证时，**千万不要在测试函数里写 `for` 循环**：因为只要第 2 组输入失败，循环立即中断，你根本不知道第 3～10 组到底是对是错，且失败日志里很难一眼看出是哪一组数据翻车。

使用 `@pytest.mark.parametrize` 会将每一组参数展开为一条**独立的测试节点（Test Item）**——全部用例都会被独立运行和报告，彼此互不阻断。再配合 `pytest.param(..., id="...")` 给每组场景起一个语义化短名，报告清晰度立刻拉满：

```python
import pytest


def normalize_slug(raw: str) -> str:
    cleaned = "-".join(raw.strip().lower().split())
    if not cleaned:
        raise ValueError("slug 不能为空")
    return cleaned


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("Hello World", "hello-world", id="basic-spaces"),
        pytest.param("  Python   3.14  ", "python-3.14", id="extra-whitespace"),
        pytest.param("ALREADY-CLEAN", "already-clean", id="uppercase-hyphen"),
        pytest.param(
            "foo\t\nbar",
            "foo-bar",
            id="tabs-and-newlines",
        ),
    ],
)
def test_normalize_slug_valid(raw: str, expected: str) -> None:
    assert normalize_slug(raw) == expected
```

运行 `pytest -v` 时，每组测试会以 `test_normalize_slug_valid[extra-whitespace]` 这样清晰可读的名称展示，且可以用 `pytest -k "extra-whitespace"` 精准重跑单个失败场景。

### 多维笛卡尔积组合参数化

如果在同一个测试函数上**叠加多个 `@pytest.mark.parametrize` 装饰器**，pytest 会自动计算它们的**笛卡尔积**。这非常适合验证“多种编码格式 × 多种边界载荷”或“多种存储后端 × 多种并发级别”的组合矩阵：

```python
import json
import pytest


@pytest.mark.parametrize("ensure_ascii", [True, False], ids=["ascii", "utf8"])
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"msg": "你好"}, id="chinese"),
        pytest.param({"nums": [1, 2, 3], "ok": True}, id="nested"),
        pytest.param({}, id="empty"),
    ],
)
def test_json_roundtrip_matrix(
    payload: dict[str, object],
    ensure_ascii: bool,
) -> None:
    # 自动生成 2 × 3 = 6 条独立测试
    encoded = json.dumps(payload, ensure_ascii=ensure_ascii)
    assert json.loads(encoded) == payload
```

### 自定义标记（Markers）与 `--strict-markers` 防拼写事故

大型项目的测试套件往往同时包含毫秒级的纯单元测试、秒级的数据库集成测试和耗时较长的压力测试。通过自定义标记，可以在本地开发时快速跑纯单测，在 CI 合并前跑全量测试：

1. **在 `pyproject.toml` 中白名单注册所有自定义标记，并开启 `--strict-markers`**：

```toml
[tool.pytest.ini_options]
addopts = ["-ra", "--strict-markers"]
markers = [
    "slow: 运行时间超过 1 秒的耗时测试",
    "integration: 依赖真实数据库、文件系统或本地端口的集成测试",
    "smoke: 部署后核心主链路冒烟测试",
]
```

2. **在测试上打标并按布尔表达式筛选执行**：

```python
import pytest


@pytest.mark.integration
@pytest.mark.slow
def test_full_sqlite_migration_benchmark() -> None:
    ...
```

```sh
# 本地快速反馈：跳过 slow 与 integration
pytest -m "not slow and not integration"

# CI 集成测试阶段：仅运行 integration
pytest -m "integration"
```

开启 `--strict-markers` 的价值巨大：如果某位同学手滑写成了 `@pytest.mark.integraton`（少了一个 `i`），默认模式下 pytest 只会悄悄发一条很容易被淹没的警告，导致这条测试在 `-m "not integration"` 时仍被误跑、在 `-m "integration"` 时反而被漏掉；开启 `--strict-markers` 后，收集阶段直接报错退出，把拼写失误拦截在第一秒。

### `skip`、`skipif` 与 `xfail` 的正确使用语境

| 标记 | 适用语境 | 关键工程规范 |
| :--- | :--- | :--- |
| **`@pytest.mark.skip(reason=...)`** | 临时跳过已知无法运行的用例（如上游外部能力尚未交付） | 必须填写明确的 `reason`（最好附带 Issue 编号），禁止无理由长期静默跳过 |
| **`@pytest.mark.skipif(cond, reason=...)`** | **环境/平台条件不满足**（如仅 Linux 支持 `os.fork`、仅 Python 3.13+ 支持某特性） | 条件表达式应基于平台、版本或可选依赖探测，不要把环境判断散落在测试体 `if` 里 |
| **`@pytest.mark.xfail(reason=..., strict=True)`** | **已知尚未修复的 Bug 复现用例**（测试仍会真正执行！） | **强烈建议显式加上 `strict=True`**（或在 `pyproject.toml` 全局设 `xfail_strict = true`）：当 Bug 某天被意外或正式修好时，测试变成 `XPASS` 会直接转为 `FAILED`，提醒你及时移除 `xfail` 标记！ |

```python
import sys
import pytest


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX 文件权限位语义在 Windows 上不适用",
)
def test_posix_file_permissions() -> None:
    ...


@pytest.mark.xfail(
    reason="Issue #412: 时区夏令时回拨边界尚未修复",
    strict=True,
)
def test_dst_ambiguous_hour_fold() -> None:
    ...
```

---

## 测试替身（Test Doubles）与 `unittest.mock` 工程铁律

测试中最容易走偏的极端，就是**滥用 Mock**：为了测一个 20 行的业务函数，打了 6 层 `@patch`，断言内部每个私有方法被调用了多少次、传了什么顺序。结果代码稍微重构一下内部拆解逻辑（外部行为完全没变），测试却红了一大片——这种测试被称为**脆壳测试（Brittle Test / Change-Detector Test）**，它非但不能保护重构，反而会成为重构的最大阻力。

### 区分五类测试替身：优先用“依赖注入 + Fake”

Gerard Meszaros 在 *xUnit Test Patterns* 中将测试替身精确划分为五类，理解它们的区别才能选出耦合度最低的方案：

| 替身类型 | 核心职责 | Python 常见形态 | 耦合度与推荐度 |
| :--- | :--- | :--- | :--- |
| **Dummy（哑对象）** | 仅用于填补必填参数签名，测试中根本不会被真正调用 | `object()`、`None`、占位 `DummyLogger()` | 低；用于满足接口签名 |
| **Stub（桩对象）** | 对特定调用返回**预设好的固定结果或异常**，不校验调用次数 | 简单手写类或 `Mock(return_value=...)` | 中低；用于隔离外部输入 |
| **Fake（伪造实现）** | 拥有**真实可工作的简化业务逻辑**，但不适合上生产 | **内存字典版 `InMemoryUserRepo`**、SQLite `:memory:` | **最低、最推荐！** 测行为而非内部实现 |
| **Spy（间谍对象）** | 包装真实对象，**正常执行真实逻辑**的同时记录调用历史 | `unittest.mock.Mock(wraps=real_obj)` / `mocker.spy()` | 中；用于验证缓存命中/重试次数 |
| **Mock（模拟对象）** | 预先设定行为并**严格断言交互协议**（是否调用、调用几次、参数如何） | `create_autospec(...)` / `patch(..., autospec=True)` | 较高；仅在外部副作用边界（发邮件、扣款、发 Webhook）使用 |

下面看一个**“通过 `Protocol` 依赖注入 + 内存 Fake 替代重度 Mock”**的完整可运行范例。注意它不需要任何 `patch`，业务服务内部怎么重构查询方式，只要外部行为正确测试就稳如磐石：

```python
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Order:
    order_id: str
    amount_cents: int
    status: str = "CREATED"


class OrderRepository(Protocol):
    def get(self, order_id: str) -> Order | None: ...
    def save(self, order: Order) -> None: ...


class OrderService:
    """核心业务服务：依赖抽象协议，而非具体数据库驱动。"""

    def __init__(self, repo: OrderRepository) -> None:
        self._repo = repo

    def mark_paid(self, order_id: str) -> Order:
        order = self._repo.get(order_id)
        if order is None:
            raise KeyError(f"订单不存在: {order_id}")
        if order.status == "PAID":
            return order
        updated = Order(order.order_id, order.amount_cents, status="PAID")
        self._repo.save(updated)
        return updated


class InMemoryOrderRepository:
    """轻量级 Fake：真实实现了读写状态语义，零数据库 I/O，零 Mock 脆性。"""

    def __init__(self, initial: list[Order] | None = None) -> None:
        self._store: dict[str, Order] = {o.order_id: o for o in (initial or [])}

    def get(self, order_id: str) -> Order | None:
        return self._store.get(order_id)

    def save(self, order: Order) -> None:
        self._store[order.order_id] = order


# 单元测试：直接验证“最终可观测状态”，而非死盯内部调用细节
repo = InMemoryOrderRepository([Order("ORD-1", 9900)])
service = OrderService(repo)

paid = service.mark_paid("ORD-1")
assert paid.status == "PAID"
assert repo.get("ORD-1") == Order("ORD-1", 9900, status="PAID")
# 幂等性验证：重复支付不会出错也不会破坏状态
assert service.mark_paid("ORD-1") == paid
```

### 铁律 1：`patch` 替换路径黄金法则（Where to Patch）

当你面对遗留代码或外部副作用（如发 HTTP 请求、调用系统时钟）必须使用 `unittest.mock.patch` 时，Python 开发者踩过最多、最困惑的坑就是**“明明 patch 了函数，为什么测试里还是跑了真实实现？”**

根源在于 Python 的**名称绑定（Name Binding）机制**。请牢记这条黄金法则：

> **永远 patch“对象被查找到并使用的目标模块命名空间（Where it is looked up）”，而不是“对象被定义的源模块（Where it is defined）”！**

对比两种常见导入方式：

| 被测模块 `billing.py` 的导入写法 | 运行时属性查找路径 | 正确的 `patch` 目标 |
| :--- | :--- | :--- |
| `from time import time` 然后调用 `time()` | 在 `billing` 模块全局字典里直接查找名为 `time` 的引用（导入瞬间就绑定了原函数对象） | **`patch("billing.time")`**（patch `time.time` 完全无效！） |
| `import time` 然后调用 `time.time()` | 先找 `billing.time`（指向 `time` 模块对象），再在 `time` 模块上动态查找 `.time` 属性 | **`patch("billing.time.time")`** 或 `patch("time.time")`（推荐 `patch("billing.time.time")` 或直接 `patch.object`） |

下面的独立脚本在内存中模拟了 `billing_from`（使用 `from time import time`）和 `billing_import`（使用 `import time`）两个真实模块，直观展示反例为何失效、正例为何生效：

```python
import sys
import time
import types
from unittest.mock import patch

# 模拟模块 A: billing_from.py -> 使用了 `from time import time`
mod_from = types.ModuleType("billing_from")
exec(
    "from time import time\n"
    "def make_invoice_ts() -> int:\n"
    "    return int(time())\n",
    mod_from.__dict__,
)
sys.modules["billing_from"] = mod_from

# 模拟模块 B: billing_import.py -> 使用了 `import time`
mod_import = types.ModuleType("billing_import")
exec(
    "import time\n"
    "def make_invoice_ts() -> int:\n"
    "    return int(time.time())\n",
    mod_import.__dict__,
)
sys.modules["billing_import"] = mod_import

try:
    # ❌ 反例：对 `from time import time` 的模块去 patch 源模块 "time.time"
    with patch("time.time", return_value=1700000000.0):
        # billing_from 里的 `time` 仍然指向导入时绑定的原始 C 函数，patch 落空！
        assert mod_from.make_invoice_ts() != 1700000000
        # 而 billing_import 每次动态访问 time.time，所以受到了影响
        assert mod_import.make_invoice_ts() == 1700000000

    # ✅ 正例：永远 patch“使用它的目标模块命名空间”
    with patch("billing_from.time", return_value=1700000000.0):
        assert mod_from.make_invoice_ts() == 1700000000

    # ✅ 如果手里已经有目标模块引用，patch.object 更安全（IDE 可重构，不怕字符串拼错）
    with patch.object(mod_from, "time", return_value=1800000000.0):
        assert mod_from.make_invoice_ts() == 1800000000
finally:
    sys.modules.pop("billing_from", None)
    sys.modules.pop("billing_import", None)
```

### 铁律 2：`autospec=True` 与 `spec_set=True` 彻底封杀“假绿测试”

裸用 `Mock()` 或 `MagicMock()` 是生产测试中最危险的隐患之一，因为默认 `Mock` 对象会自动响应**任意不存在的属性访问和任意参数签名**：

1. **不存在的业务方法名默默通过**：尽管现代 Python 的 `Mock` 内置了对 `assert`/`asert` 前缀拼写错误的拦截，但如果你把业务方法 `charge()` 误写或重构为 `pay()` / `chrage()`，或者误写 `mock.verify_called_once()`，裸 `MagicMock` 依然不会报错，而是静默动态创建一个子 Mock 并放行——测试瞬间变绿，缺陷完全漏网！
2. **真实接口改名或改签名后测试依然全绿**：如果真实支付网关的 `charge(user_id, cents)` 某天重构成了 `charge(account_id, amount_cents)`，裸 `Mock` 依然会愉快地接受旧参数，直到代码上线才抛出 `TypeError`！

**铁律**：创建独立 Mock 时必须使用 `create_autospec(RealClass, instance=True, spec_set=True)`；使用 `patch` 时必须显式传入 **`autospec=True`**（更严格时用 `spec_set=True` 禁止动态写入不存在的属性）：

```python
from unittest.mock import MagicMock, create_autospec


class PaymentGateway:
    def charge(self, account_id: str, amount_cents: int) -> str:
        return f"txn_{account_id}_{amount_cents}"


# ❌ 危险的裸 MagicMock：错误方法名和错误签名统统静默放行！
unsafe_mock = MagicMock()
unsafe_mock.charge(wrong_kwarg=123)          # 参数完全不对 -> 静默通过！
unsafe_mock.chrage("acc_1", 500)             # 业务方法名拼错 -> 静默通过（灾难！）

# ✅ 安全的 autospec + spec_set：严格镜像真实类的方法名与函数签名
safe_mock = create_autospec(PaymentGateway, instance=True, spec_set=True)
safe_mock.charge.return_value = "txn_ok_001"

# 1. 合法调用正常工作
assert safe_mock.charge(account_id="acc_1", amount_cents=500) == "txn_ok_001"
safe_mock.charge.assert_called_once_with(account_id="acc_1", amount_cents=500)

# 2. 不存在或拼错的方法名立即抛出 AttributeError
try:
    safe_mock.chrage("acc_1", 500)
except AttributeError as exc:
    assert "chrage" in str(exc)
else:
    raise AssertionError("autospec 应当拦截拼写错误")

# 3. 参数签名不匹配立即抛出 TypeError
try:
    safe_mock.charge(wrong_kwarg=123)
except TypeError:
    pass
else:
    raise AssertionError("autospec 应当拦截非法参数签名")
```

### 铁律 3：`side_effect`、`call_args_list` 与 `ANY` 精准校验

相比只能返回单一固定值的 `return_value`，`side_effect` 支持三种极其强大的动态行为模拟：

1. **传入异常类或实例**：模拟网络超时、连接拒绝、磁盘满等故障路径；
2. **传入可迭代对象（`list` / `iterator`）**：每次调用依次吐出下一个元素，如果元素是异常则抛出——最适合测试**“前两次超时、第三次重试成功”**的弹性逻辑；
3. **传入自定义函数**：根据入参动态计算返回值。

同时，可以使用 `call_args_list`、`unittest.mock.call` 与 `unittest.mock.ANY`（忽略动态时间戳/UUID 等非关键字段）精确检验交互序列：

```python
from unittest.mock import ANY, call, create_autospec


class HttpClient:
    def post(self, url: str, *, payload: dict[str, object], request_id: str) -> int:
        raise NotImplementedError


def send_with_retry(client: HttpClient, url: str, payload: dict[str, object]) -> int:
    for attempt in range(1, 4):
        try:
            return client.post(url, payload=payload, request_id=f"req-{attempt}")
        except TimeoutError:
            if attempt == 3:
                raise
    raise AssertionError("unreachable")


# 模拟：第 1 次超时 -> 第 2 次超时 -> 第 3 次返回 200
mock_http = create_autospec(HttpClient, instance=True, spec_set=True)
mock_http.post.side_effect = [TimeoutError("t1"), TimeoutError("t2"), 200]

status = send_with_retry(mock_http, "https://api.example.com/events", {"k": "v"})

assert status == 200
assert mock_http.post.call_count == 3
# 使用 call() 与 ANY 校验调用序列，忽略动态变化的 request_id 或精确校验每一步
assert mock_http.post.call_args_list == [
    call("https://api.example.com/events", payload={"k": "v"}, request_id="req-1"),
    call("https://api.example.com/events", payload={"k": "v"}, request_id="req-2"),
    call("https://api.example.com/events", payload={"k": "v"}, request_id=ANY),
]
```

!!! tip "在 `pytest` 中使用 `pytest-mock` 的 `mocker` Fixture"
    如果使用多层 `@patch(...)` 装饰器，不仅容易搞反“从下往上”的参数注入顺序，还很难和 Fixture 优雅混用。安装 `pytest-mock` 后，直接在测试参数中注入 `mocker`（它是 `unittest.mock` 的轻量封装），写 `spy = mocker.spy(repo, "save")` 或 `mock_fn = mocker.patch("app.service.fetch", autospec=True)`，既避免嵌套缩进金字塔，又保证测试结束自动清理。

### 异步代码测试简述：`AsyncMock` 与 `pytest-asyncio`

测试 `async def` 协程代码有两个容易踩坑的细节：

1. **普通 `MagicMock` 不能被 `await`**：如果把一个 `async def` 方法替换成普通 `MagicMock`，运行 `await client.fetch()` 会直接报错 `TypeError: object MagicMock can't be used in 'await' expression`。必须使用标准库 Python 3.8+ 提供的 **`unittest.mock.AsyncMock`**（或者使用 `create_autospec` / `patch(..., autospec=True)`——它能自动识别源函数是 `async def` 并自动选用 `AsyncMock`！）。
2. **`pytest` 原生不直接驱动事件循环**：需安装 **`pytest-asyncio`** 并在 `pyproject.toml` 中开启 `asyncio_mode = "auto"`，之后就可以直接编写 `async def test_*` 测试函数和 `async def` Fixture，无需在每个函数上重复贴 `@pytest.mark.asyncio`。

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

使用标准库 `asyncio` + `AsyncMock`（以及 `unittest.IsolatedAsyncioTestCase`）验证协程行为的独立示例：

```python
import asyncio
from unittest.mock import AsyncMock, create_autospec


class AsyncPriceFeed:
    async def fetch_price(self, symbol: str) -> float:
        raise NotImplementedError


async def calc_order_total(feed: AsyncPriceFeed, symbol: str, qty: int) -> float:
    unit_price = await feed.fetch_price(symbol)
    return round(unit_price * qty, 2)


async def _verify() -> None:
    # create_autospec 会自动识别 fetch_price 是协程函数并绑定 AsyncMock
    feed = create_autospec(AsyncPriceFeed, instance=True, spec_set=True)
    assert isinstance(feed.fetch_price, AsyncMock)
    feed.fetch_price.return_value = 19.95

    total = await calc_order_total(feed, "PYTH", 3)
    assert total == 59.85
    feed.fetch_price.assert_awaited_once_with("PYTH")


asyncio.run(_verify())
```

---

## 生产级 `pyproject.toml` pytest 推荐配置清单

综合本节要点，一个现代 Python 工程（3.12+，`src/` 布局）在 `pyproject.toml` 中的推荐 pytest 配置如下：

```toml
[tool.pytest.ini_options]
minversion = "8.0"
testpaths = ["tests"]
addopts = [
    "-ra",
    "--strict-markers",
    "--strict-config",
]
xfail_strict = true
# 将未预期的告警提升为错误，避免弃用警告拖到升级大版本才爆炸
filterwarnings = [
    "error",
    "ignore::PendingDeprecationWarning",
]
markers = [
    "slow: 运行时间超过 1 秒的耗时测试",
    "integration: 依赖真实数据库、本地端口或文件系统的集成测试",
]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

---

## 练习与实战

### 练习 1：用“依赖注入 + 内存 Fake”取代脆壳 Mock，并用 `autospec` 守住外部告警边界

假设有一个用户注册服务 `register_user(email, repo, notifier)`：

- 如果邮箱已存在，抛出 `ValueError("邮箱已被注册")`；
- 否则保存用户到仓库 `repo`，并通过通知网关 `notifier.send_welcome(email)` 发送欢迎邮件。

请设计两个 `Protocol`（`UserRepo` 与 `Notifier`），编写服务函数并完成以下测试（仅使用 Python 标准库即可直接运行）：

1. 使用**轻量级内存 Fake**（`InMemoryUserRepo`）验证正常注册与重复邮箱报错；
2. 对具有外部副作用的 `Notifier` 使用 **`create_autospec(..., instance=True, spec_set=True)`** 验证：成功注册时恰好发送一次欢迎邮件；重复注册抛异常时**绝不发送**邮件。

??? success "点击查看答案与解析"

    这个设计展示了工业界最健康的测试替身组合策略：**对状态存储（仓库）使用内存 Fake 验证最终数据状态；仅对外部副作用通知接口使用带 `autospec` + `spec_set` 的严格 Mock 验证调用行为。**

    ```python
    from dataclasses import dataclass
    from typing import Protocol
    from unittest.mock import create_autospec


    @dataclass(frozen=True)
    class UserRecord:
        email: str


    class UserRepo(Protocol):
        def exists(self, email: str) -> bool: ...
        def add(self, user: UserRecord) -> None: ...


    class Notifier(Protocol):
        def send_welcome(self, email: str) -> None: ...


    def register_user(email: str, repo: UserRepo, notifier: Notifier) -> UserRecord:
        normalized = email.strip().lower()
        if repo.exists(normalized):
            raise ValueError(f"邮箱已被注册: {normalized}")
        user = UserRecord(email=normalized)
        repo.add(user)
        notifier.send_welcome(normalized)
        return user


    class InMemoryUserRepo:
        def __init__(self) -> None:
            self._users: dict[str, UserRecord] = {}

        def exists(self, email: str) -> bool:
            return email in self._users

        def add(self, user: UserRecord) -> None:
            self._users[user.email] = user


    class RealEmailNotifier:
        def send_welcome(self, email: str) -> None:
            raise RuntimeError("不应在单元测试中真实发信")


    # 1. 正常注册场景
    repo = InMemoryUserRepo()
    notifier = create_autospec(RealEmailNotifier, instance=True, spec_set=True)

    created = register_user("  Alice@Example.com ", repo, notifier)
    assert created == UserRecord(email="alice@example.com")
    assert repo.exists("alice@example.com")
    notifier.send_welcome.assert_called_once_with("alice@example.com")

    # 2. 重复注册场景：应抛 ValueError 且不能触发发信
    notifier.reset_mock()
    try:
        register_user("alice@example.com", repo, notifier)
    except ValueError as exc:
        assert "邮箱已被注册" in str(exc)
    else:
        raise AssertionError("重复邮箱应当抛出 ValueError")

    notifier.send_welcome.assert_not_called()
    print("练习 1 验证通过")
    ```

### 练习 2：排查并修复经典的 `patch` 路径失效与重试 `side_effect` 缺陷

阅读下面这段模拟测试代码，指出**为什么第一个 `patch` 导致测试失败**，并补充完整可运行的修复版本：同时验证当 `fetch_token` 第 1 次抛出 `ConnectionError`、第 2 次返回 `"tok_xyz"` 时，重试函数能返回 `"tok_xyz"` 且共尝试了 2 次。

```python
# auth_client.py
from token_api import fetch_token

def get_valid_token() -> str:
    for attempt in range(2):
        try:
            return fetch_token()
        except ConnectionError:
            if attempt == 1:
                raise
    raise AssertionError("unreachable")

# 错误的测试写法：
# with patch("token_api.fetch_token", side_effect=[ConnectionError, "tok_xyz"]):
#     assert auth_client.get_valid_token() == "tok_xyz"
```

??? success "点击查看答案与解析"

    **根因剖析**：`auth_client.py` 顶部使用了 `from token_api import fetch_token`，这在模块导入瞬间就在 `auth_client` 自己的全局命名空间里绑定了 `fetch_token` 函数对象的直接引用。随后去 `patch("token_api.fetch_token")` 只替换了源模块 `token_api` 里的属性，对 `auth_client.fetch_token` 毫无影响，因此测试依然会执行真实的 `fetch_token()`。

    **修复原则**：遵循“Where to patch”黄金法则，patch 目标必须是 **`"auth_client.fetch_token"`**，同时加上 `autospec=True` 防止签名漂移。

    ```python
    import sys
    import types
    from unittest.mock import patch

    # 构造源模块 token_api 与使用方模块 auth_client
    token_api = types.ModuleType("token_api")
    exec(
        "def fetch_token() -> str:\n"
        "    raise RuntimeError('不该调用真实的远端 token_api!')\n",
        token_api.__dict__,
    )
    sys.modules["token_api"] = token_api

    auth_client = types.ModuleType("auth_client")
    exec(
        "from token_api import fetch_token\n"
        "def get_valid_token() -> str:\n"
        "    for attempt in range(2):\n"
        "        try:\n"
        "            return fetch_token()\n"
        "        except ConnectionError:\n"
        "            if attempt == 1:\n"
        "                raise\n"
        "    raise AssertionError('unreachable')\n",
        auth_client.__dict__,
    )
    sys.modules["auth_client"] = auth_client

    try:
        # 正确 patch 使用方命名空间，并启用 autospec=True
        with patch(
            "auth_client.fetch_token",
            autospec=True,
            side_effect=[ConnectionError("net down"), "tok_xyz"],
        ) as mock_fetch:
            token = auth_client.get_valid_token()
            assert token == "tok_xyz"
            assert mock_fetch.call_count == 2
        print("练习 2 验证通过")
    finally:
        sys.modules.pop("auth_client", None)
        sys.modules.pop("token_api", None)
    ```

### 练习 3：编写组合使用 `tmp_path`、`monkeypatch`、`parametrize` 与 `pytest.raises` 的配置加载测试

假设有如下配置读取函数 `load_timeout(config_file: Path) -> float`：

- 优先读取环境变量 `APP_TIMEOUT`（若有则转为 `float`）；
- 否则读取 `config_file` 文件里的纯数字文本；
- 若最终数值小于等于 `0`，抛出 `ValueError("timeout 必须大于 0")`。

请使用 `pytest` 写出覆盖以下场景的参数化测试套件：

1. 通过 `tmp_path` 写入配置文件并在未设环境变量时正确读取；
2. 通过 `monkeypatch.setenv` 验证环境变量优先级高于文件内容；
3. 使用 `@pytest.mark.parametrize` + `pytest.param(..., id=...)` + `pytest.raises(..., match=...)` 覆盖 `0`、`-3.5` 与非数字 `"abc"` 三种非法输入；
4. 用 `pytest.approx` 验证浮点配置 `"0.1"` 读取结果。

??? success "点击查看答案与解析"

    将文件隔离（`tmp_path`）、环境变量隔离（`monkeypatch`）、异常精准匹配（`pytest.raises`）与参数化组合在一起，是编写高可读性、零副作用 `pytest` 测试的标准范式：

    ```python
    import os
    from pathlib import Path
    import pytest


    def load_timeout(config_file: Path) -> float:
        raw = os.environ.get("APP_TIMEOUT")
        if raw is None:
            raw = config_file.read_text(encoding="utf-8").strip()
        value = float(raw)
        if value <= 0:
            raise ValueError(f"timeout 必须大于 0，收到: {value}")
        return value


    def test_load_timeout_from_file_when_env_unset(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("APP_TIMEOUT", raising=False)
        cfg = tmp_path / "timeout.txt"
        cfg.write_text("0.1\n", encoding="utf-8")

        assert load_timeout(cfg) == pytest.approx(0.1)


    def test_env_overrides_config_file(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cfg = tmp_path / "timeout.txt"
        cfg.write_text("5.0", encoding="utf-8")
        monkeypatch.setenv("APP_TIMEOUT", "12.5")

        assert load_timeout(cfg) == pytest.approx(12.5)


    @pytest.mark.parametrize(
        ("raw_value", "pattern"),
        [
            pytest.param("0", r"必须大于 0", id="zero"),
            pytest.param("-3.5", r"必须大于 0", id="negative"),
            pytest.param("abc", r"could not convert string to float", id="non-numeric"),
        ],
    )
    def test_load_timeout_invalid_values(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        raw_value: str,
        pattern: str,
    ) -> None:
        cfg = tmp_path / "timeout.txt"
        cfg.write_text("3.0", encoding="utf-8")
        monkeypatch.setenv("APP_TIMEOUT", raw_value)

        with pytest.raises(ValueError, match=pattern):
            load_timeout(cfg)
    ```
