# 分词、嵌入与文本生成

本文梳理大语言模型处理文本的完整链路：从子词分词的必要性与 BPE、WordPiece、SentencePiece 算法原理出发，分析特殊词元与词表大小权衡、词元嵌入与输出投影、自回归下一词元预测目标与困惑度陷阱，以及贪心、束搜索、Temperature、Top-k、Top-p 与重复惩罚等解码策略。文中纯标准库示例均在 Python 3.14 下实测通过，Hugging Face 参考代码基于 `transformers>=4.46` 与 `torch>=2.2`；应用层的 API 调用、流式消费与结构化输出可结合 [大模型客户端、流式输出与结构化结果](../../Python/05-applications/03-ai-and-llm-development/01-llm-native-client.md) 阅读。

## 为什么需要子词分词

神经网络无法直接对原始字符串做矩阵运算，文本必须先切分为离散的**词元（Token）**并映射为整数编号，再由嵌入层转换为稠密向量。这一步看似只是预处理，实则直接决定模型的词表显存开销、有效上下文窗口长度以及对罕见词和多语言文本的泛化能力。

早期的两种极端切分方案都存在明显瓶颈：

- **词级分词（Word-level）**：按空格与标点切分整词。在真实多语言语料和代码中，形态变化（如 `play / played / playing`）、拼写变体、专有名词与数字组合会让词表轻松突破数百万；不仅嵌入矩阵和输出层 Softmax 显存暴涨，一旦遇到训练词表之外的**未登录词（OOV，Out-of-Vocabulary）**，就只能全部折叠为 `<UNK>`，彻底丢失原词信息。
- **字符级分词（Character-level）**：词表极小且几乎没有 OOV，但语义颗粒度过细，一条常规段落动辄展开为数千步；在 [自注意力机制](../03-deep-learning/attention.md) 的 `O(n^2)` 计算复杂度下，序列拉长数倍会直接放大训练与推理成本，模型也必须耗费大量层数先重新拼凑基础词义。

**子词分词（Subword Tokenization）**在两端之间取得平衡：高频整词保留为单个词元，低频词或复合词拆分为有意义的词根与词缀组合（例如 `unhappiness` 拆为 `un` + `happi` + `ness`），既把词表规模稳定在几万至十几万，又能把几乎任意新词无损表示出来。

| 分词粒度 | 典型词表规模 | 序列长度 | OOV 处理能力 | 多语言与代码适配 | 典型代表 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 词级分词 | 数十万至数百万 | 最短 | 差，依赖 `<UNK>` 兜底 | 弱，屈折语与无空格语种切分困难 | 早期 Word2Vec、传统统计语言模型 |
| 字符级分词 | 数百至数万（含 Unicode） | 极长 | 较好，仍可能遇到生僻 Unicode | 通用但计算效率低 | 早期字符 RNN、ByT5（字节级） |
| 字符起点子词 | `30k ~ 64k` | 适中 | 强，罕见词退回子词或单字符 | 需配合预分词或 SentencePiece | BERT（WordPiece）、T5（Unigram） |
| 字节级子词（BBPE） | `50k ~ 152k` | 短至适中 | 极强，任意文本均可退回 256 字节 | 统一处理多语言、Emoji 与代码符号 | GPT-2/4、Llama 3、Qwen 2.5 |

一次完整的文本生成流程在词元空间里首尾相连：

```mermaid
flowchart LR
    A["原始输入文本"] --> B["规范化与预分词"]
    B --> C["子词切分与 ID 映射"]
    C --> D["Token Embedding 查表"]
    D --> E["多层因果 Transformer"]
    E --> F["LM Head 输出词表 Logits"]
    F --> G["解码与采样策略"]
    G --> H["逆映射回文本并追加上下文"]
    H -.->|"下一自回归步"| D
```

## 主流子词分词算法原理

当前大语言模型普遍采用三大子词算法家族：字节对编码（BPE）、WordPiece 与基于 Unigram 语言模型的 SentencePiece 实现。三者都以统计语料为驱动，但在构建方向、打分准则与推理切分方式上各有侧重。

### 字节对编码（BPE）与字节级 BPE

**字节对编码（BPE，Byte Pair Encoding）**最初由 Philip Gage 于 1994 年作为数据压缩算法提出，后由 Sennrich 等人引入神经机器翻译并成为 GPT、Llama 3、Qwen 等现代大语言模型的主流分词器。其训练过程是自底向上的贪心迭代合并：

1. **初始化**：确定目标词表大小 $|V|_{\text{target}}$。将语料切分为词并统计词频，把每个词拆成最小符号序列，末尾附加词尾标记 `</w>`（或词首空白标记）以区分词边界；所有去重后的基础符号构成初始词表。
2. **迭代合并**：重复以下步骤直到词表达到 $|V|_{\text{target}}$ 或已无可合并相邻对：
   - 遍历当前切分状态，按词频加权统计所有相邻符号对 $(s_1, s_2)$ 的出现次数；
   - 选出频次最高的符号对 $(s_1^*, s_2^*)$，合成新符号 $s_{12} = s_1^* s_2^*$ 加入词表；
   - 将语料中所有相邻的 $(s_1^*, s_2^*)$ 替换为 $s_{12}$，并按顺序将合并规则 `s1* + s2* -> s12` 写入有序合并表（Merge Table）。

推理编码新文本时，先将词拆分为初始符号序列，再**严格按照训练时记录的合并优先级顺序**依次应用匹配规则，直至没有规则可触发。因为早期合并会改变相邻关系，**合并表的先后顺序与词表集合本身同样重要**。

**字节级 BPE（Byte-Level BPE，BBPE）**由 GPT-2 推广：它不以 Unicode 字符作为起点，而是先将文本按 UTF-8 编码为字节流，用 `256` 个基础字节构成初始词表。这样无论输入中出现生僻汉字、数学符号还是冷门 Emoji，都不会触发字符级 `<UNK>`。为了防止常用标点、空白符与正文词混在一起合并出大量冗余变体，现代 BBPE（如 `tiktoken`、Llama 3 与 Qwen 分词器）会在 BPE 之前先用正则表达式做**预分词（Pre-tokenization）**，例如将连续数字按固定位数切块、隔离换行符，并把前导空格映射为可见占位符（如 `Ġ`，Unicode `U+0120`）。

下面用 Python 3.14 标准库实现一个精简的 BPE 训练与编码器，完整追踪经典语料 `{"low": 5, "lower": 2, "newest": 6, "widest": 3}` 的前 8 轮合并，再对未见词做分词并展示 UTF-8 字节级编码对中文的回退表示：

```python
from collections import Counter


def get_pair_counts(word_splits: dict[tuple[str, ...], int]) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for symbols, freq in word_splits.items():
        for i in range(len(symbols) - 1):
            counts[(symbols[i], symbols[i + 1])] += freq
    return counts


def merge_symbols(symbols: tuple[str, ...], pair: tuple[str, str]) -> tuple[str, ...]:
    merged: list[str] = []
    i = 0
    while i < len(symbols):
        if i < len(symbols) - 1 and (symbols[i], symbols[i + 1]) == pair:
            merged.append(pair[0] + pair[1])
            i += 2
        else:
            merged.append(symbols[i])
            i += 1
    return tuple(merged)


def train_bpe(word_freqs: dict[str, int], num_merges: int) -> list[tuple[str, str]]:
    splits = {(*word, "</w>"): freq for word, freq in word_freqs.items()}
    merges: list[tuple[str, str]] = []
    for step in range(1, num_merges + 1):
        pair_counts = get_pair_counts(splits)
        if not pair_counts:
            break
        # 频次相同时按字典序稳定打破平局
        best_pair = min(pair_counts, key=lambda p: (-pair_counts[p], p))
        best_freq = pair_counts[best_pair]
        merges.append(best_pair)
        splits = {merge_symbols(sym, best_pair): freq for sym, freq in splits.items()}
        print(
            f"第 {step} 轮合并: {best_pair[0]} + {best_pair[1]} -> "
            f"{best_pair[0] + best_pair[1]} (频次={best_freq})"
        )
    return merges


def encode_word(word: str, merges: list[tuple[str, str]]) -> list[str]:
    symbols: tuple[str, ...] = (*word, "</w>")
    for pair in merges:
        symbols = merge_symbols(symbols, pair)
    return list(symbols)


corpus_freqs = {"low": 5, "lower": 2, "newest": 6, "widest": 3}
learned_merges = train_bpe(corpus_freqs, num_merges=8)

for sample in ["lowest", "widest", "newer", "unseen"]:
    print(f"分词 {sample!r:8s} -> {encode_word(sample, learned_merges)}")

utf8_bytes = "词元".encode("utf-8")
print("UTF-8 字节序列:", [hex(b) for b in utf8_bytes], f"(共 {len(utf8_bytes)} 字节)")
```

输出：

```text
第 1 轮合并: e + s -> es (频次=9)
第 2 轮合并: es + t -> est (频次=9)
第 3 轮合并: est + </w> -> est</w> (频次=9)
第 4 轮合并: l + o -> lo (频次=7)
第 5 轮合并: lo + w -> low (频次=7)
第 6 轮合并: e + w -> ew (频次=6)
第 7 轮合并: ew + est</w> -> ewest</w> (频次=6)
第 8 轮合并: n + ewest</w> -> newest</w> (频次=6)
分词 'lowest' -> ['low', 'est</w>']
分词 'widest' -> ['w', 'i', 'd', 'est</w>']
分词 'newer'  -> ['n', 'ew', 'e', 'r', '</w>']
分词 'unseen' -> ['u', 'n', 's', 'e', 'e', 'n', '</w>']
UTF-8 字节序列: ['0xe8', '0xaf', '0x8d', '0xe5', '0x85', '0x83'] (共 6 字节)
```

观察输出结果：`lowest` 从未出现在训练语料里，但 BPE 将其切分为有意义的词干和最高级后缀 `['low', 'est</w>']`；而完全未见的 `unseen` 则平滑退回为单字符序列。而在 UTF-8 字节级 BPE 中，即使词表里没有收录中文词“词元”，它也会回退为 6 个确定存在的字节词元，不会产生未知符号。

### WordPiece 与 Unigram（SentencePiece）

**WordPiece**（应用于 BERT、DistilBERT 等编码器模型）同样自底向上合并相邻符号，但选择准则不是原始频次，而是最大化一元语言模型的训练语料对数似然增益，等价于按如下互信息启发式评分排序：

$$
\operatorname{score}(s_1, s_2) = \frac{\operatorname{count}(s_1 s_2)}{\operatorname{count}(s_1) \cdot \operatorname{count}(s_2)}
$$

这一评分倾向优先合并“单个分量较少独立出现、但组合在一起高度固定”的片段，避免把高频虚词或常见字母无差别吞并。推理时，WordPiece **不保存合并顺序表**，而是直接基于最终词表执行贪心正向最长匹配（MaxMatch），并对非词首子词加注 `##` 前缀（如 `playing` 切分为 `['play', '##ing']`）；若某个起始子串完全无法匹配词表，整词才退化为 `[UNK]`。

**Unigram 语言模型**则反其道而行之，采用**自顶向下的概率剪枝**：

1. 先从语料中构建远超目标规模的初始候选子词集合（通常包含所有基础字符与高频子串）。
2. 假设句子切分 $\mathbf{x} = (x_1, x_2, \dots, x_m)$ 中各子词相互独立，整个切分的概率为连乘积：

$$
P(\mathbf{x}) = \prod_{i=1}^{m} p(x_i), \qquad \mathbf{x}^* = \arg\max_{\mathbf{x} \in \mathcal{S}(X)} \sum_{i=1}^{m} \log p(x_i)
$$

3. 使用 EM 算法估计每个子词的概率 $p(x_i)$，计算删去每个候选子词后整体语料似然的损失量，按比例淘汰似然损失最小的底部子词（通常每轮删去 `10% ~ 20%`），并始终保留单字符防止无法切分，迭代直到词表收缩至目标大小。
4. 推理阶段用 **Viterbi 动态规划**在所有合法切分集合 $\mathcal{S}(X)$ 中找出概率最高的切分路径，并支持训练期做子词正则化（随机采样次优切分以增强鲁棒性）。

**SentencePiece** 本身是一套语言无关的分词工具实现（同时支持 Unigram 与 BPE 两种算法，被 T5、Llama 1/2、Gemma 采用）。它直接将原始 Unicode 文本流作为输入，不依赖针对英语设计的空格预分词器，而是将空格编码为特殊元符号 `▁`（Unicode `U+2581`，例如 `"Hello world"` 变为 `"▁Hello▁world"`），使得解码还原只需直接拼接子词再把 `▁` 替换回空格，天然保证无损往返（Lossless Round-trip），且对中文、日文等无显式空格语言非常友好。

| 维度 | 传统 BPE | 字节级 BPE（BBPE） | WordPiece | Unigram（SentencePiece） |
| :--- | :--- | :--- | :--- | :--- |
| 构建方向 | 自底向上合并 | 自底向上合并 | 自底向上合并 | 自顶向下剪枝 |
| 选择准则 | 最高共现频次 | 最高共现频次 | 似然增益（频次比） | 删词后语料似然损失最小 |
| 推理策略 | 按训练合并顺序逐条应用 | 正则预分词 + 按序合并 | 正向最长匹配（MaxMatch） | Viterbi 最优路径动态规划 |
| 空格与边界 | 词尾 `</w>` 标记 | 前导空格映射为 `Ġ` 等符号 | 词中延续片段加 `##` 前缀 | 空格显式编码为 `▁` 符号 |
| 典型模型 | 早期 NMT、GPT-1 | GPT-2/4、Llama 3、Qwen 2.5 | BERT、DistilBERT | T5、Llama 1/2、Gemma |

## 特殊词元与词表大小权衡

除了常规文本子词，分词器还需要维护一组**特殊词元（Special Tokens）**，它们拥有独立 ID，在分词流程中被整体识别且**绝不参与子词拆分**，用来标定序列结构与对话协议：

| 特殊词元类型 | 常见写法示例 | 核心作用 | 工程注意事项 |
| :--- | :--- | :--- | :--- |
| 序列起止标记 | `<BOS>` / `<s>`、`<EOS>` / `</s>` | 标识文档开始与生成停止条件 | 推理时未正确配置停止 ID 会导致生成无法终止或续写胡言乱语 |
| 填充标记 | `<PAD>` / `<\|pad\|>` | 批处理不等长序列对齐 | 必须配合 Attention Mask 屏蔽；生成式模型批推理通常采用**左侧填充** |
| 未知标记 | `<UNK>` | 无法映射时的兜底符号 | 字节级 BPE 正常编码下几乎不触发，但保留作协议兼容 |
| 对话角色边界 | `<\|im_start\|>`、`<\|im_end\|>`、`<\|eot_id\|>` | 区分 `system`、`user`、`assistant` 边界 | 训练与推理的 Chat Template 必须完全一致，否则触发严重退化 |
| 代码填充标记 | `<\|fim_prefix\|>`、`<\|fim_middle\|>`、`<\|fim_suffix\|>` | 支持代码编辑器光标中段补全（FIM） | 仅支持代码补全训练的模型具备有效语义 |

确定词表大小 $|V|$ 是架构设计中的核心折中，直接关联嵌入参数量、序列压缩率与推理吞吐：

- **嵌入与输出头参数开销**：若输入嵌入层 $E \in \mathbb{R}^{|V| \times d_{\text{model}}}$ 与输出分类头 $W_{\text{lm}} \in \mathbb{R}^{|V| \times d_{\text{model}}}$ 不共享权重，两者合计占据 $2 |V| d_{\text{model}}$ 参数。对 70B 级大模型（$d_{\text{model}} = 8192$），`|V| = 128k` 的词表层约占 2.1B 参数（约 `3%`）；但对 1B 级端侧小模型（$d_{\text{model}} = 2048$），同样 128k 词表若不共享权重会高达 `0.52B`，占比超过一半，大幅挤占 Transformer 主干容量。
- **压缩率（Fertility）与上下文效率**：以平均每个词或每个字符切出的词元数衡量。从 Llama 2 的 `32k` 扩大到 Llama 3 的 `128k` 和 Qwen 2.5 的 `152k`，核心收益在于大幅提升中文、非拉丁语系和代码符号的压缩率——原本 3 个字节词元表示一个汉字，扩大词表后常见汉字和常用词组直接占 1 个词元。序列缩短 30%～50% 意味着同样的上下文窗口能塞入更多文档，自回归解码步数同比例减少，直接降低首字之后的总生成耗时。
- **长尾训练充分性与硬件对齐**：词表并非越大越好。词表过大时，大量低频尾部词元在整个预训练过程中只出现寥寥数次，对应的嵌入向量更新不足，同时输出层 Softmax 的 `O(B * L * |V|)` 显存与计算量上升。此外，工程上通常将 $|V|$ 补齐为 `64` 或 `128` 的整数倍（即便多出几十个保留槽位），以契合 GPU Tensor Core 的矩阵分块对齐。

## 词元嵌入与输出投影

分词得到的整数 ID 本身没有数值顺序含义——编号 `1024` 与 `1025` 在语义上毫无必然联系。模型的入口是一张可学习的**嵌入查找表（Token Embedding Matrix）** $E \in \mathbb{R}^{|V| \times d_{\text{model}}}$：对于输入序列中的第 $t$ 个词元编号 $x_t \in \{0, \dots, |V|-1\}$，嵌入层直接取出矩阵第 $x_t$ 行作为该位置的初始向量表示（数学上等价于将 one-hot 向量 $\mathbf{o}_{x_t}$ 与 $E$ 相乘）：

$$
\mathbf{e}_t = E[x_t] = \mathbf{o}_{x_t}^\top E \in \mathbb{R}^{d_{\text{model}}}
$$

输入 `(batch, seq_len)` 的整数索引张量经查表后变为 `(batch, seq_len, d_model)` 的浮点张量。需要区分的是，Token Embedding 给出的是**上下文无关的静态语义起点**；只有经过多层 [自注意力与前馈网络](../03-deep-learning/attention.md) 反复交互，同一词元在不同上下文中（例如“苹果发布了新芯片”与“吃一个苹果”）才会分化出完全不同的隐藏状态向量 $\mathbf{h}_t \in \mathbb{R}^{d_{\text{model}}}$。

在解码器顶层，**语言模型输出头（LM Head）** 通过线性投影将最终隐藏状态 $\mathbf{h}_t$ 映射回整个词表空间，得到未归一化的对数几率（Logits）向量 $\mathbf{z}_t \in \mathbb{R}^{|V|}$，再经 Softmax 转换为下一个词元的条件概率分布：

$$
\mathbf{z}_t = W_{\text{lm}} \mathbf{h}_t \in \mathbb{R}^{|V|}, \qquad P_\theta(v \mid x_{\le t}) = \frac{\exp(z_{t,v})}{\sum_{j=1}^{|V|} \exp(z_{t,j})}
$$

工程上常见两种参数配置：**权重绑定（Weight Tying）**令 $W_{\text{lm}} = E$，显著减少小模型的词表参数量并带来一定正则效果；**解绑输出头（Untied LM Head）**则允许输入表示空间与输出预测空间独立优化，在数十亿以上参数规模且多语言词表较大的现代模型中（如 Llama 3、Qwen 7B+）通常能获得略优的语言建模损失。

## 自回归下一词元预测与困惑度

解码器大语言模型在 [预训练](pretraining.md) 阶段使用最简洁而通用的自监督目标——**自回归下一词元预测（Next-Token Prediction）**。依据概率链式法则，任意词元序列 $\mathbf{x} = (x_1, x_2, \dots, x_T)$ 的联合概率可以无损分解为逐步条件概率的乘积：

$$
P_\theta(x_1, x_2, \dots, x_T) = \prod_{t=1}^{T} P_\theta(x_t \mid x_{<t})
$$

训练时采用 **Teacher Forcing** 机制：将完整序列右移一位，输入为 `(x_1, x_2, ..., x_{T-1})`，监督标签为 `(x_2, x_3, ..., x_T)`。借助因果掩码阻止位置 $t$ 偷看未来位置，一次前向传播即可并行算出全部位置的条件分布，优化所有预测位置上的平均负对数似然（交叉熵损失）：

$$
\mathcal{L}_{\text{CE}}(\theta) = -\frac{1}{T} \sum_{t=1}^{T} \log P_\theta(x_t \mid x_{<t})
$$

在语言建模的内在评估中，最常见的指标是**困惑度（Perplexity，PPL）**，即自然对数交叉熵损失的指数：

$$
\operatorname{PPL} = \exp(\mathcal{L}_{\text{CE}}) = \left(\prod_{t=1}^{T} \frac{1}{P_\theta(x_t \mid x_{<t})}\right)^{1/T}
$$

直觉上，困惑度等价于模型在每一步预测时的“有效分支因子”——若模型在每一步都在 4 个等概率候选中犹豫不决，则 $\operatorname{PPL} = 4$。

> 不同分词器得到的困惑度**不能直接横向比较**。词元切分越细，每一步只需预测更短的片段，单步平均交叉熵通常更低、PPL 看似更漂亮，但整段文本拆出的步数更长，联合概率并未提升。跨分词器公平对比语言模型压缩能力时，应统一换算为与分词无关的**每字节比特数（BPB，Bits Per Byte）**：

$$
\operatorname{BPB} = \frac{-\sum_{t=1}^{T} \log_2 P_\theta(x_t \mid x_{<t})}{N_{\text{bytes}}}
$$

下面的 Python 3.14 代码验证这一关键陷阱：对同一段 14 字节文本，当两个模型赋予完全相同的整句联合概率 $2^{-28}$ 时，粗粒度切分与细粒度切分的 PPL 相差 32 倍，而 BPB 完全一致：

```python
import math

text = "language model"
byte_len = len(text.encode("utf-8"))

# 两种切分赋予整段文本完全相同的总信息量：-log2 P(text) = 28 bits
coarse_probs = [2**-7] * 4   # 4 个较长词元，每步概率 1/128
fine_probs = [2**-2] * 14    # 14 个字符级词元，每步概率 1/4

for name, probs in [("粗粒度 (4 词元)", coarse_probs), ("细粒度 (14 词元)", fine_probs)]:
    ce_nats = -sum(math.log(p) for p in probs) / len(probs)
    ppl = math.exp(ce_nats)
    total_bits = -sum(math.log2(p) for p in probs)
    bpb = total_bits / byte_len
    print(
        f"{name:15s} | 平均 CE={ce_nats:.3f} nats | PPL={ppl:6.2f} "
        f"| 总比特={total_bits:.1f} | BPB={bpb:.3f}"
    )
```

输出：

```text
粗粒度 (4 词元)      | 平均 CE=4.852 nats | PPL=128.00 | 总比特=28.0 | BPB=2.000
细粒度 (14 词元)     | 平均 CE=1.386 nats | PPL=  4.00 | 总比特=28.0 | BPB=2.000
```

此外，困惑度只反映模型在统计分布上对文本的拟合程度，困惑度低并不意味着事实核查准确，也不直接等同于指令遵循或推理能力强。

## 解码策略：从 Logits 到生成文本

推理阶段没有真实标签可供右移，模型必须以自回归循环逐词元生成：先对整段提示词执行一次并行的**预填充（Prefill）**，算出所有历史位置的键值状态并写入 KV Cache，再在**解码（Decode）**阶段每步只前向计算最新生成的 1 个词元，结合缓存的过去键和值输出当前步 Logits，选定新词元后追加回上下文，直至命中 `<EOS>`、达到 `max_new_tokens` 或自定义停止串。

如何从词表维度的 Logits 向量 $\mathbf{z} \in \mathbb{R}^{|V|}$ 中挑出下一个词元，直接决定生成文本的确定性、连贯度与多样性。

### 确定性搜索：贪心解码与束搜索

- **贪心解码（Greedy Decoding）**：每步直接取概率最大的词元 $x_t = \arg\max_v P(v \mid x_{<t})$。计算开销最小且结果完全可复现，适合代码补全、确定性抽取或基准评测；但每步局部最优无法保证整句联合概率最优，开放式长文本生成时容易陷入高频套话或循环复读。
- **束搜索（Beam Search）**：在每一步同时维护 $B$（束宽，Beam Width）条累计对数概率最高的候选序列，下一时间步将这 $B$ 条序列分别展开，再从所有新候选中保留总分最高的前 $B$ 条。由于每多生成一个词元就会叠加一个非正对数概率，原始累加分天然偏向短句，工程上通常引入**长度惩罚（Length Penalty）**因子 $\alpha \in [0.6, 1.0]$ 进行归一化评分：

$$
\operatorname{Score}(\mathbf{x}) = \frac{1}{|\mathbf{x}|^\alpha} \sum_{t=1}^{|\mathbf{x}|} \log P_\theta(x_t \mid x_{<t})
$$

束搜索在机器翻译、语音转写和精确摘要等目标空间较窄的任务中表现扎实；但在开放对话和长篇创作中，过度追求高似然序列反而容易触发神经文本退化（重复、空洞、安全泛化），并且内存与计算开销随束宽 $B$ 线性放大。

### 随机采样与分布整形

开放式生成通常采用受控随机采样，在保留语义连贯性的同时避免单调重复：

- **温度缩放（Temperature）**：在 Softmax 之前将 Logits 除以标量 $T > 0$：

$$
P_T(v) = \frac{\exp(z_v / T)}{\sum_{j=1}^{|V|} \exp(z_j / T)}
$$

  - 当 $T \to 0^+$ 时，最大 Logit 与次大者的差值被无限放大，分布塌缩为 one-hot，退化为贪心解码；
  - 当 $T = 1$ 时，保持模型训练学到的原始校准分布；
  - 当 $T > 1$ 时，高概率峰被压平、长尾概率抬升，分布熵增大，输出更具随机性，但也显著增加拼写、逻辑或格式出错的风险。

- **Top-k 采样**：仅保留概率最高的 $k$ 个词元，将剩余 $|V| - k$ 个长尾词元概率置零后重新归一化采样。实现简单且能切掉极低概率的噪声词，但缺陷是 $k$ 固定不变——当模型极度确信下一个词（例如“中华人民共和国的首都是__”）时，强行保留前 50 个候选会把毫无道理的词放进采样池；反之当上下文高度开放时，过小的 $k$ 又会裁掉合理表达。
- **Top-p（Nucleus，核）采样**：按概率从大到小排序，选取使累计概率首次达到或超过阈值 $p \in (0, 1]$ 的最小候选集合 $V^{(p)}$：

$$
V^{(p)} = \arg\min_{V' \subseteq V} |V'| \quad \text{s.t.} \quad \sum_{v \in V'} P(v \mid x_{<t}) \ge p
$$

  核采样的核心优势是**自适应候选规模**：高置信度尖峰分布下只保留 1～2 个词元，高不确定性平缓分布下自动放宽候选池，显著缓解 Top-k 的刚性截断问题。
- **Min-p 采样与重复惩罚**：
  - **Min-p 采样**将过滤阈值绑定到当前最高概率词元 $p_{\max}$，只保留满足 $P(v) \ge p_{\min} \cdot p_{\max}$ 的候选（常用 $p_{\min} \in [0.05, 0.1]$），在高温度下比 Top-p 更稳定地阻挡低概率噪声。
  - **重复惩罚（Repetition / Frequency / Presence Penalty）**：对上下文中已经出现过的词元压低分数。按乘法缩放时需要注意 Logit 的符号：对正 Logit 除以惩罚系数 $\rho > 1$，对负 Logit 则应**乘以** $\rho$，否则负值除以大于 1 的数反而会被抬高。

多个采样开关同时启用时，主流推理框架（如 `transformers`、vLLM、llama.cpp）通常按固定流水线依次变换 Logits：**施加重复惩罚 → 温度缩放 → Top-k / Top-p / Min-p 截断过滤 → Softmax 归一化并按多项分布采样**。

| 解码策略 | 核心机制 | 主要优势 | 常见局限 | 典型适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| 贪心解码 | 每步取 $\arg\max$ | 极快、完全可复现 | 局部最优，长文本易复读 | 结构化抽取、代码补全、确定性评测 |
| 束搜索（Beam） | 保留 $B$ 条累计高分路径 | 搜索更接近全局高似然 | 显存与延迟按 $B$ 倍增，开放生成易呆板 | 机器翻译、ASR 转写、受限改写 |
| Temperature | Logits 除以 $T$ 改变尖锐度 | 连续平滑调节确定性与发散度 | 单独高温会放大长尾噪声词概率 | 几乎所有采样任务的前置缩放 |
| Top-k 采样 | 固定截取概率前 $k$ 项 | 阻断长尾垃圾词，开销极低 | 无法自适应不同上下文的分布熵 | 与 Top-p 联合使用作硬上限兜底 |
| Top-p 采样 | 截取累计概率达 $p$ 的最小集合 | 按分布尖锐度动态调整候选数 | 极高温度下尾部依然可能过宽 | 通用对话、写作、推理采样主力 |
| Min-p 采样 | 截取 $\ge p_{\min} \cdot p_{\max}$ 的候选 | 高温与高确定性场景下均更稳健 | 需与具体模型校准特性配合调参 | 高温创意生成、本地推理引擎调优 |

下面的 Python 3.14 代码在同一组 Logits 上实测温度缩放、Top-k 与 Top-p 的分布及熵值变化，并用一个两步状态转移展示束搜索如何找到比贪心更高的联合概率路径：

```python
import math


def softmax_temp(logits: list[float], temperature: float = 1.0) -> list[float]:
    scaled = [z / temperature for z in logits]
    peak = max(scaled)
    exps = [math.exp(z - peak) for z in scaled]
    total = sum(exps)
    return [e / total for e in exps]


def filter_top_k(probs: list[float], k: int) -> list[float]:
    ranked = sorted(range(len(probs)), key=lambda i: probs[i], reverse=True)
    keep = set(ranked[:k])
    kept = [p if i in keep else 0.0 for i, p in enumerate(probs)]
    total = sum(kept)
    return [p / total for p in kept]


def filter_top_p(probs: list[float], p_threshold: float) -> list[float]:
    ranked = sorted(range(len(probs)), key=lambda i: probs[i], reverse=True)
    keep: set[int] = set()
    cum = 0.0
    for idx in ranked:
        keep.add(idx)
        cum += probs[idx]
        if cum >= p_threshold:
            break
    kept = [p if i in keep else 0.0 for i, p in enumerate(probs)]
    total = sum(kept)
    return [p / total for p in kept]


def entropy_bits(probs: list[float]) -> float:
    return -sum(p * math.log2(p) for p in probs if p > 0.0)


logits = [3.2, 2.5, 1.9, 1.0, -0.4, -1.2]
for temp in [0.5, 1.0, 1.8]:
    p = softmax_temp(logits, temp)
    print(f"T={temp:.1f} | 分布={[round(x, 3) for x in p]} | 熵={entropy_bits(p):.3f} bits")

base_p = softmax_temp(logits, 1.0)
print("Top-k (k=3)  :", [round(x, 3) for x in filter_top_k(base_p, k=3)])
print("Top-p (p=0.75):", [round(x, 3) for x in filter_top_p(base_p, p_threshold=0.75)])
print("Top-p (p=0.95):", [round(x, 3) for x in filter_top_p(base_p, p_threshold=0.95)])

# 两步束搜索 vs 贪心解码（分数为对数概率）
step1_logp = {"A": math.log(0.55), "B": math.log(0.45)}
step2_logp = {
    "A": {"X": math.log(0.40), "Y": math.log(0.60)},
    "B": {"X": math.log(0.90), "Y": math.log(0.10)},
}

g1 = max(step1_logp, key=lambda t: step1_logp[t])
g2 = max(step2_logp[g1], key=lambda t: step2_logp[g1][t])
greedy_score = step1_logp[g1] + step2_logp[g1][g2]

beams = [
    ([t], lp)
    for t, lp in sorted(step1_logp.items(), key=lambda kv: kv[1], reverse=True)[:2]
]
candidates: list[tuple[list[str], float]] = []
for seq, score in beams:
    for nxt, lp in step2_logp[seq[-1]].items():
        candidates.append((seq + [nxt], score + lp))
best_beam_seq, best_beam_score = max(candidates, key=lambda item: item[1])

print(f"贪心解码    : {g1}->{g2} | 联合概率={math.exp(greedy_score):.3f}")
print(f"束搜索(B=2) : {'->'.join(best_beam_seq)} | 联合概率={math.exp(best_beam_score):.3f}")
```

输出：

```text
T=0.5 | 分布=[0.75, 0.185, 0.056, 0.009, 0.001, 0.0] | 熵=1.064 bits
T=1.0 | 分布=[0.521, 0.259, 0.142, 0.058, 0.014, 0.006] | 熵=1.766 bits
T=1.8 | 分布=[0.373, 0.253, 0.181, 0.11, 0.05, 0.032] | 熵=2.207 bits
Top-k (k=3)  : [0.565, 0.281, 0.154, 0.0, 0.0, 0.0]
Top-p (p=0.75): [0.668, 0.332, 0.0, 0.0, 0.0, 0.0]
Top-p (p=0.95): [0.532, 0.264, 0.145, 0.059, 0.0, 0.0]
贪心解码    : A->Y | 联合概率=0.330
束搜索(B=2) : B->X | 联合概率=0.405
```

无论怎么调低温度或收紧 `top_p`，解码策略只改变模型内部已有候选概率的集中程度，**不会凭空补充外部实时事实**。需要准确引用外部知识库或当日数据时，应转入 [检索增强生成（RAG）](retrieval.md) 或 [工具调用](agents.md)，而不是反复微调温度参数。

## 生态实践：Hugging Face 分词与生成接口

在实际工程中，很少需要手写底层 BPE 引擎，通常使用 Rust 加速的 Hugging Face `tokenizers`（经由 `transformers` 封装）或 OpenAI `tiktoken`。以下参考代码依赖 `transformers>=4.46` 与 `torch>=2.2`，展示加载指令模型分词器、检查子词切分、应用对话模板以及配置核采样的标准写法：

```python
# 依赖环境: pip install "transformers>=4.46" "torch>=2.2"
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

model_id = "Qwen/Qwen2.5-1.5B-Instruct"
tokenizer = AutoTokenizer.from_pretrained(model_id)
model = AutoModelForCausalLM.from_pretrained(
    model_id,
    torch_dtype=torch.bfloat16,
    device_map="auto",
)

# 1. 检查分词器对中英文及罕见词的切分与特殊词元配置
sample_text = "Tokenization 决定了上下文窗口的真实容量。"
token_ids = tokenizer.encode(sample_text, add_special_tokens=False)
tokens = tokenizer.convert_ids_to_tokens(token_ids)
print("词表大小:", tokenizer.vocab_size, "| EOS ID:", tokenizer.eos_token_id)
print("切分词元数:", len(token_ids), "| 片段:", tokens)

# 2. 使用模型配套的 Chat Template 拼装多轮对话边界标记
messages = [
    {"role": "system", "content": "你是一名简洁准确的技术文档编辑。"},
    {"role": "user", "content": "用一句话解释 Top-p 采样和 Top-k 采样的核心区别。"},
]
prompt = tokenizer.apply_chat_template(
    messages,
    tokenize=False,
    add_generation_prompt=True,
)
inputs = tokenizer(prompt, return_tensors="pt").to(model.device)

# 3. 推理阶段关闭梯度，配置温度与核采样参数
with torch.inference_mode():
    output_ids = model.generate(
        **inputs,
        max_new_tokens=128,
        do_sample=True,
        temperature=0.7,
        top_p=0.9,
        top_k=40,
        repetition_penalty=1.05,
        eos_token_id=tokenizer.eos_token_id,
        pad_token_id=tokenizer.eos_token_id,
    )

# 只解码新生成的回复部分（跳过输入提示长度）
generated_ids = output_ids[0, inputs["input_ids"].shape[1] :]
reply = tokenizer.decode(generated_ids, skip_special_tokens=True)
print(reply)
```

应用开发中调用远程 LLM API 时，服务端在底层执行完全相同的分词与采样逻辑；关于如何在业务客户端中控制采样参数、统计 Token 账单、处理流式分片与受限 JSON 输出，详见 [大模型客户端、流式输出与结构化结果](../../Python/05-applications/03-ai-and-llm-development/01-llm-native-client.md)。

## 习题

??? question "习题 1：词表规模与嵌入式参数占比推演"

    假设你正在设计一个轻量级解码器语言模型，隐藏维度 `d_model = 2048`，Transformer 主干参数量（不含词表层）约为 `1.0B`。请计算并比较在以下两种词表配置下的词表相关参数量及占总参数比例：

    1. 词表大小 `|V| = 32,768`，采用权重绑定（Weight Tying）。
    2. 词表大小 `|V| = 131,072`，输入嵌入与输出 LM Head 解绑（Untied）。

    并说明为何小型模型往往倾向权重绑定，而面向中文与代码的现代中大模型却普遍将词表扩充到 `128k` 以上。

    ??? note "参考解答"

        1. **`|V| = 32,768` 且权重绑定**：
           嵌入矩阵与输出头共享同一份参数：

            $$
            N_{\text{vocab,1}} = 32{,}768 \times 2{,}048 = 67{,}108{,}864 \approx 67.1\text{M}
            $$

           总参数约 `1.067B`，词表层占比约 `6.3%`。

        2. **`|V| = 131,072` 且不绑定**：
           输入嵌入与输出头各占一份矩阵：

            $$
            N_{\text{vocab,2}} = 2 \times 131{,}072 \times 2{,}048 = 536{,}870{,}912 \approx 536.9\text{M}
            $$

           总参数约 `1.537B`，词表层占比高达 `34.9%`，超过三分之一的参数都消耗在静态查表与输出投影上。

        **设计权衡**：
        - 小模型隐藏维度较窄、主干容量紧张，使用权重绑定能立刻省下近半词表参数，把预算留给深层注意力与前馈网络。
        - 当模型规模增长到 7B～70B 级时，主干参数按 $d_{\text{model}}^2$ 增长，而词表层只按 $d_{\text{model}}$ 线性增长，大词表的参数占比显著稀释；此时扩充至 `128k+` 可以大幅提升中文、小语种与代码的压缩率，同等上下文窗口能容纳更多内容，且自回归生成更少步数即可输出同样多的信息，推理吞吐收益远超额外词表显存成本。

??? question "习题 2：Top-k 与 Top-p 在不同置信度分布下的截断差异"

    模型在两个不同上下文位置输出的概率分布（均已降序排列）如下：

    - 位置 A（高置信度）：`[0.82, 0.10, 0.04, 0.02, 0.01, 0.01]`
    - 位置 B（高不确定性）：`[0.28, 0.24, 0.18, 0.14, 0.10, 0.06]`

    1. 分别计算 `Top-k (k=3)` 与 `Top-p (p=0.80)` 在位置 A 和位置 B 各自保留多少个候选词元？
    2. 结合结果说明为什么开放式对话通常优先调节 `top_p`（或 `min_p`）而非仅靠固定 `top_k`。
    3. 如果某事实问答任务中模型输出错误日期，将 `temperature` 从 `0.7` 降到 `0.0` 能否保证输出正确日期？为什么？

    ??? note "参考解答"

        1. **保留候选数对比**：
           - **位置 A**：`Top-k (k=3)` 固定保留 **3** 项（累计概率 `0.96`，把仅占 `0.04` 的弱候选也纳入采样池）；`Top-p (p=0.80)` 第一项 `0.82 >= 0.80`，只保留 **1** 项，直接锁定高置信答案。
           - **位置 B**：`Top-k (k=3)` 仍固定保留 **3** 项（累计概率仅 `0.70`，切掉了概率仍有 `0.14` 的合理第四候选）；`Top-p (p=0.80)` 累加 `0.28 + 0.24 + 0.18 + 0.14 = 0.84 >= 0.80`，保留 **4** 项。
        2. **原因**：`Top-p` 随上下文分布的熵动态伸缩候选池——确定性高时自动收敛防止胡说，开放性高时放宽选择保持多样性；而固定 `Top-k` 无法感知分布形状。
        3. **不能保证**：将 `temperature` 降到 `0.0` 只会让模型每次确定性地输出当前分布中概率最高的那一个词元。如果模型预训练权重本身记忆错误，或者问题涉及训练截止日期之后的实时事实，降温度只会让模型“更稳定地输出同一个错误答案”，无法替代外部检索或知识更新。

??? question "习题 3：动手实现 Temperature + Top-p 分布整形与熵分析"

    请用纯 Python 3.14 标准库编写函数 `top_p_distribution(logits, temperature, top_p)`，按“温度缩放 → Softmax → 按概率降序累计截断至 `top_p` → 重新归一化”的顺序返回：保留的候选数量、归一化后的概率分布以及截断后的香农熵（单位为 bits）。在 `sample_logits = [2.8, 2.2, 1.5, 0.7, 0.1, -0.6]` 上测试 `(0.5, 0.90)`、`(1.0, 0.90)`、`(1.5, 0.90)` 与 `(1.0, 0.75)` 四组参数并解释变化趋势。

    ??? note "参考解答"

        ```python
        import math


        def top_p_distribution(
            logits: list[float], temperature: float, top_p: float
        ) -> tuple[int, list[float], float]:
            scaled = [z / temperature for z in logits]
            peak = max(scaled)
            exps = [math.exp(z - peak) for z in scaled]
            total = sum(exps)
            probs = [e / total for e in exps]

            ranked = sorted(range(len(probs)), key=lambda i: probs[i], reverse=True)
            keep: set[int] = set()
            cum = 0.0
            for idx in ranked:
                keep.add(idx)
                cum += probs[idx]
                if cum >= top_p:
                    break

            kept = [p if i in keep else 0.0 for i, p in enumerate(probs)]
            norm = sum(kept)
            renorm = [p / norm for p in kept]
            ent = -sum(p * math.log2(p) for p in renorm if p > 0.0)
            return len(keep), renorm, ent


        sample_logits = [2.8, 2.2, 1.5, 0.7, 0.1, -0.6]
        for temp, p_val in [(0.5, 0.9), (1.0, 0.9), (1.5, 0.9), (1.0, 0.75)]:
            k_kept, dist, ent = top_p_distribution(sample_logits, temp, p_val)
            print(
                f"T={temp:.1f}, p={p_val:.2f} | 保留={k_kept} 项 | "
                f"分布={[round(x, 3) for x in dist]} | 熵={ent:.3f} bits"
            )
        ```

        输出：

        ```text
        T=0.5, p=0.90 | 保留=2 项 | 分布=[0.769, 0.231, 0.0, 0.0, 0.0, 0.0] | 熵=0.781 bits
        T=1.0, p=0.90 | 保留=4 项 | 分布=[0.514, 0.282, 0.14, 0.063, 0.0, 0.0] | 熵=1.657 bits
        T=1.5, p=0.90 | 保留=5 项 | 分布=[0.4, 0.268, 0.168, 0.099, 0.066, 0.0] | 熵=2.059 bits
        T=1.0, p=0.75 | 保留=2 项 | 分布=[0.646, 0.354, 0.0, 0.0, 0.0, 0.0] | 熵=0.938 bits
        ```

        在固定 `top_p = 0.90` 时，随着温度从 `0.5` 升到 `1.5`，概率质量被推向尾部，达到相同累计阈值所需的候选数从 2 项增加到 5 项，分布熵从 `0.781 bits` 增至 `2.059 bits`；反过来在固定 `T = 1.0` 时将 `top_p` 收紧至 `0.75`，即便同样只保留 2 项，由于未经过低温锐化，两项分布比 `(0.5, 0.90)` 更平缓（`0.646 / 0.354` vs `0.769 / 0.231`），熵也更高。因此生产环境通常只主调其中一个参数，避免叠加放大或互相抵消。

## 参考资料

- [ApXML：大型语言模型入门](https://apxml.com/zh/courses/intro-large-language-models)
- [ApXML：如何构建大语言模型](https://apxml.com/zh/courses/how-to-build-a-large-language-model)
- [Sennrich, Haddow & Birch (2016), *Neural Machine Translation of Rare Words with Subword Units*, ACL](https://aclanthology.org/P16-1162/)
- [Kudo & Richardson (2018), *SentencePiece: A simple and language independent subword tokenizer and detokenizer for Neural Text Processing*, EMNLP](https://arxiv.org/abs/1808.06226)
- [Holtzman et al. (2020), *The Curious Case of Neural Text Degeneration*, ICLR](https://arxiv.org/abs/1904.09751)
