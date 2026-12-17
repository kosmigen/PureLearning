# 接口、枚举与密封类

支付方式只有几种固定取值，`enum Payment { CASH, CARD }` 就能列清楚。现在要记录支付结果，成功要带流水号，失败要带原因，处理中还要有下次查询时间。

把三个字段都放进同一个类，就得约定每种状态下哪些字段可以为空。也可以用一个密封接口表示支付结果，让每种结果各自声明需要的字段。

## 接口与抽象类怎么选

两个类都能执行 `pay()`，可以让它们实现同一个接口。如果还要共用一套初始化流程，保存商户编号等实例字段，可以考虑抽象类。

| 对比维度 | 接口（`interface`） | 抽象类（`abstract class`） |
| :--- | :--- | :--- |
| 继承/实现基数 | 类可同时 `implements` 多个接口，接口可多继承多个父接口 | 单继承，子类只能 `extends` 一个直接父类 |
| 构造器与实例状态 | 无构造器，不能声明实例字段；字段隐式为 `public static final` 常量 | 可拥有构造器（供子类 `super(...)` 调用）与任意可变/不可变实例字段 |
| 方法修饰符与种类 | 抽象方法隐式 `public abstract`；支持 `default`、`static`、`private` 方法 | 支持任意访问修饰符的抽象方法、具体方法与 `final` / `static` 方法 |
| JVM 调用指令 | `invokeinterface`（需按接口方法表 itable 定位槽位） | `invokevirtual`（按固定偏移查虚方法表 vtable） |
| 典型抽象语义 | 表达能力契约（can-do，如 `Comparable`、`AutoCloseable`） | 表达同类族共性与共享状态（is-a + 模板方法骨架） |

在集合框架里，`List` 规定调用者能做哪些操作，`AbstractList` 提供了一部分通用实现。新列表既可以直接实现接口，也可以从抽象类继承这部分代码。

## JDK 8+ 接口方法演进：`default`、`static` 与 `private`

假设支付接口已经有十几个实现类。再加一个抽象方法，原有的具体类重新编译时都得提供实现。若各家都能用同一段逻辑，接口可以用 `default` 提供默认实现。

- **`default` 方法（JDK 8）**：在接口中提供默认实现，既有实现类无需修改即可自动获得新能力（如 `Collection.stream()`、`Iterable.forEach()`），也可按需重写。
- **`static` 方法（JDK 8）**：将与契约直接相关的工厂或工具方法内聚在接口自身（如 `Comparator.comparing(...)`、`List.of(...)`）。接口 `static` 方法**不会被子接口或实现类继承**，必须通过 `InterfaceName.method(...)` 调用。
- **`private` / `private static` 方法（JDK 9）**：用于在接口内部抽取多个 `default` 或 `static` 方法共用的辅助逻辑，避免把内部细节暴露为 `public` 契约。

### 多接口 `default` 方法冲突裁决规则

由于一个类可以同时实现多个接口，同名同参的 `default` 方法可能出现菱形冲突。编译器按以下三条优先级依次裁决（JLS §8.4.8 / §9.4.1）。

1. 父类已有可继承的同签名具体方法时，使用类里的实现。
2. **最具体接口优先**：若接口 `B extends A` 且 `B` 重写了 `A` 的 `default` 方法，则实现类继承更具体的 `B` 的版本；
3. **显式重写消歧**：若两个无继承关系的接口提供了同签名 `default` 方法，编译直接报错。实现类必须显式重写该方法，并可通过 `InterfaceName.super.method(...)` 指定委托到某个父接口的默认实现。

```java title="InterfaceEvolutionDemo.java"
public class InterfaceEvolutionDemo {
    interface Auditable {
        default String tag() { return "AUDIT"; }
        default String info(String msg) { return format("INFO", msg); }
        default String warn(String msg) { return format("WARN", msg); }

        // JDK 9+ 接口 private 方法：复用于多个 default 方法，不暴露给实现类
        private String format(String level, String msg) {
            return "[" + tag() + ":" + level + "] " + msg;
        }

        // JDK 8+ 接口 static 方法：归属接口本身，不被实现类继承
        static Auditable simple() {
            return new Auditable() {};
        }
    }

    interface Alertable {
        default String tag() { return "ALERT"; }
    }

    static class PaymentService implements Auditable, Alertable {
        // 两个无继承关系的接口提供同名 default 方法，必须显式重写消歧
        @Override
        public String tag() {
            return Auditable.super.tag() + "+" + Alertable.super.tag();
        }
    }

    static class BaseComponent {
        public String tag() { return "BASE_CLASS"; }
    }

    // 类优先原则：BaseComponent.tag() 胜过 Auditable 与 Alertable 的 default 方法
    static class ManagedComponent extends BaseComponent implements Auditable, Alertable {}

    public static void main(String[] args) {
        Auditable simple = Auditable.simple();
        PaymentService svc = new PaymentService();
        ManagedComponent comp = new ManagedComponent();

        System.out.println(simple.info("started"));
        System.out.println(svc.warn("high latency"));
        System.out.println(comp.info("ready"));
    }
}
```

**输出**

```text
[AUDIT:INFO] started
[AUDIT+ALERT:WARN] high latency
[BASE_CLASS:INFO] ready
```

### 函数式接口简述

仅包含**唯一抽象方法（SAM，Single Abstract Method）**的接口称为函数式接口，建议标注 `@FunctionalInterface` 让编译器校验约束。接口中声明的 `default` 方法、`static` 方法，以及与 `java.lang.Object` 中 `public` 方法同签名的抽象方法（例如 `Comparator` 里的 `equals(Object)`）均不计入抽象方法计数。函数式接口是 Lambda 表达式与方法引用的目标类型。

## 四类内部类与变量捕获机制

定义在另一个类或方法体内部的类统称为嵌套类（Nested Class），按声明位置与是否使用 `static` 修饰分为四类。

| 类型 | 声明位置 | 是否持有外围引用 `this$0` | 访问外围实例成员 | 静态成员（JDK 16+） | 典型用途 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| 静态嵌套类（`static class`） | 类体成员位置 | 否 | 不能直接访问 | 允许 | Builder、辅助数据结构、Map.Entry 风格封装 |
| 成员内部类（非静态 `class`） | 类体成员位置 | 是（`Outer.this`） | 可直接访问 | 允许 | 紧密绑定外围实例的迭代器或视图 |
| 局部内部类 | 方法或代码块内 | 视所在方法是否 `static` | 非静态方法内可访问 | 允许 | 仅在单方法内复用的具名辅助实现 |
| 匿名内部类 | 表达式 `new T() {}` | 视所在上下文是否 `static` | 非静态上下文内可访问 | 允许 | 一次性实现多方法接口或抽象类 |

### 外围隐式引用与内存泄漏风险

编译后，嵌套类都会生成独立的 `.class` 字节码文件（如 `Outer$Inner.class` 或匿名类的 `Outer$1.class`）。对非静态内部类，编译器会自动注入一个合成字段 `final Outer this$0`，并在构造器首参隐式传入外围类实例引用。

这一机制带来一个常见的内存管理风险：如果将非静态内部类（或非静态方法中创建的匿名内部类）实例提交给长生命周期组件（例如全局监听器、静态缓存、长期运行的调度器），该内部类对象会通过 `this$0` 持续持有整个外围大对象的强引用，导致外围对象无法被 GC 回收。因此，**只要嵌套类不需要访问外围实例的字段或方法，就应优先声明为 `static` 静态嵌套类**。

自 JDK 11（JEP 181，Nest-Based Access Control）起，JVM 通过字节码属性 `NestHost` 与 `NestMembers` 原生支持同一嵌套组内的类直接互相访问 `private` 成员，不再像 JDK 8 那样由编译器额外生成 `access$000` 合成桥接方法。

### 局部变量捕获与 `effectively final`

局部内部类、匿名内部类以及 Lambda 可以读取外围方法的局部变量，但编译器要求被捕获的局部变量必须是 `final` 或初始化后从未再重新赋值的 **`effectively final`（事实最终）**变量。原因在于生命周期差异：方法局部变量存放在线程栈帧中，方法返回时栈帧立即销毁，而内部类实例分配在堆上、可能活得比方法更久。

因此 Java 采取**按值拷贝捕获**策略——编译期把被捕获局部变量的值拷贝进内部类的合成字段（如 `val$tag`）。如果允许方法体或内部类之后重新给该局部变量赋值，栈变量与堆内副本就会发生状态分裂。若确实需要在回调中累计可变状态，可以捕获指向堆内可变对象的 `effectively final` 引用（如单元素数组或并发场景下的 `AtomicInteger`）。

```java title="InnerClassDemo.java"
import java.util.function.IntSupplier;

public class InnerClassDemo {
    private final String serviceName;

    public InnerClassDemo(String serviceName) {
        this.serviceName = serviceName;
    }

    // 静态嵌套类：不持有外围实例引用 this$0，推荐作为默认首选
    public static class Config {
        private final int timeoutMs;
        public Config(int timeoutMs) { this.timeoutMs = timeoutMs; }
        public int timeoutMs() { return timeoutMs; }
    }

    // 成员内部类：隐式持有外围类引用 InnerClassDemo.this
    public class Session {
        static final String KIND = "MEMBER_INNER"; // JDK 16+ 允许非静态内部类定义静态成员
        private final String user;

        public Session(String user) { this.user = user; }

        public String describe() {
            return KIND + ":" + InnerClassDemo.this.serviceName + "/" + user;
        }
    }

    public IntSupplier createCounter(String label) {
        String tag = label.toUpperCase(); // effectively final，可被安全捕获
        int[] box = {0};                  // 引用本身 effectively final，堆内元素可变

        class LocalCounter implements IntSupplier {
            @Override
            public int getAsInt() {
                box[0]++;
                System.out.println("local[" + tag + "] -> " + box[0]);
                return box[0];
            }
        }
        return new LocalCounter();
    }

    public static void main(String[] args) {
        Config cfg = new Config(3000);
        InnerClassDemo demo = new InnerClassDemo("billing");
        Session session = demo.new Session("alice");
        System.out.println("timeout : " + cfg.timeoutMs());
        System.out.println("session : " + session.describe());

        IntSupplier counter = demo.createCounter("req");
        counter.getAsInt();
        counter.getAsInt();
    }
}
```

**输出**

```text
timeout : 3000
session : MEMBER_INNER:billing/alice
local[REQ] -> 1
local[REQ] -> 2
```

## 枚举（`enum`）和策略模式

Java 的 `enum` 并非 C/C++ 风格的整数别名，而是功能完整的受限类。编译器将 `enum` 编译为隐式继承 `java.lang.Enum<E>` 的类（不含常量特定类体时为 `final`。包含常量特定类体时为 `abstract`，每个枚举常量编译为一个匿名子类实例），因此枚举不能再 `extends` 其他类，但可以 `implements` 任意接口。

### 底层特征与工程规范

- **构造器与单例保证**：枚举构造器隐式为 `private`，外部无法 `new`。每个枚举常量在静态初始化阶段创建并保存为 `public static final` 单例字段。
- **编译器合成方法**：`values()` 返回包含全部常量的数组副本，`valueOf(String name)` 按声明名称反查常量（不匹配则抛出 `IllegalArgumentException`）。
- **判等与持久化**：枚举常量全局唯一，比较相等时既可用 `==`（空安全且编译期检查类型）也可用 `equals`。**不要将 `ordinal()`（从 0 递增的声明序号）存入数据库或协议报文**，一旦调整常量声明顺序或插入新项，既有数据就会错位。应显式维护独立的业务编码字段（如 `code`）与反查表。
- **反序列化与反射安全**：`ObjectInputStream` 反序列化枚举时仅按类名与常量名返回既有单例，不调用 `readObject` 新建对象；`Constructor.newInstance` 在 JDK 源码中显式拒绝反射创建 `Enum` 实例。因此单元素枚举是防御反射与反序列化破坏单例的最简洁实现。
- **专用集合**：`EnumSet` 底层基于位向量（64 个常量以内仅占一个 `long`），`EnumMap` 底层基于按 `ordinal()` 直接索引的数组，空间紧凑且常见操作均为 `O(1)`。

### 枚举实现策略模式

通过让 `enum` 实现策略接口并为每个常量提供独立的类体覆盖（Constant-Specific Class Body），可以在不写冗长 `if-else` / `switch` 的前提下将策略标识与执行逻辑绑定在一起。

```java title="EnumStrategyDemo.java"
import java.util.EnumMap;
import java.util.HashMap;
import java.util.Map;

public class EnumStrategyDemo {
    interface PricingStrategy {
        long apply(long cents);
    }

    enum DiscountPolicy implements PricingStrategy {
        NONE("none") {
            @Override public long apply(long cents) { return cents; }
        },
        TEN_PERCENT("pct10") {
            @Override public long apply(long cents) { return Math.round(cents * 0.9); }
        },
        FLAT_500("flat500") {
            @Override public long apply(long cents) { return Math.max(0, cents - 500); }
        };

        private static final Map<String, DiscountPolicy> BY_CODE = new HashMap<>();
        static {
            for (DiscountPolicy p : values()) {
                BY_CODE.put(p.code, p);
            }
        }

        private final String code;

        DiscountPolicy(String code) { this.code = code; }

        public String code() { return code; }

        public static DiscountPolicy fromCode(String code) {
            DiscountPolicy policy = BY_CODE.get(code);
            if (policy == null) {
                throw new IllegalArgumentException("Unknown discount code: " + code);
            }
            return policy;
        }
    }

    public static void main(String[] args) {
        long original = 4000;
        EnumMap<DiscountPolicy, Long> quotes = new EnumMap<>(DiscountPolicy.class);
        for (DiscountPolicy p : DiscountPolicy.values()) {
            quotes.put(p, p.apply(original));
        }
        System.out.println("lookup pct10 : " + DiscountPolicy.fromCode("pct10").name());
        System.out.println("quotes       : " + quotes);
    }
}
```

**输出**

```text
lookup pct10 : TEN_PERCENT
quotes       : {NONE=4000, TEN_PERCENT=3600, FLAT_500=3500}
```

## 密封类（`sealed` / `permits`）与穷尽模式匹配（JDK 17–21）

要限制哪些类型能实现一个接口，可以用 `sealed` 声明它，再用 `permits` 写出允许的直接子类型。

### 哪些类可以继承密封类

1. **显式许可清单**：在类或接口上使用 `sealed` 修饰，并通过 `permits` 列出所有允许直接继承或实现它的子类型。当所有直接子类型都定义在**同一个源文件**中（包括嵌套类型或同文件辅助类）时，可以省略 `permits` 子句由编译器自动推断。
2. **模块与包归属限制**：所有被许可的直接子类型必须与密封父类位于**同一个模块**。若处于未命名模块（传统 classpath），则必须位于**同一个包**中。
3. 直接子类需要说明还能否继续继承。普通类在 `final`、`sealed` 和 `non-sealed` 中选一个，子接口可以选后两种。
   - `final` 表示到这里为止。`record` 隐式为 `final`。枚举没有常量专属类体时隐式为 `final`，有这类常量时隐式为 `sealed`。
   - `sealed`：继续向下限定更细粒度的许可子类；
   - `non-sealed`：向外部任意类重新开放该分支的继承。

```mermaid
flowchart TD
    Root["sealed interface PaymentResult"]
    S["final record Success"]
    R["sealed interface Failure"]
    T["final record TimeoutFailure"]
    C["non-sealed class CustomFailure"]
    E["任意外部自定义子类"]

    Root -->|"permits"| S
    Root -->|"permits"| R
    R -->|"permits"| T
    R -->|"permits"| C
    C -->|"开放继承"| E
```

### 结合 JDK 21 `switch` 穷尽模式匹配

当 `sealed` 层次与 `record`（详见 [面向对象与 Record](04-oop-classes-and-objects.md)）及 JDK 21 正式定型的 `switch` 模式匹配（JEP 441）和记录模式（JEP 440）结合时，编译器掌握了该抽象类型的全部可能分支。

- **编译期穷尽检查（Exhaustiveness）**：只要 `switch` 表达式覆盖了 `permits` 中的全部直接子类型，就**无需编写无意义的 `default` 分支**。一旦未来业务演进在 `permits` 中新增一个子类型，所有遗漏处理的 `switch` 都会立即触发编译错误，避免运行期漏分支。
- 先处理需要判断条件的分支，再写覆盖剩余值的分支。例如 `case String s when s.isBlank()` 要放在 `case String s` 前面，反过来会导致前者永远匹配不到。
- **`case null` 显式处理**：JDK 21 的 `switch` 允许直接写出 `case null -> ...` 处理空引用，避免未判空时抛出 `NullPointerException`（关于空指针与异常处理机制，见 [异常体系与资源管理](06-exceptions-and-assertions.md)）。

```java title="SealedPatternDemo.java"
import java.util.List;

public class SealedPatternDemo {
    public sealed interface PaymentEvent permits Paid, Refunded, Failed {}

    public record Paid(String orderId, long cents) implements PaymentEvent {}
    public record Refunded(String orderId, long cents, String reason) implements PaymentEvent {}
    public record Failed(String orderId, int errorCode, boolean retryable) implements PaymentEvent {}

    static String route(PaymentEvent event) {
        // 覆盖全部 permits 子类型后无需 default；未来新增子类型将在编译期报错提醒
        return switch (event) {
            case null -> "IGNORE: null event";
            case Paid(String id, long cents) when cents >= 100_00 ->
                "VIP_PAID: " + id + " (" + cents + ")";
            case Paid(String id, long cents) ->
                "PAID: " + id + " (" + cents + ")";
            case Refunded(String id, long cents, String reason) ->
                "REFUND: " + id + " -" + cents + " [" + reason + "]";
            case Failed(String id, int code, boolean retryable) when retryable ->
                "RETRY: " + id + " code=" + code;
            case Failed(String id, int code, boolean retryable) ->
                "DEAD_LETTER: " + id + " code=" + code;
        };
    }

    public static void main(String[] args) {
        List<PaymentEvent> events = List.of(
            new Paid("O-1", 15000),
            new Paid("O-2", 2500),
            new Refunded("O-2", 2500, "duplicate"),
            new Failed("O-3", 503, true),
            new Failed("O-4", 400, false)
        );
        for (PaymentEvent e : events) {
            System.out.println(route(e));
        }
        System.out.println(route(null));
    }
}
```

**输出**

```text
VIP_PAID: O-1 (15000)
PAID: O-2 (2500)
REFUND: O-2 -2500 [duplicate]
RETRY: O-3 code=503
DEAD_LETTER: O-4 code=400
IGNORE: null event
```

> 相比直接把 `default -> ...` 写进密封类型的 `switch`，省去 `default` 让编译器守护穷尽性往往更有价值：任何新增状态都会在编译阶段暴露所有需要同步更新的业务分发点。

## 注意事项

用 `switch` 处理密封类型时，列出每个允许的分支，可以让编译器在新增结果类型时提醒你补上处理逻辑。一个什么都接的 `default` 容易让遗漏悄悄过去。

若接口还允许返回 `null`，单独写 `case null` 或在进入 `switch` 前检查。能穷尽所有子类型，并不代表 `null` 也有去处。

## 习题

??? question "习题 1　多接口 `default` 方法冲突裁决"

    阅读下方程序，预测三行输出，并说明每一处分别触发了哪条 `default` 方法裁决规则。如果删除 `SubBC` 中的 `label()` 重写，会发生什么？

    ```java title="Ex1DefaultConflict.java"
    public class Ex1DefaultConflict {
        interface A { default String label() { return "A"; } }
        interface B extends A { @Override default String label() { return "B"; } }
        interface C { default String label() { return "C"; } }

        static class SubAB implements A, B {}

        static class SubBC implements B, C {
            @Override
            public String label() {
                return B.super.label() + "/" + C.super.label();
            }
        }

        static class Base { public String label() { return "Base"; } }
        static class SubBaseBC extends Base implements B, C {}

        public static void main(String[] args) {
            System.out.println(new SubAB().label());
            System.out.println(new SubBC().label());
            System.out.println(new SubBaseBC().label());
        }
    }
    ```

    ??? note "参考解答"

        **输出**

        ```text
        B
        B/C
        Base
        ```

        规则拆解。

        1. `SubAB` 同时实现 `A` 与 `B`，由于 `B extends A`，根据**最具体接口优先**规则，无需重写，自动采用 `B.label()` 返回 `"B"`；
        2. `SubBC` 实现的两个接口 `B` 与 `C` 无继承关系且都定义了 `default String label()`，属于菱形冲突，必须显式重写并通过 `B.super.label()` 与 `C.super.label()` 指定调用目标。如果删除 `SubBC` 的重写，代码将直接**编译失败**（提示继承了不相关的默认方法）；
        3. `SubBaseBC` 继承了具体父类 `Base`，根据**类优先原则**，`Base.label()` 直接胜过接口 `B` 与 `C` 的 `default` 方法，无需重写即可返回 `"Base"`。

??? question "习题 2　内部类内存引用泄漏与 `effectively final` 排查"

    下方代码试图返回一个可统计调用次数的 `Runnable` 任务，但它存在两处缺陷：（1）编译失败；（2）即使修好编译错误，若返回的 `Runnable` 被提交给长生命周期定时调度器，也会导致外围对象及其 `heavyBuffer` 无法被回收。请说明两处原因并给出修复代码。

    ```java title="LeakyFactory.java"
    public class LeakyFactory {
        private final byte[] heavyBuffer = new byte[1024];

        public Runnable createTask(String name) {
            int hits = 0;
            return new Runnable() {
                @Override
                public void run() {
                    hits++; // 编译错误
                    System.out.println(name + " #" + hits);
                }
            };
        }
    }
    ```

    ??? note "参考解答"

        两处原因。

        1. **编译错误原因**：匿名内部类捕获外围方法局部变量 `hits` 时采用按值拷贝机制，要求变量是 `final` 或 `effectively final`。在 `run()` 中执行 `hits++` 修改了局部变量本身，违反约束导致编译失败。
        2. **内存滞留原因**：在非静态方法 `createTask` 中创建的匿名内部类会隐式持有外围实例引用 `LeakyFactory.this`（`this$0`），尽管 `run()` 方法根本没有用到 `heavyBuffer`，调度器只要持有 `Runnable`，整个 `LeakyFactory` 实例和 1KB（实际生产中可能是数 MB）的 `heavyBuffer` 就都无法被 GC 回收。

        修复方式：改用 `static` 静态嵌套类去掉 `this$0` 引用，并用 `AtomicInteger` 承载可变计数。

        ```java title="Ex2InnerCapture.java"
        import java.util.concurrent.atomic.AtomicInteger;

        public class Ex2InnerCapture {
            private final byte[] heavyBuffer = new byte[1024];

            // 改为静态嵌套类，切断对 Ex2InnerCapture 实例的隐式引用 this$0
            static final class CounterTask implements Runnable {
                private final String name;
                private final AtomicInteger hits;

                CounterTask(String name, AtomicInteger hits) {
                    this.name = name;
                    this.hits = hits;
                }

                @Override
                public void run() {
                    System.out.println(name + " #" + hits.incrementAndGet());
                }
            }

            public Runnable createTask(String name) {
                AtomicInteger hits = new AtomicInteger(0);
                return new CounterTask(name, hits);
            }

            public static void main(String[] args) {
                Runnable task = new Ex2InnerCapture().createTask("job");
                task.run();
                task.run();
            }
        }
        ```

        **输出**

        ```text
        job #1
        job #2
        ```

??? question "习题 3　用 `sealed interface` 与 `record` 实现算术表达式求值器"

    使用 JDK 21 特性设计一个封闭的算术表达式类型层次。

    1. 定义 `sealed interface Expr permits Num, Add, Mul, Div`；
    2. 用四个 `record` 实现数值节点与加、乘、除节点；
    3. 编写递归方法 `double eval(Expr expr)`，使用穷尽 `switch` 表达式与记录模式解构完成求值（不写 `default` 分支），并在除数为 `0.0` 时抛出 `ArithmeticException`，测试计算 `(10 + 20) * 3 / 5`。

    ??? note "参考解答"

        ```java title="Ex3SealedExpr.java"
        public class Ex3SealedExpr {
            public sealed interface Expr permits Num, Add, Mul, Div {}
            public record Num(double value) implements Expr {}
            public record Add(Expr left, Expr right) implements Expr {}
            public record Mul(Expr left, Expr right) implements Expr {}
            public record Div(Expr left, Expr right) implements Expr {}

            public static double eval(Expr expr) {
                return switch (expr) {
                    case Num(double v) -> v;
                    case Add(Expr l, Expr r) -> eval(l) + eval(r);
                    case Mul(Expr l, Expr r) -> eval(l) * eval(r);
                    case Div(Expr l, Expr r) -> {
                        double divisor = eval(r);
                        if (divisor == 0.0) {
                            throw new ArithmeticException("Division by zero");
                        }
                        yield eval(l) / divisor;
                    }
                };
            }

            public static void main(String[] args) {
                // (10 + 20) * 3 / 5 = 18.0
                Expr e = new Div(new Mul(new Add(new Num(10), new Num(20)), new Num(3)), new Num(5));
                System.out.println("result = " + eval(e));
            }
        }
        ```

        **输出**

        ```text
        result = 18.0
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — Chapter 9: Interfaces](https://docs.oracle.com/javase/specs/jls/se21/html/jls-9.html)
- [OpenJDK JEP 181: Nest-Based Access Control](https://openjdk.org/jeps/181)
- [OpenJDK JEP 409: Sealed Classes](https://openjdk.org/jeps/409)
- [OpenJDK JEP 441: Pattern Matching for switch](https://openjdk.org/jeps/441)
- [Java SE 21 API — `java.lang.Enum`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Enum.html)
