# 线性代数：向量、矩阵与张量

本文整理机器学习与深度学习常用的线性代数基础，涵盖张量轴约定、向量点积与范数、矩阵乘法与线性变换、广播机制、线性方程组与数值稳定性、特征分解，以及奇异值分解（SVD）与低秩近似。文中可运行实现均使用 Python 3.14 标准库并实测核对输出；末尾另附 `NumPy` 对应 API 对照。

## 标量、向量、矩阵与张量

在机器学习里，数据与模型参数统一按多维数组组织，按轴的数量（阶数）可分为标量、向量、矩阵和高阶张量。比“总共有多少个元素”更重要的是**明确每个轴的业务语义**。

| 对象 | 阶数 | 典型形状 | 机器学习中的常见含义 |
| :--- | :--- | :--- | :--- |
| 标量（Scalar） | 0 阶 | `()` | 单个损失值、学习率、偏置项 |
| 向量（Vector） | 1 阶 | `(d,)` | 单条样本的 $d$ 维特征、词向量、输出类别分数 |
| 矩阵（Matrix） | 2 阶 | `(n, d)` 或 `(d_in, d_out)` | $n$ 条样本的特征矩阵、全连接层权重矩阵 |
| 三维张量 | 3 阶 | `(batch, seq_len, d_model)` | 一批文本或时序序列的隐状态表示 |
| 四维张量 | 4 阶 | `(batch, channels, height, width)` | PyTorch 视觉模型中的一批图像（NCHW 约定） |
| 注意力张量 | 4 阶 | `(batch, n_heads, seq_len, d_head)` | 多头自注意力拆头后的查询、键、值张量 |

`(32, 12, 64)` 与 `(32, 64, 12)` 的元素总数完全一致，但在序列模型中前者表示 12 个时间步、每步 64 维特征，后者把时间轴与特征轴颠倒了。若仅用 `reshape` 强行变形而不做 `transpose` / `permute` 换轴，程序不会报错，却会把不同时间步的数值揉进同一个特征维度。数组底层步长（`strides`）与视图机制可参见 [NumPy 数组与 pandas 表格](../../Python/05-applications/02-data-and-analytics/01-numpy-and-tabular-data.md)。

## 向量运算：点积、投影、范数与相似度

### 点积与正交投影

两个同维向量 $\mathbf{u}, \mathbf{v} \in \mathbb{R}^d$ 的点积（内积）同时具备代数与几何两种等价形式：

$$
\mathbf{u} \cdot \mathbf{v} = \mathbf{u}^\top \mathbf{v} = \sum_{i=1}^{d} u_i v_i = \|\mathbf{u}\|_2 \|\mathbf{v}\|_2 \cos\theta
$$

其中 $\theta$ 是两向量之间的夹角。由几何式立刻可得三条常用推论：

- **正交判定**：非零向量满足 $\mathbf{u}^\top \mathbf{v} = 0$ 当且仅当两者垂直（$\theta = 90^\circ$）；
- **方向对齐**：符号决定同向（$>0$）或反向（$<0$），在线性分类器 $\mathbf{w}^\top \mathbf{x} + b$ 中用于判断样本落在超平面的哪一侧；
- **标量与向量投影**：$\mathbf{u}$ 在单位方向 $\hat{\mathbf{v}} = \mathbf{v}/\|\mathbf{v}\|_2$ 上的投影长度为 $\mathbf{u}^\top \hat{\mathbf{v}}$，投影向量为 $\operatorname{proj}_{\mathbf{v}}(\mathbf{u}) = \frac{\mathbf{u}^\top \mathbf{v}}{\mathbf{v}^\top \mathbf{v}}\mathbf{v}$。主成分分析（PCA）与 Gram-Schmidt 正交化都反复使用这一操作。

### 向量范数与距离度量

**范数**用于衡量向量的“长度”或“大小”，满足非负性、齐次性与三角不等式。一般 $L_p$ 范数定义为 $\|\mathbf{x}\|_p = \left(\sum_{i=1}^d |x_i|^p\right)^{1/p}$。

| 范数 | 定义式 | 几何特征 | 机器学习常见用途 |
| :--- | :--- | :--- | :--- |
| $L_1$ 范数（曼哈顿范数） | $\lVert \mathbf{x} \rVert_1 = \sum_i \lvert x_i \rvert$ | 等值面为菱形/多面体，顶点落在坐标轴上 | Lasso 回归正则项，诱导参数稀疏化；MAE 误差 |
| $L_2$ 范数（欧氏范数） | $\lVert \mathbf{x} \rVert_2 = \sqrt{\sum_i x_i^2}$ | 等值面为球面，处处光滑可微 | Ridge 权重衰减、欧氏距离、梯度裁剪（Gradient Clipping） |
| $L_\infty$ 范数（切比雪夫范数） | $\lVert \mathbf{x} \rVert_\infty = \max_i \lvert x_i \rvert$ | 等值面为超立方体 | 对抗扰动预算限制（$\lVert \delta \rVert_\infty \le \epsilon$）、最大绝对误差 |

两个样本的距离通常用差向量的范数表示，如欧氏距离 $d_2(\mathbf{u}, \mathbf{v}) = \|\mathbf{u} - \mathbf{v}\|_2$。而在文本检索、向量库召回与推荐系统中，常用**余弦相似度**：

$$
\cos(\mathbf{u}, \mathbf{v}) = \frac{\mathbf{u}^\top \mathbf{v}}{\|\mathbf{u}\|_2 \|\mathbf{v}\|_2} \in [-1, 1]
$$

余弦相似度剔除了向量模长，只比较方向。当两条向量仅相差正倍缩放（如 `[3, 4]` 与 `[6, 8]`）时，余弦相似度为 `1.0`，而欧氏距离为 `5.0`。如果业务关心的是“成分比例或语义方向”（如文档主题向量），宜用余弦相似度；如果绝对幅值本身有物理意义（如价格、流量、坐标位置），就不能只看方向。若先把所有向量单位化（$\|\hat{\mathbf{u}}\|_2 = \|\hat{\mathbf{v}}\|_2 = 1$），则欧氏距离平方与余弦相似度满足严格单调关系：$\|\hat{\mathbf{u}} - \hat{\mathbf{v}}\|_2^2 = 2 - 2\hat{\mathbf{u}}^\top\hat{\mathbf{v}}$。

## 矩阵乘法与线性变换

### 矩阵乘法的四种理解视角

设矩阵 $A \in \mathbb{R}^{m \times d}$、$B \in \mathbb{R}^{d \times k}$，乘积 $C = AB \in \mathbb{R}^{m \times k}$ 要求左矩阵的列数与右矩阵的行数严格相等（内部维度 $d$ 消去，外部维度 $m, k$ 保留）。单个元素定义为 $C_{ij} = \sum_{r=1}^d A_{ir} B_{rj}$，计算复杂度为 `O(mdk)`。在推导梯度、理解神经网络层与矩阵分解时，以下四种视角各有用途：

1. **内积视角**：$C_{ij}$ 是 $A$ 的第 $i$ 行与 $B$ 的第 $j$ 列的点积；
2. **列组合视角**：$C$ 的第 $j$ 列是 $A$ 各列的线性组合，系数来自 $B$ 的第 $j$ 列——说明 $AB$ 的每一列都落在 $A$ 的列空间里；
3. **行组合视角**：$C$ 的第 $i$ 行是 $B$ 各行的线性组合，系数来自 $A$ 的第 $i$ 行；
4. **外积求和视角**：将 $A$ 按列记为 $\mathbf{a}_1, \dots, \mathbf{a}_d$，将 $B$ 按行记为 $\mathbf{b}_1^\top, \dots, \mathbf{b}_d^\top$，则：

$$
AB = \sum_{r=1}^{d} \mathbf{a}_r \mathbf{b}_r^\top
$$

每个 $\mathbf{a}_r \mathbf{b}_r^\top$ 是一个秩为 1 的 $m \times k$ 矩阵。奇异值分解的低秩截断与 LoRA 低秩权重更新，都直接建立在外积求和视角之上。

矩阵乘法满足结合律 $(AB)C = A(BC)$ 与分配律，但**不满足交换律**（通常 $AB \neq BA$，甚至尺寸都不相容）。转置乘积满足反序律 $(AB)^\top = B^\top A^\top$。

在神经网络前向传播中，批次矩阵乘法写作 $Z = XW + \mathbf{b}$，其中 $X \in \mathbb{R}^{n \times d}$ 每行是一条样本，$W \in \mathbb{R}^{d \times k}$ 每列对应一个输出单元的权重，偏置 $\mathbf{b} \in \mathbb{R}^k$ 加到每一行上。编写或调试实现时，刻意选用各轴长度互不相等的非方阵（例如 `(3, 2) @ (2, 4)`）可以立即暴露转置或索引方向错误——方阵 `(2, 2) @ (2, 2)` 会掩盖轴颠倒的问题。

下面用纯 Python 3.14 标准库同时验证向量范数、余弦相似度对比，以及非方阵线性层前向计算：

```python
import math


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def l1_norm(v):
    return sum(abs(x) for x in v)


def l2_norm(v):
    return math.sqrt(sum(x * x for x in v))


def cosine_sim(a, b):
    return dot(a, b) / (l2_norm(a) * l2_norm(b))


def euclidean_dist(a, b):
    return l2_norm([x - y for x, y in zip(a, b, strict=True)])


def matmul(A, B):
    cols_B = list(zip(*B, strict=True))
    return [[dot(row, col) for col in cols_B] for row in A]


u = [3.0, 4.0]
v_scaled = [6.0, 8.0]
v_rotated = [4.0, 3.0]
print(f"u 的 L1={l1_norm(u):.1f}, L2={l2_norm(u):.1f}, Linf={max(abs(x) for x in u):.1f}")
print(f"u vs v_scaled : cos={cosine_sim(u, v_scaled):.4f}, dist={euclidean_dist(u, v_scaled):.4f}")
print(f"u vs v_rotated: cos={cosine_sim(u, v_rotated):.4f}, dist={euclidean_dist(u, v_rotated):.4f}")

# 非方阵测试: X=(3, 2), W=(2, 4), b=(4,) -> Z=(3, 4)
X = [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]]
W = [
    [0.5, -1.0, 2.0, 0.0],
    [1.0,  0.5, 0.0, 1.5],
]
b = [0.1, 0.2, 0.3, 0.4]
Z = [[val + bias for val, bias in zip(row, b, strict=True)] for row in matmul(X, W)]
print("输出形状:", (len(Z), len(Z[0])))
for row in Z:
    print([round(v, 2) for v in row])
```

输出：

```text
u 的 L1=7.0, L2=5.0, Linf=4.0
u vs v_scaled : cos=1.0000, dist=5.0000
u vs v_rotated: cos=0.9600, dist=1.4142
输出形状: (3, 4)
[2.6, 0.2, 2.3, 3.4]
[5.6, -0.8, 6.3, 6.4]
[8.6, -1.8, 10.3, 9.4]
```

### 矩阵作为线性变换与常见特殊矩阵

从几何上看，矩阵 $A \in \mathbb{R}^{m \times n}$ 定义了一个线性映射 $T(\mathbf{x}) = A\mathbf{x}$，将 $\mathbb{R}^n$ 中的向量映到 $\mathbb{R}^m$，且保持原点不变、直线仍为直线、平行线仍保持平行。单位基向量 $\mathbf{e}_1, \dots, \mathbf{e}_n$ 经变换后的落点，恰好就是 $A$ 的第 $1, \dots, n$ 列。

工程与推导中高频出现的特殊矩阵性质汇总如下：

| 矩阵类型 | 数学定义 | 核心性质 | 机器学习中的出现位置 |
| :--- | :--- | :--- | :--- |
| 单位矩阵 $I_n$ | 主对角线为 1，其余为 0 | $AI = IA = A$ | 残差连接恒等分支、Ridge 正则项 $\lambda I$ |
| 对角矩阵 $D$ | 非对角元全为 0 | 沿各坐标轴独立缩放；乘法与求逆仅需 `O(n)` | 特征缩放、SVD 中的 $\Sigma$、LayerNorm 仿射参数 |
| 对称矩阵 $S$ | $S^\top = S$ | 特征值全为实数，不同特征值对应的特征向量正交 | 协方差矩阵、Gram 矩阵 $X^\top X$、二次型 Hessian |
| 正交矩阵 $Q$ | $Q^\top Q = QQ^\top = I$ | 保持向量长度与夹角不变（旋转/反射），$Q^{-1} = Q^\top$ | PCA 主轴矩阵、SVD 的 $U$ 与 $V$、正交初始化 |
| 半正定矩阵（PSD） | 对称且 $\forall \mathbf{x},\; \mathbf{x}^\top S \mathbf{x} \ge 0$ | 所有特征值 $\lambda_i \ge 0$ | 协方差矩阵、核矩阵（Kernel Matrix）、凸优化局部曲率 |

## 广播机制与维度陷阱

在 `NumPy` 和 `PyTorch` 等数值计算库中，两个形状不同的张量执行逐元素运算（如加偏置 `Z + b`、按列去均值 `X - mean`、加注意力掩码 `scores + mask`）时，引擎不会真的把小数组复制多份占满内存，而是通过**广播**（Broadcasting）按虚拟步长 `0` 复用元素。

广播严格遵循两条规则：

1. **右对齐补 1**：若两张量阶数不同，在较短形状的**左侧**补 `1`，直到阶数一致；
2. **逐轴兼容检查**：从右向左比较每个维度，只有两轴长度相等或其中一轴长度为 `1` 时才兼容，输出长度为较大值；否则抛出形状错误。

下面用纯标准库实现广播形状推导函数，观察合法场景与典型误用：

```python
def broadcast_shape(shape_a, shape_b):
    len_a, len_b = len(shape_a), len(shape_b)
    max_ndim = max(len_a, len_b)
    pa = (1,) * (max_ndim - len_a) + tuple(shape_a)
    pb = (1,) * (max_ndim - len_b) + tuple(shape_b)
    out = []
    for da, db in zip(pa, pb, strict=True):
        if da == db:
            out.append(da)
        elif da == 1:
            out.append(db)
        elif db == 1:
            out.append(da)
        else:
            raise ValueError(f"无法广播形状 {shape_a} 与 {shape_b}")
    return tuple(out)


cases = [
    ((32, 128), (128,)),
    ((4, 1, 8), (3, 8)),
    ((3, 1), (1, 3)),
    ((4, 3), (4,)),
]
for sa, sb in cases:
    try:
        print(f"{str(sa):<10} + {str(sb):<8} -> {broadcast_shape(sa, sb)}")
    except ValueError as err:
        print(f"{str(sa):<10} + {str(sb):<8} -> 错误: {err}")
```

输出：

```text
(32, 128)  + (128,)   -> (32, 128)
(4, 1, 8)  + (3, 8)   -> (4, 3, 8)
(3, 1)     + (1, 3)   -> (3, 3)
(4, 3)     + (4,)     -> 错误: 无法广播形状 (4, 3) 与 (4,)
```

工程中最隐蔽的一类静默错误发生在第 3 行：如果模型输出 `y_pred` 形状是 `(batch, 1)`，而真实标签 `y_true` 形状是一维 `(batch,)`，右对齐后 `(batch, 1)` 与 `(1, batch)` 会合法广播成 `(batch, batch)` 的二维差值矩阵。计算 MSE 时程序不报任何异常，却把每个样本的预测值与同批次里所有其他样本的标签两两作差求平均，导致训练完全跑偏且显存暴涨。同样，对 `(4, 3)` 矩阵按行减去每行均值 `(4,)` 会报错，必须在归约时保留维度 `keepdims=True` 得到 `(4, 1)` 再相减。

## 向量空间、秩与线性方程组

### 线性独立、基、秩与子空间

一组向量 $\mathbf{v}_1, \dots, \mathbf{v}_k$ 称为**线性独立**，当且仅当不存在不全为零的标量系数使 $\sum_i c_i \mathbf{v}_i = \mathbf{0}$。线性独立意味着集合中没有冗余向量——没有任何一个向量可以由其余向量线性拼出。

对于矩阵 $A \in \mathbb{R}^{m \times n}$：

- **列空间** $\mathcal{C}(A) = \{A\mathbf{x} \mid \mathbf{x} \in \mathbb{R}^n\}$：变换所有可能输出构成的 $\mathbb{R}^m$ 子空间；
- **零空间** $\mathcal{N}(A) = \{\mathbf{x} \in \mathbb{R}^n \mid A\mathbf{x} = \mathbf{0}\}$：被变换压缩成零向量的所有输入方向；
- **矩阵的秩** $\operatorname{rank}(A)$：线性独立列的最大数目（恒等于线性独立行的最大数目），满足 $\operatorname{rank}(A) \le \min(m, n)$，且与零空间维数满足秩-零度定理：

$$
\operatorname{rank}(A) + \dim(\mathcal{N}(A)) = n
$$

在特征工程与线性回归中，如果特征矩阵 $X \in \mathbb{R}^{n \times d}$ 存在完全多重共线性（例如独热编码保留了全部 $K$ 列又额外加了截距项，或者某特征是另两个特征之和），$X$ 就不是列满秩的（$\operatorname{rank}(X) < d$），导致 $X^\top X$ 奇异不可逆，正规方程 $(X^\top X)\mathbf{w} = X^\top \mathbf{y}$ 没有唯一解。

### 线性方程组求解与数值稳定性

对方阵 $A \in \mathbb{R}^{n \times n}$，以下命题等价：$A$ 可逆 $\iff \det(A) \neq 0 \iff \operatorname{rank}(A) = n \iff \mathcal{N}(A) = \{\mathbf{0}\} \iff A$ 没有零特征值。

尽管在纸面推导中常把 $A\mathbf{x} = \mathbf{b}$ 的解写成 $\mathbf{x} = A^{-1}\mathbf{b}$，但**在数值计算代码中通常不直接求逆矩阵 $A^{-1}$**：

1. **计算开销更大**：求完整逆矩阵再乘 $\mathbf{b}$ 的浮点运算量远高于直接对 $A$ 做 LU 分解（一般方阵）或 Cholesky 分解（对称正定矩阵）后回代；
2. **误差放大更严重**：显式求逆引入额外的舍入误差，当矩阵接近奇异时精度损失剧烈。

衡量线性系统对微小扰动敏感度的指标是**条件数**（2-范数下为最大奇异值与最小奇异值之比）：

$$
\kappa_2(A) = \frac{\sigma_{\max}(A)}{\sigma_{\min}(A)} \ge 1
$$

$\kappa_2(A) = 1$（正交矩阵）数值最稳定；$\kappa_2(A)$ 很大时称为**病态矩阵**，输入右端项 $\mathbf{b}$ 的微小测量噪声会被放大 $\kappa_2(A)$ 倍。求解线性最小二乘 $\min_{\mathbf{w}} \|X\mathbf{w} - \mathbf{y}\|_2^2$ 时，直接构造正规方程 $X^\top X$ 会把条件数平方：$\kappa_2(X^\top X) = \kappa_2(X)^2$。因此生产级数值库（如 `numpy.linalg.lstsq`）默认采用 QR 分解或 SVD 求解，或者借助 Ridge 岭回归在 $X^\top X$ 对角线上加上 $\lambda I$ 抬高最小特征值以改善条件数。

## 特征值与特征向量

### 定义、几何意义与特征分解

对于方阵 $A \in \mathbb{R}^{n \times n}$，如果存在非零向量 $\mathbf{v}$ 和标量 $\lambda$ 满足：

$$
A\mathbf{v} = \lambda \mathbf{v}
$$

则称 $\lambda$ 为 $A$ 的**特征值**，$\mathbf{v}$ 为对应的**特征向量**。几何上，绝大多数向量经 $A$ 变换后都会发生旋转偏转，只有落在特征向量方向上的向量保持方向不变，仅按比例 $\lambda$ 拉伸、收缩或反向。求解 $(A - \lambda I)\mathbf{v} = \mathbf{0}$ 的非零解等价于解特征方程 $\det(A - \lambda I) = 0$。

若 $n \times n$ 矩阵 $A$ 拥有 $n$ 个线性独立的特征向量，将它们排成矩阵 $V$、特征值排成对角矩阵 $\Lambda$，即可写成**特征分解**：

$$
A = V \Lambda V^{-1}
$$

特别地，机器学习中大量遇到的矩阵（如数据协方差矩阵 $\Sigma = \frac{1}{n-1} X_c^\top X_c$、核矩阵、Hessian 矩阵）都是**实对称矩阵**。根据**谱定理**，任何实对称矩阵总能被正交对角化：

$$
S = Q \Lambda Q^\top = \sum_{i=1}^{n} \lambda_i \mathbf{q}_i \mathbf{q}_i^\top
$$

其中 $\lambda_i \in \mathbb{R}$，$Q$ 为正交矩阵（$Q^\top Q = I$）。

### 在主成分分析（PCA）与优化中的作用

- **PCA 降维**：将中心化数据矩阵 $X_c \in \mathbb{R}^{n \times d}$ 投影到单位方向 $\mathbf{u}$ 上，投影后的方差为 $\mathbf{u}^\top \Sigma \mathbf{u}$。在 $\|\mathbf{u}\|_2 = 1$ 约束下最大化该方差（拉格朗日乘子法求驻点即得 $\Sigma \mathbf{u} = \lambda \mathbf{u}$），最大方差方向正是协方差矩阵 $\Sigma$ 最大特征值对应的特征向量（第一主成分），其余主成分按特征值降序彼此正交。
- **二次型曲率与梯度下降步长**：在损失函数局部二阶泰勒展开中，Hessian 矩阵的特征值描述各主轴方向的曲率。最大与最小特征值之比越大（狭长峡谷），固定步长梯度下降越容易在陡峭方向震荡、在平坦方向龟速爬行，这也是动量法与自适应优化器诞生的几何动因，详见 [梯度下降与优化](gradients.md)。

## 奇异值分解（SVD）与低秩近似

特征分解有两个天然限制：只适用于**方阵**，且非对称方阵未必能正交对角化甚至可能出现复特征值。**奇异值分解（SVD）**彻底打破了这两个限制——它对**任意** $m \times n$ 实矩阵 $A$ 恒成立：

$$
A = U \Sigma V^\top
$$

其中三个因子的结构为：

1. $U \in \mathbb{R}^{m \times m}$：正交矩阵（$U^\top U = I_m$），其列向量 $\mathbf{u}_1, \dots, \mathbf{u}_m$ 称为**左奇异向量**，构成输出空间（$A$ 的列空间及其正交补）的标准正交基；
2. $\Sigma \in \mathbb{R}^{m \times n}$：矩形对角矩阵，主对角线上是非负且按降序排列的**奇异值** $\sigma_1 \ge \sigma_2 \ge \dots \ge \sigma_r > 0$（其余对角元及非对角元全为 0），非零奇异值的个数恰等于矩阵的秩 $r = \operatorname{rank}(A)$；
3. $V^\top \in \mathbb{R}^{n \times n}$：正交矩阵 $V$ 的转置（$V^\top V = I_n$），$V$ 的列向量 $\mathbf{v}_1, \dots, \mathbf{v}_n$ 称为**右奇异向量**，构成输入空间（$A$ 的行空间及其零空间）的标准正交基。

从几何上看，任何由矩形矩阵 $A$ 定义的线性变换，都可以拆解成三步标准动作的串联：

```mermaid
flowchart LR
    X["输入向量 x (R^n)"] --> VT["1. 正交旋转/反射 V^T (对齐右奇异基)"]
    VT --> S["2. 沿正交轴缩放 Sigma (乘以各奇异值)"]
    S --> U["3. 正交旋转/反射 U (映射到左奇异基)"]
    U --> Y["输出向量 Ax (R^m)"]
```

### SVD 与特征分解的关系

计算 $A^\top A$ 和 $AA^\top$ 可以立刻看出 SVD 与对称矩阵特征分解的内在联系：

$$
A^\top A = (U \Sigma V^\top)^\top (U \Sigma V^\top) = V (\Sigma^\top \Sigma) V^\top,
\qquad
AA^\top = U (\Sigma \Sigma^\top) U^\top
$$

- 右奇异向量 $V$ 是对称半正定矩阵 $A^\top A$ 的正交特征向量；
- 左奇异向量 $U$ 是对称半正定矩阵 $AA^\top$ 的正交特征向量；
- 非零奇异值等于非零特征值的算术平方根：$\sigma_i = \sqrt{\lambda_i(A^\top A)}$，且满足 $A \mathbf{v}_i = \sigma_i \mathbf{u}_i$。

因此，在 PCA 实现中，直接对中心化数据矩阵 $X_c$ 做薄 SVD（Thin SVD，$U_r \in \mathbb{R}^{m \times r}, \Sigma_r \in \mathbb{R}^{r \times r}, V_r^\top \in \mathbb{R}^{r \times n}$）比显式计算 $X_c^\top X_c$ 再特征分解数值更稳定，避免了条件数平方的精度损失。

| 比较维度 | 特征分解 $A = V \Lambda V^{-1}$ | 奇异值分解 $A = U \Sigma V^\top$ |
| :--- | :--- | :--- |
| 适用矩阵 | 仅限 $n \times n$ 方阵（且需可对角化） | 任意 $m \times n$ 矩阵恒存在 |
| 基底正交性 | 仅当 $A$ 为对称（正规）矩阵时基底正交 | $U$ 与 $V$ 始终是标准正交矩阵 |
| 特征/奇异值域 | 可能为负数或复数 | 奇异值始终为非负实数且按降序排列 |
| 典型应用 | 协方差谱分析、动力系统稳定性、图拉普拉斯谱聚类 | PCA 数值实现、低秩压缩、伪逆求解、潜在语义分析、LoRA 思想基础 |

### 截断 SVD 与 Eckart-Young 最佳低秩近似

将 SVD 改写为外积求和形式，每个分量按奇异值大小排列权重：

$$
A = \sum_{i=1}^{r} \sigma_i \mathbf{u}_i \mathbf{v}_i^\top,
\qquad
A_k = \sum_{i=1}^{k} \sigma_i \mathbf{u}_i \mathbf{v}_i^\top \quad (k < r)
$$

**Eckart-Young-Mirsky 定理**保证了：在所有秩不超过 $k$ 的矩阵中，截断 SVD 得到的 $A_k$ 是最接近原矩阵 $A$ 的最优近似（无论按谱范数还是 Frobenius 范数衡量）。在 Frobenius 范数下，重构误差恰好等于被舍弃的奇异值尾部平方和的平方根：

$$
\|A - A_k\|_F = \sqrt{\sum_{i=k+1}^{r} \sigma_i^2},
\qquad
\text{能量保留率} = \frac{\sum_{i=1}^{k} \sigma_i^2}{\sum_{i=1}^{r} \sigma_i^2}
$$

原始 $m \times n$ 矩阵需要存储 $mn$ 个浮点数，截断到秩 $k$ 后只需保存 $U_k$、$\Sigma_k$ 与 $V_k$，总计 $k(m + n + 1)$ 个数（若把 $\Sigma_k$ 吸收进 $U_k$ 则为 $k(m + n)$）。当 $k \ll \min(m, n)$ 时能大幅压缩存储与矩阵乘计算量——这也是大语言模型低秩微调（见 [模型微调与适配](../04-llm-and-alignment/adaptation.md)）和协同过滤矩阵分解共享的数学根基。

### 纯标准库实现：幂迭代特征分解与 SVD 低秩近似验证

下面不依赖任何第三方库，用**幂迭代 + Hotelling 收缩法**求解对称矩阵 $A^\top A$ 的特征对，进而构造一个 $4 \times 3$ 近似低秩矩阵的完整 SVD，并验证不同截断秩 $k$ 下的实际 Frobenius 误差是否与理论尾项公式完全吻合：

```python
import math


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def l2_norm(v):
    return math.sqrt(sum(x * x for x in v))


def transpose(M):
    return [list(col) for col in zip(*M, strict=True)]


def matmul(A, B):
    cols_B = list(zip(*B, strict=True))
    return [[dot(row, col) for col in cols_B] for row in A]


def matvec(M, v):
    return [dot(row, v) for row in M]


def normalize(v):
    n = l2_norm(v)
    return [x / n for x in v]


def symmetric_eigen_top_k(S, k, iters=200):
    n = len(S)
    M = [row[:] for row in S]
    eigvals, eigvecs = [], []
    for idx in range(k):
        v = normalize([1.0 + 0.37 * ((i + idx + 1) % n) for i in range(n)])
        for _ in range(iters):
            v_next = matvec(M, v)
            for prev in eigvecs:
                proj = dot(v_next, prev)
                v_next = [x - proj * p for x, p in zip(v_next, prev, strict=True)]
            if l2_norm(v_next) < 1e-12:
                break
            v = normalize(v_next)
        lam = dot(v, matvec(M, v))
        eigvals.append(lam)
        eigvecs.append(v)
        for i in range(n):
            for j in range(n):
                M[i][j] -= lam * v[i] * v[j]
    return eigvals, eigvecs


def compact_svd(A, k):
    AtA = matmul(transpose(A), A)
    eigvals, right_vecs = symmetric_eigen_top_k(AtA, k)
    sigmas = [math.sqrt(max(val, 0.0)) for val in eigvals]
    left_vecs = []
    for s, v in zip(sigmas, right_vecs, strict=True):
        Av = matvec(A, v)
        left_vecs.append([x / s for x in Av] if s > 1e-12 else [0.0] * len(A))
    return left_vecs, sigmas, right_vecs


def reconstruct(left_vecs, sigmas, right_vecs, rank):
    m, n = len(left_vecs[0]), len(right_vecs[0])
    out = [[0.0] * n for _ in range(m)]
    for r in range(rank):
        u, s, v = left_vecs[r], sigmas[r], right_vecs[r]
        for i in range(m):
            for j in range(n):
                out[i][j] += s * u[i] * v[j]
    return out


def frob_error(A, B):
    return math.sqrt(sum((a - b) ** 2 for ra, rb in zip(A, B) for a, b in zip(ra, rb)))


A = [
    [5.0, 4.9, 1.1],
    [4.8, 5.0, 0.9],
    [1.0, 1.2, 4.9],
    [1.1, 0.9, 5.1],
]
U_cols, sigmas, V_cols = compact_svd(A, k=3)
print("奇异值:", [round(s, 4) for s in sigmas])
total_energy = sum(s * s for s in sigmas)
for rank in (1, 2, 3):
    A_k = reconstruct(U_cols, sigmas, V_cols, rank)
    err = frob_error(A, A_k)
    theo_err = math.sqrt(sum(s * s for s in sigmas[rank:]))
    energy = sum(s * s for s in sigmas[:rank]) / total_energy
    print(f"rank={rank} | 重构误差={err:.4f} (理论尾项={theo_err:.4f}) | 能量保留={energy:.2%}")
```

输出：

```text
奇异值: [10.7082, 6.2307, 0.2493]
rank=1 | 重构误差=6.2357 (理论尾项=6.2357) | 能量保留=74.68%
rank=2 | 重构误差=0.2493 (理论尾项=0.2493) | 能量保留=99.96%
rank=3 | 重构误差=0.0000 (理论尾项=0.0000) | 能量保留=100.00%
```

示例矩阵中前两行接近 `[5, 5, 1]`、后两行接近 `[1, 1, 5]`，结构本质上接近秩 2（叠加少量观测扰动）。SVD 自动把主导结构浓缩在前两个奇异值（`10.7082` 与 `6.2307`）里，把噪声隔离到极小的 $\sigma_3 = 0.2493$ 中：截断到 `rank=2` 即保留了 99.96% 的能量，且实际重构误差与理论尾项在小数点后四位完全一致。

### 生产环境中的数值线性代数 API

实际工程中不应自己手写大矩阵分解，而应调用底层基于 LAPACK/BLAS（或 GPU cuBLAS/cuSOLVER）的成熟例程。以 `NumPy`（需安装 `numpy`）为例，几个对应惯用写法如下：

```python
# 需要依赖：numpy
import numpy as np

# 1. 解线性方程组 Ax = b：优先使用 solve 而非 inv(A) @ b
# x = np.linalg.solve(A, b)

# 2. 最小二乘 min ||Xw - y||_2：底层使用 SVD，避免 X^T X 条件数平方
# w, *_ = np.linalg.lstsq(X, y, rcond=None)

# 3. 实对称矩阵特征分解：使用 eigh（返回实数且按升序排列，比通用 eig 更快更稳）
# eigvals, eigvecs = np.linalg.eigh(cov_matrix)

# 4. 薄奇异值分解：full_matrices=False 避免为高瘦矩阵分配巨大的 m x m 矩阵 U
# U, s, Vt = np.linalg.svd(A, full_matrices=False)
```

> 矩阵乘法、范数与特征值分解将在后续专题持续出现：[梯度下降与优化](gradients.md) 会使用向量梯度与 Hessian 曲率；[神经网络与前向传播](../03-deep-learning/networks.md) 与 [注意力机制](../03-deep-learning/attention.md) 大量涉及高维批量张量乘积与缩放点积。

## 习题

??? question "习题 1：张量形状、参数量与广播陷阱推演"

    一个序列模型接收批次输入张量 `X`，形状为 `(batch=16, seq_len=128, d_in=64)`，经过一个逐位置线性层 $Z = XW + \mathbf{b}$ 映射到 `d_out=256`。

    1. 写出权重 $W$、偏置 $\mathbf{b}$ 与输出 $Z$ 的形状，计算该层的可训练参数总数，并说明 $\mathbf{b}$ 在加法中如何通过广播对齐到 $XW$；
    2. 某开发者计算批量回归误差时，模型输出 `pred` 形状为 `(16, 1)`，真实标签 `target` 形状为 `(16,)`，直接写下 `diff = pred - target`。请问 `diff` 的形状是什么？为何会产生严重逻辑缺陷？如何修正？

    ??? note "参考解答"

        1. - $W$ 的形状为 `(64, 256)`，$\mathbf{b}$ 的形状为 `(256,)`，输出 $Z$ 的形状为 `(16, 128, 256)`；
           - 可训练参数总数为 `64 * 256 + 256 = 16,384 + 256 = 16,640` 个（与 `batch` 和 `seq_len` 无关，所有样本与时间步共享同一组参数）；
           - 广播过程：`XW` 形状为 `(16, 128, 256)`，`b` 形状 `(256,)` 向左补 1 对齐为 `(1, 1, 256)`，随后前两维从 `1` 扩展到 `16` 和 `128`，等价于给每个批次、每个时间步的 256 维向量都加上同一个 $\mathbf{b}$。
        2. `pred` 形状 `(16, 1)` 与 `target` 形状 `(16,)`（左补 1 变为 `(1, 16)`）逐轴广播后，`diff` 的形状变成 **`(16, 16)`**。原本应计算 16 个逐样本误差，结果变成了把第 $i$ 个样本的预测值与第 $j$ 个样本的真实值两两配对相减（256 项），使损失函数和梯度完全错乱。修正方式是统一双方形状，例如 `pred.squeeze(-1) - target`（同为 `(16,)`）或 `pred - target.reshape(-1, 1)`（同为 `(16, 1)`）。

??? question "习题 2：SVD 低秩截断的压缩比与能量保留手算"

    设某权重矩阵 $W \in \mathbb{R}^{1000 \times 500}$ 仅有 4 个非零奇异值：$\sigma_1 = 10,\; \sigma_2 = 6,\; \sigma_3 = 3,\; \sigma_4 = 1$。

    1. 求矩阵 $W$ 的秩与 Frobenius 范数的平方 $\|W\|_F^2$；
    2. 若将其截断为秩 $k = 2$ 的低秩分解 $W_2 = (U_2 \Sigma_2) V_2^\top$（将 $\Sigma_2$ 吸收进左因子），需要保存多少个浮点数？相对于原矩阵存储量压缩到原来的百分之几？
    3. 计算 $W_2$ 的能量保留率以及精确的重构误差 $\|W - W_2\|_F$。

    ??? note "参考解答"

        1. 非零奇异值有 4 个，故 $\operatorname{rank}(W) = 4$。Frobenius 范数平方等于所有奇异值平方和：

            $$
            \|W\|_F^2 = 10^2 + 6^2 + 3^2 + 1^2 = 100 + 36 + 9 + 1 = 146
            $$

        2. 左因子 $U_2 \Sigma_2$ 形状为 `(1000, 2)`，右因子 $V_2^\top$ 形状为 `(2, 500)`，共需保存 `2 * (1000 + 500) = 3,000` 个浮点数。原矩阵含 `1000 * 500 = 500,000` 个数，存储量压缩为 `3,000 / 500,000 = 0.6%`（节省 99.4% 存储）。
        3. 保留前两个奇异值的能量占比为：

            $$
            \frac{\sigma_1^2 + \sigma_2^2}{\|W\|_F^2} = \frac{100 + 36}{146} = \frac{136}{146} \approx 93.15\%
            $$

            重构误差为剩余奇异值平方和开根号：

            $$
            \|W - W_2\|_F = \sqrt{\sigma_3^2 + \sigma_4^2} = \sqrt{3^2 + 1^2} = \sqrt{10} \approx 3.1623
            $$

??? question "习题 3：用标准库实现改进 Gram-Schmidt QR 分解"

    QR 分解将列满秩矩阵 $A \in \mathbb{R}^{m \times n}$ 分解为标准正交列矩阵 $Q$（$Q^\top Q = I_n$）与上三角矩阵 $R$ 的乘积 $A = QR$，广泛用于线性最小二乘的数值稳定求解。请用纯 Python 3.14 标准库实现改进 Gram-Schmidt（Modified Gram-Schmidt）正交化函数 `qr_gram_schmidt(A)`，在矩阵 $M = \begin{bmatrix} 1 & 1 & 0 \\ 1 & 0 & 1 \\ 0 & 1 & 1 \end{bmatrix}$ 上验证 $Q^\top Q = I$ 与 $\|M - QR\|_F = 0$，并打印上三角矩阵 $R$。

    ??? note "参考解答"

        ```python
        import math


        def dot(a, b):
            return sum(x * y for x, y in zip(a, b, strict=True))


        def l2_norm(v):
            return math.sqrt(sum(x * x for x in v))


        def transpose(M):
            return [list(col) for col in zip(*M, strict=True)]


        def matmul(A, B):
            cols_B = list(zip(*B, strict=True))
            return [[dot(row, col) for col in cols_B] for row in A]


        def frob_error(A, B):
            return math.sqrt(sum((a - b) ** 2 for ra, rb in zip(A, B) for a, b in zip(ra, rb)))


        def qr_gram_schmidt(A):
            m, n = len(A), len(A[0])
            cols = [[A[i][j] for i in range(m)] for j in range(n)]
            Q_cols = []
            R = [[0.0] * n for _ in range(n)]
            for j in range(n):
                v = cols[j][:]
                for i in range(j):
                    # 改进 Gram-Schmidt：每次减去投影后立刻用更新后的 v 继续计算下一投影
                    r_ij = dot(Q_cols[i], v)
                    R[i][j] = r_ij
                    v = [vx - r_ij * qx for vx, qx in zip(v, Q_cols[i], strict=True)]
                r_jj = l2_norm(v)
                R[j][j] = r_jj
                Q_cols.append([vx / r_jj for vx in v])
            return transpose(Q_cols), R


        M = [
            [1.0, 1.0, 0.0],
            [1.0, 0.0, 1.0],
            [0.0, 1.0, 1.0],
        ]
        Q, R = qr_gram_schmidt(M)
        QtQ = matmul(transpose(Q), Q)
        QR = matmul(Q, R)
        max_dev = max(abs(QtQ[i][j] - (1.0 if i == j else 0.0)) for i in range(3) for j in range(3))
        print("Q^T Q 最大偏离 I:", round(max_dev, 12))
        print("重构误差 ||M - QR||_F:", round(frob_error(M, QR), 12))
        print("R 上三角矩阵:")
        for row in R:
            print([round(v, 4) for v in row])
        ```

        输出：

        ```text
        Q^T Q 最大偏离 I: 0.0
        重构误差 ||M - QR||_F: 0.0
        R 上三角矩阵:
        [1.4142, 0.7071, 0.7071]
        [0.0, 1.2247, 0.4082]
        [0.0, 0.0, 1.1547]
        ```

## 参考资料

- [ApXML 中文课程：机器学习线性代数要点](https://apxml.com/zh/courses/linear-algebra-essentials-ml)
- [ApXML：奇异值分解 (SVD)](https://apxml.com/zh/courses/linear-algebra-essentials-ml/chapter-6-matrix-decompositions-machine-learning/singular-value-decomposition-svd)
- [MIT 18.06 Linear Algebra (Gilbert Strang)](https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/)
- [NumPy 官方文档：Linear algebra (`numpy.linalg`)](https://numpy.org/doc/stable/reference/routines.linalg.html)
- [PyTorch 官方文档：Broadcasting semantics](https://pytorch.org/docs/stable/notes/broadcasting.html)
