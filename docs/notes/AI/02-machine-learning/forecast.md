# 时间序列分析与预测

本文整理时间序列建模与预测的完整链路：时间序列的组成与分解、平稳性定义与差分变换、ACF/PACF 相关结构识别、AR/MA/ARMA/ARIMA/SARIMA 统计模型与信息准则选阶、滞后特征表格化与滚动窗口评估协议、MAE/RMSE/MAPE/sMAPE/MASE 指标陷阱，以及单步与多步预测中的防未来泄露核查。纯标准库示例均在 Python 3.14 下可直接运行，文末附现代 `statsmodels>=0.14` 建模参考。

## 时间序列的结构与分解

与假设样本独立同分布的普通表格数据不同，时间序列按时间索引 $t = 1, 2, \dots, T$ 严格排序，相邻观测之间普遍存在时间依赖（自相关）。任意随机打乱行序会破坏序列动态，且预测任务必须遵守时间因果边界。

工程分析通常将观测序列 $y_t$ 拆解为四个组成部分：

- **趋势（Trend, $T_t$）**：序列在较长跨度上的持续上升、下降或平缓转向。
- **季节性（Seasonality, $S_t$）**：具有固定已知周期 $m$ 的规律波动（例如按小时采样的日周期 $m=24$、按天采样的周周期 $m=7$、按月采样的年周期 $m=12$、按季度采样的 $m=4$）。
- **周期波动（Cyclicality）**：跨度更长、周期长度不固定的宏观起伏（如经济周期），在短历史窗口中往往与趋势合并处理。
- **不规则残差（Residual, $R_t$）**：剥离趋势与季节性后的随机扰动与突发冲击。

### 加法分解与乘法分解

| 分解模型 | 数学形式 | 适用特征 | 处理提示 |
| :--- | :--- | :--- | :--- |
| **加法分解** | $y_t = T_t + S_t + R_t$ | 季节波动的绝对幅度不随趋势水平高低变化 | 直接估计中心移动平均趋势与各季节平均偏差 |
| **乘法分解** | $y_t = T_t \times S_t \times R_t$ | 季节振幅随整体水平同步放大（如逐年增长的电商大促峰值） | 要求 $y_t > 0$；对原序列取对数 $\ln y_t = \ln T_t + \ln S_t + \ln R_t$ 可转为加法分解 |

经典移动平均分解实现简洁，但两端各损失 $\lfloor m/2 \rfloor$ 个趋势估计点，且假定季节因子长期不变、对局部异常值敏感。生产环境处理长序列或季节模式缓慢演变的数据时，通常改用基于局部加权回归的 **STL 分解**（Seasonal-Trend decomposition using LOESS），支持稳健权重抗离群点与随时间缓变的季节项。

### 纯标准库实现经典加法分解（m = 4）

对于偶数周期 $m=4$，简单 4 期移动平均的中心落在半整数时刻，需要再做一次 2 期平均对齐回整数时刻 $t$，即 **$2 \times 4$ 中心移动平均**：

$$
\hat{T}_t = \frac{1}{8}y_{t-2} + \frac{1}{4}y_{t-1} + \frac{1}{4}y_t + \frac{1}{4}y_{t+1} + \frac{1}{8}y_{t+2}
$$

下面在带线性趋势、季度季节项与随机噪声的 20 期序列上还原季节因子并计算残差标准差：

```python
import random
from statistics import mean, pstdev

rng = random.Random(11)
m = 4
true_season = [-4.0, 2.0, 5.0, -3.0]
n = 20
series = [
    10.0 + 1.5 * t + true_season[t % m] + rng.gauss(0.0, 0.4)
    for t in range(n)
]

# 偶数周期 m=4 使用 2x4 中心移动平均对齐整数时刻 t
trend: list[float | None] = [None] * n
for t in range(2, n - 2):
    trend[t] = (
        0.5 * series[t - 2]
        + series[t - 1]
        + series[t]
        + series[t + 1]
        + 0.5 * series[t + 2]
    ) / 4.0

buckets: list[list[float]] = [[] for _ in range(m)]
for t, tr in enumerate(trend):
    if tr is not None:
        buckets[t % m].append(series[t] - tr)

raw_season = [mean(b) for b in buckets]
season_shift = mean(raw_season)
est_season = [s - season_shift for s in raw_season]
residuals = [
    series[t] - trend[t] - est_season[t % m]
    for t in range(n)
    if trend[t] is not None
]

print("真实季节因子:", [round(v, 2) for v in true_season])
print("估计季节因子:", [round(v, 2) for v in est_season])
print(f"残差均值={mean(residuals):.3f}，残差标准差={pstdev(residuals):.3f}")
```

输出：

```text
真实季节因子: [-4.0, 2.0, 5.0, -3.0]
估计季节因子: [-3.94, 1.87, 5.12, -3.05]
残差均值=0.024，残差标准差=0.355
```

经典分解将中心化后的季节因子还原到与真值非常接近的水平，残差均值接近 0、标准差接近设定的噪声水平 `0.4`。注意：**全局中心移动平均同时使用了 $y_{t+1}, y_{t+2}$ 等未来观测**，只能用于历史探索性分析或在训练窗口内部做离线诊断，禁止直接作为在线预测输入特征。

## 平稳性、差分与单位根检验

多数经典统计预测模型（AR、MA、ARMA）都要求序列满足**弱平稳（协方差平稳）**条件：

1. **均值恒定**：对任意 $t$，$\mathbb{E}[y_t] = \mu$ 不随时间漂移；
2. **方差恒定**：对任意 $t$，$\operatorname{Var}(y_t) = \sigma^2 < \infty$ 不随时间发散或周期性暴涨；
3. **自协方差仅依赖滞后阶数**：$\operatorname{Cov}(y_t, y_{t-k}) = \gamma_k$ 只与时间差 $k$ 有关，而与绝对时刻 $t$ 无关。

直接把两条互不相关的非平稳随机游走序列做回归，往往会产生极高但毫无意义的 $R^2$（伪回归），也会让 ARMA 参数估计失去渐近一致性。

### 消除非平稳的常规变换

引入**滞后算子（Backshift Operator）** $B$，定义为 $B y_t = y_{t-1}$、$B^m y_t = y_{t-m}$：

- **稳定方差**：当序列波动随均值同步放大时，先做对数变换 $\ln y_t$ 或 Box-Cox 幂变换（见 [数据清洗与特征工程](../01-math-and-data/preprocessing.md)），再做差分。
- **一阶普通差分**：$\nabla y_t = (1 - B) y_t = y_t - y_{t-1}$，可消除线性趋势与随机游走漂移。
- **二阶差分**：$\nabla^2 y_t = (1 - B)^2 y_t = y_t - 2y_{t-1} + y_{t-2}$，用于曲率变化的趋势。实践中极少使用 $d > 2$，过度差分会人为引入负自相关并放大高频噪声方差。
- **季节差分**：$\nabla_m y_t = (1 - B^m) y_t = y_t - y_{t-m}$，用于消除周期为 $m$ 的非平稳季节趋势。当序列同时含趋势与强季节性时，通常先做一次季节差分，再检验是否仍需一阶普通差分。

### 平稳性统计检验对比

除了目视检查滚动均值与滚动标准差是否水平稳定外，常用两类假设检验联合判读：

| 检验方法 | 原假设 $H_0$ | 备择假设 $H_1$ | 判定方向 | 局限与建议 |
| :--- | :--- | :--- | :--- | :--- |
| **ADF 检验**（Augmented Dickey-Fuller） | 序列存在单位根（**非平稳**） | 序列平稳 | $p < 0.05$ 拒绝 $H_0$，支持平稳 | 检验势偏低，接近单位根的强自回归序列容易误判非平稳 |
| **KPSS 检验** | 序列平稳（或趋势平稳） | 序列存在单位根（**非平稳**） | $p > 0.05$ 不拒绝 $H_0$，支持平稳 | 对带宽参数敏感，容易对小样本过度拒绝 |

将两者联合使用更有把握：ADF 拒绝且 KPSS 不拒绝时平稳证据充分；ADF 不拒绝且 KPSS 拒绝时明确需要差分；若两者结论矛盾，往往提示序列属于趋势平稳或仅需季节差分，需结合时序图与 ACF 检查。

## 自相关函数（ACF）与偏自相关函数（PACF）

将序列平稳化后，需要判断过去多少步的观测值或预测误差对当前值有显著影响，核心工具是 ACF 与 PACF。

### 定义与计算机制

- **样本自相关函数（ACF）**：度量 $y_t$ 与滞后 $k$ 期的 $y_{t-k}$ 之间的总线性相关性（包含通过中间时刻 $y_{t-1}, \dots, y_{t-k+1}$ 间接传导的相关性）：

$$
\hat{\rho}_k = \frac{\sum_{t=k+1}^{n}(y_t - \bar{y})(y_{t-k} - \bar{y})}{\sum_{t=1}^{n}(y_t - \bar{y})^2}, \qquad k = 0, 1, 2, \dots
$$

- **偏自相关函数（PACF）**：在控制（线性回归剔除）全部中间滞后项 $y_{t-1}, \dots, y_{t-k+1}$ 的影响之后，$y_t$ 与 $y_{t-k}$ 之间的**直接**相关性，记为 $\phi_{kk}$。它恰好等于对 $y_t$ 用前 $k$ 阶滞后项拟合自回归方程时第 $k$ 个滞后项的系数，可由样本 ACF 通过 **Durbin-Levinson 递推**高效求解。

对长度 $n$ 的纯白噪声序列，任意非零滞后阶 $k \ge 1$ 的样本自相关近似服从 $\mathcal{N}(0, 1/n)$，因此工程上以 $\pm 1.96/\sqrt{n}$ 作为 95% 显著性置信带；超出该带的值提示存在非随机自相关结构。

### ACF 与 PACF 形态识别表

| 过程类型 | ACF 形态 | PACF 形态 | 常见诊断线索 |
| :--- | :--- | :--- | :--- |
| **白噪声** | 全部 $k \ge 1$ 落在置信带内 | 全部 $k \ge 1$ 落在置信带内 | 序列中已无可提取的线性时间结构 |
| **$\text{AR}(p)$** | **拖尾**：指数衰减或阻尼正弦振荡 | **截尾**：滞后 $p$ 阶之后迅速落入置信带内 | 截尾位置指示自回归阶数 $p$ |
| **$\text{MA}(q)$** | **截尾**：滞后 $q$ 阶之后迅速落入置信带内 | **拖尾**：指数衰减或交替振荡 | 截尾位置指示移动平均阶数 $q$ |
| **$\text{ARMA}(p, q)$** | 拖尾 | 拖尾 | 难以仅靠肉眼定阶，需结合 AIC/BIC 网格搜索 |
| **非平稳序列** | 极缓慢线性衰减，多阶显著为正 | 滞后 1 阶接近 1 | 提示存在趋势或单位根，应先做差分 |

### 纯标准库实现 ACF/PACF 并辨识 AR(2) 与 MA(1)

```python
import math
import random
from statistics import mean


def acf(y: list[float], max_lag: int) -> list[float]:
    mu = mean(y)
    denom = sum((v - mu) ** 2 for v in y)
    return [1.0] + [
        sum((y[t] - mu) * (y[t - k] - mu) for t in range(k, len(y))) / denom
        for k in range(1, max_lag + 1)
    ]


def pacf_from_acf(r: list[float], max_lag: int) -> list[float]:
    # Durbin-Levinson 递推由样本 ACF 求偏自相关系数
    pacf = [1.0]
    phi = [[0.0] * (max_lag + 1) for _ in range(max_lag + 1)]
    for k in range(1, max_lag + 1):
        if k == 1:
            phi[1][1] = r[1]
        else:
            num = r[k] - sum(phi[k - 1][j] * r[k - j] for j in range(1, k))
            den = 1.0 - sum(phi[k - 1][j] * r[j] for j in range(1, k))
            phi[k][k] = num / den
            for j in range(1, k):
                phi[k][j] = phi[k - 1][j] - phi[k][k] * phi[k - 1][k - j]
        pacf.append(phi[k][k])
    return pacf


rng = random.Random(21)
n_sim, burn = 500, 100
eps = [rng.gauss(0.0, 1.0) for _ in range(n_sim + burn)]

# 平稳 AR(2): y_t = 0.75 y_{t-1} - 0.35 y_{t-2} + eps_t
ar2 = [0.0, 0.0]
for t in range(2, n_sim + burn):
    ar2.append(0.75 * ar2[-1] - 0.35 * ar2[-2] + eps[t])
ar2 = ar2[burn:]

# 可逆 MA(1): y_t = eps_t + 0.75 eps_{t-1}
ma1 = [eps[t] + 0.75 * eps[t - 1] for t in range(1, n_sim + burn)][burn - 1 :]

band = 1.96 / math.sqrt(n_sim)
print(f"95% 白噪声置信带阈值: +/-{band:.3f}")
for name, seq in [("AR(2)", ar2), ("MA(1)", ma1)]:
    r = acf(seq, 6)
    p = pacf_from_acf(r, 6)
    print(f"\n{name}:")
    print("lag  ACF      PACF")
    for k in range(1, 7):
        a_mark = "*" if abs(r[k]) > band else " "
        p_mark = "*" if abs(p[k]) > band else " "
        print(f" {k}   {r[k]:+.3f}{a_mark}  {p[k]:+.3f}{p_mark}".rstrip())
```

输出：

```text
95% 白噪声置信带阈值: +/-0.088

AR(2):
lag  ACF      PACF
 1   +0.555*  +0.555*
 2   +0.090*  -0.314*
 3   -0.098*  +0.017
 4   -0.068   +0.039
 5   +0.017   +0.024
 6   +0.009   -0.066

MA(1):
lag  ACF      PACF
 1   +0.485*  +0.485*
 2   +0.029   -0.270*
 3   +0.034   +0.208*
 4   +0.044   -0.100*
 5   +0.056   +0.120*
 6   -0.003   -0.130*
```

现象与理论严格对应：$\text{AR}(2)$ 的 PACF 在滞后 1、2 阶显著（`+0.555`, `-0.314`），从第 3 阶起立刻跌入置信带内截尾，而 ACF 呈阻尼振荡拖尾；$\text{MA}(1)$ 的 ACF 仅在滞后 1 阶显著（`+0.485`），从第 2 阶起截尾，而 PACF 呈正负交替拖尾。

## 统计预测模型：AR、MA、ARIMA 与 SARIMA

在 Box-Jenkins 建模范式下，非平稳与季节时间序列通过差分归约为平稳序列，再用自回归与移动平均组合刻画线性动态。

```mermaid
flowchart LR
    RAW["原始序列 y_t"] --> TR["稳定方差与差分 (d, D)"]
    TR --> ST["平稳性验证 (ADF / KPSS)"]
    ST --> ID["ACF/PACF 与 AIC/BIC 定阶"]
    ID --> FIT["极大似然拟合 ARIMA / SARIMA"]
    FIT --> DIAG["残差白噪声诊断 (Ljung-Box)"]
    DIAG -->|"残差仍有自相关"| ID
    DIAG -->|"通过诊断"| FC["还原差分输出点预测与区间"]
```

### 核心方程族

记白噪声误差项 $\varepsilon_t \stackrel{\text{i.i.d.}}{\sim} (0, \sigma^2)$，滞后算子多项式 $\phi_p(B) = 1 - \phi_1 B - \cdots - \phi_p B^p$，$\theta_q(B) = 1 + \theta_1 B + \cdots + \theta_q B^q$：

1. **自回归模型 $\text{AR}(p)$**：利用过去 $p$ 步的观测值线性预测当前值：

    $$
    y_t = c + \sum_{i=1}^{p} \phi_i y_{t-i} + \varepsilon_t
    $$

2. **移动平均模型 $\text{MA}(q)$**：利用过去 $q$ 步的预测冲击误差线性组合当前值（注意与平滑用的“滑动窗口均值”概念不同）：

    $$
    y_t = \mu + \varepsilon_t + \sum_{j=1}^{q} \theta_j \varepsilon_{t-j}
    $$

3. **差分整合自回归移动平均 $\text{ARIMA}(p, d, q)$**：对 $d$ 阶差分后的平稳序列 $y'_t = (1 - B)^d y_t$ 建立 $\text{ARMA}(p, q)$ 模型：

    $$
    \phi_p(B)(1 - B)^d y_t = c + \theta_q(B)\varepsilon_t
    $$

    当 $d = 0$ 时退化为 $\text{ARMA}(p, q)$；“整合（Integrated）”指还原预测时需对差分结果逐阶求累加（离散积分）。

4. **季节性模型 $\text{SARIMA}(p, d, q)(P, D, Q)_m$**：在普通部分基础上叠加周期为 $m$ 的季节自回归 $\Phi_P(B^m)$、季节差分 $(1 - B^m)^D$ 与季节移动平均 $\Theta_Q(B^m)$：

    $$
    \Phi_P(B^m)\phi_p(B)(1 - B^m)^D(1 - B)^d y_t = c + \Theta_Q(B^m)\theta_q(B)\varepsilon_t
    $$

    若同时引入外生解释变量矩阵 $X_t$（例如促销标志、天气预报、节假日哑变量），即扩展为 **SARIMAX**。

### 信息准则选阶与残差诊断

候选阶数较多时，通常在固定 $(d, D)$ 下比较**赤池信息准则（AIC）**与**贝叶斯信息准则（BIC）**：

$$
\text{AIC} = 2k - 2\ln \hat{L}, \qquad \text{BIC} = k\ln n - 2\ln \hat{L}
$$

其中 $k$ 为估计参数总数，$\hat{L}$ 为极大似然值，$n$ 为有效观测数。两项准则都在“拟合优度”与“参数简洁度”之间做权衡，BIC 在大样本下对复杂模型的惩罚更重。

> 比较 AIC 或 BIC 时，参与比较的模型必须作用在**完全相同的响应序列**上。改变差分阶数 $d$ 或 $D$ 会改变有效样本量与似然函数对应的随机变量本身，因此不能直接拿 `ARIMA(1, 0, 1)` 和 `ARIMA(1, 1, 1)` 的 AIC 数值比大小；跨差分阶数应通过时间序列滚动交叉验证误差比较。

拟合结束后必须执行**残差诊断**：如果模型已充分吸收时间依赖，残差应近似零均值白噪声——各阶残差 ACF 落在 $\pm 1.96/\sqrt{n}$ 内，且 **Ljung-Box 检验**的 $p$ 值大于 0.05（不拒绝白噪声原假设）。若残差在滞后 $m$ 或 $2m$ 处仍存在尖峰，往往说明遗漏了季节项。

### 现代 `statsmodels>=0.14` 建模与诊断参考

在 Python 生态中，调用 `SARIMAX` 时直接传入原始序列即可，库会在状态空间内部自动执行差分并在预测时还原到原始量纲（需安装 `statsmodels>=0.14`）：

```python
from statsmodels.stats.diagnostic import acorr_ljungbox
from statsmodels.tsa.statespace.sarimax import SARIMAX

# 传入原始序列 y_train（例如月度数据，季节周期 m=12）
# model = SARIMAX(
#     y_train,
#     order=(1, 1, 1),
#     seasonal_order=(1, 1, 0, 12),
#     enforce_stationarity=False,
#     enforce_invertibility=False,
# )
# res = model.fit(disp=False)
#
# # 检查模型摘要（含 AIC / BIC）与残差 Ljung-Box 白噪声检验
# print(res.summary())
# lb_test = acorr_ljungbox(res.resid, lags=[12, 24], return_df=True)
#
# # 一次性生成未来 12 期点预测与 95% 置信区间
# forecast = res.get_forecast(steps=12)
# pred_mean = forecast.predicted_mean
# pred_ci = forecast.conf_int()
```

## 滞后特征、滚动窗口评估与防未来泄露

当业务面临成千上万条并行序列、非线性协变量交互（如价格弹性、天气、节假日叠加）或外部事件冲击时，单纯依靠单变量 SARIMA 往往力不从心。工程上常把时间序列转化为监督学习表格，交给正则化线性模型、GBDT（见 [决策树与集成学习](trees.md)）或神经网络处理。

### 因果特征构造清单

| 特征类别 | 典型写法 | 因果边界要求 |
| :--- | :--- | :--- |
| **滞后特征（Lag）** | $y_{t-1}, y_{t-2}, y_{t-m}$ | 对预测目标 $y_{t+h}$ 只能使用 $t$ 及更早时刻的已知观测 |
| **因果滚动统计量** | 先将目标后移 1 步（`shift(1)`），再算过去 $w$ 步均值/标准差/分位数 | 严禁把 $y_t$ 自身卷入预测 $y_t$ 的窗口统计量中 |
| **日历与周期编码** | 星期几、小时的正余弦变换 $\sin(2\pi h/24), \cos(2\pi h/24)$、是否法定节假日 | 属于**已知未来协变量**，可安全用于未来多步推理 |
| **外部实测协变量** | 气温、实时库存、竞品价格 | 若推理时刻未知未来实测值，只能用滞后值或官方预报值替代，禁止离线评估时偷偷填入未来实测真值 |

### 单步滚动预测与多步预测协议

离线评估必须严格对齐上线时的预测时距（Forecast Horizon）与信息可得性（评估划分原则另见 [泛化、划分与模型选择](validation.md)）：

- **滚动单步（Rolling One-step）**：站在时刻 $t$ 预测 $t+1$；待 $t+1$ 的真实值到达后，将其压入历史再预测 $t+2$。
- **递归多步（Recursive Multi-step）**：站在固定起点 $t$ 连续向前预测 $H$ 步，用前一步预测值 $\hat{y}_{t+1}$ 冒充滞后特征去预测 $\hat{y}_{t+2}$。优点是只需维护一个模型，缺点是预测误差沿时间步逐级放大。
- **直接多步（Direct Multi-step）**：为每个预测步长 $h = 1, \dots, H$ 单独训练模型 $f_h(\cdot)$ 直接映射已知特征到 $y_{t+h}$。避免了误差递归累积，但参数量增加 $H$ 倍且步间走势缺乏显式平滑约束。

### 纯标准库实测：滚动评估、未来扰动检查与分组诊断

下面在一组带上升趋势与中段回落的连续读数上完成完整实验：用训练期估计平均每步漂移量 $d$，在验证期比较 $\hat{y}_{t+1} = y_t + \alpha d$（$\alpha \in \{0, 0.5, 1\}$），随后在封存测试期上执行两项核查——**未来扰动不变性检验**（验证没有偷看答案）与**按涨跌阶段的事后分组诊断**：

```python
from statistics import mean

train = [10.0, 12.0, 14.0, 16.0, 18.0, 20.0]
valid = [22.0, 24.0, 23.0, 25.0]
test = [27.0, 29.0, 26.0, 24.0, 26.0, 28.0]

delta = mean(b - a for a, b in zip(train, train[1:]))


def rolling_one_step(last_obs: float, future_obs: list[float], alpha: float) -> list[float]:
    preds = []
    cur = last_obs
    for actual in future_obs:
        preds.append(cur + alpha * delta)
        cur = actual  # 必须先输出预测，再更新当前观测供下一步使用
    return preds


def mae(y_true: list[float], y_pred: list[float]) -> float:
    return mean(abs(a - b) for a, b in zip(y_true, y_pred))


val_scores = {
    a: mae(valid, rolling_one_step(train[-1], valid, a))
    for a in (0.0, 0.5, 1.0)
}
best_alpha = min(val_scores, key=lambda a: (val_scores[a], a))
print("验证集 MAE:", {a: round(s, 3) for a, s in val_scores.items()}, "-> 选中 alpha =", best_alpha)

pred_naive = rolling_one_step(valid[-1], test, 0.0)
pred_drift = rolling_one_step(valid[-1], test, best_alpha)
print(f"测试集整体 MAE: 朴素基线={mae(test, pred_naive):.3f}，漂移模型={mae(test, pred_drift):.3f}")

# 未来扰动不变性检查：篡改测试第 3 步真实值，验证前 3 步预测逐位不变、第 4 步才响应
test_mut = test[:]
test_mut[2] = 999.0
pred_mut = rolling_one_step(valid[-1], test_mut, best_alpha)
print("原始测试预测 (步 1~4):", pred_drift[:4])
print("篡改步 3 后  (步 1~4):", pred_mut[:4])

# 事后按真实涨跌拆解误差（仅用于诊断，严禁在预测时按真实涨跌选模型）
prev_vals = [valid[-1], *test[:-1]]
up_idx = [i for i in range(len(test)) if test[i] >= prev_vals[i]]
dn_idx = [i for i in range(len(test)) if test[i] < prev_vals[i]]
for label, idxs in [("上升段", up_idx), ("下降段", dn_idx)]:
    e_n = mean(abs(test[i] - pred_naive[i]) for i in idxs)
    e_d = mean(abs(test[i] - pred_drift[i]) for i in idxs)
    print(f"{label} (n={len(idxs)}): 朴素 MAE={e_n:.3f}，漂移 MAE={e_d:.3f}")
```

输出：

```text
验证集 MAE: {0.0: 1.75, 0.5: 1.25, 1.0: 0.75} -> 选中 alpha = 1.0
测试集整体 MAE: 朴素基线=2.167，漂移模型=1.500
原始测试预测 (步 1~4): [27.0, 29.0, 31.0, 28.0]
篡改步 3 后  (步 1~4): [27.0, 29.0, 31.0, 1001.0]
上升段 (n=4): 朴素 MAE=2.000，漂移 MAE=0.000
下降段 (n=2): 朴素 MAE=2.500，漂移 MAE=4.500
```

反事实扰动检验清晰确认了时间因果性：把第 3 步真实值改写成 `999.0` 后，步 1～3 的预测保持 `[27.0, 29.0, 31.0]` 不变，直到步 4 才变为 `1001.0`；若实现时误将 `cur = actual` 挪到预测前或错误对齐了滞后列，步 3 会立刻被污染。分组诊断同样揭示了均值掩盖的局部短板：漂移模型整体 MAE 更低（`1.500` vs `2.167`），但在两步拐点下降期误差达 `4.500`，远差于朴素基线的 `2.500`。

## 预测误差指标与常见陷阱

评估预测好坏时，选错指标不仅会误判模型排名，还会把优化目标引向错误的方向。

| 指标 | 公式 | 理论最优预测 | 优点 | 典型陷阱 |
| :--- | :--- | :--- | :--- | :--- |
| **MAE** | $\frac{1}{n}\sum_{t=1}^{n} \lVert y_t - \hat{y}_t \rVert$ | 条件中位数 | 量纲与原数据一致、对极端异常点稳健 | 跨不同量级序列无法直接横向比较 |
| **RMSE** | $\sqrt{\frac{1}{n}\sum_{t=1}^{n}(y_t - \hat{y}_t)^2}$ | 条件均值 | 对大误差惩罚更重，契合库存断货/峰值过载风险 | 受单颗离群误差主导严重 |
| **MAPE** | $\frac{100\%}{n}\sum_{t=1}^{n}\left\lVert \frac{y_t - \hat{y}_t}{y_t}\right \rVert$ | 偏向低估 | 百分比直观易沟通 | $y_t=0$ 未定义；$y_t$ 接近 0 时爆炸；高估惩罚无上限、低估封顶 100% |
| **sMAPE** | $\frac{200\%}{n}\sum_{t=1}^{n}\frac{\lVert y_t - \hat{y}_t \rVert}{\lVert y_t \rVert + \lVert \hat{y}_t \rVert}$ | 偏向高估 | 缓解单侧低谷爆炸，限制在 `[0%, 200%]` | 并非真正对称：同等绝对误差下低估比高估受罚更重；$y_t=\hat{y}_t=0$ 仍未定义 |
| **MASE** | $\frac{\text{MAE}}{\frac{1}{n_{\text{tr}}-m}\sum_{t=m+1}^{n_{\text{tr}}}\lVert y_t - y_{t-m} \rVert}$ | 条件中位数 | 尺度无关、容忍零值与负值；`< 1` 即优于训练期季节朴素基线 | 仅当训练期全部观测恒定不变（分母为 0）时失效 |

> 业务上如果只需要跨 SKU 汇总百分比误差且允许零销量，可用**加权绝对百分比误差（WAPE）** $\frac{\sum |y_t - \hat{y}_t|}{\sum |y_t|}$ 替代逐点平均的 MAPE，避免单个低销量点拖垮全局平均；学术与跨序列基准竞赛则优先报告 **MASE** 与分位数损失（Pinball Loss）。

### 实测：MAE、RMSE、MAPE、sMAPE 与 MASE 的行为差异

```python
import math
from statistics import mean

train_scale = [95.0, 102.0, 98.0, 105.0, 100.0, 108.0]
naive_mae = mean(abs(b - a) for a, b in zip(train_scale, train_scale[1:]))
actual = [100.0, 100.0, 2.0, 100.0]


def eval_metrics(
    y_true: list[float], y_pred: list[float], scale: float
) -> tuple[float, float, float, float, float]:
    m_mae = mean(abs(y - yh) for y, yh in zip(y_true, y_pred))
    m_rmse = math.sqrt(mean((y - yh) ** 2 for y, yh in zip(y_true, y_pred)))
    m_mape = 100.0 * mean(abs(y - yh) / abs(y) for y, yh in zip(y_true, y_pred))
    m_smape = 200.0 * mean(
        abs(y - yh) / (abs(y) + abs(yh)) for y, yh in zip(y_true, y_pred)
    )
    return m_mae, m_rmse, m_mape, m_smape, m_mae / scale


cases = [
    ("低谷高估 +10", [100.0, 100.0, 12.0, 100.0]),
    ("高位低估 -10", [90.0, 100.0, 2.0, 100.0]),
    ("等幅低估 -50%", [0.5 * y for y in actual]),
    ("等幅高估 +50%", [1.5 * y for y in actual]),
    ("翻倍高估 2.0x", [2.0 * y for y in actual]),
]

for name, pred in cases:
    m_mae, m_rmse, m_mape, m_smape, m_mase = eval_metrics(actual, pred, naive_mae)
    print(
        f"{name:<12}  MAE={m_mae:5.2f}  RMSE={m_rmse:5.2f}"
        f"  MAPE={m_mape:6.1f}%  sMAPE={m_smape:5.1f}%  MASE={m_mase:.2f}"
    )
```

输出：

```text
低谷高估 +10      MAE= 2.50  RMSE= 5.00  MAPE= 125.0%  sMAPE= 35.7%  MASE=0.40
高位低估 -10      MAE= 2.50  RMSE= 5.00  MAPE=   2.5%  sMAPE=  2.6%  MASE=0.40
等幅低估 -50%     MAE=37.75  RMSE=43.30  MAPE=  50.0%  sMAPE= 66.7%  MASE=6.09
等幅高估 +50%     MAE=37.75  RMSE=43.30  MAPE=  50.0%  sMAPE= 40.0%  MASE=6.09
翻倍高估 2.0x     MAE=75.50  RMSE=86.61  MAPE= 100.0%  sMAPE= 66.7%  MASE=12.18
```

五组对照集中暴露了百分比指标的三重陷阱：

1. 前两组的 MAE（`2.50`）、RMSE（`5.00`）和 MASE（`0.40`）完全相同，仅仅因为 10 单位的误差落在低谷 `y=2` 而非高位 `y=100`，MAPE 就从 `2.5%` 暴涨 50 倍到 `125.0%`。
2. 对比“等幅低估 -50%”与“等幅高估 +50%”：两者绝对误差完全对称，但 **sMAPE** 对低估给出 `66.7%`、对高估只给出 `40.0%`（因为分母 $|y_t| + |\hat{y}_t|$ 随高估变大而稀释了误差）。
3. 对比乘法对称的“0.5 倍低估”与“2.0 倍高估”：sMAPE 同为 `66.7%`，但 **MAPE** 对 2 倍高估的惩罚（`100.0%`）是 0.5 倍低估（`50.0%`）的两倍，长期以 MAPE 为目标调参会诱导模型系统性偏低输出。

## 习题

??? question "习题 1：跨差分阶数比较 AIC 与间歇需求的指标选型"

    1. 某工程师对同一条月度销量序列分别拟合了 `ARIMA(1, 0, 1)`（AIC = `320.5`）和 `ARIMA(1, 1, 1)`（AIC = `298.2`），并仅凭 AIC 更低就选定了后者。这种比较在统计学上是否合法？应该怎样比较不同差分阶数 $d$ 的模型？
    2. 某零售仓存预测覆盖 500 个长尾 SKU，其中超过 40% 的日期销量为 0（间歇性需求）。如果团队坚持用 MAPE 评估并挑选模型，会发生什么问题？应该改用哪些指标组合？

    ??? note "参考解答"

        1. **不合法**。AIC 的核心项 $-2\ln \hat{L}$ 取决于拟合目标变量的联合概率密度与有效样本量。`ARIMA(1, 0, 1)` 对原始序列 $y_t$（长度 $n$）建似然，而 `ARIMA(1, 1, 1)` 对一阶差分序列 $\nabla y_t$（长度 $n-1$）建似然，两者的目标随机变量与样本量均不同，似然值不在同一标尺上，AIC / BIC 不可直接横向比较。
           **正确做法**：先通过平稳性检验（ADF / KPSS）与领域知识确定合适的差分阶数 $(d, D)$，再在**相同 $(d, D)$ 下**用 AIC / BIC 比较不同的 $(p, q, P, Q)$；若必须在多个候选差分阶数间决策，应在原始量纲上使用**时间序列滚动交叉验证误差**（如滚动 MAE、RMSE 或 MASE）比较。
        2. **问题**：当真实销量 $y_t = 0$ 时，MAPE 分母为零导致数值未定义（产生 `inf` 或 `NaN`）；即便人为过滤零值日期或加平滑常数，低销量日期（$y_t = 1$）上的微小高估也会主导全局 MAPE，同时 MAPE 的非对称惩罚会驱使模型刻意压低预测值，造成线上频繁缺货。
           **替代方案**：单序列尺度无关评估使用 **MASE**（分母取训练期季节朴素基线 MAE），多 SKU 总体汇总使用 **WAPE**（总绝对误差除以总真实销量），若备货过剩与缺货的单位成本不同，再配合不对称的**分位数损失（Pinball Loss）**。

??? question "习题 2：平稳 $\text{AR}(1)$ 过程的长期均值与多步条件预测推导"

    已知平稳 $\text{AR}(1)$ 过程满足：

    $$
    y_t = 2.0 + 0.6\, y_{t-1} + \varepsilon_t, \qquad \varepsilon_t \stackrel{\text{i.i.d.}}{\sim} (0, \sigma^2)
    $$

    当前观测到 $y_{10} = 8.0$。请计算：

    1. 该平稳过程的长期无条件均值 $\mu = \mathbb{E}[y_t]$；
    2. 站在时刻 $t = 10$ 处，对未来三步 $y_{11}, y_{12}, y_{13}$ 的最小均方误差点预测 $\hat{y}_{11|10}, \hat{y}_{12|10}, \hat{y}_{13|10}$；
    3. 当预测步长 $h \to \infty$ 时，$\hat{y}_{10+h|10}$ 的极限值是什么？说明平稳自回归模型做超长期预测的本质特点。

    ??? note "参考解答"

        1. 因为过程平稳，$\mathbb{E}[y_t] = \mathbb{E}[y_{t-1}] = \mu$ 且 $\mathbb{E}[\varepsilon_t] = 0$，对模型两边取期望：

            $$
            \mu = 2.0 + 0.6\,\mu \implies 0.4\,\mu = 2.0 \implies \mu = 5.0
            $$

        2. 利用 $\mathbb{E}[\varepsilon_{10+h} \mid \mathcal{F}_{10}] = 0$（$h \ge 1$），递推求条件期望：

            - $\hat{y}_{11|10} = 2.0 + 0.6 \times 8.0 = 6.8$
            - $\hat{y}_{12|10} = 2.0 + 0.6 \times 6.8 = 6.08$
            - $\hat{y}_{13|10} = 2.0 + 0.6 \times 6.08 = 5.648$
        3. 可将其改写为偏离均值的衰减形式：$\hat{y}_{10+h|10} - \mu = 0.6^h (y_{10} - \mu) = 0.6^h \times 3.0$。因为 $|\phi_1| = 0.6 < 1$，当 $h \to \infty$ 时 $0.6^h \to 0$，预测值收敛到长期无条件均值 $\mu = 5.0$。这说明平稳 AR 模型只能在短期利用最新状态与历史惯性提供超越均值的预测信息，步长拉长后点预测必然回归均值、预测区间宽度收敛到无条件方差。

??? question "习题 3：滚动单步与固定起点 6 步递归预测的定量对照"

    延续正文中漂移系数 $\delta = 2.0$ 的模型 $\hat{y}_{t+1} = y_t + \delta$，验证期末尾观测值为 `25.0`，测试期 6 步真实观测为 `[27.0, 29.0, 26.0, 24.0, 26.0, 28.0]`。请用纯 Python 3.14 编写程序，对比以下两种预测协议的逐点预测值、逐点绝对误差、MAE 与 RMSE，并解释误差急剧扩大的原因：

    - **协议 A（滚动单步）**：每步预测完后，立即用该步真实观测更新状态再预测下一步；
    - **协议 B（固定起点 6 步递归）**：站在 `25.0` 处一次性向前预测全部 6 步，每一步只能把上一步的预测值当作已知输入。

    ??? note "参考解答"

        ```python
        import math
        from statistics import mean

        origin_val = 25.0
        delta = 2.0
        test = [27.0, 29.0, 26.0, 24.0, 26.0, 28.0]

        # 协议 A：滚动单步（每步用真实观测更新）
        roll_preds = []
        cur = origin_val
        for y in test:
            roll_preds.append(cur + delta)
            cur = y

        # 协议 B：固定起点递归预测 6 步（不读入测试期真实观测）
        multi_preds = []
        cur = origin_val
        for _ in test:
            cur = cur + delta
            multi_preds.append(cur)

        for label, preds in [("滚动单步", roll_preds), ("固定起点 6 步", multi_preds)]:
            errs = [abs(p - y) for p, y in zip(preds, test)]
            m_mae = mean(errs)
            m_rmse = math.sqrt(mean((p - y) ** 2 for p, y in zip(preds, test)))
            print(
                f"{label:<10} 预测={[int(p) for p in preds]}"
                f"  绝对误差={[int(e) for e in errs]}  MAE={m_mae:.3f}  RMSE={m_rmse:.3f}"
            )
        ```

        输出：

        ```text
        滚动单步       预测=[27, 29, 31, 28, 26, 28]  绝对误差=[0, 0, 5, 4, 0, 0]  MAE=1.500  RMSE=2.614
        固定起点 6 步   预测=[27, 29, 31, 33, 35, 37]  绝对误差=[0, 0, 5, 9, 9, 9]  MAE=5.333  RMSE=6.683
        ```

        在第 3、4 步出现局部回落后，滚动单步协议能立刻吸收第 3、4 步的新观测并修正后续基线，第 5、6 步误差归零（MAE=`1.500`）；而固定起点 6 步递归协议无法感知中段拐点，持续沿原线性趋势外推至 `33, 35, 37`，导致后续每步误差固定停留在 `9`，MAE 暴涨至 `5.333`。对比不同预测方法时，必须确保预测时距与可用信息边界严格一致。

## 参考资料

- [ApXML：时间序列分析与预测](https://apxml.com/zh/courses/time-series-analysis-forecasting)
- [Hyndman & Athanasopoulos (2021), *Forecasting: Principles and Practice (3rd ed.)*](https://otexts.com/fpp3/)
- [Box, Jenkins, Reinsel & Ljung (2015), *Time Series Analysis: Forecasting and Control (5th ed.)*](https://doi.org/10.1002/9781118675008)
- [statsmodels Documentation: State Space Models & SARIMAX](https://www.statsmodels.org/stable/statespace.html)
- [Hyndman & Koehler (2006), *Another look at measures of forecast accuracy*, IJF](https://doi.org/10.1016/j.ijforecast.2006.03.001)
