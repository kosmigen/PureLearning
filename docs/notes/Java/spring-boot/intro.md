---
icon: simple/known
---

# 认识 Spring Boot

在 Java 服务端生态中，Spring Framework 提供了依赖注入、面向切面、Web MVC 与事务管理等底层能力，而 **Spring Boot** 在此之上提供了一套开箱即用的应用装配与运行时方案。本专栏以 **JDK 21 LTS**、**Spring Boot 3.4.x**（底层 **Spring Framework 6.2.x**）和 **Jakarta EE 10（`jakarta.*`）** 为统一基线，系统梳理从 IoC 底层原理到生产部署的完整工程链路。

## Spring Boot 解决的痛点与约定优于配置

在 Spring Boot 出现之前，搭建一个能处理 HTTP 请求并访问数据库的 Spring MVC 项目，通常要跨过四道样板成本：

1. **依赖版本冲突**：开发者需要手动协调 `spring-webmvc`、Jackson、Hibernate Validator、Tomcat Servlet API、SLF4J/Logback 等数十个传递依赖的兼容版本，任何一个次版本错配都可能在运行期抛出 `NoSuchMethodError` 或 `ClassNotFoundException`。
2. **冗长的脚手架配置**：每个新服务都要重复配置 `web.xml`、`DispatcherServlet`、`InternalResourceViewResolver`、`DataSource`、`PlatformTransactionManager` 与 JSON 消息转换器。
3. **外部容器运维割裂**：应用通常打包为 WAR 文件，再单独安装和调优外部 Tomcat/Jetty 实例，本地开发环境与线上容器版本容易漂移。
4. **可观测性缺位**：健康探针、指标采集与运行时环境诊断往往需要团队自行拼装。

Spring Boot 的设计理念可以概括为**约定优于配置（Convention over Configuration）**：根据类路径上出现的依赖和少量外部属性，自动装配一套经过验证的默认组件；同时保持完全可覆盖——只要业务显式声明了同类型 Bean 或修改了对应配置项，默认装配立即让位。Spring Boot 既不生成源码，也不强依赖 XML。

| 对比维度 | 传统 Spring Framework（WAR 时代） | Spring Boot 3.4.x |
| :--- | :--- | :--- |
| 依赖管理 | 手动维护各组件版本与排除冲突 | 通过 `spring-boot-dependencies` BOM 与 Starter 统一锁定兼容版本 |
| 容器与装配 | 显式编写 XML 或大量 `@Configuration` 样板 | 按类路径与属性条件自动装配，支持显式 Bean 随时覆盖 |
| Web 运行时 | 打包 WAR 部署到外部独立 Servlet 容器 | 内嵌 Tomcat / Jetty / Undertow，直接 `java -jar` 启动 |
| 配置管理 | 分散的 `properties` 与容器 JNDI 配置 | 统一多层级外部化配置、宽松绑定、Profile 隔离与校验 |
| 生产运维 | 需自行集成监控与健康接口 | 内置 Actuator 端点，原生对接 Micrometer 与 Prometheus |

## Starter 起步依赖、内嵌容器与可执行 JAR

### Starter 起步依赖与 BOM

Starter 本质上是一组**按业务场景聚合的依赖描述符**，本身几乎不包含业务代码。当项目继承 `spring-boot-starter-parent`（或引入 `spring-boot-dependencies` BOM，见 [Maven 与项目结构](../04-engineering/01-maven-and-project-layout.md)）后，声明单个 Starter 即可自动拉入整套版本对齐的库：

| 常用 Starter | 引入的核心能力 |
| :--- | :--- |
| `spring-boot-starter-web` | Spring MVC、Jackson JSON、默认内嵌 Tomcat 10.1（Servlet 6.0） |
| `spring-boot-starter-validation` | Jakarta Bean Validation 3.0 与 Hibernate Validator 8.x |
| `spring-boot-starter-aop` | Spring AOP 与 AspectJ 切点表达式解析 |
| `spring-boot-starter-data-jpa` | Spring Data JPA、Hibernate ORM 6.6、HikariCP 与声明式事务 |
| `spring-boot-starter-data-redis` | `RedisTemplate`、Lettuce 响应式/同步客户端与缓存集成 |
| `spring-boot-starter-security` | Servlet 过滤器安全链、认证与基于角色/权限的访问控制 |
| `spring-boot-starter-actuator` | `/actuator/health`、`/actuator/metrics`、优雅停机与 Micrometer 桥接 |
| `spring-boot-starter-test` | JUnit 5、Mockito、AssertJ、Spring Test 与 `MockMvc` |

若希望将默认内嵌容器替换为 Jetty 或 Undertow，只需在 `spring-boot-starter-web` 中排除 `spring-boot-starter-tomcat`，再引入 `spring-boot-starter-jetty` 或 `spring-boot-starter-undertow`。

### 内嵌容器与可执行 Fat JAR 结构

`spring-boot-maven-plugin` 的 `repackage` 目标会将普通编译产物重打包为自包含的可执行归档（Executable JAR / Fat JAR）：

```text
demo-service-1.0.0.jar
├── META-INF/MANIFEST.MF            # Main-Class: org.springframework.boot.loader.launch.JarLauncher
│                                   # Start-Class: cn.kosmigen.reading.ReadingApplication
├── org/springframework/boot/loader/ # 自定义嵌套 JAR 类加载器（LaunchedClassLoader）
└── BOOT-INF/
    ├── classes/                    # 业务编译后的 .class 与 application.yml 等资源
    ├── lib/                        # 所有运行时依赖 JAR（原样嵌套，不解压打平）
    └── classpath.idx               # 类路径加载顺序索引
```

JVM 原生不支持直接从“JAR 嵌套 JAR”中加载类。Spring Boot 3.2+ 使用重构后的 `org.springframework.boot.loader.launch.JarLauncher` 与自定义类加载器直接读取 `BOOT-INF/lib/` 下的嵌套压缩条目，既保留了各依赖独立 `META-INF` 资源避免冲突，又允许在容器镜像中通过分层构建把不常变动的 `dependencies` 层与高频变动的 `application` 层解耦。

## 标准启动类与分层包结构

下面是一份采用 Spring Boot 3.4.x + JDK 21 的最小可执行 Web 服务骨架。`pom.xml` 指定父 POM 与 Java 21 基线，启动类搭配 `record` 定义不可变响应结构：

```xml title="pom.xml"
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <parent>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-parent</artifactId>
    <version>3.4.5</version>
    <relativePath/>
  </parent>
  <groupId>cn.kosmigen</groupId>
  <artifactId>reading-service</artifactId>
  <version>1.0.0</version>
  <properties>
    <java.version>21</java.version>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
  </dependencies>
  <build>
    <plugins>
      <plugin>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-maven-plugin</artifactId>
      </plugin>
    </plugins>
  </build>
</project>
```

```java title="src/main/java/cn/kosmigen/reading/ReadingApplication.java"
package cn.kosmigen.reading;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@SpringBootApplication
public class ReadingApplication {
    public static void main(String[] args) {
        SpringApplication.run(ReadingApplication.class, args);
    }
}

@RestController
class ReadingController {
    record ReadingView(String path, int views) {}

    @GetMapping("/api/readings")
    ReadingView reading(@RequestParam(defaultValue = "/java") String path) {
        return new ReadingView(path, "/java".equals(path) ? 12 : 0);
    }
}
```

```yaml title="src/main/resources/application.yml"
server:
  address: 127.0.0.1
  port: 8080
spring:
  application:
    name: reading-service
  threads:
    virtual:
      enabled: true
```

打包并运行后，向 `GET http://127.0.0.1:8080/api/readings?path=/java` 发起请求，Spring MVC 自动通过 Jackson 将 `ReadingView` 序列化为 `{"path":"/java","views":12}`。

### 启动类位置与包组织约定

`@SpringBootApplication` 默认开启的组件扫描（`@ComponentScan`）和自动配置包注册（`@AutoConfigurationPackage`）均**以启动类所在包作为根路径向下递归扫描**。因此生产项目遵循两条包结构约定：

- 切勿把启动类放进无包声明的默认包（default package），否则扫描会遍历类路径上全部第三方 JAR 并触发冲突或启动失败。
- 将启动类放在应用根包（如 `cn.kosmigen.reading`）下，各业务模块或分层目录作为其子包，保证控制器、服务、仓储、JPA 实体和配置类都能被自动发现。

```text
src/main/java/cn/kosmigen/reading/
├── ReadingApplication.java        # 启动入口，位于根包
├── config/                        # 显式 @Configuration 与属性绑定类
├── controller/                    # HTTP 路由、入参校验与统一响应适配
├── service/                       # 业务逻辑与声明式事务边界
├── repository/                    # MyBatis Mapper 或 Spring Data Repository
└── domain/                        # 领域实体、值对象与 DTO
```

在体量较大的工程中，也可以在根包下优先按业务域（如 `order/`、`catalog/`、`account/`）划分一级子包，再在域内部维护各自的控制层、服务层与数据层，减少跨模块耦合。

## Spring Boot 3.x + JDK 21 基线与 Spring Framework 的关系

Spring Boot 并不是替代 Spring Framework 的另一套框架，而是运行在 Spring Framework 之上的装配层与运行外壳。业务代码日常使用的 `@Service`、`@Transactional`、`@RestController` 和 `ApplicationContext` 全部来自 Spring Framework；Spring Boot 负责把这些能力与第三方库、外部化配置、内嵌容器和监控端点无缝衔接起来。

```mermaid
flowchart TB
    APP["业务应用代码 (Controller / Service / Repository)"]
    BOOT["Spring Boot 3.4.x (Starter / 自动装配 / 外部化配置 / 内嵌容器 / Actuator)"]
    FW["Spring Framework 6.2.x (IoC 容器 / AOP / Spring MVC / 声明式事务 / RestClient)"]
    DATA["生态集成 (Spring Security / Spring Data / Jackson / Hibernate Validator)"]
    JDK["JDK 21 LTS 与 Jakarta EE 10 (虚拟线程 / Record / jakarta.servlet / jakarta.validation)"]

    APP -->|"依赖并定制"| BOOT
    BOOT -->|"条件装配"| FW
    BOOT -->|"统一版本与自动配置"| DATA
    FW -->|"运行于"| JDK
    DATA -->|"基于规范"| JDK
```

相较于早期的 Spring Boot 2.x，Spring Boot 3.x 与 JDK 21 的组合带来五项硬性基线变化：

1. **JDK 17 起步、推荐 JDK 21**：支持 `record` 作为 `@ConfigurationProperties` 配置模型与 REST DTO，支持模式匹配与密封类；在 JDK 21 下只需配置 `spring.threads.virtual.enabled=true`，即可让内嵌 Tomcat 和异步任务执行器切换至虚拟线程（原理见 [虚拟线程与结构化并发](../03-concurrency-and-jvm/04-virtual-threads.md)）。
2. **全面迁移至 Jakarta EE 10**：所有 Servlet、Bean Validation、JPA 与注解包名均从 `javax.*` 切换为 `jakarta.*`（如 `jakarta.servlet.Filter`、`jakarta.validation.Valid`、`jakarta.persistence.Entity`）；仅 JDK 标准库自带的 `javax.sql.DataSource` 仍保持 `javax.` 前缀。
3. **自动配置注册机制升级**：废弃 2.x 的 `META-INF/spring.factories` 自动配置入口，统一改用 `META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports`，配合 AOT 引擎支持编译期处理与 GraalVM Native Image 构建。
4. **现代 Web 客户端与错误规范**：内置同步流畅的 `RestClient` 与 `@HttpExchange` 声明式 HTTP 接口，以及原生 RFC 9457 `ProblemDetail` 统一错误响应支持。
5. **内置可观测性底座**：统一基于 Micrometer Observation API，一份埋点同时产出指标（Metrics）与分布式链路追踪（Tracing）。

## 本专栏阅读路线

如果尚未熟悉 Java 反射注解、Maven 依赖机制或 JDBC 事务基础，建议先回看 [Java 概述](../intro.md) 索引到的前置篇目（特别是 [反射、动态代理与注解](../02-core-libraries/07-reflection-and-annotations.md)、[Maven 与项目结构](../04-engineering/01-maven-and-project-layout.md) 与 [JDBC 与 HikariCP 连接池](../05-data-and-persistence/01-jdbc-and-connection-pool.md)）。随后可按以下主线循序深入：

| 顺序 | 专题 | 解决的核心工程问题 |
| :--- | :--- | :--- |
| 1 | [IoC、依赖注入与 AOP](01-ioc-di-and-aop.md) | 理解容器、构造器注入、Bean 生命周期、三级缓存与动态代理自调用失效 |
| 2 | [自动装配与外部化配置](02-auto-configuration.md) | 掌握 `AutoConfiguration.imports`、条件注解、自定义 Starter、配置优先级与 Profile 隔离 |
| 3 | [Spring MVC 与 REST API](03-spring-mvc-and-rest-api.md) | 贯通 `DispatcherServlet` 链路、参数校验、Filter/Interceptor 边界、`ProblemDetail` 与 `RestClient` |
| 4 | [声明式事务与数据访问](04-data-access-and-tx.md) | 掌握 `@Transactional` 传播行为、回滚规则、连接池与读写持久化集成 |
| 5 | [认证授权与 Spring Security](05-security-and-auth.md) | 理解安全过滤器链、无状态 JWT/OAuth2 认证与方法级权限控制 |
| 6 | [测试切片、Actuator 与部署](06-testing-actuator-and-deploy.md) | 构建分层测试金字塔、生产健康检查、指标可观测性与容器分层镜像部署 |

## 习题

??? question "习题 1：启动类包路径与 404 排查"

    某项目的启动类位于 `cn.kosmigen.app.bootstrap.AppMain`，而 REST 控制器放在 `cn.kosmigen.app.web.OrderController`。项目可以正常启动且无报错，但访问控制器接口始终返回 `404 Not Found`。请解释原因并给出两种修复方案，说明哪一种更符合工程规范。

    ??? note "参考解答"

        - **原因**：`@SpringBootApplication` 隐式开启的 `@ComponentScan` 默认只扫描启动类所在包（`cn.kosmigen.app.bootstrap`）及其子包。`cn.kosmigen.app.web` 属于平级包，不会被扫描注册，因此控制器端点未映射到 `DispatcherServlet`，请求落入 404。
        - **方案一（推荐）**：将 `AppMain` 上移到根包 `cn.kosmigen.app`，使 `bootstrap`、`web`、`service` 等都成为其子包。这种方式能同时让 `@ComponentScan` 与 `@AutoConfigurationPackage`（影响 JPA `@Entity` 和 Spring Data Repository 扫描）保持一致。
        - **方案二**：在 `@SpringBootApplication(scanBasePackages = "cn.kosmigen.app")` 中显式扩大扫描范围。该方式仅覆盖组件扫描，如果项目使用 JPA 实体，还可能需要额外补充 `@EntityScan`，容易遗漏。

??? question "习题 2：可执行 Fat JAR 与普通 JAR 的区别"

    如果从 `pom.xml` 中移除了 `spring-boot-maven-plugin`，执行 `mvn package` 依然能顺利生成 `.jar` 文件，但运行 `java -jar target/app.jar` 会报错 `no main manifest attribute`。请说明原因，以及 `spring-boot-maven-plugin` 在打包时具体做了哪些工作。

    ??? note "参考解答"

        - **原因**：Maven 默认的 `maven-jar-plugin` 只把 `target/classes` 下的业务字节码打成普通库 JAR，既没有在 `META-INF/MANIFEST.MF` 中写入 `Main-Class`，也没有打包任何运行时依赖。
        - **`spring-boot-maven-plugin` 的作用**：在其 `repackage` 阶段将原普通 JAR 重命名为 `*.jar.original`，然后重新构建可执行归档——把业务类和资源移入 `BOOT-INF/classes/`，把所有运行时依赖原样放入 `BOOT-INF/lib/`，打包 Spring Boot Loader 类，并在 `MANIFEST.MF` 中设置 `Main-Class: org.springframework.boot.loader.launch.JarLauncher` 与 `Start-Class` 指向业务启动类。

??? question "习题 3：Spring Boot 与 Spring Framework 的边界"

    团队中有新人认为“用了 Spring Boot 3 之后就不再依赖 Spring Framework，所有注解和容器都是 Spring Boot 重写的”。请指出该认知的误区，并分别列举三个属于 Spring Framework 和三个属于 Spring Boot 的核心能力或注解。

    ??? note "参考解答"

        Spring Boot 并非替代 Spring Framework，而是建立在 Spring Framework 6.x 之上的约定装配层与运行底座。

        - **属于 Spring Framework**：IoC 容器（`ApplicationContext` / `BeanFactory`）、依赖注入与组件声明（`@Component`、`@Service`、`@Autowired`）、Spring MVC 与声明式事务（`@RestController`、`DispatcherServlet`、`@Transactional`、`RestClient`）。
        - **属于 Spring Boot**：Starter 依赖管理（`spring-boot-starter-*` 与 BOM）、基于条件注解的自动装配（`@SpringBootApplication`、`@AutoConfiguration`、`@ConditionalOnMissingBean`）、外部化配置绑定与内嵌容器/Actuator（`@ConfigurationProperties`、内嵌 Tomcat 集成、`/actuator/health`）。

## 参考资料

- [Spring Boot 3.4 Reference Documentation](https://docs.spring.io/spring-boot/3.4/index.html)
- [Spring Boot 3.4: Structuring Your Code](https://docs.spring.io/spring-boot/3.4/reference/using/structuring-your-code.html)
- [Spring Boot 3.4: Executable Jar Format](https://docs.spring.io/spring-boot/3.4/specification/executable-jar/index.html)
- [Spring Boot 3.4: Starters](https://docs.spring.io/spring-boot/3.4/reference/using/build-systems.html#using.build-systems.starters)
- [Spring Framework 6.2 Overview](https://docs.spring.io/spring-framework/reference/overview.html)
