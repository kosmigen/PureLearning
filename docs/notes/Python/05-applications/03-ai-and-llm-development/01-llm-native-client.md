# 大模型客户端、流式输出与结构化结果

本文整理大模型应用层的原生客户端薄封装设计、消息角色与 Prompt Cache 前缀布局、采样与推理参数边界、超时重试与并发控制、SSE 双通道流式消费、受限解码结构化输出与拒答处理，以及离线 JSONL 录制回放测试。Python 语法以 3.12–3.14 为基准，生态示例基于 `openai>=1.60` 与 `pydantic>=2.0`（按需通过 `uv add openai pydantic` 安装）；容错网关、流式聚合器与离线回放均提供纯标准库可运行实现。

## 收到可见文本，不等于请求已正常完成

流式输出允许前端先展示部分内容，但服务端判断一次请求是否成功，还必须核对结束事件、错误状态以及最终数据的结构与类型。将服务商返回的事件映射成少量内部事件后，本地测试就可以离线重放所有边界分支：

```python
import json


def collect(events: list[tuple[str, str]]) -> dict[str, object]:
    parts: list[str] = []
    for kind, data in events:
        if kind == "text":
            parts.append(data)
        elif kind == "error":
            raise RuntimeError(data)
        elif kind == "done":
            result = json.loads("".join(parts))
            # Python 中 bool 是 int 的子类，type(...) is int 可排除 {"count": true}
            if not isinstance(result, dict) or type(result.get("count")) is not int:
                raise ValueError("缺少整数 count 字段")
            return result
    raise EOFError("缺少结束事件")


stream = [("text", '{"count":'), ("text", "12}"), ("done", "")]
print("完整流:", collect(stream))

for label, bad_stream in [
    ("缺失结束事件", stream[:-1]),
    ("布尔冒充整数", [("text", '{"count": true}'), ("done", "")]),
]:
    try:
        collect(bad_stream)
    except Exception as err:
        print(f"{label}: {type(err).__name__}: {err}")
```

输出：

```text
完整流: {'count': 12}
缺失结束事件: EOFError: 缺少结束事件
布尔冒充整数: ValueError: 缺少整数 count 字段
```

前两组输入拼接出的 JSON 字符串完全一致，但第二组没有收到协议约定的 `done` 事件，无法确认上游是否正常收尾；第三组 JSON 语法合法，但字段类型不符合约定。

## 隔离服务商协议 { #sdk }

应用层通常只需维护一层极薄的适配接口，负责请求参数组装、响应事件归一化与错误映射。业务代码只依赖内部数据模型，测试时即可替换传输层并模拟超时、断流与限流。

### 官方 SDK 加薄封装 vs 重度抽象框架

多数生产级 LLM 应用倾向从“官方 SDK + 薄封装（Thin Wrapper）”起步，而非一开始就引入多层胶水框架：

| 评估维度 | 官方 SDK / 原生协议 + 薄封装 | 重度胶水抽象框架 |
| :--- | :--- | :--- |
| **Prompt 可见性** | 每条 `system` / `user` 消息都在自有代码中清晰可见，便于版本控制与 Diff 审查 | 框架可能在内部拼接隐藏模板或指令，定位行为变化困难 |
| **Token 与成本核算** | 直接读取接口返回的原始 `usage`（输入、缓存命中、输出、推理 Token） | 隐式中间调用（自动改写查询、内部重试）易导致 Token 消耗放大 |
| **重试与超时边界** | 自主控制单次 `timeout`、总预算、最大重试次数与并发信号量 | 框架重试与 SDK 重试叠加（如 `3 * 3 = 9` 次），容易引发级联超时 |
| **流式事件与错误堆栈** | 异常直接指向 HTTP 状态码与业务代码行；SSE 增量事件可逐帧转发 | 报错穿过大量包装层与动态回调，流式状态难以透传前端 |
| **协议演进速度** | 新特性（Structured Outputs、Prompt Caching、并发工具调用）发布即可接入 | 需等待框架适配，且框架自身大版本变更频繁 |

### 用 `typing.Protocol` 解耦多厂商切换

如果希望在不绑定单一厂商的同时保持零黑盒，可以用标准库 `typing.Protocol` 定义一个最小客户端协议，再分别为 OpenAI、Anthropic 或兼容 OpenAI 协议的网关编写薄适配器：

```python
from collections.abc import AsyncIterator
from typing import Protocol, TypeVar

T = TypeVar("T")


class LLMClient(Protocol):
    async def complete(self, instructions: str, prompt: str) -> str: ...

    def stream(self, instructions: str, prompt: str) -> AsyncIterator[dict[str, object]]: ...

    async def parse_structured(
        self, instructions: str, prompt: str, schema: type[T]
    ) -> T | None: ...
```

业务层面向 `LLMClient` 编程，既能按模型能力或故障状态切换底层厂商，也能在单元测试中直接传入内存回放桩对象。

## 消息与上下文 { #prompt-cache }

组织对话上下文时，需要明确区分应用规则、用户问题、外部检索材料和历史回复，记录模板版本与上下文长度，并依据实际服务规则验证前缀缓存是否命中。

### 消息角色契约与信任边界

现代推理接口将单次请求建模为有序消息列表，不同角色在模型训练阶段被赋予了不同的指令优先级与信任边界：

| 消息角色 | 语义与信任边界 | 工程实践要点 |
| :--- | :--- | :--- |
| **`system` / `developer`** | 最高优先级的开发者指令：定义角色、业务规则、输出格式与安全边界 | 保持简洁无歧义；不要把未经清洗的用户输入直接拼入该角色 |
| **`user`** | 终端用户的实时提问或外部检索到的上下文素材 | 视为不可信输入；附带外部文档时用显式边界标签（如 `<context>...</context>`）隔离 |
| **`assistant`** | 模型历史回复（可能包含文本与工具调用意图） | 多轮对话回传保持原样；Few-shot 示例格式应与目标输出完全一致 |
| **`tool`** | 应用层执行工具后回传的结果，必须关联对应的 `tool_call_id` | 工具抓回的网页、邮件或文档同样不可信，需防范间接提示词注入 |

### 采样参数与推理模型差异

模型输出本质上是对词表概率分布的采样。不同任务类型应显式指定推理参数，而不依赖服务端默认值：

| 参数 | 作用机制 | 信息抽取 / 分类 / 代码 | 通用问答 / 摘要 | 创意文案 / 发散构思 |
| :--- | :--- | :--- | :--- | :--- |
| **`temperature`** | 调节概率分布平滑度，越接近 `0` 越偏向最高概率词 | `0.0` ~ `0.2` | `0.2` ~ `0.5` | `0.7` ~ `1.0` |
| **`top_p`** | 核采样（Nucleus Sampling），仅在累积概率前 `p` 的候选中采样 | 保持默认（通常 `1.0`） | 保持默认 | 与 `temperature` 二选一调节，不同时改动 |
| **`max_output_tokens`** | 单次回复最大生成 Token 上限，防止失控生成与计费暴走 | 生产必设，按上限留 20% 余量 | 生产必设 | 生产必设 |
| **`seed`** | 固定随机种子（尽力而为，不保证 100% 逐字一致） | 回归测试与实验复现建议设置 | 按需设置 | 通常不设 |

> 推理模型（Reasoning Models）在参数上通常有特殊限制：部分模型固定内部采样策略，传入非默认 `temperature` 会直接返回 `400 Bad Request`；另外 `max_output_tokens` 一般同时计入内部隐藏推理 Token 与最终可见文本 Token，预算过小（如 `128`）可能导致额度全部耗尽在思考阶段而返回空文本。

### 上下文窗口、Token 预算与 Prompt Cache 前缀布局

上下文窗口限制的是**输入 Token 与输出 Token 的总和**。不同分词器下，中文字符大致占 `1.2 ~ 2.0` 个 Token，英文约 `1 词 ≈ 1.3 Token`，代码与 JSON 符号密度更高。发起远程请求前可用对应分词库（如 `tiktoken`）或保守估算函数做前置预算检查，避免把必然超长的请求发往远端。

主流模型服务普遍支持对重复提示词前缀做 KV 缓存（Prompt Caching），命中后可同时降低输入成本与首字延迟（TTFT）。要最大化命中率，应按“变化频率从低到高”编排消息顺序：

```text
[1. 静态前缀 - 跨请求不变]     system/developer 规则 + 固定工具 Schema + 固定 Few-shot 示例
[2. 半静态中段 - 会话内不变]   当前长文档或知识库背景资料
[3. 动态尾部 - 每轮变化]       当前时间戳、用户最新提问、动态检索片段
```

将每次都变化的当前时间戳或 `request_id` 写在 `system` 开头会直接打断公共前缀匹配，导致缓存失效。`request_id` 等追踪字段留在应用日志中即可，确需模型知晓的时间或状态信息放到最后一条 `user` 消息末尾，并通过记录响应中的 `cached_input_tokens` 与 TTFT 验证实际命中率。

## 超时、重试与并发 { #_2 }

调用远端模型接口必须同时控制单次超时、整体请求时间预算与并发上限，并严格区分临时故障与参数错误。如果流式场景下已经向用户渲染了部分文本，发生中途错误时不要静默重发并把两次输出拼接成同一条回复。

### 错误分类与重试决策矩阵

| 错误类型 | 典型 HTTP 状态码 / 异常 | 是否重试 | 处理策略 |
| :--- | :--- | :--- | :--- |
| **速率限制** | `429 Too Many Requests` | 是 | 优先遵守响应头 `Retry-After`；否则指数退避加随机抖动（Full Jitter） |
| **服务端瞬态故障** | `500` / `502` / `503` / `504` / `529` | 是 | 指数退避加抖动；连续失败达到阈值时切换备用模型或熔断 |
| **网络超时 / 断连** | `TimeoutError` / `APIConnectionError` | 是（限次） | 配合单次超时与整体 Deadline，防止长尾请求拖满工作协程 |
| **请求参数错误** | `400 Bad Request` / `422 Unprocessable` | 否 | 立即快速失败，记录请求元数据与错误详情 |
| **上下文超长** | `400 context_length_exceeded` | 否（原请求） | 拦截并交由上层裁剪或摘要压缩上下文后再重发 |
| **鉴权与权限异常** | `401 Unauthorized` / `403 Forbidden` | 否 | 立即失败并告警（Key 失效、余额不足或模型无权限） |
| **内容安全拦截** | `content_filter` / `refusal` | 否 | 按业务策略返回友好拒答提示并写入审计日志 |

### 客户端超时与并发限制（OpenAI SDK 示例）

使用 `openai` 异步客户端时，应显式配置 `timeout`，并通过 `asyncio.Semaphore` 约束并发度。如果外层网关已接管统一重试逻辑，将 SDK 自带的 `max_retries` 设为 `0`，避免两层重试相乘放大延迟：

```python
# 生态示例（需安装 openai>=1.60）
import asyncio
import os
from openai import AsyncOpenAI


async def call_openai_once(prompt: str, sem: asyncio.Semaphore) -> str:
    client = AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        timeout=30.0,
        max_retries=0,
    )
    async with sem:
        response = await client.responses.create(
            model="gpt-4.1-mini",
            instructions="你是后端架构师，请用不超过 3 句话直接回答。",
            input=prompt,
            temperature=0.2,
            max_output_tokens=300,
        )
        return response.output_text
```

### 纯标准库异步容错网关

下面的纯标准库实现涵盖了白名单状态码重试、`Retry-After` 优先、Full Jitter 指数退避、`asyncio.Semaphore` 并发限流，以及取消信号（`asyncio.CancelledError`）的正确透传：

```python
import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


@dataclass
class LLMAPIError(Exception):
    status_code: int
    code: str
    message: str
    retry_after: float | None = None

    def __str__(self) -> str:
        return f"HTTP {self.status_code} ({self.code}): {self.message}"


RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, LLMAPIError):
        return exc.status_code in RETRYABLE_STATUS_CODES
    return False


def compute_backoff_delay(
    attempt: int,
    *,
    base_delay: float = 0.05,
    max_delay: float = 2.0,
    retry_after: float | None = None,
    rng: random.Random | None = None,
) -> float:
    """优先遵守 Retry-After，否则使用 Full Jitter 指数退避防止重试惊群。"""
    if retry_after is not None and retry_after >= 0:
        return min(retry_after, max_delay)
    cap = min(max_delay, base_delay * (2**attempt))
    rand = rng or random
    return rand.uniform(0.0, cap)


class ResilientLLMGateway:
    def __init__(
        self,
        *,
        max_concurrency: int = 3,
        max_retries: int = 3,
        per_call_timeout: float = 1.0,
        base_delay: float = 0.02,
        rng: random.Random | None = None,
    ) -> None:
        self._sem = asyncio.Semaphore(max_concurrency)
        self._max_retries = max_retries
        self._per_call_timeout = per_call_timeout
        self._base_delay = base_delay
        self._rng = rng or random.Random(42)

    async def execute(self, fn: Callable[[], Awaitable[T]]) -> T:
        for attempt in range(self._max_retries + 1):
            try:
                async with self._sem:
                    return await asyncio.wait_for(fn(), timeout=self._per_call_timeout)
            except BaseException as exc:
                if isinstance(exc, asyncio.CancelledError):
                    raise
                if not is_retryable(exc) or attempt == self._max_retries:
                    raise
                retry_after = exc.retry_after if isinstance(exc, LLMAPIError) else None
                delay = compute_backoff_delay(
                    attempt,
                    base_delay=self._base_delay,
                    retry_after=retry_after,
                    rng=self._rng,
                )
                await asyncio.sleep(delay)
        raise RuntimeError("unreachable")


async def demo_gateway() -> None:
    gateway = ResilientLLMGateway(max_concurrency=2, max_retries=3, base_delay=0.01)

    # 场景 1：429 (带 Retry-After) -> 503 -> 成功
    attempts = 0

    async def flaky_call() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise LLMAPIError(429, "rate_limit", "TPM exceeded", retry_after=0.01)
        if attempts == 2:
            raise LLMAPIError(503, "overloaded", "Backend busy")
        return "ok-after-retry"

    print("瞬态重试:", await gateway.execute(flaky_call), f"(共尝试 {attempts} 次)")

    # 场景 2：400 上下文超长不重试、立即失败
    bad_attempts = 0

    async def context_too_long() -> str:
        nonlocal bad_attempts
        bad_attempts += 1
        raise LLMAPIError(400, "context_length_exceeded", "Prompt exceeds 128k tokens")

    try:
        await gateway.execute(context_too_long)
    except LLMAPIError as exc:
        print("400 快速失败:", exc.code, f"(共尝试 {bad_attempts} 次)")

    # 场景 3：5 个并发请求受 Semaphore 限制，峰值并发不超过 2
    active = 0
    peak_active = 0

    async def slow_task(idx: int) -> int:
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return idx

    outputs = await asyncio.gather(*(gateway.execute(lambda i=i: slow_task(i)) for i in range(5)))
    print("并发任务结果:", outputs, "峰值并发:", peak_active)


asyncio.run(demo_gateway())
```

输出：

```text
瞬态重试: ok-after-retry (共尝试 3 次)
400 快速失败: context_length_exceeded (共尝试 1 次)
并发任务结果: [0, 1, 2, 3, 4] 峰值并发: 2
```

## 流式消费 { #streaming }

监控流式接口时，需要把**首字等待时间（TTFT）**与**完整请求耗时**分开统计。当用户主动取消或前端断开连接时，服务端应及时取消任务并关闭上游 HTTP 连接，同时把未完成状态明确告知调用方。

### 双通道架构：实时转发与完整聚合

服务端消费 SSE 流时，通常并行承担两个职责：

1. **实时转发通道**：收到 `text.delta` 后立即 `yield` 或写入下游 SSE 响应，压低用户感知延迟；
2. **聚合与审计通道**：
   - 使用 `list[str]` 追加文本分片，结束时统一 `"".join(chunks)`，避免循环里反复拷贝大字符串；
   - 捕获结束事件中的 `usage`（`input_tokens`、`cached_input_tokens`、`output_tokens`）与 `finish_reason`；
   - 显式拦截两类残缺状态：`finish_reason == "length"`（或 `status == "incomplete"`）代表输出被 `max_output_tokens` 截断，不能按完整 JSON 解析或入库；在收到终止事件前 HTTP 流意外 EOF 必须抛出中断异常，防止半截回答污染缓存。

```mermaid
sequenceDiagram
    participant Client as 前端 / 调用方
    participant Server as Python 服务端聚合器
    participant LLM as LLM SSE 接口

    Server->>LLM: POST stream=true (含 include_usage)
    loop 每个 SSE 事件帧
        LLM-->>Server: event text.delta
        Server-->>Client: 立即转发增量文本 (低 TTFT)
        Server->>Server: 追加到 chunks 列表
    end
    alt 正常结束
        LLM-->>Server: event completed (finish_reason=stop, usage)
        Server->>Server: join 全文 + 记录 usage + 落库
        Server-->>Client: 发送结束标记
    else 达到长度上限
        LLM-->>Server: event completed (finish_reason=length)
        Server->>Server: 标记 truncated=True，拒绝解析半截 JSON
        Server-->>Client: 发送截断告警事件
    else 服务端报错或中途断流
        LLM-->>Server: event error 或连接提前 EOF
        Server->>Server: 抛出 StreamProtocolError，不写入缓存
        Server-->>Client: 发送错误提示事件
    end
```

## 结构化输出 { #structured-outputs-json }

验证模型的结构化返回时，应拆分为三个独立层次：**语法与结构可解析**、**跨字段满足业务规则**，以及**内容具备事实依据**。即使模型支持受限解码，应用层仍需处理拒答、截断与领域不变量。

### 为什么仅靠 Prompt 约束 JSON 不可靠

只在提示词中要求“只返回合法 JSON”在生产流量下经常出现四类故障：

- 在 JSON 外包裹 Markdown 代码围栏（`` ```json ... ``` ``）或附带寒暄解释；
- 字段类型漂移（将数字输出为字符串、将数组输出为单值）；
- 遗漏必填字段或虚构 Schema 中不存在的字段；
- 字符串值内部出现未转义引号，直接导致 `json.loads` 失败。

### 受限解码与 Pydantic v2 二次校验

主流模型接口（OpenAI Structured Outputs、Anthropic Structured Outputs / Tool Schema、Gemini `response_schema`，以及本地 vLLM / SGLang 的 Guided Decoding）采用**受限解码（Constrained Decoding）**：在每个 Token 的采样阶段，通过有限状态机掩码将不符合目标 JSON Schema 语法的候选 Token 概率置零。

将受限解码与 Pydantic v2 `BaseModel` 结合，可以同时生成接口 Schema 并在收到响应后执行跨字段业务校验：

```python
# 生态示例（需安装 openai>=1.60 与 pydantic>=2.0）
from typing import Literal
from openai import OpenAI
from pydantic import BaseModel, Field, model_validator


class SupportTicketExtraction(BaseModel):
    category: Literal["billing", "bug", "feature_request", "other"]
    severity: Literal["low", "medium", "high", "critical"]
    summary: str = Field(description="不超过 50 字的中文问题摘要")
    order_id: str | None = Field(default=None, description="订单号，用户未提供则为 null")
    needs_human_escalation: bool

    @model_validator(mode="after")
    def escalate_critical_billing(self) -> "SupportTicketExtraction":
        # 受限解码只保证 JSON 结构合法，跨字段业务不变量由 Pydantic 校验
        if (
            self.category == "billing"
            and self.severity == "critical"
            and not self.needs_human_escalation
        ):
            raise ValueError("严重账单故障必须开启人工升级 (needs_human_escalation=True)")
        return self


def extract_ticket(client: OpenAI, user_message: str) -> SupportTicketExtraction | None:
    response = client.responses.parse(
        model="gpt-4.1-mini",
        instructions="从用户反馈中提取结构化工单字段。不要编造未提及的订单号。",
        input=user_message,
        text_format=SupportTicketExtraction,
        temperature=0.0,
        max_output_tokens=400,
    )
    # 1. 检查是否因 max_output_tokens 截断
    if response.status == "incomplete":
        raise RuntimeError(f"结构化输出不完整: {response.incomplete_details}")

    # 2. 检查是否触发模型安全拒答（拒答时 output_parsed 为 None）
    for item in response.output:
        for content in getattr(item, "content", []):
            if getattr(content, "type", None) == "refusal":
                return None

    return response.output_parsed
```

使用受限解码时要牢记两类边界：

1. **Schema 合规不代表事实正确**：受限解码只能保证 `order_id` 是字符串或 `null`，无法阻止模型在证据不足时编造订单号。防幻觉需要通过允许 `None`、要求输出原文证据字段，并借助[应用评测与回归验证](04-evaluating-llm-apps.md)在固定数据集上回归度量；
2. **显式处理 `refusal` 与 `incomplete`**：触发安全策略时，接口会返回 `refusal` 内容块而不填充业务结构；未检查就直接解包 `output_parsed` 会在下游引发 `AttributeError`。

## 离线回放 { #_5 }

在单元测试与 CI 中直接请求线上 LLM 接口会带来费用开销、数十秒耗时、网络抖动误报，且无法稳定复现中途断流、长度截断、非法 JSON 与安全拒答等罕见分支。

### 录制脱敏 JSONL 夹具

工程上的通用做法是**离线录制与回放（Record & Replay）**：

1. 开发期抓取脱敏后的真实 SSE 事件序列，按行保存为 JSONL Fixture；
2. 手工补充异常夹具（半路 EOF、`finish_reason="length"`、损坏的 JSON、缺字段、`refusal.delta`）；
3. 用本地回放器驱动流式聚合与结构化解析代码，确定性地验证客户端逻辑。离线回放保障协议与代码正确性，而模型生成质量则交由独立的离线评测集检查。

### 纯标准库双通道聚合器与回放示例

```python
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class StreamResult:
    text: str
    finish_reason: str
    usage: TokenUsage | None
    refusal: str | None = None


class StreamProtocolError(RuntimeError):
    """流式传输中断、远端报错或长度截断异常。"""


class StructuredOutputError(ValueError):
    """结构化 JSON 语法或业务字段校验失败。"""


def parse_jsonl_sse_fixture(lines: Iterable[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        events.append(json.loads(line))
    return events


def consume_stream_events(
    events: Iterable[dict[str, Any]],
    *,
    on_text_delta: Callable[[str], None] | None = None,
) -> StreamResult:
    """双通道流式聚合器：实时回调推送增量文本，同时汇总全文、usage 与终止状态。"""
    text_chunks: list[str] = []
    refusal_chunks: list[str] = []
    finish_reason: str | None = None
    usage: TokenUsage | None = None

    for event in events:
        etype = event.get("type")
        if etype == "text.delta":
            delta = event.get("delta", "")
            if not isinstance(delta, str):
                raise StreamProtocolError("text.delta 字段类型非法")
            text_chunks.append(delta)
            if on_text_delta is not None:
                on_text_delta(delta)
        elif etype == "refusal.delta":
            refusal_chunks.append(str(event.get("delta", "")))
        elif etype == "error":
            raise StreamProtocolError(f"远端流式错误: {event.get('message', 'unknown')}")
        elif etype == "completed":
            finish_reason = str(event.get("finish_reason", "unknown"))
            raw_usage = event.get("usage")
            if isinstance(raw_usage, dict):
                usage = TokenUsage(
                    input_tokens=int(raw_usage.get("input_tokens", 0)),
                    cached_input_tokens=int(raw_usage.get("cached_input_tokens", 0)),
                    output_tokens=int(raw_usage.get("output_tokens", 0)),
                )

    if finish_reason is None:
        raise StreamProtocolError("流式连接在收到 completed 事件前意外中断（EOF）")

    return StreamResult(
        text="".join(text_chunks),
        finish_reason=finish_reason,
        usage=usage,
        refusal="".join(refusal_chunks) or None,
    )


@dataclass(frozen=True)
class TicketRecord:
    category: str
    severity: str
    summary: str


ALLOWED_CATEGORIES = frozenset({"billing", "bug", "other"})
ALLOWED_SEVERITIES = frozenset({"low", "medium", "high", "critical"})


def parse_ticket_result(result: StreamResult) -> TicketRecord | None:
    if result.refusal is not None:
        return None
    if result.finish_reason == "length":
        raise StreamProtocolError("输出达到 max_output_tokens 被截断，拒绝解析半截 JSON")
    if result.finish_reason != "stop":
        raise StreamProtocolError(f"非正常结束状态: {result.finish_reason}")

    try:
        data = json.loads(result.text)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError(f"JSON 语法非法: {exc}") from exc

    if not isinstance(data, dict):
        raise StructuredOutputError("顶层结果必须为 JSON 对象")

    missing = [k for k in ("category", "severity", "summary") if k not in data]
    if missing:
        raise StructuredOutputError(f"缺少必填字段: {missing}")

    category, severity, summary = data["category"], data["severity"], data["summary"]
    if category not in ALLOWED_CATEGORIES:
        raise StructuredOutputError(f"非法分类: {category!r}")
    if severity not in ALLOWED_SEVERITIES:
        raise StructuredOutputError(f"非法严重级别: {severity!r}")
    if not isinstance(summary, str) or not summary.strip():
        raise StructuredOutputError("summary 必须为非空字符串")

    return TicketRecord(category=category, severity=severity, summary=summary.strip())


fixtures: list[tuple[str, str]] = [
    (
        "正常流式 JSON",
        """
        {"type": "text.delta", "delta": "{\\"category\\": \\"billing\\","}
        {"type": "text.delta", "delta": " \\"severity\\": \\"high\\", \\"summary\\": \\"重复扣款\\"}"}
        {"type": "completed", "finish_reason": "stop", "usage": {"input_tokens": 520, "cached_input_tokens": 400, "output_tokens": 28}}
        """,
    ),
    (
        "长度截断",
        """
        {"type": "text.delta", "delta": "{\\"category\\": \\"bug\\", \\"severity\\": \\"hi"}
        {"type": "completed", "finish_reason": "length", "usage": {"input_tokens": 300, "cached_input_tokens": 0, "output_tokens": 16}}
        """,
    ),
    (
        "中途断流 EOF",
        """
        {"type": "text.delta", "delta": "{\\"category\\": \\"other\\""}
        """,
    ),
    (
        "缺少必填字段",
        """
        {"type": "text.delta", "delta": "{\\"category\\": \\"bug\\", \\"severity\\": \\"low\\"}"}
        {"type": "completed", "finish_reason": "stop"}
        """,
    ),
    (
        "模型安全拒答",
        """
        {"type": "refusal.delta", "delta": "无法处理涉及个人隐私泄露的请求。"}
        {"type": "completed", "finish_reason": "stop"}
        """,
    ),
]

for name, raw_jsonl in fixtures:
    try:
        chunks: list[str] = []
        stream_res = consume_stream_events(
            parse_jsonl_sse_fixture(raw_jsonl.splitlines()),
            on_text_delta=chunks.append,
        )
        record = parse_ticket_result(stream_res)
        print(f"[{name}] chunks={len(chunks)} record={record} refusal={stream_res.refusal}")
    except (StreamProtocolError, StructuredOutputError) as exc:
        print(f"[{name}] {type(exc).__name__}: {exc}")
```

输出：

```text
[正常流式 JSON] chunks=2 record=TicketRecord(category='billing', severity='high', summary='重复扣款') refusal=None
[长度截断] StreamProtocolError: 输出达到 max_output_tokens 被截断，拒绝解析半截 JSON
[中途断流 EOF] StreamProtocolError: 流式连接在收到 completed 事件前意外中断（EOF）
[缺少必填字段] StructuredOutputError: 缺少必填字段: ['summary']
[模型安全拒答] chunks=0 record=None refusal=无法处理涉及个人隐私泄露的请求。
```

## 习题 { #_6 }

??? question "习题 1：设计支持 Prompt Cache 前缀复用的消息组装函数"

    编写纯标准库函数 `build_cached_messages(system_rules, few_shot_examples, user_query, current_iso_time)` 与前缀指纹函数 `prefix_fingerprint(messages)`，要求：

    1. 返回 `list[dict[str, str]]` 格式的消息列表；
    2. 跨请求不变的 `system_rules` 与 `few_shot_examples` 位于最前部，`current_iso_time` 只追加在最后一条 `user` 消息末尾；
    3. 对比两次不同时间、不同提问构造出的消息，验证静态前缀的 SHA-256 指纹完全一致且时间戳未污染 `developer` 指令。

    ??? note "参考解答"

        将所有易变字段推到最后一条 `user` 消息末尾，保证前部 `developer` 指令与 Few-shot 示例逐字节一致：

        ```python
        import hashlib
        import json


        def build_cached_messages(
            system_rules: str,
            few_shot_examples: list[tuple[str, str]],
            user_query: str,
            current_iso_time: str,
        ) -> list[dict[str, str]]:
            messages: list[dict[str, str]] = [
                {"role": "developer", "content": system_rules.strip()},
            ]
            for example_user, example_assistant in few_shot_examples:
                messages.append({"role": "user", "content": example_user})
                messages.append({"role": "assistant", "content": example_assistant})

            messages.append(
                {
                    "role": "user",
                    "content": f"{user_query.strip()}\n\n[metadata]\ncurrent_time={current_iso_time}",
                }
            )
            return messages


        def prefix_fingerprint(messages: list[dict[str, str]]) -> str:
            static_prefix = json.dumps(messages[:-1], ensure_ascii=False, sort_keys=True)
            return hashlib.sha256(static_prefix.encode("utf-8")).hexdigest()


        rules = "你是客服意图分类器，只输出合法 JSON。"
        shots = [
            ("我要退货", '{"intent": "refund"}'),
            ("快递三天没更新", '{"intent": "logistics"}'),
        ]

        req_a = build_cached_messages(rules, shots, "发票抬头写错了", "2026-12-01T09:00:00Z")
        req_b = build_cached_messages(rules, shots, "怎么修改收货地址", "2026-12-01T10:30:00Z")

        fp_a, fp_b = prefix_fingerprint(req_a), prefix_fingerprint(req_b)
        print("前缀指纹一致:", fp_a == fp_b)
        print("前缀指纹前 12 位:", fp_a[:12])
        print("首条含日期:", "2026-12-01" in req_a[0]["content"])
        print("末条消息:", repr(req_a[-1]["content"]))
        ```

        输出：

        ```text
        前缀指纹一致: True
        前缀指纹前 12 位: 95d6d4ba0b6a
        首条含日期: False
        末条消息: '发票抬头写错了\n\n[metadata]\ncurrent_time=2026-12-01T09:00:00Z'
        ```

??? question "习题 2：解析原始 SSE 文本流（`data:` 拼接、心跳注释与 `[DONE]`）"

    真实 HTTP SSE 响应（`text/event-stream`）包含 `event:`、`data:`、以 `:` 开头的心跳注释行（如 `: keep-alive`）以及作为事件边界的空行。用纯标准库实现生成器 `iter_sse_json_events(raw_lines)`：

    1. 忽略心跳注释行与多余空行；
    2. 按 WHATWG SSE 规范剥离 `data:` 后的至多一个前导空格，并将同一事件块内的多行 `data:` 用 `\n` 拼接；
    3. 遇到 `data: [DONE]` 时立即停止迭代，不再消费后续行；
    4. 将其余 `data` 载荷解析为 JSON 字典后 `yield`。

    ??? note "参考解答"

        ```python
        import json
        from collections.abc import Iterable, Iterator
        from typing import Any


        def iter_sse_json_events(raw_lines: Iterable[str]) -> Iterator[dict[str, Any]]:
            data_lines: list[str] = []

            def flush() -> dict[str, Any] | None:
                if not data_lines:
                    return None
                payload = "\n".join(data_lines).strip()
                data_lines.clear()
                if payload == "[DONE]":
                    return {"__done__": True}
                return json.loads(payload)

            for raw in raw_lines:
                line = raw.rstrip("\r\n")
                if line == "":
                    event = flush()
                    if event is not None:
                        if event.get("__done__"):
                            return
                        yield event
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    value = line[5:]
                    if value.startswith(" "):
                        value = value[1:]
                    data_lines.append(value)

            tail = flush()
            if tail is not None and not tail.get("__done__"):
                yield tail


        sample_sse = [
            ": keep-alive",
            "",
            "event: message",
            'data: {"type": "text.delta", "delta": "你好"}',
            "",
            "event: message",
            'data: {"type": "text.delta",',
            'data:  "delta": "，世界"}',
            "",
            "data: [DONE]",
            "",
            'data: {"type": "should_not_be_read"}',
        ]

        parsed = list(iter_sse_json_events(sample_sse))
        print("事件数:", len(parsed))
        for item in parsed:
            print(item)
        ```

        输出：

        ```text
        事件数: 2
        {'type': 'text.delta', 'delta': '你好'}
        {'type': 'text.delta', 'delta': '，世界'}
        ```

??? question "习题 3：为重试机制加入基于 `time.monotonic()` 的总耗时预算"

    单次超时与最大重试次数叠加退避等待后，整体响应仍可能超出上游网关 SLA。编写纯标准库函数 `call_with_deadline(fn, *, deadline_seconds, max_retries, base_delay)`：

    1. 使用单调时钟 `time.monotonic()` 计算绝对截止时间（不受系统时间校时回拨影响）；
    2. 每次可重试异常发生后，如果退避等待时长已大于等于剩余预算，不再空等，直接重新抛出异常；
    3. 成功时返回 `(result, attempt_count)` 便于记录监控指标。

    ??? note "参考解答"

        ```python
        import time
        from collections.abc import Callable
        from typing import TypeVar

        T = TypeVar("T")


        def call_with_deadline(
            fn: Callable[[], T],
            *,
            deadline_seconds: float,
            max_retries: int = 3,
            base_delay: float = 0.05,
            retryable_types: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError),
        ) -> tuple[T, int]:
            deadline = time.monotonic() + deadline_seconds
            attempts = 0

            while True:
                attempts += 1
                try:
                    return fn(), attempts
                except retryable_types:
                    if attempts > max_retries:
                        raise
                    delay = base_delay * (2 ** (attempts - 1))
                    remaining = deadline - time.monotonic()
                    if remaining <= delay:
                        raise
                    time.sleep(delay)


        def demo_deadline() -> None:
            # 场景 1：预算充足，第 2 次成功
            count_ok = 0

            def succeed_on_second() -> str:
                nonlocal count_ok
                count_ok += 1
                if count_ok == 1:
                    raise TimeoutError("transient timeout")
                return "ready"

            val, used = call_with_deadline(
                succeed_on_second, deadline_seconds=0.5, max_retries=3, base_delay=0.01
            )
            print("预算充足:", val, "尝试次数:", used)

            # 场景 2：总预算 0.02s 小于首次退避 0.05s，第 1 次失败即放弃
            count_tight = 0

            def always_timeout() -> str:
                nonlocal count_tight
                count_tight += 1
                raise TimeoutError("backend down")

            try:
                call_with_deadline(
                    always_timeout, deadline_seconds=0.02, max_retries=5, base_delay=0.05
                )
            except TimeoutError as err:
                print("预算熔断:", err, "尝试次数:", count_tight)


        demo_deadline()
        ```

        输出：

        ```text
        预算充足: ready 尝试次数: 2
        预算熔断: backend down 尝试次数: 1
        ```

## 参考资料

- [OpenAI 官方文档：Structured Model Outputs](https://platform.openai.com/docs/guides/structured-outputs)
- [OpenAI 官方文档：API Reference（Responses API）](https://platform.openai.com/docs/api-reference)
- [Anthropic 官方文档：Prompt Caching 与 Streaming](https://docs.anthropic.com/en/docs/build-with-claude/prompt-caching)
- [Pydantic v2 官方文档：Validators](https://docs.pydantic.dev/latest/concepts/validators/)
- [WHATWG 规范：Server-Sent Events](https://html.spec.whatwg.org/multipage/server-sent-events.html)
- [Python 官方文档：`asyncio` 与 `typing.Protocol`](https://docs.python.org/3/library/asyncio.html)
