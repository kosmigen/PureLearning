# 条件判断

本文介绍 Python 的 `if / elif / else` 分支结构、真值测试规则、条件顺序与临界值排查、条件表达式，以及 Python 3.10+ 的 `match / case` 模式匹配入门。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## `if / elif / else` 的基本结构

程序需要根据当前数据决定执行哪一段代码时，使用 `if / elif / else` 语句：

```python
threshold = 20
stock = 25

if stock < threshold:
    print("库存不足，还差", threshold - stock, "件")
elif stock == threshold:
    print("刚好达到安全库存")
else:
    print("库存充足，超出安全线", stock - threshold, "件")
```

输出：

```text
库存充足，超出安全线 5 件
```

Python 从上到下依次检查条件，一旦某个条件成立，就执行对应的代码块，然后直接跳出整组分支；`else` 负责前面所有条件都不成立时的兜底逻辑。

| `stock` | 命中的分支 | 输出 |
| --- | --- | --- |
| `12` | `if` | 库存不足，还差 8 件 |
| `20` | `elif` | 刚好达到安全库存 |
| `25` | `else` | 库存充足，超出安全线 5 件 |

语法上的两点要求：

- 每个 `if`、`elif`、`else` 行末必须加英文冒号 `:`；
- 分支内的语句通过缩进归组（PEP 8 统一使用 4 个空格，不要混用 Tab 和空格，否则触发 `TabError`）。

只有两种结果时，可以只写 `if` 和 `else`；不需要兜底操作时，也可以只写 `if`。如果在搭框架阶段某个分支暂时没有语句，可写入空占位语句 `pass` 避免语法错误。

## 多个独立 `if` 与 `if / elif` 的区别

连续写多个 `if` 时，每个条件都会被独立检查，适合“规则可以同时生效”的场景，例如同时检查多个标签或告警条件：

```python
amount = 350
if amount >= 100:
    print("享包邮")
if amount >= 300:
    print("赠送优惠券")
```

输出：

```text
享包邮
赠送优惠券
```

如果每次只应命中一个等级（互斥分支），必须使用同一组 `if / elif / else`，并且**当条件存在包含关系时，要把范围更严格的条件写在前面**：

```python
amount = 350
if amount >= 300:
    tier = "金卡满减"
elif amount >= 100:
    tier = "普通满减"
else:
    tier = "无折扣"
print(tier)
```

输出：

```text
金卡满减
```

若把 `amount >= 100` 放到 `amount >= 300` 前面，`350` 在第一个分支就已命中，后面的 `"金卡满减"` 永远无法到达。

## 真值测试与条件写法习惯

`if` 后面不必只能放比较表达式，任何对象都可以参与真值测试。在 Python 中，以下内置值在条件中视为**假（falsy）**，其余常见非空对象视为**真（truthy）**：

- 布尔假值：`False`
- 空值：`None`
- 数值零：`0`、`0.0`、`0j`
- 空序列与空容器：`""`、`[]`、`()`、`{}`、`set()`、`range(0)`

基于真值规则，日常条件判断有几条常用习惯：

| 意图 | 推荐写法 | 不推荐写法 | 原因 |
| --- | --- | --- | --- |
| 判断列表或字符串非空 | `if items:` | `if len(items) > 0:` | 直接利用容器真值，更简洁 |
| 判断变量是否为 `None` | `if value is None:` | `if not value:` | `not value` 会把 `0` 和 `""` 也误判为空 |
| 判断布尔标志 | `if is_ready:` | `if is_ready == True:` | 避免冗余比较 |
| 判断值属于多个候选之一 | `if role in ("admin", "editor"):` | `if role == "admin" or role == "editor":` | 候选较多时更易读 |

注意一种常见错误写法：`if role == "admin" or "editor":`。由于 `==` 的优先级高于 `or`，Python 会把它解析为 `(role == "admin") or ("editor")`；非空字符串 `"editor"` 恒为真，导致整个条件无论 `role` 是什么都一定成立。

## 临界值划分与减少嵌套

编写分段判断前，先把合法范围和临界值列清楚。例如约定 0 到 59 分需要补考，60 到 89 分通过，90 到 100 分优秀，其余分数视为无效。先把非法输入拦在最前面，后面的分支就能直接利用前面已经排除的前提：

```python
score = 90
if not 0 <= score <= 100:
    result = "分数无效"
elif score >= 90:
    result = "优秀"
elif score >= 60:
    result = "通过"
else:
    result = "补考"
print(result)
```

输出：

```text
优秀
```

执行到 `score >= 60` 时，程序已经确保 `score` 在 `0` 到 `89` 之间，不需要再重复写 `60 <= score < 90`。检查分段逻辑时，每个分界点两侧都应测到，例如这里至少覆盖 `-1, 0, 59, 60, 89, 90, 100, 101`。

同理，遇到多层嵌套的 `if`（例如先校验登录、再校验权限、再校验余额）时，可以优先排除不满足条件的分支，或用 `and` 合并简单前置检查，避免代码不断向右缩进：

```python
is_logged_in = True
has_permission = True
balance = 50

if not is_logged_in:
    print("请先登录")
elif not has_permission:
    print("无操作权限")
elif balance < 100:
    print("余额不足")
else:
    print("允许提交订单")
```

输出：

```text
余额不足
```

## 条件表达式

当分支的目的仅仅是根据条件为同一个变量二选一时，可以使用条件表达式（又称三元表达式）：

```python
count = 0
total = 120
average = total / count if count > 0 else 0
print(average)
```

输出：

```text
0
```

语法形式为 `值1 if 条件 else 值2`。Python 会先求值中间的 `条件`，再**只求值被选中的那一侧**，因此上面当 `count` 为 `0` 时，左侧的 `total / count` 不会执行，也不会报除零错误。

条件表达式只适合短小、直观的单值选择。如果分支里包含多条语句，或者需要多层条件判断，应当使用普通的 `if / elif / else`，避免嵌套条件表达式降低可读性。

## 模式匹配 `match / case` 简介

从 Python 3.10 起，语言引入了 `match / case` 结构模式匹配语句。按固定值、候选集合或序列结构分发逻辑时，它比冗长的 `elif` 链更直观：

```python
status = 404

match status:
    case 200 | 201:
        label = "请求成功"
    case 400 | 404:
        label = "客户端错误"
    case code if 500 <= code < 600:
        label = f"服务端错误 ({code})"
    case _:
        label = "其他状态"

print(label)
```

输出：

```text
客户端错误
```

几点说明：

- `|` 表示“或”模式，匹配多个候选值之一；
- `case code if ...` 中的 `if` 称为**守卫（guard）**，在模式匹配成功后再附加条件检查；
- `case _` 是通配符，兜底匹配前面未命中的所有情况；
- 与 C 或 Java 的 `switch` 不同，Python 的 `match` 命中一个 `case` 后会自动结束，**不会贯穿到下一个分支**，不需要写 `break`。

`match` 和 `case` 属于软关键字，在非模式匹配语句中仍可用作普通变量名。更完整的序列、字典与类模式匹配用法，见[控制流与模式匹配](../01-language/03-control-flow.md)。

## 习题

??? question "习题 1：快递阶梯计费"

    某快递按包裹重量（千克）计费：重量小于等于 0 视为无效；大于 0 且不超过 1 千克收 6 元；超过 1 千克到 3 千克（含 3 千克）收 10 元；超过 3 千克则提示人工计费。编写判断代码，并分别验证 `0`、`1`、`3`、`3.1` 四个临界值。

    ??? note "参考解答"

        ```python
        for weight in (0, 1, 3, 3.1):
            if weight <= 0:
                fee = "重量无效"
            elif weight <= 1:
                fee = "6 元"
            elif weight <= 3:
                fee = "10 元"
            else:
                fee = "人工计费"
            print(weight, "->", fee)
        ```

        输出：

        ```text
        0 -> 重量无效
        1 -> 6 元
        3 -> 10 元
        3.1 -> 人工计费
        ```

        三个 `<=` 决定了 `0`、`1`、`3` 三个分界点的准确归属；把更小的阈值放在前面，后续分支自然排除已处理区间。

??? question "习题 2：排查两处经典条件判断错误"

    下面两段代码各自存在一处逻辑缺陷。请分别指出原因并修复：

    ```python
    # 片段 A：只允许 "ok" 或 "cached" 状态放行
    status = "error"
    if status == "ok" or "cached":
        print("放行")

    # 片段 B：区分“未传入超时时间（None）”与“超时时间为 0”
    timeout = 0
    if not timeout:
        print("使用默认超时 30 秒")
    ```

    ??? note "参考解答"

        - **片段 A**：`status == "ok" or "cached"` 等价于 `(status == "ok") or "cached"`，非空字符串 `"cached"` 恒为真，导致 `"error"` 也被放行。修复为：

        ```python
        status = "error"
        if status in ("ok", "cached"):
            print("放行")
        ```

        - **片段 B**：`not timeout` 会把合法数值 `0` 也视为假值。判断是否缺失应显式使用 `is None`：

        ```python
        timeout = 0
        if timeout is None:
            print("使用默认超时 30 秒")
        ```

??? question "习题 3：用条件判断或 `match / case` 判定闰年"

    公历闰年规则为：能被 400 整除的年份是闰年；或者能被 4 整除且不能被 100 整除的年份是闰年。编写判断逻辑，验证 `1900`、`2000`、`2024`、`2026` 四个年份。

    ??? note "参考解答"

        使用布尔条件组合：

        ```python
        for year in (1900, 2000, 2024, 2026):
            is_leap = (year % 400 == 0) or (year % 4 == 0 and year % 100 != 0)
            print(year, "闰年" if is_leap else "平年")
        ```

        输出：

        ```text
        1900 平年
        2000 闰年
        2024 闰年
        2026 平年
        ```

        `1900` 能被 100 整除但不能被 400 整除，因此是平年；`2000` 能被 400 整除，是闰年。

## 参考资料

- [Python 官方教程：More Control Flow Tools (`if` / `match`)](https://docs.python.org/3/tutorial/controlflow.html)
- [Python 官方文档：Truth Value Testing](https://docs.python.org/3/library/stdtypes.html#truth-value-testing)
- [Python 官方文档：Conditional Expressions](https://docs.python.org/3/reference/expressions.html#conditional-expressions)
- [PEP 636 — Structural Pattern Matching: Tutorial](https://peps.python.org/pep-0636/)
