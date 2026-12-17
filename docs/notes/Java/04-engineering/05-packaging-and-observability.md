# 打包部署与可观测性

定时任务每天处理一份访问记录。昨天导入三行，今天只导入两行。进程的退出码都是 0。要判断今天的文件究竟少了一行，还是有一行被程序跳过，得在导入时把两项数字分开记。

这个例子把程序打成可直接启动的 JAR，先在控制台核对结果，再从 JDK Flight Recorder（JFR）里找出对应的那次导入。

## 入口类写在哪里

[创建第一个 Maven 项目](01-maven-and-project-layout.md) 时，命令里写了 `java -cp ... demo.Main`。改用 `java -jar` 后，Java 启动器会从 `META-INF/MANIFEST.MF` 读取 `Main-Class`。本例通过 `maven-jar-plugin` 写入 `demo.Main`。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>reading-batch</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <build>
        <plugins>
          <plugin>
            <groupId>org.apache.maven.plugins</groupId>
            <artifactId>maven-compiler-plugin</artifactId>
            <version>3.14.1</version>
          </plugin>
          <plugin>
            <groupId>org.apache.maven.plugins</groupId>
            <artifactId>maven-jar-plugin</artifactId>
            <version>3.4.2</version>
            <configuration>
              <archive><manifest><mainClass>demo.Main</mainClass></manifest></archive>
            </configuration>
          </plugin>
        </plugins>
      </build>
    </project>
    ```

```java title="src/main/java/demo/Main.java"
package demo;

import jdk.jfr.Event;
import jdk.jfr.Label;
import jdk.jfr.Name;
import java.util.List;

public class Main {
    @Name("demo.ImportBatch")
    @Label("导入阅读记录")
    static class Batch extends Event {
        @Label("接收行数") int accepted;
        @Label("跳过行数") int skipped;
    }

    public static void main(String[] args) {
        var rows = List.of("/java", "  ", "/about");
        Batch event = new Batch();
        event.begin();
        for (String row : rows) {
            if (row.isBlank()) event.skipped++;
            else event.accepted++;
        }
        event.end();
        event.commit();
        System.out.printf("接收 %d，跳过 %d%n", event.accepted, event.skipped);
    }
}
```

```bash
mvn -q clean package
java -jar target/reading-batch-1.0.0.jar
```

**输出**

```text
接收 2，跳过 1
```

`jar tf target/reading-batch-1.0.0.jar` 能列出包里的类，包括内部类 `demo/Main$Batch.class`。例子只用 JDK 自带的类型，复制这一个 JAR 就能运行。普通 JAR 不会顺手把第三方库也装进去。使用 Spring Boot 时可以交给 [repackage](../spring-boot/06-testing-actuator-and-deploy.md) 处理。

## 给一次导入留下记录

`Batch` 继承自 `Event`。`begin()` 和 `end()` 划定计时区间，`commit()` 提交事件。这里每个批次只提交一次，避免让事件数量随日志行数一起增长。

在项目目录执行以下命令。第一条启动任务并录制，任务退出时把录制结果写入 `target/import.jfr`。第二条只选出代码里命名的事件。

```bash
java -XX:StartFlightRecording=filename=target/import.jfr,settings=profile,dumponexit=true -jar target/reading-batch-1.0.0.jar
jfr print --events demo.ImportBatch target/import.jfr
```

**事件节选**

```text
  accepted = 2
  skipped = 1
```

还可以看到事件的开始时间、持续时间和线程。不同机器上的耗时会变。若当天 `accepted` 减少而 `skipped` 同幅度增加，优先查输入格式和过滤条件。两个字段相加也减少了，再查上游导出的行数。

## 面对一个还在运行的进程

这个示例通常在几秒内就退出了。排查长时间运行的导入服务时，可以用同一台机器上、同一用户启动的 JDK 工具连接目标进程。先用 `jcmd -l` 核实进程，再用实际 PID 替换下表中的 `PID`。

| 现象 | 可先执行的命令 | 关注什么 |
| --- | --- | --- |
| 程序迟迟没有进度 | `jcmd PID Thread.print` | 多次采样是否卡在同一个调用位置 |
| 堆占用一直增长 | `jcmd PID GC.heap_info` | 使用量及容量，结合 GC 前后的趋势判断 |
| 偶发停顿 | `jcmd PID JFR.start duration=30s filename=sample.jfr settings=profile` | 停顿附近的锁等待、分配和 GC 事件 |

单次堆使用量高，无法判断对象有没有泄漏。[垃圾回收与性能诊断](../03-concurrency-and-jvm/06-gc-and-jvm-tuning.md) 里有更完整的排查步骤。

## 注意事项

本地打包后，可以把 JAR 单独复制到一个空目录运行一次。若程序平时从 `src/main/resources` 读取文件，这一步很容易暴露工作目录依赖。

部署时记录构件版本和校验值，替换前保留上一版构件及兼容的配置。批处理失败后是否能直接重跑，还得看写入是否会重复。JFR 里的计数用来定位原因，已经提交过哪些记录应当以持久化的批次状态为准。

## 习题

??? question "习题 1　清单中缺了什么"

    去掉 `mainClass` 配置，重新打包。怎样确认入口类仍然存在？

    ??? note "参考解答"

        用 `jar tf` 查看 `demo/Main.class`，再运行 `java -cp target/reading-batch-1.0.0.jar demo.Main`。这条命令显式给出了入口。

??? question "习题 2　一份空文件"

    把输入换成 `List.<String>of()`。JFR 里还会出现自定义事件吗？

    ??? note "参考解答"

        按示例开启录制后会。`commit()` 在循环外执行一次，两个计数字段都为 0。

??? question "习题 3　失败的批次"

    循环中途抛异常时，事件还能反映进度吗？

    ??? note "参考解答"

        当前写法走不到 `commit()`。可以增加成功标志，把 `end()` 和 `commit()` 放到 `finally` 中，成功走完循环才把标志设为真。处理过程中仍要保留原始异常。

## 参考资料

- [JDK 21 · jar](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jar.html)
- [JDK 21 · jfr](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jfr.html)
- [JDK 21 · jcmd](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jcmd.html)
