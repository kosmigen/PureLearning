# pytest、测试数据与模拟对象

本文介绍 `pytest` 的测试发现与断言重写机制、Fixture 依赖注入与资源清理、参数化与标记管理、测试替身选型以及 `unittest.mock` 隔离技巧。标准库示例基于 Python 3.12–3.14；第三方示例使用 `pytest`（8.0+），异步与辅助模拟部分涉及可选插件 `pytest-mock` 与 `pytest-asyncio`（可通过 `uv add --dev pytest pytest-mock pytest-asyncio` 安装）。如果项目仅使用标准库，可先阅读[单元测试入门](unit-tests.md)。

## 测试发现与断言机制

### 测试发现规则与运行入口

在项目根目录执行 `pytest`（或 `uv run pytest`）时，`pytest` 会按默认规则递归扫描测试项。首次整理测试目录时，建议先运行 `python -m pytest --collect-only` 核对实际收集到的节点，再执行筛选或全量运行：

| 扫描层级 | 默认匹配规则 | 注意事项 |
| :--- | :--- | :--- |
| 测试文件 | `test_*.py` 或 `*_test.py` | 建议统一使用 `test_<模块名>.py` 命名，集中放在 `tests/` 目录 |
| 测试函数 | 模块顶层以 `test_` 开头的函数 | 无需继承基类，函数名应说明被测场景与预期结果 |
| 测试类 | 以 `Test` 开头且**没有 `__init__` 方法**的类 | 仅收集类中 `test_` 开头的方法；定义 `__init__` 会导致整个类被跳过并触发 `PytestCollectionWarning` |
| 标准库兼容 | 自动收集 `unittest.TestCase` 子类 | 已有 `unittest` 套件可以直接用 `pytest` 运行，再按需逐步迁移 |

常用命令行选项包括：`-v` 查看完整节点名、`-k "expr"` 按名称表达式筛选、`-x` 首错即停、`--lf` 仅重跑上次失败用例。在采用 `src/` 布局的项目中（参见[项目目录结构、包布局与运行入口](01-project-layout-and-entrypoints.md)），可在根目录 `pyproject.toml` 固定基础入口配置：

```toml
[tool.pytest.ini_options]
minversion = "8.0"
testpaths = ["tests"]
addopts = ["-ra", "--strict-markers", "--strict-config"]
```

其中 `-ra` 汇总除通过外的所有状态（失败、跳过、预期失败），`--strict-markers` 拦截未注册标记，`--strict-config` 在配置键拼错时直接报错。

### 原生 `assert` 与 AST 断言重写

标准 Python 中 `assert a == b` 失败时只抛出不含细节的 `AssertionError`。在 `pytest` 中，同一句原生 `assert` 却能直接标出嵌套字典里哪个键不同、字符串从哪一处出现分歧。

这依赖 `pytest` 在测试收集阶段向 `sys.meta_path` 注册的导入钩子（`AssertionRewritingHook`）。测试模块编译为字节码前，该钩子会对抽象语法树（AST）执行重写：

1. 拆解每条 `assert expr`，把比较运算两侧及函数调用、下标访问等子表达式的中间结果缓存到临时变量；
2. 断言为假时，调用内部钩子 `pytest_assertrepr_compare` 为 `dict`、`list`、`set`、`str`、`dataclass` 等类型生成结构化差异报告，并将重写后的字节码缓存到 `__pycache__/*.pyc`。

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
    assert actual == expected
```

断言失败时的诊断输出如下：

```text
E       AssertionError: assert {'id': 1001, 'quota': {'daily_limit': 500, 'used': 120}, 'roles': ['viewer', 'editor']}
E                            == {'id': 1001, 'quota': {'daily_limit': 500, 'used': 120}, 'roles': ['viewer', 'admin']}
E         Omitting 2 identical items, use -vv to show
E         Differing items:
E         {'roles': ['viewer', 'editor']} != {'roles': ['viewer', 'admin']}
```

使用 AST 断言重写时需要注意两条边界：

- **不要使用 `python -O` 运行测试**：优化模式 `-O` 会在编译期剥离所有 `assert` 语句，导致测试假通过。
- **自定义辅助断言模块需要显式注册**：`pytest` 默认只重写测试文件与 `conftest.py` 中的 `assert`。如果把共用断言抽到 `tests/helpers/assertions.py`，应在 `tests/conftest.py` 顶部导入该模块之前调用 `pytest.register_assert_rewrite("tests.helpers.assertions")`，否则辅助函数里的失败断言不会展示详细差异。

### 精确断言异常：`pytest.raises`

验证失败路径与验证正常路径同样重要。使用 `pytest.raises` 时应遵循三条约定：

1. 指定具体的异常类型，避免写成宽泛的 `pytest.raises(Exception)` 或 `pytest.raises(BaseException)`，否则 `TypeError`、`KeyError`、`AttributeError` 等编程错误会被误当作预期异常放过；
2. 配合 `match=r"..."` 校验错误消息（或通过 `exc_info.value` 核对自定义异常的结构化字段），防止其他无关位置抛出同类异常造成误判；
3. `with pytest.raises(...)` 代码块内只放应当抛出异常的那一行调用，不要把准备数据的代码也包进去。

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

    assert exc_info.value.balance == 200
    assert exc_info.value.required == 500
```

### 浮点数容差断言：`pytest.approx`

受 IEEE 754 二进制浮点表示精度限制，`0.1 + 0.2` 的结果是 `0.30000000000000004`，直接写 `assert 0.1 + 0.2 == 0.3` 会失败。`pytest.approx()` 提供容差比较，默认采用相对误差 `rel=1e-6` 和绝对误差 `abs=1e-12`（满足其一即判定相等），并支持对 `list`、`tuple`、`dict` 及 NumPy 数组整体比较：

```python
import pytest


def compute_metrics(values: list[float]) -> dict[str, float]:
    total = sum(values)
    return {"total": total, "mean": total / len(values)}


def test_float_assertions_with_approx() -> None:
    assert 0.1 + 0.2 == pytest.approx(0.3)

    result = compute_metrics([0.1, 0.2, 0.3])
    assert result == pytest.approx({"total": 0.6, "mean": 0.2}, rel=1e-6)

    # 期望值为 0.0 时，相对误差 rel * 0.0 恒为 0，需要显式传入 abs
    residual = 1e-9 - 1e-9 + 5e-10
    assert residual == pytest.approx(0.0, abs=1e-8)
```

### 告警断言：`pytest.warns`

库或内部 SDK 将旧接口标记为废弃时，也应为告警编写测试，防止后续重构把提示静默删除：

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

## Fixture 依赖注入与资源清理

Fixture 通过测试函数的参数名声明依赖，不需要手动调用初始化函数，也不用把所有准备工作堆进基类的 `setUp` / `tearDown`。

### 五种作用域与状态隔离

`@pytest.fixture(scope=...)` 控制资源实例的创建与销毁频率，生命周期由短到长依次为：

| 作用域 `scope` | 生命周期 | 适用资源 | 状态污染风险与防范 |
| :--- | :--- | :--- | :--- |
| `function`（默认） | 每个测试函数独立创建并销毁 | 临时目录、内存对象、Fake 仓库、单测事务 | 隔离度最高，默认优先使用 |
| `class` | 同一测试类内共享一份 | 按类组织的只读客户端或轻量数据 | 类内测试不应原地修改该对象 |
| `module` | 同一测试文件内共享一份 | 解析开销较大的只读数据集、只读快照 | 避免返回可变 `list`/`dict` 让测试修改 |
| `package` | 同一测试包目录（含子目录）内共享 | 集成测试子包共用的无状态服务实例 | 仅用于确认无共享写状态的场景 |
| `session` | 整个 `pytest` 进程仅创建一次 | 测试数据库引擎、容器实例、大型模型权重 | 必须配合 `function` 级事务回滚或清表 Fixture 隔离写入 |

作用域更宽的 Fixture 不能请求作用域更窄的 Fixture（例如 `session` 级 Fixture 不能注入 `function` 级的 `tmp_path` 或 `monkeypatch`），否则 `pytest` 会直接报 `ScopeMismatch`。

数据库集成测试的常见组合是**宽作用域建连接与表结构 + 窄作用域做事务回滚**：`session` 级 Fixture 只建一次连接与 Schema，`function` 级 Fixture 为每条测试开启独立事务并在结束时回滚，同时兼顾执行速度与数据隔离。

### `yield` Fixture 与清理顺序

在 Fixture 中用 `yield` 替代 `return`，即可把准备（Setup）与清理（Teardown）写在同一个函数内：

- `yield` 之前的代码准备资源并向测试函数提供值；
- 无论测试通过、断言失败还是抛出未捕获异常，`yield` 之后的清理代码都会执行；
- 若 Fixture `A` 依赖 Fixture `B`，清理按后进先出（LIFO）顺序进行，先清理 `A` 再清理 `B`。

```python
from collections.abc import Iterator
import sqlite3
import pytest


@pytest.fixture(scope="session")
def db_engine() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT UNIQUE)")
    conn.commit()
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture(scope="function")
def db_session(db_engine: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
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
    count = db_session.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    assert count == 0
```

需要注意一条容易忽略的边界：**如果在 `yield` 之前发生异常，`yield` 之后的清理代码不会执行**。如果单个 Fixture 先申请了资源 A，又在申请资源 B 时抛异常，资源 A 就会泄漏。解决办法是拆成两个单一职责的 `yield` Fixture（让 B 依赖 A），或在单个 Fixture 中使用 `contextlib.ExitStack` / `request.addfinalizer` 托管清理。

### `conftest.py` 目录共享与工厂 Fixture

`conftest.py` 由 `pytest` 自动发现和加载，用于在不写 `import` 语句的情况下跨测试文件共享 Fixture：

```text
tests/
├── conftest.py              # 全局共享：时钟、通用配置、自定义 Hook
├── unit/
│   ├── conftest.py          # 仅 unit/ 下生效：可覆盖上层同名 Fixture（如注入内存 Fake）
│   └── test_pricing.py
└── integration/
    ├── conftest.py          # 仅 integration/ 下生效：注入真实 SQLite 或 HTTP TestClient
    └── test_order_api.py
```

使用 `conftest.py` 有两条约定：子目录中的同名 Fixture 会按就近原则覆盖父目录定义，只影响该目录及其子目录；不要在测试文件中手动 `import conftest`，否则可能导致模块被重复加载、Fixture 重复注册。此外，`autouse=True` 会让 Fixture 隐式作用于范围内所有测试，仅适合极少数全局隔离逻辑（如清理全局缓存），普通依赖应优先通过参数显式注入。

当一条测试需要创建多个不同属性的对象时，可以让 Fixture 返回一个工厂函数（Factory as Fixture），并在 `yield` 之后集中回收创建过的资源：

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


def test_admin_and_member_distinct(make_user: Callable[..., User]) -> None:
    admin = make_user("root", is_admin=True)
    member = make_user("bob")
    assert admin.is_admin and not member.is_admin
    assert admin.user_id != member.user_id
```

### 常用内置 Fixture

`pytest` 内置了四个覆盖文件、环境、标准输出与日志隔离的高频 Fixture：

| 内置 Fixture | 类型 | 典型用途 |
| :--- | :--- | :--- |
| `tmp_path` | `pathlib.Path`（`function` 级） | 为每条测试创建独立临时目录；会话级临时目录可用 `tmp_path_factory` |
| `monkeypatch` | `pytest.MonkeyPatch` | 临时修改环境变量（`setenv`/`delenv`）、对象属性（`setattr`）、字典项（`setitem`）和工作目录（`chdir`），测试结束自动复原 |
| `capsys` | `pytest.CaptureFixture[str]` | 捕获 `sys.stdout` 与 `sys.stderr` 输出，适合验证 CLI 文本与错误提示 |
| `caplog` | `pytest.LogCaptureFixture` | 捕获标准库 `logging` 记录，可按日志级别、Logger 名称、消息内容与记录列表断言 |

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
    monkeypatch.setenv("APP_ENV", "staging")

    with caplog.at_level(logging.INFO, logger="app.exporter"):
        result_file = export_report(tmp_path)

    assert result_file == tmp_path / "report-staging.txt"
    assert result_file.read_text(encoding="utf-8") == "env=staging\nstatus=ok\n"

    # readouterr() 会读取并清空当前捕获缓冲区
    captured = capsys.readouterr()
    assert "Exported: report-staging.txt" in captured.out
    assert captured.err == ""

    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "INFO"
    assert "report-staging.txt" in caplog.text
```

在测试中不要直接写 `os.environ["KEY"] = "val"`、`os.chdir(...)` 或直接改写模块全局变量。一旦测试中途断言失败，手动还原代码不会执行，状态污染会扩散给同一进程中后续执行的其他测试。统一通过 `monkeypatch`（或在标准库 `unittest` 中使用 `mock.patch.dict`）修改，由框架保证还原。

## 参数化与标记管理

### 参数化与语义化用例 ID

同一逻辑需要验证多组边界输入时，不要在测试函数内部写 `for` 循环。循环在第一个失败处就会中断，无法得知剩余样本的结果，报错位置也不够直观。

`@pytest.mark.parametrize` 会将每组参数展开为独立的测试节点，全部用例彼此独立运行和汇报。搭配 `pytest.param(..., id="...")` 给每组场景命名，输出更易辨认：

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
        pytest.param("foo\t\nbar", "foo-bar", id="tabs-and-newlines"),
    ],
)
def test_normalize_slug_valid(raw: str, expected: str) -> None:
    assert normalize_slug(raw) == expected
```

运行 `pytest -v` 时会显示 `test_normalize_slug_valid[extra-whitespace]`，并且可以用 `pytest -k "extra-whitespace"` 单独重跑某一组失败输入。若参数需要先交给同名 Fixture 预处理（例如按配置名构造不同客户端），还可以传入 `indirect=True`（或 `indirect=["client"]`）。

### 多维笛卡尔积组合

在同一个测试函数上叠加多个 `@pytest.mark.parametrize` 装饰器时，`pytest` 会自动生成参数的笛卡尔积，适合测试“编码格式 × 载荷类型”或“后端实现 × 并发模式”这类组合矩阵：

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
    # 生成 2 x 3 = 6 条独立测试
    encoded = json.dumps(payload, ensure_ascii=ensure_ascii)
    assert json.loads(encoded) == payload
```

### 自定义标记与 `--strict-markers`

测试套件通常同时包含毫秒级单元测试、依赖真实数据库的集成测试以及耗时较长的压力测试。通过自定义标记，本地开发和 CI 可以按需筛选范围。先在 `pyproject.toml` 注册标记白名单并开启 `--strict-markers`：

```toml
[tool.pytest.ini_options]
addopts = ["-ra", "--strict-markers"]
markers = [
    "slow: 运行时间超过 1 秒的耗时测试",
    "integration: 依赖真实数据库、文件系统或本地端口的集成测试",
    "smoke: 部署后核心主链路冒烟测试",
]
```

在测试函数上声明标记后，用 `-m` 传入布尔表达式筛选：

```python
import pytest


@pytest.mark.integration
@pytest.mark.slow
def test_full_sqlite_migration() -> None:
    ...
```

```sh
# 本地快速反馈：跳过 slow 与 integration
pytest -m "not slow and not integration"

# CI 集成测试阶段：仅运行 integration
pytest -m "integration"
```

开启 `--strict-markers` 非常实用：如果有人把 `@pytest.mark.integration` 误拼为 `@pytest.mark.integraton`，默认模式只会发出容易被忽略的警告，导致该用例在 `-m "not integration"` 时被误跑、在 `-m "integration"` 时被漏掉；开启严格模式后，收集阶段会直接报错退出。

### `skip`、`skipif` 与 `xfail`

| 标记 | 适用场景 | 工程约定 |
| :--- | :--- | :--- |
| `@pytest.mark.skip(reason=...)` | 暂时无法运行的用例（如上游依赖未就绪） | 必须写明 `reason`（建议关联 Issue 编号），避免长期无故跳过 |
| `@pytest.mark.skipif(cond, reason=...)` | 平台、Python 版本或可选依赖不满足 | 基于运行环境条件声明，不要在测试体内部写 `if ...: return` 静默通过 |
| `@pytest.mark.xfail(reason=..., strict=True)` | 复现已知未修复缺陷的用例（测试仍会执行） | 加上 `strict=True`（或全局设 `xfail_strict = true`），缺陷被修好导致 `XPASS` 时立即转为失败，提醒及时移除标记 |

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
    reason="Issue #412: 夏令时回拨边界尚未修复",
    strict=True,
)
def test_dst_ambiguous_hour_fold() -> None:
    ...
```

## 测试替身与 `unittest.mock`

### 五类测试替身与“依赖注入 + Fake”优先

Gerard Meszaros 在 *xUnit Test Patterns* 中将测试替身分为五类，选型时应优先选择与被测代码内部实现耦合度更低的方案：

| 替身类型 | 职责 | Python 常见写法 | 适用场合 |
| :--- | :--- | :--- | :--- |
| Dummy（哑对象） | 仅填补必填参数签名，测试期间不会被调用 | `object()`、`None`、占位类 | 满足接口签名要求 |
| Stub（桩对象） | 对特定调用返回预设值或抛出预设异常，不校验交互细节 | 简单函数、轻量类或 `Mock(return_value=...)` | 隔离外部输入与故障响应 |
| Fake（伪造实现） | 具备真实可工作的简化逻辑，但不用于生产 | 内存字典仓库、`sqlite3.connect(":memory:")` | 优先推荐：测试可观测行为而非内部调用步骤 |
| Spy（间谍对象） | 包装真实对象，正常执行真实逻辑并记录调用历史 | `Mock(wraps=real_obj)`、`mocker.spy()` | 验证缓存命中、重试次数等 |
| Mock（模拟对象） | 预设响应并严格校验交互协议（是否调用、次数、参数） | `create_autospec(...)`、`patch(..., autospec=True)` | 仅用于外部副作用边界（发邮件、扣款、Webhook） |

下面用 `Protocol` 依赖注入配合内存 Fake 替代重度 Mock。业务类内部如何调整查询方式，只要外部可观测状态不变，测试就无需跟着改写：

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
    def __init__(self, initial: list[Order] | None = None) -> None:
        self._store: dict[str, Order] = {o.order_id: o for o in (initial or [])}

    def get(self, order_id: str) -> Order | None:
        return self._store.get(order_id)

    def save(self, order: Order) -> None:
        self._store[order.order_id] = order


def test_mark_paid_is_idempotent() -> None:
    repo = InMemoryOrderRepository([Order("ORD-1", 9900)])
    service = OrderService(repo)

    paid = service.mark_paid("ORD-1")
    assert paid.status == "PAID"
    assert repo.get("ORD-1") == Order("ORD-1", 9900, status="PAID")
    # 重复支付保持幂等
    assert service.mark_paid("ORD-1") == paid
```

### `patch` 替换路径原则：替换查找处而非定义处

面对遗留代码或外部副作用（如文件、系统时钟、网络客户端）必须使用 `unittest.mock.patch` 时，最常见的问题是“明明替换了函数，测试却仍然调用了旧实现”。先看一个只用标准库的例子：

```python
from io import StringIO
from unittest.mock import patch


def load_count() -> int:
    with open("counts.txt", encoding="utf-8") as file:
        return int(file.read())


with patch("builtins.open", return_value=StringIO("12\n")) as fake_open:
    print(load_count())
    fake_open.assert_called_once_with("counts.txt", encoding="utf-8")
```

输出：

```text
12
```

这里 `load_count` 所在模块没有自己绑定名为 `open` 的对象，运行时沿作用域链查找到内置命名空间 `builtins.open`，所以 `patch("builtins.open", ...)` 生效。如果在 `report.py` 顶层先写了 `from builtins import open as read_file`，执行时查找的就是 `report.read_file`，此时必须替换 `report.read_file`。测试真实路径和编码问题时，直接使用 `tmp_path` 写入真实临时文件通常更可靠。

这一现象源于 Python 的名称绑定规则：

> 永远替换**对象被查找到的模块命名空间（Where it is looked up）**，而不是**对象被定义的源模块（Where it is defined）**。

两种导入方式的查找路径差异如下：

| 被测模块 `billing.py` 的写法 | 运行时查找路径 | 正确的 `patch` 目标 |
| :--- | :--- | :--- |
| `from time import time`，调用 `time()` | 直接在 `billing` 的全局字典里读取导入时绑定的函数引用 | `patch("billing.time")`（替换 `time.time` 不会影响它） |
| `import time`，调用 `time.time()` | 先找到 `billing.time` 模块对象，再动态查找其 `.time` 属性 | `patch("billing.time.time")` 或 `patch("time.time")`（优先 `patch("billing.time.time")` 或 `patch.object`） |

下面的独立脚本在内存中构造了 `billing_from` 与 `billing_import` 两个模块，直接对照不同 `patch` 目标的效果：

```python
import sys
import types
from unittest.mock import patch

mod_from = types.ModuleType("billing_from")
exec(
    "from time import time\n"
    "def make_invoice_ts() -> int:\n"
    "    return int(time())\n",
    mod_from.__dict__,
)
sys.modules["billing_from"] = mod_from

mod_import = types.ModuleType("billing_import")
exec(
    "import time\n"
    "def make_invoice_ts() -> int:\n"
    "    return int(time.time())\n",
    mod_import.__dict__,
)
sys.modules["billing_import"] = mod_import

try:
    # 替换源模块 time.time：对 billing_from 无效，仅影响 billing_import
    with patch("time.time", return_value=1700000000.0):
        print("patch time.time -> from:", mod_from.make_invoice_ts() == 1700000000)
        print("patch time.time -> import:", mod_import.make_invoice_ts() == 1700000000)

    # 替换使用方命名空间 billing_from.time：生效
    with patch("billing_from.time", return_value=1700000000.0):
        print("patch billing_from.time ->", mod_from.make_invoice_ts())

    # 已有模块或对象引用时，patch.object 可以避免路径字符串拼错
    with patch.object(mod_from, "time", return_value=1800000000.0):
        print("patch.object ->", mod_from.make_invoice_ts())
finally:
    sys.modules.pop("billing_from", None)
    sys.modules.pop("billing_import", None)
```

输出：

```text
patch time.time -> from: False
patch time.time -> import: True
patch billing_from.time -> 1700000000
patch.object -> 1800000000
```

### `autospec=True` 与 `spec_set=True` 防止接口漂移

直接使用无约束的 `Mock()` 或 `MagicMock()` 会掩盖接口变更。默认 `Mock` 虽然会拦截以 `assert` 或 `asert` 开头的常见断言拼写错误，但对任意不存在的业务方法名和任意参数签名都会静默生成子 Mock 并放行。一旦真实类的 `charge(user_id, cents)` 改名为 `charge(account_id, amount_cents)`，裸 Mock 测试依然全绿，问题会被推迟到运行时才暴露。

创建独立 Mock 时应使用 `create_autospec(RealClass, instance=True, spec_set=True)`；使用 `patch` 时传入 `autospec=True`（需要禁止动态赋值不存在的属性时加上 `spec_set=True`）：

```python
from unittest.mock import MagicMock, create_autospec


class PaymentGateway:
    def charge(self, account_id: str, amount_cents: int) -> str:
        return f"txn_{account_id}_{amount_cents}"


# 裸 MagicMock：拼错方法名和错误参数都不会报错
unsafe_mock = MagicMock()
unsafe_mock.charge(wrong_kwarg=123)
unsafe_mock.chrage("acc_1", 500)

# autospec + spec_set：严格校验方法名与函数签名
safe_mock = create_autospec(PaymentGateway, instance=True, spec_set=True)
safe_mock.charge.return_value = "txn_ok_001"

print("合法调用:", safe_mock.charge(account_id="acc_1", amount_cents=500))
safe_mock.charge.assert_called_once_with(account_id="acc_1", amount_cents=500)

for label, fn in [
    ("拼错方法名", lambda: safe_mock.chrage("acc_1", 500)),
    ("非法关键字参数", lambda: safe_mock.charge(wrong_kwarg=123)),
]:
    try:
        fn()
    except (AttributeError, TypeError) as exc:
        print(f"{label} -> {type(exc).__name__}: {exc}")
```

输出：

```text
合法调用: txn_ok_001
拼错方法名 -> AttributeError: Mock object has no attribute 'chrage'
非法关键字参数 -> TypeError: missing a required argument: 'account_id'
```

### `side_effect`、`call_args_list` 与 `ANY`

`return_value` 只能返回单一固定值，而 `side_effect` 支持三种动态行为：

1. 传入异常类或异常实例：模拟超时、连接中断、磁盘写满等错误路径；
2. 传入可迭代对象（如 `list`）：每次调用依次取出下一个元素，遇到异常对象则抛出，适合验证重试逻辑；
3. 传入可调用对象：根据每次实参动态计算返回值。

校验多次调用序列时，可结合 `call_args_list`、`unittest.mock.call` 与 `unittest.mock.ANY`（忽略动态时间戳或随机请求 ID 等非关键字段）：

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


def test_send_with_retry_succeeds_on_third_attempt() -> None:
    mock_http = create_autospec(HttpClient, instance=True, spec_set=True)
    mock_http.post.side_effect = [TimeoutError("t1"), TimeoutError("t2"), 200]

    status = send_with_retry(mock_http, "https://api.example.com/events", {"k": "v"})

    assert status == 200
    assert mock_http.post.call_count == 3
    assert mock_http.post.call_args_list == [
        call("https://api.example.com/events", payload={"k": "v"}, request_id="req-1"),
        call("https://api.example.com/events", payload={"k": "v"}, request_id="req-2"),
        call("https://api.example.com/events", payload={"k": "v"}, request_id=ANY),
    ]
```

### 使用 `pytest-mock` 的 `mocker` Fixture

叠加多个 `@unittest.mock.patch` 装饰器时，参数按装饰器“从下往上”的逆序注入，容易搞混，也不便于和 pytest Fixture 混用。安装 `pytest-mock` 后，可以直接在测试函数参数中注入 `mocker`（它是 `unittest.mock` 的薄封装），所有补丁会在测试结束后自动撤销：

```python
def test_notify_uses_mocker(mocker) -> None:
    mock_send = mocker.patch("app.service.send_email", autospec=True)
    spy_save = mocker.spy(repo, "save")
    ...
```

### 异步代码测试：`AsyncMock` 与 `pytest-asyncio`

测试 `async def` 协程函数时有两个常见注意点：

1. 普通 `MagicMock` 不能直接被 `await`，调用时会报 `TypeError: object MagicMock can't be used in 'await' expression`。应使用 `unittest.mock.AsyncMock`（Python 3.8+），或直接使用 `create_autospec` / `patch(..., autospec=True)`——它们会自动识别协程函数并绑定 `AsyncMock`。
2. `pytest` 原生不管理异步事件循环。可以安装 `pytest-asyncio` 并在 `pyproject.toml` 中设置 `asyncio_mode = "auto"`，之后就能直接编写 `async def test_*` 和异步 Fixture，不必在每条用例上重复写 `@pytest.mark.asyncio`（仅用标准库时，则可使用 `unittest.IsolatedAsyncioTestCase`）。

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

下面用标准库 `asyncio` 与 `create_autospec` 展示协程替身的行为及 `assert_awaited_once_with` 校验：

```python
import asyncio
from unittest.mock import AsyncMock, create_autospec


class AsyncPriceFeed:
    async def fetch_price(self, symbol: str) -> float:
        raise NotImplementedError


async def calc_order_total(feed: AsyncPriceFeed, symbol: str, qty: int) -> float:
    unit_price = await feed.fetch_price(symbol)
    return round(unit_price * qty, 2)


async def main() -> None:
    feed = create_autospec(AsyncPriceFeed, instance=True, spec_set=True)
    feed.fetch_price.return_value = 19.95

    total = await calc_order_total(feed, "PYTH", 3)
    print("is AsyncMock:", isinstance(feed.fetch_price, AsyncMock))
    print("total:", total)
    feed.fetch_price.assert_awaited_once_with("PYTH")


asyncio.run(main())
```

输出：

```text
is AsyncMock: True
total: 59.85
```

## `pyproject.toml` 推荐配置

综合前述选项，一个采用 `src/` 布局的 Python 3.12+ 项目可在 `pyproject.toml` 中集中维护以下 `pytest` 配置：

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

不要把类似 `-m "not slow"` 的跳过参数直接写死进公共 `addopts`，否则 CI 也会静默漏跑本该覆盖的集成与耗时用例。关于测试分层比例、行与分支覆盖率以及性质测试，可继续阅读[测试设计与覆盖率](08-test-design-and-coverage.md)。

## 习题

??? question "习题 1：用“依赖注入 + 内存 Fake”与 `autospec` 测试用户注册服务"

    有一个用户注册服务 `register_user(email, repo, notifier)`：

    - 将 `email` 去首尾空格并转为小写；若已存在则抛出 `ValueError("邮箱已被注册: ...")`；
    - 否则保存到仓库 `repo`，再调用 `notifier.send_welcome(email)` 发送欢迎邮件。

    请使用 `Protocol` 定义 `UserRepo` 与 `Notifier`，实现服务函数并编写一段仅依赖标准库的测试代码：

    1. 用内存 Fake（`InMemoryUserRepo`）验证正常注册与重复注册报错；
    2. 对 `Notifier` 使用 `create_autospec(..., instance=True, spec_set=True)`，验证成功注册恰好发信一次，重复注册失败时不会发信。

    ??? note "参考解答"

        对状态存储使用内存 Fake 验证最终数据状态，仅对外部副作用接口使用带 `autospec` 和 `spec_set` 的 Mock 校验交互，既能降低重构脆弱性，又能防止接口签名漂移：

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


        repo = InMemoryUserRepo()
        notifier = create_autospec(RealEmailNotifier, instance=True, spec_set=True)

        # 1. 正常注册
        created = register_user("  Alice@Example.com ", repo, notifier)
        assert created == UserRecord(email="alice@example.com")
        assert repo.exists("alice@example.com")
        notifier.send_welcome.assert_called_once_with("alice@example.com")

        # 2. 重复注册：报错且不发信
        notifier.reset_mock()
        try:
            register_user("alice@example.com", repo, notifier)
        except ValueError as exc:
            assert "邮箱已被注册" in str(exc)
        else:
            raise AssertionError("重复邮箱应当抛出 ValueError")

        notifier.send_welcome.assert_not_called()
        print("测试通过")
        ```

??? question "习题 2：排查 `patch` 路径失效并验证重试 `side_effect`"

    下面这段测试中，为什么 `patch("token_api.fetch_token", ...)` 无法拦截 `auth_client.get_valid_token()` 里的调用？请说明原因，并给出正确的替换方式，验证第 1 次抛出 `ConnectionError`、第 2 次返回 `"tok_xyz"` 时能够重试成功且共调用 2 次。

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


    # 失效的测试写法：
    # with patch("token_api.fetch_token", side_effect=[ConnectionError, "tok_xyz"]):
    #     assert auth_client.get_valid_token() == "tok_xyz"
    ```

    ??? note "参考解答"

        `auth_client.py` 顶部写了 `from token_api import fetch_token`，在模块导入时就在 `auth_client` 的全局命名空间里直接绑定了原函数对象。随后 `patch("token_api.fetch_token")` 只改写了 `token_api` 模块上的属性，对 `auth_client.fetch_token` 没有影响。

        按“替换查找处”的原则，应将目标改为 `"auth_client.fetch_token"` 并加上 `autospec=True`：

        ```python
        import sys
        import types
        from unittest.mock import patch

        token_api = types.ModuleType("token_api")
        exec(
            "def fetch_token() -> str:\n"
            "    raise RuntimeError('不应调用真实的 token_api')\n",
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
            with patch(
                "auth_client.fetch_token",
                autospec=True,
                side_effect=[ConnectionError("net down"), "tok_xyz"],
            ) as mock_fetch:
                token = auth_client.get_valid_token()
                assert token == "tok_xyz"
                assert mock_fetch.call_count == 2
            print("重试验证通过")
        finally:
            sys.modules.pop("auth_client", None)
            sys.modules.pop("token_api", None)
        ```

??? question "习题 3：组合 `tmp_path`、`monkeypatch`、`parametrize` 与 `pytest.raises` 测试配置加载"

    实现并测试函数 `load_timeout(config_file: Path) -> float`：

    - 若设置了环境变量 `APP_TIMEOUT`，优先将其转为 `float`；
    - 否则读取 `config_file` 中的文本并转为 `float`；
    - 若数值 `<= 0`，抛出 `ValueError("timeout 必须大于 0，收到: ...")`。

    请用 `pytest` 编写测试覆盖：未设环境变量时从 `tmp_path` 文件读取 `"0.1"`（用 `pytest.approx` 验证）、环境变量覆盖文件内容，以及用参数化验证 `"0"`、`"-3.5"`、`"abc"` 三种非法输入。

    ??? note "参考解答"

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

## 参考资料

- [pytest Documentation](https://docs.pytest.org/)
- [pytest — How to use fixtures](https://docs.pytest.org/en/stable/how-to/fixtures.html)
- [unittest.mock — mock object library (Python 3 文档)](https://docs.python.org/3/library/unittest.mock.html)
- [pytest-mock Documentation](https://pytest-mock.readthedocs.io/)
- [pytest-asyncio Documentation](https://pytest-asyncio.readthedocs.io/)
