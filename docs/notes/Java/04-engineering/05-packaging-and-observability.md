# 打包部署与可观测性

代码通过单元测试后，还需要稳定地打包为可复现的制品、以合理的内存预算运行在容器环境中，并在上线后持续暴露指标、链路与运行时诊断信息。本文以 **JDK 21** 与 **Spring Boot 3.4** 为基准，系统介绍 Java 应用的打包形态、多阶段 Docker 分层镜像、JVM 容器内存模型、`jlink` 定制运行时，以及 Micrometer、Prometheus、OpenTelemetry 与 JFR 的可观测性实践。

## 打包形态：普通 JAR、Shade Fat JAR 与 Spring Boot 可执行 JAR

执行 `java -jar app.jar` 时，JVM 启动器会读取归档内 `META-INF/MANIFEST.MF` 的 `Main-Class` 属性来定位入口类，同时忽略命令行上的 `-cp` 选项。按照第三方依赖的组织方式，工程中常见三种交付产物：

| 维度 | 普通 JAR（Thin JAR） | Maven Shade Fat JAR（Uber JAR） | Spring Boot 可执行 JAR（Nested / Layered JAR） |
| :--- | :--- | :--- | :--- |
| 内部结构 | 仅含项目 `.class` 与资源文件，依赖放在外部 `lib/` 目录 | 将所有依赖 JAR 解压后打平合并到同一个归档根目录 | 业务类位于 `BOOT-INF/classes/`，依赖 JAR 完整保留在 `BOOT-INF/lib/` |
| 启动入口与类加载 | 应用类直接作为 `Main-Class`，由系统类加载器按 `Class-Path` 清单加载 | 合并后的应用类作为 `Main-Class`，系统类加载器直接加载 | `Main-Class` 为 `org.springframework.boot.loader.launch.JarLauncher`，由 `LaunchedClassLoader` 读取嵌套 JAR |
| 同名资源冲突风险 | 低（依赖各自隔离在独立 JAR 中） | 高（`META-INF/services/`、同名配置文件易相互覆盖，需显式配置合并器） | 低（各依赖保持独立归档边界，按依赖顺序读取资源） |
| Docker 镜像层复用 | 高（依赖目录与应用 JAR 可分两层拷贝） | 差（改动一行代码导致整个大 JAR 哈希失效） | 高（配合分层索引或 `extract` 解包，依赖层稳定复用） |
| 典型场景 | 库发布（SDK）、自控 `lib/` 的容器镜像、模块化 `jlink` 应用 | 命令行工具、Spark/Flink 任务包、轻量非 Spring 微服务 | Spring Boot Web / 批处理服务的标准交付件 |

### 普通 JAR 与 `MANIFEST.MF`

用 [Maven 与项目结构](01-maven-and-project-layout.md) 中的 `maven-jar-plugin` 可以为纯标准库程序写入 `Main-Class`；若存在第三方依赖，可配合 `maven-dependency-plugin` 把依赖复制到 `target/lib/` 并在清单中开启 `addClasspath` 与 `classpathPrefix`。这种形态天然支持将 `lib/` 与应用 JAR 分开拷贝进容器镜像层，启动时没有嵌套压缩包解码开销。

### Maven Shade Fat JAR 的两个典型陷阱

使用 `maven-shade-plugin` 将所有依赖合并成单个可执行 JAR 时，必须主动处理两类高频故障：

1. **SPI 与同名元数据覆盖**：JDBC 驱动、SLF4J 绑定或 Netty/gRPC 依赖 `META-INF/services/*` 进行服务发现。默认打平合并时，后解压的同名文件会直接覆盖前一个文件，导致运行期报 `No suitable driver` 或服务缺失。必须配置 `ServicesResourceTransformer` 将同名 SPI 文件按行合并。
2. **依赖签名校验失败**：部分第三方 JAR（如 BouncyCastle）自带 `META-INF/*.SF`、`*.DSA`、`*.RSA` 签名文件。打平重组后文件摘要发生变化，启动时会抛出 `SecurityException: Invalid signature file digest`，必须在过滤规则中排除这些签名文件。

```xml title="pom.xml（maven-shade-plugin 关键配置片段）"
<plugin>
  <groupId>org.apache.maven.plugins</groupId>
  <artifactId>maven-shade-plugin</artifactId>
  <version>3.6.0</version>
  <executions>
    <execution>
      <phase>package</phase>
      <goals><goal>shade</goal></goals>
      <configuration>
        <transformers>
          <transformer implementation="org.apache.maven.plugins.shade.resource.ManifestResourceTransformer">
            <mainClass>demo.Main</mainClass>
          </transformer>
          <transformer implementation="org.apache.maven.plugins.shade.resource.ServicesResourceTransformer" />
        </transformers>
        <filters>
          <filter>
            <artifact>*:*</artifact>
            <excludes>
              <exclude>META-INF/*.SF</exclude>
              <exclude>META-INF/*.DSA</exclude>
              <exclude>META-INF/*.RSA</exclude>
            </excludes>
          </filter>
        </filters>
      </configuration>
    </execution>
  </executions>
</plugin>
```

### Spring Boot 可执行 JAR 与分层解包

Spring Boot 3.2+ 对嵌套 JAR 加载器做了重构，入口类从旧版的 `org.springframework.boot.loader.JarLauncher` 迁移至 `org.springframework.boot.loader.launch.JarLauncher`，并在 Spring Boot 3.3+ 提供了标准的 `extract` 工具模式：

```bash
# 将可执行 JAR 拆解为按变更频率排序的分层目录，用于 Docker 缓存和更快的类加载
java -Djarmode=tools -jar target/order-service.jar extract --layers --launcher --destination extracted
```

解包后的目录默认包含四个层级：`dependencies`（稳定的第三方正式依赖）、`spring-boot-loader`（加载器本身）、`snapshot-dependencies`（快照依赖）和 `application`（业务代码与配置）。若进一步省略 `--launcher` 直接解包为普通 `lib/` + 入口 JAR，还可以配合 JVM 的类数据共享（CDS / AppCDS）显著缩短冷启动耗时（详见 [测试、Actuator 监控与容器化部署](../spring-boot/06-testing-actuator-and-deploy.md)）。

## 多阶段 Docker 镜像构建与分层缓存

把整个 Maven 源码仓库和完整 JDK 塞进生产容器，不仅会让镜像体积膨胀至 800 MiB 以上，还会暴露 `git`、`mvn`、编译器与源码等不必要的攻击面。生产构建普遍采用**多阶段构建（Multi-stage Build）+ 分层拷贝**的流水线：

```mermaid
flowchart LR
    A["Builder 阶段: JDK 21 + Maven"] -->|"BuildKit 挂载 .m2 缓存编译"| B["Fat JAR 产物"]
    B -->|"jarmode=tools extract"| C["4 个分层目录"]
    C -->|"低频层在前, 高频业务层在后"| D["Runtime 阶段: 精简 JRE + 非 root 用户"]
```

```dockerfile title="Dockerfile（Spring Boot 3.4 + JDK 21 多阶段分层构建）"
# 阶段 1：编译与依赖打包
FROM eclipse-temurin:21-jdk-jammy AS builder
WORKDIR /workspace
COPY mvnw pom.xml ./
COPY .mvn .mvn
# 先拉取依赖，利用 Docker BuildKit 缓存避免每次重建全量下载
RUN --mount=type=cache,target=/root/.m2 ./mvnw -B dependency:go-offline
COPY src src
RUN --mount=type=cache,target=/root/.m2 ./mvnw -B clean package -DskipTests \
    && java -Djarmode=tools -jar target/*.jar extract --layers --launcher --destination target/extracted

# 阶段 2：极简运行镜像
FROM eclipse-temurin:21-jre-jammy AS runtime
WORKDIR /app

# 创建非特权运行账户
RUN groupadd --system app && useradd --system --gid app app

# 按变更频率从低到高逐层复制，最大化镜像层缓存命中率
COPY --from=builder --chown=app:app /workspace/target/extracted/dependencies/ ./
COPY --from=builder --chown=app:app /workspace/target/extracted/spring-boot-loader/ ./
COPY --from=builder --chown=app:app /workspace/target/extracted/snapshot-dependencies/ ./
COPY --from=builder --chown=app:app /workspace/target/extracted/application/ ./

USER app
EXPOSE 8080

# 使用 exec 形式，保证 java 进程作为 PID 1 直接接收 SIGTERM 触发优雅停机
ENTRYPOINT ["java", \
  "-XX:MaxRAMPercentage=70.0", \
  "-XX:InitialRAMPercentage=70.0", \
  "-XX:+ExitOnOutOfMemoryError", \
  "org.springframework.boot.loader.launch.JarLauncher"]
```

### 运行时基础镜像选型权衡

| 基础镜像类别 | 典型代表 | 体积范围 | 优势与局限 |
| :--- | :--- | :--- | :--- |
| Debian / Ubuntu Slim（glibc） | `eclipse-temurin:21-jre-jammy` | ~200–270 MiB | glibc 生态兼容度最高（DNS 解析、JNI 本地库无坑），保留基础排障工具；体积中等 |
| Alpine Linux（musl libc） | `eclipse-temurin:21-jre-alpine` | ~110–150 MiB | 镜像小巧；但 musl 与部分依赖 glibc 的 JNI 库（如部分压缩库、老版本 gRPC/Netty 本地传输）存在兼容风险，DNS 行为也有差异 |
| Distroless + `jlink` | `gcr.io/distroless/base-debian12` | ~65–95 MiB | 无 shell、无包管理器，安全攻击面最小；线上无法 `docker exec sh`，需依赖外部指标、JFR 与临时调试容器（Kubernetes Ephemeral Container） |

## JVM 容器内存感知与 `-XX:MaxRAMPercentage`

### cgroups 感知与默认堆比例

在 Linux 容器环境中，JDK 21 默认开启 `-XX:+UseContainerSupport`，同时支持 cgroups v1 与 cgroups v2（直接读取 `/sys/fs/cgroup/memory.max` 和 `cpu.max`）。JVM 据此自动确定可用处理器核数（影响 G1 GC 线程数、`ForkJoinPool.commonPool()` 并行度）以及内存上限。

HotSpot 在 JDK 21 中与容器内存相关的默认比例参数如下：

| 参数 | JDK 21 默认值 | 生效规则 |
| :--- | :--- | :--- |
| `-XX:MaxRAMPercentage` | `25.0`（即 1/4） | 容器内存较大（约 `> 250 MiB`）时的最大堆占比；当与 `-Xmx` 同时配置时，**`-Xmx` 优先级更高并覆盖百分比** |
| `-XX:InitialRAMPercentage` | `1.5625`（即 1/64） | 初始堆占比；生产服务常设为与 `MaxRAMPercentage` 相等，减少启动后反复扩堆引发的早期 GC |
| `-XX:MinRAMPercentage` | `50.0` | 仅在容器内存非常小（约 `<= 250 MiB`）时作为最大堆上限比例 |
| `-XX:ReservedCodeCacheSize` | `240 MiB`（分层编译开启） | JIT 编译后的本地机器码缓存上限，**位于堆外** |

### 为什么 `-Xmx` 设为容器上限的 85% 仍会触发 OOMKilled（Exit Code 137）

Kubernetes 或 Docker 的 `memory limit` 限制的是整个容器的物理内存总占用（进程 RSS 与页缓存），而 `-Xmx` 与 `-XX:MaxRAMPercentage` **只约束 Java 堆（Heap）**。一个运行中的 HotSpot 进程总内存可近似拆解为（内存区域原理参见 [JVM 内存结构与类加载机制](../03-concurrency-and-jvm/05-jvm-memory-and-classloading.md)）：

```text
容器总内存 >= Java Heap
           + Metaspace（类元数据，受 -XX:MaxMetaspaceSize 限制）
           + Thread Stacks（平台线程数 × -Xss，默认每线程 1 MiB）
           + Direct Memory（NIO / Netty 堆外缓冲，受 -XX:MaxDirectMemorySize 限制）
           + CodeCache（默认最高 240 MiB，受 -XX:ReservedCodeCacheSize 限制）
           + GC 内部数据结构、Symbol 表与 JNI 原生开销
```

以 `limits.memory: 1Gi`（1024 MiB）的典型 Spring Boot 服务为例：若将 `-Xmx` 设为 `900m`，即使 Java 堆未满，加上约 `120 MiB` Metaspace、`100 MiB` 线程栈与 `80 MiB` CodeCache / GC 数据结构，总 RSS 很快突破 `1024 MiB`，Linux 内核 OOM Killer 会直接发送 `SIGKILL` 杀掉进程（容器退出码 `137`），甚至来不及写出任何 Java `OutOfMemoryError` 日志或堆转储。

经验上，容器内存预算应按规格留出充足的非堆余量：

- **1 GiB 容器**：建议 `-XX:MaxRAMPercentage=50.0`～`60.0`（堆约 512～614 MiB），并显式收敛 `-XX:MaxMetaspaceSize=160m` 与线程数上限；
- **2 GiB～4 GiB 容器**：建议 `-XX:MaxRAMPercentage=65.0`～`75.0`，非堆余量约 600 MiB～1 GiB；
- 生产排障兜底参数建议搭配 `-XX:+ExitOnOutOfMemoryError`（发生堆/元空间 OOM 时立即退出，由编排平台拉起新副本，避免进程处于“半死不活”状态）和 `-XX:NativeMemoryTracking=summary`（排查堆外内存增长时按需启用）。

下面用纯 JDK 21 标准库程序直观查看当前 JVM 感知的 CPU 核数、堆容量与部分非堆内存池上限：

```java title="ContainerMemoryProbe.java"
import java.lang.management.ManagementFactory;
import java.lang.management.MemoryMXBean;
import java.lang.management.MemoryPoolMXBean;

public class ContainerMemoryProbe {
    private static String toMiB(long bytes) {
        return bytes < 0 ? "unbounded" : (bytes / (1024 * 1024)) + " MiB";
    }

    public static void main(String[] args) {
        Runtime rt = Runtime.getRuntime();
        MemoryMXBean memoryBean = ManagementFactory.getMemoryMXBean();

        System.out.println("Available processors : " + rt.availableProcessors());
        System.out.println("Heap init / max      : "
                + toMiB(memoryBean.getHeapMemoryUsage().getInit()) + " / "
                + toMiB(memoryBean.getHeapMemoryUsage().getMax()));

        for (MemoryPoolMXBean pool : ManagementFactory.getMemoryPoolMXBeans()) {
            String name = pool.getName();
            if (name.contains("Metaspace") || name.contains("CodeHeap")) {
                System.out.printf("%-32s max=%s%n", name, toMiB(pool.getUsage().getMax()));
            }
        }
    }
}
```

编译并指定明确的内存边界运行：

```bash
javac ContainerMemoryProbe.java
java -Xms128m -Xmx256m -XX:MaxMetaspaceSize=128m ContainerMemoryProbe
```

```text
Available processors : 14
Heap init / max      : 128 MiB / 256 MiB
CodeHeap 'non-nmethods'          max=5 MiB
Metaspace                        max=128 MiB
CodeHeap 'profiled nmethods'     max=117 MiB
CodeHeap 'non-profiled nmethods' max=117 MiB
```

输出中的处理器核数取决于宿主机或容器 CPU 配额。可以看到，即便把 `-Xmx` 限制在 `256 MiB`，三个 CodeHeap 分区之和仍预留了近 `240 MiB` 上限，Metaspace 也单独占用最多 `128 MiB`。在小内存容器中忽略非堆区域是导致 Exit Code 137 的常见根源。

## `jlink` 构建精简自定义运行时

标准 JDK 包含桌面图形（`java.desktop`）、CORBA/RMI、编译器工具等大量服务端用不到的模块。基于 Java 模块系统（JPMS），可以在构建阶段用 `jdeps` 分析应用依赖的最小模块集，再通过 `jlink` 从 JDK 的 `jmods` 目录装配专属精简运行时。

### 分析与裁剪步骤

1. **静态分析依赖模块**：对目标 JAR（或解包后的业务类与 `lib/`）运行 `jdeps`：

```bash
jdeps --ignore-missing-deps --print-module-deps --multi-release 21 import-batch.jar
```

2. **生成最小运行时镜像**：JDK 21 起使用 `--compress=zip-6`（替代已废弃的数字级别 `--compress=2`）对模块化类资源进行 ZIP 压缩，同时剥离调试符号、手册与头文件：

```bash
jlink \
  --add-modules java.base,jdk.jfr \
  --strip-debug \
  --no-man-pages \
  --no-header-files \
  --compress=zip-6 \
  --output custom-jre
```

对于后文仅依赖标准库与 JFR 的批处理程序，`jdeps` 检测出最小模块集为 `java.base,jdk.jfr`，在 macOS/OpenJDK 21.0.10 实测产出的 `custom-jre` 目录总计仅 **29 MiB**，并可直接启动目标 JAR。

### 生产裁剪时的常见遗漏模块

`jdeps` 只能发现字节码中静态引用的模块，下列在运行期通过反射、SPI 或加密协议动态加载的模块往往需要手动追加到 `--add-modules`：

- **`jdk.crypto.ec`**：发起 HTTPS / TLS 椭圆曲线握手必需，漏加会导致访问外部 HTTPS 接口报 `SSLHandshakeException`；
- **`jdk.localedata`**：需要非英语区货币、日期格式或特定时区名称时必需；
- **`jdk.management` / `jdk.jfr`**：需要 `jcmd` 诊断、JMX 指标采集或低开销 JFR 剖析时必需；
- **`java.instrument`**：挂载 OpenTelemetry Java Agent 或 SkyWalking 等 `-javaagent` 探针时必需。

## 可观测性体系：Micrometer、Prometheus 与 OpenTelemetry

部署上线后，仅凭退出码 `0` 或零散日志无法判断吞吐波动、长尾延迟和跨服务阻塞点。现代 Java 服务的可观测性围绕三大信号与一层 JVM 剖析展开：

- **Logs（日志）**：离散事件的详细上下文，需携带 `traceId` 关联请求（参见 [SLF4J、Logback 与 MDC 日志](03-logging-slf4j-and-logback.md)）；
- **Metrics（指标）**：按固定维度聚合的数值时间序列，适合实时告警与容量规划；
- **Traces（链路追踪）**：记录请求穿过网关、微服务、数据库与消息队列的父子 Span 树，定位端到端瓶颈；
- **Continuous Profiling（JFR）**：JVM 内置的低开销运行时事件录制，覆盖锁竞争、GC 停顿、内存分配与业务自定义事件。

```mermaid
flowchart LR
    A["Java 业务代码"] -->|"Observation API"| B["Micrometer Registry"]
    B -->|"抓取 /actuator/prometheus"| C["Prometheus"]
    B -->|"OTLP gRPC / HTTP"| D["OpenTelemetry Collector"]
    A -->|"jdk.jfr.Event"| E["JFR 录制文件 / 流"]
    D -->|"导出 Spans 与 Metrics"| F["Grafana / Tempo / Jaeger"]
    C -->|"PromQL 告警与看板"| F
```

### Micrometer 核心仪表类型

Micrometer 是 Java 生态的指标门面（定位类似于日志领域的 SLF4J），采用**多维标签（Dimensional Metrics）**模型，业务代码面向统一的 `MeterRegistry` 埋点，底层可无缝切换 Prometheus、OTLP、Datadog 等监控后端。

| 仪表类型 | 数值语义 | 典型监控对象 | 关键注意点 |
| :--- | :--- | :--- | :--- |
| `Counter` | 单调递增计数（进程重启归零） | 请求总数、订单创建数、异常次数 | 永不减少；在 Prometheus 中配合 `rate()` / `increase()` 计算 QPS |
| `Gauge` | 瞬时标量快照（可增可减） | 队列当前长度、活跃连接数、本地缓存条目数 | 默认以**弱引用**持有目标对象，不能绑定局部临时变量，否则 GC 后指标变为 `NaN` |
| `Timer` | 短耗时事件的次数、总时长、最大值与直方图 | HTTP 接口延迟、SQL 执行耗时、RPC 调用耗时 | 计算跨实例 P95/P99 必须开启直方图（`publishPercentileHistogram()`），切勿对客户端百分位直接求平均 |
| `DistributionSummary` | 非时间维度的数值分布 | 请求报文体字节数、批量导入每批行数 | 与 `Timer` 结构相似，用于统计大小、金额等分布 |
| `LongTaskTimer` | 仍在执行中的长耗时任务计数与持续时间 | 定时全量对账任务、大文件导入 | 普通 `Timer` 仅在任务结束后上报，长任务卡死期间无法暴露，需用 `LongTaskTimer` 告警 |

以下示例展示独立使用 Micrometer 与 Prometheus Registry（依赖 `io.micrometer:micrometer-core:1.14.2` 与 `io.micrometer:micrometer-registry-prometheus:1.14.2`）记录计数、队列深度与带 SLO 桶的耗时分布：

```java title="OrderMetrics.java"
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.config.MeterFilter;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicInteger;

public class OrderMetrics {
    private final Counter createdCounter;
    private final Timer checkoutTimer;
    // 强引用字段确保 Gauge 不会被提前回收
    private final AtomicInteger pendingJobs = new AtomicInteger(0);

    public OrderMetrics(MeterRegistry registry) {
        // 防御高基数标签失控：单指标同一标签最多允许 100 个不同取值
        registry.config().meterFilter(
                MeterFilter.maximumAllowableTags("order.checkout", "channel", 100, MeterFilter.deny())
        );

        this.createdCounter = Counter.builder("order.created")
                .description("成功创建的订单总数")
                .tag("channel", "web")
                .register(registry);

        this.checkoutTimer = Timer.builder("order.checkout.duration")
                .description("订单结算处理耗时")
                .publishPercentileHistogram()
                .serviceLevelObjectives(
                        Duration.ofMillis(50),
                        Duration.ofMillis(200),
                        Duration.ofSeconds(1)
                )
                .register(registry);

        Gauge.builder("order.pending.jobs", pendingJobs, AtomicInteger::get)
                .description("待处理的异步订单任务数")
                .register(registry);
    }

    public void recordCheckout(Runnable action) {
        pendingJobs.incrementAndGet();
        try {
            checkoutTimer.record(action);
            createdCounter.increment();
        } finally {
            pendingJobs.decrementAndGet();
        }
    }
}
```

### 高基数标签陷阱（Cardinality Explosion）

每个唯一的“指标名 + 标签键值对组合”在 `MeterRegistry` 和 Prometheus TSDB 中都会生成一条独立的时间序列。**严禁将高基数字段放进 Tag**，包括 `userId`、`orderId`、`traceId`、`clientIp` 或未经模板归一化的 URI（如 `/orders/982341`）。一旦写入高基数标签，几小时内就会膨胀出数百万条序列，迅速耗尽 JVM 堆内存并拖垮 Prometheus 抓取。

正确做法是将标签严格收敛为低基数有限枚举（如路由模板 `/orders/{id}`、HTTP 状态类别 `2xx`/`5xx`、支付渠道名），并把精确的 `orderId` / `traceId` 留在日志与 Tracing Span Attribute 中。

### Prometheus 拉取与 OpenTelemetry 链路追踪对接

在 Spring Boot 3.4 中，Micrometer 引入了统一的 **Observation API（`ObservationRegistry`）**——开发者只需包裹一次观测上下文，框架即可同时产出对应的 Metrics（Timer + Counter）与 Distributed Tracing Span，并自动把 W3C Trace Context（HTTP 请求头 `traceparent`）传播到下游服务，同时将 `traceId`、`spanId` 写入 Logback MDC 实现日志与链路一键串联。

对接 OpenTelemetry（OTel）生态主要有两条技术路径，工程选型可按团队现状权衡：

| 维度 | Micrometer Tracing + OTel SDK（Spring 原生桥接） | OpenTelemetry Java Agent（`-javaagent` 自动插桩） |
| :--- | :--- | :--- |
| 接入方式 | 引入 `micrometer-tracing-bridge-otel` 与 `opentelemetry-exporter-otlp` 依赖 | 业务零代码改动，启动脚本挂载 `-javaagent:opentelemetry-javaagent.jar` |
| 框架与协议覆盖 | 覆盖 Spring Web、WebClient、JDBC、Kafka 等 Spring 生态组件 | 通过字节码增强覆盖 100+ 常见客户端、消息中间件与老旧遗留框架 |
| 性能与原生构建 | 无运行时字节码改写开销，原生兼容 GraalVM Native Image / AOT | 启动增加约 1～3 秒插桩时间，需随 JDK 版本升级同步验证字节码兼容性 |
| 配置与治理 | 通过 `application.yml` 统一管理采样率、导出端点与过滤规则 | 通过统一环境变量（`OTEL_EXPORTER_OTLP_ENDPOINT`、`OTEL_SERVICE_NAME`）由运维侧集中注入 |

以 Spring 原生桥接为例，只需在配置中声明 Prometheus 暴露端点与 OTLP 导出地址（详见 [测试、Actuator 监控与容器化部署](../spring-boot/06-testing-actuator-and-deploy.md)）：

```yaml title="application.yml（Prometheus 与 OTLP 对接示例）"
management:
  endpoints:
    web:
      exposure:
        include: health,info,prometheus
  tracing:
    sampling:
      probability: 0.1 # 生产按流量规模设置头部采样率，避免全量上报压垮存储
  otlp:
    tracing:
      endpoint: http://otel-collector:4318/v1/traces
```

指标命名遵循 Micrometer 的小写点分约定（如 `order.checkout.duration`），暴露给 Prometheus 时 Registry 会自动转换为符合规范的下划线名称并追加基准单位后缀（如 `order_checkout_duration_seconds_bucket`）。

## JDK Flight Recorder（JFR）自定义事件与在线诊断

Prometheus 擅长宏观趋势，但当服务出现偶发延迟毛刺、批处理静默漏行或堆外内存持续增长时，需要深入 JVM 内部查看微观事件。**JDK Flight Recorder（JFR）** 直接集成在 HotSpot 中，常规生产配置（`default`）下 CPU 开销通常低于 1%，且支持通过 `jdk.jfr.Event` 记录结构化的业务事件。

下面用纯 JDK 21 编写一个完整的批处理程序，打包为可执行 JAR，并通过 JFR 记录批次接收行数、跳过行数及执行状态（将 `end()` 与 `commit()` 放在 `finally` 中，保证异常中断时也能留存现场）：

```java title="ImportBatchApp.java"
package demo;

import java.util.List;
import jdk.jfr.Category;
import jdk.jfr.Event;
import jdk.jfr.Label;
import jdk.jfr.Name;

public class ImportBatchApp {

    @Name("demo.ImportBatch")
    @Label("导入阅读记录批次")
    @Category({"Application", "Batch"})
    static class ImportBatchEvent extends Event {
        @Label("批次号") String batchId;
        @Label("接收行数") int accepted;
        @Label("跳过行数") int skipped;
        @Label("是否成功") boolean succeeded;
    }

    public static void main(String[] args) {
        List<String> rows = List.of("/java/basics", "   ", "/java/engineering", "/java/spring-boot");
        ImportBatchEvent event = new ImportBatchEvent();
        event.batchId = "batch-20261218";
        event.begin();
        try {
            for (String row : rows) {
                if (row.isBlank()) {
                    event.skipped++;
                } else {
                    event.accepted++;
                }
            }
            event.succeeded = true;
        } finally {
            event.end();
            event.commit();
        }
        System.out.printf("batch=%s accepted=%d skipped=%d succeeded=%s%n",
                event.batchId, event.accepted, event.skipped, event.succeeded);
    }
}
```

编译、打包为可执行 JAR，开启 JFR 录制并过滤查看自定义事件：

```bash
javac -d classes ImportBatchApp.java
jar --create --file import-batch.jar --main-class demo.ImportBatchApp -C classes .
java -XX:StartFlightRecording=filename=import.jfr,settings=profile,dumponexit=true -jar import-batch.jar
jfr print --events demo.ImportBatch import.jfr
```

程序控制台输出：

```text
batch=batch-20261218 accepted=3 skipped=1 succeeded=true
```

`jfr print` 输出（时间戳、持续时间与进程号随实际运行环境变化）：

```text
demo.ImportBatch {
  startTime = 08:16:27.767 (2026-12-18)
  duration = 0.0160 ms
  batchId = "batch-20261218"
  accepted = 3
  skipped = 1
  succeeded = true
  eventThread = "main" (javaThreadId = 1)
  stackTrace = [
    demo.ImportBatchApp.main(String[]) line: 37
  ]
}
```

事件粒度按“批次”提交而非按“每行”提交，可避免高频小事件淹没缓冲区。对于持续运行的长驻服务，可以通过同权限用户的 `jcmd` 在线触发诊断（完整 GC 排查流程参见 [垃圾回收与性能诊断](../03-concurrency-and-jvm/06-gc-and-jvm-tuning.md)）：

| 线上现象 | 首选 `jcmd` 命令 | 重点核查信号 |
| :--- | :--- | :--- |
| 请求卡死、线程池耗尽 | `jcmd PID Thread.print` | 间隔 5 秒抓 3 次，观察线程是否停留在同一锁或慢 IO 调用栈 |
| 堆占用居高不下 | `jcmd PID GC.heap_info` | 对比多次 Full GC 后的老年代存活基线是否单调上升 |
| 容器 RSS 高于 `-Xmx` 很多 | `jcmd PID VM.native_memory summary` | 查看 Metaspace、Thread、Code、Internal 等非堆区域分配（需提前开 NMT） |
| 偶发 P99 延迟毛刺 | `jcmd PID JFR.start duration=60s filename=cap.jfr settings=profile` | 对齐窗口内的 GC 停顿、锁等待、大对象分配与自定义业务事件 |

## 生产交付与运维边界

1. **正确处理 `SIGTERM` 与优雅停机**：容器编排平台下线实例时会先发送 `SIGTERM`，超过宽限期后再发 `SIGKILL`。Dockerfile 中必须使用 JSON 数组形式的 `ENTRYPOINT ["java", ...]`，避免 `sh -c` 包裹吞掉终止信号；应用侧启用优雅停机（如 Spring Boot 的 `server.shutdown=graceful`）或注册 `Runtime.getRuntime().addShutdownHook(...)` 排空在途请求。
2. **严格分离就绪（Readiness）与存活（Liveness）探针**：Liveness 探针只检查进程自身是否死锁或不可恢复，**不要把下游数据库或 Redis 连通性写入 Liveness**，否则下游短暂抖动会触发编排平台大面积重启整个服务集群，放大雪崩。外部依赖健康度只应影响 Readiness 或通过独立告警监控。
3. **验证构件与工作目录解耦**：打包完成后把 JAR 复制到空目录试跑一次，及时暴露依赖相对路径读取本地配置文件的隐患；只读静态资源应通过 `ClassLoader.getResourceAsStream(...)` 从类路径加载。

## 习题

??? question "习题 1：容器 Exit Code 137（OOMKilled）根因分析与内存预算重算"

    某 JDK 21 微服务部署在 Kubernetes 中，容器资源配置为 `limits.memory: 1Gi`，启动参数设置了 `-Xms850m -Xmx850m`。业务高峰期未见任何 `java.lang.OutOfMemoryError` 日志，Pod 却频繁因 `Exit Code 137` 重启。

    1. 解释为什么没有 Java OOM 日志却发生了容器强制重启。
    2. 给出该 1 GiB 容器下更合理的 JVM 内存与兜底参数组合，并说明如何验证非堆内存实际占用。

    ??? note "参考解答"

        1. **根因分析**：`Exit Code 137`（`128 + 9`）代表 Linux 内核 OOM Killer 向进程发送了 `SIGKILL`。`-Xmx850m` 仅限制 Java 堆，而容器 `1Gi`（1024 MiB）限制的是整个进程 RSS。当堆占用接近 `850 MiB` 时，叠加 Metaspace（通常 100～160 MiB）、平台线程栈（如 150 个线程 × 1 MiB）、CodeCache 及 GC 内部数据结构后，总物理内存迅速超过 `1024 MiB`，在 JVM 自身堆耗尽抛出 `OutOfMemoryError` 之前就被内核强杀。
        2. **参数调整与验证**：
           - 降低堆占比并改用百分比配置，例如 `-XX:MaxRAMPercentage=55.0 -XX:InitialRAMPercentage=55.0`（约 560 MiB），为非堆留出约 460 MiB 余量；
           - 显式限制非堆上限与线程开销，例如 `-XX:MaxMetaspaceSize=160m -XX:ReservedCodeCacheSize=128m`，并结合 `-XX:+ExitOnOutOfMemoryError` 保证堆异常时快速重启；
           - 在测试或灰度副本开启 `-XX:NativeMemoryTracking=summary`，压测稳定后执行 `jcmd <pid> VM.native_memory summary` 核实 Heap、Class（Metaspace）、Thread、Code、GC、Internal 各分区真实 RSS。

??? question "习题 2：Shade Fat JAR 的 SPI 丢失与 Docker 缓存失效排查"

    某数据同步工具改用 `maven-shade-plugin` 打成单个 Fat JAR 后出现两个问题：第一，运行时报 `No suitable driver found for jdbc:postgresql://...`，尽管 `pom.xml` 已引入 PostgreSQL 与 MySQL 两个 JDBC 驱动；第二，每次只修改一行业务逻辑重新 `docker build`，推送镜像都需要重新上传近 90 MiB 数据。

    分别说明两个问题的成因和对应修复方案。

    ??? note "参考解答"

        1. **JDBC 驱动丢失成因与修复**：`DriverManager` 通过 SPI 读取 `META-INF/services/java.sql.Driver`。两个驱动 JAR 内都包含同名文件，Shade 默认打平打包时后者覆盖了前者，导致 PostgreSQL 驱动条目丢失。修复方式是在 `maven-shade-plugin` 中添加 `ServicesResourceTransformer`（自动拼接所有同名 SPI 文件），同时排除 `META-INF/*.SF`、`*.DSA`、`*.RSA` 签名文件。
        2. **Docker 镜像缓存失效成因与修复**：单个 Fat JAR 把几十 MiB 几乎不变的第三方依赖与高频改动的业务代码揉进了同一个文件，单条 `COPY app.jar` 指令在每次构建时层校验和都会变化。修复方式是采用多阶段构建并分离依赖层与业务层——Spring Boot 项目使用 `java -Djarmode=tools -jar app.jar extract --layers` 按变更频率逐层 `COPY`；非 Spring 普通程序则用 Thin JAR 配合外部 `lib/` 目录，先 `COPY lib/` 再 `COPY app.jar`。

??? question "习题 3：Micrometer 高基数标签爆炸与 `Gauge` 数值变为 `NaN`"

    代码审查中发现两段监控埋点代码存在缺陷：

    ```java
    // 片段 A：按请求记录耗时
    public void handle(String orderId, Runnable work) {
        Timer.builder("order.process")
                .tag("orderId", orderId)
                .register(registry)
                .record(work);
    }

    // 片段 B：监控本地队列大小
    public void initMetrics(MeterRegistry registry) {
        List<String> snapshot = loadCurrentQueue();
        Gauge.builder("queue.size", snapshot, List::size).register(registry);
    }
    ```

    指出片段 A 和片段 B 各自在生产环境会引发的故障，并说明如何修正。

    ??? note "参考解答"

        1. **片段 A（高基数标签爆炸）**：每次请求都把唯一的 `orderId` 作为 Tag 注册新 `Timer`，导致 `MeterRegistry` 中的时间序列数量随订单数无限线性增长，最终耗尽 JVM 堆内存并使 Prometheus 抓取超时/OOM。
           - **修正**：移除 `orderId` 标签，仅保留低基数维度（如 `orderType`、`status`），并在 `MeterRegistry` 上配置 `MeterFilter.maximumAllowableTags(...)` 作为护栏；具体 `orderId` 写入结构化日志或 OpenTelemetry Span Attribute。
        2. **片段 B（`Gauge` 弱引用被回收导致读数为 `NaN` 且数值过时）**：`Gauge` 默认仅以弱引用持有被测对象 `snapshot`。`initMetrics` 返回后局部引用失效，下一次 GC 回收 `snapshot` 后指标上报变为 `NaN`；同时 `snapshot` 本身也是静态拷贝，不会反映实时队列变化。
           - **修正**：将 `Gauge` 直接绑定到应用生命周期内持续强引用的实时队列对象（例如成员字段 `BlockingQueue<Task> taskQueue`），写成 `Gauge.builder("queue.size", this.taskQueue, Collection::size).register(registry)`。

## 参考资料

- [Oracle JDK 21 Tools Reference: `jar`, `jdeps`, `jlink`, `jfr`, `jcmd`](https://docs.oracle.com/en/java/javase/21/docs/specs/man/index.html)
- [Spring Boot 3.4 Reference: Packaging Executable JARs and Efficient Container Images](https://docs.spring.io/spring-boot/reference/packaging/container-images/dockerfiles.html)
- [Spring Boot 3.4 Reference: Observability, Metrics, and Tracing](https://docs.spring.io/spring-boot/reference/actuator/observability.html)
- [Micrometer Official Documentation: Concepts and Meter Types](https://docs.micrometer.io/micrometer/reference/concepts.html)
- [OpenTelemetry Java Instrumentation Documentation](https://opentelemetry.io/docs/zero-code/java/agent/)
- [Docker Official Docs: Multi-stage Builds](https://docs.docker.com/build/building/multi-stage/)
