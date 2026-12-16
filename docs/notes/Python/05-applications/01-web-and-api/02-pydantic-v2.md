# Pydantic v2 的校验与序列化

本文系统梳理 Pydantic v2 的底层架构与核心 API、读写边界模型拆分、严格模式与 `PATCH` 局部更新语义、自定义校验器、`TypeAdapter` 与判别联合，以及错误脱敏、别名序列化与 JSON Schema 导出。示例基于 Python 3.14 与 Pydantic 2（安装依赖：`pip install pydantic` 或 `uv add pydantic`）。

在接口边界处理外部输入时，类型注解只是静态提示；Pydantic v2 把同样的类型定义编译为运行时校验与序列化器，同时产出标准 JSON Schema，使文档、静态类型检查与运行时契约保持一致。

## 架构原理与 v2 核心 API { #pydantic-v2-rust }

Pydantic v1 依赖纯 Python 递归逻辑完成字段验证，高频序列化场景下存在明显开销。Pydantic v2 重构了底层架构，将校验和 JSON 序列化核心抽离为独立的 Rust 扩展库 **`pydantic-core`**：

```mermaid
flowchart LR
    PY["Python 类定义与类型注解 (BaseModel / TypeAdapter)"]
    CS["CoreSchema 编译产物 (类定义时一次性生成)"]
    RUST["pydantic-core Rust 引擎 (解析、校验与 JSON 序列化)"]
    JS["JSON Schema 2020-12 (OpenAPI 与 LLM 结构化输出)"]

    PY --> CS
    CS --> RUST
    CS --> JS
```

这一架构带来三项直接变化：

1. **双入口解析路径**：`model_validate(data)` 面向已有的 Python 对象（如字典、ORM 实例），`model_validate_json(raw_json)` 则直接把 JSON 字节流交给 Rust 解析与校验，跳过中间 Python 字典构造。
2. **单一事实来源**：一份 `BaseModel` 声明同时服务于静态类型检查（`mypy` / `pyright`）、运行时校验、FastAPI OpenAPI 文档以及大模型结构化输出 Schema。
3. **统一的 `model_` 方法前缀**：v2 清理了 v1 中 `dict`、`json`、`schema` 等容易与业务字段重名的旧方法，改用统一的 `model_*` 命名规范。

| 能力 | 已废弃的 Pydantic v1 写法 | Pydantic v2 现代写法 |
| :--- | :--- | :--- |
| 从 Python 对象/字典构造并校验 | `User.parse_obj(data)` | `User.model_validate(data)` |
| 从 JSON 字符串直接解析并校验 | `User.parse_raw(raw_json)` | `User.model_validate_json(raw_json)` |
| 导出为 Python 字典 | `user.dict()` | `user.model_dump()` |
| 直接序列化为 JSON 字符串 | `user.json()` | `user.model_dump_json()` |
| 模型配置 | 内部类 `class Config:` | 类属性 `model_config = ConfigDict(...)` |
| 自定义字段/模型校验 | `@validator` / `@root_validator` | `@field_validator` / `@model_validator` |
| 导出 JSON Schema | `User.schema()` | `User.model_json_schema()` |

## 读写边界拆分：创建、更新与响应模型 { #orm-api }

把同一张数据库表模型同时用于“注册入参”“更新入参”和“查询响应”会直接引入两类安全风险：

1. **批量赋值越权（Mass Assignment）**：如果内部模型包含 `role: str = "member"` 或 `is_admin: bool = False`，且更新接口直接用该模型解析客户端 JSON，攻击者只需在更新请求中附加 `"role": "admin"` 即可提权。
2. **敏感字段泄露（Excessive Data Exposure）**：数据库记录通常包含 `password_hash`、`mfa_secret` 或内部风控字段，复用同一模型作为输出时一旦漏掉过滤，内部数据就会直接序列化到公网响应中。

更稳妥的做法是按读写边界拆分模型：创建入参（`Create`）、局部更新入参（`Update`）、内部存储模型（`InDB`）和对外响应模型（`Public`）各司其职。当内部数据来自 SQLAlchemy ORM 实例或 `dataclass` 时，在配置中开启 `from_attributes=True`（替代 v1 的 `orm_mode=True`），即可直接按属性读取并安全裁剪字段：

```python
from datetime import datetime, timezone
from pydantic import BaseModel, ConfigDict, Field


class UserBase(BaseModel):
    """请求与响应共享的公共字段。"""

    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    display_name: str = Field(min_length=1, max_length=64)


class UserCreate(UserBase):
    """注册入参：仅接收公开字段与明文密码，拒绝未知字段。"""

    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=12, max_length=128)


class UserUpdate(BaseModel):
    """PATCH 局部更新入参：只暴露允许客户端修改的字段。"""

    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    bio: str | None = Field(default=None, max_length=200)


class UserInDB(UserBase):
    """内部持久化模型，不直接对外序列化。"""

    model_config = ConfigDict(from_attributes=True)
    id: int
    role: str = "member"
    password_hash: str
    bio: str | None = None
    created_at: datetime


class UserPublic(UserBase):
    """对外响应模型：自动过滤 role 与 password_hash 等内部字段。"""

    model_config = ConfigDict(from_attributes=True)
    id: int
    bio: str | None = None
    created_at: datetime


db_user = UserInDB(
    id=42,
    username="alice_dev",
    display_name="Alice",
    role="admin",
    password_hash="$argon2id$v=19$m=65536$...",
    created_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
)
public_view = UserPublic.model_validate(db_user)
print(public_view.model_dump_json())
```

输出：

```text
{"username":"alice_dev","display_name":"Alice","id":42,"bio":null,"created_at":"2026-05-01T00:00:00Z"}
```

## 必填、可空、严格模式与局部更新 { #vs-null }

在 Pydantic v2 中，“允许为 `None`”和“字段可选（可不传）”是两个正交概念：

- `bio: str | None` 没有默认值，表示**必填但允许显式传入 `null`**；
- `bio: str | None = None` 带有默认值，表示**可省略，且允许传入 `null`**。

对于未声明的多余键，`ConfigDict(extra=...)` 支持三种策略：`"ignore"`（默认，静默丢弃）、`"forbid"`（拒绝并报错 `extra_forbidden`，适合请求入参尽早暴露拼写错误与越权探测）以及 `"allow"`（保留到 `model_extra`）。

### `Field`、`Annotated` 语义类型与 `ConfigDict`

像“以分为单位的正整数金额”“SKU 编码”这类约束往往会在多个接口重复出现。结合标准库 `typing.Annotated` 将 `Field(...)` 封装为语义类型别名，可以在多个模型间复用而不必重复书写校验参数：

```python
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, ValidationError

CentAmount = Annotated[int, Field(gt=0, le=100_000_000, description="交易金额（单位：分）")]
SkuCode = Annotated[str, Field(pattern=r"^[A-Z]{2,6}-\d{4}$", examples=["BOOK-3014"])]


class OrderItem(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,                # 构造后不可变，支持作为字典键或放入集合
        str_strip_whitespace=True,  # 自动裁剪字符串首尾空白
    )

    sku: SkuCode
    quantity: Annotated[int, Field(ge=1, le=99)]
    unit_price_cents: CentAmount


item = OrderItem(sku="  BOOK-3014  ", quantity=2, unit_price_cents=8900)
print("标准化后:", item)

try:
    item.quantity = 5  # type: ignore[misc]
except ValidationError as err:
    print("frozen 保护:", err.errors()[0]["type"])
```

输出：

```text
标准化后: sku='BOOK-3014' quantity=2 unit_price_cents=8900
frozen 保护: frozen_instance
```

如果模型保持可变（未开启 `frozen=True`），Pydantic 默认只在实例初始化时校验一次，后续直接赋值 `obj.quantity = -1` 不会再次校验；需要持续保护可变对象时，可显式开启 `ConfigDict(validate_assignment=True)`。

### 严格模式（`strict=True`）与默认宽松转换

Pydantic 默认处于 **Lax（宽松转换）模式**，会尝试把相容输入转为目标类型（如 `"42"` 转为 `42`、`"true"` 转为 `True`）。处理 HTTP 查询参数或环境变量（原始值全是字符串）时这很方便，但在 JSON 请求体或资金交易场景下，隐式转换可能掩盖调用方的类型错误。

可通过 `ConfigDict(strict=True)` 或字段级 `Field(strict=True)` / `StrictInt` 开启严格模式。注意 `strict=True` 在 Python 对象通道与 JSON 通道下的细微差别：

| 输入值 | 目标字段类型 | 默认 Lax 模式 | 严格模式（`strict=True`） |
| :--- | :--- | :--- | :--- |
| `"42"` | `int` | 转为 `42` | 报错 `int_type` |
| `42.0` | `int` | 转为 `42`（无小数部分时允许） | 报错 `int_type` |
| `1` / `"yes"` | `bool` | 转为 `True` | 报错 `bool_type` |
| `"2026-05-01T10:00:00Z"`（经 `model_validate`） | `datetime` | 转为 `datetime` | 报错 `datetime_type` |
| `"2026-05-01T10:00:00Z"`（经 `model_validate_json`） | `datetime` | 转为 `datetime` | 允许（JSON 无原生日期类型，严格校验 ISO-8601 格式） |

```python
from pydantic import BaseModel, ConfigDict, ValidationError


class LaxTransfer(BaseModel):
    amount_cents: int
    confirmed: bool


class StrictTransfer(BaseModel):
    model_config = ConfigDict(strict=True)
    amount_cents: int
    confirmed: bool


lax = LaxTransfer.model_validate({"amount_cents": "5000", "confirmed": "true"})
print("Lax 结果:", lax)

try:
    StrictTransfer.model_validate({"amount_cents": "5000", "confirmed": True})
except ValidationError as err:
    print("Strict 拦截:", err.errors()[0]["type"], "-", err.errors()[0]["msg"])
```

输出：

```text
Lax 结果: amount_cents=5000 confirmed=True
Strict 拦截: int_type - Input should be a valid integer
```

### `PATCH` 局部更新：区分未传字段与显式 `null`

设计部分更新接口时，客户端载荷需要表达三种不同语义：

- **未提供字段**（`{}`）：保持数据库原有值不变；
- **显式传入 `null`**（`{"note": null}`）：清空原有字段；
- **提供具体值**（`{"retry_limit": 0}` 或 `{"note": "人工复核"}`）：替换为新值。

单看模型实例的属性值，前两种情况都表现为 `None`。Pydantic v2 为每个实例维护了 `model_fields_set` 集合，精确记录本次输入中显式出现的字段名，配合 `model_dump(exclude_unset=True)` 可以完整保留这三种意图：

```python
from pydantic import BaseModel, ConfigDict, Field


class TaskPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = None
    retry_limit: int = Field(default=0, ge=0, strict=True)


for payload in [{}, {"note": None}, {"retry_limit": 0}, {"note": "人工复核"}]:
    patch = TaskPatch.model_validate(payload)
    print(sorted(patch.model_fields_set), "->", patch.model_dump(exclude_unset=True))
```

输出：

```text
[] -> {}
['note'] -> {'note': None}
['retry_limit'] -> {'retry_limit': 0}
['note'] -> {'note': '人工复核'}
```

如果导出时误用 `exclude_none=True`，显式清空 `{"note": None}` 会被过滤掉；如果误用 `exclude_defaults=True`，显式把 `retry_limit` 重置为 `0` 的意图也会丢失。将其应用到现有记录时，直接合并 `patch.model_dump(exclude_unset=True)` 即可：

```python
record: dict[str, object] = {"note": "待跟进", "retry_limit": 3}

patch_a = TaskPatch.model_validate({"retry_limit": 0})
record.update(patch_a.model_dump(exclude_unset=True))
print("仅修改 retry_limit:", record)

patch_b = TaskPatch.model_validate({"note": None})
record.update(patch_b.model_dump(exclude_unset=True))
print("显式清空 note:", record)
```

输出：

```text
仅修改 retry_limit: {'note': '待跟进', 'retry_limit': 0}
显式清空 note: {'note': None, 'retry_limit': 0}
```

## 自定义校验、`TypeAdapter` 与判别联合 { #typeadapter }

### `@field_validator` 与 `@model_validator`

内置 `Field` 约束满足单字段范围或正则校验；当需要做输入预处理或检查跨字段关系（如结束时间必须晚于开始时间）时，使用声明式校验装饰器：

- **`@field_validator("field", mode=...)`**（通常配合 `@classmethod`）：
  - `mode="before"`：在内置类型转换**之前**接手原始输入（如将逗号分隔字符串拆成列表，再交给 Pydantic 按 `list[str]` 继续校验）。
  - `mode="after"`（默认）：在内置类型校验通过**之后**运行，收到的参数已是强类型对象，适合规范化与业务检查。
  - `mode="wrap"`：包裹内层校验函数，可同时干预校验前输入、校验后输出或改写异常。
  - `mode="plain"`：完全替代内层默认校验逻辑。
- **`@model_validator(mode="after")`**（实例方法，返回 `self`）：所有字段校验完成后执行，用来维护跨字段业务不变量；若需在模型解析前统一整理原始字典，可使用 `mode="before"`（类方法）。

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
        if isinstance(value, str):
            return [part.strip().lower() for part in value.split(",") if part.strip()]
        return value

    @field_validator("tags", mode="after")
    @classmethod
    def deduplicate_tags(cls, value: list[str]) -> list[str]:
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
print("去重后的 tags:", promo.tags)

try:
    PromotionWindow.model_validate(
        {
            "title": "非法时间窗",
            "start_at": "2026-05-10T00:00:00Z",
            "end_at": "2026-05-09T00:00:00Z",
        }
    )
except ValidationError as err:
    print("跨字段校验拦截:", err.errors()[0]["msg"])
```

输出：

```text
去重后的 tags: ['python', 'api']
跨字段校验拦截: Value error, end_at 必须严格晚于 start_at
```

### `TypeAdapter` 与判别联合（Discriminated Union）

并非所有接口载荷都是顶层 JSON 对象，例如批量接口可能直接收发顶层 JSON 数组 `[{...}, {...}]`，配置可能是 `dict[str, float]`，或者需要直接校验 `TypedDict`、`dataclass` 与联合类型。**`TypeAdapter`** 能把任意 Python 类型编译为可复用的 Rust 校验与序列化器。

面对多态联合类型（如同一个 Webhook 端点接收多种事件），优先使用带 `Field(discriminator="kind")` 的**判别联合**：

- **普通联合 `EventA | EventB | EventC`**：校验器需要逐分支尝试，既增加额外开销，又会在报错时把所有失败分支的错误一并输出。
- **判别联合 `Annotated[EventA | EventB, Field(discriminator="kind")]`**：`pydantic-core` 先读取 `kind` 字段做 `O(1)` 哈希分派，只校验命中的那一个分支，错误信息精准指向实际出错的字段。

> 构建 `TypeAdapter(SomeType)` 时需要分析类型注解并编译 Rust `CoreSchema`。应将其创建在模块级或初始化阶段长期复用，不要在路由函数或高频循环内部重复实例化。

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


WebhookEvent = Annotated[
    OrderPaidEvent | OrderRefundedEvent,
    Field(discriminator="kind"),
]

# 模块级创建并复用 TypeAdapter
EVENT_BATCH_ADAPTER: TypeAdapter[list[WebhookEvent]] = TypeAdapter(list[WebhookEvent])

raw_json = """
[
  {"kind": "order.paid", "order_id": "ord_1", "amount_cents": 4900},
  {"kind": "order.refunded", "order_id": "ord_2", "reason": "user_cancelled"}
]
"""
events = EVENT_BATCH_ADAPTER.validate_json(raw_json)
print("解析类型:", [type(e).__name__ for e in events])

try:
    EVENT_BATCH_ADAPTER.validate_python(
        [{"kind": "order.paid", "order_id": "ord_3", "amount_cents": -10}]
    )
except ValidationError as err:
    first = err.errors(include_url=False, include_input=False)[0]
    print("错误数量:", len(err.errors()), "定位:", first["loc"], "说明:", first["msg"])
```

输出：

```text
解析类型: ['OrderPaidEvent', 'OrderRefundedEvent']
错误数量: 1 定位: (0, 'order.paid', 'amount_cents') 说明: Input should be greater than 0
```

## 错误结构、序列化与 JSON Schema { #json-schema }

### 解析与脱敏 `ValidationError.errors()`

校验失败时，`ValidationError.errors()` 返回结构化错误列表，每项包含四个常用键：

- `loc`：字段路径元组，例如 `("items", 1, "quantity")` 对应 `items[1].quantity`；
- `type`：稳定的机器可读错误码，例如 `"greater_than"`、`"missing"`、`"string_pattern_mismatch"`；
- `msg`：面向阅读的错误说明；
- `input`：触发失败的原始输入值。

向公网返回错误或写入集中日志前，若模型包含密码、密钥或敏感个人信息，应传入 `include_input=False`（以及按需传 `include_url=False`），防止原始敏感值被原样回显。

### 别名映射、`@computed_field` 与自定义序列化

Python 代码通常使用 `snake_case`，而许多 JSON 接口规范采用 `camelCase`。通过 `alias_generator=to_camel` 配合 `populate_by_name=True`（Pydantic 2.11+ 还提供更细粒度的 `validate_by_name=True` 与 `validate_by_alias=True`），可以让模型同时接受两种命名输入，并在导出时通过 `by_alias=True` 统一输出驼峰格式。

需要输出派生字段（例如商品行小计）时，在 `@property` 上叠加 `@computed_field`，该属性就会自动出现在 `model_dump()`、`model_dump_json()` 和 `model_json_schema()` 中；若需控制单个字段的序列化格式（例如格式化小数或遮蔽敏感字段），可使用 `@field_serializer`。

```python
from pydantic import BaseModel, ConfigDict, Field, computed_field
from pydantic.alias_generators import to_camel


class CartLine(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,  # 允许同时以 snake_case 和 camelCase 传入
    )

    product_sku: str
    unit_price_cents: int = Field(gt=0)
    quantity: int = Field(ge=1)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def subtotal_cents(self) -> int:
        return self.unit_price_cents * self.quantity


line = CartLine.model_validate({"productSku": "KB-0001", "unitPriceCents": 19900, "quantity": 2})
print("小计:", line.subtotal_cents)
print("camelCase JSON:", line.model_dump_json(by_alias=True))
```

输出：

```text
小计: 39800
camelCase JSON: {"productSku":"KB-0001","unitPriceCents":19900,"quantity":2,"subtotalCents":39800}
```

### 导出 JSON Schema 2020-12

任意 `BaseModel` 调用 `model_json_schema()`（或 `TypeAdapter.json_schema()`）都会生成标准 **JSON Schema Draft 2020-12** 字典，主要服务于两个高频场景：

1. **FastAPI 自动文档与 SDK 生成**：FastAPI 根据路由参数与 `response_model` 的 JSON Schema 自动生成 OpenAPI 3.1 规范，供交互式文档与 TypeScript / Go 客户端代码生成器消费。
2. **大模型结构化输出与工具定义**：将 `model_json_schema()` 传给 LLM API 的 `response_format` 或工具参数描述，再用 `model_validate_json(...)` 对模型输出执行严格验收。

```python
import json
from pydantic import BaseModel, Field


class InvoiceExtract(BaseModel):
    invoice_no: str = Field(description="发票编号")
    total_cents: int = Field(gt=0, description="含税总金额（单位：分）")
    currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")


schema = InvoiceExtract.model_json_schema()
print("必填字段:", schema["required"])
print("属性定义:", json.dumps(schema["properties"], ensure_ascii=False))
```

输出：

```text
必填字段: ['invoice_no', 'total_cents']
属性定义: {"invoice_no": {"description": "发票编号", "title": "Invoice No", "type": "string"}, "total_cents": {"description": "含税总金额（单位：分）", "exclusiveMinimum": 0, "title": "Total Cents", "type": "integer"}, "currency": {"default": "CNY", "pattern": "^[A-Z]{3}$", "title": "Currency", "type": "string"}}
```

## 习题 { #_1 }

??? question "习题 1：实现区分“未传”与“显式 `null`”且禁止清空必填字段的 `AccountPatch`"

    定义 Pydantic v2 模型 `AccountPatch`，仅允许更新：

    - `nickname`：长度 1–30 的字符串，可不传，但一旦传入不能为 `None`；
    - `email`：匹配基本邮箱格式，可不传，允许传入 `None` 表示解绑；
    - `bio`：长度不超过 160，可不传，允许传入 `None` 表示清空；
    - 禁止任何未声明字段（防止注入 `is_superuser`）。

    再编写 `apply_patch(current, raw_payload)`，展示四种场景的处理结果：只改 `nickname`、清空 `bio`、尝试将 `nickname` 设为 `None`、以及传入多余字段 `is_superuser`。

    ??? note "参考解答"

        Pydantic v2 中 `validate_default` 默认为 `False`：把 `nickname` 声明为 `str | None = Field(default=None, ...)` 并添加 `@field_validator("nickname")` 拒绝 `None` 时，调用方未传 `nickname` 不会触发校验器，而显式传入 `{"nickname": None}` 会被拦截。再配合 `model_dump(exclude_unset=True)` 合并到原记录：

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


        user: dict[str, object] = {
            "id": 7,
            "nickname": "Alice",
            "email": "alice@example.com",
            "bio": "Backend Dev",
        }

        u1 = apply_patch(user, {"nickname": "  Neo  "})
        print("只改昵称:", u1)

        u2 = apply_patch(u1, {"bio": None})
        print("清空简介:", u2)

        for label, bad in [
            ("清空 nickname", {"nickname": None}),
            ("注入越权字段", {"is_superuser": True}),
        ]:
            try:
                apply_patch(u2, bad)
            except ValidationError as err:
                print(f"{label} -> 拦截类型: {err.errors()[0]['type']}")
        ```

        输出：

        ```text
        只改昵称: {'id': 7, 'nickname': 'Neo', 'email': 'alice@example.com', 'bio': 'Backend Dev'}
        清空简介: {'id': 7, 'nickname': 'Neo', 'email': 'alice@example.com', 'bio': None}
        清空 nickname -> 拦截类型: value_error
        注入越权字段 -> 拦截类型: extra_forbidden
        ```

??? question "习题 2：用 `TypeAdapter` 与判别联合解析批量支付回调事件"

    某支付网关通过同一 Webhook 端点批量推送三种事件：

    - `kind="charge.succeeded"`：含 `charge_id: str`、`amount_cents: int`（`> 0`）；
    - `kind="charge.failed"`：含 `charge_id: str`、`error_code: str`（非空）；
    - `kind="payout.settled"`：含 `payout_id: str`、`bank_last4: str`（严格 4 位数字）。

    请定义判别联合 `GatewayEvent` 和复用式 `TypeAdapter`，实现 `parse_webhook_batch(raw_json: str) -> list[GatewayEvent]`，并验证遇到非法 `bank_last4` 时只返回匹配分支的精确错误路径。

    ??? note "参考解答"

        为每个事件模型使用 `Literal[...]` 标注 `kind`，组合为 `Annotated[A | B | C, Field(discriminator="kind")]`，在模块级创建 `TypeAdapter(list[GatewayEvent])` 并调用 `validate_json`：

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
        print("合法批次:", [type(item).__name__ for item in parsed])

        bad_payload = '[{"kind": "payout.settled", "payout_id": "po_9", "bank_last4": "42AB"}]'
        try:
            parse_webhook_batch(bad_payload)
        except ValidationError as err:
            errs = err.errors(include_url=False, include_input=False)
            print("错误条数:", len(errs), "首条错误:", errs[0])
        ```

        输出：

        ```text
        合法批次: ['ChargeSucceeded', 'ChargeFailed', 'PayoutSettled']
        错误条数: 1 首条错误: {'type': 'string_pattern_mismatch', 'loc': (0, 'payout.settled', 'bank_last4'), 'msg': "String should match pattern '^\\d{4}$'", 'ctx': {'pattern': '^\\d{4}$'}}
        ```

??? question "习题 3：将 `ValidationError` 转换为脱敏的 RFC 9457 错误体"

    编写函数 `validation_error_to_problem(exc: ValidationError, *, instance: str, request_id: str) -> dict[str, object]`，将任意 Pydantic `ValidationError` 转为 `422` 的 RFC 9457 字典，要求：

    1. 每条字段错误包含 `"field"`（用 `.` 拼接 `loc` 元组，如 `"items.0.quantity"`）、`"code"`（对应 `type`）和 `"message"`（对应 `msg`）；
    2. 不回显原始输入 `input`，防止短密码或敏感令牌出现在错误响应和日志中。

    ??? note "参考解答"

        调用 `exc.errors(include_url=False, include_input=False)` 关闭原始输入回显，再把元组路径规范为点分字段名：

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
            print("包含明文密码:", "short_pw" in str(problem))
            print("脱敏错误体:", problem)
        ```

        输出：

        ```text
        包含明文密码: False
        脱敏错误体: {'type': 'https://api.example.com/problems/validation-error', 'title': 'Request Validation Failed', 'status': 422, 'detail': '请求体存在 2 处校验错误。', 'instance': '/v1/auth/signup', 'request_id': 'req_xyz_99', 'errors': [{'field': 'username', 'code': 'string_too_short', 'message': 'String should have at least 3 characters'}, {'field': 'password', 'code': 'string_too_short', 'message': 'String should have at least 12 characters'}]}
        ```

## 参考资料

- [Pydantic v2 官方文档](https://docs.pydantic.dev/latest/)
- [Pydantic Validators 文档](https://docs.pydantic.dev/latest/concepts/validators/)
- [Pydantic Serialization 文档](https://docs.pydantic.dev/latest/concepts/serialization/)
- [Pydantic Strict Mode 文档](https://docs.pydantic.dev/latest/concepts/strict_mode/)
- [Pydantic JSON Schema 文档](https://docs.pydantic.dev/latest/concepts/json_schema/)
