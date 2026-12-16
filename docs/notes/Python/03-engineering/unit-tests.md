# 第一个单元测试

本文基于 Python 标准库 `unittest` 介绍单元测试的编写思路、边界用例设计、常用断言、资源准备与清理、命令行测试发现以及异步测试。标准库 `unittest` 无需安装第三方依赖，适合快速上手或无外部依赖的项目；团队需要更简洁的语法、Fixture 依赖注入和丰富插件时，可继续阅读 [pytest 与 Mock](07-pytest-and-mocking.md)。示例基于 Python 3.14（标准用法适用于 Python 3.12+）。

如果把“满额免运费”的达标规则从 `>=` 误写成 `>`，订单金额为 105 元时结果仍正确，只有在恰好 100 元时才会出错。把这些容易遗漏的边界情况固化为自动化测试，后续改动规则或重构代码时，只需一条命令就能重新核验。

## 编写第一个测试并验证它会失败

在一个临时练习目录中新建 `test_shipping.py`，先将待测函数和测试类放在同一文件里便于直接运行：

```python
import unittest


def qualifies_for_free_shipping(amount: int, threshold: int = 100) -> bool:
    return amount >= threshold


class ShippingTests(unittest.TestCase):
    def test_below_threshold(self) -> None:
        self.assertFalse(qualifies_for_free_shipping(99))

    def test_exact_threshold(self) -> None:
        self.assertTrue(qualifies_for_free_shipping(100))

    def test_custom_threshold(self) -> None:
        self.assertTrue(qualifies_for_free_shipping(150, threshold=120))


if __name__ == "__main__":
    unittest.main()
```

基本约定：

- 测试类继承 `unittest.TestCase`；
- 每个以 `test_` 开头的方法代表一条独立测试；
- `assertTrue` / `assertFalse` 检查布尔结果；
- `if __name__ == "__main__": unittest.main()` 允许直接用 `python3 test_shipping.py` 运行，被其他模块导入时不会自动触发执行。

### 让测试失败一次

在文件所在目录执行：

```sh
python3 test_shipping.py -v
```

输出中应看到 3 个测试方法全部执行并返回 `OK`：

```text
test_below_threshold (__main__.ShippingTests.test_below_threshold) ... ok
test_custom_threshold (__main__.ShippingTests.test_custom_threshold) ... ok
test_exact_threshold (__main__.ShippingTests.test_exact_threshold) ... ok

----------------------------------------------------------------------
Ran 3 tests in 0.001s

OK
```

写完测试后，有意识地制造一次错误是验证测试有效性的好习惯：把函数中的 `>=` 临时改为 `>` 再运行，失败报告会精确指向 `test_exact_threshold`；改回 `>=` 后再次通过。如果故意改坏实现但测试依然全绿，往往意味着用例没有覆盖到该分支，或者测试根本没有被执行。

## 为什么全部通过的测试仍会漏错

把上面的函数实现临时改写成硬编码默认值的错误版本：

```python
def qualifies_for_free_shipping(amount: int, threshold: int = 100) -> bool:
    return amount >= 100  # 忽略了传入的 threshold 参数
```

重新运行前面的三个测试，结果依然全绿。原因在于：

- 前两个用例本来就使用默认值 `100`；
- 第三个用例传入 `amount=150, threshold=120`，按硬编码的 `100` 计算恰好也返回 `True`；
- 即使再补一条 `(120, 120)`，按 `>= 100` 计算依然是 `True`，照样抓不出这个缺陷。

要区分“真的使用了 `threshold`”与“碰巧硬编码了 `100`”，必须挑选让两种实现给出**相反结果**的输入组合：

| 订单金额 | 免邮门槛 | 正确结果 | 硬编码 `>= 100` 的结果 |
| ---: | ---: | --- | --- |
| 99 | 100 | `False` | `False` |
| 100 | 100 | `True` | `True` |
| 150 | 120 | `True` | `True` |
| 110 | 120 | `False` | `True`（可区分） |
| 80 | 60 | `True` | `False`（可区分） |

### 使用 `subTest` 批量验证参数组

在 `ShippingTests` 中增加一个方法，用 `self.subTest` 包裹每一组参数：

```python
class ShippingTests(unittest.TestCase):
    def test_respects_custom_threshold(self) -> None:
        cases = [
            (110, 120, False),
            (120, 120, True),
            (80, 60, True),
            (59, 60, False),
        ]
        for amount, threshold, expected in cases:
            with self.subTest(amount=amount, threshold=threshold):
                self.assertEqual(
                    qualifies_for_free_shipping(amount, threshold=threshold),
                    expected,
                )
```

不用普通 `for` 循环直接写断言的原因有两点：

1. 普通循环在第一组失败时就会中止，无法一次看到其余参数组的结果；
2. `subTest` 会在失败报告中自动附带当前参数上下文（例如 `(amount=110, threshold=120)`），并且继续执行剩余参数组。

## 常用断言与异常、告警检查

优先使用语义更具体的断言方法，而不要把所有判断都写成 `assertTrue(a == b)`。专用断言在失败时会输出左右两边的具体差异，能省去反复打日志排查的时间。

| 断言方法 | 检查内容 | 典型用途 |
| :--- | :--- | :--- |
| `assertEqual(a, b)` / `assertNotEqual(a, b)` | 值相等（`==` / `!=`） | 数值、字符串、列表、字典等常规返回值校验 |
| `assertTrue(x)` / `assertFalse(x)` | 真值判断（`bool(x)`） | 明确返回布尔值的谓词函数 |
| `assertIs(a, b)` / `assertIsNone(x)` | 身份判断（`is` / `is None`） | 单例对象或可选返回值 `None` 校验 |
| `assertIn(item, container)` | 成员包含（`in`） | 校验子串、字典键、集合元素 |
| `assertAlmostEqual(a, b, places=7)` | 浮点近似相等（默认小数点后 7 位） | 浮点运算结果校验，避免 `0.1 + 0.2 != 0.3` 误报 |
| `assertCountEqual(a, b)` | 元素及出现次数相同，忽略顺序 | 校验无序集合或打乱顺序的列表结果 |
| `assertRaises(Exc)` / `assertRaisesRegex(Exc, pat)` | 调用抛出预期异常并匹配消息正则 | 验证非法输入与失败路径 |
| `assertWarns(Warn)` / `assertWarnsRegex(Warn, pat)` | 调用发出预期告警 | 验证 `DeprecationWarning` 等废弃提示 |
| `assertLogs(logger, level)` | 捕获标准库 `logging` 输出 | 验证关键业务日志是否按级别记录 |

检查异常时有两条实用约定：

1. 优先用 `assertRaisesRegex` 校验异常消息关键字（或通过 `cm.exception` 检查自定义异常属性），避免代码因其他意外原因抛出同类异常而误判通过；
2. `with self.assertRaises...:` 语句块内只放真正应当抛异常的那一行调用，把数据准备工作放在 `with` 块之外。

```python
import logging
import unittest
import warnings


def calc_discount_rate(amount: int, coupon: str | None = None) -> float:
    if amount < 0:
        raise ValueError(f"金额不能为负数: {amount}")
    if coupon == "OLD10":
        warnings.warn("OLD10 优惠码将在下个版本下线", DeprecationWarning, stacklevel=2)
        return 0.1
    if coupon == "VIP20":
        logging.getLogger("pricing").info("apply VIP20 for amount=%d", amount)
        return 0.2
    return 0.0


class DiscountTests(unittest.TestCase):
    def test_negative_amount_raises(self) -> None:
        with self.assertRaisesRegex(ValueError, r"不能为负数.*-50"):
            calc_discount_rate(-50)

    def test_float_sum_with_tolerance(self) -> None:
        total = 0.1 + 0.2
        self.assertAlmostEqual(total, 0.3, places=9)

    def test_deprecated_coupon_warns(self) -> None:
        with self.assertWarnsRegex(DeprecationWarning, r"下个版本下线"):
            rate = calc_discount_rate(200, coupon="OLD10")
        self.assertEqual(rate, 0.1)

    def test_vip_coupon_logs_info(self) -> None:
        with self.assertLogs("pricing", level="INFO") as captured:
            rate = calc_discount_rate(500, coupon="VIP20")
        self.assertEqual(rate, 0.2)
        self.assertTrue(any("VIP20" in msg for msg in captured.output))
```

## 测试准备与清理生命周期

`unittest` 会为每一个 `test_` 方法创建一份独立的 `TestCase` 实例，按固定顺序执行准备（Setup）和清理（Teardown）钩子：

| 钩子方法 | 作用范围 | 说明 |
| :--- | :--- | :--- |
| `setUp(self)` / `tearDown(self)` | 每条测试方法前后 | 最常用；确保每条测试都从干净状态开始 |
| `self.addCleanup(func, *args, **kwargs)` | 每条测试方法结束后 | 按后进先出（LIFO）执行；即使 `setUp` 中途抛异常，已注册的清理回调也会执行 |
| `setUpClass(cls)` / `tearDownClass(cls)` | 整个测试类前后（需 `@classmethod`） | 复用较昂贵的只读资源；切勿让单条测试原地修改共享状态 |
| `setUpModule()` / `tearDownModule()` | 整个测试模块前后 | 模块级环境准备与回收 |

一个常见陷阱是：`setUp` 中如果先后申请了资源 A 和资源 B，而申请 B 时抛出异常，`tearDown` 不会被调用，从而导致资源 A 泄漏。改用 `self.addCleanup`（配合 `enterContext`，Python 3.11+ 新增）可以在进入上下文管理器后自动登记退出回调，既简洁又不会漏清理：

```python
import tempfile
import unittest
from pathlib import Path


def save_note(directory: Path, name: str, content: str) -> Path:
    target = directory / name
    target.write_text(content, encoding="utf-8")
    return target


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        # Python 3.11+ 提供 enterContext，测试结束时自动退出上下文并删除临时目录
        tmp_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.work_dir = Path(tmp_dir)

    def test_save_note_creates_utf8_file(self) -> None:
        path = save_note(self.work_dir, "memo.txt", "第一行\n")
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_text(encoding="utf-8"), "第一行\n")
```

## 跳过测试与预期失败

针对平台差异、Python 版本要求或尚未修复的已知缺陷，`unittest` 提供了标准装饰器，避免把跳过逻辑写散在 `if` 分支里或直接注释掉测试代码：

```python
import sys
import unittest


class PlatformTests(unittest.TestCase):
    @unittest.skip("等待上游接口 v2 上线后启用")
    def test_pending_feature(self) -> None:
        pass

    @unittest.skipIf(sys.platform == "win32", "POSIX 权限位测试不适用于 Windows")
    def test_posix_only_behavior(self) -> None:
        self.assertNotEqual(sys.platform, "win32")

    @unittest.skipUnless(sys.version_info >= (3, 12), "需要 Python 3.12+")
    def test_modern_syntax(self) -> None:
        self.assertGreaterEqual(sys.version_info[:2], (3, 12))

    @unittest.expectedFailure
    def test_known_bug_repro(self) -> None:
        # 仍会真实执行；若未来缺陷被修复导致通过，报告会标记为 unexpected success
        self.assertEqual(1 + 1, 3)
```

## 分离被测代码与命令行测试发现

练习完单个文件后，应立即把实现和测试分开。例如在同一目录新建 `pricing.py` 存放业务函数，测试文件 `test_pricing.py` 只保留 `from pricing import qualifies_for_free_shipping` 与测试类。规模再大时，建议按 `src/` 与 `tests/` 分目录维护（详见 [项目结构与运行入口](01-project-layout-and-entrypoints.md)）。

### 常用 `unittest` 命令行选项

```sh
# 自动发现当前目录下所有 test*.py 并打印详细结果
python3 -m unittest discover -v

# 指定测试目录（-s）、文件名匹配模式（-p）和项目顶层目录（-t）
python3 -m unittest discover -s tests -p "test_*.py" -t . -v

# 按名称子串过滤要运行的测试（-k），遇到第一个失败立即停止（-f）
python3 -m unittest discover -s tests -k "threshold" -f -v

# 失败时在堆栈中打印局部变量，便于快速定位
python3 -m unittest discover -s tests --locals

# 定点运行单个模块、测试类或单个方法
python3 -m unittest -v test_pricing.ShippingTests.test_exact_threshold
```

### 排查 `Ran 0 tests` 却显示 `OK`

`unittest` 找不到任何测试用例时，在旧习惯里容易只扫一眼末尾的 `OK` 就误以为全部通过。实际上 Python 3.12+ 中 `unittest discover` 在发现 0 个测试时会返回退出码 `5`（仍会在摘要打印 `Ran 0 tests`），而在明确指定模块但模块内无合法测试方法时也容易出现 0 条执行的情况。遇到 `Ran 0 tests` 按以下顺序排查：

1. **检查当前工作目录与 `-s` / `-t` 参数**：确认命令是在项目根目录运行，或通过 `-s tests` 显式指向测试目录；
2. **检查文件名模式**：默认只匹配 `test*.py`，例如 `shipping_test.py` 不会被默认规则收集（除非传 `-p "*_test.py"`）；
3. **检查包结构**：在嵌套子目录中发现测试时，若目录缺少 `__init__.py`（非普通包），需确认顶层目录设置正确且模块可被正常导入；
4. **检查类与方法签名**：测试类必须继承 `unittest.TestCase`，测试方法名必须以 `test` 开头；
5. **定点执行确认**：直接运行 `python3 -m unittest -v 模块名.类名.方法名`，确认目标测试能被加载并真正执行。

## 异步测试与进阶工具衔接

如果项目包含 `async def` 协程且暂时不打算引入第三方测试插件，可以直接使用标准库自带的 `unittest.IsolatedAsyncioTestCase`。它会为每条 `async def test_*` 自动创建并关闭独立的事件循环，并支持 `asyncSetUp` 与 `asyncTearDown`：

```python
import asyncio
import unittest


async def fetch_quota(user_id: int) -> int:
    await asyncio.sleep(0)
    return 100 if user_id > 0 else 0


class AsyncQuotaTests(unittest.IsolatedAsyncioTestCase):
    async def test_positive_user_gets_default_quota(self) -> None:
        quota = await fetch_quota(42)
        self.assertEqual(quota, 100)

    async def test_invalid_user_gets_zero(self) -> None:
        quota = await fetch_quota(0)
        self.assertEqual(quota, 0)
```

当测试规模扩大，需要更简洁的原生 `assert` 差异报告、跨文件复用 Fixture、多维参数化或 Mock 隔离时，建议平滑切换到 [pytest 与 Mock](07-pytest-and-mocking.md)——`pytest` 原生兼容已有的 `unittest.TestCase` 测试类，无需一次性重写历史测试。关于单元测试、集成测试的边界划分与覆盖率度量，另见 [测试设计与覆盖率](08-test-design-and-coverage.md)。

## 习题

??? question "习题 1：识别“全绿测试”漏掉的边界缺陷并用 `subTest` 补齐"

    下面有一个按区间计算运费的函数，其中包含一处逻辑错误。先找出错误，再编写一个 `unittest.TestCase` 子类，用 `subTest` 覆盖所有关键边界值（含负金额异常校验）。

    ```python
    def shipping_fee(weight_kg: float) -> int:
        if weight_kg <= 0:
            raise ValueError("重量必须大于 0")
        if weight_kg < 1.0:
            return 10
        if weight_kg < 5.0:
            return 20
        return 35
    ```

    假设业务规则为：不超过 `1.0 kg`（含 `1.0`）收 10 元；超过 `1.0 kg` 且不超过 `5.0 kg`（含 `5.0`）收 20 元；超过 `5.0 kg` 收 35 元。

    ??? note "参考解答"

        原实现把边界写成 `< 1.0` 和 `< 5.0`，导致恰好 `1.0 kg` 错收 20 元、恰好 `5.0 kg` 错收 35 元；应改为 `<= 1.0` 和 `<= 5.0`。

        ```python
        import unittest


        def shipping_fee(weight_kg: float) -> int:
            if weight_kg <= 0:
                raise ValueError("重量必须大于 0")
            if weight_kg <= 1.0:
                return 10
            if weight_kg <= 5.0:
                return 20
            return 35


        class ShippingFeeTests(unittest.TestCase):
            def test_tier_boundaries(self) -> None:
                cases = [
                    (0.5, 10),
                    (1.0, 10),
                    (1.01, 20),
                    (5.0, 20),
                    (5.01, 35),
                ]
                for weight, expected in cases:
                    with self.subTest(weight=weight):
                        self.assertEqual(shipping_fee(weight), expected)

            def test_non_positive_weight_raises(self) -> None:
                for bad_weight in (0, -0.5):
                    with self.subTest(weight=bad_weight):
                        with self.assertRaisesRegex(ValueError, "必须大于 0"):
                            shipping_fee(bad_weight)


        suite = unittest.defaultTestLoader.loadTestsFromTestCase(ShippingFeeTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        print("passed:", result.wasSuccessful(), "total:", result.testsRun)
        ```

??? question "习题 2：用 `enterContext` 编写隔离文件读写测试"

    编写函数 `append_line(path: Path, line: str) -> list[str]`：向文件末尾追加一行（自动补 `\n`）并返回当前文件的全部行（不含换行符）。再编写 `unittest.TestCase`，在 `setUp` 中使用 `self.enterContext(tempfile.TemporaryDirectory())` 创建临时目录，验证首次写入、多次追加和两条测试方法之间互不污染。

    ??? note "参考解答"

        每条测试方法都会重新执行 `setUp` 创建独立临时目录，测试结束时自动销毁，即使某条测试失败也不会残留临时文件。

        ```python
        import tempfile
        import unittest
        from pathlib import Path


        def append_line(path: Path, line: str) -> list[str]:
            with path.open("a", encoding="utf-8") as f:
                f.write(f"{line}\n")
            return path.read_text(encoding="utf-8").splitlines()


        class AppendLineTests(unittest.TestCase):
            def setUp(self) -> None:
                self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.log_file = self.tmp / "events.log"

            def test_append_multiple_lines(self) -> None:
                self.assertEqual(append_line(self.log_file, "first"), ["first"])
                self.assertEqual(append_line(self.log_file, "second"), ["first", "second"])

            def test_starts_with_clean_directory(self) -> None:
                self.assertFalse(self.log_file.exists())
                self.assertEqual(append_line(self.log_file, "only"), ["only"])


        suite = unittest.defaultTestLoader.loadTestsFromTestCase(AppendLineTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        print("passed:", result.wasSuccessful(), "total:", result.testsRun)
        ```

??? question "习题 3：排查 `Ran 0 tests` 问题"

    同事新建了一个文件 `tests/billing_tests.py`，在里面写了一个 `class BillingTests:`（未继承 `unittest.TestCase`）并定义了 `def check_invoice(self): ...`。在项目根目录执行 `python3 -m unittest discover -s tests -v` 后显示 `Ran 0 tests`。指出所有导致该测试无法被发现的原因，并给出修正后的命名与命令。

    ??? note "参考解答"

        共有三处不符合默认发现规则：

        1. **文件名不匹配**：默认 `-p "test*.py"` 要求文件以 `test` 开头，`billing_tests.py` 应重命名为 `test_billing.py`（或显式传入 `-p "*_tests.py"`）；
        2. **测试类未继承基类**：`BillingTests` 必须继承 `unittest.TestCase`；
        3. **测试方法前缀错误**：`check_invoice` 必须以 `test` 开头，例如改为 `test_invoice`。

        修正后可使用以下两条命令核验收集与执行结果：

        ```sh
        python3 -m unittest discover -s tests -v
        python3 -m unittest -v tests.test_billing.BillingTests.test_invoice
        ```

## 参考资料

- [Python 官方文档 — `unittest` 单元测试框架](https://docs.python.org/3/library/unittest.html)
- [Python 官方文档 — `unittest` 命令行接口与测试发现](https://docs.python.org/3/library/unittest.html#command-line-interface)
- [Python 官方文档 — `unittest.IsolatedAsyncioTestCase`](https://docs.python.org/3/library/unittest.html#unittest.IsolatedAsyncioTestCase)
- [Python 官方文档 — `tempfile` 临时文件与目录](https://docs.python.org/3/library/tempfile.html)
