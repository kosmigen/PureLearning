# 迭代器、生成器与上下文管理器

本文系统梳理 Python 的迭代协议、`itertools` 常用算子、生成器与 `yield from` 委托、上下文管理器与 `contextlib`，以及对应的异步迭代与异步上下文协议。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

可迭代对象负责提供迭代器，迭代器自身记录遍历位置，生成器是语言内置提供的一种迭代器。判断一份数据能否反复读取、以及资源在何时关闭，核心在于分清容器、游标与作用域的生命周期。

## 为什么同一份数据第二次求和得到零

先看一个常见现象：把列表交给生成器函数转换后，依次做一次 `next` 和两次 `sum`。

```python
def read_counts(lines):
    for line in lines:
        yield int(line)


source = ["12", "0", "8"]
stream = read_counts(source)
print(next(stream))
print(sum(stream))
print(sum(stream))
print(sum(read_counts(source)))
```

输出：

```text
12
8
0
20
```

第一次 `next(stream)` 消费了 `12`。随后第一次 `sum(stream)` 只拿到剩余的 `0` 和 `8`；游标到达末尾后，第二次 `sum(stream)` 没有任何元素可读，只能得到 `0`。最后重新调用 `read_counts(source)` 创建新的生成器对象，才再次从头读取。

如果数据源是文件句柄，需要在 `with open(...)` 代码块内部把生成器消费完。只在 `with` 块里创建生成器对象、却拿到块外再遍历，迭代开始时文件早已关闭。

## 迭代协议：从 `iter` 到 `next` { #iteration-protocol }

`iter(obj)` 负责获取迭代器，`next(it)` 负责向前推进一项。耗尽时迭代器抛出 `StopIteration`，`for` 循环会在内部捕获该异常并正常结束。

### 可迭代对象与迭代器的分工

在 Python 数据模型中，**可迭代对象（`Iterable`）**与**迭代器（`Iterator`）**承担不同职责：

- **可迭代对象（`Iterable`）**：代表数据容器或数据源（如 `list`、`tuple`、`dict`、`str`）。只要类实现了 `__iter__(self)` 并返回一个迭代器（或实现了传统的 `__getitem__` 索引协议），就是可迭代对象。
- **迭代器（`Iterator`）**：代表遍历过程中的有状态游标，必须同时实现两个方法：
  1. `__next__(self)`：返回流中的下一项；没有更多元素时抛出 `StopIteration`。
  2. `__iter__(self)`：返回迭代器自身（`return self`）。这让迭代器本身也是 `Iterable`，可以直接交给 `for`、`sum()`、`list()` 等消费接口。

| 维度 | 可迭代对象（`collections.abc.Iterable`） | 迭代器（`collections.abc.Iterator`） |
| :--- | :--- | :--- |
| 核心角色 | 数据源或容器 | 单向推进的遍历游标（保存当前位置） |
| 必需特殊方法 | `__iter__(self)`（或序列 `__getitem__`） | `__iter__(self)`（返回 `self`）与 `__next__(self)` |
| 内置函数支持 | 支持 `iter(obj)`，不支持 `next(obj)` | 同时支持 `iter(obj)` 与 `next(obj)` |
| 遍历复用性 | 可多次调用 `iter(obj)` 生成互不干扰的新游标 | 一次性消耗，耗尽后持续抛出 `StopIteration` |
| 典型内置类型 | `list`、`tuple`、`dict`、`set`、`str`、`range` | `list_iterator`、生成器、`map`、`filter`、`zip` |

```python
from collections.abc import Iterable, Iterator

nums = [10, 20, 30]
it = iter(nums)  # 调用 nums.__iter__() 创建游标

print(isinstance(nums, Iterable), isinstance(nums, Iterator))
print(isinstance(it, Iterable), isinstance(it, Iterator), iter(it) is it)
print(next(it), next(it), next(it))
```

输出：

```text
True False
True True True
10 20 30
```

> `range` 对象不是迭代器，而是惰性不可变序列（`Iterable`）。它不会预先在内存中展开所有整数，但每次调用 `iter(range(10))` 都会返回一个新的 `range_iterator`，因此可以反复遍历。

### `for` 循环的展开模型与 `iter`/`next` 变体

Python 的 `for item in iterable:` 语句对应底层字节码 `GET_ITER`（调用 `iter()`）和 `FOR_ITER`（循环推进 `next()` 并捕获 `StopIteration`）。它等价于下面的展开写法：

```python
def manual_double(iterable) -> list[int]:
    results = []
    iterator = iter(iterable)  # 对应 GET_ITER
    while True:
        try:
            item = next(iterator)  # 对应 FOR_ITER
        except StopIteration:
            break
        results.append(item * 2)
    return results


print(manual_double([1, 2, 3]))
```

输出：

```text
[2, 4, 6]
```

两个内置函数还有常用的双参数形式：

- `next(iterator, default)`：迭代器耗尽时返回 `default`，不抛出 `StopIteration`。
- `iter(callable, sentinel)`：反复调用无参可调用对象 `callable()`，直到返回值等于哨兵 `sentinel` 为止，常用于按固定块大小读取流。

```python
it = iter([42])
print(next(it, "EOF"), next(it, "EOF"))

raw = iter(["chunk1", "chunk2", ""])
chunks = iter(raw.__next__, "")  # 读到空字符串即停止
print(list(chunks))
```

输出：

```text
42 EOF
['chunk1', 'chunk2']
```

### 传统序列回退协议

为兼容早期 Python 序列，内置函数 `iter(obj)` 按两级规则探测：

1. 优先查找 `__iter__`，调用它并检查返回值是否实现 `__next__`。
2. 若类未定义 `__iter__`，但定义了 `__getitem__(self, index)`，`iter(obj)` 会自动创建一个内置包装迭代器，从索引 `0` 开始依次请求 `obj[0]`、`obj[1]`……直到捕获 `IndexError` 或 `StopIteration`。

```python
from collections.abc import Iterable


class LegacyParagraph:
    def __init__(self, text: str) -> None:
        self._words = text.split()

    def __getitem__(self, index: int) -> str:
        return self._words[index]


para = LegacyParagraph("Python protocol design")
print(list(para))
print(isinstance(para, Iterable))
```

输出：

```text
['Python', 'protocol', 'design']
False
```

`isinstance(para, Iterable)` 仅检查类是否实现了 `__iter__`，不会识别 `__getitem__` 回退协议。现代 Python 代码编写自定义容器时，应始终显式实现 `__iter__`，既能通过 `Iterable` 运行期与静态类型检查，也能避免非整数键映射被意外当作序列遍历。

### 一次性消耗陷阱与容器游标分离

常见的迭代缺陷，是把容器自身当作迭代器（在容器类上直接实现 `__next__` 并让 `__iter__` 返回 `self`），或把生成器、`map`、`zip` 对象赋值给变量后多次遍历：

```python
evens = (x for x in [1, 2, 3, 4] if x % 2 == 0)
print("第一轮:", list(evens))
print("第二轮:", list(evens))
```

输出：

```text
第一轮: [2, 4]
第二轮: []
```

如果函数入参声明为 `Iterable[T]` 且函数体需要多次遍历该参数，可用 `if iter(data) is data:` 判断它是否为一次性迭代器，并在必要时先转为 `tuple` 或 `list`。编写支持重复遍历的自定义容器时，应当把容器与游标拆开：容器不保存遍历位置，每次 `__iter__` 返回全新的游标实例（或直接把 `__iter__` 写成生成器函数）。

```python
class CountdownIterator:
    def __init__(self, start: int) -> None:
        self._current = start

    def __iter__(self) -> "CountdownIterator":
        return self

    def __next__(self) -> int:
        if self._current <= 0:
            raise StopIteration
        value = self._current
        self._current -= 1
        return value


class CountdownRange:
    def __init__(self, start: int) -> None:
        self.start = start

    def __iter__(self) -> CountdownIterator:
        return CountdownIterator(self.start)


countdown = CountdownRange(3)
print(list(countdown))
print(list(countdown))
```

输出：

```text
[3, 2, 1]
[3, 2, 1]
```

### `itertools` 核心惰性算子速览

标准库 `itertools` 提供了一套 C 实现的惰性迭代器算子，能在不构造中间列表的前提下组合复杂的数据流变换。

| 分类 | 核心算子 | 功能语义与版本说明 |
| :--- | :--- | :--- |
| 无限迭代器 | `count(start=0, step=1)` | 无限等差数列：`start, start+step, ...` |
| | `cycle(iterable)` | 缓存元素并无限循环重复：`A, B, C, A, B, C, ...` |
| | `repeat(elem[, n])` | 重复产出同一对象（指定 `n` 时有限） |
| 切片与拼接 | `islice(iterable, start, stop[, step])` | 对任意迭代器做惰性切片 |
| | `chain(*iterables)` / `chain.from_iterable()` | 将多个可迭代对象首尾串联为单一惰性流 |
| | `batched(iterable, n, *, strict=False)` | 按固定大小 `n` 分块产出元组（3.12 新增，3.13 新增 `strict`） |
| | `pairwise(iterable)` | 产出相邻重叠二元组：`(s0, s1), (s1, s2), ...` |
| 过滤与折叠 | `takewhile(pred, it)` / `dropwhile(pred, it)` | 谓词为真时持续产出 / 持续跳过，首次为假后停止判定 |
| | `compress(data, selectors)` | 按布尔掩码 `selectors` 筛选 `data` |
| | `accumulate(iterable[, func, *, initial])` | 产出累积归约中间值（默认求和，可传 `operator.mul` 等） |
| | `groupby(iterable, key=None)` | 将**相邻**且 `key` 相同的元素分组（通常需先按同 `key` 排序） |
| 排列组合 | `product(*iterables, repeat=1)` | 笛卡尔积，等价于多层嵌套 `for` |
| | `permutations(iterable, r=None)` | 长度为 `r` 的无重复索引排列 |
| | `combinations(iterable, r)` | 长度为 `r` 的有序组合；`combinations_with_replacement` 允许重复取自身 |

```python
import itertools

# 1. 分批处理：Python 3.12+ itertools.batched（3.13+ 支持 strict=True 校验整除）
print(list(itertools.batched(range(1, 8), 3)))

# 2. 惰性截取无限序列中的前 4 个奇数
odds = itertools.islice(itertools.count(start=1, step=2), 4)
print(list(odds))

# 3. 展平二维序列并计算相邻差值
nested = [[10, 13], [19, 20]]
flat = itertools.chain.from_iterable(nested)
diffs = [b - a for a, b in itertools.pairwise(flat)]
print(diffs)
```

输出：

```text
[(1, 2, 3), (4, 5, 6), (7,)]
[1, 3, 5, 7]
[3, 6, 1]
```

## 生成器与委托 { #generatorsyield-yield-from }

`yield` 交出当前值并暂停执行，下一次请求从暂停处恢复。`yield from` 可以将一段迭代以及双向控制通道直接委托给子生成器或任意可迭代对象。

### 生成器函数与堆上栈帧

只要函数体中出现 `yield` 关键字（哪怕该分支运行期从未走到），编译器就会给函数的代码对象打上 `CO_GENERATOR` 标志。它与普通函数有两点核心差异：

1. **调用时不执行函数体**：调用 `gen_func()` 不会运行其中的任何语句，而是立即返回一个实现了迭代器协议的生成器对象（`types.GeneratorType`）。
2. **栈帧分配在堆上并可暂停/恢复**：普通函数返回后调用栈帧随即销毁；生成器对象内部持有独立栈帧 `gi_frame`，保留局部变量表（`f_locals`）、指令偏移（`f_lasti`）和求值栈。每次 `next(gen)` 恢复 `gi_frame` 执行到下一个 `yield expr` 后原地冻结；当函数执行完毕或遇到 `return value` 时，栈帧释放并抛出 `StopIteration(value)`。

```python
import inspect


def simple_gen(x: int):
    y = x + 1
    yield y
    z = y * 10
    yield z


g = simple_gen(5)
print(inspect.isgeneratorfunction(simple_gen), inspect.isgenerator(g))
print("第一次产出:", next(g), "局部变量:", g.gi_frame.f_locals)
print("第二次产出:", next(g), "局部变量:", g.gi_frame.f_locals)
```

输出：

```text
True True
第一次产出: 6 局部变量: {'x': 5, 'y': 6}
第二次产出: 60 局部变量: {'x': 5, 'y': 6, 'z': 60}
```

### 生成器对象的生命周期状态

通过 `inspect.getgeneratorstate(gen)` 可以观察生成器在其生命周期内的四个状态：

| 状态常量 | 触发时机与含义 | `gi_frame` 与 `gi_running` 特征 |
| :--- | :--- | :--- |
| `GEN_CREATED` | 刚创建，尚未调用过第一次 `next()` 或 `send(None)` | `gi_frame` 非空，停在起始位置 |
| `GEN_RUNNING` | 解释器正在执行该生成器栈帧（仅在内部自省或多线程竞争时可见） | `gi_running is True` |
| `GEN_SUSPENDED` | 暂停在某个 `yield` 表达式处，等待下次唤醒 | `gi_frame` 非空，`gi_running is False` |
| `GEN_CLOSED` | 自然耗尽、内部抛出未捕获异常或调用 `gen.close()` | `gi_frame is None`（栈帧已释放） |

```python
import inspect


def lifecycle_demo():
    yield inspect.getgeneratorstate(g)


g = lifecycle_demo()
print("创建后:", inspect.getgeneratorstate(g))
print("运行中:", next(g))
print("暂停中:", inspect.getgeneratorstate(g))
next(g, None)
print("结束后:", inspect.getgeneratorstate(g))
```

输出：

```text
创建后: GEN_CREATED
运行中: GEN_RUNNING
暂停中: GEN_SUSPENDED
结束后: GEN_CLOSED
```

### 双向通信：`send`、`throw` 与 `close`

PEP 342 将 `yield` 定义为双向表达式 `received = yield produced`，使生成器具备三个控制方法：

1. **`gen.send(value)`**：将 `value` 作为当前暂停处 `yield` 表达式的求值结果传回生成器内部，并推进到下一个 `yield`。处于 `GEN_CREATED` 状态的生成器尚未停在任何 `yield` 处，因此**首次唤醒必须调用 `next(gen)` 或 `gen.send(None)`**（称为预激），直接发送非 `None` 值会抛出 `TypeError`。
2. **`gen.throw(exc)`**：在当前暂停的 `yield` 处抛出异常实例 `exc`（Python 3.12 起弃用三参数形式 `throw(type, val, tb)`）。若生成器内部捕获了异常并继续执行到下一个 `yield`，产出的值作为 `throw()` 的返回值；若未捕获，异常向外传播且生成器进入 `GEN_CLOSED`。
3. **`gen.close()`**：在暂停的 `yield` 处注入 `GeneratorExit`（直接继承自 `BaseException` 而非 `Exception`），触发生成器的 `finally` 或 `with` 清理逻辑。

```python
class ResetSignal(Exception):
    pass


def running_accumulator(initial: int = 0):
    total = initial
    try:
        while True:
            try:
                delta = yield total
                if delta is not None:
                    total += delta
            except ResetSignal:
                total = 0
    finally:
        print("accumulator closed")


acc = running_accumulator(10)
print(next(acc))                # 预激，产出初始值 10
print(acc.send(5))              # 注入 5 -> 15
print(acc.send(20))             # 注入 20 -> 35
print(acc.throw(ResetSignal())) # 注入重置信号 -> 0
acc.close()                     # 触发 GeneratorExit，执行 finally
```

输出：

```text
10
15
35
0
accumulator closed
```

> 不要在生成器内部捕获 `GeneratorExit` 后再次执行 `yield`。一旦拦截了 `GeneratorExit` 并继续产出值，解释器会立即抛出 `RuntimeError: generator ignored GeneratorExit`。清理逻辑应放在 `try ... finally` 或 `with` 块中。

### `yield from` 子生成器委托

如果用普通循环 `for item in subgen: yield item` 包装另一个生成器，只能单向转发产出值，无法把调用方的 `send()`、`throw()` 和 `close()` 传递给内层子生成器。PEP 380 引入的 `result = yield from subgen` 解决了这个问题：

- **双向透传**：外部对委派生成器调用的 `next()`、`send()`、`throw()` 和 `close()`，由解释器直接转发给底层子生成器，委派生成器自身在此期间保持挂起。
- **获取子生成器返回值**：子生成器执行 `return final_val` 时，解释器抛出 `StopIteration(final_val)`；`yield from` 自动捕获该异常，将 `exc.value` 作为整个 `yield from` 表达式的求值结果赋给左侧变量。

```python
def sub_averager():
    total = 0.0
    count = 0
    while True:
        val = yield
        if val is None:
            break
        total += val
        count += 1
    return total / count if count else 0.0


def delegating_collector(results: dict[str, float], key: str):
    results[key] = yield from sub_averager()


report: dict[str, float] = {}
pipe = delegating_collector(report, "latency_ms")
next(pipe)        # 预激，直达 sub_averager 的 yield
pipe.send(12.0)
pipe.send(18.0)
try:
    pipe.send(None)  # 触发 sub_averager 返回 15.0
except StopIteration:
    pass

print(report)
```

输出：

```text
{'latency_ms': 15.0}
```

对于单向遍历，`yield from` 同样适合递归展平嵌套结构：

```python
from collections.abc import Iterable


def flatten(items: Iterable):
    for item in items:
        if isinstance(item, Iterable) and not isinstance(item, (str, bytes)):
            yield from flatten(item)
        else:
            yield item


print(list(flatten([1, [2, (3, 4)], "ab"])))
```

输出：

```text
[1, 2, 3, 4, 'ab']
```

### 用生成器构建 `O(1)` 内存的流式管道

把解析、过滤和转换写成串联的生成器函数或生成器表达式，每一级只在下游请求下一项时处理单条数据。即便输入是几十 GB 的日志文件，整个管道的内存占用也能保持在 `O(1)` 级别：

```python
from collections.abc import Iterable, Iterator


def parse_log_lines(lines: Iterable[str]) -> Iterator[tuple[str, int]]:
    for line in lines:
        status, latency = line.strip().split()
        yield status, int(latency)


def filter_error_latencies(records: Iterable[tuple[str, int]]) -> Iterator[int]:
    return (latency for status, latency in records if status.startswith("5"))


raw_stream = [
    "200 15",
    "502 120",
    "200 8",
    "503 240",
    "404 12",
]

# 仅组装惰性管道，此时尚未切分任何字符串
pipeline = filter_error_latencies(parse_log_lines(raw_stream))
# 终端消费：sum() 逐项拉取并聚合
print(sum(pipeline))
```

输出：

```text
360
```

## 上下文管理器与退出路径 { #with }

进入 `with` 语句时获取资源或设置状态，离开时确定性地执行退出逻辑。发生异常时，`__exit__` 返回真值才会抑制异常；大多数清理型管理器应返回假值（或不写返回值），让异常继续向上传播。

### `with` 语句的生命周期

文件句柄、网络套接字、线程锁或临时配置修改都需要及时释放，不能指望垃圾回收时的 `__del__`（存在循环引用或在 PyPy 等非引用计数实现下，析构时机不可控）。上下文管理协议（PEP 343）将资源的获取与释放绑定到对象自身的 `__enter__` 和 `__exit__` 方法中。

执行 `with expr as var:` 时的精确步骤如下：

1. 求值 `expr`，得到上下文管理器对象 `mgr`。
2. 查找并暂存 `mgr.__exit__`。
3. 调用 `value = mgr.__enter__()` 完成资源准备。
4. 如果存在 `as var` 子句，将 `__enter__()` 的返回值 `value`（未必是 `mgr` 自身）绑定到 `var`。
5. 执行 `with` 语句体。
6. 无论第 5 步是正常结束、中途 `return`/`break`，还是抛出异常，调用 `mgr.__exit__(exc_type, exc_val, exc_tb)`。

```python
class TempConfigPatch:
    """进入时临时覆盖配置字典，退出时恢复原值。"""

    def __init__(self, config: dict[str, str], **overrides: str) -> None:
        self._config = config
        self._overrides = overrides
        self._backup: dict[str, str | None] = {}

    def __enter__(self) -> dict[str, str]:
        for key, value in self._overrides.items():
            self._backup[key] = self._config.get(key)
            self._config[key] = value
        return self._config

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        for key, old_value in self._backup.items():
            if old_value is None:
                self._config.pop(key, None)
            else:
                self._config[key] = old_value
        return False


app_cfg = {"ENV": "prod", "LOG_LEVEL": "INFO"}
with TempConfigPatch(app_cfg, LOG_LEVEL="DEBUG", TRACE="1") as active:
    print("块内:", active)
print("块外:", app_cfg)
```

输出：

```text
块内: {'ENV': 'prod', 'LOG_LEVEL': 'DEBUG', 'TRACE': '1'}
块外: {'ENV': 'prod', 'LOG_LEVEL': 'INFO'}
```

### `__exit__` 的异常参数与抑制机制

`__exit__(self, exc_type, exc_val, exc_tb)` 接收的三个参数与 `sys.exc_info()` 一致，其返回值真假决定异常是否被吞掉：

| 离开 `with` 块的方式 | `exc_type` | `exc_val` | `exc_tb` | `__exit__` 返回值的作用 |
| :--- | :--- | :--- | :--- | :--- |
| 正常结束（或 `return`/`break`/`continue`） | `None` | `None` | `None` | 忽略返回值，继续后续流程 |
| 块内抛出异常 `e` | `type(e)` | `e` | `<traceback>` | 返回真值则抑制该异常，从 `with` 之后继续执行；返回假值（`False` 或 `None`）则继续向外传播异常 |

```python
class SwallowZeroDivision:
    def __init__(self) -> None:
        self.intercepted: Exception | None = None

    def __enter__(self) -> "SwallowZeroDivision":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        if exc_type is not None and issubclass(exc_type, ZeroDivisionError):
            self.intercepted = exc_val
            return True   # 显式抑制 ZeroDivisionError
        return False      # 其他异常继续向外抛出


guard = SwallowZeroDivision()
with guard:
    _ = 100 / 0

print("已拦截:", type(guard.intercepted).__name__, guard.intercepted)
```

输出：

```text
已拦截: ZeroDivisionError division by zero
```

若 `__exit__` 不写 `return` 语句，默认返回 `None`（布尔值为假），即默认不会吞掉异常。

### 多上下文管理器与 LIFO 退出顺序

Python 3.10+ 支持用圆括号将多个上下文管理器分多行书写，无需使用反斜杠 `\` 续行。多个管理器等价于由外到内嵌套：`__enter__` 按书写顺序正序执行，`__exit__` 按后进先出（LIFO）逆序执行。

```python
import io

with (
    io.StringIO("line1\nline2") as src,
    io.StringIO() as dst,
):
    for line in src:
        dst.write(line.upper())
    output = dst.getvalue()

print(repr(output), src.closed, dst.closed)
```

输出：

```text
'LINE1\nLINE2' True True
```

### `contextlib` 常用工具

标准库 `contextlib` 覆盖了大多数不需要手写完整类的场景：

- **`@contextlib.contextmanager`**：将只含一次 `yield` 的生成器函数转为上下文管理器。`yield` 之前相当于 `__enter__`，`yield` 产出的值赋给 `as` 目标，`yield` 之后相当于 `__exit__`。当 `with` 块内发生异常时，装饰器会通过 `gen.throw(exc)` 在 `yield` 处抛出该异常，因此**清理代码必须放进 `try ... finally`**，否则异常发生时会跳过 `yield` 后面的收尾逻辑。
- **`contextlib.suppress(*exceptions)`**：显式忽略指定异常，比手写 `try ... except SomeError: pass` 更直观。
- **`contextlib.closing(thing)`**：为只提供 `.close()` 方法但未实现上下文协议的对象补齐退出清理。
- **`contextlib.ExitStack`**：维护一个 LIFO 清理栈，用于在运行期动态进入不确定数量的上下文管理器（如批量打开配置文件列表），或通过 `stack.callback(fn, *args)` 注册清理回调。

```python
from contextlib import ExitStack, contextmanager, suppress
import io


@contextmanager
def tag_wrapper(name: str, buf: list[str]):
    buf.append(f"<{name}>")
    try:
        yield buf
    finally:
        buf.append(f"</{name}>")


events: list[str] = []
with suppress(ValueError):
    with tag_wrapper("tx", events):
        events.append("working")
        raise ValueError("abort")

print("events:", events)

streams_data = ["alpha", "beta", "gamma"]
with ExitStack() as stack:
    buffers = [stack.enter_context(io.StringIO(text)) for text in streams_data]
    stack.callback(events.append, "all_closed")
    combined = "-".join(b.read() for b in buffers)

print("combined:", combined, "all_closed:", all(b.closed for b in buffers))
print("last event:", events[-1])
```

输出：

```text
events: ['<tx>', 'working', '</tx>']
combined: alpha-beta-gamma all_closed: True
last event: all_closed
```

## 异步迭代与异步上下文 { #async-await }

当获取下一项或进入/退出资源本身需要等待异步 I/O 时，使用对应的异步协议：`async for` 与 `async with`。普通生成器写在 `async def` 里并不会自动让出事件循环控制权。

### 生成器、原生协程与异步生成器

Python 3.5（PEP 492）引入 `async def` 与 `await`，将原生协程与数据流生成器在语法和类型上彻底分开（早期的 `@asyncio.coroutine` 已在 Python 3.11 移除，底层仅保留 `@types.coroutine` 供框架使用）。虽然三者在底层都复用堆上栈帧挂起与恢复的机制，但协议完全不同：

| 对比维度 | 生成器（`def` + `yield`） | 原生协程（`async def`） | 异步生成器（`async def` + `yield`） |
| :--- | :--- | :--- | :--- |
| 代码标志 | `CO_GENERATOR` | `CO_COROUTINE` | `CO_ASYNC_GENERATOR` |
| 核心协议 | `Iterator`（`__iter__` + `__next__`） | `Awaitable` / `Coroutine`（`__await__`） | `AsyncIterator`（`__aiter__` + `__anext__`） |
| 栈帧属性 | `gi_frame` | `cr_frame` | `ag_frame` |
| 消费方式 | `for` / `next(gen)` | `await coro` | `async for` / `await anext(agen)` |

### 可等待对象协议与 `await` 暂停点

凡是实现了 `__await__(self)` 并返回迭代器的对象都满足 `collections.abc.Awaitable` 协议，可以跟在 `await` 后。日常异步编程中常见的可等待对象包括：

1. **原生协程（`Coroutine`）**：调用 `async def` 函数得到。仅 `await coro` 会在当前协程内串行等待它完成，不会并发调度。
2. **任务（`asyncio.Task`）**：通过 `asyncio.create_task()` 或 Python 3.11+ `asyncio.TaskGroup.create_task()` 创建，会立即注册到事件循环与其他任务并发运行。
3. **期物（`asyncio.Future`）**：表示未来将产生结果或异常的底层占位对象（`Task` 是其子类）。
4. **自定义 `Awaitable`**：自行实现 `__await__` 方法的类。

```python
import asyncio
from collections.abc import Awaitable


class ImmediateDouble:
    def __init__(self, value: int) -> None:
        self.value = value

    def __await__(self):
        yield  # 向事件循环让出一次控制权
        return self.value * 2


async def run_awaitable() -> None:
    obj = ImmediateDouble(21)
    print(isinstance(obj, Awaitable), await obj)


asyncio.run(run_awaitable())
```

输出：

```text
True 42
```

在单线程事件循环的协作式多任务模型中，`await`、`async for` 和 `async with` 是协程唯一能主动让出 CPU 的挂起点。如果在 `async def` 中调用 `time.sleep()` 或同步网络库，会直接阻塞整个事件循环；这类阻塞调用应换成异步库，或通过 `await asyncio.to_thread(blocking_fn)` 交给工作线程执行。

### 异步迭代协议：`async for`、`aiter` 与 `anext`

当每次推进元素都需要 `await`（如异步数据库游标或 WebSocket 消息流）时，使用异步迭代协议：

- **异步可迭代对象（`AsyncIterable`）**：实现同步方法 `__aiter__(self)`，直接返回异步迭代器对象（注意：`__aiter__` 不能写成 `async def`）。
- **异步迭代器（`AsyncIterator`）**：同时实现 `__aiter__(self)`（返回 `self`）和 `async def __anext__(self)`，元素耗尽时抛出 `StopAsyncIteration`。
- Python 3.10+ 提供内置函数 `aiter()` 与 `anext(async_it, default)`，与同步版的 `iter()`/`next()` 一一对应。

```python
import asyncio


class AsyncCountdown:
    def __init__(self, start: int) -> None:
        self.current = start

    def __aiter__(self) -> "AsyncCountdown":
        return self

    async def __anext__(self) -> int:
        if self.current <= 0:
            raise StopAsyncIteration
        await asyncio.sleep(0)
        value = self.current
        self.current -= 1
        return value


async def main() -> None:
    it = aiter(AsyncCountdown(2))
    print(await anext(it), await anext(it), await anext(it, -1))
    values = [n * 10 async for n in AsyncCountdown(3)]
    print(values)


asyncio.run(main())
```

输出：

```text
2 1 -1
[30, 20, 10]
```

如果使用 `async def` + `yield` 编写了持有资源的异步生成器，且调用方可能中途 `break` 提前退出，建议用 Python 3.10+ 的 `contextlib.aclosing(agen)` 包裹，确保离开作用域时及时调用 `await agen.aclose()` 触发内部 `finally` 清理。

### 异步上下文管理协议：`async with` 与 `asynccontextmanager`

当资源的建立和释放本身需要异步 I/O（如异步连接池或数据库事务的 `BEGIN`/`COMMIT`/`ROLLBACK`）时，可实现 `async def __aenter__(self)` 与 `async def __aexit__(self, exc_type, exc_val, exc_tb)`，或直接使用 `@contextlib.asynccontextmanager` 与 `contextlib.AsyncExitStack`：

```python
import asyncio
from contextlib import asynccontextmanager


@asynccontextmanager
async def async_db_transaction(log: list[str]):
    await asyncio.sleep(0)
    log.append("BEGIN")
    try:
        yield "tx_conn"
    except Exception:
        await asyncio.sleep(0)
        log.append("ROLLBACK")
        raise
    else:
        await asyncio.sleep(0)
        log.append("COMMIT")
    finally:
        log.append("RELEASE")


async def run_transactions() -> None:
    history: list[str] = []
    async with async_db_transaction(history) as conn:
        history.append(f"EXEC:{conn}")

    try:
        async with async_db_transaction(history):
            raise RuntimeError("constraint violation")
    except RuntimeError:
        pass

    print(history)


asyncio.run(run_transactions())
```

输出：

```text
['BEGIN', 'EXEC:tx_conn', 'COMMIT', 'RELEASE', 'BEGIN', 'ROLLBACK', 'RELEASE']
```

## 习题

??? question "习题 1：实现支持重复遍历的惰性滑动窗口容器 `SlidingWindow`"

    编写一个类 `SlidingWindow[T](data: Iterable[T], size: int)`，满足以下要求：

    1. 当 `data` 是可重复遍历的容器（如 `list`、`tuple`）时，`SlidingWindow` 实例也必须支持多次独立遍历，且它自身是 `Iterable` 而不是 `Iterator`。
    2. 每次遍历时惰性产出长度为 `size` 的连续窗口元组，例如输入 `[10, 20, 30, 40]`、`size=3`，产出 `(10, 20, 30)` 和 `(20, 30, 40)`。
    3. 当元素总数小于 `size` 时不产出任何元素；若 `size <= 0`，初始化时抛出 `ValueError`。

    ??? note "参考解答"

        把 `__iter__` 实现为生成器函数即可天然实现容器与游标分离：每次调用 `iter(window)` 都会返回一个新的生成器对象。内部使用 `collections.deque(maxlen=size)` 可以在 `O(1)` 时间内滑动窗口，不需要复制整个输入序列。

        ```python
        from collections import deque
        from collections.abc import Iterable, Iterator


        class SlidingWindow[T]:
            def __init__(self, data: Iterable[T], size: int) -> None:
                if size <= 0:
                    raise ValueError("size must be positive")
                self._data = data
                self._size = size

            def __iter__(self) -> Iterator[tuple[T, ...]]:
                it = iter(self._data)
                window: deque[T] = deque(maxlen=self._size)
                for _ in range(self._size):
                    try:
                        window.append(next(it))
                    except StopIteration:
                        return
                yield tuple(window)
                for item in it:
                    window.append(item)
                    yield tuple(window)


        sw = SlidingWindow([10, 20, 30, 40], size=3)
        print(isinstance(sw, Iterable), isinstance(sw, Iterator))
        print(list(sw))
        print(list(sw))
        print(list(SlidingWindow([1, 2], size=5)))
        ```

        输出：

        ```text
        True False
        [(10, 20, 30), (20, 30, 40)]
        [(10, 20, 30), (20, 30, 40)]
        []
        ```

??? question "习题 2：用 `yield from` 组合子生成器收集定长批次"

    编写两个配合使用的生成器函数：

    1. 子生成器 `chunk_collector(size: int)`：通过 `item = yield` 接收外部 `send()` 传入的整数。攒满 `size` 个整数或收到 `None`（冲刷信号）时，用 `return tuple(buf)` 返回当前批次并结束。
    2. 委派生成器 `batch_router(size: int, output: list[tuple[int, ...]])`：在循环中通过 `batch = yield from chunk_collector(size)` 转发数据，并将子生成器返回的非空批次追加到 `output`。

    ??? note "参考解答"

        `yield from` 会把调用方的 `send()` 直接转发给 `chunk_collector`，并在子生成器执行 `return` 时自动捕获 `StopIteration.value` 赋给 `batch`。

        ```python
        from collections.abc import Generator


        def chunk_collector(size: int) -> Generator[None, int | None, tuple[int, ...]]:
            buf: list[int] = []
            while len(buf) < size:
                item = yield
                if item is None:
                    break
                buf.append(item)
            return tuple(buf)


        def batch_router(
            size: int, output: list[tuple[int, ...]]
        ) -> Generator[None, int | None, None]:
            while True:
                batch = yield from chunk_collector(size)
                if batch:
                    output.append(batch)


        collected: list[tuple[int, ...]] = []
        router = batch_router(3, collected)
        next(router)

        for num in [1, 2, 3, 4, 5]:
            router.send(num)
        router.send(None)
        router.close()

        print(collected)
        ```

        输出：

        ```text
        [(1, 2, 3), (4, 5)]
        ```

??? question "习题 3：用 `@contextmanager` 实现多字典事务回滚管理器"

    编写一个上下文管理器 `atomic_dict_update(*dicts)`：

    1. 接收任意数量的字典对象，并在 `as` 子句中返回这些字典元组。
    2. 若 `with` 代码块正常结束，保留所有原地修改。
    3. 若块内抛出 `Exception`，将所有传入字典原地恢复到进入前的快照状态，并继续向外抛出原异常。

    ??? note "参考解答"

        进入时为每个字典保留浅拷贝快照；`try ... except Exception:` 捕获到异常后，依次 `clear()` 并 `update()` 还原原字典内容，再通过裸 `raise` 重抛原异常。

        ```python
        from contextlib import contextmanager
        from typing import Any


        @contextmanager
        def atomic_dict_update(*dicts: dict[Any, Any]):
            snapshots = [d.copy() for d in dicts]
            try:
                yield dicts
            except Exception:
                for target, snap in zip(dicts, snapshots, strict=True):
                    target.clear()
                    target.update(snap)
                raise


        user_db = {"alice": 100}
        audit_db = {"tx_count": 1}

        try:
            with atomic_dict_update(user_db, audit_db) as (u, a):
                u["alice"] -= 50
                a["tx_count"] += 1
                raise RuntimeError("network timeout")
        except RuntimeError as exc:
            print("捕获异常:", exc)

        print("回滚后:", user_db, audit_db)

        with atomic_dict_update(user_db, audit_db) as (u, a):
            u["alice"] -= 50
            a["tx_count"] += 1

        print("提交后:", user_db, audit_db)
        ```

        输出：

        ```text
        捕获异常: network timeout
        回滚后: {'alice': 100} {'tx_count': 1}
        提交后: {'alice': 50} {'tx_count': 2}
        ```

## 参考资料

- [Python 官方文档 — 迭代器类型与上下文管理器类型](https://docs.python.org/3/library/stdtypes.html#iterator-types)
- [Python 官方文档 — `itertools` 为高效循环创建迭代器的函数](https://docs.python.org/3/library/itertools.html)
- [Python 官方文档 — `contextlib` 上下文管理工具](https://docs.python.org/3/library/contextlib.html)
- [PEP 342 — Coroutines via Enhanced Generators](https://peps.python.org/pep-0342/)
- [PEP 380 — Syntax for Delegating to a Subgenerator (`yield from`)](https://peps.python.org/pep-0380/)
- [PEP 492 — Coroutines with `async` and `await` syntax](https://peps.python.org/pep-0492/)
