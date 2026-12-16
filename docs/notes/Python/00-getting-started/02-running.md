# 开发工具与运行方式

本文介绍运行 Python 代码的几种常见方式，包括交互式解释器（REPL）、脚本文件执行、常用命令行参数以及终端工作目录管理。示例基于 Python 3.14（标准用法适用于 Python 3.12+）。

在系统终端里启动 Python，和在 Python 环境中执行代码，是两个不同的阶段。分辨当前是谁在等待输入，才能知道一条命令应该写在哪里。

## 交互模式（REPL）

装好 Python 之后，不新建任何文件就能直接启动交互式解释器。打开系统终端，在 Windows 输入 `python`，在 macOS 或 Linux 输入 `python3`，看到 `>>>` 提示符后输入表达式并回车：

```pycon
>>> 12 + 8
20
>>> 3 * 15
45
>>> _ + 5
50
```

`>>>` 表示 Python 正在等待下一条语句；紧跟在下面的那一行是表达式的求值结果。在交互模式中，单下划线 `_` 会自动保留上一个非 `None` 表达式的结果，适合临时验算。

### 多行输入与退出

当括号尚未闭合，或输入以冒号结尾的复合语句时，提示符会变成 `...`，表示当前语句还未结束：

```pycon
>>> print(
...     6 * 7
... )
42
```

交互环境的常用控制方式：

- **放弃当前未完成的输入**：按 `Ctrl+C` 返回新的 `>>>` 提示符。
- **退出交互环境回到系统终端**：输入 `quit()` 或 `exit()` 后回车；也可以按 `Ctrl+D`（macOS / Linux）或 `Ctrl+Z` 再按回车（Windows）。
- **Python 3.13+ 新交互式解释器（PyREPL）**：支持直接输入不带括号的 `exit`、`quit`、`help`、`clear`，支持方向键跨行编辑多行代码块和更便捷的历史浏览；Python 3.14 进一步默认开启了交互式语法高亮。

### 在交互模式中查阅帮助

交互模式适合快速查文档和试探语法，常用两个内置函数：

```pycon
>>> help(len)
>>> dir(str)
```

`help(...)` 会显示对象的内置文档（按 `q` 退出分页视图）；`dir(...)` 列出对象或类型可用的属性和方法名称。

## 编写与运行脚本文件

交互模式适合临时试算，需要保留或反复修改的代码应当保存为以 `.py` 结尾的纯文本文件（通常称为脚本，默认使用 UTF-8 编码）。

### 常见开发工具与运行途径

- **编辑器 + 终端**：用 VS Code、Sublime Text 等编辑器编写并保存 `demo.py`，在脚本所在目录打开终端，运行 `python3 demo.py`（Windows 为 `python demo.py`）。VS Code 安装官方 Python 扩展后，也可以直接在界面里选择解释器、运行脚本和断点调试。
- **PyCharm**：开箱即用的 Python IDE，集成项目解释器配置、虚拟环境管理、测试和调试功能，适合中大型项目。
- **IDLE**：随 Windows/macOS 官方安装包自带的轻量工具。选择 **File → New File** 新建编辑窗口写代码，保存后选择 **Run → Run Module**（快捷键 `F5`），输出会显示在 Shell 窗口中。

### 交互模式与脚本执行的区别

同一行代码放在交互模式与 `.py` 文件里，表现有两处关键差异：

1. **是否自动打印表达式结果**：交互模式会自动显示每条表达式的值；脚本文件里单独写 `12 + 8` 虽然语法合法，但运行后不会在屏幕上输出任何内容，必须显式调用 `print()`。

```python
12 + 8          # 脚本中计算了结果，但不会显示
print(12 + 8)   # 显式输出到终端
```

输出：

```text
20
```

2. **是否保留会话状态**：脚本每次运行都从空白状态重新开始；交互模式会保留本次会话里定义过的所有变量和导入的模块。如果遇到“刚才还能跑，换个窗口或重开脚本就报错”，往往是因为某条初始化语句只在旧的交互会话中执行过，没有写进文件。

## 常用命令行启动方式

除了直接运行脚本文件，`python3`（Windows 为 `python`）还支持几种日常高频的启动选项：

| 启动方式 | 示例命令 | 适用场景 |
| --- | --- | --- |
| 进入交互模式 | `python3` | 临时计算、查 `help()`、验证简短语法 |
| 运行脚本文件 | `python3 app.py` | 执行保存好的 `.py` 程序 |
| 执行行内代码 | `python3 -c "print(2 ** 10)"` | 在终端或脚本里快速执行一两行代码 |
| 以模块方式运行 | `python3 -m http.server 8000` | 启动标准库或第三方库提供的命令行工具（如 `pip`、`venv`、`json`） |
| 运行后进入交互模式 | `python3 -i app.py` | 先执行脚本，结束后保留其中的变量并停留在 `>>>`，方便检查结果 |

在 macOS 和 Linux 上，如果想把 `.py` 文件当成普通可执行脚本直接运行，可以在文件第一行写上 shebang，再赋予执行权限：

```python
#!/usr/bin/env python3
print("Hello from executable script")
```

```sh
chmod +x hello.py
./hello.py
```

## 终端工作目录与文件路径

在终端执行 `python3 demo.py` 时，解释器会在终端的**当前工作目录**中查找 `demo.py`。编辑器里打开着哪个文件，和终端当前停在哪个目录，是两件独立的事。

| 操作目标 | macOS、Linux | Windows PowerShell |
| --- | --- | --- |
| 查看当前所在目录 | `pwd` | `Get-Location`（简写 `pwd`） |
| 列出目录中的文件 | `ls` | `Get-ChildItem`（简写 `ls`） |
| 进入 `projects` 子目录 | `cd projects` | `Set-Location projects`（简写 `cd`） |
| 返回上一级目录 | `cd ..` | `cd ..` |

路径或文件名包含空格时，用英文双引号括起来，例如 `cd "my scripts"` 或 `python3 "my demo.py"`。

如果运行脚本时看到类似 `can't open file '.../demo.py': [Errno 2] No such file or directory`，通常按以下顺序核对：

1. 用 `pwd` / `ls` 确认终端是否处在文件所在目录；
2. 检查文件名拼写和大小写（Linux 文件系统区分大小写）；
3. 检查文件扩展名是否被隐藏导致保存成了 `demo.py.txt`（Windows 常见，建议在文件资源管理器开启“文件扩展名”显示）。

## 终端、交互窗口与编辑器对照

初学者最常见的混淆之一，是在 `>>>` 后面输入了系统终端命令（如 `python3 --version` 或 `cd projects`），或者在系统终端里直接敲了 Python 语句（如 `print(6 * 7)`）。对照下表即可分清归属：

| 所在位置 | 典型提示 | 应该输入什么 | 按回车后发生什么 |
| --- | --- | --- | --- |
| 系统终端（Shell） | 目录路径与提示符 | `python3 demo.py`、`ls`、`cd` | 启动解释器或执行操作系统命令 |
| Python 交互窗口 | `>>>` 或 `...` | `print(6 * 7)`、`12 + 8` | 解释器立即求值并显示结果 |
| 文本编辑器 | 代码编辑区与行号 | 完整的 `.py` 源码 | 换行编辑，保存并运行后才能看到输出 |

从文档中复制示例到编辑器或交互窗口时，只复制代码本身，不要把 `>>>`、`...` 和示例输出一起粘进去。

环境与运行方式确认无误后，下一步可以编写 [第一个 Python 程序](./03-first-program.md)。

## 习题

??? question "习题 1：脚本运行后屏幕空白，如何判断有没有真的执行？"

    把 `6 * 7` 保存为 `demo.py`，在终端执行 `python3 demo.py` 后屏幕没有任何输出。如何区分“脚本运行了但没有打印”和“根本没有运行到修改后的文件”？

    ??? note "参考解答"

        可以在文件中加入明确的 `print()` 语句并保存后重新运行：

        ```python
        print("running demo.py")
        print(6 * 7)
        ```

        如果终端依次显示 `running demo.py` 和 `42`，说明文件保存位置与运行命令都正确；之前之所以空白，是因为脚本中单独写表达式不会自动输出。

        如果出现 `can't open file`，说明当前工作目录或文件名（包括扩展名）不对；如果仍打印旧内容，检查是否忘记保存文件，或编辑器打开的是另一个目录下的同名文件。也可以用 `python3 -i demo.py` 运行后在交互窗口检查变量状态。

??? question "习题 2：判断命令应该写在哪里"

    下面四条输入分别会在错误的位置报错。指出每条输入应该在**系统终端**还是 **Python 交互窗口（`>>>`）** 中执行：

    1. `python3 --version`
    2. `print(100 / 4)`
    3. `python3 -m pip --version`
    4. `help(print)`

    ??? note "参考解答"

        - `1` 和 `3` 是操作系统命令行指令，用来启动 Python 解释器或模块，必须在**系统终端**中执行；如果在 `>>>` 后输入 `python3 --version`，Python 会把它当成减法表达式解析并报错。
        - `2` 和 `4` 是 Python 函数调用语句，必须在 **Python 交互窗口**（或 `.py` 脚本文件）中执行；直接敲进 PowerShell 或 zsh 会被 shell 当作系统命令而报错。

??? question "习题 3：为什么在交互窗口能跑通的代码，写成脚本却报错？"

    小张在交互窗口里先运行了 `tax_rate = 0.08`，又试跑了 `print(200 * (1 + tax_rate))`，得到 `216.0`。随后他只把第二行保存进 `price.py` 并用 `python3 price.py` 运行，结果触发了 `NameError`。原因是什么？

    ??? note "参考解答"

        交互模式会在整个会话期间保留已绑定的变量 `tax_rate`；而以脚本方式运行 `python3 price.py` 时，解释器每次都会从全新的空环境开始执行，不会继承之前在交互窗口里定义过的变量。

        把依赖的初始化语句一并写入 `price.py` 即可正常运行：

        ```python
        tax_rate = 0.08
        print(200 * (1 + tax_rate))
        ```

## 参考资料

- [Python 官方文档：Using the Python Interpreter](https://docs.python.org/3/tutorial/interpreter.html)
- [Python 官方文档：Command line and environment](https://docs.python.org/3/using/cmdline.html)
- [Python 官方文档：IDLE](https://docs.python.org/3/library/idle.html)
- [What’s New In Python 3.14](https://docs.python.org/3/whatsnew/3.14.html)
