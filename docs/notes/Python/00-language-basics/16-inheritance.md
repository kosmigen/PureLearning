# 继承与多态

本文介绍 Python 的单继承与方法重写、`super()` 与方法解析顺序（MRO）、类型判断、多态与鸭子类型、抽象基类（`abc`），以及继承与组合的设计取舍。示例基于 Python 3.14（标准语法适用于 Python 3.12+）。

多态让调用方用统一的方式操作不同对象，而不必到处写 `if/elif` 分支判断类型；继承用于复用多个相关类的共同实现；如果只是某一个可变步骤需要替换，把这一步封装成独立对象通过参数传入（组合）往往更灵活。

## 单继承与方法重写

在类名后的括号里写出父类名称，即可声明继承关系。子类会自动拥有父类的属性和方法，并可以通过定义同名方法来**重写（override）**特定行为：

```python
class Notification:
    def __init__(self, recipient, message):
        self.recipient = recipient
        self.message = message

    def format_body(self):
        return f"发给 {self.recipient}：{self.message}"


class EmailNotification(Notification):
    def format_body(self):
        return f"[邮件] 收件人 {self.recipient} | 正文：{self.message}"


class SmsNotification(Notification):
    def format_body(self):
        return f"[短信] {self.recipient}：{self.message[:20]}"


queue = [
    Notification("admin", "系统启动完成"),
    EmailNotification("dev@example.com", "构建任务已通过全部检查"),
    SmsNotification("13800138000", "您的验证码是 492810，请在 5 分钟内输入"),
]

for item in queue:
    print(item.format_body())
```

输出：

```text
发给 admin：系统启动完成
[邮件] 收件人 dev@example.com | 正文：构建任务已通过全部检查
[短信] 13800138000：您的验证码是 492810，请在 5 分
```

循环体始终只调用 `item.format_body()`，实际执行哪一个实现取决于运行时对象的真实类型，这就是多态的直观表现。

设计类层次时先看差异大小：如果两种对象仅仅差一个标签或单位字符串，直接给同一个类增加一个 `unit` 或 `channel` 属性就够了；当它们的计算规则、校验逻辑或依赖资源开始分叉时，再拆分子类。

## 用 `super()` 扩展父类逻辑

当子类需要新增自己的属性并重写 `__init__` 时，应显式调用 `super().__init__(...)` 复用父类的初始化与校验逻辑。下面以音视频时长换算为例，普通媒体条目按原速播放，倍速条目则按倍速折算实际收听用时：

```python
class MediaClip:
    def __init__(self, title, minutes):
        if minutes < 0:
            raise ValueError("时长不能为负")
        self.title = title
        self.minutes = minutes

    def elapsed(self):
        return self.minutes

    def summary(self):
        return f"《{self.title}》用时 {self.elapsed():.1f} 分钟"


class AudioClip(MediaClip):
    def __init__(self, title, minutes, speed=1.0):
        super().__init__(title, minutes)
        if speed <= 0:
            raise ValueError("倍速必须大于 0")
        self.speed = speed

    def elapsed(self):
        return self.minutes / self.speed


clip = AudioClip("技术播客第 12 期", 30, speed=1.5)
print(clip.summary())
```

输出：

```text
《技术播客第 12 期》用时 20.0 分钟
```

跟踪 `clip.summary()` 的查找过程：

1. `AudioClip` 没有重写 `summary`，因此调用继承自 `MediaClip` 的 `summary` 方法；
2. 进入 `MediaClip.summary` 时，`self` 依然指向 `AudioClip` 实例 `clip`；
3. 方法体内执行 `self.elapsed()` 时，Python 再次从 `clip` 的类型 `AudioClip` 开始查找，命中子类带除法的 `elapsed()`，算出 `20.0` 分钟。

如果在父类 `summary` 里写死 `MediaClip.elapsed(self)`，就会跳过动态查找，哪怕子类重写了 `elapsed`，输出仍会退回 `30.0` 分钟。

## 方法解析顺序（MRO）与类型判断

### MRO 与 `super()` 的查找路径

Python 支持单继承和多继承。每个类在创建时都会按 **C3 线性化算法**计算出唯一的方法解析顺序（Method Resolution Order），可通过 `cls.__mro__` 或 `cls.mro()` 查看。

`super()` 并不是“永远直接调用父类”，而是**沿着当前实例类型的 MRO 列表找下一个类**。在多继承或混入（Mixin）场景下，这种协作机制能让菱形继承中的共同基类只初始化一次：

```python
class Base:
    def __init__(self):
        print("Base.__init__")


class LogMixin(Base):
    def __init__(self):
        print("LogMixin.__init__")
        super().__init__()


class CacheMixin(Base):
    def __init__(self):
        print("CacheMixin.__init__")
        super().__init__()


class Service(LogMixin, CacheMixin):
    def __init__(self):
        print("Service.__init__")
        super().__init__()


print([cls.__name__ for cls in Service.__mro__])
Service()
```

输出：

```text
['Service', 'LogMixin', 'CacheMixin', 'Base', 'object']
Service.__init__
LogMixin.__init__
CacheMixin.__init__
Base.__init__
```

所有 Python 类默认都隐式继承自顶层根类 `object`。

### `isinstance`、`issubclass` 与 `type`

沿用前面的 `MediaClip`、`AudioClip` 和实例 `clip`。检查对象或类的继承关系时，优先使用 `isinstance()` 和 `issubclass()`，而不是用 `type(obj) is ...`：

```python
print(isinstance(clip, AudioClip))             # True
print(isinstance(clip, MediaClip))             # True：子类实例同时属于父类
print(isinstance(clip, (AudioClip, str)))      # True：元组或联合类型均可
print(isinstance(clip, AudioClip | str))       # True：Python 3.10+ 支持 |
print(type(clip) is MediaClip)                 # False：只检查精确类，不认继承
print(issubclass(AudioClip, MediaClip))        # True
```

输出：

```text
True
True
True
True
False
True
```

`type(obj) is MediaClip` 会把子类实例排除在外，破坏多态；只有在极少数确实需要排除子类的场景才使用精确类型比较。

## 多态与鸭子类型

在 Python 中，多态并不要求不同类拥有共同的父类。只要对象提供了调用方所需的方法名和签名，同一段代码就能处理它们，这种风格称为**鸭子类型（duck typing）**：

```python
class Podcast:
    def __init__(self, title, minutes):
        self.title = title
        self.minutes = minutes

    def summary(self):
        return f"播客《{self.title}》{self.minutes} 分钟"


class Memo:
    def __init__(self, text):
        self.text = text

    def summary(self):
        return f"备忘：{self.text}"


def print_summary(item):
    print(item.summary())


print_summary(Podcast("访谈录", 30))
print_summary(Memo("下午三点同步接口文档"))
```

输出：

```text
播客《访谈录》30 分钟
备忘：下午三点同步接口文档
```

`Podcast` 和 `Memo` 之间没有任何继承关系，但两者都实现了无参的 `summary()` 方法，因此都能传给 `print_summary`。

不过，鸭子类型只约束方法名和参数形式，**相同的方法名仍然需要相同的业务语义与单位**。例如两个类都有 `.amount` 属性，但一个表示“字节数”、另一个表示“秒数”，把它们直接加在一起虽然不会触发语法报错，算出来的数字却毫无意义。

## 用抽象基类约束接口

在多人协作或定义插件扩展点时，如果希望强制子类必须实现某些方法、否则在实例化时立刻报错，可以继承标准库 `abc.ABC` 并使用 `@abstractmethod` 装饰器：

```python
from abc import ABC, abstractmethod


class StorageBackend(ABC):
    @abstractmethod
    def save(self, key, value):
        """保存一条键值记录。"""

    @abstractmethod
    def load(self, key):
        """按 key 读取记录。"""


class MemoryStorage(StorageBackend):
    def __init__(self):
        self._data = {}

    def save(self, key, value):
        self._data[key] = value

    def load(self, key):
        return self._data[key]


store = MemoryStorage()
store.save("theme", "dark")
print(store.load("theme"))

try:
    StorageBackend()
except TypeError as err:
    print("抽象基类不能直接实例化：", err)
```

输出：

```text
dark
抽象基类不能直接实例化： Can't instantiate abstract class StorageBackend without an implementation for abstract methods 'load', 'save'
```

如果某个子类漏写了 `load` 方法，尝试创建该子类实例时同样会立即抛出 `TypeError`，把接口遗漏尽早暴露在初始化阶段。

## 继承还是组合

很多面向对象设计问题都来自把“包含关系（has-a）”误写成了“继承关系（is-a）”。例如一个播单（`Playlist`）管理许多条 `MediaClip`，播单本身并不是一条媒体片段，应该把片段列表作为属性保存在播单里，而不是让 `Playlist` 继承 `MediaClip`。

当对象中只有某一个变化点（如格式化规则、计费策略、排序方式）经常替换时，通过**组合**把该能力作为参数传入，通常比不断派生子类更清晰：

```python
class BytesUnit:
    def format(self, amount):
        return f"{amount} B"


class SecondsUnit:
    def format(self, amount):
        return f"{amount} s"


class Metric:
    def __init__(self, name, amount, unit):
        self.name = name
        self.amount = amount
        self.unit = unit

    def describe(self):
        return f"{self.name} · {self.unit.format(self.amount)}"


print(Metric("响应大小", 512, BytesUnit()).describe())
print(Metric("请求耗时", 1.8, SecondsUnit()).describe())
```

输出：

```text
响应大小 · 512 B
请求耗时 · 1.8 s
```

`Metric` 不关心具体有多少种单位，只依赖传入对象具备 `format(amount)` 方法。日后新增百分比或毫秒单位时，不需要修改 `Metric` 代码，也不用为每种组合创建子类。

| 对比维度 | 继承（is-a） | 组合（has-a） |
| --- | --- | --- |
| 关系语义 | 子类是父类的一种特化，可在需要父类处直接替代 | 对象持有一个或多个协作对象来委托部分职责 |
| 耦合程度 | 较高，父类内部改动容易波及子类 | 较低，只依赖协作对象的公开方法 |
| 运行期切换 | 实例创建后类层次基本固定 | 可随时传入或替换不同的策略对象 |
| 适合场景 | 多个类型共享稳定的初始化、校验和模板流程 | 只需要替换某一步算法、格式或外部依赖 |

更深入的 `Protocol` 结构化子类型、Mixin 规范与 `__init_subclass__` 钩子机制，可继续阅读[面向对象与类机制](../01-language/05-oop-and-classes.md)（前置概念见[面向对象基础](15-classes.md)）。

## 习题

??? question "习题 1：为组合设计新增百分比单位并校验范围"

    沿用正文中的 `Metric` 类，实现一个新的单位类 `PercentUnit`。约定传入的 `amount` 是 `0` 到 `1` 之间的小数，`0.375` 应格式化为 `37.5%`；若超出 `[0, 1]` 范围则抛出 `ValueError`。不修改 `Metric` 代码，测试正常值 `0.375` 与越界值 `1.2`。

    ??? note "参考解答"

        ```python
        class PercentUnit:
            def format(self, amount):
                if not 0 <= amount <= 1:
                    raise ValueError("百分比数值应在 0 到 1 之间")
                return f"{amount:.1%}"


        class Metric:
            def __init__(self, name, amount, unit):
                self.name = name
                self.amount = amount
                self.unit = unit

            def describe(self):
                return f"{self.name} · {self.unit.format(self.amount)}"


        print(Metric("缓存命中率", 0.375, PercentUnit()).describe())

        try:
            Metric("缓存命中率", 1.2, PercentUnit()).describe()
        except ValueError as err:
            print("拒绝非法百分比:", err)
        ```

        输出：

        ```text
        缓存命中率 · 37.5%
        拒绝非法百分比: 百分比数值应在 0 到 1 之间
        ```

        `Metric` 无需增加任何 `isinstance` 判断，新增一种单位只需编写一个新的格式化类。

??? question "习题 2：判断菱形继承中的 MRO 与 `super()` 执行顺序"

    阅读下面的类定义，不运行代码先推演 `D.__mro__` 以及 `D().greet()` 的返回值，再运行验证。

    ```python
    class A:
        def greet(self):
            return ["A"]

    class B(A):
        def greet(self):
            return ["B"] + super().greet()

    class C(A):
        def greet(self):
            return ["C"] + super().greet()

    class D(B, C):
        def greet(self):
            return ["D"] + super().greet()
    ```

    ??? note "参考解答"

        - `D.__mro__` 顺序为 `(D, B, C, A, object)`；
        - `D().greet()` 返回 `['D', 'B', 'C', 'A']`。

        解析：`D.greet` 里的 `super()` 找到 `B.greet`；`B.greet` 里的 `super()` 按 `D` 的 MRO 继续向后找，跳到 `C.greet`（而不是直接跳到 `A`）；`C.greet` 再找到 `A.greet`。因此共同基类 `A` 只会被调用一次。

??? question "习题 3：把不合理的继承重构为组合"

    下面这段代码让 `Library` 继承了 `Book`，导致 `Library` 被迫带上单本书的 `title` 和 `pages` 属性：

    ```python
    class Book:
        def __init__(self, title, pages):
            self.title = title
            self.pages = pages

    class Library(Book):
        def __init__(self):
            super().__init__("", 0)
            self.books = []
    ```

    请用组合重构 `Library`，提供 `add(book)`、`total_pages()` 和 `titles()` 方法，并测试添加两本书后的结果。

    ??? note "参考解答"

        ```python
        class Book:
            def __init__(self, title, pages):
                if pages <= 0:
                    raise ValueError("页数必须为正")
                self.title = title
                self.pages = pages


        class Library:
            def __init__(self):
                self._books = []

            def add(self, book):
                self._books.append(book)

            def total_pages(self):
                return sum(book.pages for book in self._books)

            def titles(self):
                return [book.title for book in self._books]


        lib = Library()
        lib.add(Book("代码大全", 914))
        lib.add(Book("流畅的 Python", 780))
        print("书目:", lib.titles())
        print("总页数:", lib.total_pages())
        ```

        输出：

        ```text
        书目: ['代码大全', '流畅的 Python']
        总页数: 1694
        ```

        书馆“拥有”书（has-a），而不是“是一本”书（is-a）。改为组合后，`Library` 不会再暴露无意义的 `title` 和 `pages` 字段。

## 参考资料

- [Python 官方教程：Inheritance](https://docs.python.org/3/tutorial/classes.html#inheritance)
- [Python 内置函数：`super()`、`isinstance()`、`issubclass()`](https://docs.python.org/3/library/functions.html)
- [Python 标准库：`abc` — Abstract Base Classes](https://docs.python.org/3/library/abc.html)
- [Python 官方文档：The Python 2.3 Method Resolution Order (C3 线性化)](https://www.python.org/download/releases/2.3/mro/)
