# 决策树与集成学习

本文整理表格数据建模中最核心的非参数模型族：单棵 CART 决策树的分裂准则、剪枝策略与外推边界，Bagging 与随机森林的方差削减机理，从 AdaBoost 到 GBDT 的函数空间梯度下降，以及现代梯度提升框架 XGBoost、LightGBM 与 CatBoost 的二阶目标推导、显式正则化与系统加速设计。纯标准库示例以 Python 3.14 为基准可直接运行；文末附现代主流树模型库的统一工程配置与调参顺序。

## 单棵决策树：递归二分与分裂准则

当特征与目标之间存在非线性转折、阈值效应或高阶交互时，单一超平面模型（如 [线性回归与正则化](regression.md) 或 [逻辑回归与分类指标](classification.md)）需要大量人工构造特征才能拟合。决策树（以 CART 为代表）采用**递归二分（recursive binary splitting）**直接把特征空间切分为若干轴对齐的矩形区域：

- **内部节点**：选择单个特征 $x_j$ 与阈值 $s$，按 $x_j \le s$ 将样本分流至左右子树；
- **叶节点**：不再继续分裂，对落入该区域的所有样本给出统一的常数预测（回归树输出目标均值，分类树输出各类别占比或多数类）。

因为内部节点只关心特征值的相对顺序，单棵决策树对数值特征的**严格单调变换保持不变**（例如取对数或做线性缩放不改变分裂点排序，无需预先标准化）。但叶节点输出常数的结构也带来两条固有边界：面对斜对角线性边界需要锯齿状多层分裂来逼近；面对**超出训练集取值范围的输入无法平滑外推**，只能沿用最边缘叶节点的常数。

### 三类核心分裂准则

构建节点时，算法遍历候选特征与切分阈值，寻找令分裂后“不纯度”或“误差”下降最多的切分：

| 任务类型 | 分裂准则 | 单节点指标公式 | 分裂目标与特性 |
| :--- | :--- | :--- | :--- |
| **分类（CART 默认）** | **基尼不纯度（Gini）** | $G(D) = 1 - \sum_{c=1}^{K} p_c^2$ | 最小化加权子节点不纯度 $\frac{\lvert D_L \rvert}{\lvert D \rvert}G(D_L) + \frac{\lvert D_R \rvert}{\lvert D \rvert}G(D_R)$；无对数运算，计算快 |
| **分类（ID3 / C4.5 / 可选）** | **信息熵（Entropy）与信息增益** | $H(D) = -\sum_{c=1}^{K} p_c \log_2 p_c$ | 最大化信息增益 $IG = H(D) - \sum \frac{\lvert D_v \rvert}{\lvert D \rvert}H(D_v)$；多路分裂时偏向高基数特征，C4.5 引入增益率修正 |
| **回归（CART 默认）** | **平方误差和（SSE / 方差缩减）** | $\text{SSE}(D) = \sum_{i \in D}(y_i - \bar{y}_D)^2$ | 最小化 $\text{SSE}(D_L) + \text{SSE}(D_R)$；等价于按样本量加权最小化子节点方差 |

以二分类为例，当两类各占一半（$p = 0.5$）时，基尼不纯度达到最大值 $0.5$、信息熵达到最大值 $1$；当节点全部属于同一类别（$p = 0$ 或 $1$）时，两者均为 $0$。分裂评估必须按子节点样本占比 $\frac{|D_L|}{|D|}$ 与 $\frac{|D_R|}{|D|}$ 加权，避免把仅包含一两条样本的“纯叶子”赋予过高权重。

### 过拟合与剪枝

如果不限制生长，决策树可以一直分裂到每个叶子只剩一条训练样本，使训练误差降为零，同时把偶发噪声完全背下来。控制树复杂度有两类互补机制：

1. **预剪枝（Pre-pruning）**：在分裂前设置硬停机阈值，包括最大深度 `max_depth`、继续分裂所需最小样本数 `min_samples_split`、叶节点最小样本数 `min_samples_leaf` 以及最小不纯度下降 `min_impurity_decrease`。预剪枝省算力，但可能出现**短视效应（horizon effect）**——某一步单看分裂收益不大而被提前截断，错失后续一步大幅降损的机会。
2. **后剪枝（Post-pruning）**：先允许树生长到较深，再自底向上合并收益不足的子树。CART 采用**最小代价复杂度剪枝（Cost-Complexity Pruning, CCP）**，在误差与叶节点数量 $|T|$ 之间权衡：

$$
R_\alpha(T) = R(T) + \alpha |T|
$$

其中 $\alpha \ge 0$ 控制每增加一个叶节点至少需要带来的误差缩减；增大 $\alpha$ 会得到一串严格嵌套的精简子树，再通过交叉验证选出泛化最优的 $\alpha$（见 [泛化、划分与模型选择](validation.md)）。

### 纯标准库实测：树深欠拟合 / 过拟合与外推失效

下面用 Python 3.14 标准库实现最小 CART 回归树，在含上升线性趋势与正弦波动的带噪数据 $y = 0.6 x + \sin(x) + \varepsilon$（训练区 $x \in [0, 9.67]$）上对比不同深度，同时测试区间外 $x = 20.0$ 的预测行为：

```python
import math
import random
from statistics import mean


def sse(values: list[float]) -> float:
    m = mean(values)
    return sum((v - m) ** 2 for v in values)


def fit_reg_tree(
    X: list[list[float]], y: list[float], max_depth: int, min_leaf: int = 1, depth: int = 0
) -> dict:
    if depth >= max_depth or len(y) < 2 * min_leaf or len(set(y)) == 1:
        return {"leaf": mean(y)}
    n_samples, n_features = len(X), len(X[0])
    best_score = sse(y)
    best_split = None
    for f in range(n_features):
        vals = sorted({row[f] for row in X})
        for i in range(len(vals) - 1):
            thr = 0.5 * (vals[i] + vals[i + 1])
            l_idx = [k for k in range(n_samples) if X[k][f] <= thr]
            r_idx = [k for k in range(n_samples) if X[k][f] > thr]
            if len(l_idx) < min_leaf or len(r_idx) < min_leaf:
                continue
            score = sse([y[k] for k in l_idx]) + sse([y[k] for k in r_idx])
            if score < best_score:
                best_score = score
                best_split = (f, thr, l_idx, r_idx)
    if best_split is None:
        return {"leaf": mean(y)}
    f, thr, l_idx, r_idx = best_split
    return {
        "feature": f,
        "threshold": thr,
        "left": fit_reg_tree([X[k] for k in l_idx], [y[k] for k in l_idx], max_depth, min_leaf, depth + 1),
        "right": fit_reg_tree([X[k] for k in r_idx], [y[k] for k in r_idx], max_depth, min_leaf, depth + 1),
    }


def predict_tree(node: dict, x: list[float]) -> float:
    while "leaf" not in node:
        node = node["left"] if x[node["feature"]] <= node["threshold"] else node["right"]
    return node["leaf"]


def rmse(preds: list[float], truth: list[float]) -> float:
    return math.sqrt(mean((p - t) ** 2 for p, t in zip(preds, truth)))


rng = random.Random(21)
X_tr = [[i / 3.0] for i in range(30)]
y_tr = [0.6 * x[0] + math.sin(x[0]) + rng.gauss(0.0, 0.55) for x in X_tr]
X_te = [[(i + 0.5) / 3.0] for i in range(29)]
y_te = [0.6 * x[0] + math.sin(x[0]) for x in X_te]

print(f"true f(9.5)={0.6 * 9.5 + math.sin(9.5):.3f}  true f(20.0)={0.6 * 20.0 + math.sin(20.0):.3f}")
for d in (1, 3, 6):
    tree = fit_reg_tree(X_tr, y_tr, max_depth=d, min_leaf=1)
    tr_err = rmse([predict_tree(tree, x) for x in X_tr], y_tr)
    te_err = rmse([predict_tree(tree, x) for x in X_te], y_te)
    p_in = predict_tree(tree, [9.5])
    p_extrap = predict_tree(tree, [20.0])
    print(f"depth={d}  tr_RMSE={tr_err:.4f}  te_RMSE={te_err:.4f}  pred(9.5)={p_in:.3f}  pred(20.0)={p_extrap:.3f}")
```

输出：

```text
true f(9.5)=5.625  true f(20.0)=12.913
depth=1  tr_RMSE=0.7482  te_RMSE=0.6738  pred(9.5)=5.403  pred(20.0)=5.403
depth=3  tr_RMSE=0.3257  te_RMSE=0.2792  pred(9.5)=6.177  pred(20.0)=6.177
depth=6  tr_RMSE=0.0716  te_RMSE=0.3423  pred(9.5)=6.263  pred(20.0)=6.399
```

`depth=1` 明显欠拟合；`depth=3` 达到最低测试误差 `0.2792`；`depth=6` 把训练误差压至 `0.0716`，但测试误差反弹回 `0.3423`。更关键的是区间外 `x=20.0` 的真实值为 `12.913`，三棵树无论深浅都停留在 `5.4–6.4` 附近，因为决策树只能输出右边界叶子的局部均值，无法延展上升斜率。

## Bagging 与随机森林：削减方差

单棵深决策树偏差低，但方差极高：删改几条训练样本就可能改变根节点的切分特征，进而让整棵树的结构剧烈抖动。集成学习通过组合多棵树改善泛化误差，按“并行降方差”还是“串行降偏差”分成两条主线：

```mermaid
flowchart LR
    D["原始训练集 D"] --> B1["Bagging / 随机森林: 并行自助采样 + 特征抽样"]
    B1 --> B2["多棵深树独立训练 (低偏差、高方差)"]
    B2 --> B3["等权平均或投票: 削减方差"]

    D --> S1["Boosting / GBDT: 串行加法模型"]
    S1 --> S2["每轮浅树拟合当前损失的负梯度 / 二阶近似"]
    S2 --> S3["按学习率 eta 累加修正: 逐步削减偏差"]
```

### Bagging 与袋外估计（OOB）

**Bagging（Bootstrap Aggregating）** 从大小为 $n$ 的训练集中独立执行 $B$ 次**有放回自助采样（bootstrap）**，在每份大小同为 $n$ 的样本集上训练一棵较深的树，最后将所有树的预测取平均（回归）或投票（分类）。

每条训练样本在单次自助采样中从未被抽中的概率是 $\bigl(1 - \frac{1}{n}\bigr)^n \to e^{-1} \approx 36.8\%$。因此每棵树天然只见到约 $63.2\%$ 的独立样本，剩余约 $36.8\%$ 构成该树的**袋外样本（Out-Of-Bag, OOB）**。汇总每条样本在所有“未见过它的树”上的预测，即可免费得到接近交叉验证的泛化误差估计（OOB Score）。

### 随机森林如何打散树间相关性

设 $B$ 棵树的预测方差均为 $\sigma^2$，任意两棵不同树之间的成对相关系数为 $\rho \ge 0$，则等权平均后的集成方差为：

$$
\operatorname{Var}\!\left(\frac{1}{B}\sum_{b=1}^{B} f_b(\mathbf{x})\right) = \rho \sigma^2 + \frac{1 - \rho}{B}\sigma^2
$$

当树的数量 $B$ 增大时，第二项趋近于 $0$，但第一项 $\rho \sigma^2$ 构成无法靠单纯增加树数突破的方差下界。普通 Bagging 面临一个瓶颈：若数据中存在一两个极强的预测特征，几乎每棵树都会在顶层选用同一特征切分，导致各棵树结构雷同、相关性 $\rho$ 偏高。

**随机森林（Random Forest）** 在每次节点分裂时，额外引入**特征子集随机抽样**——只从全部 $d$ 个特征中随机抽取 $m$ 个候选特征来寻找最佳切分（经验默认：分类取 $m = \lfloor\sqrt{d}\rfloor$，回归取 $m = \lfloor d/3\rfloor$）。这一操作主动把强特征在某些分裂中暂时屏蔽，迫使弱特征与交互模式浮现，从而显著压低树间相关性 $\rho$。如果进一步连切分阈值也随机生成（而非精确遍历寻找最优阈值），就得到 **极端随机树（Extra-Trees）**，训练更快、方差更低，但单棵树偏差略高。

## Boosting 与 GBDT：函数空间的梯度下降

与随机森林并行平均深树不同，**Boosting** 串行训练一组浅树（弱学习器），每一棵新树专门弥补前面整个集成尚未解释好的误差，核心目标是**逐步降低偏差**。

### 从 AdaBoost 到函数空间梯度下降

早期代表 **AdaBoost** 在每一轮提高被上一轮分错样本的权重，并按加权错误率给基分类器赋予投票权重。从优化视角看，AdaBoost 等价于用前向分步加法模型最小化指数损失 $\sum_i \exp(-y_i F(\mathbf{x}_i))$，缺点是误标样本或极端离群点会触发指数级权重膨胀。

Jerome Friedman（2001）提出的**梯度提升机（Gradient Boosting Machine / GBDT）** 将这一思想推广到任意可微损失函数 $l(y, \hat{y})$。模型写成前向加法形式：

$$
F_t(\mathbf{x}) = F_{t-1}(\mathbf{x}) + \eta \, f_t(\mathbf{x}), \qquad \eta \in (0, 1]
$$

传统梯度下降在参数空间沿负梯度更新权重 $\mathbf{\theta}$（见 [梯度与优化](../01-math-and-data/gradients.md)）；GBDT 则把全体训练样本的预测值向量 $\mathbf{F} = \bigl(F(\mathbf{x}_1), \dots, F(\mathbf{x}_n)\bigr)^\top$ 直接看作待优化对象，在**函数空间**执行最速下降：

1. **初始化常数预测**：$F_0(\mathbf{x}) = \arg\min_c \sum_{i=1}^n l(y_i, c)$；
2. **计算第 $t$ 轮伪残差（负梯度）**：对每个样本 $i = 1, \dots, n$ 求当前预测处的负梯度 $r_{i, t} = -\left.\frac{\partial l(y_i, \hat{y}_i)}{\partial \hat{y}_i}\right|_{\hat{y}_i = F_{t-1}(\mathbf{x}_i)}$；
3. **用一棵浅回归树拟合伪残差**：在 $\{(\mathbf{x}_i, r_{i,t})\}_{i=1}^n$ 上拟合回归树，得到 $J$ 个互不相交的叶区域 $R_{j,t}$；
4. **求解各叶节点最优步长并收缩累加**：对每个叶区域 $j$ 单独求 $\gamma_{j,t} = \arg\min_\gamma \sum_{\mathbf{x}_i \in R_{j,t}} l\bigl(y_i, F_{t-1}(\mathbf{x}_i) + \gamma\bigr)$，更新 $F_t(\mathbf{x}) = F_{t-1}(\mathbf{x}) + \eta \sum_{j=1}^J \gamma_{j,t} \mathbb{I}(\mathbf{x} \in R_{j,t})$。

不同任务只需替换损失函数即可复用同一套提升框架：

| 任务与损失函数 | 单样本损失 $l(y, \hat{y})$ | 初始常数 $F_0$ | 负梯度（伪残差） $r_i$ | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **回归：平方损失（L2）** | $\frac{1}{2}(y - \hat{y})^2$ | 样本均值 $\bar{y}$ | $y_i - \hat{y}_i$（即普通残差） | 无严重离群点的常规回归 |
| **回归：绝对损失（L1）** | $\lvert y - \hat{y} \rvert$ | 样本中位数 | $\operatorname{sign}(y_i - \hat{y}_i)$ | 存在重尾异常值，叶输出取中位数 |
| **回归：Huber 损失** | 小残差平方、大残差线性 | 近似均值/中位数 | 截断残差 $\operatorname{clip}(y_i - \hat{y}_i, -\delta, \delta)$ | 兼顾梯度平滑性与抗异常值能力 |
| **二分类：对数损失** | $-y\ln p - (1-y)\ln(1-p)$，其中 $p=\sigma(\hat{y})$ | 先验对数几率 $\ln\frac{\bar{y}}{1-\bar{y}}$ | $y_i - p_i$ | 输出对数几率，经 Sigmoid 得概率 |

### 隐式正则化与过拟合防范

随机森林增加树的数量几乎不会导致过拟合（方差单调下降后趋于平稳），但 GBDT 不断拟合残差，树数过多终将把训练噪声也装进模型。传统 GBDT 依赖四层防线控制泛化：

- **浅树限制交互阶数**：单棵树深度 $D$ 限制了最高特征交互阶数（深度 1 仅拟合可加无交互效应，深度 3～8 是表格数据最常用区间）；
- **学习率收缩（Shrinkage）**：较小的 $\eta$（如 `0.01–0.1`）放慢单棵树的贡献，迫使多棵树共同修正误差，经验上配合更多轮次几乎总能换来更低的验证损失；
- **随机梯度提升（Stochastic Gradient Boosting）**：每轮随机抽取部分样本行（`subsample` 常用 `0.7–0.9`）与特征列（`colsample_bytree`），引入类似 Bagging 的方差削减；
- **早停（Early Stopping）**：实时监控验证集损失，连续若干轮未改善时立刻停止训练并回退至最佳迭代轮次。

## 现代 GBDT 三大引擎：XGBoost、LightGBM 与 CatBoost

传统 GBDT 仅利用一阶梯度，且正则化全靠启发式剪枝与步长缩放。过去十年间，XGBoost、LightGBM 与 CatBoost 在目标函数、分裂搜索与类别特征处理上做出了系统性演进，成为结构化表格数据的主力框架。

### XGBoost：二阶泰勒近似、显式正则化与稀疏感知

XGBoost（Chen & Guestrin, 2016）将树复杂度惩罚直接写入每一步的优化目标。在第 $t$ 轮寻找新树 $f_t$ 时，正则化目标函数为：

$$
\operatorname{Obj}^{(t)} = \sum_{i=1}^{n} l\bigl(y_i, \hat{y}_i^{(t-1)} + f_t(\mathbf{x}_i)\bigr) + \Omega(f_t)
$$

其中树复杂度惩罚项 $\Omega(f_t)$ 同时约束叶节点数量 $T$（类似 $L_0$ 剪枝代价）和叶节点权重 $w_j$ 的范数（L2 对应 `reg_lambda`，另可选 L1 项 $\alpha\sum |w_j|$ 对应 `reg_alpha`）：

$$
\Omega(f_t) = \gamma T + \frac{1}{2}\lambda \sum_{j=1}^{T} w_j^2
$$

在当前预测 $\hat{y}_i^{(t-1)}$ 处对损失函数做**二阶泰勒展开**，记一阶梯度 $g_i = \partial_{\hat{y}} l(y_i, \hat{y}_i^{(t-1)})$、二阶导数（海森）$h_i = \partial^2_{\hat{y}} l(y_i, \hat{y}_i^{(t-1)})$，去掉与 $f_t$ 无关的常数项 $l(y_i, \hat{y}_i^{(t-1)})$，近似目标变为：

$$
\operatorname{Obj}^{(t)} \approx \sum_{i=1}^{n} \left[ g_i f_t(\mathbf{x}_i) + \frac{1}{2} h_i f_t(\mathbf{x}_i)^2 \right] + \gamma T + \frac{1}{2}\lambda \sum_{j=1}^{T} w_j^2
$$

设树结构 $q(\mathbf{x})$ 将样本映射到叶节点 $j \in \{1, \dots, T\}$，定义落入第 $j$ 个叶节点的样本索引集合 $I_j = \{i \mid q(\mathbf{x}_i) = j\}$，并汇总该叶子的梯度和 $G_j = \sum_{i \in I_j} g_i$ 与海森和 $H_j = \sum_{i \in I_j} h_i$。将求和按叶节点重组：

$$
\operatorname{Obj}^{(t)} \approx \sum_{j=1}^{T} \left[ G_j w_j + \frac{1}{2}(H_j + \lambda) w_j^2 \right] + \gamma T
$$

给定固定树结构 $q$，各叶节点权重 $w_j$ 彼此独立且均为开口向上的二次函数（假设损失凸，$h_i > 0$）。对 $w_j$ 求导令零，立即可得**闭式最优叶权重**与该树结构的**最优目标分数**：

$$
w_j^* = -\frac{G_j}{H_j + \lambda}, \qquad
\operatorname{Obj}^{(t)}(q) = -\frac{1}{2}\sum_{j=1}^{T} \frac{G_j^2}{H_j + \lambda} + \gamma T
$$

这个结构分数直接给出任意候选分裂的精确**分裂增益（Gain）**：父节点拆分为左右子节点后，目标函数值的净下降量为：

$$
\operatorname{Gain} = \frac{1}{2}\left[\frac{G_L^2}{H_L + \lambda} + \frac{G_R^2}{H_R + \lambda} - \frac{(G_L + G_R)^2}{H_L + H_R + \lambda}\right] - \gamma
$$

增益公式把二阶曲率与正则化完整统一起来：

- **$\lambda$（`reg_lambda`）**：在分母上压低极端叶权重，样本少或曲率小（$H_j$ 小）的叶子被压缩得更强烈；
- **$\gamma$（`gamma` / `min_split_loss`）**：只有分裂带来的分数收益超过 $\gamma$ 时才允许切分，把后剪枝内嵌进了建树目标；
- **`min_child_weight`**：要求每个子节点满足 $H_j \ge \text{min\_child\_weight}$。在平方损失下 $h_i = 1$，它等同于最小样本数；在二元对数损失下 $h_i = p_i(1-p_i)$，预测极其自信（$p_i \approx 0$ 或 $1$）的样本贡献的曲率极小，因此需要更多此类样本才允许分裂；
- **稀疏感知分裂（Sparsity-Aware）**：遇到缺失值或稀疏零值时，算法仅遍历非缺失值寻找候选切分点，随后分别试算把所有缺失值整体划入左子树或右子树的增益，自动学习每个节点的**默认缺失分支方向**。

### LightGBM：直方图、逐叶生长、GOSS 与 EFB

当样本数达百万级、特征数达上千维时，逐样本预排序（exact greedy）的内存占用和扫描开销会成为瓶颈。LightGBM（Ke et al., 2017）围绕加速与降存做出四项核心设计：

1. **基于直方图的分裂查找（Histogram-based）**：先把连续特征按分位数离散成 $k$ 个整数桶（默认 `max_bin=255`），建树时只需累加各桶的 $G_b, H_b$ 再扫描 $k$ 个桶边界，复杂度从 `O(#data * #features)` 降至 `O(#bins * #features)`。由于父节点直方图等于左右子节点直方图之和，只需构建样本数较少的那个子节点，另一侧直接**父减子做差**，计算量再减半。直方图天然带有轻微离散化正则效果（现代 XGBoost 2.0+ 也已将 `tree_method="hist"` 设为默认）。
2. **逐叶生长（Leaf-wise / Best-first）**：传统按层生长（level-wise）把同一层所有节点同时分裂，即便某些叶子增益微乎其微；LightGBM 每次在当前全部叶节点中挑选**分裂增益最大的单个叶子**切分。同等叶节点数量下它能达到更低训练损失，但在小数据集上更容易长出偏科深枝而过拟合，因此调参核心转向限制 `num_leaves`（通常设为小于 $2^{\text{max\_depth}}$）与 `min_child_samples`。
3. **基于梯度的单边采样（GOSS）**：一阶梯度 $|g_i|$ 大的样本拟合误差仍大，对分裂增益起决定作用；$|g_i|$ 小的样本已经拟合得较好。GOSS 完整保留梯度最大的前 $a\%$ 样本，对剩余小梯度样本随机采样 $b\%$ 并给其梯度和海森乘以权重 $\frac{1-a}{b}$，在大幅削减样本扫描量的同时保持梯度分布近似无偏。
4. **互斥特征捆绑（EFB）**：高维稀疏特征（如独热编码或词袋特征）几乎从不在同一行同时非零。EFB 将冲突率极低的互斥特征通过图着色近似捆绑到同一个特征桶区间内，压缩有效特征维度。对于原生类别特征，LightGBM 在每个节点按 $\frac{\sum g_i}{\sum h_i + \lambda}$ 对各类别排序，再做一次线性扫描即可求得最优子集二分（复杂度 `O(k log k)`），避免了高基数独热编码产生的极度不平衡切分。

### CatBoost：有序目标统计、有序提升与对称树

在包含大量高基数类别特征（如商户 ID、城市、商品类目）的业务表里，常见做法是用“目标编码（用该类别的标签均值替换类别名）”，但直接拿全体训练标签计算目标编码会引发严重的**目标泄露（target leakage）**——模型在训练集上偷看到了样本自己的标签，线上泛化急剧退化。更隐蔽的是，常规 GBDT 在每一轮都用同一批样本训练树并估算下一步残差，导致训练集残差分布系统性偏离测试集，即**预测偏移（prediction shift）**。

CatBoost（Prokhorenkova et al., 2018）针对这两大问题给出三项原生解法。

首先是**有序目标统计（Ordered Target Statistics）**：为训练集引入随机排列 $\sigma$，计算排在第 $i$ 位的样本所属类别的目标编码时，仅聚合排列中位于它**之前**的同类样本标签，并加入全局先验 $P$ 与平滑权重 $a$：

$$
\hat{x}_i^k = \frac{\sum_{j:\,\sigma(j)<\sigma(i)} \mathbb{I}(x_j^k = x_i^k)\, y_j + a P}{\sum_{j:\,\sigma(j)<\sigma(i)} \mathbb{I}(x_j^k = x_i^k) + a}
$$

这彻底杜绝了用自身标签编码自身，并支持在建树过程中自动贪心组合多个类别特征形成高阶交叉特征。其次是**有序提升（Ordered Boosting）**，在训练多轮树时维护基于不同前缀样本的子模型来估计当前样本的残差，显著减轻中小数据集上的预测偏移。第三是**对称树 / 遗忘树（Oblivious / Symmetric Trees）**，同一深度的所有内部节点强制共享完全相同的分裂特征与阈值：一棵深度为 $D$ 的对称树本质上是由 $D$ 个布尔条件索引的 $2^D$ 格查找表，结构约束强、开箱默认参数不易过拟合，且推理时可将整层条件压成位掩码查表，吞吐极高。

### 四类主流树集成算法对比

| 对比维度 | 随机森林（Random Forest） | XGBoost | LightGBM | CatBoost |
| :--- | :--- | :--- | :--- | :--- |
| **集成范式** | Bagging 并行平均（降方差） | Boosting 串行二阶近似（降偏差） | Boosting 串行二阶近似（降偏差） | Boosting 串行有序提升（降偏差） |
| **树生长策略** | 独立生长深树 | 按层生长（level-wise，也支持 lossguide） | 逐叶生长（leaf-wise） | 对称树（oblivious tree，同层同条件） |
| **分裂查找与加速** | 精确 / 特征子集随机抽样 | 直方图（`hist` 默认）/ 加权分位数近似 | 直方图做差 + GOSS + EFB | 对称树直方图 + 位向量查表推理 |
| **显式目标正则化** | 无（靠深度/叶样本数与平均） | $\gamma T + \frac{1}{2}\lambda\sum w_j^2 + \alpha\sum \lvert w_j \rvert$ | 同二阶框架 + `num_leaves` / 路径平滑 | 对称结构强正则 + L2 叶权重正则 |
| **类别特征处理** | 需编码（独热 / 目标编码） | 实验/原生支持（`enable_categorical=True`） | 原生按梯度比排序最优子集二分 | 有序目标统计 + 自动特征组合（最强） |
| **缺失值处理** | 较新版本支持，常需插补 | 稀疏感知，自动学默认分支方向 | 稀疏感知，自动学默认分支方向 | 支持按最小/最大极值归类分支 |
| **典型适用与注意** | 稳健基线、抗噪好、难过拟合 | 生态成熟、通用均衡、社区资料最全 | 百万级大表训练最快；小表须严控 `num_leaves` | 高基数类别表开箱表现突出；高深度内存上升快 |

## 纯标准库实现：单棵树、随机森林与迷你 XGBoost 对比

下面用 Python 3.14 标准库在同一份含非线性交互项（$x_1 x_2 + 0.35 x_1 - 0.25$）且混入纯噪声特征 $x_3$ 的二分类数据集上，完整实现并对比三种模型：单棵基尼分类树、随机森林（自助采样 + 随机特征子集）以及严格采用二阶梯度 $g_i = p_i - y_i$、海森 $h_i = p_i(1-p_i)$、正则叶权重 $w_j^*$ 与分裂增益公式的迷你 XGBoost：

```python
import math
import random
from statistics import mean


def sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z)) if z >= 0.0 else math.exp(z) / (1.0 + math.exp(z))


def predict_tree(node: dict, x: list[float]) -> float:
    while "leaf" not in node:
        node = node["left"] if x[node["feature"]] <= node["threshold"] else node["right"]
    return node["leaf"]


def gini(labels: list[int]) -> float:
    p1 = sum(labels) / len(labels)
    return 1.0 - p1 * p1 - (1.0 - p1) ** 2


def fit_clf_tree(
    X: list[list[float]], y: list[int], max_depth: int,
    min_leaf: int = 2, max_features: int | None = None,
    rng_f: random.Random | None = None, depth: int = 0,
) -> dict:
    p1 = sum(y) / len(y)
    if depth >= max_depth or len(y) < 2 * min_leaf or p1 in (0.0, 1.0):
        return {"leaf": p1}
    n_obs, n_feat = len(X), len(X[0])
    feats = rng_f.sample(range(n_feat), max_features) if (max_features and rng_f) else range(n_feat)
    best_imp, best_split = gini(y), None
    for f in feats:
        vals = sorted({row[f] for row in X})
        for i in range(len(vals) - 1):
            thr = 0.5 * (vals[i] + vals[i + 1])
            l_i = [k for k in range(n_obs) if X[k][f] <= thr]
            r_i = [k for k in range(n_obs) if X[k][f] > thr]
            if len(l_i) < min_leaf or len(r_i) < min_leaf:
                continue
            imp = (len(l_i) * gini([y[k] for k in l_i]) + len(r_i) * gini([y[k] for k in r_i])) / n_obs
            if imp < best_imp:
                best_imp, best_split = imp, (f, thr, l_i, r_i)
    if best_split is None:
        return {"leaf": p1}
    f, thr, l_i, r_i = best_split
    return {
        "feature": f, "threshold": thr,
        "left": fit_clf_tree([X[k] for k in l_i], [y[k] for k in l_i], max_depth, min_leaf, max_features, rng_f, depth + 1),
        "right": fit_clf_tree([X[k] for k in r_i], [y[k] for k in r_i], max_depth, min_leaf, max_features, rng_f, depth + 1),
    }


def fit_xgb_tree(
    X: list[list[float]], g: list[float], h: list[float],
    max_depth: int, reg_lambda: float, gamma: float,
    min_child_weight: float = 1.0, depth: int = 0,
) -> dict:
    G, H = sum(g), sum(h)
    leaf_w = -G / (H + reg_lambda)
    if depth >= max_depth or len(X) < 4:
        return {"leaf": leaf_w}
    parent_score = (G * G) / (H + reg_lambda)
    best_gain, best_split = 0.0, None
    n_obs, n_feat = len(X), len(X[0])
    for f in range(n_feat):
        order = sorted(range(n_obs), key=lambda k: X[k][f])
        GL = HL = 0.0
        for pos in range(n_obs - 1):
            idx, nxt = order[pos], order[pos + 1]
            GL += g[idx]
            HL += h[idx]
            if X[idx][f] == X[nxt][f]:
                continue
            GR, HR = G - GL, H - HL
            if HL < min_child_weight or HR < min_child_weight:
                continue
            gain = 0.5 * ((GL * GL) / (HL + reg_lambda) + (GR * GR) / (HR + reg_lambda) - parent_score) - gamma
            if gain > best_gain:
                best_gain, best_split = gain, (f, 0.5 * (X[idx][f] + X[nxt][f]))
    if best_split is None:
        return {"leaf": leaf_w}
    f, thr = best_split
    l_i = [k for k in range(n_obs) if X[k][f] <= thr]
    r_i = [k for k in range(n_obs) if X[k][f] > thr]
    return {
        "feature": f, "threshold": thr,
        "left": fit_xgb_tree([X[k] for k in l_i], [g[k] for k in l_i], [h[k] for k in l_i], max_depth, reg_lambda, gamma, min_child_weight, depth + 1),
        "right": fit_xgb_tree([X[k] for k in r_i], [g[k] for k in r_i], [h[k] for k in r_i], max_depth, reg_lambda, gamma, min_child_weight, depth + 1),
    }


def make_xor_data(seed: int, n_obs: int) -> tuple[list[list[float]], list[int]]:
    r = random.Random(seed)
    Xs, ys = [], []
    for _ in range(n_obs):
        x1, x2, x3 = r.uniform(-2.0, 2.0), r.uniform(-2.0, 2.0), r.gauss(0.0, 1.0)
        Xs.append([x1, x2, x3])
        ys.append(1 if (x1 * x2 + 0.35 * x1 - 0.25 + r.gauss(0.0, 0.45)) > 0.0 else 0)
    return Xs, ys


def log_loss(logits: list[float], labels: list[int]) -> float:
    return mean(max(z, 0.0) - y * z + math.log1p(math.exp(-abs(z))) for z, y in zip(logits, labels))


def accuracy(probs: list[float], labels: list[int]) -> float:
    return mean((1 if p >= 0.5 else 0) == y for p, y in zip(probs, labels))


X_train, y_train = make_xor_data(42, 160)
X_test, y_test = make_xor_data(99, 200)

st = fit_clf_tree(X_train, y_train, max_depth=6, min_leaf=2)
print(
    f"Single Tree (d=6)  tr_acc={accuracy([predict_tree(st, x) for x in X_train], y_train):.4f}  "
    f"te_acc={accuracy([predict_tree(st, x) for x in X_test], y_test):.4f}"
)

rf_rng = random.Random(7)
rf_trees = [
    fit_clf_tree(
        [X_train[i] for i in boot], [y_train[i] for i in boot],
        max_depth=6, min_leaf=2, max_features=2, rng_f=rf_rng,
    )
    for boot in ([rf_rng.randrange(len(X_train)) for _ in range(len(X_train))] for _ in range(25))
]
rf_tr = [mean(predict_tree(t, x) for t in rf_trees) for x in X_train]
rf_te = [mean(predict_tree(t, x) for t in rf_trees) for x in X_test]
print(f"Random Forest (25) tr_acc={accuracy(rf_tr, y_train):.4f}  te_acc={accuracy(rf_te, y_test):.4f}")

p0 = sum(y_train) / len(y_train)
base_logit = math.log(p0 / (1.0 - p0))
tr_logits, te_logits, eta = [base_logit] * len(X_train), [base_logit] * len(X_test), 0.25
for step in range(1, 26):
    probs = [sigmoid(z) for z in tr_logits]
    g = [p - yt for p, yt in zip(probs, y_train)]
    h = [p * (1.0 - p) for p in probs]
    t = fit_xgb_tree(X_train, g, h, max_depth=3, reg_lambda=2.0, gamma=0.1, min_child_weight=1.0)
    tr_logits = [z + eta * predict_tree(t, x) for z, x in zip(tr_logits, X_train)]
    te_logits = [z + eta * predict_tree(t, x) for z, x in zip(te_logits, X_test)]
    if step in (1, 5, 15, 25):
        print(
            f"Mini-XGB round={step:<2d}  "
            f"tr_loss={log_loss(tr_logits, y_train):.4f}  te_loss={log_loss(te_logits, y_test):.4f}  "
            f"tr_acc={accuracy([sigmoid(z) for z in tr_logits], y_train):.4f}  "
            f"te_acc={accuracy([sigmoid(z) for z in te_logits], y_test):.4f}"
        )
```

输出：

```text
Single Tree (d=6)  tr_acc=0.9625  te_acc=0.8200
Random Forest (25) tr_acc=0.9625  te_acc=0.8500
Mini-XGB round=1   tr_loss=0.5835  te_loss=0.5856  tr_acc=0.8375  te_acc=0.7950
Mini-XGB round=5   tr_loss=0.3689  te_loss=0.4206  tr_acc=0.9313  te_acc=0.8550
Mini-XGB round=15  tr_loss=0.2212  te_loss=0.3586  tr_acc=0.9375  te_acc=0.8500
Mini-XGB round=25  tr_loss=0.1566  te_loss=0.3448  tr_acc=0.9625  te_acc=0.8600
```

单棵深树把训练准确率推至 `0.9625`，但受噪声特征 `x3` 与高方差影响，测试准确率只有 `0.8200`；随机森林保持相同训练拟合度，借由自助采样和特征子集平均将测试准确率拉升至 `0.8500`；迷你 XGBoost 仅用深度为 `3` 的浅树逐轮修正二阶近似残差，测试对数损失从 `0.5856` 稳步收敛至 `0.3448`，测试准确率进一步提升到 `0.8600`。

## 工程实践：调参顺序、特征归因与现代 API

在生产环境中使用 `xgboost>=2.0`、`lightgbm>=4.0` 或 `catboost>=1.2` 时，三个库的参数名略有差别但物理含义一一对应（以下示例需安装对应库）：

```python
import lightgbm as lgb
import xgboost as xgb
from catboost import CatBoostClassifier

xgb_clf = xgb.XGBClassifier(
    n_estimators=2000,
    learning_rate=0.05,
    max_depth=6,
    min_child_weight=5.0,
    subsample=0.8,
    colsample_bytree=0.8,
    reg_lambda=2.0,
    reg_alpha=0.1,
    tree_method="hist",
    early_stopping_rounds=50,
    eval_metric="logloss",
    random_state=42,
)
# xgb_clf.fit(X_train, y_train, eval_set=[(X_val, y_val)], verbose=False)

lgb_clf = lgb.LGBMClassifier(
    n_estimators=2000,
    learning_rate=0.05,
    num_leaves=31,
    min_child_samples=20,
    subsample=0.8,
    subsample_freq=1,
    colsample_bytree=0.8,
    reg_lambda=2.0,
    random_state=42,
)
# lgb_clf.fit(
#     X_train, y_train,
#     eval_set=[(X_val, y_val)],
#     callbacks=[lgb.early_stopping(50, verbose=False)],
# )

cat_clf = CatBoostClassifier(
    iterations=2000,
    learning_rate=0.05,
    depth=6,
    l2_leaf_reg=3.0,
    early_stopping_rounds=50,
    random_seed=42,
    verbose=False,
)
# cat_clf.fit(X_train, y_train, cat_features=cat_cols, eval_set=(X_val, y_val))
```

### 结构化调参顺序

面对十余个超参数，盲目网格搜索开销大且低效，建议按影响主次分阶段搜索（可配合 Optuna 等贝叶斯优化工具在交叉验证上执行）：

1. **锁定目标与学习率基线**：先选定符合业务指标的损失函数与早停评估指标，固定中等学习率（`0.05` 或 `0.1`）配合较大树上限与早停（`early_stopping_rounds=50`），找到基准轮次；
2. **调树结构容量**：优先调整 `max_depth` / `num_leaves` 与 `min_child_weight` / `min_child_samples`，这是对偏差-方差权衡影响最直接的旋钮；
3. **调随机采样**：调节行采样 `subsample` 与列采样 `colsample_bytree`（`0.6–0.9`），压低树间共线性与方差；
4. **调显式正则化**：按需增大 `reg_lambda`、`reg_alpha` 与 `gamma`，抑制高噪或小样本过拟合；
5. **降学习率精修**：将学习率降至 `0.01–0.03` 并相应放大 `n_estimators` 上限，依赖早停收敛到更平滑的最终集成。

### 特征重要性陷阱与 TreeSHAP

树模型自带的内置特征重要性（如 `split` 分裂次数或 `gain` 训练不纯度总增益）有两个广为人知的偏差：

- **偏袒高基数连续特征**：取值越多，可选切分点越多，哪怕是纯随机噪声列也容易被选中多次分裂，推高分裂次数排名；
- **共线特征稀释与不可比**：两个高度相关的强特征会分摊增益，且训练集上的增益无法判断特征是否真的帮助**验证集泛化**，也不能区分该特征对预测起正向还是负向推动作用。

工程上做特征筛选与模型归因，推荐组合使用两类工具：一是在留出验证集上计算**置换重要性（Permutation Importance）**，直接衡量打乱单个特征列后验证指标的真实退化幅度；二是使用 **TreeSHAP**（Lundberg et al., 2020），利用树结构在多项式时间 `O(T L D^2)` 内精确计算每个特征对单条样本预测的 Shapley 边际贡献，既能汇总全局特征影响，又能给出单条预测的正负方向归因。

> 梯度提升树虽然在静态表格数据上极具竞争力，但对于含强时间趋势的序列预测（如持续上涨的销量或负载），由于叶节点无法外推，必须先对目标做差分、去趋势或与线性/基线趋势项组合后再用树模型拟合残差（见 [时间序列预测](forecast.md)）。

## 习题

??? question "习题 1：随机森林与 GBDT 的偏差-方差分工与树模型外推边界"

    1. 为什么随机森林通常把单棵树种得较深（甚至不剪枝），而 GBDT 几乎总是使用深度仅 3～8 的浅树？增加树的数量 $T$ 时，两者的测试误差走势有何典型差异？
    2. 某团队想用 LightGBM 预测未来一年的月度活跃用户数，历史三年数据呈稳定的线性增长趋势（从 10 万一路涨到 50 万），训练特征包含月份序号和季节指标。直接训练 LightGBM 回归器上线后，预测未来 12 个月的数据全部卡在 49 万左右不再上升。解释原因并给出两种工程修正方案。

    ??? note "参考解答"

        1. 随机森林的目标是**降方差**：多棵树取平均不会降低单棵树的偏差，因此必须让基学习器本身具备低偏差（种深树），再靠自助采样与特征随机抽样把高方差平均掉。由于各棵树独立同分布，增大 $T$ 只会不断压低方差项 $\frac{1-\rho}{T}\sigma^2$ 并趋于平稳，基本不会因 $T$ 过大而过拟合。相反，GBDT 通过串行拟合残差来**降偏差**，如果每棵基树都很深，只需几轮就能把训练噪声全部吸收，导致验证误差急剧恶化；使用浅树既限制了单轮步长与最高交互阶数，又配合小学习率与早停防止随 $T$ 增大而过拟合。
        2. 原因在于决策树的叶节点输出落入该区域的训练样本均值，对超出训练最大月份的新输入只能落入最右侧叶节点，输出永远无法超越历史观测最大值（无外推能力）。修正方案包括：
            - **目标去趋势 / 差分建模**：先用线性回归或指数平滑拟合长期增长趋势，再用 LightGBM 预测残差或环比增长率（$\Delta y_t$ 或 $\ln(y_t / y_{t-1})$），推理时叠回趋势；
            - **使用线性树（Linear Trees）**：在 LightGBM 中启用 `linear_tree=True`，让每个叶节点拟合局部线性模型而非静态常数（需配合较强的叶节点正则化防止边界发散）。

??? question "习题 2：XGBoost 二阶分裂增益与最优叶权重手算"

    在某轮二分类 XGBoost 迭代中，当前节点包含 4 条样本，前序集成给出的概率预测为 $p = [0.6, 0.4, 0.7, 0.3]$，真实标签为 $y = [1, 1, 0, 0]$。现考虑一个候选分裂，将前两条样本划入左子节点 $L = \{0, 1\}$，后两条样本划入右子节点 $R = \{2, 3\}$。设二元对数损失正则化参数 $\lambda = 1.0, \gamma = 0.05$。

    1. 分别计算每条样本的一阶梯度 $g_i = p_i - y_i$ 与二阶海森 $h_i = p_i(1 - p_i)$，汇总父节点及左右子节点的 $G, H$。
    2. 计算左右子节点的最优叶权重 $w_L^*, w_R^*$ 以及本次分裂的增益 $\operatorname{Gain}$，判断是否应执行这次分裂。

    ??? note "参考解答"

        1. 逐样本计算梯度与海森：
            - 样本 0（$p=0.6, y=1$）：$g_0 = -0.4$，$h_0 = 0.6 \times 0.4 = 0.24$；
            - 样本 1（$p=0.4, y=1$）：$g_1 = -0.6$，$h_1 = 0.4 \times 0.6 = 0.24$；
            - 样本 2（$p=0.7, y=0$）：$g_2 = +0.7$，$h_2 = 0.7 \times 0.3 = 0.21$；
            - 样本 3（$p=0.3, y=0$）：$g_3 = +0.3$，$h_3 = 0.3 \times 0.7 = 0.21$。

            汇总得：
            - 左子节点：$G_L = -1.00$，$H_L = 0.48$；
            - 右子节点：$G_R = +1.00$，$H_R = 0.42$；
            - 父节点：$G = 0.00$，$H = 0.90$。
        2. 代入 $\lambda = 1.0, \gamma = 0.05$：
            - 左叶最优权重：$w_L^* = -\frac{-1.00}{0.48 + 1.0} = \frac{1.00}{1.48} \approx +0.6757$（把正例对数几率向上推）；
            - 右叶最优权重：$w_R^* = -\frac{1.00}{0.42 + 1.0} = -\frac{1.00}{1.42} \approx -0.7042$（把负例对数几率向下压）；
            - 分裂增益：$\operatorname{Gain} = \frac{1}{2}\left(\frac{(-1.00)^2}{1.48} + \frac{1.00^2}{1.42} - \frac{0^2}{1.90}\right) - 0.05 \approx \frac{1}{2}(0.6757 + 0.7042) - 0.05 = 0.6400$。

            因为 $\operatorname{Gain} = 0.6400 > 0$，应执行该分裂。

??? question "习题 3：量化 $\lambda$ 与 $\gamma$ 对 XGBoost 叶节点规模与泛化损失的影响"

    复用正文的二维异或交互数据集（训练集 `seed=42, n=160`、测试集 `seed=99, n=200`），用纯 Python 3.14 标准库编写独立的迷你 XGBoost 实验脚本（`30` 轮，`max_depth=4`，`eta=0.25`，`min_child_weight=0.5`），分别在四组正则化配置 `(lam=0.0, gam=0.0)`、`(lam=1.0, gam=0.0)`、`(lam=2.0, gam=0.2)`、`(lam=10.0, gam=1.0)` 下训练，输出平均每棵树的叶节点数、训练对数损失、测试对数损失与测试准确率，并分析正则化强度变化带来的现象。

    ??? note "参考解答"

        ```python
        import math
        import random
        from statistics import mean


        def sigmoid(z: float) -> float:
            return 1.0 / (1.0 + math.exp(-z)) if z >= 0.0 else math.exp(z) / (1.0 + math.exp(z))


        def predict_tree(node: dict, x: list[float]) -> float:
            while "leaf" not in node:
                node = node["left"] if x[node["feature"]] <= node["threshold"] else node["right"]
            return node["leaf"]


        def count_leaves(node: dict) -> int:
            return 1 if "leaf" in node else count_leaves(node["left"]) + count_leaves(node["right"])


        def fit_xgb_tree(
            X: list[list[float]], g: list[float], h: list[float],
            max_depth: int, reg_lambda: float, gamma: float,
            min_child_weight: float = 0.5, depth: int = 0,
        ) -> dict:
            G, H = sum(g), sum(h)
            leaf_w = -G / (H + reg_lambda)
            if depth >= max_depth or len(X) < 4:
                return {"leaf": leaf_w}
            parent_score = (G * G) / (H + reg_lambda)
            best_gain, best_split = 0.0, None
            n_obs, n_feat = len(X), len(X[0])
            for f in range(n_feat):
                order = sorted(range(n_obs), key=lambda k: X[k][f])
                GL = HL = 0.0
                for pos in range(n_obs - 1):
                    idx, nxt = order[pos], order[pos + 1]
                    GL += g[idx]
                    HL += h[idx]
                    if X[idx][f] == X[nxt][f]:
                        continue
                    GR, HR = G - GL, H - HL
                    if HL < min_child_weight or HR < min_child_weight:
                        continue
                    gain = 0.5 * ((GL * GL) / (HL + reg_lambda) + (GR * GR) / (HR + reg_lambda) - parent_score) - gamma
                    if gain > best_gain:
                        best_gain, best_split = gain, (f, 0.5 * (X[idx][f] + X[nxt][f]))
            if best_split is None:
                return {"leaf": leaf_w}
            f, thr = best_split
            l_i = [k for k in range(n_obs) if X[k][f] <= thr]
            r_i = [k for k in range(n_obs) if X[k][f] > thr]
            return {
                "feature": f, "threshold": thr,
                "left": fit_xgb_tree([X[k] for k in l_i], [g[k] for k in l_i], [h[k] for k in l_i], max_depth, reg_lambda, gamma, min_child_weight, depth + 1),
                "right": fit_xgb_tree([X[k] for k in r_i], [g[k] for k in r_i], [h[k] for k in r_i], max_depth, reg_lambda, gamma, min_child_weight, depth + 1),
            }


        def make_xor_data(seed: int, n_obs: int) -> tuple[list[list[float]], list[int]]:
            r = random.Random(seed)
            Xs, ys = [], []
            for _ in range(n_obs):
                x1, x2, x3 = r.uniform(-2.0, 2.0), r.uniform(-2.0, 2.0), r.gauss(0.0, 1.0)
                Xs.append([x1, x2, x3])
                ys.append(1 if (x1 * x2 + 0.35 * x1 - 0.25 + r.gauss(0.0, 0.45)) > 0.0 else 0)
            return Xs, ys


        def log_loss(logits: list[float], labels: list[int]) -> float:
            return mean(max(z, 0.0) - y * z + math.log1p(math.exp(-abs(z))) for z, y in zip(logits, labels))


        def accuracy(probs: list[float], labels: list[int]) -> float:
            return mean((1 if p >= 0.5 else 0) == y for p, y in zip(probs, labels))


        X_train, y_train = make_xor_data(42, 160)
        X_test, y_test = make_xor_data(99, 200)
        p0 = sum(y_train) / len(y_train)
        base_logit = math.log(p0 / (1.0 - p0))

        for lam_val, gam_val in [(0.0, 0.0), (1.0, 0.0), (2.0, 0.2), (10.0, 1.0)]:
            tr_z, te_z, total_leaves = [base_logit] * len(X_train), [base_logit] * len(X_test), 0
            for _ in range(30):
                probs = [sigmoid(z) for z in tr_z]
                g = [p - yt for p, yt in zip(probs, y_train)]
                h = [p * (1.0 - p) for p in probs]
                t = fit_xgb_tree(X_train, g, h, max_depth=4, reg_lambda=lam_val, gamma=gam_val, min_child_weight=0.5)
                total_leaves += count_leaves(t)
                tr_z = [z + 0.25 * predict_tree(t, x) for z, x in zip(tr_z, X_train)]
                te_z = [z + 0.25 * predict_tree(t, x) for z, x in zip(te_z, X_test)]
            print(
                f"lam={lam_val:<4.1f} gam={gam_val:<3.1f}  avg_leaves={total_leaves / 30:.2f}  "
                f"tr_loss={log_loss(tr_z, y_train):.4f}  te_loss={log_loss(te_z, y_test):.4f}  "
                f"te_acc={accuracy([sigmoid(z) for z in te_z], y_test):.4f}"
            )
        ```

        输出：

        ```text
        lam=0.0  gam=0.0  avg_leaves=9.13  tr_loss=0.0391  te_loss=0.4702  te_acc=0.8400
        lam=1.0  gam=0.0  avg_leaves=9.90  tr_loss=0.0649  te_loss=0.4141  te_acc=0.8500
        lam=2.0  gam=0.2  avg_leaves=3.83  tr_loss=0.2228  te_loss=0.3831  te_acc=0.8550
        lam=10.0 gam=1.0  avg_leaves=2.00  tr_loss=0.4563  te_loss=0.4971  te_acc=0.8550
        ```

        无正则化（`lam=0.0, gam=0.0`）时训练损失被压到极低的 `0.0391`，测试损失却高达 `0.4702`，发生明显过拟合；仅加 L2 正则（`lam=1.0`）虽未减少叶数，但通过压缩叶权重把测试损失降至 `0.4141`；同时加入分裂复杂度惩罚（`lam=2.0, gam=0.2`）直接将平均叶节点数从近 10 个修剪至 `3.83` 个，测试损失进一步优化到最低值 `0.3831`；若正则化过强（`lam=10.0, gam=1.0`），树几乎被压成单次切分的树桩（`avg_leaves=2.00`），训练与测试损失同步升高，退化为欠拟合。

## 参考资料

- [ApXML：梯度提升算法入门](https://apxml.com/zh/courses/getting-started-with-gradient-boosting-algorithms)
- [ApXML：精通梯度提升算法](https://apxml.com/zh/courses/mastering-gradient-boosting-algorithms)
- [Friedman (2001), *Greedy Function Approximation: A Gradient Boosting Machine*, The Annals of Statistics](https://doi.org/10.1214/aos/1013203451)
- [Chen & Guestrin (2016), *XGBoost: A Scalable Tree Boosting System*, KDD 2016](https://doi.org/10.1145/2939672.2939785)
- [Ke et al. (2017), *LightGBM: A Highly Efficient Gradient Boosting Decision Tree*, NeurIPS 2017](https://papers.nips.cc/paper/6907-lightgbm-a-highly-efficient-gradient-boosting-decision-tree)
- [Prokhorenkova et al. (2018), *CatBoost: Unbiased Boosting with Categorical Features*, NeurIPS 2018](https://arxiv.org/abs/1706.09516)
