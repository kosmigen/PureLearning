# 测试切片、Actuator 与部署

应用代码写完之后，能否安全上线取决于三件事：自动化测试是否覆盖了真实装配与持久化边界，运行时指标与探针是否准确反映实例状态，以及发布与停机过程是否做到流量无损。本文以 **JDK 21 LTS** 与 **Spring Boot 3.4.x（Spring Framework 6.2 + JUnit 5 + Testcontainers）** 为基准，系统梳理全量上下文测试与测试切片分层、`@MockitoBean` 依赖替换、Testcontainers 真实容器集成测试、Actuator 探针与 Prometheus 指标暴露、Graceful Shutdown 优雅停机机制及生产部署核对清单。纯 JUnit 5 与 Mockito 基础见 [JUnit 5 与 Mockito 测试](../04-engineering/02-testing-junit5-and-mockito.md)，多阶段 Docker 分层打包与 JVM 容器内存调优见 [打包部署与可观测性](../04-engineering/05-packaging-and-observability.md)。

## @SpringBootTest 全量上下文与测试切片分层

所有用例都标注 `@SpringBootTest` 会拖慢构建反馈，所有用例都用纯 Mockito 又测不到 JSON 序列化、路径路由、安全过滤链与数据库 SQL 方言。Spring Boot 提供按层裁剪自动装配范围的**测试切片（Test Slices）**，让不同层次的验证各司其职：

| 测试注解 | 装配的上下文范围 | 默认事务/数据库行为 | 典型验证目标 |
| :--- | :--- | :--- | :--- |
| 无 Spring 注解（纯 JUnit 5） | 不启动 Spring 容器 | 无 | 领域模型计算、状态机、边界条件与纯算法 |
| `@WebMvcTest(XxxController.class)` | 仅加载目标 Controller、`@ControllerAdvice`、消息转换器、过滤器与 Spring Security 配置；**不扫描 `@Service` 与 `@Repository`** | 无数据库连接 | URL 路由、参数校验（`@Valid`）、错误映射、权限规则与 JSON 契约 |
| `@DataJpaTest` | 仅加载 `@Entity`、Spring Data JPA Repository、Hibernate 与 `TestEntityManager` | 每个测试方法自动包裹 `@Transactional` 并在结束后回滚；默认替换为内存库（接真实容器需禁替换） | 实体映射、自定义 JPQL/原生 SQL、索引约束与分页逻辑 |
| `@JdbcTest` | 仅加载 `DataSource`、`JdbcClient`、`JdbcTemplate` 与事务管理器 | 每个测试方法默认回滚 | `JdbcClient` / 原生 SQL DAO 与数据库约束 |
| `@JsonTest` | 仅加载 Jackson `ObjectMapper` 与 `JacksonTester` | 无 | 复杂日期格式、枚举、多态类型序列化与反序列化 |
| `@SpringBootTest` | 扫描并启动完整 `ApplicationContext` | 默认不自动回滚（测试类手动加 `@Transactional` 仅对同线程生效） | 跨层端到端装配、管理端点、容器配置与真实 HTTP 链路 |

### @SpringBootTest 的四种 WebEnvironment

| 模式 | 行为说明 | 适用场景 |
| :--- | :--- | :--- |
| `WebEnvironment.MOCK`（默认） | 不启动真实嵌入式容器，提供 `MockMvc` 在测试线程内直接调用 `DispatcherServlet` | 验证完整 Bean 装配与业务闭环，速度较快 |
| `WebEnvironment.RANDOM_PORT` | 在系统分配的随机端口启动真实 Tomcat/Jetty，搭配 `@LocalServerPort` 与 `TestRestTemplate` / `WebTestClient` | 验证真实网络栈、序列化、过滤器顺序、Actuator 管理端点与并发行为 |
| `WebEnvironment.DEFINED_PORT` | 监听 `server.port` 固定端口 | 极少使用，并行构建时易触发端口冲突 |
| `WebEnvironment.NONE` | 不创建 Web 环境，仅加载基础容器 Bean | 批处理任务、消息消费者、纯 Service 集成测试 |

在 `RANDOM_PORT` 模式下，客户端测试代码跑在 JUnit 主线程，服务端接口跑在 Tomcat 工作线程，二者使用完全不同的 `ThreadLocal` 与数据库连接。因此**给 `RANDOM_PORT` 测试类标注 `@Transactional` 无法自动回滚服务端已经提交的数据库写入**，测试数据必须通过清理脚本、独立表截断或独立测试标识来隔离。

### Spring TestContext 上下文缓存原理

启动一次完整的 `@SpringBootTest` 往往耗时数秒。Spring TestContext 框架内部维护了 `DefaultContextCache`（默认上限 32 个上下文），以 `MergedContextConfiguration`（配置类集合、激活 Profile、测试属性源、Bean 覆写声明等）作为缓存键。只要两个测试类的上下文配置签名一致，后续测试就会直接复用已启动的容器。

两个常见的做法会破坏缓存并让 CI 耗时成倍膨胀：

- **滥用 `@DirtiesContext`**：强制在测试前后销毁并重建整个 Spring 容器，应优先改为清理测试数据或隔离状态。
- **在大量 `@SpringBootTest` 类上各自声明不同的 `@MockitoBean` 或 `@TestPropertySource`**：每次不同的 Bean 覆写组合都会生成新的缓存键并触发一次全新上下文启动。需要共享容器的集成测试应通过统一的基类或共享 `@TestConfiguration` 收敛配置变体。

## 使用 @MockitoBean 替换依赖（Spring Boot 3.4 新标准）

从 **Spring Boot 3.4（底层 Spring Framework 6.2）** 起，Spring 正式引入框架级 Bean 覆写注解 **`@MockitoBean`** 与 **`@MockitoSpyBean`**（位于 `org.springframework.test.context.bean.override.mockito` 包），全面取代并废弃了旧版 Spring Boot 专有的 `@MockBean` 与 `@SpyBean`。

需要分清两个容易混淆的注解：

- Mockito 原生 `@Mock`：只创建脱离 Spring 容器的普通 Java 模拟对象，用于纯 JUnit 单元测试。
- Spring Test `@MockitoBean`：向当前测试的 Spring `ApplicationContext` 中注册或替换对应类型的 Bean，使容器内的 Controller 或 Service 能够通过依赖注入自动拿到这个 Mock 实例，并在每个测试方法结束后自动重置调用状态。

引入 `org.springframework.boot:spring-boot-starter-test`（Spring Boot 3.4 BOM 自动对齐 JUnit 5、Mockito 5、AssertJ 与 MockMvc）后，典型的 Web 切片测试如下：

```java title="src/test/java/demo/OrderControllerWebTest.java（Spring Boot 3.4 @WebMvcTest + @MockitoBean）"
package demo;

import java.math.BigDecimal;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(OrderController.class)
class OrderControllerWebTest {

    @Autowired
    private MockMvc mockMvc;

    @MockitoBean
    private OrderService orderService;

    @Test
    void createsOrderAndReturnsJsonContract() throws Exception {
        when(orderService.createOrder(any()))
            .thenReturn(new OrderResponse(1001L, "CREATED", new BigDecimal("88.50")));

        mockMvc.perform(post("/api/orders")
                .contentType(MediaType.APPLICATION_JSON)
                .content("""
                    {"sku":"BOOK-21","quantity":2}
                    """))
            .andExpect(status().isCreated())
            .andExpect(jsonPath("$.orderId").value(1001))
            .andExpect(jsonPath("$.status").value("CREATED"))
            .andExpect(jsonPath("$.total").value(88.50));

        verify(orderService).createOrder(any());
    }

    @Test
    void rejectsInvalidQuantityBeforeCallingService() throws Exception {
        mockMvc.perform(post("/api/orders")
                .contentType(MediaType.APPLICATION_JSON)
                .content("""
                    {"sku":"BOOK-21","quantity":0}
                    """))
            .andExpect(status().isBadRequest());

        verifyNoInteractions(orderService);
    }
}
```

若项目同时引入了 `spring-boot-starter-security`，`@WebMvcTest` 会自动启用安全过滤链，此时需同步 `@Import(SecurityConfig.class)` 并配合 `spring-security-test` 的 `user(...)` 与 `csrf()`（详见 [认证授权与 Spring Security](05-security-and-auth.md)）。

## Testcontainers 真实容器集成测试

用 H2 内存数据库替代表明生产使用的 PostgreSQL 或 MySQL，往往会埋下线上隐患：PostgreSQL 的 `JSONB` 运算符、`INSERT ... ON CONFLICT`、部分索引与 CTE 语法，MySQL InnoDB 的字符集排序规则、间隙锁与隐式类型转换，在 H2 兼容模式下都会出现行为偏差甚至语法报错。

**Testcontainers** 允许在测试阶段通过 Docker API 按需拉起与生产同版本的真实数据库、Redis 或 Kafka 容器，并在测试结束后由 Ryuk 辅助容器自动清理。

### 依赖配置与 @ServiceConnection 自动注入

Spring Boot 3.4 结合 `spring-boot-testcontainers` 提供的 **`@ServiceConnection`**，无需再手写繁琐的 `@DynamicPropertySource` 来拼接 `spring.datasource.url`——框架会自动从容器实例提取映射端口、库名与凭据并注册 `JdbcConnectionDetails`：

```xml title="pom.xml（Testcontainers 与 PostgreSQL 测试依赖）"
<dependencies>
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-test</artifactId>
    <scope>test</scope>
  </dependency>
  <dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-testcontainers</artifactId>
    <scope>test</scope>
  </dependency>
  <dependency>
    <groupId>org.testcontainers</groupId>
    <artifactId>junit-jupiter</artifactId>
    <scope>test</scope>
  </dependency>
  <dependency>
    <groupId>org.testcontainers</groupId>
    <artifactId>postgresql</artifactId>
    <scope>test</scope>
  </dependency>
</dependencies>
```

在 `@DataJpaTest` 中对接真实 PostgreSQL 容器时，必须显式关闭默认的嵌入式数据库替换（`Replace.NONE`）：

```java title="src/test/java/demo/BookRepositoryIT.java（@DataJpaTest + @ServiceConnection）"
package demo;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.jdbc.AutoConfigureTestDatabase;
import org.springframework.boot.test.autoconfigure.orm.jpa.DataJpaTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

import static org.assertj.core.api.Assertions.assertThat;

@DataJpaTest
@Testcontainers
@AutoConfigureTestDatabase(replace = AutoConfigureTestDatabase.Replace.NONE)
class BookRepositoryIT {

    // 声明为 static，使当前测试类内所有测试方法复用同一个数据库容器
    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:17-alpine");

    @Autowired
    private BookRepository bookRepository;

    @Test
    void persistsAndQueriesWithRealPostgresDialect() {
        Book saved = bookRepository.saveAndFlush(new Book("Effective Java", 5));

        assertThat(bookRepository.findById(saved.getId()))
            .isPresent()
            .get()
            .extracting(Book::getCopies)
            .isEqualTo(5);
    }
}
```

当项目存在数十个集成测试类时，建议抽取一个全局共享的 `@TestConfiguration(proxyBeanMethods = false)` 定义单个 `@Bean @ServiceConnection PostgreSQLContainer<?>`（配合 `@Import(TestcontainersConfig.class)`），或使用静态单例容器基类，确保整次 `mvn verify` 只启动一次 PostgreSQL 容器，并保持 Spring TestContext 缓存命中。本地开发调试时，还可以借助 Spring Boot 3.1+ 的 `SpringApplication.from(Main::main).with(TestcontainersConfig.class).run(args)` 直接一键拉起依赖容器启动应用。

## Spring Boot Actuator 健康探针与 Prometheus 指标暴露

引入 `org.springframework.boot:spring-boot-starter-actuator` 与 `io.micrometer:micrometer-registry-prometheus` 后，应用即具备生产级健康检查、运行时诊断与 Prometheus 指标拉取能力。

### 核心端点与安全收敛策略

Spring Boot 3.4 默认通过 HTTP **只暴露 `health` 一个端点**（JMX 默认全部暴露）。常见生产端点及其暴露风险如下：

| 端点路径 | 提供的能力 | 敏感度与生产暴露策略 |
| :--- | :--- | :--- |
| `/actuator/health` | 综合健康状态及 `liveness`/`readiness` 探针组 | 低；按需向内网探针开放，`show-details` 设为 `never` 或 `when_authorized` |
| `/actuator/prometheus` | Micrometer 转换后的 Prometheus 文本格式指标 | 中；仅对监控采集内网开放，不直接暴露至公网 |
| `/actuator/info` | 构建版本、Git Commit 与运行元信息 | 低；适合验证上线版本，避免输出敏感主机配置 |
| `/actuator/metrics` | JVM、HikariCP、HTTP 延迟等单指标查询 | 中；仅限内网运维访问 |
| `/actuator/loggers` | 在线动态调整指定包的日志级别 | 高（可被滥用触发海量日志写满磁盘）；仅限受鉴权内网运维接口 |
| `/actuator/env`、`threaddump`、`heapdump` | 环境变量、线程快照与完整堆内存转储 | **极高**（`heapdump` 包含内存中明文密钥、会话令牌与用户数据）；生产默认禁止 HTTP 暴露 |

生产配置应将管理端口与业务端口物理分离（`management.server.port=8081`），并在 Kubernetes NetworkPolicy 或防火墙层只允许监控系统与 kubelet 访问 `8081`，严禁在公网入口配置 `management.endpoints.web.exposure.include=*`。

### Kubernetes Liveness 与 Readiness 探针设计

在容器编排平台（如 Kubernetes）中，Spring Boot Actuator 提供了两个语义截然不同的健康探针端点（检测到 K8s 环境时自动开启，本地也可通过 `management.endpoint.health.probes.enabled=true` 手动开启）：

- **存活探针 `/actuator/health/liveness`（`LivenessState`）**：
  反映应用进程本身是否陷入不可恢复的故障（`CORRECT` vs `BROKEN`）。一旦连续探测失败，kubelet 会**强制杀掉并重启该 Pod**。
  **关键原则：严禁将数据库、Redis 或下游微服务纳入 `liveness` 检查组**。假设数据库短暂抖动 10 秒，如果所有应用实例的 `liveness` 都因为连不上数据库返回 `503`，Kubernetes 会同时重启全部原本健康的 Pod，导致数据库恢复瞬间遭遇大规模冷启动风暴与连接洪峰（级联雪崩）。
- **就绪探针 `/actuator/health/readiness`（`ReadinessState`）**：
  反映该实例当前是否具备承接新流量的条件（`ACCEPTING_TRAFFIC` vs `REFUSING_TRAFFIC`）。探测失败时，Kubernetes **不会重启 Pod**，只会临时将其 IP 从 Service Endpoints 摘除，停止向它转发新流量。应用启动初始化未完成或收到停机信号时，`ReadinessState` 会自动切换为 `REFUSING_TRAFFIC`。

```yaml title="src/main/resources/application.yml（Actuator 探针、Prometheus 与优雅停机生产基线）"
server:
  port: 8080
  # Spring Boot 3.4 起默认即为 graceful，显式写出便于跨版本审计
  shutdown: graceful

spring:
  lifecycle:
    timeout-per-shutdown-phase: 30s
  task:
    execution:
      shutdown:
        await-termination: true
        await-termination-period: 25s

management:
  server:
    port: 8081
  endpoints:
    web:
      exposure:
        include: health,info,prometheus
  endpoint:
    health:
      show-details: when_authorized
      probes:
        enabled: true
      group:
        liveness:
          include: livenessState
        readiness:
          include: readinessState,db
  metrics:
    tags:
      application: ${spring.application.name:order-service}
    distribution:
      percentiles-histogram:
        http.server.requests: true
```

### 自定义 HealthIndicator 与低基数业务指标

除内置指标（JVM 内存/GC、Tomcat 线程、HikariCP 活跃与等待连接数、HTTP 请求分位数）外，业务通常需要暴露自定义指标与关键组件健康检查：

```java title="OrderMetricsRecorder.java（Micrometer 自定义业务指标示例）"
package demo;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.springframework.stereotype.Component;

@Component
public class OrderMetricsRecorder {
    private final MeterRegistry registry;
    private final Timer checkoutTimer;

    public OrderMetricsRecorder(MeterRegistry registry) {
        this.registry = registry;
        this.checkoutTimer = Timer.builder("order.checkout.duration")
            .description("订单结算核心耗时")
            .publishPercentileHistogram()
            .register(registry);
    }

    public <T> T recordCheckout(String channel, java.util.function.Supplier<T> action) {
        T result = checkoutTimer.record(action);
        // 标签值必须严格低基数（如渠道枚举、状态码），绝不放入 userId / orderId / 原始 URL
        Counter.builder("order.created.total")
            .tag("channel", channel)
            .register(registry)
            .increment();
        return result;
    }
}
```

Prometheus 为每组唯一的指标名 + 标签键值对建立一条独立的时间序列（Time Series）。把 `orderId`、`userId`、`traceId` 或未经模板化的路径（如 `/orders/98271`）写入标签会引发**高基数爆炸（Cardinality Explosion）**，迅速耗尽应用堆内存与 Prometheus 时序库内存。高基数明细应写入结构化日志或分布式链路追踪 Span 属性，而非指标标签。

## Graceful Shutdown 优雅停机机制与时序

滚动发布、节点缩容或容器重建时，如果进程直接 `kill -9` 立即退出，正在执行的数据库事务、支付回调或 HTTP 响应会被拦腰截断，客户端将收到大量 `502 Bad Gateway` 或连接重置错误。

从 **Spring Boot 3.4** 开始，`server.shutdown` 的默认值已由旧版的 `immediate` 正式切换为 **`graceful`**，默认单阶段宽限期为 `spring.lifecycle.timeout-per-shutdown-phase=30s`。在 Kubernetes 环境下，实现真正的零报错滚动发布需要编排层与 JVM 进程按严格时序协同：

```mermaid
flowchart TD
    DEL["K8s 发起 Pod 终止"] -->|"异步更新 Endpoints 与 kube-proxy"| NET["网关 / Service 摘除该 Pod 流量"]
    DEL -->|"先执行 preStop Hook"| PRE["preStop 等待 5~10s (覆盖网络摘流传播延迟)"]
    PRE -->|"容器向 PID 1 发送 SIGTERM"| SIG["Spring Boot 收到 SIGTERM"]
    SIG -->|"切换 AvailabilityState"| RDY["Readiness 立即返回 503 REFUSING_TRAFFIC"]
    RDY -->|"Web 容器拒收新请求"| DRAIN["等待在途请求完成 (上限 timeout-per-shutdown-phase)"]
    DRAIN -->|"排空异步线程池与关闭 HikariCP"| EXIT["进程以退出码 0 正常结束"]
    EXIT -.->|"必须早于 terminationGracePeriodSeconds"| KILL["超过宽限期将触发 SIGKILL 强杀"]
```

配置 Kubernetes 停机参数时，必须满足两条硬性约束：

1. **用 `preStop` 弥补异步摘流窗口**：Kubernetes 移除 Service Endpoints 与向容器发送 `SIGTERM` 是**并行异步**执行的。如果没有 `preStop`（如 `exec: ["sh", "-c", "sleep 10"]`），在 kube-proxy iptables/IPVS 规则刷新前的几秒内，新流量依然会打向已经进入停机拒绝状态的 Tomcat，引发偶发 `502`/`503`。
2. **宽限时间严格递增对齐**：`terminationGracePeriodSeconds` 必须大于 `preStop 耗时 + spring.lifecycle.timeout-per-shutdown-phase + 缓冲余量`（例如 `preStop: 10s`、`timeout-per-shutdown-phase: 30s`，则 `terminationGracePeriodSeconds` 至少设为 `55～60s`）。同时容器 `ENTRYPOINT` 必须使用 JSON 数组 `exec` 形式启动 `java`（而非 `sh -c` 壳层），确保 JVM 作为 PID 1 直接收到 `SIGTERM`。

下面的纯 **JDK 21** 独立程序用 `AtomicBoolean` 与 `ExecutorService.shutdown() / awaitTermination()` 模拟上述优雅停机状态机，清晰展示了收到停机信号后“Readiness 切为 503、拒绝新流量、等待在途请求自然完成再退出”的精确顺序：

```java title="GracefulProbeDemo.java"
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

public class GracefulProbeDemo {

    static final class MiniWebRuntime {
        private final AtomicBoolean livenessOk = new AtomicBoolean(true);
        private final AtomicBoolean readinessAccepting = new AtomicBoolean(true);
        private final AtomicInteger inFlight = new AtomicInteger(0);
        private final ExecutorService workers = Executors.newFixedThreadPool(2);

        String probeLiveness() {
            return livenessOk.get() ? "200 {\"status\":\"UP\"}" : "503 {\"status\":\"DOWN\"}";
        }

        String probeReadiness() {
            return readinessAccepting.get()
                ? "200 {\"status\":\"UP\"}"
                : "503 {\"status\":\"OUT_OF_SERVICE\"}";
        }

        void handleOrder(String reqId, CountDownLatch entered, CountDownLatch releaseWork) {
            if (!readinessAccepting.get()) {
                System.out.println("[" + reqId + "] 拒绝新流量 -> 503 Service Unavailable");
                return;
            }
            inFlight.incrementAndGet();
            workers.submit(() -> {
                try {
                    System.out.println("[" + reqId + "] 开始处理在途请求 (inFlight=" + inFlight.get() + ")");
                    entered.countDown();
                    releaseWork.await();
                    System.out.println("[" + reqId + "] 在途请求正常返回 -> 200 OK");
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    inFlight.decrementAndGet();
                }
            });
        }

        void gracefulShutdown(long timeoutMillis, CountDownLatch readinessFlipped)
                throws InterruptedException {
            System.out.println("[SIGTERM] 收到停机信号 -> 标记 Readiness 为 REFUSING_TRAFFIC");
            readinessAccepting.set(false);
            readinessFlipped.countDown();
            workers.shutdown();
            boolean drained = workers.awaitTermination(timeoutMillis, TimeUnit.MILLISECONDS);
            System.out.println("[Shutdown] 排空完成=" + drained + ", 剩余在途请求=" + inFlight.get());
        }
    }

    public static void main(String[] args) throws Exception {
        MiniWebRuntime app = new MiniWebRuntime();
        System.out.println("启动就绪: liveness=" + app.probeLiveness()
            + ", readiness=" + app.probeReadiness());

        CountDownLatch req1Entered = new CountDownLatch(1);
        CountDownLatch releaseReq1 = new CountDownLatch(1);
        app.handleOrder("req-1", req1Entered, releaseReq1);
        req1Entered.await();

        CountDownLatch readinessFlipped = new CountDownLatch(1);
        Thread shutdownThread = new Thread(() -> {
            try {
                app.gracefulShutdown(3000, readinessFlipped);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        });
        shutdownThread.start();
        readinessFlipped.await();

        System.out.println("停机期间探针: liveness=" + app.probeLiveness()
            + ", readiness=" + app.probeReadiness());

        app.handleOrder("req-2", new CountDownLatch(0), new CountDownLatch(0));
        releaseReq1.countDown();
        shutdownThread.join();
    }
}
```

**运行输出**（JDK 21）：

```text
启动就绪: liveness=200 {"status":"UP"}, readiness=200 {"status":"UP"}
[req-1] 开始处理在途请求 (inFlight=1)
[SIGTERM] 收到停机信号 -> 标记 Readiness 为 REFUSING_TRAFFIC
停机期间探针: liveness=200 {"status":"UP"}, readiness=503 {"status":"OUT_OF_SERVICE"}
[req-2] 拒绝新流量 -> 503 Service Unavailable
[req-1] 在途请求正常返回 -> 200 OK
[Shutdown] 排空完成=true, 剩余在途请求=0
```

## 生产部署核对清单

将 Spring Boot 3.4 服务推向生产前，可按以下五个维度逐项核对，把常见运维事故拦截在上线前：

| 核对维度 | 必检项与推荐基线 |
| :--- | :--- |
| **镜像与 JVM 运行时** | 采用多阶段构建与 `java -Djarmode=tools -jar app.jar extract --layers --launcher` 分层镜像；以非 `root` 用户运行；`ENTRYPOINT` 用 `exec` 形式保证 PID 1 接管 `SIGTERM`；配置 `-XX:MaxRAMPercentage=70.0`（为堆外/元空间/线程栈预留余量）与 `-XX:+ExitOnOutOfMemoryError` |
| **外部化配置与密钥** | 数据库口令、JWT 私钥、第三方 API Key 全部通过环境变量或密钥管理系统（K8s Secret/Vault）注入，仓库零明文；确认已关闭 `spring-boot-devtools`、公网 Swagger/OpenAPI 文档与 `spring.jpa.open-in-view=false`（配置加载优先级见 [自动装配与外部化配置](02-auto-configuration.md)） |
| **超时、连接池与停机** | 所有 `RestClient` / HTTP 客户端、数据库查询与 `@Transactional` 均配置有限超时；HikariCP 连接池大小与数据库最大连接数匹配（见 [JDBC 与 HikariCP 连接池](../05-data-and-persistence/01-jdbc-and-connection-pool.md)）；确认 `server.shutdown=graceful`、异步线程池开启 `await-termination` 且 K8s `terminationGracePeriodSeconds > preStop + shutdownTimeout` |
| **Actuator 与可观测性** | 管理端口独立于业务端口（`management.server.port`）并隔离至内网；仅暴露 `health,info,prometheus`；`liveness` 严禁耦合外部数据库/下游依赖；日志输出至 `stdout` 结构化 JSON 并携带 `traceId`/`spanId`；自定义 Micrometer 指标零高基数标签 |
| **安全与回滚兼容** | 对外统一经 HTTPS 终结；CORS 白名单收敛且无通配符叠加凭据；数据库变更遵循 Expand-and-Contract（先加兼容列/双写，待新版本稳定且旧实例完全退出后再删旧列），确保新版本异常时能无损回滚至上一版镜像 |

## 习题

??? question "习题 1：RANDOM_PORT 集成测试加 @Transactional 为何没有回滚数据"

    开发者编写了一个 `@SpringBootTest(webEnvironment = RANDOM_PORT)` 集成测试类，在测试类上标注了 `@Transactional`，随后用 `TestRestTemplate` 向 `POST /api/books` 发送真实 HTTP 请求插入了一本书。测试结束后发现该书记录依然残留在 PostgreSQL 测试容器中，干扰了后续测试方法。请解释原因并给出合理的清理策略。

    ??? note "参考解答"

        1. **原因分析**：`SpringBootTest` 的 `RANDOM_PORT` 模式会启动真实的嵌入式 Tomcat，测试方法本身运行在 JUnit 主线程，而 `POST /api/books` 的控制器与服务层代码运行在 Tomcat 的独立工作线程中。Spring 事务绑定在 `ThreadLocal` 上，JUnit 测试线程开启的事务不会传播到 Tomcat 线程；服务端执行完 `bookService.create(...)` 后即真实提交了物理事务，测试方法结束时回滚的只是 JUnit 线程上那个根本没执行过任何写入的空事务。
        2. **清理策略**：
           - 移除 `RANDOM_PORT` 测试类上的 `@Transactional`（避免制造“会自动回滚”的假象）；
           - 在测试方法上使用 `@Sql(scripts = "/cleanup.sql", executionPhase = Sql.ExecutionPhase.AFTER_TEST_METHOD)` 清理测试表，或使用 `@BeforeEach` 通过 `JdbcClient` 截断相关表；
           - 也可以让每条测试生成唯一随机业务键（如唯一 ISBN/请求号）降低用例间数据耦合，同时保留定期清理逻辑。

??? question "习题 2：数据库短暂抖动引发整个服务集群反复重启的探针排查"

    某服务在 Kubernetes 上部署了 12 个副本，配置了：

    ```yaml
    management:
      endpoint:
        health:
          probes:
            enabled: true
          group:
            liveness:
              include: livenessState,db,redis
    ```

    某天主库发生 15 秒主从切换，随后所有 12 个应用副本被 Kubernetes 集中杀掉并进入 `CrashLoopBackOff`，主库恢复后业务依然不可用了近 4 分钟。请分析根因并给出修复方案。

    ??? note "参考解答"

        1. **根因分析**：`liveness`（存活探针）的职责是判断**容器内进程本身是否死锁或损坏需要重启**。上述配置把外部依赖 `db` 与 `redis` 加入了 `liveness` 组。主库切换的 15 秒内，全部 12 个健康的应用实例连接数据库失败，`/actuator/health/liveness` 统统返回 `503 DOWN`。kubelet 误判全部 12 个进程都已损坏，并发杀掉并重启整个集群；重启后的 JVM 冷启动拉起连接池与缓存预热，又把刚切主完成的数据库打满，拖长恢复时间。
        2. **修复方案**：
           - 将 `liveness` 组严格收敛为仅包含进程自身状态：`management.endpoint.health.group.liveness.include=livenessState`（以及极少数确需重启才能自愈的内部死锁检测），绝不包含数据库、Redis 或外部 HTTP 依赖；
           - 根据业务容错策略配置 `readiness`（例如仅检查 `readinessState`，或在多实例隔离场景谨慎评估是否纳入 `db`——注意若全局唯一主库故障，把所有副本都摘出 Service 也同样会全站 503，通常更推荐保留 `readinessState` 并在业务层通过连接池重连与熔断降级应对短暂抖动）；
           - 配合配置 Kubernetes `startupProbe` 给冷启动预留充足时间，避免慢启动误杀。

??? question "习题 3：滚动发布偶发 502 与日志出现强制终止的时序诊断"

    某 Spring Boot 3.4 服务在 Kubernetes 滚动更新期间出现两类现象：（1）刚触发发布的前 3 秒内，部分正常客户端收到 Ingress 返回的 `502 Bad Gateway`；（2）存在少量耗时 25 秒的导出报表接口，在旧 Pod 关闭时被突然中断，容器退出码为 `137`。检查部署清单发现：未配置 `preStop`，`terminationGracePeriodSeconds: 20`，`spring.lifecycle.timeout-per-shutdown-phase: 30s`。请分别诊断两类现象并给出完整修复配置。

    ??? note "参考解答"

        1. **现象（1）前 3 秒偶发 502 的根因**：Kubernetes 删除 Pod 时异步通知 kube-proxy / Ingress 摘除该 Pod 的 Endpoint，同时几乎立刻向容器发送 `SIGTERM`。由于未配置 `preStop`，Tomcat 收到 `SIGTERM` 立即停止接收新连接或拒流，而此时上游 Ingress 尚未完成路由表更新，仍在向旧 Pod 转发新请求，导致连接被拒报 `502`。
        2. **现象（2）退出码 137 中断长请求的根因**：退出码 `137`（`128 + 9`）代表进程被 `SIGKILL` 强杀。虽然 Spring Boot 配置了 30 秒的优雅停机等待，但 Kubernetes 的 `terminationGracePeriodSeconds` 只有 20 秒，时间一到 kubelet 直接发送无法拦截的 `SIGKILL`，强行砍断了正在运行到第 20 秒的 25 秒报表请求。
        3. **修复配置**：
           - 在容器生命周期中增加 `preStop` 等待网络摘流传播（例如 `sleep 10`）；
           - 核对镜像 `ENTRYPOINT` 使用 `exec` 数组形式，确保 JVM 作为 PID 1 收到 `SIGTERM`；
           - 保持 `server.shutdown=graceful` 与 `spring.lifecycle.timeout-per-shutdown-phase=35s`（覆盖 25 秒长请求），并将 Kubernetes `terminationGracePeriodSeconds` 调大至 **`60`**（满足 `60 > 10 + 35` 并留出线程池与连接池关闭余量）。

## 参考资料

- [Spring Boot 3.4 · Testing Spring Boot Applications](https://docs.spring.io/spring-boot/3.4/reference/testing/spring-boot-applications.html)
- [Spring Framework 6.2 · Bean Overriding in Tests (@MockitoBean)](https://docs.spring.io/spring-framework/reference/testing/testcontext-framework/ctx-management/bean-overriding.html)
- [Spring Boot 3.4 · Testcontainers & @ServiceConnection](https://docs.spring.io/spring-boot/3.4/reference/testing/testcontainers.html)
- [Spring Boot 3.4 · Actuator Endpoints & Kubernetes Probes](https://docs.spring.io/spring-boot/3.4/reference/actuator/endpoints.html)
- [Spring Boot 3.4 · Graceful Shutdown](https://docs.spring.io/spring-boot/3.4/reference/web/graceful-shutdown.html)
- [Kubernetes Documentation · Configure Liveness, Readiness and Startup Probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)
