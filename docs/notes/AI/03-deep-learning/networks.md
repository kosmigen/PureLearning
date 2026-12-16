# 神经网络与前向传播

本文整理前馈神经网络的结构基础与前向计算机制：从单层感知机的线性可分边界到多层感知机（MLP）的特征变换、常用非线性激活函数（Sigmoid、Tanh、ReLU 及其变体、GELU、SiLU 与 SwiGLU）的导数与梯度行为、批量矩阵前向传播的张量形状与参数量推导、输出层与损失函数配对，以及保证深层信号稳定传播的 Xavier 与 Kaiming 参数初始化理论。纯标准库示例均在 Python 3.14 下可直接运行，文末附现代 `PyTorch>=2.2` 模块实现参考。

## 从感知机到多层感知机（MLP）

单个**人工神经元**先对输入向量 $\mathbf{x} \in \mathbb{R}^{d}$ 做加权求和并加上偏置（仿射变换），再经过非线性**激活函数** $\phi(\cdot)$ 输出激活值：

$$
z = \mathbf{w}^\top \mathbf{x} + b = \sum_{i=1}^{d} w_i x_i + b, \qquad a = \phi(z)
$$

其中权重 $\mathbf{w}$ 决定各输入特征的贡献方向与大小，偏置 $b$ 决定神经元被激活的阈值位置。

### 单层感知机的线性边界与 XOR 局限

最早的**感知机（Perceptron）**使用阶跃函数 $\phi(z) = \mathbb{I}(z > 0)$ 执行二分类。决策边界 $\mathbf{w}^\top \mathbf{x} + b = 0$ 在输入空间中是一张超平面，因此单层感知机只能表示**线性可分**函数。

经典的**异或（XOR）**真值表立刻暴露了这一局限：输入 $(0, 0)$ 与 $(1, 1)$ 输出 `0`，$(0, 1)$ 与 $(1, 0)$ 输出 `1`。假设存在线性边界 $w_1 x_1 + w_2 x_2 + b$ 将两类分开，令正类严格大于 0、负类严格小于 0，则必须同时满足四条不等式：

$$
b < 0, \qquad w_1 + w_2 + b < 0, \qquad w_1 + b > 0, \qquad w_2 + b > 0
$$

将前两条相加得到 $w_1 + w_2 + 2b < 0$，将后两条相加得到 $w_1 + w_2 + 2b > 0$，直接推出矛盾。平面上没有任何一条直线能把对角上的两组点分开。

### 为什么必须加入非线性激活函数

如果试图通过“把多个线性层叠在一起”来增加表达力，第一层 $H = X W_1 + \mathbf{b}_1$ 紧接第二层 $\hat{Y} = H W_2 + \mathbf{b}_2$，展开后仍坍缩为单层仿射变换：

$$
\hat{Y} = (X W_1 + \mathbf{b}_1) W_2 + \mathbf{b}_2 = X (W_1 W_2) + (\mathbf{b}_1 W_2 + \mathbf{b}_2) = X W_{\text{eq}} + \mathbf{b}_{\text{eq}}
$$

无论堆叠多少层纯线性映射，表达范围都不会超过单层线性模型。在隐藏层之间插入非线性激活函数 $\phi$ 后，每一层都能把输入空间折叠、拉伸并重新排布：例如对单个 ReLU 单元 $h(x) = \max(0, w x + b)$，输入跨过折点 $-b/w$ 时斜率发生跳变；把多个不同折点与权重的隐藏单元组合起来，**多层感知机（MLP）**就能先将线性不可分的原始样本映射到高维线性可分表示空间，再由输出层用一张超平面完成划分或回归。

```mermaid
flowchart LR
    IN["输入批次 X (B, d_in)"] --> L1["线性层 1: Z1 = X W1 + b1"]
    L1 --> A1["非线性激活: H1 = phi(Z1) (B, d_1)"]
    A1 --> L2["线性层 2: Z2 = H1 W2 + b2"]
    L2 --> A2["非线性激活: H2 = phi(Z2) (B, d_2)"]
    A2 --> OUT["输出层: Y_hat = H2 W3 + b3 (B, d_out)"]
```

> 万能逼近定理说明，只要隐藏层宽度足够大，含单隐藏层的非多项式激活前馈网络即可在紧集上以任意精度逼近任意连续函数。但定理只保证“存在这样的权重”，不保证小样本下容易被梯度下降找到；相比极宽的浅层网络，适当增加深度往往能用指数级更少的参数表达层次化特征组合。

## 非线性激活函数全景与梯度特性

激活函数不仅决定网络的非线性表达形态，更直接控制反向传播时的梯度传导效率（反向传播链式法则详见 [反向传播与训练动态](backprop.md)）。

### 常见激活函数与门控块对比

| 激活函数 | 数学表达式 | 输出值域 | 关键导数与性质 | 典型位置与取舍 |
| :--- | :--- | :--- | :--- | :--- |
| **Sigmoid** | $\sigma(z) = \frac{1}{1+e^{-z}}$ | `(0, 1)` | $\sigma'(z) = \sigma(z)(1-\sigma(z)) \le 0.25$；输出非零中心，两端强饱和导致深层梯度消失 | 现代隐藏层已弃用；保留用于二分类概率输出与门控权重 |
| **Tanh** | $\tanh(z) = \frac{e^z - e^{-z}}{e^z + e^{-z}}$ | `(-1, 1)` | $\tanh'(z) = 1 - \tanh^2(z) \in (0, 1]$；零中心优于 Sigmoid，但 $\lvert z \rvert$ 大时仍饱和 | 传统 RNN / LSTM 状态门控、部分有界输出层 |
| **ReLU** | $\max(0, z)$ | `[0, +∞)` | 正半轴导数恒为 `1`、计算极快、产生稀疏激活；负半轴导数为 `0`，存在“死亡 ReLU”风险 | CNN 与经典 MLP 隐藏层默认起点 |
| **Leaky ReLU / PReLU** | $\max(\alpha z, z)$（常取 $\alpha=0.01$） | `(-∞, +∞)` | 负半轴保留非零小斜率 $\alpha$（PReLU 将 $\alpha$ 设为可学习参数），缓解神经元永久失活 | 深度 CNN、GAN 与对死亡神经元敏感的网络 |
| **ELU** | $z\,(z>0)$；$\alpha(e^z-1)\,(z\le 0)$ | `(-α, +∞)` | 处处平滑且均值更贴近零，但负半轴引入指数计算开销 | 中小型表格或视觉网络实验 |
| **GELU** | $z\,\Phi(z)$（$\Phi$ 为标准正态 CDF） | `[-0.17, +∞)` | 光滑非单调，按输入相对正态分布的概率自动软门控 | BERT、GPT-2、ViT 等 Transformer 前馈网络默认激活 |
| **SiLU (Swish)** | $z\,\sigma(z)$ | `[-0.28, +∞)` | 光滑非单调，与 GELU 形态相近、计算更简单 | 现代视觉骨干（EfficientNet / ConvNeXt）与 SwiGLU 内部门控 |

### 死亡 ReLU 与现代 SwiGLU 门控前馈块

**死亡 ReLU（Dying ReLU）**发生在神经元接收的加权和 $z = \mathbf{w}^\top \mathbf{x} + b$ 对整个训练集恒为负数时：不仅前向输出恒为 `0`，局部导数也恒为 `0`，基于梯度的权重更新随之归零，该神经元难以再自行恢复。诱因通常是学习率过高把权重一步推入负区，或初始化引入过大负偏置；合理控制学习率、采用 Kaiming 初始化、或改用 Leaky ReLU / GELU / SiLU 可有效缓解。

现代大语言模型（如 LLaMA、Qwen、Mistral）的前馈子层普遍不再使用单分支 ReLU/GELU，而是采用 **SwiGLU**（Shazeer, 2020）：用两条并行线性投影分别生成“门控分支”与“值分支”，经 SiLU 激活后逐元素相乘，再通过下投影还原维度：

$$
\operatorname{SwiGLU}(\mathbf{x}) = \Bigl(\operatorname{SiLU}(\mathbf{x} W_{\text{gate}} + \mathbf{b}_g) \odot (\mathbf{x} W_{\text{up}} + \mathbf{b}_u)\Bigr) W_{\text{down}} + \mathbf{b}_d
$$

传统两矩阵 FFN（`d -> 4d -> d`）的参数量为 $8 d^2$；SwiGLU 包含三个投影矩阵（$W_{\text{gate}}, W_{\text{up}}, W_{\text{down}}$），为维持相近的总参数量与计算量（$3 d \cdot d_{\text{ff}} \approx 8 d^2$），工程上常将中间维度设为 $d_{\text{ff}} \approx \frac{8}{3} d$，并向上取整到 64 或 128 的倍数以契合 GPU 张量核心对齐要求。

### 纯标准库实测：六种激活函数值与解析导数对比

下面用 Python 3.14 标准库计算六种激活函数及其精确解析导数（GELU 直接用 `math.erf`）在 `[-4, -1, 0, 1, 4]` 处的数值：

```python
import math


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z))


def gelu(z: float) -> float:
    return 0.5 * z * (1.0 + math.erf(z / math.sqrt(2.0)))


def d_gelu(z: float) -> float:
    cdf = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    return cdf + z * pdf


def silu(z: float) -> float:
    return z * sigmoid(z)


def d_silu(z: float) -> float:
    s = sigmoid(z)
    return s * (1.0 + z * (1.0 - s))


activations = [
    ("Sigmoid", sigmoid, lambda z: sigmoid(z) * (1.0 - sigmoid(z))),
    ("Tanh", math.tanh, lambda z: 1.0 - math.tanh(z) ** 2),
    ("ReLU", lambda z: max(0.0, z), lambda z: 1.0 if z > 0.0 else 0.0),
    ("LeakyReLU", lambda z: z if z > 0.0 else 0.01 * z, lambda z: 1.0 if z > 0.0 else 0.01),
    ("GELU", gelu, d_gelu),
    ("SiLU", silu, d_silu),
]

xs = [-4.0, -1.0, 0.0, 1.0, 4.0]
print("函数        " + "  ".join(f"  x={x:+.0f} (f/f')" for x in xs))
for name, fn, dfn in activations:
    cells = [f"{fn(x):+.3f}/{dfn(x):+.3f}" for x in xs]
    print(f"{name:<10}  " + "  ".join(cells))
```

输出：

```text
函数          x=-4 (f/f')    x=-1 (f/f')    x=+0 (f/f')    x=+1 (f/f')    x=+4 (f/f')
Sigmoid     +0.018/+0.018  +0.269/+0.197  +0.500/+0.250  +0.731/+0.197  +0.982/+0.018
Tanh        -0.999/+0.001  -0.762/+0.420  +0.000/+1.000  +0.762/+0.420  +0.999/+0.001
ReLU        +0.000/+0.000  +0.000/+0.000  +0.000/+0.000  +1.000/+1.000  +4.000/+1.000
LeakyReLU   -0.040/+0.010  -0.010/+0.010  +0.000/+0.010  +1.000/+1.000  +4.000/+1.000
GELU        -0.000/-0.001  -0.159/-0.083  +0.000/+0.500  +0.841/+1.083  +4.000/+1.001
SiLU        -0.072/-0.053  -0.269/+0.072  +0.000/+0.500  +0.731/+0.928  +3.928/+1.053
```

在 `x = ±4` 处，Sigmoid 与 Tanh 的导数分别萎缩至 `0.018` 和 `0.001`，深层连乘后梯度迅速趋零；ReLU 在正半轴保持恒定单位导数 `1.000`，而在负半轴严格清零；GELU 与 SiLU 在原点附近导数为 `0.500`、在 `-1` 附近允许平滑的小幅负输出与非单调小梯度，兼顾了深层梯度通畅与原点可微性。

## 批量矩阵前向计算、形状与参数量推导

实际训练几乎从不逐条样本循环，而是把 $B$ 条样本沿行方向堆叠成一个**小批量（Mini-batch）矩阵** $X \in \mathbb{R}^{B \times d_0}$（沿用 [向量、矩阵与张量](../01-math-and-data/vectors.md) 的行样本约定），以充分利用底层 BLAS 与 GPU 矩阵乘法吞吐。

### 逐层递推与形状核对

令 $A^{(0)} = X \in \mathbb{R}^{B \times d_0}$。对第 $\ell \in \{1, \dots, L\}$ 个全连接层，权重矩阵 $W^{(\ell)} \in \mathbb{R}^{d_{\ell-1} \times d_{\ell}}$、偏置行向量 $\mathbf{b}^{(\ell)} \in \mathbb{R}^{1 \times d_{\ell}}$ 沿批次维度广播相加：

$$
Z^{(\ell)} = A^{(\ell-1)} W^{(\ell)} + \mathbf{1}_B \mathbf{b}^{(\ell)}, \qquad A^{(\ell)} = \phi^{(\ell)}\!\left(Z^{(\ell)}\right)
$$

以三层网络 `d_0 -> d_1 -> d_2 -> d_3` 为例，逐层形状、参数量与前向乘加运算量（MACs）如下：

| 层次与张量 | 矩阵 / 张量形状 | 可训练参数量 | 单批前向乘加次数 |
| :--- | :--- | :--- | :--- |
| 输入 $A^{(0)}$ | `(B, d_0)` | `0` | `0` |
| 第 1 层 $W^{(1)}, \mathbf{b}^{(1)}$ | `(d_0, d_1)` 与 `(d_1,)` | `d_0 * d_1 + d_1` | `B * d_0 * d_1` |
| 隐藏激活 $A^{(1)}$ | `(B, d_1)` | `0` | — |
| 第 2 层 $W^{(2)}, \mathbf{b}^{(2)}$ | `(d_1, d_2)` 与 `(d_2,)` | `d_1 * d_2 + d_2` | `B * d_1 * d_2` |
| 输出层 $W^{(3)}, \mathbf{b}^{(3)}$ | `(d_2, d_3)` 与 `(d_3,)` | `d_2 * d_3 + d_3` | `B * d_2 * d_3` |

两条常见核对结论：

1. **批大小 $B$ 不改变模型参数量**：它只让前向激活张量显存与单步矩阵计算量按 $B$ 线性放大。
2. **框架存储转置约定**：数学公式按行样本常写 $X W + \mathbf{b}$（权重形状 `(d_in, d_out)`），而 PyTorch `nn.Linear(in_features, out_features)` 为便于 C/CUDA 按行主序访存，将权重存成 `(d_out, d_in)` 并执行 $X W^\top + \mathbf{b}$。两者数学结果完全一致，但手动导出权重或读取 `weight.shape` 时需核对行列顺序。

### 输出层激活与损失函数配对

隐藏层追求非线性表达与梯度通畅，**输出层**则严格由预测任务的值域与概率语义决定：

| 任务类型 | 输出层维度与激活 | 训练期推荐损失 | 数值稳定提示 |
| :--- | :--- | :--- | :--- |
| **无界实数回归** | `1`（或多目标 `k`），**无激活**（恒等线性） | MSE / MAE / Huber | 若加 ReLU 会永久截断负预测值 |
| **二分类** | `1` 维原始实数得分（**Logit**），训练期无激活 | `BCEWithLogitsLoss` | 训练时直接吃 Logit（内部做 log-sum-exp 化简），推理时再套 Sigmoid 得概率 |
| **多标签分类**（标签不互斥） | `C` 维独立 Logits，训练期无激活 | `BCEWithLogitsLoss` | 每个类别独立经 Sigmoid，概率之和不必为 1 |
| **互斥多分类** | `C` 维 Logits，训练期无激活 | `CrossEntropyLoss` | 训练时禁在输出层先套 Softmax 再传交叉熵；推理时用**减去最大值的稳定 Softmax** |

对 $C$ 维 logits 向量 $\mathbf{z}$，直接计算 $\frac{e^{z_i}}{\sum_j e^{z_j}}$ 在 $z_i \ge 710$（`float64`）时会发生指数上溢；利用平移不变性先减去 $m = \max_j z_j$，即可严格避免上溢并保持概率结果数学等价：

$$
\operatorname{Softmax}(\mathbf{z})_i = \frac{e^{z_i - m}}{\sum_{j=1}^{C} e^{z_j - m}}, \qquad m = \max_j z_j
$$

### 纯标准库实测：批量 MLP 精确求解 XOR 与数值稳定 Softmax

构造一个 2-2-1 ReLU MLP（隐藏层将 $(0, 1)$ 与 $(1, 0)$ 折叠为同一隐藏点 `[1.0, 0.0]`，从而在隐藏空间变得线性可分），同时验证大数值 logits 下的稳定 Softmax：

```python
import math


def linear_forward(
    X: list[list[float]], W: list[list[float]], b: list[float]
) -> list[list[float]]:
    d_in, d_out = len(W), len(W[0])
    return [
        [sum(row[k] * W[k][j] for k in range(d_in)) + b[j] for j in range(d_out)]
        for row in X
    ]


def relu_2d(Z: list[list[float]]) -> list[list[float]]:
    return [[max(0.0, v) for v in row] for row in Z]


def stable_softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(z - m) for z in logits]
    s = sum(exps)
    return [e / s for e in exps]


X_xor = [[0.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 1.0]]
W1 = [[1.0, 1.0], [1.0, 1.0]]
b1 = [0.0, -1.0]
W2 = [[1.0], [-2.0]]
b2 = [0.0]

Z1 = linear_forward(X_xor, W1, b1)
H1 = relu_2d(Z1)
Y_hat = linear_forward(H1, W2, b2)

n_params = len(W1) * len(W1[0]) + len(b1) + len(W2) * len(W2[0]) + len(b2)
print(
    f"形状流转: X({len(X_xor)},{len(X_xor[0])}) -> H1({len(H1)},{len(H1[0])})"
    f" -> Y({len(Y_hat)},{len(Y_hat[0])})，总参数量={n_params}"
)
for x, h, y in zip(X_xor, H1, Y_hat):
    print(f"x={x} -> hidden={h} -> y_hat={y[0]:.1f}")

big_logits = [1000.0, 1001.0, 999.0]
probs = stable_softmax(big_logits)
print("大数值 logits 稳定 Softmax:", [round(p, 4) for p in probs], "总和=", round(sum(probs), 4))
```

输出：

```text
形状流转: X(4,2) -> H1(4,2) -> Y(4,1)，总参数量=9
x=[0.0, 0.0] -> hidden=[0.0, 0.0] -> y_hat=0.0
x=[0.0, 1.0] -> hidden=[1.0, 0.0] -> y_hat=1.0
x=[1.0, 0.0] -> hidden=[1.0, 0.0] -> y_hat=1.0
x=[1.0, 1.0] -> hidden=[2.0, 1.0] -> y_hat=0.0
大数值 logits 稳定 Softmax: [0.2447, 0.6652, 0.09] 总和= 1.0
```

经过第一层与 ReLU 后，原本对角分布的 4 个 XOR 顶点被映射到新空间中的三个共面点 `(0, 0)`、`(1, 0)` 与 `(2, 1)`，输出层只需简单线性组合 $h_1 - 2 h_2$ 就精确还原了全部四个异或真值。

## 参数初始化：Xavier 与 Kaiming 原理

训练开始前如何赋初值，直接决定深层网络的前向激活与反向梯度能否顺利穿透几十层。

### 为什么不能全零初始化，也不能拍脑袋设固定方差

- **全零或全常数权重导致对称性无法打破**：若同一层所有隐藏单元的权重完全相同，前向计算时它们对任何输入都会输出完全一样的激活，反向传播时收到的梯度也一模一样，所有神经元永久同步演化，整个宽度为 $d$ 的隐藏层实质退化为单个神经元。因此权重必须随机初始化打破对称（偏置项通常可以安全初始化为 `0`，因为随机权重已经打破了对称）。
- **固定标准差导致指数级方差衰减或爆炸**：设某线性神经元接收 $n_{\text{in}}$ 维零均值、独立同分布输入 $x_i$，权重 $w_i$ 零均值独立、方差为 $\operatorname{Var}(w)$ 且与输入独立，偏置为 0，则线性输出 $z = \sum_{i=1}^{n_{\text{in}}} w_i x_i$ 的方差为：

$$
\operatorname{Var}(z) = \sum_{i=1}^{n_{\text{in}}} \operatorname{Var}(w_i)\operatorname{Var}(x_i) = n_{\text{in}} \operatorname{Var}(w)\operatorname{Var}(x)
$$

经过 $L$ 层连乘后，信号方差近似按 $\bigl(n_{\text{in}} \operatorname{Var}(w)\bigr)^L$ 指数变化。只要每层缩放因子偏离 `1` 一点点，深层网络的激活就会迅速坍缩到浮点下溢或爆炸到 `NaN`。

### Xavier（Glorot）与 Kaiming（He）推导

1. **Xavier / Glorot 初始化（Glorot & Bengio, 2010）**：针对 Tanh、Sigmoid 等在原点附近近似线性且斜率为 1 的激活函数。保持前向激活方差不变要求 $\operatorname{Var}(w) = \frac{1}{n_{\text{in}}}$，保持反向梯度方差不变要求 $\operatorname{Var}(w) = \frac{1}{n_{\text{out}}}$。兼顾前后向取调和平均：

    $$
    \operatorname{Var}(w) = \frac{2}{n_{\text{in}} + n_{\text{out}}}, \qquad
    W_{\text{uniform}} \sim \mathcal{U}\!\left[-\sqrt{\frac{6}{n_{\text{in}} + n_{\text{out}}}},\; \sqrt{\frac{6}{n_{\text{in}} + n_{\text{out}}}}\right]
    $$

2. **Kaiming / He 初始化（He et al., 2015）**：ReLU 把对称零均值分布 $z$ 的负半轴全部截断为零，使激活后的二阶矩恰好减半：$\mathbb{E}[\operatorname{ReLU}(z)^2] = \frac{1}{2}\operatorname{Var}(z)$。若沿用 Xavier，每经过一层 ReLU 方差就会缩水一半。为抵消这一因子，权重方差必须放大 2 倍；推广到负斜率为 $\alpha$ 的 Leaky ReLU 时，负半轴贡献 $\frac{\alpha^2}{2}\operatorname{Var}(z)$，得到通式：

    $$
    \operatorname{Var}(w) = \frac{2}{(1 + \alpha^2)\, n_{\text{in}}} \quad (\text{ReLU 取 }\alpha = 0\text{ 得 }\frac{2}{n_{\text{in}}})
    $$

| 初始化方法 | 正态分布标准差 $\sigma$ | 均匀分布边界 $[-a, a]$ | 适配激活与结构 |
| :--- | :--- | :--- | :--- |
| **Xavier / Glorot** | $\sqrt{\frac{2}{n_{\text{in}} + n_{\text{out}}}}$ | $\sqrt{\frac{6}{n_{\text{in}} + n_{\text{out}}}}$ | 线性层、Tanh、Sigmoid |
| **Kaiming / He (`fan_in`)** | $\sqrt{\frac{2}{(1 + \alpha^2) n_{\text{in}}}}$ | $\sqrt{\frac{6}{(1 + \alpha^2) n_{\text{in}}}}$ | ReLU（$\alpha=0$）、Leaky ReLU、SwiGLU / GELU 常见近似 |
| **残差分支缩放（GPT-2 等）** | 输出投影额外乘 $\frac{1}{\sqrt{2L}}$ | — | $L$ 层 Pre-Norm Transformer 残差主干防方差随层数线性累积 |

### 纯标准库实测：10 层深度网络的方差传播对照

在 10 层、每层宽 48、批大小 32 的无归一化前馈网络上，比较 5 种初始化配置在第 1、4、7、10 层激活前张量 $Z^{(\ell)}$ 的标准差演化：

```python
import math
import random
from statistics import pstdev


def run_deep_forward(
    init_std: float, act_name: str, depth: int = 10, width: int = 48, batch: int = 32
) -> list[tuple[int, float]]:
    rng = random.Random(42)
    A = [[rng.gauss(0.0, 1.0) for _ in range(width)] for _ in range(batch)]
    stats = []
    for layer in range(1, depth + 1):
        W = [[rng.gauss(0.0, init_std) for _ in range(width)] for _ in range(width)]
        Z = [
            [sum(row[k] * W[k][j] for k in range(width)) for j in range(width)]
            for row in A
        ]
        if layer in (1, 4, 7, 10):
            flat_z = [v for row in Z for v in row]
            stats.append((layer, pstdev(flat_z)))
        if act_name == "relu":
            A = [[max(0.0, v) for v in row] for row in Z]
        else:
            A = [[math.tanh(v) for v in row] for row in Z]
    return stats


width = 48
configs = [
    ("std=0.05  + ReLU", 0.05, "relu"),
    ("std=0.50  + ReLU", 0.50, "relu"),
    ("Xavier    + Tanh", math.sqrt(1.0 / width), "tanh"),
    ("Xavier    + ReLU", math.sqrt(1.0 / width), "relu"),
    ("Kaiming   + ReLU", math.sqrt(2.0 / width), "relu"),
]

print("配置                L1_std     L4_std     L7_std     L10_std")
for name, std, act in configs:
    st = run_deep_forward(std, act, depth=10, width=width, batch=32)
    vals = "  ".join(f"{s:9.4f}" if s < 1000 else f"{s:9.2e}" for _, s in st)
    print(f"{name:<18}  {vals}")
```

输出：

```text
配置                L1_std     L4_std     L7_std     L10_std
std=0.05  + ReLU       0.3557     0.0045     0.0000     0.0000
std=0.50  + ReLU       3.5568    45.0247   462.8235   5.73e+03
Xavier    + Tanh       1.0268     0.4003     0.3010     0.2565
Xavier    + ReLU       1.0268     0.3127     0.0773     0.0230
Kaiming   + ReLU       1.4520     1.2507     0.8748     0.7373
```

对照现象一目了然：

- `std=0.05` 在第 7 层就已彻底坍缩到 `0.0000`，`std=0.50` 到第 10 层爆炸至 `5.73e+03`。
- `Xavier + ReLU` 因未补偿 ReLU 截断负半轴损失的 1/2 方差，第 10 层标准差衰减至 `0.0230`（接近 $(1/\sqrt{2})^{9} \approx 0.044$ 量级）。
- `Xavier + Tanh` 与 `Kaiming + ReLU` 将信号稳定维持在健康量级（`Kaiming + ReLU` 第 1 层为 `1.4520` $\approx \sqrt{2}$ 是因为原始高斯输入尚未经 ReLU 截断，此后逐层方差稳定在接近 1 的常数水平）。

## 现代 `PyTorch>=2.2` 模块与 SwiGLU 实现参考

在实际工程中，标准前馈网络与大模型 SwiGLU 前馈块可基于 `torch.nn.Module` 清晰封装，并显式指定参数初始化策略（需安装 `torch>=2.2`）：

```python
import torch
import torch.nn as nn
import torch.nn.functional as F


class ClassifierMLP(nn.Module):
    def __init__(self, d_in: int, d_hidden: int, n_classes: int) -> None:
        super().__init__()
        self.fc1 = nn.Linear(d_in, d_hidden)
        self.fc2 = nn.Linear(d_hidden, d_hidden)
        self.head = nn.Linear(d_hidden, n_classes)
        self._init_weights()

    def _init_weights(self) -> None:
        for layer in (self.fc1, self.fc2):
            nn.init.kaiming_normal_(layer.weight, nonlinearity="relu")
            nn.init.zeros_(layer.bias)
        nn.init.xavier_uniform_(self.head.weight)
        nn.init.zeros_(self.head.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, d_in) -> 返回未归一化 logits: (batch, n_classes)
        h = F.relu(self.fc1(x))
        h = F.relu(self.fc2(h))
        return self.head(h)


class SwiGLUFFN(nn.Module):
    """现代 Transformer 常用的三矩阵门控前馈子层（常省略偏置）。"""

    def __init__(self, d_model: int, d_ff: int) -> None:
        super().__init__()
        self.w_gate = nn.Linear(d_model, d_ff, bias=False)
        self.w_up = nn.Linear(d_model, d_ff, bias=False)
        self.w_down = nn.Linear(d_ff, d_model, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len, d_model) -> 输出同形状
        return self.w_down(F.silu(self.w_gate(x)) * self.w_up(x))
```

完成前向传播定义后，网络参数如何借助自动微分与优化器迭代更新见 [反向传播与训练动态](backprop.md)；面向变长序列与全局上下文交互的架构演进见 [序列模型](sequences.md) 与 [注意力机制](attention.md)。

## 习题

??? question "习题 1：全零初始化的危害与 SwiGLU 的维度缩放"

    1. 为什么不能把多层神经网络的权重矩阵 $W$ 全部初始化为 `0`，而偏置向量 $\mathbf{b}$ 通常却可以初始化为 `0`？
    2. 某 Transformer 隐藏维度 $d_{\text{model}} = 768$。若把传统两矩阵 FFN（中间维 $4 d_{\text{model}} = 3072$，无偏置）替换为三矩阵 SwiGLU 前馈块，要保持总参数量近似不变且中间维度对齐到 64 的倍数，SwiGLU 的中间维度 $d_{\text{ff}}$ 应设为多少？

    ??? note "参考解答"

        1. **权重全零无法打破对称性**：对于同一隐藏层的任意两个神经元 $j, k$，若初始权重行完全相同（均为 0），则无论输入 $\mathbf{x}$ 为何值，两者算出完全相同的预激活与激活值，反向传播回传到各自权重的梯度也完全一致。迭代任意多步后，两者的权重始终相等，整层 $d$ 个神经元退化为 1 个有效神经元，无法学习多样化特征。
            **偏置可以初始化为 0**：只要权重矩阵已经随机打破对称，各神经元对同一输入产生的激活与回传梯度互不相同，第一步更新后偏置就会自然分化，因此偏置初值为 0 不会引起对称锁死。
        2. 传统两矩阵无偏置 FFN 参数量为 $2 \times d_{\text{model}} \times (4 d_{\text{model}}) = 8 d_{\text{model}}^2 = 8 \times 768^2 = 4{,}718{,}592$。
            三矩阵无偏置 SwiGLU 参数量为 $3 \times d_{\text{model}} \times d_{\text{ff}}$。令两者相等：

            $$
            d_{\text{ff}} = \frac{8}{3} d_{\text{model}} = \frac{8}{3} \times 768 = 2048
            $$

            `2048` 恰好是 `64` 的整数倍（$64 \times 32 = 2048$），此时 SwiGLU 总参数量同样为 $3 \times 768 \times 2048 = 4{,}718{,}592$，与传统 $4d$ FFN 完全一致。

??? question "习题 2：三层分类 MLP 的张量形状、参数量与前向激活显存推算"

    考虑一个三层全连接多分类网络：`输入 128 -> 隐藏层 1 (256, ReLU) -> 隐藏层 2 (64, ReLU) -> 输出层 (10, 无激活 logits)`，采用 `float32`（每个标量占 4 字节），批大小 $B = 32$。

    1. 写出每层权重矩阵（按 PyTorch `(out_features, in_features)` 约定）与偏置向量的形状；
    2. 分别计算包含偏置与设置 `bias=False` 时的总可训练参数量；
    3. 估算一次前向传播需要缓存的三层输出张量 $H_1, H_2, \hat{Y}$ 合计占用多少字节（以及 KB）。

    ??? note "参考解答"

        1. 各层参数形状（PyTorch 约定）：
           - 第 1 层：$W_1$ `(256, 128)`，$b_1$ `(256,)`
           - 第 2 层：$W_2$ `(64, 256)`，$b_2$ `(64,)`
           - 输出层：$W_3$ `(10, 64)`，$b_3$ `(10,)`
        2. 参数量计算：
           - **无偏置**：$128 \times 256 + 256 \times 64 + 64 \times 10 = 32{,}768 + 16{,}384 + 640 = 49{,}792$；
           - **含偏置**：加上 $256 + 64 + 10 = 330$ 个偏置，总计 $49{,}792 + 330 = 50{,}122$。
        3. 单批前向激活元素总数（批大小 $B = 32$）：
           - $H_1$：`(32, 256)` $= 8{,}192$ 元素
           - $H_2$：`(32, 64)` $= 2{,}048$ 元素
           - $\hat{Y}$：`(32, 10)` $= 320$ 元素
           合计 $8{,}192 + 2{,}048 + 320 = 10{,}560$ 个 `float32` 标量，占 $10{,}560 \times 4 = 42{,}240$ 字节（约 `41.25 KiB`）。批大小翻倍时，上述激活显存翻倍，而模型参数量仍保持 `50,122` 不变。

??? question "习题 3：手工构造带死区的 ReLU 折线与验证 Leaky ReLU 修正初始化"

    用纯 Python 3.14 标准库完成两项小实验：

    1. 仅使用 2 个 ReLU 隐藏单元（第一层权重固定为 `1` 和 `-1`，输出层权重均为 `1`、偏置为 `0`），设定合适的第一层偏置使网络精确计算带死区的对称函数 $f(x) = \max(0, |x| - 1)$，在 `[-3.0, -1.0, 0.0, 1.0, 3.0]` 上输出隐藏激活与预测值。
    2. 在 10 层、每层宽 32、批大小 32、负斜率 $\alpha = 0.3$ 的 Leaky ReLU 网络中（第 1 层接标准正态输入采用 $\sigma = \sqrt{1/32}$，第 2～10 层分别采用未修正 ReLU Kaiming $\sqrt{2/32}$ 与修正后的 $\sqrt{2 / ((1 + \alpha^2)\cdot 32)}$，随机种子 `99`），比较第 10 层预激活张量 $Z^{(10)}$ 的标准差。

    ??? note "参考解答"

        1. 将两个隐藏单元的偏置均设为 `-1.0`，得到 $h_1(x) = \max(0, x - 1)$ 与 $h_2(x) = \max(0, -x - 1)$。当 $x \in [-1, 1]$ 时两者同为 `0`；当 $x > 1$ 时 $h_1 = x - 1, h_2 = 0$；当 $x < -1$ 时 $h_1 = 0, h_2 = -x - 1$。两者相加恰好等于 $\max(0, |x| - 1)$。
        2. 完整验证代码如下：

        ```python
        import math
        import random
        from statistics import pstdev


        def deadzone_mlp(xs_in: list[float]) -> None:
            for x in xs_in:
                h1 = max(0.0, x - 1.0)
                h2 = max(0.0, -x - 1.0)
                print(f"x={x:+4.1f}  hidden=[{h1:3.1f}, {h2:3.1f}]  y={h1 + h2:3.1f}")


        deadzone_mlp([-3.0, -1.0, 0.0, 1.0, 3.0])


        def leaky_z_std(
            init_std: float, alpha: float = 0.3, depth: int = 10, width: int = 32, batch: int = 32
        ) -> float:
            rng = random.Random(99)
            A = [[rng.gauss(0.0, 1.0) for _ in range(width)] for _ in range(batch)]
            Z = A
            for layer in range(depth):
                sd = math.sqrt(1.0 / width) if layer == 0 else init_std
                W = [[rng.gauss(0.0, sd) for _ in range(width)] for _ in range(width)]
                Z = [
                    [sum(row[k] * W[k][j] for k in range(width)) for j in range(width)]
                    for row in A
                ]
                A = [[v if v > 0.0 else alpha * v for v in row] for row in Z]
            return pstdev([v for row in Z for v in row])


        w_ex, alpha_ex = 32, 0.3
        std_plain = leaky_z_std(math.sqrt(2.0 / w_ex), alpha=alpha_ex)
        std_corr = leaky_z_std(
            math.sqrt(2.0 / ((1.0 + alpha_ex**2) * w_ex)), alpha=alpha_ex
        )
        print(f"未修正 ReLU Kaiming (alpha=0)   第 10 层 Z_std={std_plain:.4f}")
        print(f"LeakyReLU 修正 Kaiming (a=0.3)  第 10 层 Z_std={std_corr:.4f}")
        ```

        输出：

        ```text
        x=-3.0  hidden=[0.0, 2.0]  y=2.0
        x=-1.0  hidden=[0.0, 0.0]  y=0.0
        x=+0.0  hidden=[0.0, 0.0]  y=0.0
        x=+1.0  hidden=[0.0, 0.0]  y=0.0
        x=+3.0  hidden=[2.0, 0.0]  y=2.0
        未修正 ReLU Kaiming (alpha=0)   第 10 层 Z_std=1.3982
        LeakyReLU 修正 Kaiming (a=0.3)  第 10 层 Z_std=0.9488
        ```

        未修正的 ReLU Kaiming 忽略了负半轴 $\alpha = 0.3$ 保留的额外方差（每层放大 $1 + 0.3^2 = 1.09$ 倍），经过 9 次隐层递推后标准差漂移到 `1.3982`；引入分母因子 $(1 + \alpha^2)$ 后，第 10 层预激活标准差稳稳保持在 `0.9488`（接近目标尺度 `1.0`）。

## 参考资料

- [ApXML：神经网络入门](https://apxml.com/zh/courses/introduction-to-neural-networks)
- [ApXML：深度学习入门](https://apxml.com/zh/courses/introduction-to-deep-learning)
- [Glorot & Bengio (2010), *Understanding the difficulty of training deep feedforward neural networks*, AISTATS](https://proceedings.mlr.press/v9/glorot10a.html)
- [He, Zhang, Ren & Sun (2015), *Delving Deep into Rectifiers: Surpassing Human-Level Performance on ImageNet Classification*, ICCV](https://arxiv.org/abs/1502.01852)
- [Shazeer (2020), *GLU Variants Improve Transformer*](https://arxiv.org/abs/2002.05202)
- [PyTorch Documentation: `torch.nn.init`](https://pytorch.org/docs/stable/nn.init.html)
