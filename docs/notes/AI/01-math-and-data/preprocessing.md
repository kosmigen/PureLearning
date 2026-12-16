# 数据清洗与特征工程

本文系统梳理结构化机器学习流程中从原始记录到模型输入的关键步骤：脏数据与异常值核查、缺失机制与填补策略、特征缩放与偏态变换、类别与周期特征编码、特征构造与选择，以及杜绝数据泄露的 `fit` / `transform` 流水线边界。纯标准库示例以 Python 3.14 为基准可直接运行；文末附现代 `scikit-learn>=1.4` 流水线写法参考。

## 数据清洗：先核查语义再动手改值

原始业务表、传感器日志与埋点记录通常存在重复、错型、缺测与极值。数据清洗解决“记录本身是否可信、格式是否一致”，数据预处理与特征工程则进一步把干净数据转成适合下游算法读取的数值表示。动手修改数值前，先按业务语义核对记录含义。

### 常见数据质量问题与核查策略

| 问题类型 | 典型现象 | 核对要点 | 常规处理方式 |
| :--- | :--- | :--- | :--- |
| **完全重复行** | 多条记录所有字段逐一相同 | 是否重试上报或 ETL 重复导入 | 直接去重，保留一条 |
| **业务主键重复** | 同一订单/站点同一时刻出现多行不同值 | 是修订覆盖、分渠道拆分还是采集冲突 | 先确定唯一键，只保留预测时刻可见的最新合法版本 |
| **哨兵值与非法值** | 价格为 `-1`、年龄为 `999`、流量为负 | 查明上游系统是否用特定数字代表故障或未知 | 转回标准缺失值并留痕，禁止当作真实数值参与统计 |
| **类型与格式混杂** | 金额带千分位逗号、`"Yes"`/`"yes "` 混写、单位混用元与分 | 核对 schema、字符编码与度量单位 | 统一大小写、裁剪首尾空白、显式转换数值/时间戳与统一量纲 |
| **时间序列断档** | 采样间隔为 5 分钟，但 `08:00` 后直接跳到 `08:10` | 缺测记录被上游丢弃而非显式留空 | 补齐 `08:05` 的空槽并打缺失标记，避免直接删行导致步长错位 |

若直接删除时序缺失行再切滑动窗口，相邻两行的真实时间差会在 5 分钟与 10 分钟之间跳变，破坏滞后特征的物理含义。

### 异常值检测与处置边界

异常值既可能是采集故障，也可能是真实业务事件（例如大促流量洪峰或高危欺诈交易）。检测常用两类统计标尺：

- **Z-score 标尺**：计算 $z_i = \frac{x_i - \mu}{\sigma}$，常把 $|z_i| > 3$ 视为可疑点。但极端异常值本身会拉偏均值 $\mu$ 与标准差 $\sigma$，容易出现“异常值掩蔽异常值”的失效。
- **四分位距（IQR）与中位数绝对偏差（MAD）**：记下四分位数 $Q_1$、上四分位数 $Q_3$ 与 $\text{IQR} = Q_3 - Q_1$，将落于 $[Q_1 - 1.5\,\text{IQR},\; Q_3 + 1.5\,\text{IQR}]$ 之外的样本标为候选异常点。中位数与分位数对极值不敏感，在偏态分布上比 Z-score 稳健得多。

核实原因后再决定处置方式：确认属于录入或传感器损坏的，转为缺失值按缺测流程处理；确认属于真实长尾极值的，保留原始样本，视模型需要改用对数变换、分位数截尾（Winsorization，把超出训练分位阈值的值裁剪至边界）或鲁棒缩放。

## 缺失值机制与填补策略

同样在表格里表现为空值，背后的生成机制决定了哪些处理方法不会引入系统偏差。

### 三种缺失机制

| 缺失机制 | 含义 | 典型例子 | 处理提示 |
| :--- | :--- | :--- | :--- |
| **MCAR（完全随机缺失）** | 缺失概率与已观测值、未观测值均无关 | 传感器偶发丢包、问卷漏印一页 | 行删除或简单填补一般不引入分布偏差，仅损失样本量 |
| **MAR（随机缺失）** | 缺失概率仅依赖其他已观测特征 | 年轻用户较少填写“年薪”，但“年龄”字段完整 | 依赖相关特征的多变量插补（KNN / 迭代插补）显著优于全局均值 |
| **MNAR（非随机缺失）** | 缺失概率与缺失值本身的大小直接相关 | 高收入者倾向拒填收入，危重病人未能完成体测 | 缺失本身携带强信号，必须保留**缺失值指示器**特征，单靠插补无法消除偏差 |

### 常见填补方案对比

| 策略 | 做法 | 优点 | 局限与风险 |
| :--- | :--- | :--- | :--- |
| **行删除 / 列删除** | 剔除含空值的样本或缺失率极高的列 | 实现简单，不凭空造值 | 样本量紧张或非 MCAR 时造成严重选择偏差；线上预测时不能随意丢弃待预测请求 |
| **单变量填补** | 数值列用训练集均值/中位数，类别列用众数或独立 `"MISSING"` 类 | 极快、可稳定部署到线上 | 压缩特征方差、削弱特征间相关性；会把“真 0”与“缺测”混为一谈 |
| **填补 + 缺失指示器** | 填补原列的同时追加一列 0/1 标志记录“该格是否原为空” | 让模型区分真实取值与填补值，捕捉 MNAR 信号 | 特征维度增加（最多翻倍），仅对确实存在缺失模式的列启用 |
| **多变量插补（KNN / MICE）** | 利用其他特征寻找近邻加权填补，或轮流用回归模型迭代预测缺失列 | 保留列间相关结构，MAR 场景精度高 | 计算与内存开销高；线上推理需保存完整插补模型，且严禁把目标列 $y$ 混入插补特征 |

输入特征缺失与目标标签缺失必须严格区分：特征缺失可在训练集拟合填补规则后补齐，而监督学习的**目标标签缺失**通常应从训练损失与评估集中排除并报告有效样本数——把算法估出的伪标签当作真值计分，会直接扭曲离线评估结论。

## 特征缩放与偏态分布变换

当不同特征的量纲相差几个数量级（例如“卧室数量”在 1～5 之间，“建筑面积”在 30～300 之间，“年收入”在 $10^5$ 量级），对尺度敏感的算法会出现明显退化：

- **基于梯度优化的模型**（线性回归、逻辑回归、神经网络）：损失曲面条件数飙升，梯度下降在狭长等高线上剧烈震荡（详见 [微积分、梯度下降与优化器](gradients.md)）。
- **带正则化项的模型**（Ridge、Lasso、SVM）：L1/L2 惩罚直接约束系数大小，若特征未统一尺度，取值范围小的特征被迫拥有大系数而受到更重惩罚（详见 [线性回归与正则化](../02-machine-learning/regression.md)）。
- **基于距离或方差投影的模型**（KNN、K-Means、RBF 核 SVM、PCA）：欧氏距离与方差几乎完全被大数值特征主导。

相对地，单特征按阈值分裂的决策树、随机森林与 GBDT 对特征的严格单调变换不敏感，通常无需强制标准化（仅在混合线性基学习器或可视化需求时处理）。

### 缩放与分布变换方法对比

| 方法 | 数学表达式 | 输出范围与分布特性 | 适用场景与注意边界 |
| :--- | :--- | :--- | :--- |
| **标准化（Z-score）** | $z = \frac{x - \mu}{\sigma}$ | 均值 0、方差 1，不限制上下界 | 线性模型、SVM、PCA、神经网络默认选择；对极端异常值较敏感 |
| **归一化（Min-Max）** | $x' = \frac{x - x_{\min}}{x_{\max} - x_{\min}}$ | 训练集映射到 `[0, 1]` | 图像像素、有界传感器读数；单颗极值会把其余样本压扁，且新样本可能越界 |
| **鲁棒缩放（RobustScaler）** | $x' = \frac{x - \text{median}}{\text{IQR}}$ | 中心为 0，正常区间约在 `[-1, 1]` | 含显著离群点或重尾的业务特征（金额、停留时长） |
| **对数变换（`log1p`）** | $x' = \ln(1 + x)$ | 压缩右偏长尾，要求 $x \ge 0$ | 曝光量、点击数、房价、成交额等跨数量级非负偏态特征 |
| **幂变换（Box-Cox / Yeo-Johnson）** | 极大似然估计参数 $\lambda$ 做幂族变换 | 令偏态分布接近正态 | Box-Cox 要求严格正值 $x > 0$；Yeo-Johnson 支持 0 与负值 |
| **分位数变换** | 将经验累积分布映射为均匀或正态分布 | 强制消除长尾并压平离群点 | 非线性拉齐分布，但会破坏原始数值间距比例，需谨慎用于外推任务 |

### 三种缩放器在含异常值数据上的实测对照

在训练集中放入 7 个正常读数 `[10, 12, 14, 15, 16, 18, 20]` 和 1 个极端异常值 `500.0`，并在包含更大新值 `600.0` 的测试集上使用训练集统计量执行 `transform`：

```python
import math
from statistics import mean, median, pstdev


def quantile_sorted(sorted_vals: list[float], q: float) -> float:
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (pos - lo) * (sorted_vals[hi] - sorted_vals[lo])


train = [10.0, 12.0, 14.0, 15.0, 16.0, 18.0, 20.0, 500.0]
test = [12.0, 18.0, 25.0, 600.0]

mu, sigma = mean(train), pstdev(train) or 1.0
std_train = [round((x - mu) / sigma, 3) for x in train]
std_test = [round((x - mu) / sigma, 3) for x in test]

lo, hi = min(train), max(train)
span = (hi - lo) or 1.0
mm_train = [round((x - lo) / span, 3) for x in train]
mm_test = [round((x - lo) / span, 3) for x in test]

s_train = sorted(train)
med = median(s_train)
iqr = (quantile_sorted(s_train, 0.75) - quantile_sorted(s_train, 0.25)) or 1.0
rob_train = [round((x - med) / iqr, 3) for x in train]
rob_test = [round((x - med) / iqr, 3) for x in test]

print("原始 train:", train)
print("Standard :", std_train)
print("MinMax   :", mm_train)
print("Robust   :", rob_train)
print("原始 test :", test)
print("Standard :", std_test)
print("MinMax   :", mm_test)
print("Robust   :", rob_test)
```

输出：

```text
原始 train: [10.0, 12.0, 14.0, 15.0, 16.0, 18.0, 20.0, 500.0]
Standard : [-0.409, -0.397, -0.384, -0.378, -0.372, -0.359, -0.347, 2.645]
MinMax   : [0.0, 0.004, 0.008, 0.01, 0.012, 0.016, 0.02, 1.0]
Robust   : [-1.1, -0.7, -0.3, -0.1, 0.1, 0.5, 0.9, 96.9]
原始 test : [12.0, 18.0, 25.0, 600.0]
Standard : [-0.397, -0.359, -0.316, 3.269]
MinMax   : [0.004, 0.016, 0.031, 1.204]
Robust   : [-0.7, 0.5, 1.9, 116.9]
```

单个极端值 `500.0` 使 `MinMaxScaler` 把前 7 个正常样本全部挤压在 `[0.0, 0.02]` 的窄缝内，测试集的 `600.0` 还超出了 `1.0`（变为 `1.204`）；`StandardScaler` 同样把全部正常样本拉到了负半轴 `[-0.409, -0.347]`。只有 `RobustScaler` 保持正常样本分布在 `[-1.1, 0.9]` 的可读范围内，同时将离群点清晰暴露在 `96.9` 与 `116.9`。若训练集标准差或极差为 0（常量列），用 `or 1.0` 可避免除零，但更应在特征筛选阶段直接剔除无信息量的常量列。

## 类别特征与周期特征编码

类别字段分为两类：**标称类别（Nominal）**不存在天然大小顺序（如城市、渠道、天气），**序数类别（Ordinal）**具有明确等级顺序（如学历、会员等级）。若把无序的晴天、雨天、雾天简单编成 `0, 1, 2`，线性模型会把“雾天减雨天”与“雨天减晴天”强行解释为等距增长。

### 类别编码方法对比

| 编码方式 | 适用特征 | 核心机制 | 主要取舍与工程要点 |
| :--- | :--- | :--- | :--- |
| **独热编码（One-Hot）** | 低基数标称特征（如 $< 20$ 类） | 每类占一个 0/1 指示列 | 无虚假顺序假设；无正则化的线性回归需丢弃一列（`drop_first`）避免完全共线性；线上遇未见类别可输出全零或独立未知列 |
| **序数编码（Ordinal）** | 序数类别 | 按业务等级映射为 `0, 1, 2, ...` | 保持维度为 1，但隐含相邻等级间隔相等，需在文档与字典中固定顺序 |
| **频次编码（Frequency）** | 中高基数类别 | 用该类别在训练集中的出现次数或占比替代 | 维度不变且不依赖标签，适合树模型；但不同类别出现频次相同时会发生碰撞 |
| **哈希编码（Feature Hashing）** | 超高基数（用户 ID、URL、词项） | 通过哈希函数将字符串映射进固定 $B$ 维槽位 | 无需保存词表、天然支持未见类别；存在哈希冲突且难以反查特征解释 |
| **目标编码（Target Encoding）** | 高基数类别（邮编、商户 ID） | 用训练集该类别对应的目标均值替代 | 强表达力但极易过拟合和泄露，必须施加**先验平滑**并在训练集内部采用**折外（Out-of-Fold）计算** |

带经验贝叶斯先验平滑的目标编码公式为：

$$
\hat{y}_c = \frac{n_c \bar{y}_c + m \bar{y}_{\text{global}}}{n_c + m}
$$

其中 $n_c$ 与 $\bar{y}_c$ 是类别 $c$ 在训练折中的样本数与目标均值，$\bar{y}_{\text{global}}$ 是全局目标均值，$m > 0$ 为平滑强度。当某类别样本充足（$n_c \gg m$）时，编码贴近类别自身均值 $\bar{y}_c$；当某类别极罕见（$n_c$ 很小甚至为 0）时，编码自动向全局先验 $\bar{y}_{\text{global}}$ 收缩，避免小样本噪声误导模型。

### 周期特征的圆周编码

小时（0～23）、星期（0～6）、月份（1～12）属于环形周期变量。直接按整数输入时，23 点与 0 点数值相距 23，实际在时间轴上只差 1 小时。将周期为 $T$ 的时刻 $t$ 映射为单位圆上的二维坐标，可同时保住相邻性与唯一性：

$$
t_{\sin} = \sin\!\left(\frac{2\pi t}{T}\right), \qquad
t_{\cos} = \cos\!\left(\frac{2\pi t}{T}\right)
$$

必须成对提供 $\sin$ 和 $\cos$ 两列，单用 $\sin$ 会令对称时刻（如 3 点与 9 点）撞成同一数值。

```python
import math
from statistics import mean


class OneHotEncoder:
    def __init__(self) -> None:
        self.categories: list[str] = []

    def fit(self, values: list[str]) -> "OneHotEncoder":
        self.categories = sorted(set(values))
        return self

    def transform(self, values: list[str]) -> list[list[int]]:
        index = {cat: i for i, cat in enumerate(self.categories)}
        rows: list[list[int]] = []
        for v in values:
            row = [0] * len(self.categories)
            if v in index:
                row[index[v]] = 1
            rows.append(row)
        return rows


ohe = OneHotEncoder().fit(["rain", "sunny", "fog"])
print("词表顺序:", ohe.categories)
print("编码结果:", ohe.transform(["sunny", "rain", "snow"]))


def smoothed_target_encode(
    cats: list[str], targets: list[float], smooth_m: float = 5.0
) -> tuple[dict[str, float], float]:
    global_mean = mean(targets)
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for c, y in zip(cats, targets):
        sums[c] = sums.get(c, 0.0) + y
        counts[c] = counts.get(c, 0) + 1
    mapping = {
        c: (sums[c] + smooth_m * global_mean) / (counts[c] + smooth_m)
        for c in sorted(counts)
    }
    return mapping, global_mean


enc_map, g_mean = smoothed_target_encode(
    ["A"] * 10 + ["B"] * 2,
    [1, 1, 1, 1, 0, 1, 1, 0, 1, 1, 0, 0],
    smooth_m=5.0,
)
print(f"全局均值={g_mean:.3f}")
print("平滑编码映射:", {k: round(v, 3) for k, v in enc_map.items()})


def cyclical_hour(h: int) -> tuple[float, float]:
    angle = 2.0 * math.pi * h / 24.0
    return math.sin(angle), math.cos(angle)


def dist(p: tuple[float, float], q: tuple[float, float]) -> float:
    return math.hypot(p[0] - q[0], p[1] - q[1])


h23, h0, h1 = cyclical_hour(23), cyclical_hour(0), cyclical_hour(1)
print(f"圆周距离 dist(23h, 0h)={dist(h23, h0):.4f}, dist(0h, 1h)={dist(h0, h1):.4f}")
```

输出：

```text
词表顺序: ['fog', 'rain', 'sunny']
编码结果: [[0, 0, 1], [0, 1, 0], [0, 0, 0]]
全局均值=0.667
平滑编码映射: {'A': 0.756, 'B': 0.476}
圆周距离 dist(23h, 0h)=0.2611, dist(0h, 1h)=0.2611
```

未在训练集出现过的 `"snow"` 安全编码为全零向量，不会触发运行时键错误；仅出现 2 次且经验均值为 `0.0` 的类别 `"B"` 在 `m=5.0` 平滑后被拉向全局先验 `0.667`（得到 `0.476`），而出现 10 次的 `"A"` 则主要保留自身经验均值 `0.8` 的信息（`0.756`）；23 点与 0 点的欧氏距离与 0 点到 1 点的距离严格相等。

## 特征构造与特征选择

好的特征往往比调换复杂模型带来更稳定的增益，因为特征直接决定了学习算法能以多低的复杂度表达目标规律。

### 常见特征构造思路

| 构造维度 | 典型变换示例 | 解决的建模瓶颈 |
| :--- | :--- | :--- |
| **比率与差值** | 房龄 = 当前年 − 建成年；利润率 = (售价 − 成本) / 售价；人均面积 = 面积 / 卧室数 | 线性模型与树模型难以直接用单次线性组合或轴对齐切分表达比值关系 |
| **交互与多项式特征** | 构造 $x_1 x_2$、$x_1^2$ 等二阶项 | 让线性模型拟合特征协同效应与曲线趋势；注意维度按 $O(d^2)$ 膨胀，需配合正则化 |
| **时间与行为聚合** | 是否周末、距上次活跃天数、过去 7 天滑动均值/计数 | 将原始时间戳与事件流浓缩为当前预测时刻可见的状态摘要 |
| **数值分箱（Binning）** | 等宽分箱、等频分箱（分位数切分）或按业务阈值分段 | 缓和测量噪声、吸收局部非线性；分箱边界同样只能在训练集上确定 |

### 特征选择三大路线

盲目堆砌大量衍生特征会引入多重共线性、拖慢训练并提高过拟合风险。常见特征筛选方法分为三类：

| 路线 | 代表方法 | 核心机制 | 优点与局限 |
| :--- | :--- | :--- | :--- |
| **过滤法（Filter）** | 方差阈值、皮尔逊/斯皮尔曼相关系数、互信息、ANOVA F 值、卡方检验 | 按统计量逐列打分过滤，不依赖下游模型 | 极快，适合做粗筛去噪；无法衡量多特征联合交互效果 |
| **封装法（Wrapper）** | 递归特征消除（RFE）、前向/后向序列选择（SFS） | 反复训练下游模型，直接依据验证集得分增删子集 | 与最终模型高度契合；搜索空间大、计算昂贵，在小样本上容易对验证集过拟合 |
| **嵌入法（Embedded）** | Lasso（L1 正则化）、ElasticNet、树模型分裂增益与排列重要性 | 在训练模型的同时自动压低或淘汰无用特征权重 | 兼顾效率与建模相关性；存在强相关特征组时，L1 或树分裂重要性会在相关列间随机分摊权重 |

## 防数据泄露与 `fit` / `transform` 原则

**数据泄露（Data Leakage）**指训练阶段或预处理阶段直接或间接使用了预测时刻不可获得的信息，造成离线验证指标虚高、上线表现骤降。除目标泄露（把结果发生后才生成的字段混入特征，如用“退款到账时间”预测“下单时是否会退货”）外，最隐蔽的来源就是预处理阶段的统计量泄露。

```mermaid
flowchart LR
    Raw["原始数据集"] --> Split["先执行训练/验证/测试划分"]
    Split --> Train["训练集（或交叉验证训练折）"]
    Split --> Valid["验证集 / 测试集 / 线上样本"]
    Train --> Fit["fit: 仅用训练数据估计中位数、均值、标准差、词表"]
    Fit --> Params["冻结的预处理参数"]
    Params --> T1["transform: 变换训练集"]
    Params --> T2["transform: 变换验证与测试集"]
```

核心纪律只有两条：

1. **先划分，再拟合**：先按任务形态完成划分（随机、分层、按对象分组或按时间切分，见 [泛化、划分与模型选择](../02-machine-learning/validation.md)），再只在训练集上调用 `fit()` 估计填补值、缩放参数、分箱边界、类别词表与特征选择掩码；验证集、测试集和线上输入只允许调用冻结参数后的 `transform()`。
2. **交叉验证逐折独立拟合**：K 折交叉验证中，每一折都有独立的训练子集，填补器、缩放器、目标编码器乃至特征选择器都必须在每一折内部重新 `fit`，绝不能在划分前对整张表做一次预处理再切 K 折。

### 无泄露流水线与全量拟合泄露对照

下面构建一个最小预处理流水线 `ImputeAndScale`（中位数填补 + 缺失指示器 + 标准化），固定训练读数 `[10.0, None, 12.0, 14.0]`，比较严格仅用训练集 `fit` 与“先拼接验证集再 `fit`”对同一个样本 `12.0` 的映射变化：

```python
from statistics import mean, median, pstdev


class ImputeAndScale:
    def __init__(self) -> None:
        self.fill_value = 0.0
        self.center = 0.0
        self.scale = 1.0

    def fit(self, values: list[float | None]) -> "ImputeAndScale":
        observed = [x for x in values if x is not None]
        self.fill_value = median(observed)
        filled = [self.fill_value if x is None else x for x in values]
        self.center = mean(filled)
        self.scale = pstdev(filled) or 1.0
        return self

    def transform(self, values: list[float | None]) -> list[tuple[float, int]]:
        rows: list[tuple[float, int]] = []
        for x in values:
            val = self.fill_value if x is None else x
            rows.append((round((val - self.center) / self.scale, 3), int(x is None)))
        return rows


train_raw: list[float | None] = [10.0, None, 12.0, 14.0]
valid_normal: list[float | None] = [None, 16.0, 12.0]
valid_spike: list[float | None] = [None, 120.0, 100.0]

pipe = ImputeAndScale().fit(train_raw)
print("无泄露 train 编码:", pipe.transform(train_raw))
print("无泄露 valid 编码:", pipe.transform(valid_normal))

leaky_normal = ImputeAndScale().fit(train_raw + valid_normal)
leaky_spike = ImputeAndScale().fit(train_raw + valid_spike)
print("正确 fit(train) 时 12.0 映射为:", pipe.transform([12.0])[0])
print("泄露(正常valid) 时 12.0 映射为:", leaky_normal.transform([12.0])[0])
print("泄露(峰值valid) 时 12.0 映射为:", leaky_spike.transform([12.0])[0])
```

输出：

```text
无泄露 train 编码: [(-1.414, 0), (0.0, 1), (0.0, 0), (1.414, 0)]
无泄露 valid 编码: [(0.0, 1), (2.828, 0), (0.0, 0)]
正确 fit(train) 时 12.0 映射为: (0.0, 0)
泄露(正常valid) 时 12.0 映射为: (-0.324, 0)
泄露(峰值valid) 时 12.0 映射为: (-0.646, 0)
```

在无泄露管道中，真实的 `12.0` 被编码为 `(0.0, 0)`，缺测填补出的 `12.0` 被编码为 `(0.0, 1)`，二者保持可区分；并且无论验证集分布怎样变化，训练样本 `12.0` 的特征表示始终稳定在 `(0.0, 0)`。一旦把验证集并入 `fit`，未来样本的峰值会把历史训练样本的特征值整体改写为 `(-0.646, 0)`，泄露了当时不可能知道的未来分布信息。

### 现代 `scikit-learn` 工程管道示例

在工程项目中，应把全部预处理步骤封装进 `ColumnTransformer` 与 `Pipeline`（需安装 `scikit-learn>=1.4`），将其作为单一估计器传入 `cross_val_score` 或网格搜索，从接口层面阻断跨折泄露：

```python
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.model_selection import KFold, cross_val_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, RobustScaler

num_cols = ["area_sqm", "house_age", "monthly_rent"]
cat_cols = ["district", "heating_type"]

num_pipe = Pipeline(
    [
        ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
        ("scaler", RobustScaler()),
    ]
)

cat_pipe = Pipeline(
    [
        ("imputer", SimpleImputer(strategy="constant", fill_value="MISSING")),
        ("encoder", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
    ]
)

preprocessor = ColumnTransformer(
    [
        ("num", num_pipe, num_cols),
        ("cat", cat_pipe, cat_cols),
    ]
)

model_pipe = Pipeline(
    [
        ("prep", preprocessor),
        ("reg", Ridge(alpha=1.0)),
    ]
)

# 交叉验证会在每一折自动仅用训练折调用 preprocessor.fit_transform，再用冻结参数 transform 验证折
# scores = cross_val_score(model_pipe, X_train, y_train, cv=KFold(n_splits=5, shuffle=True, random_state=42))
```

> 线上部署推理服务时，应将整个已拟合的 `Pipeline`（含缺失填补值、缩放器、类别词表与下游模型）打包为同一版本产物序列化加载，避免离线训练与线上特征计算逻辑出现代码漂移（Training-Serving Skew）。

## 习题

??? question "习题 1：时间序列插值与目标缺失中的泄露判断"

    某监测系统按 5 分钟间隔采集数据，`08:05` 的读数缺失，已知 `08:00` 为 `38`、`08:10` 为 `42`。

    1. 若任务是在 `08:05` 实时预测 `08:10` 的流量，能否用 `08:00` 与 `08:10` 的前后线性插值均值 `40` 来填补 `08:05` 的输入特征？若任务是事后做历史可视化报表呢？
    2. 若缺失的不是输入特征，而是监督学习要预测的目标标签 $y$，能否用训练集标签中位数填补后再计算验证集 MAE？

    ??? note "参考解答"

        1. 实时预测场景下**不能**使用前后均值插值：在 `08:05` 发起预测时，`08:10` 的观测尚未发生，借用未来值填补属于典型的时间穿越泄露；实时推理只能采用前向填充（如沿用 `08:00` 的读数）或训练期历史统计值，同时附加缺失值指示器。若是离线事后绘制历史趋势图，则允许双边插值并显式标注插补区间。
        2. **不能**填补缺失的目标标签来参与验证计分。监督评估衡量的是模型预测与真实观测的偏差；把人为估出的中位数当作真值，会扭曲评估指标并偏袒输出靠近中位数的模型。正确做法是在训练损失与评估计分中排除标签缺失样本，同时如实汇报有效样本数与缺失比例。

??? question "习题 2：手算带先验平滑的目标编码与平滑因子作用"

    某二分类训练折的全局正例率为 $\bar{y}_{\text{global}} = 0.20$。其中：

    - 高频类别 `C1` 出现 $n_1 = 100$ 次，正例 40 次；
    - 罕见类别 `C2` 出现 $n_2 = 1$ 次，正例 1 次；
    - 验证集中出现训练集未见过的新类别 `C3`（$n_3 = 0$）。

    取平滑系数 $m = 10$，分别计算 `C1`、`C2`、`C3` 的平滑目标编码值，并说明若将 $m$ 设为 `0` 会带来什么风险。

    ??? note "参考解答"

        代入公式 $\hat{y}_c = \frac{n_c \bar{y}_c + m \bar{y}_{\text{global}}}{n_c + m}$：

        - `C1`：$\frac{40 + 10 \times 0.20}{100 + 10} = \frac{42}{110} \approx 0.3818$（非常接近其经验均值 `0.40`）；
        - `C2`：$\frac{1 + 10 \times 0.20}{1 + 10} = \frac{3}{11} \approx 0.2727$（从极端的 `1.0` 被强力拉回全局先验 `0.20` 附近）；
        - `C3`：$\frac{0 + 10 \times 0.20}{0 + 10} = 0.2000$（自然退化为全局先验均值）。

        若令 $m = 0$（不做平滑），单次出现的 `C2` 会直接获得极端编码 `1.0`，模型会把单样本偶然噪声当成强规律导致严重过拟合；同时未见类别 `C3` 会触发 `0 / 0` 除零异常，不得不额外编写兜底分支。

??? question "习题 3：实现折外（Out-of-Fold）目标编码并与折内编码对比"

    给定 8 条训练样本的类别 `cats = ["u1", "u2", "A", "A", "A", "A", "B", "B"]`、二元标签 `y = [1.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0]` 以及 2 折索引 `folds = [[0, 2, 5, 6], [1, 3, 4, 7]]`（注意 `u1` 与 `u2` 均仅出现 1 次）。用纯标准库分别实现：

    1. 直接在全训练集上计算平滑目标编码（折内编码，`m = 2.0`）；
    2. 严格仅用另一折数据为当前折计算编码的折外编码器（`m = 2.0`）。

    打印两种结果，并解释为何折内编码会导致唯一 ID 类别产生严重的标签泄露。

    ??? note "参考解答"

        ```python
        from statistics import mean

        cats = ["u1", "u2", "A", "A", "A", "A", "B", "B"]
        y = [1.0, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0]
        folds = [[0, 2, 5, 6], [1, 3, 4, 7]]


        def encode_infold(cats: list[str], y: list[float], m: float = 2.0) -> list[float]:
            g = mean(y)
            out: list[float] = []
            for c in cats:
                vals = [yi for ci, yi in zip(cats, y) if ci == c]
                out.append(round((sum(vals) + m * g) / (len(vals) + m), 4))
            return out


        def encode_oof(
            cats: list[str], y: list[float], folds: list[list[int]], m: float = 2.0
        ) -> list[float]:
            out = [0.0] * len(cats)
            for val_idx in folds:
                val_set = set(val_idx)
                tr_idx = [i for i in range(len(cats)) if i not in val_set]
                g = mean(y[i] for i in tr_idx)
                for i in val_idx:
                    c = cats[i]
                    vals = [y[j] for j in tr_idx if cats[j] == c]
                    out[i] = round((sum(vals) + m * g) / (len(vals) + m), 4)
            return out


        print("折内编码:", encode_infold(cats, y, m=2.0))
        print("折外编码:", encode_oof(cats, y, folds, m=2.0))
        ```

        输出：

        ```text
        折内编码: [0.6667, 0.3333, 0.6667, 0.6667, 0.6667, 0.6667, 0.25, 0.25]
        折外编码: [0.5, 0.5, 0.75, 0.5, 0.5, 0.75, 0.3333, 0.3333]
        ```

        在折内编码中，仅出现一次的 `u1`（标签 `1.0`）与 `u2`（标签 `0.0`）各自把自己的真实标签写进了特征，分别得到 `0.6667` 和 `0.3333`，下游模型只需按该列设阈值即可完美记忆训练集 ID，但在未见过的测试 ID 上彻底失效。采用折外编码后，`u1` 与 `u2` 在另一折均未出现，因此统一回退到对方训练折的先验均值 `0.5`，阻断了自身标签泄露，而高频类别 `A` 与 `B` 仍保留了跨折有效的统计信号。

## 参考资料

- [ApXML：数据清洗与预处理入门](https://apxml.com/zh/courses/intro-data-cleaning-preprocessing)
- [ApXML：特征工程介绍](https://apxml.com/zh/courses/intro-feature-engineering)
- [scikit-learn User Guide: Preprocessing data](https://scikit-learn.org/stable/modules/preprocessing.html)
- [scikit-learn User Guide: Imputation of missing values](https://scikit-learn.org/stable/modules/impute.html)
- [scikit-learn User Guide: Pipelines and composite estimators](https://scikit-learn.org/stable/modules/compose.html)
- [James, Witten, Hastie, Tibshirani & Taylor (2023), *An Introduction to Statistical Learning with Applications in Python*](https://www.statlearning.com/)
