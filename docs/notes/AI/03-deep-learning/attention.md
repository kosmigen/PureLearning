# 注意力机制与现代 Transformer 架构

本文梳理自注意力机制与现代 Transformer 架构的核心原理与工程演进：从缩放点积注意力与掩码机制出发，涵盖多头注意力及其 KV Cache 压缩变体（MQA / GQA）、正弦位置编码与旋转位置编码（RoPE）、Pre-LN / RMSNorm / SwiGLU 等现代解码器块设计、三大架构范式取舍，以及稀疏专家混合模型（MoE）的路由与负载均衡机制。文中纯标准库示例均在 Python 3.14 下实测通过，现代模块参考基于 `PyTorch>=2.2`。

## 从循环到注意力：为什么需要全局直接交互

在 [序列建模](sequences.md) 中，循环神经网络（RNN / LSTM / GRU）按时间步依次更新隐藏状态，这种串行递归带来了两个结构性瓶颈：

- **训练无法沿时间维并行**：第 $t$ 步必须等待第 $t-1$ 步的隐藏状态计算完成，GPU 的大规模矩阵并行能力难以施展。
- **远距离依赖路径过长**：相距 $n$ 个词元的两个位置之间需要经过 `O(n)` 次状态转移与矩阵连乘，梯度容易衰减或发散，信息也容易被中间步覆写。

注意力机制改变了序列信息的传递方式：不再把历史压缩进单个固定长度的隐藏状态，而是允许序列中任意两个位置直接计算相关性并加权汇聚特征。任意两点之间的交互路径长度降为 `O(1)`，且整条序列的矩阵运算可以一次性并行完成；代价是全注意力的计算量与显存占用会随序列长度呈 `O(n^2)` 增长。

## 缩放点积注意力与掩码机制

### 查询、键、值投影与方差缩放

给定输入序列矩阵 $X \in \mathbb{R}^{n \times d_{\text{model}}}$（$n$ 为序列长度，$d_{\text{model}}$ 为模型隐藏维度），通过三组可学习投影矩阵 $W_Q \in \mathbb{R}^{d_{\text{model}} \times d_k}$、$W_K \in \mathbb{R}^{d_{\text{model}} \times d_k}$、$W_V \in \mathbb{R}^{d_{\text{model}} \times d_v}$ 得到查询（Query）、键（Key）和值（Value）：

$$
Q = X W_Q, \qquad K = X W_K, \qquad V = X W_V
$$

当 $Q, K, V$ 来自同一输入序列时称为**自注意力（Self-Attention）**；当 $Q$ 来自解码器而 $K, V$ 来自编码器输出时称为**交叉注意力（Cross-Attention）**。缩放点积注意力（Scaled Dot-Product Attention）定义为：

$$
\operatorname{Attention}(Q, K, V) = \operatorname{softmax}\!\left(\frac{Q K^\top}{\sqrt{d_k}} + M\right) V
$$

其中 $\operatorname{softmax}$ 按行施加（每一行对应一个查询位置对所有键位置的概率分布），$M \in \mathbb{R}^{n \times n}$ 是加性掩码矩阵。

除以 $\sqrt{d_k}$ 是为了保持点积的数值尺度稳定。假设查询向量 $\mathbf{q}$ 和键向量 $\mathbf{k}$ 的各分量独立且均值为 `0`、方差为 `1`，则两者点积的方差随维度线性增长：

$$
\operatorname{Var}(\mathbf{q} \cdot \mathbf{k}) = \sum_{i=1}^{d_k} \operatorname{Var}(q_i k_i) = \sum_{i=1}^{d_k} 1 = d_k
$$

当 $d_k$ 较大（如 `64` 或 `128`）时，未缩放的点积数值幅值很大，送入 Softmax 后会产生极度尖锐的分布（接近 one-hot），使绝大部分位置的梯度趋近于零，训练难以收敛。除以 $\sqrt{d_k}$ 后，点积方差恢复为 `1`，Softmax 保持平滑可微。

### 因果掩码与填充掩码

掩码矩阵 $M$ 在允许关注的位置取 `0`，在禁止关注的位置取 $-\infty$（工程实现中常用 `-inf` 或浮点极小值）。经过 Softmax 后，$\exp(-\infty) = 0$，被遮挡位置不参与加权，其余可见位置的权重会自动重新归一化使其总和保持为 `1`。

掩码必须施加在 Softmax 之前：如果先对全部位置做 Softmax 再把未来位置的权重强行置零，可见位置的权重之和将小于 `1`，破坏输出尺度。常见掩码分为两类：

- **因果掩码（Causal Mask）**：用于自回归语言模型解码器，令 $M_{ij} = -\infty \ (j > i)$，构成严格下三角可见区域，确保位置 $i$ 只能看到自身及之前的历史词元，防止预测时泄露未来信息。
- **填充掩码（Padding Mask）**：批量处理不等长序列时，将补齐的 `<PAD>` 键位置对应的整列设为 $-\infty$，避免无意义的填充词元混入语义汇聚。

### 纯标准库实测：方差缩放与因果掩码

下面用 Python 3.14 标准库验证两件事：第一，在 $d_k = 64$ 时对比缩放前后的 Softmax 权重饱和程度；第二，在 4 词元序列上对比双向注意力与因果掩码注意力的权重矩阵及输出变化。

```python
import math
import random


def softmax(logits: list[float]) -> list[float]:
    peak = max(logits)
    exps = [0.0 if math.isinf(x) and x < 0 else math.exp(x - peak) for x in logits]
    total = sum(exps)
    return [e / total for e in exps]


def dot(u: list[float], v: list[float]) -> float:
    return sum(a * b for a, b in zip(u, v))


# 1. 验证 d_k = 64 时缩放对 Softmax 饱和的缓解作用
rng = random.Random(42)
d_k = 64
q_hi = [rng.gauss(0.0, 1.0) for _ in range(d_k)]
keys_hi = [[rng.gauss(0.0, 1.0) for _ in range(d_k)] for _ in range(6)]
raw_scores = [dot(q_hi, k) for k in keys_hi]
scaled_scores = [s / math.sqrt(d_k) for s in raw_scores]
print("d_k=64 未缩放 Softmax 权重:", [round(w, 4) for w in softmax(raw_scores)])
print("d_k=64 缩放后 Softmax 权重:", [round(w, 4) for w in softmax(scaled_scores)])


# 2. 对比双向注意力与因果掩码注意力
def sdpa(
    Q: list[list[float]],
    K: list[list[float]],
    V: list[list[float]],
    causal: bool = False,
) -> tuple[list[list[float]], list[list[float]]]:
    n = len(Q)
    scale = math.sqrt(len(Q[0]))
    weights_mat: list[list[float]] = []
    outputs: list[list[float]] = []
    for i in range(n):
        scores = [
            -math.inf if (causal and j > i) else dot(Q[i], K[j]) / scale
            for j in range(len(K))
        ]
        w = softmax(scores)
        weights_mat.append(w)
        out = [sum(w[j] * V[j][c] for j in range(len(V))) for c in range(len(V[0]))]
        outputs.append(out)
    return weights_mat, outputs


Q = [[1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [1.0, 2.0]]
K = [[1.0, 0.0], [1.0, 1.0], [0.0, 2.0], [2.0, 1.0]]
V = [[1.0, 0.0], [0.0, 1.0], [2.0, 2.0], [3.0, 0.0]]

w_bi, out_bi = sdpa(Q, K, V, causal=False)
w_ca, out_ca = sdpa(Q, K, V, causal=True)
print("双向注意力权重矩阵:")
for row in w_bi:
    print(" ", [round(x, 3) for x in row])
print("因果掩码注意力权重矩阵:")
for row in w_ca:
    print(" ", [round(x, 3) for x in row])
print(
    "第 2 个位置输出对比 (双向 vs 因果):",
    [round(x, 3) for x in out_bi[1]],
    "vs",
    [round(x, 3) for x in out_ca[1]],
)
```

输出：

```text
d_k=64 未缩放 Softmax 权重: [0.0008, 0.0, 0.0559, 0.0002, 0.0119, 0.9312]
d_k=64 缩放后 Softmax 权重: [0.1259, 0.0724, 0.2145, 0.1056, 0.1767, 0.3049]
双向注意力权重矩阵:
  [0.221, 0.221, 0.109, 0.449]
  [0.109, 0.221, 0.221, 0.449]
  [0.109, 0.221, 0.449, 0.221]
  [0.046, 0.189, 0.383, 0.383]
因果掩码注意力权重矩阵:
  [1.0, 0.0, 0.0, 0.0]
  [0.33, 0.67, 0.0, 0.0]
  [0.14, 0.284, 0.576, 0.0]
  [0.046, 0.189, 0.383, 0.383]
第 2 个位置输出对比 (双向 vs 因果): [1.897, 0.664] vs [0.33, 0.67]
```

`d_k = 64` 未缩放时，单个位置独占了 `93.12%` 的概率质量，其余位置几乎没有梯度；缩放后分布回到合理区间。因果掩码矩阵严格呈下三角，最后一个位置可见全部前文，其权重行与双向模式完全一致。

### 计算复杂度与 FlashAttention 访存优化

标准注意力的矩阵乘法 `Q K^T` 与 `P V` 耗时为 `O(n^2 d)`，在长序列下更早触顶的往往是 GPU 显存容量与 HBM 读写带宽——显式存储并反复读写 `(batch, num_heads, n, n)` 的注意力分数和权重矩阵需要 `O(n^2)` 显存。

**FlashAttention** 不改变数学上的精确注意力结果，而是将 `Q, K, V` 按块（Tiling）载入片上高速缓存 SRAM，在片上借助**在线 Softmax（Online Softmax）**逐块维护局部最大值与归一化分母，直接累加输出块而不将完整的 `n x n` 矩阵写回 HBM。这使得额外显存降至 `O(n)`，反向传播时按块重算注意力权重，在长上下文场景中同时大幅降低显存占用和墙钟时间。在 PyTorch 2.x 中，调用 `torch.nn.functional.scaled_dot_product_attention` 会根据硬件与掩码条件自动调度 FlashAttention 或 Memory-Efficient Attention 内核。

## 多头注意力与 KV Cache 压缩：MHA、MQA 与 GQA

### 多头自注意力（MHA）

单头注意力在每个位置只算出一组权重分布，难以同时关注句法依存、指代消解、局部搭配等不同维度的关联。**多头注意力（Multi-Head Attention, MHA）**将总维度 $d_{\text{model}}$ 切分为 $H$ 个并行头（通常 $d_h = d_{\text{model}} / H$），每个头拥有独立的投影矩阵 $W_Q^{(h)}, W_K^{(h)}, W_V^{(h)} \in \mathbb{R}^{d_{\text{model}} \times d_h}$，独立计算缩放点积注意力后沿特征维拼接，再由输出投影矩阵 $W_O \in \mathbb{R}^{d_{\text{model}} \times d_{\text{model}}}$ 融合各子空间表示：

$$
\begin{aligned}
\operatorname{head}_h &= \operatorname{Attention}\!\left(X W_Q^{(h)},\; X W_K^{(h)},\; X W_V^{(h)}\right) \\
\operatorname{MHA}(X) &= \operatorname{Concat}(\operatorname{head}_1, \dots, \operatorname{head}_H)\, W_O
\end{aligned}
$$

实际实现中会将全部 $H$ 个头的权重合并为一次矩阵乘法，再把输出重塑为 `(batch, seq_len, H, d_h)` 并转置为 `(batch, H, seq_len, d_h)` 执行批量矩阵乘。与单头全维度注意力相比，多头注意力的总参数量与计算量基本不变（均为 $4 d_{\text{model}}^2$ 参数），却让不同注意力头自然分化出各自的子空间职责。

### 自回归解码中的 KV Cache 与 MQA / GQA

在自回归生成阶段，每生成一个新词元都需要让新查询向量与之前所有历史词元的键、值做注意力（生成与采样流程见 [词元与文本生成](../04-llm-and-alignment/tokens.md)）。为了避免重复计算历史词元的 $K$ 和 $V$，推理引擎会将每一层已生成的 $K, V$ 缓存到显存中，称为 **KV Cache**。对于 $L$ 层解码器、批量大小 $B$、序列长度 $S$、键值头数 $H_{\text{kv}}$、单头维度 $d_h$、每元素字节数 $b$（BF16 / FP16 为 `2` 字节），总 KV Cache 显存占用为：

$$
\text{Mem}_{\text{KV}} = 2 \times L \times B \times S \times H_{\text{kv}} \times d_h \times b
$$

随着上下文长度扩展到 `32K` 甚至 `128K`，传统 MHA（$H_{\text{kv}} = H_q$）的 KV Cache 会迅速耗尽显存，且每生成一个词元都要从 HBM 读取全部历史 KV，使解码阶段严重受限于显存带宽。为此，现代大模型引入了两类共享键值头的架构变体：

- **多查询注意力（MQA, Multi-Query Attention）**：所有 $H_q$ 个查询头共享同一组键头与值头（$H_{\text{kv}} = 1$），KV Cache 降至 MHA 的 $1/H_q$，但容量压缩过激时可能带来轻度质量下降或训练不稳定。
- **分组查询注意力（GQA, Grouped-Query Attention）**：折中方案，将 $H_q$ 个查询头均分为 $H_{\text{kv}}$ 组（$1 < H_{\text{kv}} < H_q$），组内多个查询头共享一对 $K, V$ 投影。例如 LLaMA 3 8B 与 Qwen2.5 系列均采用 GQA，在接近 MHA 精度的同时将 KV Cache 与读取带宽缩减数倍。

| 注意力变体 | 查询头数 $H_q$ | 键值头数 $H_{\text{kv}}$ | KV Cache 压缩比 | 8B 模型示例（`L=32, H_q=32, d_h=128, S=8192, B=1, BF16`） | 工程取舍 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **MHA** | $H$ | $H$ | `1x` | `4.00 GiB` | 表达能力上限最高；长上下文和高并发推理下 KV 带宽与显存压力大 |
| **GQA** | $H$ | $G$（如 `H/4` 或 `H/8`） | `H / G` 倍 | `1.00 GiB`（`G=8`） | 现代开源 LLM 默认配置；质量几乎持平 MHA，吞吐显著提升 |
| **MQA** | $H$ | `1` | `H` 倍 | `0.125 GiB` | 极致省显存与极高解码吞吐；训练初期偶有不稳定，表达瓶颈略明显 |

## 位置编码演进：从正弦编码到旋转位置编码（RoPE）

自注意力只依赖向量点积与加权和，对输入序列的排列顺序完全不敏感：若将输入矩阵 $X$ 的行任意打乱，注意力输出只是相应行按相同方式打乱（**置换等变性**）。要让模型区分“猫追狗”和“狗追猫”，必须显式注入位置信息。

### 绝对位置编码：正弦函数与可学习嵌入

原始 Transformer（Vaswani et al., 2017）采用无参数的**正弦绝对位置编码**，直接加到输入词元嵌入上：

$$
\text{PE}(m, 2i) = \sin\!\left(\frac{m}{10000^{2i / d}}\right), \qquad \text{PE}(m, 2i+1) = \cos\!\left(\frac{m}{10000^{2i / d}}\right)
$$

其中 $m$ 为词元绝对位置，$i$ 为维度对索引。不同维度对应从高频到低频的波长，类似于连续的二进制时钟；利用三角恒等式，$\text{PE}(m + \Delta)$ 可表示为 $\text{PE}(m)$ 的线性变换，便于模型捕捉固定位移。另一种做法是**可学习绝对位置嵌入**（如早期 BERT、GPT-2），为每个位置分配独立可训练向量，缺点是一旦推理长度超过训练预设上限，超出部分没有对应权重，几乎无法外推。

绝对位置编码的共同短板在于：词义嵌入与位置向量在输入层直接相加后，经过多层非线性变换，相对距离信息会被逐渐稀释；且位置信号并未以严格相对距离的形式出现在注意力点积中。

### 旋转位置编码（RoPE）的数学原理

**旋转位置编码（Rotary Position Embedding, RoPE）**（Su et al., 2021）不向输入嵌入加位置向量，而是在每一层计算注意力分数**之前**，对查询 $\mathbf{q}_m$ 和键 $\mathbf{k}_n$ 施加依赖于各自绝对位置的二维分块旋转。

将单头维度 $d$（偶数）拆分为 $d/2$ 个二维子平面，为第 $i \in \{0, \dots, d/2 - 1\}$ 个子平面定义角频率：

$$
\theta_i = \text{base}^{-2i / d}
$$

其中频率基数 $\text{base}$ 经典取值为 `10000`（现代长上下文模型常调大至 `500000` 或 `1000000`）。对位于位置 $m$ 的向量，第 $i$ 个二维子平面乘以二维旋转矩阵：

$$
R_{m,i} = \begin{pmatrix}
\cos(m\theta_i) & -\sin(m\theta_i) \\
\sin(m\theta_i) & \cos(m\theta_i)
\end{pmatrix}
$$

将所有 $d/2$ 个 $2 \times 2$ 块拼成块对角正交矩阵 $R_m \in \mathbb{R}^{d \times d}$，旋转后的查询与键分别为 $\mathbf{q}'_m = R_m \mathbf{q}_m$ 与 $\mathbf{k}'_n = R_n \mathbf{k}_n$。由于旋转矩阵是正交矩阵，满足 $R_m^\top = R_m^{-1} = R_{-m}$ 且 $R_{-m} R_n = R_{n-m}$，两者的内积自然化简为只依赖相对位移 $n - m$ 的形式：

$$
(\mathbf{q}'_m)^\top \mathbf{k}'_n = (R_m \mathbf{q}_m)^\top (R_n \mathbf{k}_n) = \mathbf{q}_m^\top R_m^\top R_n \mathbf{k}_n = \mathbf{q}_m^\top R_{n-m} \mathbf{k}_n
$$

若从复数视角理解，将第 $i$ 对分量视为复数 $q_{m,i} = q_{m, 2i} + \mathrm{j}\, q_{m, 2i+1}$，旋转等价于乘以单位复数 $e^{\mathrm{j} m \theta_i}$。内积对应复数共轭乘积的实部求和：

$$
\operatorname{Re}\!\left[\left(q_{m,i} e^{\mathrm{j} m \theta_i}\right)\overline{\left(k_{n,i} e^{\mathrm{j} n \theta_i}\right)}\right] = \operatorname{Re}\!\left[q_{m,i}\overline{k_{n,i}}\, e^{\mathrm{j}(m - n)\theta_i}\right]
$$

RoPE 兼具三项优势：第一，它是乘法式正交旋转，不改变向量 $L_2$ 范数；第二，以绝对位置的局部操作在点积中精确导出相对位置关系，无需修改 FlashAttention 核心算子；第三，随着相对距离 $|m - n|$ 增大，多频余弦叠加具有自然的长期衰减趋势。不过，原生 RoPE 直接外推到远超训练长度的上下文时，低频维度会落入未见过的旋转角度区间导致困惑度飙升，工程上通常通过增大 `base`（ABF）、NTK-aware 频率缩放或 YaRN 分段波长插值来扩展长上下文窗口。

### 主流位置编码方案对比

| 位置编码方式 | 注入位置 | 可学习位置参数 | 相对位置表达 | 长上下文外推性 | 典型代表模型 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **正弦绝对编码** | 输入嵌入层相加 | 无 | 间接（依赖三角线性关系） | 弱 | 原始 Transformer |
| **可学习绝对嵌入** | 输入嵌入层相加 | 有（`max_len * d`） | 弱 | 无法超出预设上限 | BERT、GPT-2 |
| **相对位置偏置（T5 / ALiBi）** | 直接加到注意力分数矩阵 | 有（T5）/ 无（ALiBi） | 显式距离偏置 | 较强（ALiBi 线性衰减） | T5、BLOOM、MPT |
| **旋转位置编码（RoPE）** | 每层注意力前旋转 $Q, K$ | 无 | 内积精确导出相对位移 | 中等，配合基数缩放/YaRN 可扩至百万级 | LLaMA、Qwen、Mistral、DeepSeek |

### 纯标准库实测：验证 RoPE 范数守恒与相对位置不变性

下面的 Python 3.14 代码按二维块实现 RoPE 旋转，并验证两组不同绝对位置、但相对位移相同（`n - m = 3` 与 `n - m = 4`）的查询键点积完全一致。

```python
import math


def dot(u: list[float], v: list[float]) -> float:
    return sum(a * b for a, b in zip(u, v))


def rope_rotate(vec: list[float], pos: int, base: float = 10000.0) -> list[float]:
    d = len(vec)
    out = [0.0] * d
    for i in range(0, d, 2):
        theta = base ** (-i / d)
        angle = pos * theta
        c, s = math.cos(angle), math.sin(angle)
        x0, x1 = vec[i], vec[i + 1]
        out[i] = x0 * c - x1 * s
        out[i + 1] = x0 * s + x1 * c
    return out


q_vec = [0.6, -0.4, 1.2, 0.3, -0.8, 0.5, 0.9, -0.2]
k_vec = [0.5, 0.7, -0.3, 1.1, 0.4, -0.6, 0.2, 0.8]

q_norm = math.sqrt(dot(q_vec, q_vec))
q_rot_norm = math.sqrt(dot(rope_rotate(q_vec, 42), rope_rotate(q_vec, 42)))
print(f"旋转前后 L2 范数: {q_norm:.6f} -> {q_rot_norm:.6f}")

for m, n in [(2, 5), (10, 13), (100, 103), (2, 6), (10, 14)]:
    qm = rope_rotate(q_vec, m)
    kn = rope_rotate(k_vec, n)
    print(f"位置 (m={m:>3}, n={n:>3}), 相对位移 n-m={n - m}: 内积 = {dot(qm, kn):+.6f}")
```

输出：

```text
旋转前后 L2 范数: 1.946792 -> 1.946792
位置 (m=  2, n=  5), 相对位移 n-m=3: 内积 = -1.163038
位置 (m= 10, n= 13), 相对位移 n-m=3: 内积 = -1.163038
位置 (m=100, n=103), 相对位移 n-m=3: 内积 = -1.163038
位置 (m=  2, n=  6), 相对位移 n-m=4: 内积 = -0.734308
位置 (m= 10, n= 14), 相对位移 n-m=4: 内积 = -0.734308
```

无论绝对位置处于序列开头 `(2, 5)` 还是后段 `(100, 103)`，只要相对位移 $n - m = 3$ 不变，旋转后的内积都严格锁定在 `-1.163038`，且向量长度零失真。

## 现代 Transformer 块与架构三大范式

一个标准 Transformer 块由**跨位置信息交互（注意力子层）**和**单位置非线性特征变换（前馈网络 FFN 子层）**交替构成，并配合残差连接与归一化稳定深层信号（反向传播中的梯度路径分析见 [反向传播](backprop.md)）。以 LLaMA / Qwen 等现代预归一化解码器块为例，单层前向数据流如下：

```mermaid
flowchart LR
    X["输入隐状态 X (B, S, d)"] --> N1["RMSNorm"]
    N1 --> ATTN["GQA 因果自注意力 (Q/K 施加 RoPE)"]
    X --> ADD1["残差相加 (+)"]
    ATTN --> ADD1
    ADD1 --> N2["RMSNorm"]
    N2 --> FFN["SwiGLU 前馈网络"]
    ADD1 --> ADD2["残差相加 (+)"]
    FFN --> ADD2
    ADD2 --> OUT["输出隐状态 Y (B, S, d)"]
```

### Pre-LN vs Post-LN 与 RMSNorm

原始 2017 年 Transformer 采用 **Post-LN**，将归一化放在残差相加之后：

$$
X_{\text{out}} = \operatorname{Norm}\!\bigl(X + \operatorname{Sublayer}(X)\bigr)
$$

Post-LN 的残差主干每层都要穿过一次归一化雅可比矩阵，在层数很深时，靠近输出的梯度范数容易放大，训练极度依赖精心调校的学习率预热（Warmup），否则初期极易发散。现代大模型普遍采用 **Pre-LN**，将归一化移至子层输入端：

$$
X_{\text{out}} = X + \operatorname{Sublayer}\!\bigl(\operatorname{Norm}(X)\bigr)
$$

Pre-LN 在残差支路上保留了一条从输入直通顶层的恒等映射通路（`∂X_L / ∂X_0` 包含单位矩阵项），大幅降低了深层网络对学习率热身的敏感度；最后一层输出送入词表投影（LM Head）前再额外补一次归一化即可。代价是在同等深度下，Pre-LN 顶层激活方差可能逐渐膨胀，工程上常对每个残差分支的末层投影（$W_O$ 与 $W_{\text{down}}$）按 $1/\sqrt{2L}$ 缩小初始化标准差以抑制方差漂移。

在归一化算子本身，现代架构多用 **RMSNorm** 取代传统 **LayerNorm**：

$$
\operatorname{LayerNorm}(\mathbf{x}) = \frac{\mathbf{x} - \mu}{\sqrt{\sigma^2 + \varepsilon}} \odot \mathbf{\gamma} + \mathbf{\beta}, \qquad
\operatorname{RMSNorm}(\mathbf{x}) = \frac{\mathbf{x}}{\sqrt{\frac{1}{d}\sum_{i=1}^{d} x_i^2 + \varepsilon}} \odot \mathbf{\gamma}
$$

RMSNorm 省去了均值减法与可学习偏置 $\mathbf{\beta}$，仅按均方根重新缩放向量长度。实验表明，归一化带来的训练收益主要来自缩放不变性而非均值平移；省去一趟均值归约能减少内存访问与同步开销，同时维持与 LayerNorm 相当的收敛质量。

### 前馈子层演进：从标准 FFN 到 SwiGLU

注意力负责在词元之间路由信息，而大量事实知识与特征组合存储在逐位置前馈网络中。原始 Transformer 使用两层线性层夹 ReLU/GELU（`d -> 4d -> d`）；现代大模型普遍采用 **SwiGLU**（详见 [神经网络与前向传播](networks.md) 中的导数与门控公式），由门控分支与上投影分支逐元素相乘后再下投影，隐藏维度设为 $d_{\text{ff}} \approx \frac{8}{3} d_{\text{model}}$（对齐至 `64` 或 `128` 的倍数），在同等参数量下持续优于普通 GELU FFN。

### 三大架构范式对比

依据注意力掩码与是否包含交叉注意力，Transformer 演化出三类基础架构范式：

| 架构范式 | 注意力掩码模式 | 是否含交叉注意力 | 预训练目标 | 典型模型 | 擅长任务与局限 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **Encoder-only** | 全局双向可见（仅加 Padding Mask） | 否 | 掩码语言建模（MLM） | BERT、RoBERTa、DeBERTa | 语义检索向量化、文本分类、序列标注；不擅长开放式长文本生成 |
| **Decoder-only** | 严格因果下三角掩码 | 否 | 下一个词元预测（CLM） | GPT、LLaMA、Qwen、DeepSeek | 通用对话、代码与推理生成、上下文学习；规模化法则最清晰，是目前主力范式 |
| **Encoder-Decoder** | 编码器双向 + 解码器因果 | 是 | 跨度掩码重建（Span Corruption） / Seq2Seq | 原始 Transformer、T5、BART、Whisper | 机器翻译、语音转写、固定输入到输出的摘要；双栈结构维护与推理调度更复杂 |

### 现代 PyTorch 2.x 模块参考（RMSNorm + RoPE + GQA + SwiGLU）

下面给出符合现代开源 LLM 结构习惯的单层 Decoder Block 实现（需安装 `torch>=2.2`，利用原生 `F.scaled_dot_product_attention` 支持 GQA 广播与硬件加速内核）。

```python
# 需要依赖：PyTorch >= 2.2
import torch
import torch.nn as nn
import torch.nn.functional as F


class RMSNorm(nn.Module):
    def __init__(self, dim: int, eps: float = 1e-6) -> None:
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        rms = torch.rsqrt(x.pow(2).mean(dim=-1, keepdim=True) + self.eps)
        return x * rms * self.weight


def precompute_rope_cache(
    max_seq_len: int, head_dim: int, base: float = 10000.0
) -> tuple[torch.Tensor, torch.Tensor]:
    inv_freq = 1.0 / (base ** (torch.arange(0, head_dim, 2).float() / head_dim))
    positions = torch.arange(max_seq_len).float()
    angles = torch.outer(positions, inv_freq)  # (max_seq_len, head_dim // 2)
    return angles.cos(), angles.sin()


def apply_rope(
    x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor
) -> torch.Tensor:
    # x: (batch, n_heads, seq_len, head_dim)
    seq_len = x.shape[2]
    cos_t = cos[:seq_len].unsqueeze(0).unsqueeze(0)  # (1, 1, seq_len, head_dim // 2)
    sin_t = sin[:seq_len].unsqueeze(0).unsqueeze(0)
    x_even, x_odd = x[..., 0::2], x[..., 1::2]
    out_even = x_even * cos_t - x_odd * sin_t
    out_odd = x_even * sin_t + x_odd * cos_t
    return torch.stack((out_even, out_odd), dim=-1).flatten(start_dim=-2)


class GQAAttention(nn.Module):
    def __init__(self, d_model: int, n_heads: int, n_kv_heads: int) -> None:
        super().__init__()
        self.n_heads = n_heads
        self.n_kv_heads = n_kv_heads
        self.head_dim = d_model // n_heads
        self.n_rep = n_heads // n_kv_heads

        self.wq = nn.Linear(d_model, n_heads * self.head_dim, bias=False)
        self.wk = nn.Linear(d_model, n_kv_heads * self.head_dim, bias=False)
        self.wv = nn.Linear(d_model, n_kv_heads * self.head_dim, bias=False)
        self.wo = nn.Linear(d_model, d_model, bias=False)

    def forward(
        self, x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor
    ) -> torch.Tensor:
        bsz, seq_len, _ = x.shape
        q = self.wq(x).view(bsz, seq_len, self.n_heads, self.head_dim).transpose(1, 2)
        k = self.wk(x).view(bsz, seq_len, self.n_kv_heads, self.head_dim).transpose(1, 2)
        v = self.wv(x).view(bsz, seq_len, self.n_kv_heads, self.head_dim).transpose(1, 2)

        q = apply_rope(q, cos, sin)
        k = apply_rope(k, cos, sin)

        if self.n_rep > 1:
            k = k.repeat_interleave(self.n_rep, dim=1)
            v = v.repeat_interleave(self.n_rep, dim=1)

        out = F.scaled_dot_product_attention(q, k, v, is_causal=True)
        out = out.transpose(1, 2).contiguous().view(bsz, seq_len, -1)
        return self.wo(out)


class SwiGLUFFN(nn.Module):
    def __init__(self, d_model: int, hidden_dim: int) -> None:
        super().__init__()
        self.w_gate = nn.Linear(d_model, hidden_dim, bias=False)
        self.w_up = nn.Linear(d_model, hidden_dim, bias=False)
        self.w_down = nn.Linear(hidden_dim, d_model, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.w_down(F.silu(self.w_gate(x)) * self.w_up(x))


class ModernDecoderBlock(nn.Module):
    def __init__(
        self, d_model: int, n_heads: int, n_kv_heads: int, ffn_dim: int
    ) -> None:
        super().__init__()
        self.norm1 = RMSNorm(d_model)
        self.attn = GQAAttention(d_model, n_heads, n_kv_heads)
        self.norm2 = RMSNorm(d_model)
        self.ffn = SwiGLUFFN(d_model, ffn_dim)

    def forward(
        self, x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor
    ) -> torch.Tensor:
        x = x + self.attn(self.norm1(x), cos, sin)
        x = x + self.ffn(self.norm2(x))
        return x
```

## 稀疏专家混合模型（MoE）：路由机制与负载均衡

在稠密（Dense）Transformer 中，每增加一倍参数量，处理单个词元的前向与反向计算量（FLOPs）几乎同步翻倍。**稀疏专家混合模型（Sparse Mixture-of-Experts, MoE）**基于**条件计算（Conditional Computation）**思想，将 Transformer 块中的单个大型 FFN 替换为 $N$ 个结构相同、参数独立的专家前馈网络 $E_1, \dots, E_N$，配合一个轻量级**门控网络（Router / Gating Network）**，为每个词元动态挑选得分最高的 $k$ 个专家（通常 $k \in \{1, 2\}$，现代细粒度 MoE 如 DeepSeekMoE 常设总专家数更大、配合共享专家与 `k=6~8`）。这样一来，模型总参数量可以扩展到数百亿甚至万亿级，而单词元的激活计算量仍维持在较小水平。

### 门控路由的数学表述

给定某个词元的隐藏表示 $\mathbf{x} \in \mathbb{R}^{d}$，门控网络用线性权重矩阵 $W_g \in \mathbb{R}^{d \times N}$ 生成路由 logits 并通过 Softmax 转为分配概率：

$$
\mathbf{h}(\mathbf{x}) = \mathbf{x} W_g, \qquad G(\mathbf{x}) = \operatorname{softmax}(\mathbf{h}(\mathbf{x})) \in \mathbb{R}^{N}
$$

采用 **Top-$k$ 路由** 时，仅保留概率最大的 $k$ 个专家索引集合 $\mathcal{I} = \operatorname{TopKIndices}(G(\mathbf{x}), k)$。被选中的门控权重通常在集合 $\mathcal{I}$ 内重新归一化（$g_i = G(\mathbf{x})_i / \sum_{j \in \mathcal{I}} G(\mathbf{x})_j$），MoE 层最终输出为选定专家输出的加权和：

$$
\mathbf{y} = \sum_{i \in \mathcal{I}} g_i E_i(\mathbf{x})
$$

未入选的 $N - k$ 个专家完全不参与该词元的前向与反向计算。

```mermaid
flowchart LR
    X["词元隐状态 x"] --> GATE["门控线性层 + Softmax"]
    GATE --> TOPK["Top-k 路由选择 (例如 k=2)"]
    X --> E1["专家 E1 (激活)"]
    X -.-> E2["专家 E2 (跳过)"]
    X --> EN["专家 EN (激活)"]
    TOPK -->|"权重 g1"| E1
    TOPK -->|"权重 gN"| EN
    E1 --> SUM["加权聚合: g1*E1(x) + gN*EN(x)"]
    EN --> SUM
    SUM --> Y["MoE 层输出 y"]
```

### 路由坍缩、负载均衡辅助损失与容量因子

如果不加约束地训练门控网络，MoE 会迅速陷入**专家坍缩（Expert Collapse）**：初始化阶段略微占优的少数专家接收到更多样本，参数更新更快、损失降得更低，门控网络进而把几乎所有词元都派发给它们，形成“赢家通吃”的正反馈。其余专家长期得不到梯度而荒废，模型退化为参数量小得多的稠密网络。

为了强制各专家在每个批次上均衡分担计算负载，Switch Transformer（Fedus et al., 2021）在主语言建模损失之外引入了可微分的**负载均衡辅助损失（Load Balancing Auxiliary Loss）**。设一个批次共包含 $T$ 个词元，共有 $N$ 个专家：

- $f_i$ 表示实际被路由至专家 $i$ 的词元占比（不可微的计数比例）；
- $P_i = \frac{1}{T} \sum_{t=1}^{T} G(\mathbf{x}_t)_i$ 表示门控网络分配给专家 $i$ 的平均概率质量（可微）。

辅助损失定义为两者的点积乘以专家总数 $N$：

$$
L_{\text{aux}} = N \sum_{i=1}^{N} f_i \cdot P_i
$$

总训练目标为 $L_{\text{total}} = L_{\text{LM}} + \alpha L_{\text{aux}}$（系数 $\alpha$ 常取 `0.01` 量级，防止均衡约束压倒主任务学习）。由柯西-施瓦茨不等式可知，当且仅当负载完全均匀（$f_i = P_i = 1/N$）时，$L_{\text{aux}}$ 取得全局最小值 `1.0`；若全部词元坍缩至单一专家（$f_1 = 1, P_1 \to 1$），$L_{\text{aux}}$ 会飙升至接近 $N$。梯度通过 $P_i$ 反向传播到 $W_g$，压低过热专家的路由概率、抬高冷门专家的选中概率。

> 除辅助损失外，近年如 DeepSeek-V3 等架构还采用无辅助损失的动态偏置调整（Auxiliary-Loss-Free Load Balancing）：在 Top-$k$ 选择时为每个专家叠加可动态微调的偏置项来平衡负载，而不修改用于加权输出和梯度的原始门控分数，从而避免辅助损失与主交叉熵目标相互掣肘。

硬件静态编译（如 TPU 或固定张量形状的 GPU 内核）还要求为每个专家预设**专家容量（Expert Capacity）**：

$$
\text{Capacity} = \left\lceil \frac{T \cdot k}{N} \times \text{CF} \right\rceil
$$

其中 $\text{CF}$ 为**容量因子（Capacity Factor）**，常取 `1.0 ~ 1.5`。当发往某专家的词元数超过容量上限时，超出部分会被**丢弃（Token Dropping）**——直接通过残差连接跳到下一层而不经任何专家计算。$\text{CF}$ 越大，丢弃率越低、精度越好，但空闲填充算力与显存浪费也越高。

### 分布式训练与推理工程取舍

| 维度 | 稠密 Transformer | 稀疏 MoE Transformer |
| :--- | :--- | :--- |
| **预训练吞吐与收敛** | 单步计算量与总参数量线性绑定 | 相同计算预算（FLOPs）下模型容量更大，收敛速度明显更快 |
| **分布式通信模式** | 数据并行 / 张量并行 / 流水线并行 | 引入**专家并行（EP）**，不同专家放于不同设备，每层需两次 `All-to-All` 词元重排通信 |
| **显存占用与推理瓶颈** | 参数与计算密度匹配较好 | 必须把**全部**专家权重常驻显存；小批量推理时几乎退化为纯显存带宽受限，需大批量或高并发才能摊薄权重读取开销 |
| **微调稳定性** | 较稳定，小数据集即可有效微调 | 参数量大而单样本更新稀疏，小数据集微调易过拟合，常需更高 Dropout 或冻结路由器 |

### 纯标准库实测：均衡路由与坍缩路由的辅助损失对比

下面的 Python 3.14 代码模拟 4 专家 Top-1 路由，对比均衡 logits 与偏向专家 0 的坍缩 logits 下的分配计数、$f_i$、$P_i$ 及 $L_{\text{aux}}$ 数值变化。

```python
import math
import random


def softmax(logits: list[float]) -> list[float]:
    peak = max(logits)
    exps = [math.exp(x - peak) for x in logits]
    total = sum(exps)
    return [e / total for e in exps]


def moe_route_stats(
    logits_batch: list[list[float]], top_k: int = 1
) -> tuple[list[int], list[float], list[float], float]:
    num_tokens = len(logits_batch)
    num_experts = len(logits_batch[0])
    counts = [0] * num_experts
    prob_sums = [0.0] * num_experts

    for logits in logits_batch:
        probs = softmax(logits)
        for i, p in enumerate(probs):
            prob_sums[i] += p
        top_indices = sorted(
            range(num_experts), key=lambda i: probs[i], reverse=True
        )[:top_k]
        for idx in top_indices:
            counts[idx] += 1

    total_assignments = num_tokens * top_k
    f = [c / total_assignments for c in counts]
    P = [s / num_tokens for s in prob_sums]
    aux_loss = num_experts * sum(fi * pi for fi, pi in zip(f, P))
    return counts, f, P, aux_loss


rng = random.Random(7)
n_tokens, n_experts = 100, 4
balanced_logits = [
    [rng.gauss(0.0, 1.0) for _ in range(n_experts)] for _ in range(n_tokens)
]
collapsed_logits = [
    [3.0 + rng.gauss(0.0, 0.3)] + [rng.gauss(0.0, 0.3) for _ in range(n_experts - 1)]
    for _ in range(n_tokens)
]

for label, batch in [("均衡路由", balanced_logits), ("坍缩路由", collapsed_logits)]:
    counts, f, P, loss = moe_route_stats(batch, top_k=1)
    print(
        f"{label}: 分配数={counts}, f={[round(x, 2) for x in f]}, "
        f"P={[round(x, 2) for x in P]}, L_aux={loss:.4f}"
    )
```

输出：

```text
均衡路由: 分配数=[19, 33, 30, 18], f=[0.19, 0.33, 0.3, 0.18], P=[0.23, 0.29, 0.28, 0.21], L_aux=1.0326
坍缩路由: 分配数=[100, 0, 0, 0], f=[1.0, 0.0, 0.0, 0.0], P=[0.86, 0.05, 0.05, 0.04], L_aux=3.4589
```

均衡路由时 $L_{\text{aux}} = 1.0326$，非常接近理论下界 `1.0`；一旦发生坍缩，全部 100 个词元涌入专家 0，$L_{\text{aux}}$ 飙升至 `3.4589`，反向传播会产生强惩罚梯度迫使门控网络重新分散流量。

## 习题

??? question "习题 1：因果掩码手算与 GQA 的 KV Cache 显存推导"

    1. 某因果自注意力头对第 2 个位置（索引从 1 开始，共 3 个词元）算出的缩放点积原始分数为 `[0, ln(2), ln(3)]`，对应的值标量为 `[10, 20, 90]`。分别计算：
       - 正确在 Softmax 前施加因果掩码时的输出值；
       - 错误地先做全局 Softmax 再把未来位置权重直接置零时的输出值，说明两者差异的原因。
    2. 某 32 层解码器模型配置为 `d_model = 4096`、`n_heads = 32`、`head_dim = 128`，采用 BF16 精度（2 字节）。当推理批量 `B = 4`、上下文长度 `S = 16384` 时，比较标准 MHA 与 `n_kv_heads = 8` 的 GQA 各自的 KV Cache 总显存（以 GiB 计，1 GiB = $1024^3$ 字节）。

    ??? note "参考解答"

        **1. 因果掩码对比计算**

        第 2 个位置只能看到位置 1 和位置 2，位置 3 属于未来：

        - **正确做法（Softmax 前加 $-\infty$）**：分数变为 `[0, ln(2), -inf]`，取指数得 `[1, 2, 0]`，归一化权重为 `[1/3, 2/3, 0]`，输出为 $\frac{1}{3} \times 10 + \frac{2}{3} \times 20 = \frac{50}{3} \approx 16.67$。
        - **错误做法（Softmax 后置零）**：全局分数 `[0, ln(2), ln(3)]` 取指数得 `[1, 2, 3]`，全局权重为 `[1/6, 2/6, 3/6]`。若强行把第 3 项权重置零，剩余权重 `[1/6, 2/6]` 之和仅为 `1/2`，输出缩水为 $\frac{1}{6} \times 10 + \frac{2}{6} \times 20 = \frac{50}{6} \approx 8.33$。

        原因是后置清零未对可见位置重新归一化，导致输出幅值随被屏蔽未来词元的数量和分数剧烈波动。

        **2. KV Cache 显存推导**

        代入公式 $\text{Mem}_{\text{KV}} = 2 \times L \times B \times S \times H_{\text{kv}} \times d_h \times b$：

        - **MHA（$H_{\text{kv}} = 32$）**：$2 \times 32 \times 4 \times 16384 \times 32 \times 128 \times 2 = 34{,}359{,}738{,}368\text{ B} = 32.0\text{ GiB}$。
        - **GQA（$H_{\text{kv}} = 8$）**：键值头数缩小为原来的 $1/4$，总显存为 $32.0 / 4 = 8.0\text{ GiB}$。

        在长上下文和大批量并发下，GQA 直接省下 `24 GiB` 显存，并将每步解码需从 HBM 读取的 KV 流量降至四分之一。

??? question "习题 2：RoPE 相对位置性质证明与频率基数分析"

    1. 利用二维旋转矩阵的三角恒等式，直接证明 $R_m^\top R_n = R_{n-m}$，从而说明 RoPE 后的查询键内积只与相对位移 $n - m$ 有关。
    2. 在角频率公式 $\theta_i = \text{base}^{-2i/d}$ 中，现代长上下文模型常把 $\text{base}$ 从 `10000` 调大到 `500000`。分析这一改动对高频维度（$i$ 较小）和低频维度（$i$ 较大）波长的影响，以及它为何有助于扩展上下文窗口。

    ??? note "参考解答"

        **1. 二维旋转块正交乘积证明**

        对第 $i$ 个二维子平面，令 $\alpha = m\theta_i, \ \beta = n\theta_i$，则：

        $$
        R_{m,i}^\top R_{n,i} =
        \begin{pmatrix}
        \cos\alpha & \sin\alpha \\
        -\sin\alpha & \cos\alpha
        \end{pmatrix}
        \begin{pmatrix}
        \cos\beta & -\sin\beta \\
        \sin\beta & \cos\beta
        \end{pmatrix}
        $$

        展开矩阵乘法并套用两角差公式 $\cos(\beta-\alpha) = \cos\alpha\cos\beta + \sin\alpha\sin\beta$、$\sin(\beta-\alpha) = \sin\beta\cos\alpha - \cos\beta\sin\alpha$：

        $$
        R_{m,i}^\top R_{n,i} =
        \begin{pmatrix}
        \cos(\beta - \alpha) & -\sin(\beta - \alpha) \\
        \sin(\beta - \alpha) & \cos(\beta - \alpha)
        \end{pmatrix}
        = R_{n-m, i}
        $$

        因为整体矩阵 $R_m, R_n$ 是由各 $R_{m,i}, R_{n,i}$ 组成的块对角矩阵，逐块相乘即得 $R_m^\top R_n = R_{n-m}$，因此 $(R_m \mathbf{q}_m)^\top (R_n \mathbf{k}_n) = \mathbf{q}_m^\top R_{n-m} \mathbf{k}_n$ 仅依赖原向量与相对位移 $n - m$。

        **2. 调大频率基数 `base` 的影响**

        第 $i$ 个维度的完整旋转周期（波长）为 $\lambda_i = \frac{2\pi}{\theta_i} = 2\pi \cdot \text{base}^{2i/d}$：

        - 当 $i = 0$（最高频维度）时，$\theta_0 = 1$ 与 `base` 无关，局部相邻词元的精细相对位置分辨率完全保留。
        - 当 $i$ 较大（低频维度）时，增大 `base` 会使 $\theta_i$ 显著减小、波长 $\lambda_i$ 大幅拉长。原本在短上下文中旋转缓慢的低频分量，在数十万长度下依然不会超过一个完整周期而发生相位混淆，从而让长距离依赖在继续预训练或微调后保持稳定分辨能力。

??? question "习题 3：动手模拟 MoE 容量因子与词元丢弃率"

    设一个 MoE 层包含 `N = 4` 个专家，采用 Top-1 路由，批次共有 `T = 120` 个词元。假设门控网络尚未完全均衡，对专家 0 存在明显偏好。请用纯 Python 3.14 编写模拟函数 `simulate_capacity_drop(logits_batch, capacity_factor)`，按公式 $\text{Capacity} = \lceil (T / N) \times \text{CF} \rceil$ 统计在容量因子 $\text{CF} \in \{1.0, 1.25, 1.5, 2.0\}$ 下各专家的实际负载与词元丢弃比例，并说明工程上如何权衡 $\text{CF}$。

    ??? note "参考解答"

        ```python
        import math
        import random


        def simulate_capacity_drop(
            logits_batch: list[list[float]], capacity_factor: float
        ) -> tuple[int, int, list[int]]:
            T = len(logits_batch)
            N = len(logits_batch[0])
            capacity = math.ceil((T / N) * capacity_factor)
            used = [0] * N
            dropped = 0
            for logits in logits_batch:
                best_e = max(range(N), key=lambda i: logits[i])
                if used[best_e] < capacity:
                    used[best_e] += 1
                else:
                    dropped += 1
            return capacity, dropped, used


        rng = random.Random(2026)
        skewed_logits = [
            [
                1.1 + rng.gauss(0.0, 0.8),
                0.3 + rng.gauss(0.0, 0.8),
                rng.gauss(0.0, 0.8),
                -0.4 + rng.gauss(0.0, 0.8),
            ]
            for _ in range(120)
        ]

        for cf in [1.0, 1.25, 1.5, 2.0]:
            cap, drop, used = simulate_capacity_drop(skewed_logits, cf)
            print(
                f"CF={cf:4.2f} | 单专家容量={cap:2d} | 实际负载={used} "
                f"| 丢弃={drop:2d}/120 ({drop / 120:.1%})"
            )
        ```

        输出：

        ```text
        CF=1.00 | 单专家容量=30 | 实际负载=[30, 16, 13, 10] | 丢弃=51/120 (42.5%)
        CF=1.25 | 单专家容量=38 | 实际负载=[38, 16, 13, 10] | 丢弃=43/120 (35.8%)
        CF=1.50 | 单专家容量=45 | 实际负载=[45, 16, 13, 10] | 丢弃=36/120 (30.0%)
        CF=2.00 | 单专家容量=60 | 实际负载=[60, 16, 13, 10] | 丢弃=21/120 (17.5%)
        ```

        在路由偏斜时，专家 0 迅速触达容量上限，其余专家却长期处于半空状态：提高 `CF` 能直接降低丢弃率，但也意味着为所有专家同时预留更多静态显存和计算槽位（如 `CF=2.0` 时总预留槽位达 `240`，其中大量用于补零）。因此在工程实践中，一方面需借助负载均衡损失（或无辅助损失偏置调节）先消除偏斜，另一方面在训练期常用 `CF = 1.25 ~ 1.5`，在推理期或使用 Dropless MoE（MegaBlocks 块稀疏矩阵乘）时则动态分配计算以避免信息丢失。

## 参考资料

- [ApXML：高级 Transformer 架构](https://apxml.com/zh/courses/foundations-transformers-architecture)
- [ApXML：专家混合：高级架构、训练与扩展](https://apxml.com/zh/courses/mixture-of-experts)
- [ApXML：如何构建大语言模型](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [Vaswani et al. (2017), *Attention Is All You Need*, NeurIPS](https://arxiv.org/abs/1706.03762)
- [Su et al. (2021), *RoFormer: Enhanced Transformer with Rotary Position Embedding*](https://arxiv.org/abs/2104.09864)
- [Fedus, Zoph & Shazeer (2021), *Switch Transformers: Scaling to Trillion Parameter Models with Simple and Efficient Sparsity*, JMLR](https://arxiv.org/abs/2101.03961)
