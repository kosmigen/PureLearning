# SLF4J、Logback 与 MDC 日志

凌晨的定时任务打印了一条“刷新目录”，前面却跟着用户请求的编号 `r-17`。翻遍这次请求的代码，找不到触发刷新的地方。两项任务唯一的联系是它们先后用过同一个工作线程。

MDC（Mapped Diagnostic Context）可以在日志里附带请求编号。Logback 按线程保存这份上下文，线程池会重复使用工作线程。一次请求结束后，留在工作线程上的编号可能被下一项任务读到。

## 让两个任务复用同一条线程

这里用单线程执行器排除调度的偶然性。第一个任务在日志里带上请求编号，第二个任务没有请求上下文，期望看到 `none`。

[SLF4J](https://www.slf4j.org/manual.html) 提供业务代码调用的接口，Logback 负责格式化和输出。代码只导入 `org.slf4j` 下的类型，所以 POM 里将 `logback-classic` 放在运行时类路径。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>request-log</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.slf4j</groupId>
          <artifactId>slf4j-api</artifactId>
          <version>2.0.18</version>
        </dependency>
        <dependency>
          <groupId>ch.qos.logback</groupId>
          <artifactId>logback-classic</artifactId>
          <version>1.5.34</version>
          <scope>runtime</scope>
        </dependency>
      </dependencies>
      <build>
        <plugins>
          <plugin>
            <groupId>org.apache.maven.plugins</groupId>
            <artifactId>maven-compiler-plugin</artifactId>
            <version>3.14.1</version>
          </plugin>
          <plugin>
            <groupId>org.codehaus.mojo</groupId>
            <artifactId>exec-maven-plugin</artifactId>
            <version>3.5.0</version>
            <configuration><mainClass>demo.Main</mainClass></configuration>
          </plugin>
        </plugins>
      </build>
    </project>
    ```

```java title="src/main/java/demo/Main.java"
package demo;

import java.util.concurrent.Executors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;

public class Main {
    private static final Logger log = LoggerFactory.getLogger(Main.class);

    public static void main(String[] args) throws Exception {
        try (var worker = Executors.newSingleThreadExecutor()) {
            worker.submit(() -> {
                try (var ignored = MDC.putCloseable("requestId", "r-17")) {
                    log.info("读取文章 {}", 42);
                }
            }).get();

            worker.submit(() -> log.info("刷新目录")).get();
        }
    }
}
```

```xml title="src/main/resources/logback.xml"
<configuration>
  <appender name="console" class="ch.qos.logback.core.ConsoleAppender">
    <encoder>
      <pattern>%level [%X{requestId:-none}] %msg%n</pattern>
    </encoder>
  </appender>
  <root level="INFO">
    <appender-ref ref="console"/>
  </root>
</configuration>
```

```bash
mvn -q compile exec:java
```

**输出**

```text
INFO [r-17] 读取文章 42
INFO [none] 刷新目录
```

`%X{requestId:-none}` 先取当前线程里的 `requestId`，没有这个键才使用 `none`。第一项任务离开 `try` 代码块时，`close()` 删除这个键。即使记录文章时发生异常，清理也会执行。

把 `try` 那一行改成普通的 `MDC.put("requestId", "r-17");`，去掉对应的结束花括号，再运行一次。第二条日志就会带上 `r-17`。这正是开头那条容易误导人的记录。

## 任务提交到另一个线程时

在请求线程里写入 MDC，再把任务交给线程池，工作线程可能根本没有这个编号。如果异步任务确实需要沿用请求信息，可以在提交时复制上下文，任务结束后恢复工作线程原来的那一份。

下面的方法可直接加到 `Main` 类里，用 `worker.submit(withContext(task))` 提交一个已有的 `Runnable`。

```java
static Runnable withContext(Runnable task) {
    var captured = MDC.getCopyOfContextMap();
    return () -> {
        var previous = MDC.getCopyOfContextMap();
        try {
            if (captured == null) MDC.clear();
            else MDC.setContextMap(captured);
            task.run();
        } finally {
            if (previous == null) MDC.clear();
            else MDC.setContextMap(previous);
        }
    };
}
```

两个 `getCopyOfContextMap()` 分别在提交线程和工作线程中执行。若两次都放在 Lambda 里面，拿到的就都是工作线程的上下文。[线程池与 CompletableFuture](../03-concurrency-and-jvm/03-executors-and-async.md) 里讨论了回调究竟在哪个线程执行。

## 日志级别和占位符

| 记录内容 | 常用写法 |
| --- | --- |
| 调试某次查询用了哪些条件 | `log.debug("分类 {}", category)` |
| 一批文章成功导入 | `log.info("导入 {} 篇", count)` |
| 读取缓存超时，已经回源 | `log.warn("缓存超时，文章 {}", id)` |
| 导入中断，保留原始异常 | `log.error("导入批次 {} 失败", batchId, ex)` |

最后一行只有一个占位符。末尾的 `Throwable` 会交给日志实现处理，堆栈可以保留下来。只把 `ex.getMessage()` 拼进字符串，往往会丢掉定位问题需要的调用位置。

## 注意事项

`MDC.putCloseable` 关闭时删除键。若外层已经有同名键，内层关闭后原值不会自动恢复。嵌套调用可以采用前面的备份和恢复写法。

占位符能推迟消息格式化，方法参数仍会先求值。若生成调试信息要遍历整份日志，在 `log.isDebugEnabled()` 判断过后再做。请求编号用来关联事件，日志里也无须附上登录凭证或完整请求体。

## 习题

??? question "习题 1　两条日志都没有编号"

    把 `putCloseable` 移到主线程，让它包住 `submit(...).get()`，工作线程还能拿到 `r-17` 吗？

    ??? note "参考解答"

        这份上下文写在主线程上。Logback 的工作线程不会自动接收这份 MDC。可用 `withContext` 在提交处捕获它。

??? question "习题 2　测试异常路径"

    第一个任务记录日志后抛出异常。怎样确认第二个任务仍然打印 `none`？

    ??? note "参考解答"

        在主线程捕获第一次 `get()` 抛出的 `ExecutionException`，核对异常原因，再提交第二个任务。若任由异常退出 `main`，第二项任务根本不会执行。

??? question "习题 3　重复的日志"

    某个 logger 和 root 都引用同一个控制台 appender，一行日志出现两遍。该检查哪里？

    ??? note "参考解答"

        Logback 默认会把事件继续传给祖先 logger。可以只在 root 上挂一次 appender，或在需要独立输出的子 logger 上设置 `additivity="false"`。

## 参考资料

- [SLF4J · 参数化日志](https://www.slf4j.org/manual.html)
- [Logback · MDC 与线程池](https://logback.qos.ch/manual/mdc.html)
- [Logback · Logger 和 Appender 配置](https://logback.qos.ch/manual/configuration.html)
