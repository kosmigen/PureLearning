# Jackson 与参数校验

客户端偶尔漏传阅读次数。接口用 `int count` 接收，缺少字段时取到了 0。等数据进了统计表，就分不清这条记录是明确上报了零次，还是压根没填。

这里处理的是增量上报。每条记录得有路径，次数必须是正整数。漏填和填零都要拒绝，但返回给调用方的原因不同。

## 从 JSON 到 Java 对象

Jackson 先把 JSON 绑定到 [Record](../01-language-basics/04-oop-classes-and-objects.md)。字段能成功赋值后，Jakarta Validation 才检查它们是否符合约定。

| 输入中的 `count` | Jackson 默认绑定到 `Integer` | 校验结果 |
| --- | --- | --- |
| `3` | 3 | 通过 |
| `0` | 0 | 违反 `@Positive` |
| 省略或显式 `null` | `null` | 违反 `@NotNull` |
| `"many"` | 无法转成整数 | 绑定阶段已失败 |

`@Positive` 允许 `null`。少了 `@NotNull`，正好会放过那条漏填的记录。

## 一次导入四条记录

这个小程序直接调用 Jackson 和 Hibernate Validator，单独运行即可。Tomcat EL 为默认的校验消息插值提供表达式实现。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <groupId>cn.kosmigen</groupId>
      <artifactId>reading-json</artifactId>
      <version>1.0.0</version>
      <properties>
        <maven.compiler.release>21</maven.compiler.release>
        <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
      </properties>
      <dependencies>
        <dependency>
          <groupId>com.fasterxml.jackson.core</groupId>
          <artifactId>jackson-databind</artifactId>
          <version>2.21.4</version>
        </dependency>
        <dependency>
          <groupId>org.hibernate.validator</groupId>
          <artifactId>hibernate-validator</artifactId>
          <version>8.0.3.Final</version>
        </dependency>
        <dependency>
          <groupId>org.apache.tomcat.embed</groupId>
          <artifactId>tomcat-embed-el</artifactId>
          <version>10.1.55</version>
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

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.validation.Validation;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import java.util.List;

public class Main {
    record Reading(@NotBlank String path, @NotNull @Positive Integer count) {}

    public static void main(String[] args) {
        var mapper = new ObjectMapper();
        var inputs = List.of(
                "{\"path\":\"/java\",\"count\":3}",
                "{\"path\":\" \",\"count\":0}",
                "{\"path\":\"/java\"}",
                "{\"path\":\"/java\",\"count\":\"many\"}"
        );
        try (var factory = Validation.buildDefaultValidatorFactory()) {
            var validator = factory.getValidator();
            for (String input : inputs) {
                try {
                    var value = mapper.readValue(input, Reading.class);
                    var errors = validator.validate(value).stream()
                            .map(v -> v.getPropertyPath().toString())
                            .sorted().toList();
                    if (errors.isEmpty()) {
                        System.out.println("接受 " + value);
                    } else {
                        System.out.println("校验失败 " + errors);
                    }
                } catch (JsonProcessingException e) {
                    System.out.println("无法解析 " + e.getClass().getSimpleName());
                }
            }
        }
    }
}
```

```bash
mvn -q compile exec:java
```

**程序输出**

```text
接受 Reading[path=/java, count=3]
校验失败 [count, path]
校验失败 [count]
无法解析 InvalidFormatException
```

第二条记录同时违反两项约束。校验结果是一个集合，输出前按字段名排序，测试就不必依赖遍历顺序。真实接口可以一并返回约束名称或业务错误码，区分“必填”和“必须大于零”。

最后一条记录在 `readValue` 处就失败了。把 `validator.validate` 包在异常处理里、却把 `readValue` 放在外面，这条坏记录就会中断整批导入。

## 输入格式要严格到什么程度

尝试把 `"many"` 改成带引号的 `"3"`。Jackson 2 默认可以把这个字符串转成整数。等校验器拿到 `Reading` 时，已经看不出原始 JSON 有没有引号。

如果接口约定只接受 JSON 整数，在第一次使用 `mapper` 之前调整整数的转换规则。

```java
mapper.coercionConfigFor(com.fasterxml.jackson.databind.type.LogicalType.Integer)
        .setCoercion(com.fasterxml.jackson.databind.cfg.CoercionInputShape.String,
                com.fasterxml.jackson.databind.cfg.CoercionAction.Fail)
        .setCoercion(com.fasterxml.jackson.databind.cfg.CoercionInputShape.Float,
                com.fasterxml.jackson.databind.cfg.CoercionAction.Fail);
```

这个设置影响该 `ObjectMapper` 处理的整数类型。需要兼容旧格式的导入任务可以单独配置自己的 mapper。把所有配置放在初始化阶段，随后复用。

## 注意事项

如果请求外面还有一层批次对象，校验集合本身和校验集合元素是两件事。`@NotEmpty List<@NotNull @Valid Reading> items` 要求至少有一项、每项非空，并继续检查每条记录的字段。

缺少字段和显式 `null` 在本例里都变成了 Java 的 `null`。做局部更新时两者可能分别表示“保持不变”和“清空”。这种接口可以先用 `readTree`，通过 `has("count")` 判断字段是否存在，再单独检查值。

同样的两个失败阶段到了 [Spring MVC](../spring-boot/03-spring-mvc-and-rest-api.md) 里，会对应两种不同的异常。

## 习题

??? question "习题 1　路径里只有一个制表符"

    把 `@NotBlank` 改成 `@NotEmpty`，只含制表符的路径会通过吗？

    ??? note "参考解答"

        会。它的长度为 1。`@NotBlank` 还要求字符串包含非空白字符。

??? question "习题 2　区分漏填和零值"

    当前输出只有 `[count]`。怎样让日志区分是哪一项约束失败？

    ??? note "参考解答"

        取得每个 violation 的 `getConstraintDescriptor().getAnnotation().annotationType().getSimpleName()`。漏填时为 `NotNull`，传 0 时为 `Positive`。

??? question "习题 3　给字段改名"

    老客户端传 `views`，新客户端传 `count`。怎样只兼容旧输入，同时让输出统一用新名字？

    ??? note "参考解答"

        在 `count` 组件上加 `@com.fasterxml.jackson.annotation.JsonAlias("views")`。别名用于反序列化。两种名字同时出现时，若业务要求拒绝重复含义，可在绑定前检查原始对象。

## 参考资料

- [Jackson Databind · 对象映射和树模型](https://github.com/FasterXML/jackson-databind)
- [Hibernate Validator 8 · 字段约束与级联校验](https://docs.jboss.org/hibernate/validator/8.0/reference/en-US/html_single/)
- [Jakarta Bean Validation 3.0 · 约束定义](https://jakarta.ee/specifications/bean-validation/3.0/jakarta-bean-validation-spec-3.0.html)
