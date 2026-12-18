# SLF4J、Logback 与 MDC 日志

线上排查故障时，日志往往是唯一能还原现场的线索；但配置不当的日志框架也会在流量高峰拖垮应用吞吐、撑爆磁盘，或在异步线程中串用错误的请求编号。本文以 **JDK 21 LTS**、**SLF4J 2.0.x**、**Logback 1.5.x** 与 **Spring Boot 3.4.x** 为基准，梳理日志门面与桥接冲突排查、分级与占位符规范、Logback 滚动与异步配置、JSON 结构化日志、MDC 跨线程链路追踪机制，以及脱敏与性能边界。

## 日志门面模式、SLF4J 2.0 SPI 与桥接器冲突排查

Java 历史上出现过 `java.util.logging`（JUL）、Apache Commons Logging（JCL）、Log4j 1.x、Logback、Log4j 2 等多套日志体系。如果公共库与业务代码直接硬编码某个日志实现，应用集成多个第三方依赖时就会出现配置分裂、输出散落各处的问题。

**SLF4J（Simple Logging Facade for Java）** 采用门面模式解耦“写日志的接口”与“落盘的实现”：

- 业务代码与公共 SDK **只编译依赖 `org.slf4j:slf4j-api`**，源码中只导入 `org.slf4j.Logger`、`LoggerFactory` 与 `MDC`。
- 最终部署的应用服务在运行期选择一个具体实现，例如 `ch.qos.logback:logback-classic`（`<scope>runtime</scope>`，参见 [Maven 与项目结构](01-maven-and-project-layout.md) 中的依赖范围划分）。

与 1.7 版本依赖固定类 `StaticLoggerBinder` 的静态绑定不同，**SLF4J 2.0 全面改用标准的 `java.util.ServiceLoader`** 机制：启动时扫描类路径下所有 `META-INF/services/org.slf4j.spi.SLF4JServiceProvider` 文件，加载唯一的日志提供者（如 Logback 的 `LogbackServiceProvider`）。如果类路径里找不到任何提供者，SLF4J 会打印警告并退化为 `NOPLogger`，静默丢弃全部日志。

### 桥接器架构与两类常见冲突

当项目引入的老旧第三方库仍在调用 JCL、Log4j 1.x 或 JUL 时，需要通过 **SLF4J 桥接器（Bridge）** 将它们的日志统一重定向回 SLF4J，再交由 Logback 统一格式化和落盘：

```mermaid
flowchart LR
    APP["业务代码 (SLF4J API)"] -->|"直接调用"| API["slf4j-api 2.0"]
    L1["依赖库 A (Commons Logging)"] -->|"jcl-over-slf4j"| API
    L2["依赖库 B (Log4j 1.x)"] -->|"log4j-over-slf4j"| API
    L3["依赖库 C (JUL)"] -->|"jul-to-slf4j"| API
    API -->|"ServiceLoader 绑定"| LB["logback-classic (SLF4JServiceProvider)"]
    LB -->|"格式化与输出"| OUT["Console / RollingFile / Async Appender"]
```

排查日志依赖冲突时，首先要分清**桥接器（把旧 API 引流到 SLF4J）**与**适配器（让 SLF4J 委派给某具体实现）**的方向，避免混用：

| 依赖坐标（`org.slf4j`） | 角色方向 | 配套处理要求 |
| :--- | :--- | :--- |
| `jcl-over-slf4j` | 桥接器：JCL → SLF4J | 必须在 POM 中 `<exclusions>` 排除原始 `commons-logging` |
| `log4j-over-slf4j` | 桥接器：Log4j 1.x → SLF4J | 必须排除原始 `log4j:log4j`；**严禁**与 `slf4j-reload4j` 共存 |
| `jul-to-slf4j` | 桥接器：JUL → SLF4J | 需在启动期调用 `SLF4JBridgeHandler.removeHandlersForRootLogger()` 与 `install()`（Spring Boot 已自动配置） |
| `slf4j-reload4j` / `slf4j-jdk14` / `slf4j-jcl` | 适配器：SLF4J → 旧日志实现 | 仅在目标日志后端不是 Logback 时使用，不可与对应桥接器共存 |

生产排障中最常见的两类依赖冲突如下：

1. **多重提供者冲突（`Multiple SLF4J providers`）**：启动日志出现 `SLF4J(W): Class path contains multiple SLF4J providers.`，例如同时存在 `logback-classic` 与 `slf4j-simple` 或 `log4j-slf4j2-impl`。SLF4J 会随机按类路径加载顺序选中第一个，导致 `logback.xml` 完全不生效。使用 `mvn dependency:tree -Dverbose` 定位多余提供者并通过 `<exclusions>` 剔除。
2. **桥接死循环（`StackOverflowError`）**：类路径同时存在 `log4j-over-slf4j` 和 `slf4j-reload4j`（或 `jcl-over-slf4j` 和 `slf4j-jcl`），日志调用形成 `SLF4J -> Log4j -> SLF4J -> Log4j` 无限递归，应用启动即栈溢出崩溃。

Spring Boot 3.4.x 的 `spring-boot-starter-logging` 已默认组装好 `logback-classic`、`log4j-to-slf4j`（桥接 Log4j 2 API）和 `jul-to-slf4j`，并由 `spring-jcl` 处理 JCL 调用；若要切换为 Log4j 2 后端，必须先排除 `spring-boot-starter-logging` 再引入 `spring-boot-starter-log4j2`。

## 日志级别规范、参数化占位符与 SLF4J 2.0 Fluent API

### 五级日志分级边界

Logback 与 SLF4J 支持从细到粗五个级别：`TRACE < DEBUG < INFO < WARN < ERROR`。如果线上把可预期的参数错误记成 `ERROR`，告警系统会被噪音淹没；如果把关键状态变迁记成 `DEBUG`，线上出问题时又找不到线索。

| 级别 | 线上默认状态 | 适用事件 | 典型误用 |
| :--- | :--- | :--- | :--- |
| `TRACE` | 关闭 | 循环内部每一步变量值、协议逐字节解析 | 默认开启导致磁盘与 CPU 瞬间打满 |
| `DEBUG` | 关闭 | SQL 绑定参数、缓存命中详情、分支决策条件 | 把需要长期审计的交易记录降级到 `DEBUG` |
| `INFO` | 开启 | 服务启停、配置加载、核心业务节点完成（下单、支付回调） | 在高 QPS 循环内逐条打印明细 |
| `WARN` | 开启 | 可自动恢复的异常、超时重试、缓存击穿回源、接近阈值 | 对已导致请求彻底失败的异常仅打 `WARN` |
| `ERROR` | 开启 | 不可恢复故障、外部依赖持续不可用、数据一致性异常（需人工介入） | 把“用户密码错误”“表单校验失败”等客户端 4xx 记为 `ERROR` |

### 参数化占位符、异常堆栈与延迟求值

SLF4J 使用 `{}` 占位符推迟字符串拼接。只有当对应日志级别处于启用状态时，框架才会解析模板并替换参数：

```java title="SLF4J 2.0 常见写法与 Fluent API 示例（依赖 slf4j-api:2.0.16）"
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class PaymentHandler {
    private static final Logger log = LoggerFactory.getLogger(PaymentHandler.class);

    public void settle(String orderId, long amountCent) {
        // 1. 参数化占位符：DEBUG 关闭时不执行字符串拼接
        log.debug("开始结算订单 orderId={}, amountCent={}", orderId, amountCent);

        // 2. 避免参数提前求值：复杂序列化用 isDebugEnabled 或 SLF4J 2.0 Supplier 延迟计算
        log.atDebug()
            .addKeyValue("orderId", orderId)
            .addArgument(() -> buildHeavySnapshot(orderId))
            .log("结算前快照: {}");

        try {
            // 3. SLF4J 2.0 Fluent API：原生附加结构化键值对，JSON 日志自动提取字段
            log.atInfo()
                .addKeyValue("orderId", orderId)
                .addKeyValue("amountCent", amountCent)
                .log("支付结算完成");
        } catch (RuntimeException ex) {
            // 4. 末尾的 Throwable 不占用 {} 占位符，完整保留异常栈帧
            log.error("支付结算失败 orderId={}, amountCent={}", orderId, amountCent, ex);
            throw ex;
        }
    }

    private String buildHeavySnapshot(String orderId) {
        return "snapshot(" + orderId + ")";
    }
}
```

编写日志调用时需留意三个容易踩坑的语义细节：

1. **占位符不会阻止方法参数先求值**：写成 `log.debug("明细 {}", toJson(hugeList))` 时，Java 语义决定在进入 `log.debug` 之前 `toJson(hugeList)` 已经执行完毕，即便 `DEBUG` 关闭也白白消耗了 CPU 和堆内存。昂贵参数必须用 `if (log.isDebugEnabled())` 保护，或改用 SLF4J 2.0 的 `.addArgument(() -> toJson(hugeList))` 延迟 `Supplier`。
2. **完整传递 `Throwable` 而不是 `ex.getMessage()`**：把异常放在参数列表最后一位（不给它留 `{}`），Logback 会完整记录堆栈、cause 链与 suppressed 异常；如果写成 `log.error("失败: {}", ex.getMessage())`，一旦遇到 `NullPointerException` 这种消息为空的异常，排查现场将完全缺失行号和调用链。
3. **避免逐层“先打印再重抛”**：DAO、Service、Controller 三层各自 `log.error(..., ex)` 后继续 `throw ex`，同一条故障会重复打印三次完整堆栈。通常只在**最外层统一异常边界**（如全局异常处理器或异步任务入口）记录完整 `ERROR` 堆栈，内层只负责补充上下文并封装重抛。

## Logback 核心配置：Logger、RollingFileAppender 与 AsyncAppender

### Logger 命名层级与 `additivity`

Logback 中的 Logger 按包名点号构成树形继承结构（`cn.kosmigen.order.OrderService` 的父级依次是 `cn.kosmigen.order`、`cn.kosmigen`、`cn` 和 `ROOT`）。子 Logger 若未显式指定级别，会继承最近祖先的日志级别；此外，默认 `additivity="true"`，一条日志事件除了输出到当前 Logger 绑定的 Appender，还会向上冒泡给所有祖先 Logger 绑定的 Appender。

如果希望将安全审计日志单独写入专用文件而不重复出现在主日志或控制台里，必须在对应 `<logger>` 上显式设置 `additivity="false"`。

在 Spring Boot 项目中，建议将配置文件命名为 **`src/main/resources/logback-spring.xml`** 而非 `logback.xml`。原因在于 `logback.xml` 会在 Spring `Environment` 初始化之前被 Logback 原生加载，无法解析 `<springProfile>` 和 `<springProperty>` 标签。

### 生产级 `logback-spring.xml` 配置示例

```xml title="src/main/resources/logback-spring.xml"
<?xml version="1.0" encoding="UTF-8"?>
<configuration scan="false">
  <springProperty scope="context" name="APP_NAME" source="spring.application.name" defaultValue="app"/>
  <property name="LOG_DIR" value="${LOG_PATH:-./logs}"/>
  <property name="PATTERN"
            value="%d{yyyy-MM-dd HH:mm:ss.SSS} %-5level [%thread] [%X{traceId:-none}] %logger{36} - %msg%n"/>

  <!-- 本地开发：同步控制台输出 -->
  <appender name="CONSOLE" class="ch.qos.logback.core.ConsoleAppender">
    <encoder>
      <pattern>${PATTERN}</pattern>
      <charset>UTF-8</charset>
    </encoder>
  </appender>

  <!-- 生产文件：按天 + 单文件体积滚动，并限制磁盘总容量 -->
  <appender name="ROLLING_FILE" class="ch.qos.logback.core.rolling.RollingFileAppender">
    <file>${LOG_DIR}/${APP_NAME}.log</file>
    <rollingPolicy class="ch.qos.logback.core.rolling.SizeAndTimeBasedRollingPolicy">
      <fileNamePattern>${LOG_DIR}/${APP_NAME}.%d{yyyy-MM-dd}.%i.log.gz</fileNamePattern>
      <maxFileSize>100MB</maxFileSize>
      <maxHistory>14</maxHistory>
      <totalSizeCap>10GB</totalSizeCap>
    </rollingPolicy>
    <encoder>
      <pattern>${PATTERN}</pattern>
      <charset>UTF-8</charset>
    </encoder>
  </appender>

  <!-- 异步包装器：隔离业务线程与磁盘写 I/O -->
  <appender name="ASYNC_FILE" class="ch.qos.logback.classic.AsyncAppender">
    <appender-ref ref="ROLLING_FILE"/>
    <queueSize>4096</queueSize>
    <discardingThreshold>0</discardingThreshold>
    <neverBlock>true</neverBlock>
    <includeCallerData>false</includeCallerData>
  </appender>

  <!-- 独立审计 Logger：关闭向上冒泡，避免重复输出到 ROOT -->
  <logger name="AUDIT_LOG" level="INFO" additivity="false">
    <appender-ref ref="ASYNC_FILE"/>
  </logger>

  <!-- 控制第三方框架噪音 -->
  <logger name="org.hibernate.SQL" level="WARN"/>

  <springProfile name="dev,local">
    <root level="INFO">
      <appender-ref ref="CONSOLE"/>
    </root>
  </springProfile>

  <springProfile name="!dev &amp; !local">
    <root level="INFO">
      <appender-ref ref="ASYNC_FILE"/>
    </root>
  </springProfile>
</configuration>
```

### `RollingFileAppender` 与 `AsyncAppender` 关键参数取舍

1. **磁盘容量防线（`totalSizeCap`）**：仅设 `maxHistory=14` 不足以防止磁盘写满。若某天突发异常风暴，单日就可能产生几十 GB 滚动文件。同时配置 `maxFileSize`（单个分片上限）、`.gz` 归档后缀与 `totalSizeCap`（总磁盘上限），Logback 会在超限时自动淘汰最早归档。
2. **`AsyncAppender` 的吞吐与不丢日志权衡**：`AsyncAppender` 内部维护一个有界 `ArrayBlockingQueue` 和单条消费线程，业务线程把 `ILoggingEvent` 放入队列即可返回，避免磁盘 flush 抖动直接卡死业务线程池。其四个关键参数直接决定背压行为：

| 参数名 | Logback 默认值 | 内部行为与工程取舍 |
| :--- | :--- | :--- |
| `queueSize` | `256` | 阻塞队列容量。高并发服务默认 256 极易打满，通常调大至 `2048`～`8192` |
| `discardingThreshold` | `queueSize * 0.2`（20%） | 队列剩余容量低于该阈值时，**主动丢弃 `TRACE`/`DEBUG`/`INFO` 事件**，仅保留 `WARN`/`ERROR`。若要求非满队绝不丢 `INFO`，需显式设为 `0` |
| `neverBlock` | `false` | `false` 时队列满后调用 `queue.put()` **阻塞业务线程**；设为 `true` 时改为 `offer()`，队满直接丢日志以保护核心交易可用性 |
| `includeCallerData` | `false` | 是否在异步入队前采集调用栈（类名、方法名、行号）。开启后会同步构造栈追踪，严重削弱异步收益，生产环境保持 `false` |

> 容器化（Kubernetes / Docker）环境中，如果日志收集架构采用“标准输出 → 节点 Fluent Bit / Vector 采集”，应用通常直接将结构化 JSON 输出到 `stdout` 而不再写本地磁盘滚动文件，免去容器卷磁盘清理与文件句柄泄漏风险。

## JSON 结构化日志：Spring Boot 3.4 原生支持与 Logstash Encoder

传统纯文本日志在接入 ELK（Elasticsearch + Logstash + Kibana）或 Grafana Loki 时存在两个顽疾：多行异常堆栈容易被拆成数十条孤立记录，且业务字段变更会导致收集端正则（Grok）频繁失效。生产环境普遍采用 **单行 JSON 结构化日志**，每条日志本身就是一条带时间戳、级别、线程、MDC 字段和堆栈字符串的完整 JSON 对象。

### Spring Boot 3.4 原生结构化日志（零额外依赖）

从 **Spring Boot 3.4** 起，框架原生内置了对 **ECS**（Elastic Common Schema）、**Logstash** 与 **GELF** 三种 JSON 结构的支持，无需再额外引入 `logstash-logback-encoder` 即可开箱启用：

```yaml title="application-prod.yml（Spring Boot 3.4 原生结构化日志配置）"
logging:
  structured:
    format:
      console: ecs          # 可选 ecs / logstash / gelf，或自定义 StructuredLogFormatter 全限定类名
    json:
      add:
        service: order-api
        env: prod
```

启用后，MDC 中的 `traceId` / `spanId` 以及 SLF4J 2.0 Fluent API 写入的 `addKeyValue(...)` 键值对都会自动扁平化进 JSON 文档。单条 ECS JSON 输出格式示例如下：

```json title="ECS JSON 日志输出格式示例"
{"@timestamp":"2026-06-01T08:30:12.418Z","log.level":"INFO","process.thread.name":"http-nio-8080-exec-3","log.logger":"cn.kosmigen.payment.PaymentHandler","message":"支付结算完成","service":"order-api","env":"prod","traceId":"req-202","orderId":"ORD-9001","amountCent":9900}
```

### `logstash-logback-encoder` 的适用场景

如果是纯非 Spring Boot 应用，或需要高度定制 JSON 字段映射、自定义 `StructuredArguments` 与多路嵌套字段，仍可引入 `net.logstash.logback:logstash-logback-encoder`（8.x 适配 Logback 1.5），在 `logback.xml` 中将普通 `<encoder>` 替换为 `<encoder class="net.logstash.logback.encoder.LogstashEncoder"/>`。

## MDC 跨请求链路追踪与线程池传递问题

高并发服务中，几十个 HTTP 请求的日志在文件中交错输出。**MDC（Mapped Diagnostic Context，映射诊断上下文）** 允许在请求入口绑定一次 `traceId`、`userId` 等上下文字段，随后该线程内所有业务类与底层框架打印的日志都会自动附带这些字段，无需把 `traceId` 作为方法参数层层透传。

### 请求入口的清理规范与嵌套细节

在基于 `jakarta.servlet` 的 Web 应用中，应在最外层过滤器（如 `OncePerRequestFilter`）写入和清理 MDC，务必放在 `finally` 块或 `try-with-resources` 中：

```java title="Servlet Filter 中安全管理 MDC 的标准模式"
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.UUID;
import org.slf4j.MDC;
import org.springframework.web.filter.OncePerRequestFilter;

public class TraceIdFilter extends OncePerRequestFilter {
    private static final String HEADER = "X-Trace-Id";
    private static final String MDC_KEY = "traceId";

    @Override
    protected void doFilterInternal(HttpServletRequest request,
                                    HttpServletResponse response,
                                    FilterChain chain) throws ServletException, IOException {
        String incoming = request.getHeader(HEADER);
        String traceId = (incoming != null && !incoming.isBlank())
            ? incoming.strip()
            : UUID.randomUUID().toString().replace("-", "");
        response.setHeader(HEADER, traceId);

        try (var ignored = MDC.putCloseable(MDC_KEY, traceId)) {
            chain.doFilter(request, response);
        }
    }
}
```

注意 `MDC.putCloseable(key, value)` 的一个语义细节：退出 `try` 块调用 `close()` 时会直接执行 `MDC.remove(key)`。如果外层已经存在同名键，内层 `putCloseable` 关闭后**不会自动恢复外层旧值**；若存在嵌套覆盖需求，必须手动保存旧值并在 `finally` 中恢复。

### 底层 `ThreadLocal` 机制与线程池污染/丢失复现

Logback 1.3+ / 1.5+ 的 `LogbackMDCAdapter` 底层使用普通的 **`ThreadLocal<Map<String, String>>`**（已弃用早期容易引发脏数据静态继承的 `InheritableThreadLocal`）。结合 [线程池与 CompletableFuture](../03-concurrency-and-jvm/03-executors-and-async.md) 的线程复用机制，这会带来两个直接后果：

1. **忘记清理导致跨请求串号**：工作线程执行完任务 A 未调用 `MDC.remove` / `MDC.clear`，下一次复用同一条线程执行定时任务 B 时，B 的日志会莫名带上任务 A 的 `traceId`。
2. **跨线程池提交导致上下文丢失**：请求线程里设置了 MDC，随后通过 `ExecutorService.submit` 或 `CompletableFuture.supplyAsync` 把子任务交给另一条工作线程，工作线程的 `ThreadLocal` 是空的，`traceId` 变成 `none`。

下面的纯 JDK 21 程序用 `ThreadLocal<Map<String, String>>` 还原 `LogbackMDCAdapter` 的底层存储，并在单线程 `ThreadPoolExecutor` 上复现这两种现象，同时演示“提交点捕获快照 + 执行期写入 + `finally` 恢复原值”的安全传递模式：

```java title="MdcThreadPoolPropagationDemo.java"
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

public class MdcThreadPoolPropagationDemo {

    // 模拟 LogbackMDCAdapter 底层按线程隔离存储上下文的 ThreadLocal
    static final class MiniMdc {
        private static final ThreadLocal<Map<String, String>> HOLDER = new ThreadLocal<>();

        static void put(String key, String value) {
            Map<String, String> map = HOLDER.get();
            if (map == null) {
                map = new HashMap<>();
                HOLDER.set(map);
            }
            map.put(key, value);
        }

        static String get(String key) {
            Map<String, String> map = HOLDER.get();
            return map == null ? null : map.get(key);
        }

        static Map<String, String> getCopyOfContextMap() {
            Map<String, String> map = HOLDER.get();
            return map == null ? null : new HashMap<>(map);
        }

        static void setContextMap(Map<String, String> contextMap) {
            if (contextMap == null || contextMap.isEmpty()) {
                HOLDER.remove();
            } else {
                HOLDER.set(new HashMap<>(contextMap));
            }
        }

        static void clear() {
            HOLDER.remove();
        }
    }

    static Runnable withMdc(Runnable task) {
        Map<String, String> captured = MiniMdc.getCopyOfContextMap();
        return () -> {
            Map<String, String> previous = MiniMdc.getCopyOfContextMap();
            try {
                MiniMdc.setContextMap(captured);
                task.run();
            } finally {
                MiniMdc.setContextMap(previous);
            }
        };
    }

    static void log(String message) {
        String traceId = MiniMdc.get("traceId");
        System.out.printf("[%s] [traceId=%s] %s%n",
            Thread.currentThread().getName(),
            traceId == null ? "none" : traceId,
            message);
    }

    public static void main(String[] args) throws Exception {
        ExecutorService pool = new ThreadPoolExecutor(
            1, 1, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(8),
            Thread.ofPlatform().name("biz-worker-", 1).factory()
        );

        try {
            // 场景 1：工作线程写入后未清理，后续无关任务串用旧 traceId
            pool.submit(() -> {
                MiniMdc.put("traceId", "req-101");
                log("处理订单请求（忘记清理 MDC）");
            }).get();

            pool.submit(() -> log("凌晨定时刷新目录（被旧上下文污染）")).get();

            // 清理工作线程残留，验证场景 2
            pool.submit(MiniMdc::clear).get();

            // 场景 2：主线程持有 traceId，分别演示裸提交丢失与 withMdc 安全透传
            MiniMdc.put("traceId", "req-202");
            try {
                pool.submit(() -> log("裸提交异步任务（丢失 traceId）")).get();
                pool.submit(withMdc(() -> log("经 withMdc 包装的异步任务（正确透传）"))).get();
            } finally {
                MiniMdc.clear();
            }

            // 验证 withMdc 结束后已恢复工作线程原始状态，不再污染下一个任务
            pool.submit(() -> log("后续定时任务（保持干净）")).get();
        } finally {
            pool.shutdown();
        }
    }
}
```

**输出**

```text
[biz-worker-1] [traceId=req-101] 处理订单请求（忘记清理 MDC）
[biz-worker-1] [traceId=req-101] 凌晨定时刷新目录（被旧上下文污染）
[biz-worker-1] [traceId=none] 裸提交异步任务（丢失 traceId）
[biz-worker-1] [traceId=req-202] 经 withMdc 包装的异步任务（正确透传）
[biz-worker-1] [traceId=none] 后续定时任务（保持干净）
```

观察 `withMdc` 中两个 `getCopyOfContextMap()` 的执行线程：`captured` 在**提交任务的调用线程**中捕获，`previous` 在**实际执行的工作线程**中捕获并在 `finally` 中恢复。若工作线程执行前恰好处于 `CallerRunsPolicy`（由调用线程自己同步执行），保存并恢复 `previous` 还能避免调用线程自己的上下文被意外 `clear()` 清空。

### Spring 异步线程池、分布式追踪与 JDK 21 虚拟线程

- **Spring `TaskDecorator`**：在使用 `@Async` 或自定义 `ThreadPoolTaskExecutor` 时，配置 `executor.setTaskDecorator(runnable -> withMdc(runnable))` 即可统一透传 MDC，无需在每个业务提交点手动包装。
- **Micrometer Tracing 与 OpenTelemetry**：现代微服务通常不再自己造 `traceId` 过滤器，而是接入 Micrometer Tracing（搭配 `context-propagation`）或 OpenTelemetry Java Agent，自动跨 HTTP、RPC、MQ 与异步线程池传播 W3C `traceparent` 并将 `traceId`/`spanId` 同步写入 MDC（详见 [打包部署与可观测性](05-packaging-and-observability.md)）。
- **JDK 21 虚拟线程边界**：虚拟线程（见 [虚拟线程与结构化并发](../03-concurrency-and-jvm/04-virtual-threads.md)）虽然完整支持 `ThreadLocal`，但每个虚拟线程的 `MDC` 都会独立分配一份 `HashMap`。不要把虚拟线程放进线程池复用，也不要往 MDC 里塞入大对象；随着后续 JDK 将 `ScopedValue`（JDK 21 中为预览特性，需 `--enable-preview`）转正，轻量只读上下文的跨作用域传播开销将进一步降低。

## 敏感信息脱敏与日志性能边界

### 敏感信息脱敏策略

生产日志通常会汇入集中式检索平台，供研发、运维与审计多方查询。密码、密钥、Authorization / JWT 令牌、完整银行卡号、身份证号与明文手机号均属于严禁明文落盘的敏感字段。

工程上常见两种脱敏方案的取舍：

- **源头脱敏（推荐）**：在领域模型 / DTO 覆写 `toString()`、通过显式脱敏工具方法格式化敏感字段，或在自定义 JSON 序列化器中对标记字段脱敏。语义精确、CPU 开销极低，且不会误伤正常业务编号。
- **Logback 全局正则转换器（兜底手段）**：继承 `MessageConverter` 对整条格式化后的日志文本跑正则替换。虽然能兜住漏改的调用点，但在高 QPS 场景下对每条日志执行多组正则匹配会显著推高 CPU 占用，且容易把 11 位普通订单号误识别为手机号。

### 高吞吐服务日志性能清单

- **禁止在生产 Pattern 中使用 `%C`、`%M`、`%L` 或 `%caller`**：Logback 打印简单 `%logger` 只需读取 Logger 名称字符串；但打印真实类名（`%C`）、方法名（`%M`）和行号（`%L`）必须在每次打日志时捕获当前线程的调用栈帧，单条日志耗时可放大一个数量级。
- **避免在热路径打印大对象或完整请求体**：每次请求都把几百 KB 的 JSON 响应体打进 `INFO` 日志，会同时制造大量短命 `byte[]`/`char[]` 加剧 Young GC 停顿并打满磁盘带宽。
- **用运行时动态调级替代长期开启 `DEBUG`**：线上需要临时定位某个包的细节时，通过 Spring Boot Actuator 的 `POST /actuator/loggers/{loggerName}` 动态将单个包调整为 `DEBUG`，排查完毕立刻恢复为 `INFO`（参见 [测试、Actuator 与生产部署](../spring-boot/06-testing-actuator-and-deploy.md)）。

## 习题

??? question "习题 1：排查日志重复绑定与桥接死循环"

    某 Spring Boot 3.4 项目引入了一个第三方旧 SDK 后，分别遇到以下两种启动异常，请说明根本原因并给出 Maven `pom.xml` 修复思路：

    1. 控制台打印 `SLF4J(W): Class path contains multiple SLF4J providers.`，列出 `LogbackServiceProvider` 与 `SimpleServiceProvider`，导致 `logback-spring.xml` 配置的滚动文件未生成。
    2. 另一模块同时引入了 `org.slf4j:log4j-over-slf4j` 与 `org.slf4j:slf4j-reload4j`，启动记录第一条日志时直接抛出 `StackOverflowError`。

    ??? note "参考解答"

        1. **多重提供者冲突**：第三方 SDK 传递引入了 `org.slf4j:slf4j-simple`，与 Spring Boot 默认的 `logback-classic` 同时通过 `META-INF/services/org.slf4j.spi.SLF4JServiceProvider` 暴露了实现。SLF4J 2.0 选中了先加载的 `SimpleServiceProvider`，绕过了 Logback。修复方式：执行 `mvn dependency:tree -Dincludes=org.slf4j` 找到引入来源，在该 SDK 的 `<dependency>` 内使用 `<exclusions>` 排除 `org.slf4j:slf4j-simple`。
        2. **桥接死循环**：`log4j-over-slf4j` 把 Log4j 1.x 调用重定向到 SLF4J，`slf4j-reload4j` 又把 SLF4J 调用转发回 Log4j 1.x/Reload4j，形成 `SLF4J -> Log4j -> SLF4J` 无限递归。修复方式：确认项目最终使用的日志后端是 Logback 后，排除 `slf4j-reload4j`（以及原始 `log4j:log4j`），仅保留 `log4j-over-slf4j` 负责单向桥接。

??? question "习题 2：分析 `AsyncAppender` 默认参数在高流量磁盘抖动下的后果"

    某服务在 `logback-spring.xml` 中直接写了如下极简异步配置，未修改任何默认属性：

    ```xml
    <appender name="ASYNC_FILE" class="ch.qos.logback.classic.AsyncAppender">
      <appender-ref ref="ROLLING_FILE"/>
    </appender>
    ```

    在大促高峰期磁盘偶发卡顿数秒，运维发现两个看似矛盾的现象：① 大量 `INFO` 交易日志凭空消失了，而 `ERROR` 日志还在；② 随后接口响应时间突然飙升至数秒。请结合 `AsyncAppender` 默认参数解释这两个现象，并给出稳健的调整方案。

    ??? note "参考解答"

        两个现象恰好对应 `AsyncAppender` 默认值的两个阶段：
        1. **`INFO` 日志消失**：默认 `queueSize=256`、`discardingThreshold` 为队列容量的 20%（约 51）。磁盘抖动使消费线程写盘变慢，队列迅速堆积到剩余不足 51 格时，`AsyncAppender` 自动丢弃所有 `TRACE`/`DEBUG`/`INFO` 事件，仅允许 `WARN`/`ERROR` 入队。
        2. **接口延迟飙升**：若 `WARN`/`ERROR` 也继续涌入并把最后 51 格彻底塞满，因为 `neverBlock` 默认为 `false`，业务线程调用 `blockingQueue.put(event)` 会被同步阻塞等待消费线程腾出空位，磁盘 I/O 抖动最终反向拖慢全部 HTTP 请求线程。

        调整建议：根据业务 SLA 明确取舍——将 `queueSize` 提升至 `4096`～`8192` 吸收短时抖动；若允许极端背压下保交易、丢日志，设置 `neverBlock=true`；若 `INFO` 审计日志不可随意在 80% 满时就被抛弃，设置 `discardingThreshold=0`，同时监控磁盘 I/O 与队列丢弃情况。

??? question "习题 3：实现模型层日志脱敏并防止明文泄露"

    某登录审计场景记录了 `userId`、11 位手机号和 JWT 令牌。若直接打印 Java `record` 的默认 `toString()`，手机号与完整令牌会以明文写入日志。请编写一个纯 JDK 21 程序，通过脱敏工具方法与覆写 `toString()` 确保手机号只保留前 3 后 4 位、令牌只保留前 4 后 4 位并验证输出。

    ??? note "参考解答"

        在日志对象或值对象层覆写 `toString()`（或封装专用脱敏方法）可在不引入全局正则回溯开销的前提下从源头阻止敏感信息落盘：

        ```java title="LogMaskerDemo.java"
        public class LogMaskerDemo {
            static String maskPhone(String phone) {
                if (phone == null || phone.length() < 7) {
                    return "***";
                }
                return phone.substring(0, 3) + "****" + phone.substring(phone.length() - 4);
            }

            static String maskToken(String token) {
                if (token == null || token.length() <= 8) {
                    return "***";
                }
                return token.substring(0, 4) + "..." + token.substring(token.length() - 4);
            }

            record UserAuditView(long userId, String phone, String token) {
                // 覆写 toString 防止对象直接作为日志参数时泄露原文
                @Override
                public String toString() {
                    return "UserAuditView[userId=" + userId
                        + ", phone=" + maskPhone(phone)
                        + ", token=" + maskToken(token) + "]";
                }
            }

            public static void main(String[] args) {
                var view = new UserAuditView(10086L, "13800138000", "eyJhbGciOiJIUzI1NiJ9.payload.sig99");
                System.out.println("审计记录: " + view);
            }
        }
        ```

        **输出**

        ```text
        审计记录: UserAuditView[userId=10086, phone=138****8000, token=eyJh...ig99]
        ```

## 参考资料

- [SLF4J — User Manual & Fluent Logging API](https://www.slf4j.org/manual.html)
- [SLF4J — Bridging Legacy APIs](https://www.slf4j.org/legacy.html)
- [Logback — Configuration & Appenders](https://logback.qos.ch/manual/appenders.html)
- [Logback — Mapped Diagnostic Context (MDC)](https://logback.qos.ch/manual/mdc.html)
- [Spring Boot 3.4 Reference — Structured Logging](https://docs.spring.io/spring-boot/reference/features/logging.html#features.logging.structured)
