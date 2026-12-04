# 本地 RAG 与向量检索系统

大语言模型的参数知识永远停留在预训练截止日期，而且它天然看不到你的私有企业文档、最新 API 变更记录或本地个人知识库。**RAG（Retrieval-Augmented Generation，检索增强生成）**的核心思想朴素而强大：**不要指望模型死记硬背所有事实，而是在回答问题前，先从外部知识库精准检索出最相关的原文片段，附带出处塞进上下文，要求模型“只基于这些证据作答”。**

本篇从离线索引管线切入，系统拆解文档切块策略、元数据保留、稠密向量与 BM25 混合检索（Hybrid Search + RRF）、两阶段重排（Reranking）、本地向量库选型（`Chroma` / `LanceDB` / `sqlite-vec`），以及线上防幻觉与故障根因定位方法。

```mermaid
flowchart LR
    subgraph Offline["离线索引管线（Ingestion）"]
        Raw["原始文档\nMarkdown / PDF / HTML"] --> Clean["清洗去噪 + 结构解析"]
        Clean --> Chunk["切块 Chunking\n+ 绑定元数据 & 内容哈希"]
        Chunk --> DualIndex["双路建索引\n稠密向量 Embedding + BM25 倒排"]
    end

    subgraph Online["在线检索与生成（Query）"]
        Q["用户提问"] --> Hybrid["混合检索（粗排 Top-50）\n元数据预过滤 + Vector + BM25 -> RRF 融合"]
        DualIndex --> Hybrid
        Hybrid --> Rerank["Cross-Encoder 精排重排\n截断 Top-5 高相关片段"]
        Rerank --> Gen["带引用约束与拒答条款的生成\n输出答案 + [doc_id#loc] 溯源"]
    end
```

---

## 何时用 RAG vs 长上下文 vs 微调（Fine-tuning）

面对“如何让模型掌握私有知识或特定领域能力”，很多团队一上来就想微调模型，或者把几百份文档硬塞进百万 Token 窗口。其实三者解决的是完全不同维度的问题：

| 对比维度 | RAG（检索增强生成） | 直接长上下文（Long Context） | 模型微调（Fine-tuning / LoRA） |
| :--- | :--- | :--- | :--- |
| **核心优势** | 知识**分钟级增量更新**、天然支持逐句溯源引用、按用户权限（RBAC）隔离数据、单次推理 Token 成本低 | 零索引维护成本；适合一次性通读几份完整文档做跨章节全局对比与归纳 | 改变模型的**行为风格、领域术语习惯、特定输出格式**或小模型蒸馏降本 |
| **主要短板** | 检索链路有召回上限；跨数十篇文档的全局统计/归纳较弱 | 知识库超过单窗容量不可行；无缓存时每次预填充（Prefill）延迟与费用极高；存在“中间遗忘（Lost in the Middle）” | **不适合灌注频繁变化的动态事实！** 训练周期长、成本高、无法可靠删除单条过期知识，且仍会幻觉 |
| **典型适用场景** | 客服知识库、技术文档问答、多租户企业搜索、法规合同条款查询 | 单份 100 页财报精读、单个代码仓 PR 全量评审、临时附件对比 | 固定垂直格式抽取提速、医疗/法律话术风格对齐、将大模型能力蒸馏到私有小模型 |

!!! tip "实用选型口诀"
    - **要查“事实”且文档会更新、需要出处与权限隔离** → 首选 **RAG**；
    - **文档总量很小（例如固定 1–3 份核心手册）且配合 Prompt Caching** → 直接用 **长上下文** 往往比折腾复杂检索更稳；
    - **要改“说话风格、推理习惯或把贵模型压缩成便宜小模型”** → 再考虑 **Fine-tuning**（并且微调后仍可与 RAG 叠加使用）。

---

## 离线索引管线（Ingestion Pipeline）

行业里流传一句铁律：**Garbage In, Garbage Out（垃圾进，垃圾出）**。80% 的线上 RAG 问答效果不佳，根源不在大模型不够聪明，而在离线解析与切块阶段就把原文结构切碎了——例如把表格标题和表体拆到两个 Chunk 里、把代码注释和函数体腰斩，或者把页眉页脚噪点反复索引进向量库。

### 四种主流切块策略（Chunking）深度对比

| 切块策略 | 工作原理 | 优点 | 缺陷与适用场景 |
| :--- | :--- | :--- | :--- |
| **固定长度 + Overlap 滑窗** | 按固定字符/Token 数（如 500 Token）切分，相邻块保留 10%–20% 重叠 | 实现最简单，块长高度均匀 | 容易在句子、表格或代码块中间硬腰斩；仅作无结构纯文本兜底 |
| **结构化切块（Markdown / 标题树）** | 先按 `#` / `##` / `###` 标题或 HTML 节点拆分，同时把父级标题路径拼入块头 | 语义边界极其完整，标题上下文不丢失 | 单个章节过长时仍需二次细分；**技术文档/手册首选！** |
| **递归字符切块（Recursive Splitting）** | 按分隔符优先级列表（`["\n\n", "\n", "。", " ", ""]`）逐级递归拆分，直到满足目标长度 | 兼顾段落/句子自然边界与最大长度约束 | 对跨页表格仍需专门解析；通用非结构化文本默认推荐 |
| **父子文档切块（Small-to-Big）** | 建索引时把文档切成**小块（Child，如 150–250 Token）**做高精度向量检索；命中后按 `parent_id` 还原对应的**大块（Parent，如 800–1200 Token）**喂给 LLM | **兼得“小块检索精准”与“大块生成上下文完整”** | 需维护 `child -> parent` 映射关系；中大型生产 RAG 强烈推荐 |

#### 切块大小（Chunk Size）与 Top-K 的核心权衡

- **Chunk 太小（如 < 100 Token）**：语义支离破碎，代词（“它”“上述方案”）失去指代对象，模型看到片段也无法理解前后因果；
- **Chunk 太大（如 > 1500 Token）**：单个向量被迫压缩太多不相关主题，导致语义被稀释（Embedding 模糊），检索命中率反而下降，而且塞入大量无关段落会稀释模型注意力；
- **工程起点基线**：普通中文/中英混合文档建议从 **300–600 Token、10%–15% Overlap** 或 **Small-to-Big（子块 200 Token / 父块 1000 Token）**起步，再配合第 4 篇的离线 Recall@K 评测数据微调，切忌拍脑袋定参数。

### 元数据保留与增量更新铁律

不要只把一段裸文本丢进向量库！每一个入库的 Chunk 都必须绑定完整元数据，满足**引用溯源、权限过滤与增量同步**三大生产需求：

| 必备元数据字段 | 作用与工程价值 |
| :--- | :--- |
| `doc_id` / `chunk_id` | 文档与分片的全局稳定唯一主键，支持按文档粒度精准删除与覆盖更新 |
| `source_title` / `uri` | 原始文档标题或链接，供前端渲染可点击来源卡片 |
| `section` | 章节面包屑路径（如 `"故障排查 > 支付网关 > 超时重试"`），拼在正文前显著提升语义检索精度 |
| `page` / `line_range` | PDF 页码或源文件起止行号，支撑精确内联引用（如 `[doc_3#p12]`） |
| `tenant_id` / `acl_roles` | 租户与可见权限标签，用于检索阶段的**元数据预过滤（Pre-filtering）**防越权泄露 |
| `updated_at` | 文档最后修改时间，用于过期文档降权或时间范围限定查询 |
| `content_hash` | 文本内容的 SHA-256 哈希；**增量同步时对比哈希，未变更文档直接跳过 Embedding 计算，避免每次全量重建烧钱耗时** |

---

## 核心检索技术：混合检索（Hybrid Search）与两阶段重排

### 为什么“纯向量检索”在真实业务里一定会翻车？

文本嵌入（Embedding）模型将一段话映射为高维稠密向量（如 1024 或 1536 维浮点数组），通过**余弦相似度（Cosine Similarity）**度量两段文本在语义空间中的夹角接近程度。它极擅长处理**同义改写与语义泛化**（例如用户搜“怎么把钱退回来”，能召回写着“售后原路退款流程”的段落）。

但纯稠密向量有一个致命盲区——**对精确字面符号极不敏感**：
- 当用户直接搜一个精确错误码 **`ERR_4092`**、工单号 **`INC-2026-8841`**、芯片型号 **`STM32F407`** 或冷门配置项 **`tcp_tw_reuse`** 时，Embedding 模型往往把所有“报错排查类段落”映射到相近的向量区域，结果召回了一堆 `ERR_4091`、`ERR_5003`，唯独漏掉了包含 `ERR_4092` 的真正答案！

### 混合检索黄金组合：BM25 + 稠密向量 + RRF 倒数排名融合

工业界解决上述盲区的标准方案是**混合检索（Hybrid Search）**——同时跑两条互补的检索链路：
1. **稀疏关键词检索（BM25）**：基于词频（TF）、逆文档频率（IDF）和文档长度归一化精确打分，擅长锁定错误码、专有名词、型号与函数名；
2. **稠密向量检索（Dense Vector）**：基于余弦相似度捕捉语义等价、口语改写与跨词表达；
3. **RRF（Reciprocal Rank Fusion，倒数排名融合）**：由于 BM25 的无界得分（例如 `0 ~ 25.4`）与余弦相似度（`-1.0 ~ 1.0`）量纲完全不同，直接加权极难调参且极不稳定。RRF 巧妙地**抛弃原始分数，只用各路召回的名次（Rank，从 1 开始）进行融合**：

$$\text{RRF}(d) = \sum_{r \in \mathcal{R}} \frac{1}{k + \text{rank}_r(d)}$$

其中平滑常数 `k` 通常取 `60`（经验最优值，既奖励排名靠前的文档，又避免单路第一名绝对碾压在两路都排前列的文档）。

### 纯标准库可运行演示：迷你 BM25 + 余弦向量 + RRF 混合检索器

下面这段**纯 Python 标准库代码可直接运行**，在零外部依赖下完整实现了 BM25、余弦向量检索与 RRF 融合器，并实测验证它如何同时解决**精确错误码 `ERR_4092` 检索**与**口语语义改写检索**两类典型场景：

```python
import math
import re
from collections import Counter
from dataclasses import dataclass

TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    """极简中英文混合分词器：英文/数字/错误码按完整标识符切分，中文按单字切分。"""
    return [tok.lower() for tok in TOKEN_PATTERN.findall(text)]


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    section: str
    text: str
    # 为演示无外部模型运行，这里使用 4 维手工语义特征向量:
    # [故障报错, 退款账单, 部署配置, 权限安全]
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
        for rank, (doc_id, _raw_score) in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    fused = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    return fused[:top_k]


# 构造知识库分片（注意前 3 条都属于“故障报错”，向量非常接近，难以仅靠向量区分具体错误码）
CORPUS = [
    Chunk("c1", "网关排障", "遇到 ERR_4091 表示上游 TLS 握手超时，请检查证书链。", (0.98, 0.05, 0.15, 0.10)),
    Chunk("c2", "网关排障", "遇到 ERR_4092 表示连接池耗尽，请调大 max_pool_size 并检查连接泄漏。", (0.92, 0.05, 0.30, 0.05)),
    Chunk("c3", "网关排障", "遇到 ERR_5003 表示后端节点内存溢出 OOM。", (0.96, 0.05, 0.18, 0.05)),
    Chunk("c4", "售后政策", "用户申请原路退回款项需在签收后 7 日内提交工单审核。", (0.05, 0.98, 0.05, 0.10)),
    Chunk("c5", "权限说明", "最小权限原则要求每个租户使用独立只读 Token 查询。", (0.05, 0.05, 0.10, 0.98)),
]

bm25 = MiniBM25(CORPUS)

# 案例 A：精确错误码查询 "ERR_4092 怎么处理"
# 纯向量认为 c1/c3 更偏向“纯粹故障报错”，把真正目标 c2 排到了第 3 名！
err_query_vec = (0.99, 0.02, 0.10, 0.05)
vec_hits_a = dense_search(CORPUS, err_query_vec, top_k=5)
bm25_hits_a = bm25.search("ERR_4092 怎么处理", top_k=5)
hybrid_hits_a = rrf_fuse([vec_hits_a, bm25_hits_a], k=60, top_k=3)

assert vec_hits_a[0][0] != "c2"  # 纯向量翻车：没把 c2 排第一
assert bm25_hits_a[0][0] == "c2"  # BM25 精准锁定精确错误码 ERR_4092
assert hybrid_hits_a[0][0] == "c2"  # RRF 混合融合成功把 c2 抬升至第 1 名！

# 案例 B：口语语义改写查询 "买了东西不想要怎么拿回钱"（与 c4 几乎没有重合关键词）
refund_query_vec = (0.02, 0.99, 0.02, 0.05)
vec_hits_b = dense_search(CORPUS, refund_query_vec, top_k=5)
bm25_hits_b = bm25.search("买了东西不想要怎么拿回钱", top_k=5)
hybrid_hits_b = rrf_fuse([vec_hits_b, bm25_hits_b], k=60, top_k=3)

assert hybrid_hits_b[0][0] == "c4"  # 向量召回兜底语义改写，RRF 将 c4 排第 1 名！
print("混合检索验证通过：错误码 Top-1 =", hybrid_hits_a[0][0], "| 语义改写 Top-1 =", hybrid_hits_b[0][0])
```

### 两阶段检索：粗排（Top-50）→ Cross-Encoder 精排重排（Top-5）

Embedding 检索属于 **Bi-Encoder（双塔编码）**：问题与文档各自独立压缩成向量，彼此在编码阶段**互不可见**，优点是百万级文档也能毫秒级检索，缺点是细粒度语义交互信息有损。

因此在生产 RAG 中，标准架构采用**两阶段检索**：
1. **第一阶段（粗排召回 Recall）**：用元数据预过滤 + 混合检索（Vector + BM25 + RRF）快速捞出 **Top-30 ~ Top-50** 候选分片，追求高召回率（宁可多捞，别漏掉正确答案）；
2. **第二阶段（精排重排 Rerank）**：把 `(query, chunk)` 两两拼接送入专门的 **Cross-Encoder 重排模型**（如 `bge-reranker-v2-m3`、Cohere Rerank、Jina Reranker），让注意力机制在问题与正文词元之间充分交叉比对，重新打出精确相关度分，最终只截断 **Top-3 ~ Top-5** 喂给大模型。

这一步往往能把问答准确率直接拔高 10%–25%，同时**大幅减少喂给 LLM 的无关上下文 Token 费用**。

---

## 本地向量数据库选型与元数据预过滤实战

在单机开发、桌面应用或中小规模生产服务（十万至数百万级分片）中，完全不必上来就运维沉重的分布式集群，现代本地嵌入式向量库已经非常成熟：

| 方案 | 存储架构与运行模式 | 核心优势 | 局限与适用场景 |
| :--- | :--- | :--- | :--- |
| **`LanceDB`** | 基于 Apache Arrow 与 **Lance 列式磁盘格式**；嵌入式免独立进程，也可无缝切到对象存储 | 极低内存占用（直接磁盘按需读取）、**原生支持向量 + 全文 FTS 混合检索 + SQL 元数据预过滤**、版本回溯（Time Travel） | 新兴生态工具链较新；**现代本地与中大规模 Python RAG 首选推荐** |
| **`Chroma`** | 嵌入式本地持久化（SQLite + HNSW 索引）或轻量 HTTP 服务模式 | 上手门槛极低、API 简洁直观、教学与原型生态最丰富 | 百万级以上大数据集内存占用偏高；复杂混合检索不如 LanceDB 原生 |
| **`sqlite-vec`** | 纯 C 编写的 **SQLite 扩展**，直接嵌入你现有的 `.sqlite` 单文件数据库 | 零额外基础设施、与业务关系表共享 **ACID 事务与 SQL JOIN**、部署最轻 | 默认主打暴力扫描/量化索引，超大规模高并发写入性能不如专用列式引擎 |

### 生态示例：LanceDB 元数据预过滤（Pre-filtering）与混合检索

下面展示使用 `lancedb`（生态示例，需安装 `lancedb`）执行**元数据预过滤**的写法。请特别注意：**租户隔离与权限条件必须使用预过滤（`prefilter=True`）**——如果做成先召回 Top-5 再做后过滤（Post-filtering），一旦 Top-5 全是其他租户的文档，过滤后你会得到 0 条结果！

```python
# 生态示例（需安装 lancedb）
import lancedb


def query_tenant_docs(
    db_path: str,
    query_vector: list[float],
    query_text: str,
    tenant_id: str,
) -> list[dict[str, object]]:
    db = lancedb.connect(db_path)
    table = db.open_table("knowledge_chunks")

    # 生产安全铁律：用单引号转义/严格校验 tenant_id，防止过滤表达式注入
    if not tenant_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError(f"非法 tenant_id: {tenant_id!r}")

    # prefilter=True 确保先按租户和有效状态过滤，再在合法子集内做混合检索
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

---

## 生成层防幻觉、引用归因与线上故障诊断

把 Top-5 片段塞给大模型后，最后一道关卡是**生成层约束**与**可诊断的错误归因**。

### 防幻觉提示词的三条硬条款

在 `developer` / `system` 提示词中，必须用清晰无歧义的规则锁死生成边界：

1. **封闭世界假设（Closed-World Grounding）**：“仅根据 `<context>` 标签内提供的参考资料回答，禁止使用你预训练记忆中的外部信息补全缺失细节。”
2. **强制内联引用标注**：“每条关键事实陈述末尾必须标注对应来源编号，例如 `[doc_3#p12]`；禁止编造上下文中未出现的来源编号。”
3. **显式拒答（Abstention）条款**：“如果 `<context>` 中的资料不足以回答问题，或存在相互矛盾的信息，请直接说明‘当前知识库中未找到足够证据回答该问题’，并指出缺失哪方面信息，**严禁猜测或编造数字与步骤**。”

### 如何精准切分 RAG 错误根因：检索失败 vs 生成幻觉

当线上用户反馈“AI 答错了”时，最忌讳直接盲目去改 Prompt 或换更贵的大模型。打开日志后，第一步永远是**人工或脚本检查当时召回的 Top-K 上下文里到底有没有包含正确答案**，把问题一刀切为两类完全不同的根因：

| 诊断问题：正确答案是否在送给 LLM 的 Top-K 片段里？ | 根因分类 | 典型症状 | 对应修复杠杆（切勿开错药方！） |
| :--- | :--- | :--- | :--- |
| **否（Top-K 里根本没有）** | **检索召回失败（Retrieval Failure）** | 模型正确拒答了，但用户明明知道文档里有；或者模型被迫用毫不相干的片段胡扯 | ① 排查文档清洗是否漏掉表格/图片文字；② 优化切块策略（改用标题切块或 Small-to-Big）；③ 引入 **BM25 + Vector 混合检索**与 **Reranker**；④ 检查元数据预过滤条件是否过严 |
| **是（Top-K 里明明有，但模型答错/漏掉/编造）** | **生成层幻觉或漏读（Generation Failure）** | 证据明明在第 3 段写着“7 天内可退”，模型却答成“15 天”或无视该段 | ① 减少喂入的噪音片段数量（Top-15 精简到 Rerank 后的 Top-5）；② 调低 `temperature` 至 `0.0~0.2`；③ 强化内联引用与思维链摘录原句约束；④ 升级指令遵循能力更强的模型 |

---

## 练习与实战

### 练习 1：实现带标题面包屑与内容哈希的 Markdown 结构化切块器

请用纯标准库编写一个函数 `chunk_markdown(doc_id, markdown_text, *, max_chars=200)`：
1. 按 Markdown 一级/二级/三级标题（`#` / `##` / `###`）追踪当前章节面包屑路径（例如 `"部署指南 > 数据库 > 连接池"`）；
2. 在每个章节内部，按段落（`\n\n`）聚合成不超过 `max_chars` 的 Chunk；
3. 为每个 Chunk 生成 `chunk_id`、保留 `doc_id`、`section`（面包屑路径）、`content_hash`（SHA-256 前 16 位），并将面包屑标题拼在检索文本前部。

??? success "点击查看答案与解析"

    结构化切块的最大价值在于**保留文档层级脉络**：当一个子章节正文只有短短两句“请将参数设为 64”时，如果没有拼入父标题面包屑 `"部署指南 > 数据库 > 连接池"`，任何检索器都无法知道它是在讲数据库连接池。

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


    def chunk_markdown(doc_id: str, markdown_text: str, *, max_chars: int = 120) -> list[MarkdownChunk]:
        heading_stack: list[tuple[int, str]] = []
        sections: list[tuple[str, list[str]]] = []
        current_lines: list[str] = []

        def flush_section() -> None:
            if not current_lines:
                return
            section_path = " > ".join(title for _, title in heading_stack) or "正文"
            body = "\n".join(current_lines).strip()
            if body:
                sections.append((section_path, [p.strip() for p in body.split("\n\n") if p.strip()]))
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

    result = chunk_markdown("ops_guide", sample_md, max_chars=45)
    assert len(result) == 3
    assert result[0].section == "部署指南 > 数据库 > 连接池"
    assert result[1].section == "部署指南 > 数据库 > 连接池"
    assert result[2].section == "部署指南 > 缓存"
    assert len(result[0].content_hash) == 16
    print("练习 1 验证通过：共切出", len(result), "个带层级面包屑与哈希的块")
    ```

### 练习 2：实现基于 `content_hash` 的增量索引差异计算器（Incremental Sync）

假设知识库有 10,000 个分片，每天只有 20 个文档发生了修改、新增或删除。如果每天全量重算 Embedding，既浪费钱又会造成检索短暂空窗。请编写纯标准库函数 `plan_incremental_sync(existing_hashes, incoming_chunks)`，返回三组操作清单：`to_insert`、`to_update`、`to_delete`（完全未变化的 Chunk 必须零操作跳过）。

??? success "点击查看答案与解析"

    通过比较 `existing_hashes: dict[chunk_id, content_hash]` 与新解析出的分片集合，只需一次线性集合差集即可精准识别增、删、改三类变更，避免对未改动文本重复调用 Embedding API。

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

    plan = plan_incremental_sync(old_index, new_scan)
    assert plan == SyncPlan(
        to_insert=["doc3#c1"],
        to_update=["doc1#c2"],
        to_delete=["doc2#c1"],
        unchanged_count=1,
    )
    print("练习 2 验证通过：增量同步计划 =", plan)
    ```

### 练习 3：编写生成层引用真实性校验器（Citation Grounding Verifier）

模型有时即使在 Prompt 里被要求标注引用，也会顺手编造一个上下文里根本不存在的编号（如上下文只有 `[doc_1#p2]` 和 `[doc_2#p5]`，模型却输出了 `[doc_9#p1]`）。请用正则表达式编写纯标准库函数 `verify_citations(answer_text, valid_citation_ids)`：
1. 提取答案中所有形如 `[id]` 的引用标记；
2. 返回 `(is_valid, invalid_ids, cited_ids)`；
3. 当答案非拒答但一条引用都没写、或者包含不在 `valid_citation_ids` 中的伪造引用时，标记校验不通过。

??? success "点击查看答案与解析"

    在将 RAG 答案返回给最终用户之前，加一层毫秒级、零费用的确定性引用校验器，可以立刻拦截“幻觉伪造引用”或“无根据回答”，进而触发降级重试或提示人工复核。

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
            return CitationCheck(False, cited, invalid, f"检测到上下文中不存在的伪造引用: {invalid}")
        if not is_abstention and not cited:
            return CitationCheck(False, cited, (), "非拒答内容缺少任何来源引用标记")
        return CitationCheck(True, cited, (), "引用校验通过")


    valid_pool = {"doc_1#p2", "doc_2#p5"}

    ok = verify_citations("连接池耗尽请调大 max_pool_size [doc_1#p2]。", valid_pool)
    assert ok.is_valid is True and ok.cited_ids == ("doc_1#p2",)

    fake = verify_citations("系统默认超时 30 秒 [doc_9#p1]。", valid_pool)
    assert fake.is_valid is False and fake.invalid_ids == ("doc_9#p1",)

    uncited = verify_citations("系统默认超时 30 秒。", valid_pool)
    assert uncited.is_valid is False

    abstain = verify_citations("当前知识库中未找到足够证据回答该问题。", valid_pool, is_abstention=True)
    assert abstain.is_valid is True
    print("练习 3 验证通过：引用真实性与拒答规则校验正常")
    ```
