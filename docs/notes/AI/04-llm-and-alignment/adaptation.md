# 提示工程、指令微调与 LoRA / QLoRA

经过 [预训练](pretraining.md) 的基础模型习得了丰富的语言分布与世界知识，但它的默认行为是续写上文，而非按特定业务规则、输出契约或安全边界稳定作答。本文从定制选型边界出发，系统梳理提示工程与少样本提示、监督微调（SFT）的数据格式与损失掩码、全量微调的显存账单、PEFT 与 LoRA 的低秩数学原理、秩与缩放系数选择、训练后权重合并与多适配器部署、QLoRA 的 NF4 量化与双重量化机制，以及灾难性遗忘的防控策略。文中纯标准库示例均在 Python 3.14 下实测通过，微调代码模板基于 `transformers>=4.46`、`peft>=0.13` 与 `bitsandbytes>=0.44`。

## 模型定制的选型边界：提示、检索还是微调

面对一个表现不达标的大模型应用，最常见的工程误区是跳过错误归因，直接把全部问题丢给微调。事实上，三类失败对应的修法截然不同：

- **指令遵循与输出格式偏差**（例如漏掉 JSON 字段、混用日期格式、回复啰嗦）：先改输入侧，通过清晰的任务契约、反例边界、少样本提示（Few-shot）和受限结构化解码解决。
- **缺少私有或实时事实**（例如未拿到当日变更公告、不了解内部接口文档）：微调无法经济地维护高频变动事实，应交由 [检索增强生成（RAG）](retrieval.md) 或 [工具调用](agents.md) 在推理时动态注入证据。
- **输入信息已充分、业务规则长期稳定，但提示仍难以稳控或推理成本过高**（例如需要数百条示例才能勉强对齐风格、垂直领域术语密集、或希望把昂贵大模型的能力蒸馏到低延迟小模型上）：此时进入监督微调（SFT）与参数高效微调（PEFT）。

```mermaid
flowchart TD
    A["验证集表现不达标"] --> B{"失败源于缺少实时或私有事实？"}
    B -->|"是"| C["接入 RAG 检索或工具调用"]
    B -->|"否"| D{"明确提示、少样本与受限解码可稳定达标？"}
    D -->|"是"| E["保持提示工程，沉淀离线回归集"]
    D -->|"否"| F{"需要深度注入新知识且算力显存充裕？"}
    F -->|"是"| G["全量微调或继续预训练"]
    F -->|"否"| H["PEFT 微调 (LoRA / QLoRA)"]
```

下表总结了五种主流定制路径的成本与能力边界：

| 定制手段 | 改变对象 | 知识时效性 | 行为与风格塑形 | 推理额外开销 | 标注数据与显存门槛 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 零样本提示 | 单次输入提示 | 依赖底座截止日期 | 浅层约束 | 几乎为零 | 无需训练数据与训练显存 |
| 少样本提示 | 输入附带示例 | 依赖底座截止日期 | 中等，受上下文长度限制 | 每次请求重复支付示例词元费 | 几条至十余条精选样本 |
| RAG / 工具调用 | 运行时外部上下文 | 实时更新，可溯源 | 不直接改变模型默认习惯 | 检索延迟 + 证据上下文词元 | 需维护文档切分与检索索引 |
| PEFT（LoRA / QLoRA） | 少量低秩旁路权重 | 静态，适合稳定规则 | 强，可固化输出结构与领域范式 | 合并后**零延迟**；动态挂载极低 | 数百至数万条高质样本；单卡可训 |
| 全量微调（Full FT） | 模型全部参数 | 静态，适合大规模领域迁移 | 最强，可改写深层表示 | 无额外算子，但需独立保存全量权重 | 万级至百万级样本；多卡高显存 |

## 提示工程与少样本提示的工程边界

在动手收集微调数据前，先用提示工程在固定验证集上摸清当前底座的能力上限。高质量提示的核心不是堆砌修辞，而是写出无歧义的**任务契约**：

1. **明确输入范围与证据边界**：指明“仅依据给定上下文提取，无证据字段填 `null`”，明确拒答和缺失处理规则。
2. **锁定输出结构与类型**：给出字段名、枚举集合与格式约束（如 `YYYY-MM-DD`），在服务端配合 JSON Schema 受限解码与程序化校验（见 [大模型客户端、流式输出与结构化结果](../../Python/05-applications/03-ai-and-llm-development/01-llm-native-client.md)）。
3. **精选少样本示例（In-Context Learning）**：通常 2～5 个覆盖易混淆边界（如“计划时间”与“实际完成时间”、缺省值、歧义样本）的示例，效果远胜 20 个同质样本。示例过多不仅挤占上下文、放大延迟与账单，还会提高对示例排列顺序的敏感度。
4. **先建基准再改写**：任何提示改动都应在独立验证集上统计格式合法率与字段准确率，避免凭几条肉眼抽查产生错觉（详见 [大模型系统评估](evaluation.md)）。

## 监督微调（SFT）：数据构建与损失掩码

当提示工程撞上天花板或提示词元开销在百万级 QPS 下不可接受时，**监督微调（SFT，Supervised Fine-Tuning）**以预训练权重为起点，在高质量“指令—目标回复”样本对上继续最小化自回归交叉熵损失。

### 指令与对话数据格式

SFT 数据通常组织为两类结构：

- **单轮指令格式**：由 `instruction`（任务要求）、可选 `input`（具体待处理文本）与 `output`（期望回答）组成。
- **多轮对话格式**：由 `messages` 列表按 `system`、`user`、`assistant` 角色交替构成，训练前统一调用分词器的 `Chat Template` 拼接成带特殊角色边界标记（如 `<|im_start|>`、`<|im_end|>`）的完整词元序列（参见 [分词、嵌入与文本生成](tokens.md)）。

推理阶段必须使用与 SFT 训练**完全一致的对话模板和停止词元**；哪怕少一个换行符或错误替换角色标签，都会让微调模型在推理时迅速退化。

### 仅对回复计算损失（Response-only Loss Masking）

SFT 与预训练在损失计算上的核心区别在于**损失掩码**。如果对整条拼接序列（包含系统提示和用户提问）都计算交叉熵，模型会耗费梯度容量去拟合用户输入分布，而非专注产出高质量回复。工程标准做法是将非助手回复区间对应的标签全部替换为 PyTorch 交叉熵默认忽略索引 `-100`，**仅在助手输出词元及其结束符 `<EOS>` 上回传梯度**：

```text
词元序列: [<|user|>, 提取, 日期, :, 明天, 开会, <|assistant|>, {"date":, "T+1"}, <|eos|>]
监督标签: [   -100,  -100, -100, -100, -100, -100,        -100, {"date":, "T+1"}, <|eos|>]
                                                                ^^^^^^^^^^^^^^^^^^^^^^^^
                                                                    仅此区间参与损失计算
```

### 数据质量、多样性与防泄漏划分

多篇对齐与微调研究（如 LIMA）表明，SFT 阶段**数据质量与任务多样性远比单纯堆量更关键**。几千条经过严格人工复核、逻辑自洽、格式干净的样本，通常优于几十万条含噪声或重复套话的爬取数据。切分训练与验证集时必须按**源实体或原始文档分组划分**（参见 [模型验证与评估](../02-machine-learning/validation.md)）：如果同一份文档被改写五次后随机打散进训练集和验证集，验证分数会严重虚高，上线遇到新文档依然崩塌。

## 全量微调的显存与部署成本

**全量微调（Full Fine-Tuning）**在训练时放开模型的每一个参数，计算和显存开销随参数量 $N$ 线性膨胀。采用标准混合精度（BF16 前向/反向 + FP32 主权重 + AdamW 优化器）时，每个可训练参数占用的静态显存如下：

- BF16 模型权重：`2 Bytes`
- BF16 梯度：`2 Bytes`
- FP32 主权重备份（防止低精度吞噬微小更新）：`4 Bytes`
- FP32 AdamW 一阶矩 $m$ 与二阶矩 $v$：`4 + 4 = 8 Bytes`

静态状态合计高达 **16 Bytes / 参数**（尚未计入随批量大小、序列长度增长的中间激活值和 KV 临时缓存）。以 `7B` 模型为例，仅静态参数和优化器状态就消耗约 `104.3 GiB`，单张 80GB 数据中心卡都无法直接装载；对 `70B` 模型更是突破 `1 TiB`。此外，全量微调在生产部署中还有一个沉重负担：每定制一个下游业务，就要独立持久化并加载一份完整权重（`7B` 模型约 `14 GB`，`70B` 模型约 `140 GB`），难以支持多任务灵活切换。

## 参数高效微调（PEFT）与 LoRA 数学原理

**参数高效微调（PEFT，Parameter-Efficient Fine-Tuning）**冻结预训练底座的绝大多数参数，只引入极少量可训练模块来承载任务适配，在大幅压缩训练显存与存储体积的同时，尽量逼近全量微调效果。

主流 PEFT 路线可分为三类：

| PEFT 类别 | 代表方法 | 参数注入方式 | 推理额外延迟 | 核心特点与局限 |
| :--- | :--- | :--- | :--- | :--- |
| 串联适配器 | Adapter Tuning | 在注意力与 FFN 子层后串行插入瓶颈 MLP | **有**（加深串行层数） | 结构直观，但增加了前向算子数量与延迟 |
| 软提示类 | Prompt Tuning / Prefix Tuning / P-Tuning | 在输入嵌入或每层 K/V 前拼接可训练连续前缀向量 | 轻微（拉长序列） | 参数极少，但挤占有效上下文窗口，训练对初始化敏感 |
| 重参数化低秩 | **LoRA / DoRA** | 在线性层旁路并联低秩分解矩阵 $BA$ | **零**（可线性合并回原权重） | 工程性价比最高，支持多适配器热切换，当前主流 |

### 低内在秩假设与前向推导

Aghajanyan 等人的研究表明，预训练语言模型在适配下游任务时，有效优化子空间的**内在维度（Intrinsic Dimension）**远低于总参数量。Hu 等人（2022）据此提出 **LoRA（Low-Rank Adaptation）**：冻结预训练线性层权重 $W_0 \in \mathbb{R}^{d_{\text{out}} \times d_{\text{in}}}$，假设微调所需的权重增量 $\Delta W \in \mathbb{R}^{d_{\text{out}} \times d_{\text{in}}}$ 具有低秩结构（与 [向量、矩阵与 SVD](../01-math-and-data/vectors.md) 中的低秩近似思想一脉相承），用两个窄矩阵 $B \in \mathbb{R}^{d_{\text{out}} \times r}$ 与 $A \in \mathbb{R}^{r \times d_{\text{in}}}$ 的乘积对其进行参数化，其中秩 $r \ll \min(d_{\text{out}}, d_{\text{in}})$：

$$
\Delta W = B A, \qquad \operatorname{rank}(\Delta W) \le r
$$

为在调整秩 $r$ 时保持更新幅度的尺度稳定，引入常数缩放因子 $\alpha$，LoRA 层的完整前向传播写作：

$$
h = W_0 x + \frac{\alpha}{r} B (A x)
$$

```mermaid
flowchart LR
    X["输入 x (d_in)"] --> W0["冻结预训练权重 W0 (d_out x d_in)"]
    X --> A["可训练矩阵 A (r x d_in)"]
    A --> B["可训练矩阵 B (d_out x r)"]
    B --> S["标量缩放 alpha / r"]
    W0 --> ADD["逐元素相加 (+)"]
    S --> ADD
    ADD --> H["输出 h (d_out)"]
```

单个线性层的可训练参数量由全量的 $d_{\text{out}} d_{\text{in}}$ 骤降至 $r(d_{\text{out}} + d_{\text{in}})$。以 $4096 \times 4096$ 投影矩阵、$r = 8$ 为例，全量微调需更新 `16,777,216` 个参数，而 LoRA 只需更新 `8 * (4096 + 4096) = 65,536` 个参数，削减 `99.61%`；由于冻结的 $W_0$ 不需要梯度和 AdamW 矩估计，最吃显存的优化器状态几乎归零。

### 非对称初始化、秩 r 与缩放参数 α

- **非对称初始化**：$A$ 采用随机高斯分布或 Kaiming 均匀分布初始化，$B$ 初始化为**全零矩阵**。这样训练第 0 步时 $\Delta W = B A = 0$，保证初始输出与原预训练模型完全一致；反向传播第 1 步时，尽管 $\frac{\partial \mathcal{L}}{\partial A} \propto B^\top \nabla_h \mathcal{L} = 0$，但 $\frac{\partial \mathcal{L}}{\partial B} \propto (\nabla_h \mathcal{L})(Ax)^\top \neq 0$，立刻打破零对称，第 2 步起 $A$ 与 $B$ 同时获得非零梯度。若把 $A$ 和 $B$ 都设为零，两者梯度将永远停留在零点无法学习。
- **秩 $r$ 的选择**：指令格式对齐、风格迁移等任务通常取 `r = 8` 或 `16` 即可接近收敛；涉及复杂代码生成、多步数学推理或高密度领域术语时，可提升至 `r = 32 ~ 64`。秩并非越大越好，数据量不足时高秩更容易过拟合训练噪声。
- **缩放系数 $\alpha$ 与 rsLoRA**：有效增量系数为 $\alpha / r$，经验常设 $\alpha = r$（缩放比为 `1`）或 $\alpha = 2r$（缩放比为 `2`）。当 $r$ 很大（如 `64`、`128`）时，除以 $r$ 会把旁路梯度压得过小导致收敛缓慢，**rsLoRA（Rank-Stabilized LoRA）** 证明改用 $\alpha / \sqrt{r}$ 可在高秩区间维持更稳定的特征学习幅度。
- **挂载目标模块（Target Modules）**：早期做法只对注意力层的 `q_proj`、`v_proj` 添加 LoRA；QLoRA 等后续系统消融证明，同时挂载全部注意力投影与 FFN 线性层（`q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj`）能在极低额外显存下显著拉近与全量微调的性能差距。

### 权重合并与多适配器推理

由于矩阵乘法满足分配律，训练完成后可以将 LoRA 增量线性折叠回基础权重：

$$
W_{\text{merged}} = W_0 + \frac{\alpha}{r} B A
$$

合并后的模型结构与原始基础模型完全一致，推理时**零额外算子、零延迟增加**。另一方面，如果线上需要同时承载数十个垂直业务（如工单提取、SQL 生成、合规审校），也可以不合并底座，让推理引擎（如 vLLM、SGLang）在显存中只驻留一份冻结基础权重，按请求标签动态加载几十兆大小的 LoRA 适配器（Multi-LoRA Serving），极大提升单卡多租户利用率。

下面用 Python 3.14 标准库验证参数压缩比、非对称初始化在第 1 步打破零对称的梯度现象，以及训练后权重合并前后的数值等价性：

```python
import random


def matvec(mat: list[list[float]], vec: list[float]) -> list[float]:
    return [sum(w * v for w, v in zip(row, vec)) for row in mat]


def matmul(left: list[list[float]], right: list[list[float]]) -> list[list[float]]:
    cols = len(right[0])
    inner = len(right)
    return [
        [sum(left[i][k] * right[k][j] for k in range(inner)) for j in range(cols)]
        for i in range(len(left))
    ]


# 1. 参数压缩比统计 (4096 x 4096 线性层)
d_in = d_out = 4096
full_params = d_in * d_out
for r in [4, 8, 16, 32]:
    lora_params = r * (d_in + d_out)
    print(f"rank={r:2d} | LoRA 参数={lora_params:7,d} | 占全量比例={lora_params / full_params:.3%}")

# 2. 小尺寸矩阵演示非对称初始化、两步梯度更新与权重合并等价性
rng = random.Random(42)
rows, cols, rank, alpha = 4, 4, 2, 4.0
scale = alpha / rank

W0 = [[rng.gauss(0.0, 0.5) for _ in range(cols)] for _ in range(rows)]
A = [[rng.gauss(0.0, 0.2) for _ in range(cols)] for _ in range(rank)]
B = [[0.0 for _ in range(rank)] for _ in range(rows)]  # 零初始化保证起始增量 DeltaW = 0

x = [1.0, -0.5, 0.8, 0.3]
target = [0.5, -0.2, 0.4, 0.9]

base_out = matvec(W0, x)
init_out = [b + scale * d for b, d in zip(base_out, matvec(B, matvec(A, x)))]
init_diff = max(abs(u - v) for u, v in zip(base_out, init_out))
print(f"初始化时输出偏差 (应为 0): {init_diff:.1e}")

lr = 0.2
for step in range(1, 3):
    ax = matvec(A, x)
    cur_out = [b + scale * d for b, d in zip(base_out, matvec(B, ax))]
    err = [u - t for u, t in zip(cur_out, target)]
    bt_err = [sum(B[i][j] * err[i] for i in range(rows)) for j in range(rank)]

    grad_B = [[scale * err[i] * ax[j] for j in range(rank)] for i in range(rows)]
    grad_A = [[scale * bt_err[j] * x[k] for k in range(cols)] for j in range(rank)]

    for i in range(rows):
        for j in range(rank):
            B[i][j] -= lr * grad_B[i][j]
    for j in range(rank):
        for k in range(cols):
            A[j][k] -= lr * grad_A[j][k]

    loss = 0.5 * sum(e * e for e in err)
    norm_gA = sum(v * v for row in grad_A for v in row) ** 0.5
    norm_gB = sum(v * v for row in grad_B for v in row) ** 0.5
    print(f"训练步 {step} | 损失={loss:.4f} | ||grad_A||={norm_gA:.4f} | ||grad_B||={norm_gB:.4f}")

# 3. 训练结束后执行权重合并: W_merged = W0 + (alpha / r) * B @ A
delta_W = matmul(B, A)
W_merged = [
    [W0[i][j] + scale * delta_W[i][j] for j in range(cols)]
    for i in range(rows)
]

unmerged_out = [b + scale * d for b, d in zip(matvec(W0, x), matvec(B, matvec(A, x)))]
merged_out = matvec(W_merged, x)
merge_err = max(abs(u - v) for u, v in zip(unmerged_out, merged_out))
print("合并前输出:", [round(v, 4) for v in unmerged_out])
print("合并后输出:", [round(v, 4) for v in merged_out])
print(f"合并前后最大数值误差: {merge_err:.2e}")
```

输出：

```text
rank= 4 | LoRA 参数= 32,768 | 占全量比例=0.195%
rank= 8 | LoRA 参数= 65,536 | 占全量比例=0.391%
rank=16 | LoRA 参数=131,072 | 占全量比例=0.781%
rank=32 | LoRA 参数=262,144 | 占全量比例=1.562%
初始化时输出偏差 (应为 0): 0.0e+00
训练步 1 | 损失=0.8759 | ||grad_A||=0.0000 | ||grad_B||=0.6489
训练步 2 | 损失=0.7938 | ||grad_A||=0.4602 | ||grad_B||=0.6177
合并前输出: [0.0991, 0.3168, 0.1687, 0.0033]
合并后输出: [0.0991, 0.3168, 0.1687, 0.0033]
合并前后最大数值误差: 5.55e-17
```

## QLoRA：4-bit NF4 量化、双重量化与分页优化器

标准 LoRA 虽然将优化器状态压缩了近百倍，但 16-bit 冻结底座本身依然沉重：一个 `70B` 模型的 BF16 权重就占据约 `130 GiB`，单张 48GB 或 80GB 显卡根本装不下。**QLoRA（Quantized LoRA，Dettmers et al., 2023）**通过三项相互配合的底层技术，把百亿级微调显存又砍掉近四分之三，同时几乎保持 16-bit LoRA 的下游任务精度：

1. **4-bit NormalFloat（NF4）量化**：预训练神经网络权重经分块归一化到 $[-1, 1]$ 后近似服从零均值正态分布。常规均匀 INT4 在权重稀少的尾部区间浪费了过多量化格点，而 NF4 依据标准正态分布的分位数构造 `16` 个非均匀格点（包含精确的 `0`），使每个量化区间期望落入相等数量的权重（信息论意义上的最优分桶），从而显著降低量化重构误差。前向与反向计算时，冻结底座权重以 NF4 存储，在算子内部按块（常取 `blocksize = 64`）即时反量化回 **BF16 计算精度（Compute Dtype）**执行矩阵乘，梯度只回传并更新 BF16/FP32 的 LoRA 参数 $A, B$。
2. **双重量化（Double Quantization）**：分块量化每 64 个权重需要存储 1 个 FP32 缩放常数 $c_1$，均摊到每个参数占 `32 / 64 = 0.5 bit`。双重量化把这些一阶缩放常数自身再按 `256` 个为一组做一次 FP8 量化，仅每组保留 1 个 FP32 二阶常数 $c_2$，将元数据开销从 `0.5 bit/param` 压缩至：

$$
\frac{8}{64} + \frac{32}{64 \times 256} = 0.125 + 0.00195 \approx 0.127\ \text{bit/param}
$$

   对 `70B` 模型来说，仅双重量化一项就额外省下约 `3.2 GiB` 显存。
3. **分页优化器（Paged Optimizers）**：微调包含超长样本的微批次时，激活显存容易突发尖峰触发 OOM。QLoRA 借助 CUDA 统一内存机制，在显存紧张时将优化器状态自动分页换出至主机 CPU 内存，待参数更新阶段再按需换回，防止训练中断。

下面的 Python 3.14 代码定量对比 `7B` 与 `70B` 模型在全量微调、BF16 LoRA 与 QLoRA 下的静态显存分解：

```python
GIB = 1024**3


def estimate_static_vram_gib(
    total_params: float,
    mode: str,
    lora_ratio: float = 0.015,
    block_size: int = 64,
    double_block_size: int = 256,
) -> dict[str, float]:
    if mode == "full_bf16":
        base_bytes = total_params * 2.0
        quant_meta = 0.0
        trainable = total_params
        # BF16 梯度 (2B) + FP32 主权重 (4B) + FP32 AdamW m,v (8B) = 14B/param
        train_state = trainable * 14.0
    elif mode == "lora_bf16":
        base_bytes = total_params * 2.0
        quant_meta = 0.0
        trainable = total_params * lora_ratio
        # LoRA 可训练参数按 16B/param 估算 (含 FP32 主权重、梯度与 AdamW 矩状态)
        train_state = trainable * 16.0
    elif mode == "qlora_nf4":
        base_bytes = total_params * 0.5  # 4-bit NF4 = 0.5 Bytes/param
        bits_per_param_meta = (8.0 / block_size) + (32.0 / (block_size * double_block_size))
        quant_meta = total_params * (bits_per_param_meta / 8.0)
        trainable = total_params * lora_ratio
        train_state = trainable * 16.0
    else:
        raise ValueError(mode)

    total = base_bytes + quant_meta + train_state
    return {
        "base": base_bytes / GIB,
        "meta": quant_meta / GIB,
        "state": train_state / GIB,
        "total": total / GIB,
    }


for model_name, n_params in [("7B 模型", 7e9), ("70B 模型", 70e9)]:
    print(f"[{model_name}] 静态显存估算 (不含激活与 KV 缓存):")
    for label, mode in [
        ("全量微调 (BF16+AdamW)", "full_bf16"),
        ("LoRA (BF16 底座, 1.5% 可训)", "lora_bf16"),
        ("QLoRA (NF4+双重量化, 1.5% 可训)", "qlora_nf4"),
    ]:
        m = estimate_static_vram_gib(n_params, mode)
        print(
            f"  {label:30s} | 底座={m['base']:5.2f} GiB | 量化元数据={m['meta']:4.2f} GiB "
            f"| 训练状态={m['state']:6.2f} GiB | 合计={m['total']:6.2f} GiB"
        )
```

输出：

```text
[7B 模型] 静态显存估算 (不含激活与 KV 缓存):
  全量微调 (BF16+AdamW)              | 底座=13.04 GiB | 量化元数据=0.00 GiB | 训练状态= 91.27 GiB | 合计=104.31 GiB
  LoRA (BF16 底座, 1.5% 可训)        | 底座=13.04 GiB | 量化元数据=0.00 GiB | 训练状态=  1.56 GiB | 合计= 14.60 GiB
  QLoRA (NF4+双重量化, 1.5% 可训)      | 底座= 3.26 GiB | 量化元数据=0.10 GiB | 训练状态=  1.56 GiB | 合计=  4.93 GiB
[70B 模型] 静态显存估算 (不含激活与 KV 缓存):
  全量微调 (BF16+AdamW)              | 底座=130.39 GiB | 量化元数据=0.00 GiB | 训练状态=912.70 GiB | 合计=1043.08 GiB
  LoRA (BF16 底座, 1.5% 可训)        | 底座=130.39 GiB | 量化元数据=0.00 GiB | 训练状态= 15.65 GiB | 合计=146.03 GiB
  QLoRA (NF4+双重量化, 1.5% 可训)      | 底座=32.60 GiB | 量化元数据=1.03 GiB | 训练状态= 15.65 GiB | 合计= 49.28 GiB
```

结合梯度检查点（Gradient Checkpointing），`7B` QLoRA 在单张 12GB～16GB 消费级显卡即可微调，`70B` QLoRA 也能装入单张 80GB GPU。代价是每步反量化带来约 20%～40% 的吞吐下降，用少量时间换取显存门槛的大幅降低。

### 生态实践：Hugging Face PEFT 与 QLoRA 配置模板

以下现代 PyTorch / Hugging Face 参考代码依赖 `transformers>=4.46`、`peft>=0.13` 与 `bitsandbytes>=0.44`，展示 NF4 双重量化加载、全线性层 LoRA 注入与训练后安全合并流程：

```python
# 依赖环境: pip install "transformers>=4.46" "peft>=0.13" "bitsandbytes>=0.44" "torch>=2.2"
import torch
from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
from transformers import AutoModelForCausalLM, BitsAndBytesConfig

model_id = "Qwen/Qwen2.5-7B-Instruct"

# 1. 配置 4-bit NF4 + 双重量化 + BF16 计算精度
bnb_config = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_use_double_quant=True,
    bnb_4bit_compute_dtype=torch.bfloat16,
)

base_model = AutoModelForCausalLM.from_pretrained(
    model_id,
    quantization_config=bnb_config,
    device_map="auto",
)
# 开启梯度检查点并确保 LayerNorm / LM Head 处于稳定精度
base_model = prepare_model_for_kbit_training(base_model)

# 2. 对全部注意力与 FFN 线性投影注入 LoRA 旁路
lora_config = LoraConfig(
    r=16,
    lora_alpha=32,
    lora_dropout=0.05,
    bias="none",
    task_type="CAUSAL_LM",
    target_modules=[
        "q_proj", "k_proj", "v_proj", "o_proj",
        "gate_proj", "up_proj", "down_proj",
    ],
)
peft_model = get_peft_model(base_model, lora_config)
peft_model.print_trainable_parameters()

# ... 使用 SFTTrainer 或自定义循环完成训练后仅保存轻量化适配器 ...
adapter_dir = "./outputs/qwen25-7b-lora"
peft_model.save_pretrained(adapter_dir)

# 3. 生产合并：先以 BF16 全精度重新加载底座再合并，避免在 4-bit 权重上直接加和引入舍入误差
fp16_base = AutoModelForCausalLM.from_pretrained(
    model_id,
    torch_dtype=torch.bfloat16,
    device_map="cpu",
)
merged_model = PeftModel.from_pretrained(fp16_base, adapter_dir).merge_and_unload()
merged_model.save_pretrained("./outputs/qwen25-7b-merged")
```

> 生产部署执行 QLoRA 权重合并时，不要直接在 4-bit 量化后的底座上调用 `merge_and_unload()`；应先加载原始 BF16/FP16 底座再合并适配器，如需量化部署则对合并后的完整模型再执行推理期量化（如 AWQ / GPTQ / GGUF），减少两次量化叠加的精度损失。

## 灾难性遗忘与微调评估边界

微调最大的隐性风险是**灾难性遗忘（Catastrophic Forgetting）**：模型在狭窄的目标任务数据集上验证损失不断下降，但原本具备的通用指令遵循、常识问答、多轮对话或安全拒答能力却悄然退化——例如把原本能写代码的通用助手在 5000 条固定格式 JSON 抽取样本上训了 10 轮后，面对任意开放问题都机械输出 JSON 片段。

LoRA 因为冻结了底座权重并把参数变动限制在低秩子空间内，相比全量微调天然具有一定抗遗忘正则效应，但**绝非对遗忘免疫**。高学习率、过长训练轮数或极端单调的数据分布照样会让低秩旁路主导输出分布。

工程上稳定控制遗忘与过拟合通常组合以下措施：

- **通用数据回放（Data Replay）**：在垂直领域 SFT 数据中混入 `10% ~ 30%` 的高质量通用指令与拒答样本，在优化过程中锚定底座的通用能力分布。
- **区分全量与 LoRA 学习率量级**：全量微调所有权重协同移动，学习率必须非常保守（常见 `1e-5 ~ 2e-5`）；LoRA 仅更新少量从零起步的旁路参数，通常需要高一个数量级的学习率（常见 `1e-4 ~ 3e-4`），同时配以余弦退火、短预热（`3% ~ 5%`）与轻量 `lora_dropout = 0.05`。
- **严控 Epoch 与双向评估**：SFT 通常训练 `1 ~ 3` 轮即可观察验证集拐点。评估绝不能只看训练集 Loss 或单一目标任务分数，必须同步运行**目标业务测试集**与**通用能力保留集**（通用问答、推理、格式边界、安全拒答），确认目标提升的同时没有引发通用退步（系统评估框架见 [大模型系统评估](evaluation.md)）。

## 习题

??? question "习题 1：改写样本的数据划分与错误归因"

    某团队收集了 `100` 份线上业务工单，每份工单通过人工改写扩展为 `5` 种不同表述，共得到 `500` 条结构化 JSON 抽取样本。工程师将 `500` 条样本随机打散后按 `8:2` 划分为训练集与验证集，LoRA 微调后验证集字段完全匹配率达到 `98%`，但上线一周后对新工单的准确率跌至 `71%`，且频繁编造工单中并未提及的“预计完成时间”。

    1. 为什么离线验证集 `98%` 的高分严重失真？应如何重新划分数据集？
    2. 针对“编造缺失字段”这一问题，如何设计对照实验区分应当优化提示/数据构造还是扩大微调秩 $r$？

    ??? note "参考解答"

        1. **数据泄漏根因与正确划分**：
           同一份原始工单的 5 种改写共享完全相同的实体、数字和目标 JSON。随机打散切分会让同源工单同时落入训练集和验证集，模型靠背诵实体映射就能拿到 `98%` 的高分，并未真正学会泛化到未见工单。正确做法是执行**按原始工单 ID 分组划分（Group Split）**，确保同一工单的所有改写严格位于同一集合，并在测试集中单独留出未见业务类型、缺失时间字段和模糊措辞的边界样本。
        2. **定位缺失字段编造的对照实验**：
           扩大秩 $r$ 只会增强模型拟合训练分布的能力，如果训练集中绝大多数样本都包含“预计完成时间”非空值、缺少填 `null` 的负样本，提高 $r$ 反而会让模型更顽固地编造时间。应固定同一批不含泄漏的分组验证集，分别对比：
           - 原底座 + 显式缺失填 `null` 契约提示与负例 Few-shot；
           - 原 LoRA 配置，但在训练集中补充足够比例（如 20%～30%）的“无预计时间 → 输出 `null`”样本，并监控**缺失字段幻觉率**与**非空字段召回率**两项分项指标。

??? question "习题 2：LoRA 参数量手算与 QLoRA 双重量化位宽核算"

    设一个 `7B`（精确记为 `7.0 x 10^9`）参数的 32 层解码器模型，隐藏维度 `d_model = 4096`。

    1. 若仅对每层的 `q_proj` 与 `v_proj`（维度均为 `4096 x 4096`）施加秩 `r = 16` 的 LoRA，计算总可训练参数量及其占全模型参数的百分比。
    2. 结合分块大小 `blocksize = 64`、二阶缩放分块大小 `double_blocksize = 256`，推导 QLoRA 相比普通 4-bit 分块量化（FP32 缩放因子）每参数节省了多少 bit，以及最终平均每个底座权重占据约 `4.127 bit` 的计算由来。

    ??? note "参考解答"

        1. **LoRA 可训练参数量**：

            单个 `4096 x 4096` 投影层在 `r = 16` 下新增的参数为：

            $$
            r(d_{\text{in}} + d_{\text{out}}) = 16 \times (4096 + 4096) = 131{,}072
            $$

            共 32 层、每层 2 个模块（共 64 个投影层）：

            $$
            N_{\text{LoRA}} = 32 \times 2 \times 131{,}072 = 8{,}388{,}608 \approx 8.39\text{M}
            $$

            占 `7B` 总参数的比例为 $8.3886 \times 10^6 / (7 \times 10^9) \approx 0.120\%$。

        2. **QLoRA 双重量化位宽核算**：
           - **单次 4-bit 分块量化**：每个权重占 `4 bit`；每 `64` 个权重共享 1 个 FP32（`32 bit`）缩放常数，均摊 `32 / 64 = 0.500 bit/param`，合计 `4.500 bit/param`。
           - **启用双重量化**：每个一阶缩放常数改为 8-bit 存储（均摊 `8 / 64 = 0.125 bit/param`），再每 `256` 个一阶缩放常数（覆盖 `64 * 256 = 16,384` 个原始权重）共享 1 个 FP32 二阶缩放常数（均摊 `32 / 16384 ≈ 0.00195 bit/param`）。
           - **合计开销**：$4 + 0.125 + 0.00195 \approx 4.127\ \text{bit/param}$，相比单次分块量化每参数节省约 `0.373 bit`（对 7B 模型约省 `0.30 GiB`，对 70B 模型约省 `3.04 GiB`）。

??? question "习题 3：动手实测 NF4 与均匀 4-bit 在正态权重上的量化误差"

    使用纯 Python 3.14 生成 `6400` 个服从 $\mathcal{N}(0, 0.02^2)$ 的模拟预训练权重（随机种子 `2026`），按 `block_size = 64` 对每块执行 absmax 归一化后，分别映射到：
    1. $[-1, 1]$ 上等距分布的 `16` 个均匀 4-bit 格点；
    2. QLoRA 论文定义的 `16` 个 NF4 非均匀正态分位格点。

    再乘回块 absmax 还原权重，比较两种量化网格的均方误差（MSE）、均方根误差（RMSE）与最大绝对误差，并解释为何 NF4 整体 MSE 更低但最大绝对误差反而偏大。

    ??? note "参考解答"

        ```python
        import math
        import random

        # QLoRA (Dettmers et al., 2023) 标准 4-bit NormalFloat 的 16 个非均匀分位格点
        NF4_LEVELS = [
            -1.0,
            -0.6961928009986877,
            -0.5250730514526367,
            -0.39491748809814453,
            -0.28444138169288635,
            -0.18477343022823334,
            -0.09105003625154495,
            0.0,
            0.07958029955625534,
            0.16093020141124725,
            0.24611230194568634,
            0.33791524171829224,
            0.44070982933044434,
            0.5626170039176941,
            0.7229568362236023,
            1.0,
        ]
        UNIFORM4_LEVELS = [-1.0 + 2.0 * i / 15.0 for i in range(16)]


        def quantize_dequantize_blocks(
            weights: list[float], levels: list[float], block_size: int = 64
        ) -> list[float]:
            recovered: list[float] = []
            for start in range(0, len(weights), block_size):
                block = weights[start : start + block_size]
                absmax = max(abs(w) for w in block) or 1.0
                for w in block:
                    norm_w = w / absmax
                    nearest = min(levels, key=lambda q: abs(norm_w - q))
                    recovered.append(nearest * absmax)
            return recovered


        rng = random.Random(2026)
        weights = [rng.gauss(0.0, 0.02) for _ in range(6400)]

        for name, grid in [("均匀 4-bit", UNIFORM4_LEVELS), ("NF4 分位格点", NF4_LEVELS)]:
            recon = quantize_dequantize_blocks(weights, grid, block_size=64)
            errs = [abs(w - r) for w, r in zip(weights, recon)]
            mse = sum(e * e for e in errs) / len(errs)
            rmse = math.sqrt(mse)
            print(f"{name:10s} | MSE={mse:.3e} | RMSE={rmse:.4e} | 最大误差={max(errs):.4e}")
        ```

        输出：

        ```text
        均匀 4-bit   | MSE=4.015e-06 | RMSE=2.0036e-03 | 最大误差=4.9837e-03
        NF4 分位格点   | MSE=3.349e-06 | RMSE=1.8300e-03 | 最大误差=8.0758e-03
        ```

        NF4 将整体均方误差从 `4.015e-06` 压低至 `3.349e-06`（下降约 `16.6%`），原因在于正态权重高度集中在零附近，NF4 把更密集的格点（间距约 `0.08 ~ 0.10`）分配在中心高概率区域，大幅减少了绝大多数权重的舍入误差。相应的代价是稀疏尾部区间（如 `0.723` 到 `1.0` 之间）格点间距更宽，使得落在该区间的个别大权重绝对误差略大于均匀量化；而在块级 absmax 归一化下，这类极端点占比极低，整体重构信噪比显著占优。

## 参考资料

- [ApXML：大语言模型微调入门](https://apxml.com/zh/courses/introduction-to-llm-fine-tuning)
- [ApXML：进阶 LoRA 与 PEFT 方法：大型语言模型微调](https://apxml.com/zh/courses/lora-peft-efficient-llm-training)
- [Hu et al. (2022), *LoRA: Low-Rank Adaptation of Large Language Models*, ICLR](https://arxiv.org/abs/2106.09685)
- [Dettmers et al. (2023), *QLoRA: Efficient Finetuning of Quantized LLMs*, NeurIPS](https://arxiv.org/abs/2305.14314)
- [Hugging Face PEFT 官方文档：LoRA Conceptual Guide](https://huggingface.co/docs/peft/en/conceptual_guides/lora)
