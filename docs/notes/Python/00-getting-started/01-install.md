# 安装 Python

本文说明在 Windows、macOS 与 Linux 上安装和核验 Python 解释器的方法，涵盖多版本识别、`pip` 校验以及常见环境排查。全文以 Python 3.14 为示例基准，相关命令同样适用于 Python 3.12+。

安装 Python 的核心是把能执行 Python 代码的解释器安装到本机，并让终端或编辑器找到它。命令行每次输入 `python` 或 `python3` 时，终端会沿 `PATH` 环境变量搜索可执行文件；编辑器则往往单独维护自己的解释器选择，两者有时会指向不同的安装。

## 检查本机是否已有 Python

先打开系统终端（Windows 使用 PowerShell，macOS 使用“终端”，Linux 使用系统终端），按平台运行对应命令：

| 系统 | 查看版本 | 查看解释器位置 |
| --- | --- | --- |
| Windows | `python --version` | `Get-Command python` 或 `where.exe python` |
| macOS、Linux | `python3 --version` | `which python3` |

如果输出类似 `Python 3.14.2`，说明终端已经能找到可用的 Python 3 解释器。最后一位维护版本号不同属于正常情况。

## 按操作系统安装

=== "Windows"

    从 [Python 官网 Windows 下载页](https://www.python.org/downloads/windows/) 下载并安装 **Python Install Manager**（Python 安装管理器，PEP 773 引入的官方管理方式），也可以在 Microsoft Store 中安装它。

    安装完成后重新打开终端，直接运行 `python`。使用安装管理器时，如果本机尚无默认版本的 Python，它会自动完成默认版本的安装。看到 `>>>` 说明已经进入 Python 交互环境，输入 `quit()` 返回终端。

    如果使用的是传统官方安装包（`.exe`），在安装向导首页勾选 **Add python.exe to PATH**，避免终端提示找不到 `python` 命令。多版本共存时，也可以用官方启动器 `py -0` 查看已注册版本，用 `py -3.14` 指定版本启动。

=== "macOS"

    从 [Python 官网 macOS 下载页](https://www.python.org/downloads/macos/) 下载对应架构的通用 `.pkg` 安装包，双击并按向导完成安装。安装结束后，在“应用程序”中打开对应版本的 Python 文件夹，双击 `Install Certificates.command` 为官方构建配置根证书，避免后续请求 HTTPS 接口或安装包时出现证书校验失败。

    重新打开终端，输入 `python3 --version` 核对结果。也可以通过 Homebrew 执行 `brew install python` 安装。无论采用哪种方式，都不要卸载或修改系统自带的 Python，留给系统与开发工具继续使用。

=== "Linux"

    大多数 Linux 发行版已预装 Python 3。如果终端提示找不到 `python3`，使用发行版的包管理器安装：

    ```sh
    # Debian / Ubuntu
    sudo apt update
    sudo apt install python3 python3-pip python3-venv

    # Fedora / RHEL 系列
    sudo dnf install python3 python3-pip
    ```

    Debian 和 Ubuntu 默认把 `pip` 与 `venv` 拆分为独立软件包，单独装 `python3` 后可能仍缺少这两个模块，建议按需一并安装。此外，系统自带的 `python3` 被许多系统工具依赖，不要用 `sudo pip install` 直接修改系统目录。

如果需要在同一台机器上频繁切换多个 Python 版本，也可以在熟悉基础用法后使用 `uv`（例如 `uv python install 3.14`）统一管理解释器与项目环境。

## 理解版本号与多版本共存

Python 版本号采用 `主版本.次版本.维护版本` 的三段格式。以 `Python 3.14.2` 为例：

| 段位 | 示例值 | 含义 |
| --- | --- | --- |
| 主版本号（major） | `3` | 语言大版本；Python 2 已于 2020 年停止维护，新代码统一使用 Python 3 |
| 次版本号（minor） | `14` | 年度特性版本（PEP 602），引入新语法、新标准库或行为变化 |
| 维护版本号（micro） | `2` | 缺陷修复与安全更新，不破坏同一 `3.x` 系列内的兼容性 |

对照文档或代码要求时，主要看前两段（例如 3.12、3.13、3.14）。同一台电脑可以同时安装多个次版本，新装一个 Python 并不必然覆盖终端里的默认命令。

当运行结果和预期不一致时，用 `-c` 选项直接让当前解释器打印自身的真实路径和版本信息：

| 系统 | 打印解释器路径 |
| --- | --- |
| Windows | `python -c "import sys; print(sys.executable)"` |
| macOS、Linux | `python3 -c "import sys; print(sys.executable)"` |

`-c` 表示直接执行紧跟其后的一小段 Python 代码。输出的绝对路径会随安装方式和虚拟环境而变化，后续在 VS Code 或 PyCharm 中切换解释器时，可以直接拿这个路径做比对。

## 验证解释器与包管理工具

在同一个终端窗口依次运行下面两条命令（Windows 将 `python3` 换为 `python`）：

```sh
python3 -c "print(6 * 7)"
python3 -m pip --version
```

第一条验证解释器能正常计算，预期输出 `42`。第二条通过 `-m` 让**同一个解释器**加载 `pip` 模块，常见输出形如：

```text
pip 25.3 from /path/to/site-packages/pip (python 3.14)
```

这里同时给出三项定位信息：`pip` 自身版本、`pip` 所在的安装目录，以及括号里绑定的 Python 版本。相比直接敲 `pip`，使用 `python3 -m pip`（Windows 为 `python -m pip`）能保证包管理工具与当前解释器严格对应，避免装进另一套 Python 环境里。

### 常见安装与环境现象排查

| 现象 | 说明 | 排查方向 |
| --- | --- | --- |
| 提示找不到 `python` 或 `python3` | 当前终端无法按该命令名找到可执行文件 | 重新打开终端使 `PATH` 生效，确认命令名与系统匹配；Windows 检查安装管理器或 PATH 勾选 |
| `print(6 * 7)` 输出 `42`，但 `python3 -m pip --version` 报 `No module named pip` | 解释器本身可用，但当前环境未安装 `pip` | 学习基础语法不受影响；需要安装第三方库时，Linux 安装 `python3-pip` 和 `python3-venv`，或运行 `python3 -m ensurepip --upgrade` |
| 全局运行 `pip install` 报 `externally-managed-environment` | 发行版启用了 PEP 668 保护，阻止直接向系统全局环境装包 | 为项目创建并激活虚拟环境后再安装第三方库，参见 [虚拟环境](../00-language-basics/12-venv.md) |
| macOS 使用网络库或 `pip` 时报 `CERTIFICATE_VERIFY_FAILED` | 官方安装包尚未关联系统根证书 | 运行“应用程序”中对应 Python 目录下的 `Install Certificates.command` |
| 终端两条命令都正常，但编辑器中运行报错 | 终端与编辑器选择了不同的解释器 | 在编辑器内执行 `import sys; print(sys.executable)`，与终端输出比对并在编辑器中切换解释器 |

> 后续入门章节在给出命令示例时，一般用 `python` 表示 Windows 命令、用 `python3` 表示 macOS 和 Linux 命令。激活项目虚拟环境后，三个系统通常都可以直接使用 `python`。

## 习题

??? question "习题 1：版本号相同，为什么导入结果不同？"

    两台电脑运行 `python3 --version` 都显示 `Python 3.14.2`，但同一份脚本在第一台可以正常导入某个第三方库，在第二台却报 `ModuleNotFoundError`。请说明原因，并写出至少两条用于定位差异的命令。

    ??? note "参考解答"

        版本号只说明解释器的主次和维护版本相同，不代表它们共享同一套第三方库目录。不同安装路径、不同系统用户目录以及不同虚拟环境都会维护各自独立的 `site-packages`。

        定位命令（Windows 将 `python3` 换为 `python`）：

        ```sh
        python3 -c "import sys; print(sys.executable); print(sys.prefix)"
        python3 -m pip show 包名
        ```

        先确认脚本实际使用的解释器路径和环境前缀（`sys.prefix`），再用同一个解释器检查目标库是否已安装在该环境下。

??? question "习题 2：为什么推荐 `python3 -m pip` 而不是直接敲 `pip`？"

    在同时安装了系统 Python 和官方 Python 3.14 的机器上，小李在终端运行 `pip install httpx` 显示安装成功，随后运行 `python3 app.py` 却提示找不到 `httpx`。问题最可能出在哪里，如何验证并修正？

    ??? note "参考解答"

        `PATH` 中找到的 `pip` 可执行文件与 `python3` 指向的不是同一套 Python 安装，导致 `httpx` 被装到了另一个解释器的 `site-packages` 中。

        验证方式：

        ```sh
        python3 -c "import sys; print(sys.executable)"
        pip --version
        ```

        对比两条命令显示的 Python 路径与版本。如果二者不一致，改用 `python3 -m pip install httpx`（或在激活项目虚拟环境后安装）即可把包安装到当前运行脚本的解释器环境中。

??? question "习题 3：处理 Linux 上的 `No module named pip` 与 `externally-managed-environment`"

    在一台新装的 Ubuntu 机器上，`python3 --version` 能正常显示版本，但依次遇到了以下两个报错：

    1. 运行 `python3 -m pip --version` 提示 `No module named pip`；
    2. 补装 `pip` 后，直接执行 `python3 -m pip install requests` 提示 `error: externally-managed-environment`。

    这两条提示各自说明了什么？推荐怎样解决？

    ??? note "参考解答"

        1. `No module named pip` 说明系统只安装了基础的 `python3` 包，没有安装 Debian/Ubuntu 拆分出来的 `python3-pip`（以及常配套使用的 `python3-venv`）。通过 `sudo apt install python3-pip python3-venv` 补齐即可。
        2. `externally-managed-environment` 是 PEP 668 的保护机制，防止第三方库直接覆盖或破坏操作系统依赖的系统级 Python 包。正确做法是在项目目录创建并激活虚拟环境后再安装依赖：

        ```sh
        python3 -m venv .venv
        source .venv/bin/activate
        python -m pip install requests
        ```

## 参考资料

- [Python 官方下载页](https://www.python.org/downloads/)
- [Python 官方文档：Using Python on Windows](https://docs.python.org/3/using/windows.html)
- [Python 官方文档：Using Python on macOS](https://docs.python.org/3/using/mac.html)
- [Python 官方文档：Using Python on Unix platforms](https://docs.python.org/3/using/unix.html)
- [PEP 668 – Marking Python base environments as “externally managed”](https://peps.python.org/pep-0668/)
- [PEP 773 – A Python Installation Manager for Windows](https://peps.python.org/pep-0773/)
