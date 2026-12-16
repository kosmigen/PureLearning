# 强化学习基础：MDP、DQN 与 PPO

本文整理强化学习的核心理论与关键算法演进：从智能体与环境的交互循环、马尔可夫决策过程（MDP）、价值函数与贝尔曼期望/最优方程出发，依次覆盖无模型蒙特卡洛（MC）与时序差分学习（TD / SARSA / Q-Learning）、深度 Q 网络（DQN）的经验回放与目标网络机制，以及策略梯度（REINFORCE）与近端策略优化（PPO），并在文末衔接大语言模型的 RLHF 对齐流程。纯标准库示例均在 Python 3.14 下实测通过，文末附 `PyTorch>=2.2` 核心更新模块参考。

## 智能体与环境的交互循环

监督学习依赖带标准答案的数据集，无监督学习在无标签样本中寻找分布结构，而**强化学习（Reinforcement Learning, RL）**研究的是**序贯决策（Sequential Decision Making）**：智能体（Agent）在环境（Environment）中持续观察状态、采取动作、获取标量奖励，目标是通过试错学会最大化长期累积回报的行为策略。

```mermaid
flowchart LR
    AGENT["智能体 (策略 pi)"] -->|"动作 A_t"| ENV["环境 (状态转移 P 与奖励 R)"]
    ENV -->|"下一状态 S_{t+1} 与奖励 R_{t+1}"| AGENT
```

在离散时间步 $t = 0, 1, 2, \dots$ 上，交互按固定节拍推进：智能体接收当前状态 $S_t$，依据策略 $\pi$ 选择动作 $A_t$；环境随后反馈即时奖励 $R_{t+1}$ 并转移至下一状态 $S_{t+1}$。按任务是否存在自然终点，强化学习任务分为两类：

- **回合制任务（Episodic）**：交互必然在有限步内进入终止状态（如棋类对局、迷宫寻路、生成一段完整回复），结束后环境重置并开始新回合。
- **连续制任务（Continuing）**：交互无限延续、没有明确终止状态（如数据中心温控调度、持续资金仓位管理），需要依靠折扣因子保证累积回报有界。

与监督学习相比，强化学习面临三项根本差异：

| 对比维度 | 监督学习 | 强化学习 |
| :--- | :--- | :--- |
| **反馈信号** | 每条样本均有明确标签，直接指明“正确答案” | 只有标量奖励，常存在**延迟反馈**（棋局最后一步才分胜负） |
| **样本分布** | 训练样本通常假设独立同分布（i.i.d.） | 轨迹样本高度时序相关，且数据分布随当前策略更新不断漂移 |
| **探索与利用** | 固定数据集上拟合映射，无主动采集动作 | 必须在**利用**（选已知高回报动作）与**探索**（尝试未知动作发现更优路径）间权衡 |

## 马尔可夫决策过程（MDP）与价值函数

### MDP 形式化定义与折扣回报

强化学习的标准数学框架是**马尔可夫决策过程（Markov Decision Process, MDP）**，由五元组 $(\mathcal{S}, \mathcal{A}, P, R, \gamma)$ 描述：

- $\mathcal{S}$：状态空间；$\mathcal{A}$：动作空间；
- $P(s', r \mid s, a) = \mathbb{P}(S_{t+1}=s', R_{t+1}=r \mid S_t=s, A_t=a)$：环境联合动力学（状态转移与奖励概率）；
- $R(s, a) = \mathbb{E}[R_{t+1} \mid S_t=s, A_t=a]$：期望即时奖励函数；
- $\gamma \in [0, 1)$：折扣因子（Discount Factor）。

MDP 依赖**马尔可夫性质**：下一状态与奖励的概率分布只取决于当前状态和当前动作，与更早的历史路径条件独立。这意味着当前状态 $S_t$ 已经封装了决策所需的全部历史信息。

从时刻 $t$ 起累积的未来折扣奖励称为**回报（Return）** $G_t$：

$$
G_t = R_{t+1} + \gamma R_{t+2} + \gamma^2 R_{t+3} + \dots = \sum_{k=0}^{\infty} \gamma^k R_{t+k+1} = R_{t+1} + \gamma G_{t+1}
$$

折扣因子 $\gamma$ 同时承担数学与直觉两重职责：当单步奖励有界 $|R_t| \le R_{\max}$ 且 $\gamma < 1$ 时，无穷级数必然收敛至有限值 $\frac{R_{\max}}{1-\gamma}$；$\gamma = 0$ 表示完全短视（只看眼前一步奖励），$\gamma$ 越接近 `1` 表示越重视远期收益。

### 策略、价值函数与两类贝尔曼方程

**策略（Policy）** $\pi(a \mid s) = \mathbb{P}(A_t = a \mid S_t = s)$ 定义了在状态 $s$ 下选择动作 $a$ 的概率分布。为量化策略的长期优劣，定义两个价值函数：

- **状态价值函数** $V^\pi(s)$：从状态 $s$ 出发并始终遵循策略 $\pi$ 的期望回报，定义为 $V^\pi(s) = \mathbb{E}_\pi[G_t \mid S_t = s]$。
- **动作价值函数** $Q^\pi(s, a)$：在状态 $s$ 先执行动作 $a$，随后遵循策略 $\pi$ 的期望回报，定义为 $Q^\pi(s, a) = \mathbb{E}_\pi[G_t \mid S_t = s, A_t = a]$。

两者满足 $V^\pi(s) = \sum_{a \in \mathcal{A}} \pi(a \mid s) Q^\pi(s, a)$。利用回报递推式 $G_t = R_{t+1} + \gamma G_{t+1}$，可以写出给定策略 $\pi$ 下的**贝尔曼期望方程（Bellman Expectation Equation）**：

$$
\begin{aligned}
V^\pi(s) &= \sum_{a \in \mathcal{A}} \pi(a \mid s) \sum_{s', r} P(s', r \mid s, a) \bigl[r + \gamma V^\pi(s')\bigr] \\
Q^\pi(s, a) &= \sum_{s', r} P(s', r \mid s, a) \left[r + \gamma \sum_{a' \in \mathcal{A}} \pi(a' \mid s') Q^\pi(s', a')\right]
\end{aligned}
$$

对固定策略 $\pi$，贝尔曼期望方程是关于 $|\mathcal{S}|$ 个未知数 $V^\pi(s)$ 的**线性方程组**，用于**策略评估（预测）**。然而我们的最终目的是寻找使所有状态价值同时达到上限的最优策略 $\pi^*$，对应的最优价值函数为 $V^*(s) = \max_\pi V^\pi(s)$ 与 $Q^*(s, a) = \max_\pi Q^\pi(s, a)$。将期望方程中按策略求平均的步骤替换为取动作最大值，就得到**贝尔曼最优方程（Bellman Optimality Equation）**：

$$
\begin{aligned}
V^*(s) &= \max_{a \in \mathcal{A}} \sum_{s', r} P(s', r \mid s, a) \bigl[r + \gamma V^*(s')\bigr] \\
Q^*(s, a) &= \sum_{s', r} P(s', r \mid s, a) \left[r + \gamma \max_{a' \in \mathcal{A}} Q^*(s', a')\right]
\end{aligned}
$$

由于引入了 $\max$ 算子，贝尔曼最优方程是非线性方程组，通常无法一次矩阵求逆直接解出。一旦求得 $Q^*(s, a)$，无需环境转移模型即可直接贪婪提取最优策略：

$$
\pi^*(s) = \arg\max_{a \in \mathcal{A}} Q^*(s, a)
$$

若只知道 $V^*(s)$，则还需借助环境模型 $P(s', r \mid s, a)$ 向前看一步才能选出最优动作。这也是无模型控制算法（如 Q-Learning、DQN）普遍直接估计 $Q$ 值而非 $V$ 值的原因。

### 动态规划求解与局限：纯标准库值迭代实测

当环境动力学 $P(s', r \mid s, a)$ 完全已知且状态数有限时，可用**动态规划（DP）**求解：**策略迭代**交替执行策略评估（解期望方程）与策略改进（贪婪更新）；**值迭代（Value Iteration）**则直接将贝尔曼最优方程改写为迭代更新算子，利用压缩映射性质保证收敛至唯一不动点 $V^*$。

下面的 Python 3.14 代码在一个经典 3×4 随机网格世界中运行值迭代：`(0, 3)` 为终点 `+1.0`，`(1, 3)` 为陷阱 `-1.0`，`(1, 1)` 为墙体；每走一步奖励 `-0.04`，执行意图方向概率为 `0.8`，向左右垂直方向滑移概率各 `0.1`，$\gamma = 0.9$。

```python
ROWS, COLS = 3, 4
WALL = (1, 1)
TERMINALS = {(0, 3): 1.0, (1, 3): -1.0}
ACTIONS = ["U", "D", "L", "R"]
DELTAS = {"U": (-1, 0), "D": (1, 0), "L": (0, -1), "R": (0, 1)}
PERP = {"U": ("L", "R"), "D": ("L", "R"), "L": ("U", "D"), "R": ("U", "D")}
ARROWS = {"U": "↑", "D": "↓", "L": "←", "R": "→"}


def move(state: tuple[int, int], action: str) -> tuple[int, int]:
    dr, dc = DELTAS[action]
    nr, nc = state[0] + dr, state[1] + dc
    if 0 <= nr < ROWS and 0 <= nc < COLS and (nr, nc) != WALL:
        return (nr, nc)
    return state


def transitions(
    state: tuple[int, int], action: str
) -> list[tuple[float, tuple[int, int]]]:
    left_a, right_a = PERP[action]
    return [
        (0.8, move(state, action)),
        (0.1, move(state, left_a)),
        (0.1, move(state, right_a)),
    ]


gamma = 0.9
step_reward = -0.04
V = {
    (r, c): TERMINALS.get((r, c), 0.0)
    for r in range(ROWS)
    for c in range(COLS)
    if (r, c) != WALL
}

for it in range(1, 200):
    new_V = dict(V)
    delta = 0.0
    for s in V:
        if s in TERMINALS:
            continue
        best_q = max(
            sum(p * (step_reward + gamma * V[ns]) for p, ns in transitions(s, a))
            for a in ACTIONS
        )
        new_V[s] = best_q
        delta = max(delta, abs(best_q - V[s]))
    V = new_V
    if delta < 1e-6:
        print(f"值迭代在第 {it} 轮收敛 (max_delta={delta:.2e})")
        break

print("最优状态价值 V*:")
for r in range(ROWS):
    cells = [
        "   WALL" if (r, c) == WALL else f"{V[(r, c)]:+7.3f}"
        for c in range(COLS)
    ]
    print(" ".join(cells))

print("贪婪最优策略 pi*:")
for r in range(ROWS):
    cells = []
    for c in range(COLS):
        s = (r, c)
        if s == WALL:
            cells.append("#")
        elif s in TERMINALS:
            cells.append("+" if TERMINALS[s] > 0 else "-")
        else:
            best_a = max(
                ACTIONS,
                key=lambda a: sum(
                    p * (step_reward + gamma * V[ns]) for p, ns in transitions(s, a)
                ),
            )
            cells.append(ARROWS[best_a])
    print("  ".join(cells))
```

输出：

```text
值迭代在第 21 轮收敛 (max_delta=4.66e-07)
最优状态价值 V*:
 +0.509  +0.650  +0.795  +1.000
 +0.399    WALL  +0.486  -1.000
 +0.296  +0.254  +0.345  +0.130
贪婪最优策略 pi*:
→  →  →  +
↑  #  ↑  -
↑  →  ↑  ←
```

在右下角 `(2, 3)`，紧邻上方是 `-1.0` 陷阱，最优策略自动学会向左绕行以规避滑入陷阱的风险。然而动态规划存在两道硬限制：第一，现实任务几乎无法获知精确的环境转移概率 $P$；第二，遍历全部状态的复杂度随状态维度指数爆炸（维度灾难）。这就需要转向**无模型（Model-Free）**强化学习。

## 无模型学习：蒙特卡洛（MC）与时序差分（TD）

无模型方法不依赖环境转移概率，只靠智能体与环境交互采集轨迹 $(S_0, A_0, R_1, S_1, \dots)$ 来直接估计价值函数。核心分野在于更新目标是否使用**自举（Bootstrapping）**——即用当前对后继状态的估值去更新当前状态的估值。

### 蒙特卡洛（MC）与 TD(0) 预测对比

**蒙特卡洛（Monte Carlo, MC）**方法等到整个回合结束，算出真实采样回报 $G_t$ 后再增量更新沿途状态（按首次访问或每次访问）：

$$
V(S_t) \leftarrow V(S_t) + \alpha \bigl[G_t - V(S_t)\bigr]
$$

**时序差分（Temporal-Difference, TD）**方法无需等待回合结束，每走一步观察到即时奖励 $R_{t+1}$ 和下一状态 $S_{t+1}$ 后，立刻用自举目标 $R_{t+1} + \gamma V(S_{t+1})$ 更新：

$$
V(S_t) \leftarrow V(S_t) + \alpha \underbrace{\bigl[R_{t+1} + \gamma V(S_{t+1}) - V(S_t)\bigr]}_{\text{TD 误差 } \delta_t}
$$

| 维度 | 蒙特卡洛（MC） | 时序差分（TD(0)） |
| :--- | :--- | :--- |
| **更新目标** | 完整回合的真实累积回报 $G_t$ | 单步自举目标 $R_{t+1} + \gamma V(S_{t+1})$ |
| **偏差与方差** | 零偏差，但整条轨迹的随机性叠加导致**高方差** | 初期估值不准引入**有偏估计**，但只依赖单步随机性、**方差低** |
| **在线与连续任务** | 必须等回合终止，不适用于连续任务 | 单步在线实时更新，同时支持回合制与连续任务 |
| **马尔可夫性利用** | 不依赖马尔可夫假设，对非马尔可夫环境更稳健 | 充分利用马尔可夫结构，在马尔可夫环境中数据效率通常更高 |

### TD 控制：SARSA、Q-Learning 与 Expected SARSA

在无模型控制中，通常采用 **$\epsilon$-贪婪（$\epsilon$-greedy）**策略兼顾探索与利用：以概率 $1 - \epsilon$ 选择当前 $Q$ 值最高的动作，以概率 $\epsilon$ 均匀随机选择任意动作。依据“用于生成交互数据的行为策略”与“被更新优化的目标策略”是否相同，TD 控制分为**同策略（On-Policy）**和**离策略（Off-Policy）**：

1. **SARSA（同策略）**：利用实际采样到的五元组 $(S_t, A_t, R_{t+1}, S_{t+1}, A_{t+1})$ 更新，评估的就是正在执行的含探索噪声的 $\epsilon$-greedy 策略：

    $$
    Q(S_t, A_t) \leftarrow Q(S_t, A_t) + \alpha \bigl[R_{t+1} + \gamma Q(S_{t+1}, A_{t+1}) - Q(S_t, A_t)\bigr]
    $$

2. **Q-Learning（离策略）**：行为策略仍采用 $\epsilon$-greedy 探索，但更新目标直接取下一状态所有动作的最大 $Q$ 值，直接逼近贪婪最优动作价值 $Q^*$：

    $$
    Q(S_t, A_t) \leftarrow Q(S_t, A_t) + \alpha \Bigl[R_{t+1} + \gamma \max_{a'} Q(S_{t+1}, a') - Q(S_t, A_t)\Bigr]
    $$

3. **Expected SARSA**：用当前策略在下一状态的期望 $Q$ 值 $\sum_{a'} \pi(a' \mid S_{t+1}) Q(S_{t+1}, a')$ 替代采样项 $Q(S_{t+1}, A_{t+1})$，在保留同策略或离策略灵活性的同时消除了下一动作采样方差。

### 纯标准库实测：悬崖行走中的 SARSA 与 Q-Learning

在经典的 4×12 **悬崖行走（Cliff Walking）**环境中，起点位于左下 `(3, 0)`，终点位于右下 `(3, 11)`，底部中间 `(3, 1)` 至 `(3, 10)` 全是悬崖。每步奖励 `-1`，踏入悬崖则受到 `-100` 惩罚并立刻重置回起点。下面的 Python 3.14 代码在相同随机探索率 $\epsilon = 0.1$ 下分别训练 SARSA 与 Q-Learning 500 个回合，观察两者学到的策略路线与训练期平均回报。

```python
import random
from statistics import mean

CW_ROWS, CW_COLS = 4, 12
START = (3, 0)
GOAL = (3, 11)
CLIFF = {(3, c) for c in range(1, 11)}
CW_DELTAS = [(-1, 0), (1, 0), (0, -1), (0, 1)]  # 上、下、左、右


def cw_step(
    state: tuple[int, int], action: int
) -> tuple[tuple[int, int], float, bool]:
    dr, dc = CW_DELTAS[action]
    nr = max(0, min(CW_ROWS - 1, state[0] + dr))
    nc = max(0, min(CW_COLS - 1, state[1] + dc))
    nxt = (nr, nc)
    if nxt in CLIFF:
        return START, -100.0, False
    if nxt == GOAL:
        return nxt, -1.0, True
    return nxt, -1.0, False


def choose_action(
    Q: dict[tuple[int, int], list[float]],
    state: tuple[int, int],
    eps: float,
    rng: random.Random,
) -> int:
    if rng.random() < eps:
        return rng.randrange(4)
    vals = Q[state]
    best = max(vals)
    return rng.choice([i for i, v in enumerate(vals) if v == best])


def run_cliff(
    algo: str, episodes: int = 500, alpha: float = 0.2, eps: float = 0.1, seed: int = 42
) -> tuple[float, int, int]:
    rng = random.Random(seed)
    Q = {(r, c): [0.0, 0.0, 0.0, 0.0] for r in range(CW_ROWS) for c in range(CW_COLS)}
    returns: list[float] = []

    for _ in range(episodes):
        s = START
        a = choose_action(Q, s, eps, rng)
        ep_ret = 0.0
        for _ in range(500):
            ns, r, done = cw_step(s, a)
            ep_ret += r
            if algo == "sarsa":
                na = choose_action(Q, ns, eps, rng)
                target = r if done else r + Q[ns][na]
                Q[s][a] += alpha * (target - Q[s][a])
                s, a = ns, na
            else:
                target = r if done else r + max(Q[ns])
                Q[s][a] += alpha * (target - Q[s][a])
                s = ns
                a = choose_action(Q, s, eps, rng)
            if done:
                break
        returns.append(ep_ret)

    path = [START]
    cur = START
    for _ in range(30):
        if cur == GOAL:
            break
        best_a = max(range(4), key=lambda i: Q[cur][i])
        cur, _, _ = cw_step(cur, best_a)
        path.append(cur)
    return mean(returns[-100:]), len(path) - 1, min(r for r, _ in path)


for name in ["sarsa", "q_learning"]:
    avg_ret, steps, top_row = run_cliff(name)
    print(
        f"{name:<10} | 后 100 回合平均训练回报={avg_ret:6.1f} "
        f"| 贪婪路径步数={steps:2d} | 最高绕行至第 {top_row} 行"
    )
```

输出：

```text
sarsa      | 后 100 回合平均训练回报= -19.6 | 贪婪路径步数=17 | 最高绕行至第 0 行
q_learning | 后 100 回合平均训练回报= -50.8 | 贪婪路径步数=13 | 最高绕行至第 2 行
```

两种算法的策略偏好一目了然：**SARSA** 意识到训练期间仍会以 10% 概率随机乱走，因此主动绕到最上方的第 0 行远离悬崖，虽然路程更长（17 步），但在线训练期平均回报高达 `-19.6`；**Q-Learning** 直接逼近最优贪婪路径，紧贴悬崖边缘沿第 2 行只需 13 步即可到达终点，但在训练期保留 $\epsilon$-探索时频繁失足坠崖，在线回报反而低至 `-50.8`。如果评估阶段关闭探索（$\epsilon = 0$），Q-Learning 的贪婪路线是最优的；如果在真实物理环境中在线探索成本极高，同策略的安全保守倾向更具实用价值。

## 函数逼近与深度 Q 网络（DQN）

表格型 Q-Learning 需要为每个 `(状态, 动作)` 对维护独立条目。面对游戏像素画面、机器人连续关节角度或自然语言上下文，状态空间近乎无限，必须引入参数化函数逼近器 $Q_\theta(s, a)$（线性模型或深度神经网络）泛化到未见过的状态，并用梯度下降最小化 TD 误差（优化基础见 [梯度下降](../01-math-and-data/gradients.md) 与 [反向传播](backprop.md)）。

### 为什么直接把神经网络套进 Q-Learning 会发散

简单地把 Q 表换成神经网络，训练往往剧烈震荡甚至发散，根源来自三方面叠加：

1. **死亡三角（Deadly Triad）**：函数逼近、自举（用自身估值构造回归目标）与离策略学习三者同时存在时，更新算子不再保证是压缩映射，权重可能无界发散。
2. **样本高度时序相关**：连续时间步采集的 $(s_t, a_t, r_{t+1}, s_{t+1})$ 极为相似，直接按顺序做随机梯度下降会破坏独立同分布假设，让网络反复遗忘旧经验并过拟合当前局部画面。
3. **目标漂移（Moving Target）**：损失函数中的 TD 目标 $r + \gamma \max_{a'} Q_\theta(s', a')$ 与当前预测 $Q_\theta(s, a)$ 共享同一套参数 $\theta$，每次更新既在追赶目标，又同时把目标推向新位置，容易引发正反馈震荡。

### DQN 的两项核心稳定机制

**深度 Q 网络（Deep Q-Network, DQN）**（Mnih et al., 2015）通过两项架构机制稳住了离策略深度值学习：

- **经验回放（Experience Replay）**：将交互产生的转移元组 $(s_t, a_t, r_{t+1}, s_{t+1}, \text{done})$ 存入固定容量的环形回放缓冲区 $\mathcal{D}$。每次训练从 $\mathcal{D}$ 中均匀随机抽取一个小批量样本更新网络。这不仅打散了相邻步的强相关性，还允许每条历史经验被多次复用，大幅提高离策略样本效率。
- **目标网络（Target Network）**：额外保留一套结构相同但参数冻结的副本网络 $Q_{\theta^-}$ 专门计算 TD 目标，并让在线网络 $Q_\theta$ 最小化均方误差（工程中常用 Huber / Smooth L1 损失抑制异常大梯度）：

    $$
    y_i = r_i + \gamma (1 - d_i) \max_{a' \in \mathcal{A}} Q_{\theta^-}(s'_i, a'), \qquad
    L(\theta) = \mathbb{E}_{(s, a, r, s', d) \sim \mathcal{D}} \Bigl[\bigl(y_i - Q_\theta(s_i, a_i)\bigr)^2\Bigr]
    $$

  每隔固定步数 $C$ 将在线参数同步到目标网络（$\theta^- \leftarrow \theta$），或每步执行 Polyak 软更新 $\theta^- \leftarrow \tau \theta + (1-\tau)\theta^-$（$\tau \ll 1$），使回归目标在短期内保持平稳。

> 标准 DQN 仍沿用 Q-Learning 的 $\max$ 算子，因噪声估值取最大总有正偏（$\mathbb{E}[\max_a \hat{Q}] \ge \max_a \mathbb{E}[\hat{Q}]$），容易出现系统性高估。**Double DQN** 用在线网络选出最优动作 $a^* = \arg\max_{a'} Q_\theta(s', a')$，再交由目标网络评估其价值 $Q_{\theta^-}(s', a^*)$，解耦选择与评估，几乎零额外开销就能显著缓解过估计。

## 策略梯度、Actor-Critic 与近端策略优化（PPO）

基于价值的方法（Q-Learning / DQN）先估计 $Q(s, a)$ 再取 $\arg\max$，在离散小动作空间表现出色，但面对高维连续动作（如机械臂力矩控制）或需要显式输出随机策略的场景（如石头剪刀布、大模型词表采样）时非常吃力。**基于策略的方法（Policy-Based）**直接参数化策略分布 $\pi_\theta(a \mid s)$，沿期望回报梯度方向上升优化。

| 维度 | 基于价值（DQN / Double DQN） | 基于策略与 Actor-Critic（REINFORCE / PPO） |
| :--- | :--- | :--- |
| **动作空间** | 仅自然适配低维离散动作（需遍历 $\max_a$） | 同时适配离散大词表与高维连续动作（高斯分布策略） |
| **策略形态** | 确定性贪婪策略（需外挂 $\epsilon$-greedy 探索） | 原生支持随机策略，自然具备平滑探索能力 |
| **样本效率** | 离策略 + 经验回放，样本复用率高 | 主流多为同策略（PPO 仅复用少量 Epoch），交互样本消耗大 |
| **训练稳定性** | 受死亡三角与过估计影响 | 直接优化期望目标，收敛平滑，但原始策略梯度方差高、步长敏感 |

### 策略梯度定理、REINFORCE 与 Actor-Critic

设优化目标为初始状态分布下的期望总回报 $J(\theta) = \mathbb{E}_{\tau \sim \pi_\theta}[R(\tau)]$。**策略梯度定理**借助对数导数恒等式 $\nabla_\theta \pi_\theta = \pi_\theta \nabla_\theta \log \pi_\theta$，把无法求导的环境转移概率从梯度中完全消去：

$$
\nabla_\theta J(\theta) = \mathbb{E}_{\tau \sim \pi_\theta}\!\left[\sum_{t=0}^{T-1} \nabla_\theta \log \pi_\theta(a_t \mid s_t)\,\Psi_t\right]
$$

不同算法的区别集中在权重项 $\Psi_t$ 的估计方式上：

- **REINFORCE**：直接取完整回合回报 $\Psi_t = G_t$。它完全无偏，但整条轨迹的噪声叠加导致梯度方差极大。直觉上，若 $G_t > 0$，更新会拉高该动作的对数概率；若所有奖励都被平移加上 `+100`，原本较差的动作也会被盲目推高，只能靠巨大样本量才能抵消噪声。
- **引入状态基线（Baseline）**：将 $G_t$ 替换为 $G_t - b(s_t)$。只要基线 $b(s_t)$ 不依赖当前动作 $a_t$，梯度期望严格保持无偏，同时方差大幅收缩。最常用的基线是状态价值估计 $V_\phi(s_t)$。
- **Actor-Critic 与广义优势估计（GAE）**：同时训练策略网络（Actor $\pi_\theta$）和价值网络（Critic $V_\phi$），用**优势函数（Advantage）** $A^\pi(s_t, a_t) = Q^\pi(s_t, a_t) - V^\pi(s_t)$ 衡量“动作 $a_t$ 比当前状态的平均水平好多少”。工程上普遍采用 **GAE（Generalized Advantage Estimation）** 按指数衰减权重 $\lambda \in [0, 1]$ 混合多步 TD 误差，从而在偏差（$\lambda \to 0$，纯单步 TD）与方差（$\lambda \to 1$，纯 MC）之间平滑调节：

    $$
    \hat{A}_t^{\text{GAE}} = \sum_{l=0}^{T-t-1} (\gamma \lambda)^l \delta_{t+l}, \qquad \delta_t = r_{t+1} + \gamma V_\phi(s_{t+1}) - V_\phi(s_t)
    $$

### PPO：裁剪代理目标的几何直觉

普通策略梯度有一个棘手问题：同一批采样数据通常只敢更新一步，且学习率稍大就会把策略推到极差区域，导致下一轮采集的样本全是低质量轨迹，训练难以翻身。TRPO 通过二阶共轭梯度强制每步更新的 KL 散度不超标，但实现复杂且计算开销大。

**近端策略优化（Proximal Policy Optimization, PPO）**（Schulman et al., 2017）只用一阶优化器就实现了近似的信赖域约束。它先用旧策略 $\pi_{\theta_{\text{old}}}$ 采集一批轨迹并算好优势 $\hat{A}_t$，再定义新旧策略在同一动作上的**概率比率**：

$$
r_t(\theta) = \frac{\pi_\theta(a_t \mid s_t)}{\pi_{\theta_{\text{old}}}(a_t \mid s_t)}
$$

PPO 最大化的**裁剪代理目标（Clipped Surrogate Objective）**为：

$$
L^{\text{CLIP}}(\theta) = \hat{\mathbb{E}}_t\!\left[\min\!\Bigl(r_t(\theta)\hat{A}_t,\; \operatorname{clip}\!\bigl(r_t(\theta), 1-\epsilon, 1+\epsilon\bigr)\hat{A}_t\Bigr)\right]
$$

其中裁剪超参数 $\epsilon$ 常取 `0.1` 或 `0.2`。$\min$ 算子构造了一个悲观下界，只在策略试图沿着优势方向**迈步过大**时才截断梯度：

- 当 $\hat{A}_t > 0$（好动作，应提高概率）：若 $r_t > 1 + \epsilon$，继续拉高概率不再带来目标增长，梯度归零，阻止过度偏离旧策略；但若 $r_t < 1 - \epsilon$（策略反而走偏降低了好动作概率），$\min$ 选中未裁剪的 $r_t \hat{A}_t$，**保留梯度**将其拉回正轨。
- 当 $\hat{A}_t < 0$（差动作，应降低概率）：若 $r_t < 1 - \epsilon$，继续压低概率不再改善目标，梯度归零；若 $r_t > 1 + \epsilon$（误升高了差动作概率），$\min$ 仍保留强惩罚梯度将其压回。

借助这一裁剪机制，PPO 可以在同一批采样轨迹上安全执行多个 Epoch 的小批量 SGD 更新，兼顾实现简洁性与训练稳健性。

### 纯标准库实测：PPO 裁剪目标的分情况行为

下面的 Python 3.14 代码遍历正优势（`+2.0`）与负优势（`-2.0`）下不同概率比率 $r_t$ 的输出，清晰核对单边梯度截断何时触发。

```python
def ppo_clip_inspect(
    ratio: float, advantage: float, eps: float = 0.2
) -> tuple[float, float, float, bool]:
    unclipped = ratio * advantage
    clipped_ratio = max(1.0 - eps, min(1.0 + eps, ratio))
    clipped = clipped_ratio * advantage
    obj = min(unclipped, clipped)
    grad_zeroed = (advantage > 0 and ratio > 1.0 + eps) or (
        advantage < 0 and ratio < 1.0 - eps
    )
    return unclipped, clipped, obj, grad_zeroed


print("A     r     r*A    clip(r)*A  L_CLIP  梯度是否截断")
for adv, ratios in [
    (+2.0, [0.70, 1.00, 1.15, 1.40]),
    (-2.0, [0.60, 0.85, 1.00, 1.30]),
]:
    for r in ratios:
        u, c, obj, gz = ppo_clip_inspect(r, adv)
        flag = "是 (抑制过度更新)" if gz else "否 (保留梯度)"
        print(f"{adv:+4.1f}  {r:4.2f}  {u:+6.2f}    {c:+6.2f}  {obj:+6.2f}  {flag}")
```

输出：

```text
A     r     r*A    clip(r)*A  L_CLIP  梯度是否截断
+2.0  0.70   +1.40     +1.60   +1.40  否 (保留梯度)
+2.0  1.00   +2.00     +2.00   +2.00  否 (保留梯度)
+2.0  1.15   +2.30     +2.30   +2.30  否 (保留梯度)
+2.0  1.40   +2.80     +2.40   +2.40  是 (抑制过度更新)
-2.0  0.60   -1.20     -1.60   -1.60  是 (抑制过度更新)
-2.0  0.85   -1.70     -1.70   -1.70  否 (保留梯度)
-2.0  1.00   -2.00     -2.00   -2.00  否 (保留梯度)
-2.0  1.30   -2.60     -2.40   -2.60  否 (保留梯度)
```

只有 `(A=+2.0, r=1.40)` 与 `(A=-2.0, r=0.60)` 两行触发了梯度截断；当比率落在错误方向超界（`A=+2.0, r=0.70` 或 `A=-2.0, r=1.30`）时，目标函数不会截断，保证优化器能够及时纠偏。

### 从 PPO 到大语言模型对齐（RLHF）

监督微调（SFT）能让语言模型模仿示范回答的格式，却难以用逐词元交叉熵准确刻画“更有帮助、更诚实、更安全”的全局人类偏好。**基于人类反馈的强化学习（RLHF）**（Ouyang et al., 2022）直接将自回归文本生成建模为标准回合制 MDP（完整微调与对齐工程见 [微调与对齐](../04-llm-and-alignment/adaptation.md)，解码细节见 [词元与文本生成](../04-llm-and-alignment/tokens.md)）：

- **状态 $s_t$**：用户提示词 $x$ 拼接已生成的词元前缀 $y_{<t}$；
- **动作 $a_t$**：从词表 $\mathcal{V}$ 中采样下一个词元 $y_t$；
- **策略 $\pi_\theta(y_t \mid x, y_{<t})$**：待对齐的大语言模型（Actor），初始化自 SFT 模型；
- **环境转移**：确定性追加词元 $s_{t+1} = (x, y_{\le t})$，直至生成 `<EOS>` 结束回合；
- **奖励信号**：预训练好的**奖励模型（Reward Model）** $R_\phi(x, y)$ 在整段回答生成完毕后给出标量偏好分。

如果只最大化 $R_\phi(x, y)$，语言模型会迅速发现奖励模型的拟合漏洞，输出讨好打分器但对人类毫无意义的套话或乱码（**Reward Hacking**）。为此，RLHF 在每个生成词元处叠加相对冻结参考模型 $\pi_{\text{ref}}$（初始 SFT 权重）的 **KL 散度惩罚**：

$$
r_{\text{total}}(x, y) = R_\phi(x, y) - \beta \sum_{t=1}^{|y|} \log \frac{\pi_\theta(y_t \mid x, y_{<t})}{\pi_{\text{ref}}(y_t \mid x, y_{<t})}
$$

KL 系数 $\beta$ 控制对齐力度与基础语言能力保留之间的平衡。标准 PPO-RLHF 在线训练需要同时在显存中维护四套模型（可训练的 Actor 与 Critic，冻结的 Reward Model 与 Reference Model），显存与工程调度成本较高；由此也催生了两种简化演进路线：一是不需要 Critic 网络、靠同一提示词采样多条回复的组内相对回报估计优势的 **GRPO**（在推理模型强化学习中广泛使用）；二是跳过显式奖励模型与在线采样的离线对比学习方案 **DPO**。

### 现代 PyTorch 2.x 核心实现参考（DQN 更新与 PPO 裁剪损失）

下面给出简洁的 `PyTorch>=2.2` 参考代码，分别展示 DQN 结合目标网络的单步更新逻辑与 PPO 的裁剪策略损失 + 价值损失 + 熵正则项。

```python
# 需要依赖：PyTorch >= 2.2
from collections import deque
import random
import torch
import torch.nn as nn
import torch.nn.functional as F


class ReplayBuffer:
    def __init__(self, capacity: int = 50_000) -> None:
        self.buf: deque = deque(maxlen=capacity)

    def push(self, s, a: int, r: float, ns, done: bool) -> None:
        self.buf.append((s, a, r, ns, float(done)))

    def sample(self, batch_size: int):
        batch = random.sample(self.buf, batch_size)
        s, a, r, ns, d = zip(*batch)
        return (
            torch.tensor(s, dtype=torch.float32),
            torch.tensor(a, dtype=torch.long),
            torch.tensor(r, dtype=torch.float32),
            torch.tensor(ns, dtype=torch.float32),
            torch.tensor(d, dtype=torch.float32),
        )


def dqn_train_step(
    q_net: nn.Module,
    target_net: nn.Module,
    optimizer: torch.optim.Optimizer,
    batch: tuple[torch.Tensor, ...],
    gamma: float = 0.99,
) -> float:
    states, actions, rewards, next_states, dones = batch
    # 在线网络预测当前所选动作的 Q(s, a)
    q_pred = q_net(states).gather(1, actions.unsqueeze(1)).squeeze(1)

    # 目标网络无梯度计算固定 TD 目标（此处使用 Double DQN 解耦选动作与估值）
    with torch.no_grad():
        best_next_actions = q_net(next_states).argmax(dim=1, keepdim=True)
        next_q = target_net(next_states).gather(1, best_next_actions).squeeze(1)
        td_target = rewards + gamma * (1.0 - dones) * next_q

    loss = F.smooth_l1_loss(q_pred, td_target)
    optimizer.zero_grad()
    loss.backward()
    nn.utils.clip_grad_norm_(q_net.parameters(), max_norm=10.0)
    optimizer.step()
    return float(loss.item())


def ppo_loss(
    new_log_probs: torch.Tensor,
    old_log_probs: torch.Tensor,
    advantages: torch.Tensor,
    values: torch.Tensor,
    returns: torch.Tensor,
    entropy: torch.Tensor,
    clip_eps: float = 0.2,
    vf_coef: float = 0.5,
    ent_coef: float = 0.01,
) -> torch.Tensor:
    # 概率比率 r_t(theta) = exp(log pi_new - log pi_old)
    ratios = torch.exp(new_log_probs - old_log_probs)
    surr1 = ratios * advantages
    surr2 = torch.clamp(ratios, 1.0 - clip_eps, 1.0 + clip_eps) * advantages
    policy_loss = -torch.min(surr1, surr2).mean()

    value_loss = F.mse_loss(values, returns)
    # 减去熵项以鼓励适度探索
    return policy_loss + vf_coef * value_loss - ent_coef * entropy.mean()
```

## 习题

??? question "习题 1：求解三状态 MDP 的贝尔曼期望方程与最优方程辨析"

    考虑一个仅有三个状态 $\{s_0, s_1, s_T\}$（$s_T$ 为终止状态，$V(s_T) = 0$）的确定性 MDP，折扣因子 $\gamma = 0.9$。固定策略 $\pi$ 的转移与即时奖励如下：

    - 在 $s_0$：以 `0.5` 概率停留在 $s_0$（即时奖励 `0`），以 `0.5` 概率转移至 $s_1$（即时奖励 `+2`）；
    - 在 $s_1$：以 `1.0` 概率转移至终止状态 $s_T$（即时奖励 `+10`）。

    1. 列写贝尔曼期望方程，手算精确解 $V^\pi(s_0)$ 与 $V^\pi(s_1)$。
    2. 说明为什么给定策略的贝尔曼期望方程可以直接写成线性方程组解析求解，而贝尔曼最优方程通常必须依赖迭代算法。

    ??? note "参考解答"

        **1. 求解 $V^\pi$**

        已知终止状态 $V^\pi(s_T) = 0$。从 $s_1$ 列出期望方程：

        $$
        V^\pi(s_1) = 1.0 \times \bigl(10 + 0.9 \times V^\pi(s_T)\bigr) = 10
        $$

        再对 $s_0$ 列出期望方程：

        $$
        V^\pi(s_0) = 0.5 \times \bigl(0 + 0.9\,V^\pi(s_0)\bigr) + 0.5 \times \bigl(2 + 0.9\,V^\pi(s_1)\bigr)
        $$

        代入 $V^\pi(s_1) = 10$：

        $$
        V^\pi(s_0) = 0.45\,V^\pi(s_0) + 0.5 \times (2 + 9) = 0.45\,V^\pi(s_0) + 5.5
        $$

        移项解得：

        $$
        0.55\,V^\pi(s_0) = 5.5 \implies V^\pi(s_0) = 10.0
        $$

        最终结果：$V^\pi(s_0) = 10.0$，$V^\pi(s_1) = 10.0$。

        **2. 期望方程与最优方程的求解结构差异**

        对于固定策略 $\pi$，转移矩阵 $P^\pi$ 与期望奖励向量 $\mathbf{r}^\pi$ 均已确定，贝尔曼期望方程可写成矩阵线性方程 $\mathbf{v}^\pi = \mathbf{r}^\pi + \gamma P^\pi \mathbf{v}^\pi$，其精确闭式解为 $\mathbf{v}^\pi = (I - \gamma P^\pi)^{-1} \mathbf{r}^\pi$（状态数不多时直接求逆即可）。

        而在贝尔曼最优方程中，每个状态都包含非线性算子 $\max_{a \in \mathcal{A}}$，哪个动作取最大取决于未知的 $V^*(s')$ 本身，无法表示为单一线性变换；因此需要借助值迭代或策略迭代等不动点迭代方法来收敛求解。

??? question "习题 2：DQN 的过估计来源与稳定机制辨析"

    1. 分别说明 DQN 中**经验回放**与**目标网络**各自针对深度 Q 学习的哪类训练失稳问题。
    2. 设某状态下有两个真实价值均为 `0` 的动作，网络对其 Q 值的估计均带独立零均值噪声 $\epsilon_1, \epsilon_2 \sim \mathcal{U}(-1, 1)$。计算标准 Q-Learning 构造目标时 $\mathbb{E}[\max(\epsilon_1, \epsilon_2)]$ 的值，说明过估计偏差的来源，以及 Double DQN 如何消除该偏差。

    ??? note "参考解答"

        **1. 两项稳定机制的对应病灶**

        - **经验回放**：解决在线交互轨迹中连续状态强时序相关（违反 SGD 独立同分布假设）与策略漂移导致的灾难性遗忘，同时把每条样本复用于多次梯度更新以提高数据效率。
        - **目标网络**：解决自举更新中的“目标漂移（Moving Target）”问题。若预测值 $Q_\theta(s, a)$ 与目标值 $r + \gamma \max_{a'} Q_\theta(s', a')$ 共享实时变动的同一套参数，更新步会同时拉动目标造成正反馈发散；用冻结副本 $\theta^-$ 计算目标可将单阶段优化近似转化为平稳的监督回归问题。

        **2. 最大化过估计计算与 Double DQN 解耦**

        设 $U_1, U_2 \stackrel{\text{i.i.d.}}{\sim} \mathcal{U}(-1, 1)$，先线性映射为 $X_i = (U_i + 1)/2 \sim \mathcal{U}(0, 1)$。两个独立 $\mathcal{U}(0, 1)$ 随机变量最大值的累积分布函数为 $F_{\max}(x) = x^2$，密度为 $2x$，期望为 $\int_0^1 2x^2\,\mathrm{d}x = \frac{2}{3}$。映射回 $[-1, 1]$：

        $$
        \mathbb{E}[\max(\epsilon_1, \epsilon_2)] = 2 \times \frac{2}{3} - 1 = +\frac{1}{3} \approx +0.333
        $$

        尽管两个动作的真实价值和估计期望都是 `0`，但用同一组含噪估计既“选最大动作”又“取该动作估值”必然产生正向偏差，且随着动作数增多和自举链条传递不断放大。

        **Double DQN** 将动作选择与价值评估解耦：用在线网络 $Q_\theta$ 挑出动作 $a^* = \arg\max_{a'} Q_\theta(s', a')$，再查独立的目标网络得分 $Q_{\theta^-}(s', a^*)$。因为两套参数的估计误差近似独立，即使在线网络因正向噪声错选了某个动作，目标网络对其估值仍趋近无偏，从而大幅压低过估计。

??? question "习题 3：验证 REINFORCE 基线的无偏性与方差缩减"

    1. 证明在策略梯度估计式 $\nabla_\theta \log \pi_\theta(a \mid s) \cdot (G_t - b(s))$ 中，只要基线 $b(s)$ 不依赖动作 $a$，减去基线后梯度的期望保持不变。
    2. 设二元策略 $\pi_\theta(a=1) = \sigma(\theta) = 0.3$、$\pi_\theta(a=0) = 0.7$，动作 `1` 获得奖励 `101.0`，动作 `0` 获得奖励 `99.0`（解析真实梯度为 $p(1-p)(101-99) = 0.42$）。请用纯 Python 3.14 编写蒙特卡洛采样脚本（`n_samples = 2000, seed = 7`），分别对比无基线（`b = 0.0`）与期望回报基线（`b = 99.6`）的估计梯度均值和单样本梯度标准差。

    ??? note "参考解答"

        **1. 基线无偏性证明**

        计算基线项对动作分布的期望（$b(s)$ 与 $a$ 无关，可提出求和号）：

        $$
        \begin{aligned}
        \mathbb{E}_{a \sim \pi_\theta}\!\bigl[b(s)\,\nabla_\theta \log \pi_\theta(a \mid s)\bigr]
        &= b(s) \sum_{a \in \mathcal{A}} \pi_\theta(a \mid s) \frac{\nabla_\theta \pi_\theta(a \mid s)}{\pi_\theta(a \mid s)} \\
        &= b(s)\,\nabla_\theta \sum_{a \in \mathcal{A}} \pi_\theta(a \mid s)
        = b(s)\,\nabla_\theta (1) = 0
        \end{aligned}
        $$

        因此减去任意只依赖状态的基线 $b(s)$ 绝不改变梯度期望，却能把奖励的公共偏移量剥离，大幅压缩采样方差。

        **2. Python 3.14 采样验证**

        ```python
        import random
        from statistics import mean, pstdev


        def reinforce_grad_stats(
            baseline: float, n_samples: int = 2000, seed: int = 7
        ) -> tuple[float, float]:
            rng = random.Random(seed)
            p = 0.3
            grads: list[float] = []
            for _ in range(n_samples):
                if rng.random() < p:
                    reward, dlogp = 101.0, 1.0 - p
                else:
                    reward, dlogp = 99.0, -p
                grads.append((reward - baseline) * dlogp)
            return mean(grads), pstdev(grads)


        for b in [0.0, 99.6]:
            g_mean, g_std = reinforce_grad_stats(baseline=b)
            print(
                f"baseline={b:5.1f} | 估计梯度均值={g_mean:+.4f} (真实值=+0.4200) "
                f"| 单样本梯度标准差={g_std:7.4f}"
            )
        ```

        输出：

        ```text
        baseline=  0.0 | 估计梯度均值=+2.8296 (真实值=+0.4200) | 单样本梯度标准差=46.9872
        baseline= 99.6 | 估计梯度均值=+0.4392 (真实值=+0.4200) | 单样本梯度标准差= 0.3744
        ```

        引入期望基线 `99.6` 后，单样本梯度标准差从 `46.9872` 降至 `0.3744`（缩小超过 125 倍），在 2000 次采样下均值估计立刻收紧到真实梯度 `+0.4200` 附近；未减基线时，高方差导致估计值漂移至 `+2.8296`。在 Actor-Critic 与 PPO 中，Critic 网络拟合的 $V_\phi(s)$ 正是这一基线机制的神经网络泛化。

## 参考资料

- [ApXML：强化学习导论](https://apxml.com/zh/courses/intro-to-reinforcement-learning)
- [Sutton & Barto (2018), *Reinforcement Learning: An Introduction* (2nd ed.), MIT Press](http://www.incompleteideas.net/book/the-book-2nd.html)
- [Mnih et al. (2015), *Human-level control through deep reinforcement learning* (DQN), Nature](https://www.nature.com/articles/nature14236)
- [Schulman et al. (2017), *Proximal Policy Optimization Algorithms* (PPO)](https://arxiv.org/abs/1707.06347)
- [Ouyang et al. (2022), *Training language models to follow instructions with human feedback* (InstructGPT / RLHF), NeurIPS](https://arxiv.org/abs/2203.02155)
- [PyTorch Tutorials: Reinforcement Learning (DQN)](https://pytorch.org/tutorials/intermediate/reinforcement_q_learning.html)
