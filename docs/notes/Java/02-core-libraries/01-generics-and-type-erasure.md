# 泛型与类型擦除

把 `Integer` 赋给 `Number` 没问题。把 `List<Integer>` 赋给 `List<Number>`，编译器却不允许。

假如这行赋值能通过，接下来就能往 `List<Number>` 里加一个 `Double`。原来那份整数列表里凭空多了一个小数，再取出来当作 `Integer` 用就会出错。

## 为什么需要泛型

老代码里的 `List` 可能同时装着整数和字符串。读出元素时要逐个强转，放错一个值，往往到取用时才发现。改成 `List<String>` 后，编译器能在写入处找到问题。

比如 `List<String> names` 中的 `names.get(0)`，在源码里就可以直接当字符串使用。

## 泛型类、接口与方法

类、接口和方法都能声明自己的类型参数，`record` 也可以带类型参数。

### 类型参数命名与声明语法

标准库里的类型参数常用单个大写字母。

| 类型参数 | 常见语义 | 典型标准库示例 |
| :--- | :--- | :--- |
| `T` | 任意类型（Type） | `Optional<T>`、`Predicate<T>` |
| `E` | 集合元素（Element） | `List<E>`、`Set<E>` |
| `K` / `V` | 键与值（Key / Value） | `Map<K, V>` |
| `R` | 返回值类型（Return / Result） | `Function<T, R>` |
| `S` / `U` | 第二、第三类型参数 | `BiFunction<T, U, R>` |

- **菱形运算符 `<>`**：自 JDK 7 起，构造器右侧可根据左侧声明或上下文自动推断类型参数（如 `new ArrayList<>()`）。自 JDK 9 起，匿名内部类也支持菱形运算符。配合 JDK 10+ 的 `var` 时，右侧必须写出具体类型参数（`var list = new ArrayList<String>()`），否则 `new ArrayList<>()` 会被推断为 `ArrayList<Object>`。
- **泛型方法**：方法级类型参数写在修饰符之后、返回值之前，例如 `public static <T> T firstOrNull(List<T> items)`。类的静态方法不能引用类级别的类型参数 `T`，必须自行声明方法级类型参数。
- **多界限定（Multiple Bounds）**：通过 `extends` 同时约束一个类和多个接口，语法为 `<T extends BaseClass & InterfaceA & InterfaceB>`。最多只能包含一个类，且该类必须放在边界列表的第一位，后面紧跟接口。

```java title="GenericDeclarationsDemo.java"
import java.util.List;

public class GenericDeclarationsDemo {
    // 泛型接口与泛型 record
    interface Converter<S, T> { T convert(S source); }
    record Pair<K, V>(K key, V value) {}

    // 多界限定的泛型方法：T 必须既是 Number 子类又可比较
    static <T extends Number & Comparable<T>> T maxOf(List<T> values) {
        T best = values.getFirst();
        for (int i = 1; i < values.size(); i++) {
            T current = values.get(i);
            if (current.compareTo(best) > 0) {
                best = current;
            }
        }
        return best;
    }

    public static void main(String[] args) {
        Converter<String, Integer> len = String::length;
        var entry = new Pair<>("timeoutMs", len.convert("3000"));
        System.out.println("pair   : " + entry);
        System.out.println("maxInt : " + maxOf(List.of(72, 95, 88)));
        System.out.println("maxDbl : " + maxOf(List.of(0.45, 0.91, 0.68)));
    }
}
```

**输出**

```text
pair   : Pair[key=timeoutMs, value=4]
maxInt : 95
maxDbl : 0.91
```

## 从字节码看类型擦除和桥接方法

Java 泛型采用**编译期类型擦除（Type Erasure）**策略，而不是像 C++ 模板那样为每个类型实参展开独立代码，也不同于 C# 在运行时保留具体化（Reified）泛型类型。选择擦除是为了在 JDK 5 引入泛型时，让已编译的旧字节码与新版集合库保持二进制兼容。

### 擦除规则

前端编译器 `javac` 在完成类型检查后，按以下规则将类型参数替换为原始类型（Raw Type）。

1. **无界类型参数 `<T>` 与无界通配符 `<?>`**：替换为 `java.lang.Object`。
2. **有界类型参数 `<T extends Bound>`**：替换为第一个边界类型。例如 `<T extends Number & Comparable<T>>` 会擦除为 `Number`，并在调用 `Comparable.compareTo` 的位置由编译器补充 `checkcast` 指令。
3. **调用点自动转型**：泛型返回或字段读取处由编译器自动插入 `checkcast` 指令，调用方源码无需手写强转。

这意味着在运行期，JVM 看到的 `List<String>` 与 `List<Integer>` 是完全相同的 `java.util.List` 类对象。

```java
List<String> strings = new ArrayList<>();
List<Integer> ints = new ArrayList<>();
System.out.println(strings.getClass() == ints.getClass()); // true
```

### 桥接方法（Bridge Method）

擦除机制会带来一个多态覆写难题：假设父类 `Box<T>` 声明了 `void set(T value)`，擦除后签名为 `void set(Object)`。

子类 `StringBox extends Box<String>` 覆写了 `void set(String value)`。在字节码层面，`(Ljava/lang/String;)V` 与 `(Ljava/lang/Object;)V` 属于不同签名——严格来说这是重载而非覆写，会导致多态分派失效。

为了维持多态语义，`javac` 会自动在子类中合成一个带有 `ACC_BRIDGE | ACC_SYNTHETIC` 标志的**桥接方法** `void set(Object)`，内部先执行 `checkcast` 将参数强转为 `String`，再委托给真正的 `void set(String)`。

```java title="BridgeMethodDemo.java"
import java.lang.reflect.Method;

public class BridgeMethodDemo {
    static class Box<T> {
        private T value;
        void set(T value) { this.value = value; }
        T get() { return value; }
    }

    static class StringBox extends Box<String> {
        @Override
        void set(String value) {
            super.set(value.trim());
        }
    }

    public static void main(String[] args) {
        Box<String> box = new StringBox();
        box.set("  jdk21  ");
        System.out.println("value: [" + box.get() + "]");

        // 通过反射观察编译器生成的桥接方法
        for (Method m : StringBox.class.getDeclaredMethods()) {
            if ("set".equals(m.getName())) {
                System.out.println(m.getName() + "(" + m.getParameterTypes()[0].getSimpleName() + ")"
                    + " bridge=" + m.isBridge() + " synthetic=" + m.isSynthetic());
            }
        }
    }
}
```

**输出**

```text
value: [jdk21]
set(String) bridge=false synthetic=false
set(Object) bridge=true synthetic=true
```

对 `BridgeMethodDemo$StringBox` 执行 `javap -c -p` 可以直接看到这两个方法。

```text
  void set(java.lang.String);
    Code:
       0: aload_0
       1: aload_1
       2: invokevirtual #7                  // Method java/lang/String.trim:()Ljava/lang/String;
       5: invokespecial #13                 // Method BridgeMethodDemo$Box.set:(Ljava/lang/Object;)V
       8: return

  void set(java.lang.Object);
    Code:
       0: aload_0
       1: aload_1
       2: checkcast     #8                  // class java/lang/String
       5: invokevirtual #17                 // Method set:(Ljava/lang/String;)V
       8: return
```

如果有人用原始类型引用 `Box raw = new StringBox(); raw.set(123);`，运行期会在桥接方法的第 2 条指令 `checkcast java/lang/String` 处立刻抛出 `ClassCastException`，防止非法类型溜进 `StringBox`。

### 擦除并不等于信息全部消失

泛型擦除之后，方法描述符里用的是擦除后的类型。类、字段或方法声明上的泛型信息还能通过 class 文件里的 `Signature` 属性保留。这也是反射能读出一个字段声明为 `List<String>` 的原因。

## 不变性与数组协变对比

理解通配符之前，必须先厘清子类型关系中的三个概念：**协变（Covariant）**、**逆变（Contravariant）**与**不变（Invariant）**。

假设 `Integer` 是 `Number` 的子类型（写作 `Integer <: Number`）。

- **数组是协变的**：`Integer[]` 是 `Number[]` 的子类型。
- **泛型是不变的**：`List<Integer>` 与 `List<Number>` 之间没有任何继承关系，既不能向上赋值，也不能向下赋值。

```mermaid
flowchart TB
    subgraph ARR["数组: 协变且具体化 (Reified)"]
        direction TB
        NA["Number[]"]
        IA["Integer[]"]
        IA -->|"子类型 (编译允许赋值)"| NA
    end

    subgraph GEN["泛型: 不变且擦除 (Erased)"]
        direction TB
        NL["List of Number"]
        IL["List of Integer"]
        WL["List of ? extends Number"]
        WS["List of ? super Integer"]
        IL -->|"无直接继承关系"| WL
        NL -->|"通过通配符建立协变"| WL
        NL -->|"通过通配符建立逆变"| WS
        IL -->|"满足下界"| WS
    end
```

为什么数组允许协变，而泛型坚持不变？数组在运行期保留元素真实类型（具体化，参见 [流程控制与数组](../01-language-basics/02-control-flow-and-arrays.md)），当代码把 `Double` 塞进一个实际指向 `Integer[]` 的 `Number[]` 引用时，JVM 会在数组写入指令 `aastore` 执行运行期检查并抛出 `ArrayStoreException`。而泛型在运行期被擦除，如果允许 `List<Number> nums = ints; nums.add(3.14);`，运行期往列表里放 `Double` 不会报错，直到后续某处从 `ints` 读取元素时才爆出难以定位的 `ClassCastException`。因此 Java 将泛型设计为**默认不变**，把错误拦在编译期。

| 对比维度 | 数组 `T[]` | 泛型集合 `List<T>` |
| :--- | :--- | :--- |
| 变型规则 | 协变（`Sub[]` 是 `Super[]` 的子类型） | 不变（`List<Sub>` 与 `List<Super>` 无父子关系） |
| 运行期类型保留 | 具体化（Reified），数组对象自身携带元素类型 | 类型擦除（Erased），实例不携带类型实参 |
| 错误发现时机 | 非法写入时在运行期抛出 `ArrayStoreException` | 在编译期直接报错拦截 |
| 基本类型支持 | 支持（`int[]`、`double[]` 等连续内存） | 不支持直接作为类型实参，需用包装类 `Integer` 等 |

```java title="VarianceComparisonDemo.java"
import java.util.ArrayList;
import java.util.List;

public class VarianceComparisonDemo {
    public static void main(String[] args) {
        // 数组协变：编译期允许 Integer[] 赋值给 Number[]
        Integer[] intArr = {1, 2, 3};
        Number[] numArr = intArr;
        try {
            numArr[0] = 3.14; // 运行期数组写入检查失败
        } catch (ArrayStoreException e) {
            System.out.println("Array runtime error : " + e.getClass().getSimpleName());
        }

        // 泛型不变：下面这行如果取消注释将无法通过编译
        List<Integer> intList = new ArrayList<>(List.of(1, 2, 3));
        // List<Number> numList = intList; // 编译错误: incompatible types

        // 借助上界通配符实现安全的只读协变视图
        List<? extends Number> readOnlyNums = intList;
        double sum = 0.0;
        for (Number n : readOnlyNums) {
            sum += n.doubleValue();
        }
        System.out.println("Wildcard sum        : " + sum);
    }
}
```

**输出**

```text
Array runtime error : ArrayStoreException
Wildcard sum        : 6.0
```

## 上界通配符、下界通配符与 PECS 原则

泛型的不变性保证了类型安全，但也限制了 API 的灵活性——一个参数签名为 `sum(List<Number>)` 的方法无法接收 `List<Integer>` 或 `List<Double>`。Java 使用**使用点变型（Use-Site Variance）**通配符来恢复受控的灵活性。

### 上界通配符 `? extends T`（协变只读）

`List<? extends Number>` 表示“元素类型是 `Number` 或其某个未知子类的列表”，它可以是 `List<Integer>`、`List<Double>` 或 `List<Number>`。

- **读取安全**：从中取出的元素至少是 `Number`，可以安全按 `Number` 接收。
- **写入受限**：编译器不知道底层到底是 `List<Integer>` 还是 `List<Double>`，因此除了字面量 `null` 之外，不允许向其 `add` 任何具体元素（包括 `Integer` 或 `Number`）。

### 下界通配符 `? super T`（逆变可写）

`List<? super Integer>` 表示“元素类型是 `Integer` 或其某个未知父类的列表”，它可以是 `List<Integer>`、`List<Number>` 或 `List<Object>`。

- **写入安全**：`Integer`（及其子类，若存在）满足所有可能的底层容器要求，可以安全 `add(Integer)`。
- **读取受限**：底层可能是 `List<Object>`，因此从中取出的元素在编译期只能保证是 `Object`。

### PECS 原则

Joshua Bloch 在 *Effective Java* 中将其归纳为 **PECS（Producer Extends, Consumer Super）**。

- 当参数容器**向外生产（提供）**类型为 `T` 的数据时，使用 `<? extends T>`；
- 当参数容器**向内消费（接收）**类型为 `T` 的数据时，使用 `<? super T>`；
- 如果同一个参数既要读取又要写入同类型 `T`，则不要使用通配符，直接使用精确类型 `<T>`；
- 方法的**返回值类型通常不应使用通配符**，否则会把通配符的读写限制强加给所有调用方。

标准库中的 `Collections.copy` 和 `List.sort` 是 PECS 的经典范例。

```java
// src 仅负责生产 T，dest 仅负责消费 T
public static <T> void copy(List<? super T> dest, List<? extends T> src)

// Comparator 消费列表中的元素 E 来做比较，因此接收 Comparator<? super E>
default void sort(Comparator<? super E> c)
```

下面用一个例子看 PECS 在数据搬运与自定义比较器上的应用。

```java title="PecsDemo.java"
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

public class PecsDemo {
    // src 生产 T，dest 消费 T，comparator 消费 T
    static <T> void copySorted(
            List<? extends T> src,
            List<? super T> dest,
            Comparator<? super T> comparator) {
        List<T> buffer = new ArrayList<>(src);
        buffer.sort(comparator);
        dest.addAll(buffer);
    }

    public static void main(String[] args) {
        List<Integer> integers = List.of(40, 10, 30, 20);
        Comparator<Number> byDoubleValue = Comparator.comparingDouble(Number::doubleValue);

        List<Number> numbers = new ArrayList<>();
        copySorted(integers, numbers, byDoubleValue);
        System.out.println("sorted numbers : " + numbers);

        List<Object> sink = new ArrayList<>();
        copySorted(integers, sink, byDoubleValue.reversed());
        System.out.println("reversed sink  : " + sink);
    }
}
```

**输出**

```text
sorted numbers : [10, 20, 30, 40]
reversed sink  : [40, 30, 20, 10]
```

## 无界通配符与类型捕获

### `List<?>`、`List<Object>` 与原始类型 `List` 的区别

当方法只关心集合的结构操作（如计算大小、清空、打印），不依赖具体元素类型时，应使用无界通配符 `List<?>`（等价于 `List<? extends Object>`），而非 `List<Object>` 或原始类型 `List`。

| 类型声明 | 能否接收 `List<String>` | 能否添加 `"abc"` | 编译期安全性 | 适用场景 |
| :--- | :---: | :---: | :--- | :--- |
| `List<Object>` | 否（泛型不变） | 可以 | 完全安全 | 容器本身就是用来存放异构 `Object` 的 |
| `List<?>` | 是 | 不行（仅允许 `null`） | 完全安全 | 只读遍历或与元素类型无关的通用操作 |
| `List`（原始类型） | 是 | 可以（仅报 unchecked 警告） | 不安全，破坏类型不变式 | 仅用于兼容 JDK 5 之前的遗留代码 |

### 通配符捕获（Wildcard Capture）

因为 `List<?>` 的每个 `?` 都代表某个未知但确定的类型，直接写 `list.set(i, list.get(j))` 无法通过编译（`list.get(j)` 返回 `Object`，不能写回 `List<?>`）。解决方式是引入一个私有的泛型辅助方法，让编译器在调用辅助方法时把未知的 `?` **捕获（Capture）**为确定的类型参数 `T`（标准库 `Collections.swap` 即采用此写法）。

```java title="WildcardCaptureDemo.java"
import java.util.ArrayList;
import java.util.List;

public class WildcardCaptureDemo {
    public static void swap(List<?> list, int i, int j) {
        swapHelper(list, i, j);
    }

    // 捕获通配符 ? 为具体类型变量 T，使读写基于同一类型
    private static <T> void swapHelper(List<T> list, int i, int j) {
        T tmp = list.get(i);
        list.set(i, list.get(j));
        list.set(j, tmp);
    }

    public static void main(String[] args) {
        List<String> names = new ArrayList<>(List.of("alpha", "beta", "gamma"));
        swap(names, 0, 2);
        System.out.println("after swap : " + names);
    }
}
```

**输出**

```text
after swap : [gamma, beta, alpha]
```

## 堆污染与泛型的类型系统限制

### 堆污染（Heap Pollution）与 `@SafeVarargs`

当一个参数化类型的变量指向了不属于该参数化类型的对象时，称为**堆污染**。常见诱因有两种：一是混用原始类型与泛型。二是将泛型与可变参数（`T...`）结合使用。

Java 的可变参数在底层由数组实现，方法签名 `void collect(List<String>... lists)` 在编译后变成 `void collect(List[] lists)`。由于数组是协变的，方法体如果把该数组赋值给 `Object[]` 并覆盖其中的元素，就会在不触发 `ArrayStoreException`（因为数组运行期元素类型只是擦除后的 `List[]`）的情况下污染原泛型数组，最终在读取时抛出 `ClassCastException`。

```java title="HeapPollutionDemo.java"
import java.util.ArrayList;
import java.util.List;

public class HeapPollutionDemo {
    // 危险示例：可变参数数组暴露给 Object[] 造成堆污染
    @SuppressWarnings({"unchecked", "varargs"})
    static void dangerous(List<String>... stringLists) {
        Object[] array = stringLists;        // 数组协变，运行期类型为 List[]
        array[0] = List.of(42);              // List<Integer> 擦除后也是 List，写入不报错
        String first = stringLists[0].get(0); // 编译器插入 checkcast String -> 运行期崩溃
        System.out.println(first);
    }

    // 仅从可变参数数组读取元素，不向数组写入也不向外暴露数组引用
    @SafeVarargs
    static <T> List<T> mergeAll(List<? extends T>... sources) {
        List<T> result = new ArrayList<>();
        for (List<? extends T> src : sources) {
            result.addAll(src);
        }
        return result;
    }

    public static void main(String[] args) {
        System.out.println("merged   : " + mergeAll(List.of("A", "B"), List.of("C")));
        try {
            dangerous(List.of("hello"));
        } catch (ClassCastException e) {
            System.out.println("polluted : " + e.getClass().getSimpleName() + " - " + e.getMessage());
        }
    }
}
```

**输出**

```text
merged   : [A, B, C]
polluted : ClassCastException - class java.lang.Integer cannot be cast to class java.lang.String (java.lang.Integer and java.lang.String are in module java.base of loader 'bootstrap')
```

只有当泛型可变参数方法满足两项安全条件——**不向可变参数数组中存入任何对象**，且**不把该数组引用暴露给外部不受信任的代码**——才允许使用 `@SafeVarargs` 抑制调用方的 unchecked 警告。同时 `@SafeVarargs` 只能标注在不能被子类覆写的方法上：`static` 方法、`final` 实例方法、构造器，以及 JDK 9 起允许的 `private` 实例方法。

### 类型擦除导致的六大限制与工程替代方案

由于运行期没有类型实参的具体化信息，Java 语法明确禁止以下操作。

| 限制项 | 非法写法 | 禁用原因 | 工程替代方案 |
| :--- | :--- | :--- | :--- |
| 不能用基本类型作类型实参 | `List<int>` | 擦除为 `Object`，基本类型不继承 `Object` | 使用包装类 `List<Integer>` 或基本类型流 `IntStream` / `int[]` |
| 不能直接实例化类型参数 | `new T()` | 擦除后变为 `new Object()`，无意义且构造器不可知 | 传入工厂 `Supplier<T>` 或 `Class<T>` |
| 不能创建参数化类型数组 | `new List<String>[10]`、`new T[10]` | 数组需要运行期元素类型做 `aastore` 检查，与擦除冲突 | 优先改用 `List<T>`；确需数组时传入 `IntFunction<T[]>`（如 `String[]::new`） |
| 不能对参数化类型做 `instanceof` | `obj instanceof List<String>` | 运行期无法验证泛型实参 | 使用无界通配符 `obj instanceof List<?>` |
| 不能在静态上下文引用类类型参数 | `static T instance;` | 静态成员归属于整个类，与某个具体实例化参数无关 | 改为方法级泛型参数 `static <E> E create(...)` |
| 不能捕获或继承泛型异常 | `class MyEx<T> extends Exception` / `catch (T e)` | 异常处理表按具体字节码类名匹配，擦除后无法区分 | 仅在 `throws T` 中声明已声明的类型参数，不定义泛型异常类 |

> `new List<?>[10]` 是合法的，因为无界通配符的数组属于可具体化类型（Reifiable Type），但实际开发中仍应优先用 `List<List<T>>` 替代泛型数组。

```java title="ErasureWorkaroundDemo.java"
import java.util.Arrays;
import java.util.List;
import java.util.function.IntFunction;
import java.util.function.Supplier;

public class ErasureWorkaroundDemo {
    static <T> T createDefault(Supplier<T> factory) {
        return factory.get();
    }

    // 替代 new T[size]：通过 IntFunction<T[]>（即 T[]::new）创建精确类型的运行期数组
    static <T> T[] toExactArray(List<T> list, IntFunction<T[]> arrayFactory) {
        T[] arr = arrayFactory.apply(list.size());
        for (int i = 0; i < list.size(); i++) {
            arr[i] = list.get(i);
        }
        return arr;
    }

    public static void main(String[] args) {
        StringBuilder sb = createDefault(StringBuilder::new).append("factory-created");
        String[] arr = toExactArray(List.of("java", "21", "lts"), String[]::new);
        System.out.println("created : " + sb);
        System.out.println("array   : " + Arrays.toString(arr) + " (" + arr.getClass().getSimpleName() + ")");
    }
}
```

**输出**

```text
created : factory-created
array   : [java, 21, lts] (String[])
```

## 注意事项

只需要求和的方法可以接收 `List<? extends Number>`。要把一批整数追加到调用方给的列表中，可以接收 `List<? super Integer>`。

上界通配符并不会把列表变成只读集合。即使不能随便往里面加数，`clear()` 仍然能通过编译，执行时能否清空取决于具体实现。

## 习题

??? question "习题 1　分析擦除引发的重载冲突与运行期类型行为"

    观察下面两段代码，回答问题。

    ```java
    // 片段 A
    class OverloadCase {
        void handle(List<String> items) {}
        void handle(List<Integer> items) {}
    }

    // 片段 B
    class SubGeneric extends java.util.ArrayList<String> {}
    ```

    1. 片段 A 能否通过编译？请结合类型擦除说明原因。
    2. 对 `new ArrayList<String>()` 与 `new SubGeneric()` 分别调用 `getClass().getGenericSuperclass()`，哪一个能在运行期解析出实参 `String`？原因是什么？

    ??? note "参考解答"

        1. **不能通过编译**。`List<String>` 与 `List<Integer>` 经过类型擦除后，两个方法的字节码签名都是 `handle(Ljava/util/List;)V`，在同一个类中构成了重复的方法签名（`name clash: both methods have same erasure`）。即使两个方法仅返回值不同，在 Java 源码层面也不构成合法重载。
        2. **`new SubGeneric()` 可以在运行期解析出 `String`，而 `new ArrayList<String>()` 不能**。
           - `new ArrayList<String>()` 的父类声明是 `AbstractList<E>`（类型变量未绑定为具体类型），而堆对象本身不保存 `<String>`；
           - `SubGeneric` 在**类定义层**明确继承了 `ArrayList<String>`，编译器会将 `Ljava/util/ArrayList<Ljava/lang/String;>;` 写入 `SubGeneric.class` 的 `Signature` 属性中，因此运行期可通过 `ParameterizedType` 读到实际类型参数 `String.class`。

        验证代码。

        ```java title="Ex1ErasureMetadata.java"
        import java.lang.reflect.ParameterizedType;
        import java.util.ArrayList;

        public class Ex1ErasureMetadata {
            static class SubGeneric extends ArrayList<String> {}

            static void inspect(Object obj) {
                if (obj.getClass().getGenericSuperclass() instanceof ParameterizedType pt) {
                    System.out.println(obj.getClass().getSimpleName() + " -> " + pt.getActualTypeArguments()[0]);
                }
            }

            public static void main(String[] args) {
                inspect(new ArrayList<String>());
                inspect(new SubGeneric());
            }
        }
        ```

        **输出**

        ```text
        ArrayList -> E
        SubGeneric -> class java.lang.String
        ```

??? question "习题 2　用 PECS 原则设计泛型聚合过滤方法"

    现有如下方法签名，需求是从 `source` 中筛选出满足 `predicate` 的元素，将其添加到 `target` 中，并返回满足条件的元素个数。

    ```java
    static <T> int filterInto(List<T> source, List<T> target, Predicate<T> predicate)
    ```

    1. 为什么该签名在传入 `List<Integer>` 作为 `source`、`List<Number>` 作为 `target`、`Predicate<Number>` 作为 `predicate` 时无法编译？
    2. 请按 PECS 原则改进该方法签名并编写完整验证程序。

    ??? note "参考解答"

        1. 因为泛型是不变的，当 `source` 为 `List<Integer>` 时，类型参数 `T` 推断为 `Integer`，而 `target`（`List<Number>`）与 `predicate`（`Predicate<Number>`）都无法匹配 `List<Integer>` 和 `Predicate<Integer>`。
        2. 按 PECS 原则分析角色：
           - `source` 只读提供元素（Producer）→ `List<? extends T>`；
           - `target` 接收写入元素（Consumer）→ `List<? super T>`；
           - `predicate` 接收元素做判定（Consumer）→ `Predicate<? super T>`。

        ```java title="Ex2PecsFilter.java"
        import java.util.ArrayList;
        import java.util.List;
        import java.util.function.Predicate;

        public class Ex2PecsFilter {
            static <T> int filterInto(
                    List<? extends T> source,
                    List<? super T> target,
                    Predicate<? super T> predicate) {
                int count = 0;
                for (T item : source) {
                    if (predicate.test(item)) {
                        target.add(item);
                        count++;
                    }
                }
                return count;
            }

            public static void main(String[] args) {
                List<Number> positives = new ArrayList<>();
                Predicate<Number> isPositive = n -> n.doubleValue() > 0;
                int matched = filterInto(List.of(-5, 0, 12, 7, -1, 20), positives, isPositive);
                System.out.println("matched   : " + matched);
                System.out.println("positives : " + positives);
            }
        }
        ```

        **输出**

        ```text
        matched   : 3
        positives : [12, 7, 20]
        ```

??? question "习题 3　实现类型安全的异构容器（Typesafe Heterogeneous Container）"

    当需要将不同类型的值存放在同一个配置容器中并避免外部强转时，可以把键参数化为 `Class<T>`，而不是把整个容器参数化。请实现一个 `TypedContext` 类。

    1. 内部使用 `Map<Class<?>, Object>` 存储数据；
    2. 提供 `public <T> void put(Class<T> type, T instance)` 方法，拒绝 `null` 的 `type` 并使用 `type.cast(instance)` 防止原始类型调用导致的堆污染；
    3. 提供 `public <T> T get(Class<T> type)` 方法，返回精确的 `T` 类型实例（不存在返回 `null`）；
    4. 演示存入 `String`、`Integer`、`Class<?>`（或自定义 `record`）并安全取出，同时说明该模式的局限性（为何无法区分 `List<String>` 与 `List<Integer>`）。

    ??? note "参考解答"

        通过将 `Class<T>` 作为类型令牌（Type Token），每个条目都可以拥有独立的类型关联。调用 `type.cast(...)` 会在运行期校验值的类型，既消除了 unchecked 强制转型警告，又能在写入端挡住原始类型强塞非法值的堆污染。

        局限性在于：由于类型擦除，Java 不存在 `List<String>.class` 这样的字面量（只有 `List.class`），因此基于 `Class<T>` 的异构容器不能直接区分同一原始类型的不同泛型实参。若需支持参数化类型键，需改用基于匿名子类捕获 `Type` 的超类型令牌（Super Type Token）。

        ```java title="Ex3TypedContext.java"
        import java.util.HashMap;
        import java.util.Map;
        import java.util.Objects;

        public class Ex3TypedContext {
            record AppConfig(String env, int port) {}

            static class TypedContext {
                private final Map<Class<?>, Object> store = new HashMap<>();

                public <T> void put(Class<T> type, T instance) {
                    Objects.requireNonNull(type, "type must not be null");
                    store.put(type, type.cast(instance));
                }

                public <T> T get(Class<T> type) {
                    Objects.requireNonNull(type, "type must not be null");
                    return type.cast(store.get(type));
                }
            }

            public static void main(String[] args) {
                TypedContext ctx = new TypedContext();
                ctx.put(String.class, "order-service");
                ctx.put(Integer.class, 8080);
                ctx.put(AppConfig.class, new AppConfig("prod", 8080));
                System.out.println("name : " + ctx.get(String.class));
                System.out.println("port : " + ctx.get(Integer.class));
                System.out.println("cfg  : " + ctx.get(AppConfig.class));
            }
        }
        ```

        **输出**

        ```text
        name : order-service
        port : 8080
        cfg  : AppConfig[env=prod, port=8080]
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — Chapter 4: Types, Values, and Variables（泛型与类型擦除）](https://docs.oracle.com/javase/specs/jls/se21/html/jls-4.html)
- [The Java Virtual Machine Specification, Java SE 21 Edition — §4.7.9 Signature Attribute](https://docs.oracle.com/javase/specs/jvms/se21/html/jvms-4.html#jvms-4.7.9)
- [Java SE 21 API — `java.util.Collections`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Collections.html)
- [Java SE 21 API — `java.lang.SafeVarargs`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/SafeVarargs.html)
- [Java SE 21 API — `java.lang.Class`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Class.html)
