# 异常体系与资源管理

读文件读到一半，程序抛出了 `IOException`。接着关闭文件又抛了一次异常。日志里先看到的是哪一个？

把关闭操作直接写在 `finally` 里，后一个异常可能盖住读文件时的错误。把资源放进 `try (...)`，读文件的异常会保留下来，关闭时的异常可以从 `getSuppressed()` 取到。

## `Throwable` 层次结构与异常分类

报错时先看异常类型。比如读文件可能遇到 `IOException`，编译器要求调用方捕获它，或者在方法上声明 `throws`。传了错误的数组下标会遇到 `ArrayIndexOutOfBoundsException`，编译时却没有这项要求。两者都能沿继承关系找到 `Throwable`。

```mermaid
flowchart TD
    T["java.lang.Throwable"]
    E["Error (非受检)"]
    X["Exception"]
    RE["RuntimeException (非受检)"]
    CE["受检异常 (Checked Exception)"]
    E1["OutOfMemoryError / StackOverflowError"]
    E2["AssertionError / NoClassDefFoundError"]
    R1["NullPointerException / IllegalArgumentException"]
    R2["IllegalStateException / IndexOutOfBoundsException"]
    C1["IOException / SQLException"]
    C2["InterruptedException / ParseException"]

    T -->|"JVM 严重故障"| E
    T -->|"程序可处理异常"| X
    E -->|"内存与栈溢出"| E1
    E -->|"断言与类加载失败"| E2
    X -->|"编程与契约错误"| RE
    X -->|"外部环境可恢复错误"| CE
    RE -->|"常见子类"| R1
    RE -->|"常见子类"| R2
    CE -->|"常见子类"| C1
    CE -->|"常见子类"| C2
```

### 三类异常对比

| 分类 | 继承路径 | 编译器强制要求 | 典型成因 | 调用方应对策略 |
| :--- | :--- | :--- | :--- | :--- |
| `Error` | `Throwable -> Error` | 非受检（不强制捕获或声明） | 堆内存耗尽、栈溢出、类定义缺失、断言失败 | 通常不可恢复，除顶层监控与释放关键外部锁外不应吞掉 |
| 受检异常（Checked） | `Exception`（不含 `RuntimeException`） | 必须 `try-catch` 处理或在方法签名 `throws` 声明 | 文件缺失、网络超时、SQL 约束冲突、线程中断 | 调用方可明确预期并采取重试、降级或向用户提示 |
| 非受检异常（Unchecked） | `Exception -> RuntimeException` | 不强制 `catch` 或 `throws` | 空指针、非法入参、越界访问、状态机非法流转 | 通过前置校验与修复代码消除，在系统边界统一兜底 |

### Checked 与 Unchecked 的工程设计取舍

受检异常的设计初衷是通过类型系统强制调用方正视外部环境失败，避免忽略错误码。但在大规模分层系统中，过度使用受检异常也带来明显成本。

- **抽象泄漏**：底层若把 `SQLException` 或 `IOException` 一路 `throws` 向上透传，上层接口签名会绑定具体的存储或传输实现，且在 `Stream`、Lambda（标准函数式接口 `Function`、`Consumer` 均不声明受检异常）中无法直接调用；
- **被迫吞异常**：当调用方根本无力恢复某个受检异常时，容易写出空的 `catch` 块或仅打印堆栈后继续执行，反而掩盖故障。

调用方能调整参数、换一个文件或改走其他路径时，受检异常可以提醒它处理失败。遇到传参违反约定的情况，则常用 `IllegalArgumentException`。封装底层错误时保留原始异常，排查时才能看见失败位置。

## 异常捕获、控制流与 `finally` 语义

### 多 `catch`、Multi-catch 与底层异常表

捕获多种异常时遵循两条编译期规则。

1. **子类在前、父类在后**：多个 `catch` 块按源码顺序自上而下匹配，如果父类异常写在子类前面，子类分支将不可达并直接编译报错。
2. **Multi-catch 语法（JDK 7+）**：对处理逻辑完全相同的多种无关异常，可合并写作 `catch (IOException | SQLException e)`。联合列表中的异常类型之间不能存在父子继承关系，且异常变量 `e` 隐式为 `final`，不允许在 `catch` 块中对其重新赋值。

在字节码层面，JVM 并不在每条正常指令后插入条件跳转，而是在方法的 `Code` 属性中维护一张**异常表（Exception Table）**，每条表项记录监控区间 `[start_pc, end_pc)`、跳转目标 `handler_pc` 以及匹配的 `catch_type`。当代码正常执行无异常抛出时，异常处理几乎不产生运行期开销。一旦执行 `athrow` 抛出异常，JVM 不仅需要沿调用栈回溯查找匹配的表项，还要在构造 `Throwable` 时调用本地方法 `fillInStackTrace()` 抓取完整调用栈帧——这才是异常的真正性能成本。因此，**不要用抛出异常来替代正常的 `if` 分支控制流**。

### `finally` 执行规则与返回值陷阱

无论 `try` / `catch` 块是正常执行完毕、遇到 `return` 语句，还是抛出了未捕获异常，`finally` 块都会在控制权离开当前方法之前执行（仅当 JVM 进程终止如 `System.exit(0)`、宿主机断电或线程在 `finally` 之前死循环时才不会运行）。

当 `try` 或 `catch` 中存在 `return expr` 时，字节码执行遵循**返回值临时槽位规则**。

1. 先求值 `expr`，并将结果拷贝到当前栈帧局部变量表的一个隐藏临时槽位；
2. 执行 `finally` 块中的全部代码；
3. 将临时槽位中保存的值返回给调用方。

这一机制导致四种截然不同的运行结果：在 `finally` 中修改基本类型局部变量不会改变已暂存的返回值。但如果返回的是可变对象引用，在 `finally` 中修改堆内对象状态则对调用方可见。更危险的是，如果在 `finally` 中再写一条 `return` 或 `throw`，它会直接覆盖 `try` / `catch` 的返回值，甚至**静默吞掉 `try` 中抛出的异常**。

```java title="FinallyReturnDemo.java"
public class FinallyReturnDemo {
    static int modifyPrimitiveInFinally() {
        int x = 1;
        try {
            return x; // 返回值 1 先暂存到局部临时槽位
        } finally {
            x = 99;   // 修改原局部变量，不影响已暂存的返回值
        }
    }

    static StringBuilder modifyMutableInFinally() {
        StringBuilder sb = new StringBuilder("try");
        try {
            return sb; // 暂存的是引用地址
        } finally {
            sb.append("+finally"); // 修改同一堆对象的内容，调用方可见
        }
    }

    @SuppressWarnings("finally")
    static int overrideReturnInFinally() {
        try {
            return 1;
        } finally {
            return 2; // 反例：覆盖 try 的返回值
        }
    }

    @SuppressWarnings("finally")
    static String swallowExceptionInFinally() {
        try {
            throw new IllegalStateException("disk full");
        } finally {
            return "swallowed"; // 反例：静默吞掉 try 中抛出的异常
        }
    }

    public static void main(String[] args) {
        System.out.println("primitive : " + modifyPrimitiveInFinally());
        System.out.println("mutable   : " + modifyMutableInFinally());
        System.out.println("override  : " + overrideReturnInFinally());
        System.out.println("swallow   : " + swallowExceptionInFinally());
    }
}
```

**输出**

```text
primitive : 1
mutable   : try+finally
override  : 2
swallow   : swallowed
```

把上例的 `return` 从 `finally` 中移出来，原来的返回值或异常就能正常传给调用方。`finally` 里只留下清理动作。

## `try-with-resources` 与抑制异常（Suppressed Exceptions）

在 JDK 7 之前，使用 `try-finally` 手动关闭文件流或数据库连接存在两个缺陷：管理多个资源时嵌套判断冗长，且一旦 `try` 主体抛出主异常 `E1`、`finally` 中调用 `close()` 又抛出异常 `E2`，`E2` 会直接覆盖 `E1`，导致排查故障时丢失真正的根因异常。

### `AutoCloseable` 与 `Closeable`

`try-with-resources` 要求声明在 `try (...)` 头部的资源实现 `java.lang.AutoCloseable` 接口。

| 接口 | 引入版本 | `close()` 签名 | 幂等性约定 |
| :--- | :--- | :--- | :--- |
| `java.lang.AutoCloseable` | JDK 7 | `void close() throws Exception` | 建议实现为幂等，但规范不强制 |
| `java.io.Closeable` | JDK 5（JDK 7 改为继承 `AutoCloseable`） | `void close() throws IOException` | 规范明确要求多次调用 `close()` 必须幂等无副作用 |

### 逆序关闭、JDK 9 简化语法与抑制异常

资源按声明顺序打开，退出 `try` 时反过来关闭。可以从三个地方看出这种写法如何处理异常。

1. **按声明逆序关闭（LIFO）**：若头部依次声明 `r1`、`r2`，离开 `try` 块前会先调用 `r2.close()`，再调用 `r1.close()`，确保依赖底层流的包装流（如 `BufferedWriter` 包装 `FileWriter`）先刷盘再关闭底层句柄；
2. **JDK 9 `effectively final` 变量直接复用**：如果资源已在 `try` 之前由外部创建且变量为 `final` 或 `effectively final`，JDK 9+ 允许直接写 `try (r1; Resource r2 = ...)`，不必再声明冗余临时变量；
3. **抑制异常保留根因**：如果 `try` 主体抛出异常 `E1`，随后自动关闭资源时 `close()` 又抛出异常 `E2`，编译器生成的字节码不会用 `E2` 顶掉 `E1`，而是调用 `E1.addSuppressed(E2)` 将 `E2` 挂载到 `E1` 上，最终抛出的仍是主异常 `E1`。调用方可通过 `e.getSuppressed()` 获取全部关闭期异常，`printStackTrace()` 也会以 `Suppressed:` 缩进段落完整打印。

```java title="TryWithResourcesDemo.java"
public class TryWithResourcesDemo {
    static class ManagedResource implements AutoCloseable {
        private final String name;
        private final boolean failOnClose;

        ManagedResource(String name, boolean failOnClose) {
            this.name = name;
            this.failOnClose = failOnClose;
            System.out.println("open  " + name);
        }

        void work(boolean failOnWork) {
            System.out.println("work  " + name);
            if (failOnWork) {
                throw new IllegalStateException("work failed on " + name);
            }
        }

        @Override
        public void close() {
            System.out.println("close " + name);
            if (failOnClose) {
                throw new RuntimeException("close failed on " + name);
            }
        }
    }

    public static void main(String[] args) {
        System.out.println("-- LIFO close & JDK 9 effectively final --");
        ManagedResource r1 = new ManagedResource("R1", false);
        try (r1; ManagedResource r2 = new ManagedResource("R2", false)) {
            r1.work(false);
            r2.work(false);
        }

        System.out.println("-- Suppressed exception --");
        try (ManagedResource r3 = new ManagedResource("R3", true)) {
            r3.work(true);
        } catch (Exception e) {
            System.out.println("primary    : " + e.getMessage());
            for (Throwable s : e.getSuppressed()) {
                System.out.println("suppressed : " + s.getMessage());
            }
        }
    }
}
```

**输出**

```text
-- LIFO close & JDK 9 effectively final --
open  R1
open  R2
work  R1
work  R2
close R2
close R1
-- Suppressed exception --
open  R3
work  R3
close R3
primary    : work failed on R3
suppressed : close failed on R3
```

## 异常链、自定义异常与友好 `NullPointerException`

### 异常链与自定义异常设计

当低层技术异常（如 `IOException`、`SQLException`）需要转换为高层业务或领域异常时，必须通过构造器把原始异常作为 `cause` 传入 `super(message, cause)`，建立完整的异常链（Exception Chaining），避免丢失原始失败原因与堆栈现场。

设计自定义异常类的实用准则。

- 优先复写 JDK 标准语义异常（`IllegalArgumentException`、`IllegalStateException`、`UnsupportedOperationException`、`NoSuchElementException`），仅当调用方需要按类型区分处理或携带结构化上下文（如 `errorCode`、`orderId`）时再定义自定义异常；
- 为自定义异常提供标准构造器重载，至少包含 `(String message)` 与 `(String message, Throwable cause)`；
- 遵守**日志与抛出二选一**原则：在中间层捕获异常后，要么记录日志并就地恢复，要么包装后重新抛出交给上层统一记录，避免每一层既打日志又重抛导致一次故障生成多份重复告警。

### JDK 14+ 友好 `NullPointerException`（JEP 358）

在早期 JDK 中，面对 `order.customer().email().length()` 这类链式调用抛出的 `NullPointerException`，日志里只有行号而没有空引用名称，排查十分耗时。

自 JDK 14 通过 JEP 358 引入、JDK 15 起默认开启（JDK 21 默认生效，对应参数 `-XX:+ShowCodeDetailsInExceptionMessages`），JVM 会在抛出由指令直接触发的 `NullPointerException` 时反推字节码，精确指出究竟是哪个表达式或方法返回值为 `null`。

```java title="ExceptionChainDemo.java"
import java.io.IOException;

public class ExceptionChainDemo {
    static class OrderProcessingException extends RuntimeException {
        private final String errorCode;
        private final String orderId;

        OrderProcessingException(String errorCode, String orderId, String message, Throwable cause) {
            super(message, cause);
            this.errorCode = errorCode;
            this.orderId = orderId;
        }

        public String errorCode() { return errorCode; }
        public String orderId() { return orderId; }
    }

    record Customer(String name, String email) {}
    record Order(String id, Customer customer) {}

    static void syncOrder(String orderId) {
        try {
            throw new IOException("connection reset by peer");
        } catch (IOException e) {
            // 跨层转换异常时保留原始根因 e，维持完整异常链
            throw new OrderProcessingException(
                "ERR_SYNC_IO", orderId, "Failed to sync order " + orderId, e);
        }
    }

    public static void main(String[] args) {
        try {
            syncOrder("ORD-404");
        } catch (OrderProcessingException e) {
            System.out.println("code    : " + e.errorCode());
            System.out.println("orderId : " + e.orderId());
            System.out.println("message : " + e.getMessage());
            System.out.println("cause   : " + e.getCause());
        }

        // JDK 14+ Helpful NullPointerException (JEP 358)
        Order order = new Order("ORD-500", new Customer("Alice", null));
        try {
            int len = order.customer().email().length();
            System.out.println(len);
        } catch (NullPointerException npe) {
            System.out.println("helpful NPE: " + npe.getMessage());
        }
    }
}
```

**输出**

```text
code    : ERR_SYNC_IO
orderId : ORD-404
message : Failed to sync order ORD-404
cause   : java.io.IOException: connection reset by peer
helpful NPE: Cannot invoke "String.length()" because the return value of "ExceptionChainDemo$Customer.email()" is null
```

## `assert` 断言机制

Java 内置了语言级关键字 `assert`，提供两种语法形式。

- `assert condition;`
- `assert condition : detailExpression;`

当断言启用且 `condition` 为 `false` 时，JVM 构造并抛出 `java.lang.AssertionError`（继承自 `Error`，不应被常规业务 `catch` 捕获吞掉），并将 `detailExpression` 求值结果作为错误消息。

### JVM 开关与使用边界

JVM 在默认启动状态下**完全禁用断言**，此时 `assert` 条件和冒号后的详情表达式都**不会求值**，运行期开销极低。调试或测试阶段可通过命令行开关按全局、包或类粒度启用。

- `java -ea App`（等价 `-enableassertions`）：对所有非系统类开启断言；
- `java -da App`（等价 `-disableassertions`）：关闭断言；
- `java -ea:com.example... -da:com.example.FastPath App`：对指定包递归开启，同时排除特定热点类。

正因为断言随时可能处于关闭状态，使用 `assert` 必须守住两条边界。

1. **不用于公开方法的入参校验**：`public` 方法的前置参数检查属于接口契约，应始终使用 `Objects.requireNonNull` 或显式 `if (...) throw new IllegalArgumentException(...)`；`assert` 只适合校验 `private` 辅助方法的前置条件、循环/状态机内部不变量以及理论上不可达的分支。
2. **断言表达式不能带有业务副作用**：关闭断言时整个表达式会被跳过，若把 `list.remove(x)` 或状态变更写进 `assert`，程序在开启与关闭 `-ea` 下的行为就会完全不一致。

```java title="AssertionDemo.java"
import java.util.ArrayList;
import java.util.List;

public class AssertionDemo {
    private static long discounted(long cents, int ratePercent) {
        // 内部方法不变量检查：仅在开启 -ea 时求值
        assert cents >= 0 && ratePercent >= 0 && ratePercent <= 100
                : "invalid invariant: cents=" + cents + ", rate=" + ratePercent;
        return cents * (100 - ratePercent) / 100;
    }

    public static void main(String[] args) {
        List<String> queue = new ArrayList<>(List.of("temp", "keep"));
        // 反例：把带副作用的集合删除放进 assert，关闭断言时根本不会执行
        assert queue.remove("temp") : "temp item missing";
        System.out.println("queue after assert: " + queue);

        try {
            System.out.println("price: " + discounted(1000, 120));
        } catch (AssertionError err) {
            System.out.println("AssertionError: " + err.getMessage());
        }
    }
}
```

默认模式运行（`java AssertionDemo`，未开启断言）输出。

```text
queue after assert: [temp, keep]
price: -200
```

开启断言运行（`java -ea AssertionDemo`）输出。

```text
queue after assert: [keep]
AssertionError: invalid invariant: cents=1000, rate=120
```

## 注意事项

排查异常时顺着 `Caused by` 看调用失败的原因，再看 `Suppressed` 里有没有清理资源时的错误。两个位置保存的信息不同。

`assert` 默认关闭。文件路径是否为空、调用者有没有传入合法参数，这些检查应该在没有 `-ea` 的情况下也能执行。

## 习题

??? question "习题 1　`try-catch-finally` 控制流与返回值暂存分析"

    阅读下方代码，写出控制台的四行输出，并解释 `finally` 中 `result = 30` 为何没有改变最终返回值。

    ```java title="Ex1FinallyFlow.java"
    public class Ex1FinallyFlow {
        static int compute(boolean fail) {
            int result = 10;
            try {
                if (fail) {
                    throw new IllegalArgumentException("bad input");
                }
                return result;
            } catch (IllegalArgumentException e) {
                result = 20;
                return result;
            } finally {
                result = 30;
                System.out.println("finally sees result=" + result);
            }
        }

        public static void main(String[] args) {
            System.out.println("ok   -> " + compute(false));
            System.out.println("fail -> " + compute(true));
        }
    }
    ```

    ??? note "参考解答"

        **输出**

        ```text
        finally sees result=30
        ok   -> 10
        finally sees result=30
        fail -> 20
        ```

        执行过程。

        1. `compute(false)` 在 `try` 中执行 `return result` 时，JVM 先把 `10` 复制到隐藏的返回值临时槽位，再进入 `finally` 把局部变量 `result` 改为 `30` 并打印，随后返回临时槽位中的 `10`；
        2. `compute(true)` 在 `try` 中抛出 `IllegalArgumentException` 并进入 `catch`，将 `result` 设为 `20` 后执行 `return result`，JVM 先暂存 `20`，再执行 `finally` 打印 `30`，最终返回 `20`。

??? question "习题 2　`try-with-resources` 部分资源初始化失败时的关闭与抑制异常"

    下方代码在 `try (...)` 中声明了 `r1` 和 `r2`，其中 `r1` 成功创建但在 `close()` 时抛异常，`r2` 在构造器中直接抛异常。请预测完整输出并说明 `r1` 是否会被关闭、哪一个异常是主异常。

    ```java title="Ex2ResourceOrder.java"
    public class Ex2ResourceOrder {
        static class Res implements AutoCloseable {
            private final String id;
            private final boolean failOnClose;

            Res(String id, boolean failOnOpen, boolean failOnClose) {
                this.id = id;
                this.failOnClose = failOnClose;
                System.out.println("init  " + id);
                if (failOnOpen) {
                    throw new IllegalStateException("open failed: " + id);
                }
            }

            @Override
            public void close() {
                System.out.println("close " + id);
                if (failOnClose) {
                    throw new RuntimeException("close failed: " + id);
                }
            }
        }

        public static void main(String[] args) {
            try (Res r1 = new Res("R1", false, true);
                 Res r2 = new Res("R2", true, false)) {
                System.out.println("body");
            } catch (Exception e) {
                System.out.println("caught     : " + e.getMessage());
                for (Throwable s : e.getSuppressed()) {
                    System.out.println("suppressed : " + s.getMessage());
                }
            }
        }
    }
    ```

    ??? note "参考解答"

        **输出**

        ```text
        init  R1
        init  R2
        close R1
        caught     : open failed: R2
        suppressed : close failed: R1
        ```

        关键机制。

        1. `r1` 已成功构造，随后构造 `r2` 抛出 `IllegalStateException("open failed: R2")`，因此 `try` 主体不会执行，未构造成功的 `r2` 也不会调用 `close()`；
        2. 编译器生成的 `try-with-resources` 逻辑确保**所有已经成功初始化的资源都会按逆序关闭**，所以 `r1.close()` 依然被调用；
        3. `r1.close()` 抛出的 `RuntimeException("close failed: R1")` 不会覆盖 `r2` 构造期的根因异常，而是通过 `addSuppressed` 挂载到主异常上，最终在 `catch` 块中同时保留两条异常信息。

??? question "习题 3　结合 `try-with-resources` 与异常链实现带行号定位的数据解析"

    编写一个金额列表解析方法 `List<Integer> parseAmounts(String csv)`。

    1. 自定义非受检异常 `DataImportException`，携带 `lineNumber`、`rawLine`、描述消息和原始 `cause`；
    2. 使用 `try-with-resources` 包装 `BufferedReader` 与 `StringReader` 按行读取文本并解析整数；
    3. 当某行解析失败触发 `NumberFormatException` 时，转换为 `DataImportException` 并保留原始 `cause` 与当前行号（从 1 开始）。捕获 `IOException` 时同样转换保留根因；
    4. 用 `"100\n250\nnot-a-number\n400"` 验证捕获结果与 `getCause()` 输出。

    ??? note "参考解答"

        ```java title="Ex3ImportChain.java"
        import java.io.BufferedReader;
        import java.io.IOException;
        import java.io.StringReader;
        import java.util.ArrayList;
        import java.util.List;

        public class Ex3ImportChain {
            static class DataImportException extends RuntimeException {
                private final int lineNumber;
                private final String rawLine;

                DataImportException(int lineNumber, String rawLine, String message, Throwable cause) {
                    super(message, cause);
                    this.lineNumber = lineNumber;
                    this.rawLine = rawLine;
                }

                public int lineNumber() { return lineNumber; }
                public String rawLine() { return rawLine; }
            }

            static List<Integer> parseAmounts(String csv) {
                List<Integer> amounts = new ArrayList<>();
                try (BufferedReader reader = new BufferedReader(new StringReader(csv))) {
                    String line;
                    int lineNo = 0;
                    while ((line = reader.readLine()) != null) {
                        lineNo++;
                        try {
                            amounts.add(Integer.parseInt(line.trim()));
                        } catch (NumberFormatException e) {
                            throw new DataImportException(
                                lineNo, line, "Invalid integer at line " + lineNo, e);
                        }
                    }
                } catch (IOException e) {
                    throw new DataImportException(0, "", "I/O error while reading input", e);
                }
                return amounts;
            }

            public static void main(String[] args) {
                String sample = "100\n250\nnot-a-number\n400";
                try {
                    System.out.println(parseAmounts(sample));
                } catch (DataImportException e) {
                    System.out.println("error  : " + e.getMessage());
                    System.out.println("line   : " + e.lineNumber() + " -> '" + e.rawLine() + "'");
                    System.out.println("cause  : " + e.getCause());
                }
            }
        }
        ```

        **输出**

        ```text
        error  : Invalid integer at line 3
        line   : 3 -> 'not-a-number'
        cause  : java.lang.NumberFormatException: For input string: "not-a-number"
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — Chapter 11: Exceptions](https://docs.oracle.com/javase/specs/jls/se21/html/jls-11.html)
- [The Java Language Specification, Java SE 21 Edition — Chapter 14: Blocks, Statements, and Patterns (`assert` 与 `try-with-resources`)](https://docs.oracle.com/javase/specs/jls/se21/html/jls-14.html)
- [OpenJDK JEP 358: Helpful NullPointerExceptions](https://openjdk.org/jeps/358)
- [Java SE 21 API — `java.lang.Throwable`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Throwable.html)
- [Java SE 21 API — `java.lang.AutoCloseable`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/AutoCloseable.html)
