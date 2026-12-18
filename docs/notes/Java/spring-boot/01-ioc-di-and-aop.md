# IoC、依赖注入与 AOP

Spring 应用运行期间，业务代码几乎从不手动 `new` 服务层或数据访问层对象，也不在每个业务方法里手写日志、权限或事务开关。支撑这种编程模型的两块基石是**控制反转（IoC / Dependency Injection）**与**面向切面编程（AOP）**。本文以 **JDK 21**、**Spring Boot 3.4.x** 与 **Spring Framework 6.2.x（`jakarta.annotation.*`）** 为基准，系统拆解容器体系、依赖注入取舍、Bean 生命周期、三级缓存循环依赖原理、动态代理机制与同类自调用失效问题。

## IoC 容器层次：`BeanFactory` 与 `ApplicationContext`

控制反转（Inversion of Control）的核心变化在于对象创建与协作关系装配权的转移：不再由调用方主动构造依赖，而是由容器解析元数据（注解、Java `@Configuration` 类等）生成 `BeanDefinition`，再统一负责实例化、依赖装配、拦截增强与销毁。依赖注入（DI）是 IoC 最常用的实现形态。

Spring 容器体系有两个核心接口：`BeanFactory` 与 `ApplicationContext`。后者继承自 `ListableBeanFactory` 与 `HierarchicalBeanFactory`，是实际业务开发的标准入口。

| 对比维度 | `BeanFactory`（基础容器） | `ApplicationContext`（高级应用上下文） |
| :--- | :--- | :--- |
| 核心实现类 | `DefaultListableBeanFactory` | `AnnotationConfigApplicationContext`、`AnnotationConfigServletWebServerApplicationContext` |
| 单例 Bean 初始化时机 | 延迟加载（首次调用 `getBean` 时才实例化） | 启动阶段 `refresh()` 中预实例化所有非懒加载单例，配置错误尽早暴露 |
| 扩展处理器注册 | 需手动编码调用 `addBeanPostProcessor` 注册 | 自动扫描并注册 `BeanFactoryPostProcessor`、`BeanPostProcessor` |
| 企业级附加能力 | 仅负责基础对象工厂与依赖查找 | 聚合 `EnvironmentCapable`（配置环境）、`ApplicationEventPublisher`（事件发布）、`MessageSource`（国际化）与 `ResourcePatternResolver`（通配符资源加载） |
| 典型使用场景 | 极度内存受限环境或框架内部底层组装 | 绝大多数 Spring 与 Spring Boot 生产应用 |

在基于 Servlet 的 Spring Boot Web 应用中，`SpringApplication.run(...)` 会创建 `AnnotationConfigServletWebServerApplicationContext`，并在 `AbstractApplicationContext.refresh()` 模板方法内按确定顺序完成：刷新内部 `DefaultListableBeanFactory`、执行 `BeanFactoryPostProcessor`（如解析 `@Configuration` 与自动配置导入）、注册全部 `BeanPostProcessor`（含 AOP 代理创建器）、初始化内嵌 Web 容器，最后预实例化所有业务单例 Bean。

## 依赖注入方式与构造器注入优势

Spring 支持三种依赖注入方式：**构造器注入**、**Setter / 方法注入**与**字段注入（`@Autowired` 标注在字段上）**。

| 对比维度 | 构造器注入（推荐） | Setter 注入 | 字段注入（不推荐） |
| :--- | :--- | :--- | :--- |
| 不可变性与线程安全 | 依赖字段可声明为 `private final`，享受 JMM 对 `final` 字段的安全发布保证 | 字段无法声明为 `final`，运行期可被二次修改 | 字段无法声明为 `final`，需反射破除 `private` 限制 |
| 完整状态保证 | 构造完成即拥有全部必需依赖，杜绝半初始化引发的 `NullPointerException` | 漏调 setter 时仅在运行期触发空指针 | 脱离容器直接 `new` 时字段全为 `null` |
| 单元测试友好性 | 直接 `new OrderService(mockRepo, mockClock)`，零容器启动开销 | 需逐个调用 setter 装配 | 必须依赖反射工具或启动 Spring/Mockito 注解框架 |
| 循环依赖与坏味道检测 | 构造器循环依赖会在启动期立即报错，同时参数过多直接暴露类职责过重 | 易被掩盖，直到设计僵化 | 极易隐藏循环依赖和膨胀的十余个依赖字段 |
| 适用场景 | 所有必需依赖（绝大多数业务场景） | 可选依赖或带合理默认值的可重构配置 | 仅限测试类中的 `@Autowired` 或极少数框架桥接代码 |

从 Spring Framework 4.3 开始，若一个 Bean 类**只有一个构造器**，可以省略构造器上的 `@Autowired` 注解，容器会自动采用该构造器完成依赖解析。

### 多实现冲突与按需获取

当容器中存在同一接口的多个实现 Bean 时，仅按类型注入会触发 `NoUniqueBeanDefinitionException`。Spring 提供了四种清晰的消解策略：

```java title="NotificationDispatcher.java（Spring Boot 3.4 依赖消解示例）"
package cn.kosmigen.ioc;

import java.util.List;
import java.util.Map;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Component;
import org.springframework.stereotype.Service;

interface Notifier {
    void send(String target, String message);
}

@Component("emailNotifier")
@Primary
class EmailNotifier implements Notifier {
    @Override
    public void send(String target, String message) {}
}

@Component("smsNotifier")
class SmsNotifier implements Notifier {
    @Override
    public void send(String target, String message) {}
}

@Service
public class NotificationDispatcher {
    private final Notifier defaultNotifier;              // 命中 @Primary 的 EmailNotifier
    private final Notifier urgentNotifier;               // 通过 @Qualifier 精确指定 Bean 名称
    private final List<Notifier> allNotifiers;           // 注入所有实现，按 @Order / Ordered 排序
    private final Map<String, Notifier> notifierByName;  // Key 为 Bean 名称，适合策略路由
    private final ObjectProvider<SmsNotifier> lazySms;   // 延迟或可选获取，缺失时返回 null 而不报错

    public NotificationDispatcher(
            Notifier defaultNotifier,
            @Qualifier("smsNotifier") Notifier urgentNotifier,
            List<Notifier> allNotifiers,
            Map<String, Notifier> notifierByName,
            ObjectProvider<SmsNotifier> lazySms) {
        this.defaultNotifier = defaultNotifier;
        this.urgentNotifier = urgentNotifier;
        this.allNotifiers = allNotifiers;
        this.notifierByName = notifierByName;
        this.lazySms = lazySms;
    }

    public void notifyIfSmsAvailable(String phone, String text) {
        lazySms.ifAvailable(sms -> sms.send(phone, text));
    }
}
```

利用 `Map<String, Notifier>` 或 `List<Notifier>` 可以在不修改调度器源码的情况下动态扩展新策略实现；使用 `ObjectProvider<T>` 则比 `@Autowired(required = false)` 更契合构造器注入，既保留了 `final` 字段，又能在目标 Bean 不存在或属于原型作用域时安全按需获取。

## Bean 作用域与完整生命周期回调

### 作用域模型与单例注入原型陷阱

Spring Bean 默认作用域为 `singleton`——这里的单例是指**每个 Spring IoC 容器实例中每个 Bean 定义对应唯一一个共享实例**，而非 JVM 进程级静态单例。因此无状态服务组件（Controller、Service、Repository）可以安全共享，**严禁在单例 Bean 的成员变量中保存用户级可变请求状态**。

| 作用域名称 | 常量 / 声明 | 实例存活范围 | 容器是否管理销毁回调 |
| :--- | :--- | :--- | :--- |
| `singleton` | 默认值 | 每个 `ApplicationContext` 唯一一份 | 是 |
| `prototype` | `@Scope("prototype")` | 每次注入或 `getBean` 都新建一个实例 | 否（交由调用方管理，避免容器内存泄漏） |
| `request` | `@RequestScope` | 每次 HTTP 请求独立一份（Web 环境） | 是（请求结束时销毁） |
| `session` | `@SessionScope` | 每个 HTTP Session 独立一份（Web 环境） | 是（Session 失效时销毁） |
| `application` | `@ApplicationScope` | 整个 `ServletContext` 生命周期（Web 环境） | 是 |

当一个 `singleton` Bean 直接通过构造器注入一个 `prototype` Bean 时，注入动作只在单例初始化时发生一次，此后无论业务方法调用多少次，用到的都是最初注入的那同一个原型实例，原型语义实质失效。解决该问题有三种方式：

1. **注入 `ObjectProvider<PrototypeBean>`（推荐）**：每次在方法内部调用 `provider.getObject()` 向容器申请新实例，零代理开销且类型清晰。
2. **`@Scope(value = "prototype", proxyMode = ScopedProxyMode.TARGET_CLASS)`**：让容器注入一个动态代理壳，每次调用代理方法时委派获取新实例（注意方法内连续两次调用代理方法会拿到两个不同实例）。
3. **`@Lookup` 方法注入**：容器通过 CGLIB 覆盖抽象或空方法返回新实例，但会让类结构依赖框架子类化。

### Bean 完整生命周期与扩展回调

理解 Bean 从元信息到销毁的全路径，是排查“为什么 `@PostConstruct` 里 AOP 没生效”“为什么 `@Value` 在构造器里为 `null`”的关键。

```mermaid
flowchart TD
    DEF["加载并合并 BeanDefinition"] -->|"BeanFactoryPostProcessor 可修改元数据"| INST["实例化 createBeanInstance (执行构造器)"]
    INST -->|"三级缓存提前曝光工厂"| POP["属性填充 populateBean (依赖注入 / @Value)"]
    POP --> AWARE["Aware 接口回调 (BeanNameAware / ApplicationContextAware)"]
    AWARE --> BPP_BEFORE["BeanPostProcessor.postProcessBeforeInitialization"]
    BPP_BEFORE --> INIT["初始化回调: @PostConstruct -> InitializingBean -> initMethod"]
    INIT --> BPP_AFTER["BeanPostProcessor.postProcessAfterInitialization (AOP 代理在此织入)"]
    BPP_AFTER --> READY["注册进一级缓存，就绪供业务使用"]
    READY -->|"容器优雅关闭 context.close()"| DESTROY["销毁回调: @PreDestroy -> DisposableBean -> destroyMethod"]
```

生命周期中有四个高频细节需要牢记：

- **回调执行先后**：初始化阶段严格遵循 `@PostConstruct`（由 `CommonAnnotationBeanPostProcessor` 在 `postProcessBeforeInitialization` 中触发） → `InitializingBean.afterPropertiesSet()` → `@Bean(initMethod = "...")`；销毁阶段遵循 `@PreDestroy` → `DisposableBean.destroy()` → `@Bean(destroyMethod = "...")`。
- **构造器与字段注入时机**：若使用字段注入，执行构造器时依赖字段仍为 `null`，不能在构造器里访问它们；改用构造器注入后即可直接在构造器中完成参数校验，复杂外部连接初始化则放到 `@PostConstruct` 或 `SmartLifecycle` 中。
- **AOP 代理织入时机**：正常无循环依赖路径下，`AbstractAutoProxyCreator` 在 `postProcessAfterInitialization` 阶段才把原始对象包装为代理对象。因此 `@PostConstruct` 内部调用本类其他带 `@Transactional` 或切面的方法时，代理尚未生效。
- **应用级启动就绪钩子**：若希望在所有 Bean 初始化、AOP 代理全部创建完毕且容器刷新后再执行预热逻辑，应使用 `ApplicationRunner`、`CommandLineRunner` 或监听 `ApplicationReadyEvent`，而非在某个 Bean 的 `@PostConstruct` 里阻塞启动流程。

## 循环依赖与三级缓存原理

当 Bean A 依赖 Bean B、Bean B 同时又依赖 Bean A 时，就构成循环依赖。不同注入方式下的可解性截然不同：

- **构造器循环依赖**：实例化 A 需要先传入成品 B，实例化 B 又需要先传入成品 A，双方连对象堆内存都无法先完成分配，Spring 容器在构造阶段无法通过缓存破解，只能直接抛出 `BeanCurrentlyInCreationException`。
- **属性 / Setter 循环依赖**：对象可以先通过无参构造器分配内存（半成品状态），再填充属性。Spring 在 `DefaultSingletonBeanRegistry` 中通过**三级缓存**支撑这种场景。

### 为什么必须设计三级缓存

`DefaultSingletonBeanRegistry` 维护了三个核心 `Map`：

| 缓存级别 | 源码字段名 | 存放内容 | 核心职责 |
| :--- | :--- | :--- | :--- |
| 一级缓存 | `singletonObjects` | 初始化完毕的成品单例 Bean | 常规 `getBean` 命中入口，直接对外提供服务 |
| 二级缓存 | `earlySingletonObjects` | 尚未完成属性填充或初始化的早期单例引用 | 缓存由三级工厂产出的早期对象（或早期代理），防止多处循环引用重复创建代理 |
| 三级缓存 | `singletonFactories` | `ObjectFactory<?>` 函数式对象工厂 | 延迟决策机制：仅当发生循环依赖时才触发 `getEarlyBeanReference` 生成早期代理 |

很多资料会追问：**去掉三级缓存，只在实例化后直接把对象放进二级缓存不行吗？**

答案取决于 **AOP 动态代理**。如果 Bean A 没有切面增强，二级缓存确实够用；但如果 Bean A 需要被 AOP 代理（例如带有 `@Transactional` 或自定义切面），注入给 B 的必须是 **A 的代理对象**而不是原始目标对象，否则 B 后续调用 A 时事务和切面将全部丢失。

倘若没有三级缓存，容器只剩下两种糟糕选择：要么不提前代理导致注入错误对象，要么在所有 Bean 刚实例化完毕时就无条件提前创建代理——这会打破“先完成属性填充和初始化回调、再在 `postProcessAfterInitialization` 统一织入代理”的标准生命周期约定。引入三级缓存 `ObjectFactory` 后，系统获得了**按需延迟代理**的能力：

- **没有循环依赖（绝大多数 Bean）**：三级缓存工厂永远不会被触发，Bean 走完完整初始化流程后，在 `postProcessAfterInitialization` 阶段统一创建代理并写入一级缓存。
- **发生循环依赖**：B 填充属性回查 A 时，从三级缓存取出 A 的工厂并执行 `SmartInstantiationAwareBeanPostProcessor.getEarlyBeanReference`，提前创建 A 的代理对象并升级到二级缓存；待 A 完成后续初始化，容器检查到 A 已生成过早期代理，跳过重复包装，直接将二级缓存里同一个代理实例升格至一级缓存，保证全局引用同一对象。

```mermaid
flowchart TD
    S1["1. 实例化 A，向三级缓存注册 A 的 ObjectFactory"] --> S2["2. A 填充属性，请求依赖 B"]
    S2 --> S3["3. 实例化 B，向三级缓存注册 B 的 ObjectFactory"]
    S3 --> S4["4. B 填充属性，回查正在创建中的 A"]
    S4 -->|"依次查一二级未命中，命中三级工厂"| S5["5. 执行 A 的 getEarlyBeanReference 生成早期代理，移入二级缓存并移除三级工厂"]
    S5 --> S6["6. B 获得 A 的代理，完成初始化与正常后置代理，注册进一级缓存"]
    S6 --> S7["7. A 拿到成品 B 完成填充；检测到已提前代理则跳过重复代理，将二级缓存的 A 升格进一级缓存"]
```

下面的纯 JDK 21 独立程序完整还原了三级缓存与早期代理协同工作机制，可直接使用 `javac` 与 `java` 运行验证：

```java title="ThreeLevelCacheDemo.java"
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;

public class ThreeLevelCacheDemo {

    interface OrderApi {
        String create(String item);
    }

    interface PaymentApi {
        String pay(String orderId);
    }

    static class OrderServiceImpl implements OrderApi {
        PaymentApi paymentApi;

        @Override
        public String create(String item) {
            return "Order(" + item + ") -> " + paymentApi.pay("ORD-100");
        }
    }

    static class PaymentServiceImpl implements PaymentApi {
        OrderApi orderApi;

        @Override
        public String pay(String orderId) {
            return "Paid(" + orderId + "), orderBean=" + orderApi.getClass().getSimpleName();
        }
    }

    static final class MiniContainer {
        // 一级缓存：完成初始化的成品单例
        private final Map<String, Object> singletonObjects = new HashMap<>();
        // 二级缓存：提前曝光的早期引用（可能是原始对象或提前生成的代理）
        private final Map<String, Object> earlySingletonObjects = new HashMap<>();
        // 三级缓存：对象工厂，仅在发生循环依赖时按需触发早期代理创建
        private final Map<String, Supplier<Object>> singletonFactories = new HashMap<>();
        private final Set<String> singletonsCurrentlyInCreation = new HashSet<>();
        private final Set<String> earlyProxyReferences = new HashSet<>();

        Object getSingleton(String beanName) {
            Object bean = singletonObjects.get(beanName);
            if (bean == null && singletonsCurrentlyInCreation.contains(beanName)) {
                bean = earlySingletonObjects.get(beanName);
                if (bean == null) {
                    Supplier<Object> factory = singletonFactories.remove(beanName);
                    if (factory != null) {
                        bean = factory.get();
                        earlySingletonObjects.put(beanName, bean);
                    }
                }
            }
            return bean;
        }

        Object getBean(String beanName) {
            Object existing = getSingleton(beanName);
            if (existing != null) {
                return existing;
            }
            return createBean(beanName);
        }

        private Object createBean(String beanName) {
            singletonsCurrentlyInCreation.add(beanName);
            System.out.println("[1-实例化] " + beanName);
            Object rawBean = switch (beanName) {
                case "orderService" -> new OrderServiceImpl();
                case "paymentService" -> new PaymentServiceImpl();
                default -> throw new IllegalArgumentException("Unknown bean: " + beanName);
            };

            // 放入三级缓存工厂，不立刻创建代理
            singletonFactories.put(beanName, () -> getEarlyBeanReference(beanName, rawBean));

            // 2-属性注入（可能触发循环依赖）
            System.out.println("[2-属性填充] " + beanName);
            if (rawBean instanceof OrderServiceImpl o) {
                o.paymentApi = (PaymentApi) getBean("paymentService");
            } else if (rawBean instanceof PaymentServiceImpl p) {
                p.orderApi = (OrderApi) getBean("orderService");
            }

            // 3-初始化后置处理（若未提前生成早期代理，在此统一创建代理）
            Object exposedObject = rawBean;
            if (!earlyProxyReferences.contains(beanName)) {
                exposedObject = wrapIfNecessary(beanName, rawBean, "正常初始化后置阶段");
            } else {
                exposedObject = earlySingletonObjects.get(beanName);
                System.out.println("[3-跳过重复代理] " + beanName + " 已在循环依赖时生成早期代理");
            }

            // 4-升级为一级缓存成品，并清理二、三级缓存
            singletonObjects.put(beanName, exposedObject);
            earlySingletonObjects.remove(beanName);
            singletonFactories.remove(beanName);
            singletonsCurrentlyInCreation.remove(beanName);
            System.out.println("[4-注册一级缓存] " + beanName + " -> " + exposedObject.getClass().getSimpleName());
            return exposedObject;
        }

        private Object getEarlyBeanReference(String beanName, Object rawBean) {
            earlyProxyReferences.add(beanName);
            return wrapIfNecessary(beanName, rawBean, "三级缓存提前曝光阶段");
        }

        private Object wrapIfNecessary(String beanName, Object target, String phase) {
            Class<?>[] interfaces = target.getClass().getInterfaces();
            if (interfaces.length == 0) {
                return target;
            }
            System.out.println("  -> 创建 JDK 代理: " + beanName + " (" + phase + ")");
            InvocationHandler handler = (Object proxy, Method method, Object[] args) -> {
                System.out.println("  [AOP拦截] " + beanName + "." + method.getName());
                return method.invoke(target, args);
            };
            return Proxy.newProxyInstance(target.getClass().getClassLoader(), interfaces, handler);
        }
    }

    public static void main(String[] args) {
        MiniContainer container = new MiniContainer();
        OrderApi orderApi = (OrderApi) container.getBean("orderService");
        System.out.println("--- 发起业务调用 ---");
        System.out.println("结果: " + orderApi.create("Spring Boot 实战"));
    }
}
```

**输出**

```text
[1-实例化] orderService
[2-属性填充] orderService
[1-实例化] paymentService
[2-属性填充] paymentService
  -> 创建 JDK 代理: orderService (三级缓存提前曝光阶段)
  -> 创建 JDK 代理: paymentService (正常初始化后置阶段)
[4-注册一级缓存] paymentService -> $Proxy1
[3-跳过重复代理] orderService 已在循环依赖时生成早期代理
[4-注册一级缓存] orderService -> $Proxy0
--- 发起业务调用 ---
  [AOP拦截] orderService.create
  [AOP拦截] paymentService.pay
结果: Order(Spring Boot 实战) -> Paid(ORD-100), orderBean=$Proxy0
```

观察输出可以清楚看到：`orderService` 因为被回查才在三级缓存提前生成 `$Proxy0`，`paymentService` 没有被回查则在正常后置阶段生成 `$Proxy1`，最终双方持有的均为一致的代理引用。

> 从 Spring Boot 2.6 起（含 Spring Boot 3.4），`spring.main.allow-circular-references` 默认值已改为 `false`，容器一旦发现任何形式的循环依赖都会直接拒绝启动。遇到循环依赖时，首选重构设计（提取公共下层服务、引入 `ApplicationEventPublisher` 事件解耦），其次才是在局部构造参数上谨慎使用 `@Lazy`（注入延迟代理打破环路），不要盲目在全局开启允许循环依赖。

## Spring AOP 核心概念与动态代理机制

面向切面编程（AOP）用于将日志审计、性能指标、权限校验、声明式事务等横切关注点从核心业务逻辑中抽离出来。

### 切点表达式与五种通知类型

Spring AOP 基于运行期代理实现，**仅支持方法执行级别的连接点（Method Execution Join Point）**，不支持字段读写或构造器拦截（这些需要完整的 AspectJ 编译期或类加载期织入）。

| 通知注解 | 执行时机 | 能否控制目标方法是否执行或修改返回值 |
| :--- | :--- | :--- |
| `@Before` | 目标方法执行之前 | 仅可通过抛出异常中断；不能替换返回值 |
| `@AfterReturning` | 目标方法正常返回之后（可绑定 `returning` 参数） | 可读取返回值，不能直接替换返回值 |
| `@AfterThrowing` | 目标方法抛出匹配异常之后（可绑定 `throwing` 参数） | 只能观察或记录，异常仍会继续向上传播 |
| `@After` | 类似 `finally`，无论目标方法正常返回还是抛异常均执行 | 不能拦截异常或替换返回值 |
| `@Around` | 包围目标方法，显式调用 `ProceedingJoinPoint.proceed()` | 最强：可决定是否放行、修改入参、包裹计时、替换返回值或吞掉/转换异常 |

在 Spring Framework 5.2.7+（含 6.2）中，同一切面类内五种通知按统一嵌套规则运行：正常路径依次为 `@Around(前置)` → `@Before` → 目标方法 → `@AfterReturning` → `@After` → `@Around(后置)`；若目标方法抛出异常，则跳过 `@AfterReturning`，依次执行 `@AfterThrowing` → `@After` → `@Around` 的 `catch`/`finally` 块。多个切面同时命中同一方法时，通过 `@Order(较小整数)` 或 `Ordered` 控制外层包裹顺序——数值越小越靠外（前置通知先执行、后置通知后执行）。

常用切点指示符有三类：
- `execution(public * cn.kosmigen.service..*(..))`：按方法签名与包路径精确匹配；
- `@annotation(cn.kosmigen.aop.TimedOperation)`：只匹配显式标注了自定义注解的方法，业务意图清晰、重构不易误伤；
- `within(cn.kosmigen.service..*)`：匹配指定包或类型内的全部方法。

### JDK 动态代理 vs CGLIB 动态代理

Spring AOP 在运行期通过 `DefaultAopProxyFactory` 为目标 Bean 生成动态代理，底层提供两种代理技术（反射与 JDK 代理基础见 [反射、动态代理与注解](../02-core-libraries/07-reflection-and-annotations.md)）：

| 对比维度 | JDK 动态代理（`JdkDynamicAopProxy`） | CGLIB 动态代理（`ObjenesisCglibAopProxy`） |
| :--- | :--- | :--- |
| 前提条件 | 目标类必须实现至少一个接口 | 无需实现接口，通过生成目标类的子类实现 |
| 底层实现 | JDK 标准库 `java.lang.reflect.Proxy` + `InvocationHandler` | Spring 内嵌重打包的 `org.springframework.cglib`（基于 ASM 字节码生成） |
| 类型兼容性 | 代理类实现接口，**不能**强转为具体实现类类型 | 代理类是目标类子类，可按接口或具体类类型注入 |
| 语言限制 | 只能拦截接口声明的公开方法 | 不能代理 `final` 类，也不能拦截 `final`、`private` 或 `static` 方法 |
| Spring Boot 3.4 默认策略 | 仅在设置 `spring.aop.proxy-target-class=false` 且目标类实现了接口时选用 | **默认开启 `spring.aop.proxy-target-class=true`**，对普通类一律优先使用 CGLIB，避免按实现类注入时报错 |

以下是在 Spring Boot 3.4 中引入 `spring-boot-starter-aop` 后，基于自定义注解实现方法耗时审计的完整写法：

```xml title="pom.xml（AOP 依赖片段）"
<dependency>
  <groupId>org.springframework.boot</groupId>
  <artifactId>spring-boot-starter-aop</artifactId>
</dependency>
```

```java title="AuditTimingAspect.java"
package cn.kosmigen.aop;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import org.aspectj.lang.ProceedingJoinPoint;
import org.aspectj.lang.annotation.Around;
import org.aspectj.lang.annotation.Aspect;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

@Retention(RetentionPolicy.RUNTIME)
@Target(ElementType.METHOD)
public @interface TimedOperation {
    String value() default "";
}

@Aspect
@Component
@Order(10)
public class AuditTimingAspect {
    private static final Logger log = LoggerFactory.getLogger(AuditTimingAspect.class);

    @Around("@annotation(timed)")
    public Object measure(ProceedingJoinPoint joinPoint, TimedOperation timed) throws Throwable {
        long startNanos = System.nanoTime();
        String opName = timed.value().isEmpty()
                ? joinPoint.getSignature().toShortString()
                : timed.value();
        try {
            return joinPoint.proceed();
        } finally {
            long elapsedMs = (System.nanoTime() - startNanos) / 1_000_000L;
            log.info("op={} elapsedMs={}", opName, elapsedMs);
        }
    }
}
```

## 同类内部自调用（Self-Invocation）代理失效问题

基于代理模式的 Spring AOP 有一个极易在生产环境中引发事故的机制限制：**同一个 Bean 内部的方法直接调用本类另一个带切面注解的方法时，切面不会生效**。这一现象同样影响基于 Spring AOP 构建的 `@Transactional`（见 [声明式事务与数据访问](04-data-access-and-tx.md)）、`@Async` 与 `@Cacheable`。

### 失效的调用栈真相

当外部调用方持有 Spring 注入的 Bean 引用时，实际拿到的是**代理对象**；但一旦调用进入目标对象内部的方法体，方法里的 `findTitle(id)` 等价于 `this.findTitle(id)`——这里的 `this` 指向的是**原始目标对象本身**，根本不会重新经过代理拦截链。

```mermaid
flowchart LR
    CALLER["外部调用方 (Controller / 上层 Service)"] -->|"1. 调用代理 proxy.formatBanner()"| PROXY["AOP 代理对象 (Jdk / CGLIB Proxy)"]
    PROXY -->|"2. 委派给原始目标"| TARGET_A["Target.formatBanner()"]
    TARGET_A -->|"3. 内部直接 this.findTitle() 绕过代理"| TARGET_B["Target.findTitle() (切面/事务未触发)"]
```

下面的纯 JDK 21 程序用 `Proxy` 精确复现了外部调用命中通知、内部 `this` 自调用丢失通知，以及拆分为独立协作 Bean 后恢复拦截的全过程：

```java title="SelfInvocationProxyDemo.java"
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Set;

public class SelfInvocationProxyDemo {

    interface BookCatalog {
        String findTitle(long id);
        String formatBanner(long id);
    }

    static class BookCatalogImpl implements BookCatalog {
        @Override
        public String findTitle(long id) {
            return "Spring Boot 指南 #" + id;
        }

        @Override
        public String formatBanner(long id) {
            // 同类内部直接调用 this.findTitle(id)，绕过代理对象
            return "[推荐] " + this.findTitle(id);
        }
    }

    // 推荐解法：将需要被代理增强的能力拆分到独立协作 Bean
    static class BannerComposer {
        private final BookCatalog catalog;

        BannerComposer(BookCatalog catalog) {
            this.catalog = catalog;
        }

        String compose(long id) {
            // 跨 Bean 调用，流量经过 catalog 代理对象
            return "[推荐] " + catalog.findTitle(id);
        }
    }

    static BookCatalog createAuditProxy(BookCatalog target, Set<String> auditedMethods) {
        return (BookCatalog) Proxy.newProxyInstance(
                target.getClass().getClassLoader(),
                new Class<?>[]{BookCatalog.class},
                (Object proxy, Method method, Object[] args) -> {
                    if (auditedMethods.contains(method.getName())) {
                        System.out.println("[AuditAdvice] 记录查询日志 -> " + method.getName() + "(" + args[0] + ")");
                    }
                    return method.invoke(target, args);
                }
        );
    }

    public static void main(String[] args) {
        BookCatalog proxy = createAuditProxy(new BookCatalogImpl(), Set.of("findTitle"));

        System.out.println("1) 外部直接调用 findTitle:");
        System.out.println("   返回: " + proxy.findTitle(7));

        System.out.println("2) 外部调用 formatBanner（内部自调用 this.findTitle）:");
        System.out.println("   返回: " + proxy.formatBanner(7));

        System.out.println("3) 拆分为独立 Bean（BannerComposer 持有代理引用）:");
        BannerComposer composer = new BannerComposer(proxy);
        System.out.println("   返回: " + composer.compose(7));
    }
}
```

**输出**

```text
1) 外部直接调用 findTitle:
[AuditAdvice] 记录查询日志 -> findTitle(7)
   返回: Spring Boot 指南 #7
2) 外部调用 formatBanner（内部自调用 this.findTitle）:
   返回: [推荐] Spring Boot 指南 #7
3) 拆分为独立 Bean（BannerComposer 持有代理引用）:
[AuditAdvice] 记录查询日志 -> findTitle(7)
   返回: [推荐] Spring Boot 指南 #7
```

### 四种工程解法的取舍

遇到同类自调用导致切面或事务失效时，按推荐优先级可做如下选择：

| 解决思路 | 实现方式 | 优缺点与工程评价 |
| :--- | :--- | :--- |
| 拆分独立协作 Bean（首选） | 把被调用的独立事务/缓存/审计方法提取到另一个 `@Service`（如 `BookTitleQueryService`），由外层服务注入调用 | 职责更单一、无框架静态耦合、构造器依赖图清晰，契合面向对象设计 |
| 注入 `ObjectProvider<Self>` 或 `@Lazy Self` | 通过 `selfProvider.getObject().findTitle(id)` 显式经由容器代理调用自身 | 无需拆类即可绕开 Spring Boot 3 循环依赖限制，但仍带有一点自我调用的架构异味 |
| `AopContext.currentProxy()` | 开启 `@EnableAspectJAutoProxy(exposeProxy = true)`，在方法内强转 `((BookCatalog) AopContext.currentProxy()).findTitle(id)` | 代码强耦合 Spring AOP `ThreadLocal` 静态上下文，脱离代理直接单元测试时直接抛 `IllegalStateException`，不推荐新项目使用 |
| AspectJ 编译期/加载期织入 | 改用 `ajc` 编译器或 `-javaagent` 将切面直接织入 `.class` 字节码 | 彻底消除代理与自调用限制，甚至可拦截 `private` 方法，但显著增加构建与 JVM 代理运维复杂度 |

排查代理不生效问题时，除了自调用，还应顺带核查三项常见原因：目标类是否未交给 Spring 容器管理（业务代码手动 `new` 出来的对象没有代理）、被拦截方法是否声明为 `private` / `final` / `static`（CGLIB 子类无法重写，JDK 代理也无法覆盖非接口方法），以及切点表达式里的包名或参数通配符是否写错（`..` 才匹配任意个数参数与子包，`*` 只匹配单段包名或单个参数）。

## 习题

??? question "习题 1：三级缓存与 AOP 早期代理"

    假设 `ServiceA` 与 `ServiceB` 存在字段循环依赖（临时开启了 `allow-circular-references=true`），并且 `ServiceA` 上存在一个自定义的 `@Aspect` 切面。如果某人重构容器时删掉了三级缓存 `singletonFactories`，只保留一级缓存 `singletonObjects` 和二级缓存 `earlySingletonObjects`，并在实例化后直接把原始对象放进二级缓存，运行后会出现什么具体问题？

    ??? note "参考解答"

        1. `ServiceA` 实例化后原始对象进入二级缓存；
        2. 填充 `ServiceB` 时，从二级缓存拿到的是 `ServiceA` 的**原始目标对象**而非代理对象；
        3. 待 `ServiceA` 完成初始化后置处理生成 AOP 代理并放入一级缓存后，容器一级缓存里存放的是代理对象，但 `ServiceB` 内部持有的仍是原始对象，导致不同对象引用不一致，且 `ServiceB` 调用 `ServiceA` 时所有切面与事务拦截全部失效（Spring 源码中 `AbstractAutowireCapableBeanFactory` 的暴露一致性校验也会在此时抛出 `BeanCurrentlyInCreationException`）。
        4. 反过来，如果在实例化后无条件对所有 Bean 立即创建代理放入二级缓存，又会破坏“先属性填充和初始化、最后在 `postProcessAfterInitialization` 创建代理”的标准生命周期设计。三级缓存的 `ObjectFactory` 正是为了仅在循环依赖发生时才延迟触发 `getEarlyBeanReference`。

??? question "习题 2：单例 Bean 中注入原型 Bean 的行为判断"

    观察下面代码，`BatchJobService` 是默认单例，`TaskContext` 声明为 `prototype`：

    ```java
    @Component
    @Scope("prototype")
    public class TaskContext {
        private final String id = UUID.randomUUID().toString();
        public String id() { return id; }
    }

    @Service
    public class BatchJobService {
        private final TaskContext context;

        public BatchJobService(TaskContext context) {
            this.context = context;
        }

        public String runOnce() {
            return context.id();
        }
    }
    ```

    连续调用两次 `batchJobService.runOnce()`，返回的 `id` 是否相同？如果不符合“每次运行拥有独立 `TaskContext`”的预期，给出最简洁的改造方案。

    ??? note "参考解答"

        - **结果相同**。`BatchJobService` 是单例，构造器只在容器启动时执行一次，因此只向容器申请了一个 `TaskContext` 实例并保存在 `final` 字段中，后续每次调用 `runOnce()` 复用的都是同一个实例。
        - **推荐改造**：将构造参数改为 `ObjectProvider<TaskContext>`，每次执行时按需向容器索取新原型实例：

        ```java
        @Service
        public class BatchJobService {
            private final ObjectProvider<TaskContext> contextProvider;

            public BatchJobService(ObjectProvider<TaskContext> contextProvider) {
                this.contextProvider = contextProvider;
            }

            public String runOnce() {
                return contextProvider.getObject().id();
            }
        }
        ```

??? question "习题 3：AOP 代理拦截失效的综合诊断"

    下面的 `InventoryService` 由 Spring 容器管理，启用了默认配置（`spring.aop.proxy-target-class=true`），外部控制器调用了 `inventoryService.deductBatch(items)`。请指出下面代码中切面 `@TimedOperation` 无法生效的全部位置并解释原因：

    ```java
    @Service
    public class InventoryService {
        public void deductBatch(List<String> skus) {
            for (String sku : skus) {
                deductOne(sku);
            }
            auditSummary(skus.size());
        }

        @TimedOperation("deduct-one")
        public void deductOne(String sku) { /* ... */ }

        @TimedOperation("audit-summary")
        private void auditSummary(int count) { /* ... */ }

        @TimedOperation("reset-stock")
        public final void resetStock(String sku) { /* ... */ }
    }
    ```

    ??? note "参考解答"

        三个带 `@TimedOperation` 的方法在各自调用路径下都会出现切面失效：

        1. **`deductOne`**：被同一类的 `deductBatch` 通过 `this.deductOne(sku)` 内部自调用，绕过了 CGLIB 代理对象，切面不会触发；只有当外部 Bean 直接调用 `inventoryService.deductOne(sku)` 时才会生效。
        2. **`auditSummary`**：不仅属于内部自调用，而且方法修饰符为 `private`。CGLIB 通过生成子类并重写方法实现拦截，无法重写父类 `private` 方法，因此即使想方设法走代理也无法拦截。
        3. **`resetStock`**：修饰符为 `final`。即便外部调用方直接调用 `inventoryService.resetStock(sku)`，CGLIB 生成的子类也无法重写 `final` 方法，代理拦截会静默跳过。

        修复方式是将需要被增强的 `deductOne`、`auditSummary` 等独立能力移出或去掉 `final`/`private` 限制，确保由外部调用方经由代理调用 `public`（或同包非 `private` 非 `final`）方法。

## 参考资料

- [Spring Framework 6.2: The IoC Container](https://docs.spring.io/spring-framework/reference/core/beans.html)
- [Spring Framework 6.2: Dependencies & Constructor Injection](https://docs.spring.io/spring-framework/reference/core/beans/dependencies/factory-collaborators.html)
- [Spring Framework 6.2: Bean Scopes and Lifecycle Callbacks](https://docs.spring.io/spring-framework/reference/core/beans/factory-nature.html)
- [Spring Framework 6.2: Aspect Oriented Programming with Spring](https://docs.spring.io/spring-framework/reference/core/aop.html)
- [Spring Framework 6.2: Understanding AOP Proxies](https://docs.spring.io/spring-framework/reference/core/aop/proxying.html)
