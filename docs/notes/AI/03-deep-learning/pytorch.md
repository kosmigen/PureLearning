# PyTorch 核心与模型训练实战

本文系统梳理 PyTorch 2.x 的核心抽象与训练工程实践：从 Tensor 内存布局、步幅与广播规则、Autograd 动态计算图与 `backward()` / `no_grad()` 生命周期，到 `nn.Module` 模块封装、`Dataset` / `DataLoader` 吞吐管线、含梯度累积与 AMP 混合精度的标准训练验证循环，以及检查点保存加载和常见形状/设备/梯度故障排查。文内纯 Python 3.14 标准库示例均可直接运行复现，PyTorch 代码片段基于 `PyTorch>=2.2`（`torch.amp.GradScaler` 统一接口需 `PyTorch>=2.3`）。

## Tensor 内存模型、视图变换与广播

PyTorch 的 `Tensor` 在底层分为两部分：一段存放连续数值的一维原始存储（**Storage**），以及描述如何解读这段内存的元数据——**形状（`shape`）**、**步幅（`stride`）**、**起始偏移（`storage_offset`）**、**数据类型（`dtype`）**与**设备（`device`）**。

对于 $k$ 维张量，索引 $(i_0, i_1, \dots, i_{k-1})$ 对应的底层一维偏移为：

$$
\text{offset}(i_0, \dots, i_{k-1}) = \text{storage\_offset} + \sum_{d=0}^{k-1} i_d \cdot \text{stride}_d
$$

行优先（C-order）连续张量满足从末尾维向左累乘的步幅关系，即 $\text{stride}_{k-1} = 1$、$\text{stride}_d = \text{stride}_{d+1} \cdot \text{shape}_{d+1}$。

### 视图（View）与拷贝的边界

许多张量变换只改写元数据而不搬运底层数据，速度快且零额外显存，但可能破坏内存连续性或带来共享修改风险：

| 操作 | 是否拷贝底层存储 | 内存连续性要求 | 是否保留梯度链路 | 常见注意点 |
| :--- | :--- | :--- | :--- | :--- |
| `x.view(shape)` | 否（纯视图） | 必须满足连续性兼容，否则抛 `RuntimeError` | 是 | 在 `transpose` / `permute` 之后直接调用常报错 |
| `x.reshape(shape)` | 能视图则视图，否则拷贝 | 无强制要求 | 是 | 无法静态确定返回的是视图还是新副本 |
| `x.transpose(d0, d1)` / `x.permute(...)` | 否（仅交换 `shape` 与 `stride`） | 无 | 是 | 结果通常变为 `is_contiguous() == False` |
| `x.contiguous()` | 连续时零拷贝；不连续时拷贝重排 | 输出保证连续 | 是 | 在不连续张量后接 `view()` 前显式调用 |
| `x.expand(...)` | 否（将扩展维 `stride` 置 `0`） | 仅能扩展长度为 `1` 的维度 | 是 | 不可对 `expand` 后的结果执行原地写入 |
| `x.clone()` | 是（分配新存储） | 保留原布局或连续 | 是 | 复制数据但仍在计算图中回传梯度 |
| `x.detach()` | 否（共享存储） | 与原张量一致 | 否（切断计算图） | 原地改写 `detach` 张量会破坏原图版本 |

需要脱离计算图且安全修改数据时，组合使用 `x.detach().clone()`；在 CPU 上通过 `torch.from_numpy(arr)` 或 `t.numpy()` 与 NumPy 互转同样共享底层内存（要求 CPU 连续且无梯度追踪），修改任一方都会直接反映到另一方。

### 广播规则与设备管理

两个张量做逐元素二元运算时，PyTorch 按**广播（Broadcasting）**规则对齐形状：

1. 将两个形状从**最右侧（尾部维度）向左对齐**，维度不足的一方在左侧补 `1`；
2. 逐维比较：两维相等，或其中一方为 `1`，则该维兼容，输出维度取两者较大值（长度为 `1` 的维度通过把步幅设为 `0` 虚拟重复，不复制内存）；
3. 若存在任一维度既不相等又都不为 `1`，抛出形状不兼容错误。

广播在带来写法简洁的同时，也会制造隐蔽的逻辑错误：例如回归预测张量形状为 `(32, 1)`，标签张量形状为 `(32,)`，两者相减时不会报错，而是静默广播为 `(32, 32)` 的两两差值矩阵，导致损失完全失真。

多硬件环境下推荐在入口统一解析设备，并在数据迁移时搭配异步传输（需安装 `torch>=2.2`）：

```python
import torch


def select_device() -> torch.device:
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


device = select_device()
# 创建张量时直接指定 device 与 dtype，避免先在 CPU 分配再搬运
weights = torch.randn((64, 32), dtype=torch.float32, device=device)
# 若来自锁页内存 DataLoader，CUDA 上启用 non_blocking=True 可与计算重叠
batch_x = torch.empty((16, 32), pin_memory=(device.type == "cuda"))
batch_x_dev = batch_x.to(device, non_blocking=(device.type == "cuda"))
```

### 纯标准库实测：步幅变换、非连续性与广播推导

用 Python 3.14 直接模拟 PyTorch 的 `stride`、`transpose` 索引映射与广播形状推导，验证转置零拷贝与 `(32, 1) + (32,)` 静默广播现象：

```python
def contiguous_strides(shape: tuple[int, ...]) -> tuple[int, ...]:
    strides = [1] * len(shape)
    for i in range(len(shape) - 2, -1, -1):
        strides[i] = strides[i + 1] * shape[i + 1]
    return tuple(strides)


def is_contiguous(shape: tuple[int, ...], strides: tuple[int, ...]) -> bool:
    expected = 1
    for dim, st in zip(reversed(shape), reversed(strides)):
        if dim > 1 and st != expected:
            return False
        expected *= dim
    return True


def broadcast_shapes(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
    nd = max(len(a), len(b))
    pa = (1,) * (nd - len(a)) + a
    pb = (1,) * (nd - len(b)) + b
    out = []
    for da, db in zip(pa, pb):
        if da == db:
            out.append(da)
        elif da == 1 or db == 1:
            out.append(max(da, db))
        else:
            raise ValueError(f"无法广播: {a} 与 {b}")
    return tuple(out)


shape = (2, 3, 4)
strides = contiguous_strides(shape)
t_shape = (shape[0], shape[2], shape[1])
t_strides = (strides[0], strides[2], strides[1])
print(f"原始: shape={shape}, strides={strides}, contiguous={is_contiguous(shape, strides)}")
print(f"转置: shape={t_shape}, strides={t_strides}, contiguous={is_contiguous(t_shape, t_strides)}")

orig_idx = (1, 1, 2)
trans_idx = (1, 2, 1)
orig_off = sum(i * s for i, s in zip(orig_idx, strides))
trans_off = sum(i * s for i, s in zip(trans_idx, t_strides))
print(f"原索引 {orig_idx} 偏移={orig_off}, 转置后索引 {trans_idx} 偏移={trans_off}")

for sa, sb in [((4, 1, 8), (3, 8)), ((32, 1), (32,)), ((4, 3), (4, 2))]:
    try:
        print(f"广播 {sa} + {sb} -> {broadcast_shapes(sa, sb)}")
    except ValueError as exc:
        print(f"广播 {sa} + {sb} -> 失败({exc})")
```

输出：

```text
原始: shape=(2, 3, 4), strides=(12, 4, 1), contiguous=True
转置: shape=(2, 4, 3), strides=(12, 1, 4), contiguous=False
原索引 (1, 1, 2) 偏移=18, 转置后索引 (1, 2, 1) 偏移=18
广播 (4, 1, 8) + (3, 8) -> (4, 3, 8)
广播 (32, 1) + (32,) -> (32, 32)
广播 (4, 3) + (4, 2) -> 失败(无法广播: (4, 3) 与 (4, 2))
```

## Autograd 动态计算图与梯度生命周期

PyTorch 采用 **Define-by-Run（动态计算图）**机制：每次执行前向运算时，只要参与运算的任一输入张量设置了 `requires_grad=True`，Autograd 引擎就会在输出张量上挂载一个 `grad_fn` 指向反向算子节点，并实时连成一张有向无环图（DAG）。因此可以直接在 `forward()` 中自由使用 Python 的 `if`/`for` 控制流，不同批次甚至可以走不同的计算分支（反向传播的链式法则手算原理见 [反向传播、正则化与训练优化](backprop.md)）。

```mermaid
flowchart LR
    X["输入 x (leaf)"] --> MUL["MulBackward0"]
    W["权重 w (leaf, requires_grad=True)"] --> MUL
    MUL --> ADD["AddBackward0"]
    B["偏置 b (leaf, requires_grad=True)"] --> ADD
    ADD --> Y["中间张量 y (非叶子, 不保留 .grad)"]
    Y --> POW["PowBackward0"]
    POW --> LOSS["标量 loss"]
    LOSS -.->|"loss.backward() 反向遍历并释放中间缓冲"| POW
    POW -.->|"回传 dL/dy"| ADD
    ADD -.->|"写入 b.grad"| B
    ADD -.->|"回传 dL/d(wx)"| MUL
    MUL -.->|"写入 w.grad"| W
```

### 标量 `backward()`、非标量 VJP 与图释放

从数学上看，Autograd 反向传播执行的是**向量-雅可比积（Vector-Jacobian Product, VJP）**。给定映射 $\mathbf{y} = f(\mathbf{x})$ 和外部权重向量 $\mathbf{v} = \frac{\partial L}{\partial \mathbf{y}}$，反向引擎计算 $\mathbf{v}^\top J_f(\mathbf{x})$：

- **标量输出**：在标量 `loss` 上调用 `loss.backward()` 时，PyTorch 隐式传入 `gradient=torch.tensor(1.0)`，直接算出 $\frac{\partial L}{\partial \theta}$。
- **非标量输出**：若 `y` 包含多个元素，直接调用 `y.backward()` 会抛出 `RuntimeError: grad can be implicitly created only for scalar outputs`，必须显式提供与 `y` 同形状的 `gradient` 张量作为 VJP 的左乘向量 $\mathbf{v}$。
- **叶子节点与图释放**：默认只有**用户直接创建且 `requires_grad=True` 的叶子张量**（如模型参数）会把梯度保存在 `.grad` 中；中间非叶子张量的梯度在回传后即被丢弃（调试时可对其调用 `y.retain_grad()`）。同时，调用一次 `backward()` 后引擎默认释放所有前向缓存的中间张量以回收显存；只有需要对同一子图多次反向时才传 `retain_graph=True`，计算二阶导数（如梯度惩罚）时传 `create_graph=True`。
- **梯度默认累积**：连续两次 `backward()` 会把新梯度**累加**到已有的 `.grad` 上而非覆盖。这既是实现微批梯度累积的基础，也是忘记 `optimizer.zero_grad(set_to_none=True)` 导致梯度失控的常见根因。
- **原地操作版本检查**：Autograd 为每个张量维护 `_version` 计数器。如果某个前向中间激活被后续反向算子保存引用，中途又遭到原地修改（如 `x.add_(1)`、`F.relu_(x)`），反向阶段会立即报版本号冲突错误。

### `no_grad()`、`inference_mode()` 与 `detach()` 对比

| 机制 | 是否构建计算图 | 是否禁掉视图与版本追踪 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `torch.no_grad()` | 否 | 仍保留版本追踪（输出张量后续可被带梯度的普通操作消费） | 验证循环、手动初始化权重、EMA 参数更新 |
| `torch.inference_mode()` | 否 | 彻底关闭视图追踪与版本计数器，开销最低 | 纯推理部署与评估；其产出的张量不可直接参与后续 Autograd 计算 |
| `tensor.detach()` | 返回与原存储共享的新张量，自身 `requires_grad=False` | 仅作用于单个张量 | 截断特定支路梯度（如 GAN 判别器训练、截断 BPTT、目标网络停止梯度） |

以下现代 `PyTorch>=2.2` 示例覆盖标量/非标量反向、梯度清零，以及通过继承 `torch.autograd.Function` 自定义前后向算子的标准写法（需安装 `torch>=2.2`）：

```python
import torch


# 1. 标量与非标量 backward() 行为
x = torch.tensor([2.0, 4.0], requires_grad=True)
w = torch.tensor(3.0, requires_grad=True)
b = torch.tensor(1.0, requires_grad=True)

y = w * x + b                  # 形状 (2,)，非标量
loss = (y ** 2).sum()          # 标量损失
loss.backward()                # 写入 x.grad, w.grad, b.grad

# 非标量张量必须显式传入与输出同形状的 VJP 权重向量
w.grad = None
b.grad = None
x.grad = None
y2 = w * x + b
y2.backward(gradient=torch.ones_like(y2))


# 2. 自定义 Autograd 算子：带直通估计器（STE）的符号函数
class StraightThroughSign(torch.autograd.Function):
    @staticmethod
    def forward(ctx: torch.autograd.function.FunctionCtx, inp: torch.Tensor) -> torch.Tensor:
        ctx.save_for_backward(inp)
        return inp.sign()

    @staticmethod
    def backward(ctx: torch.autograd.function.FunctionCtx, grad_out: torch.Tensor) -> torch.Tensor:
        (inp,) = ctx.saved_tensors
        # 仅在 [-1, 1] 区间直通梯度，超出范围截断为 0
        mask = inp.abs() <= 1.0
        return grad_out * mask.to(grad_out.dtype)
```

## 用 `nn.Module` 组织网络结构

`torch.nn.Module` 是所有网络层与模型的基类，核心职责是递归追踪模块树上的全部可学习状态与非学习缓冲状态：

- **可学习参数（`nn.Parameter`）**：凡赋值为 `nn.Parameter` 或子 `nn.Module` 的属性，都会被自动注册进 `model.parameters()` 与 `model.state_dict()`。
- **非学习缓冲（`register_buffer`）**：用于保存不求梯度、但必须随 `model.to(device)` 迁移并写入检查点的张量（如 BatchNorm 的 `running_mean`、Transformer 的因果掩码或 RoPE 频率表）。将 `persistent=False` 传入 `register_buffer` 可让运行时可重建的缓存不写入检查点文件。
- **容器选择**：
  - `nn.Sequential`：线性串联、单输入单输出的子块，直接按注册顺序执行；
  - `nn.ModuleList`：按索引管理多层动态循环结构，**不可用普通 Python `list` 代替**（普通列表里的子模块不会被 `parameters()` 和 `.to(device)` 识别）；
  - `nn.ModuleDict`：按键名动态路由多个子分支。

### 常用内置层输入输出形状与接口约定

| 模块 | 典型输入形状 | 典型输出形状 | 关键约定 |
| :--- | :--- | :--- | :--- |
| `nn.Linear(in_f, out_f)` | `(*, in_f)` | `(*, out_f)` | 仅作用于最后一维，权重形状 `(out_f, in_f)` |
| `nn.Conv2d(c_in, c_out, k)` | `(N, c_in, H, W)` | `(N, c_out, H_out, W_out)` | 默认通道在前（NCHW） |
| `nn.Embedding(vocab, d)` | `(*,)`（`torch.long` 索引） | `(*, d)` | 查表而非矩阵乘，梯度按出现索引稀疏累加 |
| `nn.LayerNorm(d)` | `(*, d)` | `(*, d)` | 沿最后指定维度归一化，独立于批大小 |
| `nn.CrossEntropyLoss()` | logits `(N, C)` + 目标 `(N,)` (`long`) | 标量（`reduction="mean"`） | 内部融合 `log_softmax` + `NLLLoss`，输入必须为**原始 logits** |
| `nn.BCEWithLogitsLoss()` | logits `(*)` + 目标 `(*)` (`float`) | 标量 | 融合 Sigmoid 与二元交叉熵，数值稳定性显著优于手写 `Sigmoid + BCELoss` |

下面示范一个规范的自定义 `nn.Module`，演示 `ModuleList`、非学习缓冲注册以及参数量核对（需安装 `torch>=2.2`）：

```python
import torch
import torch.nn as nn


class ResidualMLP(nn.Module):
    def __init__(self, d_in: int, d_hidden: int, n_layers: int, n_classes: int) -> None:
        super().__init__()
        self.input_proj = nn.Linear(d_in, d_hidden)
        self.blocks = nn.ModuleList([
            nn.Sequential(
                nn.LayerNorm(d_hidden), nn.Linear(d_hidden, d_hidden),
                nn.GELU(), nn.Dropout(0.1), nn.Linear(d_hidden, d_hidden),
            )
            for _ in range(n_layers)
        ])
        self.head = nn.Linear(d_hidden, n_classes)
        # 注册为 buffer：随模型迁移设备且保存于 state_dict，但不参与梯度更新
        self.register_buffer("feature_mean", torch.zeros(d_in))
        self.register_buffer("feature_std", torch.ones(d_in))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.input_proj((x - self.feature_mean) / self.feature_std.clamp_min(1e-6))
        for block in self.blocks:
            h = h + block(h)
        return self.head(h)


def count_trainable_params(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters() if p.requires_grad)
```

## `Dataset` 与 `DataLoader` 数据管线

训练吞吐瓶颈常不在 GPU 算子本身，而在 CPU 端样本读取、解码与批组装速度跟不上加速器消耗。PyTorch 将“单样本访问”与“并发批加载”解耦为两个接口：

- **Map-style `Dataset`**：实现 `__len__` 和 `__getitem__(idx)`，支持随机打乱与任意索引访问，适合内存数组、本地图像目录或支持随机寻址的 Parquet/Arrow 数据集。
- **`IterableDataset`**：实现 `__iter__`，适合流式读取网络对象存储或超大规模分片语料（多 worker 场景下需在 `__iter__` 内读取 `torch.utils.data.get_worker_info()` 按分片切分，避免每个进程重复读取同一份数据）。

`DataLoader` 工程调优核心参数：

- `num_workers`：启动子进程并行预取与做数据增强；调试异常栈时先设为 `0` 在主进程排查，正式 GPU 训练一般从 `4`～`8` 起测（受 CPU 核心数与共享内存 `/dev/shm` 上限约束）。
- `pin_memory=True`：在主机端分配锁页内存（Page-locked Memory），配合 `batch.to(device, non_blocking=True)` 开启主机到 GPU 的异步 DMA 传输。
- `persistent_workers=True`：当 `num_workers > 0` 时跨 epoch 复用子进程，避免每轮重新 fork/spawn 的启动延迟。
- `drop_last=True`（训练集）：丢弃末尾不足一整批的残余样本，防止末尾恰好仅剩 `1` 条样本导致 `BatchNorm` 报错，也保证多卡分布式下每卡步数一致；**验证集与测试集必须保持 `drop_last=False`**。
- `collate_fn`：把长度为 `batch_size` 的单样本列表拼装成批张量，常用于变长序列动态填充（Dynamic Padding，仅补齐到当前批次最长长度而非全集最大长度，能显著减少无效计算）。

下面给出变长序列 `Dataset` 与动态填充 `collate_fn` 的标准实现（需安装 `torch>=2.2`）：

```python
import torch
from torch.nn.utils.rnn import pad_sequence
from torch.utils.data import DataLoader, Dataset


class SequenceDataset(Dataset):
    def __init__(self, token_seqs: list[list[int]], labels: list[int]) -> None:
        self.token_seqs, self.labels = token_seqs, labels

    def __len__(self) -> int:
        return len(self.labels)

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, int]:
        return torch.tensor(self.token_seqs[idx], dtype=torch.long), self.labels[idx]


def pad_collate(batch: list[tuple[torch.Tensor, int]], pad_id: int = 0):
    seqs, labels = zip(*batch)
    lengths = torch.tensor([len(s) for s in seqs], dtype=torch.long)
    padded = pad_sequence(seqs, batch_first=True, padding_value=pad_id)
    return padded, lengths, torch.tensor(labels, dtype=torch.long)


def make_loader(dataset: Dataset, batch_size: int, is_train: bool, use_cuda: bool) -> DataLoader:
    return DataLoader(
        dataset, batch_size=batch_size, shuffle=is_train, drop_last=is_train,
        num_workers=4 if use_cuda else 0, pin_memory=use_cuda,
        persistent_workers=use_cuda, collate_fn=pad_collate,
    )
```

## 标准训练验证循环、梯度累积与 AMP 混合精度

一个工程可靠的训练循环不仅包含“清梯度 → 前向 → 算损 → 反向 → 更新”五步，还需要正确处理**样本加权评估**、**显存受限时的梯度累积**以及**自动混合精度（AMP）**。

### 样本加权均损与梯度累积的等价性

两个容易被忽略的算术细节会直接扭曲训练结果：

1. **验证集均损必须按样本数加权**：默认 `CrossEntropyLoss` 返回当前批次的样本平均损失。当数据集样本数不能被 `batch_size` 整除、最后一批样本偏少时，直接把每批标量损失再取算术平均，会高估最后残余小批次的权重。正确做法是累计 `loss.item() * x.size(0)`，整轮结束后除以总样本数。
2. **梯度累积（Gradient Accumulation）的损失缩放**：当单卡显存只放得下微批大小 $B_{\text{micro}}$、目标有效批大小为 $B_{\text{eff}} = K \cdot B_{\text{micro}}$ 时，需连续运行 $K$ 个微批且不调用 `zero_grad()`。由于每批损失已做均值归约，若直接累加 $K$ 次未缩放梯度，等效梯度会放大 $K$ 倍，因此每个微批必须先计算 `loss = raw_loss / accum_steps` 再反向（同时留意批归一化仍按微批 $B_{\text{micro}}$ 统计，不能被梯度累积放大统计样本数）。

先用 Python 3.14 标准库定量验证这两条等价性关系：

```python
# 1. 10 个样本按批大小 4 切分为 [4, 4, 2]：比较直接批均平均与样本加权平均
sample_losses = [0.4, 0.6, 0.5, 0.5, 0.8, 0.4, 0.6, 0.6, 2.5, 2.1]
batches = [sample_losses[0:4], sample_losses[4:8], sample_losses[8:10]]
batch_means = [sum(b) / len(b) for b in batches]

true_mean = sum(sample_losses) / len(sample_losses)
naive_mean = sum(batch_means) / len(batch_means)
weighted_mean = sum(m * len(b) for m, b in zip(batch_means, batches)) / sum(len(b) for b in batches)
print(f"各批均损: {[round(m, 3) for m in batch_means]} (批大小 {[len(b) for b in batches]})")
print(f"真实全集均损={true_mean:.4f} | 错用批均值平均={naive_mean:.4f} | 样本加权均损={weighted_mean:.4f}")

# 2. 全批 4 样本 vs 2 步微批累积（每微批 2 样本）的 MSE 梯度对比
xs = [1.0, 2.0, 3.0, 4.0]
ys = [3.0, 5.0, 7.0, 9.0]
w = 0.5
full_grad = sum(2.0 * (w * x - y) * x for x, y in zip(xs, ys)) / len(xs)

accum_steps = 2
micro_batches = [(xs[0:2], ys[0:2]), (xs[2:4], ys[2:4])]
accum_grad = 0.0
for mx, my in micro_batches:
    mb_grad = sum(2.0 * (w * x - y) * x for x, y in zip(mx, my)) / len(mx)
    accum_grad += mb_grad / accum_steps
print(f"全批梯度={full_grad:.4f} | 2 步微批累积梯度={accum_grad:.4f}")
```

输出：

```text
各批均损: [0.5, 0.6, 2.3] (批大小 [4, 4, 2])
真实全集均损=0.9000 | 错用批均值平均=1.1333 | 样本加权均损=0.9000
全批梯度=-27.5000 | 2 步微批累积梯度=-27.5000
```

### AMP 混合精度：FP16 与 BF16 的数值取舍

现代 GPU（NVIDIA Volta / Ampere / Hopper 等架构）的低精度 Tensor Core 矩阵乘吞吐通常达到 FP32 的 2～8 倍，同时激活显存减半。**自动混合精度（Automatic Mixed Precision, AMP）**自动把矩阵乘、卷积等算子降为 16 位执行，而将归约、归一化、Softmax 与交叉熵损失保持在 FP32 中运行，主权重（Master Weights）与优化器状态同样保留 FP32 以免小幅更新被舍入吞噬。

| 格式 | 位分配（符号 / 指数 / 尾数） | 近似最大正规数 | 最小正正规数 | 是否需要 `GradScaler` | 典型硬件支持 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FP32** | `1 / 8 / 23` | `3.4e+38` | `1.2e-38` | 否 | 全部 CPU / GPU |
| **FP16** | `1 / 5 / 10` | `6.55e+4` | `6.1e-5` | **需要**（动态范围窄，梯度易下溢归零） | Volta (V100) / Turing 及更新 GPU |
| **BF16** | `1 / 8 / 7` | `3.4e+38` | `1.2e-38` | **通常不需要**（与 FP32 同指数范围） | Ampere (RTX 30 / A100) 及更新 GPU、现代 CPU |

使用 FP16 时，微小的反向梯度很容易跌破 $6.1 \times 10^{-5}$ 而下溢为 `0`。`GradScaler` 的应对流程分为四步：前向后把损失乘以动态放大因子 $S$ → 反向传播得到放大的梯度 → **更新前先 `scaler.unscale_(optimizer)` 还原梯度，再做梯度裁剪** → `scaler.step(optimizer)` 检查是否有 `Inf`/`NaN`（有则跳过本次更新并缩小 $S$，无则正常步进）→ `scaler.update()` 周期性尝试调大 $S$。硬件支持 BF16 时，优先选 `torch.bfloat16`，可省去损失缩放带来的步进跳过问题。

### 完整现代 `PyTorch>=2.3` 训练与验证循环参考

下面示例将 AMP、梯度累积（含 epoch 尾部未凑满 `accum_steps` 的残余微批处理）、`unscale_` 后的全局范数梯度裁剪以及样本加权验证整合在一起（需安装 `torch>=2.3`）：

```python
import torch
import torch.nn as nn
from torch.utils.data import DataLoader


def train_one_epoch(
    model: nn.Module, loader: DataLoader, optimizer: torch.optim.Optimizer,
    criterion: nn.Module, device: torch.device,
    amp_dtype: torch.dtype | None = torch.bfloat16,
    accum_steps: int = 1, max_norm: float = 1.0,
) -> float:
    model.train()
    use_amp = device.type == "cuda" and amp_dtype is not None
    scaler = torch.amp.GradScaler("cuda", enabled=(use_amp and amp_dtype == torch.float16))
    optimizer.zero_grad(set_to_none=True)
    total_loss, total_samples, num_batches = 0.0, 0, len(loader)

    for step, (x, y) in enumerate(loader, start=1):
        x = x.to(device, non_blocking=(device.type == "cuda"))
        y = y.to(device, non_blocking=(device.type == "cuda"))
        with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            raw_loss = criterion(model(x), y)
        scaler.scale(raw_loss / accum_steps).backward()

        # 到达累积步数或本轮最后一批时执行参数更新
        if step % accum_steps == 0 or step == num_batches:
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=max_norm)
            scaler.step(optimizer)
            scaler.update()
            optimizer.zero_grad(set_to_none=True)

        bs = x.size(0)
        total_loss += raw_loss.item() * bs
        total_samples += bs
    return total_loss / max(total_samples, 1)


@torch.inference_mode()
def evaluate(model: nn.Module, loader: DataLoader, criterion: nn.Module, device: torch.device) -> tuple[float, float]:
    model.eval()
    total_loss, correct, total_samples = 0.0, 0, 0
    for x, y in loader:
        x = x.to(device, non_blocking=(device.type == "cuda"))
        y = y.to(device, non_blocking=(device.type == "cuda"))
        logits = model(x)
        bs = x.size(0)
        total_loss += criterion(logits, y).item() * bs
        correct += (logits.argmax(dim=-1) == y).sum().item()
        total_samples += bs
    return total_loss / max(total_samples, 1), correct / max(total_samples, 1)
```

> 若 epoch 最后一段残余批次数 `rem` 严格小于 `accum_steps`，更精确的做法是对最后一段按 `rem` 而非 `accum_steps` 缩放损失，或训练集直接启用 `drop_last=True` 且让总批数对齐 `accum_steps`。

## 检查点保存加载与高频故障排查

### `state_dict` 检查点与安全加载

持久化模型时**只保存 `state_dict()` 字典，不要直接 `torch.save(model, path)`**。整对象序列化依赖 Python `pickle` 记录类的精确模块路径，只要重命名文件或重构目录就会反序列化失败，而且加载不可信 pickle 文件存在任意代码执行风险。

按用途区分两类检查点（需安装 `torch>=2.4`）：

```python
import torch
import torch.nn as nn


# 1. 仅保存/加载推理权重（显式开启 weights_only=True）
def save_weights(model: nn.Module, path: str) -> None:
    torch.save(model.state_dict(), path)

def load_weights(model: nn.Module, path: str, device: torch.device) -> None:
    model.load_state_dict(torch.load(path, map_location=device, weights_only=True))
    model.to(device).eval()

# 2. 断点续训检查点：同时保存优化器、调度器与训练进度
def save_checkpoint(path: str, model: nn.Module, optimizer, scheduler, epoch: int, best_val: float) -> None:
    torch.save(
        {
            "epoch": epoch, "best_val_loss": best_val,
            "model": model.state_dict(),
            "optimizer": optimizer.state_dict(),
            "scheduler": scheduler.state_dict(),
        },
        path,
    )
```

如果模型经过 `torch.compile()` 或 `DistributedDataParallel` 包装，保存前应取底层未包装模块（如 `model._orig_mod.state_dict()` 或 `model.module.state_dict()`），避免权重键名被附加 `_orig_mod.` 或 `module.` 前缀导致跨环境加载错位。

### 常见形状、设备与梯度故障排查表

| 报错或异常现象 | 典型根因 | 定位手段与修复方式 |
| :--- | :--- | :--- |
| `mat1 and mat2 shapes cannot be multiplied` | 线性层 `in_features` 与前层输出/展平后维度不匹配 | 在 `forward()` 首尾打印 `x.shape`；卷积接全连接时使用 `torch.flatten(x, 1)` 或 `nn.AdaptiveAvgPool2d(1)` |
| 回归损失居高不下但程序不报错 | `(B, 1)` 与 `(B,)` 触发静默广播成 `(B, B)` | 统一形状：`pred.squeeze(-1)` 对齐 `(B,)`，或 `target.unsqueeze(-1)` 对齐 `(B, 1)` |
| `Expected all tensors to be on the same device` | 数据/标签未 `.to(device)`；用普通 Python `list` 存子层导致未迁移；`forward` 内新建常量张量未指定 `device=x.device` | 改用 `nn.ModuleList` 与 `register_buffer`；新建临时张量统一传 `device=x.device, dtype=x.dtype` |
| 训练越跑显存越大直至 OOM | 累加日志时写成了 `total_loss += loss` 而非 `loss.item()`，导致每一批的整张计算图都被列表长期引用无法回收 | 记录标量日志一律取 `loss.item()` 或 `loss.detach()` |
| `one of the variables needed for gradient computation has been modified by an inplace operation` | 原地操作（`+=`、`relu_()`、切片原地赋值）覆盖了反向所需前向激活 | 改为非原地版本（`x = x + 1`、`F.relu(x)`），定位报错算子可临时包一层 `with torch.autograd.detect_anomaly():` |
| 分类准确率接近随机猜测且损失不降 | 对 `CrossEntropyLoss` 的输入提前做了 `softmax`；或把标签误传成浮点类型 | 移除输出层 `softmax`，确保直接输出原始 logits，类别标签为 `torch.long` |
| `Expected more than 1 value per channel when training` | 含 `BatchNorm` 的网络在训练集最后一个残余批次仅剩 `1` 个样本 | 训练集 `DataLoader` 设置 `drop_last=True` |
| 某层权重始终不更新 | 忘记 `zero_grad()` 梯度爆炸、张量中途被 `.detach()` / 经 NumPy 中断计算图，或 `optimizer` 构造时遗漏参数组 | 反向后遍历 `named_parameters()` 检查 `p.grad is None`、`torch.isfinite(p.grad).all()` 及 `p.grad.norm()` |

在掌握张量、Autograd 与通用训练循环之后，面向图像局部特征与变长序列的专用层结构（`Conv1d`/`Conv2d`、`RNN`/`LSTM`/`GRU` 与 `pack_padded_sequence`）将在 [卷积、循环网络与序列建模](sequences.md) 中系统展开。

## 习题

??? question "习题 1：`model.eval()` 与 `torch.inference_mode()` 的分工，以及静默广播隐患"

    1. 在验证或推理阶段，为什么不能只写 `with torch.inference_mode():` 而不调用 `model.eval()`，也不能只调用 `model.eval()` 而不包 `with torch.inference_mode():`？
    2. 某回归网络输出预测张量 `pred` 形状为 `(32, 1)`，真实标签 `y` 形状为 `(32,)`。执行 `nn.MSELoss()(pred, y)` 时 PyTorch 是否会直接报错？它实际计算的究竟是什么数学量？如何修正？

    ??? note "参考解答"

        1. 两者控制的是完全正交的两套机制：
           - `model.eval()` 切换模块行为标志（`module.training = False`）：让 `Dropout` 停止随机丢弃、让 `BatchNorm` 停止更新批统计并改用训练期积累的 `running_mean` / `running_var`。它**不会**关闭 Autograd，因此不加 `inference_mode()` 仍会持续构图占用大量显存。
           - `torch.inference_mode()`（或 `torch.no_grad()`）关闭 Autograd 的计算图记录与版本追踪以节省显存和算力，但**不会**改变 `Dropout` 或 `BatchNorm` 的训练模式标志，如果不切 `model.eval()`，推理结果会随机抖动且统计量偏移。两者必须成对使用。
        2. PyTorch **不会报错**（仅可能发出广播告警 `UserWarning`）。按尾部对齐的广播规则，`(32, 1)` 与 `(32,)` 先补齐为 `(32, 1)` 与 `(1, 32)`，随后广播为 `(32, 32)`，结果把第 $i$ 条样本的预测值和批内全部 32 条样本的标签两两作差求平方均值：

            $$
            \frac{1}{32^2}\sum_{i=1}^{32}\sum_{j=1}^{32}(\hat{y}_i - y_j)^2
            $$

           这会把模型拉向预测批内标签常数均值，而不是拟合各自样本。修正方式是在计算损失前显式对齐维度，例如 `pred = pred.squeeze(-1)`（变为 `(32,)`）或 `y = y.unsqueeze(-1)`（变为 `(32, 1)`），并在网络测试阶段核对 `pred.shape == y.shape`。

??? question "习题 2：张量 `permute` 步幅推导与广播兼容性实测"

    给定一个行优先连续张量，形状为 `(2, 4, 3)`。

    1. 手算其初始步幅 `strides`；若执行 `permute(2, 0, 1)`，写出新形状、新步幅，判断结果是否内存连续，并计算新张量索引 `(2, 1, 3)` 对应的底层一维存储偏移（以及它对应的原张量索引）。
    2. 判断以下三组形状是否满足 PyTorch 广播规则，若兼容则给出输出形状：
       - `(8, 1, 16)` 与 `(1, 5, 16)`
       - `(8, 4)` 与 `(4, 1)`
       - `(6, 1, 4)` 与 `(3, 4)`
    3. 用 Python 3.14 标准库编写验证代码核对上述全部结果。

    ??? note "参考解答"

        1. **步幅与偏移手算**：
           - 原始 `(2, 4, 3)` 连续步幅为 `(4*3, 3, 1) = (12, 3, 1)`。
           - 执行 `permute(2, 0, 1)` 即把原第 2、0、1 维依次排布，得到新形状 `(3, 2, 4)`、新步幅 `(1, 12, 3)`。因末尾步幅不是 `1` 且非单调递减，张量**不再连续**（`contiguous=False`），此时不能直接接 `view()`，需先 `.contiguous()` 或改用 `.reshape()`。
           - 新索引 `(2, 1, 3)` 的底层一维偏移为 $2 \times 1 + 1 \times 12 + 3 \times 3 = 23$，对应原张量索引 `(1, 3, 2)`（核对：$1 \times 12 + 3 \times 3 + 2 \times 1 = 23$）。
        2. **广播判定**：
           - `(8, 1, 16)` 与 `(1, 5, 16)` → 兼容，输出 `(8, 5, 16)`；
           - `(8, 4)` 与 `(4, 1)` → 第 0 维 `8` 与 `4` 既不相等也不为 `1`，**不兼容**；
           - `(6, 1, 4)` 与 `(3, 4)` → 右对齐补 `1` 成 `(1, 3, 4)`，兼容，输出 `(6, 3, 4)`。
        3. **Python 3.14 验证代码**：

        ```python
        def get_strides(shape: tuple[int, ...]) -> tuple[int, ...]:
            st = [1] * len(shape)
            for i in range(len(shape) - 2, -1, -1):
                st[i] = st[i + 1] * shape[i + 1]
            return tuple(st)

        def check_broadcast(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
            nd = max(len(a), len(b))
            out = []
            for da, db in zip((1,) * (nd - len(a)) + a, (1,) * (nd - len(b)) + b):
                if da != db and 1 not in (da, db):
                    raise ValueError(f"无法广播: {a} 与 {b}")
                out.append(max(da, db))
            return tuple(out)

        s0, perm, idx1 = (2, 4, 3), (2, 0, 1), (2, 1, 3)
        st0 = get_strides(s0)
        s1, st1 = tuple(s0[i] for i in perm), tuple(st0[i] for i in perm)
        print(f"原始 shape={s0}, strides={st0}")
        print(f"permute{perm} 后 shape={s1}, strides={st1}, contiguous={st1 == get_strides(s1)}")
        print(f"元素 {idx1} 的一维存储偏移={sum(i * s for i, s in zip(idx1, st1))} (对应原索引 (1, 3, 2))")
        for sa, sb in [((8, 1, 16), (1, 5, 16)), ((8, 4), (4, 1)), ((6, 1, 4), (3, 4))]:
            try:
                print(f"broadcast({sa}, {sb}) -> {check_broadcast(sa, sb)}")
            except ValueError as exc:
                print(f"broadcast({sa}, {sb}) -> {exc}")
        ```

        输出：

        ```text
        原始 shape=(2, 4, 3), strides=(12, 3, 1)
        permute(2, 0, 1) 后 shape=(3, 2, 4), strides=(1, 12, 3), contiguous=False
        元素 (2, 1, 3) 的一维存储偏移=23 (对应原索引 (1, 3, 2))
        broadcast((8, 1, 16), (1, 5, 16)) -> (8, 5, 16)
        broadcast((8, 4), (4, 1)) -> 无法广播: (8, 4) 与 (4, 1)
        broadcast((6, 1, 4), (3, 4)) -> (6, 3, 4)
        ```

??? question "习题 3：排查包含 5 处典型缺陷的 PyTorch 分类训练代码"

    阅读下方有问题的 `PyTorch` 分类训练片段，逐条找出隐藏的 **5 处缺陷**，解释各自会引发什么后果，并给出修正后的关键代码（依赖 `torch>=2.2`）：

    ```python
    import torch
    import torch.nn as nn

    class BuggyClassifier(nn.Module):
        def __init__(self, d_in: int, n_classes: int) -> None:
            super().__init__()
            self.layers = [nn.Linear(d_in, 64), nn.Linear(64, n_classes)]
            self.drop = nn.Dropout(0.3)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return torch.softmax(self.layers[1](self.drop(torch.relu(self.layers[0](x)))), dim=-1)

    def buggy_loop(model, train_loader, val_loader, optimizer, device):
        criterion = nn.CrossEntropyLoss()
        model.to(device)
        train_losses = []
        for x, y in train_loader:
            loss = criterion(model(x.to(device)), y.to(device))
            loss.backward()
            optimizer.step()
            train_losses.append(loss)
        val_loss = sum(criterion(model(x.to(device)), y.to(device)).item() for x, y in val_loader)
        return train_losses, val_loss / len(val_loader)
    ```

    ??? note "参考解答"

        5 处缺陷及后果：

        1. **用普通 Python `list` 存放子模块（`self.layers = [...]`）**：两层 `nn.Linear` 不会被注册进 `nn.Module`，导致 `model.parameters()` 为空（参数既不会被 `optimizer` 更新，也不会随 `model.to(device)` 迁移到 GPU，触发设备不匹配报错）。应改用 `nn.ModuleList`。
        2. **输出层提前施加 `torch.softmax` 后再送入 `nn.CrossEntropyLoss`**：`CrossEntropyLoss` 内部已包含 `log_softmax`，重复施加 `softmax` 会把概率压缩到 `[0, 1]` 导致梯度微弱、类别难以收敛。`forward` 应直接返回未归一化 logits。
        3. **训练循环缺少 `optimizer.zero_grad(set_to_none=True)`**：每批梯度会持续累加到之前所有批次的梯度上，导致更新方向错乱与梯度发散。
        4. **日志列表保存了带计算图的张量（`train_losses.append(loss)`）**：整轮每个批次的前向计算图与激活张量都无法被垃圾回收，很快耗尽 GPU 显存导致 OOM。应保存 `loss.item()`。
        5. **验证阶段缺少 `model.eval()` 与 `torch.inference_mode()`（且未按样本数加权）**：验证时 `Dropout(0.3)` 仍在随机丢弃神经元，同时持续构建冗余计算图；若验证集最后一批较小，直接除以 `len(val_loader)` 还会造成均损偏差。

        修正后的核心代码：

        ```python
        import torch
        import torch.nn as nn

        class FixedClassifier(nn.Module):
            def __init__(self, d_in: int, n_classes: int) -> None:
                super().__init__()
                self.layers = nn.ModuleList([nn.Linear(d_in, 64), nn.Linear(64, n_classes)])
                self.drop = nn.Dropout(0.3)

            def forward(self, x: torch.Tensor) -> torch.Tensor:
                return self.layers[1](self.drop(torch.relu(self.layers[0](x))))  # 原始 logits

        def fixed_loop(model, train_loader, val_loader, optimizer, device):
            criterion = nn.CrossEntropyLoss()
            model.to(device).train()
            train_losses = []
            for x, y in train_loader:
                optimizer.zero_grad(set_to_none=True)
                loss = criterion(model(x.to(device)), y.to(device))
                loss.backward()
                optimizer.step()
                train_losses.append(loss.item())

            model.eval()
            val_loss_sum, val_samples = 0.0, 0
            with torch.inference_mode():
                for x, y in val_loader:
                    loss = criterion(model(x.to(device)), y.to(device))
                    val_loss_sum += loss.item() * x.size(0)
                    val_samples += x.size(0)
            return train_losses, val_loss_sum / max(val_samples, 1)
        ```

## 参考资料

- [ApXML：PyTorch 入门](https://apxml.com/zh/courses/getting-started-with-pytorch)
- [ApXML：高级 PyTorch](https://apxml.com/zh/courses/advanced-pytorch)
- [PyTorch Tutorials: Automatic Differentiation with `torch.autograd`](https://pytorch.org/tutorials/beginner/basics/autograd_tutorial.html)
- [PyTorch Documentation: Automatic Mixed Precision (`torch.amp`)](https://pytorch.org/docs/stable/amp.html)
- [PyTorch Tutorials: Saving and Loading Models](https://pytorch.org/tutorials/beginner/saving_loading_models.html)
- [Paszke et al. (2019), *PyTorch: An Imperative Style, High-Performance Deep Learning Library*, NeurIPS](https://arxiv.org/abs/1912.01703)
