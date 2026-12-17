# JUnit 5 与 Mockito 测试

导入阅读记录时，一行空白被当成了有效路径。后来程序加上了参数检查，导入时也确实抛出了异常，可数据库里还是多了一条空记录。

如果先保存再校验，只检查“有没有抛异常”的测试就会通过。这个例子要多查一件事，处理空白路径时，保存方法一次也不能执行。

## 把保存操作交给调用方

业务代码只需要把路径交给一个接收字符串的函数。用 `Consumer<String>` 表示这项依赖，正常运行时可以传入仓库的保存方法，测试时则传一个能记录调用的替身。

项目沿用[标准 Maven 目录](01-maven-and-project-layout.md)，使用 JDK 21、JUnit Jupiter 5.12.2 和 Mockito 5.17.0。两个依赖都只在测试阶段使用。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>reading-test</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.junit.jupiter</groupId>
          <artifactId>junit-jupiter</artifactId>
          <version>5.12.2</version>
          <scope>test</scope>
        </dependency>
        <dependency>
          <groupId>org.mockito</groupId>
          <artifactId>mockito-core</artifactId>
          <version>5.17.0</version>
          <scope>test</scope>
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
            <groupId>org.apache.maven.plugins</groupId>
            <artifactId>maven-surefire-plugin</artifactId>
            <version>3.5.6</version>
          </plugin>
        </plugins>
      </build>
    </project>
    ```

```java title="src/main/java/demo/ReadingService.java"
package demo;

import java.util.function.Consumer;

public class ReadingService {
    private final Consumer<String> save;

    public ReadingService(Consumer<String> save) {
        this.save = save;
    }

    public String record(String rawPath) {
        if (rawPath == null || rawPath.isBlank()) {
            throw new IllegalArgumentException("路径为空");
        }
        String path = rawPath.strip();
        save.accept(path);
        return path;
    }
}
```

```java title="src/test/java/demo/ReadingServiceTest.java"
package demo;

import java.util.function.Consumer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ReadingServiceTest {
    @SuppressWarnings("unchecked")
    private final Consumer<String> save = mock(Consumer.class);
    private final ReadingService service = new ReadingService(save);

    @Test
    void savesTrimmedPathOnce() {
        assertEquals("/java", service.record("  /java "));
        verify(save).accept("/java");
        verifyNoMoreInteractions(save);
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {" ", "\t"})
    void rejectsBlankBeforeSaving(String input) {
        var ex = assertThrows(IllegalArgumentException.class,
                () -> service.record(input));
        assertEquals("路径为空", ex.getMessage());
        verifyNoInteractions(save);
    }
}
```

在 `pom.xml` 所在目录执行测试。

```bash
mvn test
```

**输出节选**

```text
Tests run: 5, Failures: 0, Errors: 0, Skipped: 0
```

文件里只有两个测试方法。第二个方法分别以 `null`、空字符串、单个空格和制表符调用了四次。哪一条输入出了问题，报告里就会标出对应的那次调用。

## 验证一条记录写了几次

`assertEquals` 检查调用方拿到的路径，`verify(save).accept("/java")` 检查交给保存函数的实参。两处都要检查，因为一个常见的疏漏是返回了清理过的路径，保存时却仍在用 `rawPath`。

`verify` 默认要求匹配到一次调用。这里又加了 `verifyNoMoreInteractions`，因为多写任何一条记录都会把阅读量算高。对于日志、指标这类跟业务结果无关的调用，通常没有必要逐一限制。

| 要验证的行为 | 可用写法 |
| --- | --- |
| 保存指定路径一次 | `verify(save).accept("/java")` |
| 指定路径一次都没写 | `verify(save, never()).accept("/java")` |
| 保存函数没有收到过任何调用 | `verifyNoInteractions(save)` |
| 需要检查复杂实参中的个别字段 | 用 `ArgumentCaptor` 捕获实参，再断言字段 |

第三种写法适合这里的空白输入。如果只禁止保存 `"/java"`，错误地保存 `""` 也能通过。

## 让测试失败一次

在 `record` 第一行临时插入 `save.accept(rawPath);`。异常断言仍然能通过，最后的 `verifyNoInteractions` 会指出多出来的调用。Mockito 的失败信息会列出调用发生在哪一行。删掉试验用的语句再运行。

只排查某一个方法时，可以缩小执行范围。

```bash
mvn -Dtest='ReadingServiceTest#savesTrimmedPathOnce' test
```

## 注意事项

`assertThrows` 的 Lambda 里只留预期会抛异常的调用。如果把准备数据的代码也放进去，准备阶段抛出的同类异常可能让测试意外通过。

这个测试能验证业务方法把什么交给了 `save`。至于数据库是否真的写入、事务能否回滚，得接上数据库再测。[声明式事务](../spring-boot/04-data-access-and-tx.md) 里会在第二张借阅单写入失败后重新查库存。

## 习题

??? question "习题 1　空字符串和空格"

    把 `isBlank()` 改为 `isEmpty()`。哪几组输入会失败？

    ??? note "参考解答"

        单个空格和制表符会绕过检查，随后被 `strip()` 清成空串。`assertThrows` 会先失败，因为方法正常返回了。

??? question "习题 2　保存了两次"

    若连续调用两次 `save.accept(path)`，哪条断言最先报告错误？

    ??? note "参考解答"

        返回值仍然正确。默认检查一次调用的 `verify(save).accept("/java")` 会看到两次匹配。

??? question "习题 3　去掉模拟对象"

    只测试正常路径，能不能用一个列表代替 Mockito？

    ??? note "参考解答"

        可以。创建 `var saved = new ArrayList<String>();`，用 `new ReadingService(saved::add)` 执行一次，最后断言 `assertEquals(List.of("/java"), saved)`。需要导入 `java.util.ArrayList` 和 `java.util.List`。

## 参考资料

- [JUnit 5.12.2 · 断言和参数化测试](https://junit.org/junit5/docs/5.12.2/user-guide/index.html)
- [Mockito · 验证调用](https://site.mockito.org/)
- [Maven Surefire · 测试类的发现规则](https://maven.apache.org/surefire/maven-surefire-plugin/examples/inclusion-exclusion.html)
