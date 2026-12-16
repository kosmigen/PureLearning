# 泛化、划分与模型选择

本文整理监督学习与深度学习中决定模型真实可用性的评估框架：泛化误差与偏差-方差分解、训练/验证/测试集的角色边界与数据泄露排查、面向不同数据结构的划分与交叉验证策略（K 折、分层、分组、时间序列滚动切分与嵌套交叉验证）、学习曲线与早停诊断，以及超参数搜索方法。纯标准库示例均在 Python 3.14 下可直接运行，文末附现代 `scikit-learn>=1.4` 流水线与调参参考。

## 泛化与偏差-方差权衡

在训练集上把误差降到接近零并不困难：只要模型自由度足够高，就能把每条历史记录及其随机噪声完整背下来。机器学习真正关心的是**泛化**——模型在未参与训练的新样本上的期望表现。

训练误差与新样本误差之间的差距，可以从**欠拟合**与**过拟合**两个方向理解：

- **欠拟合（高偏差）**：模型容量不足或假设过于僵硬（例如用直线拟合周期曲线），在训练集和验证集上误差都偏高。
- **过拟合（高方差）**：模型对当前训练样本的局部波动与噪声过于敏感，训练误差极低，换一批测试样本后误差大幅上升。

### 平方损失下的偏差-方差分解

设观测数据由真实函数加独立随机噪声生成：$y = f(\mathbf{x}) + \varepsilon$，满足 $\mathbb{E}[\varepsilon] = 0$ 与 $\operatorname{Var}(\varepsilon) = \sigma^2$。从同一数据分布随机抽取训练集 $\mathcal{D}$，训练得到预测函数 $\hat{f}_{\mathcal{D}}(\mathbf{x})$，并记模型在不同训练集上的平均预测为 $\bar{f}(\mathbf{x}) = \mathbb{E}_{\mathcal{D}}[\hat{f}_{\mathcal{D}}(\mathbf{x})]$。

对任意固定测试点 $\mathbf{x}$，将期望平方预测误差展开（利用 $\varepsilon$ 与 $\mathcal{D}$ 独立且零均值）：

$$
\mathbb{E}_{\mathcal{D},\varepsilon}\!\left[\bigl(y - \hat{f}_{\mathcal{D}}(\mathbf{x})\bigr)^2\right]
= \underbrace{\bigl(\bar{f}(\mathbf{x}) - f(\mathbf{x})\bigr)^2}_{\text{平方偏差 }\mathrm{Bias}^2}
+ \underbrace{\mathbb{E}_{\mathcal{D}}\!\left[\bigl(\hat{f}_{\mathcal{D}}(\mathbf{x}) - \bar{f}(\mathbf{x})\bigr)^2\right]}_{\text{方差 }\mathrm{Var}}
+ \underbrace{\sigma^2}_{\text{不可约误差}}
$$

三项各有明确含义：

1. **平方偏差**：多次重新采样训练后，平均预测值与真实规律 $f(\mathbf{x})$ 的系统性偏离。提高模型复杂度通常会降低偏差。
2. **方差**：训练集微调或重采样引起预测结果的波动幅度。模型越灵活、训练样本越少，方差通常越高。
3. **不可约误差 $\sigma^2$**：数据采集噪声或未观测到的隐变量造成的固有下界，任何模型都无法突破这一极限。

在传统低维统计模型中，随模型复杂度上升，偏差单调下降、方差单调上升，总泛化误差呈经典的 U 形曲线。在深度神经网络等**过参数化**模型中，当参数规模越过恰好插值全部训练样本的临界阈值后，测试误差往往会先冲高再随模型继续增大而二次回落，即**双下降（Double Descent）**现象。尽管如此，训练误差与验证误差的相对水平仍是工程中判断当前瓶颈偏高偏差还是偏高方差的首要依据。

### 蒙特卡洛模拟实测偏差与方差分解

下面在 $y = \sin(\pi x) + \varepsilon$（$\sigma = 0.25$）上重复生成 120 份独立训练集，分别用 1、3、5、9、13 阶多项式拟合最小二乘，在固定评估网格上直接计算三项误差分量：

```python
import math
import random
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


def fit_poly(xs: list[float], ys: list[float], deg: int) -> list[float]:
    X = [[x**k for k in range(deg + 1)] for x in xs]
    p = deg + 1
    A = [
        [sum(row[a] * row[b] for row in X) + (1e-10 if a == b else 0.0) for b in range(p)]
        for a in range(p)
    ]
    b = [sum(row[a] * y for row, y in zip(X, ys)) for a in range(p)]
    return solve_linear(A, b)


def eval_poly(xs: list[float], w: list[float]) -> list[float]:
    return [sum(w[k] * (x**k) for k in range(len(w))) for x in xs]


rng = random.Random(42)
noise_std = 0.25
xs_fixed = [-1.0 + 2.0 * i / 15 for i in range(16)]
x_grid = [-0.95 + 1.9 * i / 19 for i in range(20)]
f_true = [math.sin(math.pi * x) for x in x_grid]

datasets = [
    [math.sin(math.pi * x) + rng.gauss(0.0, noise_std) for x in xs_fixed]
    for _ in range(120)
]

for deg in [1, 3, 5, 9, 13]:
    preds = [eval_poly(x_grid, fit_poly(xs_fixed, ys, deg)) for ys in datasets]
    bias2 = mean((mean(p[j] for p in preds) - f_true[j]) ** 2 for j in range(len(x_grid)))
    var = mean(
        mean((p[j] - mean(q[j] for q in preds)) ** 2 for p in preds)
        for j in range(len(x_grid))
    )
    irr = noise_std**2
    print(f"deg={deg:<2}  bias^2={bias2:.4f}  var={var:.4f}  noise={irr:.4f}  total={bias2 + var + irr:.4f}")
```

输出：

```text
deg=1   bias^2=0.2043  var=0.0082  noise=0.0625  total=0.2750
deg=3   bias^2=0.0052  var=0.0143  noise=0.0625  total=0.0820
deg=5   bias^2=0.0001  var=0.0199  noise=0.0625  total=0.0825
deg=9   bias^2=0.0003  var=0.0415  noise=0.0625  total=0.1044
deg=13  bias^2=0.0075  var=1.0103  noise=0.0625  total=1.0803
```

1 阶直线的总误差几乎全部来自平方偏差（`0.2043`）；升到 3 阶与 5 阶时，平方偏差压低到接近零，总误差逼近不可约噪声下界 `0.0625`；继续升至 9 阶与 13 阶，方差从 `0.0143` 飙升至 `1.0103`，将总误差拉高十倍以上。

## 训练、验证、测试集与数据泄露边界

拟合模型参数与选择算法配置都需要读取数据，但同一份数据不能既当教练又当考官。工程上将数据划分为三类互不相交的角色：

| 数据划分 | 允许作出的决策 | 使用时机 | 常见误用 |
| :--- | :--- | :--- | :--- |
| **训练集（Train）** | 拟合模型权重、树分裂点、标准化均值方差、插补规则、词表 | 每次模型训练 | 混入验证/测试样本参与预处理 `fit` |
| **验证集（Validation）** | 选择算法族、特征子集、超参数、正则化强度、分类阈值、早停轮次 | 候选方案对比与调参期 | 方案过多时反复调优导致对验证集过拟合 |
| **测试集（Test）** | 对最终锁定方案的泛化误差给出无偏估计 | 全部决策结束后仅执行一次 | 看完测试分数后回头改特征或重新调阈值 |

只要某份数据的评估分数影响了模型结构、特征增删、超参数或阈值，它事实上就已经转变为验证集，无法再作为独立测试集报告最终成绩。

```mermaid
flowchart LR
    D["原始数据集"] --> S["按任务结构切分"]
    S --> TV["开发池 (训练 + 验证)"]
    S --> TE["封存测试集 (全程不可见)"]
    TV --> CV["K 折 / 分组 / 时序切分"]
    CV --> F["每折独立 fit 预处理与模型"]
    F --> SEL["汇总验证指标并锁定超参数"]
    SEL --> REFIT["用开发池全量重训最终模型"]
    REFIT --> EVAL["封存测试集单次评估"]
    TE --> EVAL
```

### 四类高频数据泄露及其排查

数据泄露指预测时刻本不可获取的信息，或验证/测试集的分布统计量，提前渗入了训练与特征工程流程，导致离线评估虚高、线上部署骤降：

1. **划分前全局预处理或特征筛选**：在切分训练/验证集之前对全表做标准化、缺失插补、目标编码或相关性特征筛选，把验证集的均值、极值乃至标签信息带入了训练集（流水线隔离规则见 [数据清洗与特征工程](../01-math-and-data/preprocessing.md)）。
2. **实体跨集污染**：同一用户、同一患者、同一台设备或同一场活动产生多条记录，若按行随机打乱，同一实体的高度相似样本会同时出现在训练与验证集，模型靠“记住实体 ID 特征”取得虚假高分。
3. **时间穿越与未来特征**：引入预测时刻之后才生成的字段（例如用“订单是否最终退款”预测“下单时是否欺诈”），或在时间序列多步预测中忽略窗口边界的标签重叠。
4. **测试集自适应过拟合**：在同一个测试集上迭代几十轮特征与模型架构，即使每次不直接用测试集训练，择优过程本身也会选出恰好契合测试集随机噪声的配置。

### 实测：划分前全局特征筛选制造的虚假高分

构造一个完全随机的噪声数据集（100 条样本、500 维标准正态特征、与特征完全独立的一半 0 一半 1 标签），真实可达到的泛化准确率理论值为 `0.50`。对比两种 5 折交叉验证写法：

```python
import math
import random
from statistics import mean


def abs_corr(xs: list[float], ys: list[int]) -> float:
    mx, my = mean(xs), mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return abs(num / den) if den else 0.0


def centroid_acc(
    X_tr: list[list[float]],
    y_tr: list[int],
    X_va: list[list[float]],
    y_va: list[int],
    cols: list[int],
) -> float:
    c0 = [mean(X_tr[i][c] for i in range(len(y_tr)) if y_tr[i] == 0) for c in cols]
    c1 = [mean(X_tr[i][c] for i in range(len(y_tr)) if y_tr[i] == 1) for c in cols]
    hits = 0
    for row, yt in zip(X_va, y_va):
        d0 = sum((row[c] - c0[k]) ** 2 for k, c in enumerate(cols))
        d1 = sum((row[c] - c1[k]) ** 2 for k, c in enumerate(cols))
        hits += int((1 if d1 < d0 else 0) == yt)
    return hits / len(y_va)


rng = random.Random(7)
n_samples, n_features, top_k = 100, 500, 10
X_noise = [[rng.gauss(0.0, 1.0) for _ in range(n_features)] for _ in range(n_samples)]
y_noise = [0] * 50 + [1] * 50
rng.shuffle(y_noise)

folds = [list(range(k, n_samples, 5)) for k in range(5)]

# 错误做法：先在全量数据上挑出与标签相关性最高的 10 列，再做 5 折交叉验证
global_rank = [(abs_corr([row[j] for row in X_noise], y_noise), j) for j in range(n_features)]
global_cols = [j for _, j in sorted(global_rank, reverse=True)[:top_k]]

leak_accs, clean_accs = [], []
for val_idx in folds:
    val_set = set(val_idx)
    tr_idx = [i for i in range(n_samples) if i not in val_set]
    X_tr, y_tr = [X_noise[i] for i in tr_idx], [y_noise[i] for i in tr_idx]
    X_va, y_va = [X_noise[i] for i in val_idx], [y_noise[i] for i in val_idx]

    leak_accs.append(centroid_acc(X_tr, y_tr, X_va, y_va, global_cols))

    # 正确做法：仅用当前训练折筛选特征
    fold_rank = [(abs_corr([row[j] for row in X_tr], y_tr), j) for j in range(n_features)]
    fold_cols = [j for _, j in sorted(fold_rank, reverse=True)[:top_k]]
    clean_accs.append(centroid_acc(X_tr, y_tr, X_va, y_va, fold_cols))

print(f"泄露流程（划分前全局选特征） 5 折均值准确率: {mean(leak_accs):.3f}")
print(f"合规流程（每折内部独立选特征） 5 折均值准确率: {mean(clean_accs):.3f}")
```

输出：

```text
泄露流程（划分前全局选特征） 5 折均值准确率: 0.780
合规流程（每折内部独立选特征） 5 折均值准确率: 0.530
```

明明特征与标签之间零信号，在 500 个随机列里用全量标签挑出“碰巧相关性最高”的 10 列后，5 折交叉验证依然给出了高达 `0.780` 的幻觉分数。只要把特征筛选严格放回每折内部，验证准确率立刻回落到接近 `0.50` 的真实随机水平。高维小样本场景（生物信息学、用户画像宽表、文本词袋）对这种泄露尤其敏感。

## 按数据生成结构选择划分与交叉验证策略

数据划分没有通用模板，核心原则只有一条：**离线划分方式必须复刻线上推理时“已知什么、预测什么”的边界**。

| 划分策略 | 适用场景 | 优点 | 局限与注意要点 |
| :--- | :--- | :--- | :--- |
| **单次留出（Hold-out）** | 样本量极大（十万至百万级以上）或单次训练昂贵（深度学习大模型） | 计算开销低，验证/测试样本数足以压窄估计方差 | 小数据集上对切分随机种子敏感，结果抖动大 |
| **K 折交叉验证（K-Fold）** | 中小规模独立同分布回归任务（常用 $K=5$ 或 $10$） | 每条样本都参与训练与验证一次，估计方差显著低于单次切分 | 训练成本扩大 $K$ 倍；折间训练集高度重叠，各折分数并非完全独立 |
| **留一法（LOOCV）** | 极小样本（$n < 50$）且模型支持快速重训（如岭回归闭式公式） | 每次训练集大小 $n-1$，估计偏差极小 | 计算量达 $n$ 次；训练集几乎全同导致交叉验证估计的方差反而偏高 |
| **分层 K 折（Stratified K-Fold）** | 分类任务，尤其是少数类占比低的类别不平衡场景 | 保证每一折的正负类或各类别比例与总体一致 | 仅适用于离散标签；连续回归需先分箱才能近似分层 |
| **分组 K 折（Group / StratifiedGroupKFold）** | 同一实体（用户、站点、文档、病人）对应多条观测，预测未见新实体 | 杜绝同实体跨集泄露，真实评估跨实体泛化 | 若个别大实体样本占比极高，各折样本量可能不均衡 |
| **时间序列滚动 / 扩展切分** | 观测存在时间依赖，用过去预测未来 | 严格保持时间单向性，并检验策略跨时段稳定性 | 不能打乱顺序；多步预测与滞后窗口需设置间隔期 `gap` |
| **嵌套交叉验证（Nested CV）** | 小样本下需要同时调优超参数并给出无偏泛化误差报告 | 外层估泛化、内层选超参，消除调参带来的乐观偏差 | 计算开销为 $K_{\text{out}} \times K_{\text{in}}$ 倍 |

### 时间序列滚动切分、窗口重叠与多轮汇总

对于按时间产生的业务数据，单次切分可能恰好落在平稳期或异常节假日，常见做法是在封存最终测试期之后，在历史开发期上构造多个预测起点：

- **扩展窗口（Expanding Window）**：训练起点固定在最早时刻，随轮次推进不断向后扩展训练终点（如第 1～4 周训、第 5～6 周验；第 1～6 周训、第 7～8 周验）。适合历史分布稳定、样本越多越好的场景。
- **滑动窗口（Sliding / Rolling Window）**：固定训练窗口长度，随验证起点同步右移（如始终只保留最近 4 周训练）。适合存在明显概念漂移、陈旧数据反而干扰拟合的场景。

构造多步预测的滑动窗口样本时，还需检查**目标帧重叠**与**隔离期（Gap / Purge）**。假设每个样本用连续 3 帧历史预测未来 2 帧目标：训练集最后一个样本起点为 `origin=3`（历史 `{1, 2, 3}`，目标 `{4, 5}`）。若验证集第一条从 `origin=4` 开始（历史 `{2, 3, 4}`，目标 `{5, 6}`），第 5 帧会同时成为训练目标与验证目标；直到 `origin=5` 目标才不再重叠，而要连历史帧与训练目标都完全隔离，起点需推后至 `origin=8`。如果线上是持续滚动推理，到第 5 帧时第 4、5 帧确已观测上报，使用 `origin=5` 合理；若离线实验要求训练与验证原始帧彻底不交叠，就必须显式留出足够大的 `gap`。

汇总多轮回放误差时，提前约定**按轮次等权（宏平均）**还是**按样本条数加权（微平均）**。例如第一轮 20 条样本 MAE 为 `2.0`，第二轮 80 条样本 MAE 为 `6.0`：按轮等权得 `(2.0 + 6.0) / 2 = 4.0`，回答“典型一轮上线的表现”；按条加权得 `(20 * 2.0 + 80 * 6.0) / 100 = 5.2`，回答“随机抽一条预测的期望误差”。

### 实测：分层 K 折与带隔离期的时间序列切分

```python
def stratified_kfold(labels: list[int], k: int) -> list[list[int]]:
    by_class: dict[int, list[int]] = {}
    for idx, y in enumerate(labels):
        by_class.setdefault(y, []).append(idx)
    folds: list[list[int]] = [[] for _ in range(k)]
    for cls_indices in by_class.values():
        for pos, idx in enumerate(cls_indices):
            folds[pos % k].append(idx)
    return [sorted(f) for f in folds]


def time_series_splits(
    n_total: int,
    init_train: int,
    val_size: int,
    gap: int = 0,
    window: int | None = None,
) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    splits = []
    train_end = init_train
    while train_end + gap + val_size <= n_total:
        train_start = 0 if window is None else max(0, train_end - window)
        tr = (train_start, train_end - 1)
        va = (train_end + gap, train_end + gap + val_size - 1)
        splits.append((tr, va))
        train_end += val_size
    return splits


# 100 条不平衡二分类标签（正类 10 条且呈分段聚集）
y_imb = [0] * 45 + [1] * 7 + [0] * 45 + [1] * 3
plain_folds = [list(range(i * 20, (i + 1) * 20)) for i in range(5)]
strat_folds = stratified_kfold(y_imb, 5)
print("顺序切分各折正类数:", [sum(y_imb[i] for i in f) for f in plain_folds])
print("分层切分各折正类数:", [sum(y_imb[i] for i in f) for f in strat_folds])
print("扩展窗口 (gap=2):", time_series_splits(20, init_train=8, val_size=3, gap=2))
print("滑动窗口 (w=6, gap=2):", time_series_splits(20, init_train=8, val_size=3, gap=2, window=6))
```

输出：

```text
顺序切分各折正类数: [0, 0, 7, 0, 3]
分层切分各折正类数: [2, 2, 2, 2, 2]
扩展窗口 (gap=2): [((0, 7), (10, 12)), ((0, 10), (13, 15)), ((0, 13), (16, 18))]
滑动窗口 (w=6, gap=2): [((2, 7), (10, 12)), ((5, 10), (13, 15)), ((8, 13), (16, 18))]
```

在不平衡数据上，顺序切分直接产生了 3 个完全没有正类的失效验证折（AUC、召回率与 F1 均无法定义），而分层切分保证每折稳定包含 2 个正样本。时间序列切分中，设置 `gap=2` 在每轮训练期末尾与验证期起点之间保留了 2 个隔离步（如 `(0, 7)` 跳过 `8, 9` 后验证 `(10, 12)`）。

## 模型诊断：学习曲线、验证曲线与早停

拿到一组不理想的验证分数后，盲目调参或堆数据往往南辕北辙。利用**学习曲线**（误差随训练样本量 $m$ 的变化）与**验证曲线**（误差随单个关键超参数的变化），可以快速定位改进方向。

| 诊断现象 | 核心成因 | 有效改进措施 | 低效或无效操作 |
| :--- | :--- | :--- | :--- |
| **训练误差高，验证误差高，两者已很接近** | 高偏差（欠拟合） | 增加特征表达、提升模型容量（更深网络/更大树深）、降低正则化强度、延长训练轮次或修正学习率 | 单纯继续扩充同分布训练样本量 |
| **训练误差极低，验证误差高，两者缺口大** | 高方差（过拟合） | 扩充训练数据与数据增强、增强 L1/L2 或 Dropout 正则化、降低模型复杂度、特征选择、启用早停 | 继续扩大模型参数规模而不加约束 |
| **训练误差低，同分布验证误差低，跨时段/跨站点测试误差骤升** | 分布偏移（Covariate / Concept Shift） | 检查时间与实体划分、排查数据泄露、改用滑动窗口定期重训、引入领域自适应特征 | 在原静态验证集上继续精调超参数 |

### 评估指标与任务目标对齐

交叉验证本身只提供“怎么切分”，具体优化哪个分数则取决于业务代价：

- **回归任务**：MAE 对应条件中位数、对极端异常点稳健；MSE / RMSE 对应条件均值、对大偏差施加平方级惩罚；$R^2$ 衡量相对常数均值基线的解释比例（详解见 [线性回归与正则化](regression.md) 与 [时间序列分析与预测](forecast.md)）。
- **分类任务**：类别极度不平衡时，总体准确率极具误导性（负类占 99% 时全猜负类即可得 99% 准确率），需结合混淆矩阵、精确率（Precision）、召回率（Recall）、$F_1$、ROC-AUC 与 PR-AUC 综合判断，并在验证集上调节分类决策阈值（详解见 [分类模型](classification.md)）。

### 早停（Early Stopping）的正则化机制

在梯度迭代训练（神经网络、GBDT）中，训练步数本身控制了模型的有效复杂度：初期模型优先拟合低频主信号，后期逐步记忆高频噪声。**早停**持续监控验证集损失，当指标连续 `patience` 轮改善幅度未超过 `min_delta` 时终止训练，并**回滚加载验证分数最优那一轮的参数权重**（而非终止时的最后一步权重）。

早停等价于在优化轨迹上对参数范数施加隐式 L2 约束。工程上应避免将早停验证集当作最终测试集，因为决定何时停止已经消耗了该验证集的信息。

## 超参数调优策略与工程实践

模型参数（如线性权重、卷积核）在训练中自动求得；**超参数**（如学习率、正则化系数 $\lambda$、树最大深度、批大小、Dropout 比例）控制学习过程本身，需要依靠验证集或交叉验证外层搜索。

| 搜索策略 | 搜索机制 | 优势 | 局限与适用范围 |
| :--- | :--- | :--- | :--- |
| **网格搜索（Grid Search）** | 遍历预定义候选值的笛卡尔积 | 实现直观、结果完全可复现、易于并行 | 维度灾难明显：5 个超参各取 5 档即需 3125 次训练；在不敏感维度上浪费大量算力 |
| **随机搜索（Random Search）** | 在连续或离散先验分布上独立随机采样 | 同等预算下对关键超参数覆盖的离散取值密度远高于网格；天然并行 | 不利用历史试验反馈，高维精细寻优后期效率不如代理模型 |
| **贝叶斯优化（TPE / GP）** | 根据已评估配置拟合代理模型，用采集函数平衡探索与利用 | 昂贵黑箱评估（如深度学习单次训练耗时数小时）下收敛最快 | 串行依赖较强（并行需异步策略）；超参数维度极高时代理模型拟合变慢 |
| **连续减半 / Hyperband** | 先以小资源（少 epoch / 子样本）广撒网，逐轮淘汰后半段并加倍资源 | 极大压缩深度学习与 GBDT 调参总算力 | 假设早期轮次排名与收敛后最终排名存在较强正相关 |

Bergstra 与 Bengio（2012）指出，大多数模型的验证性能仅对少数几个核心超参数高度敏感。在 2 维空间上用 9 次预算做 $3 \times 3$ 网格搜索时，每个维度只测到 3 个不同数值；而随机搜索在每个维度上都能测到 9 个互不相同的数值，命中高分区域的概率显著更高。

实用调参建议：

1. **按物理尺度选采样分布**：学习率、权重衰减、正则化系数等跨多个数量级的正数超参数，应在**对数均匀分布**（如 $10^{-5}$ 到 $10^{-1}$）上采样；树深、层数、Dropout 比例在线性或离散均匀分布上采样。
2. **由粗到细、先定基线**：先用默认配置和强基线（线性模型或默认 GBDT）跑通无泄露验证闭环，再按“学习率与优化器 → 模型容量 → 正则化强度”的顺序逐层收窄区间。
3. **关注批大小与学习率的耦合**：增大批大小会降低梯度估计方差，通常需同步上调学习率（如线性缩放或平方根缩放规则）并配合学习率预热（Warmup，见 [梯度下降与优化](../01-math-and-data/gradients.md)）。

### 现代 `scikit-learn>=1.4` 无泄露交叉验证与调参参考

下面示例展示如何将缺失填补、标准化与分类器封装进 `Pipeline`，配合 `StratifiedKFold` 与 `RandomizedSearchCV` 在对数尺度上搜索正则化强度，从机制上保证每一折的预处理都只读取训练折数据（需安装 `scikit-learn>=1.4` 与 `scipy`）：

```python
from scipy.stats import loguniform
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import RandomizedSearchCV, StratifiedKFold, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

# 1. 先封存最终测试集（分类任务启用 stratify）
# X_dev, X_test, y_dev, y_test = train_test_split(
#     X, y, test_size=0.2, stratify=y, random_state=42
# )

# 2. 将所有有状态预处理与模型组装为单条 Pipeline
pipe = Pipeline(
    steps=[
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(max_iter=1000)),
    ]
)

# 3. 对数均匀先验搜索逆正则化强度 C（C 越小正则越强）
param_dist = {
    "clf__C": loguniform(1e-3, 1e2),
}

cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
search = RandomizedSearchCV(
    estimator=pipe,
    param_distributions=param_dist,
    n_iter=20,
    scoring="average_precision",  # 类别不平衡场景优先使用 PR-AUC
    cv=cv,
    refit=True,  # 搜索结束后自动用最优超参在全部 X_dev 上重训
    random_state=42,
    n_jobs=-1,
)

# search.fit(X_dev, y_dev)
# test_score = search.score(X_test, y_test)
```

> 若数据按实体分组，将 `cv` 替换为 `StratifiedGroupKFold(n_splits=5)` 并在 `fit` 时传入 `groups=entity_ids`；若为时间序列，替换为 `TimeSeriesSplit(n_splits=5, gap=h)`，同时确保输入按时间戳严格递增排序。

## 习题

??? question "习题 1：识别两类隐蔽的数据泄露"

    分析下面两个实验方案离线分数虚高的原因，并给出正确的划分修正方案：

    1. 某医疗影像与基因联合分析任务共有 120 名患者、6000 个基因表达特征。团队先在全部 120 条样本上计算每个特征与患病标签的 t 检验 p 值，保留最显著的 30 个特征，随后在这 30 列上执行 5 折交叉验证，测得 AUC 为 0.91，但在新医院采集的独立队列上 AUC 跌至 0.54。
    2. 某传感器故障检测系统对 10 台风机各自采集了一段连续 24 小时信号，每台切成 60 个带 50% 重叠的滑动窗口（共 600 个窗口），随后随机打乱全部 600 个窗口按 80/20 切分训练与验证集。团队据此宣称模型对“新接入的未见风机”准确率达到 98%。

    ??? note "参考解答"

        1. **监督特征选择泄露**：在划分交叉验证折之前使用了全量 120 条样本的标签筛选特征，等价于让验证折标签提前参与了模型构建。高维特征中总存在仅凭随机性就与全量标签高度相关的列，导致交叉验证 AUC 严重虚高。
           **修正方案**：将特征筛选封装到交叉验证循环内部（例如 `scikit-learn` 的 `Pipeline` 中放入 `SelectKBest`），确保每一折仅使用该折的训练样本与训练标签挑选特征，再变换对应验证折；若还需同时调优特征数量 $k$ 与分类器超参数，应保留外部封存测试集或使用嵌套交叉验证。
        2. **双重泄露（实体跨集 + 窗口帧重叠）**：第一，随机切分让同一台风机的窗口同时落入训练与验证集，模型记住了该风机的固有底座噪声而非通用故障模式，无法证明对新风机有效；第二，相邻滑动窗口有 50% 的原始采样帧重叠，验证集直接包含训练集已见过的同一段物理波形。
           **修正方案**：评估未见新风机时必须按风机编号执行**分组切分**（如 10 台风机做留二组或 5 折 `GroupKFold`），确保每台风机的全部窗口完整归属同一侧，并在报告中同时列出风机台数与窗口总数。

??? question "习题 2：偏差-方差手算与滚动回放加权口径"

    1. 设某回归任务在固定测试点 $x_0$ 处的真实无噪函数值为 $f(x_0) = 10.0$，观测噪声方差 $\sigma^2 = 1.0$。在 4 份等概率独立训练集上训练同一算法，对 $x_0$ 给出的预测值分别为 `8.0, 9.0, 10.0, 9.0`。请计算该估计器在 $x_0$ 处的平方偏差、方差以及总期望平方误差。
    2. 某滚动预测模型经过三轮扩展窗口验证，三轮有效样本量分别为 `30, 50, 120`，对应轮次 MAE 分别为 `2.0, 4.0, 5.0`。分别计算按轮等权（宏平均）与按样本加权（微平均）的汇总 MAE，并说明两者回答的问题有何不同。

    ??? note "参考解答"

        1. 先求 4 次预测的平均预测值：

            $$
            \bar{f}(x_0) = \frac{8.0 + 9.0 + 10.0 + 9.0}{4} = 9.0
            $$

            - **平方偏差**：$\mathrm{Bias}^2 = (\bar{f}(x_0) - f(x_0))^2 = (9.0 - 10.0)^2 = 1.0$。
            - **方差**：$\mathrm{Var} = \frac{(8-9)^2 + (9-9)^2 + (10-9)^2 + (9-9)^2}{4} = \frac{1 + 0 + 1 + 0}{4} = 0.5$。
            - **总期望平方误差**：$\mathrm{MSE} = \mathrm{Bias}^2 + \mathrm{Var} + \sigma^2 = 1.0 + 0.5 + 1.0 = 2.5$。
        2. 两种汇总口径计算如下：

            - **按轮等权（宏平均）**：$\frac{2.0 + 4.0 + 5.0}{3} \approx 3.667$，赋予每个验证时段相同话语权，回答“随机挑一个上线周期时的平均表现”。
            - **按样本加权（微平均）**：总样本 $30 + 50 + 120 = 200$，加权 MAE 为 $\frac{30 \times 2.0 + 50 \times 4.0 + 120 \times 5.0}{200} = \frac{60 + 200 + 600}{200} = 4.300$，回答“所有预测记录合并后单条预测的期望误差”。方案对比前必须固定口径，避免因样本量变化扭曲胜负。

??? question "习题 3：纯标准库实现折内标准化 + 5 折交叉验证调参"

    使用纯 Python 3.14 标准库在带噪正弦函数 $y = \sin(\pi x) + \varepsilon$（$\sigma = 0.25$，固定随机种子 `2026`）上构造 20 条开发池样本（在 `[-1, 1]` 等距采样后打乱）与 40 条独立测试样本（在 `[-0.95, 0.95]` 等距采样），特征为 1 至 10 阶多项式基。在候选 L2 正则化强度 $\lambda \in \{10^{-6}, 10^{-4}, 10^{-3}, 10^{-2}, 10^{-1}, 1.0\}$ 中执行 5 折交叉验证（要求每折内部独立标准化特征，不发生预处理泄露），选出最优 $\lambda$ 后在全部开发池上重训，并输出各候选的 CV RMSE 与最终独立测试集 RMSE。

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


        def fit_ridge_std(X_tr: list[list[float]], y_tr: list[float], lam: float):
            n, d = len(y_tr), len(X_tr[0])
            mu = [mean(row[j] for row in X_tr) for j in range(d)]
            sd = [pstdev(row[j] for row in X_tr) or 1.0 for j in range(d)]
            Xs = [[(row[j] - mu[j]) / sd[j] for j in range(d)] for row in X_tr]
            yb = mean(y_tr)
            yc = [y - yb for y in y_tr]
            A = [
                [
                    sum(Xs[i][a] * Xs[i][b] for i in range(n)) / n
                    + (lam if a == b else 0.0)
                    for b in range(d)
                ]
                for a in range(d)
            ]
            rhs = [sum(Xs[i][a] * yc[i] for i in range(n)) / n for a in range(d)]
            return mu, sd, yb, solve_linear(A, rhs)


        def pred_ridge_std(X: list[list[float]], model) -> list[float]:
            mu, sd, yb, w = model
            return [
                yb + sum(w[j] * (row[j] - mu[j]) / sd[j] for j in range(len(w)))
                for row in X
            ]


        def rmse(y1: list[float], y2: list[float]) -> float:
            return math.sqrt(mean((a - b) ** 2 for a, b in zip(y1, y2)))


        rng = random.Random(2026)
        xs_pool = [-1.0 + 2.0 * i / 19 for i in range(20)]
        rng.shuffle(xs_pool)
        X_pool = [[x**k for k in range(1, 11)] for x in xs_pool]
        y_pool = [math.sin(math.pi * x) + rng.gauss(0.0, 0.25) for x in xs_pool]

        xs_test = [-0.95 + 1.9 * i / 39 for i in range(40)]
        X_test = [[x**k for k in range(1, 11)] for x in xs_test]
        y_test = [math.sin(math.pi * x) + rng.gauss(0.0, 0.25) for x in xs_test]

        candidates = [1e-6, 1e-4, 1e-3, 1e-2, 1e-1, 1.0]
        cv_scores = {}
        for lam in candidates:
            fold_rmses = []
            for f in range(5):
                va_idx = set(range(f, len(y_pool), 5))
                tr_idx = [i for i in range(len(y_pool)) if i not in va_idx]
                model = fit_ridge_std(
                    [X_pool[i] for i in tr_idx], [y_pool[i] for i in tr_idx], lam
                )
                preds = pred_ridge_std([X_pool[i] for i in va_idx], model)
                fold_rmses.append(rmse([y_pool[i] for i in va_idx], preds))
            cv_scores[lam] = mean(fold_rmses)
            print(f"lam={lam:<6g}  5-fold CV RMSE={cv_scores[lam]:.4f}")

        best_lam = min(cv_scores, key=cv_scores.get)
        final_model = fit_ridge_std(X_pool, y_pool, best_lam)
        test_err = rmse(y_test, pred_ridge_std(X_test, final_model))
        print(f"选中最优 lam={best_lam:g}，独立测试集 RMSE={test_err:.4f}")
        ```

        输出：

        ```text
        lam=1e-06   5-fold CV RMSE=1.7840
        lam=0.0001  5-fold CV RMSE=0.8280
        lam=0.001   5-fold CV RMSE=0.3688
        lam=0.01    5-fold CV RMSE=0.4444
        lam=0.1     5-fold CV RMSE=0.4980
        lam=1       5-fold CV RMSE=0.5705
        选中最优 lam=0.001，独立测试集 RMSE=0.3132
        ```

        随着 $\lambda$ 从过弱（`1e-6`，高方差过拟合，CV RMSE 高达 `1.7840`）增大到过强（`1.0`，高偏差欠拟合，CV RMSE 回升至 `0.5705`），交叉验证误差呈现典型的 U 形曲线，在 `lam=0.001` 取得谷底并在独立测试集上获得 `0.3132` 的泛化表现（接近噪声标准差 `0.25`）。

## 参考资料

- [ApXML：模型评估与衡量指标要点](https://apxml.com/zh/courses/basics-model-evaluation-metrics)
- [ApXML：深度学习中的模型正则化与优化](https://apxml.com/zh/courses/deep-learning-regularization-optimization)
- [scikit-learn User Guide: Cross-validation](https://scikit-learn.org/stable/modules/cross_validation.html)
- [Hastie, Tibshirani & Friedman (2009), *The Elements of Statistical Learning*](https://hastie.su.domains/ElemStatLearn/)
- [Bergstra & Bengio (2012), *Random Search for Hyper-Parameter Optimization*, JMLR](https://jmlr.org/papers/v13/bergstra12a.html)
- [Belkin, Hsu, Ma & Vishwanathan (2019), *Reconciling modern machine learning practice and the bias-variance trade-off*, PNAS](https://doi.org/10.1073/pnas.1903072116)
