# 卷积、循环网络与序列建模

本文整理面向局部空间特征与有序序列数据的神经网络架构：从 1D/2D 卷积核、步幅、填充、感受野与池化操作，到简单循环神经网络（RNN）的隐藏状态与沿时间反向传播（BPTT）梯度难题，再到长短期记忆网络（LSTM）与门控循环单元（GRU）的门控机制、变长序列批处理，以及编码器-解码器（Seq2Seq）与循环架构的结构性局限。纯标准库示例均在 Python 3.14 下实跑核对，文末附 `PyTorch>=2.2` 模块实现参考。

## 为什么序列与网格数据需要专用归纳偏置

两组长度为 4 的观测 `[10, 20, 30, 40]` 与 `[40, 30, 20, 10]` 的均值和方差完全相同，却代表方向相反的演化趋势。普通全连接网络（MLP）把输入展平为定长向量，为每个绝对位置分配独立权重，面对图像、音频、传感器时序和自然语言文本时会立即暴露三处短板：

1. **缺乏平移参数共享**：同样一段上升沿或同一个词语出现在第 3 步还是第 30 步，MLP 需要分别学两套独立权重；
2. **难以处理变长输入**：输入长度改变后，第一层线性矩阵的维度随之失效；
3. **参数量爆炸**：一张 `224 × 224 × 3` 的 RGB 图像展平后超过 15 万维，单层 512 宽的全连接就会消耗逾 7,700 万参数。

不同序列任务在输入输出对齐方式上可分为四类：

| 映射形态 | 输入 / 输出示例 | 典型任务 | 可见范围与因果约束 |
| :--- | :--- | :--- | :--- |
| **一对多** | 单张图像 → 词序列 | 图像描述生成 | 解码端自回归，仅可见已生成前缀 |
| **多对一** | 整段文本/时序 → 单个标签 | 情感分析、设备异常分类 | 离线完整输入，允许双向读取 |
| **同步多对多** | 长度为 $T$ 的序列 → 同长输出 | 词性标注、在线实时预测 | 在线逐时刻输出必须严格因果（只看 $\le t$） |
| **异步多对多** | 长度 $S$ 源序列 → 长度 $T$ 目标序列 | 机器翻译、文本摘要（Seq2Seq） | 编码端可双向读取，解码端严格因果 |

在线预测任务中，凡是决定时刻 $t$ 输出的运算（卷积窗口右端、循环方向、归一化统计）都必须严格限制在 $t$ 及以前，否则会把未来信息泄漏进训练目标（时间序列切分与防泄漏检验见 [时间序列预测](../02-machine-learning/forecast.md)）。

## 1D / 2D 卷积、感受野与池化

### 卷积核、步幅、填充与输出尺寸

深度学习框架中的“卷积层”在数学上是**互相关（Cross-correlation）**——卷积核直接沿输入滑动做加权内积而不做空间翻转。由于权重本身通过梯度下降学习，是否翻转只影响核内元素下标顺序，不改变表达能力。

卷积层依靠两条归纳偏置大幅压缩参数量：**局部连接**（每个输出只依赖输入的一个局部窗口）与**权值共享**（同一卷积核扫过整段序列或整张图像）。设 1D 输入长度为 $L_{\text{in}}$，卷积核宽度为 $K$，步幅（Stride）为 $S$，两侧对称零填充（Padding）为 $P$，空洞率（Dilation）为 $d$（普通卷积 $d = 1$），则输出长度为：

$$
L_{\text{out}} = \left\lfloor \frac{L_{\text{in}} + 2P - d(K - 1) - 1}{S} \right\rfloor + 1
$$

2D 卷积对高度 $H$ 与宽度 $W$ 独立套用同一公式。以 PyTorch 约定为例：

- **1D 卷积**：输入形状 `(N, C_in, L)`，权重形状 `(C_out, C_in, K)`（`groups=1` 时每个输出通道对全部输入通道求和），含偏置时参数量为 $C_{\text{out}}(C_{\text{in}} K + 1)$。
- **2D 卷积**：输入形状 `(N, C_in, H, W)`，权重形状 `(C_out, C_in, K_h, K_w)`，含偏置时参数量为 $C_{\text{out}}(C_{\text{in}} K_h K_w + 1)$；使用深度可分离卷积（Depthwise Separable Conv，先 `groups=C_in` 逐通道空间卷积，再 `1×1` 点卷积跨通道混合）可将计算量与参数量显著降低。

### 感受野递推、因果卷积与空洞卷积

**感受野（Receptive Field）**指深层特征图上的单个输出单元最多能覆盖多少原始输入位置。记第 $l$ 层的卷积核大小、步幅和空洞率为 $(K_l, S_l, d_l)$，累积有效步幅（Jump）为 $J_l$，从初值 $R_0 = 1,\; J_0 = 1$ 出发，感受野满足精确递推：

$$
R_l = R_{l-1} + d_l (K_l - 1) \cdot J_{l-1}, \qquad J_l = J_{l-1} \cdot S_l
$$

由该式可直接得出两条架构设计推论：

1. **小核堆叠优于大核**：连续堆叠 3 层 `3×3`（$S=1, d=1$）卷积的感受野为 `7×7`，在通道数同为 $C$ 时总参数量为 $3 \times 9C^2 = 27C^2$，远少于单层 `7×7` 卷积的 $49C^2$，同时多出两次非线性激活。
2. **因果空洞卷积（Causal Dilated Conv）**：面对在线时间序列，为防止窗口向右越界看到 $t+1$，只需在输入**左侧单边补零** $P_{\text{left}} = d(K - 1)$、右侧不补零，即可在保持输出等长的同时严格满足因果性。按 $d = 1, 2, 4, 8, \dots$ 指数扩张空洞率（如 WaveNet 与 TCN），感受野随层数呈指数增长，且所有时间步可一次性并行卷积。

### 池化与下采样取舍

**池化（Pooling）**在局部窗口内执行无参数汇聚，用于下采样空间尺寸、扩大后续层感受野并赋予特征对微小位移的局部不变性：

- **最大池化（Max Pooling）**：保留窗口内最强激活响应，擅长捕捉显著边缘或局部尖峰，但会丢弃其余位置信息；
- **平均池化（Average Pooling）**：对窗口内特征取均值，响应更平滑；
- **全局平均池化（Global Average Pooling, GAP）**：把 `(N, C, H, W)` 直接在 `(H, W)` 上压成 `(N, C)`，替代早期 CNN 尾部庞大的展平全连接层，大幅减少过拟合且天然兼容不同输入分辨率。

现代卷积骨干（如 ResNet 中后段、ConvNeXt）常直接用带步幅卷积（`stride=2`）替代显式池化层，让网络自己学习下采样滤波权重。

### 纯标准库实测：感受野递推与因果卷积脉冲响应

下面用 Python 3.14 比较普通堆叠、空洞堆叠与下采样卷积的感受野增长速度，并用一个第 2 步出现单点脉冲的序列对比因果差分卷积 `[-1, 1]` 与简单指数递推状态的记忆范围：

```python
def conv_out_len(length: int, kernel: int, stride: int = 1, padding: int = 0, dilation: int = 1) -> int:
    return (length + 2 * padding - dilation * (kernel - 1) - 1) // stride + 1


def receptive_field(layers: list[tuple[int, int, int]]) -> list[tuple[int, int]]:
    """layers: [(kernel, stride, dilation), ...] -> 返回每层后的 (感受野 R, 累积步幅 J)"""
    r, j = 1, 1
    history = []
    for k, s, d in layers:
        r = r + d * (k - 1) * j
        j = j * s
        history.append((r, j))
    return history


plain_3 = [(3, 1, 1), (3, 1, 1), (3, 1, 1)]
dilated_3 = [(3, 1, 1), (3, 1, 2), (3, 1, 4)]
strided_3 = [(3, 2, 1), (3, 2, 1), (3, 2, 1)]

print("3层普通卷积 (K=3,S=1,d=1) 感受野演变:", receptive_field(plain_3))
print("3层空洞卷积 (K=3,S=1,d=1,2,4) 感受野演变:", receptive_field(dilated_3))
print("3层下采样卷积 (K=3,S=2,d=1) 感受野演变:", receptive_field(strided_3))
print("L=32 经 3 层无填充 K=3,S=1 输出长度:",
      conv_out_len(conv_out_len(conv_out_len(32, 3), 3), 3))

# 脉冲信号对比：左侧补零的因果差分卷积 [-1, 1] vs 衰减因子 0.5 的循环状态
pulse = [0.0, 8.0, 0.0, 0.0, 0.0, 0.0]
prev_x = state = 0.0
print("t  x    causal_diff  recur_state")
for t, x in enumerate(pulse, start=1):
    diff = x - prev_x
    state = 0.5 * state + 0.5 * x
    print(f"{t}  {x:3.1f}  {diff:+11.1f}  {state:11.4f}")
    prev_x = x
```

输出：

```text
3层普通卷积 (K=3,S=1,d=1) 感受野演变: [(3, 1), (5, 1), (7, 1)]
3层空洞卷积 (K=3,S=1,d=1,2,4) 感受野演变: [(3, 1), (7, 1), (15, 1)]
3层下采样卷积 (K=3,S=2,d=1) 感受野演变: [(3, 2), (7, 4), (15, 8)]
L=32 经 3 层无填充 K=3,S=1 输出长度: 26
t  x    causal_diff  recur_state
1  0.0         +0.0       0.0000
2  8.0         +8.0       4.0000
3  0.0         -8.0       2.0000
4  0.0         +0.0       1.0000
5  0.0         +0.0       0.5000
6  0.0         +0.0       0.2500
```

因果差分卷积仅在感受野覆盖的 `t=2, 3` 响应，从 `t=4` 起彻底看不见那次突变；循环状态在理论上无限期保留历史信息，却因固定系数连乘在数值上指数衰减（第 $t+k$ 步贡献降至 $0.5^{k+1} x_t$）。

## 循环神经网络（RNN）与沿时间反向传播（BPTT）

### 隐藏状态递推与时间展开

卷积网络的视野受固定感受野限制，**循环神经网络（RNN）**改用随时间持续更新的**隐藏状态（Hidden State）** $\mathbf{h}_t \in \mathbb{R}^{H}$ 来汇总迄今为止的全部历史输入：

$$
\mathbf{z}_t = W_{xh}\mathbf{x}_t + W_{hh}\mathbf{h}_{t-1} + \mathbf{b}_h, \qquad
\mathbf{h}_t = \tanh(\mathbf{z}_t), \qquad
\hat{\mathbf{y}}_t = W_{hy}\mathbf{h}_t + \mathbf{b}_y
$$

所有时间步共享同一组参数 $(W_{xh}, W_{hh}, \mathbf{b}_h, W_{hy}, \mathbf{b}_y)$。按时间轴把循环关系展开后，一个长度为 $T$ 的序列等价于一张深度为 $T$、各层权重共享的前馈计算图。

需要注意一条容易出错的工程边界：每条独立样本（或每次切换独立监测站点）开始前都必须将初始隐藏状态 $\mathbf{h}_0$ 重置（通常置零），否则前一条样本的末尾记忆会直接污染下一条样本的起点。

### BPTT 与梯度消失 / 梯度爆炸

**沿时间反向传播（Backpropagation Through Time, BPTT）**把总损失 $L = \sum_{t=1}^{T} L_t$ 对共享循环权重 $W_{hh}$ 的梯度，拆解为所有时间步 $t$ 及其全部上游时刻 $k \le t$ 的贡献之和：

$$
\frac{\partial L}{\partial W_{hh}} = \sum_{t=1}^{T} \sum_{k=1}^{t} \frac{\partial L_t}{\partial \mathbf{h}_t} \left(\prod_{j=k+1}^{t} \frac{\partial \mathbf{h}_j}{\partial \mathbf{h}_{j-1}}\right) \frac{\partial^{+} \mathbf{h}_k}{\partial W_{hh}}
$$

其中相邻两步的雅可比矩阵为：

$$
\frac{\partial \mathbf{h}_j}{\partial \mathbf{h}_{j-1}} = \operatorname{diag}\!\bigl(1 - \tanh^2(\mathbf{z}_j)\bigr) W_{hh}
$$

跨越 $t - k$ 步的连乘直接决定了简单 RNN 的训练瓶颈（与深层前馈网络的梯度机理同源，详见 [反向传播、正则化与训练优化](backprop.md)）：

- **梯度消失**：$\tanh'(z) \in (0, 1]$。只要循环矩阵 $W_{hh}$ 的最大奇异值 $\sigma_{\max}(W_{hh}) < 1$，或者激活值进入饱和区导致 $1 - \tanh^2(z) \ll 1$，连乘项随跨度 $t - k$ 指数趋近于 `0`。结果是远处时间步传回来的梯度被近处梯度淹没，模型只能学会短距离关联，无法捕捉几十步之前的长程依赖。
- **梯度爆炸**：若激活未饱和且 $\sigma_{\max}(W_{hh}) > 1$，连乘项随 $t - k$ 指数放大，引起参数剧烈震荡或 `NaN`。实践中用**全局范数梯度裁剪**（如 `max_norm=1.0`）配合正交初始化（`nn.init.orthogonal_` 使 $W_{hh}$ 初始奇异值全为 `1`）可有效压制爆炸，但仍无法根本解决长期依赖中的梯度消失。
- **截断 BPTT（Truncated BPTT）**：面对极长序列时，工程上常将序列按块（如每 128 步）切断反向图——前向把上一块末状态用 `.detach()` 传入下一块以延续语境，反向只在当前块内回传。这把显存压回常数级，代价是彻底放弃跨块的显式梯度传递。

## 门控循环架构：LSTM 与 GRU

为了在不引发爆炸的前提下让梯度跨越数十乃至上百个时间步，门控循环架构用**数据驱动的动态门控**和**加性状态更新路径**取代简单 RNN 的纯矩阵乘加非线性覆写。

### LSTM：细胞状态轨道与三门控机制

**长短期记忆网络（LSTM）**（Hochreiter & Schmidhuber, 1997）在隐藏状态 $\mathbf{h}_t$ 之外引入一条独立的**细胞状态（Cell State）** $\mathbf{c}_t$ 作为近线性记忆主干，并用三个 Sigmoid 门控（输出落在 `(0, 1)` 区间）精细控制信息的遗忘、写入与读取。

```mermaid
flowchart LR
    C_PREV["上一细胞状态 c_{t-1}"] --> MUL_F["逐元素乘 x"]
    H_PREV["上一隐藏状态 h_{t-1}"] --> CAT["拼接 [h_{t-1}, x_t]"]
    X_CUR["当前输入 x_t"] --> CAT
    CAT --> FG["遗忘门 f_t = sigmoid(...)"]
    CAT --> IG["输入门 i_t = sigmoid(...)"]
    CAT --> CAND["候选记忆 c_tilde = tanh(...)"]
    CAT --> OG["输出门 o_t = sigmoid(...)"]
    FG --> MUL_F
    IG --> MUL_I["逐元素乘 x"]
    CAND --> MUL_I
    MUL_F --> ADD_C["加性状态更新 +"]
    MUL_I --> ADD_C
    ADD_C --> C_CUR["新细胞状态 c_t"]
    C_CUR --> TANH_C["tanh(c_t)"]
    TANH_C --> MUL_O["逐元素乘 x"]
    OG --> MUL_O
    MUL_O --> H_CUR["新隐藏状态 h_t"]
```

令输入拼接向量为 $[\mathbf{h}_{t-1}, \mathbf{x}_t] \in \mathbb{R}^{H + D}$，单个 LSTM 单元在时刻 $t$ 依次计算：

$$
\mathbf{f}_t = \sigma(W_f [\mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_f), \qquad
\mathbf{i}_t = \sigma(W_i [\mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_i)
$$

$$
\tilde{\mathbf{c}}_t = \tanh(W_c [\mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_c), \qquad
\mathbf{c}_t = \mathbf{f}_t \odot \mathbf{c}_{t-1} + \mathbf{i}_t \odot \tilde{\mathbf{c}}_t
$$

$$
\mathbf{o}_t = \sigma(W_o [\mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_o), \qquad
\mathbf{h}_t = \mathbf{o}_t \odot \tanh(\mathbf{c}_t)
$$

LSTM 缓解梯度消失的核心在于细胞状态的**加性更新式** $\mathbf{c}_t = \mathbf{f}_t \odot \mathbf{c}_{t-1} + \mathbf{i}_t \odot \tilde{\mathbf{c}}_t$。沿细胞主干回传时，主导雅可比项为：

$$
\frac{\partial \mathbf{c}_t}{\partial \mathbf{c}_{t-1}} = \operatorname{diag}(\mathbf{f}_t) + \text{（经由 } \mathbf{h}_{t-1} \text{ 的高阶门控项）}
$$

只要遗忘门 $\mathbf{f}_t$ 在需要长期记忆的通道上接近 `1`，梯度就能沿 $\mathbf{c}_t \to \mathbf{c}_{t-1} \to \dots \to \mathbf{c}_k$ 以近乎恒等的比例直接回传，既不乘以固定循环矩阵 $W_{hh}$，也不经过 $\tanh'$ 反复压缩。正因如此，工程实践普遍将**遗忘门偏置 $\mathbf{b}_f$ 初始化为正值（如 `1.0`～`2.0`）**，防止训练初期 $\sigma(0) = 0.5$ 造成连乘衰减。

### GRU：更紧凑的双门控架构

**门控循环单元（GRU）**（Cho et al., 2014）将细胞状态与隐藏状态合二为一，取消输出门，只保留**更新门（Update Gate）** $\mathbf{z}_t$ 与**重置门（Reset Gate）** $\mathbf{r}_t$：

$$
\mathbf{z}_t = \sigma(W_z [\mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_z), \qquad
\mathbf{r}_t = \sigma(W_r [\mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_r)
$$

$$
\tilde{\mathbf{h}}_t = \tanh\bigl(W_h [\mathbf{r}_t \odot \mathbf{h}_{t-1}, \mathbf{x}_t] + \mathbf{b}_h\bigr), \qquad
\mathbf{h}_t = (1 - \mathbf{z}_t) \odot \mathbf{h}_{t-1} + \mathbf{z}_t \odot \tilde{\mathbf{h}}_t
$$

重置门 $\mathbf{r}_t$ 控制计算候选状态时忽略多少旧历史；更新门 $\mathbf{z}_t$ 用互补权重 $(1 - \mathbf{z}_t)$ 与 $\mathbf{z}_t$ 同时决定保留旧状态和写入新候选的比例（相当于把 LSTM 的遗忘门和输入门耦合在一起）。当 $\mathbf{z}_t \to 0$ 时，旧隐藏状态直接原样抄送到下一步，同样形成低衰减梯度通道。

### Simple RNN、LSTM 与 GRU 对比

设输入维度为 $D$、隐藏维度为 $H$（单向单层、含一组偏置；注意 PyTorch 实现为输入与隐藏分别保留独立偏置 `bias_ih` 和 `bias_hh`，会多出一份 $H$ 项偏置）：

| 维度 | Simple RNN | LSTM | GRU |
| :--- | :--- | :--- | :--- |
| 状态向量 | 仅 $\mathbf{h}_t$（1 个） | $\mathbf{h}_t$ 与 $\mathbf{c}_t$（2 个） | 仅 $\mathbf{h}_t$（1 个） |
| 门控数量 | 0 | 3（遗忘、输入、输出） | 2（更新、重置） |
| 理论参数量（单偏置） | $H(D + H + 1)$ | $4H(D + H + 1)$ | $3H(D + H + 1)$ |
| 长期梯度通道 | 纯矩阵乘 + $\tanh'$ 易消失 | $\mathbf{f}_t \odot \mathbf{c}_{t-1}$ 独立加性通道 | $(1 - \mathbf{z}_t) \odot \mathbf{h}_{t-1}$ 耦合加性通道 |
| 选型取舍 | 仅作教学基线或极短步长 | 数据量大、长程依赖复杂时更稳健 | 参数量少约 25%，中小数据集与低延迟场景常首选 |

### 纯标准库实测：20 步 BPTT 中 Simple RNN 与 LSTM 的梯度传递对比

用 Python 3.14 在长度 $T = 20$ 的序列上计算三种设定下 Simple RNN 的精确端到端导数 $\left|\frac{\partial h_{20}}{\partial h_1}\right|$，并与不同遗忘门偏置 $b_f$ 下 LSTM 细胞主干连乘项 $\prod_{t=2}^{20} f_t$ 对照：

```python
import math


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z))


def rnn_grad_flow(w_h: float, x_scale: float = 1e-3, steps: int = 20) -> float:
    xs = [x_scale * math.sin(t) for t in range(1, steps + 1)]
    hs = [0.0]
    for x in xs:
        hs.append(math.tanh(w_h * hs[-1] + x))
    grad = 1.0
    for t in range(steps, 1, -1):
        grad *= (1.0 - hs[t] ** 2) * w_h
    return abs(grad)


def lstm_cell_grad_flow(b_f: float, x_scale: float = 1e-3, steps: int = 20) -> tuple[float, float]:
    xs = [x_scale * math.sin(t) for t in range(1, steps + 1)]
    h = c = 0.0
    forgets = []
    for x in xs:
        f = sigmoid(0.3 * h + 0.4 * x + b_f)
        i = sigmoid(0.2 * h + 0.5 * x)
        c_tilde = math.tanh(0.3 * h + 0.6 * x)
        o = sigmoid(0.2 * h + 0.4 * x)
        c = f * c + i * c_tilde
        h = o * math.tanh(c)
        forgets.append(f)
    highway_grad = 1.0
    for f in forgets[1:]:
        highway_grad *= f
    return sum(forgets) / len(forgets), highway_grad


for wh, sc, tag in [(0.7, 1e-3, "谱半径 < 1"), (1.5, 1e-3, "非饱和且谱半径 > 1"), (1.5, 0.5, "大输入致 tanh 饱和")]:
    print(f"Simple RNN (w_h={wh:.1f}, {tag}) -> |dh_20/dh_1| = {rnn_grad_flow(wh, sc):.4e}")

for bf in (0.0, 1.0, 2.5):
    avg_f, cg = lstm_cell_grad_flow(bf)
    print(f"LSTM 细胞直通项 (b_f={bf:.1f}, 平均 f_t={avg_f:.3f}) -> 19 步连乘 = {cg:.4e}")
```

输出：

```text
Simple RNN (w_h=0.7, 谱半径 < 1) -> |dh_20/dh_1| = 1.1399e-03
Simple RNN (w_h=1.5, 非饱和且谱半径 > 1) -> |dh_20/dh_1| = 6.0086e+01
Simple RNN (w_h=1.5, 大输入致 tanh 饱和) -> |dh_20/dh_1| = 2.4141e-06
LSTM 细胞直通项 (b_f=0.0, 平均 f_t=0.500) -> 19 步连乘 = 1.9074e-06
LSTM 细胞直通项 (b_f=1.0, 平均 f_t=0.731) -> 19 步连乘 = 2.6009e-03
LSTM 细胞直通项 (b_f=2.5, 平均 f_t=0.924) -> 19 步连乘 = 2.2339e-01
```

现象清晰对应理论分析：Simple RNN 在 `w_h=0.7` 时 19 步即衰减至 `1.14e-3`，在 `w_h=1.5` 非饱和时放大到 `60.1` 倍，而一旦输入增大触发 `tanh` 饱和又反手坍缩至 `2.41e-6`。LSTM 中若遗忘门偏置留在 `0.0`，初始平均 $f_t \approx 0.5$ 同样衰减到 `1.91e-6`；把 $b_f$ 提高到 `1.0` 和 `2.5` 后，跨 20 步的细胞梯度传递因子分别跃升 3 个与 5 个数量级。

## 双向循环、变长批处理与 Seq2Seq 架构局限

### 堆叠多层、双向循环与变长序列填充

- **堆叠循环层（Stacked RNN/LSTM）**：将第 $l$ 层的隐藏序列输出 $\mathbf{h}_t^{(l)}$ 作为第 $l+1$ 层的输入，底层提取局部词法/波形特征，高层聚合长跨度语义；层间可施加 Dropout（如 PyTorch 的 `dropout` 参数在 `num_layers > 1` 时生效）。
- **双向循环（BiLSTM / BiGRU）**：独立运行从左向右的前向循环 $\overrightarrow{\mathbf{h}}_t$ 与从右向左的后向循环 $\overleftarrow{\mathbf{h}}_t$，在每个时间步拼接为 $[\overrightarrow{\mathbf{h}}_t; \overleftarrow{\mathbf{h}}_t] \in \mathbb{R}^{2H}$。双向结构适合句级分类、命名实体识别和离线编码器，但**不能直接用于在线流式预测或自回归语言模型**（后向通道读取了未来 token）。
- **变长序列批处理（Padding 与 Packing）**：同一批次内样本长度不等时，通常填充 `<pad>` 至批内最长长度 $T_{\max}$。若直接把填充后的张量喂给循环层，尾部的 `<pad>` 会持续改写隐藏状态。工程上应使用**打包序列**（`pack_padded_sequence`）跳过所有填充步的矩阵运算，并在计算损失时通过掩码或 `ignore_index=pad_id` 屏蔽填充位置。

### Seq2Seq 编码器-解码器与循环架构天花板

**序列到序列（Seq2Seq）**（Sutskever et al., 2014）由两个循环网络串联而成：

1. **编码器（Encoder）**逐词读完源序列 $(x_1, \dots, x_S)$，将末态隐藏向量（或细胞状态）作为定长**上下文向量（Context Vector）** $\mathbf{c} = \mathbf{h}_S^{\text{enc}}$；
2. **解码器（Decoder）**以 $\mathbf{c}$ 为初始状态，从起始符 `<bos>` 开始自回归逐词生成目标序列，直至吐出 `<eos>`。训练期常采用 **Teacher Forcing**——在时刻 $t$ 直接把真实标注 $y_{t-1}$ 而非模型上一步预测 $\hat{y}_{t-1}$ 喂入解码器以加快收敛；推理期没有真实标签可用，分布差异称为 **Exposure Bias**（可通过 Scheduled Sampling 或 Beam Search 缓解）。

即便升级为多层双向 LSTM，循环架构在面对长文档与大模型时代仍暴露出两道难以逾越的天花板：

1. **定长上下文的信息瓶颈**：无论源序列是 12 个词还是 2,000 个词，纯 Seq2Seq 都强行把全部信息压进固定维度的 $\mathbf{c}$，导致长句开头信息严重丢失；
2. **时间维串行依赖阻碍并行训练**：计算 $\mathbf{h}_t$ 必须等待 $\mathbf{h}_{t-1}$ 完成，单个序列在时间轴上无法并行展开，GPU 算力利用率受制于序列长度 $T$，难以扩展到十亿级以上参数和百万级语料。

| 序列骨干 | 任意两位置最大信息路径 | 训练期时间轴并行度 | 自回归单步推理开销 | 核心短板 |
| :--- | :--- | :--- | :--- | :--- |
| **1D 卷积（含空洞）** | `O(T/K)` 或 `O(log_K T)` | 完全并行（所有位置同算） | `O(K d^2)`（定长窗口） | 感受野静态固定，跨超长距需很深层数 |
| **循环网络（LSTM/GRU）** | `O(T)`（逐步传递） | **不可并行**（步间强串行） | `O(d^2)`（仅维护定长状态） | 串行训练慢，超长距存在定长状态瓶颈 |
| **自注意力（Transformer）** | `O(1)`（两两直接交互） | 完全并行（掩码矩阵乘） | `O(T d)`（需读 KV Cache） | 训练与上下文计算呈 `O(T^2)` 增长 |

> 注意力机制（Bahdanau / Luong）最早正是为了打破 Seq2Seq 的定长向量瓶颈而提出：让解码器在每一步动态检索编码器全部隐藏状态；随后 Transformer 彻底移除循环递推，仅靠自注意力与位置编码实现了全并行长程建模，完整推导见 [注意力与 Transformer](attention.md)。

### 现代 `PyTorch>=2.2` 参考实现：因果空洞卷积与变长 BiLSTM 分类器

下面示例展示两类工程标准写法：左侧单边填充的因果空洞 1D 卷积块，以及结合 `pack_padded_sequence` 与遗忘门偏置正初始化的双向 LSTM 序列分类器（需安装 `torch>=2.2`）：

```python
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.nn.utils.rnn import pack_padded_sequence


class CausalDilatedConv1d(nn.Module):
    """严格因果 1D 空洞卷积：仅左侧补零 dilation * (kernel_size - 1)。"""

    def __init__(self, c_in: int, c_out: int, kernel_size: int, dilation: int = 1) -> None:
        super().__init__()
        self.left_pad = dilation * (kernel_size - 1)
        self.conv = nn.Conv1d(c_in, c_out, kernel_size=kernel_size, dilation=dilation)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, c_in, seq_len) -> 输出保持同长度 seq_len 且不泄漏未来
        x_padded = F.pad(x, (self.left_pad, 0))
        return self.conv(x_padded)


class PackedBiLSTMClassifier(nn.Module):
    """支持变长序列打包的双向 LSTM 文本分类器。"""

    def __init__(
        self,
        vocab_size: int,
        d_embed: int,
        d_hidden: int,
        n_classes: int,
        pad_id: int = 0,
    ) -> None:
        super().__init__()
        self.embed = nn.Embedding(vocab_size, d_embed, padding_idx=pad_id)
        self.lstm = nn.LSTM(
            input_size=d_embed,
            hidden_size=d_hidden,
            num_layers=2,
            batch_first=True,
            bidirectional=True,
            dropout=0.2,
        )
        self.head = nn.Linear(d_hidden * 2, n_classes)
        self._init_forget_bias(1.0)

    def _init_forget_bias(self, value: float) -> None:
        # PyTorch LSTM 门控偏置按 (i, f, g, o) 拼接，第二段 1/4 对应遗忘门
        for name, param in self.lstm.named_parameters():
            if "bias" in name:
                n = param.numel()
                with torch.no_grad():
                    param[n // 4 : n // 2].fill_(value)

    def forward(self, token_ids: torch.Tensor, lengths: torch.Tensor) -> torch.Tensor:
        emb = self.embed(token_ids)
        packed = pack_padded_sequence(
            emb, lengths.cpu(), batch_first=True, enforce_sorted=False
        )
        _, (h_n, _) = self.lstm(packed)
        # h_n 形状: (num_layers * 2, batch, d_hidden)，取顶层前向与后向末态拼接
        feat = torch.cat([h_n[-2], h_n[-1]], dim=-1)
        return self.head(feat)
```

训练与变长 `DataLoader` 组装细节见 [PyTorch 核心与模型训练实战](pytorch.md)；突破循环串行瓶颈的自注意力与位置编码见 [注意力与 Transformer](attention.md)。

## 习题

??? question "习题 1：2D 卷积输出形状、参数量与多层感受野手算"

    考虑一个面向单通道输入 `(N, 3, 64, 64)` 的三层 2D 卷积干路（均含偏置、`groups=1`、`dilation=1`）：

    - 第 1 层：`Conv2d(3, 32, kernel_size=3, stride=2, padding=1)`
    - 第 2 层：`Conv2d(32, 64, kernel_size=3, stride=2, padding=1)`
    - 第 3 层：`Conv2d(64, 64, kernel_size=3, stride=1, padding=1)`

    1. 逐层计算输出特征图的空间尺寸 $(H_{\text{out}}, W_{\text{out}})$；
    2. 计算这三层卷积合计的可训练参数量；
    3. 按递推公式计算第 3 层输出中单个空间点在原始 `64×64` 输入图像上的感受野尺寸 $R_3 \times R_3$。

    ??? note "参考解答"

        1. **逐层输出空间尺寸**（套用 $\lfloor (H_{\text{in}} + 2P - K)/S \rfloor + 1$）：
           - 第 1 层：$\lfloor (64 + 2 - 3)/2 \rfloor + 1 = 31 + 1 = 32$，输出 `(N, 32, 32, 32)`；
           - 第 2 层：$\lfloor (32 + 2 - 3)/2 \rfloor + 1 = 15 + 1 = 16$，输出 `(N, 64, 16, 16)`；
           - 第 3 层：$\lfloor (16 + 2 - 3)/1 \rfloor + 1 = 16$，输出 `(N, 64, 16, 16)`。
        2. **总可训练参数量**：
           - 第 1 层：$32 \times (3 \times 3 \times 3 + 1) = 32 \times 28 = 896$；
           - 第 2 层：$64 \times (32 \times 3 \times 3 + 1) = 64 \times 289 = 18{,}496$；
           - 第 3 层：$64 \times (64 \times 3 \times 3 + 1) = 64 \times 577 = 36{,}928$；
           - 合计：$896 + 18{,}496 + 36{,}928 = 56{,}320$。
        3. **感受野递推**（初值 $R_0 = 1, J_0 = 1$）：
           - 第 1 层（$K=3, S=2$）：$R_1 = 1 + (3 - 1)\times 1 = 3$，$J_1 = 1 \times 2 = 2$；
           - 第 2 层（$K=3, S=2$）：$R_2 = 3 + (3 - 1)\times 2 = 7$，$J_2 = 2 \times 2 = 4$；
           - 第 3 层（$K=3, S=1$）：$R_3 = 7 + (3 - 1)\times 4 = 15$，$J_3 = 4 \times 1 = 4$。
           最终第 3 层单个输出点在原图上的感受野为 `15 × 15`。

??? question "习题 2：LSTM 与 GRU 的参数量推演及遗忘门正偏置的物理意义"

    设单向单层循环网络输入维度 $D = 128$、隐藏维度 $H = 256$。

    1. 分别计算 PyTorch 中 `nn.LSTM(128, 256)` 与 `nn.GRU(128, 256)` 的精确可训练参数量（注意 PyTorch 对每个门同时保留 `bias_ih` 与 `bias_hh` 两套独立偏置）。
    2. 结合细胞状态更新式 $\mathbf{c}_t = \mathbf{f}_t \odot \mathbf{c}_{t-1} + \mathbf{i}_t \odot \tilde{\mathbf{c}}_t$，说明为什么训练初期常将 LSTM 遗忘门偏置初始化为正数（如 `1.0`）而非默认 `0.0`。

    ??? note "参考解答"

        1. **PyTorch 精确参数量**：每个门控包含输入权重 $H \times D$、隐藏权重 $H \times H$ 以及两份偏置 $2H$，即单个门为 $H(D + H + 2)$。代入 $D=128, H=256$，单个门参数量为 $256 \times (128 + 256 + 2) = 256 \times 386 = 98{,}816$。
           - `nn.LSTM(128, 256)` 含 4 组变换（输入、遗忘、候选细胞、输出）：$4 \times 98{,}816 = 395{,}264$；
           - `nn.GRU(128, 256)` 含 3 组变换（重置、更新、候选隐藏）：$3 \times 98{,}816 = 296{,}448$。
           GRU 恰好比同隐藏维度 LSTM 少 25% 的参数。
        2. **遗忘门正偏置的作用**：训练伊始权重接近零，若遗忘门偏置 $\mathbf{b}_f = \mathbf{0}$，则每步 $\mathbf{f}_t \approx \sigma(0) = 0.5$。误差沿细胞主干回传 $k$ 步会乘以约 $0.5^k$（跨 20 步就衰减到百万分之一量级），导致网络在起步阶段很难学会长期记忆。将 $\mathbf{b}_f$ 初始化为 `1.0`（$\sigma(1) \approx 0.731$）或更高，使模型默认“先记住再按数据学会遗忘”，确保训练初期远期梯度就能顺利贯通。

??? question "习题 3：用 Python 3.14 实测两层因果空洞 1D 卷积的感受野与无未来泄漏性质"

    编写纯 Python 3.14 函数 `causal_dilated_conv1d(seq, kernel, dilation)`：在输入左侧补 `dilation * (len(kernel) - 1)` 个 `0.0`，右侧不补零，做等长 1D 空洞卷积。

    将长度 `12`、仅在下标 `2` 处为 `1.0` 的单位脉冲序列依次送入两层全 `1` 卷积核：
    - 第 1 层：`kernel = [1.0, 1.0, 1.0]`，`dilation = 1`；
    - 第 2 层：`kernel = [1.0, 1.0, 1.0]`，`dilation = 2`。

    打印两层输出序列及第 2 层的非零下标集合，核对：
    1. 所有 `t < 2` 位置输出是否严格为 `0`（验证因果性）；
    2. 非零响应覆盖的总步数是否与理论感受野 $R_2 = 1 + 1\cdot(3-1) + 2\cdot(3-1) = 7$ 一致。

    ??? note "参考解答"

        ```python
        def causal_dilated_conv1d(seq: list[float], kernel: list[float], dilation: int) -> list[float]:
            k = len(kernel)
            left_pad = dilation * (k - 1)
            padded = [0.0] * left_pad + seq
            out = []
            for i in range(len(seq)):
                val = 0.0
                for m, w in enumerate(kernel):
                    val += w * padded[i + m * dilation]
                out.append(val)
            return out


        impulse = [0.0] * 12
        impulse[2] = 1.0
        h1 = causal_dilated_conv1d(impulse, [1.0, 1.0, 1.0], dilation=1)
        h2 = causal_dilated_conv1d(h1, [1.0, 1.0, 1.0], dilation=2)
        nonzero_idx = [idx for idx, v in enumerate(h2) if v != 0.0]
        print("输入脉冲:", [int(v) for v in impulse])
        print("第1层输出(d=1):", [int(v) for v in h1])
        print("第2层输出(d=2):", [int(v) for v in h2])
        print(f"非零响应下标: {nonzero_idx} (首={nonzero_idx[0]}, 尾={nonzero_idx[-1]}, 覆盖步数={len(nonzero_idx)})")
        ```

        输出：

        ```text
        输入脉冲: [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0]
        第1层输出(d=1): [0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
        第2层输出(d=2): [0, 0, 1, 1, 2, 1, 2, 1, 1, 0, 0, 0]
        非零响应下标: [2, 3, 4, 5, 6, 7, 8] (首=2, 尾=8, 覆盖步数=7)
        ```

        下标 `0` 和 `1` 严格保持 `0`，证明未来脉冲（位于下标 `2`）未向更早时刻泄漏；非零响应完整且无空洞地覆盖 `[2, 3, 4, 5, 6, 7, 8]` 共 `7` 个时间步，与递推公式 $R_2 = 1 + 2 + 4 = 7$ 严丝合缝。

## 参考资料

- [ApXML：循环神经网络与序列建模](https://apxml.com/zh/courses/rnns-and-sequence-modeling)
- [ApXML：如何构建大语言模型](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [Hochreiter & Schmidhuber (1997), *Long Short-Term Memory*, Neural Computation](https://doi.org/10.1162/neco.1997.9.8.1735)
- [Cho et al. (2014), *Learning Phrase Representations using RNN Encoder–Decoder for Statistical Machine Translation*, EMNLP](https://arxiv.org/abs/1406.1078)
- [Sutskever, Vinyals & Le (2014), *Sequence to Sequence Learning with Neural Networks*, NeurIPS](https://arxiv.org/abs/1409.3215)
- [PyTorch Documentation: Recurrent and Convolution Layers (`torch.nn`)](https://pytorch.org/docs/stable/nn.html#recurrent-layers)
