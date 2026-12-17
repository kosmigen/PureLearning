# 认识 Spring Boot

前面用 [HttpClient](../02-core-libraries/06-networking-and-http.md) 发过 HTTP 请求。这次换到服务端，写一个查询文章阅读量的接口。浏览器请求 `/reading`，程序返回一小段 JSON。

接口先用两条简单的规则。`/java` 有 12 次阅读，其他路径一律返回 0。这样，第一次启动只需关心请求有没有进到 Java 方法里，暂时不用准备数据库。

## 启动第一个服务

示例用 JDK 21、Maven 3.9 和 Spring Boot 3.5.16。每篇都有独立的 `pom.xml`，练习时分别建目录，避免把几篇文章里的 `demo.Main` 放进同一个包。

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
      <artifactId>first-api</artifactId>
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

```java title="src/main/java/demo/Main.java"
package demo;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@SpringBootApplication
@RestController
public class Main {
    record Reading(String path, int views) {}

    @GetMapping("/reading")
    Reading reading(@RequestParam(defaultValue = "/java") String path) {
        return new Reading(path, path.equals("/java") ? 12 : 0);
    }

    public static void main(String[] args) {
        SpringApplication.run(Main.class, args);
    }
}
```

```properties title="src/main/resources/application.properties"
server.address=127.0.0.1
server.port=0
```

在含有 POM 的目录打开终端。

```bash
mvn -q clean package
java -jar target/first-api-1.0.0.jar
```

`server.port=0` 让系统分配一个空闲端口。启动日志里找到 `Tomcat started on port`，记下它后面的数字。服务只监听本机回环地址。在第二个终端把下面的 53127 换成本次启动的端口。

```bash
curl -sS 'http://127.0.0.1:53127/reading'
```

**输出**

```json
{"path":"/java","views":12}
```

再访问 `/reading?path=/about`，返回的 `views` 会变成 0。实验结束后在第一个终端按 Ctrl+C，服务就停了。

## 这一行 JSON 是谁写的

`reading` 的返回类型是 `Reading`。方法里既没有调用 `ObjectMapper`，也没有把字符串写入输出流。Spring MVC 根据 `@GetMapping` 找到方法，把查询参数交给它，再由消息转换器把返回值写成 JSON。

| 去掉哪一项 | 会影响什么 |
| --- | --- |
| `@GetMapping` | 方法仍可由 Java 调用，但这个 GET 地址没有对应的处理方法 |
| `@RestController` | 类失去控制器标记，MVC 不再把这里的方法注册为控制器端点 |
| `spring-boot-maven-plugin` | 编译仍然可行，默认打出的普通 JAR 不再包含 Boot 的启动器和依赖布局 |

Spring Framework 提供容器、Web MVC、事务管理等能力。Spring Boot 把一组相互兼容的依赖、按条件启用的配置和可执行 JAR 的打包方式组合到一起。这里的 `spring-boot-starter-web` 引入了 MVC、JSON 支持和默认的嵌入式 Tomcat，开发时不用另外部署一台 Tomcat。

## 代码放在哪个包里

[`@SpringBootApplication`](https://docs.spring.io/spring-boot/3.5/reference/using/using-the-springbootapplication-annotation.html) 集中了配置类声明、自动配置和组件扫描。默认扫描从启动类所在的包开始。如果把控制器从 `demo.Main` 拆到 `demo.web`，仍能找到。移到平级的 `web` 包后，服务可能正常启动，请求却一直得到 404。

通常把启动类放到业务包的上层。一个小型阅读服务可以这样组织。

```text
demo/
├── Main.java
├── web/ReadingController.java
├── service/ReadingService.java
└── data/ReadingRepository.java
```

## 后续阅读

| 开发时遇到的事 | 对应文章 |
| --- | --- |
| 控制器要调用另一个对象，事务或日志代理却没生效 | [IoC、依赖注入与 AOP](01-ioc-di-and-aop.md) |
| 本机每页 20 条，部署后想改成 50 条 | [自动装配与外部化配置](02-auto-configuration.md) |
| 格式错误、参数不合法、记录不存在要分别处理 | [Spring MVC 与 REST API](03-spring-mvc-and-rest-api.md) |
| 扣减库存和新增借阅记录要一起提交 | [声明式事务与数据访问](04-data-access-and-tx.md) |
| 普通读者能看文章，编辑才可以发布 | [认证授权与 Spring Security](05-security-and-auth.md) |
| 确认测试覆盖的层次，检查打包后的服务 | [测试切片、Actuator 与部署](06-testing-actuator-and-deploy.md) |

## 注意事项

这个接口约定未知路径也返回 0，只适合观察参数绑定。要区分“文章存在但没人读”和“文章不存在”，需要在数据查询时保留缺失状态，例如 [JDBC 示例](../05-data-and-persistence/01-jdbc-and-connection-pool.md) 里的 `rows.next()`。

## 习题

??? question "习题 1　请求参数和路由"

    请求 `/reading?path=/missing` 和直接请求 `/missing` 有什么区别？

    ??? note "参考解答"

        前者匹配 `/reading`，返回路径和 0。后者没有对应的控制器方法或静态资源，默认返回 404。

??? question "习题 2　返回值多一个字段"

    给 `Reading` 增加 `boolean archived` 并修改构造调用。需要手写 JSON 吗？

    ??? note "参考解答"

        默认转换器会按 Record 组件生成属性。修改后重新打包并启动，检查响应中是否多出 `archived`。

??? question "习题 3　同时启动两份服务"

    第二次启动会因为端口占用而失败吗？

    ??? note "参考解答"

        示例把端口设为 0。每个进程会获得自己的空闲端口。两份服务彼此独立，退出时也要分别停止。

## 参考资料

- [Spring Boot 3.5 · 第一个应用](https://docs.spring.io/spring-boot/3.5/tutorial/first-application/index.html)
- [Spring Boot 3.5 · 启动类注解](https://docs.spring.io/spring-boot/3.5/reference/using/using-the-springbootapplication-annotation.html)
- [Spring Boot Maven Plugin · 父 POM](https://docs.spring.io/spring-boot/3.5/maven-plugin/using.html)
