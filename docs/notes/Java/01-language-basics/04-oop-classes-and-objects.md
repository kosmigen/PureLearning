# 面向对象与 Record

方法里写 `book.setTitle("第二版")`，调用方也看到了新书名。把这句改成 `book = new Book("第二版")`，出了方法却还是原来那本书。

传给方法的是引用值的一份副本。两份引用起初指向同一个对象，所以改书名能被看见。给形参重新赋值，只改变了方法里那份引用。

## 类、实例与内存布局

`Book first = new Book("初稿");` 创建了一本书。接着执行 `Book second = first;`，只是多了一个能找到这本书的变量。类里的实例字段由对象保存，不会因为给变量赋值就复制一份。

以开启压缩类指针的 64 位 HotSpot 为例，可以把普通对象的布局分成三部分。对象头和对齐方式会随虚拟机配置而变。

1. **对象头**。在这个配置下，Mark Word 占 8 字节，记录锁状态、身份哈希等信息。压缩后的类型指针占 4 字节，用来找到对象所属的类。
2. **实例数据（Instance Data）**：按字段宽度对齐与重排后存储本类及所有父类声明的非静态字段（引用字段在压缩指针下占 4 字节）。
3. **对齐填充**。这里按默认的 8 字节对齐。假如对象头和字段一共占 20 字节，就会再补 4 字节。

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

| 对比维度 | 实例成员（非 `static`） | 静态成员（`static`） |
| :--- | :--- | :--- |
| 归属与存储 | 属于单个对象实例，随对象分配在堆中 | 属于类本身，存放在堆中的 `Class` 对象内（JDK 8+） |
| 生命周期 | 随 `new` 创建，随对象不可达被 GC 回收 | 随类初始化创建，直到对应类加载器被卸载 |
| `this` 引用 | 编译器隐式将当前实例作为第 0 号局部变量传入 | 不存在 `this`，无法直接访问非静态字段或方法 |
| 访问方式 | 通过实例引用 `obj.member` 访问 | 推荐通过类名 `ClassName.member` 访问 |

实例方法的局部变量表里，0 号槽位存放 `this`。构造器里常见 `this.title = title;`，左边访问当前对象的字段，右边使用同名形参。

## 构造器与对象初始化顺序

### 构造器规则

- **默认构造器**：仅当类没有显式声明任何构造器时，编译器才会自动合成一个无参构造器，其访问权限与类本身相同。一旦声明了任意有参构造器，默认无参构造器不再生成。
- **构造器链**：`this(...)` 用于委托调用本类的其他重载构造器，`super(...)` 用于调用父类构造器。两者都必须出现在构造器第一条语句，因此不能同时存在。若构造器第一行既未写 `this(...)` 也未写 `super(...)`，编译器会自动插入无参的 `super()`。

### 类与实例的完整初始化顺序

首次使用 `new Sub()` 创建存在继承关系的子类实例时，JVM 按严格顺序执行以下六个步骤（静态阶段仅在类首次主动初始化时执行一次）。

1. 父类静态字段声明初始化与 `static {}` 静态代码块（按源码出现顺序）；
2. 子类静态字段声明初始化与 `static {}` 静态代码块（按源码出现顺序）；
3. 父类实例字段声明初始化与 `{}` 实例初始化块（按源码出现顺序，编译期由 `javac` 合并到父类构造器 `super()` 之后、构造器体之前）；
4. 父类构造器体；
5. 子类实例字段声明初始化与 `{}` 实例初始化块（按源码出现顺序）；
6. 子类构造器体。

如果在父类构造器中调用了一个可被子类重写的方法，由于子类对象内存刚完成零值清零、子类字段初始化器尚未运行，动态分派进入子类重写方法后读到的字段值仍是零值（`0`、`false` 或 `null`），即使该字段被声明为 `final`。

```java title="InitOrderDemo.java"
public class InitOrderDemo {
    static class Base {
        static { System.out.println("1. Base static block"); }
        private final String baseTag = initBaseTag();
        { System.out.println("4. Base instance block"); }

        Base() {
            System.out.println("5. Base constructor start");
            describe(); // 陷阱：在构造器中调用可被子类重写的方法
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

**输出**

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

在构造器里调用可以被重写的方法，子类的初始化可能还没完成。需要用到子类状态的工作，可以等对象构造完成再做。

## 封装与访问修饰符

封装的目标是隐藏内部表示细节，并通过受控入口维持对象的不变量（invariant）。Java 提供四个由宽到窄的访问级别。

| 访问修饰符 | 同类内部 | 同包其他类 | 不同包子类 | 不同包非子类 |
| :--- | :---: | :---: | :---: | :---: |
| `public` | 可见 | 可见 | 可见 | 可见 |
| `protected` | 可见 | 可见 | 可见（限本类或子类实例） | 不可见 |
| 包级私有（无修饰符） | 可见 | 可见 | 不可见 | 不可见 |
| `private` | 可见 | 不可见 | 不可见 | 不可见 |

使用访问修饰符时需留意两条规则。

1. **顶层类的可见性限制**：顶层类只能使用 `public` 或包级私有；成员变量、方法与嵌套类可以使用全部四种修饰符。
2. **`protected` 的跨包实例约束**：若子类 `Sub` 与父类 `Base` 不在同一个包中，`Sub` 的方法体内可以访问 `this.protectedField` 或其他 `Sub` 实例的 `protected` 成员，但不能直接通过 `Base` 类型引用访问 `base.protectedField`（JLS §6.6.2）。

### 防御性拷贝与不变量保护

仅仅把字段声明为 `private` 并提供 getter 并不等于完成了封装。如果字段类型是可变对象（如数组、`ArrayList`、`java.util.Date`），直接保存入参引用或直接返回内部字段引用，外部代码仍然可以绕过校验直接篡改内部状态。

```java title="RoleAssignment.java"
import java.util.List;
import java.util.Objects;

public final class RoleAssignment {
    private final String username;
    private final List<String> roles;

    public RoleAssignment(String username, List<String> roles) {
        this.username = Objects.requireNonNull(username, "username must not be null");
        // 入参拷贝为不可变列表，阻断调用方持有原 List 后的外部修改
        this.roles = List.copyOf(roles);
    }

    public String username() {
        return username;
    }

    public List<String> roles() {
        // List.copyOf 返回不可变集合，可直接安全暴露
        return roles;
    }
}
```

对于数组字段（如 `byte[]`），则需在构造器中调用 `input.clone()`，在 getter 中同样返回 `data.clone()`。

## 继承、重写与多态动态分派

Java 的类只支持单继承（通过 `extends` 指定唯一直接父类，未声明时隐式继承 `java.lang.Object`），多契约组合交由接口完成（详见 [接口、枚举与密封类](05-interfaces-and-sealed.md)）。`final` 用于收敛继承与修改边界：`final` 类不可被继承（如 `String`、`Integer`），`final` 方法不可被子类重写，`final` 变量一旦完成初始化便不可重新赋值。

### 重载与重写对比

| 维度 | 方法重载（Overloading） | 方法重写（Overriding） |
| :--- | :--- | :--- |
| 发生位置 | 同一类内，或父子类之间 | 子类对父类可继承实例方法的重新实现 |
| 方法签名 | 方法名相同，参数列表（类型、个数或顺序）必须不同 | 方法名与参数列表必须完全相同 |
| 返回类型 | 任意（仅靠返回类型不同无法构成重载） | 相同或为其子类型（协变返回类型） |
| 访问修饰符 | 无约束 | 不能比父类方法更严格（如父类 `protected`，子类可为 `protected` 或 `public`） |
| 受检异常 | 无约束 | 不能声明比父类更宽泛或新增的受检异常 |
| 分派时机 | 编译期静态分派（依据引用变量的静态声明类型） | 运行期动态分派（依据堆中对象的实际类型） |

### 字节码分派机制与隐藏规则

JVM 在字节码层面通过不同的调用指令区分静态绑定与动态分派。

- **`invokestatic` 与 `invokespecial`**：静态方法、构造器、`private` 方法以及 `super.method()` 在类解析阶段即可唯一确定目标方法，属于**静态绑定**，不参与多态。
- **`invokevirtual`**：普通非私有实例方法调用时，JVM 在运行期读取接收者对象头中的 Klass Pointer，查找该实际类的虚方法表（vtable）并定位最终实现，完成**动态分派**。
- **字段与静态方法的隐藏（Hiding）**：字段读写字节码 `getfield` 绑定的是**编译期静态类型**中声明的字段。子类定义同名字段或同名 `static` 方法不会重写父类成员，而只是将其隐藏。
- **单分派语言特征**：Java 属于**静态多分派（重载按参数静态类型决议）、动态单分派（重写仅按接收者实际类型决议）**的语言。方法实参的运行时类型不会触发重载重新选择。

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

**输出**

```text
instance method : Dog.speak
static method   : Animal.category
field access    : Animal / Dog
overload on ref : greet(Animal): Dog.speak
overload exact  : greet(Dog): Dog.speak
```

> 如果只想复用一小段操作，可以在类里保存一个协作对象，把这段操作交给它。选用继承时，再检查一遍子类能否放到原先使用父类的每个位置。

## 方法收到的参数是什么

Java 中的参数传递**只有按值传递（Pass-by-Value）**，不存在按引用传递（Pass-by-Reference）。

- 传递**基本类型**参数时，方法接收的是数值本身的一份拷贝，方法内修改形参不会影响调用方变量；
- 传递**引用类型**参数时，方法接收的是**对象引用地址的一份拷贝**。方法内可以通过该引用修改堆上同一对象的内部状态，但如果把形参重新赋值为另一个新对象，只是改写了方法栈帧里的局部引用副本，调用方持有的原引用地址保持不变。

```java title="PassByValueDemo.java"
import java.util.ArrayList;
import java.util.List;

public class PassByValueDemo {
    static void mutatePrimitive(int n) { n = 99; }

    static void appendItem(List<String> list) {
        list.add("Java 21"); // 修改堆内同一对象
    }

    static void reassignReference(List<String> list) {
        list = new ArrayList<>(); // 仅修改形参副本的指向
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

**输出**

```text
primitive : 10
mutated   : [OOP, Java 21]
reassigned: [OOP, Java 21]
```

## `Object` 契约：`equals`、`hashCode` 与 `toString`

`java.lang.Object` 为所有类提供了默认的 `equals`（比较引用地址 `this == obj`）、`hashCode`（基于对象标识的整数）和 `toString`（`类名@十六进制哈希`）。

当类表示“值语义”对象（例如账号标识、坐标、金额）时，通常需要同时重写这三者。

### `equals` 与 `hashCode` 规范

`equals` 必须满足五项等价关系约束。

1. **自反性**：非空引用 `x` 满足 `x.equals(x) == true`。
2. **对称性**：`x.equals(y)` 与 `y.equals(x)` 结果一致。
3. **传递性**：若 `x.equals(y)` 且 `y.equals(z)`，则 `x.equals(z)` 必须为 `true`。
4. **一致性**：只要参与比较的字段未修改，多次调用 `x.equals(y)` 结果应始终一致。
5. **非空性**：任何非空引用 `x` 满足 `x.equals(null) == false`。

`hashCode` 与 `equals` 之间必须遵守协同契约。

- 若 `a.equals(b)` 为 `true`，则 `a.hashCode() == b.hashCode()` **必须成立**；
- 若 `a.hashCode() == b.hashCode()`，`a.equals(b)` 不必为 `true`（允许哈希冲突，但分布越均匀，`HashMap` / `HashSet` 的桶冲突越少，查询越接近 `O(1)`）。

只重写 `equals` 而不重写 `hashCode` 是高频缺陷：逻辑相等的两个对象会落入不同哈希桶，导致 `HashSet.contains` 或 `HashMap.get` 返回 `false` / `null`。同样，**不要把参与 `hashCode` 计算的可变字段在放入哈希集合后再做修改**，否则对象的新哈希值与原先所在桶位不匹配，既查不到也删不掉。

### 继承下 `instanceof` 与 `getClass()` 的取舍

- 当值类声明为 `final` 时，`obj instanceof AccountId other` 与 `getClass() == obj.getClass()` 完全等价，且支持模式匹配语法，写法最简洁；
- 如果父类只比较坐标，子类还要比较颜色，可能出现 `p.equals(c)` 为真而 `c.equals(p)` 为假的情况。先约定哪些类型可以互相比较，必要时让带颜色的对象包含一个坐标对象。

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
        key.code = "K2"; // 修改参与 hashCode 的字段，导致桶位置失效
        System.out.println("mutable contains after edit: " + set.contains(key));
    }
}
```

**输出**

```text
equals   : true
sameHash : true
contains : true
toString : AccountId[tenant=acme, id=1001]
mutable contains after edit: false
```

## 用 `record` 保存一组数据

为了消除纯数据载体类中大量重复且易错的字段、构造器、访问器以及 `equals`/`hashCode`/`toString` 样板代码，JDK 16 通过 JEP 395 正式引入了 `record`（记录类）。

### 编译器自动生成与约束

声明 `public record Money(long cents, String currency) {}` 后，编译器在编译期会自动生成等价类结构。

- 类声明为隐式 `final`，且隐式继承 `java.lang.Record`（因此不能再 `extends` 其他类，但可以 `implements` 任意接口）；
- 每个组件（record component）对应一个 `private final` 实例字段；
- 与组件同名的 `public` 访问器方法（`cents()`、`currency()`，不带 `get` 前缀）；
- 参数顺序与声明一致的规范构造器（Canonical Constructor）；
- 基于全部组件的 `equals`、`hashCode` 与 `toString`（底层通过 `invokedynamic` 绑定到 `java.lang.runtime.ObjectMethods.bootstrap`，减少字节码体积）。

Record 允许定义静态字段、静态方法、实例方法、嵌套类型以及辅助构造器（必须用 `this(...)` 委托到规范构造器），但**禁止声明额外的非静态实例字段**，也不允许被声明为 `abstract`，确保其状态完全由头部组件列表唯一决定。

### 紧凑构造器、浅不可变性与记录模式（JDK 21）

- **紧凑构造器（Compact Constructor）**：省略参数列表，专用于校验入参和做数据归一化。紧凑构造器体内直接对隐式参数变量赋值（如 `currency = currency.trim().toUpperCase()`），方法体末尾由编译器自动插入 `this.field = field` 完成所有 `final` 字段赋值。
- **浅不可变性边界**：`record` 只保证组件字段本身的引用不可重绑（`final`）。如果组件是 `List`、`Map` 或数组等可变对象，必须在紧凑构造器中执行防御性拷贝（如 `List.copyOf(items)`），否则外部仍可修改容器内容。
- **JDK 21 记录模式（JEP 440）**：`instanceof` 与 `switch` 支持直接按组件位置解构 `record`，并可多层嵌套提取深层字段（配合 [接口、枚举与密封类](05-interfaces-and-sealed.md) 中的 `sealed` 类型尤为高效）。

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

**输出**

```text
s1       : OrderSnapshot[orderId=ORD-01, total=Money[cents=29900, currency=CNY], items=[Keyboard, Mouse]]
equals   : true
items    : [Keyboard, Mouse]
pattern  : ORD-01 -> CNY 299.00 (2 items)
```

### `record` 与普通 `class` 选型

| 维度 | `record` | 普通 `class` |
| :--- | :--- | :--- |
| 状态模型 | 透明、浅不可变的值数据载体 | 可变或不可变，支持隐藏内部辅助状态 |
| 继承能力 | 隐式 `final`，仅支持实现接口 | 可继承父类、可作为基类扩展 |
| 样板代码 | 自动生成构造器、访问器、`equals`/`hashCode`/`toString` | 需手动编写或借助 IDE / Lombok |
| 反序列化 | 始终通过规范构造器重建，校验不变量不被绕过 | 默认 `ObjectInputStream` 绕过构造器直接填字段 |
| 典型场景 | DTO、VO、复合 Map 键、配置快照、密封代数类型分支 | JPA 实体（需无参构造与代理子类）、状态机、服务类 |

## 注意事项

如果把书目写成 `record Book(String title, List<String> tags)`，构造后不能让 `tags` 字段指向另一个列表，但原列表可能还在被调用方修改。需要保留创建时的标签，可以在紧凑构造器里写 `tags = List.copyOf(tags);`。

这个例子的元素是不可变的 `String`。换成可变对象后，还要考虑列表元素本身会不会被修改。

## 习题

??? question "习题 1　父类构造器调用重写方法与字段初始化时机"

    阅读下方程序，预测 `main` 方法的两行输出，并说明为什么第一行输出不是 `42` 也不是 `1`。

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

        **输出**

        ```text
        Child: 0
        Child: 42
        ```

        按调用顺序看，几个方法分别做了这些事。

        1. `new Child()` 在堆上分配对象内存，并将 `Parent.value` 与 `Child.value` 两个字段全部初始化为零值 `0`；
        2. 进入 `Parent()` 构造器前，先执行父类实例字段初始化 `Parent.value = 1`，随后调用 `printValue()`；
        3. `printValue()` 是非私有实例方法，JVM 通过 `invokevirtual` 动态分派到实际类型 `Child` 的重写实现；
        4. `Child.printValue()` 访问的是子类隐藏字段 `Child.value`，此时父类构造器尚未结束，`Child` 的实例字段初始化器 `int value = 42` 还未执行，因此打印零值 `0`；
        5. `Parent()` 返回后，JVM 执行 `Child` 的实例字段初始化将 `Child.value` 设为 `42`，再执行第二次 `c.printValue()` 时打印 `42`。

??? question "习题 2　静态分派、动态分派与成员隐藏辨析"

    分析下方代码，写出控制台的两行输出，并分别指出 `inspect`、`s.name`、`s.draw()` 和 `s.version()` 各自在编译期还是运行期完成绑定。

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

        **输出**

        ```text
        S:Shape:draw Circle
        v1
        ```

        各项绑定规则。

        1. `inspect(s)`：方法重载属于**编译期静态分派**，变量 `s` 的静态声明类型是 `Shape`，因此选择 `inspect(Shape)`，前缀为 `S:`；
        2. `s.name`：字段访问指令 `getfield` 在**编译期按静态类型绑定**，`Circle.name` 只是隐藏而非覆盖父类字段，因此读取 `Shape.name`，值为 `"Shape"`；
        3. `s.draw()`：普通实例方法通过 `invokevirtual` 在**运行期按对象实际类型动态分派**，实际对象是 `Circle`，返回 `"draw Circle"`；
        4. `s.version()`：静态方法由 `invokestatic` 在**编译期按声明类型静态绑定**，返回 `Shape.version()` 的 `"v1"`（工程代码中应直接写 `Shape.version()`，避免通过实例引用调用静态方法）。

??? question "习题 3　用 `record` 实现带防御性拷贝的发票快照并用记录模式解构"

    基于 JDK 21 编写两个 `record`。

    1. `LineItem(String sku, int quantity, long unitPriceCents)`：在紧凑构造器中对 `sku` 做非空校验与 `trim()`，若 `sku` 为空串或 `quantity <= 0` 或 `unitPriceCents < 0` 则抛出 `IllegalArgumentException`，并提供 `subtotalCents()` 方法；
    2. `Invoice(String id, List<LineItem> items)`：在紧凑构造器中校验 `id` 非空，并对 `items` 执行防御性不可变拷贝，提供 `totalCents()` 方法；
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

        **输出**

        ```text
        INV-2026: count=2, first=BOOK-1 x2 @4500, total=10500
        ```

## 参考资料

- [The Java Language Specification, Java SE 21 Edition — Chapter 8: Classes](https://docs.oracle.com/javase/specs/jls/se21/html/jls-8.html)
- [The Java Language Specification, Java SE 21 Edition — Chapter 12: Execution](https://docs.oracle.com/javase/specs/jls/se21/html/jls-12.html)
- [OpenJDK JEP 395: Records](https://openjdk.org/jeps/395)
- [OpenJDK JEP 440: Record Patterns](https://openjdk.org/jeps/440)
- [Java SE 21 API — `java.lang.Object` 与 `java.lang.Record`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/Record.html)
