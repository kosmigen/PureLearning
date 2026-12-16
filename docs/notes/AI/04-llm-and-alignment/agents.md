# 智能体架构、工具调用与记忆

本文系统阐述基于大语言模型的智能体（LLM Agent）核心架构：覆盖智能体构成与工作流边界、ReAct 推理-行动闭环、任务分解与思维树（ToT）搜索规划、结构化工具调用契约与 MCP 协议分层、短期上下文窗口与长期情景/语义记忆架构、多智能体协同拓扑，以及轨迹级评测与常见失效模式。文中纯标准库示例均基于 Python 3.14 实测通过；OpenAI SDK 工具 Schema 声明、调用编号对齐与本地调度器测试细节见 Python 栏目 [工具调用与智能体编排](../../Python/05-applications/03-ai-and-llm-development/02-function-calling-and-agents.md)。

## LLM 智能体的核心构成与自主性边界

单纯的大语言模型调用属于“单步无状态映射”：输入一段文本，输出一段文本，既无法查询实时系统状态，也无法根据外部反馈修正中途偏差。**LLM 智能体（Agent）** 将语言模型置于与外部环境持续交互的闭环中，由模型作为决策核心动态决定下一步该查什么资料、调什么工具、何时调整计划以及何时终止任务。

一个完整的智能体系统通常由四类基础组件协同构成：

- **规划与推理引擎（Planning & Reasoning）**：将高层目标拆解为可执行的子步骤，在观察到新信息或工具报错时动态更新路径。
- **记忆系统（Memory）**：短期工作记忆维护当前任务的中间观察与草稿；长期记忆沉淀跨会话的用户偏好、领域知识与历史成败经验。
- **工具与动作空间（Tools / Action Space）**：赋予模型感知与改变外部世界的能力，包括检索接口、代码沙箱、数据库查询、第三方 API 等。
- **执行环境与安全护栏（Environment & Guardrails）**：由宿主机应用掌控真实执行权，负责参数校验、会话鉴权、步数/Token 预算熔断、幂等控制与高危操作审批。

### 工作流与自主智能体的选型边界

在工程落地中，并非所有需要多步调用 LLM 的系统都应该做成开放式自主智能体。按“控制流由代码硬编码还是由模型动态决定”，系统可以划分为清晰的光谱：

| 架构形态 | 控制流决定权 | 典型模式 | 可预测性与成本方差 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **确定性工作流（Workflow）** | 应用代码静态编排 | 提示词链（Chaining）、意图路由（Routing）、多路并行汇总（Parallelization） | 行为高度可预测，延迟与 Token 成本上限明确 | 步骤固定、合规审计要求高、可枚举分支的业务流程 |
| **半自主编排（Structured Orchestration）** | 固定外层框架 + 局部动态分支 | 编排者-执行者（Orchestrator-Workers）、评估-优化迭代循环（Evaluator-Optimizer） | 风险受限于预设图拓扑，易于设置检查点 | 代码评审修复、长文分章撰写与质检、结构化调研报告 |
| **开放式自主智能体（Autonomous Agent）** | 模型在循环内自主选工具与决定终止 | ReAct 循环、多轮探索式编程/排障智能体 | 灵活性最高，但可能陷入死循环且成本方差极大 | 路径无法预先穷举、强依赖实时环境反馈的开放式复杂任务 |

工程选型有一条直接的数学依据：假设每一步自主决策（选对工具、填对参数、正确解读返回）的准确率为 $p$，连续独立完成 $n$ 步且全部无误的概率为 $p^n$。即便单步准确率高达 `0.90`，连续 `10` 步的端到端一次成功率也只有 $0.90^{10} \approx 34.9\%$。因此**凡是能用确定性工作流或固定代码逻辑解决的子步骤，都应从模型的自主循环中剥离出去**，把自主权留给真正需要动态判断的环节。

## ReAct 循环：推理与行动的协同

早期的多步提示方法面临两难：纯**思维链（Chain-of-Thought, CoT）** 在内部一步步推理，但由于无法访问外部世界，一旦缺乏实时事实就会把早期幻觉一路放大；纯**动作生成（Act-only）** 直接输出工具命令，缺少显式推理记录，工具报错或返回意外结果时极易重复错误调用。

**ReAct（Reasoning + Acting）**（Yao et al., 2022）的核心设计是将智能体的动作空间扩展为 $\hat{\mathcal{A}} = \mathcal{A} \cup \mathcal{L}$，即外部可执行动作集合 $\mathcal{A}$ 与内部自然语言思考空间 $\mathcal{L}$ 的并集。思考步不改变外部环境，但会写入上下文历史 $c_t = (o_1, a_1, \dots, o_{t-1}, a_{t-1}, o_t)$，用于分解目标、解读观察、诊断异常与校准后续行动。

```mermaid
flowchart TD
    OBS["接收输入或工具观察 (Observation o_t)"] --> THINK["模型生成内部推理 (Thought t_t)"]
    THINK --> DECIDE{"是否已满足终止条件？"}
    DECIDE -->|"是"| FINAL["输出最终回复 (Final Answer)"]
    DECIDE -->|"否"| ACT["生成结构化工具请求 (Action a_t)"]
    ACT --> GUARD{"应用层护栏检查 (白名单 / 权限 / 步数预算)"}
    GUARD -->|"越权或超限"| ABORT["拦截并降级返回错误说明"]
    GUARD -->|"通过"| EXEC["执行外部工具获取反馈 (o_{t+1})"]
    EXEC --> OBS
```

### 离线可复现的 ReAct 循环与异常恢复

构建真实智能体循环时，应先用确定性策略函数与本地工具替身跑通状态机，验证步数上限、瞬时超时重试与非法工具拦截，再接入真实大模型 API。下面的 Python 3.14 代码演示了带有瞬时超时恢复的完整 ReAct 执行轨迹。

```python
ORDERS = {
    "ORD-2048": {"status": "delayed", "carrier": "FAST-CN"},
}
SLA_ATTEMPTS = {"FAST-CN": 0}


def dispatch_tool(name: str, args: dict[str, str]) -> dict[str, object]:
    if name == "get_order":
        oid = args.get("order_id", "")
        if oid not in ORDERS:
            return {"error": f"订单不存在: {oid}"}
        return {"order_id": oid, **ORDERS[oid]}
    if name == "get_carrier_sla":
        carrier = args.get("carrier", "")
        SLA_ATTEMPTS[carrier] = SLA_ATTEMPTS.get(carrier, 0) + 1
        # 模拟外部接口首次瞬时超时，第二次调用恢复正常
        if SLA_ATTEMPTS[carrier] == 1:
            return {"error": "TIMEOUT"}
        return {"carrier": carrier, "max_delay_hours": 48}
    return {"error": f"未注册工具: {name}"}


def react_policy(trace: list[dict[str, object]]) -> dict[str, object]:
    if not trace:
        return {
            "thought": "先查询订单 ORD-2048 的当前物流状态与承运商。",
            "action": ("get_order", {"order_id": "ORD-2048"}),
        }
    last_obs = trace[-1]["observation"]
    if isinstance(last_obs, dict) and last_obs.get("error") == "TIMEOUT":
        return {
            "thought": "承运商 SLA 接口首次超时，在预算允许内重试一次。",
            "action": trace[-1]["action"],
        }
    if isinstance(last_obs, dict) and "carrier" in last_obs and "max_delay_hours" not in last_obs:
        carrier = str(last_obs["carrier"])
        return {
            "thought": f"订单已延迟，承运商为 {carrier}，继续查询该承运商 SLA 上限。",
            "action": ("get_carrier_sla", {"carrier": carrier}),
        }
    if isinstance(last_obs, dict) and "max_delay_hours" in last_obs:
        hrs = last_obs["max_delay_hours"]
        return {
            "thought": "已集齐订单状态与承运商 SLA，可生成最终回复。",
            "final_answer": f"订单 ORD-2048 当前物流延迟，承运商 FAST-CN 的承诺时限为 {hrs} 小时。",
        }
    return {"thought": "缺少必要信息且无法继续。", "final_answer": "暂时无法确认订单 SLA。"}


def run_react(max_steps: int = 5) -> str:
    trace: list[dict[str, object]] = []
    for step in range(1, max_steps + 1):
        decision = react_policy(trace)
        print(f"[Step {step}] Thought: {decision['thought']}")
        if "final_answer" in decision:
            print(f"[Step {step}] Final  : {decision['final_answer']}")
            return str(decision["final_answer"])
        tool_name, tool_args = decision["action"]
        print(f"[Step {step}] Action : {tool_name}({tool_args})")
        obs = dispatch_tool(tool_name, tool_args)
        print(f"[Step {step}] Observe: {obs}")
        trace.append({"action": (tool_name, tool_args), "observation": obs})
    return "达到步数上限，任务中止"


run_react(max_steps=5)
```

输出：

```text
[Step 1] Thought: 先查询订单 ORD-2048 的当前物流状态与承运商。
[Step 1] Action : get_order({'order_id': 'ORD-2048'})
[Step 1] Observe: {'order_id': 'ORD-2048', 'status': 'delayed', 'carrier': 'FAST-CN'}
[Step 2] Thought: 订单已延迟，承运商为 FAST-CN，继续查询该承运商 SLA 上限。
[Step 2] Action : get_carrier_sla({'carrier': 'FAST-CN'})
[Step 2] Observe: {'error': 'TIMEOUT'}
[Step 3] Thought: 承运商 SLA 接口首次超时，在预算允许内重试一次。
[Step 3] Action : get_carrier_sla({'carrier': 'FAST-CN'})
[Step 3] Observe: {'carrier': 'FAST-CN', 'max_delay_hours': 48}
[Step 4] Thought: 已集齐订单状态与承运商 SLA，可生成最终回复。
[Step 4] Final  : 订单 ORD-2048 当前物流延迟，承运商 FAST-CN 的承诺时限为 48 小时。
```

生产级循环除设置总步数上限 `max_steps` 外，还需分别控制“连续相同错误重试上限”（防止接口持续宕机时原地打转）与“汇总保留步数”（到达工具预算上限后，禁止继续调工具，留出最后一次调用汇总已有观察）。

## 任务规划、思维树（ToT）与自我反思

ReAct 本质上是**局部贪婪的反应式规划**：每一步只向前看一层，在“查一条信息再决定下一条”的探索型任务上非常高效，但在包含强全局约束、不可逆前置决策或高分支探索空间的问题（如组合优化、代码架构重构、多条件日程规划）上容易盲目钻进死胡同。

为突破单路径局部贪婪的局限，智能体规划演进出四类主流架构：

| 规划与搜索范式 | 核心机制 | 延迟与 Token 开销 | 典型适用场景 |
| :--- | :--- | :--- | :--- |
| **ReAct（交错反应式）** | 逐轮 `Thought -> Action -> Observation` 推进 | 中（与执行步数线性正比） | 外部信息逐步揭露的多跳检索、工单排障 |
| **Plan-and-Execute（先规划后执行）** | 规划器先产出显式子任务清单或 DAG，执行器分步落地，遇异常再触发重规划（Re-plan） | 中低（执行步骤可用轻量模型） | 长链路办公自动化、多步骤数据管道、文档综述 |
| **Tree of Thoughts（ToT，思维树）** | 每步分支生成多个候选中间思路，用评分/投票评估节点价值，配合 BFS/Beam Search 或 DFS 回溯搜索 | 高（随分支宽度与深度成倍增长） | 数学/逻辑组合求解、多约束排期、方案比选 |
| **Reflexion（语言强化反思）** | 回合失败后将失败轨迹提炼为自然语言教训存入情景记忆，在下一回合重试时显式避坑 | 中高（跨回合重试） | 编程单测修复、长程环境试错（无需改模型权重） |

### 思维树（ToT）束搜索对比局部贪婪搜索

**思维树（Tree of Thoughts, ToT）**（Yao et al., 2023）将语言推理形式化为经典状态树搜索问题：包含思维生成器（提出下一步多个候选状态）、状态评估器（给中间状态打分或打标签 `sure / maybe / impossible`）以及搜索算法（束搜索 / BFS / DFS）。

下面的 Python 3.14 代码以 ToT 论文中的经典 24 点问题 `[3, 5, 6, 8]` 为例，对比宽度 `beam_width=1`（退化为局部贪婪单路径）与 `beam_width=4 / 8`（保留多条候选思维分支）的求解效果与节点展开开销。

```python
from fractions import Fraction


def heuristic(nums: tuple[Fraction, ...], target: int = 24) -> float:
    # 局部启发式：当前中间数中最接近目标值的负距离（越大越优）
    return -min(abs(float(x) - target) for x in nums)


def expand_thoughts(
    nums: tuple[Fraction, ...], steps: tuple[str, ...]
) -> list[tuple[tuple[Fraction, ...], tuple[str, ...]]]:
    children: list[tuple[tuple[Fraction, ...], tuple[str, ...]]] = []
    n = len(nums)
    for i in range(n):
        for j in range(i + 1, n):
            rest = [nums[k] for k in range(n) if k not in (i, j)]
            a, b = nums[i], nums[j]
            ops: list[tuple[str, Fraction]] = [
                (f"{a}+{b}={a+b}", a + b),
                (f"{a}*{b}={a*b}", a * b),
                (f"{a}-{b}={a-b}", a - b),
                (f"{b}-{a}={b-a}", b - a),
            ]
            if b != 0:
                ops.append((f"{a}/{b}={a/b}", a / b))
            if a != 0:
                ops.append((f"{b}/{a}={b/a}", b / a))
            for desc, val in ops:
                nxt = tuple(sorted([*rest, val]))
                children.append((nxt, (*steps, desc)))
    return children


def solve_tot(
    start: list[int], beam_width: int, target: int = 24
) -> tuple[bool, tuple[str, ...], int]:
    frontier: list[tuple[tuple[Fraction, ...], tuple[str, ...]]] = [
        (tuple(sorted(Fraction(x) for x in start)), ())
    ]
    visited_nodes = 0
    for _ in range(len(start) - 1):
        candidates: dict[tuple[Fraction, ...], tuple[str, ...]] = {}
        for nums, steps in frontier:
            for nxt, nxt_steps in expand_thoughts(nums, steps):
                visited_nodes += 1
                if nxt not in candidates:
                    candidates[nxt] = nxt_steps
        ranked = sorted(
            candidates.items(),
            key=lambda item: (heuristic(item[0], target), item[0]),
            reverse=True,
        )
        frontier = ranked[:beam_width]
    for nums, steps in frontier:
        if len(nums) == 1 and nums[0] == target:
            return True, steps, visited_nodes
    return False, (), visited_nodes


puzzle = [3, 5, 6, 8]
for width in [1, 4, 8]:
    ok, path, explored = solve_tot(puzzle, beam_width=width)
    status = " -> ".join(path) if ok else "未找到解（陷入局部贪婪死胡同）"
    print(f"beam_width={width:2d} | 展开节点={explored:3d} | {status}")
```

输出：

```text
beam_width= 1 | 展开节点= 60 | 未找到解（陷入局部贪婪死胡同）
beam_width= 4 | 展开节点=132 | 3*8=24 -> 6-5=1 -> 1*24=24
beam_width= 8 | 展开节点=228 | 3*8=24 -> 6-5=1 -> 1*24=24
```

当 `beam_width=1` 时，局部启发式把搜索锁死在单条分支上，最终无解；放宽至 `beam_width=4` 即可保留足够的多样性找到精确路径 `3*8=24 -> 6-5=1 -> 1*24=24`；进一步扩大到 `8` 则使节点开销增加 `73%` 却未带来额外收益。这一权衡同样适用于基于 LLM 的思维树：分支宽度必须与评估器信噪比和推理预算匹配。

## 工具调用契约与 MCP 协议架构

### 结构化契约与权限隔离原则

早期提示词版 ReAct 依赖正则表达式从自由文本中截取 `Action: Search[...]`，一旦模型多输出一个标点或换行就会解析崩溃。现代推理模型原生支持**结构化工具调用（Tool Calling / Function Calling）**：

- 应用层通过 JSON Schema 严格声明每个工具的名称、用途、参数类型、必填字段与 `enum` 范围，并开启严格模式以利用服务端的受限解码降低参数格式漂移；
- 模型输出带唯一 `tool_call_id` 的调用列表（支持同轮并行多调用），应用层全部执行完毕后按 `tool_call_id` 逐一配对回传 `role="tool"` 消息；
- **职责与安全红线**：模型只负责表达“调用意图”，宿主机应用独立掌控白名单检查、类型校验、身份鉴权（从当前登录会话取得权限，绝不采信模型传参中的用户 ID）、写操作幂等键以及高危动作人工确认。同时须警惕工具返回的外部网页或文档中夹带的**间接提示词注入**（详见 [偏好对齐、RLHF/DPO 与 AI 安全](alignment-and-safety.md)）。

下面给出基于 OpenAI Python SDK（`openai>=1.60`）的现代工具声明与单轮工具分发骨架（具体并发对齐与本地测试框架见 [工具调用与智能体编排](../../Python/05-applications/03-ai-and-llm-development/02-function-calling-and-agents.md)）：

```python
# 生态示例（需安装 openai>=1.60，并配置 OPENAI_API_KEY）
import json
from openai import OpenAI

client = OpenAI()
tools = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "根据订单编号查询物流状态与承运商（只读）。",
            "strict": True,
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "形如 ORD-2048 的订单号"},
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
        },
    }
]

resp = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[{"role": "user", "content": "查一下订单 ORD-2048 的物流状态"}],
    tools=tools,
)
msg = resp.choices[0].message
if msg.tool_calls:
    for call in msg.tool_calls:
        args = json.loads(call.function.arguments)
        # 此处由应用层校验权限并调度真实后端函数，再按 call.id 回传 role="tool"
```

### MCP（Model Context Protocol）统一集成协议

当企业内部存在 $M$ 个不同的 AI 宿主应用（IDE 助手、对话工作台、自动化流水线）与 $N$ 个外部数据源/工具（Git 仓库、数据库、工单系统、文档库）时，各自编写胶水适配器会产生 $M \times N$ 级别的重复维护成本。

**MCP（Model Context Protocol）** 借鉴语言服务器协议（LSP）的解耦思路，以 JSON-RPC 2.0 为消息层（本地常用 `stdio`，远程使用 `Streamable HTTP`），将集成复杂度降至 $M + N$。架构划分三类角色与三类核心原语：

```mermaid
flowchart LR
    subgraph HOST["宿主应用 Host (如 IDE / 对话客户端)"]
        C1["MCP Client 1"]
        C2["MCP Client 2"]
    end
    C1 <-->|"JSON-RPC 2.0 (stdio / HTTP)"| S1["MCP Server A (代码库 / 文件系统)"]
    C2 <-->|"JSON-RPC 2.0 (stdio / HTTP)"| S2["MCP Server B (数据库 / 工单 API)"]
    S1 -.-> P1["暴露 Tools / Resources / Prompts"]
    S2 -.-> P2["暴露 Tools / Resources / Prompts"]
```

MCP 三大原语按**控制权归属**清晰区分：

- **Tools（模型控制）**：可执行查询或副作用动作的函数接口（如运行 SQL、创建工单），由模型按上下文意图主动决定调用，宿主端负责审批与执行。
- **Resources（应用控制）**：只读上下文数据对象（如文件内容、数据库 Schema、日志快照，按 URI 寻址），由宿主应用按需读取并装配进上下文，不产生副作用。
- **Prompts（用户控制）**：由 Server 预置的可复用交互模板或工作流入口（常对应客户端的斜杠命令），由用户显式触发。

## 短期上下文与长期记忆架构

语言模型本身在两次请求之间没有状态。让智能体“记住”刚执行过的工具结果、昨天用户的偏好以及上个月解决同类报错的经验，需要分层的记忆系统设计。借鉴认知科学分类，智能体记忆可分为四个层次：

| 记忆层次 | 存储载体 | 生命周期 | 核心内容 | 管理挑战 |
| :--- | :--- | :--- | :--- | :--- |
| **工作记忆（短期）** | 当前 LLM 上下文窗口 | 单次任务/会话 | 系统提示、近期对话、ReAct 轨迹、工具返回值 | 窗口长度上限、长上下文预填充成本与注意力稀释 |
| **情景记忆（Episodic）** | 向量库 / 时序日志库 | 跨会话持久 | 历史交互事件、工具排障轨迹、Reflexion 失败教训 | 时效衰减、噪声积累与跨会话检索精准度 |
| **语义记忆（Semantic）** | 向量库 / 结构化 KV / 知识图谱 | 跨会话持久 | 提炼后的事实、用户长期偏好、领域文档（衔接 [RAG](retrieval.md)） | 新旧事实冲突覆写与权限隔离 |
| **程序记忆（Procedural）** | 系统提示词 / 技能文档 / 代码工具 | 版本化演进 | 标准操作规程（SOP）、最佳实践、验证过的工具链 | 随业务变化持续迭代与防指令膨胀 |

### 工作记忆压缩与长期记忆检索打分

随着多步 ReAct 推进，工具返回的原始 JSON、日志或长网页会迅速撑爆上下文窗口。工程上管理工作记忆的三种常见手段是：**滑动窗口 + 滚动摘要**（将较早的对话轮次压缩为结构化状态摘要）、**大输出外置句柄**（将万字级工具输出写入临时文件或缓存，上下文仅保留路径与前 20 行摘要，按需再读取切片），以及**阶段性状态重置**（子任务完成后只向上游汇报结论而非整条原始轨迹）。

对于跨会话的**长期情景与语义记忆**，单纯按语义向量相似度检索容易召回过时或琐碎信息。Generative Agents（Park et al., 2023）提出的三因子综合检索公式被广泛采用，将**时近性（Recency）**、**重要性（Importance）**与**语义相关性（Relevance）**归一化至 `[0, 1]` 后加权求和：

$$
\text{Score}(m, q, t) = \alpha_r \, \lambda^{t - t_m} + \alpha_i \, \text{imp}(m) + \alpha_s \, \text{sim}(q, m)
$$

其中 $t - t_m$ 是记忆 $m$ 距当前时刻的时间间隔，$\lambda \in (0, 1)$ 为单位时间衰减因子。与此同时，长期记忆写入必须配套**整合与冲突消解机制（Consolidation）**：若用户早期提到“常驻北京”，数日后更新为“已搬迁至上海”，不能简单追加两条记录让检索器互相打架，而需按实体槽位键（`slot_key`）将旧事实标记失效或归档版本历史。

下面的 Python 3.14 代码实现了具备槽位冲突覆写和三因子加权排序的长期记忆管理器。

```python
class AgentMemory:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    def upsert(
        self,
        text: str,
        tags: set[str],
        importance: float,
        timestamp_h: float,
        slot_key: str | None = None,
    ) -> None:
        if slot_key is not None:
            for rec in self.records:
                if rec["slot_key"] == slot_key and rec["active"]:
                    rec["active"] = False
        self.records.append(
            {
                "text": text,
                "tags": tags,
                "importance": importance,
                "timestamp_h": timestamp_h,
                "slot_key": slot_key,
                "active": True,
            }
        )

    def retrieve(
        self, query_tags: set[str], now_h: float, decay: float = 0.98, top_k: int = 3
    ) -> list[tuple[float, str]]:
        scored: list[tuple[float, str]] = []
        for rec in self.records:
            if not rec["active"]:
                continue
            dt = max(0.0, now_h - float(rec["timestamp_h"]))
            recency = decay**dt
            imp = float(rec["importance"])
            tags = rec["tags"]
            sim = len(query_tags & tags) / len(query_tags | tags) if (query_tags | tags) else 0.0
            score = 0.30 * recency + 0.30 * imp + 0.40 * sim
            scored.append((score, str(rec["text"])))
        return sorted(scored, key=lambda x: (-x[0], x[1]))[:top_k]


mem = AgentMemory()
mem.upsert("用户常驻城市：北京", {"城市", "出差", "偏好"}, importance=0.8, timestamp_h=0, slot_key="city")
mem.upsert("用户偏好：优先高铁而非早班航班", {"出差", "高铁", "偏好"}, importance=0.9, timestamp_h=12)
mem.upsert("用户顺口提到今天午饭吃了拉面", {"午餐", "闲聊"}, importance=0.1, timestamp_h=70)
mem.upsert("用户已搬迁，常驻城市更新为上海", {"城市", "出差", "偏好"}, importance=0.9, timestamp_h=60, slot_key="city")

hits = mem.retrieve({"出差", "城市", "偏好"}, now_h=72, top_k=3)
for rank, (sc, txt) in enumerate(hits, start=1):
    print(f"Top-{rank} | score={sc:.3f} | {txt}")
```

输出：

```text
Top-1 | score=0.905 | 用户已搬迁，常驻城市更新为上海
Top-2 | score=0.559 | 用户偏好：优先高铁而非早班航班
Top-3 | score=0.318 | 用户顺口提到今天午饭吃了拉面
```

旧记录“常驻北京”因槽位键 `city` 被覆盖而退出活跃检索集，避免了上下文自相矛盾；同时虽然“午饭拉面”距离当前仅 2 小时（时近性极高），但受限于低重要性与零主题相关性，仍排在高重要性的长期出行偏好之后。

## 多智能体协同模式与系统评测

### 何时引入多智能体（MAS）

拆分多个智能体并非总能提升效果，额外的角色协调本身会带来延迟、Token 消耗与信息传递损耗。只有当单智能体遇到明确瓶颈时才值得引入**多智能体系统（Multi-Agent Systems, MAS）**：

1. **工具与指令上下文过载**：单个智能体挂载的工具超过数十个、领域规则互相干扰，导致工具选错率上升时，按领域拆分专业子智能体可显著收窄各自的动作空间。
2. **上下文隔离与并行加速**：例如并行调研 5 个代码模块或 5 份财报，每个子智能体在独立上下文中消化大段原始文本，仅向主控汇报精简结论，避免主窗口被中间细节淹没。
3. **角色对抗与视角解耦**：让生成者（Coder / Writer）与独立审查者（Reviewer / Verifier）分离上下文，打破单模型在同一对话中偏向自我辩护的惯性。

### 四种典型协同拓扑与失效模式

| 协同拓扑 | 通信与控制结构 | 核心优势 | 常见失效模式 |
| :--- | :--- | :--- | :--- |
| **主管-执行者（Supervisor / Router）** | 中央主管拆解任务、分发给专业子智能体并汇总结果 | 全局视图清晰、权限与预算易集中治理 | 主管成为单点吞吐瓶颈；指令转述层数过多导致“传声筒失真” |
| **流水线接力（Sequential Handoff）** | 各角色按阶段传递结构化产物与控制权（需求 -> 开发 -> 测试） | 职责边界干净，契合既有研发或审批流程 | 上游细微假设错误在下游层层放大且缺少回溯通道 |
| **辩论与评判（Debate / Critique）** | 多智能体独立作答并交叉质疑，由裁判综合定稿 | 降低单模型盲区与推理幻觉，提升复杂题准确率 | Token 消耗成倍增加；能力不均时易出现随声附和（群体极化） |
| **共享黑板 / 消息板（Blackboard）** | 智能体异步读写共享任务板与状态仓，按角色认领工作 | 灵活支持动态协作与并发推进 | 共享文件/状态并发写冲突、角色间循环推诿（Ping-Pong 死锁） |

### 智能体系统的端到端与轨迹级评测

与纯问答系统相比，智能体的评测必须同时覆盖**结果指标**与**过程轨迹指标**（结合 [模型评估与回归测试](evaluation.md) 建立自动化回归门禁）：

- **任务完成率（Task Completion / Pass@k）**：在可验证环境（如代码仓库单测集 SWE-bench、交互环境 AgentBench / OSWorld）中，最终环境状态是否达到验收断言。
- **工具调用准确率与参数合法率**：该调工具时是否漏调、不该调时是否乱调、JSON Schema 与业务约束的一次通过率。
- **步数效率与 Token 成本**：完成同一任务的平均循环步数、无效重复调用占比与 P95 端到端延迟。
- **异常恢复与安全边界率**：注入模拟超时、空结果、格式错误与间接提示词注入用例时，能否优雅降级并守住权限与预算红线。

## 习题

??? question "习题 1：量化计算多步自主循环的复合成功率与工作流重构收益"

    设某业务流程包含 `10` 个串行执行步骤。若全部交由开放式自主智能体逐轮决策，且模型每一步（选对工具、参数合法且解读无误）的独立成功率为 $p = 0.90$：

    1. 计算 `10` 步全部一次成功的端到端概率。
    2. 若通过工程重构，将其中 `6` 个逻辑固定的步骤抽离为确定性代码（成功率视为 `1.0`），仅保留 `4` 个真正需要模型判断的步骤；同时引入严格 JSON Schema 校验将这 `4` 步的单步准确率提升至 `0.97`。分别计算仅抽离步骤（$p = 0.90, n = 4$）和同时加严 Schema（$p = 0.97, n = 4$）后的端到端成功率，并总结该结果对智能体架构设计的启示。

    ??? note "参考解答"

        **1. 全自主 10 步端到端成功率**

        $$
        P_{10} = 0.90^{10} \approx 0.3487 \quad (34.9\%)
        $$

        即使单步表现看似达到 90%，串行 10 步后仍有超过 65% 的请求在中途出错。

        **2. 抽离确定性工作流与加严 Schema 后的提升**

        - 仅将 6 个固定步骤转为确定性代码（保留 $n = 4$ 步自主决策，$p = 0.90$）：

        $$
        P_{4, 0.90} = 0.90^{4} = 0.6561 \quad (65.6\%)
        $$

        - 再配合严格 Schema 约束将单步准确率升至 `0.97`：

        $$
        P_{4, 0.97} = 0.97^{4} \approx 0.8853 \quad (88.5\%)
        $$

        **架构启示**：端到端可靠性对自主步数 $n$ 呈指数敏感。工程优化的第一优先级通常不是盲目换更大模型，而是把确定性子流程沉淀为代码工作流以压低 $n$，并借助结构化 Schema、明确工具文档和局部重试机制拉高每一步的 $p$。

??? question "习题 2：辨析规划范式选型与 MCP 原语控制权边界"

    1. 面对以下三个任务，分别说明在 **ReAct**、**Plan-and-Execute** 与 **Tree of Thoughts（ToT）** 中优先选择哪种架构，并给出理由：
       - 任务 A：按用户提供的工单号逐级排查未知线上故障，下一步查日志还是查监控完全取决于上一步输出；
       - 任务 B：给定 12 条互相冲突的会议时间与人员约束，找出满足全部约束的合法排班方案；
       - 任务 C：将一份 50 页架构文档拆分为 6 个模块逐章审核、汇总风险并按固定模板生成报告。
    2. 在 MCP 协议中，**Tools** 与 **Resources** 都可以向智能体提供外部信息，两者在控制权归属与安全性定位上有什么本质区别？

    ??? note "参考解答"

        **1. 三类任务的架构选型**

        - **任务 A 选 ReAct**：故障根因未知，信息必须通过工具调用逐步揭露，无法在初始阶段一次定死完整计划，适合逐轮观察-推理-行动的反应式闭环。
        - **任务 B 选 Tree of Thoughts（ToT）**：全局约束已知但组合路径间高度耦合，单路径贪婪推进极易走入无解死胡同，需要多分支展开、启发式估值与剪枝/回溯搜索。
        - **任务 C 选 Plan-and-Execute**：任务结构清晰、模块边界可预先分解且高度可并行，先制定模块清单再分派轻量执行器逐章处理与汇总，成本最低且最可控。

        **2. MCP 中 Tools 与 Resources 的区别**

        - **Tools 是模型控制（Model-controlled）**：由 LLM 依据推理意图主动发起调用请求，既可以是查询，也可以触发有副作用的外部操作（写数据库、发消息、执行命令），因此必须受白名单、权限校验与人工审批约束。
        - **Resources 是应用控制（Application-controlled）**：代表只读上下文数据源（按 URI 标识的文件、表结构、只读快照），由宿主应用决定何时挂载进上下文或展示给用户，本身不执行写操作，风险面远小于 Tools。

??? question "习题 3：验证长期记忆时间衰减因子 $\lambda$ 对关键旧约束保留的影响"

    采用三因子等权长期记忆评分公式 $\text{Score} = \frac{1}{3}\bigl(\lambda^{\Delta t} + \text{imp} + \text{sim}\bigr)$，其中 $\Delta t$ 单位为小时。现有两条候选记忆：

    - 记忆 M1（72 小时前的关键安全约束）：$\Delta t = 72$，$\text{imp} = 0.85$，$\text{sim} = 0.65$；
    - 记忆 M2（1 小时前的日常闲聊）：$\Delta t = 1$，$\text{imp} = 0.15$，$\text{sim} = 0.65$。

    用纯 Python 3.14 编写脚本，计算当小时级衰减因子 $\lambda \in \{0.900, 0.960, 0.995\}$ 时两条记忆的综合得分与胜负关系，并说明工程中如何结合半衰期 $t_{1/2} = -\frac{\ln 2}{\ln \lambda}$ 设定 $\lambda$。

    ??? note "参考解答"

        ```python
        import math


        def memory_score(dt_hours: float, importance: float, similarity: float, decay: float) -> float:
            recency = decay**dt_hours
            return (recency + importance + similarity) / 3.0


        for decay in [0.900, 0.960, 0.995]:
            s_old = memory_score(dt_hours=72, importance=0.85, similarity=0.65, decay=decay)
            s_new = memory_score(dt_hours=1, importance=0.15, similarity=0.65, decay=decay)
            half_life = -math.log(2) / math.log(decay)
            winner = "关键旧约束胜" if s_old > s_new else "近期闲聊胜"
            print(
                f"decay={decay:.3f} | 半衰期={half_life:6.1f}h "
                f"| 72h关键约束={s_old:.4f} | 1h闲聊={s_new:.4f} | {winner}"
            )
        ```

        输出：

        ```text
        decay=0.900 | 半衰期=   6.6h | 72h关键约束=0.5002 | 1h闲聊=0.5667 | 近期闲聊胜
        decay=0.960 | 半衰期=  17.0h | 72h关键约束=0.5176 | 1h闲聊=0.5867 | 近期闲聊胜
        decay=0.995 | 半衰期= 138.3h | 72h关键约束=0.7323 | 1h闲聊=0.5983 | 关键旧约束胜
        ```

        当 $\lambda = 0.900$ 或 `0.960` 时，半衰期分别仅有 `6.6` 小时和 `17.0` 小时，三天前的关键约束时近性衰减近乎归零，导致综合分反而输给一小时前的低重要性闲聊；而将 $\lambda$ 设为 `0.995`（半衰期约 `5.8` 天）后，长期高重要性约束得以稳健留存。生产系统中，应先按业务记忆周期确定目标半衰期 $t_{1/2}$，再反算 $\lambda = 2^{-1 / t_{1/2}}$，并对永久性用户硬约束设置独立的语义槽位存储而非依赖时近性竞争。

## 参考资料

- [ApXML：LLM 智能体入门](https://apxml.com/zh/courses/intro-llm-agents)
- [ApXML：智能体 LLM 系统与记忆增强架构](https://apxml.com/zh/courses/agentic-llm-memory-architectures)
- [Yao et al. (2023), *ReAct: Synergizing Reasoning and Acting in Language Models* (ICLR 2023)](https://arxiv.org/abs/2210.03629)
- [Yao et al. (2023), *Tree of Thoughts: Deliberate Problem Solving with Large Language Models* (NeurIPS 2023)](https://arxiv.org/abs/2305.10601)
- [Park et al. (2023), *Generative Agents: Interactive Simulacra of Human Behavior* (UIST 2023)](https://arxiv.org/abs/2304.03442)
- [Model Context Protocol (MCP) Official Specification](https://modelcontextprotocol.io/specification/)
