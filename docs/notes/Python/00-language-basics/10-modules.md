# 模块与导入

本文介绍 Python 模块的组织方式、各类 `import` 语法、`sys.modules` 缓存机制、`__name__ == "__main__"` 入口保护、模块搜索路径 `sys.path`、两种导入方式的名字绑定差异，以及循环导入和常见导入错误的排查方法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

当一段规则或工具函数需要在多个脚本中共用时，把它们放进单独的 `.py` 文件，其他脚本再按名称引入。这样一个可被导入的 Python 源文件就是一个**模块**（module）。

## 创建与导入模块

在同一个空目录中创建两个文件。先写 `pricing.py`：

```python
def apply_discount(price, rate=0.1):
    return round(price * (1 - rate), 2)


def tax_included(price, tax=0.13):
    return round(price * (1 + tax), 2)
```

再在同一目录创建 `checkout.py`，导入并使用它：

```python
import pricing

discounted = pricing.apply_discount(200)
print(discounted)
print(pricing.tax_included(discounted))
```

运行 `checkout.py` 的输出：

```text
180.0
203.4
```

`import pricing` 写的是模块名，省略 `.py` 后缀。导入完成后，当前作用域新增名字 `pricing`，它指向对应的模块对象，通过 `pricing.apply_discount` 访问其中的函数。

### 常见导入语法对比

| 写法 | 当前作用域绑定的名字 | 适用场景 |
| --- | --- | --- |
| `import pricing` | `pricing`（模块对象） | 保留命名空间前缀，长脚本中一眼能看出函数来源 |
| `import pricing as pr` | `pr`（模块别名） | 模块名较长，或按社区惯例简写（如 `import numpy as np`） |
| `from pricing import apply_discount` | `apply_discount`（具体属性） | 高频调用少量函数或类，缩短调用写法 |
| `from pricing import apply_discount as discount` | `discount`（属性别名） | 避免与当前文件已有名字冲突 |
| `from pricing import *` | 模块中公开的全部名字 | 仅限交互式探索；正式代码不建议使用 |

使用 `from mod import *` 会把大量未知名字引入当前作用域，既可能静默覆盖同名变量，也让静态检查工具难以追踪来源。如果模块确实需要对外声明公开接口，可以在模块顶层定义字符串列表 `__all__ = ["apply_discount", "tax_included"]`，它同时决定 `import *` 的导出范围，也是给读者的公开 API 清单。

按 PEP 8 约定，文件顶部的导入语句通常分为三组，组间空一行：

1. 标准库模块（如 `import sys`、`from pathlib import Path`）；
2. 第三方库模块（如 `import httpx`）；
3. 当前项目的本地模块（如 `import pricing`）。

## 导入时的执行过程与 `sys.modules` 缓存

执行 `import pricing` 时，Python 按以下顺序处理：

1. 先查全局缓存字典 `sys.modules`：如果键 `"pricing"` 已存在，直接取出该模块对象并绑定名字，**不再重新执行文件**；
2. 缓存未命中时，通过查找器沿 `sys.path` 定位对应的 `.py` 文件（或内置/扩展模块）；
3. 创建一个新的 `module` 对象，先将其放入 `sys.modules["pricing"]`；
4. 自上而下执行 `pricing.py` 中的顶层语句（包括 `def`、`class` 和顶层赋值，函数体等到被调用时才运行）；
5. 在调用方作用域中绑定对应名字。

将 `pricing.py` 临时改成下面这样（加入一条加载提示与入口保护），可以观察加载时机：

```python
print("加载模块:", __name__)


def apply_discount(price, rate=0.1):
    return round(price * (1 - rate), 2)


def main():
    print("示例折后价:", apply_discount(200))


if __name__ == "__main__":
    main()
```

在同一目录编写 `checkout.py`：

```python
import pricing
import pricing as rules

print("是否为同一模块对象:", pricing is rules)
print("折后价:", rules.apply_discount(100))
```

在终端分别运行两个文件（每次运行都是独立的新进程），输出对比如下：

| 启动命令 | 依次打印的内容 |
| --- | --- |
| `python3 pricing.py` | `加载模块: __main__`、`示例折后价: 180.0` |
| `python3 checkout.py` | `加载模块: pricing`、`是否为同一模块对象: True`、`折后价: 90.0` |

尽管 `checkout.py` 导入了两次，`"加载模块: pricing"` 只出现一次，`pricing is rules` 为 `True`，`as rules` 只是在当前文件绑定了另一个指向同一模块对象的名字。正式模块里应去掉顶层 `print`，避免导入时产生意外输出。

### `__name__ == "__main__"` 入口保护

每个模块在运行时都有内置属性 `__name__`：

- 作为主程序直接启动时（如 `python3 pricing.py`），它的 `__name__` 被设为 `"__main__"`；
- 被其他文件通过 `import` 加载时，它的 `__name__` 是模块名（如 `"pricing"`）。

把命令行解析、读写文件、打印结果或演示调用放进 `main()` 函数，并用 `if __name__ == "__main__": main()` 包起来，就能保证模块既可以直接运行，又能安全地被测试或其他脚本导入。

### 交互式环境中的缓存与重新加载

在交互式 REPL（或 Notebook）中修改磁盘上的 `.py` 文件后，再次执行 `import pricing` 仍会命中 `sys.modules` 缓存，看不到最新修改。调试时可以使用 `importlib.reload(pricing)` 强制重新执行该模块，但需要注意：`reload` 只更新模块对象本身的属性，不会更新之前已经通过 `from pricing import apply_discount` 绑定到局部的旧引用。最稳妥的验证方式仍是启动新进程运行脚本。

## 模块搜索路径 `sys.path` 与同名遮挡

当缓存未命中时，Python 按 `sys.path` 列表中的目录顺序依次搜索模块，通常包含：

1. 启动脚本所在目录（若以 `python3 -m ...` 或交互模式启动，则是当前工作目录）；
2. 环境变量 `PYTHONPATH` 中指定的目录；
3. Python 标准库目录；
4. 当前环境的第三方包目录 `site-packages`。

如果项目目录里恰好有一个文件叫 `random.py`、`json.py` 或 `logging.py`，因为脚本目录排在标准库前面，`import random` 会优先加载你自己的文件，导致 `AttributeError: module 'random' has no attribute 'randint'` 这类困惑报错。

排查导入来源时，直接打印解释器路径与模块的 `__file__` 属性，或用 `importlib.util.find_spec` 在**不执行模块代码**的前提下探测解析结果：

```python
import importlib.util
import sys

print("解释器:", sys.executable)
print("json 是否为标准库:", "json" in sys.stdlib_module_names)

spec = importlib.util.find_spec("json")
print("json 位置:", spec.origin if spec else "未找到")
```

输出（路径随系统与安装方式而异）：

```text
解释器: /usr/local/bin/python3
json 是否为标准库: True
json 位置: /usr/local/lib/python3.14/json/__init__.py
```

`sys.stdlib_module_names`（Python 3.10+）收录了全部标准库顶层模块名，起名时可借此避开冲突。如果启动脚本时希望禁止自动把脚本目录或当前目录加入 `sys.path`（防止同名文件意外遮挡），Python 3.11+ 支持 `-P` 命令行参数或环境变量 `PYTHONSAFEPATH=1`。

## `import mod` 与 `from mod import name` 的绑定差异

这两种写法不仅影响代码风格，更影响**模块属性被重新赋值时的可见性**。

在同目录准备 `settings.py`：

```python
TIMEOUT = 5
ALLOWED_HOSTS = ["127.0.0.1"]
```

再编写 `show_settings.py` 并运行：

```python
import settings
from settings import ALLOWED_HOSTS, TIMEOUT

settings.TIMEOUT = 30
settings.ALLOWED_HOSTS.append("localhost")

print("模块属性:", settings.TIMEOUT, settings.ALLOWED_HOSTS)
print("直接导入:", TIMEOUT, ALLOWED_HOSTS)
```

输出：

```text
模块属性: 30 ['127.0.0.1', 'localhost']
直接导入: 5 ['127.0.0.1', 'localhost']
```

原因在于名字绑定规则：

- `from settings import TIMEOUT` 把导入那一刻 `settings.TIMEOUT` 指向的整数对象 `5` 绑定到当前模块的局部名字 `TIMEOUT`。随后 `settings.TIMEOUT = 30` 只是把 `settings` 模块里的属性重新指向了 `30`，并没有改动当前模块的 `TIMEOUT`；
- `ALLOWED_HOSTS` 指向的是同一个可变列表对象，调用 `.append()` 原地修改了这个列表，所以两边看到的内容一致；但如果执行的是 `settings.ALLOWED_HOSTS = ["example.com"]`（重新赋值），`from` 导入的局部名字仍指向旧列表。
- 修改模块属性只影响当前运行进程的内存，退出进程后源文件 `settings.py` 内容不变。

因此，如果某个配置值在运行期会被更新，或者在测试中需要用补丁替换，应优先写 `import settings` 并通过 `settings.TIMEOUT` 访问。

## 循环导入与常见导入错误排查

| 异常类型 | 常见原因 | 排查方向 |
| --- | --- | --- |
| `ModuleNotFoundError` | 找不到指定模块 | 核对拼写、工作目录、`sys.path`、虚拟环境是否一致 |
| `ImportError: cannot import name '...'` | 模块中无此名字，或存在循环导入 | 核对目标名字是否已定义，检查是否出现两个文件顶层互相 `from ... import` |
| `AttributeError: module '...' has no attribute '...'` | 导入到了错误文件，或属性拼写错误 | 打印 `mod.__file__`，排查项目内是否建了与标准库同名的文件 |

### 理解并化解循环导入

当 `a.py` 与 `b.py` 在顶层互相导入时，就会触发循环导入问题。回忆前面的加载步骤：Python 在执行 `a.py` 之前已经把空的 `a` 模块放入 `sys.modules`。如果 `a.py` 在定义 `helper` 之前先执行 `import b`，而 `b.py` 顶层又执行 `from a import helper`，此时 `a` 虽在缓存中但尚未执行到 `def helper`，于是立即报错 `ImportError: cannot import name 'helper' from partially initialized module 'a' (most likely due to a circular import)`。

常见化解方式有三种：

1. **提取公共模块**（最推荐）：把两个模块都需要的数据结构或工具函数抽到第三个模块 `common.py`，让 `a` 和 `b` 单向依赖 `common`；
2. **推迟属性解析或导入时机**：改用顶层 `import a` 并在函数体内通过 `a.helper()` 访问，或者把仅在某函数内用到的导入移入该函数体；
3. **仅类型标注依赖时使用 `TYPE_CHECKING`**：如果一方导入另一方只是为了写类型注解，将导入放入 `if typing.TYPE_CHECKING:` 分支中（见[类型提示](17-type-hints.md)）。

将多个相关模块进一步按目录组织为层级结构，见下一篇[包与第三方库](11-packages.md)；更深入的导入钩子与查找器协议见[模块、包与导入系统](../01-language/09-modules-and-packages.md)。

## 习题

??? question "习题 1：给配置模块添加入口保护并验证单次加载"

    创建 `config.py`，在其中定义 `DEFAULT_TIMEOUT = 10` 并打印 `"加载配置"`，再添加入口保护块，使得：

    - 直接运行 `python3 config.py` 时，输出 `"加载配置"` 与 `"默认超时: 10"`；
    - 在同目录的 `client.py` 中分别用 `import config`、`import config as cfg` 和 `from config import DEFAULT_TIMEOUT` 导入三次并打印 `cfg is config`，运行时 `"加载配置"` 只允许出现一次，且不打印 `"默认超时: 10"`。

    ??? note "参考解答"

        `config.py`：

        ```python
        DEFAULT_TIMEOUT = 10
        print("加载配置")

        if __name__ == "__main__":
            print("默认超时:", DEFAULT_TIMEOUT)
        ```

        `client.py`：

        ```python
        import config
        import config as cfg
        from config import DEFAULT_TIMEOUT

        print(cfg is config, DEFAULT_TIMEOUT)
        ```

        运行 `python3 client.py` 输出：

        ```text
        加载配置
        True 10
        ```

        三次导入共用 `sys.modules["config"]` 中的同一个模块对象，因此顶层代码只执行一次；入口保护块在导入时 `__name__ == "config"`，不会执行。实际项目中应删除顶层 `print("加载配置")`。

??? question "习题 2：分析模块重绑定与可变容器共享"

    假设 `state.py` 的内容为：

    ```python
    RETRIES = 3
    ENDPOINTS = ["primary"]
    ```

    分析下面脚本运行后的输出，并说明每一行的原因：

    ```python
    import state
    from state import ENDPOINTS, RETRIES

    state.RETRIES = 5
    state.ENDPOINTS.append("backup")
    print(state.RETRIES, RETRIES)
    print(state.ENDPOINTS, ENDPOINTS)

    state.ENDPOINTS = ["dr"]
    print(state.ENDPOINTS, ENDPOINTS)
    ```

    ??? note "参考解答"

        输出为：

        ```text
        5 3
        ['primary', 'backup'] ['primary', 'backup']
        ['dr'] ['primary', 'backup']
        ```

        - 第一行：`state.RETRIES = 5` 重新绑定了模块属性，不影响本地已绑定的 `RETRIES`（仍为 `3`）；
        - 第二行：`.append("backup")` 原地修改了双方共同指向的列表，因此两者都变为 `['primary', 'backup']`；
        - 第三行：`state.ENDPOINTS = ["dr"]` 将模块属性重新指向新列表，本地名字 `ENDPOINTS` 仍指向原来的列表 `['primary', 'backup']`。

??? question "习题 3：用 `importlib.util.find_spec` 排查标准库遮挡"

    编写一段简短的检查脚本 `check_import.py`，对列表 `["json", "pathlib", "requests"]` 逐个检查：

    - 该名字是否属于当前 Python 的标准库（利用 `sys.stdlib_module_names`）；
    - 当前环境能否解析到该模块，如果能，打印它的 `origin` 路径（要求不能真正执行该模块代码）。

    ??? note "参考解答"

        ```python
        import importlib.util
        import sys

        for name in ["json", "pathlib", "requests"]:
            in_stdlib = name in sys.stdlib_module_names
            spec = importlib.util.find_spec(name)
            origin = spec.origin if spec else "未安装或未找到"
            print(f"{name:10s} stdlib={in_stdlib!s:5s} origin={origin}")
        ```

        `importlib.util.find_spec` 只执行路径查找并构造模块规格对象，不会运行目标模块的顶层代码。若看到 `json` 或 `pathlib` 的 `origin` 指向了项目工作目录而非 Python 安装目录，说明本地存在同名遮挡文件。

## 参考资料

- [Python 官方教程：Modules](https://docs.python.org/3/tutorial/modules.html)
- [Python 语言参考：The import system](https://docs.python.org/3/reference/import.html)
- [PEP 8 – Style Guide for Code: Imports](https://peps.python.org/pep-0008/#imports)
- [Python 标准库文档：importlib](https://docs.python.org/3/library/importlib.html)
- [Python 标准库文档：sys.modules 与 sys.path](https://docs.python.org/3/library/sys.html#sys.modules)
