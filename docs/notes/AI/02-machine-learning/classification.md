# 逻辑回归与分类指标

本文整理监督学习中离散类别预测的基础框架：从线性打分到 Sigmoid 与 Softmax 概率映射、二元与多元交叉熵损失及数值稳定实现、线性决策边界与局部近邻方法对比、混淆矩阵与精确率 / 召回率 / $F_\beta$ 指标、ROC-AUC 与 PR-AUC 曲线语义，以及非对称代价下的阈值选择与概率校准。纯标准库示例基于 Python 3.14 可直接运行；文末附现代 `scikit-learn>=1.4` 分类与校准管道写法。

## 问题拆解：概率估计与行动决策

在监督学习里，分类任务预测离散标签 $y \in \{0, 1\}$（二分类）或 $y \in \{0, 1, \dots, K-1\}$（多分类）。工程实践中应把分类拆成两个相对独立的环节：

1. **概率估计或打分排序**：模型读取特征 $\mathbf{x} \in \mathbb{R}^d$，输出样本属于各类别的概率 $\hat{p} = P(y=1 \mid \mathbf{x})$ 或相对分数；
2. **决策规则（阈值选择）**：根据误报与漏报的实际代价，将连续概率映射为具体动作（例如拦截交易、触发告警或人工复核）。

如果直接套用 [线性回归与正则化](regression.md) 中的线性模型 $\hat{y} = \mathbf{w}^\top \mathbf{x} + b$ 配合平方损失去拟合 $0/1$ 标签，会遇到三个根本障碍：

- **输出无界**：线性组合的值域是 $(-\infty, +\infty)$，无法直接解释为 $[0, 1]$ 区间内的概率；
- **杠杆点干扰**：距离分类边界很远、本已分类完全正确的正样本会因为 $\mathbf{w}^\top \mathbf{x} + b \gg 1$ 产生巨大的平方误差，反向把决策边界拉偏；
- **误差假设失配**：平方损失隐含高斯噪声假设，而二分类标签服从伯努利分布，其方差 $p(1-p)$ 随均值变化，并非恒定。

## 从线性打分到概率映射

### 二元逻辑回归、对数几率与 Sigmoid

为了把实数域上的线性打分 $z = \mathbf{w}^\top \mathbf{x} + b$ 严格映射到 $(0, 1)$ 概率区间，逻辑回归对**对数几率（log-odds / logit）**建立线性模型：

$$
\ln \frac{p}{1 - p} = z = \mathbf{w}^\top \mathbf{x} + b
$$

其中 $\frac{p}{1-p}$ 称为事件发生的**几率（odds）**。反解 $p$ 即得到 **Sigmoid 函数**：

$$
p = \sigma(z) = \frac{1}{1 + e^{-z}}
$$

Sigmoid 具备几条便于分析和优化的解析性质：

- **单调有界**：$z \to +\infty$ 时 $\sigma(z) \to 1$，$z \to -\infty$ 时 $\sigma(z) \to 0$，$z = 0$ 时 $\sigma(0) = 0.5$；
- **中心对称**：$\sigma(-z) = 1 - \sigma(z)$；
- **导数自洽**：$\sigma'(z) = \sigma(z)\bigl(1 - \sigma(z)\bigr)$，在 $z = 0$ 处达到最大斜率 $0.25$，在 $|z|$ 很大时趋近于 $0$（饱和区）；
- **系数可解释**：其余特征不变时，$x_j$ 每增加 $1$ 个单位，对数几率增加 $w_j$，对应几率乘以 $e^{w_j}$（即几率比 $\text{OR} = e^{w_j}$）。例如 $w_j = \ln 3 \approx 1.099$ 意味着该特征每增 1 单位，正负类几率扩大为原来的 3 倍。

### 多分类 Softmax 与数值稳定化

面对 $K$ 个互斥类别，为每个类别 $k \in \{0, \dots, K-1\}$ 分配独立权重行 $\mathbf{w}_k$ 与偏置 $b_k$，得到打分向量（logits）$\mathbf{z} = W\mathbf{x} + \mathbf{b} \in \mathbb{R}^K$，再经 **Softmax** 归一化为合法概率分布：

$$
p_k = \operatorname{softmax}(\mathbf{z})_k = \frac{e^{z_k}}{\sum_{j=0}^{K-1} e^{z_j}}, \qquad \sum_{k=0}^{K-1} p_k = 1
$$

Softmax 对整体平移具有严格不变性：对任意常数 $m$，将所有分量替换为 $z_k - m$，分子分母同乘 $e^{-m}$ 相互抵消，概率分布保持不变。实际代码统一取 $m = \max_j z_j$：

$$
\operatorname{softmax}(\mathbf{z})_k = \frac{e^{z_k - m}}{\sum_{j=0}^{K-1} e^{z_j - m}}
$$

这样每个指数项的输入都 $\le 0$，彻底避免大 logits 触发浮点数 `OverflowError`，同时分母至少为 $1$（最大值项对应 $e^0 = 1$），不会出现全零下溢除零。

二元 Sigmoid 其实是 $K = 2$ 时 Softmax 的特例：若固定负类打分 $z_0 = 0$、正类打分 $z_1 = z$，则 $\frac{e^z}{e^0 + e^z} = \frac{1}{1 + e^{-z}} = \sigma(z)$。处理多分类问题时常见三种组织方式：

| 多分类策略 | 模型数量 | 概率一致性 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **多项逻辑回归（Softmax）** | 1 个联合模型（参数量约 $K d$） | 原生输出归一化联合概率，和为 1 | 类别互斥且需可靠概率输出的默认首选 |
| **One-vs-Rest（OvR）** | $K$ 个独立二分类器 | 各分类器概率之和未必为 1，需事后归一化 | 类别间允许共存（多标签）或基分类器仅支持二分类 |
| **One-vs-One（OvO）** | $\frac{K(K-1)}{2}$ 个两两分类器 | 通过投票汇总，默认无原生校准概率 | 类别数少、单分类器对样本量超线性敏感（如核 SVM） |

## 交叉熵损失与梯度优化

### 二元交叉熵与极大似然等价性

假设样本 $(\mathbf{x}_i, y_i)$ 相互独立，且 $y_i \mid \mathbf{x}_i \sim \operatorname{Bernoulli}(p_i)$，其中 $p_i = \sigma(\mathbf{w}^\top \mathbf{x}_i + b)$。单条样本的似然可统一写为 $p_i^{y_i}(1 - p_i)^{1 - y_i}$。最大化全体样本的对数似然，等价于最小化平均负对数似然，即**二元交叉熵（Binary Cross-Entropy, BCE / Log Loss）**：

$$
\mathcal{L}_{\text{BCE}}(\mathbf{w}, b) = -\frac{1}{n} \sum_{i=1}^{n} \Bigl[ y_i \ln p_i + (1 - y_i)\ln(1 - p_i) \Bigr]
$$

当 $y_i = 1$ 时，损失为 $-\ln p_i$：预测 $p_i = 0.8$ 的惩罚约为 $0.223$，预测 $p_i = 0.1$ 的惩罚飙升至 $2.303$，预测越自信且越错，惩罚按对数发散。与将 Sigmoid 嵌套在平方损失中的非凸表面不同，$\mathcal{L}_{\text{BCE}}$ 关于参数 $(\mathbf{w}, b)$ 是**全局凸函数**（详见 [概率与统计基础](../01-math-and-data/statistics.md) 与 [梯度与优化](../01-math-and-data/gradients.md)），不存在次优局部极小值。

求偏导并代入 $\sigma'(z) = p(1 - p)$，分母与导数项恰好约去，得到极其简洁的梯度形式：

$$
\frac{\partial \mathcal{L}_{\text{BCE}}}{\partial z_i} = \frac{1}{n}(p_i - y_i), \qquad
\nabla_{\mathbf{w}} \mathcal{L}_{\text{BCE}} = \frac{1}{n}\sum_{i=1}^{n}(p_i - y_i)\mathbf{x}_i, \qquad
\frac{\partial \mathcal{L}_{\text{BCE}}}{\partial b} = \frac{1}{n}\sum_{i=1}^{n}(p_i - y_i)
$$

这一梯度形式与线性回归完全同构，但对参数没有闭式矩阵解，需使用梯度下降、L-BFGS 或牛顿法（IRLS）迭代求解。

### 数值稳定公式与正则化必要性

直接先算 `p = sigmoid(z)` 再算 `math.log(p)` 在 $|z| > 40$ 时会因浮点精度下溢成 `p == 0.0` 或 `p == 1.0`，触发 `math.log(0)` 报错。将 $p = (1 + e^{-z})^{-1}$ 代入化简，可直接用原始 logits $z$ 计算稳定的单样本损失：

$$
\ell(z, y) = \max(z, 0) - y z + \ln\bigl(1 + e^{-|z|}\bigr)
$$

无论 $z = +1000$ 还是 $z = -1000$，指数输入 $-|z|$ 始终 $\le 0$，配合 `math.log1p` 可在全浮点范围内精确计算。

如果训练数据严格**线性可分**，无正则化的逻辑回归为了让每个正确样本的 $p_i \to 1$（或 $0$），会把 $\|\mathbf{w}\|_2$ 推向无穷大，导致模型在新数据上极度自信且权重发散。因此实际训练几乎总会加入 **L2 正则化**（仅惩罚权重 $\mathbf{w}$，不惩罚截距 $b$）：

$$
J(\mathbf{w}, b) = \mathcal{L}_{\text{BCE}}(\mathbf{w}, b) + \frac{\lambda}{2}\|\mathbf{w}\|_2^2
$$

加入 L2 后目标变为强凸函数，保证存在唯一有限全局最优解，对应梯度只需在 $\nabla_{\mathbf{w}}\mathcal{L}$ 上叠加 $\lambda \mathbf{w}$。

### 多元交叉熵

对于 $K$ 分类问题，令 $\mathbf{y}_i$ 为真实类别对应的独热向量（仅真实类 $c_i$ 处为 1），**多元交叉熵**定义为：

$$
\mathcal{L}_{\text{CE}} = -\frac{1}{n}\sum_{i=1}^{n}\sum_{k=0}^{K-1} y_{i,k}\ln p_{i,k} = -\frac{1}{n}\sum_{i=1}^{n}\ln p_{i, c_i}
$$

借助 Log-Sum-Exp 技巧，$\ln p_{i,c_i} = (z_{i,c_i} - m_i) - \ln\sum_j e^{z_{i,j} - m_i}$，既避免溢出错也减少两次指数/对数往返舍入。其对打分的梯度依然保持统一形态：

$$
\frac{\partial \mathcal{L}_{\text{CE}}}{\partial z_{i,k}} = \frac{1}{n}(p_{i,k} - y_{i,k})
$$

### 纯标准库实现：稳定二元逻辑回归与 Softmax

下面用 Python 3.14 标准库验证平移稳定 Softmax，并在二维合成数据上用批量梯度下降训练带 L2 正则化的逻辑回归（两个类别中心均不在原点，检验权重与截距的同步收敛）：

```python
import math
import random


def sigmoid(z: float) -> float:
    if z >= 0.0:
        return 1.0 / (1.0 + math.exp(-z))
    ez = math.exp(z)
    return ez / (1.0 + ez)


def stable_bce(z: float, y: int) -> float:
    return max(z, 0.0) - y * z + math.log1p(math.exp(-abs(z)))


def softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(v - m) for v in logits]
    total = sum(exps)
    return [v / total for v in exps]


print("stable softmax([1000, 1001, 999]):", [round(p, 4) for p in softmax([1000.0, 1001.0, 999.0])])

rng = random.Random(42)
X: list[list[float]] = []
y: list[int] = []
for _ in range(60):
    X.append([rng.gauss(1.0, 0.8), rng.gauss(1.2, 0.8)])
    y.append(0)
for _ in range(60):
    X.append([rng.gauss(3.0, 0.8), rng.gauss(2.8, 0.8)])
    y.append(1)

n, d = len(X), len(X[0])
w = [0.0] * d
b = 0.0
lr, lam = 0.25, 0.02

for epoch in range(1, 301):
    dw = [0.0] * d
    db = 0.0
    loss = 0.0
    for xi, yi in zip(X, y):
        z = w[0] * xi[0] + w[1] * xi[1] + b
        p = sigmoid(z)
        loss += stable_bce(z, yi)
        diff = p - yi
        dw[0] += diff * xi[0]
        dw[1] += diff * xi[1]
        db += diff
    loss = loss / n + 0.5 * lam * (w[0] ** 2 + w[1] ** 2)
    w[0] -= lr * (dw[0] / n + lam * w[0])
    w[1] -= lr * (dw[1] / n + lam * w[1])
    b -= lr * (db / n)
    if epoch in (1, 20, 80, 300):
        preds = [1 if sigmoid(w[0] * xi[0] + w[1] * xi[1] + b) >= 0.5 else 0 for xi in X]
        acc = sum(yp == yt for yp, yt in zip(preds, y)) / n
        print(f"epoch={epoch:<3d}  loss={loss:.4f}  acc={acc:.4f}  w=[{w[0]:.3f}, {w[1]:.3f}]  b={b:.3f}")
```

输出：

```text
stable softmax([1000, 1001, 999]): [0.2447, 0.6652, 0.09]
epoch=1    loss=0.6931  acc=0.5167  w=[0.124, 0.111]  b=0.000
epoch=20   loss=0.5013  acc=0.7250  w=[0.375, 0.248]  b=-0.694
epoch=80   loss=0.3302  acc=0.9500  w=[0.707, 0.556]  b=-2.195
epoch=300  loss=0.2093  acc=0.9917  w=[1.196, 1.101]  b=-4.526
```

第 1 轮参数全零时，所有样本概率为 $0.5$，交叉熵正好等于 $\ln 2 \approx 0.6931$；随着截距从 `0.000` 调整到 `-4.526`、权重收敛至 `[1.196, 1.101]`，决策直线 $1.196 x_1 + 1.101 x_2 - 4.526 = 0$ 恰好穿过两类均值连线的中点 $(2.0, 2.0)$ 附近。

## 决策边界与线性假设的边界

给定判定阈值 $\tau \in (0, 1)$，二元逻辑回归将样本判为正类的条件等价于：

$$
\sigma(\mathbf{w}^\top \mathbf{x} + b) \ge \tau \iff \mathbf{w}^\top \mathbf{x} + b \ge \ln \frac{\tau}{1 - \tau}
$$

满足等号的集合称为**决策边界**。在原始特征空间里，它是法向量为 $\mathbf{w}$ 的超平面：

- 默认阈值 $\tau = 0.5$ 对应 $\mathbf{w}^\top \mathbf{x} + b = 0$；
- 调整阈值 $\tau$ 只是改变右端常数项，在几何上等价于**沿法向量方向平行移动超平面**，不会旋转边界方向；
- 若真实类别呈同心圆、棋盘格（异或）等非线性结构，原始特征上的线性逻辑回归必然欠拟合。

突破线性边界通常有两条路径：一是做显式特征映射（如加入多项式项 $x_1^2, x_2^2, x_1 x_2$ 或分箱交叉特征），把原空间的非线性边界映射到高维空间变成超平面；二是改用非参数局部模型或分段模型，例如 **K-近邻（KNN）** 与 [决策树与集成学习](trees.md)。KNN 不做显式参数拟合，预测时按距离检索最近的 $k$ 个训练样本并投票（距离度量前务必先做 [数据预处理与特征工程](../01-math-and-data/preprocessing.md) 中的特征缩放）。

| 分类器类型 | 决策边界形态 | 训练与推理复杂度（样本 $n$、维度 $d$） | 概率质量与可解释性 | 主要短板 |
| :--- | :--- | :--- | :--- | :--- |
| **线性逻辑回归** | 单一超平面 | 训练 `O(T n d)`，推理 `O(d)` | 概率校准好，权重对应对数几率 | 无法拟合原始空间非线性边界 |
| **多项式特征 + 逻辑回归** | 光滑曲面（圆、抛物面等） | 随高阶组合维度 $d'$ 增长 | 保留凸优化与较佳概率质量 | 维度爆炸，需强正则化与人工设计特征 |
| **K-近邻（KNN）** | 局部任意分段非线性边界 | 几乎无训练；朴素推理 `O(n d)` | 邻域投票比例较粗糙，受 $k$ 影响大 | 高维下受维度灾难困扰，内存与查询开销大 |
| **树模型 / 梯度提升树** | 轴对齐阶梯状矩形区域 | 见 [决策树与集成学习](trees.md) | 需视任务检验校准，支持特征贡献分析 | 难以平滑外推，对线性斜边界需较深分裂 |

## 混淆矩阵与基础分类指标

当正负样本高度不平衡时，**准确率（Accuracy）**很容易给出虚假的高分。例如欺诈检测或罕见病筛查中正例仅占 1%，一个恒定输出“全部负例”的无效模型也能拿到 99% 的准确率，却一条真实风险都没有抓到。

要看清模型究竟错在哪里，需要将二分类预测与真实标签交叉统计为四类计数，构成**混淆矩阵（Confusion Matrix）**：

| 真实 \ 预测 | 预测为正例（Positive） | 预测为负例（Negative） | 行合计 |
| :--- | :--- | :--- | :--- |
| **实际为正例** | **真正例（TP）** | **假负例（FN）**，漏报 / 第二类错误 | $P = TP + FN$ |
| **实际为负例** | **假正例（FP）**，误报 / 第一类错误 | **真负例（TN）** | $N = FP + TN$ |

基于这四个计数衍生出所有核心阈值指标：

| 指标 | 公式 | 语义解读 | 典型优先场景 |
| :--- | :--- | :--- | :--- |
| **准确率（Accuracy）** | $\frac{TP + TN}{TP + FP + TN + FN}$ | 全部样本中被判对的比例 | 类别接近均衡且误报、漏报代价相近 |
| **精确率（Precision）** | $\frac{TP}{TP + FP}$ | 判为正例的结果里，真正是正例的比例 | 垃圾邮件拦截、推荐精选（严控误伤） |
| **召回率（Recall / TPR）** | $\frac{TP}{TP + FN}$ | 所有真实正例里，被成功找出来的比例 | 癌症筛查、欺诈初筛、安全告警（严控漏报） |
| **假正率（FPR）** | $\frac{FP}{FP + TN}$ | 所有真实负例里，被误报为正例的比例 | ROC 曲线横轴、误报率 SLA 约束 |
| **特异度（Specificity / TNR）** | $\frac{TN}{TN + FP} = 1 - \text{FPR}$ | 所有真实负例里，被正确放行的比例 | 医学诊断排查阴性样本 |
| **$F_1$ 分数** | $\frac{2 \cdot P \cdot R}{P + R} = \frac{2TP}{2TP + FP + FN}$ | 精确率与召回率的调和平均（不含 $TN$） | 正例稀少且需兼顾查全与查准 |
| **$F_\beta$ 分数** | $(1 + \beta^2)\frac{P \cdot R}{\beta^2 P + R}$ | 召回率权重是精确率的 $\beta$ 倍 | $\beta = 2$ 重召回，$\beta = 0.5$ 重精确 |

使用这些指标时需留意三个细节：

1. **调和平均的木桶效应**：若精确率为 $1.0$、召回率为 $0.02$，算术平均高达 $0.51$，而 $F_1 \approx 0.039$，会如实暴露短板。
2. **零分母约定**：阈值设得过高导致 $TP + FP = 0$（模型一条正例都没报）时，精确率分母为零。代码和评测报告必须显式说明处理规则（常见为记 0 或标注未触发告警），避免静默产出 `NaN`。
3. **多分类汇总口径**：将二分类指标推广到 $K$ 类时有三种平均方式——**宏平均（Macro）**对每个类别先算指标再等权求均值，对样本极少的尾类最敏感；**微平均（Micro）**先全局累加所有类的 $TP, FP, FN$ 再算一次指标，在单标签互斥多分类中 $\text{Micro-Precision} = \text{Micro-Recall} = \text{Micro-}F_1 = \text{Accuracy}$；**加权平均（Weighted）**按各类真实样本数加权，容易被大类掩盖小类失效。

## 排序曲线、阈值选择与概率校准

固定单个阈值只能反映分类器在一个工作点上的切片表现。将模型输出的连续分数按阈值从高到低扫描，就能评估整体的排序质量，再结合业务代价选出落地的操作点：

```mermaid
flowchart LR
    X["输入特征 x"] --> M["分类模型打分 logits z"]
    M --> P["概率映射与后处理校准 p"]
    P --> R["全局排序评估 (ROC-AUC / PR-AUC)"]
    P --> T["验证集阈值选择 tau (代价矩阵 / 指标约束)"]
    T --> D["离散决策 y_hat 与测试集最终汇报"]
```

### ROC-AUC 与 PR-AUC 的适用边界

**ROC 曲线与 ROC-AUC**以假正率 $\text{FPR} = \frac{FP}{FP+TN}$ 为横轴、真正率 $\text{TPR} = \frac{TP}{TP+FN}$ 为纵轴，从 $(0, 0)$ 延伸到 $(1, 1)$，随机猜测对应面积 $0.5$ 的对角线。ROC-AUC 有一个直接的概率排序解释——随机各抽一条正样本与负样本，正样本得分高于负样本的概率（平局折半）：

$$
\text{ROC-AUC} = P\bigl(s(x^+) > s(x^-)\bigr) + \frac{1}{2}P\bigl(s(x^+) = s(x^-)\bigr)
$$

因为 TPR 和 FPR 各自都在真实正例和真实负例内部归一化，ROC-AUC 对正负类先验比例不敏感。这在类别极度不平衡时是把双刃剑：当负例有 10 万条、正例只有 100 条时，FPR 仅升高 $0.01$ 就意味着多出 1000 条误报，精确率暴跌，但 ROC 曲线在左侧几乎看不出明显变化。

**PR 曲线与 PR-AUC（Average Precision, AP）**以召回率 Recall 为横轴、精确率 Precision 为纵轴，曲线基线等于数据集中正例的自然占比 $\pi = \frac{P}{P+N}$。因为精确率分母直接包含 $FP$ 绝对数量，PR 曲线在正例稀缺场景（如欺诈、点击率、异常检测）下对误报极其敏感，更能反映模型头部打分是否干净。

PR 曲线在扫描阈值时常呈锯齿状，直接对离散点做线性梯形积分会高估面积；工程上（如 `scikit-learn` 的 `average_precision_score`）采用阶梯求和：

$$
\text{AP} = \sum_{k} (R_k - R_{k-1}) P_k
$$

### 非对称代价下的贝叶斯最优阈值

当误报（FP）代价为 $C_{\text{FP}}$、漏报（FN）代价为 $C_{\text{FN}}$（假设判对代价为 $0$）时，对一条真实后验概率为 $p$ 的样本：

- 判为正例的期望代价是 $(1 - p) C_{\text{FP}}$；
- 判为负例的期望代价是 $p C_{\text{FN}}$。

选择期望代价更小的动作，可得判为正例的**贝叶斯最优阈值**：

$$
(1 - p) C_{\text{FP}} \le p C_{\text{FN}} \iff p \ge \tau^* = \frac{C_{\text{FP}}}{C_{\text{FP}} + C_{\text{FN}}}
$$

例如漏报一条风险的代价是误报的 10 倍（$C_{\text{FN}} = 10, C_{\text{FP}} = 1$），则最优决策阈值不再是默认的 $0.5$，而是大幅下调至 $\tau^* = \frac{1}{1 + 10} \approx 0.091$。

### 纯标准库实测：不平衡数据上的曲线分歧与代价最优阈值

下面用 Python 3.14 生成正例占比约 6.5% 的已校准二分类数据，同时计算 ROC-AUC、PR-AUC（AP）以及多个阈值下的混淆矩阵与非对称代价（$10 \cdot FN + FP$）：

```python
import math
import random


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z)) if z >= 0.0 else math.exp(z) / (1.0 + math.exp(z))


def confusion_counts(
    scores: list[float], labels: list[int], threshold: float
) -> tuple[int, int, int, int]:
    tp = sum(s >= threshold and yt == 1 for s, yt in zip(scores, labels))
    fp = sum(s >= threshold and yt == 0 for s, yt in zip(scores, labels))
    fn = sum(s < threshold and yt == 1 for s, yt in zip(scores, labels))
    tn = len(labels) - tp - fp - fn
    return tp, fp, fn, tn


def roc_auc_pairwise(scores: list[float], labels: list[int]) -> float:
    pos = [s for s, yt in zip(scores, labels) if yt == 1]
    neg = [s for s, yt in zip(scores, labels) if yt == 0]
    wins = sum(1.0 if sp > sn else (0.5 if sp == sn else 0.0) for sp in pos for sn in neg)
    return wins / (len(pos) * len(neg))


def average_precision(scores: list[float], labels: list[int]) -> float:
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    total_pos = sum(labels)
    tp = fp = 0
    ap = 0.0
    prev_recall = 0.0
    i = 0
    while i < len(order):
        j = i
        while j < len(order) and scores[order[j]] == scores[order[i]]:
            if labels[order[j]] == 1:
                tp += 1
            else:
                fp += 1
            j += 1
        recall = tp / total_pos
        precision = tp / (tp + fp)
        ap += (recall - prev_recall) * precision
        prev_recall = recall
        i = j
    return ap


rng = random.Random(2026)
scores_imb: list[float] = []
y_imb: list[int] = []
for _ in range(400):
    p = sigmoid(rng.gauss(-4.2, 2.2))
    scores_imb.append(p)
    y_imb.append(1 if rng.random() < p else 0)

print(f"n={len(y_imb)}  positives={sum(y_imb)} ({sum(y_imb) / len(y_imb):.2%})")
print(f"ROC-AUC = {roc_auc_pairwise(scores_imb, y_imb):.4f}")
print(f"PR-AUC (AP) = {average_precision(scores_imb, y_imb):.4f}")
print("thr   TP  FP  FN  TN   Prec    Rec     F1    FPR   Cost(10*FN+FP)")
for thr in [0.05, 0.09, 0.20, 0.40, 0.50, 0.70]:
    tp, fp, fn, tn = confusion_counts(scores_imb, y_imb, thr)
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    cost = 10 * fn + fp
    print(f"{thr:4.2f}  {tp:2d}  {fp:3d}  {fn:2d} {tn:3d}  {prec:6.3f} {rec:6.3f} {f1:6.3f} {fpr:6.3f}  {cost:4d}")
```

输出：

```text
n=400  positives=26 (6.50%)
ROC-AUC = 0.9024
PR-AUC (AP) = 0.4282
thr   TP  FP  FN  TN   Prec    Rec     F1    FPR   Cost(10*FN+FP)
0.05  24   94   2 280   0.203  0.923  0.333  0.251   114
0.09  21   65   5 309   0.244  0.808  0.375  0.174   115
0.20  14   24  12 350   0.368  0.538  0.438  0.064   144
0.40   4    7  22 367   0.364  0.154  0.216  0.019   227
0.50   4    3  22 371   0.571  0.154  0.242  0.008   223
0.70   3    0  23 374   1.000  0.115  0.207  0.000   230
```

这组实测结果清晰揭示了三类常见误区：

- **ROC-AUC 与 PR-AUC 观感差异巨大**：同样一份预测，ROC-AUC 高达 `0.9024`，但 PR-AUC 仅 `0.4282`。在 `thr=0.20` 处 `FPR` 看似只有 `0.064`，精确率却已降至 `0.368`（超过六成报警是误报）。
- **默认阈值 `0.50` 在不平衡与非对称代价下代价极高**：`thr=0.50` 漏掉 26 个正例中的 22 个，总代价高达 `223`；将阈值移至理论贝叶斯点 $\tau^* = 1/11 \approx 0.091$ 附近（受有限样本波动影响，`0.05` 与 `0.09` 代价分别为 `114` 和 `115`），总代价几乎腰斩。
- **最高 $F_1$ 不等于最低业务代价**：$F_1$ 在 `thr=0.20` 达到峰值 `0.438`，对应业务代价却是 `144`，因为 $F_1$ 隐式把误报与漏报看得同等重要，而业务上漏报代价是误报的 10 倍。

### 概率校准与验证集隔离

套用贝叶斯最优阈值 $\tau^*$ 有一个硬前提：模型输出的概率必须**经过校准（well-calibrated）**——也就是说，在所有预测概率落在 $0.8$ 附近的样本中，真实正例比例确实接近 80%。逻辑回归由于直接最小化严格恰当评分规则（交叉熵），在特征与线性假设匹配时原生校准较好；但朴素贝叶斯、随机森林、深度神经网络或经过过采样 / 类别加权的模型，输出概率往往系统性偏高或偏低。

评估校准常用两个指标：

- **Brier Score**：$\text{BS} = \frac{1}{n}\sum_{i=1}^n (p_i - y_i)^2$，越小越好，综合反映排序区分度与校准误差；
- **期望校准误差（ECE）**：将 $[0, 1]$ 划分为 $M$ 个等宽区间 $B_m$，计算各桶内平均预测概率 $\overline{p}_m$ 与真实正例频率 $\overline{y}_m$ 之差的加权绝对和：

$$
\text{ECE} = \sum_{m=1}^{M} \frac{|B_m|}{n} \bigl|\overline{y}_m - \overline{p}_m\bigr|
$$

如果模型排序能力良好但校准失真，可在独立校准集上做后处理：样本量较少或失真呈 S 形时用 **Platt Scaling（逻辑回归单参数/双参数重映射）**，样本充足且存在非单调 S 形偏差时用 **保序回归（Isotonic Regression）**。无论调整阈值还是拟合校准器，都只能使用验证集或交叉验证折外预测，最终指标必须在完全未参与调优的留出测试集上报告（详见 [泛化、划分与模型选择](validation.md)）。

## 工程实践与 `scikit-learn` 分类管道

在 `scikit-learn>=1.4` 环境中，可将标准化、带正则化的逻辑回归与概率校准串联在同一工作流中（以下片段需安装 `scikit-learn`）：

```python
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

# 注意：scikit-learn 中 C = 1 / lambda，C 越小正则化越强
base_clf = make_pipeline(
    StandardScaler(),
    LogisticRegression(
        C=1.0,
        penalty="l2",
        solver="lbfgs",
        max_iter=1000,
    ),
)

# 若存在概率失真（或换成树模型 / SVM 后），可在交叉验证折上做校准
calibrated_clf = CalibratedClassifierCV(base_clf, method="sigmoid", cv=5)

# 拟合与评估流程：
# calibrated_clf.fit(X_train, y_train)
# probs_val = calibrated_clf.predict_proba(X_val)[:, 1]
# 在验证集 probs_val 上按业务代价选定阈值 tau，再到 X_test 上评估最终表现
```

> 使用 `class_weight="balanced"` 或对少数类做过采样（如 SMOTE）会人为改变训练集中的正负先验比例，从而把输出概率整体抬高、破坏原始校准。若业务依赖真实概率或直接套用贝叶斯最优阈值 $\tau^* = \frac{C_{\text{FP}}}{C_{\text{FP}} + C_{\text{FN}}}$，应保持原始分布训练并通过调整阈值或先验校正（prior adjustment）处理不平衡，而不是盲目加权后再沿用 `0.5` 阈值。

## 习题

??? question "习题 1：ROC-AUC、PR-AUC 与类别加权的校准陷阱"

    1. 在正例占比仅 `0.5%` 的欺诈交易检测场景中，模型 A 的 ROC-AUC 为 `0.96`、PR-AUC 为 `0.28`；模型 B 的 ROC-AUC 为 `0.94`、PR-AUC 为 `0.45`。若团队每天只能人工复核得分最高的前 100 笔交易，应优先深入排查哪个模型？为什么 ROC-AUC 高的一方 PR-AUC 反而更低？
    2. 某工程师在训练逻辑回归时开启了 `class_weight="balanced"`，训练完成后直接把模型输出的概率代入贝叶斯最优阈值公式 $\tau^* = \frac{C_{\text{FP}}}{C_{\text{FP}} + C_{\text{FN}}}$ 做线上拦截。这一做法存在什么问题？应如何修正？

    ??? note "参考解答"

        1. 应优先关注**模型 B**。人工复核前 100 笔交易关注的是极高分头部区域的精确率（Precision@K）。ROC-AUC 对全区间正负对排序等权计分：模型 A 可能把大量低分负样本排在最末尾，而在极高分头部混入了较多假正例，使得 FPR 几乎不变、ROC-AUC 依然很高，但头部精确率和 PR-AUC 明显逊色于模型 B。
        2. 开启 `class_weight="balanced"` 等价于按反比例放大少数类损失权重，相当于人为将训练先验从真实比例 $\pi$ 改写为 $0.5$，导致输出对数几率整体平移了 $+\ln\frac{1-\pi}{\pi}$，概率被系统性高估（不再校准）。若直接代入基于真实概率推导的 $\tau^*$，会产生远超预期的误报（等于重复对少数类加权了两次）。修正方式有两种：一是关闭 `class_weight`、在真实分布上训练并校准后直接使用 $\tau^*$；二是若保留加权，则在预测阶段把对数几率减回偏移量 $\ln\frac{1-\pi}{\pi}$ 或在原始分布验证集上重新搜索最优阈值。

??? question "习题 2：混淆矩阵、$F_\beta$ 与非对称代价手算"

    某二分类模型在 100 条验证样本上的打分结果下，两个候选阈值的四格计数如下：

    - 阈值 $\tau_1 = 0.60$：$TP = 12, FP = 3, FN = 8, TN = 77$；
    - 阈值 $\tau_2 = 0.25$：$TP = 18, FP = 18, FN = 2, TN = 62$。

    1. 分别计算两个阈值下的 Precision、Recall、FPR、$F_1$ 与 $F_2$（保留 3 位小数）。
    2. 若一次漏报（FN）代价为 8、一次误报（FP）代价为 1，哪个阈值总代价更低？能否直接将这两个阈值中的最低代价当作模型上线后的真实表现汇报？

    ??? note "参考解答"

        1. 逐项计算（注意两阈值下真实正例均为 $P = 20$，真实负例均为 $N = 80$）：
            - $\tau_1 = 0.60$：
                - $\text{Precision} = \frac{12}{12+3} = 0.800$，$\text{Recall} = \frac{12}{20} = 0.600$，$\text{FPR} = \frac{3}{80} = 0.038$；
                - $F_1 = \frac{2 \times 0.800 \times 0.600}{0.800 + 0.600} \approx 0.686$；
                - $F_2 = \frac{5 \times 0.800 \times 0.600}{4 \times 0.800 + 0.600} = \frac{2.4}{3.8} \approx 0.632$。
            - $\tau_2 = 0.25$：
                - $\text{Precision} = \frac{18}{18+18} = 0.500$，$\text{Recall} = \frac{18}{20} = 0.900$，$\text{FPR} = \frac{18}{80} = 0.225$；
                - $F_1 = \frac{2 \times 0.500 \times 0.900}{0.500 + 0.900} \approx 0.643$；
                - $F_2 = \frac{5 \times 0.500 \times 0.900}{4 \times 0.500 + 0.900} = \frac{2.25}{2.9} \approx 0.776$。
        2. 代价 $8 \cdot FN + FP$：$\tau_1$ 为 $8 \times 8 + 3 = 67$，$\tau_2$ 为 $8 \times 2 + 18 = 34$，因此 $\tau_2$ 代价明显更低（与更看重召回的 $F_2$ 排序一致）。不能直接将 `34` 当作上线真实表现：因为阈值是看着这 100 条验证样本的标签挑出来的，存在选择偏差，必须把选定的 $\tau_2$ 冻结后在独立测试集上重新计算代价并汇报。

??? question "习题 3：验证“单调拉伸不改变 ROC-AUC，却会破坏概率校准”"

    使用 Python 3.14 标准库，以固定随机种子 `11` 生成 1000 条样本：先抽样 $z_i \sim \mathcal{N}(0, 1.8^2)$，令真实概率 $p_i = \sigma(z_i)$ 并按该概率采样二元标签 $y_i \in \{0, 1\}$。再构造一组过度自信预测 $q_i = \sigma(2.5 z_i)$。编写代码分别计算两组概率预测的 ROC-AUC、Brier Score 与 5 等宽分桶的 ECE，并解释现象。

    ??? note "参考解答"

        ```python
        import math
        import random


        def sigmoid(z: float) -> float:
            return 1.0 / (1.0 + math.exp(-z)) if z >= 0.0 else math.exp(z) / (1.0 + math.exp(z))


        def roc_auc_pairwise(scores: list[float], labels: list[int]) -> float:
            pos = [s for s, yt in zip(scores, labels) if yt == 1]
            neg = [s for s, yt in zip(scores, labels) if yt == 0]
            wins = sum(1.0 if sp > sn else (0.5 if sp == sn else 0.0) for sp in pos for sn in neg)
            return wins / (len(pos) * len(neg))


        def brier_and_ece(
            probs: list[float], labels: list[int], n_bins: int = 5
        ) -> tuple[float, float]:
            n_obs = len(labels)
            brier = sum((p - yt) ** 2 for p, yt in zip(probs, labels)) / n_obs
            ece = 0.0
            for b_idx in range(n_bins):
                lo = b_idx / n_bins
                hi = (b_idx + 1) / n_bins
                bucket = [
                    (p, yt)
                    for p, yt in zip(probs, labels)
                    if (lo <= p < hi) or (b_idx == n_bins - 1 and p == hi)
                ]
                if not bucket:
                    continue
                avg_conf = sum(p for p, _ in bucket) / len(bucket)
                avg_acc = sum(yt for _, yt in bucket) / len(bucket)
                ece += (len(bucket) / n_obs) * abs(avg_acc - avg_conf)
            return brier, ece


        rng = random.Random(11)
        z_vals = [rng.gauss(0.0, 1.8) for _ in range(1000)]
        true_p = [sigmoid(z) for z in z_vals]
        y_cal = [1 if rng.random() < p else 0 for p in true_p]
        overconf_p = [sigmoid(2.5 * z) for z in z_vals]

        for name, ps in [("well_calibrated", true_p), ("overconfident", overconf_p)]:
            auc = roc_auc_pairwise(ps, y_cal)
            brier, ece = brier_and_ece(ps, y_cal, n_bins=5)
            print(f"{name:<16s}  ROC-AUC={auc:.4f}  Brier={brier:.4f}  ECE={ece:.4f}")
        ```

        输出：

        ```text
        well_calibrated   ROC-AUC=0.8715  Brier=0.1466  ECE=0.0400
        overconfident     ROC-AUC=0.8715  Brier=0.1579  ECE=0.1079
        ```

        因为 $z \mapsto \sigma(2.5 z)$ 是严格单调递增变换，任意两样本的相对顺序完全未变，所以两组预测的 ROC-AUC 精确相等（均为 `0.8715`）。但过度自信预测把中等概率极端地推向 `0` 和 `1`，导致 Brier Score 从 `0.1466` 恶化至 `0.1579`，ECE 更是上升至 2.7 倍（`0.0400` 升至 `0.1079`）。这说明仅凭 ROC-AUC 无法判断概率是否可靠，凡依赖绝对概率做决策或融合的场景必须单独检查校准指标。

## 参考资料

- [ApXML：机器学习入门](https://apxml.com/zh/courses/introduction-to-machine-learning)
- [ApXML：模型评估与衡量指标要点](https://apxml.com/zh/courses/basics-model-evaluation-metrics)
- [scikit-learn User Guide: Logistic Regression](https://scikit-learn.org/stable/modules/linear_model.html#logistic-regression)
- [scikit-learn User Guide: Metrics and Scoring](https://scikit-learn.org/stable/modules/model_evaluation.html)
- [Davis & Goadrich (2006), *The Relationship Between Precision-Recall and ROC Curves*, ICML 2006](https://doi.org/10.1145/1143844.1143874)
- [Hastie, Tibshirani & Friedman (2009), *The Elements of Statistical Learning*](https://hastie.su.domains/ElemStatLearn/)
