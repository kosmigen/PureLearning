# RAG 架构与混合检索原理

本文系统阐述检索增强生成（Retrieval-Augmented Generation, RAG）的核心架构与算法原理：覆盖标准大语言模型的知识边界与微调取舍、文档切块与元数据过滤、稠密向量检索与 IVF/HNSW 近似最近邻索引、Okapi BM25 稀疏检索与 RRF 混合融合、Cross-Encoder 重排与 ColBERT 延迟交互、查询改写与多跳检索，以及离线检索指标（Recall@K、MRR、NDCG）和生成忠实度评测。文中纯标准库示例均基于 Python 3.14 实测通过；嵌入式向量库选型与本地增量索引工程实现见 Python 栏目 [本地检索与 RAG](../../Python/05-applications/03-ai-and-llm-development/03-local-rag-vector-db.md)。

## 标准 LLM 的知识边界与 RAG 架构

大语言模型在预训练阶段将世界知识压缩进神经网络权重，称为**参数化知识（Parametric Knowledge）**。在真实业务问答中，单靠参数化知识存在三类固有边界：

- **时间截止与动态更新滞后**：预训练完成后，模型无法感知最新公告、版本变更或实时业务状态；重新训练或全量微调的周期与算力成本过高。
- **私有知识缺失与权限边界**：企业内部文档、工单记录与多租户数据未进入公开语料，且不同角色具备严格的数据访问权限，不能混入统一权重。
- **低频事实幻觉与不可溯源**：面对冷门编号、具体条款或长尾实体时，语言模型倾向于依据概率平滑补全看似通顺却错误的结论，且无法给出可核验的原始出处。

**检索增强生成（RAG）** 通过引入可读写的**非参数化外部记忆**打破上述局限：先按用户查询从知识库召回最相关的若干文档片段，再将片段连同问题一起注入提示词上下文，约束模型基于证据作答并标注引用来源。

```mermaid
flowchart LR
    subgraph OFFLINE["离线建库流程"]
        direction TB
        DOC["多源文档 (PDF/Markdown/网页)"] --> CHUNK["结构化切块与元数据绑定"]
        CHUNK --> DENSE_IDX["稠密向量化与 ANN 索引 (HNSW/IVF)"]
        CHUNK --> SPARSE_IDX["分词与倒排索引 (BM25)"]
    end
    subgraph ONLINE["在线检索与生成流程"]
        direction TB
        Q["用户查询"] --> REWRITE["查询改写 / 扩展"]
        REWRITE --> HYBRID["混合检索 (稠密 + 稀疏 + 元数据过滤)"]
        HYBRID --> FUSE["RRF 融合与 Cross-Encoder 重排"]
        FUSE --> GEN["上下文组装、带引用生成与忠实度校验"]
    end
    DENSE_IDX --> HYBRID
    SPARSE_IDX --> HYBRID
```

### RAG、长上下文与微调的职责边界

当需要让模型适配特定领域任务时，RAG、直接长上下文与参数微调（见 [模型微调与参数高效适配](adaptation.md)）解决的是不同维度的问题：

| 对比维度 | RAG（检索增强生成） | 直接长上下文（Long Context） | 微调（SFT / LoRA） |
| :--- | :--- | :--- | :--- |
| **知识承载方式** | 外部可读写索引（非参数记忆） | 单次请求临时输入上下文 | 写入模型权重（参数记忆） |
| **知识更新成本** | 增量写入或覆盖单篇文档分片，分钟级生效 | 无需建索引，替换附件即可 | 需重新准备数据集并训练部署 |
| **溯源与权限隔离** | 易于按租户/ACL 过滤，支持精确段级引用 | 可定位到文档内片段，无跨库检索能力 | 难以可靠删改单条知识，容易跨权限记忆泄露 |
| **典型短板** | 检索漏召回决定最终回答上限；跨全库全局统计较弱 | 超出单窗容量时不可用；预填充成本高且存在中间遗忘 | 灌注高频变动事实时幻觉率高，适合调风格与格式而非背诵事实 |
| **组合方式** | 与微调互补：可用微调强化“严格依据上下文作答与拒答”的习惯，再用 RAG 供给动态事实 | 小规模固定文档（1–3 份核心手册）配合前缀缓存优先直接读入 | 垂直格式抽取、专业术语对齐与小模型蒸馏 |

## 文档切块策略与元数据过滤

离线切块质量直接影响检索召回与上下文信噪比。切块过短会割裂代词指代与前置条件（例如把“暂停通行”和“仅限今日 08:00–09:00”拆进不同片段）；切块过长则会让单个嵌入向量被迫压缩多个不相关主题导致语义稀释，同时挤占生成上下文并加剧长上下文中的**中间遗忘（Lost in the Middle）**效应。

### 五类主流切块策略

| 切块策略 | 划分依据 | 核心优势 | 局限与适用场景 |
| :--- | :--- | :--- | :--- |
| **固定长度 + 重叠滑窗** | 固定字符或词元数（如 400 词元、重叠 15%） | 实现简单、块长分布均匀 | 容易在句子、代码块或表格中间硬截断；仅作纯文本兜底 |
| **递归字符切块** | 按分隔符优先级列表（如段落、换行、句号、空格）逐级回退 | 尽量保留自然段落边界并满足上限 | 无法理解跨页表格或标题层级；非结构化文档常用基线 |
| **结构感知切块** | 解析 Markdown 标题树、HTML DOM 或代码 AST，并将上级标题面包屑拼入块首 | 语义边界完整，保留章节上下文 | 超长单节仍需配合递归二次切分；技术文档与代码库首选 |
| **语义切块（Semantic Chunking）** | 计算相邻句向量余弦相似度，在相似度骤降的局部谷值处切分 | 动态适应话题切换，避免固定长度生硬分割 | 离线建库需额外计算句级向量，阈值受文体影响 |
| **父子层级切块（Small-to-Big）** | 用小块（约 150–250 词元）建立精准检索索引，命中后回查对应父块（约 800–1200 词元）送入生成器 | 兼顾小块向量表征聚焦与大块上下文完整 | 需维护父子映射与去重逻辑；中大型知识库主流方案 |

### 元数据预过滤与后过滤的陷阱

生产级文档片段不能只存裸文本，还需绑定 `doc_id`、来源路径、有效时间区间、版本号、租户 ID 与访问控制列表（ACL）。执行带元数据条件（如 `tenant_id == "ops" AND status == "active"`）的检索时，存在两种执行顺序：

- **后过滤（Post-filtering）**：先在全库做向量 Top-K 召回，再剔除不满足条件的片段。若符合过滤条件的文档只占全库 2%，Top-10 候选在过滤后很可能被清空（召回为 0），且跨租户场景存在越权读取中间结果的风险。
- **预过滤（Pre-filtering）**：先按结构化条件划定合法子集，再在子集内执行相似度检索。它保证权限与时效边界，但在纯图索引（如传统 HNSW）中若合法节点占比极低，跳过大量非法节点可能导致近邻图局部断链、搜索陷入死胡同。现代向量引擎通常采用**过滤感知的图遍历**（在遍历时动态探测并自适应扩大候选队列）或在合法集很小时自动回退为子集精确扫描。

## 稠密向量检索与近似最近邻索引（IVF / HNSW）

### 双编码器（Bi-Encoder）与相似度度量

稠密检索采用**双编码器（Bi-Encoder）**范式：由文本嵌入模型（如 BGE、E5、Sentence-BERT 等）分别独立地将文档块 $d$ 与用户查询 $q$ 编码为定长稠密向量 $\mathbf{e}_d, \mathbf{e}_q \in \mathbb{R}^D$。文档向量离线预计算并建索引，在线查询只需做一次前向编码。

常用相似度度量包括**余弦相似度**与**内积（Dot Product）**：

$$
\cos(\mathbf{e}_q, \mathbf{e}_d) = \frac{\mathbf{e}_q \cdot \mathbf{e}_d}{\|\mathbf{e}_q\|_2 \, \|\mathbf{e}_d\|_2}
$$

当所有向量预先做 L2 单位化（$\|\mathbf{e}\|_2 = 1$）后，余弦相似度、内积与欧氏距离平方 $\|\mathbf{e}_q - \mathbf{e}_d\|_2^2 = 2 - 2(\mathbf{e}_q \cdot \mathbf{e}_d)$ 给出的排序结果完全等价，工程中可直接利用 SIMD/BLAS 高效内积指令加速。

### 从暴力扫描到 ANN 索引：IVF、HNSW 与 PQ

对 $N$ 条 $D$ 维向量做暴力精确扫描（Flat Index）的时间复杂度为 `O(N D)`。当 $N$ 从数万增长到数千万甚至十亿级时，必须使用**近似最近邻（Approximate Nearest Neighbor, ANN）**索引，以可控的小幅召回损失换取毫秒级查询延迟：

1. **IVF（Inverted File Index，倒排文件）**：离线用 k-means 将向量空间划分为 `nlist` 个 Voronoi 聚类单元，每个文档挂到最近质心的倒排列表中；查询时先找出距查询向量最近的 `nprobe` 个质心，再仅扫描这 `nprobe` 个桶内的向量，计算量大致缩减为原来的 `nprobe / nlist`。
2. **HNSW（Hierarchical Navigable Small World，分层可导航小世界图）**：构建多层近邻图结构。顶层节点稀疏、连边跨度大，用于高速粗定位（类似跳表的上层索引）；逐层下沉至包含全部节点的第 0 层执行局部贪婪精搜，查询平均复杂度近似 `O(log N)`。三大关键调参旋钮：`M`（每节点最大连边数，决定内存与连通性）、`efConstruction`（建图动态候选队列宽度）、`efSearch`（查询动态候选队列宽度，越大召回越高但延迟增加）。
3. **PQ（Product Quantization，乘积量化）**：将 $D$ 维向量切分为 $m$ 个 $D/m$ 维子向量，每个子空间独立聚类为 256 个码字（仅需 1 字节编码），可把 `float32` 向量内存压缩 16–32 倍。常与 IVF 组合为 `IVF-PQ`，在查询时利用查表累加快速估算近似距离，再对 Top-M 候选回读全精度向量精排。

| 索引类型 | 查询复杂度量级 | 内存占用 | 召回率表现 | 增量增删友好度 | 适用规模与场景 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Flat（暴力精确）** | `O(N D)` | 中（仅原始向量） | `100%`（精确解） | 极佳 | `< 10 万` 向量，或作评测真值基准 |
| **IVF-Flat** | `O((nlist + N·nprobe/nlist) D)` | 中 | 随 `nprobe` 可调（常见 90%–98%） | 较好（分布大变需重聚类） | 百万至千万级，内存预算适中 |
| **IVF-PQ** | `O(nlist·D + N·nprobe/nlist·m)` | 极低（压缩 8–32 倍） | 中等（常需配合全精度重排） | 较好 | 千万至十亿级、内存受限场景 |
| **HNSW** | 近似 `O(log N)` | 高（原始向量 + 多层图邻接表） | 高（常见 95%–99.5%） | 中等（删除常需逻辑标记并定期重建） | 百万至数千万级、低延迟高召回在线服务 |

### 纯标准库实现微型 IVF 索引与召回-耗时权衡

下面的 Python 3.14 代码在 240 条 12 维归一化向量上构建 `nlist = 8` 的 IVF 索引，并与暴力精确搜索的 Top-5 真值对比，观察调整 `nprobe` 时扫描向量比例与 Recall@5 之间的定量变化。

```python
import math
import random


def l2_norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


rng = random.Random(42)
dim, n_clusters, per_cluster = 12, 8, 30
centers = [l2_norm([rng.gauss(0, 1) for _ in range(dim)]) for _ in range(n_clusters)]
vectors = [
    l2_norm([x + rng.gauss(0, 0.35) for x in c])
    for c in centers
    for _ in range(per_cluster)
]

# 轻量 k-means 划分 IVF 倒排簇（nlist = 8）
centroids = [list(vectors[i * per_cluster]) for i in range(n_clusters)]
for _ in range(10):
    buckets: list[list[int]] = [[] for _ in range(n_clusters)]
    for idx, vec in enumerate(vectors):
        best = max(range(n_clusters), key=lambda ci: dot(vec, centroids[ci]))
        buckets[best].append(idx)
    for ci, idxs in enumerate(buckets):
        if idxs:
            mean_v = [sum(vectors[i][d] for i in idxs) / len(idxs) for d in range(dim)]
            centroids[ci] = l2_norm(mean_v)

queries = [
    l2_norm([x + rng.gauss(0, 0.45) for x in rng.choice(centers)]) for _ in range(25)
]

top_k = 5
exact_sets = [
    {
        i
        for i, _ in sorted(
            ((idx, dot(q, v)) for idx, v in enumerate(vectors)),
            key=lambda pair: pair[1],
            reverse=True,
        )[:top_k]
    }
    for q in queries
]

for nprobe in [1, 2, 4, 8]:
    recalls: list[float] = []
    scanned_ratios: list[float] = []
    for q, truth in zip(queries, exact_sets):
        probe_ids = sorted(
            range(n_clusters), key=lambda ci: dot(q, centroids[ci]), reverse=True
        )[:nprobe]
        cand_ids = [idx for ci in probe_ids for idx in buckets[ci]]
        preds = {
            i
            for i, _ in sorted(
                ((idx, dot(q, vectors[idx])) for idx in cand_ids),
                key=lambda pair: pair[1],
                reverse=True,
            )[:top_k]
        }
        recalls.append(len(preds & truth) / top_k)
        scanned_ratios.append(len(cand_ids) / len(vectors))
    print(
        f"nprobe={nprobe} | 扫描比例={sum(scanned_ratios)/len(queries):5.1%} "
        f"| Recall@{top_k}={sum(recalls)/len(queries):.3f}"
    )
```

输出：

```text
nprobe=1 | 扫描比例=13.0% | Recall@5=0.680
nprobe=2 | 扫描比例=25.4% | Recall@5=0.904
nprobe=4 | 扫描比例=50.5% | Recall@5=0.992
nprobe=8 | 扫描比例=100.0% | Recall@5=1.000
```

仅扫描约 `25.4%` 的向量（`nprobe=2`）即可将 Recall@5 从 `0.680` 跃升至 `0.904`；扫描一半（`nprobe=4`）时 Recall@5 已达 `0.992`。这直观体现了 IVF 索引通过极少次边界簇探测弥补 Voronoi 边界切分损失的工作机理。

## 稀疏检索（BM25）、混合检索与重排架构

### Okapi BM25 算法原理

稠密嵌入擅长识别同义表达与口语意图（例如“响应卡顿”匹配“高延迟排障”），但对罕见专有标识符、精确错误码（如 `ERR_4092`）、函数名或零件型号区分度很弱。**Okapi BM25** 是信息检索领域最成熟的稀疏词法排序算法，能够精确锁定字面符号。给定文档集合（总文档数 $N$，平均文档长度 $\text{avgdl}$），文档 $d$ 对查询 $q$ 的 BM25 得分为：

$$
\text{BM25}(q, d) = \sum_{t \in q} \text{IDF}(t) \cdot \frac{f(t, d) \cdot (k_1 + 1)}{f(t, d) + k_1 \cdot \left(1 - b + b \cdot \frac{|d|}{\text{avgdl}}\right)}
$$

其中逆文档频率 $\text{IDF}(t) = \ln\left(\frac{N - n(t) + 0.5}{n(t) + 0.5} + 1\right)$，$n(t)$ 是包含词项 $t$ 的文档数，$f(t, d)$ 是词项 $t$ 在文档 $d$ 中的词频，$|d|$ 为文档长度。两个超参数各司其职：

- **词频饱和系数 $k_1$**（默认 `1.2`–`2.0`）：控制词频收益递减速度。相比朴素 TF-IDF 的线性增长，BM25 中同一词出现第 10 次的新增贡献远小于第 1 次，防止关键词堆砌刷分。
- **长度归一化系数 $b \in [0, 1]$**（默认 `0.75`）：长文档天然更容易偶然命中查询词，当 $|d| > \text{avgdl}$ 时分母增大以惩罚冗余篇幅；取 $b = 0$ 则完全关闭长度惩罚。

### 混合检索与倒数排名融合（RRF）

将 BM25 与稠密向量并行运行并合并候选，称为**混合检索（Hybrid Search）**。两路检索得分处于完全不同的数值量纲（BM25 为无界非负实数，余弦相似度位于 `[-1, 1]`），若直接线性加权求和，必须先做 Min-Max 或 Z-score 归一化，且归一化统计量易随查询类型波动。

**倒数排名融合（Reciprocal Rank Fusion, RRF）** 放弃原始分数，仅依据各路检索榜单的名次 $\text{rank}_r(d) \in \{1, 2, \dots\}$ 融合排序：

$$
\text{RRF}(d) = \sum_{r \in \mathcal{R}} \frac{1}{k + \text{rank}_r(d)}
$$

平滑常数 $k$ 工程中通常取 `60`。它无需调配分布参数，又能天然优待**同时被稀疏与稠密两路都排在前列的共识文档**。

下面的 Python 3.14 代码演示了单路检索各自的盲区：稀疏 BM25 被简短却无关根因的变更日志 `D2` 误导至首位，稠密向量被不含错误码 `err_4092` 的通用连接池文档 `D1` 误导至首位；而 RRF 融合将两路均居第二的真正根因排查手册 `D3` 准确推升至第一名。

```python
import math

# 文档结构：(doc_id, 分词列表, 语义向量[数据库, 连接池排障, 认证鉴权, 版本日志])
corpus = [
    ("D1", ["数据库", "连接池", "响应慢", "步骤", "调大", "最大", "连接数"], [0.85, 0.90, 0.05, 0.10]),
    ("D2", ["变更日志", "err_4092", "超时", "排查", "文案"], [0.15, 0.15, 0.10, 0.95]),
    ("D3", ["err_4092", "连接池", "耗尽", "排查", "未释放", "连接", "泄漏"], [0.78, 0.88, 0.10, 0.12]),
    ("D4", ["网关", "连接池", "并发", "限流", "超时", "手册", "指南"], [0.60, 0.88, 0.15, 0.10]),
    ("D5", ["认证", "凭证", "过期", "err_4010", "排查", "方案"], [0.10, 0.25, 0.95, 0.10]),
]

query_tokens = ["err_4092", "连接池", "超时", "排查"]
query_vec = [0.80, 0.90, 0.05, 0.10]


def bm25_rank(
    docs: list[tuple[str, list[str], list[float]]],
    q_terms: list[str],
    k1: float = 1.5,
    b: float = 0.75,
) -> list[tuple[str, float]]:
    n_docs = len(docs)
    avgdl = sum(len(toks) for _, toks, _ in docs) / n_docs
    scores: list[tuple[str, float]] = []
    for doc_id, toks, _ in docs:
        dl = len(toks)
        total = 0.0
        for term in q_terms:
            tf = toks.count(term)
            if tf == 0:
                continue
            df = sum(1 for _, t, _ in docs if term in t)
            idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
            denom = tf + k1 * (1.0 - b + b * dl / avgdl)
            total += idf * tf * (k1 + 1.0) / denom
        scores.append((doc_id, total))
    return sorted(scores, key=lambda x: (-x[1], x[0]))


def cosine(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def rrf_fuse(rankings: list[list[str]], k: int = 60) -> list[tuple[str, float]]:
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(fused.items(), key=lambda x: (-x[1], x[0]))


sparse_res = bm25_rank(corpus, query_tokens)
dense_res = sorted(
    [(doc_id, cosine(query_vec, vec)) for doc_id, _, vec in corpus],
    key=lambda x: (-x[1], x[0]),
)
rrf_res = rrf_fuse([[d for d, _ in sparse_res], [d for d, _ in dense_res]], k=60)

print("稀疏 BM25 Top-3 :", [(d, round(s, 3)) for d, s in sparse_res[:3]])
print("稠密向量 Top-3  :", [(d, round(s, 3)) for d, s in dense_res[:3]])
print("RRF 混合 Top-3  :", [(d, round(s, 5)) for d, s in rrf_res[:3]])
```

输出：

```text
稀疏 BM25 Top-3 : [('D2', 2.54), ('D3', 1.874), ('D4', 1.357)]
稠密向量 Top-3  : [('D1', 1.0), ('D3', 0.999), ('D4', 0.987)]
RRF 混合 Top-3  : [('D3', 0.03226), ('D1', 0.03178), ('D2', 0.03178)]
```

### Cross-Encoder 精排与 ColBERT 延迟交互

双编码器将整段文档压缩为单一向量，查询词元与文档词元之间在编码阶段没有任何交叉注意力交互，因此难以区分细微否定、实体角色互换（如“甲收购乙”与“乙收购甲”）或精确条件约束。

生产级 RAG 普遍采用**两阶段检索（Retrieve-then-Rerank）**：第一阶段用 BM25 + Bi-Encoder 快速召回前 50–100 条候选，第二阶段用 **Cross-Encoder（交叉编码器）** 对候选精排，截断输出最相关的 Top-3 至 Top-8 交给生成器。Cross-Encoder 把查询与文档拼接为 `[CLS] q [SEP] d [SEP]` 一起送入 Transformer，让每一个查询词元与每一个文档词元计算全交叉注意力，最终输出精细相关性分数。

介于两者之间的是以 **ColBERT** 为代表的**多向量延迟交互（Late Interaction）**架构：离线为文档的每个词元保存压缩后的低维向量，查询时对每个查询词元找到最匹配的文档词元并求和（MaxSim 算子）：

$$
S_{\text{ColBERT}}(q, d) = \sum_{i=1}^{|q|} \max_{j=1}^{|d|} \left( \mathbf{e}_{q_i} \cdot \mathbf{e}_{d_j} \right)
$$

| 检索/重排架构 | 编码交互方式 | 文档离线预计算 | 检索延迟与存储特征 | 典型定位 |
| :--- | :--- | :--- | :--- | :--- |
| **Bi-Encoder（双编码器）** | 查询与文档独立编码，仅在最后做单向量内积 | 支持（每文档 1 个向量） | 毫秒级查询，存储最小 | 第一阶段全库粗召回 |
| **ColBERT（延迟交互）** | 独立编码词元级向量，查询时执行 MaxSim 细粒度匹配 | 支持（每文档 `L` 个低维向量） | 速度较快，但索引存储膨胀 5–20 倍 | 中大规模高精度一阶段检索或轻量重排 |
| **Cross-Encoder（交叉编码器）** | 拼接 `(q, d)` 执行多层全交叉注意力 | 不支持（每次查询实时推理） | 耗时与候选数线性正比，精度最高 | 第二阶段对 Top-50/100 精排至 Top-5 |

在 Python 生态中，可使用 `sentence-transformers` 组合 Bi-Encoder 与 `CrossEncoder` 实现两阶段检索（需安装 `sentence-transformers>=3.0` 与 `torch>=2.2`）：

```python
# 生态示例（需安装 sentence-transformers>=3.0、torch>=2.2）
from sentence_transformers import CrossEncoder, SentenceTransformer

bi_encoder = SentenceTransformer("BAAI/bge-base-zh-v1.5")
reranker = CrossEncoder("BAAI/bge-reranker-v2-m3")

query = "ERR_4092 连接池超时如何定位未释放连接？"
candidates = [
    "变更日志 v2.4：优化了 ERR_4092 告警日志的中文文案。",
    "数据库连接池响应慢时，可按监控曲线适当调大最大连接数。",
    "ERR_4092 表示连接池耗尽：需检查事务未提交或连接未关闭导致的连接泄漏。",
]

# 第一阶段：向量粗召回后取出 Top-K 候选，第二阶段交由 Cross-Encoder 精排
pairs = [(query, doc) for doc in candidates]
scores = reranker.predict(pairs)
ranked = sorted(zip(scores, candidates), key=lambda x: x[0], reverse=True)
```

## 查询改写、多跳检索与知识图谱增强

用户原始提问往往存在指代省略、口语模糊或跨多文档推理需求，直接拿原始问句检索容易漏召回。工程上常在检索前或检索循环中引入四类查询增强机制：

- **指代消解与查询改写（Query Rewriting）**：在多轮对话中，把“它的默认超时是多少？”结合历史改写为独立的完整检索词“Redis 客户端连接池默认超时时间”；同时可生成 3–4 条同义改写查询（Multi-Query）并行检索再用 RRF 合并。
- **假设文档嵌入（HyDE）**：原始短问句与知识库中的长陈述句在嵌入空间存在分布偏移。HyDE 先让 LLM 针对问题生成一段“假设性参考回答”，再用该假设回答的向量去检索真实文档。需注意风险：若问题涉及模型完全陌生的专有内部术语，LLM 编造的错误实体反而会把检索带偏。
- **多跳迭代检索（Multi-hop / Agentic RAG）**：像“A 项目当前负责人的直属团队去年发布了哪些开源工具”这类问题无法在单个片段里找到答案，需要拆解为子问题依次检索，用第一跳检索出的实体动态构造第二跳查询（决策循环架构见 [智能体架构、工具调用与记忆](agents.md)）。
- **知识图谱增强（GraphRAG）**：当用户提出全局归纳型问题（如“总结这 500 份财报中供应链风险最集中的三个行业趋势”）时，传统局部 Top-K 切块无法覆盖全局。离线抽取实体与关系图并聚类生成层级社区摘要，查询时在社区摘要与局部文档之间联动检索，能有效弥补局部窗口的视野局限。

## 检索指标、生成忠实度与故障诊断

定位 RAG 质量退化时，必须将**检索层**与**生成层**解耦评测：先把人工确认的正确证据片段直接提供给生成器，如果回答立刻变准，说明问题在切块、过滤或排序；如果给了正确证据模型仍编造结论，则问题在提示词约束或生成模型本身。

### 核心离线检索指标

记查询 $q$ 的真实相关文档集合为 $\mathcal{R}_q$，系统返回的排序列表为 $(d_1, d_2, \dots, d_K)$，每个文档的分级相关性标签为 $\text{rel}_i \in \{0, 1, 2, \dots\}$：

1. **召回率（Recall@K）**：前 $K$ 条结果覆盖了多少比例的必备证据，直接决定多证据问答能否凑齐上下文：

$$
\text{Recall@}K = \frac{|\{d_1, \dots, d_K\} \cap \mathcal{R}_q|}{|\mathcal{R}_q|}
$$

2. **平均倒数排名（MRR）**：只关注**第一个**相关文档出现的排名 $\text{rank}_q$（未命中记 0），适合只有一个唯一答案的检索任务，但在需要拼合多条证据的场景下容易给出虚假乐观信号：

$$
\text{MRR} = \frac{1}{|Q|} \sum_{q=1}^{|Q|} \frac{1}{\text{rank}_q}
$$

3. **归一化折损累计增益（NDCG@K）**：同时刻画相关性分级权重与位置折损（排得越靠后按 $\log_2(i+1)$ 衰减），并通过理想排序增益 $\text{IDCG@}K$ 归一化至 `[0, 1]`：

$$
\text{DCG@}K = \sum_{i=1}^{K} \frac{2^{\text{rel}_i} - 1}{\log_2(i + 1)}, \qquad \text{NDCG@}K = \frac{\text{DCG@}K}{\text{IDCG@}K}
$$

下面的 Python 3.14 代码对比了两个排序器在三道多证据分级题上的表现，展示为何只盯 MRR 会严重掩盖召回不全与核心证据靠后的问题。

```python
import math


def recall_at_k(ranked: list[str], rel_map: dict[str, int], k: int) -> float:
    positives = {d for d, r in rel_map.items() if r > 0}
    if not positives:
        return 0.0
    hits = sum(1 for d in ranked[:k] if d in positives)
    return hits / len(positives)


def reciprocal_rank(ranked: list[str], rel_map: dict[str, int]) -> float:
    for rank, d in enumerate(ranked, start=1):
        if rel_map.get(d, 0) > 0:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked: list[str], rel_map: dict[str, int], k: int) -> float:
    def dcg(rels: list[int]) -> float:
        return sum((2**r - 1) / math.log2(i + 2) for i, r in enumerate(rels[:k]))

    actual = [rel_map.get(d, 0) for d in ranked[:k]]
    ideal = sorted(rel_map.values(), reverse=True)[:k]
    idcg = dcg(ideal)
    return dcg(actual) / idcg if idcg > 0 else 0.0


# 分级标注：2=核心证据，1=次要背景，0=无关
eval_set = [
    {"D1": 1, "D2": 2},
    {"D3": 2, "D4": 2},
    {"D5": 2, "D6": 1},
]
ranker_a = [
    ["D1", "D9", "D8", "D2"],
    ["D3", "D9", "D8", "D4"],
    ["D6", "D9", "D8", "D5"],
]
ranker_b = [
    ["D9", "D2", "D1", "D8"],
    ["D3", "D4", "D9", "D8"],
    ["D5", "D6", "D9", "D8"],
]

for name, preds in [("排序器 A", ranker_a), ("排序器 B", ranker_b)]:
    r3 = sum(recall_at_k(p, rel, 3) for p, rel in zip(preds, eval_set)) / len(eval_set)
    mrr = sum(reciprocal_rank(p, rel) for p, rel in zip(preds, eval_set)) / len(eval_set)
    ndcg3 = sum(ndcg_at_k(p, rel, 3) for p, rel in zip(preds, eval_set)) / len(eval_set)
    print(f"{name} | Recall@3={r3:.3f} | MRR={mrr:.3f} | NDCG@3={ndcg3:.3f}")
```

输出：

```text
排序器 A | Recall@3=0.500 | MRR=1.000 | NDCG@3=0.388
排序器 B | Recall@3=1.000 | MRR=0.833 | NDCG@3=0.886
```

排序器 A 在每道题的第一名都命中了一条次要或单一相关片段，拿到了满分 `MRR = 1.000`，但核心证据 `D2`、`D4`、`D5` 全部掉出 Top-3，`Recall@3` 只有 `0.500`，`NDCG@3` 低至 `0.388`；排序器 B 仅第一题首条落空导致 MRR 为 `0.833`，却在 Top-3 内完整召回全部证据且核心片段居前，`NDCG@3` 高达 `0.886`。

### 生成忠实度与生产故障排查

检索找齐证据后，生成层通常借鉴 RAGAS 等框架围绕三项核心维度评估（系统化回归测试方法见 [模型评估与回归测试](evaluation.md)）：

- **上下文相关性（Context Relevance）**：送入上下文的片段中，真正有用的句子占比是否够高，避免噪声干扰注意力。
- **生成忠实度（Faithfulness / Groundedness）**：将模型回答拆解为若干独立原子断言，逐条验证是否能由给定检索上下文严格推出；若模型擅自把“预计 09:00 恢复”改写为“已于 09:00 恢复”，或套用过时的参数记忆覆盖新文档内容，均属于忠实度违规。
- **答案相关性（Answer Relevance）**：回答是否正面、完整地回应了用户问题，而非复读片段或答非所问。

| 生产故障表现 | 优先排查环节 | 典型修复手段 |
| :--- | :--- | :--- |
| 知识库存在答案但回答“未找到” | 切块粒度、嵌入模型领域偏移、BM25 缺失或后过滤清空 | 改用混合检索 + RRF；切块保留上级标题面包屑；权限/时间改预过滤 |
| 召回 Top-50 包含证据但 Top-5 落选 | 一阶段双编码器排序粗糙 | 引入 Cross-Encoder 精排或微调领域双编码器 |
| 引用编号存在但结论张冠李戴 | 生成忠实度不足或上下文噪声过高 | 精简送入片段数、强制逐句内联引用、增加忠实度自动核验步骤 |
| 检索到恶意网页后触发异常回答 | 间接提示词注入（见 [偏好对齐、RLHF/DPO 与 AI 安全](alignment-and-safety.md)） | 对外部文档加显式数据边界标签，并在输出/工具侧配置独立安全护栏 |

## 习题

??? question "习题 1：手算 Recall@3、MRR 与 NDCG@3"

    针对某一道检索评测题，知识库中共有三篇相关文档，分级相关性标注为 `D2: 2`（核心证据）、`D1: 1`（次要背景）、`D3: 1`（次要背景），其余文档相关性均为 `0`。某检索器返回的 Top-3 排序结果为 `["D1", "D9", "D2"]`。

    1. 分别手算该查询的 `Recall@3`、倒数排名（RR）与 `NDCG@3`（保留四位小数，已知 $\log_2 3 \approx 1.5850$）。
    2. 简述为什么在多证据 RAG 场景下，不能仅用 MRR 决定检索器优劣。

    ??? note "参考解答"

        **1. 逐项计算**

        - **Recall@3**：真实相关文档共 3 篇（`D1, D2, D3`），Top-3 命中 `D1` 与 `D2` 共 2 篇，故 $\text{Recall@3} = \frac{2}{3} \approx 0.6667$。
        - **倒数排名（RR）**：首位命中相关文档 `D1`（位于第 1 位），故 $\text{RR} = \frac{1}{1} = 1.0000$。
        - **NDCG@3**：实际相关性序列为 `[1, 0, 2]`，先算 $\text{DCG@3}$：

        $$
        \text{DCG@3} = \frac{2^1 - 1}{\log_2(2)} + \frac{2^0 - 1}{\log_2(3)} + \frac{2^2 - 1}{\log_2(4)} = \frac{1}{1} + 0 + \frac{3}{2} = 2.5000
        $$

        理想 Top-3 相关性序列为 `[2, 1, 1]`，计算 $\text{IDCG@3}$：

        $$
        \text{IDCG@3} = \frac{2^2 - 1}{\log_2(2)} + \frac{2^1 - 1}{\log_2(3)} + \frac{2^1 - 1}{\log_2(4)} = 3 + \frac{1}{1.5850} + 0.5 \approx 4.1309
        $$

        最终得：

        $$
        \text{NDCG@3} = \frac{2.5000}{4.1309} \approx 0.6052
        $$

        **2. MRR 的盲区**

        MRR 只看第一条相关结果的出现位置，既不区分 `rel=1`（次要背景）与 `rel=2`（核心证据），也不关心第 2、3 份必备证据是否被召回。只要第 1 位出现一篇擦边相关文档，MRR 就会给出满分 `1.0`，却可能让生成器因为缺少核心证据 `D2` 与 `D3` 而答错。

??? question "习题 2：分析 BM25 超参数边界与多租户过滤策略"

    1. 在 Okapi BM25 公式中，分别令 $k_1 = 0$、$b = 0$ 与 $b = 1$ 时，词频项与文档长度项各自退化为怎样的行为？
    2. 在多租户企业知识库中，如果先用 HNSW 检索全库 Top-10 再按 `tenant_id` 做后过滤，会引发哪两类工程问题？应如何改进？

    ??? note "参考解答"

        **1. BM25 极端参数退化**

        - **$k_1 = 0$**：词频分式 $\frac{f(t, d)(k_1 + 1)}{f(t, d) + k_1(\dots)}$ 对所有 $f(t, d) \ge 1$ 恒等于 `1`（$f=0$ 时为 `0`）。此时 BM25 完全忽略词频重复次数与文档长度，退化为二值布尔匹配加权 $\sum_{t \in q \cap d} \text{IDF}(t)$。
        - **$b = 0$**：长度归一化项 $1 - b + b \frac{|d|}{\text{avgdl}}$ 恒为 `1`，完全关闭对长文档的长度惩罚，长文档容易因包含更多词汇占优。
        - **$b = 1$**：长度归一化项直接等于 $|d| / \text{avgdl}$，施加最大强度的线性长度归一化，篇幅越长惩罚越重。

        **2. 多租户后过滤的两类问题与改进**

        - **召回空洞（空结果）**：若目标租户文档仅占全库极小比例，全库 Top-10 候选可能全部属于其他大租户，过滤后返回 0 条结果，尽管该租户明明存有相关文档。
        - **安全审计与越权风险**：其他租户的敏感片段在过滤前已经进入召回计算与日志链路，一旦过滤逻辑遗漏或缓存键未隔离，极易发生跨租户信息泄露。
        - **改进方案**：采用**逻辑/物理分区隔离**（大租户独立分片/命名空间）结合**向量引擎原生预过滤**（过滤感知的 HNSW 遍历或在合法子集较小时自动回退子集扫描），同时把 `tenant_id` 纳入缓存键与审计字段。

??? question "习题 3：验证 RRF 平滑常数 $k$ 对“单路尖峰”与“双路共识”的反转效应"

    设在两路混合检索（稀疏 + 稠密）中，文档 A 仅在稠密检索中排第 1 名、在稀疏检索中未上榜；文档 B 在两路检索中均排第 4 名。

    1. 解析推导 RRF 平滑常数 $k$ 取何值时，文档 A 与文档 B 得分恰好相等。
    2. 用纯 Python 3.14 编写脚本，输出 $k \in \{1, 2, 10, 60\}$ 时两篇文档的 RRF 得分与胜负关系，解释为什么工程默认常取较大的 $k = 60$。

    ??? note "参考解答"

        **1. 解析求临界值**

        文档 A 得分 $\frac{1}{k + 1}$，文档 B 得分 $\frac{1}{k + 4} + \frac{1}{k + 4} = \frac{2}{k + 4}$。令两者相等：

        $$
        \frac{1}{k + 1} = \frac{2}{k + 4} \implies k + 4 = 2k + 2 \implies k = 2
        $$

        因此当 $k < 2$ 时单路第 1 名的文档 A 胜出；当 $k > 2$ 时双路均排第 4 名的共识文档 B 胜出。

        **2. Python 3.14 验证脚本**

        ```python
        def rrf_score(ranks: list[int | None], k: int) -> float:
            return sum(1.0 / (k + r) for r in ranks if r is not None)


        doc_single = [1, None]
        doc_consensus = [4, 4]

        for k in [1, 2, 10, 60]:
            s_single = rrf_score(doc_single, k)
            s_cons = rrf_score(doc_consensus, k)
            winner = "单路尖峰胜" if s_single > s_cons else ("平局" if s_single == s_cons else "双路共识胜")
            print(f"k={k:2d} | 单路(1, 无)={s_single:.5f} | 双路(4, 4)={s_cons:.5f} | {winner}")
        ```

        输出：

        ```text
        k= 1 | 单路(1, 无)=0.50000 | 双路(4, 4)=0.40000 | 单路尖峰胜
        k= 2 | 单路(1, 无)=0.33333 | 双路(4, 4)=0.33333 | 平局
        k=10 | 单路(1, 无)=0.09091 | 双路(4, 4)=0.14286 | 双路共识胜
        k=60 | 单路(1, 无)=0.01639 | 双路(4, 4)=0.03125 | 双路共识胜
        ```

        取较大的 $k = 60$ 能压平顶部几个名次之间的极端差距（第 1 名与第 4 名仅差约 5%），避免单一路检索的偶发噪声（如短标题关键词误命中）压倒多路共识结果，使混合排序更稳健。

## 参考资料

- [ApXML：检索增强生成 (RAG) 入门](https://apxml.com/zh/courses/getting-started-rag)
- [ApXML：生产环境中 RAG 系统的优化](https://apxml.com/zh/courses/optimizing-rag-for-production)
- [Lewis et al. (2020), *Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks*](https://arxiv.org/abs/2005.11401)
- [Malkov & Yashunin (2018), *Efficient and robust approximate nearest neighbor search using Hierarchical Navigable Small World graphs* (HNSW)](https://arxiv.org/abs/1603.09320)
- [Khattab & Zaharia (2020), *ColBERT: Efficient and Effective Passage Search via Contextualized Late Interaction over BERT*](https://arxiv.org/abs/2004.12832)
- [Es et al. (2023), *RAGAS: Automated Evaluation of Retrieval Augmented Generation*](https://arxiv.org/abs/2309.15217)
