# 综合练习：阅读周报

本文把前面学过的[列表](12-lists.md)、[元组](13-tuples.md)、[字典](14-dictionaries.md)、[集合](15-sets.md)和[函数](16-functions.md)串起来，完成一个结构清晰的阅读周报统计程序，并梳理数据约定、边界验证、循环排查以及从单日列表扩展到结构化记录的思路。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

## 问题与数据约定

先明确数据的记录规则，再动笔写代码：

- 每一天只记一个非负整数，代表当天阅读的总页数；
- 某天读了 `0` 页，照样在列表中占一天（表示当天有记录但未阅读）；
- 没有收集到记录的日期不在列表中。

这个约定会直接影响后续“日均阅读量”的计算口径。

以一周 7 天的记录为例，设每日目标为 `20` 页（恰好读完 `20` 页也算达标）。动手前先手算一遍：总页数应为 `130`，达标天数应为 `4`（周二、周三、周六、周日）。

| 周一 | 周二 | 周三 | 周四 | 周五 | 周六 | 周日 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 12 | 20 | 26 | 0 | 18 | 32 | 22 |

## 第一版：统计总页数与达标天数

把统计过程拆成四个步骤：

1. 用列表按顺序保存每天的页数，包含读了 `0` 页的那一天；
2. 准备两个初始值为 `0` 的累加变量：`total` 累计总页数，`hits` 统计达标天数；
3. 用 `for` 循环逐天遍历记录，每轮累加 `total`，并在 `pages >= goal` 时给 `hits` 加 `1`；
4. 把统计逻辑封装为函数，返回包含两项结果的字典，由调用方负责格式化打印。

```python
def weekly_report(records, goal):
    total = 0
    hits = 0
    for pages in records:
        total += pages
        if pages >= goal:
            hits += 1
    return {"总页数": total, "达标天数": hits}


week = [12, 20, 26, 0, 18, 32, 22]
report = weekly_report(week, 20)
print(f"本周共读 {report['总页数']} 页")
print(f"达标 {report['达标天数']} 天")
```

输出：

```text
本周共读 130 页
达标 4 天
```

写这段代码时要留意 `return` 的缩进位置：`return` 必须与 `for` 左对齐，在整轮循环结束后才返回。如果不小心把 `return` 缩进到了循环体内部，函数读完第一天就会立刻返回 `{'总页数': 12, '达标天数': 0}`。

## 用边界输入验证统计逻辑

只跑通一周的常规数据还不够，需要挑几组容易出错的边界输入逐一核对：

| 输入 | 期望总页数 | 期望达标天数 | 验证的边界 |
| --- | ---: | ---: | --- |
| `[20]` | 20 | 1 | 刚好等于目标时是否算达标（`>=` 而非 `>`） |
| `[0, 0]` | 0 | 0 | 全零记录是否会误算为达标天数 |
| `[]` | 0 | 0 | 尚无任何记录时能否正常返回，不报错 |

直接用循环把这几组输入送进函数对照输出：

```python
test_cases = [
    ([20], {"总页数": 20, "达标天数": 1}),
    ([0, 0], {"总页数": 0, "达标天数": 0}),
    ([], {"总页数": 0, "达标天数": 0}),
]

for records, expected in test_cases:
    actual = weekly_report(records, 20)
    print(f"{str(records):<8} -> {actual} (期望 {expected})")
```

输出：

```text
[20]     -> {'总页数': 20, '达标天数': 1} (期望 {'总页数': 20, '达标天数': 1})
[0, 0]   -> {'总页数': 0, '达标天数': 0} (期望 {'总页数': 0, '达标天数': 0})
[]       -> {'总页数': 0, '达标天数': 0} (期望 {'总页数': 0, '达标天数': 0})
```

## 逐天追踪两个累加变量

当统计结果和手算相差 1 天或总和不对时，最直接的排查方法是在循环末尾临时打印每轮状态 `print(pages, total, hits)`，对照手工推演表找第一个出现偏差的位置：

| 当天页数 | 累计页数 (`total`) | 达标天数 (`hits`) |
| ---: | ---: | ---: |
| 12 | 12 | 0 |
| 20 | 32 | 1 |
| 26 | 58 | 2 |
| 0 | 58 | 2 |
| 18 | 76 | 2 |
| 32 | 108 | 3 |
| 22 | 130 | 4 |

两类常见缩进与位置错误一眼就能从追踪输出中看出来：

- 如果原本 7 天的数据只打印了 4 行，检查 `print` 是否误缩进到了 `if pages >= goal:` 里面；
- 如果每行的 `total` 都恰好等于当天的 `pages`，检查 `total = 0` 是否误写进了 `for` 循环体内，导致每轮都被清零。

## 两种平均数的分母怎么选

在统计“平均每天读多少页”之前，先要决定分母取哪一个：

- **按记录日平均**：`总页数 / len(records)`，衡量一段时间内的整体阅读节奏；
- **按实际阅读日平均**：`总页数 / 实际阅读天数`（仅计 `pages > 0` 的天数），衡量每次翻开书时的投入量。

以 `[0, 12, 18]` 为例，总页数为 `30`，按记录日平均是 `10` 页，按实际阅读日平均是 `15` 页。面对空列表或全零列表时，分母可能变成 `0`，必须提前判断，避免触发 `ZeroDivisionError`：

| 记录 | 每个记录日 | 每个阅读日 |
| --- | ---: | ---: |
| `[0, 12, 18]` | 10 | 15 |
| `[0, 0]` | 0 | 无法计算 (`None`) |
| `[]` | 无法计算 (`None`) | 无法计算 (`None`) |

还需注意一个前提：上面的公式建立在“列表里每一项代表一整天”的约定之上。如果数据源允许同一天记多条记录，必须先按日期合并每天的页数，再套用按日统计的函数。

## 进阶整理：同时统计日期、书目与多条记录

把原始日志从纯整数列表扩展为 `(日期, 书名, 页数)` 元组列表后，前面学过的四种容器就会自然各司其职：

- **列表 + 元组**：按顺序保存每一笔原始阅读记录；
- **字典**：把同一天的多条记录合并累加，得到每天的总页数；
- **集合**：统计本周读过多少本不同的书；
- **函数**：将“聚合计算”和“展示输出”分开，方便复用和测试。

```python
def summarize_logs(logs, goal):
    daily_pages = {}
    books = set()

    for day, book, pages in logs:
        daily_pages[day] = daily_pages.get(day, 0) + pages
        if pages > 0:
            books.add(book)

    total = sum(daily_pages.values())
    hits = sum(1 for pages in daily_pages.values() if pages >= goal)
    return {
        "总页数": total,
        "达标天数": hits,
        "每日明细": daily_pages,
        "书目数": len(books),
        "书目列表": sorted(books),
    }


logs = [
    ("周一", "边城", 12),
    ("周二", "小王子", 10),
    ("周二", "边城", 10),
    ("周三", "山海经", 26),
    ("周四", "边城", 0),
]

summary = summarize_logs(logs, goal=20)
print(f"总页数: {summary['总页数']}，达标天数: {summary['达标天数']}")
print(f"本周阅读 {summary['书目数']} 本书: {summary['书目列表']}")
print("每日合计:", summary["每日明细"])
```

输出：

```text
总页数: 58，达标天数: 2
本周阅读 3 本书: ['小王子', '山海经', '边城']
每日合计: {'周一': 12, '周二': 20, '周三': 26, '周四': 0}
```

这里周二的两笔记录（10 页 + 10 页）先在字典里合并成 `20` 页，因此周二正确计入达标天数；周四虽然写了一笔 `0` 页记录，由于判断了 `if pages > 0`，不会把未实际阅读的条目算进书目集合（本例中 `"边城"` 在周一已读过，因此仍包含在集合内）。

到这里，入门阶段的语法和基础容器就串联完成了。下一步可以在[保存阅读记录](../00-language-basics/18-reading-log.md)中给这个小程序加上键盘输入校验、异常处理和本地文件持久化。

## 习题

??? question "习题 1：同时计算两种日均阅读量"

    编写函数 `averages(records)`，接收每日页数列表，返回二元组 `(每个记录日平均, 每个阅读日平均)`。当某一项缺少有效分母（列表为空或没有大于 0 的记录）时，对应位置返回 `None`。用 `[0, 12, 18]`、`[0, 0]`、`[]` 以及本周记录 `[12, 20, 26, 0, 18, 32, 22]` 验证输出。

    ??? note "参考解答"

        ```python
        def averages(records):
            total = 0
            active = 0
            for pages in records:
                total += pages
                if pages > 0:
                    active += 1
            daily = total / len(records) if records else None
            reading = total / active if active else None
            return daily, reading


        for sample in [[0, 12, 18], [0, 0], [], [12, 20, 26, 0, 18, 32, 22]]:
            daily, reading = averages(sample)
            d_str = f"{daily:.2f}" if daily is not None else "None"
            r_str = f"{reading:.2f}" if reading is not None else "None"
            print(f"{str(sample):<30} -> ({d_str}, {r_str})")
        ```

        输出：

        ```text
        [0, 12, 18]                    -> (10.00, 15.00)
        [0, 0]                         -> (0.00, None)
        []                             -> (None, None)
        [12, 20, 26, 0, 18, 32, 22]    -> (18.57, 21.67)
        ```

        本周记录的两项平均数共用分子 `130`，分母分别为 `7`（全部记录日）和 `6`（大于 0 的阅读日）。

??? question "习题 2：统计最长连续达标天数"

    编写函数 `longest_streak(records, goal)`，计算连续达到或超过每日目标 `goal` 的最长天数。例如输入 `[12, 20, 26, 0, 18, 32, 22]` 和 `goal=20`，最长连续达标为 `2` 天（周二周三或周六周日）。测试空列表与全部达标两种边界。

    ??? note "参考解答"

        ```python
        def longest_streak(records, goal):
            best = 0
            current = 0
            for pages in records:
                if pages >= goal:
                    current += 1
                    if current > best:
                        best = current
                else:
                    current = 0
            return best


        print(longest_streak([12, 20, 26, 0, 18, 32, 22], 20))
        print(longest_streak([], 20))
        print(longest_streak([20, 25, 30], 20))
        ```

        输出：

        ```text
        2
        0
        3
        ```

        用 `current` 记录当前连续天数，遇到未达标的日子就清零，并随时用 `best` 保留出现过的最大值。

??? question "习题 3：先按日期合并再统计达标天数"

    现有按次记录的数据 `sessions = [("周一", 8), ("周一", 12), ("周二", 15), ("周三", 0)]`，目标为每天 `20` 页。如果直接把每条记录的页数传给 `weekly_report`，结果错在哪里？请写出先按日期合并后再统计的正确代码。

    ??? note "参考解答"

        直接把 `[8, 12, 15, 0]` 传给 `weekly_report` 会把周一拆成两条记录，两者都小于 `20`，导致达标天数被错算成 `0`（实际周一合计 `20` 页，应达标 `1` 天）。

        正确做法是先用字典按日期累加，再把合并后的每日页数传入统计函数：

        ```python
        def weekly_report(records, goal):
            total = sum(records)
            hits = sum(1 for pages in records if pages >= goal)
            return {"总页数": total, "达标天数": hits}


        sessions = [("周一", 8), ("周一", 12), ("周二", 15), ("周三", 0)]
        daily = {}
        for day, pages in sessions:
            daily[day] = daily.get(day, 0) + pages

        print(daily)
        print(weekly_report(list(daily.values()), 20))
        ```

        输出：

        ```text
        {'周一': 20, '周二': 15, '周三': 0}
        {'总页数': 35, '达标天数': 1}
        ```

## 参考资料

- [Python 官方教程：More Control Flow Tools](https://docs.python.org/3/tutorial/controlflow.html)
- [Python 官方教程：Data Structures](https://docs.python.org/3/tutorial/datastructures.html)
- [Python 标准库文档：Built-in Functions](https://docs.python.org/3/library/functions.html)
