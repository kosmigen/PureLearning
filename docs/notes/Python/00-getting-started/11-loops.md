# 循环语句

本文介绍 Python 的 `for` 与 `while` 循环、`range()` 序列、常用遍历辅助函数（`enumerate`、`zip`、`reversed`），以及 `break`、`continue` 和循环 `else` 子句的执行规则。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

`for` 循环从可迭代对象中依次取出元素，取完即止；`while` 循环在每轮开始前检查条件，能否结束取决于循环体如何推进状态。两种循环在初始对象为空或条件一开始就不成立时，都可能一次也不执行。

## `for` 循环与可迭代对象

Python 的 `for` 循环直接遍历元素本身（字符串、列表、元组、`range` 等可迭代对象），无需像 C 语言那样手动维护计数器下标。例如按日累计固定预算：

```python
total = 0
for day in range(1, 4):
    total += 50
    print(f"第 {day} 天，累计 {total} 元")
```

输出：

```text
第 1 天，累计 50 元
第 2 天，累计 100 元
第 3 天，累计 150 元
```

- 累加变量 `total = 0` 必须放在循环外面初始化，如果放进循环体内，每一轮都会被重置。
- 若循环只需重复固定次数而用不到循环变量的值，习惯上把变量写作下划线 `_`，例如 `for _ in range(3):`。
- 与部分语言不同，Python 的 `for` 循环没有独立的块级作用域：循环正常结束后，循环变量 `day` 在外部仍可访问，保留最后一轮的值（若循环一次未执行，则变量未定义）。

## `range()` 的参数与特性

`range()` 生成等差整数序列，有三种调用形式，区间均为**左闭右开**（包含起点，不包含终点）：

| 写法 | 依次产出的整数 | 说明 |
| --- | --- | --- |
| `range(3)` | `0, 1, 2` | 起点默认为 `0`，步长默认为 `1` |
| `range(1, 6, 2)` | `1, 3, 5` | 起点 `1`，终点 `6`，步长 `2` |
| `range(3, 0, -1)` | `3, 2, 1` | 负步长递减，在 `0` 之前停止 |
| `range(3, 0)` | 无（空序列） | 默认步长为 `+1`，起点已大于终点 |

`range` 参数必须是整数，且步长不能为 `0`（传 `0` 会抛出 `ValueError`）。

`range` 是惰性对象，不会提前在内存中展开所有整数，无论 `range(10)` 还是 `range(10_000_000)` 都只占用固定 `O(1)` 内存。它同时支持下标索引、切片和成员判断，且 `999_999 in range(1_000_000)` 通过算术直接以 `O(1)` 时间算出结果，不会逐个扫描。

## 常用遍历辅助：`enumerate`、`zip`、`reversed`

遍历序列时，搭配内置辅助函数通常比手写下标循环更清晰，也更不容易越界。

### `enumerate()`：同时获取序号与元素

```python
tasks = ["拉取代码", "运行测试", "打包发布"]
for index, task in enumerate(tasks, start=1):
    print(f"{index}. {task}")
```

输出：

```text
1. 拉取代码
2. 运行测试
3. 打包发布
```

`start` 默认为 `0`，用于展示给人看的序号时设为 `1` 即可。

### `zip()`：并行遍历多个序列

```python
names = ["A区", "B区", "C区"]
temps = [21.5, 23.0, 19.8]
for zone, temp in zip(names, temps, strict=True):
    print(f"{zone}: {temp} °C")
```

输出：

```text
A区: 21.5 °C
B区: 23.0 °C
C区: 19.8 °C
```

默认情况下，各序列长度不一致时 `zip()` 会在最短序列耗尽后停止，悄悄忽略多余元素。如果业务要求各序列必须等长，传入 `strict=True`（Python 3.10+）会在长度不匹配时抛出 `ValueError`。

### `reversed()`：反向遍历

`reversed(seq)` 按倒序遍历序列，不会修改原序列，也不会复制整份数据：

```python
for step in reversed(["检查", "构建", "部署"]):
    print(step)
```

输出：

```text
部署
构建
检查
```

## `while` 循环与终止条件

事先不知道要循环多少次、只知道“满足什么条件就继续”时，适合使用 `while` 循环。例如仓库有 47 件货物，每次装车最多运 10 件，计算需要运几趟：

```python
remaining = 47
trips = 0
while remaining > 0:
    remaining -= 10
    trips += 1
print("共需运送", trips, "趟，循环后 remaining =", remaining)
```

输出：

```text
共需运送 5 趟，循环后 remaining = -3
```

最后一次只剩 7 件，减去 10 后 `remaining` 变成了 `-3`。这不影响计算趟数，但如果后续还要把 `remaining` 当作真实剩余件数展示，就必须在扣减后做截断（如 `remaining = max(0, remaining - 10)`）。

### 追踪状态与边界 off-by-one

编写 `while` 循环时，最常见的两类问题是**条件边界差一轮**和**状态忘记更新导致死循环**。下面寻找第一个让累计和超过 `10` 的正整数，把每轮状态打印出来可以清楚看见何时停止：

```python
number = 0
total = 0
while total <= 10:
    number += 1
    total += number
    print(number, total)
```

输出：

```text
1 1
2 3
3 6
4 10
5 15
```

第 4 轮结束时 `total` 恰好等于 `10`，仍满足 `total <= 10`，因此还会再执行第 5 轮。如果需求是“累计和达到或超过 10 就停”，条件就应改成 `total < 10`。

### `while True` 与退出点

读取交互输入或流式数据时，往往要先拿到数据才能判断是否结束，通常写作 `while True` 配合内部 `break`：

```python
commands = ["status", "reload", "quit", "ignored"]
index = 0
while True:
    cmd = commands[index]
    index += 1
    if cmd == "quit":
        print("收到退出指令")
        break
    print("执行命令：", cmd)
```

输出：

```text
执行命令： status
执行命令： reload
收到退出指令
```

## `break`、`continue` 与循环 `else`

Python 提供两个跳转语句控制循环内部流向，并允许为 `for` 和 `while` 附加一个 `else` 子句。下面示例统计一批传感器采样值：`0` 表示本周期无数据需跳过，负数表示采样中止标记，之后的数值不再统计：

```python
total = 0
for value in (12, 0, 8, -1, 30):
    if value < 0:
        break
    if value == 0:
        continue
    total += value
    print("已计入：", value)
else:
    print("全部样本已正常扫描完毕")
print("合计：", total)
```

输出：

```text
已计入： 12
已计入： 8
合计： 20
```

三条规则需要牢记：

1. **`continue`**：跳过本轮循环体中剩下的语句，直接进入下一轮判断。在 `while` 循环里使用 `continue` 时，必须确保更新循环变量的语句不会被跳过，否则条件永远不变，程序陷入死循环。
2. **`break`**：立刻终止**最近一层**循环。在嵌套循环里，内层的 `break` 不会跳出外层循环。
3. **循环的 `else` 子句**：与 `for` 或 `while` 同级缩进，**仅在循环没有被 `break` 中断、正常结束时执行**（即便循环体一次也没执行，只要没遇到 `break` 也会进入 `else`）。

循环 `else` 最典型的用途是“搜索目标，全程没找到时执行兜底逻辑”，省去手动维护 `found = False` 标志位：

```python
ports = [80, 443, 8080]
target = 3306

for port in ports:
    if port == target:
        print("找到目标端口：", port)
        break
else:
    print("未开放目标端口：", target)
```

输出：

```text
未开放目标端口： 3306
```

## 嵌套循环与选型建议

循环内部可以再嵌套一层循环，例如遍历二维坐标组合：

```python
for row in range(1, 3):
    for col in range(1, 4):
        print(f"({row},{col})", end="\n" if col == 3 else " ")
```

输出：

```text
(1,1) (1,2) (1,3)
(2,1) (2,2) (2,3)
```

日常选择 `for` 还是 `while`，可以按数据来源判断：

- 已有明确的序列、区间或可迭代数据源，能逐项消费：优先用 `for`；
- 终止取决于运行过程中的动态条件（例如重试、收敛判断、读取直到退出命令）：使用 `while`。

## 习题

??? question "习题 1：倒数输出奇数"

    一台计时器从 `5` 倒数到 `1`，只播报其中的奇数，全部播报完毕后输出一次 `完成`。写出两种实现方式（分别使用 `continue` 和直接使用 `range` 步长），确保既不漏掉 `1`，也不输出 `0`。

    ??? note "参考解答"

        方式一：步长 `-1` 配合 `continue` 跳过偶数：

        ```python
        for number in range(5, 0, -1):
            if number % 2 == 0:
                continue
            print(number)
        print("完成")
        ```

        方式二：直接用步长 `-2` 生成奇数序列：

        ```python
        for number in range(5, 0, -2):
            print(number)
        print("完成")
        ```

        两种方式输出一致：

        ```text
        5
        3
        1
        完成
        ```

        因为 `range(5, 0, -1)` 不包含终点 `0`，所以会在 `1` 之后自然停止。

??? question "习题 2：修复 `while` 循环中的死循环"

    下面代码想打印 `1` 到 `5` 中除 `3` 以外的所有整数，但运行时会陷入死循环。请解释原因并修复：

    ```python
    n = 1
    while n <= 5:
        if n == 3:
            continue
        print(n)
        n += 1
    ```

    ??? note "参考解答"

        当 `n` 增加到 `3` 时，`if n == 3` 成立并执行 `continue`，直接跳过了末尾的 `n += 1`。下一轮检查时 `n` 仍然是 `3`，循环永远无法退出。

        修复方式一（在 `continue` 之前推进状态，或把递增加在循环顶部）：

        ```python
        n = 0
        while n < 5:
            n += 1
            if n == 3:
                continue
            print(n)
        ```

        修复方式二（已知明确区间时直接改用 `for` 循环，从根源避免忘记递增）：

        ```python
        for n in range(1, 6):
            if n == 3:
                continue
            print(n)
        ```

        输出依次为 `1`、`2`、`4`、`5`。

??? question "习题 3：用 `for ... else` 判断质数"

    给定一个大于等于 `2` 的整数 `n`，使用 `for ... else` 判断 `n` 是否为质数（除 1 和自身外没有其他正整数因子），并测试 `2`、`9`、`17`、`25`。

    ??? note "参考解答"

        ```python
        for n in (2, 9, 17, 25):
            for factor in range(2, int(n ** 0.5) + 1):
                if n % factor == 0:
                    print(f"{n} 不是质数（可被 {factor} 整除）")
                    break
            else:
                print(f"{n} 是质数")
        ```

        输出：

        ```text
        2 是质数
        9 不是质数（可被 3 整除）
        17 是质数
        25 不是质数（可被 5 整除）
        ```

        当 `n = 2` 时，`range(2, 2)` 为空，内层循环一次未执行且未触发 `break`，直接进入 `else` 分支正确判定为质数。

## 参考资料

- [Python 官方教程：More Control Flow Tools (`for`, `range`, `break`, `continue`, `else`)](https://docs.python.org/3/tutorial/controlflow.html#for-statements)
- [Python 官方文档：Compound Statements — `while` & `for`](https://docs.python.org/3/reference/compound_stmts.html#the-while-statement)
- [Python 官方文档：Built-in Functions — `range()`](https://docs.python.org/3/library/functions.html#func-range)
- [Python 官方文档：Built-in Functions — `enumerate()` / `zip()`](https://docs.python.org/3/library/functions.html#enumerate)
