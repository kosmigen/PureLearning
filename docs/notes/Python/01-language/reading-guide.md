# Python 进阶导读

本导读面向已经掌握基本语法、准备深入理解 Python 语言机制的读者。下文先用几段短代码说明名字绑定与容器拷贝的核心差异，再给出本板块各专题的按需查阅入口。示例基于 Python 3.14（核心行为适用于 Python 3.12+）。

## 从一次共享修改说起

假设有一份待执行任务列表，想先留一份备份，再往原列表追加一项新任务：

```python
tasks = ["sync", "backup"]
backup = tasks
tasks.append("cleanup")
print("tasks :", tasks)
print("backup:", backup)
```

输出：

```text
tasks : ['sync', 'backup', 'cleanup']
backup: ['sync', 'backup', 'cleanup']
```

`backup = tasks` 没有复制列表内容，只是让两个名字指向同一个列表对象。通过任意一个名字原地追加元素，另一个名字看到的也是同一个对象。

如果只需要保留一层独立副本，可以调用列表的 `copy()` 方法：

```python
tasks = ["sync", "backup"]
backup = tasks.copy()
tasks.append("cleanup")
print("tasks :", tasks)
print("backup:", backup)
```

输出：

```text
tasks : ['sync', 'backup', 'cleanup']
backup: ['sync', 'backup']
```

当列表里存放的是字符串、整数等不可变对象时，复制外层容器通常已经足够。但如果外层列表里还嵌套着子列表，情况就会不同。

## 区分外层替换与内层修改

下面把数据换成按阶段分组的任务列表，先用 `copy()` 复制外层，再分别做一次内层追加和一次外层替换：

```python
batches = [["auth", "log"], ["cache"]]
backup = batches.copy()
print("同一外层:", backup is batches, "同一首组:", backup[0] is batches[0])

batches[0].append("metrics")
batches[1] = ["queue"]
print("batches:", batches)
print("backup :", backup)
```

输出：

```text
同一外层: False 同一首组: True
batches: [['auth', 'log', 'metrics'], ['queue']]
backup : [['auth', 'log', 'metrics'], ['cache']]
```

两次改动落在不同层级：

- `batches[0].append("metrics")` 修改的是两个外层列表共同引用的第一个子列表，因此 `backup[0]` 同步变化；
- `batches[1] = ["queue"]` 只替换了 `batches` 外层索引 `1` 槽位上的引用，`backup[1]` 仍指向原来的 `["cache"]`。

如果希望两层列表彼此独立，可以逐项复制每个子列表，写成 `backup = [group.copy() for group in batches]`（更深层或不规则结构则使用 `copy.deepcopy()`）。在改动之前，两种复制方式的关系如下：

| 检查表达式 | 仅复制外层 `batches.copy()` | 逐项复制 `[group.copy() for group in batches]` |
| :--- | :--- | :--- |
| `backup == batches` | `True` | `True` |
| `backup is batches` | `False` | `False` |
| `backup[0] is batches[0]` | `True` | `False` |

## 把共享分析带入函数设计

写数据处理函数时，明确“哪些层级被新建、哪些层级仍与调用方共享”能避免隐蔽的状态污染。例如下面的辅助函数只复制外层列表和被修改的那一组：

```python
def add_to_batch(batches: list[list[str]], index: int, item: str) -> list[list[str]]:
    result = batches.copy()
    result[index] = [*batches[index], item]
    return result


original = [["auth", "log"], ["cache"]]
updated = add_to_batch(original, 0, "metrics")

print("updated:", updated)
print("original:", original)
print("共享未改动分组:", updated[1] is original[1])
```

输出：

```text
updated: [['auth', 'log', 'metrics'], ['cache']]
original: [['auth', 'log'], ['cache']]
共享未改动分组: True
```

这种局部复制省去了复制未改动分组的开销，但最后一行输出说明 `updated[1]` 和 `original[1]` 依然指向同一个列表。如果调用方后续还会随意修改 `updated` 里的其他分组，这种做法就不满足完全隔离的要求，需要改为复制所有嵌套可变容器。

## 板块结构与按问题选读

`01-language` 板块按照“对象与容器 → 函数与迭代 → 类与数据模型 → 模块与类型 → 深入语言机制”的顺序组织。每篇专题都可独立查阅，下表按常见问题对应到具体章节：

| 遇到的问题 | 对应专题 |
| :--- | :--- |
| 为什么改了一个变量，另一个也跟着变了？ | [名字绑定](01-basics-and-object-model.md#_4) · [可变性](01-basics-and-object-model.md#mutability) · [浅拷贝与深拷贝](01-basics-and-object-model.md#_6) |
| 不同数据适合放进哪种内置容器？ | [内置类型与容器](02-builtin-types.md) · [控制流与模式匹配](03-control-flow.md) |
| 怎样复用函数逻辑或统一添加前后置处理？ | [函数式编程](04-functions.md) · [闭包](04-functions.md#closures) · [装饰器](04-functions.md#decorators) |
| 怎样按需处理大数据流，并在用完后安全释放资源？ | [迭代器](07-iterators-and-context.md#iteration-protocol) · [生成器](07-iterators-and-context.md#generatorsyield-yield-from) · [上下文管理器](07-iterators-and-context.md#with) |
| 自定义类怎样接入 `len()`、索引或运算符？ | [面向对象进阶](05-oop-and-classes.md) · [数据模型与魔术方法](06-data-model.md) |
| 如何组织模块、设计异常处理和声明静态类型？ | [异常机制](08-exceptions.md) · [模块与包](09-modules-and-packages.md) · [类型注解进阶](10-type-annotations.md) |
| Python 在运行期怎样查找属性和创建类？ | [反射与自省](11-metaprogramming.md#introspectionreflection) · [描述符](11-metaprogramming.md#descriptor-protocol) · [元类](11-metaprogramming.md#init_subclass-metaclass) |

如果想从全局视角串联对象模型、动态类型与字节码执行帧，可阅读[对象、类型与执行模型](overview.md)。若已经熟悉语言核心，准备进入标准库与工程实践，可以继续阅读[通用编程](../02-general-programming/overview.md)或尝试编写一个[自动汇总脚本](../05-applications/automation.md)。

## 习题

??? question "习题 1：改写为完全独立的两层拷贝"

    修改上文的 `add_to_batch(batches, index, item)` 函数，使返回结果与 `original` 在外层和所有内层子列表上都完全独立。验证向 `updated[1]` 追加新元素后，`original[1]` 保持不变。

    ??? note "参考解答"

        逐项复制每个内层列表，再对目标分组追加元素：

        ```python
        def add_to_batch(batches: list[list[str]], index: int, item: str) -> list[list[str]]:
            result = [group.copy() for group in batches]
            result[index].append(item)
            return result


        original = [["auth", "log"], ["cache"]]
        updated = add_to_batch(original, 0, "metrics")
        updated[1].append("redis")

        print("共享未改动分组:", updated[1] is original[1])
        print("original:", original)
        print("updated :", updated)
        ```

        输出：

        ```text
        共享未改动分组: False
        original: [['auth', 'log'], ['cache']]
        updated : [['auth', 'log', 'metrics'], ['cache', 'redis']]
        ```

        仅在刚返回时比较 `updated == original`（或比较值）看不出共享问题；检查 `updated[1] is original[1]` 并做一次后续原地修改，才能真正验证两份容器是否隔离。

??? question "习题 2：判断函数内重新绑定与原地修改的可见性"

    不运行代码，预测下面程序的输出，并说明理由：

    ```python
    def reset_or_append(items: list[int], reset: bool) -> None:
        if reset:
            items = []
        else:
            items.append(99)


    nums = [1, 2]
    reset_or_append(nums, True)
    print("第一次调用后:", nums)
    reset_or_append(nums, False)
    print("第二次调用后:", nums)
    ```

    ??? note "参考解答"

        输出为：

        ```text
        第一次调用后: [1, 2]
        第二次调用后: [1, 2, 99]
        ```

        - 第一次调用中，`items = []` 只是把函数局部名字 `items` 重新绑定到一个新的空列表，外部的 `nums` 依然指向原列表 `[1, 2]`（如果真想在函数内清空原列表，应调用 `items.clear()`）。
        - 第二次调用中，`items.append(99)` 原地修改了 `items` 与 `nums` 共同指向的列表，因此外部可以看到新增的 `99`。

## 参考资料

- [Python 官方文档：Data Model（数据模型）](https://docs.python.org/3/reference/datamodel.html)
- [Python 官方文档：Execution Model（执行模型）](https://docs.python.org/3/reference/executionmodel.html)
- [Python 官方文档：`copy` — 浅拷贝与深拷贝操作](https://docs.python.org/3/library/copy.html)
