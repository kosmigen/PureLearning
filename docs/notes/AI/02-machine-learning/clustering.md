# 聚类与降维

本文整理无监督学习中最常用的两类结构发现方法：给样本分配离散组号的**聚类**（距离度量与尺度敏感性、K-Means 与 K-Means++、肘部法与轮廓系数、层次聚类与 DBSCAN），以及在保留主要信息的前提下压缩特征空间的**降维**（PCA 主成分分析、奇异值分解 SVD 与 Eckart-Young 低秩近似定理）。纯标准库示例以 Python 3.14 运行；文末附现代 `scikit-learn>=1.4` 聚类与降维管道写法。

## 距离度量与尺度敏感性

监督学习有真实标签指导参数方向，无监督学习没有标签参照，“哪些样本彼此相似”几乎完全由特征表示和距离函数定义。常见距离度量包括：

| 距离度量 | 公式 | 几何特点与适用场景 |
| :--- | :--- | :--- |
| **欧氏距离（$L_2$）** | $\lVert \mathbf{x} - \mathbf{y} \rVert_2 = \sqrt{\sum_{j=1}^{d}(x_j - y_j)^2}$ | 各向同性球形等距面；K-Means、Ward 层次聚类与 PCA 的默认度量 |
| **曼哈顿距离（$L_1$）** | $\lVert \mathbf{x} - \mathbf{y} \rVert_1 = \sum_{j=1}^{d} \lvert x_j - y_j \rvert$ | 菱形等距面；对单个维度的极端异常偏差更稳健 |
| **余弦距离** | $1 - \frac{\mathbf{x}^\top \mathbf{y}}{\lVert \mathbf{x} \rVert_2 \lVert \mathbf{y} \rVert_2}$ | 忽略向量模长、只看夹角方向；适用于高维文本词频与语义向量 |
| **马氏距离** | $\sqrt{(\mathbf{x}-\mathbf{y})^\top \Sigma^{-1} (\mathbf{x}-\mathbf{y})}$ | 利用协方差逆矩阵消除量纲与特征间相关性；需估计可逆协方差 |

> 对每个样本先做 $L_2$ 单位化（$\hat{\mathbf{x}} = \mathbf{x}/\|\mathbf{x}\|_2$）后，欧氏距离平方与余弦距离严格单调等价：$\|\hat{\mathbf{x}} - \hat{\mathbf{y}}\|_2^2 = 2(1 - \cos\theta)$。因此单位化后再运行 K-Means（又称球面 K-Means）等价于按余弦相似度聚类。

### 尺度敏感性与高维距离集中

距离聚类与 PCA 均对**特征尺度高度敏感**。假设样本同时包含“年收入（元，量级 $10^5$）”和“活跃天数（天，量级 $10^2$）”，欧氏距离与总方差几乎会被年收入一列垄断，活跃天数对分组结果几乎不起作用。因此，在特征量纲不同或取值跨度悬殊时，聚类与 PCA 前通常必须先执行 Z-score 标准化（详见 [数据预处理与特征工程](../01-math-and-data/preprocessing.md)）——只有当各维度本身处于同一物理单位且幅度差异就是需要保留的信号时，才保持原始尺度。

维度 $d$ 非常高时还会出现**距离集中现象（concentration of measure）**：样本间最近邻距离与最远邻距离的比值趋近于 $1$，空间变得极度稀疏，原始欧氏距离失去区分力。工程上常先做特征筛选或降维，再在高信噪比的低维子空间上执行聚类。

## K-Means 与 K-Means++

### 目标函数与 Lloyd 交替优化

给定预设簇数 $K$，K-Means 将 $n$ 个样本划分为 $K$ 个互不相交的簇 $C_1, \dots, C_K$，最小化**簇内平方和（Within-Cluster Sum of Squares, WCSS / Inertia）**：

$$
J(\{C_k\}, \{\mathbf{\mu}_k\}) = \sum_{k=1}^{K} \sum_{\mathbf{x}_i \in C_k} \|\mathbf{x}_i - \mathbf{\mu}_k\|_2^2
$$

直接穷举所有划分属于 NP-hard 问题，工程上采用 **Lloyd 算法** 交替优化两组变量：

1. **分配步**：固定当前质心 $\{\mathbf{\mu}_k\}$，把每个样本分给欧氏距离平方最近的质心 $c_i = \arg\min_k \|\mathbf{x}_i - \mathbf{\mu}_k\|_2^2$（比较时可省去开平方）；
2. **更新步**：固定样本归属，把每个质心更新为该簇内所有样本的算术均值 $\mathbf{\mu}_k = \frac{1}{|C_k|}\sum_{\mathbf{x}_i \in C_k} \mathbf{x}_i$；
3. **停止条件**：分配不再变化，或质心位移小于阈值，或达到最大迭代次数。

分配步中每个点选择更近的中心，WCSS 不会增加；更新步中算术均值是最小化组内平方距离和的唯一极小点，WCSS 同样单调不增。因为有限样本集的划分总数有限，Lloyd 算法必然在有限步内收敛。单轮复杂度为 `O(n K d)`，线性扩展性很好。

### K-Means++ 初始化与空簇处理

Lloyd 算法只能保证收敛到**局部极小值**。若随机初始化把两个初始质心选在同一个真实簇内、而把另一个真实簇留空，算法很容易陷入糟糕的切分。**K-Means++**（Arthur & Vassilvitskii, 2007）通过概率加权把初始中心主动拉散：

1. 从数据集中均匀随机选出第 1 个中心 $\mathbf{\mu}_1$；
2. 对每个样本计算它到当前**已选最近中心**的距离平方 $D(\mathbf{x}_i)^2 = \min_{c} \|\mathbf{x}_i - \mathbf{\mu}_c\|_2^2$；
3. 按与 $D(\mathbf{x}_i)^2$ 成正比的概率分布 $P(\mathbf{x}_i) = \frac{D(\mathbf{x}_i)^2}{\sum_j D(\mathbf{x}_j)^2}$ 抽取下一个中心，重复直至选满 $K$ 个中心。

K-Means++ 在理论上保证期望目标值处于全局最优的 $O(\ln K)$ 近似比内，实际应用中仍建议运行多次不同随机种子（例如 `n_init=10`）并保留 WCSS 最低的一组。迭代中若某个簇意外变空（没有成员），无法求均值，工程实现需将该空簇中心重新置为当前距离所有中心最远的样本点（或重新初始化）。

### 簇数 K 的评估：肘部法与轮廓系数

单看 WCSS 无法直接确定最佳 $K$：增大 $K$ 总能让 WCSS 单调下降，极端到 $K = n$（每个点自成一簇）时 WCSS 为 $0$，但完全失去概括能力。常用两类无监督内部指标辅助决策：

- **肘部法（Elbow Method）**：绘制 $K$ 与 WCSS 的折线图，观察曲线斜率由陡峭转为平缓的“肘部拐点”。方法直观，但噪声较大或簇边界重叠时拐点常常模糊，带有主观性。
- **轮廓系数（Silhouette Score）**：同时衡量“簇内紧密度”与“簇间分离度”。对样本 $i$，记 $a(i)$ 为其到同簇其余点的平均距离，$b(i)$ 为其到**最近异簇**所有点的平均距离，定义如下：

$$
s(i) = \frac{b(i) - a(i)}{\max\bigl(a(i),\, b(i)\bigr)} \in [-1, 1]
$$

$s(i)$ 接近 $1$ 表示样本远离异簇且紧贴本簇；接近 $0$ 表示处于簇边界；小于 $0$ 表示样本离隔壁簇比本簇更近（疑似分错）。对全集取均值即可比较 $K \ge 2$ 时的聚类质量（但轮廓系数无法定义 $K = 1$，因此不能单独判断是否根本不该分簇）。

### 纯标准库实测：K-Means++、肘部法与轮廓系数

下面用 Python 3.14 标准库生成 3 个高斯簇，完整实现 K-Means++、空簇重选与轮廓系数，横向比较 $K \in \{2, 3, 4, 5\}$：

```python
import math
import random


def sq_dist(a: list[float], b: list[float]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b))


def euclid(a: list[float], b: list[float]) -> float:
    return math.sqrt(sq_dist(a, b))


def kmeans_pp_init(points: list[list[float]], k: int, rng: random.Random) -> list[list[float]]:
    centers = [points[rng.randrange(len(points))][:]]
    for _ in range(1, k):
        dists_sq = [min(sq_dist(p, c) for c in centers) for p in points]
        total = sum(dists_sq)
        if total == 0.0:
            centers.append(points[rng.randrange(len(points))][:])
            continue
        pick = rng.random() * total
        acc = 0.0
        for p, d2 in zip(points, dists_sq):
            acc += d2
            if acc >= pick:
                centers.append(p[:])
                break
    return centers


def fit_kmeans(
    points: list[list[float]], k: int, seed: int = 0, max_iter: int = 50
) -> tuple[list[int], list[list[float]], float]:
    rng = random.Random(seed)
    centers = kmeans_pp_init(points, k, rng)
    labels = [0] * len(points)
    for step in range(max_iter):
        new_labels = [min(range(k), key=lambda c: sq_dist(p, centers[c])) for p in points]
        if new_labels == labels and step > 0:
            break
        labels = new_labels
        dim = len(points[0])
        for c in range(k):
            members = [p for p, lab in zip(points, labels) if lab == c]
            if members:
                centers[c] = [sum(p[j] for p in members) / len(members) for j in range(dim)]
            else:
                farthest = max(points, key=lambda p: min(sq_dist(p, ctr) for ctr in centers))
                centers[c] = farthest[:]
    wcss = sum(sq_dist(p, centers[lab]) for p, lab in zip(points, labels))
    return labels, centers, wcss


def silhouette_score(points: list[list[float]], labels: list[int]) -> float:
    clusters: dict[int, list[int]] = {}
    for idx, lab in enumerate(labels):
        clusters.setdefault(lab, []).append(idx)
    if len(clusters) < 2:
        return 0.0
    scores = []
    for i, p in enumerate(points):
        own = clusters[labels[i]]
        if len(own) == 1:
            scores.append(0.0)
            continue
        a_i = sum(euclid(p, points[j]) for j in own if j != i) / (len(own) - 1)
        b_i = min(
            sum(euclid(p, points[j]) for j in members) / len(members)
            for lab, members in clusters.items()
            if lab != labels[i]
        )
        scores.append((b_i - a_i) / max(a_i, b_i))
    return sum(scores) / len(scores)


rng = random.Random(42)
true_centers = [(0.0, 0.0), (5.0, 1.0), (2.5, 5.2)]
data_3c = [
    [cx + rng.gauss(0.0, 0.65), cy + rng.gauss(0.0, 0.65)]
    for cx, cy in true_centers
    for _ in range(30)
]

for k in (2, 3, 4, 5):
    best = min((fit_kmeans(data_3c, k, seed=s) for s in range(5)), key=lambda res: res[2])
    labels_k, _, wcss_k = best
    sil_k = silhouette_score(data_3c, labels_k)
    print(f"K={k}  WCSS={wcss_k:7.2f}  Silhouette={sil_k:.4f}")
```

输出：

```text
K=2  WCSS= 436.41  Silhouette=0.5679
K=3  WCSS=  63.19  Silhouette=0.7832
K=4  WCSS=  53.20  Silhouette=0.6422
K=5  WCSS=  44.63  Silhouette=0.4924
```

WCSS 从 $K=2$ 的 `436.41` 骤降至 $K=3$ 的 `63.19`，之后降幅迅速收窄（典型肘部）；轮廓系数也在真实簇数 $K=3$ 处取得峰值 `0.7832`。

## 层次聚类与密度聚类（DBSCAN）

K-Means 隐含假设每个簇大致呈**凸球形、相近方差和相近规模**，且强制把所有样本（包括明显离群点）归入某个簇。当数据呈现嵌套环状、月牙状、多尺度层次或混杂大量孤立噪声时，需要改用层次聚类或密度聚类。

### 凝聚式层次聚类（Agglomerative Clustering）

凝聚式层次聚类采取自底向上的贪心合并策略：初始将 $n$ 个样本各自视为一个簇，反复合并当前“簇间距离”最小的两个簇，直至全部样本汇成一棵完整的**树状图（Dendrogram）**。使用者可以事后在树状图的任意高度横切，得到不同粒度的划分，无需一开始就锁死 $K$。

不同**链接准则（Linkage）**决定了簇间距离的衡量方式，也塑造了最终簇形：

- **单链接（Single Linkage）**：两簇中最近点对的距离。能发现细长非凸链条，但极易因为少数噪声桥接把两个大簇连在一起（链式效应）；
- **全链接（Complete Linkage）**：两簇中最远点对的距离。偏向生成直径紧凑的球形簇，但对离群点敏感；
- **平均链接（Average Linkage）**：两簇所有跨簇点对的平均距离，在链式与紧凑之间折中；
- **Ward 链接**：每次合并令总 WCSS 增量最小的一对簇，簇大小通常最均衡，但仅定义在欧氏距离上。

层次聚类需维护成对距离矩阵，经典实现的时间复杂度为 `O(n^2 log n)`～`O(n^3)`、空间复杂度 `O(n^2)`，通常适用于数千至数万条样本的探索性分析。

### DBSCAN：基于密度的连通区域聚类

**DBSCAN**（Ester et al., 1996）把簇定义为“被低密度稀疏区域隔开的高密度连通点集”，只需两个超参数：邻域半径 $\varepsilon$（`eps`）和形成核心点所需的最小邻域点数 `min_samples`（计入自身）。算法将样本分为三类：

- **核心点（Core Point）**：半径 $\varepsilon$ 内的样本数 $\ge \text{min\_samples}$；
- **边界点（Border Point）**：自身不是核心点，但落在至少一个核心点的 $\varepsilon$-邻域内；
- **噪声点（Noise Point）**：既非核心点也非边界点，直接标记为 `-1`。

从任一未访问的核心点出发，沿 $\varepsilon$-邻域做广度优先扩展，所有通过核心点链密度可达的样本自动聚成同一个簇。DBSCAN 无需预设簇数 $K$，能精准分离非凸流形并自动过滤离群噪声。其主要短板在于**对密度悬殊的多个簇难以用单一全局 $\varepsilon$ 兼顾**（此时可改用分层密度聚类 **HDBSCAN**），且 $\varepsilon$ 对特征尺度和高维稀疏性非常敏感（常用第 `min_samples` 近邻距离排序图即 k-distance 图寻找拐点来估计 $\varepsilon$）。

### 三类聚类方法对比

| 对比维度 | K-Means / K-Means++ | 凝聚式层次聚类 | DBSCAN |
| :--- | :--- | :--- | :--- |
| **是否需预设簇数 $K$** | 必须预先指定 | 否（按树状图高度或目标簇数截断） | 否（由密度连通自动决定） |
| **可发现的簇形状** | 仅凸球形、相近方差 | 取决于链接方式（Ward 偏球形，Single 可非凸） | 任意非凸形状（环状、月牙、弯曲带） |
| **离群点处理** | 强制归簇，易拉偏质心 | 易形成孤立小支或拉大簇直径 | 原生标记为噪声 `-1` |
| **复杂度（无索引）** | 约 `O(T n K d)` | 时间 `O(n^2 log n)`～`O(n^3)`，空间 `O(n^2)` | 朴素 `O(n^2)`；低维用 KD-Tree / Ball-Tree 约 `O(n log n)` |
| **核心超参数** | `n_clusters`、`n_init` | `linkage`、截断距离或簇数 | `eps`、`min_samples` |
| **典型适用场景** | 大规模数值分群、向量量化 | 中小规模层级结构探索、生物/文本谱系 | 空间轨迹、非凸分布、异常点隔离 |

### 纯标准库实测：同心圆环与离群点上的 K-Means vs DBSCAN

下面在内外两个同心圆环并混入 3 个离群点的数据集上，直接对比 K-Means 与手写 DBSCAN 的聚类行为：

```python
import math
import random


def sq_dist(a: list[float], b: list[float]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b))


def fit_kmeans_simple(points: list[list[float]], k: int, seed: int = 0) -> list[int]:
    rng = random.Random(seed)
    centers = [points[rng.randrange(len(points))][:]]
    for _ in range(1, k):
        d2s = [min(sq_dist(p, c) for c in centers) for p in points]
        pick = rng.random() * sum(d2s)
        acc = 0.0
        for p, d2 in zip(points, d2s):
            acc += d2
            if acc >= pick:
                centers.append(p[:])
                break
    labels = [0] * len(points)
    for step in range(50):
        new_labels = [min(range(k), key=lambda c: sq_dist(p, centers[c])) for p in points]
        if new_labels == labels and step > 0:
            break
        labels = new_labels
        for c in range(k):
            members = [p for p, lab in zip(points, labels) if lab == c]
            if members:
                centers[c] = [sum(p[j] for p in members) / len(members) for j in range(len(points[0]))]
    return labels


def dbscan(points: list[list[float]], eps: float, min_samples: int) -> list[int]:
    eps2 = eps * eps
    n = len(points)
    neighbors = [[j for j in range(n) if sq_dist(points[i], points[j]) <= eps2] for i in range(n)]
    labels = [-2] * n  # -2 未访问，-1 噪声
    cluster_id = 0
    for i in range(n):
        if labels[i] != -2:
            continue
        if len(neighbors[i]) < min_samples:
            labels[i] = -1
            continue
        labels[i] = cluster_id
        queue = list(neighbors[i])
        head = 0
        while head < len(queue):
            nb = queue[head]
            head += 1
            if labels[nb] == -1:
                labels[nb] = cluster_id
            elif labels[nb] == -2:
                labels[nb] = cluster_id
                if len(neighbors[nb]) >= min_samples:
                    queue.extend(neighbors[nb])
        cluster_id += 1
    return labels


rng = random.Random(7)
rings: list[list[float]] = []
true_ring: list[int] = []
for r_idx, (radius, count) in enumerate(((1.0, 30), (3.2, 60))):
    for i in range(count):
        theta = 2.0 * math.pi * i / count
        rad = radius + rng.gauss(0.0, 0.08)
        rings.append([rad * math.cos(theta), rad * math.sin(theta)])
        true_ring.append(r_idx)
rings.extend([[6.0, 6.0], [-5.5, 4.5], [0.0, -6.2]])
true_ring.extend([-1, -1, -1])

km_labs = fit_kmeans_simple(rings, k=2, seed=0)
db_labs = dbscan(rings, eps=0.80, min_samples=4)


def summarize(name: str, pred: list[int], truth: list[int]) -> None:
    counts: dict[int, dict[int, int]] = {}
    for p, t in zip(pred, truth):
        bucket = counts.setdefault(p, {})
        bucket[t] = bucket.get(t, 0) + 1
    print(f"{name}:")
    for lab in sorted(counts):
        tag = "noise(-1)" if lab == -1 else f"cluster {lab}"
        detail = ", ".join(f"true={t}:{c}" for t, c in sorted(counts[lab].items()))
        print(f"  {tag:<10s} -> {detail}")


summarize("K-Means (K=2)", km_labs, true_ring)
summarize("DBSCAN (eps=0.80, min_samples=4)", db_labs, true_ring)
```

输出：

```text
K-Means (K=2):
  cluster 0  -> true=-1:2, true=0:15, true=1:30
  cluster 1  -> true=-1:1, true=0:15, true=1:30
DBSCAN (eps=0.80, min_samples=4):
  noise(-1)  -> true=-1:3
  cluster 0  -> true=0:30
  cluster 1  -> true=1:60
```

K-Means 受限于线性 Voronoi 分割，只能沿着一条直径把内环与外环各生硬切开一半，还把 3 个远方离群点强行收编；DBSCAN 沿着圆环局部密度自然连通，无损分离内环（30 点）与外环（60 点），并精准将 3 个离群点标为噪声 `-1`。

## 主成分分析（PCA）与截断 SVD 降维

聚类在原始特征空间里给样本贴组号，**降维（Dimensionality Reduction）**则构造一组数量更少的新坐标，在压缩存储、去噪、消除特征共线性与 2D/3D 可视化的同时尽量保留数据结构。

```mermaid
flowchart LR
    X["原始数据矩阵 X (n x d)"] --> C["训练集按列中心化 (按需标准化) 得 X_c"]
    C --> S["经济 SVD 分解: X_c = U Sigma V^T"]
    S --> K["按累积解释方差 EVR 选前 k 个主成分"]
    K --> Z["低维投影坐标 Z_k = X_c V_k = U_k Sigma_k"]
    K --> R["最优秩-k 重建 X_hat = U_k Sigma_k V_k^T"]
```

### PCA 的两个等价视角

设 $X \in \mathbb{R}^{n \times d}$ 按列减去均值得到中心化矩阵 $X_c$，其样本协方差矩阵为 $C = \frac{1}{n-1} X_c^\top X_c \in \mathbb{R}^{d \times d}$（详见 [向量、矩阵与线性变换](../01-math-and-data/vectors.md)）。主成分分析（PCA）从两条看似不同的路线出发，最终导出完全相同的数学解：

1. **最大投影方差视角**：寻找单位向量 $\mathbf{v}_1$（$\|\mathbf{v}_1\|_2 = 1$），使样本投影 $X_c \mathbf{v}_1$ 的样本方差 $\mathbf{v}_1^\top C \mathbf{v}_1$ 最大。构造拉格朗日函数 $\mathbf{v}_1^\top C \mathbf{v}_1 - \lambda_1(\mathbf{v}_1^\top \mathbf{v}_1 - 1)$ 并求导令零，立得特征方程 $C \mathbf{v}_1 = \lambda_1 \mathbf{v}_1$。最大投影方差就是 $C$ 的最大特征值 $\lambda_1$，最优方向 $\mathbf{v}_1$ 即对应的单位特征向量。后续主成分 $\mathbf{v}_2, \dots, \mathbf{v}_k$ 在与前面方向两两正交的约束下依次取次大特征值对应的特征向量。
2. **最小重构误差视角**：寻找 $k$ 维正交基 $V_k = [\mathbf{v}_1, \dots, \mathbf{v}_k] \in \mathbb{R}^{d \times k}$（$V_k^\top V_k = I_k$），使投影再还原后的重构平方误差 $\sum_{i=1}^n \|\mathbf{x}_{c,i} - V_k V_k^\top \mathbf{x}_{c,i}\|_2^2$ 最小。展开该目标等价于最大化 $\operatorname{tr}(V_k^\top C V_k)$，最优子空间与最大方差完全一致。

### SVD 分解、Eckart-Young 定理与 PCA 等价性

对任意秩为 $r \le \min(n, d)$ 的矩阵 $A \in \mathbb{R}^{n \times d}$，**奇异值分解（Singular Value Decomposition, SVD）**将其分解为三个矩阵的乘积：

$$
A = U \Sigma V^\top
$$

其中 $U \in \mathbb{R}^{n \times r}$ 列正交（左奇异向量），$V \in \mathbb{R}^{d \times r}$ 列正交（右奇异向量），$\Sigma = \operatorname{diag}(\sigma_1, \sigma_2, \dots, \sigma_r)$ 为对角元素按降序排列的非负奇异值矩阵（$\sigma_1 \ge \sigma_2 \ge \dots \ge \sigma_r > 0$）。

只保留前 $k < r$ 个最大奇异值及对应的奇异向量，得到截断低秩近似：

$$
A_k = U_k \Sigma_k V_k^\top
$$

**Eckart-Young 定理**给出了 SVD 降维与压缩的理论基石：在所有秩不超过 $k$ 的矩阵 $B$ 中，$A_k$ 唯一（在奇异值严格分离时）使 Frobenius 范数误差最小，且精确误差等于被丢弃奇异值的平方和开根号：

$$
\min_{\operatorname{rank}(B) \le k} \|A - B\|_F = \|A - A_k\|_F = \sqrt{\sum_{i=k+1}^{r} \sigma_i^2}
$$

当矩阵 $A$ 就是按列中心化后的数据矩阵 $X_c$ 时，直接代入协方差矩阵可得：

$$
C = \frac{1}{n - 1} X_c^\top X_c = \frac{1}{n - 1} (U \Sigma V^\top)^\top (U \Sigma V^\top) = V \left(\frac{\Sigma^2}{n - 1}\right) V^\top
$$

这建立了 **SVD 与 PCA 的一一对应**：

- 右奇异矩阵 $V$ 的前 $k$ 列就是前 $k$ 个主成分方向（主载荷）；
- 每个主成分的方差特征值等于 $\lambda_j = \frac{\sigma_j^2}{n - 1}$；
- 样本降维后的主成分得分直接为 $Z_k = X_c V_k = U_k \Sigma_k$；
- 现代数值库（如 `scikit-learn` 的 `PCA`）底层直接调用 SVD 而非先显式计算 $X_c^\top X_c$，一方面避免把矩阵条件数平方放大舍入误差，另一方面在高维小样本（$d \gg n$）时省去构造巨大的 $d \times d$ 协方差矩阵。

### 保留维度 k 的选择与稀疏矩阵特例

选择目标维度 $k$ 常见两种准则：一是按任务直接指定（如可视化固定取 $k = 2$ 或 $3$）；二是按**累积解释方差比例（Cumulative Explained Variance Ratio, EVR）**达到预设阈值（如 `90%`、`95%`）：

$$
\operatorname{EVR}(k) = \frac{\sum_{i=1}^{k} \sigma_i^2}{\sum_{i=1}^{r} \sigma_i^2} \ge \text{阈值}
$$

对于高维稀疏矩阵（如数万维词袋或 TF-IDF 矩阵），先按列减去均值会把所有零元素变成非零值，瞬间破坏稀疏存储导致内存暴涨。这类场景直接对未中心化矩阵执行 **Truncated SVD**（在文本挖掘中即潜在语义分析 LSA），省去中心化步骤并配合随机化 SVD（Randomized SVD）在近线性时间内提取前 $k$ 维。

### 纯标准库实现：Jacobi 对称分解验证 PCA 与 Eckart-Young 定理

下面用 Python 3.14 标准库实现精确的 **Jacobi 旋转特征分解**，在一份实际由 2 维潜变量张成并叠加微小噪声的 4 维数据上计算奇异值、主成分方差、累积解释方差占比，并逐阶核对直接矩阵重建误差 $\|X_c - \hat{X}_k\|_F$ 与理论尾部奇异值公式 $\sqrt{\sum_{i>k}\sigma_i^2}$ 的逐位一致性：

```python
import math
import random


def jacobi_eigen_symmetric(
    A: list[list[float]], tol: float = 1e-12, max_sweeps: int = 100
) -> tuple[list[float], list[list[float]]]:
    d = len(A)
    M = [row[:] for row in A]
    V = [[1.0 if i == j else 0.0 for j in range(d)] for i in range(d)]
    for _ in range(max_sweeps * d * d):
        p, q, max_val = 0, 1, 0.0
        for i in range(d):
            for j in range(i + 1, d):
                if abs(M[i][j]) > max_val:
                    max_val = abs(M[i][j])
                    p, q = i, j
        if max_val < tol:
            break
        diff = M[q][q] - M[p][p]
        tau = diff / (2.0 * M[p][q])
        t = (
            1.0 / (tau + math.sqrt(1.0 + tau * tau))
            if tau >= 0.0
            else -1.0 / (-tau + math.sqrt(1.0 + tau * tau))
        )
        c = 1.0 / math.sqrt(1.0 + t * t)
        s = t * c
        m_pp, m_qq, m_pq = M[p][p], M[q][q], M[p][q]
        M[p][p] = m_pp - t * m_pq
        M[q][q] = m_qq + t * m_pq
        M[p][q] = M[q][p] = 0.0
        for k in range(d):
            if k != p and k != q:
                m_kp, m_kq = M[k][p], M[k][q]
                M[k][p] = M[p][k] = c * m_kp - s * m_kq
                M[k][q] = M[q][k] = s * m_kp + c * m_kq
        for k in range(d):
            v_kp, v_kq = V[k][p], V[k][q]
            V[k][p] = c * v_kp - s * v_kq
            V[k][q] = s * v_kp + c * v_kq
    eigvals = [M[i][i] for i in range(d)]
    order = sorted(range(d), key=lambda i: eigvals[i], reverse=True)
    eigvals = [max(0.0, eigvals[i]) for i in order]
    V_sorted = [[V[row][i] for i in order] for row in range(d)]
    return eigvals, V_sorted


rng = random.Random(123)
X_hd = []
for _ in range(80):
    z1 = rng.gauss(0.0, 3.0)
    z2 = rng.gauss(0.0, 1.4)
    X_hd.append([
        0.8 * z1 + 0.2 * z2 + rng.gauss(0.0, 0.15),
        0.6 * z1 - 0.3 * z2 + rng.gauss(0.0, 0.15),
        -0.5 * z1 + 0.7 * z2 + rng.gauss(0.0, 0.15),
        0.1 * z1 + 0.9 * z2 + rng.gauss(0.0, 0.15),
    ])

n_obs, d_dim = len(X_hd), len(X_hd[0])
col_means = [sum(row[j] for row in X_hd) / n_obs for j in range(d_dim)]
Xc = [[row[j] - col_means[j] for j in range(d_dim)] for row in X_hd]

xtx = [[sum(Xc[i][a] * Xc[i][b] for i in range(n_obs)) for b in range(d_dim)] for a in range(d_dim)]
sig2, V = jacobi_eigen_symmetric(xtx)
sigmas = [math.sqrt(v) for v in sig2]
total_energy = sum(sig2)

print("comp  sigma_i   eigval(var)  EVR      Cum_EVR  Frob_err(direct)  Frob_err(tail_sigma)")
cum = 0.0
for k in range(1, d_dim + 1):
    evr = sig2[k - 1] / total_energy
    cum += evr
    Vk = [[V[r][c] for c in range(k)] for r in range(d_dim)]
    Z = [[sum(Xc[i][r] * Vk[r][c] for r in range(d_dim)) for c in range(k)] for i in range(n_obs)]
    X_hat = [[sum(Z[i][c] * Vk[r][c] for c in range(k)) for r in range(d_dim)] for i in range(n_obs)]
    frob_direct = math.sqrt(sum((Xc[i][r] - X_hat[i][r]) ** 2 for i in range(n_obs) for r in range(d_dim)))
    frob_theory = math.sqrt(sum(sig2[k:]))
    print(
        f"k={k}   {sigmas[k - 1]:7.3f}   {sig2[k - 1] / (n_obs - 1):10.4f}  "
        f"{evr:6.2%}   {cum:7.2%}  {frob_direct:16.6f}  {frob_theory:20.6f}"
    )
```

输出：

```text
comp  sigma_i   eigval(var)  EVR      Cum_EVR  Frob_err(direct)  Frob_err(tail_sigma)
k=1    32.598      13.4509  82.70%    82.70%         14.910057             14.910057
k=2    14.819       2.7799  17.09%    99.79%          1.641327              1.641327
k=3     1.226       0.0190   0.12%    99.91%          1.091167              1.091167
k=4     1.091       0.0151   0.09%   100.00%          0.000000              0.000000
```

前两个奇异值（`32.598` 与 `14.819`）一举捕获 `99.79%` 的总方差，精准还原了隐藏的二维潜空间；后两个微小奇异值（`1.226` 与 `1.091`）正好对应叠加的高斯观测噪声。每个秩-$k$ 重建的直接矩阵误差与 Eckart-Young 理论公式 $\sqrt{\sum_{i>k}\sigma_i^2}$ 精确吻合至小数点后第 6 位。

## 工程实践：降维边界与 `scikit-learn` 工作流

使用 PCA、SVD 与聚类算法时，有四条常见边界需要明确区分：

1. **线性假设与非线性流形**：PCA 只能发现正交的线性子空间。若数据卷曲在非线性流形上（如瑞士卷或高维词向量语义局部簇），2D 可视化常改用 **t-SNE** 或 **UMAP**。但 t-SNE 侧重局部邻域保序，其二维坐标上的簇大小和簇间远近**不具严格全局欧氏几何意义**，不应直接拿 t-SNE 的 2D 投影喂给 K-Means 做距离聚类。
2. **最大方差方向未必最利好下游预测**：PCA 是完全无监督的。如果数据中与预测目标强相关的信号幅度较小，而某个无关干扰项方差很大，按方差截断反而会把真正有用的分类特征丢掉；此时应结合正则化监督模型（如 L1/L2 或树模型）或有监督降维方法（如 LDA）。
3. **可解释性折损**：每个主成分都是全部原始特征的线性组合，失去单特征的直接物理含义；业务要求逐字段解释时应优先做特征选择而非投影降维。
4. **防数据泄露**：当 PCA 或标准化作为监督模型的前置步骤时，只能在训练集上 `fit` 学习均值、标准差和主成分方向 $V_k$，再对验证集与测试集执行 `transform`（详见 [泛化、划分与模型选择](validation.md)）。

以下给出 `scikit-learn>=1.4` 的标准无监督聚类与降维管道示例（需安装 `scikit-learn`）：

```python
from sklearn.cluster import DBSCAN, HDBSCAN, KMeans
from sklearn.decomposition import PCA, TruncatedSVD
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

# 稠密数值特征：先标准化，再按 95% 累积解释方差自动选 k，再运行 K-Means++
kmeans_pipe = make_pipeline(
    StandardScaler(),
    PCA(n_components=0.95, svd_solver="full"),
    KMeans(n_clusters=3, init="k-means++", n_init="auto", random_state=42),
)

# 非凸形状或含离群噪声数据：DBSCAN 或多尺度密度聚类 HDBSCAN（sklearn>=1.3 原生内置）
density_pipe = make_pipeline(
    StandardScaler(),
    HDBSCAN(min_cluster_size=15),
)

# 稀疏高维文本矩阵（如 TF-IDF）：跳过中心化，直接用 TruncatedSVD（LSA）
# lsa = TruncatedSVD(n_components=128, random_state=42)
# X_reduced = lsa.fit_transform(X_tfidf_sparse)
```

## 习题

??? question "习题 1：无监督工作流中的三条常见误区"

    1. 某工程师把整个数据集（含训练集和测试集）先一起做标准化和 PCA 降至 20 维，然后再按 8:2 划分训练集和测试集训练分类器。这种做法有什么问题？
    2. 某二分类数据集中，两个类别分布在两条紧挨着的平行细长条带中：沿着条带长度方向（$x_1$）方差很大，垂直于条带方向（$x_2$，真正区分两类的方向）方差很小。若先做无监督 PCA 保留第 1 主成分降至 1 维，对后续分类会产生什么后果？
    3. 为什么 K-Means 不能直接仅靠“选 WCSS 最小的 $K$”来决定最佳簇数？

    ??? note "参考解答"

        1. 发生了**数据泄露（data leakage）**。标准化均值/方差和 PCA 主成分方向都偷看到了测试集样本的分布信息，导致测试集在特征空间上的评估指标偏乐观。正确流程是先划分数据集（或在交叉验证每折内部），仅在训练集上 `fit` 标准化器和 PCA，再将学到的参数 `transform` 到验证集与测试集。
        2. PCA 仅最大化无监督总方差，不读取类别标签。第 1 主成分会严格沿着方差最大的 $x_1$ 方向投影，而把方差小但承载全部类别区分信号的 $x_2$ 方向当成“次要信息”丢弃，导致两类样本在 1 维投影上完全混叠、后续分类器彻底失效。
        3. 因为增加簇数 $K$ 给模型提供了更多自由度，WCSS（簇内平方和）随 $K$ 增大必然单调非增，直到 $K = n$ 时每个点自成一簇使 WCSS 降为 $0$。仅最小化 WCSS 永远只会选出毫无泛化价值的 $K = n$，必须结合肘部拐点、轮廓系数、稳定性检验以及业务可解释性综合选定 $K$。

??? question "习题 2：轮廓系数与 SVD 低秩近似手算"

    1. 二维平面上有 4 个样本点：$A=(0, 0), B=(0, 3), C=(4, 0), D=(4, 3)$，聚类结果为 $C_0 = \{A, B\}$ 与 $C_1 = \{C, D\}$。计算点 $A$ 的簇内平均距离 $a(A)$、最近异簇平均距离 $b(A)$ 与轮廓系数 $s(A)$，并说明全集平均轮廓系数是多少。
    2. 某中心化数据矩阵 $X_c$ 的非零奇异值恰好为 $\sigma_1 = 12, \sigma_2 = 4, \sigma_3 = 3$。分别计算保留 $k = 1$ 和 $k = 2$ 个奇异值时的累积解释方差比例 $\operatorname{EVR}(k)$ 与最优秩-$k$ 近似的 Frobenius 重构误差 $\|X_c - X_k\|_F$。

    ??? note "参考解答"

        1. 对点 $A=(0, 0)$：
            - 同簇仅含 $B=(0, 3)$，距离 $d(A, B) = 3$，故 $a(A) = 3$；
            - 异簇 $C_1$ 含 $C=(4, 0)$（距离 $4$）与 $D=(4, 3)$（由勾股定理距离为 $\sqrt{4^2 + 3^2} = 5$），故 $b(A) = \frac{4 + 5}{2} = 4.5$；
            - 轮廓系数 $s(A) = \frac{4.5 - 3}{\max(3, 4.5)} = \frac{1.5}{4.5} = \frac{1}{3} \approx 0.3333$。
            因为四点构成对称矩形，其余三点的 $a, b$ 与 $A$ 完全相同，全集平均轮廓系数同样为 $\frac{1}{3}$。
        2. 总能量（所有奇异值平方和）为 $\sum \sigma_i^2 = 12^2 + 4^2 + 3^2 = 144 + 16 + 9 = 169$：
            - $k = 1$：$\operatorname{EVR}(1) = \frac{144}{169} \approx 85.21\%$，Frobenius 重构误差 $\|X_c - X_1\|_F = \sqrt{4^2 + 3^2} = \sqrt{25} = 5$；
            - $k = 2$：$\operatorname{EVR}(2) = \frac{144 + 16}{169} = \frac{160}{169} \approx 94.67\%$，Frobenius 重构误差 $\|X_c - X_2\|_F = \sqrt{3^2} = 3$。

??? question "习题 3：量化大尺度噪声特征对 PCA 与 K-Means 的劫持效应"

    使用 Python 3.14 标准库构造 80 条二维样本（固定种子 `5`）：特征 0 清晰区分两个真实簇（前 40 条服从 $\mathcal{N}(-2, 0.5^2)$，后 40 条服从 $\mathcal{N}(+2, 0.5^2)$）；特征 1 为纯噪声，但尺度被放大到 $\mathcal{N}(0, 25^2)$。编写完整代码分别在“未缩放原始数据”和“Z-score 标准化数据”上运行 PCA（输出第一主成分方向 `PC1` 及其方差占比）与 K-Means（$K=2$，输出与真实分组对齐后的聚类准确率），对比现象并总结结论。

    ??? note "参考解答"

        ```python
        import math
        import random


        def sq_dist(a: list[float], b: list[float]) -> float:
            return sum((x - y) ** 2 for x, y in zip(a, b))


        def jacobi_2x2_pc1(pts: list[list[float]]) -> tuple[list[float], float]:
            n = len(pts)
            mu0 = sum(r[0] for r in pts) / n
            mu1 = sum(r[1] for r in pts) / n
            xc = [[r[0] - mu0, r[1] - mu1] for r in pts]
            a = sum(r[0] * r[0] for r in xc)
            b = sum(r[0] * r[1] for r in xc)
            d = sum(r[1] * r[1] for r in xc)
            trace = a + d
            disc = math.sqrt((a - d) ** 2 + 4.0 * b * b)
            lam1 = 0.5 * (trace + disc)
            if abs(b) < 1e-12:
                vec = [1.0, 0.0] if a >= d else [0.0, 1.0]
            else:
                v0, v1 = b, lam1 - a
                norm = math.hypot(v0, v1)
                vec = [v0 / norm, v1 / norm]
            return vec, lam1 / trace


        def fit_kmeans_2(pts: list[list[float]], seed: int) -> tuple[list[int], float]:
            rng = random.Random(seed)
            centers = [pts[rng.randrange(len(pts))][:]]
            d2s = [sq_dist(p, centers[0]) for p in pts]
            pick = rng.random() * sum(d2s)
            acc = 0.0
            for p, d2 in zip(pts, d2s):
                acc += d2
                if acc >= pick:
                    centers.append(p[:])
                    break
            labels = [0] * len(pts)
            for step in range(50):
                new_labels = [0 if sq_dist(p, centers[0]) <= sq_dist(p, centers[1]) else 1 for p in pts]
                if new_labels == labels and step > 0:
                    break
                labels = new_labels
                for c in (0, 1):
                    members = [p for p, lab in zip(pts, labels) if lab == c]
                    if members:
                        centers[c] = [sum(p[j] for p in members) / len(members) for j in (0, 1)]
            wcss = sum(sq_dist(p, centers[lab]) for p, lab in zip(pts, labels))
            return labels, wcss


        rng = random.Random(5)
        X_scale, y_true = [], []
        for lab, mu0 in [(0, -2.0), (1, 2.0)]:
            for _ in range(40):
                X_scale.append([rng.gauss(mu0, 0.5), rng.gauss(0.0, 25.0)])
                y_true.append(lab)

        means = [sum(r[j] for r in X_scale) / len(X_scale) for j in (0, 1)]
        stds = [math.sqrt(sum((r[j] - means[j]) ** 2 for r in X_scale) / len(X_scale)) for j in (0, 1)]
        X_std = [[(r[j] - means[j]) / stds[j] for j in (0, 1)] for r in X_scale]

        for tag, pts in [("unscaled", X_scale), ("standardized", X_std)]:
            pc1, evr1 = jacobi_2x2_pc1(pts)
            best_labs, _ = min((fit_kmeans_2(pts, seed=s) for s in range(5)), key=lambda r: r[1])
            match = sum(p == t for p, t in zip(best_labs, y_true)) / len(y_true)
            acc = max(match, 1.0 - match)
            print(f"{tag:<14s}  PC1=[{pc1[0]:+.3f}, {pc1[1]:+.3f}]  PC1_EVR={evr1:6.2%}  KMeans_acc={acc:.4f}")
        ```

        输出：

        ```text
        unscaled        PC1=[-0.002, +1.000]  PC1_EVR=99.56%  KMeans_acc=0.5375
        standardized    PC1=[-0.707, +0.707]  PC1_EVR=51.71%  KMeans_acc=1.0000
        ```

        未缩放时，大尺度纯噪声列占据了 `99.56%` 的总方差，第一主成分几乎完全与噪声轴重合（`[-0.002, +1.000]`），K-Means 被迫沿噪声列切分，准确率跌至接近随机猜测的 `0.5375`；做完 Z-score 标准化后，两列方差拉齐到同一量纲，K-Means 立即恢复 `1.0000` 的完美分群。同时也能看到，标准化后两列方差同为 `1.0` 且相互独立，PCA 第一主成分仅能平分方差（`51.71%`），进一步印证了 PCA 只看二阶方差、不感知多峰聚类结构的本质边界。

## 参考资料

- [ApXML：机器学习入门](https://apxml.com/zh/courses/introduction-to-machine-learning)
- [ApXML：机器学习线性代数要点](https://apxml.com/zh/courses/linear-algebra-essentials-ml)
- [scikit-learn User Guide: Clustering](https://scikit-learn.org/stable/modules/clustering.html)
- [scikit-learn User Guide: Decomposing signals in components (PCA / TruncatedSVD)](https://scikit-learn.org/stable/modules/decomposition.html)
- [Arthur & Vassilvitskii (2007), *k-means++: The Advantages of Careful Seeding*, SODA 2007](https://dl.acm.org/doi/10.5555/1283383.1283494)
- [Ester et al. (1996), *A Density-Based Algorithm for Discovering Clusters in Large Spatial Databases with Noise*, KDD 1996](https://dl.acm.org/doi/10.5555/3001460.3001507)
