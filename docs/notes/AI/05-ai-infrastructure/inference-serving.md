# 本地部署与推理引擎：llama.cpp 与 vLLM

训练完成的大语言模型要以可控延迟与合理成本对外提供服务，瓶颈往往不在模型参数表达力，而在显存带宽、动态显存碎片与变长请求调度。本文系统梳理自回归推理的两阶段计算特征与 Roofline 约束、KV Cache 显存账单与前缀复用（Prefix Caching）、FlashAttention 的 IO 感知分块与在线 Softmax 原理、静态批处理与连续批处理（Continuous Batching）的调度差异、vLLM PagedAttention 分页显存管理、无损投机解码（Speculative Decoding）、GGUF 量化与 llama.cpp / Ollama 本地运行链路，以及生产推理服务的并发扩展与 SLO 监控体系。文中纯标准库示例均在 Python 3.14 下实测通过，生产引擎示例基于 `vllm>=0.6` 与 `llama.cpp` 现代命令行接口。

## 自回归推理的硬件瓶颈：Prefill 与 Decode

在 [分词、嵌入与文本生成](../04-llm-and-alignment/tokens.md) 与 [注意力机制](../03-deep-learning/attention.md) 中可以看到，解码器架构的大语言模型按自回归方式逐词元生成文本。一次完整的请求响应在硬件负载上天然分裂为特征截然相反的两个阶段：

1. **预填充阶段（Prefill）**：并行读入长度为 $S_{\text{in}}$ 的全部提示词元，通过矩阵—矩阵乘法（GEMM）一次性完成整段上下文的前向计算，产出首个输出词元并写入各层的 Key / Value 状态。每份模型权重只需从显存（HBM）搬运一次，就能同时服务 $B \cdot S_{\text{in}}$ 个词元，计算密度极高，属于**计算受限（Compute-bound）**阶段，决定用户的**首词元延迟（TTFT，Time To First Token）**。
2. **解码阶段（Decode）**：每次前向仅向已生成序列末尾追加 1 个新词元，计算退化为矩阵—向量乘法（GEMV）。即使只生成 1 个词元，GPU 也必须把完整的模型权重和历史 KV Cache 从 HBM 完整读取一遍到片上计算单元。大量时间耗费在访存搬运而非乘加运算上，属于典型的**访存带宽受限（Memory-bound）**阶段，决定单用户的**单词元间隔延迟（TPOT / ITL，Inter-Token Latency）**。

衡量算子处于计算受限还是访存受限的核心指标是**算术强度（Arithmetic Intensity）**，即每搬运 1 字节数据完成的浮点运算次数（`FLOPs / Byte`）；将其与硬件峰值的**屋顶线拐点（Ridge Point）**对比即可判断瓶颈所在：

$$
I_{\text{arith}} = \frac{\text{FLOPs}}{\text{Bytes Moved}}, \qquad I_{\text{ridge}} = \frac{\text{Peak Compute (FLOP/s)}}{\text{Memory Bandwidth (Byte/s)}}
$$

以单张 NVIDIA A100 80GB SXM（BF16 张量核峰值约 `312 TFLOPS`，HBM 带宽 `2039 GB/s`）为例，其硬件拐点约为 $I_{\text{ridge}} \approx 153\text{ FLOP/Byte}$。当 $I_{\text{arith}} \ll I_{\text{ridge}}$ 时，提高算力几乎无助于缩短延迟，唯有降低权重/缓存字节数（量化、GQA）或增大并发批量（Batching）才能抬高算术强度、压榨吞吐量。

## KV Cache 显存账单与 Prefix Caching 复用

若解码第 $t$ 步时每次都对前 $t$ 个词元重新计算所有层的 Key 和 Value，单步计算量随序列长度线性膨胀，整段生成的总复杂度将恶化为 `O(S^3)`。**KV Cache** 将每个历史词元在各层投影出的 $K, V$ 向量常驻显存，解码新词元时仅计算当前步的 $(q_t, k_t, v_t)$，把 $(k_t, v_t)$ 追加到缓存末尾并与完整历史缓存做注意力计算，从而以显存空间换取算力复用。

### 显存占用公式与 GQA 收益

对于层数为 $L$、每层 KV 头数为 $n_{\text{kv}}$、单头维度为 $d_h$、单元素精度字节数为 $b_{\text{kv}}$（BF16/FP16 取 `2`，FP8 取 `1`）的模型，并发批量大小为 $B$、平均上下文长度为 $S$ 时，KV Cache 的总显存占用为：

$$
M_{\text{KV}} = 2 \cdot B \cdot S \cdot L \cdot n_{\text{kv}} \cdot d_h \cdot b_{\text{kv}}
$$

其中系数 `2` 对应 Key 与 Value 两份张量。传统多头注意力（MHA）中 $n_{\text{kv}} = n_q$，长上下文与高并发下 KV Cache 极易反超模型权重本身成为显存主耗材；现代开源底座（如 Llama 3、Qwen2.5、Mistral）普遍采用**分组查询注意力（GQA，Grouped-Query Attention）**，令多个 Query 头共享同一组 KV 头（例如 32 个 Q 头共享 8 个 KV 头），直接将 KV Cache 显存与 Decode 阶段缓存读取带宽同步压缩为原来的 $1/4$。

下面的纯 Python 3.14 脚本以 Llama-3 8B（32 层、GQA 8 个 KV 头、`head_dim=128`）在 A100 80GB 上运行为例，定量对比 Prefill 与 Decode、BF16 与 INT4 权重在不同批量和序列长度下的显存与算术强度：

```python
def analyze_phase(
    phase: str, w_bytes: float, seq_len: int, batch: int,
    params_b: float = 8.0, layers: int = 32, kv_heads: int = 8,
    head_dim: int = 128, kv_bytes: int = 2,
    gpu_tflops: float = 312.0, gpu_bw_gbps: float = 2039.0,
) -> tuple[float, float, float, float]:
    w_total = params_b * 1e9 * w_bytes
    kv_total = batch * seq_len * (2 * layers * kv_heads * head_dim * kv_bytes)
    # Prefill 一次性处理 B * S 个词元，Decode 每步仅生成 B 个词元，两者都须完整读取权重与 KV
    tokens_computed = batch * seq_len if phase == "Prefill" else batch
    flops = 2.0 * tokens_computed * params_b * 1e9
    intensity = flops / (w_total + kv_total)
    ridge = (gpu_tflops * 1e12) / (gpu_bw_gbps * 1e9)
    return w_total / (1024**3), kv_total / (1024**3), intensity, ridge


cases = [
    ("Prefill", "BF16", 2.0, 2048, 1),
    ("Decode ", "BF16", 2.0, 2048, 1),
    ("Decode ", "BF16", 2.0, 8192, 16),
    ("Decode ", "BF16", 2.0, 8192, 64),
    ("Decode ", "INT4", 0.56, 8192, 1),
    ("Decode ", "INT4", 0.56, 8192, 64),
]
for phase, prec, w_bytes, seq_len, batch in cases:
    w_gib, kv_gib, intensity, ridge = analyze_phase(phase.strip(), w_bytes, seq_len, batch)
    regime = "Compute-bound" if intensity >= ridge else "Memory-bound"
    print(
        f"{phase} | {prec} | S={seq_len:4d} B={batch:2d} | "
        f"权重={w_gib:5.2f} GiB | KV={kv_gib:5.2f} GiB | "
        f"算术强度={intensity:6.1f} FLOP/B -> {regime}"
    )
```

输出：

```text
Prefill | BF16 | S=2048 B= 1 | 权重=14.90 GiB | KV= 0.25 GiB | 算术强度=2014.2 FLOP/B -> Compute-bound
Decode  | BF16 | S=2048 B= 1 | 权重=14.90 GiB | KV= 0.25 GiB | 算术强度=   1.0 FLOP/B -> Memory-bound
Decode  | BF16 | S=8192 B=16 | 权重=14.90 GiB | KV=16.00 GiB | 算术强度=   7.7 FLOP/B -> Memory-bound
Decode  | BF16 | S=8192 B=64 | 权重=14.90 GiB | KV=64.00 GiB | 算术强度=  12.1 FLOP/B -> Memory-bound
Decode  | INT4 | S=8192 B= 1 | 权重= 4.17 GiB | KV= 1.00 GiB | 算术强度=   2.9 FLOP/B -> Memory-bound
Decode  | INT4 | S=8192 B=64 | 权重= 4.17 GiB | KV=64.00 GiB | 算术强度=  14.0 FLOP/B -> Memory-bound
```

这组计算直接揭示了推理优化的三条底层规律：

- 同样是单请求 `S=2048`，Prefill 算术强度高达 `2014.2 FLOP/B`（远超拐点 `153`），而 Decode 骤降至 `1.0 FLOP/B`，两者存在三个数量级的计算密度鸿沟。
- 单用户本地部署（`B=1`）时，权重读取占据绝大部分 HBM 带宽，将权重从 BF16 压缩到 4-bit（如 `Q4_K_M` 约 `0.56 Byte/参数`）可把单用户生成速度直接拉升近 3 倍。
- 高并发长上下文服务（`B=64, S=8192`）时，KV Cache 膨胀至 `64.00 GiB`，反超权重体积与访存占比，此时仅量化权重对 Decode 算术强度提升有限（`12.1 -> 14.0`），必须配合 KV 块级复用、FP8 KV 量化与精细显存管理才能突破并发天花板。

### Prefix Caching（前缀缓存复用）

真实线上业务中，大量请求共享完全相同的前缀词元序列：例如统一的 System Prompt、少样本示例模板、多轮对话的历史轮次，或是同一篇长文档下的连续追问。若对每个新请求都重跑整段前缀的 Prefill，不仅重复消耗算力，还拉高 TTFT。

**Automatic Prefix Caching**（vLLM）与 **RadixAttention**（SGLang）利用因果注意力的单向依赖特性——前缀第 $t$ 个词元的 KV 向量只依赖前 $t$ 个词元、不受后续用户输入影响——将已计算完毕的 KV 物理块按前缀词元序列的滚动哈希（或基数树 Radix Tree 路径）索引并常驻空闲显存池中，采用 LRU 策略按需淘汰：

- 当新请求到达时，引擎按块大小（如每 16 个词元为一个块）逐块匹配前缀哈希；命中前缀的块直接增加引用计数复用，无需重新计算。
- Prefill 只需计算未命中的后缀增量词元，在超长 System Prompt 或多轮 Agent 工具轨迹场景下，可将 TTFT 降低一个数量级。
- 业务侧要最大化 Prefix Caching 命中率，应**把稳定不变的指令与工具定义放在提示最前端**，而将时间戳、请求 ID、用户动态输入放在尾部；哪怕在提示开头插入一个动态日期字符，也会导致整条前缀哈希从第一块起全部失配。

## FlashAttention：IO 感知分块与在线 Softmax

标准缩放点积注意力 $\text{Attention}(Q, K, V) = \text{softmax}(QK^\top / \sqrt{d_k}) V$ 在长序列 Prefill 中存在严重的显存与带宽瓶颈：即便最终只需要形状为 `(N, d)` 的输出矩阵，朴素实现仍会先计算并向 HBM 写回形状为 `(N, N)` 的注意力分数矩阵 $S$，再从 HBM 读回做 Softmax 写出概率矩阵 $P$，最后再读回与 $V$ 相乘。HBM 访问量与临时显存占用均达到 `O(N^2)`。

现代 GPU 拥有清晰的两级片上存储层次：大容量但较慢的 **HBM**（例如 80 GB、带宽约 `2~3 TB/s`），以及极小但极快的片上 **SRAM**（每流多处理器数百 KB、汇总带宽可达 `19+ TB/s`）。**FlashAttention**（Dao et al., 2022；FlashAttention-2 / 3 持续优化了 Warp 分工与 Hopper 异步张量搬运）从存储层次出发，在不改变精确数学结果的前提下消除 `O(N^2)` HBM 读写：

1. **分块加载（Tiling）**：将 $Q, K, V$ 沿序列维切分为适合放进 SRAM 的小块 $Q_i, K_j, V_j$，在单个融合 CUDA Kernel 内把块搬入 SRAM 计算局部注意力分数 $S_{ij} = Q_i K_j^\top / \sqrt{d_k}$，全程不将完整的 $N \times N$ 矩阵写回 HBM。
2. **在线 Softmax（Online Softmax）**：Softmax 原本需要看完整行才能确定全局最大值 $m$ 与归一化分母 $l$。FlashAttention 在逐块扫描 $j = 1, 2, \dots, T_c$ 时动态维护当前行已见分块的运行最大值 $m^{(j)}$、指数和 $l^{(j)}$ 与输出累加器 $O^{(j)}$，每遇新块即用校正系数对历史结果无损重缩放：

$$
m_{\text{new}} = \max(m_{\text{prev}}, m_{\text{blk}}), \qquad \alpha = e^{m_{\text{prev}} - m_{\text{new}}}
$$

$$
l_{\text{new}} = l_{\text{prev}} \cdot \alpha + \sum_{k \in \text{blk}} e^{s_k - m_{\text{new}}}, \qquad O_{\text{new}} = \frac{O_{\text{prev}} \cdot l_{\text{prev}} \cdot \alpha + \sum_{k \in \text{blk}} e^{s_k - m_{\text{new}}} v_k}{l_{\text{new}}}
$$

这一机制使注意力前向的额外显存占用从 `O(N^2)` 降至 `O(N)`，HBM 读写量从 `O(N^2)` 降至 `O(N^2 d^2 / M_{\text{SRAM}})`，在超长上下文 Prefill 场景下带来 2～4 倍实际端到端加速。

下面用纯 Python 3.14 验证单行查询向量的分块在线 Softmax 加权输出与全量标准注意力的数值等价性：

```python
import math


def standard_attn(q: list[float], keys: list[list[float]], vals: list[list[float]]) -> list[float]:
    scale = 1.0 / math.sqrt(len(q))
    scores = [sum(a * b for a, b in zip(q, k)) * scale for k in keys]
    m = max(scores)
    exps = [math.exp(s - m) for s in scores]
    denom = sum(exps)
    return [sum((e / denom) * v[j] for e, v in zip(exps, vals)) for j in range(len(vals[0]))]


def tiled_online_attn(
    q: list[float], keys: list[list[float]], vals: list[list[float]], block_size: int = 2
) -> list[float]:
    scale, dim_v = 1.0 / math.sqrt(len(q)), len(vals[0])
    m_prev, l_prev, o_prev = float("-inf"), 0.0, [0.0] * dim_v
    for i in range(0, len(keys), block_size):
        k_blk, v_blk = keys[i : i + block_size], vals[i : i + block_size]
        scores = [sum(a * b for a, b in zip(q, k)) * scale for k in k_blk]
        m_new = max(m_prev, max(scores))
        alpha = 0.0 if m_prev == float("-inf") else math.exp(m_prev - m_new)
        p_blk = [math.exp(s - m_new) for s in scores]
        l_new = l_prev * alpha + sum(p_blk)
        o_prev = [
            (o_prev[j] * l_prev * alpha + sum(p * v[j] for p, v in zip(p_blk, v_blk))) / l_new
            for j in range(dim_v)
        ]
        m_prev, l_prev = m_new, l_new
    return o_prev


q_vec = [0.8, -0.3, 0.5, 0.2]
k_mat = [
    [0.4, 0.1, -0.2, 0.9], [-0.5, 0.7, 0.3, 0.1], [0.9, -0.4, 0.6, 0.2],
    [0.2, 0.8, -0.1, -0.6], [0.6, 0.2, 0.5, 0.3], [-0.3, -0.2, 0.7, 0.4],
]
v_mat = [
    [1.0, 0.2, -0.5], [0.3, 1.2, 0.4], [-0.4, 0.6, 1.1],
    [0.8, -0.7, 0.2], [0.5, 0.5, 0.5], [-0.2, 0.9, -0.3],
]
ref = standard_attn(q_vec, k_mat, v_mat)
tiled = tiled_online_attn(q_vec, k_mat, v_mat, block_size=2)
print("标准全量输出:", [round(x, 6) for x in ref])
print("分块在线输出:", [round(x, 6) for x in tiled])
print(f"最大绝对误差: {max(abs(a - b) for a, b in zip(ref, tiled)):.2e}")
```

输出：

```text
标准全量输出: [0.264524, 0.469097, 0.311125]
分块在线输出: [0.264524, 0.469097, 0.311125]
最大绝对误差: 5.55e-17
```

在 Decode 阶段，由于查询长度只有 `1` 而键值历史极长，普通分块难以占满 GPU 上百个流多处理器，因此推理引擎进一步采用 **FlashDecoding**（沿 KV 序列维拆分多个并行分块同时计算局部结果，再用在线 Softmax 归约合并），在单请求长上下文场景中大幅提升流多处理器占用率。

## 连续批处理与 vLLM PagedAttention

仅靠单算子加速无法解决生产高并发服务的核心矛盾：不同用户的输入长度、生成长度高度随机且无法预知。传统静态批处理与连续显存预分配会迅速把吞吐量拖入谷底。

### 静态批处理 vs Continuous Batching（连续批处理）

在**静态批处理（Request-level Batching）**中，引擎把 $B$ 条请求打包成一个固定批次送入 GPU：较短的提示词必须补齐 `<PAD>` 到批次最长长度，更糟的是**整批必须等到最长的那条请求吐出 `<EOS>` 后才能释放槽位、接收新请求**。一旦批内混入一条输出 1500 词元的长回复，其余 15 条早已在 50 词元处结束的槽位全程空转。

**连续批处理（Continuous Batching / Iteration-level Scheduling，最早由 Orca 系统化）**将调度粒度细化到**单次前向迭代步**：

- 每完成 1 个 Decode 步，调度器立即检查哪些序列生成了停止词元或达到 `max_tokens`，当场将其移出运行队列并回收其 KV 显存。
- 等待队列中的新请求在下一个迭代步立刻补位插入，无需等待同批其余长请求结束。
- 不同长度序列的线性层计算把所有待处理词元拼接为紧凑二维张量统一执行 GEMM，消除填充计算浪费，仅在注意力算子内部按各序列真实长度索引各自的 KV Cache。

```mermaid
flowchart LR
    subgraph Static["静态批处理 (请求级调度)"]
        S1["批次 A: R1(短) 与 R2(长)"] --> S2["R1 提前结束但槽位空等 R2"]
        S2 --> S3["R2 结束后才启动批次 B (R3, R4)"]
    end
    subgraph Continuous["连续批处理 (迭代步级调度)"]
        C1["步 1-2: R1 与 R2 并行解码"] --> C2["R1 结束立即回收槽位并插入 R3"]
        C2 --> C3["R3 结束立即插入 R4, GPU 持续满载"]
    end
```

### Chunked Prefill 与 Prefill-Decode 分离

连续批处理仍有一个常见延迟抖动源：当一条超长提示（如 16K 词元）进入运行池执行整段 Prefill 时，单次前向耗时会飙升至数百毫秒，把同批正在平滑解码的其余在线请求全部卡顿，引发严重的 ITL 尖刺。现代推理引擎给出两层解法：

- **分块预填充（Chunked Prefill）**：设定每步迭代的词元预算上限（如 `max_num_batched_tokens = 2048`），把长提示切分为多个定长块，与当前所有 Decode 请求的单个新词元拼在同一次前向中联合执行，既平滑了 Decode 尾延迟，又用 Prefill 块填补了 Decode 的算力闲置。
- **Prefill-Decode 分离部署（PD Disaggregation）**：在超大规模集群中（如 Mooncake、DistServe、vLLM Disaggregated Prefill），将计算密集的 Prefill 节点与带宽密集的 Decode 节点物理拆分为两组实例，Prefill 完成后通过 RDMA / NVLink 将生成的 KV Cache 异步传输给 Decode 节点续跑，彻底消除两个阶段互相干扰，并允许按业务长短文比例独立扩缩容。

### vLLM PagedAttention：分页显存管理

连续批处理要求引擎能随时为任意长度的新老请求动态增删 KV 显存。传统框架在请求到来时往往按模型最大上下文长度（例如 `8192` 或 `32768`）一次性预分配连续显存，导致严重浪费：

- **内部碎片**：为最大长度预留的连续缓冲区中，实际只用掉极小比例（许多请求只生成几十词元）。
- **预留浪费**：即使按当前已生成长度预留未来步的连续缓冲，尚未到达的槽位也长期不可被他人借用。
- **外部碎片**：不同长度请求频繁申请释放连续大块，在显存中留下大量零散空洞，导致总空闲显存充足却分配失败。

vLLM 的核心机制 **PagedAttention** 借鉴操作系统虚拟内存的分页思想，彻底解耦序列的**逻辑 KV 视图**与 GPU HBM 中的**物理显存布局**：

- 将 GPU 可用 KV 显存池预先划分为大小均一、固定容纳 `block_size`（常见为 `16` 或 `32`）个词元的**物理 KV 块（Physical Block）**。
- 每条序列只需维护一张轻量级的**块表（Block Table）**，记录逻辑块号到物理块号的映射以及最后一块的已填充词元数；物理块在 HBM 中完全不必连续，随解码进度用满一块再按需申请下一块。
- 序列末尾的未满块最多浪费不足 `block_size - 1` 个词元，官方基准实测将 KV 显存浪费从传统系统的 60%～80% 压低至 **4% 以下**，相同显存下可同时承载数倍并发请求。
- **写时复制（Copy-on-Write，CoW）**：同一条提示生成的多个并行采样分支（`n > 1`）、Beam Search 候选束，或命中 Prefix Caching 的多个用户请求，只需把各自块表指向同一组物理块并递增引用计数；只有当某个分支需要向共享末尾块追加不同词元时，才触发 CoW 复制出独立物理块写入，极大压缩共享上下文显存。

```mermaid
flowchart LR
    subgraph ReqA["请求 A 逻辑块表"]
        LA0["逻辑块 0 (系统提示 0-15)"]
        LA1["逻辑块 1 (用户 A 提问)"]
    end
    subgraph ReqB["请求 B 逻辑块表"]
        LB0["逻辑块 0 (系统提示 0-15)"]
        LB1["逻辑块 1 (用户 B 提问)"]
    end
    subgraph HBM["GPU 物理 KV 块池 (非连续)"]
        P2["物理块 2 (引用计数 = 2)"]
        P5["物理块 5 (引用计数 = 1)"]
        P7["物理块 7 (引用计数 = 1)"]
        P9["物理块 9 (空闲)"]
    end
    LA0 --> P2
    LB0 --> P2
    LA1 --> P5
    LB1 --> P7
```

下面用纯 Python 3.14 模拟对比静态批处理与连续批处理的槽位利用率，并演练 PagedAttention 物理块表在共享系统前缀上的引用计数与写时复制（CoW）过程：

```python
import math


def simulate_batching(requests: list[tuple[str, int]], max_batch: int = 2) -> None:
    useful = sum(length for _, length in requests)
    # 静态批处理：整批必须等待最长序列结束
    groups = [requests[i : i + max_batch] for i in range(0, len(requests), max_batch)]
    s_steps = sum(max(n for _, n in g) for g in groups)
    s_waste = sum(max(n for _, n in g) - n for g in groups for _, n in g)
    # 连续批处理：每步回收完成槽位并立刻补入等待队列
    queue, active, c_steps = [n for _, n in requests], [], 0
    while queue or active:
        while len(active) < max_batch and queue:
            active.append(queue.pop(0))
        c_steps += 1
        active = [rem - 1 for rem in active if rem > 1]
    print(f"静态批处理 | 总步数={s_steps:2d} | 填充浪费={s_waste:2d} 槽步 | 槽位利用率={useful / (s_steps * max_batch):.1%}")
    print(f"连续批处理 | 总步数={c_steps:2d} | 填充浪费= 0 槽步 | 槽位利用率={useful / (c_steps * max_batch):.1%}")


class PagedKVPool:
    def __init__(self, num_blocks: int, block_size: int) -> None:
        self.block_size = block_size
        self.free_blocks = list(range(num_blocks))
        self.ref_count: dict[int, int] = {}
        self.tables: dict[str, list[int]] = {}
        self.lengths: dict[str, int] = {}

    def alloc(self) -> int:
        bid = self.free_blocks.pop(0)
        self.ref_count[bid] = 1
        return bid

    def create_prefix(self, seq_id: str, num_tokens: int) -> None:
        self.tables[seq_id] = [self.alloc() for _ in range(math.ceil(num_tokens / self.block_size))]
        self.lengths[seq_id] = num_tokens

    def fork(self, src_id: str, dst_id: str) -> None:
        self.tables[dst_id] = list(self.tables[src_id])
        self.lengths[dst_id] = self.lengths[src_id]
        for bid in self.tables[dst_id]:
            self.ref_count[bid] += 1

    def append_token(self, seq_id: str) -> str:
        cur_len = self.lengths[seq_id]
        self.lengths[seq_id] += 1
        if cur_len % self.block_size == 0:
            bid = self.alloc()
            self.tables[seq_id].append(bid)
            return f"新分配物理块 #{bid}"
        last = self.tables[seq_id][-1]
        if self.ref_count[last] > 1:
            self.ref_count[last] -= 1
            bid = self.alloc()
            self.tables[seq_id][-1] = bid
            return f"触发 CoW: 物理块 #{last} -> #{bid}"
        return f"原地写入物理块 #{last}"


simulate_batching([("R1", 2), ("R2", 7), ("R3", 3), ("R4", 5)], max_batch=2)
pool = PagedKVPool(num_blocks=8, block_size=4)
pool.create_prefix("sys_prompt", num_tokens=6)
pool.fork("sys_prompt", "req_A")
pool.fork("sys_prompt", "req_B")
print("共享前缀后块表:", pool.tables, "引用计数:", pool.ref_count)
print("req_A 追加 1 词元 ->", pool.append_token("req_A"))
print("req_B 追加 1 词元 ->", pool.append_token("req_B"))
print("分叉后块表:", pool.tables, "剩余空闲块:", pool.free_blocks)
```

输出：

```text
静态批处理 | 总步数=12 | 填充浪费= 7 槽步 | 槽位利用率=70.8%
连续批处理 | 总步数=10 | 填充浪费= 0 槽步 | 槽位利用率=85.0%
共享前缀后块表: {'sys_prompt': [0, 1], 'req_A': [0, 1], 'req_B': [0, 1]} 引用计数: {0: 3, 1: 3}
req_A 追加 1 词元 -> 触发 CoW: 物理块 #1 -> #2
req_B 追加 1 词元 -> 触发 CoW: 物理块 #1 -> #3
分叉后块表: {'sys_prompt': [0, 1], 'req_A': [0, 2], 'req_B': [0, 3]} 剩余空闲块: [4, 5, 6, 7]
```

可以看到，物理块 `#0`（满块）始终被三个序列只读共享、引用计数保持为 3，只有末尾未满块 `#1` 在 `req_A` 与 `req_B` 各自写入不同新词元时触发写时复制，既保障隔离又避免了整段前缀的重复拷贝。

## 投机解码（Speculative Decoding）

即使把显存管理做到极致，单个低并发请求在 Decode 阶段仍受限于自回归串行依赖：每生成 1 个词元都得完整读取一次大模型权重，GPU 计算单元大量空闲。**投机解码（Speculative Decoding）**利用一个关键事实——**大模型一次性并行验证 $K$ 个候选词元的耗时，与只解码 1 个词元的耗时几乎相同**（因为内存带宽受限时多算几个词元只是顺带填补了空闲算力）——打破串行生成瓶颈，同时在数学上保证输出分布与原始目标模型**完全一致（无损）**。

### 草拟—并行校验—修正采样机制

设大而慢的目标模型输出分布为 $p(x)$，小而快的草稿模型（Draft Model，如 70B 大模型搭配同词表的 1B～3B 小模型，或采用 Medusa / EAGLE 轻量级预测头、N-gram 前缀匹配）输出分布为 $q(x)$。单轮投机步包含三步：

1. **快速草拟**：草稿模型连续自回归生成 $K$ 个候选词元 $\tilde{x}_1, \dots, \tilde{x}_K$，并记录每一步概率 $q_i(\tilde{x}_i)$。
2. **并行验证**：将这 $K$ 个草稿词元一次性拼接到输入末尾，交给目标模型执行**单次前向传播**，并行得到每个位置的真实条件分布 $p_1, \dots, p_{K+1}$。
3. **无损修正拒绝采样（Modified Rejection Sampling）**：从 $i = 1$ 到 $K$ 顺序检验每个草稿词元 $\tilde{x}_i$：
   - 以概率 $\min\left(1, \frac{p_i(\tilde{x}_i)}{q_i(\tilde{x}_i)}\right)$ 接受 $\tilde{x}_i$。
   - 一旦在某位置 $j$ 被拒绝，立即丢弃其后的所有草稿，并从修正残差分布中重采样 1 个合法词元替代：

$$
p_{\text{res}}(x) = \frac{\max\big(0, p_j(x) - q_j(x)\big)}{\sum_{x'} \max\big(0, p_j(x') - q_j(x')\big)}
$$

   - 若全部 $K$ 个草稿均被接受，还可直接利用目标模型已经顺带算出的第 $K+1$ 个分布 $p_{K+1}$ 再免费采样 1 个额外词元，单轮最多前进 $K + 1$ 步。

可以严格验证每个词元 $x$ 最终被输出的总概率恰等于目标分布 $p(x)$：

$$
\Pr(X = x) = q(x) \min\left(1, \frac{p(x)}{q(x)}\right) + \big(1 - \beta\big) \frac{\max(0, p(x) - q(x))}{1 - \beta} = \min(p(x), q(x)) + \max(0, p(x) - q(x)) = p(x)
$$

其中 $\beta = \sum_x \min(p(x), q(x))$ 是单步期望接受率。设草稿与目标模型单步耗时之比为 $c = T_{\text{draft}} / T_{\text{target}}$，则每轮期望推进词元数为 $\frac{1 - \beta^{K+1}}{1 - \beta}$，理论端到端加速比约为：

$$
\text{Speedup} \approx \frac{1 - \beta^{K+1}}{(1 - \beta)(K c + 1)}
$$

### 适用边界与工程取舍

投机解码并非在所有场景下都带来正收益：

- **最适合低并发延迟敏感场景**（例如本地个人助手、低 QPS 代码补全、结构化抽取与摘要改写）：此时大模型处于严重的 Memory-bound，并行验证 $K$ 个草稿几乎不增加目标前向耗时，代码与摘要任务因词元可预测性高，$\beta$ 常可达 `0.75 ~ 0.90`，实测可获得 `1.8x ~ 3.0x` 加速。
- **高并发满载时可能反降吞吐**：当线上批量已经大到让目标模型逼近 Compute-bound 时，额外验证 $K$ 个草稿（尤其被拒绝的草稿）会占用真实 FLOPs 并消耗额外显存，反而拖慢整体吞吐。因此生产环境通常根据实时并发队列长度动态开关投机解码，或改用更轻量的 EAGLE 特征预测头与基于历史文本的 Prompt Lookup（N-gram 匹配，无需加载额外草稿模型权重）。

## 本地部署生态：GGUF、llama.cpp 与 Ollama

在个人笔记本、工作站或边缘服务器上部署大模型时，常见约束是缺少昂贵的数据中心 GPU、显存有限（如 8GB～24GB），或采用 Apple Silicon 统一内存（CPU 与 GPU 共享高带宽 LPDDR 内存）。这一领域以 **GGUF 格式**、**llama.cpp** 引擎和 **Ollama** 上层管理器构成了事实标准。

### GGUF 格式与量化命名解读

**GGUF（GPT-Generated Unified Format）**是 llama.cpp 定义的单文件二进制模型封装格式，将模型架构超参数、分词器词表、对话模板元数据与张量权重打包在同一个文件中，并支持 `mmap` 零拷贝内存映射加载，启动极快。

实际下载 GGUF 权重时，文件名中的量化标识直接决定了显存占用与质量折中（其中 `K-quant` 为按重要层分配混合位宽的分块量化方案，注意力关键投影与输出头往往保留更高精度）：

| 量化档位 | 平均有效位宽 | 8B 模型体积（约） | 质量折损特征 | 典型适用场景 |
| :--- | :---: | :---: | :--- | :--- |
| `F16` / `BF16` | `16.0 bpw` | `16.0 GB` | 无量化损失（基准） | 精度对齐基线、高显存工作站 |
| `Q8_0` | `8.5 bpw` | `8.5 GB` | 困惑度几乎与 FP16 重合 | 内存充裕、追求近乎无损的本地主力 |
| `Q6_K` | `6.6 bpw` | `6.6 GB` | 极低损失，长程推理稳健 | 兼顾高质量与显存预算的常用档位 |
| `Q4_K_M` | `4.8 bpw` | `4.9 GB` | 轻量损失，性价比平衡最好 | 个人电脑与边缘节点默认首选 |
| `Q3_K_M` / `IQ3_XS` | `3.5 ~ 3.9 bpw` | `3.6 ~ 4.0 GB` | 复杂代码与长文本指令遵循开始退化 | 显存极紧、以大模型替代小模型时尝试 |
| `Q2_K` | `2.6 bpw` | `2.8 GB` | 明显幻觉与重复风险 | 仅作极限验证，不建议生产或严肃任务 |

> 一个实用的本地选型经验：在同等内存预算下，**更大参数的 `Q4_K_M` 模型通常明显强于更小参数的 `FP16` 模型**（例如 `14B Q4_K_M` 约 `9 GB`，能力远胜 `7B FP16` 约 `14 GB`），但不要把量化压低到 3-bit 以下换取勉强塞入。

### llama.cpp 核心机制与命令行实践

`llama.cpp` 采用无外部重依赖的 C/C++ 实现（底层张量库为 `ggml`），支持 Apple Metal、CUDA、ROCm、Vulkan 及 AVX2/AVX-512/NEON CPU 后端，最大的工程特色是**混合异构卸载（Layer Offloading）**：当 GPU 显存装不下完整模型时，通过 `-ngl`（`--n-gpu-layers`）参数将前 $k$ 层放进 GPU 显存、剩余层留在系统内存由 CPU 计算，虽会受 PCIe 跨总线搬运拖慢速度，却让显存不足的机器也能稳定运行大模型。

以下为安装 `llama.cpp` 后启动 OpenAI 兼容本地服务的常用命令（依赖本机已编译或通过 Homebrew 安装 `llama.cpp`，以及本地已下载对应 `.gguf` 文件）：

```sh
# 启动本地 OpenAI 兼容推理服务（暴露 /v1/chat/completions 与 /metrics）
llama-server -m ./models/Qwen2.5-7B-Instruct-Q4_K_M.gguf \
  --host 127.0.0.1 --port 8080 --n-gpu-layers 99 \
  --ctx-size 8192 --parallel 4 --flash-attn on \
  --cache-type-k q8_0 --cache-type-v q8_0
```

关键参数含义：

- `--n-gpu-layers 99`：尽量将全部 Transformer 层卸载到 GPU（显存不足时调小该数值实现 GPU+CPU 混合推理）。
- `--ctx-size 8192` 与 `--parallel 4`：为服务分配总计 8192 词元的 KV 槽位池并划分为 4 个并发槽（每并发槽平均 2048，若需每路独立 8192 则应将 `--ctx-size` 设为 `32768`）。
- `--flash-attn on` 与 `--cache-type-k/v q8_0`：启用 FlashAttention 并将 KV Cache 压缩为 8-bit，显著压低长上下文显存占用。

### Ollama 本地运行与 Modelfile 封装

**Ollama** 在 `llama.cpp` 之上封装了类似 Docker 的模型镜像分发、守护进程生命周期管理、自动按需加载/超时卸载显存（`OLLAMA_KEEP_ALIVE`）以及开箱即用的 REST / OpenAI 兼容接口（默认监听 `http://127.0.0.1:11434`），非常适合开发调试与单机桌面工具集成：

```sh
# 拉取并交互式运行模型（默认采用 4-bit 量化版本）
ollama pull qwen2.5:7b
ollama run qwen2.5:7b

# 查看当前常驻显存的模型、GPU/CPU 切分比例与上下文大小
ollama ps

# 通过自定义 Modelfile 固化上下文窗口与采样参数
cat <<'EOF' > Modelfile
FROM qwen2.5:7b
PARAMETER num_ctx 8192
PARAMETER temperature 0.2
SYSTEM "仅依据给定事实简洁回答，不确定时明确说明。"
EOF
ollama create qwen2.5-local-analyst -f Modelfile
```

应用代码对接 `llama-server` 或 Ollama 的 OpenAI 兼容接口（含流式输出、超时重试与结构化结果解析）可参见 [大模型客户端、流式输出与结构化结果](../../Python/05-applications/03-ai-and-llm-development/01-llm-native-client.md)。

## 生产 GPU 推理引擎与 vLLM 部署实践

当业务从单机个人使用升级到多用户高并发在线服务时，GPU 资源利用率与每百万词元成本成为首要指标。主流推理引擎的定位各有侧重：

| 推理引擎 | 核心语言与生态 | 优势强项 | 典型量化与并行支持 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **llama.cpp / Ollama** | C/C++ + Go 封装 | 跨平台极简部署、CPU/Apple Silicon 友好、支持显存不足混合卸载 | GGUF（K-quants / I-quants）；偏单机单卡 | 个人开发、桌面隐私助手、边缘端低并发 |
| **vLLM** | Python + CUDA/C++ | PagedAttention、高吞吐连续批处理、模型覆盖最广、社区生态成熟 | AWQ、GPTQ、FP8、BitsAndBytes；TP / PP 多卡 | 绝大多数线上通用 GPU API 服务首选 |
| **SGLang** | Python + CUDA | RadixAttention 前缀树高命中缓存、结构化 JSON 受限解码零开销 | FP8、AWQ、GPTQ；TP / DP / PD 分离 | 多轮 Agent、长共享前缀、高密度结构化输出 |
| **TensorRT-LLM** | C++ / TensorRT 引擎 | 针对特定 NVIDIA 架构离线编译极限融合 Kernel，单请求延迟最低 | FP8、INT4 AWQ/SmoothQuant；TP / PP | 对延迟极端敏感、模型版本稳定、有专职基建团队的头部集群 |
| **Hugging Face TGI** | Rust 路由 + Python/CUDA | 与 Hugging Face 生态集成紧密、部署轻量 | AWQ、GPTQ、EETQ、FP8；TP 多卡 | 中小规模快速接入 HF 模型仓库 |

### vLLM 离线批处理与在线服务部署

在生产 GPU（需提前安装 `vllm>=0.6` 与匹配的 CUDA 环境）中，vLLM 同时支持离线批量推理（适合离线数据标注、批量评测与文档抽取）与兼容 OpenAI 协议的在线服务。

离线批处理 Python 模板（需安装 `vllm` 与 GPU 环境）：

```python
# 依赖: pip install vllm (需 NVIDIA CUDA / AMD ROCm 环境)
from vllm import LLM, SamplingParams

llm = LLM(
    model="Qwen/Qwen2.5-7B-Instruct-AWQ",
    quantization="awq",            # 自动检测或显式指定 AWQ 4-bit 量化
    dtype="half",                  # AWQ 内核通常以 FP16 计算激活
    tensor_parallel_size=1,        # 多卡推理时设为 2/4/8
    gpu_memory_utilization=0.90,   # 预留 10% 显存缓冲，其余划分给 KV 块池
    max_model_len=8192,            # 限制最大上下文以释放更多并发 KV 块
    enable_prefix_caching=True,    # 开启自动前缀缓存复用
)
sampling_params = SamplingParams(temperature=0.2, top_p=0.9, max_tokens=256)
prefix = "你是数据工程助手，请用一句话解释以下术语的核心作用。\n术语："
prompts = [prefix + t for t in ("PagedAttention", "Continuous Batching", "Chunked Prefill")]

for output in llm.generate(prompts, sampling_params):
    print(f"输入: {output.prompt!r}\n输出: {output.outputs[0].text.strip()!r}\n")
```

在线高并发 API 服务启动模板（`vllm serve` 会自动暴露 `/v1/chat/completions` 与 Prometheus 监控端点 `/metrics`）：

```sh
# 2 卡张量并行部署 AWQ 量化模型，开启前缀缓存与分块预填充
vllm serve Qwen/Qwen2.5-32B-Instruct-AWQ \
  --host 0.0.0.0 --port 8000 --quantization awq \
  --tensor-parallel-size 2 --max-model-len 16384 \
  --gpu-memory-utilization 0.90 --max-num-seqs 128 \
  --enable-prefix-caching --enable-chunked-prefill
```

关于多卡部署中的**张量并行（TP）与数据并行副本（Replica）取舍**：单卡显存装得下模型与目标并发 KV Cache 时，**优先部署多个独立单卡副本并在网关做负载均衡**（零跨卡通信、吞吐线性扩展）；只有当模型权重加上必需的 KV 空间超过单卡显存，或单请求 TTFT/TPOT 无法满足延迟 SLO 时，才在机内 NVLink 域内启用 `tensor_parallel_size` 切分单实例（多卡通信原理详见 [分布式训练基础：DDP、ZeRO / FSDP 与并行策略](distributed-training.md)）。

## 生产服务并发、吞吐与延迟监控

推理服务上线后，不能只盯着 GPU 利用率百分比——Decode 阶段哪怕算力单元闲着，NVIDIA SMI 也常显示高 `GPU-Util`（因为只要有 Kernel 占着流多处理器在等显存搬运就会计为活跃）。生产可观测性必须同时围绕**用户体验延迟、系统吞吐与 KV 显存健康度**建立指标看板：

| 指标类别 | 核心指标 | 含义与关注分位 | 典型异常信号与排查方向 |
| :--- | :--- | :--- | :--- |
| **响应延迟** | **TTFT**（首词元延迟） | 请求入队到吐出第 1 个词元耗时，看 `P50 / P95 / P99` | 飙升通常源于排队积压、超长 Prompt Prefill 阻塞或 Prefix Caching 失配 |
| **生成流畅度** | **ITL / TPOT**（词元间延迟） | 相邻输出词元间隔，看 `P95 / P99`（流式阅读体验底线约 `50~80 ms`） | 周期性尖刺常见于未开 Chunked Prefill 导致新请求 Prefill 抢占 Decode |
| **系统吞吐** | **Output Tokens/s** 与 **Goodput** | 总输出词元速率，以及**满足 TTFT & ITL 双 SLO 的有效请求吞吐** | 盲目调大并发能推高裸吞吐，但超过拐点后 Goodput 因延迟违约反而断崖下跌 |
| **KV 显存池** | **KV Cache Usage %** | 物理 KV 块已占比例（如 vLLM `kv_cache_usage_perc`） | 持续高于 `85%~90%` 说明接近并发拐点，需调低 `max_model_len`、开 FP8 KV 或扩容 |
| **调度抢占** | **Preemptions / Queue Depth** | 运行中因 KV 块耗尽被换出到 CPU（Swapping）或重算（Recomputation）的次数 | 一旦 `num_preemptions_total` 持续增长，说明并发过载，尾延迟会急剧恶化 |
| **缓存效率** | **Prefix Cache Hit Rate** | 前缀物理块命中率 | 命中率偏低时核查网关是否采用**前缀感知路由**（将相同会话/系统提示路由到同一副本），以及提示头部是否混入了动态字段 |

在容量压测与自动扩缩容中，切忌用单并发测出来的延迟直接外推多并发。生产压测（如使用 `vllm bench serve` 或真实流量回放）应按阶梯提升到达率（QPS），绘制 `TTFT / ITL` 随 `QPS` 变化的拐点曲线，把单实例的额定安全并发设在**抢占率为零、且 P95 TTFT 与 ITL 均留有 20%～30% 余量**的工作点；同时在负载均衡层引入**前缀感知路由与排队深度感知调度**，防止长对话被随机轮询打散到不同副本上白白丢失 KV 缓存。

## 习题

??? question "习题 1：KV Cache 显存计算与并发上限估算"

    某服务在单张 `80 GiB` 显存的 GPU 上使用 vLLM 部署一个 `14B` 参数模型：
    - 模型采用 `AWQ INT4` 权重量化，加载后权重与 CUDA 运行时框架静态开销共占用 `11.5 GiB`；
    - 架构参数为：层数 $L = 48$，GQA 键值头数 $n_{\text{kv}} = 8$，单头维度 $d_h = 128$；
    - 推理配置 `gpu_memory_utilization = 0.90`，KV Cache 采用 `BF16`（`2 Bytes/元素`）存储，单条请求的平均总上下文长度（输入 + 输出）为 `4096` 词元。

    请计算：
    1. 单个词元在该模型中占用多少 `KiB` 的 KV Cache？
    2. 在 `gpu_memory_utilization = 0.90` 约束下，留给 KV Cache 的物理池容量是多少 `GiB`，大约可支持多少条 `4096` 词元请求同时并发（不考虑前缀共享）？
    3. 若将 KV Cache 进一步量化为 `FP8`（`1 Byte/元素`），理论并发上限会发生什么变化？

    ??? note "参考解答"

        1. **单词元 KV Cache 占用**：

            $$
            M_{\text{token}} = 2 \times L \times n_{\text{kv}} \times d_h \times b_{\text{kv}} = 2 \times 48 \times 8 \times 128 \times 2 = 196{,}608\text{ Bytes} = 192\text{ KiB}
            $$

        2. **KV 池可用容量与并发上限**：
           - vLLM 可支配总显存上限：$80 \times 0.90 = 72.0\text{ GiB}$。
           - 扣除模型权重与运行时静态开销后，可用 KV 池容量：$72.0 - 11.5 = 60.5\text{ GiB}$。
           - 单条 `4096` 词元请求的 KV 显存占用：

            $$
            M_{\text{req}} = 4096 \times 192\text{ KiB} = 786{,}432\text{ KiB} = 0.75\text{ GiB}
            $$

           - 理论并发请求上限：$\lfloor 60.5 / 0.75 \rfloor = 80$ 条。实际线上因请求长度波动及 PagedAttention 末尾块留白，安全并发水位通常控制在 `65 ~ 72` 条以内。

        3. **开启 FP8 KV Cache 后的变化**：
           $b_{\text{kv}}$ 从 `2` 降至 `1`，单词元 KV 占用减半为 `96 KiB`，单条 `4096` 词元请求仅占 `0.375 GiB`，同等显存池下理论并发上限直接翻倍至 $\lfloor 60.5 / 0.375 \rfloor = 161$ 条，同时 Decode 阶段从 HBM 读取 KV Cache 的带宽压力也同步减半。

??? question "习题 2：推理异常现象归因与优化选型"

    判断以下三个线上推理排障场景的根因，并给出最直接的改进措施：

    1. 某线上问答服务开启了 vLLM Prefix Caching，所有请求都带有 3000 词元的相同业务知识手册，但监控显示前缀缓存命中率始终接近 `0%`。检查拼接逻辑发现，系统提示词第一行写入了 `"当前时间: 2026-12-16 14:23:05"`。
    2. 某 8B 模型在线服务在短文本问答时 ITL 稳定在 `18 ms`，但每当有用户上传 12K 词元长文档提问时，同卡正在输出的所有其他用户的流式输出都会明显卡顿 `400 ms` 以上。
    3. 某低并发本地代码补全工具尝试给 32B 目标模型配了一个 14B 的草稿模型做投机解码（$K=4$），结果发现平均生成速度不升反降。

    ??? note "参考解答"

        1. **Prefix Caching 命中率为 0% 的根因与修复**：
           Prefix Caching 按词元块前缀哈希逐块顺序匹配。把精确到秒的动态时间戳放在整个提示的第 1 个块中，会导致每个请求从第 0 块起哈希完全不同，后续 3000 词元完全相同的知识手册也因因果注意力依赖前置词元而无法复用。修复方法是将静态业务手册和固定指令置于提示最前面，将时间戳、用户 ID 等动态信息移至系统提示末尾或用户消息中。

        2. **长文档导致同卡其他请求卡顿的根因与修复**：
           这是典型的 **Prefill 阻塞 Decode** 现象。未开启分块预填充时，12K 词元的整段 Prefill 在单次前向中占满 GPU 数百毫秒，同批所有正在解码的请求必须原地等待该次前向结束才能输出下一个词元。修复方法是开启 **Chunked Prefill**（如 vLLM 中设置 `--enable-chunked-prefill` 并合理限制单步总词元预算 `max_num_batched_tokens`）；若集群规模大且长短文混部严重，进一步采用 Prefill-Decode 分离部署。

        3. **32B 目标配 14B 草稿反而变慢的根因与修复**：
           投机解码加速比取决于草稿相对耗时 $c = T_{\text{draft}} / T_{\text{target}}$ 与接受率 $\beta$。14B 草稿的访存与耗时接近目标模型的一半（$c \approx 0.44$），草拟 $K=4$ 步的开销 $K \cdot c \approx 1.76$ 已经超过目标模型自己跑一步的耗时，即便接受率高达 `0.90`，加速比 $\frac{1 - 0.9^5}{(1 - 0.9)(1.76 + 1)} \approx 1.48$ 叠加框架调度与回退开销后极易退化甚至倒挂。修复方法是将草稿模型缩小到目标参数量的 `1/10 ~ 1/20`（例如 32B 搭配同系列 0.5B～1.5B 草稿模型，使 $c \approx 0.03 \sim 0.05$），或改用 EAGLE 预测头 / N-gram Prompt Lookup。

??? question "习题 3：动手验证投机解码的无损修正拒绝采样"

    设单步词表包含 4 个词元，目标模型概率分布为 $p = [0.50, 0.30, 0.15, 0.05]$，草稿模型概率分布为 $q = [0.35, 0.35, 0.20, 0.10]$。请用纯 Python 3.14 编写函数 `simulate_speculative_step(target_probs, draft_probs, trials=50000, seed=42)`，执行投机解码的单步修正拒绝采样：
    - 从 $q$ 采样候选词元 $x$，以概率 $\min(1, p(x)/q(x))$ 接受；
    - 若拒绝，则从残差分布 $p_{\text{res}}(x) \propto \max(0, p(x) - q(x))$ 重新采样输出。

    统计 50,000 次采样后的经验接受率与经验输出分布，验证其是否收敛于理论接受率 $\sum_x \min(p(x), q(x))$ 和精确目标分布 $p$。

    ??? note "参考解答"

        ```python
        import random


        def simulate_speculative_step(
            target_probs: list[float], draft_probs: list[float],
            trials: int = 50000, seed: int = 42,
        ) -> None:
            rng = random.Random(seed)
            counts, accepted = [0] * len(target_probs), 0
            residual = [max(0.0, p - q) for p, q in zip(target_probs, draft_probs)]
            res_dist = [r / sum(residual) for r in residual]

            def sample_cat(probs: list[float]) -> int:
                u, acc = rng.random(), 0.0
                for idx, p in enumerate(probs):
                    acc += p
                    if u <= acc:
                        return idx
                return len(probs) - 1

            for _ in range(trials):
                x = sample_cat(draft_probs)
                if rng.random() < min(1.0, target_probs[x] / draft_probs[x]):
                    accepted += 1
                    counts[x] += 1
                else:
                    counts[sample_cat(res_dist)] += 1

            empirical = [c / trials for c in counts]
            theory_accept = sum(min(p, q) for p, q in zip(target_probs, draft_probs))
            print(f"理论接受率={theory_accept:.4f} | 实测接受率={accepted / trials:.4f}")
            print("目标分布 p:", [round(x, 4) for x in target_probs])
            print("实测分布  :", [round(x, 4) for x in empirical])
            print(f"最大概率偏差: {max(abs(a - b) for a, b in zip(target_probs, empirical)):.4f}")


        simulate_speculative_step([0.50, 0.30, 0.15, 0.05], [0.35, 0.35, 0.20, 0.10])
        ```

        输出：

        ```text
        理论接受率=0.8500 | 实测接受率=0.8501
        目标分布 p: [0.5, 0.3, 0.15, 0.05]
        实测分布  : [0.5025, 0.2975, 0.1489, 0.0511]
        最大概率偏差: 0.0025
        ```

        草稿模型在词元 0 上低估了概率（`0.35 < 0.50`），因此所有草拟出的词元 0 均被 100% 接受；在词元 1、2、3 上高估了概率，超出的部分被按比例拒绝并通过残差分布（本例中全部质量落在词元 0 上）精确补回，最终合成输出分布与目标分布 $p$ 高度重合。

## 参考资料

- [ApXML：本地大型语言模型入门](https://apxml.com/zh/courses/getting-started-local-llms)
- [ApXML：量化大型语言模型的高效部署与推理](https://apxml.com/zh/courses/quantized-llm-deployment)
- [ApXML：如何构建大语言模型](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [Kwon et al. (2023), *Efficient Memory Management for Large Language Model Serving with PagedAttention* (vLLM), SOSP](https://arxiv.org/abs/2309.06180)
- [Dao et al. (2022), *FlashAttention: Fast and Memory-Efficient Exact Attention with IO-Awareness*, NeurIPS](https://arxiv.org/abs/2205.14135)
- [Leviathan et al. (2023), *Fast Inference from Transformers via Speculative Decoding*, ICML](https://arxiv.org/abs/2211.17192)
