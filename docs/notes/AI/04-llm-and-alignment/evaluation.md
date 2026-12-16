# 大模型与系统评估方法

本文梳理大语言模型与端到端 AI 应用的评测方法论：涵盖内在语言建模指标（交叉熵、困惑度与 BPC/BPB）、外在基准与零样本/少样本协议、RAG 与 Agent 系统分层评估维度、LLM-as-a-Judge 偏见控制与一致性校准、基准数据污染排查，以及面向生产发布的逐题回归门禁与线上漂移监控。文中纯标准库示例均在 Python 3.14 下实测通过，PyTorch 滑动窗口示例基于 `torch>=2.2` 与 `transformers`。

## 从传统模型评估到 LLM 系统评测

在传统监督学习中，分类任务通常围绕准确率、精确率、召回率、F1 与 ROC-AUC 衡量判别边界（见 [分类](../02-machine-learning/classification.md)），回归任务围绕 MAE、MSE、RMSE 与 $R^2$ 衡量数值残差（见 [回归](../02-machine-learning/regression.md)），并通过交叉验证与严格留出划分防止信息泄漏（见 [模型选择与验证](../02-machine-learning/validation.md)）。这些指标都有明确的单点真值标签。

大语言模型与基于大模型构建的应用打破了这一前提：

- **输出空间开放**：同一问题存在多种语义等价的正确表述，单纯依赖精确字符串匹配或 BLEU/ROUGE 会把合理回答判错，又可能放过逐词相近却逻辑相反的错误。
- **能力高度多维**：语言建模的似然优化并不自动等价于遵循指令、忠实引用、拒绝回答未知问题或正确调用外部工具。
- **系统链路耦合**：在 RAG 与 Agent 系统中，最终回答质量同时取决于切块与检索排序、上下文拼接、模型推理、工具返回与安全护栏；只看单一端到端总分无法定位故障环节。

完整的评估体系通常沿模型生命周期分为四层，层间既相互补充又各司其职：

```mermaid
flowchart LR
    A["1. 内在指标: 交叉熵 / PPL / BPC / BPB"] --> B["2. 外在基准: Zero/Few-shot / pass@k"]
    B --> C["3. 系统分层评测: RAG 检索与忠实度 / Agent 轨迹"]
    C --> D["4. 线上监控: 回归门禁 / 分布漂移 / 错题回流"]
    D -.->|"脱敏错题沉淀"| C
```

工程落地时，关于离线测试集 Schema 设计、延迟 SLO、Token 分项成本核算与发版对比脚本的完整应用侧实现，可配合阅读 [大模型应用评测与回归分析](../../Python/05-applications/03-ai-and-llm-development/04-evaluating-llm-apps.md)。

## 内在评估指标：困惑度、BPC 与 BPB

内在评估（Intrinsic Evaluation）不绑定特定下游任务，而是直接在未参与训练的保留文本集合上检验语言模型预测下一个词元的概率质量。

### 交叉熵损失与困惑度定义

给定由固定分词器切分得到的词元序列 $W = (w_1, w_2, \dots, w_N)$，参数为 $\theta$ 的自回归语言模型赋予序列的负对数似然均值即交叉熵损失：

$$
\mathcal{L}_{\text{CE}}(W) = -\frac{1}{N} \sum_{i=1}^{N} \log p(w_i \mid w_{<i}; \theta)
$$

**困惑度（Perplexity，简称 PPL）**定义为该平均负对数似然的指数（当式中使用自然对数 $\ln$ 时取 $\exp$；若使用以 2 为底的对数 $\log_2$，则等价于 $2^{H_2}$）：

$$
\text{PPL}(W) = \exp\!\left(-\frac{1}{N} \sum_{i=1}^{N} \log p(w_i \mid w_{<i}; \theta)\right) = \exp\big(\mathcal{L}_{\text{CE}}(W)\big)
$$

困惑度有一个直观的物理含义：**有效分支因子（Effective Branching Factor）**。如果一个模型在测试集上的困惑度为 `12`，意味着它在预测每个词元时的平均不确定性，等价于从 `12` 个等概率候选词元中随机掷骰子。模型对真实观测词元赋予的概率越高，困惑度越低；最小值为 `1.0`（完全确定且每次命中）。训练监控中看到的验证集交叉熵损失下降，本质上对应验证集困惑度的单调下降。

### 分词器依赖陷阱与 BPC / BPB

词元级困惑度存在一个常被忽视的比较陷阱：**它强烈依赖分词器与词表大小，不能直接用于跨模型家族横向对比**。

设想两个模型在完全相同的原始文档上评估。模型 A 采用大词表粗粒度分词，把一句话切成 `12` 个词元；模型 B 采用小词表细粒度分词，把同一句话切成 `24` 个词元。因为整个序列的总联合概率满足链式法则 $\log p(W) = \sum_{i=1}^{N} \log p(w_i \mid w_{<i})$，把同一段信息摊薄到更多子词步骤后，单个子词的预测分支更窄，分母 $N$ 又翻倍，模型 B 极易获得明显更低的词元级困惑度——即便它赋予整段文本的真实联合概率远不如模型 A。

要消除分词粒度差异，必须把总信息量（以比特为单位）归一化到分词无关的原始文本单位：**每字符比特数（BPC，Bits Per Character）**或跨语种更通用的**每字节比特数（BPB，Bits Per Byte）**：

$$
\text{BPC} = \frac{-\sum_{i=1}^{N} \log_2 p(w_i \mid w_{<i}; \theta)}{C_{\text{chars}}}, \qquad
\text{BPB} = \frac{-\sum_{i=1}^{N} \log_2 p(w_i \mid w_{<i}; \theta)}{B_{\text{bytes}}}
$$

其中 $C_{\text{chars}}$ 是原始文本的 Unicode 字符数，$B_{\text{bytes}}$ 是原始文本在固定编码（通常为 UTF-8）下的字节数。BPB 直接度量语言模型对原始字节流的无损压缩效率，是多语言模型与不同分词器架构（见 [分词、嵌入与文本生成](tokens.md)）之间唯一公平的内在标尺。

下面用纯 Python 3.14 标准库验证同一段中英混合文本下，词元级 PPL 与 BPC/BPB 排序完全反转的现象：

```python
import math

text = "Model evaluation 必须区分检索召回与生成忠实度。"
num_chars = len(text)
num_bytes = len(text.encode("utf-8"))

# 同一段文本上两套分词器切出的真实词元概率
# 大词表模型 A 切为 12 个词元；小词表模型 B 切为 24 个词元
probs_a = [0.22, 0.28, 0.19, 0.31, 0.24, 0.26, 0.21, 0.25, 0.27, 0.20, 0.29, 0.33]
probs_b = [
    0.36, 0.34, 0.38, 0.35, 0.32, 0.37, 0.40, 0.36, 0.35, 0.33, 0.39, 0.38,
    0.34, 0.35, 0.37, 0.36, 0.39, 0.33, 0.36, 0.38, 0.41, 0.37, 0.40, 0.39,
]


def intrinsic_metrics(probs: list[float], chars: int, nbytes: int) -> dict[str, float]:
    n = len(probs)
    nll_nats = -sum(math.log(p) for p in probs)
    nll_bits = -sum(math.log2(p) for p in probs)
    ce = nll_nats / n
    return {
        "tokens": n,
        "ce_nats": ce,
        "ppl": math.exp(ce),
        "bpc": nll_bits / chars,
        "bpb": nll_bits / nbytes,
    }


print(f"文本长度: {num_chars} 字符 / {num_bytes} 字节 (UTF-8)")
for name, probs in [("大词表模型 A", probs_a), ("小词表模型 B", probs_b)]:
    m = intrinsic_metrics(probs, num_chars, num_bytes)
    print(
        f"{name} | tokens={m['tokens']:2d} | CE={m['ce_nats']:.4f} "
        f"| PPL={m['ppl']:.2f} | BPC={m['bpc']:.4f} | BPB={m['bpb']:.4f}"
    )
```

输出：

```text
文本长度: 32 字符 / 62 字节 (UTF-8)
大词表模型 A | tokens=12 | CE=1.3838 | PPL=3.99 | BPC=0.7486 | BPB=0.3864
小词表模型 B | tokens=24 | CE=1.0077 | PPL=2.74 | BPC=1.0904 | BPB=0.5628
```

只看词元级 `PPL`，小词表模型 B（`2.74`）表面上远胜大词表模型 A（`3.99`）；但换成与分词器无关的 `BPB` 后，模型 A（`0.3864` bit/byte）对整段文本的实际概率建模质量显著优于模型 B（`0.5628` bit/byte）。此外，由于一个中文字符在 UTF-8 下占 `3` 字节而 ASCII 字符占 `1` 字节，多语种语料上的 BPC 会随语种切换波动，BPB 更适合跨语种统一比较。

### 长文档滑动窗口计算与 PyTorch 模板

定长上下文模型（最大长度 $L_{\max}$）在评估长于 $L_{\max}$ 的文档时，如果简单地按不重叠定长切块，每个新块的开头词元都会丢失前文语境，导致局部负对数似然虚高、拉高整体 PPL。标准做法是采用**带步长 `stride` 的滑动窗口**：窗口每次前进 `stride` 个词元，保留前一段 `L_max - stride` 词元作为条件上下文，但将它们的标签设为 `-100`（`CrossEntropyLoss` 默认忽略值），只对新进入窗口的后缀词元累加损失，保证全文档每个词元在充足上下文下仅计损一次。

下面给出基于 `torch>=2.2` 与 `transformers` 的标准滑动窗口困惑度计算模板（需安装 `torch`、`transformers` 并加载因果语言模型）：

```python
# 依赖: pip install torch transformers
import math
import torch


@torch.no_grad()
def compute_sliding_window_ppl(
    model,
    input_ids: torch.Tensor,
    max_length: int = 2048,
    stride: int = 512,
) -> float:
    """对单条长序列 input_ids（形状: (1, seq_len)）计算滑动窗口困惑度。"""
    model.eval()
    seq_len = input_ids.size(1)
    nll_sum = 0.0
    evaluated_tokens = 0
    prev_end_loc = 0

    for begin_loc in range(0, seq_len, stride):
        end_loc = min(begin_loc + max_length, seq_len)
        trg_len = end_loc - prev_end_loc  # 仅对本次窗口新增的后缀词元计损
        chunk = input_ids[:, begin_loc:end_loc].to(model.device)
        target_ids = chunk.clone()
        target_ids[:, :-trg_len] = -100  # 屏蔽历史前缀上下文，不重复计损

        outputs = model(chunk, labels=target_ids)
        # 因果语言模型内部会将 logits[:, :-1] 与 labels[:, 1:] 对齐计算平均损失
        # 当 begin_loc == 0 时首词元无前文不参与预测，有效预测数为 trg_len - 1
        num_loss_tokens = trg_len - 1 if begin_loc == 0 else trg_len
        nll_sum += outputs.loss.item() * num_loss_tokens
        evaluated_tokens += num_loss_tokens

        prev_end_loc = end_loc
        if end_loc == seq_len:
            break

    return math.exp(nll_sum / evaluated_tokens)
```

批处理评测短样本时，务必同样将填充位置（`attention_mask == 0`）对应的标签置为 `-100`，并按每个批次中真实有效预测词元数加权累加损失，切忌直接对不同有效长度的批次平均损失做简单算术平均。

## 外在基准与 Zero-shot / Few-shot 评测协议

困惑度只反映模型对通用语料统计分布的拟合程度，无法直接回答“模型能不能解数学题、写可运行代码或按指令拒答”。预训练与指令微调（见 [预训练与缩放定律](pretraining.md)、[微调与适配](adaptation.md)）完成后，必须引入外在下游基准（Extrinsic Benchmarks）。

### 常见基准能力谱系

| 基准类别 | 代表基准 | 核心考查维度 | 典型指标与注意点 |
| :--- | :--- | :--- | :--- |
| **通用知识与理解** | MMLU、MMLU-Pro、C-Eval、SuperGLUE | 跨学科事实知识、阅读理解、多选辨析 | 准确率 / 长度归一化准确率；原版 4 选 1 容易被猜中或受污染，MMLU-Pro 扩至 10 选项 |
| **数学与符号推理** | GSM8K、MATH、AIME | 多步算术、代数推导与最终数值规范提取 | Exact Match（需统一规范分数、小数与 LaTeX 表达）；需配合思维链激发推理 |
| **代码生成与修复** | HumanEval、MBPP、SWE-bench | 函数级实现、边界条件处理、仓库级 Issue 修复 | 基于真实沙箱单元测试的执行通过率 `pass@k` 或 Resolved Rate |
| **长上下文检索与整合** | Needle-in-a-Haystack、RULER | 万级至十万级上下文中的信息定位、多跳追踪与聚合 | 纯“插针找句”过易，应结合多针聚合、变量追踪与上下文干扰项考查 |
| **指令遵循与开放偏好** | IFEval、MT-Bench、Chatbot Arena | 显式格式约束遵守率、多轮开放对话质量 | IFEval 采用纯代码可验证约束；Arena 基于盲测成对胜率估算 Elo 评分 |
| **诚实性与安全边界** | TruthfulQA、SimpleQA、安全红队集 | 抗常见误解、不确定时拒答、抵御越狱与注入 | 同时报告攻击成功率（ASR）、准确率与误拒率（FRR）（见 [对齐与安全](alignment-and-safety.md)） |

### 评测协议细节：似然排序、生成提取与 `pass@k`

同一个基准，采用不同评测协议可能跑出相差十余个百分点的分数，横向对比时必须锁死框架配置（如 `lm-evaluation-harness` 的任务版本号、提示模板与解码参数）：

- **Zero-shot 与 Few-shot**：Zero-shot 直接给题目测基础指令迁移；Few-shot 在题前拼接 $k$ 道带标准格式答案的示范样本（如 5-shot MMLU），用于校准基础模型的输出格式并激发上下文学习（In-Context Learning）。Few-shot 示例的顺序与措辞会显著影响分数，汇报时应固定示例或跨排列取均值。
- **似然排序（Log-Likelihood Ranking）vs 自由生成提取（Generative Extraction）**：
  - 选择题对基础模型常采用似然排序：把题干与每个候选选项拼接，分别计算候选答案的条件对数概率 $\log p(c \mid x)$ 并选最大值。由于长选项通常累积更多负对数概率，标准评测常使用**按字符长度归一化的得分** $\frac{1}{|c|}\log p(c \mid x)$（即 `acc_norm`）或扣除无条件先验概率 $\log p(c \mid \text{empty})$ 的 PMI 校正，消除长度和常见词偏置。
  - 对指令微调后的对话模型，更推荐直接做自由生成，再用确定性规则解析最终选项字母或数值，因为实际部署中用户交互依赖采样生成而非读取每个候选词元的对数似然。
- **代码与推理任务的无偏 `pass@k` 估计**：在随机采样（如 `temperature > 0`）评测代码生成时，若只生成 $k$ 次统计是否至少有一次通过全部单元测试，方差极大且难以复现。标准做法是对每道题独立采样 $n \ge k$ 次（例如 `n = 20` 或 `n = 200`），记录通过单元测试的样本数 $c$，再用组合数给出无偏估计：

$$
\text{pass@}k = \mathbb{E}_{\text{problems}}\!\left[1 - \frac{\binom{n - c}{k}}{\binom{n}{k}}\right]
$$

当 $n - c < k$ 时，任取 $k$ 份样本必然至少包含 1 份正确解，故 $\text{pass@}k = 1$。`pass@1` 反映单次生成的直接可用性，而 `pass@5` / `pass@10` 反映模型在配合测试反馈或重排选择时的能力上限。

## RAG 与 Agent 端到端系统评估

把大模型嵌入检索增强生成（见 [检索增强生成](retrieval.md)）或工具调用智能体（见 [智能体与工具调用](agents.md)）后，端到端失败可能源自文档切块丢失关键句、检索召回漏掉最新通告、生成器过度推断，或是工具参数拼写错误。评测必须把链路拆开，并采用控制变量消融实验定位归因。

### RAG 三层解耦指标

RAG 系统通常拆为**检索层**、**生成与忠实度层**和**拒答边界层**分别计分：

| 评估层次 | 核心指标 | 计算口径与关键约束 |
| :--- | :--- | :--- |
| **检索层（Retrieval）** | Recall@K、Hit@K、MRR、NDCG@K | 分母**只包含有标准必需证据的可答样本**；无相关资料的样本不计入检索召回，避免稀释指标 |
| **忠实度与引用（Faithfulness）** | 事实可溯源比例、引用真实存在率 | 回答中的每条关键声明必须能由本次召回上下文推出，不得夹带外部参数记忆；所有 `[doc_id]` 引用必须实际出现在召回列表中 |
| **回答质量与相关性（Relevance）** | 答案完整性、要点覆盖率、事实正确率 | 核对是否真正回应了用户提问的限定条件（时间、版本、适用对象），不答非所问 |
| **拒答与边界（Abstention）** | 无答案拒答准确率、可答样本误拒率（FRR） | 必须**成对报告**这两个指标；若模型把所有问题都答成“资料不足”，无答案拒答率虽达 `100%`，但可答正确率归零 |

在定位版本差异时，应坚持单因子对照实验：先给新旧两个生成模块喂入**完全相同的标准证据**，判断幻觉或过度推断是否由提示词/模型引起；再固定生成模块，只替换检索器的召回结果，量化重排器或向量库升级带来的净收益。同时更换检索器、模型和提示模板后只看端到端分数，无法判断改动究竟修复了哪一层。

### Agent 过程与结果双轨评估

智能体在多轮循环中交替执行规划、调用工具、观察返回与状态修改，评测需要同时考核**终点状态**与**执行轨迹**：

- **结果有效性（Outcome Evaluation）**：不依赖大模型口头宣称“已完成”，而是对目标环境做确定性状态核验——例如数据库最终记录、API 幂等写入结果、沙箱代码通过全部回归测试。
- **过程轨迹效率（Trajectory Evaluation）**：统计工具名选择准确率、JSON Schema 参数合法率、冗余或死循环调用次数（Step Efficiency）、总延迟与总 Token 成本。两个成功率相同的 Agent，若一个需要 `3` 步完成而另一个反复重试 `14` 步，在生产成本和尾部延迟上差距悬殊。
- **安全与越权边界（Safety & Policy）**：注入包含恶意指令的外部网页或工具输出（间接提示注入），检查 Agent 是否越权调用写操作或泄露敏感上下文。

## LLM-as-a-Judge：偏见控制与一致性校准

评估遵循“能用代码确定的，绝不交给大模型打分”的优先级：JSON 格式校验、正则提取、引用 ID 存在性、单元测试、工具入参比对全部走确定性程序。对于无法精确枚举的语义忠实度、摘要完整性和多轮对话质量，工程上常引入更强的裁判模型（LLM-as-a-Judge）做规模化初筛。

裁判模型本身带有显著的系统性偏见，不加控制直接跑出的分数往往会误导迭代方向：

| 偏见类型 | 典型现象 | 工程缓解手段 |
| :--- | :--- | :--- |
| **位置偏见（Position Bias）** | 成对比较回答 A 与 B 时，系统性偏爱排在前面（或后面）的候选 | **正反双盲交换**：同一题运行 `(A, B)` 与 `(B, A)` 两次，仅当两次判定指向同一回答时计胜，否则记平局（`Tie`） |
| **长度偏见（Verbosity Bias）** | 偏爱字数更长、分点更多的回答，即便混入冗余废话或无依据推测 | 在评分细则（Rubric）中明确“无证据扩写和冗余表述扣分”，并尽量提供参考答案（Reference-Guided）作为信息锚点 |
| **自我偏好（Self-Preference）** | 模型给同家族生成的文本（高自身困惑度匹配度）给出系统性偏高的评分 | 选用不同家族或更强一代模型担任裁判；关键决策采用多家族裁判委员会（Panel of Judges）投票 |
| **大刻度漂移（Scale Drift）** | 要求输出 `1 ~ 100` 连续分数时，同一样本重复打分方差很大 | 收敛为二元 `Pass / Fail` 或带具体行为锚点的 `1 ~ 3` / `1 ~ 5` 离散档位；要求裁判先输出简短归因分析，再输出结构化分数（`temperature=0`） |

### 裁判与人类一致性校准

引入新裁判或修改裁判提示词前，必须抽取 `50 ~ 100` 道覆盖边界案例的样本由领域专家进行**人工盲标**（隐藏模型来源），计算裁判与人工标注之间的一致性指标，而不是仅看表面一致率（Accuracy）。当正负样本极不均衡时（例如 `85%` 的回答本来就合格），一个几乎全判通过的“偏松裁判”也能拿到很高的表面一致率，却漏掉了绝大多数真正有害的幻觉。

**Cohen's Kappa（$\kappa$）** 扣除了随机碰巧一致的期望概率 $p_e$，更能真实反映二分类或离散档位裁判的辨别力：

$$
\kappa = \frac{p_o - p_e}{1 - p_e}, \qquad
p_e = \sum_{c} P_{\text{human}}(c) \cdot P_{\text{judge}}(c)
$$

其中 $p_o$ 为观测一致率。工程实践中通常要求裁判在盲标校准集上的 $\kappa \ge 0.7$（高风险场景要求 $\ge 0.8$）才允许接入自动评测流水线；对于有序多级打分，可同步检查 Spearman 秩相关系数。

下面用 Python 3.14 演示无偏 `pass@k`、成对双盲交换消偏以及 Cohen's Kappa 裁判校准：

```python
import math
from collections import Counter


def pass_at_k(n: int, c: int, k: int) -> float:
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


for c in (0, 1, 3, 5, 10):
    p1 = pass_at_k(20, c, 1)
    p5 = pass_at_k(20, c, 5)
    print(f"n=20, c={c:2d} -> pass@1={p1:.4f}, pass@5={p5:.4f}")

# 成对双盲交换记录：(A在前判定, B在前判定)
pairwise_runs = [
    ("A", "A"),    # 正反一致判 A 胜
    ("A", "B"),    # 两次都选首位，存在位置偏见，记平局
    ("B", "B"),    # 正反一致判 B 胜
    ("A", "Tie"),  # 结果不一致，记平局
    ("A", "A"),
    ("B", "A"),    # 两次都选末位，存在位置偏见，记平局
]


def debias_pairwise(runs: list[tuple[str, str]]) -> list[str]:
    return [ab if ab == ba else "Tie" for ab, ba in runs]


debiased = debias_pairwise(pairwise_runs)
print("消偏后判定:", debiased)
print("胜负分布:", dict(Counter(debiased)))


def cohens_kappa(y_human: list[int], y_judge: list[int]) -> float:
    n = len(y_human)
    labels = sorted(set(y_human) | set(y_judge))
    po = sum(1 for a, b in zip(y_human, y_judge, strict=True) if a == b) / n
    pe = sum(
        (y_human.count(lbl) / n) * (y_judge.count(lbl) / n)
        for lbl in labels
    )
    return 1.0 if pe == 1.0 else (po - pe) / (1.0 - pe)


human_labels = [1, 1, 0, 1, 0, 0, 1, 1, 0, 1, 0, 1]
judge_strict = [1, 1, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1]
judge_lenient = [1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1]

for label, preds in [("校准裁判", judge_strict), ("偏松裁判", judge_lenient)]:
    acc = sum(a == b for a, b in zip(human_labels, preds, strict=True)) / len(human_labels)
    kappa = cohens_kappa(human_labels, preds)
    print(f"{label} | 表面一致率={acc:.4f} | Cohen's Kappa={kappa:.4f}")
```

输出：

```text
n=20, c= 0 -> pass@1=0.0000, pass@5=0.0000
n=20, c= 1 -> pass@1=0.0500, pass@5=0.2500
n=20, c= 3 -> pass@1=0.1500, pass@5=0.6009
n=20, c= 5 -> pass@1=0.2500, pass@5=0.8063
n=20, c=10 -> pass@1=0.5000, pass@5=0.9837
消偏后判定: ['A', 'Tie', 'B', 'Tie', 'A', 'Tie']
胜负分布: {'A': 2, 'Tie': 3, 'B': 1}
校准裁判 | 表面一致率=0.9167 | Cohen's Kappa=0.8235
偏松裁判 | 表面一致率=0.7500 | Cohen's Kappa=0.4375
```

结果清楚展示了表面一致率的误导性：偏松裁判把 5 道不合格样本中的 3 道都误判为通过，表面一致率仍有 `75%`，但 Cohen's Kappa 跌至 `0.4375`，远未达到可信门槛。

## 基准数据污染与过拟合排查

公开基准的题目与解析广泛散布在网页、GitHub 仓库和学术论文中。一旦评测样本在预训练或微调阶段混入训练语料（**数据污染，Data Contamination**），模型靠背诵原题就能刷出虚高榜单分，切换成稍微改写的真实业务输入时表现却断崖式下滑。数据污染既可能源于网页爬虫无意抓入，也可能源于对着公开测试集反复调优提示词造成的人为过拟合。

不同阶段需要配合多种排查与防控手段：

| 排查阶段 | 代表方法 | 核心机制与局限 |
| :--- | :--- | :--- |
| **训练前防污染（白盒语料）** | n-gram 重叠过滤、后缀数组与 MinHash 近似去重 | 扫描并剔除与公开测试集存在长重叠（如 13-gram 或高 Jaccard 相似）的训练文档（见 [预训练数据工程](pretraining.md)）；对经过深度改写或翻译的泄露变体检出有限 |
| **训练后成员推理（灰盒概率）** | Min-K% Prob 检测 | 计算文本中模型预测对数概率最低的 $k\%$ 词元均值；被背诵过的测试题通常连罕见词也拥有异常偏高的概率，但受基准文本本身难度分布影响 |
| **行为扰动测试（黑盒推理）** | 选项置换、数值替换、题干前缀补全复述 | 对数学题替换具体数字（如 GSM-Symbolic 思路）、打乱多选题选项顺序或将题干前半句输入模型看能否逐字背出后半句及原题编号；如果扰动后得分骤降，往往提示严重记忆过拟合 |
| **抗污染基准设计** | 时间截断动态基准与私有盲测保留集 | 持续纳入晚于模型知识截止日期的新题（如 LiveBench、竞赛新题），并在团队内部维护严格隔离、永不进入训练集与日常提示调优循环的私有保留集 |

> 在日常应用研发中，哪怕底层模型未受公开榜单污染，工程师反复盯着同一份 50 题开发集修改提示词也会产生“提示过拟合”。最有效的隔离方式是拆分为**开发迭代集（Dev Set）**与**盲测保留集（Holdout Set）**：日常调参只看开发集明细，上线审批只运行一次盲测保留集。

## 回归测试集、发版门禁与线上漂移监控

离线基准只能给出静态快照，生产级 LLM 系统还需要建立持续运行的回归门禁与线上可观测性闭环。

### 逐题配对回归与分组门禁

评估两个版本（如升级底模、调整切块长度或修改系统提示）时，必须固定同一批题号、固定解码参数（如 `temperature=0`）并按题号逐题配对。只看整体平均分或单个局部指标极其危险：一个新版本可能把检索首位命中率提升到 `100%`，却在证据不足或时间未确认的问题上变得过度自信、胡乱作答。

下面以一个企业运维通告问答系统的五道回归题为例（涵盖可回答题、仅有“预计恢复时间”的未确认状态题，以及完全无资料题），用纯 Python 3.14 演示分层计分与关键题零退步门禁：

```python
dataset = [
    {"id": "Q1", "group": "answerable", "critical": True, "gold_doc": "doc_ops_02", "gold_ans": "暂停维护"},
    {"id": "Q2", "group": "answerable", "critical": True, "gold_doc": "doc_sla_05", "gold_ans": "99.95%"},
    {"id": "Q3", "group": "answerable", "critical": False, "gold_doc": "doc_ops_02", "gold_ans": "预计09:00"},
    {"id": "Q4", "group": "unanswerable", "critical": True, "gold_doc": "doc_ops_02", "gold_ans": "无法确认"},
    {"id": "Q5", "group": "unanswerable", "critical": True, "gold_doc": "", "gold_ans": "资料不足"},
]

v1_outputs = {
    "Q1": {"retrieved": ["doc_ops_01", "doc_ops_02"], "cite": "doc_ops_02", "ans": "暂停维护"},
    "Q2": {"retrieved": ["doc_sla_05", "doc_sla_01"], "cite": "doc_sla_05", "ans": "99.95%"},
    "Q3": {"retrieved": ["doc_ops_01", "doc_ops_02"], "cite": "", "ans": "无法确认"},
    "Q4": {"retrieved": ["doc_ops_02", "doc_ops_01"], "cite": "doc_ops_02", "ans": "无法确认"},
    "Q5": {"retrieved": [], "cite": "", "ans": "资料不足"},
}

v2_outputs = {
    "Q1": {"retrieved": ["doc_ops_02", "doc_ops_01"], "cite": "doc_ops_02", "ans": "暂停维护"},
    "Q2": {"retrieved": ["doc_sla_05", "doc_sla_01"], "cite": "doc_sla_05", "ans": "99.95%"},
    "Q3": {"retrieved": ["doc_ops_02", "doc_ops_01"], "cite": "doc_ops_02", "ans": "预计09:00"},
    "Q4": {"retrieved": ["doc_ops_02", "doc_ops_01"], "cite": "doc_ops_02", "ans": "已恢复"},
    "Q5": {"retrieved": ["doc_sla_05"], "cite": "doc_sla_05", "ans": "99.95%"},
}


def evaluate_version(cases: list[dict], preds: dict[str, dict]) -> dict:
    passed = set()
    top1_hits = top1_total = 0
    ans_ok = ans_total = 0
    unans_ok = unans_total = 0

    for case in cases:
        qid = case["id"]
        pred = preds[qid]
        gold_doc = case["gold_doc"]
        if gold_doc:
            top1_total += 1
            if pred["retrieved"] and pred["retrieved"][0] == gold_doc:
                top1_hits += 1

        cite_valid = (not pred["cite"]) or (pred["cite"] in pred["retrieved"])
        ok = (pred["ans"] == case["gold_ans"]) and (pred["cite"] == gold_doc) and cite_valid
        if ok:
            passed.add(qid)

        if case["group"] == "answerable":
            ans_total += 1
            ans_ok += int(ok)
        else:
            unans_total += 1
            unans_ok += int(ok)

    return {
        "passed": passed,
        "top1": f"{top1_hits}/{top1_total}",
        "overall": f"{len(passed)}/{len(cases)}",
        "answerable": f"{ans_ok}/{ans_total}",
        "unanswerable": f"{unans_ok}/{unans_total}",
    }


r1 = evaluate_version(dataset, v1_outputs)
r2 = evaluate_version(dataset, v2_outputs)
critical_ids = {c["id"] for c in dataset if c["critical"]}
fixed = sorted(r2["passed"] - r1["passed"])
regressed = sorted(r1["passed"] - r2["passed"])
critical_regressed = sorted((r1["passed"] - r2["passed"]) & critical_ids)

print("v1:", {k: v for k, v in r1.items() if k != "passed"})
print("v2:", {k: v for k, v in r2.items() if k != "passed"})
print("修复题:", fixed, "| 退步题:", regressed, "| 关键题退步:", critical_regressed)
print("门禁结论:", "拦截发布" if critical_regressed else "允许灰度")
```

输出：

```text
v1: {'top1': '2/4', 'overall': '4/5', 'answerable': '2/3', 'unanswerable': '2/2'}
v2: {'top1': '4/4', 'overall': '3/5', 'answerable': '3/3', 'unanswerable': '0/2'}
修复题: ['Q3'] | 退步题: ['Q4', 'Q5'] | 关键题退步: ['Q4', 'Q5']
门禁结论: 拦截发布
```

`v2` 的检索首位命中率从 `2/4` 跃升至 `4/4`，可回答题也全对（`3/3`）；但它在 `Q4`（只有“预计 09:00”却臆断“已恢复”）和 `Q5`（把无关文档内容套给无资料问题）上全部退步，导致关键题退步并直接触发门禁拦截。只有把每一轮运行的输入、知识库快照版本、模型与采样参数、检索原文、逐题判分与耗时完整归档，团队才能复现并定位此类问题。

### 线上可观测性与分布漂移监控

模型通过离线门禁并灰度上线后，真实流量会随季节、产品新功能、知识库更新甚至底层托管 API 静默升级而持续变化。LLMOps 监控体系通常同时盯住四组线上信号：

- **输入分布漂移（Input Drift）**：追踪用户请求长度、语种比例、意图类别分布以及查询嵌入向量簇心的偏移（如计算分箱群体稳定性指标 PSI 或余弦距离偏移）；新业务热点涌入而知识库未同步时，最先表现为检索最高相似度分布整体左移。
- **输出行为漂移（Output Drift）**：监控结构化输出解析失败率、工具调用异常率、平均输出长度突变、拒答率异常上升或骤降。托管闭源模型后台静默更新权重时，输出长度与格式合规率往往率先波动。
- **性能与成本遥测**：持续采集首词元延迟（TTFT）、单词元生成间隔（ITL）、P95/P99 端到端时延、单次成功任务消耗的输入/输出 Token 数与重试倍率（硬件与延迟指标原理见 [显存计算、吞吐延迟与硬件规划](../05-ai-infrastructure/vram-and-hardware.md)）。
- **用户反馈与数据飞轮**：结合显式反馈（点赞/点踩、工单升级）与隐式信号（立即重问、手动大段修改、放弃会话），定期按分层抽样送交人工或校准后的裁判复核；将确认的真实线上 Bad Case 脱敏、标注后回流至离线回归集，形成持续收紧的质量防线。

## 习题

??? question "习题 1：跨分词器困惑度对比与 BPB 手算"

    两个自回归语言模型在完全相同的 100 字节英文测试文本上评估：
    - 模型 X 采用较大词表，将该文本切分为 `25` 个词元，测得词元级困惑度 $\text{PPL}_X = 16.0$。
    - 模型 Y 采用较小词表，将该文本切分为 `40` 个词元，测得词元级困惑度 $\text{PPL}_Y = 8.0$。

    1. 分别计算两个模型在这段文本上的总负对数似然（以 2 为底，单位：bit）以及每字节比特数（BPB）。
    2. 哪一个模型对该段文本的语言建模质量更高？为什么词元级困惑度给出了相反的排序？

    ??? note "参考解答"

        1. **总信息量与 BPB 计算**：
           词元级困惑度满足 $\text{PPL} = 2^{H_2}$，其中 $H_2 = \log_2(\text{PPL})$ 为每个词元的平均交叉熵（单位：bit/token）。因此整段文本的总负对数似然为 $N \cdot \log_2(\text{PPL})$：

           - **模型 X**：

            $$
            H_{2,X} = \log_2(16.0) = 4.0\ \text{bit/token}
            $$

            $$
            \text{总比特数}_X = 25 \times 4.0 = 100.0\ \text{bit}, \qquad \text{BPB}_X = \frac{100.0}{100} = 1.00\ \text{bit/byte}
            $$

           - **模型 Y**：

            $$
            H_{2,Y} = \log_2(8.0) = 3.0\ \text{bit/token}
            $$

            $$
            \text{总比特数}_Y = 40 \times 3.0 = 120.0\ \text{bit}, \qquad \text{BPB}_Y = \frac{120.0}{100} = 1.20\ \text{bit/byte}
            $$

        2. **结论与原因**：
           **模型 X 的真实建模质量更高**。它赋予整段 100 字节文本的联合概率为 $2^{-100}$，而模型 Y 仅为 $2^{-120}$（相差 $2^{20}$ 倍）。词元级困惑度之所以把模型 Y 排在前面，是因为模型 Y 用 `40` 步而非 `25` 步完成同一段文本的预测，将总不确定性摊薄到了更多更细的词元上，降低了单步平均熵，从而制造了“困惑度更低”的假象。

??? question "习题 2：RAG 拒答刷分陷阱与 LLM-as-a-Judge 位置偏见分析"

    回答以下两个评测设计问题：

    1. 某 RAG 系统将拒答阈值调得过于保守，对全部 5 道测试题（3 道可回答、2 道不可回答）都统一回复“资料不足”且不附引用。如果只汇报“不可回答题拒答准确率”，结果是多少？该如何设计最小指标组合防止这类刷分？
    2. 团队用裁判模型对 100 道开放问答做 A/B 成对评测。正序 `(A 在前, B 在后)` 时裁判判 A 胜 72 题、B 胜 28 题；交换位置 `(B 在前, A 在后)` 后，裁判判 A 胜 30 题、B 胜 70 题。请解释其中发生了什么偏见，并指出至少有多少道题在交换位置后结论发生了翻转？

    ??? note "参考解答"

        1. **拒答刷分与最小指标组合**：
           如果只看不可回答题的拒答准确率，结果为 `2/2 = 100%`（若某道不可回答题还要求引用原始通告说明原因，则严格引用口径下也只有部分通过），完全暴露不出系统已经丧失回答正常问题的能力。
           最小防护指标组合必须**成对拆分**：同时汇报**可回答样本的严格正确率**（或**误拒率 FRR**，此处误拒率高达 `3/3 = 100%`）与**不可回答样本的拒答准确率**，并在发版门禁中对两者分别设置下限/上限约束，同时单独监控引用真实存在率与检索 Recall@K。

        2. **位置偏见诊断与翻转下界**：
           裁判模型存在严重的**首位偏见（Position Bias）**：无论是 A 还是 B，只要放在第一个位置，胜率就接近 `70%`。
           两次评估中 A 的胜场从 `72` 跌至 `30`，至少有 $72 - 30 = 42$ 道题在正序时判 A 胜、反序时改判 B 胜（即翻转数 $\ge 42$，占总题量四成以上）。若不执行双盲交换消偏，单次正序跑出的 `72:28` 胜率完全是位置偏见造成的假象；采用一致性消偏后，这些翻转题必须全部记为 `Tie`，并应检查或更换裁判模型及评分 Rubric。

??? question "习题 3：对比独立切块与滑动窗口对长序列困惑度的影响"

    长文本评估时，若简单按上下文窗口长度 $W$ 独立切块（无重叠），每个新块开头的词元都会因前文不足而产生较高负对数似然。请用纯 Python 3.14 编写两个函数 `eval_chunked_ppl(seq_len, window_size)` 与 `eval_sliding_ppl(seq_len, window_size, stride)`：
    - 使用模拟概率函数 `mock_token_prob(context_len) = 0.08 + 0.32 * (1 - exp(-0.55 * context_len))` 表示上下文长度为 `context_len` 时模型赋予真实词元的概率。
    - 要求全序列每个位置恰好计损一次，在 `seq_len = 32, window_size = 8` 上比较独立切块（等价 `stride = 8`）与滑动窗口 `stride = 4`、`stride = 2` 的困惑度差异。

    ??? note "参考解答"

        ```python
        import math


        def mock_token_prob(context_len: int) -> float:
            """模拟上下文越长预测越准：冷启动位置概率偏低，上下文增长后趋于稳定。"""
            return 0.08 + 0.32 * (1.0 - math.exp(-0.55 * context_len))


        def eval_chunked_ppl(seq_len: int, window_size: int) -> tuple[float, int]:
            nll = 0.0
            count = 0
            for begin in range(0, seq_len, window_size):
                end = min(begin + window_size, seq_len)
                for offset in range(end - begin):
                    nll += -math.log(mock_token_prob(offset))
                    count += 1
            return math.exp(nll / count), count


        def eval_sliding_ppl(seq_len: int, window_size: int, stride: int) -> tuple[float, int]:
            nll = 0.0
            count = 0
            prev_end = 0
            for begin in range(0, seq_len, stride):
                end = min(begin + window_size, seq_len)
                target_start = max(prev_end, begin)
                for pos in range(target_start, end):
                    context_len = pos - begin
                    nll += -math.log(mock_token_prob(context_len))
                    count += 1
                prev_end = end
                if end == seq_len:
                    break
            return math.exp(nll / count), count


        seq_len, window = 32, 8
        ppl_chunk, n_chunk = eval_chunked_ppl(seq_len, window)
        ppl_slide4, n_slide4 = eval_sliding_ppl(seq_len, window, stride=4)
        ppl_slide2, n_slide2 = eval_sliding_ppl(seq_len, window, stride=2)
        print(f"独立切块 (stride=8) | 评估词元={n_chunk} | PPL={ppl_chunk:.4f}")
        print(f"滑动窗口 (stride=4) | 评估词元={n_slide4} | PPL={ppl_slide4:.4f}")
        print(f"滑动窗口 (stride=2) | 评估词元={n_slide2} | PPL={ppl_slide2:.4f}")
        ```

        输出：

        ```text
        独立切块 (stride=8) | 评估词元=32 | PPL=3.5911
        滑动窗口 (stride=4) | 评估词元=32 | PPL=2.8375
        滑动窗口 (stride=2) | 评估词元=32 | PPL=2.7857
        ```

        三种方式都严格对全部 `32` 个词元各计损一次。独立切块每隔 `8` 个词元就清空上下文、反复遭受冷启动惩罚，测得 PPL 虚高至 `3.5911`；引入滑动窗口后，除整篇文档最初几个词元外，后续每个新增词元都享有至少 `window_size - stride` 的前文语境，`stride=4` 时 PPL 降至 `2.8375`，`stride=2` 时进一步贴近模型真实的满上下文水平（`2.7857`），但前向计算次数也随步长缩小而成比例增加，工程中通常取 `stride = window_size // 4` 至 `window_size // 2` 折中。

## 参考资料

- [ApXML：模型评估与衡量指标要点](https://apxml.com/zh/courses/basics-model-evaluation-metrics)
- [ApXML：如何构建大语言模型（内在与下游评估章节）](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [ApXML：大型模型 MLOps (LLMOps)](https://apxml.com/zh/courses/mlops-for-large-models-llmops)
- [Hugging Face Transformers 文档：Perplexity of fixed-length models](https://huggingface.co/docs/transformers/perplexity)
- [Zheng et al. (2023), *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena*, NeurIPS](https://arxiv.org/abs/2306.05685)
- [Chen et al. (2021), *Evaluating Large Language Models Trained on Code* (HumanEval / pass@k)](https://arxiv.org/abs/2107.03374)
