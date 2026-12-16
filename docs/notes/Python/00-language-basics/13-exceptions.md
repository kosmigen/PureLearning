# 异常处理

本文介绍 Python 异常的触发与传播机制、`try / except / else / finally` 语句结构、回溯信息阅读方法、常见内置异常、主动抛出异常与异常链，以及异常处理边界。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

底层函数知道哪条数据不合法，调用方才知道这一次应该重试、跳过还是终止。把“发现错误”和“决定如何处理”分开，同一套校验规则就能复用于交互输入、批量导入和配置文件解析。

## 语法错误与运行时异常

Python 报错大致分为两类：

- **语法错误（`SyntaxError`）**：代码不符合语法规则（例如缺少冒号、括号不配对或缩进混乱）。解释器在解析源文件阶段就会发现，该文件里的 `try` 语句根本没有机会执行。
- **运行时异常（Exception）**：代码语法正确，但在运行到某个表达式时遇到无法完成的操作。例如在[输入与输出](../00-getting-started/07-input-output.md)中，把用户输入 `"十二"` 交给 `int()`，解释器会在转换那一行抛出 `ValueError` 并中止程序。

异常如果没有被当前函数捕获，会沿着调用栈逐层向上传播，直到被某处 `except` 接住，或者传播到顶层并打印完整的回溯信息（traceback）后退出进程。

## 用 `try / except` 捕获异常

### 最小捕获范围与交互重试

交互场景中，用户输入非数字时通常需要提示并重试，而不是让程序直接崩溃。下面的示例要求用户输入一个合法的端口号（`1` 到 `65535` 的整数）：

```python
while True:
    text = input("请输入服务端口（1-65535）：")
    try:
        port = int(text)
    except ValueError:
        print("端口必须是整数。")
        continue

    if not 1 <= port <= 65535:
        print("端口必须在 1 到 65535 之间。")
        continue
    break

print(f"已选择端口：{port}")
```

依次输入 `abc`、`70000` 和 `8080` 时，终端对话如下：

```text
请输入服务端口（1-65535）：abc
端口必须是整数。
请输入服务端口（1-65535）：70000
端口必须在 1 到 65535 之间。
请输入服务端口（1-65535）：8080
已选择端口：8080
```

这里有两个习惯会显著降低排障难度：

1. **`try` 块只放可能抛出目标异常的语句**：本例只有 `int(text)` 放在 `try` 内，避免把其他无关代码的错误一并吞掉。
2. **格式错误与业务规则分开处理**：`"70000"` 可以正常转为整数，只是超出端口范围，因此在转换之后用 `if` 单独检查。

### 绑定异常对象与多分支匹配

需要在日志或提示里查看具体错误原因时，用 `as` 把异常实例绑定到局部名字；需要用同一套逻辑处理多种异常时，可以把异常类型放进元组里：

```python
def get_timeout(config, key):
    try:
        return int(config[key])
    except KeyError:
        print(f"缺少配置项 {key!r}，使用默认值 30")
        return 30
    except (ValueError, TypeError) as err:
        print(f"配置项 {key!r} 无效（{type(err).__name__}: {err}），使用默认值 30")
        return 30


print(get_timeout({"timeout": "15"}, "timeout"))
print(get_timeout({}, "timeout"))
print(get_timeout({"timeout": "abc"}, "timeout"))
print(get_timeout({"timeout": None}, "timeout"))
```

输出：

```text
15
缺少配置项 'timeout'，使用默认值 30
30
配置项 'timeout' 无效（ValueError: invalid literal for int() with base 10: 'abc'），使用默认值 30
30
配置项 'timeout' 无效（TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'），使用默认值 30
30
```

编写多个 `except` 分支时，解释器按**从上到下**的顺序匹配第一个兼容的异常类，因此更具体的子类必须写在更宽泛的父类前面。例如 `FileNotFoundError` 是 `OSError` 的子类，若把 `except OSError:` 写在前面，后面的 `except FileNotFoundError:` 永远不会被执行。

> 从 Python 3.14 起，不带 `as` 子句时支持省略括号写成 `except ValueError, TypeError:`（PEP 758）；但带 `as` 绑定变量时仍须加括号，为了兼顾 Python 3.12/3.13，日常代码统一保留括号更稳妥。

## 完整结构：`else` 与 `finally`

`try` 语句还可以搭配 `else` 和 `finally` 子句：

- **`else`**：仅在 `try` 块**没有触发异常**且未提前 `return` / `break` / `continue` 时执行。把依赖 `try` 成功结果的后续逻辑放进 `else`，可以防止后续代码抛出的异常被误判成前面的错误。
- **`finally`**：无论 `try` 是否发生异常、异常是否被捕获，离开这段结构前都会执行，适合释放临时状态或做收尾动作。

下面的示例批量解析一组超时配置字符串，观察四个子句的执行时机：

```python
def parse_timeout(text):
    seconds = int(text)
    if seconds <= 0:
        raise ValueError("超时秒数必须大于 0")
    return seconds


for raw in ["10", "-3", "fast"]:
    try:
        value = parse_timeout(raw)
    except ValueError as err:
        print(f"跳过 {raw!r} -> {type(err).__name__}: {err}")
    else:
        print(f"采纳超时配置：{value} 秒")
    finally:
        print(f"本条处理结束：{raw!r}")
```

输出：

```text
采纳超时配置：10 秒
本条处理结束：'10'
跳过 '-3' -> ValueError: 超时秒数必须大于 0
本条处理结束：'-3'
跳过 'fast' -> ValueError: invalid literal for int() with base 10: 'fast'
本条处理结束：'fast'
```

使用 `finally` 时有两点需要留意：

- 打开文件、网络连接或线程锁这类成对资源的获取与释放，优先交给 `with` 上下文管理器，比手写 `try ... finally` 更简洁且不易遗漏。
- 不要在 `finally` 中写 `return`、`break` 或 `continue`。这些跳转会静默吞掉 `try` 块中正在传播的未捕获异常；从 Python 3.14 起，解释器会对此发出 `SyntaxWarning`（PEP 765）。

## 读懂回溯信息与常见内置异常

### 从最后一行往回读 Traceback

当未捕获的异常终止程序时，Python 会输出一段回溯信息（traceback）：

```text
Traceback (most recent call last):
  File "import_data.py", line 12, in <module>
    total = sum_values(["10", "十二"])
  File "import_data.py", line 6, in sum_values
    total += int(item)
             ~~~^^^^^^
ValueError: invalid literal for int() with base 10: '十二'
```

定位问题时直接**从最后一行往上看**：

1. **最后一行**给出异常类型（`ValueError`）和具体出错原因（`'十二'` 不能按十进制转为整数）。
2. **紧邻上方的一帧**标出失败的文件名、行号和具体表达式（`int(item)`，Python 3.11+ 会用 `^` 与 `~` 精确下划出错的子表达式）。
3. **继续往上追溯**才能看清是谁调用了这个函数、坏数据是从哪里传进来的。

### 常见内置异常速查

| 触发示例 | 异常类型 | 含义与常见应对 |
| --- | --- | --- |
| `int("十二")` | `ValueError` | 类型正确但值不符合要求；提示修正输入或跳过坏记录 |
| `int(None)`、`1 + "2"` | `TypeError` | 操作用在了不兼容的类型上；检查调用方传入的对象类型 |
| `[1, 2][5]` | `IndexError` | 序列下标越界；先判断长度或检查边界条件 |
| `{"host": "localhost"}["port"]` | `KeyError` | 字典中不存在该键；用 `.get()` 提供默认值或确认必填字段 |
| `None.strip()` | `AttributeError` | 对象没有该属性或方法；检查变量是否意外为 `None` |
| `10 / 0` | `ZeroDivisionError` | 除数为零；在除法前检查分母是否为 0 |
| `open("missing.txt")` | `FileNotFoundError` | 文件或目录不存在；区分首次运行还是路径拼错 |
| 向只读目录写入文件 | `PermissionError` | 缺少读写权限；检查路径与操作系统权限 |

### 避免裸 `except:` 与静默吞错

所有内置异常的根类是 `BaseException`，但其直接子类分成了两支：

- `KeyboardInterrupt`（终端按 `Ctrl+C`）、`SystemExit`（调用 `sys.exit()`）、`GeneratorExit` 直接继承自 `BaseException`，它们表示进程中断或生命周期控制信号，并非业务错误。
- 常规错误（`ValueError`、`KeyError`、`OSError` 等）以及自定义异常都继承自 `Exception`。

因此不要写裸 `except:`（等价于 `except BaseException:`），否则连 `Ctrl+C` 都可能被拦住导致循环停不下来。同样，不要把大段代码包在 `except Exception: pass` 里：连配置文件缺失（`FileNotFoundError`）或变量名拼错（`NameError`）都会被悄悄藏起来，问题只会在更远处以莫名其妙的结果暴露出来。

只能恢复某类具体错误时，就只捕获对应的异常类；只有顶层入口需要统一记录未知故障时，才捕获 `Exception` 并记录日志或重新抛出。

## 主动抛出异常与自定义异常

当函数发现入参虽然类型合法、却违反业务约束时，可以用 `raise` 主动抛出异常，把决策权交给调用方：

```python
def parse_discount(text):
    rate = float(text)
    if not 0 < rate <= 1:
        raise ValueError(f"折扣必须在 (0, 1] 范围内，收到 {rate}")
    return rate


for raw in ["0.8", "1.5", "abc"]:
    try:
        discount = parse_discount(raw)
    except ValueError as err:
        print(f"忽略无效折扣 {raw!r}：{err}")
    else:
        print(f"应用折扣：{discount}")
```

输出：

```text
应用折扣：0.8
忽略无效折扣 '1.5'：折扣必须在 (0, 1] 范围内，收到 1.5
忽略无效折扣 'abc'：could not convert string to float: 'abc'
```

在 `except` 块里记录日志或做部分清理后，如果当前层无法真正恢复，使用不带参数的裸 `raise` 可以原封不动地把当前异常连同原始回溯继续向外抛出。

如果希望调用方把某一领域的错误和其他 `ValueError` 区分开，可以定义一个自定义异常类（直接继承 `Exception`，或继承语义更贴近的内置异常如 `ValueError`）：

```python
class ConfigError(ValueError):
    """配置文件解析或校验失败。"""


def load_retry_count(raw):
    count = int(raw)
    if count < 0:
        raise ConfigError(f"重试次数不能为负：{count}")
    return count
```

## 异常链：`raise ... from ...`

底层解析函数知道“为什么转不了整数”，外层读取器知道“出错的是哪一行、哪个配置项”。用 `raise 新异常 from 原异常` 可以把两层上下文串联起来，同时保留原始异常对象在 `__cause__` 属性中：

```python
def read_limit(text, line_no=1):
    try:
        limit = int(text)
    except ValueError as err:
        raise ValueError(f"第 {line_no} 行的上限无法解析：{text!r}") from err

    if limit <= 0:
        raise ValueError(f"第 {line_no} 行的上限必须大于 0：{limit}")
    return limit


for sample in ["?", "0"]:
    try:
        read_limit(sample)
    except ValueError as err:
        cause = type(err.__cause__).__name__ if err.__cause__ else None
        print(f"错误：{err} | 原始原因：{cause}")
```

输出：

```text
错误：第 1 行的上限无法解析：'?' | 原始原因：ValueError
错误：第 1 行的上限必须大于 0：0 | 原始原因：None
```

输入 `"?"` 时，`int()` 失败并作为 `__cause__` 保存在外层异常里；输入 `"0"` 时，整数转换成功，失败的是后续范围检查，因此 `__cause__` 为 `None`。

此外，Python 还提供两种常见的上下文控制手段：

- **`raise ... from None`**：当需要将内部实现细节隐藏、只向调用方展示对外语义错误时，可抑制多余的嵌套回溯展示。
- **`err.add_note(...)`**（Python 3.11+）：不想更换异常类型、只想为正在传播的异常补充行号或文件名说明时，可以直接调用 `err.add_note(f"发生在第 {line_no} 行")` 后再执行裸 `raise`。

更深入的异常体系、异常组（`ExceptionGroup` / `except*`）与大型工程的错误传播设计，可进一步阅读[异常处理与错误传播](../01-language/08-exceptions.md)。

## 习题

??? question "习题 1：批量解析整数行并区分意外类型"

    编写函数 `parse_rows(rows)`，接收一个字符串列表，尝试把每一项转为不小于 `0` 的整数。函数返回二元组 `(values, bad_lines)`，其中 `values` 保存有效整数，`bad_lines` 保存无效项对应的 1 起始行号。

    要求：只捕获预期的 `ValueError`，如果列表里混入了 `None` 这类非字符串对象，让 `TypeError` 正常向外抛出，不要静默吞掉。用 `["3", "?", "-1", "0"]` 与 `["3", None]` 分别验证行为。

    ??? note "参考解答"

        ```python
        def parse_rows(rows):
            values = []
            bad_lines = []
            for line_no, text in enumerate(rows, start=1):
                try:
                    value = int(text)
                    if value < 0:
                        raise ValueError("数值不能为负")
                except ValueError:
                    bad_lines.append(line_no)
                else:
                    values.append(value)
            return values, bad_lines


        print(parse_rows(["3", "?", "-1", "0"]))

        try:
            parse_rows(["3", None])
        except TypeError as err:
            print("捕获到未预期的类型错误：", err)
        ```

        输出：

        ```text
        ([3, 0], [2, 3])
        捕获到未预期的类型错误： int() argument must be a string, a bytes-like object or a real number, not 'NoneType'
        ```

        `parse_rows` 只承诺处理格式或范围不对的文本，因此只捕获 `ValueError`。混入 `None` 会触发 `TypeError`，继续传播出去能让调用方及时发现上游数据源的缺陷。

??? question "习题 2：判断 `try / except / else / finally` 的执行顺序"

    阅读下面函数，先推演调用 `divide(10, 2)`、`divide(10, 0)` 和 `divide(10, "2")` 各自会打印哪些行、返回什么结果，再运行验证。

    ```python
    def divide(a, b):
        try:
            result = a / b
        except ZeroDivisionError:
            print("除数为零")
            return None
        else:
            print("计算成功")
            return result
        finally:
            print("清理完成")
    ```

    ??? note "参考解答"

        1. `divide(10, 2)`：
           - `try` 成功，进入 `else` 打印 `计算成功`，准备返回 `5.0` 前先执行 `finally` 打印 `清理完成`，最终返回 `5.0`。
        2. `divide(10, 0)`：
           - 触发 `ZeroDivisionError`，进入 `except` 打印 `除数为零`，准备返回 `None` 前先执行 `finally` 打印 `清理完成`，最终返回 `None`。
        3. `divide(10, "2")`：
           - 触发 `TypeError` 且未被 `except` 捕获；离开函数前仍会执行 `finally` 打印 `清理完成`，然后 `TypeError` 继续向外传播。

        关键规律：`else` 和 `except` 互斥，而 `finally` 无论走哪一条路径（包括提前 `return` 或未捕获异常）都会执行。

??? question "习题 3：为配置读取补充异常链"

    编写函数 `parse_env_port(env, key="PORT")`，从字典 `env` 中读取端口配置并校验它属于 `1` 到 `65535`。定义自定义异常 `ConfigError(Exception)`，要求：

    - 缺少键时抛出 `ConfigError`，并保留原始 `KeyError` 作为异常链的 `__cause__`；
    - 值无法转为整数时抛出 `ConfigError`，并保留原始 `ValueError` 或 `TypeError` 作为 `__cause__`；
    - 值超出端口范围时抛出 `ConfigError`（此时无底层原因）。

    ??? note "参考解答"

        ```python
        class ConfigError(Exception):
            pass


        def parse_env_port(env, key="PORT"):
            try:
                raw = env[key]
            except KeyError as err:
                raise ConfigError(f"缺少环境变量 {key!r}") from err

            try:
                port = int(raw)
            except (ValueError, TypeError) as err:
                raise ConfigError(f"环境变量 {key!r} 不是有效整数：{raw!r}") from err

            if not 1 <= port <= 65535:
                raise ConfigError(f"端口 {port} 超出有效范围（1-65535）")
            return port


        for sample in [{"PORT": "8080"}, {}, {"PORT": "http"}, {"PORT": "99999"}]:
            try:
                print(sample, "->", parse_env_port(sample))
            except ConfigError as err:
                cause = type(err.__cause__).__name__ if err.__cause__ else None
                print(sample, "->", err, f"(cause={cause})")
        ```

        输出：

        ```text
        {'PORT': '8080'} -> 8080
        {} -> 缺少环境变量 'PORT' (cause=KeyError)
        {'PORT': 'http'} -> 环境变量 'PORT' 不是有效整数：'http' (cause=ValueError)
        {'PORT': '99999'} -> 端口 99999 超出有效范围（1-65535） (cause=None)
        ```

## 参考资料

- [Python 官方教程：Errors and Exceptions](https://docs.python.org/3/tutorial/errors.html)
- [Python 内置异常层级参考：Built-in Exceptions](https://docs.python.org/3/library/exceptions.html)
- [Python 语言参考：`try` 语句](https://docs.python.org/3/reference/compound_stmts.html#the-try-statement)
- [PEP 3134 – Exception Chaining and Embedded Tracebacks](https://peps.python.org/pep-3134/)
- [PEP 758 – Allow `except` and `except*` expressions without parentheses](https://peps.python.org/pep-0758/)
- [PEP 765 – Disallow `return`/`break`/`continue` that exit a `finally` block](https://peps.python.org/pep-0765/)
