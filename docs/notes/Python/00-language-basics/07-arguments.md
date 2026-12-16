# 函数参数与返回值

本文系统梳理 Python 函数的参数种类、实参绑定规则、`*args` 与 `**kwargs`、调用时解包、默认参数求值时机、占位值设计以及多值返回与隐式 `None`。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

函数签名决定了调用者必须传什么、可以省略什么，以及调用方式是否清晰易读。在[入门篇的函数基础](../00-getting-started/16-functions.md)之上，本篇聚焦接口设计与参数传递的完整规则。

## 形参、实参与参数绑定顺序

函数定义中列出的名字叫**形参**（parameter），调用时传入的值叫**实参**（argument）。调用函数时，解释器按固定顺序将实参绑定到形参：

1. 先按从左到右的位置，把**位置实参**依次填入形参空位；
2. 再按名称把**关键字实参**匹配到对应形参；
3. 仍未获得值的形参，使用定义时声明的**默认值**；
4. 若还有必填形参未绑定，或同一形参被重复传值，则抛出 `TypeError`。

```python
def calculate_total(unit_price, quantity=1, discount=0):
    subtotal = unit_price * quantity
    return max(subtotal - discount, 0)


print(calculate_total(25))
print(calculate_total(25, 3))
print(calculate_total(25, discount=10))
print(calculate_total(quantity=2, unit_price=40))
```

输出：

```text
25
75
15
80
```

下表总结了几种常见调用与报错原因：

| 调用方式 | 结果 | 原因 |
| --- | --- | --- |
| `calculate_total(25, 2, 5)` | `45` | 三个位置均按顺序绑定 |
| `calculate_total(25, discount=5)` | `20` | `quantity` 使用默认值 `1` |
| `calculate_total(25, unit_price=30)` | `TypeError` | `unit_price` 通过位置和关键字传入了两次 |
| `calculate_total(quantity=2)` | `TypeError` | 缺少必填形参 `unit_price` |
| `calculate_total(quantity=2, 25)` | `SyntaxError` | 位置实参不能写在关键字实参之后 |

定义函数时同样有语法顺序要求：在普通参数区间内，带默认值的形参必须写在没有默认值的形参之后，否则解析阶段就会报 `SyntaxError`。

## 五类参数与完整签名顺序

Python 支持五种形参类型。如果一个函数同时包含多种参数，定义时的书写顺序必须满足以下结构：

```python
def func(pos_only, /, pos_or_kw, *args, kw_only, **kwargs):
    ...
```

| 参数类别 | 语法标识 | 传入方式 | `inspect.Parameter.kind` |
| --- | --- | --- | --- |
| 仅限位置参数 | 位于 `/` 之前（PEP 570） | 只能按位置传入 | `POSITIONAL_ONLY` |
| 位置或关键字参数 | 普通形参 | 按位置或按名字均可 | `POSITIONAL_OR_KEYWORD` |
| 可变位置参数 | `*args` | 收集多余的位置实参为 `tuple` | `VAR_POSITIONAL` |
| 仅限关键字参数 | 位于 `*` 或 `*args` 之后（PEP 3102） | 只能按名字传入 | `KEYWORD_ONLY` |
| 可变关键字参数 | `**kwargs` | 收集多余的关键字实参为 `dict` | `VAR_KEYWORD` |

### 仅限关键字参数（`*`）

当函数有多个布尔开关、数值阈值或容易传反的选项时，把它们放在单独的 `*` 之后，可以强制调用方写出参数名，避免在调用处出现难以理解的裸数字：

```python
def format_quota(used, limit, *, unit="MB", show_percent=False):
    remaining = max(limit - used, 0)
    text = f"剩余 {remaining}{unit}"
    if show_percent and limit > 0:
        ratio = used / limit * 100
        text += f"（已用 {ratio:.0f}%）"
    return text


print(format_quota(320, 500))
print(format_quota(320, 500, unit="GB", show_percent=True))
```

输出：

```text
剩余 180MB
剩余 180GB（已用 64%）
```

这里如果调用 `format_quota(320, 500, "GB")`，Python 会在进入函数体之前直接抛出 `TypeError: format_quota() takes 2 positional arguments but 3 were given`。

### 仅限位置参数（`/`）

`/` 之前的形参只能按位置传入，适合两类场景：

1. **避免参数名成为对外契约**：像 `len(obj, /)`、`abs(x, /)` 一样，参数名本身没有额外语义，未来重命名形参不会破坏外部调用；
2. **避免与 `**kwargs` 发生键名冲突**：当函数既需要接收一个位置参数，又需要接收任意关键字字典时，把前面的参数设为仅限位置，字典里即使恰好出现同名键也不会报错。

```python
def render_template(template, /, **fields):
    return template.format(**fields)


print(render_template("模板：{template}，版本：{version}", template="invoice", version=2))
```

输出：

```text
模板：invoice，版本：2
```

如果没有 `/`，传入 `template="invoice"` 会与第一个形参 `template` 冲突并抛出 `TypeError`。

## 可变参数与调用时解包

### 用 `*args` 和 `**kwargs` 接收不定数量实参

`*args` 把未匹配的多余位置实参收集为一个元组，`**kwargs` 把未匹配的多余关键字实参收集为一个字典（保持传入顺序）。写在 `*args` 后面的普通形参自动成为仅限关键字参数，不需要再额外写单独的 `*`：

```python
def summarize_orders(*amounts, currency="CNY", **metadata):
    return {
        "count": len(amounts),
        "total": sum(amounts),
        "currency": currency,
        "metadata": metadata,
    }


print(summarize_orders(120, 85, 45, currency="USD", region="APAC", channel="web"))
```

输出：

```text
{'count': 3, 'total': 250, 'currency': 'USD', 'metadata': {'region': 'APAC', 'channel': 'web'}}
```

这里的 `args` 和 `kwargs` 只是约定俗成的名字，真正起作用的是 `*` 和 `**`。函数体中可以像使用普通元组和字典一样遍历它们。

### 调用时用 `*` 和 `**` 解包实参

定义处的 `*` / `**` 负责**收集**，调用处的 `*` / `**` 则负责**展开**：`*iterable` 把任意可迭代对象拆成多个位置实参，`**mapping` 把映射对象拆成多个关键字实参（键必须是 `str`，且不能与已传入的关键字重名）：

```python
def build_url(host, port, path="/", *, scheme="https"):
    return f"{scheme}://{host}:{port}{path}"


endpoint = ("api.example.com", 8443)
options = {"path": "/v1/orders", "scheme": "https"}
print(build_url(*endpoint, **options))
```

输出：

```text
https://api.example.com:8443/v1/orders
```

一次调用中可以多次使用 `*` 或 `**` 解包（例如 `func(*a, *b, **d1, **d2)`），但 `d1` 与 `d2` 中若存在相同键，会抛出 `TypeError: ... got multiple values for keyword argument`。关于容器解包的更多用法，见[解包赋值](05-unpacking.md)。

### 参数透传

编写包装函数、日志代理或适配器时，常通过 `*args, **kwargs` 将收到的实参原样转发给内部函数：

```python
def run_with_log(func, *args, **kwargs):
    print(f"调用 {func.__name__}，args={args}，kwargs={kwargs}")
    return func(*args, **kwargs)


print(run_with_log(calculate_total, 50, quantity=2, discount=15))
```

输出：

```text
调用 calculate_total，args=(50,)，kwargs={'quantity': 2, 'discount': 15}
85
```

## 默认参数的求值时机与可变默认值

Python 的 `def` 是运行期可执行语句。默认参数表达式**只在执行 `def` 定义函数时求值一次**，结果保存在函数对象的 `__defaults__`（位置或关键字参数）与 `__kwdefaults__`（仅限关键字参数）中，而不是每次调用时重新计算。

如果把列表、字典、集合这类可变对象写成默认值，所有省略该参数的调用都会共享同一个对象：

```python
def append_tag_buggy(tag, tags=[]):
    tags.append(tag)
    return tags


print(append_tag_buggy("python"))
print(append_tag_buggy("backend"))
print("函数保存的默认值:", append_tag_buggy.__defaults__)
```

输出：

```text
['python']
['python', 'backend']
函数保存的默认值: (['python', 'backend'],)
```

同理，如果默认值是带时间戳或随机数的调用（例如 `created_at=datetime.now()`），它在函数定义的那一刻就固定了，不会随每次调用更新。

正确做法是以 `None` 作为占位默认值，在函数体内用 **`is None`** 判断并按需创建新对象：

```python
def append_tag(tag, tags=None):
    if tags is None:
        tags = []
    tags.append(tag)
    return tags


existing = []
print(append_tag("python"))
print(append_tag("backend"))
append_tag("cli", existing)
print("调用方传入的列表:", existing)
```

输出：

```text
['python']
['backend']
调用方传入的列表: ['cli']
```

这里必须写 `if tags is None:` 而不能写 `if not tags:`。最后一次调用方刻意传入了空列表 `existing` 并期待它被原地追加；若写成 `if not tags:`，空列表会被判为假并替换成新列表，调用方的 `existing` 就会保持为空。

## 区分“未传入”与假值、空值

### 用 `is None` 区分省略与 `0`

假设分页或截断接口允许调用者不设上限（返回全部元素），也允许把上限明确设为 `0`（返回空列表）。如果写成 `limit = limit or len(items)`，传入 `limit=0` 会因为 `0` 为假而被误当成“未传上限”：

```python
def take_items(items, *, limit=None):
    if limit is None:
        return list(items)
    if limit < 0:
        raise ValueError("limit 不能为负数")
    return list(items[:limit])


print(take_items([10, 20, 30]))
print(take_items([10, 20, 30], limit=0))
print(take_items([10, 20, 30], limit=2))
```

输出：

```text
[10, 20, 30]
[]
[10, 20]
```

### 当 `None` 本身也是有效输入时使用哨兵对象

在更新配置或缓存查询接口中，调用方有时需要明确把某个字段设为 `None`（例如清空值），同时又需要支持“省略该参数表示不修改”。此时不能再用 `None` 充当默认占位，可以在模块顶层创建一个私有的 `object()` 实例作为哨兵值（sentinel）：

```python
_UNSET = object()


def update_profile(profile, *, nickname=_UNSET, bio=_UNSET):
    updated = profile.copy()
    if nickname is not _UNSET:
        updated["nickname"] = nickname
    if bio is not _UNSET:
        updated["bio"] = bio
    return updated


user = {"nickname": "Ada", "bio": "Engineer"}
print(update_profile(user, bio=None))        # 显式清空 bio，保留 nickname
print(update_profile(user, nickname="Lin"))  # 只更新 nickname，保留 bio
```

输出：

```text
{'nickname': 'Ada', 'bio': None}
{'nickname': 'Lin', 'bio': 'Engineer'}
```

因为 `_UNSET` 是唯一的 `object()` 实例，只有真正省略参数时 `is _UNSET` 才为 `True`，不会与 `None`、`False`、`0` 或空字符串混淆。

## 返回值、多值解包与隐式 `None`

### 返回多值与早返回

`return` 后用逗号分隔多个表达式时，函数返回的是一个元组，调用方可以直接解包接收。配合前置守卫分支（早返回），能减少深层嵌套：

```python
def parse_ratio(numerator, denominator):
    if denominator == 0:
        return False, 0.0
    return True, numerator / denominator


ok, value = parse_ratio(3, 4)
print(ok, value)
print(parse_ratio(3, 0))
```

输出：

```text
True 0.75
(False, 0.0)
```

### 检查每条路径避免意外返回 `None`

如果函数执行到末尾仍未遇到 `return`，或者执行了不带表达式的 `return`，返回值就是 `None`。当调用方收到意外的 `None` 时，通常是某个条件分支漏写了 `return`：

```python
def classify_score(score):
    if score >= 90:
        return "A"
    elif score >= 60:
        return "B"
    # 漏掉 else 分支时，score < 60 会隐式返回 None


print(classify_score(85))
print(classify_score(45))
```

输出：

```text
B
None
```

此外，Python 传递参数的方式是**对象引用传递**：在函数体内给形参重新赋值不会影响外部变量，但对传入的可变容器调用原地修改方法会影响调用方。关于名字绑定与作用域的规则，见[变量作用域](08-scope.md)。

### 用 `inspect.signature` 查看函数签名

阅读标准库或第三方库代码时，可以用标准库 `inspect.signature` 直接检视任意可调用对象的参数分类和默认值：

```python
import inspect


def sample(a, /, b=1, *args, flag=False, **kwargs):
    pass


sig = inspect.signature(sample)
print(sig)
for name, param in sig.parameters.items():
    print(f"{name:6s} -> {param.kind.name}, default={param.default!r}")
```

输出：

```text
(a, /, b=1, *args, flag=False, **kwargs)
a      -> POSITIONAL_ONLY, default=<class 'inspect._empty'>
b      -> POSITIONAL_OR_KEYWORD, default=1
args   -> VAR_POSITIONAL, default=<class 'inspect._empty'>
flag   -> KEYWORD_ONLY, default=False
kwargs -> VAR_KEYWORD, default=<class 'inspect._empty'>
```

当默认值为 `inspect.Parameter.empty`（显示为 `<class 'inspect._empty'>`）时，表示该参数没有默认值。函数对象本身作为一等公民的高级特性（闭包、装饰器、偏函数），进一步见[函数、闭包与装饰器](../01-language/04-functions.md)。

## 习题

??? question "习题 1：设计带仅限关键字参数的报价函数"

    编写函数 `quote(price, quantity=1, *, discount=0)`：

    - `price` 为单价，`quantity` 为数量（默认为 `1`），`discount` 为减免金额（默认为 `0`，只能按关键字传入）；
    - 返回 `(应付金额, 实际抵扣金额)` 二元组，两者均不得为负数（假设传入数值均非负）；
    - 验证以下三次调用：`quote(8)`、`quote(8, 3, discount=5)`、`quote(8, discount=10)`，并说明调用 `quote(8, 3, 5)` 会发生什么。

    ??? note "参考解答"

        ```python
        def quote(price, quantity=1, *, discount=0):
            subtotal = price * quantity
            applied = min(discount, subtotal)
            return subtotal - applied, applied


        print(quote(8))
        print(quote(8, 3, discount=5))
        due, used = quote(8, discount=10)
        print(due, used)
        ```

        输出：

        ```text
        (8, 0)
        (19, 5)
        0 8
        ```

        - 抵扣金额超过总价时，通过 `min(discount, subtotal)` 截断实际抵扣额，保证应付金额与实际抵扣金额均非负；
        - 调用 `quote(8, 3, 5)` 会触发 `TypeError`，因为 `discount` 位于 `*` 之后，属于仅限关键字参数，不能按位置传入。

??? question "习题 2：排查 `if not items` 与 `**kwargs` 键冲突"

    下面两个函数分别存在一处参数设计缺陷，请指出触发错误的调用方式，并给出修改后的实现：

    ```python
    def collect(value, target=None):
        if not target:
            target = []
        target.append(value)
        return target


    def build_record(name, **attrs):
        return {"record_name": name, **attrs}
    ```

    提示：考虑向 `collect` 传入一个已有空列表 `buf = []`，以及向 `build_record` 传入键名为 `"name"` 的额外属性。

    ??? note "参考解答"

        1. `collect` 中 `if not target:` 会把调用方显式传入的空列表 `[]` 误判为“未传入”，从而创建新列表而不是追加到原列表 `buf` 中。应改为 `if target is None:`。
        2. `build_record("user", name="Alice")` 会因形参 `name` 与关键字 `name` 重复而触发 `TypeError`。将 `name` 改为仅限位置参数（放在 `/` 前）即可消除冲突。

        修改后的代码：

        ```python
        def collect(value, target=None):
            if target is None:
                target = []
            target.append(value)
            return target


        def build_record(name, /, **attrs):
            return {"record_name": name, **attrs}


        buf = []
        collect("ok", buf)
        print(buf)
        print(build_record("user", name="Alice", role="admin"))
        ```

        输出：

        ```text
        ['ok']
        {'record_name': 'user', 'name': 'Alice', 'role': 'admin'}
        ```

??? question "习题 3：用哨兵值实现可选字段更新"

    编写函数 `configure(timeout=..., retries=...)`，用于从默认配置 `{"timeout": 5, "retries": 3}` 生成新配置：

    - 省略参数时保留默认值；
    - 允许显式传入 `timeout=None`（表示无超时限制）或 `retries=0`（表示不重试）；
    - 验证 `configure()`、`configure(timeout=None)` 与 `configure(retries=0)` 的输出。

    ??? note "参考解答"

        ```python
        _UNSET = object()


        def configure(*, timeout=_UNSET, retries=_UNSET):
            config = {"timeout": 5, "retries": 3}
            if timeout is not _UNSET:
                config["timeout"] = timeout
            if retries is not _UNSET:
                config["retries"] = retries
            return config


        print(configure())
        print(configure(timeout=None))
        print(configure(retries=0))
        ```

        输出：

        ```text
        {'timeout': 5, 'retries': 3}
        {'timeout': None, 'retries': 3}
        {'timeout': 5, 'retries': 0}
        ```

        使用私有哨兵 `_UNSET` 后，“未传参数”“传入 `None`”和“传入 `0`”三种语义互不干扰。

## 参考资料

- [Python 官方教程：More on Defining Functions](https://docs.python.org/3/tutorial/controlflow.html#more-on-defining-functions)
- [Python 语言参考：Function definitions](https://docs.python.org/3/reference/compound_stmts.html#function-definitions)
- [Python 语言参考：Calls](https://docs.python.org/3/reference/expressions.html#calls)
- [PEP 3102 – Keyword-Only Arguments](https://peps.python.org/pep-3102/)
- [PEP 570 – Python Positional-Only Parameters](https://peps.python.org/pep-0570/)
- [Python 标准库文档：inspect.signature](https://docs.python.org/3/library/inspect.html#inspect.signature)
