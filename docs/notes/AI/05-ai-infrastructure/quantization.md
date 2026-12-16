# 模型量化与压缩技术

本文系统梳理大语言模型的量化原理与压缩工程：涵盖对称与非对称均匀量化的数学公式、量化粒度（Per-Tensor / Per-Channel / Per-Group）与元数据摊销、训练后量化（PTQ）与 LLM 系统性激活离群值问题、GPTQ / AWQ / SmoothQuant 三大进阶算法机制、量化感知训练（QAT）与直通估计器（STE）、GGUF 与 GPU 生态工具格式，以及剪枝与知识蒸馏概览。文中纯标准库示例均在 Python 3.14 下实测通过，生态工具配置示例标注所需依赖环境。

## 为什么需要模型压缩与量化

如 [显存计算、吞吐延迟与硬件规划](vram-and-hardware.md) 所示，大语言模型推理面临两道硬约束：**显存容量上限**决定模型能不能装进显卡，**显存带宽上限**决定自回归解码（Decode）阶段能吐多快。以 `70B` 模型为例，BF16 权重占 `131 GiB` 以上，需要多张数据中心 GPU 才能放下；在单并发解码时，GPU 计算单元绝大多数时间都在等待 HBM 搬运权重，把权重压缩到 INT4 可直接把显存占用与解码权重读取量同时削减至接近原来的 `1/4`。

量化（Quantization）是将高精度浮点表示（FP32 / BF16 / FP16）映射到更低位宽离散表示（FP8 / INT8 / INT4 / NF4）的技术。工程中按“压缩对象”与“计算路径”分为两类常见配置：

| 量化模式 | 典型写法 | 权重精度 | 激活与计算精度 | 核心收益与适用场景 |
| :--- | :--- | :---: | :---: | :--- |
| **仅权重量化（Weight-Only）** | W4A16、W8A16 | INT4 / NF4 / INT8 | 推理时片上反量化回 FP16 / BF16 计算 | 大幅降低显存容量，在带宽受限的小批量 Decode 阶段获得 `2x ~ 3.8x` 提速；不加速 Compute-Bound 的 Prefill |
| **权重与激活联合量化** | W8A8（INT8 / FP8）、W4A4 | INT8 / FP8 / INT4 | 激活同步量化，调用原生低精度 Tensor Core GEMM | 同时加速 Prefill 与大批量 Decode；需重点解决激活离群值问题（FP8 在 Hopper/Ada 架构上动态范围更友好） |
| **非均匀分位点量化** | NF4（NormalFloat 4） | 4-bit 查找表 | 查表反量化回 BF16 | 假设预训练权重服从零均值正态分布，按等概率分位点分配 16 个离散刻度，广泛用于 QLoRA（见 [微调与适配](../04-llm-and-alignment/adaptation.md)） |

## 均匀量化数学原理与粒度选择

硬件最容易高效加速的是**均匀线性量化（Uniform Affine Quantization）**，它用一对标量参数——**缩放因子（Scale，$s > 0$）**与**零点偏移（Zero-Point，$z \in \mathbb{Z}$）**——在实数与定点数之间建立线性映射。

### 非对称量化与对称量化公式

设目标为 $b$ 比特整数，可表示离散区间为 $[q_{\min}, q_{\max}]$。

1. **非对称量化（Asymmetric Quantization）**：直接对齐张量的真实最小/最大值 $[r_{\min}, r_{\max}]$，通常映射到无符号整数 $[0, 2^b - 1]$（如 UINT4 为 $[0, 15]$）或有符号整数 $[-2^{b-1}, 2^{b-1}-1]$：

$$
s = \frac{r_{\max} - r_{\min}}{q_{\max} - q_{\min}}, \qquad
z = \text{clamp}\!\left(\text{round}\!\left(q_{\min} - \frac{r_{\min}}{s}\right),\; q_{\min},\; q_{\max}\right)
$$

量化（Quantize）与反量化（Dequantize）分别为：

$$
q = \text{clamp}\!\left(\text{round}\!\left(\frac{r}{s}\right) + z,\; q_{\min},\; q_{\max}\right), \qquad
\hat{r} = s \cdot (q - z)
$$

非对称量化能够把全部 $2^b$ 个刻度铺满非对称分布（例如 ReLU 之后全非负的激活张量），避免浪费一半负数编码空间。代价是在执行整数矩阵乘 $(q_w - z_w)(q_x - z_x)$ 时会展开出额外的零点交叉修正项。

2. **对称量化（Symmetric Quantization）**：强制固定零点 $z = 0$，以最大绝对值 $\alpha = \max(|r_{\min}|, |r_{\max}|)$ 为界，将 $[-\alpha, \alpha]$ 映射到对称整数区间 $[-q_{\max}, q_{\max}]$（通常取 $q_{\max} = 2^{b-1} - 1$，例如 INT8 取 `[-127, 127]`、INT4 取 `[-7, 7]`，舍弃一个极小负值以保证严格对称）：

$$
s = \frac{\alpha}{q_{\max}}, \qquad
q = \text{clamp}\!\left(\text{round}\!\left(\frac{r}{s}\right),\; -q_{\max},\; q_{\max}\right), \qquad
\hat{r} = s \cdot q
$$

对称量化在矩阵乘时直接简化为 $s_w s_x \sum_k q_{w,k} q_{x,k}$，硬件算子最简洁，适合近似零中心对称的权重分布。

### 量化粒度与元数据摊销

决定一套 $(s, z)$ 参数共享范围的划分方式称为**量化粒度（Granularity）**。粒度越粗，附加存储越少，但越容易被单个极大值撑大全局步长 $s$、挤碎其他普通元素的表示精度：

| 量化粒度 | 共享 $(s, z)$ 的范围 | 抗局部异常值能力 | 元数据存储开销 | 典型应用 |
| :--- | :--- | :--- | :--- | :--- |
| **Per-Tensor（逐张量）** | 整个权重或激活矩阵共用一对 | 弱；单点极值拖垮全矩阵 | 可忽略 | 早期 CNN INT8 量化、硬件极简路径 |
| **Per-Channel / Per-Token** | 权重按每个输出通道独立量化；激活按每个词元独立量化 | 中强；隔离跨通道或跨词元尺度差异 | 极低（每行 1 个 FP16） | W8A8 INT8/FP8 线性层标准配置 |
| **Per-Group（逐分组）** | 将权重每行切成固定长度小组（如 `g = 128` 或 `64`）分别量化 | 强；将异常权重影响局限在单个小组内 | 需摊销计算（约 `3% ~ 6%`） | **W4A16 4-bit 量化（GPTQ / AWQ / GGUF）标配** |

分组量化的真实有效位宽等于原始比特加上缩放参数的每元素摊销。例如 INT4 非对称分组量化，组大小 $g = 128$，每组存 1 个 FP16 缩放因子（`16 bit`）与 1 个 UINT4 零点（`4 bit`），真实平均位宽为：

$$
b_{\text{eff}} = 4 + \frac{16 + 4}{128} \approx 4.156\ \text{bit/param}
$$

若将组大小缩小到 $g = 32$，精度会进一步提升，但平均位宽会涨至 $4 + 20/32 = 4.625\ \text{bit/param}$。

下面用纯 Python 3.14 演示 4-bit 对称/非对称量化在非负激活上的误差差距，以及 Per-Tensor、Per-Channel、Per-Group 在含异常权重矩阵上的精度差距：

```python
import random


def quantize_sym(vals: list[float], bits: int = 4) -> list[float]:
    qmax = (1 << (bits - 1)) - 1
    alpha = max((abs(v) for v in vals), default=0.0)
    if alpha == 0.0:
        return [0.0] * len(vals)
    scale = alpha / qmax
    return [max(-qmax, min(qmax, round(v / scale))) * scale for v in vals]


def quantize_asym(vals: list[float], bits: int = 4) -> list[float]:
    qmin, qmax = 0, (1 << bits) - 1
    vmin, vmax = min(vals), max(vals)
    if vmax == vmin:
        return [vmin] * len(vals)
    scale = (vmax - vmin) / (qmax - qmin)
    zp = max(qmin, min(qmax, round(qmin - vmin / scale)))
    return [(max(qmin, min(qmax, round(v / scale) + zp)) - zp) * scale for v in vals]


def mse(a: list[float], b: list[float]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True)) / len(a)


# 1) 非负分布（模拟 ReLU 后激活）：对比 4-bit 对称与非对称量化
rng = random.Random(7)
relu_act = [max(0.0, rng.gauss(0.8, 0.5)) for _ in range(128)]
print(
    f"ReLU 非负激活 (4-bit) | 对称 MSE={mse(relu_act, quantize_sym(relu_act, 4)):.6f} "
    f"| 非对称 MSE={mse(relu_act, quantize_asym(relu_act, 4)):.6f}"
)

# 2) 含单个异常大幅值权重的 4x64 矩阵：对比三种量化粒度
rows, cols = 4, 64
W = []
for r in range(rows):
    row = [rng.gauss(0.0, 0.15) for _ in range(cols)]
    if r == 0:
        row[0] = 3.5  # 单个大幅值权重，检验不同粒度的抗污染能力
    W.append(row)

flat_W = [v for row in W for v in row]
per_tensor = quantize_sym(flat_W, 4)
per_channel = [v for row in W for v in quantize_sym(row, 4)]
per_group = [
    v
    for row in W
    for i in range(0, cols, 16)
    for v in quantize_sym(row[i : i + 16], 4)
]
print(
    f"含离群权重矩阵 (4-bit 对称) | Per-Tensor MSE={mse(flat_W, per_tensor):.6f} "
    f"| Per-Channel MSE={mse(flat_W, per_channel):.6f} "
    f"| Per-Group(16) MSE={mse(flat_W, per_group):.6f}"
)
```

输出：

```text
ReLU 非负激活 (4-bit) | 对称 MSE=0.004713 | 非对称 MSE=0.000947
含离群权重矩阵 (4-bit 对称) | Per-Tensor MSE=0.016973 | Per-Channel MSE=0.003497 | Per-Group(16) MSE=0.000822
```

在全非负激活上，非对称量化因充分利用了全部 `16` 个刻度，MSE 比对称量化降低近 `5` 倍；而在含单点异常值的权重矩阵上，从 `Per-Tensor` 细化到 `Per-Group(16)` 后，异常值只影响其所在的 `16` 元素小组，全矩阵重构误差骤降超过 `20` 倍。

## PTQ、校准数据与 LLM 激活离群值难题

**训练后量化（Post-Training Quantization，PTQ）**直接作用于已训练好的全精度权重，不需要反向传播与庞大训练集群，是大语言模型最主流的压缩路径。

### 校准策略与静态/动态量化

- **直接取整（RTN，Round-To-Nearest）**：仅按权重自身的最小/最大值或截断百分位求 $(s, z)$ 并取整，无需校准数据，但在 4-bit 下往往造成明显的困惑度上升与推理能力下降。
- **校准数据（Calibration Dataset）**：进阶 PTQ 抽取 `128 ~ 512` 条有代表性的输入序列跑一次前向传播，收集每层的输入激活统计量或海森近似，用来优化量化截断阈值（如最小化 MSE 或 KL 散度）或计算通道补偿。校准数据的领域与语种必须覆盖目标部署流量，用纯英文维基百科校准中文代码模型往往导致下游垂直表现失真。
- **静态量化 vs 动态量化**：静态量化在离线校准阶段就把激活的缩放因子写死，推理零统计开销，但一旦线上输入幅值超出校准分布就可能剧烈截断；**动态量化（Dynamic Quantization）**在推理现场按每个词元（Per-Token）实时扫描激活最大值算缩放因子，抗分布偏移能力远强于静态量化，在现代 W8A8/FP8 推理中更常用。

### 系统性激活离群值（Emergent Outliers）

直接把传统视觉网络的 PTQ 套用到大语言模型上之所以频频失败，根源在于 Transformer 参数规模突破约 `6.7B` 后涌现的一类独特结构现象——**系统性激活离群值**。

在大型语言模型几乎每一层的输入激活矩阵 $X \in \mathbb{R}^{T \times d_{\text{in}}}$ 中，极少数固定特征列（约 `0.1% ~ 1%` 的通道）会在所有词元上持续出现幅值高达普通通道 `20 ~ 100` 倍的极大值，而权重矩阵 $W$ 本身的分布则相对平坦均匀。这带来两个截然不同但同样棘手的后果：

1. **对激活量化（W8A8）的毁灭打击**：如果对激活矩阵直接做 Per-Tensor 或 Per-Token INT8 量化，缩放因子会被那几个离群通道撑大几十倍，其余 `99%` 正常特征被压到极窄的几个整数刻度甚至全部归零，生成质量瞬间崩塌。早期 `LLM.int8()` 采用“将幅值超过阈值的离群特征列拆出单独走 FP16 矩阵乘、其余走 INT8”的混合分解方案保住精度，但引入了显著的拆分与同步开销。
2. **对低比特权重量化（W4A16）的隐性放大**：即便激活保持 FP16 不量化，线性层计算 $Y = X W^\top$ 时，与高幅值激活通道 $X_{:,j}$ 相乘的那一小撮权重 $W_{:,j}$ 一旦产生微小舍入误差 $\Delta W_{:,j}$，其误差就会被巨大的 $X_{:,j}$ 放大数十倍并直接污染整层输出。

## 进阶 PTQ 算法：GPTQ、AWQ 与 SmoothQuant

围绕上述激活离群值与输出重构误差，社区发展出三条代表性技术路线，分别应对 W4A16 权重量化与 W8A8 全量化场景：

```mermaid
flowchart TD
    Root["线性层量化难题: Y = X W^T 存在激活离群通道"] --> W4["Weight-Only 低比特 (W4A16 / W3A16)"]
    Root --> W8["Weight + Activation 联合量化 (W8A8 INT8)"]
    W4 --> GPTQ["GPTQ: 利用二阶海森 H = 2 X^T X 将已量化列误差补偿到剩余未量化列"]
    W4 --> AWQ["AWQ: 识别高激活显著权重列，等价放大权重并缩小激活以降低相对误差"]
    W8 --> SQ["SmoothQuant: 按通道缩放把激活离群尖峰等价迁移到权重，双端平稳入 INT8"]
```

### GPTQ：基于二阶海森矩阵的逐列误差补偿

GPTQ（Frantar et al., 2023）不以“每个权重自身误差最小”为目标，而是直接以**每层线性输出的重构误差最小**为优化目标：

$$
\arg\min_{\hat{W}} \; \|X W^\top - X \hat{W}^\top\|_2^2
$$

该二次目标函数关于权重行的海森矩阵为 $H = 2 X^\top X$（实际计算加阻尼项 $\lambda I$ 确保可逆）。当算法把第 $q$ 列权重 $w_q$ 量化为 $\hat{w}_q$ 产生误差 $(w_q - \hat{w}_q)$ 时，根据二阶泰勒展开与拉格朗日最优解（源自 Optimal Brain Quantization），可以将该列误差通过逆海森矩阵 $H^{-1}$ 按最优比例分摊到**尚未量化的后续列**上，抵消对层输出的影响：

$$
\Delta W_{:, >q} = -\frac{w_q - \hat{w}_q}{[H^{-1}]_{qq}} \cdot (H^{-1})_{q, >q}
$$

原始 OBQ 每次贪心挑最小误差列并重算逆海森，对百亿参数模型需要数周。GPTQ 引入三项工程化改造把量化耗时压缩到小时级：一是改为所有行共享同一固定列顺序（可选按对角海森 $H_{ii}$ 降序排列的 `actorder=True` 优先量化重要通道），整层只需维护一份 $H^{-1}$；二是以 `128` 列为一块做**延迟批量更新（Lazy Batch Updates）**提升 GPU 矩阵乘利用率；三是用 **Cholesky 分解**一次算出稳定逆因子避免反复秩一更新累积数值误差。

### AWQ：激活感知的等价通道缩放保护

AWQ（Lin et al., 2024）抓住了另一条更轻量的规律：只要保住与最大激活通道相乘的那 `0.1% ~ 1%` **显著权重（Salient Weights）**，整层 4-bit 量化困惑度就能逼近 FP16。但把这 1% 权重单独存成混合精度 FP16 对硬件访存极不友好。

AWQ 提出一种零混合精度的**等价通道缩放变换**：对输入通道 $j$ 引入缩放系数 $s_j > 1$，先将显著通道权重乘以 $s_j$，再将对应输入激活除以 $s_j$ 保持全精度乘积不变：

$$
Y = X W^\top = \big(X \operatorname{diag}(s)^{-1}\big)\big(\operatorname{diag}(s) W^\top\big)
$$

为什么放大显著权重反而能减小它的量化误差？考虑某个分组内，该组的量化步长 $\Delta$ 由组内最大绝对权重决定。将显著通道权重 $w_j$ 放大 $s_j > 1$ 倍后，只要 $s_j$ 适中使新步长 $\Delta'$ 增幅远小于 $s_j$（甚至 $\Delta' \approx \Delta$），反量化并乘回缩放后的激活 $x_j / s_j$ 得到的输出误差为：

$$
Q(w_j s_j) \cdot \frac{x_j}{s_j} - w_j x_j
= \text{Err}\big(w_j s_j\big) \cdot \frac{x_j}{s_j}
\propto \frac{\Delta'}{s_j} \cdot x_j
$$

显著通道的相对量化误差被直接缩小了接近 $s_j$ 倍。为避免 $s_j$ 过大反过来撑大整个分组的步长 $\Delta'$ 而伤害同组普通权重，AWQ 按输入通道激活平均绝对值构造单参数缩放族 $s_j = \big(\text{mean}(|X_{:,j}|)\big)^\alpha$，仅在 $\alpha \in [0, 1]$ 区间做极快的网格搜索，选出最小化 $\|Q(W \operatorname{diag}(s)) (\operatorname{diag}(s)^{-1} X^\top) - W X^\top\|_2$ 的最优 $\alpha$。推理时，$\operatorname{diag}(s)^{-1}$ 往往可直接融合进前一层 RMSNorm/LayerNorm 的权重参数中，**几乎零额外推理开销**；而且由于不针对校准集逐权重做二阶反向拟合，AWQ 通常比 GPTQ 更不易对校准数据过拟合。

### SmoothQuant：将激活量化难度平滑迁移至权重

与主攻 W4A16 的 GPTQ/AWQ 不同，SmoothQuant（Xiao et al., 2023）瞄准的是 **W8A8 全 INT8 量化**——要让激活和权重一起进 INT8 Tensor Core，必须先把激活的离群尖峰压下来。

SmoothQuant 使用与 AWQ 形式对称、但**缩放方向相反**的等价变换：对激活离群严重的通道 $j$，用平滑因子 $s_j > 1$ **除以激活以削平尖峰、乘以权重以承接动态范围**：

$$
Y = \big(X \operatorname{diag}(s)^{-1}\big)\big(\operatorname{diag}(s) W^\top\big) = \hat{X} \hat{W}^\top, \qquad
s_j = \frac{\max(|X_{:,j}|)^\alpha}{\max(|W_{:,j}|)^{1 - \alpha}}
$$

超参数 $\alpha \in (0, 1)$ 控制迁移比例（对主流 LLM 通常取 $\alpha = 0.5$，在激活与权重之间均分动态范围）。变换后，原本极其尖锐的激活分布变得平滑，原本非常平坦的权重仅轻微展宽，双方都能以极低误差落入 Per-Token / Per-Channel INT8 量化网格，并且 $\operatorname{diag}(s)^{-1}$ 同样可以离线合并到前置归一化层权重中。

### 三大算法同场实测与对比

下面用纯 Python 3.14 构造一个带有典型相关结构与固定离群通道的线性层，在同一批输入上直观对比 **RTN、GPTQ、AWQ（W4A16）** 以及 **朴素 W8A8 vs SmoothQuant（W8A8）** 的输出相对 L2 误差：

```python
import math
import random


def quantize_sym(vals: list[float], bits: int = 4) -> list[float]:
    qmax = (1 << (bits - 1)) - 1
    alpha = max((abs(v) for v in vals), default=0.0)
    if alpha == 0.0:
        return [0.0] * len(vals)
    scale = alpha / qmax
    return [max(-qmax, min(qmax, round(v / scale))) * scale for v in vals]


def invert_matrix(mat: list[list[float]]) -> list[list[float]]:
    """高斯-约旦消元求对称正定矩阵逆。"""
    n = len(mat)
    aug = [row[:] + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(mat)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        aug[col], aug[pivot] = aug[pivot], aug[col]
        diag = aug[col][col]
        aug[col] = [v / diag for v in aug[col]]
        for r in range(n):
            if r != col:
                factor = aug[r][col]
                aug[r] = [aug[r][k] - factor * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]


rng = random.Random(42)
batch, in_dim, out_dim = 64, 24, 8

# 构造带有通道相关性与固定高幅值离群通道的激活矩阵 X (batch x in_dim)
X = []
for _ in range(batch):
    z = [rng.gauss(0.0, 0.45) for _ in range(in_dim)]
    shared_a = rng.gauss(0.0, 1.0)
    shared_b = rng.gauss(0.0, 1.0)
    row = [0.7 * z[j] + 0.3 * z[(j + 1) % in_dim] for j in range(in_dim)]
    row[0] = 12.0 * shared_a + rng.gauss(0.0, 0.8)
    row[1] = 11.0 * shared_b + rng.gauss(0.0, 0.8)
    row[2] = 6.0 * shared_a + rng.gauss(0.0, 0.5)
    row[3] = 5.5 * shared_b + rng.gauss(0.0, 0.5)
    X.append(row)

W_lin = [[rng.gauss(0.0, 0.25) for _ in range(in_dim)] for _ in range(out_dim)]


def matmul_xt(X_mat: list[list[float]], W_mat: list[list[float]]) -> list[list[float]]:
    return [[sum(x[j] * w[j] for j in range(len(x))) for w in W_mat] for x in X_mat]


def mat_rel_l2(ref: list[list[float]], est: list[list[float]]) -> float:
    err_sq = sum((a - b) ** 2 for r1, r2 in zip(ref, est) for a, b in zip(r1, r2))
    ref_sq = sum(a ** 2 for r1 in ref for a in r1)
    return math.sqrt(err_sq / ref_sq)


Y_fp = matmul_xt(X, W_lin)

# 1) 朴素 RTN (W4A16)
W_rtn = [quantize_sym(row, bits=4) for row in W_lin]
err_rtn = mat_rel_l2(Y_fp, matmul_xt(X, W_rtn))

# 2) GPTQ (W4A16): 二阶海森 H = 2 * X^T X + damp*I 逐列量化与误差补偿
H = [
    [2.0 * sum(X[b][i] * X[b][j] for b in range(batch)) for j in range(in_dim)]
    for i in range(in_dim)
]
damp = 0.01 * (sum(H[i][i] for i in range(in_dim)) / in_dim)
for i in range(in_dim):
    H[i][i] += damp
H_inv = invert_matrix(H)

W_gptq = []
for row in W_lin:
    qmax = 7
    scale = max(abs(v) for v in row) / qmax
    w = row[:]
    q_row = [0.0] * in_dim
    for col in range(in_dim):
        w_q = max(-qmax, min(qmax, round(w[col] / scale))) * scale
        q_row[col] = w_q
        err_col = (w[col] - w_q) / H_inv[col][col]
        for j in range(col + 1, in_dim):
            w[j] -= err_col * H_inv[col][j]
    W_gptq.append(q_row)
err_gptq = mat_rel_l2(Y_fp, matmul_xt(X, W_gptq))

# 3) AWQ (W4A16): 网格搜索 alpha 放大显著权重、缩小对应激活
act_mean_abs = [sum(abs(X[b][j]) for b in range(batch)) / batch for j in range(in_dim)]
best_alpha, err_awq = 0.0, float("inf")
for step in range(21):
    alpha = step * 0.05
    scales = [max(a, 1e-6) ** alpha for a in act_mean_abs]
    W_scaled_q = [quantize_sym([w[j] * scales[j] for j in range(in_dim)], bits=4) for w in W_lin]
    X_scaled = [[x[j] / scales[j] for j in range(in_dim)] for x in X]
    err = mat_rel_l2(Y_fp, matmul_xt(X_scaled, W_scaled_q))
    if err < err_awq:
        err_awq, best_alpha = err, alpha

print(f"W4A16 相对 L2 输出误差 | RTN={err_rtn:.4f} | GPTQ={err_gptq:.4f} | AWQ(alpha={best_alpha:.2f})={err_awq:.4f}")

# 4) W8A8: 朴素 Per-Token/Per-Channel W8A8 vs SmoothQuant (alpha=0.5)
X_q_naive = [quantize_sym(row, bits=8) for row in X]
W_q_naive = [quantize_sym(row, bits=8) for row in W_lin]
err_w8a8 = mat_rel_l2(Y_fp, matmul_xt(X_q_naive, W_q_naive))

act_max_abs = [max(abs(X[b][j]) for b in range(batch)) for j in range(in_dim)]
w_max_abs = [max(abs(W_lin[o][j]) for o in range(out_dim)) for j in range(in_dim)]
sq_scales = [(act_max_abs[j] ** 0.5) / (max(w_max_abs[j], 1e-6) ** 0.5) for j in range(in_dim)]
X_sq_q = [quantize_sym([x[j] / sq_scales[j] for j in range(in_dim)], bits=8) for x in X]
W_sq_q = [quantize_sym([w[j] * sq_scales[j] for j in range(in_dim)], bits=8) for w in W_lin]
err_sq = mat_rel_l2(Y_fp, matmul_xt(X_sq_q, W_sq_q))
print(f"W8A8  相对 L2 输出误差 | 朴素 W8A8={err_w8a8:.4f} | SmoothQuant(alpha=0.50)={err_sq:.4f}")
```

输出：

```text
W4A16 相对 L2 输出误差 | RTN=0.1066 | GPTQ=0.0484 | AWQ(alpha=0.40)=0.0424
W8A8  相对 L2 输出误差 | 朴素 W8A8=0.0124 | SmoothQuant(alpha=0.50)=0.0040
```

在相同的 4-bit 预算下，GPTQ 通过二阶误差补偿把输出相对误差从 `0.1066` 压降至 `0.0484`，AWQ 通过保护高激活通道把误差进一步压低至 `0.0424`；在 W8A8 场景下，SmoothQuant 通过平滑迁移把误差缩减至朴素量化的三分之一（`0.0124 -> 0.0040`）。

| 维度 | GPTQ | AWQ | SmoothQuant | FP8 动态量化（W8A8） |
| :--- | :--- | :--- | :--- | :--- |
| **目标精度** | W4A16 / W3A16 | W4A16 | W8A8（INT8） | W8A8（E4M3 浮点） |
| **核心机理** | 二阶海森逐列误差补偿 | 激活感知显著通道缩放 | 激活尖峰向权重平滑迁移 | 浮点指数位原生容纳大动态范围 |
| **校准耗时** | 较慢（需层内海森求逆） | 快（单参数网格搜索） | 极快（仅统计通道最大绝对值） | 极快或免校准（动态每 Token 缩放） |
| **校准集过拟合风险** | 中（权重按校准数据改写） | 低（仅缩放通道，保留原始分布） | 极低 | 极低 |
| **硬件加速特征** | 显著提速小批量 Decode | 显著提速小批量 Decode | 同时加速 Prefill 与大批量 Decode | Hopper/Ada/Blackwell 原生硬件最高 `2x` 算力 |

## 量化感知训练（QAT）与直通估计器（STE）

当压缩目标突破 4-bit（例如追求 `3-bit`、`2-bit` 或三值 `1.58-bit` BitNet），或者高敏专业领域任务在 4-bit PTQ 后仍出现不可接受的退步时，仅靠离线校准与补偿难以挽回，需要引入**量化感知训练（Quantization-Aware Training，QAT）**。

### 伪量化前向与直通估计器（STE）

QAT 在训练或继续微调的图结构中插入**伪量化（Fake Quantization）节点**：模型底层依然以 FP32 主权重维护参数，但每次前向传播都会先把权重（及可选激活）执行一次“截断 → 量化 → 立即反量化”还原回浮点 $\hat{w}$，再用 $\hat{w}$ 计算损失。网络因此能在训练期直接感知离散网格引入的舍入噪声，主动把权重推进对量化扰动不敏感的平坦极小值区域。

直接反向传播会撞上一堵数学墙：取整函数 `round(x)` 在非半整数点处导数恒为 `0`，在半整数点不可微，真实梯度 $\frac{\partial \hat{w}}{\partial w}$ 几乎处处为零，参数完全无法更新。**直通估计器（Straight-Through Estimator，STE）**用一条简洁的代理梯度绕开这一障碍——在截断边界 $[-\alpha, \alpha]$ 内将梯度原样透传给 FP32 主权重，超出截断边界时梯度置零：

$$
\text{前向：}\hat{w} = s \cdot \text{clamp}\!\left(\text{round}\!\left(\frac{w}{s}\right),\; -q_{\max},\; q_{\max}\right), \qquad
\text{反向：}\frac{\partial \mathcal{L}}{\partial w} \approx \frac{\partial \mathcal{L}}{\partial \hat{w}} \cdot \mathbb{I}\!\left(|w| \le \alpha\right)
$$

进阶 QAT（如 LSQ，Learned Step Size Quantization）还会把缩放步长 $s$ 本身设为可学习参数，通过梯度同步优化每一层的量化网格密度。

QAT 的代价显而易见：它需要访问训练语料、维护完整优化器状态与反向激活显存，成本比 PTQ 高出数个数量级。生产实践中常见两条折中路径：一是从已收敛全精度模型出发仅做短步数 QAT 微调（如消耗原预训练 `1% ~ 5%` 词元预算，配合知识蒸馏以原全精度模型做教师）；二是采用 **QLoRA / QA-LoRA**（见 [微调与适配](../04-llm-and-alignment/adaptation.md)），冻结 4-bit 量化基座仅训练低秩旁路，在单卡消费级显存内恢复下游任务精度。

## 量化格式生态、剪枝与知识蒸馏概览

### 常见量化格式与部署栈

| 格式 / 工具 | 核心机制与特点 | 典型运行载体与推理引擎 |
| :--- | :--- | :--- |
| **GGUF（llama.cpp）** | 单文件自包含元数据、分词器与张量；提供 **K-Quant**（如 `Q4_K_M`、`Q5_K_M`、`Q6_K`，超块双重量化且自动给关键注意力/下投影层分配更高比特）与 **I-Quant**（如 `IQ4_XS`，结合重要性矩阵 imatrix 非均匀量化） | CPU、Apple Silicon 统一内存、端侧与异构 CPU+GPU 混合卸载（`llama.cpp`、Ollama） |
| **AWQ / GPTQ（Marlin 内核）** | 分组 4-bit 权重配合高效融合反量化内核（Marlin 在片上寄存器完成 4-bit 解包并直接喂给 Tensor Core），无显存中间写回 | NVIDIA 数据中心 GPU 高并发服务（vLLM、SGLang、TensorRT-LLM） |
| **FP8（E4M3）** | 8-bit 浮点（1 符号位 + 4 指数位 + 3 尾数位），动态范围远优于 INT8，几乎无损替代 BF16 | NVIDIA Hopper / Ada / Blackwell GPU（vLLM、TensorRT-LLM） |
| **bitsandbytes（NF4 / LLM.int8）** | 即时在线加载量化，与 Hugging Face `transformers` 和 `peft` 无缝衔接 | 单卡微调（QLoRA）与快速原型验证；纯生产高并发吞吐一般弱于 AWQ/Marlin 与 FP8 |

下面给出三种主流生态工具的规范使用片段（仅作配置参考，需在各自 GPU 或本地编译环境运行）：

```python
# 1) Hugging Face Transformers + bitsandbytes 4-bit NF4 加载（依赖: torch transformers bitsandbytes accelerate）
import torch
from transformers import AutoModelForCausalLM, BitsAndBytesConfig

bnb_config = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_use_double_quant=True,      # 对每组缩放因子执行二次量化，再省约 0.4 bit/param
    bnb_4bit_compute_dtype=torch.bfloat16,
)
model = AutoModelForCausalLM.from_pretrained(
    "Qwen/Qwen2.5-7B-Instruct",
    quantization_config=bnb_config,
    device_map="auto",
)
```

```bash
# 2) vLLM 启动 AWQ 4-bit（自动调用 Marlin 融合内核）或动态 FP8 推理服务（依赖: vllm）
vllm serve Qwen/Qwen2.5-32B-Instruct-AWQ --quantization awq_marlin --dtype half
vllm serve meta-llama/Llama-3.1-8B-Instruct --quantization fp8

# 3) llama.cpp 将 FP16 GGUF 量化为工程平衡度较高的 Q4_K_M 格式（依赖: llama.cpp）
./llama-quantize model-f16.gguf model-q4_k_m.gguf Q4_K_M
```

### 剪枝（Pruning）与知识蒸馏（Knowledge Distillation）

除降低数值位宽的量化外，模型压缩还有另外两条正交路径，工程上常与量化串联组合：

- **网络剪枝（Pruning）**：直接移除冗余参数或结构组件。
  - *非结构化剪枝*：依据权重幅值或激活加权重要性（如 **Wanda**：以 $|W_{ij}| \cdot \|X_j\|_2$ 衡量权重显著性，无需重训即可在 50% 稀疏度下保持低退化）将个别元素置零；虽然参数量减半，但随机稀疏位置破坏内存连续访问，在普通 GPU 上很难兑现速度收益。
  - *半结构化 `2:4` 稀疏*：强制每 4 个连续权重恰好有 2 个为零，可被 NVIDIA Ampere/Hopper 的 Sparse Tensor Core 原生硬件识别，在 50% 稀疏下提供最高 `2x` 计算吞吐。
  - *结构化剪枝*：直接裁掉整条注意力头、整个 FFN 中间神经元或完整浅/深层（如层剪枝 + 短期恢复训练），产出完全稠密的更小张量，任何常规硬件都能即刻提速。
- **知识蒸馏（Knowledge Distillation，KD）**：用参数庞大的强教师模型（Teacher）指导轻量级学生模型（Student）训练，将高维表示与隐含泛化边界迁移进小模型。白盒 Logits 蒸馏在标准硬标签交叉熵之外加入带温度 $T$ 平滑的教师-学生概率 KL 散度：

$$
\mathcal{L}_{\text{KD}} = (1 - \lambda)\,\mathcal{L}_{\text{CE}}(y, p_S)
+ \lambda\, T^2 \,\text{KL}\!\Big(\text{softmax}(z_T / T) \,\Big\|\, \text{softmax}(z_S / T)\Big)
$$

温度 $T > 1$ 拉平教师的尖锐分布，暴露出非正确类别之间的相对相似结构（Dark Knowledge），系数 $T^2$ 用于平衡缩放后梯度的幅值。在现代生成式 LLM 工程中，除白盒 Logits 蒸馏（如剪枝后配合前向/反向 KL 恢复）外，**黑盒合成数据蒸馏**（用顶尖推理模型生成高质量思维链与指令对微调 7B～14B 小模型）也极其普遍。

> 量化模型上线前切忌只用 WikiText-2 困惑度验收。4-bit 量化经常出现“困惑度只涨 `0.15`，但复杂多步数学推理、代码边界测试或深层嵌套 JSON 格式遵循率大幅退步”的现象；必须结合 [大模型与系统评估方法](../04-llm-and-alignment/evaluation.md) 在目标业务回归集（特别是拒答边界、长上下文检索与工具调用）上执行逐题对比，确认精度退化落在可接受红线内再放量。

## 习题

??? question "习题 1：INT4 对称与非对称量化手算及分组元数据核算"

    某权重小组包含 `4` 个数值 $r = [-0.20,\; 0.10,\; 0.45,\; 1.00]$。

    1. 按 **4-bit 对称量化**（有符号范围 `[-7, 7]`）计算缩放因子 $s$、量化整数 $q$、反量化结果 $\hat{r}$ 与均方误差（MSE）。
    2. 按 **4-bit 非对称量化**（无符号范围 `[0, 15]`）计算缩放因子 $s$、零点 $z$、量化整数 $q$、反量化结果 $\hat{r}$ 与 MSE，并解释为什么该小组上非对称量化误差更低。
    3. 若对一个 `70B` 模型采用 INT4 非对称分组量化（`group_size = 64`，每组存 1 个 FP16 缩放因子与 1 个 UINT4 零点），计算真实等效位宽与总权重显存（按 `1 GiB = 1024^3 Bytes`）。

    ??? note "参考解答"

        1. **4-bit 对称量化（`[-7, 7]`）**：
           - $\alpha = \max(|r|) = 1.00$，$s = 1.00 / 7 \approx 0.14286$。
           - 量化整数 $q = \text{round}(r / s)$：
             $r / s \approx [-1.40,\; 0.70,\; 3.15,\; 7.00] \implies q = [-1,\; 1,\; 3,\; 7]$。
           - 反量化 $\hat{r} = s \cdot q \approx [-0.1429,\; 0.1429,\; 0.4286,\; 1.0000]$。
           - 误差 $r - \hat{r} \approx [-0.0571,\; -0.0429,\; 0.0214,\; 0.0000]$：

            $$
            \text{MSE}_{\text{sym}} = \frac{0.0571^2 + 0.0429^2 + 0.0214^2 + 0}{4} \approx 0.001390
            $$

        2. **4-bit 非对称量化（`[0, 15]`）**：
           - $r_{\min} = -0.20, r_{\max} = 1.00$，缩放因子 $s = \frac{1.00 - (-0.20)}{15} = 0.08$。
           - 零点 $z = \text{round}(0 - (-0.20)/0.08) = \text{round}(2.5) = 2$（若采用四舍六入五成双；取 `3` 同理可核对）。按 $z = 2$：
           - $q = \text{clamp}(\text{round}(r / 0.08) + 2, 0, 15)$：
             $r / 0.08 = [-2.5,\; 1.25,\; 5.625,\; 12.5] \implies \text{round} = [-2,\; 1,\; 6,\; 12] \implies q = [0,\; 3,\; 8,\; 14]$。
           - 反量化 $\hat{r} = 0.08 \cdot (q - 2) = [-0.16,\; 0.08,\; 0.48,\; 0.96]$。
           - 误差 $r - \hat{r} = [-0.04,\; 0.02,\; -0.03,\; 0.04]$：

            $$
            \text{MSE}_{\text{asym}} = \frac{0.04^2 + 0.02^2 + 0.03^2 + 0.04^2}{4} = \frac{0.0045}{4} = 0.001125
            $$

           - **原因**：该组数值强烈偏正（最小仅 `-0.20` 而最大达 `1.00`）。对称量化不得不把 `[-1.00, -0.20]` 对应的大量负数编码档位空置浪费，有效步长达 `0.1429`；非对称量化把全部 `16` 个离散档位紧贴在 `[-0.20, 1.00]` 区间内，步长骤降至 `0.08`，因此重构误差显著更低。

        3. **70B 模型 `group_size = 64` 真实等效位宽与权重显存**：

            $$
            b_{\text{eff}} = 4 + \frac{16 + 4}{64} = 4.3125\ \text{bit/param}
            $$

            $$
            M_{\text{weights}} = \frac{70 \times 10^9 \times (4.3125 / 8)}{1024^3} \approx 35.14\ \text{GiB}
            $$

??? question "习题 2：深度辨析 AWQ 与 SmoothQuant 的等价缩放变换"

    AWQ 和 SmoothQuant 在数学形式上都对线性层执行了完全一致的等价恒等变换：

    $$
    Y = X W^\top = \big(X \operatorname{diag}(s)^{-1}\big)\big(\operatorname{diag}(s) W^\top\big)
    $$

    且两者都针对激活矩阵中持续出现的高幅值离群通道（$s_j > 1$）。请回答：

    1. 从表面看，两者都是“激活除以 $s_j$、权重乘以 $s_j$”，但它们的**设计目的、量化目标与 $s_j$ 的取值尺度约束**存在哪些根本区别？
    2. 为什么在 AWQ 中不能把显著通道的缩放因子 $s_j$ 设得无限大（例如 $s_j = 100$）？

    ??? note "参考解答"

        1. **目标、对象与尺度约束的根本区别**：
           - **SmoothQuant（面向 W8A8 全量化）**：痛点在于**激活本身也要量化到 INT8**，离群激活会把整行激活的缩放因子撑爆。SmoothQuant 通过 $s_j = \max(|X_j|)^\alpha / \max(|W_j|)^{1-\alpha}$ 把激活中的大动态范围主动“搬运”一半到原本平滑的权重上，目标是让**激活与权重两端的动态范围尽量均衡**，使两者都能平稳落入 INT8 网格。
           - **AWQ（面向 W4A16 仅权重量化）**：激活保留在 FP16/BF16 **不量化**，不会因为激活离群而损失激活精度；真正的痛点是 4-bit 权重仅有 `16` 个离散点，一旦与高幅值激活相乘的显著权重出现舍入误差，输出误差会被大激活成倍放大。AWQ 放大显著权重 $w_j s_j$ 是为了让它占据更精细的相对刻度（输出误差缩小 $s_j$ 倍），只需保护 `0.1% ~ 1%` 显著权重并按输出重构损失搜索最优 $\alpha$。

        2. **为什么 AWQ 的 $s_j$ 不能设得无限大**：
           若 $s_j$ 过大（例如 `100`），该显著权重放大后的数值 $w_j s_j$ 会远远超过同组内其他 `127` 个普通权重，强行把整个分组（或整行）的量化步长 $\Delta' = \max_k |w_k s_k| / q_{\max}$ 等比例拉大近 `100` 倍。此时显著通道自身的误差因子 $\Delta' / s_j$ 不再下降，而同组其余普通权重承受的量化步长 $\Delta'$ 却恶化了 `100` 倍，导致整层输出误差急剧反弹。因此 AWQ 必须在“降低显著通道相对误差”与“不显著膨胀同组步长 $\Delta'$”之间寻找最优折中点 $\alpha^*$。

??? question "习题 3：动手实现带直通估计器（STE）的最小 3-bit QAT 训练环路"

    假设线性层输入存在强相关冗余特征 $x_0 \approx x_1$，全精度最优权重为 $w_{\text{true}} = [0.71,\; 0.68,\; -0.95,\; 0.45]$。在固定截断界 `clip_val = 1.5` 的 3-bit 对称量化（整数范围 `[-3, 3]`，步长 `0.5`）下，直接 PTQ 会把前两个正权重同向向下舍入为 `[0.5, 0.5]`，产生双倍同向偏差。
    请用纯 Python 3.14 实现：
    - 伪量化函数 `fake_quant_3bit(w, clip_val=1.5)`，同时返回伪量化权重与 STE 截断掩码 $\mathbb{I}(|w_j| \le 1.5)$；
    - 从 `w_true` 出发，用带线性学习率衰减的 STE-QAT 微调隐藏 FP32 主权重 `40` 轮，对比直接 3-bit PTQ 与 QAT 的 MSE，并打印主权重跨越 `0.75` 舍入边界的过程。

    ??? note "参考解答"

        ```python
        import random


        def fake_quant_3bit(w: list[float], clip_val: float = 1.5) -> tuple[list[float], list[float]]:
            qmax = 3  # 3-bit 对称区间 [-3, 3]，步长 0.5
            scale = clip_val / qmax
            w_q, mask = [], []
            for v in w:
                c = max(-clip_val, min(clip_val, v))
                w_q.append(round(c / scale) * scale)
                mask.append(1.0 if abs(v) <= clip_val else 0.0)
            return w_q, mask


        rng = random.Random(9)
        w_true = [0.71, 0.68, -0.95, 0.45]
        samples = []
        for _ in range(60):
            base = rng.uniform(-1.5, 1.5)
            samples.append([
                base + rng.gauss(0.0, 0.08),
                base + rng.gauss(0.0, 0.08),
                rng.uniform(-1.5, 1.5),
                rng.uniform(-1.5, 1.5),
            ])
        targets = [sum(x[j] * w_true[j] for j in range(4)) for x in samples]


        def eval_mse(weights: list[float]) -> float:
            return sum(
                (sum(x[j] * weights[j] for j in range(4)) - y) ** 2
                for x, y in zip(samples, targets)
            ) / len(samples)


        w_ptq, _ = fake_quant_3bit(w_true)
        print(f"直接 3-bit PTQ   | 量化权重={w_ptq} | MSE={eval_mse(w_ptq):.6f}")

        w_master = list(w_true)
        total_epochs = 40
        for epoch in range(1, total_epochs + 1):
            lr = 0.015 * (1.0 - (epoch - 1) / total_epochs)
            w_q, ste_mask = fake_quant_3bit(w_master)
            grads = [0.0] * 4
            for x, y in zip(samples, targets):
                err = 2.0 * (sum(x[j] * w_q[j] for j in range(4)) - y) / len(samples)
                for j in range(4):
                    grads[j] += err * x[j] * ste_mask[j]
            for j in range(4):
                w_master[j] -= lr * grads[j]
            if epoch in (1, 3, 6, 40):
                w_cur, _ = fake_quant_3bit(w_master)
                print(
                    f"STE-QAT epoch={epoch:2d} | 量化权重={w_cur} "
                    f"| 主权重0={w_master[0]:.3f} | MSE={eval_mse(w_cur):.6f}"
                )
        ```

        输出：

        ```text
        直接 3-bit PTQ   | 量化权重=[0.5, 0.5, -1.0, 0.5] | MSE=0.133188
        STE-QAT epoch= 1 | 量化权重=[0.5, 0.5, -1.0, 0.5] | 主权重0=0.719 | MSE=0.133188
        STE-QAT epoch= 3 | 量化权重=[0.5, 0.5, -1.0, 0.5] | 主权重0=0.738 | MSE=0.133188
        STE-QAT epoch= 6 | 量化权重=[1.0, 0.5, -1.0, 0.5] | 主权重0=0.753 | MSE=0.011893
        STE-QAT epoch=40 | 量化权重=[1.0, 0.5, -1.0, 0.5] | 主权重0=0.750 | MSE=0.011893
        ```

        直接 3-bit PTQ 将 `[0.71, 0.68]` 同向舍入为 `[0.5, 0.5]`，前两维总权重从 `1.39` 跌至 `1.00`，MSE 高达 `0.133188`。在 STE-QAT 中，前 `5` 轮里离散量化权重看似纹丝不动，但通过 STE 透传回 FP32 主权重的梯度正在持续累积，把 `w_master[0]` 从 `0.710` 逐步推高至 `0.719 -> 0.738 -> 0.753`。一旦越过 `0.75` 的半步舍入边界，量化权重跃迁至 `[1.0, 0.5, -1.0, 0.5]`（两维之和 `1.50` 紧贴真值 `1.39`），MSE 骤降超过 `11` 倍并稳定收敛。

## 参考资料

- [ApXML：大语言模型实用量化技术](https://apxml.com/zh/courses/practical-llm-quantization)
- [ApXML：LLM 压缩与加速技术](https://apxml.com/zh/courses/llm-compression-acceleration)
- [Frantar et al. (2023), *GPTQ: Accurate Post-Training Quantization for Generative Pre-trained Transformers*, ICLR](https://arxiv.org/abs/2210.17323)
- [Lin et al. (2024), *AWQ: Activation-aware Weight Quantization for On-Device LLM Compression and Acceleration*, MLSys](https://arxiv.org/abs/2306.00978)
- [Xiao et al. (2023), *SmoothQuant: Accurate and Efficient Post-Training Quantization for Large Language Models*, ICML](https://arxiv.org/abs/2211.10438)
- [Dettmers et al. (2023), *QLoRA: Efficient Finetuning of Quantized LLMs*, NeurIPS](https://arxiv.org/abs/2305.14314)
