# 原生扩展、FFI 与 PyO3

本文介绍将 Python 计算热点迁移至原生扩展的量化评估方法（Amdahl 定律与 FFI 边界开销）、`ctypes`/`cffi`/`Cython`/Rust PyO3 四条路线的取舍、`ctypes` 安全绑定规则、现代 Rust + PyO3 + maturin 混合工程实现，以及基于 `abi3` 与 `cibuildwheel` 的跨平台分发方案。标准库示例基于 Python 3.14，PyO3 示例基于 PyO3 0.26+ 与 maturin 1.7+。

## 一个函数快了三十倍，整个程序能快多少

决定是否把一段 Python 改写为原生扩展前，至少需要量化三个数字：热点占总运行时间的比例、原生内核能提速多少倍、跨语言调用与数据传输本身消耗多少时间。

假设原程序总耗时 `100 ms`，其中 `75 ms` 位于目标热点函数，原生重写后内核速度提升 `30` 倍，单次跨语言调用开销为 `0.8 us`（暂忽略额外内存拷贝）：

```python
def estimate(calls: int) -> None:
    original_ms = 100.0
    new_ms = 25.0 + 75.0 / 30.0 + calls * 0.8 / 1000.0
    print(f"调用次数: {calls:<7} | 预计新耗时: {new_ms:.3f} ms | 整体加速比: {original_ms / new_ms:.2f}x")


estimate(1)
estimate(100_000)
```

输出：

```text
调用次数: 1       | 预计新耗时: 27.501 ms | 整体加速比: 3.64x
调用次数: 100000  | 预计新耗时: 107.500 ms | 整体加速比: 0.93x
```

单次批量调用可使整体加速约 `3.64` 倍；如果拆成十万次细粒度调用，跨界开销本身就达到 `80 ms`，整体反而比纯 Python 更慢。另外，即使内核耗时降到零且调用零开销，剩余 `25 ms` 的非热点部分也将总加速比上限锁定在 `4` 倍。实际工程中应通过基准剖析测出真实数值再做判断。

## 评估热点与 FFI 边界开销 { #pythonamdahl-ffi }

### Amdahl 定律门槛

设可迁移到原生层的热点占总耗时比例为 `p`，原生实现带来的局部加速倍数为 `s`，则系统端到端总加速比为：

```text
Total_Speedup = 1 / ((1 - p) + p / s)
```

如果热点占比仅 `p = 20%`，即便原生代码快至无限倍（`s -> inf`），整体加速上限也只有 `1 / 0.8 = 1.25x`，通常难以抵消引入双语言构建、调试与分发的维护成本。优先寻找占比高、输入输出边界清晰、支持批量传入且具备正确性对照测试的计算热点；若现有成熟库已提供相同操作，应先以同一输入实测再决定是否自建原生扩展。

### FFI 边界调用开销

每次 Python 跨过 FFI（Foreign Function Interface）调用一次 C 或 Rust 函数，运行时都要执行四步固定处理：

1. 校验 Python 参数数量与类型；
2. 将 `PyObject *` 拆箱（Unbox）为 C/Rust 原生类型（如 `i64`、`f64` 或裸指针）；
3. 执行 C ABI 函数调用与栈帧切换（若需释放 GIL 还涉及锁或运行时状态切换）；
4. 将原生返回值重新装箱（Box）为堆上的 `PyObject *`、更新引用计数并检查异常状态。

如果原生函数内部只做一次简单算术运算，边界封送耗时往往远高于计算本身。因此跨语言接口应坚持**粗粒度批量处理（Batch Processing）**，而非在 Python 循环内高频调用原生小函数：

```mermaid
flowchart LR
    subgraph Bad["反模式：细粒度高频跨界"]
        P1["Python for 循环 100 万次"] -->|"100 万次拆箱与装箱"| N1["Native add(a, b)"]
    end
    subgraph Good["推荐模式：粗粒度批量处理"]
        P2["Python 传入整块连续缓冲（bytes / memoryview / array）"] -->|"单次 FFI 跨界"| N2["Native 释放 GIL 并批量计算"]
    end
```

下面用标准库 `ctypes` 对比两种调用粒度：在 Python 循环里调用 5 万次 `libc.abs(x)` 与内置 `sum(map(abs, nums))`，以及单次跨界将 `1 MB` 连续缓冲交给 `libc.memcmp`：

```python
import ctypes
import timeit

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
        total += c_abs(x)  # 每轮迭代都要跨越一次 ctypes FFI 边界
    return total


def pure_python_builtin(values: list[int]) -> int:
    return sum(map(abs, values))


t_ffi_fine = min(timeit.repeat(lambda: fine_grained_ffi(nums), repeat=3, number=1))
t_py_builtin = min(timeit.repeat(lambda: pure_python_builtin(nums), repeat=3, number=1))

buf_a = b"A" * 1_000_000
buf_b = b"A" * 999_999 + b"B"
t_coarse_ffi = min(
    timeit.repeat(lambda: libc.memcmp(buf_a, buf_b, len(buf_a)), repeat=5, number=50)
)

print(
    f"5万次细粒度 ctypes.abs: {t_ffi_fine * 1000:.2f} ms"
    f" | 纯 Python sum(map(abs)): {t_py_builtin * 1000:.2f} ms"
    f"（细粒度 FFI 慢 {t_ffi_fine / t_py_builtin:.1f}x）"
)
print(f"50次粗粒度 1MB libc.memcmp 总耗时: {t_coarse_ffi * 1000:.2f} ms")
```

实测通常显示：5 万次细粒度 `ctypes.abs` 比内置 `sum(map(abs, nums))` 慢一个数量级以上，而 50 次 1 MB 的批量 `memcmp` 仅需几毫秒。

## 原生扩展路线选型 { #_1 }

Python 生态中有四条成熟的原生集成路线，适用边界如下：

| 对比维度 | `ctypes`（标准库） | `cffi` | `Cython` | Rust + `PyO3` + `maturin` |
| :--- | :--- | :--- | :--- | :--- |
| 定位与形态 | 标准库内置，运行时动态加载 `.so`/`.dylib`/`.dll` | 声明 C 函数原型，支持 ABI（动态）与 API（编译）双模式 | Python 超集语法，转译为 C 代码后编译为扩展 | Rust 编译为原生 CPython 扩展模块（`.so`/`.pyd`） |
| 编译工具链要求 | 无需编译 | ABI 模式无需；API 模式需 C 编译器 | 需 C/C++ 编译器与构建脚本 | 需 Rust/Cargo 工具链（`maturin` 对接 `pyproject.toml`） |
| 内存与类型安全 | 低：运行期不校验头文件，签名错配易引发段错误 | 中：API 模式由 C 编译器核对真实头文件 | 中低：底层为 C，裸指针越界与 `nogil` 误触 Python 对象仍需人工防范 | 高：编译期所有权与借用检查拦截空指针、悬垂指针、越界与数据竞争 |
| FFI 调用性能 | 较慢（经 `libffi` 动态封送） | API 模式较快，且同时兼容 CPython 与 PyPy | 高（直接生成 C-API，支持 Typed Memoryviews 与 `nogil`） | 高（零开销抽象、SIMD、`rayon` 多核并行、支持缓冲协议） |
| Free-Threading 与打包 | 仅适合调用现成 C 库 | 常用于对接既有 C 库及 PyPy 兼容项目 | 适合渐进改造已有 Python/NumPy 数值代码 | 支持 `abi3` 跨版本打包与 `#[pymodule(gil_used = false)]` 适配自由线程 |
| 适用场景 | 轻量调用系统库或已有 C 动态库 | 需兼容 PyPy 且对接已有 C 头文件库 | 团队熟悉 Python+NumPy、需渐进加静态类型加速旧代码 | 新建高性能计算内核、并发与安全性要求高的扩展库 |

```mermaid
flowchart TD
    Q1{"是否只调用已编译的现成 C 动态库?"}
    Q1 -->|"是，轻量胶水调用"| CTypes["选用 ctypes（显式声明 argtypes 与 restype）"]
    Q1 -->|"是，需要头文件校验或兼容 PyPy"| CFFI["选用 cffi（API 模式）"]
    Q1 -->|"否，需新建高性能内核"| Q2{"是否对既有 Python/NumPy 代码做渐进式静态类型改造?"}
    Q2 -->|"是"| Cython["选用 Cython（cdef + memoryview + nogil）"]
    Q2 -->|"否"| Rust["选用 Rust + PyO3 + maturin"]
```

## 使用 `ctypes`、`cffi` 与 Cython 调用本地代码 { #ctypes }

### `ctypes`：签名声明、零拷贝视图与 C 回调

跨语言传参必须严格匹配整数位宽、返回值类型、内存所有权与对象生命周期。下面用标准库演示 `ctypes` 的三项关键用法：显式声明 `argtypes`/`restype`、用 `from_buffer()` 将 Python `bytearray` 零拷贝暴露给 C 层，以及通过 `ctypes.CFUNCTYPE` 向 `libc.qsort` 传入回调函数完成原地排序：

```python
import ctypes
import struct

try:
    libc = ctypes.CDLL(None)
    _ = libc.qsort
except (OSError, AttributeError):
    libc = ctypes.cdll.msvcrt  # type: ignore[attr-defined]

# 定义 C 比较回调原型：int cmp(const void *a, const void *b)
CMPFUNC = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_int32),
    ctypes.POINTER(ctypes.c_int32),
)

# 显式声明参数类型与返回类型
libc.qsort.argtypes = [
    ctypes.c_void_p,   # void *base
    ctypes.c_size_t,   # size_t nmemb
    ctypes.c_size_t,   # size_t size
    CMPFUNC,           # int (*compar)(const void *, const void *)
]
libc.qsort.restype = None

# 零拷贝共享 bytearray 底层存储，C 层原地排序直接写回 raw
raw = bytearray(struct.pack("6i", 42, -7, 100, 3, 3, 19))
Int32Array6 = ctypes.c_int32 * 6
c_view = Int32Array6.from_buffer(raw)


@CMPFUNC
def cmp_int32(a_ptr, b_ptr) -> int:
    a = a_ptr.contents.value
    b = b_ptr.contents.value
    return (a > b) - (a < b)


libc.qsort(c_view, 6, ctypes.sizeof(ctypes.c_int32), cmp_int32)
print("原地 qsort 结果:", list(struct.unpack("6i", raw)))

# 通过视图修改首元素，验证与 raw 指向同一块内存
c_view[0] = -999
print("视图写入后的首元素:", struct.unpack_from("i", raw, 0)[0])
```

输出：

```text
原地 qsort 结果: [-7, 3, 3, 19, 42, 100]
视图写入后的首元素: -999
```

### `ctypes` 的三条安全规则

> 在 `ctypes` 中，未设置 `func.restype` 时默认按 32 位有符号整数 `ctypes.c_int` 解释返回值。

如果 C 函数返回的是 64 位指针（如 `malloc`、`strstr` 或返回句柄的业务函数），默认 `c_int` 会截断高 32 位并按补码符号扩展，后续把该地址传回 C 层解引用就会触发段错误（`SIGSEGV`）。更隐蔽的是，测试环境若恰好分配在 32 位地址范围内可能暂时不报错，切到高地址内存池后才暴露问题。同样，省略 `argtypes` 可能导致浮点数走错寄存器、大整数截断或 `str`/`bytes` 传参失配。

使用 `ctypes` 应遵循三条底线：

1. **每个绑定的 C 函数都显式声明 `argtypes` 和 `restype`**（无返回值显式设为 `None`）；
2. **返回需手动释放的堆指针时使用 `ctypes.c_void_p`**，不要直接写 `ctypes.c_char_p`——后者会自动把指针内容复制成 Python `bytes` 并丢失原始地址，导致无法调用 `free()` 而引发内存泄漏；
3. **为传给 C 层的回调对象保留 Python 强引用**（如上面的 `cmp_int32`），直到 C 层确认不再调用该回调，否则垃圾回收回调包装器后 C 层跳转将直接崩溃。

### `cffi` 与 `Cython` 的定位

- **`cffi`**：支持把 C 函数原型直接写入 `ffi.cdef("double compute_rms(const double *xs, size_t n);")`。在 API 编译模式下，由 C 编译器对照真实 `.h` 头文件编译，避免了 `ctypes` 运行期盲猜签名的问题，同时在 PyPy 中也能获得良好的 JIT 支持。
- **`Cython`**：适合对已有数值计算代码增量添加类型声明，利用 Typed Memoryview（`const double[::1]`）零拷贝访问 `array('d')`、`memoryview` 或 NumPy 数组，并在不涉及 Python 对象的循环段释放 GIL：

```cython
# cython: language_level=3, boundscheck=False, wraparound=False
from libc.math cimport sqrt

def l2_norm_cython(const double[::1] xs) -> double:
    """零拷贝接收 C 连续 double 缓冲区并释放 GIL 计算 L2 范数。"""
    cdef Py_ssize_t i, n = xs.shape[0]
    cdef double acc = 0.0
    with nogil:
        for i in range(n):
            acc += xs[i] * xs[i]
    return sqrt(acc)
```

## 使用 Rust、PyO3 与 maturin 构建原生模块 { #rust-pyo3-maturin }

对于全新编写的高性能扩展，**Rust + PyO3 + maturin** 在内存安全、并发与构建体验上具有明显优势：

- **编译期内存与引用计数安全**：无需手动维护 `Py_INCREF`/`Py_DECREF`，Rust 借用检查在编译期拦截悬垂指针与缓冲区越界；
- **PEP 517 标准化构建**：`maturin` 直接读取 `pyproject.toml`，与 `uv`/`pip` 配合使用，本地通过 `maturin develop --release` 编译并安装进当前虚拟环境；
- **多核并行与自由线程契合**：Rust 的 `Send`/`Sync` 静态约束与 `rayon` 数据并行库配合 PyO3 的 GIL 释放机制，可在编译期防止跨线程误触 Python C-API，并原生适配 Python 3.13t/3.14t 自由线程构建。

### 混合包目录结构与配置文件

推荐采用 Python + Rust 混合布局：原生扩展编译为私有子模块 `_core`，外层 Python 包提供公开接口与 `.pyi` 静态类型存根：

```text
fastkernel/
├── pyproject.toml              # PEP 517 构建配置（maturin 后端与 abi3 特性）
├── Cargo.toml                  # Rust 依赖与 cdylib 动态库声明
├── src/
│   └── lib.rs                  # PyO3 原生模块实现
└── python/
    └── fastkernel/
        ├── __init__.py         # 对外重导出与高层 Python 封装
        ├── _core.pyi           # 供 mypy / pyright / IDE 读取的类型存根
        └── py.typed            # PEP 561 类型包标记
```

`pyproject.toml` 配置示例：

```toml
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
python-source = "python"
module-name = "fastkernel._core"
# 启用 Limited API (abi3)，单一 wheel 兼容 Python 3.12+ 标准构建
features = ["pyo3/extension-module", "pyo3/abi3-py312"]
```

`Cargo.toml` 配置示例：

```toml
[package]
name = "fastkernel"
version = "0.1.0"
edition = "2024"

[lib]
name = "fastkernel_core"
crate-type = ["cdylib"]

[dependencies]
# PyO3 0.26+ 支持 Python 3.14、py.detach() 与 #[pymodule(gil_used = false)]
pyo3 = { version = "0.26", features = ["extension-module"] }
rayon = "1.10"

[profile.release]
lto = "thin"
codegen-units = 1
```

### `src/lib.rs`：批量计算、释放 GIL、缓冲零拷贝与自由线程声明

下面这份 `src/lib.rs` 涵盖四项核心实践：

1. **`#[pyfunction]` 与 `PyResult<T>`**：将 Rust 错误转换为 Python 异常（如 `PyValueError`）；
2. **释放 GIL 与 `rayon` 多核并行**：在 PyO3 0.26+ 中调用 `py.detach(|| { ... })`（PyO3 0.22–0.25 中旧名为 `py.allow_threads`）脱离 Python 运行时状态，让 `rayon` 在多核上并行归约而不阻塞其他 Python 线程；
3. **缓冲协议读取字节数据**：通过 `PyBuffer<u8>` 与 `Bound<'_, PyBytes>` 处理 `bytes`、`bytearray`、`memoryview` 与 `mmap`（对不可变 `PyBytes` 零拷贝借用 `&[u8]`，对可变缓冲先按需提取以避免释放 GIL 后与 Python 端并发修改冲突；若对接 NumPy 数组，引入 `numpy` crate 的 `PyReadonlyArray1<'_, f64>` 即可直接借用 `&[f64]`）；
4. **声明自由线程兼容**：在模块宏上设置 `#[pymodule(gil_used = false)]`，告知 Python 3.13t/3.14t 自由线程解释器导入该扩展时无需重新启用 GIL。

```rust
use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rayon::prelude::*;

/// 批量点积：提取为纯 Rust Vec 后调用 py.detach 脱离 Python 运行时并用 Rayon 并行归约
#[pyfunction]
fn parallel_dot(py: Python<'_>, xs: Vec<f64>, ys: Vec<f64>) -> PyResult<f64> {
    if xs.len() != ys.len() {
        return Err(PyValueError::new_err(format!(
            "向量长度不一致: {} vs {}",
            xs.len(),
            ys.len()
        )));
    }

    // 闭包内不持有 Python<'_> 令牌，编译器静态保证不会误调用 Python C-API
    let result = py.detach(|| {
        xs.par_iter()
            .zip(ys.par_iter())
            .map(|(a, b)| a * b)
            .sum::<f64>()
    });

    Ok(result)
}

/// 缓冲协议字节统计：对不可变 PyBytes 零拷贝分块并行扫描，其余缓冲类型安全提取后计算
#[pyfunction]
fn count_bytes_above(py: Python<'_>, data: &Bound<'_, PyAny>, threshold: u8) -> PyResult<usize> {
    let buf = PyBuffer::<u8>::get(data)?;
    if !buf.is_c_contiguous() {
        return Err(PyValueError::new_err("输入缓冲区必须是 C 连续内存布局"));
    }

    if let Ok(py_bytes) = data.cast::<PyBytes>() {
        let slice: &[u8] = py_bytes.as_bytes();
        let count = py.detach(|| {
            slice
                .par_chunks(65_536)
                .map(|chunk| chunk.iter().filter(|&&b| b > threshold).count())
                .sum()
        });
        return Ok(count);
    }

    let owned: Vec<u8> = buf.to_vec(py)?;
    let count = py.detach(|| owned.par_iter().filter(|&&b| b > threshold).count());
    Ok(count)
}

/// 若需零拷贝对接 NumPy，可在 Cargo.toml 添加 `numpy = "0.26"` 后按如下签名实现：
/// #[pyfunction]
/// fn l2_norm_numpy(py: Python<'_>, arr: numpy::PyReadonlyArray1<'_, f64>) -> PyResult<f64> {
///     let slice: &[f64] = arr.as_slice()?;
///     let sum_sq: f64 = py.detach(|| slice.par_iter().map(|&v| v * v).sum());
///     Ok(sum_sq.sqrt())
/// }

/// 显式声明 gil_used = false，适配 Python 3.13t / 3.14t 自由线程解释器
#[pymodule(gil_used = false)]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(parallel_dot, m)?)?;
    m.add_function(wrap_pyfunction!(count_bytes_above, m)?)?;
    Ok(())
}
```

### 类型存根与本地构建验证

二进制扩展模块不包含可读的 Python 源码签名，应在 `python/fastkernel/_core.pyi` 中维护对应存根：

```python
# python/fastkernel/_core.pyi
from collections.abc import Buffer

def parallel_dot(xs: list[float], ys: list[float]) -> float: ...
def count_bytes_above(data: Buffer, threshold: int) -> int: ...
```

开发和基准测试常用命令：

```sh
# 1. 发布模式编译并安装到当前虚拟环境（性能对比务必使用 --release）
maturin develop --release

# 2. 先验证功能、边界输入与异常映射，再跑批量基准测试
pytest tests/

# 3. 构建带 abi3 标签的分发 wheel
maturin build --release
```

`maturin develop` 默认使用未优化的 debug 构建，运行速度通常比发布构建慢一个数量级以上。做性能验证时必须加 `--release`，同时把 Python 端的数据转换开销计入端到端耗时。

## ABI 兼容性与全平台分发 { #limited-api-abi3-cibuildwheel }

### Limited API 与 `abi3` 稳定接口

传统 CPython 扩展直接链接特定次版本的 C-API，每个次版本都需要单独构建 wheel：

- `fastkernel-0.1.0-cp312-cp312-manylinux_2_17_x86_64.whl`
- `fastkernel-0.1.0-cp313-cp313-manylinux_2_17_x86_64.whl`
- `fastkernel-0.1.0-cp314-cp314-manylinux_2_17_x86_64.whl`

启用 **Limited API / Stable ABI（PEP 384，`abi3` 标签）**后，扩展只调用 CPython 承诺长期保持二进制向后兼容的受限 C-API 子集。在 PyO3 中启用 `abi3-py312` 特性后，生成的 wheel 文件名为：

```text
fastkernel-0.1.0-cp312-abi3-manylinux_2_17_x86_64.whl
```

同一份 wheel 可在 Python 3.12、3.13、3.14 及后续标准 3.x 版本上直接安装，大幅缩小 CI 构建矩阵。

> 自由线程构建（`cp313t` / `cp314t`）的对象头与引用计数布局和标准 GIL 构建存在底层 ABI 差异，wheel 标签带有 `t` 后缀（如 `cp314-cp314t`）。当前 `abi3` 覆盖的是各版本标准 GIL 构建；若需向自由线程用户提供预编译包，需在 CI 中额外构建对应的 `cp313t`/`cp314t` wheel（PEP 803 正在推进面向自由线程的稳定 ABI `abi3t`）。

### 全平台自动化构建流水线

#### 方案 A：Rust / PyO3 项目使用 `PyO3/maturin-action`

`maturin-action` 内置了 `manylinux` 容器和跨平台构建支持，适合纯 Rust/PyO3 扩展在 GitHub Actions 中构建全平台 `abi3` wheel：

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
    runs-on: macos-14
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

#### 方案 B：C/C++、Cython 及含自由线程矩阵的通用标准 `cibuildwheel`

对于 Cython、C/C++（`setuptools` / `scikit-build-core` / `meson-python`）或需要统一管理包含 `cp314t` 自由线程 wheel 与自动冒烟测试的项目，推荐使用 PyPA 的 `cibuildwheel`：

```toml
# pyproject.toml
[tool.cibuildwheel]
build = ["cp312-*", "cp313-*", "cp314-*", "cp314t-*"]
skip = ["*-win32", "*-manylinux_i686", "*-musllinux_*"]
enable = ["cpython-freethreading"]

# 每个 wheel 构建完成后立即在隔离目标解释器中安装并运行测试
test-requires = ["pytest"]
test-command = "pytest {project}/tests"

[tool.cibuildwheel.linux]
archs = ["x86_64", "aarch64"]
manylinux-x86_64-image = "manylinux_2_28"

[tool.cibuildwheel.macos]
archs = ["arm64", "x86_64"]
```

配合 GitHub Actions 中的 `pypa/cibuildwheel@v3`，流程会自动执行 `auditwheel`（Linux）、`delocate`（macOS）与 `delvewheel`（Windows）修复外部动态库依赖，并在每个目标环境安装生成的 wheel 运行 `pytest`，在发布前确认导入、边界输入与异常转换均正常。

## 习题

??? question "习题 1：用 `ctypes` 安全封装 `libc.strlen` 与 `libc.memset`"

    编写一段纯标准库脚本，通过 `ctypes` 调用标准 C 库的 `strlen` 和 `memset`：

    1. 显式声明两个函数的 `argtypes` 与 `restype`；
    2. 创建长度为 16 的可变缓冲区 `ctypes.create_string_buffer(b"hello-ctypes", 16)`；
    3. 调用 `libc.strlen(buf)` 获取字符串长度，并调用 `libc.memset(buf, ord("Z"), 5)` 将前 5 个字节原地覆写为 `'Z'`，输出长度、返回值地址是否等于 `ctypes.addressof(buf)` 以及修改后的缓冲区内容。

    ??? note "参考解答"

        `strlen` 应声明接收 `c_char_p`（或 `c_void_p`）并返回无符号长度类型 `c_size_t`；`memset` 接收 `(c_void_p, c_int, c_size_t)` 并返回 `c_void_p`，防止 64 位平台指针被截断为 32 位整数：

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
        ret_ptr = libc.memset(buf, ord("Z"), 5)

        print("strlen:", length)
        print("返回指针匹配原地址:", ret_ptr == ctypes.addressof(buf))
        print("memset 后内容:", buf.value)
        ```

        输出：

        ```text
        strlen: 12
        返回指针匹配原地址: True
        memset 后内容: b'ZZZZZ-ctypes'
        ```

??? question "习题 2：编写 Amdahl 定律与 FFI 成本量化评估函数"

    编写函数 `evaluate_native_roi(total_ms, hotspot_ms, calls_per_req, ffi_overhead_us, native_speedup)` 计算引入原生扩展后的新内核耗时、总 FFI 开销、预计新总耗时和端到端加速比。

    给定请求总耗时 `100 ms`、热点耗时 `75 ms`、原生内核加速 `30x`、单次 FFI 封送开销 `0.8 us`，分别对比：
    - 细粒度方案：每次请求调用原生函数 `100,000` 次；
    - 粗粒度方案：重构为批量接口，每次请求调用 `10` 次。

    ??? note "参考解答"

        细粒度调用产生 `100,000 * 0.8 us = 80 ms` 的跨界开销，超过了原本 `75 ms` 的热点耗时；批处理将跨界开销压缩到 `0.008 ms`，端到端加速比接近 Amdahl 上限 `100 / 27.5 ≈ 3.64x`：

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


        fine = evaluate_native_roi(100.0, 75.0, 100_000, 0.8, 30.0)
        coarse = evaluate_native_roi(100.0, 75.0, 10, 0.8, 30.0)

        print(f"细粒度方案 -> 新总耗时: {fine['new_total_ms']:.2f} ms (FFI {fine['ffi_total_ms']:.2f} ms) | 加速比: {fine['overall_speedup']:.2f}x")
        print(f"粗粒度方案 -> 新总耗时: {coarse['new_total_ms']:.2f} ms (FFI {coarse['ffi_total_ms']:.4f} ms) | 加速比: {coarse['overall_speedup']:.2f}x")
        ```

        输出：

        ```text
        细粒度方案 -> 新总耗时: 107.50 ms (FFI 80.00 ms) | 加速比: 0.93x
        粗粒度方案 -> 新总耗时: 27.51 ms (FFI 0.0080 ms) | 加速比: 3.64x
        ```

??? question "习题 3：审查一段存在并发与 ABI 问题的 PyO3 代码"

    找出下面 Rust / PyO3 代码中的三处问题并给出修复版本：

    ```rust
    use pyo3::prelude::*;
    use rayon::prelude::*;

    #[pyfunction]
    fn sum_py_list(items: &Bound<'_, PyList>) -> PyResult<i64> {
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

    ??? note "参考解答"

        这段代码包含三个问题：

        1. **跨线程访问绑定于单线程令牌的 Python 对象**：`Bound<'_, PyList>` 未实现 `Send` 与 `Sync`，不能在 `rayon` 工作线程池的 `.into_par_iter()` 闭包中直接调用 `items.get_item(i)`（Rust 编译器会在编译期直接报错拦截）。
        2. **未释放 GIL 且滥用 `.unwrap()`**：计算期间未调用 `py.detach(|| { ... })`，会阻塞其他 Python 线程；直接使用 `.unwrap()` 在列表包含非整数元素时会触发 Rust panic，应当由 PyO3 的类型提取机制返回 `PyResult` / `TypeError`。
        3. **缺少自由线程安全声明**：模块宏未声明 `#[pymodule(gil_used = false)]`，在 Python 3.13t / 3.14t 自由线程解释器下导入时会发出 `RuntimeWarning` 并重新启用全局 GIL。

        修复版本：

        ```rust
        use pyo3::prelude::*;
        use rayon::prelude::*;

        #[pyfunction]
        fn sum_py_list(py: Python<'_>, items: Vec<i64>) -> i64 {
            // 先由 PyO3 提取为纯 Rust Vec<i64>（非法元素自动抛出 TypeError），
            // 再脱离 Python 运行时状态使用 Rayon 多核求和
            py.detach(|| items.par_iter().sum())
        }

        #[pymodule(gil_used = false)]
        fn good_ext(m: &Bound<'_, PyModule>) -> PyResult<()> {
            m.add_function(wrap_pyfunction!(sum_py_list, m)?)?;
            Ok(())
        }
        ```

## 参考资料

- [Python 官方文档：`ctypes` — Python 外部函数库](https://docs.python.org/3/library/ctypes.html)
- [PEP 384 — Defining a Stable ABI](https://peps.python.org/pep-0384/)
- [PyO3 User Guide（含 Free-Threading 与 `py.detach` 指南）](https://pyo3.rs/)
- [Maturin 官方文档](https://www.maturin.rs/)
- [`cibuildwheel` 官方文档](https://cibuildwheel.pypa.io/)
- [Cython 官方文档：Typed Memoryviews](https://cython.readthedocs.io/en/latest/src/userguide/memoryviews.html)
