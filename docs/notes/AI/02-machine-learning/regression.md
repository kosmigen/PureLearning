# 线性回归与正则化

本文整理连续值监督学习的基础框架：最小二乘法与正规方程闭式解、梯度下降拟合、MSE / MAE / $R^2$ 与调整 $R^2$ 指标、线性回归经典统计假设，以及面向过拟合与多重共线性的 L2（Ridge）、L1（Lasso）和 ElasticNet 正则化。纯标准库示例以 Python 3.14 为基准可直接运行；文末附现代 `scikit-learn>=1.4` 交叉验证调参示例。

## 问题建模与常数基线

给定输入特征向量 $\mathbf{x} = (x_1, x_2, \dots, x_d)^\top \in \mathbb{R}^d$，多元线性回归用参数的线性组合预测连续目标 $y \in \mathbb{R}$：

$$
\hat{y} = w_1 x_1 + w_2 x_2 + \cdots + w_d x_d + b = \mathbf{w}^\top \mathbf{x} + b
$$

这里的“线性”针对的是**参数** $\mathbf{w}, b$ 而非原始输入 $x$。若先构造多项式基展开 $\phi(x) = (x, x^2, \dots, x^k)^\top$ 或交互项 $x_1 x_2$，再做线性组合 $\hat y = \mathbf{w}^\top \phi(x) + b$，它依然属于线性回归，可沿用全部最小二乘与正则化理论。

构建特征模型之前，先算一个不用任何特征的**常数基线** $\hat y \equiv c$：

- 在平方损失 $\sum_{i=1}^n (y_i - c)^2$ 下，求导令零可得最优常数是训练集目标均值 $c^* = \bar{y}$；
- 在绝对值损失 $\sum_{i=1}^n |y_i - c|$ 下，最优常数是训练集目标中位数。

常数基线回答一个最基本的问题：引入特征后，模型在验证集上是否真的优于“只猜历史平均水平”。

## 最小二乘法与闭式解

对第 $i$ 条观测 $(x_i, y_i)$，真实值与预测值之差 $e_i = y_i - \hat{y}_i$ 称为**残差**。不能直接把残差求和（正负误差会相互抵消），普通最小二乘法（OLS）最小化**残差平方和（RSS）**：

$$
\text{RSS}(\mathbf{w}, b) = \sum_{i=1}^{n} (y_i - \hat{y}_i)^2
$$

从概率视角看，若假设真实观测满足 $y_i = \mathbf{w}^\top \mathbf{x}_i + b + \varepsilon_i$ 且噪声 $\varepsilon_i \stackrel{\text{i.i.d.}}{\sim} \mathcal{N}(0, \sigma^2)$，最大化对数似然函数在数学上严格等价于最小化残差平方和（详见 [概率与统计基础](../01-math-and-data/statistics.md)）。

### 简单线性回归与多元正规方程

对单特征模型 $\hat{y} = w x + b$，分别对 $b$ 和 $w$ 求偏导并令其为零，可得闭式解：

$$
\hat{w} = \frac{\sum_{i=1}^{n}(x_i - \bar{x})(y_i - \bar{y})}{\sum_{i=1}^{n}(x_i - \bar{x})^2}, \qquad
\hat{b} = \bar{y} - \hat{w}\bar{x}
$$

公式表明，最小二乘斜率等于样本协方差除以 $x$ 的样本方差，且拟合直线必定经过数据重心 $(\bar{x}, \bar{y})$。若所有样本的 $x_i$ 完全相等，分母为零，仅凭该列无法区分斜率与截距。

将 $n$ 条样本按行堆叠并在首列拼接全 1 列以吸收截距，记增广设计矩阵 $X \in \mathbb{R}^{n \times (d+1)}$、参数向量 $\mathbf{\beta} = (b, w_1, \dots, w_d)^\top$，残差平方和写作 $\|\mathbf{y} - X\mathbf{\beta}\|_2^2$。对其求梯度并令其为零，得到**正规方程**：

$$
(X^\top X)\hat{\mathbf{\beta}} = X^\top \mathbf{y}
$$

当 $X$ 列满秩时，$X^\top X$ 可逆，存在唯一闭式解 $\hat{\mathbf{\beta}} = (X^\top X)^{-1} X^\top \mathbf{y}$。实际数值库很少显式求逆 $(X^\top X)^{-1}$（平方条件数会放大浮点误差），而是通过 QR 分解或奇异值分解（SVD）直接求解最小二乘问题。

### 闭式解与梯度下降取舍

| 对比维度 | 正规方程 / QR / SVD 闭式解 | 梯度下降（批量 / 小批量） |
| :--- | :--- | :--- |
| **计算复杂度** | 约 `O(n d^2 + d^3)`（特征数 $d$ 上万时求解变慢） | 每步 `O(n d)` 或 `O(B d)`，总计 `O(T n d)` |
| **超参数需求** | 无需调节学习率与迭代轮次 | 需要设置学习率、停止准则与批大小 |
| **特征缩放依赖** | 数值上较稳健（但正则化前仍需缩放） | 强依赖特征标准化，否则条件数恶化（见 [梯度下降](../01-math-and-data/gradients.md)） |
| **多重共线性 / $d > n$** | $X^\top X$ 奇异不可逆，需 SVD 伪逆或 L2 正则化 | 可继续迭代，但解沿共线性子空间不唯一 |
| **在线流式扩展** | 需整批装载计算，不支持增量单条更新 | 支持流式增量更新与超大规模数据集 |

### 正规方程与批量梯度下降实测一致

下面在含两个特征的合成数据上分别用高斯消元解正规方程，以及先标准化再执行批量梯度下降，最后将梯度下降学到的权重还原到原始特征尺度并核对两者结果：

```python
from statistics import mean, pstdev


def solve_linear(A: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    M = [row[:] + [rhs] for row, rhs in zip(A, b)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[pivot] = M[pivot], M[col]
        diag = M[col][col]
        for r in range(col + 1, n):
            factor = M[r][col] / diag
            for c in range(col, n + 1):
                M[r][c] -= factor * M[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        s = M[r][n] - sum(M[r][c] * x[c] for c in range(r + 1, n))
        x[r] = s / M[r][r]
    return x


X_raw = [
    [1.0, 2.0],
    [2.0, 1.0],
    [3.0, 4.0],
    [4.0, 2.0],
    [5.0, 5.0],
    [6.0, 3.0],
]
y = [2.2, 5.3, 3.1, 8.2, 5.4, 10.6]
n, d = len(X_raw), len(X_raw[0])

# 方式一：正规方程（增广首列为 1 对应截距）
X_aug = [[1.0, *row] for row in X_raw]
xtx = [
    [sum(X_aug[i][a] * X_aug[i][b] for i in range(n)) for b in range(d + 1)]
    for a in range(d + 1)
]
xty = [sum(X_aug[i][a] * y[i] for i in range(n)) for a in range(d + 1)]
w_ols = solve_linear(xtx, xty)

# 方式二：标准化后批量梯度下降，再还原至原坐标
means = [mean(row[j] for row in X_raw) for j in range(d)]
stds = [pstdev(row[j] for row in X_raw) for j in range(d)]
X_std = [[(row[j] - means[j]) / stds[j] for j in range(d)] for row in X_raw]

b_gd, w_gd, lr = 0.0, [0.0] * d, 0.1
for _ in range(300):
    errs = [b_gd + sum(w_gd[j] * X_std[i][j] for j in range(d)) - y[i] for i in range(n)]
    db = (2.0 / n) * sum(errs)
    dw = [(2.0 / n) * sum(errs[i] * X_std[i][j] for i in range(n)) for j in range(d)]
    b_gd -= lr * db
    w_gd = [w_gd[j] - lr * dw[j] for j in range(d)]

w_gd_orig = [w_gd[j] / stds[j] for j in range(d)]
b_gd_orig = b_gd - sum(w_gd_orig[j] * means[j] for j in range(d))

print("正规方程 [b, w1, w2]:", [round(v, 5) for v in w_ols])
print("梯度下降 [b, w1, w2]:", [round(v, 5) for v in [b_gd_orig, *w_gd_orig]])
```

输出：

```text
正规方程 [b, w1, w2]: [3.065, 1.99875, -1.50375]
梯度下降 [b, w1, w2]: [3.065, 1.99875, -1.50375]
```

最小二乘目标是凸二次函数，存在唯一全局最优解，因此标准化后的梯度下降与正规方程精确收敛到同一组系数。

### 经典统计假设与系数解读边界

若不仅追求预测精度，还希望做统计推断（显著性检验、置信区间）或解释系数含义，需检验五项经典假设：

1. **线性性**：目标条件均值与特征（或其基函数变换）呈线性关系；残差图若呈明显弧线，说明存在未建模的非线性结构。
2. **误差独立性**：各样本残差相互独立；时间序列通常存在自相关，直接套用 OLS 标准误会低估不确定性。
3. **同方差性**：残差方差不随预测值大小变化（若呈现喇叭口状的异方差，系数仍无偏但标准误估计失效）。
4. **残差近似正态**：用于小样本下的 $t$ 检验与置信区间构造。
5. **无严重多重共线性**：特征之间不应存在高度线性相关，否则 $(X^\top X)^{-1}$ 极不稳定，单个系数的符号与大小会随样本微调剧烈翻转。

在多元回归中，系数 $w_j$ 表示**控制其余特征保持不变时**，$x_j$ 增加 1 个单位对应的目标预期变化量。相关系数不为零仅代表统计关联，不能直接解读为因果效应。

## 回归损失与评估指标

训练时最小化的目标函数（损失）与汇报业务效果的指标可以分离。例如用平滑可微的 MSE 训练模型，同时向业务方报告与原单位一致的 MAE 或 RMSE。

| 指标 | 定义公式 | 单位与范围 | 核心特点与适用场景 |
| :--- | :--- | :--- | :--- |
| **MSE** | $\frac{1}{n}\sum_{i=1}^n (y_i - \hat{y}_i)^2$ | 目标单位的平方，$[0, +\infty)$ | 处处可微，对大误差施以二次惩罚，对异常离群点敏感 |
| **RMSE** | $\sqrt{\text{MSE}}$ | 与 $y$ 同单位，$[0, +\infty)$ | 保留对大误差的敏感性，同时量纲直观易读 |
| **MAE** | $\frac{1}{n}\sum_{i=1}^n \lvert y_i - \hat{y}_i \rvert$ | 与 $y$ 同单位，$[0, +\infty)$ | 误差线性计权，抗离群点能力强；在零点不可微，常用次梯度或线性规划优化 |
| **Huber Loss** | $\lvert e \rvert \le \delta$ 用 $\frac{1}{2}e^2$，否则 $\delta(\lvert e \rvert - \frac{1}{2}\delta)$ | 损失量纲，$[0, +\infty)$ | 兼顾零点附近光滑可微与远端离群点线性鲁棒性 |
| **$R^2$（决定系数）** | $1 - \frac{\sum (y_i - \hat{y}_i)^2}{\sum (y_i - \bar{y})^2}$ | 无量纲，$(-\infty, 1]$ | 衡量相对均值基线减少的方差比例；训练集加特征只增不减，测试集上可为负值 |
| **调整 $R^2$** | $1 - (1 - R^2)\frac{n - 1}{n - p - 1}$ | 无量纲，$(-\infty, 1]$ | 对特征数 $p$ 施加自由度惩罚，新增无益噪声特征时下降 |

若目标值包含 `0` 或极接近 `0`（例如零销量时段），平均绝对百分比误差（MAPE $= \frac{1}{n}\sum \frac{|y_i-\hat y_i|}{|y_i|}$）会出现除零或被极小真值主导的失真，此时应改用加权绝对百分比误差（WAPE $= \frac{\sum |y_i-\hat y_i|}{\sum |y_i|}$）或直接报告 MAE / RMSE。

### R² 虚增与离群点对 MAE / RMSE 的冲击

下面演示两个常见评估陷阱：向回归模型塞入两列与目标无关的噪声特征后，训练 $R^2$ 反而上升，唯有调整 $R^2$ 识别出冗余；同时在 5 条误差中引入单个离群点 `10.0`，观察 RMSE 与 MAE 的增幅差异：

```python
import math
from statistics import mean


def solve_linear(A: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    M = [row[:] + [rhs] for row, rhs in zip(A, b)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[pivot] = M[pivot], M[col]
        diag = M[col][col]
        for r in range(col + 1, n):
            factor = M[r][col] / diag
            for c in range(col, n + 1):
                M[r][c] -= factor * M[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        s = M[r][n] - sum(M[r][c] * x[c] for c in range(r + 1, n))
        x[r] = s / M[r][r]
    return x


def fit_predict_ols(feats: list[list[float]], target: list[float]) -> list[float]:
    n_obs, k = len(target), len(feats[0])
    Xa = [[1.0, *row] for row in feats]
    xtx = [
        [sum(Xa[i][a] * Xa[i][b] for i in range(n_obs)) for b in range(k + 1)]
        for a in range(k + 1)
    ]
    xty = [sum(Xa[i][a] * target[i] for i in range(n_obs)) for a in range(k + 1)]
    coef = solve_linear(xtx, xty)
    return [sum(coef[j] * Xa[i][j] for j in range(k + 1)) for i in range(n_obs)]


def regression_metrics(y_true: list[float], y_pred: list[float], p: int) -> dict[str, float]:
    n_obs = len(y_true)
    errs = [yt - yp for yt, yp in zip(y_true, y_pred)]
    mae = mean(abs(e) for e in errs)
    rmse = math.sqrt(mean(e * e for e in errs))
    y_bar = mean(y_true)
    rss = sum(e * e for e in errs)
    tss = sum((yt - y_bar) ** 2 for yt in y_true)
    r2 = 1.0 - rss / tss
    adj_r2 = 1.0 - (1.0 - r2) * (n_obs - 1) / (n_obs - p - 1)
    return {"MAE": mae, "RMSE": rmse, "R2": r2, "Adj_R2": adj_r2}


xs = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
ys = [3.1, 4.8, 7.2, 8.9, 11.3, 12.7, 15.1, 17.0]
z1 = [1.0, 0.0, -1.0, 0.0, 1.0, 0.0, -1.0, 0.0]
z2 = [0.0, 1.0, 0.0, -1.0, 0.0, 1.0, 0.0, -1.0]

pred_1 = fit_predict_ols([[x] for x in xs], ys)
pred_3 = fit_predict_ols([[x, a, b] for x, a, b in zip(xs, z1, z2)], ys)
print("1 个有效特征:", {k: round(v, 5) for k, v in regression_metrics(ys, pred_1, p=1).items()})
print("加 2 噪声列 :", {k: round(v, 5) for k, v in regression_metrics(ys, pred_3, p=3).items()})

for label, es in [
    ("无离群点", [0.5, -0.5, 0.5, -0.5, 0.5]),
    ("含单离群点", [0.5, -0.5, 0.5, -0.5, 10.0]),
]:
    mae = mean(abs(e) for e in es)
    rmse = math.sqrt(mean(e * e for e in es))
    print(f"{label}: MAE={mae:.3f}, RMSE={rmse:.3f}")
```

输出：

```text
1 个有效特征: {'MAE': 0.16071, 'RMSE': 0.18981, 'R2': 0.99828, 'Adj_R2': 0.99799}
加 2 噪声列 : {'MAE': 0.15588, 'RMSE': 0.17331, 'R2': 0.99857, 'Adj_R2': 0.99749}
无离群点: MAE=0.500, RMSE=0.500
含单离群点: MAE=2.400, RMSE=4.494
```

加入两列纯噪声后，普通 $R^2$ 从 `0.99828` 虚涨到 `0.99857`，而调整 $R^2$ 从 `0.99799` 回落到 `0.99749`。下半部分对照显示，单条离群误差使 MAE 变为 `4.8` 倍，却使 RMSE 暴涨至 `9.0` 倍。

## 过拟合、多重共线性与 L1 / L2 / ElasticNet 正则化

当特征维度 $p$ 接近甚至超过样本数 $n$、高阶多项式自由度过高或特征存在高度共线性时，无约束 OLS 会拟合训练噪声：两个强相关特征获得一正一负且绝对值极大的系数，彼此抵消以迎合训练集微小波动，一旦进入测试集便剧烈失真。

**正则化**通过在损失函数中追加参数复杂度惩罚项，主动引入可控偏差换取方差的大幅降低。下述目标函数均约定**不对截距项 $b$ 施加惩罚**（否则会强行把整体预测向 0 拖拽，引入无意义的平移偏差）。

### Ridge 回归（L2 正则化）

Ridge 在均方误差后加入权重平方 $L_2$ 范数惩罚（$\lambda \ge 0$）：

$$
J_{\text{Ridge}}(\mathbf{w}, b) = \frac{1}{2n}\sum_{i=1}^{n}(b + \mathbf{w}^\top \mathbf{x}_i - y_i)^2 + \frac{\lambda}{2}\sum_{j=1}^{d} w_j^2
$$

若事先对特征列做中心化（均值为 0），最优截距直接等于 $\hat{b} = \bar{y}$，权重向量存在闭式解：

$$
\hat{\mathbf{w}}_{\text{Ridge}} = \left(\frac{1}{n}X^\top X + \lambda I\right)^{-1} \left(\frac{1}{n}X^\top \mathbf{y}_c\right)
$$

其中 $\mathbf{y}_c = \mathbf{y} - \bar{y}\mathbf{1}$。只要 $\lambda > 0$，矩阵 $\frac{1}{n}X^\top X + \lambda I$ 的所有特征值均至少为 $\lambda > 0$，保证严格正定可逆——即使特征完全共线或 $d > n$ 也能算出唯一稳定解。Ridge 会将所有系数平滑向零收缩，并把强相关特征的权重均匀分摊，但通常不会将系数精确置为 `0`。

### Lasso 回归（L1 正则化）

Lasso 将惩罚改为权重绝对值之和（$L_1$ 范数）：

$$
J_{\text{Lasso}}(\mathbf{w}, b) = \frac{1}{2n}\sum_{i=1}^{n}(b + \mathbf{w}^\top \mathbf{x}_i - y_i)^2 + \lambda \sum_{j=1}^{d} |w_j|
$$

由于 $|w_j|$ 在 $w_j = 0$ 处不可微（几何上对应菱形约束域的尖锐顶点落在坐标轴上），Lasso 通常不存在一般闭式解，工程中主要采用**坐标下降法（Coordinate Descent）**逐维更新。固定其余维度权重，记第 $j$ 列与当前局部残差的内积均值为 $\rho_j = \frac{1}{n}\sum_{i=1}^n x_{ij}\bigl(y_{c,i} - \sum_{k \ne j} x_{ik} w_k\bigr)$、列均方和为 $z_j = \frac{1}{n}\sum_{i=1}^n x_{ij}^2$，该维度的精确单步更新由**软阈值算子（Soft-Thresholding）**给出：

$$
w_j \leftarrow \frac{S(\rho_j, \lambda)}{z_j}, \qquad
S(\rho, \lambda) = \operatorname{sign}(\rho)\max(|\rho| - \lambda,\; 0)
$$

只要 $|\rho_j| \le \lambda$，软阈值输出严格等于 `0`。这使得 Lasso 天然具备嵌入式特征选择能力，生成紧凑的稀疏模型。其局限在于：当一组特征高度相关时，Lasso 往往任意保留其中一个而把其余置零；且在 $d > n$ 场景下，Lasso 最多只能选出 $n$ 个非零特征。

### ElasticNet（弹性网络）

ElasticNet 同时引入 L1 与 L2 两项惩罚（记 $\lambda_1 = \alpha\rho,\; \lambda_2 = \alpha(1-\rho)$，$\rho \in [0, 1]$）：

$$
J_{\text{EN}}(\mathbf{w}, b) = \frac{1}{2n}\sum_{i=1}^{n}(b + \mathbf{w}^\top \mathbf{x}_i - y_i)^2 + \lambda_1 \sum_{j=1}^{d} |w_j| + \frac{\lambda_2}{2}\sum_{j=1}^{d} w_j^2
$$

坐标下降单步更新只需在软阈值分母上加上 $\lambda_2$：

$$
w_j \leftarrow \frac{S(\rho_j, \lambda_1)}{z_j + \lambda_2}
$$

L1 分量负责将纯噪声特征精确归零，L2 分量带来**分组效应（Grouping Effect）**——强相关特征倾向于一起被保留并获得相近权重，同时突破了 $d > n$ 时非零特征数受限于 $n$ 的天花板。

### 三种正则化方法系统对比与选型路径

| 维度 | Ridge（L2） | Lasso（L1） | ElasticNet（L1 + L2） |
| :--- | :--- | :--- | :--- |
| **惩罚项** | $\frac{\lambda}{2}\lVert \mathbf{w} \rVert_2^2$ | $\lambda \lVert \mathbf{w} \rVert_1$ | $\lambda_1 \lVert \mathbf{w} \rVert_1 + \frac{\lambda_2}{2}\lVert \mathbf{w} \rVert_2^2$ |
| **典型求解器** | 闭式解（Cholesky / SVD）或共轭梯度 | 坐标下降 / LARS / 近端梯度 | 坐标下降 / 近端梯度 |
| **稀疏性与特征选择** | 不置零，仅连续收缩 | 精确置零，自动筛选特征 | 精确置零，保留稀疏性 |
| **强相关特征组处理** | 权重均匀分摊，稳定 | 倾向随机选留一个、压零其余 | 分组保留或一起淘汰 |
| **超参数数量** | 1 个（$\lambda$） | 1 个（$\lambda$） | 2 个（总强度 $\alpha$ 与 L1 比例 $\rho$） |
| **典型适用场景** | 多数特征皆有微弱贡献、存在共线性 | 高维稀疏特征，需可解释精简模型 | 既高维（甚至 $d > n$）又存在强相关特征组 |

```mermaid
flowchart LR
    Start["线性回归建模"] --> Scale["训练集 fit 标准化（避免量纲扭曲惩罚）"]
    Scale --> Q1{"特征是否存在共线性或过拟合风险"}
    Q1 -->|"否，样本充足且特征少"| OLS["OLS（QR / SVD 求解）"]
    Q1 -->|"是"| Q2{"是否需要自动稀疏特征选择"}
    Q2 -->|"否，多数特征均有用"| Ridge["Ridge (L2)"]
    Q2 -->|"是"| Q3{"强信号特征间是否高度相关"}
    Q3 -->|"否"| Lasso["Lasso (L1)"]
    Q3 -->|"是或 d > n"| EN["ElasticNet (L1 + L2)"]
```

### 纯标准库实测：共线性 + 噪声数据上的四种模型对照

构造包含 7 个特征的数据集：`x0` 与 `x1` 高度共线（差值标准差仅 `0.02`，共同决定目标），`x2` 为独立有效特征，`x3`～`x6` 为 4 列纯高斯噪声。训练集仅 14 条，测试集 80 条。先严格用训练集均值和标准差缩放特征，再对比 OLS、Ridge、Lasso 与 ElasticNet 的系数向量与留出集 RMSE：

```python
import math
import random
from statistics import mean, pstdev


def solve_linear(A: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    M = [row[:] + [rhs] for row, rhs in zip(A, b)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[pivot] = M[pivot], M[col]
        diag = M[col][col]
        for r in range(col + 1, n):
            factor = M[r][col] / diag
            for c in range(col, n + 1):
                M[r][c] -= factor * M[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        s = M[r][n] - sum(M[r][c] * x[c] for c in range(r + 1, n))
        x[r] = s / M[r][r]
    return x


def fit_ridge(X: list[list[float]], y_vec: list[float], lam: float) -> tuple[float, list[float]]:
    # X 已经过中心化，无惩罚截距精确等于 mean(y_vec)
    n_obs, p = len(y_vec), len(X[0])
    y_bar = mean(y_vec)
    yc = [v - y_bar for v in y_vec]
    A = [
        [
            sum(X[i][a] * X[i][b] for i in range(n_obs)) / n_obs + (lam if a == b else 0.0)
            for b in range(p)
        ]
        for a in range(p)
    ]
    rhs = [sum(X[i][a] * yc[i] for i in range(n_obs)) / n_obs for a in range(p)]
    return y_bar, solve_linear(A, rhs)


def soft_threshold(z: float, gamma: float) -> float:
    if z > gamma:
        return z - gamma
    if z < -gamma:
        return z + gamma
    return 0.0


def fit_elastic_net(
    X: list[list[float]], y_vec: list[float], l1: float, l2: float, epochs: int = 500
) -> tuple[float, list[float]]:
    n_obs, p = len(y_vec), len(X[0])
    y_bar = mean(y_vec)
    yc = [v - y_bar for v in y_vec]
    w = [0.0] * p
    col_sq = [sum(X[i][j] ** 2 for i in range(n_obs)) / n_obs for j in range(p)]
    for _ in range(epochs):
        for j in range(p):
            rho_j = 0.0
            for i in range(n_obs):
                pred_others = sum(X[i][k] * w[k] for k in range(p) if k != j)
                rho_j += X[i][j] * (yc[i] - pred_others)
            rho_j /= n_obs
            w[j] = soft_threshold(rho_j, l1) / (col_sq[j] + l2)
    return y_bar, w


def rmse_eval(X: list[list[float]], y_vec: list[float], b: float, w: list[float]) -> float:
    return math.sqrt(
        mean(
            (b + sum(w[j] * row[j] for j in range(len(w))) - yt) ** 2
            for row, yt in zip(X, y_vec)
        )
    )


rng = random.Random(42)


def make_dataset(count: int) -> tuple[list[list[float]], list[float]]:
    X, Y = [], []
    for _ in range(count):
        x0 = rng.gauss(0.0, 1.0)
        x1 = x0 + rng.gauss(0.0, 0.02)
        x2 = rng.gauss(0.0, 1.0)
        noises = [rng.gauss(0.0, 1.0) for _ in range(4)]
        val = 3.0 + 1.5 * x0 + 1.5 * x1 - 1.2 * x2 + rng.gauss(0.0, 1.0)
        X.append([x0, x1, x2, *noises])
        Y.append(val)
    return X, Y


X_tr_raw, y_tr = make_dataset(14)
X_te_raw, y_te = make_dataset(80)
d_feat = len(X_tr_raw[0])
mu_x = [mean(row[j] for row in X_tr_raw) for j in range(d_feat)]
sd_x = [pstdev(row[j] for row in X_tr_raw) for j in range(d_feat)]
X_tr = [[(row[j] - mu_x[j]) / sd_x[j] for j in range(d_feat)] for row in X_tr_raw]
X_te = [[(row[j] - mu_x[j]) / sd_x[j] for j in range(d_feat)] for row in X_te_raw]

for name, (b_val, w_val) in [
    ("OLS (lam=0)", fit_ridge(X_tr, y_tr, lam=0.0)),
    ("Ridge (l2=0.10)", fit_ridge(X_tr, y_tr, lam=0.10)),
    ("Lasso (l1=0.25)", fit_elastic_net(X_tr, y_tr, l1=0.25, l2=0.0)),
    ("ElasticNet (l1=0.2,l2=0.1)", fit_elastic_net(X_tr, y_tr, l1=0.20, l2=0.10)),
]:
    tr_r = rmse_eval(X_tr, y_tr, b_val, w_val)
    te_r = rmse_eval(X_te, y_te, b_val, w_val)
    print(f"{name:<27} w={[round(v, 3) for v in w_val]}  tr={tr_r:.3f}  te={te_r:.3f}")
```

输出：

```text
OLS (lam=0)                 w=[11.149, -7.595, -1.568, 0.202, -0.149, -0.061, 0.274]  tr=0.762  te=1.426
Ridge (l2=0.10)             w=[1.524, 1.492, -1.087, -0.104, -0.061, 0.039, 0.286]  tr=0.861  te=1.091
Lasso (l1=0.25)             w=[2.705, 0.0, -0.86, -0.042, 0.0, 0.0, 0.053]  tr=1.014  te=1.058
ElasticNet (l1=0.2,l2=0.1)  w=[1.265, 1.203, -0.651, -0.201, 0.0, 0.0, 0.066]  tr=1.097  te=1.211
```

四组结果的差异与理论完全吻合：

- **OLS** 受 `x0` 与 `x1` 强共线性冲击，权重剧烈分裂为 `+11.149` 与 `-7.595`，训练误差最低（`0.762`）但测试 RMSE 最差（`1.426`）；
- **Ridge** 立刻将共线对拉回对称平衡（`1.524, 1.492`），测试 RMSE 降至 `1.091`，后四列噪声系数被压小但不为零；
- **Lasso** 精准舍弃 `x1`（`0.0`）将共线信号集中到 `x0`（`2.705`），并把两列噪声严格归零，获得最优测试 RMSE（`1.058`）；
- **ElasticNet** 既像 Ridge 一样均衡保留了 `x0, x1`（`1.265, 1.203`），又像 Lasso 一样把无关噪声置零，测试误差同样明显优于 OLS。

### 工程实践与 `scikit-learn` 自动调参示例

正则化强度 $\lambda$ 属于超参数，应使用交叉验证在验证集上搜索（见 [泛化、划分与模型选择](validation.md)）。以下示例展示如何在 `scikit-learn>=1.4` 中把标准化与内置交叉验证的正则化回归封装在同一管道中：

```python
from sklearn.linear_model import ElasticNetCV, LassoCV, RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ridge_pipe = make_pipeline(
    StandardScaler(),
    RidgeCV(alphas=[0.01, 0.1, 1.0, 10.0, 100.0], cv=5),
)

lasso_pipe = make_pipeline(
    StandardScaler(),
    LassoCV(cv=5, random_state=42, max_iter=5000),
)

enet_pipe = make_pipeline(
    StandardScaler(),
    ElasticNetCV(l1_ratio=[0.1, 0.5, 0.9], cv=5, random_state=42, max_iter=5000),
)

# 拟合后可读取被自动选中的超参数（例如 ridge_pipe[-1].alpha_）
# ridge_pipe.fit(X_train, y_train)
```

> 使用 `scikit-learn` 时，务必确认各估计器目标函数的缩放系数：`Ridge` 最小化 $\|X\mathbf{w}-\mathbf{y}\|_2^2 + \alpha \|\mathbf{w}\|_2^2$（不除以 $2n$），而 `Lasso` 与 `ElasticNet` 最小化 $\frac{1}{2n}\|X\mathbf{w}-\mathbf{y}\|_2^2 + \alpha \cdots$。同一数值的 `alpha` 在两者中的有效正则化强度相差 $2n$ 倍，不能直接横向比较 `alpha` 数值大小。

## 习题

??? question "习题 1：测试集 $R^2$ 为负与正则化前的两条硬前提"

    1. 某模型在训练集上 $R^2 = 0.85$，但在独立测试集上算出 $R^2 = -0.35$。这是否意味着代码算错了？负的 $R^2$ 具有什么实际含义？
    2. 在拟合 Ridge 或 Lasso 前，为什么通常必须先对数值特征做标准化，并且不能对截距项 $b$ 施加惩罚？

    ??? note "参考解答"

        1. 不是计算错误。测试集 $R^2 = 1 - \frac{\sum (y_i - \hat y_i)^2}{\sum (y_i - \bar y_{\text{test}})^2}$。当分子大于分母时，$R^2 < 0$，含义是**该模型在测试集上的平方误差比“直接全部预测测试集均值”还要差**，常见于严重过拟合、数据泄露或测试集分布剧烈偏移。
        2. 两个原因分别如下：
            - **标准化**：L1/L2 惩罚项直接约束系数值 $|w_j|$ 或 $w_j^2$。若特征 $x_1$ 单位从“米”换成“千米”，数值缩小 1000 倍，要维持同等预测贡献，$w_1$ 必须放大 1000 倍，从而承受放大 $10^3$～$10^6$ 倍的正则化惩罚。不统一量纲会使正则化强度随物理单位任意扭曲。
            - **不惩罚截距 $b$**：截距负责对齐目标变量的整体中心位置（平移不变性）。若惩罚 $b$，给所有标签 $y$ 统一加上常数偏移（如温度从摄氏度换成开尔文）会改变拟合斜率与残差，破坏模型对目标平移的合理响应。

??? question "习题 2：正交特征下的 Ridge 与 Lasso 解析收缩对比"

    设单特征已标准化（$\frac{1}{n}\sum x_i = 0$，$\frac{1}{n}\sum x_i^2 = 1$），标签已中心化（$\bar y = 0$），且普通最小二乘解为 $\hat w_{\text{OLS}} = \frac{1}{n}\sum x_i y_i = 0.40$。

    1. 当正则化系数 $\lambda = 0.25$ 时，分别计算 Ridge（目标 $\frac{1}{2n}\|xw - y\|_2^2 + \frac{\lambda}{2}w^2$）与 Lasso（目标 $\frac{1}{2n}\|xw - y\|_2^2 + \lambda |w|$）的最优权重 $\hat w$。
    2. 当 $\hat w_{\text{OLS}} = 0.20$、仍取 $\lambda = 0.25$ 时，两者的解又分别变为多少？概括两者收缩模式的本质差别。

    ??? note "参考解答"

        在单标准化特征下，Ridge 的解为 $\hat w_{\text{Ridge}} = \frac{\hat w_{\text{OLS}}}{1 + \lambda}$，Lasso 的解为软阈值 $\hat w_{\text{Lasso}} = \operatorname{sign}(\hat w_{\text{OLS}})\max(|\hat w_{\text{OLS}}| - \lambda, 0)$。

        1. 当 $\hat w_{\text{OLS}} = 0.40, \lambda = 0.25$ 时：
            - Ridge：$\hat w = \frac{0.40}{1.25} = 0.32$；
            - Lasso：$\hat w = 0.40 - 0.25 = 0.15$。
        2. 当 $\hat w_{\text{OLS}} = 0.20, \lambda = 0.25$ 时：
            - Ridge：$\hat w = \frac{0.20}{1.25} = 0.16$；
            - Lasso：因为 $|0.20| \le 0.25$，$\hat w = 0$。

        差异在于：**Ridge 执行按固定比例（$1/(1+\lambda)$）的乘法压缩**，无论原始系数多小都不会严格归零；**Lasso 执行固定幅度的减法截断（硬减去 $\lambda$）**，低于阈值的弱信号被彻底归零，高于阈值的强信号则被施加常数偏差收缩。

??? question "习题 3：多项式过拟合与 Ridge 抑振实操"

    从带噪正弦函数 $y = \sin(\pi x) + \varepsilon$（$x \in [-1, 1]$，$\varepsilon \sim \mathcal{N}(0, 0.2^2)$，固定随机种子 `7`）均匀采样 10 条训练点，并在 20 条无噪测试点上评估。用纯标准库实现多项式基展开（1 阶、3 阶、8 阶）与标准化后的 Ridge 回归，分别输出 `(deg=1, lam=0)`、`(deg=3, lam=0)`、`(deg=8, lam=0)` 以及 `(deg=8, lam=0.01)` 的训练 RMSE、测试 RMSE 与权重 $L_2$ 范数 `||w||_2`。

    ??? note "参考解答"

        ```python
        import math
        import random
        from statistics import mean, pstdev


        def solve_linear(A: list[list[float]], b: list[float]) -> list[float]:
            n = len(b)
            M = [row[:] + [rhs] for row, rhs in zip(A, b)]
            for col in range(n):
                pivot = max(range(col, n), key=lambda r: abs(M[r][col]))
                M[col], M[pivot] = M[pivot], M[col]
                diag = M[col][col]
                for r in range(col + 1, n):
                    factor = M[r][col] / diag
                    for c in range(col, n + 1):
                        M[r][c] -= factor * M[col][c]
            x = [0.0] * n
            for r in range(n - 1, -1, -1):
                s = M[r][n] - sum(M[r][c] * x[c] for c in range(r + 1, n))
                x[r] = s / M[r][r]
            return x


        def fit_ridge(
            X: list[list[float]], y_vec: list[float], lam: float
        ) -> tuple[float, list[float]]:
            n_obs, p = len(y_vec), len(X[0])
            y_bar = mean(y_vec)
            yc = [v - y_bar for v in y_vec]
            A = [
                [
                    sum(X[i][a] * X[i][b] for i in range(n_obs)) / n_obs
                    + (lam if a == b else 0.0)
                    for b in range(p)
                ]
                for a in range(p)
            ]
            rhs = [sum(X[i][a] * yc[i] for i in range(n_obs)) / n_obs for a in range(p)]
            return y_bar, solve_linear(A, rhs)


        def rmse_eval(
            X: list[list[float]], y_vec: list[float], b: float, w: list[float]
        ) -> float:
            return math.sqrt(
                mean(
                    (b + sum(w[j] * row[j] for j in range(len(w))) - yt) ** 2
                    for row, yt in zip(X, y_vec)
                )
            )


        def poly_features(xs_in: list[float], degree: int) -> list[list[float]]:
            return [[x ** k for k in range(1, degree + 1)] for x in xs_in]


        rng = random.Random(7)
        x_train = [-1.0 + 2.0 * i / 9.0 for i in range(10)]
        y_train = [math.sin(math.pi * x) + rng.gauss(0.0, 0.2) for x in x_train]
        x_test = [-0.95 + 1.9 * i / 19.0 for i in range(20)]
        y_test = [math.sin(math.pi * x) for x in x_test]

        for deg, lam in [(1, 0.0), (3, 0.0), (8, 0.0), (8, 1e-2)]:
            Xtr = poly_features(x_train, deg)
            Xte = poly_features(x_test, deg)
            mu = [mean(row[j] for row in Xtr) for j in range(deg)]
            sd = [pstdev(row[j] for row in Xtr) or 1.0 for j in range(deg)]
            Xtr_s = [[(row[j] - mu[j]) / sd[j] for j in range(deg)] for row in Xtr]
            Xte_s = [[(row[j] - mu[j]) / sd[j] for j in range(deg)] for row in Xte]
            b_p, w_p = fit_ridge(Xtr_s, y_train, lam=lam)
            tr_r = rmse_eval(Xtr_s, y_train, b_p, w_p)
            te_r = rmse_eval(Xte_s, y_test, b_p, w_p)
            l2_norm = math.sqrt(sum(v * v for v in w_p))
            print(
                f"deg={deg} lam={lam:<5g}  tr_RMSE={tr_r:.4f}  te_RMSE={te_r:.4f}  ||w||_2={l2_norm:.2f}"
            )
        ```

        输出：

        ```text
        deg=1 lam=0      tr_RMSE=0.5705  te_RMSE=0.4544  ||w||_2=0.49
        deg=3 lam=0      tr_RMSE=0.1478  te_RMSE=0.1188  ||w||_2=2.30
        deg=8 lam=0      tr_RMSE=0.0029  te_RMSE=0.2011  ||w||_2=18.29
        deg=8 lam=0.01   tr_RMSE=0.1634  te_RMSE=0.1453  ||w||_2=1.85
        ```

        1 阶直线欠拟合，训练与测试误差都很高；3 阶多项式最贴近单周期正弦曲线形态；8 阶无正则化几乎插值通过所有带噪训练点（`tr_RMSE=0.0029`），但权重范数暴涨到 `18.29`、测试误差恶化至 `0.2011`；加入 `lam=0.01` 的 L2 正则化后，8 阶模型的权重范数被约束回 `1.85`，测试 RMSE 也从 `0.2011` 显著回落至 `0.1453`。

## 参考资料

- [ApXML：机器学习入门](https://apxml.com/zh/courses/introduction-to-machine-learning)
- [ApXML：机器学习的概率与统计要点](https://apxml.com/zh/courses/probability-statistics-essentials-ml)
- [scikit-learn User Guide: Linear Models](https://scikit-learn.org/stable/modules/linear_model.html)
- [Statsmodels 文档：`statsmodels.regression.linear_model.OLS`](https://www.statsmodels.org/stable/generated/statsmodels.regression.linear_model.OLS.html)
- [Tibshirani (1996), *Regression Shrinkage and Selection via the Lasso*, JRSS-B](https://doi.org/10.1111/j.2517-6161.1996.tb02080.x)
- [James, Witten, Hastie, Tibshirani & Taylor (2023), *An Introduction to Statistical Learning with Applications in Python*](https://www.statlearning.com/)
