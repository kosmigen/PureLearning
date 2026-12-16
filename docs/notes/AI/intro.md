---
title: AI 概述
description: 从数据与数学基础出发，系统梳理经典机器学习、深度学习与 PyTorch、大语言模型对齐，以及显存规划、量化与分布式部署。
icon: lucide/circle-play
---

# AI 概述

本栏目按“数学基础 → 经典机器学习 → 深度学习与框架 → 大语言模型与对齐 → 推理部署与系统设施”五层主线组织，聚焦算法机制、数学直觉与系统工程边界。参考了 [ApX Machine Learning（趋近智）](https://apxml.com/zh/courses) 的课程知识脉络以及经典论文与框架文档，全部内容经独立梳理与代码验证。

## 栏目定位与边界

- **AI 栏目（本目录）**：重点讲清楚“模型为什么这样设计、公式与梯度怎么算、训练与推理瓶颈在哪里”，不绑定单一上层应用框架。
- **Python 栏目**：偏工程编码、数据处理库（NumPy / pandas / Polars / DuckDB）与大模型 SDK 接入实践，详见 [Python 应用方向](../Python/05-applications/overview.md) 及 [大模型客户端](../Python/05-applications/03-ai-and-llm-development/01-llm-native-client.md)、[工具调用与智能体](../Python/05-applications/03-ai-and-llm-development/02-function-calling-and-agents.md)、[本地 RAG](../Python/05-applications/03-ai-and-llm-development/03-local-rag-vector-db.md)、[应用评测](../Python/05-applications/03-ai-and-llm-development/04-evaluating-llm-apps.md)。

## 人工智能、机器学习、深度学习与大模型的关系

这四个概念是逐层收窄的包含关系：

- **人工智能（AI）**：研究如何让计算机完成感知、推理、规划与决策任务，既包含手工编写规则与搜索算法，也包含从数据中学习的统计方法。
- **机器学习（ML）**：不靠人工硬编码规则，而是选定模型族与目标函数，从数据中自动拟合参数，并在未见过的测试数据上检验泛化能力。
- **深度学习（DL）**：机器学习的一个分支，使用多层可微神经网络逐层自动提取特征表示，依托反向传播与大规模并行算力训练。
- **大语言模型（LLM）**：以 Transformer 为主干、在万亿级词元语料上经自回归预训练，并通过指令微调（SFT）与偏好对齐（RLHF / DPO）适配人类交互的大规模生成式模型。

从学习信号与任务性质看，**“生成式 / 判别式”**描述模型建模的是数据生成分布还是决策边界，**“监督 / 无监督 / 自监督 / 强化学习”**描述训练信号的来源，两者可以交叉组合（例如大模型预训练属于自监督生成建模，指令微调属于监督生成建模，RLHF 属于强化学习对齐）。

## 知识结构与阅读路线

| 阶段 | 包含专题 | 重点掌握 |
| --- | --- | --- |
| **1. 数据与数学基础** | [从问题到样本](01-math-and-data/tasks.md) · [线性代数与张量](01-math-and-data/vectors.md) · [概率与信息论](01-math-and-data/statistics.md) · [微积分与优化器](01-math-and-data/gradients.md) · [数据清洗与特征工程](01-math-and-data/preprocessing.md) | 样本构造与防泄露、矩阵运算与 SVD、贝叶斯与交叉熵、梯度下降与 AdamW、预处理流程 |
| **2. 机器学习** | [线性回归与正则化](02-machine-learning/regression.md) · [逻辑回归与分类指标](02-machine-learning/classification.md) · [决策树与集成学习](02-machine-learning/trees.md) · [聚类与降维](02-machine-learning/clustering.md) · [泛化与模型选择](02-machine-learning/validation.md) · [时间序列预测](02-machine-learning/forecast.md) | 损失函数与 L1/L2 正则化、混淆矩阵与 AUC、GBDT/XGBoost/LightGBM、K-Means 与 PCA、偏差-方差与滚动时间切分 |
| **3. 深度学习与框架** | [神经网络与前向传播](03-deep-learning/networks.md) · [反向传播与训练优化](03-deep-learning/backprop.md) · [PyTorch 核心实战](03-deep-learning/pytorch.md) · [卷积、循环网络与序列](03-deep-learning/sequences.md) · [注意力与 Transformer](03-deep-learning/attention.md) · [强化学习基础](03-deep-learning/reinforcement-learning.md) | 链式法则与归一化/Dropout、PyTorch Autograd 与训练循环、CNN/LSTM、RoPE/GQA/MoE、MDP/DQN/PPO |
| **4. 大语言模型与对齐** | [分词、嵌入与文本生成](04-llm-and-alignment/tokens.md) · [预训练与缩放定律](04-llm-and-alignment/pretraining.md) · [提示工程、微调与 LoRA](04-llm-and-alignment/adaptation.md) · [偏好对齐与 AI 安全](04-llm-and-alignment/alignment-and-safety.md) · [RAG 与混合检索](04-llm-and-alignment/retrieval.md) · [智能体与记忆架构](04-llm-and-alignment/agents.md) · [大模型与系统评估](04-llm-and-alignment/evaluation.md) | BPE 与解码采样、Chinchilla 缩放定律与混合精度、SFT/LoRA/QLoRA、RLHF/DPO 与红队安全、BM25+向量+RRF、ReAct 规划与评测 |
| **5. AI 基础设施与推理部署** | [显存计算与硬件规划](05-ai-infrastructure/vram-and-hardware.md) · [模型量化与压缩](05-ai-infrastructure/quantization.md) · [本地部署与推理引擎](05-ai-infrastructure/inference-serving.md) · [分布式训练基础](05-ai-infrastructure/distributed-training.md) | Roofline 与 KV Cache 显存公式、GPTQ/AWQ/GGUF 量化、llama.cpp 与 vLLM PagedAttention、DDP/ZeRO/FSDP 与 3D 并行 |

## 阅读与运行说明

- **前置要求**：读懂 Python 基础语法（如[循环](../Python/00-getting-started/11-loops.md)、[列表](../Python/00-getting-started/12-lists.md)、[函数](../Python/00-getting-started/16-functions.md)与[类](../Python/00-language-basics/15-classes.md)）即可运行绝大部分算法演示代码。
- **代码约定**：每个专题的底层机制演示优先使用 **Python 3.14 标准库**编写并核对输出，确保零额外依赖即可复现核心计算过程；涉及 PyTorch、Hugging Face、vLLM 或 llama.cpp 的工程模板会在对应小节明确标出依赖版本。
- **习题用法**：每篇专题末尾均附有折叠隐藏的思考题与计算题，建议先自己推导形状、数值或设计取舍，再展开核对参考解答。

## 习题

??? question "习题 1：为三个具体需求选择合适的学习范式与模型层次"

    面对下面三个实际场景，分别判断应该优先从经典机器学习、深度学习还是大语言模型/RAG 切入，并说明理由：

    1. 根据客户过去 12 个月的消费频次、客单价、退款率等 30 列结构化表格字段，预测下月是否流失；
    2. 对公司内部 5,000 份持续更新的规章制度 PDF 提供自然语言问答，并要求给出条款出处；
    3. 根据过去 24 小时高速路网 300 个检测站的车流量与天气记录，预测未来 1 小时每 5 分钟的断面流量。

    ??? note "参考解答"

        1. **客户流失预测（结构化表格）**：优先使用经典机器学习中的梯度提升树（XGBoost / LightGBM / CatBoost，见 [决策树与集成学习](02-machine-learning/trees.md)）。表格数据维度低、含缺失值与异构特征，树模型训练快、易解释且通常优于从零训练的神经网络。
        2. **企业制度文档问答（知识更新频繁、需溯源）**：采用 **大语言模型 + RAG 混合检索**（见 [RAG 与混合检索](04-llm-and-alignment/retrieval.md)）。规章制度常有修订，用检索外挂知识库并附带片段引用，比反复微调成本更低、幻觉更可控。
        3. **多站点时空交通流量预测（高维时空序列）**：可先建立简单统计或树模型基线（见 [时间序列分析与预测](02-machine-learning/forecast.md)），再引入结合时间建模与空间图/注意力的深度序列模型（见 [卷积、循环网络与序列](03-deep-learning/sequences.md) 与 [注意力与 Transformer](03-deep-learning/attention.md)），并严格按时间先后滚动切分验证集防止未来信息泄露。

??? question "习题 2：判断训练与推理阶段的核心瓶颈差异"

    为什么一块 24 GiB 显存的消费级 GPU 可以流畅运行 4-bit 量化后的 32B 参数大模型做单用户推理，却连 7B 参数模型的标准混合精度全参数微调都无法放下？

    ??? note "参考解答"

        两者的显存构成完全不同：

        - **推理阶段**只需保存模型权重与当前上下文的 KV Cache。32B 模型经 INT4 量化后每参数约占 `0.53` 字节，权重仅约 `16 GiB`，剩余显存足以容纳单路并发的 KV Cache 与 CUDA 工作区（详见 [显存计算与硬件规划](05-ai-infrastructure/vram-and-hardware.md) 与 [模型量化与压缩](05-ai-infrastructure/quantization.md)）。
        - **标准混合精度 + AdamW 全参数训练阶段**需要同时驻留 BF16 权重（`2N`）、梯度（`2N`）、FP32 优化器主权重（`4N`）以及 AdamW 一阶和二阶动量（`4N + 4N`），静态显存即高达 `16N` 字节，外加前向激活值。7B 模型仅静态显存就需要约 `104 GiB`，远超 24 GiB 单卡容量；若要在单卡微调，通常需要结合 [LoRA / QLoRA](04-llm-and-alignment/adaptation.md) 与激活检查点。

## 参考资料

- [ApX Machine Learning（趋近智）中文课程目录](https://apxml.com/zh/courses)
- [ApX Machine Learning 结构化技术路线](https://apxml.com/zh/courses/roadmap)
- [PyTorch 官方文档](https://docs.pytorch.org/docs/stable/index.html)
- [scikit-learn User Guide](https://scikit-learn.org/stable/user_guide.html)
