# Lambda、Stream 与 Optional

缓存里明明有书名，数据库日志里却多了一条查询。顺着调用栈找上去，只看到这一行 `cached.orElse(loadTitle())`。

Java 要先算出实参，再调用 `orElse`。即使 `cached` 里已经有值，`loadTitle()` 也已经执行完了。换成 `cached.orElseGet(this::loadTitle)`，缺值时才会查库。

## 函数式接口与方法引用

`this::loadTitle` 对应一个不接收参数、返回书名的方法。`orElseGet` 需要的正好是这样的 `Supplier`。写成 `() -> loadTitle()` 也能表达同一件事。

可以用作 Lambda 目标类型的接口称为函数式接口。判断时看它能否归结为一个抽象方法。默认方法、静态方法和与 `Object` 公有实例方法相符的方法不计入。加上 `@FunctionalInterface`，编译器就会替你检查这项约定。

### 常用的函数式接口

选接口时，先数一数要传几个参数，再看需要返回什么。

| 基础家族 | 抽象方法签名 | 核心语义 | 常见衍生与基本类型特化 |
| :--- | :--- | :--- | :--- |
| `Function<T, R>` | `R apply(T t)` | 输入 `T` 转换为 `R` | `BiFunction<T, U, R>`、`UnaryOperator<T>`、`BinaryOperator<T>`、`ToIntFunction<T>`、`IntFunction<R>` |
| `Predicate<T>` | `boolean test(T t)` | 判定条件真假 | `BiPredicate<T, U>`、`IntPredicate`（支持 `and` / `or` / `negate` 组合） |
| `Consumer<T>` | `void accept(T t)` | 消费数据产生副作用 | `BiConsumer<T, U>`、`IntConsumer`（支持 `andThen` 串联） |
| `Supplier<T>` | `T get()` | 延迟提供或构造值 | `IntSupplier`、`BooleanSupplier`、`LongSupplier` |

在高频数值计算循环或基本类型流中，优先使用 `IntPredicate`、`ToIntFunction`、`IntUnaryOperator` 等特化接口，避免 `int` 与 `Integer` 之间反复自动装箱拆箱。

### 四类方法引用

当 Lambda 体仅仅是直接转发参数调用一个已有方法或构造器时，可以改写为更紧凑的方法引用（`::`）。

| 种类 | 语法形式 | 等价 Lambda | 说明 |
| :--- | :--- | :--- | :--- |
| 静态方法引用 | `ClassName::staticMethod` | `x -> ClassName.staticMethod(x)` | 直接绑定类的静态方法 |
| 特定对象实例方法引用 | `instance::instanceMethod` | `x -> instance.instanceMethod(x)` | 接收者对象已固定 |
| 任意对象实例方法引用 | `ClassName::instanceMethod` | `(a, b) -> a.instanceMethod(b)` | Lambda 的第一个参数充当方法调用的接收者 `this` |
| 构造器与数组引用 | `ClassName::new` / `Type[]::new` | `x -> new ClassName(x)` / `n -> new Type[n]` | 按目标函数式接口参数列表自动匹配重载构造器 |

```java title="FunctionalInterfacesDemo.java"
import java.util.ArrayList;
import java.util.List;
import java.util.function.Function;
import java.util.function.Predicate;
import java.util.function.Supplier;

public class FunctionalInterfacesDemo {
    public static void main(String[] args) {
        // 1. 静态方法引用
        Function<String, Integer> parseInt = Integer::parseInt;
        // 2. 特定对象实例方法引用
        String prefix = "srv-";
        Predicate<String> hasPrefix = prefix::equalsIgnoreCase;
        // 3. 任意对象实例方法引用（第一个参数作为接收者）
        Function<String, String> trimAndUpper = ((Function<String, String>) String::trim)
            .andThen(String::toUpperCase);
        // 4. 构造器引用
        Supplier<List<String>> listFactory = ArrayList::new;

        List<String> items = listFactory.get();
        items.add(trimAndUpper.apply("  alpha  "));
        items.add(trimAndUpper.apply("  beta "));

        System.out.println("parsed   : " + parseInt.apply("2025"));
        System.out.println("prefixEq : " + hasPrefix.test("SRV-"));
        System.out.println("items    : " + items);
    }
}
```

**输出**

```text
parsed   : 2025
prefixEq : true
items    : [ALPHA, BETA]
```

## Lambda 的 `invokedynamic` 实现与变量捕获

一个常见误解是把 Lambda 当作匿名内部类的语法糖。实际上，两者在字节码生成、类加载开销与 `this` 绑定语义上完全不同。

| 对比维度 | 匿名内部类（`new Runnable() {}`） | Lambda 表达式（`() -> {}`） |
| :--- | :--- | :--- |
| 编译产物 | 为每个匿名类生成独立 `.class` 文件（`Outer$1.class`） | 不生成额外 `.class`，脱糖为宿主类的私有方法 `lambda$...` |
| 实例创建方式 | 每次执行都 `new` 一个新对象 | 通过 `invokedynamic` 引导 `LambdaMetafactory` 动态生成实现；**无捕获 Lambda 复用单例** |
| `this` 指向 | 指向匿名内部类实例本身 | 指向外围宿主类实例本身 |
| 支持目标类型 | 任意接口、抽象类、具体类 | 仅限单抽象方法的函数式接口 |

以如下代码为例。

```java
String prefix = "ID-";
Function<Integer, String> fmt = n -> prefix + n;
```

通过 `javap -c -p` 查看编译后的字节码，可以看到两个关键变化。

```text
  public static void main(java.lang.String[]);
    Code:
       0: ldc           #7                  // String ID-
       2: astore_1
       3: aload_1
       4: invokedynamic #9,  0              // InvokeDynamic #0:apply:(Ljava/lang/String;)Ljava/util/function/Function;
       9: astore_2
       ...

  private static java.lang.String lambda$main$0(java.lang.String, java.lang.Integer);
    Code:
       0: aload_0
       1: aload_1
       2: invokedynamic #38,  0             // InvokeDynamic #1:makeConcatWithConstants:(Ljava/lang/String;Ljava/lang/Integer;)Ljava/lang/String;
       7: areturn
```

首次执行到 `invokedynamic` 指令时，JVM 会调用字节码 `BootstrapMethods` 表中注册的 `LambdaMetafactory.metafactory`，在内存中按需生成函数式接口的实现类并链接到一个恒定调用点（`CallSite`）。

- **非捕获型 Lambda**（不引用外围局部变量或实例字段）：直接缓存并复用同一个单例对象，后续重复调用零堆分配。
- **捕获型 Lambda**（如上例捕获了 `prefix`）：将捕获的变量作为实参传入动态工厂，每次执行捕获点分配一个轻量包装实例。

与匿名内部类一致，Lambda 捕获外围局部变量时要求该变量必须是 **`final` 或 `effectively final`（初始化后未再重新赋值）**。原因在于局部变量位于线程栈帧中，而 Lambda 对象可能脱离当前方法长期存活，JVM 只能按值拷贝到动态生成的实现中。若允许原局部变量再次赋值，会导致栈值与捕获副本不一致。

## Stream 惰性流水线与常用操作

`java.util.stream.Stream` 不是数据结构，也不存储元素。它是一条面向数据源（集合、数组、文件行、生成器）的**声明式计算流水线**，由三部分构成。

```mermaid
flowchart LR
    SRC["数据源: Collection / Array / Files.lines / IntStream.range"] -->|"创建流"| OP1["无状态中间操作: filter / map / flatMap"]
    OP1 -->|"逐元素垂直融合"| OP2["有状态中间操作: distinct / sorted / limit"]
    OP2 -->|"触发求值"| TERM["终端操作: toList / collect / reduce / findFirst"]
```

### 惰性求值、垂直融合与短路优化

Stream 的所有**中间操作（Intermediate Operations）**都是惰性的——调用 `filter`、`map` 等方法只会往流水线链表中追加一个阶段节点（`Stage`），并不会立刻遍历任何数据。直到遇到**终端操作（Terminal Operation）**时，整条流水线才真正开始求值。

更重要的是，对于连续的无状态中间操作，Stream 并非“先把全部元素 `filter` 完生成临时列表，再全部 `map` 生成第二个临时列表”，而是采用**垂直融合（Loop Fusion）**：取出一个元素后，一口气让它穿过 `filter` → `map` → 终端判断。一旦遇到**短路终端操作**（如 `findFirst`、`anyMatch`、`allMatch`、`noneMatch`）或短路中间操作（`limit`、`takeWhile`），流水线会立即停止拉取后续元素。

```java title="StreamLazinessDemo.java"
import java.util.List;
import java.util.Optional;

public class StreamLazinessDemo {
    public static void main(String[] args) {
        List<String> words = List.of("go", "rust", "java", "kotlin", "scala");

        Optional<String> firstLong = words.stream()
            .filter(w -> {
                System.out.println("filter : " + w);
                return w.length() >= 4;
            })
            .map(w -> {
                System.out.println("map    : " + w);
                return w.toUpperCase();
            })
            .findFirst(); // 找到第一个满足条件的元素 "rust" 即刻短路

        System.out.println("result : " + firstLong.orElse("NONE"));
    }
}
```

**输出**

```text
filter : go
filter : rust
map    : rust
result : RUST
```

可以看到 `"java"`、`"kotlin"`、`"scala"` 根本没有进入 `filter`，`"go"` 未通过 `filter` 也没有进入 `map`。另外需注意：**同一个 `Stream` 实例只能被终端操作消费一次**，再次操作会抛出 `IllegalStateException: stream has already been operated upon or closed`。

### 中间操作与终端操作分类速查

| 分类 | 代表方法 | 核心行为与边界 |
| :--- | :--- | :--- |
| 无状态中间操作 | `filter`、`map`、`flatMap`、`mapMulti`（JDK 16+）、`peek` | 单个元素处理互不依赖；`peek` 仅建议用于调试观测，勿依赖其副作用驱动业务 |
| 有状态中间操作 | `distinct`、`sorted`、`limit`、`skip`、`takeWhile` / `dropWhile`（JDK 9+） | `sorted` 需缓冲全部元素排序；对无序流使用 `takeWhile` 语义不可预测，应仅用于有序流 |
| 终端收集与规约 | `toList()`（JDK 16+）、`collect`、`reduce`、`count`、`min`、`max` | `reduce` 的二元操作必须满足结合律（Associative） |
| 终端匹配与查找 | `anyMatch`、`allMatch`、`noneMatch`、`findFirst`、`findAny` | 均支持短路求值；空流上 `allMatch` / `noneMatch` 返回 `true`，`anyMatch` 返回 `false` |

### `Stream.toList()` 与 `Collectors.toList()` 的细微差异

`stream.toList()` 从 JDK 16 起可用，返回的列表不支持增删。`Collectors.toList()` 没有承诺列表一定可修改。

后面要继续 `add` 时，可以明确写 `collect(Collectors.toCollection(ArrayList::new))`。

| 写法 | 返回集合是否可变 | 是否允许 `null` 元素 | 说明 |
| :--- | :---: | :---: | :--- |
| `stream.toList()`（JDK 16+） | 不可变（修改抛 UOE） | 允许 | 推荐默认写法，简洁且避免额外包装拷贝 |
| `stream.collect(Collectors.toList())` | 可变（当前为 `ArrayList`，但契约不保证具体类） | 允许 | 需要后续修改列表时推荐显式 `Collectors.toCollection(ArrayList::new)` |
| `stream.collect(Collectors.toUnmodifiableList())` | 不可变 | 禁止（含 `null` 抛 NPE） | 严格禁止 `null` 且需不可变语义时使用 |

### 原始类型流避免装箱开销

对大量数字求和、求均值或生成区间序列时，应使用 `IntStream`、`LongStream`、`DoubleStream`（通过 `mapToInt`、`IntStream.range` 等进入），避免 `Stream<Integer>` 的频繁装箱与拆箱，并可直接调用 `sum()`、`average()`、`summaryStatistics()`。

```java title="PrimitiveStreamDemo.java"
import java.util.IntSummaryStatistics;
import java.util.stream.IntStream;

public class PrimitiveStreamDemo {
    public static void main(String[] args) {
        IntSummaryStatistics stats = IntStream.rangeClosed(1, 10)
            .filter(n -> n % 2 == 0)
            .summaryStatistics();

        System.out.println("count=" + stats.getCount()
            + ", sum=" + stats.getSum()
            + ", avg=" + stats.getAverage()
            + ", max=" + stats.getMax());
    }
}
```

**输出**

```text
count=5, sum=30, avg=6.0, max=10
```

## `Collectors` 分组、分区与下游收集器

`java.util.stream.Collectors` 提供了丰富的可组合规约器，用于替代手写多层嵌套 `Map` 聚合代码。

- **`toMap(keyMapper, valueMapper, mergeFunction)`**：双参数版本 `toMap(k, v)` 一旦遇到重复键会直接抛出 `IllegalStateException`，且当 `valueMapper` 返回 `null` 时（底层调用 `Map.merge`）会抛出 `NullPointerException`。生产代码中遇到可能重复的键必须传入第三个合并函数（如 `(a, b) -> b` 或 `Integer::sum`）。
- **`groupingBy(classifier, downstream)`**：按任意分类键分组，可嵌套下游收集器（`counting()`、`summingInt(...)`、`mapping(...)`、`filtering(...)`、`flatMapping(...)`、`collectingAndThen(...)`）实现多级统计。
- **`partitioningBy(predicate, downstream)`**：`groupingBy` 的布尔特化，返回 `Map<Boolean, ...>`，即使某一侧没有匹配元素，结果 Map 也始终包含 `true` 和 `false` 两个键。
- **`teeing(downstream1, downstream2, merger)`（JDK 12+）**：一次遍历同时将数据喂给两个下游收集器，最终把两个结果合并为一个值（例如单次扫描同时算出最小值和最大值，或同时统计总额和笔数）。

```java title="CollectorsAggregationDemo.java"
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.stream.Collectors;

public class CollectorsAggregationDemo {
    record Order(String id, String region, int amount, boolean paid) {}
    record Summary(long count, int totalAmount) {}

    public static void main(String[] args) {
        List<Order> orders = List.of(
            new Order("O1", "CN", 120, true),
            new Order("O2", "US", 300, true),
            new Order("O3", "CN", 80, false),
            new Order("O4", "CN", 250, true),
            new Order("O5", "EU", 150, true)
        );

        // 1. 按地区分组 + 下游过滤已支付订单并求和（TreeMap 保证键有序）
        Map<String, Integer> paidByRegion = orders.stream()
            .collect(Collectors.groupingBy(
                Order::region,
                TreeMap::new,
                Collectors.filtering(Order::paid, Collectors.summingInt(Order::amount))
            ));

        // 2. 按是否支付二分，下游提取订单 ID 列表
        Map<Boolean, List<String>> idsByPaid = orders.stream()
            .collect(Collectors.partitioningBy(
                Order::paid,
                Collectors.mapping(Order::id, Collectors.toList())
            ));

        // 3. JDK 12+ Collectors.teeing：单趟遍历同时统计笔数与总金额
        Summary paidSummary = orders.stream()
            .filter(Order::paid)
            .collect(Collectors.teeing(
                Collectors.counting(),
                Collectors.summingInt(Order::amount),
                Summary::new
            ));

        System.out.println("paidByRegion : " + paidByRegion);
        System.out.println("idsByPaid    : " + idsByPaid);
        System.out.println("paidSummary  : " + paidSummary);
    }
}
```

**输出**

```text
paidByRegion : {CN=370, EU=150, US=300}
idsByPaid    : {false=[O3], true=[O1, O2, O4, O5]}
paidSummary  : Summary[count=4, totalAmount=820]
```

注意上述 `Collectors.filtering(Order::paid, ...)` 放在 `groupingBy` 下游与在流前面先写 `.filter(Order::paid)` 的细微区别：前者会保留所有地区键（即便某地区全是未支付订单，也会保留键并映射为 `0`），后者会直接过滤掉没有已支付订单的地区。

## 并行流与 `ForkJoinPool` 陷阱

对集合调用 `parallelStream()` 或对现有流调用 `.parallel()` 后，Stream 底层会借助 `Spliterator` 将数据源递归拆分为多个子区间，提交给 JVM 全局共享的 **`ForkJoinPool.commonPool()`**（默认工作线程数为 `Runtime.getRuntime().availableProcessors() - 1`，调用线程本身也会参与工作窃取执行），最终合并子结果。

表面上看并行流只需加一个 `.parallel()`，但在服务端工程中误用容易引发严重故障，核心陷阱有四类。

1. **阻塞 I/O 拖垮全局公共池**：`ForkJoinPool.commonPool()` 被整个 JVM 进程内所有并行流以及未指定线程池的 `CompletableFuture` 共享。若在并行流中执行数据库查询、HTTP 请求或文件阻塞读写，工作线程会迅速耗尽，导致毫不相干的业务模块发生饥饿与超时。I/O 密集型并发应使用独立业务线程池或 JDK 21 虚拟线程。
2. **数据源拆分效率决定加速上限**：数组、`ArrayList`、`IntStream.range` 支持 `O(1)` 均匀对半拆分（`SIZED | SUBSIZED`）。而 `LinkedList`、`BufferedReader.lines()`、`Stream.iterate` 无法随机定位中点，拆分退化为顺序遍历拷贝，并行后往往比串行更慢。
3. **共享可变状态引发数据竞争**：在并行流中执行 `List<Integer> out = new ArrayList<>(); stream.parallel().forEach(out::add);` 属于典型的非线程安全共享写，会导致元素丢失、`null` 占位或 `ArrayIndexOutOfBoundsException`。必须通过无副作用的 `collect(...)` 或 `toList()` 让各线程在独立容器中局部归约后再安全合并。
4. **计算量不足或强顺序操作抵消收益**：只有当 **元素数量 × 单元素纯 CPU 计算耗时**（通常估测大于数十万次操作）远高于任务拆分与线程切换开销，且流水线不含 `limit`、`findFirst` 等强顺序协调操作时，并行流才能带来正向加速。

| 评估维度 | 适合并行流 | 不适合并行流 |
| :--- | :--- | :--- |
| 任务性质 | 纯内存 CPU 密集型计算（数值矩阵、大规模文本解析） | 网络请求、数据库查询、锁竞争等阻塞操作 |
| 数据源结构 | 数组、`ArrayList`、`IntStream.range`、`HashMap` 桶 | `LinkedList`、`Stream.iterate`、I/O 字符流 |
| 合并操作 | `sum`、`max`、`min`、无副作用 `collect` | 修改共享外部集合、强依赖 `limit`/`forEachOrdered` |

## `Optional` 的几个常见用法

`Optional<T>` 在 JDK 8 引入，设计目标是**作为方法返回类型，显式告知调用方“结果可能缺失”**，迫使调用方在编译期正视空值分支，避免层层嵌套的 `if (x != null)` 与运行时 `NullPointerException`。

### 创建与组合消费 API

- **创建**：`Optional.of(value)`（`value` 为 `null` 立刻抛 NPE，用于快速暴露契约违背）、`Optional.ofNullable(value)`（允许 `null`，为空时返回 `Optional.empty()`）、`Optional.empty()`。
- **转换与过滤**：`map(Function)`（返回值自动再包装一层 `Optional`）、`flatMap(Function)`（映射函数本身返回 `Optional` 时避免出现 `Optional<Optional<U>>`）、`filter(Predicate)`。
- **JDK 9+ 增强**：`or(Supplier<Optional<T>>)` 提供备用 `Optional` 链；`ifPresentOrElse(Consumer, Runnable)` 同时处理有值与空值两个副作用分支；`stream()` 将 `Optional<T>` 转为 0 或 1 个元素的 `Stream<T>`，配合 `flatMap(Optional::stream)` 可流畅过滤空值。
- **解包**：优先使用 `orElse(defaultVal)`、`orElseGet(Supplier)` 或 JDK 10+ 的 `orElseThrow()` / `orElseThrow(Supplier)`。避免直接调用语义模糊的无参 `get()`。

### `orElse` 与 `orElseGet` 的急切与惰性差异

这是 `Optional` 最容易被忽略的性能与副作用陷阱：`orElse(T other)` 是普通方法调用，**无论 `Optional` 是否有值，实参表达式都会先被求值**。而 `orElseGet(Supplier<? extends T> supplier)` 仅在 `Optional` 为空时才会调用 `supplier.get()`。当回退逻辑涉及创建对象、查数据库或发起远程调用时，必须使用 `orElseGet`。

```java title="OptionalUsageDemo.java"
import java.util.List;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicInteger;

public class OptionalUsageDemo {
    // 遵循规范：字段保存原始引用，仅在访问方法上返回 Optional
    record User(String name, String rawEmail) {
        Optional<String> email() {
            return Optional.ofNullable(rawEmail);
        }
    }

    static String computeFallback(String tag, AtomicInteger counter) {
        int calls = counter.incrementAndGet();
        System.out.println("computeFallback invoked (" + tag + "), call #" + calls);
        return "default@example.com";
    }

    public static void main(String[] args) {
        AtomicInteger counter = new AtomicInteger();
        Optional<String> present = Optional.of("alice@example.com");

        // orElse：即使 present 有值，computeFallback 仍会被求值
        String r1 = present.orElse(computeFallback("orElse", counter));
        // orElseGet：present 有值时不会触发 Lambda
        String r2 = present.orElseGet(() -> computeFallback("orElseGet", counter));

        System.out.println("r1=" + r1 + ", r2=" + r2 + ", fallbackCalls=" + counter.get());

        // JDK 9+ Optional.stream() 与 flatMap 联动，提取所有有效邮箱并标准化
        List<User> users = List.of(
            new User("Alice", "  Alice@Corp.com "),
            new User("Bob", null),
            new User("Carol", "carol@corp.com")
        );

        List<String> validEmails = users.stream()
            .map(User::email)
            .flatMap(Optional::stream)
            .map(String::trim)
            .map(String::toLowerCase)
            .toList();

        System.out.println("validEmails : " + validEmails);
    }
}
```

**输出**

```text
computeFallback invoked (orElse), call #1
r1=alice@example.com, r2=alice@example.com, fallbackCalls=1
validEmails : [alice@corp.com, carol@corp.com]
```

### 常见反模式与工程约束

| 反模式写法 | 问题原因 | 推荐写法 |
| :--- | :--- | :--- |
| 用作实体类或 DTO 字段 `private Optional<String> phone;` | `Optional` 未实现 `Serializable`，额外增加一层堆对象包装并干扰 ORM/JSON 序列化 | 字段保持普通引用类型（可加 `@Nullable`），在 getter 方法返回 `Optional.ofNullable(phone)` |
| 用作方法形参 `void find(Optional<String> keyword)` | 调用方被迫多写 `Optional.of(...)` / `Optional.empty()`，且仍可能传入 `null` | 提供方法重载或直接接收可空参数并明确文档契约 |
| 返回 `Optional<List<T>>` | 集合本身已能表示“空”，套一层 `Optional` 让调用方多一层判空 | 无数据时直接返回不可变空集合 `List.of()` |
| 先 `isPresent()` 再 `get()` | 退化为传统 `if (x != null)` 风格，未发挥组合优势 | 使用 `map` / `orElseGet` / `ifPresentOrElse` / `orElseThrow` |

## 注意事项

如果 `loadTitle()` 本身还会写日志，这两种写法连打印次数也不一样。给它加一个计数器，分别传入空的和有值的 `Optional`，就能直接验证。

Stream 也有类似的执行时机问题。`peek` 适合观察流经的元素，业务上一定要做的写入别放在这里。例如能直接算出长度时，`count()` 可能省略中间阶段。

## 习题

??? question "习题 1　推演 Stream 惰性短路与 `Optional.orElse` 执行次数"

    阅读下面代码，不借助 IDE 推演它的完整控制台输出，并说明原因。

    ```java title="Ex1Trace.java"
    import java.util.List;
    import java.util.Optional;

    public class Ex1Trace {
        static int fallback() {
            System.out.println("fallback()");
            return -1;
        }

        public static void main(String[] args) {
            List<Integer> nums = List.of(1, 2, 3, 4, 5);
            Optional<Integer> hit = nums.stream()
                .peek(n -> System.out.println("peek: " + n))
                .filter(n -> n % 2 == 0)
                .map(n -> n * 10)
                .findFirst();

            int a = hit.orElse(fallback());
            int b = hit.orElseGet(Ex1Trace::fallback);
            System.out.println("a=" + a + ", b=" + b);
        }
    }
    ```

    ??? note "参考解答"

        **输出**

        ```text
        peek: 1
        peek: 2
        fallback()
        a=20, b=20
        ```

        逐行分析。

        1. `nums.stream()` 在遇到终端操作 `findFirst()` 时才触发垂直拉取：元素 `1` 经过 `peek` 打印 `peek: 1`，未通过 `filter`。元素 `2` 经过 `peek` 打印 `peek: 2`，通过 `filter` 后映射为 `20`，立刻被 `findFirst()` 短路捕获，元素 `3`、`4`、`5` 不会进入流水线。
        2. 此时 `hit` 为 `Optional.of(20)`。
        3. 执行 `hit.orElse(fallback())` 时，Java 按值传递实参，必须先求值 `fallback()`，因此打印一次 `fallback()`，但返回值依然是 `hit` 中的 `20`。
        4. 执行 `hit.orElseGet(Ex1Trace::fallback)` 时，由于 `hit` 非空，惰性 `Supplier` 不会调用，直接返回 `20`。

??? question "习题 2　使用 `Collectors` 与 `teeing` 生成多维统计报表"

    给定交易记录 `record Tx(String category, int cents, boolean refund)`，使用 Stream API 与 `Collectors` 一次性完成两项统计。

    1. 按 `category` 分组，仅统计非退款（`!refund`）交易的金额总和，确保即便某分类下全部是退款交易，该分类键仍保留在结果中且金额为 `0`（使用 `TreeMap` 保持分类名升序）；
    2. 使用 `Collectors.teeing` 对全部交易单趟扫描，返回一个 `record Balance(int grossCents, int refundCents)`，分别汇总正常交易总额与退款总额。

    ??? note "参考解答"

        ```java title="Ex2TxReport.java"
        import java.util.List;
        import java.util.Map;
        import java.util.TreeMap;
        import java.util.stream.Collectors;

        public class Ex2TxReport {
            record Tx(String category, int cents, boolean refund) {}
            record Balance(int grossCents, int refundCents) {}

            public static void main(String[] args) {
                List<Tx> txs = List.of(
                    new Tx("book", 4500, false),
                    new Tx("book", 1200, true),
                    new Tx("food", 2800, false),
                    new Tx("food", 1600, false),
                    new Tx("gift", 3000, true)
                );

                // filtering 置于 groupingBy 下游，保留全退款分类 "gift" -> 0
                Map<String, Integer> netByCategory = txs.stream()
                    .collect(Collectors.groupingBy(
                        Tx::category,
                        TreeMap::new,
                        Collectors.filtering(tx -> !tx.refund(), Collectors.summingInt(Tx::cents))
                    ));

                Balance balance = txs.stream()
                    .collect(Collectors.teeing(
                        Collectors.filtering(tx -> !tx.refund(), Collectors.summingInt(Tx::cents)),
                        Collectors.filtering(Tx::refund, Collectors.summingInt(Tx::cents)),
                        Balance::new
                    ));

                System.out.println("byCategory : " + netByCategory);
                System.out.println("balance    : " + balance);
            }
        }
        ```

        **输出**

        ```text
        byCategory : {book=4500, food=4400, gift=0}
        balance    : Balance[grossCents=8900, refundCents=4200]
        ```

??? question "习题 3　修复并行流共享状态与 `toMap` 重复键缺陷"

    下面这段代码试图在并行流中汇总商品销量，但隐藏了两个严重缺陷。

    ```java
    List<String> skus = List.of("A", "B", "A", "C", "B", "A");
    List<String> upper = new ArrayList<>();
    skus.parallelStream().forEach(s -> upper.add(s.toLowerCase())); // 缺陷 1
    Map<String, Integer> counts = skus.stream()
        .collect(Collectors.toMap(s -> s, s -> 1));                 // 缺陷 2
    ```

    1. 指出两个缺陷分别会引发什么后果；
    2. 给出无副作用、线程安全且键有序的修正实现。

    ??? note "参考解答"

        1. **缺陷分析**：
           - **缺陷 1**：在 `parallelStream().forEach(...)` 中并发向非线程安全的 `ArrayList` 追加元素，属于共享可变状态竞态，会引发数据丢失、`null` 元素或 `ArrayIndexOutOfBoundsException`；
           - **缺陷 2**：两参数 `Collectors.toMap(keyMapper, valueMapper)` 在遇到重复键 `"A"` 时会直接抛出 `IllegalStateException: Duplicate key A`。
        2. **修正实现**：
           - 对转换列表改用无副作用的 `.map(...).toList()`（Stream 框架负责并行分片与安全合并）；
           - 对频次统计使用三参数 `Collectors.toMap(s -> s, s -> 1, Integer::sum, TreeMap::new)`（或 `groupingBy` + `counting`）。

        ```java title="Ex3SafeParallelCollect.java"
        import java.util.List;
        import java.util.Map;
        import java.util.TreeMap;
        import java.util.stream.Collectors;

        public class Ex3SafeParallelCollect {
            public static void main(String[] args) {
                List<String> skus = List.of("A", "B", "A", "C", "B", "A");

                // 无副作用并行映射与安全归约
                List<String> lower = skus.parallelStream()
                    .map(String::toLowerCase)
                    .toList();

                // 指定重复键合并函数 Integer::sum 与有序 Map 工厂
                Map<String, Integer> counts = skus.parallelStream()
                    .collect(Collectors.toMap(
                        s -> s,
                        s -> 1,
                        Integer::sum,
                        TreeMap::new
                    ));

                System.out.println("lower  : " + lower);
                System.out.println("counts : " + counts);
            }
        }
        ```

        **输出**

        ```text
        lower  : [a, b, a, c, b, a]
        counts : {A=3, B=2, C=1}
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — §15.27 Lambda Expressions](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.27)
- [Java SE 21 API — `java.util.stream` Package Summary](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/stream/package-summary.html)
- [Java SE 21 API — `java.util.stream.Collectors`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/stream/Collectors.html)
- [Java SE 21 API — `java.util.Optional`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Optional.html)
- [Java SE 21 API — `java.lang.invoke.LambdaMetafactory`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/invoke/LambdaMetafactory.html)
