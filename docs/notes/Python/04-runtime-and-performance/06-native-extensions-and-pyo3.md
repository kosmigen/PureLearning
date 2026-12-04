# 原生扩展、FFI 与 Rust/PyO3 加速

当你已经用完了前几篇的全部高杠杆纯 Python 优化手段——选对了 `O(n)` 算法、消除隐式拷贝、用 `__slots__` 与 `memoryview` 整理了内存布局、把循环尽量推入了内置函数——但 Profiler 依然明明白白地告诉你：**某段密集的二进制协议解析、加密压缩、文本分词、图搜索或数值仿真循环占用了 80% 以上的 CPU**，此时就来到了性能优化五级阶梯的终极台阶：**将核心计算内核下沉为原生扩展（Native Extension）**。

今天的 Python 工业界（Pydantic v2、Ruff、uv、Polars、Cryptography、Tokenizers）已经用脚投票给出了答案：**“Python 做胶水与编排 + Rust (PyO3 + maturin) 做核心计算内核”**正在迅速取代手写 C-API，成为现代高性能 Python 工程的黄金组合。

---

## 何时才应该走出纯 Python？Amdahl 定律与 FFI 边界开销

引入原生扩展并不是免费的：它会增加编译工具链、跨平台打包（wheel）、调试与团队双语维护成本。在动手之前，必须先通过两道工程门槛检验：

### 1. Amdahl 定律门槛：热点占比是否足够大？

设整个请求或批处理任务中，能被下沉到原生扩展的部分占总耗时的比例为 `p`，原生重写后的局部加速比为 `s`，则系统端到端总加速比为：

```text
Total_Speedup = 1 / ((1 - p) + p / s)
```

- 若热点只占 `p = 20%`，即使原生代码快到无限倍（`s → ∞`），整条链路最多也只提速 `1 / 0.8 = 1.25x`——完全不值当！
- 只有当 Profiler（`cProfile` / `py-spy` / `scalene`）确凿表明纯计算热点占比达到 **`p >= 60% ~ 80%`** 且无法通过现有 C/Rust 生态库（NumPy、Polars、orjson、DuckDB）直接替代时，自研原生扩展才具备高投资回报。

### 2. FFI 边界调用开销（Boundary Crossing Overhead）

每次 Python 代码跨过 FFI（Foreign Function Interface）边界调用一次 C 或 Rust 函数，运行时都必须支付一笔固定“过路费”：

1. 校验 Python 参数个数与类型；
2. 将 `PyObject *` 拆箱（Unbox）为 C/Rust 原生机器类型（如 `i64`、`f64`、裸指针）；
3. 执行 C ABI 函数调用与栈帧切换（若需释放 GIL 还涉及原子操作或互斥锁）；
4. 把原生返回值重新装箱（Box）为堆上的 `PyObject *` 并递增引用计数、检查异常状态。

如果原生函数内部只做一次两数相加或单元素绝对值，**FFI 封送/拆封耗时本身就比计算逻辑慢几十倍**！

```mermaid
flowchart LR
    subgraph Bad["反模式：细粒度高频跨界（总耗时被 FFI 过路费吞噬）"]
        P1["Python for 循环 100 万次"] -->|"每次调用都做拆箱/装箱\n100 万次 FFI 跨界"| N1["Native add(a, b)\n计算仅 1 ns"]
    end
    subgraph Good["正确模式：粗粒度批量处理（单次跨界 + 零拷贝缓冲）"]
        P2["Python 传入整块连续缓冲\n(bytes / memoryview / array)"] -->|"仅 1 次 FFI 跨界"| N2["Native 内核释放 GIL\nSIMD + Rayon 多核跑完 100 万次"]
    end
```

下面用标准库 `ctypes` 实测一个直观对照：在 Python 循环里反复调用 10 万次 C 函数 `libc.abs(x)`（细粒度高频跨界），对比直接用纯 Python `abs()` 与一次性把整块缓冲交给 C 的 `libc.memcmp()`（粗粒度单次跨界）：

```python
import ctypes
import timeit

# 加载当前进程的标准 C 运行时库（macOS/Linux 通用，Windows 使用 msvcrt）
try:
    libc = ctypes.CDLL(None)
    _ = libc.abs
except (OSError, AttributeError):
    libc = ctypes.cdll.msvcrt  # type: ignore[attr-defined]

libc.abs.argtypes = [ctypes.c_int]
libc.abs.restype = ctypes.c_int
libc.memcmp.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
libc.memcmp.restype = ctypes.c_int

N = 50_000
nums = [-i for i in range(N)]


def fine_grained_ffi(values: list[int]) -> int:
    c_abs = libc.abs
    total = 0
    for x in values:
        total += c_abs(x)  # 每次迭代都要跨一次 ctypes FFI 边界！
    return total


def pure_python_builtin(values: list[int]) -> int:
    return sum(map(abs, values))


t_ffi_fine = min(timeit.repeat(lambda: fine_grained_ffi(nums), repeat=3, number=1))
t_py_builtin = min(timeit.repeat(lambda: pure_python_builtin(nums), repeat=3, number=1))
assert fine_grained_ffi(nums) == pure_python_builtin(nums)
# 细粒度跨界调用 ctypes 反而比纯 Python 内置慢得多！
assert t_ffi_fine > t_py_builtin

# 反观粗粒度单次跨界：一次性将 1 MB 连续缓冲交给 C 的 memcmp 比较
buf_a = b"A" * 1_000_000
buf_b = b"A" * 999_999 + b"B"
t_coarse_ffi = min(timeit.repeat(lambda: libc.memcmp(buf_a, buf_b, len(buf_a)), repeat=5, number=50))
assert libc.memcmp(buf_a, buf_b, len(buf_a)) < 0

print(
    f"5万次细粒度 ctypes.abs: {t_ffi_fine * 1000:.2f} ms"
    f" | 纯 Python sum(map(abs)): {t_py_builtin * 1000:.2f} ms"
    f"（细粒度 FFI 反而慢 {t_ffi_fine / t_py_builtin:.1f}x）"
)
print(f"50次粗粒度 1MB libc.memcmp 总耗时: {t_coarse_ffi * 1000:.2f} ms")
```

!!! warning "原生扩展设计的黄金法则"

    **永远按“粗粒度批量处理（Batch Processing）”或“长耗时纯计算内核”设计跨语言 API**：把数组、二进制缓冲区、文档批次一次性传过边界，在原生侧连续跑完几万到几百万步计算，再把聚合结果或输出缓冲区一次性交回 Python。

---

## 四大原生加速路线全景对比

选定要把热点下沉到原生层后，Python 生态主要有四条成熟路线：

| 对比维度 | `ctypes`（标准库） | `cffi` | `Cython` | **Rust + `PyO3` + `maturin`（现代首选）** |
| :--- | :--- | :--- | :--- | :--- |
| **定位与形态** | 标准库内置 FFI，运行时动态加载已有 `.so`/`.dylib`/`.dll` | 直接粘贴 C 头文件声明，支持 ABI（动态）与 API（编译）双模式 | Python 超集语言，编译为 C 扩展源码再调用 C 编译器构建 | Rust 语言原生编译为 CPython 扩展模块（`.so`/`.pyd`） |
| **是否需要编译工具链** | **无需**（开箱即用） | ABI 模式无需；API 模式需 C 编译器 | 需要 C/C++ 编译器与构建脚本 | 需要 Rust/Cargo 工具链（`maturin` 自动对接 `pyproject.toml`） |
| **内存与类型安全** | **极低**：运行时无头文件校验，漏写 `argtypes`/`restype` 直接段错误 | **中**：API 模式由 C 编译器校验真实头文件签名 | **中低**：本质编译为 C，仍存在裸指针越界与 `nogil` 下手误触碰 Python 对象的风险 | **极高**：编译期所有权与借用检查彻底消除空指针、悬垂指针、缓冲区溢出与数据竞争 |
| **FFI 调用性能** | 较慢（每次调用走 `libffi` 运行时动态封送） | API 模式快；且**同时原生兼容 CPython 与 PyPy** | **极快**（直接生成 C-API 调用，原生支持 Typed Memoryviews 与 `nogil`） | **极快**（零开销抽象、原生 SIMD、`rayon` 多核并行、支持缓冲协议零拷贝） |
| **现代生态与 Free-Threading** | 仅适合调用现成 C 库 | 广泛用于 `cryptography` 早期版本及 PyPy 兼容库 | 适合渐进式改造历史数值 Python/NumPy 代码（如 SciPy、scikit-learn） | **原生一等公民**：Cargo 丰富 crate、`abi3` 跨版本打包、一行声明支持 **Python 3.13t/3.14t 自由线程** |
| **最佳适用场景** | 轻量级胶水调用操作系统库或第三方现成 C 动态库 | 需要兼容 PyPy 且对接已有 C 头文件库 | 团队只熟悉 Python+NumPy、想渐进加类型提速既有科学计算模块 | **绝大多数全新高性能 Python 扩展与核心基础库的首选** |

```mermaid
flowchart TD
    Q1{"是否只是调用已编译好的\n现成 C 动态库 (.so/.dll)?"}
    Q1 -->|"是，且轻量胶水调用"| CTypes["选用标准库 ctypes\n(牢记显式声明 argtypes/restype)"]
    Q1 -->|"是，但追求安全/高速或需兼容 PyPy"| CFFI["选用 cffi (API 模式)"]
    Q1 -->|"否，需要新写高性能计算内核"| Q2{"是否已有大段 Python/NumPy 数值代码\n只想渐进式加静态类型改造?"}
    Q2 -->|"是"| Cython["选用 Cython\n(cdef + memoryview + nogil)"]
    Q2 -->|"否（新建内核 / 高并发 / 生产级安全）"| Rust["现代首选：Rust + PyO3 + maturin\n(内存安全 + Rayon 多核 + abi3 + Free-Threading)"]
```

---

## 标准库 `ctypes` 实战与安全铁律

当你只需要对接操作系统或第三方提供的现成 C 动态库时，`ctypes` 零依赖、无需任何编译环境，是最轻便的桥梁。

### 实战：类型映射、零拷贝缓冲传递与 C 回调（`qsort`）

下面这段纯标准库脚本在 Python 3.14 上演示了 `ctypes` 的三项核心能力：

1. 显式声明 C 函数签名（`argtypes` / `restype`）；
2. 用 `from_buffer()` 把 Python `bytearray` 与原生 `c_int` 数组**零拷贝**共享给 C 层原地读写；
3. 用 `ctypes.CFUNCTYPE` 将 Python 比较函数封装为 C 函数指针传给标准库 `libc.qsort` 完成原生数组原地排序：

```python
import ctypes
import struct

# 1. 加载标准 C 库
try:
    libc = ctypes.CDLL(None)
    _ = libc.qsort
except (OSError, AttributeError):
    libc = ctypes.cdll.msvcrt  # type: ignore[attr-defined]

# 2. 定义 C 回调函数原型：int cmp(const void *a, const void *b)
CMPFUNC = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_int32),
    ctypes.POINTER(ctypes.c_int32),
)

# 3. 严格声明 libc.qsort 与 libc.memcmp 的参数与返回类型！
libc.qsort.argtypes = [
    ctypes.c_void_p,   # void *base
    ctypes.c_size_t,   # size_t nmemb
    ctypes.c_size_t,   # size_t size
    CMPFUNC,           # int (*compar)(const void *, const void *)
]
libc.qsort.restype = None

libc.memcmp.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
libc.memcmp.restype = ctypes.c_int

# 4. 零拷贝共享 bytearray 底层内存：C 层原地排序直接反映回 Python bytearray！
raw = bytearray(struct.pack("6i", 42, -7, 100, 3, 3, 19))
Int32Array6 = ctypes.c_int32 * 6
c_view = Int32Array6.from_buffer(raw)  # 零拷贝视图！不分配新数组


@CMPFUNC
def cmp_int32(a_ptr, b_ptr) -> int:
    a = a_ptr.contents.value
    b = b_ptr.contents.value
    return (a > b) - (a < b)


libc.qsort(c_view, 6, ctypes.sizeof(ctypes.c_int32), cmp_int32)

sorted_values = list(struct.unpack("6i", raw))
assert sorted_values == [-7, 3, 3, 19, 42, 100]

# 5. 验证零拷贝视图与原始 bytearray 指向同一内存地址
c_view[0] = -999
assert struct.unpack_from("i", raw, 0)[0] == -999
print("ctypes 零拷贝原地 qsort 结果:", sorted_values)
```

### `ctypes` 安全铁律：为什么漏写 `argtypes` / `restype` 会引发致命段错误？

!!! danger "生产事故高发区：64 位指针被截断为 32 位 `c_int`"

    在 `ctypes` 中，如果你没有显式设置 `func.restype`，**默认返回值类型是 32 位有符号整数 `ctypes.c_int`！**

    假设你调用了一个返回 C 字符串或结构体指针的函数（如 `libc.malloc`、`libc.strstr` 或业务 C 库的 `create_handle()`）：

    - 在 64 位 Linux / macOS / Windows 上，真实指针地址是 64 位的（例如 `0x0000_6000_01a4_8000`）；
    - 未声明 `restype = ctypes.c_void_p`（或 `ctypes.c_char_p`）时，`ctypes` 会直接按 `c_int` 截断，**丢弃高 32 位**并按补码符号扩展成错误的 `0x01a4_8000`（甚至负数 `0xffff_ffff_81a4_8000`）；
    - 当你随后把这个截断后的地址传给下一个 C 函数解引用时，进程会瞬间触发 **Segmentation Fault (SIGSEGV)** 崩溃退出！更可怕的是，在低地址偶然未超 32 位范围的测试机上它可能侥幸跑通，上线到高地址内存池才随机爆炸。

同样，漏写 `argtypes` 会让 `ctypes` 按 C 的默认参数提升规则盲猜类型：传入 Python `float` 会直接报错或错走通用整数寄存器而非浮点寄存器（XMM/VFP），传入超 32 位的大整数会被静默截断，传入 `str` 会与 `bytes` 混淆。

**三条不可违背的 `ctypes` 铁律**：

1. **每一个绑定的 C 函数都必须显式声明 `argtypes` 和 `restype`**（无返回值显式写 `restype = None`）；
2. **返回动态分配的指针时优先用 `ctypes.c_void_p`**，不要直接写 `ctypes.c_char_p`（否则 `ctypes` 会自动把它转成 Python `bytes` 并丢掉原始指针地址，导致你无法再把该指针传给 `free()` 造成内存泄漏！）；
3. **回调函数对象（如上面的 `cmp_int32`）必须保持 Python 强引用存活**，直到 C 层彻底不再调用它，否则 GC 回收回调包装器后 C 层再跳进去同样直接段错误。

### `cffi` 与 `Cython` 速览：何时选择它们？

- **`cffi`（C Foreign Function Interface）**：让你直接把真实 C 函数原型贴进 `ffi.cdef("double compute_rms(const double *xs, size_t n);")`。在 API 编译模式下，它把声明交给 C 编译器与真实 `.h` 头文件核对，彻底消灭 `ctypes` 的签名错配风险，且 PyPy 对 `cffi` 做了深度 JIT 内联支持。
- **`Cython`**：适合已有大段纯 Python/NumPy 数值逻辑且团队暂时不打算引入 Rust 的场景。通过 `cdef` 声明静态 C 类型、使用 `const double[::1]`（连续内存视图）以及 `with nogil:` 释放 GIL，往往改动几十行就能提速 `30x ~ 100x`：

```cython
# cython: language_level=3, boundscheck=False, wraparound=False
from libc.math cimport sqrt

def l2_norm_cython(const double[::1] xs) -> double:
    """Typed Memoryview 零拷贝接收 array('d') / memoryview / NumPy 数组，并释放 GIL 计算。"""
    cdef Py_ssize_t i, n = xs.shape[0]
    cdef double acc = 0.0
    with nogil:
        for i in range(n):
            acc += xs[i] * xs[i]
    return sqrt(acc)
```

---

## 现代首选：Rust + PyO3 + maturin 端到端架构实战

相比手写 C 扩展或 Cython，**Rust + PyO3 + maturin** 为 Python 原生扩展带来了降维打击般的工程体验：

- **编译期内存安全**：没有空指针解引用、没有悬垂指针、没有缓冲区溢出、没有 `Py_INCREF`/`Py_DECREF` 漏写导致的引用计数泄漏或崩溃；
- **现代构建一体化**：`maturin` 遵循 PEP 517 标准，直接以 `pyproject.toml` 驱动编译，与 `uv` / `pip` 无缝衔接，本地开发一条 `maturin develop --release` 即可热编译进当前 `.venv`；
- **多核并行与自由线程天然契合**：Rust 的 `Send` / `Sync` 类型系统在编译期就严格约束了哪些数据可以安全跨线程共享——配合 `rayon` 数据并行库和 PyO3 的 GIL 释放机制，写多核并行扩展几乎不可能写出数据竞争 Bug，同时天然适配 **Python 3.13/3.14 Free-Threading**。

### 1. 标准混合工程目录结构

推荐采用 **Python + Rust 混合包布局**（纯 Rust 核心放在 `_core` 子模块，外层 Python 包提供符合人体工程学的公开 API 与 `.pyi` 类型存根）：

```text
fastkernel/
├── pyproject.toml              # PEP 517 构建配置（maturin 后端 + abi3 设置）
├── Cargo.toml                  # Rust 依赖与 cdylib 产物声明
├── src/
│   └── lib.rs                  # PyO3 原生模块实现
└── python/
    └── fastkernel/
        ├── __init__.py         # 重导出 Rust 函数与高层封装
        ├── _core.pyi           # 供 mypy / pyright / IDE 使用的静态类型存根
        └── py.typed            # PEP 561 类型标记文件
```

### 2. `pyproject.toml` 与 `Cargo.toml` 核心配置

```toml
# pyproject.toml
[build-system]
requires = ["maturin>=1.7,<2.0"]
build-backend = "maturin"

[project]
name = "fastkernel"
version = "0.1.0"
description = "High-performance batch math & byte processing kernel powered by Rust/PyO3"
requires-python = ">=3.12"
classifiers = [
    "Programming Language :: Rust",
    "Programming Language :: Python :: Implementation :: CPython",
]

[tool.maturin]
# 混合布局：Python 源码位于 python/，编译后的原生扩展挂载为 fastkernel._core
python-source = "python"
module-name = "fastkernel._core"
# 启用 Limited API (abi3)：一次编译通吃 Python 3.12 / 3.13 / 3.14+！
features = ["pyo3/extension-module", "pyo3/abi3-py312"]
```

```toml
# Cargo.toml
[package]
name = "fastkernel"
version = "0.1.0"
edition = "2024"

[lib]
# cdylib 生成可供 Python 直接 import 的动态共享库（.so / .pyd）
name = "fastkernel_core"
crate-type = ["cdylib"]

[dependencies]
# PyO3 0.26+ 原生支持 Python 3.14、py.detach() 与 #[pymodule(gil_used = false)]
pyo3 = { version = "0.26", features = ["extension-module"] }
rayon = "1.10"

[profile.release]
# 生产发布开启 LTO 与单代码生成单元，压榨最高运行性能
lto = "thin"
codegen-units = 1
```

### 3. `src/lib.rs`：四大核心工程模式全解

下面这份完整、符合现代 PyO3 规范的 `src/lib.rs` 一口气演示了四大工业级核心模式：

1. **`#[pyfunction]` + `PyResult<T>`**：导出高性能批量计算函数，并将 Rust 错误优雅映射为 Python 原生异常（如 `PyValueError`）；
2. **释放 GIL + `rayon` 多核并行**：使用 PyO3 0.26+ 的 **`py.detach(|| { ... })`**（注：PyO3 0.22–0.25 旧版本中该方法名为 `py.allow_threads(|| { ... })`，现已统一更名为 `detach` 以语义化适配自由线程构建）在进入重计算前脱离 Python 运行时状态，让 `rayon` 的 `.par_iter()` 吃满全部物理 CPU 核心，同时不阻塞其他 Python 线程；
3. **缓冲协议零拷贝字节处理**：通过 `PyBuffer<u8>` / `Bound<'_, PyBytes>` 直接借用 Python 传入的 `bytes`、`bytearray`、`memoryview` 或 `array` 底层连续内存切片，全程零拷贝完成批量计算（对接 NumPy 时只需引入 `numpy` crate 的 `PyReadonlyArray1<'py, f64>` 即可拿到 `&[f64]` 零拷贝切片）；
4. **原生支持自由线程 Python 3.13t / 3.14t**：在模块宏上显式声明 **`#[pymodule(gil_used = false)]`**，告诉自由线程解释器“本扩展完全线程安全，加载我时**无需重新激活全局 GIL**”！

```rust
use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rayon::prelude::*;

/// 模式 1 + 模式 2：批量欧氏距离平方和 + 释放 GIL + Rayon 多核并行
///
/// 接收批量数据一次性跨越 FFI 边界；拷贝/提取为纯 Rust Vec 后立即调用 `py.detach`
/// 脱离 Python 运行时（旧版 PyO3 称为 `py.allow_threads`），用 Rayon 并行归约。
#[pyfunction]
fn parallel_dot(py: Python<'_>, xs: Vec<f64>, ys: Vec<f64>) -> PyResult<f64> {
    if xs.len() != ys.len() {
        return Err(PyValueError::new_err(format!(
            "向量长度不一致: {} vs {}",
            xs.len(),
            ys.len()
        )));
    }

    // 关键：在闭包内不持有任何 Python<'_> 令牌，编译器静态保证绝不会误触 Python C-API
    let result = py.detach(|| {
        xs.par_iter()
            .zip(ys.par_iter())
            .map(|(a, b)| a * b)
            .sum::<f64>()
    });

    Ok(result)
}

/// 模式 3：通过 Python Buffer Protocol 零拷贝读取 bytes / bytearray / memoryview
///
/// 在连续字节缓冲上统计满足阈值的字节数，并用 Rayon 分块并行扫描。
#[pyfunction]
fn count_bytes_above(py: Python<'_>, data: &Bound<'_, PyAny>, threshold: u8) -> PyResult<usize> {
    // PyBuffer<u8> 自动协商 CPython 缓冲协议（支持 bytes / bytearray / memoryview / mmap）
    let buf = PyBuffer::<u8>::get(data)?;
    if !buf.is_c_contiguous() {
        return Err(PyValueError::new_err("输入缓冲区必须是 C 连续内存布局"));
    }

    // 若为只读不可变字节缓冲（如 bytes），可零拷贝拿到共享切片 &[u8]；
    // 若希望在释放 GIL 后完全避免与可变 bytearray 并发冲突，可先按需拷贝或借用不可变 PyBytes。
    if let Ok(py_bytes) = data.cast::<PyBytes>() {
        let slice: &[u8] = py_bytes.as_bytes();
        // PyBytes 内容不可变，且在当前函数栈帧期间生命周期受保护，可安全零拷贝并行扫描
        let count = py.detach(|| {
            slice
                .par_chunks(65_536)
                .map(|chunk| chunk.iter().filter(|&&b| b > threshold).count())
                .sum()
        });
        return Ok(count);
    }

    // 兜底：对任意其他支持缓冲协议的对象（bytearray / memoryview）安全提取
    let owned: Vec<u8> = buf.to_vec(py)?;
    let count = py.detach(|| owned.par_iter().filter(|&&b| b > threshold).count());
    Ok(count)
}

/// 补充：使用 `numpy` crate 时的零拷贝数组签名示例（需在 Cargo.toml 添加 `numpy = "0.26"`）：
/// ```ignore
/// #[pyfunction]
/// fn l2_norm_numpy(py: Python<'_>, arr: numpy::PyReadonlyArray1<'_, f64>) -> PyResult<f64> {
///     let slice: &[f64] = arr.as_slice()?; // 零拷贝借用 NumPy 底层连续双精度数组
///     let sum_sq: f64 = py.detach(|| slice.par_iter().map(|&v| v * v).sum());
///     Ok(sum_sq.sqrt())
/// }
/// ```

/// 模式 4：声明 `gil_used = false`，原生适配 Python 3.13t / 3.14t 自由线程解释器！
#[pymodule(gil_used = false)]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(parallel_dot, m)?)?;
    m.add_function(wrap_pyfunction!(count_bytes_above, m)?)?;
    Ok(())
}
```

### 4. 配套 `.pyi` 类型存根与开发工作流

编译后的二进制扩展（`.so`/`.pyd`）本身不携带可读的 Python 源码签名，因此在 `python/fastkernel/_core.pyi` 中提供静态类型存根是专业原生扩展的标准配置：

```python
# python/fastkernel/_core.pyi
from collections.abc import Buffer

def parallel_dot(xs: list[float], ys: list[float]) -> float: ...
def count_bytes_above(data: Buffer, threshold: int) -> int: ...
```

日常开发与本地验证命令极简（结合现代 `uv` 工具链）：

```sh
# 1. 本地发布模式编译并直接安装到当前虚拟环境（--release 必不可少，debug 模式 Rust 慢 10x+！）
maturin develop --release

# 2. 用 pytest 验证功能与边界异常，并用 timeit 对比纯 Python 基线
pytest tests/

# 3. 本地构建带 abi3 标签的 wheel 分发包
maturin build --release
```

!!! warning "性能测试忘加 `--release` 是 Rust/PyO3 新手第一大坑"

    `maturin develop` 默认执行的是 Rust **debug 构建**（关闭内联、关闭 SIMD 自动向量化、开启整数溢出检查），运行速度可能比 `--release` 慢 `10x ~ 50x`，甚至跑不过纯 Python！做任何性能基准对比时**必须加 `--release`**。

---

## 跨版本与跨平台分发工程（Limited API / `abi3` 与 `cibuildwheel`）

写完扩展只是成功了一半。真正的工程难点在于：**如何让 Windows、macOS（Apple Silicon `arm64` + Intel `x86_64`）与 Linux（`x86_64` + `aarch64`）用户只需 `pip install fastkernel` 就能毫秒级装上预编译 wheel，而不需要在用户机器上安装 Rust 或 C 编译器？**

### 1. Limited API 与 `abi3` 稳定二进制接口（PEP 384）

传统 CPython 扩展直接链接某个具体次版本的 C-API 符号，产出的 wheel 文件名带有精确的次版本标签，例如：

- `fastkernel-0.1.0-cp312-cp312-manylinux_2_17_x86_64.whl`
- `fastkernel-0.1.0-cp313-cp313-manylinux_2_17_x86_64.whl`
- `fastkernel-0.1.0-cp314-cp314-manylinux_2_17_x86_64.whl`

每当 Python 发布新的年度次版本（如 3.14、3.15），作者都必须为每个操作系统 × CPU 架构重新编译一整套 wheel，用户在新版本发布当天往往因为缺少预编译包而安装失败。

**Limited API / Stable ABI（PEP 384，标签为 `abi3`）** 完美解决了这一痛点：

- 扩展只使用 CPython 承诺长期保持二进制向后兼容的**受限稳定 C-API 子集**；
- 在 PyO3 中，只需开启特性 `abi3-py312`（表示最低支持 Python 3.12），`maturin` 产出的 wheel 文件名就变成：
  `fastkernel-0.1.0-cp312-abi3-manylinux_2_17_x86_64.whl`
- **一份 wheel 自动通吃 Python 3.12、3.13、3.14 以及未来全部 3.x 标准版！** 构建矩阵规模直接缩减数倍。

!!! note "自由线程构建（`cp313t` / `cp314t`）与 `abi3` 的关系"

    自由线程（Free-Threading）解释器的对象内存头与引用计数机制与标准 GIL 构建存在底层 ABI 差异，其 wheel ABI 标签带有后缀 `t`（如 `cp314-cp314t`）。因此目前 `abi3` 通用 wheel 覆盖全部**标准 GIL 构建**（3.12/3.13/3.14+），若要同时向自由线程用户提供零编译安装体验，需要在 CI 矩阵中额外构建对应的 `cp313t` / `cp314t` 专用 wheel（PEP 803 正在推进未来版本的自由线程稳定 ABI `abi3t`）。

### 2. GitHub Actions 全平台自动化构建流水线

#### 方案 A：Rust / PyO3 项目首选 `PyO3/maturin-action`

`maturin-action` 内置了官方 `manylinux` 容器与跨架构交叉编译支持，几十行 YAML 即可产出 Linux / macOS / Windows 全平台 `abi3` wheel 并自动上传 PyPI：

```yaml
# .github/workflows/release-wheels.yml
name: Build & Publish Native Wheels

on:
  push:
    tags: ["v*"]

jobs:
  linux:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        target: [x86_64, aarch64]
    steps:
      - uses: actions/checkout@v4
      - uses: PyO3/maturin-action@v1
        with:
          target: ${{ matrix.target }}
          args: --release --out dist
          manylinux: auto
      - uses: actions/upload-artifact@v4
        with:
          name: wheels-linux-${{ matrix.target }}
          path: dist

  macos:
    runs-on: macos-14 # Apple Silicon (arm64) 原生构建机，同时可交叉编 x86_64
    strategy:
      matrix:
        target: [aarch64-apple-darwin, x86_64-apple-darwin]
    steps:
      - uses: actions/checkout@v4
      - uses: PyO3/maturin-action@v1
        with:
          target: ${{ matrix.target }}
          args: --release --out dist
      - uses: actions/upload-artifact@v4
        with:
          name: wheels-macos-${{ matrix.target }}
          path: dist

  windows:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4
      - uses: PyO3/maturin-action@v1
        with:
          target: x64
          args: --release --out dist
      - uses: actions/upload-artifact@v4
        with:
          name: wheels-windows
          path: dist
```

#### 方案 B：C / C++ / Cython / 混合扩展通用标准 `cibuildwheel`

如果你的项目是 Cython、C/C++（`setuptools` / `scikit-build-core` / `meson-python`）或者希望统一管理包含自由线程 `cp314t` 在内的完整构建矩阵与自动单测，**`pypa/cibuildwheel`** 是 PyPA 官方推荐的行业标准：

```toml
# pyproject.toml 中统一维护 cibuildwheel 构建矩阵与冒烟测试
[tool.cibuildwheel]
# 构建 Python 3.12 / 3.13 / 3.14 标准版及 3.14t 自由线程构建；跳过 32 位与 PyPy
build = ["cp312-*", "cp313-*", "cp314-*", "cp314t-*"]
skip = ["*-win32", "*-manylinux_i686", "*-musllinux_*"]
enable = ["cpython-freethreading"]

# 每个 wheel 构建完成后立即在隔离环境中安装并跑核心 pytest 测试，拒绝发布坏包！
test-requires = ["pytest"]
test-command = "pytest {project}/tests"

[tool.cibuildwheel.linux]
archs = ["x86_64", "aarch64"]
manylinux-x86_64-image = "manylinux_2_28"

[tool.cibuildwheel.macos]
archs = ["arm64", "x86_64"]
```

配合 GitHub Actions 中的 `pypa/cibuildwheel@v3` Action，不仅自动处理 `auditwheel`（Linux）、`delocate`（macOS）与 `delvewheel`（Windows）把外部动态库依赖打包修复进 wheel，还会在每个目标 Python 解释器里自动安装生成的 wheel 并执行 `pytest` 验收，彻底杜绝“在我电脑上能跑，在用户机器上 `ImportError`”的分发事故。

---

## 练习与实战

### 练习 1：用 `ctypes` 安全封装 C 标准库字符串与内存操作

编写一段纯 Python 标准库代码，使用 `ctypes` 调用标准 C 库中的 `strlen`（或 `strnlen`）与 `memset`：

1. 显式声明两个函数的 `argtypes` 与 `restype`（绝不省略）；
2. 创建一个长度为 16 的可变字节缓冲区 `ctypes.create_string_buffer(b"hello-ctypes\x00\x00\x00\x00", 16)`；
3. 调用 `libc.strlen(buf)` 验证返回长度为 `12`；
4. 调用 `libc.memset(buf, ord("Z"), 5)` 将前 5 字节原地覆盖为 `'Z'`，断言 `buf.value == b"ZZZZZ-ctypes"`。

??? success "点击查看答案与解析"

    关键点在于明确声明 `strlen` 接收 `c_char_p`（或 `c_void_p`）且返回 `c_size_t`，`memset` 接收 `(c_void_p, c_int, c_size_t)` 且返回 `c_void_p`——确保在 64 位平台上既不截断指针也不误判无符号长度类型：

    ```python
    import ctypes

    try:
        libc = ctypes.CDLL(None)
        _ = libc.strlen
    except (OSError, AttributeError):
        libc = ctypes.cdll.msvcrt  # type: ignore[attr-defined]

    libc.strlen.argtypes = [ctypes.c_char_p]
    libc.strlen.restype = ctypes.c_size_t

    libc.memset.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
    libc.memset.restype = ctypes.c_void_p

    buf = ctypes.create_string_buffer(b"hello-ctypes", 16)
    length = libc.strlen(buf)
    assert length == 12

    ret_ptr = libc.memset(buf, ord("Z"), 5)
    assert ret_ptr == ctypes.addressof(buf)
    assert buf.value == b"ZZZZZ-ctypes"
    print("strlen:", length, "| memset 后:", buf.value)
    ```

### 练习 2：编写 Amdahl 定律与 FFI 边界成本量化决策计算器

假设你计划用 Rust (PyO3) 重写一个热点函数，编写一个纯 Python 评估函数 `evaluate_native_roi(total_ms, hotspot_ms, calls_per_req, ffi_overhead_us, native_speedup)`：

- `total_ms`：单次请求总耗时（毫秒）；
- `hotspot_ms`：当前热点函数总耗时（毫秒）；
- `calls_per_req`：单次请求调用该热点函数的次数；
- `ffi_overhead_us`：单次跨 FFI 边界的封送开销（微秒）；
- `native_speedup`：原生代码相对纯 Python 的内核加速倍数。

计算改造后的预计总耗时与整体加速比，并用它对比两个设计方案（总耗时 `100 ms`，热点占 `75 ms`，原生内核快 `30x`，单次 FFI 封送 `0.8 us`）：

- **细粒度方案**：每次请求循环调用原生函数 `100,000` 次；
- **粗粒度批量方案**：重构接口，每次请求只批量调用原生函数 `10` 次。

??? success "点击查看答案与解析"

    这个量化模型一目了然地揭示了为什么**细粒度高频跨界甚至会让原生扩展比纯 Python 更慢**（`100,000 * 0.8 us = 80 ms` 的纯 FFI 过路费直接反超原来的 `75 ms`！），而粗粒度批量化把过路费压到可以忽略的 `0.008 ms`，整体逼近 Amdahl 理论上限 `100 / 27.5 ≈ 3.64x`：

    ```python
    def evaluate_native_roi(
        total_ms: float,
        hotspot_ms: float,
        calls_per_req: int,
        ffi_overhead_us: float,
        native_speedup: float,
    ) -> dict[str, float]:
        non_hotspot_ms = total_ms - hotspot_ms
        new_kernel_ms = hotspot_ms / native_speedup
        ffi_total_ms = (calls_per_req * ffi_overhead_us) / 1_000.0
        new_total_ms = non_hotspot_ms + new_kernel_ms + ffi_total_ms
        return {
            "new_kernel_ms": new_kernel_ms,
            "ffi_total_ms": ffi_total_ms,
            "new_total_ms": new_total_ms,
            "overall_speedup": total_ms / new_total_ms,
        }


    fine = evaluate_native_roi(
        total_ms=100.0,
        hotspot_ms=75.0,
        calls_per_req=100_000,
        ffi_overhead_us=0.8,
        native_speedup=30.0,
    )
    coarse = evaluate_native_roi(
        total_ms=100.0,
        hotspot_ms=75.0,
        calls_per_req=10,
        ffi_overhead_us=0.8,
        native_speedup=30.0,
    )

    assert fine["overall_speedup"] < 1.0      # 细粒度 FFI 反而更慢！
    assert coarse["overall_speedup"] > 3.5    # 粗粒度批量接近 Amdahl 理论极值
    print(f"细粒度方案 -> 新总耗时: {fine['new_total_ms']:.2f} ms (FFI占 {fine['ffi_total_ms']:.2f} ms) | 加速比: {fine['overall_speedup']:.2f}x")
    print(f"粗粒度方案 -> 新总耗时: {coarse['new_total_ms']:.2f} ms (FFI占 {coarse['ffi_total_ms']:.4f} ms) | 加速比: {coarse['overall_speedup']:.2f}x")
    ```

### 练习 3：审查一段有严重并发与 ABI 隐患的 PyO3 扩展代码

请找出下面这段 Rust / PyO3 代码片段中的 **3 个工程隐患** 并给出正确修复方案：

```rust
use pyo3::prelude::*;
use rayon::prelude::*;

#[pyfunction]
fn sum_py_list(items: &Bound<'_, PyList>) -> PyResult<i64> {
    // 隐患 1 & 2 藏在这里
    let total: i64 = (0..items.len())
        .into_par_iter()
        .map(|i| items.get_item(i).unwrap().extract::<i64>().unwrap())
        .sum();
    Ok(total)
}

#[pymodule]
fn bad_ext(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(sum_py_list, m)?)?;
    Ok(())
}
```

??? success "点击查看答案与解析"

    这段代码包含 3 个典型问题（其中第 1 个会被 Rust 编译器直接拦下——这正是 Rust 类型系统保护你的绝佳体现！）：

    1. **跨线程非法触碰 Python 对象（编译期就会被 `!Send`/`!Sync` 拦截）**：`Bound<'_, PyList>` 绑定在当前线程的 Python 运行时令牌 `Python<'_>` 上，既不实现 `Send` 也不实现 `Sync`，绝不允许放进 `rayon` 的 `.into_par_iter()` 工作线程池里直接调用 `items.get_item(i)`！
    2. **未释放 GIL（`py.detach`）且使用 `.unwrap()` 导致 Panic 崩溃**：即便改成先提取数据，若不调用 `py.detach(|| { ... })` 释放 GIL，多线程任务运行期间会死死锁住其他 Python 线程；同时直接 `.unwrap()` 在遇到非 `int` 元素时会触发 Rust Panic，应当返回 `PyResult` 错误。
    3. **未声明 `#[pymodule(gil_used = false)]`**：在 Python 3.13t / 3.14t 自由线程解释器导入该模块时，会触发运行时警告并强制重新激活全局 GIL，毁掉整个进程的自由线程并行能力。

    **正确修复写法**：

    ```rust
    use pyo3::prelude::*;
    use rayon::prelude::*;

    #[pyfunction]
    fn sum_py_list(py: Python<'_>, items: Vec<i64>) -> i64 {
        // 先在持有 Python 令牌时由 PyO3 安全提取为纯 Rust Vec<i64>（非法元素自动抛出 TypeError），
        // 再脱离 Python 运行时状态并启用 Rayon 多核并行计算。
        py.detach(|| items.par_iter().sum())
    }

    #[pymodule(gil_used = false)]
    fn good_ext(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add_function(wrap_pyfunction!(sum_py_list, m)?)?;
        Ok(())
    }
    ```
