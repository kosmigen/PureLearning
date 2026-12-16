# Python 与 CPython

Python 语言规范约定程序应当表现出什么语义，CPython 则是实现这套规范的参考解释器。本文梳理语言规范与运行时实现的边界、性能实验的环境记录与基准方法，并给出本栏目各底层专题的排查索引。示例基于 CPython 3.14（主要机制对照 Python 3.12–3.14）。

## 语言规范与实现细节

阅读运行时与性能相关文档时，需要先分清哪些行为由 Python 语言本身保证，哪些只是某个解释器版本的实现细节：

| 归属层次 | 典型行为 | 工程处理原则 |
| :--- | :--- | :--- |
| **Python 语言规范** | `==` 与 `is` 的语义区别、词法作用域判定、异常传播规则、迭代器与上下文管理协议 | 业务逻辑可以直接依赖，跨解释器与版本保持兼容 |
| **CPython 实现细节** | 小整数池与字符串驻留范围、某行代码编译出几条字节码、对象浅层字节数、引用计数何时归零、循环 GC 代数与默认阈值、GIL 与实验性 JIT 构建选项 | 只能用于性能分析与排障，不应写成业务逻辑前提 |

在同一个 Python 语法版本下，不同解释器或构建变体的运行时表现也可能差异显著：

- **标准 CPython**：带 GIL 的默认构建，采用引用计数加分代循环回收、PEP 659 自适应特化解释器（3.11+）以及可选的实验性 Tier 2 JIT（3.13+）。
- **自由线程 CPython（`3.13t` / `3.14t`）**：按 PEP 703 禁用全局解释器锁（`Py_GIL_DISABLED`），改用 `mimalloc`、偏置引用计数与按对象细粒度锁支持多核并行。
- **PyPy 等替代实现**：采用追踪 JIT 与纯追踪式垃圾回收，没有确定性的引用计数即时销毁行为，对象的释放时机和内存占用曲线与 CPython 不同。

## 记录实验环境

不同机器架构、解释器版本和编译选项会直接影响字节码、对象大小与基准耗时。开展任何对比测量前，先把运行环境信息输出并随结果一起保存：

```python
import platform
import struct
import sys
import sysconfig

print("实现与版本:", platform.python_implementation(), platform.python_version())
print("CPU 架构  :", platform.machine(), f"({struct.calcsize('P') * 8}-bit)")
print("自由线程构建:", bool(sysconfig.get_config_var("Py_GIL_DISABLED")))

gil = getattr(sys, "_is_gil_enabled", None)
print("当前 GIL  :", gil() if callable(gil) else "无此探测接口")

jit = getattr(sys, "_jit", None)
print("JIT 已启用:", jit.is_enabled() if jit is not None else "无此探测接口")
```

这段脚本不预设固定输出。版本较早的解释器缺少 `_is_gil_enabled` 或 `_jit` 接口，不能直接解读为对应功能处于关闭状态。在自由线程构建中，导入尚未声明支持无 GIL 的原生 C 扩展时，运行时可能会动态重新启用 GIL，因此涉及第三方扩展的测试应在导入扩展之后再复核一次状态。

## 先验证结果，再测量时间

性能对比容易犯两类错误：一是改写后的实现结果并不等价，二是把一次性预处理成本与单次查询成本混为一谈。

以“把列表换成集合做成员检查是否更快”为例，至少存在三种需要分开衡量的工作：直接在列表中线性查找、每次重新建集合后再查找、复用已经建好的集合索引。

```python
from timeit import repeat

items = list(range(10_000))
queries = [0, 4999, 9999, -1] * 10
index = set(items)


def query(data):
    return [q in data for q in queries]


baseline = query(items)
cases = {
    "列表线性查找": lambda: query(items),
    "现建集合再查": lambda: query(set(items)),
    "查询已有索引": lambda: query(index),
}

for name, run in cases.items():
    matched = run() == baseline
    samples = repeat(run, number=10, repeat=5)
    ms_per_run = [round(t * 1000 / 10, 4) for t in samples]
    print(f"{name} | 结果一致={matched} | 单次耗时(ms)={ms_per_run}")
```

每一行打印 5 组重复测量的结果，单位为一次完整查询任务的毫秒数。这里同时核对了输出与基线一致，再比较时间分布（通常重点关注中位数或最小值，减少后台调度噪声干扰）。

如果把 `queries` 改为 `[0]`（单次查询且首个元素即命中），“列表线性查找”耗时最低，因为建立 `set(items)` 本身需要遍历全部元素做哈希，耗时为 `O(N)`；如果查询数量增加、频繁查找不存在的元素，或者索引能跨多次请求复用，“查询已有索引”就会呈现数量级优势。选哪种结构取决于查询规模、命中分布以及索引生命周期。

## 先剖析热点，再决定优化层次

定位慢程序时，通常按收益从高到低的顺序逐层检查：

1. **算法复杂度与数据结构**：消除嵌套扫描、`O(N^2)` 拼接或无索引查找，往往能带来数量级改善。
2. **内存分配与数据布局**：减少冗余对象创建、深拷贝与跨层序列化，使用紧凑容器降低缓存未命中。
3. **I/O 与并发模型**：将串行网络/数据库请求改为批量查询、异步 I/O，或对 CPU 密集任务采用多进程/自由线程并行。
4. **解释器热点与原生扩展**：在确认核心计算纯属 CPU 瓶颈后，再针对热点函数做局部变量绑定、利用特化/JIT 或迁移到 C/Rust 扩展。

端到端加速上限受 **Amdahl 定律** 制约：如果一个接口 80% 的时间花在数据库或网络等待上，即使把剩下 20% 的纯 Python 代码提速 100 倍，整体耗时也最多减少不到 20%。还不清楚时间花在哪里时，先用[性能分析工具](../03-engineering/09-debugging-and-profiling.md)获取调用次数与累计耗时，再把原程序、测试样本与结果校验保留在一起做同口径复测。

## 根据现象选择检查层次

下表将日常排查中常见的运行时与性能现象映射到对应的底层专题：

| 发现的现象 | 可先验证的猜想 | 对应专题 |
| :--- | :--- | :--- |
| 输入扩大十倍，耗时增加近百倍 | 存在重复线性扫描、嵌套遍历或低效数据布局 | [算法与数据布局](05-complexity-and-data-layout.md) |
| 重复请求后内存或对象数持续增长 | 缓存、闭包、回调或引用环仍然持有强引用 | [内存与循环回收](02-memory-and-gc.md) |
| 增加线程数后 CPU 吞吐没有提升 | 主要耗时在 Python 字节码计算或 GIL/锁竞争 | [GIL 与并行](03-gil-and-free-threading.md) |
| 想弄清某一行代码如何解析和执行 | 源码的语法结构、求值次序与编译产物 | [语法树](syntax-tree.md) · [字节码](01-bytecode-and-vm.md) |
| 运行一段时间后单次耗时发生变化 | 预热、内联缓存、自适应特化或 Tier 2 优化 | [特化与 JIT](04-jit-and-tier2-optimizer.md) |
| 已定位到一段稳定的纯计算热点 | 批量迁移到原生代码后能否摊薄边界转换成本 | [原生扩展](06-native-extensions-and-pyo3.md) |

## 习题

??? question "习题 1：采集当前运行时的环境档案"

    编写一个仅依赖标准库的函数 `collect_runtime_profile()`，返回包含以下字段的字典并逐行打印：解释器实现名称（`sys.implementation.name`）、Python 版本号、指针位宽（32 位或 64 位）、当前是否启用了 GIL（兼容 Python 3.13+ 的 `sys._is_gil_enabled()`），以及整数 `0`、空列表 `[]`、空字典 `{}` 的浅层字节数（`sys.getsizeof`）。

    ??? note "参考解答"

        不同版本和构建变体（标准 CPython、自由线程 `3.14t`、PyPy）的底层行为差异较大，性能实验开始前应把运行时特征写入日志：

        ```python
        import platform
        import struct
        import sys


        def collect_runtime_profile() -> dict[str, object]:
            gil_checker = getattr(sys, "_is_gil_enabled", None)
            gil_enabled = gil_checker() if callable(gil_checker) else True
            return {
                "implementation": sys.implementation.name,
                "python_version": platform.python_version(),
                "pointer_bits": struct.calcsize("P") * 8,
                "gil_enabled": gil_enabled,
                "sizeof_int_0": sys.getsizeof(0),
                "sizeof_empty_list": sys.getsizeof([]),
                "sizeof_empty_dict": sys.getsizeof({}),
            }


        profile = collect_runtime_profile()
        for key, value in profile.items():
            print(f"{key:<20}: {value}")
        ```

        在 64 位 CPython 3.14 标准构建下，`pointer_bits` 为 `64`，`gil_enabled` 为 `True`，`0`、`[]`、`{}` 的浅层字节数分别为 `28`、`56`、`64`。

??? question "习题 2：对比线性查找与哈希查找的复杂度和建表权衡"

    在 `50,000` 个用户 ID 中批量检查 `2,000` 个位于尾部区域的待测 ID 是否命中：

    1. 编写代码对比方案 A（直接在 `list` 上执行 `q in valid_list`）与方案 B（先转成 `set` 再执行 `q in valid_set`）的耗时与结果一致性；
    2. 如果把待测 ID 缩减为只有 1 个（且大概率不在列表末尾），结论会怎么变化？为什么？

    ??? note "参考解答"

        批量查询时，方案 A 的时间复杂度为 `O(N * M)`，方案 B 建表加查询合计为 `O(N + M)`，两者耗时相差数十到上百倍：

        ```python
        import time

        valid_list = list(range(50_000))
        queries = list(range(48_000, 50_000))

        t0 = time.perf_counter()
        hits_list = [q for q in queries if q in valid_list]
        t_list = time.perf_counter() - t0

        t1 = time.perf_counter()
        valid_set = set(valid_list)
        hits_set = [q for q in queries if q in valid_set]
        t_set = time.perf_counter() - t1

        print(f"结果一致: {hits_list == hits_set}")
        print(
            f"list 扫描: {t_list * 1000:.2f} ms | "
            f"set 建表+查询: {t_set * 1000:.2f} ms | "
            f"加速比: {t_list / t_set:.1f}x"
        )
        ```

        当待测 ID 只有 1 个且索引不会被后续复用时，方案 B 仍必须完整扫描全部 `50,000` 个元素并计算哈希来构建 `set`，其常数开销高于一次列表线性扫描，此时直接查 `list` 往往更快。只有当查询次数足够多或集合可以被多次复用时，建表开销才会被有效摊薄。

??? question "习题 3：用 Amdahl 定律评估局部原生重写的收益"

    某个数据处理接口端到端耗时 `120 ms`，经 `cProfile` 分析后拆解如下：数据库查询占 `92 ms`，JSON 序列化占 `18 ms`，业务逻辑纯 Python 计算占 `10 ms`。如果用 Rust 将这 `10 ms` 的纯 Python 计算加速 `100` 倍（降至 `0.1 ms`），整个接口最终耗时与整体加速比分别是多少？据此应优先优化哪一部分？

    ??? note "参考解答"

        按 Amdahl 定律计算总耗时：

        - 优化前总耗时：`92 + 18 + 10 = 120 ms`
        - 计算部分压至 `0.1 ms` 后，总耗时为 `92 + 18 + 0.1 = 110.1 ms`
        - 整体加速比为 `120 / 110.1 ≈ 1.09x`（总耗时仅减少约 8.25%）

        因此不应优先把这 `10 ms` 迁移到原生扩展。真正占据 76.7% 耗时的数据库查询才是首要瓶颈，应先排查 SQL 索引、N+1 查询、连接池等待或结果缓存，待 I/O 瓶颈解决后再重新剖析 CPU 占比。

## 参考资料

- [Python 官方文档：`sys` — 系统相关的参数与函数](https://docs.python.org/3/library/sys.html)
- [Python 官方文档：`sysconfig` — 访问 Python 配置信息](https://docs.python.org/3/library/sysconfig.html)
- [Python 官方文档：`timeit` — 测量小段代码执行时间](https://docs.python.org/3/library/timeit.html)
- [PEP 703 — Making the Global Interpreter Lock Optional in CPython](https://peps.python.org/pep-0703/)
