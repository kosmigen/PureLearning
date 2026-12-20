# 异常体系与资源管理

本文从 JVM 异常表与控制流机制出发，讨论 `Throwable` 分类与受检/非受检取舍、`finally` 返回值暂存、`try-with-resources` 编译期展开与抑制异常、异常链与友好 `NullPointerException`，以及 `assert` 断言的使用边界。全文示例以 JDK 21 LTS 运行验证，其中 `try-with-resources` 变量复用需 Java 9+，详细空指针诊断需 Java 14+。

## `Throwable` 层次结构与异常分类

Java 中所有能被 `throw` 抛出、被 `catch` 捕获的对象都继承自 `java.lang.Throwable`。其下分为 `Error` 与 `Exception` 两大分支，而 `Exception` 内部又通过 `RuntimeException` 划分出非受检异常与受检异常：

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
| `Error` | `Throwable -> Error` | 非受检（不强制捕获或声明） | 堆内存耗尽、栈溢出、类定义缺失、断言失败 | 通常不可恢复，除顶层监控或释放关键外部锁外不应吞掉 |
| 受检异常（Checked） | `Exception`（不含 `RuntimeException`） | 必须 `try-catch` 处理或在方法签名 `throws` 声明 | 文件缺失、网络超时、SQL 约束冲突、线程中断 | 调用方可预期并采取重试、降级、切换路径或提示用户 |
| 非受检异常（Unchecked） | `Exception -> RuntimeException` | 不强制 `catch` 或 `throws` | 空指针、非法入参、越界访问、状态机非法流转 | 通过前置校验与修复缺陷消除，在系统边界统一兜底 |

### 受检与非受检异常的工程取舍

受检异常的设计初衷是借助类型系统提醒调用方正视外部环境失败，避免忽略返回值错误码。但在多层应用架构中，滥用受检异常也会带来明显负担：

- **抽象泄漏与接口耦合**：底层如果把 `SQLException` 或 `IOException` 沿调用链一路 `throws` 向上透传，上层接口签名会被绑死在具体的存储或传输实现上；此外，标准库函数式接口（如 `Function`、`Consumer`、`Supplier`）均不声明受检异常，导致受检异常方法难以直接放进 `Stream` 管道与 Lambda 表达式中。
- **被迫吞掉异常**：当调用方本身无力恢复某类底层受检异常时，容易退化为写空的 `catch` 块或仅打印堆栈后继续运行，反而掩盖了故障现场。

划分两者的实用准则是判断**直接调用方能否采取有意义的恢复动作**：调用方可以换一个文件路径、重试请求或向用户提示修复时，使用受检异常明确契约；参数违反前置约定或对象处于非法状态时，直接抛出 `IllegalArgumentException`、`IllegalStateException` 等标准非受检异常；跨架构层封装底层受检异常时，则将其转换为领域非受检异常并保留原始 `cause`。

## 异常捕获、控制流与 `finally` 语义

### 多 `catch`、Multi-catch 与字节码异常表

编写多个 `catch` 分支时，编译器自上而下依次按类型匹配，因此**子类异常必须排在父类异常之前**；如果把 `IOException` 写在 `FileNotFoundException` 前面，后者不可达并直接编译报错。

从 JDK 7 起，处理逻辑完全相同的多种无关异常可以合并写作 Multi-catch，例如 `catch (IOException | SQLException e)`。联合列表中的异常类型不能存在父子继承关系，且捕获变量 `e` 隐式为 `final`，不允许在 `catch` 块内重新赋值。

在字节码层面，JVM 并不在每条正常指令后插入异常检查跳转，而是在方法的 `Code` 属性中附带一张**异常表（Exception Table）**，每条表项记录受监控的字节码区间 `[start_pc, end_pc)`、处理入口 `handler_pc` 以及匹配的 `catch_type`。正常执行未抛出异常时，`try` 块几乎不带来额外运行期开销；真正的性能成本发生在抛出异常那一刻——构造 `Throwable` 时会调用本地方法 `fillInStackTrace()` 抓取完整调用栈帧，随后 `athrow` 再逐层回溯查找匹配的处理表项。因此，**不要用异常抛出替代正常的 `if` 分支控制流**。

### `finally` 执行时机与返回值槽位

无论 `try` 或 `catch` 块是正常结束、执行了 `return`，还是抛出了未捕获异常，`finally` 块都会在控制权离开当前方法前运行（仅在 JVM 进程直接退出如 `System.exit(0)`、宿主机断电，或线程在进入 `finally` 前死循环/永久阻塞时才不会执行）。

当 `try` 或 `catch` 块中包含 `return expr;` 时，字节码遵循**返回值临时槽位规则**：

1. 先求值 `expr`，并将结果保存到当前栈帧局部变量表的一个隐藏临时槽位；
2. 执行 `finally` 块内的全部语句；
3. 将临时槽位中保存的值返回给调用方。

根据返回类型与 `finally` 内部写法的不同，会出现四种典型表现：在 `finally` 中修改基本类型局部变量不会改变已暂存的返回值；但如果暂存的是可变对象引用，在 `finally` 中修改该堆对象的内部内容会对调用方可见；如果在 `finally` 中再写一条 `return`，它会直接覆盖 `try` / `catch` 的返回值，甚至**静默吞掉 `try` 中抛出的异常**。

```java title="FinallyReturnDemo.java"
public class FinallyReturnDemo {
    static int modifyPrimitiveInFinally() {
        int x = 1;
        try {
            return x; // 返回值 1 先暂存到隐藏局部槽位
        } finally {
            x = 99;   // 修改原局部变量，不影响已暂存的返回值
        }
    }

    static StringBuilder modifyMutableInFinally() {
        StringBuilder sb = new StringBuilder("try");
        try {
            return sb; // 暂存的是堆对象引用地址
        } finally {
            sb.append("+finally"); // 修改同一堆对象内容，调用方可见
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

输出：

```text
primitive : 1
mutable   : try+finally
override  : 2
swallow   : swallowed
```

`finally` 块只应承担清理工作，避免在其中编写 `return`、`break`、`continue` 或无意识的异常抛出，以免干扰原有的返回值与异常传播路径。

## `try-with-resources` 与抑制异常

JDK 7 之前手动用 `try-finally` 关闭流或连接存在两处顽疾：多资源嵌套判空冗长，且一旦 `try` 主体抛出主异常 `E1`、`finally` 中调用 `close()` 又抛出 `E2`，后抛出的 `E2` 会直接顶掉 `E1`，导致排查故障时丢失真正的失败原因。

### `AutoCloseable` 与 `Closeable`

放入 `try (...)` 头部的资源必须实现 `java.lang.AutoCloseable` 接口：

| 接口 | 引入版本 | `close()` 签名 | 幂等性约定 |
| :--- | :--- | :--- | :--- |
| `java.lang.AutoCloseable` | JDK 7 | `void close() throws Exception` | 建议实现为幂等，但规范不强制 |
| `java.io.Closeable` | JDK 5（JDK 7 改为继承 `AutoCloseable`） | `void close() throws IOException` | 规范明确要求多次调用 `close()` 必须幂等无副作用 |

### 反编译展开、逆序关闭与抑制异常

`try-with-resources` 是由 `javac` 在编译期展开的语法糖，其运行时行为围绕三项设计展开：

1. **按声明逆序关闭（LIFO）**：在 `try (...)` 中按顺序声明 `r1`、`r2` 时，退出 `try` 块前会先调用 `r2.close()`，再调用 `r1.close()`，保证外层包装流（如 `BufferedWriter`）先刷出缓冲区，再关闭底层文件句柄（如 `FileWriter`）。
2. **JDK 9 `effectively final` 变量直接复用**：如果资源对象已在 `try` 之前由外部创建，且引用变量为 `final` 或 `effectively final`（参见 [接口、枚举与密封类](05-interfaces-and-sealed.md)），JDK 9+ 允许直接写 `try (r1; Resource r2 = ...)`，不必再声明冗余的局部别名。
3. **抑制异常（Suppressed Exceptions）保留根因**：以单资源 `try (Resource r = open()) { r.work(); }` 为例，编译器展开后的等价控制流大致如下（JDK 9+ 字节码会进一步把关闭逻辑收拢以减少重复指令，语义完全一致）：

```java
Resource r = open();
Throwable primary = null;
try {
    r.work();
} catch (Throwable t) {
    primary = t;
    throw t;
} finally {
    if (r != null) {
        if (primary != null) {
            try {
                r.close();
            } catch (Throwable closeEx) {
                primary.addSuppressed(closeEx); // 关闭期异常挂载到主异常，不覆盖根因
            }
        } else {
            r.close();
        }
    }
}
```

当 `try` 主体抛出主异常 `E1`、关闭资源又抛出 `E2` 时，最终向外抛出的依然是主异常 `E1`，而 `E2` 会通过 `E1.addSuppressed(E2)` 挂载其上。调用方可通过 `e.getSuppressed()` 取出所有关闭期异常，标准堆栈打印也会以 `Suppressed:` 缩进段完整展示。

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

输出：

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

把底层技术异常（如 `IOException`、`SQLException`）转换为上层业务或领域异常时，应当通过 `super(message, cause)` 将原始异常挂到 `cause` 链上，保留完整堆栈现场，避免只拼接 `e.getMessage()` 导致原始异常类型与行号丢失。

> 排查生产日志堆栈时，建议沿两个维度依次定位：先顺着底部的 `Caused by:` 链追溯触发本次调用失败的原始根因，再检查堆栈中附带的 `Suppressed:` 段落，确认资源释放或连接关闭阶段是否发生了次生错误。两者记录的是不同阶段的故障，不能互相替代。

设计自定义异常类时，工程上通常采用以下做法：

- **优先复用标准语义异常**：无特殊类型区分需求时，优先使用 `IllegalArgumentException`、`IllegalStateException`、`UnsupportedOperationException`、`NoSuchElementException`；仅当调用方需要按具体类型捕获分支，或异常需携带结构化字段（如 `errorCode`、`orderId`）时再定义新异常类。
- **提供标准构造器重载**：至少提供 `(String message)` 与 `(String message, Throwable cause)` 两种构造器，便于跨层包装传递根因。
- **日志与重抛二选一**：中间层捕获异常后，要么记录日志并就地恢复，要么包装后重新抛出交由上层边界统一记录；避免在每一层既打印完整堆栈又向上重抛，导致单次故障产生多条重复告警。

### JDK 14+ 友好 `NullPointerException`（JEP 358）

早期 JDK 在 `order.customer().email().length()` 这类链式表达式抛出 `NullPointerException` 时，堆栈只提供行号而不指明哪一段求值为 `null`，排查时往往不得不拆分语句或借助调试器复现。

自 JDK 14 通过 JEP 358 引入、JDK 15 起默认启用（对应 JVM 参数 `-XX:+ShowCodeDetailsInExceptionMessages`，JDK 21 默认开启），JVM 在指令直接触发 `NullPointerException` 时会反推当前字节码位置，在异常消息中准确标出为空的变量、字段或方法调用。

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

输出：

```text
code    : ERR_SYNC_IO
orderId : ORD-404
message : Failed to sync order ORD-404
cause   : java.io.IOException: connection reset by peer
helpful NPE: Cannot invoke "String.length()" because the return value of "ExceptionChainDemo$Customer.email()" is null
```

## `assert` 断言机制

Java 在语言层提供 `assert` 关键字，用于验证开发与测试阶段的内部不变量，包含两种语法形式：

- `assert condition;`
- `assert condition : detailExpression;`

当断言处于启用状态且 `condition` 求值为 `false` 时，JVM 抛出 `java.lang.AssertionError`（直接继承 `Error`，不应用于常规 `catch` 恢复），并把 `detailExpression` 的结果作为异常消息。

### JVM 开关与使用边界

JVM 默认**完全关闭断言**。在关闭状态下，`assert` 后的条件表达式与详情表达式都不会求值，运行期几乎不产生额外开销。开发或测试阶段可通过命令行开关按全局、包或单类粒度控制：

- `java -ea App`（等价 `-enableassertions`）：对所有非系统类启用断言；
- `java -da App`（等价 `-disableassertions`）：禁用断言；
- `java -ea:com.example... -da:com.example.FastPath App`：对指定包及其子包启用断言，同时排除热点类。

由于生产环境通常不开启 `-ea`，`assert` 不能承担对外契约校验或业务副作用：

- **不用于公开方法的入参校验**：文件路径是否为空、调用方参数是否越界属于对外契约，必须在未开启 `-ea` 时也始终生效，应当使用 `Objects.requireNonNull` 或显式抛出 `IllegalArgumentException`。`assert` 只适合检验 `private` 辅助方法的前置假设、循环或状态机内部不变量以及理论上不可达的分支。
- **断言表达式不能带有业务副作用**：关闭断言时整个表达式会被跳过；若把 `queue.remove(...)` 等状态变更逻辑写进 `assert`，程序在开启与关闭 `-ea` 下的运行结果会出现分歧。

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
        // 反例：把带副作用的集合删除放进 assert，关闭断言时不会执行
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

输出（默认模式 `java AssertionDemo`，未开启断言）：

```text
queue after assert: [temp, keep]
price: -200
```

输出（开启断言 `java -ea AssertionDemo`）：

```text
queue after assert: [keep]
AssertionError: invalid invariant: cents=1000, rate=120
```

## 习题

??? question "习题 1：`try-catch-finally` 控制流与返回值暂存分析"

    阅读下方代码，写出控制台的四行输出，并解释 `finally` 中的 `result = 30` 为何没有改变最终返回值。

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

        输出：

        ```text
        finally sees result=30
        ok   -> 10
        finally sees result=30
        fail -> 20
        ```

        两次调用的执行过程如下：

        1. `compute(false)` 在 `try` 中执行 `return result` 时，JVM 先将 `10` 复制到隐藏的返回值临时槽位，再进入 `finally` 把局部变量 `result` 改为 `30` 并打印，最后返回暂存的 `10`；
        2. `compute(true)` 在 `try` 中抛出 `IllegalArgumentException` 并进入 `catch`，将 `result` 赋值为 `20` 后执行 `return result`，JVM 同样先暂存 `20`，再执行 `finally` 打印 `30`，最终返回 `20`。

??? question "习题 2：`try-with-resources` 部分资源初始化失败时的关闭与抑制异常"

    下方代码在 `try (...)` 中声明了 `r1` 与 `r2`，其中 `r1` 构造成功但在 `close()` 时抛异常，`r2` 在构造器中直接抛异常。请预测完整输出，并说明 `r1` 是否会被关闭、哪一个异常成为主异常。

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

        输出：

        ```text
        init  R1
        init  R2
        close R1
        caught     : open failed: R2
        suppressed : close failed: R1
        ```

        展开后的关闭与异常归集行为如下：

        1. `r1` 构造完成后，构造 `r2` 抛出 `IllegalStateException("open failed: R2")`，因此 `try` 主体不会运行，未构造成功的 `r2` 也不会触发 `close()`；
        2. 编译器生成的 `try-with-resources` 控制流保证**所有已成功初始化的资源都会按逆序关闭**，因此 `r1.close()` 仍然被调用；
        3. `r1.close()` 抛出的 `RuntimeException("close failed: R1")` 不会覆盖 `r2` 构造期的根因异常，而是通过 `addSuppressed` 挂载到主异常上，最终在 `catch` 块中两条错误信息均得以保留。

??? question "习题 3：结合 `try-with-resources` 与异常链实现带行号定位的数据解析"

    编写一个金额列表解析方法 `List<Integer> parseAmounts(String csv)`：

    1. 自定义非受检异常 `DataImportException`，携带 `lineNumber`、`rawLine`、描述消息和原始 `cause`；
    2. 使用 `try-with-resources` 包装 `BufferedReader` 与 `StringReader` 按行读取文本并解析整数；
    3. 某行解析失败触发 `NumberFormatException` 时，转换为 `DataImportException` 并保留原始 `cause` 与当前行号（从 1 开始）；捕获 `IOException` 时同样转换并保留根因；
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

        输出：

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
