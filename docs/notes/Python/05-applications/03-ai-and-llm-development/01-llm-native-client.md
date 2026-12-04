# LLM 原生客户端、流式输出与结构化解析

把大语言模型（LLM）接入生产系统的第一步，不是急着引入动辄几十个子包的“全家桶 Agent 框架”，而是像对待数据库或支付网关一样，先打牢**底层客户端协议、容错边界、流式消费与强类型结构化解析**。

本篇聚焦现代 Python（3.12–3.14+）在生产环境直连 LLM API 的核心工程实践：为什么推荐“先用官方 SDK / 原生协议”、如何设计消息与 Prompt Cache 结构、怎样划分可重试与不可重试错误、如何安全聚合 SSE 流式事件、如何用 JSON Schema / Pydantic v2 受限解码替代脆弱的正则提取，以及如何用 JSONL 录制回放在 CI 中实现**零 API 费用**的确定性测试。

```mermaid
flowchart LR
    App["业务服务层"] --> Gateway["薄封装 LLM Gateway\n并发限流 + 超时/重试 + 观测日志"]
    Gateway --> SDK["官方 SDK / 原生 HTTP+SSE"]
    SDK --> Stream["流式增量事件\ntext.delta / usage / completed"]
    Stream --> UI["实时推送前端\n降低 TTFT"]
    Stream --> Agg["服务端全量聚合\n校验 finish_reason & 结构化 Schema"]
```

---

## 为什么提倡“先用官方 SDK / 原生协议，慎用重度胶水框架”

早期 LLM 生态涌现了大量以“三行代码搭一个链（Chain）”为卖点的重度抽象框架。但当应用真正进入生产迭代后，团队往往会在调试与性能优化阶段遭遇严重阻力。现代 LLM 应用工程（包括 Anthropic、OpenAI 等官方工程指南）普遍推崇**“官方 SDK + 极薄的自研业务封装（Thin Wrapper）”**起步，只有在确有必要时才局部引入经过验证的组件。

| 评估维度 | 官方 SDK / 原生协议 + 薄封装 | 重度胶水抽象框架 |
| :--- | :--- | :--- |
| **Prompt 可见性** | 每一条 `system` / `user` 消息都在你自己的代码里清晰可见，方便版本化与 Diff 审查 | 框架常在内部拼接隐藏的系统提示词或格式模板，改动模型行为时难以定位源头 |
| **Token 与成本核算** | 直接读取接口返回的原始 `usage`（输入、缓存命中、输出、推理 Token），账目精确 | 多层隐式中间调用（如自动改写查询、自动重试）容易导致隐性 Token 翻倍 |
| **重试与超时边界** | 自己掌控 `timeout`、最大重试次数、并发信号量与降级策略，防止雪崩 | 内部多层重试与 SDK 自带重试叠加（如 `3 × 3 = 9` 次），触发级联超时 |
| **流式事件与错误堆栈** | 异常直接指向 HTTP 状态码与业务行号；SSE 增量事件可逐帧精细处理 | 报错穿越十几层包装类和动态回调，堆栈冗长，流式状态难以透传给前端 |
| **协议演进速度** | 新特性（Structured Outputs、Prompt Caching、原生工具并发调用）发布当天即可使用 | 需要等待框架适配版本，且框架自身大版本破坏性升级频发 |

!!! tip "如何优雅支持多模型厂商切换？"
    很多人选用重度框架的唯一理由是“怕被单一厂商锁定”。其实用标准库 `typing.Protocol` 定义一个 20 行的内部 `LLMClient` 接口（只暴露 `complete`、`stream`、`parse_structured` 三个方法），再分别用 OpenAI、Anthropic 或兼容 OpenAI 协议的网关 SDK 实现适配器，既能随时切换底层模型，又保持 100% 透明与零黑盒。

---

## 对话消息契约、推理参数与 Prompt Cache 设计

### 消息角色契约与指令层级（Instruction Hierarchy）

现代推理接口将一次请求建模为有序的消息列表（`messages` / `input`），不同角色（`role`）在模型训练阶段被赋予了严格的**信任优先级**：

| 消息角色 | 语义与信任边界 | 工程实践要点 |
| :--- | :--- | :--- |
| **`system` / `developer`** | 最高优先级的开发者指令：定义角色、业务规则、输出格式与安全红线 | 保持简洁无歧义；**绝对不要把未经清洗的用户输入直接拼接进 `system`/`developer` 指令** |
| **`user`** | 终端用户的实时输入或外部检索到的上下文素材 | 视为**不可信输入**；引用外部文档时用显式标签（如 `<context>...</context>`）包裹隔离 |
| **`assistant`** | 模型历史回复（可能包含文本与 `tool_calls` 意图） | 多轮对话回传时保持原样；若做 Few-shot 示例，需保证示例格式与期望输出 100% 一致 |
| **`tool`** | 应用层执行工具后回传的确定性结果，必须绑定对应的 `tool_call_id` | 工具返回的外部网页/文档数据仍属**不可信数据**，需防范间接提示词注入 |

### 关键采样与生成参数选型

模型输出本质上是在词表概率分布上采样，不同业务场景必须显式配置推理参数，而不是全部留空依赖默认值：

| 参数 | 作用机制 | 信息抽取 / 分类 / 代码 | 通用问答 / 摘要 | 创意文案 / 头脑风暴 |
| :--- | :--- | :--- | :--- | :--- |
| **`temperature`** | 控制概率分布平滑度；越接近 `0` 越偏向最高概率词 | `0.0` ~ `0.2` | `0.2` ~ `0.5` | `0.7` ~ `1.0` |
| **`top_p`** | 核采样（Nucleus Sampling），仅从累积概率前 `p` 的候选中采样 | 保持默认（通常 `1.0`） | 保持默认 | 与 `temperature` **二选一调节**，不要同时乱调 |
| **`max_output_tokens`** | 单次回复最大生成 Token 上限（防失控输出与计费暴走） | **生产必设！**按业务上限留 20% 余量 | **生产必设** | **生产必设** |
| **`seed`** | 固定随机数种子（尽力而为确定性，不保证 100% 逐字一致） | 回归测试与实验复现建议开启 | 按需开启 | 通常不设 |

!!! warning "推理模型（Reasoning Models）的参数差异"
    部分主打深度推理的模型系列会固定内部采样策略，传入非默认 `temperature` 可能直接返回 `400 BadRequest`，且其 `max_output_tokens` 通常同时包含“隐藏思考 Token（Reasoning Tokens）”与“最终可见回答 Token”。如果把预算设得过小（例如 `128`），模型可能把全部额度花在内部思考上导致可见文本为空。务必查阅目标模型文档并留足预算。

### 上下文窗口、Token 估算与 Prompt Cache 命中技巧

上下文窗口（Context Window）限制的是**输入 Token + 输出 Token 的总和**。中文字符在不同分词器下通常约占 `1.2 ~ 2.0` 个 Token，英文约 `1 词 ≈ 1.3 Token`，代码与 JSON 符号密度较高。在上线前可用对应分词库（如 `tiktoken`）或保守估算函数做前置预算检查，防止请求发到远端才触发超长报错。

更关键的成本与首字延迟优化手段是 **Prompt Caching（前缀 KV 缓存）**。主流模型服务端会自动或按标记缓存请求**前缀完全一致**的 KV 状态，缓存命中后输入费用通常直降 50%–90%，且大幅缩短预填充（Prefill）耗时。要稳定命中前缀缓存，必须遵守**“静态前置、动态后置”**的拼接顺序：

```text
[1. 静态前缀 - 跨请求完全不变]  system/developer 指令 + 固定工具 Schema 列表 + 固定 Few-shot 示例
[2. 半静态中段 - 会话内不变]     当前长文档/知识库背景资料
[3. 动态尾部 - 每轮变化]         当前时间戳、用户最新提问、动态检索片段
```

!!! warning "一个价值数千元的常见反模式"
    千万不要在 `system` 提示词第一行写入 `当前时间：{datetime.now()}` 或 `请求 ID：{uuid4()}`！哪怕只改动了前缀里的 1 个字符，都会导致整段上万 Token 的前缀缓存 **100% 失效**。动态时间戳、用户 ID 等信息应统一放在最后一条 `user` 消息的末尾。

---

## 生产级同步/异步调用与容错边界

调用 LLM API 本质上是对高延迟、存在速率配额（RPM / TPM）的远程 HTTP 服务发起网络请求。生产代码里最致命的事故往往不是“没写重试”，而是**“对不该重试的错误疯狂重试”**或**“无并发上限瞬间打爆配额引发雪崩”**。

### 错误分类决策矩阵

| 错误类型 | 典型 HTTP 状态码 / 异常 | 是否重试 | 正确处理策略 |
| :--- | :--- | :--- | :--- |
| **速率限制** | `429 Too Many Requests` | **是** | 优先遵循响应头 `Retry-After`；否则指数退避 + 随机抖动（Full Jitter） |
| **服务端瞬态故障** | `500` / `502` / `503` / `504` / `529 Overloaded` | **是** | 指数退避 + 随机抖动；连续失败达到阈值时切换备用模型/熔断 |
| **网络超时 / 断连** | `TimeoutError` / `APIConnectionError` | **是（限次）** | 注意设置单次超时与总耗时上限，避免长尾请求拖死工作线程 |
| **请求参数错误** | `400 Bad Request` / `422 Unprocessable` | **绝不重试！** | 立即快速失败（Fail Fast），记录完整请求元数据与错误详情 |
| **上下文超长** | `400 context_length_exceeded` | **绝不重试原请求！** | 立即拦截，交由上层执行上下文裁剪/摘要压缩后再重新发起 |
| **鉴权与权限异常** | `401 Unauthorized` / `403 Forbidden` | **绝不重试！** | 立即失败并触发告警（API Key 失效、余额不足或模型无权限） |
| **内容安全拦截** | 厂商特定 `content_filter` / `refusal` | **绝不盲目重试** | 按业务策略返回友好拒答提示并审计日志 |

### 官方 SDK 生态调用示例（异步 + 超时关闭内部盲重试）

以下示例展示使用现代 `openai` Python SDK（生态示例，需安装 `openai` 与 `pydantic`）初始化异步客户端的推荐方式：显式设置超时，将重试策略收口到你可控的网关层（或明确掌控 SDK 的 `max_retries`），配合 `asyncio.Semaphore` 控制并发度：

```python
# 生态示例（需安装 openai>=1.60）
import asyncio
import os
from openai import AsyncOpenAI


async def call_openai_once(prompt: str, sem: asyncio.Semaphore) -> str:
    # 将超时显式收紧；若在外层自建统一网关重试，可将 max_retries=0 避免双重重试放大
    client = AsyncOpenAI(
        api_key=os.environ["OPENAI_API_KEY"],
        timeout=30.0,
        max_retries=0,
    )
    async with sem:
        response = await client.responses.create(
            model="gpt-4.1-mini",
            instructions="你是严谨的后端架构师，请用不超过 3 句话回答。",
            input=prompt,
            temperature=0.2,
            max_output_tokens=300,
        )
        return response.output_text
```

### 纯标准库可运行验证：带错误分类、`Retry-After` 退避与并发限流的异步网关

下面这段**纯 Python 标准库代码可直接运行**，完整实现了生产级 LLM 调用边界的核心控制逻辑：错误白名单重试、优先遵循 `Retry-After`、带抖动指数退避、`asyncio.Semaphore` 并发闸门，以及对 `400`/`401` 不可重试错误的立即熔断：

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
    """严格区分瞬态故障与确定性客户端错误，杜绝无效重试。"""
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
    """优先尊重服务端 Retry-After，否则使用 Full Jitter 指数退避防惊群。"""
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
        last_exc: BaseException | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with self._sem:
                    return await asyncio.wait_for(fn(), timeout=self._per_call_timeout)
            except BaseException as exc:
                if isinstance(exc, asyncio.CancelledError):
                    raise
                if not is_retryable(exc) or attempt == self._max_retries:
                    raise
                last_exc = exc
                retry_after = exc.retry_after if isinstance(exc, LLMAPIError) else None
                delay = compute_backoff_delay(
                    attempt,
                    base_delay=self._base_delay,
                    retry_after=retry_after,
                    rng=self._rng,
                )
                await asyncio.sleep(delay)
        assert last_exc is not None
        raise last_exc


async def _verify_gateway() -> None:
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

    result = await gateway.execute(flaky_call)
    assert result == "ok-after-retry"
    assert attempts == 3

    # 场景 2：400 ContextLengthExceeded 必须零重试、立即失败
    bad_attempts = 0

    async def context_too_long() -> str:
        nonlocal bad_attempts
        bad_attempts += 1
        raise LLMAPIError(400, "context_length_exceeded", "Prompt exceeds 128k tokens")

    try:
        await gateway.execute(context_too_long)
    except LLMAPIError as exc:
        assert exc.status_code == 400
        assert bad_attempts == 1  # 绝不重试！
    else:
        raise AssertionError("应当抛出 400 异常")

    # 场景 3：验证 asyncio.Semaphore 并发上限（5 个并发任务同时最多运行 2 个）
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
    assert outputs == [0, 1, 2, 3, 4]
    assert peak_active <= 2
    print("异步容错网关验证通过：峰值并发 =", peak_active)


asyncio.run(_verify_gateway())
```

---

## 流式输出（Streaming）与增量事件聚合

如果一次问答要生成 800 个 Token，等待整段响应生成完毕才返回可能需要 10–15 秒，用户界面会长时间假死。通过 **SSE（Server-Sent Events，`Content-Type: text/event-stream`）** 开启流式输出后，模型每吐出几个 Token 就立即发出一帧增量事件（Delta），可将用户感知的**首字延迟（TTFT, Time to First Token）**压低到 300–800 毫秒。

### 生产级流式处理的“双通道”架构

流式输出最容易写漏的不是“把每个分片打印出来”，而是服务端必须在**实时转发分片给前端的同时，可靠地完成全量聚合与异常收尾**：

1. **实时通道（低延迟展示）**：收到 `text.delta` 事件后立即 `yield` 或写入 SSE 响应流，让前端逐字渲染。
2. **聚合与审计通道（数据完整性）**：
   - 使用 `list[str]` 收集所有文本分片，结束时一次性 `"".join(parts)`（避免在循环中用 `text += delta` 反复拷贝长字符串）；
   - 捕获 `completed` / `usage` 事件，提取 `input_tokens`、`cached_input_tokens`、`output_tokens` 与 `finish_reason`；
   - **严查截断与中途断流**：
     - 如果 `finish_reason == "length"`（或 `status == "incomplete"`），说明输出被 `max_output_tokens` 硬生生腰斩，**此时 JSON 必然不完整、结论可能缺失**，绝不能当作正常完成入库！
     - 如果 HTTP 流在未收到终止事件（`completed` / `[DONE]`）前就意外 EOF，必须标记为 `StreamInterruptedError`，防止把半截残缺回答缓存给后续用户。

```mermaid
sequenceDiagram
    participant Client as 前端 / 调用方
    participant Server as Python 服务端聚合器
    participant LLM as LLM SSE 接口

    Server->>LLM: POST stream=true (含 include_usage)
    loop 每个 SSE 事件帧
        LLM-->>Server: event: text.delta {"delta": "根据..."}
        Server-->>Client: 立即转发增量文本 (低 TTFT)
        Server->>Server: 追加到 chunks 缓冲
    end
    alt 正常结束
        LLM-->>Server: event: completed {"finish_reason": "stop", "usage": {...}}
        Server->>Server: join 全文 + 记录 usage + 落库
        Server-->>Client: 发送结束标记
    else 达到长度上限
        LLM-->>Server: event: completed {"finish_reason": "length", ...}
        Server->>Server: 标记 truncated=True，禁止当作完整 JSON 解析
        Server-->>Client: 发送截断告警事件
    else 服务端报错或中途断流
        LLM-->>Server: event: error 或 连接提前 EOF
        Server->>Server: 抛出 StreamError，不写入脏缓存
        Server-->>Client: 发送错误提示事件
    end
```

---

## 结构化输出（Structured Outputs）：告别正则抠 JSON

当你希望大模型返回一份可以直接写入数据库、驱动前端表单或触发下游 API 的结构化数据（如工单分类、合同实体抽取、审核结论）时，历史上最常见也最脆弱的做法是**“在 Prompt 里求模型只输出 JSON”**。

### 为什么“Prompt 祈祷法”在生产环境必然翻车

即使你在 Prompt 中用全大写加三个感叹号强调“只返回合法 JSON，不要任何解释”，大模型依然会在意想不到的时刻产出：
- 包裹了 Markdown 围栏 `` ```json ... ``` `` 或前后附带一句 `"好的，这是为您提取的结果："`；
- 字段类型漂移（把数字 `42` 输出成 `"42"`，把数组输出成单个字符串）；
- 编造 Schema 里根本不存在的字段，或者漏掉必填字段；
- 在字符串内部出现未转义的双引号导致 `json.loads` 崩溃。

### 强约束方案：JSON Schema 受限解码 + Pydantic v2 语义校验

现代主流模型 API（如 OpenAI Structured Outputs、Anthropic Tool/Structured Outputs、Gemini `response_schema` 以及本地 vLLM/SGLang 的 Guided Decoding）底层引入了 **Constrained Decoding（受限解码 / 有限状态机掩码）**：在生成每一个 Token 的采样阶段，推理引擎直接把所有违反 JSON Schema 语法的 Token 概率置为 `0`。

这带来两个决定性优势：
1. **语法与结构 100% 合规**：只要未触发长度截断或内容拒答，返回的文本保证严格符合目标 JSON Schema；
2. **与 Pydantic v2 无缝衔接**：你只需用熟悉的 Python 类型定义 `BaseModel`，即可同时完成“向模型生成严格 Schema”和“收到响应后执行二次业务语义校验”。

```python
# 生态示例（需安装 openai>=1.60 与 pydantic>=2.0）
from typing import Literal
from openai import OpenAI
from pydantic import BaseModel, Field, model_validator


class SupportTicketExtraction(BaseModel):
    category: Literal["billing", "bug", "feature_request", "other"]
    severity: Literal["low", "medium", "high", "critical"]
    summary: str = Field(description="不超过 50 字的中文问题摘要")
    order_id: str | None = Field(default=None, description="订单号，若用户未提供则为 null")
    needs_human_escalation: bool

    @model_validator(mode="after")
    def escalate_critical_billing(self) -> "SupportTicketExtraction":
        # 受限解码只保证 JSON 结构合法，跨字段业务不变量仍需 Pydantic 兜底校验！
        if self.category == "billing" and self.severity == "critical" and not self.needs_human_escalation:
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
    # 生产必查 1：是否被 max_output_tokens 截断
    if response.status == "incomplete":
        raise RuntimeError(f"结构化输出不完整: {response.incomplete_details}")

    # 生产必查 2：显式检查模型是否触发安全拒答（Refusal）
    for item in response.output:
        for content in getattr(item, "content", []):
            if getattr(content, "type", None) == "refusal":
                # 拒答时 parsed 为 None，必须走专门的业务拒答分支而非盲目解包
                return None

    return response.output_parsed
```

!!! warning "受限解码不是银弹：牢记两条盲区"
    1. **Schema 合规 ≠ 事实正确**：受限解码只能保证 `order_id` 是个字符串或 `null`，但不能阻止模型在证据不足时编造一个 `"ORD-99999"`。防幻觉需要通过允许 `None`、增加 `evidence_quote` 引文归因字段以及在评测集上做回归验证（见第 4 篇）来解决。
    2. **必须显式处理 `refusal` 与 `incomplete`**：当用户输入触及模型安全策略时，API 会通过专门的 `refusal` 字段说明拒绝原因而不填业务 Schema；如果不检查就直接取 `.output_parsed`，下游会立刻触发 `AttributeError` 或 `NoneType` 崩溃。

---

## 零成本可复现的离线录制/回放测试

如果在单元测试或 CI 流水线里直接请求线上 LLM 接口，会同时遭遇四个痛点：烧 API 费用、单测耗时动辄几十秒、外部网络抖动导致 CI 随机变红、以及**无法稳定复现“中途断流”“长度截断”“非法 JSON”“安全拒答”等罕见边界分支**。

工程上的标准解法是**离线录制/回放（Record & Replay）**：
1. 在开发期抓取几条真实请求返回并脱敏后的 SSE 事件流，保存为按行存储的 **JSONL Fixture**（每行一个 JSON 事件对象）；
2. 手工构造若干“灾难夹具”（如半路截断流、`finish_reason="length"`、损坏的 JSON 文本、模型 `refusal` 事件、缺失关键业务字段）；
3. 在 `pytest` 中用零网络、零费用的本地流式回放器驱动你的聚合器与结构化解析器，确保每一条异常分支都在毫秒级 CI 中得到 100% 覆盖。

下面的**纯标准库完整示例可直接运行**，展示了如何把流式 SSE 增量聚合器、结构化语义验证器与 JSONL 离线回放测试融为一体：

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
    """流式传输中断、服务端报错或长度截断异常。"""


class StructuredOutputError(ValueError):
    """结构化 JSON 语法或业务 Schema 校验失败。"""


def parse_jsonl_sse_fixture(lines: Iterable[str]) -> list[dict[str, Any]]:
    """从脱敏后的 JSONL 录制文本中加载事件序列。"""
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
    """
    双通道流式聚合器：
    - 实时通过 on_text_delta 回调推送文本增量给前端；
    - 同时在服务端完整聚合文本、提取 usage、检测 refusal / error / 截断与提前断流。
    """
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
    """对流式聚合结果执行截断检查、拒答分流、JSON 解析与字段语义验证。"""
    if result.refusal is not None:
        return None  # 显式拒答分支
    if result.finish_reason == "length":
        raise StreamProtocolError("输出因达到 max_output_tokens 被截断，拒绝解析半截 JSON")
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

    category = data["category"]
    severity = data["severity"]
    summary = data["summary"]
    if category not in ALLOWED_CATEGORIES:
        raise StructuredOutputError(f"非法分类: {category!r}")
    if severity not in ALLOWED_SEVERITIES:
        raise StructuredOutputError(f"非法严重级别: {severity!r}")
    if not isinstance(summary, str) or not summary.strip():
        raise StructuredOutputError("summary 必须为非空字符串")

    return TicketRecord(category=category, severity=severity, summary=summary.strip())


# ================= 零成本离线回放测试套件 =================

# 夹具 1：正常流式 JSON 输出
FIXTURE_OK = """
{"type": "text.delta", "delta": "{\\"category\\": \\"billing\\","}
{"type": "text.delta", "delta": " \\"severity\\": \\"high\\", \\"summary\\": \\"重复扣款\\"}"}
{"type": "completed", "finish_reason": "stop", "usage": {"input_tokens": 520, "cached_input_tokens": 400, "output_tokens": 28}}
""".splitlines()

pushed_chunks: list[str] = []
res_ok = consume_stream_events(parse_jsonl_sse_fixture(FIXTURE_OK), on_text_delta=pushed_chunks.append)
ticket = parse_ticket_result(res_ok)
assert len(pushed_chunks) == 2
assert ticket == TicketRecord(category="billing", severity="high", summary="重复扣款")
assert res_ok.usage == TokenUsage(input_tokens=520, cached_input_tokens=400, output_tokens=28)

# 夹具 2：触发 max_output_tokens 长度截断
FIXTURE_TRUNCATED = """
{"type": "text.delta", "delta": "{\\"category\\": \\"bug\\", \\"severity\\": \\"hi"}
{"type": "completed", "finish_reason": "length", "usage": {"input_tokens": 300, "cached_input_tokens": 0, "output_tokens": 16}}
""".splitlines()

res_trunc = consume_stream_events(parse_jsonl_sse_fixture(FIXTURE_TRUNCATED))
try:
    parse_ticket_result(res_trunc)
except StreamProtocolError as exc:
    assert "截断" in str(exc)
else:
    raise AssertionError("长度截断必须报错")

# 夹具 3：中途连接意外断流（无 completed 事件）
FIXTURE_EOF = """
{"type": "text.delta", "delta": "{\\"category\\": \\"other\\""}
""".splitlines()

try:
    consume_stream_events(parse_jsonl_sse_fixture(FIXTURE_EOF))
except StreamProtocolError as exc:
    assert "EOF" in str(exc)
else:
    raise AssertionError("中途断流必须报错")

# 夹具 4：缺少必填字段 & 模型安全拒答
FIXTURE_MISSING = """
{"type": "text.delta", "delta": "{\\"category\\": \\"bug\\", \\"severity\\": \\"low\\"}"}
{"type": "completed", "finish_reason": "stop"}
""".splitlines()

try:
    parse_ticket_result(consume_stream_events(parse_jsonl_sse_fixture(FIXTURE_MISSING)))
except StructuredOutputError as exc:
    assert "summary" in str(exc)
else:
    raise AssertionError("缺失字段必须报错")

FIXTURE_REFUSAL = """
{"type": "refusal.delta", "delta": "无法处理涉及个人隐私泄露的请求。"}
{"type": "completed", "finish_reason": "stop"}
""".splitlines()

res_refusal = consume_stream_events(parse_jsonl_sse_fixture(FIXTURE_REFUSAL))
assert parse_ticket_result(res_refusal) is None
assert "隐私" in (res_refusal.refusal or "")
print("离线 JSONL 回放 5 大分支验证全部通过！")
```

---

## 练习与实战

### 练习 1：设计支持 Prompt Cache 最大化的消息组装函数

编写一个纯标准库函数 `build_cached_messages(system_rules, few_shot_examples, user_query, current_iso_time)`，要求：
1. 返回符合对话协议的 `list[dict[str, str]]`；
2. 保证跨请求不变的 `system_rules` 与 `few_shot_examples` 位于消息列表最前部（严格静态前缀），且 `current_iso_time` 只放在最后一条 `user` 消息的末尾，确保不同时刻、不同用户的请求拥有完全一致的前缀字节序列化哈希；
3. 编写断言验证两次不同时间、不同问题的请求，其除最后一条消息外的前缀 JSON 完全相等。

??? success "点击查看答案与解析"

    核心设计原则是**将所有易变字段（时间戳、请求 ID、用户动态提问）严格压到消息列表的最末端**，确保前部 `system` + `few_shot_examples` 的序列化文本在跨请求时逐字节一致，从而稳定触发服务端的 KV 前缀缓存。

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

        # 动态信息全部放在最后一条 user 消息中，不污染静态前缀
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

    assert prefix_fingerprint(req_a) == prefix_fingerprint(req_b)
    assert "2026-12-01" not in req_a[0]["content"]
    assert "current_time=2026-12-01T09:00:00Z" in req_a[-1]["content"]
    print("练习 1 验证通过：静态前缀 SHA-256 命中一致")
    ```

### 练习 2：解析原始 SSE 文本流（`data: ...` 与 `[DONE]`）

真实 HTTP SSE 响应并不是干净的 JSONL，而是包含 `event:`、`data:`、`id:`、注释行（`: keep-alive`）和空行分隔符的文本协议（`text/event-stream`）。请用纯标准库编写一个生成器 `iter_sse_json_events(raw_lines)`：
1. 忽略以 `:` 开头的心跳注释行和空行；
2. 拼接同一个事件块内的多行 `data:` 字段（按 SSE 规范用 `\n` 连接）；
3. 遇到 `data: [DONE]` 时正常终止迭代；
4. 将其余 `data` 载荷解析为 JSON 字典并 `yield` 出去。

??? success "点击查看答案与解析"

    实现 SSE 解析器时容易忽略两点：一是服务端常发送 `: ping` 心跳保持长连接不被反向代理断开；二是按照 WHATWG SSE 规范，一个事件块以**空行**作为提交边界，块内可包含多行 `data:`（需用 `\n` 拼接）。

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
                # SSE 心跳或注释行，直接跳过
                continue
            if line.startswith("data:"):
                # 按规范去掉 "data:" 后最多一个前导空格
                value = line[5:]
                if value.startswith(" "):
                    value = value[1:]
                data_lines.append(value)

        # 处理末尾没有尾随空行的最后一块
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
    assert parsed == [
        {"type": "text.delta", "delta": "你好"},
        {"type": "text.delta", "delta": "，世界"},
    ]
    print("练习 2 验证通过：SSE 解析事件数 =", len(parsed))
    ```

### 练习 3：为重试策略增加“总耗时预算（Deadline）”与重试统计回调

即使单次超时设为 5 秒、最大重试 3 次，如果叠加退避等待，整个接口响应仍可能拖到 25 秒以上，超出前端网关的 SLA。请编写一个纯标准库函数 `call_with_deadline(fn, *, deadline_seconds, max_retries, base_delay)`：
1. 使用 `time.monotonic()` 计算绝对截止时间；
2. 每次重试前检查剩余时间——如果退避等待后会超过截止时间，不再盲等，直接抛出最近一次异常；
3. 返回 `(result, attempt_count)` 以便写入监控指标。

??? success "点击查看答案与解析"

    生产服务必须用 `time.monotonic()`（单调递增时钟，不受 NTP 校时回拨影响）管理总预算，避免单次重试等待本身把请求拖过 SLA 截止线。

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
                # 剩余时间连退避都不够时，立即熔断放弃，避免超过整体 SLA
                if remaining <= delay:
                    raise
                time.sleep(delay)


    # 验证 1：在预算内第 2 次成功
    def _verify() -> None:
        count_ok = 0

        def succeed_on_second() -> str:
            nonlocal count_ok
            count_ok += 1
            if count_ok == 1:
                raise TimeoutError("transient timeout")
            return "ready"

        val, used = call_with_deadline(succeed_on_second, deadline_seconds=0.5, max_retries=3, base_delay=0.01)
        assert val == "ready" and used == 2

        # 验证 2：总预算紧绷（0.02s）时，即使 max_retries=5 也应提前放弃
        count_tight = 0

        def always_timeout() -> str:
            nonlocal count_tight
            count_tight += 1
            raise TimeoutError("backend down")

        try:
            call_with_deadline(always_timeout, deadline_seconds=0.02, max_retries=5, base_delay=0.05)
        except TimeoutError:
            assert count_tight == 1  # 第 1 次失败后发现退避 0.05s > 剩余 0.02s，立即放弃
        else:
            raise AssertionError("预算不足时应提前终止重试")

        print("练习 3 验证通过：总耗时预算熔断生效")


    _verify()
    ```
