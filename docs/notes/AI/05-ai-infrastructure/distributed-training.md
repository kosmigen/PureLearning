# 分布式训练基础：DDP、ZeRO / FSDP 与并行策略

当神经网络参数量跨过数十亿迈向千亿级时，单张 GPU 既装不下完整的模型与优化器状态，也无法在可接受的时间内完成万亿词元遍历。分布式训练通过将**数据批次、模型状态、矩阵乘法与网络层级**沿不同维度切分到多卡多机集群，在显存容量上限与跨卡通信开销之间寻求平衡。本文系统梳理单卡训练的显存账单、硬件互连与集合通信原语、数据并行（DDP）与计算通信重叠、DeepSpeed ZeRO Stage 1/2/3 与 PyTorch FSDP 全分片机制、张量并行（TP）与流水线并行（PP）的气泡与激活权衡、3D 混合并行集群映射、激活检查点与梯度累积，以及分布式检查点与长程容错恢复。文中纯标准库示例均在 Python 3.14 下实测通过，FSDP 与分布式检查点模板基于 `torch>=2.3`。

## 单卡训练的显存瓶颈与构成

在规划并行方案前，必须先算清一次标准训练步到底把显存花在了哪里。训练阶段的显存占用分为**静态模型状态**与**动态运行时显存**两大块：

### 静态模型状态（16Ψ 账单）

对于参数量为 $\Psi$ 的模型，采用 [大语言模型预训练](../04-llm-and-alignment/pretraining.md) 中标准的 **BF16/FP16 混合精度 + AdamW 优化器** 训练时，每个可训练参数占用的静态显存固定为 **16 Bytes**：

- **前向/反向低精度权重（$P$）**：BF16 或 FP16 格式，占 $2\Psi$ 字节。
- **低精度梯度（$G$）**：反向传播计算得到的梯度，占 $2\Psi$ 字节（部分配置下梯度归约缓冲使用 FP32，则占 $4\Psi$ 字节）。
- **优化器状态（$O$）**：为防止低精度吞噬微小更新，AdamW 需维护一份 FP32 主权重副本（$4\Psi$）、一阶动量 $m$（$4\Psi$）和二阶方差 $v$（$4\Psi$），合计 $12\Psi$ 字节。

三者相加恰好构成 `2 + 2 + 12 = 16 Bytes / 参数`。以 `7B` 模型为例，仅静态状态就需要 $16 \times 7 \times 10^9 \approx 104.3\text{ GiB}$；对于 `70B` 模型更是高达 `1043 GiB`（超过 `1 TiB`），单张 `80 GiB` 数据中心卡连装入静态状态都做不到，更无从谈起前向计算（与 [微调与 LoRA](../04-llm-and-alignment/adaptation.md) 中全量微调显存账单同源）。

### 动态激活与系统开销

- **中间激活值（Activations）**：[反向传播](../03-deep-learning/backprop.md) 求梯度时必须保留前向阶段各层的输入与中间张量。在 Transformer 中，单层未重计算时的激活显存与批量大小 $b$、序列长度 $s$、隐藏维度 $h$ 及注意力头数 $a$ 成正比，长序列与大批量下激活显存很快会反超静态权重。
- **临时缓冲区与碎片**：NCCL 集合通信分桶缓冲、CUDA 算子工作区（Workspace）及显存分配器碎片，通常需要预留单卡总显存的 `10% ~ 15%`。

## 集合通信原语与集群互连层级

多卡协同的上限直接由网络带宽与延迟决定。所有并行策略底层都归结为几种标准 **NCCL 集合通信原语（Collective Communication Primitives）**：

| 通信原语 | 语义描述 | 典型使用场景 | 环形算法单卡发送量（张量体积 $M$） |
| :--- | :--- | :--- | :--- |
| **Broadcast** | 将 Root 卡数据复制广播到全部 $N$ 张卡 | 初始化同步权重、分发控制信号 | $M$（树形/流水线近似） |
| **ReduceScatter** | 按维度求和归约后，每张卡仅保留结果对应的 $1/N$ 分片 | ZeRO-2/3 梯度归约、序列并行切分 | $\frac{N-1}{N} M$ |
| **AllGather** | 拼接每张卡持有的 $1/N$ 分片，使每张卡拿到完整张量 | ZeRO-1/2/3 参数聚合、序列并行还原 | $\frac{N-1}{N} M$ |
| **AllReduce** | 对各卡张量全局归约并让每张卡拿到完整结果（等价于 `ReduceScatter + AllGather`） | DDP 梯度同步、TP 行并行输出汇合 | $2 \cdot \frac{N-1}{N} M \approx 2M$ |
| **AllToAll** | 每张卡向其余每张卡各发送不同的专属切片 | 专家混合模型（MoE）词元跨卡路由 | $\frac{N-1}{N} M$ |
| **Send / Recv（P2P）** | 两张卡之间点对点单向传输激活或梯度 | 流水线并行（PP）相邻阶段交接 | 单份边界激活张量大小 |

**Ring-AllReduce（环形全归约）**把 $N$ 张卡连成逻辑闭环，将大小为 $M$ 的张量切分为 $N$ 块，分两阶段执行：前 $N-1$ 步沿环传递并累加完成 `ReduceScatter`，后 $N-1$ 步沿环覆写广播完成 `AllGather`。无论集群卡数 $N$ 扩到多大，单张卡发送的总字节数始终被上界 $2M$ 封顶，不随卡数线性爆炸，从而充分利用双向网卡带宽。

真实多机集群的物理互连呈现明显的**带宽金字塔**：

- **机内卡间（Intra-node）**：通过 NVLink + NVSwitch 全互联，单卡双向带宽可达 `600 ~ 900 GB/s`（Hopper / Blackwell 更高），延迟仅微秒级。
- **跨机节点间（Inter-node）**：通过 InfiniBand 或 RoCE 高速网络（如 `400 Gbps` 网卡，换算单向约 `50 GB/s`，8 卡机器汇总常为 `200 ~ 400 GB/s`），带宽比机内低一个数量级，普通以太网更是低两个数量级。

因此分布式并行编排的第一条硬件约束非常明确：**通信最频密、最难隐藏的并行维度必须锁在机内 NVLink 域；通信量小或易于与计算重叠的并行维度才跨机扩展**。

## 数据并行（DDP）与计算通信重叠

**分布式数据并行（DDP，DistributedDataParallel）**是最基础、扩展效率最高的并行方式：集群中每张 GPU 运行独立进程（避免 Python GIL 竞争），持有完全相同的模型副本，但每步读入互不重叠的局部微批次数据：

1. 各卡独立完成前向传播与反向传播，产出各自的本地梯度。
2. 所有卡对梯度执行 `AllReduce(AVG)`，得到跨全部数据分片的精确平均梯度。
3. 各卡使用相同的平均梯度独立执行优化器更新，保证下一步开始前所有副本权重严格同步。

如果等到整张网络反向传播彻底结束才发起 `AllReduce`，GPU 计算单元将在通信期间完全空转。PyTorch DDP 通过**梯度分桶（Gradient Bucketing）**与反向钩子实现高效的**计算—通信重叠（Overlap）**：

- 反向传播天然按从输出层到输入层的逆序逐层产出梯度；
- DDP 按逆序把相邻参数的梯度打包进固定容量（默认约 `25 MB`）的连续内存桶（Bucket）中，既避免海量小张量频繁发起通信的延迟开销，又一旦某个深层分桶全部就绪就立即在独立 CUDA 通信流中异步启动 `AllReduce`，同时继续计算浅层的反向梯度。

DDP 的硬伤在于**静态显存完全冗余**：即使动用 64 张卡，每张卡仍须各自塞下整份 $16\Psi$ 静态模型状态，单卡装不下的模型 DDP 直接无能为力。

## DeepSpeed ZeRO 与 PyTorch FSDP 分片原理

**ZeRO（Zero Redundancy Optimizer，零冗余优化器）**与 PyTorch 原生实现的 **FSDP（Fully Sharded Data Parallel）**打破了“数据并行就必须全量复制状态”的定式：既然每张数据并行卡各自独立更新相同的优化器状态只是重复劳动，不如把庞大的静态模型状态均匀**分片（Shard）**到 $N_d$ 张数据并行卡上，按需通过集合通信临时拉取、用完即丢。

### ZeRO Stage 1 / 2 / 3 演进与显存—通信权衡

ZeRO 按静态显存占比从大到小，分三个阶段逐步消除冗余：

1. **ZeRO Stage 1（$P_{os}$，优化器状态分片）**：每张卡仍持有完整权重（$2\Psi$）和梯度（$2\Psi$），但只维护与自己负责的 $1/N_d$ 参数对应的 FP32 主权重和 AdamW 矩状态。反向结束后，通过 `ReduceScatter` 让每张卡拿到所属分片的归约梯度并更新局部主权重，最后用一次 `AllGather` 把更新后的低精度权重广播给全体设备。单卡静态显存降至 $4\Psi + \frac{12\Psi}{N_d}$，当 $N_d$ 较大时直接省掉近 75% 静态显存，而总通信量与 DDP 一致（仍为 `ReduceScatter + AllGather` $= 2\Psi$ 个元素）。
2. **ZeRO Stage 2（$P_{os+g}$，优化器 + 梯度分片，对应 FSDP `SHARD_GRAD_OP`）**：反向传播逐层算出梯度后，立即执行 `ReduceScatter`，每张卡只保留归属自己分片的归约梯度并当场释放其余 $N_d - 1$ 份梯度显存。单卡静态显存进一步压缩至 $2\Psi + \frac{14\Psi}{N_d}$，总通信量**依然与 DDP 相同**（约 $2\Psi$ 个元素），几乎是零额外通信代价换显存。
3. **ZeRO Stage 3（$P_{os+g+p}$，全状态分片，对应 FSDP `FULL_SHARD`）**：连模型参数本身也彻底分片，任何单卡在静息状态下都不保存完整权重。前向到达某一层前，触发 `AllGather` 从各卡拼出该层完整权重，算完该层立刻释放非本地分片；反向传播回到该层时再次 `AllGather` 拼出权重算梯度，随即释放权重并对梯度做 `ReduceScatter`。单卡静态显存降至理论下界 $\frac{16\Psi}{N_d}$，随卡数线性缩减；代价是前向多了一次参数 `AllGather`，每步集合通信总量从 $2\Psi$ 个元素升至 $3\Psi$ 个元素（即 DDP 的 **1.5 倍**）。

```mermaid
flowchart TD
    subgraph DDP["DDP (全量复制)"]
        D0["每张卡持有: 完整权重 P + 完整梯度 G + 完整优化器 O"]
        D1["通信: 反向 AllReduce (2x 元素量)"]
        D0 --> D1
    end
    subgraph Z2["ZeRO-2 / FSDP SHARD_GRAD_OP"]
        S20["每张卡持有: 完整权重 P + 1/N 梯度 + 1/N 优化器"]
        S21["通信: 反向 ReduceScatter + 更新后 AllGather (2x 元素量)"]
        S20 --> S21
    end
    subgraph Z3["ZeRO-3 / FSDP FULL_SHARD"]
        S30["每张卡持有: 1/N 权重 + 1/N 梯度 + 1/N 优化器"]
        S31["通信: 前向 AllGather + 反向 AllGather + ReduceScatter (3x 元素量)"]
        S30 --> S31
    end
```

下面用纯 Python 3.14 定量对比 `7B`（8 卡）与 `70B`（64 卡）模型在 DDP 与 ZeRO Stage 1/2/3 下的单卡静态显存构成与每步单卡发送通信字节数：

```python
def zero_memory_and_comm(params_b: float, num_gpus: int) -> None:
    psi = params_b * 1e9
    gib = 1024**3
    ring_factor = (num_gpus - 1) / num_gpus

    strategies = [
        ("DDP   ", 2.0, 2.0, 12.0, 2.0),
        ("ZeRO-1", 2.0, 2.0, 12.0 / num_gpus, 2.0),
        ("ZeRO-2", 2.0, 2.0 / num_gpus, 12.0 / num_gpus, 2.0),
        ("ZeRO-3", 2.0 / num_gpus, 2.0 / num_gpus, 12.0 / num_gpus, 3.0),
    ]
    print(f"模型={params_b:.0f}B 参数 | BF16 混合精度 + AdamW | N={num_gpus} GPU")
    for name, p_b, g_b, o_b, elem_mult in strategies:
        p_gib = p_b * psi / gib
        g_gib = g_b * psi / gib
        o_gib = o_b * psi / gib
        tot_gib = p_gib + g_gib + o_gib
        # 单卡发送总字节（BF16 每元素 2 字节，含环形因子 (N-1)/N）
        comm_gib = elem_mult * ring_factor * 2.0 * psi / gib
        print(
            f"  {name} | 参数={p_gib:6.2f} + 梯度={g_gib:6.2f} + 优化器={o_gib:6.2f} "
            f"= {tot_gib:6.2f} GiB/卡 | 单卡发送={comm_gib:6.2f} GiB/步 ({elem_mult / 2:.1f}x DDP)"
        )


zero_memory_and_comm(params_b=7.0, num_gpus=8)
print()
zero_memory_and_comm(params_b=70.0, num_gpus=64)
```

输出：

```text
模型=7B 参数 | BF16 混合精度 + AdamW | N=8 GPU
  DDP    | 参数= 13.04 + 梯度= 13.04 + 优化器= 78.23 = 104.31 GiB/卡 | 单卡发送= 22.82 GiB/步 (1.0x DDP)
  ZeRO-1 | 参数= 13.04 + 梯度= 13.04 + 优化器=  9.78 =  35.86 GiB/卡 | 单卡发送= 22.82 GiB/步 (1.0x DDP)
  ZeRO-2 | 参数= 13.04 + 梯度=  1.63 + 优化器=  9.78 =  24.45 GiB/卡 | 单卡发送= 22.82 GiB/步 (1.0x DDP)
  ZeRO-3 | 参数=  1.63 + 梯度=  1.63 + 优化器=  9.78 =  13.04 GiB/卡 | 单卡发送= 34.23 GiB/步 (1.5x DDP)

模型=70B 参数 | BF16 混合精度 + AdamW | N=64 GPU
  DDP    | 参数=130.39 + 梯度=130.39 + 优化器=782.31 = 1043.08 GiB/卡 | 单卡发送=256.70 GiB/步 (1.0x DDP)
  ZeRO-1 | 参数=130.39 + 梯度=130.39 + 优化器= 12.22 = 272.99 GiB/卡 | 单卡发送=256.70 GiB/步 (1.0x DDP)
  ZeRO-2 | 参数=130.39 + 梯度=  2.04 + 优化器= 12.22 = 144.65 GiB/卡 | 单卡发送=256.70 GiB/步 (1.0x DDP)
  ZeRO-3 | 参数=  2.04 + 梯度=  2.04 + 优化器= 12.22 =  16.30 GiB/卡 | 单卡发送=385.04 GiB/步 (1.5x DDP)
```

数据清晰展示了分片边界：在 8 卡训练 `7B` 时，ZeRO-2 单卡静态显存已经降到 `24.45 GiB`，通常足以留出充裕激活空间且通信量与 DDP 持平；而在 64 卡训练 `70B` 时，ZeRO-2 单卡仍要吃掉 `144.65 GiB`（超过单张 80GB 卡物理上限），只有切到 ZeRO-3（或叠加模型并行）才能把单卡静态显存压进 `16.30 GiB`。

### PyTorch FSDP 核心工程配置

在实际使用 PyTorch FSDP（以及新一代基于 `DTensor` 的 FSDP2 / `fully_shard`）落地大集群训练时，有五项配置直接决定吞吐与能否正常启动：

- **封装粒度（Wrapping Policy）**：绝不能只把整个大模型包成一个顶层 FSDP 单元——那样前向第一步就得把全模型权重 `AllGather` 回来，瞬间 OOM。工程上按每个 `TransformerDecoderLayer` 自动封装，使任意时刻只需在单卡临时物化当前正在计算的 1～2 个 Block 的权重。
- **延迟初始化（Meta Device Init）**：在 64 卡初始化 `70B` 模型时，如果每张卡先在主机内存里实例化一份完整 FP32 模型（约 `280 GB`），一台 8 卡节点会瞬间吃光 `2.2 TB` 主机 RAM 触发 OOM Kill。正确做法是用 `with torch.device("meta"):` 仅构建无实体内存占用的模型骨架，在 FSDP 切分完分片后再按分片实际分配显存并初始化参数（`param_init_fn`）。
- **混合分片（`HYBRID_SHARD` / HSDP）**：跨几十台机器跑全局 `FULL_SHARD` 会导致每一层的前向/反向 `AllGather` 都跨低速机间网络。`HYBRID_SHARD` 在**单机 8 卡 NVLink 内部执行 ZeRO-3 全分片**，而在**多机之间执行 DDP 数据并行复制与梯度同步**，大幅缩减跨节点延迟敏感通信，是多机训练 `7B ~ 70B` 模型的常用折中。
- **反向预取（`BackwardPrefetch.BACKWARD_PRE`）与限流（`limit_all_gathers=True`）**：在计算当前层反向梯度时提前在通信流中发起上一层的权重 `AllGather`，以极小额外瞬时显存换取通信完全隐藏；同时限制并发在途 `AllGather` 数量避免过度预取导致显存分配器碎片化抖动。
- **CPU 卸载（`CPUOffload`）**：可将闲置参数与优化器状态卸载到主机内存（类似 DeepSpeed ZeRO-Offload），突破显存极限，但 PCIe 带宽远低于 HBM，吞吐会急剧下降，仅在显存严重不足且不追求高集群利用率时启用。

## 张量并行（TP）与流水线并行（PP）

当单层算子极大（如超宽隐藏层 `d_model >= 8192`）、或需要把超大规模模型（如数百亿至万亿参数）在低全局批量下切分到数百张卡时，仅靠 ZeRO/FSDP 的跨层分片会因为单卡批量太小导致算力吃不满、通信无法隐藏。此时需要引入真正切分模型计算图的**模型并行**。

### 张量并行（Tensor Parallelism，TP）

**张量并行**把单层内部的权重矩阵拆分到多张 GPU 上同步计算同一个微批次，最经典的是 **Megatron-LM** 针对 Transformer MLP 与多头注意力设计的**列切分 + 行切分配对结构**。

对于两层前馈网络 $Y = \sigma(X W_1) W_2$（其中 $\sigma$ 为逐元素激活函数，如 GELU / SiLU / ReLU）：

1. **第一层按列切分（Column Parallel）**：将 $W_1 = [W_{1,0}, W_{1,1}]$ 按列切给 2 张卡，每张卡拿到完整输入 $X$ 后各自算得隐层特征切片 $H_i = \sigma(X W_{1,i})$。因为 $\sigma$ 是逐元素运算，这一步**零通信**即可正确应用非线性激活。
2. **第二层按行切分（Row Parallel）**：将 $W_2 = \begin{bmatrix} W_{2,0} \\ W_{2,1} \end{bmatrix}$ 按行切分，每张卡用本地切片相乘得到部分和 $Y_i = H_i W_{2,i}$。
3. **出口单次归约**：两张卡对 $Y_0, Y_1$ 执行一次 `AllReduce(SUM)`，即可得到与单卡完全等价的输出 $Y = Y_0 + Y_1$。

```mermaid
flowchart LR
    X["广播输入 X"] --> C0["Rank 0: 列切分 W1_0 -> 激活"]
    X --> C1["Rank 1: 列切分 W1_1 -> 激活"]
    C0 --> R0["Rank 0: 行切分 W2_0 -> 部分和 Y0"]
    C1 --> R1["Rank 1: 行切分 W2_1 -> 部分和 Y1"]
    R0 --> AR["AllReduce (SUM)"]
    R1 --> AR
    AR --> Y["完整输出 Y = Y0 + Y1"]
```

多头注意力层同理：将 $W_Q, W_K, W_V$ 按**注意力头维度（列切分）**均分到各卡，每张卡独立算完自己那几个头的缩放点积注意力，最后将输出投影矩阵 $W_O$ 按行切分并通过一次 `AllReduce(SUM)` 汇合。整层 Transformer Decoder Block 在前向和反向中**各只需 2 次 AllReduce**（Attention 后 1 次、MLP 后 1 次）。

但请注意，TP 的 `AllReduce` 位于每层前向计算的关键路径上，几乎无法与计算完全重叠，通信延迟对吞吐打击极大，因此**实践上 TP 度数严格限制在单机 NVLink 域内（常见 `TP = 2, 4, 8`，极少跨节点）**。此外，在 TP 基础上配合**序列并行（SP，Sequence Parallelism）**，将 LayerNorm 与 Dropout 处的输入激活沿序列维切分到各 TP 卡，用 `ReduceScatter` + `AllGather` 替代 `AllReduce`（总通信量完全不变），可把原本每张 TP 卡重复保存的归一化与残差激活显存也均摊掉。

下面用纯 Python 3.14 验证 `TP = 2` 列并行 + 行并行两层 MLP 与单卡全量前向的严格数学等价性：

```python
def matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    rows, inner, cols = len(a), len(b), len(b[0])
    return [
        [sum(a[i][k] * b[k][j] for k in range(inner)) for j in range(cols)]
        for i in range(rows)
    ]


def relu_2d(mat: list[list[float]]) -> list[list[float]]:
    return [[v if v > 0.0 else 0.0 for v in row] for row in mat]


X = [
    [1.0, -0.5, 0.2, 0.8],
    [-0.3, 0.7, 1.2, -0.4],
]
W1 = [
    [0.5, -0.2, 0.3, 0.6],
    [-0.4, 0.8, -0.1, 0.2],
    [0.7, 0.1, 0.5, -0.3],
    [0.2, -0.6, 0.4, 0.9],
]
W2 = [
    [0.3, -0.5, 0.2],
    [0.6, 0.4, -0.1],
    [-0.2, 0.7, 0.5],
    [0.1, -0.3, 0.8],
]

# 单卡全量前向: Y = ReLU(X @ W1) @ W2
Y_full = matmul(relu_2d(matmul(X, W1)), W2)

# TP=2 切分: W1 按列切分为 [W1_0, W1_1]，W2 按行切分为 [W2_0; W2_1]
mid = len(W1[0]) // 2
W1_rank0 = [row[:mid] for row in W1]
W1_rank1 = [row[mid:] for row in W1]
W2_rank0 = W2[:mid]
W2_rank1 = W2[mid:]

# 两张卡独立计算隐层与部分和，仅在末尾执行 1 次 AllReduce(SUM)
Y_partial_0 = matmul(relu_2d(matmul(X, W1_rank0)), W2_rank0)
Y_partial_1 = matmul(relu_2d(matmul(X, W1_rank1)), W2_rank1)
Y_tp = [
    [Y_partial_0[i][j] + Y_partial_1[i][j] for j in range(len(W2[0]))]
    for i in range(len(X))
]
max_err = max(
    abs(Y_full[i][j] - Y_tp[i][j])
    for i in range(len(X))
    for j in range(len(W2[0]))
)
print("单卡全量输出:", [[round(v, 6) for v in row] for row in Y_full])
print("TP=2 归约输出:", [[round(v, 6) for v in row] for row in Y_tp])
print(f"最大绝对误差: {max_err:.2e}")
```

输出：

```text
单卡全量输出: [[0.262, -0.309, 1.513], [0.631, 0.423, 0.108]]
TP=2 归约输出: [[0.262, -0.309, 1.513], [0.631, 0.423, 0.108]]
最大绝对误差: 0.00e+00
```

### 流水线并行（Pipeline Parallelism，PP）与气泡调度

**流水线并行**按网络层数将模型切成连续的 $p$ 个阶段（Stage），放到 $p$ 张卡或 $p$ 组 TP 节点上，相邻阶段间只需通过点对点通信（P2P `Send/Recv`）交接边界激活值与边界梯度。因为通信量极小（仅单层隐状态），PP 非常适合跨越机间网络扩展。

PP 的核心难题是**流水线气泡（Pipeline Bubble）**——某阶段在等待上游前向输出或下游反向梯度时的算力空转：

- **朴素切分（未拆分微批次，$m=1$）**：任意时刻只有 1 个阶段在干活，其余 $p-1$ 个阶段闲置，气泡率高达 $\frac{p-1}{p}$（4 阶段下高达 75%）。
- **GPipe 调度**：将一个全局批次切分为 $m$ 个微批次（Micro-batches），先连续把全部 $m$ 个微批次送入前向流，全部完成后再连续执行 $m$ 次反向传播。气泡率降为：

$$
\text{Bubble}_{\text{GPipe}} = \frac{p - 1}{m + p - 1}
$$

  但 GPipe 的缺陷在于 **Stage 0 在反向开始前必须把全部 $m$ 个微批次的前向激活同时暂存在显存中**，激活显存随 $m$ 线性爆炸，制约了靠增大 $m$ 来压低气泡的空间。
- **1F1B 调度（One-Forward-One-Backward，PipeDream-Flush / Megatron-LM）**：预热阶段只注入足以填满流水线的微批次，进入稳态后每张卡严格交替执行“1 次前向 + 1 次反向”，算完 1 个微批次的反向就立刻释放其前向激活。1F1B 保持与 GPipe 相同的气泡率 $\frac{p - 1}{m + p - 1}$，却把 **Stage 0 峰值在途微批次激活份数从 $m$ 封顶压缩至 $\min(p, m)$**，解耦了微批次数与激活显存上限。
- **交错式 1F1B（Interleaved 1F1B）与 Zero-Bubble 调度**：给每个物理设备分配 $v$ 个非连续的虚拟阶段（Virtual Pipeline Stage），可将气泡率进一步除以 $v$ 降至 $\frac{p - 1}{v \cdot m + p - 1}$（代价是 P2P 通信次数增加 $v$ 倍）；Zero-Bubble 调度则进一步将反向传播拆分为对输入的梯度 $B$ 与对权重的梯度 $W$，把 $W$ 塞进原本的空转气泡槽中。

下面的纯 Python 3.14 脚本直观对比 `p = 4` 阶段在 `m = 8` 和 `m = 16` 微批次下的气泡率与 Stage 0 峰值在途激活份数：

```python
def compare_pipeline_schedules(num_stages: int, num_microbatches: int) -> None:
    p, m = num_stages, num_microbatches
    naive_bubble = (p - 1) / p
    gpipe_bubble = (p - 1) / (m + p - 1)
    onef1b_bubble = (p - 1) / (m + p - 1)
    gpipe_peak_act = m
    onef1b_peak_act = min(p, m)

    print(f"流水线阶段 p={p}, 微批次数 m={m}:")
    print(f"  朴素切分 (m=1) | 气泡率={naive_bubble:5.1%} | Stage 0 峰值在途激活=1 份")
    print(f"  GPipe 调度     | 气泡率={gpipe_bubble:5.1%} | Stage 0 峰值在途激活={gpipe_peak_act} 份")
    print(f"  1F1B 调度      | 气泡率={onef1b_bubble:5.1%} | Stage 0 峰值在途激活={onef1b_peak_act} 份")


compare_pipeline_schedules(num_stages=4, num_microbatches=8)
compare_pipeline_schedules(num_stages=4, num_microbatches=16)
```

输出：

```text
流水线阶段 p=4, 微批次数 m=8:
  朴素切分 (m=1) | 气泡率=75.0% | Stage 0 峰值在途激活=1 份
  GPipe 调度     | 气泡率=27.3% | Stage 0 峰值在途激活=8 份
  1F1B 调度      | 气泡率=27.3% | Stage 0 峰值在途激活=4 份
流水线阶段 p=4, 微批次数 m=16:
  朴素切分 (m=1) | 气泡率=75.0% | Stage 0 峰值在途激活=1 份
  GPipe 调度     | 气泡率=15.8% | Stage 0 峰值在途激活=16 份
  1F1B 调度      | 气泡率=15.8% | Stage 0 峰值在途激活=4 份
```

可见将微批次数提升到 $m \ge 4p$（如 `p=4, m=16`）可把气泡率压进 16% 以内，而 1F1B 调度让峰值激活恒定在 `4` 份不随 $m$ 增长。当上下文长度达到 `64K ~ 1M` 词元时，单条样本的注意力激活本身就会撑爆单卡，还会叠加**上下文并行（CP，Context Parallelism / Ring Attention）**，沿序列维将输入切分到多张卡并在环状传递 KV 块的同时重叠执行 FlashAttention。

## 3D 混合并行策略与集群编排

训练百亿到千亿参数模型时，通常将**数据并行（DP / ZeRO）**、**张量并行（TP）**与**流水线并行（PP）**正交组合为 **3D 混合并行**，总设备数与有效全局批量满足：

$$
N_{\text{total}} = N_{\text{DP}} \times N_{\text{TP}} \times N_{\text{PP}}
$$

$$
B_{\text{global}} = B_{\text{micro}} \times N_{\text{accum}} \times N_{\text{DP}}
$$

下表总结了各并行维度的显存削减对象、通信特征与推荐部署域：

| 并行维度 | 切分对象 | 削减的主要显存 | 核心通信原语 | 推荐部署范围 |
| :--- | :--- | :--- | :--- | :--- |
| **DDP** | 数据样本维 | 无（静态全复制） | 梯度 `AllReduce` | 跨机扩展，前提是单卡/子组已装得下模型 |
| **ZeRO-1 / 2** | 数据维 + 优化器/梯度 | 优化器与梯度静态显存 | `ReduceScatter` + `AllGather` | 机内或跨高速 IB 网络，通信开销与 DDP 持平 |
| **ZeRO-3 / FSDP** | 数据维 + 全模型状态 | 全部静态模型状态 | 前/反向 `AllGather` + `ReduceScatter` | 优先机内 `HYBRID_SHARD`，或高速全互联集群 |
| **TP (+ SP)** | 单层矩阵权重（+ 序列激活） | 层内参数与部分激活 | 层内高频 `AllReduce` / `RS+AG` | **严格限制在单机 NVLink 域内**（通常 `TP <= 8`） |
| **PP (1F1B)** | 模型纵向层数 | 跨层静态参数与梯度 | 相邻阶段 P2P `Send / Recv` | 跨节点扩展（IB / RoCE 均友好），要求 $m \ge 4p$ |
| **CP** | 超长序列长度维 | 超长上下文注意力激活 | 环形 `Send / Recv` 或 `AllGather` KV | 仅在长上下文预训练/继续预训练（`32K+`）启用 |

```mermaid
flowchart TB
    subgraph Cluster["3D 混合并行拓扑 (例: 64 卡 = 8 机 x 8 卡)"]
        subgraph DP0["DP 副本组 0 (32 卡: 4 机)"]
            N0["节点 0 (8 卡 NVLink: TP=8) -> PP Stage 0"]
            N1["节点 1 (8 卡 NVLink: TP=8) -> PP Stage 1"]
            N2["节点 2 (8 卡 NVLink: TP=8) -> PP Stage 2"]
            N3["节点 3 (8 卡 NVLink: TP=8) -> PP Stage 3"]
            N0 -->|"跨机 P2P 激活/梯度"| N1
            N1 -->|"跨机 P2P 激活/梯度"| N2
            N2 -->|"跨机 P2P 激活/梯度"| N3
        end
        subgraph DP1["DP 副本组 1 (32 卡: 4 机)"]
            N4["节点 4 (TP=8) -> PP Stage 0"]
            N5["节点 5 (TP=8) -> PP Stage 1"]
            N6["节点 6 (TP=8) -> PP Stage 2"]
            N7["节点 7 (TP=8) -> PP Stage 3"]
            N4 --> N5 --> N6 --> N7
        end
        DP0 <-->|"跨机 DP / ZeRO-1 同阶段梯度同步"| DP1
    end
```

工程选型遵循**先简后繁、按带宽由内向外分配**原则：

1. 单卡装得下直接跑 **DDP**；
2. 单卡装不下静态状态但单机 8 卡装得下，首选 **PyTorch FSDP / ZeRO-2 / ZeRO-3**（改动模型代码最少，免去手改矩阵切分）；
3. 多机训练 `70B+` 模型且追求高 MFU（模型算力利用率）时，将 **TP 铺满机内 8 卡 NVLink**，跨机叠加 **PP（1F1B）** 切分深度，最外层再套 **DP + ZeRO-1**（仅分片优化器状态，几乎零额外通信）横向扩卡。

## 激活检查点与分布式梯度累积

即使通过 FSDP 或 3D 并行把静态模型状态摊薄到每卡十几 GiB，大批量、长序列下的**中间激活显存**依然极易触发 OOM。两项通用显存技巧几乎是所有大模型训练的标配。

### 激活检查点（Activation Checkpointing）

**激活检查点（又称梯度检查点，Gradient Checkpointing）**以“多算一遍前向”换取大幅激活显存节省：

- 前向传播经过被标记的检查点区间（通常是每个 Transformer Block）时，只保留区间入口的输入张量，丢弃层内所有中间激活（线性层输入、Softmax 概率、激活函数输入等）。
- 反向传播回到该 Block 时，临时从保留的入口张量重新执行一次局部前向算出所需中间激活，完成梯度回传后立即释放。
- 理论上，对 $L$ 层网络每隔 $\sqrt{L}$ 层设检查点可将激活显存从 $O(L)$ 降至 $O(\sqrt{L})$；在 Transformer 中按 Block 粒度全量重计算会带来约 **25%～33% 的额外前向算力开销**，但换取的显存空间往往允许把批量翻倍，最终端到端吞吐反而提升。
- **选择性重计算（Selective Activation Checkpointing）**：注意到自注意力层的 Softmax/Dropout 等算子**显存占用极大但 FLOPs 占比很低**，而大矩阵乘线性层相反。只对注意力子层或特定高显存低算力算子做重计算、保留线性层输入激活，能以不到 10% 的额外计算换走超过 60% 的激活显存。

### 分布式下的梯度累积与 `no_sync()`

受限于显存，单卡微批次 $B_{\text{micro}}$ 往往很小（如 1 或 2），需要连续跑 $K$ 次前向/反向把梯度累加后再更新一次优化器，以模拟大有效批量（见 [PyTorch 训练循环](../03-deep-learning/pytorch.md)）。

在 DDP 与 FSDP 中执行梯度累积时，有一个极易踩中的性能陷阱：**如果直接循环调用 `loss.backward()`，框架默认在每一个微批次反向结束时都发起一次全局 `AllReduce` 或 `ReduceScatter`**，导致通信量白白放大 $K$ 倍。必须用模型提供的 `model.no_sync()` 上下文包裹前 $K - 1$ 个微批次，抑制中间步的跨卡梯度归约，仅在第 $K$ 个微批次退出 `no_sync()` 触发一次全局同步。

> 在 FSDP `FULL_SHARD` 下，`no_sync()` 虽然省掉了前 $K-1$ 步的梯度 `ReduceScatter`，但本地梯度张量在同步前需要以未分片形式暂留在显存中，会临时增加约 $2\Psi$ 的局部梯度显存占用；若显存极紧，可权衡是否关闭 `no_sync()` 或改用更大的数据并行度替代长累积步数。

## 分布式检查点与长程训练容错

千卡集群持续训练数周期间，GPU 掉卡、ECC 显存故障、NVLink 链路闪断或节点重启是常态（千卡级平均故障间隔常短至数小时）。可靠的检查点（Checkpointing）机制必须同时解决**存得快、装得下、改卡数也能续训**三个问题：

1. **完整状态字典（Full State Dict）的瓶颈**：传统做法是在保存前把所有分片聚合到 Rank 0 拼成一份完整模型与优化器字典再写盘。对于 `70B` 模型，仅聚合状态字典就需要近 `1 TiB` 主机内存，Rank 0 必然 OOM，且单节点写盘耗时长达数十分钟。
2. **分片分布式检查点（PyTorch DCP，`torch.distributed.checkpoint`）**：每张卡并行将自己持有的参数分片与优化器分片直接写入分布式文件系统（如 Lustre / S3），聚合写带宽随节点数线性扩展，把保存时间从数十分钟压缩到几十秒；同时在元数据中记录逻辑张量坐标，**恢复训练时即使集群总卡数或并行拓扑发生变化（如故障后从 64 卡降级为 56 卡），也能自动执行在线重分片（Resharding）无缝续训**。
3. **异步检查点（Async Checkpointing）**：即使并行写盘只需 30 秒，若同步阻塞训练主循环，每小时存一次盘也会白白浪费近 1% 的昂贵集群算力。生产框架通常通过 `async_save` 先将 GPU 分片高速异步拷贝至主机锁页内存（Pinned RAM，仅耗时 1～2 秒），主进程立刻恢复下一步 GPU 训练，后台线程异步将内存快照刷入持久化存储。
4. **弹性恢复（Elastic Training）**：结合 `torchrun` 的弹性 Rendezvous 协调器与定时健康探针，检测到单个节点失联后自动剔除故障机或拉起备用节点，从最近一个一致的 DCP 检查点（含模型权重、优化器状态、学习率调度器、随机数种子与确定性数据流偏移量）自动接续，避免人工半夜介入。

下面是一份精简的现代 **PyTorch 2.x FSDP + BF16 混合精度 + 激活检查点 + `no_sync()` 梯度累积 + DCP 分布式保存** 核心训练模板（需安装 `torch>=2.3` 并在多卡 CUDA 环境中通过 `torchrun` 运行）：

```python
# 依赖: pip install torch>=2.3 (多卡 NVIDIA CUDA 环境)
# 启动命令: torchrun --nproc_per_node=4 train_fsdp.py
import functools
import os
import torch
import torch.distributed as dist
import torch.distributed.checkpoint as dcp
from torch.distributed.checkpoint.state_dict import get_state_dict
from torch.distributed.algorithms._checkpoint.checkpoint_wrapper import (
    CheckpointImpl,
    apply_activation_checkpointing,
    checkpoint_wrapper,
)
from torch.distributed.fsdp import (
    BackwardPrefetch,
    FullyShardedDataParallel as FSDP,
    MixedPrecision,
    ShardingStrategy,
)
from torch.distributed.fsdp.wrap import transformer_auto_wrap_policy


class DecoderBlock(torch.nn.Module):
    def __init__(self, d_model: int) -> None:
        super().__init__()
        self.fc1 = torch.nn.Linear(d_model, d_model * 4)
        self.act = torch.nn.GELU()
        self.fc2 = torch.nn.Linear(d_model * 4, d_model)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x + self.fc2(self.act(self.fc1(x)))


def main() -> None:
    dist.init_process_group("nccl")
    local_rank = int(os.environ["LOCAL_RANK"])
    torch.cuda.set_device(local_rank)

    # 1. 在 meta 设备上延迟构建模型骨架，避免多进程重复吃光主机内存
    with torch.device("meta"):
        raw_model = torch.nn.Sequential(*[DecoderBlock(1024) for _ in range(8)])

    # 2. 按 DecoderBlock 粒度自动封装 FSDP，启用 BF16 混合精度与反向预取
    auto_wrap = functools.partial(
        transformer_auto_wrap_policy,
        transformer_layer_cls={DecoderBlock},
    )
    bf16_policy = MixedPrecision(
        param_dtype=torch.bfloat16,
        reduce_dtype=torch.bfloat16,
        buffer_dtype=torch.bfloat16,
    )
    model = FSDP(
        raw_model,
        auto_wrap_policy=auto_wrap,
        mixed_precision=bf16_policy,
        sharding_strategy=ShardingStrategy.FULL_SHARD,
        backward_prefetch=BackwardPrefetch.BACKWARD_PRE,
        device_id=local_rank,
        limit_all_gathers=True,
        param_init_fn=lambda mod: mod.to_empty(device=torch.cuda.current_device(), recurse=False),
    )

    # 3. 对每个 DecoderBlock 应用非重入式激活检查点
    non_reentrant = functools.partial(
        checkpoint_wrapper,
        checkpoint_impl=CheckpointImpl.NO_REENTRANT,
    )
    apply_activation_checkpointing(
        model,
        checkpoint_wrapper_fn=non_reentrant,
        check_fn=lambda submodule: isinstance(submodule, DecoderBlock),
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-4)
    grad_accum_steps = 4

    # 4. 梯度累积：前 K-1 个微批次使用 no_sync() 抑制冗余梯度同步
    optimizer.zero_grad(set_to_none=True)
    for micro_step in range(grad_accum_steps):
        x = torch.randn(2, 512, 1024, device=local_rank, dtype=torch.bfloat16)
        sync_ctx = model.no_sync() if micro_step < grad_accum_steps - 1 else torch.enable_grad()
        with sync_ctx:
            loss = model(x).pow(2).mean() / grad_accum_steps
            loss.backward()
    optimizer.step()

    # 5. 使用 PyTorch DCP 并行保存分片检查点（支持重分片续训）
    model_state, optim_state = get_state_dict(model, optimizer)
    dcp.save({"model": model_state, "optimizer": optim_state}, checkpoint_id="./ckpt_step_1")
    dist.destroy_process_group()


if __name__ == "__main__":
    main()
```

多机启动时，在每台节点上统一通过 `torchrun` 指定节点总数、当前节点编号与主节点 rendezvous 端点即可拉起分布式作业：

```sh
# 2 机 x 8 卡多节点启动示例（每台机器分别设置 --node-rank=0 和 1）
torchrun \
  --nnodes=2 \
  --nproc-per-node=8 \
  --node-rank=0 \
  --rdzv-backend=c10d \
  --rdzv-endpoint=10.0.0.10:29500 \
  train_fsdp.py
```

## 习题

??? question "习题 1：DDP、ZeRO-2 与 ZeRO-3 的显存与通信定量对比"

    某团队准备在 `16` 张 GPU 上使用 BF16 混合精度 + AdamW 从零训练一个 `13B`（$13 \times 10^9$）参数模型。请计算并回答：
    1. 在 DDP、ZeRO-2 与 ZeRO-3 三种策略下，每张卡的静态模型状态（权重 + 梯度 + 优化器状态）各占用多少 `GiB`？ZeRO-2 相比 DDP 省掉了多大比例的静态显存？
    2. 为什么 ZeRO-2 省下了如此大比例的静态显存，其每步集合通信总量却与 DDP 完全一致（均为约 $2\Psi$ 个 BF16 元素）？
    3. 若该 16 卡集群（2 机 × 8 卡）机间仅通过普通千兆/万兆以太网连接，而机内配有高速 NVLink，直接开启全局 `FULL_SHARD`（ZeRO-3）会出现什么现象，应改用哪一种分片策略？

    ??? note "参考解答"

        1. **单卡静态显存计算**（以 $1\text{ GiB} = 2^{30}$ 字节、$\Psi = 13 \times 10^9$ 计，1 份 $\Psi$ 的单字节体积约为 $12.107\text{ GiB}$）：
           - **DDP**：$16\Psi = 16 \times 12.107 \approx 193.72\text{ GiB/卡}$（权重 `24.21` + 梯度 `24.21` + 优化器 `145.29`）。
           - **ZeRO-2**：$2\Psi + \frac{14\Psi}{16} = 2.875\Psi \approx 34.81\text{ GiB/卡}$（权重 `24.21` + 梯度 `1.51` + 优化器 `9.08`）。相比 DDP 节省了 $1 - \frac{2.875}{16} = 82.0\%$ 的静态显存。
           - **ZeRO-3**：$\frac{16\Psi}{16} = 1\Psi \approx 12.11\text{ GiB/卡}$（权重 `1.51` + 梯度 `1.51` + 优化器 `9.08`），相比 DDP 节省 $93.75\%$。

        2. **为何 ZeRO-2 不增加总通信量**：
           DDP 的梯度 `AllReduce` 在底层本就是一次 `ReduceScatter`（通信量 $\frac{N-1}{N}\Psi$ 元素）接一次 `AllGather`（通信量 $\frac{N-1}{N}\Psi$ 元素），总计 $2\frac{N-1}{N}\Psi$。ZeRO-2 只是把这两半拆开并重新安排时机：反向传播时仅做前半段 `ReduceScatter`（使每卡只收留自己的 $1/N$ 归约梯度），在本地更新完自己负责的 $1/N$ 权重后，再做后半段 `AllGather` 广播更新后的权重。整个过程没有新增任何一次额外集合通信。

        3. **低速跨机网络下的表现与对策**：
           全局 `FULL_SHARD` 会导致每一层的前向和反向参数 `AllGather` 都跨越慢速机间以太网，GPU 计算单元绝大多数时间停在等待网络拉取权重上，吞吐严重退化。应改用 **`HYBRID_SHARD`（HSDP）**：机内 8 卡走 NVLink 执行 ZeRO-3 全分片（静态显存降至 $193.72 / 8 \approx 24.21\text{ GiB/卡}$），跨机之间只执行一步一次、易于在反向阶段重叠掩盖的 DDP 梯度归约，或者进一步加大微批次与梯度累积步数摊薄跨机通信频率。

??? question "习题 2：3D 混合并行拓扑设计与气泡率推演"

    某 64 卡集群由 8 台节点组成（每台 8 卡，机内 NVLink、跨机 InfiniBand），计划采用 3D 混合并行训练一个 `70B` 参数模型。拓扑设定为 `TP = 8, PP = 4, DP = 2`，单卡微批次大小 `micro_batch_size = 2`，梯度累积微批次数 `m = 16`，序列长度 `4096`。请回答：
    1. 该配置下每次优化器更新的全局批量大小是多少条序列、多少个词元？
    2. 为什么将 `TP = 8` 映射到单机内部、`PP = 4` 与 `DP = 2` 跨越节点，而不是反过来设 `TP = 4` 跨机、`PP = 8` 放机内？
    3. 若流水线采用 1F1B 调度，理论流水线气泡率是多少？相比同微批次数的 GPipe 调度，Stage 0 的峰值在途激活内存占用减少了多少倍？

    ??? note "参考解答"

        1. **全局批量大小**：
           - 全局样本数：$B_{\text{global}} = B_{\text{micro}} \times m \times N_{\text{DP}} = 2 \times 16 \times 2 = 64$ 条序列。
           - 每步全局词元数：$64 \times 4096 = 262{,}144$ 个词元（约 `262K` 词元/步）。
           （TP 与 PP 切分的是同一批样本的内部算子与层数，不倍增全局批量。）

        2. **拓扑映射理由**：
           `TP = 8` 需要在每一层 Transformer 的前向和反向中各触发 2 次处于计算关键路径上的阻塞式 `AllReduce`，对通信带宽与延迟极度敏感，必须装入单机 8 卡高速 NVLink 域内。相反，`PP = 4` 相邻阶段之间只需跨机做一次点对点边界激活 `Send/Recv`，总字节量小得多；`DP = 2` 的梯度同步则只在整个微批次队列尾部发生，极易通过后台流与反向计算重叠，两者都对跨机 InfiniBand 网络高度友好。

        3. **1F1B 气泡率与峰值激活节省**：
           - 理论气泡率：

            $$
            \text{Bubble} = \frac{p - 1}{m + p - 1} = \frac{4 - 1}{16 + 4 - 1} = \frac{3}{19} \approx 15.8\%
            $$

           - 峰值在途激活对比：GPipe 在 Stage 0 需要同时缓存全部 $m = 16$ 份微批次激活才能开始释放，而 1F1B 只需缓存 $\min(p, m) = 4$ 份即可进入稳态交替释放，Stage 0 峰值激活显存直接降为 GPipe 的 **$1/4$（减少 75%）**。

??? question "习题 3：动手实现 Ring-AllReduce 环形归约模拟"

    请用纯 Python 3.14 编写函数 `ring_allreduce_sum(rank_grads)`，模拟 $N = 4$ 个节点对长度为 $M = 8$ 的本地梯度向量执行标准两阶段 **Ring-AllReduce（先 $N-1$ 轮 `ReduceScatter`，再 $N-1$ 轮 `AllGather`）**：
    - 输入为 4 个节点的初始本地梯度列表；
    - 返回所有节点同步完成后的梯度列表，以及统计得到的**平均每张卡累计发送的标量元素数量**；
    - 验证所有节点最终结果是否与逐位全局求和完全一致，并核对单卡发送元素数是否等于理论公式 $2\frac{N-1}{N}M$。

    ??? note "参考解答"

        ```python
        def ring_allreduce_sum(rank_grads: list[list[float]]) -> tuple[list[list[float]], int]:
            n = len(rank_grads)
            m = len(rank_grads[0])
            chunk_size = m // n
            buffers = [
                [g[i * chunk_size : (i + 1) * chunk_size] for i in range(n)]
                for g in rank_grads
            ]
            total_sent = 0

            # 阶段 1: Reduce-Scatter (n - 1 轮环形发送并原地累加)
            for step in range(n - 1):
                in_flight = []
                for rank in range(n):
                    send_idx = (rank - step) % n
                    in_flight.append((rank, (rank + 1) % n, send_idx, list(buffers[rank][send_idx])))
                    total_sent += chunk_size
                for _, dst, idx, payload in in_flight:
                    buffers[dst][idx] = [a + b for a, b in zip(buffers[dst][idx], payload)]

            # 阶段 2: All-Gather (n - 1 轮环形覆写广播完整分片)
            for step in range(n - 1):
                in_flight = []
                for rank in range(n):
                    send_idx = (rank + 1 - step) % n
                    in_flight.append((rank, (rank + 1) % n, send_idx, list(buffers[rank][send_idx])))
                    total_sent += chunk_size
                for _, dst, idx, payload in in_flight:
                    buffers[dst][idx] = payload

            result = [[val for chunk in chunks for val in chunk] for chunks in buffers]
            return result, total_sent // n


        grads = [
            [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
            [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5],
            [2.0, 0.0, 1.0, 0.0, 2.0, 0.0, 1.0, 0.0],
            [-0.5, 0.5, -0.5, 0.5, -0.5, 0.5, -0.5, 0.5],
        ]
        expected = [sum(col) for col in zip(*grads)]
        synced, sent_per_rank = ring_allreduce_sum(grads)
        all_match = all(row == expected for row in synced)
        theory_sent = 2 * (len(grads) - 1) * len(grads[0]) // len(grads)
        print("参考全局和:", expected)
        print("Rank 0 结果:", synced[0])
        print(f"所有节点完全一致: {all_match}")
        print(f"单卡发送元素数={sent_per_rank} | 理论值 2*(N-1)/N*M={theory_sent}")
        ```

        输出：

        ```text
        参考全局和: [3.0, 4.0, 6.0, 8.0, 11.0, 12.0, 14.0, 16.0]
        Rank 0 结果: [3.0, 4.0, 6.0, 8.0, 11.0, 12.0, 14.0, 16.0]
        所有节点完全一致: True
        单卡发送元素数=12 | 理论值 2*(N-1)/N*M=12
        ```

        在 4 节点环形拓扑中，每节点每轮只发送 `8 / 4 = 2` 个元素，两阶段合计 $2 \times 3 = 6$ 轮共发送 `12` 个元素，精确等于 $2 \times \frac{3}{4} \times 8 = 12$。如果只需 ZeRO-2 的梯度分片归约，停在阶段 1 即可，单卡发送量减半为 `6` 个元素。

## 参考资料

- [ApXML：PyTorch FSDP 大模型分布式训练](https://apxml.com/zh/courses/distributed-training-pytorch-fsdp)
- [ApXML：如何构建大语言模型](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [Rajbhandari et al. (2020), *ZeRO: Memory Optimizations Toward Training Trillion Parameter Models*, SC20](https://arxiv.org/abs/1910.02054)
- [Shoeybi et al. (2019), *Megatron-LM: Training Multi-Billion Parameter Language Models Using Model Parallelism*](https://arxiv.org/abs/1909.08053)
- [Narayanan et al. (2021), *Efficient Large-Scale Language Model Training on GPU Clusters Using Megatron-LM*, SC21](https://arxiv.org/abs/2104.04473)
- [PyTorch 官方文档：Fully Sharded Data Parallel (FSDP) 与 Distributed Checkpoint](https://pytorch.org/docs/stable/fsdp.html)
