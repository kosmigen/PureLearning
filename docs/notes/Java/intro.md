---
title: Java 概述
description: 用 JDK 21 编译运行第一个 Java 程序，认识 javac、java 和 JVM，查找语言基础、核心类库、并发、工程工具、数据库与 Spring Boot 示例。
icon: lucide/circle-play
---

# Java 概述

在只有 `HelloJava.java` 的目录里执行 `java HelloJava.java`，程序打印了三行字。再看目录，还是只有一个 `.java` 文件。接着执行 `java HelloJava`，这次却提示找不到主类。

两条命令只差一个扩展名。要弄清它们各自读了什么文件，自己跑一遍最快。手头已有 Java 项目，也可以直接跳到[文章目录](#java-articles)。

## 两种运行方式

这里用 **JDK 21**。先在终端分别执行 `java -version` 和 `javac -version`，确认两条命令都能找到，主版本号都是 21。将下面的程序保存在一个新目录里。

```java title="HelloJava.java"
public class HelloJava {
    public static void main(String[] args) {
        System.out.println("Hello, Java!");
        System.out.println("Runtime feature version: " + Runtime.version().feature());
        System.out.println("VM name: " + System.getProperty("java.vm.name"));
    }
}
```

在这个目录里，先按源码文件名运行。

```bash
java HelloJava.java
```

**输出**（虚拟机名称可能略有不同）

```text
Hello, Java!
Runtime feature version: 21
VM name: OpenJDK 64-Bit Server VM
```

这次编译发生在内存里。关掉进程，磁盘上没有留下 `HelloJava.class`，所以接下来单独执行 `java HelloJava` 会报错。想把编译结果留下来，可以分两步做。

```bash
javac --release 21 -encoding UTF-8 HelloJava.java
java HelloJava
```

运行结果和刚才一样，目录里多了 `HelloJava.class`。现在把源码中的问候语改成 `Hello again!`，先别编译，分别运行下面两行。

```bash
java HelloJava
java HelloJava.java
```

第一条仍然打印 `Hello, Java!`，第二条打印 `Hello again!`。第一条按类名加载上一次编译留下的字节码，第二条读的是新源码。平时在 IDE 里改了代码，运行结果却没变，可以先检查运行配置选了哪个模块、用的是哪份编译产物。

## JDK、JRE 和 JVM 各做了什么

Java 在 1995 年首次公开发布。把前面的 `.class` 文件拷到另一台装有兼容 Java 运行环境的机器上，一般就能直接运行。要是程序用到了本机动态库、固定的文件路径或外部服务，这些依赖得另行准备。

| 名称 | 在刚才的例子里做了什么 |
| --- | --- |
| JDK（Java Development Kit） | 提供 `javac` 编译源码，也带有 `java`、`javap` 和诊断工具 |
| JRE（Java Runtime Environment） | 运行程序所需的环境，包括 JVM 和 `String`、`System` 等标准类 |
| JVM（Java Virtual Machine） | 加载并校验类，执行字节码，管理对象占用的内存 |

装一套 JDK 就可以编译和运行。这里的 JRE 指运行环境，现代 JDK 安装目录里未必有一个名叫 `jre` 的子目录。

```mermaid
flowchart TD
    SRC["HelloJava.java"] -->|"javac"| BC["HelloJava.class"]
    BC -->|"java HelloJava"| JVM["JVM 加载并校验类"]
    JVM --> RUN["执行 main 方法"]
    RUN -->|"反复执行的热点代码"| JIT["JIT 编译成本机指令"]
```

执行 `javap -c HelloJava`，能在 `main` 里找到 `getstatic`、`ldc` 和 `invokevirtual`。它们分别取出 `System.out`、加载字符串常量、调用 `println`。这些是 JVM 指令。

HotSpot 可以解释执行字节码，也能用即时编译器（JIT）把常用的方法或循环编译成本机指令。这个小程序打印几行就退出了，没必要等 `main` 被 JIT 编译。

## 版本和运行命令

维护老项目时，先看构建文件里约定的版本。比如一个项目允许用 JDK 21 构建，但要求产物能在 Java 17 上运行，就要留意 `--release 17` 的限制。下面列出几个长期支持版本中已经可用的功能。

| 版本 | 读代码时常见的写法 |
| --- | --- |
| JDK 8 | Lambda、Stream、`Optional`、`java.time` |
| JDK 11 | 标准 `HttpClient`、`var`、单文件源码启动 |
| JDK 17 | 文本块、`record`、密封类、`switch` 表达式 |
| JDK 21 | 虚拟线程、记录模式、`switch` 模式匹配、有序集合 |
| JDK 25 | 在更高版本的项目里可以见到简洁源文件和实例 `main` 方法 |

前三组文章里的程序可以直接用 JDK 21 运行。代码块上的文件名与公开类名一致，同名示例分别放在不同目录。虚拟线程一篇另附两个 JDK 21 预览特性的实验，编译和运行命令都标了 `--enable-preview`，跳过它们不影响其他示例。

工程、数据库和 Spring Boot 的例子各有一份可展开的 `pom.xml`，在它所在的目录里执行 Maven 命令。Spring Boot 示例用 **3.5.16**，校验、持久化等 API 的包名以 `jakarta.` 开头。JDK 自带的 `javax.sql.DataSource` 仍叫这个名字。

### 查命令

| 命令 | 用途 | 示例 |
| --- | --- | --- |
| `javac` | 将 `.java` 源码编译为 `.class` 字节码 | `javac -d out HelloJava.java` |
| `java` | 启动 JVM 执行类、JAR 包或单文件源码 | `java -cp out HelloJava` / `java -jar app.jar` |
| `javap` | 反汇编 `.class` 文件，查看常量池与字节码指令 | `javap -c -p HelloJava` |
| `jar` | 打包与查看 JAR 归档内容 | `jar tf app.jar` |
| `jdeps` / `jlink` | 分析模块依赖并裁剪最小自定义运行时镜像 | `jdeps --print-module-deps app.jar` |
| `jcmd` | 向运行中的 JVM 发送线程栈、堆转储、GC 与 JFR 诊断命令 | `jcmd <pid> Thread.print` |
| `jshell` | JDK 9+ 内置交互式 REPL，适合快速验证单行表达式与 API | `jshell` |

## 文章目录 {#java-articles}

### Java 语言基础

- [基础语法与数据类型](01-language-basics/01-syntax-and-types.md)　为什么两个整数相除，赋给 `double` 也没小数？
- [流程控制与数组](01-language-basics/02-control-flow-and-arrays.md)　在二维数组里找到目标后，怎么退出两层循环？
- [字符串与文本处理](01-language-basics/03-strings-and-text.md)　标题里一个表情占几个 `char`？
- [面向对象与 Record](01-language-basics/04-oop-classes-and-objects.md)　方法改了参数，调用方能看到什么？
- [接口、枚举与密封类](01-language-basics/05-interfaces-and-sealed.md)　给支付结果加一种类型，哪里需要跟着改？
- [异常体系与资源管理](01-language-basics/06-exceptions-and-assertions.md)　读文件和关文件都失败了，能看到几个异常？

### 核心类库与常用编程

- [泛型与类型擦除](02-core-libraries/01-generics-and-type-erasure.md)　为什么 `List<Integer>` 不能赋给 `List<Number>`？
- [集合框架与底层结构](02-core-libraries/02-collections-framework.md)　怎样让最近访问的文章排在一起？
- [Lambda、Stream 与 Optional](02-core-libraries/03-lambda-streams-and-optional.md)　结果已经存在，备用查询为什么还会执行？
- [I/O、NIO.2 与序列化](02-core-libraries/04-io-nio-and-files.md)　文件写完了，缓冲区里怎么读不到内容？
- [日期时间与正则表达式](02-core-libraries/05-datetime-and-regex.md)　明天同一时间和 24 小时后相差多久？
- [网络编程与 HttpClient](02-core-libraries/06-networking-and-http.md)　一个请求发出去，怎样判断响应有没有读完？
- [反射、动态代理与注解](02-core-libraries/07-reflection-and-annotations.md)　代码里写了注解，运行时为什么查不到？

### 并发编程与 JVM

- [线程模型与 JMM](03-concurrency-and-jvm/01-threads-and-jmm.md)　两位读者打开同一篇文章，为什么只多了一次阅读？
- [JUC 锁、AQS 与并发容器](03-concurrency-and-jvm/02-juc-locks-and-collections.md)　换成并发容器后，计数还会丢吗？
- [线程池与 CompletableFuture](03-concurrency-and-jvm/03-executors-and-async.md)　任务在排队，线程数为什么还没到上限？
- [虚拟线程与结构化并发](03-concurrency-and-jvm/04-virtual-threads.md)　用虚拟线程发请求，数据库连接够用吗？
- [JVM 内存与类加载机制](03-concurrency-and-jvm/05-jvm-memory-and-classloading.md)　读取常量会触发类初始化吗？
- [垃圾回收与性能诊断](03-concurrency-and-jvm/06-gc-and-jvm-tuning.md)　导入结束后堆占用没降，怎么查？

### 项目工程与工具链

- [Maven 与项目结构](04-engineering/01-maven-and-project-layout.md)　从源文件到 JAR，中间有哪些步骤？
- [JUnit 5 与 Mockito 测试](04-engineering/02-testing-junit5-and-mockito.md)　哪些行为适合用测试替身验证？
- [SLF4J、Logback 与 MDC 日志](04-engineering/03-logging-slf4j-and-logback.md)　线程复用时，怎样避免串用上一个请求的编号？
- [Jackson 与参数校验](04-engineering/04-json-and-validation.md)　缺字段和字段值不合法，哪一步能发现？
- [打包部署与可观测性](04-engineering/05-packaging-and-observability.md)　怎样查正在运行的 JVM 在做什么？

### 数据库与持久化

- [JDBC 与 HikariCP 连接池](05-data-and-persistence/01-jdbc-and-connection-pool.md)　连接交还给池子后，借出的连接数是多少？
- [事务隔离级别与锁机制](05-data-and-persistence/02-transactions-and-locking.md)　两个人同时借最后一本书，谁能借到？
- [MyBatis 与 Spring Data JPA](05-data-and-persistence/03-mybatis-and-jpa.md)　同一条查询，用两套持久化工具分别怎么写？
- [Redis 与缓存架构](05-data-and-persistence/04-redis-and-caching.md)　书名改过了，为什么还读到旧标题？

### Spring Boot

- [认识 Spring Boot](spring-boot/intro.md)　启动一个能查阅读量的 HTTP 服务。
- [IoC、依赖注入与 AOP](spring-boot/01-ioc-di-and-aop.md)　为什么同一个方法有时会少打一行日志？
- [自动装配与外部化配置](spring-boot/02-auto-configuration.md)　配置文件、环境变量和命令行参数谁生效？
- [Spring MVC 与 REST API](spring-boot/03-spring-mvc-and-rest-api.md)　请求返回 400，为什么进不了控制器的断点？
- [声明式事务与数据访问](spring-boot/04-data-access-and-tx.md)　重复的借阅单会多扣一次库存吗？
- [认证授权与 Spring Security](spring-boot/05-security-and-auth.md)　已经登录的编辑怎么还会遇到 403？
- [测试切片、Actuator 与部署](spring-boot/06-testing-actuator-and-deploy.md)　健康检查通过了，页面为什么仍然打不开？

## 习题

??? question "习题 1　编译过一次，为什么还要有 JIT？"

    `javac` 已经生成了 `.class` 文件，长期运行的服务为什么还会在运行期间编译代码？

    ??? note "参考解答"

        `javac` 生成的是 JVM 字节码。JIT 可以根据实际运行情况，挑出反复执行的代码，针对当前机器生成指令。例如某处接口调用几乎总落在同一个实现类上，JIT 就有机会把这个方法内联到调用方。

??? question "习题 2　多了一个 Helper.java"

    在 JDK 21 下，`App.java` 用到了同目录中的 `Helper.java`。两个文件都没有包声明，也都没编译过。执行 `java App.java` 找不到 `Helper`，怎么运行？

    ??? note "参考解答"

        在这个目录执行 `javac App.java Helper.java`，再执行 `java App`。JDK 21 的单文件源码启动模式只编译指定的源文件。多个文件还可以交给 Maven 统一编译。

??? question "习题 3　打包时能省掉编译器吗？"

    服务已经打成 JAR，运行时也不会动态编译源码。部署镜像里还需要带上 `javac` 吗？

    ??? note "参考解答"

        可以只带运行环境。若想用 `jlink` 做定制镜像，先用 `jdeps` 分析模块依赖，再在镜像中跑一次真实请求。反射加载的类和按需发现的服务可能无法从静态分析结果里直接看出来。

## 参考资料

- [Oracle JDK 21 官方文档总览](https://docs.oracle.com/en/java/javase/21/)
- [The Java Language Specification, Java SE 21 Edition](https://docs.oracle.com/javase/specs/jls/se21/html/index.html)
- [The Java Virtual Machine Specification, Java SE 21 Edition](https://docs.oracle.com/javase/specs/jvms/se21/html/index.html)
- [Oracle Java SE Support Roadmap（LTS 版本路线）](https://www.oracle.com/java/technologies/java-se-support-roadmap.html)
- [JEP 330: Launch Single-File Source-Code Programs](https://openjdk.org/jeps/330)
- [Eclipse Adoptium（Temurin OpenJDK 发行版）](https://adoptium.net/)
