# 测试设计、覆盖率与性质测试

本文介绍 Python 工程中的测试分层、用例设计方法、行与分支覆盖率、变异测试直觉、基于性质的测试（Hypothesis）以及消除脆弱测试的常见做法。标准库示例基于 Python 3.12–3.14，第三方工具示例涉及 `pytest`、`coverage.py`、`pytest-cov`、`hypothesis`、`pytest-randomly` 与 `pytest-xdist`。

## 测试的判别力

测试的价值在于区分正确实现与看似合理的错误实现。判断一条测试是否有效，最直接的检验方式是故意改错被测代码中的一个条件，观察测试是否能稳定失败。

```python
def meets_threshold(n: int) -> bool:
    return n >= 20


def meets_threshold_buggy(n: int) -> bool:
    return n > 20


for inputs in ([0, 19, 21, 100], [19, 20, 21]):
    detected = [n for n in inputs if meets_threshold(n) != meets_threshold_buggy(n)]
    print(inputs, "->", detected)
```

输出：

```text
[0, 19, 21, 100] -> []
[19, 20, 21] -> [20]
```

第一组输入虽然同时覆盖了达标与未达标的情况，却漏掉了唯一能区分 `>=` 与 `>` 的临界值 `20`。第二组输入只用了三个值，就准确暴露了差异。编写测试时，期望值应来自需求规格或独立计算，避免把被测函数的公式照抄进断言。

## 测试分层策略

不同层次的测试在执行速度、故障定位能力和环境逼真度上各有取舍。工程实践中常见两种比例模型：

- **测试金字塔（Test Pyramid，Mike Cohn）**：以大量快速、无外部 I/O 的单元测试为底座，中层安排适量集成测试，顶层保留少量端到端（E2E）测试。适合业务规则密集、核心计算与存储或网络清晰解耦的服务与基础库。
- **测试奖杯（Testing Trophy，Kent C. Dodds）**：将静态检查（Lint 与类型检查）作为低成本底层，主体侧重中等粒度的集成测试（例如直接调用真实路由与测试数据库，避免把内部协作全部替换成 Mock），再辅以覆盖复杂算法的单元测试与少量 E2E 测试。

两种模型的共同原则很明确：越靠近底层，执行越快、定位越直接、受环境波动的影响越小；越靠近顶层，越贴近真实运行链路，但耗时更长、排查成本也更高。

在 Python 项目中，通常先用[静态类型检查](06-static-type-checking.md)拦截接口和类型错误，再按职责组合以下四类测试（具体框架与 Mock 用法见[pytest 与测试隔离](07-pytest-and-mocking.md)）：

| 层次 | 主要发现的问题 | 典型验证方式 |
| :--- | :--- | :--- |
| 单元测试 | 规则公式、状态流转、边界条件写错 | 对纯函数或领域对象传入临界值并验证输出 |
| 集成测试 | 模块协作、SQL 语句、表约束、文件格式不匹配 | 使用内存或临时数据库写入后查询并验证约束 |
| 契约测试 | 服务调用双方对字段名、类型或错误码理解不一致 | 用约定格式的请求与响应样本校验序列化兼容性 |
| 端到端测试 | 完整用户链路在真实装配后无法跑通 | 从入口提交数据到最终查询结果全流程验证 |

分配测试投入应结合错误代价、可重复性与定位成本。数据导入服务需要较高比例的文件和数据库集成测试，而纯计算库的大多数场景放在单元测试即可。

### 拆分纯领域逻辑与持久化集成测试

把计算逻辑与数据库操作分离后，规则变更可以由毫秒级单元测试和性质测试密集验证，持久化层则通过真实数据库验证 SQL 语法、主键与 `CHECK` 约束：

```python
from dataclasses import dataclass
import sqlite3


@dataclass(frozen=True)
class LineItem:
    sku: str
    unit_price_cents: int
    quantity: int


def calculate_order_total(items: list[LineItem], *, coupon_rate: float = 0.0) -> int:
    if not (0.0 <= coupon_rate <= 0.5):
        raise ValueError(f"折扣率必须在 [0.0, 0.5] 范围内，收到: {coupon_rate}")
    subtotal = sum(item.unit_price_cents * item.quantity for item in items)
    return round(subtotal * (1.0 - coupon_rate))


def save_and_fetch_total(conn: sqlite3.Connection, order_id: str, total_cents: int) -> int:
    conn.execute(
        "INSERT INTO orders (order_id, total_cents) VALUES (?, ?)",
        (order_id, total_cents),
    )
    row = conn.execute(
        "SELECT total_cents FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"未找到订单: {order_id}")
    return int(row[0])


# 单元测试：纯内存计算，无外部依赖
def test_calculate_order_total_with_coupon() -> None:
    items = [LineItem("BOOK", 4000, 2)]
    assert calculate_order_total(items, coupon_rate=0.25) == 6000


# 集成测试：验证真实 SQLite 建表约束与 SQL 读写
def test_save_and_fetch_total_sqlite() -> None:
    with sqlite3.connect(":memory:") as conn:
        conn.execute(
            "CREATE TABLE orders ("
            "order_id TEXT PRIMARY KEY, "
            "total_cents INTEGER NOT NULL CHECK(total_cents >= 0))"
        )
        assert save_and_fetch_total(conn, "ORD-100", 6000) == 6000
```

## 用例设计方法

### AAA 与 Given-When-Then 结构

清晰的测试通常采用三段式结构，让读者快速看清前置条件、被测调用和预期结果：

- **Arrange（Given / 准备）**：构造输入数据、依赖对象和隔离环境。
- **Act（When / 执行）**：调用一次被测接口，通常只有 1–2 行。
- **Assert（Then / 断言）**：验证本次调用聚焦的结果或状态变化。

```python
def test_apply_promo_code_reduces_total() -> None:
    # Arrange
    items = [LineItem("KEYBOARD", 10000, 1), LineItem("MOUSE", 5000, 2)]

    # Act
    final_total = calculate_order_total(items, coupon_rate=0.2)

    # Assert
    assert final_total == 16000
    assert len(items) == 2
```

编写测试体时有两条实用的约束：

1. 一条测试只聚焦一个行为。如果把创建、修改、取消和重复取消报错塞进同一个长函数，前面失败后，后面的验证全部不会执行。
2. 测试体内尽量不写 `if / else` 或嵌套 `for` 循环。条件分支会让测试逻辑本身变得难以判断对错，多组输入应使用 `@pytest.mark.parametrize` 展开为独立用例。

### 等价类划分与边界值分析

输入空间无法穷举，通常先把输入划分为行为相同的**等价类**（例如合法区间、下溢非法区间、上溢非法区间），再重点验证每个分区的边界与紧邻点（`min - 1`、`min`、`min + 1`、`max - 1`、`max`、`max + 1`）。大多数差一错误（off-by-one）都发生在 `<` 与 `<=` 混淆或半开区间端点算错的位置。

Python 工程中常见的高频边界输入如下：

| 输入维度 | 建议覆盖的边界与极端样本 | 常见问题 |
| :--- | :--- | :--- |
| 数值与区间 | `0`、`-1`、`1`、闭区间 `[a, b]` 与半开区间 `[a, b)` 紧邻点、`float("nan")`、`float("inf")` | 除零、`>` 与 `>=` 写反、切片漏掉末尾元素 |
| 集合与分页 | 空容器 `""` / `[]` / `{}`、单元素 `[x]`、恰好整除（如 `total=20, page_size=10`）、超出总页数 | `IndexError`、多算一页空白页、`max([])` 抛异常 |
| 日期与时间 | 闰年 `2024-02-29`、世纪平年 `1900-02-28`、世纪闰年 `2000-02-29`、跨年、夏令时跳变 | 简单 `+ 365` 天错位、naive 与 aware `datetime` 混算 |
| 文本与 Unicode | 纯空白 `"   \t\n"`、非断行空格 `\u00a0`、零宽字符、组合 Emoji、`"ß".casefold()`、NUL 字节 `"\x00"` | 按字节截断乱码、大小写折叠漏判、正则回溯超时 |

下面的分页函数演示了如何用一组紧凑的边界输入覆盖 0 条记录、单条记录、恰好整除、尾页不足与页码越界：

```python
def paginate(total_items: int, page: int, page_size: int) -> tuple[int, int, int]:
    """返回 (total_pages, start_offset, end_offset)，切片使用半开区间 [start, end)。"""
    if total_items < 0:
        raise ValueError("total_items 不能为负数")
    if page < 1 or page_size < 1:
        raise ValueError("page 和 page_size 必须 >= 1")

    total_pages = (total_items + page_size - 1) // page_size
    start = min((page - 1) * page_size, total_items)
    end = min(start + page_size, total_items)
    return total_pages, start, end


cases = [
    (0, 1, 10),   # 空数据集
    (1, 1, 10),   # 单条记录
    (20, 2, 10),  # 恰好整除
    (21, 3, 10),  # 尾页仅 1 条
    (20, 5, 10),  # 页码超出总页数，返回空切片区间
]
for args in cases:
    print(f"paginate{args} -> {paginate(*args)}")
```

输出：

```text
paginate(0, 1, 10) -> (0, 0, 0)
paginate(1, 1, 10) -> (1, 0, 1)
paginate(20, 2, 10) -> (2, 10, 20)
paginate(21, 3, 10) -> (3, 20, 21)
paginate(20, 5, 10) -> (2, 20, 20)
```

如果多个校验条件可能同时被违反（例如同时传入 `total_items=-1` 和 `page=0`），还应明确约定并验证先抛出哪一个错误。

### 决策表测试

当规则依赖多个布尔条件时，直接手写用例容易漏掉组合分支，或忽略条件优先级。先用决策表把所有组合折叠为互斥且完备的规则行，再一一对应到 `@pytest.mark.parametrize`：

| 规则 | 已支付 (`is_paid`) | 签收 7 天内 (`within_7d`) | 未拆封 (`unopened`) | VIP (`is_vip`) | 期望结果 |
| :---: | :---: | :---: | :---: | :---: | :--- |
| R1 | 否 | 任意 | 任意 | 任意 | 拒绝：未支付订单不可退货 |
| R2 | 是 | 否 | 任意 | 否 | 拒绝：超过 7 天退货期 |
| R3 | 是 | 否 | 任意 | 是 | 批准：VIP 延保人工审核通道 |
| R4 | 是 | 是 | 是 | 任意 | 批准：自动退款 |
| R5 | 是 | 是 | 否 | 是 | 批准：VIP 拆封折旧退款 |
| R6 | 是 | 是 | 否 | 否 | 拒绝：已拆封商品不支持无理由退货 |

### 状态转换测试

订单、任务调度、支付流水和审批流程都可以建模为有限状态机（FSM）。测试状态机时，除了覆盖正常流转路径，还必须覆盖非法的跨状态跃迁，确认它们会被拒绝并抛出明确异常（例如已发货订单不能直接取消、已取消订单不能再次支付）。

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PAID: pay
    PENDING --> CANCELLED: cancel
    PAID --> SHIPPED: ship
    PAID --> CANCELLED: cancel
    SHIPPED --> DELIVERED: deliver
    DELIVERED --> [*]
    CANCELLED --> [*]
```

```python
from enum import StrEnum
import pytest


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


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (OrderStatus.PENDING, OrderStatus.PAID),
        (OrderStatus.PAID, OrderStatus.SHIPPED),
        (OrderStatus.SHIPPED, OrderStatus.DELIVERED),
    ],
)
def test_valid_transitions(src: OrderStatus, dst: OrderStatus) -> None:
    assert transition(src, dst) is dst


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (OrderStatus.SHIPPED, OrderStatus.CANCELLED),
        (OrderStatus.CANCELLED, OrderStatus.PAID),
        (OrderStatus.DELIVERED, OrderStatus.CANCELLED),
        (OrderStatus.PENDING, OrderStatus.SHIPPED),  # 跳过支付直接发货
    ],
)
def test_invalid_transitions_rejected(src: OrderStatus, dst: OrderStatus) -> None:
    with pytest.raises(InvalidStateTransitionError):
        transition(src, dst)
```

## 覆盖率与断言质量

Python 生态中统计测试覆盖率的标准工具是 `coverage.py`，配合 `pytest-cov` 在运行测试时采集数据：

```sh
pytest --cov --cov-branch --cov-report=term-missing
```

从 Python 3.12 起，`coverage.py` 可以借助 PEP 669 的 `sys.monitoring` 接口降低行覆盖采集开销；在 Python 3.14 中，`sys.monitoring` 进一步提供了 `BRANCH_LEFT` 与 `BRANCH_RIGHT` 事件，使分支覆盖也能够通过低开销监测机制完成，而不再像早期版本那样回退到传统的全局跟踪钩子。

覆盖率指标需要辩证看待：低覆盖率说明存在明确的测试盲区，但高覆盖率甚至 100% 覆盖率并不等价于代码正确。

### 行覆盖率与分支覆盖率

仅统计**行覆盖率（Statement / Line Coverage）**会漏掉没有 `else` 的单分支 `if` 语句。只要某条测试让条件为 `True` 执行过一次，函数内每一行都会被计为已执行，而条件为 `False` 的隐式跳转路径却一次也没有运行。

```python
def format_discount_badge(price_cents: int, *, is_vip: bool) -> str:
    # 缺陷：仅在 is_vip=True 分支给 label 赋值，漏掉 else 初始化
    if is_vip:
        label = "VIP-20%"
        price_cents = round(price_cents * 0.8)
    return f"[{label}] {price_cents / 100:.2f}"


print("VIP:", format_discount_badge(10000, is_vip=True))

try:
    format_discount_badge(10000, is_vip=False)
except UnboundLocalError as exc:
    print("普通用户报错:", type(exc).__name__, exc)
```

输出：

```text
VIP: [VIP-20%] 80.00
普通用户报错: UnboundLocalError cannot access local variable 'label' where it is not associated with a value
```

如果测试套件里只有 `is_vip=True` 这一条用例，行覆盖率会显示 100%，却会在普通用户路径触发 `UnboundLocalError`。开启 `branch = true` 后，`coverage.py` 会将这种只走过真分支、未走过假分支的路径标为半覆盖分支（Partial Branch，例如 `3->6`），同样也能暴露 `a and b` 短路表达式中从未触发的分支。

### 变异测试直觉：覆盖率不等于断言质量

即便行覆盖率和分支覆盖率同时达到 100%，测试依然可能缺少有效断言。因为覆盖率只衡量代码是否执行过，不衡量结果是否被正确检验。

**变异测试（Mutation Testing）**是评估测试判别力的常用方法（Python 工具如 `mutmut`）：人为或自动向源码注入一个微小改动（称为变异体，Mutant，例如将 `>=` 改为 `>`、`and` 改为 `or`、`+` 改为 `-`），再重新运行测试：

- 至少有一条测试失败：变异体被**杀死（Killed）**，说明测试断言对这类错误敏感。
- 全部测试仍然通过：变异体**存活（Survived）**，说明存在边界遗漏或断言过弱。

```python
from collections.abc import Callable


def is_eligible(age: int) -> bool:
    return age >= 18


def is_eligible_mutant(age: int) -> bool:
    # 变异体：将 >= 改为 >
    return age > 18


def weak_suite(fn: Callable[[int], bool]) -> None:
    # 覆盖了 True/False 两个分支，但缺少临界值 18
    assert fn(25) is True
    assert fn(10) is False


def strong_suite(fn: Callable[[int], bool]) -> None:
    assert fn(17) is False
    assert fn(18) is True
    assert fn(25) is True


for name, suite in (("weak_suite", weak_suite), ("strong_suite", strong_suite)):
    suite(is_eligible)
    try:
        suite(is_eligible_mutant)
        status = "变异体存活（未发现错误）"
    except AssertionError:
        status = "变异体被杀死"
    print(f"{name}: {status}")
```

输出：

```text
weak_suite: 变异体存活（未发现错误）
strong_suite: 变异体被杀死
```

### `pyproject.toml` 覆盖率配置

盲目要求 100% 覆盖率容易诱发凑数字的低价值测试。更务实的做法是开启分支覆盖、排除仅用于静态类型检查或不可达哨兵的分支，并为项目设定合理的 CI 下限（如 80%–90%）：

```toml
[tool.coverage.run]
source = ["src"]
branch = true
# 配合 pytest -n auto 并行执行时，防止多个工作进程互相覆盖 .coverage 数据文件
parallel = true
omit = [
    "*/__main__.py",
    "*/migrations/*",
]

[tool.coverage.report]
show_missing = true
skip_covered = true
precision = 1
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

> `# pragma: no cover` 应仅用于无法在单测中合理触发的分支（例如特定平台降级路径或类型收窄哨兵），不要用来在核心业务逻辑上绕过 CI 的 `fail_under` 门禁。

## 基于性质的测试（Property-Based Testing）

基于示例的测试（Example-Based Testing）依赖开发者手工挑选输入样本，容易忽略空字符串、控制字符 `"\x00"`、超长重复序列或复杂 Unicode 组合。

**基于性质的测试（Property-Based Testing，PBT）**则先声明函数在合法输入域内应当满足的通用不变量（Property / Invariant），再由测试框架自动生成大量边界与随机输入来尝试推翻这些性质。Python 生态中最成熟的 PBT 库是 **`Hypothesis`**（需安装 `hypothesis`）。

### 五类常见不变量模式

初次编写性质测试时，可以从以下五种常见不变量入手：

| 不变量模式 | 形式表达 | 典型场景 |
| :--- | :--- | :--- |
| 往返对称性（Round-trip） | `decode(encode(x)) == x` | 序列化/反序列化、压缩/解压、加解密、URL/Base64 编解码 |
| 结构守恒律（Invariants） | 输出有序且 `Counter(out) == Counter(inp)` | 排序、分组聚合、账本转账总额守恒、分片合并 |
| 幂等性（Idempotence） | `f(f(x)) == f(x)` | 字符串规范化、路径归一化、代码格式化、去重 |
| 预言机差分（Oracle） | `fast_impl(x) == naive_ref(x)` | 用直观的暴力实现校验优化后的缓存、二分或向量化实现 |
| 健壮性（No-Crash） | 对任意输入不抛未声明异常 | 解析器、路由匹配器、配置文件加载器 |

下面是用 `Hypothesis` 编写的三组性质测试示例（使用 `@example` 可以把已知回归边界固定下来，确保每次运行都会验证）：

```python
from collections import Counter
from hypothesis import example, given, strategies as st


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


def normalize_tags(tags: list[str]) -> list[str]:
    return sorted({tag.strip().lower() for tag in tags if tag.strip()})


# 性质 1：往返对称性
@given(st.text())
@example("")
def test_rle_roundtrip(text: str) -> None:
    assert rle_decode(rle_encode(text)) == text


# 性质 2：排序有序且元素频次守恒
@given(st.lists(st.integers()))
def test_sort_invariants(nums: list[int]) -> None:
    result = sorted(nums)
    assert len(result) == len(nums)
    assert all(a <= b for a, b in zip(result, result[1:]))
    assert Counter(result) == Counter(nums)


# 性质 3：幂等性
@given(st.lists(st.text(max_size=20)))
def test_normalize_tags_idempotent(tags: list[str]) -> None:
    once = normalize_tags(tags)
    assert normalize_tags(once) == once
```

如果只检查排序后相邻元素非递减，一个总是返回空列表的错误实现也能通过；补充元素计数 `Counter(result) == Counter(nums)` 后，才能排除丢元素或篡改元素值的实现。

### 自动收缩（Shrinking）原理

普通随机模糊测试经常产生几百字符、难以阅读的失败样本。`Hypothesis` 在发现失败后，会自动执行**收缩（Shrinking）**：不断尝试删减元素、缩短字符串、把数值向 `0` 靠近、把生僻字符简化为常见字符，同时验证简化后的样本仍然复现同一个失败，最终输出最小反例（Minimal Counterexample），并记录到本地 `.hypothesis/examples` 数据库中，便于下次运行优先重放。

下面用一段仅依赖标准库的简化演示，展示收缩过程如何从包含多个负数的反例收敛到最核心的空列表：

```python
def buggy_average_positive(nums: list[int]) -> float:
    """缺陷：过滤后为空列表时触发 ZeroDivisionError。"""
    positives = [x for x in nums if x > 0]
    return sum(positives) / len(positives)


def triggers_bug(nums: list[int]) -> bool:
    try:
        buggy_average_positive(nums)
        return False
    except ZeroDivisionError:
        return True


def shrink_list(failing: list[int]) -> list[int]:
    current = list(failing)
    changed = True
    while changed:
        changed = False
        # 1. 尝试删去单个元素，确认仍能复现失败
        for i in range(len(current)):
            candidate = current[:i] + current[i + 1 :]
            if triggers_bug(candidate):
                current = candidate
                changed = True
                break
        if changed:
            continue
        # 2. 尝试将非零元素缩小为 0
        for i, val in enumerate(current):
            if val != 0:
                candidate = current.copy()
                candidate[i] = 0
                if triggers_bug(candidate):
                    current = candidate
                    changed = True
                    break
    return current


raw_counterexample = [-87, -3, 0, -412, -19]
minimal = shrink_list(raw_counterexample)
print("原始反例:", raw_counterexample, "触发失败:", triggers_bug(raw_counterexample))
print("收缩后最小反例:", minimal, "触发失败:", triggers_bug(minimal))
```

输出：

```text
原始反例: [-87, -3, 0, -412, -19] 触发失败: True
收缩后最小反例: [] 触发失败: True
```

## 消除脆弱测试（Flaky Tests）

**脆弱测试（Flaky Test）**指代码未做改动时，测试有时通过、有时失败。只要仓库里存在少量频繁误报的测试，开发者就容易习惯性重跑 CI 直到通过，导致真正的回归缺陷被忽视。

绝大多数脆弱测试源于以下五类非确定性因素：

| 非确定性根源 | 常见症状 | 改进方式 |
| :--- | :--- | :--- |
| 真实墙上时钟与 `time.sleep()` | 用 `time.sleep(1.1)` 等待 TTL 过期；跨午夜日期错配；CI 负载高时偶发超时 | 注入可控时钟 `clock: Callable[[], float] = time.monotonic`（或使用 `time-machine` / `freezegun`） |
| 全局不可控随机源 | 直接断言 `random.choice()` 或 `uuid.uuid4()` 的输出 | 注入独立种子实例 `random.Random(seed)`，或仅断言统计/结构不变量 |
| 公网接口或固定本地端口 | 单测直连外部 API；本地服务写死 `8080`，并行测试时报 `Address already in use` | 单测隔离外部网络；本地临时服务绑定端口 `0` 由内核分配空闲端口 |
| 共享全局可变状态 | 模块级 `@lru_cache`、全局字典或类属性未清理，单跑通过、换顺序或全量跑失败 | 避免模块级可变状态；必要时用 Fixture 在每条测试后 `.cache_clear()`，并用 `pytest-randomly` 检查 |
| 无序容器与异步盲等 | 对 `set` 转列表后的顺序做硬编码断言；用 `await asyncio.sleep(0.05)` 等待协程 | 集合结果用 `set` 比较或先 `sorted()`；异步协作改用 `asyncio.Event` 或 `asyncio.Barrier` |

### 注入可控时钟替代 `time.sleep()`

给带超时逻辑的类提供一个默认值为 `time.monotonic` 的可选时钟参数，生产调用零改动，测试则可以精确推进时间，无需真实等待：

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


clock = FakeClock(initial=100.0)
cache: TTLCache[str, str] = TTLCache(ttl_seconds=60.0, clock=clock)
cache.set("session", "alice")

clock.advance(59.999)
print("59.999s:", cache.get("session"))

clock.advance(0.001)
print("60.000s:", cache.get("session"))
```

输出：

```text
59.999s: alice
60.000s: None
```

### 绑定空闲端口 `0` 避免并行端口冲突

本地集成测试需要拉起 Socket 或 HTTP 服务时，不要写死 `8000` 或 `8888`。将端口设为 `0`，由操作系统分配当前空闲端口，再通过 `getsockname()` 读回，即可安全支持多进程并行测试：

```python
import socket

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    host, port = srv.getsockname()
    print(f"临时监听地址: {host}:{port}")
```

### 用随机顺序与并行运行提前暴露隐性耦合

顺序敏感的测试在按文件名固定排序运行时可能长期不报错，直到新增或重命名文件后才突然失败。建议在 CI 中结合使用 `pytest-randomly` 与 `pytest-xdist`：

```sh
# 1. 随机打乱测试顺序；若某次失败，可用日志中打印的种子精确复现
pytest --randomly-seed=last

# 2. 多进程并行执行，及早暴露共享临时文件、固定端口与全局状态冲突
pytest -n auto
```

如果某次运行在固定种子（例如 `123456`）下稳定失败，而单独运行失败用例又能通过，可以用 `pytest --randomly-seed=123456` 复现，再对前序测试文件做二分缩减，很快就能定位污染全局状态的具体用例。每次修复偶发失败后，应将缩小后的最小复现样例固化为回归测试。

## 习题

??? question "习题 1：识别 100% 行覆盖率假象并杀死边界变异体"

    观察下面的运费计算函数：

    ```python
    def shipping_fee(weight_kg: float, *, is_remote_area: bool) -> int:
        fee = 10
        if weight_kg > 5.0:
            fee += 8
        if is_remote_area:
            fee += 15
        return fee
    ```

    1. 如果只写一条测试 `assert shipping_fee(6.0, is_remote_area=True) == 33`，它的行覆盖率和分支覆盖率分别是多少？遗漏了哪些分支？
    2. 如果变异体把 `weight_kg > 5.0` 改为 `weight_kg >= 5.0`，请写出能覆盖全部 4 条分支并杀死该变异体的测试函数。

    ??? note "参考解答"

        1. **覆盖率分析**：
           - 单条测试 `shipping_fee(6.0, is_remote_area=True)` 会进入两个 `if` 内部，函数内全部 7 行可执行语句都会运行，**行覆盖率为 100%**。
           - 两个 `if` 各有真、假两条跳转分支，共 4 条分支，该用例只走了 2 条真分支，漏掉了 `weight_kg <= 5.0` 与 `is_remote_area is False` 两条隐式假分支，**分支覆盖率为 50%**。

        2. **分支完备且可杀死边界变异体的测试代码**：

        ```python
        from collections.abc import Callable


        def shipping_fee(weight_kg: float, *, is_remote_area: bool) -> int:
            fee = 10
            if weight_kg > 5.0:
                fee += 8
            if is_remote_area:
                fee += 15
            return fee


        def shipping_fee_mutant(weight_kg: float, *, is_remote_area: bool) -> int:
            fee = 10
            if weight_kg >= 5.0:  # 变异体：> 改为 >=
                fee += 8
            if is_remote_area:
                fee += 15
            return fee


        def verify_shipping_fee(fn: Callable[..., int]) -> None:
            # 覆盖 (False, False)，并用临界点 5.0 捕获 > 与 >= 的差异
            assert fn(5.0, is_remote_area=False) == 10
            # 覆盖 (True, False)，紧邻超重边界 5.01
            assert fn(5.01, is_remote_area=False) == 18
            # 覆盖 (False, True)
            assert fn(3.0, is_remote_area=True) == 25
            # 覆盖 (True, True)
            assert fn(8.0, is_remote_area=True) == 33


        verify_shipping_fee(shipping_fee)
        try:
            verify_shipping_fee(shipping_fee_mutant)
        except AssertionError:
            print("边界用例 5.0 成功杀死变异体")
        ```

??? question "习题 2：为带转义的键值编解码器与保序去重函数编写性质测试"

    假设需要测试以下两组工具函数：

    - `encode_kv(pairs: dict[str, str]) -> str` / `decode_kv(text: str) -> dict[str, str]`：用 `=` 分隔键值、用 `;` 分隔条目、用 `\` 转义特殊字符。
    - `dedup_preserve_order(items: list[int]) -> list[int]`：对整数列表去重并保留首次出现的顺序。

    请实现上述函数，并编写性质测试验证：

    1. 往返对称性：即使键值包含 `=`、`;`、`\` 或空字符串，`decode_kv(encode_kv(d)) == d` 始终成立；
    2. 幂等性：`dedup_preserve_order(dedup_preserve_order(xs)) == dedup_preserve_order(xs)`；
    3. 集合与无重复不变量：`set(out) == set(xs)` 且 `len(out) == len(set(out))`。

    ??? note "参考解答"

        序列化函数最容易出错的位置是值内本身包含分隔符或转义符。下面用固定种子构造含特殊符号的随机样本验证三条性质（使用 `Hypothesis` 时，可将循环替换为 `@given(st.dictionaries(st.text(), st.text()))` 与 `@given(st.lists(st.integers()))`）：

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


        rng = random.Random(2026)
        alphabet = ["a", "b", "=", ";", "\\", " ", "中"]

        def rand_str() -> str:
            return "".join(rng.choices(alphabet, k=rng.randint(0, 8)))

        for _ in range(200):
            sample = {rand_str(): rand_str() for _ in range(rng.randint(0, 6))}
            assert decode_kv(encode_kv(sample)) == sample

        for edge in ({}, {"": ""}, {"a=b;c\\d": "\\=;"}):
            assert decode_kv(encode_kv(edge)) == edge

        for _ in range(200):
            xs = [rng.randint(-5, 5) for _ in range(rng.randint(0, 20))]
            once = dedup_preserve_order(xs)
            assert dedup_preserve_order(once) == once
            assert set(once) == set(xs)
            assert len(once) == len(set(once))

        print("性质验证全部通过")
        ```

??? question "习题 3：将脆弱的限流采样函数重构为确定性可测设计"

    指出下面代码中导致测试脆弱或缓慢的三个设计缺陷，并将其重构为支持确定性测试的实现：

    ```python
    import random
    import time

    _RECENT_HITS: list[float] = []


    def allow_and_sample(limit_per_minute: int, sample_rate: float) -> tuple[bool, bool]:
        now = time.time()
        while _RECENT_HITS and now - _RECENT_HITS[0] >= 60.0:
            _RECENT_HITS.pop(0)
        if len(_RECENT_HITS) >= limit_per_minute:
            return False, False
        _RECENT_HITS.append(now)
        return True, random.random() < sample_rate
    ```

    ??? note "参考解答"

        **三个设计缺陷**：

        1. **模块级全局可变状态 `_RECENT_HITS`**：多条测试共享同一历史列表，执行顺序不同就会互相污染。
        2. **直接依赖系统墙钟 `time.time()`**：测试 60 秒窗口滑动时难以避免等待，且墙钟可能因校时回跳；应改为默认使用 `time.monotonic` 并支持依赖注入。
        3. **直接依赖全局随机源 `random.random()`**：抽样结果不可重复，导致断言偶发失败。

        **重构与确定性测试**：将状态封装进类实例（同时用 `deque.popleft()` 将队头移除从 `O(n)` 降为 `O(1)`），并注入 `clock` 与 `rng`：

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


        now = 1000.0
        sampler = RateLimitedSampler(
            limit_per_minute=2,
            sample_rate=0.5,
            clock=lambda: now,
            rng=random.Random(42),
        )

        r1, s1 = sampler.allow_and_sample()
        r2, s2 = sampler.allow_and_sample()
        r3, s3 = sampler.allow_and_sample()
        assert (r1, r2, r3) == (True, True, False) and s3 is False

        now += 59.99
        assert sampler.allow_and_sample() == (False, False)

        now += 0.01  # 恰好满 60.0 秒，旧记录移出窗口
        r4, _ = sampler.allow_and_sample()
        assert r4 is True

        expected_rng = random.Random(42)
        assert (s1, s2) == (expected_rng.random() < 0.5, expected_rng.random() < 0.5)
        print("确定性限流采样测试通过")
        ```

## 参考资料

- [pytest Documentation](https://docs.pytest.org/)
- [coverage.py — Branch coverage measurement](https://coverage.readthedocs.io/en/latest/branch.html)
- [Hypothesis Documentation](https://hypothesis.readthedocs.io/)
- [PEP 669 – Low Impact Monitoring for CPython](https://peps.python.org/pep-0669/)
