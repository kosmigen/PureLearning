# 测试体系设计、覆盖率与性质测试

会写 `pytest` 语法，不等于能搭建一套值得信赖的测试体系。许多工程团队都曾陷入这样的怪圈：仓库里攒了上千条测试、代码覆盖率看板飙到了 95%，结果线上依然频繁爆出边界 Bug，CI 还动不动因为“偶尔超时”或“执行顺序变了”随机飘红，最后大家养成了“CI 红了就点一下 Re-run”的危险习惯。

真正成熟的测试工程必须在**质量信心（Confidence）、反馈速度（Speed）与维护成本（Maintenance Cost）**之间取得系统平衡。本节从测试分层架构、系统化用例设计、覆盖率与变异测试的真相、基于性质的自动化探索（`Hypothesis`），一直讲到如何根除偶发脆弱测试（Flaky Tests）。

```mermaid
flowchart LR
    Static["0. 静态检查底座\nRuff + mypy / Pyright\n(毫秒级，拦截类型与语法错误)"] --> Unit["1. 单元测试 Unit\n纯领域逻辑 / 状态机 / 性质测试\n(毫秒级，占主体)"]
    Unit --> Integration["2. 集成测试 Integration\n真实 SQLite / 文件系统 / HTTP 路由\n(百毫秒级，验证模块协同)"]
    Integration --> Contract["3. 契约测试 Contract\nJSON Schema / Pydantic / API 边界\n(防止破坏下游调用方)"]
    Contract --> E2E["4. 端到端测试 E2E\n核心业务主链路冒烟\n(秒级，精简克制)"]
```

---

## 测试分层策略：测试金字塔 vs 测试奖杯

### 两种经典模型的理念演进

关于不同层次的测试应该投入多少比例，软件工程界有两种广为流传的指导模型：

- **测试金字塔（Test Pyramid，Mike Cohn）**：强调底座宽、顶部尖——大量极速且廉价的**单元测试**构成基座，中层是适量的**集成测试**，塔尖只保留极少数**端到端（E2E）测试**。这一模型特别适合算法密集、业务规则复杂、核心域可与外部 I/O 清晰解耦的 Python 后端服务与数据引擎。
- **测试奖杯（Testing Trophy，Kent C. Dodds）**：在现代全栈与微服务语境下提出修正——最底层是几乎零成本的**静态分析（Lint + Type Check）**，主体最宽的部分则是**中等粒度的集成测试**（例如直接请求真实 ASGI 路由 + 真实 SQLite/测试库，而不是把内部协作全 Mock 掉），辅以覆盖复杂算法的单元测试和极少数 E2E 测试。

两者的共识其实高度一致：**越靠近底层，执行越快、定位越准、越不容易脆断；越靠近顶层，越贴近真实用户环境，但越慢、越难排错。**在 Python 工程中，把静态类型检查（见 [06 静态类型检查工程实践](06-static-type-checking.md)）作为零成本底座，再用**“高密度单元测试 + 关键边界真实集成测试 + 契约测试 + 精简 E2E”**的组合，通常是性价比最高的实践。

### 四类运行时测试的职责边界与投入比例

| 测试层级 | 核心职责与验证目标 | 外部依赖策略 | 单条典型耗时 | 建议投入比例 |
| :--- | :--- | :--- | :--- | :--- |
| **单元测试（Unit）** | 验证纯业务规则、边界计算、状态机转换、数据清洗与解析逻辑 | **零外部 I/O**（不碰磁盘、网络、真实数据库、系统时钟；必要时注入轻量 Fake） | `< 5 ms` | **60% – 70%** |
| **集成测试（Integration）** | 验证模块与真实基础设施的协同：真实 SQLite / PostgreSQL 事务、HTTP 路由与中间件、真实文件读写与子进程 | 使用真实本地引擎（如 `sqlite3`、`tmp_path`、FastAPI/Starlette `TestClient`） | `10 ms – 500 ms` | **20% – 25%** |
| **契约测试（Contract）** | 锁定跨服务/跨团队边界的序列化格式：JSON Schema、Pydantic 模型向后兼容性、消息队列事件字段、OpenAPI 规范 | 校验真实序列化样本（Golden Fixtures / Schema Validator），不启远端服务 | `< 20 ms` | **5% – 10%** |
| **端到端测试（E2E）** | 模拟真实用户走完核心高价值旅程（如注册 → 下单 → 支付回调 → 生成发票） | 接近生产的完整部署栈 | `1 s – 30 s` | **约 5%**（严格克制） |

### 实践示范：清晰拆分单元测试与 SQLite 集成测试

下面展示如何把“纯领域折扣计算”（适合毫秒级单测）与“SQLite 订单落库查询”（适合真实集成测试）分层解耦，而不是混在一坨里：

```python
from dataclasses import dataclass
import sqlite3


@dataclass(frozen=True)
class LineItem:
    sku: str
    unit_price_cents: int
    quantity: int


# 1. 纯领域逻辑：零 I/O，极其适合高密度单元测试与性质测试
def calculate_order_total(items: list[LineItem], *, coupon_rate: float = 0.0) -> int:
    if not (0.0 <= coupon_rate <= 0.5):
        raise ValueError(f"优惠折扣必须在 [0.0, 0.5] 范围内，收到: {coupon_rate}")
    subtotal = sum(item.unit_price_cents * item.quantity for item in items)
    return round(subtotal * (1.0 - coupon_rate))


# 2. 基础设施持久化层：通过真实 SQLite 集成测试验证 SQL 语法、唯一约束与行映射
def save_and_fetch_total(conn: sqlite3.Connection, order_id: str, total_cents: int) -> int:
    conn.execute(
        "INSERT INTO orders (order_id, total_cents) VALUES (?, ?)",
        (order_id, total_cents),
    )
    row = conn.execute(
        "SELECT total_cents FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    assert row is not None
    return int(row[0])


# --- 单元测试：纯内存计算 ---
assert calculate_order_total([LineItem("BOOK", 4000, 2)], coupon_rate=0.25) == 6000

# --- 集成测试：验证真实 SQLite 表约束与 SQL 执行 ---
with sqlite3.connect(":memory:") as conn:
    conn.execute(
        "CREATE TABLE orders (order_id TEXT PRIMARY KEY, total_cents INTEGER NOT NULL CHECK(total_cents >= 0))"
    )
    assert save_and_fetch_total(conn, "ORD-100", 6000) == 6000
```

---

## 系统化用例设计方法论

凭直觉随手写两个“正常路径（Happy Path）”用例，往往只能测出开发者自己本来就想到的情况，而真正的生产事故几乎全部藏在边界与组合分支里。工程化的用例设计依赖三套久经考验的方法论。

### AAA / Given-When-Then 结构化编写规范

每一条高质量测试都应该呈现清晰的三段式视觉结构，让任何阅读者 3 秒内看懂“前置条件 → 被测动作 → 期望结果”：

- **Arrange（Given / 准备）**：构造输入数据、初始化对象与隔离环境；
- **Act（When / 执行）**：**仅调用一次**被测行为（通常只有 1～2 行）；
- **Assert（Then / 断言）**：验证唯一聚焦的行为结果或状态变化。

```python
def test_apply_promo_code_reduces_total_for_eligible_cart() -> None:
    # Arrange (Given): 构造满足满减门槛的购物车
    items = [LineItem("KEYBOARD", 10000, 1), LineItem("MOUSE", 5000, 2)]

    # Act (When): 应用 20% 优惠券
    final_total = calculate_order_total(items, coupon_rate=0.2)

    # Assert (Then): 实付金额准确折算且不改变原始条目
    assert final_total == 16000
    assert len(items) == 2
```

!!! tip "两条提高测试可读性的铁律"
    1. **一个测试聚焦一个逻辑行为**：不要把“创建 → 修改 → 取消 → 重复取消报错 → 审计日志”塞进同一个长达 80 行的 `test_order_lifecycle()` 中——一旦前面失败，后面全被屏蔽。
    2. **测试体中严禁出现复杂控制流**：如果测试里写出了 `if / else` 或嵌套 `for` 循环，说明测试本身就需要被测试了；请改用 `@pytest.mark.parametrize` 展开为扁平的独立用例。

### 等价类划分与边界值分析（Equivalence Partitioning & BVA）

不可能穷举所有输入，但我们可以把输入域切分为**行为等价的分区**（例如合法区间、下溢非法区间、上溢非法区间），再在每个分区的**精确边界及紧邻点**（`min - 1`、`min`、`min + 1`、`max - 1`、`max`、`max + 1`）重点布防——因为绝大多数 `off-by-one`（差一错误）都发生在 `<` 错写成 `<=` 的临界点上。

Python 工程中最容易藏匿 Bug 的高频边界清单：

| 输入维度 | 必测边界值与极端样本 | 常见故障类型 |
| :--- | :--- | :--- |
| **数值与区间** | `0`、`-1`、`1`、闭区间端点 `[a, b]` 与半开区间 `[a, b)` 紧邻点、`float("nan")`、`float("inf")` | 除零、`>`/`>=` 写反、切片漏掉最后一个元素 |
| **集合与分页** | 空输入 `""`/`[]`/`{}`、单元素 `[x]`、恰好整除（如 `total=20, page_size=10`）、超出总页数 | `IndexError`、多算一页空白页、`max([])` 报错 |
| **日期与时间** | 闰年 `2024-02-29`、世纪平年 `1900-02-28`、世纪闰年 `2000-02-29`、跨年 `12-31 -> 01-01`、夏令时跳变 | 简单 `+ 365` 天错位、无时区 naive datetime 混算 |
| **文本与 Unicode** | 纯空白 `"   \t\n"`、零宽字符、非断行空格 `\u00a0`、组合字符/Emoji（`"👨‍👩‍👧‍👦"`）、德语 `"ß".casefold()`、非法 UTF-8 字节与 NUL 字节 `"\x00"` | 按字节截断乱码、大小写比较漏判、正则回溯超时 |

下面的分页计算函数直观体现了边界值分析如何一次拦截多类隐蔽缺陷：

```python
def paginate(total_items: int, page: int, page_size: int) -> tuple[int, int, int]:
    """返回 (total_pages, start_offset, end_offset) 的半开切片区间 [start, end)。"""
    if total_items < 0:
        raise ValueError("total_items 不能为负数")
    if page < 1 or page_size < 1:
        raise ValueError("page 和 page_size 必须 >= 1")

    total_pages = (total_items + page_size - 1) // page_size
    start = min((page - 1) * page_size, total_items)
    end = min(start + page_size, total_items)
    return total_pages, start, end


# 边界值矩阵：0 条数据、单元素、恰好整除、尾页不足、页码越界
assert paginate(total_items=0, page=1, page_size=10) == (0, 0, 0)
assert paginate(total_items=1, page=1, page_size=10) == (1, 0, 1)
assert paginate(total_items=20, page=2, page_size=10) == (2, 10, 20)   # 恰好整除！
assert paginate(total_items=21, page=3, page_size=10) == (3, 20, 21)   # 尾页仅 1 条
assert paginate(total_items=20, page=5, page_size=10) == (2, 20, 20)   # 超出页码返回空区间
```

### 决策表（Decision Table）与状态转换测试（State Transition）

#### 1. 决策表：系统化覆盖多条件组合

当业务规则同时依赖 3～4 个布尔条件时（例如电商退货政策），靠脑子想很容易漏掉某些组合分支。先列出**决策表**，把所有规则折叠成互斥且完备的用例行，再一对一翻译成 `@pytest.mark.parametrize` 参数表：

| 规则编号 | 已支付 (`is_paid`) | 签收 7 天内 (`within_7d`) | 未拆封 (`unopened`) | VIP 会员 (`is_vip`) | 期望结果 |
| :---: | :---: | :---: | :---: | :---: | :--- |
| R1 | 否 | 任意 | 任意 | 任意 | 拒绝：未支付订单不可退货 |
| R2 | 是 | 否 | 任意 | 否 | 拒绝：超过 7 天退货期 |
| R3 | 是 | 否 | 任意 | 是 | 批准：VIP 享 15 天延保人工审核通道 |
| R4 | 是 | 是 | 是 | 任意 | 批准：极速自动退款 |
| R5 | 是 | 是 | 否 | 是 | 批准：VIP 拆封折旧退款 |
| R6 | 是 | 是 | 否 | 否 | 拒绝：已拆封商品不支持无理由退货 |

#### 2. 状态转换测试：覆盖合法流转与非法跃迁

订单、任务调度、支付流水、审批工作流本质上都是**有限状态机（FSM）**。测试状态机时不能只测主干正常路径（`PENDING → PAID → SHIPPED → DELIVERED`），更必须显式断言**非法跃迁会拒绝并抛出明确异常**（例如已发货订单不允许直接取消、已取消订单不允许再次支付）：

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PAID: pay()
    PENDING --> CANCELLED: cancel()
    PAID --> SHIPPED: ship()
    PAID --> CANCELLED: cancel()
    SHIPPED --> DELIVERED: deliver()
    DELIVERED --> [*]
    CANCELLED --> [*]
```

```python
from enum import StrEnum


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class InvalidStateTransitionError(RuntimeError):
    pass


ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.PAID, OrderStatus.CANCELLED}),
    OrderStatus.PAID: frozenset({OrderStatus.SHIPPED, OrderStatus.CANCELLED}),
    OrderStatus.SHIPPED: frozenset({OrderStatus.DELIVERED}),
    OrderStatus.DELIVERED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


def transition(current: OrderStatus, target: OrderStatus) -> OrderStatus:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStateTransitionError(f"非法状态跃迁: {current} -> {target}")
    return target


# 1. 验证所有合法流转
assert transition(OrderStatus.PENDING, OrderStatus.PAID) is OrderStatus.PAID
assert transition(OrderStatus.PAID, OrderStatus.SHIPPED) is OrderStatus.SHIPPED
assert transition(OrderStatus.SHIPPED, OrderStatus.DELIVERED) is OrderStatus.DELIVERED

# 2. 验证高危非法跃迁必须被强拦截（例如已发货或已取消不可回滚/再支付）
for illegal_src, illegal_dst in [
    (OrderStatus.SHIPPED, OrderStatus.CANCELLED),
    (OrderStatus.CANCELLED, OrderStatus.PAID),
    (OrderStatus.DELIVERED, OrderStatus.CANCELLED),
    (OrderStatus.PENDING, OrderStatus.SHIPPED),  # 跳过支付直接发货！
]:
    try:
        transition(illegal_src, illegal_dst)
    except InvalidStateTransitionError:
        pass
    else:
        raise AssertionError(f"应当拦截非法跃迁 {illegal_src} -> {illegal_dst}")
```

---

## 代码覆盖率与“100% 覆盖率幻觉”

在 Python 生态中，度量测试覆盖率的标准工具是 **`coverage.py`**，搭配 **`pytest-cov`** 插件在运行测试时顺带采集：

```sh
pytest --cov --cov-branch --cov-report=term-missing
```

但覆盖率是最容易被误用的工程指标之一。牢记 Dijkstra 的名言精神：**低覆盖率一定意味着存在大片测试盲区；但高覆盖率（甚至 100% 行覆盖率）绝不等于代码没有 Bug！**

### 行覆盖率（Line Coverage）vs 分支覆盖率（Branch Coverage）

默认只看**行覆盖率（Statement / Line Coverage）**存在一个极具欺骗性的盲点：**没有 `else` 的单分支 `if` 语句**。只要某条测试让 `if` 条件为 `True` 走过一遍，`if` 内部与外部的所有代码行就全部被标记为“已覆盖（100%）”，而 `if` 条件为 `False` 的隐式跳转路径却**一次都没有测过**！

看下面这个真实生产中极其常见的潜伏 Bug 反例：

```python
def format_discount_badge(price_cents: int, *, is_vip: bool) -> str:
    # 隐患：只在 is_vip=True 分支里给 label 赋值，漏写了 else 初始化！
    if is_vip:
        label = "VIP-20%"
        price_cents = round(price_cents * 0.8)
    # 如果仅靠一条 is_vip=True 的测试，上面第 3、4、5 行以及下面 return 行全都会执行，
    # 行覆盖率统计高达 100%！但一旦线上遇到普通用户 (is_vip=False)，立即 UnboundLocalError 崩溃！
    return f"[{label}] {price_cents / 100:.2f}"


# 仅测了 is_vip=True：执行了函数里的每一行代码（100% 行覆盖率！）
assert format_discount_badge(10000, is_vip=True) == "[VIP-20%] 80.00"

# 启用 branch = true 后，coverage.py 会明确报告 Partial Branch（3->exit/return 假分支从未走过）！
# 真实调用 is_vip=False 立刻暴露隐藏炸弹：
try:
    format_discount_badge(10000, is_vip=False)
except UnboundLocalError:
    pass
else:
    raise AssertionError("预期暴露未初始化变量 Bug")
```

因此，**工程中启用覆盖率检查时，必须始终开启 `branch = true`（分支覆盖率）**，它能精准标出 `3->6` 这种“只走过 True 没走过 False”的半覆盖分支（Partial Branch）以及短路布尔表达式 `a and b` 中从未触发的跳转路径。

### 变异测试（Mutation Testing）直觉：覆盖率 ≠ 断言质量

即使行覆盖率和分支覆盖率双双达到 100%，依然可能存在巨大的“假安全感”——**因为覆盖率只衡量“代码有没有被执行过”，完全不衡量“测试断言有没有真正验证结果”！**

试想一个极端情况：测试里只调用了函数 `result = is_adult(20)`，甚至只写了一句敷衍的 `assert isinstance(result, bool)`——代码 100% 跑完了，但就算函数内部把 `>=` 改错成 `>`，测试依然全绿！

检验测试套件**真实抓虫能力**的黄金思维模型叫做 **变异测试（Mutation Testing，Python 工具如 `mutmut`）**：

> **变异测试检验法则**：假设故意往源代码里注入一个微小故障（称为一个 **Mutant 变异体**，例如把 `age >= 18` 悄悄改成 `age > 18`，或把 `and` 改成 `or`、把 `+` 改成 `-`），然后重跑测试套件：
>
> - 如果**至少有一条测试稳定失败**，说明这个变异体被**杀死（Killed）**——测试断言有效；
> - 如果**全部测试依然通过**，说明这个变异体**存活（Survived）**——测试存在致命断言漏洞或缺少边界用例！

下面用一段纯 Python 脚本演示“100% 分支覆盖却让 `>=` → `>` 变异体存活”与“补充精确边界断言杀死变异体”的鲜明对比：

```python
from collections.abc import Callable


def is_eligible_original(age: int) -> bool:
    return age >= 18


def is_eligible_mutant(age: int) -> bool:
    # 模拟变异体：故意将边界 >= 改为 >
    return age > 18


def weak_tests(fn: Callable[[int], bool]) -> None:
    # True 分支和 False 分支都测到了（100% 行覆盖 + 100% 分支覆盖！）
    assert fn(25) is True
    assert fn(10) is False


def strong_tests(fn: Callable[[int], bool]) -> None:
    # 补充精确边界值 17 / 18
    assert fn(17) is False
    assert fn(18) is True
    assert fn(25) is True


# 弱测试在原版和变异体上都能通过 -> 变异体存活（测试存在边界盲区！）
weak_tests(is_eligible_original)
weak_tests(is_eligible_mutant)

# 强测试在原版通过，但在变异体上立刻失败 -> 成功杀死变异体！
strong_tests(is_eligible_original)
try:
    strong_tests(is_eligible_mutant)
except AssertionError:
    pass
else:
    raise AssertionError("强测试应当杀死 >= 改为 > 的变异体")
```

### 生产级 `pyproject.toml` 覆盖率配置模板

盲目追求 100% 覆盖率往往会适得其反（为了凑数字而给无关紧要的 `if TYPE_CHECKING:` 或防御性日志写垃圾测试）。更务实的工程做法是：**开启分支覆盖 + 合理排除不可执行/静态类型专用分支 + 设定 80%–90% 的 CI 硬门禁底线（`fail_under`）**：

```toml
[tool.coverage.run]
source = ["src"]
branch = true
# 并行执行 pytest -n auto 时避免多个 worker 写坏同一个 .coverage 文件
parallel = true
omit = [
    "*/__main__.py",
    "*/migrations/*",
]

[tool.coverage.report]
# 在终端精准列出未覆盖的行号与半覆盖分支（如 42->48）
show_missing = true
skip_covered = true
precision = 1
# 设定合理底线，防止新提交拉低整体水位；核心金融/基础库模块可提高到 90
fail_under = 85.0
exclude_also = [
    "pragma: no cover",
    "if TYPE_CHECKING:",
    "if __name__ == .__main__.:",
    "@overload",
    "raise NotImplementedError",
    "assert_never\\(",
    "^\\s*\\.\\.\\.\\s*$",
]
```

!!! warning "谨慎使用 `# pragma: no cover`"
    `# pragma: no cover` 只应用于真正无法或无意义在单测中触发的防御性分支（如操作系统专属降级路径、不可达的类型收窄哨兵）。严禁为了绕过 CI 的 `fail_under` 门禁而在核心业务逻辑上贴 `# pragma: no cover`——Code Review 应对此零容忍。

---

## 基于性质的测试（Property-Based Testing，`Hypothesis` 实战）

传统的**基于示例的测试（Example-Based Testing）**需要工程师自己构造输入与预期输出（例如测 `encode("aaabbc") == "3a2b1c"`）。人类思维天然带有盲区——你很难主动想到给字符串塞进空串、空字符 `"\x00"`、长达 2000 字符的重复数字、或者混合了 Emoji 的输入。

**基于性质的测试（Property-Based Testing，PBT）**彻底反转了这一思路：你不再手写几个孤立例子，而是**用数学不变量（Invariants / Properties）声明函数在合法定义域内必须永恒成立的性质**，然后交给 Python 生态最顶尖的 PBT 框架 **`Hypothesis`** 自动生成成百上千组极具破坏力的随机与边界输入去“攻击”你的代码。

### 五大经典通用不变量模式

初学 PBT 时最大的障碍是“我不知道该写什么性质”。事实上，绝大多数业务与基础库代码都可以套用以下五类通用性质：

| 不变量模式 | 数学表达式 | 典型适用场景 |
| :--- | :--- | :--- |
| **1. 往返对称性（Round-trip）** | `decode(encode(x)) == x` | 序列化/反序列化、压缩/解压、加解密、URL/Base64 编解码、ORM 存库再读出 |
| **2. 结构守恒律（Invariants & Conservation）** | 排序后非递减且 `Counter(out) == Counter(inp)` | 排序、分组聚合、余额转账（总金额守恒）、分片合并 |
| **3. 幂等性（Idempotence）** | `f(f(x)) == f(x)` | 字符串规范化、路径归一化、代码格式化、去重、REST `PUT`/`DELETE` |
| **4. 测试预言机 / 差分对比（Oracle）** | `fast_impl(x) == naive_ref(x)` | 用简单暴力算法校验高性能缓存/二分/向量化重构实现是否等价 |
| **5. 健壮性（No-Crash / Fuzzing）** | 对任意输入绝不抛出未文档化异常 | 文本解析器、路由匹配器、配置文件读取器 |

下面是用 `Hypothesis` 编写的三大核心不变量实战代码（`strategies` 简写为 `st`）：

```python
from collections import Counter
from hypothesis import example, given, strategies as st


# 被测函数 1：游程编码与解码（注意：故意留一个经典隐患——未处理数字字符或空串）
def rle_encode(text: str) -> list[tuple[str, int]]:
    if not text:
        return []
    result: list[tuple[str, int]] = []
    current = text[0]
    count = 1
    for ch in text[1:]:
        if ch == current:
            count += 1
        else:
            result.append((current, count))
            current, count = ch, 1
    result.append((current, count))
    return result


def rle_decode(pairs: list[tuple[str, int]]) -> str:
    return "".join(ch * count for ch, count in pairs)


# 性质 1：往返对称性 —— 任意 Unicode 字符串编码再解码必须逐字符还原
@given(st.text())
@example("")  # 显式钉死已知的关键回归边界，每次运行必先验证
def test_rle_roundtrip(text: str) -> None:
    assert rle_decode(rle_encode(text)) == text


# 性质 2：排序性质 —— 输出有序 + 元素多重集（每个元素的出现频次）严格守恒
@given(st.lists(st.integers()))
def test_sort_invariants(nums: list[int]) -> None:
    result = sorted(nums)
    assert len(result) == len(nums)
    assert all(a <= b for a, b in zip(result, result[1:]))
    assert Counter(result) == Counter(nums)


# 性质 3：幂等性 —— 规范化函数连续执行两次的结果与执行一次完全一致
def normalize_tags(tags: list[str]) -> list[str]:
    return sorted({tag.strip().lower() for tag in tags if tag.strip()})


@given(st.lists(st.text(max_size=20)))
def test_normalize_tags_is_idempotent(tags: list[str]) -> None:
    once = normalize_tags(tags)
    twice = normalize_tags(once)
    assert twice == once
```

### 自动收缩（Shrinking）的威力：从混沌反例提炼出最小复现

传统随机模糊测试（Fuzzing）最大的痛点是：好不容易随机撞出一个失败输入，结果是一个长达 500 个字符、充满生僻符号的恐怖列表，人眼根本没法调试。

`Hypothesis` 最令人惊艳的能力是**自动收缩（Shrinking）**：一旦它用某个庞大复杂的输入触发了断言失败，它不会立刻停下来，而是会自动反复尝试**删减元素、缩短字符串、将数字向 `0` 逼近、将生僻字符简化为 `'a'` 或 `'0'`**，同时确认简化后的输入依然能复现同一个失败，直到收敛出**极简的最小反例（Minimal Counterexample）**，并将其存入本地 `.hypothesis/examples` 数据库确保下次运行第一时间重放该失败！

下面用一段仅依赖标准库的迷你演示，直观感受“随机探索发现复杂反例 → 自动收缩提炼最小反例”的完整工作过程：

```python
import random


def buggy_average_positive(nums: list[int]) -> float:
    """含隐患函数：当列表全是负数或 0 时过滤后为空，触发 ZeroDivisionError！"""
    positives = [x for x in nums if x > 0]
    return sum(positives) / len(positives)


def fails(nums: list[int]) -> bool:
    try:
        buggy_average_positive(nums)
        return False
    except ZeroDivisionError:
        return True


def shrink_list(failing: list[int]) -> list[int]:
    """极简收缩器：不断尝试删除元素与把数值向 0 靠近，同时保持失败复现。"""
    current = list(failing)
    changed = True
    while changed:
        changed = False
        # 1. 尝试删掉任意一个元素，看是否依然失败
        for i in range(len(current)):
            candidate = current[:i] + current[i + 1 :]
            if fails(candidate):
                current = candidate
                changed = True
                break
        if changed:
            continue
        # 2. 尝试把元素向 0 缩减（如 -87 -> 0）
        for i, val in enumerate(current):
            if val != 0:
                candidate = current.copy()
                candidate[i] = 0
                if fails(candidate):
                    current = candidate
                    changed = True
                    break
    return current


rng = random.Random(7)
# 第一步：随机探索撞出一个包含负数与零的复杂失败样本
raw_counterexample = [-87, -3, 0, -412, -19]
assert fails(raw_counterexample)

# 第二步：自动收缩提炼出最纯粹的根因——空列表 [] 就会直接触发除零！
minimal = shrink_list(raw_counterexample)
assert minimal == []
```

---

## 打造高确定性测试套件与消灭脆弱测试（Flaky Tests）

**脆弱测试（Flaky Test）**是指在不修改任何代码的前提下，有时通过、有时失败的测试。它对工程团队的杀伤力极大：只要仓库里存在 3 条经常随机失败的测试，工程师很快就会对红色构建麻木，顺手重跑直到碰巧变绿——而真正致命的回归 Bug 就会趁机混入主干。

绝大多数 Flaky Tests 都可以归结为五大非确定性根源，每一种都有干净利落的工程根治方案：

| 非确定性根源 | 典型坏代码症状 | 工程根治方案 |
| :--- | :--- | :--- |
| **1. 依赖真实墙上时钟与 `time.sleep()`** | `time.sleep(1.1)` 等待 TTL 过期；午夜 23:59:59 跨天跑 CI 时日期不匹配；CI 机器负载高时超时 | **依赖注入可控时钟** `clock: Callable[[], float] = time.monotonic`（或使用 `time-machine` / `freezegun`），让时间在测试中瞬时推进 |
| **2. 依赖全局不可控随机源** | 直接调 `random.choice()`、`uuid.uuid4()` 做断言或抽样测试 | 注入显式种子实例 `rng: random.Random`（如 `random.Random(42)`），或仅断言不变量性质 |
| **3. 依赖公网接口或写死本地端口** | 单测连真实外部 API；本地集成测试写死监听 `127.0.0.1:8080` 导致并行跑 CI 时 `Address already in use` | 单测零公网调用；本地临时测试服务器一律绑定 **端口 `0`**（`("127.0.0.1", 0)`），由操作系统自动分配空闲端口并反查 `getsockname()[1]` |
| **4. 共享全局可变状态（顺序敏感）** | 模块级 `@lru_cache`、全局字典缓存、类属性列表未清理，单跑某文件通过、换顺序或全量跑失败 | 避免模块级可变单例；无法避免时用 `autouse=True` Fixture 在每条测试后 `.cache_clear()`；用 **`pytest-randomly`** 随机打乱测试顺序暴露隐藏耦合 |
| **5. 依赖无序容器与异步盲等** | 对 `set` 转列表后的顺序做硬编码断言；异步测试用 `await asyncio.sleep(0.05)` 赌协程已执行完 | 对集合结果用 `set` 比较或先 `sorted()`；异步协作统一使用 `asyncio.Event` / `asyncio.Barrier` 精确同步 |

### 实战 1：用可注入时钟 `clock: Callable[[], float]` 把 5 秒测试压缩到 0.1 毫秒

永远不要在测试里写 `time.sleep(5)` 来测试缓存过期或限流器！只需给业务类增加一个默认值为 `time.monotonic` 的可选时钟参数，生产零改动，测试瞬间完成且 100% 确定：

```python
from collections.abc import Callable
import time


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self._now = initial

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


class TTLCache[K, V]:
    def __init__(
        self,
        ttl_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._data: dict[K, tuple[V, float]] = {}

    def set(self, key: K, value: V) -> None:
        self._data[key] = (value, self._clock() + self._ttl)

    def get(self, key: K) -> V | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if self._clock() >= expires_at:
            del self._data[key]
            return None
        return value


# 毫秒级确定性测试：无需任何 time.sleep()，边界精度精确到微秒！
clock = FakeClock(initial=100.0)
cache: TTLCache[str, str] = TTLCache(ttl_seconds=60.0, clock=clock)

cache.set("session", "alice")
clock.advance(59.999)
assert cache.get("session") == "alice"  # 过期前 1ms 仍有效

clock.advance(0.001)
assert cache.get("session") is None     # 恰好到达 60.0s 精确失效
```

### 实战 2：使用操作系统临时空闲端口 `0` 彻底消灭端口冲突

当集成测试需要拉起一个真实本地 Socket 或 HTTP 服务器时，切忌硬编码 `8000`、`8888` 等固定端口；绑定端口 `0` 后再读回实际分配的端口，即使 8 个 `pytest-xdist` 并行进程同时运行也绝对零冲突：

```python
import socket

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
    srv.bind(("127.0.0.1", 0))  # 0 表示交由操作系统内核分配立即可用的临时空闲端口
    srv.listen(1)
    host, ephemeral_port = srv.getsockname()
    assert host == "127.0.0.1"
    assert ephemeral_port > 0
```

### 实战 3：用随机执行顺序与并行执行主动“排雷”

隐藏的测试顺序依赖（Order-Dependent Flaky Tests）在固定字母序运行时可能潜伏半年都不报错，直到某天有人新增或重命名一个测试文件才突然爆炸。推荐在 CI 中启用两件“排雷神器”：

```sh
# 1. 使用 pytest-randomly 每次随机打乱测试模块与用例顺序（失败时控制台会打印 seed，可用 --randomly-seed=<seed> 100% 复现！）
pytest --randomly-seed=last

# 2. 使用 pytest-xdist 多进程并行运行，立刻暴露共享文件、固定端口与全局状态争用
pytest -n auto
```

!!! note "发现顺序敏感故障后的标准定位法"
    如果 `pytest-randomly` 在某次运行中以种子 `123456` 报错，而单跑失败用例却能通过，直接执行 `pytest --randomly-seed=123456` 稳定复现，然后配合二分法（`pytest-bisect` 或对半删减前序测试文件）很快就能揪出究竟是哪一条测试偷偷污染了全局缓存、环境变量或数据库表。

---

## 练习与实战

### 练习 1：揭穿“100% 行覆盖率”的假象并杀死边界变异体

观察下面这段运费计算函数：

```python
def shipping_fee(weight_kg: float, *, is_remote_area: bool) -> int:
    fee = 10
    if weight_kg > 5.0:
        fee += int((weight_kg - 5.0) * 4)
    if is_remote_area:
        surcharge = 15
        fee += surcharge
    return fee
```

1. 如果你只写一条测试 `assert shipping_fee(6.0, is_remote_area=True) == 29`，它的**行覆盖率**是多少？**分支覆盖率**是多少？它漏掉了哪些分支？
2. 假设一个变异测试工具将 `if weight_kg > 5.0:` 改成了 `if weight_kg >= 5.0:`，且改了第二处逻辑导致精确 `weight_kg = 5.0` 或小额超重出现误差。请写出一段完整可运行的测试脚本，同时覆盖全部 4 条真/假分支，并证明它能杀死 `>` 变为 `>=`（在搭配向上取整计费如 `math.ceil(weight_kg - 5.0)` 或固定超重起跳费时）以及 `is_remote_area=False` 的隐藏错误。

??? success "点击查看答案与解析"

    1. **行覆盖率 vs 分支覆盖率剖析**：
       - 单条测试 `shipping_fee(6.0, is_remote_area=True)` 会走入两个 `if` 内部，函数内全部 7 行可执行语句都会被执行，因此**行覆盖率高达 100%**；
       - 但两个 `if` 各自都有一条隐式 `False` 跳转分支（`weight_kg <= 5.0` 与 `is_remote_area == False`），4 个总分支只走了 2 个，**分支覆盖率只有 50%**！如果 `fee` 初始逻辑出错或 `False` 分支存在副作用，这条测试完全无法察觉。

    2. **分支完备 + 杀死变异体的完整验证代码**（以带超重基础附加费的典型业务规则为例，演示 `>` 被篡改为 `>=` 时边界 `5.0` 立刻报警）：

    ```python
    from collections.abc import Callable


    def shipping_fee_v2(weight_kg: float, *, is_remote_area: bool) -> int:
        """基础运费 10 元；严格超过 5.0kg 加收 8 元超重费；偏远地区加收 15 元。"""
        fee = 10
        if weight_kg > 5.0:
            fee += 8
        if is_remote_area:
            fee += 15
        return fee


    def shipping_fee_v2_mutant(weight_kg: float, *, is_remote_area: bool) -> int:
        # 变异体：将 > 错写成 >=
        fee = 10
        if weight_kg >= 5.0:
            fee += 8
        if is_remote_area:
            fee += 15
        return fee


    def run_branch_and_boundary_tests(fn: Callable[..., int]) -> None:
        # 覆盖 (False, False) 且卡死精确上边界 5.0
        assert fn(5.0, is_remote_area=False) == 10
        # 覆盖 (True, False) 且卡死紧邻超重边界 5.01
        assert fn(5.01, is_remote_area=False) == 18
        # 覆盖 (False, True)
        assert fn(3.0, is_remote_area=True) == 25
        # 覆盖 (True, True)
        assert fn(8.0, is_remote_area=True) == 33


    # 原版全部通过
    run_branch_and_boundary_tests(shipping_fee_v2)

    # 变异体在精确边界 5.0 处立即被击杀
    try:
        run_branch_and_boundary_tests(shipping_fee_v2_mutant)
    except AssertionError:
        print("练习 1 验证通过：边界用例成功杀死 > 改为 >= 的变异体")
    else:
        raise AssertionError("变异体未能被杀死")
    ```

### 练习 2：基于性质（Property-Based）验证自定义编码器与规范化函数

假设项目中实现了以下两个工具函数：

- `encode_kv(pairs: dict[str, str]) -> str` / `decode_kv(text: str) -> dict[str, str]`：用转义规则把字符串字典序列化为单行文本并还原；
- `dedup_preserve_order(items: list[int]) -> list[int]`：对整数列表去重并严格保留首次出现的顺序。

请思考并写出测试代码（使用标准库随机生成多组含特殊符号的样本即可直接运行，并附对应的 `Hypothesis` `@given` 思路），验证以下三条不变量：

1. **往返对称性**：哪怕键和值里包含 `=`、`;`、`\` 甚至空字符串，`decode_kv(encode_kv(d)) == d` 始终成立；
2. **幂等性**：`dedup_preserve_order(dedup_preserve_order(xs)) == dedup_preserve_order(xs)`；
3. **集合与长度不变量**：去重后元素集合不变（`set(out) == set(xs)`），且结果中绝无重复元素（`len(out) == len(set(out))`）。

??? success "点击查看答案与解析"

    写序列化函数时，最容易忽略“值里面本身就包含分隔符 `=`、`;` 或转义符 `\`”的情况。借助性质测试的往返对称性检查，这类转义 Bug 会瞬间原形毕露：

    ```python
    import random


    def _escape(s: str) -> str:
        return s.replace("\\", "\\\\").replace("=", "\\=").replace(";", "\\;")


    def encode_kv(pairs: dict[str, str]) -> str:
        if not pairs:
            return ""
        return ";".join(f"{_escape(k)}={_escape(v)}" for k, v in pairs.items())


    def decode_kv(text: str) -> dict[str, str]:
        if text == "":
            return {}
        result: dict[str, str] = {}
        buf: list[str] = []
        key: str | None = None
        escaped = False

        for ch in text:
            if escaped:
                buf.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == "=" and key is None:
                key = "".join(buf)
                buf.clear()
            elif ch == ";":
                if key is None:
                    raise ValueError("缺少键值分隔符 '='")
                result[key] = "".join(buf)
                key = None
                buf.clear()
            else:
                buf.append(ch)

        if escaped or key is None:
            raise ValueError("转义未闭合或格式非法")
        result[key] = "".join(buf)
        return result


    def dedup_preserve_order(items: list[int]) -> list[int]:
        return list(dict.fromkeys(items))


    # --- 1. 使用固定种子构造包含 = ; \ 与空串的高对抗字典，验证往返对称性 ---
    rng = random.Random(2026)
    alphabet = ["a", "b", "=", ";", "\\", " ", "中"]

    def rand_str() -> str:
        return "".join(rng.choices(alphabet, k=rng.randint(0, 8)))

    for _ in range(200):
        sample = {rand_str(): rand_str() for _ in range(rng.randint(0, 6))}
        assert decode_kv(encode_kv(sample)) == sample

    # 显式验证极端空边界
    assert decode_kv(encode_kv({})) == {}
    assert decode_kv(encode_kv({"": ""})) == {"": ""}
    assert decode_kv(encode_kv({"a=b;c\\d": "\\=;"})) == {"a=b;c\\d": "\\=;"}

    # --- 2. 验证去重函数的幂等性与集合守恒性质 ---
    for _ in range(200):
        xs = [rng.randint(-5, 5) for _ in range(rng.randint(0, 20))]
        once = dedup_preserve_order(xs)
        twice = dedup_preserve_order(once)
        assert twice == once                 # 幂等性
        assert set(once) == set(xs)          # 元素集合守恒
        assert len(once) == len(set(once))   # 无重复元素

    print("练习 2 全部性质测试通过")
    ```

    在安装了 `Hypothesis` 的实际项目中，只需把上面手写循环替换为 `@given(st.dictionaries(st.text(), st.text()))` 与 `@given(st.lists(st.integers()))`，框架就会自动叠加边界生成与失败收缩能力。

### 练习 3：将一段高脆弱度（Flaky）限流与采样代码重构为 100% 确定性可测设计

下面是一段充满测试雷区的代码，请先指出其中**会导致测试脆弱或极慢的 3 个设计缺陷**，然后将其重构为支持完全确定性测试的版本并编写验证断言：

```python
import random
import time

_RECENT_HITS: list[float] = []


def allow_and_sample(limit_per_minute: int, sample_rate: float) -> tuple[bool, bool]:
    now = time.time()
    # 清理 60 秒前的记录
    while _RECENT_HITS and now - _RECENT_HITS[0] >= 60.0:
        _RECENT_HITS.pop(0)
    if len(_RECENT_HITS) >= limit_per_minute:
        return False, False
    _RECENT_HITS.append(now)
    should_sample = random.random() < sample_rate
    return True, should_sample
```

??? success "点击查看答案与解析"

    **原代码的 3 大 Flaky 根源**：

    1. **模块级全局可变列表 `_RECENT_HITS`**：所有测试共享同一份全局历史记录，导致测试之间相互污染、结果随执行顺序变化；
    2. **直接调用真实墙上时钟 `time.time()`**：测试“60 秒窗口滑动过期”时被迫调用 `time.sleep(60)` 或做不精确等待，且 `time.time()` 受 NTP 校时影响可能回跳（应优先使用单调时钟 `time.monotonic` 并支持依赖注入）；
    3. **直接调用全局随机源 `random.random()`**：抽样结果不可控，导致测试断言偶尔成功、偶尔失败。

    **重构方案**：将状态封装为独立实例（消除全局共享），并通过构造函数注入可控时钟 `clock` 与可控随机数发生器 `rng`，让所有边界场景在 1 毫秒内 100% 确定性复现：

    ```python
    from collections import deque
    from collections.abc import Callable
    import random
    import time


    class RateLimitedSampler:
        def __init__(
            self,
            limit_per_minute: int,
            sample_rate: float,
            *,
            clock: Callable[[], float] = time.monotonic,
            rng: random.Random | None = None,
        ) -> None:
            self._limit = limit_per_minute
            self._sample_rate = sample_rate
            self._clock = clock
            self._rng = rng if rng is not None else random.Random()
            self._hits: deque[float] = deque()

        def allow_and_sample(self) -> tuple[bool, bool]:
            now = self._clock()
            while self._hits and now - self._hits[0] >= 60.0:
                self._hits.popleft()
            if len(self._hits) >= self._limit:
                return False, False
            self._hits.append(now)
            return True, self._rng.random() < self._sample_rate


    # --- 100% 确定性毫秒级测试 ---
    now_box = [1000.0]
    sampler = RateLimitedSampler(
        limit_per_minute=2,
        sample_rate=0.5,
        clock=lambda: now_box[0],
        rng=random.Random(42),
    )

    # 前两次请求放行，第三次触发限流
    allowed1, sample1 = sampler.allow_and_sample()
    allowed2, sample2 = sampler.allow_and_sample()
    allowed3, sample3 = sampler.allow_and_sample()
    assert (allowed1, allowed2, allowed3) == (True, True, False)
    assert sample3 is False

    # 精确推进 59.99 秒：仍处于 60 秒窗口内，继续拦截
    now_box[0] += 59.99
    assert sampler.allow_and_sample() == (False, False)

    # 再推进 0.01 秒（恰好满 60.0 秒）：旧记录滑出窗口，立刻恢复放行
    now_box[0] += 0.01
    allowed4, _ = sampler.allow_and_sample()
    assert allowed4 is True

    # 用相同种子验证抽样序列 100% 可复现
    expected_rng = random.Random(42)
    assert (sample1, sample2) == (expected_rng.random() < 0.5, expected_rng.random() < 0.5)
    print("练习 3 验证通过：时间、随机源与状态均完全确定")
    ```
