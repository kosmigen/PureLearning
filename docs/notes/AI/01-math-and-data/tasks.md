# 从问题到样本

本文整理如何将现实业务或科学问题形式化为机器学习任务，涵盖学习范式划分、样本粒度与特征标签定义、时序点时对齐、数据集划分策略，以及数据泄露的典型形态与工程防范。文中可运行代码均基于 Python 3.14 标准库实测验证；少量工程流水线示例标注了 `scikit-learn` 依赖。

## 规则编程与机器学习的边界

传统程序与机器学习系统的根本差异在于“规则从哪里来”：

- **显式规则编程**：开发者根据领域知识把判断条件写死在代码里，输入数据经过确定规则直接产出结果。
- **机器学习**：给定输入特征与学习信号（历史标签、数据结构或环境反馈），由优化算法在假设空间里拟合函数 $f_\theta$，使模型在未见样本上做出泛化预测。

```mermaid
flowchart LR
    subgraph Rule["传统规则编程"]
        R1["输入数据"] --> R3["显式规则程序"]
        R2["人工编写规则"] --> R3
        R3 --> R4["输出结果"]
    end
    subgraph ML["机器学习工作流"]
        M1["问题定义与样本构造"] --> M2["数据划分与特征流水线"]
        M2 --> M3["训练拟合参数"]
        M3 --> M4["验证调参与阈值选定"]
        M4 --> M5["测试评估与上线监控"]
    end
```

并非所有问题都适合交给机器学习。判断是否立项前，可以先对照四个工程边界：

| 评估维度 | 优先使用显式规则 | 优先使用机器学习 |
| :--- | :--- | :--- |
| 规则复杂度 | 条件少、边界清晰（税率阶梯、协议校验位） | 交互维度高、难用手工枚举（视觉识别、垃圾邮件、需求预测） |
| 环境演化 | 业务口径长期固定 | 分布随季节、对手策略或用户行为持续漂移 |
| 数据与标签 | 历史样本极少，或无法稳定回收真实结果 | 能积累足量、口径一致的历史观测 |
| 容错与可审计性 | 要求 100% 确定性与逐条可追溯（账务清算） | 允许概率性误差，且能通过阈值与人工复核兜底 |

确定需要机器学习后，第一步并不是挑选算法，而是把模糊的业务目标翻译成**任务类型、样本粒度、输入特征、监督信号与评估口径**五个可落地要素。

## 学习范式与任务建模

学习范式由“训练信号的来源”决定，任务类型则由“模型输出的形式”决定。同一份业务日志往往可以拆解成完全不同的学习任务。

### 五种主要学习范式

| 学习范式 | 训练数据形态 | 学习目标 | 典型任务 |
| :--- | :--- | :--- | :--- |
| 监督学习 | 带标签样本 $\{(\mathbf{x}_i, y_i)\}_{i=1}^n$ | 拟合从输入到目标的映射 $f: \mathcal{X} \to \mathcal{Y}$ | 回归、二分类/多分类、多标签分类、排序 |
| 无监督学习 | 仅含特征 $\{\mathbf{x}_i\}_{i=1}^n$ | 挖掘数据内在分组、低维流形或密度结构 | 聚类、降维（PCA）、异常检测、密度估计 |
| 自监督学习 | 未标注原始数据，由程序自动构造代理目标 | 用输入的一部分预测另一部分，或拉近同源视图表示 | 下一词元预测、掩码语言/图像建模、对比学习 |
| 半监督学习 | 少量有标签样本 + 大量无标签样本 | 利用无标签数据的分布几何辅助决策边界学习 | 伪标签训练、一致性正则化 |
| 强化学习 | 状态、动作、奖励交互轨迹 $(s_t, a_t, r_t, s_{t+1})$ | 学习策略 $\pi(a \mid s)$ 以最大化长期折扣累积回报 | 博弈控制、动态定价、多步对话偏好对齐 |

在现代深度学习中，自监督学习与监督学习常串联使用：先在海量无标注语料或图像上通过自监督预训练得到通用表示，再在少量带标注任务数据上做监督微调。此外，“生成式”描述的是模型输出形态（生成文本、图像或序列），与“监督/自监督/强化”并不互斥——例如指令微调本质上是对生成式模型施加监督学习，对齐阶段则常引入强化学习。

### 同一份记录，拆解不同目标

以电商平台的交易与浏览日志为例，同一批底层记录可以形式化为五类任务：

| 业务问题 | 任务类型 | 模型输出 $\hat{y}$ | 标签与学习信号 |
| :--- | :--- | :--- | :--- |
| 预测未来 7 天单店销售额 | 回归 | 连续实数 $\hat{y} \in \mathbb{R}_{\ge 0}$ | 事后统计的 7 天实付总额 |
| 判断某笔支付是否属于盗刷 | 二分类 | 概率估计 $\hat{p} \in [0, 1]$，再按阈值 $\tau$ 决策 | 事后拒付/风控核实结果 $y \in \{0, 1\}$ |
| 自动识别商品所属三级类目 | 多分类 | $C$ 维概率分布 $\hat{\mathbf{p}} \in \Delta^{C-1}$ | 审核确认的类目编号 $y \in \{0, \dots, C-1\}$ |
| 将活跃用户按消费习惯分群 | 聚类（无监督） | 簇编号或隶属概率 | 无预设标签，按特征空间距离或密度成簇 |
| 根据历史点击序列预测下一次浏览商品 | 自监督序列建模 | 候选商品的条件概率分布 | 序列自身的下一个点击事件 |

分类任务在工程上应严格区分**概率输出**与**离散决策**两步：模型先输出条件概率估计 $\hat{p} = P(y=1 \mid \mathbf{x})$，再由业务代价决定拦截阈值 $\tau$。若漏掉一笔欺诈损失 500 元、误拦一笔正常订单的客服成本为 5 元，只需调低阈值 $\tau$ 即可调整召回与误报权衡，而不必因为代价比例微调就重训模型。回归、分类与聚类的算法细节见 [回归](../02-machine-learning/regression.md)、[分类](../02-machine-learning/classification.md) 与 [聚类](../02-machine-learning/clustering.md)。

## 样本、特征与标签

### 样本粒度与矩阵表示

一个**样本**（也称实例或观测）是模型进行一次预测或计算损失的基本单位，通常对应结构化数据表中的一行。建模前必须显式锁定样本粒度：

- 预测单笔交易风险：一行对应一笔订单；
- 预测用户次月流失：一行对应一个“(用户, 统计月末)”快照；
- 预测传感器未来读数：一行对应一个“(设备, 决策时刻)”滑动窗口。

在监督学习中，数据集包含 $n$ 个样本，每个样本由 $d$ 维特征向量 $\mathbf{x}_i \in \mathbb{R}^d$ 和对应标签 $y_i$ 组成。把所有样本按行堆叠就得到特征矩阵 $X \in \mathbb{R}^{n \times d}$ 和标签向量 $\mathbf{y} \in \mathbb{R}^n$：

$$
X = \begin{bmatrix}
x_{1,1} & x_{1,2} & \cdots & x_{1,d} \\
x_{2,1} & x_{2,2} & \cdots & x_{2,d} \\
\vdots & \vdots & \ddots & \vdots \\
x_{n,1} & x_{n,2} & \cdots & x_{n,d}
\end{bmatrix},
\qquad
\mathbf{y} = \begin{bmatrix}
y_1 \\ y_2 \\ \vdots \\ y_n
\end{bmatrix}
$$

线性代数视角下矩阵乘法与张量轴的约定见 [向量、矩阵与张量](vectors.md)。

### 特征类型与表示方式

**特征**（又称自变量、预测变量或属性）是决策时刻能够观测到的输入信息。不同类型特征需要匹配不同的编码与预处理方式：

| 特征类型 | 例子 | 常见数值化处理 | 易错点 |
| :--- | :--- | :--- | :--- |
| 连续数值 | 房屋面积、交易金额、响应耗时 | 标准化、稳健缩放或对数变换 | 重尾分布未变换导致梯度或距离失衡 |
| 离散计数 | 近 7 天登录次数、卧室数量 | 直接保留、分箱或率值化 | 把计数除数可能为零的比率直接相除 |
| 无序类别 | 城市、支付渠道、设备型号 | 独热编码、目标编码（需防泄露）或嵌入 | 赋予任意整数编号使线性模型误认大小序 |
| 有序类别 | 会员等级、风险评级（低/中/高） | 保留单调序的整数映射 | 忽略相邻等级间隔不等距的假设 |
| 周期与时间 | 小时、星期几、距上次购买天数 | 正弦/余弦周期编码、相对时长差 | 直接把 23 点与 0 点当成相距 23 的线性值 |
| 非结构化原始数据 | 文本、图像像素、音频波形 | 词元化、CNN/Transformer 端到端提取 | 传统表格模型直接拼接高维稀疏向量易过拟合 |

具体缺失值处理、特征缩放与编码方法在 [数据预处理](preprocessing.md) 展开；表格级清洗与连接校验也可参考 [NumPy 数组与 pandas 表格](../../Python/05-applications/02-data-and-analytics/01-numpy-and-tabular-data.md)。

### 标签来源与构造质量

**标签**（又称目标变量或响应变量）决定了模型的优化上限。实际项目中标签通常来自三条路径：

1. **业务回流日志**：点击、转化、退货、贷款 90 天逾期。优势是规模大、成本低；难点在于存在**延迟回流**（今天放的贷款要 90 天后才确认是否逾期）和**选择偏差**（被风控拒掉的申请永远不会产生履约标签）。
2. **人工专家标注**：医学影像病灶、内容合规审核、指令回答打分。需要制定明确的标注指南，并通过多人交叉标注的一致性指标（如 Cohen's $\kappa$）控制标签噪声。
3. **代理标签与自监督目标**：真实指标太稀疏或延迟过长时，常用短期代理指标（如“播放完播率”代理“长期留存”），但必须警惕代理指标与最终目标脱节。

### 决策时刻、滑动窗口与点时对齐

对任何带时间维度的问题，样本能否合法进入训练集，取决于**决策时刻** $t$：特征 $\mathbf{x}_t$ 只能包含在时刻 $t$ 已经到达系统的信息，标签 $y_t$ 则是时刻 $t$ 之后才揭晓的结果。

考虑长度为 $N$ 的等间隔单实体观测序列 $v_0, v_1, \dots, v_{N-1}$。若设定回看窗口长度为 $L$、预测时距为 $h$（即在时刻 $t$ 用过去 $L$ 个读数 $[v_{t-L+1}, \dots, v_t]$ 预测未来 $v_{t+h}$），则：

- 第一个合法预测位置为 $t = L - 1$（保证左侧恰有 $L$ 个历史点）；
- 最后一个合法预测位置为 $t = N - 1 - h$（保证右侧存在目标 $v_{t+h}$）；
- 最多可构造的有效样本数为 $\max(0, N - L - h + 1)$。

如果数据包含多个实体（如多座门店、多台设备），切窗前必须**先按实体分组、再按时间戳升序排列**，并检查时间步是否连续，防止相邻门店的序列首尾拼接成伪样本。

更隐蔽的一类时间错位来自**事件发生时间**（`event_time`）与**系统可用时间**（`available_at`）的延迟。例如某异常事件实际发生在 07:58，但上游日志直到 08:03 才写入数仓。如果在 08:00 做实时预测，系统此时并不知道该事件已经发生；离线构造特征时若按 `event_time <= 08:00` 关联，就会把未来信息写进历史样本。正确的做法是按 `available_at <= decision_time` 做**点时对齐**（Point-in-Time Join）。

下面用纯标准库演示按实体分组的滑动窗口构造，以及按发生时间与按入库时间关联的差异：

```python
from collections import defaultdict

records = [
    ("S1", 1, 120), ("S1", 2, 135), ("S1", 3, 128), ("S1", 4, 142),
    ("S2", 1, 80),  ("S2", 2, 95),  ("S2", 3, 90),
]


def build_entity_windows(rows, lookback, horizon):
    if lookback < 1 or horizon < 1:
        raise ValueError("lookback 和 horizon 必须为正整数")
    grouped = defaultdict(list)
    for entity, ts, val in rows:
        grouped[entity].append((ts, val))

    samples = []
    for entity, series in grouped.items():
        series.sort(key=lambda item: item[0])
        values = [v for _, v in series]
        times = [t for t, _ in series]
        for idx in range(lookback - 1, len(values) - horizon):
            x_win = values[idx - lookback + 1 : idx + 1]
            y_val = values[idx + horizon]
            samples.append((entity, times[idx], x_win, y_val))
    return samples


for sample in build_entity_windows(records, lookback=2, horizon=1):
    print(sample)

events = [
    {"event_id": "E1", "event_time": "07:58", "available_at": "08:03", "severity": 2},
    {"event_id": "E2", "event_time": "07:50", "available_at": "07:52", "severity": 1},
]
decision_time = "08:00"
wrong_feats = [e["event_id"] for e in events if e["event_time"] <= decision_time]
pit_feats = [e["event_id"] for e in events if e["available_at"] <= decision_time]
print("按发生时间关联(泄露):", wrong_feats)
print("按入库时间关联(合规):", pit_feats)
```

输出：

```text
('S1', 2, [120, 135], 128)
('S1', 3, [135, 128], 142)
('S2', 2, [80, 95], 90)
按发生时间关联(泄露): ['E1', 'E2']
按入库时间关联(合规): ['E2']
```

`S1` 有 4 个读数、生成 `4 - 2 - 1 + 1 = 2` 个样本，`S2` 有 3 个读数、生成 `1` 个样本，两者互不串联。点时关联把 08:03 才入库的 `E1` 排除在 08:00 的特征之外，使离线训练样本与线上推理时刻看到的信息保持一致。

## 参数、超参数与泛化目标

构造好样本后，训练的直接目标是最小化训练集上的经验损失，但真正的工程目标是**降低未见数据上的泛化误差**。这里需要区分两类控制模型行为的量：

- **模型参数**（Parameters）：在训练阶段由优化算法根据训练数据自动拟合。例如线性模型里的权重 $\mathbf{w}$ 和偏置 $b$、决策树的分裂阈值、神经网络各层的权重矩阵。
- **超参数**（Hyperparameters）：在训练开始前设定，用于约束模型容量或优化过程，无法直接通过最小化训练损失来选定。例如正则化强度 $\lambda$、学习率 $\eta$、决策树最大深度、K-Means 的簇数 $K$，以及前面提到的滑窗长度 $L$。

模型容量过小时会出现**欠拟合**（高偏差）：训练集和验证集误差都高，模型连基本趋势都拟合不住。容量过大或训练过度时会出现**过拟合**（高方差）：训练误差持续下降，但验证误差由降转升，模型开始记忆训练集特有的噪声。因此不能用训练集上的得分作为选型和验收依据，必须建立严格的数据集划分机制。

## 数据集划分原则

### 训练集、验证集与测试集的职责隔离

标准实验流程将数据划分为互不相交的三份：

| 子集 | 常见占比（中小型数据） | 允许执行的操作 | 禁止执行的操作 |
| :--- | :--- | :--- | :--- |
| 训练集（Train） | 60%–80% | 拟合模型参数；拟合缩放器、填充值、编码表、特征选择 | 充当最终泛化能力汇报指标 |
| 验证集（Validation） | 10%–20% | 比较候选模型、调节超参数、早停、选择分类决策阈值 | 直接参与参数梯度更新或统计量拟合 |
| 测试集（Test） | 10%–20% | 锁定所有建模决策后做一次性无偏验收 | 根据测试分数反复改特征、改模型或调阈值 |

当数据量达到百万级以上时，不必机械套用 70/15/15：只要验证集和测试集分别拥有数万条代表性样本，足以把指标置信区间压窄到业务可分辨的幅度，就可以把 98% 以上的数据留给训练集。反过来，在样本总数只有几百到几千条的小数据集上，单次固定切分方差较大，可在“训练 + 验证”池内使用 **K 折交叉验证**（K-Fold CV）评估超参数，同时仍保留一份从头到尾未参与调参的独立测试集。交叉验证与模型选择的详细方法见 [模型选择与验证](../02-machine-learning/validation.md)。

### 四种划分策略的适用场景

不同数据结构决定了切分方式，不能一律套用“随机打乱后按比例切分”：

| 划分方式 | 核心约束 | 适用场景 | 误用后果 |
| :--- | :--- | :--- | :--- |
| 简单随机划分 | 样本独立同分布（i.i.d.） | 大规模、类别均衡、无时间依赖的静态样本 | 类别不平衡、实体重复或时序场景下评估失真 |
| 分层划分（Stratified） | 保持各切分中标签比例一致 | 类别不平衡的分类任务（如 1% 欺诈检测） | 某切分正例过少甚至为零，指标剧烈波动 |
| 分组划分（Group） | 同一实体（用户/患者/文档）的所有样本归入同一切分 | 同一主体产生多条记录，上线时要泛化到新主体 | 模型记住个体指纹特征，离线虚高、遇新用户崩盘 |
| 时间划分（Temporal） | 严格按时间顺序切分：过去训练 → 近期验证 → 最新测试 | 时序预测、风控、推荐等存在趋势或概念漂移的业务 | 未来行情与周期规律泄露进训练期，掩盖真实衰减 |

下面用同一份包含 6 位用户、25% 正例率且跨 6 天采集的小数据集，对比四种划分策略的结果差异：

```python
import random

dataset = [
    {"id": 1,  "user": "U1", "day": 1, "y": 0},
    {"id": 2,  "user": "U2", "day": 1, "y": 1},
    {"id": 3,  "user": "U3", "day": 2, "y": 0},
    {"id": 4,  "user": "U1", "day": 2, "y": 0},
    {"id": 5,  "user": "U4", "day": 3, "y": 0},
    {"id": 6,  "user": "U2", "day": 3, "y": 1},
    {"id": 7,  "user": "U5", "day": 4, "y": 0},
    {"id": 8,  "user": "U3", "day": 4, "y": 0},
    {"id": 9,  "user": "U6", "day": 5, "y": 1},
    {"id": 10, "user": "U4", "day": 5, "y": 0},
    {"id": 11, "user": "U5", "day": 6, "y": 0},
    {"id": 12, "user": "U6", "day": 6, "y": 0},
]


def summarize(name, train, test):
    train_users = {r["user"] for r in train}
    test_users = {r["user"] for r in test}
    overlap = sorted(train_users & test_users)
    tr_pos = sum(r["y"] for r in train) / len(train)
    te_pos = sum(r["y"] for r in test) / len(test)
    tr_days = (min(r["day"] for r in train), max(r["day"] for r in train))
    te_days = (min(r["day"] for r in test), max(r["day"] for r in test))
    print(
        f"{name} | 重叠用户={overlap} | "
        f"正例率(训/测)={tr_pos:.2f}/{te_pos:.2f} | "
        f"日期(训/测)={tr_days}/{te_days}"
    )


rng = random.Random(2)
shuffled = list(dataset)
rng.shuffle(shuffled)
summarize("随机划分", shuffled[:8], shuffled[8:])

pos = [r for r in dataset if r["y"] == 1]
neg = [r for r in dataset if r["y"] == 0]
rng = random.Random(2)
rng.shuffle(pos)
rng.shuffle(neg)
summarize("分层划分", pos[:2] + neg[:6], pos[2:] + neg[6:])

users = sorted({r["user"] for r in dataset})
rng = random.Random(2)
rng.shuffle(users)
train_u = set(users[:4])
summarize(
    "分组划分",
    [r for r in dataset if r["user"] in train_u],
    [r for r in dataset if r["user"] not in train_u],
)

ordered = sorted(dataset, key=lambda r: (r["day"], r["id"]))
summarize("时间划分", ordered[:8], ordered[8:])
```

输出：

```text
随机划分 | 重叠用户=['U1', 'U5'] | 正例率(训/测)=0.12/0.50 | 日期(训/测)=(2, 6)/(1, 6)
分层划分 | 重叠用户=['U2', 'U4'] | 正例率(训/测)=0.25/0.25 | 日期(训/测)=(1, 6)/(1, 5)
分组划分 | 重叠用户=[] | 正例率(训/测)=0.25/0.25 | 日期(训/测)=(1, 6)/(1, 6)
时间划分 | 重叠用户=['U4', 'U5'] | 正例率(训/测)=0.25/0.25 | 日期(训/测)=(1, 4)/(5, 6)
```

这组输出清晰暴露了每种策略的取舍：

- **随机划分**同时踩了三处隐患：测试集正例率被拉高到 50%（训练集仅 12.5%）、用户跨集、且用第 6 天的数据去“预测”第 1 天的测试样本。
- **分层划分**稳住了正例率，但仍未解决实体跨集与时间穿越。
- **分组划分**彻底清除了用户重叠，适合评估对“全新未见主体”的泛化能力。
- **时间划分**严格把训练锁在 `(1, 4)`、测试锁在 `(5, 6)`；虽然 `U4`、`U5` 跨期复现，但在面向既有用户预测未来消费或续费的场景中，老用户在新时间窗口再次出现正符合线上真实分布。如果业务既要求面向未来又要求评估冷启动新用户，则需要把时间切分与分组隔离结合起来使用。

## 数据泄露的类型与工程防范

**数据泄露**指训练或评估过程中意外引入了真实预测时刻不可获得的信息。数据泄露最危险之处在于它不会引发代码报错，反而会让验证集和测试集分数“看起来非常理想”，直到上线才暴露断崖式失效。

### 四类高频泄露形态

| 泄露类型 | 常见诱因 | 典型案例 | 防范动作 |
| :--- | :--- | :--- | :--- |
| 目标泄露（Target Leakage） | 特征直接或间接由标签结果派生 | 用“是否发送催收短信”预测贷款违约；用“退货物流单号是否为空”预测订单退货 | 逐列审计特征生成链路与标签的因果先后 |
| 预处理泄露（Train-Test Contamination） | 切分前对全量数据拟合统计量、筛特征或做过采样 | 先全量标准化、中位数填充、TF-IDF 建词表、相关性选特征或 SMOTE 采样，再划分训练/测试集 | 先切分数据集，所有有状态变换只在训练集 `fit`，验证/测试只做 `transform` |
| 时间泄露（Temporal Leakage） | 离线宽表关联了最新状态快照或未来事件 | 拿今天已更新的用户信用等级表去回填半年前的历史订单特征；时序数据随机切分 | 使用双时间戳（`event_time` / `available_at`）做点时快照表与按时间切分 |
| 实体与重复泄露（Group / Duplicate Leakage） | 同一主体多条样本、近似重复数据或先增强后切分 | 先对图像做翻转裁剪扩增再拆训练/验证集；同一患者多张 CT 分散在训练和测试集 | 先按实体分组、去重并切分，数据增强只施加在训练集内部 |

### 量化直觉：预处理泄露如何在纯噪声上造出高准确率

预处理泄露的影响远不止“均值方差差了一点点”。在高维小样本场景（如基因表达、文本词袋、多指标宽表）中，如果在划分训练/测试集之前先对全量数据做特征筛选，即使特征矩阵 $X$ 和标签 $\mathbf{y}$ **完全随机、毫无因果关系**，测试集准确率也会被严重抬高。

下面构造 80 条样本、400 维独立标准正态噪声特征与完全随机的 0/1 标签（真实理论泛化准确率应为 50%），对比“先全量筛选 Top-10 特征再切分”与“切分后仅在训练集筛选 Top-10 特征”的测试结果：

```python
import random
from statistics import mean


def pearson_abs(xs, ys):
    mx, my = mean(xs), mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = sum((x - mx) ** 2 for x in xs) ** 0.5
    dy = sum((y - my) ** 2 for y in ys) ** 0.5
    return abs(num / (dx * dy)) if dx and dy else 0.0


def select_top_k(X_rows, y_vals, k):
    n_features = len(X_rows[0])
    scores = []
    for j in range(n_features):
        col = [row[j] for row in X_rows]
        scores.append((pearson_abs(col, y_vals), j))
    scores.sort(reverse=True)
    return [j for _, j in scores[:k]]


def centroid_accuracy(X_train, y_train, X_test, y_test, cols):
    pos_center = [mean(row[j] for row, y in zip(X_train, y_train) if y == 1) for j in cols]
    neg_center = [mean(row[j] for row, y in zip(X_train, y_train) if y == 0) for j in cols]
    correct = 0
    for row, y in zip(X_test, y_test):
        d_pos = sum((row[j] - c) ** 2 for j, c in zip(cols, pos_center))
        d_neg = sum((row[j] - c) ** 2 for j, c in zip(cols, neg_center))
        pred = 1 if d_pos < d_neg else 0
        correct += int(pred == y)
    return correct / len(y_test)


rng = random.Random(42)
n_samples, n_features = 80, 400
X = [[rng.gauss(0.0, 1.0) for _ in range(n_features)] for _ in range(n_samples)]
y = [rng.randint(0, 1) for _ in range(n_samples)]

split = 60
X_train, X_test = X[:split], X[split:]
y_train, y_test = y[:split], y[split:]

# 错误做法：先在全量数据上筛选 Top-10 特征，再划分训练/测试
leaked_cols = select_top_k(X, y, k=10)
leaked_acc = centroid_accuracy(X_train, y_train, X_test, y_test, leaked_cols)

# 正确做法：仅在训练集上筛选 Top-10 特征
clean_cols = select_top_k(X_train, y_train, k=10)
clean_acc = centroid_accuracy(X_train, y_train, X_test, y_test, clean_cols)

print(f"先全量筛特征再划分（泄露）测试准确率: {leaked_acc:.2%}")
print(f"仅训练集筛特征（合规）测试准确率:     {clean_acc:.2%}")
```

输出：

```text
先全量筛特征再划分（泄露）测试准确率: 80.00%
仅训练集筛特征（合规）测试准确率:     45.00%
```

在没有任何真实信号的纯噪声数据上，仅因为特征筛选偷看了那 20 条测试样本的标签，测试准确率就从随机猜测水平的 45.00% 虚增到了 80.00%。原因是 400 个噪声特征里总会偶然出现若干与全部 80 条标签高度相关的列，测试集因此提前参与了特征投票。

### 工程流水线防线

在实际项目中，靠人工记忆“别忘了只用训练集算均值”很容易在交叉验证或多人协作时失效。更可靠的做法是把全部有状态变换封装进流水线对象，并在架构上执行三项约束：

1. **用 Pipeline 绑定预处理与模型**：以 `scikit-learn`（需安装 `scikit-learn`）为例，将缺失值填充、标准化、特征选择与估计器串入 `Pipeline`，交叉验证会在每一折内部自动重新调用 `fit_transform`（训练折）和 `transform`（验证折）：

```python
# 需要依赖：scikit-learn
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

pipe = Pipeline(
    steps=[
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
        ("selector", SelectKBest(score_func=f_classif, k=10)),
        ("clf", LogisticRegression(max_iter=1000)),
    ]
)

# 每一折都在当前训练折内独立拟合 imputer/scaler/selector，绝不接触验证折
cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
# scores = cross_val_score(pipe, X_train, y_train, cv=cv, scoring="roc_auc")
```

2. **特征上线前做哨兵审计**：先建立极简基线（回归用历史均值或最近一期持久化值，分类用多数类先验），再观察新特征带来的增益。如果单个特征让离线指标跃升到违背常识的程度（例如风控 AUC 突然达到 0.99），先暂停调优，核查该字段在生产库中的写入时机与更新机制。
3. **打通离线样本表与线上特征源**：尽量让离线训练特征和线上推理特征共用同一套计算逻辑或特征存储（Feature Store），并记录每个字段的延迟 SLA，避免离线用 T+1 补齐后的干净数据训练、线上却拿残缺实时数据推理的“训练-服务偏移”（Training-Serving Skew）。

> 在进入具体模型之前，可以顺着本栏目的两条主线继续：数学基础前往 [向量、矩阵与张量](vectors.md) 和 [概率与信息论基础](statistics.md)；数据清洗、验证协议与时序落地前往 [数据预处理](preprocessing.md)、[模型选择与验证](../02-machine-learning/validation.md) 和 [时序预测](../02-machine-learning/forecast.md)。

## 习题

??? question "习题 1：识别医疗再入院预测中的建模与泄露缺陷"

    某医院希望构建模型，在患者**办理出院当天**预测其未来 30 天内是否会非计划再次入院，以便提前安排随访资源。团队整理了一张包含过去 3 年共 40,000 次住院记录的数据表（涉及约 24,000 名患者，其中 30 天再入院比例为 8%），并采用如下方案：

    1. 输入特征包含：年龄、基础病编码、本次住院天数、出院前最后一次化验指标、**出院后 14 天内是否复诊**、**全院历史住院总次数（从当前最新主表关联）**；
    2. 对整张 40,000 行表先用全表中位数填充化验缺失值并做 Z-score 标准化；
    3. 按 80% / 20% 简单随机切分为训练集和测试集，使用准确率（Accuracy）作为唯一评估指标。

    请指出该方案在任务评估口径、数据集划分与数据泄露方面存在的 4 处主要问题，并给出修改方案。

    ??? note "参考解答"

        该方案存在以下 4 处核心缺陷：

        1. **目标泄露与时间泄露**：
            - “出院后 14 天内是否复诊”发生在决策时刻（出院当天）之后，出院当天无法获知，属于典型的未来信息泄露，必须剔除；
            - “全院历史住院总次数”直接关联了当前最新主表，会把未来 30 天甚至之后再入院的次数倒灌进过去某次住院样本，应改用点时统计：“截至本次入院前（严格小于本次入院日期）的历史住院次数”。
        2. **预处理泄露**：在切分训练/测试集之前对全表计算中位数和均值标准差，测试集分布信息提前渗入预处理。应先完成数据切分，将填充器与缩放器封装进 `Pipeline`，仅在训练集上 `fit`。
        3. **实体跨集与时间穿越**：24,000 名患者贡献了 40,000 次住院记录，简单随机切分会把同一患者的多次住院同时分到训练集和测试集（模型可能记住患者个体特征），同时打破了时间先后关系（医疗规范、检验设备随年份演进）。建议优先按时间划分（例如前 2 年训练、第 3 年前半年验证、后半年测试），并结合按患者 ID 分组检查新患者子集的泛化表现。
        4. **评估指标失配**：正例率仅 8%，一个永远预测“不会再入院”的哑模型就能拿到 92% 的准确率。应改为评估概率排序与不平衡分类指标（如 PR-AUC / ROC-AUC），并结合随访人力上限（如 Top-K 召回率或固定误报率下的召回率）选定决策阈值。

??? question "习题 2：多实体时序窗口与上报延迟的样本数计算"

    某监测系统采集 A、B 两个站点的逐小时读数：站点 A 共有连续 24 小时读数（时刻 `0` 到 `23`），站点 B 共有连续 10 小时读数（时刻 `0` 到 `9`）。现设定回看窗口长度 $L = 4$、预测时距 $h = 3$（即在决策时刻 $t$ 预测 $t+3$ 的读数）。

    1. 若设备零延迟，A、B 两个站点合在一起最多可以构造多少条有效监督样本？写出站点 B 的第一条与最后一条样本对应的输入时刻范围和标签时刻。
    2. 若系统规定外部告警表存在 2 小时入库延迟，在站点 A 的时刻 `t = 10` 发出预测时，一条发生于 `08:30`、入库于 `10:30` 的告警能否作为特征输入？为什么？

    ??? note "参考解答"

        1. 由有效样本公式 $\max(0, N - L - h + 1)$，按站点分别计算（严禁跨站点拼接）：
            - 站点 A：$N_A = 24$，有效样本数为 $24 - 4 - 3 + 1 = 18$ 条（决策时刻 $t \in [3, 20]$）；
            - 站点 B：$N_B = 10$，有效样本数为 $10 - 4 - 3 + 1 = 4$ 条（决策时刻 $t \in [3, 6]$）；
            - 合计最多可构造 $18 + 4 = 22$ 条监督样本。
            - 站点 B 第一条样本：决策时刻 $t = 3$，输入时刻 `[0, 1, 2, 3]`，标签时刻 `6`；
            - 站点 B 最后一条样本：决策时刻 $t = 6$，输入时刻 `[3, 4, 5, 6]`，标签时刻 `9`。
        2. **不能**。判断特征合法性的基准是 `available_at <= decision_time`，而不是 `event_time <= decision_time`。该告警虽然发生在 `08:30`，但在 `10:00` 发出预测时系统尚未收到它（直到 `10:30` 才可用），强行并入离线训练样本会导致时间泄露。

??? question "习题 3：用标准库实现无泄露的标准化器并验证隔离效果"

    请使用纯 Python 3.14 标准库实现一个简易 `StandardScaler` 类，提供 `fit(X)` 和 `transform(X)` 两个方法（总体标准差，若某列方差为 `0` 则该列缩放结果为 `0.0`）。在给定训练集 `train_X = [[10.0, 100.0], [20.0, 200.0], [30.0, 300.0]]` 与测试集 `test_X = [[40.0, 400.0], [50.0, 500.0]]` 上，演示如何仅用训练集拟合统计量并同时变换训练集与测试集，并说明为什么测试集变换后的均值不为 `0`。

    ??? note "参考解答"

        ```python
        class StandardScaler:
            def __init__(self):
                self.means = []
                self.stds = []

            def fit(self, X):
                n_cols = len(X[0])
                self.means = []
                self.stds = []
                for j in range(n_cols):
                    col = [row[j] for row in X]
                    mu = sum(col) / len(col)
                    var = sum((v - mu) ** 2 for v in col) / len(col)
                    self.means.append(mu)
                    self.stds.append(var ** 0.5)
                return self

            def transform(self, X):
                out = []
                for row in X:
                    out.append([
                        (v - mu) / sd if sd > 0 else 0.0
                        for v, mu, sd in zip(row, self.means, self.stds, strict=True)
                    ])
                return out


        train_X = [[10.0, 100.0], [20.0, 200.0], [30.0, 300.0]]
        test_X = [[40.0, 400.0], [50.0, 500.0]]

        scaler = StandardScaler().fit(train_X)
        print("fit 统计量:", [round(m, 2) for m in scaler.means], [round(s, 2) for s in scaler.stds])
        print("训练集变换:", [[round(v, 3) for v in r] for r in scaler.transform(train_X)])
        print("测试集变换:", [[round(v, 3) for v in r] for r in scaler.transform(test_X)])
        ```

        输出：

        ```text
        fit 统计量: [20.0, 200.0] [8.16, 81.65]
        训练集变换: [[-1.225, -1.225], [0.0, 0.0], [1.225, 1.225]]
        测试集变换: [[2.449, 2.449], [3.674, 3.674]]
        ```

        测试集变换后均值不为 `0`（而落在正区间 `2.449` 与 `3.674`）正是正确行为：它如实反映了测试样本相对训练期分布的右移，也保证了模型在线上对单条样本推理时无需依赖未来批次的统计量。

## 参考资料

- [ApXML 中文课程：机器学习入门](https://apxml.com/zh/courses/introduction-to-machine-learning)
- [ApXML：特征与标签说明](https://apxml.com/zh/courses/introduction-to-machine-learning/chapter-2-fundamental-concepts/features-labels-explained)
- [An Introduction to Statistical Learning (ISLR)](https://www.statlearning.com/)
- [scikit-learn 官方文档：Common pitfalls and recommended practices](https://scikit-learn.org/stable/common_pitfalls.html)
- [Google Machine Learning Crash Course](https://developers.google.com/machine-learning/crash-course)
