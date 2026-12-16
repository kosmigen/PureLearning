# 模块、包与导入过程

本文梳理 Python 的模块对象模型、导入系统三阶段流程（`sys.modules`、`sys.meta_path`、`ModuleSpec` 与加载器）、绝对与相对导入、公开接口与惰性导出、命名空间包，以及循环依赖的成因与拆解方案。示例基于 Python 3.14（标准机制适用于 Python 3.12+）。

一条导入语句包含两个动作：先查找并加载模块对象，再按语法把模块或其中属性绑定到当前作用域的名字上。理解这两个动作的界限，能直接解释模块缓存、相对导入报错和循环依赖的大多数现象。

## 第二次导入时，模块代码会重新执行吗

下面用标准库 `statistics` 观察不同导入写法指向的对象：

```python
import importlib
import sys
import statistics as stats
from statistics import mean

same = importlib.import_module("statistics")
print(same is stats, stats is sys.modules["statistics"])
print(mean is stats.mean)
print(stats.__name__)
```

输出：

```text
True True
True
statistics
```

三种写法都指向同一个已经缓存的模块对象或其属性。`stats` 只是当前作用域使用的局部别名，模块缓存 `sys.modules` 中仍以规范名称 `"statistics"` 为键。同一进程内再次导入只会命中缓存，不会重新执行模块顶层代码；只有新启动一个解释器进程才会重建模块缓存。

## 模块与包的边界 { #module }

模块提供独立的全局命名空间；包是一种可包含子模块的特殊模块。常规包通过 `__init__.py` 初始化，应保持轻量，避免仅因为被导入就启动服务或访问外部网络。

### 模块是运行期对象

在 Python 中，模块不是编译期符号表，而是真实的运行期对象，类型为 `types.ModuleType`：

- 导入 `.py` 文件时，解释器在堆内存中创建一个 `types.ModuleType` 实例。
- 模块顶层定义的所有变量、函数和类都存放在该对象的属性字典 `module.__dict__` 中。
- 在模块内部访问全局变量 `x`，与外部通过 `module.x` 访问，读写的是同一个 `module.__dict__["x"]` 槽位。

```python
import types

dynamic_mod = types.ModuleType("virtual_math", "Dynamically created math module")
exec("PI = 3.14159\ndef double(x): return x * 2", dynamic_mod.__dict__)

print(isinstance(dynamic_mod, types.ModuleType))
print(dynamic_mod.PI, dynamic_mod.double(21), dynamic_mod.__dict__["PI"])
```

输出：

```text
True
3.14159 42 3.14159
```

### 模块内置属性

导入系统会为加载完成的模块填充一组标准元数据属性（在模块内部也可以直接作为全局变量读取）：

| 内置属性 | 类型 | 语义与作用 |
| :--- | :--- | :--- |
| `__name__` | `str` | 模块完全限定名（如 `"pkg.sub.mod"`）。作为程序入口直接运行的顶层脚本固定为 `"__main__"` |
| `__file__` | `str`（可选） | 对应物理源文件路径；`sys`、`builtins` 等 C 内置模块不含 `__file__` |
| `__package__` | `str \| None` | 所属父包名，是解析显式相对导入（`from . import x`）的依据。子模块 `pkg.mod` 与包自身 `pkg/__init__.py` 均为 `"pkg"`；孤立脚本为 `None` 或 `""` |
| `__doc__` | `str \| None` | 模块顶部首个文档字符串，未编写时为 `None` |
| `__loader__` | `Loader` | 负责加载该模块的加载器（如 `SourceFileLoader`、`BuiltinImporter`） |
| `__spec__` | `ModuleSpec` | PEP 451 模块规格对象（`importlib.machinery.ModuleSpec`），统一封装 `name`、`loader`、`origin` 以及包的 `submodule_search_locations`（即 `__path__`） |

```python
import json

print(json.__name__, json.__package__)
print("origin 一致:", json.__spec__.origin == json.__file__)
print("是包:", json.__spec__.submodule_search_locations is not None)
```

输出：

```text
json json
origin 一致: True
是包: True
```

### 入口守护 `if __name__ == "__main__":`

导入模块会自上而下执行其顶层全部语句。将命令行启动逻辑封装在 `main()` 中并用 `if __name__ == "__main__":` 包裹，可以区分“直接运行”和“作为库被导入”：

- 运行 `python utils.py` 或 `python -m pkg.utils` 时，`__name__` 为 `"__main__"`，`main()` 被调用。
- 其他文件执行 `import utils` 或 `from pkg import utils` 时，`__name__` 为 `"utils"` 或 `"pkg.utils"`，不会触发入口副作用。

## 导入流程：查找、创建与缓存 { #import }

遇到 `import` 语句时，Python 导入系统按固定三阶段工作；排查同名文件遮蔽标准库问题时，检查 `module.__file__` 或 `module.__spec__` 最直接。

### 第一阶段：`sys.modules` 全局缓存查表

解释器先以完全限定名（如 `"pkg.mod"`）在 `sys.modules` 字典中做一次 `O(1)` 查找：

- **缓存命中**：若键已存在且值非 `None`，立即返回该模块对象并绑定到当前作用域，不再读取磁盘或执行代码。这也是 Python 中常用模块直接充当进程内单例的原因。
- **缓存未命中**：进入查找协议阶段。

### 第二阶段：`sys.meta_path` 查找并生成 `ModuleSpec`

缓存未命中时，解释器依次遍历 `sys.meta_path` 中的元路径查找器，调用 `finder.find_spec(fullname, path, target=None)`。查找器只负责定位模块并生成规格对象 `ModuleSpec`，不执行模块代码。默认包含三个查找器：

1. **`BuiltinImporter`**：查找编译进解释器二进制的 C 内置模块（如 `sys`、`time`、`gc`）。
2. **`FrozenImporter`**：查找冻结在解释器内部的 Python 启动与核心标准库模块（如 `_frozen_importlib`；Python 3.11+ 冻结了大量启动期核心模块以提速）。
3. **`PathFinder`**：沿搜索路径查找磁盘或压缩包中的模块——顶层模块查 `sys.path`，包内子模块查父包的 `parent.__path__`，再借助 `sys.path_hooks`（支持目录、`.zip` 等）匹配包目录、`.py`、`.pyc` 或 `.so`/`.pyd` 扩展。

若所有查找器均返回 `None`，解释器抛出 `ModuleNotFoundError`（`ImportError` 的子类）。

### 第三阶段：先登记空模块，再执行代码

拿到 `ModuleSpec` 后，`spec.loader` 分两步完成构建：

1. **创建并先行登记**：调用 `loader.create_module(spec)` 创建空模块壳并初始化 `__name__`、`__package__`、`__spec__` 等元数据，随后在执行任何顶层代码**之前**，立即写入 `sys.modules[fullname] = module`。
2. **执行模块代码**：调用 `loader.exec_module(module)`，在 `module.__dict__` 中自上而下执行源码。若执行期间抛出未捕获异常，解释器会删除刚才预登记的 `sys.modules[fullname]` 记录，再将异常向上抛出。

```python
import sys
import types

# 模块执行期间，自身已经存在于 sys.modules 中
current = sys.modules[__name__]
print(isinstance(current, types.ModuleType), current.__name__ == __name__)
```

输出：

```text
True True
```

> 之所以先登记空模块再执行代码，是为了防止 A 导入 B、B 又导入 A 时陷入无限递归（`RecursionError`）。当 B 回头导入 A 时，查 `sys.modules["A"]` 会直接命中这个尚未执行完的模块对象。后文循环导入的“半初始化模块”报错，根源也在于此。

### `sys.path` 搜索路径的初始化顺序

`PathFinder` 搜索顶层模块时按顺序遍历 `sys.path`（`list[str]`），解释器启动时通常按以下次序组装：

1. **入口目录或当前工作目录**：
   - 运行 `python /app/run.py` 时，`sys.path[0]` 为 `"/app"`。若传入 Python 3.11+ 的 `-P` 参数或设置 `PYTHONSAFEPATH=1`，则不再自动注入脚本目录或当前目录，可防止当前目录下的 `random.py` 之类的同名文件劫持标准库。
   - 运行 `python -m pkg.run` 或交互式 REPL 时，`sys.path[0]` 为 `""`（表示当前工作目录）。
2. **`PYTHONPATH` 环境变量**：按系统路径分隔符拆分后插入。
3. **标准库与动态扩展目录**：例如 `lib/python3.14` 和 `lib-dynload`。
4. **`site-packages` 目录**：由启动时自动导入的 `site` 模块处理 `.pth` 文件，并追加当前虚拟环境对应的第三方包路径。

### 字节码缓存（`__pycache__` 与 `.pyc`）

首次导入 `.py` 文件时，CPython 会在同目录的 `__pycache__/` 下写出编译好的字节码缓存文件，避免下次导入重复做词法分析、语法树解析与编译（`.pyc` 只加快导入加载速度，不提升运行期执行速度）：

- **版本隔离命名（PEP 3147）**：例如 CPython 3.14 编译 `utils.py` 会生成 `__pycache__/utils.cpython-314.pyc`，多版本 Python 共存互不干扰。
- **两种失效校验策略**：`.pyc` 头部占 16 字节（4 字节魔数 + 4 字节标志位 + 8 字节校验值）：
  1. **时间戳校验（默认）**：记录 `.py` 的修改时间（`mtime`）和文件大小（`size`）；下次导入若一致则直接复用 `.pyc`。
  2. **内容哈希校验（PEP 552）**：在容器构建或 CI 环境中文件时间戳容易被重置，使用 `py_compile` 指定 `--invalidation-mode` 可在头部改为存储源文件内容的 SipHash-2-4 哈希值，实现可重现构建。

### `importlib` 动态导入与 `reload()` 的局限

当模块名在运行期才确定（如插件系统或配置驱动路由）时，应使用 `importlib.import_module(name, package=None)`，而不要调用供解释器内部使用的 `__import__()`：

```python
import importlib

math_mod = importlib.import_module("math")
path_mod = importlib.import_module(".path", package="os")
print(math_mod.gcd(12, 18), hasattr(path_mod, "join"))
```

输出：

```text
6 True
```

`importlib.reload(module)` 可以在不重启进程的情况下重新执行已加载模块，但在生产代码中有两个明显局限：

1. **复用原有 `__dict__`**：旧模块中被删掉的符号仍会残留在 `module.__dict__` 里。
2. **已存在的绑定不会更新**：其他模块先前通过 `from mod import SomeClass` 拿到的名字仍指向重载前的旧类，会导致 `isinstance(old_obj, mod.SomeClass)` 返回 `False`。

## 绝对导入、相对导入与包结构

### `import mod` 与 `from mod import name` 的绑定差异

两种语句都会完整加载 `mod` 并写入 `sys.modules["mod"]`，但在当前作用域的绑定方式不同：

- **`import mod`**：只在当前作用域绑定模块对象 `mod`。后续访问 `mod.CURRENT_USER` 每次都在运行期查 `mod.__dict__`。
- **`from mod import CURRENT_USER`**：在导入那一刻把 `mod.CURRENT_USER` 当时指向的对象直接绑定到当前作用域的局部变量 `CURRENT_USER`。

如果模块里存在运行期会被重新赋值的全局状态，`from ... import ...` 会导致跨模块失步：

```python
import types

config_mod = types.ModuleType("config_mod")
config_mod.CURRENT_USER = "guest"
config_mod.ALLOW_LIST = ["admin"]

# 模拟另一模块执行：from config_mod import CURRENT_USER, ALLOW_LIST
local_user = config_mod.CURRENT_USER
local_allow = config_mod.ALLOW_LIST

# 对不可变对象重新绑定赋值 -> local_user 仍指向旧值 "guest"
config_mod.CURRENT_USER = "alice"
# 对可变对象原地修改 -> 双方指向同一列表，结果同步
config_mod.ALLOW_LIST.append("alice")

print("模块值 vs 局部绑定:", config_mod.CURRENT_USER, local_user)
print("可变列表同步:", local_allow)
```

输出：

```text
模块值 vs 局部绑定: alice guest
可变列表同步: ['admin', 'alice']
```

因此，需要共享运行期可重绑定状态的模块，调用方应使用 `import config_mod` 并通过 `config_mod.CURRENT_USER` 访问。

### 常规包结构与 `__init__.py`

运行时拥有 `__path__` 属性的模块对象即被视为包。常规包（Regular Package）对应包含 `__init__.py` 的目录：

```text
my_project/
└── analytics/
    ├── __init__.py
    ├── core.py
    └── exporters/
        ├── __init__.py
        └── csv_ext.py
```

执行 `import analytics.exporters.csv_ext` 时，Python 自顶向下依次执行各级父包的 `__init__.py`：`analytics/__init__.py` -> `analytics/exporters/__init__.py` -> `analytics/exporters/csv_ext.py`，并把子包和子模块挂载为上级包的属性。

在库设计中，`__init__.py` 通常充当门面（Facade）：只做少量重导出（例如 `from .core import Engine`），让外部用户直接写 `from analytics import Engine`，不必依赖内部目录层级。

### 绝对导入与显式相对导入

包内子模块相互引用时有两种写法：

- **绝对导入**：从 `sys.path` 下的顶层包名写起，例如 `from analytics.exporters import csv_ext`。
- **显式相对导入**：以点号 `.` 表示相对 `__package__` 的位置偏移，只能配合 `from ... import ...`（不能写 `import .core`）。单点 `.` 表示当前所在包，双点 `..` 表示上一级父包。

| 对比维度 | 绝对导入（`from pkg.sub import mod`） | 显式相对导入（`from .sub import mod`） |
| :--- | :--- | :--- |
| 可读性 | 任何位置都能看清完整模块归属（PEP 8 推荐默认风格） | 在同子包内简短清晰；超过两层（`...`）后难以阅读 |
| 包重命名成本 | 顶层包改名时需同步替换包内路径 | 只要包内相对结构不变，顶层包改名或整体迁移无需改动内部导入 |
| 解析依据 | 从 `sys.path` 顶层向下查找 | 严格依赖当前模块的 `__package__` 属性 |
| 适用场景 | 跨顶层领域调用、应用业务代码、跨多层目录引用 | 紧耦合的兄弟模块互引、`__init__.py` 汇聚本包子模块 |

### `attempted relative import with no known parent package` 排查

当 `analytics/exporters/csv_ext.py` 中写了 `from ..core import Engine`，如果在终端直接运行 `python analytics/exporters/csv_ext.py`，会立即抛出：

```text
ImportError: attempted relative import with no known parent package
```

原因在于文件路径启动方式会同时做两件事：一是把子目录 `analytics/exporters/` 放进 `sys.path[0]`，二是将入口模块的 `__name__` 设为 `"__main__"`、将 `__package__` 设为 `None`。执行相对导入时，解释器看不到当前文件所属的包，也就无从解析 `..core`。

标准做法是从项目根目录（顶层包 `analytics` 所在的父目录）使用 `-m` 以模块名启动：

```sh
# 从项目根目录运行，保留完整包上下文
python -m analytics.exporters.csv_ext
```

使用 `-m` 运行时，当前工作目录进入 `sys.path[0]`，父包按正常流程加载，虽然入口模块的 `__name__` 仍是 `"__main__"`，但 `__package__` 被正确设为 `"analytics.exporters"`，`__spec__.name` 为 `"analytics.exporters.csv_ext"`，相对导入与绝对导入都能正常工作。

## 公开接口、惰性导出与命名空间包 { #all }

### `__all__` 与单下划线约定

在模块或包的 `__init__.py` 顶层定义 `__all__ = [...]`（字符串列表或元组）有两个作用：

1. **控制通配符导入**：外部执行 `from module import *` 时，只导出 `__all__` 中列出的名字（不会把模块内顺手导入的 `os`、`typing` 暴露出去）。需要注意，`__all__` 无法阻止显式访问 `module._internal` 或 `from module import _internal`。
2. **声明公开 API 重导出**：在 `pyright` 或 `mypy --no-implicit-reexport` 下，`__init__.py` 中导入的符号只有列入 `__all__`（或显式写成 `from .core import Engine as Engine`），才会被静态检查器视为该包的公开导出。

未定义 `__all__` 时，`from module import *` 默认导出模块命名空间中所有不以单下划线 `_` 开头的名字。将内部辅助函数和常量命名为 `_parse_header`、`_DEFAULT_TIMEOUT`，既明确传达内部实现边界，也能防止它们被通配符导入泄露。

### 模块级 `__getattr__` 与 `__dir__`（PEP 562）

如果一个大型包包含几十个重量级子模块，在 `__init__.py` 里全部预先导入会显著拖慢启动时间。Python 3.7+（PEP 562）支持在模块顶层定义 `__getattr__(name: str)` 和 `__dir__() -> list[str]`：

- 访问 `module.attr` 且 `"attr"` 不在 `module.__dict__` 中时，解释器自动调用模块级的 `__getattr__("attr")`。
- 在 `__getattr__` 中用 `importlib.import_module()` 按需加载目标子模块并写回 `globals()[name]`，第二次访问就直接命中 `module.__dict__`，不再进入 `__getattr__`。
- 也可以在 `__getattr__` 中拦截已废弃的旧属性名，发出 `DeprecationWarning` 后转发到新名字。

```python
import types
import warnings

lazy_pkg = types.ModuleType("lazy_pkg")

pkg_code = """
import importlib
import warnings

__all__ = ["json", "decimals"]
_LAZY_SUBMODULES = {"json": "json", "decimals": "decimal"}

def __getattr__(name: str):
    if name in _LAZY_SUBMODULES:
        mod = importlib.import_module(_LAZY_SUBMODULES[name])
        globals()[name] = mod
        return mod
    if name == "old_json":
        warnings.warn("'old_json' is deprecated, use 'json'", DeprecationWarning, stacklevel=2)
        return __getattr__("json")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_SUBMODULES))
"""

exec(pkg_code, lazy_pkg.__dict__)

print("访问前在 __dict__ 中:", "json" in lazy_pkg.__dict__)
print("惰性调用:", lazy_pkg.json.dumps({"ok": True}))
print("访问后在 __dict__ 中:", "json" in lazy_pkg.__dict__)
print("dir 包含惰性项:", "decimals" in dir(lazy_pkg))
```

输出：

```text
访问前在 __dict__ 中: False
惰性调用: {"ok": true}
访问后在 __dict__ 中: True
dir 包含惰性项: True
```

### 命名空间包（PEP 420）

Python 3.3+ 支持不放 `__init__.py` 的**命名空间包（Namespace Package）**。当 `PathFinder` 在 `sys.path` 的多个位置发现同名目录（例如 `/path_a/company_plugins/auth/` 和 `/path_b/company_plugins/billing/`），且顶层目录都没有 `__init__.py` 时，导入系统会将它们自动合并为同一个逻辑包 `company_plugins`：

- 其 `__path__` 是可动态更新的 `_NamespacePath`，汇总所有匹配目录；
- 其 `__file__` 为 `None`。

这适合将大型插件生态（如 `google.cloud.*`、`opentelemetry.instrumentation.*`）拆分成多个独立发布的 Wheel 包，同时共享同一顶层命名空间。

| 特性对比 | 常规包（Regular Package） | 命名空间包（Namespace Package，PEP 420） |
| :--- | :--- | :--- |
| 标识文件 | 目录内包含 `__init__.py` | 目录内不含 `__init__.py` |
| 物理分布 | 整个包树位于单一目录 | 可跨 `sys.path` 下多个独立目录或独立安装包合并 |
| `__file__` 属性 | 指向 `pkg/__init__.py` 路径 | `None` |
| 初始化逻辑 | 导入时执行 `__init__.py` | 无顶层初始化代码，仅聚合 `__path__` |

## 循环导入的成因与拆解方案 { #circular-imports }

### 循环导入的真实失败时序

因为导入系统在执行代码前就已把空模块写入 `sys.modules`，循环导入**不会**造成无限递归 `RecursionError`。真正的报错原因是：**模块 B 在导入期立即读取了尚未执行完的“半初始化模块 A”里的属性**。

看下面两个互相导入的文件：

```python
# --- a.py ---
from b import func_b   # T2: a.py 停在第 1 行去加载 b.py，此时 func_a 尚未定义

def func_a():
    return "A"

# --- b.py ---
from a import func_a   # T4: 命中半成品 sys.modules["a"]，读取 func_a 失败

def func_b():
    return func_a()
```

完整执行时序如下：

| 时刻 | 动作 | `sys.modules` 与模块字典状态 | 结果 |
| :--- | :--- | :--- | :--- |
| T1 | 导入 `a` | 注册空模块 `sys.modules["a"]`，开始执行 `a.py` | `a.__dict__` 中尚无 `func_a` |
| T2 | `a.py` 执行 `from b import func_b` | `sys.modules` 无 `"b"`，`a.py` 暂停在第 1 行转去加载 `b` | `a` 停在半初始化状态 |
| T3 | 导入 `b` | 注册空模块 `sys.modules["b"]`，开始执行 `b.py` | `b.__dict__` 中尚无 `func_b` |
| T4 | `b.py` 执行 `from a import func_a` | 命中 T1 的半成品 `a`，查 `a.__dict__["func_a"]` 缺失 | 抛出 `ImportError: cannot import name 'func_a' from partially initialized module 'a' (most likely due to a circular import)` |

### 四种拆解方案与取舍

理解 T1–T4 的时序后，拆解循环导入对应四条清晰路径：

1. **重构为有向无环图（DAG）**：把两个模块共同依赖的数据模型、常量、异常或 `Protocol` 下沉到第三个基础模块（如 `base.py` / `types.py`），或通过参数注入协作对象，从架构上消除双向依赖。
2. **改用 `import mod`，把属性读取推迟到调用时**：把 `from a import func_a` 改成 `import a`，在 `func_b()` 内部再写 `a.func_a()`。在 T4 时刻，`import a` 只需拿到 `sys.modules["a"]` 的引用，不需要立刻查 `func_a`；等两个模块顶层都执行完毕后再调用 `func_b()`，属性已经就绪。
3. **函数内局部导入**：把 `from a import func_a` 移进真正用到它的函数体中。模块导入期只定义函数不执行函数体，等到调用函数时模块早已初始化完成，此时的局部导入只是一次 `sys.modules` 哈希查表。
4. **纯类型依赖使用 `typing.TYPE_CHECKING`**：若两个模块在运行时并不互调，仅为了给函数或类写类型注解而互相引用，可以把导入放进 `if TYPE_CHECKING:` 块（静态检查器将其视为 `True`，运行期恒为 `False`）。在 Python 3.12–3.13 中需在文件首行配合 `from __future__ import annotations`（PEP 563）延迟注解求值；自 Python 3.14（PEP 649 / 749）起，函数与类的注解默认即延迟求值，即使不写 `from __future__ import annotations` 也不会在定义期触发 `NameError`。

```python
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def format_tags(tags: Sequence[str]) -> str:
    return ",".join(tags)


print("运行时 TYPE_CHECKING:", TYPE_CHECKING)
print(format_tags(["python", "import"]))
```

输出：

```text
运行时 TYPE_CHECKING: False
python,import
```

| 拆解方案 | 适用场景 | 优点 | 局限性 |
| :--- | :--- | :--- | :--- |
| 提取公共层重构为 DAG | 新代码与核心业务模块 | 消除双向耦合，依赖层次清晰 | 遗留大型代码库改造范围较大 |
| 顶层改用 `import mod` | 仅在函数体内部互相调用 | 保留顶层导入习惯，改动小 | 若在模块顶层（如类继承 `class B(a.A):`）立即访问属性仍会失败 |
| 函数内局部导入 | 遗留代码临时解耦或延迟加载重型依赖 | 改动最小，推迟到运行期 | 违背 PEP 8 顶层导入惯例，依赖不够直观 |
| `TYPE_CHECKING` 延迟注解 | 仅因类型注解产生循环引用 | 零运行期导入开销，静态检查完整 | 不能用于运行期实例化或 `isinstance()` |

## 习题

??? question "习题 1：模拟 `sys.modules` 缓存与先行登记回滚"

    编写函数 `load_in_memory_module(name: str, source_code: str) -> types.ModuleType`，模拟 Python 导入流程的核心语义：

    1. 若 `name` 已在 `sys.modules` 中，直接返回已缓存模块，不重复执行 `source_code`。
    2. 未命中时创建 `types.ModuleType(name)`，在执行 `exec(source_code, mod.__dict__)` **之前**先登记到 `sys.modules[name]`。
    3. 若 `exec` 抛出任何异常，从 `sys.modules` 中移除该半成品记录，并原样重新抛出异常。

    ??? note "参考解答"

        按“查缓存 -> 预登记 -> `try ... exec` -> 失败回滚清理并裸 `raise`”的顺序实现，并在测试结束后清理临时模块名。

        ```python
        import sys
        import types


        def load_in_memory_module(name: str, source_code: str) -> types.ModuleType:
            if name in sys.modules:
                return sys.modules[name]

            mod = types.ModuleType(name)
            sys.modules[name] = mod
            try:
                exec(source_code, mod.__dict__)
            except Exception:
                sys.modules.pop(name, None)
                raise
            return mod


        mod_name = "_demo_virtual_mod"
        bad_name = "_demo_broken_mod"
        sys.modules.pop(mod_name, None)

        try:
            code = "import sys\nSELF_IN_CACHE = (__name__ in sys.modules)\nCOUNTER = 1"
            m1 = load_in_memory_module(mod_name, code)
            m2 = load_in_memory_module(mod_name, "COUNTER = 999")
            print("自检登记:", m1.SELF_IN_CACHE, "缓存命中:", m1 is m2, "COUNTER:", m2.COUNTER)
        finally:
            sys.modules.pop(mod_name, None)

        try:
            load_in_memory_module(bad_name, "X = 1 / 0")
        except ZeroDivisionError:
            print("失败后已回滚清理:", bad_name not in sys.modules)
        ```

        输出：

        ```text
        自检登记: True 缓存命中: True COUNTER: 1
        失败后已回滚清理: True
        ```

??? question "习题 2：用 PEP 562 实现带缓存计数与废弃别名转发的模块门面"

    动态创建一个 `types.ModuleType("facade_mod")`，在其中实现模块级 `__getattr__` 与 `__dir__`：

    1. 维护惰性映射 `_LAZY_TARGETS = {"Path": ("pathlib", "Path"), "deque": ("collections", "deque")}`：首次访问属性时动态导入目标对象，写入 `globals()[name]` 缓存，并递增模块计数器 `LOAD_COUNT`；二次访问直接命中缓存，`LOAD_COUNT` 不再增加。
    2. 维护废弃别名 `_DEPRECATED_ALIASES = {"FifoQueue": "deque"}`：访问 `facade_mod.FifoQueue` 时发出 `DeprecationWarning`（`stacklevel=2`）并转发返回 `deque`。
    3. 访问未知属性时抛出 `AttributeError`。

    ??? note "参考解答"

        在 `__getattr__` 中先处理废弃别名（发出警告后从当前模块重新获取目标属性，避免重复加载），再处理 `_LAZY_TARGETS` 并写回 `globals()` 缓存。

        ```python
        import types
        import warnings

        facade_mod = types.ModuleType("facade_mod")
        facade_code = """
        import importlib
        import warnings

        LOAD_COUNT = 0
        _LAZY_TARGETS = {
            "Path": ("pathlib", "Path"),
            "deque": ("collections", "deque"),
        }
        _DEPRECATED_ALIASES = {"FifoQueue": "deque"}

        def __getattr__(name: str):
            global LOAD_COUNT
            if name in _DEPRECATED_ALIASES:
                new_name = _DEPRECATED_ALIASES[name]
                warnings.warn(
                    f"{name!r} is deprecated, use {new_name!r} instead",
                    DeprecationWarning,
                    stacklevel=2,
                )
                return globals()[new_name] if new_name in globals() else __getattr__(new_name)

            if name in _LAZY_TARGETS:
                mod_name, attr_name = _LAZY_TARGETS[name]
                LOAD_COUNT += 1
                target = getattr(importlib.import_module(mod_name), attr_name)
                globals()[name] = target
                return target

            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

        def __dir__() -> list[str]:
            return sorted(set(globals()) | set(_LAZY_TARGETS))
        """

        exec(facade_code, facade_mod.__dict__)

        _ = facade_mod.Path
        _ = facade_mod.Path
        print("访问两次 Path 后 LOAD_COUNT:", facade_mod.LOAD_COUNT)

        with warnings.catch_warnings(record=True) as recorded:
            warnings.simplefilter("always", DeprecationWarning)
            cls_dq = facade_mod.FifoQueue

        print("转发类型:", cls_dq.__name__, "告警:", recorded[0].message)
        ```

        输出：

        ```text
        访问两次 Path 后 LOAD_COUNT: 1
        转发类型: deque 告警: 'FifoQueue' is deprecated, use 'deque' instead
        ```

??? question "习题 3：修复跨模块状态失步与循环导入"

    有两个相互协作的模块 `state_store`（维护全局 `CURRENT_TOKEN` 和 `set_token()`）与 `worker`（提供 `validate_token_format()` 和 `build_auth_header()`）：

    - 原代码在 `worker` 中写了 `from state_store import CURRENT_TOKEN`，导致 `state_store.set_token("secret_v2")` 执行后，`worker.build_auth_header()` 仍返回旧令牌。
    - 同时两个模块在顶层用 `from ... import ...` 互引函数，导入时触发半初始化模块报错。

    请用两个内存模块演示如何只靠修改导入方式同时解决这两个问题。

    ??? note "参考解答"

        双方顶层都改为 `import <module>`，在函数内部通过模块对象属性访问 `worker.validate_token_format(...)` 与 `state_store.CURRENT_TOKEN`。这样导入期无需立即查找对方属性（消除循环导入崩溃），运行期每次读取 `state_store.CURRENT_TOKEN` 也能拿到重绑定后的最新值。

        ```python
        import sys
        import types

        state_store_code = """
        import _ex3_worker as worker

        CURRENT_TOKEN = "init_token"

        def set_token(new_token: str) -> None:
            global CURRENT_TOKEN
            if not worker.validate_token_format(new_token):
                raise ValueError("Invalid token format")
            CURRENT_TOKEN = new_token
        """

        worker_code = """
        import _ex3_state_store as state_store

        def validate_token_format(token: str) -> bool:
            return token.startswith("secret_")

        def build_auth_header() -> str:
            return f"Bearer {state_store.CURRENT_TOKEN}"
        """

        m_store = types.ModuleType("_ex3_state_store")
        m_worker = types.ModuleType("_ex3_worker")
        sys.modules["_ex3_state_store"] = m_store
        sys.modules["_ex3_worker"] = m_worker

        try:
            exec(state_store_code, m_store.__dict__)
            exec(worker_code, m_worker.__dict__)
            print("更新前:", m_worker.build_auth_header())
            m_store.set_token("secret_v2")
            print("更新后:", m_worker.build_auth_header())
        finally:
            sys.modules.pop("_ex3_state_store", None)
            sys.modules.pop("_ex3_worker", None)
        ```

        输出：

        ```text
        更新前: Bearer init_token
        更新后: Bearer secret_v2
        ```

## 参考资料

- [Python 官方文档 — 导入系统（The import system）](https://docs.python.org/3/reference/import.html)
- [Python 官方文档 — `importlib` 导入系统实现](https://docs.python.org/3/library/importlib.html)
- [PEP 420 — Implicit Namespace Packages](https://peps.python.org/pep-0420/)
- [PEP 451 — A ModuleSpec Type for the Import System](https://peps.python.org/pep-0451/)
- [PEP 552 — Deterministic pycs](https://peps.python.org/pep-0552/)
- [PEP 562 — Module `__getattr__` and `__dir__`](https://peps.python.org/pep-0562/)
