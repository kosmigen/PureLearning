---
date: 2026-12-09
slug: a-detailed-explanation-of-generics-in-java
image: https://raw.githubusercontent.com/kosmigen/picgo-pictures/master/20261209172338780.jpg
show_toc: true
categories:
 - Java
 - 技术
 - 古法编程
---

# Java 中的「泛型」详解

梳理一下 Java 泛型的设计动机、核心语法、底层的类型擦除机制，以及通配符、PECS 原则和常见工程陷阱。

<!-- more -->

> **泛型（Generics）**：本质是**类型参数化**——在定义类、接口或方法时不预先绑定具体数据类型，而是通过类型参数占位，在使用时再传入实际类型。其核心目标有二：**提升代码复用性**，以及**将类型错误从运行期前移至编译期检测**。

## 一、为什么需要泛型？

在实际开发中，我们经常需要编写**逻辑相同、但承载数据类型不同**的通用组件（例如集合、统一响应体 `Result`、数据包装盒 `Box`）。

在 JDK 5 引入泛型之前，如果想让同一套容器代码适配所有类型，设计者只有两条路可走：要么为每种类型复制粘贴一份几乎相同的类（`StringBox`、`IntegerBox`），要么把内部字段与方法签名全部声明为 `Object`：

```java
// JDK 5 之前：只能将对外接口和字段类型写死为 Object
public class ObjectBox {
    private Object value;

    public void set(Object value) {
        this.value = value;
    }

    public Object get() {
        return value;
    }
}
```

这么写虽然复用了容器类，但具体使用时存在两个明显缺陷：

```java
// 业务上原本只打算用这个盒子存字符串
ObjectBox box = new ObjectBox();
box.set("hello");
box.set(100); // 误存入 Integer，但对 Object 而言完全合法，编译期不会报错

// 取出时必须手动向下转型
String item = (String) box.get(); // 运行期抛出 ClassCastException
```

1. **缺乏编译期类型安全**：编译器只知道容器里装的是 `Object`，无法拦截“本该存字符串却误存了整数”的错误，隐患会一直潜伏到运行时才爆发。
2. **强制类型转换冗余**：调用方每次读取都必须手动强转，代码繁琐且依赖人工记忆容器中到底存了什么类型。

> 注：如果业务本身就需要**在同一个容器实例中混装多种不同类型**（例如 `Map<String, Object>`），使用 `Object` 本就是合理选择；泛型针对的是“**容器类通用，但每个具体实例只存特定类型**”的场景。

引入泛型后，容器类不再把类型写死为 `Object`，而是改用类型参数 `<T>` 占位：

```java
public class Box<T> {
    private T value;

    public void set(T value) {
        this.value = value;
    }

    public T get() {
        return value;
    }
}

// 实例化时明确绑定为 String，契约交由编译器守护
Box<String> box = new Box<>();
box.set("hello");
// box.set(100); // 编译期直接报错

String item = box.get(); // 无需手动强转
```

这样一来，同一份 `Box<T>` 模板既能服务于所有类型（高复用），又能让编译器在编译期保证每个实例的类型边界（高安全）。

---

## 二、泛型的核心语法

Java 泛型可应用于**类、接口和方法**三种结构，并支持通过边界对类型参数施加约束。

### 1. 泛型类

在类名后声明一个或多个类型参数（如 `Box<T>`、`Pair<K, V>`），类的成员变量、方法参数及返回值均可使用这些参数：

```java
public class Box<T> {
    private T value;

    public void set(T value) {
        this.value = value;
    }

    public T get() {
        return value;
    }
}

public class Pair<K, V> {
    private final K key;
    private final V value;

    public Pair(K key, V value) {
        this.key = key;
        this.value = value;
    }
}

// JDK 7 起支持菱形操作符 <>，由上下文自动推断右侧类型参数
Box<String> stringBox = new Box<>();
stringBox.set("Java");
String value = stringBox.get();
```

子类继承泛型类时，既可以直接指定具体类型，也可以继续保留类型参数：

```java
public class StringBox extends Box<String> {}      // 固定为 String
public class TaggedBox<T> extends Box<T> {}        // 保留类型参数，交由实例化时确定
```

### 2. 泛型接口

泛型接口的定义与泛型类相同，实现类同样有两种处理方式：

```java
public interface Repository<T> {
    T findById(Long id);
}

// 方式一：实现类直接指定具体类型（常见于业务 DAO 层）
public class UserRepository implements Repository<User> {
    @Override
    public User findById(Long id) {
        return new User();
    }
}

// 方式二：实现类保留类型参数，延迟到实例化时确定
public class GenericRepository<T> implements Repository<T> {
    @Override
    public T findById(Long id) {
        return null;
    }
}
```

### 3. 泛型方法

泛型方法需要在**返回值类型之前**显式声明自身的类型参数列表 `<T>`，其作用域仅限该方法内部，与所在类是否为泛型类无关：

```java
public class ArrayUtils {
    // 静态方法无法访问类级别的类型参数，必须自行声明 <T>
    public static <T> T getFirst(T[] array) {
        if (array == null || array.length == 0) {
            return null;
        }
        return array[0];
    }
}

// 编译器根据实参自动推断 T 为 Integer
Integer first = ArrayUtils.getFirst(new Integer[]{1, 2, 3});

// 在链式调用或上下文不足导致推断失败时，可通过显式类型见证（Type Witness）手动指定
List<String> empty = Collections.<String>emptyList();
```

> **概念区分与避坑**：
> 
> 1. 泛型类 `Box<T>` 中的 `public T get()` 只是**使用了类类型参数的普通成员方法**，并非泛型方法；只有方法签名中独立声明了 `<...>` 的才属于泛型方法。
> 2. **警惕类型参数遮蔽（Shadowing）**：在 `Box<T>` 内部若定义 `public <T> void print(T item)`，方法声明的 `<T>` 会遮蔽类级别的 `T`，两者毫无关联。若方法确实需要独立类型参数，应改用不同名称（如 `<U>`）。

### 4. 有界类型参数（Bounded Type Parameters）

无界类型 `<T>` 仅能调用 `Object` 中定义的方法。若需在泛型代码内部调用特定父类或接口的方法，必须通过 `extends` 指定上界（无论上界是类还是接口，均统一使用 `extends` 关键字）。

> **注意**：类型参数声明**只支持上界（`extends`），不支持下界（`super`）**——不存在 `<T super Integer>` 这种语法，`super` 仅用于后文介绍的通配符。

* **单边界**：`<T extends Number>` 表示 `T` 必须是 `Number` 或其子类，从而可以在代码内部安全调用 `Number` 的方法：
  ```java
  public static <T Number extends> double add(T a, T b) {
      return a.doubleValue() + b.doubleValue();
  }
  ```

* **多重边界**：使用 `&` 连接多个边界。由于 Java 类仅支持单继承、接口支持多实现，规则为**最多只能有一个类，且类必须位于最前面，接口依次排列在后**：
  ```java
  public class NumberProcessor<T extends Number & Comparable<T> & Serializable> {
      public boolean isGreater(T a, T b) {
          // 可同时调用 Number、Comparable 与 Serializable 的特性
          return a.doubleValue() > 0 && a.compareTo(b) > 0;
      }
  }
  ```

* **依赖其他类型参数的边界**：上界本身也可以是另一个类型参数，用于表达多个参数之间的继承约束（注：当边界为类型参数时，不能再通过 `&` 追加其他接口）：
  ```java
  // 约束 U 必须是 T 或 T 的子类
  public static <T, U extends T> void addAll(List<T> dest, List<U> src) {
      for (U item : src) {
          dest.add(item);
      }
  }
  ```

* **递归类型边界（自限定）**：常用于约束类型支持与自身比较，典型形式为 `<T extends Comparable<T>>`（JDK 中的 `Enum<E extends Enum<E>>` 即采用该设计）。
  
  实际工程中更通用的写法是结合下界通配符（详见第四节）写作 `<T extends Comparable<? super T>>`——这样即便某个子类（如 `Dog`）本身没有直接实现 `Comparable<Dog>`，而是继承了父类 `Animal implements Comparable<Animal>` 的比较能力，也能被该方法接收：
  ```java
  public static <T extends Comparable<? super T>> T max(List<T> list) {
      if (list == null || list.isEmpty()) {
          throw new IllegalArgumentException("List must not be empty");
      }
      T result = list.get(0);
      for (T item : list) {
          if (item.compareTo(result) > 0) {
              result = item;
          }
      }
      return result;
  }
  ```

### 5. 常见类型参数命名约定

Java 语法对类型参数的标识符没有强制限制，但工程实践中普遍遵循单字母大写约定，以区分普通类名：

| 字母 | 英文全称 | 常见含义与场景 |
| :--- | :--- | :--- |
| `T` | Type | 通用 Java 类型 |
| `E` | Element | 集合元素类型，如 `List<E>`、`Set<E>` |
| `K` / `V` | Key / Value | 键值对类型，如 `Map<K, V>` |
| `N` | Number | 数值类型 |
| `R` | Result / Return | 方法或函数式接口的返回值，如 `Function<T, R>` |
| `?` | Wildcard | 通配符，表示未知类型 |

只要满足合法的 Java 类型标识符就可以使用，比如 `a`、`_c` 等。

---

## 三、类型擦除（Type Erasure）

Java 泛型采用的是**编译期类型擦除**方案（常被称为“伪泛型”）：泛型信息主要用于编译期静态检查，在生成的字节码中，具体的泛型参数会被擦除。

```java
List<String> strList = new ArrayList<>();
List<Integer> intList = new ArrayList<>();

// 输出 true：运行期两者对应的 Class 对象完全相同
System.out.println(strList.getClass() == intList.getClass());
```

### 1. 设计动因：向后兼容

泛型在 JDK 5 才被引入。为了保证二进制向后兼容（Binary Compatibility），使新版本泛型集合与海量既有的 JDK 1.4 非泛型代码及第三方类库无缝互通，Java 团队决定不修改 JVM 底层指令集，而是将泛型实现完全放在编译器（`javac`）层面完成。

### 2. 编译期的具体转换过程

`javac` 在处理泛型代码时按以下三个步骤执行：

1. **静态类型检查**：在擦除前核验所有赋值、传参与返回值的类型匹配关系。
2. **替换类型参数**：
    * 无界类型 `<T>` 替换为 `Object`。
    * 有界类型 `<T extends Number>` 替换为它的**第一个上界** `Number`（对于多边界 `<T extends Number & Comparable<T>>`，擦除为 `Number`，调用 `Comparable` 方法处补充类型转换）。
3. **插入类型转换指令**：在读取泛型值的调用点，自动在字节码中生成 `checkcast` 指令。

以下两段代码在编译后的字节码层面基本等价：

```java
// 源码
Box<String> box = new Box<>();
box.set("hello");
String s = box.get();

// 擦除后等价逻辑
Box box = new Box();
box.set("hello");
String s = (String) box.get();
```

### 3. 桥接方法（Bridge Method）

类型擦除在继承体系中会破坏方法重写的签名匹配。看下面的示例：

```java
class Node<T> {
    public void setData(T data) {}
}

class IntNode extends Node<Integer> {
    @Override
    public void setData(Integer data) {}
}
```

擦除后，父类方法变为 `setData(Object)`，而子类方法仍为 `setData(Integer)`。在字节码层面，参数列表不同意味着两者构成**重载（Overload）**而非**重写（Override）**，多态分发会失效。

为维持多态语义，编译器会在 `IntNode` 的字节码中自动合成一个**桥接方法**：

```java
// 编译器自动生成的桥接方法（可通过 javap -c 查看）
public void setData(Object data) {
    setData((Integer) data);
}
```

### 4. 类型擦除引发的 7 个主要限制

类型擦除带来两个直接后果：一是类型参数 T 会退化为 Object（或上界），二是 `Box<String>` 与 `Box<Integer>` 在底层共享同一个原始类，运行期的对象实例本身不携带尖括号里的类型信息。理解到这个，再理解类型擦除引发的限制便是顺水推舟。

#### （1）不支持基本数据类型

```java
// List<int> list = new ArrayList<>();    // 编译报错
List<Integer> list = new ArrayList<>();   // 必须使用包装类型
```

* **底层原因**：类型擦除后，泛型容器内部的字段和方法签名会退化为 `Object`（对象引用）。而 `int`、`double`、`boolean` 等 8 种原始类型不是 `Object` 的子类，在内存布局和字节码指令（如 `iload` 与 `aload`）上与引用类型完全不兼容。
* **代价与方案**：使用包装类会带来对象头内存占用与频繁自动装箱/拆箱开销。在高性能数值计算场景下，应改用原生数组（`int[]`）、JDK 原始类型流（`IntStream`、`LongStream`）或第三方原始类型集合库（如 Eclipse Collections、FastUtil）。远期 OpenJDK 的 **Project Valhalla** 正通过值类型与泛型特化在 JVM 层面根治该问题。

#### （2）无法直接实例化类型参数（`new T()`）

```java
public class Factory<T> {
    public T create() {
        // return new T(); // 编译报错：Type parameter 'T' cannot be instantiated directly
        return null;
    }
}
```

* **底层原因**：一方面，擦除后 `new T()` 会退化为 `new Object()`，完全违背语义；另一方面，编译器无法保证将来传入的实际类型 `T` 一定存在可访问的无参构造方法（比如 `Integer` 就没有无参构造）。
* **工程方案**：
    1. **传入 `Supplier<T>` 工厂函数（推荐）**：编译期强类型校验，无反射开销，也支持有参构造：
     ```java
     public static <T> T create(Supplier<T> factory) {
         return factory.get();
     }
     // 调用：User user = create(User::new);
     ```
    2. **传入 `Class<T>` 反射创建（框架常用）**：适用于通用 DAO、反序列化器或 Excel 解析器等需要同时读取类元数据的场景：
     ```java
     public static <T> T create(Class<T> clazz) throws ReflectiveOperationException {
         return clazz.getDeclaredConstructor().newInstance();
     }
     ```

#### （3）无法创建具体化的泛型数组（`new T[]` / `new List<String>[]`）

```java
// List<String>[] arr1 = new List<String>[10]; // 编译报错
// T[] arr2 = new T[10];                       // 编译报错
List<String>[] ref;                            // 允许声明引用（但极少使用）
List<?>[] wildcardArr = new List<?>[10];       // 允许：无界通配符是可具化类型
```

* **底层原因**：数组在运行期是**协变且具化**的（`new String[10]` 会在对象头中记录精确元素类型，写入非法对象时抛出 `ArrayStoreException`），而泛型在运行期发生**擦除**。若允许创建泛型数组，编译期与运行期两道防线会同时失效：
  ```java
  // 假设首行合法（实际编译报错）
  List<String>[] stringLists = new List<String>[1];
  Object[] objects = stringLists;   // 数组协变，赋值合法
  objects[0] = List.of(42);         // 擦除后数组元素类型仅为 List，运行期 ArrayStoreException 不会触发
  String s = stringLists[0].get(0); // 在无显式强转的代码处抛出 ClassCastException
  ```
* **工程方案**：
    1. **业务代码优先用集合嵌套**：使用 `List<List<String>>` 替代 `List<String>[]`。
    2. **底层容器开发模仿 `ArrayList<E>`**：内部直接维护 `Object[]`，仅在读取出口处强转为 `(E)` 并局部抑制警告：
     ```java
     transient Object[] elementData;

     @SuppressWarnings("unchecked")
     E elementData(int index) {
         return (E) elementData[index];
     }
     ```
    3. **确需返回真实类型数组时**：传入 `Class<T>` 并通过 `Array.newInstance` 在运行期动态构造精确数组：
     ```java
     @SuppressWarnings("unchecked")
     public static <T> T[] createArray(Class<T> componentType, int length) {
         return (T[]) Array.newInstance(componentType, length);
     }
     ```

#### （4）无法对参数化类型使用 `instanceof` 与 `.class` 字面量

```java
// if (obj instanceof List<String>) {}  // 编译报错
// Class<?> c1 = List<String>.class;    // 编译报错
// Class<?> c2 = T.class;               // 编译报错

if (obj instanceof List<?>) {           // 合法：仅判断是否为 List
    List<?> list = (List<?>) obj;
}
```

* **底层原因**：运行期所有参数化类型共享同一个原始 `Class` 对象（只有 `List.class`，不存在 `List<String>.class`），`instanceof` 字节码指令无法核验已被擦除的类型实参。
* **易混细节（强转 vs `instanceof`）**：虽然 `obj instanceof List<String>` 被禁止，但强制类型转换 `(List<String>) obj` 在语法上是**允许**的——不过编译器会给出 `unchecked cast` 警告，且字节码里依然只校验 `obj` 是否为 `List`，并不校验元素是否为 `String`，类型安全完全由开发者自行保证。

#### （5）静态成员禁止引用类级别的类型参数

```java
public class Singleton<T> {
    // private static T instance;            // 编译报错
    // public static T getInstance() { ... } // 编译报错

    // 合法：这是独立的静态泛型方法，这里的 <T> 与类上的 T 毫无关系
    public static <T> T identity(T value) {
        return value;
    }
}
```

* **底层原因**：`static` 变量和方法属于类本身，在类加载时即存在，被 `Singleton<String>`、`Singleton<Integer>` 等所有实例共享；而类级类型参数 `T` 只有在创建具体实例时才被确定。若允许静态字段引用类级 `T`，该字段根本无法确定自己究竟是 `String` 还是 `Integer`。
* **工程方案**：静态方法若需泛型能力，必须在方法签名中自行声明 `<T>`（建议改用与类级不同的字母如 `<E>`，避免阅读混淆）。

#### （6）异常体系的限制与 `throws T` 特例

```java
// 禁止 1：泛型类不能直接或间接继承 Throwable
// public class BizException<T> extends Exception {} // 编译报错

// 禁止 2：catch 子句不能捕获类型参数
public <T extends Exception> void handle() {
    try {
        // ...
    } catch (Exception e) { // 若写成 catch (T e) 会编译报错
        // ...
    }
}
```

* **底层原因**：JVM 异常处理机制在运行期依靠字节码的异常表（Exception Table）按精确的异常类匹配 `catch` 分支。擦除后 `BizException<String>` 与 `BizException<Integer>` 会坍缩为同一个类，JVM 无法区分应该进入哪个 `catch` 块。
* **合法特例（`throws T`）**：在方法声明的 `throws` 子句中使用类型参数是完全合法的。Lombok 的 `@SneakyThrows` 正是利用这一特性结合类型擦除，在编译期绕过受检异常（Checked Exception）检查：
  ```java
  @SuppressWarnings("unchecked")
  public static <E extends Throwable> void sneakyThrow(Throwable e) throws E {
      // E 的上界是 Throwable，擦除后 (E) e 等价于 (Throwable) e，运行期不会产生强转异常
      throw (E) e;
  }

  public void read() {
      // 调用处未指定 E，编译器将其推断为 RuntimeException，从而跳过受检异常的 try-catch 要求
      sneakyThrow(new IOException("disk error"));
  }
  ```

#### （7）擦除导致的签名冲突（方法重载与接口重复实现）

```java
public class ConflictDemo {
    // 冲突 1：方法重载冲突（编译报错：both methods have same erasure）
    public void handle(List<String> list) {}
    // public void handle(List<Integer> list) {}
}

// 冲突 2：同一类不能以不同类型实参多次实现同一个泛型接口（编译报错）
// class MultiComparable implements Comparable<String>, Comparable<Integer> {}
```

* **底层原因**：
    1. **重载冲突**：两个 `handle` 方法擦除后的字节码描述符完全一致，均为 `handle(Ljava/util/List;)V`，编译器无法在调用点区分目标方法。
    2. **接口多实现冲突**：擦除后 `Comparable<String>` 与 `Comparable<Integer>` 均退化为原始接口 `Comparable`，编译器无法在同一个类中生成两个签名完全相同的桥接方法 `compareTo(Object)`。
* **工程方案**：重载冲突直接通过语义化方法名区分（如 `handleStrings` / `handleIntegers`）；需要支持多种比较维度时，改用外部 `Comparator` 策略对象而非让类本身多实现 `Comparable`。

### 5. 类型擦除的边界：运行期获取泛型的两种方案

虽然类型擦除会移除局部变量与对象实例上的泛型参数，但**类的继承关系、成员变量声明以及方法签名**上的泛型元数据仍保留在 `.class` 文件的 **`Signature` 属性**中。

工程中若需在运行期感知目标类型（如 JSON 反序列化），通常按场景选择两种方案：

* **Type Token（传递 `Class<T>`）**：适用于单一非泛型实体（如 `User.class`），实现轻量直接：
  ```java
  public <T> T parseObject(String json, Class<T> clazz) { /* ... */ }
  ```
* **Super Type Token（匿名子类 + 反射读取 `Signature`）**：当目标包含嵌套泛型（如 `List<User>`、`Map<String, User>`）时，`List<User>.class` 并不合法。Jackson、Gson 和 Spring 等框架普遍采用**匿名子类继承抽象泛型类**的模式，使泛型实参写入子类的字节码 `Signature` 属性，再通过反射读取：

```java
import java.lang.reflect.ParameterizedType;
import java.lang.reflect.Type;
import java.util.List;

abstract class TypeReference<T> {
    private final Type type;

    protected TypeReference() {
        Type superClass = getClass().getGenericSuperclass();
        this.type = ((ParameterizedType) superClass).getActualTypeArguments()[0];
    }

    public Type getType() {
        return type;
    }
}

// 末尾的 {} 定义了匿名子类，使 List<String> 被写入该子类的字节码 Signature 属性
TypeReference<List<String>> ref = new TypeReference<List<String>>() {};
System.out.println(ref.getType()); // 输出：java.util.List<java.lang.String>
```

---

## 四、不变性、通配符与 PECS 原则

### 1. 泛型的不变性（Invariance）

尽管 `Integer` 是 `Number` 的子类，但 `List<Integer>` **不是** `List<Number>` 的子类型。

这一设计的必要性可通过反证说明：

```java
List<Integer> intList = new ArrayList<>();
// 假设以下赋值合法（实际编译报错）
List<Number> numList = intList;
numList.add(3.14);                // 对于 List<Number> 而言写入 Double 合法
Integer x = intList.get(0);       // 运行期出现 ClassCastException
```

* **数组是协变的（Covariant）**：`Integer[]` 是 `Number[]` 的子类型，运行期通过 `ArrayStoreException` 防护非法写入。
* **泛型是不变的（Invariant）**：`List<Integer>` 与 `List<Number>` 无继承关系，在编译期直接杜绝此类隐患。

### 2. 通配符（Wildcards）

为了在保持编译期类型安全的前提下恢复跨子类型的灵活性，Java 引入了通配符 `?`。

#### （1）上界通配符：`<? extends T>`（协变）

表示“某个未知的 `T` 或 `T` 的子类型”。

```java
public static double sum(List<? extends Number> list) {
    double total = 0;
    for (Number n : list) { // 安全读取：所有元素均满足 is-a Number
        total += n.doubleValue();
    }
    // list.add(1); // 编译报错：无法确定 list 的真实元素类型是 Integer 还是 Double
    return total;
}
```

结论：**支持安全读取（类型为 `T`），禁止写入非 `null` 元素。**

#### （2）下界通配符：`<? super T>`（逆变）

表示“某个未知的 `T` 或 `T` 的父类型”。

```java
public static void addIntegers(List<? super Integer> list) {
    list.add(1); // 安全写入：无论是 List<Integer>、List<Number> 还是 List<Object>，均兼容 Integer
    list.add(2);

    Object obj = list.get(0); // 读取时仅能保证公共父类为 Object
}
```

结论：**支持安全写入（`T` 及其子类），读取结果退化为 `Object`。**

#### （3）无界通配符：`<?>`

在读写行为上等价于 `<? extends Object>`，适用于仅依赖 `Object` 方法或与元素类型无关的操作（如 `size()`、`clear()`、`isEmpty()`）。

但两者在 Java 类型系统中并不完全相同：`List<?>` 是**可具化类型（Reifiable Type）**，可用于 `obj instanceof List<?>` 与 `new List<?>[10]`；而 `List<? extends Object>` 带有显式边界，并非可具化类型，在这些场景下会直接编译报错。

三类容易混淆的列表声明对比如下：

| 声明形式 | 能否接收 `List<String>` | 能否调用 `add("abc")` | 类型安全性 |
| :--- | :--- | :--- | :--- |
| `List`（原始类型） | 可以 | 可以（触发 unchecked 警告） | 低，绕过泛型静态检查 |
| `List<Object>` | **不可以** | 可以 | 高，仅接受精确的 `List<Object>` |
| `List<?>`（无界通配符） | **可以** | **不可以**（除 `null` 外） | 高，适用于只读或类型无关场景 |

### 3. PECS 原则

《Effective Java》总结了通配符的选用口诀——**PECS（Producer Extends, Consumer Super）**：

* **Producer（生产者）**：方法需要从集合中**读取**数据时，使用 `<? extends T>`。
* **Consumer（消费者）**：方法需要向集合中**写入**数据时，使用 `<? super T>`。
* **同时读写**：直接使用精确类型 `<T>`，不使用通配符。

JDK 标准库中的 `Collections.copy` 是典型示例：

```java
public static <T> void copy(List<? super T> dest, List<? extends T> src) {
    int srcSize = src.size();
    // ...
    for (int i = 0; i < srcSize; i++) {
        // src 负责产出数据（extends），dest 负责消费数据（super）
        dest.set(i, src.get(i));
    }
}
```

该签名允许将 `List<Integer>` 安全拷贝至 `List<Number>` 或 `List<Object>` 中。

### 4. 方法签名中 `<T>` 与 `<?>` 的选择

```java
void printA(List<?> list);
<T> void printB(List<T> list);
```

* 若类型参数在方法签名中**仅出现一次**，且方法体无需引用该类型名，优先使用 **`<?>`**，签名更简洁。
* 若需要**表达多个参数之间、或参数与返回值之间的类型约束**（如 `copy(dest, src)` 或 `T getFirst(List<T> list)`），必须使用 **`<T>`**。

### 5. 通配符捕获（Wildcard Capture）

某些只涉及内部元素移动的方法（如交换列表两个位置的元素），对外签名适合暴露为 `List<?>`，但方法体内无法直接调用 `list.set(...)`：

```java
public static void swap(List<?> list, int i, int j) {
    // list.set(i, list.get(j)); // 编译错误：无法对 List<?> 写入元素
    swapHelper(list, i, j);
}

// 通过私有泛型辅助方法将通配符 ? 捕获为确定的类型参数 T
private static <T> void swapHelper(List<T> list, int i, int j) {
    T temp = list.get(i);
    list.set(i, list.get(j));
    list.set(j, temp);
}
```

借助私有泛型辅助方法，编译器能够将 `?` 绑定为一次调用内一致的类型 `T`，从而在不破坏外部简洁 API 的前提下完成操作。`Collections.swap` 即采用了此模式。

---

## 五、工程实践中的注意事项

1. **避免在新代码中使用原始类型（Raw Types）**：类似 `List list = new ArrayList()` 的写法仅用于兼容遗留代码，会直接丧失编译期类型校验。不确定具体元素类型时应使用 `List<?>`。
2. **避免在方法返回值中使用通配符**：通配符应优先用于方法参数，以提升 API 接收子类型或父类型的灵活性。若将返回值声明为 `List<? extends Number>`，等于把通配符的复杂性泄漏给所有调用方，迫使调用方也使用通配符接收且无法继续向结果集合添加元素。
3. **注意 `var` 与菱形操作符 `<>` 混用的类型推断**：JDK 10 引入局部变量类型推断后，`var list = new ArrayList<>();` 虽然能通过编译，但右侧缺少上下文信息，编译器会将 `list` 推断为 `ArrayList<Object>`。使用 `var` 时应在右侧显式写出泛型参数：`var list = new ArrayList<String>();`。
4. **警惕泛型可变参数引发的堆污染（Heap Pollution）**：可变参数 `T... args` 在底层会编译为数组 `T[]`，当实参为泛型类型时可能引发堆污染并触发编译警告。若确认方法体不会向该数组写入异构元素、也不会将数组引用暴露给外部，可使用 `@SafeVarargs` 注解抑制警告；否则优先将参数改为 `List<T>`。
5. **优先使用集合而非泛型数组**：数组（协变、运行期具化）与泛型（不变、编译期擦除）的设计模型存在本质冲突。绝大多数业务场景中，使用 `List<T>` 替代 `T[]` 可规避复杂的类型转换与警告问题。

---

泛型是 Java 静态类型系统中最核心的抽象工具之一。掌握其表层语法并不困难，真正决定代码质量与排错效率的，是对**类型擦除边界、不变性与通配符协变/逆变规则**的清晰认知——理解了这几条底层约束，无论是设计通用组件、排查复杂泛型编译错误，还是阅读 JDK 与主流框架源码，都能建立起稳定的判断依据。