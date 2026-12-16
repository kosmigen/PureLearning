# 面向对象基础

本文介绍 Python 类的定义与实例化、`self` 绑定机制、实例属性与类属性的区别、方法类型、`@property` 计算与校验属性、基础特殊方法以及 `dataclass` 简化写法。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

设计一个类时，通常从对象允许执行的操作倒推它需要保存哪些状态。把数据以及维护数据有效性的检查放进同一个类里，所有调用方就能复用同一套规则，而不用在程序各处重复校验。

## 定义类与创建实例

使用 `class` 关键字定义类，类名按 PEP 8 约定采用大驼峰命名（`PascalCase`）。下面定义一个银行账户类，每个账户各自维护户主与余额：

```python
class BankAccount:
    def __init__(self, owner, balance=0):
        if balance < 0:
            raise ValueError("初始余额不能为负")
        self.owner = owner
        self.balance = balance

    def deposit(self, amount):
        if amount <= 0:
            raise ValueError("存入金额必须大于 0")
        self.balance += amount


alice = BankAccount("Alice", 100)
bob = BankAccount("Bob")
alice.deposit(50)
alice.deposit(25)
print(alice.owner, alice.balance)
print(bob.owner, bob.balance)
```

输出：

```text
Alice 175
Bob 0
```

调用 `BankAccount("Alice", 100)` 时发生的过程：

1. Python 先创建一个新的 `BankAccount` 实例对象；
2. 自动调用该类的 `__init__` 初始化方法，把新建的实例作为第一个实参传给 `self`，把 `"Alice"` 和 `100` 分别传给 `owner` 与 `balance`；
3. `__init__` 通过 `self.owner = owner`、`self.balance = balance` 把初始状态写入当前实例；
4. 返回初始化完成的新实例。

两个账户各自持有独立的状态，因此向 `alice` 存钱不会影响 `bob` 的余额。注意 `__init__` 只负责初始化实例，**不能返回非 `None` 的值**，否则会触发 `TypeError`。

## `self` 从哪里来

沿用上面的 `BankAccount`，调用 `alice.deposit(50)` 与显式写成 `BankAccount.deposit(alice, 50)` 是等价的：

```python
BankAccount.deposit(bob, 40)
print(bob.balance)
```

输出：

```text
40
```

通过实例访问方法（`alice.deposit`）时，Python 会自动把实例 `alice` 和函数对象绑定成一个**绑定方法（bound method）**，调用时把 `alice` 作为第一个位置参数传入，调用方只需要提供后面的 `amount`。

这里有两个常见初学错误：

- **定义方法时漏写 `self`**：例如写成 `def deposit(amount):`，调用 `alice.deposit(50)` 时解释器会传入 `(alice, 50)` 两个参数，直接触发 `TypeError: BankAccount.deposit() takes 1 positional argument but 2 were given`。
- **在 `__init__` 中漏写 `self.`**：写 `balance = 0` 只会创建一个局部变量，函数返回后立刻销毁；必须写 `self.balance = 0` 才会把属性存到实例字典（`self.__dict__`）中。

## 实例属性与类属性

直接写在类体顶层的赋值是**类属性**，归类本身所有，所有实例默认共享；在 `__init__` 或其他方法中通过 `self.xxx = ...` 赋值的是**实例属性**，每个实例各自一份。

查找 `obj.attr` 时，Python 先查实例自身（`obj.__dict__`），找不到再沿类本身（`type(obj).__dict__`）及父类查找。

### 警惕可变类属性陷阱

如果把列表、字典、集合这类**可变对象**直接作为类属性，所有实例在没有同名实例属性时会指向**同一个对象**，原地修改会互相串改：

```python
class BrokenPlaylist:
    tracks = []  # 错误：可变对象作为类属性，所有实例共享同一个列表


a = BrokenPlaylist()
b = BrokenPlaylist()
a.tracks.append("Track 1")
print("b 的列表:", b.tracks)
print("是否同一对象:", a.tracks is b.tracks)
```

输出：

```text
b 的列表: ['Track 1']
是否同一对象: True
```

正确做法是把每个实例独立拥有的可变容器放进 `__init__` 中新建，只把真正共享的只读常量（例如默认货币单位或版本号）放在类属性上：

```python
class Playlist:
    default_format = "MP3"  # 不可变共享常量，适合放在类上

    def __init__(self, name):
        self.name = name
        self.tracks = []  # 每次实例化都创建独立列表

    def add(self, title):
        if not title.strip():
            raise ValueError("曲目名不能为空")
        self.tracks.append(title)

    def count(self):
        return len(self.tracks)


rock = Playlist("Rock")
jazz = Playlist("Jazz")
rock.add("Bohemian Rhapsody")
rock.add("Stairway to Heaven")
print(rock.count(), jazz.count(), rock.default_format)
print("列表是否共享:", rock.tracks is jazz.tracks)
```

输出：

```text
2 0 MP3
列表是否共享: False
```

另外，对不可变类属性执行 `rock.default_format = "FLAC"` 不会修改 `Playlist.default_format`，而是在 `rock` 实例自身创建一个同名的实例属性，遮蔽类属性，其他实例读到的仍然是 `"MP3"`。

## 维护对象不变量与 `@property`

对象设计有一条实用原则：**只保存一份核心事实，派生值按需计算**。例如 `Playlist` 通过 `count()` 动态计算 `len(self.tracks)`，而不是另外存一个 `self.total` 字段——否则以后增加 `remove()` 方法时，只要忘记同步更新 `self.total`，对象状态就会自相矛盾。

对于需要像普通属性一样读取、但底层需要实时计算或赋值校验的字段，可以使用 `@property`：

```python
class DownloadTask:
    def __init__(self, filename, total_mb):
        if total_mb <= 0:
            raise ValueError("文件大小必须为正")
        self.filename = filename
        self._total_mb = total_mb
        self._downloaded_mb = 0

    def advance(self, delta_mb):
        if delta_mb < 0 or self._downloaded_mb + delta_mb > self._total_mb:
            raise ValueError("下载增量超出有效范围")
        self._downloaded_mb += delta_mb

    @property
    def downloaded_mb(self):
        return self._downloaded_mb

    @property
    def remaining_mb(self):
        return self._total_mb - self._downloaded_mb

    @property
    def progress(self):
        return self._downloaded_mb / self._total_mb


task = DownloadTask("archive.tar.gz", 200)
task.advance(50)
print(f"已下载 {task.downloaded_mb} MB，剩余 {task.remaining_mb} MB，进度 {task.progress:.0%}")
```

输出：

```text
已下载 50 MB，剩余 150 MB，进度 25%
```

如果需要允许外部以赋值语法修改某个属性、同时保留校验逻辑，可以配对编写 `@属性名.setter`：

```python
class Temperature:
    def __init__(self, celsius):
        self.celsius = celsius  # 触发下方 setter 进行统一校验

    @property
    def celsius(self):
        return self._celsius

    @celsius.setter
    def celsius(self, value):
        if value < -273.15:
            raise ValueError("温度不能低于绝对零度（-273.15 °C）")
        self._celsius = float(value)


t = Temperature(25)
t.celsius = 30
print(t.celsius)
```

输出：

```text
30.0
```

Python 不提供语法层面的强制私有访问控制，而是通过命名约定表达封装意图：

- **单下划线前缀**（如 `_total_mb`）：约定为内部实现细节，调用方应通过公开方法或 `@property` 访问，不直接篡改。
- **双下划线前缀**（如 `__secret`，且不以双下划线结尾）：解释器会触发**名称改写（name mangling）**，自动把属性名改写为 `_ClassName__secret`，主要用于防止继承链中子类无意覆盖父类的内部属性，而不是用来做安全加密。

## 实例方法、类方法与静态方法

类里可以定义三种常见方法，按它们是否需要访问实例或类来区分：

| 方法类型 | 装饰器 | 第一个参数 | 典型用途 |
| --- | --- | --- | --- |
| 实例方法 | 无 | `self`（当前实例） | 读取或修改某个实例的状态 |
| 类方法 | `@classmethod` | `cls`（当前类） | 备选构造器（如 `from_dict`、`from_text`）或操作类级配置 |
| 静态方法 | `@staticmethod` | 无 | 与类语义相关、但不需要读写类或实例状态的工具函数 |

```python
class ServerEndpoint:
    def __init__(self, host, port):
        if not self.is_valid_port(port):
            raise ValueError(f"非法端口：{port}")
        self.host = host
        self.port = port

    @classmethod
    def from_text(cls, text):
        host, port_str = text.rsplit(":", 1)
        return cls(host, int(port_str))

    @staticmethod
    def is_valid_port(port):
        return isinstance(port, int) and 1 <= port <= 65535

    def url(self):
        return f"http://{self.host}:{self.port}"


ep = ServerEndpoint.from_text("127.0.0.1:8080")
print(ep.url())
print(ServerEndpoint.is_valid_port(70000))
```

输出：

```text
http://127.0.0.1:8080
False
```

在 `from_text` 中使用 `cls(...)` 而不是写死 `ServerEndpoint(...)`，这样当子类继承 `ServerEndpoint` 并调用 `SubEndpoint.from_text(...)` 时，返回的是子类实例而不是父类实例。

## 常用特殊方法与 `dataclass`

Python 通过双下划线命名的**特殊方法（special methods）**让自定义对象融入语言内置操作。日常最先用到的是以下三个：

- **`__repr__(self)`**：面向开发者的调试表示，在交互式解释器、日志和容器（如打印列表 `[obj]`）中显示；习惯上尽量写成能看出构造方式的格式，例如 `Point(x=3, y=4)`。
- **`__str__(self)`**：面向终端用户的友好字符串，由 `str(obj)` 和 `print(obj)` 调用；如果未定义 `__str__`，Python 会自动回退到 `__repr__`。
- **`__eq__(self, other)`**：定义 `==` 的值相等规则。未定义时，`==` 默认退化为对象身份比较（`is`），即使两个实例字段完全一样结果也是 `False`。

```python
class Point:
    def __init__(self, x, y):
        self.x = x
        self.y = y

    def __repr__(self):
        return f"Point(x={self.x!r}, y={self.y!r})"

    def __str__(self):
        return f"({self.x}, {self.y})"

    def __eq__(self, other):
        if not isinstance(other, Point):
            return NotImplemented
        return (self.x, self.y) == (other.x, other.y)


p1 = Point(3, 4)
p2 = Point(3, 4)
print(p1)           # 调用 __str__
print([p1])         # 容器内调用 __repr__
print(p1 == p2)     # 调用 __eq__
```

输出：

```text
(3, 4)
[Point(x=3, y=4)]
True
```

如果一个类主要用来承载结构化数据，手写 `__init__`、`__repr__` 和 `__eq__` 很快会变得繁琐。标准库 `dataclasses` 提供的 `@dataclass` 装饰器可以按类型注解自动生成这些方法：

```python
from dataclasses import dataclass, field


@dataclass
class TaskItem:
    title: str
    priority: int = 1
    tags: list[str] = field(default_factory=list)


t1 = TaskItem("编写文档", tags=["python"])
t2 = TaskItem("编写文档", tags=["python"])
t3 = TaskItem("修复构建")
print(t1)
print(t1 == t2, t1.tags is t3.tags)
```

输出：

```text
TaskItem(title='编写文档', priority=1, tags=['python'])
True False
```

在 `@dataclass` 中给可变字段设默认值时，必须使用 `field(default_factory=list)`，Python 也会在定义阶段主动拦截直接写 `tags: list[str] = []` 的错误。

## 什么时候需要写类

并不是所有代码都应该塞进类里：

- 如果只是把一组输入转换成输出、不需要跨多次调用维护持续状态，直接写函数（必要时配合字典或元组）更直白、也更易测试。
- 当程序需要同时管理多个独立实体、每个实体都有持续变化的状态，且每次修改都要遵守同一组不变量检查时，定义类能把状态和规则紧密绑定在一起。

接下来可以在[继承与多态](16-inheritance.md)中学习如何通过继承与组合复用类之间的行为；若希望深入了解描述符、元类、槽位（`__slots__`）和完整数据模型协议，可参阅[面向对象与类机制](../01-language/05-oop-and-classes.md)与[数据模型与魔术方法](../01-language/06-data-model.md)。

## 习题

??? question "习题 1：验证对象隔离与非法修改不破坏原有状态"

    基于正文中的 `DownloadTask` 类（或自行实现一个带 `total`、`current`、`advance(delta)` 和只读 `@property def left` 的 `Progress` 类），编写代码验证以下三件事并打印结果：

    1. 两个 `Progress(10)` 实例互相独立，推进第一个不影响第二个；
    2. 第一个实例恰好推进到 `10` 时，`left` 为 `0`；
    3. 再尝试推进 `1` 时抛出 `ValueError`，且异常发生后 `current` 仍然保持 `10` 不变。

    ??? note "参考解答"

        ```python
        class Progress:
            def __init__(self, total):
                if total <= 0:
                    raise ValueError("总量必须为正")
                self._total = total
                self._current = 0

            def advance(self, delta):
                if delta < 0 or self._current + delta > self._total:
                    raise ValueError("进度超出范围")
                self._current += delta

            @property
            def current(self):
                return self._current

            @property
            def left(self):
                return self._total - self._current


        first = Progress(10)
        second = Progress(10)
        first.advance(10)
        print("first.left:", first.left, "second.left:", second.left)

        try:
            first.advance(1)
        except ValueError as err:
            print("成功拒绝非法推进:", err)
            print("失败后 first.current 保持不变:", first.current)
        else:
            print("错误：超范围推进未被拦截")
        ```

        输出：

        ```text
        first.left: 0 second.left: 10
        成功拒绝非法推进: 进度超出范围
        失败后 first.current 保持不变: 10
        ```

        先做边界校验、再更新 `self._current`，就能保证失败的操作不会把对象留在半修改状态。

??? question "习题 2：修复可变类属性并实现只读总价"

    下面的 `Cart` 类存在可变类属性和冗余状态同步问题，请修复它：

    ```python
    class Cart:
        items = []
        total = 0

        def add(self, name, price):
            self.items.append((name, price))
            self.total += price
    ```

    要求：每个购物车实例拥有独立的商品清单；`price` 为负数时抛出 `ValueError`；`total` 改为只读 `@property` 动态汇总；实现 `remove(name)` 删除第一个匹配商品名（找不到时抛出 `KeyError`）。

    ??? note "参考解答"

        ```python
        class Cart:
            def __init__(self):
                self._items = []

            def add(self, name, price):
                if price < 0:
                    raise ValueError("价格不能为负")
                self._items.append((name, float(price)))

            def remove(self, name):
                for idx, (item_name, _) in enumerate(self._items):
                    if item_name == name:
                        del self._items[idx]
                        return
                raise KeyError(f"购物车中没有商品：{name}")

            @property
            def total(self):
                return sum(price for _, price in self._items)


        c1, c2 = Cart(), Cart()
        c1.add("键盘", 299)
        c1.add("鼠标", 99)
        c1.remove("鼠标")
        print("c1 合计:", c1.total, "c2 合计:", c2.total)
        ```

        输出：

        ```text
        c1 合计: 299.0 c2 合计: 0
        ```

??? question "习题 3：为类添加备选构造器与值相等比较"

    定义一个 `Product` 类，包含 `sku`（字符串）、`name`（字符串）和 `price`（浮点数，不能为负）。实现：

    - 类方法 `from_csv_line(cls, line)`，接收形如 `"P001,机械键盘,299.0"` 的字符串并返回 `Product` 实例；
    - `__repr__` 与 `__eq__`，使相同字段的两个实例满足 `p1 == p2`。

    ??? note "参考解答"

        ```python
        class Product:
            def __init__(self, sku, name, price):
                if price < 0:
                    raise ValueError("价格不能为负")
                self.sku = sku
                self.name = name
                self.price = float(price)

            @classmethod
            def from_csv_line(cls, line):
                sku, name, price_str = [part.strip() for part in line.split(",")]
                return cls(sku, name, float(price_str))

            def __repr__(self):
                return f"Product(sku={self.sku!r}, name={self.name!r}, price={self.price!r})"

            def __eq__(self, other):
                if not isinstance(other, Product):
                    return NotImplemented
                return (self.sku, self.name, self.price) == (other.sku, other.name, other.price)


        p1 = Product.from_csv_line("P001, 机械键盘, 299")
        p2 = Product("P001", "机械键盘", 299.0)
        print(p1)
        print("是否相等:", p1 == p2)
        ```

        输出：

        ```text
        Product(sku='P001', name='机械键盘', price=299.0)
        是否相等: True
        ```

## 参考资料

- [Python 官方教程：Classes](https://docs.python.org/3/tutorial/classes.html)
- [Python 语言参考：Data model](https://docs.python.org/3/reference/datamodel.html)
- [Python 内置函数：`property()`、`classmethod()`、`staticmethod()`](https://docs.python.org/3/library/functions.html)
- [Python 标准库：`dataclasses` — Data Classes](https://docs.python.org/3/library/dataclasses.html)
