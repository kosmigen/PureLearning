# 自动装配与外部化配置

本地书目页每次查 20 本书，编辑在后台整理目录时希望每次查 50 本。把页大小写进配置文件之后，两个环境可以运行同一份 JAR。

另一个改动看起来差不多。后台要用自己配置的 `ObjectMapper`。这次启动参数会决定由谁来创建对象。把这两项变化放在一起，能分别观察到配置绑定和自动配置的效果。

## 同一个 JAR 启动两次

项目只用 JSON 和校验组件，启动后打印结果就退出。`catalog.page-size` 绑定到 `PageOptions.pageSize`。`@Min` 和 `@Max` 把范围限定在 1 到 100 之间。

??? example "展开项目配置 · pom.xml"

    ```xml title="pom.xml"
    <project xmlns="http://maven.apache.org/POM/4.0.0">
      <modelVersion>4.0.0</modelVersion>
      <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>3.5.16</version>
        <relativePath/>
      </parent>
      <groupId>cn.kosmigen</groupId>
      <artifactId>page-config</artifactId>
      <version>1.0.0</version>
      <properties>
        <java.version>21</java.version>
      </properties>
      <dependencies>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-json</artifactId>
        </dependency>
        <dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-validation</artifactId>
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

```java title="src/main/java/demo/PageOptions.java"
package demo;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

@ConfigurationProperties("catalog")
@Validated
public record PageOptions(@Min(1) @Max(100) int pageSize) {}
```

```java title="src/main/java/demo/Main.java"
package demo;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Arrays;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;

@SpringBootApplication
@EnableConfigurationProperties(PageOptions.class)
public class Main {
    @Bean
    @ConditionalOnProperty(name = "catalog.custom-json", havingValue = "true")
    ObjectMapper catalogMapper() {
        return new ObjectMapper();
    }

    public static void main(String[] args) {
        try (var ctx = SpringApplication.run(Main.class, args)) {
            System.out.println("每页 " + ctx.getBean(PageOptions.class).pageSize());
            System.out.println(Arrays.toString(ctx.getBeanNamesForType(ObjectMapper.class)));
        }
    }
}
```

```properties title="src/main/resources/application.properties"
catalog.page-size=20
spring.main.banner-mode=off
logging.level.root=WARN
```

```bash
mvn -q clean package
java -jar target/page-config-1.0.0.jar
java -jar target/page-config-1.0.0.jar --catalog.page-size=50 --catalog.custom-json=true
```

**两次输出**

```text
每页 20
[jacksonObjectMapper]
每页 50
[catalogMapper]
```

第二次运行时，命令行参数覆盖了 JAR 内的 `catalog.page-size=20`。再试一次 `--catalog.page-size=0`，绑定时就会报告校验错误。等到第一条分页 SQL 才发现页大小为零，排查起来要费劲得多。

## 默认的 ObjectMapper 去了哪里

第一次运行时，`catalog.custom-json` 没有设置，`catalogMapper()` 的注册条件不成立。类路径里有 Jackson，容器中又没有应用自己定义的 `ObjectMapper`，Spring Boot 提供了默认实例。

第二次运行时，条件成立，应用注册了 `catalogMapper`。自动配置检查到已有该类型的 Bean，默认实例便不再注册。这就解释了为什么两次输出各有一个名字。

启动时追加 `--debug --logging.level.root=INFO`，在条件评估报告中搜索 `JacksonAutoConfiguration`，可以看到具体哪一项条件生效。遇到“加了一个类，原来的配置怎么没了”，这份报告比逐个猜依赖方便。

| 条件 | 检查对象 |
| --- | --- |
| `@ConditionalOnClass` | 类路径上是否有指定类型 |
| `@ConditionalOnMissingBean` | 容器里是否已经有匹配的 Bean 定义 |
| `@ConditionalOnProperty` | 配置项是否满足给定条件 |

## 同一个值在几处都写了

只考虑下面这几种来源，默认优先级从低到高依次为包内的 `application.properties`、外部的同名配置、操作系统环境变量和命令行参数。实际项目另有测试属性、配置导入和 Profile 文件时，需对照[完整的属性源顺序](https://docs.spring.io/spring-boot/3.5/reference/features/external-config.html)。

例如在 macOS 或 Linux 终端执行以下命令，这次只对当前进程设置环境变量。

```bash
CATALOG_PAGESIZE=30 java -jar target/page-config-1.0.0.jar --catalog.page-size=40
```

程序打印 40。去掉末尾的命令行参数，打印 30。把配置名转换成环境变量名时，点换成下划线，连字符去掉，再转成大写。

## 注意事项

示例故意构造了一个新的 `ObjectMapper`，目的是辨认实例来源。项目里若只想调整日期格式，先考虑 `spring.jackson.*` 或定制已有的 builder。直接创建新对象时，原先的模块和序列化选项可能不再适用。

普通配置值适合用命令行做对照实验。数据库密码等敏感值应由运行环境提供，避免出现在进程参数和提交到仓库的示例文件中。

## 习题

??? question "习题 1　触发校验"

    先把文件里的值改成 200，再用命令行指定 25。程序能启动吗？

    ??? note "参考解答"

        能。属性源先决定最终绑定值，校验器检查的是 25。去掉覆盖值再启动就会失败。

??? question "习题 2　条件设成 false"

    只传 `--catalog.custom-json=false`，容器里有哪些 mapper？

    ??? note "参考解答"

        只有自动配置的 `jacksonObjectMapper`。条件声明明确要求属性值为 `true`。

??? question "习题 3　换个 Bean 名"

    把工厂方法名改成 `editorMapper`，启用自定义配置之后默认实例会回来吗？

    ??? note "参考解答"

        不会。这里判断的是 `ObjectMapper` 类型是否已存在。方法名变化会反映在输出的 Bean 名上。

## 参考资料

- [Spring Boot 3.5 · 自动配置和条件报告](https://docs.spring.io/spring-boot/3.5/reference/using/auto-configuration.html)
- [Spring Boot 3.5 · 属性来源与宽松绑定](https://docs.spring.io/spring-boot/3.5/reference/features/external-config.html)
- [Spring Boot 3.5 · 条件注解](https://docs.spring.io/spring-boot/3.5/reference/features/developing-auto-configuration.html)
