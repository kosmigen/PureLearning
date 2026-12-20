# Lambda、Stream 与 Optional

从函数式接口与方法引用出发，本文梳理 Java Lambda 表达式的 `invokedynamic` 字节码实现与变量捕获、Stream 惰性流水线与 `Collectors` 组合规约、并行流在 `ForkJoinPool` 下的工程边界，以及 `Optional` 的空值表达方式。示例基于 JDK 21 LTS（`Stream.toList()` 自 JDK 16 引入，`Collectors.teeing` 自 JDK 12 引入）。

## 函数式接口与方法引用

可以作为 Lambda 表达式目标类型的接口称为**函数式接口（Functional Interface）**。编译器按唯一抽象方法（Single Abstract Method）判定：接口中的 `default` 方法、`static` 方法以及与 `java.lang.Object` 公有实例方法签名一致的方法均不计入抽象方法数量。在自定义接口上标注 `@FunctionalInterface` 可让编译器校验这一约束，防止后续演进无意加入第二个抽象方法。

### 核心函数式接口与基本类型特化

`java.util.function` 包按参数个数与返回语义划分出四个基础家族：

| 基础家族 | 抽象方法签名 | 语义 | 常见衍生与基本类型特化 |
| :--- | :--- | :--- | :--- |
| `Function<T, R>` | `R apply(T t)` | 输入 `T` 转换为 `R` | `BiFunction<T, U, R>`、`UnaryOperator<T>`、`BinaryOperator<T>`、`ToIntFunction<T>`、`IntFunction<R>` |
| `Predicate<T>` | `boolean test(T t)` | 判定条件真假 | `BiPredicate<T, U>`、`IntPredicate`（支持 `and` / `or` / `negate` 组合） |
| `Consumer<T>` | `void accept(T t)` | 消费数据产生副作用 | `BiConsumer<T, U>`、`IntConsumer`（支持 `andThen` 串联） |
| `Supplier<T>` | `T get()` | 延迟提供或构造值 | `IntSupplier`、`BooleanSupplier`、`LongSupplier` |

在高频数值循环或基本类型流处理中，应优先使用 `IntPredicate`、`ToIntFunction`、`IntUnaryOperator` 等基本类型特化接口，避免 `int` 与 `Integer` 之间反复自动装箱拆箱。

### 方法引用

当 Lambda 体只是将实参原样转发给已有方法或构造器时，可以改写为更紧凑的方法引用（`::`）：

| 种类 | 语法形式 | 等价 Lambda | 说明 |
| :--- | :--- | :--- | :--- |
| 静态方法引用 | `ClassName::staticMethod` | `x -> ClassName.staticMethod(x)` | 直接绑定类的静态方法 |
| 特定对象实例方法引用 | `instance::instanceMethod` | `x -> instance.instanceMethod(x)` | 方法调用的接收者对象已固定 |
| 任意对象实例方法引用 | `ClassName::instanceMethod` | `(a, b) -> a.instanceMethod(b)` | Lambda 的第一个参数充当方法调用的接收者 `this` |
| 构造器与数组引用 | `ClassName::new` / `Type[]::new` | `x -> new ClassName(x)` / `n -> new Type[n]` | 按目标函数式接口的参数列表自动匹配重载构造器 |

下面的示例依次演示这四种方法引用与函数组合：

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

输出：

```text
parsed   : 2025
prefixEq : true
items    : [ALPHA, BETA]
```

## Lambda 的 `invokedynamic` 实现与变量捕获

Lambda 并非匿名内部类的语法糖，两者在编译产物、实例创建方式与 `this` 绑定语义上均有不同：

| 对比维度 | 匿名内部类（`new Runnable() {}`） | Lambda 表达式（`() -> {}`） |
| :--- | :--- | :--- |
| 编译产物 | 为每个匿名类生成独立 `.class` 文件（如 `Outer$1.class`） | 不生成额外 `.class`，脱糖为宿主类的私有方法（如 `lambda$...`） |
| 实例创建方式 | 每次执行都 `new` 一个新对象 | 通过 `invokedynamic` 引导 `LambdaMetafactory` 动态生成实现；无捕获 Lambda 复用单例 |
| `this` 指向 | 指向匿名内部类实例本身 | 指向外围宿主类实例本身 |
| 支持目标类型 | 任意接口、抽象类、具体类 | 仅限单抽象方法的函数式接口 |

以如下捕获局部变量的 Lambda 为例：

```java
String prefix = "ID-";
Function<Integer, String> fmt = n -> prefix + n;
```

用 `javap -c -p` 检查编译后的字节码，可以看到调用点变为 `invokedynamic` 指令，而 Lambda 体被编入一个私有静态方法：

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

首次执行到 `invokedynamic` 指令时，JVM 会调用字节码 `BootstrapMethods` 表中注册的 `LambdaMetafactory.metafactory`，在内存中按需生成函数式接口的实现类并链接到调用点（`CallSite`）：

- **非捕获型 Lambda**（不引用外围局部变量或实例字段）：缓存并复用同一个单例实例，后续重复执行不产生额外堆分配。
- **捕获型 Lambda**（如上例捕获了 `prefix`）：将捕获的变量作为实参传入动态工厂，每次经过捕获点时分配一个轻量包装对象。

与匿名内部类一样，Lambda 捕获外围局部变量时要求该变量为 `final` 或 `effectively final`（初始化后未再重新赋值）。局部变量保存在线程栈帧中，而 Lambda 对象可能脱离当前方法继续存活，JVM 只能将变量值拷贝进动态生成的实现对象；禁止原变量再赋值，正是为了防止栈帧中的值与捕获副本出现分歧。

## Stream 惰性流水线与常用操作

`java.util.stream.Stream` 不是存储数据的容器，而是面向集合、数组、文件行或生成器等数据源的声明式计算流水线：

```mermaid
flowchart LR
    SRC["数据源: Collection / Array / Files.lines / IntStream.range"] -->|"创建流"| OP1["无状态中间操作: filter / map / flatMap"]
    OP1 -->|"逐元素垂直融合"| OP2["有状态中间操作: distinct / sorted / limit"]
    OP2 -->|"触发求值"| TERM["终端操作: toList / collect / reduce / findFirst"]
```

### 惰性求值、垂直融合与短路优化

Stream 的中间操作（Intermediate Operations）全部是惰性的：调用 `filter`、`map` 等方法只会在流水线链表中追加一个阶段节点（`Stage`），并不会立刻扫描数据源。只有遇到终端操作（Terminal Operation）时，整条流水线才会开始执行。

对于连续的无状态中间操作，Stream 不会每走一步就生成一份中间集合，而是采用**垂直融合（Loop Fusion）**：每次从数据源拉取一个元素，依次穿过 `filter` → `map` → 终端判定。遇到短路终端操作（`findFirst`、`anyMatch`、`allMatch`、`noneMatch`）或短路中间操作（`limit`、`takeWhile`）时，流水线会立即停止拉取剩余元素：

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
            .findFirst(); // 找到第一个满足条件的元素 "rust" 后立刻短路

        System.out.println("result : " + firstLong.orElse("NONE"));
    }
}
```

输出：

```text
filter : go
filter : rust
map    : rust
result : RUST
```

从输出可以看出，`"java"`、`"kotlin"` 与 `"scala"` 从未进入 `filter`，未通过筛选的 `"go"` 也没有进入 `map`。另外，同一个 `Stream` 实例只能被终端操作消费一次，重复消费会抛出 `IllegalStateException`。

> `peek` 只适合在调试阶段观察流经的元素，不应将业务必需的状态写入或持久化逻辑放进 `peek`。当数据源具有已知大小特性（`SIZED`）且流水线中间没有会改变元素数量的操作（如 `filter`）时，JDK 9+ 的 `count()` 会直接返回已知长度并跳过中间阶段，此时 `peek` 根本不会被调用。

### 中间操作与终端操作分类

| 分类 | 代表方法 | 行为与边界 |
| :--- | :--- | :--- |
| 无状态中间操作 | `filter`、`map`、`flatMap`、`mapMulti`（JDK 16+）、`peek` | 单个元素处理互不依赖；`peek` 仅用于调试观测，避免承载业务副作用 |
| 有状态中间操作 | `distinct`、`sorted`、`limit`、`skip`、`takeWhile` / `dropWhile`（JDK 9+） | `sorted` 需缓冲全部元素；对无序流使用 `takeWhile` 结果不可预测，应仅用于有序流 |
| 终端收集与规约 | `toList()`（JDK 16+）、`collect`、`reduce`、`count`、`min`、`max` | `reduce` 的二元操作必须满足结合律（Associative） |
| 终端匹配与查找 | `anyMatch`、`allMatch`、`noneMatch`、`findFirst`、`findAny` | 均支持短路求值；空流上 `allMatch` / `noneMatch` 返回 `true`，`anyMatch` 返回 `false` |

### `Stream.toList()` 与 `Collectors.toList()` 的差异

将流收集为列表时，JDK 16 引入的 `stream.toList()` 与传统 `Collectors.toList()`、`Collectors.toUnmodifiableList()` 在可变性与 `null` 约束上各不相同：

| 写法 | 返回列表是否可变 | 是否允许 `null` 元素 | 选型建议 |
| :--- | :--- | :--- | :--- |
| `stream.toList()`（JDK 16+） | 不可变（修改抛 UOE） | 允许 | 只读结果的默认首选，写法简洁且避免多余拷贝 |
| `stream.collect(Collectors.toList())` | 当前实现为 `ArrayList`，但规范不保证可变性 | 允许 | 后续需要 `add`/`remove` 时应显式写 `Collectors.toCollection(ArrayList::new)` |
| `stream.collect(Collectors.toUnmodifiableList())` | 不可变（修改抛 UOE） | 禁止（含 `null` 抛 NPE） | 需要同时保证不可变与非空元素约束时使用 |

### 原始类型流

对大量数值执行求和、均值统计或区间生成时，应优先使用 `IntStream`、`LongStream` 与 `DoubleStream`（通过 `mapToInt`、`IntStream.range` 等方式进入），避免 `Stream<Integer>` 的装箱拆箱开销，并可直接调用 `sum()`、`average()` 与 `summaryStatistics()`：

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

输出：

```text
count=5, sum=30, avg=6.0, max=10
```

## `Collectors` 分组、分区与下游收集器

`java.util.stream.Collectors` 提供了一组可组合的规约器，用来替代多层嵌套的 `Map` 手工聚合代码：

- **`toMap(keyMapper, valueMapper, mergeFunction)`**：两参数版本 `toMap(k, v)` 遇到重复键会直接抛出 `IllegalStateException`，而且底层依赖 `Map.merge`，`valueMapper` 返回 `null` 时会抛出 `NullPointerException`。键可能重复时必须传入第三个合并函数（如 `(a, b) -> b` 或 `Integer::sum`）。
- **`groupingBy(classifier, downstream)`**：按分类函数分组，并可组合下游收集器（`counting()`、`summingInt(...)`、`mapping(...)`、`filtering(...)`、`flatMapping(...)`、`collectingAndThen(...)`）完成多级汇总。
- **`partitioningBy(predicate, downstream)`**：`groupingBy` 的布尔特化，返回 `Map<Boolean, ...>`，即使某一侧没有任何元素，结果中也始终保留 `true` 和 `false` 两个键。
- **`teeing(downstream1, downstream2, merger)`（JDK 12+）**：单次遍历中同时将数据送入两个下游收集器，最终合并两个结果（例如一次扫描同时求笔数与总额，或同时求最小值与最大值）。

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

        // 1. 按地区分组 + 下游过滤已支付订单并求和（TreeMap 保持键有序）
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

输出：

```text
paidByRegion : {CN=370, EU=150, US=300}
idsByPaid    : {false=[O3], true=[O1, O2, O4, O5]}
paidSummary  : Summary[count=4, totalAmount=820]
```

> 将 `Collectors.filtering(Order::paid, ...)` 放在 `groupingBy` 下游与在流上游直接写 `.filter(Order::paid)` 的行为不同：前者先按地区建桶再在桶内过滤，即便某地区全为未支付订单也会保留该地区键（汇总值为 `0`）；后者会在分组前直接丢弃未支付订单，对应地区不会出现在结果 `Map` 中。

## 并行流与 `ForkJoinPool` 边界

调用 `parallelStream()` 或 `.parallel()` 后，Stream 框架会通过 `Spliterator` 将数据源递归拆分为若干子区间，提交给 JVM 全局共享的 `ForkJoinPool.commonPool()`（默认工作线程数为 `Runtime.getRuntime().availableProcessors() - 1`，调用线程本身也会参与工作窃取执行），最后合并各分段结果。

虽然开启并行只需增加一个方法调用，但在服务端场景下盲目使用往往适得其反，实际评估需要关注以下边界：

1. **阻塞 I/O 拖垮全局公共池**：`ForkJoinPool.commonPool()` 被整个进程内所有并行流以及未指定执行器的 `CompletableFuture` 共用。若在并行流中执行数据库查询、HTTP 请求或阻塞文件读写，公共池线程会被迅速占满，连累无关业务超时。阻塞 I/O 并发应交由独立业务线程池或 JDK 21 虚拟线程处理。
2. **数据源拆分效率决定加速上限**：数组、`ArrayList`、`IntStream.range` 支持 `O(1)` 均匀对半拆分（具备 `SIZED | SUBSIZED` 特性）；而 `LinkedList`、`BufferedReader.lines()`、`Stream.iterate` 无法按中点直接切分，拆分退化为顺序遍历拷贝，并行执行反而可能慢于串行。
3. **共享可变状态导致数据竞争**：在并行流中写 `List<Integer> out = new ArrayList<>(); stream.parallel().forEach(out::add);` 属于典型的非线程安全并发写入，会造成元素丢失、`null` 占位或 `ArrayIndexOutOfBoundsException`。归约结果必须交给无副作用的 `collect(...)` 或 `toList()`，由框架在各线程独立容器内局部归约后再安全合并。
4. **任务粒度与顺序协调抵消收益**：只有当元素数量乘以单元素纯 CPU 计算耗时远高于任务拆分与线程调度开销，且流水线不含 `limit`、`findFirst`、`forEachOrdered` 这类强顺序协调操作时，并行流才能带来稳定的吞吐提升。

| 评估维度 | 适合并行流 | 不适合并行流 |
| :--- | :--- | :--- |
| 任务性质 | 纯内存 CPU 密集型计算（数值矩阵、大批量解析） | 网络请求、数据库查询、锁竞争等阻塞操作 |
| 数据源结构 | 数组、`ArrayList`、`IntStream.range`、`HashMap` 桶 | `LinkedList`、`Stream.iterate`、I/O 字符流 |
| 合并操作 | `sum`、`max`、`min`、无副作用 `collect` | 修改共享外部集合、强依赖 `limit` / `forEachOrdered` |

## `Optional` 与空值语义表达

JDK 8 引入 `Optional<T>` 的定位很明确：**用作方法的返回类型，在签名层面显式表达“结果可能缺失”**，促使调用方在编译期处理空值分支，减少层层嵌套的判空语句和运行时 `NullPointerException`。

### 创建、链式转换与解包

- **创建**：`Optional.of(value)`（`value` 为 `null` 立刻抛出 NPE，适合快速暴露非空契约违背）、`Optional.ofNullable(value)`（允许 `null`，为空时返回 `Optional.empty()`）、`Optional.empty()`。
- **转换与过滤**：`map(Function)`（将返回值再包装为 `Optional`）、`flatMap(Function)`（映射函数本身已返回 `Optional` 时拍平嵌套，避免出现 `Optional<Optional<U>>`）、`filter(Predicate)`。
- **JDK 9+ 组合方法**：`or(Supplier<Optional<T>>)` 提供回退 `Optional` 链；`ifPresentOrElse(Consumer, Runnable)` 同时覆盖有值与空值两个副作用分支；`stream()` 将 `Optional<T>` 转为 0 或 1 个元素的 `Stream<T>`，与 `flatMap(Optional::stream)` 搭配可直接剔除空结果。
- **解包**：优先使用 `orElse(defaultVal)`、`orElseGet(Supplier)` 或 JDK 10+ 的 `orElseThrow()` / `orElseThrow(Supplier)`，避免语义含糊的无参 `get()`。

### `orElse` 与 `orElseGet` 的求值时机

`orElse(T other)` 是普通方法调用，Java 按值传递实参的规则决定了：**无论 `Optional` 中是否已有值，传入 `orElse` 的实参表达式都会先被求值**。如果回退表达式涉及数据库查询、远程请求、对象构造或写日志，采用 `orElse` 会在命中缓存时依然触发这些开销与副作用（包括多出一次日志或查询计数）。

相比之下，`orElseGet(Supplier<? extends T> supplier)` 接收一个延迟工厂，仅当 `Optional` 为空时才调用 `supplier.get()`。因此，回退值为常量或已算好的引用时用 `orElse`，涉及计算成本或副作用时应使用 `orElseGet`：

```java title="OptionalUsageDemo.java"
import java.util.List;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicInteger;

public class OptionalUsageDemo {
    // 字段保存原始引用，仅在访问方法上返回 Optional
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

输出：

```text
computeFallback invoked (orElse), call #1
r1=alice@example.com, r2=alice@example.com, fallbackCalls=1
validEmails : [alice@corp.com, carol@corp.com]
```

### 使用边界与反模式

| 反模式写法 | 问题原因 | 推荐写法 |
| :--- | :--- | :--- |
| 用作实体类或 DTO 字段 `private Optional<String> phone;` | `Optional` 未实现 `Serializable`，额外增加堆对象包装并干扰 ORM / JSON 序列化 | 字段保持普通引用类型（可配 `@Nullable`），在 getter 方法中返回 `Optional.ofNullable(phone)` |
| 用作方法形参 `void find(Optional<String> keyword)` | 调用方被迫多包一层 `Optional.of(...)` / `Optional.empty()`，且仍可能直接传入 `null` | 提供方法重载或直接接收可空参数并写明契约 |
| 返回 `Optional<List<T>>` | 空集合本身即可表达“无数据”，外层再包 `Optional` 会迫使调用方做双重判空 | 无结果时直接返回不可变空集合 `List.of()` |
| 先 `isPresent()` 再 `get()` | 退化为传统 `if (x != null)` 分支，未发挥组合式 API 的优势 | 改用 `map` / `orElseGet` / `ifPresentOrElse` / `orElseThrow` |

## 习题

??? question "习题 1：推演 Stream 惰性短路与 `Optional.orElse` 执行次数"

    阅读下面代码，在不运行程序的前提下推演完整控制台输出并解释每一步的执行原因：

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

        输出：

        ```text
        peek: 1
        peek: 2
        fallback()
        a=20, b=20
        ```

        逐行分析：

        1. `nums.stream()` 直到终端操作 `findFirst()` 才开始垂直拉取元素：元素 `1` 经 `peek` 打印 `peek: 1`，未通过 `filter`；元素 `2` 经 `peek` 打印 `peek: 2`，通过 `filter` 并映射为 `20`，立刻被 `findFirst()` 短路捕获，后续元素 `3`、`4`、`5` 不再进入流水线。
        2. 此时 `hit` 为 `Optional.of(20)`。
        3. 执行 `hit.orElse(fallback())` 时，Java 按值求值实参，会先调用一次 `fallback()` 并打印 `fallback()`，但方法返回值仍是 `hit` 中的 `20`。
        4. 执行 `hit.orElseGet(Ex1Trace::fallback)` 时，由于 `hit` 非空，惰性 `Supplier` 不会触发，直接返回 `20`。

??? question "习题 2：使用 `Collectors` 与 `teeing` 生成多维统计报表"

    给定交易记录 `record Tx(String category, int cents, boolean refund)`，使用 Stream API 与 `Collectors` 完成两项统计：

    1. 按 `category` 分组，仅累加非退款（`!refund`）交易金额；即便某分类下全是退款交易，结果中仍保留该分类键且金额为 `0`（使用 `TreeMap` 保持分类名升序）；
    2. 使用 `Collectors.teeing` 单趟扫描全部交易，返回 `record Balance(int grossCents, int refundCents)`，分别汇总正常交易总额与退款总额。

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

        输出：

        ```text
        byCategory : {book=4500, food=4400, gift=0}
        balance    : Balance[grossCents=8900, refundCents=4200]
        ```

??? question "习题 3：修复并行流共享状态与 `toMap` 重复键缺陷"

    下面这段代码试图在并行流中汇总商品销量，其中存在两处缺陷：

    ```java
    List<String> skus = List.of("A", "B", "A", "C", "B", "A");
    List<String> upper = new ArrayList<>();
    skus.parallelStream().forEach(s -> upper.add(s.toLowerCase())); // 缺陷 1
    Map<String, Integer> counts = skus.stream()
        .collect(Collectors.toMap(s -> s, s -> 1));                 // 缺陷 2
    ```

    1. 说明两处缺陷各自会引发什么运行期问题；
    2. 给出无副作用、线程安全且键有序的修正实现。

    ??? note "参考解答"

        1. **缺陷分析**：
           - **缺陷 1**：在 `parallelStream().forEach(...)` 中并发向非线程安全的 `ArrayList` 追加元素，属于共享可变状态竞态，可能引发元素丢失、`null` 占位或 `ArrayIndexOutOfBoundsException`；
           - **缺陷 2**：两参数 `Collectors.toMap(keyMapper, valueMapper)` 在遇到重复键 `"A"` 时会直接抛出 `IllegalStateException: Duplicate key A`。
        2. **修正实现**：
           - 列表映射改用无副作用的 `.map(...).toList()`，由 Stream 框架负责分片与安全合并；
           - 频次汇总使用四参数 `Collectors.toMap(s -> s, s -> 1, Integer::sum, TreeMap::new)`（或 `groupingBy` 配合 `counting`）。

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

        输出：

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
