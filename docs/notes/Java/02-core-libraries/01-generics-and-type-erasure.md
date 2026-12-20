# 泛型与类型擦除

Java 泛型将集合与通用组件的类型检查前移至编译阶段，同时为兼容既有字节码而在运行期实施类型擦除。本文围绕泛型声明与多界限定、类型擦除与桥接方法、数组协变与泛型不变、通配符与 PECS 原则、通配符捕获，以及堆污染与擦除带来的语言限制展开。示例基于 JDK 21 LTS（语法与核心语义同样适用于 JDK 17+，个别示例调用了 JDK 21 新增的 `getFirst`）。

## 泛型类、接口与方法

在泛型引入之前，集合以 `Object` 存储元素，写入错误类型时编译不会报错，直到取出元素并手工强转时才抛出 `ClassCastException`。改用参数化类型（如 `List<String>`）后，类型约束直接前移到写入点，`names.get(0)` 返回的表达式也会由编译器直接视为 `String`，不再需要调用方手写强转。

类、接口、方法与 `record` 都可以声明自己的类型参数。

### 类型参数命名与声明方式

标准库中的类型参数习惯使用单个大写字母表达语义：

| 类型参数 | 常见语义 | 典型标准库示例 |
| :--- | :--- | :--- |
| `T` | 任意类型（Type） | `Optional<T>`、`Predicate<T>` |
| `E` | 集合元素（Element） | `List<E>`、`Set<E>` |
| `K` / `V` | 键与值（Key / Value） | `Map<K, V>` |
| `R` | 返回值类型（Return / Result） | `Function<T, R>` |
| `S` / `U` | 第二、第三类型参数 | `BiFunction<T, U, R>` |

声明与实例化泛型时，以下语法规则最常涉及：

- **菱形运算符 `<>`**：自 JDK 7 起，构造器右侧可根据左侧声明或调用上下文推断类型参数（如 `new ArrayList<>()`）；自 JDK 9 起，匿名内部类同样支持 `<>`。配合 JDK 10+ 的局部变量类型推断 `var` 时，右侧必须写出具体类型参数（如 `var list = new ArrayList<String>()`），省略类型参数会让 `new ArrayList<>()` 被推断为 `ArrayList<Object>`。
- **泛型方法**：方法级类型参数位于修饰符之后、返回值类型之前，例如 `public static <T> T firstOrNull(List<T> items)`。静态方法不归属任何实例，无法引用类声明上的类型参数 `T`，必须自行声明方法级类型参数。
- **多界限定（Multiple Bounds）**：通过 `extends` 同时约束一个基类和若干接口，语法为 `<T extends BaseClass & InterfaceA & InterfaceB>`。边界列表中最多只能出现一个类，且该类必须排在第一位，后面依次列出接口。

下面的示例组合了泛型接口、泛型 `record` 与多界限定泛型方法：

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

输出：

```text
pair   : Pair[key=timeoutMs, value=4]
maxInt : 95
maxDbl : 0.91
```

## 类型擦除、桥接方法与 `Signature` 属性

Java 泛型采用编译期**类型擦除（Type Erasure）**策略，既不像 C++ 模板那样为每组类型实参展开独立机器码，也不同于 C# 在运行期保留具体化（Reified）泛型类型。选择擦除是 JDK 5 引入泛型时为了保持二进制兼容，使旧版本编译出的字节码无需重编就能与新版泛型集合库协同运行。

### 编译期擦除规则

前端编译器 `javac` 在完成静态类型检查后，按以下规则将类型参数替换为原始类型（Raw Type）：

1. **无界类型参数 `<T>` 与无界通配符 `<?>`**：替换为 `java.lang.Object`。
2. **有界类型参数 `<T extends Bound>`**：替换为边界列表中的第一个类型。例如 `<T extends Number & Comparable<T>>` 擦除为 `Number`，在调用 `Comparable.compareTo` 的字节码位置由编译器补充 `checkcast` 指令。
3. **调用点自动插入转型**：读取泛型字段或调用返回 `T` 的方法时，编译器在调用点插入 `checkcast` 指令，省去源码中的显式强转。

因此在运行期，JVM 看到的 `List<String>` 与 `List<Integer>` 对应同一个 `java.util.List` 类对象：

```java
List<String> strings = new ArrayList<>();
List<Integer> ints = new ArrayList<>();
System.out.println(strings.getClass() == ints.getClass()); // true
```

### 桥接方法与多态分派

类型擦除会引发多态覆写的签名冲突：假设父类 `Box<T>` 定义了 `void set(T value)`，擦除后的字节码方法描述符为 `void set(Object)`；子类 `StringBox extends Box<String>` 覆写了 `void set(String value)`，其描述符为 `(Ljava/lang/String;)V`。在字节码层面，`(Ljava/lang/String;)V` 与 `(Ljava/lang/Object;)V` 属于重载而非覆写，直接分派会导致多态失效。

为了保持多态语义，`javac` 会自动在子类中合成一个带有 `ACC_BRIDGE | ACC_SYNTHETIC` 标志的**桥接方法（Bridge Method）** `void set(Object)`，在内部先执行 `checkcast` 将实参转为 `String`，再调用真正的 `void set(String)`：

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

输出：

```text
value: [jdk21]
set(String) bridge=false synthetic=false
set(Object) bridge=true synthetic=true
```

对编译产物 `BridgeMethodDemo$StringBox` 执行 `javap -c -p`，可以看到源码方法与编译器合成的桥接方法并存：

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

如果调用方绕过泛型检查使用原始类型 `Box raw = new StringBox(); raw.set(123);`，运行期会在桥接方法的 `checkcast java/lang/String` 处立即抛出 `ClassCastException`，阻止非法类型进入 `StringBox`。

### 字节码中的 `Signature` 属性

类型擦除擦掉的是堆实例上的类型实参以及方法描述符中的泛型参数，但类、父类、接口、字段和方法声明上的泛型签名并未丢失——编译器会将它们写入 class 文件的 `Signature` 属性（JVMS §4.7.9）。运行期反射调用 `Field.getGenericType()`、`Method.getGenericReturnType()` 或 `Class.getGenericSuperclass()` 时读取的正是这份元数据，这也是 JSON 序列化框架与依赖注入容器能够解析字段 `List<String>` 或泛型子类实参的基础。

## 数组协变与泛型不变

理解通配符之前，先区分类型系统的三种变型关系：**协变（Covariant）**、**逆变（Contravariant）**与**不变（Invariant）**。以 `Integer` 是 `Number` 的子类型为例：

- **数组是协变的**：`Integer[]` 是 `Number[]` 的子类型，允许直接赋值给 `Number[]`。
- **泛型是不变的**：`List<Integer>` 与 `List<Number>` 之间不存在子类型关系，既不能向上赋值，也不能向下赋值；需要灵活接收子类型或父类型集合时，必须借助通配符建立受控的协变或逆变视图。

```mermaid
flowchart TB
    subgraph ARR["数组：协变且具体化 (Reified)"]
        direction TB
        IA["Integer[]"] -->|"子类型 (编译允许赋值)"| NA["Number[]"]
    end

    subgraph GEN["泛型：不变且擦除 (Erased)"]
        direction TB
        IL["List of Integer"]
        NL["List of Number"]
        WL["List of ? extends Number"]
        WS["List of ? super Integer"]
        IL -.-|"不变 (无子类型关系)"| NL
        IL -->|"上界通配符协变"| WL
        NL -->|"上界通配符协变"| WL
        NL -->|"下界通配符逆变"| WS
        IL -->|"下界通配符逆变"| WS
    end
```

数组能够支持协变，是因为数组对象在运行期保留了真实的元素组件类型（具体化，参见 [流程控制与数组](../01-language-basics/02-control-flow-and-arrays.md)）。当代码把 `Double` 写入实际指向 `Integer[]` 的 `Number[]` 引用时，JVM 在 `aastore` 指令处就会检测到类型不匹配并抛出 `ArrayStoreException`。而泛型在运行期没有类型实参信息，如果允许 `List<Number> nums = ints; nums.add(3.14);`，非法写入会在运行期静默成功，直到后续某处按 `Integer` 读取时才抛出难以定位的 `ClassCastException`。因此 Java 将泛型设计为默认不变，把这类错误拦截在编译阶段。

| 对比维度 | 数组 `T[]` | 泛型集合 `List<T>` |
| :--- | :--- | :--- |
| 变型规则 | 协变（`Sub[]` 是 `Super[]` 的子类型） | 不变（`List<Sub>` 与 `List<Super>` 无父子关系） |
| 运行期类型保留 | 具体化（Reified），数组对象自身携带元素类型 | 类型擦除（Erased），实例不携带类型实参 |
| 错误发现时机 | 非法写入时在运行期抛出 `ArrayStoreException` | 编译期直接报错拦截 |
| 基本类型支持 | 支持（`int[]`、`double[]` 等连续内存） | 不支持直接作为类型实参，需使用包装类 `Integer` 等 |

下面的程序对比了数组协变的运行期拦截与泛型上界通配符的编译期安全读取：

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

        // 泛型不变：取消下面注释会直接触发编译错误 (incompatible types)
        List<Integer> intList = new ArrayList<>(List.of(1, 2, 3));
        // List<Number> numList = intList;

        // 借助上界通配符实现安全的协变读取
        List<? extends Number> readOnlyNums = intList;
        double sum = 0.0;
        for (Number n : readOnlyNums) {
            sum += n.doubleValue();
        }
        System.out.println("Wildcard sum        : " + sum);
    }
}
```

输出：

```text
Array runtime error : ArrayStoreException
Wildcard sum        : 6.0
```

## 通配符与 PECS 原则

泛型的不变性守住了类型安全，但也收窄了方法参数的接受范围——形参声明为 `List<Number>` 的求和方法无法直接接收 `List<Integer>` 或 `List<Double>`。Java 在调用点提供**使用点变型（Use-Site Variance）**通配符来恢复受控的通用性。

### 上界通配符 `? extends T`

`List<? extends Number>` 表示“元素类型为 `Number` 或其某个未知子类的列表”，可以接收 `List<Integer>`、`List<Double>` 或 `List<Number>`。

- **读取安全**：取出的元素必然是 `Number` 的实例，可按 `Number` 接收，适合只读取数值的求和方法。
- **写入受限**：编译器无法确定底层实际是 `List<Integer>` 还是 `List<Double>`，除 `null` 之外禁止调用 `add` 写入任何具体元素（包括 `Integer` 或 `Number`）。

> 上界通配符只限制将类型参数作为输入的方法调用（如 `add(E)`），并不会把集合变成不可变对象。`clear()`、`remove(int)` 这类不接收 `E` 的结构修改方法以及 `add(null)` 在 `List<? extends Number>` 上依然可以通过编译；运行期能否执行取决于具体集合实现（例如 `ArrayList` 会真正清空，而 `List.of(...)` 会抛出 `UnsupportedOperationException`）。

### 下界通配符 `? super T`

`List<? super Integer>` 表示“元素类型为 `Integer` 或其某个未知父类的列表”，可以接收 `List<Integer>`、`List<Number>` 或 `List<Object>`。

- **写入安全**：`Integer`（及其子类，若存在）满足所有合法底层容器的类型约束，可以安全调用 `add(Integer)`，适合向调用方提供的目标列表中追加整数的方法。
- **读取受限**：底层容器可能是 `List<Object>`，读出元素时编译器只能保证其类型为 `Object`。

### PECS 原则与 API 设计

Joshua Bloch 在 *Effective Java* 中将通配符选型归纳为 **PECS（Producer Extends, Consumer Super）**：

- 参数容器向外**生产（提供）**类型为 `T` 的元素时，声明为 `<? extends T>`；
- 参数容器向内**消费（接收）**类型为 `T` 的元素时，声明为 `<? super T>`；
- 同一个参数既要读取又要写入精确类型 `T` 时，不使用通配符，直接声明 `<T>`；
- 方法返回值一般不使用通配符，以免把通配符的读写约束扩散给所有调用方。

标准库中的 `Collections.copy` 与 `List.sort` 直观体现了这一原则：

```java
// src 仅负责生产 T，dest 仅负责消费 T
public static <T> void copy(List<? super T> dest, List<? extends T> src)

// Comparator 消费列表中的元素 E 来比较大小，因此接收 Comparator<? super E>
default void sort(Comparator<? super E> c)
```

下面的示例演示 PECS 在数据搬运与自定义比较器复用上的写法：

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

输出：

```text
sorted numbers : [10, 20, 30, 40]
reversed sink  : [40, 30, 20, 10]
```

## 无界通配符与通配符捕获

### `List<?>`、`List<Object>` 与原始类型 `List`

当方法只关心集合的结构操作（如检查长度、打印元素或交换位置）而不依赖元素具体类型时，应选用无界通配符 `List<?>`（等价于 `List<? extends Object>`），而非 `List<Object>` 或原始类型 `List`：

| 类型声明 | 能否接收 `List<String>` | 能否添加 `"abc"` | 编译期安全性 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| `List<Object>` | 否（泛型不变） | 可以 | 完全安全 | 容器本身用于存放异构 `Object` |
| `List<?>` | 是 | 不行（仅允许 `null`） | 完全安全 | 只读遍历或与元素类型无关的通用操作 |
| `List`（原始类型） | 是 | 可以（仅产生 unchecked 警告） | 不安全，破坏类型不变式 | 仅用于兼容 JDK 5 之前的遗留代码 |

### 通配符捕获

`List<?>` 中的 `?` 代表某个未知但确定的元素类型，因此直接写 `list.set(i, list.get(j))` 无法通过编译——`list.get(j)` 的静态类型是 `Object`，不能写回 `List<?>`。标准库 `Collections.swap` 采用的解法是引入私有泛型辅助方法，让编译器在调用辅助方法时把 `?` **捕获（Wildcard Capture）**为具体类型变量 `T`：

```java title="WildcardCaptureDemo.java"
import java.util.ArrayList;
import java.util.List;

public class WildcardCaptureDemo {
    public static void swap(List<?> list, int i, int j) {
        swapHelper(list, i, j);
    }

    // 将通配符 ? 捕获为具体类型变量 T，使读写基于同一类型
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

输出：

```text
after swap : [gamma, beta, alpha]
```

## 堆污染与类型擦除的语言限制

### 堆污染与 `@SafeVarargs`

当一个参数化类型的变量实际指向了不属于该参数化类型的对象时，称为**堆污染（Heap Pollution）**。常见诱因包括混用原始类型与泛型，以及将泛型与可变参数（`T...`）结合使用。

可变参数在底层通过数组传递，方法签名 `void collect(List<String>... lists)` 编译后会擦除为 `void collect(List[] lists)`。由于数组协变，方法体若将该数组赋给 `Object[]` 并覆盖其中的槽位，运行期数组元素类型只是 `List`，写入 `List<Integer>` 不会触发 `ArrayStoreException`，直到后续读取 `String` 时才抛出 `ClassCastException`：

```java title="HeapPollutionDemo.java"
import java.util.ArrayList;
import java.util.List;

public class HeapPollutionDemo {
    // 危险示例：可变参数数组经由 Object[] 被写入不兼容列表，引发堆污染
    @SuppressWarnings({"unchecked", "varargs"})
    static void dangerous(List<String>... stringLists) {
        Object[] array = stringLists;         // 数组协变，运行期类型为 List[]
        array[0] = List.of(42);               // List<Integer> 擦除后同样是 List，写入不报错
        String first = stringLists[0].get(0); // 编译器插入 checkcast String -> 运行期异常
        System.out.println(first);
    }

    // 仅从可变参数数组读取元素，不写入也不向外暴露数组引用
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

输出：

```text
merged   : [A, B, C]
polluted : ClassCastException - class java.lang.Integer cannot be cast to class java.lang.String (java.lang.Integer and java.lang.String are in module java.base of loader 'bootstrap')
```

只有同时满足两项条件——**不向可变参数数组中写入任何元素**，且**不把该数组引用暴露给外部代码**——才可以标注 `@SafeVarargs` 来抑制调用方的 unchecked 警告。为了防止子类覆写后破坏安全保证，`@SafeVarargs` 只能标注在 `static` 方法、`final` 实例方法、构造器以及 JDK 9 起支持的 `private` 实例方法上。

### 类型擦除带来的语法限制与替代方案

由于运行期缺失类型实参的具体化信息，Java 语法禁止以下操作，实际工程中通常采用右侧替代方案：

| 限制项 | 非法写法 | 禁用原因 | 工程替代方案 |
| :--- | :--- | :--- | :--- |
| 不能用基本类型作类型实参 | `List<int>` | 擦除为 `Object`，基本类型不继承 `Object` | 使用包装类 `List<Integer>`，或改用 `IntStream`、`int[]` |
| 不能直接实例化类型参数 | `new T()` | 擦除后变为 `new Object()`，无法确定目标构造器 | 传入工厂 `Supplier<T>` 或 `Class<T>` |
| 不能创建参数化类型数组 | `new List<String>[10]`、`new T[10]` | 数组需要运行期元素类型执行 `aastore` 检查，与擦除冲突 | 优先使用 `List<T>`；确需数组时传入 `IntFunction<T[]>`（如 `String[]::new`） |
| 不能对参数化类型做 `instanceof` | `obj instanceof List<String>` | 运行期无法验证泛型实参 | 使用无界通配符 `obj instanceof List<?>` |
| 不能在静态上下文引用类类型参数 | `static T instance;` | 静态成员归属类本身，不随具体实例化参数变化 | 改为方法级泛型参数 `static <E> E create(...)` |
| 不能捕获或继承泛型异常 | `class MyEx<T> extends Exception` / `catch (T e)` | 异常表按具体字节码类名匹配，擦除后无法区分 | 可在 `throws T` 中声明已限定的异常类型参数，不定义泛型异常类 |

> `new List<?>[10]` 语法上是合法的，因为无界通配符数组属于可具体化类型（Reifiable Type）；但业务代码中仍应优先选择 `List<List<T>>` 而非泛型数组。

下面的示例用 `Supplier<T>` 和 `IntFunction<T[]>` 分别替代 `new T()` 与 `new T[size]`：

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

输出：

```text
created : factory-created
array   : [java, 21, lts] (String[])
```

## 习题

??? question "习题 1：分析类型擦除引发的重载冲突与运行期元数据"

    观察下面两段代码并回答问题：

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

        1. **不能通过编译**。`List<String>` 与 `List<Integer>` 经过类型擦除后，两个方法的字节码签名都是 `handle(Ljava/util/List;)V`，在同一个类中构成重复签名（`name clash: both methods have same erasure`）。即使修改返回值类型，在 Java 源码层也不构成合法重载。
        2. **`new SubGeneric()` 可以在运行期解析出 `String`，而 `new ArrayList<String>()` 不能**：
           - `new ArrayList<String>()` 的父类声明是 `AbstractList<E>`（类型变量尚未绑定到具体类型），堆对象自身不保存 `<String>`；
           - `SubGeneric` 在**类定义层**明确继承了 `ArrayList<String>`，编译器会将 `Ljava/util/ArrayList<Ljava/lang/String;>;` 写入 `SubGeneric.class` 的 `Signature` 属性中，运行期可通过 `ParameterizedType` 读到实际类型参数 `String.class`。

        验证程序：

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

        输出：

        ```text
        ArrayList -> E
        SubGeneric -> class java.lang.String
        ```

??? question "习题 2：按 PECS 原则改进泛型过滤方法"

    现有如下方法签名，目标是从 `source` 中筛选满足 `predicate` 的元素，将其添加到 `target` 中并返回匹配的元素个数：

    ```java
    static <T> int filterInto(List<T> source, List<T> target, Predicate<T> predicate)
    ```

    1. 为什么该签名在传入 `List<Integer>` 作为 `source`、`List<Number>` 作为 `target`、`Predicate<Number>` 作为 `predicate` 时无法编译？
    2. 按 PECS 原则改进该方法签名并编写完整验证程序。

    ??? note "参考解答"

        1. 泛型默认不变。当 `source` 为 `List<Integer>` 时，若将 `T` 推断为 `Integer`，`target`（`List<Number>`）与 `predicate`（`Predicate<Number>`）都无法匹配 `List<Integer>` 和 `Predicate<Integer>`；若将 `T` 推断为 `Number`，`source` 又无法匹配 `List<Number>`。
        2. 按 PECS 原则划分各参数的数据流向：
           - `source` 只负责提供元素（Producer）→ `List<? extends T>`；
           - `target` 接收写入元素（Consumer）→ `List<? super T>`；
           - `predicate` 消费元素执行判定（Consumer）→ `Predicate<? super T>`。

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

        输出：

        ```text
        matched   : 3
        positives : [12, 7, 20]
        ```

??? question "习题 3：实现类型安全的异构容器 `TypedContext`"

    当需要在同一个配置容器中存放多种类型的值并避免外部强转时，可以把键参数化为 `Class<T>` 而非把整个容器参数化。请实现 `TypedContext`：

    1. 内部使用 `Map<Class<?>, Object>` 存储数据；
    2. 提供 `public <T> void put(Class<T> type, T instance)` 方法，拒绝 `null` 的 `type` 并使用 `type.cast(instance)` 防止原始类型调用导致的堆污染；
    3. 提供 `public <T> T get(Class<T> type)` 方法，返回精确的 `T` 类型实例（不存在时返回 `null`）；
    4. 演示存入 `String`、`Integer` 和自定义 `record` 并安全取出，同时说明该模式为何无法区分 `List<String>` 与 `List<Integer>`。

    ??? note "参考解答"

        以 `Class<T>` 作为类型令牌（Type Token），每个键值对都可以独立绑定自己的类型关系。写入与读取两端都调用 `type.cast(...)`，既能消除 unchecked 强转警告，又能在写入端挡住通过原始类型强塞非法值的堆污染。

        该模式的局限来自类型擦除：Java 不存在 `List<String>.class` 这样的类字面量（只有 `List.class`），因此基于 `Class<T>` 的异构容器无法区分同一原始类型的不同泛型实参。需要支持参数化类型键时，可改用通过匿名子类捕获 `Type` 的超类型令牌（Super Type Token）。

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

        输出：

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
