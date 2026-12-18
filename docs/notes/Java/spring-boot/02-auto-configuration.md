# 自动装配与外部化配置

引入 `spring-boot-starter-web` 后，一行 Java 配置不写就能跑起内嵌 Tomcat 和 Jackson 编解码；同一个可执行 JAR 包，在本地开发库跑 20 条分页、到生产环境改成 50 条分页并切换连接池参数，也无需重新编译。支撑这两项体验的核心机制分别是**条件化自动装配**与**分层外部化配置**。本文以 **JDK 21** 与 **Spring Boot 3.4.x** 为基准，系统拆解 `@SpringBootApplication`、Spring Boot 3 自动装配加载链路、自定义 Starter 规范、属性源优先级、类型安全绑定与 Profile 环境隔离。

## `@SpringBootApplication` 组合注解解剖

每个 Spring Boot 入口类都标注了 `@SpringBootApplication`，它本身不是独立逻辑，而是三个核心元注解的组合封装：

```java
@Target(ElementType.TYPE)
@Retention(RetentionPolicy.RUNTIME)
@SpringBootConfiguration
@EnableAutoConfiguration
@ComponentScan(excludeFilters = {
        @Filter(type = FilterType.CUSTOM, classes = TypeExcludeFilter.class),
        @Filter(type = FilterType.CUSTOM, classes = AutoConfigurationExcludeFilter.class)
})
public @interface SpringBootApplication { ... }
```

三个组成部分各司其职：

1. **`@SpringBootConfiguration`**：`@Configuration` 的语义特化，标记当前类是应用的根配置类。测试切片注解（如 `@WebMvcTest`、`@DataJpaTest`）会向上查找带有 `@SpringBootConfiguration` 的类以定位上下文起点，因此一个应用通常只保留一个。
2. **`@EnableAutoConfiguration`**：自动装配的总开关，内部再组合两个元注解：
   - `@AutoConfigurationPackage`：通过 `AutoConfigurationPackages.Registrar` 将启动类所在包名注册进容器，供 Spring Data JPA 扫描 `@Entity` / `Repository`、MyBatis 扫描基础包使用。
   - `@Import(AutoConfigurationImportSelector.class)`：实现 `DeferredImportSelector` 接口，把自动配置类的筛选与导入**推迟到所有用户自定义 `@Configuration` 类解析完毕之后**再执行。
3. **`@ComponentScan`**：从启动类所在包向下递归扫描 `@Component`、`@Service`、`@Repository`、`@Controller` 与 `@Configuration`。注意它内置了 `AutoConfigurationExcludeFilter`，主动跳过已标记 `@AutoConfiguration` 的类，防止自动配置类被提前当作普通组件加载。

### `@Configuration` 的 Full 模式与 Lite 模式

`@Configuration` 有一个常被忽略的属性 `proxyBeanMethods`（默认为 `true`）：

| 模式 | 声明方式 | 内部机制 | 典型场景 |
| :--- | :--- | :--- | :--- |
| Full 模式 | `@Configuration`（`proxyBeanMethods = true`） | 容器为配置类生成 CGLIB 代理；当 `@Bean` 方法 A 直接调用同配置类的 `@Bean` 方法 B 时，代理拦截调用并返回容器中的单例而非重复 `new` | 配置类内部存在 `@Bean` 间直接方法互调 |
| Lite 模式 | `@Configuration(proxyBeanMethods = false)` 或 `@AutoConfiguration` | 不为配置类创建 CGLIB 代理，减少启动期的字节码生成开销与元空间内存占用；`@Bean` 间依赖通过方法参数注入而非直接互调 | Spring Boot 3 所有内置自动配置类（`@AutoConfiguration` 默认设为 `false`）及无内部互调的用户配置类 |

## Spring Boot 3 `AutoConfiguration.imports` 加载流程与条件注解体系

### 从 `spring.factories` 到 `AutoConfiguration.imports`

Spring Boot 2.x 时代，所有自动配置类都以逗号分隔的形式堆积在 `META-INF/spring.factories` 的 `EnableAutoConfiguration` 键下。从 **Spring Boot 3.0 起彻底移除了该方式的自动配置读取**，统一迁移为更轻量的清单文件：

```text
META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports
```

该文件每行声明一个带 `@AutoConfiguration` 的类全限定名，支持 `#` 注释行，不再依赖 `Properties` 解析器，并且天然适配 Spring 6 AOT 引擎在构建期静态分析候选配置。

```mermaid
flowchart TD
    RUN["SpringApplication.run() 启动上下文刷新"] --> USER["1. 解析用户主配置类与 @ComponentScan 业务组件"]
    USER --> DEFER["2. 延迟触发 DeferredImportSelector (AutoConfigurationImportSelector)"]
    DEFER --> LOAD["3. ImportCandidates.load 扫描类路径所有 AutoConfiguration.imports"]
    LOAD --> DEDUP["4. 去重并剔除 exclude 与 spring.autoconfigure.exclude 指定项"]
    DEDUP --> META["5. 读取 spring-autoconfigure-metadata.properties 快速前置过滤"]
    META --> COND["6. 结合用户已注册 Bean 执行 @Conditional 精细评估"]
    COND --> ORDER["7. 按 @AutoConfiguration(before / after) 与 @AutoConfigureOrder 排序并注册 BeanDefinition"]
```

第 5 步的前置过滤是 Spring Boot 保持快速启动的关键：类路径上有数百个自动配置候选类，若逐个用反射加载其 `.class` 字节码，仅未引入的第三方库就会触发大量 `NoClassDefFoundError` 与类加载开销。编译期生成的 `META-INF/spring-autoconfigure-metadata.properties` 提前记录了每个自动配置类的 `ConditionalOnClass` 等元数据，`OnClassCondition` 可以纯字符串检查类路径资源存在性，第一时间批量淘汰不匹配的候选类，根本不加载它们的字节码。

### `@Conditional` 条件注解体系

Spring Boot 在 Spring Framework 的 `@Conditional` 元注解之上扩展了一套完整的派生条件注解：

| 条件注解 | 触发判定依据 | 典型用途 |
| :--- | :--- | :--- |
| `@ConditionalOnClass` / `@ConditionalOnMissingClass` | 类路径中是否存在/缺失指定类 | 引入 `jackson-databind` 才装配 `JacksonAutoConfiguration` |
| `@ConditionalOnBean` / `@ConditionalOnMissingBean` | 容器中是否已存在/缺失指定类型或名称的 Bean | 允许用户自定义 `ObjectMapper`、`DataSource` 覆盖默认实现 |
| `@ConditionalOnProperty` | 外部配置属性是否匹配 `havingValue`（配合 `matchIfMissing` 控制缺失默认行为） | 功能开关（如 `spring.mvc.problemdetails.enabled=true`） |
| `@ConditionalOnWebApplication` / `@ConditionalOnNotWebApplication` | 当前是否为 Web 应用（区分 `Type.SERVLET` 与 `Type.REACTIVE`） | Servlet MVC 与 WebFlux 自动配置互斥隔离 |
| `@ConditionalOnResource` | 类路径或文件系统中是否存在指定资源文件 | 检测到配置文件才启用对应集成 |
| `@ConditionalOnExpression` | SpEL 表达式计算结果是否为 `true` | 组合多个属性或复杂布尔条件 |
| `@ConditionalOnThreading` | Spring Boot 3.2+ 新增，检查是否启用 `Threading.VIRTUAL` | JDK 21 下开启 `spring.threads.virtual.enabled=true` 时切换虚拟线程执行器 |

下面的纯 JDK 21 独立程序完整演示了 `AutoConfiguration.imports` 清单扫描、`OnClass` / `OnProperty` / `OnMissingBean` 评估逻辑以及类似 `--debug` 模式的条件评估报告输出：

```java title="MiniAutoConfigLoaderDemo.java"
import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public class MiniAutoConfigLoaderDemo {

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface BeanMethod {}

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.TYPE)
    @interface OnClass {
        String value();
    }

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface OnMissingBean {
        Class<?> value();
    }

    @Retention(RetentionPolicy.RUNTIME)
    @Target(ElementType.METHOD)
    @interface OnProperty {
        String name();
        String havingValue();
        boolean matchIfMissing() default false;
    }

    interface JsonCodec {
        String name();
    }

    interface MetricsClient {
        String endpoint();
    }

    @OnClass("java.lang.String")
    static class DefaultJsonAutoConfig {
        @BeanMethod
        @OnMissingBean(JsonCodec.class)
        JsonCodec defaultJsonCodec() {
            return () -> "AutoConfiguredJacksonCodec";
        }
    }

    @OnClass("java.lang.String")
    static class MetricsAutoConfig {
        @BeanMethod
        @OnProperty(name = "metrics.enabled", havingValue = "true", matchIfMissing = false)
        @OnMissingBean(MetricsClient.class)
        MetricsClient defaultMetricsClient() {
            return () -> "http://127.0.0.1:4318/v1/metrics";
        }
    }

    @OnClass("com.example.NonExistentDriver")
    static class MissingDriverAutoConfig {
        @BeanMethod
        @OnMissingBean(String.class)
        String neverLoaded() {
            return "unreachable";
        }
    }

    static void evaluateAutoConfigs(
            List<Class<?>> imports,
            Map<Class<?>, Object> beanRegistry,
            Map<String, String> env) throws Exception {
        List<String> positive = new ArrayList<>();
        List<String> negative = new ArrayList<>();

        for (Class<?> configClass : imports) {
            OnClass onClass = configClass.getAnnotation(OnClass.class);
            if (onClass != null && !isClassPresent(onClass.value())) {
                negative.add(configClass.getSimpleName() + " -> 未命中 OnClass(" + onClass.value() + ")");
                continue;
            }
            Object configInstance = configClass.getDeclaredConstructor().newInstance();
            for (Method method : configClass.getDeclaredMethods()) {
                if (!method.isAnnotationPresent(BeanMethod.class)) {
                    continue;
                }
                OnProperty onProp = method.getAnnotation(OnProperty.class);
                if (onProp != null) {
                    String actual = env.get(onProp.name());
                    boolean matched = (actual == null)
                            ? onProp.matchIfMissing()
                            : onProp.havingValue().equals(actual);
                    if (!matched) {
                        negative.add(configClass.getSimpleName() + "#" + method.getName()
                                + " -> 未命中 OnProperty(" + onProp.name() + "=" + onProp.havingValue() + ")");
                        continue;
                    }
                }
                OnMissingBean onMissing = method.getAnnotation(OnMissingBean.class);
                if (onMissing != null && beanRegistry.containsKey(onMissing.value())) {
                    negative.add(configClass.getSimpleName() + "#" + method.getName()
                            + " -> 容器已存在 " + onMissing.value().getSimpleName() + "，跳过默认注册");
                    continue;
                }
                Object bean = method.invoke(configInstance);
                beanRegistry.put(method.getReturnType(), bean);
                positive.add(configClass.getSimpleName() + "#" + method.getName()
                        + " -> 注册 " + method.getReturnType().getSimpleName());
            }
        }

        System.out.println("Positive matches:");
        positive.forEach(s -> System.out.println("  + " + s));
        System.out.println("Negative matches:");
        negative.forEach(s -> System.out.println("  - " + s));
    }

    private static boolean isClassPresent(String className) {
        try {
            Class.forName(className, false, MiniAutoConfigLoaderDemo.class.getClassLoader());
            return true;
        } catch (ClassNotFoundException ex) {
            return false;
        }
    }

    public static void main(String[] args) throws Exception {
        // 模拟 AutoConfiguration.imports 读出的候选自动配置类清单
        List<Class<?>> imports = List.of(
                DefaultJsonAutoConfig.class,
                MetricsAutoConfig.class,
                MissingDriverAutoConfig.class
        );

        System.out.println("=== 场景 A：用户未自定义 JsonCodec，开启 metrics.enabled=true ===");
        Map<Class<?>, Object> beansA = new LinkedHashMap<>();
        evaluateAutoConfigs(imports, beansA, Map.of("metrics.enabled", "true"));
        System.out.println("生效 JsonCodec = " + ((JsonCodec) beansA.get(JsonCodec.class)).name());

        System.out.println("\n=== 场景 B：用户先注册了自定义 JsonCodec，关闭 metrics ===");
        Map<Class<?>, Object> beansB = new LinkedHashMap<>();
        beansB.put(JsonCodec.class, (JsonCodec) () -> "UserCustomJsonCodec");
        evaluateAutoConfigs(imports, beansB, Map.of("metrics.enabled", "false"));
        System.out.println("生效 JsonCodec = " + ((JsonCodec) beansB.get(JsonCodec.class)).name());
    }
}
```

**输出**

```text
=== 场景 A：用户未自定义 JsonCodec，开启 metrics.enabled=true ===
Positive matches:
  + DefaultJsonAutoConfig#defaultJsonCodec -> 注册 JsonCodec
  + MetricsAutoConfig#defaultMetricsClient -> 注册 MetricsClient
Negative matches:
  - MissingDriverAutoConfig -> 未命中 OnClass(com.example.NonExistentDriver)
生效 JsonCodec = AutoConfiguredJacksonCodec

=== 场景 B：用户先注册了自定义 JsonCodec，关闭 metrics ===
Positive matches:
Negative matches:
  - DefaultJsonAutoConfig#defaultJsonCodec -> 容器已存在 JsonCodec，跳过默认注册
  - MetricsAutoConfig#defaultMetricsClient -> 未命中 OnProperty(metrics.enabled=true)
  - MissingDriverAutoConfig -> 未命中 OnClass(com.example.NonExistentDriver)
生效 JsonCodec = UserCustomJsonCodec
```

实际排障时，在启动命令追加 `--debug`（或配置 `debug=true`），Spring Boot 会打印完整的 `CONDITIONS EVALUATION REPORT`，逐条列出每个自动配置类为何生效（Positive matches）或被跳过（Negative matches）。排查“引入依赖后配置为何没生效”时，这份报告比猜测源码高效得多。

> 若想微调自动装配创建的默认 Bean（例如定制 `ObjectMapper` 的日期序列化格式），优先使用 `spring.jackson.*` 属性或注入 `Jackson2ObjectMapperBuilderCustomizer` 回调接口，不要轻易直接 `new ObjectMapper()` 覆盖默认 Bean，否则会丢掉自动配置注册的模块与安全选项。

## 自定义 Starter 核心步骤

团队内部需要把通用基础设施（如统一幂等拦截、审计客户端、公司内部 RPC 封装）封装成开箱即用的 Starter 时，遵循四项官方约定：

1. **命名规范**：官方 Starter 保留 `spring-boot-starter-<name>` 前缀；第三方或企业内部 Starter 必须命名为 `<name>-spring-boot-starter`（如 `audit-spring-boot-starter`）。
2. **模块划分**：标准做法拆分为两个模块——`audit-spring-boot-autoconfigure` 存放自动配置类、属性绑定类与核心适配代码（只对外部可选库使用 `<optional>true</optional>`），`audit-spring-boot-starter` 是一个不含 Java 源码的聚合 POM，负责同时引入 `autoconfigure` 模块与所需第三方依赖。中小团队也可先合并为单模块。
3. **注册清单与元数据处理器**：在 `src/main/resources/META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports` 注册自动配置类全限定名，并引入 `spring-boot-configuration-processor`（`<optional>true</optional>`）在编译期自动生成 `META-INF/spring-configuration-metadata.json`，让 IDE 为自定义配置前缀提供自动补全和类型提示。
4. **独立包路径隔离**：Starter 的自动配置类应当放在独立包下（避免落在业务应用的 `@ComponentScan` 根包内），只通过 `AutoConfiguration.imports` 延迟加载，确保 `@ConditionalOnMissingBean` 总是在业务自定义 Bean 注册之后评估。

以下给出一个完整的自定义限流 Starter 核心骨架（`audit-spring-boot-starter`）：

```xml title="pom.xml（Starter 核心依赖片段）"
<dependencies>
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-autoconfigure</artifactId>
  </dependency>
  <!-- 编译期生成 META-INF/spring-configuration-metadata.json 供 IDE 自动补全 -->
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-configuration-processor</artifactId>
    <optional>true</optional>
  </dependency>
</dependencies>
```

```java title="cn/kosmigen/starter/audit/AuditProperties.java"
package cn.kosmigen.starter.audit;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

@ConfigurationProperties(prefix = "kosmigen.audit")
public record AuditProperties(
        @DefaultValue("true") boolean enabled,
        @DefaultValue("default-app") String serviceName,
        @DefaultValue("3s") Duration flushTimeout
) {}
```

```java title="cn/kosmigen/starter/audit/AuditAutoConfiguration.java"
package cn.kosmigen.starter.audit;

import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;

@AutoConfiguration
@EnableConfigurationProperties(AuditProperties.class)
@ConditionalOnProperty(prefix = "kosmigen.audit", name = "enabled", havingValue = "true", matchIfMissing = true)
public class AuditAutoConfiguration {

    @Bean
    @ConditionalOnMissingBean
    public AuditClient auditClient(AuditProperties properties) {
        return new DefaultAuditClient(properties.serviceName(), properties.flushTimeout());
    }
}
```

```text title="src/main/resources/META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports"
cn.kosmigen.starter.audit.AuditAutoConfiguration
```

## 外部化配置优先级顺序与宽松绑定

Spring Boot 将所有配置来源抽象为 `Environment` 内部的有序 `PropertySource` 列表。读取属性时从高优先级向低优先级依次查找，**首个命中的值生效，低优先级自动被覆盖**。

### 常用属性源优先级（由高到低）

| 优先级（高 → 低） | 属性来源 | 典型用法 |
| :---: | :--- | :--- |
| 1 | 测试类注解 `@TestPropertySource` / `@SpringBootTest(properties = ...)` | 自动化测试隔离覆盖单个配置项 |
| 2 | 命令行参数（`--catalog.page-size=50`） | 临时调试或容器启动脚本覆盖非敏感参数 |
| 3 | `SPRING_APPLICATION_JSON` 环境变量或系统属性内嵌 JSON | 一次性注入嵌套结构配置 |
| 4 | Servlet / JNDI 配置参数 | 传统容器部署场景 |
| 5 | Java 系统属性（`-Dcatalog.page-size=40`） | JVM 启动参数传入 |
| 6 | 操作系统环境变量（`CATALOG_PAGE_SIZE=30`） | 容器化（Docker / Kubernetes）标准配置注入 |
| 7 | JAR 外部 Profile 专属配置文件（`./config/application-{profile}.yml`、`./application-{profile}.yml`） | 宿主机挂载不同环境覆盖文件 |
| 8 | JAR 外部默认配置文件（`./config/application.yml`、`./application.yml`） | 宿主机挂载通用覆盖文件 |
| 9 | JAR 内部 Profile 专属配置文件（`classpath:/application-{profile}.yml`） | 打包在制品内的环境预设 |
| 10 | JAR 内部默认配置文件（`classpath:/application.yml`） | 制品默认兜底配置 |
| 11 | `@Configuration` 类上的 `@PropertySource` 注解 | 加载自定义命名 `.properties` 文件 |
| 12 | `SpringApplication.setDefaultProperties(...)` | 代码级兜底默认值 |

同一目录下若同时存在 `application.properties` 与 `application.yml`，**`.properties` 优先级高于 `.yml`**。建议项目统一采用其中一种格式，避免同一属性散落在两个文件里引发困惑。

### 宽松绑定（Relaxed Binding）与环境变量映射

Spring Boot 通过 `Binder` 对 `@ConfigurationProperties` 提供宽松绑定：YAML / Properties 中推荐使用短横线命名（kebab-case），它能自动匹配 Java 字段的驼峰命名以及操作系统的全大写环境变量：

| 来源写法 | 命名风格 | 绑定到 Java 字段 `pageSize` |
| :--- | :--- | :--- |
| `catalog.page-size=20` | kebab-case（`.yml` / `.properties` 推荐） | 生效 |
| `catalog.pageSize=20` | camelCase | 生效 |
| `catalog.page_size=20` | snake_case | 生效 |
| `CATALOG_PAGE_SIZE=20` | 大写下划线（环境变量推荐） | 生效 |
| `CATALOG_PAGESIZE=20` | 去掉连字符再转大写 | 生效 |

将配置键转为环境变量时的标准规则是：去掉连字符 `-`（或将其统一视为词边界用 `_` 替换）、把点号 `.` 替换为下划线 `_`、全部转为大写。若属性路径包含列表索引（如 `catalog.mirrors[0].url`），对应环境变量写作 `CATALOG_MIRRORS_0_URL`。

### 现代配置导入：`spring.config.import`

Spring Boot 2.4+ 与 3.x 提供了声明式的 `spring.config.import` 来挂载外部文件、配置中心或 Kubernetes Secret 卷：

```yaml title="application.yml（外部导入与 configtree 示例）"
spring:
  config:
    import:
      - optional:file:./local-override.yml
      - optional:configtree:/etc/secrets/
```

使用 `configtree:/etc/secrets/` 时，如果挂载目录下存在文件 `/etc/secrets/spring.datasource.password`（或子目录 `/etc/secrets/spring/datasource/password`），文件内容会自动去除末尾换行符并绑定为 `spring.datasource.password` 属性，非常适合只读 Secret 卷而无需把密码放进环境变量或进程命令行。

## `@ConfigurationProperties` 类型安全绑定与校验

Spring 提供 `@Value` 与 `@ConfigurationProperties` 两种读取配置的方式，工程中读取一组相关配置应始终首选 `@ConfigurationProperties`：

| 对比维度 | `@ConfigurationProperties` | `@Value("${...}")` |
| :--- | :--- | :--- |
| 绑定粒度 | 批量绑定整组结构化配置（对象、嵌套 Record、`List`、`Map`） | 仅适合零星单个简单标量 |
| 宽松绑定 | 支持（`page-size` / `pageSize` / `PAGE_SIZE` 自动等价） | 不支持，属性名必须精确匹配 |
| 不可变对象支持 | 原生支持 Java 21 `record` 与构造器绑定，无需 setter | 字段注入难以保持不可变，构造器上写法冗长 |
| 启动期约束校验 | 配合 `@Validated` 与 `jakarta.validation` 自动校验，非法配置在启动期 fail-fast | 无内置 Bean Validation 支持 |
| SpEL 表达式 | 不支持 SpEL（配置本身保持纯声明式更安全） | 支持 `#{...}` SpEL 表达式 |
| IDE 元数据提示 | 配合 `configuration-processor` 自动补全和校验类型 | 无 |

下面是一个结合 Java 21 `record`、单位自动转换（`Duration`、`DataSize`）与 Jakarta Validation（`spring-boot-starter-validation`）的完整配置模型：

```java title="CatalogProperties.java"
package cn.kosmigen.reading.config;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.util.unit.DataSize;
import org.springframework.validation.annotation.Validated;

@Validated
@ConfigurationProperties(prefix = "catalog")
public record CatalogProperties(
        @NotBlank String region,
        @Min(1) @Max(100) @DefaultValue("20") int pageSize,
        @NotNull @DefaultValue("2s") Duration queryTimeout,
        @NotNull @DefaultValue("5MB") DataSize maxUploadSize
) {}
```

当 `application.yml` 中将 `catalog.page-size` 误配为 `0` 或缺失必填的 `catalog.region` 时，容器启动会在绑定阶段立刻抛出 `BindValidationException` 并明确指明出错的配置键与约束规则，把配置错误拦截在上线前的启动探针阶段，而不是拖到线上首次请求时报错。

启用属性类注册有三种方式：
- **`@ConfigurationPropertiesScan`**（应用层推荐）：标注在主启动类上，自动扫描并注册所有 `@ConfigurationProperties` 类，无需额外加 `@Component`，也不干扰测试切片。
- **`@EnableConfigurationProperties(CatalogProperties.class)`**（自定义 Starter 必选）：在 `@AutoConfiguration` 类上显式绑定，只有该自动配置生效时才注册属性类。
- **`@Component`**：虽可被扫描注册，但在 `@WebMvcTest` 等切片测试或自定义 Starter 中容易产生意外装配，不如前两种清晰。

## Spring Profile 多环境隔离与配置分层

同一个构建产物需要在 `dev`、`staging`、`prod` 多个环境中运行时，Spring Profile 提供了官方的环境切片机制。

### 激活方式、多文档 YAML 与 Profile 分组

激活 Profile 可通过环境变量 `SPRING_PROFILES_ACTIVE=prod` 或启动参数 `--spring.profiles.active=prod` 指定；未指定时回退到 `spring.profiles.default`（默认 `default`）。

对于中小规模服务，Spring Boot 3 支持在单个 `application.yml` 中用 `---` 划分多份配置文档，并用 `spring.config.activate.on-profile` 声明激活条件；当各环境配置项较多时，仍推荐拆分为独立的 `application.yml`（公共基准）与 `application-dev.yml`、`application-prod.yml`：

```yaml title="application.yml（Profile 分组与多文档配置示例）"
spring:
  application:
    name: reading-service
  profiles:
    default: dev
    group:
      prod:
        - prod-db
        - prod-cache
        - prod-obs
catalog:
  region: cn-east
  page-size: 20

---
spring:
  config:
    activate:
      on-profile: dev
logging:
  level:
    cn.kosmigen: DEBUG

---
spring:
  config:
    activate:
      on-profile: prod-obs
management:
  endpoints:
    web:
      exposure:
        include: health,info,prometheus
```

`spring.profiles.group` 是 Spring Boot 2.4+ 引入的实用特性：运维人员只需传入单个顶层开关 `SPRING_PROFILES_ACTIVE=prod`，应用便自动展开激活 `prod` 以及 `prod-db`、`prod-cache`、`prod-obs` 这组细粒度配置模块，避免在部署清单里维护一长串易漏写、易错序的逗号列表。

### `@Profile` 与敏感配置安全边界

代码层可以用 `@Profile("dev")` 或 `@Profile("!prod")` 控制某个 Bean 只在特定环境下注册（例如本地开发用内存假发送器替代真实短信网关）。但在工程演进中需要注意两条边界：

1. **用功能开关替代过度耦合的 `@Profile`**：若某个能力需要在同一套生产集群中灰度开启或临时降级，应使用 `@ConditionalOnProperty(name = "feature.search.enabled", havingValue = "true")`，而不是硬编码 `@Profile("prod")`。
2. **敏感凭据严禁明文入库或暴露在命令行**：数据库密码、API Secret、JWT 签名密钥绝不提交到 Git 仓库的 `application-prod.yml`，也不要通过 `--spring.datasource.password=...` 传给 `java -jar`（同宿主机上执行 `ps aux` 或查看 `/proc/<pid>/cmdline` 即可明文读取）。生产环境应通过只读 `configtree:` 挂载卷、专用密钥管理服务（Vault / KMS）或受控容器环境变量注入。

## 习题

??? question "习题 1：自动配置类被 `@ComponentScan` 误扫导致的覆盖失效"

    某团队编写了一个内部自动配置类 `AuditAutoConfiguration`，并在其方法上标注了 `@ConditionalOnMissingBean(AuditClient.class)`。开发同学误将它放在了业务主启动类的同级子包 `cn.kosmigen.app.autoconfig` 下，同时使用 `@Configuration` 代替了 `@AutoConfiguration`。结果即使业务代码在另一个包里定义了自定义 `@Bean AuditClient`，启动时仍偶尔出现“自定义 Bean 没生效”或条件评估顺序飘忽的问题。请分析根本原因并给出正确修复方式。

    ??? note "参考解答"

        - **根本原因**：Spring Boot 之所以能保证自动配置中的 `@ConditionalOnMissingBean` 永远看到用户自定义 Bean，是因为自动配置通过 `AutoConfigurationImportSelector`（实现了 `DeferredImportSelector`）延迟到所有用户 `@Configuration` 和 `@ComponentScan` 处理完毕之后才评估。把自动配置类放进 `@ComponentScan` 路径且未标 `@AutoConfiguration`（绕开了 `AutoConfigurationExcludeFilter`）后，它会当作普通用户配置类被扫描，加载顺序取决于文件系统扫描或类排序，完全可能在业务自定义 `AuditClient` 之前执行评估，从而错误地判定“容器尚无 `AuditClient`”并抢先注册了默认 Bean。
        - **修复方式**：
          1. 将类注解改为 `@AutoConfiguration`；
          2. 将该类移出业务 `@ComponentScan` 根包路径（放到独立 Starter 模块的独立包下）；
          3. 通过 `META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports` 注册加载。

??? question "习题 2：多属性源覆盖与环境变量宽松绑定推导"

    应用绑定了 `@ConfigurationProperties("catalog") record CatalogProps(int pageSize, Duration queryTimeout) {}`，运行环境同时存在以下四处配置：

    1. JAR 内 `application.yml`：`catalog.page-size: 20`，`catalog.query-timeout: 5s`
    2. JAR 内 `application-prod.yml`：`catalog.page-size: 40`
    3. 进程环境变量：`SPRING_PROFILES_ACTIVE=prod`、`CATALOG_PAGE_SIZE=60`、`CATALOG_QUERY_TIMEOUT=2s`
    4. 启动命令行参数：`java -jar app.jar --catalog.query-timeout=1500ms`

    最终绑定到 `CatalogProps` 的 `pageSize` 与 `queryTimeout` 分别是多少？如果把命令行参数去掉，并新增同目录外部 `./application.yml` 写入 `catalog.page-size: 80`，此时 `pageSize` 是多少？

    ??? note "参考解答"

        - **第一种情况**：
          - `pageSize = 60`：环境变量（优先级 6）高于 `application-prod.yml`（优先级 9）和默认 `application.yml`（优先级 10），且 `CATALOG_PAGE_SIZE` 通过宽松绑定映射到 `pageSize`。
          - `queryTimeout = Duration.ofMillis(1500)`：命令行参数（优先级 2）高于环境变量（优先级 6）与 YAML 文件，Spring Boot 内置 `Duration` 转换器将 `1500ms` 解析为 1.5 秒。
        - **第二种情况（去掉命令行参数并新增外部 `./application.yml`）**：
          - `pageSize` 依然是 **`60`**。操作系统环境变量（优先级 6）始终高于 JAR 外部的 `./application.yml`（优先级 8）；只有移除对应环境变量或使用更高优先级的 JVM `-D` / 命令行参数，外部 YAML 中的 `80` 才会生效。

??? question "习题 3：自定义 Starter 条件组合与启动期校验"

    你需要为团队设计一个 `sms-spring-boot-starter`，满足以下需求：
    1. 仅当类路径存在 `com.vendor.SmsSdkClient` 且配置项 `company.sms.enabled` 为 `true`（未配置时默认关闭）时才生效；
    2. `company.sms.api-key` 必须非空白，`company.sms.timeout` 默认为 3 秒且不能为 `null`；
    3. 允许业务方注册自己的 `SmsSender` Bean 替代默认实现。

    请写出 `SmsProperties` 与 `SmsAutoConfiguration` 的关键注解组合，并说明为何未配置 `company.sms.enabled` 时即便缺少 `api-key` 也不应导致应用启动失败。

    ??? note "参考解答"

        关键注解组合如下：

        ```java
        @Validated
        @ConfigurationProperties(prefix = "company.sms")
        public record SmsProperties(
                @DefaultValue("false") boolean enabled,
                @NotBlank String apiKey,
                @NotNull @DefaultValue("3s") Duration timeout
        ) {}

        @AutoConfiguration
        @ConditionalOnClass(name = "com.vendor.SmsSdkClient")
        @ConditionalOnProperty(prefix = "company.sms", name = "enabled", havingValue = "true", matchIfMissing = false)
        @EnableConfigurationProperties(SmsProperties.class)
        public class SmsAutoConfiguration {

            @Bean
            @ConditionalOnMissingBean
            public SmsSender smsSender(SmsProperties properties) {
                return new VendorSmsSender(properties.apiKey(), properties.timeout());
            }
        }
        ```

        - **为何未开启时不报错**：因为 `SmsProperties` 没有标注 `@Component`，而是挂在 `SmsAutoConfiguration` 的 `@EnableConfigurationProperties` 上。当 `company.sms.enabled` 未配置时，`@ConditionalOnProperty(..., matchIfMissing = false)` 不成立，整个 `SmsAutoConfiguration` 类不会被激活，`SmsProperties` 也就不会被注册和校验，不会误伤未启用短信功能的服务；一旦业务显式设置 `company.sms.enabled=true` 却忘填 `api-key`，就会立即触发 `@NotBlank` 校验失败并阻止带病启动。

## 参考资料

- [Spring Boot 3.4: Auto-configuration](https://docs.spring.io/spring-boot/3.4/reference/using/auto-configuration.html)
- [Spring Boot 3.4: Creating Your Own Auto-configuration](https://docs.spring.io/spring-boot/3.4/reference/features/developing-auto-configuration.html)
- [Spring Boot 3.4: Externalized Configuration](https://docs.spring.io/spring-boot/3.4/reference/features/external-config.html)
- [Spring Boot 3.4: Profiles](https://docs.spring.io/spring-boot/3.4/reference/features/profiles.html)
- [Spring Boot 3.4: Configuration Metadata](https://docs.spring.io/spring-boot/3.4/specification/configuration-metadata/index.html)
