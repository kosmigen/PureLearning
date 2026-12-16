# 反向传播、正则化与训练优化

本文整理深度神经网络训练阶段的核心机制：从计算图与链式法则手算推导、矩阵层梯度公式与数值检验，到深层网络中的梯度消失/爆炸与梯度裁剪，再系统展开 L1/L2 与解耦权重衰减（AdamW）、反向缩放 Dropout、BatchNorm / LayerNorm / RMSNorm 归一化原理，以及早停与训练诊断策略。纯标准库示例均在 Python 3.14 下实测可复现，文末附现代 `PyTorch>=2.4` 训练组件配置参考。

## 计算图与反向传播推导

前向传播按计算顺序求出预测值与标量损失，同时缓存各节点的中间结果；**反向传播（Backpropagation）**实质是**反向模式自动微分（Reverse-mode Automatic Differentiation）**，从标量损失 $L$ 出发，沿计算图拓扑逆序反复应用链式法则，一次遍历即可求得 $L$ 对全部参数的偏导数。优化器随后依据这些梯度更新参数（优化器迭代规则见 [梯度下降与优化](../01-math-and-data/gradients.md)，前向结构与初始化见 [神经网络与前向传播](networks.md)）。

深度学习普遍采用反向模式而非前向模式自动微分，原因在于维度不对称：模型通常有数百万乃至数百亿个标量参数，输出损失却只有 `1` 个标量。前向模式每求一个参数的偏导就要重跑一次计算图，代价为参数量级；反向模式只需一次前向加一次反向，计算量与单次前向处于同一量级，代价为必须暂存前向中间激活以供反向求导使用。

### 标量计算图手算全过程

设单个样本输入 $x = 2$、目标 $y = 5$，单隐藏层网络含 1 个 ReLU 单元，初始参数 $w = 1, b = 0, v = 2$（输出层无偏置）。前向传播依次计算并缓存：

| 步骤 | 表达式 | 数值 | 局部导数 |
| :--- | :--- | ---: | :--- |
| 线性变换 | $z = w x + b$ | `2` | $\partial z/\partial w = x = 2,\; \partial z/\partial b = 1$ |
| 激活 | $h = \max(0, z)$ | `2` | $\partial h/\partial z = \mathbb{I}(z > 0) = 1$ |
| 输出 | $\hat{y} = v h$ | `4` | $\partial \hat{y}/\partial v = h = 2,\; \partial \hat{y}/\partial h = v = 2$ |
| 平方损失 | $L = (\hat{y} - y)^2$ | `1` | $\partial L/\partial \hat{y} = 2(\hat{y} - y) = -2$ |

```mermaid
flowchart LR
    X["x = 2"] --> Z["z = w*x + b = 2"]
    W["w = 1"] --> Z
    B["b = 0"] --> Z
    Z --> H["h = ReLU(z) = 2"]
    H --> YHAT["y_hat = v*h = 4"]
    V["v = 2"] --> YHAT
    YHAT --> LOSS["L = (y_hat - 5)^2 = 1"]
```

从右向左回传上游梯度 $\frac{\partial L}{\partial \hat{y}} = -2$。在乘法节点 $\hat{y} = v h$ 处，梯度按“乘以另一支路的前向缓存值”分流：

$$
\frac{\partial L}{\partial v} = \frac{\partial L}{\partial \hat{y}} \cdot h = -2 \times 2 = -4, \qquad
\frac{\partial L}{\partial h} = \frac{\partial L}{\partial \hat{y}} \cdot v = -2 \times 2 = -4
$$

穿过 $z = 2 > 0$ 的 ReLU 节点，局部导数为 `1`，因此 $\frac{\partial L}{\partial z} = -4$。继续回到第一层线性节点 $z = w x + b$：

$$
\frac{\partial L}{\partial w} = \frac{\partial L}{\partial z} \cdot x = -4 \times 2 = -8, \qquad
\frac{\partial L}{\partial b} = \frac{\partial L}{\partial z} \cdot 1 = -4
$$

反向传播结束时参数本身尚未改变。若采用学习率 $\eta = 0.01$ 的 SGD 同步更新一次，新参数为 $w = 1.08,\; b = 0.04,\; v = 2.04$，新预测 $\hat{y} = 2.04 \times (1.08 \times 2 + 0.04) = 4.488$，损失从 `1.000` 降至 `0.262`。若同一节点在前向中被多条支路复用，反向汇聚时必须将各支路传回的梯度**相加**（多变量链式法则的全微分性质）。

### 批量矩阵全连接层的反向公式

工程训练以批大小 $B$ 同步计算。设输入 $X \in \mathbb{R}^{B \times d_{\text{in}}}$、权重 $W \in \mathbb{R}^{d_{\text{out}} \times d_{\text{in}}}$、偏置 $\mathbf{b} \in \mathbb{R}^{d_{\text{out}}}$，线性层前向为 $Z = X W^\top + \mathbf{1}\mathbf{b}^\top \in \mathbb{R}^{B \times d_{\text{out}}}$。已知上游传回的梯度矩阵 $G_Z = \frac{\partial L}{\partial Z} \in \mathbb{R}^{B \times d_{\text{out}}}$，各量梯度按形状对齐即可直接写出：

$$
\frac{\partial L}{\partial W} = G_Z^\top X \in \mathbb{R}^{d_{\text{out}} \times d_{\text{in}}}, \qquad
\frac{\partial L}{\partial \mathbf{b}} = \sum_{i=1}^{B} (G_Z)_{i,:} \in \mathbb{R}^{d_{\text{out}}}, \qquad
\frac{\partial L}{\partial X} = G_Z W \in \mathbb{R}^{B \times d_{\text{in}}}
$$

其中 $\frac{\partial L}{\partial W}$ 需要前向输入 $X$，$\frac{\partial L}{\partial X}$ 需要当前权重 $W$。这也是训练显存随批大小 $B$ 和网络深度线性膨胀的根本原因：每一层都必须保留前向激活 $X$（直到该层反向计算完毕），而推理阶段无需反向传播，可以立即覆盖旧激活。

### 纯标准库实现：迷你自动微分与中心差分检验

手写自定义算子或排查反向传播公式时，常用**中心差分（Central Finite Difference）**独立验证解析梯度：

$$
\frac{\partial L}{\partial \theta_i} \approx \frac{L(\theta + \varepsilon \mathbf{e}_i) - L(\theta - \varepsilon \mathbf{e}_i)}{2\varepsilon}
$$

中心差分的截断误差为 `O(eps^2)`，通常取 $\varepsilon \in [10^{-6}, 10^{-4}]$（过小会引发浮点数相减的灾难性抵消，且测试点应避开 ReLU 在 $z=0$ 处的不可导折点）。下面用 Python 3.14 标准库构建一个标量自动微分微引擎，先核对上文手算结果，再演示初值 $w=-1$ 时 ReLU 截断梯度的现象：

```python
class Value:
    def __init__(self, data: float, parents: tuple["Value", ...] = ()) -> None:
        self.data, self.grad = float(data), 0.0
        self._backward, self._parents = (lambda: None), parents

    def __add__(self, other: "Value | float") -> "Value":
        other = other if isinstance(other, Value) else Value(other)
        out = Value(self.data + other.data, (self, other))
        def _backward() -> None:
            self.grad += out.grad
            other.grad += out.grad
        out._backward = _backward
        return out

    def __sub__(self, other: "Value | float") -> "Value":
        return self + (other * -1.0 if isinstance(other, Value) else -other)

    def __mul__(self, other: "Value | float") -> "Value":
        other = other if isinstance(other, Value) else Value(other)
        out = Value(self.data * other.data, (self, other))
        def _backward() -> None:
            self.grad += other.data * out.grad
            other.grad += self.data * out.grad
        out._backward = _backward
        return out

    def __pow__(self, power: float) -> "Value":
        out = Value(self.data**power, (self,))
        def _backward() -> None:
            self.grad += power * (self.data ** (power - 1.0)) * out.grad
        out._backward = _backward
        return out

    def relu(self) -> "Value":
        out = Value(max(0.0, self.data), (self,))
        def _backward() -> None:
            self.grad += (1.0 if self.data > 0.0 else 0.0) * out.grad
        out._backward = _backward
        return out

    def backward(self) -> None:
        topo: list[Value] = []
        visited: set[int] = set()
        def build(node: Value) -> None:
            if id(node) not in visited:
                visited.add(id(node))
                for parent in node._parents:
                    build(parent)
                topo.append(node)
        build(self)
        self.grad = 1.0
        for node in reversed(topo):
            node._backward()


def run_step(w_val: float, b_val: float, v_val: float, lr: float = 0.01) -> None:
    w, b, v = Value(w_val), Value(b_val), Value(v_val)
    y_hat = v * (w * 2.0 + b).relu()
    loss = (y_hat - 5.0) ** 2
    loss.backward()
    print(f"初值 w={w_val:+.1f} -> pred={y_hat.data:.3f}, loss={loss.data:.3f}, "
          f"grads=(dw={w.grad:+.1f}, db={b.grad:+.1f}, dv={v.grad:+.1f})")
    w_n, b_n, v_n = w_val - lr * w.grad, b_val - lr * b.grad, v_val - lr * v.grad
    pred_n = v_n * max(0.0, w_n * 2.0 + b_n)
    print(f"更新 1 步后 -> params=({w_n:.2f}, {b_n:.2f}, {v_n:.2f}), "
          f"pred={pred_n:.3f}, loss={(pred_n - 5.0) ** 2:.3f}")


def numeric_grads(params: list[float], eps: float = 1e-5) -> list[float]:
    loss_fn = lambda w, b, v: (v * max(0.0, w * 2.0 + b) - 5.0) ** 2
    grads = []
    for i in range(len(params)):
        left, right = params.copy(), params.copy()
        left[i] -= eps
        right[i] += eps
        grads.append(round((loss_fn(*right) - loss_fn(*left)) / (2.0 * eps), 5))
    return grads


run_step(1.0, 0.0, 2.0)
print("中心差分校验:", numeric_grads([1.0, 0.0, 2.0]))
run_step(-1.0, 0.0, 2.0)
```

输出：

```text
初值 w=+1.0 -> pred=4.000, loss=1.000, grads=(dw=-8.0, db=-4.0, dv=-4.0)
更新 1 步后 -> params=(1.08, 0.04, 2.04), pred=4.488, loss=0.262
中心差分校验: [-8.0, -4.0, -4.0]
初值 w=-1.0 -> pred=0.000, loss=25.000, grads=(dw=+0.0, db=+0.0, dv=+0.0)
更新 1 步后 -> params=(-1.00, 0.00, 2.00), pred=0.000, loss=25.000
```

在 `w=-1.0` 时，$z = -2 < 0$ 导致 $h = 0$。尽管损失高达 `25.0`，但 $\partial L/\partial v$ 乘以了 $h=0$，而 $\partial L/\partial w$ 与 $\partial L/\partial b$ 又被 ReLU 负半轴导数 `0` 截断，全部参数陷入停滞。

## 梯度消失、梯度爆炸与梯度裁剪

当网络加深到 $L$ 层（或在循环网络中展开 $T$ 个时间步）时，浅层隐藏状态 $\mathbf{h}^{(1)}$ 的梯度由深层到浅层的雅可比矩阵连乘构成：

$$
\frac{\partial L}{\partial \mathbf{h}^{(1)}} = \frac{\partial L}{\partial \mathbf{h}^{(L)}} \prod_{k=2}^{L} \frac{\partial \mathbf{h}^{(k)}}{\partial \mathbf{h}^{(k-1)}} = \frac{\partial L}{\partial \mathbf{h}^{(L)}} \prod_{k=2}^{L} \operatorname{diag}\!\bigl(\phi'(\mathbf{z}^{(k)})\bigr) W^{(k)}
$$

这一连乘结构决定了深层梯度的两种极端失效形态：

- **梯度消失（Vanishing Gradients）**：若每层雅可比矩阵的谱范数持续小于 `1`，连乘后梯度随深度呈指数级衰减。以 Sigmoid 为例，$\sigma'(z) \le 0.25$，即使权重接近单位尺度，穿过 20 层后梯度也会缩小至少 $0.25^{20} \approx 9 \times 10^{-13}$，浅层权重几乎无法更新。
- **梯度爆炸（Exploding Gradients）**：若权重尺度偏大且激活未饱和，每层雅可比谱范数大于 `1`，梯度随深度指数放大。一步过大的参数更新会把模型直接甩出平稳谷底，引发损失骤升甚至浮点数溢出（`NaN` / `Inf`）。

缓解梯度消失依赖**结构与初始化治理**：采用非饱和激活（ReLU / GELU / SiLU）、方差保持初始化（Xavier / Kaiming）、残差连接（$\mathbf{h}^{(k)} = \mathbf{h}^{(k-1)} + F(\mathbf{h}^{(k-1)})$ 引入恒等导数项 `I`）以及归一化层。缓解梯度爆炸除了调小学习率和预热（Warmup）外，最直接的运行期护栏是**梯度裁剪（Gradient Clipping）**。

### 逐值裁剪与全局范数裁剪

设全体可训练参数的拼接梯度向量为 $\mathbf{g}$，裁剪阈值为 $\tau > 0$：

- **逐值裁剪（Clip by Value）**：独立将每个分量限制在 $[-\tau, \tau]$ 内。缺点是各分量截断比例不同，会改变合梯度的指向。
- **全局范数裁剪（Clip by Global Norm）**：先计算全部参数梯度的联合 L2 范数 $\|\mathbf{g}\|_2 = \sqrt{\sum_p \|\nabla_p L\|_2^2}$；只有当 $\|\mathbf{g}\|_2 > \tau$ 时才按统一系数整体缩放：

$$
\mathbf{g} \leftarrow \begin{cases}
\dfrac{\tau}{\|\mathbf{g}\|_2}\, \mathbf{g}, & \|\mathbf{g}\|_2 > \tau \\
\mathbf{g}, & \|\mathbf{g}\|_2 \le \tau
\end{cases}
$$

全局范数裁剪严格保留最速下降方向，仅把步长拉回安全上限，因此是 RNN 与现代 Transformer 训练的默认做法（常见阈值 $\tau = 1.0$，大语言模型预训练常同时记录裁剪前的 `grad_norm` 曲线来提前预警训练失稳）。操作时机固定在 `loss.backward()` 之后、`optimizer.step()` 之前；若启用了 FP16 混合精度 `GradScaler`，必须先调用 `scaler.unscale_(optimizer)` 还原真实梯度尺度再裁剪（详见 [PyTorch 核心与模型训练实战](pytorch.md)）。

## 权重正则化：L1、L2 与解耦权重衰减

网络容量足够大时，模型容易把训练集的采样噪声一并记住，表现为训练损失持续下降而验证损失反升（泛化误差与交叉验证流程见 [验证与模型选择](../02-machine-learning/validation.md)）。**权重正则化**通过在目标函数中约束参数幅值，压缩假设空间的有效复杂度。

### L2 正则化、L1 正则化与弹性网络

在原始经验损失 $L_0(\theta)$ 之外加入参数范数惩罚项，得到正则化目标：

$$
L_{\text{L2}}(\theta) = L_0(\theta) + \frac{\lambda}{2} \sum_{i} w_i^2, \qquad
L_{\text{L1}}(\theta) = L_0(\theta) + \lambda \sum_{i} |w_i|
$$

两者在梯度更新与特征选择行为上的核心差异如下：

| 方法 | 惩罚项 | 对单参数 $w_i$ 的附加梯度 | 参数分布效应 | 典型适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **L2（Ridge）** | $\frac{\lambda}{2}\lVert \mathbf{w} \rVert_2^2$ | $+\lambda w_i$ | 权重整体向 `0` 收缩但很少严格为 `0`，惩罚大权重更重，抑制共线性 | 绝大多数深度学习模型的默认权重正则化 |
| **L1（Lasso）** | $\lambda\lVert \mathbf{w} \rVert_1$ | $+\lambda \operatorname{sign}(w_i)$ | 以恒定步长把小权重推向严格 `0`，产生稀疏参数 | 特征选择、稀疏线性模型或结构化稀疏探索 |
| **ElasticNet** | $\lambda_1 \lVert \mathbf{w} \rVert_1 + \frac{\lambda_2}{2}\lVert \mathbf{w} \rVert_2^2$ | $\lambda_1 \operatorname{sign}(w_i) + \lambda_2 w_i$ | 兼顾稀疏性与相关特征的分组稳定收缩 | 高维强相关表格特征的线性/浅层模型 |

工程上通常**只对权重矩阵（`weight`，维度 $\ge 2$）施加权重衰减，不对偏置 `bias` 和归一化层的缩放/平移参数（$\gamma, \beta$）施加衰减**。原因在于偏置只平移输出均值而不放大特征方差，归一化层的 $\gamma$ 负责恢复合理激活幅度，强行将其向 `0` 收缩会压制层表示能力并诱发欠拟合。

### 为什么 Adam 需要解耦权重衰减（AdamW）

在无动量普通 SGD 下，对 $L_{\text{L2}}$ 求梯度并更新得到：

$$
\mathbf{w}_{t+1} = \mathbf{w}_t - \eta\bigl(\nabla L_0(\mathbf{w}_t) + \lambda \mathbf{w}_t\bigr) = (1 - \eta \lambda)\mathbf{w}_t - \eta \nabla L_0(\mathbf{w}_t)
$$

此时“给损失加 L2 惩罚项”与“每步按比例 $(1 - \eta\lambda)$ 直接衰减权重（Weight Decay）”在数学上完全等价。但在 **Adam** 这类自适应优化器中，两者不再等价（Loshchilov & Hutter, 2019）：

- 若按传统做法把 $\lambda \mathbf{w}_t$ 并入梯度 $\mathbf{g}_t = \nabla L_0 + \lambda \mathbf{w}_t$，则该惩罚项会被一阶矩 $m_t$ 与二阶矩分母 $\sqrt{\hat{v}_t} + \epsilon$ 同步缩放。历史梯度幅值越大的参数，$\sqrt{\hat{v}_t}$ 越大，分摊到的有效权重衰减反而越弱；小梯度参数却被过度压缩。
- **AdamW** 将衰减项从梯度计算中剥离出来，先仅用原始数据梯度 $\nabla L_0$ 更新 $m_t, v_t$，再把权重衰减直接乘回参数本身：

$$
\mathbf{w}_{t+1} = (1 - \eta \lambda)\mathbf{w}_t - \eta \frac{\hat{m}_t}{\sqrt{\hat{v}_t} + \epsilon}
$$

下面用 Python 3.14 在零均值交替梯度（不同幅值 `0.1 / 1.0 / 10.0`）上运行 20 步，直接观察耦合 L2 的 Adam 与解耦 AdamW 的收缩行为差异：

```python
import math

def run_adam_vs_adamw(amp: float, steps: int = 20, w0: float = 1.0,
                      lr: float = 0.05, wd: float = 0.1) -> tuple[float, float]:
    b1, b2, eps = 0.9, 0.999, 1e-8
    w_l2 = w_aw = w0
    m_l2 = v_l2 = m_aw = v_aw = 0.0
    for t in range(1, steps + 1):
        g = amp if t % 2 == 1 else -amp
        g1 = g + wd * w_l2  # Adam + 耦合 L2 正则
        m_l2, v_l2 = b1 * m_l2 + (1 - b1) * g1, b2 * v_l2 + (1 - b2) * g1 * g1
        w_l2 -= lr * (m_l2 / (1 - b1**t)) / (math.sqrt(v_l2 / (1 - b2**t)) + eps)
        m_aw, v_aw = b1 * m_aw + (1 - b1) * g, b2 * v_aw + (1 - b2) * g * g  # AdamW 解耦
        w_aw = w_aw * (1.0 - lr * wd) - lr * (m_aw / (1 - b1**t)) / (math.sqrt(v_aw / (1 - b2**t)) + eps)
    return w_l2, w_aw

for amp in (0.1, 1.0, 10.0):
    w_l2, w_aw = run_adam_vs_adamw(amp)
    print(f"梯度幅值 amp={amp:<4} -> 20步后 Adam+L2: w={w_l2:.4f} | AdamW: w={w_aw:.4f}")
```

输出：

```text
梯度幅值 amp=0.1  -> 20步后 Adam+L2: w=0.3809 | AdamW: w=0.8267
梯度幅值 amp=1.0  -> 20步后 Adam+L2: w=0.8306 | AdamW: w=0.8267
梯度幅值 amp=10.0 -> 20步后 Adam+L2: w=0.9065 | AdamW: w=0.8267
```

不论数据梯度幅值横跨两个数量级，AdamW 对权重实施了严格一致的衰减（均稳定收缩至 `0.8267`）；而耦合 L2 的 Adam 在小梯度维度上严重过衰减（`0.3809`），在大梯度维度上衰减显著不足（`0.9065`）。

## Dropout 与反向缩放机制

深层全连接层容易出现**特征协同适应（Co-adaptation）**：某些隐藏单元只有在特定同伴同时激活时才有效，导致模型依赖脆弱的局部组合而非稳健表征。**Dropout**（Srivastava et al., 2014）在每次训练前向传播中，以丢弃概率 $p$ 随机将隐藏激活置零，迫使每个神经元在随机缺失同伴的条件下仍能独立提取有用信号；从集成视角看，这近似于在共享权重下同时训练指数级数量的子网络并在推理期取近似均值。

### 反向缩放（Inverted Dropout）为什么成为标准

如果训练阶段仅做简单掩码 $\mathbf{m} \odot \mathbf{h}$（其中 $m_i \sim \operatorname{Bernoulli}(1-p)$），训练期激活期望为 $(1-p)\mathbf{h}$；到了推理期不再丢弃任何单元，输出期望变为 $\mathbf{h}$，比训练期放大了 $\frac{1}{1-p}$ 倍，必须在推理图中额外乘以 $(1-p)$ 补偿。

主流框架统一采用**反向缩放 Dropout（Inverted Dropout）**：把缩放前移到训练阶段，除以保留概率 $(1 - p)$，反向传播也复用同一张掩码与缩放系数：

$$
\tilde{\mathbf{h}} = \frac{\mathbf{m} \odot \mathbf{h}}{1 - p}, \qquad \mathbb{E}[\tilde{\mathbf{h}}] = \frac{(1 - p)\mathbf{h}}{1 - p} = \mathbf{h}
$$

这样推理阶段（`model.eval()`）的 Dropout 层就是纯恒等映射，既零额外计算开销，也不必为推理单独改动前向代码。

### 不同架构中的 Dropout 放置取舍

- **全连接分类头 / 中小规模 MLP**：常见 $p \in [0.1, 0.5]$，置于线性层+激活之后，输入层若使用则取更小值（如 `0.1`）。
- **卷积特征图**：空间上相邻像素高度相关，逐元素丢弃很容易被邻近像素补齐。更有效的是 **Spatial Dropout（`nn.Dropout2d`）**，以概率 $p$ 将整个特征通道置零，或改用数据增强与 DropPath（Stochastic Depth）。
- **循环网络**：不宜在循环隐藏状态的每一步重新采样独立掩码（会打断长期记忆传播），通常只作用于非循环的层间连接，或在同一序列所有时间步复用同一掩码（Variational Dropout）。
- **大规模预训练语言模型**：当训练 token 规模远超参数量且每个样本仅遍历一到两遍时，欠拟合比过拟合更显著，现代大模型预训练普遍把 Dropout 设为 `0.0`，仅在下游小数据微调时按需开启 `0.05`～`0.1`。

### 纯标准库实测：反向缩放期望与全局范数裁剪方向保持

下面用 Python 3.14 同步验证两件事：反向缩放 Dropout 如何对齐训练与推理期望，以及全局范数裁剪如何相对逐值裁剪严格保持梯度方向：

```python
import math, random

rng, h, p = random.Random(42), [2.0] * 10_000, 0.5
mask = [1.0 if rng.random() >= p else 0.0 for _ in h]
naive_train = [x * m for x, m in zip(h, mask)]
inverted_train = [x * m / (1.0 - p) for x, m in zip(h, mask)]
print(f"推理期真实均值: {sum(h) / len(h):.4f}")
print(f"无缩放 Dropout 训练均值: {sum(naive_train) / len(naive_train):.4f}")
print(f"反向缩放 Dropout 训练均值: {sum(inverted_train) / len(inverted_train):.4f}")

g, max_norm, clip_val = [3.0, 4.0], 1.0, 0.5
norm = math.hypot(*g)
g_norm_clip = [v * (max_norm / norm) for v in g] if norm > max_norm else g
g_val_clip = [max(-clip_val, min(clip_val, v)) for v in g]
print(f"原梯度 {g}, L2 范数={norm:.2f}, 分量比 g0/g1={g[0]/g[1]:.2f}")
print(f"全局范数裁剪: {[round(v, 4) for v in g_norm_clip]}, 范数={math.hypot(*g_norm_clip):.2f}, 分量比={g_norm_clip[0]/g_norm_clip[1]:.2f}")
print(f"逐值裁剪(±0.5): {g_val_clip}, 范数={math.hypot(*g_val_clip):.2f}, 分量比={g_val_clip[0]/g_val_clip[1]:.2f}")
```

输出：

```text
推理期真实均值: 2.0000
无缩放 Dropout 训练均值: 1.0020
反向缩放 Dropout 训练均值: 2.0040
原梯度 [3.0, 4.0], L2 范数=5.00, 分量比 g0/g1=0.75
全局范数裁剪: [0.6, 0.8], 范数=1.00, 分量比=0.75
逐值裁剪(±0.5): [0.5, 0.5], 范数=0.71, 分量比=1.00
```

## 归一化层：BatchNorm、LayerNorm 与 RMSNorm

训练深层网络时，浅层参数每次更新都会改变深层输入激活的均值与尺度分布；归一化层将中间激活约束在稳定尺度内，同时显著平滑损失曲面的局部 Lipschitz 常数（Santurkar et al., 2018），允许使用更大的学习率并降低对初始化的敏感度。

### BatchNorm 的前向、反向与训练/推理切换

**批归一化（Batch Normalization, BN）**（Ioffe & Szegedy, 2015）针对每个特征维度（对全连接层是每个输出神经元；对 2D 卷积是每个通道，跨 `(N, H, W)` 联合统计），在当前小批量 $\mathcal{B} = \{x_1, \dots, x_m\}$ 上执行四步变换：

$$
\mu_{\mathcal{B}} = \frac{1}{m}\sum_{i=1}^{m} x_i, \qquad
\sigma_{\mathcal{B}}^2 = \frac{1}{m}\sum_{i=1}^{m}(x_i - \mu_{\mathcal{B}})^2
$$

$$
\hat{x}_i = \frac{x_i - \mu_{\mathcal{B}}}{\sqrt{\sigma_{\mathcal{B}}^2 + \epsilon}}, \qquad
y_i = \gamma \hat{x}_i + \beta
$$

极小常数 $\epsilon$（如 `1e-5`）防止方差趋零时除零溢出；可学习缩放 $\gamma$（初值 `1`）与平移 $\beta$（初值 `0`）确保网络在需要时仍能恢复原始分布（当 $\gamma = \sqrt{\sigma_{\mathcal{B}}^2 + \epsilon}, \beta = \mu_{\mathcal{B}}$ 时可还原恒等映射）。

```mermaid
flowchart LR
    X["小批量特征 x_1..x_m"] --> MODE{"训练阶段?"}
    MODE -->|"是: 计算批统计"| BSTAT["批均值 mu_B 与批方差 sigma_B^2"]
    BSTAT --> EMA["更新移动均值与方差 running_mean / running_var"]
    BSTAT --> NORM["标准化 x_hat = (x - mu) / sqrt(var + eps)"]
    MODE -->|"否: 推理阶段"| RSTAT["读取冻结的 running_mean / running_var"]
    RSTAT --> NORM
    NORM --> AFFINE["仿射恢复 y = gamma * x_hat + beta"]
```

BatchNorm 在工程上需牢记三点机制细节：

1. **反向传播存在批内耦合**：因为 $\mu_{\mathcal{B}}$ 和 $\sigma_{\mathcal{B}}^2$ 都是批内全部样本的函数，输入梯度 $\frac{\partial L}{\partial x_i}$ 不仅含直接项 $\frac{\partial L}{\partial \hat{x}_i} \cdot \frac{1}{\sqrt{\sigma_{\mathcal{B}}^2 + \epsilon}}$，还包含穿过均值与方差回传的耦合项，最终自动满足批内零均值与正交投影性质，这也是 BN 能抑制梯度爆炸、并带来轻微隐式正则化的数学来源。
2. **训练与推理行为不同**：推理时可能只输入单条样本（$m=1$），无法计算有意义的批方差。因此训练阶段同时用指数移动平均维护全局统计量（PyTorch 默认 `momentum=0.1`）：

    $$
    \mu_{\text{run}} \leftarrow (1 - m_{\text{ema}})\mu_{\text{run}} + m_{\text{ema}}\mu_{\mathcal{B}}, \qquad \sigma_{\text{run}}^2 \leftarrow (1 - m_{\text{ema}})\sigma_{\text{run}}^2 + m_{\text{ema}} \frac{m}{m - 1}\sigma_{\mathcal{B}}^2
    $$

   推理调用 `model.eval()` 后，BN 停止更新并直接用 $\mu_{\text{run}}, \sigma_{\text{run}}^2$ 做线性缩放（部署时甚至可将 BN 与前一层卷积权重融合消除额外算子）。
3. **小批大小与序列局限**：当单卡微批大小很小（如目标检测、3D 分割中 $B=2$ 或 $4$）时，批统计估计噪声极大，此时常改用 **SyncBatchNorm**（跨卡同步统计）或按通道分组统计的 **GroupNorm**；而在变长序列任务中，各时间步统计分布不同，BN 难以适用。

### LayerNorm 与 RMSNorm

**层归一化（Layer Normalization, LN）**（Ba et al., 2016）改在**单个样本自身的特征维 $D$** 上计算均值与方差：

$$
\mu = \frac{1}{D}\sum_{j=1}^{D} x_j, \qquad
\sigma^2 = \frac{1}{D}\sum_{j=1}^{D}(x_j - \mu)^2, \qquad
y_j = \gamma_j \frac{x_j - \mu}{\sqrt{\sigma^2 + \epsilon}} + \beta_j
$$

LayerNorm 完全脱离批大小依赖，也不需要维护 `running_mean` / `running_var`，训练与推理公式完全一致，因此成为 RNN 与标准 Transformer 的标配。在深层 Transformer 中，将 LN 放在残差分支内部的 **Pre-LN**（$\mathbf{x} + F(\operatorname{LN}(\mathbf{x}))$）相比放在加法之后的 **Post-LN**（$\operatorname{LN}(\mathbf{x} + F(\mathbf{x}))$），保留了从输出直达浅层的无阻挡恒等残差通路，大幅降低训练初期对精细 Warmup 的依赖。

**均方根归一化（RMSNorm）**（Zhang & Sennrich, 2019）进一步观察到，LayerNorm 的稳定收益主要来自尺度重缩放（re-scaling）而非均值居中（re-centering），于是省去减均值与平移偏置 $\beta$，直接按向量均方根缩放：

$$
\operatorname{RMS}(\mathbf{x}) = \sqrt{\frac{1}{D}\sum_{j=1}^{D} x_j^2 + \epsilon}, \qquad
\mathbf{y} = \frac{\mathbf{x}}{\operatorname{RMS}(\mathbf{x})} \odot \mathbf{\gamma}
$$

RMSNorm 省去一次均值归约与减法读写，实测能减少归一化算子 10%～40% 的时间开销，同时保持与 LayerNorm 相当的收敛质量，已成为 LLaMA、Qwen、Mistral、Gemma 等现代大语言模型的默认归一化层。

### 三类主流归一化对比

| 特性 | BatchNorm | LayerNorm | RMSNorm |
| :--- | :--- | :--- | :--- |
| 统计归约轴（2D 表格 `(B, D)`） | 批维度 `B`（每个特征独立） | 特征维度 `D`（每个样本独立） | 特征维度 `D`（每个样本独立） |
| 统计归约轴（序列 `(B, T, D)` / 图像 `(B, C, H, W)`） | 图像跨 `(B, H, W)`，每通道独立 | 序列跨最后一维 `D`，每个 token 独立 | 序列跨最后一维 `D`，每个 token 独立 |
| 是否依赖批大小 | 强依赖（$B$ 过小时抖动大） | 无依赖（$B=1$ 完全正常） | 无依赖（$B=1$ 完全正常） |
| 训练 / 推理是否不同 | 不同（推理改用 EMA 统计量） | 完全一致 | 完全一致 |
| 可学习参数量（维数 $D$ 或通道 $C$） | $2C$（$\gamma, \beta$） | $2D$（$\gamma, \beta$） | $D$（仅 $\gamma$，无 $\beta$） |
| 典型适用架构 | CNN 视觉骨干（ResNet、ConvNet） | BERT、GPT-2、ViT、循环网络 | LLaMA、Qwen、Gemma 等现代 LLM |

> 当卷积网络因显存受限只能使用极小批大小（如 $B=1, 2$）时，可选用 **GroupNorm**（把 $C$ 个通道划为 $G$ 组，在单样本内跨 `(C/G, H, W)` 统计），既保留卷积通道分组特性，又摆脱对批大小的依赖。

### 纯标准库实测：同一批次下的三种归一化输出对比

用 Python 3.14 对同一 `(4, 3)` 特征矩阵（三列分别对应不同量级）依次执行 BatchNorm、LayerNorm 与 RMSNorm（取 $\gamma=1, \beta=0, \epsilon=10^{-5}$），核对各自对齐的统计不变量：

```python
import math

X = [[1.0, 20.0, -2.0], [3.0, 40.0, 6.0], [5.0, 30.0, 2.0], [7.0, 70.0, 2.0]]
eps, B, D = 1e-5, len(X), len(X[0])

bn_out = [[0.0] * D for _ in range(B)]
for j in range(D):
    col = [X[i][j] for i in range(B)]
    mu = sum(col) / B
    inv_sd = 1.0 / math.sqrt(sum((v - mu) ** 2 for v in col) / B + eps)
    for i in range(B):
        bn_out[i][j] = (X[i][j] - mu) * inv_sd

ln_out, rms_out = [], []
for row in X:
    mu = sum(row) / D
    inv_sd = 1.0 / math.sqrt(sum((v - mu) ** 2 for v in row) / D + eps)
    ln_out.append([(v - mu) * inv_sd for v in row])
    rms = math.sqrt(sum(v * v for v in row) / D + eps)
    rms_out.append([v / rms for v in row])

fmt = lambda mat: [[round(v, 3) + 0.0 for v in row] for row in mat]
print("BatchNorm 输出:", fmt(bn_out))
print("  各列(特征)均值:", [round(sum(bn_out[i][j] for i in range(B)) / B, 4) + 0.0 for j in range(D)])
print("LayerNorm 输出:", fmt(ln_out))
print("  各行(样本)均值:", [round(sum(row) / D, 4) + 0.0 for row in ln_out])
print("RMSNorm   输出:", fmt(rms_out))
print("  各行(样本) RMS:", [round(math.sqrt(sum(v * v for v in row) / D), 4) for row in rms_out])
```

输出：

```text
BatchNorm 输出: [[-1.342, -1.069, -1.414], [-0.447, 0.0, 1.414], [0.447, -0.535, 0.0], [1.342, 1.604, 0.0]]
  各列(特征)均值: [0.0, 0.0, 0.0]
LayerNorm 输出: [[-0.548, 1.403, -0.855], [-0.795, 1.41, -0.616], [-0.584, 1.407, -0.823], [-0.625, 1.411, -0.786]]
  各行(样本)均值: [0.0, 0.0, 0.0, 0.0]
RMSNorm   输出: [[0.086, 1.721, -0.172], [0.128, 1.708, 0.256], [0.284, 1.705, 0.114], [0.172, 1.723, 0.049]]
  各行(样本) RMS: [1.0, 1.0, 1.0, 1.0]
```

BatchNorm 把每一列（同一特征跨样本）拉成零均值单位方差；LayerNorm 把每一行（同一样本跨特征）拉成零均值；RMSNorm 不平移均值，仅把每行均方根归为 `1.0`，因此原输入中的正负号得以保留（例如第一行第 1 列 `1.0` 在 LayerNorm 下因均值偏高翻为负值 `-0.548`，在 RMSNorm 下保持为正值 `0.086`）。

## 早停、训练诊断与工程组合

### 早停（Early Stopping）

即使未显式修改损失函数，迭代步数本身就控制着参数偏离初始化的有效半径。在二次损失下，早停在效果上近似于给优化轨迹施加了隐式 L2 正则化。工程实现遵循三项约定：

1. 每轮结束在独立验证集上计算核心指标（如验证损失或宏平均 F1），只有当改善幅度严格超过 `min_delta` 时，才刷新最佳记录、重置停滞计数器 `bad_epochs = 0` 并**深拷贝保存当前最佳权重**；
2. 连续 `patience` 轮无有效改善即终止训练，并恢复之前保存的最佳检查点（而非最后一轮已经过拟合的权重）；
3. 若配合余弦退火（Cosine Annealing）或重启调度，需避免把学习率尚未下降的早期平台误判为收敛，通常把 `patience` 设为足够跨过局部抖动的轮数。

### 学习曲线诊断对照

| 训练/验证曲线现象 | 最可能成因 | 优先排查与调整动作 |
| :--- | :--- | :--- |
| 训练损失高、验证损失也高，两者接近 | 欠拟合（模型容量不足、学习率过小、正则化过强） | 放宽权重衰减/Dropout、增大模型宽度或深度、延长训练并检查学习率 |
| 训练损失持续下降，验证损失先降后升 | 过拟合（记住训练噪声） | 增强数据扩增、提升权重衰减、引入早停或适度 Dropout |
| 训练损失剧烈震荡、突然飙升或出现 `NaN` | 学习率过大、梯度爆炸、数值溢出（如 FP16 下溢/上溢、除零） | 降低学习率并加入 Warmup、启用全局范数梯度裁剪、检查损失函数输入合法性 |
| 验证损失反而明显低于训练损失 | 训练期 Dropout/强数据增强增加了训练难度；或存在数据泄漏 | 先用 `model.eval()` 测一遍训练集损失核对，再严格核查数据划分是否泄漏 |
| 损失从第 1 步就纹丝不动 | 忘记调用 `optimizer.step()`、梯度断裂、标签错位或 ReLU 死亡 | 打印各层 `p.grad` 范数，检查单批过拟合实验（用 8～16 条样本验证能否将损失压到接近 `0`） |

### 工程组件组合的常见边界

- **线性/卷积层紧接 BatchNorm 时应设 `bias=False`**：前置层的偏置会在 BN 减均值操作中被精确抵消，保留它只会徒增无用参数与梯度噪声，平移自由度已由 BN 自身的 $\beta$ 完整承担。
- **Dropout 与 BatchNorm 混用的方差漂移**：若把 Dropout 放在 BatchNorm 之前，训练阶段随机丢弃会改变输入方差并污染 BN 的移动统计量，推理关闭 Dropout 后统计分布错位，可能反而伤及精度（Li et al., 2019）。如果确需同用，通常把 Dropout 放在 BN 与激活之后并调小比率（如 `0.1`～`0.2`），或直接以权重衰减 + 数据增强替代卷积骨干内的 Dropout。
- **先跑通“单批过拟合”再加正则化**：调试新模型时，先关闭 Dropout 与权重衰减，确认模型能把极小批（如 16 条样本）的损失压到接近 `0`，排除了数据管道与反向传播代码缺陷后，再逐步引入正则化与调度策略。

### 现代 `PyTorch>=2.4` 正则化与训练优化配置参考

下面示例展示现代 PyTorch 中如何把 `bias=False` + `BatchNorm`、`nn.RMSNorm`（`PyTorch>=2.4` 原生提供）、`AdamW` 参数分组（豁免 bias 与归一化参数衰减）以及全局范数梯度裁剪组合在一起（需安装 `torch>=2.4`）：

```python
import torch
import torch.nn as nn


class TabularRMSNet(nn.Module):
    """结合 bias=False + BatchNorm1d 与 Pre-RMSNorm 残差块的示例网络。"""

    def __init__(self, d_in: int, d_hidden: int, n_classes: int, dropout: float = 0.1) -> None:
        super().__init__()
        self.stem = nn.Sequential(
            nn.Linear(d_in, d_hidden, bias=False),  # 紧接 BN 时省略偏置
            nn.BatchNorm1d(d_hidden),
            nn.GELU(),
        )
        self.res = nn.Sequential(
            nn.RMSNorm(d_hidden, eps=1e-6),
            nn.Linear(d_hidden, d_hidden * 2),
            nn.GELU(),
            nn.Dropout(p=dropout),
            nn.Linear(d_hidden * 2, d_hidden),
            nn.Dropout(p=dropout),
        )
        self.head = nn.Linear(d_hidden, n_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.stem(x)
        return self.head(h + self.res(h))


def build_adamw(model: nn.Module, lr: float = 3e-4, wd: float = 1e-2) -> torch.optim.AdamW:
    """仅对二维及以上权重矩阵施加衰减，偏置与归一化参数豁免衰减。"""
    decay, no_decay = [], []
    for name, p in model.named_parameters():
        if not p.requires_grad:
            continue
        (decay if (p.ndim >= 2 and "norm" not in name.lower()) else no_decay).append(p)
    return torch.optim.AdamW(
        [{"params": decay, "weight_decay": wd}, {"params": no_decay, "weight_decay": 0.0}],
        lr=lr,
    )


def train_one_step(model, optimizer, criterion, x, y, max_norm: float = 1.0) -> tuple[float, float]:
    model.train()
    optimizer.zero_grad(set_to_none=True)
    loss = criterion(model(x), y)
    loss.backward()
    grad_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=max_norm)
    optimizer.step()
    return loss.item(), float(grad_norm)
```

完整的张量生命周期、动态计算图机制、混合精度训练循环与检查点管理见 [PyTorch 核心与模型训练实战](pytorch.md)。

## 习题

??? question "习题 1：手算死亡 ReLU 梯度阻塞与 Leaky ReLU 恢复路径"

    沿用本文单样本计算图（$x = 2, y = 5$，初始参数 $w = -1, b = 0, v = 2$，损失 $L = (\hat{y} - y)^2$）：

    1. 当激活函数为标准 ReLU 时，写出前向值 $(z, h, \hat{y}, L)$ 以及反向传播的三个梯度 $(\frac{\partial L}{\partial v}, \frac{\partial L}{\partial w}, \frac{\partial L}{\partial b})$，说明为什么损失高达 `25` 却无法更新任何参数。
    2. 若将激活函数替换为负斜率 $\alpha = 0.1$ 的 Leaky ReLU（$h = z$ 若 $z > 0$，否则 $h = 0.1 z$），重新手算前向值与三个参数的精确梯度。

    ??? note "参考解答"

        1. **标准 ReLU**：
           - 前向：$z = (-1)\times 2 + 0 = -2$，$h = \max(0, -2) = 0$，$\hat{y} = 2 \times 0 = 0$，$L = (0 - 5)^2 = 25$。
           - 反向：$\frac{\partial L}{\partial \hat{y}} = 2(0 - 5) = -10$。
             输出层梯度 $\frac{\partial L}{\partial v} = \frac{\partial L}{\partial \hat{y}} \cdot h = -10 \times 0 = 0$；
             传回隐藏层激活的梯度 $\frac{\partial L}{\partial h} = -10 \times v = -20$，但 $z = -2 < 0$ 时 ReLU 局部导数为 `0`，故 $\frac{\partial L}{\partial z} = -20 \times 0 = 0$，进而 $\frac{\partial L}{\partial w} = 0,\; \frac{\partial L}{\partial b} = 0$。三个参数梯度全部归零，参数彻底停滞。
        2. **Leaky ReLU（$\alpha = 0.1$）**：
           - 前向：$z = -2$，$h = 0.1 \times (-2) = -0.2$，$\hat{y} = 2 \times (-0.2) = -0.4$，$L = (-0.4 - 5)^2 = (-5.4)^2 = 29.16$。
           - 反向：$\frac{\partial L}{\partial \hat{y}} = 2(-0.4 - 5) = -10.8$。
             - $\frac{\partial L}{\partial v} = -10.8 \times h = -10.8 \times (-0.2) = +2.16$；
             - $\frac{\partial L}{\partial h} = -10.8 \times v = -10.8 \times 2 = -21.6$；
             - 因 $z < 0$ 时局部导数为 $\alpha = 0.1$，得 $\frac{\partial L}{\partial z} = -21.6 \times 0.1 = -2.16$；
             - 最终 $\frac{\partial L}{\partial w} = -2.16 \times x = -4.32$，$\frac{\partial L}{\partial b} = -2.16$。
           三个参数全部恢复非零梯度，沿着负梯度方向更新会增大 $w, b$，推动 $z$ 逐步回到正半轴。

??? question "习题 2：BatchNorm、LayerNorm 与 RMSNorm 的归约统计量与参数量核算"

    分别考虑以下两个常见张量场景：

    - 场景 A（视觉卷积层输出）：形状 `(B=4, C=64, H=32, W=32)`，紧接 `BatchNorm2d(64)`；
    - 场景 B（Transformer 序列隐藏态）：形状 `(B=4, T=128, D=512)`，分别对比 `LayerNorm(512)` 与 `RMSNorm(512)`。

    回答以下问题：

    1. 场景 A 中，单次训练前向要计算多少对 $(\mu, \sigma^2)$？每对统计量聚合了多少个标量元素？该层共有多少个可学习参数与多少个非可学习缓冲（`running_mean`/`running_var`）元素？
    2. 场景 B 中，`LayerNorm(512)` 与 `RMSNorm(512)` 各自按多少个独立切片计算统计量？每个切片包含多少个标量？两者的可学习参数量分别是多少？

    ??? note "参考解答"

        1. **场景 A（`BatchNorm2d(64)`）**：
           - 按通道独立统计，共计算 `64` 对 $(\mu, \sigma^2)$；
           - 每对统计量跨 `(B, H, W)` 联合归约，共聚合 $4 \times 32 \times 32 = 4{,}096$ 个标量元素；
           - 可学习参数为每通道一对 $(\gamma, \beta)$，共 $64 \times 2 = 128$ 个；
           - 移动缓冲状态为 `running_mean`（64）与 `running_var`（64），另含 1 个整型计数 `num_batches_tracked`，统计缓冲标量共 `128` 个（不计入梯度更新）。
        2. **场景 B（`(B=4, T=128, D=512)`）**：
           - 两者均对每个样本的每个时间步（token）独立统计，共 $4 \times 128 = 512$ 个独立切片，每个切片聚合最后特征维的 `512` 个标量，与批大小 $B$ 无关；
           - `LayerNorm(512)` 含逐特征的 $\gamma$ 与 $\beta$，可学习参数共 $512 \times 2 = 1{,}024$ 个；
           - `RMSNorm(512)` 省略平移偏置 $\beta$，仅保留缩放参数 $\gamma$，可学习参数为 `512` 个。

??? question "习题 3：实现带 `min_delta` 与 `patience` 的早停监视器"

    用 Python 3.14 标准库编写一个 `EarlyStopping` 类（要求支持 `patience` 和 `min_delta` 两个参数）：

    1. 只有当 `val_loss < best_loss - min_delta` 时才视为有效改善，刷新 `best_loss`、`best_epoch` 并将停滞计数 `bad_epochs` 清零；
    2. 否则 `bad_epochs += 1`，当 `bad_epochs >= patience` 时返回 `True` 触发早停。
    3. 在验证损失序列 `[0.92, 0.81, 0.74, 0.735, 0.75, 0.72]` 上以 `patience=2, min_delta=0.01` 运行，打印每轮状态并说明为什么第 4 轮（`0.735`）虽然略低于 `0.740` 仍被记作停滞。

    ??? note "参考解答"

        ```python
        import math

        class EarlyStopping:
            def __init__(self, patience: int = 2, min_delta: float = 0.01) -> None:
                self.patience, self.min_delta = patience, min_delta
                self.best_loss, self.best_epoch, self.bad_epochs = math.inf, -1, 0

            def step(self, epoch: int, val_loss: float) -> bool:
                if val_loss < self.best_loss - self.min_delta:
                    self.best_loss, self.best_epoch, self.bad_epochs = val_loss, epoch, 0
                    return False
                self.bad_epochs += 1
                return self.bad_epochs >= self.patience

        es = EarlyStopping(patience=2, min_delta=0.01)
        for ep, vl in enumerate([0.92, 0.81, 0.74, 0.735, 0.75, 0.72], start=1):
            stop = es.step(ep, vl)
            print(f"epoch={ep} val={vl:.3f} best={es.best_loss:.3f} (ep {es.best_epoch}) "
                  f"bad={es.bad_epochs} stop={stop}")
            if stop:
                break
        ```

        输出：

        ```text
        epoch=1 val=0.920 best=0.920 (ep 1) bad=0 stop=False
        epoch=2 val=0.810 best=0.810 (ep 2) bad=0 stop=False
        epoch=3 val=0.740 best=0.740 (ep 3) bad=0 stop=False
        epoch=4 val=0.735 best=0.740 (ep 3) bad=1 stop=False
        epoch=5 val=0.750 best=0.740 (ep 3) bad=2 stop=True
        ```

        第 4 轮验证损失仅比第 3 轮的 `0.740` 下降 `0.005`，未达到 `min_delta=0.01` 的有效改善门槛，因此不刷新最佳检查点并记为第 1 次停滞；第 5 轮回升至 `0.750` 后连续停滞达到 `patience=2`，触发早停并应恢复第 3 轮的权重。这也反映出早停的现实权衡：`patience` 设得过小可能在短暂平台期过早中止，错过后续（如第 6 轮 `0.720`）的进一步下降。

## 参考资料

- [ApXML：深度学习入门](https://apxml.com/zh/courses/introduction-to-deep-learning)
- [ApXML：深度学习中的模型正则化与优化](https://apxml.com/zh/courses/deep-learning-regularization-optimization)
- [Ioffe & Szegedy (2015), *Batch Normalization: Accelerating Deep Network Training by Reducing Internal Covariate Shift*, ICML](https://arxiv.org/abs/1502.03167)
- [Ba, Kiros & Hinton (2016), *Layer Normalization*](https://arxiv.org/abs/1607.06450)
- [Zhang & Sennrich (2019), *Root Mean Square Layer Normalization*, NeurIPS](https://arxiv.org/abs/1910.07467)
- [Loshchilov & Hutter (2019), *Decoupled Weight Decay Regularization* (AdamW), ICLR](https://arxiv.org/abs/1711.05101)
