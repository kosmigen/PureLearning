# 反射、动态代理与注解

给一个方法加了 `@Audit`，程序能编译，调用 `getAnnotation(Audit.class)` 却拿到 `null`。先看 `@Audit` 的声明有没有写 `@Retention(RetentionPolicy.RUNTIME)`。

省略 `@Retention` 时，注解默认保留到 class 文件，编译后的文件里可以有它，运行时反射却读不到。

## `Class` 对象获取与运行时检查

### 获取 `Class<?>` 的三种方式

给一个对象调用 `getClass()`，得到的 `Class<?>` 描述它在运行时的类型。从这里可以查字段、方法和构造器。两个类即使全名相同，只要定义它们的类加载器不同，就可以是两个互不兼容的类型。

| 写法 | 编译期检查 | 是否触发静态初始化（`<clinit>`） | 适用场景 |
| :--- | :--- | :--- | :--- |
| `User.class` | 是 | **否** | 编译期已知类型，安全高效 |
| `obj.getClass()` | 否（返回运行时真实动态类型） | 已实例化，必然完成初始化 | 根据运行期多态实例获取具体实现类 |
| `Class.forName("com.example.User")` | 否（可能抛出 `ClassNotFoundException`） | **是**（默认）；可用 `forName(name, false, loader)` 延迟初始化 | 插件加载、SPI 实现解析、按配置动态装配 |

### 成员检查 API 的两组边界

`Class` 提供的字段、方法与构造器检查 API 按“可见性”和“继承范围”分为严格对称的两组。

- **`getFields()` / `getMethods()` / `getConstructors()`**：只返回 **`public`** 成员。其中字段和方法包含从父类与接口继承的公开成员，构造器不包含父类构造器。
- **`getDeclaredFields()` / `getDeclaredMethods()` / `getDeclaredConstructors()`**：返回**当前类自身声明**的全部成员（涵盖 `private`、`protected` 与包级私有），**不包含**父类继承成员。需要遍历整个类继承链的私有字段时，应沿 `clazz.getSuperclass()` 向上循环直至 `Object.class`。
- **现代语言特性反射 API**：JDK 16+ 对 Record 提供 `isRecord()` 与 `getRecordComponents()`（见 [面向对象与 Record](../01-language-basics/04-oop-classes-and-objects.md)）；JDK 17+ 对密封类提供 `isSealed()` 与 `getPermittedSubclasses()`（见 [接口、枚举与密封类](../01-language-basics/05-interfaces-and-sealed.md)）。

通过 `Method.invoke(...)` 或 `Constructor.newInstance(...)` 调用目标成员时，目标代码内部抛出的任何异常（无论受检与否）都会被反射层统一包装为 `InvocationTargetException`，调用方必须通过 `e.getCause()` 获取原始异常（异常分类详见 [异常体系与资源管理](../01-language-basics/06-exceptions-and-assertions.md)）。

```java title="ClassInspectionDemo.java"
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.RecordComponent;
import java.util.Arrays;

public class ClassInspectionDemo {
    static class BaseEntity {
        public long id = 1L;
        private String secret = "base";
    }

    static class User extends BaseEntity {
        public String role = "member";
        private String email;

        public User(String email) {
            this.email = email;
        }

        public String greet(String prefix) {
            if (prefix == null) {
                throw new IllegalArgumentException("prefix must not be null");
            }
            return prefix + ", " + email;
        }
    }

    record ApiKey(String owner, int quota) {}

    public static void main(String[] args) throws Exception {
        Class<User> clazz = User.class;
        System.out.println("getFields         : " + Arrays.stream(clazz.getFields())
                .map(Field::getName).sorted().toList());
        System.out.println("getDeclaredFields : " + Arrays.stream(clazz.getDeclaredFields())
                .map(Field::getName).sorted().toList());

        // 反射调用构造器与方法
        Constructor<User> ctor = clazz.getDeclaredConstructor(String.class);
        User user = ctor.newInstance("alice@example.com");
        Method greet = clazz.getMethod("greet", String.class);
        System.out.println("invoke result     : " + greet.invoke(user, "Hello"));

        // 目标方法抛出的异常会被包装在 InvocationTargetException 中
        try {
            greet.invoke(user, new Object[]{null});
        } catch (InvocationTargetException e) {
            System.out.println("wrapped exception : " + e.getClass().getSimpleName()
                    + " -> cause=" + e.getCause().getClass().getSimpleName()
                    + ": " + e.getCause().getMessage());
        }

        // JDK 16+ Record 组件反射
        Class<ApiKey> recordClass = ApiKey.class;
        System.out.println("isRecord          : " + recordClass.isRecord());
        System.out.println("recordComponents  : " + Arrays.stream(recordClass.getRecordComponents())
                .map(rc -> rc.getName() + ":" + rc.getType().getSimpleName()).toList());
    }
}
```

**输出**

```text
getFields         : [id, role]
getDeclaredFields : [email, role]
invoke result     : Hello, alice@example.com
wrapped exception : InvocationTargetException -> cause=IllegalArgumentException: prefix must not be null
isRecord          : true
recordComponents  : [owner:String, quota:int]
```

## `setAccessible` 与 JDK 9+ 模块强封装

### `setAccessible` 的作用与 `trySetAccessible`

访问非 `public` 字段、方法或构造器前，反射代码通常调用 `AccessibleObject.setAccessible(true)` 关闭 Java 语言层面的访问修饰符检查。

自 JDK 9 起，更推荐使用返回 `boolean` 的 `trySetAccessible()`，以便在封装阻止访问时直接分支降级，避免用异常控制流程。

### 模块强封装（JEP 261 / JEP 403）与 `Record` 不可变保护

在 JDK 21 上，能拿到某个字段的 `Field` 对象，并不代表当前模块能读取这个字段。尝试访问另一个模块中未开放的包时，`setAccessible(true)` 可能抛出 `InaccessibleObjectException`。

- **`exports` vs `opens`**：`module-info.java` 中的 `exports` 允许外部模块在编译期与运行期访问该包的 `public` 类型。只有显式声明 `opens`（或 `open module`）的包，才允许外部模块通过 `setAccessible(true)` 执行**深度反射（Deep Reflection）**访问其私有成员。
- **跨命名模块反射失败**：在 JDK 17+（含 JDK 21）中，对 `java.base` 等命名模块下未 `opens` 的类（例如 `java.lang.String.value`、`java.util.ArrayList.elementData`）调用 `setAccessible(true)` 会直接抛出 `java.lang.reflect.InaccessibleObjectException`。仅在兼容确实依赖内部字段的遗留框架时，才应在启动命令中添加最小范围参数 `--add-opens java.base/java.lang=ALL-UNNAMED`。
- **Record 与受信任 `final` 字段禁止修改**：自 JDK 16 起，JVM 将 `record` 组件字段和隐藏类（Hidden Class）的 `final` 字段视为受信任常量，即使调用 `trySetAccessible()` 成功，执行 `Field.set(...)` 仍会抛出 `IllegalAccessException`。普通类的 `static final` 基本类型或字符串常量也可能已被编译器或 JIT 常量折叠，反射修改同样不可靠。

```java title="AccessibleAndModuleDemo.java"
import java.lang.reflect.Field;
import java.lang.reflect.InaccessibleObjectException;

public class AccessibleAndModuleDemo {
    static class Vault {
        private String token = "init";
    }

    record Point(int x, int y) {}

    public static void main(String[] args) throws Exception {
        // 1. 同一应用模块内可通过 trySetAccessible() 访问私有字段
        Vault vault = new Vault();
        Field tokenField = Vault.class.getDeclaredField("token");
        boolean opened = tokenField.trySetAccessible();
        tokenField.set(vault, "rotated");
        System.out.println("app private field opened=" + opened + ", value=" + tokenField.get(vault));

        // 2. JDK 17+ 模块强封装阻止深度反射 java.base 内部私有字段
        Field stringValue = String.class.getDeclaredField("value");
        System.out.println("String.value trySetAccessible=" + stringValue.trySetAccessible());
        try {
            stringValue.setAccessible(true);
        } catch (InaccessibleObjectException e) {
            System.out.println("blocked by JPMS   : " + e.getClass().getSimpleName());
        }

        // 3. JDK 16+ 严格禁止反射修改 Record 字段
        Point p = new Point(3, 4);
        Field xField = Point.class.getDeclaredField("x");
        xField.trySetAccessible();
        try {
            xField.setInt(p, 99);
        } catch (IllegalAccessException e) {
            System.out.println("record set blocked: " + e.getClass().getSimpleName());
        }
    }
}
```

**输出**

```text
app private field opened=true, value=rotated
String.value trySetAccessible=false
blocked by JPMS   : InaccessibleObjectException
record set blocked: IllegalAccessException
```

## 动态代理：JDK `Proxy` 与字节码子类代理

动态代理用于在运行期无侵入地为目标对象织入横切逻辑（审计日志、事务边界、RPC 远程调用、权限拦截）。Java 生态中主要有两类实现路径。

```mermaid
flowchart LR
    C1["调用方"] -->|"调用接口方法"| P1["JDK 动态代理 ($Proxy0 extends Proxy implements Service)"]
    P1 -->|"统一转发"| H1["InvocationHandler.invoke(proxy, method, args)"]
    H1 -->|"method.invoke(target, args)"| T1["真实目标对象 (ServiceImpl)"]

    C2["调用方"] -->|"调用目标类方法"| P2["字节码子类代理 (ServiceImpl$$Proxy extends ServiceImpl)"]
    P2 -->|"重写非 final 方法并拦截"| H2["MethodInterceptor / ByteBuddy 拦截器"]
    H2 -->|"invokeSuper / 委托调用"| T2["父类实现或目标实例"]
```

### JDK 动态代理 vs 字节码子类代理对比

| 维度 | JDK 动态代理（`java.lang.reflect.Proxy`） | 字节码子类代理（CGLIB / ByteBuddy 等） |
| :--- | :--- | :--- |
| 底层实现 | 运行期生成继承 `Proxy` 且实现目标接口的代理类字节码 | 运行期生成继承目标类的**子类**字节码并重写方法 |
| 接口要求 | **必须基于接口**（因 Java 单继承，代理类已继承 `Proxy`） | 不需要接口，可直接代理普通类 |
| 不可代理的限制 | 无法代理接口之外的纯实现类方法 | 无法代理 `final` 类，无法拦截 `final`、`static` 或 `private` 方法 |
| 额外依赖 | JDK 标准库内置，零依赖 | 需字节码库（如 Spring 内置重打包 CGLIB，Hibernate / Mockito 使用 ByteBuddy） |
| 自调用行为 | 目标类内部 `this.foo()` 直接走真实对象，**绕过代理** | 基于委托的代理同样绕过拦截器（Spring AOP 声明式事务自调用失效即源于此，见 [认识 Spring Boot](../spring-boot/intro.md)） |

### JDK `Proxy` 关键边界与示例

编写 `InvocationHandler` 时有两个高频细节容易遗漏。

1. **必须解包 `InvocationTargetException`**：`method.invoke(target, args)` 抛出 `InvocationTargetException` 后，如果直接向外抛而不是 `throw e.getCause()`，且接口签名未声明该受检异常，JVM 代理层会将其再次包装成 `UndeclaredThrowableException`，掩盖真实业务异常。
2. **内部自调用不会触发代理**：如下方 `payAndNotify()` 内部直接调用 `this.pay(...)`，`this` 指向未包裹的 `DefaultPaymentService` 实例，不会再次进入 `AuditHandler`。此外，`Object` 的 `equals`、`hashCode`、`toString` 也会路由给 `InvocationHandler`，需要时可按 `method.getDeclaringClass() == Object.class` 单独分流。

```java title="DynamicProxyDemo.java"
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;

public class DynamicProxyDemo {
    interface PaymentService {
        String pay(String orderId, int cents);
        String payAndNotify(String orderId, int cents);
    }

    static class DefaultPaymentService implements PaymentService {
        @Override
        public String pay(String orderId, int cents) {
            if (cents <= 0) {
                throw new IllegalArgumentException("amount must be positive");
            }
            return "PAID:" + orderId + ":" + cents;
        }

        @Override
        public String payAndNotify(String orderId, int cents) {
            // this 指向真实目标对象，内部自调用不会再次经过外层代理拦截器
            return this.pay(orderId, cents) + " [notified]";
        }
    }

    static class AuditHandler implements InvocationHandler {
        private final Object target;

        AuditHandler(Object target) {
            this.target = target;
        }

        @Override
        public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
            System.out.println("[AUDIT] enter " + method.getName());
            try {
                return method.invoke(target, args);
            } catch (InvocationTargetException e) {
                // 必须解包真实异常，避免向调用方泄漏 InvocationTargetException 或 UndeclaredThrowableException
                throw e.getCause();
            }
        }
    }

    public static void main(String[] args) {
        PaymentService raw = new DefaultPaymentService();
        PaymentService proxy = (PaymentService) Proxy.newProxyInstance(
                PaymentService.class.getClassLoader(),
                new Class<?>[]{PaymentService.class},
                new AuditHandler(raw));

        System.out.println("Proxy class : " + proxy.getClass().getName());
        System.out.println("Result 1    : " + proxy.pay("ORD-1", 500));
        System.out.println("Result 2    : " + proxy.payAndNotify("ORD-2", 800));

        try {
            proxy.pay("ORD-3", -10);
        } catch (IllegalArgumentException e) {
            System.out.println("Caught real : " + e.getClass().getSimpleName() + " - " + e.getMessage());
        }
    }
}
```

**输出**

```text
Proxy class : $Proxy0
[AUDIT] enter pay
Result 1    : PAID:ORD-1:500
[AUDIT] enter payAndNotify
Result 2    : PAID:ORD-2:800 [notified]
[AUDIT] enter pay
Caught real : IllegalArgumentException - amount must be positive
```

## 注解、元注解与运行时解析

### 注解的本质与核心元注解

`@interface` 定义的注解本质上是隐式继承 `java.lang.annotation.Annotation` 的特殊接口，其属性值仅允许基本类型、`String`、`Class`、枚举、其他注解以及这些类型的一维数组（不能为 `null`）。

当通过反射调用 `getAnnotation(...)` 时，JVM 读取类文件中的 `RuntimeVisibleAnnotations` 属性并返回一个动态代理对象来承接注解属性读取。

| 元注解 | 可选值与作用 | 关键边界 |
| :--- | :--- | :--- |
| `@Retention` | `SOURCE`（仅源码，编译丢弃）、`CLASS`（默认，写入 `.class` 但运行期不加载）、`RUNTIME`（保留到运行期可供反射读取） | 忘记显式声明 `@Retention(RetentionPolicy.RUNTIME)` 时，运行期反射始终返回 `null` |
| `@Target` | 限定适用位置：`TYPE`、`FIELD`、`METHOD`、`PARAMETER`、`CONSTRUCTOR`、`RECORD_COMPONENT`、`TYPE_USE` 等 | 明确收窄目标范围可在编译期阻止误标注 |
| `@Inherited` | 标记注解可沿类继承链传递给子类 | **仅对类上注解沿 `extends` 生效**；对接口实现（`implements`）和方法重写均**不生效** |
| `@Repeatable` | 指定容器注解，允许同一位置重复标注多次 | 重复标注多个时，字节码会自动打包进容器注解；必须用 `getAnnotationsByType(...)` 读取 |
| `@Documented` | 将该注解包含进 Javadoc 文档 | 仅影响文档生成，无运行时效果 |

### 运行时注解与可重复注解解析示例

```java title="AnnotationRuntimeDemo.java"
import java.lang.annotation.ElementType;
import java.lang.annotation.Repeatable;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.lang.reflect.Method;
import java.util.Arrays;
import java.util.Comparator;

public class AnnotationRuntimeDemo {
    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface Route {
        String method() default "GET";
        String path();
    }

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface AuditTags {
        AuditTag[] value();
    }

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @Repeatable(AuditTags.class)
    @interface AuditTag {
        String value();
    }

    static class OrderController {
        @Route(path = "/orders")
        @AuditTag("read")
        public String listOrders() {
            return "order-list";
        }

        @Route(method = "POST", path = "/orders")
        @AuditTag("write")
        @AuditTag("finance")
        public String createOrder() {
            return "order-created";
        }
    }

    public static void main(String[] args) throws Exception {
        OrderController controller = new OrderController();
        Method[] methods = OrderController.class.getDeclaredMethods();
        Arrays.sort(methods, Comparator.comparing(Method::getName));

        for (Method m : methods) {
            Route route = m.getAnnotation(Route.class);
            if (route == null) {
                continue;
            }
            // 可重复注解必须通过 getAnnotationsByType 读取，单个 getAnnotation(AuditTag.class) 在多注解时会返回 null
            AuditTag single = m.getAnnotation(AuditTag.class);
            AuditTag[] allTags = m.getAnnotationsByType(AuditTag.class);
            String tagNames = Arrays.stream(allTags).map(AuditTag::value).toList().toString();
            Object resp = m.invoke(controller);
            System.out.printf("%-4s %-8s -> %-13s | getAnnotation=%-5s | allTags=%s%n",
                    route.method(), route.path(), resp, (single != null), tagNames);
        }
    }
}
```

**输出**

```text
POST /orders  -> order-created | getAnnotation=false | allTags=[write, finance]
GET  /orders  -> order-list    | getAnnotation=true  | allTags=[read]
```

> 在启动时扫描注解和在每次请求时扫描，成本相差很大。对一组固定的处理器，可以在启动时解析一次，把对应关系保存起来。

## 反射性能成本与 `MethodHandles` / `VarHandle`

### 反射开销来源与 JDK 18+ 底层重构（JEP 416）

反射调用慢于直接方法调用，开销主要集中在四个环节。

1. **成员查找与防御性拷贝**：每次调用 `getDeclaredMethod(...)` / `getFields()` 都会扫描元数据并复制新的 `Method`/`Field` 实例，**热点路径必须缓存查找结果**。
2. **可变参包装与装箱拆箱**：`Method.invoke(Object obj, Object... args)` 每次调用都需要构造 `Object[]` 参数数组并对基本类型执行装箱和拆箱。
3. **JIT 内联受限**：动态目标方法难以像普通虚调用点那样稳定内联，逃逸分析与标量替换随之失效。
4. **权限校验成本**：未缓存访问状态或跨类反复校验时会引入额外分支。

在 **JDK 18（JEP 416）及 JDK 21** 中，OpenJDK 移除了沿用多年的 `Inflation` 动态字节码访问器生成机制，将 `java.lang.reflect` 的 `Method`/`Field`/`Constructor` 调用统一重构到底层的 **`java.lang.invoke.MethodHandle`** 之上，显著降低了首次调用的冷启动与元空间开销，但 API 层的 `Object[]` 装箱和动态目标限制依然存在。

### `MethodHandles` 与 `VarHandle` 核心特性

`java.lang.invoke` 提供了更贴近 JVM 字节码指令语义的低开销动态调用设施。

- **查找期一次性鉴权**：`MethodHandles.lookup()` 基于调用方类生成带访问权限的查找对象（`MethodHandles.publicLookup()` 仅限公开类与成员。跨类访问私有成员需配合 `MethodHandles.privateLookupIn(...)` 及模块 `opens`）。访问权限只在查找 `MethodHandle` 时检查一次，执行期不再重复检查。
- **`invokeExact` vs `invoke`**：`invokeExact(...)` 要求调用点实参与接收返回值的静态类型与 `MethodType` 严格一致，无装箱和类型适配。当 `MethodHandle` 存放在 **`static final`** 字段中时，HotSpot C2 编译器能将其视为编译期常量直接内联，性能接近原生直接调用。`invoke(...)` 则允许自动装箱、拆箱与向上转型适配，语义更宽松但开销略高。
- **`VarHandle`（JDK 9+）**：面向字段与数组元素的强类型句柄，既无装箱开销，又原生提供 `getVolatile`、`setRelease`、`getAcquire`、`compareAndSet` 等 JMM 内存有序性操作，是现代 JDK 替代 `sun.misc.Unsafe` 的标准方案。

```java title="MethodHandleAndVarHandleDemo.java"
import java.lang.invoke.MethodHandle;
import java.lang.invoke.MethodHandles;
import java.lang.invoke.MethodType;
import java.lang.invoke.VarHandle;

public class MethodHandleAndVarHandleDemo {
    static class Counter {
        private int value = 10;

        private int add(int delta) {
            value += delta;
            return value;
        }
    }

    private static final MethodHandle ADD_HANDLE;
    private static final VarHandle VALUE_HANDLE;

    static {
        try {
            // 在类初始化阶段一次性完成权限校验与句柄解析，便于 JIT 内联优化
            MethodHandles.Lookup lookup =
                    MethodHandles.privateLookupIn(Counter.class, MethodHandles.lookup());
            ADD_HANDLE = lookup.findVirtual(
                    Counter.class, "add", MethodType.methodType(int.class, int.class));
            VALUE_HANDLE = lookup.findVarHandle(Counter.class, "value", int.class);
        } catch (ReflectiveOperationException e) {
            throw new ExceptionInInitializerError(e);
        }
    }

    public static void main(String[] args) throws Throwable {
        Counter counter = new Counter();

        // invokeExact 要求参数和返回值静态类型与 MethodType 完全一致，无装箱开销
        int afterAdd = (int) ADD_HANDLE.invokeExact(counter, 5);
        System.out.println("invokeExact result : " + afterAdd);

        // VarHandle 提供无装箱字段读写及 JMM 原子语义（如 compareAndSet）
        boolean casOk = VALUE_HANDLE.compareAndSet(counter, 15, 20);
        int current = (int) VALUE_HANDLE.getVolatile(counter);
        System.out.println("CAS 15 -> 20 ok?   : " + casOk + ", volatile value=" + current);
    }
}
```

**输出**

```text
invokeExact result : 15
CAS 15 -> 20 ok?   : true, volatile value=20
```

## 注意事项

接口方法上有注解，并不保证同名的实现方法上也有。拿到 `Method` 后先打印 `getDeclaringClass()`，确认检查的是哪个声明。

这点在使用 JDK 动态代理时尤其容易遇到。代理把接口方法传给调用处理器，若业务注解只标在实现方法上，就需要到目标类里查对应签名。

## 习题

??? question "习题 1　排查 JDK 动态代理的 `UndeclaredThrowableException` 与自调用漏拦截"

    某团队用 JDK 动态代理实现接口耗时与异常审计，却在线上遇到两个现象。
    1. 目标实现类抛出自定义受检异常 `QuotaExceededException`（接口方法签名已声明 `throws QuotaExceededException`），但调用方实际捕到的却是 `UndeclaredThrowableException`；
    2. 接口方法 `batchSubmit()` 在实现类内部循环调用 `this.submitOne(item)`，审计日志只打印了 `batchSubmit`，完全没有记录 `submitOne`。

    请分别解释原因并给出修正方式。

    ??? note "参考解答"

        1. **`UndeclaredThrowableException` 成因**：`InvocationHandler.invoke` 内部直接执行 `return method.invoke(target, args);` 而未捕获 `InvocationTargetException`。当目标方法抛出 `QuotaExceededException` 时，`method.invoke` 会把它包装成受检异常 `InvocationTargetException` 抛出。接口方法签名中并没有声明 `throws InvocationTargetException`，于是代理类按规范将其二次包装为 `UndeclaredThrowableException`。
           - 修复：在 `InvocationHandler` 中显式捕获 `InvocationTargetException` 并重新抛出原始异常 `throw e.getCause();`。
        2. **自调用漏拦截成因**：代理对象只包裹了目标实例的外层调用入口。进入真实实现类的 `batchSubmit()` 后，`this` 指向的是未经过代理的原始对象，调用 `this.submitOne(item)` 不会重新经过 `Proxy`。
           - 修复：将需要被拦截的细粒度逻辑拆分到独立协作者 Bean/组件中通过接口调用，避免在同一个类内部依赖自调用触发代理切面。

??? question "习题 2　判断 `@Inherited` 与 `@Repeatable` 的反射可见性"

    假设存在如下声明。
    - `@Role("admin")` 标注了 `@Retention(RUNTIME)` 与 `@Inherited`，同时修饰接口 `BaseApi` 和父类 `AbstractService` 的 `execute()` 方法；
    - `OrderService extends AbstractService implements BaseApi` 重写了 `execute()` 且未再标注 `@Role`；
    - 方法 `audit()` 上连续标注了两个可重复注解 `@Tag("a")` 和 `@Tag("b")`。

    请回答。
    1. `OrderService.class.getAnnotation(Role.class)` 能否拿到 `BaseApi` 上的 `@Role`？
    2. `OrderService.class.getMethod("execute").getAnnotation(Role.class)` 能否拿到父类方法上的 `@Role`？
    3. `audit()` 方法调用 `getAnnotation(Tag.class)` 与 `getAnnotationsByType(Tag.class)` 分别返回什么？

    ??? note "参考解答"

        1. **不能**。`@Inherited` 仅对**类到子类的 `extends` 继承链**生效，类实现接口（`implements`）或接口继承接口时不会自动继承类级别注解。
        2. **不能**。`@Inherited` 对**方法重写**同样不生效，子类重写 `execute()` 后，直接对子类 `Method` 调用 `getAnnotation(Role.class)` 会返回 `null`（Spring 等框架的 `AnnotatedElementUtils` 是通过显式递归向上搜索父类与接口实现的）。
        3. `audit()` 上同时存在两个 `@Tag` 时，编译器会将其合并包装为容器注解 `@Tags({@Tag("a"), @Tag("b")})`。因此 `getAnnotation(Tag.class)` 返回 **`null`**，只有调用 `getAnnotationsByType(Tag.class)` 才能自动解包容器并返回包含 `"a"` 和 `"b"` 的 `Tag[]` 数组。

??? question "习题 3　基于缓存 `MethodHandle` 实现通用属性读取器，并解释模块封装边界"

    1. 编写一个基于 `ConcurrentHashMap<String, MethodHandle>` 缓存的通用读取方法 `readComponent(Object target, String name)`，通过 `MethodHandles.publicLookup()` 查找公开无参访问方法（如 Record 访问器）并适配为 `(Object) -> Object` 统一调用。
    2. 说明为何将 `MethodHandle` 存入 `static final` 或缓存表显著快于每次调用 `Class.getMethod().invoke()`，以及为何在 JDK 21 中对 `String.class.getDeclaredField("value")` 调用 `setAccessible(true)` 会失败。

    ??? note "参考解答"

        1. 参考实现（注意目标类型必须为 `public`，否则 `publicLookup()` 会在查找期拒绝访问）：

        ```java title="Exercise3GetterCacheDemo.java"
        import java.lang.invoke.MethodHandle;
        import java.lang.invoke.MethodHandles;
        import java.lang.invoke.MethodType;
        import java.util.concurrent.ConcurrentHashMap;
        import java.util.concurrent.ConcurrentMap;

        public class Exercise3GetterCacheDemo {
            public record Product(String sku, int price) {}

            private static final ConcurrentMap<String, MethodHandle> CACHE = new ConcurrentHashMap<>();

            static Object readComponent(Object target, String name) throws Throwable {
                Class<?> type = target.getClass();
                String key = type.getName() + "#" + name;
                MethodHandle mh = CACHE.computeIfAbsent(key, k -> {
                    try {
                        MethodHandles.Lookup lookup = MethodHandles.publicLookup();
                        var method = type.getMethod(name);
                        MethodHandle raw = lookup.findVirtual(
                                type, name, MethodType.methodType(method.getReturnType()));
                        // 适配为通用签名 (Object) -> Object，便于调用点用 invokeExact 统一执行
                        return raw.asType(MethodType.methodType(Object.class, Object.class));
                    } catch (ReflectiveOperationException e) {
                        throw new IllegalArgumentException("Cannot resolve accessor: " + key, e);
                    }
                });
                return mh.invokeExact(target);
            }

            public static void main(String[] args) throws Throwable {
                Product p = new Product("SKU-21", 199);
                System.out.println("sku   = " + readComponent(p, "sku"));
                System.out.println("price = " + readComponent(p, "price"));
                System.out.println("cache = " + CACHE.size());
            }
        }
        ```

        **输出**

        ```text
        sku   = SKU-21
        price = 199
        cache = 2
        ```

        2. **性能与封装原理解释**：
           - 缓存 `MethodHandle` 避免了每次调用重复扫描元数据、复制 `Method` 对象与分配可变参 `Object[]` 数组。若是 `static final MethodHandle` 配合精确签名 `invokeExact`，JIT 还可以将其常量折叠并内联。
           - JDK 17+（JEP 403）强制封装了 JDK 内部模块，`java.base` 模块仅 `exports java.lang` 而不对其 `opens`，因此未命名模块对 `String.value` 执行深度反射 `setAccessible(true)` 会直接抛出 `InaccessibleObjectException`。

## 参考资料

- [JDK 21 API: `java.lang.reflect` Package](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/reflect/package-summary.html)
- [JDK 21 API: `java.lang.reflect.Proxy`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/reflect/Proxy.html)
- [JDK 21 API: `java.lang.invoke.MethodHandles`](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/invoke/MethodHandles.html)
- [JEP 403: Strongly Encapsulate JDK Internals](https://openjdk.org/jeps/403)
- [JEP 416: Reimplement Core Reflection with Method Handles](https://openjdk.org/jeps/416)
