# 面向对象与 Record

面向对象机制决定了 Java 程序组织状态与分派行为的方式。本文聚焦 HotSpot 对象内存布局、类与实例初始化顺序、访问修饰符与防御性拷贝、继承重写与动态分派、按值传递语义、`Object` 契约，以及 `record` 数据载体与记录模式；全部代码基于 JDK 21 LTS（`record` 需 Java 16+，记录模式解构需 Java 21+）。

## 类、实例与内存布局

执行 `User first = new User(1L, "Alice");` 会在堆上分配一个 `User` 实例，并把它的引用赋给局部变量 `first`。继续执行 `User second = first;` 时，JVM 只是把同一份引用地址复制到 `second`，并没有在堆上复制出第二个对象。类声明的实例字段归对象本身所有，引用变量只是指向堆对象的句柄。

在默认开启压缩类指针（Compressed Class Pointers）与压缩对象指针（Compressed Oops）的 64 位 HotSpot JVM 上，普通对象在堆中的内存布局分为三部分（具体字节数会随 JVM 参数和对象头演化配置变化）：

1. **对象头（Object Header）**：包含 8 字节的 Mark Word（存放哈希码、GC 分代年龄、锁状态标志与偏向/轻量级锁信息）以及 4 字节的压缩类型指针（Klass Pointer），用于定位对象在元空间中的类元数据。
2. **实例数据（Instance Data）**：存储本类及所有父类声明的非静态字段；JVM 会按字段宽度对字段重排与对齐，压缩指针下引用字段占 4 字节。
3. **对齐填充（Padding）**：HotSpot 默认要求对象总大小为 8 字节的整数倍。例如对象头与实例数据合计 20 字节时，末尾会补足 4 字节空白。

```mermaid
flowchart LR
    subgraph Stack["线程栈帧局部变量表"]
        Ref["user 引用 (4B / 8B)"]
    end
    subgraph Heap["Java 堆 (Heap)"]
        Obj["User 实例对象"]
        Header["对象头: Mark Word (8B) + Klass Pointer (4B)"]
        Fields["实例数据: id (8B) + name 引用 (4B)"]
        Pad["对齐填充 (0B)"]
        Obj -->|"组成"| Header
        Obj -->|"组成"| Fields
        Obj -->|"组成"| Pad
    end
    subgraph Meta["元空间 (Metaspace)"]
        Klass["User Klass 元数据与 vtable"]
    end
    Ref -->|"指向堆地址"| Obj
    Header -.->|"Klass Pointer"| Klass
```

### 实例成员、静态成员与隐式 `this`

类体中的成员按是否带有 `static` 修饰，在存储位置、生命周期与访问方式上分为两类：

| 对比维度 | 实例成员（非 `static`） | 静态成员（`static`） |
| :--- | :--- | :--- |
| 归属与存储 | 属于单个对象实例，随对象分配在堆中 | 属于类本身，存放在堆中的 `Class` 对象内（JDK 8+） |
| 生命周期 | 随 `new` 创建，对象不可达后由 GC 回收 | 随类初始化创建，直到对应类加载器被卸载 |
| `this` 引用 | 编译器隐式将当前实例作为 0 号局部变量传入 | 不存在 `this`，无法直接访问非静态字段或方法 |
| 访问方式 | 通过实例引用 `obj.member` 访问 | 通过类名 `ClassName.member` 访问 |

调用实例方法或构造器时，编译器会自动将接收者引用塞进当前栈帧局部变量表的 0 号槽位，源码中通过 `this` 访问该引用。构造器里常见的 `this.name = name;` 即借此区分实例字段与同名形参。

## 构造器与对象初始化顺序

### 构造器合成与委托链

- **默认构造器**：只有当类未显式声明任何构造器时，编译器才会自动合成一个无参构造器，其访问级别与类本身一致。一旦声明了任意有参构造器，默认无参构造器便不再生成。
- **构造器委托链**：`this(...)` 用于委托调用本类的其他重载构造器，`super(...)` 用于调用父类构造器。两者都位于构造器体的第一条语句，因此无法同时出现。如果构造器首行既未写 `this(...)` 也未写 `super(...)`，编译器会自动补入无参的 `super()`。

### 类与实例的初始化顺序

首次执行 `new Sub()` 实例化存在继承关系的子类时，JVM 按固定顺序推进六个初始化阶段（静态阶段仅在类首次主动初始化时运行一次）：

1. 父类静态字段显式初始化与 `static {}` 静态代码块（按源码声明顺序）；
2. 子类静态字段显式初始化与 `static {}` 静态代码块（按源码声明顺序）；
3. 父类实例字段显式初始化与 `{}` 实例初始化块（编译期由 `javac` 合并到父类构造器 `super()` 之后、构造器体之前）；
4. 父类构造器体；
5. 子类实例字段显式初始化与 `{}` 实例初始化块（按源码声明顺序）；
6. 子类构造器体。

如果在父类构造器中调用了可被子类重写的方法，会触发一个容易忽略的初始化缺陷：此时子类对象在堆上只完成了内存零值清零，子类的字段初始化器与构造器体尚未运行。动态分派进入子类重写方法后，读取到的子类字段仍然是零值（`0`、`false` 或 `null`），哪怕该字段被声明为 `final`。

```java title="InitOrderDemo.java"
public class InitOrderDemo {
    static class Base {
        static { System.out.println("1. Base static block"); }
        private final String baseTag = initBaseTag();
        { System.out.println("4. Base instance block"); }

        Base() {
            System.out.println("5. Base constructor start");
            describe(); // 在构造器中调用可被子类重写的方法
            System.out.println("6. Base constructor end");
        }

        private String initBaseTag() {
            System.out.println("3. Base instance field");
            return "BASE";
        }

        void describe() { System.out.println("   Base.describe(), baseTag=" + baseTag); }
    }

    static class Sub extends Base {
        static { System.out.println("2. Sub static block"); }
        private final String label = initLabel();
        { System.out.println("8. Sub instance block"); }

        Sub() { System.out.println("9. Sub constructor, label=" + label); }

        private String initLabel() {
            System.out.println("7. Sub instance field");
            return "SUB-READY";
        }

        @Override
        void describe() { System.out.println("   Sub.describe() during init, label=" + label); }
    }

    public static void main(String[] args) {
        Sub sub = new Sub();
        sub.describe();
    }
}
```

输出：

```text
1. Base static block
2. Sub static block
3. Base instance field
4. Base instance block
5. Base constructor start
   Sub.describe() during init, label=null
6. Base constructor end
7. Sub instance field
8. Sub instance block
9. Sub constructor, label=SUB-READY
   Sub.describe() during init, label=SUB-READY
```

在构造器中应仅调用 `private`、`final` 或 `static` 辅助方法；如果某项初始化逻辑确实依赖子类状态，可以推迟到对象构造完成之后执行，或改用静态工厂方法显式编排创建与初始化步骤。

## 封装与访问修饰符

封装通过收窄内部表示的可见范围，迫使外部代码经由受控入口读写状态，从而维持对象不变量（invariant）。Java 提供四个由宽到窄的访问级别：

| 访问修饰符 | 同类内部 | 同包其他类 | 不同包子类 | 不同包非子类 |
| :--- | :--- | :--- | :--- | :--- |
| `public` | 可见 | 可见 | 可见 | 可见 |
| `protected` | 可见 | 可见 | 可见（限本类或子类实例） | 不可见 |
| 包级私有（无修饰符） | 可见 | 可见 | 不可见 | 不可见 |
| `private` | 可见 | 不可见 | 不可见 | 不可见 |

实际使用时，顶层类与跨包继承各有边界约束：

- **顶层类的可见性限制**：顶层类只能声明为 `public` 或包级私有；成员变量、方法与嵌套类才可以使用全部四种修饰符。
- **`protected` 的跨包实例约束**：当子类 `Sub` 与父类 `Base` 位于不同包时，`Sub` 内部可以访问 `this.protectedField` 或其他 `Sub` 实例的 `protected` 成员，但不能通过 `Base` 类型引用直接访问 `base.protectedField`（JLS §6.6.2）。

### 防御性拷贝与不变量保护

把字段标为 `private` 并提供访问方法并不自动构成完整封装。若字段是可变对象（如数组、`ArrayList`、`java.util.Date`），构造器直接保存外部传入的引用，或 getter 直接返回内部字段引用，外部代码仍然能绕过类的校验逻辑篡改内部状态：

```java title="RoleAssignment.java"
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

public final class RoleAssignment {
    private final String username;
    private final List<String> roles;

    public RoleAssignment(String username, List<String> roles) {
        this.username = Objects.requireNonNull(username, "username must not be null");
        // 入参拷贝为不可变列表，阻断调用方通过原引用修改内部状态
        this.roles = List.copyOf(roles);
    }

    public String username() {
        return username;
    }

    public List<String> roles() {
        // List.copyOf 返回不可变集合，可直接返回给调用方
        return roles;
    }

    public static void main(String[] args) {
        List<String> input = new ArrayList<>(List.of("READER"));
        RoleAssignment assignment = new RoleAssignment("alice", input);
        input.add("ADMIN");

        System.out.println("caller list : " + input);
        System.out.println("saved roles : " + assignment.roles());
        try {
            assignment.roles().add("SUPERUSER");
        } catch (UnsupportedOperationException e) {
            System.out.println("direct edit : blocked (" + e.getClass().getSimpleName() + ")");
        }
    }
}
```

输出：

```text
caller list : [READER, ADMIN]
saved roles : [READER]
direct edit : blocked (UnsupportedOperationException)
```

对于数组字段（如 `byte[]`），构造器中需要用 `input.clone()` 保存副本，getter 中同样返回 `data.clone()`，防止外部通过数组引用改写内部字节。

## 继承、重写与多态分派

Java 的类采用单继承模型：每个类至多通过 `extends` 指定一个直接父类，未显式声明时隐式继承 `java.lang.Object`；需要组合多组能力契约时则交由接口完成（见 [接口、枚举与密封类](05-interfaces-and-sealed.md)）。`final` 用来收敛继承与修改边界：`final` 类禁止被继承（如 `String`、`Integer`），`final` 方法禁止被子类重写，`final` 变量初始化完成后不可再指向新值。

### 重载与重写对比

| 维度 | 方法重载（Overloading） | 方法重写（Overriding） |
| :--- | :--- | :--- |
| 发生位置 | 同一类内，或父子类之间 | 子类对父类可继承实例方法的重新实现 |
| 方法签名 | 方法名相同，参数列表（类型、个数或顺序）不同 | 方法名与参数列表完全一致 |
| 返回类型 | 任意（仅返回类型不同不构成重载） | 相同或为其子类型（协变返回类型） |
| 访问修饰符 | 无约束 | 不能比父类方法更严格（如父类 `protected`，子类可为 `protected` 或 `public`） |
| 受检异常 | 无约束 | 不能声明比父类更宽泛或新增的受检异常 |
| 分派时机 | 编译期静态分派（依据实参变量的静态声明类型） | 运行期动态分派（依据堆中对象的实际类型） |

### 字节码分派机制与成员隐藏

JVM 通过不同的字节码调用指令区分静态绑定与动态分派：

- **`invokestatic` 与 `invokespecial`**：静态方法、构造器、`private` 方法以及 `super.method()` 在类解析阶段即可确定唯一目标方法，属于**静态绑定**，不参与多态。
- **`invokevirtual`**：普通非私有实例方法调用时，JVM 在运行期读取接收者对象头中的 Klass Pointer，查询该实际类的虚方法表（vtable）定位最终实现，完成**动态分派**。
- **字段与静态方法的隐藏（Hiding）**：字段访问指令 `getfield` 绑定的是**编译期静态类型**上声明的字段。子类定义同名字段或同名 `static` 方法并不会重写父类成员，而只是将其隐藏。
- **静态多分派与动态单分派**：重载决议在编译期依据接收者与所有参数的静态类型完成；重写决议在运行期仅依据接收者对象的实际类型完成，实参的运行时类型不会触发重载重新选择。

```java title="DispatchDemo.java"
public class DispatchDemo {
    static class Animal {
        String kind = "Animal";
        static String category() { return "Animal.category"; }
        String speak() { return "Animal.speak"; }
    }

    static class Dog extends Animal {
        String kind = "Dog"; // 隐藏父类字段，不构成多态
        static String category() { return "Dog.category"; } // 隐藏父类静态方法，不构成重写
        @Override String speak() { return "Dog.speak"; }    // 重写实例方法，运行期动态分派
    }

    static String greet(Animal a) { return "greet(Animal): " + a.speak(); }
    static String greet(Dog d) { return "greet(Dog): " + d.speak(); }

    public static void main(String[] args) {
        Animal ref = new Dog();
        Dog exact = new Dog();
        System.out.println("instance method : " + ref.speak());
        System.out.println("static method   : " + ref.category());
        System.out.println("field access    : " + ref.kind + " / " + exact.kind);
        System.out.println("overload on ref : " + greet(ref));
        System.out.println("overload exact  : " + greet(exact));
    }
}
```

输出：

```text
instance method : Dog.speak
static method   : Animal.category
field access    : Animal / Dog
overload on ref : greet(Animal): Dog.speak
overload exact  : greet(Dog): Dog.speak
```

> 如果只是希望复用另一段现成逻辑，优先通过字段持有协作对象并将调用委托给它（组合），避免把没有真正子类型关系的两个类绑到同一继承树里。选用继承前，需要确认子类实例能够无条件替换父类出现在所有既有调用点（里氏替换原则）。

## 参数传递语义：按值传递与引用副本

Java 的方法调用一律采用**按值传递（Pass-by-Value）**，不存在 C++ 式的按引用传递（Pass-by-Reference）：

- 传入**基本类型**参数时，方法栈帧收到的是数值本身的一份拷贝，修改形参不影响调用方局部变量；
- 传入**引用类型**参数时，方法栈帧收到的是**对象引用地址的一份拷贝**。通过该引用副本可以修改堆上同一对象的内部状态；但如果把形参重新赋值为另一个新对象，改写的只是方法内部的局部引用副本，调用方持有的原引用指向保持不变。

```java title="PassByValueDemo.java"
import java.util.ArrayList;
import java.util.List;

public class PassByValueDemo {
    static void mutatePrimitive(int n) { n = 99; }

    static void appendItem(List<String> list) {
        list.add("Java 21"); // 通过引用副本修改堆上同一对象
    }

    static void reassignReference(List<String> list) {
        list = new ArrayList<>(); // 仅改写形参槽位中的引用副本
        list.add("Reassigned");
    }

    public static void main(String[] args) {
        int count = 10;
        mutatePrimitive(count);
        System.out.println("primitive : " + count);

        List<String> tags = new ArrayList<>();
        tags.add("OOP");
        appendItem(tags);
        System.out.println("mutated   : " + tags);

        reassignReference(tags);
        System.out.println("reassigned: " + tags);
    }
}
```

输出：

```text
primitive : 10
mutated   : [OOP, Java 21]
reassigned: [OOP, Java 21]
```

## `Object` 契约：`equals`、`hashCode` 与 `toString`

`java.lang.Object` 为所有类提供默认的 `equals`（比较引用地址 `this == obj`）、`hashCode`（基于对象标识的整数）与 `toString`（`类名@十六进制哈希`）。当类表达值语义（如账号标识、坐标、金额）时，通常需要同时重写这三个方法。

### `equals` 与 `hashCode` 协同契约

`equals` 实现应当满足等价关系的五项要求：

1. **自反性**：非空引用 `x` 满足 `x.equals(x) == true`；
2. **对称性**：`x.equals(y)` 与 `y.equals(x)` 结果一致；
3. **传递性**：若 `x.equals(y)` 且 `y.equals(z)`，则 `x.equals(z)` 为 `true`；
4. **一致性**：只要参与比较的字段未发生变化，多次调用 `x.equals(y)` 返回相同结果；
5. **非空性**：任何非空引用 `x` 满足 `x.equals(null) == false`。

`hashCode` 与 `equals` 之间则有一条单向蕴含关系：

- 若 `a.equals(b)` 为 `true`，则 `a.hashCode() == b.hashCode()` 必须成立；
- 反过来，`a.hashCode() == b.hashCode()` 并不要求 `a.equals(b)` 为 `true`（允许哈希冲突，但分布越均匀，`HashMap` / `HashSet` 的桶冲突越少，查询越接近 `O(1)`）。

只重写 `equals` 而遗漏 `hashCode` 时，两个逻辑相等的对象会落到不同哈希桶中，`HashSet.contains` 或 `HashMap.get` 会返回 `false` 或 `null`。同理，**放入哈希集合的对象不应再修改参与 `hashCode` 计算的字段**，否则重新计算出的哈希值与原所在桶位不再一致，该对象在集合中会既查不到也删不掉。

### 继承层次下的类型判等取舍

- 如果值类本身声明为 `final`，`obj instanceof AccountId other` 与 `getClass() == obj.getClass()` 语义完全一致，配合模式匹配写法简洁直观。
- 如果可继承的值类在子类中新增了参与比较的状态（例如 `Point` 派生出带颜色字段的 `ColorPoint`），用 `instanceof` 容易破坏对称性或传递性（`point.equals(colorPoint)` 为真而反向为假）；改用 `getClass()` 又会破坏子类对父类的可替换性。工程上通常优先将值类设为 `final`，需要扩展属性时用组合包裹原值对象（例如让 `ColoredPoint` 持有 `Point` 与 `Color`）。

```java title="ObjectContractDemo.java"
import java.util.HashSet;
import java.util.Objects;
import java.util.Set;

public class ObjectContractDemo {
    static final class AccountId {
        private final String tenant;
        private final long id;

        AccountId(String tenant, long id) {
            this.tenant = Objects.requireNonNull(tenant);
            this.id = id;
        }

        @Override
        public boolean equals(Object obj) {
            if (this == obj) return true;
            if (!(obj instanceof AccountId other)) return false;
            return id == other.id && tenant.equals(other.tenant);
        }

        @Override
        public int hashCode() { return Objects.hash(tenant, id); }

        @Override
        public String toString() { return "AccountId[tenant=" + tenant + ", id=" + id + "]"; }
    }

    static class MutableKey {
        String code;
        MutableKey(String code) { this.code = code; }

        @Override
        public boolean equals(Object obj) {
            return obj instanceof MutableKey other && Objects.equals(code, other.code);
        }

        @Override
        public int hashCode() { return Objects.hashCode(code); }
    }

    public static void main(String[] args) {
        AccountId a1 = new AccountId("acme", 1001L);
        AccountId a2 = new AccountId("acme", 1001L);
        Set<AccountId> accounts = new HashSet<>();
        accounts.add(a1);
        System.out.println("equals   : " + a1.equals(a2));
        System.out.println("sameHash : " + (a1.hashCode() == a2.hashCode()));
        System.out.println("contains : " + accounts.contains(a2));
        System.out.println("toString : " + a1);

        MutableKey key = new MutableKey("K1");
        Set<MutableKey> set = new HashSet<>();
        set.add(key);
        key.code = "K2"; // 修改参与 hashCode 的字段，导致原桶位失效
        System.out.println("mutable contains after edit: " + set.contains(key));
    }
}
```

输出：

```text
equals   : true
sameHash : true
contains : true
toString : AccountId[tenant=acme, id=1001]
mutable contains after edit: false
```

## `record` 记录类与不可变数据载体

纯数据载体类往往充斥着重复且容易写漏的字段、构造器、访问器以及 `equals`/`hashCode`/`toString`。JDK 16 通过 JEP 395 正式引入 `record`（记录类），用单一声明描述透明的不可变数据聚合。

### 编译器合成成员与类型约束

声明 `public record Money(long cents, String currency) {}` 后，编译器会自动生成如下结构：

- 类隐式为 `final`，并隐式继承 `java.lang.Record`（不能再 `extends` 其他类，但可以 `implements` 任意接口）；
- 每个组件（record component）对应一个 `private final` 实例字段；
- 与组件同名的 `public` 访问器方法（`cents()`、`currency()`，不带 `get` 前缀）；
- 参数列表与组件声明一致的规范构造器（Canonical Constructor）；
- 基于全部组件的 `equals`、`hashCode` 与 `toString`（底层通过 `invokedynamic` 绑定到 `java.lang.runtime.ObjectMethods.bootstrap`，减小字节码体积）。

Record 可以声明静态字段、静态方法、实例方法、嵌套类型以及辅助构造器（辅助构造器必须通过 `this(...)` 委托到规范构造器），但**不能声明额外的非静态实例字段**，也不能被修饰为 `abstract`，以此保证其实例状态完全由头部组件列表决定。

### 紧凑构造器、浅不可变性与记录模式（JDK 21）

- **紧凑构造器（Compact Constructor）**：省略参数列表，专用于校验入参与数据归一化。方法体内可直接改写隐式参数变量（例如 `currency = currency.trim().toUpperCase()`），编译器会在方法体末尾自动补上 `this.field = field` 完成所有 `final` 字段赋值。
- **浅不可变性边界**：`record` 只保证组件字段本身的引用不可重绑（`final`）。若组件是 `List`、`Map` 或数组等可变容器，构造后虽然不能让字段指向另一个容器，但调用方仍可能修改原容器内容；此时应在紧凑构造器中执行防御性拷贝（如 `items = List.copyOf(items)`）。如果容器内部存放的不是 `String` 这类不可变元素，而是可变业务对象，还需要进一步对元素本身做拷贝或改用不可变元素类型。
- **JDK 21 记录模式（JEP 440）**：`instanceof` 与 `switch` 支持直接按组件顺序解构 `record`，并可多层嵌套提取深层字段，配合 [接口、枚举与密封类](05-interfaces-and-sealed.md) 中的 `sealed` 类型能写出紧凑的类型分支。

```java title="RecordDemo.java"
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

public class RecordDemo {
    public record Money(long cents, String currency) {
        public Money {
            if (cents < 0) {
                throw new IllegalArgumentException("cents must be non-negative: " + cents);
            }
            Objects.requireNonNull(currency, "currency must not be null");
            currency = currency.trim().toUpperCase();
        }

        public static Money ofYuan(long yuan) {
            return new Money(yuan * 100, "CNY");
        }
    }

    public record OrderSnapshot(String orderId, Money total, List<String> items) {
        public OrderSnapshot {
            Objects.requireNonNull(orderId);
            Objects.requireNonNull(total);
            items = List.copyOf(items); // 防御性不可变拷贝，消除浅不可变隐患
        }
    }

    static String formatObject(Object obj) {
        // JDK 21 记录模式嵌套解构（JEP 440）
        if (obj instanceof OrderSnapshot(String id, Money(long cents, String cur), List<String> items)) {
            return "%s -> %s %.2f (%d items)".formatted(id, cur, cents / 100.0, items.size());
        }
        return "unknown";
    }

    public static void main(String[] args) {
        List<String> rawItems = new ArrayList<>(List.of("Keyboard", "Mouse"));
        OrderSnapshot s1 = new OrderSnapshot("ORD-01", new Money(29900, " cny "), rawItems);
        rawItems.add("Tampered"); // 不影响 s1 内部快照

        OrderSnapshot s2 = new OrderSnapshot("ORD-01", Money.ofYuan(299), List.of("Keyboard", "Mouse"));
        System.out.println("s1       : " + s1);
        System.out.println("equals   : " + s1.equals(s2));
        System.out.println("items    : " + s1.items());
        System.out.println("pattern  : " + formatObject(s1));
    }
}
```

输出：

```text
s1       : OrderSnapshot[orderId=ORD-01, total=Money[cents=29900, currency=CNY], items=[Keyboard, Mouse]]
equals   : true
items    : [Keyboard, Mouse]
pattern  : ORD-01 -> CNY 299.00 (2 items)
```

### `record` 与普通 `class` 选型

| 维度 | `record` | 普通 `class` |
| :--- | :--- | :--- |
| 状态模型 | 透明、浅不可变的值数据载体 | 可变或不可变，支持隐藏内部辅助字段 |
| 继承能力 | 隐式 `final`，仅支持实现接口 | 可继承父类，也可作为基类被扩展 |
| 样板代码 | 编译器自动合成构造器、访问器与 `Object` 三方法 | 需手动编写或借助 IDE / 代码生成工具 |
| 反序列化 | 始终经由规范构造器重建，不变量校验不会被绕过 | 默认 `ObjectInputStream` 绕过构造器直接填充字段 |
| 典型场景 | DTO、VO、复合 Map 键、配置快照、密封代数类型分支 | JPA 实体（需无参构造与代理子类）、状态机、服务类 |

## 习题

??? question "习题 1：父类构造器调用重写方法与字段初始化时机"

    阅读下方程序，预测 `main` 方法的两行输出，并说明第一行输出为何既不是 `42` 也不是 `1`。

    ```java title="Ex1InitTrap.java"
    public class Ex1InitTrap {
        static class Parent {
            int value = 1;
            Parent() { printValue(); }
            void printValue() { System.out.println("Parent: " + value); }
        }

        static class Child extends Parent {
            int value = 42;
            @Override void printValue() { System.out.println("Child: " + value); }
        }

        public static void main(String[] args) {
            Child c = new Child();
            c.printValue();
        }
    }
    ```

    ??? note "参考解答"

        输出：

        ```text
        Child: 0
        Child: 42
        ```

        按对象初始化顺序拆解过程如下：

        1. `new Child()` 在堆上分配对象内存，将 `Parent.value` 与 `Child.value` 两个字段均清零为 `0`；
        2. 进入 `Parent()` 构造器体前，先执行父类实例字段初始化 `Parent.value = 1`，随后调用 `printValue()`；
        3. `printValue()` 属于非私有实例方法，JVM 通过 `invokevirtual` 动态分派到实际类型 `Child` 的重写实现；
        4. `Child.printValue()` 读取的是子类隐藏字段 `Child.value`，此时父类构造器尚未返回，子类的字段初始化器 `int value = 42` 还未执行，因此打印零值 `0`；
        5. `Parent()` 返回后，JVM 执行子类字段初始化将 `Child.value` 设为 `42`，第二次调用 `c.printValue()` 时输出 `42`。

??? question "习题 2：静态分派、动态分派与成员隐藏辨析"

    分析下方代码，写出控制台的两行输出，并分别说明 `inspect`、`s.name`、`s.draw()` 和 `s.version()` 各自在编译期还是运行期完成绑定。

    ```java title="Ex2Dispatch.java"
    public class Ex2Dispatch {
        static class Shape {
            String name = "Shape";
            String draw() { return "draw Shape"; }
            static String version() { return "v1"; }
        }

        static class Circle extends Shape {
            String name = "Circle";
            @Override String draw() { return "draw Circle"; }
            static String version() { return "v2"; }
        }

        static String inspect(Shape s) { return "S:" + s.name + ":" + s.draw(); }
        static String inspect(Circle c) { return "C:" + c.name + ":" + c.draw(); }

        public static void main(String[] args) {
            Shape s = new Circle();
            System.out.println(inspect(s));
            System.out.println(s.version());
        }
    }
    ```

    ??? note "参考解答"

        输出：

        ```text
        S:Shape:draw Circle
        v1
        ```

        各处成员的绑定时机与规则如下：

        1. `inspect(s)`：方法重载属于**编译期静态分派**，变量 `s` 的静态声明类型为 `Shape`，因此选择 `inspect(Shape)`，输出前缀 `S:`；
        2. `s.name`：字段读取指令 `getfield` 在**编译期按静态类型绑定**，`Circle.name` 只是隐藏而非覆盖父类字段，因此读到 `Shape.name` 的 `"Shape"`；
        3. `s.draw()`：普通实例方法经由 `invokevirtual` 在**运行期按对象实际类型动态分派**，堆中对象是 `Circle`，返回 `"draw Circle"`；
        4. `s.version()`：静态方法由 `invokestatic` 在**编译期按声明类型静态绑定**，调用 `Shape.version()` 返回 `"v1"`（日常编码应写作 `Shape.version()`，避免通过实例引用调用静态方法）。

??? question "习题 3：用 `record` 实现带防御性拷贝的发票快照与记录模式解构"

    基于 JDK 21 编写两个 `record` 并完成解构统计：

    1. `LineItem(String sku, int quantity, long unitPriceCents)`：在紧凑构造器中对 `sku` 做非空校验与 `trim()`，若 `sku` 为空串或 `quantity <= 0` 或 `unitPriceCents < 0` 则抛出 `IllegalArgumentException`，并提供 `subtotalCents()` 方法；
    2. `Invoice(String id, List<LineItem> items)`：在紧凑构造器中校验 `id` 非空并对 `items` 执行防御性不可变拷贝，提供 `totalCents()` 方法；
    3. 编写 `summarize(Object obj)`，使用 JDK 21 记录模式解构 `Invoice` 与首条 `LineItem`，并验证外部清空原 `List` 不会影响已创建的 `Invoice`。

    ??? note "参考解答"

        ```java title="Ex3RecordInvoice.java"
        import java.util.ArrayList;
        import java.util.List;
        import java.util.Objects;

        public class Ex3RecordInvoice {
            public record LineItem(String sku, int quantity, long unitPriceCents) {
                public LineItem {
                    Objects.requireNonNull(sku, "sku must not be null");
                    sku = sku.trim();
                    if (sku.isEmpty() || quantity <= 0 || unitPriceCents < 0) {
                        throw new IllegalArgumentException("invalid line item");
                    }
                }

                public long subtotalCents() { return quantity * unitPriceCents; }
            }

            public record Invoice(String id, List<LineItem> items) {
                public Invoice {
                    Objects.requireNonNull(id, "id must not be null");
                    items = List.copyOf(items);
                }

                public long totalCents() {
                    long sum = 0;
                    for (LineItem item : items) sum += item.subtotalCents();
                    return sum;
                }
            }

            static String summarize(Object obj) {
                if (obj instanceof Invoice(String id, List<LineItem> items) && !items.isEmpty()) {
                    long total = 0;
                    for (LineItem item : items) total += item.subtotalCents();
                    if (items.get(0) instanceof LineItem(String sku, int qty, long price)) {
                        return "%s: count=%d, first=%s x%d @%d, total=%d"
                                .formatted(id, items.size(), sku, qty, price, total);
                    }
                }
                return "empty";
            }

            public static void main(String[] args) {
                List<LineItem> mutable = new ArrayList<>();
                mutable.add(new LineItem(" BOOK-1 ", 2, 4500));
                mutable.add(new LineItem("PEN-2", 3, 500));

                Invoice inv = new Invoice("INV-2026", mutable);
                mutable.clear(); // 不影响已创建的不可变 Invoice
                System.out.println(summarize(inv));
            }
        }
        ```

        输出：

        ```text
        INV-2026: count=2, first=BOOK-1 x2 @4500, total=10500
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — Chapter 8: Classes](https://docs.oracle.com/javase/specs/jls/se21/html/jls-8.html)
- [The Java Language Specification, Java SE 21 Edition — Chapter 12: Execution](https://docs.oracle.com/javase/specs/jls/se21/html/jls-12.html)
- [OpenJDK JEP 395: Records](https://openjdk.org/jeps/395)
- [OpenJDK JEP 440: Record Patterns](https://openjdk.org/jeps/440)
- [Java SE 21 API — `java.lang.Record`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Record.html)
