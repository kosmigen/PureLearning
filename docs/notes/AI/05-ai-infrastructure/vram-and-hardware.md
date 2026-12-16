# 显存计算、吞吐延迟与硬件规划

本文梳理大模型训练与推理的底层硬件约束与定量核算方法：涵盖 GPU 计算与内存层次、Roofline 算力带宽模型、不同精度下的参数显存估算、训练期静态状态与动态激活显存拆解、推理期 KV Cache 公式与 GQA 节省、Prefill 与 Decode 两阶段瓶颈分化、TTFT/TPOT/TPS 服务指标，以及多卡互连与集群选型取舍。文中纯标准库示例均在 Python 3.14 下实测通过，PyTorch 显存监测代码基于 `torch>=2.2`。

## GPU 内存层次与 Roofline 性能直觉

部署或训练大语言模型时，绝大多数性能瓶颈并不来自“算力不够”，而是来自**数据搬运速度赶不上计算核心的吞吐速度**。理解这一点需要先看清现代 AI 服务器的物理存储层次：

```mermaid
flowchart LR
    Disk["NVMe SSD / 对象存储: 数 TB ~ PB, 数 GB/s"] --> RAM["主机 CPU RAM (DDR5): 数百 GB ~ TB, 数百 GB/s"]
    RAM -->|"PCIe Gen4/Gen5: 32 ~ 128 GB/s"| HBM["GPU 显存 (HBM3 / GDDR6X): 24 ~ 192 GB, 1 ~ 8 TB/s"]
    HBM --> L2["GPU L2 缓存: 数十 MB"]
    L2 --> SRAM["SM 片上 SRAM / 寄存器: 数百 KB / SM, 数十 TB/s"]
    SRAM --> TC["Tensor Core 矩阵计算单元"]
```

GPU 之所以比 CPU 更适合神经网络，除了拥有海量并行计算核心与专用矩阵单元（Tensor Core）外，更关键的是配备了高带宽专用显存（VRAM，数据中心卡通常采用 3D 堆叠的 HBM2e/HBM3/HBM3e，消费级卡采用 GDDR6X）。如果模型权重放不进显存而不得不回退到主机 RAM，数据每次经过 PCIe 总线搬运的带宽只有 HBM 的数十分之一，GPU 核心几乎全程处于空转等待状态。

### Roofline 模型与算术强度

评估一个算子在特定 GPU 上到底受限于计算单元还是受限于显存带宽，最直接的工具是 **Roofline 模型**。先定义**算术强度（Arithmetic Intensity，$I$）**，即算子每从显存读写 1 字节数据所执行的浮点运算次数：

$$
I = \frac{\text{总浮点运算量 (FLOPs)}}{\text{总显存读写字节数 (Bytes)}} \quad (\text{单位：FLOP/Byte})
$$

每块 GPU 都有两条物理天花板：峰值计算吞吐 $P_{\text{peak}}$（单位：FLOP/s）与峰值显存带宽 $B_{\text{peak}}$（单位：Byte/s）。两者之比决定了该硬件的**算力带宽拐点（Ridge Point）**：

$$
I_{\text{ridge}} = \frac{P_{\text{peak}}}{B_{\text{peak}}}
$$

算子能达到的理论性能上限为：

$$
\text{Perf}(I) = \min\big(P_{\text{peak}},\; I \cdot B_{\text{peak}}\big)
$$

- 当 $I < I_{\text{ridge}}$ 时，计算单元大部分时间在等数据从 HBM 传到片上，称为**显存带宽受限（Memory-Bandwidth-Bound）**；此时提升 GPU 算力几乎没有加速效果，唯有减少数据读写量（例如权重量化、算子融合）或换更高带宽的显存才能提速。
- 当 $I \ge I_{\text{ridge}}$ 时，显存带宽已能喂饱 Tensor Core，称为**计算受限（Compute-Bound）**；此时算子执行时间由总 FLOPs 除以峰值算力决定。

以常见显卡为例：NVIDIA H100 SXM 的 BF16 稠密 Tensor Core 峰值约 `989 TFLOP/s`，HBM3 带宽 `3.35 TB/s`，拐点 $I_{\text{ridge}} \approx 295\ \text{FLOP/Byte}$；RTX 4090 的 BF16/FP16 稠密 Tensor Core 约 `165 TFLOP/s`，GDDR6X 带宽 `1.008 TB/s`，拐点 $I_{\text{ridge}} \approx 164\ \text{FLOP/Byte}$。这意味着，在 H100 上做一次 BF16 矩阵运算，每读 1 字节权重至少要复用做近 `300` 次浮点运算才能吃满算力。

## 模型参数显存：精度格式与实际开销

最基础的显存项是加载模型权重本身。对于总参数量为 $N$、每个参数占 $b$ 比特的模型，理论权重显存为：

$$
M_{\text{weights}} = N \times \frac{b}{8}\ \text{Bytes}
$$

容量换算时务必区分硬件厂商常标称的十进制 `GB`（$10^9$ 字节）与操作系统及 CUDA 分配器使用的二进制 `GiB`（$1024^3 \approx 1.0737 \times 10^9$ 字节），后者数值上比前者小约 `6.9%`，工程预算统一按 `GiB` 计算更稳妥。

| 数值精度 | 每参数字节 | 8B 模型权重 | 32B 模型权重 | 70B 模型权重 | 典型用途 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **FP32** | `4.0 B` | `29.8 GiB` | `119.2 GiB` | `260.8 GiB` | 优化器主权重、高精度数值核对 |
| **BF16 / FP16** | `2.0 B` | `14.9 GiB` | `59.6 GiB` | `130.4 GiB` | 标准预训练计算精度、无损生产推理 |
| **FP8 / INT8** | `1.0 B` | `7.5 GiB` | `29.8 GiB` | `65.2 GiB` | Hopper/Ada 原生 FP8 推理或 W8A8 量化 |
| **INT4 / NF4** | `0.5 B`（+元开销） | `~3.9 GiB` | `~15.6 GiB` | `~34.2 GiB` | 边缘/单卡部署、QLoRA 基座加载 |

实际加载到 GPU 上时，占用总会高于理论权重值，额外开销来自三部分：

1. **量化分组元数据**：INT4 分组量化（如每 `128` 个权重共享一个 FP16 缩放因子与零点）会引入约 `3% ~ 6%` 的附加存储，等效每参数约 `0.52 ~ 0.53` 字节（量化原理见 [模型量化与压缩技术](quantization.md)）。
2. **CUDA 上下文与算子工作区**：PyTorch 初始化 CUDA 上下文、cuBLAS/cuDNN 临时工作缓冲与显存分配器碎片通常占据 `1 ~ 3 GiB`。
3. **未量化的敏感层**：词表嵌入层（Embedding）与输出头（LM Head）往往保留在 FP16/BF16，对词表超过 `100K` 的小参数模型（如 1B～8B）这一部分占比不可忽略。

## 训练期显存拆解：静态状态与动态激活

为什么一块 `80 GiB` 的 H100 可以轻松推理 `32B` BF16 模型，却连 `7B` 模型的全参数微调都直接 OOM？因为训练期的显存由**模型静态状态（权重 + 梯度 + 优化器状态）**与**前向动态激活**两部分叠加构成。

### 混合精度 + AdamW 静态显存（16N / 18N 法则）

现代大模型训练普遍采用 BF16 混合精度搭配 AdamW 优化器（细节见 [预训练与混合精度](../04-llm-and-alignment/pretraining.md)）。以参数量 $N$ 计算，每一份参数对应的静态显存如下：

| 静态显存组件 | 典型存储精度 | 每参数字节 | 存在原因 |
| :--- | :---: | :---: | :--- |
| **前向/反向计算权重** | BF16 / FP16 | `2 B` | 供 Tensor Core 高速执行矩阵乘 |
| **反向梯度** | BF16（或 FP32 累加） | `2 B`（或 `4 B`） | 存放反向传播算出的梯度张量 |
| **优化器主权重（Master Weights）** | FP32 | `4 B` | 防止微小更新量在 BF16 7 位尾数下被舍入吞噬 |
| **AdamW 一阶动量 $m_t$** | FP32 | `4 B` | 维护梯度指数滑动平均 |
| **AdamW 二阶动量 $v_t$** | FP32 | `4 B` | 维护梯度平方指数滑动平均 |
| **合计（标准全参训练）** | 混合精度 | **`16 B`（FP32 梯度时 `18 B`）** | 约为单纯 BF16 权重显存的 **8～9 倍** |

按 `16 N` 估算，一个 `8B` 模型全参训练的静态显存高达 $16 \times 8 \times 10^9 / 1024^3 \approx 119.2\ \text{GiB}$，还没算入任何批次的激活张量就已超出单张 80 GiB 显卡的物理容量。

### 动态激活显存与压缩手段

反向传播计算线性层与非线性层的梯度时，必须保留前向传播过程中产生的中间激活张量。对于批大小 $B$、序列长度 $S$、层数 $L$、隐藏维度 $d_{\text{model}}$、注意力头数 $n_h$ 的标准 Transformer 解码器，按照 Megatron-LM 推导的经典估算，在 BF16 精度、未采用 FlashAttention 且未做重计算时，激活显存约为：

$$
M_{\text{act}} \approx B \cdot S \cdot L \cdot d_{\text{model}} \cdot \left(34 + \frac{5 n_h S}{d_{\text{model}}}\right)\ \text{Bytes}
$$

括号中的第二项 $\frac{5 n_h S}{d_{\text{model}}}$ 源自显式物化形状为 `(B, n_h, S, S)` 的注意力权重与 Dropout 掩码，随序列长度 $S$ 呈**平方增长**。当启用 **FlashAttention**（分块在片上 SRAM 完成 Softmax，仅保存每行 `logsumexp` 统计量，反向时局部重算注意力权重）后，$S^2$ 项被彻底消除，激活显存随 $S$ 回到线性增长（约 $34 \cdot B \cdot S \cdot L \cdot d_{\text{model}}$ 字节，含 SwiGLU 门控时略增）。

工程中控制训练显存的核心杠杆包括四类：

| 显存优化技术 | 主要削减对象 | 代价与工程权衡 |
| :--- | :--- | :--- |
| **激活重计算（Gradient Checkpointing）** | 动态激活显存 | 仅在每层边界保留输入激活，反向时重新前向计算子层；激活显存降至约 $O(B S L d_{\text{model}})$ 级别，代价是增加约 `25% ~ 33%` 的额外计算量 |
| **微批次 + 梯度累积** | 动态激活显存 | 缩小单步前向微批次 $B_{\text{micro}}$ 并累加多步梯度再更新权重，不改变数学等价的全局批量大小，也无法缩减静态状态 |
| **ZeRO-1 / 2 / 3（或 PyTorch FSDP）** | 静态模型状态 | 将优化器状态（ZeRO-1）、梯度（ZeRO-2）乃至模型权重（ZeRO-3）按数据并行卡数 $P$ 分片；每卡静态显存降至 $\frac{16N}{P}$，代价是增加跨卡 `All-Gather` / `Reduce-Scatter` 通信 |
| **参数高效微调（LoRA / QLoRA）** | 优化器、梯度与基座权重 | 冻结基座模型（QLoRA 进一步压缩至 NF4 4-bit），仅为占比 `< 1%` 的低秩旁路矩阵维护梯度与 AdamW 状态（见 [微调与适配](../04-llm-and-alignment/adaptation.md)） |

## 推理期显存与 KV Cache 计算

推理阶段不需要保存梯度、优化器状态和用于反向传播的各层中间激活，但自回归解码引入了一项随上下文长度和并发数线性膨胀的新核心显存项——**KV Cache（键值缓存）**。

### KV Cache 精确公式与 GQA 显存节省

在解码第 $t$ 个词元时，因果注意力只需将当前词元的 Query 与历史全部 $t$ 个词元的 Key、Value 做点积加权（原理见 [注意力机制与 Transformer](../03-deep-learning/attention.md)）。如果不缓存历史 Key 和 Value，每生成一个词元都必须把前缀重新送入网络算一遍，总计算量膨胀为 $O(S^3)$。将每层计算出的历史 Key 和 Value 缓存在显存中后，每步只需计算新词元的 $(q_t, k_t, v_t)$ 并追加写入缓存，计算量降回 $O(S^2)$。

设模型共有 $L$ 层、每层拥有 $n_{\text{kv}}$ 个键值头、每个头维度为 $d_{\text{head}} = d_{\text{model}} / n_q$、当前并发请求批大小为 $B$、单条序列总长度（提示词 + 已生成词元）为 $S_{\text{total}}$、缓存每个元素占 $c$ 字节（BF16/FP16 时 $c=2$，FP8 时 $c=1$），则 KV Cache 总显存为：

$$
M_{\text{KV}} = 2 \cdot L \cdot n_{\text{kv}} \cdot d_{\text{head}} \cdot S_{\text{total}} \cdot B \cdot c \quad (\text{Bytes})
$$

式中的系数 `2` 分别对应 Key 和 Value 两个张量。现代大模型普遍采用**分组查询注意力（GQA）**或**多头潜在注意力（MLA）**来压缩 $n_{\text{kv}}$：例如 Llama-3 70B 共有 `64` 个 Query 头，但仅设 `8` 个 KV 头（每 8 个 Query 共享 1 组 KV），直接将 KV Cache 容量与解码期 KV 读取带宽同时压缩为传统多头注意力（MHA）的 **1/8**。若配合 **FP8 KV Cache 量化**，可再减半至原 MHA 的 1/16；而在服务引擎层（如 vLLM），**PagedAttention** 将连续 KV Cache 切分为固定大小的显存页按需动态分配，消除了按最大上下文静态预留造成的 `60% ~ 80%` 显存碎片浪费。

下面用纯 Python 3.14 标准库实现一个涵盖训练静态状态、不同精度权重、GQA/MHA KV Cache 以及单卡最大并发上限的显存计算器：

```python
from dataclasses import dataclass

GIB = 1024 ** 3


@dataclass(frozen=True)
class ModelSpec:
    name: str
    params_b: float
    layers: int
    q_heads: int
    kv_heads: int
    head_dim: int


MODELS = [
    ModelSpec("Llama-3-8B (GQA)",  8.03, 32, 32,  8, 128),
    ModelSpec("Llama-3-70B (GQA)", 70.55, 80, 64,  8, 128),
    ModelSpec("Hypoth-70B (MHA)",  70.55, 80, 64, 64, 128),
]


def weight_gib(params_b: float, bits: int, quant_overhead: float = 1.0) -> float:
    return (params_b * 1e9 * (bits / 8) * quant_overhead) / GIB


def kv_cache_gib(spec: ModelSpec, seq_len: int, batch_size: int = 1, bytes_per_elem: int = 2) -> float:
    total_bytes = 2 * spec.layers * spec.kv_heads * spec.head_dim * seq_len * batch_size * bytes_per_elem
    return total_bytes / GIB


def train_static_gib(params_b: float, bytes_per_param: int = 16) -> float:
    return (params_b * 1e9 * bytes_per_param) / GIB


for m in MODELS:
    w_bf16 = weight_gib(m.params_b, 16)
    w_int4 = weight_gib(m.params_b, 4, quant_overhead=1.05)  # 含约 5% 分组缩放元数据
    kv_4k = kv_cache_gib(m, seq_len=4096, batch_size=1, bytes_per_elem=2)
    kv_32k = kv_cache_gib(m, seq_len=32768, batch_size=1, bytes_per_elem=2)
    tr_static = train_static_gib(m.params_b, 16)
    print(
        f"{m.name:<18} | BF16={w_bf16:6.2f} GiB | INT4≈{w_int4:5.2f} GiB "
        f"| KV(4K)={kv_4k:5.2f} GiB | KV(32K)={kv_32k:6.2f} GiB | 训练静态={tr_static:7.1f} GiB"
    )

# 估算单张 80 GiB H100 部署 Llama-3-8B BF16（预留 4 GiB CUDA/激活工作区）时的最大并发数
llama8 = MODELS[0]
avail_for_kv = 80.0 - weight_gib(llama8.params_b, 16) - 4.0
for ctx in (4096, 16384, 65536):
    per_req = kv_cache_gib(llama8, seq_len=ctx, batch_size=1, bytes_per_elem=2)
    max_bs = int(avail_for_kv // per_req)
    print(f"H100 80GiB + Llama-3-8B BF16 | ctx={ctx:5d} | 单请求KV={per_req:5.2f} GiB | 最大并发={max_bs}")
```

输出：

```text
Llama-3-8B (GQA)   | BF16= 14.96 GiB | INT4≈ 3.93 GiB | KV(4K)= 0.50 GiB | KV(32K)=  4.00 GiB | 训练静态=  119.7 GiB
Llama-3-70B (GQA)  | BF16=131.41 GiB | INT4≈34.50 GiB | KV(4K)= 1.25 GiB | KV(32K)= 10.00 GiB | 训练静态= 1051.3 GiB
Hypoth-70B (MHA)   | BF16=131.41 GiB | INT4≈34.50 GiB | KV(4K)=10.00 GiB | KV(32K)= 80.00 GiB | 训练静态= 1051.3 GiB
H100 80GiB + Llama-3-8B BF16 | ctx= 4096 | 单请求KV= 0.50 GiB | 最大并发=122
H100 80GiB + Llama-3-8B BF16 | ctx=16384 | 单请求KV= 2.00 GiB | 最大并发=30
H100 80GiB + Llama-3-8B BF16 | ctx=65536 | 单请求KV= 8.00 GiB | 最大并发=7
```

对比 `Llama-3-70B (GQA)` 与同等规模的 `Hypoth-70B (MHA)` 可以一目了然：在 `32K` 上下文下，单条 MHA 请求的 KV Cache 高达 `80.00 GiB`（直接塞满一整张 H100），而采用 GQA 后骤降至 `10.00 GiB`。同时可以看到，即便模型本身只有 `8B`，一旦把平均上下文从 `4K` 拉长到 `64K`，单张 H100 上能承载的最大并发批大小就会从 `122` 锐减至 `7`。

## Prefill 与 Decode 瓶颈分化及延迟吞吐指标

LLM 推理的一个显著工程特征是：**同一请求的前半段（Prefill）与后半段（Decode）处于 Roofline 曲线截然相反的两端**。

| 推理阶段 | 核心计算形态 | 算术强度特征 | 主要硬件瓶颈 | 决定核心指标 |
| :--- | :--- | :--- | :--- | :--- |
| **Prefill（预填充）** | 一次性并行处理整段提示词（$B \cdot S_{\text{prompt}}$ 个词元） | 矩阵-矩阵乘（GEMM），权重复用次数 $B \cdot S_{\text{prompt}}$ 极高 | **计算受限（Compute-Bound）** | **TTFT**（首词元延迟） |
| **Decode（自回归解码）** | 每步只为每条请求生成 `1` 个新词元 | 批小时接近矩阵-向量乘（GEMV），每读 1 次全量权重+KV 仅算 $2 B N$ 次乘加 | **显存带宽受限（Memory-Bandwidth-Bound）** | **ITL / TPOT**（单词元间隔）与 **TPS**（生成吞吐） |

### 关键服务指标定义与理论边界

生产推理系统的容量规划通常围绕以下五项指标建立 SLA：

1. **TTFT（Time To First Token，首词元延迟）**：从请求进入服务到吐出第一个输出词元的时间（含队列等待 + Prefill）。单条请求无排队时，由计算量 $2 N S_{\text{prompt}}$ 除以有效算力给出近似下界：

$$
\text{TTFT}_{\text{compute}} \approx \frac{2 N S_{\text{prompt}}}{P_{\text{eff}}}
$$

2. **TPOT / ITL（Time Per Output Token / Inter-Token Latency，单词元生成间隔）**：连续输出相邻词元的平均耗时。在带宽受限区，每步需从 HBM 读入全量模型权重及当前批次全部 KV Cache，近似下界为：

$$
\text{TPOT}_{\text{bw}} \approx \frac{M_{\text{weights}} + M_{\text{KV}}(B, S_{\text{ctx}})}{B_{\text{eff}}}
$$

3. **E2E Latency（端到端总延迟）**：生成 $S_{\text{gen}}$ 个输出词元的总耗时 $\text{E2E} = \text{TTFT} + (S_{\text{gen}} - 1) \cdot \text{TPOT}$。
4. **单流速度与系统总吞吐（TPS）**：单用户可见的吐字速率为 $1 / \text{TPOT}$（人类阅读流畅底线约 `10 ~ 15 tok/s`，交互体验良好通常要求 `>= 30 tok/s`）；系统总输出吞吐为 $B / \text{TPOT}$，直接决定每百万输出词元的 GPU 成本。
5. **MFU 与 MBU**：训练与 Prefill 期常用 **MFU（Model FLOPs Utilization，实际有效算力 / 标称峰值算力，良好实现约 `35% ~ 55%`）**衡量效率；Decode 期算力天生吃不满，改用 **MBU（Model Bandwidth Utilization，实际显存吞吐 / 标称 HBM 带宽，优化良好的算子可达 `65% ~ 85%`）**衡量效率。

下面用纯 Python 3.14 模拟 RTX 4090 与 H100 SXM 在 `Llama-3-8B`（对比 BF16 与仅权重量化 W4A16）上随批大小增长时，Decode 算术强度如何逐步爬升、以及 W4A16 为什么显著加快单流 Decode 却不加快 Compute-Bound 的 Prefill：

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class GPUProfile:
    name: str
    bf16_tflops: float
    hbm_tb_s: float


def simulate_roofline(
    gpu: GPUProfile,
    params_b: float,
    weight_bytes: float,
    ctx_len: int,
    kv_bytes_per_token: int,
    batch_size: int,
    util: float = 0.70,
) -> dict:
    peak_flops = gpu.bf16_tflops * 1e12 * util
    peak_bw = gpu.hbm_tb_s * 1e12 * util
    ridge = peak_flops / peak_bw

    # Prefill（单条请求提示长度 ctx_len；W4A16 仍在 BF16 Tensor Core 上执行矩阵乘）
    prefill_flops = 2.0 * params_b * 1e9 * ctx_len
    prefill_bytes = params_b * 1e9 * weight_bytes
    ttft_single_ms = max(prefill_flops / peak_flops, prefill_bytes / peak_bw) * 1e3

    # Decode 单步（batch_size 条并发请求，每步读全量权重 + 当前批次全部 KV Cache）
    decode_flops = 2.0 * params_b * 1e9 * batch_size
    decode_bytes = params_b * 1e9 * weight_bytes + batch_size * ctx_len * kv_bytes_per_token
    ai_decode = decode_flops / decode_bytes
    tpot_ms = max(decode_flops / peak_flops, decode_bytes / peak_bw) * 1e3
    bound = "计算受限" if ai_decode >= ridge else "带宽受限"
    return {
        "ttft_single_ms": ttft_single_ms,
        "ai_decode": ai_decode,
        "tpot_ms": tpot_ms,
        "user_tps": 1000.0 / tpot_ms,
        "total_tps": (1000.0 / tpot_ms) * batch_size,
        "bound": bound,
    }


# Llama-3-8B BF16 每词元 KV 字节数: 2 * 32层 * 8 KV头 * 128维 * 2字节 = 131072 Bytes
kv_per_tok_8b = 2 * 32 * 8 * 128 * 2
gpus = [GPUProfile("RTX 4090", 165.0, 1.008), GPUProfile("H100 SXM", 989.0, 3.350)]

for gpu in gpus:
    ridge = gpu.bf16_tflops / gpu.hbm_tb_s
    print(f"[{gpu.name}] 理论算力带宽拐点 = {ridge:.1f} FLOP/Byte (ctx=512, 按 70% 利用率)")
    for label, wb in [("BF16 (W16A16)", 2.0), ("INT4 (W4A16) ", 0.5)]:
        for bs in (1, 32, 256, 512):
            r = simulate_roofline(gpu, 8.03, wb, ctx_len=512, kv_bytes_per_token=kv_per_tok_8b, batch_size=bs)
            print(
                f"  {label} B={bs:3d} | 单请求TTFT={r['ttft_single_ms']:5.1f} ms | "
                f"Decode AI={r['ai_decode']:5.1f} ({r['bound']}) | "
                f"TPOT={r['tpot_ms']:6.2f} ms | 单流={r['user_tps']:5.1f} | 总吞吐={r['total_tps']:8.1f} tok/s"
            )
```

输出：

```text
[RTX 4090] 理论算力带宽拐点 = 163.7 FLOP/Byte (ctx=512, 按 70% 利用率)
  BF16 (W16A16) B=  1 | 单请求TTFT= 71.2 ms | Decode AI=  1.0 (带宽受限) | TPOT= 22.86 ms | 单流= 43.8 | 总吞吐=    43.8 tok/s
  BF16 (W16A16) B= 32 | 单请求TTFT= 71.2 ms | Decode AI= 28.2 (带宽受限) | TPOT= 25.80 ms | 单流= 38.8 | 总吞吐=  1240.1 tok/s
  BF16 (W16A16) B=256 | 单请求TTFT= 71.2 ms | Decode AI=123.7 (带宽受限) | TPOT= 47.11 ms | 单流= 21.2 | 总吞吐=  5434.2 tok/s
  BF16 (W16A16) B=512 | 单请求TTFT= 71.2 ms | Decode AI=163.1 (带宽受限) | TPOT= 71.46 ms | 单流= 14.0 | 总吞吐=  7165.2 tok/s
  INT4 (W4A16)  B=  1 | 单请求TTFT= 71.2 ms | Decode AI=  3.9 (带宽受限) | TPOT=  5.79 ms | 单流=172.9 | 总吞吐=   172.9 tok/s
  INT4 (W4A16)  B= 32 | 单请求TTFT= 71.2 ms | Decode AI= 83.4 (带宽受限) | TPOT=  8.73 ms | 单流=114.5 | 总吞吐=  3664.0 tok/s
  INT4 (W4A16)  B=256 | 单请求TTFT= 71.2 ms | Decode AI=194.0 (计算受限) | TPOT= 35.60 ms | 单流= 28.1 | 总吞吐=  7191.8 tok/s
  INT4 (W4A16)  B=512 | 单请求TTFT= 71.2 ms | Decode AI=214.3 (计算受限) | TPOT= 71.19 ms | 单流= 14.0 | 总吞吐=  7191.8 tok/s
[H100 SXM] 理论算力带宽拐点 = 295.2 FLOP/Byte (ctx=512, 按 70% 利用率)
  BF16 (W16A16) B=  1 | 单请求TTFT= 11.9 ms | Decode AI=  1.0 (带宽受限) | TPOT=  6.88 ms | 单流=145.4 | 总吞吐=   145.4 tok/s
  BF16 (W16A16) B= 32 | 单请求TTFT= 11.9 ms | Decode AI= 28.2 (带宽受限) | TPOT=  7.76 ms | 单流=128.8 | 总吞吐=  4121.4 tok/s
  BF16 (W16A16) B=256 | 单请求TTFT= 11.9 ms | Decode AI=123.7 (带宽受限) | TPOT= 14.17 ms | 单流= 70.5 | 总吞吐= 18060.2 tok/s
  BF16 (W16A16) B=512 | 单请求TTFT= 11.9 ms | Decode AI=163.1 (带宽受限) | TPOT= 21.50 ms | 单流= 46.5 | 总吞吐= 23812.9 tok/s
  INT4 (W4A16)  B=  1 | 单请求TTFT= 11.9 ms | Decode AI=  3.9 (带宽受限) | TPOT=  1.74 ms | 单流=574.5 | 总吞吐=   574.5 tok/s
  INT4 (W4A16)  B= 32 | 单请求TTFT= 11.9 ms | Decode AI= 83.4 (带宽受限) | TPOT=  2.63 ms | 单流=380.5 | 总吞吐= 12176.9 tok/s
  INT4 (W4A16)  B=256 | 单请求TTFT= 11.9 ms | Decode AI=194.0 (带宽受限) | TPOT=  9.04 ms | 单流=110.6 | 总吞吐= 28323.8 tok/s
  INT4 (W4A16)  B=512 | 单请求TTFT= 11.9 ms | Decode AI=214.3 (带宽受限) | TPOT= 16.36 ms | 单流= 61.1 | 总吞吐= 31287.2 tok/s
```

这组仿真结果直接揭示了四条关键工程规律：

1. **W4A16 加速 Decode 而不加速 Prefill**：在 `B=1` 时，把权重从 BF16 压缩到 INT4，H100 的单请求 `TTFT` 仍保持 `11.9 ms`（Prefill 受 BF16 算力限制，W4A16 反量化后仍走 BF16 矩阵乘；要加速 Prefill 需要 W8A8/FP8 原生低精度算子），但 `TPOT` 从 `6.88 ms` 骤降至 `1.74 ms`，单流吐字提速近 `3.95` 倍。
2. **批处理是带宽受限区的核心杠杆**：H100 运行 BF16 时，并发从 `B=1` 提到 `B=32`，单流速度仅从 `145.4` 微降至 `128.8 tok/s`，系统总吞吐却从 `145.4` 飙升至 `4121.4 tok/s`（提升 `28.3` 倍），因为全量权重只读一次就服务了 `32` 条请求。
3. **跨过算力拐点后的收益饱和**：在 RTX 4090 上运行 `INT4 (W4A16)` 时，`B=256` 已跨越 `163.7` 拐点进入计算受限，总吞吐封顶在 `7191.8 tok/s`；继续把批大小拉到 `512` 不会带来任何额外吞吐，只会让每个用户的等待延迟翻倍（并且 `B=512, ctx=512` 时 KV Cache 已需 `32 GiB`，早已超出 RTX 4090 的 `24 GiB` 物理显存上限）。
4. **大并发长上下文下 KV Cache 成为新的带宽大头**：随着 `B` 增大，读取批次 KV Cache 的字节数最终反超权重本身；因此现代推理系统常引入 **Chunked Prefill**（防止超长 Prefill 阻塞正在进行的 Decode 产生延迟毛刺）与 **Prefill-Decode 分离部署（Disaggregated Serving）**，把计算密集型节点和带宽密集型节点解耦扩缩容。

## 硬件选型、多卡互连与集群规划

当单张 GPU 放不下模型或满足不了并发吞吐目标时，硬件选型不仅要看单卡算力和显存，更要看卡间与机间互连带宽。

### 主流 GPU 关键规格对照

| 显卡型号 | 显存容量与类型 | 显存带宽 | BF16 稠密算力 | FP8 稠密算力 | 节点内高速互连 | 典型定位 |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **RTX 4090** | `24 GB` GDDR6X | `1.01 TB/s` | `165 TFLOP/s` | `330 TFLOP/s` | PCIe Gen4（无 NVLink） | 本地开发、单卡 7B～14B 量化推理与 QLoRA |
| **L40S** | `48 GB` GDDR6 | `0.86 TB/s` | `362 TFLOP/s` | `733 TFLOP/s` | PCIe Gen4（无 NVLink） | 中小规模高性价比推理与微调 |
| **A100 80GB SXM** | `80 GB` HBM2e | `2.04 TB/s` | `312 TFLOP/s` | 无原生支持 | NVLink 3（`600 GB/s` 双向） | 经典成熟训练与大并发推理主力 |
| **H100 80GB SXM** | `80 GB` HBM3 | `3.35 TB/s` | `989 TFLOP/s` | `1979 TFLOP/s` | NVLink 4（`900 GB/s` 双向） | 大规模预训练与高吞吐 FP8 推理主力 |
| **H200 141GB SXM** | `141 GB` HBM3e | `4.80 TB/s` | `989 TFLOP/s` | `1979 TFLOP/s` | NVLink 4（`900 GB/s` 双向） | 超长上下文、70B 单卡 BF16 推理（极高 MBU） |
| **B200 192GB** | `192 GB` HBM3e | `8.00 TB/s` | `2250 TFLOP/s` | `4500 TFLOP/s` | NVLink 5（`1800 GB/s` 双向） | 万亿级 MoE 预训练与超低延迟解码 |

> 表中算力均为**稠密（Dense）标称值**；NVIDIA 官方规格表有时标注启用 `2:4` 结构化稀疏后的翻倍数值（Sparsity），做 MFU 与容量核算时务必统一按稠密算力口径核对。

### 互连拓扑与并行策略匹配

多卡扩展的核心限制在于不同并行切分方式对通信带宽与延迟的敏感度差异悬殊：

- **节点内 PCIe vs NVLink / NVSwitch**：PCIe Gen4 x16 双向带宽约 `64 GB/s`（Gen5 x16 约 `128 GB/s`），而 H100 单机 8 卡通过 NVSwitch 全互连可提供每卡 `900 GB/s` 的双向带宽，比 PCIe Gen5 高出一个数量级。**张量并行（TP）**在每一层 Transformer 的自注意力和 FFN 后都需要执行高频率的同步 `All-Reduce`，因此在无 NVLink 的纯 PCIe 机器上开多卡 TP 通信开销巨大，一般严格限制在**单机 NVLink 域内（如 `TP=2/4/8`）**。
- **节点间以太网 vs InfiniBand / RoCEv2**：跨服务器通信若走普通 TCP/IP 以太网，延迟与内核拷贝会拖垮集群扩展效率；大规模训练集群普遍配备支持 RDMA 的 **InfiniBand（如 NDR 400 Gbps / 卡，8 卡机总外联 3.2 Tbps）** 或无损调优后的 RoCEv2，允许 GPU 显存经由 GPUDirect RDMA 直接跨机收发梯度与分片权重。跨节点优先放置**数据并行（DP / FSDP / ZeRO）**与点对点通信量极小的**流水线并行（PP）**，通过通信与反向计算重叠隐藏网络延迟。
- **存储、供电与云端/本地 TCO 权衡**：大规模集群还要同步规划并行高速存储（如 NVMe 阵列 + Lustre/高速对象存储）避免数据加载与检查点保存卡死 GPU；单台 8 卡 H100/B200 服务器满载功耗可达 `10 ~ 14 kW` 以上，本地自建需把机房配电、液冷改造、运维人力与硬件折旧全部计入总拥有成本（TCO）。对于波峰波谷明显的推理或阶段性微调任务，云端弹性按需/竞价实例通常更具成本优势；只有长期高负载（GPU 平均利用率稳定高于 `60% ~ 70%`）的持续训练或稳定主干推理才适合自建裸机或包年预留。

### 实际显存剖析参考命令（PyTorch / CUDA）

估算公式用于前期规划，真正上线前仍需在目标显卡上实测峰值显存与分配器碎片。下面给出基于 `torch>=2.2` 的标准显存观测模板（需在配备 NVIDIA GPU 的环境运行）：

```python
# 依赖: pip install torch (需 NVIDIA CUDA 环境)
import torch


def report_cuda_memory(tag: str) -> None:
    if not torch.cuda.is_available():
        print(f"[{tag}] 未检测到 CUDA 设备")
        return
    torch.cuda.synchronize()
    allocated = torch.cuda.memory_allocated() / (1024 ** 3)
    reserved = torch.cuda.memory_reserved() / (1024 ** 3)
    peak_alloc = torch.cuda.max_memory_allocated() / (1024 ** 3)
    print(
        f"[{tag}] allocated={allocated:.2f} GiB | "
        f"reserved={reserved:.2f} GiB | peak_allocated={peak_alloc:.2f} GiB"
    )

# 在模型前向/反向前后调用，配合 torch.cuda.reset_peak_memory_stats() 定位峰值层
# 命令行排查进程占用可执行: nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
```

排查 OOM 时重点区分 `memory_allocated`（张量真实占用的显存）与 `memory_reserved`（PyTorch 缓存分配器向 CUDA 驱动申请保留的总池大小）：如果两者差距极大且在动态变长序列上触发碎片型 OOM，可设置环境变量 `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` 显著降低虚拟地址碎片。

## 习题

??? question "习题 1：Llama-3 70B 部署显存与多卡规划手算"

    Llama-3 70B 架构参数为：$N = 70.55\text{B}$，层数 $L = 80$，Query 头数 $n_q = 64$，GQA KV 头数 $n_{\text{kv}} = 8$，单头维度 $d_{\text{head}} = 128$。设每张显卡可用容量为 `80 GiB`（需预留每卡 `4 GiB` 给 CUDA 上下文与推理激活工作区）。

    1. 计算该模型在 **BF16** 与 **INT4（含 5% 量化元数据）** 下的权重显存（按 `1 GiB = 1024^3 Bytes`）。
    2. 计算单条上下文长度 $S_{\text{total}} = 8192$、BF16 精度下的 KV Cache 显存占用。
    3. 若采用 `2` 张 `80 GiB` H100 做张量并行（`TP=2`）运行 BF16 推理，剩余可用于 KV Cache 的总显存约是多少？最多可同时承载多少条 `8192` 长度的并发请求？若改用单张 `80 GiB` H100 运行 INT4 量化版本呢？

    ??? note "参考解答"

        1. **权重显存**：
           - **BF16**（2 字节/参数）：

            $$
            M_{\text{BF16}} = \frac{70.55 \times 10^9 \times 2}{1024^3} \approx 131.41\ \text{GiB}
            $$

           - **INT4**（0.5 字节/参数，加 5% 分组缩放元数据）：

            $$
            M_{\text{INT4}} = \frac{70.55 \times 10^9 \times 0.5 \times 1.05}{1024^3} \approx 34.50\ \text{GiB}
            $$

        2. **单条 `8192` 长度 BF16 KV Cache 显存**：

            $$
            M_{\text{KV}} = \frac{2 \times 80 \times 8 \times 128 \times 8192 \times 2}{1024^3} = \frac{2{,}684{,}354{,}560}{1{,}073{,}741{,}824} = 2.50\ \text{GiB}
            $$

        3. **并发上限对比**：
           - **2 张 80 GiB H100（BF16，TP=2）**：总可用显存为 $2 \times (80 - 4) = 152\ \text{GiB}$，扣除权重 `131.41 GiB` 后，剩余 `20.59 GiB` 给 KV Cache，最多支持 $\lfloor 20.59 / 2.50 \rfloor = 8$ 条 `8K` 并发请求（如需高并发，通常需扩至 4 卡或启用 FP8 权重与 FP8 KV Cache）。
           - **1 张 80 GiB H100（INT4 权重 + BF16 KV Cache）**：可用显存 $80 - 4 = 76\ \text{GiB}$，扣除权重 `34.50 GiB` 后，剩余 `41.50 GiB` 给 KV Cache，最多支持 $\lfloor 41.50 / 2.50 \rfloor = 16$ 条 `8K` 并发请求，不仅省下一张卡的硬件成本，还获得双倍的 KV Cache 并发余量。

??? question "习题 2：Roofline 视角解析批大小对解码延迟与吞吐的非线性影响"

    在线推理服务中，工程师观察到一条典型曲线：在相同硬件和上下文长度下，当并发批大小 $B$ 从 `1` 逐步增加到 `32` 时，系统总输出吞吐（TPS）几乎线性飙升，而单用户感知的吐字速度（`1 / TPOT`）几乎没有变慢；但当 $B$ 继续增大到数百并跨过某个临界点后，系统总吞吐趋于平台不再上涨，单用户吐字速度却开始急剧变慢。请用 Roofline 模型与算术强度解释这两个阶段背后的硬件机理。

    ??? note "参考解答"

        设单步 Decode 需读取的模型权重字节数为 $M_W$，单请求 KV Cache 字节数为 $M_{\text{kv},1}$，模型参数量为 $N$。批大小为 $B$ 时，单步浮点运算量约为 $2 B N$，单步显存读取总字节数约为 $M_W + B \cdot M_{\text{kv},1}$，故算术强度为：

        $$
        I(B) = \frac{2 B N}{M_W + B \cdot M_{\text{kv},1}}
        $$

        1. **小批量带宽受限阶段（$B$ 从 `1` 到 `32`，且 $B \cdot M_{\text{kv},1} \ll M_W$）**：
           此时 $I(B) \ll I_{\text{ridge}}$，GPU 处于严重的**显存带宽受限区**，单步耗时 $\text{TPOT} \approx (M_W + B \cdot M_{\text{kv},1}) / B_{\text{eff}} \approx M_W / B_{\text{eff}}$。由于搬运固定权重 $M_W$ 占主导，扩大 $B$ 几乎不增加单步时间，因此单用户吐字速度基本不变，而总吞吐 $B / \text{TPOT}$ 近乎随 $B$ 线性放大——相当于把一次重量级 HBM 读取成本摊薄给了 $B$ 位用户。
        2. **大批量饱和阶段（$B$ 很大）**：
           会有两种机制之一（或先后）打破线性扩展：
           - **短上下文下跨越计算拐点**：当 $I(B)$ 达到硬件拐点 $I_{\text{ridge}}$ 后进入**计算受限区**，总吞吐被峰值算力锁死在 $\frac{P_{\text{eff}}}{2N}$ 不再上升，此时每步耗时 $\text{TPOT} = \frac{2 B N}{P_{\text{eff}}}$ 随 $B$ 线性拉长，单用户速率按 $1/B$ 下降。
           - **长上下文下 KV 带宽反超权重**：当 $B \cdot M_{\text{kv},1} \gg M_W$ 时，算术强度趋近常数上限 $\frac{2N}{M_{\text{kv},1}}$，单步时间变成 $\text{TPOT} \approx \frac{B \cdot M_{\text{kv},1}}{B_{\text{eff}}}$ 随 $B$ 线性增长，系统总吞吐封顶于 $\frac{B_{\text{eff}}}{M_{\text{kv},1}}$，单用户速率同样按 $1/B$ 恶化。

??? question "习题 3：动手编写分布式训练静态显存规划器（DDP vs ZeRO-1/2/3）"

    在混合精度 + AdamW 全参训练中，模型静态状态按每参数 `16` 字节拆分为：BF16 权重 `2N`、BF16 梯度 `2N`、优化器状态（FP32 主权重 + 一阶/二阶动量）`12N`。
    请用纯 Python 3.14 编写函数 `zero_static_mem_gib(params_b, num_gpus, stage)`，分别计算 `DDP (stage=0)`、`ZeRO-1 (stage=1)`、`ZeRO-2 (stage=2)` 和 `ZeRO-3 / FSDP (stage=3)` 在以下两种配置下的**每卡静态显存（GiB）**：
    - `7B` 模型在 `8` 卡集群上；
    - `70B` 模型在 `64` 卡集群上。

    ??? note "参考解答"

        ```python
        GIB = 1024 ** 3


        def zero_static_mem_gib(params_b: float, num_gpus: int, stage: int) -> float:
            # 混合精度 AdamW: 权重 2N, 梯度 2N, 优化器状态(FP32主权重 + m + v) 12N
            n = params_b * 1e9
            if stage == 0:    # DDP: 权重、梯度、优化器全部在每卡完整复制
                total = (2 + 2 + 12) * n
            elif stage == 1:  # ZeRO-1: 仅分片优化器状态
                total = (2 + 2) * n + (12 * n) / num_gpus
            elif stage == 2:  # ZeRO-2: 分片优化器状态与梯度
                total = 2 * n + ((2 + 12) * n) / num_gpus
            elif stage == 3:  # ZeRO-3 / FSDP: 权重、梯度、优化器全部分片
                total = ((2 + 2 + 12) * n) / num_gpus
            else:
                raise ValueError("stage 必须为 0、1、2 或 3")
            return total / GIB


        for params_b, gpus in [(7.0, 8), (70.0, 64)]:
            print(f"模型 {params_b:.0f}B | 集群 {gpus} 卡（每卡静态显存 GiB）:")
            for stage, name in [(0, "DDP"), (1, "ZeRO-1"), (2, "ZeRO-2"), (3, "ZeRO-3 / FSDP")]:
                mem = zero_static_mem_gib(params_b, gpus, stage)
                print(f"  {name:<14}: {mem:6.2f} GiB")
        ```

        输出：

        ```text
        模型 7B | 集群 8 卡（每卡静态显存 GiB）:
          DDP           : 104.31 GiB
          ZeRO-1        :  35.86 GiB
          ZeRO-2        :  24.45 GiB
          ZeRO-3 / FSDP :  13.04 GiB
        模型 70B | 集群 64 卡（每卡静态显存 GiB）:
          DDP           : 1043.08 GiB
          ZeRO-1        : 272.99 GiB
          ZeRO-2        : 144.65 GiB
          ZeRO-3 / FSDP :  16.30 GiB
        ```

        在 8 卡训练 `7B` 模型时，仅启用 `ZeRO-1`（通信量与标准 DDP 几乎相同）就把每卡静态显存从爆卡的 `104.31 GiB` 压降至 `35.86 GiB`，足以装进单卡 80 GiB 并为激活留足空间。而到了 64 卡训练 `70B` 模型时，哪怕启用 `ZeRO-2`，单卡保留的完整 BF16 权重（`130.4 GiB`）仍无法装入 80 GiB 显卡，必须升级到 `ZeRO-3 / FSDP`（每卡静态骤降至 `16.30 GiB`）或结合张量并行/流水线并行切分模型权重。

## 参考资料

- [ApXML：了解大型语言模型大小与硬件需求](https://apxml.com/zh/courses/llm-model-sizes-hardware)
- [ApXML：AI 平台规划与优化](https://apxml.com/zh/courses/planning-optimizing-ai-infrastructure)
- [NVIDIA CUDA C++ Programming Guide](https://docs.nvidia.com/cuda/cuda-c-programming-guide/index.html)
- [Williams, Waterman & Patterson (2009), *Roofline: An Insightful Visual Performance Model for Multicore Architectures*, CACM](https://doi.org/10.1145/1498765.1498785)
- [Korthikanti et al. (2022), *Reducing Activation Recomputation in Large Transformer Models* (Megatron-LM)](https://arxiv.org/abs/2205.05198)
- [Kwon et al. (2023), *Efficient Memory Management for Large Language Model Serving with PagedAttention* (vLLM), SOSP](https://arxiv.org/abs/2309.06180)
