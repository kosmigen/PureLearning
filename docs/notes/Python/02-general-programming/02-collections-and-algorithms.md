# 常用容器与查找算法

本文介绍 Python 标准库中面向特定访问模式的容器与基础算法模块，包括 `collections` 专用容器、`heapq` 二叉堆、`bisect` 二分查找、`array` 紧凑数值数组以及 `graphlib` 拓扑排序。示例基于 Python 3.14（`bisect` 的 `key` 参数自 3.10 引入，`heapq` 原生最大堆函数自 3.14 引入）。

容器选型取决于最常执行的操作。例如只统计累计频次时一个计数器就够了，但要维护固定长度的滑动窗口，还必须知道最早进入的是哪一项。

下面的代码用 `deque` 和 `Counter` 同步维护最近 3 次访问的频次分布：

```python
from collections import Counter, deque

window = deque()
counts = Counter()
for item in "ABACA":
    window.append(item)
    counts[item] += 1
    if len(window) > 3:
        old = window.popleft()
        counts[old] -= 1
        if not counts[old]:
            del counts[old]
    print("".join(window), dict(counts))
```

输出：

```text
A {'A': 1}
AB {'A': 1, 'B': 1}
ABA {'A': 2, 'B': 1}
BAC {'A': 1, 'B': 1, 'C': 1}
ACA {'A': 2, 'C': 1}
```

加入 `"C"` 时左端移出第一个 `"A"`，其计数随之从 `2` 降回 `1`；计数归零时用 `del` 删去键，避免窗口外的旧元素长期占用内存。这里没有直接设置 `deque(maxlen=3)`，因为定长 `deque` 自动挤出旧元素时不会将其返回，若需要同步扣减外部计数，必须在追加前显式拿到即将移出的元素。

## `collections` 专用容器 { #collections }

### `deque`：块状双向链表与滑动窗口

CPython 的 `list` 底层是连续动态指针数组，尾部 `append()` 和 `pop()` 为均摊 `O(1)`，但在头部调用 `list.pop(0)` 或 `list.insert(0, x)` 时，解释器必须通过 `memmove` 将后续 `n - 1` 个指针整体搬移一格，单次开销为 `O(n)`。对十万级元素反复执行 `list.pop(0)` 会退化为 `O(n^2)`。

`collections.deque` 在底层采用定长指针块构成的双向链表（CPython 默认每块存放 64 个对象指针）：

```mermaid
flowchart LR
    subgraph BlockLeft["左端数据块 (64 槽位)"]
        L1["空闲槽"] --- L2["item_0 (leftindex)"] --- L3["item_1"]
    end
    subgraph BlockMid["中间满载块 (64 槽位)"]
        M1["item_2 ... item_65"]
    end
    subgraph BlockRight["右端数据块 (64 槽位)"]
        R1["item_66"] --- R2["item_67 (rightindex)"] --- R3["空闲槽"]
    end
    BlockLeft <--> BlockMid <--> BlockRight
```

分块设计兼顾了两端操作效率与 CPU 缓存局部性，减少了单节点逐个分配带来的指针跳转和内存碎片；代价是按中间下标随机访问 `d[k]` 需要沿块链表遍历，复杂度为 `O(n)`。

| 操作类别 | `list` 复杂度 | `collections.deque` 复杂度 | 适用建议 |
| :--- | :--- | :--- | :--- |
| 尾部增删（`append` / `pop`） | 均摊 `O(1)` | 严格 `O(1)` | 两者均可作 LIFO 栈 |
| 头部增删（`insert(0, x)` / `pop(0)` vs `appendleft` / `popleft`） | `O(n)` | 严格 `O(1)` | FIFO 队列与广度优先搜索（BFS）应使用 `deque` |
| 中间随机下标访问（`seq[len(seq) // 2]`） | `O(1)` | `O(n)` | 需要二分查找或频繁切片时继续使用 `list` |

`deque` 还提供了两个高频能力：

- **有界窗口 `deque(iterable, maxlen=N)`**：容量满后再向任意一端追加元素时，另一端最旧的元素会自动弹出，适合实现保留最近 N 条日志或计算滑动均值。
- **环形轮转 `d.rotate(k)`**：原地旋转元素；`k > 0` 将右端 `k` 个元素移至左端，`k < 0` 将左端 `|k|` 个元素移至右端，可直接实现轮询调度（Round-Robin）。

> 使用 `extendleft(iterable)` 时需留意顺序：它等价于依次对每个元素调用 `appendleft()`，因此 `d.extendleft(["x", "y"])` 最终在左端呈现的顺序是反转后的 `["y", "x", ...]`。

```python
from collections import deque

# 1. 双端入队与 extendleft 逆序现象
q = deque(["b", "c"])
q.appendleft("a")
q.append("d")
first = q.popleft()
q.extendleft(["x", "y"])
print("出队:", first, "| 队列:", list(q))

# 2. maxlen 有界滑动窗口
recent = deque(maxlen=3)
for ms in [12, 18, 24, 30, 42]:
    recent.append(ms)
print("最近 3 次延迟:", list(recent), "均值:", sum(recent) / len(recent))

# 3. rotate(-1) 实现轮询调度
upstreams = deque(["node-1:8080", "node-2:8080", "node-3:8080"])
picked = []
for _ in range(5):
    picked.append(upstreams[0])
    upstreams.rotate(-1)
print("轮询结果:", picked)
```

输出：

```text
出队: a | 队列: ['y', 'x', 'b', 'c', 'd']
最近 3 次延迟: [24, 30, 42] 均值: 32.0
轮询结果: ['node-1:8080', 'node-2:8080', 'node-3:8080', 'node-1:8080', 'node-2:8080']
```

### `defaultdict`：自动初始化与嵌套树结构

`collections.defaultdict(default_factory)` 继承自 `dict`，通过重写 `__missing__(key)` 钩子在缺失键时自动初始化：仅当通过 `d[key]` 访问不存在的键时，才会无参调用 `default_factory()` 并写回字典；调用 `d.get(key)` 不会触发 `__missing__`，避免只读查询污染键空间。

与 `dict.setdefault(key, [])` 相比，`setdefault` 无论键是否存在，每次调用实参求值阶段都会先分配一个新的空列表对象；而 `defaultdict(list)` 只在键缺失时才由 C 层按需构造，在大规模分组聚合时更省内存也更快。

将工厂函数递归指向自身，还能构造任意深度的嵌套树形字典（常用于层级配置、前缀树或多维指标汇总）：

```python
from collections import defaultdict

# 1. 一对多分组聚合
records = [("infra", "alice"), ("ai", "bob"), ("infra", "charlie"), ("ai", "bob")]
dept_members: defaultdict[str, set[str]] = defaultdict(set)
for dept, user in records:
    dept_members[dept].add(user)

print("分组结果:", {k: sorted(v) for k, v in dept_members.items()})
print("get 缺失键:", dept_members.get("nonexistent"), "| 是否被写入:", "nonexistent" in dept_members)


# 2. 递归嵌套树形字典
def nested_tree() -> defaultdict:
    return defaultdict(nested_tree)


catalog = nested_tree()
catalog["cloud"]["aws"]["compute"]["instance"] = "c7g.xlarge"
catalog["cloud"]["gcp"]["storage"]["bucket"] = "logs-archive"
print("嵌套路径:", catalog["cloud"]["aws"]["compute"]["instance"])
```

输出：

```text
分组结果: {'infra': ['alice', 'charlie'], 'ai': ['bob']}
get 缺失键: None | 是否被写入: False
嵌套路径: c7g.xlarge
```

### `Counter`：频次统计与多重集合运算

`collections.Counter` 是面向频次统计与多重集合（Bag）运算的 `dict` 子类：

- 访问未出现过的键 `c["unknown"]` 直接返回 `0`，且不会把该键写入字典；
- `most_common(k)` 返回频次最高的前 `k` 个 `(elem, count)` 元组（`k` 较小时底层使用 `heapq.nlargest`，复杂度 `O(n log k)`）；
- `total()`（Python 3.10+）返回全部计数之和；
- `elements()` 按计数重复展开元素，计数值 `<= 0` 的条目会被自动跳过。

`Counter` 的数学运算符和原地方法在是否保留非正数项上有明确区别：

| 表达式 / 方法 | 运算语义 | 是否保留 `0` 和负数 |
| :--- | :--- | :--- |
| `c1 + c2` | 对应计数相加 `c1[x] + c2[x]` | 否（只保留 `> 0`） |
| `c1 - c2` | 对应计数相减 `c1[x] - c2[x]` | 否（小于等于 0 的项会被移除） |
| `c1 & c2` | 多重集合交集 `min(c1[x], c2[x])` | 否（只保留 `> 0`） |
| `c1 \| c2` | 多重集合并集 `max(c1[x], c2[x])` | 否（只保留 `> 0`） |
| `+c` / `-c` | 过滤出全部正项 / 过滤负项并取正 | 否 |
| `c1.subtract(c2)` | 原地减去 `c2` 的计数 | 是（完整保留零库存与负差额） |

```python
from collections import Counter

# 1. 词频统计与 Top-K
words = ["err_timeout", "ok", "ok", "err_db", "ok", "err_timeout", "err_auth"]
stats = Counter(words)
print("总数:", stats.total(), "| Top-2:", stats.most_common(2))
print("未知键计数:", stats["never_seen"], "| 是否写入:", "never_seen" in stats)

# 2. 多重集合运算：核对库存缺口与可交付数量
stock = Counter(cpu=4, ram=8, ssd=2)
demand = Counter(cpu=2, ram=10, ssd=2, gpu=1)

shortage = demand - stock       # 自动去掉已满足项，仅留缺货项
fulfillable = stock & demand    # 交集取 min
print("缺货:", dict(shortage), "| 展开:", sorted(shortage.elements()))
print("可交付:", dict(fulfillable))

# 3. subtract() 保留零和负数，配合一元 + 清理非正项
ledger = Counter(apple=5, banana=3)
ledger.subtract(Counter(apple=5, banana=6))
print("扣减后账本:", dict(ledger), "| 清理非正项:", dict(+ledger))
```

输出：

```text
总数: 7 | Top-2: [('ok', 3), ('err_timeout', 2)]
未知键计数: 0 | 是否写入: False
缺货: {'ram': 2, 'gpu': 1} | 展开: ['gpu', 'ram', 'ram']
可交付: {'cpu': 2, 'ram': 8, 'ssd': 2}
扣减后账本: {'apple': 0, 'banana': -3} | 清理非正项: {}
```

### `ChainMap`：多层配置优先级视图

服务程序或命令行工具的配置通常按优先级逐层覆盖：命令行参数（CLI）> 环境变量（ENV）> 配置文件（File）> 默认值（Defaults）。如果每次都用 `defaults | file_cfg | env_cfg | cli_cfg` 合并新字典，既会产生拷贝，在配置文件热更新后也无法自动同步。

`collections.ChainMap(*maps)` 把多个映射串联成一个动态视图：

- **查找（`cm[k]`、`k in cm`、`get`）**：从 `cm.maps[0]`（最高优先级）依次向后查找，返回首个命中的值；
- **写入与删除（`cm[k] = v`、`del cm[k]`）**：只作用于最顶层 `cm.maps[0]`。如果键只存在于底层映射，执行 `del cm[k]` 会直接抛出 `KeyError`，避免误删默认配置；
- **`new_child(m=None)` 与 `parents`**：在最前面以 `O(1)` 代价压入一层临时覆盖字典，或回退到不含顶层的父视图，适合实现请求级覆盖或嵌套词法作用域栈。

```python
from collections import ChainMap

defaults = {"host": "127.0.0.1", "port": 8000, "debug": False, "workers": 4}
file_cfg = {"host": "0.0.0.0", "workers": 8}
env_cfg = {"port": 9000}
cli_cfg = {"debug": True}

config = ChainMap(cli_cfg, env_cfg, file_cfg, defaults)
print("生效配置:", {k: config[k] for k in ("host", "port", "debug", "workers")})

# 底层映射热更新会立即反映到视图中
file_cfg["workers"] = 16
print("热更新后 workers:", config["workers"])

# 为单次请求派生子视图，不影响外层配置
req_config = config.new_child({"timeout": 5, "debug": False})
print("请求内 debug:", req_config["debug"], "| 外层 debug:", req_config.parents["debug"])
```

输出：

```text
生效配置: {'host': '0.0.0.0', 'port': 9000, 'debug': True, 'workers': 8}
热更新后 workers: 16
请求内 debug: False | 外层 debug: True
```

## 堆与优先队列：`heapq` { #heapq }

### 二叉最小堆与核心操作

标准库 `heapq` 没有单独封装堆类，而是提供了一组直接在普通 `list` 上原地维护二叉最小堆的函数。在 0 起始下标的数组中，索引 `i` 的左孩子为 `2*i + 1`，右孩子为 `2*i + 2`，父节点为 `(i - 1) // 2`。最小堆保证每个父节点小于等于其子节点，因此 `heap[0]` 永远是最小元素，但其余元素并不是全局有序的，不能直接当成已排序列表做切片。

| 函数 | 时间复杂度 | 行为与要点 |
| :--- | :--- | :--- |
| `heapq.heapify(x)` | `O(n)` | 自底向上原地建堆，比逐个 `heappush` 的 `O(n log n)` 更快且不分配新列表 |
| `heapq.heappush(heap, item)` | `O(log n)` | 末尾插入元素并向上调整 |
| `heapq.heappop(heap)` | `O(log n)` | 弹出堆顶最小元素，并将末尾元素移至堆顶向下调整 |
| `heapq.heappushpop(heap, item)` | `O(log n)` | 先压入再弹出最小值（若 `item <= heap[0]` 则直接返回 `item`），适合维护定长 Top-K 最小堆 |
| `heapq.heapreplace(heap, item)` | `O(log n)` | 先弹出旧堆顶再压入 `item`（即便 `item` 更小也会入堆），只做一次下沉 |

构建最大堆有两种方式：

- **跨版本兼容做法**：数值优先级入堆时取相反数 `-score`，弹出后再取反（非数值对象可包装一层反转 `__lt__` 的轻量类）；
- **Python 3.14+ 原生最大堆函数**：Python 3.14 正式在 `heapq` 中提供了 `heapify_max`、`heappush_max`、`heappop_max`、`heappushpop_max` 与 `heapreplace_max`，可直接对任意支持 `<` 比较的对象维护最大堆。

```python
import heapq

# 1. 原地建最小堆与基本操作
nums = [42, 15, 8, 23, 4, 16]
heapq.heapify(nums)
print("最小堆顶:", nums[0])

heapq.heappush(nums, 2)
print("弹出最小:", heapq.heappop(nums), "| pushpop(10):", heapq.heappushpop(nums, 10))

# 2. 跨版本取负模拟最大堆
scores = [75, 92, 88, 64]
neg_heap = [-s for s in scores]
heapq.heapify(neg_heap)
print("取负最大堆前两名:", -heapq.heappop(neg_heap), -heapq.heappop(neg_heap))

# 3. Python 3.14+ 原生最大堆函数
scores_314 = [75, 92, 88, 64]
heapq.heapify_max(scores_314)
heapq.heappush_max(scores_314, 95)
print("3.14 原生最大堆前两名:", heapq.heappop_max(scores_314), heapq.heappop_max(scores_314))
```

输出：

```text
最小堆顶: 4
弹出最小: 2 | pushpop(10): 4
取负最大堆前两名: 92 88
3.14 原生最大堆前两名: 95 92
```

### 自定义任务优先队列：`(priority, seq_id, task)`

把 `(priority, task)` 直接放进堆里时，只要出现两个 `priority` 相等的任务，元组按字典序会继续比较第二项 `task`；若 `task` 是字典或未实现 `__lt__` 的业务对象，就会抛出 `TypeError: '<' not supported between instances of ...`。

通用解法是用 `itertools.count()` 生成单调递增序号 `seq_id`，将入堆元素写成三元组 `(priority, seq_id, task)`。因为 `seq_id` 互不相同，元组比较最多进行到第二项就会分出先后，既不会触碰 `task` 对象，又让同优先级任务按入队先后顺序（FIFO）出队。

```python
from dataclasses import dataclass
import heapq
import itertools


@dataclass
class DeployTask:
    service: str
    payload: dict  # dict 不支持 < 比较


class PriorityScheduler:
    def __init__(self) -> None:
        self._heap: list[tuple[int, int, DeployTask]] = []
        self._counter = itertools.count()

    def push(self, priority: int, task: DeployTask) -> None:
        heapq.heappush(self._heap, (priority, next(self._counter), task))

    def pop(self) -> DeployTask:
        _, _, task = heapq.heappop(self._heap)
        return task


scheduler = PriorityScheduler()
scheduler.push(2, DeployTask("billing", {"region": "ap-east"}))
scheduler.push(1, DeployTask("auth-hotfix-1", {"urgent": True}))
scheduler.push(1, DeployTask("auth-hotfix-2", {"urgent": True}))

print([scheduler.pop().service for _ in range(3)])
```

输出：

```text
['auth-hotfix-1', 'auth-hotfix-2', 'billing']
```

### Top-K 选择与多路有序流归并

从长度为 `N` 的数据流中取前 `K` 大或前 `K` 小元素时，可以按 `K` 的规模选型：

- `K == 1`：直接用内置 `min(it, key=...)` / `max(it, key=...)`，单趟 `O(N)` 最快；
- `K` 远小于 `N`：用 `heapq.nlargest(K, it, key=...)` / `nsmallest(...)`，内部只维持大小为 `K` 的堆，时间 `O(N log K)`，额外空间 `O(K)`，适合流式消费大迭代器；
- `K` 接近 `N`：直接 `sorted(it, key=...)[:K]`，C 层 Timsort 整块排序往往更快。

当有多路**各自已经有序**的日志或事件流需要合并为一个全局有序流时，`heapq.merge(*iterables, key=None, reverse=False)` 内部仅维护一个大小等于输入路数 `M` 的堆，惰性按需拉取下一条记录，内存占用恒为 `O(M)`，不需要把全部数据读入内存。

```python
import heapq

# 1. Top-K 慢查询提取
queries = [
    {"sql": "SELECT 1", "ms": 2.1},
    {"sql": "SELECT * FROM logs", "ms": 840.5},
    {"sql": "UPDATE users ...", "ms": 15.3},
    {"sql": "JOIN huge_orders ...", "ms": 1290.0},
]
top2 = heapq.nlargest(2, queries, key=lambda q: q["ms"])
print("最慢 2 条:", [q["ms"] for q in top2])

# 2. 多路有序监控事件惰性归并
node_a = [(1001, "A:boot"), (1005, "A:ready"), (1012, "A:req")]
node_b = [(1002, "B:boot"), (1005, "B:sync"), (1009, "B:req")]
node_c = [(1000, "C:init"), (1015, "C:done")]

merged = heapq.merge(node_a, node_b, node_c, key=lambda ev: ev[0])
print("最早 4 条:", [next(merged) for _ in range(4)])
```

输出：

```text
最慢 2 条: [1290.0, 840.5]
最早 4 条: [(1000, 'C:init'), (1001, 'A:boot'), (1002, 'B:boot'), (1005, 'A:ready')]
```

## 有序序列二分查找：`bisect` { #bisect }

### `bisect_left` 与 `bisect_right`

`bisect` 模块在已排序的随机访问序列（通常是 `list`）上执行 `O(log n)` 二分定位。`bisect_left` 与 `bisect_right`（别名 `bisect`）的唯一区别在于遇到与目标值 `x` 相等的已有元素时，返回区间的左端还是右端：

以 `data = [10, 20, 20, 20, 30, 40]`、目标 `x = 20` 为例：

- `i = bisect.bisect_left(data, 20)` 返回 `1`：`data[:i]` 全部 `< 20`，`data[i:]` 全部 `>= 20`（即第一个 `>= x` 的位置）。
- `j = bisect.bisect_right(data, 20)` 返回 `4`：`data[:j]` 全部 `<= 20`，`data[j:]` 全部 `> 20`（即第一个 `> x` 的位置）。
- 目标值 `x` 在有序列表中的出现次数恰好为 `j - i`，时间复杂度 `O(log n)`，远快于 `data.count(x)` 的 `O(n)` 线性扫描。

```python
import bisect

data = [10, 20, 20, 20, 30, 40]
left = bisect.bisect_left(data, 20)
right = bisect.bisect_right(data, 20)
print(f"20 的区间: [{left}, {right}), 出现次数: {right - left}")


def binary_search_exact(sorted_seq: list[int], target: int) -> int:
    """命中返回最左下标，未命中返回 -1。"""
    idx = bisect.bisect_left(sorted_seq, target)
    if idx < len(sorted_seq) and sorted_seq[idx] == target:
        return idx
    return -1


print("查 20:", binary_search_exact(data, 20), "| 查 25:", binary_search_exact(data, 25))
```

输出：

```text
20 的区间: [1, 4), 出现次数: 3
查 20: 1 | 查 25: -1
```

### 区间查表、`insort` 与 `key` 参数

在分档评级、阶梯计费或直方图分桶中，可以用有序阈值表加 `bisect` 替代一长串 `if-elif-else`：

- 分界点归属下一档（左闭右开区间，如 `60` 分归入 `D` 档）时，使用 `bisect_right`；
- 分界点归属当前档（左开右闭区间，如体积 `<= 1024` 归入小包）时，使用 `bisect_left`。

`bisect.insort_left` / `insort_right` 会在定位后直接执行 `list.insert()` 保持有序。需注意定位虽是 `O(log n)`，但向列表中间插入元素仍需搬移后续指针，整体复杂度仍是 `O(n)`；如果面临高频随机插入与区间查询，可引入第三方库 `sortedcontainers.SortedList`。

自 Python 3.10 起，`bisect` 的所有查找和插入函数均支持 `key=` 参数，可直接对对象或字典列表按指定字段检索：

```python
import bisect
from dataclasses import dataclass

# 1. 无分支分档查表：[0, 60)->F, [60, 70)->D, [70, 80)->C, [80, 90)->B, [90, +inf)->A
BREAKPOINTS = [60, 70, 80, 90]
GRADES = ["F", "D", "C", "B", "A"]


def score_to_grade(score: int) -> str:
    return GRADES[bisect.bisect_right(BREAKPOINTS, score)]


print([score_to_grade(s) for s in [59, 60, 75, 89, 90, 100]])


# 2. 使用 key= 按时间戳查找生效配置快照并保序插入
@dataclass(frozen=True)
class ConfigSnapshot:
    effective_ts: int
    version: str


snapshots = [
    ConfigSnapshot(1000, "v1.0"),
    ConfigSnapshot(2000, "v1.1"),
    ConfigSnapshot(3500, "v2.0"),
]

# 查找最后一个 effective_ts <= 2800 的快照
pos = bisect.bisect_right(snapshots, 2800, key=lambda s: s.effective_ts) - 1
print("ts=2800 生效版本:", snapshots[pos].version)

bisect.insort_right(snapshots, ConfigSnapshot(2500, "v1.2"), key=lambda s: s.effective_ts)
print("插入后版本序列:", [s.version for s in snapshots])
```

输出：

```text
['F', 'D', 'C', 'B', 'A', 'A']
ts=2800 生效版本: v1.1
插入后版本序列: ['v1.0', 'v1.1', 'v1.2', 'v2.0']
```

## 紧凑数值数组与拓扑排序 { #_3 }

### `array.array`：连续 C 内存布局

Python 的 `list` 存放的是 8 字节对象指针，每个独立的 `int`（28 字节起）或 `float`（24 字节）还在堆上附带引用计数和类型指针头。存放 100 万个浮点数时，`list[float]` 总内存超过 `32 MB`；而 `array.array('d', ...)` 直接在连续内存中紧挨着存放原生 C `double` 值，仅占约 `7.63 MB`（`8,000,000` 字节）。

常用类型码如下：

| 类型码 | 对应 C 类型 | Python 类型 | 最小字节数 |
| :--- | :--- | :--- | :--- |
| `'b'` / `'B'` | `signed char` / `unsigned char` | `int` | `1`（`-128..127` / `0..255`） |
| `'h'` / `'H'` | `signed short` / `unsigned short` | `int` | `2` |
| `'i'` / `'I'` | `signed int` / `unsigned int` | `int` | 通常 `4` |
| `'q'` / `'Q'` | `signed long long` / `unsigned long long` | `int` | `8`（64 位整数） |
| `'f'` / `'d'` | `float` / `double` | `float` | `4`（单精度） / `8`（双精度） |

如果涉及矩阵运算、向量化算术或多维数组广播，应使用 `NumPy`；但在零第三方依赖的脚本或守护进程中，用 `array.array` 配合 `memoryview` 零拷贝切片以及 `tobytes()` / `frombytes()` 二进制直读直写，可以显著降低大量同构数值的内存占用。

```python
from array import array
import sys

n = 10_000
py_list = [float(i) for i in range(n)]
c_array = array("d", (float(i) for i in range(n)))

list_bytes = sys.getsizeof(py_list) + sum(sys.getsizeof(x) for x in py_list)
array_bytes = sys.getsizeof(c_array)
print(f"list 总计: {list_bytes:,} B | array('d'): {array_bytes:,} B (itemsize={c_array.itemsize})")

# 借助 memoryview 实现零拷贝切片与原地修改
mv = memoryview(c_array)
mv[100:105][0] = 999.5
print("修改后 c_array[100]:", c_array[100])

# 二进制字节流序列化与还原
raw = c_array[:3].tobytes()
restored = array("d")
restored.frombytes(raw)
print("字节流还原:", list(restored))
```

输出（`sys.getsizeof` 数值随 Python 构建略有差异）：

```text
list 总计: 325,176 B | array('d'): 80,760 B (itemsize=8)
修改后 c_array[100]: 999.5
字节流还原: [0.0, 1.0, 2.0]
```

### `graphlib.TopologicalSorter`：DAG 拓扑排序与并发调度

包依赖解析、迁移脚本排序、公式重算和构建流水线都可以建模为有向无环图（DAG）的拓扑排序。标准库 `graphlib.TopologicalSorter`（Python 3.9+）支持静态线性排序、环路检测和动态并行调度。

初始化 `TopologicalSorter(graph)` 或调用 `ts.add(node, *predecessors)` 时，需特别注意依赖方向：**键（或第一个参数）`node` 是后执行的任务，`predecessors` 是必须先完成的前置依赖**。例如 `"deploy"` 依赖 `"build"` 和 `"test"`，应写成 `{"deploy": {"build", "test"}}`，拓扑序才会先产出 `"build"`、`"test"`，最后产出 `"deploy"`。

- **静态排序与环路提取**：单线程顺序执行可直接调用 `list(ts.static_order())`。若存在循环依赖，`prepare()` 或 `static_order()` 会抛出 `graphlib.CycleError`，其中 `exc.args[1]` 给出了首尾闭合的环路节点列表。
- **动态并行调度状态机**：在多进程或 `asyncio` 环境中，希望每当某节点完成时立即释放已满足前置条件的下游任务，可按以下四步循环驱动：

```mermaid
flowchart LR
    Prep["1. ts.prepare() 校验无环并冻结图"] --> Cond{"2. ts.is_active() 仍有未完成任务？"}
    Cond -- "False" --> End["全部节点完成"]
    Cond -- "True" --> Ready["3. nodes = ts.get_ready() 取出就绪节点"]
    Ready --> Exec["并发派发执行"]
    Exec --> MarkDone["4. ts.done(*finished) 解锁下游节点"]
    MarkDone --> Cond
```

```python
from graphlib import CycleError, TopologicalSorter

# 1. 静态拓扑序：key 依赖于 value 中的全部前置步骤
pipeline = {
    "lint": set(),
    "compile": set(),
    "unit_test": {"compile", "lint"},
    "docker_image": {"unit_test"},
    "e2e_test": {"docker_image"},
    "publish": {"e2e_test"},
}
print("静态执行顺序:", list(TopologicalSorter(pipeline).static_order()))

# 2. 循环依赖检测与闭环路径提取
cyclic = {"service_a": {"service_b"}, "service_b": {"service_c"}, "service_c": {"service_a"}}
try:
    list(TopologicalSorter(cyclic).static_order())
except CycleError as exc:
    print("检测到环路:", exc.args[1])

# 3. 分层并行调度循环
ts = TopologicalSorter()
ts.add("report", "agg_sales", "agg_users")
ts.add("agg_sales", "fetch_orders")
ts.add("agg_users", "fetch_profiles")

ts.prepare()
waves: list[tuple[str, ...]] = []
while ts.is_active():
    ready = ts.get_ready()
    # 在真实异步/多线程环境中，ready 可能为空，需等待进行中的任务返回后再调用 done
    waves.append(tuple(sorted(ready)))
    ts.done(*ready)

print("并行波次:", waves)
```

输出（同层节点在静态顺序中的先后不固定）：

```text
静态执行顺序: ['lint', 'compile', 'unit_test', 'docker_image', 'e2e_test', 'publish']
检测到环路: ['service_a', 'service_c', 'service_b', 'service_a']
并行波次: [('fetch_orders', 'fetch_profiles'), ('agg_sales', 'agg_users'), ('report',)]
```

## 习题

??? question "习题 1：实现定长滑动窗口热点统计器 `SlidingWindowTopK`"

    在 API 网关中，只需统计最近 `window_size` 次请求中出现频次最高的前 `k` 个客户端 IP，超出窗口的旧请求必须实时从计数中扣除并在归零后删除键，确保内存占用保持在 `O(window_size)`。

    请实现类 `SlidingWindowTopK`，包含：

    - `__init__(self, window_size: int)`；
    - `record(self, item: str) -> None`；
    - `top_k(self, k: int) -> list[tuple[str, int]]`。

    ??? note "参考解答"

        这里不要给 `deque` 设置 `maxlen`，因为自动丢弃旧元素时无法得知被淘汰的是哪个键。当 `len(self._window) == self._window_size` 时，显式 `popleft()` 拿到淘汰键并同步递减清理 `Counter`。

        ```python
        from collections import Counter, deque


        class SlidingWindowTopK:
            def __init__(self, window_size: int) -> None:
                if window_size <= 0:
                    raise ValueError("window_size must be positive")
                self._window_size = window_size
                self._window: deque[str] = deque()
                self._counts: Counter[str] = Counter()

            def record(self, item: str) -> None:
                if len(self._window) == self._window_size:
                    evicted = self._window.popleft()
                    self._counts[evicted] -= 1
                    if self._counts[evicted] == 0:
                        del self._counts[evicted]
                self._window.append(item)
                self._counts[item] += 1

            def top_k(self, k: int) -> list[tuple[str, int]]:
                return self._counts.most_common(k)


        monitor = SlidingWindowTopK(window_size=4)
        for ip in ["1.1.1.1", "1.1.1.1", "2.2.2.2", "3.3.3.3", "2.2.2.2", "2.2.2.2"]:
            monitor.record(ip)

        print("Top-2:", monitor.top_k(2), "| 窗口内键:", sorted(monitor._counts))
        ```

        输出：

        ```text
        Top-2: [('2.2.2.2', 3), ('3.3.3.3', 1)] | 窗口内键: ['2.2.2.2', '3.3.3.3']
        ```

??? question "习题 2：用 `bisect` 实现一致性哈希环路由查找"

    假设哈希环空间为 `[0, 2**32)`，各节点虚拟点的哈希值已升序保存在 `ring_hashes: list[int]`，对应节点名保存在等长列表 `ring_nodes: list[str]` 中。编写函数 `route_key(ring_hashes, ring_nodes, key_hash) -> str`：

    1. 在 `O(log N)` 时间内找到环上第一个哈希值 `>= key_hash` 的位置；
    2. 如果 `key_hash` 大于环上最大的节点哈希值，顺时针回绕到下标 `0` 对应的节点。

    ??? note "参考解答"

        查找第一个 `>= key_hash` 的索引正是 `bisect.bisect_left` 的语义。当返回索引等于 `len(ring_hashes)` 时将其归零即可完成环形回绕。

        ```python
        import bisect


        def route_key(ring_hashes: list[int], ring_nodes: list[str], key_hash: int) -> str:
            if not ring_hashes:
                raise ValueError("Hash ring cannot be empty")
            idx = bisect.bisect_left(ring_hashes, key_hash)
            if idx == len(ring_hashes):
                idx = 0
            return ring_nodes[idx]


        hashes = [100, 500, 1200, 3000]
        nodes = ["cache-a", "cache-b", "cache-c", "cache-d"]
        for key_h in (100, 650, 3500):
            print(key_h, "->", route_key(hashes, nodes, key_h))
        ```

        输出：

        ```text
        100 -> cache-a
        650 -> cache-c
        3500 -> cache-a
        ```

??? question "习题 3：基于 `TopologicalSorter` 计算 DAG 最短总工时（关键路径长度）"

    给定各任务耗时 `durations: dict[str, int]`（秒）以及前置依赖图 `deps: dict[str, set[str]]`。假设并行度不受限制，只要所有前置依赖都已完成，任务即可立刻启动。

    编写函数 `compute_critical_makespan(durations, deps) -> int`：

    1. 使用 `TopologicalSorter` 获取合法拓扑序；若检测到循环依赖，捕获 `CycleError` 并抛出 `ValueError("Cyclic dependency detected")`；
    2. 递推计算每个任务的最早完成时刻，返回整个工程的最短总工时。

    ??? note "参考解答"

        按 `static_order()` 遍历节点 `task` 时，其所有前置依赖 `p` 的最早完成时刻都已求出，因此直接套用递推公式 `finish[task] = max((finish[p] for p in prereqs), default=0) + durations[task]`，在线性时间 `O(V + E)` 内即可求出总工时。

        ```python
        from graphlib import CycleError, TopologicalSorter


        def compute_critical_makespan(
            durations: dict[str, int],
            deps: dict[str, set[str]],
        ) -> int:
            full_graph = {task: set(deps.get(task, set())) for task in durations}
            try:
                order = list(TopologicalSorter(full_graph).static_order())
            except CycleError as exc:
                raise ValueError("Cyclic dependency detected") from exc

            finish_time: dict[str, int] = {}
            for task in order:
                earliest_start = max((finish_time[p] for p in full_graph[task]), default=0)
                finish_time[task] = earliest_start + durations[task]

            return max(finish_time.values(), default=0)


        task_secs = {"fetch": 3, "compile_core": 10, "compile_ui": 6, "bundle": 4}
        task_deps = {
            "fetch": set(),
            "compile_core": {"fetch"},
            "compile_ui": {"fetch"},
            "bundle": {"compile_core", "compile_ui"},
        }
        print("最短总工时:", compute_critical_makespan(task_secs, task_deps))
        ```

        输出（关键路径为 `fetch(3) -> compile_core(10) -> bundle(4)`，`compile_ui(6)` 与 `compile_core` 并行执行）：

        ```text
        最短总工时: 17
        ```

## 参考资料

- [collections — Container datatypes](https://docs.python.org/3/library/collections.html)
- [heapq — Heap queue algorithm](https://docs.python.org/3/library/heapq.html)
- [bisect — Array bisection algorithm](https://docs.python.org/3/library/bisect.html)
- [array — Efficient arrays of numeric values](https://docs.python.org/3/library/array.html)
- [graphlib — Functionality to operate with graph-like structures](https://docs.python.org/3/library/graphlib.html)
