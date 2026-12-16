# 微积分、梯度下降与优化器

本文系统梳理机器学习训练依赖的微积分与数值优化基础：偏导数与梯度向量、方向导数与海森矩阵、链式法则与计算图、批量与小批量梯度下降、从 Momentum 到 AdamW 的优化器演进，以及学习率调度与梯度稳定性控制。纯标准库示例以 Python 3.14 为基准可直接运行；文末附现代 PyTorch 2.x（`torch>=2.0`）工程配置参考。

## 导数、偏导与梯度向量

训练参数化模型的核心是极小化标量损失函数 $L(\theta)$。微积分回答两个直接问题：在当前参数附近，朝哪个方向移动能让损失下降最快；以及单步可以迈多大而不发散。

### 单变量导数与步长稳定性边界

对于单变量可微函数 $L(w)$，导数刻画自变量微小变动引起的瞬时变化率：

$$
L'(w) = \lim_{h \to 0} \frac{L(w + h) - L(w)}{h}
$$

一阶泰勒展开给出局部线性近似 $L(w + \Delta w) \approx L(w) + L'(w)\Delta w$。令 $\Delta w = -\eta L'(w)$（$\eta > 0$ 为学习率），只要步长足够小，损失必然下降：

$$
L(w - \eta L'(w)) \approx L(w) - \eta \bigl(L'(w)\bigr)^2 \le L(w)
$$

导数只保证局部方向正确，能否收敛取决于二阶曲率。以一般二次损失 $L(w) = \frac{1}{2} a (w - w^*)^2$（$a > 0$）为例，其导数为 $L'(w) = a(w - w^*)$。一次梯度下降更新后，参数与最优解的距离满足：

$$
w_{t+1} - w^* = (1 - \eta a)(w_t - w^*)
$$

| 学习率范围 | 误差乘数 $1 - \eta a$ | 迭代行为 |
| :--- | :--- | :--- |
| $0 < \eta < \frac{1}{a}$ | $(0, 1)$ | 在最优点同一侧单调逼近 |
| $\eta = \frac{1}{a}$ | $0$ | 一步直达最优点（牛顿步长） |
| $\frac{1}{a} < \eta < \frac{2}{a}$ | $(-1, 0)$ | 在最优点两侧交替跨越，振幅逐步衰减 |
| $\eta = \frac{2}{a}$ | $-1$ | 两侧等幅震荡，损失停滞 |
| $\eta > \frac{2}{a}$ | $(-\infty, -1)$ | 振幅指数放大，迭代发散 |

曲率 $a$ 越大，稳定学习率上界 $2/a$ 越窄。若把特征数值放大 10 倍，平方损失对权重的二阶导数 $a$ 会放大 100 倍，原有学习率会瞬间越过稳定边界。这也是线性模型与神经网络依赖特征缩放（见 [数据清洗与特征工程](preprocessing.md)）的直接数学原因。

### 偏导数、梯度与最速下降方向

实际模型包含大量参数 $\theta = (\theta_1, \theta_2, \dots, \theta_d)^\top \in \mathbb{R}^d$。固定其余分量、仅对 $\theta_j$ 求导得到偏导数 $\frac{\partial L}{\partial \theta_j}$，将全部偏导数排成列向量即梯度向量：

$$
\nabla_\theta L(\theta) = \begin{bmatrix}
\frac{\partial L}{\partial \theta_1} & \frac{\partial L}{\partial \theta_2} & \cdots & \frac{\partial L}{\partial \theta_d}
\end{bmatrix}^\top
$$

沿任意单位方向向量 $\mathbf{u}$（$\|\mathbf{u}\|_2 = 1$）的方向导数为梯度与该方向的内积：

$$
D_{\mathbf{u}} L(\theta) = \nabla_\theta L(\theta)^\top \mathbf{u} = \|\nabla_\theta L(\theta)\|_2 \cos \phi
$$

其中 $\phi$ 为 $\nabla_\theta L(\theta)$ 与 $\mathbf{u}$ 的夹角。当 $\cos\phi = 1$（即 $\mathbf{u}$ 与梯度同向）时，函数上升最快；当 $\cos\phi = -1$（即 $\mathbf{u} = -\frac{\nabla_\theta L(\theta)}{\|\nabla_\theta L(\theta)\|_2}$）时，方向导数取得最小值 $-\|\nabla_\theta L(\theta)\|_2$。因此，负梯度方向是当前位置局部下降最快的方向。

### 海森矩阵、鞍点与病态曲率

仅凭一阶条件 $\nabla_\theta L(\theta^*) = \mathbf{0}$ 只能确定驻点，无法区分极小值、极大值或鞍点。二阶偏导数构成的对称矩阵称为海森矩阵（Hessian）：

$$
H_{ij}(\theta) = \frac{\partial^2 L(\theta)}{\partial \theta_i \partial \theta_j}
$$

根据 $H(\theta^*)$ 的特征值符号可以判断驻点性质：

| 驻点类型 | 海森矩阵特征值 | 局部几何形态 | 对优化的影响 |
| :--- | :--- | :--- | :--- |
| 局部极小点 | 全部大于 0（正定） | 碗底，沿任意方向移动损失均上升 | 梯度下降的收敛目标 |
| 局部极大点 | 全部小于 0（负定） | 山顶，沿任意方向移动损失均下降 | 微小扰动即可离开 |
| 鞍点 | 有正有负（不定） | 某些方向向上弯，另一些方向向下弯 | 附近梯度极小，易造成训练长期停滞 |

在百万至千亿参数的高维非凸空间中，所有特征值同时为正的概率极低，绝大多数驻点都是鞍点而非糟糕的局部极小点。另一类常见障碍是**病态曲率**：海森矩阵最大与最小特征值之比（条件数 $\kappa = \lambda_{\max} / \lambda_{\min}$）很大，等高线呈狭长峡谷状。标准梯度下降为了不沿陡壁发散，被迫将学习率限制在 $\eta < 2/\lambda_{\max}$，导致沿平缓谷底的推进极其缓慢。

### 数值微分与解析梯度核对

推导手写梯度或验证自定义算子时，常用数值差分近似偏导数并与解析式比对：

- **前向差分**：$\frac{L(w+\varepsilon) - L(w)}{\varepsilon}$，泰勒截断误差为 `O(eps)`。
- **中心差分**：$\frac{L(w+\varepsilon) - L(w-\varepsilon)}{2\varepsilon}$，二阶项正负抵消，截断误差降为 `O(eps^2)`。

```python
import math


def loss(w: float, b: float) -> float:
    z = w * 1.5 + b
    return math.log1p(math.exp(z)) + 0.5 * w * w


w, b = 1.0, -0.5
z = w * 1.5 + b
sigmoid_z = 1.0 / (1.0 + math.exp(-z))
analytic_dw = sigmoid_z * 1.5 + w
print(f"解析梯度 dw = {analytic_dw:.10f}")

for eps in (1e-1, 1e-3, 1e-5, 1e-9, 1e-12):
    fwd = (loss(w + eps, b) - loss(w, b)) / eps
    ctr = (loss(w + eps, b) - loss(w - eps, b)) / (2.0 * eps)
    print(f"eps={eps:<6g}  前向误差={abs(fwd - analytic_dw):.2e}  中心误差={abs(ctr - analytic_dw):.2e}")
```

输出：

```text
解析梯度 dw = 2.0965878679
eps=0.1     前向误差=7.16e-02  中心误差=5.10e-04
eps=0.001   前向误差=7.21e-04  中心误差=5.11e-08
eps=1e-05   前向误差=7.21e-06  中心误差=5.91e-12
eps=1e-09   前向误差=1.46e-07  中心误差=7.57e-08
eps=1e-12   前向误差=1.79e-04  中心误差=4.27e-05
```

步长从 `1e-1` 降到 `1e-5` 时，前向差分误差按线性缩小，中心差分误差按平方缩小至 `1e-12` 量级；继续把步长压到 `1e-9` 与 `1e-12` 后，两个相近的 IEEE 754 双精度浮点数相减引发有效数字丢失（灾难性抵消），误差反而回升。工程中在 `float64` 下做中心差分梯度检验，通常取 `eps = 1e-5` 或 `1e-6`，且检验点需避开 ReLU、绝对值等分段不可微折点。

## 链式法则与计算图

多层模型是大量初等运算嵌套而成的复合函数。对单变量复合函数 $L = g(f(x))$，导数满足乘积形式 $\frac{dL}{dx} = \frac{dL}{df}\frac{df}{dx}$。当一个中间变量或参数 $x$ 通过多条路径影响最终损失 $L = L(u_1(x), u_2(x), \dots, u_m(x))$ 时，多元链式法则要求将所有分支路径的偏导贡献相加：

$$
\frac{\partial L}{\partial x} = \sum_{k=1}^{m} \frac{\partial L}{\partial u_k} \frac{\partial u_k}{\partial x}
$$

将复合函数拆成有向无环图（计算图），每个节点只需负责两件事：前向根据输入算出输出并缓存必要中间值，反向接收上游传回的梯度 $\frac{\partial L}{\partial \text{out}}$，乘以本节点局部雅可比后传给各输入。

```mermaid
flowchart LR
    X["输入 x"] --> Z1["线性变换 z1 = W1x + b1"]
    W1["参数 W1, b1"] --> Z1
    Z1 --> A1["激活 a1 = g(z1)"]
    A1 --> Z2["线性变换 z2 = W2a1 + b2"]
    W2["参数 W2, b2"] --> Z2
    Z2 --> Loss["损失 L(z2, y)"]
    Loss -.->|"反向传播 dL/dz2"| Z2
    Z2 -.->|"乘以 W2^T 得 dL/da1"| A1
    A1 -.->|"乘以 g'(z1) 得 dL/dz1"| Z1
    Z1 -.->|"汇总 dL/dW1, dL/db1"| W1
```

对于网络第 $l$ 层线性变换 $z^{[l]} = W^{[l]} a^{[l-1]} + b^{[l]}$ 与激活 $a^{[l]} = g(z^{[l]})$，记上游传入梯度 $\delta a^{[l]} = \frac{\partial L}{\partial a^{[l]}}$，逐层反向递推只需四条矩阵运算（向量化形式）：

$$
\begin{aligned}
\delta z^{[l]} &= \delta a^{[l]} \odot g'(z^{[l]}) \\
\frac{\partial L}{\partial W^{[l]}} &= \delta z^{[l]} \bigl(a^{[l-1]}\bigr)^\top, \qquad
\frac{\partial L}{\partial b^{[l]}} = \delta z^{[l]} \\
\delta a^{[l-1]} &= \bigl(W^{[l]}\bigr)^\top \delta z^{[l]}
\end{aligned}
$$

反向传播（反向模式自动微分）并不是优化算法，它的职责是以与前向传播同量级的时间复杂度一次算出全部参数的精确梯度；如何利用这些梯度修改参数，由优化器决定。完整的计算图手算、微引擎实现与训练循环细节见 [反向传播与训练循环](../03-deep-learning/backprop.md)。

## 批量梯度下降、SGD 与小批量

监督学习通常最小化训练集上的经验风险：

$$
L(\theta) = \frac{1}{N} \sum_{i=1}^{N} \ell\bigl(f_\theta(x_i), y_i\bigr)
$$

按每次计算梯度所用的样本子集 $\mathcal{B}_t$ 大小划分，梯度下降分为三种基本形态：

$$
g_t = \frac{1}{|\mathcal{B}_t|} \sum_{i \in \mathcal{B}_t} \nabla_\theta \ell\bigl(f_\theta(x_i), y_i\bigr), \qquad
\theta_{t+1} = \theta_t - \eta g_t
$$

| 变体 | 单步样本数 $\lvert \mathcal{B}_t \rvert$ | 梯度方差 | 硬件并行度 | 收敛特征与适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **批量梯度下降（BGD）** | 全部样本 $N$ | 零（精确梯度） | 受限于单卡显存上限 | 更新平滑，但大数据集单步开销极高，易滞留在鞍点 |
| **随机梯度下降（SGD）** | $1$ | 极高 | 极低，无法利用矩阵批处理 | 单步极快，噪声有助于跳出浅局部极小与鞍点，但收敛轨迹剧烈震荡 |
| **小批量梯度下降（Mini-batch）** | $B$（如 32、128、512） | 中等（方差与 $1/B$ 成正比） | 高，契合 GPU/SIMD 向量化 | 深度学习默认方案，兼顾吞吐量、显存占用与泛化能力 |

几个容易混淆的基础术语与边界条件：

- **Epoch 与 Step**：遍历完整训练集一次称为 1 个 Epoch；每次参数更新称为 1 个 Step（或 Iteration）。当样本总数为 $N$、批大小为 $B$ 时，1 个 Epoch 包含 $\lceil N / B \rceil$ 个 Step。
- **同步更新**：同一批内必须基于当前旧参数 $\theta_t$ 算出所有分量的偏导数，再统一赋值得到 $\theta_{t+1}$。若先修改 $w$ 再用新 $w$ 计算 $b$ 的偏导，会改变迭代动力学（变成坐标下降类方法）。
- **批噪声的隐式正则化**：适度的小批量梯度噪声倾向于把参数推离尖锐极小值，落入更平坦的极小区域，往往带来优于超大批量（如全批量）的测试集泛化表现。当显存不足以容纳目标大批量时，工程上通过**梯度累积**（连续若干微批次累加梯度后除以累积步数再更新）等效放大有效批大小。

## 从动量到自适应优化器

标准小批量梯度下降面临两类结构性困难：第一，不同参数对应的损失曲率相差悬殊（病态条件数），全局统一学习率难以兼顾陡峭方向与平缓方向；第二，稀疏特征或不同网络层的梯度幅值量级差异很大。现代优化器围绕**动量加速**与**逐参数自适应步长**两条主线演进。

### Momentum 与 Nesterov 加速梯度

Momentum 引入一阶速度状态 $v_t$，对历史梯度做指数加权累积（典型 $\beta = 0.9$）：

$$
v_t = \beta v_{t-1} + g_t, \qquad \theta_{t+1} = \theta_t - \eta v_t
$$

在峡谷地形中，陡壁方向梯度正负交替，历史动量相互抵消，震荡被抑制；谷底方向梯度符号一致，速度持续累加，推进速度最高可放大约 $\frac{1}{1-\beta}$ 倍。

**Nesterov 加速梯度（NAG）**在此基础上向前多看一步：先沿当前动量方向预估落点 $\tilde{\theta}_t = \theta_t - \eta \beta v_{t-1}$，在该前瞻位置求梯度再修正速度：

$$
v_t = \beta v_{t-1} + \nabla_\theta L(\theta_t - \eta \beta v_{t-1}), \qquad \theta_{t+1} = \theta_t - \eta v_t
$$

当参数即将冲过谷底爬上对侧陡坡时，前瞻梯度已提前变号，使 NAG 比普通 Momentum 更早制动，减少过冲。

### AdaGrad 与 RMSprop

**AdaGrad** 为每个参数单独累计历史梯度平方和 $G_t = G_{t-1} + g_t \odot g_t$，更新步长按其平方根倒数缩放：

$$
\theta_{t+1} = \theta_t - \frac{\eta}{\sqrt{G_t} + \epsilon} \odot g_t
$$

更新频繁的稠密特征分母大、步长自动变小；罕见的稀疏特征分母小、保留较大步长。其明显缺陷是 $G_t$ 单调非减，在深层非凸网络的长周期训练中，有效学习率会过早衰减至近乎停止。

**RMSprop** 用指数移动平均替代无界累加（典型衰减率 $\rho = 0.9$ 或 $0.99$）：

$$
s_t = \rho s_{t-1} + (1 - \rho)\, g_t \odot g_t, \qquad
\theta_{t+1} = \theta_t - \frac{\eta}{\sqrt{s_t} + \epsilon} \odot g_t
$$

分母只反映近期梯度均方根（RMS），使各维度在曲率变化时都能动态恢复合理步长。

### Adam 与 AdamW

**Adam**（Adaptive Moment Estimation）将 Momentum 的一阶矩估计与 RMSprop 的二阶矩估计合二为一，并加入初始步的偏差修正：

$$
\begin{aligned}
m_t &= \beta_1 m_{t-1} + (1 - \beta_1) g_t, \qquad
v_t = \beta_2 v_{t-1} + (1 - \beta_2) g_t \odot g_t \\
\hat{m}_t &= \frac{m_t}{1 - \beta_1^t}, \qquad
\hat{v}_t = \frac{v_t}{1 - \beta_2^t} \\
\theta_{t+1} &= \theta_t - \eta \frac{\hat{m}_t}{\sqrt{\hat{v}_t} + \epsilon}
\end{aligned}
$$

由于 $m_0 = 0, v_0 = 0$，在 $t$ 很小时（尤其是 $\beta_2 = 0.999$ 时），未经修正的 $v_t$ 严重偏向 0。除以 $1 - \beta_1^t$ 与 $1 - \beta_2^t$ 后，$\hat m_t$ 与 $\hat v_t$ 成为梯度一阶、二阶矩的无偏估计；随着 $t$ 增大，修正因子趋近于 1。

**AdamW（解耦权重衰减）**修复了 L2 正则化在自适应优化器中的耦合失真。在普通 SGD 中，给损失加上 $\frac{\lambda}{2}\|\theta\|_2^2$ 等价于每步将参数乘以 $(1 - \eta\lambda)$。但在 Adam 中，若把 L2 梯度 $\lambda \theta_t$ 直接混入 $g_t$，该惩罚项随后会被自适应分母 $\sqrt{\hat v_t}$ 缩放——梯度幅值大的参数反而获得更弱的权重衰减，正则化强度变得不可控。

AdamW 将权重衰减从梯度计算中剥离，直接作用在参数更新步骤上：

$$
\theta_{t+1} = (1 - \eta \lambda)\theta_t - \eta \frac{\hat{m}_t}{\sqrt{\hat{v}_t} + \epsilon}
$$

无论各参数历史梯度大小如何，衰减比例始终保持一致的 $\eta\lambda$。现代 Transformer、视觉模型与大语言模型预训练/微调几乎一律采用 AdamW。

### 优化器核心特性对比

| 优化器 | 维护的额外状态（每参数） | 关键超参数 | 主要优势 | 常见局限与适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **SGD** | 0 个 | $\eta$ | 显存占用最低，理论性质清晰 | 对学习率与特征尺度敏感，病态曲率下极慢 |
| **SGD + Momentum / NAG** | 1 个（$v_t$） | $\eta, \beta \approx 0.9$ | 抑制峡谷震荡，CNN 等视觉任务泛化极佳 | 仍需精细设计学习率调度与预处理 |
| **AdaGrad** | 1 个（$G_t$） | $\eta, \epsilon$ | 适合高维稀疏特征（推荐、线性文本模型） | 分母单调增长导致后期学习率枯竭 |
| **RMSprop** | 1 个（$s_t$） | $\eta, \rho \approx 0.99$ | 解决 AdaGrad 衰减问题，适应非平稳目标 | 缺少一阶动量平滑，常被 Adam/AdamW 替代 |
| **Adam** | 2 个（$m_t, v_t$） | $\eta, \beta_1=0.9, \beta_2=0.999$ | 收敛快，对初始学习率容忍度高 | 显存开销增加 2 倍参数量；叠加 L2 易泛化偏弱 |
| **AdamW** | 2 个（$m_t, v_t$） | $\eta, \lambda, \beta_1, \beta_2$ | 解耦权重衰减，泛化显著优于 Adam+L2 | 训练大参数量模型时优化器状态显存占比高 |

### 病态二次曲面实测对比

考虑二维病态二次目标 $f(x, y) = 0.5 x^2 + 50 y^2$，其海森矩阵特征值为 $\lambda_1 = 1, \lambda_2 = 100$，条件数 $\kappa = 100$。由前文稳定边界可知，标准 SGD 在此曲面上的最大稳定学习率仅为 $2 / \lambda_{\max} = 0.02$。下面从同一起点 `(4.0, 1.0)` 运行 80 步，观察各优化器表现：

```python
import math


def f(x: float, y: float) -> float:
    return 0.5 * x * x + 50.0 * y * y


def grad(x: float, y: float) -> tuple[float, float]:
    return x, 100.0 * y


def run_sgd(lr: float, steps: int = 80) -> tuple[float, float, float]:
    x, y = 4.0, 1.0
    for _ in range(steps):
        gx, gy = grad(x, y)
        x -= lr * gx
        y -= lr * gy
    return x, y, f(x, y)


def run_momentum(lr: float, beta: float = 0.9, steps: int = 80) -> tuple[float, float, float]:
    x, y = 4.0, 1.0
    vx = vy = 0.0
    for _ in range(steps):
        gx, gy = grad(x, y)
        vx = beta * vx + gx
        vy = beta * vy + gy
        x -= lr * vx
        y -= lr * vy
    return x, y, f(x, y)


def run_rmsprop(
    lr: float, rho: float = 0.9, eps: float = 1e-8, steps: int = 80
) -> tuple[float, float, float]:
    x, y = 4.0, 1.0
    sx = sy = 0.0
    for _ in range(steps):
        gx, gy = grad(x, y)
        sx = rho * sx + (1.0 - rho) * gx * gx
        sy = rho * sy + (1.0 - rho) * gy * gy
        x -= lr * gx / (math.sqrt(sx) + eps)
        y -= lr * gy / (math.sqrt(sy) + eps)
    return x, y, f(x, y)


def run_adam(
    lr: float, b1: float = 0.9, b2: float = 0.999, eps: float = 1e-8, steps: int = 80
) -> tuple[float, float, float]:
    x, y = 4.0, 1.0
    mx = my = vx = vy = 0.0
    for t in range(1, steps + 1):
        gx, gy = grad(x, y)
        mx = b1 * mx + (1.0 - b1) * gx
        my = b1 * my + (1.0 - b1) * gy
        vx = b2 * vx + (1.0 - b2) * gx * gx
        vy = b2 * vy + (1.0 - b2) * gy * gy
        mx_hat, my_hat = mx / (1.0 - b1 ** t), my / (1.0 - b1 ** t)
        vx_hat, vy_hat = vx / (1.0 - b2 ** t), vy / (1.0 - b2 ** t)
        x -= lr * mx_hat / (math.sqrt(vx_hat) + eps)
        y -= lr * my_hat / (math.sqrt(vy_hat) + eps)
    return x, y, f(x, y)


for name, (x, y, val) in [
    ("SGD (lr=0.018)", run_sgd(0.018)),
    ("SGD (lr=0.021, 发散)", run_sgd(0.021)),
    ("Momentum (lr=0.018, b=0.9)", run_momentum(0.018, 0.9)),
    ("RMSprop (lr=0.10)", run_rmsprop(0.10)),
    ("Adam (lr=0.15)", run_adam(0.15)),
]:
    print(f"{name:<28} x={x:+.4f}  y={y:+.4f}  f={val:.6f}")
```

输出：

```text
SGD (lr=0.018)               x=+0.9354  y=+0.0000  f=0.437450
SGD (lr=0.021, 发散)           x=+0.7323  y=+2048.4002  f=209797172.223808
Momentum (lr=0.018, b=0.9)   x=-0.0566  y=-0.0187  f=0.019059
RMSprop (lr=0.10)            x=+0.0000  y=+0.0099  f=0.004869
Adam (lr=0.15)               x=+0.0473  y=+0.0100  f=0.006071
```

现象清晰对应几何结构：SGD 在 `lr=0.018` 下沿 $y$ 轴迅速归零，但沿平缓 $x$ 轴仍停在 `0.9354`；仅将学习率抬高到 `0.021`（刚越过 `0.02`），$y$ 轴立刻震荡爆炸至 `2048.4`。相同学习率下引入 Momentum 即可把最终损失压低 20 倍以上；RMSprop 与 Adam 借助二阶矩缩放抵消了 $x$、$y$ 两轴 100 倍的曲率差异，允许使用大得多的基础学习率同时收敛两轴。

## 学习率调度与训练稳定性

固定学习率难以同时满足训练初期快速脱离随机起点与后期在谷底精细收敛的需求。现代深度学习训练通常将优化器与学习率调度、梯度裁剪以及合理初始化配合使用。

### 常见学习率调度策略

| 调度策略 | 核心规律 | 典型用途与边界 |
| :--- | :--- | :--- |
| **线性预热（Linear Warmup）** | 前 $T_w$ 步从接近 0 线性升至 $\eta_{\max}$ | 大批量训练与 Transformer 必备，防止初期梯度剧烈波动或 Adam 二阶矩估计方差过大破坏参数初始化 |
| **阶梯衰减（Step Decay）** | 每隔固定轮次将学习率乘以衰减因子（如 `0.1`） | 经典 CNN / ResNet 配方，拐点轮次需依赖经验 |
| **余弦退火（Cosine Annealing）** | 按 $\eta_{\min} + \frac{1}{2}(\eta_{\max} - \eta_{\min})(1 + \cos\frac{\pi t'}{T'})$ 平滑降至 $\eta_{\min}$ | 预热 + 余弦退火是当前视觉与语言模型的主流基线，无需手工指定多个衰减节点 |
| **按验证指标衰减（ReduceLROnPlateau）** | 验证集指标连续若干轮无改善时降低学习率 | 适合小规模实验与早停联动，不依赖预先知道总训练步数 |

当分布式训练放大全局 Batch Size 时，梯度估计方差下降，可同步调高学习率以保持收敛效率：SGD 常参考线性缩放律（批大小放大 $k$ 倍，学习率近似放大 $k$ 倍，并配合 Warmup）；Adam/AdamW 系列因逐参数归一化梯度幅值，通常采用更保守的平方根缩放（放大 $\sqrt{k}$ 倍）并在验证集上精调。

### 梯度消失、梯度爆炸与全局范数裁剪

深层网络反向传播需要连乘大量雅可比矩阵。若各层局部导数幅值持续小于 1（如深层堆叠 Sigmoid/Tanh 饱和区），传回浅层的梯度呈指数衰减，引发**梯度消失**，常用残差连接、归一化（BatchNorm / LayerNorm）与方差匹配初始化（Xavier 对应线性/Tanh，Kaiming 对应 ReLU 系列）解决。

反之，若权重奇异值或循环展开步长过大导致连乘发散，梯度瞬间飙升数个数量级，引发**梯度爆炸**甚至出现 `NaN`。**全局范数梯度裁剪（Global Norm Clipping）**先计算全部参数拼接后的梯度 $L_2$ 范数 $\|g\|_2$，超过阈值 $c$ 时按同一系数整体缩放：

$$
g_{\text{clip}} = g \cdot \min\left(1,\; \frac{c}{\|g\|_2 + \epsilon}\right)
$$

与逐元素截断（Clip by Value）不同，全局范数裁剪**保持梯度向量方向完全不变**，只限制单步最大模长，因此不会扭曲最速下降方向。

```python
import math


def warmup_cosine_lr(
    step: int,
    total_steps: int,
    warmup_steps: int,
    base_lr: float,
    min_lr: float = 0.0,
) -> float:
    if step < warmup_steps:
        return base_lr * (step + 1) / warmup_steps
    progress = (step - warmup_steps) / max(1, total_steps - warmup_steps)
    return min_lr + 0.5 * (base_lr - min_lr) * (1.0 + math.cos(math.pi * progress))


def clip_grad_norm(
    grads: list[float], max_norm: float, eps: float = 1e-6
) -> tuple[list[float], float]:
    total_norm = math.sqrt(sum(g * g for g in grads))
    coef = max_norm / (total_norm + eps)
    if coef < 1.0:
        return [g * coef for g in grads], total_norm
    return grads.copy(), total_norm


for s in (0, 2, 4, 10, 15, 20):
    lr = warmup_cosine_lr(s, total_steps=20, warmup_steps=5, base_lr=1e-3, min_lr=1e-4)
    print(f"step={s:2d}  lr={lr:.6f}")

raw_grads = [3.0, 4.0, 12.0]
clipped, norm = clip_grad_norm(raw_grads, max_norm=2.0)
clipped_norm = math.sqrt(sum(g * g for g in clipped))
print(
    f"裁剪前范数={norm:.4f}, 裁剪后={[round(g, 4) for g in clipped]}, 裁剪后范数={clipped_norm:.4f}"
)
```

输出：

```text
step= 0  lr=0.000200
step= 2  lr=0.000600
step= 4  lr=0.001000
step=10  lr=0.000775
step=15  lr=0.000325
step=20  lr=0.000100
裁剪前范数=13.0000, 裁剪后=[0.4615, 0.6154, 1.8462], 裁剪后范数=2.0000
```

### 现代 PyTorch 2.x 工程配置示例

以下片段展示深度学习训练中的标准组合（需安装 `torch>=2.0`）：将权重矩阵与偏置/归一化参数分组以豁免后者的权重衰减，使用 `SequentialLR` 串联线性预热与余弦退火，并在 `optimizer.step()` 之前执行全局范数裁剪：

```python
import torch
from torch import nn
from torch.optim import AdamW
from torch.optim.lr_scheduler import CosineAnnealingLR, LinearLR, SequentialLR

model = nn.Sequential(nn.Linear(64, 128), nn.LayerNorm(128), nn.GELU(), nn.Linear(128, 10))

# 仅对二维及以上权重矩阵施加权重衰减，偏置与归一化缩放参数豁免
decay_params = [p for n, p in model.named_parameters() if p.requires_grad and p.ndim >= 2]
no_decay_params = [p for n, p in model.named_parameters() if p.requires_grad and p.ndim < 2]

optimizer = AdamW(
    [
        {"params": decay_params, "weight_decay": 0.01},
        {"params": no_decay_params, "weight_decay": 0.0},
    ],
    lr=3e-4,
    betas=(0.9, 0.95),
)

total_steps, warmup_steps = 1000, 100
scheduler = SequentialLR(
    optimizer,
    schedulers=[
        LinearLR(optimizer, start_factor=0.01, total_iters=warmup_steps),
        CosineAnnealingLR(optimizer, T_max=total_steps - warmup_steps, eta_min=3e-5),
    ],
    milestones=[warmup_steps],
)

# 单步训练模板（省略 DataLoader 循环）
x = torch.randn(32, 64)
y = torch.randint(0, 10, (32,))
optimizer.zero_grad(set_to_none=True)
loss = nn.functional.cross_entropy(model(x), y)
loss.backward()
torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
optimizer.step()
scheduler.step()
```

> 当训练突然出现 `NaN` 或损失尖峰时，可按固定顺序排查：先检查当前批次输入与标签是否混入 `NaN`/`Inf` 或异常极值；再核对损失函数内部是否出现 `log(0)`、除零或指数溢出；随后检查学习率是否偏高或缺少 Warmup、梯度裁剪是否开启；使用 `float16` 混合精度时还需确认梯度缩放器（`GradScaler`）配置正常，或改用动态范围更宽的 `bfloat16`。

## 习题

??? question "习题 1：二次损失的稳定学习率上界与特征缩放"

    设单样本平方损失为 $L(w) = (wx - y)^2$，其中原始输入 $x = 2$、目标 $y = 6$，初始权重 $w_0 = 1$。

    1. 求出使梯度下降收敛的学习率精确区间，并计算取 $\eta = 0.125$ 时第一步更新后的权重与损失。
    2. 若将输入与目标同时改换单位放大 10 倍（$x = 20, y = 60$），最优权重依然是 $w^* = 3$，此时 $\eta = 0.125$ 还能使迭代收敛吗？新稳定上界是多少？

    ??? note "参考解答"

        **第 1 问**：求导得 $L'(w) = 2(wx - y)x = 2x^2(w - w^*)$，其中 $w^* = y/x = 3$。当 $x = 2$ 时，$L'(w) = 8(w - 3)$，对应二阶导数 $a = 8$。一次更新满足：

        $$
        w_{t+1} - 3 = (1 - 8\eta)(w_t - 3)
        $$

        收敛充要条件为 $|1 - 8\eta| < 1$，即 $0 < \eta < 0.25$。取 $\eta = 0.125 = 1/8$ 时，误差乘数为 $0$，一步即得 $w_1 = 1 - 0.125 \times (-16) = 3$，损失 $L(3) = 0$。

        **第 2 问**：当 $x = 20$ 时，二阶导数 $a = 2x^2 = 800$，相比原来放大了 100 倍。稳定区间收缩为 $0 < \eta < 2 / 800 = 0.0025$。若继续沿用 $\eta = 0.125$，误差乘数为 $1 - 800 \times 0.125 = -99$，每步误差放大 99 倍并剧烈震荡发散。这说明更改特征量纲后，要么对输入做标准化，要么重新调整学习率。

??? question "习题 2：为何在 Adam 中 L2 正则化不等价于权重衰减"

    比较标准 SGD 与 Adam 在损失函数加入 $\frac{\lambda}{2}\|\theta\|_2^2$ 后的参数更新式，推导为何在 SGD 中“L2 正则化 = 权重衰减”，而在 Adam 中二者不再等价。

    ??? note "参考解答"

        设原始任务梯度为 $g_t = \nabla_\theta L_0(\theta_t)$，加入 L2 正则化后总梯度变为 $\tilde{g}_t = g_t + \lambda \theta_t$。

        **在 SGD 中**：

        $$
        \theta_{t+1} = \theta_t - \eta(g_t + \lambda \theta_t) = (1 - \eta\lambda)\theta_t - \eta g_t
        $$

        参数直接乘以统一收缩因子 $(1 - \eta\lambda)$，因此 L2 正则化与解耦权重衰减在数学上完全等价。

        **在 Adam 中**：$\tilde{g}_t$ 同时进入一阶矩 $m_t$ 与二阶矩 $v_t$，最终更新中的惩罚项被自适应分母 $\sqrt{\hat v_t} + \epsilon$ 缩放：

        $$
        \Delta \theta_t^{\text{L2}} \propto -\eta \frac{\lambda \theta_t}{\sqrt{\hat v_t} + \epsilon}
        $$

        对于历史梯度幅值很大的参数，$\sqrt{\hat v_t}$ 较大，实际生效的衰减系数 $\frac{\eta\lambda}{\sqrt{\hat v_t}}$ 被严重削弱；而梯度较小的参数反而受到过强收缩。AdamW 将 $-\eta\lambda\theta_t$ 移出自适应缩放之外，才恢复了与梯度尺度无关的均匀权重衰减。

??? question "习题 3：用纯标准库验证 Adam+L2 与 AdamW 的衰减差异"

    构造两个初值均为 `1.0` 的参数 `w_small_grad` 与 `w_large_grad`。在第 $t$ 步（$t = 1, \dots, 200$）分别给它们施加零均值交替噪声梯度 `0.1 * sign` 与 `10.0 * sign`（其中奇数步 `sign = 1.0`，偶数步 `sign = -1.0`），在 `lr=0.01`、`wd=0.1`、`beta1=0.9`、`beta2=0.999` 下分别运行 `Adam + L2` 与 `AdamW`，打印 200 步后的参数值并解释现象。

    ??? note "参考解答"

        ```python
        import math


        def compare_adam_l2_vs_adamw(
            steps: int = 200, lr: float = 0.01, wd: float = 0.1
        ) -> None:
            for mode in ("Adam + L2", "AdamW"):
                w = [1.0, 1.0]
                m = [0.0, 0.0]
                v = [0.0, 0.0]
                b1, b2, eps = 0.9, 0.999, 1e-8
                for t in range(1, steps + 1):
                    sign = 1.0 if t % 2 else -1.0
                    grads = [0.1 * sign, 10.0 * sign]
                    for i in range(2):
                        g = grads[i] + (wd * w[i] if mode == "Adam + L2" else 0.0)
                        m[i] = b1 * m[i] + (1.0 - b1) * g
                        v[i] = b2 * v[i] + (1.0 - b2) * g * g
                        m_hat = m[i] / (1.0 - b1 ** t)
                        v_hat = v[i] / (1.0 - b2 ** t)
                        if mode == "AdamW":
                            w[i] *= 1.0 - lr * wd
                        w[i] -= lr * m_hat / (math.sqrt(v_hat) + eps)
                print(f"{mode:<10} w_small_grad={w[0]:.4f}  w_large_grad={w[1]:.4f}")


        compare_adam_l2_vs_adamw()
        ```

        输出：

        ```text
        Adam + L2  w_small_grad=0.1734  w_large_grad=0.9631
        AdamW      w_small_grad=0.8042  w_large_grad=0.8042
        ```

        在 `Adam + L2` 下，梯度量级小 100 倍的参数被压低至 `0.1734`，而梯度量级大的参数几乎未衰减（`0.9631`）；在 `AdamW` 下，两个参数的衰减比例完全一致（均约为 `0.8042`，贴近理论衰减因子 $(1 - 0.01 \times 0.1)^{200} \approx 0.8186$）。

## 参考资料

- [ApXML：机器学习微积分要点](https://apxml.com/zh/courses/calculus-essentials-machine-learning)
- [ApXML：深度学习中的模型正则化与优化](https://apxml.com/zh/courses/deep-learning-regularization-optimization)
- [Rumelhart, Hinton & Williams (1986), *Learning representations by back-propagating errors*, Nature 323](https://doi.org/10.1038/323533a0)
- [Kingma & Ba (2015), *Adam: A Method for Stochastic Optimization*](https://arxiv.org/abs/1412.6980)
- [Loshchilov & Hutter (2019), *Decoupled Weight Decay Regularization* (AdamW)](https://arxiv.org/abs/1711.05101)
- [PyTorch 官方文档：`torch.optim`](https://pytorch.org/docs/stable/optim.html)
