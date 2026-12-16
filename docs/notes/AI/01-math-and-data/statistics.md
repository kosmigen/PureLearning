# 概率与信息论基础

本文整理机器学习与深度学习最常用的概率统计与信息论基础，涵盖条件概率与贝叶斯更新、随机变量与常用分布、极大似然估计（MLE）与最大后验估计（MAP）、熵/交叉熵与 KL 散度，以及抽样误差、置信区间与假设检验。文中可运行代码均基于 Python 3.14 标准库编写并实测验证；末尾附 `SciPy` 统计检验对照。

## 条件概率、独立性与贝叶斯定理

### 条件概率与全概率公式

设样本空间为 $\Omega$，事件 $A$ 与 $B$ 满足 $P(B) > 0$。在已知事件 $B$ 发生的条件下，事件 $A$ 发生的**条件概率**把样本空间收缩到 $B$ 内部：

$$
P(A \mid B) = \frac{P(A \cap B)}{P(B)}
$$

条件概率的两个方向并不相等：$P(A \mid B)$ 与 $P(B \mid A)$ 分子同为联合概率 $P(A \cap B)$，但分母分别是 $P(B)$ 和 $P(A)$。当且仅当 $P(A \cap B) = P(A)P(B)$（等价于 $P(A \mid B) = P(A)$）时，称 $A$ 与 $B$ 相互**独立**——知道其中一个事件发生，不会改变另一个事件的概率。在多特征场景下，更常用的是给定类别 $Y$ 时的**条件独立性**：$P(X_1, X_2 \mid Y) = P(X_1 \mid Y) P(X_2 \mid Y)$，这正是朴素贝叶斯分类器的核心假设。

若互斥完备的事件族 $\{H_1, H_2, \dots, H_k\}$ 划分了整个样本空间，则任何观测证据 $E$ 的边际概率可由**全概率公式**按不同假设加权求和：

$$
P(E) = \sum_{i=1}^{k} P(E \mid H_i)\, P(H_i)
$$

### 贝叶斯定理与低基率效应

将联合概率的两种展开 $P(H \cap E) = P(E \mid H)P(H) = P(H \mid E)P(E)$ 联立，即得**贝叶斯定理**：

$$
P(H \mid E) = \frac{P(E \mid H)\, P(H)}{P(E)} = \frac{P(E \mid H)\, P(H)}{P(E \mid H)P(H) + P(E \mid \neg H)P(\neg H)}
$$

式中的四个量构成概率推理的基本语言：

- **先验概率** $P(H)$：看到新证据前对假设成立的初始信念；
- **似然** $P(E \mid H)$：假设成立时观测到证据 $E$ 的可能性；
- **证据（边际似然）** $P(E)$：不限定假设时观测到 $E$ 的总概率，起到归一化分母的作用；
- **后验概率** $P(H \mid E)$：吸收证据 $E$ 后更新得到的条件概率。

```mermaid
flowchart LR
    Prior["先验 P(H)"] --> Joint["联合项 P(E 给定 H) * P(H)"]
    Lik["似然 P(E 给定 H)"] --> Joint
    Prior --> Ev["全概率证据 P(E)"]
    Lik --> Ev
    Alt["备择项 P(E 给定 非H) * P(非H)"] --> Ev
    Joint --> Post["后验 P(H 给定 E) = 联合项 / 证据"]
    Ev --> Post
```

在罕见事件检测（如疾病筛查、金融欺诈、系统罕见故障）中，忽略先验基率极易引发**低基率谬误**。假设某疾病在人群中的患病率仅 $P(D) = 0.01$，某检测手段的敏感度（真阳性率）为 $P(T \mid D) = 0.95$，假阳性率为 $P(T \mid \neg D) = 0.05$。即便检测呈阳性，由于健康人群基数高达 99%，5% 的误报贡献了 `0.0495` 的假阳性，远超 `0.0095` 的真阳性，首次阳性后的实际患病后验仅约 16.1%。但把该后验作为新一轮先验、再做一次条件独立的复检若仍为阳性，后验就会跃升至 78.5%。

下面用纯标准库演示单次与连续贝叶斯更新：

```python
def bayes_update(prior, sensitivity, false_positive_rate):
    evidence = sensitivity * prior + false_positive_rate * (1.0 - prior)
    return (sensitivity * prior) / evidence, evidence


p0 = 0.01   # 患病先验 1%
tpr = 0.95  # 敏感度 P(T|D)
fpr = 0.05  # 假阳性率 P(T|~D)

p1, ev1 = bayes_update(p0, tpr, fpr)
p2, ev2 = bayes_update(p1, tpr, fpr)  # 第二次条件独立检测仍为阳性
print(f"先验概率 P(D)         = {p0:.4f}")
print(f"首次阳性 P(T)={ev1:.4f} -> 后验 P(D|T1)      = {p1:.4f}")
print(f"二次阳性 P(T)={ev2:.4f} -> 后验 P(D|T1,T2)   = {p2:.4f}")
```

输出：

```text
先验概率 P(D)         = 0.0100
首次阳性 P(T)=0.0590 -> 后验 P(D|T1)      = 0.1610
二次阳性 P(T)=0.1949 -> 后验 P(D|T1,T2)   = 0.7848
```

## 随机变量、数字特征与常用分布

### 期望、方差、协方差与相关性

**随机变量** $X$ 是把随机试验结果映射到实数的函数，离散型由概率质量函数（PMF）$P(X = x)$ 描述，连续型由概率密度函数（PDF）$p(x)$ 描述（满足 $\int_{-\infty}^{+\infty} p(x)\,\mathrm{d}x = 1$）。

- **期望**（一阶矩，分布重心）：离散时 $\mathbb{E}[X] = \sum_x x P(X=x)$，连续时 $\mathbb{E}[X] = \int x p(x)\,\mathrm{d}x$。期望具有**线性性**：对任意常数 $a, b$ 与任意随机变量（**无须独立**），$\mathbb{E}[aX + bY] = a\mathbb{E}[X] + b\mathbb{E}[Y]$。
- **方差与标准差**（二阶中心矩，离散程度）：

$$
\operatorname{Var}(X) = \mathbb{E}\!\left[(X - \mathbb{E}[X])^2\right] = \mathbb{E}[X^2] - (\mathbb{E}[X])^2,
\qquad
\sigma_X = \sqrt{\operatorname{Var}(X)}
$$

标准差把量纲从“单位的平方”还原回原始单位。方差的缩放律是 $\operatorname{Var}(aX + b) = a^2 \operatorname{Var}(X)$；仅当 $X$ 与 $Y$ 不相关时才有 $\operatorname{Var}(X + Y) = \operatorname{Var}(X) + \operatorname{Var}(Y)$。

在有限样本 $\{x_1, \dots, x_n\}$ 上估计方差时，需区分**总体方差**（分母 $n$）与**样本方差**（分母 $n - 1$）：因为样本均值 $\bar{x}$ 是从这 $n$ 个数自身算出来的，各点到 $\bar{x}$ 的平方和系统性地小于到真实总体均值 $\mu$ 的平方和。除以 $n - 1$（Bessel 校正）才能得到总体方差 $\sigma^2$ 的无偏估计。

- **协方差与皮尔逊相关系数**：衡量两个变量的线性协同变化趋势：

$$
\operatorname{Cov}(X, Y) = \mathbb{E}\!\left[(X - \mu_X)(Y - \mu_Y)\right],
\qquad
\rho_{X, Y} = \frac{\operatorname{Cov}(X, Y)}{\sigma_X \sigma_Y} \in [-1, 1]
$$

相关系数有两条使用边界：第一，$\rho = 0$ 只表示无**线性**相关，不代表相互独立（例如 $Y = X^2$ 在对称分布下相关系数为 0，却完全函数相关）；第二，相关性不等于因果性，两变量高度正相关往往由共同的**混杂因子**驱动（如夏季气温同时推高冰淇淋销量与溺水事故数）。

### 常见概率分布及其建模角色

| 分布 | 类型 | 参数 | 均值 | 方差 | 机器学习常见建模对象 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 伯努利分布 $\operatorname{Bernoulli}(p)$ | 离散 | 成功概率 $p \in [0, 1]$ | $p$ | $p(1-p)$ | 单次二分类标签（点击、违约、垃圾邮件） |
| 二项分布 $\operatorname{Binomial}(n, p)$ | 离散 | 试验次数 $n$，概率 $p$ | $np$ | $np(1-p)$ | $n$ 次独立曝光中的总点击数、批次命中数 |
| 分类分布 $\operatorname{Categorical}(\mathbf{p})$ | 离散 | 类别概率向量 $\mathbf{p} \in \Delta^{C-1}$ | — | — | 多分类标签、语言模型下一个词元的 Softmax 输出 |
| 泊松分布 $\operatorname{Poisson}(\lambda)$ | 离散 | 单位时间到达率 $\lambda > 0$ | $\lambda$ | $\lambda$ | 单位时段内的请求数、故障数、路口通行计数 |
| 均匀分布 $\operatorname{Uniform}(a, b)$ | 连续 | 区间端点 $a < b$ | $\frac{a+b}{2}$ | $\frac{(b-a)^2}{12}$ | 权重初始化范围、无信息先验、随机采样起点 |
| 正态（高斯）分布 $\mathcal{N}(\mu, \sigma^2)$ | 连续 | 均值 $\mu$，方差 $\sigma^2$ | $\mu$ | $\sigma^2$ | 连续观测噪声、回归残差、权重先验、特征标准化目标 |
| 指数分布 $\operatorname{Exp}(\lambda)$ | 连续 | 失效率 $\lambda > 0$ | $\frac{1}{\lambda}$ | $\frac{1}{\lambda^2}$ | 泊松过程中相邻两次事件的时间间隔、设备寿命建模 |

## 极大似然估计（MLE）与最大后验估计（MAP）

### 从连乘似然到对数似然

假设观测到独立同分布（i.i.d.）样本 $\mathcal{D} = \{x_1, \dots, x_n\}$，它们由参数为 $\theta$ 的分布族 $p(x \mid \theta)$ 生成。**极大似然估计（MLE）**寻找使观测数据整体出现可能性最大的参数 $\hat{\theta}_{\text{MLE}}$：

$$
L(\theta) = \prod_{i=1}^{n} p(x_i \mid \theta),
\qquad
\ell(\theta) = \log L(\theta) = \sum_{i=1}^{n} \log p(x_i \mid \theta)
$$

$$
\hat{\theta}_{\text{MLE}} = \arg\max_{\theta} \ell(\theta) = \arg\min_{\theta} \left( -\sum_{i=1}^{n} \log p(x_i \mid \theta) \right)
$$

由于对数函数严格单调递增，最大化对数似然 $\ell(\theta)$（或最小化负对数似然 NLL）与最大化原始似然 $L(\theta)$ 拥有完全相同的极值点，但在数学与数值实现上带来三项决定性好处：

1. **避免浮点下溢**：数百个小于 1 的概率直接连乘很快跌破 IEEE 754 `float64` 最小正规数（约 `2.2e-308`）变成 `0.0`，取对数后变为累加，数值始终平稳；
2. **求导大幅简化**：乘积的导数需要展开乘积法则，和式的导数直接逐项相加，天然适配小批量随机梯度下降（Mini-batch SGD）；
3. **直接连接损失函数与信息论**：负对数似然直接导出回归与分类的标准损失函数。

下面用纯标准库展示总体/样本方差差异，以及 100 次伯努利试验中原始似然的量级崩塌与对数似然的极大值位置：

```python
import math
from statistics import mean, pstdev, pvariance, stdev, variance

samples = [18.2, 20.5, 19.8, 21.1, 20.4]
print(
    f"均值={mean(samples):.2f} | "
    f"总体方差={pvariance(samples):.4f} (std={pstdev(samples):.4f}) | "
    f"样本方差={variance(samples):.4f} (std={stdev(samples):.4f})"
)

# 100 次独立点击观测中有 32 次点击，解析 MLE 为 p_hat = 32 / 100 = 0.32
n_trials, n_pos = 100, 32
for p in (0.20, 0.32, 0.50):
    raw_lik = (p ** n_pos) * ((1.0 - p) ** (n_trials - n_pos))
    log_lik = n_pos * math.log(p) + (n_trials - n_pos) * math.log(1.0 - p)
    print(f"p={p:.2f} | 原始似然={raw_lik:.3e} | 对数似然={log_lik:.4f}")
```

输出：

```text
均值=20.00 | 总体方差=0.9800 (std=0.9899) | 样本方差=1.2250 (std=1.1068)
p=0.20 | 原始似然=1.104e-29 | 对数似然=-66.6758
p=0.32 | 原始似然=5.962e-28 | 对数似然=-62.6869
p=0.50 | 原始似然=7.889e-31 | 对数似然=-69.3147
```

仅 100 个样本时原始似然就已经掉到 `1e-28` 量级，若扩展到数万条训练样本会直接下溢为零；对数似然则清晰地在解析解 $\hat{p} = 0.32$ 处取得最大值 `-62.6869`。

### 损失函数与正则化的概率统一视角

机器学习中看似各异的损失函数和正则项，背后都对应特定的概率分布与先验假设：

| 模型假设 | 估计准则 | 等价优化目标 | 对应模型/方法 |
| :--- | :--- | :--- | :--- |
| $y \mid \mathbf{x} \sim \mathcal{N}(f_\theta(\mathbf{x}), \sigma^2)$ | MLE | 最小化均方误差 $\sum_i (y_i - \hat{y}_i)^2$ | 线性回归、均方误差回归网络 |
| $y \mid \mathbf{x} \sim \operatorname{Laplace}(f_\theta(\mathbf{x}), b)$ | MLE | 最小化平均绝对误差 $\sum_i \lvert y_i - \hat{y}_i \rvert$ | 对异常值更稳健的 $L_1$ 回归 |
| $y \mid \mathbf{x} \sim \operatorname{Bernoulli}(\sigma(f_\theta(\mathbf{x})))$ | MLE | 最小化二元交叉熵 $-\sum_i [y_i \log \hat{p}_i + (1-y_i)\log(1-\hat{p}_i)]$ | 逻辑回归、二分类网络 |
| $y \mid \mathbf{x} \sim \operatorname{Categorical}(\operatorname{softmax}(f_\theta(\mathbf{x})))$ | MLE | 最小化多类交叉熵 $-\sum_i \log \hat{p}_{i, y_i}$ | 多分类网络、自回归语言模型 |
| 高斯似然 + 参数高斯先验 $\theta \sim \mathcal{N}(0, \tau^2 I)$ | MAP | 最小化 $\text{MSE} + \lambda \lVert \theta \rVert_2^2$ | Ridge 回归、权重衰减（Weight Decay） |
| 高斯似然 + 参数拉普拉斯先验 $p(\theta) \propto \exp(-\frac{\lVert \theta \rVert_1}{b})$ | MAP | 最小化 $\text{MSE} + \lambda \lVert \theta \rVert_1$ | Lasso 稀疏回归 |

**最大后验估计（MAP）**把先验 $p(\theta)$ 并入优化目标：

$$
\hat{\theta}_{\text{MAP}} = \arg\max_{\theta} p(\theta \mid \mathcal{D}) = \arg\max_{\theta} \left[ \sum_{i=1}^{n} \log p(x_i \mid \theta) + \log p(\theta) \right]
$$

当样本量 $n \to \infty$ 时，数据对数似然项随 $n$ 线性增长，固定先验项 $\log p(\theta)$ 的相对影响逐渐消失，MAP 收敛于 MLE；当样本稀缺时，先验项充当正则化器，防止 MLE 把零计数或偶然波动推向极端值（例如只抛两次硬币都正面就估计 $p = 1.0$）。回归与分类的算法实现见 [回归](../02-machine-learning/regression.md) 与 [分类](../02-machine-learning/classification.md)。

## 信息论：熵、交叉熵与 KL 散度

信息论定量度量随机事件的不确定性以及两个概率分布之间的差异，是现代分类器、语言模型困惑度（Perplexity）与变分推断的基础工具。下文默认使用自然对数 $\ln$（单位为 nat；若改用 $\log_2$，单位为 bit，两者仅相差常数因子 $\ln 2$）。

### 自信息与香农熵

一个概率为 $p(x)$ 的事件发生时，所包含的**自信息**定义为 $I(x) = -\log p(x)$：越罕见的事件，发生时带来的意外程度越高；必然事件 $p(x)=1$ 的自信息为 `0`。

离散分布 $P$ 的**香农熵**（Entropy）是自信息的期望，刻画从 $P$ 中抽样时的平均不确定性（也是无损编码平均长度的理论下界）：

$$
H(P) = -\sum_{x} P(x) \log P(x) \ge 0
$$

约定 $0 \log 0 = 0$。当分布集中在单一结果（确定事件）时，熵取最小值 `0`；当分布为 $K$ 个结果的均匀分布时，熵达到最大值 $\log K$。

### 交叉熵与 KL 散度

若真实数据服从分布 $P$，而模型用预测分布 $Q$ 去近似 $P$（编码时按 $Q$ 分配码长 $-\log Q(x)$），则平均所需编码长度称为**交叉熵**（Cross-Entropy）：

$$
H(P, Q) = -\sum_{x} P(x) \log Q(x)
$$

交叉熵超出真实分布固有熵 $H(P)$ 的“额外代价”，正是**KL 散度**（Kullback-Leibler Divergence，又称相对熵）：

$$
D_{\text{KL}}(P \| Q) = \sum_{x} P(x) \log \frac{P(x)}{Q(x)} = H(P, Q) - H(P)
$$

由 Jensen 不等式可证（Gibbs 不等式）：对任意分布 $P, Q$，恒有 $D_{\text{KL}}(P \| Q) \ge 0$，且等号成立当且仅当 $P = Q$ 处处相等。

这就解释了为什么训练分类模型和大语言模型时直接最小化交叉熵 $H(P, Q_\theta)$：因为真实分布的熵 $H(P)$ 是与模型参数 $\theta$ 无关的常数，**最小化交叉熵等价于最小化预测分布 $Q_\theta$ 到真实分布 $P$ 的 KL 散度**（同时也等价于最大化对数似然）。语言模型评估中的困惑度定义为 $\text{PPL} = \exp(H(P, Q))$，直观表示模型在每个词元位置上等效面临多少个等概率候选词。

### KL 散度的非对称性与 JS 散度

KL 散度**不是对称的距离度量**：一般而言 $D_{\text{KL}}(P \| Q) \neq D_{\text{KL}}(Q \| P)$。这种非对称性在实际建模中有重要工程后果：

- **前向 KL（Forward KL）$D_{\text{KL}}(P \| Q)$**：权重落在真实分布 $P(x)$ 上。只要某处 $P(x) > 0$ 而模型给出 $Q(x) \to 0$，惩罚项 $P(x)\log(P(x)/Q(x)) \to +\infty$。因此最小化前向 KL 会迫使模型 $Q$ 覆盖真实分布的所有高概率区域（**Mean-seeking / 覆盖模式**），极大似然训练与知识蒸馏默认优化这一方向。
- **反向 KL（Reverse KL）$D_{\text{KL}}(Q \| P)$**：权重落在模型分布 $Q(x)$ 上。只要某处 $P(x) \approx 0$，模型把概率 $Q(x)$ 放到那里就会遭到重罚；反过来，若 $P$ 有多个峰值，$Q$ 可以把概率集中在其中一个峰而忽略其余峰（**Mode-seeking / 锁峰模式**）。变分推断（VI）以及大语言模型 RLHF 中约束新策略不偏离参考策略的 KL 惩罚常使用反向 KL。
- **JS 散度（Jensen-Shannon Divergence）**：引入中点分布 $M = \frac{1}{2}(P + Q)$，定义为：

$$
D_{\text{JS}}(P \| Q) = \frac{1}{2} D_{\text{KL}}(P \| M) + \frac{1}{2} D_{\text{KL}}(Q \| M)
$$

JS 散度对称且有界（以自然对数为底时落在 $[0, \ln 2]$），常用于衡量两个经验分布的对称漂移程度。

下面用纯标准库验证恒等式 $H(P, Q) = H(P) + D_{\text{KL}}(P \| Q)$，并对比“贴近真实分布”与“过度自信偏离”在交叉熵和正/反向 KL 上的差异：

```python
import math


def entropy(p):
    return -sum(pi * math.log(pi) for pi in p if pi > 0.0)


def cross_entropy(p, q):
    return -sum(pi * math.log(qi) for pi, qi in zip(p, q, strict=True) if pi > 0.0)


def kl_div(p, q):
    return sum(pi * math.log(pi / qi) for pi, qi in zip(p, q, strict=True) if pi > 0.0)


def js_div(p, q):
    m = [0.5 * (pi + qi) for pi, qi in zip(p, q, strict=True)]
    return 0.5 * kl_div(p, m) + 0.5 * kl_div(q, m)


P = [0.70, 0.20, 0.10]
Q_good = [0.65, 0.25, 0.10]
Q_overconf_wrong = [0.05, 0.85, 0.10]

h_p = entropy(P)
for name, Q in [("贴近真实分布 Q_good", Q_good), ("过度自信偏离 Q_bad", Q_overconf_wrong)]:
    ce = cross_entropy(P, Q)
    kl_pq = kl_div(P, Q)
    kl_qp = kl_div(Q, P)
    js = js_div(P, Q)
    print(
        f"{name} | H(P)={h_p:.4f}, H(P,Q)={ce:.4f}, "
        f"KL(P||Q)={kl_pq:.4f}, KL(Q||P)={kl_qp:.4f}, JS={js:.4f}"
    )
```

输出：

```text
贴近真实分布 Q_good | H(P)=0.8018, H(P,Q)=0.8091, KL(P||Q)=0.0072, KL(Q||P)=0.0076, JS=0.0019
过度自信偏离 Q_bad | H(P)=0.8018, H(P,Q)=2.3598, KL(P||Q)=1.5580, KL(Q||P)=1.0979, JS=0.2764
```

两组结果清晰验证了 `H(P) + KL(P||Q) = H(P, Q)`（如 `0.8018 + 1.5580 = 2.3598`），同时也看到：当 `Q_bad` 给真实高概率类别（`0.70`）只分配了 `0.05` 时，前向 KL（`1.5580`）明显高于反向 KL（`1.0979`），对“漏掉真实主峰”施加了更严厉的梯度惩罚。

## 抽样推断、置信区间与假设检验

离线测试集或线上 A/B 实验只是总体的一个有限抽样。新模型在测试集上比基线高出 0.4 个百分点，是真实提升还是抽样起伏？回答这类问题依赖推断统计。

### 中心极限定理与置信区间

设总体均值为 $\mu$、有限方差为 $\sigma^2$。无论总体本身是否服从正态分布，只要从总体中独立抽取容量为 $n$ 的样本，样本均值 $\bar{X}_n = \frac{1}{n}\sum_{i=1}^n X_i$ 的抽样分布随 $n$ 增大趋近于正态分布 $\mathcal{N}(\mu, \sigma^2 / n)$。这就是**中心极限定理（CLT）**。

样本均值的标准差称为**标准误**（Standard Error）：

$$
\operatorname{SE}(\bar{X}) = \frac{s}{\sqrt{n}}
$$

标准误按 $1/\sqrt{n}$ 缩小——想把估计不确定度减半，需要把独立样本量扩大到原来的 **4 倍**。大样本下总体均值的 95% 置信区间近似为 $\bar{x} \pm 1.96 \cdot \operatorname{SE}$（小样本正态总体改用 $t_{n-1, 0.975}$ 分位数）。准确解读是：按同一抽样流程反复构造置信区间，长期约有 95% 的区间会覆盖真实参数 $\mu$；它**不等于**“真实参数有 95% 的概率落在这个已算出的固定区间内”。

### 假设检验的核心框架与两类错误

假设检验通过反证思路评估观测差异是否能仅用随机波动解释：

1. 设定**零假设** $H_0$（通常代表“无差异/无提升”，如 $\mu_A = \mu_B$）与**备择假设** $H_1$（如 $\mu_A \neq \mu_B$）；
2. 在收集数据前锁定显著性水平 $\alpha$（常见 `0.05` 或 `0.01`）；
3. 计算检验统计量与 **$p$ 值**：**在 $H_0$ 成立的前提下，观测到当前结果或更极端结果的概率**；
4. 若 $p < \alpha$，拒绝 $H_0$（称结果在 $\alpha$ 水平下统计显著）；否则保留 $H_0$（“未发现足够证据拒绝”，而非“证明 $H_0$ 成立”）。

| 真实世界 \ 检验决策 | 保留 $H_0$（判无差异） | 拒绝 $H_0$（判有差异） |
| :--- | :--- | :--- |
| $H_0$ 为真（实际无提升） | 正确保留（概率 $1 - \alpha$） | **第一类错误 / 假阳性**（概率 $\alpha$，误上线无效改动） |
| $H_1$ 为真（实际有提升） | **第二类错误 / 假阴性**（概率 $\beta$，错失真实收益） | 正确检出（概率 $1 - \beta$，称为**统计功效 Power**） |

### 常见检验选型与模型对比的配对设计

| 检验方法 | 数据类型与前提 | 机器学习典型场景 |
| :--- | :--- | :--- |
| Welch 双样本 $t$ 检验 | 两组独立连续样本，允许方差不等 | 线上 A/B 流量分桶对比人均耗时或客单价 |
| 配对 $t$ 检验 | 同一批受试/样本上成对测量的差值 | 离线测试集上比较模型 A 与模型 B 的逐样本误差差 |
| 卡方检验（$\chi^2$） | 离散频数/列联表 | 检验点击率差异、特征与类别独立性、分布拟合优度 |
| 单因素方差分析（ANOVA） | 3 组及以上独立连续均值比较 | 一次比较多种超参数或策略组均值是否不全相等 |
| 置换检验 / Bootstrap | 非参数，无须正态分布假设 | F1、AUC、分位数等复杂指标的显著性与置信区间估计 |

离线比较两个模型时，**配对检验**远优于把两组分数当成独立样本做双样本检验：同一测试集里本来就存在“简单样本”和“困难样本”，两者在不同样本间的自然波动很大；把它们逐样本做差 $d_i = e_A^{(i)} - e_B^{(i)}$ 能够抵消样本自身难度带来的方差，把统计功效显著提高。

但使用配对检验或 Bootstrap 时必须核查**独立性单位**：例如连续 12 个五分钟交通读数可能属于同一次拥堵事件，若把 12 个高度自相关的读数当成 12 个独立样本代入 $\sqrt{n}$，会严重低估标准误、制造虚假的极小 $p$ 值。此时应先按独立事件汇总误差，或使用**分块 Bootstrap**（Block Bootstrap）按完整时间块或完整用户实体重采样。

下面用纯标准库在 12 个独立评估任务上演示配对 $t$ 统计量与精确配对符号置换检验（遍历全部 $2^{12} = 4096$ 种正负号翻转，零分布近似假设）：

```python
import itertools
import math
from statistics import mean, stdev

# 12 个独立测试事件上模型 A 与模型 B 的绝对误差（越低越好）
err_a = [4.2, 3.8, 5.1, 2.9, 6.0, 4.5, 3.3, 5.4, 4.0, 3.7, 4.8, 5.1]
err_b = [3.6, 3.5, 4.4, 3.1, 5.2, 4.1, 3.0, 4.8, 3.9, 3.2, 4.3, 4.5]
diffs = [a - b for a, b in zip(err_a, err_b, strict=True)]  # >0 表示 B 误差更低

n = len(diffs)
mean_diff = mean(diffs)
se_diff = stdev(diffs) / math.sqrt(n)
t_stat = mean_diff / se_diff

# 精确双侧配对符号置换检验：在 H0 下每个差值的正负号等可能翻转
extreme = 0
total = 0
for signs in itertools.product((-1, 1), repeat=n):
    total += 1
    perm_mean = sum(s * d for s, d in zip(signs, diffs, strict=True)) / n
    if abs(perm_mean) >= abs(mean_diff) - 1e-12:
        extreme += 1

print(f"均值差(A-B)={mean_diff:.4f}, 标准误 SE={se_diff:.4f}, 配对 t={t_stat:.4f}")
print(f"精确配对符号置换检验 ({extreme}/{total}) 双侧 p 值 = {extreme / total:.4f}")
```

输出：

```text
均值差(A-B)=0.4333, 标准误 SE=0.0801, 配对 t=5.4107
精确配对符号置换检验 (6/4096) 双侧 p 值 = 0.0015
```

### 统计检验的三项工程误区

1. **把 $p$ 值误解为“零假设为真的概率”**：$p = 0.03$ 只说明“若两模型真无差异，看到至少这么大差值的概率是 3%”，而不是“模型 B 只有 3% 概率没提升”。
2. **多重比较与偷看数据（p-hacking）**：同时上线 20 个毫无效果的策略并在 $\alpha = 0.05$ 下逐个检验，至少出现一个假阳性显著结果的概率高达 $1 - 0.95^{20} \approx 64.2\%$；边跑实验边每天看一眼 $p$ 值、刚跌破 `0.05` 就提前停表，同样会成倍放大假阳性率。同时做 $m$ 次检验时需采用 Bonferroni 校正（阈值收紧为 $\alpha / m$）或 Benjamini-Hochberg（FDR）控制，并在实验前锁定样本量。
3. **混淆统计显著与实际收益**：在千万级流量的 A/B 实验里，哪怕点击率只提升 `0.002%`，标准误极小也会算出 $p < 10^{-6}$；但是否上线取决于效应量（Effect Size）与置信区间下界能否覆盖模型推理延时和研发维护成本。

在生产分析中可直接调用 `SciPy`（需安装 `scipy`）的标准检验接口：

```python
# 需要依赖：scipy
from scipy import stats

# 1. 独立双样本 Welch t 检验（不要求两组方差相等）
# res = stats.ttest_ind(group_a, group_b, equal_var=False)

# 2. 同测试集模型对比的配对 t 检验
# res = stats.ttest_rel(err_a, err_b)

# 3. 离散列联表卡方独立性检验
# chi2, p_val, dof, expected = stats.chi2_contingency([[60, 40], [45, 55]])
```

> 概率建模与损失函数的优化求解见 [梯度下降与优化](gradients.md) 和 [分类](../02-machine-learning/classification.md)；实验评估协议与大模型评测见 [模型选择与验证](../02-machine-learning/validation.md) 和 [大模型评估](../04-llm-and-alignment/evaluation.md)。

## 习题

??? question "习题 1：低基率风控告警的后验精准率变化"

    某支付风控场景中，真实欺诈交易占全部交易的先验比例为 $0.5\%$（$P(F) = 0.005$）。当前风控模型在设定阈值下的召回率（真阳性率）为 $90\%$（$P(A \mid F) = 0.90$），对正常交易的误报率（假阳性率）为 $2\%$（$P(A \mid \neg F) = 0.02$）。

    1. 当系统发出一条欺诈告警 $A$ 时，这笔交易确实是欺诈的后验概率 $P(F \mid A)$（即业务上的告警精准率 Precision）是多少？
    2. 如果运营方为避免漏损放宽规则，导致误报率从 $2\%$ 上升到 $5\%$（召回率仍保持 $90\%$），告警精准率会跌到多少？请简述这对人工审核团队意味着什么。

    ??? note "参考解答"

        1. 先由全概率公式计算告警总概率 $P(A)$：

            $$
            P(A) = 0.90 \times 0.005 + 0.02 \times 0.995 = 0.0045 + 0.0199 = 0.0244
            $$

            代入贝叶斯公式得告警精准率：

            $$
            P(F \mid A) = \frac{0.0045}{0.0244} \approx 18.44\%
            $$

        2. 误报率升至 $5\%$ 后：

            $$
            P(A) = 0.90 \times 0.005 + 0.05 \times 0.995 = 0.0045 + 0.04975 = 0.05425
            $$

            $$
            P(F \mid A) = \frac{0.0045}{0.05425} \approx 8.29\%
            $$

            这意味着告警总量膨胀到原来的 $2.22$ 倍，而审核队列里超过 $91.7\%$ 的工单都是正常用户被误拦；在极低基率任务中，控制假阳性率往往比把召回率从 90% 提到 92% 更直接影响可用性。

??? question "习题 2：交叉熵、KL 散度与标签平滑的理论下界"

    在三分类任务中，某样本的硬标签分布为 one-hot 向量 $P = (1, 0, 0)$。模型 1 输出概率 $Q_1 = (0.70, 0.20, 0.10)$，模型 2 输出概率 $Q_2 = (0.01, 0.50, 0.49)$。以自然对数 $\ln$ 为底：

    1. 分别计算两模型的交叉熵 $H(P, Q_1)$、$H(P, Q_2)$ 以及 KL 散度 $D_{\text{KL}}(P \| Q_1)$、$D_{\text{KL}}(P \| Q_2)$；
    2. 若训练时启用标签平滑（Label Smoothing），将目标分布改为 $P_{\text{smooth}} = (0.90, 0.05, 0.05)$，此时交叉熵损失 $H(P_{\text{smooth}}, Q)$ 的理论最小值是多少？为什么不再是 `0`？

    ??? note "参考解答"

        1. 因为 $P = (1, 0, 0)$ 仅第一项非零，真实分布的香农熵 $H(P) = -1 \cdot \ln 1 = 0$，所以交叉熵与 KL 散度在数值上严格相等：

            $$
            H(P, Q_1) = D_{\text{KL}}(P \| Q_1) = -\ln(0.70) \approx 0.3567
            $$

            $$
            H(P, Q_2) = D_{\text{KL}}(P \| Q_2) = -\ln(0.01) \approx 4.6052
            $$

            模型 2 对真实类别只给了 1% 概率，对数惩罚陡增至模型 1 的近 13 倍。

        2. 由 $H(P_{\text{smooth}}, Q) = H(P_{\text{smooth}}) + D_{\text{KL}}(P_{\text{smooth}} \| Q)$ 且 $D_{\text{KL}} \ge 0$，当且仅当 $Q = P_{\text{smooth}}$ 时取得理论最小值，等于目标分布自身的香农熵：

            $$
            H(P_{\text{smooth}}) = -(0.90 \ln 0.90 + 2 \times 0.05 \ln 0.05) \approx 0.3944
            $$

            因此启用标签平滑后，训练损失无法降到 `0`，但可以抑制 logits 无限制增大，从而改善模型概率校准与泛化能力。

??? question "习题 3：用标准库实现带拉普拉斯平滑的对数空间朴素贝叶斯"

    多项式朴素贝叶斯文本分类器容易遇到两类工程故障：测试文本中出现训练时某类别未见过的词会导致概率连乘归零；长文档中大量词概率连乘会导致浮点下溢。请用纯 Python 3.14 标准库实现 `train_nb(docs, alpha=1.0)` 和 `predict_nb_proba(model, words)`：

    1. 在词条件概率估计中使用拉普拉斯平滑 $P(w \mid c) = \frac{\text{count}(w, c) + \alpha}{N_c + \alpha |V|}$；
    2. 在对数空间累加先验与词似然，并用 Log-Sum-Exp 技巧数值稳定地还原归一化后验概率；
    3. 在小型 `spam` / `ham` 示例语料上测试 `["free", "project", "click"]` 与 `["meeting", "notes", "free"]` 的预测概率。

    ??? note "参考解答"

        ```python
        import math
        from collections import Counter

        train_docs = [
            ("spam", ["free", "prize", "win", "click"]),
            ("spam", ["free", "offer", "click", "now"]),
            ("ham",  ["meeting", "schedule", "project", "update"]),
            ("ham",  ["project", "review", "meeting", "notes"]),
            ("ham",  ["lunch", "schedule", "today"]),
        ]


        def train_nb(docs, alpha=1.0):
            class_doc_counts = Counter()
            class_word_counts = {}
            class_total_words = Counter()
            vocab = set()
            for label, words in docs:
                class_doc_counts[label] += 1
                class_word_counts.setdefault(label, Counter())
                for w in words:
                    class_word_counts[label][w] += 1
                    class_total_words[label] += 1
                    vocab.add(w)
            return {
                "total_docs": len(docs),
                "class_doc_counts": class_doc_counts,
                "class_word_counts": class_word_counts,
                "class_total_words": class_total_words,
                "vocab": vocab,
                "alpha": alpha,
            }


        def predict_nb_proba(model, words):
            V = len(model["vocab"])
            alpha = model["alpha"]
            log_scores = {}
            for label, doc_cnt in model["class_doc_counts"].items():
                log_p = math.log(doc_cnt / model["total_docs"])
                denom = model["class_total_words"][label] + alpha * V
                wc = model["class_word_counts"][label]
                for w in words:
                    log_p += math.log((wc[w] + alpha) / denom)
                log_scores[label] = log_p
            max_log = max(log_scores.values())
            exps = {k: math.exp(v - max_log) for k, v in log_scores.items()}
            total = sum(exps.values())
            probs = {k: exps[k] / total for k in log_scores}
            return log_scores, probs


        model = train_nb(train_docs, alpha=1.0)
        for query in (["free", "project", "click"], ["meeting", "notes", "free"]):
            scores, probs = predict_nb_proba(model, query)
            fmt_scores = {k: round(v, 3) for k, v in scores.items()}
            fmt_probs = {k: round(v, 4) for k, v in probs.items()}
            print(f"查询={query} | 对数得分={fmt_scores} | 后验概率={fmt_probs}")
        ```

        输出：

        ```text
        查询=['free', 'project', 'click'] | 对数得分={'spam': -7.992, 'ham': -9.069} | 后验概率={'spam': 0.7459, 'ham': 0.2541}
        查询=['meeting', 'notes', 'free'] | 对数得分={'spam': -9.091, 'ham': -8.376} | 后验概率={'spam': 0.3285, 'ham': 0.6715}
        ```

## 参考资料

- [ApXML 中文课程：机器学习的概率与统计要点](https://apxml.com/zh/courses/probability-statistics-essentials-ml)
- [ApXML：贝叶斯定理讲解](https://apxml.com/zh/courses/probability-statistics-essentials-ml/chapter-1-probability-foundations-revisited/bayes-theorem-explained)
- [MIT 6.041SC Probabilistic Systems Analysis and Applied Probability](https://ocw.mit.edu/courses/6-041sc-probabilistic-systems-analysis-and-applied-probability-fall-2013/)
- [SciPy 官方文档：Statistical functions (`scipy.stats`)](https://docs.scipy.org/doc/scipy/reference/stats.html)
- [Probabilistic Machine Learning: An Introduction (Kevin P. Murphy)](https://probml.github.io/pml-book/book1.html)
