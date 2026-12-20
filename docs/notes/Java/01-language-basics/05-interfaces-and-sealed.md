# 接口、枚举与密封类

在单继承类体系之外，Java 通过接口、嵌套类、枚举与密封类型表达多维度契约和封闭领域模型。下文依次讨论接口与抽象类的职责边界、JDK 8/9 接口方法演进与冲突裁决、四类嵌套类的外围引用与变量捕获、`enum` 底层结构与策略建模，以及 `sealed` 类型结合 JDK 21 `switch` 的穷尽模式匹配（示例基于 JDK 21 LTS，密封类型要求 Java 17+，`switch` 模式匹配与记录解构要求 Java 21+）。

## 接口与抽象类的职责边界

接口（`interface`）用于定义跨类族的能力契约，让不共享继承树的类型也能以统一方式协作；抽象类（`abstract class`）则用于抽取同类族的公共状态、初始化流程和骨架实现：

| 对比维度 | 接口（`interface`） | 抽象类（`abstract class`） |
| :--- | :--- | :--- |
| 继承与实现基数 | 类可同时 `implements` 多个接口，接口可多继承多个父接口 | 单继承，子类只能 `extends` 一个直接父类 |
| 构造器与实例状态 | 无构造器，不能声明实例字段；字段隐式为 `public static final` 常量 | 可拥有构造器（供子类 `super(...)` 调用）与任意实例字段 |
| 方法修饰符与种类 | 抽象方法隐式 `public abstract`；支持 `default`、`static`、`private` 方法 | 支持任意访问修饰符的抽象方法、具体方法以及 `final` / `static` 方法 |
| JVM 调用指令 | `invokeinterface`（按接口方法表 itable 定位槽位） | `invokevirtual`（按固定偏移查询虚方法表 vtable） |
| 典型抽象语义 | 表达能力契约（can-do，如 `Comparable`、`AutoCloseable`） | 表达同类族共性与共享状态（is-a 与模板方法骨架） |

JDK 集合框架常将两者成对使用：`List` 接口规定对外行为契约，`AbstractList` 抽象类提供基于随机访问的骨架实现。自定义列表既可以直接继承 `AbstractList` 复用通用逻辑，也可以在已有其他父类的情况下直接实现 `List` 接口，兼顾灵活性与代码复用。

## JDK 8+ 接口方法演进：`default`、`static` 与 `private`

早期接口只能声明抽象方法，一旦向外发布的接口新增方法，所有既有实现类都会在重新编译时报错。JDK 8 与 JDK 9 引入的三类具体方法解决了接口演化与辅助逻辑内聚问题：

- **`default` 方法（JDK 8）**：为接口提供默认实现，既有实现类无需改动即可自动获得新能力（例如 `Collection.stream()`、`Iterable.forEach()`），也可按需重写。
- **`static` 方法（JDK 8）**：将与契约紧密相关的工厂或工具方法直接放在接口名下（例如 `Comparator.comparing(...)`、`List.of(...)`）。接口的 `static` 方法**不会被子接口或实现类继承**，必须通过 `InterfaceName.method(...)` 调用。
- **`private` / `private static` 方法（JDK 9）**：在接口内部抽取多个 `default` 或 `static` 方法共用的辅助代码，避免为了复用把内部步骤暴露为 `public` 契约。

### 多接口 `default` 冲突裁决

一个类同时实现多个接口时，可能继承到签名相同的 `default` 方法。编译器遵循 JLS §8.4.8 与 §9.4.1 的优先级依次裁决：

1. **类优先**：父类（或当前类自身）存在可继承的同签名具体方法时，类实现直接胜过所有接口的 `default` 方法；
2. **最具体接口优先**：若接口 `B extends A` 且 `B` 重写了 `A` 的 `default` 方法，则实现类继承更具体的 `B` 的版本；
3. **显式重写消歧**：若两个无继承关系的接口提供了同签名 `default` 方法，编译直接报错。实现类必须显式重写该方法，并可通过 `InterfaceName.super.method(...)` 选择委托到指定父接口的默认实现。

```java title="InterfaceEvolutionDemo.java"
public class InterfaceEvolutionDemo {
    interface Auditable {
        default String tag() { return "AUDIT"; }
        default String info(String msg) { return format("INFO", msg); }
        default String warn(String msg) { return format("WARN", msg); }

        // JDK 9+ 接口 private 方法：复用于多个 default 方法，不暴露给外部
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

输出：

```text
[AUDIT:INFO] started
[AUDIT+ALERT:WARN] high latency
[BASE_CLASS:INFO] ready
```

### 函数式接口与单抽象方法

仅声明**唯一抽象方法（SAM，Single Abstract Method）**的接口称为函数式接口，建议标注 `@FunctionalInterface` 让编译器在接口演化时持续校验该约束。接口中的 `default` 方法、`static` 方法，以及与 `java.lang.Object` 中 `public` 方法签名一致的抽象方法（如 `Comparator` 中的 `equals(Object)`）都不计入抽象方法数量。函数式接口是 Lambda 表达式与方法引用的目标类型。

## 四类嵌套类与变量捕获机制

定义在另一个类或方法体内部的类统称为嵌套类（Nested Class），按声明位置与是否使用 `static` 修饰分为四类：

| 类型 | 声明位置 | 是否持有外围引用 `this$0` | 访问外围实例成员 | 静态成员（JDK 16+） | 典型用途 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 静态嵌套类（`static class`） | 类体成员位置 | 否 | 不能直接访问 | 允许 | Builder、辅助节点、`Map.Entry` 风格封装 |
| 成员内部类（非静态 `class`） | 类体成员位置 | 是（`Outer.this`） | 可直接访问 | 允许 | 紧密绑定外围实例的迭代器或集合视图 |
| 局部内部类 | 方法或代码块内 | 视所在方法是否 `static` | 非静态方法内可访问 | 允许 | 仅在单方法内复用的具名辅助实现 |
| 匿名内部类 | 表达式 `new T() {}` | 视所在上下文是否 `static` | 非静态上下文内可访问 | 允许 | 一次性实现多方法接口或抽象类 |

### 隐式外围引用与生命周期风险

编译后，每个嵌套类都会生成独立的 `.class` 文件（如 `Outer$Inner.class` 或匿名类的 `Outer$1.class`）。对非静态内部类，编译器会自动注入一个合成字段 `final Outer this$0`，并在构造器首参隐式传入外围类实例引用。

这会带来容易被忽视的内存滞留问题：如果把非静态内部类（或非静态方法中创建的匿名内部类）实例提交给长生命周期组件（例如全局监听器、静态缓存或后台定时调度器），内部类会经由 `this$0` 持续持有整个外围对象的强引用，导致外围大对象迟迟无法被 GC 回收。只要嵌套类不需要访问外围实例的状态或方法，就应默认声明为 `static` 静态嵌套类。

自 JDK 11（JEP 181，Nest-Based Access Control）起，JVM 通过类文件属性 `NestHost` 与 `NestMembers` 原生支持同一嵌套组内的类直接互访 `private` 成员，不再像 JDK 8 那样由编译器额外合成 `access$000` 桥接方法。

### 局部变量捕获与 `effectively final`

局部内部类、匿名内部类及 Lambda 可以读取外围方法的局部变量，前提是该变量声明为 `final` 或初始化后从未再次赋值（**`effectively final`**，事实最终）。限制根源于生命周期差异：局部变量位于线程栈帧中，方法返回后栈帧即销毁；而内部类对象分配在堆上，生命周期可能远长于该方法。

为此，Java 采用**按值拷贝捕获**——编译器把被捕获局部变量的值拷贝进内部类的合成字段（如 `val$tag`）。如果允许方法体或内部类之后重新给该局部变量赋值，栈变量与堆内副本就会出现状态不一致。若确实需要在回调中累计可变状态，可以捕获指向堆内可变对象的 `effectively final` 引用（如单元素数组，并发场景则使用 `AtomicInteger`）。

```java title="InnerClassDemo.java"
import java.util.function.IntSupplier;

public class InnerClassDemo {
    private final String serviceName;

    public InnerClassDemo(String serviceName) {
        this.serviceName = serviceName;
    }

    // 静态嵌套类：不持有外围实例引用 this$0，推荐作为默认选择
    public static class Config {
        private final int timeoutMs;
        public Config(int timeoutMs) { this.timeoutMs = timeoutMs; }
        public int timeoutMs() { return timeoutMs; }
    }

    // 成员内部类：隐式持有外围类引用 InnerClassDemo.this
    public class Session {
        static final String KIND = "MEMBER_INNER"; // JDK 16+ 允许非静态内部类声明静态成员
        private final String user;

        public Session(String user) { this.user = user; }

        public String describe() {
            return KIND + ":" + InnerClassDemo.this.serviceName + "/" + user;
        }
    }

    public IntSupplier createCounter(String label) {
        String tag = label.toUpperCase(); // effectively final，可被安全捕获
        int[] box = {0};                  // 引用本身 effectively final，堆内数组元素可变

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

输出：

```text
timeout : 3000
session : MEMBER_INNER:billing/alice
local[REQ] -> 1
local[REQ] -> 2
```

## `enum` 枚举与策略建模

Java 的 `enum` 并非整型常量别名，而是受语言层约束的完整类。编译器会把 `enum` 编译为隐式继承 `java.lang.Enum<E>` 的类（不含常量特定类体时隐式为 `final`；包含常量特定类体时隐式为 `abstract`，每个枚举常量对应一个匿名子类实例），因此枚举不能再 `extends` 其他类，但可以 `implements` 任意接口。

### 底层特征、专用集合与持久化规范

- **构造器与单例保证**：枚举构造器隐式为 `private`，外部无法 `new`。所有枚举常量在类静态初始化阶段创建，并保存为 `public static final` 单例字段。
- **编译器合成方法**：`values()` 返回包含全部常量的数组副本，`valueOf(String name)` 按声明名称反查常量（名称不匹配时抛出 `IllegalArgumentException`）。
- **判等与持久化**：枚举常量全局唯一，判等时用 `==`（空安全且编译期校验类型）与 `equals` 效果一致。**不要把 `ordinal()`（从 0 开始的声明序号）存入数据库或外部协议**——一旦调整常量顺序或在中间插入新枚举项，存量数据就会错位。应当显式定义业务编码字段（如 `code`）并维护反查映射。
- **反射与反序列化安全**：`ObjectInputStream` 反序列化枚举时仅按类名与常量名定位既有单例，不会新建实例；`Constructor.newInstance` 在 JDK 内部也会显式拒绝反射创建 `Enum` 实例。因此单元素枚举是防范反射与反序列化破坏单例的最直接写法。
- **专用集合**：`EnumSet` 底层基于位向量（64 个常量以内仅占一个 `long`），`EnumMap` 底层基于按 `ordinal()` 直接索引的定长数组，内存紧凑且常规读写均为 `O(1)`。

### 常量特定类体与策略分发

让 `enum` 实现策略接口，并为每个常量编写独立的类体覆盖（Constant-Specific Class Body），即可将策略标识与具体算法绑定在同一个声明里，避免在调用方堆叠 `if-else` 或 `switch`：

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

输出：

```text
lookup pct10 : TEN_PERCENT
quotes       : {NONE=4000, TEN_PERCENT=3600, FLAT_500=3500}
```

## 密封类型（`sealed`）与穷尽模式匹配

在 `sealed` 之前，Java 对继承的控制只有“完全开放”与 `final`“完全封闭”两个极端。如果领域模型只允许有限种结果类型，且每种结果携带各自不同的字段（例如支付成功带流水号、退款带原因、失败带错误码与重试标记），单靠 `enum` 无法为每个变体附加异构数据，普通接口又无法阻止外部随意扩展新实现。JDK 17 通过 JEP 409 正式引入的密封类与密封接口补齐了这一建模能力。

### `permits` 许可清单与子类型修饰约束

受控继承层次在声明与归属上受编译期规则约束：

1. **显式许可清单**：在类或接口上使用 `sealed` 修饰，并通过 `permits` 列出全部允许直接继承或实现它的子类型。当所有直接子类型都定义在**同一个源文件**内（包括嵌套类型或同文件辅助类）时，可以省略 `permits` 子句由编译器自动推断。
2. **模块与包归属限制**：所有被许可的直接子类型必须与密封父类位于**同一个模块**；在未命名模块（传统 classpath）下，则必须位于**同一个包**中。
3. **子类型继承延续声明**：每个被许可的直接子类必须在 `final`、`sealed`、`non-sealed` 中三选一（被许可的子接口只能在 `sealed` 与 `non-sealed` 中二选一）：
   - `final`：终止该分支的继承。`record` 隐式为 `final`；不含常量特定类体的 `enum` 隐式为 `final`，包含常量特定类体的 `enum` 隐式为 `sealed`；
   - `sealed`：继续向下限定更细粒度的许可子类型；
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

### 配合 JDK 21 `switch` 实现穷尽模式匹配

将 `sealed` 层次与 `record`（见 [面向对象与 Record](04-oop-classes-and-objects.md)）、JDK 21 正式定型的 `switch` 模式匹配（JEP 441）及记录模式（JEP 440）组合后，编译器在编译期就能确认该抽象类型的所有合法形态：

- **编译期穷尽检查（Exhaustiveness）**：当 `switch` 表达式覆盖了 `permits` 列表中的全部直接子类型时，不需要补写 `default` 分支。如果在其中放一个兜底的 `default`，日后在 `permits` 中新增结果类型时，遗漏的分支就会被 `default` 悄悄吞掉；省去 `default` 才能让编译器在每一个分发点立即报错提醒。
- **守卫条件与分支支配顺序**：带 `when` 守卫的窄条件分支必须排在同类型无守卫分支之前（例如 `case Paid(String id, long cents) when cents >= 100_00` 写在无条件的 `case Paid(String id, long cents)` 之前），否则前方的宽模式会支配后续分支，直接触发编译错误。
- **`case null` 显式判空**：穷尽所有许可子类型并不涵盖 `null` 值。如果上游接口可能返回 `null`，需显式写出 `case null -> ...`（或在进入 `switch` 前判空），否则运行时会抛出 `NullPointerException`（异常处理与友好空指针提示见 [异常体系与资源管理](06-exceptions-and-assertions.md)）。

```java title="SealedPatternDemo.java"
import java.util.List;

public class SealedPatternDemo {
    public sealed interface PaymentEvent permits Paid, Refunded, Failed {}

    public record Paid(String orderId, long cents) implements PaymentEvent {}
    public record Refunded(String orderId, long cents, String reason) implements PaymentEvent {}
    public record Failed(String orderId, int errorCode, boolean retryable) implements PaymentEvent {}

    static String route(PaymentEvent event) {
        // 覆盖全部 permits 子类型后不写 default；新增子类型时编译器会强制提示补全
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

输出：

```text
VIP_PAID: O-1 (15000)
PAID: O-2 (2500)
REFUND: O-2 -2500 [duplicate]
RETRY: O-3 code=503
DEAD_LETTER: O-4 code=400
IGNORE: null event
```

> 密封类型配合 `switch` 最大的工程收益在于编译期演进保护：避免为了图省事写 `default -> ...`，把缺失分支的问题留在编译阶段暴露；同时明确区分“未知子类型”与“`null` 输入”，按需加上 `case null`。

## 习题

??? question "习题 1：多接口 `default` 方法冲突裁决"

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

        输出：

        ```text
        B
        B/C
        Base
        ```

        各处触发的裁决规则如下：

        1. `SubAB` 同时实现 `A` 与 `B`，由于 `B extends A`，按**最具体接口优先**规则无需重写，直接采用 `B.label()` 返回 `"B"`；
        2. `SubBC` 实现的两个接口 `B` 与 `C` 无继承关系且都声明了 `default String label()`，属于冲突情形，必须显式重写并通过 `B.super.label()` 与 `C.super.label()` 指定调用目标。删除 `SubBC` 中的重写会导致**编译失败**（报错提示继承了不相关的默认方法）；
        3. `SubBaseBC` 继承了具体父类 `Base`，按**类优先**规则，`Base.label()` 直接胜过接口 `B` 与 `C` 的 `default` 方法，无需重写即可返回 `"Base"`。

??? question "习题 2：内部类引用滞留与 `effectively final` 排查"

    下方代码试图返回一个可统计调用次数的 `Runnable` 任务，但它存在两处问题：（1）无法通过编译；（2）即便修好编译错误，只要返回的 `Runnable` 被提交给长生命周期定时调度器，外围对象及其 `heavyBuffer` 也无法被回收。请说明两处原因并给出修复代码。

    ```java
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

        两处缺陷的成因如下：

        1. **编译失败原因**：匿名内部类以按值拷贝方式捕获外围方法局部变量 `hits`，要求变量为 `final` 或 `effectively final`。在 `run()` 中执行 `hits++` 改变了局部变量的值，违反该约束导致编译报错。
        2. **内存滞留原因**：非静态方法 `createTask` 中创建的匿名内部类会隐式持有外围实例引用 `LeakyFactory.this`（`this$0`）。尽管 `run()` 从未访问 `heavyBuffer`，但只要调度器还持有该 `Runnable`，整个 `LeakyFactory` 对象及其内部缓冲区就都无法被 GC 回收。

        修复方案是改用 `static` 静态嵌套类切断 `this$0` 引用，并用 `AtomicInteger` 承载可变计数：

        ```java title="Ex2InnerCapture.java"
        import java.util.concurrent.atomic.AtomicInteger;

        public class Ex2InnerCapture {
            private final byte[] heavyBuffer = new byte[1024];

            // 静态嵌套类不持有外围实例引用 this$0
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

        输出：

        ```text
        job #1
        job #2
        ```

??? question "习题 3：用 `sealed interface` 与 `record` 实现算术表达式求值器"

    使用 JDK 21 特性设计一个封闭的算术表达式类型层次：

    1. 定义 `sealed interface Expr permits Num, Add, Mul, Div`；
    2. 用四个 `record` 分别表示数值节点与加、乘、除节点；
    3. 编写递归方法 `double eval(Expr expr)`，利用穷尽 `switch` 表达式与记录模式解构完成求值（不写 `default` 分支），除数为 `0.0` 时抛出 `ArithmeticException`，测试计算 `(10 + 20) * 3 / 5`。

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

        输出：

        ```text
        result = 18.0
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — Chapter 9: Interfaces](https://docs.oracle.com/javase/specs/jls/se21/html/jls-9.html)
- [OpenJDK JEP 181: Nest-Based Access Control](https://openjdk.org/jeps/181)
- [OpenJDK JEP 409: Sealed Classes](https://openjdk.org/jeps/409)
- [OpenJDK JEP 441: Pattern Matching for switch](https://openjdk.org/jeps/441)
- [Java SE 21 API — `java.lang.Enum`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Enum.html)
