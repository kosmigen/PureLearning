# 大语言模型预训练、数据工程与缩放定律

本文梳理大语言模型从零预训练的核心工程与算法支柱：覆盖万亿级语料的获取、清洗、去重与动态配比退火流程，Kaplan 与 Chinchilla 缩放定律下的计算最优分配，深度宽度与残差初始化设计，AdamW 优化器、学习率预热与余弦/WSD 调度，FP16/BF16 混合精度与动态损失缩放，以及大规模训练中 Loss Spike 与梯度发散的排查与稳定机制。文中纯标准库示例均在 Python 3.14 下实测通过，PyTorch 混合精度与优化器模板基于 `torch>=2.2`。

## 预训练全景：从原始语料到基础模型

大语言模型预训练采用 [分词、嵌入与文本生成](tokens.md) 中介绍的自回归下一词元预测目标，在万亿级无标注文本上最小化交叉熵损失。与常规中小规模监督训练相比，预训练面临三个根本差异：

- **数据只遍历极少轮次**：大规模语料通常仅训练 1 个 Epoch（高质量子集重复 2～4 轮），过拟合与泛化的瓶颈首先落在数据质量、去重与配比上。
- **试错成本极高**：单次百亿参数级运行消耗数百万 GPU 小时，无法靠暴力网格搜索试出架构和学习率，必须依赖缩放定律与小代理实验提前外推。
- **长程稳定性约束严格**：训练持续数周甚至数月，数值精度下溢、坏数据批次引发的 Loss Spike、以及硬件静默故障都可能在中途毁掉累积进度，因此混合精度管理、监控遥测与异步容错检查点是必备基础设施。

完整的预训练工程链路贯穿数据、架构、优化与验证四个阶段：

```mermaid
flowchart LR
    A["多源语料获取"] --> B["正文抽取与质量过滤"]
    B --> C["精确与近似去重"]
    C --> D["分词与序列 Packing"]
    D --> E["动态配比与退火采样"]
    E --> F["混合精度分布式训练"]
    F --> G["监控遥测与检查点容错"]
    G --> H["内在 BPB 与下游基准评估"]
```

## 预训练数据工程：获取、清洗、去重与配比退火

模型最终的能力上限首先取决于进入训练循环的词元质量。在同等算力下，把脏网页替换成清洗彻底、配比合理的语料，带来的提升往往超过局部架构微调。

### 多源语料构成与清洗流水线

主流预训练语料通常由网页快照（如 Common Crawl 衍生集 FineWeb、DCLM）、开源代码仓库、学术论文、图书、百科与数学/合成推理语料共同构成。其中代码与数学数据虽然原始占比不高，但对长程符号推理和指令结构泛化影响显著。

原始网页包含大量 HTML 模板、导航栏、广告脚标、乱码与机器生成垃圾文本，通常经过多级流水线过滤：

1. **来源与协议筛选**：屏蔽低质与垃圾域名黑名单，核查许可协议，提取正文并剥离脚本、样式表与页面壳模板。
2. **文本规范化与语种识别**：统一 Unicode 正规化（如 NFC）、规范换行和空白字符；使用轻量级分类器（如 fastText）识别语种并过滤编码错乱样本。
3. **启发式规则过滤**：剔除过短或过长异常文档、平均词长异常、标点/符号比例失衡、以及高频重复 n-gram 占比过高的文本。
4. **基于模型的质量打分**：用高质量种子语料（如百科、教科书、精选技术文档）训练线性分类器或小语言模型打分器，对海量网页做质量分级，保留高分文档。
5. **脱敏与防污染（Decontamination）**：清除邮箱、手机号等个人敏感信息（PII），并对公开评测基准（如 MMLU、GSM8K、HumanEval）执行 n-gram 匹配过滤，避免把测试集背进训练权重导致评估失真。

### 精确去重与近似去重

网页抓取中充斥着跨站转载、带不同页眉页脚的模板页以及开源仓库的镜像拷贝。重复语料会带来三重危害：直接浪费宝贵的训练 FLOPs、诱发模型死记硬背逐字复述（Verbatim Memorization）与隐私泄漏，并在大参数量下引发明显的缩放收益退化（双下降或验证损失停滞）。

生产级去重流水线通常分层组合两类算法：

- **精确去重（Exact Deduplication）**：对规范化后的文档或段落计算加密哈希（如 SHA-256 / BLAKE2b）剔除完全一致的副本；进一步可使用**后缀数组（Suffix Array）**在全语料范围内定位并切除跨文档重复出现的长连续子串（如 50 词元以上的重复版权声明）。
- **近似去重（Fuzzy Deduplication）**：对仅修改了日期、页眉或广告栏的网页，哈希值完全不同，需要采用 **Shingling + MinHash + LSH（局部敏感哈希）**。先把每篇文档切分为连续 $k$-gram 集合（Shingles），再用 $m$ 组独立哈希函数取每组最小哈希值组成定长签名，签名逐位一致的比例是文档间 **Jaccard 相似度**的无偏估计：

$$
J(A, B) = \frac{|A \cap B|}{|A \cup B|} = \Pr\big[h_{\min}(A) = h_{\min}(B)\big]
$$

在海量语料中，将 $m$ 维 MinHash 签名切分为 $b$ 个波段（Band），每波段含 $r$ 行（$m = b \cdot r$）；只要两篇文档在任意一个波段完全碰撞即纳入候选对，将全量 `O(N^2)` 两两比对降为近似线性复杂度，通常把 Jaccard 阈值设在 `0.7 ~ 0.8` 之间执行聚簇去重。

下面用 Python 3.14 标准库实现最小 Shingling + MinHash 近似去重检测，验证带有额外页眉页脚的转载文档与无关文档的相似度估计：

```python
import hashlib
import random


def char_shingles(text: str, k: int = 5) -> set[str]:
    clean = " ".join(text.lower().split())
    return {clean[i : i + k] for i in range(max(1, len(clean) - k + 1))}


def exact_jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b)


def make_hash_params(num_hashes: int, seed: int = 42) -> list[tuple[int, int]]:
    rng = random.Random(seed)
    prime = (1 << 61) - 1
    return [(rng.randrange(1, prime), rng.randrange(0, prime)) for _ in range(num_hashes)]


def minhash_signature(shingles: set[str], params: list[tuple[int, int]]) -> list[int]:
    prime = (1 << 61) - 1
    base_hashes = [
        int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "little")
        % prime
        for s in shingles
    ]
    return [min((a * h + b) % prime for h in base_hashes) for a, b in params]


def approx_jaccard(sig_a: list[int], sig_b: list[int]) -> float:
    matches = sum(1 for x, y in zip(sig_a, sig_b) if x == y)
    return matches / len(sig_a)


docs = {
    "doc_orig": "pretraining large language models requires careful web filtering deduplication and balanced data mixing",
    "doc_copy": "home nav | pretraining large language models requires careful web filtering deduplication and balanced data mixing | copyright",
    "doc_diff": "distributed matrix multiplication relies on high bandwidth interconnects like nvlink and infiniband",
}

params = make_hash_params(num_hashes=128, seed=7)
shingles = {name: char_shingles(text, k=5) for name, text in docs.items()}
sigs = {name: minhash_signature(sh, params) for name, sh in shingles.items()}

for left, right in [("doc_orig", "doc_copy"), ("doc_orig", "doc_diff")]:
    j_exact = exact_jaccard(shingles[left], shingles[right])
    j_est = approx_jaccard(sigs[left], sigs[right])
    status = "判定重复" if j_est >= 0.70 else "保留独立"
    print(f"{left} vs {right} | 精确 Jaccard={j_exact:.3f} | MinHash 估计={j_est:.3f} | {status}")
```

输出：

```text
doc_orig vs doc_copy | 精确 Jaccard=0.811 | MinHash 估计=0.867 | 判定重复
doc_orig vs doc_diff | 精确 Jaccard=0.037 | MinHash 估计=0.016 | 保留独立
```

### 存储、序列打包与动态配比退火

清洗完成的数据会离线分词并序列化为列式存储（Parquet / Apache Arrow）或按固定整数类型（`uint16` / `uint32`）平铺的内存映射二进制分片（mmap shards），托管在分布式对象存储（S3 等）中供训练集群流式预取，同时记录确定性分片索引以支持断点精确恢复。

直接按单篇文档构建批次会产生大量 `<PAD>` 补零。预训练普遍采用**序列打包（Sequence Packing）**：将多篇文档以 `<EOS>` 分隔首尾拼接，再切成固定上下文长度（如 `4096` 或 `8192`），几乎消除填充算力浪费。为了防止同一窗口内后一篇文档的注意力跨过 `<EOS>` 错误读取前一篇无关文档的信息，现代训练框架会在 FlashAttention 变长接口中配合**文档级块对角因果掩码（Intra-Document Attention Mask）**，阻断跨文档注意力交互。

不同数据源的体量差异悬殊（网页语料可能比高质量教科书多出几个数量级）。如果完全按原始大小均匀采样，高质语料会被淹没。常用策略包括：

- **温度平滑重采样**：设来源 $i$ 占原始语料比例为 $p_i$，引入温度 $T > 1$ 重算采样概率：

$$
q_i = \frac{p_i^{1/T}}{\sum_{j} p_j^{1/T}}
$$

  $T$ 越大，小体量高价值语料的抽样权重抬升越明显，但需监控重复轮数上限（一般不超过 4～5 轮）以防过拟合。
- **阶段化数据退火（Data Annealing / Mid-training）**：预训练不再一成不变地使用静态配比。在主训练阶段（前 85%～95% 词元）保持广泛多样的通用语料打牢世界知识；进入最后 5%～15% 的学习率退火期时，切换至高密度教科书、代码、数学推导、合成问答与长上下文语料（将上下文窗口从 `4k`/`8k` 扩展到 `32k`/`128k` 并配合调整 [RoPE](../03-deep-learning/attention.md) 基频），往往能以很小的算力占比带来下游基准的显著跃升。

## 缩放定律与计算最优分配

扩大模型规模时，最现实的工程问题是在固定计算预算下如何分配参数量 $N$（通常指非嵌入参数）与训练词元数 $D$。

### Kaplan 规律与 Chinchilla 修正

OpenAI 的 Kaplan 等人（2020）和 DeepMind 的 Hoffmann 等人（2022，Chinchilla 论文）通过跨数量级实验证实：在未受其他瓶颈制约时，语言模型的保留集交叉熵损失 $L(N, D)$ 随参数量 $N$ 和训练词元数 $D$ 呈高度可预测的幂律下降：

$$
L(N, D) \approx L_\infty + \left(\frac{N_c}{N}\right)^{\alpha_N} + \left(\frac{D_c}{D}\right)^{\alpha_D}
$$

其中 $L_\infty$ 是自然语言固有熵决定的不可约损失下限，$N_c, D_c, \alpha_N, \alpha_D$ 是与架构、分词器和数据分布相关的经验拟合常数（$\alpha_N, \alpha_D \in (0, 1)$ 体现边际收益递减）。

对于标准的密集解码器 Transformer，每个参数在前向传播处理 1 个词元大约执行 2 次浮点运算（1 次乘加），反向传播计算激活梯度和权重梯度大约执行 4 次浮点运算，因此总训练计算量可近似估算为（未计入超长序列注意力二次项；若启用梯度检查点重算前向，系数由 6 升至约 8）：

$$
C \approx 6 N D
$$

Kaplan 等人早期实验中没有为不同训练长度匹配完整的学习率衰减周期，因而高估了参数规模的重要性（给出 $N_{\text{opt}} \propto C^{0.73}, D_{\text{opt}} \propto C^{0.27}$），直接影响了 GPT-3 175B（仅训练 300B 词元）等一代“大参数、少数据”模型的设计。

Chinchilla 研究将每次实验的余弦学习率衰减严格对齐到实际训练步数，结合 IsoFLOPs 等算力曲线分析发现：参数与数据对降低损失的贡献接近对称，固定训练算力预算 $C$ 时，最优参数量与最优词元数应当**按计算预算的平方根同比例扩展**：

$$
N_{\text{opt}} \propto C^{0.5}, \qquad D_{\text{opt}} \propto C^{0.5}, \qquad D_{\text{opt}} \approx 20 N_{\text{opt}}
$$

也就是每增加 1 个参数，大致需要配给约 `20` 个训练词元（Chinchilla 70B 在 1.4T 词元上训练，用四分之一于 Gopher 280B 的参数量显著反超后者）。

### 训练计算最优 vs 推理成本最优

Chinchilla 的 `20 tokens/param` 准则仅针对**单次预训练 FLOPs 最低**求解。实际生产环境中，一个公开发布或高频调用的模型会被推理数十亿甚至数万亿次，推理阶段的累计显存和算力开销远超预训练本身。

因此，当代开放权重模型（如 Llama 3 8B 训练 15T 词元，比例高达约 `1875 tokens/param`）主动偏离 Chinchilla 最优点，刻意在推理友好的中小参数尺寸上执行**大幅过度训练（Over-training）**——只要损失尚未触及饱和平台，多花一次性预训练算力就能换来一个推理极快、单卡可部署的强模型。

| 策略类型 | 代表模型 | 参数量 $N$ | 训练词元 $D$ | 词元/参数比 ($D/N$) | 估算算力 ($6ND$) | 核心优化目标 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| 欠训练大参数 | GPT-3 | `175B` | `0.3T` | `~1.7` | `~3.15e23 FLOPs` | 早期探索参数规模上限 |
| 训练计算最优 | Chinchilla | `70B` | `1.4T` | `~20` | `~5.88e23 FLOPs` | 固定训练算力下最低损失 |
| 推理优先过度训练 | Llama 3 8B | `8B` | `15.0T` | `~1875` | `~7.20e23 FLOPs` | 换取低推理延迟与低部署显存 |

下面的 Python 3.14 代码基于对称幂律损失模型与 $C = 6ND$ 约束，演示固定 `5.88e23 FLOPs`（约 Chinchilla 70B 级别）算力下三种分配方案的理论损失差异与 PetaFLOP-days 消耗：

```python
# 经验幂律模型: L(N, D) = L_inf + (N_c / N)^alpha + (D_c / D)^alpha
# 当 alpha_N = alpha_D 且 D_c / N_c = 20 时，固定算力 C = 6ND 的理论最优点精确落在 D* = 20 N*
L_INF = 1.69
N_C = 2.0e7
D_C = 4.0e8
ALPHA = 0.34


def predict_loss(n_params: float, d_tokens: float) -> float:
    return L_INF + (N_C / n_params) ** ALPHA + (D_C / d_tokens) ** ALPHA


def chinchilla_optimal(compute_flops: float) -> tuple[float, float]:
    ratio = D_C / N_C
    n_opt = (compute_flops / (6.0 * ratio)) ** 0.5
    d_opt = ratio * n_opt
    return n_opt, d_opt


# 固定算力预算：等价于在 1.4T 词元上训练 70B 参数模型
C_budget = 6.0 * 70e9 * 1.4e12
pf_days = C_budget / (1e15 * 86400)
n_star, d_star = chinchilla_optimal(C_budget)

print(f"固定算力预算: {C_budget:.2e} FLOPs ({pf_days:,.1f} PetaFLOP-days)")
print(
    f"计算最优分配: N*={n_star / 1e9:.1f}B, D*={d_star / 1e12:.2f}T "
    f"(D*/N*={d_star / n_star:.1f}), 预测损失={predict_loss(n_star, d_star):.4f}"
)

plans = [
    ("参数过多 (欠训练)", 280e9),
    ("计算最优 (Chinchilla)", 70e9),
    ("小模型过度训练 (推理友好)", 14e9),
]
for label, n_val in plans:
    d_val = C_budget / (6.0 * n_val)
    loss_val = predict_loss(n_val, d_val)
    print(
        f"  {label:22s} | N={n_val / 1e9:5.1f}B | D={d_val / 1e12:5.2f}T "
        f"| D/N={d_val / n_val:6.1f} | 预测损失={loss_val:.4f}"
    )
```

输出：

```text
固定算力预算: 5.88e+23 FLOPs (6,805.6 PetaFLOP-days)
计算最优分配: N*=70.0B, D*=1.40T (D*/N*=20.0), 预测损失=1.8148
  参数过多 (欠训练)             | N=280.0B | D= 0.35T | D/N=   1.2 | 预测损失=1.8289
  计算最优 (Chinchilla)      | N= 70.0B | D= 1.40T | D/N=  20.0 | 预测损失=1.8148
  小模型过度训练 (推理友好)         | N= 14.0B | D= 7.00T | D/N= 500.0 | 预测损失=1.8339
```

缩放定律是经验拟合工具而非物理公理：改变数据清洗质量、切换稠密模型为 MoE 或修改上下文分布都会改变常数 $(N_c, D_c, \alpha_N, \alpha_D)$，工程上需先用一组小规模代理实验（如 `100M ~ 1.5B`）重新拟合 IsoFLOPs 曲线，再外推到目标规模。

## 模型规模化：深度宽度取舍与参数初始化

确定目标参数量 $N$ 后，需要把参数分配到层数（深度 $L$）与隐藏维度（宽度 $d_{\text{model}}$）上，并保证梯度在深层网络中能稳定传播。

### 深度与宽度的工程取舍

对于标准解码器 Transformer，每层注意力投影约占 $4 d_{\text{model}}^2$（采用 GQA 后 K/V 投影略减），门控 FFN（SwiGLU，中间宽度通常约为 $\frac{8}{3} d_{\text{model}}$）约占 $8 d_{\text{model}}^2$，因此非嵌入总参数近似为：

$$
N \approx 12 L d_{\text{model}}^2
$$

固定 $N$ 时调整长宽比 $d_{\text{model}} / L$ 会直接影响硬件效率与表达能力：

- **偏深（大 $L$、小 $d_{\text{model}}$）**：多层顺序组合有助于复杂逻辑推理，但每层之间存在严格串行依赖，推理阶段单词元延迟线性上升，矩阵偏窄也会降低 GPU Tensor Core 的算术强度与并行度，并加剧梯度流经几十上百层的数值漂移。
- **偏宽（小 $L$、大 $d_{\text{model}}$）**：大矩阵乘法计算密度极高，单步延迟低，但过浅的模型组合泛化能力变差，同时每层激活显存与张量并行（Tensor Parallelism）的跨卡 All-Reduce 通信负载随 $d_{\text{model}}$ 上升。

经验研究表明，在一个较宽的纵横比区间（常见 $d_{\text{model}} / L \in [64, 160]$）内最终验证损失相差不大，架构师通常会结合目标硬件的 Tensor Core 对齐和分布式切分拓扑选定具体 `(L, d_model, n_heads, n_kv_heads)`。配合 Pre-LN（RMSNorm）、SwiGLU 与 GQA 等现代组件可进一步改善深层训练稳定性与推理 KV Cache 效率，具体结构见 [注意力机制与现代 Transformer 架构](../03-deep-learning/attention.md)。

### 残差分支的缩放初始化与 μP

在普通前馈网络中，Xavier 与 Kaiming 初始化通过令权重方差与输入维度成反比来维持前向激活和反向梯度方差为 `1`（参见 [前向传播](../03-deep-learning/networks.md) 与 [反向传播](../03-deep-learning/backprop.md)）。但深度 Transformer 主干由一条贯通全程的残差流组成：

$$
\mathbf{x}_{l+1} = \mathbf{x}_l + \operatorname{Attn}_l(\operatorname{Norm}(\mathbf{x}_l)) + \operatorname{FFN}_l(\operatorname{Norm}(\cdot))
$$

经过 $L$ 层共 $2L$ 个残差子层后，如果每个子层输出方差都为 $\sigma^2$，残差流的方差将随深度线性累积为 $\operatorname{Var}(\mathbf{x}_L) \approx 1 + 2L\sigma^2$，导致深层激活幅度剧增、输出 Logits 爆炸和早期梯度剧烈震荡。

GPT-2 与 Megatron-LM 引入了简洁有效的**残差输出缩放初始化**：常规线性层权重从 $\mathcal{N}(0, \sigma^2)$ 采样（常取 $\sigma = 0.02$ 或 $1/\sqrt{d_{\text{model}}}$），而每个残差支路的最后一层线性投影——即多头注意力的输出投影 $W_O$ 与 FFN 的下投影 $W_{\text{down}}$——按总残差支路数 $2L$ 额外缩小标准差：

$$
\sigma_{\text{proj}} = \frac{\sigma}{\sqrt{2L}}
$$

这样 $2L$ 个残差支路累加后的总方差保持在常数级，不随层数 $L$ 发散。面向超大模型调参时，工程界还会使用 **μP（Maximal Update Parametrization，最大更新参数化）**：按隐藏宽度 $d_{\text{model}}$ 分别缩放输入层、隐藏层和输出层的初始化方差与逐层学习率，使得在 `256` 宽小代理模型上调出的最优学习率可以直接零成本迁移到 `4096` 或 `8192` 宽的目标大模型，大幅削减超参试错算力。

## 优化器、学习率调度与批量配置

### AdamW 与预训练超参数习惯

大语言模型预训练几乎清一色采用 **AdamW** 优化器。标准 Adam 叠加 L2 权重衰减时，惩罚项 $\lambda \theta$ 被并入原始梯度并一起除以二阶矩 $\sqrt{\hat{v}_t}$，导致梯度较大的参数受到的权重衰减反而被削弱。AdamW 将权重衰减从自适应步长中解耦出来，直接按当前学习率对参数施加衰减：

$$
\begin{aligned}
m_t &= \beta_1 m_{t-1} + (1 - \beta_1) g_t, \qquad v_t = \beta_2 v_{t-1} + (1 - \beta_2) g_t^2 \\
\hat{m}_t &= \frac{m_t}{1 - \beta_1^t}, \qquad \hat{v}_t = \frac{v_t}{1 - \beta_2^t} \\
\theta_t &= \theta_{t-1} - \eta_t \left(\frac{\hat{m}_t}{\sqrt{\hat{v}_t} + \epsilon} + \lambda \theta_{t-1}\right)
\end{aligned}
$$

大规模预训练与常规图像任务在优化器超参数上存在几条关键差异（基础梯度优化直觉可对照 [梯度下降与优化](../01-math-and-data/gradients.md)）：

- **`beta2 = 0.95`（而非默认 `0.999`）**：更小的 $\beta_2$ 缩短了二阶矩指数滑动平均的记忆窗口，当遇到突发大梯度（异常批次）时，优化器能更快适应并从尖峰中恢复，显著降低 Loss Spike 后不收敛的概率。
- **排除归一化与偏置项的权重衰减**：权重衰减（常取 `weight_decay = 0.1`）仅施加于二维及以上的权重矩阵，对 RMSNorm/LayerNorm 的缩放向量 $\gamma$ 以及一维偏置项设为 `0.0`，否则会压低归一化层的表达尺度。
- **全局梯度 L2 范数裁剪**：在参数更新前将全部参数梯度的联合 L2 范数裁剪至阈值（普遍设为 `max_norm = 1.0`），防止单个异常批次把参数推离平稳盆地。

### 学习率预热、余弦退火与 WSD 调度

训练起始阶段参数接近随机，AdamW 的一阶与二阶矩估计噪声极大，直接施加大步长容易把早期表示拉爆。因此所有预训练调度都以一段**线性预热（Linear Warmup）**起步（通常占总步数的 `0.5% ~ 2%`，如 1000～2000 步），再进入衰减阶段：

- **Cosine Decay（余弦退火）**：预热结束后按半周期余弦曲线从峰值 $\eta_{\max}$ 平滑降至 $\eta_{\min} \approx 0.1 \eta_{\max}$。曲线平滑、收敛稳健，但缺点是**必须事先锁定总训练词元数**——如果训练到 90% 时拿到一批新高质量语料想继续延长训练，学习率已接近谷底，重启拉高学习率又会引发震荡。
- **WSD（Warmup-Stable-Decay）调度**：将调度拆为“线性预热 → 长期恒定峰值学习率稳定训练 → 末尾 5%～15% 快速退火”三段。在稳定期（Stable）可无限延续训练，任何中间检查点都可以随时分叉出一支快速退火（同时配合高质语料 Data Annealing）得到可发布模型，主干分支则继续吃更多语料，极大提升了算力复用率与实验灵活性。

下面的 Python 3.14 代码对比 Linear Warmup + Cosine Decay 与 WSD 两种调度器在 10 万步训练周期中的学习率演进：

```python
import math


def lr_cosine(step: int, total: int, warmup: int, lr_max: float, lr_min: float) -> float:
    if step < warmup:
        return lr_max * step / warmup
    progress = (step - warmup) / max(1, total - warmup)
    return lr_min + 0.5 * (lr_max - lr_min) * (1.0 + math.cos(math.pi * progress))


def lr_wsd(
    step: int, total: int, warmup: int, decay_steps: int, lr_max: float, lr_min: float
) -> float:
    if step < warmup:
        return lr_max * step / warmup
    decay_start = total - decay_steps
    if step < decay_start:
        return lr_max
    progress = (step - decay_start) / max(1, decay_steps)
    return lr_min + 0.5 * (lr_max - lr_min) * (1.0 + math.cos(math.pi * progress))


total_steps = 100_000
warmup_steps = 2_000
wsd_decay = 10_000
lr_peak, lr_floor = 3.0e-4, 3.0e-5

checkpoints = [500, 1_000, 2_000, 30_000, 60_000, 90_000, 95_000, 100_000]
print(f"{'步数':>6s} | {'Cosine LR':>10s} | {'WSD LR':>10s}")
for s in checkpoints:
    c_lr = lr_cosine(s, total_steps, warmup_steps, lr_peak, lr_floor)
    w_lr = lr_wsd(s, total_steps, warmup_steps, wsd_decay, lr_peak, lr_floor)
    print(f"{s:6d} | {c_lr:10.2e} | {w_lr:10.2e}")
```

输出：

```text
    步数 |  Cosine LR |     WSD LR
   500 |   7.50e-05 |   7.50e-05
  1000 |   1.50e-04 |   1.50e-04
  2000 |   3.00e-04 |   3.00e-04
 30000 |   2.49e-04 |   3.00e-04
 60000 |   1.27e-04 |   3.00e-04
 90000 |   3.69e-05 |   3.00e-04
 95000 |   3.17e-05 |   1.65e-04
100000 |   3.00e-05 |   3.00e-05
```

此外，预训练批量大小通常按**每优化步总词元数（Global Batch Size in Tokens）**度量（如 `2M ~ 16M tokens/step`），由 `micro_batch_size * seq_len * grad_accum_steps * data_parallel_world_size` 决定。在临界批量（Critical Batch Size）以下增大批量几乎能线性加速数据并行收敛；超出临界批量后梯度信噪比收益递减，白白消耗算力。部分超大规模运行还会在预热早期同步执行批量爬坡（Batch Size Ramp-up），降低初期高方差梯度的波动。

## 混合精度训练：FP16、BF16 与动态损失缩放

现代 GPU（如 NVIDIA Ampere、Hopper 架构）的低精度 Tensor Core 吞吐量往往是 FP32 单元的 4～16 倍，同时把激活值与前向权重从 32 位压缩到 16 位还能直接将显存占用和显存带宽压力减半。**混合精度训练（Mixed Precision Training）**的核心思想是：矩阵乘等计算密集算子用 16 位（或 FP8）执行，而在优化器中维护一份 **FP32 主权重（Master Weights）** 与 FP32 矩估计，防止低精度尾数截断把微小的权重更新量 `lr * grad` 吞噬归零（例如权重为 `1.0`、更新量为 `1e-5` 时，在仅有 10 位或 7 位尾数的 16 位浮点加法下会被舍入成原值不变）。

| 浮点格式 | 总位宽 | 符号位 | 指数位 | 尾数位 | 近似正规数动态范围 | 工程特点 |
| :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| FP32 | `32 bit` | `1` | `8` | `23` | `1.2e-38 ~ 3.4e+38` | 主权重、优化器状态与累加器精度基准 |
| FP16（IEEE 半精度） | `16 bit` | `1` | `5` | `10` | `6.1e-5 ~ 6.55e+4` | 尾数较精但动态范围极窄，反向梯度极易下溢或上溢，**必须配合 Loss Scaling** |
| BF16（Brain Float16） | `16 bit` | `1` | `8` | `7` | `1.2e-38 ~ 3.4e+38` | 与 FP32 动态范围完全一致，几乎免去溢出风险，**无需 Loss Scaling**，现代预训练默认 |
| FP8（E4M3 / E5M2） | `8 bit` | `1` | `4 / 5` | `3 / 2` | `E4M3: ±448`, `E5M2: ±57344` | Hopper/Blackwell 吞吐再翻倍，需逐张量或细粒度块级动态缩放因子 |

**FP16 动态损失缩放（Dynamic Loss Scaling）**的工作机制直接针对 FP16 的窄动态范围：

1. 前向计算标量损失 $\mathcal{L}$ 后，先乘以一个较大的缩放因子 $S$（如 $2^{16}$），再对 $S \cdot \mathcal{L}$ 执行反向传播。根据链式法则，所有层的梯度都被同步放大 $S$ 倍，原本落入 FP16 最小正规数（$2^{-14} \approx 6.1 \times 10^{-5}$）以下会下溢归零的小梯度被抬升至可表示区间。
2. 反向传播结束后，先将梯度转回 FP32 并除以 $S$ 还原真实尺度，再检查所有梯度是否存在 `Inf` 或 `NaN`。
3. 若发生上溢，**跳过本步优化器更新**并将 $S$ 减半（$S \leftarrow S / 2$）；若连续 $K$ 步（如 `2000` 步）无溢出，则将 $S$ 翻倍试探更大安全区间。

采用 **BF16** 时，由于指数位保持 8 位，正常梯度不会下溢也不会超过上限，因此无需 Loss Scaling 即可稳定运行；不过 Softmax 归一化、RMSNorm 方差累加与交叉熵损失计算仍建议在 FP32 下执行以保住数值精度。

以下 PyTorch 2.x 模板展示了现代预训练中 BF16/FP16 自动混合精度、参数分组权重衰减（排除归一化层与偏置）、全局梯度裁剪与 `GradScaler` 的标准配合方式（需安装 `torch>=2.2` 且在支持对应精度的 GPU 上运行）：

```python
# 依赖环境: pip install "torch>=2.2"
import torch
import torch.nn as nn


def build_adamw(model: nn.Module, lr: float = 3e-4, weight_decay: float = 0.1) -> torch.optim.AdamW:
    # 仅对维度 >= 2 的权重矩阵施加权重衰减，排除 Norm 缩放参数与偏置
    decay_params, no_decay_params = [], []
    for _, param in model.named_parameters():
        if not param.requires_grad:
            continue
        if param.ndim >= 2:
            decay_params.append(param)
        else:
            no_decay_params.append(param)

    param_groups = [
        {"params": decay_params, "weight_decay": weight_decay},
        {"params": no_decay_params, "weight_decay": 0.0},
    ]
    return torch.optim.AdamW(
        param_groups,
        lr=lr,
        betas=(0.9, 0.95),
        eps=1e-8,
        fused=torch.cuda.is_available(),
    )


def train_step(
    model: nn.Module,
    optimizer: torch.optim.Optimizer,
    scaler: torch.amp.GradScaler,
    input_ids: torch.Tensor,
    labels: torch.Tensor,
    use_bf16: bool = True,
) -> float:
    amp_dtype = torch.bfloat16 if use_bf16 else torch.float16
    optimizer.zero_grad(set_to_none=True)

    with torch.amp.autocast(device_type="cuda", dtype=amp_dtype):
        logits = model(input_ids)  # 形状: (batch, seq_len, vocab_size)
        loss = nn.functional.cross_entropy(
            logits.float().view(-1, logits.size(-1)),
            labels.view(-1),
            ignore_index=-100,
        )

    # use_bf16=True 时创建 GradScaler("cuda", enabled=False)，以下调用自动退化为无缩放直通
    scaler.scale(loss).backward()
    scaler.unscale_(optimizer)
    torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
    scaler.step(optimizer)
    scaler.update()
    return float(loss.detach())
```

## 训练监控、容错与 Loss Spike 排查

百亿级以上模型训练数周时，损失曲线很少像教科书那样单调平滑下降。偶发或持续的 **Loss Spike（损失飙升）**、梯度爆炸与验证集退化是预训练工程师最常处理的故障。

### 核心遥测指标

除了训练损失和周期性验证损失（与 BPB），监控面板通常还必须实时记录以下信号：

- **全局梯度 L2 范数（Grad Norm）**：正常稳定期处于窄幅波动区间；如果梯度范数持续抬升或频繁撞上裁剪上限 `1.0`，往往是即将发生 Loss Spike 的前置预警。
- **参数更新范数比（$\|\Delta \theta\| / \|\theta\|$）**：按层记录每步有效更新量与参数自身范数之比（健康范围常在 $10^{-4} \sim 10^{-3}$），可快速定位失稳是从嵌入层、某层注意力还是输出头爆发的。
- **注意力最大 Logits 与输出 Z-Loss 项**：观测注意力缩放点积的最大幅值及 LM Head 归一化分母 $\log \sum_v \exp(z_v)$，判断是否出现 Logits 飘移导致 Softmax 熵塌缩。
- **硬件有效算力利用率（MFU，Model FLOPs Utilization）**：将实测吞吐换算的理论有效算力（`6 N * tokens_per_sec`）除以集群峰值标称算力，用于判断网络通信拥堵、数据加载 I/O 瓶颈或个别慢节点（Straggler）拖累。

### 常见不稳定现象诊断与应对

| 异常现象 | 典型根因 | 工程诊断与稳定手段 |
| :--- | :--- | :--- |
| 单步突发尖峰后迅速恢复，或跳过该步即消失 | 坏数据批次（超长无意义重复串、异常符号拼接、损毁分片） | 导出对应全局步数的数据索引排查样本；从上一个健康检查点回滚并跳过异常微批次 |
| 损失飙升后无法回落，梯度范数剧烈发散 | 峰值学习率偏高、大批量下曲率失稳、或 $\beta_2$ 过大导致二阶矩滞后 | 回滚检查点，降低学习率 20%～50%，收紧 `beta2=0.95`，检查全局梯度裁剪是否生效 |
| 注意力熵塌缩、深层激活或 Logits 单调漂移 | Q/K 点积幅值失控或 LM Head 整体平移引起 Softmax 溢出 | 在注意力中引入 **QK-Norm**（对 Q、K 做 RMSNorm/LayerNorm）；在损失中加入 **Z-Loss**（$\lambda_z (\log \sum_v e^{z_v})^2$）锚定分母尺度 |
| 损失突现 `NaN` 且伴随节点告警 | FP16 溢出、自定义算子越界，或单卡 GPU 静默数据损坏（SDC） | 切换 BF16 并在 FP32 下执行 Norm 与 Softmax；隔离故障节点运行硬件自检并从最近检查点自动重启 |

长时间运行必须配套**异步分布式检查点（Async Checkpointing）**：定期把模型权重、分片优化器状态、学习率调度进度、随机数生成器状态以及**数据加载器的精确消费位点**先拷贝至主机内存再异步落盘至对象存储，既避免阻塞 GPU 算力，又能保证故障恢复后实现比特级或统计等价续训。当预训练主流程收敛并通过内在 BPB 与下游零样本/少样本基准检验（见 [大模型系统评估](evaluation.md)）后，基础模型便会进入下游指令对齐与任务适配阶段（见 [提示工程、指令微调与 LoRA / QLoRA](adaptation.md)）。

## 习题

??? question "习题 1：集群算力预算与 Chinchilla 规模推演"

    某团队拥有 `256` 张 H100 GPU（单卡 BF16 稠密峰值标称算力约 `989 TFLOP/s`），计划连续预训练 `30` 天，集群实测有效算力利用率 `MFU = 40%`。

    1. 估算这次训练可投入的总有效计算量 $C$（单位：FLOPs）。
    2. 按 $C \approx 6 N D$ 与 Chinchilla 计算最优比例 $D = 20 N$，推算最优模型参数量 $N^*$ 与训练词元数 $D^*$。
    3. 若业务目标要求最终模型能在单张 24GB 显存显卡上以 4-bit 量化高效推理，团队应如何基于上述算力预算调整 $(N, D)$ 方案？

    ??? note "参考解答"

        1. **总有效计算量**：
           先算出集群持续有效算力与总秒数：

            $$
            \text{有效吞吐} = 256 \times 989 \times 10^{12} \times 0.40 \approx 1.013 \times 10^{17}\ \text{FLOP/s}
            $$

            $$
            \text{总时间} = 30 \times 86{,}400 = 2{,}592{,}000\ \text{s}
            $$

            $$
            C = 1.013 \times 10^{17} \times 2.592 \times 10^{6} \approx 2.625 \times 10^{23}\ \text{FLOPs}
            $$

        2. **Chinchilla 最优分配**：
           将 $D = 20 N$ 代入 $C = 6 N D = 120 N^2$：

            $$
            N^* = \sqrt{\frac{2.625 \times 10^{23}}{120}} \approx 4.68 \times 10^{10} \approx 46.8\text{B}
            $$

            $$
            D^* = 20 N^* \approx 9.36 \times 10^{11} \approx 0.94\text{T 词元}
            $$

        3. **面向单卡 24GB 推理的调整**：
           `46.8B` 模型即便做 4-bit 量化，仅权重就需要约 `23.4 GB`，算上 KV Cache 无法在单张 24GB 卡上流畅服务。因此应放弃训练计算最优，转为**推理优先的过度训练**：例如把模型规模下调至 `7B ~ 14B`（4-bit 权重仅占 `3.5 ~ 7 GB`，留足上下文 KV Cache 空间），在同样 `2.625e23 FLOPs` 预算下为 `8B` 模型喂入约 $D = C / (6 \times 8 \times 10^9) \approx 5.47\text{T}$ 高质量清洗与退火词元，大幅拉高小尺寸模型的能力上限。

??? question "习题 2：BF16 主权重与深层残差缩放初始化辨析"

    回答以下两个关于预训练数值稳定性的问题：

    1. 既然 BF16 的动态范围已经与 FP32 一致且通常不需要 Loss Scaling，为什么混合精度训练中优化器仍要保留一份 FP32 主权重（Master Weights）？
    2. 某 80 层解码器 Transformer 在第 1 步训练时即出现深层激活大幅膨胀和 Loss 暴涨。若常规线性层初始标准差为 $\sigma = 0.02$，请说明按 GPT-2 残差缩放规则应对哪些投影矩阵调整初始化，调整后的标准差约为多少？

    ??? note "参考解答"

        1. **为何 BF16 仍需 FP32 主权重**：
           BF16 虽有 8 位指数（动态范围 $\sim 10^{\pm 38}$），但尾数位只有 **7 位**，相邻可表示浮点数的相对间距（机器精度）约为 $2^{-7} \approx 7.8 \times 10^{-3}$。当某个权重大小约为 `0.5`、单步学习率乘以梯度产生的更新量约为 `1e-4` 时，在 BF16 中直接执行 `0.5 + 1e-4` 会因精度不足直接被舍入回 `0.5`，微小更新全部丢失（称为梯度吞噬 / Swallowing）。维护 FP32 主权重（23 位尾数，相对精度约 `1.2e-7`）可以忠实累积每一步微调，再将更新后的主权重截断回 BF16 供下一次前向/反向使用。

        2. **残差缩放初始化对象与数值**：
           每一层解码器包含自注意力与 FFN 两个残差子层，共 $2L = 160$ 条残差写入分支。应当对每层**写入残差流的最后一层线性投影**——即注意力的输出投影 $W_O$ 与 FFN 的下投影 $W_{\text{down}}$——进行缩放初始化：

            $$
            \sigma_{\text{proj}} = \frac{0.02}{\sqrt{2 \times 80}} = \frac{0.02}{\sqrt{160}} \approx 0.00158
            $$

           这样 160 个支路相加后的累计方差增长被控制在常数级别，阻止深层激活与输出 Logits 在初始步爆炸。

??? question "习题 3：动手模拟 FP16 动态损失缩放器（Dynamic Loss Scaler）"

    请用纯 Python 3.14 编写模拟函数 `simulate_loss_scaler(raw_grads, init_scale=32.0, growth_interval=2)`，按如下规则模拟 FP16 训练的梯度缩放流程：
    - FP16 最小正规数阈值取 `2**-14`（低于该值则模拟下溢归零），最大可表示数取 `65504.0`（超过则判定溢出）。
    - 每步将原始梯度乘以当前 `scale`；若发生溢出，则跳过该步权重更新、重置连续安全步数并将 `scale` 减半（下限为 `1.0`）；否则执行反缩放更新，当连续无溢出步数达到 `growth_interval` 时将 `scale` 翻倍。

    在模拟梯度序列 `[1e-6, 1e-6, 1e-6, 1e-5, 1200.0, 2e-5, 2e-5, 1e-6, 1e-6]` 上运行，观察小梯度如何被救回以及突发尖峰如何被拦截。

    ??? note "参考解答"

        ```python
        FP16_MIN_NORMAL = 2.0**-14  # 约 6.10e-5
        FP16_MAX = 65504.0


        def simulate_loss_scaler(
            raw_grads: list[float],
            init_scale: float = 32.0,
            growth_interval: int = 2,
        ) -> None:
            scale = init_scale
            good_steps = 0
            applied = 0
            skipped = 0

            for step, g in enumerate(raw_grads, start=1):
                scaled_g = g * scale
                if abs(scaled_g) > FP16_MAX:
                    skipped += 1
                    good_steps = 0
                    old_scale = scale
                    scale = max(1.0, scale / 2.0)
                    print(
                        f"步 {step:2d} | 原始梯度={g:9.2e} | 缩放后={scaled_g:9.2e} "
                        f"| 状态=溢出跳过 | scale: {old_scale:.0f} -> {scale:.0f}"
                    )
                    continue

                fp16_g = 0.0 if abs(scaled_g) < FP16_MIN_NORMAL else scaled_g
                unscaled_g = fp16_g / scale
                applied += 1
                good_steps += 1
                note = "有效更新" if unscaled_g != 0.0 else "下溢归零"
                old_scale = scale
                if good_steps >= growth_interval:
                    scale *= 2.0
                    good_steps = 0
                print(
                    f"步 {step:2d} | 原始梯度={g:9.2e} | 缩放后={scaled_g:9.2e} "
                    f"| 状态={note} | scale: {old_scale:.0f} -> {scale:.0f}"
                )
            print(f"汇总: 执行更新 {applied} 步，溢出跳过 {skipped} 步，最终 scale={scale:.0f}")


        grad_trace = [1e-6, 1e-6, 1e-6, 1e-5, 1200.0, 2e-5, 2e-5, 1e-6, 1e-6]
        simulate_loss_scaler(grad_trace, init_scale=32.0, growth_interval=2)
        ```

        输出：

        ```text
        步  1 | 原始梯度= 1.00e-06 | 缩放后= 3.20e-05 | 状态=下溢归零 | scale: 32 -> 32
        步  2 | 原始梯度= 1.00e-06 | 缩放后= 3.20e-05 | 状态=下溢归零 | scale: 32 -> 64
        步  3 | 原始梯度= 1.00e-06 | 缩放后= 6.40e-05 | 状态=有效更新 | scale: 64 -> 64
        步  4 | 原始梯度= 1.00e-05 | 缩放后= 6.40e-04 | 状态=有效更新 | scale: 64 -> 128
        步  5 | 原始梯度= 1.20e+03 | 缩放后= 1.54e+05 | 状态=溢出跳过 | scale: 128 -> 64
        步  6 | 原始梯度= 2.00e-05 | 缩放后= 1.28e-03 | 状态=有效更新 | scale: 64 -> 64
        步  7 | 原始梯度= 2.00e-05 | 缩放后= 1.28e-03 | 状态=有效更新 | scale: 64 -> 128
        步  8 | 原始梯度= 1.00e-06 | 缩放后= 1.28e-04 | 状态=有效更新 | scale: 128 -> 128
        步  9 | 原始梯度= 1.00e-06 | 缩放后= 1.28e-04 | 状态=有效更新 | scale: 128 -> 256
        汇总: 执行更新 8 步，溢出跳过 1 步，最终 scale=256
        ```

        第 1～2 步时 `scale = 32` 尚不足以把 `1e-6` 抬过 FP16 正规数下界；连续两步无溢出后 `scale` 自动翻倍至 `64`，第 3 步起同等微弱梯度即进入有效更新区。第 5 步遭遇突发大梯度 `1200.0` 引发上溢，缩放器果断跳过本次更新并把 `scale` 折半至 `64`，保护主权重免被 `Inf/NaN` 污染，随后又在平稳步中重新爬升至 `128` 和 `256`。

## 参考资料

- [ApXML：如何构建大语言模型](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [Kaplan et al. (2020), *Scaling Laws for Neural Language Models*](https://arxiv.org/abs/2001.08361)
- [Hoffmann et al. (2022), *Training Compute-Optimal Large Language Models* (Chinchilla)](https://arxiv.org/abs/2203.15556)
- [Loshchilov & Hutter (2019), *Decoupled Weight Decay Regularization* (AdamW), ICLR](https://arxiv.org/abs/1711.05101)
- [Micikevicius et al. (2018), *Mixed Precision Training*, ICLR](https://arxiv.org/abs/1710.03740)
- [PyTorch 官方文档：Automatic Mixed Precision (AMP)](https://pytorch.org/docs/stable/amp.html)
