# 本地检索与 RAG

本文记录本地检索增强生成（RAG）的技术选型边界、文档切块与增量索引、BM25 与稠密向量的混合检索（RRF）、两阶段重排、嵌入式向量存储的预过滤，以及生成约束与错误根因定位。标准库示例基于 Python 3.14（兼容 Python 3.12+），生态示例涉及 `lancedb`。

## RAG、长上下文与微调的选型边界 { #rag-vs-vs-fine-tuning }

当业务需要让大模型掌握私有资料或特定任务能力时，RAG、直接长上下文与模型微调对应的是不同维度的问题，不能混为一谈：

| 对比维度 | RAG（检索增强生成） | 直接长上下文（Long Context） | 模型微调（Fine-tuning / LoRA） |
| :--- | :--- | :--- | :--- |
| **主要优势** | 知识支持分钟级增量更新、便于逐句溯源引用、支持按租户或角色隔离权限、单次推理输入 Token 成本低 | 无需维护索引；适合一次性通读少量完整文档做跨章节对比与归纳 | 改变模型输出风格、领域术语习惯、固定格式抽取能力，或将大模型能力蒸馏到小模型 |
| **主要局限** | 检索链路存在召回上限；跨几十篇文档做全局统计汇总能力较弱 | 文档总量超出单窗容量时不可行；无缓存时预填充（Prefill）延迟和费用高，且存在中间内容遗忘（Lost in the Middle） | 不适合灌注频繁变化的动态事实；训练周期与成本高，难以可靠删除单条过期知识，且仍会产生幻觉 |
| **适用场景** | 客服知识库、技术文档问答、多租户企业搜索、法规合同条款查询 | 单份财报精读、单个代码仓 PR 全量评审、临时附件对比 | 固定垂直格式抽取提速、行业话术风格对齐、私有小模型降本 |

通常可以按三个条件做初步判断：需要查动态事实、要求出处追溯和权限隔离时优先用 RAG；文档总量不大（例如固定 1–3 份核心手册）且可命中 Prompt Cache 时，直接放进长上下文往往更简单稳定；只有确实要调整输出风格、推理习惯或做模型蒸馏时，才评估微调（微调后的模型同样可以与 RAG 结合使用）。

## 数据摄取、切块与增量索引 { #ingestion-pipeline }

RAG 系统的效果上限很大程度取决于离线建索引的质量。每条入库片段都需要保留来源、版本、位置和访问范围，文档修改或删除时必须能同步替换或清理旧片段。

### 四种常用切块策略

| 切块策略 | 工作方式 | 优点 | 局限与适用场景 |
| :--- | :--- | :--- | :--- |
| **固定长度 + Overlap 滑窗** | 按固定字符或 Token 数切分，相邻块保留 10%–20% 重叠 | 实现简单，块长均匀 | 容易在句子、表格或代码块中间截断；仅适合无结构纯文本兜底 |
| **结构化切块（Markdown / 标题树）** | 先按 `#` / `##` / `###` 标题或 HTML 节点拆分，并把父级标题路径拼到块头 | 语义边界完整，章节上下文不丢失 | 单个章节过长时仍需二次拆分；技术文档与手册优先选择 |
| **递归字符切块（Recursive Splitting）** | 按分隔符优先级列表（如 `["\n\n", "\n", "。", " ", ""]`）逐级拆分，直到满足长度上限 | 兼顾自然段落边界与长度约束 | 跨页表格仍需专门解析；通用非结构化文本的默认选择 |
| **父子文档切块（Small-to-Big）** | 索引阶段切成小块（Child，如 150–250 Token）提升向量检索精度；命中后按 `parent_id` 取回对应大块（Parent，如 800–1200 Token）交给模型 | 兼顾小块检索精准与大块生成上下文完整 | 需要维护 `child -> parent` 映射关系；中大型生产知识库常用 |

切块大小（Chunk Size）与召回条数（Top-K）需要平衡：

- 块过小（如低于 100 Token）时，上下文支离破碎，代词失去指代对象，模型看到片段也无法还原因果；
- 块过大（如超过 1500 Token）时，单个向量被迫压缩多个不相关主题，语义表征变模糊导致检索命中率下降，还会引入过多无关文本；
- 通用中英文文档可以从 **300–600 Token、10%–15% Overlap** 或 **Small-to-Big（子块 200 Token / 父块 1000 Token）** 起步，再结合离线 Recall@K 评测结果微调。

### 元数据字段与增量同步

不要只把裸文本写入索引。每个 Chunk 都应绑定结构化元数据，支撑引用溯源、权限过滤与增量更新：

| 元数据字段 | 工程用途 |
| :--- | :--- |
| `doc_id` / `chunk_id` | 文档与分片的稳定唯一主键，用于按文档粒度覆盖更新和删除 |
| `source_title` / `uri` | 原始文档标题或地址，供前端渲染来源链接 |
| `section` | 章节面包屑路径（如 `"故障排查 > 支付网关 > 超时重试"`），拼在文本前部可明显改善检索匹配 |
| `page` / `line_range` | PDF 页码或源文件起止行号，支撑精确内联引用（如 `[doc_3#p12]`） |
| `tenant_id` / `acl_roles` | 租户与可见权限标签，供检索阶段做元数据预过滤，防止越权泄露 |
| `updated_at` | 最后修改时间，用于时间范围过滤或过期文档降权 |
| `content_hash` | 文本内容的 SHA-256 哈希；增量同步时先比对哈希，未变化分片跳过 Embedding 计算 |

## 混合检索、RRF 融合与两阶段重排 { #hybrid-search }

### 纯稠密向量检索的盲区

文本嵌入（Embedding）模型把文本映射到高维稠密向量（常见 1024 或 1536 维），通过余弦相似度度量语义接近程度。它很擅长处理同义改写和口语化查询（例如用“怎么把钱退回来”命中“售后原路退款流程”）。

但纯稠密向量对精确字面符号并不敏感：当用户搜索精确错误码 `ERR_4092`、工单号 `INC-2026-8841`、芯片型号 `STM32F407` 或配置项 `tcp_tw_reuse` 时，嵌入模型常把所有故障排查类段落映射到相近区域，结果召回一堆 `ERR_4091`、`ERR_5003`，反而把包含 `ERR_4092` 的段落排到后面。

### 倒数排名融合（RRF）

补齐上述短板的标准做法是**混合检索（Hybrid Search）**：同时运行稀疏关键词检索（BM25，基于词频、逆文档频率和文档长度归一化，擅长精确标识符）与稠密向量检索，再合并两路结果。

由于 BM25 的无界得分（例如 `0` 到 `25.4`）与余弦相似度（`-1.0` 到 `1.0`）量纲完全不同，直接按权重相加很难调参且分布不稳定。**倒数排名融合（Reciprocal Rank Fusion，RRF）** 不使用原始分数，只按各路候选的名次（从 `1` 开始）计算融合得分：

$$\text{RRF}(d) = \sum_{r \in \mathcal{R}} \frac{1}{k + \text{rank}_r(d)}$$

其中平滑常数 `k` 在工程中通常取 `60`，既照顾靠前名次，又避免单路第一名压倒两路都靠前的候选。下面用较小的 `k = 10` 直观展示两份榜单的融合过程：

```python
from collections import defaultdict

rankings = [["A", "B", "C"], ["B", "D", "A"]]
scores: defaultdict[str, float] = defaultdict(float)

for ranking in rankings:
    for rank, doc_id in enumerate(ranking, start=1):
        scores[doc_id] += 1 / (10 + rank)

for doc_id in sorted(scores, key=lambda d: (-scores[d], d)):
    print(doc_id, round(scores[doc_id], 4))
```

输出：

```text
B 0.1742
A 0.1678
D 0.0833
C 0.0769
```

`B` 在两份榜单中分别排第 2 和第 1，得分为 `1/12 + 1/11 ≈ 0.1742`，略高于排第 1 和第 3 的 `A`。使用 RRF 时有两点需要注意：如果单路榜单中同一片段重复出现，应先去重再分配名次；RRF 只反映候选之间的相对排序，不代表第一名一定足以回答问题，访问权限与时间范围必须作为过滤条件处理，不能靠排名分数替代。检索指标的计算见 [RAG 与检索评估](../../../AI/04-llm-and-alignment/retrieval.md)。

### 迷你 BM25 + 向量 + RRF 混合检索演示

下面这段纯标准库代码实现了极简 BM25、余弦向量检索与 RRF 融合器，对比纯向量与混合检索在精确错误码查询和口语改写查询上的表现：

```python
import math
import re
from collections import Counter
from dataclasses import dataclass

TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    """中英文混合分词：英文/数字/错误码按完整标识符切分，中文按单字切分。"""
    return [tok.lower() for tok in TOKEN_PATTERN.findall(text)]


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    section: str
    text: str
    # 4 维手工语义特征向量: [故障报错, 退款账单, 部署配置, 权限安全]
    embedding: tuple[float, float, float, float]


def cosine_similarity(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class MiniBM25:
    def __init__(self, chunks: list[Chunk], *, k1: float = 1.5, b: float = 0.75) -> None:
        self._chunks = chunks
        self._k1 = k1
        self._b = b
        self._doc_tokens = [tokenize(f"{c.section} {c.text}") for c in chunks]
        self._doc_lens = [len(toks) for toks in self._doc_tokens]
        self._avgdl = sum(self._doc_lens) / max(len(self._doc_lens), 1)
        self._tfs = [Counter(toks) for toks in self._doc_tokens]

        df: Counter[str] = Counter()
        for tf in self._tfs:
            for term in tf:
                df[term] += 1

        n_docs = len(chunks)
        self._idf = {
            term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def search(self, query: str, *, top_k: int = 5) -> list[tuple[str, float]]:
        q_terms = tokenize(query)
        scored: list[tuple[str, float]] = []
        for idx, chunk in enumerate(self._chunks):
            tf_map = self._tfs[idx]
            dl = self._doc_lens[idx]
            score = 0.0
            for term in q_terms:
                tf = tf_map.get(term, 0)
                if tf == 0:
                    continue
                idf = self._idf.get(term, 0.0)
                denom = tf + self._k1 * (1.0 - self._b + self._b * (dl / max(self._avgdl, 1e-9)))
                score += idf * (tf * (self._k1 + 1.0)) / denom
            if score > 0.0:
                scored.append((chunk.chunk_id, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_k]


def dense_search(
    chunks: list[Chunk],
    query_vec: tuple[float, float, float, float],
    *,
    top_k: int = 5,
) -> list[tuple[str, float]]:
    scored = [(c.chunk_id, cosine_similarity(query_vec, c.embedding)) for c in chunks]
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored[:top_k]


def rrf_fuse(
    ranked_lists: list[list[tuple[str, float]]],
    *,
    k: int = 60,
    top_k: int = 5,
) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ranking in ranked_lists:
        seen: set[str] = set()
        rank = 0
        for doc_id, _raw_score in ranking:
            if doc_id in seen:
                continue
            seen.add(doc_id)
            rank += 1
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    fused = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return fused[:top_k]


CORPUS = [
    Chunk("c1", "网关排障", "遇到 ERR_4091 表示上游 TLS 握手超时，请检查证书链。", (0.98, 0.05, 0.15, 0.10)),
    Chunk("c2", "网关排障", "遇到 ERR_4092 表示连接池耗尽，请调大 max_pool_size 并检查连接泄漏。", (0.92, 0.05, 0.30, 0.05)),
    Chunk("c3", "网关排障", "遇到 ERR_5003 表示后端节点内存溢出 OOM。", (0.96, 0.05, 0.18, 0.05)),
    Chunk("c4", "售后政策", "用户申请原路退回款项需在签收后 7 日内提交工单审核。", (0.05, 0.98, 0.05, 0.10)),
    Chunk("c5", "权限说明", "最小权限原则要求每个租户使用独立只读 Token 查询。", (0.05, 0.05, 0.10, 0.98)),
]

bm25 = MiniBM25(CORPUS)

# 场景 A：精确错误码查询 "ERR_4092 怎么处理"
err_vec = (0.99, 0.02, 0.10, 0.05)
vec_a = dense_search(CORPUS, err_vec, top_k=5)
bm25_a = bm25.search("ERR_4092 怎么处理", top_k=5)
hybrid_a = rrf_fuse([vec_a, bm25_a], k=60, top_k=3)
print("错误码查询 -> 向量 Top-3:", [cid for cid, _ in vec_a[:3]])
print("错误码查询 -> BM25 Top-3:", [cid for cid, _ in bm25_a[:3]])
print("错误码查询 -> RRF  Top-3:", [cid for cid, _ in hybrid_a])

# 场景 B：口语语义改写 "买了东西不想要怎么拿回钱"
refund_vec = (0.02, 0.99, 0.02, 0.05)
vec_b = dense_search(CORPUS, refund_vec, top_k=5)
bm25_b = bm25.search("买了东西不想要怎么拿回钱", top_k=5)
hybrid_b = rrf_fuse([vec_b, bm25_b], k=60, top_k=3)
print("口语改写   -> 向量 Top-3:", [cid for cid, _ in vec_b[:3]])
print("口语改写   -> BM25 Top-3:", [cid for cid, _ in bm25_b[:3]])
print("口语改写   -> RRF  Top-3:", [cid for cid, _ in hybrid_b])
```

输出：

```text
错误码查询 -> 向量 Top-3: ['c1', 'c3', 'c2']
错误码查询 -> BM25 Top-3: ['c2']
错误码查询 -> RRF  Top-3: ['c2', 'c1', 'c3']
口语改写   -> 向量 Top-3: ['c4', 'c5', 'c2']
口语改写   -> BM25 Top-3: ['c5', 'c4']
口语改写   -> RRF  Top-3: ['c4', 'c5', 'c2']
```

在错误码查询中，纯向量把目标片段 `c2` 排在了第 3 位，而 BM25 精准命中 `c2`，经 RRF 融合后 `c2` 上升到第 1 位；在口语改写查询中，BM25 因单字偶然重合把无关片段 `c5` 排在前面，而向量召回将 `c4` 排在首位，RRF 融合后仍由 `c4` 排第 1 位，两路结果形成互补。

### 两阶段检索：粗排召回与 Cross-Encoder 精排

常规 Embedding 检索属于 **Bi-Encoder（双塔编码）**：问题和文档分别独立编码为向量，在编码阶段互不可见。优点是百万级分片也能快速检索，缺点是丢失了词元级别的细粒度交叉语义。

生产环境通常采用两阶段检索：

1. **第一阶段（粗排召回）**：通过元数据预过滤 + 混合检索（Vector + BM25 + RRF）快速召回 Top-30 到 Top-50 候选，优先保证高召回率；
2. **第二阶段（精排重排）**：把 `(query, chunk)` 两两拼接送入 **Cross-Encoder 重排模型**（如 `bge-reranker-v2-m3`、Cohere Rerank、Jina Reranker），在问题与段落词元间做完整交互打分，最后截断 Top-3 到 Top-5 交给大模型生成回答。

引入精排既能提升问答相关性，也能减少喂入大模型的无关上下文 Token。

## 本地向量存储与元数据预过滤 { #_3 }

在比较或重建向量索引前，需要统一四个前置条件：嵌入模型及版本、向量维度、距离度量（余弦、内积或 L2）和向量归一化方式。任意一项不一致，检索分数都会失效。

对于单机开发、桌面应用或中小规模服务（十万到数百万级分片），嵌入式本地向量库通常足以胜任，不必过早引入分布式集群：

| 方案 | 存储架构与运行模式 | 主要优势 | 局限与适用场景 |
| :--- | :--- | :--- | :--- |
| **`LanceDB`** | 基于 Apache Arrow 与 Lance 列式磁盘格式；嵌入式免独立服务，也可切到对象存储 | 内存占用低（按需从磁盘读取）、原生支持向量 + 全文 FTS 混合检索与 SQL 预过滤、支持版本回溯 | 生态相对较新；适合本地与中大规模 Python RAG |
| **`Chroma`** | 本地持久化（SQLite + HNSW 索引）或轻量 HTTP 服务 | 上手快、API 简洁、原型和教学资料丰富 | 百万级以上内存占用偏高；复杂混合检索不如 LanceDB 原生 |
| **`sqlite-vec`** | 纯 C 编写的 SQLite 扩展，直接嵌入 `.sqlite` 单文件 | 无额外基础设施、与业务关系表共享 ACID 事务和 SQL JOIN、部署最轻 | 主打全表扫描或量化索引，超大规模高并发写入弱于专用列式引擎 |

### 预过滤（Pre-filtering）的必要性

多租户隔离和权限过滤必须在向量检索前执行（Pre-filtering），而不是先召回 Top-K 再过滤（Post-filtering）。如果采用后过滤，当符合当前租户条件的文档占比较低、或者粗排 Top-10 恰好全属于其他租户时，过滤后会直接返回 0 条结果。上线前应专门测试“满足过滤条件的候选较少”时的实际召回率。

下面演示在 `lancedb`（需安装 `lancedb`）中使用 `prefilter=True` 执行租户隔离混合检索，并对过滤字段做严格字符校验防止过滤表达式注入：

```python
# 生态示例（需安装 lancedb）
import lancedb


def query_tenant_docs(
    db_path: str,
    query_vector: list[float],
    query_text: str,
    tenant_id: str,
) -> list[dict[str, object]]:
    if not tenant_id or not tenant_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError(f"非法 tenant_id: {tenant_id!r}")

    db = lancedb.connect(db_path)
    table = db.open_table("knowledge_chunks")

    results = (
        table.search(query_type="hybrid")
        .vector(query_vector)
        .text(query_text)
        .where(f"tenant_id = '{tenant_id}' AND is_active = true", prefilter=True)
        .limit(10)
        .to_list()
    )
    return results
```

## 证据约束与错误根因定位 { #_4 }

召回正确材料之后，还要约束生成阶段忠实使用证据，避免模型把“预计恢复”改写成“已恢复”或用预训练记忆补全过时数字。

### 生成层的三条约束规则

在 `developer` / `system` 提示词中，应明确写出以下三条边界：

1. **封闭世界假设**：仅根据 `<context>` 标签内提供的参考资料回答，不使用预训练记忆补充缺失细节。
2. **强制内联引用**：每条关键事实陈述后附带对应来源编号（如 `[doc_3#p12]`），不得编造上下文中未出现的编号。
3. **显式拒答条款**：当 `<context>` 中证据不足或资料互相矛盾时，直接说明当前知识库缺少足够证据，并指出缺失项，不猜测或编造数字与步骤。

### 区分检索失败与生成幻觉

排查错误回答时，不要急着修改提示词或更换更大的模型。第一步应核对日志中送给模型的 Top-K 证据里是否包含正确答案，并将问题分类记录——资料本身不存在、检索遗漏、排序落后与模型误读分别对应不同的修复手段：

| 正确答案是否在送给 LLM 的 Top-K 片段里 | 根因分类 | 典型现象 | 对应修复方向 |
| :--- | :--- | :--- | :--- |
| **否（Top-K 里没有）** | **资料缺失或检索失败** | 模型正确拒答，但文档实际存在；或模型拿无关片段凑答案 | 确认知识库是否缺漏文档；检查解析是否漏掉表格与标题；改进切块（标题树或 Small-to-Big）；引入 BM25 + 向量混合检索与 Reranker；核查元数据预过滤是否过严 |
| **是（Top-K 里已有）** | **生成层幻觉或漏读** | 证据明确写着“7 天内可退”，模型答成“15 天”或漏掉限定条件 | 压缩输入噪音片段（经重排后只喂 Top-3 ~ Top-5）；调低 `temperature` 至 `0.0`–`0.2`；要求先摘录原句并强制内联引用；在输出前加引用真实性程序校验；必要时换用指令遵循更强的模型 |

## 习题 { #_6 }

??? question "习题 1：实现带标题面包屑与内容哈希的 Markdown 结构化切块器"

    请用纯标准库编写函数 `chunk_markdown(doc_id, markdown_text, *, max_chars=120)`：

    1. 按 `#` / `##` / `###` 标题追踪当前章节面包屑路径（例如 `"部署指南 > 数据库 > 连接池"`）；
    2. 在每个章节内按段落（`\n\n`）聚合为不超过 `max_chars` 的 Chunk；
    3. 为每个 Chunk 生成 `chunk_id`，保留 `doc_id`、`section` 和 `content_hash`（SHA-256 前 16 位），并把面包屑标题拼在检索正文前部。

    ??? note "参考解答"

        使用栈维护当前激活的标题层级，遇到同级或更高级标题时弹出栈顶，就能准确维护每个段落所属的章节面包屑：

        ```python
        import hashlib
        import re
        from dataclasses import dataclass

        HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")


        @dataclass(frozen=True)
        class MarkdownChunk:
            chunk_id: str
            doc_id: str
            section: str
            text: str
            content_hash: str


        def chunk_markdown(
            doc_id: str,
            markdown_text: str,
            *,
            max_chars: int = 120,
        ) -> list[MarkdownChunk]:
            heading_stack: list[tuple[int, str]] = []
            sections: list[tuple[str, list[str]]] = []
            current_lines: list[str] = []

            def flush_section() -> None:
                if not current_lines:
                    return
                section_path = " > ".join(title for _, title in heading_stack) or "正文"
                body = "\n".join(current_lines).strip()
                if body:
                    paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
                    sections.append((section_path, paragraphs))
                current_lines.clear()

            for line in markdown_text.splitlines():
                match = HEADING_RE.match(line)
                if match:
                    flush_section()
                    level = len(match.group(1))
                    title = match.group(2)
                    while heading_stack and heading_stack[-1][0] >= level:
                        heading_stack.pop()
                    heading_stack.append((level, title))
                else:
                    current_lines.append(line)
            flush_section()

            chunks: list[MarkdownChunk] = []
            seq = 0
            for section_path, paragraphs in sections:
                buf: list[str] = []
                buf_len = 0
                for para in paragraphs:
                    if buf and buf_len + len(para) + 2 > max_chars:
                        seq += 1
                        full_text = f"[{section_path}]\n" + "\n\n".join(buf)
                        digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()[:16]
                        chunks.append(MarkdownChunk(f"{doc_id}#c{seq}", doc_id, section_path, full_text, digest))
                        buf = [para]
                        buf_len = len(para)
                    else:
                        buf.append(para)
                        buf_len += len(para) + 2
                if buf:
                    seq += 1
                    full_text = f"[{section_path}]\n" + "\n\n".join(buf)
                    digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()[:16]
                    chunks.append(MarkdownChunk(f"{doc_id}#c{seq}", doc_id, section_path, full_text, digest))

            return chunks


        sample_md = "\n".join(
            [
                "# 部署指南",
                "",
                "## 数据库",
                "### 连接池",
                "建议将 max_pool_size 设置为 CPU 核心数的 4 倍。",
                "",
                "如果频繁出现 ERR_4092，请检查是否有事务未及时提交。",
                "",
                "## 缓存",
                "Redis 建议开启 AOF 持久化并配置 maxmemory-policy。",
            ]
        )

        for chunk in chunk_markdown("ops_guide", sample_md, max_chars=45):
            print(chunk.chunk_id, "|", chunk.section, "|", chunk.content_hash)
        ```

        输出：

        ```text
        ops_guide#c1 | 部署指南 > 数据库 > 连接池 | f11054e629e533c2
        ops_guide#c2 | 部署指南 > 数据库 > 连接池 | e9c64932476919ae
        ops_guide#c3 | 部署指南 > 缓存 | 341fee6730dffb47
        ```

??? question "习题 2：实现基于 `content_hash` 的增量索引差异计算器"

    知识库日常只有少数文档增删改，全量重建 Embedding 会带来不必要的费用和检索空窗。请编写纯标准库函数 `plan_incremental_sync(existing_hashes, incoming_hashes)`，对比旧索引与新扫描的 `{chunk_id: content_hash}` 字典，返回 `to_insert`、`to_update`、`to_delete` 三个有序列表以及未变更条数 `unchanged_count`。

    ??? note "参考解答"

        只需对新旧哈希表做一次线性遍历即可精确识别新增、更新、删除与跳过四类状态：

        ```python
        from dataclasses import dataclass


        @dataclass(frozen=True)
        class SyncPlan:
            to_insert: list[str]
            to_update: list[str]
            to_delete: list[str]
            unchanged_count: int


        def plan_incremental_sync(
            existing_hashes: dict[str, str],
            incoming_hashes: dict[str, str],
        ) -> SyncPlan:
            to_insert: list[str] = []
            to_update: list[str] = []
            unchanged = 0

            for cid, new_hash in incoming_hashes.items():
                old_hash = existing_hashes.get(cid)
                if old_hash is None:
                    to_insert.append(cid)
                elif old_hash != new_hash:
                    to_update.append(cid)
                else:
                    unchanged += 1

            to_delete = sorted(cid for cid in existing_hashes if cid not in incoming_hashes)
            return SyncPlan(
                to_insert=sorted(to_insert),
                to_update=sorted(to_update),
                to_delete=to_delete,
                unchanged_count=unchanged,
            )


        old_index = {"doc1#c1": "aaa", "doc1#c2": "bbb", "doc2#c1": "ccc"}
        new_scan = {"doc1#c1": "aaa", "doc1#c2": "bbb_v2", "doc3#c1": "ddd"}
        print(plan_incremental_sync(old_index, new_scan))
        ```

        输出：

        ```text
        SyncPlan(to_insert=['doc3#c1'], to_update=['doc1#c2'], to_delete=['doc2#c1'], unchanged_count=1)
        ```

??? question "习题 3：编写生成层引用真实性校验器"

    模型在回答中可能编造上下文里不存在的引用编号（例如上下文只有 `[doc_1#p2]` 和 `[doc_2#p5]`，却输出 `[doc_9#p1]`）。请用正则表达式编写函数 `verify_citations(answer_text, valid_citation_ids, *, is_abstention=False)`，提取所有形如 `[id]` 的引用标记，校验是否包含伪造引用，以及非拒答情况下是否缺失引用。

    ??? note "参考解答"

        在把回答展示给用户之前做一次零成本的正则校验，可以及时拦截伪造引用或无依据回答并触发重试或降级：

        ```python
        import re
        from dataclasses import dataclass

        CITATION_RE = re.compile(r"\[([a-zA-Z0-9_#-]+)\]")


        @dataclass(frozen=True)
        class CitationCheck:
            is_valid: bool
            cited_ids: tuple[str, ...]
            invalid_ids: tuple[str, ...]
            reason: str


        def verify_citations(
            answer_text: str,
            valid_citation_ids: set[str],
            *,
            is_abstention: bool = False,
        ) -> CitationCheck:
            cited = tuple(dict.fromkeys(CITATION_RE.findall(answer_text)))
            invalid = tuple(cid for cid in cited if cid not in valid_citation_ids)

            if invalid:
                return CitationCheck(False, cited, invalid, f"存在上下文之外的引用: {invalid}")
            if not is_abstention and not cited:
                return CitationCheck(False, cited, (), "非拒答内容缺少来源引用")
            return CitationCheck(True, cited, (), "引用校验通过")


        valid_pool = {"doc_1#p2", "doc_2#p5"}
        cases = [
            ("正常引用", "连接池耗尽请调大 max_pool_size [doc_1#p2]。", False),
            ("伪造引用", "系统默认超时 30 秒 [doc_9#p1]。", False),
            ("缺少引用", "系统默认超时 30 秒。", False),
            ("合规拒答", "当前知识库中未找到足够证据回答该问题。", True),
        ]
        for label, text, abstained in cases:
            res = verify_citations(text, valid_pool, is_abstention=abstained)
            print(f"{label}: is_valid={res.is_valid}, reason={res.reason}")
        ```

        输出：

        ```text
        正常引用: is_valid=True, reason=引用校验通过
        伪造引用: is_valid=False, reason=存在上下文之外的引用: ('doc_9#p1',)
        缺少引用: is_valid=False, reason=非拒答内容缺少来源引用
        合规拒答: is_valid=True, reason=引用校验通过
        ```

## 参考资料

- [LanceDB Python 官方文档](https://lancedb.github.io/lancedb/python/python/)
- [LanceDB 混合检索与预过滤文档](https://lancedb.github.io/lancedb/hybrid_search/hybrid_search/)
- [Chroma 官方文档](https://docs.trychroma.com/)
- [sqlite-vec 官方文档](https://alexgarcia.xyz/sqlite-vec/)
- [Cormack et al., Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods (SIGIR 2009)](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf)
