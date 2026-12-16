# 包与第三方库

本文介绍 Python 包的目录结构、`__init__.py` 与 `__main__.py` 的职责、绝对导入与相对导入、`python -m` 运行方式、常规包与命名空间包的区别，以及本地包、标准库与第三方发行包之间的差异。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

单个模块适合封装一组紧密相关的函数。当程序增长到包含计费、汇总、导出等多个模块时，可以把它们归入同一个目录并用点号连接层级——这样的目录结构就是**包**（package）。

## 常规包与目录结构

在新的练习目录中，按下面结构创建文件。注意 `run.py` 与 `billing` 文件夹处于同一层级：

```text
demo/
├── run.py
└── billing/
    ├── __init__.py
    └── pricing.py
```

| 文件 | 作用 |
| --- | --- |
| `billing/__init__.py` | 标识 `billing` 为常规包，首次导入包时执行，可以留空 |
| `billing/pricing.py` | 存放计费与折扣规则 |
| `run.py` | 位于包外的调用脚本 |

`billing/pricing.py` 的内容：

```python
def final_price(amount, *, threshold=100, discount=10):
    if amount >= threshold:
        return amount - discount
    return amount
```

在 `run.py` 中用点号路径导入包内模块：

```python
from billing.pricing import final_price

print(final_price(120))
print(final_price(80))
```

在 `demo/` 目录下运行 `run.py`（Windows 使用 `python`，未激活虚拟环境的 macOS 和 Linux 通常使用 `python3`）：

```text
110
80
```

### `__init__.py` 的作用与子模块加载时机

首次执行 `import billing` 或 `from billing.pricing import final_price` 时，解释器都会先执行一次 `billing/__init__.py` 初始化顶层包。但需要留意：**仅执行 `import billing` 不会自动导入它的子模块**——除非 `billing/__init__.py` 中显式导入了它们。

如果想让外部调用者直接写 `from billing import final_price`，可以在 `billing/__init__.py` 中做精简的再导出，并用 `__all__` 声明公开接口：

```python
from .pricing import final_price

__all__ = ["final_price"]
```

保持 `__init__.py` 轻量化是个好习惯：避免在里面做网络请求、读大文件或打印日志，否则外部只导入其中一个工具函数也会触发不必要的开销。

## 绝对导入与相对导入

包内模块互相引用时，有两种导入写法：

- **绝对导入**：从顶层包名写起，例如 `from billing.pricing import final_price`。路径明确，放在包内或包外都能工作，也是 PEP 8 推荐的默认写法；
- **相对导入**：用前导点号表示相对位置，`.` 表示当前包，`..` 表示上级包，例如 `from .pricing import final_price` 或 `from ..common import round_money`。当同一包内模块重命名外层包名时，相对导入无需逐个修改。

相对导入只允许写在包内部，并且**不能跨越顶层包边界**（否则抛出 `ImportError: attempted relative import beyond top-level package`）。

在 `billing/` 中继续添加 `billing/report.py`：

```python
from .pricing import final_price


def summarize(amounts, *, threshold=100, discount=10):
    totals = [final_price(a, threshold=threshold, discount=discount) for a in amounts]
    discounted_count = sum(a >= threshold for a in amounts)
    return f"共 {len(amounts)} 笔订单，{discounted_count} 笔享满减，实付合计 {sum(totals)}"
```

### 为什么不能直接运行 `python billing/report.py`

如果直接在终端运行 `python3 billing/report.py`，通常会遇到以下报错：

```text
ImportError: attempted relative import with no known parent package
```

原因在于直接以文件路径运行某个 `.py` 文件时，该文件作为顶层独立脚本启动，它的 `__name__` 是 `"__main__"`，而 `__package__` 为空（`""` 或 `None`），解释器无从得知 `.pricing` 相对于哪个父包。

正确做法是从包含 `billing/` 的父目录，用 **`-m`** 以模块方式运行：

```sh
python3 -m billing.report
```

使用 `-m` 时，解释器按模块名定位 `billing.report`，正确设置它的 `__package__ = "billing"`，相对导入自然生效，不需要在代码里手动拼接 `sys.path`。

## 包入口 `__main__.py` 与初始化边界

如果想让整个包直接通过 `python3 -m billing` 运行（类似于标准库的 `python3 -m http.server` 或 `python3 -m venv`），在包内添加 `billing/__main__.py`：

```python
from .report import summarize

print(summarize([80, 120, 150]))
```

回到 `demo/` 目录执行：

```sh
python3 -m billing
```

输出：

```text
共 3 笔订单，2 笔享满减，实付合计 330
```

把命令行启动逻辑留在 `__main__.py`，而不要放进 `__init__.py`，可以让导入和运行彻底分离。在 `demo/` 目录下对比以下三条命令的执行范围：

| 命令 | 实际执行的部分 | 是否会打印汇总报告 |
| --- | --- | --- |
| `python3 -c "import billing"` | 仅执行 `billing/__init__.py` | 不会 |
| `python3 -c "import billing.report"` | 初始化 `billing`，加载 `report` 模块并定义函数 | 不会 |
| `python3 -m billing` | 初始化 `billing`，执行 `billing/__main__.py` 并调用汇总函数 | 会 |

如果第一条命令就打印了汇总报告，检查 `__init__.py` 是否主动导入了 `__main__` 或直接调用了打印逻辑。把交互与输出集中在入口文件，单元测试就能无副作用地导入计算函数。

## 常规包与命名空间包

Python 3 支持两种包形式：

- **常规包（Regular Package）**：目录中包含 `__init__.py` 文件，拥有明确的包边界和初始化入口；
- **命名空间包（Namespace Package，PEP 420）**：目录中**没有** `__init__.py`。解释器可以把分布在 `sys.path` 多个不同路径下的同名目录合并为同一个逻辑包，适合拆分为多个独立插件发布的大型生态。

对于绝大多数日常应用和工具库，优先创建包含 `__init__.py` 的**常规包**。常规包在测试发现（如 `pytest`）、静态类型检查和打包构建工具中的行为更明确，也避免无意间把普通数据目录误识别为包。

## 本地包、标准库与第三方库

代码中导入的模块按来源分为三类：

1. **标准库**：随 Python 解释器一并安装，例如 `pathlib`、`json`、`sqlite3`、`csv`，开箱即用；
2. **本地包**：项目自身编写的目录结构（如本节的 `billing/`），位于源码目录中，通常无需发布；
3. **第三方库**：由社区或其他开发者发布到 PyPI 等仓库的扩展库（如 `requests`、`httpx`、`pydantic`），需要先安装到当前项目的[虚拟环境](12-venv.md)中再导入。

### 四个容易混淆的名称

接触第三方库后，以下四个概念经常被混为一谈：

| 名称 | 职责与含义 | 示例 |
| --- | --- | --- |
| `billing/__init__.py` | 常规包初始化文件，首次导入包时执行 | 可留空，或再导出公开接口 |
| `billing/__main__.py` | `python -m billing` 的命令行入口 | 仅以 `-m` 运行包时执行 |
| 导入包 / 模块名（Import Name） | 写在 `import` 语句中的名字 | `billing.pricing`、`yaml`、`PIL` |
| 发行包名（Distribution Name） | `pip` / `uv` 等工具安装、卸载时识别的项目名 | `PyYAML`、`Pillow`、`beautifulsoup4` |

一个发行包可以提供多个导入包，且**发行包名与导入名并不总是相同**。安装时看官方文档的 `pip install` 名称，写代码时看 `import` 示例：

| 发行包名（安装用） | 常见导入名（代码用） | 用途 |
| --- | --- | --- |
| `Pillow` | `PIL` | 图像处理 |
| `PyYAML` | `yaml` | YAML 解析与序列化 |
| `beautifulsoup4` | `bs4` | HTML / XML 解析 |
| `scikit-learn` | `sklearn` | 经典机器学习 |
| `python-dotenv` | `dotenv` | 读取 `.env` 环境变量文件 |

### 用 `importlib.metadata` 查看已安装的发行包

标准库 `importlib.metadata` 可以查询当前环境已安装发行包的版本，以及每个顶层导入名对应哪些发行包：

```python
from importlib import metadata

print("pip 版本:", metadata.version("pip"))

mapping = metadata.packages_distributions()
print("pip 所属发行包:", mapping.get("pip"))
```

输出（在标准虚拟环境中运行，版本号与映射结果随环境而异）：

```text
pip 版本: 25.0.1
pip 所属发行包: ['pip']
```

关于模块搜索机制与查找器细节，见[模块与导入](10-modules.md)和[模块、包与导入系统](../01-language/09-modules-and-packages.md)；完整项目的 `src/` 布局与入口脚本配置，见[目录与运行入口](../03-engineering/01-project-layout-and-entrypoints.md)。

## 习题

??? question "习题 1：为包内函数扩展参数并保持规则单一来源"

    在本文的 `billing` 包基础上，修改 `billing/report.py` 与 `billing/__main__.py`：

    - 让 `summarize(amounts, *, threshold=100, discount=10)` 支持由调用方指定满减门槛 `threshold` 和优惠额 `discount`，默认值保持 `100` 与 `10`；
    - 在 `billing/__main__.py` 中传入 `amounts=[60, 80, 120]` 与 `threshold=80, discount=15`；
    - 要求满减判断逻辑仍只保留在 `billing/pricing.py` 一处，不在 `report.py` 重复实现价格计算。

    ??? note "参考解答"

        `billing/pricing.py` 保持不变：

        ```python
        def final_price(amount, *, threshold=100, discount=10):
            if amount >= threshold:
                return amount - discount
            return amount
        ```

        `billing/report.py`（通过比较 `final_price` 结果判断是否发生减免，避免在两处维护 `amount >= threshold` 规则）：

        ```python
        from .pricing import final_price


        def summarize(amounts, *, threshold=100, discount=10):
            totals = [final_price(a, threshold=threshold, discount=discount) for a in amounts]
            discounted_count = sum(after < before for before, after in zip(amounts, totals))
            return f"共 {len(amounts)} 笔订单，{discounted_count} 笔享满减，实付合计 {sum(totals)}"
        ```

        `billing/__main__.py`：

        ```python
        from .report import summarize

        print(summarize([60, 80, 120], threshold=80, discount=15))
        ```

        在包含 `billing/` 的父目录运行 `python3 -m billing`，输出：

        ```text
        共 3 笔订单，2 笔享满减，实付合计 230
        ```

??? question "习题 2：诊断相对导入报错"

    某项目结构如下：

    ```text
    app/
    └── tools/
        ├── __init__.py
        ├── parser.py
        └── cli.py
    ```

    `cli.py` 第一行写了 `from .parser import parse_line`。开发者在 `app/` 目录下执行 `python3 tools/cli.py` 时收到 `ImportError: attempted relative import with no known parent package`。请解释原因，并给出不修改 `sys.path` 的正确运行命令。

    ??? note "参考解答"

        - **原因**：使用文件路径 `python3 tools/cli.py` 直接运行模块时，Python 把 `cli.py` 当作顶层脚本执行，其 `__name__` 为 `"__main__"`，`__package__` 为空，不包含所属包 `tools` 的上下文信息，因此相对导入 `.parser` 无法解析父包。
        - **正确运行方式**：在 `app/` 目录下执行：

        ```sh
        python3 -m tools.cli
        ```

        如果同时为 `tools/` 编写了 `__main__.py`，也可以直接运行 `python3 -m tools`。

??? question "习题 3：设计轻量的 `__init__.py` 公开接口"

    希望外部代码既能通过 `from billing import final_price, summarize` 直接使用核心函数，又能在执行 `python3 -c "import billing"` 时不产生任何终端打印。应如何编写 `billing/__init__.py`？

    ??? note "参考解答"

        ```python
        from .pricing import final_price
        from .report import summarize

        __all__ = ["final_price", "summarize"]
        ```

        这里只导入纯函数并声明 `__all__`，不导入 `__main__.py`，也不调用 `print`。因此导入 `billing` 不会触发命令行输出，同时外部调用方不必关心内部子模块拆分细节。

## 参考资料

- [Python 官方教程：Packages](https://docs.python.org/3/tutorial/modules.html#packages)
- [Python 语言参考：Regular packages 与 Namespace packages](https://docs.python.org/3/reference/import.html#packages)
- [PEP 420 – Implicit Namespace Packages](https://peps.python.org/pep-0420/)
- [Python Packaging User Guide：Import Package vs Distribution Package](https://packaging.python.org/en/latest/glossary/#term-Distribution-Package)
- [Python 标准库文档：importlib.metadata](https://docs.python.org/3/library/importlib.metadata.html)
