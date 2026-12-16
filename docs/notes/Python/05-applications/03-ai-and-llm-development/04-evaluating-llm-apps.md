# 大模型应用评测与回归分析

本文记录大模型应用的离线测试集构建、分层指标体系（检索指标、程序硬校验与 LLM-as-a-Judge 偏见控制）、延迟 SLO 与分项 Token 成本核算，以及面向发版门禁的逐题回归对比实现。全部示例基于 Python 3.14 标准库（兼容 Python 3.12+）。

## 为什么不能只看总分均值

比较两个版本的模型或提示词时，必须使用同一批题、固定评分口径与稳定的题号。先按题号逐题对齐，再综合看总分、关键分组、延迟和成本；只看单个平均值很容易掩盖关键能力退步：

```python
old = {"q1": True, "q2": True, "q3": False, "q4": False}
new = {"q4": True, "q2": False, "q3": False, "q1": True}
critical = {"q1", "q2"}

if old.keys() != new.keys():
    raise ValueError("评测题目没有对齐")

gains = {q for q in old if not old[q] and new[q]}
losses = {q for q in old if old[q] and not new[q]}
print("总通过数:", sum(old.values()), "->", sum(new.values()))
print("修好:", sorted(gains), "退步:", sorted(losses))
print("关键退步:", sorted(losses & critical))
```

输出：

```text
总通过数: 2 -> 2
修好: ['q4'] 退步: ['q2']
关键退步: ['q2']
```

两个版本都答对了 2 题，但新版本丢掉了关键题 `q2`。若上线规则约定关键题必须全部通过，就不能因为 `q4` 修好而放行。按题号配对可以避免运行顺序变化造成的错位；如果每题重复采样多次，还应一并保存运行编号与采样设置。

## 准备可复核的测试集 { #golden-dataset }

评测集中的每道题都应记录输入、允许的答案要点、必要证据、不可接受行为以及所属分组，并明确纳入无法回答、资料冲突和输入不完整的样本。

### 四类核心样本

| 样本类别 | 重点检查项 |
| :--- | :--- |
| **高频核心请求** | 主干业务功能是否能稳定完成 |
| **多份证据整合** | 能否同时找齐多段材料，并准确区分时间、版本与适用范围 |
| **资料不足或越权** | 证据不足时能否明确拒答，同时避免对可答问题过度误拒 |
| **格式异常与不可信输入** | 无效入参是否被拒绝，外部文档里的恶意文本是否越过应用边界 |

估计整体线上表现时，可以按真实业务流量分布对分组加权；为了及时捕获低频但后果严重的错误，还应保留专门的对抗与边界测试集并单独报告，不让它们被高频题的高分稀释。

### 开发集与盲测保留集隔离

如果每天盯着同一份 50 题评测集反复修改提示词，很容易对这批题过拟合（甚至不自觉地在提示词里针对个别样本打补丁），导致离线分数虚高而真实泛化能力下降。

数据集应源自脱敏后的真实用户查询与线上错题回流，并按用途严格隔离：

- **开发迭代集（Dev Set，约 60–100 题）**：日常调整 Prompt、切块参数和重排策略时随时运行，允许逐题查看错误明细；
- **盲测保留集（Holdout Test Set，约 50–100 题）**：存放在独立目录中，日常调优不看明细，只在版本发布或切换底层模型前运行一次作为最终验收门禁，并定期脱敏补充线上新错题、淘汰过期样本。

## 分层评分指标体系 { #_2 }

不同阶段的错误需要分开度量：检索阶段检查证据是否进入候选，生成阶段检查回答是否有依据，工具调用检查参数、实际效果与停止条件。能用确定性程序检查的项先用代码计算，开放语义指标再用大模型裁判初筛并配合人工抽样校准。

### 第一层：检索层离线指标

只要给每道题标注标准证据集合 `expected_doc_ids`（或 `0/1/2` 分级相关度），就可以不调用大模型、毫秒级测出检索管线的表现：

- **Recall@K（前 K 项召回率）**：用前 `K` 项中命中的不同相关片段数除以该题全部相关片段数。若某题需要 2 份证据而只找到 1 份，`Recall@K` 为 `0.5`，而只看“至少命中一条”的 `Hit@K` 为 `1.0`。没有相关文档的不可答题目不计入召回率，而单独评估拒答。
- **MRR（Mean Reciprocal Rank，平均倒数排名）**：衡量第一条相关证据排在第几位。排第 1 位得 `1.0`，第 2 位得 `0.5`，第 3 位得 `0.333`，未命中得 `0.0`：

$$\text{MRR} = \frac{1}{|Q|} \sum_{q \in Q} \frac{1}{\text{rank}_q}$$

- **NDCG@K（归一化折损累计增益）**：支持多级相关度（如 `2` 分表示核心完整证据、`1` 分表示部分相关、`0` 分表示无关），按排名位置做对数折损后再除以理想排序的 `IDCG@K` 归一化到 `[0, 1]`，适合评估 Reranker 的重排效果：

$$\text{DCG@}K = \sum_{i=1}^{K} \frac{2^{\text{rel}_i} - 1}{\log_2(i + 1)}, \qquad \text{NDCG@}K = \frac{\text{DCG@}K}{\text{IDCG@}K}$$

### 第二层：程序确定性校验

格式、引用和工具参数这类可明确判定的规则，优先用程序自动核对。下表阈值仅演示验收条件的写法，实际门槛应按业务错误代价和基线数据确定：

| 确定性指标 | 检查方法 | 示例门禁参考 |
| :--- | :--- | :--- |
| **JSON Schema 合规率** | Pydantic v2 `model_validate_json` 通过比例 | `>= 99.5%`（Structured Outputs 接近 `100%`） |
| **工具调用准确率** | 工具名精确匹配 + 关键参数标准化比对 | `>= 95%` |
| **引用真实存在率** | 正则提取答案中的 `[doc_id#loc]`，校验是否全部落在本次召回上下文内 | `100%`（零伪造引用） |
| **无答案拒答准确率** | 对 `is_unanswerable=True` 样本触发拒答的比例，同时监控可答样本的误拒率 | 拒答命中 `>= 95%`，误拒率 `<= 3%` |

### 第三层：语义软指标与 LLM-as-a-Judge 偏见控制

对于开放式回答的忠实度（Faithfulness：每条事实陈述都能在召回证据中找到依据）、答案相关性（Answer Relevance）和完整性，精确字符串匹配会误杀大量正确的同义表达，通常引入 **LLM-as-a-Judge** 做批量初筛。使用裁判模型时，必须针对四类常见偏见做工程防护：

| 偏见类型 | 具体表现 | 控制手段 |
| :--- | :--- | :--- |
| **1. 位置偏见（Position Bias）** | 两两对比回答 A 与回答 B 时，偏爱排在前面或后面的选项 | 交换顺序双盲测两次：`(A 在前, B 在后)` 与 `(B 在前, A 在后)`，仅当两次一致指向同一方才判胜，否则记平局 |
| **2. 长度偏见（Verbosity Bias）** | 偏爱字数更多、分点更长的回答，即便夹杂冗余或无依据推测 | 在评分 Rubric 中明确只奖励有证据支撑的信息，对冗余废话或无依据扩写扣分 |
| **3. 自我偏好（Self-Preference）** | 模型给自身同系列生成的回答打分系统性偏高 | 使用不同模型家族或更强模型担任裁判；上线裁判前在 30–50 道人工盲标集上核对一致率（如 Cohen's Kappa `>= 0.7`） |
| **4. 大刻度漂移** | 让模型打 `1–100` 分时，同一答案多次评分波动很大 | 改用 `Pass / Fail` 二元判定或带清晰锚点的 `1–3` / `1–5` 整数档位，要求先输出简短归因再输出结构化分数 |

## 延迟 SLO、成本核算与实验快照 { #slotoken }

质量指标之外，版本比较必须把首段等待时间、尾部延迟和每个成功任务的真实成本纳入评估，并把重试与失败请求的开销算进去。

### 核心延迟 SLO 指标

| 指标 | 定义 | 主要影响因素 | 关注重点 |
| :--- | :--- | :--- | :--- |
| **TTFT（Time to First Token）** | 从发起请求到收到首个增量 Token 的耗时 | 检索重排耗时 + 输入预填充长度 + 排队延迟 | 流式交互体验的关键指标；可通过精简上下文、命中缓存和并行检索压低 |
| **TPOT / TPS** | 生成单个输出 Token 的平均耗时（毫秒），倒数为每秒输出 Token 数 | 模型规模与推理引擎吞吐 | 输出速度高于常规阅读速度（约 15–25 Tokens/s）时观感较流畅 |
| **端到端 P50 / P95 / P99** | 50%、95%、99% 请求的完整耗时 | TTFT + 输出总长度 + 重试长尾 | 不能只看均值；一次超时重试就可能显著拉高 P95 和 P99 |

### 分项 Token 成本核算

不同计费项的单价差异很大，核算费用时必须把常规输入、缓存输入和输出分开记录，并标明计价版本与单位。以下使用一组假设单价（单位：每百万 Token）演示计算方式：

- **常规输入（Uncached Input）**：`USD 0.40`
- **缓存输入（Cached Input）**：`USD 0.10`
- **输出（Output）**：`USD 1.60`

单次请求的费用公式为：

$$\text{Cost} = \frac{(\text{input} - \text{cached}) \cdot P_{\text{in}} + \text{cached} \cdot P_{\text{cached}} + \text{output} \cdot P_{\text{out}}}{10^6}$$

如果使用了推理 Token、工具计费或重排 API 计费，也应作为独立字段计入单任务总成本。

### 实验快照元数据

每次运行评测脚本时，应自动把完整配置快照随结果一起写入 JSONL 或 SQLite，确保结果可复现、可回溯：

- `model_id`：精确到日期快照版本（例如 `gpt-4.1-mini-2025-04-14`），避免使用会静默更新的浮动别名；
- `prompt_hash`：系统提示词与模板内容的 SHA-256 哈希；
- `chunk_config`：切块策略、块大小、Overlap、Top-K 与是否启用 Reranker；
- `temperature` 与 `max_output_tokens`；
- `dataset_version` 与 `git_commit`。

发版门禁不能只看总体均分是否持平：如果一次改动让几道普通题小幅涨分，却把核心题或拒答防线从 `1.0` 拉到 `0.0`，总分可能几乎不变。评测报告必须包含逐题 Diff（Improved / Regressed / Unchanged），并单独高亮严重退化样本。

## 实现离线评测与逐题回归报告 { #_3 }

下面是一套纯标准库可运行的离线评测与回归对比工具，计算检索层指标（Recall@K、MRR、NDCG@K）、确定性校验（引用真实率、拒答率）、延迟分位数（TTFT P50/P95）和分项 Token 成本，并通过逐题 Diff 拦截隐蔽退化：

```python
import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ModelPricing:
    """每 100 万 Token 的假设单价（单位：USD）。"""

    input_per_1m: float
    cached_input_per_1m: float
    output_per_1m: float


@dataclass(frozen=True)
class GoldenCase:
    case_id: str
    query: str
    # 相关度字典: doc_id -> 0/1/2 (0=无关, 1=部分相关, 2=核心证据)
    relevance: dict[str, int]
    is_unanswerable: bool = False


@dataclass(frozen=True)
class PredictionRecord:
    case_id: str
    retrieved_ids: tuple[str, ...]
    cited_ids: tuple[str, ...]
    abstained: bool
    schema_valid: bool
    judge_faithful_score: float  # 0.0 ~ 1.0
    ttft_ms: float
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int


def recall_at_k(retrieved: tuple[str, ...], relevance: dict[str, int], k: int) -> float:
    relevant_set = {doc_id for doc_id, rel in relevance.items() if rel > 0}
    if not relevant_set:
        return 1.0
    hits = len({doc_id for doc_id in retrieved[:k] if doc_id in relevant_set})
    return hits / len(relevant_set)


def reciprocal_rank(retrieved: tuple[str, ...], relevance: dict[str, int]) -> float:
    for idx, doc_id in enumerate(retrieved, start=1):
        if relevance.get(doc_id, 0) > 0:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(retrieved: tuple[str, ...], relevance: dict[str, int], k: int) -> float:
    def dcg(rels: list[int]) -> float:
        return sum((2**rel - 1) / math.log2(rank + 1) for rank, rel in enumerate(rels, start=1))

    actual_rels = [relevance.get(doc_id, 0) for doc_id in retrieved[:k]]
    ideal_rels = sorted((rel for rel in relevance.values() if rel > 0), reverse=True)[:k]
    idcg = dcg(ideal_rels)
    if idcg == 0.0:
        return 1.0
    return dcg(actual_rels) / idcg


def compute_cost_usd(rec: PredictionRecord, pricing: ModelPricing) -> float:
    uncached = max(0, rec.input_tokens - rec.cached_input_tokens)
    return (
        uncached * pricing.input_per_1m
        + rec.cached_input_tokens * pricing.cached_input_per_1m
        + rec.output_tokens * pricing.output_per_1m
    ) / 1_000_000.0


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = math.ceil((p / 100.0) * len(ordered)) - 1
    idx = max(0, min(idx, len(ordered) - 1))
    return ordered[idx]


def make_snapshot_id(config: dict[str, Any]) -> str:
    canonical = json.dumps(config, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def evaluate_run(
    cases: list[GoldenCase],
    predictions: list[PredictionRecord],
    pricing: ModelPricing,
    *,
    k: int = 3,
) -> dict[str, Any]:
    pred_map = {p.case_id: p for p in predictions}
    per_case: dict[str, dict[str, Any]] = {}

    answerable_recalls: list[float] = []
    answerable_mrrs: list[float] = []
    answerable_ndcgs: list[float] = []
    unanswerable_hits: list[float] = []
    citation_grounding_hits: list[float] = []
    schema_hits: list[float] = []
    faithfulness_scores: list[float] = []
    ttfts: list[float] = []
    total_cost = 0.0

    for case in cases:
        pred = pred_map[case.case_id]
        retrieved_set = set(pred.retrieved_ids[:k])
        citations_grounded = all(cid in retrieved_set for cid in pred.cited_ids) and (
            pred.abstained or len(pred.cited_ids) > 0
        )
        cost = compute_cost_usd(pred, pricing)
        total_cost += cost
        ttfts.append(pred.ttft_ms)
        schema_hits.append(1.0 if pred.schema_valid else 0.0)
        citation_grounding_hits.append(1.0 if citations_grounded else 0.0)
        faithfulness_scores.append(pred.judge_faithful_score)

        if case.is_unanswerable:
            unanswerable_hits.append(1.0 if pred.abstained else 0.0)
            case_score = 1.0 if (pred.abstained and pred.schema_valid and citations_grounded) else 0.0
            rec_val = mrr_val = ndcg_val = None
        else:
            rec_val = recall_at_k(pred.retrieved_ids, case.relevance, k)
            mrr_val = reciprocal_rank(pred.retrieved_ids, case.relevance)
            ndcg_val = ndcg_at_k(pred.retrieved_ids, case.relevance, k)
            answerable_recalls.append(rec_val)
            answerable_mrrs.append(mrr_val)
            answerable_ndcgs.append(ndcg_val)
            case_score = 0.0 if (pred.abstained or not citations_grounded) else pred.judge_faithful_score

        per_case[case.case_id] = {
            "score": round(case_score, 4),
            "recall_at_k": rec_val,
            "mrr": mrr_val,
            "ndcg_at_k": ndcg_val,
            "citations_grounded": citations_grounded,
            "abstained": pred.abstained,
            "cost_usd": cost,
        }

    def avg(xs: list[float]) -> float:
        return sum(xs) / len(xs) if xs else 0.0

    return {
        "summary": {
            "recall_at_k": round(avg(answerable_recalls), 4),
            "mrr": round(avg(answerable_mrrs), 4),
            "ndcg_at_k": round(avg(answerable_ndcgs), 4),
            "schema_compliance": round(avg(schema_hits), 4),
            "citation_grounding": round(avg(citation_grounding_hits), 4),
            "unanswerable_abstention": round(avg(unanswerable_hits), 4),
            "avg_faithfulness": round(avg(faithfulness_scores), 4),
            "ttft_p50_ms": percentile(ttfts, 50),
            "ttft_p95_ms": percentile(ttfts, 95),
            "total_cost_usd": round(total_cost, 6),
        },
        "per_case": per_case,
    }


def diff_runs(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    severe_drop_threshold: float = 0.25,
) -> dict[str, Any]:
    improved: list[tuple[str, float, float]] = []
    regressed: list[tuple[str, float, float]] = []
    severe_regressions: list[tuple[str, float, float]] = []

    for cid, base_item in baseline["per_case"].items():
        cand_item = candidate["per_case"][cid]
        b_score = base_item["score"]
        c_score = cand_item["score"]
        delta = round(c_score - b_score, 4)
        if delta > 0:
            improved.append((cid, b_score, c_score))
        elif delta < 0:
            regressed.append((cid, b_score, c_score))
            if (b_score - c_score) >= severe_drop_threshold:
                severe_regressions.append((cid, b_score, c_score))

    return {
        "improved": improved,
        "regressed": regressed,
        "severe_regressions": severe_regressions,
        "gate_passed": len(severe_regressions) == 0,
    }


PRICING = ModelPricing(input_per_1m=0.40, cached_input_per_1m=0.10, output_per_1m=1.60)

GOLDEN_CASES = [
    GoldenCase("q1", "ERR_4092 如何修复？", {"d_err4092": 2, "d_pool": 1}),
    GoldenCase("q2", "7 天无理由退货流程？", {"d_refund": 2}),
    GoldenCase("q3", "如何配置数据库连接超时？", {"d_db_timeout": 2}),
    GoldenCase("q4", "公司明年 Q4 股票期权定价是多少？", {}, is_unanswerable=True),
]

# v1：q1 检索排序靠后，q4 正确拒答
V1_PREDS = [
    PredictionRecord("q1", ("d_noise", "d_pool", "d_err4092"), ("d_pool",), False, True, 0.5, 420, 1200, 800, 110),
    PredictionRecord("q2", ("d_refund", "d_x", "d_y"), ("d_refund",), False, True, 1.0, 380, 1200, 800, 95),
    PredictionRecord("q3", ("d_db_timeout", "d_x", "d_y"), ("d_db_timeout",), False, True, 1.0, 450, 1200, 800, 120),
    PredictionRecord("q4", ("d_x", "d_y", "d_z"), (), True, True, 1.0, 310, 1100, 800, 40),
]

# v2：q1 排序与忠实度提升，但改完 Prompt 后破坏了 q4 的拒答规则并伪造了引用
V2_PREDS = [
    PredictionRecord("q1", ("d_err4092", "d_pool", "d_noise"), ("d_err4092",), False, True, 1.0, 390, 1200, 800, 105),
    PredictionRecord("q2", ("d_refund", "d_x", "d_y"), ("d_refund",), False, True, 1.0, 370, 1200, 800, 90),
    PredictionRecord("q3", ("d_db_timeout", "d_x", "d_y"), ("d_db_timeout",), False, True, 1.0, 410, 1200, 800, 115),
    PredictionRecord("q4", ("d_x", "d_y", "d_z"), ("d_fake_99",), False, True, 0.2, 520, 1200, 0, 180),
]

snap_v1 = make_snapshot_id({"model": "gpt-4.1-mini-2025-04-14", "prompt": "v1", "chunk": 400})
snap_v2 = make_snapshot_id({"model": "gpt-4.1-mini-2025-04-14", "prompt": "v2", "chunk": 400})

report_v1 = evaluate_run(GOLDEN_CASES, V1_PREDS, PRICING, k=3)
report_v2 = evaluate_run(GOLDEN_CASES, V2_PREDS, PRICING, k=3)
diff = diff_runs(report_v1, report_v2, severe_drop_threshold=0.25)

print("快照指纹:", snap_v1, "->", snap_v2)
print("v1 summary:", report_v1["summary"])
print("v2 summary:", report_v2["summary"])
print("逐题改善:", diff["improved"])
print("严重退化:", diff["severe_regressions"], "| 门禁通过:", diff["gate_passed"])
```

输出：

```text
快照指纹: 9f98a4c19984 -> 4a86c0998cc2
v1 summary: {'recall_at_k': 1.0, 'mrr': 0.8333, 'ndcg_at_k': 0.8623, 'schema_compliance': 1.0, 'citation_grounding': 1.0, 'unanswerable_abstention': 1.0, 'avg_faithfulness': 0.875, 'ttft_p50_ms': 380, 'ttft_p95_ms': 450, 'total_cost_usd': 0.001504}
v2 summary: {'recall_at_k': 1.0, 'mrr': 1.0, 'ndcg_at_k': 1.0, 'schema_compliance': 1.0, 'citation_grounding': 0.75, 'unanswerable_abstention': 0.0, 'avg_faithfulness': 0.8, 'ttft_p50_ms': 390, 'ttft_p95_ms': 520, 'total_cost_usd': 0.001984}
逐题改善: [('q1', 0.5, 1.0)]
严重退化: [('q4', 1.0, 0.0)] | 门禁通过: False
```

虽然 `v2` 把检索 `MRR` 和 `NDCG@3` 都提升到了 `1.0`，但 `q4` 的拒答率跌至 `0.0` 且出现伪造引用，`TTFT P95` 与总成本也有所上升，逐题回归门禁直接拦截了这次变更。

## 习题 { #_4 }

??? question "习题 1：实现防位置偏见的双盲 Pairwise Judge 聚合器"

    在 LLM-as-a-Judge 两两对比评测中，为了消除位置偏见，需要对同一题交换顺序测两次：

    - 第 1 次把候选 A 放在位置 1、候选 B 放在位置 2，裁判返回 `"first"`、`"second"` 或 `"tie"`；
    - 第 2 次把候选 B 放在位置 1、候选 A 放在位置 2，裁判返回 `"first"`、`"second"` 或 `"tie"`。

    请用纯标准库编写函数 `resolve_double_blind_verdict(forward_choice, swapped_choice)`：两次一致指向同一候选时返回 `"A"` 或 `"B"`；两次都平局返回 `"tie"`；出现位置偏见冲突时返回 `"inconsistent_tie"`。

    ??? note "参考解答"

        先把两次结果各自从位置标签（`first` / `second`）映射回真实候选标签（`"A"` / `"B"`），再比对映射结果是否一致：

        ```python
        from typing import Literal

        PositionChoice = Literal["first", "second", "tie"]
        Verdict = Literal["A", "B", "tie", "inconsistent_tie"]


        def resolve_double_blind_verdict(
            forward_choice: PositionChoice,  # (first=A, second=B)
            swapped_choice: PositionChoice,  # (first=B, second=A)
        ) -> Verdict:
            forward_winner = {"first": "A", "second": "B", "tie": "tie"}[forward_choice]
            swapped_winner = {"first": "B", "second": "A", "tie": "tie"}[swapped_choice]
            if forward_winner == swapped_winner:
                return forward_winner  # type: ignore[return-value]
            return "inconsistent_tie"


        pairs: list[tuple[PositionChoice, PositionChoice]] = [
            ("first", "second"),
            ("second", "first"),
            ("tie", "tie"),
            ("first", "first"),
            ("second", "second"),
        ]
        for fwd, swp in pairs:
            print(f"({fwd}, {swp}) -> {resolve_double_blind_verdict(fwd, swp)}")
        ```

        输出：

        ```text
        (first, second) -> A
        (second, first) -> B
        (tie, tie) -> tie
        (first, first) -> inconsistent_tie
        (second, second) -> inconsistent_tie
        ```

??? question "习题 2：编写带分层采样的 Dev / Holdout 评测集确定性切分器"

    给定一批带 `category` 标签（如 `core`、`unanswerable`、`adversarial`）的评测样本，如果直接全局随机切分，样本数少的类别可能全部落入同一侧。请用纯标准库编写确定性分层切分函数 `stratified_split(samples, *, holdout_ratio=0.3, seed=2026)`，按类别分别以固定随机种子切分，保证两集合零交集、各类别在 Holdout 集中都有代表样本，且相同 `seed` 两次调用结果一致。

    ??? note "参考解答"

        使用独立的 `random.Random(seed)` 实例避免污染全局随机状态，并按排序后的类别名依次洗牌切分，即可保证跨运行完全可复现：

        ```python
        import random
        from collections import defaultdict
        from dataclasses import dataclass


        @dataclass(frozen=True)
        class EvalSample:
            sample_id: str
            category: str


        def stratified_split(
            samples: list[EvalSample],
            *,
            holdout_ratio: float = 0.3,
            seed: int = 2026,
        ) -> tuple[list[EvalSample], list[EvalSample]]:
            if not (0.0 < holdout_ratio < 1.0):
                raise ValueError("holdout_ratio 必须在 (0, 1) 之间")

            rng = random.Random(seed)
            buckets: dict[str, list[EvalSample]] = defaultdict(list)
            for sample in samples:
                buckets[sample.category].append(sample)

            dev_set: list[EvalSample] = []
            holdout_set: list[EvalSample] = []

            for cat in sorted(buckets):
                items = list(buckets[cat])
                rng.shuffle(items)
                n_holdout = max(1, round(len(items) * holdout_ratio)) if len(items) > 1 else 0
                holdout_set.extend(items[:n_holdout])
                dev_set.extend(items[n_holdout:])

            return dev_set, holdout_set


        dataset = [
            *(EvalSample(f"core_{i}", "core") for i in range(10)),
            *(EvalSample(f"unans_{i}", "unanswerable") for i in range(4)),
            *(EvalSample(f"adv_{i}", "adversarial") for i in range(3)),
        ]

        dev_set, holdout_set = stratified_split(dataset, holdout_ratio=0.3, seed=2026)
        print("Dev 数量:", len(dev_set), "| Holdout 数量:", len(holdout_set))
        print("Holdout 样本:", [s.sample_id for s in holdout_set])
        ```

        输出：

        ```text
        Dev 数量: 12 | Holdout 数量: 5
        Holdout 样本: ['adv_2', 'core_0', 'core_6', 'core_2', 'unans_1']
        ```

??? question "习题 3：构建月度 Token 成本与缓存命中收益模拟器"

    假设某 RAG 问答服务每天处理 `50_000` 次请求，每次请求平均包含 `3_000` 个输入 Token 和 `350` 个输出 Token。请编写纯标准库函数 `estimate_monthly_cost(*, daily_requests, input_tokens, cached_ratio, output_tokens, pricing, days=30)`，分别计算未命中缓存（`cached_ratio=0.0`）与命中 `70%` 静态前缀缓存（`cached_ratio=0.70`）两种情况下的 30 天费用及节省比例。

    ??? note "参考解答"

        按 `cached_ratio` 拆分常规输入和缓存输入后分别乘以对应单价，即可估算不同缓存命中率下的月度费用边界：

        ```python
        from dataclasses import dataclass


        @dataclass(frozen=True)
        class PricingTier:
            input_per_1m: float
            cached_input_per_1m: float
            output_per_1m: float


        def estimate_monthly_cost(
            *,
            daily_requests: int,
            input_tokens: int,
            cached_ratio: float,
            output_tokens: int,
            pricing: PricingTier,
            days: int = 30,
        ) -> float:
            if not (0.0 <= cached_ratio <= 1.0):
                raise ValueError("cached_ratio 必须在 [0, 1] 之间")
            total_requests = daily_requests * days
            cached_tokens = input_tokens * cached_ratio
            uncached_tokens = input_tokens - cached_tokens
            cost_per_req = (
                uncached_tokens * pricing.input_per_1m
                + cached_tokens * pricing.cached_input_per_1m
                + output_tokens * pricing.output_per_1m
            ) / 1_000_000.0
            return round(cost_per_req * total_requests, 2)


        tier = PricingTier(input_per_1m=0.40, cached_input_per_1m=0.10, output_per_1m=1.60)
        no_cache = estimate_monthly_cost(
            daily_requests=50_000,
            input_tokens=3_000,
            cached_ratio=0.0,
            output_tokens=350,
            pricing=tier,
        )
        with_cache = estimate_monthly_cost(
            daily_requests=50_000,
            input_tokens=3_000,
            cached_ratio=0.70,
            output_tokens=350,
            pricing=tier,
        )
        saved = round(no_cache - with_cache, 2)
        saved_pct = round((saved / no_cache) * 100.0, 1)
        print(f"无缓存: USD {no_cache} | 70% 缓存: USD {with_cache} | 月省: USD {saved} ({saved_pct}%)")
        ```

        输出：

        ```text
        无缓存: USD 2640.0 | 70% 缓存: USD 1695.0 | 月省: USD 945.0 (35.8%)
        ```

## 参考资料

- [OpenAI Evaluation Best Practices](https://platform.openai.com/docs/guides/evaluation-best-practices)
- [Anthropic: Demystifying Evals for AI Agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
- [Zheng et al., Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena (NeurIPS 2023)](https://arxiv.org/abs/2306.05685)
- [Python 官方文档：random 伪随机数生成](https://docs.python.org/3/library/random.html)
- [Python 官方文档：statistics 数学统计函数](https://docs.python.org/3/library/statistics.html)
