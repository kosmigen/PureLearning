# Pydantic v2 数据校验与序列化

在 Python Web 开发、配置加载以及大模型结构化输出（LLM Structured Outputs）中，系统边界每天都在吞吐来自公网客户端、第三方 Webhook、消息队列和环境变量的“脏数据”。如果任由原始 `dict` 在业务代码里裸奔，等到深层函数抛出 `KeyError` 或 `TypeError` 时，排查成本会成倍放大。

**Pydantic v2** 是现代 Python 生态的事实标准数据契约引擎：你只需用标准 Python 类型注解声明数据结构，它就能在系统入口处完成**高速运行时校验、精准错误定位、零样板序列化以及标准 JSON Schema 生成**。

---

## Pydantic v2 架构飞跃：Rust 核心与声明式契约思维

Pydantic v1 曾因纯 Python 递归校验逻辑在高频接口下存在性能瓶颈，而 **Pydantic v2** 做了一次彻底的架构重写——将底层校验器与 JSON 序列化引擎抽离为独立的 Rust 扩展库 **`pydantic-core`**。

```mermaid
flowchart LR
    PY["Python 类定义 + 类型注解<br/>(BaseModel / TypeAdapter)"]
    CS["CoreSchema 编译产物<br/>(模型定义时一次性生成)"]
    RUST["pydantic-core (Rust 引擎)<br/>直接解析 JSON 字节流 -> 校验 -> 构造对象 / 输出 JSON"]
    JS["JSON Schema 2020-12<br/>(驱动 FastAPI OpenAPI / LLM 约束)"]

    PY --> CS
    CS --> RUST
    CS --> JS
```

这一架构带来三项直接的工程红利：

1. **数量级性能提升**：常规嵌套模型校验与序列化速度相比 v1 提升 **5x–50x**；尤其是 `model_validate_json()` 与 `model_dump_json()` 直接在 Rust 层完成 JSON 字节流与对象间的转换，省去了中间生成 Python `dict` 的额外内存分配开销。
2. **单一事实来源（Single Source of Truth）**：一份类型声明同时充当静态类型检查（`mypy` / `pyright`）、运行时契约校验、API 文档（OpenAPI）与结构化提示词 Schema，彻底消除“文档写一套、代码验一套”的漂移。
3. **语义更清晰的 v2 现代 API**：彻底清理了 v1 遗留的命名冲突，统一以 `model_` 前缀命名模型方法，以免与业务字段名（如 `schema`、`dict`、`json`）撞车。

| 能力 | 已废弃的 Pydantic v1 写法 | Pydantic v2 现代写法 |
| :--- | :--- | :--- |
| 从字典构造并校验 | `User.parse_obj(data)` | `User.model_validate(data)` |
| 从 JSON 字符串直接校验 | `User.parse_raw(raw_json)` | `User.model_validate_json(raw_json)` |
| 导出为 Python 字典 | `user.dict()` | `user.model_dump()` |
| 直接序列化为 JSON 字符串 | `user.json()` | `user.model_dump_json()` |
| 模型配置 | 内部类 `class Config:` | 类属性 `model_config = ConfigDict(...)` |
| 自定义字段/模型校验 | `@validator` / `@root_validator` | `@field_validator` / `@model_validator` |
| 生成 JSON Schema | `User.schema()` | `User.model_json_schema()` |

---

## 模型分层：为什么绝不能把数据库 ORM 模型直接暴露给 API？

新手写接口时最诱人的捷径，就是把一张 `User` 数据库表模型同时拿来做“注册入参”、“更新入参”和“查询出参”。这在真实生产中会直接埋下两类高危安全漏洞：

1. **批量赋值越权（Mass Assignment）**：如果 `User` 表上有 `role: str = "member"` 或 `is_admin: bool = False`，而更新接口直接把前端 JSON 绑定到同一个模型上，攻击者只需在修改昵称的请求里顺手多传一个 `"role": "admin"`，就完成了提权。
2. **敏感字段意外泄露（Excessive Data Exposure）**：数据库表里往往包含 `password_hash`、`mfa_secret`、`internal_risk_score` 等内部字段。只要有一次忘记手动剔除，就会把哈希密码或风控分直接序列化到公网 JSON 里。

**生产铁律：按“读写边界”拆分独立模型**——请求创建模型（`Create`）、局部更新模型（`Update`）、对外响应模型（`Public` / `Response`）与内部持久化/领域模型严格隔离：

```python
from datetime import datetime, timezone
from pydantic import BaseModel, ConfigDict, Field


class UserBase(BaseModel):
    """请求与响应共享的公共安全字段。"""

    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    display_name: str = Field(min_length=1, max_length=64)


class UserCreate(UserBase):
    """注册入参：仅允许提交明文密码，禁止传入 id、role 或 is_active！"""

    model_config = ConfigDict(extra="forbid")  # 遇到未声明的多余字段（如 role）直接拒绝 422
    password: str = Field(min_length=12, max_length=128)


class UserUpdate(BaseModel):
    """PATCH 局部更新入参：所有可改字段均为可选。"""

    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    bio: str | None = Field(default=None, max_length=200)


class UserInDB(UserBase):
    """内部持久化/领域模型（例如来自 SQLAlchemy ORM 对象）：绝不直接返回公网。"""

    model_config = ConfigDict(from_attributes=True)
    id: int
    role: str = "member"
    password_hash: str
    bio: str | None = None
    created_at: datetime


class UserPublic(UserBase):
    """对外安全响应模型：自动裁剪掉 password_hash 等内部敏感字段。"""

    model_config = ConfigDict(from_attributes=True)
    id: int
    bio: str | None = None
    created_at: datetime


# 模拟内部完整记录 -> 安全投影为对外响应
db_user = UserInDB(
    id=42,
    username="alice_dev",
    display_name="Alice",
    role="admin",
    password_hash="$argon2id$v=19$m=65536$...",
    created_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
)
public_view = UserPublic.model_validate(db_user)
dumped = public_view.model_dump()
assert "password_hash" not in dumped and "role" not in dumped
assert dumped["username"] == "alice_dev"
print("对外安全响应:", public_view.model_dump_json())
```

---

## 字段约束、严格模式与“缺失 vs `null`”辨析

### `Field`、`Annotated` 可复用类型与 `ConfigDict`

在大型 API 中，像“正整数金额（单位：分）”、“非空去空白字符串”、“商品 SKU 编码”这样的业务类型会在几十个接口中反复出现。利用 Python 标准库的 `typing.Annotated` 将 `Field(...)` 封装为**可复用语义类型别名**，比到处复制粘贴约束条件干净得多：

```python
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, ValidationError

# 定义可跨模型复用的强约束语义类型
CentAmount = Annotated[int, Field(gt=0, le=100_000_000, description="交易金额（单位：分）")]
SkuCode = Annotated[str, Field(pattern=r"^[A-Z]{2,6}-\d{4}$", examples=["BOOK-3014"])]


class OrderItem(BaseModel):
    model_config = ConfigDict(
        extra="forbid",            # 拒绝未知字段，尽早暴露拼写错误与越权探测
        frozen=True,               # 构造后不可变（值对象语义，可作为字典键或放入 set）
        str_strip_whitespace=True, # 自动去除字符串首尾空白
    )

    sku: SkuCode
    quantity: Annotated[int, Field(ge=1, le=99)]
    unit_price_cents: CentAmount


item = OrderItem(sku="  BOOK-3014  ", quantity=2, unit_price_cents=8900)
assert item.sku == "BOOK-3014"

try:
    item.quantity = 5  # type: ignore[misc]
except ValidationError as err:
    print("frozen 保护触发:", err.errors()[0]["type"])
```

### 严格模式（`strict=True`）vs 默认宽松转换（Lax / Coercion）

Pydantic 默认运行在 **Lax（宽松转换）模式**：它会尽力把相容输入转换为目标类型，例如把字符串 `"42"` 转为 `int(42)`、把 `"true"` 转为 `bool(True)`。这在处理 HTTP 查询参数（本质上全是字符串）和环境变量时非常顺手，但在处理 JSON 请求体时却可能掩盖调用方类型错误——例如把 `"123"` 静默转成整数 `123`，甚至把 `1` 转成 `True`。

在核心交易、配置校验或强契约 JSON API 中，可以通过 `ConfigDict(strict=True)` 或局部 `StrictInt` / `Field(strict=True)` 开启**严格模式**：

| 输入值 | 目标字段类型 | 默认 Lax 模式结果 | 严格模式（`strict=True`）结果 |
| :--- | :--- | :--- | :--- |
| `"42"` | `int` | 转为 `42` | 报错 `int_type` |
| `42.0` | `int` | 转为 `42`（无小数部分时允许） | 报错 `int_type` |
| `1` / `"yes"` | `bool` | 转为 `True` | 报错 `bool_type` |
| `"2026-05-01T10:00:00Z"`（来自 `model_validate` 字典） | `datetime` | 转为 `datetime` 对象 | 报错 `datetime_type` |
| `"2026-05-01T10:00:00Z"`（来自 `model_validate_json` JSON） | `datetime` | 转为 `datetime` 对象 | **允许！**（JSON 原生无 datetime 类型，Pydantic 专门为 JSON 解析做了严格且合理的日期格式放行） |

```python
from pydantic import BaseModel, ConfigDict, ValidationError


class LaxTransfer(BaseModel):
    amount_cents: int
    confirmed: bool


class StrictTransfer(BaseModel):
    model_config = ConfigDict(strict=True)
    amount_cents: int
    confirmed: bool


# Lax 模式会静默把字符串和整数转成 int / bool
lax = LaxTransfer.model_validate({"amount_cents": "5000", "confirmed": "true"})
assert lax.amount_cents == 5000 and lax.confirmed is True

# Strict 模式拒绝任何隐式类型转换
try:
    StrictTransfer.model_validate({"amount_cents": "5000", "confirmed": True})
except ValidationError as err:
    assert err.errors()[0]["type"] == "int_type"
    print("严格模式拦截类型漂移:", err.errors()[0]["msg"])
```

### PATCH 局部更新核心难题：区分“字段未传”与“显式传入 `null`”

实现 `PATCH /v1/users/42` 时，下面两个 JSON 的业务语义截然不同：

- `{"display_name": "Bob"}`：用户**只想改昵称**，`bio` 字段没有传——应当**保持数据库原有的 `bio` 不变**。
- `{"display_name": "Bob", "bio": null}`：用户明确把 `bio` 设成了 `null`——应当**清空数据库里的 `bio` 字段**！

如果你直接判断 `if payload.bio is not None:`，就完全无法支持“把个人简介清空”的操作！Pydantic v2 为每个实例维护了 **`model_fields_set`** 集合（精准记录本次输入中显式出现的字段名），配合 `model_dump(exclude_unset=True)` 即可一举攻克这个经典难题：

```python
from pydantic import BaseModel


class ProfilePatch(BaseModel):
    display_name: str | None = None
    bio: str | None = None


# 场景 A：只改昵称，未传 bio
patch_a = ProfilePatch.model_validate({"display_name": "Bob"})
assert patch_a.model_fields_set == {"display_name"}
assert patch_a.model_dump(exclude_unset=True) == {"display_name": "Bob"}

# 场景 B：显式传 bio=None，意图清空简介
patch_b = ProfilePatch.model_validate({"display_name": "Bob", "bio": None})
assert patch_b.model_fields_set == {"display_name", "bio"}
assert patch_b.model_dump(exclude_unset=True) == {"display_name": "Bob", "bio": None}

# 模拟应用到现有数据库记录
db_record: dict[str, str | None] = {"display_name": "Alice", "bio": "Python Engineer"}
db_record.update(patch_a.model_dump(exclude_unset=True))
assert db_record == {"display_name": "Bob", "bio": "Python Engineer"}  # bio 原封不动

db_record.update(patch_b.model_dump(exclude_unset=True))
assert db_record == {"display_name": "Bob", "bio": None}  # bio 被显式清空
print("PATCH 局部更新区分缺失与 null 验证通过:", db_record)
```

---

## 自定义校验器、`TypeAdapter` 与判别联合

### `@field_validator` 三种模式与 `@model_validator` 跨字段不变量

当内置 `Field` 约束不足以表达业务规则时，Pydantic v2 提供两层声明式校验钩子：

1. **单字段校验 `@field_validator("field_name", mode=...)`**：
   - `mode="before"`：在 Pydantic 内置类型解析**之前**运行，接手原始未清洗输入（例如把逗号分隔字符串 `"a, b"` 拆成 `["a", "b"]`，再交给 Pydantic 按 `list[str]` 继续校验）。
   - `mode="after"`（默认且最推荐）：在 Pydantic 内置类型转换和基础约束通过**之后**运行，此时收到的参数已经保证是强类型的 Python 对象，代码更安全简洁。
   - `mode="wrap"`：洋葱包裹模式，可同时控制内层校验前后的逻辑与异常改写。
2. **跨字段模型级校验 `@model_validator(mode="after")`**：用于表达多字段之间的**业务不变量（Invariant）**，例如“结束时间必须晚于开始时间”、“开启分期付款时必须指定期数”。

```python
from datetime import datetime
from typing import Self
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class PromotionWindow(BaseModel):
    title: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    start_at: datetime
    end_at: datetime

    @field_validator("tags", mode="before")
    @classmethod
    def split_csv_tags(cls, value: object) -> object:
        # 兼容前端/配置传入逗号分隔字符串，转为列表后继续走 list[str] 校验
        if isinstance(value, str):
            return [part.strip().lower() for part in value.split(",") if part.strip()]
        return value

    @field_validator("tags", mode="after")
    @classmethod
    def deduplicate_tags(cls, value: list[str]) -> list[str]:
        # 此时 value 已保证是 list[str]
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def verify_time_order(self) -> Self:
        if self.end_at <= self.start_at:
            raise ValueError("end_at 必须严格晚于 start_at")
        return self


promo = PromotionWindow.model_validate(
    {
        "title": "春季促销",
        "tags": "Python, API, python",
        "start_at": "2026-05-01T00:00:00Z",
        "end_at": "2026-05-07T23:59:59Z",
    }
)
assert promo.tags == ["python", "api"]

try:
    PromotionWindow.model_validate(
        {
            "title": "非法时间窗",
            "start_at": "2026-05-10T00:00:00Z",
            "end_at": "2026-05-09T00:00:00Z",
        }
    )
except ValidationError as err:
    print("跨字段不变量拦截:", err.errors()[0]["msg"])
```

### `TypeAdapter` 与判别联合（Discriminated Union）

并不是所有数据都需要强行套一层 `BaseModel` 外壳——比如外部接口直接返回顶层 JSON 数组 `[{"sku": ...}, ...]`、配置映射 `dict[str, float]`，或者 Webhook 推送的多态事件流。

**`TypeAdapter`** 可以将任意 Python 类型（包括 `list[T]`、`dict[K, V]`、`TypedDict`、`dataclass` 与联合类型）编译为复用式的 Rust 校验与序列化器。更进一步，对于多态联合类型，务必使用 **`Field(discriminator="kind")`**（判别联合）：

- **普通 `Union[EventA, EventB, EventC]`**：Pydantic 不得不逐个分支尝试解析，既慢又会在报错时吐出所有分支的一大堆噪音错误。
- **判别联合 `Annotated[EventA | EventB, Field(discriminator="kind")]`**：Rust 核心直接读取 `kind` 字段做 `O(1)` 哈希分派，只校验命中的那一个分支，性能极高且错误消息一针见血！

```python
from typing import Annotated, Literal
from pydantic import BaseModel, Field, TypeAdapter, ValidationError


class OrderPaidEvent(BaseModel):
    kind: Literal["order.paid"]
    order_id: str
    amount_cents: int = Field(gt=0)


class OrderRefundedEvent(BaseModel):
    kind: Literal["order.refunded"]
    order_id: str
    reason: str = Field(min_length=1)


# 判别联合：O(1) 按 kind 分派到具体事件模型
WebhookEvent = Annotated[
    OrderPaidEvent | OrderRefundedEvent,
    Field(discriminator="kind"),
]

# 在模块级创建一次 TypeAdapter 并全局复用（避免在请求热路径反复编译 CoreSchema！）
event_batch_adapter: TypeAdapter[list[WebhookEvent]] = TypeAdapter(list[WebhookEvent])

raw_json = """
[
  {"kind": "order.paid", "order_id": "ord_1", "amount_cents": 4900},
  {"kind": "order.refunded", "order_id": "ord_2", "reason": "user_cancelled"}
]
"""
events = event_batch_adapter.validate_json(raw_json)
assert isinstance(events[0], OrderPaidEvent)
assert isinstance(events[1], OrderRefundedEvent)

try:
    event_batch_adapter.validate_python([{"kind": "order.paid", "order_id": "ord_3", "amount_cents": -10}])
except ValidationError as err:
    # 精准定位到第 0 项的 amount_cents，绝不混入 OrderRefundedEvent 的无关报错！
    assert len(err.errors()) == 1
    assert err.errors()[0]["loc"] == (0, "order.paid", "amount_cents")
    print("判别联合精准报错位置:", err.errors()[0]["loc"], err.errors()[0]["msg"])
```

!!! tip "性能要点：复用 `TypeAdapter` 实例"
    创建 `TypeAdapter(SomeType)` 时会分析类型注解并编译 Rust `CoreSchema`，有一定初始化开销。**务必将其定义为模块级常量或在类初始化时创建一次并复用**，不要放在高频循环或路由函数内部每次请求都重新 `TypeAdapter(...)`。

---

## 错误结构、高性能序列化与 JSON Schema

### 解析 `ValidationError.errors()`

当校验失败时，`ValidationError.errors(include_url=False)` 返回结构化的字典列表，每条错误精准包含：

- **`loc`**：字段路径元组，如 `("items", 1, "quantity")` 表示 `items[1].quantity`；
- **`type`**：稳定的机器可读错误码，如 `"greater_than"`、`"missing"`、`"string_pattern_mismatch"`；
- **`msg`**：可读错误说明；
- **`input`**：触发错误的原始输入值（注意：记录日志或返回公网前，若涉及密码等敏感字段，应避免原样回显 `input`，可传 `include_input=False`）。

### 高性能序列化、`by_alias` 与 `@computed_field`

Python 内部遵循 `snake_case` 命名，而不少前端或第三方规范偏好 `camelCase` JSON 键名。通过 `alias_generator=to_camel` 与 `populate_by_name=True` 可以优雅双向适配；需要输出派生计算字段（例如商品行小计 `subtotal_cents`）时，使用 `@computed_field` 即可让其在 `model_dump()`、`model_dump_json()` 和 `model_json_schema()` 中原生可见：

```python
from pydantic import BaseModel, ConfigDict, Field, computed_field
from pydantic.alias_generators import to_camel


class CartLine(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,  # 允许同时接受 snake_case 和 camelCase 输入
    )

    product_sku: str
    unit_price_cents: int = Field(gt=0)
    quantity: int = Field(ge=1)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def subtotal_cents(self) -> int:
        return self.unit_price_cents * self.quantity


line = CartLine.model_validate({"productSku": "KB-0001", "unitPriceCents": 19900, "quantity": 2})
assert line.subtotal_cents == 39800

# by_alias=True 直接走 Rust 序列化为 camelCase JSON
json_out = line.model_dump_json(by_alias=True)
assert '"productSku":"KB-0001"' in json_out
assert '"subtotalCents":39800' in json_out
print("Rust 高性能序列化输出:", json_out)
```

### 一键生成 JSON Schema（驱动 OpenAPI 与 LLM 结构化输出）

任意 `BaseModel` 调用 `model_json_schema()`（或 `TypeAdapter.json_schema()`）即可导出标准 **JSON Schema Draft 2020-12** 字典。这一能力有两大核心应用场景：

1. **FastAPI 自动文档**：FastAPI 读取路由入参和 `response_model` 的 JSON Schema，直接拼装成交互式 OpenAPI 3.1 文档与 TypeScript / Go 客户端 SDK 生成源。
2. **大模型结构化输出（Structured Outputs / Tool Calling）**：把 `ExtractionResult.model_json_schema()` 传给 LLM API 的 `response_format` 或工具定义，让模型按强约束输出 JSON，再用 `ExtractionResult.model_validate_json(...)` 验收入库。

```python
import json
from pydantic import BaseModel, Field


class InvoiceExtract(BaseModel):
    """供 LLM Structured Outputs 使用的发票信息抽取契约。"""

    invoice_no: str = Field(description="发票编号")
    total_cents: int = Field(gt=0, description="含税总金额（单位：分）")
    currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")


schema = InvoiceExtract.model_json_schema()
assert schema["type"] == "object"
assert set(schema["required"]) == {"invoice_no", "total_cents"}
print("生成的 JSON Schema 摘要:", json.dumps(schema["properties"], ensure_ascii=False))
```

---

## 练习与实战

### 练习 1：实现支持“缺失 vs `null`”的安全用户资料 PATCH 合并函数

请定义一个 Pydantic v2 模型 `AccountPatch`，仅允许修改 `nickname`（非空字符串，长度 1–30）、`email`（匹配基础邮箱格式，允许设为 `None` 表示解绑）和 `bio`（长度 ≤ 160，允许设为 `None`），并禁止任何未声明字段（防止攻击者注入 `is_superuser`）。再编写函数 `apply_patch(current: dict[str, object], raw_payload: dict[str, object]) -> dict[str, object]`，验证：

1. 只传 `{"nickname": "Neo"}` 时，`email` 与 `bio` 保持原值；
2. 传 `{"bio": None}` 时，`bio` 被显式清空为 `None`；
3. 传 `{"nickname": None}` 时，因 `nickname` 不允许清空（不可为 `None`）而抛出 `ValidationError`；
4. 传 `{"is_superuser": True}` 时被 `extra="forbid"` 拦截。

??? success "点击查看答案与解析"
    **核心思路**：关键技巧在于 `nickname` 如果既想在 PATCH 中“可选不传”，又想“一旦传了就绝不能是 `None`”，只需声明 `nickname: str = Field(default="", ...)` 或者在 `@field_validator` / `model_fields_set` 中拒绝显式 `None`；更清晰的做法是让 `nickname: str | None = None` 搭配验证器禁止将其显式置为 `None`，并利用 `model_dump(exclude_unset=True)` 仅提取调用方真正传入的键。

    ```python
    from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


    class AccountPatch(BaseModel):
        model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

        nickname: str | None = Field(default=None, min_length=1, max_length=30)
        email: str | None = Field(default=None, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
        bio: str | None = Field(default=None, max_length=160)

        @field_validator("nickname")
        @classmethod
        def nickname_cannot_be_null(cls, value: str | None) -> str:
            if value is None:
                raise ValueError("nickname 不允许设为 null")
            return value


    def apply_patch(current: dict[str, object], raw_payload: dict[str, object]) -> dict[str, object]:
        patch = AccountPatch.model_validate(raw_payload)
        updated = dict(current)
        updated.update(patch.model_dump(exclude_unset=True))
        return updated


    user = {"id": 7, "nickname": "Alice", "email": "alice@example.com", "bio": "Backend Dev"}

    # 1. 仅改 nickname，保留 email 和 bio
    u1 = apply_patch(user, {"nickname": "  Neo  "})
    assert u1 == {"id": 7, "nickname": "Neo", "email": "alice@example.com", "bio": "Backend Dev"}

    # 2. 显式清空 bio
    u2 = apply_patch(u1, {"bio": None})
    assert u2["bio"] is None and u2["email"] == "alice@example.com"

    # 3. 试图将必填语义的 nickname 清空为 null -> 拦截
    try:
        apply_patch(u2, {"nickname": None})
    except ValidationError:
        pass
    else:
        raise AssertionError("应拒绝将 nickname 设为 None")

    # 4. 试图批量赋值越权注入 is_superuser -> 拦截
    try:
        apply_patch(u2, {"is_superuser": True})
    except ValidationError as err:
        assert err.errors()[0]["type"] == "extra_forbidden"
    else:
        raise AssertionError("应拦截未声明的 extra 字段")

    print("PATCH 模型边界测试全部通过:", u2)
    ```

### 练习 2：使用 `TypeAdapter` 与判别联合解析多态支付回调事件

某支付网关通过同一个 Webhook 端点推送三种 JSON 事件：

- `kind="charge.succeeded"`：含 `charge_id: str`、`amount_cents: int`（> 0）；
- `kind="charge.failed"`：含 `charge_id: str`、`error_code: str`；
- `kind="payout.settled"`：含 `payout_id: str`、`bank_last4: str`（严格 4 位数字）。

请定义判别联合类型 `GatewayEvent` 和复用式 `TypeAdapter`，实现事件批量校验函数 `parse_webhook_batch(raw_json: str) -> list[GatewayEvent]`，并验证当批量 JSON 中某条事件金额非法时，`ValidationError` 不会泄露其他事件分支的噪音错误且能精确定位索引与字段。

??? success "点击查看答案与解析"
    **核心思路**：为每个事件模型使用 `Literal[...]` 标注不可变的 `kind` 判别字段，通过 `Annotated[A | B | C, Field(discriminator="kind")]` 构建判别联合，再用模块级 `TypeAdapter(list[GatewayEvent])` 直接调用 `validate_json` 走 Rust 高速解析。

    ```python
    from typing import Annotated, Literal
    from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


    class ChargeSucceeded(BaseModel):
        model_config = ConfigDict(extra="forbid")
        kind: Literal["charge.succeeded"]
        charge_id: str
        amount_cents: int = Field(gt=0)


    class ChargeFailed(BaseModel):
        model_config = ConfigDict(extra="forbid")
        kind: Literal["charge.failed"]
        charge_id: str
        error_code: str = Field(min_length=1)


    class PayoutSettled(BaseModel):
        model_config = ConfigDict(extra="forbid")
        kind: Literal["payout.settled"]
        payout_id: str
        bank_last4: str = Field(pattern=r"^\d{4}$")


    GatewayEvent = Annotated[
        ChargeSucceeded | ChargeFailed | PayoutSettled,
        Field(discriminator="kind"),
    ]
    BATCH_ADAPTER: TypeAdapter[list[GatewayEvent]] = TypeAdapter(list[GatewayEvent])


    def parse_webhook_batch(raw_json: str) -> list[GatewayEvent]:
        return BATCH_ADAPTER.validate_json(raw_json)


    valid_payload = """
    [
      {"kind": "charge.succeeded", "charge_id": "ch_1", "amount_cents": 1200},
      {"kind": "charge.failed", "charge_id": "ch_2", "error_code": "card_declined"},
      {"kind": "payout.settled", "payout_id": "po_9", "bank_last4": "4242"}
    ]
    """
    parsed = parse_webhook_batch(valid_payload)
    assert len(parsed) == 3 and isinstance(parsed[2], PayoutSettled)

    bad_payload = '[{"kind": "payout.settled", "payout_id": "po_9", "bank_last4": "42AB"}]'
    try:
        parse_webhook_batch(bad_payload)
    except ValidationError as err:
        errs = err.errors(include_url=False, include_input=False)
        assert len(errs) == 1
        assert errs[0]["loc"] == (0, "payout.settled", "bank_last4")
        print("判别联合精准拦截:", errs[0])
    else:
        raise AssertionError("预期应拦截非法 bank_last4")
    ```

### 练习 3：将 Pydantic `ValidationError` 转换为脱敏的 RFC 9457 错误体

上一章我们介绍了 RFC 9457 Problem Details。请编写一个通用转换函数 `validation_error_to_problem(exc: ValidationError, *, instance: str, request_id: str) -> dict[str, object]`，将任意 `ValidationError` 映射为符合 RFC 9457 的 `422` 字典，要求：

1. 每条字段错误包含 `"field"`（用 `.` 拼接 `loc` 元组，如 `"items.0.quantity"`）、`"code"`（对应 `err["type"]`）和 `"message"`（对应 `err["msg"]`）；
2. **绝不回显原始输入 `input`**，避免用户提交的非法密码或敏感 Token 被原样打印到错误响应与日志中。

??? success "点击查看答案与解析"
    **核心思路**：调用 `exc.errors(include_url=False, include_input=False)` 从源头关闭原始输入值导出，再把元组形式的 `loc` 统一映射为点分路径字符串，形成前后端通用的机器可读校验错误数组。

    ```python
    from pydantic import BaseModel, Field, ValidationError


    def validation_error_to_problem(
        exc: ValidationError,
        *,
        instance: str,
        request_id: str,
    ) -> dict[str, object]:
        field_errors = [
            {
                "field": ".".join(str(part) for part in err["loc"]),
                "code": err["type"],
                "message": err["msg"],
            }
            for err in exc.errors(include_url=False, include_input=False)
        ]
        return {
            "type": "https://api.example.com/problems/validation-error",
            "title": "Request Validation Failed",
            "status": 422,
            "detail": f"请求体存在 {len(field_errors)} 处校验错误。",
            "instance": instance,
            "request_id": request_id,
            "errors": field_errors,
        }


    class SignupPayload(BaseModel):
        username: str = Field(min_length=3)
        password: str = Field(min_length=12)


    try:
        SignupPayload.model_validate({"username": "a", "password": "short_pw"})
    except ValidationError as exc:
        problem = validation_error_to_problem(
            exc,
            instance="/v1/auth/signup",
            request_id="req_xyz_99",
        )
        assert problem["status"] == 422
        # 确保明文密码绝未出现在序列化后的错误字典中
        assert "short_pw" not in str(problem)
        assert [e["field"] for e in problem["errors"]] == ["username", "password"]  # type: ignore[union-attr]
        print("脱敏后的 RFC 9457 校验错误:", problem)
    ```
